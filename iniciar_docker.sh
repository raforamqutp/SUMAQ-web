#!/usr/bin/env bash
set -e

echo "====================================================================="
echo "  SUMAQ SPA - INICIANDO ENTORNO DOCKER COMPLETO (LINUX)"
echo "====================================================================="

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Verificar si docker esta instalado
if ! command -v docker &> /dev/null; then
    echo "[ERROR] Docker no está instalado en este sistema."
    echo "Para instalarlo en Linux Mint / Ubuntu, ejecuta:"
    echo "  sudo apt update && sudo apt install -y docker.io docker-compose-v2"
    echo "  sudo usermod -aG docker \$USER"
    echo "Luego reinicia sesión o ejecuta: newgrp docker"
    exit 1
fi

# Verificar si el servicio docker está corriendo
if ! docker info &> /dev/null; then
    echo "[ERROR] El servicio Docker no está corriendo o no tienes permisos."
    echo "Prueba iniciando el servicio con:"
    echo "  sudo systemctl start docker"
    echo "Y si es problema de permisos de usuario:"
    echo "  sudo usermod -aG docker \$USER && newgrp docker"
    exit 1
fi

echo "1. Levantando y construyendo contenedores con la última versión..."
docker compose up -d --build

echo ""
echo "2. Configurando replicación entre Master y Slave..."
python3 admin_tools/setup_replicacion_docker.py || true

echo ""
echo "====================================================================="
echo "  TODO LISTO Y OPERATIVO:"
echo "   - Frontend Web : http://localhost (o http://localhost:5173)"
echo "   - Backend API  : http://localhost/api/health/ (o http://localhost:8000)"
echo "   - Master DB    : 127.0.0.1:3308 (Usuario: root / Clave: 123456)"
echo "   - Slave DB     : 127.0.0.1:3309 (Usuario: root / Clave: 123456)"
echo "   - Workbench    : Conexiones 'SUMAQ SPA - Docker Master' y 'Slave' ya configuradas"
echo "====================================================================="
