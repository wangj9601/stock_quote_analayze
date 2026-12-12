# -*- coding: utf-8 -*-
"""管理端：第三方 smartmoneyconcepts 现算（结构事件 / 扫荡池），只读不入库。"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from backend_api.auth import get_current_admin
from backend_api.database import get_db
from backend_api.models import Admin
from backend_core.analysis.smc_events.thirdparty_smc import (
    DEFAULT_LOOKBACK_BARS,
    DEFAULT_RANGE_PERCENT,
    DEFAULT_SWING_LENGTH,
    analyze_thirdparty_events,
    analyze_thirdparty_liquidity,
    available,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/smc-thirdparty", tags=["admin-smc-thirdparty"])

_ALLOWED_MARKET_TYPES = ("CN", "HK", "CN_IDX", "CN_IND", "CN_CON")


def _require_admin(admin: Admin = Depends(get_current_admin)) -> Admin:
    return admin


def _norm_market(raw: str) -> str:
    mkt = str(raw or "CN").strip().upper() or "CN"
    if mkt not in _ALLOWED_MARKET_TYPES:
        raise HTTPException(400, f"不支持的 market_type: {mkt}")
    return mkt


@router.get("/status")
async def thirdparty_status(
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    ok, err = available()
    return {
        "success": True,
        "data": {
            "available": ok,
            "error": err,
            "source": "smartmoneyconcepts",
            "hint": None
            if ok
            else "请在当前运行环境执行：pip install smartmoneyconcepts pandas",
        },
    }


@router.get("/events")
async def thirdparty_events(
    code: str = Query(..., description="个股/指数/板块代码"),
    market_type: str = Query("CN"),
    period: str = Query("daily"),
    asof: Optional[str] = Query(None, description="截至日 YYYY-MM-DD"),
    lookback: int = Query(DEFAULT_LOOKBACK_BARS, ge=60, le=400),
    swing_length: int = Query(DEFAULT_SWING_LENGTH, ge=2, le=50),
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    symbol = str(code or "").strip()
    if not symbol:
        raise HTTPException(400, "code 不能为空")
    mkt = _norm_market(market_type)
    prd = str(period or "daily").strip().lower()
    if prd not in ("daily", "weekly", "monthly"):
        raise HTTPException(400, "仅支持 period=daily|weekly|monthly")
    try:
        data = analyze_thirdparty_events(
            db,
            code=symbol,
            market_type=mkt,
            period=prd,
            asof=(asof or "").strip()[:10] or None,
            lookback=lookback,
            swing_length=swing_length,
        )
    except Exception as exc:
        logger.exception("第三方结构事件计算失败 code=%s", symbol)
        raise HTTPException(500, f"第三方结构事件计算失败: {exc}") from exc
    return {"success": True, "data": data}


@router.get("/liquidity")
async def thirdparty_liquidity(
    code: str = Query(..., description="个股/指数/板块代码"),
    market_type: str = Query("CN"),
    period: str = Query("daily"),
    asof: Optional[str] = Query(None, description="截至日 YYYY-MM-DD"),
    lookback: int = Query(DEFAULT_LOOKBACK_BARS, ge=60, le=400),
    swing_length: int = Query(DEFAULT_SWING_LENGTH, ge=2, le=50),
    range_percent: float = Query(DEFAULT_RANGE_PERCENT, ge=0.001, le=0.1),
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    symbol = str(code or "").strip()
    if not symbol:
        raise HTTPException(400, "code 不能为空")
    mkt = _norm_market(market_type)
    prd = str(period or "daily").strip().lower()
    if prd not in ("daily", "weekly", "monthly"):
        raise HTTPException(400, "仅支持 period=daily|weekly|monthly")
    try:
        data = analyze_thirdparty_liquidity(
            db,
            code=symbol,
            market_type=mkt,
            period=prd,
            asof=(asof or "").strip()[:10] or None,
            lookback=lookback,
            swing_length=swing_length,
            range_percent=range_percent,
        )
    except Exception as exc:
        logger.exception("第三方扫荡池计算失败 code=%s", symbol)
        raise HTTPException(500, f"第三方扫荡池计算失败: {exc}") from exc
    return {"success": True, "data": data}
