# -*- coding: utf-8 -*-
"""补采 2026-12-18 的 historical_quotes 与 MA/MAVOL 指标。"""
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

log_path = os.path.join(ROOT, ".workbuddy", "tmp", "backfill_1218.log")
result_path = os.path.join(ROOT, ".workbuddy", "tmp", "backfill_1218_result.json")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=[logging.FileHandler(log_path, encoding="utf-8"), logging.StreamHandler(sys.stdout)],
)

OUT = {"quotes": {}, "indicators": {}}


def dump():
    with open(result_path, "w", encoding="utf-8") as f:
        json.dump({"run_at": datetime.now().isoformat(timespec="seconds"), **OUT}, f, ensure_ascii=False, indent=2)


def main():
    from backend_core.data_collectors.main import tushare_hist_collector

    d = "20261218"
    t0 = datetime.now()
    try:
        ok = tushare_hist_collector.collect_historical_quotes(d)
        OUT["quotes"][d] = {"success": bool(ok), "elapsed_s": round((datetime.now() - t0).total_seconds(), 1)}
    except Exception as e:
        OUT["quotes"][d] = {"success": False, "error": f"{type(e).__name__}: {e}"}
    logging.info("补采行情 %s -> %s", d, OUT["quotes"][d])
    dump()

    if OUT["quotes"][d].get("success"):
        from backend_core.database.db import SessionLocal
        from backend_core.data_collectors.batch_ma_mavol import calculate_and_save_ma_mavol_for_date

        t1 = datetime.now()
        session = SessionLocal()
        try:
            result = calculate_and_save_ma_mavol_for_date(session, "2026-12-18")
            session.commit()
            OUT["indicators"][d] = {"success": True, "result": str(result), "elapsed_s": round((datetime.now() - t1).total_seconds(), 1)}
        except Exception as e:
            OUT["indicators"][d] = {"success": False, "error": f"{type(e).__name__}: {e}"}
            session.rollback()
        finally:
            session.close()
        logging.info("MA+MAVOL %s -> %s", d, OUT["indicators"][d])
        dump()


if __name__ == "__main__":
    main()
    dump()
    print("===BACKFILL_JSON===")
    print(json.dumps({"run_at": datetime.now().isoformat(timespec="seconds"), **OUT}, ensure_ascii=False, indent=2))
