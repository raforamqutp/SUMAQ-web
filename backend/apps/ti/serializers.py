from rest_framework import serializers
from .models import (
    Ticket,
    KdbArticle,
    MonitoringEvent,
    MonitoringPolicy,
    CriticalServiceConfig,
    DrpProtocolStep,
)


class TicketSerializer(serializers.ModelSerializer):
    id = serializers.CharField(source='codigo')
    solicitanteNombre = serializers.CharField(source='solicitante_nombre')
    solicitanteEmail = serializers.EmailField(source='solicitante_email', allow_blank=True)
    solicitanteRol = serializers.CharField(source='solicitante_rol', allow_blank=True)
    slaHoras = serializers.IntegerField(source='sla_horas')
    slaFechaLimite = serializers.SerializerMethodField()
    fechaCreacion = serializers.SerializerMethodField()
    asignadoA = serializers.CharField(source='asignado_a', allow_blank=True)
    aprobadoPorGerencia = serializers.BooleanField(source='aprobado_por_gerencia')
    aprobadorNombre = serializers.CharField(source='aprobador_nombre', allow_blank=True)
    fechaAprobacion = serializers.SerializerMethodField()
    resolucionTecnica = serializers.CharField(source='resolucion_tecnica', allow_blank=True)
    fechaResolucion = serializers.SerializerMethodField()
    jiraKey = serializers.CharField(source='jira_key', allow_blank=True, required=False)
    jiraUrl = serializers.CharField(source='jira_url', allow_blank=True, required=False)
    githubUrl = serializers.CharField(source='github_url', allow_blank=True, required=False)
    kdbCodigo = serializers.CharField(source='kdb_codigo', allow_blank=True, required=False)

    areaCambio = serializers.CharField(source='area_cambio', allow_null=True, required=False)
    tipoCambio = serializers.CharField(source='tipo_cambio', allow_null=True, required=False)
    impactoRiesgo = serializers.CharField(source='impacto_riesgo', allow_null=True, required=False)
    ventanaMantenimiento = serializers.CharField(source='ventana_mantenimiento', allow_blank=True, required=False)
    planRollback = serializers.CharField(source='plan_rollback', allow_blank=True, required=False)
    cabAprobador = serializers.CharField(source='cab_aprobado_por', allow_blank=True, required=False)
    cabActa = serializers.CharField(source='cab_acta_numero', allow_blank=True, required=False)
    cabFechaAprobacion = serializers.SerializerMethodField()

    class Meta:
        model = Ticket
        fields = [
            'id', 'codigo', 'tipo', 'prioridad', 'modulo', 'asunto', 'descripcion',
            'solicitanteNombre', 'solicitanteEmail', 'solicitanteRol',
            'solicitante_nombre', 'solicitante_email', 'solicitante_rol',
            'slaHoras', 'slaFechaLimite', 'fechaCreacion',
            'sla_horas', 'sla_fecha_limite', 'created_at',
            'estado', 'asignadoA', 'asignado_a',
            'aprobadoPorGerencia', 'aprobado_por_gerencia',
            'aprobadorNombre', 'aprobador_nombre',
            'fechaAprobacion', 'fecha_aprobacion',
            'resolucionTecnica', 'resolucion_tecnica',
            'fechaResolucion', 'fecha_resolucion',
            'jiraKey', 'jira_key', 'jiraUrl', 'jira_url',
            'githubUrl', 'github_url',
            'kdbCodigo', 'kdb_codigo',
            'areaCambio', 'area_cambio',
            'tipoCambio', 'tipo_cambio',
            'impactoRiesgo', 'impacto_riesgo',
            'ventanaMantenimiento', 'ventana_mantenimiento',
            'planRollback', 'plan_rollback',
            'cabAprobador', 'cab_aprobado_por',
            'cabActa', 'cab_acta_numero',
            'cabFechaAprobacion', 'cab_fecha_aprobacion',
        ]

    def get_slaFechaLimite(self, obj):
        return obj.sla_fecha_limite.strftime('%Y-%m-%d %H:%M:%S') if obj.sla_fecha_limite else ""

    def get_fechaCreacion(self, obj):
        return obj.created_at.strftime('%Y-%m-%d %H:%M:%S') if obj.created_at else ""

    def get_fechaResolucion(self, obj):
        return obj.fecha_resolucion.strftime('%Y-%m-%d %H:%M:%S') if obj.fecha_resolucion else ""

    def get_fechaAprobacion(self, obj):
        return obj.fecha_aprobacion.strftime('%Y-%m-%d %H:%M:%S') if obj.fecha_aprobacion else ""

    def get_cabFechaAprobacion(self, obj):
        return obj.cab_fecha_aprobacion.strftime('%Y-%m-%d %H:%M:%S') if obj.cab_fecha_aprobacion else ""


class TicketCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Ticket
        fields = [
            'tipo', 'prioridad', 'modulo', 'asunto', 'descripcion',
            'solicitante_nombre', 'solicitante_email', 'solicitante_rol',
            'asignado_a', 'kdb_codigo',
            'area_cambio', 'tipo_cambio', 'impacto_riesgo',
            'ventana_mantenimiento', 'plan_rollback',
        ]
        extra_kwargs = {
            'solicitante_nombre': {'required': False, 'allow_blank': True},
            'solicitante_email': {'required': False, 'allow_blank': True},
            'solicitante_rol': {'required': False, 'allow_blank': True},
        }


class TicketAprobarSerializer(serializers.Serializer):
    aprobador_nombre = serializers.CharField(max_length=150, required=False, allow_blank=True)


class TicketCabAprobarSerializer(serializers.Serializer):
    cab_aprobador = serializers.CharField(max_length=150, required=False, allow_blank=True)
    cab_acta = serializers.CharField(max_length=60, required=False, allow_blank=True)


class TicketResolverSerializer(serializers.Serializer):
    resolucion_tecnica = serializers.CharField(required=True, min_length=3)
    asignado_a = serializers.CharField(max_length=150, required=False, allow_blank=True)
    github_url = serializers.URLField(required=False, allow_blank=True)
    jira_key = serializers.CharField(max_length=50, required=False, allow_blank=True)
    kdb_codigo = serializers.CharField(max_length=50, required=False, allow_blank=True)


class KdbArticleSerializer(serializers.ModelSerializer):
    codigo = serializers.CharField(max_length=50, required=False, allow_blank=True)
    vecesUtilizado = serializers.IntegerField(source='veces_utilizado', read_only=True)
    tickets_vinculados = serializers.ListField(child=serializers.CharField(), read_only=True)
    ticketsVinculados = serializers.ListField(child=serializers.CharField(), source='tickets_vinculados', read_only=True)
    solucionWorkaround = serializers.CharField(source='solucion_workaround', required=False)
    causaRaiz = serializers.CharField(source='causa_raiz', required=False)
    tiempoEstimado = serializers.CharField(source='tiempo_estimado', required=False)
    jiraRef = serializers.CharField(source='jira_ref', allow_blank=True, required=False)

    class Meta:
        model = KdbArticle
        fields = [
            'id', 'codigo', 'titulo', 'categoria', 'modulo', 'prioridad',
            'sintoma', 'causa_raiz', 'causaRaiz',
            'solucion_workaround', 'solucionWorkaround',
            'tiempo_estimado', 'tiempoEstimado',
            'jira_ref', 'jiraRef', 'activo',
            'veces_utilizado', 'vecesUtilizado',
            'tickets_vinculados', 'ticketsVinculados',
            'created_at', 'updated_at',
        ]
        extra_kwargs = {
            'causa_raiz': {'required': False},
            'solucion_workaround': {'required': False},
            'tiempo_estimado': {'required': False},
            'jira_ref': {'required': False},
        }

    def create(self, validated_data):
        if not validated_data.get('codigo'):
            validated_data['codigo'] = KdbArticle.generar_siguiente_codigo()
        if not validated_data.get('tiempo_estimado'):
            validated_data['tiempo_estimado'] = '< 5 min'
        return super().create(validated_data)


class MonitoringPolicySerializer(serializers.ModelSerializer):
    class Meta:
        model = MonitoringPolicy
        fields = [
            'id', 'codigo', 'metrica', 'componente', 'unidad',
            'umbral_info_max', 'umbral_warning_max', 'umbral_error_max',
            'intervalo_seg', 'activo', 'updated_at',
        ]


class MonitoringEventSerializer(serializers.ModelSerializer):
    valorRegistrado = serializers.CharField(source='valor_registrado')
    valorNumerico = serializers.FloatField(source='valor_numerico')
    umbralReferencia = serializers.CharField(source='umbral_referencia')
    procesoNegocio = serializers.CharField(source='proceso_negocio')
    generaIncidente = serializers.BooleanField(source='genera_incidente')
    justificacionIncidente = serializers.CharField(source='justificacion_incidente', allow_blank=True)
    prioridadAsignada = serializers.CharField(source='prioridad_asignada', allow_blank=True)
    accionRespuesta = serializers.CharField(source='accion_respuesta', allow_blank=True)
    tiempoRespuestaMax = serializers.CharField(source='tiempo_respuesta_max')
    ticketCodigo = serializers.CharField(source='ticket_codigo', allow_blank=True)
    componenteDisplay = serializers.CharField(source='get_componente_display', read_only=True)
    nivelDisplay = serializers.CharField(source='get_nivel_display', read_only=True)
    estadoDisplay = serializers.CharField(source='get_estado_display', read_only=True)
    fechaDeteccion = serializers.SerializerMethodField()

    class Meta:
        model = MonitoringEvent
        fields = [
            'id', 'codigo', 'nivel', 'nivelDisplay', 'componente', 'componenteDisplay',
            'metrica', 'valor_registrado', 'valorRegistrado', 'valor_numerico', 'valorNumerico',
            'umbral_referencia', 'umbralReferencia', 'descripcion',
            'proceso_negocio', 'procesoNegocio',
            'genera_incidente', 'generaIncidente',
            'justificacion_incidente', 'justificacionIncidente',
            'impacto', 'urgencia', 'prioridad_asignada', 'prioridadAsignada',
            'responsable', 'accion_respuesta', 'accionRespuesta',
            'tiempo_respuesta_max', 'tiempoRespuestaMax',
            'estado', 'estadoDisplay',
            'ticket_vinculado', 'ticket_codigo', 'ticketCodigo',
            'fechaDeteccion', 'created_at', 'updated_at',
        ]

    def get_fechaDeteccion(self, obj):
        return obj.created_at.strftime('%Y-%m-%d %H:%M:%S') if obj.created_at else ""


class CriticalServiceConfigSerializer(serializers.ModelSerializer):
    criticidadDisplay = serializers.CharField(source='get_criticidad_display', read_only=True)
    tipoSondaDisplay = serializers.CharField(source='get_tipo_sonda_display', read_only=True)

    class Meta:
        model = CriticalServiceConfig
        fields = [
            'id', 'codigo', 'nombre', 'criticidad', 'criticidadDisplay',
            'rto_objetivo_min', 'rpo_objetivo_min', 'estrategia_ha',
            'tipo_sonda', 'tipoSondaDisplay', 'target_url', 'orden', 'activo', 'updated_at',
        ]


class DrpProtocolStepSerializer(serializers.ModelSerializer):
    class Meta:
        model = DrpProtocolStep
        fields = [
            'id', 'codigo', 'escenario', 'tipo', 'responsable',
            'accion_protocolo', 'tiempo_maximo', 'paso_runbook', 'orden', 'activo', 'updated_at',
        ]
