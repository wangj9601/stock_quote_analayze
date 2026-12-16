# -*- coding: utf-8 -*-
"""阿里云：从 2023-01-01 回补 SMC 日/周/月结构事件（CN / 指数 / 板块）。

用法（服务器上）:
  /opt/stock_quote/.venv/bin/python /opt/stock_quote/current/scripts/run_smc_history_backfill_2023_aliyun.py

可选环境变量:
  SMC_BF_END_DATE=2026-12-15   # 默认今天
  SMC_BF_PERIODS=daily,weekly,monthly
  SMC_BF_MARKETS=CN,CN_IDX,CN_IND,CN_CON
  SMC_BF_WORKERS=4
"""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import date

from dotenv import load_dotenv

load_dotenv("/opt/stock_quote/shared/.env", override=True)
os.chdir("/opt/stock_quote/current")

END = (os.environ.get("SMC_BF_END_DATE") or date.today().isoformat()).strip()
START = (os.environ.get("SMC_BF_START_DATE") or "2023-01-01").strip()
PERIODS = [
    p.strip()
    for p in (os.environ.get("SMC_BF_PERIODS") or "daily,weekly,monthly").split(",")
    if p.strip()
]
MARKETS = [
    m.strip().upper()
    for m in (os.environ.get("SMC_BF_MARKETS") or "CN,CN_IDX,CN_IND,CN_CON").split(",")
    if m.strip()
]
WORKERS = (os.environ.get("SMC_BF_WORKERS") or "").strip()

py = sys.executable
base = [
    py,
    "scripts/backfill_smc_events.py",
    "--start-date",
    START,
    "--end-date",
    END,
]
if WORKERS:
    base.extend(["--workers", WORKERS])

rc = 0
for period in PERIODS:
    cmd = list(base) + ["--period", period]
    for m in MARKETS:
        cmd.extend(["--market-type", m])
    print(f"[SMC-BF] === period={period} markets={MARKETS} range={START}~{END} ===", flush=True)
    print("[SMC-BF] cmd:", " ".join(cmd), flush=True)
    this_rc = subprocess.call(cmd, env=os.environ.copy())
    print(f"[SMC-BF] period={period} exit={this_rc}", flush=True)
    if this_rc != 0:
        rc = this_rc
        # 继续后续周期，尽量把能补的补上
        continue

raise SystemExit(rc)
