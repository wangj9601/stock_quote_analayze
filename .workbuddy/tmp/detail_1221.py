# -*- coding: utf-8 -*-
import json
import os
import openpyxl

ROOT = r"E:\wangxw\股票分析软件\编码\stock_quote_analayze"
res = json.load(open(os.path.join(ROOT, ".workbuddy", "tmp", "push_urt_daily_result.json"), encoding="utf-8"))
for t in res["targets"]:
    p = os.path.join(ROOT, t["report_file_path"].replace("\\", "/"))
    wb = openpyxl.load_workbook(p, read_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    h = [str(x).strip() if x else "" for x in rows[0]]
    print("=== user", t["user_id"], os.path.basename(p))
    for r in rows[1:]:
        if not r[0]:
            continue
        d = dict(zip(h, r))
        if t["user_id"] == 6 and d.get("股票名称") in ("昭衍新药", "中远海特", "翔鹭钨业"):
            print("  ", {k: v for k, v in d.items()})
        if str(d.get("买点建议") or "").strip():
            print("  建议:", d.get("股票名称"), d.get("买点建议"))
    wb.close()
