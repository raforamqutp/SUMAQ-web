import os
import socket
import threading
import time
from django.core.cache.backends.locmem import LocMemCache
from django.core.cache.backends.redis import RedisCache

_REDIS_CHECK_LOCK = threading.Lock()
_REDIS_STATE = {'ok': True, 'checked_at': 0.0}
_CIRCUIT_SECONDS = 5.0


def is_redis_reachable(force: bool = False) -> bool:
    """
    Comprueba conectividad TCP a Redis con timeout estricto (<= 0.6s) incluso si
    el DNS interno de Docker tarda en fallar cuando el contenedor está detenido.
    """
    redis_host = (os.environ.get('REDIS_HOST') or '').strip()
    if not redis_host:
        return False
    redis_port = int(os.environ.get('REDIS_PORT', '6379'))

    now = time.monotonic()
    if not force and (now - _REDIS_STATE['checked_at']) < _CIRCUIT_SECONDS:
        return _REDIS_STATE['ok']

    with _REDIS_CHECK_LOCK:
        now = time.monotonic()
        if not force and (now - _REDIS_STATE['checked_at']) < _CIRCUIT_SECONDS:
            return _REDIS_STATE['ok']

        result = {'ok': False}

        def _probe():
            try:
                with socket.create_connection((redis_host, redis_port), timeout=0.5):
                    result['ok'] = True
            except Exception:
                result['ok'] = False

        t = threading.Thread(target=_probe, daemon=True)
        t.start()
        t.join(timeout=0.6)

        _REDIS_STATE['ok'] = result['ok']
        _REDIS_STATE['checked_at'] = time.monotonic()
        return result['ok']


def mark_redis_down() -> None:
    _REDIS_STATE['ok'] = False
    _REDIS_STATE['checked_at'] = time.monotonic()


class ResilientRedisCache(RedisCache):
    """
    Backend de caché Redis con conmutación automática a LocMemCache en memoria
    si el nodo Redis cae o se reinicia, evitando caídas 500 en throttling, login y APIs.
    """

    def __init__(self, server, params):
        super().__init__(server, params)
        self._fallback = LocMemCache('sumaq-resilient-fallback', params)

    def _call_with_fallback(self, method_name, *args, **kwargs):
        if not is_redis_reachable():
            return getattr(self._fallback, method_name)(*args, **kwargs)
        try:
            return getattr(super(), method_name)(*args, **kwargs)
        except Exception:
            mark_redis_down()
            return getattr(self._fallback, method_name)(*args, **kwargs)

    def add(self, key, value, timeout=None, version=None):
        return self._call_with_fallback('add', key, value, timeout=timeout, version=version)

    def get(self, key, default=None, version=None):
        return self._call_with_fallback('get', key, default=default, version=version)

    def set(self, key, value, timeout=None, version=None):
        return self._call_with_fallback('set', key, value, timeout=timeout, version=version)

    def touch(self, key, timeout=None, version=None):
        return self._call_with_fallback('touch', key, timeout=timeout, version=version)

    def delete(self, key, version=None):
        return self._call_with_fallback('delete', key, version=version)

    def get_many(self, keys, version=None):
        return self._call_with_fallback('get_many', keys, version=version)

    def has_key(self, key, version=None):
        return self._call_with_fallback('has_key', key, version=version)

    def incr(self, key, delta=1, version=None):
        return self._call_with_fallback('incr', key, delta=delta, version=version)

    def decr(self, key, delta=1, version=None):
        return self._call_with_fallback('decr', key, delta=delta, version=version)

    def set_many(self, data, timeout=None, version=None):
        return self._call_with_fallback('set_many', data, timeout=timeout, version=version)

    def delete_many(self, keys, version=None):
        return self._call_with_fallback('delete_many', keys, version=version)

    def clear(self):
        return self._call_with_fallback('clear')
