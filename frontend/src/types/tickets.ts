export type TicketType = 'SOLICITUD_SERVICIO' | 'SOLICITUD_INFORMACION' | 'SOLICITUD_ACCESO' | 'INCIDENCIA' | 'SOLICITUD_CAMBIO';

export type TicketPriority = 'P1_CRITICA' | 'P2_ALTA' | 'P3_MEDIA' | 'P4_BAJA';

export type TicketStatus = 'ABIERTO' | 'EN_PROCESO' | 'PENDIENTE_APROBACION' | 'APROBADO' | 'RESUELTO' | 'CERRADO';

export type AreaCambio = 'INFRAESTRUCTURA' | 'APLICACIONES' | 'DOCUMENTACION' | 'CALENDARIO';

export type TipoCambio = 'NORMAL' | 'EMERGENCIA' | 'ESTANDAR';

export type ImpactoRiesgo = 'BAJO' | 'MEDIO' | 'ALTO';

export interface JiraServerConfigStatus {
  configured: boolean;
  domain: string;
  email: string;
  project_key: string;
}

export interface Ticket {
  id: string;
  tipo: TicketType;
  prioridad: TicketPriority;
  asunto: string;
  descripcion: string;
  modulo: string;
  solicitanteNombre: string;
  solicitanteEmail: string;
  solicitanteRol: string;
  fechaCreacion: string;
  slaHoras: number;
  slaFechaLimite: string;
  estado: TicketStatus;
  asignadoA?: string;
  aprobadoPorGerencia?: boolean;
  aprobadorNombre?: string;
  fechaAprobacion?: string;
  resolucionTecnica?: string;
  fechaResolucion?: string;
  githubUrl?: string;
  jiraKey?: string;
  jiraUrl?: string;
  kdbCodigo?: string;
  kdb_codigo?: string;

  areaCambio?: AreaCambio;
  tipoCambio?: TipoCambio;
  impactoRiesgo?: ImpactoRiesgo;
  ventanaMantenimiento?: string;
  planRollback?: string;
  cabAprobador?: string;
  cabActa?: string;
  cabFechaAprobacion?: string;
}

export interface IncidenciaModuloStat {
  modulo: string;
  count: number;
  percentage: number;
}

export interface UltimoCambioArea {
  codigo: string;
  asunto: string;
  tipo_cambio: string;
  impacto_riesgo: string;
  estado: string;
  cab_acta_numero?: string;
  cab_aprobado_por?: string;
  fecha?: string;
}

export interface ProblemaDetectado {
  modulo: string;
  incidencias_count: number;
  sugerencia_itil: string;
  solucion_kedb?: string;
  kdb_codigo?: string;
  kdb_titulo?: string;
  rfc_codigo?: string;
  estado_problema: string;
  tickets_relacionados: string[];
}

export interface IncidenciaPendiente {
  codigo: string;
  asunto: string;
  modulo: string;
  tipo: string;
  prioridad: string;
  estado: string;
  solicitante: string;
  jira_key?: string;
  kdb_codigo?: string;
  sla_fecha_limite: string;
}

export interface EvolucionTemporalPoint {
  fecha: string;
  label: string;
  count: number;
}

export interface TecnicoMatrizRow {
  nombre: string;
  rol: string;
  area: string;
  total: number;
  resueltos: number;
  en_curso: number;
  is_cab?: boolean;
  sla_pct: number | null;
}

export interface ITILDashboardMetrics {
  total: number;
  abiertos: number;
  en_proceso: number;
  pendientes_aprobacion: number;
  aprobados: number;
  resueltos: number;
  sla_cumplimiento_porcentaje: number | null;
  total_rfcs: number;
  rfcs_aprobados: number;
  rfcs_pendientes: number;
  incidencias_por_modulo: IncidenciaModuloStat[];
  ultima_incidencia: any | null;
  ultimo_cambio_por_area: Record<string, UltimoCambioArea | null>;
  problemas_detectados: ProblemaDetectado[];
  incidencias_pendientes: IncidenciaPendiente[];
  evolucion_temporal?: EvolucionTemporalPoint[];
  matriz_tecnicos?: TecnicoMatrizRow[];
}

export interface KdbArticle {
  id: number;
  codigo: string;
  titulo: string;
  categoria: string;
  modulo: string;
  prioridad: TicketPriority | string;
  sintoma: string;
  causaRaiz: string;
  causa_raiz?: string;
  solucionWorkaround: string;
  solucion_workaround?: string;
  tiempoEstimado: string;
  tiempo_estimado?: string;
  jiraRef?: string;
  jira_ref?: string;
  activo: boolean;
  vecesUtilizado?: number;
  veces_utilizado?: number;
  ticketsVinculados?: string[];
  tickets_vinculados?: string[];
  created_at?: string;
  updated_at?: string;
}

export type MonitoringEventLevel = 'INFO' | 'WARNING' | 'ERROR' | 'CRITICAL';

export type MonitoringComponent =
  | 'MYSQL_MASTER'
  | 'MYSQL_SLAVE'
  | 'REDIS_CACHE'
  | 'BACKEND_API'
  | 'NGINX_GATEWAY'
  | 'PASARELA_NIUBIZ'
  | 'SEGURIDAD_AUTH'
  | 'HOST_SISTEMA';

export type MonitoringEventStatus = 'ACTIVO' | 'MITIGADO' | 'ESCALADO' | 'CERRADO';

export interface MonitoringEvent {
  id: number;
  codigo: string;
  nivel: MonitoringEventLevel;
  nivelDisplay?: string;
  componente: MonitoringComponent | string;
  componenteDisplay?: string;
  metrica: string;
  valorRegistrado: string;
  valor_registrado?: string;
  valorNumerico: number;
  valor_numerico?: number;
  umbralReferencia: string;
  umbral_referencia?: string;
  descripcion: string;
  procesoNegocio: string;
  proceso_negocio?: string;
  generaIncidente: boolean;
  genera_incidente?: boolean;
  justificacionIncidente: string;
  justificacion_incidente?: string;
  impacto: 'BAJO' | 'MEDIO' | 'ALTO';
  urgencia: 'BAJA' | 'MEDIA' | 'ALTA';
  prioridadAsignada: string;
  prioridad_asignada?: string;
  responsable: string;
  accionRespuesta: string;
  accion_respuesta?: string;
  tiempoRespuestaMax: string;
  tiempo_respuesta_max?: string;
  estado: MonitoringEventStatus;
  estadoDisplay?: string;
  ticketCodigo: string;
  ticket_codigo?: string;
  fechaDeteccion?: string;
  created_at?: string;
}

export interface MonitoringPolicyItem {
  id: number;
  codigo: string;
  metrica: string;
  componente: string;
  unidad: string;
  umbral_info_max: number;
  umbral_warning_max: number;
  umbral_error_max: number;
  intervalo_seg: number;
  activo: boolean;
  updated_at?: string;
}

export interface MonitoringHealthResponse {
  timestamp: string;
  servicios: {
    cpu: {
      online: boolean;
      used_pct: number | null;
      cores: number | null;
      nivel: MonitoringEventLevel;
    };
    database: {
      online: boolean;
      engine: string;
      latency_ms: number | null;
      nivel: MonitoringEventLevel;
    };
    memory: {
      online: boolean;
      used_pct: number | null;
      used_gb: number | null;
      total_gb: number | null;
      free_gb: number | null;
      nivel: MonitoringEventLevel;
    };
    disk: {
      online: boolean;
      used_pct: number | null;
      used_gb: number | null;
      total_gb: number | null;
      free_gb: number | null;
      nivel: MonitoringEventLevel;
    };
    cache_api: {
      online: boolean;
      configurado: boolean;
      latency_ms: number | null;
      aof_enabled: boolean;
      persistencia: string;
      detalle: string;
      nivel: MonitoringEventLevel;
    };
  };
  resumen_eventos: {
    total: number;
    info: number;
    warning: number;
    error: number;
    critical: number;
    incidentes_generados: number;
    activos: number;
    mitigados: number;
  };
  politicas_monitoreo: MonitoringPolicyItem[];
}

export interface ContinuityBackupRecordItem {
  id: number;
  codigo: string;
  tipo: string;
  base_backup_codigo?: string | null;
  recurso: string;
  archivo_nombre: string;
  archivo_ruta: string;
  ruta_secundaria: string;
  ruta_offsite: string;
  tamano_kb: number;
  registros_respaldados: number;
  checksum_sha256: string;
  cifrado: boolean;
  algoritmo_cifrado: string;
  copia_local: boolean;
  copia_medio_secundario: boolean;
  copia_externa_offsite: boolean;
  medio_secundario_distinto: boolean;
  offsite_externo_real: boolean;
  binlog_file?: string;
  binlog_position?: number | null;
  estado: string;
  observaciones: string;
  created_at: string;
}

export interface DrpDrillItem {
  id: number;
  codigo: string;
  escenario: string;
  escenarioDisplay: string;
  estado: string;
  tiempo_recuperacion_seg: number;
  rto_objetivo_min: number;
  rpo_objetivo_min: number;
  detalle_ejecucion: string;
  evidencia_json?: Record<string, any>;
  responsable: string;
  created_at: string;
}

export interface CriticalServiceRuntimeItem {
  id: number;
  codigo: string;
  servicio: string;
  criticidad: string;
  criticidad_raw: string;
  rto_objetivo_min: number;
  rpo_objetivo_min: number;
  rto: string;
  rpo: string;
  estrategia: string;
  tipo_sonda: string;
  target_url: string;
  estado: string;
  online: boolean;
  latencia_ms: number | null;
  detalle_sonda: string;
  ultima_medicion: string;
}

export interface ContinuityOverviewResponse {
  disponibilidad_real_pct: number | null;
  chequeos_ok: number;
  chequeos_total: number;
  rto_max_minutos: number;
  rpo_objetivo_minutos: number;
  rpo_actual_minutos: number | null;
  regla_321_cumplida: boolean;
  regla_321_copias_locales_ok: boolean;
  cluster_ha: {
    master: { nombre: string; online: boolean; latencia_ms: number | null; rol: string; detalle: string };
    replica: {
      nombre: string;
      configurado: boolean;
      online: boolean;
      sincronizada: boolean;
      latencia_ms: number | null;
      io_running: string;
      sql_running: string;
      seconds_behind_master: number | null;
      rol: string;
      detalle: string;
    };
    redis: {
      nombre: string;
      configurado: boolean;
      online: boolean;
      latencia_ms: number | null;
      aof_enabled: boolean;
      persistencia: string;
      detalle: string;
    };
    router_ha: {
      activo: boolean;
      failover_conmutado: boolean;
      politica: string;
    };
  };
  servicios_criticos: CriticalServiceRuntimeItem[];
  respaldos: ContinuityBackupRecordItem[];
  simulacros_drp: DrpDrillItem[];
  matriz_eventos_drp: Array<{
    id: number;
    codigo: string;
    evento: string;
    tipo: string;
    responsable: string;
    accion: string;
    tiempo_maximo: string;
    paso_runbook: string;
    orden: number;
  }>;
  runbook_pasos: string[];
}
