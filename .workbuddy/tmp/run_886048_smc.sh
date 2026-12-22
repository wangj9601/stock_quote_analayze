#!/usr/bin/env bash
set -euo pipefail
LOG=/opt/stock_quote/shared/logs/manual-smc-886048-20261222.log
mkdir -p /opt/stock_quote/shared/logs
{
  echo "[886048] start $(date '+%F %T')"
  echo "[886048] daily SMC"
  /opt/stock_quote/run_prod.sh scripts/backfill_smc_events.py \
    --start-date 2023-05-30 --end-date 2026-12-22 \
    --market-type CN_CON --period daily --codes 886048 --workers 1
  echo "[886048] weekly SMC"
  /opt/stock_quote/run_prod.sh scripts/backfill_smc_events.py \
    --start-date 2023-05-30 --end-date 2026-12-22 \
    --market-type CN_CON --period weekly --codes 886048 --workers 1
  echo "[886048] monthly SMC"
  /opt/stock_quote/run_prod.sh scripts/backfill_smc_events.py \
    --start-date 2023-05-30 --end-date 2026-12-22 \
    --market-type CN_CON --period monthly --codes 886048 --workers 1
  echo "[886048] done $(date '+%F %T')"
} >"$LOG" 2>&1
