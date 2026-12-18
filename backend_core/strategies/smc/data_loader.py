# -*- coding: utf-8 -*-
"""SMC 独立策略数据加载层：复用 batch_engine 预加载与点时前复权，支持 ST/板型过滤。"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session

from backend_core.analysis.smc_events.batch_engine import (
    LOOKBACK_CALENDAR_BUFFER_DAYS,
    _list_codes_in_window,
    _load_trading_dates_in_range,
    _preload_daily_bars_range,
    _preload_local_adj_factors,
    _resolve_latest_trade_date,
    apply_local_qfq_point_in_time,
)


def norm_stock_code(code: Any) -> str:
    s = str(code or "").strip()
    if s.isdigit() and len(s) <= 6:
        return s.zfill(6)
    return s


def is_st_name(name: Optional[str]) -> bool:
    s = str(name or "").upper()
    return ("ST" in s) or ("退" in s)


def cn_board_segment_of(code: str) -> str:
    """A 股板块归类：MAIN / CYB / SZ_SME / KCB / BJ。"""
    c = norm_stock_code(code)
    if c.startswith(("688", "689")):
        return "KCB"
    if c.startswith(("300", "301")):
        return "CYB"
    if c.startswith("002"):
        return "SZ_SME"
    if c.startswith(("8", "4", "920")):
        return "BJ"
    return "MAIN"


def filter_codes_by_cn_segments(
    codes: Sequence[str],
    cn_board_segments: Optional[Sequence[str]],
) -> List[str]:
    segs = {str(s).strip().upper() for s in (cn_board_segments or []) if str(s).strip()}
    segs.discard("ALL")
    if not segs:
        return list(codes)
    return [c for c in codes if cn_board_segment_of(c) in segs]


class SMCDataLoader:
    """封装 SMC 策略行情与复权因子加载（只读，不触发外网拉取）。"""

    def latest_trade_date(self, db: Session, market_type: str = "CN") -> Optional[str]:
        return _resolve_latest_trade_date(db, market_type=market_type)

    def trading_dates(
        self,
        db: Session,
        start_date: str,
        end_date: str,
        *,
        market_type: str = "CN",
    ) -> List[str]:
        return _load_trading_dates_in_range(db, start_date, end_date, market_type=market_type)

    def list_universe_codes(
        self,
        db: Session,
        *,
        start_date: str,
        end_date: str,
        market_type: str = "CN",
        stock_codes: Optional[Sequence[str]] = None,
        cn_board_segments: Optional[Sequence[str]] = None,
    ) -> List[str]:
        codes = _list_codes_in_window(
            db,
            min_date=start_date,
            max_date=end_date,
            market_type=market_type,
            stock_codes=stock_codes,
        )
        if str(market_type or "CN").upper() == "CN" and cn_board_segments:
            codes = filter_codes_by_cn_segments(codes, cn_board_segments)
        return codes

    def preload_chunk(
        self,
        db: Session,
        *,
        codes: Sequence[str],
        start_date: str,
        end_date: str,
        market_type: str = "CN",
        calendar_buffer_days: int = LOOKBACK_CALENDAR_BUFFER_DAYS,
    ) -> Tuple[Dict[str, List[Dict[str, Any]]], Dict[str, str], Dict[str, List[Tuple[date, float]]]]:
        min_load = (date.fromisoformat(str(start_date)[:10]) - timedelta(days=int(calendar_buffer_days))).isoformat()
        by_code, names = _preload_daily_bars_range(
            db,
            min_date=min_load,
            max_date=str(end_date)[:10],
            market_type=market_type,
            stock_codes=codes,
        )
        factors_map = _preload_local_adj_factors(db, stock_codes=codes)
        return by_code, names, factors_map

    def apply_qfq_asof(
        self,
        bars: Sequence[Dict[str, Any]],
        factors: Optional[Sequence[Tuple[date, float]]],
        asof_date: date,
    ) -> Tuple[List[Dict[str, Any]], str]:
        return apply_local_qfq_point_in_time(bars, factors, asof_date)

    def index_gate_pass_dates(
        self,
        db: Session,
        *,
        start_date: str,
        end_date: str,
        index_code: str = "000001",
        ma_period: int = 20,
    ) -> Optional[Set[str]]:
        """返回宽基指数收盘价站上 MA(ma_period) 的交易日集合；若指数表不可用则返回 None（不拦截）。"""
        s_str = str(start_date)[:10]
        e_str = str(end_date)[:10]
        ma_n = max(2, int(ma_period or 20))
        buf_days = max(120, ma_n * 4)
        min_load = (date.fromisoformat(s_str) - timedelta(days=buf_days)).isoformat()
        code_clean = str(index_code or "000001").strip()
        try:
            rows = db.execute(
                text(
                    """
                    SELECT trade_date, close
                    FROM index_historical_quotes
                    WHERE code = :code
                      AND trade_date >= :min_d
                      AND trade_date <= :max_d
                      AND close IS NOT NULL
                    ORDER BY trade_date ASC
                    """
                ),
                {"code": code_clean, "min_d": min_load, "max_d": e_str},
            ).fetchall()
        except Exception:
            return None

        if not rows:
            return None

        pass_dates: Set[str] = set()
        closes: List[float] = []
        for dt_val, cl_val in rows:
            ds = dt_val.isoformat()[:10] if hasattr(dt_val, "isoformat") else str(dt_val)[:10]
            c = float(cl_val)
            closes.append(c)
            if len(closes) >= ma_n:
                ma = sum(closes[-ma_n:]) / ma_n
                if c > ma and s_str <= ds <= e_str:
                    pass_dates.add(ds)
        return pass_dates
