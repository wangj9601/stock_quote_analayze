"""RS 预计算用：不复权日 K + 库内因子 → 前复权收盘序列。"""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# 与 adj_quotes 一致：A 股 auto = 新浪优先，其次 BaoStock；港股 = 新浪优先，东财备用
SOURCE_SINA = "akshare_sina_qfq"
SOURCE_BAOSTOCK = "baostock_qfq"
SOURCE_SINA_HK = "akshare_sina_hk_qfq"
SOURCE_EM_HK = "akshare_em_hk_qfq"
PREFERRED_SOURCES = (SOURCE_SINA, SOURCE_BAOSTOCK)
PREFERRED_SOURCES_HK = (SOURCE_SINA_HK, SOURCE_EM_HK)

QUOTES_TABLE_CN = "historical_quotes"
QUOTES_TABLE_HK = "historical_quotes_hk"
_ALLOWED_QUOTES_TABLES = frozenset({QUOTES_TABLE_CN, QUOTES_TABLE_HK})


def _parse_date(v: Any) -> Optional[dt.date]:
    if v is None:
        return None
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    s = str(v).strip()
    if len(s) >= 10 and s[4] == "-":
        try:
            return dt.date.fromisoformat(s[:10])
        except ValueError:
            return None
    if len(s) == 8 and s.isdigit():
        try:
            return dt.date(int(s[:4]), int(s[4:6]), int(s[6:8]))
        except ValueError:
            return None
    return None


def preload_raw_bars(
    session: Session,
    codes: Sequence[str],
    trade_date: str,
    *,
    lookback_calendar_days: int,
    batch_size: int = 500,
    quotes_table: str = QUOTES_TABLE_CN,
    include_amount: bool = False,
) -> Dict[str, List[Dict[str, Any]]]:
    """批量预加载不复权 bars：[{date, close(, amount)}, ...] 升序。"""
    if not codes:
        return {}
    table = str(quotes_table or QUOTES_TABLE_CN).strip()
    if table not in _ALLOWED_QUOTES_TABLES:
        raise ValueError(f"不支持的行情表: {quotes_table}")
    min_date = (
        dt.datetime.strptime(trade_date[:10], "%Y-%m-%d")
        - dt.timedelta(days=lookback_calendar_days)
    ).strftime("%Y-%m-%d")
    out: Dict[str, List[Dict[str, Any]]] = {}
    select_cols = "code, date, close, amount" if include_amount else "code, date, close"
    stmt = text(
        f"""
        SELECT {select_cols}
        FROM {table}
        WHERE code IN :codes
          AND date >= :min_date
          AND date <= :trade_date
          AND close IS NOT NULL
          AND close > 0
        ORDER BY code, date
        """
    ).bindparams(bindparam("codes", expanding=True))
    for i in range(0, len(codes), batch_size):
        batch = list(codes[i : i + batch_size])
        rows = session.execute(
            stmt,
            {"codes": batch, "min_date": min_date, "trade_date": trade_date[:10]},
        ).fetchall()
        for row in rows:
            code, d, close = row[0], row[1], row[2]
            c = str(code).strip()
            bd = _parse_date(d)
            try:
                px = float(close)
            except (TypeError, ValueError):
                continue
            if bd is None or px <= 0:
                continue
            item: Dict[str, Any] = {"date": bd, "close": px}
            if include_amount:
                amt = row[3]
                try:
                    item["amount"] = float(amt) if amt is not None else None
                except (TypeError, ValueError):
                    item["amount"] = None
            out.setdefault(c, []).append(item)
    return out


def preload_adj_factors(
    session: Session,
    codes: Sequence[str],
    *,
    batch_size: int = 500,
    preferred_sources: Sequence[str] = PREFERRED_SOURCES,
) -> Dict[str, List[Tuple[dt.date, float]]]:
    """
    批量加载库内因子；每只股票按 preferred_sources 优先级选源（不混源）。
    日终批算只读库，不打外网。
    """
    if not codes:
        return {}
    sources = tuple(str(s).strip() for s in preferred_sources if str(s).strip())
    if not sources:
        sources = PREFERRED_SOURCES
    by_code_src: Dict[str, Dict[str, List[Tuple[dt.date, float]]]] = {}
    stmt = text(
        """
        SELECT code, source, trade_date, adj_factor
        FROM stock_adj_factor
        WHERE code IN :codes
          AND source IN :sources
          AND trade_date > DATE '1900-01-01'
          AND adj_factor > 0
        ORDER BY code, source, trade_date
        """
    ).bindparams(
        bindparam("codes", expanding=True),
        bindparam("sources", expanding=True),
    )
    for i in range(0, len(codes), batch_size):
        batch = list(codes[i : i + batch_size])
        rows = session.execute(
            stmt,
            {"codes": batch, "sources": list(sources)},
        ).fetchall()
        for code, source, td, fac in rows:
            c = str(code).strip()
            src = str(source or "").strip()
            d = _parse_date(td)
            try:
                f = float(fac)
            except (TypeError, ValueError):
                continue
            if d is None or f <= 0 or not src:
                continue
            by_code_src.setdefault(c, {}).setdefault(src, []).append((d, f))

    out: Dict[str, List[Tuple[dt.date, float]]] = {}
    for code, src_map in by_code_src.items():
        chosen: Optional[List[Tuple[dt.date, float]]] = None
        for pref in sources:
            seq = src_map.get(pref)
            if seq:
                chosen = seq
                break
        if chosen:
            out[code] = chosen
    return out


def apply_qfq_closes(
    bars: Sequence[Dict[str, Any]],
    factors: Sequence[Tuple[dt.date, float]],
) -> Optional[List[float]]:
    """
    P_qfq = P_raw × f_t / f_T（与 adj_quotes.apply_qfq_to_bars 一致）。
    返回升序前复权收盘价；失败返回 None。
    """
    if not bars or not factors:
        return None
    factors_sorted = sorted(factors, key=lambda x: x[0])
    f_T = float(factors_sorted[-1][1])
    if f_T <= 0:
        return None
    fi = 0
    last_f: Optional[float] = None
    first_f = float(factors_sorted[0][1])
    out: List[float] = []
    for bar in bars:
        bd = bar.get("date")
        if not isinstance(bd, dt.date):
            bd = _parse_date(bd)
        if bd is None:
            return None
        while fi < len(factors_sorted) and factors_sorted[fi][0] <= bd:
            last_f = float(factors_sorted[fi][1])
            fi += 1
        f_t = last_f if last_f is not None else first_f
        if f_t <= 0:
            return None
        try:
            raw = float(bar["close"])
        except (TypeError, ValueError, KeyError):
            return None
        if raw <= 0:
            return None
        out.append(raw * (f_t / f_T))
    return out


def build_qfq_close_map(
    session: Session,
    codes: Sequence[str],
    trade_date: str,
    *,
    lookback_calendar_days: int,
    batch_size: int = 500,
    quotes_table: str = QUOTES_TABLE_CN,
    preferred_sources: Sequence[str] = PREFERRED_SOURCES,
) -> Tuple[Dict[str, List[float]], Dict[str, int]]:
    """
    返回 (code -> 前复权收盘升序, 统计)。
    无行情或无因子的代码不会出现在结果中。
    """
    raw = preload_raw_bars(
        session,
        codes,
        trade_date,
        lookback_calendar_days=lookback_calendar_days,
        batch_size=batch_size,
        quotes_table=quotes_table,
    )
    factors = preload_adj_factors(
        session,
        list(raw.keys()),
        batch_size=batch_size,
        preferred_sources=preferred_sources,
    )
    qfq_map: Dict[str, List[float]] = {}
    skipped_no_factor = 0
    skipped_qfq_fail = 0
    for code, bars in raw.items():
        fac = factors.get(code)
        if not fac:
            skipped_no_factor += 1
            continue
        series = apply_qfq_closes(bars, fac)
        if not series:
            skipped_qfq_fail += 1
            continue
        qfq_map[code] = series
    stats = {
        "raw_codes": len(raw),
        "factor_codes": len(factors),
        "qfq_codes": len(qfq_map),
        "skipped_no_factor": skipped_no_factor,
        "skipped_qfq_fail": skipped_qfq_fail,
        "quotes_table": quotes_table,
    }
    logger.info(
        "RS qfq preload trade_date=%s table=%s raw=%s factors=%s qfq=%s no_factor=%s fail=%s",
        trade_date,
        quotes_table,
        stats["raw_codes"],
        stats["factor_codes"],
        stats["qfq_codes"],
        skipped_no_factor,
        skipped_qfq_fail,
    )
    return qfq_map, stats


def build_qfq_close_and_amount_map(
    session: Session,
    codes: Sequence[str],
    trade_date: str,
    *,
    lookback_calendar_days: int,
    batch_size: int = 500,
    quotes_table: str = QUOTES_TABLE_CN,
    preferred_sources: Sequence[str] = PREFERRED_SOURCES,
) -> Tuple[Dict[str, List[float]], Dict[str, List[Optional[float]]], Dict[str, int]]:
    """
    返回 (code -> 前复权收盘升序, code -> 成交额升序(元), 统计)。
    无行情或无因子的代码不会出现在 qfq_map 中。
    """
    raw = preload_raw_bars(
        session,
        codes,
        trade_date,
        lookback_calendar_days=lookback_calendar_days,
        batch_size=batch_size,
        quotes_table=quotes_table,
        include_amount=True,
    )
    factors = preload_adj_factors(
        session,
        list(raw.keys()),
        batch_size=batch_size,
        preferred_sources=preferred_sources,
    )
    qfq_map: Dict[str, List[float]] = {}
    amount_map: Dict[str, List[Optional[float]]] = {}
    skipped_no_factor = 0
    skipped_qfq_fail = 0
    for code, bars in raw.items():
        fac = factors.get(code)
        if not fac:
            skipped_no_factor += 1
            continue
        series = apply_qfq_closes(bars, fac)
        if not series:
            skipped_qfq_fail += 1
            continue
        qfq_map[code] = series
        amount_map[code] = [b.get("amount") for b in bars]
    stats = {
        "raw_codes": len(raw),
        "factor_codes": len(factors),
        "qfq_codes": len(qfq_map),
        "skipped_no_factor": skipped_no_factor,
        "skipped_qfq_fail": skipped_qfq_fail,
        "quotes_table": quotes_table,
    }
    logger.info(
        "RS qfq+amount preload trade_date=%s table=%s raw=%s factors=%s qfq=%s no_factor=%s fail=%s",
        trade_date,
        quotes_table,
        stats["raw_codes"],
        stats["factor_codes"],
        stats["qfq_codes"],
        skipped_no_factor,
        skipped_qfq_fail,
    )
    return qfq_map, amount_map, stats


def build_qfq_close_map_hk(
    session: Session,
    codes: Sequence[str],
    trade_date: str,
    *,
    lookback_calendar_days: int,
    batch_size: int = 500,
) -> Tuple[Dict[str, List[float]], Dict[str, int]]:
    """港股前复权收盘序列：historical_quotes_hk + 港股因子源。"""
    return build_qfq_close_map(
        session,
        codes,
        trade_date,
        lookback_calendar_days=lookback_calendar_days,
        batch_size=batch_size,
        quotes_table=QUOTES_TABLE_HK,
        preferred_sources=PREFERRED_SOURCES_HK,
    )
