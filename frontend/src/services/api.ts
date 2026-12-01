import axios from 'axios';
import { OfflineQueue, OfflineOutboxItem } from './offlineQueue';

const API_BASE_URL = import.meta.env.VITE_API_URL || '/api';

export const apiClient = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    'Content-Type': 'application/json',
  },
});

// Adjuntar JWT e Idempotency Key en mutaciones para prevenir duplicados tras reconexión
apiClient.interceptors.request.use(
  (config) => {
    const token = localStorage.getItem('sumaq_access_token');
    if (token && config.headers) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    const method = (config.method || 'GET').toUpperCase();
    if (['POST', 'PUT', 'PATCH'].includes(method) && config.headers && !config.headers['X-Idempotency-Key']) {
      config.headers['X-Idempotency-Key'] = OfflineQueue.generateIdempotencyKey();
    }
    return config;
  },
  (error) => Promise.reject(error)
);

// Refresh automático de token (401) + Cola Offline ante corte de red/servidor
apiClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config;
    if (error.response?.status === 401 && !originalRequest._retry) {
      const refreshToken = localStorage.getItem('sumaq_refresh_token');
      if (refreshToken) {
        originalRequest._retry = true;
        try {
          const res = await axios.post(`${API_BASE_URL}/auth/refresh/`, {
            refresh: refreshToken,
          });
          const newAccess = res.data.access;
          localStorage.setItem('sumaq_access_token', newAccess);
          originalRequest.headers.Authorization = `Bearer ${newAccess}`;
          return apiClient(originalRequest);
        } catch (refreshErr) {
          localStorage.removeItem('sumaq_access_token');
          localStorage.removeItem('sumaq_refresh_token');
          localStorage.removeItem('sumaq_user');
        }
      }
    }

    const method = (originalRequest?.method || 'GET').toUpperCase();
    const isNetworkOrGatewayError =
      !error.response ||
      error.code === 'ERR_NETWORK' ||
      [502, 503, 504].includes(error.response?.status);
    const reqUrl = String(originalRequest?.url || '');
    const allowQueue =
      ['POST', 'PUT', 'PATCH'].includes(method) &&
      originalRequest?.headers?.['X-Offline-Queue'] !== 'false' &&
      !reqUrl.includes('/auth/login') &&
      !reqUrl.includes('/auth/refresh');

    if (isNetworkOrGatewayError && allowQueue) {
      let parsedData = originalRequest.data;
      if (typeof parsedData === 'string') {
        try {
          parsedData = JSON.parse(parsedData);
        } catch {
          // mantener string si no es JSON
        }
      }
      const queued = OfflineQueue.enqueue({
        method,
        url: reqUrl,
        data: parsedData,
        idempotencyKey: originalRequest.headers?.['X-Idempotency-Key'],
      });
      return Promise.resolve({
        data: {
          queued_offline: true,
          idempotency_key: queued.idempotencyKey,
          message: 'Sin conexión: operación guardada en cola segura para sincronización automática.',
        },
        status: 202,
        statusText: 'Accepted (Offline Outbox)',
        headers: {},
        config: originalRequest,
      });
    }

    return Promise.reject(error);
  }
);

export async function flushOfflineOutbox(): Promise<{ synced: number; remaining: number }> {
  const result = await OfflineQueue.flush(async (item: OfflineOutboxItem) => {
    const cleanUrl = item.url.startsWith('/api/') ? item.url.slice(4) : item.url;
    const res = await apiClient.request({
      method: item.method as any,
      url: cleanUrl,
      data: item.data,
      headers: {
        'X-Idempotency-Key': item.idempotencyKey,
        'X-Offline-Queue': 'false',
      },
    });
    return res.status >= 200 && res.status < 300;
  });

  if (result.synced > 0) {
    window.dispatchEvent(new Event('sumaq_offline_synced'));
  }
  return result;
}

// Descarga de PDF con fallback a nueva pestaña si falla el blob
export async function downloadPdf(endpointUrl: string, defaultFilename: string = 'Comprobante_Sumaq.pdf') {
  try {
    const response = await apiClient.get(endpointUrl, {
      responseType: 'blob',
    });
    const blob = new Blob([response.data], { type: 'application/pdf' });
    const blobUrl = window.URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = blobUrl;
    link.download = defaultFilename;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    setTimeout(() => window.URL.revokeObjectURL(blobUrl), 1000);
  } catch (error) {
    console.error('Error descargando PDF mediante blob:', error);
    const token = localStorage.getItem('sumaq_access_token');
    const separator = endpointUrl.includes('?') ? '&' : '?';
    let fullUrl = endpointUrl;
    if (!fullUrl.startsWith('http')) {
      if (!fullUrl.startsWith('/api/')) {
        fullUrl = `/api${fullUrl.startsWith('/') ? '' : '/'}${fullUrl}`;
      }
    }
    const targetUrl = token ? `${fullUrl}${separator}token=${token}` : fullUrl;
    window.open(targetUrl, '_blank');
  }
}

