# -*- coding: utf-8 -*-
"""阿里云：加载 shared/.env 后按区间重算每日复盘。

在服务器上执行（勿在开发机直接跑，除非 DATABASE_URL 已指向生产）::

    cd /opt/stock_quote/current
    /opt/stock_quote/run_prod.sh scripts/run_market_daily_review_backfill_aliyun.py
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
# 约两个月：同日往前推 62 天，覆盖日历两个月
start = end.fromordinal(end.toordinal() - 62)

cmd = [
    sys.executable,
    "scripts/backfill_market_daily_review.py",
    "--start",
    start.isoformat(),
    "--end",
    end.isoformat(),
]
# 允许外部追加参数，如 --export-md / --collect-zt
cmd.extend(sys.argv[1:])
raise SystemExit(subprocess.call(cmd, env=os.environ.copy()))
