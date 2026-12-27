# -*- coding: utf-8 -*-
"""管理端 API：月度 SMC 观察策略（全 A 股接近或进入月线看涨 OB/FVG）。"""

from __future__ import annotations

import csv
import io
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend_api.auth import get_current_admin
from backend_api.database import get_db
from backend_api.models import Admin
from backend_core.analysis.smc_events.monthly_zone_observer import (
    get_monthly_zone_scan_status,
    launch_monthly_zone_scan_async,
    scan_monthly_bullish_zones,
)
from backend_core.analysis.smc_events.monthly_zone_storage import (
    DEFAULT_NEAR_THRESHOLD_PCT,
    MAX_STORED_NEAR_PCT,
    export_monthly_zone_rows,
    get_monthly_zone_detail,
    list_available_observe_dates,
    query_monthly_zone_observations,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/admin/smc-monthly-observe",
    tags=["admin-smc-monthly-observe"],
)


def _require_admin(admin: Admin = Depends(get_current_admin)) -> Admin:
    return admin


class MonthlyZoneScanRequest(BaseModel):
    trade_date: Optional[str] = Field(
        None, description="扫描基准交易日 YYYY-MM-DD（留空默认最新 A 股行情日）"
    )
    scope: str = Field(
        "all",
        description="扫描范围：all（全A股）| watchlist（系统全部自选股）",
    )
    stock_codes: Optional[List[str]] = Field(
        None, description="可选：指定股票代码局部重算（优先级高于 scope）"
    )
    max_near_pct: float = Field(
        MAX_STORED_NEAR_PCT,
        ge=1.0,
        le=30.0,
        description="入库保存的最大接近距离百分比（默认 15%）",
    )
    sync: bool = Field(
        False,
        description="仅局部少量代码调试时建议 true；全市场默认 false 异步后台扫描",
    )


@router.get("")
async def list_monthly_zone_observations(
    trade_date: Optional[str] = Query(None, description="扫描日 YYYY-MM-DD，留空取最新"),
    scope: str = Query("all", description="数据范围：all（全A股）| watchlist（系统自选股）"),
    near_threshold_pct: float = Query(
        DEFAULT_NEAR_THRESHOLD_PCT,
        ge=0.0,
        le=MAX_STORED_NEAR_PCT,
        description="接近阈值（百分比，默认 5.0）",
    ),
    relation: Optional[str] = Query(None, description="inside | near"),
    match_type: Optional[str] = Query(
        None, description="resonance | ob | fvg | ob_only | fvg_only"
    ),
    only_overlap: bool = Query(False, description="仅看 OB 与 FVG 区间重叠"),
    exclude_st: bool = Query(True, description="默认排除 ST / 退市股"),
    exclude_trash: bool = Query(True, description="默认调用统一垃圾股排雷引擎筛除垃圾股"),
    code_or_name: Optional[str] = Query(None, description="代码或名称模糊匹配"),
    monthly_trend: Optional[str] = Query(None, description="月线趋势过滤"),
    sort_by: str = Query(
        "best_dist_pct",
        description="best_dist_pct | match_type | ob_dist_pct | fvg_dist_pct | close | code",
    ),
    sort_order: str = Query("asc", description="asc | desc"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    data = query_monthly_zone_observations(
        db,
        trade_date=trade_date,
        scope=scope,
        near_threshold_pct=near_threshold_pct,
        relation=relation,
        match_type=match_type,
        only_overlap=only_overlap,
        exclude_st=exclude_st,
        exclude_trash=exclude_trash,
        code_or_name=code_or_name,
        monthly_trend=monthly_trend,
        sort_by=sort_by,
        sort_order=sort_order,
        page=page,
        page_size=page_size,
    )
    return {"success": True, "data": data}


@router.get("/dates")
async def get_available_observe_dates(
    limit: int = Query(30, ge=1, le=120),
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    dates = list_available_observe_dates(db, limit=limit)
    return {"success": True, "data": dates}


@router.get("/scan-status")
async def get_scan_status(
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    return {"success": True, "data": get_monthly_zone_scan_status(db)}


@router.post("/scan")
async def trigger_monthly_zone_scan(
    body: MonthlyZoneScanRequest,
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    if body.sync:
        try:
            res = scan_monthly_bullish_zones(
                db,
                trade_date=body.trade_date,
                stock_codes=body.stock_codes,
                scope=body.scope,
                max_near_pct=body.max_near_pct,
                persist=True,
            )
            return {"success": True, "data": res}
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            logger.exception("同步扫描月线看涨 OB/FVG 失败")
            raise HTTPException(500, f"扫描失败: {exc}") from exc

    started, status = launch_monthly_zone_scan_async(
        trade_date=body.trade_date,
        stock_codes=body.stock_codes,
        scope=body.scope,
        max_near_pct=body.max_near_pct,
    )
    scope_desc = "系统自选股" if (not body.stock_codes and body.scope == "watchlist") else "全 A 股"
    return {
        "success": True,
        "started": started,
        "message": f"已启动{scope_desc}月线看涨 OB/FVG 扫描任务"
        if started
        else "已有扫描任务正在运行中，请稍候",
        "data": status,
    }


@router.get("/export")
async def export_monthly_zone_csv(
    trade_date: Optional[str] = Query(None),
    scope: str = Query("all"),
    near_threshold_pct: float = Query(
        DEFAULT_NEAR_THRESHOLD_PCT, ge=0.0, le=MAX_STORED_NEAR_PCT
    ),
    relation: Optional[str] = Query(None),
    match_type: Optional[str] = Query(None),
    only_overlap: bool = Query(False),
    exclude_st: bool = Query(True),
    exclude_trash: bool = Query(True),
    code_or_name: Optional[str] = Query(None),
    monthly_trend: Optional[str] = Query(None),
    sort_by: str = Query("best_dist_pct"),
    sort_order: str = Query("asc"),
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> StreamingResponse:
    rows = export_monthly_zone_rows(
        db,
        trade_date=trade_date,
        scope=scope,
        near_threshold_pct=near_threshold_pct,
        relation=relation,
        match_type=match_type,
        only_overlap=only_overlap,
        exclude_st=exclude_st,
        exclude_trash=exclude_trash,
        code_or_name=code_or_name,
        monthly_trend=monthly_trend,
        sort_by=sort_by,
        sort_order=sort_order,
    )

    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow(
        [
            "扫描日",
            "已收盘月末",
            "代码",
            "名称",
            "最新收盘价",
            "复权",
            "命中类型",
            "最佳位置",
            "最佳距上沿%",
            "区间重叠",
            "月线趋势",
            "OB位置",
            "OB距上沿%",
            "OB下沿",
            "OB上沿",
            "OB形成月",
            "OB放量确认",
            "FVG位置",
            "FVG距上沿%",
            "FVG下沿",
            "FVG上沿",
            "FVG状态",
            "FVG形成月",
            "最近月线事件",
            "最近事件月",
        ]
    )
    mt_labels = {"resonance": "OB+FVG共振", "ob": "看涨OB", "fvg": "看涨FVG"}
    rel_labels = {"inside": "已进入", "near": "接近"}
    for r in rows:
        writer.writerow(
            [
                r.get("trade_date") or "",
                r.get("closed_month_end") or "",
                r.get("code") or "",
                r.get("name") or "",
                r.get("close") if r.get("close") is not None else "",
                r.get("price_adjust") or "",
                mt_labels.get(r.get("match_type") or "", r.get("match_type") or ""),
                rel_labels.get(r.get("best_relation") or "", r.get("best_relation") or ""),
                r.get("best_dist_pct") if r.get("best_dist_pct") is not None else "",
                "是" if r.get("zones_overlap") else "否",
                r.get("monthly_trend_label") or r.get("monthly_trend") or "",
                rel_labels.get(r.get("ob_relation") or "", "") if r.get("has_ob") else "",
                r.get("ob_dist_pct") if r.get("has_ob") and r.get("ob_dist_pct") is not None else "",
                r.get("ob_low") if r.get("has_ob") and r.get("ob_low") is not None else "",
                r.get("ob_high") if r.get("has_ob") and r.get("ob_high") is not None else "",
                r.get("ob_bar_date") if r.get("has_ob") else "",
                "是" if r.get("has_ob") and r.get("ob_volume_confirmed") else "否",
                rel_labels.get(r.get("fvg_relation") or "", "") if r.get("has_fvg") else "",
                r.get("fvg_dist_pct") if r.get("has_fvg") and r.get("fvg_dist_pct") is not None else "",
                r.get("fvg_low") if r.get("has_fvg") and r.get("fvg_low") is not None else "",
                r.get("fvg_high") if r.get("has_fvg") and r.get("fvg_high") is not None else "",
                r.get("fvg_status") if r.get("has_fvg") else "",
                r.get("fvg_end_date") if r.get("has_fvg") else "",
                r.get("last_event_key") or "",
                r.get("last_event_date") or "",
            ]
        )

    filename = f"smc_monthly_observe_{(trade_date or 'latest')}.csv"
    return StreamingResponse(
        iter([buf.getvalue().encode("utf-8")]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{record_id}")
async def get_monthly_zone_observation_detail(
    record_id: int,
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    detail = get_monthly_zone_detail(db, record_id)
    if not detail:
        raise HTTPException(404, "未找到该观察记录")
    return {"success": True, "data": detail}
