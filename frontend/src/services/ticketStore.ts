import {
  Ticket,
  TicketPriority,
  TicketType,
  JiraServerConfigStatus,
  AreaCambio,
  TipoCambio,
  ImpactoRiesgo,
  ITILDashboardMetrics,
  KdbArticle,
  MonitoringEvent,
  MonitoringHealthResponse,
  ContinuityOverviewResponse,
} from '../types/tickets';
import { apiClient } from './api';

function normalizeTicket(t: any): Ticket {
  return {
    id: t.id || t.codigo,
    tipo: t.tipo,
    prioridad: t.prioridad,
    asunto: t.asunto,
    descripcion: t.descripcion,
    modulo: t.modulo || 'General',
    solicitanteNombre: t.solicitanteNombre || t.solicitante_nombre || '',
    solicitanteEmail: t.solicitanteEmail || t.solicitante_email || '',
    solicitanteRol: t.solicitanteRol || t.solicitante_rol || '',
    fechaCreacion: t.fechaCreacion || t.created_at || '',
    slaHoras: t.slaHoras ?? t.sla_horas ?? 24,
    slaFechaLimite: t.slaFechaLimite || t.sla_fecha_limite || '',
    estado: t.estado || 'ABIERTO',
    asignadoA: t.asignadoA || t.asignado_a || '',
    aprobadoPorGerencia: t.aprobadoPorGerencia ?? t.aprobado_por_gerencia ?? false,
    aprobadorNombre: t.aprobadorNombre || t.aprobador_nombre || '',
    fechaAprobacion: t.fechaAprobacion || t.fecha_aprobacion || '',
    resolucionTecnica: t.resolucionTecnica || t.resolucion_tecnica || '',
    fechaResolucion: t.fechaResolucion || t.fecha_resolucion || '',
    jiraKey: t.jiraKey || t.jira_key || '',
    jiraUrl: t.jiraUrl || t.jira_url || '',
    githubUrl: t.githubUrl || t.github_url || '',
    kdbCodigo: t.kdbCodigo || t.kdb_codigo || '',
    kdb_codigo: t.kdb_codigo || t.kdbCodigo || '',
    areaCambio: t.areaCambio || t.area_cambio,
    tipoCambio: t.tipoCambio || t.tipo_cambio,
    impactoRiesgo: t.impactoRiesgo || t.impacto_riesgo,
    ventanaMantenimiento: t.ventanaMantenimiento || t.ventana_mantenimiento || '',
    planRollback: t.planRollback || t.plan_rollback || '',
    cabAprobador: t.cabAprobador || t.cab_aprobado_por || '',
    cabActa: t.cabActa || t.cab_acta_numero || '',
    cabFechaAprobacion: t.cabFechaAprobacion || t.cab_fecha_aprobacion || '',
  };
}

function dispatchTicketsUpdated() {
  window.dispatchEvent(new Event('sumaq_tickets_updated'));
}

export const TicketStore = {
  async syncWithBackend(): Promise<Ticket[]> {
    const resp = await apiClient.get('/ti/tickets/');
    const data = resp.data;
    const rawList: any[] = Array.isArray(data) ? data : (data?.results || []);
    return rawList.map(normalizeTicket);
  },

  async createTicket(payload: {
    tipo: TicketType;
    prioridad: TicketPriority;
    asunto: string;
    descripcion: string;
    modulo: string;
    solicitanteNombre?: string;
    solicitanteEmail?: string;
    solicitanteRol?: string;
    areaCambio?: AreaCambio;
    tipoCambio?: TipoCambio;
    impactoRiesgo?: ImpactoRiesgo;
    ventanaMantenimiento?: string;
    planRollback?: string;
    kdbCodigo?: string;
  }): Promise<{ ticket?: Ticket; queued_offline?: boolean; message?: string }> {
    const body = {
      tipo: payload.tipo,
      prioridad: payload.prioridad,
      modulo: payload.modulo,
      asunto: payload.asunto,
      descripcion: payload.descripcion,
      solicitante_nombre: payload.solicitanteNombre || '',
      solicitante_email: payload.solicitanteEmail || '',
      solicitante_rol: payload.solicitanteRol || '',
      area_cambio: payload.areaCambio,
      tipo_cambio: payload.tipoCambio,
      impacto_riesgo: payload.impactoRiesgo,
      ventana_mantenimiento: payload.ventanaMantenimiento || '',
      plan_rollback: payload.planRollback || '',
      kdb_codigo: payload.kdbCodigo || '',
    };

    const resp = await apiClient.post('/ti/tickets/', body);
    if (resp.status === 202 && resp.data?.queued_offline) {
      return { queued_offline: true, message: resp.data.message };
    }
    const created = normalizeTicket(resp.data);
    dispatchTicketsUpdated();
    return { ticket: created };
  },

  async updateTicket(id: string, updates: Partial<Ticket>): Promise<Ticket | null> {
    const body: any = {};
    if (updates.estado !== undefined) body.estado = updates.estado;
    if (updates.asignadoA !== undefined) body.asignado_a = updates.asignadoA;
    if (updates.resolucionTecnica !== undefined) body.resolucion_tecnica = updates.resolucionTecnica;
    if (updates.githubUrl !== undefined) body.github_url = updates.githubUrl;
    if (updates.jiraKey !== undefined) body.jira_key = updates.jiraKey;
    if (updates.kdbCodigo !== undefined) body.kdb_codigo = updates.kdbCodigo;
    if (updates.prioridad !== undefined) body.prioridad = updates.prioridad;
    if (updates.modulo !== undefined) body.modulo = updates.modulo;
    if (updates.asunto !== undefined) body.asunto = updates.asunto;
    if (updates.descripcion !== undefined) body.descripcion = updates.descripcion;
    if (updates.ventanaMantenimiento !== undefined) body.ventana_mantenimiento = updates.ventanaMantenimiento;
    if (updates.planRollback !== undefined) body.plan_rollback = updates.planRollback;

    const resp = await apiClient.patch(`/ti/tickets/${id}/`, body);
    if (resp.status === 202 && resp.data?.queued_offline) {
      return null;
    }
    dispatchTicketsUpdated();
    return normalizeTicket(resp.data);
  },

  async approveTicket(id: string, aprobadorNombre?: string): Promise<Ticket | null> {
    const resp = await apiClient.post(`/ti/tickets/${id}/aprobar/`, {
      aprobador_nombre: aprobadorNombre || '',
    });
    if (resp.status === 202 && resp.data?.queued_offline) return null;
    dispatchTicketsUpdated();
    return resp.data?.ticket ? normalizeTicket(resp.data.ticket) : null;
  },

  async approveCabTicket(id: string, cabAprobador?: string, cabActa?: string): Promise<Ticket | null> {
    const resp = await apiClient.post(`/ti/tickets/${id}/cab-aprobar/`, {
      cab_aprobador: cabAprobador || '',
      cab_acta: cabActa || '',
    });
    if (resp.status === 202 && resp.data?.queued_offline) return null;
    dispatchTicketsUpdated();
    return resp.data?.ticket ? normalizeTicket(resp.data.ticket) : null;
  },

  async resolveTicket(
    id: string,
    payload: {
      resolucionTecnica: string;
      asignadoA?: string;
      githubUrl?: string;
      jiraKey?: string;
      kdbCodigo?: string;
    }
  ): Promise<Ticket | null> {
    const resp = await apiClient.patch(`/ti/tickets/${id}/resolver/`, {
      resolucion_tecnica: payload.resolucionTecnica,
      asignado_a: payload.asignadoA || '',
      github_url: payload.githubUrl || '',
      jira_key: payload.jiraKey || '',
      kdb_codigo: payload.kdbCodigo || '',
    });
    if (resp.status === 202 && resp.data?.queued_offline) return null;
    dispatchTicketsUpdated();
    return resp.data?.ticket ? normalizeTicket(resp.data.ticket) : null;
  },

  async getMetrics(): Promise<ITILDashboardMetrics | null> {
    const resp = await apiClient.get('/ti/tickets/metricas/');
    return resp.data as ITILDashboardMetrics;
  },

  // KDB
  async getKdbArticles(categoria?: string, search?: string): Promise<KdbArticle[]> {
    const params: Record<string, string> = {};
    if (categoria && categoria !== 'TODOS') params.categoria = categoria;
    if (search) params.search = search;
    const resp = await apiClient.get('/ti/kdb/', { params });
    const data = resp.data;
    return Array.isArray(data) ? data : (data?.results || []);
  },

  async createKdbArticle(payload: {
    codigo?: string;
    titulo: string;
    categoria: string;
    modulo: string;
    prioridad: string;
    sintoma: string;
    causa_raiz: string;
    solucion_workaround: string;
    tiempo_estimado: string;
    jira_ref?: string;
  }): Promise<KdbArticle | null> {
    const resp = await apiClient.post('/ti/kdb/', payload);
    return resp.data as KdbArticle;
  },

  async updateKdbArticle(id: number | string, payload: Partial<KdbArticle>): Promise<KdbArticle | null> {
    const resp = await apiClient.patch(`/ti/kdb/${id}/`, payload);
    return resp.data as KdbArticle;
  },

  async deleteKdbArticle(id: number | string): Promise<boolean> {
    const resp = await apiClient.delete(`/ti/kdb/${id}/`);
    return resp.status >= 200 && resp.status < 300;
  },

  // Jira Cloud (solo estado de servidor; credenciales viven únicamente en .env del backend)
  async getJiraServerStatus(): Promise<JiraServerConfigStatus> {
    const resp = await apiClient.get('/ti/jira/config/');
    return resp.data as JiraServerConfigStatus;
  },

  async testJiraConnection(): Promise<{ success: boolean; message?: string; error?: string; configured?: boolean }> {
    try {
      const resp = await apiClient.post('/ti/jira/test-connection/', {}, { headers: { 'X-Offline-Queue': 'false' } });
      return resp.data;
    } catch (err: any) {
      return {
        success: false,
        error: err?.response?.data?.error || err?.response?.data?.message || err?.message || 'Error conectando con Jira Cloud.',
      };
    }
  },

  // Monitoreo Real
  async getMonitoringEvents(filters?: {
    nivel?: string;
    componente?: string;
    genera_incidente?: string;
    estado?: string;
    search?: string;
  }): Promise<MonitoringEvent[]> {
    const params: Record<string, string> = {};
    if (filters?.nivel && filters.nivel !== 'TODOS') params.nivel = filters.nivel;
    if (filters?.componente && filters.componente !== 'TODOS') params.componente = filters.componente;
    if (filters?.genera_incidente && filters.genera_incidente !== 'TODOS') params.genera_incidente = filters.genera_incidente;
    if (filters?.estado && filters.estado !== 'TODOS') params.estado = filters.estado;
    if (filters?.search) params.search = filters.search;
    const resp = await apiClient.get('/ti/monitoring/', { params });
    const data = resp.data;
    return Array.isArray(data) ? data : (data?.results || []);
  },

  async getMonitoringHealth(): Promise<MonitoringHealthResponse> {
    const resp = await apiClient.get('/ti/monitoring/health/');
    return resp.data as MonitoringHealthResponse;
  },

  async captureLiveTelemetry(): Promise<{
    success: boolean;
    eventos_registrados: number;
    incidentes_generados: number;
    eventos: MonitoringEvent[];
    tickets: Ticket[];
  }> {
    const resp = await apiClient.post(
      '/ti/monitoring/capture-live/',
      {},
      { headers: { 'X-Offline-Queue': 'false' } }
    );
    if (resp.data?.incidentes_generados > 0) {
      dispatchTicketsUpdated();
    }
    return resp.data;
  },

  async updateMonitoringPolicy(
    id: number,
    payload: { umbral_info_max?: number; umbral_warning_max?: number; umbral_error_max?: number; intervalo_seg?: number }
  ): Promise<any> {
    const resp = await apiClient.patch(`/ti/monitoring/policies/${id}/`, payload);
    return resp.data;
  },

  async mitigateMonitoringEvent(
    id: number | string,
    payload: { estado?: string; accion_respuesta?: string }
  ): Promise<MonitoringEvent | null> {
    const resp = await apiClient.post(`/ti/monitoring/${id}/mitigar/`, payload);
    return resp.data?.evento || null;
  },

  // Continuidad, HA, Respaldos 3-2-1, Restauración Real y Pruebas DRP
  async getContinuityOverview(runProbes: boolean = true): Promise<ContinuityOverviewResponse> {
    const resp = await apiClient.get('/ti/continuity/overview/', {
      params: { probe: runProbes ? 'true' : 'false' },
    });
    return resp.data as ContinuityOverviewResponse;
  },

  async runContinuityBackup(tipo: 'COMPLETO' | 'INCREMENTAL' | 'DIFERENCIAL' = 'COMPLETO'): Promise<any> {
    const resp = await apiClient.post(
      '/ti/continuity/backup/',
      { tipo },
      { headers: { 'X-Offline-Queue': 'false' } }
    );
    return resp.data;
  },

  async verifyContinuityRestore(backupId?: number, applyRestore: boolean = false): Promise<any> {
    const resp = await apiClient.post(
      '/ti/continuity/verify-restore/',
      {
        ...(backupId ? { backup_id: backupId } : {}),
        apply_restore: applyRestore,
      },
      { headers: { 'X-Offline-Queue': 'false' } }
    );
    return resp.data;
  },

  async simulateDrpDrill(escenario: string): Promise<any> {
    const resp = await apiClient.post(
      '/ti/continuity/simulate-drill/',
      { escenario },
      { headers: { 'X-Offline-Queue': 'false' } }
    );
    return resp.data;
  },

  async updateCriticalService(
    id: number,
    payload: { rto_objetivo_min?: number; rpo_objetivo_min?: number; estrategia_ha?: string; target_url?: string }
  ): Promise<any> {
    const resp = await apiClient.patch(`/ti/continuity/services/${id}/`, payload);
    return resp.data;
  },
};
