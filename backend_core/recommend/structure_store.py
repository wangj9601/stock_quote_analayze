"""结构资金清单读写。"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from backend_core.recommend.store import sanitize_brief_json

logger = logging.getLogger(__name__)


def _model():
    from backend_api.models import StockStructureIdea

    return StockStructureIdea


def _as_date(value: str):
    from datetime import date

    return date.fromisoformat(str(value)[:10])


def upsert_structure_idea(
    db: Session,
    *,
    asof_date: str,
    idea_key: str,
    idea_name: str,
    items: List[Dict[str, Any]],
    summary: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    Model = _model()
    day = _as_date(asof_date)
    safe_items = sanitize_brief_json(items) or []
    safe_summary = sanitize_brief_json(summary or {}) or {}
    row = (
        db.query(Model)
        .filter(Model.asof_date == day, Model.idea_key == idea_key)
        .one_or_none()
    )
    now = datetime.now()
    if row is None:
        row = Model(
            asof_date=day,
            idea_key=idea_key,
            idea_name=idea_name,
            items_json=safe_items,
            summary_json=safe_summary,
            generated_at=now,
            updated_at=now,
        )
        db.add(row)
    else:
        row.idea_name = idea_name
        row.items_json = safe_items
        row.summary_json = safe_summary
        row.updated_at = now
    db.commit()
    db.refresh(row)
    return _to_dict(row)


def list_structure_ideas(
    db: Session,
    *,
    asof_date: Optional[str] = None,
) -> Dict[str, Any]:
    Model = _model()
    query = db.query(Model)
    if asof_date:
        day = _as_date(asof_date)
    else:
        latest = db.query(Model.asof_date).order_by(Model.asof_date.desc()).first()
        if not latest:
            return {"asof_date": None, "ideas": []}
        day = latest[0]
    rows = (
        query.filter(Model.asof_date == day)
        .order_by(Model.idea_key.asc())
        .all()
    )
    return {
        "asof_date": day.isoformat() if hasattr(day, "isoformat") else str(day)[:10],
        "ideas": [_to_dict(row) for row in rows],
    }


def list_structure_asof_dates(db: Session, *, limit: int = 60) -> List[str]:
    Model = _model()
    rows = (
        db.query(Model.asof_date)
        .distinct()
        .order_by(Model.asof_date.desc())
        .limit(int(limit))
        .all()
    )
    out = []
    for (day,) in rows:
        out.append(day.isoformat() if hasattr(day, "isoformat") else str(day)[:10])
    return out


def _to_dict(row: Any) -> Dict[str, Any]:
    day = row.asof_date
    return {
        "asof_date": day.isoformat() if hasattr(day, "isoformat") else str(day)[:10],
        "idea_key": row.idea_key,
        "idea_name": row.idea_name,
        "items": row.items_json if isinstance(row.items_json, list) else [],
        "summary": row.summary_json if isinstance(row.summary_json, dict) else {},
    }
