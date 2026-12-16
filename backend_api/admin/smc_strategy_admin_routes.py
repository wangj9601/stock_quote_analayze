# -*- coding: utf-8 -*-
"""SMC 独立策略管理端 API（参数版本 + 信号预计算 + 区间刷新 + 三模式回测 + 导出）。"""

from __future__ import annotations

import logging
import threading
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend_api.auth import get_current_admin
from backend_api.database import get_db
from backend_api.models import Admin, SMCSignalTrace
from backend_core.strategies.smc.backtest_storage import SMCBacktestStorage
from backend_core.strategies.smc.backtest_worker import (
    launch_backtest_task_async,
    request_cancel_task,
)
from backend_core.strategies.smc.config import SMC_TRACE_SCANNED_MARKER, SMCConfigManager
from backend_core.strategies.smc.data_loader import SMCDataLoader
from backend_core.strategies.smc.scheduled_precompute import (
    begin_smc_trace_refresh_status,
    get_smc_trace_refresh_status,
    list_precompute_config_ids,
    run_smc_precompute_for_config,
    run_smc_trace_refresh_range,
)
from backend_core.strategies.smc.signal_storage import (
    is_date_scanned,
    load_traces,
    purge_trace_range,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/smc-strategy", tags=["SMC Strategy Admin"])


def _require_admin(admin: Admin = Depends(get_current_admin)) -> Admin:
    return admin


class StrategyConfigCreateBody(BaseModel):
    name: str = Field(..., description="版本名称")
    config_params: Optional[Dict[str, Any]] = None
    version_label: Optional[str] = None
    description: Optional[str] = None
    is_active: bool = True
    is_default: bool = False
    precompute_enabled: bool = False
    created_by: Optional[str] = None


class StrategyConfigUpdateBody(BaseModel):
    name: Optional[str] = None
    config_params: Optional[Dict[str, Any]] = None
    version_label: Optional[str] = None
    description: Optional[str] = None
    is_active: Optional[bool] = None
    is_default: Optional[bool] = None
    precompute_enabled: Optional[bool] = None


class TracePurgeBody(BaseModel):
    config_id: int
    start_date: Optional[str] = None
    end_date: Optional[str] = None


class TraceRefreshRangeBody(BaseModel):
    config_id: int
    start_date: str
    end_date: str
    purge_first: bool = True


class BacktestCreateBody(BaseModel):
    start_date: str
    end_date: str
    task_name: Optional[str] = None
    strategy_config_id: Optional[int] = None
    config_override: Optional[Dict[str, Any]] = None
    exit_mode: str = Field("structure_exit", description="hit_rate | risk_exit | structure_exit")
    target_pct: float = 0.10
    horizon_days: int = 20
    min_score: Optional[float] = None
    use_trace: bool = True
    entry_price_mode: str = "signal_close"
    market_type: str = "CN"
    stock_codes: Optional[List[str]] = None
    cn_board_segments: Optional[List[str]] = None
    signal_types: Optional[List[str]] = None
    compare_hit_rate: bool = False


# ---------------- 参数版本 CRUD ----------------


@router.get("/default-params")
def get_smc_default_params(_admin: Admin = Depends(_require_admin)) -> Dict[str, Any]:
    return {"success": True, "data": SMCConfigManager().get_default_config()}


@router.get("/strategy-configs")
def list_smc_strategy_configs(
    active_only: bool = Query(False),
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    cm = SMCConfigManager()
    cm.ensure_default_config(db)
    rows = cm.list_configs(db, active_only=active_only)
    return {"success": True, "data": [cm.row_to_dict(r) for r in rows]}


@router.get("/strategy-configs/{config_id}")
def get_smc_strategy_config(
    config_id: int,
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    cm = SMCConfigManager()
    row = cm.get_config_row(db, config_id)
    if row is None:
        raise HTTPException(status_code=404, detail="SMC 参数版本不存在")
    return {"success": True, "data": cm.row_to_dict(row)}


@router.post("/strategy-configs")
def create_smc_strategy_config(
    body: StrategyConfigCreateBody,
    db: Session = Depends(get_db),
    admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    cm = SMCConfigManager()
    try:
        row = cm.create_config(
            db,
            name=body.name,
            config_params=body.config_params,
            version_label=body.version_label,
            description=body.description,
            is_active=body.is_active,
            is_default=body.is_default,
            precompute_enabled=body.precompute_enabled,
            created_by=body.created_by or getattr(admin, "username", None),
        )
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"创建参数版本失败: {exc}")
    return {"success": True, "data": cm.row_to_dict(row)}


@router.put("/strategy-configs/{config_id}")
def update_smc_strategy_config(
    config_id: int,
    body: StrategyConfigUpdateBody,
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    cm = SMCConfigManager()
    row = cm.update_config(
        db,
        config_id,
        name=body.name,
        config_params=body.config_params,
        version_label=body.version_label,
        description=body.description,
        is_active=body.is_active,
        is_default=body.is_default,
        precompute_enabled=body.precompute_enabled,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="SMC 参数版本不存在")
    return {"success": True, "data": cm.row_to_dict(row)}


@router.delete("/strategy-configs/{config_id}")
def delete_smc_strategy_config(
    config_id: int,
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    cm = SMCConfigManager()
    ok = cm.delete_config(db, config_id)
    if not ok:
        raise HTTPException(status_code=404, detail="SMC 参数版本不存在")
    return {"success": True, "deleted": True}


# ---------------- 信号结果查询 ----------------


@router.get("/signals")
def list_smc_strategy_signals(
    trade_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    date: Optional[str] = Query(None, description="兼容别名"),
    config_id: Optional[int] = Query(None),
    signal_type: Optional[str] = Query(None),
    entry_only: bool = Query(False),
    min_score: Optional[float] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    cm = SMCConfigManager()
    cfg_row = (
        cm.get_config_row(db, int(config_id))
        if config_id is not None
        else cm.ensure_default_config(db)
    )
    if cfg_row is None:
        raise HTTPException(status_code=404, detail="SMC 参数版本不存在")

    td = str(trade_date or date or "")[:10]
    if not td:
        latest = (
            db.query(func.max(SMCSignalTrace.trade_date))
            .filter(SMCSignalTrace.config_id == int(cfg_row.id))
            .scalar()
        )
        td = latest.isoformat() if latest else (SMCDataLoader().latest_trade_date(db) or "")

    items_all = (
        load_traces(
            db,
            trade_date=td,
            config_id=int(cfg_row.id),
            entry_only=entry_only,
            signal_type=signal_type,
            min_score=min_score,
        )
        if td
        else []
    )
    total = len(items_all)
    start = (page - 1) * page_size
    page_items = items_all[start : start + page_size]
    scanned = is_date_scanned(db, trade_date=td, config_id=int(cfg_row.id)) if td else False
    return {
        "success": True,
        "data": {
            "items": page_items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "trade_date": td or None,
            "config_id": int(cfg_row.id),
            "scanned": scanned,
        },
    }


# ---------------- 预计算与 Trace 管理 ----------------


@router.post("/precompute/run")
def run_smc_precompute(
    date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    config_id: Optional[int] = Query(None),
    market: str = Query("CN"),
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    cids = [int(config_id)] if config_id is not None else list_precompute_config_ids(db)

    def _job() -> None:
        for cid in cids:
            try:
                run_smc_precompute_for_config(cid, trade_date=date, market_type=market)
            except Exception:
                logger.exception("SMC 手动预计算失败 config_id=%s", cid)

    threading.Thread(target=_job, daemon=True, name="smc-precompute-manual").start()
    return {
        "success": True,
        "message": f"已启动 SMC 策略预计算（版本 {cids}，日期 {date or '最新交易日'}）",
        "config_ids": cids,
    }


@router.get("/trace/stats")
def get_smc_trace_stats(
    config_id: int = Query(...),
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    total = (
        db.query(func.count(SMCSignalTrace.id))
        .filter(
            SMCSignalTrace.config_id == int(config_id),
            SMCSignalTrace.code != SMC_TRACE_SCANNED_MARKER,
        )
        .scalar()
        or 0
    )
    min_d, max_d = (
        db.query(func.min(SMCSignalTrace.trade_date), func.max(SMCSignalTrace.trade_date))
        .filter(SMCSignalTrace.config_id == int(config_id))
        .first()
        or (None, None)
    )
    return {
        "success": True,
        "data": {
            "config_id": int(config_id),
            "total_rows": int(total),
            "min_date": min_d.isoformat() if min_d else None,
            "max_date": max_d.isoformat() if max_d else None,
        },
    }


@router.post("/trace/purge")
def purge_smc_trace(
    body: TracePurgeBody,
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    if body.start_date and body.end_date:
        deleted = purge_trace_range(
            db,
            config_id=body.config_id,
            start_date=body.start_date,
            end_date=body.end_date,
        )
    else:
        deleted = (
            db.query(SMCSignalTrace)
            .filter(SMCSignalTrace.config_id == int(body.config_id))
            .delete(synchronize_session=False)
        )
        db.commit()
    return {
        "success": True,
        "config_id": int(body.config_id),
        "deleted_rows": int(deleted or 0),
        "message": f"已清理 {int(deleted or 0)} 条 SMC 信号缓存",
    }


@router.post("/trace/refresh-range")
def refresh_smc_trace_range(
    body: TraceRefreshRangeBody,
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    cur = get_smc_trace_refresh_status(body.config_id)
    if cur and cur.get("status") == "running":
        return {
            "success": True,
            "already_running": True,
            "message": "该参数版本已有区间补算任务正在运行",
            "status": cur,
        }
    st = begin_smc_trace_refresh_status(
        body.config_id,
        start_date=body.start_date[:10],
        end_date=body.end_date[:10],
    )

    def _job() -> None:
        try:
            run_smc_trace_refresh_range(
                body.config_id,
                start_date=body.start_date[:10],
                end_date=body.end_date[:10],
                purge_first=bool(body.purge_first),
            )
        except Exception as exc:
            logger.exception("SMC 区间补算失败 config_id=%s", body.config_id)
            from backend_core.strategies.smc.scheduled_precompute import _update_refresh_status

            _update_refresh_status(body.config_id, status="failed", error=str(exc), message=f"失败: {exc}")

    threading.Thread(target=_job, daemon=True, name=f"smc-refresh-{body.config_id}").start()
    return {
        "success": True,
        "message": f"已启动 SMC 区间补算 {body.start_date[:10]} ~ {body.end_date[:10]}",
        "config_id": body.config_id,
        "start_date": body.start_date[:10],
        "end_date": body.end_date[:10],
        "purge_first": body.purge_first,
        "status": st,
    }


@router.get("/trace/refresh-range/status")
def get_smc_refresh_status(
    config_id: int = Query(...),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    st = get_smc_trace_refresh_status(config_id)
    return {
        "success": True,
        "data": st or {"config_id": int(config_id), "status": "idle", "progress": 0},
    }


# ---------------- 回测全生命周期 API ----------------


@router.post("/backtests")
def create_smc_backtest(
    body: BacktestCreateBody,
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    storage = SMCBacktestStorage()
    cfg = body.model_dump()
    name = body.task_name or f"SMC回测 {body.start_date}~{body.end_date} ({body.exit_mode})"
    tid = storage.create_task(db, name=name, config=cfg)
    launch_backtest_task_async(tid, cfg)
    return {"success": True, "task_id": tid, "data": storage.get_task(db, tid)}


@router.get("/backtests")
def list_smc_backtests(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    status: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    res = SMCBacktestStorage().list_tasks(db, status=status, limit=limit, offset=offset)
    return {"success": True, "data": res["items"], "total": res["total"]}


@router.get("/backtests/{task_id}")
def get_smc_backtest(
    task_id: str,
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    task = SMCBacktestStorage().get_task(db, task_id, include_logs=True)
    if task is None:
        raise HTTPException(status_code=404, detail="SMC 回测任务不存在")
    return {"success": True, "data": task}


@router.get("/backtests/{task_id}/trades")
def list_smc_backtest_trades(
    task_id: str,
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    res = SMCBacktestStorage().list_trades(db, task_id, limit=limit, offset=offset)
    return {"success": True, "data": res["items"], "total": res["total"]}


@router.get("/backtests/{task_id}/logs")
def get_smc_backtest_logs(
    task_id: str,
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    task = SMCBacktestStorage().get_task(db, task_id, include_logs=True)
    if task is None:
        raise HTTPException(status_code=404, detail="SMC 回测任务不存在")
    return {"success": True, "data": {"logs": task.get("logs") or []}}


@router.post("/backtests/{task_id}/cancel")
def cancel_smc_backtest(
    task_id: str,
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    request_cancel_task(task_id)
    return {"success": True, "message": "已发送取消请求"}


@router.post("/backtests/{task_id}/delete")
def delete_smc_backtest(
    task_id: str,
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
) -> Dict[str, Any]:
    ok = SMCBacktestStorage().delete_task(db, task_id)
    if not ok:
        raise HTTPException(status_code=404, detail="SMC 回测任务不存在")
    return {"success": True, "deleted": True}


@router.get("/backtests/{task_id}/export")
def export_smc_backtest_csv(
    task_id: str,
    db: Session = Depends(get_db),
    _admin: Admin = Depends(_require_admin),
):
    data = SMCBacktestStorage().get_csv_bytes(db, task_id)
    if not data:
        raise HTTPException(status_code=404, detail="该回测任务暂无可导出的明细 CSV")
    return Response(
        content=data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="smc_backtest_{task_id}.csv"'},
    )
