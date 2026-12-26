"""SBBR 数据加载：股本、日线、大盘收益。"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text

logger = logging.getLogger(__name__)


def _sbbr_lateral_sql_enabled() -> bool:
    return (os.getenv("SBBR_LATERAL_SQL") or "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )


def _is_postgresql_session(db: Any) -> bool:
    try:
        bind = getattr(db, "bind", None)
        if bind is None and hasattr(db, "get_bind"):
            bind = db.get_bind()
        dialect = getattr(bind, "dialect", None)
        return getattr(dialect, "name", "") == "postgresql"
    except Exception:
        return False


def _norm_code(code: str) -> str:
    s = str(code or "").strip()
    if s.isdigit() and len(s) <= 6:
        return s.zfill(6)
    return s


def _bar_from_quote_row(row: Any, offset: int = 0) -> Dict[str, Any]:
    """historical_quotes 一行 → 正序 bar。offset=0 时列从 date 起，批量查询则 code 在前、offset=1。"""
    d = row[offset]
    ds = d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else str(d)[:10]
    turn = row[offset + 7]
    return {
        "date": ds,
        "open": float(row[offset + 1] or 0),
        "high": float(row[offset + 2] or 0),
        "low": float(row[offset + 3] or 0),
        "close": float(row[offset + 4] or 0),
        "volume": float(row[offset + 5] or 0),
        "amount": float(row[offset + 6] or 0),
        "turnover_rate": float(turn) if turn is not None else None,
    }


def _is_oom_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    name = type(exc).__name__.lower()
    return (
        isinstance(exc, MemoryError)
        or "out of memory" in msg
        or "memoryerror" in name
        or "query result" in msg
        or "portalholdcontext" in msg
        or "内存用尽" in str(exc)
    )


def normalize_index_ts_code(index_code: str = "000001.SH") -> str:
    """将 000001 / sh000001 / 000001.SH 等规范为 index_historical_quotes.ts_code。"""
    raw = str(index_code or "000001").strip()
    if not raw:
        raw = "000001"
    upper = raw.upper()
    if upper.endswith(".SH") or upper.endswith(".SZ"):
        num, suf = upper.rsplit(".", 1)
        digits = "".join(ch for ch in num if ch.isdigit()) or "000001"
        return f"{digits.zfill(6)}.{suf}"
    try:
        from backend_core.data_collectors.akshare.cn_index_historical_collector import (
            code_to_ts_code,
        )

        return code_to_ts_code(raw)
    except Exception:
        lower = raw.lower()
        if lower.startswith("sh") and len(lower) > 2:
            return f"{lower[2:].zfill(6)}.SH"
        if lower.startswith("sz") and len(lower) > 2:
            return f"{lower[2:].zfill(6)}.SZ"
        digits = "".join(ch for ch in raw if ch.isdigit()) or "000001"
        return f"{digits.zfill(6)}.SH"


class SBBRDataLoader:
    def __init__(self, db_session=None):
        self._db = db_session

    def _session(self):
        if self._db is not None:
            return self._db
        from backend_api.database import SessionLocal

        return SessionLocal()

    def load_share_map(
        self,
        codes: Optional[List[str]] = None,
        as_of_date: Optional[str] = None,
    ) -> Dict[str, Dict[str, Any]]:
        db = self._session()
        own = self._db is None
        try:
            from backend_api.models import StockBasicInfo

            q = db.query(
                StockBasicInfo.code,
                StockBasicInfo.name,
                StockBasicInfo.total_shares,
                StockBasicInfo.free_float_shares,
                StockBasicInfo.industry,
            )
            if codes:
                codes_n = [_norm_code(c) for c in codes]
                q = q.filter(StockBasicInfo.code.in_(codes_n))
            out: Dict[str, Dict[str, Any]] = {}
            for r in q.all():
                out[_norm_code(r.code)] = {
                    "code": _norm_code(r.code),
                    "name": r.name,
                    "total_shares": r.total_shares,
                    "free_float_shares": r.free_float_shares,
                    "industry": r.industry,
                    "shares_source": "basic_info",
                }

            # stock_basic_info.free_float_shares 多为 IPO 初始流通盘，随解禁会失真；
            # 优先用行情表权威市值反推股本（总市值/现价、流通市值/现价）。
            rt = self.load_shares_from_realtime(
                list(out.keys()) or (codes or None), as_of_date=as_of_date
            )
            for code_n, rec in rt.items():
                info = out.setdefault(
                    code_n,
                    {
                        "code": code_n,
                        "name": None,
                        "total_shares": None,
                        "free_float_shares": None,
                        "industry": None,
                        "shares_source": "basic_info",
                    },
                )
                if rec.get("total_shares"):
                    info["total_shares"] = rec["total_shares"]
                if rec.get("free_float_shares"):
                    info["free_float_shares"] = rec["free_float_shares"]
                if rec.get("total_mv_yi") is not None:
                    info["total_mv_yi"] = rec["total_mv_yi"]
                if rec.get("circ_mv_yi") is not None:
                    info["circ_mv_yi"] = rec["circ_mv_yi"]
                if rec.get("quote_date"):
                    info["mv_trade_date"] = rec["quote_date"]
                info["shares_source"] = "realtime_mv"
            from .size_filter import finalize_share_info

            for info in out.values():
                finalize_share_info(info, as_of_date)
            return out
        finally:
            if own:
                db.close()

    def load_shares_from_realtime(
        self,
        codes: Optional[List[str]] = None,
        as_of_date: Optional[str] = None,
    ) -> Dict[str, Dict[str, Any]]:
        """从 stock_realtime_quote 取信号日及之前最近一行的市值，并反推股本。

        total_mv_yi 直接来自该行总市值（元→亿元），不再用今天的股本乘历史收盘价。
        total_shares = 该行总市值 / 该行现价。
        """
        db = self._session()
        own = self._db is None
        try:
            params: Dict[str, Any] = {}
            filters = [
                "(total_market_value IS NOT NULL OR circulating_market_value IS NOT NULL)",
            ]
            if codes:
                params["codes"] = [_norm_code(c) for c in codes]
                filters.append("code = ANY(:codes)")
            if as_of_date:
                params["d"] = as_of_date
                filters.append("trade_date <= :d")
            where = " AND ".join(filters)
            sql = text(
                f"""
                SELECT DISTINCT ON (code)
                    code, trade_date, current_price, total_market_value, circulating_market_value
                FROM stock_realtime_quote
                WHERE {where}
                ORDER BY code, trade_date DESC
                """
            )
            from .size_filter import market_value_yi

            out: Dict[str, Dict[str, Any]] = {}
            for r in db.execute(sql, params).fetchall():
                price = float(r[2]) if r[2] is not None else None
                tmv = float(r[3]) if r[3] is not None else None
                cmv = float(r[4]) if r[4] is not None else None
                total_yi = market_value_yi(tmv)
                circ_yi = market_value_yi(cmv)
                if total_yi is None and circ_yi is None:
                    continue
                px = price if price and price > 0 else None
                out[_norm_code(r[0])] = {
                    "quote_date": str(r[1])[:10] if r[1] is not None else None,
                    "total_mv_yi": total_yi,
                    "circ_mv_yi": circ_yi,
                    "total_shares": (tmv / px) if px and tmv and tmv > 0 else None,
                    "free_float_shares": (cmv / px) if px and cmv and cmv > 0 else None,
                }
            return out
        except Exception as e:
            logger.warning("load_shares_from_realtime failed: %s", e)
            return {}
        finally:
            if own:
                db.close()

    def load_share_history_for_code(
        self,
        code: str,
        *,
        end_date: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """按日期升序拉取单股在 stock_realtime_quote 中的历史市值序列，用于回溯/重算消除前视偏差。"""
        db = self._session()
        own = self._db is None
        try:
            code_n = _norm_code(code)
            params: Dict[str, Any] = {"code": code_n}
            filters = [
                "code = :code",
                "(total_market_value IS NOT NULL OR circulating_market_value IS NOT NULL)",
            ]
            if end_date:
                params["d"] = str(end_date)[:10]
                filters.append("trade_date <= :d")
            where = " AND ".join(filters)
            sql = text(
                f"""
                SELECT trade_date, current_price, total_market_value, circulating_market_value
                FROM stock_realtime_quote
                WHERE {where}
                ORDER BY trade_date ASC
                """
            )
            from .size_filter import market_value_yi

            out: List[Dict[str, Any]] = []
            for r in db.execute(sql, params).fetchall():
                price = float(r[1]) if r[1] is not None else None
                tmv = float(r[2]) if r[2] is not None else None
                cmv = float(r[3]) if r[3] is not None else None
                total_yi = market_value_yi(tmv)
                circ_yi = market_value_yi(cmv)
                if total_yi is None and circ_yi is None:
                    continue
                px = price if price and price > 0 else None
                out.append(
                    {
                        "quote_date": str(r[0])[:10] if r[0] is not None else None,
                        "total_mv_yi": total_yi,
                        "circ_mv_yi": circ_yi,
                        "total_shares": (tmv / px) if px and tmv and tmv > 0 else None,
                        "free_float_shares": (cmv / px) if px and cmv and cmv > 0 else None,
                    }
                )
            return out
        except Exception as e:
            logger.warning("load_share_history_for_code %s failed: %s", code, e)
            return []
        finally:
            if own:
                db.close()

    def load_latest_closes(self, codes: List[str], trade_date: Optional[str] = None) -> Dict[str, float]:
        if not codes:
            return {}
        db = self._session()
        own = self._db is None
        try:
            codes_n = [_norm_code(c) for c in codes]
            # 批量取每只 asof 收盘：DISTINCT ON；有基准日时用 date <= asof（非精确日匹配）
            if trade_date:
                sql = text(
                    """
                    SELECT DISTINCT ON (code) code, close
                    FROM historical_quotes
                    WHERE code = ANY(:codes) AND date <= :d
                    ORDER BY code, date DESC
                    """
                )
                rows = db.execute(sql, {"codes": codes_n, "d": trade_date}).fetchall()
            else:
                sql = text(
                    """
                    SELECT DISTINCT ON (code) code, close
                    FROM historical_quotes
                    WHERE code = ANY(:codes)
                    ORDER BY code, date DESC
                    """
                )
                rows = db.execute(sql, {"codes": codes_n}).fetchall()
            return {_norm_code(r[0]): float(r[1]) for r in rows if r[1] is not None}
        except Exception as e:
            logger.warning("load_latest_closes failed: %s", e)
            return {}
        finally:
            if own:
                db.close()

    def build_size_universe(
        self,
        config: Dict[str, Any],
        trade_date: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """全市场做小粗筛：用信号日及之前的总市值（亿元），不用当前股本。"""
        from .size_filter import evaluate_size

        shares = self.load_share_map(as_of_date=trade_date)
        codes = list(shares.keys())
        closes = self.load_latest_closes(codes, trade_date=trade_date)
        out: List[Dict[str, Any]] = []
        for code, info in shares.items():
            close = closes.get(code)
            size = evaluate_size(
                total_shares=info.get("total_shares"),
                free_float_shares=info.get("free_float_shares"),
                close=close,
                config=config,
                total_mv_yi=info.get("total_mv_yi"),
                circ_mv_yi=info.get("circ_mv_yi"),
                name=info.get("name"),
            )
            if size.get("size_ok"):
                out.append({**info, **size, "close": close})
        # 按总市值升序排列（小市值优先，契合“做小”初衷；缺失市值排后）
        out.sort(key=lambda x: (x.get("total_mv") is None, float(x.get("total_mv") or 0.0)))
        if limit:
            out = out[: int(limit)]
        return out

    def load_bars(
        self,
        code: str,
        *,
        end_date: Optional[str] = None,
        limit: int = 120,
    ) -> List[Dict[str, Any]]:
        """返回时间正序 bars。"""
        db = self._session()
        own = self._db is None
        try:
            code_n = _norm_code(code)
            params: Dict[str, Any] = {"code": code_n, "lim": int(limit)}
            if end_date:
                sql = text(
                    """
                    SELECT date, open, high, low, close, volume, amount, turnover_rate
                    FROM historical_quotes
                    WHERE code = :code AND date <= :d
                    ORDER BY date DESC
                    LIMIT :lim
                    """
                )
                params["d"] = end_date
            else:
                sql = text(
                    """
                    SELECT date, open, high, low, close, volume, amount, turnover_rate
                    FROM historical_quotes
                    WHERE code = :code
                    ORDER BY date DESC
                    LIMIT :lim
                    """
                )
            rows = db.execute(sql, params).fetchall()
            return [_bar_from_quote_row(r) for r in reversed(rows)]
        except Exception as e:
            logger.warning("load_bars %s failed: %s", code, e)
            return []
        finally:
            if own:
                db.close()

    def load_bars_batch(
        self,
        codes: List[str],
        *,
        end_date: Optional[str] = None,
        limit: int = 120,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """按批取每只最近 ``limit`` 根日 K（时间正序）。

        SQL 用窗口截断，等价于逐只 ``load_bars`` 的 LIMIT，不会把更早的历史整段拉回。
        结果集过大时把本批对半拆开重试，仍失败则退回逐只查询。
        """
        uniq: List[str] = []
        seen: set[str] = set()
        for code in codes or []:
            code_n = _norm_code(code)
            if not code_n or code_n in seen:
                continue
            seen.add(code_n)
            uniq.append(code_n)
        out: Dict[str, List[Dict[str, Any]]] = {code: [] for code in uniq}
        if not uniq:
            return out

        lim = max(1, int(limit))
        db = self._session()
        own = self._db is None
        try:
            pending: List[List[str]] = [uniq]
            while pending:
                chunk = pending.pop()
                try:
                    fetched = self._query_bars_chunk(
                        db, chunk, end_date=end_date, limit=lim
                    )
                except Exception as e:
                    self._rollback_quiet(db)
                    if _is_oom_error(e) and len(chunk) > 1:
                        mid = max(1, len(chunk) // 2)
                        logger.warning(
                            "SBBR 批量拉行情内存不足，缩小分块 %s→%s",
                            len(chunk),
                            mid,
                        )
                        pending.append(chunk[mid:])
                        pending.append(chunk[:mid])
                        continue
                    logger.warning(
                        "SBBR 批量拉行情失败，改逐票 codes=%s: %s",
                        len(chunk),
                        e,
                    )
                    for code in chunk:
                        out[code] = self.load_bars(code, end_date=end_date, limit=lim)
                    continue
                for code, bars in fetched.items():
                    out[code] = bars
            return out
        finally:
            if own:
                db.close()

    def _query_bars_chunk(
        self,
        db: Any,
        codes: List[str],
        *,
        end_date: Optional[str],
        limit: int,
    ) -> Dict[str, List[Dict[str, Any]]]:
        params: Dict[str, Any] = {"codes": list(codes), "lim": int(limit)}
        date_sql = ""
        date_sql_h = ""
        if end_date:
            date_sql = "AND date <= :d"
            date_sql_h = "AND h.date <= :d"
            params["d"] = str(end_date)[:10]
        if _sbbr_lateral_sql_enabled() and _is_postgresql_session(db):
            sql = text(
                f"""
                SELECT q.code, q.date, q.open, q.high, q.low, q.close, q.volume, q.amount, q.turnover_rate
                FROM unnest(CAST(:codes AS text[])) AS u(code)
                CROSS JOIN LATERAL (
                    SELECT code, date, open, high, low, close, volume, amount, turnover_rate
                    FROM historical_quotes h
                    WHERE h.code = u.code
                      {date_sql_h}
                    ORDER BY h.date DESC
                    LIMIT :lim
                ) q
                ORDER BY q.code, q.date
                """
            )
        else:
            sql = text(
                f"""
                SELECT code, date, open, high, low, close, volume, amount, turnover_rate
                FROM (
                    SELECT code, date, open, high, low, close, volume, amount, turnover_rate,
                           ROW_NUMBER() OVER (PARTITION BY code ORDER BY date DESC) AS rn
                    FROM historical_quotes
                    WHERE code = ANY(:codes)
                      {date_sql}
                ) t
                WHERE rn <= :lim
                ORDER BY code, date
                """
            )
        grouped: Dict[str, List[Dict[str, Any]]] = {code: [] for code in codes}
        for row in db.execute(sql, params).fetchall():
            code = _norm_code(row[0])
            if code not in grouped:
                continue
            grouped[code].append(_bar_from_quote_row(row, offset=1))
        return grouped

    @staticmethod
    def _rollback_quiet(db: Any) -> None:
        try:
            db.rollback()
        except Exception:
            pass

    def load_index_bars(
        self,
        index_code: str = "000001.SH",
        *,
        end_date: Optional[str] = None,
        limit: int = 120,
    ) -> List[Dict[str, Any]]:
        """上证等指数日 K（正序），读 ``index_historical_quotes``（非个股 historical_quotes）。"""
        db = self._session()
        own = self._db is None
        try:
            ts = normalize_index_ts_code(index_code)
            params: Dict[str, Any] = {"ts": ts, "lim": int(limit)}
            if end_date:
                sql = text(
                    """
                    SELECT trade_date, open, high, low, close, vol, amount
                    FROM index_historical_quotes
                    WHERE ts_code = :ts AND trade_date <= CAST(:d AS date)
                    ORDER BY trade_date DESC
                    LIMIT :lim
                    """
                )
                params["d"] = str(end_date).strip()[:10]
            else:
                sql = text(
                    """
                    SELECT trade_date, open, high, low, close, vol, amount
                    FROM index_historical_quotes
                    WHERE ts_code = :ts
                    ORDER BY trade_date DESC
                    LIMIT :lim
                    """
                )
            rows = db.execute(sql, params).fetchall()
            bars: List[Dict[str, Any]] = []
            for r in reversed(rows):
                d = r[0]
                ds = d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else str(d)[:10]
                bars.append(
                    {
                        "date": ds,
                        "open": float(r[1] or 0),
                        "high": float(r[2] or 0),
                        "low": float(r[3] or 0),
                        "close": float(r[4] or 0),
                        "volume": float(r[5] or 0),
                        "amount": float(r[6] or 0),
                        "turnover_rate": None,
                    }
                )
            return bars
        except Exception as e:
            logger.warning("load_index_bars %s failed: %s", index_code, e)
            return []
        finally:
            if own:
                db.close()

    def load_market_returns(
        self,
        *,
        end_date: Optional[str] = None,
        lookback: int = 80,
        index_code: str = "000001.SH",
    ) -> List[float]:
        """
        大盘日收益序列（正序）。

        默认读上证指数 ``index_historical_quotes.ts_code=000001.SH``
        （勿用 historical_quotes 的 000001，那是平安银行个股）。
        无指数数据时返回空列表，入场规则侧默认不阻断。
        """
        bars = self.load_index_bars(
            index_code, end_date=end_date, limit=lookback + 1
        )
        if len(bars) < 2:
            return []
        rets: List[float] = []
        for i in range(1, len(bars)):
            p0 = bars[i - 1]["close"]
            p1 = bars[i]["close"]
            if p0 > 0:
                rets.append((p1 - p0) / p0)
            else:
                rets.append(0.0)
        return rets

    def load_market_returns_map(
        self,
        *,
        end_date: Optional[str] = None,
        lookback: int = 80,
        index_code: str = "000001.SH",
    ) -> Dict[str, float]:
        """大盘日收益按日期映射 {YYYY-MM-DD: ret}，用于按交易日精确对齐（防停牌错位）。"""
        bars = self.load_index_bars(
            index_code, end_date=end_date, limit=lookback + 1
        )
        if len(bars) < 2:
            return {}
        out: Dict[str, float] = {}
        for i in range(1, len(bars)):
            p0 = bars[i - 1]["close"]
            p1 = bars[i]["close"]
            d = str(bars[i].get("date") or "")[:10]
            if not d:
                continue
            out[d] = ((p1 - p0) / p0) if p0 > 0 else 0.0
        return out

    def resolve_trade_date(self) -> str:
        """表内全局最新交易日（无数据时退回今天）。"""
        return self.resolve_effective_trade_date(None)

    def resolve_effective_trade_date(self, requested: Optional[str] = None) -> str:
        """将用户基准日对齐为可用交易日（asof）。

        - 未指定：historical_quotes 全局 MAX(date)
        - 指定日：MAX(date) WHERE date <= requested；若该日前无任何行情，回退全局最新日
        - 晚于表内最新日：回退全局最新日
        """
        db = self._session()
        own = self._db is None
        today_s = datetime.now().strftime("%Y-%m-%d")
        try:
            from backend_api.models import HistoricalQuotes
            from sqlalchemy import func

            raw = (requested or "").strip()[:10]
            target_s: Optional[str] = None
            if raw:
                try:
                    datetime.strptime(raw, "%Y-%m-%d")
                    target_s = raw
                except ValueError:
                    target_s = None

            latest = db.query(func.max(HistoricalQuotes.date)).scalar()
            if latest is None:
                return target_s or today_s
            max_s = latest.strftime("%Y-%m-%d") if hasattr(latest, "strftime") else str(latest)[:10]

            if not target_s:
                return max_s

            asof = (
                db.query(func.max(HistoricalQuotes.date))
                .filter(HistoricalQuotes.date <= target_s)
                .scalar()
            )
            if asof is None:
                return max_s
            return asof.strftime("%Y-%m-%d") if hasattr(asof, "strftime") else str(asof)[:10]
        except Exception as e:
            logger.warning("resolve_effective_trade_date failed: %s", e)
            return (requested or "").strip()[:10] or today_s
        finally:
            if own:
                db.close()

    @staticmethod
    def truncate_bars_asof(bars: List[Dict[str, Any]], asof: Optional[str]) -> List[Dict[str, Any]]:
        """纯函数：截断到 asof（含当日），供单测与引擎兜底。"""
        if not bars or not asof:
            return list(bars or [])
        d = str(asof)[:10]
        return [b for b in bars if str(b.get("date") or "")[:10] <= d]
