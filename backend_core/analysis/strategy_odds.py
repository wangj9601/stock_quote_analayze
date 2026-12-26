# -*- coding: utf-8 -*-
"""策略历史回测胜率/赔率摘要（只读回测任务表，供 odds_profile 使用）。"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

_TABLE_MAP = {
    "urt": "urt_backtest_tasks",
    "gms": "gms_backtest_tasks",
    "csb": "csb_backtest_tasks",
    "sbbr": "sbbr_backtest_tasks",
    "rpe": "rpe_backtest_tasks",
}

_CACHE_TTL_SEC = 60.0
_CACHE: Dict[str, tuple] = {}


def _f(v: Any) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def _i(v: Any) -> Optional[int]:
    try:
        if v is None or v == "":
            return None
        return int(float(v))
    except (TypeError, ValueError):
        return None


def normalize_odds_from_summary(
    strategy: str,
    summary: Optional[Dict[str, Any]],
    *,
    task_id: Optional[str] = None,
    task_name: Optional[str] = None,
    completed_at: Optional[str] = None,
) -> Dict[str, Any]:
    """将各策略回测 summary JSON 归一化为统一 odds_profile（纯函数，便于单测）。"""
    st = str(strategy or "none").strip().lower()
    if not isinstance(summary, dict) or not summary:
        return {
            "available": False,
            "source": "pending_backtest",
            "strategy": st,
            "win_rate": None,
            "win_rate_pct": None,
            "avg_rr": None,
            "profit_factor": None,
            "expected_return": None,
            "sample_size": None,
            "note": "暂无该策略已完成的回测胜率统计",
        }

    wr = _f(summary.get("win_rate"))
    if wr is None:
        wr = _f(summary.get("hit_rate"))
    # 若上游存的是百分数（如 55.2）而非 0~1，归一化到 0~1
    if wr is not None and wr > 1.0:
        wr = wr / 100.0
    wr_pct = round(wr * 100.0, 1) if wr is not None else None

    pf = _f(summary.get("profit_factor"))
    if pf is None:
        pf = _f(summary.get("payoff_ratio"))

    exp = None
    for k in ("expectancy", "avg_return_pct", "avg_pnl_pct", "avg_return", "mean_return", "avg_r"):
        val = _f(summary.get(k))
        if val is not None:
            exp = round(val, 4)
            break

    sample = _i(summary.get("total_trades"))
    if sample is None:
        sample = _i(summary.get("trade_count"))
    if sample is None:
        sample = _i(summary.get("sample_size"))

    available = bool(wr is not None or pf is not None or exp is not None)
    if not available:
        return {
            "available": False,
            "source": "pending_backtest",
            "strategy": st,
            "win_rate": None,
            "win_rate_pct": None,
            "avg_rr": None,
            "profit_factor": None,
            "expected_return": None,
            "sample_size": sample,
            "note": "最新回测摘要缺少胜率/盈亏比字段",
        }

    parts = []
    if wr_pct is not None:
        parts.append(f"胜率 {wr_pct:.1f}%")
    if pf is not None:
        parts.append(f"PF {pf:.2f}")
    if sample is not None:
        parts.append(f"样本 {sample} 笔")
    note = "回测参考：" + " · ".join(parts) if parts else "来自最新已完成回测"

    return {
        "available": True,
        "source": "backtest_db",
        "strategy": st,
        "task_id": str(task_id) if task_id else None,
        "task_name": str(task_name) if task_name else None,
        "completed_at": str(completed_at)[:19] if completed_at else None,
        "win_rate": round(wr, 4) if wr is not None else None,
        "win_rate_pct": wr_pct,
        "avg_rr": round(pf, 2) if pf is not None else None,
        "profit_factor": round(pf, 2) if pf is not None else None,
        "expected_return": exp,
        "sample_size": sample,
        "note": note,
    }


def fetch_strategy_odds_profile(
    db: Session,
    strategy: str,
    *,
    use_cache: bool = True,
) -> Dict[str, Any]:
    """查询指定策略最新已完成回测任务的胜率/盈亏比摘要。"""
    st = str(strategy or "").strip().lower()
    table = _TABLE_MAP.get(st)
    if not table:
        return normalize_odds_from_summary(st or "none", None)

    now = time.monotonic()
    if use_cache:
        hit = _CACHE.get(st)
        if hit and now - hit[0] < _CACHE_TTL_SEC:
            return dict(hit[1])

    try:
        rows = db.execute(
            text(
                f"""
                SELECT task_id, name, summary, completed_at, created_at
                FROM {table}
                WHERE status IN ('completed', 'success', 'done')
                  AND summary IS NOT NULL
                ORDER BY COALESCE(completed_at, created_at) DESC
                LIMIT 10
                """
            )
        ).mappings().all()
    except Exception as e:
        logger.debug("fetch_strategy_odds_profile fail %s: %s", st, e)
        try:
            db.rollback()
        except Exception:
            pass
        return normalize_odds_from_summary(st, None)

    chosen = None
    for r in rows or []:
        sm = r.get("summary")
        if isinstance(sm, str):
            import json

            try:
                sm = json.loads(sm)
            except Exception:
                sm = None
        if not isinstance(sm, dict):
            continue
        cnt = _i(sm.get("total_trades")) or _i(sm.get("trade_count")) or 0
        if chosen is None:
            chosen = (r, sm)
        if cnt > 0 and (_f(sm.get("win_rate")) is not None or _f(sm.get("hit_rate")) is not None):
            chosen = (r, sm)
            break

    if not chosen:
        res = normalize_odds_from_summary(st, None)
    else:
        r, sm = chosen
        res = normalize_odds_from_summary(
            st,
            sm,
            task_id=r.get("task_id"),
            task_name=r.get("name"),
            completed_at=r.get("completed_at") or r.get("created_at"),
        )

    if use_cache:
        _CACHE[st] = (now, dict(res))
    return res
