import base64
import json
import os
import re
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime

import psutil
from django.core.cache import cache
from django.db import close_old_connections, connection, models
from django.db.models import Count
from django.http import Http404
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.permissions import IsTIOrAdminUserRole
from config.db_router import is_master_available
from .continuity import (
    _probe_redis_real,
    get_continuity_overview,
    run_321_backup,
    simulate_drp_drill,
    verify_and_dry_run_restore,
)
from .models import (
    ContinuityBackupRecord,
    CriticalServiceConfig,
    DrpDrillEvent,
    DrpProtocolStep,
    KdbArticle,
    MonitoringEvent,
    MonitoringPolicy,
    Ticket,
)
from .serializers import (
    CriticalServiceConfigSerializer,
    DrpProtocolStepSerializer,
    KdbArticleSerializer,
    MonitoringEventSerializer,
    MonitoringPolicySerializer,
    TicketAprobarSerializer,
    TicketCabAprobarSerializer,
    TicketCreateSerializer,
    TicketResolverSerializer,
    TicketSerializer,
)


def _is_running_pytest() -> bool:
    return 'pytest' in sys.modules


def _get_jira_config(custom_cfg=None) -> dict:
    """
    Lee credenciales de Jira Cloud exclusivamente desde variables de entorno
    (o desde custom_cfg temporal solo para prueba de conexión). Nunca usa secretos hardcodeados.
    """
    cfg = custom_cfg or {}
    domain = (cfg.get('domain') or os.environ.get('JIRA_BASE_URL') or '').strip().rstrip('/')
    if domain and not domain.startswith('http://') and not domain.startswith('https://'):
        domain = f"https://{domain}"
    email = (cfg.get('email') or os.environ.get('JIRA_USER_EMAIL') or '').strip()
    api_token = (cfg.get('api_token') or os.environ.get('JIRA_API_TOKEN') or '').strip()
    project_key = (cfg.get('project_key') or os.environ.get('JIRA_PROJECT_KEY') or '').strip().upper()
    return {
        'domain': domain,
        'email': email,
        'api_token': api_token,
        'project_key': project_key,
        'configured': bool(domain and email and api_token and project_key),
    }


def _call_jira_api(endpoint, method='POST', payload=None, custom_cfg=None, allow_in_test=False):
    if _is_running_pytest() and not allow_in_test:
        return {'success': False, 'skipped': 'pytest'}

    jcfg = _get_jira_config(custom_cfg)
    if not jcfg['domain'] or not jcfg['email'] or not jcfg['api_token']:
        return {'success': False, 'message': 'Jira Cloud no configurado en variables de entorno.'}

    url = f"{jcfg['domain']}{endpoint}"
    auth_b64 = base64.b64encode(f"{jcfg['email']}:{jcfg['api_token']}".encode('utf-8')).decode('utf-8')
    req_data = json.dumps(payload).encode('utf-8') if payload else None
    req = urllib.request.Request(
        url,
        data=req_data,
        headers={
            'Authorization': f'Basic {auth_b64}',
            'Content-Type': 'application/json',
            'Accept': 'application/json',
        },
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            if resp.status in (200, 201, 204):
                raw = resp.read().decode('utf-8')
                return {'success': True, 'data': json.loads(raw) if raw else {}}
            return {'success': False, 'status': resp.status}
    except Exception as exc:
        return {'success': False, 'error': str(exc)}


def _create_jira_issue_for_ticket(ticket: Ticket) -> bool:
    if ticket.jira_key:
        return True
    jcfg = _get_jira_config()
    if not jcfg['configured']:
        return False

    issue_type = 'Bug' if ticket.tipo == Ticket.Tipo.INCIDENCIA else 'Task'
    jira_payload = {
        'fields': {
            'project': {'key': jcfg['project_key']},
            'summary': f"[{ticket.codigo}] {ticket.asunto}",
            'description': {
                'type': 'doc',
                'version': 1,
                'content': [
                    {
                        'type': 'paragraph',
                        'content': [
                            {
                                'type': 'text',
                                'text': (
                                    f"Código: {ticket.codigo} | Tipo: {ticket.tipo} | Prioridad: {ticket.prioridad} | "
                                    f"Módulo: {ticket.modulo} | Solicitante: {ticket.solicitante_nombre} ({ticket.solicitante_rol}). "
                                    f"Detalle: {ticket.descripcion}"
                                ),
                            }
                        ],
                    }
                ],
            },
            'issuetype': {'name': issue_type},
        }
    }
    res = _call_jira_api('/rest/api/3/issue', method='POST', payload=jira_payload)
    if res.get('success') and res.get('data', {}).get('key'):
        j_key = res['data']['key']
        ticket.jira_key = j_key
        ticket.jira_url = f"{jcfg['domain']}/browse/{j_key}"
        ticket.save(update_fields=['jira_key', 'jira_url'])
        return True
    return False


def _extract_adf_text(node) -> str:
    if not node:
        return ''
    if isinstance(node, str):
        return node
    if isinstance(node, dict):
        if node.get('type') == 'text':
            return node.get('text', '')
        parts = [_extract_adf_text(c) for c in node.get('content', [])]
        return ' '.join(p for p in parts if p).strip()
    if isinstance(node, list):
        parts = [_extract_adf_text(c) for c in node]
        return ' '.join(p for p in parts if p).strip()
    return ''


def _parse_jira_datetime(iso_str: str):
    if not iso_str:
        return timezone.now()
    try:
        cleaned = re.sub(r'([+-]\d{2})(\d{2})$', r'\1:\2', iso_str.strip())
        dt = datetime.fromisoformat(cleaned)
        if timezone.is_naive(dt):
            return timezone.make_aware(dt, timezone.utc)
        return dt
    except Exception:
        return timezone.now()


def _infer_ticket_fields_from_jira(fields: dict, summary: str, description: str = '') -> dict:
    """
    Deriva tipo, prioridad, módulo técnico y área CAB mediante reglas determinísticas
    a partir de los campos reales de Jira (summary, description, components, labels, priority).
    """
    issuetype_name = ((fields.get('issuetype') or {}).get('name') or '').lower()
    priority_name = ((fields.get('priority') or {}).get('name') or '').lower()
    labels = [str(l).lower() for l in (fields.get('labels') or [])]
    text_all = f"{summary} {description} {' '.join(labels)}".lower()
    summary_low = summary.lower()

    if any(k in summary_low or k in labels for k in ('rfc', 'cambio', 'cab', 'migraci', '[infraestructura]', '[aplicaciones]', '[documentacion]', '[calendario]')):
        tipo = Ticket.Tipo.SOLICITUD_CAMBIO
        prefix = 'RFC'
    elif issuetype_name in ('bug', 'incident', 'incidente') or any(k in summary_low for k in ('error', 'falla', 'caída', 'incidente', '502', 'timeout', 'fallo de conexion', 'no tengo servicio')):
        tipo = Ticket.Tipo.INCIDENCIA
        prefix = 'INC'
    elif any(k in summary_low for k in ('acceso', 'usuario', 'rol', 'permiso', 'alta de usuario', 'bloqueo')):
        tipo = Ticket.Tipo.SOLICITUD_ACCESO
        prefix = 'ACC'
    else:
        tipo = Ticket.Tipo.SOLICITUD_SERVICIO
        prefix = 'REQ'

    # Clasificación de subsistema técnico (módulo) si Jira no trae Component explícito
    components = [c.get('name', '') for c in (fields.get('components') or []) if isinstance(c, dict) and c.get('name')]
    if components:
        modulo = components[0]
    elif any(k in text_all for k in ('mysql', 'replicaci', 'master', 'slave', 'backup', 'restore', 'sql', 'base de datos', 'datos', 'idempotencia')):
        modulo = 'Base de Datos & MySQL'
    elif any(k in text_all for k in ('docker', 'switch', 'router', 'vlan', 'red', 'conexi', 'contingencia', 'offline', 'servidor', 'infraestructura', 'no tengo servicio')):
        modulo = 'Infraestructura & Redes'
    elif any(k in text_all for k in ('boleta', 'pos', 'pago', 'cobrar', 'niubiz', 'pasarela', 'stock', 'reporte', 'finanzas')):
        modulo = 'Caja POS & Finanzas'
    elif any(k in text_all for k in ('bloqueo', 'rate limiting', 'contraseña', 'acceso', 'usuario', 'terapeuta', 'permiso', 'autenticaci', 'seguridad', 'auto-logout')):
        modulo = 'Seguridad & Accesos'
    elif any(k in text_all for k in ('horario', 'cita', 'agenda', 'servicio', 'lenta', 'reserva')):
        modulo = 'Agenda & Citas Web'
    elif any(k in text_all for k in ('riesgos', 'documentaci', 'manual', 'topología', 'calendario', 'change freeze', 'evidencia', 'itil')):
        modulo = 'Gobernanza & Documentación ITIL'
    else:
        modulo = 'Mesa de Ayuda & Operaciones'

    # Clasificación de prioridad real cuando Jira deja Medium por defecto
    if priority_name in ('highest', 'critical', 'crítica'):
        prioridad = Ticket.Prioridad.P1_CRITICA
    elif priority_name in ('high', 'alta'):
        prioridad = Ticket.Prioridad.P2_ALTA
    elif priority_name in ('low', 'lowest', 'baja'):
        prioridad = Ticket.Prioridad.P4_BAJA
    else:
        if any(k in text_all for k in ('no tengo servicio', 'fallo de conexion', 'caída', 'bloqueo', 'replicación', 'replicaci', 'pasarela', 'switch', 'backup')):
            prioridad = Ticket.Prioridad.P1_CRITICA
        elif any(k in text_all for k in ('error', 'lenta', 'router', 'pago', 'stock', 'rate limiting', 'datos', 'acceso', '[infraestructura]', '[aplicaciones]')):
            prioridad = Ticket.Prioridad.P2_ALTA
        elif any(k in text_all for k in ('informacion', 'ayuda', 'documentaci', 'evidencia')):
            prioridad = Ticket.Prioridad.P4_BAJA
        else:
            prioridad = Ticket.Prioridad.P3_MEDIA

    # Área de Cambio CAB para RFCs
    area_cambio = None
    if tipo == Ticket.Tipo.SOLICITUD_CAMBIO:
        if '[calendario]' in summary_low or 'freeze' in text_all or 'ventana' in text_all:
            area_cambio = Ticket.AreaCambio.CALENDARIO
        elif '[documentacion]' in summary_low or 'manual' in text_all or 'topología' in text_all or 'documentaci' in text_all:
            area_cambio = Ticket.AreaCambio.DOCUMENTACION
        elif '[aplicaciones]' in summary_low or any(k in text_all for k in ('pasarela', 'niubiz', 'pago', 'datos', 'usuario', 'mysql', 'aplicacion')):
            area_cambio = Ticket.AreaCambio.APLICACIONES
        else:
            area_cambio = Ticket.AreaCambio.INFRAESTRUCTURA

    status_cat = (((fields.get('status') or {}).get('statusCategory') or {}).get('key') or '').lower()
    if status_cat == 'done':
        estado = Ticket.Estado.RESUELTO
    elif status_cat == 'indeterminate':
        estado = Ticket.Estado.EN_PROCESO
    else:
        estado = Ticket.Estado.ABIERTO

    return {
        'tipo': tipo,
        'prefix': prefix,
        'prioridad': prioridad,
        'modulo': modulo,
        'area_cambio': area_cambio,
        'estado': estado,
    }


def _auto_sync_from_jira(force: bool = False) -> dict:
    """
    Sincronización automática desde Jira Cloud API v3 cuando las credenciales están configuradas en .env.
    Preserva fechas históricas reales de Jira y no inyecta datos hardcodeados.
    """
    if _is_running_pytest():
        return {'synced': 0, 'skipped': 'pytest'}

    if not is_master_available():
        return {'synced': 0, 'skipped': 'master_down'}

    jcfg = _get_jira_config()
    if not jcfg['configured']:
        return {'synced': 0, 'skipped': 'not_configured'}

    throttle_key = 'sumaq_jira_auto_sync_ts'
    if not force and cache.get(throttle_key):
        return {'synced': 0, 'throttled': True}
    cache.set(throttle_key, timezone.now().isoformat(), timeout=60)

    all_issues = []
    next_page_token = None
    for _ in range(5):
        payload = {
            'jql': f"project = {jcfg['project_key']} ORDER BY created ASC",
            'maxResults': 100,
            'fields': [
                'summary', 'description', 'status', 'priority', 'issuetype',
                'created', 'updated', 'resolutiondate', 'assignee', 'reporter',
                'labels', 'components',
            ],
        }
        if next_page_token:
            payload['nextPageToken'] = next_page_token
        res = _call_jira_api('/rest/api/3/search/jql', method='POST', payload=payload)
        if not res.get('success'):
            return {'synced': 0, 'error': res.get('error') or res.get('message', 'error')}
        data = res.get('data') or {}
        all_issues.extend(data.get('issues') or [])
        next_page_token = data.get('nextPageToken')
        if not next_page_token:
            break

    synced_count = 0
    for issue in all_issues:
        j_key = issue.get('key', '').strip()
        if not j_key:
            continue
        fields = issue.get('fields') or {}
        raw_summary = (fields.get('summary') or '').strip() or j_key
        code_match = re.search(r'\[((?:INC|RFC|REQ|ACC)-\d{4}-\d+)\]', raw_summary)
        extracted_code = code_match.group(1) if code_match else ''
        clean_summary = re.sub(r'^\[(?:INC|RFC|REQ|ACC)-\d{4}-\d+\]\s*', '', raw_summary).strip() or raw_summary
        desc_text = _extract_adf_text(fields.get('description')) or clean_summary
        inferred = _infer_ticket_fields_from_jira(fields, raw_summary, desc_text)
        created_dt = _parse_jira_datetime(fields.get('created'))
        resolved_dt = _parse_jira_datetime(fields.get('resolutiondate')) if fields.get('resolutiondate') else None

        reporter = fields.get('reporter') or {}
        assignee = fields.get('assignee') or {}
        solicitante_nombre = reporter.get('displayName') or ''
        solicitante_email = reporter.get('emailAddress') or ''
        asignado_a = assignee.get('displayName') or ''
        j_url = f"{jcfg['domain']}/browse/{j_key}"

        existing = Ticket.objects.filter(jira_key=j_key).first()
        if not existing and extracted_code:
            existing = Ticket.objects.filter(codigo=extracted_code).first()

        if existing:
            changed = False
            if existing.jira_key != j_key:
                existing.jira_key = j_key
                changed = True
            if existing.jira_url != j_url:
                existing.jira_url = j_url
                changed = True
            if existing.modulo in ('', 'General') and inferred['modulo'] != 'General':
                existing.modulo = inferred['modulo']
                changed = True
            if existing.prioridad == Ticket.Prioridad.P3_MEDIA and inferred['prioridad'] != Ticket.Prioridad.P3_MEDIA:
                existing.prioridad = inferred['prioridad']
                changed = True
            if not existing.area_cambio and inferred['area_cambio']:
                existing.area_cambio = inferred['area_cambio']
                changed = True
            if asignado_a and not existing.asignado_a:
                existing.asignado_a = asignado_a
                changed = True
            if inferred['estado'] == Ticket.Estado.RESUELTO and existing.estado != Ticket.Estado.RESUELTO:
                existing.estado = Ticket.Estado.RESUELTO
                if resolved_dt and not existing.fecha_resolucion:
                    existing.fecha_resolucion = resolved_dt
                changed = True
            if changed:
                existing.save()
                synced_count += 1
        else:
            codigo = extracted_code if (extracted_code and not Ticket.objects.filter(codigo=extracted_code).exists()) else Ticket.generar_siguiente_codigo(inferred['prefix'])
            Ticket.objects.create(
                codigo=codigo,
                tipo=inferred['tipo'],
                prioridad=inferred['prioridad'],
                modulo=inferred['modulo'],
                area_cambio=inferred['area_cambio'],
                asunto=clean_summary[:255],
                descripcion=desc_text,
                solicitante_nombre=solicitante_nombre,
                solicitante_email=solicitante_email,
                estado=inferred['estado'],
                asignado_a=asignado_a,
                fecha_resolucion=resolved_dt,
                jira_key=j_key,
                jira_url=j_url,
                created_at=created_dt,
            )
            synced_count += 1

    return {'synced': synced_count, 'total_jira': len(all_issues)}


def _trigger_async_jira_sync() -> None:
    """
    Dispara la sincronización con Jira Cloud en un hilo en segundo plano (máx. 1 vez cada 60s)
    para no bloquear las respuestas HTTP de /tickets/ o /metricas/ con esperas de red externa.
    """
    if _is_running_pytest() or not is_master_available():
        return
    if not _get_jira_config().get('configured'):
        return
    if not cache.add('sumaq_jira_auto_sync_ts', timezone.now().isoformat(), timeout=60):
        return

    def _worker():
        try:
            _auto_sync_from_jira(force=True)
        except Exception:
            pass
        finally:
            close_old_connections()

    threading.Thread(target=_worker, daemon=True).start()


class TicketViewSet(viewsets.ModelViewSet):
    """
    ViewSet protegido por JWT/RBAC para Mesa de Ayuda y Control de Cambios (CAB).
    - Cualquier usuario autenticado puede crear un ticket y ver los suyos.
    - Solo SOPORTE_TI / ADMIN pueden listar todos, editar, aprobar CAB, resolver o ver métricas.
    """
    queryset = Ticket.objects.all().order_by('-created_at')
    serializer_class = TicketSerializer
    pagination_class = None

    def get_permissions(self):
        if self.action in ('create', 'list', 'retrieve'):
            return [IsAuthenticated()]
        return [IsTIOrAdminUserRole()]

    def get_object(self):
        lookup_url_kwarg = self.lookup_url_kwarg or self.lookup_field
        val = self.kwargs[lookup_url_kwarg]
        if str(val).isdigit():
            obj = Ticket.objects.filter(pk=val).first()
        else:
            obj = Ticket.objects.filter(codigo=val).first() or Ticket.objects.filter(codigo__iexact=val).first()
        if not obj:
            raise Http404(f'Ticket no encontrado con identificador {val}')
        user = self.request.user
        if user.rol not in ('ADMIN', 'SOPORTE_TI') and obj.solicitante_email != user.email:
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied('No tiene permisos para acceder a este ticket.')
        return obj

    def get_queryset(self):
        user = self.request.user
        if self.action == 'list' and user.rol in ('ADMIN', 'SOPORTE_TI'):
            _trigger_async_jira_sync()
        qs = super().get_queryset()
        if user.rol not in ('ADMIN', 'SOPORTE_TI'):
            qs = qs.filter(solicitante_email=user.email)

        tipo = self.request.query_params.get('tipo')
        estado = self.request.query_params.get('estado')
        prioridad = self.request.query_params.get('prioridad')
        area_cambio = self.request.query_params.get('area_cambio')
        tipo_cambio = self.request.query_params.get('tipo_cambio')
        search = self.request.query_params.get('search')

        if tipo and tipo != 'TODOS':
            qs = qs.filter(tipo=tipo)
        if estado and estado != 'TODOS':
            qs = qs.filter(estado=estado)
        if prioridad and prioridad != 'TODOS':
            qs = qs.filter(prioridad=prioridad)
        if area_cambio and area_cambio != 'TODOS':
            qs = qs.filter(area_cambio=area_cambio)
        if tipo_cambio and tipo_cambio != 'TODOS':
            qs = qs.filter(tipo_cambio=tipo_cambio)
        if search:
            qs = qs.filter(
                models.Q(asunto__icontains=search)
                | models.Q(descripcion__icontains=search)
                | models.Q(codigo__icontains=search)
                | models.Q(solicitante_nombre__icontains=search)
                | models.Q(modulo__icontains=search)
                | models.Q(jira_key__icontains=search)
                | models.Q(kdb_codigo__icontains=search)
            )
        return qs

    def create(self, request, *args, **kwargs):
        serializer = TicketCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        tipo = data.get('tipo', Ticket.Tipo.SOLICITUD_SERVICIO)
        prefix_map = {
            Ticket.Tipo.INCIDENCIA: 'INC',
            Ticket.Tipo.SOLICITUD_CAMBIO: 'RFC',
            Ticket.Tipo.SOLICITUD_ACCESO: 'ACC',
        }
        codigo = Ticket.generar_siguiente_codigo(prefix_map.get(tipo, 'REQ'))

        user = request.user
        solicitante_nombre = (data.get('solicitante_nombre') or getattr(user, 'nombre_completo', '') or user.email).strip()
        solicitante_email = (data.get('solicitante_email') or user.email or '').strip()
        solicitante_rol = (data.get('solicitante_rol') or getattr(user, 'rol', '') or '').strip()

        ticket = Ticket.objects.create(
            codigo=codigo,
            tipo=tipo,
            prioridad=data.get('prioridad', Ticket.Prioridad.P3_MEDIA),
            modulo=data.get('modulo', 'General'),
            asunto=data['asunto'],
            descripcion=data['descripcion'],
            solicitante_nombre=solicitante_nombre,
            solicitante_email=solicitante_email,
            solicitante_rol=solicitante_rol,
            asignado_a=data.get('asignado_a', ''),
            kdb_codigo=data.get('kdb_codigo', ''),
            area_cambio=data.get('area_cambio'),
            tipo_cambio=data.get('tipo_cambio'),
            impacto_riesgo=data.get('impacto_riesgo'),
            ventana_mantenimiento=data.get('ventana_mantenimiento', ''),
            plan_rollback=data.get('plan_rollback', ''),
        )
        _create_jira_issue_for_ticket(ticket)
        return Response(TicketSerializer(ticket).data, status=status.HTTP_201_CREATED)

    def partial_update(self, request, *args, **kwargs):
        ticket = self.get_object()
        data = request.data
        jcfg = _get_jira_config()

        if 'estado' in data:
            nuevo_estado = data['estado']
            if nuevo_estado in dict(Ticket.Estado.choices):
                ticket.estado = nuevo_estado
                if nuevo_estado == Ticket.Estado.RESUELTO and not ticket.fecha_resolucion:
                    ticket.fecha_resolucion = timezone.now()

        for camel, snake in [
            ('asignadoA', 'asignado_a'),
            ('resolucionTecnica', 'resolucion_tecnica'),
            ('githubUrl', 'github_url'),
            ('kdbCodigo', 'kdb_codigo'),
            ('prioridad', 'prioridad'),
            ('modulo', 'modulo'),
            ('asunto', 'asunto'),
            ('descripcion', 'descripcion'),
            ('areaCambio', 'area_cambio'),
            ('tipoCambio', 'tipo_cambio'),
            ('impactoRiesgo', 'impacto_riesgo'),
            ('ventanaMantenimiento', 'ventana_mantenimiento'),
            ('planRollback', 'plan_rollback'),
        ]:
            if snake in data:
                setattr(ticket, snake, data[snake])
            elif camel in data:
                setattr(ticket, camel if hasattr(ticket, camel) else snake, data[camel])

        j_key_val = data.get('jira_key') if 'jira_key' in data else data.get('jiraKey')
        if j_key_val is not None:
            j_key = str(j_key_val).strip().upper()
            ticket.jira_key = j_key
            if j_key and jcfg['domain']:
                ticket.jira_url = f"{jcfg['domain']}/browse/{j_key}"

        ticket.save()
        return Response(TicketSerializer(ticket).data, status=status.HTTP_200_OK)

    def update(self, request, *args, **kwargs):
        return self.partial_update(request, *args, **kwargs)

    @action(detail=True, methods=['post'], url_path='aprobar')
    def aprobar(self, request, pk=None):
        ticket = self.get_object()
        serializer = TicketAprobarSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        aprobador = (
            serializer.validated_data.get('aprobador_nombre')
            or request.user.nombre_completo
            or request.user.email
        ).strip()

        ticket.aprobado_por_gerencia = True
        ticket.aprobador_nombre = aprobador
        ticket.fecha_aprobacion = timezone.now()
        ticket.estado = Ticket.Estado.APROBADO
        ticket.save()

        if ticket.jira_key:
            comment_payload = {
                'body': {
                    'type': 'doc',
                    'version': 1,
                    'content': [
                        {
                            'type': 'paragraph',
                            'content': [
                                {
                                    'type': 'text',
                                    'text': f"[APROBACIÓN] Solicitud {ticket.codigo} aprobada por {aprobador} el {ticket.fecha_aprobacion.strftime('%Y-%m-%d %H:%M:%S')}.",
                                }
                            ],
                        }
                    ],
                }
            }
            _call_jira_api(f'/rest/api/3/issue/{ticket.jira_key}/comment', method='POST', payload=comment_payload)

        return Response(
            {
                'success': True,
                'message': f'Ticket {ticket.codigo} aprobado por {aprobador}.',
                'ticket': TicketSerializer(ticket).data,
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=['post'], url_path='cab-aprobar')
    def cab_aprobar(self, request, pk=None):
        ticket = self.get_object()
        serializer = TicketCabAprobarSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        cab_aprobador = (data.get('cab_aprobador') or request.user.nombre_completo or request.user.email).strip()
        cab_acta = (data.get('cab_acta') or '').strip() or Ticket.generar_siguiente_acta_cab()

        ticket.cab_aprobado_por = cab_aprobador
        ticket.cab_acta_numero = cab_acta
        ticket.cab_fecha_aprobacion = timezone.now()
        ticket.aprobado_por_gerencia = True
        ticket.aprobador_nombre = cab_aprobador
        ticket.estado = Ticket.Estado.APROBADO
        ticket.save()

        if ticket.jira_key:
            comment_payload = {
                'body': {
                    'type': 'doc',
                    'version': 1,
                    'content': [
                        {
                            'type': 'paragraph',
                            'content': [
                                {
                                    'type': 'text',
                                    'text': (
                                        f"[APROBACIÓN CAB] Solicitud de cambio {ticket.codigo} aprobada por {cab_aprobador}. "
                                        f"Acta: {cab_acta}. Ventana: {ticket.ventana_mantenimiento or 'Por coordinar'}."
                                    ),
                                }
                            ],
                        }
                    ],
                }
            }
            _call_jira_api(f'/rest/api/3/issue/{ticket.jira_key}/comment', method='POST', payload=comment_payload)

        return Response(
            {
                'success': True,
                'message': f'Solicitud {ticket.codigo} aprobada por {cab_aprobador} ({cab_acta}).',
                'ticket': TicketSerializer(ticket).data,
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=['patch', 'post'], url_path='resolver')
    def resolver(self, request, pk=None):
        ticket = self.get_object()
        serializer = TicketResolverSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        jcfg = _get_jira_config()

        ticket.estado = Ticket.Estado.RESUELTO
        ticket.resolucion_tecnica = data['resolucion_tecnica'].strip()
        ticket.fecha_resolucion = timezone.now()
        ticket.asignado_a = (data.get('asignado_a') or ticket.asignado_a or request.user.nombre_completo or request.user.email).strip()

        if data.get('github_url'):
            ticket.github_url = data['github_url']
        if data.get('kdb_codigo') is not None:
            ticket.kdb_codigo = data['kdb_codigo'].strip()
        elif request.data.get('kdbCodigo') is not None:
            ticket.kdb_codigo = str(request.data.get('kdbCodigo')).strip()
        if data.get('jira_key'):
            j_key = data['jira_key'].strip().upper()
            ticket.jira_key = j_key
            if jcfg['domain']:
                ticket.jira_url = f"{jcfg['domain']}/browse/{j_key}"

        ticket.save()

        if ticket.jira_key:
            comment_payload = {
                'body': {
                    'type': 'doc',
                    'version': 1,
                    'content': [
                        {
                            'type': 'paragraph',
                            'content': [
                                {
                                    'type': 'text',
                                    'text': f"[RESOLUCIÓN] {ticket.resolucion_tecnica} | Responsable: {ticket.asignado_a} | KDB: {ticket.kdb_codigo or 'N/A'}.",
                                }
                            ],
                        }
                    ],
                }
            }
            _call_jira_api(f'/rest/api/3/issue/{ticket.jira_key}/comment', method='POST', payload=comment_payload)

        return Response(
            {
                'success': True,
                'message': f'Ticket {ticket.codigo} resuelto.',
                'ticket': TicketSerializer(ticket).data,
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=['get'], url_path='metricas')
    def metricas(self, request):
        _trigger_async_jira_sync()

        total = Ticket.objects.count()
        abiertos = Ticket.objects.filter(estado=Ticket.Estado.ABIERTO).count()
        en_proceso = Ticket.objects.filter(estado=Ticket.Estado.EN_PROCESO).count()
        pendientes_aprobacion = Ticket.objects.filter(estado=Ticket.Estado.PENDIENTE_APROBACION).count()
        aprobados = Ticket.objects.filter(estado=Ticket.Estado.APROBADO).count()
        resueltos = Ticket.objects.filter(estado=Ticket.Estado.RESUELTO).count()

        total_rfcs = Ticket.objects.filter(tipo=Ticket.Tipo.SOLICITUD_CAMBIO).count()
        rfcs_aprobados = Ticket.objects.filter(tipo=Ticket.Tipo.SOLICITUD_CAMBIO, estado=Ticket.Estado.APROBADO).count()
        rfcs_pendientes = Ticket.objects.filter(tipo=Ticket.Tipo.SOLICITUD_CAMBIO, estado=Ticket.Estado.PENDIENTE_APROBACION).count()

        tickets_resueltos_objs = list(Ticket.objects.filter(estado=Ticket.Estado.RESUELTO, fecha_resolucion__isnull=False))
        sla_cumplidos = sum(
            1 for t in tickets_resueltos_objs
            if not t.sla_fecha_limite or t.fecha_resolucion <= t.sla_fecha_limite
        )
        sla_pct = round((sla_cumplidos / len(tickets_resueltos_objs)) * 100, 1) if tickets_resueltos_objs else None

        incidencias_qs = Ticket.objects.exclude(tipo=Ticket.Tipo.SOLICITUD_CAMBIO)
        modulo_counts = list(incidencias_qs.values('modulo').annotate(count=Count('id')).order_by('-count'))
        total_incidencias = incidencias_qs.count()
        incidencias_por_modulo = [
            {
                'modulo': row['modulo'],
                'count': row['count'],
                'percentage': round((row['count'] / total_incidencias) * 100, 1) if total_incidencias > 0 else 0.0,
            }
            for row in modulo_counts
        ]

        last_inc = incidencias_qs.order_by('-created_at').first()
        ultima_incidencia = None
        if last_inc:
            ultima_incidencia = {
                'codigo': last_inc.codigo,
                'asunto': last_inc.asunto,
                'modulo': last_inc.modulo,
                'tipo': last_inc.tipo,
                'prioridad': last_inc.prioridad,
                'estado': last_inc.estado,
                'solicitante': last_inc.solicitante_nombre,
                'jira_key': last_inc.jira_key,
                'kdb_codigo': last_inc.kdb_codigo,
                'created_at': last_inc.created_at.strftime('%Y-%m-%d %H:%M') if last_inc.created_at else '',
            }

        ultimo_cambio_por_area = {}
        for area_val in (
            Ticket.AreaCambio.INFRAESTRUCTURA,
            Ticket.AreaCambio.APLICACIONES,
            Ticket.AreaCambio.DOCUMENTACION,
            Ticket.AreaCambio.CALENDARIO,
        ):
            c = Ticket.objects.filter(tipo=Ticket.Tipo.SOLICITUD_CAMBIO, area_cambio=area_val).order_by('-created_at').first()
            ultimo_cambio_por_area[area_val] = (
                {
                    'codigo': c.codigo,
                    'asunto': c.asunto,
                    'tipo_cambio': c.tipo_cambio,
                    'impacto_riesgo': c.impacto_riesgo,
                    'estado': c.estado,
                    'cab_acta_numero': c.cab_acta_numero or '',
                    'cab_aprobado_por': c.cab_aprobado_por or '',
                    'fecha': c.created_at.strftime('%Y-%m-%d %H:%M') if c.created_at else '',
                }
                if c
                else None
            )

        # Problemas recurrentes calculados exclusivamente desde registros reales en BD y KDB
        problemas_detectados = []
        for row in modulo_counts:
            if row['count'] >= 2:
                mod_name = row['modulo']
                tickets_mod = incidencias_qs.filter(modulo=mod_name)
                tickets_rel = list(tickets_mod.values_list('codigo', flat=True)[:6])
                kdb_code = tickets_mod.exclude(kdb_codigo='').values_list('kdb_codigo', flat=True).first() or ''
                first_kw = mod_name.split('&')[0].strip().split()[0] if mod_name else ''
                kdb_obj = (
                    (KdbArticle.objects.filter(codigo=kdb_code).first() if kdb_code else None)
                    or KdbArticle.objects.filter(modulo__icontains=mod_name, activo=True).first()
                    or (KdbArticle.objects.filter(modulo__icontains=first_kw, activo=True).first() if first_kw else None)
                )
                rfc_rel = (
                    Ticket.objects.filter(tipo=Ticket.Tipo.SOLICITUD_CAMBIO, modulo__icontains=mod_name).order_by('-created_at').first()
                    or (Ticket.objects.filter(tipo=Ticket.Tipo.SOLICITUD_CAMBIO, modulo__icontains=first_kw).order_by('-created_at').first() if first_kw else None)
                )
                fallback_rca = (
                    f"Se detectaron {row['count']} requerimientos/incidentes recurrentes en '{mod_name}' "
                    f"({', '.join(tickets_rel[:3])}). Se requiere correlación en base de conocimiento KEDB y revisión preventiva."
                )
                fallback_sol = "Ejecutar protocolo operativo del subsistema y documentar solución permanente en el catálogo KDB."
                problemas_detectados.append({
                    'modulo': mod_name,
                    'incidencias_count': row['count'],
                    'sugerencia_itil': kdb_obj.causa_raiz if kdb_obj else fallback_rca,
                    'solucion_kedb': kdb_obj.solucion_workaround if kdb_obj else fallback_sol,
                    'kdb_codigo': kdb_obj.codigo if kdb_obj else kdb_code,
                    'kdb_titulo': kdb_obj.titulo if kdb_obj else '',
                    'rfc_codigo': rfc_rel.codigo if rfc_rel else '',
                    'estado_problema': 'ANALISIS_CAUSA_RAIZ',
                    'tickets_relacionados': tickets_rel,
                })

        pendientes_qs = incidencias_qs.filter(
            estado__in=[Ticket.Estado.ABIERTO, Ticket.Estado.EN_PROCESO, Ticket.Estado.PENDIENTE_APROBACION]
        ).order_by('-prioridad', 'sla_fecha_limite')[:10]

        incidencias_pendientes = [
            {
                'codigo': p.codigo,
                'asunto': p.asunto,
                'modulo': p.modulo,
                'tipo': p.tipo,
                'prioridad': p.prioridad,
                'estado': p.estado,
                'solicitante': p.solicitante_nombre,
                'jira_key': p.jira_key,
                'kdb_codigo': p.kdb_codigo,
                'sla_fecha_limite': p.sla_fecha_limite.strftime('%Y-%m-%d %H:%M') if p.sla_fecha_limite else '',
            }
            for p in pendientes_qs
        ]

        meses_es = {
            1: 'ene', 2: 'feb', 3: 'mar', 4: 'abr', 5: 'may', 6: 'jun',
            7: 'jul', 8: 'ago', 9: 'sep', 10: 'oct', 11: 'nov', 12: 'dic',
        }
        date_buckets = {}
        for t_obj in Ticket.objects.all().order_by('created_at'):
            dt = t_obj.created_at or timezone.now()
            day_key = dt.strftime('%Y-%m-%d')
            label = f"{dt.day:02d} {meses_es.get(dt.month, 'mes')} {dt.year}"
            if day_key not in date_buckets:
                date_buckets[day_key] = {'fecha': day_key, 'label': label, 'count': 0}
            date_buckets[day_key]['count'] += 1
        evolucion_temporal = list(date_buckets.values())

        # Matriz de técnicos derivada 100% dinámicamente de los tickets asignados en BD
        tech_map = {}
        for t_obj in Ticket.objects.exclude(asignado_a=''):
            nombre = t_obj.asignado_a.strip()
            if not nombre:
                continue
            if nombre not in tech_map:
                tech_map[nombre] = {
                    'nombre': nombre,
                    'rol': 'Especialista TI',
                    'area': t_obj.modulo,
                    'total': 0,
                    'resueltos': 0,
                    'en_curso': 0,
                    'sla_ok': 0,
                    'sla_eval': 0,
                    'is_cab': False,
                }
            entry = tech_map[nombre]
            entry['total'] += 1
            if t_obj.estado in (Ticket.Estado.RESUELTO, Ticket.Estado.APROBADO):
                entry['resueltos'] += 1
                if t_obj.fecha_resolucion:
                    entry['sla_eval'] += 1
                    if not t_obj.sla_fecha_limite or t_obj.fecha_resolucion <= t_obj.sla_fecha_limite:
                        entry['sla_ok'] += 1
            else:
                entry['en_curso'] += 1

        matriz_tecnicos = [
            {
                'nombre': e['nombre'],
                'rol': e['rol'],
                'area': e['area'],
                'total': e['total'],
                'resueltos': e['resueltos'],
                'en_curso': e['en_curso'],
                'is_cab': e['is_cab'],
                'sla_pct': round((e['sla_ok'] / e['sla_eval']) * 100, 1) if e['sla_eval'] > 0 else None,
            }
            for e in sorted(tech_map.values(), key=lambda x: x['total'], reverse=True)
        ]

        return Response({
            'total': total,
            'abiertos': abiertos,
            'en_proceso': en_proceso,
            'pendientes_aprobacion': pendientes_aprobacion,
            'aprobados': aprobados,
            'resueltos': resueltos,
            'sla_cumplimiento_porcentaje': sla_pct,
            'total_rfcs': total_rfcs,
            'rfcs_aprobados': rfcs_aprobados,
            'rfcs_pendientes': rfcs_pendientes,
            'incidencias_por_modulo': incidencias_por_modulo,
            'ultima_incidencia': ultima_incidencia,
            'ultimo_cambio_por_area': ultimo_cambio_por_area,
            'problemas_detectados': problemas_detectados,
            'incidencias_pendientes': incidencias_pendientes,
            'evolucion_temporal': evolucion_temporal,
            'matriz_tecnicos': matriz_tecnicos,
        })


class KdbArticleViewSet(viewsets.ModelViewSet):
    queryset = KdbArticle.objects.all().order_by('codigo')
    serializer_class = KdbArticleSerializer
    permission_classes = [IsTIOrAdminUserRole]
    pagination_class = None

    def get_object(self):
        lookup_url_kwarg = self.lookup_url_kwarg or self.lookup_field
        val = self.kwargs[lookup_url_kwarg]
        if str(val).isdigit():
            obj = KdbArticle.objects.filter(pk=val).first()
        else:
            obj = KdbArticle.objects.filter(codigo=val).first() or KdbArticle.objects.filter(codigo__iexact=val).first()
        if not obj:
            raise Http404(f'Artículo KDB no encontrado: {val}')
        return obj

    def get_queryset(self):
        qs = super().get_queryset()
        categoria = self.request.query_params.get('categoria')
        search = self.request.query_params.get('search')
        if categoria and categoria != 'TODOS':
            qs = qs.filter(categoria=categoria)
        if search:
            qs = qs.filter(
                models.Q(codigo__icontains=search)
                | models.Q(titulo__icontains=search)
                | models.Q(modulo__icontains=search)
                | models.Q(sintoma__icontains=search)
                | models.Q(causa_raiz__icontains=search)
                | models.Q(solucion_workaround__icontains=search)
            )
        return qs

    def perform_create(self, serializer):
        codigo = serializer.validated_data.get('codigo') or KdbArticle.generar_siguiente_codigo()
        serializer.save(codigo=codigo)


class JiraConfigStatusView(APIView):
    """Devuelve únicamente el estado de configuración Jira en servidor sin exponer jamás el API token."""
    permission_classes = [IsTIOrAdminUserRole]

    def get(self, request):
        jcfg = _get_jira_config()
        return Response({
            'configured': jcfg['configured'],
            'domain': jcfg['domain'],
            'email': jcfg['email'],
            'project_key': jcfg['project_key'],
        })


class JiraTestConnectionView(APIView):
    permission_classes = [IsTIOrAdminUserRole]

    def post(self, request):
        jcfg = _get_jira_config()
        if not jcfg['configured']:
            return Response(
                {
                    'success': False,
                    'configured': False,
                    'error': 'Jira Cloud no está configurado en las variables de entorno del servidor (JIRA_BASE_URL, JIRA_USER_EMAIL, JIRA_API_TOKEN, JIRA_PROJECT_KEY).',
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        res = _call_jira_api('/rest/api/3/myself', method='GET', allow_in_test=True)
        if res.get('success'):
            sync_info = _auto_sync_from_jira(force=True)
            data = res.get('data') or {}
            return Response({
                'success': True,
                'configured': True,
                'message': f"Conectado como {data.get('displayName', jcfg['email'])} ({jcfg['domain']}).",
                'sync': sync_info,
            })
        return Response(
            {
                'success': False,
                'error': res.get('error') or res.get('message') or 'No se pudo autenticar contra Jira Cloud.',
            },
            status=status.HTTP_400_BAD_REQUEST,
        )


def _classify_by_policy(val: float | None, policy: MonitoringPolicy | None) -> str:
    if val is None:
        return MonitoringEvent.Nivel.ERROR
    if not policy:
        if val > 95.0:
            return MonitoringEvent.Nivel.CRITICAL
        if val >= 85.0:
            return MonitoringEvent.Nivel.ERROR
        if val >= 75.0:
            return MonitoringEvent.Nivel.WARNING
        return MonitoringEvent.Nivel.INFO
    if val > policy.umbral_error_max:
        return MonitoringEvent.Nivel.CRITICAL
    if val > policy.umbral_warning_max:
        return MonitoringEvent.Nivel.ERROR
    if val > policy.umbral_info_max:
        return MonitoringEvent.Nivel.WARNING
    return MonitoringEvent.Nivel.INFO


def _measure_live_host_telemetry() -> dict:
    """Lee métricas reales de CPU, RAM, Disco, BD y Redis mediante psutil y sockets reales. Cero valores inventados."""
    policies = {p.codigo: p for p in MonitoringPolicy.objects.filter(activo=True)}

    # 1. CPU real
    cpu_ok = True
    cpu_pct = None
    cpu_cores = None
    try:
        cpu_pct = round(psutil.cpu_percent(interval=0.15), 1)
        cpu_cores = psutil.cpu_count(logical=True)
    except Exception:
        cpu_ok = False

    # 2. RAM real
    mem_ok = True
    mem_total_gb = None
    mem_used_gb = None
    mem_free_gb = None
    mem_used_pct = None
    try:
        vm = psutil.virtual_memory()
        mem_total_gb = round(vm.total / (1024 ** 3), 2)
        mem_used_gb = round(vm.used / (1024 ** 3), 2)
        mem_free_gb = round(vm.available / (1024 ** 3), 2)
        mem_used_pct = round(vm.percent, 1)
    except Exception:
        mem_ok = False

    # 3. Disco real
    disk_ok = True
    disk_total_gb = None
    disk_used_gb = None
    disk_free_gb = None
    disk_used_pct = None
    try:
        disk = shutil.disk_usage(os.getcwd())
        disk_total_gb = round(disk.total / (1024 ** 3), 2)
        disk_used_gb = round(disk.used / (1024 ** 3), 2)
        disk_free_gb = round(disk.free / (1024 ** 3), 2)
        disk_used_pct = round((disk.used / disk.total) * 100.0, 1) if disk.total > 0 else 0.0
    except Exception:
        disk_ok = False

    # 4. Base de datos real
    db_ok = True
    db_latency_ms = None
    db_engine = connection.vendor
    if not is_master_available():
        db_ok = False
    else:
        try:
            t0 = time.perf_counter()
            with connection.cursor() as cur:
                cur.execute('SELECT 1')
                cur.fetchone()
            db_latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        except Exception:
            db_ok = False

    # 5. Redis / Caché real
    redis_info = _probe_redis_real()

    return {
        'cpu': {
            'online': cpu_ok,
            'used_pct': cpu_pct,
            'cores': cpu_cores,
            'nivel': _classify_by_policy(cpu_pct, policies.get('POL-CPU')),
            'policy': policies.get('POL-CPU'),
        },
        'memory': {
            'online': mem_ok,
            'total_gb': mem_total_gb,
            'used_gb': mem_used_gb,
            'free_gb': mem_free_gb,
            'used_pct': mem_used_pct,
            'nivel': _classify_by_policy(mem_used_pct, policies.get('POL-RAM')),
            'policy': policies.get('POL-RAM'),
        },
        'disk': {
            'online': disk_ok,
            'total_gb': disk_total_gb,
            'used_gb': disk_used_gb,
            'free_gb': disk_free_gb,
            'used_pct': disk_used_pct,
            'nivel': _classify_by_policy(disk_used_pct, policies.get('POL-DISK')),
            'policy': policies.get('POL-DISK'),
        },
        'database': {
            'online': db_ok,
            'engine': db_engine,
            'latency_ms': db_latency_ms,
            'nivel': _classify_by_policy(db_latency_ms, policies.get('POL-DB-LAT')) if db_ok else MonitoringEvent.Nivel.CRITICAL,
            'policy': policies.get('POL-DB-LAT'),
        },
        'cache_api': {
            'online': redis_info['online'],
            'configurado': redis_info['configurado'],
            'latency_ms': redis_info['latencia_ms'],
            'aof_enabled': redis_info['aof_enabled'],
            'persistencia': redis_info['persistencia'],
            'detalle': redis_info['detalle'],
            'nivel': (
                MonitoringEvent.Nivel.INFO
                if redis_info['online'] and redis_info['aof_enabled']
                else (MonitoringEvent.Nivel.WARNING if redis_info['online'] or not redis_info['configurado'] else MonitoringEvent.Nivel.ERROR)
            ),
        },
    }


class MonitoringPolicyViewSet(viewsets.ModelViewSet):
    queryset = MonitoringPolicy.objects.all().order_by('id')
    serializer_class = MonitoringPolicySerializer
    permission_classes = [IsTIOrAdminUserRole]
    pagination_class = None


class MonitoringEventViewSet(viewsets.ModelViewSet):
    queryset = MonitoringEvent.objects.all().order_by('-created_at', '-id')
    serializer_class = MonitoringEventSerializer
    permission_classes = [IsTIOrAdminUserRole]
    pagination_class = None

    def get_queryset(self):
        qs = super().get_queryset()
        nivel = self.request.query_params.get('nivel')
        componente = self.request.query_params.get('componente')
        genera_incidente = self.request.query_params.get('genera_incidente')
        estado = self.request.query_params.get('estado')
        search = self.request.query_params.get('search')

        if nivel and nivel != 'TODOS':
            qs = qs.filter(nivel=nivel)
        if componente and componente != 'TODOS':
            qs = qs.filter(componente=componente)
        if estado and estado != 'TODOS':
            qs = qs.filter(estado=estado)
        if genera_incidente in ('true', 'True', '1'):
            qs = qs.filter(genera_incidente=True)
        elif genera_incidente in ('false', 'False', '0'):
            qs = qs.filter(genera_incidente=False)
        if search:
            qs = qs.filter(
                models.Q(codigo__icontains=search)
                | models.Q(metrica__icontains=search)
                | models.Q(descripcion__icontains=search)
                | models.Q(ticket_codigo__icontains=search)
                | models.Q(responsable__icontains=search)
            )
        return qs

    @action(detail=False, methods=['get'], url_path='health')
    def health(self, request):
        live = _measure_live_host_telemetry()
        all_events = MonitoringEvent.objects.all()
        policies_qs = MonitoringPolicy.objects.filter(activo=True).order_by('id')

        return Response({
            'timestamp': timezone.now().strftime('%Y-%m-%d %H:%M:%S'),
            'servicios': {
                'cpu': {
                    'online': live['cpu']['online'],
                    'used_pct': live['cpu']['used_pct'],
                    'cores': live['cpu']['cores'],
                    'nivel': live['cpu']['nivel'],
                },
                'database': {
                    'online': live['database']['online'],
                    'engine': live['database']['engine'],
                    'latency_ms': live['database']['latency_ms'],
                    'nivel': live['database']['nivel'],
                },
                'cache_api': live['cache_api'],
                'memory': {
                    'online': live['memory']['online'],
                    'total_gb': live['memory']['total_gb'],
                    'used_gb': live['memory']['used_gb'],
                    'free_gb': live['memory']['free_gb'],
                    'used_pct': live['memory']['used_pct'],
                    'nivel': live['memory']['nivel'],
                },
                'disk': {
                    'online': live['disk']['online'],
                    'total_gb': live['disk']['total_gb'],
                    'used_gb': live['disk']['used_gb'],
                    'free_gb': live['disk']['free_gb'],
                    'used_pct': live['disk']['used_pct'],
                    'nivel': live['disk']['nivel'],
                },
            },
            'resumen_eventos': {
                'total': all_events.count(),
                'info': all_events.filter(nivel=MonitoringEvent.Nivel.INFO).count(),
                'warning': all_events.filter(nivel=MonitoringEvent.Nivel.WARNING).count(),
                'error': all_events.filter(nivel=MonitoringEvent.Nivel.ERROR).count(),
                'critical': all_events.filter(nivel=MonitoringEvent.Nivel.CRITICAL).count(),
                'incidentes_generados': all_events.filter(genera_incidente=True).count(),
                'activos': all_events.filter(estado__in=[MonitoringEvent.Estado.ACTIVO, MonitoringEvent.Estado.ESCALADO]).count(),
                'mitigados': all_events.filter(estado__in=[MonitoringEvent.Estado.MITIGADO, MonitoringEvent.Estado.CERRADO]).count(),
            },
            'politicas_monitoreo': MonitoringPolicySerializer(policies_qs, many=True).data,
        })

    @action(detail=False, methods=['post'], url_path='capture-live')
    def capture_live(self, request):
        """
        Ejecuta una captura real de CPU, RAM, Disco, Latencia BD y Redis en el servidor,
        evalúa cada lectura contra las MonitoringPolicy en BD y registra eventos reales.
        Si alguna métrica real alcanza ERROR o CRITICAL, crea automáticamente un Ticket INC.
        """
        live = _measure_live_host_telemetry()
        operador = request.user.nombre_completo or request.user.email
        probes = [
            (
                MonitoringEvent.Componente.HOST_SISTEMA,
                'Uso de CPU del Servidor',
                live['cpu']['used_pct'],
                '%',
                live['cpu']['nivel'],
                live['cpu']['policy'],
            ),
            (
                MonitoringEvent.Componente.HOST_SISTEMA,
                'Consumo de Memoria RAM',
                live['memory']['used_pct'],
                '%',
                live['memory']['nivel'],
                live['memory']['policy'],
            ),
            (
                MonitoringEvent.Componente.HOST_SISTEMA,
                'Ocupación de Almacenamiento en Disco',
                live['disk']['used_pct'],
                '%',
                live['disk']['nivel'],
                live['disk']['policy'],
            ),
            (
                MonitoringEvent.Componente.MYSQL_MASTER,
                'Latencia de Base de Datos',
                live['database']['latency_ms'],
                'ms',
                live['database']['nivel'],
                live['database']['policy'],
            ),
        ]

        created_events = []
        created_tickets = []

        for comp, metrica, val, unidad, nivel, policy in probes:
            genera_incidente = nivel in (MonitoringEvent.Nivel.ERROR, MonitoringEvent.Nivel.CRITICAL)
            impacto = (
                MonitoringEvent.NivelImpacto.ALTO
                if nivel == MonitoringEvent.Nivel.CRITICAL
                else (MonitoringEvent.NivelImpacto.MEDIO if nivel == MonitoringEvent.Nivel.ERROR else MonitoringEvent.NivelImpacto.BAJO)
            )
            urgencia = (
                MonitoringEvent.NivelUrgencia.ALTA
                if genera_incidente
                else (MonitoringEvent.NivelUrgencia.MEDIA if nivel == MonitoringEvent.Nivel.WARNING else MonitoringEvent.NivelUrgencia.BAJA)
            )
            prioridad = MonitoringEvent.calcular_prioridad_matriz(impacto, urgencia) if genera_incidente else 'N/A'
            val_txt = f"{val}{unidad}" if val is not None else 'SIN_DATO'
            umbral_txt = (
                f"Info <= {policy.umbral_info_max}{policy.unidad} | Warn <= {policy.umbral_warning_max}{policy.unidad} | "
                f"Error <= {policy.umbral_error_max}{policy.unidad} | Crítico > {policy.umbral_error_max}{policy.unidad}"
                if policy
                else 'Umbral estándar'
            )

            ticket_obj = None
            if genera_incidente:
                t_code = Ticket.generar_siguiente_codigo('INC')
                ticket_obj = Ticket.objects.create(
                    codigo=t_code,
                    tipo=Ticket.Tipo.INCIDENCIA,
                    prioridad=prioridad,
                    modulo=dict(MonitoringEvent.Componente.choices).get(comp, comp),
                    asunto=f"[{nivel}] {metrica}: {val_txt}",
                    descripcion=f"Incidente generado automáticamente por captura de telemetría real ({val_txt}). Umbral: {umbral_txt}.",
                    solicitante_nombre=operador,
                    solicitante_email=request.user.email,
                    solicitante_rol=request.user.rol,
                    estado=Ticket.Estado.ABIERTO,
                )
                _create_jira_issue_for_ticket(ticket_obj)
                created_tickets.append(TicketSerializer(ticket_obj).data)

            ev = MonitoringEvent.objects.create(
                codigo=MonitoringEvent.generar_siguiente_codigo(),
                nivel=nivel,
                componente=comp,
                metrica=metrica,
                valor_registrado=val_txt,
                valor_numerico=float(val) if val is not None else 0.0,
                umbral_referencia=umbral_txt,
                descripcion=f"Captura real ejecutada por {operador}: {metrica} = {val_txt}.",
                proceso_negocio='Operación General Spa',
                genera_incidente=genera_incidente,
                justificacion_incidente=(
                    f"Lectura real ({val_txt}) superó el umbral configurado."
                    if genera_incidente
                    else f"Lectura real ({val_txt}) dentro de rango operativo."
                ),
                impacto=impacto,
                urgencia=urgencia,
                prioridad_asignada=prioridad,
                responsable=operador,
                accion_respuesta='Incidente escalado automáticamente.' if genera_incidente else 'Registro de telemetría real.',
                tiempo_respuesta_max='5 min' if nivel == MonitoringEvent.Nivel.CRITICAL else '15 min',
                estado=MonitoringEvent.Estado.ESCALADO if genera_incidente else MonitoringEvent.Estado.CERRADO,
                ticket_vinculado=ticket_obj,
                ticket_codigo=ticket_obj.codigo if ticket_obj else '',
            )
            created_events.append(MonitoringEventSerializer(ev).data)

        return Response(
            {
                'success': True,
                'eventos_registrados': len(created_events),
                'incidentes_generados': len(created_tickets),
                'eventos': created_events,
                'tickets': created_tickets,
            },
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=['post', 'patch'], url_path='mitigar')
    def mitigar(self, request, pk=None):
        ev = self.get_object()
        nuevo_estado = request.data.get('estado', MonitoringEvent.Estado.MITIGADO)
        if nuevo_estado in dict(MonitoringEvent.Estado.choices):
            ev.estado = nuevo_estado
        if request.data.get('accion_respuesta'):
            ev.accion_respuesta = str(request.data['accion_respuesta']).strip()
        ev.save()
        return Response(
            {
                'success': True,
                'message': f'Evento {ev.codigo} actualizado a {ev.get_estado_display()}.',
                'evento': MonitoringEventSerializer(ev).data,
            },
            status=status.HTTP_200_OK,
        )


class CriticalServiceConfigViewSet(viewsets.ModelViewSet):
    queryset = CriticalServiceConfig.objects.all().order_by('orden', 'id')
    serializer_class = CriticalServiceConfigSerializer
    permission_classes = [IsTIOrAdminUserRole]
    pagination_class = None


class DrpProtocolStepViewSet(viewsets.ModelViewSet):
    queryset = DrpProtocolStep.objects.all().order_by('orden', 'id')
    serializer_class = DrpProtocolStepSerializer
    permission_classes = [IsTIOrAdminUserRole]
    pagination_class = None


class ContinuityViewSet(viewsets.ViewSet):
    """
    Endpoints protegidos de Continuidad, HA, Respaldos 3-2-1 cifrados con Fernet,
    restauración real y pruebas DRP verificables.
    """
    permission_classes = [IsTIOrAdminUserRole]

    @action(detail=False, methods=['get'], url_path='overview')
    def overview(self, request):
        run_probes = request.query_params.get('probe', 'true').lower() != 'false'
        return Response(get_continuity_overview(run_probes=run_probes), status=status.HTTP_200_OK)

    @action(detail=False, methods=['post'], url_path='backup')
    def backup(self, request):
        tipo = request.data.get('tipo', ContinuityBackupRecord.Tipo.COMPLETO)
        if tipo not in dict(ContinuityBackupRecord.Tipo.choices):
            tipo = ContinuityBackupRecord.Tipo.COMPLETO
        recurso = str(request.data.get('recurso') or 'Base de Datos SUMAQ').strip()[:100]
        record = run_321_backup(backup_type=tipo, recurso=recurso)
        return Response(
            {
                'success': True,
                'respaldo': {
                    'id': record.id,
                    'codigo': record.codigo,
                    'tipo': record.tipo,
                    'base_backup_codigo': record.base_backup.codigo if record.base_backup else None,
                    'archivo_nombre': record.archivo_nombre,
                    'archivo_ruta': record.archivo_ruta,
                    'ruta_secundaria': record.ruta_secundaria,
                    'ruta_offsite': record.ruta_offsite,
                    'tamano_kb': round(record.tamano_bytes / 1024, 1),
                    'registros_respaldados': record.registros_respaldados,
                    'checksum_sha256': record.checksum_sha256,
                    'algoritmo_cifrado': record.algoritmo_cifrado,
                    'medio_secundario_distinto': record.medio_secundario_distinto,
                    'offsite_externo_real': record.offsite_externo_real,
                    'binlog_file': record.binlog_file,
                    'binlog_position': record.binlog_position,
                    'estado': record.estado,
                    'observaciones': record.observaciones,
                    'created_at': record.created_at.strftime('%Y-%m-%d %H:%M:%S'),
                },
            },
            status=status.HTTP_201_CREATED,
        )

    @action(detail=False, methods=['post'], url_path='verify-restore')
    def verify_restore(self, request):
        backup_id = request.data.get('backup_id')
        apply_restore = bool(request.data.get('apply_restore', False))
        res = verify_and_dry_run_restore(backup_id=backup_id, apply_restore=apply_restore)
        return Response(res, status=status.HTTP_200_OK if res.get('success') else status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['post'], url_path='simulate-drill')
    def simulate_drill(self, request):
        escenario = request.data.get('escenario', DrpDrillEvent.Escenario.RESTAURACION_BACKUP)
        if escenario not in dict(DrpDrillEvent.Escenario.choices):
            return Response(
                {'success': False, 'error': f'Escenario inválido: {escenario}'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        responsable = request.user.nombre_completo or request.user.email
        res = simulate_drp_drill(escenario=escenario, responsable=responsable)
        return Response(res, status=status.HTTP_201_CREATED)
