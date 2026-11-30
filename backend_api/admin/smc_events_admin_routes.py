# -*- coding: utf-8 -*-
"""SMC 结构事件管理端 API：列表/统计查询、单条详情、可用日期、手动重算、CSV 导出。"""

from __future__ import annotations

import csv
import io
import logging
import os
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend_api.auth import get_current_admin
from backend_api.database import get_db
from backend_api.models import Admin
from backend_core.analysis.smc_events.batch_engine import (
    compute_smc_events_for_date,
    compute_smc_events_for_range,
)
from backend_core.analysis.smc_events.storage import (
    export_smc_events_rows,
    get_smc_event_detail,
    list_available_event_dates,
    query_smc_events,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/smc-events", tags=["admin-smc-events"])


def _require_admin(admin: Admin = Depends(get_current_admin)) -> Admin:
    return admin


class SmcRecomputeRequest(BaseModel):
    trade_date: Optional[str] = Field(
        None, description="单日重算 YYYY-MM-DD（留空默认最新行情日）"
    )
    start_date: Optional[str] = Field(
        None, description="区间重算开始日 YYYY-MM-DD（与 end_date 配合）"
    )
    end_date: Optional[str] = Field(
        None, description="区间重算结束日 YYYY-MM-DD"
    )
    stock_codes: Optional[List[str]] = Field(
        None, description="可选：仅重算指定股票代码列表"
    )
    market_type: str = Field("CN", description="CN | HK")
    period: str = Field("daily", description="daily")


def _parse_event_keys(raw: Optional[str]) -> Optional[List[str]]:
    if not raw:
        return None
    items = [x.strip() for x in str(raw).split(",") if x.strip()]
    return items or None


@router.get("")
async def list_smc_events(
    trade_date: Optional[str] = Query(None, description="单日 YYYY-MM-DD"),
    start_date: Optional[str] = Query(None, description="开始日期 YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="结束日期 YYYY-MM-DD"),
    code_or_name: Optional[str] = Query(None, description="代码或名称模糊匹配"),
    event_type: Optional[str] = Query(None, description="choch | bos"),
    direction: Optional[str] = Query(None, description="bullish | bearish"),
    event_key: Optional[str] = Query(None, description="逗号分隔 event_key 列表"),
    trend: Optional[str] = Query(None, description="uptrend|downtrend|transition|range|insufficient"),
    price_adjust: Optional[str] = Query(None, description="qfq | none"),
    exclude_st: bool = Query(False, description="排除名称含 ST / 退 的个股"),
    market_type: str = Query("CN"),
    period: str = Query("daily"),
    sort_by: str = Query("trade_date", description="trade_date|excess_pct|excess_pct_raw|code|active_ob_count|open_fvg_count"),
    sort_order: str = Query("desc", description="desc|asc"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    data = query_smc_events(
        db,
        trade_date=trade_date,
        start_date=start_date,
        end_date=end_date,
        code_or_name=code_or_name,
        event_type=event_type,
        direction=direction,
        event_keys=_parse_event_keys(event_key),
        trend=trend,
        price_adjust=price_adjust,
        exclude_st=exclude_st,
        market_type=market_type,
        period=period,
        sort_by=sort_by,
        sort_order=sort_order,
        page=page,
        page_size=page_size,
    )
    return {"success": True, "data": data}


@router.get("/dates")
async def get_smc_event_dates(
    market_type: str = Query("CN"),
    period: str = Query("daily"),
    limit: int = Query(60, ge=1, le=365),
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    items = list_available_event_dates(
        db, market_type=market_type, period=period, limit=limit
    )
    return {"success": True, "data": {"items": items}}


@router.get("/export")
async def export_smc_events_csv(
    trade_date: Optional[str] = Query(None),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    code_or_name: Optional[str] = Query(None),
    event_type: Optional[str] = Query(None),
    direction: Optional[str] = Query(None),
    event_key: Optional[str] = Query(None),
    trend: Optional[str] = Query(None),
    price_adjust: Optional[str] = Query(None),
    exclude_st: bool = Query(False),
    market_type: str = Query("CN"),
    period: str = Query("daily"),
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
):
    rows = export_smc_events_rows(
        db,
        trade_date=trade_date,
        start_date=start_date,
        end_date=end_date,
        code_or_name=code_or_name,
        event_type=event_type,
        direction=direction,
        event_keys=_parse_event_keys(event_key),
        trend=trend,
        price_adjust=price_adjust,
        exclude_st=exclude_st,
        market_type=market_type,
        period=period,
        limit=10000,
    )

    buf = io.StringIO()
    buf.write("\ufeff")  # UTF-8 BOM for Excel
    writer = csv.writer(buf)
    writer.writerow(
        [
            "交易日",
            "代码",
            "名称",
            "市场",
            "周期",
            "事件类型",
            "方向",
            "事件Key",
            "事件说明",
            "结构偏向",
            "日线趋势",
            "破位关键价",
            "摆动点日期",
            "当日收盘",
            "超幅%",
            "ATR(14)",
            "活跃OB数",
            "最近活跃OB",
            "未补FVG数",
            "最近未补FVG",
            "价格口径",
            "SMC摘要",
        ]
    )
    for r in rows:
        ob_str = (
            f"{r.get('nearest_ob_direction') or ''} [{r.get('nearest_ob_low')}~{r.get('nearest_ob_high')}]"
            if r.get("nearest_ob_low") is not None
            else ""
        )
        fvg_str = (
            f"{r.get('nearest_fvg_direction') or ''} [{r.get('nearest_fvg_low')}~{r.get('nearest_fvg_high')}]"
            if r.get("nearest_fvg_low") is not None
            else ""
        )
        writer.writerow(
            [
                r.get("trade_date") or "",
                r.get("code") or "",
                r.get("name") or "",
                r.get("market_type") or "",
                r.get("period") or "",
                (r.get("event_type") or "").upper(),
                r.get("direction") or "",
                r.get("event_key") or "",
                r.get("event_key_label") or "",
                r.get("structure_bias_label") or r.get("structure_bias") or "",
                r.get("trend_label") or r.get("trend") or "",
                r.get("level") if r.get("level") is not None else "",
                r.get("level_date") or "",
                r.get("close") if r.get("close") is not None else "",
                r.get("excess_pct") if r.get("excess_pct") is not None else "",
                r.get("atr") if r.get("atr") is not None else "",
                r.get("active_ob_count") or 0,
                ob_str,
                r.get("open_fvg_count") or 0,
                fvg_str,
                r.get("price_adjust") or "",
                r.get("smc_summary") or "",
            ]
        )

    filename = f"smc_events_{trade_date or start_date or 'latest'}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _api_recompute_workers() -> int:
    """HTTP 重算默认单进程，避免 uvicorn worker 内再起 ProcessPool 导致 OOM→Nginx 502。

    定时采集仍可用 ``SMC_EVENTS_WORKERS``；此处仅读 ``SMC_EVENTS_API_WORKERS``（默认 1）。
    """
    raw = (os.getenv("SMC_EVENTS_API_WORKERS") or "1").strip()
    try:
        return max(1, int(raw))
    except ValueError:
        return 1


@router.post("/recompute")
def recompute_smc_events(
    body: SmcRecomputeRequest,
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    # 使用同步 def：全市场日算会阻塞数十秒；async + ProcessPool 易拖垮事件循环/触发 OOM。
    s = (body.start_date or "").strip()[:10] or None
    e = (body.end_date or "").strip()[:10] or None
    td = (body.trade_date or "").strip()[:10] or None
    codes = (
        [str(c).strip() for c in body.stock_codes if str(c).strip()]
        if body.stock_codes
        else None
    )
    mkt = str(body.market_type or "CN").strip().upper()
    prd = str(body.period or "daily").strip().lower()
    if mkt not in ("CN", "HK"):
        raise HTTPException(400, f"不支持的 market_type: {mkt}")
    if prd not in ("daily",):
        raise HTTPException(400, f"当前仅支持 period=daily，收到: {prd}")

    workers = _api_recompute_workers()
    try:
        if s and e:
            out = compute_smc_events_for_range(
                db,
                start_date=s,
                end_date=e,
                market_type=mkt,
                period=prd,
                stock_codes=codes,
                workers=workers,
                persist=True,
            )
        elif s and not e:
            out = compute_smc_events_for_range(
                db,
                start_date=s,
                end_date=td or s,
                market_type=mkt,
                period=prd,
                stock_codes=codes,
                workers=workers,
                persist=True,
            )
        else:
            out = compute_smc_events_for_date(
                db,
                trade_date=td or e,
                market_type=mkt,
                period=prd,
                stock_codes=codes,
                workers=workers,
                persist=True,
            )
    except Exception as exc:
        logger.exception("手动重算 SMC 结构事件失败")
        raise HTTPException(500, f"重算失败: {exc}") from exc

    if not out.get("ok"):
        raise HTTPException(400, out.get("error") or "SMC 重算失败")
    return {"success": True, "data": out}


@router.get("/{event_id}")
async def get_smc_event_by_id(
    event_id: int,
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    item = get_smc_event_detail(db, event_id)
    if not item:
        raise HTTPException(404, "事件记录不存在")
    return {"success": True, "data": item}
