# -*- coding: utf-8 -*-
"""阿里云：加载 shared/.env 后重算近 1 个月日复盘，再重算覆盖区间的周/月复盘。

在服务器上执行::

    cd /opt/stock_quote/current
    /opt/stock_quote/run_prod.sh scripts/run_market_review_month_backfill_aliyun.py

可选追加参数会传给日复盘脚本，例如 --export-md。
"""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import date

from dotenv import load_dotenv

load_dotenv("/opt/stock_quote/shared/.env", override=True)
os.chdir("/opt/stock_quote/current")

end = date.today()
start = end.fromordinal(end.toordinal() - 31)

extra = sys.argv[1:]
daily_cmd = [
    sys.executable,
    "scripts/backfill_market_daily_review.py",
    "--start",
    start.isoformat(),
    "--end",
    end.isoformat(),
]
daily_cmd.extend(extra)
print("DAILY", " ".join(daily_cmd), flush=True)
rc_daily = subprocess.call(daily_cmd, env=os.environ.copy())

period_cmd = [
    sys.executable,
    "scripts/backfill_market_period_review.py",
    "--start",
    start.isoformat(),
    "--end",
    end.isoformat(),
    "--types",
    "week,month",
]
print("PERIOD", " ".join(period_cmd), flush=True)
rc_period = subprocess.call(period_cmd, env=os.environ.copy())

print(
    f"SUMMARY start={start} end={end} daily_rc={rc_daily} period_rc={rc_period}",
    flush=True,
)
raise SystemExit(0 if rc_daily == 0 and rc_period == 0 else 1)
