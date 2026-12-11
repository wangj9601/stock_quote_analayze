"""结构资金清单读写。"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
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


def _cn_week_closed(db: Session, asof_date: str) -> bool:
    """截至 asof，本周是否已收盘。

    周五标签 F 为该日所在周的日历周五。(asof, F] 内若没有 A 股交易日，本周已收盘。
    周五是节假日时，不需要等到周五：最后一个交易日（常见是周四）收盘即可。
    """
    from backend_api.utils.trading_calendar_utils import is_market_session_closed
    from backend_core.strategies.gms.week_calendar import friday_label_for_date

    try:
        day = date.fromisoformat(str(asof_date)[:10])
        friday = date.fromisoformat(friday_label_for_date(day.isoformat()))
    except ValueError:
        return False
    if friday < day:
        return False
    cur = day + timedelta(days=1)
    while cur <= friday:
        if not is_market_session_closed(db, "CN", cur):
            return False
        cur += timedelta(days=1)
    return True


def withhold_structure_horizon(db: Session, asof_date: Optional[str], horizon: str) -> Optional[str]:
    """周/月结构资金未到收盘日时不出数。

    周推荐要等到本周最后一个交易日。周五休市时，提前到该周实际收盘日。
    返回 withheld 原因，已收盘或日频则返回 None。
    """
    hz = (horizon or "daily").strip().lower()
    day = str(asof_date or "")[:10]
    if hz == "weekly":
        if not day or not _cn_week_closed(db, day):
            return "week_not_closed"
    elif hz == "monthly":
        if not day:
            return "month_not_closed"
        from backend_core.recommend.env import is_month_last_trading_day

        if not is_month_last_trading_day(db, day):
            return "month_not_closed"
    return None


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
