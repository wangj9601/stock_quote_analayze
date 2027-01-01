"""用户 GMS 选股偏好（仅保存筛选范围/版本等，不保存策略参数本体）。"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend_api.auth import AuthUserOrAdmin, get_current_user_or_admin
from backend_api.database import get_db
from backend_api.models import Admin, User

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/user/preferences", tags=["user-preferences"])


class GmsScreeningPreferences(BaseModel):
    config_id: Optional[int] = None
    scope: Optional[str] = None
    cn_board_segment: Optional[str] = None
    cn_board_segments: Optional[List[str]] = None
    page_size: Optional[int] = Field(None, ge=1, le=500)
    use_pagination: Optional[bool] = None
    exclude_st: Optional[bool] = None
    extra: Optional[Dict[str, Any]] = None


def _load_prefs(db: Session, user_id: int) -> Dict[str, Any]:
    try:
        row = db.execute(
            text("SELECT preferences_json FROM user_gms_preferences WHERE user_id = :uid"),
            {"uid": user_id},
        ).scalar()
        if row is None:
            return {}
        if isinstance(row, dict):
            return row
        if isinstance(row, str):
            return json.loads(row)
        return dict(row)
    except Exception as e:
        logger.warning("读取 user_gms_preferences 失败: %s", e)
        return {}


def _save_prefs(db: Session, user_id: int, prefs: Dict[str, Any]) -> None:
    db.execute(
        text(
            """
            INSERT INTO user_gms_preferences (user_id, preferences_json, updated_at)
            VALUES (:uid, CAST(:pj AS JSONB), NOW())
            ON CONFLICT (user_id) DO UPDATE
            SET preferences_json = EXCLUDED.preferences_json, updated_at = NOW()
            """
        ),
        {"uid": user_id, "pj": json.dumps(prefs, ensure_ascii=False)},
    )
    db.commit()


def _resolve_pref_user_id(db: Session, principal: AuthUserOrAdmin) -> Optional[int]:
    """user_gms_preferences.user_id 外键指向 users(id)；管理端 JWT 若无同名 User 则返回 None。"""
    if isinstance(principal, User):
        return int(principal.id)
    if isinstance(principal, Admin):
        matched = db.query(User).filter(User.username == principal.username).first()
        if matched is not None:
            return int(matched.id)
    return None


@router.get("/gms-screening")
async def get_gms_screening_preferences(
    db: Session = Depends(get_db),
    current_principal: AuthUserOrAdmin = Depends(get_current_user_or_admin),
):
    uid = _resolve_pref_user_id(db, current_principal)
    if uid is None:
        return {"success": True, "data": {}, "storage": "session_only"}
    prefs = _load_prefs(db, uid)
    return {"success": True, "data": prefs.get("gms_screening") or {}}


@router.put("/gms-screening")
async def put_gms_screening_preferences(
    body: GmsScreeningPreferences,
    db: Session = Depends(get_db),
    current_principal: AuthUserOrAdmin = Depends(get_current_user_or_admin),
):
    payload = body.model_dump(exclude_none=True)
    uid = _resolve_pref_user_id(db, current_principal)
    if uid is None:
        return {"success": True, "data": payload, "storage": "session_only"}
    prefs = _load_prefs(db, uid)
    gms = prefs.get("gms_screening") or {}
    gms.update(payload)
    prefs["gms_screening"] = gms
    try:
        _save_prefs(db, uid, prefs)
    except Exception as e:
        logger.exception("保存 GMS 偏好失败")
        raise HTTPException(status_code=500, detail=str(e))
    return {"success": True, "data": gms}
