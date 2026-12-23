# -*- coding: utf-8 -*-
"""每日复盘 / 涨停池采集 API。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session
from urllib.parse import quote

from backend_api.database import get_db
from backend_core.analysis.smc_events.storage import query_smc_events
from backend_core.market_review.compute import (
    build_review_snapshot,
    get_review_snapshot,
    update_review_text,
)
from backend_core.market_review.render import render_markdown
from backend_core.market_review.pdf_export import (
    build_daily_review_pdf_bytes,
)
from backend_core.market_review.period import (
    build_period_snapshot,
    get_period_snapshot,
    update_period_text,
)
from backend_core.market_review.period_render import (
    build_period_review_pdf_bytes,
    period_title,
    render_period_markdown,
)
from backend_core.market_review.plan_verify import (
    backfill_recent_plans,
    get_daily_verification_for_trade_date,
    get_period_verification_summary,
    verify_daily_plan,
)
from backend_core.market_review.extras import (
    get_journal,
    get_sentiment_promo_and_lhb,
    save_journal,
)
from backend_core.market_review.events_external import get_events_and_external


class JournalBody(BaseModel):
    position_pct: Optional[float] = None
    mood_score: Optional[int] = None
    discipline: Optional[list] = None
    error_tags: Optional[list] = None
    reflection_md: Optional[str] = None

router = APIRouter(prefix="/api/market_review", tags=["market_review"])


def collect_zt_pool_em(*args, **kwargs):
    from backend_core.data_collectors.akshare.zt_pool_em import collect_zt_pool_em as _fn
    return _fn(*args, **kwargs)


class ReviewTextBody(BaseModel):
    viewpoint_md: Optional[str] = None
    advice_md: Optional[str] = None


def _norm_date(trade_date: Optional[str]) -> str:
    if not trade_date:
        return datetime.now().strftime("%Y-%m-%d")
    s = str(trade_date).strip().replace("/", "-")
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return s[:10]


@router.post("/zt_pool/collect")
async def api_collect_zt_pool(
    background_tasks: BackgroundTasks,
    trade_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    sync: bool = Query(False, description="true 则同步执行"),
):
    d = _norm_date(trade_date)
    if sync:
        result = collect_zt_pool_em(d)
        status = 200 if result.get("success") else 200  # 失败也 200，带 success=False
        return JSONResponse(result, status_code=status)
    background_tasks.add_task(collect_zt_pool_em, d)
    return {
        "success": True,
        "message": "涨停股池采集已在后台启动",
        "trade_date": d,
    }


@router.post("/compute")
async def api_compute_review(
    background_tasks: BackgroundTasks,
    trade_date: Optional[str] = Query(None),
    collect_zt: bool = Query(True, description="计算前是否先采涨停池"),
    export_md: bool = Query(True),
    sync: bool = Query(True, description="默认同步计算"),
    db: Session = Depends(get_db),
):
    d = _norm_date(trade_date)

    def _run():
        zt = collect_zt_pool_em(d) if collect_zt else None
        # 新 session，避免 background 里用请求 session
        from backend_core.database.db import SessionLocal

        session = SessionLocal()
        try:
            snap = build_review_snapshot(session, d, export_md=export_md)
            return {
                "success": True,
                "trade_date": d,
                "zt_pool": zt,
                "data": {
                    "limit_source": snap.get("limit_source"),
                    "season": snap.get("season"),
                    "hard_gates": snap.get("hard_gates"),
                    "vol_trillion": snap.get("vol_trillion"),
                    "cb_count": snap.get("cb_count"),
                    "height": snap.get("height"),
                    "lo_value": snap.get("lo_value"),
                    "hi_value": snap.get("hi_value"),
                    "sp_value": snap.get("sp_value"),
                    "export_path": snap.get("export_path"),
                },
            }
        finally:
            session.close()

    if sync:
        try:
            if collect_zt:
                zt = collect_zt_pool_em(d)
            else:
                zt = None
            snap = build_review_snapshot(db, d, export_md=export_md)
            return {
                "success": True,
                "trade_date": d,
                "zt_pool": zt,
                "data": snap,
            }
        except Exception as e:
            return JSONResponse(
                {"success": False, "message": f"复盘计算失败: {e}"}, status_code=500
            )

    background_tasks.add_task(_run)
    return {"success": True, "message": "每日复盘计算已在后台启动", "trade_date": d}


@router.get("/daily")
async def api_get_daily(
    trade_date: Optional[str] = Query(None),
    fallback_latest: bool = Query(
        True, description="当指定日期无快照时，是否回退到不晚于该日的最近快照"
    ),
    db: Session = Depends(get_db),
):
    d = _norm_date(trade_date)
    snap = get_review_snapshot(db, d)
    if not snap and fallback_latest:
        row = db.execute(
            text(
                """
            SELECT trade_date
            FROM market_daily_review
            WHERE trade_date <= :d
            ORDER BY trade_date DESC
            LIMIT 1
            """
            ),
            {"d": d},
        ).first()
        if row and row[0]:
            resolved = str(row[0])[:10]
            snap = get_review_snapshot(db, resolved)
            if snap:
                return {
                    "success": True,
                    "data": snap,
                    "requested_trade_date": d,
                    "resolved_trade_date": resolved,
                    "fallback_used": resolved != d,
                }
    if not snap:
        return JSONResponse(
            {"success": False, "message": f"无 {d} 的复盘快照，请先 compute"},
            status_code=404,
        )
    return {
        "success": True,
        "data": snap,
        "requested_trade_date": d,
        "resolved_trade_date": d,
        "fallback_used": False,
    }


@router.get("/smc-trade-grade")
async def api_smc_trade_grade(
    trade_date: Optional[str] = Query(None, description="交易日 YYYY-MM-DD"),
    include_bos_continuation: bool = Query(
        False, description="是否纳入 BOS+同向OB（等级 C，默认关）"
    ),
    exclude_st: bool = Query(True, description="排除名称含 ST / 退"),
    market_type: str = Query("CN"),
    period: str = Query("daily"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """复盘页交易级 SMC 列表：CHOCH+同向价区，默认不含 BOS 延续。"""
    d = _norm_date(trade_date)
    data = query_smc_events(
        db,
        trade_date=d,
        exclude_st=exclude_st,
        trade_grade=True,
        include_bos_continuation=include_bos_continuation,
        market_type=str(market_type or "CN").strip().upper() or "CN",
        period=str(period or "daily").strip().lower() or "daily",
        sort_by="excess_pct",
        sort_order="desc",
        page=page,
        page_size=page_size,
    )
    return {"success": True, "data": data, "trade_date": d}


@router.put("/daily")
async def api_put_daily(
    body: ReviewTextBody,
    trade_date: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    d = _norm_date(trade_date)
    if body.viewpoint_md is None and body.advice_md is None:
        return JSONResponse(
            {"success": False, "message": "请提供 viewpoint_md 或 advice_md"},
            status_code=400,
        )
    snap = update_review_text(
        db, d, viewpoint_md=body.viewpoint_md, advice_md=body.advice_md
    )
    if not snap:
        return JSONResponse(
            {"success": False, "message": f"无 {d} 快照"}, status_code=404
        )
    return {"success": True, "data": snap}


@router.get("/export.md")
async def api_export_md(
    trade_date: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    """下载 Markdown 到浏览器默认下载目录，不写入工程目录。"""
    d = _norm_date(trade_date)
    snap = get_review_snapshot(db, d)
    if not snap:
        return JSONResponse(
            {"success": False, "message": f"无 {d} 快照"}, status_code=404
        )
    md = render_markdown(snap)
    fname, ascii_name = _review_download_names(d, "md")
    return PlainTextResponse(
        md,
        media_type="text/markdown; charset=utf-8",
        headers=_attachment_headers(fname, ascii_name),
    )


@router.get("/export.pdf")
async def api_export_pdf(
    trade_date: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    """下载 PDF 到浏览器默认下载目录，不写入工程目录。"""
    d = _norm_date(trade_date)
    snap = get_review_snapshot(db, d)
    if not snap:
        return JSONResponse(
            {"success": False, "message": f"无 {d} 快照"}, status_code=404
        )
    try:
        pdf_bytes = build_daily_review_pdf_bytes(snap)
    except Exception as e:
        return JSONResponse(
            {"success": False, "message": f"PDF 导出失败: {e}"}, status_code=500
        )

    fname, ascii_name = _review_download_names(d, "pdf")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers=_attachment_headers(fname, ascii_name),
    )


def _review_download_names(trade_date: str, ext: str) -> tuple:
    parts = trade_date.split("-")
    if len(parts) == 3:
        fname = f"{parts[0]}年{parts[1]}月{parts[2]}日 股市复盘报告.{ext}"
    else:
        fname = f"{trade_date} 股市复盘报告.{ext}"
    return fname, f"daily_review_{trade_date}.{ext}"


def _norm_kind(kind: Optional[str]) -> str:
    return "month" if str(kind or "").strip().lower() == "month" else "week"


@router.get("/period")
async def api_get_period(
    type: str = Query("week", description="week 或 month"),
    date: Optional[str] = Query(None, description="区间内任一日期 YYYY-MM-DD"),
    db: Session = Depends(get_db),
):
    kind = _norm_kind(type)
    anchor = _norm_date(date)
    snap = get_period_snapshot(db, kind, anchor)
    if not snap:
        label = "月" if kind == "month" else "周"
        return JSONResponse(
            {"success": False, "message": f"无该{label}复盘，请先重算"},
            status_code=404,
        )
    return {"success": True, "data": snap}


@router.post("/period")
async def api_compute_period(
    type: str = Query("week"),
    date: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    kind = _norm_kind(type)
    anchor = _norm_date(date)
    try:
        snap = build_period_snapshot(db, kind, anchor)
    except Exception as e:
        return JSONResponse(
            {"success": False, "message": f"复盘计算失败: {e}"},
            status_code=500,
        )
    return {"success": True, "data": snap}


@router.put("/period")
async def api_put_period(
    body: ReviewTextBody,
    type: str = Query("week"),
    date: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    kind = _norm_kind(type)
    anchor = _norm_date(date)
    if body.viewpoint_md is None and body.advice_md is None:
        return JSONResponse(
            {"success": False, "message": "请提供 viewpoint_md 或 advice_md"},
            status_code=400,
        )
    snap = update_period_text(
        db,
        kind,
        anchor,
        viewpoint_md=body.viewpoint_md,
        advice_md=body.advice_md,
    )
    if not snap:
        label = "月" if kind == "month" else "周"
        return JSONResponse(
            {"success": False, "message": f"无该{label}复盘，请先重算"},
            status_code=404,
        )
    return {"success": True, "data": snap}


@router.get("/period/export.md")
async def api_export_period_md(
    type: str = Query("week"),
    date: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    kind = _norm_kind(type)
    anchor = _norm_date(date)
    snap = get_period_snapshot(db, kind, anchor)
    if not snap:
        return JSONResponse(
            {"success": False, "message": "无该区间快照，请先重算"},
            status_code=404,
        )
    md = render_period_markdown(snap)
    fname = f"{period_title(snap)}.md"
    ascii_name = f"period_review_{snap.get('period_key') or anchor}.md"
    return PlainTextResponse(
        md,
        media_type="text/markdown; charset=utf-8",
        headers=_attachment_headers(fname, ascii_name),
    )


@router.get("/period/export.pdf")
async def api_export_period_pdf(
    type: str = Query("week"),
    date: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    kind = _norm_kind(type)
    anchor = _norm_date(date)
    snap = get_period_snapshot(db, kind, anchor)
    if not snap:
        return JSONResponse(
            {"success": False, "message": "无该区间快照，请先重算"},
            status_code=404,
        )
    try:
        pdf_bytes = build_period_review_pdf_bytes(snap)
    except Exception as e:
        return JSONResponse(
            {"success": False, "message": f"PDF 导出失败: {e}"},
            status_code=500,
        )
    fname = f"{period_title(snap)}.pdf"
    ascii_name = f"period_review_{snap.get('period_key') or anchor}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers=_attachment_headers(fname, ascii_name),
    )


def _attachment_headers(fname: str, ascii_name: str) -> dict:
    return {
        "Content-Disposition": (
            f"attachment; filename=\"{ascii_name}\"; "
            f"filename*=UTF-8''{quote(fname)}"
        ),
    }


@router.get("/plan_verify/daily")
async def api_plan_verify_daily(
    trade_date: Optional[str] = Query(None, description="当前复盘交易日 YYYY-MM-DD"),
    db: Session = Depends(get_db),
):
    """查询上一交易日预案在 trade_date 当日的验证结果及 T+3/T+5 追踪。"""
    d = _norm_date(trade_date)
    try:
        data = get_daily_verification_for_trade_date(db, d)
        return {"success": True, "data": data}
    except Exception as e:
        return JSONResponse(
            {"success": False, "message": f"预案验证查询失败: {e}"},
            status_code=500,
        )


@router.post("/plan_verify/recompute")
async def api_plan_verify_recompute(
    plan_date: Optional[str] = Query(None, description="指定验证的计划日 YYYY-MM-DD"),
    days: Optional[int] = Query(None, ge=1, le=120, description="批量回补最近 N 个交易日"),
    db: Session = Depends(get_db),
):
    """重算指定日期或回补最近 N 个交易日的预案验证。"""
    try:
        if days is not None:
            res = backfill_recent_plans(db, days=days)
            return {"success": True, "data": res}
        d = _norm_date(plan_date)
        res = verify_daily_plan(db, d)
        return {"success": True, "data": res}
    except Exception as e:
        return JSONResponse(
            {"success": False, "message": f"预案验证重算失败: {e}"},
            status_code=500,
        )


@router.get("/plan_verify/period")
async def api_plan_verify_period(
    type: str = Query("week", description="week 或 month"),
    date: Optional[str] = Query(None, description="区间内任一日期 YYYY-MM-DD"),
    db: Session = Depends(get_db),
):
    """汇总周期内日预案验证（按分组与情绪季节）及上一期周期计划验证。"""
    kind = _norm_kind(type)
    anchor = _norm_date(date)
    try:
        data = get_period_verification_summary(db, kind, anchor)
        return {"success": True, "data": data}
    except Exception as e:
        return JSONResponse(
            {"success": False, "message": f"周期预案验证查询失败: {e}"},
            status_code=500,
        )


@router.get("/extras/daily")
async def api_review_extras_daily(
    trade_date: Optional[str] = Query(None, description="交易日 YYYY-MM-DD"),
    db: Session = Depends(get_db),
):
    """封板稳固率、连板晋级率（几进几）及龙虎榜/游资摘要。"""
    d = _norm_date(trade_date)
    try:
        return {"success": True, "data": get_sentiment_promo_and_lhb(db, d)}
    except Exception as e:
        return JSONResponse(
            {"success": False, "message": f"复盘增强数据查询失败: {e}"},
            status_code=500,
        )


@router.get("/journal/daily")
async def api_review_journal_get(
    trade_date: Optional[str] = Query(None, description="交易日 YYYY-MM-DD"),
    db: Session = Depends(get_db),
):
    """获取当日个人复盘日志与 formal_trades 交割汇总。"""
    d = _norm_date(trade_date)
    try:
        return {"success": True, "data": get_journal(db, d)}
    except Exception as e:
        return JSONResponse(
            {"success": False, "message": f"个人复盘日志查询失败: {e}"},
            status_code=500,
        )


@router.put("/journal/daily")
async def api_review_journal_put(
    body: JournalBody,
    trade_date: Optional[str] = Query(None, description="交易日 YYYY-MM-DD"),
    db: Session = Depends(get_db),
):
    """保存当日个人复盘日志。"""
    d = _norm_date(trade_date)
    try:
        data = save_journal(
            db,
            d,
            position_pct=body.position_pct,
            mood_score=body.mood_score,
            discipline=body.discipline,
            error_tags=body.error_tags,
            reflection_md=body.reflection_md,
        )
        return {"success": True, "data": data}
    except Exception as e:
        return JSONResponse(
            {"success": False, "message": f"个人复盘日志保存失败: {e}"},
            status_code=500,
        )


@router.get("/events/daily")
async def api_review_events_daily(
    trade_date: Optional[str] = Query(None, description="交易日 YYYY-MM-DD"),
    horizon_days: int = Query(7, ge=1, le=30, description="向后查看的事件天数"),
    restricted_limit: int = Query(500, ge=1, le=2000, description="限售解禁最大返回条数"),
    db: Session = Depends(get_db),
):
    """查询未来 N 日事件日历（解禁/IPO）及外部变量（外汇/期货/港股指数）。"""
    d = _norm_date(trade_date)
    try:
        return {
            "success": True,
            "data": get_events_and_external(
                db, d, horizon_days=horizon_days, restricted_limit=restricted_limit
            ),
        }
    except Exception as e:
        return JSONResponse(
            {"success": False, "message": f"事件日历与外部变量查询失败: {e}"},
            status_code=500,
        )


@router.post("/events/collect")
async def api_review_events_collect(
    background_tasks: BackgroundTasks,
    trade_date: Optional[str] = Query(None, description="交易日 YYYY-MM-DD"),
    include_futures: bool = Query(False, description="是否同时采集全球期货（耗时较长，默认后台执行）"),
):
    """触发采集限售解禁、新股 IPO、外汇及可选的全球期货快照。"""
    from backend_core.data_collectors.akshare.review_events_external import (
        collect_all_review_events,
    )

    d = _norm_date(trade_date)
    if include_futures:
        background_tasks.add_task(collect_all_review_events, d, True)
        return {
            "success": True,
            "message": "事件日历与全球期货采集已在后台启动（约需 1-2 分钟）",
            "trade_date": d,
        }
    try:
        res = collect_all_review_events(d, include_futures=False)
        return {"success": True, "data": res}
    except Exception as e:
        return JSONResponse(
            {"success": False, "message": f"事件日历采集失败: {e}"},
            status_code=500,
        )
