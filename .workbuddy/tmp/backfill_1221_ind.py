# -*- coding: utf-8 -*-
"""补算 2026-12-21 的 MA/MAVOL 指标（行情已由 12:59 补采入库）。"""
import os
import sys
import json
import logging
from datetime import datetime

ROOT = r"E:\wangxw\股票分析软件\编码\stock_quote_analayze"
os.chdir(ROOT)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
os.environ["NO_PROXY"] = "*"
os.environ["no_proxy"] = "*"

log_path = os.path.join(ROOT, ".workbuddy", "tmp", "backfill_1221_ind.log")
result_path = os.path.join(ROOT, ".workbuddy", "tmp", "backfill_1221_ind_result.json")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=[logging.FileHandler(log_path, encoding="utf-8"), logging.StreamHandler(sys.stdout)],
)


def main():
    from backend_core.database.db import SessionLocal
    from backend_core.data_collectors.batch_ma_mavol import calculate_and_save_ma_mavol_for_date

    t1 = datetime.now()
    out = {}
    session = SessionLocal()
    try:
        result = calculate_and_save_ma_mavol_for_date(session, "2026-12-21")
        session.commit()
        out = {"success": True, "result": str(result), "elapsed_s": round((datetime.now() - t1).total_seconds(), 1)}
    except Exception as e:
        out = {"success": False, "error": f"{type(e).__name__}: {e}"}
        session.rollback()
    finally:
        session.close()
    logging.info("MA+MAVOL 2026-12-21 -> %s", out)
    with open(result_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print("===IND_JSON===")
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
