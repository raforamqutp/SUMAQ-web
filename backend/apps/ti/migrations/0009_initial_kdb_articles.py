from django.db import migrations


def seed_kdb_articles(apps, schema_editor):
    KdbArticle = apps.get_model('ti', 'KdbArticle')

    articles = [
        (
            'KDB-2026-001',
            'Desincronización o Saturación de Consultas en Clúster MySQL Master/Slave',
            'BASE_DE_DATOS',
            'Base de Datos & MySQL',
            'P1_CRITICA',
            'Lentitud en lecturas analíticas, errores de clave duplicada o caída temporal de replicación binlog entre 3308 y 3309.',
            'Consultas analíticas pesadas sobre el nodo Master o interrupción de red interna que desfasan la posición del binlog en la Réplica.',
            '1. Verificar estado con SHOW REPLICA STATUS.\n2. Confirmar conmutación automática de lecturas vía PrimaryReplicaRouter.\n3. Respaldar con regla 3-2-1 Fernet y re-sincronizar réplica.',
            '< 5 min',
            'KAN-2',
        ),
        (
            'KDB-2026-002',
            'Interrupción de Conectividad, Caída de Switch o Modo Contingencia Offline',
            'REDES',
            'Infraestructura & Redes',
            'P1_CRITICA',
            'Terminales de recepción sin acceso a internet o caída de enlace con error ERR_NETWORK / 502 Bad Gateway.',
            'Falla en enlace de red local, switch de distribución o reinicio temporal de contenedor backend.',
            '1. La terminal activa automáticamente la Cola Offline Outbox en localStorage con X-Idempotency-Key.\n2. Verificar enlace físico y salud de contenedores Nginx/Backend.\n3. Al reconectar, validar sincronización automática sin duplicados.',
            '< 3 min',
            'KAN-40',
        ),
        (
            'KDB-2026-003',
            'Bloqueo o Latencia en Emisión de Boletas POS y Pasarela de Pagos',
            'APLICACIONES',
            'Caja POS & Finanzas',
            'P2_ALTA',
            'Demora en cobros de caja POS, errores de timeout en pasarela Niubiz o descuadre visual de pagos recientes.',
            'Picos de concurrencia en transacciones de caja o validación síncrona con pasarela externa sin caché previo.',
            '1. Confirmar salud de Redis Cache y latencia de MySQL Master.\n2. Usar X-Idempotency-Key para reintentar cobros sin doble cargo.\n3. Verificar conciliación de boletas en módulo Finanzas.',
            '< 5 min',
            'KAN-129',
        ),
        (
            'KDB-2026-004',
            'Bloqueo de Cuenta por Intentos Fallidos y Políticas de Acceso RBAC',
            'SEGURIDAD',
            'Seguridad & Accesos',
            'P2_ALTA',
            'Usuario bloqueado tras 5 intentos fallidos de inicio de sesión o rechazo 403 por rol insuficiente.',
            'Política activa de protección contra fuerza bruta (lockout 15 min) y control estricto RBAC por rol.',
            '1. Verificar identidad del colaborador solicitante.\n2. Esperar ventana de desbloqueo de 15 min o restablecer acceso desde Administración de Usuarios.\n3. Confirmar asignación de rol acorde al principio de mínimo privilegio.',
            '< 5 min',
            'KAN-5',
        ),
        (
            'KDB-2026-005',
            'Incidencias de Rendimiento en Agenda Web y Disponibilidad de Horarios',
            'APLICACIONES',
            'Agenda & Citas Web',
            'P2_ALTA',
            'Lentitud al consultar disponibilidad de cabinas/terapeutas o errores al seleccionar horas pasadas.',
            'Consultas sin caché de agenda o desfases de zona horaria entre navegador cliente y servidor.',
            '1. Validar caché Redis activo (--appendonly yes).\n2. Confirmar sincronización horaria America/Lima en Django y MySQL.\n3. Revisar métricas de latencia P95 en Grafana.',
            '< 5 min',
            'KAN-4',
        ),
        (
            'KDB-2026-006',
            'Gestión Documental ITIL, Change Freeze y Evidencias de Auditoría',
            'INFRAESTRUCTURA',
            'Gobernanza & Documentación ITIL',
            'P3_MEDIA',
            'Consultas sobre ventanas de mantenimiento (Change Freeze), actas CAB o procedimientos operativos.',
            'Desalineación temporal entre manuales de contingencia y cambios recientes aprobados por el comité CAB.',
            '1. Consultar tablero Control de Cambios (CAB / RFC) filtrado por área Documentación y Calendario.\n2. Verificar actas emitidas y planes de rollback (< 10 min) asociados.',
            '< 5 min',
            'KAN-42',
        ),
    ]

    for cod, tit, cat, mod, prio, sint, causa, sol, tmp, jira in articles:
        KdbArticle.objects.get_or_create(
            codigo=cod,
            defaults={
                'titulo': tit,
                'categoria': cat,
                'modulo': mod,
                'prioridad': prio,
                'sintoma': sint,
                'causa_raiz': causa,
                'solucion_workaround': sol,
                'tiempo_estimado': tmp,
                'jira_ref': jira,
                'activo': True,
            },
        )


def unseed_kdb_articles(apps, schema_editor):
    apps.get_model('ti', 'KdbArticle').objects.filter(codigo__startswith='KDB-2026-').delete()


class Migration(migrations.Migration):

    dependencies = [
        ('ti', '0008_initial_ti_policies'),
    ]

    operations = [
        migrations.RunPython(seed_kdb_articles, unseed_kdb_articles),
    ]
