#!/bin/bash
set -euo pipefail
cd /opt/stock_quote/current
exec /opt/stock_quote/.venv/bin/python /tmp/backfill_structure_ideas.py \
  --start 2025-12-07 \
  --end 2026-12-07 \
  --env-file /opt/stock_quote/shared/.env \
  --app-root /opt/stock_quote/current \
  --progress /tmp/structure_idea_backfill.done
