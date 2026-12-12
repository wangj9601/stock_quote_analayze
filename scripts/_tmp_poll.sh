#!/usr/bin/env bash
LOG=/opt/stock_quote/shared/logs/backfill_market_daily_review_20261211_231234.log
grep -E '^\[[0-9]+/[0-9]+\] ok|ERROR ??|done|??|summary|FAIL|???' "$LOG" | tail -n 20
echo ---
tail -n 5 "$LOG"
echo ---
pgrep -af 'scripts/backfill_market_daily_review' || echo NOT_RUNNING