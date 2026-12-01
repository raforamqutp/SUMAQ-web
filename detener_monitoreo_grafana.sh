#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "==============================================================================="
echo "       SUMAQ SPA - DETENIENDO MONITOREO (PROMETHEUS Y GRAFANA)"
echo "==============================================================================="

docker compose -f docker-compose.monitoring.yml stop prometheus grafana

echo ""
echo "[OK] Contenedores de monitoreo detenidos."
