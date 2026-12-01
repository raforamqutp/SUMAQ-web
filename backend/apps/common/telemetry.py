import os
import time
import threading
from collections import deque

# Fallback en memoria por proceso si Redis no está disponible (ej. tests locales)
_LOCAL_LOCK = threading.Lock()
_LOCAL_LATENCIES = deque(maxlen=100)
_LOCAL_TIMESTAMPS = deque(maxlen=2000)

_REDIS_LATENCIES_KEY = 'sumaq:telemetry:latencies_ms'
_REDIS_BUCKET_PREFIX = 'sumaq:telemetry:rps:'
_WINDOW_SECONDS = 10


def _get_redis_client():
    redis_host = os.environ.get('REDIS_HOST', '').strip()
    if not redis_host:
        return None
    redis_port = int(os.environ.get('REDIS_PORT', '6379'))
    try:
        import redis
        return redis.Redis(
            host=redis_host,
            port=redis_port,
            socket_connect_timeout=0.25,
            socket_timeout=0.25,
            decode_responses=True,
        )
    except Exception:
        return None


def record_http_metric(duration_ms: float) -> None:
    """Registra latencia real (ms) y marca temporal de petición HTTP."""
    now_sec = int(time.time())
    dur = round(max(0.01, float(duration_ms)), 2)

    with _LOCAL_LOCK:
        _LOCAL_LATENCIES.appendleft(dur)
        _LOCAL_TIMESTAMPS.append(time.time())

    client = _get_redis_client()
    if not client:
        return

    try:
        pipe = client.pipeline(transaction=False)
        pipe.lpush(_REDIS_LATENCIES_KEY, str(dur))
        pipe.ltrim(_REDIS_LATENCIES_KEY, 0, 99)
        pipe.expire(_REDIS_LATENCIES_KEY, 3600)
        bucket_key = f'{_REDIS_BUCKET_PREFIX}{now_sec}'
        pipe.incr(bucket_key, 1)
        pipe.expire(bucket_key, _WINDOW_SECONDS + 5)
        pipe.execute()
    except Exception:
        pass


def get_http_telemetry_summary() -> dict:
    """
    Retorna latencia promedio real (ms), P95 real (ms) y throughput real (req/s)
    medidos en los últimos 10 segundos a partir de tráfico real en Redis/Django.
    """
    latencies = []
    rps = 0.0

    client = _get_redis_client()
    if client:
        try:
            now_sec = int(time.time())
            pipe = client.pipeline(transaction=False)
            pipe.lrange(_REDIS_LATENCIES_KEY, 0, 99)
            bucket_keys = [f'{_REDIS_BUCKET_PREFIX}{now_sec - offset}' for offset in range(_WINDOW_SECONDS)]
            pipe.mget(bucket_keys)
            raw_lats, raw_counts = pipe.execute()

            if raw_lats:
                for val in raw_lats:
                    try:
                        latencies.append(float(val))
                    except (TypeError, ValueError):
                        pass

            if raw_counts:
                total_reqs = sum(int(c) for c in raw_counts if c is not None)
                rps = round(total_reqs / float(_WINDOW_SECONDS), 2)
        except Exception:
            latencies = []

    if not latencies:
        with _LOCAL_LOCK:
            latencies = list(_LOCAL_LATENCIES)
            cutoff = time.time() - _WINDOW_SECONDS
            recent = sum(1 for ts in _LOCAL_TIMESTAMPS if ts >= cutoff)
            rps = round(recent / float(_WINDOW_SECONDS), 2)

    if latencies:
        avg_ms = round(sum(latencies) / len(latencies), 2)
        sorted_lats = sorted(latencies)
        idx = max(0, min(len(sorted_lats) - 1, int(round(0.95 * (len(sorted_lats) - 1)))))
        p95_ms = round(sorted_lats[idx], 2)
    else:
        avg_ms = 0.0
        p95_ms = 0.0

    return {
        'avg_response_time_ms': avg_ms,
        'p95_response_time_ms': p95_ms,
        'throughput_req_per_sec': rps,
        'samples': len(latencies),
    }


class HttpTelemetryMiddleware:
    """
    Middleware ligero que mide la duración real y tasa de peticiones HTTP
    de la API SUMAQ sin afectar tiempos de respuesta ni exponer datos ficticios.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path or ''
        # Excluir el propio endpoint de scrape de Prometheus para no sesgar la telemetría
        if path.startswith('/api/metrics'):
            return self.get_response(request)

        start = time.perf_counter()
        response = self.get_response(request)
        elapsed_ms = (time.perf_counter() - start) * 1000.0

        if path.startswith('/api/'):
            record_http_metric(elapsed_ms)

        return response
