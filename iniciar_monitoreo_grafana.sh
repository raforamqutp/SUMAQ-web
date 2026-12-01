#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "==============================================================================="
echo "       SUMAQ SPA - INICIANDO PROMETHEUS Y GRAFANA (LINUX)"
echo "==============================================================================="

docker compose -f docker-compose.yml -f docker-compose.monitoring.yml up -d prometheus grafana

echo ""
echo "==============================================================================="
echo "Servicios iniciados correctamente:"
echo " * Prometheus : http://localhost:9090"
echo " * Grafana    : http://localhost:3000  (Usuario: admin / Clave: admin)"
echo "==============================================================================="
