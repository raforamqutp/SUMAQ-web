export interface OfflineOutboxItem {
  id: string;
  idempotencyKey: string;
  method: string;
  url: string;
  data: any;
  createdAt: string;
  label: string;
  retries: number;
}

const OUTBOX_STORAGE_KEY = 'sumaq_offline_outbox_v1';

function generateUUID(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return 'sumaq-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10);
}

function dispatchQueueUpdate() {
  window.dispatchEvent(new Event('sumaq_offline_queue_updated'));
}

export const OfflineQueue = {
  generateIdempotencyKey(): string {
    return generateUUID();
  },

  getQueue(): OfflineOutboxItem[] {
    try {
      const raw = localStorage.getItem(OUTBOX_STORAGE_KEY);
      if (!raw) return [];
      const parsed = JSON.parse(raw);
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  },

  saveQueue(items: OfflineOutboxItem[]): void {
    try {
      localStorage.setItem(OUTBOX_STORAGE_KEY, JSON.stringify(items));
      dispatchQueueUpdate();
    } catch (e) {
      console.warn('[OfflineQueue] No se pudo guardar cola local:', e);
    }
  },

  enqueue(payload: {
    method: string;
    url: string;
    data: any;
    idempotencyKey?: string;
    label?: string;
  }): OfflineOutboxItem {
    const current = this.getQueue();
    const key = payload.idempotencyKey || generateUUID();
    const existing = current.find(x => x.idempotencyKey === key);
    if (existing) return existing;

    const item: OfflineOutboxItem = {
      id: generateUUID(),
      idempotencyKey: key,
      method: (payload.method || 'POST').toUpperCase(),
      url: payload.url,
      data: payload.data,
      createdAt: new Date().toISOString(),
      label: payload.label || `${(payload.method || 'POST').toUpperCase()} ${payload.url}`,
      retries: 0,
    };

    this.saveQueue([...current, item]);
    return item;
  },

  removeItem(id: string): void {
    const next = this.getQueue().filter(x => x.id !== id);
    this.saveQueue(next);
  },

  clear(): void {
    this.saveQueue([]);
  },

  async flush(sender: (item: OfflineOutboxItem) => Promise<boolean>): Promise<{ synced: number; remaining: number }> {
    const queue = this.getQueue();
    if (queue.length === 0) return { synced: 0, remaining: 0 };

    let synced = 0;
    const remaining: OfflineOutboxItem[] = [];

    for (const item of queue) {
      try {
        const ok = await sender(item);
        if (ok) {
          synced += 1;
        } else {
          remaining.push({ ...item, retries: item.retries + 1 });
        }
      } catch {
        remaining.push({ ...item, retries: item.retries + 1 });
      }
    }

    this.saveQueue(remaining);
    return { synced, remaining: remaining.length };
  },
};
