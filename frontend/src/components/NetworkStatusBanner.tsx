import React, { useEffect, useState } from 'react';
import { WifiOff, RefreshCw, CheckCircle2, CloudOff } from 'lucide-react';
import { OfflineQueue, OfflineOutboxItem } from '../services/offlineQueue';
import { flushOfflineOutbox } from '../services/api';

export const NetworkStatusBanner: React.FC = () => {
  const [isOnline, setIsOnline] = useState<boolean>(() =>
    typeof navigator !== 'undefined' ? navigator.onLine : true
  );
  const [queue, setQueue] = useState<OfflineOutboxItem[]>(() => OfflineQueue.getQueue());
  const [isSyncing, setIsSyncing] = useState<boolean>(false);
  const [syncNotice, setSyncNotice] = useState<string | null>(null);

  const refreshQueue = () => {
    setQueue(OfflineQueue.getQueue());
  };

  const handleFlush = async () => {
    if (!navigator.onLine || isSyncing) return;
    const current = OfflineQueue.getQueue();
    if (current.length === 0) return;

    setIsSyncing(true);
    try {
      const res = await flushOfflineOutbox();
      refreshQueue();
      if (res.synced > 0) {
        setSyncNotice(`Conexión restablecida: ${res.synced} operación(es) sincronizada(s) sin duplicados.`);
        setTimeout(() => setSyncNotice(null), 4500);
      }
    } finally {
      setIsSyncing(false);
    }
  };

  useEffect(() => {
    const onOnline = () => {
      setIsOnline(true);
      handleFlush();
    };
    const onOffline = () => {
      setIsOnline(false);
    };
    const onQueueUpdate = () => {
      refreshQueue();
    };

    window.addEventListener('online', onOnline);
    window.addEventListener('offline', onOffline);
    window.addEventListener('sumaq_offline_queue_updated', onQueueUpdate);

    const timer = window.setInterval(() => {
      if (navigator.onLine && OfflineQueue.getQueue().length > 0) {
        handleFlush();
      }
    }, 15000);

    return () => {
      window.removeEventListener('online', onOnline);
      window.removeEventListener('offline', onOffline);
      window.removeEventListener('sumaq_offline_queue_updated', onQueueUpdate);
      window.clearInterval(timer);
    };
  }, []);

  if (isOnline && queue.length === 0 && !syncNotice) {
    return null;
  }

  return (
    <div
      className={`w-full px-4 py-2 text-xs font-semibold flex flex-wrap items-center justify-between gap-2 z-50 border-b ${
        !isOnline
          ? 'bg-amber-950 text-amber-100 border-amber-800'
          : queue.length > 0
          ? 'bg-blue-950 text-blue-100 border-blue-800'
          : 'bg-emerald-950 text-emerald-100 border-emerald-800'
      }`}
    >
      <div className="flex items-center gap-2">
        {!isOnline ? (
          <>
            <WifiOff className="w-4 h-4 text-amber-400 shrink-0" />
            <span>
              Sin conexión a Internet / Servidor — Modo Contingencia Offline activo.
              {queue.length > 0 && ` (${queue.length} operación(es) guardada(s) en cola local segura)`}
            </span>
          </>
        ) : queue.length > 0 ? (
          <>
            <CloudOff className="w-4 h-4 text-sky-400 shrink-0" />
            <span>
              {queue.length} operación(es) pendiente(s) de sincronización automática desde cola offline.
            </span>
          </>
        ) : (
          <>
            <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
            <span>{syncNotice}</span>
          </>
        )}
      </div>

      {isOnline && queue.length > 0 && (
        <button
          type="button"
          onClick={handleFlush}
          disabled={isSyncing}
          className="px-3 py-1 rounded-lg bg-sky-600 hover:bg-sky-500 text-white text-[11px] font-bold flex items-center gap-1.5 cursor-pointer"
        >
          <RefreshCw className={`w-3 h-3 ${isSyncing ? 'animate-spin' : ''}`} />
          <span>{isSyncing ? 'Sincronizando...' : 'Sincronizar ahora'}</span>
        </button>
      )}
    </div>
  );
};
