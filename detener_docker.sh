#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "====================================================================="
echo "  SUMAQ SPA - DETENIENDO CONTENEDORES DOCKER"
echo "====================================================================="

docker compose down

echo ""
echo "[OK] Todos los contenedores fueron detenidos correctamente."
