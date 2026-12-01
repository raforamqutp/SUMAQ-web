import time
from django.core.cache.backends.locmem import LocMemCache
from django.core.cache.backends.redis import RedisCache


class ResilientRedisCache(RedisCache):
    """
    Backend de caché Redis con conmutación automática a LocMemCache en memoria
    si el nodo Redis cae o se reinicia, evitando caídas 500 en throttling, login y APIs.
    """
    _CIRCUIT_SECONDS = 5.0

    def __init__(self, server, params):
        super().__init__(server, params)
        self._fallback = LocMemCache('sumaq-resilient-fallback', params)
        self._down_until = 0.0

    def _call_with_fallback(self, method_name, *args, **kwargs):
        now = time.monotonic()
        if now < self._down_until:
            return getattr(self._fallback, method_name)(*args, **kwargs)
        try:
            return getattr(super(), method_name)(*args, **kwargs)
        except Exception:
            self._down_until = now + self._CIRCUIT_SECONDS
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
