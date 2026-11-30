from django.db import migrations


def seed_config_policies(apps, schema_editor):
    MonitoringPolicy = apps.get_model('ti', 'MonitoringPolicy')
    CriticalServiceConfig = apps.get_model('ti', 'CriticalServiceConfig')
    DrpProtocolStep = apps.get_model('ti', 'DrpProtocolStep')

    policies = [
        ('POL-CPU', 'Uso de CPU del Servidor', 'Django REST API / Host', '%', 75.0, 85.0, 95.0, 30),
        ('POL-RAM', 'Consumo de Memoria RAM', 'Contenedores Docker / Host', '%', 75.0, 85.0, 95.0, 30),
        ('POL-DISK', 'Ocupación de Almacenamiento en Disco', 'Partición Base de Datos / Logs', '%', 75.0, 85.0, 95.0, 300),
        ('POL-DB-LAT', 'Latencia de Base de Datos', 'MySQL Master / Slave', 'ms', 400.0, 1000.0, 2500.0, 15),
    ]
    for cod, met, comp, uni, info_m, warn_m, err_m, itv in policies:
        MonitoringPolicy.objects.get_or_create(
            codigo=cod,
            defaults={
                'metrica': met,
                'componente': comp,
                'unidad': uni,
                'umbral_info_max': info_m,
                'umbral_warning_max': warn_m,
                'umbral_error_max': err_m,
                'intervalo_seg': itv,
                'activo': True,
            },
        )

    services = [
        (
            'SVC-DB-MASTER',
            'Base de Datos MySQL Primaria (3308)',
            'CRITICA',
            60,
            15,
            'Replicación binlog Master-Slave + PrimaryReplicaRouter con failover de lectura',
            'MYSQL_MASTER',
            '',
            1,
        ),
        (
            'SVC-DB-REPLICA',
            'Base de Datos MySQL Réplica (3309)',
            'ALTA',
            30,
            15,
            'Réplica hot-standby en modo lectura sincronizada por binlog',
            'MYSQL_REPLICA',
            '',
            2,
        ),
        (
            'SVC-API-BACKEND',
            'API Backend Django REST (8000)',
            'ALTA',
            15,
            0,
            'Docker healthcheck + restart: always + IdempotencyMiddleware (24h)',
            'HTTP_API',
            '/api/health/',
            3,
        ),
        (
            'SVC-POS-COBROS',
            'Caja POS, Cobros y Reservas',
            'CRITICA',
            30,
            5,
            'Cola Offline Outbox en navegador (localStorage) + X-Idempotency-Key anti-duplicados',
            'HTTP_API',
            '/api/finance/payments/',
            4,
        ),
        (
            'SVC-REDIS-AOF',
            'Caché & Sesiones Redis AOF (6379)',
            'ALTA',
            10,
            5,
            'Persistencia Redis AOF (--appendonly yes) + fallback a LocMemCache',
            'REDIS',
            '',
            5,
        ),
        (
            'SVC-PORTAL-WEB',
            'Portal Web & Nginx Reverse Proxy',
            'ALTA',
            30,
            0,
            'Contenedor Nginx + despliegue en sitio alterno cloud',
            'HTTP_URL',
            '',
            6,
        ),
    ]
    for cod, nom, crit, rto, rpo, est, sonda, target, orden in services:
        CriticalServiceConfig.objects.get_or_create(
            codigo=cod,
            defaults={
                'nombre': nom,
                'criticidad': crit,
                'rto_objetivo_min': rto,
                'rpo_objetivo_min': rpo,
                'estrategia_ha': est,
                'tipo_sonda': sonda,
                'target_url': target,
                'orden': orden,
                'activo': True,
            },
        )

    protocols = [
        (
            'DRP-PROT-01',
            'Corte de Internet o desconexión de PC en recepción',
            'Conectividad / Red',
            'Soporte TI N1 / Recepción',
            'Activación automática de Cola Offline Outbox (localStorage) + NetworkStatusBanner; al volver la red sincroniza con X-Idempotency-Key sin duplicados.',
            'Inmediato (0 pérdida local)',
            '1. Detectar incidente mediante monitoreo de salud / alertas críticas y notificar al equipo TI.',
            1,
        ),
        (
            'DRP-PROT-02',
            'Corte de energía eléctrica en sede',
            'Infraestructura / Energía',
            'SysAdmin / Administración',
            'UPS mantiene caja y router operativos; servidores en nube/Docker con restart: always y Redis AOF conservan sesiones y cola.',
            '15 min',
            '2. Confirmar alcance de la falla (terminal local, red, nodo Master 3308 o sede completa).',
            2,
        ),
        (
            'DRP-PROT-03',
            'Caída de MySQL Master (Puerto 3308)',
            'Base de Datos / Crítico',
            'DBA / Infraestructura',
            'PrimaryReplicaRouter conmuta lecturas a MySQL Slave (3309); restauración o promoción controlada de réplica.',
            '60 min (RTO)',
            '3. Conmutar lecturas a MySQL Slave (3309) o activar contingencia offline en recepción.',
            3,
        ),
        (
            'DRP-PROT-04',
            'Corrupción de datos o Ransomware',
            'Seguridad / Desastre',
            'Seguridad TI / DevOps',
            'Aislar contenedor afectado, verificar SHA-256 + descifrado Fernet de respaldo 3-2-1 y ejecutar restauración atómica.',
            '60 min (RTO)',
            '4. Validar integridad SHA-256 y ejecutar restauración real desde respaldo cifrado 3-2-1.',
            4,
        ),
        (
            'DRP-PROT-05',
            'Validación post-recuperación y cierre',
            'Operación / Auditoría',
            'Equipo TI',
            'Verificar sondas HTTP/SQL/Redis, confirmar sincronización de cola offline pendiente y documentar en Mesa de Ayuda.',
            '30 min',
            '5. Validar sondas de todos los servicios críticos, sincronizar cola offline y registrar cierre.',
            5,
        ),
    ]
    for cod, esc, tipo, resp, acc, tmax, paso, orden in protocols:
        DrpProtocolStep.objects.get_or_create(
            codigo=cod,
            defaults={
                'escenario': esc,
                'tipo': tipo,
                'responsable': resp,
                'accion_protocolo': acc,
                'tiempo_maximo': tmax,
                'paso_runbook': paso,
                'orden': orden,
                'activo': True,
            },
        )


def unseed_config_policies(apps, schema_editor):
    apps.get_model('ti', 'MonitoringPolicy').objects.filter(codigo__startswith='POL-').delete()
    apps.get_model('ti', 'CriticalServiceConfig').objects.filter(codigo__startswith='SVC-').delete()
    apps.get_model('ti', 'DrpProtocolStep').objects.filter(codigo__startswith='DRP-PROT-').delete()


class Migration(migrations.Migration):

    dependencies = [
        ('ti', '0007_criticalserviceconfig_drpprotocolstep_and_more'),
    ]

    operations = [
        migrations.RunPython(seed_config_policies, unseed_config_policies),
    ]
