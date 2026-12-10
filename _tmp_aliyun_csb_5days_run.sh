#!/bin/bash
set -euo pipefail
cd /opt/stock_quote/current
export PYTHONPATH=/opt/stock_quote/current
python3 - <<'PY'
from pathlib import Path
env_path = Path("/opt/stock_quote/shared/.env")
out = []
for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
    s=line.strip()
    if not s or s.startswith("#") or "=" not in s:
        continue
    k,v=s.split("=",1)
    k=k.strip(); v=v.strip().strip('"').strip("'")
    v=v.replace("'", "'\"'\"'")
    out.append(f"export {k}='{v}'")
Path("/tmp/stock_quote_env_export.sh").write_text("\n".join(out)+"\n", encoding="utf-8")
print("exported", len(out), "keys")
PY
set +u
. /tmp/stock_quote_env_export.sh
set -u
/opt/stock_quote/.venv/bin/python - <<'PY'
from backend_core.strategies.csb.config import get_default_csb_config
w=get_default_csb_config().get("watch_setup") or {}
print("watch_setup", w)
assert w.get("enabled") is True
assert int(w.get("cap") or 0) == 20
PY
DATES="2026-12-03 2026-12-02 2026-12-01 2026-11-30 2026-11-27"
for d in $DATES; do
  echo "==== CSB precompute $d ===="
  /opt/stock_quote/.venv/bin/python scripts/rerun_csb_precompute.py --date "$d" --config-id 1 --purge-first
done
echo "==== verify ===="
python3 - <<'PY'
import os, subprocess
from pathlib import Path
env={}
for line in Path("/opt/stock_quote/shared/.env").read_text(encoding="utf-8", errors="ignore").splitlines():
    s=line.strip()
    if not s or s.startswith("#") or "=" not in s: continue
    k,v=s.split("=",1); env[k.strip()]=v.strip().strip('"').strip("'")
os.environ["PGPASSWORD"]=env["DB_PASSWORD"]
sql=r'''
\pset pager off
SELECT trade_date::text AS d,
       COUNT(*) FILTER (WHERE code='__CSB_SCANNED__') AS scan,
       COUNT(*) FILTER (WHERE code<>'__CSB_SCANNED__' AND COALESCE(entry_signal,false)) AS entry_hits,
       COUNT(*) FILTER (WHERE code<>'__CSB_SCANNED__' AND signal_type='CSB_SETUP') AS setup_rows,
       MAX(CASE WHEN code='__CSB_SCANNED__' THEN detail->>'setup_written' END) AS setup_written
FROM csb_signal_trace
WHERE trade_date IN (DATE '2026-12-03', DATE '2026-12-02', DATE '2026-12-01', DATE '2026-11-30', DATE '2026-11-27')
GROUP BY trade_date
ORDER BY trade_date;
'''
subprocess.run(["psql","-h",env["DB_HOST"],"-p",env["DB_PORT"],"-U",env["DB_USER"],"-d",env["DB_NAME"],"-v","ON_ERROR_STOP=1"], input=sql, text=True, check=True)
PY