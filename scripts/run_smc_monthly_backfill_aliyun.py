# -*- coding: utf-8 -*-
"""阿里云：加载 shared/.env 后回填一年 SMC 月线。"""

from __future__ import annotations

import os
import subprocess
import sys

from dotenv import load_dotenv

load_dotenv("/opt/stock_quote/shared/.env", override=True)
os.chdir("/opt/stock_quote/current")

cmd = [
    sys.executable,
    "scripts/backfill_smc_events.py",
    "--period",
    "monthly",
    "--start-date",
    "2025-12-08",
    "--end-date",
    "2026-12-08",
    "--market-type",
    "CN",
    "--market-type",
    "CN_IDX",
    "--market-type",
    "CN_IND",
    "--market-type",
    "CN_CON",
]
raise SystemExit(subprocess.call(cmd, env=os.environ.copy()))
