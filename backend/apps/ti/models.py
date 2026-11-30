from datetime import timedelta
from django.db import models
from django.utils import timezone


class Ticket(models.Model):
    class Tipo(models.TextChoices):
        SOLICITUD_SERVICIO = 'SOLICITUD_SERVICIO', 'Solicitud de Servicio'
        SOLICITUD_INFORMACION = 'SOLICITUD_INFORMACION', 'Solicitud de Información'
        SOLICITUD_ACCESO = 'SOLICITUD_ACCESO', 'Solicitud de Acceso'
        INCIDENCIA = 'INCIDENCIA', 'Incidencia Técnica'
        SOLICITUD_CAMBIO = 'SOLICITUD_CAMBIO', 'Control de Cambios (RFC)'

    class AreaCambio(models.TextChoices):
        INFRAESTRUCTURA = 'INFRAESTRUCTURA', 'Infraestructura (Redes, Switch, Router, Servidores, Cloud)'
        APLICACIONES = 'APLICACIONES', 'Aplicaciones y BD (Código, Pasarela de Pagos, Migraciones)'
        DOCUMENTACION = 'DOCUMENTACION', 'Documentación (Manuales de Contingencia, Topología)'
        CALENDARIO = 'CALENDARIO', 'Calendario (Change Freeze, Ventanas de Mantenimiento)'

    class TipoCambio(models.TextChoices):
        NORMAL = 'NORMAL', 'Cambio Normal (Requiere Aprobación Formal CAB)'
        EMERGENCIA = 'EMERGENCIA', 'Cambio de Emergencia (Aprobación Rápida ECAB)'
        ESTANDAR = 'ESTANDAR', 'Cambio Estándar (Pre-aprobado, Bajo Riesgo)'

    class ImpactoRiesgo(models.TextChoices):
        BAJO = 'BAJO', 'Bajo'
        MEDIO = 'MEDIO', 'Medio'
        ALTO = 'ALTO', 'Alto'

    class Prioridad(models.TextChoices):
        P1_CRITICA = 'P1_CRITICA', 'P1 - Crítica (2h)'
        P2_ALTA = 'P2_ALTA', 'P2 - Alta (8h)'
        P3_MEDIA = 'P3_MEDIA', 'P3 - Media (24h)'
        P4_BAJA = 'P4_BAJA', 'P4 - Baja (48h)'

    class Estado(models.TextChoices):
        ABIERTO = 'ABIERTO', 'Abierto (En espera de revisión)'
        EN_PROCESO = 'EN_PROCESO', 'En Proceso (Asignado a N2)'
        PENDIENTE_APROBACION = 'PENDIENTE_APROBACION', 'Pendiente de Aprobación por Gerencia / CAB'
        APROBADO = 'APROBADO', 'Aprobado por Gerencia / CAB'
        RESUELTO = 'RESUELTO', 'Resuelto / Cerrado'

    codigo = models.CharField('Código de Ticket', max_length=40, unique=True, db_index=True)
    tipo = models.CharField('Tipo de Requerimiento', max_length=40, choices=Tipo.choices, default=Tipo.SOLICITUD_SERVICIO)
    prioridad = models.CharField('Prioridad (SLA)', max_length=20, choices=Prioridad.choices, default=Prioridad.P3_MEDIA)
    modulo = models.CharField('Módulo Afectado', max_length=100, default='General')
    asunto = models.CharField('Asunto', max_length=255)
    descripcion = models.TextField('Descripción Detallada')

    area_cambio = models.CharField('Área de Cambio', max_length=30, choices=AreaCambio.choices, blank=True, null=True)
    tipo_cambio = models.CharField('Tipo de Cambio', max_length=20, choices=TipoCambio.choices, default=TipoCambio.NORMAL, blank=True, null=True)
    impacto_riesgo = models.CharField('Impacto y Riesgo', max_length=10, choices=ImpactoRiesgo.choices, default=ImpactoRiesgo.MEDIO, blank=True, null=True)
    ventana_mantenimiento = models.CharField('Ventana de Mantenimiento', max_length=150, blank=True, default='')
    plan_rollback = models.TextField('Plan de Rollback', blank=True, default='')

    cab_aprobado_por = models.CharField('Aprobador CAB', max_length=150, blank=True, default='')
    cab_acta_numero = models.CharField('N° Acta de Aprobación CAB', max_length=60, blank=True, default='')
    cab_fecha_aprobacion = models.DateTimeField('Fecha Aprobación CAB', null=True, blank=True)

    solicitante_nombre = models.CharField('Nombre del Solicitante', max_length=150, default='')
    solicitante_email = models.EmailField('Email del Solicitante', blank=True, default='')
    solicitante_rol = models.CharField('Rol del Solicitante', max_length=50, blank=True, default='')

    sla_horas = models.PositiveIntegerField('SLA en Horas', default=24)
    sla_fecha_limite = models.DateTimeField('Fecha y Hora Límite SLA', null=True, blank=True)

    estado = models.CharField('Estado', max_length=35, choices=Estado.choices, default=Estado.ABIERTO)
    asignado_a = models.CharField('Especialista Asignado', max_length=150, blank=True, default='')

    aprobado_por_gerencia = models.BooleanField('Aprobado por Gerencia', default=False)
    aprobador_nombre = models.CharField('Gerente Aprobador', max_length=150, blank=True, default='')
    fecha_aprobacion = models.DateTimeField('Fecha de Aprobación', null=True, blank=True)

    resolucion_tecnica = models.TextField('Resolución Técnica / Dictamen', blank=True, default='')
    fecha_resolucion = models.DateTimeField('Fecha de Resolución', null=True, blank=True)

    jira_key = models.CharField('Clave Jira Cloud', max_length=50, blank=True, default='')
    jira_url = models.URLField('URL Jira Cloud', blank=True, default='')
    github_url = models.URLField('URL GitHub RFC/PR', blank=True, default='')
    kdb_codigo = models.CharField('Código KDB Vinculado', max_length=50, blank=True, default='', db_index=True)

    created_at = models.DateTimeField('Fecha de Creación', default=timezone.now)
    updated_at = models.DateTimeField('Última Actualización', auto_now=True)

    class Meta:
        db_table = 'ti_tickets'
        verbose_name = 'Ticket de Mesa de Ayuda'
        verbose_name_plural = 'Tickets de Mesa de Ayuda'
        ordering = ['-created_at']

    def __str__(self):
        return f"[{self.codigo}] {self.asunto} ({self.estado})"

    @classmethod
    def generar_siguiente_codigo(cls, prefix: str = 'REQ') -> str:
        year = timezone.now().year
        base = f"{prefix}-{year}-"
        existentes = cls.objects.filter(codigo__startswith=base).values_list('codigo', flat=True)
        max_num = 0
        for cod in existentes:
            suf = cod.replace(base, '').split('-')[0]
            if suf.isdigit():
                max_num = max(max_num, int(suf))
        nuevo = max_num + 1
        while cls.objects.filter(codigo=f"{base}{nuevo:04d}").exists():
            nuevo += 1
        return f"{base}{nuevo:04d}"

    @classmethod
    def generar_siguiente_acta_cab(cls) -> str:
        year = timezone.now().year
        base = f"ACTA-CAB-{year}-"
        existentes = cls.objects.filter(cab_acta_numero__startswith=base).values_list('cab_acta_numero', flat=True)
        max_num = 0
        for acta in existentes:
            suf = acta.replace(base, '').split('-')[0]
            if suf.isdigit():
                max_num = max(max_num, int(suf))
        return f"{base}{max_num + 1:04d}"

    def save(self, *args, **kwargs):
        sla_map = {
            self.Prioridad.P1_CRITICA: 2,
            self.Prioridad.P2_ALTA: 8,
            self.Prioridad.P3_MEDIA: 24,
            self.Prioridad.P4_BAJA: 48,
        }
        if self._state.adding:
            if not self.sla_horas or self.sla_horas <= 0 or (
                self.sla_horas == 24 and self.prioridad != self.Prioridad.P3_MEDIA
            ):
                self.sla_horas = sla_map.get(self.prioridad, 24)
        elif not self.sla_horas or self.sla_horas <= 0:
            self.sla_horas = sla_map.get(self.prioridad, 24)

        if (
            self.tipo in (self.Tipo.SOLICITUD_ACCESO, self.Tipo.SOLICITUD_CAMBIO)
            and not self.aprobado_por_gerencia
            and not self.cab_aprobado_por
            and self.estado == self.Estado.ABIERTO
        ):
            self.estado = self.Estado.PENDIENTE_APROBACION

        if not self.sla_fecha_limite:
            base_time = self.created_at or timezone.now()
            self.sla_fecha_limite = base_time + timedelta(hours=self.sla_horas)

        super().save(*args, **kwargs)


class KdbArticle(models.Model):
    class Categoria(models.TextChoices):
        INFRAESTRUCTURA = 'INFRAESTRUCTURA', 'Infraestructura'
        SEGURIDAD = 'SEGURIDAD', 'Seguridad'
        BASE_DE_DATOS = 'BASE_DE_DATOS', 'Base de Datos'
        APLICACIONES = 'APLICACIONES', 'Aplicaciones'
        REDES = 'REDES', 'Redes'

    class Prioridad(models.TextChoices):
        P1_CRITICA = 'P1_CRITICA', 'P1 - Crítica'
        P2_ALTA = 'P2_ALTA', 'P2 - Alta'
        P3_MEDIA = 'P3_MEDIA', 'P3 - Media'
        P4_BAJA = 'P4_BAJA', 'P4 - Baja'

    codigo = models.CharField('Código KDB', max_length=50, unique=True, db_index=True)
    titulo = models.CharField('Título', max_length=255)
    categoria = models.CharField('Categoría', max_length=50, choices=Categoria.choices, default=Categoria.INFRAESTRUCTURA)
    modulo = models.CharField('Módulo Afectado', max_length=100)
    prioridad = models.CharField('Prioridad', max_length=20, choices=Prioridad.choices, default=Prioridad.P2_ALTA)
    sintoma = models.TextField('Síntoma')
    causa_raiz = models.TextField('Causa Raíz')
    solucion_workaround = models.TextField('Solución Workaround')
    tiempo_estimado = models.CharField('Tiempo Estimado', max_length=50, default='< 5 min')
    jira_ref = models.CharField('Referencia Jira', max_length=50, blank=True, default='')
    activo = models.BooleanField('Activo', default=True)

    created_at = models.DateTimeField('Fecha de Creación', default=timezone.now)
    updated_at = models.DateTimeField('Última Actualización', auto_now=True)

    class Meta:
        db_table = 'ti_kdb_articulos'
        verbose_name = 'Artículo KDB'
        verbose_name_plural = 'Artículos KDB'
        ordering = ['codigo']

    def __str__(self):
        return f"[{self.codigo}] {self.titulo}"

    @classmethod
    def generar_siguiente_codigo(cls) -> str:
        year = timezone.now().year
        base = f"KDB-{year}-"
        existentes = cls.objects.filter(codigo__startswith=base).values_list('codigo', flat=True)
        max_num = 0
        for cod in existentes:
            suf = cod.replace(base, '').split('-')[0]
            if suf.isdigit():
                max_num = max(max_num, int(suf))
        nuevo = max_num + 1
        while cls.objects.filter(codigo=f"{base}{nuevo:03d}").exists():
            nuevo += 1
        return f"{base}{nuevo:03d}"

    @property
    def veces_utilizado(self):
        return Ticket.objects.filter(kdb_codigo=self.codigo).count()

    @property
    def tickets_vinculados(self):
        return list(Ticket.objects.filter(kdb_codigo=self.codigo).order_by('-created_at').values_list('codigo', flat=True))


class MonitoringPolicy(models.Model):
    codigo = models.CharField('Código Política', max_length=40, unique=True, db_index=True)
    metrica = models.CharField('Métrica Monitoreada', max_length=120)
    componente = models.CharField('Componente', max_length=120)
    unidad = models.CharField('Unidad', max_length=20, default='%')
    umbral_info_max = models.FloatField('Umbral Máximo Info', default=75.0)
    umbral_warning_max = models.FloatField('Umbral Máximo Warning', default=85.0)
    umbral_error_max = models.FloatField('Umbral Máximo Error', default=95.0)
    intervalo_seg = models.PositiveIntegerField('Intervalo de Muestreo (seg)', default=30)
    activo = models.BooleanField('Activa', default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'ti_politicas_monitoreo'
        verbose_name = 'Política de Monitoreo'
        verbose_name_plural = 'Políticas de Monitoreo'
        ordering = ['id']

    def __str__(self):
        return f"{self.codigo} - {self.metrica}"


class MonitoringEvent(models.Model):
    class Nivel(models.TextChoices):
        INFO = 'INFO', 'Informativo'
        WARNING = 'WARNING', 'Advertencia'
        ERROR = 'ERROR', 'Excepción / Error'
        CRITICAL = 'CRITICAL', 'Crítico'

    class Componente(models.TextChoices):
        MYSQL_MASTER = 'MYSQL_MASTER', 'MySQL Master (3308)'
        MYSQL_SLAVE = 'MYSQL_SLAVE', 'MySQL Slave (3309)'
        REDIS_CACHE = 'REDIS_CACHE', 'Motor Redis (6379)'
        BACKEND_API = 'BACKEND_API', 'Django REST API (8000)'
        NGINX_GATEWAY = 'NGINX_GATEWAY', 'Servidor Web Nginx'
        PASARELA_NIUBIZ = 'PASARELA_NIUBIZ', 'Pasarela de Pagos Niubiz'
        SEGURIDAD_AUTH = 'SEGURIDAD_AUTH', 'Seguridad & Autenticación'
        HOST_SISTEMA = 'HOST_SISTEMA', 'Recursos de Servidor / Host'

    class Estado(models.TextChoices):
        ACTIVO = 'ACTIVO', 'Activo / En Evaluación'
        MITIGADO = 'MITIGADO', 'Mitigado / Auto-recuperado'
        ESCALADO = 'ESCALADO', 'Escalado a Incidente'
        CERRADO = 'CERRADO', 'Cerrado / Normalizado'

    class NivelImpacto(models.TextChoices):
        BAJO = 'BAJO', 'Bajo'
        MEDIO = 'MEDIO', 'Medio'
        ALTO = 'ALTO', 'Alto'

    class NivelUrgencia(models.TextChoices):
        BAJA = 'BAJA', 'Baja'
        MEDIA = 'MEDIA', 'Media'
        ALTA = 'ALTA', 'Alta'

    codigo = models.CharField('Código de Evento', max_length=40, unique=True, db_index=True)
    nivel = models.CharField('Nivel de Evento', max_length=20, choices=Nivel.choices, default=Nivel.INFO, db_index=True)
    componente = models.CharField('Componente / Origen', max_length=40, choices=Componente.choices, default=Componente.BACKEND_API, db_index=True)
    metrica = models.CharField('Métrica Evaluada', max_length=100)
    valor_registrado = models.CharField('Valor Registrado', max_length=60)
    valor_numerico = models.FloatField('Valor Numérico', default=0.0)
    umbral_referencia = models.CharField('Umbral de Referencia', max_length=150, default='')
    descripcion = models.TextField('Descripción del Evento')
    proceso_negocio = models.CharField('Proceso de Negocio Afectado', max_length=120, default='Operación General Spa')

    genera_incidente = models.BooleanField('Genera Incidente', default=False)
    justificacion_incidente = models.TextField('Justificación Técnica', blank=True, default='')
    impacto = models.CharField('Impacto', max_length=20, choices=NivelImpacto.choices, default=NivelImpacto.BAJO)
    urgencia = models.CharField('Urgencia', max_length=20, choices=NivelUrgencia.choices, default=NivelUrgencia.BAJA)
    prioridad_asignada = models.CharField('Prioridad Asignada', max_length=20, blank=True, default='N/A')

    responsable = models.CharField('Rol Responsable', max_length=150, default='Sistema de Monitoreo TI')
    accion_respuesta = models.TextField('Acción de Respuesta', blank=True, default='')
    tiempo_respuesta_max = models.CharField('Tiempo Máximo de Respuesta', max_length=40, default='15 min')
    estado = models.CharField('Estado del Evento', max_length=30, choices=Estado.choices, default=Estado.ACTIVO)

    ticket_vinculado = models.ForeignKey(
        Ticket,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='eventos_monitoreo',
        verbose_name='Ticket de Incidente Vinculado',
    )
    ticket_codigo = models.CharField('Código de Ticket Vinculado', max_length=40, blank=True, default='')

    created_at = models.DateTimeField('Fecha de Detección', default=timezone.now)
    updated_at = models.DateTimeField('Última Actualización', auto_now=True)

    class Meta:
        db_table = 'ti_eventos_monitoreo'
        verbose_name = 'Evento de Monitoreo'
        verbose_name_plural = 'Eventos de Monitoreo'
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f"[{self.codigo}] {self.nivel} - {self.metrica} ({self.valor_registrado})"

    @classmethod
    def generar_siguiente_codigo(cls) -> str:
        year = timezone.now().year
        base = f"EVT-{year}-"
        existentes = cls.objects.filter(codigo__startswith=base).values_list('codigo', flat=True)
        max_num = 0
        for cod in existentes:
            suf = cod.replace(base, '').split('-')[0]
            if suf.isdigit():
                max_num = max(max_num, int(suf))
        nuevo = max_num + 1
        while cls.objects.filter(codigo=f"{base}{nuevo:04d}").exists():
            nuevo += 1
        return f"{base}{nuevo:04d}"

    @staticmethod
    def calcular_prioridad_matriz(impacto: str, urgencia: str) -> str:
        matriz = {
            ('ALTO', 'ALTA'): Ticket.Prioridad.P1_CRITICA,
            ('ALTO', 'MEDIA'): Ticket.Prioridad.P2_ALTA,
            ('ALTO', 'BAJA'): Ticket.Prioridad.P3_MEDIA,
            ('MEDIO', 'ALTA'): Ticket.Prioridad.P2_ALTA,
            ('MEDIO', 'MEDIA'): Ticket.Prioridad.P3_MEDIA,
            ('MEDIO', 'BAJA'): Ticket.Prioridad.P4_BAJA,
            ('BAJO', 'ALTA'): Ticket.Prioridad.P3_MEDIA,
            ('BAJO', 'MEDIA'): Ticket.Prioridad.P4_BAJA,
            ('BAJO', 'BAJA'): Ticket.Prioridad.P4_BAJA,
        }
        return matriz.get((impacto, urgencia), Ticket.Prioridad.P3_MEDIA)

    def save(self, *args, **kwargs):
        if self.genera_incidente and (not self.prioridad_asignada or self.prioridad_asignada == 'N/A'):
            self.prioridad_asignada = self.calcular_prioridad_matriz(self.impacto, self.urgencia)
        elif not self.genera_incidente:
            self.prioridad_asignada = 'N/A'

        if self.ticket_vinculado and not self.ticket_codigo:
            self.ticket_codigo = self.ticket_vinculado.codigo

        super().save(*args, **kwargs)


class CriticalServiceConfig(models.Model):
    class Criticidad(models.TextChoices):
        CRITICA = 'CRITICA', 'Crítica'
        ALTA = 'ALTA', 'Alta'
        MEDIA = 'MEDIA', 'Media'

    class TipoSonda(models.TextChoices):
        MYSQL_MASTER = 'MYSQL_MASTER', 'Sonda SQL Master'
        MYSQL_REPLICA = 'MYSQL_REPLICA', 'Sonda SQL Réplica'
        REDIS = 'REDIS', 'Sonda Redis PING + AOF'
        HTTP_API = 'HTTP_API', 'Sonda Endpoint Interno Django'
        HTTP_URL = 'HTTP_URL', 'Sonda HTTP Externa / Frontend'

    codigo = models.CharField('Código Servicio', max_length=40, unique=True, db_index=True)
    nombre = models.CharField('Nombre del Servicio', max_length=140)
    criticidad = models.CharField('Criticidad', max_length=20, choices=Criticidad.choices, default=Criticidad.ALTA)
    rto_objetivo_min = models.PositiveIntegerField('RTO Objetivo (min)', default=60)
    rpo_objetivo_min = models.PositiveIntegerField('RPO Objetivo (min)', default=15)
    estrategia_ha = models.TextField('Estrategia de Alta Disponibilidad')
    tipo_sonda = models.CharField('Tipo de Sonda Real', max_length=30, choices=TipoSonda.choices)
    target_url = models.CharField('Ruta o URL de Sonda', max_length=255, blank=True, default='')
    orden = models.PositiveIntegerField('Orden', default=1)
    activo = models.BooleanField('Activo', default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'ti_servicios_criticos'
        verbose_name = 'Servicio Crítico'
        verbose_name_plural = 'Servicios Críticos'
        ordering = ['orden', 'id']

    def __str__(self):
        return f"[{self.codigo}] {self.nombre}"


class ServiceHealthCheck(models.Model):
    class Estado(models.TextChoices):
        ONLINE = 'ONLINE', 'Online'
        DEGRADADO = 'DEGRADADO', 'Degradado'
        FAILOVER_REPLICA = 'FAILOVER_REPLICA', 'Failover en Réplica'
        CAIDO = 'CAIDO', 'Caído'
        NO_CONFIGURADO = 'NO_CONFIGURADO', 'No Configurado'

    servicio = models.ForeignKey(
        CriticalServiceConfig,
        on_delete=models.CASCADE,
        related_name='chequeos',
    )
    online = models.BooleanField('Respondió OK', default=False)
    estado_reportado = models.CharField('Estado Medido', max_length=25, choices=Estado.choices, default=Estado.CAIDO)
    latencia_ms = models.FloatField('Latencia Medida (ms)', null=True, blank=True)
    detalle = models.CharField('Detalle de Sonda', max_length=255, blank=True, default='')
    checked_at = models.DateTimeField('Fecha de Medición', default=timezone.now, db_index=True)

    class Meta:
        db_table = 'ti_chequeos_salud'
        verbose_name = 'Chequeo de Salud de Servicio'
        verbose_name_plural = 'Chequeos de Salud de Servicios'
        ordering = ['-checked_at', '-id']


class DrpProtocolStep(models.Model):
    codigo = models.CharField('Código Protocolo', max_length=40, unique=True, db_index=True)
    escenario = models.CharField('Escenario de Contingencia', max_length=160)
    tipo = models.CharField('Categoría', max_length=80)
    responsable = models.CharField('Rol Responsable', max_length=120)
    accion_protocolo = models.TextField('Acción de Respuesta')
    tiempo_maximo = models.CharField('Tiempo Máximo Objetivo', max_length=60)
    paso_runbook = models.TextField('Paso del Procedimiento de Recuperación', blank=True, default='')
    orden = models.PositiveIntegerField('Orden', default=1)
    activo = models.BooleanField('Activo', default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'ti_drp_protocolos'
        verbose_name = 'Protocolo de Contingencia DRP'
        verbose_name_plural = 'Protocolos de Contingencia DRP'
        ordering = ['orden', 'id']


class ContinuityBackupRecord(models.Model):
    class Tipo(models.TextChoices):
        COMPLETO = 'COMPLETO', 'Completo (Full)'
        INCREMENTAL = 'INCREMENTAL', 'Incremental'
        DIFERENCIAL = 'DIFERENCIAL', 'Diferencial'

    class Estado(models.TextChoices):
        VERIFICADO = 'VERIFICADO', 'Verificado (SHA-256)'
        RESTAURADO_OK = 'RESTAURADO_OK', 'Restauración Validada'
        FALLIDO = 'FALLIDO', 'Fallido'

    codigo = models.CharField('Código Respaldo', max_length=40, unique=True, db_index=True)
    tipo = models.CharField('Tipo de Respaldo', max_length=20, choices=Tipo.choices, default=Tipo.COMPLETO)
    recurso = models.CharField('Recurso Respaldado', max_length=100, default='Base de Datos SUMAQ')
    base_backup = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='incrementales',
        verbose_name='Respaldo Base (para Incrementales)',
    )
    archivo_nombre = models.CharField('Archivo', max_length=180)
    archivo_ruta = models.CharField('Ruta Local Primaria', max_length=255)
    ruta_secundaria = models.CharField('Ruta Medio Secundario', max_length=255, blank=True, default='')
    ruta_offsite = models.CharField('Ruta / Destino Off-site', max_length=255, blank=True, default='')
    tamano_bytes = models.BigIntegerField('Tamaño (Bytes)', default=0)
    registros_respaldados = models.PositiveIntegerField('Registros Respaldados', default=0)
    checksum_sha256 = models.CharField('Checksum SHA-256', max_length=64)
    cifrado = models.BooleanField('Cifrado AES/Fernet', default=True)
    algoritmo_cifrado = models.CharField('Algoritmo de Cifrado', max_length=60, default='Fernet (AES-128-CBC + HMAC-SHA256)')
    copia_local = models.BooleanField('Copia 1: Almacenamiento Local', default=False)
    copia_medio_secundario = models.BooleanField('Copia 2: Medio Secundario', default=False)
    copia_externa_offsite = models.BooleanField('Copia 3: Destino Off-site', default=False)
    medio_secundario_distinto = models.BooleanField('Medio 2 en Volumen/Disco Distinto', default=False)
    offsite_externo_real = models.BooleanField('Copia 3 en Almacenamiento Externo Real', default=False)
    binlog_file = models.CharField('Archivo Binlog MySQL', max_length=120, blank=True, default='')
    binlog_position = models.BigIntegerField('Posición Binlog MySQL', null=True, blank=True)
    estado = models.CharField('Estado', max_length=20, choices=Estado.choices, default=Estado.VERIFICADO)
    rpo_minutos = models.IntegerField('RPO Aplicado (min)', default=15)
    rto_minutos = models.IntegerField('RTO Objetivo (min)', default=60)
    observaciones = models.TextField('Observaciones', blank=True, default='')
    created_at = models.DateTimeField('Fecha de Ejecución', default=timezone.now)

    class Meta:
        db_table = 'ti_continuidad_respaldos'
        verbose_name = 'Respaldo 3-2-1'
        verbose_name_plural = 'Respaldos 3-2-1'
        ordering = ['-created_at', '-id']

    @classmethod
    def generar_siguiente_codigo(cls) -> str:
        year = timezone.now().year
        base = f"BKP-{year}-"
        existentes = cls.objects.filter(codigo__startswith=base).values_list('codigo', flat=True)
        max_num = 0
        for cod in existentes:
            suf = cod.replace(base, '').split('-')[0]
            if suf.isdigit():
                max_num = max(max_num, int(suf))
        nuevo = max_num + 1
        while cls.objects.filter(codigo=f"{base}{nuevo:04d}").exists():
            nuevo += 1
        return f"{base}{nuevo:04d}"


class DrpDrillEvent(models.Model):
    class Escenario(models.TextChoices):
        CORTE_ENERGIA = 'CORTE_ENERGIA', 'Persistencia Redis AOF y Salud de Servicios'
        CAIDA_RED = 'CAIDA_RED', 'Prueba Real de Idempotencia / Cola Offline'
        FALLA_MASTER_BD = 'FALLA_MASTER_BD', 'Prueba Real de Lectura en Réplica / Failover'
        RESTAURACION_BACKUP = 'RESTAURACION_BACKUP', 'Prueba Real de Restauración BD (Crear -> Borrar -> Restaurar)'

    class Estado(models.TextChoices):
        EXITOSO = 'EXITOSO', 'Exitoso'
        DEGRADADO = 'DEGRADADO', 'Degradado'
        FALLIDO = 'FALLIDO', 'Fallido'

    codigo = models.CharField('Código DRP', max_length=40, unique=True, db_index=True)
    escenario = models.CharField('Escenario de Contingencia', max_length=40, choices=Escenario.choices)
    estado = models.CharField('Resultado', max_length=20, choices=Estado.choices, default=Estado.EXITOSO)
    tiempo_recuperacion_seg = models.FloatField('Tiempo Medido (seg)', default=0.0)
    rto_objetivo_min = models.IntegerField('RTO Objetivo (min)', default=60)
    rpo_objetivo_min = models.IntegerField('RPO Objetivo (min)', default=15)
    detalle_ejecucion = models.TextField('Detalle Técnico de Validación')
    evidencia_json = models.JSONField('Evidencia Técnica Verificable', default=dict, blank=True)
    responsable = models.CharField('Responsable', max_length=120, default='')
    created_at = models.DateTimeField('Fecha de Ejecución', default=timezone.now)

    class Meta:
        db_table = 'ti_drp_simulacros'
        verbose_name = 'Prueba / Simulacro DRP'
        verbose_name_plural = 'Pruebas / Simulacros DRP'
        ordering = ['-created_at', '-id']

    @classmethod
    def generar_siguiente_codigo(cls) -> str:
        year = timezone.now().year
        base = f"DRP-{year}-"
        existentes = cls.objects.filter(codigo__startswith=base).values_list('codigo', flat=True)
        max_num = 0
        for cod in existentes:
            suf = cod.replace(base, '').split('-')[0]
            if suf.isdigit():
                max_num = max(max_num, int(suf))
        nuevo = max_num + 1
        while cls.objects.filter(codigo=f"{base}{nuevo:04d}").exists():
            nuevo += 1
        return f"{base}{nuevo:04d}"
