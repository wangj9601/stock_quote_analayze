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
    FULL_HISTORY_MAX_CODES,
    compute_smc_events_for_date,
    compute_smc_events_for_full_history,
    compute_smc_events_for_range,
)
from backend_core.analysis.smc_events.context_tags import build_stock_smc_context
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


_ALLOWED_MARKET_TYPES = ("CN", "HK", "CN_IDX", "CN_IND", "CN_CON")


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
        None, description="可选：代码列表（个股/ts_code/board_code，随 market_type 解释）"
    )
    market_type: Optional[str] = Field(
        None, description="单类型：CN | HK | CN_IDX | CN_IND | CN_CON（兼容旧客户端）"
    )
    market_types: Optional[List[str]] = Field(
        None, description="多类型重算；优先于 market_type；默认 ['CN']"
    )
    period: str = Field("daily", description="daily | weekly | monthly")
    full_history: bool = Field(
        False,
        description="为 true 时忽略日期，以指定个股或指数的全部历史日线为计算基础",
    )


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
    trade_grade: bool = Query(
        False,
        description="仅交易级：默认 CHOCH+同向价区，排除 structure_shift_unconfirmed",
    ),
    min_abs_excess_pct: Optional[float] = Query(
        None, description="交易级破位超幅下限（百分点，默认 0.8）"
    ),
    include_bos_continuation: bool = Query(
        False, description="交易级是否纳入 BOS+同向OB（等级 C，默认关）"
    ),
    only_grade_s: bool = Query(
        False, description="仅交易级 S 级（扫单反转共振：前置同向 Sweep + CHOCH + OB）"
    ),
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
        trade_grade=trade_grade,
        min_abs_excess_pct=min_abs_excess_pct,
        include_bos_continuation=include_bos_continuation,
        only_grade_s=only_grade_s,
        market_type=market_type,
        period=period,
        sort_by=sort_by,
        sort_order=sort_order,
        page=page,
        page_size=page_size,
    )
    return {"success": True, "data": data}


@router.get("/context")
async def get_smc_stock_context(
    trade_date: str = Query(..., description="交易日 YYYY-MM-DD"),
    stock_codes: str = Query(..., description="逗号分隔个股代码"),
    period: str = Query("daily", description="周期 daily|weekly|monthly"),
    include_index: bool = Query(True, description="是否返回默认宽基事件"),
    include_industry: bool = Query(True, description="是否返回所属同花顺(88)行业板块事件"),
    include_concepts: bool = Query(False, description="是否返回所属概念板块事件（默认关）"),
    lookback_days: int = Query(5, ge=0, le=20, description="按交易/周期日历回退的滚动窗口数（0=仅当期）"),
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    codes = [c.strip() for c in str(stock_codes).replace("，", ",").split(",") if c.strip()]
    data = build_stock_smc_context(
        db,
        trade_date=trade_date[:10],
        stock_codes=codes,
        include_index=include_index,
        include_industry=include_industry,
        include_concepts=include_concepts,
        lookback_days=lookback_days,
        period=period,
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
    trade_grade: bool = Query(False, description="仅导出交易级事件"),
    min_abs_excess_pct: Optional[float] = Query(None),
    include_bos_continuation: bool = Query(False),
    only_grade_s: bool = Query(False, description="仅导出交易级 S 级（扫单反转共振）"),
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
        trade_grade=trade_grade,
        min_abs_excess_pct=min_abs_excess_pct,
        include_bos_continuation=include_bos_continuation,
        only_grade_s=only_grade_s,
        market_type=market_type,
        period=period,
        limit=10000,
    )

    buf = io.StringIO()
    buf.write("\ufeff")  # UTF-8 BOM for Excel
    writer = csv.writer(buf)
    headers = [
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
    if trade_grade:
        headers.extend(
            [
                "交易等级",
                "扫单共振",
                "前置扫单日",
                "前置扫单价",
                "交易方向",
                "价区类型",
                "价区下沿",
                "价区上沿",
                "交易提示",
            ]
        )
    writer.writerow(headers)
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
        row_out = [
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
        if trade_grade:
            row_out.extend(
                [
                    r.get("trade_grade") or "",
                    "是" if r.get("sweep_resonance") else "否",
                    r.get("prior_sweep_date") or "",
                    r.get("prior_sweep_pool_price") if r.get("prior_sweep_pool_price") is not None else "",
                    r.get("trade_side_label") or r.get("trade_side") or "",
                    r.get("trade_zone_kind") or "",
                    r.get("trade_zone_low") if r.get("trade_zone_low") is not None else "",
                    r.get("trade_zone_high") if r.get("trade_zone_high") is not None else "",
                    r.get("trade_hint") or "",
                ]
            )
        writer.writerow(row_out)

    filename = (
        f"smc_trade_grade_{trade_date or start_date or 'latest'}.csv"
        if trade_grade
        else f"smc_events_{trade_date or start_date or 'latest'}.csv"
    )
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
    prd = str(body.period or "daily").strip().lower()
    if prd not in ("daily", "weekly", "monthly"):
        raise HTTPException(400, f"仅支持 period=daily|weekly|monthly，收到: {prd}")

    raw_types: List[str] = []
    if body.market_types:
        raw_types = [str(x).strip().upper() for x in body.market_types if str(x).strip()]
    elif body.market_type:
        raw_types = [str(body.market_type).strip().upper()]
    else:
        raw_types = ["CN"]
    # 去重保序
    seen = set()
    market_types: List[str] = []
    for m in raw_types:
        if m in seen:
            continue
        seen.add(m)
        market_types.append(m)
    for mkt in market_types:
        if mkt not in _ALLOWED_MARKET_TYPES:
            raise HTTPException(400, f"不支持的 market_type: {mkt}")

    workers = _api_recompute_workers()
    full_history = bool(body.full_history)

    if full_history:
        if not codes:
            raise HTTPException(400, "全部历史补算需要指定个股或指数代码")
        if len(codes) > FULL_HISTORY_MAX_CODES:
            raise HTTPException(
                400, f"全部历史补算单次最多 {FULL_HISTORY_MAX_CODES} 个代码"
            )

    def _run_one(mkt: str) -> Dict[str, Any]:
        if full_history:
            return compute_smc_events_for_full_history(
                db,
                market_type=mkt,
                period=prd,
                stock_codes=codes,
                workers=workers,
                persist=True,
            )
        if s and e:
            return compute_smc_events_for_range(
                db,
                start_date=s,
                end_date=e,
                market_type=mkt,
                period=prd,
                stock_codes=codes,
                workers=workers,
                persist=True,
            )
        if s and not e:
            return compute_smc_events_for_range(
                db,
                start_date=s,
                end_date=td or s,
                market_type=mkt,
                period=prd,
                stock_codes=codes,
                workers=workers,
                persist=True,
            )
        return compute_smc_events_for_date(
            db,
            trade_date=td or e,
            market_type=mkt,
            period=prd,
            stock_codes=codes,
            workers=workers,
            persist=True,
        )

    try:
        if len(market_types) == 1:
            out = _run_one(market_types[0])
            if not out.get("ok"):
                raise HTTPException(400, out.get("error") or "SMC 重算失败")
            return {"success": True, "data": out}

        by_mkt: Dict[str, Any] = {}
        merged: Dict[str, Any] = {
            "ok": True,
            "market_types": market_types,
            "screened": 0,
            "hit_count": 0,
            "saved": 0,
            "deleted_stale": 0,
            "results_by_market": by_mkt,
        }
        if full_history:
            merged["basis"] = "full_history"
        failures: List[str] = []
        for mkt in market_types:
            one = _run_one(mkt)
            by_mkt[mkt] = one
            if not one.get("ok"):
                failures.append(str(one.get("error") or f"{mkt} 重算失败"))
                # 全部历史多类型时，某个类型没有这些代码的行情不算整单失败
                if not full_history:
                    merged["ok"] = False
                    merged["error"] = failures[-1]
            else:
                for k in (
                    "screened",
                    "hit_count",
                    "saved",
                    "deleted_stale",
                    "sweep_hit_count",
                    "sweep_saved",
                    "sweep_deleted_stale",
                ):
                    try:
                        merged[k] = int(merged.get(k) or 0) + int(one.get(k) or 0)
                    except (TypeError, ValueError):
                        pass
                if one.get("history_start"):
                    prev = merged.get("history_start")
                    merged["history_start"] = (
                        one["history_start"] if not prev else min(prev, one["history_start"])
                    )
                if one.get("history_end"):
                    prev_e = merged.get("history_end")
                    merged["history_end"] = (
                        one["history_end"] if not prev_e else max(prev_e, one["history_end"])
                    )
        if full_history:
            succeeded = [m for m, one in by_mkt.items() if one.get("ok")]
            if not succeeded:
                raise HTTPException(400, failures[0] if failures else "SMC 重算失败")
            if failures:
                merged["skipped_markets"] = failures
        elif not merged.get("ok"):
            raise HTTPException(400, merged.get("error") or "SMC 重算失败")
        return {"success": True, "data": merged}
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("手动重算 SMC 结构事件失败")
        raise HTTPException(500, f"重算失败: {exc}") from exc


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
