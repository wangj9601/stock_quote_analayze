"""RPE 数据加载：行业成分股 + 日线。"""

from __future__ import annotations

import logging
import math
import os
import sys
from collections import OrderedDict
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from sqlalchemy import bindparam, text

logger = logging.getLogger(__name__)

# 与全站约定一致：空 board_code_source 视为历史东财
_LEGACY_BOARD_CODE_SOURCE = "eastmoney"
_DEFAULT_BOARD_CODE_SOURCE = "tonghuashun"
# 批量拉日线默认分块。LATERAL 每只只回 limit 根，200 只约 5 万行。
_RPE_BARS_BATCH_SIZE = 200
# 紧凑 NumPy 缓存（float64 无损）：4800 股 × 250 根仅占 ~67 MB，可覆盖全市场消除 160 概念板重复读盘
_RPE_COMPACT_CACHE_MAX = 5500
_RPE_BARS_CACHE_MAX = 480


def _rpe_compact_cache_enabled() -> bool:
    return (os.getenv("RPE_COMPACT_BARS_CACHE") or "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )


def _pack_bars_compact(bars: List[Dict[str, Any]]) -> Tuple[Tuple[str, ...], np.ndarray]:
    """将 List[Dict] 无损压缩为 (interned dates tuple, float64[N, 7])，省 15x 内存。"""
    n = len(bars)
    if n == 0:
        return (), np.empty((0, 7), dtype=np.float64)
    dates = tuple(sys.intern(str(b["date"])) for b in bars)
    arr = np.empty((n, 7), dtype=np.float64)
    for i, b in enumerate(bars):
        arr[i, 0] = b["open"]
        arr[i, 1] = b["high"]
        arr[i, 2] = b["low"]
        arr[i, 3] = b["close"]
        arr[i, 4] = b["volume"]
        amt = b.get("amount")
        arr[i, 5] = float("nan") if amt is None else amt
        trn = b.get("turnover_rate")
        arr[i, 6] = float("nan") if trn is None else trn
    return dates, arr


def _unpack_bars_compact(packed: Tuple[Tuple[str, ...], np.ndarray]) -> List[Dict[str, Any]]:
    """无损还原为 List[Dict]（精度与 None 语义与原 dict 100% 一致）。"""
    dates, arr = packed
    n = len(dates)
    if n == 0:
        return []
    rows = arr.tolist()
    out: List[Dict[str, Any]] = []
    _isnan = math.isnan
    for i in range(n):
        r = rows[i]
        a5 = r[5]
        a6 = r[6]
        out.append(
            {
                "date": dates[i],
                "open": r[0],
                "high": r[1],
                "low": r[2],
                "close": r[3],
                "volume": r[4],
                "amount": None if _isnan(a5) else a5,
                "turnover_rate": None if _isnan(a6) else a6,
            }
        )
    return out


def _norm_code(code: str) -> str:
    s = str(code or "").strip()
    if s.isdigit() and len(s) <= 6:
        return s.zfill(6)
    return s


def _bar_from_quote_row(row: Any, offset: int = 0) -> Dict[str, Any]:
    """historical_quotes 一行 → 正序 bar。offset=0 列从 date 起；批量查询 code 在前用 offset=1。"""
    d = row[offset]
    ds = d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else str(d)[:10]
    amount = row[offset + 6]
    turn = row[offset + 7]
    return {
        "date": ds,
        "open": float(row[offset + 1] or 0),
        "high": float(row[offset + 2] or 0),
        "low": float(row[offset + 3] or 0),
        "close": float(row[offset + 4] or 0),
        "volume": float(row[offset + 5] or 0),
        "amount": float(amount or 0) if amount is not None else None,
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


def _resolve_source(raw: Optional[str]) -> str:
    try:
        from backend_api.utils.board_code_source import (
            DEFAULT_BOARD_CODE_SOURCE,
            resolve_board_code_source,
        )

        return resolve_board_code_source(
            raw, fallback=DEFAULT_BOARD_CODE_SOURCE or _DEFAULT_BOARD_CODE_SOURCE
        )
    except Exception:
        s = str(raw or "").strip().lower()
        return s or _DEFAULT_BOARD_CODE_SOURCE


class RPEDataLoader:
    def __init__(self, db_session=None, board_code_source: Optional[str] = None):
        self._db = db_session
        # 行业/概念列表与主板块解析默认仅同花顺，与 GMS「所属行业」一致
        self.board_code_source = _resolve_source(board_code_source)
        # 同一次选股/重算内缓存 ensure_adj_factors 结果，避免成分股重复读库/拉因子
        self._qfq_factor_cache: Dict[str, Dict[str, Any]] = {}
        # 因缺因子被 _apply_qfq_bars 剔除的代码（不得混入不复权价）
        self._qfq_dropped_codes: set[str] = set()
        # 同一次预计算/选股内跨概念板复用日线。紧凑 NumPy 模式下全市场 5500 只仅占 ~67MB。
        self._compact_cache = _rpe_compact_cache_enabled()
        self._bars_cache: "OrderedDict[str, Any]" = OrderedDict()
        self._bars_cache_max = _RPE_COMPACT_CACHE_MAX if self._compact_cache else _RPE_BARS_CACHE_MAX

    def qfq_dropped_codes(self) -> set[str]:
        return set(self._qfq_dropped_codes)

    def _source_params(self) -> Dict[str, str]:
        return {
            "source": self.board_code_source,
            "legacy": _LEGACY_BOARD_CODE_SOURCE,
        }

    @staticmethod
    def _source_sql(alias: str = "b") -> str:
        """COALESCE 空来源为东财后，与目标来源精确匹配。"""
        return (
            f"COALESCE(NULLIF(TRIM({alias}.board_code_source), ''), :legacy) = :source"
        )

    def _session(self):
        if self._db is not None:
            return self._db
        from backend_api.database import SessionLocal

        return SessionLocal()

    def resolve_trade_date(self) -> str:
        db = self._session()
        own = self._db is None
        try:
            from backend_api.models import HistoricalQuotes
            from sqlalchemy import func

            latest = db.query(func.max(HistoricalQuotes.date)).scalar()
            if latest:
                return latest.strftime("%Y-%m-%d") if hasattr(latest, "strftime") else str(latest)[:10]
        except Exception as e:
            logger.warning("resolve_trade_date failed: %s", e)
        finally:
            if own:
                db.close()
        return datetime.now().strftime("%Y-%m-%d")

    def list_industry_boards(self, limit: Optional[int] = None) -> List[Dict[str, str]]:
        db = self._session()
        own = self._db is None
        try:
            sql = text(
                f"""
                SELECT board_code, board_name
                FROM industry_board_basic_info b
                WHERE {self._source_sql("b")}
                ORDER BY board_code
                """
            )
            rows = db.execute(sql, self._source_params()).fetchall()
            out = [{"board_code": str(r[0]), "board_name": str(r[1] or r[0])} for r in rows]
            if limit:
                out = out[: int(limit)]
            return out
        except Exception as e:
            logger.warning("list_industry_boards failed: %s", e)
            return []
        finally:
            if own:
                db.close()

    def list_concept_boards(self, limit: Optional[int] = None) -> List[Dict[str, str]]:
        db = self._session()
        own = self._db is None
        try:
            sql = text(
                f"""
                SELECT board_code, board_name
                FROM concept_board_basic_info b
                WHERE board_code IS NOT NULL AND TRIM(board_code) <> ''
                  AND {self._source_sql("b")}
                ORDER BY board_code
                """
            )
            rows = db.execute(sql, self._source_params()).fetchall()
            out = [{"board_code": str(r[0]), "board_name": str(r[1] or r[0])} for r in rows]
            if limit:
                out = out[: int(limit)]
            return out
        except Exception as e:
            logger.warning("list_concept_boards failed: %s", e)
            return []
        finally:
            if own:
                db.close()

    def list_index_boards(self, limit: Optional[int] = None) -> List[Dict[str, str]]:
        db = self._session()
        own = self._db is None
        try:
            sql = text(
                f"""
                SELECT board_code, board_name
                FROM index_board_basic_info b
                WHERE board_code IS NOT NULL AND TRIM(board_code) <> ''
                  AND {self._source_sql("b")}
                ORDER BY board_code
                """
            )
            rows = db.execute(sql, self._source_params()).fetchall()
            out = [{"board_code": str(r[0]), "board_name": str(r[1] or r[0])} for r in rows]
            if limit:
                out = out[: int(limit)]
            return out
        except Exception as e:
            logger.warning("list_index_boards failed: %s", e)
            return []
        finally:
            if own:
                db.close()

    def lookup_board_name(self, board_code: str, board_kind: str = "industry") -> Optional[str]:
        """按 board_code 取板块名：优先当前 board_code_source，否则任意来源。"""
        bc = str(board_code or "").strip()
        if not bc:
            return None
        kind = str(board_kind or "industry").strip().lower()
        table = {
            "concept": "concept_board_basic_info",
            "index": "index_board_basic_info",
            "industry": "industry_board_basic_info",
        }.get(kind, "industry_board_basic_info")
        db = self._session()
        own = self._db is None
        try:
            params = {"bc": bc, **self._source_params()}
            row = db.execute(
                text(
                    f"""
                    SELECT board_name FROM {table} b
                    WHERE b.board_code = :bc AND {self._source_sql("b")}
                    LIMIT 1
                    """
                ),
                params,
            ).fetchone()
            if row and str(row[0] or "").strip():
                return str(row[0]).strip()
            row2 = db.execute(
                text(
                    f"""
                    SELECT board_name FROM {table}
                    WHERE board_code = :bc
                    LIMIT 1
                    """
                ),
                {"bc": bc},
            ).fetchone()
            if row2 and str(row2[0] or "").strip():
                return str(row2[0]).strip()
            return None
        except Exception as e:
            logger.warning("lookup_board_name %s failed: %s", bc, e)
            return None
        finally:
            if own:
                db.close()

    def load_basic_industry_names(self, codes: List[str]) -> Dict[str, str]:
        """回退：stock_basic_info.industry（展示用，非同花顺成分映射）。"""
        codes_n = list(dict.fromkeys(_norm_code(c) for c in (codes or []) if c))
        if not codes_n:
            return {}
        db = self._session()
        own = self._db is None
        try:
            sql = text(
                """
                SELECT code, industry
                FROM stock_basic_info
                WHERE code IN :codes
                """
            ).bindparams(bindparam("codes", expanding=True))
            rows = db.execute(sql, {"codes": codes_n}).fetchall()
            out: Dict[str, str] = {}
            for r in rows:
                code = _norm_code(r[0])
                ind = str(r[1] or "").strip()
                if code and ind and ind not in ("-", "--", "None", "null"):
                    out[code] = ind
            return out
        except Exception as e:
            logger.warning("load_basic_industry_names failed: %s", e)
            return {}
        finally:
            if own:
                db.close()

    def list_boards(self, board_kind: str = "industry", limit: Optional[int] = None) -> List[Dict[str, str]]:
        kind = str(board_kind or "industry").strip().lower()
        if kind == "concept":
            return self.list_concept_boards(limit=limit)
        if kind == "index":
            return self.list_index_boards(limit=limit)
        return self.list_industry_boards(limit=limit)

    def load_stock_names(self, codes: List[str]) -> Dict[str, str]:
        """从 stock_basic_info 批量取证券简称（成分表 stock_name 常为空）。"""
        codes_n = list(dict.fromkeys(_norm_code(c) for c in (codes or []) if c))
        if not codes_n:
            return {}
        db = self._session()
        own = self._db is None
        try:
            sql = text(
                """
                SELECT code, name
                FROM stock_basic_info
                WHERE code IN :codes
                """
            ).bindparams(bindparam("codes", expanding=True))
            rows = db.execute(sql, {"codes": codes_n}).fetchall()
            out: Dict[str, str] = {}
            for r in rows:
                code = _norm_code(r[0])
                name = str(r[1] or "").strip()
                if code and name:
                    out[code] = name
            return out
        except Exception as e:
            logger.warning("load_stock_names failed: %s", e)
            return {}
        finally:
            if own:
                db.close()

    def load_board_members(self, board_code: str, board_kind: str = "industry") -> List[Dict[str, str]]:
        db = self._session()
        own = self._db is None
        kind = str(board_kind or "industry").strip().lower()
        table = {
            "concept": "concept_board_constituents",
            "index": "index_board_constituents",
            "industry": "industry_board_constituents",
        }.get(kind, "industry_board_constituents")
        members: List[Dict[str, str]] = []
        try:
            sql = text(
                f"""
                SELECT stock_code, stock_name
                FROM {table}
                WHERE board_code = :bc
                """
            )
            rows = db.execute(sql, {"bc": board_code}).fetchall()
            members = [
                {"code": _norm_code(r[0]), "name": str(r[1] or "").strip()}
                for r in rows
                if r[0]
            ]
        except Exception as e:
            logger.warning("load_board_members %s (%s) failed: %s", board_code, board_kind, e)
            return []
        finally:
            if own:
                db.close()

        missing = [m["code"] for m in members if not m.get("name")]
        if missing:
            filled = self.load_stock_names(missing)
            for m in members:
                if not m.get("name") and filled.get(m["code"]):
                    m["name"] = filled[m["code"]]
        return members

    def load_board_members_grouped(
        self, board_kind: str = "concept"
    ) -> Dict[str, List[Dict[str, str]]]:
        """一次取出指定口径成分，按 board_code 分组。失败返回空字典。"""
        kind = str(board_kind or "concept").strip().lower()
        tables = {
            "concept": ("concept_board_constituents", "concept_board_basic_info"),
            "industry": ("industry_board_constituents", "industry_board_basic_info"),
            "index": ("index_board_constituents", "index_board_basic_info"),
        }
        cons, basic = tables.get(kind, tables["concept"])
        db = self._session()
        own = self._db is None
        grouped: Dict[str, List[Dict[str, str]]] = {}
        try:
            sql = text(
                f"""
                SELECT c.board_code, c.stock_code, c.stock_name
                FROM {cons} c
                INNER JOIN {basic} b ON b.board_code = c.board_code
                WHERE b.board_code IS NOT NULL AND TRIM(b.board_code) <> ''
                  AND {self._source_sql("b")}
                """
            )
            missing: List[str] = []
            for r in db.execute(sql, self._source_params()).fetchall():
                board_code = str(r[0] or "").strip()
                code = _norm_code(r[1])
                if not board_code or not code:
                    continue
                name = str(r[2] or "").strip()
                grouped.setdefault(board_code, []).append({"code": code, "name": name})
                if not name:
                    missing.append(code)
            if missing:
                filled = self.load_stock_names(list(dict.fromkeys(missing)))
                for members in grouped.values():
                    for m in members:
                        if not m.get("name") and filled.get(m["code"]):
                            m["name"] = filled[m["code"]]
            return grouped
        except Exception as e:
            logger.warning("load_board_members_grouped %s failed: %s", kind, e)
            return {}
        finally:
            if own:
                db.close()

    def load_concept_members_grouped(self) -> Dict[str, List[Dict[str, str]]]:
        """一次取出同花顺概念成分，按 board_code 分组。失败返回空字典。"""
        return self.load_board_members_grouped("concept")

    def _code_variants(self, code: str) -> List[str]:
        code_n = _norm_code(code)
        raw = str(code or "").strip()
        stripped = code_n.lstrip("0") or code_n
        return list(dict.fromkeys([v for v in (code_n, raw, stripped) if v]))

    def find_boards_for_code(self, code: str, board_kind: str = "industry") -> List[Dict[str, str]]:
        db = self._session()
        own = self._db is None
        try:
            variants = self._code_variants(code)
            params = {"codes": variants, **self._source_params()}
            kind = str(board_kind or "industry").strip().lower()
            if kind == "concept":
                cons, basic = "concept_board_constituents", "concept_board_basic_info"
            elif kind == "index":
                cons, basic = "index_board_constituents", "index_board_basic_info"
            else:
                cons, basic = "industry_board_constituents", "industry_board_basic_info"
            sql = text(
                f"""
                SELECT c.board_code, COALESCE(b.board_name, c.board_code)
                FROM {cons} c
                INNER JOIN {basic} b ON b.board_code = c.board_code
                WHERE c.stock_code IN :codes
                  AND {self._source_sql("b")}
                ORDER BY c.board_code
                """
            ).bindparams(bindparam("codes", expanding=True))
            rows = db.execute(sql, params).fetchall()
            return [{"board_code": str(r[0]), "board_name": str(r[1] or r[0])} for r in rows]
        except Exception as e:
            logger.warning("find_boards_for_code failed: %s", e)
            return []
        finally:
            if own:
                db.close()

    def resolve_primary_board(
        self,
        code: str,
        board_kind: str = "industry",
        *,
        allow_fallback: bool = True,
        pick: str = "most",
        min_members: int = 5,
        max_members_by_kind: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, str]]:
        """
        固定个股主板块（用于选股/追溯，避免同股多板块按日跳变）。

        规则：
        1. 优先指定 kind（默认 industry）；行业/概念/指数均仅取 ``board_code_source``（默认同花顺）
        2. 无同花顺行业归属且 allow_fallback 时回退同花顺概念（指数不回退）
        3. pick=most：同 kind 取成分最多；pick=fewest：取成分最少（更细分）
        4. 成分数并列时按 board_code 升序，保证稳定可复现
        """
        kind = str(board_kind or "industry").strip().lower()
        if kind not in ("industry", "concept", "index"):
            kind = "industry"
        caps = max_members_by_kind or {}
        picked = self._pick_primary_board_among(
            code,
            kind,
            pick=pick,
            min_members=min_members,
            max_members=caps.get(kind),
        )
        if picked is None and allow_fallback and kind == "industry":
            picked = self._pick_primary_board_among(
                code,
                "concept",
                pick=pick,
                min_members=min_members,
                max_members=caps.get("concept"),
            )
        return picked

    def _pick_primary_board_among(
        self,
        code: str,
        board_kind: str,
        *,
        pick: str = "most",
        min_members: int = 5,
        max_members: Optional[Any] = None,
    ) -> Optional[Dict[str, str]]:
        db = self._session()
        own = self._db is None
        try:
            variants = self._code_variants(code)
            params = {"codes": variants, **self._source_params()}
            src_filter = self._source_sql("b")
            src_filter2 = self._source_sql("b2")
            kind = str(board_kind or "industry").strip().lower()
            if kind == "concept":
                cons, basic = "concept_board_constituents", "concept_board_basic_info"
            elif kind == "index":
                cons, basic = "index_board_constituents", "index_board_basic_info"
            else:
                cons, basic = "industry_board_constituents", "industry_board_basic_info"
                kind = "industry"
            order_sql = "cnt.n ASC, c.board_code ASC" if str(pick).lower() == "fewest" else "cnt.n DESC, c.board_code ASC"
            cap_sql = ""
            qparams = dict(params)
            qparams["min_n"] = int(min_members or 1)
            if max_members is not None:
                try:
                    qparams["max_n"] = int(max_members)
                    cap_sql = "AND cnt.n <= :max_n"
                except (TypeError, ValueError):
                    cap_sql = ""
            sql = text(
                f"""
                SELECT c.board_code,
                       COALESCE(b.board_name, c.board_code) AS board_name,
                       cnt.n AS member_count
                FROM {cons} c
                JOIN (
                    SELECT c2.board_code, COUNT(*) AS n
                    FROM {cons} c2
                    INNER JOIN {basic} b2 ON b2.board_code = c2.board_code
                    WHERE {src_filter2}
                    GROUP BY c2.board_code
                ) cnt ON cnt.board_code = c.board_code
                INNER JOIN {basic} b ON b.board_code = c.board_code
                WHERE c.stock_code IN :codes
                  AND {src_filter}
                  AND cnt.n >= :min_n
                  {cap_sql}
                ORDER BY {order_sql}
                LIMIT 1
                """
            ).bindparams(bindparam("codes", expanding=True))
            row = db.execute(sql, qparams).fetchone()
            if not row:
                return None
            return {
                "board_code": str(row[0]),
                "board_name": str(row[1] or row[0]),
                "board_kind": kind,
                "member_count": int(row[2] or 0),
                "board_code_source": self.board_code_source,
            }
        except Exception as e:
            logger.warning("resolve_primary_board failed: %s", e)
            return None
        finally:
            if own:
                db.close()

    @staticmethod
    def _bars_cache_key(
        code: str,
        *,
        end_date: Optional[str],
        limit: Optional[int],
        adjust: str,
        factor_source: str,
        refresh_factor: bool,
    ) -> str:
        lim = "all" if limit is None else str(int(limit))
        return (
            f"{_norm_code(code)}|{str(end_date or '')[:10]}|{lim}|"
            f"{adjust}|{factor_source}|{int(bool(refresh_factor))}"
        )

    def clear_bars_cache(self) -> None:
        self._bars_cache.clear()

    def _recall_bars(self, cache_key: str) -> Optional[List[Dict[str, Any]]]:
        cached = self._bars_cache.get(cache_key)
        if cached is not None:
            self._bars_cache.move_to_end(cache_key)
            if self._compact_cache and isinstance(cached, tuple):
                return _unpack_bars_compact(cached)
        return cached

    def _remember_bars(self, cache_key: str, bars: List[Dict[str, Any]]) -> None:
        can_pack = (
            self._compact_cache
            and (
                not bars
                or (
                    "open" in bars[0]
                    and "high" in bars[0]
                    and "low" in bars[0]
                    and "close" in bars[0]
                    and "volume" in bars[0]
                )
            )
        )
        self._bars_cache[cache_key] = _pack_bars_compact(bars) if can_pack else bars
        self._bars_cache.move_to_end(cache_key)
        max_n = int(self._bars_cache_max or 0)
        if max_n <= 0:
            return
        while len(self._bars_cache) > max_n:
            self._bars_cache.popitem(last=False)

    def load_bars(
        self,
        code: str,
        *,
        end_date: Optional[str] = None,
        limit: Optional[int] = 250,
        adjust: str = "none",
        factor_source: str = "auto",
        refresh_factor: bool = False,
        store_cache: bool = True,
    ) -> List[Dict[str, Any]]:
        adjust_n = str(adjust or "none").strip().lower() or "none"
        cache_key = self._bars_cache_key(
            code,
            end_date=end_date,
            limit=limit,
            adjust=adjust_n,
            factor_source=factor_source or "auto",
            refresh_factor=refresh_factor,
        )
        cached = self._recall_bars(cache_key)
        if cached is not None:
            return cached

        db = self._session()
        own = self._db is None
        try:
            code_n = _norm_code(code)
            params: Dict[str, Any] = {"code": code_n}
            lim_sql = ""
            if limit is not None and int(limit) > 0:
                params["lim"] = int(limit)
                lim_sql = " LIMIT :lim"
            if end_date:
                params["d"] = end_date
                sql = text(
                    f"""
                    SELECT date, open, high, low, close, volume, amount, turnover_rate
                    FROM historical_quotes
                    WHERE code = :code AND date <= :d
                    ORDER BY date DESC
                    {lim_sql}
                    """
                )
            else:
                sql = text(
                    f"""
                    SELECT date, open, high, low, close, volume, amount, turnover_rate
                    FROM historical_quotes
                    WHERE code = :code
                    ORDER BY date DESC
                    {lim_sql}
                    """
                )
            rows = db.execute(sql, params).fetchall()
            bars = [_bar_from_quote_row(r) for r in reversed(rows)]
            if adjust_n == "qfq" and bars:
                bars = self._apply_qfq_bars(
                    db,
                    code_n,
                    bars,
                    factor_source=factor_source,
                    refresh_factor=refresh_factor,
                )
            if store_cache:
                self._remember_bars(cache_key, bars)
            return bars
        except Exception as e:
            logger.warning("load_bars %s failed: %s", code, e)
            return []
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
        if end_date:
            date_sql = "AND date <= :d"
            params["d"] = str(end_date)[:10]
        sql = text(
            f"""
            SELECT u.code, q.date, q.open, q.high, q.low, q.close,
                   q.volume, q.amount, q.turnover_rate
            FROM unnest(CAST(:codes AS text[])) AS u(code)
            JOIN LATERAL (
                SELECT date, open, high, low, close, volume, amount, turnover_rate
                FROM historical_quotes h
                WHERE h.code = u.code
                  {date_sql}
                ORDER BY h.date DESC
                LIMIT :lim
            ) q ON TRUE
            ORDER BY u.code, q.date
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

    def load_bars_batch(
        self,
        codes: List[str],
        *,
        end_date: Optional[str] = None,
        limit: Optional[int] = 250,
        adjust: str = "none",
        factor_source: str = "auto",
        refresh_factor: bool = False,
        batch_size: int = _RPE_BARS_BATCH_SIZE,
        store_cache: bool = True,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """按批取每只最近 ``limit`` 根日 K（时间正序），并写入有上限的跨板缓存。

        ``limit is None`` 时退回逐只 ``load_bars``（全历史，避免一次拉爆内存）。
        ``store_cache=False`` 时只读缓存、不把本批结果留在进程里（KDE 长窗用）。
        """
        adjust_n = str(adjust or "none").strip().lower() or "none"
        uniq: List[str] = []
        seen: set[str] = set()
        for code in codes or []:
            code_n = _norm_code(code)
            if not code_n or code_n in seen:
                continue
            seen.add(code_n)
            uniq.append(code_n)
        out: Dict[str, List[Dict[str, Any]]] = {}
        if not uniq:
            return out

        if limit is None or int(limit) <= 0:
            for code in uniq:
                bars = self.load_bars(
                    code,
                    end_date=end_date,
                    limit=None,
                    adjust=adjust_n,
                    factor_source=factor_source,
                    refresh_factor=refresh_factor,
                    store_cache=store_cache,
                )
                if bars:
                    out[code] = bars
            return out

        lim = int(limit)
        missing: List[str] = []
        for code in uniq:
            cache_key = self._bars_cache_key(
                code,
                end_date=end_date,
                limit=lim,
                adjust=adjust_n,
                factor_source=factor_source or "auto",
                refresh_factor=refresh_factor,
            )
            cached = self._recall_bars(cache_key)
            if cached is not None:
                if cached:
                    out[code] = cached
            else:
                missing.append(code)

        if not missing:
            return out

        db = self._session()
        own = self._db is None
        try:
            bs = max(1, int(batch_size or _RPE_BARS_BATCH_SIZE))
            pending: List[List[str]] = [
                missing[i : i + bs] for i in range(0, len(missing), bs)
            ]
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
                            "RPE 批量拉行情内存不足，缩小分块 %s→%s",
                            len(chunk),
                            mid,
                        )
                        pending.append(chunk[mid:])
                        pending.append(chunk[:mid])
                        continue
                    logger.warning(
                        "RPE 批量拉行情失败，改逐票 codes=%s: %s",
                        len(chunk),
                        e,
                    )
                    for code in chunk:
                        bars = self.load_bars(
                            code,
                            end_date=end_date,
                            limit=lim,
                            adjust=adjust_n,
                            factor_source=factor_source,
                            refresh_factor=refresh_factor,
                            store_cache=store_cache,
                        )
                        if bars:
                            out[code] = bars
                    continue

                for code in chunk:
                    bars = fetched.get(code) or []
                    if adjust_n == "qfq" and bars:
                        bars = self._apply_qfq_bars(
                            db,
                            code,
                            bars,
                            factor_source=factor_source,
                            refresh_factor=refresh_factor,
                        )
                    if store_cache:
                        cache_key = self._bars_cache_key(
                            code,
                            end_date=end_date,
                            limit=lim,
                            adjust=adjust_n,
                            factor_source=factor_source or "auto",
                            refresh_factor=refresh_factor,
                        )
                        self._remember_bars(cache_key, bars)
                    if bars:
                        out[code] = bars
            return out
        finally:
            if own:
                db.close()

    def _apply_qfq_bars(
        self,
        db,
        code: str,
        bars: List[Dict[str, Any]],
        *,
        factor_source: str = "auto",
        refresh_factor: bool = False,
    ) -> List[Dict[str, Any]]:
        """对已加载的不复权 bars 现算前复权；失败返回空列表（从 panel 中剔除，避免混口径）。

        因子：prefer_db=True → 优先 stock_adj_factor；库中没有才调第三方并 UPSERT。
        """
        try:
            from backend_api.utils.adj_quotes import (
                AdjQuotesError,
                apply_qfq_to_bars,
                ensure_adj_factors,
            )
        except ImportError:
            from utils.adj_quotes import (  # type: ignore
                AdjQuotesError,
                apply_qfq_to_bars,
                ensure_adj_factors,
            )
        try:
            cache_key = f"{code}|{factor_source or 'auto'}|{int(bool(refresh_factor))}"
            ensured = self._qfq_factor_cache.get(cache_key)
            if ensured is None:
                # 整策略前复权：强制优先读库，禁止因“过期”批量打外网
                ensured = ensure_adj_factors(
                    db,
                    code,
                    force_refresh=bool(refresh_factor),
                    factor_source=factor_source or "auto",
                    prefer_db=True,
                )
                self._qfq_factor_cache[cache_key] = ensured
                if ensured.get("factor_fetched"):
                    logger.info(
                        "RPE 复权因子外网补齐并入库 code=%s source=%s asof=%s",
                        code,
                        ensured.get("source"),
                        ensured.get("adj_factor_asof"),
                    )
                else:
                    logger.debug(
                        "RPE 复权因子读库 code=%s source=%s asof=%s",
                        code,
                        ensured.get("source"),
                        ensured.get("adj_factor_asof"),
                    )
            qfq_bars = apply_qfq_to_bars(bars, ensured["factors"])
            if qfq_bars:
                self._qfq_dropped_codes.discard(_norm_code(code))
                return qfq_bars
            self._qfq_dropped_codes.add(_norm_code(code))
            logger.warning("RPE qfq bars skip %s: 前复权结果为空", code)
            return []
        except AdjQuotesError as e:
            logger.warning("RPE qfq bars skip %s: %s", code, e)
            self._qfq_dropped_codes.add(_norm_code(code))
            return []
        except Exception as e:
            logger.warning("RPE qfq bars failed %s: %s", code, e)
            self._qfq_dropped_codes.add(_norm_code(code))
            return []

    def load_sector_panel(
        self,
        member_codes: List[str],
        *,
        end_date: Optional[str] = None,
        lookback: Optional[int] = 250,
        adjust: str = "none",
        factor_source: str = "auto",
        refresh_factor: bool = False,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """批量加载成分股 bars（``load_bars_batch`` + 跨板缓存；lookback=None 表示拉全历史）。

        adjust=qfq 时对 OHLC 现算前复权（成交额/换手不变），保证板块基准与个股同口径。
        """
        return self.load_bars_batch(
            member_codes,
            end_date=end_date,
            limit=lookback,
            adjust=adjust,
            factor_source=factor_source,
            refresh_factor=refresh_factor,
        )

    def filter_boards_by_member_cap(
        self,
        boards: List[Dict[str, str]],
        board_kind: str,
        scan: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, str]]:
        """按 scan.max_members_by_kind 剔除超大板块；上限为空则不过滤。"""
        scan = scan or {}
        caps = scan.get("max_members_by_kind") or {}
        kind = str(board_kind or "industry").strip().lower()
        cap = caps.get(kind) if isinstance(caps, dict) else None
        if cap is None:
            return list(boards or [])
        try:
            cap_n = int(cap)
        except (TypeError, ValueError):
            return list(boards or [])
        if cap_n <= 0:
            return list(boards or [])
        out = []
        for b in boards or []:
            bc = str(b.get("board_code") or "").strip()
            if not bc:
                continue
            members = self.load_board_members(bc, board_kind=kind)
            if len(members) <= cap_n:
                out.append(b)
        return out

    def build_date_members(
        self, panel: Dict[str, List[Dict[str, Any]]]
    ) -> Dict[str, List[Tuple[float, float]]]:
        """{date: [(close, volume), ...]}"""
        date_map: Dict[str, List[Tuple[float, float]]] = {}
        for bars in panel.values():
            for b in bars:
                d = b["date"]
                date_map.setdefault(d, []).append((b["close"], b["volume"]))
        return date_map
