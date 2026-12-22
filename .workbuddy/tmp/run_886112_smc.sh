#!/usr/bin/env bash
set -euo pipefail
LOG=/opt/stock_quote/shared/logs/manual-smc-886112-20261222.log
mkdir -p /opt/stock_quote/shared/logs
{
  echo "[886112] start $(date '+%F %T')"
  echo "[886112] daily SMC"
  /opt/stock_quote/run_prod.sh scripts/backfill_smc_events.py \
    --start-date 2023-12-22 --end-date 2026-12-22 \
    --market-type CN_CON --period daily --codes 886112 --workers 1
  echo "[886112] weekly SMC"
  /opt/stock_quote/run_prod.sh scripts/backfill_smc_events.py \
    --start-date 2023-12-22 --end-date 2026-12-22 \
    --market-type CN_CON --period weekly --codes 886112 --workers 1
  echo "[886112] monthly SMC"
  /opt/stock_quote/run_prod.sh scripts/backfill_smc_events.py \
    --start-date 2023-12-22 --end-date 2026-12-22 \
    --market-type CN_CON --period monthly --codes 886112 --workers 1
  echo "[886112] done $(date '+%F %T')"
} >"$LOG" 2>&1
