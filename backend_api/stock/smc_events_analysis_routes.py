# -*- coding: utf-8 -*-
"""分析页 SMC 结构事件：按标的读库历史 + 单标的补算。"""

from __future__ import annotations

import logging
import os
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc
from sqlalchemy.orm import Session

from backend_api.auth import get_current_user
from backend_api.database import get_db
from backend_api.models import User, Watchlist
from backend_api.permissions import require_any_permission
from backend_api.utils.equity_code import infer_market_type, normalize_equity_code
from backend_api.utils.trading_calendar_utils import recent_trading_days
from backend_core.analysis.smc_events.batch_engine import (
    compute_smc_events_for_date,
    compute_smc_events_for_range,
)
from backend_core.analysis.smc_events.storage import (
    list_smc_events_for_codes,
    list_smc_events_for_symbol,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/analysis/smc-events", tags=["分析-SMC事件"])

_ALLOWED_MARKET_TYPES = ("CN", "HK", "CN_IDX", "CN_IND", "CN_CON")
_ANALYZE_PERMS = (
    "channel.analyze.tab.technical",
    "channel.analyze.tab.index",
    "channel.analyze.tab.industry_index",
    "channel.analyze.tab.concept_index",
)

_require_analyze_perm = require_any_permission(*_ANALYZE_PERMS)


def _normalize_watchlist_symbol(raw: str) -> Tuple[str, str]:
    """自选股代码 → (库内代码, CN|HK)。"""
    s = str(raw or "").strip()
    if not s:
        return "", ""
    upper = s.upper()
    market = ""
    body = s
    if upper.endswith(".HK"):
        market = "HK"
        body = s[:-3]
    elif upper.endswith((".SH", ".SZ", ".BJ")):
        market = "CN"
        body = s[:-3]
    elif upper.startswith("HK") and len(s) > 2 and not upper[2:].isalpha():
        market = "HK"
        body = s[2:]
    code = normalize_equity_code(body) or body.strip()
    if not market:
        market = infer_market_type(code) or "CN"
    return code, market


class SmcAnalysisRecomputeRequest(BaseModel):
    code: str = Field(..., description="个股 code / 指数 ts_code / 板块 board_code")
    market_type: str = Field("CN", description="CN | HK | CN_IDX | CN_IND | CN_CON")
    mode: str = Field("days", description="days | today")
    days: int = Field(60, ge=1, le=400, description="mode=days 时回看交易日近似日历跨度")
    trade_date: Optional[str] = Field(None, description="mode=today 时的交易日；空则取最新")
    period: str = Field("daily", description="daily | weekly | monthly")


def _api_workers() -> int:
    raw = (os.getenv("SMC_EVENTS_API_WORKERS") or "1").strip()
    try:
        return max(1, int(raw))
    except ValueError:
        return 1


def _norm_market(raw: str) -> str:
    mkt = str(raw or "CN").strip().upper() or "CN"
    if mkt not in _ALLOWED_MARKET_TYPES:
        raise HTTPException(400, f"不支持的 market_type: {mkt}")
    return mkt


@router.get("/watchlist-recent")
async def get_watchlist_recent_smc_events(
    trading_days: int = Query(5, ge=1, le=20, description="最近 N 个交易日"),
    period: str = Query("daily", description="daily | weekly | monthly"),
    asof: Optional[str] = Query(None, description="基准日 YYYY-MM-DD，默认今天"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """当前用户自选股在最近 N 个交易日内的 SMC 事件（顶栏滚动通知）。"""
    prd = str(period or "daily").strip().lower()
    if prd not in ("daily", "weekly", "monthly"):
        raise HTTPException(400, "仅支持 period=daily|weekly|monthly")

    asof_s = (asof or "").strip()[:10] or None
    try:
        asof_d = date.fromisoformat(asof_s) if asof_s else date.today()
    except ValueError as e:
        raise HTTPException(400, f"asof 无效: {asof}") from e

    rows = (
        db.query(Watchlist.stock_code, Watchlist.stock_name)
        .filter(Watchlist.user_id == current_user.id)
        .order_by(desc(Watchlist.created_at))
        .all()
    )
    name_by_code: Dict[str, str] = {}
    cn_codes: List[str] = []
    hk_codes: List[str] = []
    seen = set()
    for raw_code, raw_name in rows:
        code, mkt = _normalize_watchlist_symbol(str(raw_code or ""))
        if not code or code in seen:
            continue
        seen.add(code)
        name_by_code[code] = (raw_name or "").strip() or code
        if mkt == "HK":
            hk_codes.append(code)
        else:
            cn_codes.append(code)

    empty = {
        "success": True,
        "data": {
            "trading_days": int(trading_days),
            "period": prd,
            "asof": asof_d.isoformat(),
            "windows": {},
            "items": [],
            "count": 0,
        },
    }
    if not cn_codes and not hk_codes:
        return empty

    windows: Dict[str, Dict[str, Any]] = {}
    items: List[Dict[str, Any]] = []

    for mkt, codes in (("CN", cn_codes), ("HK", hk_codes)):
        if not codes:
            continue
        days = recent_trading_days(db, mkt, int(trading_days), asof=asof_d)
        if not days:
            # 日历异常时退回自然日近似，保证接口可用
            start_d = asof_d - timedelta(days=max(1, int(trading_days)) * 2)
            end_d = asof_d
            day_isos: List[str] = []
        else:
            start_d = days[0]
            end_d = days[-1]
            day_isos = [d.isoformat() for d in days]
        windows[mkt] = {
            "start_date": start_d.isoformat(),
            "end_date": end_d.isoformat(),
            "trade_dates": day_isos,
        }
        # 同时带上可能带后缀的原始写法，兼容库内异形代码
        query_codes = list(codes)
        for c in list(codes):
            if mkt == "HK":
                query_codes.append(f"{c}.HK")
            else:
                query_codes.extend([f"{c}.SH", f"{c}.SZ", f"{c}.BJ"])
        events = list_smc_events_for_codes(
            db,
            codes=query_codes,
            market_types=(mkt,),
            period=prd,
            start_date=start_d.isoformat(),
            end_date=end_d.isoformat(),
            limit=max(50, len(codes) * int(trading_days)),
        )
        # 若拿到了 trade_dates，再按精确交易日集合过滤（排除窗口内非交易日噪声）
        day_set = set(day_isos) if day_isos else None
        for ev in events:
            td = str(ev.get("trade_date") or "")[:10]
            if day_set is not None and td and td not in day_set:
                continue
            code = str(ev.get("code") or "").strip()
            # 归一化展示代码
            norm, _ = _normalize_watchlist_symbol(code)
            display_code = norm or code
            items.append(
                {
                    "code": display_code,
                    "name": name_by_code.get(display_code)
                    or (ev.get("name") or display_code),
                    "market_type": mkt,
                    "period": prd,
                    "trade_date": td,
                    "event_key": ev.get("event_key") or "",
                    "event_key_label": ev.get("event_key_label") or "",
                    "direction": ev.get("direction") or "",
                    "event_type": ev.get("event_type") or "",
                    "level": ev.get("level"),
                    "smc_summary": ev.get("smc_summary") or "",
                }
            )

    items.sort(
        key=lambda x: (str(x.get("trade_date") or ""), str(x.get("code") or "")),
        reverse=True,
    )
    return {
        "success": True,
        "data": {
            "trading_days": int(trading_days),
            "period": prd,
            "asof": asof_d.isoformat(),
            "windows": windows,
            "items": items,
            "count": len(items),
        },
    }


@router.get("")
async def get_symbol_smc_events(
    code: str = Query(..., description="精确代码"),
    market_type: str = Query("CN"),
    asof: Optional[str] = Query(None, description="基准日 YYYY-MM-DD"),
    days: int = Query(60, ge=1, le=400, description="历史回看日历天近似"),
    period: str = Query("daily"),
    db: Session = Depends(get_db),
    _perm: None = Depends(_require_analyze_perm),
) -> Dict[str, Any]:
    code_s = str(code or "").strip()
    if not code_s:
        raise HTTPException(400, "code 不能为空")
    mkt = _norm_market(market_type)
    prd = str(period or "daily").strip().lower()
    if prd not in ("daily", "weekly", "monthly"):
        raise HTTPException(400, "仅支持 period=daily|weekly|monthly")

    asof_s = (asof or "").strip()[:10] or None
    end_d = date.fromisoformat(asof_s) if asof_s else date.today()
    # 日线约 days 个交易日用 2x 日历；周线约 days 周用 8x；月线约 days 月用 32x
    if prd == "weekly":
        cal_mult = 8
    elif prd == "monthly":
        cal_mult = 32
    else:
        cal_mult = 2
    start_d = end_d - timedelta(days=max(1, int(days)) * cal_mult)
    data = list_smc_events_for_symbol(
        db,
        code=code_s,
        market_type=mkt,
        period=prd,
        asof=asof_s,
        start_date=start_d.isoformat(),
        end_date=end_d.isoformat(),
        limit=max(30, int(days) * 2),
    )
    # 截断到约 days 条（事件日稀疏，用条数上限更稳）
    hist = list(data.get("history") or [])
    if len(hist) > int(days):
        data["history"] = hist[: int(days)]
        data["history_count"] = len(data["history"])
    return {"success": True, "data": data}


@router.post("/recompute")
def recompute_symbol_smc_events(
    body: SmcAnalysisRecomputeRequest,
    db: Session = Depends(get_db),
    _perm: None = Depends(_require_analyze_perm),
) -> Dict[str, Any]:
    code_s = str(body.code or "").strip()
    if not code_s:
        raise HTTPException(400, "code 不能为空")
    mkt = _norm_market(body.market_type)
    prd = str(body.period or "daily").strip().lower()
    if prd not in ("daily", "weekly", "monthly"):
        raise HTTPException(400, "仅支持 period=daily|weekly|monthly")

    mode = str(body.mode or "days").strip().lower()
    workers = _api_workers()
    codes: List[str] = [code_s]

    if mode == "today":
        td = (body.trade_date or "").strip()[:10] or None
        result = compute_smc_events_for_date(
            db,
            trade_date=td,
            market_type=mkt,
            period=prd,
            stock_codes=codes,
            workers=workers,
            persist=True,
        )
    elif mode == "days":
        end_d = date.today()
        if body.trade_date:
            try:
                end_d = date.fromisoformat(str(body.trade_date).strip()[:10])
            except ValueError as e:
                raise HTTPException(400, f"trade_date 无效: {body.trade_date}") from e
        # 日线约 days 根用 2x 日历；周线约 days 周用 8x；月线约 days 月用 32x
        if prd == "weekly":
            cal_mult = 8
        elif prd == "monthly":
            cal_mult = 32
        else:
            cal_mult = 2
        start_d = end_d - timedelta(days=max(1, int(body.days)) * cal_mult)
        result = compute_smc_events_for_range(
            db,
            start_date=start_d.isoformat(),
            end_date=end_d.isoformat(),
            market_type=mkt,
            period=prd,
            stock_codes=codes,
            workers=workers,
            persist=True,
        )
    else:
        raise HTTPException(400, f"不支持的 mode: {body.mode}（仅 days|today）")

    if not result.get("ok", True) and result.get("error"):
        raise HTTPException(400, str(result.get("error")))

    return {
        "success": True,
        "data": {
            "code": code_s,
            "market_type": mkt,
            "mode": mode,
            "days": int(body.days) if mode == "days" else None,
            "trade_date": result.get("trade_date") or (body.trade_date or None),
            "dates": result.get("dates"),
            "screened": result.get("screened"),
            "hit_count": result.get("hit_count"),
            "saved": result.get("saved"),
            "deleted_stale": result.get("deleted_stale"),
            "elapsed_sec": result.get("elapsed_sec"),
        },
    }
