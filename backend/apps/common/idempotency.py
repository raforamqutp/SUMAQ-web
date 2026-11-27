import json
from django.core.cache import cache
from django.http import JsonResponse


class IdempotencyMiddleware:
    """
    Evita duplicidad de operaciones (citas, pagos POS, tickets) cuando una PC
    pierde conexión a mitad de una petición o reintenta desde la cola offline.
    """
    CACHE_TTL_SECONDS = 60 * 60 * 24  # 24 horas
    TARGET_METHODS = {'POST', 'PUT', 'PATCH'}

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method not in self.TARGET_METHODS:
            return self.get_response(request)

        idemp_key = (request.headers.get('X-Idempotency-Key') or '').strip()
        if not idemp_key:
            return self.get_response(request)

        cache_key = f"sumaq_idemp:{request.method}:{request.path}:{idemp_key}"
        try:
            cached = cache.get(cache_key)
        except Exception:
            cached = None

        if cached and isinstance(cached, dict):
            payload = dict(cached.get('body', {}))
            if isinstance(payload, dict):
                payload['_idempotent_replay'] = True
            return JsonResponse(payload, status=cached.get('status', 200))

        response = self.get_response(request)

        if 200 <= response.status_code < 300:
            content_type = response.get('Content-Type', '')
            if 'application/json' in content_type:
                try:
                    parsed_body = json.loads(response.content.decode('utf-8'))
                    cache.set(
                        cache_key,
                        {'status': response.status_code, 'body': parsed_body},
                        timeout=self.CACHE_TTL_SECONDS,
                    )
                except Exception:
                    pass

        return response
