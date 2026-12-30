# -*- coding: utf-8 -*-
"""SMC 结构事件定时与工作流入口封装。"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Any, Dict, Optional, Sequence

from backend_core.analysis.smc_events.batch_engine import (
    compute_smc_events_for_date,
    compute_smc_events_for_range,
)

logger = logging.getLogger(__name__)


def _env_bool(key: str, default: bool = True) -> bool:
    raw = (os.getenv(key) or "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "y", "on")


def run_smc_events_precompute(
    *,
    trade_date: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    stock_codes: Optional[Sequence[str]] = None,
    market_type: str = "CN",
    period: str = "daily",
    workers: Optional[int] = None,
) -> Dict[str, Any]:
    """执行单日或区间 SMC 结构事件批算并落库。"""
    from backend_core.database.db import SessionLocal

    db = SessionLocal()
    try:
        s = (start_date or "").strip()[:10] or None
        e = (end_date or "").strip()[:10] or None
        td = (trade_date or "").strip()[:10] or None

        if s and e:
            return compute_smc_events_for_range(
                db,
                start_date=s,
                end_date=e,
                market_type=market_type,
                period=period,
                stock_codes=stock_codes,
                workers=workers,
                persist=True,
            )
        if s and not e:
            return compute_smc_events_for_range(
                db,
                start_date=s,
                end_date=td or s,
                market_type=market_type,
                period=period,
                stock_codes=stock_codes,
                workers=workers,
                persist=True,
            )
        return compute_smc_events_for_date(
            db,
            trade_date=td or e,
            market_type=market_type,
            period=period,
            stock_codes=stock_codes,
            workers=workers,
            persist=True,
        )
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        raise
    finally:
        db.close()


def scheduled_smc_events_cn() -> Dict[str, Any]:
    """A 股日常定时入口（周末跳过，受 ENABLE_SMC_EVENTS_PRECOMPUTE 控制）。"""
    if datetime.now().weekday() >= 5:
        return {"skipped": True, "reason": "周末跳过"}
    if not _env_bool("ENABLE_SMC_EVENTS_PRECOMPUTE", True):
        logger.info("SMC 结构事件预计算已禁用（ENABLE_SMC_EVENTS_PRECOMPUTE=false）")
        return {"skipped": True, "reason": "ENABLE_SMC_EVENTS_PRECOMPUTE=false"}
    return run_smc_events_precompute(market_type="CN", period="daily")


def scheduled_smc_events_weekly_cn() -> Dict[str, Any]:
    """A 股周线 SMC 定时入口（解析最近已收盘周；受同一开关控制）。"""
    if not _env_bool("ENABLE_SMC_EVENTS_PRECOMPUTE", True):
        logger.info("SMC 结构事件预计算已禁用（ENABLE_SMC_EVENTS_PRECOMPUTE=false）")
        return {"skipped": True, "reason": "ENABLE_SMC_EVENTS_PRECOMPUTE=false"}
    return run_smc_events_precompute(market_type="CN", period="weekly")


def scheduled_smc_events_monthly_cn() -> Dict[str, Any]:
    """A 股月线 SMC 定时入口（解析最近已收盘月末；受同一开关控制）。"""
    if not _env_bool("ENABLE_SMC_EVENTS_PRECOMPUTE", True):
        logger.info("SMC 结构事件预计算已禁用（ENABLE_SMC_EVENTS_PRECOMPUTE=false）")
        return {"skipped": True, "reason": "ENABLE_SMC_EVENTS_PRECOMPUTE=false"}
    return run_smc_events_precompute(market_type="CN", period="monthly")


def scheduled_smc_events_monthly_cn_idx() -> Dict[str, Any]:
    if not _env_bool("ENABLE_SMC_EVENTS_PRECOMPUTE", True):
        return {"skipped": True, "reason": "ENABLE_SMC_EVENTS_PRECOMPUTE=false"}
    return run_smc_events_precompute(market_type="CN_IDX", period="monthly")


def scheduled_smc_events_monthly_cn_board() -> Dict[str, Any]:
    """行业+概念：分别算 CN_IND / CN_CON。"""
    if not _env_bool("ENABLE_SMC_EVENTS_PRECOMPUTE", True):
        return {"skipped": True, "reason": "ENABLE_SMC_EVENTS_PRECOMPUTE=false"}
    ind = run_smc_events_precompute(market_type="CN_IND", period="monthly")
    con = run_smc_events_precompute(market_type="CN_CON", period="monthly")
    return {"CN_IND": ind, "CN_CON": con}


def run_smc_liquidity_pool_snapshots(
    *,
    trade_date: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    stock_codes: Optional[Sequence[str]] = None,
    market_type: str = "CN",
    period: str = "daily",
) -> Dict[str, Any]:
    """执行单日或区间扫荡池快照批算并落库（一期仅 CN daily）。"""
    from backend_core.analysis.smc_events.liquidity_pool_batch import (
        compute_liquidity_pool_snapshots_for_date,
        compute_liquidity_pool_snapshots_for_range,
    )
    from backend_core.database.db import SessionLocal

    db = SessionLocal()
    try:
        s = (start_date or "").strip()[:10] or None
        e = (end_date or "").strip()[:10] or None
        td = (trade_date or "").strip()[:10] or None
        if s and e:
            return compute_liquidity_pool_snapshots_for_range(
                db,
                start_date=s,
                end_date=e,
                market_type=market_type,
                period=period,
                stock_codes=stock_codes,
                persist=True,
            )
        if s and not e:
            return compute_liquidity_pool_snapshots_for_range(
                db,
                start_date=s,
                end_date=td or s,
                market_type=market_type,
                period=period,
                stock_codes=stock_codes,
                persist=True,
            )
        return compute_liquidity_pool_snapshots_for_date(
            db,
            trade_date=td or e,
            market_type=market_type,
            period=period,
            stock_codes=stock_codes,
            persist=True,
        )
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        raise
    finally:
        db.close()


def scheduled_smc_liquidity_pools_cn() -> Dict[str, Any]:
    """A 股扫荡池日快照定时入口。"""
    if datetime.now().weekday() >= 5:
        return {"skipped": True, "reason": "周末跳过"}
    if not _env_bool("ENABLE_SMC_LIQ_POOL_SNAPSHOTS", True):
        logger.info("SMC 扫荡池快照已禁用（ENABLE_SMC_LIQ_POOL_SNAPSHOTS=false）")
        return {"skipped": True, "reason": "ENABLE_SMC_LIQ_POOL_SNAPSHOTS=false"}
    return run_smc_liquidity_pool_snapshots(market_type="CN", period="daily")


def scheduled_smc_monthly_zone_observe_cn(
    *,
    trade_date: Optional[str] = None,
    max_near_pct: float = 15.0,
    force: bool = False,
) -> Dict[str, Any]:
    """A 股月线看涨 OB/FVG 观察定时入口（转发至 monthly_zone_observer）。"""
    from backend_core.analysis.smc_events.monthly_zone_observer import (
        scheduled_smc_monthly_zone_observe_cn as _run,
    )

    return _run(trade_date=trade_date, max_near_pct=max_near_pct, force=force)
