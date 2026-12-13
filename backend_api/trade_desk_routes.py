# -*- coding: utf-8 -*-
"""交易决策台 API：/api/stock/trade-desk/*（不做自动下单）。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend_api.auth import get_current_user
from backend_api.database import get_db
from backend_api.models import User
from backend_api import trade_desk_service as svc

router = APIRouter(prefix="/api/stock/trade-desk", tags=["trade-desk"])


class CashBody(BaseModel):
    cash_amount: float = Field(..., ge=0)
    notes: Optional[str] = None


class SettingsBody(BaseModel):
    max_position_pct: Optional[float] = Field(None, gt=0, le=1)
    max_open_positions: Optional[int] = Field(None, ge=1, le=100)
    max_industry_pct: Optional[float] = Field(None, gt=0, le=1)
    daily_loss_alert_pct: Optional[float] = Field(None, gt=0, le=1)
    shares_per_lot: Optional[int] = Field(None, ge=1, le=1000)
    filter_smc_grades: Optional[List[str]] = None
    filter_smc_sides: Optional[List[str]] = None
    filter_smc_max: Optional[int] = Field(None, ge=1, le=100)
    filter_min_abs_excess_pct: Optional[float] = Field(None, ge=0)
    filter_require_reinforce: Optional[bool] = None
    filter_include_orphan_observe: Optional[bool] = None
    filter_include_orphan_startup: Optional[bool] = None
    filter_startup_stances: Optional[List[str]] = None


class ConfirmBody(BaseModel):
    note: Optional[str] = None
    force: bool = False


class FillBody(BaseModel):
    fill_price: float = Field(..., gt=0)
    fill_lots: int = Field(..., ge=0)
    fill_note: Optional[str] = None


@router.get("/workbench")
def get_workbench(
    trade_date: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    d = svc._as_date(trade_date)
    return {"success": True, "data": svc.workbench(db, int(user.id), d)}


@router.get("/portfolio")
def get_portfolio(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    return {"success": True, "data": svc.portfolio_snapshot(db, int(user.id))}


@router.get("/cash")
def api_get_cash(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    return {"success": True, "data": svc.get_cash(db, int(user.id))}


@router.put("/cash")
def api_put_cash(
    body: CashBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    data = svc.save_cash(db, int(user.id), body.cash_amount, body.notes)
    return {"success": True, "data": data}


@router.get("/settings")
def api_get_settings(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    return {"success": True, "data": svc.get_settings(db, int(user.id))}


@router.put("/settings")
def api_put_settings(
    body: SettingsBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    data = svc.save_settings(db, int(user.id), patch)
    return {"success": True, "data": data}


@router.get("/checklist")
def api_get_checklist(
    trade_date: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    d = svc._as_date(trade_date)
    data = svc.get_checklist(db, int(user.id), d)
    if not data:
        return {"success": True, "data": None, "message": "当日尚无清单，请先刷新生成"}
    return {"success": True, "data": data}


@router.post("/checklist/refresh")
def api_refresh_checklist(
    trade_date: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    d = svc._as_date(trade_date)
    data = svc.build_or_refresh_checklist(db, int(user.id), d, refresh=True)
    return {"success": True, "data": data}


@router.post("/checklist/items/{item_id}/confirm")
def api_confirm_item(
    item_id: int,
    body: ConfirmBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        data = svc.confirm_item(
            db, int(user.id), item_id, note=body.note, force=body.force
        )
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"success": True, "data": data}


@router.post("/checklist/items/{item_id}/ordered")
def api_mark_ordered(
    item_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        data = svc.mark_ordered(db, int(user.id), item_id)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"success": True, "data": data}


@router.post("/checklist/items/{item_id}/fill")
def api_fill_item(
    item_id: int,
    body: FillBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        data = svc.fill_item(
            db,
            int(user.id),
            item_id,
            fill_price=body.fill_price,
            fill_lots=body.fill_lots,
            fill_note=body.fill_note,
        )
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"success": True, "data": data}


@router.get("/checklist/export.md")
def api_export_md(
    trade_date: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    d = svc._as_date(trade_date)
    md = svc.export_markdown(db, int(user.id), d)
    return PlainTextResponse(
        md,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="trade_desk_{d.isoformat()}.md"'
        },
    )


@router.post("/alerts/run")
def api_run_alerts(
    trade_date: Optional[str] = Query(None),
    push: bool = Query(False, description="是否尝试企微/邮件推送"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    d = svc._as_date(trade_date)
    data = svc.run_alerts(db, int(user.id), d)
    # 推送复用用户既有推送配置任务流；此处仅生成提醒并记审计。
    # push=true 时尝试触发该用户常规推送管道（若无配置则返回提示）。
    pushed = False
    push_error = None
    if push and data.get("alerts"):
        try:
            from backend_api.services.push_service import PushService

            result = PushService().push_to_user(
                user_id=int(user.id),
                push_time="manual_trade_desk",
                db_session=db,
                force=True,
            )
            pushed = bool(getattr(result, "success", False))
            if not pushed:
                push_error = getattr(result, "error_message", None) or "推送未成功（请检查推送配置）"
        except Exception as exc:
            push_error = str(exc)
    data["pushed"] = pushed
    data["push_error"] = push_error
    data["alert_preview"] = "\n".join(
        f"- [{a.get('level')}] {a.get('text')}" for a in (data.get("alerts") or [])[:20]
    )
    return {"success": True, "data": data}


@router.get("/audit")
def api_audit(
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    return {"success": True, "data": {"items": svc.list_audit(db, int(user.id), limit=limit)}}


@router.get("/hard-rules")
def api_hard_rules(
    _user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    return {"success": True, "data": {"items": svc.HARD_RULES_CATALOG}}
