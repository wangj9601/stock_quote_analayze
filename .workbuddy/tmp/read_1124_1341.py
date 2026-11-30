# -*- coding: utf-8 -*-
"""读取 2026-11-24 两份 URT 报告，输出汇总统计 + 市场宽度。"""
import re
import openpyxl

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
    return data

def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None

for tag, path in [
    ("user7", r"E:\wangxw\股票分析软件\编码\stock_quote_analayze\reports\csv\urt_7_20261124_134052.xlsx"),
    ("user6", r"E:\wangxw\股票分析软件\编码\stock_quote_analayze\reports\csv\urt_6_20261124_134155.xlsx"),
]:
    data = read_report(path)
    scores = [num(d.get("得分")) for d in data if num(d.get("得分")) is not None]
    longs = [d.get("股票名称") for d in data if str(d.get("多头", "")).strip() in ("是", "True", "true")]
    buys = [d.get("股票名称") for d in data if str(d.get("是否买点", "")).strip() in ("是", "True", "true")]
    print(f"=== {tag}: {len(data)} 行, 买点 {len(buys)}, 得分 {min(scores)}-{max(scores)} 均值 {sum(scores)/len(scores):.1f}, 多头 {len(longs)}/{len(data)}")
    if buys:
        print("  买点:", buys)
    risk_keys = [k for k in data[0].keys() if "风险" in k or "否决" in k]
    rk = risk_keys[0] if risk_keys else None
    if rk:
        from collections import Counter
        cnt = Counter()
        for d in data:
            v = str(d.get(rk) or "").strip()
            for part in re.split(r"[;；]", v):
                if part:
                    cnt[part] += 1
        print("  风险主因:", cnt.most_common(6))
    keymap = {}
    for k in data[0].keys():
        kk = str(k)
        if kk in ("股票代码", "股票名称", "得分", rk):
            keymap[kk] = kk
        elif "量能" in kk:
            keymap[kk] = kk
        elif "盈亏比" in kk:
            keymap[kk] = kk
        elif "收盘" in kk or "现价" in kk:
            keymap["收盘"] = kk
    top = sorted(data, key=lambda d: -(num(d.get("得分")) or 0))[:5]
    for d in top:
        vals = []
        for label, col in keymap.items():
            v = d.get(col)
            if v is None:
                continue
            if label == "股票代码":
                continue
            vals.append(f"{label}={v}")
        print("   ", " | ".join(vals))

# 市场宽度（11-21~11-24）
import psycopg2
conn = psycopg2.connect(host="localhost", port=5446, user="postgres", password="qidianspacetime", dbname="stock_analysis")
cur = conn.cursor()
cur.execute("""
SELECT date,
       count(*) FILTER (WHERE close > pre_close) up,
       count(*) FILTER (WHERE close < pre_close) down,
       round(avg((close - pre_close) / NULLIF(pre_close, 0) * 100)::numeric, 2) avg_pct
FROM historical_quotes
WHERE date IN ('2026-11-20','2026-11-23','2026-11-24')
GROUP BY date ORDER BY date
""")
print("=== 市场宽度")
for r in cur.fetchall():
    print("  ", r)
conn.close()
