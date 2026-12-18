# -*- coding: utf-8 -*-
"""SMC 独立策略信号追踪表（smc_signal_trace）读写与查询层。"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy.orm import Session

from .config import SIGNAL_TYPE_LABELS_ZH, SMC_TRACE_SCANNED_MARKER
from .data_loader import filter_codes_by_cn_segments, norm_stock_code
from .json_safe import sanitize_for_pg_json

logger = logging.getLogger(__name__)


def _as_date(v: Any) -> Optional[date]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()[:10]
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def row_to_dict(row: Any) -> Dict[str, Any]:
    sig_type = str(row.signal_type or "")
    detail = row.detail if isinstance(row.detail, dict) else {}
    sb = detail.get("score_breakdown") if isinstance(detail.get("score_breakdown"), dict) else {}
    factors = sb.get("factors") if isinstance(sb.get("factors"), dict) else {}
    pd_meta = detail.get("premium_discount") if isinstance(detail.get("premium_discount"), dict) else {}
    weekly_bear = detail.get("weekly_bear")
    if weekly_bear is None:
        weekly_bear = factors.get("weekly_bear")
    return {
        "id": int(row.id) if row.id is not None else None,
        "code": str(row.code or ""),
        "name": row.name or "",
        "market_type": row.market_type or "CN",
        "trade_date": row.trade_date.isoformat() if hasattr(row.trade_date, "isoformat") else str(row.trade_date or ""),
        "config_id": int(row.config_id),
        "signal_type": sig_type,
        "signal_type_label": SIGNAL_TYPE_LABELS_ZH.get(sig_type, sig_type),
        "setup_ok": bool(row.setup_ok),
        "entry_signal": bool(row.entry_signal),
        "score": float(row.score) if row.score is not None else 0.0,
        "close": float(row.close_price) if row.close_price is not None else None,
        "close_price": float(row.close_price) if row.close_price is not None else None,
        "trade_grade": row.trade_grade,
        "sweep_resonance": bool(row.sweep_resonance),
        "idm_detected": bool(row.idm_detected),
        "retest_pattern": row.retest_pattern,
        "zone_kind": row.zone_kind,
        "zone_low": row.zone_low,
        "zone_high": row.zone_high,
        "stop_loss": row.stop_loss,
        "tp1": row.tp1,
        "tp2": row.tp2,
        "rr_tp2": row.rr_tp2,
        "risk_pct": row.risk_pct,
        "weekly_bear": bool(weekly_bear),
        "pd_zone": pd_meta.get("zone") or factors.get("pd_zone"),
        "pd_position_pct": pd_meta.get("position_pct")
        if pd_meta.get("position_pct") is not None
        else factors.get("pd_position_pct"),
        "detail": detail,
        "updated_at": row.updated_at.isoformat(timespec="seconds") if row.updated_at else None,
    }


def upsert_trace_rows(
    db: Session,
    rows: Sequence[Dict[str, Any]],
    *,
    config_id: int,
    trade_date: Optional[str] = None,
    market_type: str = "CN",
) -> int:
    """幂等写入 smc_signal_trace（按 code + trade_date + config_id + signal_type 唯一键）。"""
    from backend_api.models import SMCSignalTrace

    if not rows:
        return 0
    now = datetime.now()
    saved = 0
    for r in rows:
        code = norm_stock_code(r.get("code"))
        if not code:
            continue
        d = _as_date(r.get("trade_date") or r.get("signal_date") or r.get("date") or trade_date)
        if d is None:
            continue
        sig_type = str(r.get("signal_type") or "").strip()
        if not sig_type:
            continue
        existing = (
            db.query(SMCSignalTrace)
            .filter(
                SMCSignalTrace.code == code,
                SMCSignalTrace.trade_date == d,
                SMCSignalTrace.config_id == int(config_id),
                SMCSignalTrace.signal_type == sig_type,
            )
            .first()
        )
        payload = dict(
            name=r.get("name") or "",
            market_type=str(r.get("market_type") or market_type or "CN"),
            setup_ok=bool(r.get("setup_ok")),
            entry_signal=bool(r.get("entry_signal")),
            score=r.get("score"),
            close_price=r.get("close") if r.get("close") is not None else r.get("close_price"),
            trade_grade=r.get("trade_grade"),
            sweep_resonance=bool(r.get("sweep_resonance")),
            idm_detected=bool(r.get("idm_detected")),
            retest_pattern=r.get("retest_pattern"),
            zone_kind=r.get("zone_kind"),
            zone_low=r.get("zone_low"),
            zone_high=r.get("zone_high"),
            stop_loss=r.get("stop_loss"),
            tp1=r.get("tp1"),
            tp2=r.get("tp2"),
            rr_tp2=r.get("rr_tp2"),
            risk_pct=r.get("risk_pct"),
            detail=sanitize_for_pg_json(r.get("detail") or {}),
            updated_at=now,
        )
        if existing is not None:
            for k, v in payload.items():
                setattr(existing, k, v)
        else:
            db.add(
                SMCSignalTrace(
                    code=code,
                    trade_date=d,
                    config_id=int(config_id),
                    signal_type=sig_type,
                    created_at=now,
                    **payload,
                )
            )
        saved += 1
    try:
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("SMC upsert_trace_rows failed")
        raise
    return saved


def mark_date_scanned(
    db: Session,
    *,
    trade_date: str,
    config_id: int,
    market_type: str = "CN",
) -> None:
    """写入当日扫描占位标记，供选股页判断是否存在预计算覆盖。"""
    from backend_api.models import SMCSignalTrace

    d = _as_date(trade_date)
    if d is None:
        return
    now = datetime.now()
    existing = (
        db.query(SMCSignalTrace)
        .filter(
            SMCSignalTrace.code == SMC_TRACE_SCANNED_MARKER,
            SMCSignalTrace.trade_date == d,
            SMCSignalTrace.config_id == int(config_id),
            SMCSignalTrace.signal_type == SMC_TRACE_SCANNED_MARKER,
        )
        .first()
    )
    if existing is not None:
        existing.updated_at = now
    else:
        db.add(
            SMCSignalTrace(
                code=SMC_TRACE_SCANNED_MARKER,
                name="__SCANNED__",
                market_type=market_type,
                trade_date=d,
                config_id=int(config_id),
                signal_type=SMC_TRACE_SCANNED_MARKER,
                setup_ok=False,
                entry_signal=False,
                score=0.0,
                detail={"scanned": True},
                created_at=now,
                updated_at=now,
            )
        )
    db.commit()


def is_date_scanned(db: Session, *, trade_date: str, config_id: int) -> bool:
    from backend_api.models import SMCSignalTrace

    d = _as_date(trade_date)
    if d is None:
        return False
    cnt = (
        db.query(SMCSignalTrace.id)
        .filter(
            SMCSignalTrace.trade_date == d,
            SMCSignalTrace.config_id == int(config_id),
            SMCSignalTrace.code == SMC_TRACE_SCANNED_MARKER,
        )
        .limit(1)
        .count()
    )
    return cnt > 0


def purge_trace_range(
    db: Session,
    *,
    config_id: int,
    start_date: str,
    end_date: str,
    market_type: str = "CN",
) -> int:
    from backend_api.models import SMCSignalTrace

    d0 = _as_date(start_date)
    d1 = _as_date(end_date)
    if d0 is None or d1 is None:
        return 0
    deleted = (
        db.query(SMCSignalTrace)
        .filter(
            SMCSignalTrace.config_id == int(config_id),
            SMCSignalTrace.market_type == market_type,
            SMCSignalTrace.trade_date >= d0,
            SMCSignalTrace.trade_date <= d1,
        )
        .delete(synchronize_session=False)
    )
    db.commit()
    return int(deleted or 0)


def query_trace_by_date(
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
    from backend_api.models import SMCSignalTrace

    d = _as_date(trade_date)
    if d is None:
        return []
    q = db.query(SMCSignalTrace).filter(
        SMCSignalTrace.trade_date == d,
        SMCSignalTrace.config_id == int(config_id),
        SMCSignalTrace.code != SMC_TRACE_SCANNED_MARKER,
    )
    if entry_only:
        q = q.filter(SMCSignalTrace.entry_signal.is_(True))
    if signal_type:
        q = q.filter(SMCSignalTrace.signal_type == str(signal_type).strip())
    if min_score is not None:
        q = q.filter(SMCSignalTrace.score >= float(min_score))
    q = q.order_by(
        SMCSignalTrace.entry_signal.desc(),
        SMCSignalTrace.score.desc(),
        SMCSignalTrace.rr_tp2.desc(),
        SMCSignalTrace.code.asc(),
    )
    rows = q.all()
    items = [row_to_dict(r) for r in rows]
    if cn_board_segments:
        allowed_codes = set(
            filter_codes_by_cn_segments([it["code"] for it in items], cn_board_segments)
        )
        items = [it for it in items if it["code"] in allowed_codes]
    if limit is not None and int(limit) > 0:
        items = items[: int(limit)]
    return items


def query_trace_by_code(
    db: Session,
    *,
    code: str,
    config_id: int,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    limit: int = 120,
) -> List[Dict[str, Any]]:
    from backend_api.models import SMCSignalTrace

    c = norm_stock_code(code)
    if not c:
        return []
    q = db.query(SMCSignalTrace).filter(
        SMCSignalTrace.code == c,
        SMCSignalTrace.config_id == int(config_id),
        SMCSignalTrace.code != SMC_TRACE_SCANNED_MARKER,
    )
    d0 = _as_date(start_date)
    d1 = _as_date(end_date)
    if d0 is not None:
        q = q.filter(SMCSignalTrace.trade_date >= d0)
    if d1 is not None:
        q = q.filter(SMCSignalTrace.trade_date <= d1)
    q = q.order_by(SMCSignalTrace.trade_date.desc(), SMCSignalTrace.score.desc()).limit(
        max(1, min(500, int(limit or 120)))
    )
    return [row_to_dict(r) for r in q.all()]
