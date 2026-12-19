"""结构资金清单：按截至日重新计算并落库。

日、周、月读取同一份截至日清单。周、月未收盘时仍可重算，展示继续按收盘规则暂不出数。
"""

from __future__ import annotations

import threading
from datetime import date
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

_LOCK = threading.Lock()
_HORIZONS = ("daily", "weekly", "monthly")


class StructureRecomputeBusy(Exception):
    """已有一次结构资金重算在进行。"""


def normalize_structure_horizon(horizon: Optional[str]) -> str:
    hz = (horizon or "daily").strip().lower()
    if hz not in _HORIZONS:
        raise ValueError("horizon 无效")
    return hz


def normalize_structure_asof(asof_date: Optional[str]) -> Optional[str]:
    if asof_date is None:
        return None
    text = str(asof_date).strip()
    if not text:
        return None
    day = text[:10]
    date.fromisoformat(day)
    return day


def recompute_structure_ideas(
    db: Session,
    *,
    asof_date: Optional[str] = None,
    horizon: str = "daily",
) -> Dict[str, Any]:
    """重算并覆盖指定截至日的四条结构资金思路。"""
    hz = normalize_structure_horizon(horizon)
    asof = normalize_structure_asof(asof_date)
    if not _LOCK.acquire(blocking=False):
        raise StructureRecomputeBusy("结构资金正在重新计算，请稍候")
    try:
        from backend_core.recommend.structure_ideas import generate_structure_ideas
        from backend_core.recommend.structure_store import withhold_structure_horizon

        result = generate_structure_ideas(db, asof_date=asof, persist=True)
        resolved = str(result.get("asof_date") or asof or "")[:10] or None
        ideas = []
        for idea in result.get("ideas") or []:
            summary = idea.get("summary") if isinstance(idea.get("summary"), dict) else {}
            counts = summary.get("counts") if isinstance(summary.get("counts"), dict) else {}
            ideas.append(
                {
                    "idea_key": idea.get("idea_key"),
                    "idea_name": idea.get("idea_name"),
                    "item_count": len(idea.get("items") or []),
                    "counts": counts,
                }
            )
        return {
            "asof_date": resolved,
            "horizon": hz,
            "ideas": ideas,
            "withheld": withhold_structure_horizon(db, resolved, hz),
        }
    finally:
        _LOCK.release()
