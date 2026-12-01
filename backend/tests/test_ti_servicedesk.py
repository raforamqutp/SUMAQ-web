import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.ti.models import (
    ContinuityBackupRecord,
    CriticalServiceConfig,
    DrpDrillEvent,
    KdbArticle,
    MonitoringEvent,
    ServiceHealthCheck,
    Ticket,
)

User = get_user_model()


def _ti_client():
    user, _ = User.objects.get_or_create(
        email='ti.test@sumaqspa.pe',
        defaults={
            'nombre_completo': 'Especialista TI Prueba',
            'rol': User.Roles.SOPORTE_TI,
            'activo': True,
        },
    )
    client = APIClient()
    client.force_authenticate(user=user)
    return client, user


def _terapeuta_client():
    user, _ = User.objects.get_or_create(
        email='terapeuta.test@sumaqspa.pe',
        defaults={
            'nombre_completo': 'Terapeuta Prueba',
            'rol': User.Roles.TERAPEUTA,
            'activo': True,
        },
    )
    client = APIClient()
    client.force_authenticate(user=user)
    return client, user


@pytest.mark.django_db
def test_seguridad_rbac_bloquea_anonimos_y_roles_no_ti():
    anon = APIClient()
    assert anon.get('/api/ti/tickets/').status_code == 401
    assert anon.get('/api/ti/monitoring/health/').status_code == 401
    assert anon.get('/api/ti/continuity/overview/').status_code == 401
    assert anon.post('/api/ti/continuity/backup/', {'tipo': 'COMPLETO'}, format='json').status_code == 401

    terapeuta, _ = _terapeuta_client()
    assert terapeuta.get('/api/ti/monitoring/health/').status_code == 403
    assert terapeuta.get('/api/ti/continuity/overview/').status_code == 403
    assert terapeuta.post('/api/ti/continuity/backup/', {'tipo': 'COMPLETO'}, format='json').status_code == 403
    assert terapeuta.get('/api/ti/kdb/').status_code == 403


@pytest.mark.django_db
def test_crear_ticket_servicedesk_y_aislamiento_usuario():
    terapeuta, _ = _terapeuta_client()
    payload = {
        'tipo': 'INCIDENCIA',
        'prioridad': 'P1_CRITICA',
        'modulo': 'Punto de Venta / Caja',
        'asunto': 'Error en emisión de boleta POS',
        'descripcion': 'El botón de impresión no responde al registrar pago',
    }
    response = terapeuta.post('/api/ti/tickets/', payload, format='json')
    assert response.status_code == 201
    data = response.json()
    assert data['codigo'].startswith('INC-')
    assert data['sla_horas'] == 2
    assert data['estado'] == 'ABIERTO'
    assert data['solicitante_email'] == 'terapeuta.test@sumaqspa.pe'


@pytest.mark.django_db
def test_flujo_aprobacion_gerencia_y_cab_con_usuario_autenticado():
    client, user = _ti_client()
    res = client.post(
        '/api/ti/tickets/',
        {
            'tipo': 'SOLICITUD_CAMBIO',
            'prioridad': 'P2_ALTA',
            'modulo': 'Redes & Hardware',
            'area_cambio': 'INFRAESTRUCTURA',
            'tipo_cambio': 'NORMAL',
            'impacto_riesgo': 'ALTO',
            'asunto': 'Actualización de switch principal',
            'descripcion': 'Segmentación VLAN 10/20/30',
            'ventana_mantenimiento': '02:00 - 04:00',
            'plan_rollback': 'Reconexión de cableado a puerto previo',
        },
        format='json',
    )
    assert res.status_code == 201
    codigo = res.json()['codigo']
    assert codigo.startswith('RFC-')
    assert res.json()['estado'] == 'PENDIENTE_APROBACION'

    cab_res = client.post(f'/api/ti/tickets/{codigo}/cab-aprobar/', {}, format='json')
    assert cab_res.status_code == 200
    rfc = Ticket.objects.get(codigo=codigo)
    assert rfc.estado == Ticket.Estado.APROBADO
    assert rfc.cab_aprobado_por == user.nombre_completo
    assert rfc.cab_acta_numero.startswith('ACTA-CAB-')


@pytest.mark.django_db
def test_resolver_ticket_y_vinculacion_kdb():
    client, _ = _ti_client()
    kdb = KdbArticle.objects.create(
        codigo='KDB-2026-099',
        titulo='Workaround MySQL',
        categoria=KdbArticle.Categoria.BASE_DE_DATOS,
        modulo='Base de Datos MySQL',
        prioridad=KdbArticle.Prioridad.P2_ALTA,
        sintoma='Lentitud en consultas',
        causa_raiz='Bloqueo de tabla',
        solucion_workaround='Liberar conexiones inactivas',
    )
    ticket = Ticket.objects.create(
        codigo='INC-2026-TEST-RES',
        tipo=Ticket.Tipo.INCIDENCIA,
        prioridad=Ticket.Prioridad.P2_ALTA,
        asunto='Lentitud agenda',
        descripcion='Demora en consulta',
        sla_horas=8,
    )
    res = client.patch(
        f'/api/ti/tickets/{ticket.codigo}/resolver/',
        {
            'resolucion_tecnica': 'Se aplicó KDB-2026-099 y se normalizó la latencia',
            'kdb_codigo': kdb.codigo,
        },
        format='json',
    )
    assert res.status_code == 200
    ticket.refresh_from_db()
    assert ticket.estado == Ticket.Estado.RESUELTO
    assert kdb.veces_utilizado == 1


@pytest.mark.django_db
def test_telemetria_real_psutil_y_captura_en_bd():
    client, _ = _ti_client()
    res = client.get('/api/ti/monitoring/health/')
    assert res.status_code == 200
    data = res.json()
    assert data['servicios']['cpu']['online'] is True
    assert isinstance(data['servicios']['cpu']['used_pct'], float)
    assert data['servicios']['memory']['online'] is True
    assert data['servicios']['disk']['online'] is True
    assert data['servicios']['database']['online'] is True
    assert len(data['politicas_monitoreo']) >= 4

    cap = client.post('/api/ti/monitoring/capture-live/', {}, format='json')
    assert cap.status_code == 201
    assert cap.json()['eventos_registrados'] == 4
    assert MonitoringEvent.objects.count() >= 4


@pytest.mark.django_db
def test_idempotencia_real_evita_duplicados():
    import uuid
    client, _ = _ti_client()
    payload = {
        'tipo': 'INCIDENCIA',
        'prioridad': 'P2_ALTA',
        'modulo': 'Punto de Venta / Caja',
        'asunto': 'Cobro interrumpido por corte de red',
        'descripcion': 'Reintento automático tras reconexión',
    }
    headers = {'HTTP_X_IDEMPOTENCY_KEY': f'test-uuid-offline-{uuid.uuid4().hex[:12]}'}
    r1 = client.post('/api/ti/tickets/', payload, format='json', **headers)
    r2 = client.post('/api/ti/tickets/', payload, format='json', **headers)
    assert r1.status_code == 201
    assert r2.status_code == 201
    assert r1.json()['codigo'] == r2.json()['codigo']
    assert r2.json().get('_idempotent_replay') is True
    assert Ticket.objects.filter(asunto=payload['asunto']).count() == 1


@pytest.mark.django_db
def test_continuidad_backup_completo_vs_incremental_fernet_y_restauracion_real(tmp_path, monkeypatch):
    monkeypatch.setenv('BACKUP_PRIMARY_DIR', str(tmp_path / 'primary'))
    monkeypatch.setenv('BACKUP_SECONDARY_DIR', str(tmp_path / 'secondary'))
    monkeypatch.setenv('BACKUP_OFFSITE_DIR', str(tmp_path / 'offsite'))
    client, _ = _ti_client()
    Ticket.objects.create(
        codigo='INC-2026-BKP-1',
        tipo=Ticket.Tipo.INCIDENCIA,
        prioridad=Ticket.Prioridad.P2_ALTA,
        asunto='Registro base para respaldo completo',
        descripcion='Dato inicial',
        sla_horas=8,
    )

    # 1. Respaldo COMPLETO cifrado con Fernet + SHA-256
    full_res = client.post('/api/ti/continuity/backup/', {'tipo': 'COMPLETO'}, format='json')
    assert full_res.status_code == 201
    full_bkp = full_res.json()['respaldo']
    assert full_bkp['tipo'] == 'COMPLETO'
    assert len(full_bkp['checksum_sha256']) == 64
    assert 'Fernet' in full_bkp['algoritmo_cifrado']
    assert full_bkp['registros_respaldados'] >= 1

    # 2. Respaldo INCREMENTAL (delta real tras el completo)
    inc_res = client.post('/api/ti/continuity/backup/', {'tipo': 'INCREMENTAL'}, format='json')
    assert inc_res.status_code == 201
    inc_bkp = inc_res.json()['respaldo']
    assert inc_bkp['tipo'] == 'INCREMENTAL'
    assert inc_bkp['base_backup_codigo'] == full_bkp['codigo']
    assert inc_bkp['registros_respaldados'] <= full_bkp['registros_respaldados']

    # 3. Verificación SHA-256 + descifrado Fernet
    ver_res = client.post('/api/ti/continuity/verify-restore/', {'backup_id': full_bkp['id']}, format='json')
    assert ver_res.status_code == 200
    assert ver_res.json()['sha256_valido'] is True
    assert ver_res.json()['registros_validados'] >= 1

    # 4. Prueba DRP real de Restauración (Crear -> Respaldar -> Borrar -> Restaurar -> Verificar en BD)
    drill_restore = client.post(
        '/api/ti/continuity/simulate-drill/',
        {'escenario': DrpDrillEvent.Escenario.RESTAURACION_BACKUP},
        format='json',
    )
    assert drill_restore.status_code == 201
    dr_data = drill_restore.json()['drill']
    assert dr_data['estado'] == 'EXITOSO'
    assert dr_data['evidencia_json']['existia_tras_borrado'] is False
    assert dr_data['evidencia_json']['recuperado_desde_archivo'] is True

    # 5. Prueba DRP real de Idempotencia (2 POST -> 1 fila)
    drill_red = client.post(
        '/api/ti/continuity/simulate-drill/',
        {'escenario': DrpDrillEvent.Escenario.CAIDA_RED},
        format='json',
    )
    assert drill_red.status_code == 201
    assert drill_red.json()['drill']['estado'] == 'EXITOSO'
    assert drill_red.json()['drill']['evidencia_json']['registros_creados_en_bd'] == 1
    assert drill_red.json()['drill']['evidencia_json']['respuesta_2_replay'] is True

    # 6. Overview con sondas reales guardadas en ti_chequeos_salud
    ov_res = client.get('/api/ti/continuity/overview/')
    assert ov_res.status_code == 200
    ov = ov_res.json()
    assert ov['chequeos_total'] >= 1
    assert ov['disponibilidad_real_pct'] is not None
    assert len(ov['servicios_criticos']) == CriticalServiceConfig.objects.filter(activo=True).count()
    assert ServiceHealthCheck.objects.count() >= 1


@pytest.mark.django_db
def test_metricas_dashboard_dinamicas_y_prometheus_real():
    client, _ = _ti_client()
    Ticket.objects.create(
        codigo='INC-2026-MET-1',
        tipo=Ticket.Tipo.INCIDENCIA,
        prioridad=Ticket.Prioridad.P1_CRITICA,
        modulo='Base de Datos MySQL',
        asunto='Latencia alta en consultas',
        descripcion='Prueba de métricas',
        asignado_a='Operador Real',
        estado=Ticket.Estado.RESUELTO,
        sla_horas=2,
    )
    res = client.get('/api/ti/tickets/metricas/')
    assert res.status_code == 200
    data = res.json()
    assert any(t['nombre'] == 'Operador Real' for t in data['matriz_tecnicos'])
    assert not any('René' in t['nombre'] for t in data['matriz_tecnicos'])

    prom = client.get('/api/metrics/')
    assert prom.status_code == 200
    body = prom.content.decode('utf-8')
    assert 'sumaq_cpu_usage_percent' in body
    assert 'sumaq_memory_usage_percent' in body
    assert 'sumaq_throughput_req_per_sec 128.40' not in body
