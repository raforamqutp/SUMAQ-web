import base64
import gzip
import hashlib
import json
import os
import shutil
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from django.apps import apps
from django.conf import settings
from django.core import serializers as django_serializers
from django.core.cache import cache
from django.db import connections, transaction
from django.utils import timezone

from config.db_router import is_master_available
from apps.common.cache import is_redis_reachable
from .models import (
    ContinuityBackupRecord,
    CriticalServiceConfig,
    DrpDrillEvent,
    DrpProtocolStep,
    KdbArticle,
    MonitoringEvent,
    ServiceHealthCheck,
    Ticket,
)

# Apps operativas incluidas en el respaldo (se excluye accounts para no volcar hashes de contraseñas)
BACKUP_APP_LABELS = (
    'cabins',
    'clients',
    'therapists',
    'services',
    'inventory',
    'appointments',
    'finance',
    'ti',
)


def _get_fernet() -> Fernet:
    """
    Deriva una clave Fernet válida (AES-128-CBC + HMAC-SHA256) desde BACKUP_ENCRYPTION_KEY
    o desde SECRET_KEY mediante PBKDF2-HMAC-SHA256.
    """
    raw_secret = (os.environ.get('BACKUP_ENCRYPTION_KEY') or settings.SECRET_KEY).encode('utf-8')
    derived = hashlib.pbkdf2_hmac('sha256', raw_secret, b'sumaq-spa-backup-fernet-v1', 100_000, dklen=32)
    return Fernet(base64.urlsafe_b64encode(derived))


def _get_backup_roots() -> dict:
    """
    Resuelve las 3 rutas de almacenamiento de respaldos:
    - primary: BACKUP_PRIMARY_DIR o ./database/backups/primary
    - secondary: BACKUP_SECONDARY_DIR o ./database/backups/secondary_mirror
    - offsite: BACKUP_OFFSITE_DIR o ./database/backups/offsite_cloud_sync
    """
    default_base = Path(settings.BASE_DIR).parent / 'database' / 'backups'
    if not os.access(Path(settings.BASE_DIR).parent, os.W_OK):
        default_base = Path(settings.BASE_DIR) / 'backups_321'

    roots = {
        'primary': Path(os.environ.get('BACKUP_PRIMARY_DIR') or (default_base / 'primary')),
        'secondary': Path(os.environ.get('BACKUP_SECONDARY_DIR') or (default_base / 'secondary_mirror')),
        'offsite': Path(os.environ.get('BACKUP_OFFSITE_DIR') or (default_base / 'offsite_cloud_sync')),
    }
    for path in roots.values():
        path.mkdir(parents=True, exist_ok=True)
    return roots


def _are_different_mounts(p1: Path, p2: Path) -> bool:
    """Verifica a nivel de sistema operativo si dos directorios pertenecen a distintos volúmenes/discos."""
    try:
        return os.stat(p1).st_dev != os.stat(p2).st_dev
    except Exception:
        return False


def _upload_to_azure_blob(file_bytes: bytes, filename: str) -> tuple[bool, str]:
    """
    Si BACKUP_OFFSITE_AZURE_SAS_URL está definida, sube el respaldo cifrado como BlockBlob
    a Azure Blob Storage. Retorna (exito, destino_o_detalle).
    """
    sas_url = (os.environ.get('BACKUP_OFFSITE_AZURE_SAS_URL') or '').strip()
    if not sas_url:
        return False, ''

    if '?' in sas_url:
        base, query = sas_url.split('?', 1)
        blob_url = f"{base.rstrip('/')}/{filename}?{query}"
    else:
        blob_url = f"{sas_url.rstrip('/')}/{filename}"

    req = urllib.request.Request(
        blob_url,
        data=file_bytes,
        headers={
            'x-ms-blob-type': 'BlockBlob',
            'Content-Type': 'application/octet-stream',
            'Content-Length': str(len(file_bytes)),
        },
        method='PUT',
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status in (200, 201):
                clean_dest = blob_url.split('?', 1)[0]
                return True, clean_dest
            return False, f"HTTP {resp.status}"
    except Exception as exc:
        return False, str(exc)


def _get_mysql_binlog_position() -> tuple[str, int | None]:
    """Obtiene archivo y posición actual del binlog en MySQL Master si aplica."""
    if connections['default'].vendor != 'mysql':
        return '', None
    try:
        with connections['default'].cursor() as cur:
            try:
                cur.execute('SHOW BINARY LOG STATUS')
            except Exception:
                cur.execute('SHOW MASTER STATUS')
            row = cur.fetchone()
            if row and len(row) >= 2:
                return str(row[0]), int(row[1])
    except Exception:
        pass
    return '', None


def _collect_backup_objects(backup_type: str, since_dt=None) -> list:
    """
    Recopila objetos reales del ORM:
    - COMPLETO: todos los registros de las apps operativas.
    - INCREMENTAL: únicamente registros creados/modificados desde since_dt.
    """
    collected = []
    for app_label in BACKUP_APP_LABELS:
        try:
            app_cfg = apps.get_app_config(app_label)
        except LookupError:
            continue
        for model in app_cfg.get_models():
            if model in (ServiceHealthCheck, ContinuityBackupRecord):
                continue
            qs = model.objects.all()
            if backup_type == ContinuityBackupRecord.Tipo.INCREMENTAL and since_dt is not None:
                field_names = {f.name for f in model._meta.get_fields()}
                if 'updated_at' in field_names:
                    qs = qs.filter(updated_at__gte=since_dt)
                elif 'created_at' in field_names:
                    qs = qs.filter(created_at__gte=since_dt)
                elif 'fecha_creacion' in field_names:
                    qs = qs.filter(fecha_creacion__gte=since_dt)
                elif 'fecha' in field_names:
                    qs = qs.filter(fecha__gte=since_dt.date())
                else:
                    # Modelo catálogo sin marca temporal: se omite en incremental para mantener delta real
                    continue
            collected.extend(list(qs))
    return collected


def run_321_backup(
    backup_type: str = ContinuityBackupRecord.Tipo.COMPLETO,
    recurso: str = 'Base de Datos SUMAQ',
) -> ContinuityBackupRecord:
    """
    Genera un respaldo real comprimido (.json.gz.fernet) con cifrado autenticado Fernet (AES-128-CBC + HMAC-SHA256),
    calcula su SHA-256, registra la posición del binlog MySQL y distribuye las copias en las rutas 3-2-1.
    """
    base_backup = None
    since_dt = None
    if backup_type == ContinuityBackupRecord.Tipo.INCREMENTAL:
        base_backup = ContinuityBackupRecord.objects.exclude(
            estado=ContinuityBackupRecord.Estado.FALLIDO
        ).first()
        if base_backup:
            since_dt = base_backup.created_at
        else:
            backup_type = ContinuityBackupRecord.Tipo.COMPLETO

    objects_to_dump = _collect_backup_objects(backup_type, since_dt=since_dt)
    raw_json_str = django_serializers.serialize('json', objects_to_dump, indent=None)
    raw_json = raw_json_str.encode('utf-8')
    gz_bytes = gzip.compress(raw_json, compresslevel=6)
    encrypted_bytes = _get_fernet().encrypt(gz_bytes)
    checksum = hashlib.sha256(encrypted_bytes).hexdigest()

    binlog_file, binlog_pos = _get_mysql_binlog_position()
    codigo = ContinuityBackupRecord.generar_siguiente_codigo()
    ts_str = timezone.now().strftime('%Y%m%d_%H%M%S')
    filename = f"{codigo}_{backup_type.lower()}_{ts_str}.json.gz.fernet"

    roots = _get_backup_roots()
    primary_path = roots['primary'] / filename
    secondary_path = roots['secondary'] / filename
    offsite_path = roots['offsite'] / filename

    primary_path.write_bytes(encrypted_bytes)
    try:
        os.chmod(primary_path, 0o600)
    except Exception:
        pass
    shutil.copy2(primary_path, secondary_path)
    shutil.copy2(primary_path, offsite_path)

    medio_secundario_distinto = _are_different_mounts(roots['primary'], roots['secondary'])
    azure_ok, azure_dest = _upload_to_azure_blob(encrypted_bytes, filename)
    offsite_mount_distinto = (
        _are_different_mounts(roots['primary'], roots['offsite'])
        and _are_different_mounts(roots['secondary'], roots['offsite'])
    )
    offsite_externo_real = azure_ok or offsite_mount_distinto
    ruta_offsite_final = azure_dest if azure_ok else str(offsite_path)

    manifest = {
        'codigo': codigo,
        'tipo': backup_type,
        'base_backup': base_backup.codigo if base_backup else None,
        'recurso': recurso,
        'archivo': filename,
        'registros_respaldados': len(objects_to_dump),
        'algoritmo_cifrado': 'Fernet (AES-128-CBC + HMAC-SHA256)',
        'sha256': checksum,
        'tamano_bytes': len(encrypted_bytes),
        'binlog_file': binlog_file,
        'binlog_position': binlog_pos,
        'fecha_utc': timezone.now().isoformat(),
        'regla_321': {
            'copia_1_local': str(primary_path),
            'copia_2_medio_secundario': str(secondary_path),
            'copia_3_offsite': ruta_offsite_final,
            'medio_secundario_distinto': medio_secundario_distinto,
            'offsite_externo_real': offsite_externo_real,
        },
    }
    (roots['offsite'] / f"{codigo}_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding='utf-8'
    )

    obs_parts = [
        f"{len(objects_to_dump)} registros respaldados con Fernet + SHA-256.",
    ]
    if base_backup:
        obs_parts.append(f"Delta incremental desde {base_backup.codigo}.")
    if binlog_file:
        obs_parts.append(f"Binlog: {binlog_file}@{binlog_pos}.")
    if not medio_secundario_distinto:
        obs_parts.append("Nota: copia 1 y 2 comparten volumen/disco en este entorno.")
    if not offsite_externo_real:
        obs_parts.append("Nota: configure BACKUP_OFFSITE_AZURE_SAS_URL o volumen remoto para off-site físico.")

    record = ContinuityBackupRecord.objects.create(
        codigo=codigo,
        tipo=backup_type,
        recurso=recurso,
        base_backup=base_backup,
        archivo_nombre=filename,
        archivo_ruta=str(primary_path),
        ruta_secundaria=str(secondary_path),
        ruta_offsite=ruta_offsite_final,
        tamano_bytes=len(encrypted_bytes),
        registros_respaldados=len(objects_to_dump),
        checksum_sha256=checksum,
        cifrado=True,
        algoritmo_cifrado='Fernet (AES-128-CBC + HMAC-SHA256)',
        copia_local=primary_path.exists(),
        copia_medio_secundario=secondary_path.exists(),
        copia_externa_offsite=offsite_path.exists() or azure_ok,
        medio_secundario_distinto=medio_secundario_distinto,
        offsite_externo_real=offsite_externo_real,
        binlog_file=binlog_file,
        binlog_position=binlog_pos,
        estado=ContinuityBackupRecord.Estado.VERIFICADO,
        rpo_minutos=15,
        rto_minutos=60,
        observaciones=' '.join(obs_parts),
    )
    return record


def _read_and_decrypt_backup(record: ContinuityBackupRecord) -> tuple[bool, list, dict]:
    """
    Lee el archivo de respaldo en disco, valida SHA-256 contra BD, descifra Fernet,
    descomprime gzip y deserializa los objetos Django.
    """
    roots = _get_backup_roots()
    p1 = Path(record.archivo_ruta)
    p2 = Path(record.ruta_secundaria) if record.ruta_secundaria else (roots['secondary'] / record.archivo_nombre)
    p3 = roots['offsite'] / record.archivo_nombre

    copies_ok = {
        'copia_1_local': p1.exists(),
        'copia_2_medio_secundario': p2.exists(),
        'copia_3_offsite': p3.exists() or record.offsite_externo_real,
    }

    source_path = p1 if p1.exists() else (p2 if p2.exists() else (p3 if p3.exists() else None))
    if not source_path:
        return False, [], {
            'error': 'Ninguna copia física del respaldo existe en disco.',
            'sha256_valido': False,
            'copias': copies_ok,
        }

    raw_bytes = source_path.read_bytes()
    actual_sha = hashlib.sha256(raw_bytes).hexdigest()
    if actual_sha != record.checksum_sha256:
        return False, [], {
            'error': f'Integridad SHA-256 comprometida (esperado {record.checksum_sha256[:12]}, actual {actual_sha[:12]}).',
            'sha256_valido': False,
            'copias': copies_ok,
        }

    try:
        decrypted = _get_fernet().decrypt(raw_bytes)
        decompressed = gzip.decompress(decrypted).decode('utf-8')
        deserialized = list(django_serializers.deserialize('json', decompressed))
        return True, deserialized, {
            'sha256_valido': True,
            'copias': copies_ok,
            'fuente': str(source_path),
        }
    except InvalidToken:
        return False, [], {
            'error': 'Clave de descifrado Fernet inválida o archivo corrupto.',
            'sha256_valido': True,
            'copias': copies_ok,
        }
    except Exception as exc:
        return False, [], {
            'error': f'Error descomprimiendo/deserializando respaldo: {exc}',
            'sha256_valido': True,
            'copias': copies_ok,
        }


def verify_and_dry_run_restore(backup_id: int | None = None, apply_restore: bool = False) -> dict:
    """
    Valida SHA-256, descifrado Fernet y deserialización del respaldo.
    Si apply_restore=True, restaura realmente los registros en la BD dentro de transaction.atomic().
    """
    if backup_id:
        record = ContinuityBackupRecord.objects.filter(pk=backup_id).first()
    else:
        record = ContinuityBackupRecord.objects.first()

    if not record:
        return {
            'success': False,
            'error': 'No existen respaldos registrados para verificar o restaurar.',
        }

    t0 = time.perf_counter()
    ok, deserialized, meta = _read_and_decrypt_backup(record)
    restored_count = 0

    if ok and apply_restore:
        try:
            with transaction.atomic():
                for obj in deserialized:
                    obj.save()
                    restored_count += 1
        except Exception as exc:
            ok = False
            meta['error'] = f'Error aplicando restauración en BD: {exc}'

    elapsed_seg = round(time.perf_counter() - t0, 4)

    if ok:
        record.estado = ContinuityBackupRecord.Estado.RESTAURADO_OK
        record.copia_local = meta['copias']['copia_1_local']
        record.copia_medio_secundario = meta['copias']['copia_2_medio_secundario']
        record.copia_externa_offsite = meta['copias']['copia_3_offsite']
        modo_txt = (
            f"Restauración real aplicada ({restored_count} registros guardados en BD en {elapsed_seg}s)."
            if apply_restore
            else f"SHA-256 + Fernet + deserialización verificados ({len(deserialized)} registros en {elapsed_seg}s)."
        )
        record.observaciones = modo_txt
        record.save()
        return {
            'success': True,
            'codigo': record.codigo,
            'sha256_valido': True,
            'registros_validados': len(deserialized),
            'registros_restaurados': restored_count if apply_restore else 0,
            'apply_restore': apply_restore,
            'tiempo_seg': elapsed_seg,
            'copias': meta['copias'],
            'fuente': meta.get('fuente', ''),
        }

    record.estado = ContinuityBackupRecord.Estado.FALLIDO
    record.observaciones = meta.get('error', 'Fallo de verificación de integridad.')
    record.save(update_fields=['estado', 'observaciones'])
    return {
        'success': False,
        'codigo': record.codigo,
        'sha256_valido': meta.get('sha256_valido', False),
        'error': record.observaciones,
    }


def _probe_redis_real() -> dict:
    """Sonda real de Redis: PING + INFO persistence para verificar aof_enabled real."""
    redis_host = (os.environ.get('REDIS_HOST') or '').strip()
    redis_port = int(os.environ.get('REDIS_PORT', '6379'))
    if not redis_host:
        return {
            'nombre': 'Redis Cache & Persistencia AOF',
            'configurado': False,
            'online': False,
            'latencia_ms': None,
            'aof_enabled': False,
            'persistencia': 'No configurado (usando LocMemCache)',
            'detalle': 'Variable REDIS_HOST no definida.',
        }

    if not is_redis_reachable(force=True):
        return {
            'nombre': f'Redis Cache ({redis_host}:{redis_port})',
            'configurado': True,
            'online': False,
            'latencia_ms': None,
            'aof_enabled': False,
            'persistencia': 'Sin conexión (Fallback LocMemCache activo)',
            'detalle': 'Redis no responde en puerto 6379 (fallback en memoria activo).',
        }

    t0 = time.perf_counter()
    try:
        import redis
        client = redis.Redis(
            host=redis_host,
            port=redis_port,
            socket_connect_timeout=1.5,
            socket_timeout=1.5,
        )
        pong = client.ping()
        pers = client.info('persistence') or {}
        lat_ms = round((time.perf_counter() - t0) * 1000, 2)
        aof_enabled = int(pers.get('aof_enabled', 0)) == 1
        aof_status = str(pers.get('aof_last_write_status', 'unknown'))
        return {
            'nombre': f'Redis Cache ({redis_host}:{redis_port})',
            'configurado': True,
            'online': bool(pong),
            'latencia_ms': lat_ms,
            'aof_enabled': aof_enabled,
            'persistencia': f"AOF activo ({aof_status})" if aof_enabled else 'AOF desactivado',
            'detalle': f"PING OK en {lat_ms} ms | aof_enabled={int(aof_enabled)}",
        }
    except Exception as exc:
        return {
            'nombre': f'Redis Cache ({redis_host}:{redis_port})',
            'configurado': True,
            'online': False,
            'latencia_ms': None,
            'aof_enabled': False,
            'persistencia': 'Sin conexión',
            'detalle': f'Error conectando a Redis: {exc}',
        }


def get_cluster_ha_status() -> dict:
    """
    Inspecciona en vivo el estado real de Master, Réplica (Slave), Redis y Router HA.
    No inventa valores cuando la réplica o Redis no están configurados.
    """
    master_ok = False
    master_lat_ms = None
    master_vendor = connections['default'].vendor
    master_detail = ''
    master_tcp_ok = is_master_available(force=True)
    if master_tcp_ok:
        try:
            t0 = time.perf_counter()
            with connections['default'].cursor() as cur:
                cur.execute('SELECT 1')
                cur.fetchone()
            master_lat_ms = round((time.perf_counter() - t0) * 1000, 2)
            master_ok = True
            master_detail = f'SELECT 1 OK ({master_vendor})'
        except Exception as exc:
            master_detail = str(exc)
    else:
        master_detail = 'Nodo Master inaccesible por TCP (failover a réplica).'

    has_replica = 'replica' in settings.DATABASES
    replica_ok = False
    replica_lat_ms = None
    seconds_behind = None
    io_running = None
    sql_running = None
    replica_detail = 'Sin base de datos réplica configurada en settings.DATABASES.'

    if has_replica:
        try:
            t0 = time.perf_counter()
            with connections['replica'].cursor() as cur:
                cur.execute('SELECT 1')
                cur.fetchone()
                replica_lat_ms = round((time.perf_counter() - t0) * 1000, 2)
                replica_ok = True
                replica_detail = f'SELECT 1 OK en {replica_lat_ms} ms'
                row = None
                cols = []
                for stmt in ('SHOW REPLICA STATUS', 'SHOW SLAVE STATUS'):
                    try:
                        cur.execute(stmt)
                        row = cur.fetchone()
                        if row:
                            cols = [c[0] for c in cur.description]
                            break
                    except Exception:
                        continue
                if row and cols:
                    info = dict(zip(cols, row))
                    io_running = str(info.get('Replica_IO_Running', info.get('Slave_IO_Running', 'No')))
                    sql_running = str(info.get('Replica_SQL_Running', info.get('Slave_SQL_Running', 'No')))
                    sbm = info.get('Seconds_Behind_Source', info.get('Seconds_Behind_Master'))
                    seconds_behind = int(sbm) if sbm is not None else None
                    replica_detail = f"IO={io_running} · SQL={sql_running} · Lag={seconds_behind}s"
                else:
                    io_running = 'No'
                    sql_running = 'No'
                    replica_detail = 'Réplica responde SQL pero no está enlazada al binlog del Master.'
        except Exception as exc:
            replica_ok = False
            replica_detail = str(exc)

    redis_info = _probe_redis_real()
    router_active = bool(getattr(settings, 'DATABASE_ROUTERS', []))
    failover_mode = has_replica and (not master_tcp_ok) and replica_ok
    replication_synced = (io_running == 'Yes' and sql_running == 'Yes')

    return {
        'master': {
            'nombre': f"Base de Datos Primaria ({master_vendor.upper()})",
            'online': master_ok,
            'latencia_ms': master_lat_ms,
            'rol': 'PRIMARY (Lectura / Escritura)',
            'detalle': master_detail,
        },
        'replica': {
            'nombre': 'MySQL Slave / Réplica (3309)',
            'configurado': has_replica,
            'online': replica_ok,
            'sincronizada': replication_synced,
            'latencia_ms': replica_lat_ms,
            'io_running': io_running if has_replica else 'NO_CONFIGURADA',
            'sql_running': sql_running if has_replica else 'NO_CONFIGURADA',
            'seconds_behind_master': seconds_behind,
            'rol': (
                'FAILOVER ACTIVO'
                if failover_mode
                else ('REPLICA SINCRONIZADA' if replication_synced else ('CONECTADA SIN ENLACE' if replica_ok else 'NO DISPONIBLE'))
            ),
            'detalle': replica_detail,
        },
        'redis': redis_info,
        'router_ha': {
            'activo': router_active,
            'failover_conmutado': failover_mode,
            'politica': 'Lecturas conmutan automáticamente a Réplica si cae Master' if router_active else 'Router HA desactivado (modo SQLite local)',
        },
    }


def _probe_single_service(svc: CriticalServiceConfig, cluster: dict) -> ServiceHealthCheck:
    """Ejecuta la sonda real configurada para un CriticalServiceConfig y la guarda en ti_chequeos_salud."""
    online = False
    estado = ServiceHealthCheck.Estado.CAIDO
    lat_ms = None
    detalle = ''

    if svc.tipo_sonda == CriticalServiceConfig.TipoSonda.MYSQL_MASTER:
        master = cluster['master']
        replica = cluster['replica']
        if master['online']:
            online = True
            estado = ServiceHealthCheck.Estado.ONLINE
            lat_ms = master['latencia_ms']
            detalle = master['detalle']
        elif replica['online']:
            online = True
            estado = ServiceHealthCheck.Estado.FAILOVER_REPLICA
            lat_ms = replica['latencia_ms']
            detalle = 'Master caído; operando en lectura sobre Réplica.'
        else:
            detalle = master['detalle'] or 'Sin respuesta de Master ni Réplica.'

    elif svc.tipo_sonda == CriticalServiceConfig.TipoSonda.MYSQL_REPLICA:
        replica = cluster['replica']
        if not replica['configurado']:
            online = False
            estado = ServiceHealthCheck.Estado.NO_CONFIGURADO
            detalle = replica['detalle']
        elif replica['online'] and replica['sincronizada']:
            online = True
            estado = ServiceHealthCheck.Estado.ONLINE
            lat_ms = replica['latencia_ms']
            detalle = replica['detalle']
        elif replica['online']:
            online = False
            estado = ServiceHealthCheck.Estado.DEGRADADO
            lat_ms = replica['latencia_ms']
            detalle = replica['detalle']
        else:
            detalle = replica['detalle']

    elif svc.tipo_sonda == CriticalServiceConfig.TipoSonda.REDIS:
        rd = cluster['redis']
        if not rd['configurado']:
            online = False
            estado = ServiceHealthCheck.Estado.NO_CONFIGURADO
            detalle = rd['detalle']
        elif rd['online'] and rd['aof_enabled']:
            online = True
            estado = ServiceHealthCheck.Estado.ONLINE
            lat_ms = rd['latencia_ms']
            detalle = rd['detalle']
        elif rd['online']:
            online = True
            estado = ServiceHealthCheck.Estado.DEGRADADO
            lat_ms = rd['latencia_ms']
            detalle = 'Redis responde pero AOF está desactivado.'
        else:
            detalle = rd['detalle']

    elif svc.tipo_sonda == CriticalServiceConfig.TipoSonda.HTTP_API:
        target = (svc.target_url or '/api/health/').strip()
        t0 = time.perf_counter()
        try:
            from django.test import Client as DjangoTestClient
            # Prueba real de resolución de ruta + vista + ORM dentro del stack Django
            c = DjangoTestClient(HTTP_HOST='localhost')
            resp = c.get(target)
            lat_ms = round((time.perf_counter() - t0) * 1000, 2)
            # 200/401/403 demuestran que el endpoint de API/POS está levantado y procesando peticiones
            if resp.status_code in (200, 204, 401, 403):
                online = True
                estado = ServiceHealthCheck.Estado.ONLINE
                detalle = f"HTTP {resp.status_code} en {target} ({lat_ms} ms)"
            elif resp.status_code < 500:
                online = True
                estado = ServiceHealthCheck.Estado.DEGRADADO
                detalle = f"HTTP {resp.status_code} en {target}"
            else:
                detalle = f"HTTP {resp.status_code} en {target}"
        except Exception as exc:
            detalle = f"Error en sonda {target}: {exc}"

    elif svc.tipo_sonda == CriticalServiceConfig.TipoSonda.HTTP_URL:
        url = (svc.target_url or os.environ.get('FRONTEND_HEALTH_URL') or '').strip()
        if not url:
            estado = ServiceHealthCheck.Estado.NO_CONFIGURADO
            detalle = 'Configure target_url o FRONTEND_HEALTH_URL.'
        else:
            t0 = time.perf_counter()
            try:
                req = urllib.request.Request(url, method='GET')
                with urllib.request.urlopen(req, timeout=2.0) as resp:
                    lat_ms = round((time.perf_counter() - t0) * 1000, 2)
                    if 200 <= resp.status < 400:
                        online = True
                        estado = ServiceHealthCheck.Estado.ONLINE
                        detalle = f"HTTP {resp.status} en {url} ({lat_ms} ms)"
                    else:
                        estado = ServiceHealthCheck.Estado.DEGRADADO
                        detalle = f"HTTP {resp.status} en {url}"
            except Exception as exc:
                detalle = f"Sin respuesta en {url}: {exc}"

    try:
        return ServiceHealthCheck.objects.create(
            servicio=svc,
            online=online,
            estado_reportado=estado,
            latencia_ms=lat_ms,
            detalle=detalle[:255],
        )
    except Exception:
        # Si Master está caído (modo failover solo-lectura en Réplica), devolver objeto en memoria sin caer en 500
        return ServiceHealthCheck(
            servicio=svc,
            online=online,
            estado_reportado=estado,
            latencia_ms=lat_ms,
            detalle=detalle[:255],
            checked_at=timezone.now(),
        )


def probe_all_critical_services(cluster: dict | None = None) -> list[dict]:
    """Ejecuta sondas reales para todos los CriticalServiceConfig activos y persiste ServiceHealthCheck."""
    cluster = cluster or get_cluster_ha_status()
    services = CriticalServiceConfig.objects.filter(activo=True).order_by('orden', 'id')
    results = []
    for svc in services:
        chk = _probe_single_service(svc, cluster)
        results.append({
            'id': svc.id,
            'codigo': svc.codigo,
            'servicio': svc.nombre,
            'criticidad': svc.get_criticidad_display(),
            'criticidad_raw': svc.criticidad,
            'rto_objetivo_min': svc.rto_objetivo_min,
            'rpo_objetivo_min': svc.rpo_objetivo_min,
            'rto': f"{svc.rto_objetivo_min} min",
            'rpo': f"{svc.rpo_objetivo_min} min",
            'estrategia': svc.estrategia_ha,
            'tipo_sonda': svc.tipo_sonda,
            'target_url': svc.target_url,
            'estado': chk.estado_reportado,
            'online': chk.online,
            'latencia_ms': chk.latencia_ms,
            'detalle_sonda': chk.detalle,
            'ultima_medicion': chk.checked_at.strftime('%Y-%m-%d %H:%M:%S'),
        })
    return results


def _calculate_real_availability() -> tuple[float | None, int, int]:
    """Calcula la disponibilidad real (%) a partir del historial de ti_chequeos_salud (excluye NO_CONFIGURADO)."""
    qs = ServiceHealthCheck.objects.exclude(estado_reportado=ServiceHealthCheck.Estado.NO_CONFIGURADO)
    total = qs.count()
    if total == 0:
        return None, 0, 0
    ok_count = qs.filter(online=True).count()
    return round((ok_count / total) * 100.0, 2), ok_count, total


def simulate_drp_drill(escenario: str, responsable: str = '') -> dict:
    """
    Ejecuta pruebas técnicas reales verificables en BD/archivos/caché y guarda la evidencia
    en ti_drp_simulacros (DrpDrillEvent) y ti_eventos_monitoreo (MonitoringEvent).
    """
    t0 = time.perf_counter()
    codigo_drp = DrpDrillEvent.generar_siguiente_codigo()
    evidencia = {}
    estado_final = DrpDrillEvent.Estado.FALLIDO
    rto_min, rpo_min = 60, 15
    detalle = ''
    comp_evento = MonitoringEvent.Componente.HOST_SISTEMA

    if escenario == DrpDrillEvent.Escenario.RESTAURACION_BACKUP:
        # PRUEBA REAL: Crear registro -> Respaldar cifrado Fernet + SHA-256 -> Borrar de BD -> Restaurar desde archivo -> Verificar en BD
        rto_min, rpo_min = 30, 15
        comp_evento = MonitoringEvent.Componente.MYSQL_MASTER
        probe_code = f"KDB-DRP-{uuid.uuid4().hex[:6].upper()}"
        probe_title = f"Registro de verificación DRP {codigo_drp}"
        try:
            created_obj = KdbArticle.objects.create(
                codigo=probe_code,
                titulo=probe_title,
                categoria=KdbArticle.Categoria.BASE_DE_DATOS,
                modulo='Continuidad & DRP',
                prioridad=KdbArticle.Prioridad.P3_MEDIA,
                sintoma='Registro temporal creado para comprobar respaldo cifrado y restauración real.',
                causa_raiz='Prueba programada de restauración.',
                solucion_workaround='Validación automática.',
                activo=False,
            )
            created_pk = created_obj.pk

            bkp = run_321_backup(
                backup_type=ContinuityBackupRecord.Tipo.INCREMENTAL
                if ContinuityBackupRecord.objects.exists()
                else ContinuityBackupRecord.Tipo.COMPLETO,
                recurso='Prueba Restauración Real BD',
            )

            # Eliminar realmente el registro de la BD
            KdbArticle.objects.filter(pk=created_pk).delete()
            existed_after_delete = KdbArticle.objects.filter(codigo=probe_code).exists()

            # Restaurar realmente desde el archivo cifrado Fernet en disco
            restore_res = verify_and_dry_run_restore(backup_id=bkp.id, apply_restore=True)
            restored_obj = KdbArticle.objects.filter(codigo=probe_code).first()
            restored_ok = bool(restore_res.get('success') and not existed_after_delete and restored_obj and restored_obj.titulo == probe_title)

            # Limpiar el registro temporal tras confirmar la restauración
            if restored_obj:
                restored_obj.delete()

            evidencia = {
                'registro_prueba': probe_code,
                'backup_codigo': bkp.codigo,
                'backup_tipo': bkp.tipo,
                'sha256': bkp.checksum_sha256,
                'algoritmo_cifrado': bkp.algoritmo_cifrado,
                'existia_tras_borrado': existed_after_delete,
                'recuperado_desde_archivo': bool(restored_obj),
                'registros_restaurados': restore_res.get('registros_restaurados', 0),
                'archivo_fuente': restore_res.get('fuente', ''),
            }
            if restored_ok:
                estado_final = DrpDrillEvent.Estado.EXITOSO
                detalle = (
                    f"Ciclo real completo sobre {probe_code}: respaldado en {bkp.codigo} (SHA-256 verificado, Fernet), "
                    f"eliminado de BD y restaurado exitosamente desde disco ({restore_res.get('registros_restaurados', 0)} objetos)."
                )
            else:
                estado_final = DrpDrillEvent.Estado.FALLIDO
                detalle = f"Fallo en ciclo de restauración real: {restore_res.get('error', 'registro no recuperado')}."
        except Exception as exc:
            evidencia = {'error': str(exc)}
            detalle = f"Error ejecutando prueba real de restauración: {exc}"

    elif escenario == DrpDrillEvent.Escenario.CAIDA_RED:
        # PRUEBA REAL: Enviar 2 POST reales con la misma X-Idempotency-Key a través de IdempotencyMiddleware
        rto_min, rpo_min = 15, 5
        comp_evento = MonitoringEvent.Componente.BACKEND_API
        from django.http import JsonResponse
        from django.test import RequestFactory
        from apps.common.idempotency import IdempotencyMiddleware

        idemp_key = f"drp-idemp-{uuid.uuid4().hex[:10]}"
        probe_asunto = f"Verificación Idempotencia {codigo_drp}"
        created_codes = []

        def _real_create_view(req):
            cod = Ticket.generar_siguiente_codigo('INC')
            Ticket.objects.create(
                codigo=cod,
                tipo=Ticket.Tipo.INCIDENCIA,
                prioridad=Ticket.Prioridad.P4_BAJA,
                modulo='Continuidad & DRP',
                asunto=probe_asunto,
                descripcion='Prueba técnica real de IdempotencyMiddleware.',
                solicitante_nombre=responsable or 'Prueba DRP',
                estado=Ticket.Estado.RESUELTO,
            )
            created_codes.append(cod)
            return JsonResponse({'codigo': cod, 'ok': True}, status=201)

        mw = IdempotencyMiddleware(_real_create_view)
        rf = RequestFactory()
        req1 = rf.post('/api/ti/tickets/', data='{}', content_type='application/json', HTTP_X_IDEMPOTENCY_KEY=idemp_key)
        req2 = rf.post('/api/ti/tickets/', data='{}', content_type='application/json', HTTP_X_IDEMPOTENCY_KEY=idemp_key)

        resp1 = mw(req1)
        resp2 = mw(req2)
        body1 = json.loads(resp1.content.decode('utf-8'))
        body2 = json.loads(resp2.content.decode('utf-8'))
        db_count = Ticket.objects.filter(asunto=probe_asunto).count()

        # Limpiar ticket temporal para no contaminar Mesa de Ayuda
        Ticket.objects.filter(asunto=probe_asunto).delete()

        replay_ok = (
            resp1.status_code == 201
            and resp2.status_code == 201
            and body1.get('codigo') == body2.get('codigo')
            and body2.get('_idempotent_replay') is True
            and db_count == 1
        )
        evidencia = {
            'idempotency_key': idemp_key,
            'respuesta_1_status': resp1.status_code,
            'respuesta_1_codigo': body1.get('codigo'),
            'respuesta_2_status': resp2.status_code,
            'respuesta_2_replay': bool(body2.get('_idempotent_replay')),
            'registros_creados_en_bd': db_count,
            'cache_backend': settings.CACHES['default']['BACKEND'],
        }
        if replay_ok:
            estado_final = DrpDrillEvent.Estado.EXITOSO
            detalle = (
                f"2 peticiones POST con X-Idempotency-Key={idemp_key} procesadas por IdempotencyMiddleware: "
                f"1 registro real en BD (sin duplicados) y 2da petición respondida desde caché (_idempotent_replay=True)."
            )
        else:
            estado_final = DrpDrillEvent.Estado.FALLIDO
            detalle = f"Fallo en prueba de idempotencia: registros en BD={db_count}, replay={body2.get('_idempotent_replay')}."

    elif escenario == DrpDrillEvent.Escenario.FALLA_MASTER_BD:
        # PRUEBA REAL: Consulta SQL directa en Master y en Réplica + verificación de estado binlog IO/SQL
        rto_min, rpo_min = 60, 15
        comp_evento = MonitoringEvent.Componente.MYSQL_SLAVE
        cluster = get_cluster_ha_status()
        replica_cfg = cluster['replica']

        if not replica_cfg['configurado']:
            estado_final = DrpDrillEvent.Estado.FALLIDO
            evidencia = {'replica_configurada': False, 'motor_default': connections['default'].vendor}
            detalle = (
                "No existe conexión 'replica' configurada en este entorno (SQLite local). "
                "Ejecute en Docker con MySQL Master (3308) y Slave (3309) para validar failover real."
            )
        elif not replica_cfg['online']:
            estado_final = DrpDrillEvent.Estado.FALLIDO
            evidencia = {'replica_configurada': True, 'replica_online': False, 'detalle': replica_cfg['detalle']}
            detalle = f"Réplica MySQL (3309) no responde: {replica_cfg['detalle']}"
        else:
            master_count = Ticket.objects.using('default').count()
            replica_count = Ticket.objects.using('replica').count()
            synced = replica_cfg['sincronizada']
            evidencia = {
                'master_tickets_count': master_count,
                'replica_tickets_count': replica_count,
                'conteo_coincide': master_count == replica_count,
                'io_running': replica_cfg['io_running'],
                'sql_running': replica_cfg['sql_running'],
                'seconds_behind_master': replica_cfg['seconds_behind_master'],
                'replica_latencia_ms': replica_cfg['latencia_ms'],
                'router_activo': cluster['router_ha']['activo'],
            }
            if synced and master_count == replica_count:
                estado_final = DrpDrillEvent.Estado.EXITOSO
                detalle = (
                    f"Lectura directa en Réplica 3309 exitosa ({replica_count} tickets == Master {master_count}), "
                    f"IO=Yes, SQL=Yes, Lag={replica_cfg['seconds_behind_master']}s, latencia={replica_cfg['latencia_ms']} ms."
                )
            else:
                estado_final = DrpDrillEvent.Estado.DEGRADADO
                detalle = (
                    f"Réplica 3309 accesible ({replica_count} tickets vs Master {master_count}), pero replicación binlog "
                    f"no sincronizada (IO={replica_cfg['io_running']}, SQL={replica_cfg['sql_running']})."
                )

    else:
        # CORTE_ENERGIA: Verificación real de Redis AOF + sondas reales de todos los servicios críticos
        rto_min, rpo_min = 60, 15
        comp_evento = MonitoringEvent.Componente.REDIS_CACHE
        cluster = get_cluster_ha_status()
        services_res = probe_all_critical_services(cluster)
        redis_probe_key = f"sumaq_drp_aof_{codigo_drp}"
        cache_rw_ok = False
        try:
            cache.set(redis_probe_key, codigo_drp, timeout=30)
            cache_rw_ok = cache.get(redis_probe_key) == codigo_drp
            cache.delete(redis_probe_key)
        except Exception:
            cache_rw_ok = False

        online_svcs = [s['codigo'] for s in services_res if s['online']]
        failed_svcs = [s['codigo'] for s in services_res if s['estado'] in ('CAIDO', 'DEGRADADO')]
        redis_aof_ok = bool(cluster['redis'].get('online') and cluster['redis'].get('aof_enabled'))

        evidencia = {
            'redis_online': cluster['redis'].get('online'),
            'redis_aof_enabled': cluster['redis'].get('aof_enabled'),
            'cache_rw_ok': cache_rw_ok,
            'servicios_online': online_svcs,
            'servicios_fallidos_o_degradados': failed_svcs,
        }
        if redis_aof_ok and cache_rw_ok and not failed_svcs:
            estado_final = DrpDrillEvent.Estado.EXITOSO
            detalle = (
                f"Redis AOF verificado activo (escritura/lectura OK) y {len(online_svcs)} servicios críticos ONLINE."
            )
        elif cluster['master']['online'] and cache_rw_ok:
            estado_final = DrpDrillEvent.Estado.DEGRADADO
            detalle = (
                f"BD primaria y caché responden, pero Redis AOF={redis_aof_ok} y servicios degradados/caídos: "
                f"{', '.join(failed_svcs) or 'ninguno'}."
            )
        else:
            estado_final = DrpDrillEvent.Estado.FALLIDO
            detalle = f"Servicios críticos afectados: {', '.join(failed_svcs) or 'BD/Caché sin respuesta'}."

    elapsed = round(time.perf_counter() - t0, 4)
    drill = DrpDrillEvent.objects.create(
        codigo=codigo_drp,
        escenario=escenario,
        estado=estado_final,
        tiempo_recuperacion_seg=elapsed,
        rto_objetivo_min=rto_min,
        rpo_objetivo_min=rpo_min,
        detalle_ejecucion=detalle,
        evidencia_json=evidencia,
        responsable=responsable or 'Operador TI',
    )

    MonitoringEvent.objects.create(
        codigo=MonitoringEvent.generar_siguiente_codigo(),
        nivel=(
            MonitoringEvent.Nivel.INFO
            if estado_final == DrpDrillEvent.Estado.EXITOSO
            else (MonitoringEvent.Nivel.WARNING if estado_final == DrpDrillEvent.Estado.DEGRADADO else MonitoringEvent.Nivel.ERROR)
        ),
        componente=comp_evento,
        metrica=f"Prueba DRP: {drill.get_escenario_display()}",
        valor_registrado=f"{elapsed}s",
        valor_numerico=elapsed,
        umbral_referencia=f"RTO <= {rto_min} min | RPO <= {rpo_min} min",
        descripcion=f"[{codigo_drp}] {detalle}",
        proceso_negocio='Continuidad Operativa & DRP',
        genera_incidente=False,
        justificacion_incidente=f"Resultado de prueba controlada: {estado_final}.",
        impacto=MonitoringEvent.NivelImpacto.BAJO,
        urgencia=MonitoringEvent.NivelUrgencia.BAJA,
        prioridad_asignada='N/A',
        responsable=drill.responsable,
        accion_respuesta=detalle,
        tiempo_respuesta_max=f"{rto_min} min",
        estado=MonitoringEvent.Estado.CERRADO if estado_final == DrpDrillEvent.Estado.EXITOSO else MonitoringEvent.Estado.ACTIVO,
    )

    return {
        'success': estado_final == DrpDrillEvent.Estado.EXITOSO,
        'estado': estado_final,
        'drill': {
            'id': drill.id,
            'codigo': drill.codigo,
            'escenario': drill.escenario,
            'escenarioDisplay': drill.get_escenario_display(),
            'estado': drill.estado,
            'tiempo_recuperacion_seg': drill.tiempo_recuperacion_seg,
            'rto_objetivo_min': drill.rto_objetivo_min,
            'rpo_objetivo_min': drill.rpo_objetivo_min,
            'detalle_ejecucion': drill.detalle_ejecucion,
            'evidencia_json': drill.evidencia_json,
            'responsable': drill.responsable,
            'created_at': drill.created_at.strftime('%Y-%m-%d %H:%M:%S'),
        },
    }


def get_continuity_overview(run_probes: bool = True) -> dict:
    """
    Consolida el estado real de Continuidad, HA, Respaldos 3-2-1 y DRP leyendo
    políticas desde BD y ejecutando sondas reales de salud.
    """
    cluster = get_cluster_ha_status()
    servicios_criticos = probe_all_critical_services(cluster) if run_probes else []

    if not run_probes:
        for svc in CriticalServiceConfig.objects.filter(activo=True).order_by('orden', 'id'):
            last = svc.chequeos.first()
            servicios_criticos.append({
                'id': svc.id,
                'codigo': svc.codigo,
                'servicio': svc.nombre,
                'criticidad': svc.get_criticidad_display(),
                'criticidad_raw': svc.criticidad,
                'rto_objetivo_min': svc.rto_objetivo_min,
                'rpo_objetivo_min': svc.rpo_objetivo_min,
                'rto': f"{svc.rto_objetivo_min} min",
                'rpo': f"{svc.rpo_objetivo_min} min",
                'estrategia': svc.estrategia_ha,
                'tipo_sonda': svc.tipo_sonda,
                'target_url': svc.target_url,
                'estado': last.estado_reportado if last else 'SIN_DATO',
                'online': last.online if last else False,
                'latencia_ms': last.latencia_ms if last else None,
                'detalle_sonda': last.detalle if last else 'Sin mediciones aún.',
                'ultima_medicion': last.checked_at.strftime('%Y-%m-%d %H:%M:%S') if last else '',
            })

    disponibilidad_real, checks_ok, checks_total = _calculate_real_availability()
    backups_qs = ContinuityBackupRecord.objects.select_related('base_backup').all()[:20]
    drills_qs = DrpDrillEvent.objects.all()[:15]
    protocols_qs = DrpProtocolStep.objects.filter(activo=True).order_by('orden', 'id')

    latest_backup = ContinuityBackupRecord.objects.exclude(
        estado=ContinuityBackupRecord.Estado.FALLIDO
    ).first()
    rpo_actual_min = None
    if latest_backup and latest_backup.created_at:
        diff = timezone.now() - latest_backup.created_at
        rpo_actual_min = max(0, int(diff.total_seconds() // 60))

    rto_max = max((s['rto_objetivo_min'] for s in servicios_criticos), default=60)
    rpo_min_obj = min((s['rpo_objetivo_min'] for s in servicios_criticos), default=15)

    regla_321_fisica = bool(
        latest_backup
        and latest_backup.copia_local
        and latest_backup.copia_medio_secundario
        and latest_backup.copia_externa_offsite
        and latest_backup.medio_secundario_distinto
        and latest_backup.offsite_externo_real
    )
    regla_321_copias_ok = bool(
        latest_backup
        and latest_backup.copia_local
        and latest_backup.copia_medio_secundario
        and latest_backup.copia_externa_offsite
    )

    return {
        'disponibilidad_real_pct': disponibilidad_real,
        'chequeos_ok': checks_ok,
        'chequeos_total': checks_total,
        'rto_max_minutos': rto_max,
        'rpo_objetivo_minutos': rpo_min_obj,
        'rpo_actual_minutos': rpo_actual_min,
        'regla_321_cumplida': regla_321_fisica,
        'regla_321_copias_locales_ok': regla_321_copias_ok,
        'cluster_ha': cluster,
        'servicios_criticos': servicios_criticos,
        'respaldos': [
            {
                'id': b.id,
                'codigo': b.codigo,
                'tipo': b.tipo,
                'base_backup_codigo': b.base_backup.codigo if b.base_backup else None,
                'recurso': b.recurso,
                'archivo_nombre': b.archivo_nombre,
                'archivo_ruta': b.archivo_ruta,
                'ruta_secundaria': b.ruta_secundaria,
                'ruta_offsite': b.ruta_offsite,
                'tamano_kb': round(b.tamano_bytes / 1024, 1),
                'registros_respaldados': b.registros_respaldados,
                'checksum_sha256': b.checksum_sha256,
                'cifrado': b.cifrado,
                'algoritmo_cifrado': b.algoritmo_cifrado,
                'copia_local': b.copia_local,
                'copia_medio_secundario': b.copia_medio_secundario,
                'copia_externa_offsite': b.copia_externa_offsite,
                'medio_secundario_distinto': b.medio_secundario_distinto,
                'offsite_externo_real': b.offsite_externo_real,
                'binlog_file': b.binlog_file,
                'binlog_position': b.binlog_position,
                'estado': b.estado,
                'observaciones': b.observaciones,
                'created_at': b.created_at.strftime('%Y-%m-%d %H:%M:%S') if b.created_at else '',
            }
            for b in backups_qs
        ],
        'simulacros_drp': [
            {
                'id': d.id,
                'codigo': d.codigo,
                'escenario': d.escenario,
                'escenarioDisplay': d.get_escenario_display(),
                'estado': d.estado,
                'tiempo_recuperacion_seg': d.tiempo_recuperacion_seg,
                'rto_objetivo_min': d.rto_objetivo_min,
                'rpo_objetivo_min': d.rpo_objetivo_min,
                'detalle_ejecucion': d.detalle_ejecucion,
                'evidencia_json': d.evidencia_json,
                'responsable': d.responsable,
                'created_at': d.created_at.strftime('%Y-%m-%d %H:%M:%S') if d.created_at else '',
            }
            for d in drills_qs
        ],
        'matriz_eventos_drp': [
            {
                'id': p.id,
                'codigo': p.codigo,
                'evento': p.escenario,
                'tipo': p.tipo,
                'responsable': p.responsable,
                'accion': p.accion_protocolo,
                'tiempo_maximo': p.tiempo_maximo,
                'paso_runbook': p.paso_runbook,
                'orden': p.orden,
            }
            for p in protocols_qs
        ],
        'runbook_pasos': [
            p.paso_runbook
            for p in protocols_qs
            if p.paso_runbook
        ],
    }
