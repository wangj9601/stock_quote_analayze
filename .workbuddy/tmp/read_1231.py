# -*- coding: utf-8 -*-
import json
from pathlib import Path
from collections import Counter
import openpyxl
import psycopg2

ROOT = Path(r"E:/wangxw/股票分析软件/编码/stock_quote_analayze")
res = json.loads((ROOT / ".workbuddy/tmp/push_urt_daily_result.json").read_text(encoding="utf-8"))
for t in res["targets"]:
    p = ROOT / t["report_file_path"].replace("\\", "/")
    wb = openpyxl.load_workbook(p, read_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    hdr = [str(x).strip() for x in rows[0]]
    data = [dict(zip(hdr, r)) for r in rows[1:] if r and r[0]]
    print("=" * 90)
    print(f"config={t['config_id']} user={t['user_id']}/{t['username']} file={p.name} rows={len(data)}")
    print("COLUMNS:", hdr)
    scores = [d.get("得分") for d in data if isinstance(d.get("得分"), (int, float))]
    bulls = sum(1 for d in data if str(d.get("多头", "")).strip() in ("是", "True", "1", "1.0"))
    vols = [d.get("量能倍数") for d in data if isinstance(d.get("量能倍数"), (int, float))]
    if not vols:
        vols = [d.get("量比") for d in data if isinstance(d.get("量比"), (int, float))]
    turnovers = [d.get("换手%") for d in data if isinstance(d.get("换手%"), (int, float))]
    if scores:
        print(f"得分 min={min(scores):.1f} max={max(scores):.1f} avg={sum(scores)/len(scores):.1f} | 多头={bulls}/{len(data)} | 量能均值={sum(vols)/len(vols):.2f} | 换手均值={sum(turnovers)/len(turnovers):.2f}%")
    buys = [d for d in data if str(d.get("是否买点", "")).strip() in ("是", "True", "1", "1.0")]
    print("BUYS:", len(buys))
    print("全部行:")
    for d in sorted(data, key=lambda x: x.get("得分") or 0, reverse=True):
        print(" | ".join(str(d.get(k, "")) for k in ("股票代码", "股票名称", "得分", "多头", "收盘", "支撑", "阻力", "结构盈亏比", "风险", "量能倍数", "换手%")))
    risks = Counter()
    for d in data:
        r = str(d.get("风险") or "").strip()
        if r:
            for item in r.replace("；", ";").split(";"):
                if item.strip():
                    risks[item.strip()] += 1
    print("RISK:", risks.most_common())
    wb.close()

env = {}
for line in (ROOT / ".env").read_text(encoding="utf-8", errors="ignore").splitlines():
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
conn = psycopg2.connect(host=env.get("DB_HOST", "localhost"), port=env.get("DB_PORT", "5446"), user=env.get("DB_USER", "postgres"), password=env.get("DB_PASSWORD", ""), dbname=env.get("DB_NAME", "stock_analysis"))
cur = conn.cursor()
for d in ("2026-12-25", "2026-12-28", "2026-12-29", "2026-12-30"):
    cur.execute("""select coalesce(sum(case when close>pre_close then 1 else 0 end),0),
                          coalesce(sum(case when close<pre_close then 1 else 0 end),0),
                          count(*), coalesce(round(avg((close/pre_close-1)*100)::numeric,2),0)
                   from historical_quotes where date=%s and close is not null and pre_close>0""", (d,))
    print("BREADTH", d, cur.fetchone())
cur.execute("select coalesce(max(id),0), count(*) from push_records")
print("PUSH_RECORDS", cur.fetchone())
conn.close()
