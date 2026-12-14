"""GMS 买点与 SMC 结构事件的对齐。

每日推荐才改立场、摘要和止损。每周推荐只补方向句。每月推荐只改主题角色。
缺数据时不降级、不加标签。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from backend_core.recommend.context_layers import event_is_bearish, normalize_stock_code
from backend_core.recommend.structure_rules import (
    BULL_EVENT_KEYS,
    assess_space,
    zone_from_levels,
)

logger = logging.getLogger(__name__)

ROTATION_FLOWS = frozenset({"improve_bid", "left_ambush"})
PULLBACK_FLOW = "main_uptrend"
ROLE_CORE = frozenset({"leader", "mid"})


def _join(summary: str, clause: str) -> str:
    base = str(summary or "").strip().rstrip("；")
    bit = str(clause or "").strip()
    if not bit or bit in base:
        return base
    if not base:
        return bit
    return f"{base}；{bit}"


def gms_side(row: Optional[Dict[str, Any]]) -> Optional[str]:
    """左买优先。GMS 同时触发左右时，选股也归左侧。"""
    if not isinstance(row, dict):
        return None
    buy_type = str(row.get("buy_type") or "").strip()
    if row.get("left_buy_signal") or buy_type == "左侧":
        return "left"
    if row.get("right_buy_signal") or buy_type == "右侧":
        return "right"
    return None


def compare_close(
    asof: str,
    *,
    quote_close: Any,
    event: Dict[str, Any],
    factors: Dict[str, Any],
) -> Any:
    """把今日未复权收盘换到事件日的前复权锚点，便于和订单块比价。"""
    event_day = str(event.get("trade_date") or "")[:10]
    if event_day == str(asof or "")[:10] and event.get("close") is not None:
        return event.get("close")
    if quote_close is None:
        return event.get("close")
    f_asof = (factors or {}).get("asof")
    f_event = (factors or {}).get(event_day)
    try:
        if f_asof and f_event and float(f_event) > 0:
            return float(quote_close) * float(f_asof) / float(f_event)
    except (TypeError, ValueError):
        pass
    return quote_close


def _to_quote_price(
    asof: str,
    qfq_price: Any,
    event: Dict[str, Any],
    factors: Dict[str, Any],
) -> Optional[float]:
    """订单块下沿换回今日未复权，才能和 GMS 百分比止损比远近。"""
    try:
        px = float(qfq_price)
    except (TypeError, ValueError):
        return None
    event_day = str(event.get("trade_date") or "")[:10]
    if event_day == str(asof or "")[:10]:
        return round(px, 4)
    f_asof = (factors or {}).get("asof")
    f_event = (factors or {}).get(event_day)
    try:
        if f_asof and f_event and float(f_asof) > 0:
            return round(px * float(f_event) / float(f_asof), 4)
    except (TypeError, ValueError):
        pass
    return round(px, 4)


def _invalidation(event: Optional[Dict[str, Any]]) -> tuple:
    """看涨订单块下沿优先，否则用被突破的摆动高点。都再下 1%。"""
    if not isinstance(event, dict):
        return None, None
    if str(event.get("ob_dir") or "") == "bullish" and event.get("ob_low") is not None:
        try:
            return round(float(event["ob_low"]) * 0.99, 4), "smc_ob"
        except (TypeError, ValueError):
            pass
    if str(event.get("event_key") or "") in BULL_EVENT_KEYS and event.get("level") is not None:
        try:
            return round(float(event["level"]) * 0.99, 4), "smc_swing"
        except (TypeError, ValueError):
            pass
    return None, None


def _existing_stop(stop_zone: Any) -> Optional[float]:
    if not isinstance(stop_zone, dict):
        return None
    raw = stop_zone.get("price")
    if raw is None:
        raw = stop_zone.get("low")
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def tighten_long_stop(
    close: Any,
    stop_zone: Any,
    candidate: Any,
    source: Optional[str],
) -> Optional[Dict[str, Any]]:
    """多头止损取更靠近现价的那个，且必须在现价下方。"""
    try:
        px = float(close)
        cand = float(candidate)
    except (TypeError, ValueError):
        return stop_zone if isinstance(stop_zone, dict) else None
    if px <= 0 or cand <= 0 or cand >= px:
        return stop_zone if isinstance(stop_zone, dict) else None
    existing = _existing_stop(stop_zone)
    if existing is not None and 0 < existing < px and existing >= cand:
        return stop_zone if isinstance(stop_zone, dict) else None
    out = dict(stop_zone) if isinstance(stop_zone, dict) else {}
    out["price"] = round(cand, 4)
    out["source"] = source or "smc_ob"
    if source == "smc_swing":
        out["label"] = "跌回摆动高点下方视为失效"
    else:
        out["label"] = "跌破看涨订单块下沿视为失效"
    return out


def _in_zone(
    asof: str,
    close: Any,
    event: Optional[Dict[str, Any]],
    factors: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    if not isinstance(event, dict):
        return None
    px = compare_close(asof, quote_close=close, event=event, factors=factors)
    return zone_from_levels(
        px,
        event.get("ob_dir"),
        event.get("ob_low"),
        event.get("ob_high"),
        event.get("fvg_dir"),
        event.get("fvg_low"),
        event.get("fvg_high"),
    )


def _left_hold_zone(
    asof: str,
    close: Any,
    *,
    flow_signal: Optional[str],
    role: Optional[str],
    pack: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """左侧只承接周线看涨、主升回踩，或没有近端看涨事件的轮动角色。

    当日看涨性质转换不与左侧写成同一个承接。
    """
    if pack.get("same_day_choch"):
        return None
    factors = pack.get("factors") if isinstance(pack.get("factors"), dict) else {}
    weekly = pack.get("weekly") if isinstance(pack.get("weekly"), dict) else None
    latest = pack.get("latest_daily") if isinstance(pack.get("latest_daily"), dict) else None
    recent = pack.get("recent_bull") if isinstance(pack.get("recent_bull"), dict) else None
    candidates: List[Dict[str, Any]] = []
    if weekly and str(weekly.get("event_key") or "") in BULL_EVENT_KEYS:
        candidates.append(weekly)
    if (
        str(flow_signal or "") == PULLBACK_FLOW
        and latest
        and str(latest.get("event_key") or "") in BULL_EVENT_KEYS
    ):
        candidates.append(latest)
    if (
        str(flow_signal or "") in ROTATION_FLOWS
        and str(role or "") in ROLE_CORE
        and recent is None
        and latest
    ):
        candidates.append(latest)
    seen = set()
    for event in candidates:
        key = (str(event.get("trade_date") or ""), str(event.get("event_key") or ""), str(event.get("level") or ""))
        if key in seen:
            continue
        seen.add(key)
        zone = _in_zone(asof, close, event, factors)
        if zone:
            return zone
    return None


def _rewrite_left_summary(summary: str, zone_source: str) -> str:
    phrase = "看涨缺口承接" if zone_source == "smc_fvg" else "看涨订单块承接"
    text = str(summary or "")
    if "结构支撑附近分批承接" in text:
        return text.replace("结构支撑附近分批承接", phrase)
    if "结构支撑" in text:
        return text.replace("结构支撑", "看涨缺口" if zone_source == "smc_fvg" else "看涨订单块")
    return _join(text, phrase)


def apply_gms_structure_alignment(
    *,
    primary_strategy: str,
    gms_row: Optional[Dict[str, Any]],
    action: str,
    summary: str,
    stop_zone: Any,
    close: Any,
    flow_signal: Optional[str],
    role: Optional[str],
    pack: Optional[Dict[str, Any]],
    asof: str,
) -> Dict[str, Any]:
    """主策略是 GMS 时，写共振/承接、收紧止损，或因上方空间改为观察。"""
    pack = pack or {}
    evidence: Dict[str, Any] = {
        "side": None,
        "tag": None,
        "recent_bull_key": None,
        "weekly_event_key": None,
        "zone_source": None,
        "weekly_bear": False,
        "same_day_choch": bool(pack.get("same_day_choch")),
        "room": None,
    }
    out = {
        "action": action,
        "summary": summary or "",
        "stop_zone": stop_zone if isinstance(stop_zone, dict) else None,
        "reasons": [],
        "position_short": False,
        "evidence": evidence,
    }
    if str(primary_strategy or "") != "gms":
        return out
    side = gms_side(gms_row)
    evidence["side"] = side
    if side is None:
        return out

    weekly = pack.get("weekly") if isinstance(pack.get("weekly"), dict) else None
    recent = pack.get("recent_bull") if isinstance(pack.get("recent_bull"), dict) else None
    weekly_bear = event_is_bearish(weekly)
    evidence["weekly_bear"] = weekly_bear
    evidence["weekly_event_key"] = None if weekly is None else weekly.get("event_key")
    evidence["recent_bull_key"] = None if recent is None else recent.get("event_key")

    text = str(summary or "")
    zone = stop_zone if isinstance(stop_zone, dict) else None
    if side == "right" and recent is not None:
        text = _join(text, "右侧共振")
        evidence["tag"] = "right_resonance"
        raw_stop, source = _invalidation(recent)
        quote_stop = _to_quote_price(asof, raw_stop, recent, pack.get("factors") or {})
        zone = tighten_long_stop(close, zone, quote_stop, source)
        evidence["zone_source"] = None if zone is None else zone.get("source")
    elif side == "left":
        held = _left_hold_zone(
            asof,
            close,
            flow_signal=flow_signal,
            role=role,
            pack=pack,
        )
        if held:
            text = _rewrite_left_summary(text, str(held.get("source") or ""))
            evidence["tag"] = "left_ob_hold"
            evidence["zone_source"] = held.get("source")

    if side == "right" and weekly_bear:
        text = _join(text, "周线看跌，右侧仅短线")

    space = assess_space(
        {"raw_close": close, "prior_highs": list(pack.get("prior_highs") or [])}
    )
    evidence["room"] = space.get("room")
    reasons: List[str] = []
    final_action = action
    if space.get("reason") == "room_tight":
        if final_action == "buy":
            final_action = "watch"
        reasons.append("room_tight")
        text = _join(text, "距前高不足5%，降为观察")

    position_short = bool(side == "right" and weekly_bear and final_action == "buy")
    from backend_core.recommend.smc_sweep_align import attach_sweep_to_evidence, join_sweep_summary

    sweep = pack.get("recent_bull_sweep") if isinstance(pack, dict) else None
    evidence = attach_sweep_to_evidence(evidence, sweep)
    if sweep:
        text = join_sweep_summary(text, sweep)
    return {
        "action": final_action,
        "summary": text,
        "stop_zone": zone,
        "reasons": reasons,
        "position_short": position_short,
        "evidence": evidence,
    }


def annotate_weekly_item(
    item: Dict[str, Any],
    weekly_event: Optional[Dict[str, Any]],
    *,
    gms_left: bool,
) -> Dict[str, Any]:
    """周观察池只加方向，不改成买入。"""
    out = dict(item)
    key = "" if not isinstance(weekly_event, dict) else str(weekly_event.get("event_key") or "")
    summary = str(out.get("summary") or "")
    tag = None
    if key in BULL_EVENT_KEYS:
        summary = _join(summary, "周线承接")
        tag = "weekly_hold"
        if gms_left:
            summary = _join(summary, "与 GMS 左侧同向")
    elif event_is_bearish(weekly_event):
        summary = _join(summary, "周线看跌，下周 GMS 右侧仅短线")
        tag = "weekly_bear"
    out["summary"] = summary
    out["action"] = "watch"
    evidence = dict(out.get("evidence") or {}) if isinstance(out.get("evidence"), dict) else {}
    evidence["gms_structure"] = {
        "tag": tag,
        "weekly_event_key": key or None,
        "gms_left_same_direction": bool(gms_left and tag == "weekly_hold"),
    }
    out["evidence"] = evidence
    return out


def annotate_monthly_item(item: Dict[str, Any], event_key: Optional[str]) -> Dict[str, Any]:
    """月线看涨给核心留一句；月线转空则核心降为卫星。没有事件则原样返回。"""
    out = dict(item)
    key = str(event_key or "")
    summary = str(out.get("summary") or "")
    if key in BULL_EVENT_KEYS and out.get("slot") == "core":
        out["summary"] = _join(summary, "月线结构未坏")
        out["monthly_structure"] = "bullish"
        return out
    if key in ("choch_bearish", "bos_bearish"):
        out["monthly_structure"] = "bearish"
        if out.get("slot") == "core":
            out["slot"] = "satellite"
            out["stance"] = "卫星观察"
            out["action"] = "watch"
            out["recommend_score"] = 18.0
            out["position_hint"] = "月线结构转空，不再作主题核心"
            out["summary"] = _join(summary, "月线结构转空，核心降为卫星")
        else:
            out["summary"] = _join(summary, "月线结构转空")
        return out
    return out


def _rollback(db: Session) -> None:
    try:
        db.rollback()
    except Exception:
        pass


def recent_trade_dates(db: Session, asof: str, n: int) -> List[str]:
    try:
        rows = db.execute(
            text(
                """
                SELECT DISTINCT CAST(date AS TEXT) AS d
                FROM historical_quotes
                WHERE CAST(date AS TEXT) <= :asof
                ORDER BY d DESC
                LIMIT :n
                """
            ),
            {"asof": str(asof)[:10], "n": int(n)},
        ).fetchall()
    except Exception:
        logger.exception("GMS结构对齐：交易日加载失败")
        _rollback(db)
        return [str(asof)[:10]] if asof else []
    dates = [str(row[0])[:10] for row in rows if row[0]]
    return dates or ([str(asof)[:10]] if asof else [])


def _event_from_row(row: Any) -> Dict[str, Any]:
    return {
        "trade_date": str(row[1])[:10] if row[1] else "",
        "event_key": row[2],
        "level": row[3],
        "close": row[4],
        "ob_dir": row[5],
        "ob_low": row[6],
        "ob_high": row[7],
        "fvg_dir": row[8],
        "fvg_low": row[9],
        "fvg_high": row[10],
    }


_EVENT_COLUMNS = """
    code, trade_date::text, event_key, level, close,
    nearest_ob_direction, nearest_ob_low, nearest_ob_high,
    nearest_fvg_direction, nearest_fvg_low, nearest_fvg_high
"""


def _keep_latest(rows: Sequence[Any], *, bull_only: bool) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        code = normalize_stock_code(row[0])
        if not code:
            continue
        event = _event_from_row(row)
        if bull_only and str(event.get("event_key") or "") not in BULL_EVENT_KEYS:
            continue
        prev = out.get(code)
        if prev is None or event["trade_date"] >= prev["trade_date"]:
            out[code] = event
    return out


def _query_events(db: Session, sql: str, params: Dict[str, Any], *, expanding: Sequence[str]) -> List[Any]:
    stmt = text(sql)
    for name in expanding:
        stmt = stmt.bindparams(bindparam(name, expanding=True))
    return list(db.execute(stmt, params).fetchall())


def load_gms_structure_context(
    db: Session,
    codes: Sequence[str],
    asof: str,
) -> Dict[str, Dict[str, Any]]:
    """按代码装载近 5 日看涨事件、最近日线/周线事件、前高和复权因子。"""
    norm = [normalize_stock_code(c) for c in codes if normalize_stock_code(c)]
    norm = list(dict.fromkeys(norm))
    if not norm or not asof:
        return {}
    day = str(asof)[:10]
    dates = recent_trade_dates(db, day, 5)
    recent: Dict[str, Dict[str, Any]] = {}
    latest: Dict[str, Dict[str, Any]] = {}
    weekly: Dict[str, Dict[str, Any]] = {}
    try:
        rows = _query_events(
            db,
            f"""
            SELECT {_EVENT_COLUMNS}
            FROM smc_structure_events
            WHERE market_type = 'CN'
              AND period = 'daily'
              AND trade_date IN :dates
              AND code IN :codes
              AND event_key IN :keys
            """,
            {"dates": dates, "codes": norm, "keys": list(BULL_EVENT_KEYS)},
            expanding=("dates", "codes", "keys"),
        )
        recent = _keep_latest(rows, bull_only=True)
    except Exception:
        logger.exception("GMS结构对齐：近端看涨事件加载失败")
        _rollback(db)

    try:
        rows = _query_events(
            db,
            f"""
            SELECT DISTINCT ON (code) {_EVENT_COLUMNS}
            FROM smc_structure_events
            WHERE market_type = 'CN'
              AND period = 'daily'
              AND trade_date <= CAST(:asof AS date)
              AND code IN :codes
            ORDER BY code, trade_date DESC
            """,
            {"asof": day, "codes": norm},
            expanding=("codes",),
        )
        latest = _keep_latest(rows, bull_only=False)
    except Exception:
        logger.exception("GMS结构对齐：最近日线事件加载失败")
        _rollback(db)

    friday = _closed_friday(db, day, dates)
    if friday:
        try:
            rows = _query_events(
                db,
                f"""
                SELECT DISTINCT ON (code) {_EVENT_COLUMNS}
                FROM smc_structure_events
                WHERE market_type = 'CN'
                  AND period = 'weekly'
                  AND trade_date <= CAST(:friday AS date)
                  AND code IN :codes
                ORDER BY code, trade_date DESC
                """,
                {"friday": friday, "codes": norm},
                expanding=("codes",),
            )
            weekly = _keep_latest(rows, bull_only=False)
        except Exception:
            logger.exception("GMS结构对齐：周线事件加载失败")
            _rollback(db)

    highs = _load_prior_highs(db, norm, day)
    factors = _load_factors(db, day, norm, recent, latest, weekly)
    from backend_core.recommend.smc_sweep_align import load_recent_bull_sweeps

    sweeps = load_recent_bull_sweeps(db, norm, day)
    out: Dict[str, Dict[str, Any]] = {}
    for code in norm:
        bull = recent.get(code)
        out[code] = {
            "recent_bull": bull,
            "same_day_choch": bool(
                bull
                and str(bull.get("event_key") or "") == "choch_bullish"
                and str(bull.get("trade_date") or "")[:10] == day
            ),
            "latest_daily": latest.get(code),
            "weekly": weekly.get(code),
            "prior_highs": list((highs.get(code) or {}).get("prior_highs") or []),
            "factors": factors.get(code) or {},
            "recent_bull_sweep": sweeps.get(code),
        }
    return out


def _closed_friday(db: Session, asof: str, dates: Sequence[str]) -> Optional[str]:
    try:
        from backend_core.analysis.smc_events.weekly_support import resolve_smc_weekly_target_friday

        from datetime import date, timedelta

        from backend_api.utils.trading_calendar_utils import load_market_holiday_dates

        wider = dates if len(dates) >= 20 else recent_trade_dates(db, asof, 40)
        day = date.fromisoformat(str(asof)[:10])
        holidays = load_market_holiday_dates(db, "CN", day, day + timedelta(days=10))
        return resolve_smc_weekly_target_friday(asof, wider, holidays=holidays)
    except Exception:
        logger.exception("GMS结构对齐：已收盘周解析失败")
        return None


def _load_prior_highs(db: Session, codes: Sequence[str], asof: str) -> Dict[str, Dict[str, Any]]:
    if not codes:
        return {}
    try:
        rows = _query_events(
            db,
            """
            SELECT code, date::text, high
            FROM (
                SELECT code, date, high,
                       ROW_NUMBER() OVER (
                           PARTITION BY code ORDER BY CAST(date AS TEXT) DESC
                       ) AS rn
                FROM historical_quotes
                WHERE code IN :codes
                  AND CAST(date AS TEXT) <= :asof
            ) q
            WHERE rn <= 21
            """,
            {"codes": list(codes), "asof": asof},
            expanding=("codes",),
        )
    except Exception:
        logger.exception("GMS结构对齐：前高加载失败")
        _rollback(db)
        return {}
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        code = normalize_stock_code(row[0])
        if not code:
            continue
        grouped.setdefault(code, []).append(
            {"date": str(row[1])[:10] if row[1] else "", "high": row[2]}
        )
    out: Dict[str, Dict[str, Any]] = {}
    for code, bars in grouped.items():
        prior = [bar.get("high") for bar in bars if bar["date"] < asof]
        out[code] = {"prior_highs": prior[-20:]}
    return out


def _load_factors(
    db: Session,
    asof: str,
    codes: Sequence[str],
    *event_maps: Dict[str, Dict[str, Any]],
) -> Dict[str, Dict[str, float]]:
    if not codes:
        return {}
    needed = {asof}
    for mapping in event_maps:
        for event in mapping.values():
            if isinstance(event, dict) and event.get("trade_date"):
                needed.add(str(event["trade_date"])[:10])
    try:
        latest_rows = _query_events(
            db,
            """
            SELECT DISTINCT ON (code) code, trade_date::text, adj_factor
            FROM stock_adj_factor
            WHERE code IN :codes
              AND trade_date <= CAST(:asof AS date)
            ORDER BY code, trade_date DESC
            """,
            {"codes": list(codes), "asof": asof},
            expanding=("codes",),
        )
        day_rows = _query_events(
            db,
            """
            SELECT code, trade_date::text, adj_factor
            FROM stock_adj_factor
            WHERE code IN :codes
              AND trade_date IN :days
            """,
            {"codes": list(codes), "days": list(needed)},
            expanding=("codes", "days"),
        )
    except Exception:
        logger.exception("GMS结构对齐：复权因子加载失败")
        _rollback(db)
        return {}
    out: Dict[str, Dict[str, float]] = {}
    for code, day, factor in list(latest_rows) + list(day_rows):
        try:
            value = float(factor)
        except (TypeError, ValueError):
            continue
        bucket = out.setdefault(normalize_stock_code(code), {})
        bucket[str(day)[:10]] = value
        if str(day)[:10] <= asof:
            prev = bucket.get("asof_day")
            if prev is None or str(day)[:10] >= prev:
                bucket["asof"] = value
                bucket["asof_day"] = str(day)[:10]
    return out


def load_weekly_events_for_codes(
    db: Session,
    asof: str,
    codes: Sequence[str],
) -> Dict[str, Dict[str, Any]]:
    norm = [normalize_stock_code(c) for c in codes if normalize_stock_code(c)]
    if not norm:
        return {}
    day = str(asof)[:10]
    dates = recent_trade_dates(db, day, 40)
    friday = _closed_friday(db, day, dates)
    if not friday:
        return {}
    try:
        rows = _query_events(
            db,
            f"""
            SELECT DISTINCT ON (code) {_EVENT_COLUMNS}
            FROM smc_structure_events
            WHERE market_type = 'CN'
              AND period = 'weekly'
              AND trade_date <= CAST(:friday AS date)
              AND code IN :codes
            ORDER BY code, trade_date DESC
            """,
            {"friday": friday, "codes": norm},
            expanding=("codes",),
        )
    except Exception:
        logger.exception("周推荐：周线结构事件加载失败")
        _rollback(db)
        return {}
    return _keep_latest(rows, bull_only=False)


def load_recent_gms_left_codes(db: Session, asof: str, codes: Sequence[str]) -> set:
    norm = {normalize_stock_code(c) for c in codes if normalize_stock_code(c)}
    if not norm:
        return set()
    try:
        from backend_api.models import GMSSignalTrace, GMSStrategyConfig
        from backend_core.recommend.candidates import _default_config_id

        cid = _default_config_id(db, GMSStrategyConfig)
        if cid is None:
            return set()
        dates = recent_trade_dates(db, str(asof)[:10], 5)
        rows = (
            db.query(GMSSignalTrace.code)
            .filter(
                GMSSignalTrace.date.in_(dates),
                GMSSignalTrace.config_id == int(cid),
                GMSSignalTrace.market_type == "CN",
                GMSSignalTrace.left_buy_signal.is_(True),
                GMSSignalTrace.code.in_(list(norm)),
            )
            .all()
        )
    except Exception:
        logger.exception("周推荐：近端 GMS 左侧加载失败")
        _rollback(db)
        return set()
    return {normalize_stock_code(row[0]) for row in rows if row and row[0]}


def apply_weekly_structure(db: Session, asof: str, items: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    codes = [str(it.get("code") or "") for it in items]
    events = load_weekly_events_for_codes(db, asof, codes)
    left_codes = load_recent_gms_left_codes(db, asof, codes)
    out = []
    for item in items:
        code = normalize_stock_code(item.get("code"))
        out.append(
            annotate_weekly_item(
                item,
                events.get(code),
                gms_left=code in left_codes,
            )
        )
    return out


def load_monthly_board_events(
    db: Session,
    asof: str,
    board_codes: Sequence[str],
) -> Dict[str, str]:
    """已收盘月的行业板块月线事件。对不上月末标签的旧事件不用。"""
    codes = [str(c).strip() for c in board_codes if str(c).strip()]
    if not codes or not asof:
        return {}
    day = str(asof)[:10]
    try:
        from backend_core.analysis.smc_events.monthly_support import (
            resolve_smc_monthly_target_month_end,
        )

        from datetime import date, timedelta

        from backend_api.utils.trading_calendar_utils import load_market_holiday_dates

        dates = recent_trade_dates(db, day, 40)
        asof_d = date.fromisoformat(day)
        if asof_d.month == 12:
            cal_end = date(asof_d.year, 12, 31)
        else:
            cal_end = date(asof_d.year, asof_d.month + 1, 1) - timedelta(days=1)
        holidays = load_market_holiday_dates(db, "CN", asof_d, cal_end)
        month_end = resolve_smc_monthly_target_month_end(day, dates, holidays=holidays)
    except Exception:
        logger.exception("月推荐：已收盘月解析失败")
        month_end = None
    if not month_end:
        return {}
    try:
        rows = _query_events(
            db,
            """
            SELECT code, event_key
            FROM smc_structure_events
            WHERE market_type = 'CN_IND'
              AND period = 'monthly'
              AND trade_date = CAST(:month_end AS date)
              AND code IN :codes
            """,
            {"month_end": month_end, "codes": codes},
            expanding=("codes",),
        )
    except Exception:
        logger.exception("月推荐：板块月线结构加载失败")
        _rollback(db)
        return {}
    return {str(row[0]): str(row[1]) for row in rows if row and row[0] and row[1]}
