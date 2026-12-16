# -*- coding: utf-8 -*-
"""SMC 策略信号落库高层封装（对齐 csb/signal_storage.py）。"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from .config import SMC_TRACE_SCANNED_MARKER
from .trace_store import (
    is_date_scanned,
    mark_date_scanned,
    purge_trace_range,
    query_trace_by_code,
    query_trace_by_date,
    upsert_trace_rows,
)


def upsert_signal_traces(
    db: Session,
    rows: Sequence[Dict[str, Any]],
    *,
    config_id: int,
    trade_date: Optional[str] = None,
    market_type: str = "CN",
) -> int:
    return upsert_trace_rows(
        db,
        rows,
        config_id=config_id,
        trade_date=trade_date,
        market_type=market_type,
    )


def load_traces(
    db: Session,
    *,
    trade_date: str,
    config_id: int,
    entry_only: bool = False,
    signal_type: Optional[str] = None,
    min_score: Optional[float] = None,
    cn_board_segments: Optional[Sequence[str]] = None,
    limit: Optional[int] = None,
) -> List[Dict[str, Any]]:
    return query_trace_by_date(
        db,
        trade_date=trade_date,
        config_id=config_id,
        entry_only=entry_only,
        signal_type=signal_type,
        min_score=min_score,
        cn_board_segments=cn_board_segments,
        limit=limit,
    )


def delete_stale_date_traces(
    db: Session,
    *,
    trade_date: str,
    config_id: int,
    keep_keys: Sequence[Tuple[str, str]],
    market_type: str = "CN",
) -> int:
    """删除单日同一配置下本次重算未再命中的旧信号，保持严格幂等。"""
    from backend_api.models import SMCSignalTrace

    d = date.fromisoformat(str(trade_date)[:10])
    keep_set = {(str(c), str(t)) for c, t in keep_keys}
    existing = (
        db.query(SMCSignalTrace)
        .filter(
            SMCSignalTrace.trade_date == d,
            SMCSignalTrace.config_id == int(config_id),
            SMCSignalTrace.market_type == market_type,
            SMCSignalTrace.code != SMC_TRACE_SCANNED_MARKER,
        )
        .all()
    )
    removed = 0
    for row in existing:
        if (str(row.code), str(row.signal_type)) not in keep_set:
            db.delete(row)
            removed += 1
    if removed:
        db.commit()
    return removed


__all__ = [
    "delete_stale_date_traces",
    "is_date_scanned",
    "load_traces",
    "mark_date_scanned",
    "purge_trace_range",
    "query_trace_by_code",
    "upsert_signal_traces",
]
