#!/usr/bin/env bash
set -euo pipefail

# 阿里云一键执行 SMC 结构事件回填（仅依赖 .venv）
# 默认回填最近 20 个交易日（CN, daily）：
#   bash scripts/deploy/linux/backfill_smc_events.sh
#
# 自定义参数示例：
#   bash scripts/deploy/linux/backfill_smc_events.sh --days 30
#   bash scripts/deploy/linux/backfill_smc_events.sh --start-date 2026-11-01 --end-date 2026-11-27
#   bash scripts/deploy/linux/backfill_smc_events.sh --days 20 --codes 000001,600519
#
# 约定目录（默认）：
#   DEPLOY_ROOT=/opt/stock_quote
#   APP_DIR=$DEPLOY_ROOT/current
#   VENV_PY=$DEPLOY_ROOT/.venv/bin/python
#   ENV_FILE=$DEPLOY_ROOT/shared/.env (可选)
#
# 额外：可通过环境变量 DEPLOY_ROOT 覆盖根目录

DEPLOY_ROOT="${DEPLOY_ROOT:-/opt/stock_quote}"
APP_DIR="${DEPLOY_ROOT}/current"
VENV_PY="${DEPLOY_ROOT}/.venv/bin/python"
ENV_FILE="${DEPLOY_ROOT}/shared/.env"

if [[ ! -d "${APP_DIR}" ]]; then
  echo "[backfill_smc_events] ERROR: app dir not found: ${APP_DIR}" >&2
  exit 1
fi

if [[ ! -x "${VENV_PY}" ]]; then
  echo "[backfill_smc_events] ERROR: venv python not found: ${VENV_PY}" >&2
  exit 1
fi

cd "${APP_DIR}"
echo "[backfill_smc_events] APP_DIR=${APP_DIR}"
echo "[backfill_smc_events] PYTHON=${VENV_PY}"

ARGS=("$@")
if [[ ${#ARGS[@]} -eq 0 ]]; then
  ARGS=(--days 20)
fi

echo "[backfill_smc_events] run: scripts/backfill_smc_events.py ${ARGS[*]}"

if [[ -f "${ENV_FILE}" ]]; then
  echo "[backfill_smc_events] using env file: ${ENV_FILE}"
  exec "${VENV_PY}" -m dotenv -f "${ENV_FILE}" run -- \
    "${VENV_PY}" scripts/backfill_smc_events.py "${ARGS[@]}"
else
  echo "[backfill_smc_events] env file not found, run directly."
  exec "${VENV_PY}" scripts/backfill_smc_events.py "${ARGS[@]}"
fi

