"""日报环境层：风格指数、板块闸门、资金×轮动、SMC。

全市场仓位仍由沪深300立场与 E_slope 决定。
本模块只给单只候选追加降级理由、资金确认加分和证据，不另造买点。
任一数据源失败都跳过，不猜。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Optional, Sequence

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from backend_core.board_gates.config import GATE_ALLOC, GATE_AVOID, GATE_WATCH
from backend_core.recommend.config import MARKET_INDEX_CODE

logger = logging.getLogger(__name__)

_BEAR_EVENT_KEYS = frozenset({"choch_bearish", "bos_bearish"})

# (代码前缀, 风格指数 ts_code, 名称)
_STYLE_RULES = (
    (("688", "689"), "000688.SH", "科创50"),
    (("300", "301"), "399006.SZ", "创业板指"),
    (("000", "001", "002", "003"), "399001.SZ", "深证成指"),
    (("600", "601", "602", "603", "605"), "000001.SH", "上证指数"),
)

_DOWNGRADE_NOTES = {
    "board_gate_avoid": "行业闸门回避，降为观察",
    "board_gate_watch": "行业闸门观望，降为观察",
    "flow_rotation_risk": "资金与相对轮动发出风险信号，降为观察",
    "style_index_bear": "所属风格指数偏空，降为观察",
    "style_smc_bear": "风格指数当日看跌结构，降为观察",
    "stock_smc_bear": "个股当日看跌结构，降为观察",
    "below_bull_ob": "收盘跌破看涨订单块，降为观察",
    "stock_flow_out": "个股主力净流出，降为观察",
}


def normalize_stock_code(code: object) -> str:
    s = str(code or "").strip()
    if s.isdigit() and len(s) < 6:
        return s.zfill(6)
    return s


def resolve_style_index(code: object) -> Optional[Dict[str, str]]:
    """按上市板别返回风格指数。北证等未覆盖代码返回 None。"""
    c = normalize_stock_code(code)
    if len(c) != 6 or not c.isdigit():
        return None
    for prefixes, ts_code, name in _STYLE_RULES:
        if c.startswith(prefixes):
            return {"ts_code": ts_code, "name": name}
    return None


def stance_from_closes(closes_newest_first: Sequence[Any]) -> str:
    """与大盘立场同一口径：收盘相对 MA20，再看近 5 日方向。"""
    closes: List[float] = []
    for value in closes_newest_first:
        try:
            closes.append(float(value))
        except (TypeError, ValueError):
            continue
    if len(closes) < 5:
        return "neutral"
    asc = list(reversed(closes))
    window = asc[-20:] if len(asc) >= 20 else asc
    ma20 = sum(window) / len(window)
    last = asc[-1]
    prev = asc[-5] if len(asc) >= 5 else asc[0]
    if last >= ma20 and last >= prev:
        return "bull"
    if last < ma20 and last < prev:
        return "bear"
    return "neutral"


def event_is_bearish(event: Optional[Dict[str, Any]]) -> bool:
    if not event:
        return False
    return str(event.get("event_key") or "") in _BEAR_EVENT_KEYS


def close_below_bull_ob(close: Any, event: Optional[Dict[str, Any]]) -> bool:
    if not event or close is None:
        return False
    if str(event.get("nearest_ob_direction") or "") != "bullish":
        return False
    low = event.get("nearest_ob_low")
    if low is None:
        return False
    try:
        return float(close) < float(low)
    except (TypeError, ValueError):
        return False


def ob_buy_stop(event: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """看涨订单块补买区与失效位。没有完整上下沿时不补。"""
    if not event:
        return None
    if str(event.get("nearest_ob_direction") or "") != "bullish":
        return None
    low = event.get("nearest_ob_low")
    high = event.get("nearest_ob_high")
    if low is None or high is None:
        return None
    try:
        lo = float(low)
        hi = float(high)
    except (TypeError, ValueError):
        return None
    if lo <= 0 or hi <= 0:
        return None
    if lo > hi:
        lo, hi = hi, lo
    return {
        "buy_zone": {"low": round(lo, 4), "high": round(hi, 4), "source": "smc_ob"},
        "stop_zone": {"price": round(lo * 0.99, 4), "source": "smc_ob"},
    }


def flow_breadth_defense(
    in_count: int,
    out_count: int,
    alert_count: int,
    support_count: int,
) -> bool:
    """净流出家数更多，且兑现/退潮名单盖过主升/改善承接。"""
    return int(out_count) > int(in_count) and int(alert_count) > int(support_count)


def decide_context(snapshot: Dict[str, Any]) -> Dict[str, Any]:
    """纯规则。缺字段视为未覆盖，不降级。"""
    reasons: List[str] = []
    notes: List[str] = []
    gate_short = str(snapshot.get("gate_short") or "")
    gate_mid = str(snapshot.get("gate_mid") or "")
    if gate_short == GATE_AVOID:
        reasons.append("board_gate_avoid")
    elif gate_short == GATE_WATCH:
        reasons.append("board_gate_watch")
    if str(snapshot.get("flow_level") or "") == "risk":
        reasons.append("flow_rotation_risk")
    if snapshot.get("style_stance") == "bear":
        reasons.append("style_index_bear")
    if snapshot.get("style_smc_bear"):
        reasons.append("style_smc_bear")
    if snapshot.get("stock_smc_bear"):
        reasons.append("stock_smc_bear")
    if snapshot.get("below_bull_ob"):
        reasons.append("below_bull_ob")
    if snapshot.get("stock_flow_out"):
        reasons.append("stock_flow_out")
    for key in reasons:
        note = _DOWNGRADE_NOTES.get(key)
        if note:
            notes.append(note)
    short_only = gate_mid == GATE_AVOID and gate_short == GATE_ALLOC
    return {
        "reasons": reasons,
        "downgrade": bool(reasons),
        "notes": notes,
        "flow_align": str(snapshot.get("flow_level") or "") == "strong",
        "short_only": short_only,
        "evidence": {
            "style_index": snapshot.get("style_index"),
            "style_stance": snapshot.get("style_stance"),
            "style_smc_bear": bool(snapshot.get("style_smc_bear")),
            "gate_short": gate_short or None,
            "gate_mid": gate_mid or None,
            "signal_key": snapshot.get("signal_key"),
            "signal_label": snapshot.get("signal_label"),
            "signal_level": snapshot.get("flow_level") or None,
            "stock_smc_bear": bool(snapshot.get("stock_smc_bear")),
            "below_bull_ob": bool(snapshot.get("below_bull_ob")),
            "stock_flow_out": bool(snapshot.get("stock_flow_out")),
            "stock_flow": snapshot.get("stock_flow"),
            "short_only": short_only,
        },
    }


def _rollback(db: Session) -> None:
    try:
        db.rollback()
    except Exception:
        pass


def _market_ts_code() -> str:
    from backend_core.analysis.index_bars import to_index_ts_code

    return to_index_ts_code(MARKET_INDEX_CODE or "000300")


def _load_index_stances(
    db: Session, asof: str, ts_codes: Sequence[str]
) -> Dict[str, str]:
    codes = [str(c).strip() for c in ts_codes if str(c).strip()]
    if not codes:
        return {}
    rows = db.execute(
        text(
            """
            SELECT ts_code, close
            FROM (
                SELECT ts_code, close,
                       ROW_NUMBER() OVER (
                           PARTITION BY ts_code ORDER BY trade_date DESC
                       ) AS rn
                FROM index_historical_quotes
                WHERE ts_code IN :codes
                  AND trade_date <= CAST(:asof AS date)
                  AND close IS NOT NULL
            ) t
            WHERE rn <= 30
            ORDER BY ts_code, rn ASC
            """
        ).bindparams(bindparam("codes", expanding=True)),
        {"codes": codes, "asof": asof},
    ).fetchall()
    grouped: Dict[str, List[Any]] = {}
    for ts_code, close in rows:
        grouped.setdefault(str(ts_code), []).append(close)
    return {code: stance_from_closes(closes) for code, closes in grouped.items()}


def _load_smc_events(
    db: Session,
    asof: str,
    *,
    stock_codes: Sequence[str],
    index_codes: Sequence[str],
) -> Dict[str, Dict[str, Any]]:
    stocks = [normalize_stock_code(c) for c in stock_codes if normalize_stock_code(c)]
    indexes = [str(c).strip() for c in index_codes if str(c).strip()]
    out: Dict[str, Dict[str, Any]] = {}
    if stocks:
        rows = db.execute(
            text(
                """
                SELECT code, event_key, direction,
                       nearest_ob_direction, nearest_ob_low, nearest_ob_high
                FROM smc_structure_events
                WHERE trade_date = CAST(:td AS date)
                  AND period = 'daily'
                  AND market_type = 'CN'
                  AND code IN :codes
                """
            ).bindparams(bindparam("codes", expanding=True)),
            {"td": asof, "codes": stocks},
        ).fetchall()
        for row in rows:
            out[str(row[0])] = _event_dict(row)
    if indexes:
        rows = db.execute(
            text(
                """
                SELECT code, event_key, direction,
                       nearest_ob_direction, nearest_ob_low, nearest_ob_high
                FROM smc_structure_events
                WHERE trade_date = CAST(:td AS date)
                  AND period = 'daily'
                  AND market_type = 'CN_IDX'
                  AND code IN :codes
                """
            ).bindparams(bindparam("codes", expanding=True)),
            {"td": asof, "codes": indexes},
        ).fetchall()
        for row in rows:
            out[f"IDX:{row[0]}"] = _event_dict(row)
    return out


def _event_dict(row: Any) -> Dict[str, Any]:
    return {
        "event_key": row[1],
        "direction": row[2],
        "nearest_ob_direction": row[3],
        "nearest_ob_low": row[4],
        "nearest_ob_high": row[5],
    }


def _load_board_gates(
    db: Session, asof: str, board_codes: Sequence[str]
) -> Dict[str, Dict[str, Any]]:
    codes = [str(c).strip() for c in board_codes if str(c).strip()]
    if not codes:
        return {}
    rows = db.execute(
        text(
            """
            SELECT DISTINCT ON (board_code)
                   board_code, short_state, midlong_state
            FROM board_gate_daily
            WHERE board_kind = 'industry'
              AND board_code_source = 'tonghuashun'
              AND board_code IN :codes
              AND trade_date <= CAST(:asof AS date)
            ORDER BY board_code, trade_date DESC
            """
        ).bindparams(bindparam("codes", expanding=True)),
        {"codes": codes, "asof": asof},
    ).fetchall()
    return {
        str(row[0]): {"short_state": row[1], "midlong_state": row[2]}
        for row in rows
    }


def _load_stock_flow(
    db: Session, asof: str, codes: Sequence[str]
) -> Dict[str, float]:
    norm = [normalize_stock_code(c) for c in codes if normalize_stock_code(c)]
    if not norm:
        return {}
    rows = db.execute(
        text(
            """
            SELECT code, main_net_inflow
            FROM stock_fund_flow_em_daily
            WHERE trade_date = :asof
              AND code IN :codes
            """
        ).bindparams(bindparam("codes", expanding=True)),
        {"asof": asof, "codes": norm},
    ).fetchall()
    out: Dict[str, float] = {}
    for code, net in rows:
        if net is None:
            continue
        try:
            out[normalize_stock_code(code)] = float(net)
        except (TypeError, ValueError):
            continue
    return out


def _load_industry_flow_rotation(db: Session, asof: str) -> Dict[str, Any]:
    from backend_api.utils.board_flow_bubbles import build_fund_bubbles
    from backend_api.utils.board_rotation import fetch_industry_rotation

    rows = db.execute(
        text(
            """
            SELECT board_code, board_name, change_percent,
                   inflow_amount, outflow_amount, main_net_inflow
            FROM board_fund_flow_daily
            WHERE board_kind = 'industry'
              AND board_code_source = 'tonghuashun'
              AND trade_date = CAST(:asof AS date)
            """
        ),
        {"asof": asof},
    ).mappings().all()
    rotation = fetch_industry_rotation(db, asof=asof, board_kind="industry")
    bubbles = build_fund_bubbles(
        asof, rows, board_kind="industry", rotation=rotation
    )
    summary = bubbles.get("flow_rotation") or {}
    alerts = summary.get("alerts") or []
    supports = summary.get("supports") or []
    breadth = {
        "in_count": int(bubbles.get("in_count") or 0),
        "out_count": int(bubbles.get("out_count") or 0),
        "alert_count": len(alerts),
        "support_count": len(supports),
        "quadrant_counts": summary.get("quadrant_counts") or {},
    }
    breadth["defense"] = flow_breadth_defense(
        breadth["in_count"],
        breadth["out_count"],
        breadth["alert_count"],
        breadth["support_count"],
    )
    by_board = {
        str(item.get("board_code")): item
        for item in (bubbles.get("items") or [])
        if item.get("board_code")
    }
    return {"by_board": by_board, "breadth": breadth}


def load_daily_context(
    db: Session,
    codes: Sequence[str],
    board_codes: Sequence[str],
    asof_date: str,
) -> Dict[str, Any]:
    """批量装载。单段失败只记日志，其余照常返回。"""
    asof = str(asof_date or "")[:10]
    stock_codes = [normalize_stock_code(c) for c in codes if normalize_stock_code(c)]
    style_of: Dict[str, Dict[str, str]] = {}
    index_needed = {_market_ts_code()}
    for code in stock_codes:
        style = resolve_style_index(code)
        if style:
            style_of[code] = style
            index_needed.add(style["ts_code"])

    index_stances: Dict[str, str] = {}
    try:
        index_stances = _load_index_stances(db, asof, sorted(index_needed))
    except Exception:
        logger.exception("推荐风格指数立场加载失败")
        _rollback(db)

    events: Dict[str, Dict[str, Any]] = {}
    try:
        events = _load_smc_events(
            db,
            asof,
            stock_codes=stock_codes,
            index_codes=sorted(index_needed),
        )
    except Exception:
        logger.exception("推荐 SMC 事件加载失败")
        _rollback(db)

    gates: Dict[str, Dict[str, Any]] = {}
    try:
        gates = _load_board_gates(db, asof, board_codes)
    except Exception:
        logger.exception("推荐板块闸门加载失败")
        _rollback(db)

    stock_flow: Dict[str, float] = {}
    try:
        stock_flow = _load_stock_flow(db, asof, stock_codes)
    except Exception:
        logger.exception("推荐个股资金加载失败")
        _rollback(db)

    flow: Dict[str, Any] = {"by_board": {}, "breadth": {}}
    try:
        flow = _load_industry_flow_rotation(db, asof)
    except Exception:
        logger.exception("推荐资金气泡/相对轮动加载失败")
        _rollback(db)

    market_ts = _market_ts_code()
    market_event = events.get(f"IDX:{market_ts}")
    by_code: Dict[str, Dict[str, Any]] = {}
    for code in stock_codes:
        style = style_of.get(code)
        style_ts = (style or {}).get("ts_code")
        by_code[code] = {
            "style_index": style,
            "style_stance": index_stances.get(style_ts) if style_ts else None,
            "style_smc_bear": event_is_bearish(events.get(f"IDX:{style_ts}")) if style_ts else False,
            "stock_event": events.get(code),
            "stock_smc_bear": event_is_bearish(events.get(code)),
            "stock_flow": stock_flow.get(code),
        }
    return {
        "asof": asof,
        "market_ts_code": market_ts,
        "market_stance_index": index_stances.get(market_ts),
        "market_smc_bear": event_is_bearish(market_event),
        "index_stances": index_stances,
        "gates": gates,
        "flow_by_board": flow.get("by_board") or {},
        "flow_breadth": flow.get("breadth") or {},
        "by_code": by_code,
    }


def snapshot_for_code(
    bundle: Dict[str, Any],
    code: str,
    board_code: Optional[str],
    close: Any,
) -> Dict[str, Any]:
    slot = (bundle.get("by_code") or {}).get(normalize_stock_code(code)) or {}
    gate = (bundle.get("gates") or {}).get(str(board_code or "")) or {}
    flow_item = (bundle.get("flow_by_board") or {}).get(str(board_code or "")) or {}
    event = slot.get("stock_event")
    net = slot.get("stock_flow")
    return {
        "style_index": slot.get("style_index"),
        "style_stance": slot.get("style_stance"),
        "style_smc_bear": bool(slot.get("style_smc_bear")),
        "gate_short": gate.get("short_state"),
        "gate_mid": gate.get("midlong_state"),
        "flow_level": flow_item.get("signal_level"),
        "signal_key": flow_item.get("signal_key"),
        "signal_label": flow_item.get("signal_label"),
        "stock_smc_bear": bool(slot.get("stock_smc_bear")),
        "below_bull_ob": close_below_bull_ob(close, event),
        "stock_flow_out": net is not None and float(net) < 0,
        "stock_flow": None if net is None else float(net),
        "stock_event": event,
    }


def iter_style_indexes(codes: Iterable[str]) -> List[Dict[str, str]]:
    seen = set()
    out: List[Dict[str, str]] = []
    for code in codes:
        style = resolve_style_index(code)
        if not style:
            continue
        if style["ts_code"] in seen:
            continue
        seen.add(style["ts_code"])
        out.append(style)
    return out
