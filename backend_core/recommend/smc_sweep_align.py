# -*- coding: utf-8 -*-
"""近端看涨扫单软对齐：只加证据/轻排序，不改策略硬筛资格。

开关：ENABLE_SMC_SWEEP_SOFT_ALIGN（默认 true）。
数据源：smc_liquidity_sweeps（CN / daily / bullish）。
"""

from __future__ import annotations

import logging
import os
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from backend_core.recommend.context_layers import normalize_stock_code

logger = logging.getLogger(__name__)

DEFAULT_LOOKBACK_DAYS = 6
SWEEP_EVIDENCE_BIT = "近端看涨扫单"


def sweep_soft_align_enabled() -> bool:
    raw = (os.getenv("ENABLE_SMC_SWEEP_SOFT_ALIGN") or "true").strip().lower()
    if not raw:
        return True
    return raw in ("1", "true", "yes", "y", "on")


def _as_iso(v: Any) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, date):
        return v.isoformat()
    s = str(v).strip()[:10]
    return s or None


def load_recent_bull_sweeps(
    db: Session,
    codes: Sequence[str],
    asof: str,
    *,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    market_type: str = "CN",
    period: str = "daily",
) -> Dict[str, Dict[str, Any]]:
    """返回 {code: 最近一条看涨扫单}。表缺失或关闭开关时返回空。"""
    if not sweep_soft_align_enabled():
        return {}
    day = _as_iso(asof)
    if not day:
        return {}
    norm = [normalize_stock_code(c) for c in codes if normalize_stock_code(c)]
    norm = list(dict.fromkeys(norm))
    if not norm:
        return {}
    lookback = max(1, min(30, int(lookback_days or DEFAULT_LOOKBACK_DAYS)))
    try:
        start = (date.fromisoformat(day) - timedelta(days=lookback)).isoformat()
    except ValueError:
        return {}

    try:
        stmt = text(
            """
            SELECT code, trade_date, direction, pool_side, pool_kind,
                   pool_price, pool_date, penetration_pct, wick, close
            FROM smc_liquidity_sweeps
            WHERE market_type = :mkt
              AND period = :prd
              AND direction = 'bullish'
              AND trade_date >= :start_d
              AND trade_date <= :asof
              AND code IN :codes
            ORDER BY trade_date DESC
            """
        ).bindparams(bindparam("codes", expanding=True))
        rows = db.execute(
            stmt,
            {
                "mkt": (market_type or "CN").strip().upper() or "CN",
                "prd": (period or "daily").strip().lower() or "daily",
                "start_d": start,
                "asof": day,
                "codes": norm,
            },
        ).fetchall()
    except Exception:
        logger.exception("近端看涨扫单加载失败 asof=%s", day)
        try:
            db.rollback()
        except Exception:
            pass
        return {}

    out: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        code = normalize_stock_code(row[0])
        if not code or code in out:
            continue
        out[code] = {
            "code": code,
            "trade_date": _as_iso(row[1]),
            "direction": row[2],
            "pool_side": row[3],
            "pool_kind": row[4],
            "pool_price": row[5],
            "pool_date": _as_iso(row[6]),
            "penetration_pct": row[7],
            "wick": row[8],
            "close": row[9],
        }
    return out


def sweep_evidence_payload(sweep: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not isinstance(sweep, dict) or not sweep.get("trade_date"):
        return None
    return {
        "trade_date": sweep.get("trade_date"),
        "direction": sweep.get("direction"),
        "pool_side": sweep.get("pool_side"),
        "pool_kind": sweep.get("pool_kind"),
        "pool_price": sweep.get("pool_price"),
        "pool_date": sweep.get("pool_date"),
        "penetration_pct": sweep.get("penetration_pct"),
    }


def join_sweep_summary(summary: str, sweep: Optional[Dict[str, Any]]) -> str:
    if not sweep:
        return summary or ""
    base = str(summary or "").strip().rstrip("；")
    bit = SWEEP_EVIDENCE_BIT
    td = sweep.get("trade_date")
    if td:
        bit = f"{SWEEP_EVIDENCE_BIT}（{td}）"
    if bit in base:
        return base
    if not base:
        return bit
    return f"{base}；{bit}"


def attach_sweep_to_evidence(
    evidence: Optional[Dict[str, Any]],
    sweep: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    ev = dict(evidence or {})
    payload = sweep_evidence_payload(sweep)
    ev["recent_bull_sweep"] = payload
    ev["has_recent_bull_sweep"] = payload is not None
    return ev


def note_with_sweep(note: Optional[str], sweep: Optional[Dict[str, Any]]) -> str:
    """启动观察 note：结构已确认时附加扫单证据，不否决。"""
    base = str(note or "").strip()
    if not sweep:
        return base
    bit = SWEEP_EVIDENCE_BIT
    td = sweep.get("trade_date")
    if td:
        bit = f"{SWEEP_EVIDENCE_BIT}（{td}）"
    if bit in base:
        return base
    if not base:
        return bit
    return f"{base}；{bit}"
