# -*- coding: utf-8 -*-
"""SMC 独立策略数据加载层：复用 batch_engine 预加载与点时前复权，支持 ST/板型过滤。"""

from __future__ import annotations

import bisect
import logging
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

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
    """A 股板块归类：MAIN / CYB / SZ_SME / KCB / BJ（补齐创业板 302 前缀）。"""
    c = norm_stock_code(code)
    if c.startswith(("688", "689")):
        return "KCB"
    if c.startswith(("300", "301", "302")):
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

    def preload_weekly_bear_dates(
        self,
        db: Session,
        *,
        codes: Sequence[str],
        target_dates: Sequence[str],
        market_type: str = "CN",
        lookback_days: Optional[int] = None,
    ) -> Dict[str, Set[str]]:
        """批量加载周线看跌背景，返回 {code: {target_date, ...}}（严格防前视：仅用 <= target_date 周线）。

        以最近一条周线事件方向（direction == 'bearish'）为准，不与尚未翻转的 structure_bias 绑定；
        周线出现看涨事件即解除看跌状态。默认不设过期天数硬截断（lookback_days=None），确保持续下跌不失效。
        """
        code_list = [str(c).strip() for c in (codes or []) if str(c).strip()]
        t_dates = sorted({str(d)[:10] for d in (target_dates or []) if str(d)[:10]})
        if not code_list or not t_dates:
            return {}
        try:
            d1 = t_dates[-1]
            d0 = (
                (date.fromisoformat(t_dates[0]) - timedelta(days=max(7, int(lookback_days)))).isoformat()
                if lookback_days is not None
                else None
            )
        except ValueError:
            return {}

        is_pg = False
        try:
            bind = db.get_bind()
            is_pg = bind is not None and bind.dialect.name == "postgresql"
        except Exception:
            is_pg = False

        try:
            date_lower_sql = "AND trade_date >= :d0" if d0 is not None else ""
            stmt = text(
                f"""
                SELECT code, trade_date, direction, structure_bias, trend
                FROM smc_structure_events
                WHERE market_type = :mkt
                  AND period = 'weekly'
                  AND code IN :codes
                  {date_lower_sql}
                  AND trade_date <= :d1
                ORDER BY code ASC, trade_date ASC
                """
            ).bindparams(bindparam("codes", expanding=True))
            params: Dict[str, Any] = {
                "mkt": str(market_type or "CN").strip().upper(),
                "codes": code_list,
                "d1": date.fromisoformat(d1) if is_pg else d1,
            }
            if d0 is not None:
                params["d0"] = date.fromisoformat(d0) if is_pg else d0
            rows = db.execute(stmt, params).fetchall()
        except Exception as exc:
            logger.debug("加载周线看跌背景失败，降级为空: %s", exc)
            try:
                db.rollback()
            except Exception:
                pass
            return {}

        by_code: Dict[str, List[Tuple[str, bool]]] = {}
        for r in rows:
            c = str(r[0] or "").strip()
            td = r[1].isoformat() if hasattr(r[1], "isoformat") else str(r[1] or "")[:10]
            if not c or not td:
                continue
            direction = str(r[2] or "").strip().lower()
            bias = str(r[3] or "").strip().lower()
            trend = str(r[4] or "").strip().lower()
            if direction in ("bullish", "bearish"):
                is_bear = direction == "bearish"
            else:
                is_bear = (bias == "bearish") or (trend == "downtrend")
            by_code.setdefault(c, []).append((td, is_bear))

        out: Dict[str, Set[str]] = {}
        lb = max(7, int(lookback_days)) if lookback_days is not None else None
        for c, evs in by_code.items():
            ev_dates = [e[0] for e in evs]
            bear_days: Set[str] = set()
            for td in t_dates:
                pos = bisect.bisect_right(ev_dates, td) - 1
                if pos < 0:
                    continue
                ev_d, is_bear = evs[pos]
                if not is_bear:
                    continue
                if lb is not None:
                    try:
                        delta = (date.fromisoformat(td) - date.fromisoformat(ev_d)).days
                    except ValueError:
                        continue
                    if delta < 0 or delta > lb:
                        continue
                bear_days.add(td)
            if bear_days:
                out[c] = bear_days
        return out

    def preload_daily_bearish_choch_dates(
        self,
        db: Session,
        *,
        codes: Sequence[str],
        start_date: str,
        end_date: str,
        market_type: str = "CN",
    ) -> Tuple[Dict[str, Set[str]], Set[str]]:
        """按单股覆盖度批量加载点时入库的日线看跌 CHOCH 日期。

        返回 (choch_dates_by_code, covered_codes)：
        - covered_codes：区间内在 smc_structure_events 有任意日线事件记录的股票集合；
        - 仅 covered_codes 中的股票使用点时表，缺失回填的个别股票由调用方单股回退现算。
        """
        code_list = [str(c).strip() for c in (codes or []) if str(c).strip()]
        if not code_list:
            return {}, set()
        d0 = str(start_date)[:10]
        d1 = str(end_date)[:10]
        is_pg = False
        try:
            bind = db.get_bind()
            is_pg = bind is not None and bind.dialect.name == "postgresql"
        except Exception:
            is_pg = False

        try:
            stmt = text(
                """
                SELECT code, trade_date, event_key
                FROM smc_structure_events
                WHERE market_type = :mkt
                  AND period = 'daily'
                  AND code IN :codes
                  AND trade_date >= :d0
                  AND trade_date <= :d1
                """
            ).bindparams(bindparam("codes", expanding=True))
            rows = db.execute(
                stmt,
                {
                    "mkt": str(market_type or "CN").strip().upper(),
                    "codes": code_list,
                    "d0": date.fromisoformat(d0) if is_pg else d0,
                    "d1": date.fromisoformat(d1) if is_pg else d1,
                },
            ).fetchall()
        except Exception as exc:
            logger.debug("加载点时看跌 CHOCH 失败，回退现算: %s", exc)
            try:
                db.rollback()
            except Exception:
                pass
            return {}, set()

        covered: Set[str] = set()
        out: Dict[str, Set[str]] = {}
        for r in rows:
            c = str(r[0] or "").strip()
            td = r[1].isoformat() if hasattr(r[1], "isoformat") else str(r[1] or "")[:10]
            ek = str(r[2] or "").strip().lower()
            if not c:
                continue
            covered.add(c)
            if ek == "choch_bearish" and td:
                out.setdefault(c, set()).add(td)
        return out, covered

    def preload_market_regime(
        self,
        db: Session,
        *,
        start_date: str,
        end_date: str,
        market_type: str = "CN",
        ma_period: int = 20,
    ) -> Dict[str, str]:
        """按大盘基准指数收盘与 MA20 关系返回 {trade_date: 'bull'|'bear'}（无指数数据时返回空字典）。"""
        if str(market_type or "CN").strip().upper() != "CN":
            return {}
        try:
            d0 = (date.fromisoformat(str(start_date)[:10]) - timedelta(days=60)).isoformat()
            d1 = str(end_date)[:10]
        except ValueError:
            return {}

        rows: List[Any] = []
        for idx_code in ("000300.SH", "000001.SH", "000300", "000001"):
            try:
                rows = db.execute(
                    text(
                        """
                        SELECT trade_date, close
                        FROM index_historical_quotes
                        WHERE ts_code = :code
                          AND trade_date >= :d0
                          AND trade_date <= :d1
                          AND close IS NOT NULL
                        ORDER BY trade_date ASC
                        """
                    ),
                    {"code": idx_code, "d0": d0, "d1": d1},
                ).fetchall()
                if len(rows) >= ma_period:
                    break
            except Exception:
                try:
                    db.rollback()
                except Exception:
                    pass
                return {}

        if len(rows) < ma_period:
            return {}
        closes: List[float] = []
        out: Dict[str, str] = {}
        p = max(2, int(ma_period))
        for r in rows:
            td = r[0].isoformat() if hasattr(r[0], "isoformat") else str(r[0] or "")[:10]
            try:
                c = float(r[1])
            except (TypeError, ValueError):
                continue
            closes.append(c)
            if len(closes) >= p:
                ma = sum(closes[-p:]) / p
                out[td] = "bull" if c >= ma else "bear"
        return out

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
