# -*- coding: utf-8 -*-
"""URT 日报明细 + 市场宽度（11-23 这次）。"""
import json, os, re
from openpyxl import load_workbook

ROOT = r"E:/wangxw/股票分析软件/编码/stock_quote_analayze"
d = json.load(open(os.path.join(ROOT, ".workbuddy/tmp/push_urt_daily_result.json"), encoding="utf-8"))

print("########## 明细：Top 8 全字段 ##########")
for t in d["targets"]:
    uid = "user%s" % t["user_id"]
    path = t["report_file_path"].replace("\\", os.sep)
    if not os.path.isabs(path):
        path = os.path.join(ROOT, path)
    wb = load_workbook(path, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    header = [str(c).strip() if c is not None else "" for c in rows[0]]
    data = [r for r in rows[1:] if r[0] is not None]
    print("\n===", uid, os.path.basename(path), "===")
    print("列名:", header)

    def col(*names):
        for n in names:
            if n in header:
                return header.index(n)
        return None

    c_score = col("得分")
    c_code, c_name = col("股票代码"), col("股票名称")
    c_buy, c_bull = col("是否买点"), col("多头", "多头成立")
    c_rr, c_risk = col("结构盈亏比", "盈亏比"), col("风险", "风险提示")
    c_vol, c_turn = col("量能倍数"), col("换手率")

    idx = sorted(range(len(data)), key=lambda i: -(float(data[i][c_score]) if data[i][c_score] is not None else -1))
    print("%-8s %-10s %6s %4s %4s %6s %6s %s" % ("代码", "名称", "得分", "买点", "多头", "盈亏比", "量能", "风险"))
    for i in idx[:8]:
        r = data[i]
        code = re.sub(r"[\u2060\u200b]", "", str(r[c_code]))
        print("%-8s %-10s %6.1f %4s %4s %6s %6s %s" % (
            code, str(r[c_name]), float(r[c_score]),
            str(r[c_buy])[:2], str(r[c_bull])[:2],
            ("%.2f" % float(r[c_rr])) if r[c_rr] is not None else "-",
            ("%.2f" % float(r[c_vol])) if r[c_vol] is not None else "-",
            str(r[c_risk])[:70] if r[c_risk] else "",
        ))

print("\n########## 市场宽度 ##########")
from backend_core.database.db import SessionLocal
from sqlalchemy import text
s = SessionLocal()
for day in ("2026-11-19", "2026-11-20", "2026-11-23"):
    r = s.execute(text("""
        SELECT count(*) FILTER (WHERE close > pre_close) AS up,
               count(*) FILTER (WHERE close < pre_close) AS down,
               count(*) FILTER (WHERE close = pre_close) AS flat,
               round(avg((close-pre_close)/NULLIF(pre_close,0)*100)::numeric, 2) AS avg_pct,
               count(*) AS total
        FROM historical_quotes WHERE date = :d
    """), {"d": day}).fetchone()
    print(f" {day} 涨{r[0]} 跌{r[1]} 平{r[2]} 均{r[3]}% 共{r[4]}")
s.close()
