#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os, subprocess, sys
from pathlib import Path

env = {}
for line in Path("/opt/stock_quote/shared/.env").read_text(encoding="utf-8", errors="ignore").splitlines():
    s = line.strip()
    if not s or s.startswith("#") or "=" not in s:
        continue
    k, v = s.split("=", 1)
    env[k.strip()] = v.strip().strip('"').strip("'")
os.environ["PGPASSWORD"] = env["DB_PASSWORD"]

sql = r"""
\pset pager off
SELECT MAX(date)::text AS latest_hq FROM historical_quotes;
WITH days AS (
  SELECT DISTINCT date::date AS d
  FROM historical_quotes
  WHERE date::date <= (SELECT MAX(date)::date FROM historical_quotes)
  ORDER BY 1 DESC
  LIMIT 12
)
SELECT d::text AS trade_date,
       COALESCE((
         SELECT (detail->>'setup_written')::int
         FROM csb_signal_trace t
         WHERE t.code='__CSB_SCANNED__' AND t.trade_date=days.d
         LIMIT 1
       ), -1) AS setup_written,
       COALESCE((
         SELECT COUNT(*) FROM csb_signal_trace t
         WHERE t.trade_date=days.d AND t.code<>'__CSB_SCANNED__' AND t.signal_type='CSB_SETUP'
       ), 0) AS setup_rows,
       COALESCE((
         SELECT COUNT(*) FROM csb_signal_trace t
         WHERE t.trade_date=days.d AND t.code<>'__CSB_SCANNED__' AND COALESCE(t.entry_signal,false)
       ), 0) AS entry_rows
FROM days
ORDER BY d DESC;
"""
r = subprocess.run(
    ["psql", "-h", env["DB_HOST"], "-p", env["DB_PORT"], "-U", env["DB_USER"], "-d", env["DB_NAME"], "-v", "ON_ERROR_STOP=1"],
    input=sql,
    text=True,
)
sys.exit(r.returncode)