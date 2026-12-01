import os
import time
import shutil
import psutil
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import AllowAny
from rest_framework import status
from django.db import connection
from django.utils import timezone
from django.http import HttpResponse
from .telemetry import get_http_telemetry_summary
from .cache import is_redis_reachable, mark_redis_down
from config.db_router import is_master_available


def _probe_redis_stats():
    """Consulta PING e INFO stats/persistence reales en Redis si está configurado."""
    redis_host = os.environ.get('REDIS_HOST', '').strip()
    if not redis_host or not is_redis_reachable(force=True):
        return {"up": 0, "hit_ratio": 0.0, "aof_enabled": 0}
    redis_port = int(os.environ.get('REDIS_PORT', '6379'))
    try:
        import redis
        client = redis.Redis(host=redis_host, port=redis_port, socket_connect_timeout=1.0, socket_timeout=1.0)
        client.ping()
        stats = client.info('stats') or {}
        pers = client.info('persistence') or {}
        hits = float(stats.get('keyspace_hits', 0))
        misses = float(stats.get('keyspace_misses', 0))
        ratio = round((hits / (hits + misses)) * 100.0, 2) if (hits + misses) > 0 else 0.0
        aof = 1 if int(pers.get('aof_enabled', 0)) == 1 else 0
        return {"up": 1, "hit_ratio": ratio, "aof_enabled": aof}
    except Exception:
        return {"up": 0, "hit_ratio": 0.0, "aof_enabled": 0}


class HealthCheckView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        db_status = "healthy"
        latency_ms = 0.0

        try:
            start = time.perf_counter()
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
        except Exception as e:
            db_status = f"unhealthy: {str(e)}"
            return Response(
                {
                    "status": "unhealthy",
                    "database": db_status,
                    "database_latency_ms": latency_ms,
                    "timestamp": timezone.now().isoformat(),
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        return Response(
            {
                "status": "healthy",
                "database": "healthy",
                "database_latency_ms": latency_ms,
                "timestamp": timezone.now().isoformat(),
            },
            status=status.HTTP_200_OK,
        )


class PrometheusMetricsView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        db_up = 1
        db_latency_ms = 0.0
        if not is_master_available(force=True):
            db_up = 0
        else:
            try:
                start = time.perf_counter()
                with connection.cursor() as cursor:
                    cursor.execute("SELECT 1")
                    cursor.fetchone()
                db_latency_ms = round((time.perf_counter() - start) * 1000, 2)
            except Exception:
                db_up = 0

        cpu_pct = round(psutil.cpu_percent(interval=0.1), 2)
        ram_pct = round(psutil.virtual_memory().percent, 2)
        disk = shutil.disk_usage(os.getcwd())
        disk_pct = round((disk.used / disk.total) * 100.0, 2) if disk.total > 0 else 0.0
        redis_stats = _probe_redis_stats()
        http_stats = get_http_telemetry_summary()

        lines = [
            "# HELP sumaq_backend_up Estado del backend Django (1 = UP, 0 = DOWN)",
            "# TYPE sumaq_backend_up gauge",
            "sumaq_backend_up 1",
            "",
            "# HELP sumaq_database_up Estado de conectividad Base de Datos Primaria",
            "# TYPE sumaq_database_up gauge",
            f"sumaq_database_up {db_up}",
            "",
            "# HELP sumaq_database_latency_ms Latencia real de consulta SELECT 1 en ms",
            "# TYPE sumaq_database_latency_ms gauge",
            f"sumaq_database_latency_ms {db_latency_ms}",
            "",
            "# HELP sumaq_http_response_time_ms Tiempo promedio real de respuesta HTTP API en ms",
            "# TYPE sumaq_http_response_time_ms gauge",
            f"sumaq_http_response_time_ms {http_stats['avg_response_time_ms']}",
            "",
            "# HELP sumaq_http_p95_response_time_ms Latencia real percentil 95 HTTP API en ms",
            "# TYPE sumaq_http_p95_response_time_ms gauge",
            f"sumaq_http_p95_response_time_ms {http_stats['p95_response_time_ms']}",
            "",
            "# HELP sumaq_throughput_req_per_sec Tasa real de peticiones por segundo (ventana 10s)",
            "# TYPE sumaq_throughput_req_per_sec gauge",
            f"sumaq_throughput_req_per_sec {http_stats['throughput_req_per_sec']}",
            "",
            "# HELP sumaq_cpu_usage_percent Utilizacion real de CPU del servidor",
            "# TYPE sumaq_cpu_usage_percent gauge",
            f"sumaq_cpu_usage_percent {cpu_pct}",
            "",
            "# HELP sumaq_memory_usage_percent Utilizacion real de Memoria RAM",
            "# TYPE sumaq_memory_usage_percent gauge",
            f"sumaq_memory_usage_percent {ram_pct}",
            "",
            "# HELP sumaq_disk_usage_percent Utilizacion real de Disco",
            "# TYPE sumaq_disk_usage_percent gauge",
            f"sumaq_disk_usage_percent {disk_pct}",
            "",
            "# HELP sumaq_redis_up Estado real de conectividad Redis",
            "# TYPE sumaq_redis_up gauge",
            f"sumaq_redis_up {redis_stats['up']}",
            "",
            "# HELP sumaq_redis_aof_enabled Persistencia AOF activa en Redis (1 = SI, 0 = NO)",
            "# TYPE sumaq_redis_aof_enabled gauge",
            f"sumaq_redis_aof_enabled {redis_stats['aof_enabled']}",
            "",
            "# HELP sumaq_redis_cache_hit_ratio Tasa real de acierto de cache Redis (%)",
            "# TYPE sumaq_redis_cache_hit_ratio gauge",
            f"sumaq_redis_cache_hit_ratio {redis_stats['hit_ratio']}",
            "",
        ]
        return HttpResponse("\n".join(lines), content_type="text/plain; version=0.0.4; charset=utf-8")
