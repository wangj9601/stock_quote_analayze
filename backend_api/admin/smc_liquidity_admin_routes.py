# -*- coding: utf-8 -*-
"""管理端：扫单事件查询、扫荡池现算，以及日快照读库。"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend_api.auth import get_current_admin
from backend_api.database import get_db
from backend_api.models import Admin
from backend_core.analysis.smc_events.batch_engine import (
    compute_smc_events_for_date,
    compute_smc_events_for_range,
)
from backend_core.analysis.smc_events.liquidity_board import (
    DEFAULT_POOL_PAGE_SIZE,
    MAX_POOL_PAGE_SIZE,
    list_liquidity_boards,
    load_liquidity_board,
)
from backend_core.analysis.smc_events.liquidity_pool_batch import (
    compute_liquidity_pool_snapshots_for_date,
    compute_liquidity_pool_snapshots_for_range,
)
from backend_core.analysis.smc_events.liquidity_pool_storage import (
    get_liquidity_pool_snapshot,
    list_pool_snapshot_dates,
    query_liquidity_pool_snapshots,
)
from backend_core.analysis.smc_events.liquidity_storage import (
    get_liquidity_sweep_detail,
    list_sweep_dates,
    query_liquidity_sweeps,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/smc-liquidity", tags=["admin-smc-liquidity"])

_ALLOWED_MARKET_TYPES = ("CN", "HK", "CN_IDX", "CN_IND", "CN_CON")


def _require_admin(admin: Admin = Depends(get_current_admin)) -> Admin:
    return admin


def _api_recompute_workers() -> int:
    """HTTP 重算默认单进程，避免 uvicorn worker 内再起 ProcessPool 导致 OOM。"""
    raw = (os.getenv("SMC_EVENTS_API_WORKERS") or "1").strip()
    try:
        return max(1, int(raw))
    except ValueError:
        return 1


class SmcLiquidityRecomputeRequest(BaseModel):
    trade_date: Optional[str] = Field(
        None, description="单日重算 YYYY-MM-DD（留空默认最新行情日）"
    )
    start_date: Optional[str] = Field(None, description="区间开始日 YYYY-MM-DD")
    end_date: Optional[str] = Field(None, description="区间结束日 YYYY-MM-DD")
    stock_codes: Optional[List[str]] = Field(
        None, description="可选：限定代码列表；空则全市场"
    )
    market_type: str = Field("CN", description="CN | HK | CN_IDX | CN_IND | CN_CON")
    period: str = Field("daily", description="daily | weekly | monthly")


class SmcPoolSnapshotRecomputeRequest(BaseModel):
    trade_date: Optional[str] = Field(
        None, description="单日补算 YYYY-MM-DD（留空默认最新行情日）"
    )
    start_date: Optional[str] = Field(None, description="区间开始日 YYYY-MM-DD")
    end_date: Optional[str] = Field(None, description="区间结束日 YYYY-MM-DD")
    stock_codes: Optional[List[str]] = Field(
        None, description="可选：限定代码；空则全市场（较慢）"
    )


@router.get("/sweeps")
async def list_sweeps(
    trade_date: Optional[str] = Query(None),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    code_or_name: Optional[str] = Query(None),
    direction: Optional[str] = Query(None, description="bullish | bearish"),
    pool_side: Optional[str] = Query(None, description="buy_side | sell_side"),
    market_type: str = Query("CN"),
    period: str = Query("daily"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    data = query_liquidity_sweeps(
        db,
        trade_date=trade_date,
        start_date=start_date,
        end_date=end_date,
        code_or_name=code_or_name,
        direction=direction,
        pool_side=pool_side,
        market_type=market_type,
        period=period,
        page=page,
        page_size=page_size,
    )
    return {"success": True, "data": data}


@router.get("/sweeps/dates")
async def sweep_dates(
    market_type: str = Query("CN"),
    period: str = Query("daily"),
    limit: int = Query(60, ge=1, le=365),
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    return {
        "success": True,
        "data": {"items": list_sweep_dates(db, market_type=market_type, period=period, limit=limit)},
    }


@router.get("/sweeps/{sweep_id}")
async def sweep_detail(
    sweep_id: int,
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    item = get_liquidity_sweep_detail(db, sweep_id)
    if not item:
        raise HTTPException(404, "扫单记录不存在")
    return {"success": True, "data": item}


@router.get("/pools")
async def liquidity_pools(
    code: Optional[str] = Query(None, description="留空则按市场与周期分页查询全部标的"),
    asof: Optional[str] = Query(None, description="截至日；留空用该市场最新行情日"),
    market_type: str = Query("CN"),
    period: str = Query("daily"),
    page: int = Query(1, ge=1),
    page_size: int = Query(DEFAULT_POOL_PAGE_SIZE, ge=1, le=MAX_POOL_PAGE_SIZE),
    source: str = Query(
        "snapshot",
        description="snapshot=读库快照（一期 CN/daily）；live=现算对照",
    ),
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    symbol = str(code or "").strip()
    src = (source or "snapshot").strip().lower()
    mkt = str(market_type or "CN").strip().upper() or "CN"
    prd = str(period or "daily").strip().lower() or "daily"

    if src == "snapshot":
        if mkt not in ("CN", "WATCHLIST") or prd != "daily":
            raise HTTPException(
                400,
                "读库快照一期仅支持 A股个股/系统自选股日线（market_type=CN|WATCHLIST, period=daily）；"
                "其它市场/周期请改用 source=live 现算",
            )
        try:
            if symbol:
                item = get_liquidity_pool_snapshot(
                    db,
                    code=symbol,
                    trade_date=asof,
                    market_type=mkt,
                    period=prd,
                )
                if not item:
                    return {
                        "success": True,
                        "data": {
                            "ok": False,
                            "mode": "one",
                            "source": "snapshot",
                            "error": "无该日快照，可先补算或改用现算",
                            "code": symbol,
                            "asof": asof,
                            "market_type": mkt,
                            "period": prd,
                            "pools": [],
                            "answers": {},
                        },
                    }
                return {"success": True, "data": item}
            data = query_liquidity_pool_snapshots(
                db,
                trade_date=asof,
                market_type=mkt,
                period=prd,
                page=page,
                page_size=min(page_size, MAX_POOL_PAGE_SIZE),
                include_answers=False,
            )
            return {"success": True, "data": data}
        except Exception as exc:
            logger.exception("读库扫荡池快照失败 code=%s", symbol or "*")
            raise HTTPException(500, f"读库扫荡池失败: {exc}") from exc

    try:
        if symbol:
            data = load_liquidity_board(
                db,
                code=symbol,
                asof=asof,
                market_type=market_type,
                period=period,
            )
        else:
            data = list_liquidity_boards(
                db,
                asof=asof,
                market_type=market_type,
                period=period,
                page=page,
                page_size=page_size,
            )
        if isinstance(data, dict):
            data["source"] = "live"
    except Exception as exc:
        logger.exception("现算扫荡池失败 code=%s", symbol or "*")
        raise HTTPException(500, f"扫荡池计算失败: {exc}") from exc
    return {"success": True, "data": data}


@router.get("/pools/dates")
async def pool_snapshot_dates(
    market_type: str = Query("CN"),
    period: str = Query("daily"),
    limit: int = Query(60, ge=1, le=365),
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    return {
        "success": True,
        "data": {
            "items": list_pool_snapshot_dates(
                db, market_type=market_type, period=period, limit=limit
            )
        },
    }


@router.post("/pools/recompute")
def recompute_liquidity_pool_snapshots(
    body: SmcPoolSnapshotRecomputeRequest,
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    """补算扫荡池日快照（一期仅 CN daily），不改动结构事件/扫单表。"""
    s = (body.start_date or "").strip()[:10] or None
    e = (body.end_date or "").strip()[:10] or None
    td = (body.trade_date or "").strip()[:10] or None
    codes = (
        [str(c).strip() for c in body.stock_codes if str(c).strip()]
        if body.stock_codes
        else None
    )
    try:
        if s or e:
            start = s or e
            end = e or s
            assert start and end
            out = compute_liquidity_pool_snapshots_for_range(
                db,
                start_date=start,
                end_date=end,
                market_type="CN",
                period="daily",
                stock_codes=codes,
                persist=True,
            )
        else:
            out = compute_liquidity_pool_snapshots_for_date(
                db,
                trade_date=td,
                market_type="CN",
                period="daily",
                stock_codes=codes,
                persist=True,
            )
    except Exception as exc:
        logger.exception("扫荡池快照补算失败")
        raise HTTPException(500, f"扫荡池快照补算失败: {exc}") from exc
    if not out.get("ok"):
        raise HTTPException(400, out.get("error") or "扫荡池快照补算失败")
    return {"success": True, "data": out}


@router.post("/recompute")
def recompute_liquidity_sweeps(
    body: SmcLiquidityRecomputeRequest,
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    """重算扫单事件（与结构事件同批入库；会一并刷新结构事件）。

    - 仅填 ``trade_date``（或都空）：单日
    - 填 ``start_date`` + ``end_date``：区间
    """
    s = (body.start_date or "").strip()[:10] or None
    e = (body.end_date or "").strip()[:10] or None
    td = (body.trade_date or "").strip()[:10] or None
    codes = (
        [str(c).strip() for c in body.stock_codes if str(c).strip()]
        if body.stock_codes
        else None
    )
    prd = str(body.period or "daily").strip().lower()
    if prd not in ("daily", "weekly", "monthly"):
        raise HTTPException(400, f"仅支持 period=daily|weekly|monthly，收到: {prd}")
    mkt = str(body.market_type or "CN").strip().upper() or "CN"
    if mkt not in _ALLOWED_MARKET_TYPES:
        raise HTTPException(400, f"不支持的 market_type: {mkt}")

    workers = _api_recompute_workers()
    try:
        if s or e:
            start = s or e
            end = e or s
            assert start and end
            out = compute_smc_events_for_range(
                db,
                start_date=start,
                end_date=end,
                market_type=mkt,
                period=prd,
                stock_codes=codes,
                workers=workers,
                persist=True,
            )
        else:
            out = compute_smc_events_for_date(
                db,
                trade_date=td,
                market_type=mkt,
                period=prd,
                stock_codes=codes,
                workers=workers,
                persist=True,
            )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("扫单重算失败 market=%s period=%s", mkt, prd)
        raise HTTPException(500, f"扫单重算失败: {exc}") from exc

    if not out.get("ok"):
        raise HTTPException(400, out.get("error") or "扫单重算失败")
    return {"success": True, "data": out}
