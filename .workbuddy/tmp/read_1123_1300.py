# -*- coding: utf-8 -*-
"""读取本次（2026-11-23 13:00）推送生成的两份 URT 报告明细并汇总。"""
import json
import os
import re

from openpyxl import load_workbook

ROOT = r"E:/wangxw/股票分析软件/编码/stock_quote_analayze"
d = json.load(open(os.path.join(ROOT, ".workbuddy/tmp/push_urt_daily_result.json"), encoding="utf-8"))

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

    def col(*names):
        for n in names:
            if n in header:
                return header.index(n)
        return None

    c_code, c_name, c_score = col("股票代码"), col("股票名称"), col("得分")
    c_buy, c_bull = col("是否买点"), col("多头", "多头成立")
    c_risk, c_rr, c_vol = col("风险", "风险提示"), col("结构盈亏比", "盈亏比"), col("量能倍数")
    c_date = col("信号日")

    scores, buys, bulls, rrs, vols, risk, top = [], 0, 0, [], [], {}, []
    for r in data:
        code = re.sub(r"[\u2060\u200b]", "", str(r[c_code])) if c_code is not None else ""
        name = str(r[c_name]) if c_name is not None else ""
        try:
            s = float(r[c_score])
        except Exception:
            s = None
        if s is not None:
            scores.append(s)
            top.append((s, code, name))
        if c_buy is not None and str(r[c_buy]).strip() in ("是", "True", "true", "1"):
            buys += 1
        if c_bull is not None and str(r[c_bull]).strip() in ("是", "True", "true", "1"):
            bulls += 1
        for arr, idx in ((rrs, c_rr), (vols, c_vol)):
            if idx is not None and r[idx] is not None:
                try:
                    arr.append(float(r[idx]))
                except Exception:
                    pass
        if c_risk is not None and r[c_risk]:
            for p in re.split(r"[;；]", str(r[c_risk])):
                p = p.strip()
                if p:
                    risk[p] = risk.get(p, 0) + 1
    top.sort(reverse=True)
    print("===", uid, "===", os.path.basename(path))
    print(" 信号日:", data[0][c_date] if c_date is not None else "?")
    print(" 行数: %d  买点: %d  多头: %d/%d" % (len(data), buys, bulls, len(data)))
    if scores:
        print(" 得分: min=%.1f max=%.1f mean=%.1f" % (min(scores), max(scores), sum(scores) / len(scores)))
    if vols:
        print(" 量能倍数均值: %.2f" % (sum(vols) / len(vols)))
    print(" Top5:", [(c, n, round(s, 1)) for s, c, n in top[:5]])
    print(" 风险Top8:", sorted(risk.items(), key=lambda x: -x[1])[:8])
    print()
