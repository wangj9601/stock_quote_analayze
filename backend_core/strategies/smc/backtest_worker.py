# -*- coding: utf-8 -*-
"""SMC 独立策略异步回测 Worker（后台线程执行、取消控制与命中率伴生对照）。"""

from __future__ import annotations

import logging
import threading
from datetime import datetime
from typing import Any, Dict, Optional

from .backtest_runner import SMCBacktestRunner
from .backtest_storage import SMCBacktestStorage

logger = logging.getLogger(__name__)

_CANCEL_LOCK = threading.Lock()
_CANCEL_SET = set()


def request_cancel_task(task_id: str) -> None:
    with _CANCEL_LOCK:
        _CANCEL_SET.add(str(task_id))


def _is_cancelled(task_id: str) -> bool:
    with _CANCEL_LOCK:
        return str(task_id) in _CANCEL_SET


def _clear_cancel(task_id: str) -> None:
    with _CANCEL_LOCK:
        _CANCEL_SET.discard(str(task_id))


def run_backtest_task_sync(task_id: str, config: Dict[str, Any], *, db=None) -> Dict[str, Any]:
    """同步执行单条回测任务并落库（供后台线程和单元测试复用）。"""
    from backend_api.database import SessionLocal

    storage = SMCBacktestStorage()
    runner = SMCBacktestRunner()
    own = db is None
    sess = db if db is not None else SessionLocal()
    try:
        storage.update_task(
            sess,
            task_id,
            status="running",
            progress=1,
            message="正在启动 SMC 回测...",
            started_at=datetime.now(),
            log_line=f"启动回测 mode={config.get('exit_mode', 'structure_exit')}",
        )

        def _prog(pct: int, msg: str) -> None:
            storage.update_task(sess, task_id, progress=pct, message=msg)

        res = runner.run(
            sess,
            start_date=str(config["start_date"]),
            end_date=str(config["end_date"]),
            strategy_config_id=config.get("strategy_config_id"),
            config_override=config.get("config_override"),
            exit_mode=str(config.get("exit_mode") or "structure_exit"),
            target_pct=float(config.get("target_pct") or 0.10),
            horizon_days=int(config.get("horizon_days") or 20),
            min_score=config.get("min_score"),
            use_trace=bool(config.get("use_trace", True)),
            entry_price_mode=str(config.get("entry_price_mode") or "signal_close"),
            market_type=str(config.get("market_type") or "CN"),
            stock_codes=config.get("stock_codes"),
            cn_board_segments=config.get("cn_board_segments"),
            signal_types=config.get("signal_types"),
            batch_size=int(config.get("batch_size") or 150),
            progress_cb=_prog,
            cancel_check=lambda: _is_cancelled(task_id),
        )
        if res.get("cancelled"):
            storage.update_task(
                sess,
                task_id,
                status="cancelled",
                message="任务已取消",
                completed_at=datetime.now(),
                log_line="任务被手动取消",
            )
            return {"ok": False, "cancelled": True, "task_id": task_id}

        trades = res.get("trades") or []
        storage.save_trades(sess, task_id, trades)
        storage.update_task(
            sess,
            task_id,
            status="completed",
            progress=100,
            message=f"完成：{len(trades)} 笔交易",
            summary=res.get("summary"),
            details_csv_bytes=res.get("csv_bytes"),
            completed_at=datetime.now(),
            log_line=f"回测完成，共 {len(trades)} 笔交易",
        )
        return {"ok": True, "task_id": task_id, "summary": res.get("summary")}
    except Exception as exc:
        logger.exception("SMC 回测任务失败 task_id=%s", task_id)
        storage.update_task(
            sess,
            task_id,
            status="failed",
            message=f"执行失败: {exc}",
            error=str(exc),
            completed_at=datetime.now(),
            log_line=f"异常中止: {exc}",
        )
        return {"ok": False, "task_id": task_id, "error": str(exc)}
    finally:
        _clear_cancel(task_id)
        if own:
            sess.close()


def launch_backtest_task_async(task_id: str, config: Dict[str, Any]) -> None:
    """后台线程启动回测；若非 hit_rate 且 compare_hit_rate=True，完成后自动伴生同配置命中率对照。"""
    from backend_api.database import SessionLocal

    def _worker() -> None:
        res = run_backtest_task_sync(task_id, config)
        if (
            res.get("ok")
            and bool(config.get("compare_hit_rate", False))
            and str(config.get("exit_mode") or "structure_exit") != "hit_rate"
        ):
            cmp_cfg = dict(config)
            cmp_cfg["exit_mode"] = "hit_rate"
            cmp_cfg["compare_hit_rate"] = False
            cmp_cfg["parent_task_id"] = task_id
            db = SessionLocal()
            try:
                storage = SMCBacktestStorage()
                cmp_id = storage.create_task(
                    db,
                    name=f"[命中率对照] {config.get('task_name') or task_id}",
                    config=cmp_cfg,
                )
            finally:
                db.close()
            run_backtest_task_sync(cmp_id, cmp_cfg)

    threading.Thread(target=_worker, daemon=True, name=f"smc-bt-{task_id[:8]}").start()
