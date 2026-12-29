# -*- coding: utf-8 -*-
"""按截至日现算扫荡池（对照用）。

生产日终快照请走 liquidity_pool_batch → smc_liquidity_pool_snapshots。
单只代码返回该标的的池和事件链回答；不填代码时按页现算当日有行情标的。
"""

from __future__ import annotations

import logging
import time
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from backend_core.analysis.market_structure import analyze_market_structure
from backend_core.analysis.smc_events.storage import (
    _WATCHLIST_BASE_MARKETS,
    _is_watchlist_market,
    _load_system_watchlist_codes,
    _normalize_watchlist_code,
)
from backend_core.analysis.smc_events.batch_engine import (
    DEFAULT_FRACTAL,
    INDEX_BOARD_MARKET_TYPES,
    _normalize_market_type,
    _normalize_period,
    _period_calendar_buffer_days,
    _period_lookback_bars,
    _period_min_swing_bars,
    _preload_daily_bars_range,
    _preload_local_adj_factors,
    _quote_source_for_market,
    _resolve_latest_trade_date,
    apply_local_qfq_point_in_time,
)

logger = logging.getLogger(__name__)

# 一页现算的标的数。全市场一次算完会拖垮管理端请求，翻页只算当前页。
DEFAULT_POOL_PAGE_SIZE = 20
MAX_POOL_PAGE_SIZE = 50
from backend_core.analysis.smc_events.monthly_support import (
    daily_bars_to_monthly_for_smc,
    last_daily_date_on_or_before as monthly_last_daily,
)
from backend_core.analysis.smc_events.weekly_support import (
    daily_bars_to_weekly_for_smc,
    last_daily_date_on_or_before,
)
from backend_core.analysis.swing_zigzag import DEFAULT_FRACTAL as ZZ_FRACTAL


def _latest_bar_date(db: Session, code: str, market_type: str) -> Optional[str]:
    src = _quote_source_for_market(market_type)
    val = db.execute(
        text(
            f"""
            SELECT MAX({src['date_col']})
            FROM {src['table']}
            WHERE {src['code_col']} = :code
              AND high IS NOT NULL AND low IS NOT NULL AND close IS NOT NULL
            """
        ),
        {"code": code},
    ).scalar()
    if val is None:
        return None
    return str(val)[:10]


def _activity_start(asof: str, period: str) -> str:
    """日线必须当日有行情；周线、月线放宽到该周、该月附近有成交。"""
    day = date.fromisoformat(asof)
    prd = _normalize_period(period)
    if prd == "weekly":
        return (day - timedelta(days=10)).isoformat()
    if prd == "monthly":
        return (day - timedelta(days=40)).isoformat()
    return asof


def _page_active_codes(
    db: Session,
    *,
    market_type: str,
    asof: str,
    period: str,
    page: int,
    page_size: int,
) -> Tuple[int, List[str]]:
    src = _quote_source_for_market(market_type)
    table = src["table"]
    code_col = src["code_col"]
    date_col = src["date_col"]
    bound = {"d0": _activity_start(asof, period), "d1": asof}
    where = (
        f"{date_col} >= :d0 AND {date_col} <= :d1"
        " AND high IS NOT NULL AND low IS NOT NULL AND close IS NOT NULL"
    )
    total = db.execute(
        text(f"SELECT COUNT(DISTINCT {code_col}) FROM {table} WHERE {where}"),
        bound,
    ).scalar()
    rows = db.execute(
        text(
            f"""
            SELECT DISTINCT {code_col}
            FROM {table}
            WHERE {where}
            ORDER BY {code_col} ASC
            LIMIT :lim OFFSET :off
            """
        ),
        {**bound, "lim": page_size, "off": (page - 1) * page_size},
    ).fetchall()
    codes = [str(r[0]) for r in rows if r and r[0] is not None]
    return int(total or 0), codes


def _board_from_bars(
    *,
    symbol: str,
    name: str,
    bars: Sequence[Dict[str, Any]],
    factors: Optional[Sequence[Tuple[date, float]]],
    day: str,
    market_type: str,
    period: str,
) -> Dict[str, Any]:
    """用已经截好的日线现算一只标的的扫荡池。"""
    mkt = market_type
    prd = period
    lookback = _period_lookback_bars(prd)
    if not bars:
        return _empty_board(symbol, name, day, "截至该日没有行情")
    if prd == "weekly":
        last_daily = last_daily_date_on_or_before(bars, day)
        if not last_daily:
            return _empty_board(symbol, name, day, "该周没有日线")
        asof_d = date.fromisoformat(last_daily)
        if mkt in INDEX_BOARD_MARKET_TYPES:
            adj, price_adjust = list(bars), "none"
        else:
            adj, price_adjust = apply_local_qfq_point_in_time(bars, factors, asof_d)
        eval_bars = daily_bars_to_weekly_for_smc(adj, through_friday=day, max_bars=lookback)
    elif prd == "monthly":
        last_daily = monthly_last_daily(bars, day)
        if not last_daily:
            return _empty_board(symbol, name, day, "该月没有日线")
        asof_d = date.fromisoformat(last_daily)
        if mkt in INDEX_BOARD_MARKET_TYPES:
            adj, price_adjust = list(bars), "none"
        else:
            adj, price_adjust = apply_local_qfq_point_in_time(bars, factors, asof_d)
        eval_bars = daily_bars_to_monthly_for_smc(
            adj, through_month_end=day, max_bars=lookback
        )
    else:
        if str(bars[-1].get("date") or "")[:10] != day:
            return _empty_board(symbol, name, day, "该日没有这只标的的行情")
        window = bars[-lookback:] if len(bars) > lookback else bars
        if mkt in INDEX_BOARD_MARKET_TYPES:
            eval_bars, price_adjust = list(window), "none"
        else:
            eval_bars, price_adjust = apply_local_qfq_point_in_time(
                window, factors, date.fromisoformat(day)
            )
    fractal = DEFAULT_FRACTAL or ZZ_FRACTAL
    ms = analyze_market_structure(
        eval_bars,
        max_bars=lookback,
        fractal_left=fractal,
        fractal_right=fractal,
        min_swing_bars=_period_min_swing_bars(prd),
        max_points=12,
        period=prd,
    )
    smc = ms.get("smc") if isinstance(ms.get("smc"), dict) else {}
    pa = smc.get("price_action") if isinstance(smc.get("price_action"), dict) else {}
    pools = list(pa.get("pools") or [])
    sweeps = list(pa.get("sweeps") or [])
    return {
        "ok": bool(ms.get("ok")),
        "code": symbol,
        "name": name,
        "asof": ms.get("asof") or day,
        "market_type": mkt,
        "period": prd,
        "price_adjust": price_adjust,
        "last_close": ms.get("last_close"),
        "pools": pools,
        "sweeps": sweeps,
        "open_count": sum(1 for p in pools if p.get("status") == "open"),
        "swept_count": sum(1 for p in pools if p.get("status") == "swept"),
        "broken_count": sum(1 for p in pools if p.get("status") == "broken"),
        "sweep_count": len(sweeps),
        "sweep_bullish": sum(1 for s in sweeps if s.get("direction") == "bullish"),
        "sweep_bearish": sum(1 for s in sweeps if s.get("direction") == "bearish"),
        "answers": pa.get("answers") or {},
        "trade_plan": pa.get("trade_plan"),
        "error": None if ms.get("ok") else (ms.get("summary") or "样本不足"),
    }


def _empty_board(symbol: str, name: str, day: str, error: str) -> Dict[str, Any]:
    return {
        "ok": False,
        "error": error,
        "code": symbol,
        "name": name,
        "asof": day,
        "pools": [],
        "sweeps": [],
        "open_count": 0,
        "swept_count": 0,
        "broken_count": 0,
        "sweep_count": 0,
        "sweep_bullish": 0,
        "sweep_bearish": 0,
    }


def _page_watchlist_active_codes(
    db: Session,
    *,
    wl_codes: Sequence[str],
    asof: str,
    period: str,
    page: int,
    page_size: int,
) -> Tuple[int, List[Tuple[str, str]]]:
    """在系统自选股范围内，查出 CN/HK 当日活跃的 (market_type, code) 并分页。"""
    if not wl_codes:
        return 0, []
    bound = {"d0": _activity_start(asof, period), "d1": asof, "wl_codes": list(wl_codes)}
    pairs: List[Tuple[str, str]] = []
    for base_mkt in _WATCHLIST_BASE_MARKETS:
        src = _quote_source_for_market(base_mkt)
        table = src["table"]
        code_col = src["code_col"]
        date_col = src["date_col"]
        stmt = text(
            f"""
            SELECT DISTINCT {code_col}
            FROM {table}
            WHERE {date_col} >= :d0 AND {date_col} <= :d1
              AND {code_col} IN :wl_codes
              AND high IS NOT NULL AND low IS NOT NULL AND close IS NOT NULL
            ORDER BY {code_col} ASC
            """
        ).bindparams(bindparam("wl_codes", expanding=True))
        try:
            rows = db.execute(stmt, bound).fetchall()
        except Exception as exc:
            logger.debug("查询 %s 自选股活跃代码失败: %s", base_mkt, exc)
            continue
        for r in rows:
            if r and r[0] is not None:
                pairs.append((base_mkt, str(r[0])))
    pairs.sort(key=lambda item: (item[1], item[0]))
    total = len(pairs)
    off = (page - 1) * page_size
    return total, pairs[off : off + page_size]


def load_liquidity_board(
    db: Session,
    *,
    code: str,
    asof: Optional[str] = None,
    market_type: str = "CN",
    period: str = "daily",
) -> Dict[str, Any]:
    """截至 asof 可见的扫荡池，以及这次事件链的四个回答。"""
    symbol = str(code or "").strip()
    prd = _normalize_period(period)
    if not symbol:
        return {"ok": False, "mode": "one", "error": "请填写代码"}

    if _is_watchlist_market(market_type):
        wl_codes = _load_system_watchlist_codes(db)
        norm_sym = _normalize_watchlist_code(symbol)
        if not wl_codes or (symbol.upper() not in wl_codes and norm_sym not in wl_codes):
            return {"ok": False, "mode": "one", "error": "该代码不在系统自选股中", "code": symbol}
        symbol = norm_sym or symbol
        mkt = "CN"
        for cand_mkt in _WATCHLIST_BASE_MARKETS:
            try:
                if _latest_bar_date(db, symbol, cand_mkt):
                    mkt = cand_mkt
                    break
            except Exception:
                continue
    else:
        mkt = _normalize_market_type(market_type)

    day = str(asof or "")[:10] or _latest_bar_date(db, symbol, mkt)
    if not day:
        return {"ok": False, "mode": "one", "error": "没有可用行情", "code": symbol}
    cal_buf = _period_calendar_buffer_days(prd)
    min_date = (date.fromisoformat(day) - timedelta(days=cal_buf)).isoformat()
    by_code, names = _preload_daily_bars_range(
        db,
        min_date=min_date,
        max_date=day,
        market_type=mkt,
        stock_codes=[symbol],
    )
    factors = None
    if mkt not in INDEX_BOARD_MARKET_TYPES:
        factors_map = _preload_local_adj_factors(db, stock_codes=[symbol])
        factors = factors_map.get(symbol)
    board = _board_from_bars(
        symbol=symbol,
        name=names.get(symbol) or "",
        bars=by_code.get(symbol) or [],
        factors=factors,
        day=day,
        market_type=mkt,
        period=prd,
    )
    board["mode"] = "one"
    return board


def list_liquidity_boards(
    db: Session,
    *,
    asof: Optional[str] = None,
    market_type: str = "CN",
    period: str = "daily",
    page: int = 1,
    page_size: int = DEFAULT_POOL_PAGE_SIZE,
) -> Dict[str, Any]:
    """不指定代码时，按页现算当日有行情的全部标的。"""
    t0 = time.perf_counter()
    is_wl = _is_watchlist_market(market_type)
    mkt = "WATCHLIST" if is_wl else _normalize_market_type(market_type)
    prd = _normalize_period(period)
    page_n = max(1, int(page or 1))
    size = max(1, min(int(page_size or DEFAULT_POOL_PAGE_SIZE), MAX_POOL_PAGE_SIZE))
    if is_wl:
        wl_codes = _load_system_watchlist_codes(db)
        day = str(asof or "")[:10] or (
            _resolve_latest_trade_date(db, "CN")
            or _resolve_latest_trade_date(db, "HK")
            or ""
        )
    else:
        wl_codes = []
        day = str(asof or "")[:10] or (_resolve_latest_trade_date(db, mkt) or "")
    empty = {
        "ok": False,
        "mode": "list",
        "error": "没有可用行情",
        "asof": day or None,
        "market_type": mkt,
        "period": prd,
        "page": page_n,
        "page_size": size,
        "total": 0,
        "items": [],
        "summary": {"symbols": 0, "open": 0, "swept": 0, "broken": 0},
    }
    if is_wl and not wl_codes:
        empty["ok"] = True
        empty["error"] = None
        return empty
    if not day:
        return empty

    if is_wl:
        total, page_pairs = _page_watchlist_active_codes(
            db,
            wl_codes=wl_codes,
            asof=day,
            period=prd,
            page=page_n,
            page_size=size,
        )
    else:
        total, codes = _page_active_codes(
            db,
            market_type=mkt,
            asof=day,
            period=prd,
            page=page_n,
            page_size=size,
        )
        page_pairs = [(mkt, c) for c in codes]

    if not page_pairs:
        empty["ok"] = True
        empty["error"] = None
        empty["total"] = total
        empty["summary"] = {"symbols": total, "open": 0, "swept": 0, "broken": 0}
        return empty

    cal_buf = _period_calendar_buffer_days(prd)
    min_date = (date.fromisoformat(day) - timedelta(days=cal_buf)).isoformat()
    by_mkt_codes: Dict[str, List[str]] = {}
    for item_mkt, symbol in page_pairs:
        by_mkt_codes.setdefault(item_mkt, []).append(symbol)

    bars_by_pair: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    names_by_pair: Dict[Tuple[str, str], str] = {}
    factors_map: Dict[str, List[Tuple[date, float]]] = {}
    for item_mkt, mkt_codes in by_mkt_codes.items():
        by_code, names = _preload_daily_bars_range(
            db,
            min_date=min_date,
            max_date=day,
            market_type=item_mkt,
            stock_codes=mkt_codes,
        )
        for c in mkt_codes:
            bars_by_pair[(item_mkt, c)] = by_code.get(c) or []
            names_by_pair[(item_mkt, c)] = names.get(c) or ""
        if item_mkt not in INDEX_BOARD_MARKET_TYPES:
            factors_map.update(_preload_local_adj_factors(db, stock_codes=mkt_codes))

    items: List[Dict[str, Any]] = []
    open_n = swept_n = broken_n = 0
    for item_mkt, symbol in page_pairs:
        try:
            board = _board_from_bars(
                symbol=symbol,
                name=names_by_pair.get((item_mkt, symbol)) or "",
                bars=bars_by_pair.get((item_mkt, symbol)) or [],
                factors=factors_map.get(symbol),
                day=day,
                market_type=item_mkt,
                period=prd,
            )
        except Exception as exc:
            logger.exception("现算扫荡池失败 code=%s", symbol)
            board = {
                "ok": False,
                "error": str(exc),
                "code": symbol,
                "name": names_by_pair.get((item_mkt, symbol)) or "",
                "asof": day,
                "pools": [],
                "sweeps": [],
                "open_count": 0,
                "swept_count": 0,
                "broken_count": 0,
            }
        board.pop("answers", None)
        board.pop("trade_plan", None)
        board.pop("sweeps", None)
        board["mode"] = "list"
        items.append(board)
        open_n += int(board.get("open_count") or 0)
        swept_n += int(board.get("swept_count") or 0)
        broken_n += int(board.get("broken_count") or 0)

    logger.info(
        "扫荡池列表 asof=%s mkt=%s period=%s page=%s size=%s total=%s elapsed=%.2fs",
        day,
        mkt,
        prd,
        page_n,
        size,
        total,
        time.perf_counter() - t0,
    )
    return {
        "ok": True,
        "mode": "list",
        "error": None,
        "asof": day,
        "market_type": mkt,
        "period": prd,
        "page": page_n,
        "page_size": size,
        "total": total,
        "items": items,
        "summary": {
            "symbols": total,
            "open": open_n,
            "swept": swept_n,
            "broken": broken_n,
        },
    }
