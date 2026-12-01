import time
import socket
import threading
from django.conf import settings

_HEALTH_CACHE = {"master_ok": True, "checked_at": 0.0}
_CACHE_TTL_SECONDS = 5.0


def is_master_available(force: bool = False) -> bool:
    """Verifica con caché corta (5s) y timeout estricto (<= 0.8s) si MySQL Master (default) responde."""
    if 'replica' not in settings.DATABASES:
        return True

    now = time.monotonic()
    if not force and (now - _HEALTH_CACHE["checked_at"]) < _CACHE_TTL_SECONDS:
        return _HEALTH_CACHE["master_ok"]

    db_cfg = settings.DATABASES.get('default', {})
    host = db_cfg.get('HOST', '127.0.0.1')
    port = int(db_cfg.get('PORT') or 3306)
    res = {"ok": False}

    def _probe():
        try:
            with socket.create_connection((host, port), timeout=0.7):
                res["ok"] = True
        except Exception:
            res["ok"] = False

    t = threading.Thread(target=_probe, daemon=True)
    t.start()
    t.join(timeout=0.8)

    _HEALTH_CACHE["master_ok"] = res["ok"]
    _HEALTH_CACHE["checked_at"] = time.monotonic()
    return res["ok"]


class PrimaryReplicaRouter:
    """
    Router Master/Replica con failover automático de lectura.
    - Escrituras siempre van a 'default' (Master).
    - Si 'default' cae, las lecturas conmutan automáticamente a 'replica' (Slave).
    - Las lecturas analíticas de TI/Reportes pueden usar 'replica' si está disponible.
    """
    READ_REPLICA_APPS = {'ti'}

    def db_for_read(self, model, **hints):
        if 'replica' not in settings.DATABASES:
            return 'default'

        # Failover automático: si el Master no responde, leer desde la réplica
        if not is_master_available():
            return 'replica'

        # En operación normal, mantener lecturas en default salvo hints explícitos
        if hints.get('use_replica'):
            return 'replica'
        return 'default'

    def db_for_write(self, model, **hints):
        return 'default'

    def allow_relation(self, obj1, obj2, **hints):
        db_set = {'default', 'replica'}
        if obj1._state.db in db_set and obj2._state.db in db_set:
            return True
        return None

    def allow_migrate(self, db, app_label, model_name=None, **hints):
        return db == 'default'
