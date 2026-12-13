"""结构资金清单生成。

四条思路各自落一行。策略买点不是入口。环境层沿用 context_layers。
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from backend_core.recommend.context_layers import (
    decide_context,
    event_is_bearish,
    load_daily_context,
    normalize_stock_code,
    snapshot_for_code,
)
from backend_core.recommend.env import (
    load_quotes_snapshot,
    load_stock_names,
    map_stocks_to_ths_industry,
    resolve_asof_date,
)
from backend_core.recommend.scoring import action_to_stance
from backend_core.recommend.structure_rules import (
    IDEA_NAMES,
    IDEA_PULLBACK,
    IDEA_ROTATION,
    IDEA_TURN,
    IDEA_WEEKLY,
    apply_environment,
    cap_idea_items,
    screen_row,
)
from backend_core.recommend.structure_store import upsert_structure_idea

logger = logging.getLogger(__name__)

_BULL_KEYS = ("choch_bullish", "bos_bullish")
_ROLE_BOARD_CAP = 30


def generate_structure_ideas(
    db: Session,
    *,
    asof_date: Optional[str] = None,
    persist: bool = True,
) -> Dict[str, Any]:
    asof = resolve_asof_date(db, asof_date)
    flow = _safe_flow(db, asof)
    by_board = flow.get("by_board") or {}
    boards = _boards_for(by_board, {"improve_bid", "left_ambush", "main_uptrend"})
    roles = _safe_roles(db, boards, by_board)
    dates = _recent_trade_dates(db, asof, 5)
    bull_events = _events_between(db, dates, _BULL_KEYS) if dates else {}
    turn_events = _events_on(db, asof, ("choch_bullish",))
    rs_map = _load_rs(db, asof, min_rating=None)
    high_rs = {code for code, rating in rs_map.items() if rating is not None and rating >= 80}
    friday = _closed_friday(db, asof)
    weekly_events = _latest_weekly(db, friday) if friday else {}
    daily_latest = _latest_daily_for_codes(
        db,
        asof,
        _union_codes(roles, bull_events, turn_events, high_rs, weekly_events),
    )

    industry_of = map_stocks_to_ths_industry(
        db,
        list(_union_codes(roles, bull_events, turn_events, high_rs, weekly_events)),
    )
    strategy_codes = _strategy_buy_codes(db, asof)
    codes = list(_union_codes(roles, bull_events, turn_events, high_rs, weekly_events))
    quotes = load_quotes_snapshot(db, codes, asof)
    price_volume = _load_price_volume(db, codes, asof)
    factors = _load_factors(
        db,
        asof,
        list(_union_codes(roles, bull_events, turn_events, high_rs, weekly_events)),
        daily_latest,
        weekly_events,
        bull_events,
        turn_events,
    )

    rows = _assemble_rows(
        asof=asof,
        by_board=by_board,
        roles=roles,
        bull_events=bull_events,
        turn_events=turn_events,
        weekly_events=weekly_events,
        daily_latest=daily_latest,
        rs_map=rs_map,
        high_rs=high_rs,
        industry_of=industry_of,
        quotes=quotes,
        factors=factors,
        strategy_codes=strategy_codes,
        price_volume=price_volume,
    )
    names = load_stock_names(db, [row["code"] for row in rows])
    context = _safe_context(db, [row["code"] for row in rows], [row.get("board_code") or "" for row in rows], asof)

    payloads = []
    for idea_key in (IDEA_ROTATION, IDEA_TURN, IDEA_PULLBACK, IDEA_WEEKLY):
        items = _finish_idea(idea_key, rows, names, quotes, context)
        summary = {
            "idea_key": idea_key,
            "idea_name": IDEA_NAMES[idea_key],
            "counts": {
                "executable": sum(1 for it in items if it.get("action") == "buy"),
                "watch": sum(1 for it in items if it.get("action") != "buy"),
            },
            "weekly_friday": friday,
            "disclaimer": "规则合成参考，非投资建议",
        }
        if persist:
            payloads.append(
                upsert_structure_idea(
                    db,
                    asof_date=asof,
                    idea_key=idea_key,
                    idea_name=IDEA_NAMES[idea_key],
                    items=items,
                    summary=summary,
                )
            )
        else:
            payloads.append(
                {
                    "asof_date": asof,
                    "idea_key": idea_key,
                    "idea_name": IDEA_NAMES[idea_key],
                    "items": items,
                    "summary": summary,
                }
            )
    return {"asof_date": asof, "ideas": payloads}


def _finish_idea(idea_key, rows, names, quotes, context) -> List[Dict[str, Any]]:
    finished: List[Dict[str, Any]] = []
    seen = set()
    for row in rows:
        screened = screen_row(idea_key, row)
        if not screened:
            continue
        code = row["code"]
        if code in seen:
            continue
        quote = quotes.get(code) or {}
        decision = decide_context(
            snapshot_for_code(context, code, row.get("board_code"), quote.get("close"))
        )
        action, reasons, position = apply_environment(
            idea_key,
            screened["action"],
            decision,
            weekly_bear=bool(screened.get("weekly_bear") or row.get("weekly_bear")),
        )
        reasons = list(dict.fromkeys(list(screened.get("reasons") or []) + reasons))
        zone = screened.get("zone") or {}
        if position:
            row_position = position
        elif action == "buy":
            row_position = "可执行"
        else:
            row_position = "观察"
        item = {
            "idea_key": idea_key,
            "idea_name": IDEA_NAMES[idea_key],
            "code": code,
            "name": names.get(code) or row.get("name"),
            "action": action,
            "stance": action_to_stance(action),
            "role": row.get("role") or "normal",
            "role_label": row.get("role_label") or "普通",
            "rs_rating": row.get("rs_rating"),
            "board_code": row.get("board_code"),
            "board_name": row.get("board_name"),
            "industry": row.get("board_name"),
            "signal_key": row.get("signal_key"),
            "signal_label": row.get("signal_label"),
            "buy_zone": (
                {"low": zone.get("low"), "high": zone.get("high"), "source": zone.get("source")}
                if zone.get("low") is not None
                else None
            ),
            "stop_zone": (
                {"price": zone.get("stop"), "source": zone.get("source")}
                if zone.get("stop") is not None
                else None
            ),
            "position_hint": row_position,
            "strategy_overlap": bool(row.get("strategy_overlap")),
            "constraint_reasons": reasons,
            "volume": screened.get("volume"),
            "space": screened.get("space"),
            "summary": _summary(IDEA_NAMES[idea_key], row, reasons, row.get("strategy_overlap")),
            "quote": {
                "close": quote.get("close"),
                "is_limit_up": quote.get("is_limit_up"),
            },
        }
        from backend_core.recommend.indicator_detail import build_structure_indicators

        trace = dict(row)
        trace.update(item)
        trace["is_limit_up"] = bool(quote.get("is_limit_up"))
        item["indicators"] = build_structure_indicators(
            trace,
            decision,
            zone,
            reasons,
            action=action,
            position=row_position,
        )
        finished.append(item)
        seen.add(code)
    return cap_idea_items(finished)


def _summary(name: str, row: Dict[str, Any], reasons: Sequence[str], overlap: bool) -> str:
    bits = [name]
    if row.get("signal_label"):
        bits.append(str(row["signal_label"]))
    if row.get("event_key"):
        bits.append(str(row["event_key"]))
    if overlap:
        bits.append("同时有策略买点")
    if reasons:
        from backend_core.recommend.indicator_detail import REASON_ZH

        bits.append("、".join(REASON_ZH.get(str(reason), str(reason)) for reason in list(reasons)[:4]))
    return "；".join(bits)


def _assemble_rows(**kwargs) -> List[Dict[str, Any]]:
    asof = kwargs["asof"]
    by_board = kwargs["by_board"]
    roles = kwargs["roles"]
    industry_of = kwargs["industry_of"]
    quotes = kwargs["quotes"]
    factors = kwargs["factors"]
    rs_map = kwargs["rs_map"]
    strategy_codes = kwargs["strategy_codes"]
    merged: Dict[str, Dict[str, Any]] = {}

    def touch(code: str, board_code: Optional[str], event: Optional[Dict[str, Any]], weekly: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        code = normalize_stock_code(code)
        slot = merged.get(code)
        if slot is None:
            ind = industry_of.get(code) or {}
            bc = board_code or ind.get("board_code")
            flow = by_board.get(str(bc or "")) or {}
            role = roles.get(code) or {}
            quote = quotes.get(code) or {}
            slot = {
                "code": code,
                "name": role.get("name"),
                "board_code": bc,
                "board_name": (role.get("board_name") or ind.get("board_name") or flow.get("board_name")),
                "role": role.get("role"),
                "role_label": role.get("role_label"),
                "signal_key": flow.get("signal_key"),
                "signal_label": flow.get("signal_label"),
                "rs_rating": rs_map.get(code),
                "is_limit_up": bool(quote.get("is_limit_up")),
                "strategy_overlap": code in strategy_codes,
                "raw_close": quote.get("close"),
            }
            _copy_price_volume(slot, (kwargs.get("price_volume") or {}).get(code))
            merged[code] = slot
        if event:
            _copy_event(slot, event, prefix="")
            slot["compare_close"] = _compare_close(asof, quote_close=slot.get("raw_close"), event=event, factors=factors.get(code) or {})
        if weekly:
            slot["weekly_event_key"] = weekly.get("event_key")
            slot["weekly_bear"] = event_is_bearish(weekly)
            if not slot.get("ob_low"):
                _copy_event(slot, weekly, prefix="")
            slot["compare_close"] = slot.get("compare_close") or _compare_close(
                asof, quote_close=slot.get("raw_close"), event=weekly, factors=factors.get(code) or {}
            )
        return slot

    for code, event in kwargs["bull_events"].items():
        ind = industry_of.get(normalize_stock_code(code)) or {}
        touch(code, ind.get("board_code"), event)
    for code, role in roles.items():
        touch(code, role.get("board_code"), kwargs["bull_events"].get(code) or kwargs["daily_latest"].get(code))
    for code, event in kwargs["turn_events"].items():
        ind = industry_of.get(normalize_stock_code(code)) or {}
        slot = touch(code, ind.get("board_code"), event)
        weekly = kwargs["weekly_events"].get(normalize_stock_code(code))
        if weekly and event_is_bearish(weekly):
            slot["weekly_bear"] = True
    for code in kwargs["high_rs"]:
        ind = industry_of.get(code) or {}
        latest = kwargs["daily_latest"].get(code)
        touch(code, ind.get("board_code"), latest)
    for code, weekly in kwargs["weekly_events"].items():
        ind = industry_of.get(normalize_stock_code(code)) or {}
        slot = touch(code, ind.get("board_code"), None, weekly)
        daily = kwargs["daily_latest"].get(normalize_stock_code(code))
        if daily:
            slot["daily_bearish"] = event_is_bearish(daily)
            slot["daily_ob_dir"] = daily.get("ob_dir")
            slot["daily_ob_low"] = daily.get("ob_low")
            slot["daily_ob_high"] = daily.get("ob_high")
            slot["daily_fvg_dir"] = daily.get("fvg_dir")
            slot["daily_fvg_low"] = daily.get("fvg_low")
            slot["daily_fvg_high"] = daily.get("fvg_high")
            if slot.get("compare_close") is None:
                slot["compare_close"] = _compare_close(
                    asof, quote_close=slot.get("raw_close"), event=weekly, factors=factors.get(code) or {}
                )
    return list(merged.values())


def _copy_event(slot: Dict[str, Any], event: Dict[str, Any], prefix: str) -> None:
    slot["event_key"] = event.get("event_key")
    slot["level"] = event.get("level")
    slot["event_date"] = event.get("trade_date")
    slot["ob_dir"] = event.get("ob_dir")
    slot["ob_low"] = event.get("ob_low")
    slot["ob_high"] = event.get("ob_high")
    slot["fvg_dir"] = event.get("fvg_dir")
    slot["fvg_low"] = event.get("fvg_low")
    slot["fvg_high"] = event.get("fvg_high")
    slot["event_close"] = event.get("close")


def _compare_close(asof: str, *, quote_close: Any, event: Dict[str, Any], factors: Dict[str, Any]) -> Any:
    event_day = str(event.get("trade_date") or "")[:10]
    if event_day == asof and event.get("close") is not None:
        return event.get("close")
    if quote_close is None:
        return event.get("close")
    f_asof = factors.get("asof")
    f_event = factors.get(event_day)
    try:
        if f_asof and f_event and float(f_event) > 0:
            return float(quote_close) * float(f_asof) / float(f_event)
    except (TypeError, ValueError):
        pass
    return quote_close


def _copy_price_volume(slot: Dict[str, Any], payload: Optional[Dict[str, Any]]) -> None:
    payload = payload or {}
    slot["open"] = payload.get("open")
    slot["asof_volume"] = payload.get("volume")
    slot["prior_volumes"] = list(payload.get("prior_volumes") or [])
    slot["prior_highs"] = list(payload.get("prior_highs") or [])
    if slot.get("raw_close") is None and payload.get("close") is not None:
        slot["raw_close"] = payload.get("close")


def _load_price_volume(db: Session, codes: Sequence[str], asof: str) -> Dict[str, Dict[str, Any]]:
    """截至日未复权开收与成交量，以及此前最多 20 个交易日的成交量和最高价。"""
    if not codes:
        return {}
    try:
        rows = db.execute(
            text(
                """
                SELECT code, date::text, open, high, close, volume
                FROM (
                    SELECT code, date, open, high, close, volume,
                           ROW_NUMBER() OVER (
                               PARTITION BY code ORDER BY CAST(date AS TEXT) DESC
                           ) AS rn
                    FROM historical_quotes
                    WHERE code IN :codes
                      AND CAST(date AS TEXT) <= :asof
                ) q
                WHERE rn <= 21
                """
            ).bindparams(bindparam("codes", expanding=True)),
            {"codes": list(set(codes)), "asof": asof},
        ).fetchall()
    except Exception:
        logger.exception("结构资金：量能与空间行情加载失败")
        _rollback(db)
        return {}

    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        code = normalize_stock_code(row[0])
        if not code:
            continue
        grouped.setdefault(code, []).append(
            {
                "date": str(row[1])[:10] if row[1] else "",
                "open": _num(row[2]),
                "high": _num(row[3]),
                "close": _num(row[4]),
                "volume": _num(row[5]),
            }
        )
    out: Dict[str, Dict[str, Any]] = {}
    for code, bars in grouped.items():
        bars.sort(key=lambda item: item["date"])
        prior = [item for item in bars if item["date"] < asof][-20:]
        today = next((item for item in bars if item["date"] == asof), None)
        out[code] = {
            "open": None if today is None else today.get("open"),
            "close": None if today is None else today.get("close"),
            "volume": None if today is None else today.get("volume"),
            "prior_volumes": [item.get("volume") for item in prior],
            "prior_highs": [item.get("high") for item in prior],
        }
    return out


def _num(value: Any) -> Optional[float]:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _union_codes(*maps: Dict[str, Any]) -> set:
    codes = set()
    for item in maps:
        for key in item:
            norm = normalize_stock_code(key)
            if norm:
                codes.add(norm)
    return codes


def _boards_for(by_board: Dict[str, Dict[str, Any]], keys: set) -> List[str]:
    found = []
    for code, item in by_board.items():
        if str(item.get("signal_key") or "") in keys:
            found.append(str(code))
    return found[:_ROLE_BOARD_CAP]


def _safe_flow(db: Session, asof: str) -> Dict[str, Any]:
    try:
        from backend_core.recommend.context_layers import _load_industry_flow_rotation

        return _load_industry_flow_rotation(db, asof)
    except Exception:
        logger.exception("结构资金：行业资金轮动加载失败")
        _rollback(db)
        return {"by_board": {}, "breadth": {}}


def _safe_roles(db: Session, boards: Sequence[str], by_board: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    try:
        from backend_core.board_roles.service import fetch_board_roles_payload
    except Exception:
        logger.exception("结构资金：角色模块不可用")
        return out
    for board_code in boards:
        flow = by_board.get(board_code) or {}
        try:
            payload = fetch_board_roles_payload(
                db,
                board_type="industry",
                board_code=board_code,
                board_code_source="tonghuashun",
                board_name=flow.get("board_name"),
            )
        except Exception:
            logger.exception("结构资金：板块角色失败 %s", board_code)
            _rollback(db)
            continue
        for stock in (payload or {}).get("stocks") or []:
            role = str(stock.get("board_role") or "")
            if role not in ("leader", "mid"):
                continue
            code = normalize_stock_code(stock.get("code"))
            if not code or code in out:
                continue
            out[code] = {
                "role": role,
                "role_label": stock.get("board_role_label") or ("龙头" if role == "leader" else "中军"),
                "name": stock.get("name"),
                "board_code": board_code,
                "board_name": flow.get("board_name"),
            }
    return out


def _safe_context(db, codes, boards, asof) -> Dict[str, Any]:
    try:
        return load_daily_context(db, codes, boards, asof)
    except Exception:
        logger.exception("结构资金：环境层加载失败")
        _rollback(db)
        return {}


def _rollback(db: Session) -> None:
    try:
        db.rollback()
    except Exception:
        pass


def _recent_trade_dates(db: Session, asof: str, n: int) -> List[str]:
    try:
        rows = db.execute(
            text(
                """
                SELECT DISTINCT CAST(date AS TEXT)
                FROM historical_quotes
                WHERE CAST(date AS TEXT) <= :asof
                ORDER BY 1 DESC
                LIMIT :n
                """
            ),
            {"asof": asof, "n": int(n)},
        ).fetchall()
    except Exception:
        logger.exception("结构资金：交易日加载失败")
        _rollback(db)
        return [asof]
    dates = [str(row[0])[:10] for row in rows if row[0]]
    return dates or [asof]


def _event_select(where: str) -> str:
    return f"""
        SELECT code, trade_date::text, event_key, level, close,
               nearest_ob_direction, nearest_ob_low, nearest_ob_high,
               nearest_fvg_direction, nearest_fvg_low, nearest_fvg_high
        FROM smc_structure_events
        WHERE market_type = 'CN'
          AND {where}
    """


def _row_event(row: Any) -> Dict[str, Any]:
    return {
        "trade_date": str(row[1])[:10],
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


def _events_between(db: Session, dates: Sequence[str], keys: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    if not dates:
        return {}
    try:
        rows = db.execute(
            text(
                _event_select("period = 'daily' AND trade_date IN :dates AND event_key IN :keys")
            ).bindparams(
                bindparam("dates", expanding=True),
                bindparam("keys", expanding=True),
            ),
            {"dates": list(dates), "keys": list(keys)},
        ).fetchall()
    except Exception:
        logger.exception("结构资金：区间 SMC 加载失败")
        _rollback(db)
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        code = normalize_stock_code(row[0])
        event = _row_event(row)
        prev = out.get(code)
        if prev is None or event["trade_date"] >= prev["trade_date"]:
            out[code] = event
    return out


def _events_on(db: Session, asof: str, keys: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    return _events_between(db, [asof], keys)


def _latest_daily_for_codes(db: Session, asof: str, codes: set) -> Dict[str, Dict[str, Any]]:
    if not codes:
        return {}
    try:
        rows = db.execute(
            text(
                """
                SELECT DISTINCT ON (code)
                       code, trade_date::text, event_key, level, close,
                       nearest_ob_direction, nearest_ob_low, nearest_ob_high,
                       nearest_fvg_direction, nearest_fvg_low, nearest_fvg_high
                FROM smc_structure_events
                WHERE market_type = 'CN'
                  AND period = 'daily'
                  AND trade_date <= CAST(:asof AS date)
                  AND code IN :codes
                ORDER BY code, trade_date DESC
                """
            ).bindparams(bindparam("codes", expanding=True)),
            {"asof": asof, "codes": list(codes)},
        ).fetchall()
    except Exception:
        logger.exception("结构资金：最近日线 SMC 加载失败")
        _rollback(db)
        return {}
    return {normalize_stock_code(row[0]): _row_event(row) for row in rows}


def _latest_weekly(db: Session, friday: str) -> Dict[str, Dict[str, Any]]:
    start = ( _parse(friday) - timedelta(days=120) ).isoformat()
    try:
        rows = db.execute(
            text(
                """
                SELECT DISTINCT ON (code)
                       code, trade_date::text, event_key, level, close,
                       nearest_ob_direction, nearest_ob_low, nearest_ob_high,
                       nearest_fvg_direction, nearest_fvg_low, nearest_fvg_high
                FROM smc_structure_events
                WHERE market_type = 'CN'
                  AND period = 'weekly'
                  AND trade_date <= CAST(:friday AS date)
                  AND trade_date >= CAST(:start AS date)
                ORDER BY code, trade_date DESC
                """
            ),
            {"friday": friday, "start": start},
        ).fetchall()
    except Exception:
        logger.exception("结构资金：周线 SMC 加载失败")
        _rollback(db)
        return {}
    out = {}
    for row in rows:
        event = _row_event(row)
        if event["event_key"] not in _BULL_KEYS and not event_is_bearish(event):
            continue
        out[normalize_stock_code(row[0])] = event
    return out


def _parse(value: str):
    from datetime import date

    return date.fromisoformat(str(value)[:10])


def _closed_friday(db: Session, asof: str) -> Optional[str]:
    try:
        from backend_core.analysis.smc_events.weekly_support import resolve_smc_weekly_target_friday

        from backend_api.utils.trading_calendar_utils import load_market_holiday_dates

        dates = _recent_trade_dates(db, asof, 40)
        day = _parse(asof)
        holidays = load_market_holiday_dates(db, "CN", day, day + timedelta(days=10))
        return resolve_smc_weekly_target_friday(asof, dates, holidays=holidays)
    except Exception:
        logger.exception("结构资金：已收盘周解析失败")
        return None


def _load_rs(db: Session, asof: str, min_rating: Optional[float]) -> Dict[str, Optional[float]]:
    start = (_parse(asof) - timedelta(days=20)).isoformat()
    try:
        rows = db.execute(
            text(
                """
                SELECT DISTINCT ON (code) code, rs_rating
                FROM rs_ratings
                WHERE market_type = 'CN'
                  AND date <= :asof
                  AND date >= :start
                  AND rs_rating IS NOT NULL
                ORDER BY code, date DESC
                """
            ),
            {"asof": asof, "start": start},
        ).fetchall()
    except Exception:
        logger.exception("结构资金：RS 加载失败")
        _rollback(db)
        return {}
    out: Dict[str, Optional[float]] = {}
    for code, rating in rows:
        try:
            value = float(rating)
        except (TypeError, ValueError):
            continue
        if min_rating is not None and value < min_rating:
            continue
        out[normalize_stock_code(code)] = value
    return out


def _load_factors(db, asof, codes, *event_maps) -> Dict[str, Dict[str, float]]:
    if not codes:
        return {}
    needed = {asof}
    for mapping in event_maps:
        for event in mapping.values():
            if isinstance(event, dict) and event.get("trade_date"):
                needed.add(str(event["trade_date"])[:10])
    try:
        latest_rows = db.execute(
            text(
                """
                SELECT DISTINCT ON (code) code, trade_date::text, adj_factor
                FROM stock_adj_factor
                WHERE code IN :codes
                  AND trade_date <= CAST(:asof AS date)
                ORDER BY code, trade_date DESC
                """
            ).bindparams(bindparam("codes", expanding=True)),
            {"codes": list(codes), "asof": asof},
        ).fetchall()
        day_rows = db.execute(
            text(
                """
                SELECT code, trade_date::text, adj_factor
                FROM stock_adj_factor
                WHERE code IN :codes
                  AND trade_date IN :days
                """
            ).bindparams(
                bindparam("codes", expanding=True),
                bindparam("days", expanding=True),
            ),
            {"codes": list(codes), "days": list(needed)},
        ).fetchall()
    except Exception:
        logger.exception("结构资金：复权因子加载失败")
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


def _strategy_buy_codes(db: Session, asof: str) -> set:
    try:
        from backend_core.recommend.candidates import collect_strategy_buy_candidates

        grouped = collect_strategy_buy_candidates(db, asof)
    except Exception:
        logger.exception("结构资金：策略买点重叠加载失败")
        _rollback(db)
        return set()
    codes = set()
    for rows in (grouped or {}).values():
        for row in rows or []:
            code = normalize_stock_code((row or {}).get("code"))
            if code:
                codes.add(code)
    return codes
