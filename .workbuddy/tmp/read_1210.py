# -*- coding: utf-8 -*-
"""汇总 2026-12-09 URT 报告：从 result json 动态取报告路径，输出明细统计 + 市场宽度。"""
import re
import json
from collections import Counter
import openpyxl

RESULT = r"E:\wangxw\股票分析软件\编码\stock_quote_analayze\.workbuddy\tmp\push_urt_daily_result.json"


def read_report(path):
    wb = openpyxl.load_workbook(path, read_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    header = [str(h).strip() if h is not None else "" for h in rows[0]]
    data = []
    for r in rows[1:]:
        if r[0] is None:
            continue
        d = {header[i]: r[i] for i in range(len(header))}
        code = str(d.get("股票代码", "")).strip().replace("\u2060", "")
        d["股票代码"] = re.sub(r"^\u2060", "", code)
        data.append(d)
    return data, header


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


res = json.load(open(RESULT, encoding="utf-8"))
print("run_at:", res.get("run_at"))
dates = set()
for t in res["targets"]:
    p = t.get("report_file_path")
    print(f"--- config {t.get('config_id')} user {t.get('user_id')} ({t.get('username')}) success={t.get('success')} record={t.get('record_id')} status={t.get('record_status')}")
    print("    channels:", t.get("channels"))
    if t.get("error_message"):
        print("    error:", t.get("error_message"))
    if not p:
        continue
    data, header = read_report(p)
    print("    report:", p)
    print("    columns:", header)
    scores = [num(d.get("得分")) for d in data if num(d.get("得分")) is not None]
    longs = [d.get("股票名称") for d in data if str(d.get("多头", "")).strip() in ("是", "True", "true")]
    buys = [d for d in data if str(d.get("是否买点", "")).strip() in ("是", "True", "true")]
    if data:
        d0 = data[0].get("信号日")
        if d0:
            dates.add(str(d0))
        print(f"    rows={len(data)} buy={len(buys)} score={min(scores):.1f}-{max(scores):.1f} avg={sum(scores)/len(scores):.1f} long={len(longs)}/{len(data)}")
        for b in buys:
            print("    BUY:", b)
    risk_keys = [k for k in header if "风险" in k or "否决" in k]
    rk = risk_keys[0] if risk_keys else None
    if rk:
        cnt = Counter()
        for d in data:
            v = str(d.get(rk) or "").strip()
            for part in re.split(r"[;；]", v):
                if part.strip():
                    cnt[part.strip()] += 1
        print("    风险主因:", cnt.most_common(8))
    for k in header:
        if "量能" in str(k) or "盈亏比" in str(k) or "换手" in str(k):
            vals = [num(d.get(k)) for d in data if num(d.get(k)) is not None]
            if vals:
                print(f"    {k}: 均值 {sum(vals)/len(vals):.2f} 范围 {min(vals):.2f}-{max(vals):.2f}")
    top = sorted(data, key=lambda d: -(num(d.get("得分")) or 0))[:8]
    show_cols = [c for c in header if c in ("股票代码", "股票名称", "得分", "多头", "是否买点", rk) or "量能" in c or "盈亏比" in c or "收盘" in c or "阻力" in c or "支撑" in c]
    print("    TOP8:")
    for d in top:
        print("      " + " | ".join(f"{c}={d.get(c)}" for c in show_cols))
print("信号日:", dates)

import psycopg2
from pathlib import Path
env = {}
root = Path(r"E:/wangxw/股票分析软件/编码/stock_quote_analayze")
for line in (root / ".env").read_text(encoding="utf-8", errors="ignore").splitlines():
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
conn = psycopg2.connect(host=env.get("DB_HOST", "localhost"), port=env.get("DB_PORT", "5446"),
                        user=env.get("DB_USER", "postgres"), password=env.get("DB_PASSWORD", ""),
                        dbname=env.get("DB_NAME", "stock_analysis"))
cur = conn.cursor()
cur.execute("""
SELECT date,
       count(*) FILTER (WHERE close > pre_close) up,
       count(*) FILTER (WHERE close < pre_close) down,
       round(avg((close - pre_close) / NULLIF(pre_close, 0) * 100)::numeric, 2) avg_pct
FROM historical_quotes
WHERE date >= '2026-12-01'
GROUP BY date ORDER BY date
""")
print("=== 市场宽度（12-01 起）")
for r in cur.fetchall():
    print("  ", r)
conn.close()
