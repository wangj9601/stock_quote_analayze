# -*- coding: utf-8 -*-
"""个股分析共享数据上下文（StockAnalysisContext）。

第一性原理目标：
- 单次拉取单只股票的原始 K 线超集（至多 1~2 次索引扫描）与前复权因子（1 次）；
- 按各下游模块（levels / pattern / swing / gann）的原有字段、空值过滤、窗口与截止日语义
  提供只读切片副本，保证 100% 数值口径等价，同时避免重复扫库与重复算复权。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def _to_float_or_zero(v: Any) -> float:
    if v is None:
        return 0.0
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _to_float_or_none(v: Any) -> Optional[float]:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _query_raw_quotes_asc(
    db: Session,
    code: str,
    *,
    market: str,
    limit: int,
    asof: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """按 (code, date) 主键反向扫描取最近 limit 根，返回升序原始行超集。"""
    is_hk = str(market or "").upper() == "HK"
    table = "historical_quotes_hk" if is_hk else "historical_quotes"
    change_col = "change_amount" if is_hk else "change AS change_amount"
    where_date = "AND date <= :asof" if asof else ""
    sql = text(
        f"""
        SELECT code, name, date, open, high, low, close,
               volume, amount, change_percent, {change_col}, turnover_rate
        FROM {table}
        WHERE code = :code
          {where_date}
        ORDER BY date DESC
        LIMIT :lim
        """
    )
    params: Dict[str, Any] = {"code": code, "lim": int(limit)}
    if asof:
        params["asof"] = str(asof)[:10]
    rows = db.execute(sql, params).mappings().all()
    out: List[Dict[str, Any]] = []
    for r in reversed(rows):
        d_raw = r.get("date")
        d_str = d_raw.strftime("%Y-%m-%d") if hasattr(d_raw, "strftime") else str(d_raw or "")[:10]
        out.append(
            {
                "code": str(r.get("code") or code),
                "name": str(r.get("name") or ""),
                "date": d_str,
                "open": _to_float_or_none(r.get("open")),
                "high": _to_float_or_none(r.get("high")),
                "low": _to_float_or_none(r.get("low")),
                "close": _to_float_or_none(r.get("close")),
                "volume": _to_float_or_none(r.get("volume")),
                "amount": _to_float_or_none(r.get("amount")),
                "change_percent": _to_float_or_none(r.get("change_percent")),
                "change_amount": _to_float_or_none(r.get("change_amount")),
                "turnover_rate": _to_float_or_none(r.get("turnover_rate")),
            }
        )
    return out


class StockAnalysisContext:
    """单次请求的只读共享行情与复权上下文。"""

    def __init__(
        self,
        *,
        code: str,
        name: str,
        market: str,
        asof: Optional[str],
        use_realtime: bool,
        latest_bars_raw: List[Dict[str, Any]],
        asof_bars_raw: List[Dict[str, Any]],
        adj_factors: Optional[List[Dict[str, Any]]] = None,
        adj_meta: Optional[Dict[str, Any]] = None,
        adj_error: Optional[str] = None,
        realtime_meta: Optional[Dict[str, Any]] = None,
        latest_trade_date: Optional[str] = None,
    ) -> None:
        self.code = code
        self.name = name
        self.market = market
        self.asof = asof
        self.use_realtime = use_realtime
        self._latest_bars_raw = latest_bars_raw
        self._asof_bars_raw = asof_bars_raw
        self.adj_factors = adj_factors
        self.adj_meta = adj_meta
        self.adj_error = adj_error
        self.realtime_meta = realtime_meta
        self.latest_trade_date = latest_trade_date

        # 惰性缓存：同口径前复权仅计算一次
        self._levels_qfq_cache: Optional[List[Dict[str, Any]]] = None
        self._ohlc_qfq_cache: Dict[int, List[Dict[str, Any]]] = {}

    @classmethod
    def build(
        cls,
        db: Session,
        *,
        code: str,
        name: str,
        market: str,
        asof: Optional[str],
        use_realtime: bool,
        levels_limit: int = 750,
        asof_limit: int = 400,
    ) -> "StockAnalysisContext":
        from backend_api.utils.adj_quotes import AdjQuotesError, ensure_adj_factors
        from backend_api.utils.equity_code import infer_market_type, normalize_equity_code
        from backend_core.strategies.double_bottom.data_loader import resolve_effective_trade_date

        stock_code = normalize_equity_code(code) or str(code).strip()
        inferred_mkt = (infer_market_type(stock_code) or "").upper()
        if inferred_mkt == "HK" or (stock_code.isdigit() and len(stock_code) == 5):
            mkt = "HK"
        else:
            mkt = (market or inferred_mkt or "CN").upper()

        latest_trade_date = resolve_effective_trade_date(db, None, market=mkt)
        effective_asof = (
            resolve_effective_trade_date(db, asof, market=mkt) if asof else latest_trade_date
        )

        # 1. 拉取最新 750 根原始 K 线（供 levels；若 asof == latest 则直接复用给 pattern/swing/gann）
        latest_raw = _query_raw_quotes_asc(
            db, stock_code, market=mkt, limit=max(int(levels_limit), int(asof_limit)), asof=None
        )
        if not asof or str(effective_asof)[:10] >= str(latest_trade_date)[:10]:
            asof_raw = latest_raw
        else:
            # 历史基准日：若 latest_raw 已覆盖到足够早的日期可直接切片，否则独立查一次历史 400 根
            cutoff = str(effective_asof)[:10]
            sliced = [b for b in latest_raw if b["date"] <= cutoff]
            if len(sliced) >= int(asof_limit) or (latest_raw and latest_raw[0]["date"] > cutoff and False):
                asof_raw = sliced[-int(asof_limit) :]
            elif len(sliced) == len([b for b in latest_raw if b["date"] <= cutoff]) and len(latest_raw) < int(levels_limit):
                # 股票总上市天数本身不足 levels_limit，sliced 已经包含全部历史
                asof_raw = sliced[-int(asof_limit) :]
            else:
                asof_raw = _query_raw_quotes_asc(
                    db, stock_code, market=mkt, limit=int(asof_limit), asof=cutoff
                )

        # 2. 实时模式叠加当日实时价（仅拉一次，避免各模块重复外呼实时价）
        realtime_meta: Optional[Dict[str, Any]] = None
        if use_realtime:
            try:
                from backend_core.analysis.realtime_bars import (
                    apply_realtime_to_code_bars,
                    fetch_live_realtime_quote,
                )

                q = fetch_live_realtime_quote(db, stock_code)
                if q:
                    realtime_meta = {
                        "trade_date": q.get("trade_date"),
                        "current_price": q.get("current_price"),
                        "change_percent": q.get("change_percent"),
                        "source": q.get("source"),
                        "update_time": q.get("update_time"),
                        "open": q.get("open"),
                        "high": q.get("high"),
                        "low": q.get("low"),
                    }
                    asof_raw, rt_meta2 = apply_realtime_to_code_bars(
                        db, stock_code, list(asof_raw), prefer_live=True
                    )
                    if rt_meta2 and rt_meta2.get("trade_date"):
                        effective_asof = str(rt_meta2["trade_date"])[:10]
                        realtime_meta = rt_meta2
            except Exception as e:
                logger.debug("StockAnalysisContext realtime skip code=%s: %s", stock_code, e)

        # 3. 非实时模式统一拉取一次复权因子（使用 SAVEPOINT 隔离异常，避免污染主事务）
        adj_factors: Optional[List[Dict[str, Any]]] = None
        adj_meta: Optional[Dict[str, Any]] = None
        adj_error: Optional[str] = None
        if not use_realtime:
            try:
                with db.begin_nested():
                    ensured = ensure_adj_factors(
                        db,
                        stock_code,
                        force_refresh=False,
                        factor_source="auto",
                        prefer_db=True,
                    )
                adj_factors = ensured.get("factors")
                adj_meta = {
                    "source": ensured.get("source"),
                    "adj_factor_asof": ensured.get("adj_factor_asof"),
                    "factor_fetched": ensured.get("factor_fetched"),
                    "factor_source": ensured.get("factor_source"),
                }
            except AdjQuotesError as e:
                adj_error = e.message
            except Exception as e:
                logger.debug("StockAnalysisContext adj_factors skip code=%s: %s", stock_code, e)
                adj_error = str(e)

        resolved_name = name
        if not resolved_name and latest_raw:
            resolved_name = latest_raw[-1].get("name") or ""

        return cls(
            code=stock_code,
            name=resolved_name,
            market=mkt,
            asof=effective_asof,
            use_realtime=use_realtime,
            latest_bars_raw=latest_raw,
            asof_bars_raw=asof_raw,
            adj_factors=adj_factors,
            adj_meta=adj_meta,
            adj_error=adj_error,
            realtime_meta=realtime_meta,
            latest_trade_date=latest_trade_date,
        )

    def has_latest_bars(self) -> bool:
        return bool(self._latest_bars_raw)

    def bars_for_levels(self, *, adjust: str = "qfq", max_bars: int = 750) -> Tuple[Optional[List[Dict[str, Any]]], Optional[Dict[str, Any]]]:
        """返回与 StockAnalysisService._get_historical_data + apply_qfq_to_bars 100% 等价的副本。"""
        if not self._latest_bars_raw:
            return None, None
        raw_slice = self._latest_bars_raw[-int(max_bars) :]
        formatted = [
            {
                "code": b["code"],
                "name": b["name"],
                "date": b["date"],
                "open": _to_float_or_zero(b["open"]),
                "high": _to_float_or_zero(b["high"]),
                "low": _to_float_or_zero(b["low"]),
                "close": _to_float_or_zero(b["close"]),
                "volume": _to_float_or_zero(b["volume"]),
                "amount": _to_float_or_zero(b["amount"]),
                "change_percent": _to_float_or_zero(b["change_percent"]),
                "change_amount": _to_float_or_zero(b["change_amount"]),
                "turnover_rate": _to_float_or_zero(b["turnover_rate"]),
            }
            for b in raw_slice
        ]
        if adjust == "qfq":
            if self.adj_error or self.adj_factors is None:
                return None, None
            if self._levels_qfq_cache is None:
                from backend_api.utils.adj_quotes import apply_qfq_to_bars

                self._levels_qfq_cache = apply_qfq_to_bars(formatted, self.adj_factors)
            return [dict(b) for b in self._levels_qfq_cache], dict(self.adj_meta or {})
        return formatted, None

    def bars_for_ohlc(
        self,
        *,
        lookback: int,
        adjust: str = "qfq",
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """返回与 batch_load_ohlc_asc + apply_qfq_to_code_bars 100% 等价的 (bars, bars_raw, adj_meta)。

        严格过滤 high/low/close 为空的行，且只保留原有字段集合，避免引入 open 改变周线开盘价。
        """
        filtered = [
            {
                "date": b["date"],
                "high": float(b["high"]),
                "low": float(b["low"]),
                "close": float(b["close"]),
                "volume": _to_float_or_zero(b["volume"]),
            }
            for b in self._asof_bars_raw
            if b.get("high") is not None and b.get("low") is not None and b.get("close") is not None
        ]
        raw_slice = filtered[-int(lookback) :] if len(filtered) > int(lookback) else filtered
        if adjust != "qfq":
            return [dict(b) for b in raw_slice], [dict(b) for b in raw_slice], None

        if self.adj_error:
            raise ValueError(self.adj_error)
        if self.adj_factors is None:
            return [dict(b) for b in raw_slice], [dict(b) for b in raw_slice], None

        lb_key = int(lookback)
        if lb_key not in self._ohlc_qfq_cache:
            from backend_api.utils.adj_quotes import apply_qfq_to_bars

            self._ohlc_qfq_cache[lb_key] = apply_qfq_to_bars(raw_slice, self.adj_factors)
        return (
            [dict(b) for b in self._ohlc_qfq_cache[lb_key]],
            [dict(b) for b in raw_slice],
            dict(self.adj_meta or {}),
        )
