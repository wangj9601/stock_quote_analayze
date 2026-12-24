# -*- coding: utf-8 -*-
"""困境反转（Turnaround）独立策略：定时/手动预计算落表任务。

用法：
    python -m backend_core.strategies.turnaround.scheduled_precompute --boards MAIN
    python -m backend_core.strategies.turnaround.scheduled_precompute --boards MAIN,SZ_SME,CYB --asof 2026-12-22
"""

from __future__ import annotations

import argparse
import json
import logging
import time
from typing import Any, Dict, Optional, Sequence

from .data_loader import TurnaroundDataLoader
from .screener import TurnaroundScreener
from .signal_storage import (
    create_precompute_run,
    ensure_turnaround_tables,
    finish_precompute_run,
    upsert_turnaround_traces,
    upsert_turnaround_vetoes,
)

logger = logging.getLogger(__name__)


def run_turnaround_precompute(
    *,
    asof_date: Optional[str] = None,
    boards: Sequence[str] = ("MAIN",),
    min_score: float = 40.0,
    max_results: int = 500,
    extra_config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """执行困境反转全量筛查并将结果写入 `turnaround_signal_trace`。"""
    from backend_core.database.db import SessionLocal

    t0 = time.time()
    db = SessionLocal()
    run_id: Optional[int] = None
    try:
        ensure_turnaround_tables(db)
        loader = TurnaroundDataLoader()
        ref_date = asof_date[:10] if asof_date else loader.latest_trade_date(db)
        if not ref_date:
            return {"ok": False, "error": "本地 historical_quotes 无可用交易日期"}

        board_list = [str(b).strip().upper() for b in boards if str(b).strip()]
        run_id = create_precompute_run(
            db,
            trade_date=ref_date,
            boards=",".join(board_list) or "MAIN",
            min_score=min_score,
        )

        cfg = dict(extra_config or {})
        cfg.update(
            {
                "cn_board_segments": board_list or ["MAIN"],
                "min_total_score": float(min_score),
                "max_results": int(max_results),
            }
        )
        screener = TurnaroundScreener(config=cfg, loader=loader)
        report = screener.screen_db(db, asof_date=ref_date)
        results = list(report.get("results") or [])
        funnel = dict(report.get("funnel_stats") or {})

        saved = upsert_turnaround_traces(
            db,
            trade_date=ref_date,
            results=results,
            replace_date=True,
        )
        vetoes = list(report.get("veto_items") or [])
        saved_vetoes = upsert_turnaround_vetoes(
            db,
            trade_date=ref_date,
            vetoes=vetoes,
            replace_date=True,
        )
        dur = time.time() - t0
        finish_precompute_run(
            db,
            run_id=run_id,
            status="success",
            funnel=funnel,
            saved_count=saved,
            duration_sec=dur,
        )
        logger.info("困境反转预计算完成: date=%s saved=%d vetoes=%d dur=%.1fs", ref_date, saved, saved_vetoes, dur)
        return {
            "ok": True,
            "run_id": run_id,
            "trade_date": ref_date,
            "boards": board_list,
            "saved": saved,
            "saved_vetoes": saved_vetoes,
            "duration_sec": round(dur, 2),
            "funnel_stats": funnel,
        }
    except Exception as e:
        dur = time.time() - t0
        logger.exception("困境反转预计算失败: %s", e)
        try:
            db.rollback()
            if run_id is not None:
                finish_precompute_run(
                    db,
                    run_id=run_id,
                    status="failed",
                    duration_sec=dur,
                    error=str(e),
                )
        except Exception:
            pass
        return {"ok": False, "run_id": run_id, "error": str(e)}
    finally:
        db.close()


def _cli_main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="困境反转策略预计算落表")
    parser.add_argument("--asof", type=str, default=None, help="基准交易日 YYYY-MM-DD")
    parser.add_argument("--boards", type=str, default="MAIN", help="板型列表，逗号分隔，如 MAIN,SZ_SME,CYB")
    parser.add_argument("--min-score", type=float, default=40.0, help="落表最低得分")
    parser.add_argument("--max-results", type=int, default=500, help="最多落表条数")
    args = parser.parse_args()

    res = run_turnaround_precompute(
        asof_date=args.asof,
        boards=[s.strip().upper() for s in args.boards.split(",") if s.strip()],
        min_score=args.min_score,
        max_results=args.max_results,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    _cli_main()
