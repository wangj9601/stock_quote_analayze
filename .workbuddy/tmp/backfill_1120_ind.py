# -*- coding: utf-8 -*-
"""补跑 2026-11-20 的 MA/MAVOL 指标（行情已由 backfill_1120.py 入库）。"""
import os
import sys
import json
import logging
from datetime import datetime

ROOT = r"E:\wangxw\股票分析软件\编码\stock_quote_analayze"
os.chdir(ROOT)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s", stream=sys.stdout)

DATE = "2026-11-20"

if __name__ == "__main__":
    from backend_core.database.db import SessionLocal
    from backend_core.data_collectors.batch_ma_mavol import calculate_and_save_ma_mavol_for_date

    session = SessionLocal()
    t1 = datetime.now()
    try:
        result = calculate_and_save_ma_mavol_for_date(session, DATE)
        session.commit()
        out = {"success": True, "result": str(result), "elapsed_s": round((datetime.now() - t1).total_seconds(), 1)}
    except Exception as e:  # noqa: BLE001
        session.rollback()
        out = {"success": False, "error": f"{type(e).__name__}: {e}"}
    finally:
        session.close()
    print("===IND_JSON===")
    print(json.dumps({"date": DATE, **out}, ensure_ascii=False, indent=2))
