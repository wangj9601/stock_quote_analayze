"""SMC 价位与策略止损的合并。

只服务已经入选的突破类出场：在策略止损和结构失效价之间，取更靠近入场价、
仍在入场价下方的那个。不制造新的买点。
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

_BULL_KEYS = ("choch_bullish", "bos_bullish")


def combine_breakout_stop(entry: Any, strategy_stop: Any, smc_stop: Any) -> Optional[float]:
    """多头初始止损。两者都须严格低于入场价，取更高的一个。"""
    try:
        entry_px = float(entry)
    except (TypeError, ValueError):
        return None
    if entry_px <= 0:
        return None
    found = []
    for raw in (strategy_stop, smc_stop):
        try:
            px = float(raw)
        except (TypeError, ValueError):
            continue
        if 0 < px < entry_px:
            found.append(px)
    if not found:
        return None
    return round(max(found), 4)


def invalidation_from_event(event: Optional[dict]) -> Optional[float]:
    """看涨订单块下沿优先，否则用被突破摆动高点。再下 1%。"""
    if not isinstance(event, dict):
        return None
    if str(event.get("ob_dir") or "") == "bullish" and event.get("ob_low") is not None:
        try:
            return round(float(event["ob_low"]) * 0.99, 4)
        except (TypeError, ValueError):
            pass
    if str(event.get("event_key") or "") in _BULL_KEYS and event.get("level") is not None:
        try:
            return round(float(event["level"]) * 0.99, 4)
        except (TypeError, ValueError):
            pass
    return None


def lookup_breakout_invalidation(db: Session, code: str, asof: str) -> Optional[float]:
    """近端一条看涨结构事件的失效价。查不到或失败时返回 None，调用方保持原止损。"""
    symbol = str(code or "").strip()
    day = str(asof or "")[:10]
    if not symbol or not day:
        return None
    try:
        row = db.execute(
            text(
                """
                SELECT event_key, level, nearest_ob_direction, nearest_ob_low
                FROM smc_structure_events
                WHERE code = :code
                  AND market_type = 'CN'
                  AND period = 'daily'
                  AND trade_date <= CAST(:asof AS date)
                  AND trade_date >= CAST(:asof AS date) - INTERVAL '12 days'
                  AND event_key IN ('choch_bullish', 'bos_bullish')
                ORDER BY trade_date DESC
                LIMIT 1
                """
            ),
            {"code": symbol, "asof": day},
        ).fetchone()
    except Exception:
        logger.exception("SMC失效价查询失败 code=%s asof=%s", symbol, day)
        try:
            db.rollback()
        except Exception:
            pass
        return None
    if not row:
        return None
    return invalidation_from_event(
        {
            "event_key": row[0],
            "level": row[1],
            "ob_dir": row[2],
            "ob_low": row[3],
        }
    )
