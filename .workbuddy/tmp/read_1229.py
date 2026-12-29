# -*- coding: utf-8 -*-
import json
import os
from pathlib import Path
from collections import Counter
import openpyxl
import psycopg2

ROOT = Path(r"E:/wangxw/股票分析软件/编码/stock_quote_analayze")
res = json.loads((ROOT / ".workbuddy/tmp/push_urt_daily_result.json").read_text(encoding="utf-8"))
clean = lambda s: str(s).replace("\u2060", "").strip()
for t in res["targets"]:
    p = ROOT / t["report_file_path"].replace("\\", "/")
    wb = openpyxl.load_workbook(p, read_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    hdr = [str(x).strip() for x in rows[0]]
    data = [dict(zip(hdr, r)) for r in rows[1:] if r and r[0]]
    print("=" * 80)
    print(f"config={t['config_id']} user={t['user_id']}/{t['username']} file={p.name} rows={len(data)}")
    for d in sorted(data, key=lambda x: x.get("得分") or 0, reverse=True):
        print(" | ".join(str(d.get(k, "")) for k in ("股票代码", "股票名称", "得分", "多头", "收盘", "支撑", "阻力", "结构盈亏比", "风险")))
    turnovers = [d.get("换手%") for d in data if isinstance(d.get("换手%"), (int, float))]
    if turnovers:
        print(f"换手均值={sum(turnovers)/len(turnovers):.2f}%")
    wb.close()

env = {}
for line in (ROOT / ".env").read_text(encoding="utf-8", errors="ignore").splitlines():
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
conn = psycopg2.connect(host=env.get("DB_HOST", "localhost"), port=env.get("DB_PORT", "5446"), user=env.get("DB_USER", "postgres"), password=env.get("DB_PASSWORD", ""), dbname=env.get("DB_NAME", "stock_analysis"))
cur = conn.cursor()
for d in ("2026-12-24", "2026-12-25", "2026-12-28"):
    cur.execute("""select coalesce(sum(case when close>pre_close then 1 else 0 end),0),
                          coalesce(sum(case when close<pre_close then 1 else 0 end),0),
                          count(*), coalesce(round(avg((close/pre_close-1)*100)::numeric,2),0)
                   from historical_quotes where date=%s and close is not null and pre_close>0""", (d,))
    print("BREADTH", d, cur.fetchone())
conn.close()
