# -*- coding: utf-8 -*-
"""SMC 结构事件批量计算引擎（单日 + 历史区间内存切片回填）。

设计要点（详见 docs/features/SMC结构事件每日采集与查询_业务规则与设计.md）：
1. 按日期窗口一次 SQL 预加载 OHLC，避免 ROW_NUMBER() 窗函数全表扫描；
2. 一次性只读加载本地 stock_adj_factor，严禁触发外部网络拉取；无因子自动降级为 none；
3. 两阶段计算：Stage 1 仅判当日结构事件触发；Stage 2 仅对当日触发股票调用完整
   analyze_market_structure 生成 OB/FVG 与上下文明细，保证与个股分析页 100% 金标一致；
4. 支持多进程并行（ProcessPoolExecutor）及区间内存滑窗切片回填。
"""

from __future__ import annotations

import bisect
import logging
import multiprocessing as mp
import os
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from backend_api.utils.adj_quotes import apply_qfq_to_bars
from backend_core.analysis.market_structure import (
    _label_hhhl,
    _trend_from_labels,
    analyze_market_structure,
)
from backend_core.analysis.smc_engine import (
    _snapshot_last_event,
    detect_structure_events,
    parse_ohlc_bars,
    trend_to_structure_bias,
)
from backend_core.analysis.smc_events.liquidity_storage import (
    delete_stale_liquidity_sweeps,
    upsert_liquidity_sweeps,
)
from backend_core.analysis.smc_events.storage import (
    delete_stale_smc_events,
    upsert_smc_events,
)
from backend_core.analysis.smc_events.monthly_support import (
    MONTHLY_LOOKBACK_BARS,
    MONTHLY_LOOKBACK_CALENDAR_DAYS,
    MONTHLY_MIN_SWING_BARS,
    daily_bars_to_monthly_for_smc,
    list_closed_month_ends_in_range,
    month_span_for_month_end,
    resolve_smc_monthly_target_month_end,
)
from backend_core.analysis.smc_events.weekly_support import (
    WEEKLY_LOOKBACK_BARS,
    WEEKLY_LOOKBACK_CALENDAR_DAYS,
    WEEKLY_MIN_SWING_BARS,
    daily_bars_to_weekly_for_smc,
    last_daily_date_on_or_before,
    list_closed_week_fridays_in_range,
    resolve_smc_weekly_target_friday,
    week_span_for_friday,
)
from backend_core.analysis.swing_zigzag import (
    DEFAULT_FRACTAL,
    DEFAULT_MAX_BARS,
    DEFAULT_MIN_SWING_BARS,
    MIN_DEPTH_PCT,
    _augment_with_window_extremes,
    _depth_threshold,
    _parse_bars,
    find_fractal_pivots,
    wilder_atr,
    wilder_atr_series,
    zigzag_from_fractals,
)

logger = logging.getLogger(__name__)

DEFAULT_LOOKBACK_BARS = DEFAULT_MAX_BARS  # 180
LOOKBACK_CALENDAR_BUFFER_DAYS = 300
MIN_REQUIRED_BARS = DEFAULT_FRACTAL + DEFAULT_FRACTAL + 5  # 9
# 管理端「全部历史」补算：必须指定代码，避免一次把全市场多年日线拉进内存。
FULL_HISTORY_MAX_CODES = 10

# 指数 / 板块：与个股共用事件表，但行情源与复权口径不同（见扩展设计文档）
INDEX_BOARD_MARKET_TYPES = frozenset({"CN_IDX", "CN_IND", "CN_CON"})
SUPPORTED_MARKET_TYPES = frozenset({"CN", "HK", "CN_IDX", "CN_IND", "CN_CON"})
SUPPORTED_PERIODS = frozenset({"daily", "weekly", "monthly"})


def _normalize_period(period: str) -> str:
    prd = str(period or "daily").strip().lower() or "daily"
    if prd not in SUPPORTED_PERIODS:
        raise ValueError(f"不支持的 period: {period}（仅 daily|weekly|monthly）")
    return prd


def _period_lookback_bars(period: str) -> int:
    if period == "weekly":
        return WEEKLY_LOOKBACK_BARS
    if period == "monthly":
        return MONTHLY_LOOKBACK_BARS
    return DEFAULT_LOOKBACK_BARS


def _period_min_swing_bars(period: str) -> int:
    if period == "weekly":
        return WEEKLY_MIN_SWING_BARS
    if period == "monthly":
        return MONTHLY_MIN_SWING_BARS
    return DEFAULT_MIN_SWING_BARS


def _period_calendar_buffer_days(period: str) -> int:
    if period == "weekly":
        return WEEKLY_LOOKBACK_CALENDAR_DAYS
    if period == "monthly":
        return MONTHLY_LOOKBACK_CALENDAR_DAYS
    return LOOKBACK_CALENDAR_BUFFER_DAYS


def _period_label_zh(period: str) -> str:
    return {"weekly": "周", "monthly": "月"}.get(period, "日")


def _quote_source_for_market(market_type: str) -> Dict[str, Any]:
    """返回行情表元数据：table / 主键列 / 日期列 / 量能列 / 名称列 / 是否强制不复权。"""
    mt = str(market_type or "CN").strip().upper()
    if mt == "HK":
        return {
            "table": "historical_quotes_hk",
            "code_col": "code",
            "date_col": "date",
            "volume_col": "volume",
            "name_col": "name",
            "force_price_adjust_none": False,
        }
    if mt == "CN_IDX":
        return {
            "table": "index_historical_quotes",
            "code_col": "ts_code",
            "date_col": "trade_date",
            "volume_col": "vol",
            "name_col": "name",
            "force_price_adjust_none": True,
        }
    if mt == "CN_IND":
        return {
            "table": "industry_board_historical_quotes",
            "code_col": "board_code",
            "date_col": "trade_date",
            "volume_col": "volume",
            "name_col": "board_name",
            "force_price_adjust_none": True,
        }
    if mt == "CN_CON":
        return {
            "table": "concept_board_historical_quotes",
            "code_col": "board_code",
            "date_col": "trade_date",
            "volume_col": "volume",
            "name_col": "board_name",
            "force_price_adjust_none": True,
        }
    return {
        "table": "historical_quotes",
        "code_col": "code",
        "date_col": "date",
        "volume_col": "volume",
        "name_col": "name",
        "force_price_adjust_none": False,
    }


def _normalize_market_type(market_type: str) -> str:
    mt = str(market_type or "CN").strip().upper()
    if mt not in SUPPORTED_MARKET_TYPES:
        raise ValueError(f"不支持的 market_type: {market_type}")
    return mt


def _default_workers() -> int:
    raw = (os.getenv("SMC_EVENTS_WORKERS") or "").strip()
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            pass
    return min(4, max(1, (os.cpu_count() or 2)))


def _code_batch_size(span_calendar_days: int = LOOKBACK_CALENDAR_BUFFER_DAYS) -> int:
    """单批股票数。默认把驻留 K 线压在约 8 万根以内。

    阿里云采集机约 3.5GB 且无 swap。一次把全市场 300 日行情收成 Python dict
    （约 96 万根）会到 1GB，触发 OOM，节点进程被杀后界面仍停在 running。
    """
    raw = (os.getenv("SMC_EVENTS_CODE_BATCH") or "").strip()
    base = 400
    if raw:
        try:
            base = max(1, int(raw))
        except ValueError:
            base = 400
    est_bars = max(30, min(int(span_calendar_days or LOOKBACK_CALENDAR_BUFFER_DAYS), 2500))
    return max(1, min(base, 80000 // est_bars))


def _chunk_codes(codes: Sequence[str], size: int) -> List[List[str]]:
    n = max(1, int(size))
    return [list(codes[i : i + n]) for i in range(0, len(codes), n)]


def _explicit_codes(stock_codes: Optional[Sequence[str]]) -> Optional[List[str]]:
    """None 表示全市场；非空序列表示指定代码。空序列沿用旧行为，视为未限定。"""
    if stock_codes is None:
        return None
    cleaned = [str(c).strip() for c in stock_codes if str(c).strip()]
    return cleaned or None


def _list_codes_in_window(
    db: Session,
    *,
    min_date: str,
    max_date: str,
    market_type: str,
    stock_codes: Optional[Sequence[str]] = None,
) -> List[str]:
    explicit = _explicit_codes(stock_codes)
    if explicit is not None:
        return explicit
    src = _quote_source_for_market(market_type)
    table = src["table"]
    code_col = src["code_col"]
    date_col = src["date_col"]
    rows = db.execute(
        text(
            f"""
            SELECT DISTINCT {code_col}
            FROM {table}
            WHERE {date_col} >= :d0 AND {date_col} <= :d1
              AND high IS NOT NULL AND low IS NOT NULL AND close IS NOT NULL
            ORDER BY {code_col} ASC
            """
        ),
        {"d0": min_date, "d1": max_date},
    ).fetchall()
    return [str(r[0]) for r in rows if r and r[0] is not None]


def _norm_date_str(v: Any) -> str:
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    s = str(v or "").strip()
    if len(s) >= 10 and s[4] == "-":
        return s[:10]
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return s[:10]


def _quotes_table_for_market(market_type: str) -> str:
    return str(_quote_source_for_market(market_type)["table"])


def _resolve_latest_trade_date(db: Session, market_type: str = "CN") -> Optional[str]:
    src = _quote_source_for_market(market_type)
    table = src["table"]
    date_col = src["date_col"]
    val = db.execute(text(f"SELECT MAX({date_col}) FROM {table}")).scalar()
    return _norm_date_str(val) if val is not None else None


def resolve_quote_history_span(
    db: Session,
    *,
    market_type: str,
    stock_codes: Sequence[str],
) -> Optional[Tuple[str, str, int]]:
    """解析指定代码在对应行情表中的全部有效日线跨度。

    返回 ``(最早交易日, 最晚交易日, 有行情的代码数)``；这些代码都没有有效 OHLC 时返回 None。
    个股走 ``historical_quotes.code/date``，指数走 ``index_historical_quotes.ts_code/trade_date``。
    """
    mkt = _normalize_market_type(market_type)
    codes = _explicit_codes(stock_codes)
    if not codes:
        return None
    src = _quote_source_for_market(mkt)
    stmt = text(
        f"""
        SELECT MIN({src["date_col"]}), MAX({src["date_col"]}), COUNT(DISTINCT {src["code_col"]})
        FROM {src["table"]}
        WHERE {src["code_col"]} IN :codes
          AND high IS NOT NULL AND low IS NOT NULL AND close IS NOT NULL
        """
    ).bindparams(bindparam("codes", expanding=True))
    row = db.execute(stmt, {"codes": codes}).fetchone()
    if not row or row[0] is None or row[1] is None:
        return None
    return _norm_date_str(row[0]), _norm_date_str(row[1]), int(row[2] or 0)


def _load_trading_dates_in_range(
    db: Session,
    start_date: str,
    end_date: str,
    *,
    market_type: str = "CN",
) -> List[str]:
    src = _quote_source_for_market(market_type)
    table = src["table"]
    date_col = src["date_col"]
    rows = db.execute(
        text(
            f"""
            SELECT DISTINCT {date_col}
            FROM {table}
            WHERE {date_col} >= :d0 AND {date_col} <= :d1
            ORDER BY {date_col} ASC
            """
        ),
        {"d0": start_date, "d1": end_date},
    ).fetchall()
    return [_norm_date_str(r[0]) for r in rows if r and r[0] is not None]


def _load_cn_holidays(db: Session, start_date: str, end_date: str) -> Set[str]:
    """A 股节假日。无日历表时返回空集，周/月收盘退回只认周末。"""
    from backend_api.utils.trading_calendar_utils import load_market_holiday_dates

    try:
        d0 = date.fromisoformat(str(start_date)[:10])
        d1 = date.fromisoformat(str(end_date)[:10])
    except ValueError:
        return set()
    return load_market_holiday_dates(db, "CN", d0, d1)


def _preload_daily_bars_range(
    db: Session,
    *,
    min_date: str,
    max_date: str,
    market_type: str = "CN",
    stock_codes: Optional[Sequence[str]] = None,
) -> Tuple[Dict[str, List[Dict[str, Any]]], Dict[str, str]]:
    """按日期窗口一次性加载 OHLC 序列，返回 (by_code_bars, code_to_name)。

    个股用 code/date；宽基用 ts_code/trade_date；板块用 board_code/trade_date。
    """
    src = _quote_source_for_market(market_type)
    table = src["table"]
    code_col = src["code_col"]
    date_col = src["date_col"]
    volume_col = src["volume_col"]
    name_col = src["name_col"]
    codes_filter = [str(c).strip() for c in (stock_codes or []) if str(c).strip()]

    t0 = time.perf_counter()
    if codes_filter:
        stmt = text(
            f"""
            SELECT {code_col}, {date_col}, open, high, low, close, {volume_col}, {name_col}
            FROM {table}
            WHERE {code_col} IN :codes
              AND {date_col} >= :min_date
              AND {date_col} <= :max_date
              AND high IS NOT NULL AND low IS NOT NULL AND close IS NOT NULL
            ORDER BY {code_col} ASC, {date_col} ASC
            """
        ).bindparams(bindparam("codes", expanding=True))
        rows = db.execute(
            stmt,
            {"codes": codes_filter, "min_date": min_date, "max_date": max_date},
        ).fetchall()
    else:
        stmt = text(
            f"""
            SELECT {code_col}, {date_col}, open, high, low, close, {volume_col}, {name_col}
            FROM {table}
            WHERE {date_col} >= :min_date
              AND {date_col} <= :max_date
              AND high IS NOT NULL AND low IS NOT NULL AND close IS NOT NULL
            ORDER BY {code_col} ASC, {date_col} ASC
            """
        )
        rows = db.execute(stmt, {"min_date": min_date, "max_date": max_date}).fetchall()

    by_code: Dict[str, List[Dict[str, Any]]] = {}
    names: Dict[str, str] = {}
    for code, dt, o, h, lo, c, vol, nm in rows:
        code_s = str(code)
        ds = _norm_date_str(dt)
        bucket = by_code.setdefault(code_s, [])
        bar = {
            "date": ds,
            "open": float(o) if o is not None else None,
            "high": float(h),
            "low": float(lo),
            "close": float(c),
            "volume": float(vol) if vol is not None else None,
        }
        if bucket and bucket[-1]["date"] == ds:
            bucket[-1] = bar
        else:
            bucket.append(bar)
        if nm:
            names[code_s] = str(nm)

    # 个股补充基础信息名称；指数/板块行情行通常自带 name/board_name
    mt = str(market_type or "CN").strip().upper()
    missing_name_codes = [c for c in by_code.keys() if not names.get(c)]
    if missing_name_codes and mt in ("CN", "HK"):
        basic_tbl = "stock_basic_info_hk" if mt == "HK" else "stock_basic_info"
        try:
            b_stmt = text(
                f"SELECT code, name FROM {basic_tbl} WHERE code IN :codes"
            ).bindparams(bindparam("codes", expanding=True))
            for i in range(0, len(missing_name_codes), 1000):
                for c, nm in db.execute(
                    b_stmt, {"codes": missing_name_codes[i : i + 1000]}
                ).fetchall():
                    if nm:
                        names[str(c)] = str(nm)
        except Exception as e:
            logger.debug("补充基础名称跳过: %s", e)

    logger.info(
        "SMC 预加载行情完成 table=%s window=%s~%s codes=%s rows=%s elapsed=%.2fs",
        table,
        min_date,
        max_date,
        len(by_code),
        len(rows),
        time.perf_counter() - t0,
    )
    return by_code, names


_ADJ_FACTOR_SOURCE_ORDER = (
    "akshare_sina_qfq",
    "baostock_qfq",
    "akshare_sina_hk_qfq",
    "akshare_em_hk_qfq",
)


def _pick_single_source_factors(
    by_source: Dict[str, List[Tuple[date, float]]],
) -> List[Tuple[date, float]]:
    """同一只股票只选用单一复权因子来源，避免不同锚点的因子混用导致价格跳变。"""
    if not by_source:
        return []
    chosen: Optional[List[Tuple[date, float]]] = None
    for src in _ADJ_FACTOR_SOURCE_ORDER:
        if by_source.get(src):
            chosen = by_source[src]
            break
    if chosen is None:
        chosen = max(by_source.items(), key=lambda kv: (len(kv[1]), kv[0]))[1]
    dedup: Dict[date, float] = {}
    for d_obj, fv in sorted(chosen, key=lambda x: x[0]):
        dedup[d_obj] = fv
    return sorted(dedup.items(), key=lambda x: x[0])


def _preload_local_adj_factors(
    db: Session,
    *,
    stock_codes: Optional[Sequence[str]] = None,
) -> Dict[str, List[Tuple[date, float]]]:
    """一次性只读加载本地 stock_adj_factor，绝不触发外部网络拉取；单股只保留单一 source。"""
    t0 = time.perf_counter()
    codes_filter = [str(c).strip() for c in (stock_codes or []) if str(c).strip()]
    has_source = True
    try:
        if codes_filter:
            stmt = text(
                """
                SELECT code, source, trade_date, adj_factor
                FROM stock_adj_factor
                WHERE code IN :codes
                  AND adj_factor IS NOT NULL
                  AND adj_factor > 0
                ORDER BY code ASC, source ASC, trade_date ASC
                """
            ).bindparams(bindparam("codes", expanding=True))
            rows = db.execute(stmt, {"codes": codes_filter}).fetchall()
        else:
            rows = db.execute(
                text(
                    """
                    SELECT code, source, trade_date, adj_factor
                    FROM stock_adj_factor
                    WHERE adj_factor IS NOT NULL
                      AND adj_factor > 0
                    ORDER BY code ASC, source ASC, trade_date ASC
                    """
                )
            ).fetchall()
    except Exception as e:
        if "source" in str(e).lower():
            # 兼容无 source 列的旧表或精简测试表
            has_source = False
            try:
                db.rollback()
            except Exception:
                pass
            try:
                if codes_filter:
                    stmt = text(
                        """
                        SELECT code, trade_date, adj_factor
                        FROM stock_adj_factor
                        WHERE code IN :codes
                          AND adj_factor IS NOT NULL
                          AND adj_factor > 0
                        ORDER BY code ASC, trade_date ASC
                        """
                    ).bindparams(bindparam("codes", expanding=True))
                    rows = db.execute(stmt, {"codes": codes_filter}).fetchall()
                else:
                    rows = db.execute(
                        text(
                            """
                            SELECT code, trade_date, adj_factor
                            FROM stock_adj_factor
                            WHERE adj_factor IS NOT NULL
                              AND adj_factor > 0
                            ORDER BY code ASC, trade_date ASC
                            """
                        )
                    ).fetchall()
            except Exception as e2:
                logger.warning("读取 stock_adj_factor 失败，将全部降级为不复权: %s", e2)
                try:
                    db.rollback()
                except Exception:
                    pass
                return {}
        else:
            logger.warning("读取 stock_adj_factor 失败，将全部降级为不复权: %s", e)
            try:
                db.rollback()
            except Exception:
                pass
            return {}

    grouped: Dict[str, Dict[str, List[Tuple[date, float]]]] = {}
    for row in rows:
        if has_source:
            code, source, td, f = row[0], row[1], row[2], row[3]
        else:
            code, source, td, f = row[0], "", row[1], row[2]
        if td is None or f is None:
            continue
        if isinstance(td, datetime):
            d_obj = td.date()
        elif isinstance(td, date):
            d_obj = td
        else:
            try:
                d_obj = date.fromisoformat(str(td)[:10])
            except ValueError:
                continue
        fv = float(f)
        if fv <= 0:
            continue
        grouped.setdefault(str(code), {}).setdefault(str(source or ""), []).append(
            (d_obj, fv)
        )

    factors_map: Dict[str, List[Tuple[date, float]]] = {
        code: _pick_single_source_factors(by_src)
        for code, by_src in grouped.items()
    }

    logger.info(
        "SMC 预加载本地复权因子完成 codes=%s rows=%s elapsed=%.3fs",
        len(factors_map),
        len(rows),
        time.perf_counter() - t0,
    )
    return factors_map


def apply_local_qfq_point_in_time(
    bars: Sequence[Dict[str, Any]],
    factors: Optional[Sequence[Tuple[date, float]]],
    asof_date: date,
) -> Tuple[List[Dict[str, Any]], str]:
    """基于本地复权因子做点时前复权（仅取 trade_date <= asof_date 因子）；缺失则降级 none。"""
    if not bars or not factors:
        return list(bars), "none"
    # factors 已按日期升序
    eligible: List[Tuple[date, float]] = [
        (fd, fv) for fd, fv in factors if fd <= asof_date and fv > 0
    ]
    if not eligible:
        return list(bars), "none"
    try:
        qfq_bars = apply_qfq_to_bars(bars, eligible)
        return qfq_bars, "qfq"
    except Exception:
        return list(bars), "none"


def _stage1_scan(
    bars: Sequence[Dict[str, Any]],
    target_date_s: str,
    *,
    max_bars: int = DEFAULT_LOOKBACK_BARS,
) -> Dict[str, Any]:
    """轻量扫描：当日有没有结构事件，以及当日那根 K 是不是扫单。样本不足时两项都为空。"""
    empty: Dict[str, Any] = {"structure_today": False, "sweep": None}
    lookback = max(40, int(max_bars or DEFAULT_LOOKBACK_BARS))
    parsed = _parse_bars(bars)
    if len(parsed) > lookback:
        parsed = parsed[-lookback:]
    if len(parsed) < MIN_REQUIRED_BARS:
        return empty

    atr_series = wilder_atr_series(parsed)
    atr = atr_series[-1] if atr_series else wilder_atr(parsed)
    last_close = float(parsed[-1][3])
    depth = _depth_threshold(last_close, atr)
    pivots = find_fractal_pivots(parsed, left=DEFAULT_FRACTAL, right=DEFAULT_FRACTAL)
    pivots = _augment_with_window_extremes(parsed, pivots)
    zz = zigzag_from_fractals(
        pivots,
        depth=depth,
        min_depth_pct=MIN_DEPTH_PCT,
        atr_series=atr_series,
    )
    if len(zz) < 2:
        return empty

    labeled = _label_hhhl(zz)
    ohlc = parse_ohlc_bars(bars)
    if len(ohlc) > lookback:
        ohlc = ohlc[-lookback:]
        for i, row in enumerate(ohlc):
            row["index"] = i
    if len(ohlc) < 3:
        return empty

    events = detect_structure_events(
        ohlc,
        labeled,
        confirm_right=DEFAULT_FRACTAL,
        atr=atr,
        atr_series=atr_series,
    )
    last_event = events[-1] if events else None
    if last_event is None and ohlc:
        from backend_core.analysis.smc_engine import _break_context_bias

        last_bar_idx = int(ohlc[-1]["index"])
        confirmed_for_trend = [
            p
            for p in labeled
            if p.get("index") is not None and int(p["index"]) + DEFAULT_FRACTAL < last_bar_idx
        ]
        trend, tmeta = _trend_from_labels(confirmed_for_trend)
        bias = _break_context_bias(trend, tmeta)
        last_event = _snapshot_last_event(ohlc[-1], labeled, bias, atr=atr)

    structure_today = bool(
        last_event and str(last_event.get("bar_date") or "")[:10] == target_date_s
    )
    from backend_core.analysis.smc_price_action import sweep_on_date

    sweep = sweep_on_date(
        ohlc, labeled, target_date_s, confirm_right=DEFAULT_FRACTAL, atr=atr
    )
    return {"structure_today": structure_today, "sweep": sweep}


def _stage1_has_today_event(
    bars: Sequence[Dict[str, Any]],
    target_date_s: str,
    *,
    max_bars: int = DEFAULT_LOOKBACK_BARS,
) -> bool:
    """Stage 1 快速事件判定：仅检查 target_date 当日是否触发 SMC 结构事件。"""
    return bool(_stage1_scan(bars, target_date_s, max_bars=max_bars)["structure_today"])


def _build_sweep_record(
    *,
    code: str,
    name: str,
    market_type: str,
    period: str,
    target_date_s: str,
    price_adjust: str,
    sweep: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    if not sweep or str(sweep.get("bar_date") or "")[:10] != target_date_s:
        return None
    try:
        pen_pct = round(float(sweep.get("penetration") or 0) * 100.0, 4)
    except (TypeError, ValueError):
        pen_pct = None
    direction = str(sweep.get("direction") or "")
    return {
        "code": code,
        "name": name,
        "market_type": market_type,
        "period": period,
        "trade_date": target_date_s,
        "direction": direction,
        "direction_label": "看涨扫单" if direction == "bullish" else "看跌扫单",
        "pool_side": sweep.get("pool_side"),
        "pool_kind": sweep.get("pool_kind"),
        "pool_price": sweep.get("pool_price"),
        "pool_date": str(sweep.get("pool_date") or "")[:10] or None,
        "wick": sweep.get("wick"),
        "close": sweep.get("close"),
        "penetration_pct": pen_pct,
        "price_adjust": price_adjust,
        "detail": {
            "sweep": {
                "direction": direction,
                "bar_date": sweep.get("bar_date"),
                "wick": sweep.get("wick"),
                "close": sweep.get("close"),
                "pool_side": sweep.get("pool_side"),
                "pool_kind": sweep.get("pool_kind"),
                "pool_price": sweep.get("pool_price"),
                "pool_date": sweep.get("pool_date"),
                "penetration_pct": pen_pct,
            }
        },
    }


def _pick_nearest_zone(
    zones: Sequence[Dict[str, Any]],
    close: Any,
) -> Optional[Dict[str, Any]]:
    """按距事件收盘价的真实价距选最近区间（在带内距离为 0），同距离取更新者。"""
    if not zones:
        return None
    try:
        c = float(close) if close is not None else None
    except (TypeError, ValueError):
        c = None

    def key(z: Dict[str, Any]):
        lo = z.get("low")
        hi = z.get("high")
        if c is not None and lo is not None and hi is not None:
            lo_f, hi_f = float(lo), float(hi)
            if lo_f > hi_f:
                lo_f, hi_f = hi_f, lo_f
            if c < lo_f:
                dist = lo_f - c
            elif c > hi_f:
                dist = c - hi_f
            else:
                dist = 0.0
        else:
            d_pct = z.get("distance_pct")
            dist = float(d_pct) if d_pct is not None else 1e18
        # 距离越小越优先；距离相同时日期/索引越新越优先
        rec_date = str(z.get("bar_date") or z.get("end_date") or z.get("event_bar_date") or "")
        rec_idx = int(z.get("bar_index") or 0)
        return (dist, -rec_idx, "" if not rec_date else _invert_date_key(rec_date))

    return min(zones, key=key)


def _invert_date_key(s: str) -> Tuple[int, ...]:
    return tuple(-ord(ch) for ch in s)


def _build_event_record(
    *,
    code: str,
    name: str,
    market_type: str,
    period: str,
    target_date_s: str,
    price_adjust: str,
    ms: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    smc = ms.get("smc") or {}
    if not ms.get("ok") or not smc.get("ok"):
        return None
    le = smc.get("last_event")
    if not le or str(le.get("bar_date") or "")[:10] != target_date_s:
        return None

    obs: List[Dict[str, Any]] = list(smc.get("order_blocks") or [])
    fvgs: List[Dict[str, Any]] = list(smc.get("fvgs") or [])
    active_obs = [b for b in obs if b.get("status") == "active"]
    open_fvgs = [f for f in fvgs if f.get("status") in ("open", "partial")]

    nearest_ob = _pick_nearest_zone(active_obs, le.get("close"))
    nearest_fvg = _pick_nearest_zone(open_fvgs, le.get("close"))

    ms_params = ms.get("params") or {}
    merged_params = dict(smc.get("params") or {})
    if ms_params.get("sample_bars") is not None:
        merged_params["sample_bars"] = ms_params["sample_bars"]
    if ms_params.get("design_window") is not None:
        merged_params["design_window"] = ms_params["design_window"]

    detail = {
        "last_event": le,
        "order_blocks": obs,
        "fvgs": fvgs,
        "points": ms.get("points") or [],
        "trend_meta": ms.get("trend_meta") or {},
        "params": merged_params,
        "structure_bias_note": smc.get("structure_bias_note"),
        "price_action": smc.get("price_action"),
    }

    return {
        "code": code,
        "name": name,
        "market_type": market_type,
        "period": period,
        "trade_date": target_date_s,
        "event_type": le.get("type") or "",
        "direction": le.get("direction") or "",
        "event_key": le.get("event_key") or "",
        "event_key_label": le.get("event_key_label") or "",
        "level": le.get("level"),
        "level_date": le.get("level_date"),
        "close": le.get("close"),
        "excess_pct": le.get("excess_pct"),
        "buffer_mult": le.get("buffer_mult"),
        "atr": ms.get("atr"),
        "trend": ms.get("trend"),
        "trend_label": ms.get("trend_label"),
        "structure_bias": smc.get("structure_bias"),
        "structure_bias_label": smc.get("structure_bias_label"),
        "price_adjust": price_adjust,
        "active_ob_count": len(active_obs),
        "open_fvg_count": len(open_fvgs),
        "nearest_ob_direction": nearest_ob.get("direction") if nearest_ob else None,
        "nearest_ob_low": nearest_ob.get("low") if nearest_ob else None,
        "nearest_ob_high": nearest_ob.get("high") if nearest_ob else None,
        "nearest_fvg_direction": nearest_fvg.get("direction") if nearest_fvg else None,
        "nearest_fvg_low": nearest_fvg.get("low") if nearest_fvg else None,
        "nearest_fvg_high": nearest_fvg.get("high") if nearest_fvg else None,
        "smc_summary": smc.get("summary") or "",
        "detail": detail,
    }


def evaluate_stock_for_smc_date(
    code: str,
    name: str,
    bars_window: Sequence[Dict[str, Any]],
    factors: Optional[Sequence[Tuple[date, float]]],
    target_date_s: str,
    *,
    market_type: str = "CN",
    period: str = "daily",
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], str]:
    """评估单只股票在 target_date 是否触发 SMC 结构事件，并单独收集当日扫单。

    ``period=daily``：``bars_window`` 为日线，末根须等于 ``target_date_s``。
    ``period=weekly``：``bars_window`` 仍为日线；内部聚合成周五标签周线，
    ``target_date_s`` 为已收盘周周五标签。
    ``period=monthly``：日线聚合成月末交易日标签月线，
    ``target_date_s`` 为已收盘月末交易日。

    返回 (结构事件或 None, 扫单或 None, status)，status ∈ {'hit', 'none', 'skip'}。
    hit 只表示当日有结构事件。扫单可以在没有结构事件时单独出现。
    """
    prd = _normalize_period(period)
    if not bars_window:
        return None, None, "skip"

    mkt = str(market_type or "CN").strip().upper()
    lookback = _period_lookback_bars(prd)
    min_swing = _period_min_swing_bars(prd)

    if prd in ("weekly", "monthly"):
        # 日线需至少能聚出若干周/月；用日线根数下限近似
        if len(bars_window) < MIN_REQUIRED_BARS:
            return None, None, "skip"
        last_daily = last_daily_date_on_or_before(bars_window, target_date_s)
        if not last_daily:
            return None, None, "skip"
        asof_d = date.fromisoformat(last_daily)
        # 点时复权锚定到该周/月最后可见交易日
        if mkt in INDEX_BOARD_MARKET_TYPES:
            adj_daily, price_adjust = list(bars_window), "none"
        else:
            adj_daily, price_adjust = apply_local_qfq_point_in_time(
                bars_window, factors, asof_d
            )
        if prd == "weekly":
            agg_bars = daily_bars_to_weekly_for_smc(
                adj_daily,
                through_friday=target_date_s,
                max_bars=lookback,
            )
        else:
            agg_bars = daily_bars_to_monthly_for_smc(
                adj_daily,
                through_month_end=target_date_s,
                max_bars=lookback,
            )
        if len(agg_bars) < MIN_REQUIRED_BARS:
            return None, None, "skip"
        if str(agg_bars[-1].get("date") or "")[:10] != target_date_s:
            return None, None, "skip"
        eval_bars = agg_bars
    else:
        if len(bars_window) < MIN_REQUIRED_BARS:
            return None, None, "skip"
        if str(bars_window[-1].get("date") or "")[:10] != target_date_s:
            return None, None, "skip"
        asof_d = date.fromisoformat(target_date_s)
        window = (
            bars_window[-lookback:] if len(bars_window) > lookback else bars_window
        )
        if mkt in INDEX_BOARD_MARKET_TYPES:
            # 指数/板块与详情页一致：一律不复权，忽略传入因子
            eval_bars, price_adjust = list(window), "none"
        else:
            eval_bars, price_adjust = apply_local_qfq_point_in_time(
                window, factors, asof_d
            )

    scan = _stage1_scan(eval_bars, target_date_s, max_bars=lookback)
    sweep_rec = _build_sweep_record(
        code=code,
        name=name,
        market_type=mkt,
        period=prd,
        target_date_s=target_date_s,
        price_adjust=price_adjust,
        sweep=scan.get("sweep") if scan else None,
    )
    if not scan or not scan.get("structure_today"):
        return None, sweep_rec, "none"

    # Stage 2：仅对触发结构事件的标的调用完整分析（与分析页周/日口径一致）
    ms = analyze_market_structure(
        eval_bars,
        max_bars=lookback,
        fractal_left=DEFAULT_FRACTAL,
        fractal_right=DEFAULT_FRACTAL,
        min_swing_bars=min_swing,
        max_points=12,
        period=prd,
    )
    rec = _build_event_record(
        code=code,
        name=name,
        market_type=market_type,
        period=prd,
        target_date_s=target_date_s,
        price_adjust=price_adjust,
        ms=ms,
    )
    if rec is None:
        return None, sweep_rec, "none"
    return rec, sweep_rec, "hit"


def evaluate_single_stock_smc_event(
    code: str,
    name: str,
    bars_window: Sequence[Dict[str, Any]],
    factors: Optional[Sequence[Tuple[date, float]]],
    target_date_s: str,
    *,
    market_type: str = "CN",
    period: str = "daily",
) -> Tuple[Optional[Dict[str, Any]], str]:
    """兼容旧调用：只返回结构事件。扫单由批算路径单独收集。"""
    rec, _sweep, status = evaluate_stock_for_smc_date(
        code,
        name,
        bars_window,
        factors,
        target_date_s,
        market_type=market_type,
        period=period,
    )
    return rec, status


def _worker_eval_chunk(
    payload: Tuple[
        List[Tuple[str, str, List[Dict[str, Any]], Optional[List[Tuple[date, float]]]]],
        str,
        str,
        str,
    ]
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int, int]:
    chunk, target_date_s, market_type, period = payload
    hits: List[Dict[str, Any]] = []
    sweeps: List[Dict[str, Any]] = []
    screened = 0
    skipped = 0
    for code, name, bars, factors in chunk:
        rec, sweep, status = evaluate_stock_for_smc_date(
            code,
            name,
            bars,
            factors,
            target_date_s,
            market_type=market_type,
            period=period,
        )
        if status == "skip":
            skipped += 1
        else:
            screened += 1
            if rec is not None:
                hits.append(rec)
            if sweep is not None:
                sweeps.append(sweep)
    return hits, sweeps, screened, skipped


def _run_tasks_for_date(
    tasks: List[Tuple[str, str, List[Dict[str, Any]], Optional[List[Tuple[date, float]]]]],
    target_date_s: str,
    *,
    market_type: str,
    period: str,
    workers: int,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int, int]:
    if not tasks:
        return [], [], 0, 0
    # 默认按股票分批后，单批通常不到 800 只，留在当前进程即可。
    # 工作流节点本身已是 spawn 子进程并持有 Queue 线程，Linux 默认 fork 会卡死，
    # 因此真正开池时固定用 spawn。
    use_pool = workers > 1 and len(tasks) >= 800
    if not use_pool:
        return _worker_eval_chunk((tasks, target_date_s, market_type, period))

    chunk_size = max(100, (len(tasks) + workers * 2 - 1) // (workers * 2))
    chunks = [
        (tasks[i : i + chunk_size], target_date_s, market_type, period)
        for i in range(0, len(tasks), chunk_size)
    ]
    all_hits: List[Dict[str, Any]] = []
    all_sweeps: List[Dict[str, Any]] = []
    screened = 0
    skipped = 0
    with ProcessPoolExecutor(max_workers=workers, mp_context=mp.get_context("spawn")) as pool:
        for hits, sweeps, sc, sk in pool.map(_worker_eval_chunk, chunks):
            all_hits.extend(hits)
            all_sweeps.extend(sweeps)
            screened += sc
            skipped += sk
    return all_hits, all_sweeps, screened, skipped


def _resolve_compute_target_date(
    db: Session,
    *,
    trade_date: Optional[str],
    market_type: str,
    period: str,
) -> Optional[str]:
    """解析单次批算目标日：日线=交易日；周线=已收盘周五；月线=已收盘月末交易日。

    周五或自然月末若是 A 股节假日，目标提前到该周/该月最后一个交易日对应的标签。
    """
    as_of = _norm_date_str(trade_date) if trade_date else _resolve_latest_trade_date(
        db, market_type
    )
    if not as_of:
        return None
    if period == "weekly":
        d0 = (date.fromisoformat(as_of) - timedelta(days=40)).isoformat()
        d1 = (date.fromisoformat(as_of) + timedelta(days=10)).isoformat()
        trade_dates = _load_trading_dates_in_range(db, d0, as_of, market_type=market_type)
        holidays = _load_cn_holidays(db, as_of, d1)
        return resolve_smc_weekly_target_friday(as_of, trade_dates, holidays=holidays)
    if period == "monthly":
        d0 = (date.fromisoformat(as_of) - timedelta(days=120)).isoformat()
        # 略向后垫到自然月末，便于「月底节假日是否还有交易日」判定
        as_of_d = date.fromisoformat(as_of)
        if as_of_d.month == 12:
            month_end = date(as_of_d.year, 12, 31)
        else:
            month_end = date(as_of_d.year, as_of_d.month + 1, 1) - timedelta(days=1)
        d1 = max(as_of_d + timedelta(days=40), month_end).isoformat()
        trade_dates = _load_trading_dates_in_range(db, d0, d1, market_type=market_type)
        holidays = _load_cn_holidays(db, as_of, month_end.isoformat())
        return resolve_smc_monthly_target_month_end(as_of, trade_dates, holidays=holidays)
    return as_of


def compute_smc_events_for_date(
    db: Session,
    *,
    trade_date: Optional[str] = None,
    market_type: str = "CN",
    period: str = "daily",
    stock_codes: Optional[Sequence[str]] = None,
    workers: Optional[int] = None,
    persist: bool = True,
) -> Dict[str, Any]:
    """计算（并可选入库）单个交易日 / 已收盘周 / 已收盘月的 SMC 结构事件。"""
    t_start = time.perf_counter()
    mkt = _normalize_market_type(market_type)
    prd = _normalize_period(period)
    cal_buf = _period_calendar_buffer_days(prd)

    target_date_s = _resolve_compute_target_date(
        db, trade_date=trade_date, market_type=mkt, period=prd
    )
    if not target_date_s:
        if prd == "weekly":
            err = f"无法解析已收盘周 ({mkt})"
        elif prd == "monthly":
            err = f"无法解析已收盘月 ({mkt})"
        else:
            err = f"行情表无可用交易日 ({mkt})"
        return {
            "ok": False,
            "error": err,
            "trade_date": None,
            "screened": 0,
            "hit_count": 0,
            "saved": 0,
            "deleted_stale": 0,
            "period": prd,
        }

    d_end = date.fromisoformat(target_date_s)
    min_date_s = (d_end - timedelta(days=cal_buf)).isoformat()
    if prd == "weekly":
        code_min, code_max = week_span_for_friday(target_date_s)
    elif prd == "monthly":
        code_min, code_max = month_span_for_month_end(target_date_s)
    else:
        code_min = code_max = target_date_s

    scope_list = (
        [str(c).strip() for c in stock_codes if str(c).strip()]
        if stock_codes is not None
        else None
    )
    codes = _list_codes_in_window(
        db,
        min_date=code_min,
        max_date=code_max,
        market_type=mkt,
        stock_codes=stock_codes,
    )
    batches = _chunk_codes(codes, _code_batch_size(cal_buf)) or [[]]

    w = max(1, int(workers)) if workers is not None else _default_workers()
    t_comp = time.perf_counter()
    hits: List[Dict[str, Any]] = []
    sweep_hits: List[Dict[str, Any]] = []
    screened = 0
    skipped = 0
    saved = 0
    sweep_saved = 0
    for batch_i, batch_codes in enumerate(batches, start=1):
        if not batch_codes:
            continue
        by_code, names = _preload_daily_bars_range(
            db,
            min_date=min_date_s,
            max_date=target_date_s,
            market_type=mkt,
            stock_codes=batch_codes,
        )
        factors_map: Dict[str, List[Tuple[date, float]]] = {}
        if mkt not in INDEX_BOARD_MARKET_TYPES:
            factors_map = _preload_local_adj_factors(db, stock_codes=batch_codes)

        tasks: List[Tuple[str, str, List[Dict[str, Any]], Optional[List[Tuple[date, float]]]]] = []
        for code, bars in by_code.items():
            if not bars:
                continue
            if prd == "weekly":
                # 该周至少有一根日 K，且能截到周五标签（含周五休市）
                if not last_daily_date_on_or_before(bars, target_date_s):
                    continue
                if str(bars[0]["date"]) > target_date_s:
                    continue
                slice_n = max(WEEKLY_LOOKBACK_BARS * 7, 400)
                tasks.append(
                    (
                        code,
                        names.get(code) or "",
                        bars[-slice_n:],
                        factors_map.get(code),
                    )
                )
            elif prd == "monthly":
                if not last_daily_date_on_or_before(bars, target_date_s):
                    continue
                if str(bars[0]["date"]) > target_date_s:
                    continue
                slice_n = max(MONTHLY_LOOKBACK_BARS * 31, 800)
                tasks.append(
                    (
                        code,
                        names.get(code) or "",
                        bars[-slice_n:],
                        factors_map.get(code),
                    )
                )
            else:
                if bars[-1]["date"] != target_date_s:
                    continue
                tasks.append(
                    (
                        code,
                        names.get(code) or "",
                        bars[-DEFAULT_LOOKBACK_BARS:],
                        factors_map.get(code),
                    )
                )
        batch_hits, batch_sweeps, batch_screened, batch_skipped = _run_tasks_for_date(
            tasks, target_date_s, market_type=mkt, period=prd, workers=w
        )
        screened += batch_screened
        skipped += batch_skipped
        if persist:
            saved += upsert_smc_events(db, batch_hits)
            sweep_saved += upsert_liquidity_sweeps(db, batch_sweeps)
            db.commit()
        else:
            hits.extend(batch_hits)
            sweep_hits.extend(batch_sweeps)
        logger.info(
            "SMC %s算批次 %s/%s date=%s mkt=%s codes=%s screened=%s hits=%s",
            _period_label_zh(prd),
            batch_i,
            len(batches),
            target_date_s,
            mkt,
            len(batch_codes),
            batch_screened,
            len(batch_hits),
        )
        if persist:
            hits.extend({"code": h["code"], "price_adjust": h.get("price_adjust")} for h in batch_hits)
            sweep_hits.extend({"code": s["code"]} for s in batch_sweeps)

    compute_sec = time.perf_counter() - t_comp
    deleted_stale = 0
    sweep_deleted = 0
    if persist:
        deleted_stale = delete_stale_smc_events(
            db,
            trade_date=target_date_s,
            market_type=mkt,
            period=prd,
            keep_codes=[h["code"] for h in hits],
            scope_codes=scope_list,
        )
        sweep_deleted = delete_stale_liquidity_sweeps(
            db,
            trade_date=target_date_s,
            market_type=mkt,
            period=prd,
            keep_codes=[s["code"] for s in sweep_hits],
            scope_codes=scope_list,
        )
        db.commit()

    elapsed = round(time.perf_counter() - t_start, 2)
    qfq_cnt = sum(1 for h in hits if h.get("price_adjust") == "qfq")
    logger.info(
        "SMC 结构事件%s算完成 date=%s mkt=%s screened=%s skipped=%s hits=%s (qfq=%s) saved=%s deleted=%s compute=%.2fs total=%.2fs workers=%s",
        _period_label_zh(prd),
        target_date_s,
        mkt,
        screened,
        skipped,
        len(hits),
        qfq_cnt,
        saved,
        deleted_stale,
        compute_sec,
        elapsed,
        w,
    )
    return {
        "ok": True,
        "trade_date": target_date_s,
        "market_type": mkt,
        "period": prd,
        "screened": screened,
        # 不能用 skipped：工作流把 payload.skipped 当成「整步跳过」。这里只是 K 线不足的只数。
        "skipped_count": skipped,
        "hit_count": len(hits),
        "saved": saved,
        "deleted_stale": deleted_stale,
        "sweep_hit_count": len(sweep_hits),
        "sweep_saved": sweep_saved,
        "sweep_deleted_stale": sweep_deleted,
        "qfq_hits": qfq_cnt,
        "none_hits": len(hits) - qfq_cnt,
        "compute_sec": round(compute_sec, 2),
        "elapsed_sec": elapsed,
        "workers": w,
        "items": hits if not persist else None,
    }


def compute_smc_events_for_range(
    db: Session,
    *,
    start_date: str,
    end_date: str,
    market_type: str = "CN",
    period: str = "daily",
    stock_codes: Optional[Sequence[str]] = None,
    workers: Optional[int] = None,
    persist: bool = True,
) -> Dict[str, Any]:
    """历史区间内存切片批量补算：日线按交易日；周线按已收盘周五；月线按已收盘月末。"""
    t_start = time.perf_counter()
    mkt = _normalize_market_type(market_type)
    prd = _normalize_period(period)
    s_date = _norm_date_str(start_date)
    e_date = _norm_date_str(end_date)
    if s_date > e_date:
        s_date, e_date = e_date, s_date

    cal_buf = _period_calendar_buffer_days(prd)
    # 周/月已收盘判定需要 end 之外少许交易日上下文
    pad_before = 40 if prd == "monthly" else 14
    pad_after = 40 if prd == "monthly" else 0
    td_pad_start = (
        date.fromisoformat(s_date) - timedelta(days=pad_before)
    ).isoformat()
    td_pad_end = (
        date.fromisoformat(e_date) + timedelta(days=pad_after)
    ).isoformat()
    all_trade_dates = _load_trading_dates_in_range(
        db, td_pad_start, td_pad_end, market_type=mkt
    )

    if prd == "weekly":
        hol_end = (date.fromisoformat(e_date) + timedelta(days=10)).isoformat()
        holidays = _load_cn_holidays(db, s_date, hol_end)
        target_dates = list_closed_week_fridays_in_range(
            s_date, e_date, all_trade_dates, as_of=e_date, holidays=holidays
        )
    elif prd == "monthly":
        end_d = date.fromisoformat(e_date)
        if end_d.month == 12:
            month_end = date(end_d.year, 12, 31)
        else:
            month_end = date(end_d.year, end_d.month + 1, 1) - timedelta(days=1)
        holidays = _load_cn_holidays(db, s_date, month_end.isoformat())
        target_dates = list_closed_month_ends_in_range(
            s_date, e_date, all_trade_dates, as_of=e_date, holidays=holidays
        )
    else:
        target_dates = [
            d for d in all_trade_dates if s_date <= d <= e_date
        ]

    if not target_dates:
        return {
            "ok": True,
            "start_date": s_date,
            "end_date": e_date,
            "market_type": mkt,
            "period": prd,
            "dates": [],
            "results": [],
            "screened": 0,
            "hit_count": 0,
            "saved": 0,
            "deleted_stale": 0,
            "elapsed_sec": round(time.perf_counter() - t_start, 2),
        }

    # 若只有 1 个目标日，直接复用单日/单周路径
    if len(target_dates) == 1:
        one = compute_smc_events_for_date(
            db,
            trade_date=target_dates[0],
            market_type=mkt,
            period=prd,
            stock_codes=stock_codes,
            workers=workers,
            persist=persist,
        )
        return {
            "ok": bool(one.get("ok")),
            "start_date": s_date,
            "end_date": e_date,
            "market_type": mkt,
            "period": prd,
            "dates": [target_dates[0]],
            "results": [one],
            "screened": one.get("screened", 0),
            "hit_count": one.get("hit_count", 0),
            "saved": one.get("saved", 0),
            "deleted_stale": one.get("deleted_stale", 0),
            "elapsed_sec": one.get("elapsed_sec", 0.0),
        }

    min_date_s = (
        date.fromisoformat(target_dates[0]) - timedelta(days=cal_buf)
    ).isoformat()
    span_days = (
        date.fromisoformat(target_dates[-1]) - date.fromisoformat(min_date_s)
    ).days + 1
    scope_list = (
        [str(c).strip() for c in stock_codes if str(c).strip()]
        if stock_codes is not None
        else None
    )
    codes = _list_codes_in_window(
        db,
        min_date=min_date_s,
        max_date=target_dates[-1],
        market_type=mkt,
        stock_codes=stock_codes,
    )
    batches = _chunk_codes(codes, _code_batch_size(span_days)) or [[]]
    w = max(1, int(workers)) if workers is not None else _default_workers()
    weekly_slice_n = max(WEEKLY_LOOKBACK_BARS * 7, 400)
    monthly_slice_n = max(MONTHLY_LOOKBACK_BARS * 31, 800)

    day_acc: Dict[str, Dict[str, Any]] = {
        td: {
            "screened": 0,
            "skipped": 0,
            "hit_count": 0,
            "saved": 0,
            "keep": [],
            "sweep_hit_count": 0,
            "sweep_saved": 0,
            "sweep_keep": [],
            "elapsed": 0.0,
        }
        for td in target_dates
    }

    for batch_i, batch_codes in enumerate(batches, start=1):
        if not batch_codes:
            continue
        by_code, names = _preload_daily_bars_range(
            db,
            min_date=min_date_s,
            max_date=target_dates[-1],
            market_type=mkt,
            stock_codes=batch_codes,
        )
        factors_map: Dict[str, List[Tuple[date, float]]] = {}
        if mkt not in INDEX_BOARD_MARKET_TYPES:
            factors_map = _preload_local_adj_factors(db, stock_codes=batch_codes)
        code_dates: Dict[str, List[str]] = {
            code: [b["date"] for b in bars] for code, bars in by_code.items()
        }
        for td in target_dates:
            t_day = time.perf_counter()
            tasks: List[
                Tuple[str, str, List[Dict[str, Any]], Optional[List[Tuple[date, float]]]]
            ] = []
            for code, bars in by_code.items():
                dts = code_dates[code]
                pos = bisect.bisect_right(dts, td)
                if pos < MIN_REQUIRED_BARS:
                    continue
                if prd == "weekly":
                    # 该周至少有一根落在 (周一..周五] 的日 K
                    mon_s, _ = week_span_for_friday(td)
                    if dts[pos - 1] < mon_s:
                        continue
                    start_i = max(0, pos - weekly_slice_n)
                elif prd == "monthly":
                    mon_s, _ = month_span_for_month_end(td)
                    if dts[pos - 1] < mon_s:
                        continue
                    start_i = max(0, pos - monthly_slice_n)
                else:
                    if dts[pos - 1] != td:
                        continue
                    start_i = max(0, pos - DEFAULT_LOOKBACK_BARS)
                tasks.append(
                    (
                        code,
                        names.get(code) or "",
                        bars[start_i:pos],
                        factors_map.get(code),
                    )
                )
            hits, sweeps, screened, skipped = _run_tasks_for_date(
                tasks, td, market_type=mkt, period=prd, workers=w
            )
            acc = day_acc[td]
            acc["screened"] += screened
            acc["skipped"] += skipped
            acc["hit_count"] += len(hits)
            acc["keep"].extend(h["code"] for h in hits)
            acc["sweep_hit_count"] += len(sweeps)
            acc["sweep_keep"].extend(s["code"] for s in sweeps)
            acc["elapsed"] += time.perf_counter() - t_day
            if persist and (hits or sweeps):
                if hits:
                    acc["saved"] += upsert_smc_events(db, hits)
                if sweeps:
                    acc["sweep_saved"] += upsert_liquidity_sweeps(db, sweeps)
                db.commit()
        logger.info(
            "SMC 区间回填批次 %s/%s period=%s codes=%s",
            batch_i,
            len(batches),
            prd,
            len(batch_codes),
        )

    day_results: List[Dict[str, Any]] = []
    total_saved = 0
    total_hits = 0
    total_screened = 0
    total_deleted = 0
    total_sweep_hits = 0
    total_sweep_saved = 0
    for td in target_dates:
        acc = day_acc[td]
        deleted_stale = 0
        if persist:
            deleted_stale = delete_stale_smc_events(
                db,
                trade_date=td,
                market_type=mkt,
                period=prd,
                keep_codes=acc["keep"],
                scope_codes=scope_list,
            )
            delete_stale_liquidity_sweeps(
                db,
                trade_date=td,
                market_type=mkt,
                period=prd,
                keep_codes=acc["sweep_keep"],
                scope_codes=scope_list,
            )
            db.commit()
        day_sec = round(float(acc["elapsed"]), 2)
        total_saved += int(acc["saved"])
        total_hits += int(acc["hit_count"])
        total_screened += int(acc["screened"])
        total_deleted += deleted_stale
        total_sweep_hits += int(acc["sweep_hit_count"])
        total_sweep_saved += int(acc["sweep_saved"])
        day_results.append(
            {
                "ok": True,
                "trade_date": td,
                "screened": acc["screened"],
                "skipped_count": acc["skipped"],
                "hit_count": acc["hit_count"],
                "saved": acc["saved"],
                "deleted_stale": deleted_stale,
                "sweep_hit_count": acc["sweep_hit_count"],
                "sweep_saved": acc["sweep_saved"],
                "elapsed_sec": day_sec,
            }
        )
        logger.info(
            "SMC 区间回填进度 date=%s period=%s screened=%s hits=%s saved=%s "
            "sweeps=%s sweep_saved=%s elapsed=%.2fs",
            td,
            prd,
            acc["screened"],
            acc["hit_count"],
            acc["saved"],
            acc["sweep_hit_count"],
            acc["sweep_saved"],
            day_sec,
        )

    elapsed = round(time.perf_counter() - t_start, 2)
    return {
        "ok": True,
        "start_date": s_date,
        "end_date": e_date,
        "market_type": mkt,
        "period": prd,
        "dates": target_dates,
        "results": day_results,
        "screened": total_screened,
        "hit_count": total_hits,
        "saved": total_saved,
        "deleted_stale": total_deleted,
        "sweep_hit_count": total_sweep_hits,
        "sweep_saved": total_sweep_saved,
        "elapsed_sec": elapsed,
        "workers": w,
    }


def compute_smc_events_for_full_history(
    db: Session,
    *,
    market_type: str = "CN",
    period: str = "daily",
    stock_codes: Optional[Sequence[str]] = None,
    workers: Optional[int] = None,
    persist: bool = True,
) -> Dict[str, Any]:
    """按指定个股或指数的全部历史逐日/逐周/逐月点时补算。

    计算基础是该代码在对应行情表中的全部有效日线（首根到最新一根），
    不要求调用方再给日期区间。日线每个交易日只用最近 ``DEFAULT_LOOKBACK_BARS``
    根；周线按已收盘周五、月线按已收盘月末交易日回放。
    必须显式给出代码，且单次不超过 ``FULL_HISTORY_MAX_CODES``。
    """
    mkt = _normalize_market_type(market_type)
    prd = _normalize_period(period)
    codes = _explicit_codes(stock_codes)
    if not codes:
        return {
            "ok": False,
            "error": "全部历史补算需要指定个股或指数代码",
            "basis": "full_history",
            "market_type": mkt,
            "period": prd,
            "screened": 0,
            "hit_count": 0,
            "saved": 0,
            "deleted_stale": 0,
        }
    if len(codes) > FULL_HISTORY_MAX_CODES:
        return {
            "ok": False,
            "error": f"全部历史补算单次最多 {FULL_HISTORY_MAX_CODES} 个代码",
            "basis": "full_history",
            "market_type": mkt,
            "period": prd,
            "stock_codes": codes,
            "screened": 0,
            "hit_count": 0,
            "saved": 0,
            "deleted_stale": 0,
        }

    span = resolve_quote_history_span(db, market_type=mkt, stock_codes=codes)
    if span is None:
        return {
            "ok": False,
            "error": f"{mkt} 下这些代码没有可用日线",
            "basis": "full_history",
            "market_type": mkt,
            "period": prd,
            "stock_codes": codes,
            "screened": 0,
            "hit_count": 0,
            "saved": 0,
            "deleted_stale": 0,
        }

    history_start, history_end, codes_with_bars = span
    out = compute_smc_events_for_range(
        db,
        start_date=history_start,
        end_date=history_end,
        market_type=mkt,
        period=prd,
        stock_codes=codes,
        workers=workers,
        persist=persist,
    )
    out["basis"] = "full_history"
    out["history_start"] = history_start
    out["history_end"] = history_end
    out["codes_with_bars"] = codes_with_bars
    out["stock_codes"] = codes
    out["lookback_bars"] = _period_lookback_bars(prd)
    return out
