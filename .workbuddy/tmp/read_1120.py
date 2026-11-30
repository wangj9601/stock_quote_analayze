# -*- coding: utf-8 -*-
"""读取 2026-11-20 两份 URT 报告明细并汇总。"""
import re
from openpyxl import load_workbook

files = {
    "user7": r"E:\wangxw\股票分析软件\编码\stock_quote_analayze\reports\csv\urt_7_20261120_092629.xlsx",
    "user6": r"E:\wangxw\股票分析软件\编码\stock_quote_analayze\reports\csv\urt_6_20261120_092718.xlsx",
}

for uid, path in files.items():
    wb = load_workbook(path, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    header = [str(c).strip() if c is not None else "" for c in rows[0]]
    data = rows[1:]
    def col(*names):
        for n in names:
            if n in header:
                return header.index(n)
        return None
    c_code = col("股票代码"); c_name = col("股票名称"); c_score = col("得分")
    c_buy = col("是否买点"); c_bull = col("多头", "多头成立"); c_risk = col("风险", "风险提示")
    c_rr = col("结构盈亏比", "盈亏比"); c_vol = col("量能倍数")
    scores, buys, bulls, rrs, vols = [], 0, 0, [], []
    risk_count = {}
    top = []
    for r in data:
        if r[0] is None:
            continue
        code = re.sub(r"[\u2060\u200b]", "", str(r[c_code])) if c_code is not None else ""
        name = str(r[c_name]) if c_name is not None else ""
        try: s = float(r[c_score]) if r[c_score] is not None else None
        except Exception: s = None
        if s is not None:
            scores.append(s)
            top.append((s, code, name))
        if c_buy is not None and str(r[c_buy]).strip() in ("是", "True", "true", "1"): buys += 1
        if c_bull is not None and str(r[c_bull]).strip() in ("是", "True", "true", "1"): bulls += 1
        if c_rr is not None and r[c_rr] is not None:
            try: rrs.append(float(r[c_rr]))
            except Exception: pass
        if c_vol is not None and r[c_vol] is not None:
            try: vols.append(float(r[c_vol]))
            except Exception: pass
        if c_risk is not None and r[c_risk]:
            for part in re.split(r"[;；]", str(r[c_risk])):
                part = part.strip()
                if part: risk_count[part] = risk_count.get(part, 0) + 1
    top.sort(reverse=True)
    print(f"=== {uid} ===")
    print(f"行数: {len(data)}  买点: {buys}  多头成立: {bulls}/{len(data)}")
    if scores: print(f"得分: min={min(scores)} max={max(scores)} mean={sum(scores)/len(scores):.1f}")
    if vols: print(f"量能倍数均值: {sum(vols)/len(vols):.2f}")
    print("Top5:", [(c, n, s) for s, c, n in top[:5]])
    print("风险主因 Top8:", sorted(risk_count.items(), key=lambda x: -x[1])[:8])
    print()
