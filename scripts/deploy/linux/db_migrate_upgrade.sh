#!/usr/bin/env bash
set -euo pipefail

# 阿里云一键执行 Alembic 升级（仅依赖 .venv）
# 用法：
#   bash scripts/deploy/linux/db_migrate_upgrade.sh
#   bash scripts/deploy/linux/db_migrate_upgrade.sh /opt/stock_quote
#
# 约定目录（默认）：
#   DEPLOY_ROOT=/opt/stock_quote
#   APP_DIR=$DEPLOY_ROOT/current
#   VENV_PY=$DEPLOY_ROOT/.venv/bin/python
#   ENV_FILE=$DEPLOY_ROOT/shared/.env (可选)

DEPLOY_ROOT="${1:-/opt/stock_quote}"
APP_DIR="${DEPLOY_ROOT}/current"
VENV_PY="${DEPLOY_ROOT}/.venv/bin/python"
ENV_FILE="${DEPLOY_ROOT}/shared/.env"

if [[ ! -d "${APP_DIR}" ]]; then
  echo "[db_migrate_upgrade] ERROR: app dir not found: ${APP_DIR}" >&2
  exit 1
fi

if [[ ! -x "${VENV_PY}" ]]; then
  echo "[db_migrate_upgrade] ERROR: venv python not found: ${VENV_PY}" >&2
  exit 1
fi

cd "${APP_DIR}"
echo "[db_migrate_upgrade] APP_DIR=${APP_DIR}"
echo "[db_migrate_upgrade] PYTHON=${VENV_PY}"

if [[ -f "${ENV_FILE}" ]]; then
  echo "[db_migrate_upgrade] using env file: ${ENV_FILE}"
  exec "${VENV_PY}" -m dotenv -f "${ENV_FILE}" run -- \
    "${VENV_PY}" scripts/db_migrate.py upgrade --yes
else
  echo "[db_migrate_upgrade] env file not found, run directly."
  exec "${VENV_PY}" scripts/db_migrate.py upgrade --yes
fi

