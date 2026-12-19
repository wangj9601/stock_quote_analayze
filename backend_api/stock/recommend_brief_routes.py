"""前台：策略推荐简报 API。"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend_api.auth_routes import get_current_user
from backend_api.database import get_db
from backend_api.models import User
from backend_api.permissions import require_permission

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/recommend", tags=["策略推荐"])


class AddObserveFromBriefRequest(BaseModel):
    code: str
    name: Optional[str] = None
    asof_date: Optional[str] = None
    horizon: str = "daily"
    snapshot: Optional[Dict[str, Any]] = None


class StructureRecomputeRequest(BaseModel):
    asof_date: Optional[str] = Field(default=None, description="截至日 YYYY-MM-DD，空则用最近交易日")
    horizon: str = Field(default="daily", description="daily|weekly|monthly")


@router.get("/brief")
def get_recommend_brief(
    horizon: str = Query("daily", description="daily|weekly|monthly"),
    asof_date: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_permission("channel.analyze.tab.recommend")),
):
    hz = (horizon or "daily").strip().lower()
    if hz not in ("daily", "weekly", "monthly"):
        raise HTTPException(status_code=400, detail="horizon 无效")
    perm = f"channel.recommend.{hz}"
    # 细分权限：有父权限即可；子权限在前端控制 tab。后端宽容校验父权限已过。
    from backend_core.recommend.store import get_brief

    brief = get_brief(db, horizon=hz, asof_date=asof_date)
    if not brief:
        raise HTTPException(status_code=404, detail="暂无该日期简报")
    from backend_core.recommend.enrich import enrich_brief_items_for_display
    items = brief.get("items") if isinstance(brief.get("items"), list) else []
    brief = dict(brief)
    brief["items"] = enrich_brief_items_for_display(
        db, items, asof_date=str(brief.get("asof_date") or asof_date or "")
    )
    return {"success": True, "data": brief}


@router.get("/asof-dates")
def list_recommend_asof_dates(
    horizon: str = Query("daily"),
    limit: int = Query(60, ge=1, le=2000),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_permission("channel.analyze.tab.recommend")),
):
    from backend_core.recommend.store import list_asof_dates

    hz = (horizon or "daily").strip().lower()
    return {"success": True, "data": list_asof_dates(db, horizon=hz, limit=limit)}


@router.get("/export/xlsx")
def export_recommend_xlsx(
    horizon: str = Query("daily"),
    asof_date: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_permission("channel.analyze.tab.recommend.btn.export")),
):
    from backend_core.recommend.export import build_recommend_excel
    from backend_core.recommend.store import get_brief

    hz = (horizon or "daily").strip().lower()
    brief = get_brief(db, horizon=hz, asof_date=asof_date)
    if not brief:
        raise HTTPException(status_code=404, detail="暂无该日期简报")
    path = build_recommend_excel(brief)
    return FileResponse(
        path,
        filename=os.path.basename(path),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@router.get("/export/pdf")
def export_recommend_pdf(
    horizon: str = Query("daily"),
    asof_date: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_permission("channel.analyze.tab.recommend.btn.export")),
):
    from backend_core.recommend.export import build_recommend_pdf_bytes
    from backend_core.recommend.store import get_brief

    hz = (horizon or "daily").strip().lower()
    brief = get_brief(db, horizon=hz, asof_date=asof_date)
    if not brief:
        raise HTTPException(status_code=404, detail="暂无该日期简报")
    try:
        data = build_recommend_pdf_bytes(brief)
    except Exception as e:
        logger.warning("pdf export failed: %s", e)
        raise HTTPException(status_code=500, detail=f"PDF 导出失败: {e}")
    fname = f"recommend_{hz}_{brief.get('asof_date')}.pdf"
    return Response(
        content=data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.post("/add-observe")
def add_observe_from_brief(
    body: AddObserveFromBriefRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_permission("channel.analyze.tab.recommend.btn.observe")),
):
    from backend_api import trade_observe_service as svc

    code = (body.code or "").strip()
    if not code:
        raise HTTPException(status_code=400, detail="code 必填")
    snap = body.snapshot if isinstance(body.snapshot, dict) else {}
    if body.asof_date:
        snap = dict(snap)
        snap["brief_asof_date"] = body.asof_date
        snap["brief_horizon"] = body.horizon
    try:
        row = svc.add_observe(
            db,
            current_user,
            source="recommend",
            code=code,
            market="CN",
            name=body.name,
            signal_date=body.asof_date,
            snapshot=snap or None,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, "data": row}


@router.get("/kpi/touch-rate")
def kpi_touch_rate(
    asof_date: str = Query(...),
    horizon: str = Query("daily"),
    forward_days: int = Query(3, ge=1, le=10),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_permission("channel.analyze.tab.recommend")),
):
    from backend_core.recommend.kpi import compute_buy_zone_touch_rate

    data = compute_buy_zone_touch_rate(
        db, asof_date=asof_date, horizon=horizon, forward_days=forward_days
    )
    return {"success": True, "data": data}


@router.get("/structure-ideas")
def get_structure_ideas(
    asof_date: Optional[str] = Query(None),
    horizon: str = Query("daily", description="daily|weekly|monthly"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_permission("channel.analyze.tab.recommend")),
):
    from backend_core.recommend.structure_store import (
        list_structure_ideas,
        withhold_structure_horizon,
    )

    hz = (horizon or "daily").strip().lower()
    if hz not in ("daily", "weekly", "monthly"):
        raise HTTPException(status_code=400, detail="horizon 无效")
    data = list_structure_ideas(db, asof_date=asof_date)
    withheld = withhold_structure_horizon(db, data.get("asof_date"), hz)
    if withheld:
        return {
            "success": True,
            "data": {
                "asof_date": data.get("asof_date"),
                "ideas": [],
                "withheld": withheld,
            },
        }
    if not data.get("ideas"):
        raise HTTPException(status_code=404, detail="暂无该日期结构资金清单")
    return {"success": True, "data": data}


@router.post("/structure-ideas/recompute")
def recompute_structure_ideas_api(
    body: StructureRecomputeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_permission("channel.analyze.tab.recommend")),
):
    """按截至日重算结构资金清单。每日、每周、每月都可触发，覆盖该日已有清单。"""
    from backend_core.recommend.structure_recompute import (
        StructureRecomputeBusy,
        recompute_structure_ideas,
    )

    try:
        data = recompute_structure_ideas(
            db,
            asof_date=body.asof_date,
            horizon=body.horizon,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e) or "参数无效")
    except StructureRecomputeBusy as e:
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        logger.exception(
            "结构资金重新计算失败 user=%s asof=%s horizon=%s",
            getattr(current_user, "id", None),
            body.asof_date,
            body.horizon,
        )
        try:
            db.rollback()
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=f"结构资金重新计算失败: {e}")
    logger.info(
        "结构资金重新计算完成 user=%s asof=%s horizon=%s withheld=%s",
        getattr(current_user, "id", None),
        data.get("asof_date"),
        data.get("horizon"),
        data.get("withheld"),
    )
    return {"success": True, "data": data}


@router.get("/structure-ideas/asof-dates")
def list_structure_asof_dates(
    limit: int = Query(60, ge=1, le=2000),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _: None = Depends(require_permission("channel.analyze.tab.recommend")),
):
    from backend_core.recommend.structure_store import list_structure_asof_dates as _dates

    return {"success": True, "data": _dates(db, limit=limit)}
