# -*- coding: utf-8 -*-
"""扫荡池日快照：写入与读库查询。"""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from backend_core.analysis.smc_events.storage import (
    _WATCHLIST_BASE_MARKETS,
    _is_watchlist_market,
    _load_system_watchlist_codes,
    _normalize_watchlist_code,
)


def _is_postgres(db: Session) -> bool:
    try:
        bind = db.get_bind()
        return bind is not None and bind.dialect.name == "postgresql"
    except Exception:
        return True


def _as_iso_date(v: Any) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    s = str(v).strip()[:10]
    return s or None


def _as_date_obj(v: Any) -> Optional[date]:
    s = _as_iso_date(v)
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _serialize_json(val: Any, *, default: str) -> str:
    if val is None:
        return default
    if isinstance(val, str):
        return val
    return json.dumps(val, ensure_ascii=False, default=str)


def _deserialize_json(raw: Any, *, expect: str) -> Any:
    if raw is None:
        return [] if expect == "list" else {}
    if expect == "list" and isinstance(raw, list):
        return raw
    if expect == "dict" and isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except Exception:
            return [] if expect == "list" else {}
        if expect == "list":
            return parsed if isinstance(parsed, list) else []
        return parsed if isinstance(parsed, dict) else {}
    return [] if expect == "list" else {}


def upsert_liquidity_pool_snapshots(
    db: Session,
    rows: Sequence[Dict[str, Any]],
    *,
    batch_size: int = 200,
) -> int:
    """批量 upsert 扫荡池快照到 smc_liquidity_pool_snapshots。"""
    if not rows:
        return 0
    is_pg = _is_postgres(db)
    pools_expr = "CAST(:pools AS jsonb)" if is_pg else ":pools"
    answers_expr = "CAST(:answers AS jsonb)" if is_pg else ":answers"
    now = datetime.now()
    sql = text(
        f"""
        INSERT INTO smc_liquidity_pool_snapshots (
            code, name, market_type, period, trade_date,
            price_adjust, last_close, open_count, swept_count, broken_count,
            pools, answers, created_at, updated_at
        ) VALUES (
            :code, :name, :market_type, :period, :trade_date,
            :price_adjust, :last_close, :open_count, :swept_count, :broken_count,
            {pools_expr}, {answers_expr}, :created_at, :updated_at
        )
        ON CONFLICT (code, trade_date, market_type, period) DO UPDATE SET
            name = EXCLUDED.name,
            price_adjust = EXCLUDED.price_adjust,
            last_close = EXCLUDED.last_close,
            open_count = EXCLUDED.open_count,
            swept_count = EXCLUDED.swept_count,
            broken_count = EXCLUDED.broken_count,
            pools = EXCLUDED.pools,
            answers = EXCLUDED.answers,
            updated_at = EXCLUDED.updated_at
        """
    )
    payloads: List[Dict[str, Any]] = []
    for row in rows:
        td = _as_date_obj(row.get("trade_date")) if is_pg else _as_iso_date(row.get("trade_date"))
        payloads.append(
            {
                "code": row.get("code"),
                "name": row.get("name") or "",
                "market_type": row.get("market_type") or "CN",
                "period": row.get("period") or "daily",
                "trade_date": td,
                "price_adjust": row.get("price_adjust") or "none",
                "last_close": row.get("last_close"),
                "open_count": int(row.get("open_count") or 0),
                "swept_count": int(row.get("swept_count") or 0),
                "broken_count": int(row.get("broken_count") or 0),
                "pools": _serialize_json(row.get("pools") or [], default="[]"),
                "answers": _serialize_json(row.get("answers") or {}, default="{}"),
                "created_at": now,
                "updated_at": now,
            }
        )
    saved = 0
    for i in range(0, len(payloads), batch_size):
        db.execute(sql, payloads[i : i + batch_size])
        saved += len(payloads[i : i + batch_size])
    return saved


def delete_stale_liquidity_pool_snapshots(
    db: Session,
    *,
    trade_date: str,
    market_type: str = "CN",
    period: str = "daily",
    keep_codes: Sequence[str] = (),
    scope_codes: Optional[Sequence[str]] = None,
) -> int:
    """删除同日作用域内本次未再写入的旧快照。"""
    is_pg = _is_postgres(db)
    td_val: Any = _as_date_obj(trade_date) if is_pg else _as_iso_date(trade_date)
    keep_set = {str(c) for c in (keep_codes or []) if c}

    if scope_codes is not None:
        scope_list = [str(c) for c in scope_codes if c]
        if not scope_list:
            return 0
        to_delete = [c for c in scope_list if c not in keep_set]
        if not to_delete:
            return 0
        deleted = 0
        stmt = text(
            """
            DELETE FROM smc_liquidity_pool_snapshots
            WHERE trade_date = :td
              AND market_type = :mkt
              AND period = :prd
              AND code IN :codes
            """
        ).bindparams(bindparam("codes", expanding=True))
        for i in range(0, len(to_delete), 1000):
            res = db.execute(
                stmt,
                {
                    "td": td_val,
                    "mkt": market_type,
                    "prd": period,
                    "codes": to_delete[i : i + 1000],
                },
            )
            deleted += int(res.rowcount or 0)
        return deleted

    if not keep_set:
        res = db.execute(
            text(
                """
                DELETE FROM smc_liquidity_pool_snapshots
                WHERE trade_date = :td AND market_type = :mkt AND period = :prd
                """
            ),
            {"td": td_val, "mkt": market_type, "prd": period},
        )
        return int(res.rowcount or 0)

    stmt = text(
        """
        DELETE FROM smc_liquidity_pool_snapshots
        WHERE trade_date = :td
          AND market_type = :mkt
          AND period = :prd
          AND code NOT IN :keep_codes
        """
    ).bindparams(bindparam("keep_codes", expanding=True))
    res = db.execute(
        stmt,
        {
            "td": td_val,
            "mkt": market_type,
            "prd": period,
            "keep_codes": sorted(keep_set),
        },
    )
    return int(res.rowcount or 0)


def _latest_snapshot_date(
    db: Session,
    *,
    market_type: str = "CN",
    period: str = "daily",
    watchlist_codes: Optional[Sequence[str]] = None,
) -> Optional[str]:
    if _is_watchlist_market(market_type):
        wl = list(watchlist_codes) if watchlist_codes is not None else _load_system_watchlist_codes(db)
        if not wl:
            return None
        stmt = text(
            """
            SELECT MAX(trade_date)
            FROM smc_liquidity_pool_snapshots
            WHERE market_type IN :wl_mkts
              AND period = :prd
              AND code IN :wl_codes
            """
        ).bindparams(
            bindparam("wl_mkts", expanding=True),
            bindparam("wl_codes", expanding=True),
        )
        val = db.execute(
            stmt,
            {"wl_mkts": list(_WATCHLIST_BASE_MARKETS), "prd": period, "wl_codes": wl},
        ).scalar()
        return _as_iso_date(val)

    val = db.execute(
        text(
            """
            SELECT MAX(trade_date)
            FROM smc_liquidity_pool_snapshots
            WHERE market_type = :mkt AND period = :prd
            """
        ),
        {"mkt": market_type, "prd": period},
    ).scalar()
    return _as_iso_date(val)


def _row_to_item(row: Any, *, include_answers: bool) -> Dict[str, Any]:
    item = {
        "id": row[0],
        "code": row[1],
        "name": row[2] or "",
        "market_type": row[3],
        "period": row[4],
        "trade_date": _as_iso_date(row[5]),
        "asof": _as_iso_date(row[5]),
        "price_adjust": row[6],
        "last_close": row[7],
        "open_count": int(row[8] or 0),
        "swept_count": int(row[9] or 0),
        "broken_count": int(row[10] or 0),
        "pools": _deserialize_json(row[11], expect="list"),
        "ok": True,
        "source": "snapshot",
    }
    if include_answers:
        item["answers"] = _deserialize_json(row[12], expect="dict")
    return item


def query_liquidity_pool_snapshots(
    db: Session,
    *,
    trade_date: Optional[str] = None,
    code_or_name: Optional[str] = None,
    market_type: str = "CN",
    period: str = "daily",
    page: int = 1,
    page_size: int = 20,
    include_answers: bool = False,
) -> Dict[str, Any]:
    """分页读库扫荡池快照列表。"""
    mkt = (market_type or "CN").strip().upper() or "CN"
    prd = (period or "daily").strip().lower() or "daily"
    page_n = max(1, int(page or 1))
    size = max(1, min(int(page_size or 20), 200))
    is_wl = _is_watchlist_market(mkt)
    wl_codes: Optional[List[str]] = _load_system_watchlist_codes(db) if is_wl else None

    if is_wl and not wl_codes:
        return {
            "ok": True,
            "mode": "list",
            "source": "snapshot",
            "error": None,
            "asof": _as_iso_date(trade_date),
            "trade_date": _as_iso_date(trade_date),
            "market_type": mkt,
            "period": prd,
            "page": page_n,
            "page_size": size,
            "total": 0,
            "items": [],
            "summary": {"symbols": 0, "open": 0, "swept": 0, "broken": 0},
        }

    td = _as_iso_date(trade_date) or _latest_snapshot_date(
        db,
        market_type=mkt,
        period=prd,
        watchlist_codes=wl_codes,
    )

    empty = {
        "ok": True,
        "mode": "list",
        "source": "snapshot",
        "error": None if td else "尚无扫荡池快照，请先跑日终节点或手动补算",
        "asof": td,
        "trade_date": td,
        "market_type": mkt,
        "period": prd,
        "page": page_n,
        "page_size": size,
        "total": 0,
        "items": [],
        "summary": {"symbols": 0, "open": 0, "swept": 0, "broken": 0},
    }
    if not td:
        empty["ok"] = False
        return empty

    is_pg = _is_postgres(db)
    td_val: Any = _as_date_obj(td) if is_pg else td
    clauses = [
        "period = :prd",
        "trade_date = :td",
    ]
    params: Dict[str, Any] = {"prd": prd, "td": td_val}
    expanding_binds: List[Any] = []
    if is_wl:
        clauses.append("market_type IN :wl_mkts")
        clauses.append("code IN :wl_codes")
        params["wl_mkts"] = list(_WATCHLIST_BASE_MARKETS)
        params["wl_codes"] = wl_codes
        expanding_binds.append(bindparam("wl_mkts", expanding=True))
        expanding_binds.append(bindparam("wl_codes", expanding=True))
    else:
        clauses.append("market_type = :mkt")
        params["mkt"] = mkt

    q = (code_or_name or "").strip()
    if q:
        clauses.append("(code ILIKE :q OR name ILIKE :q)" if is_pg else "(code LIKE :q OR name LIKE :q)")
        params["q"] = f"%{q}%"

    where_sql = " AND ".join(clauses)
    count_stmt = text(f"SELECT COUNT(*) FROM smc_liquidity_pool_snapshots WHERE {where_sql}")
    sum_stmt = text(
        f"""
        SELECT
            COALESCE(SUM(open_count), 0),
            COALESCE(SUM(swept_count), 0),
            COALESCE(SUM(broken_count), 0)
        FROM smc_liquidity_pool_snapshots
        WHERE {where_sql}
        """
    )
    cols = """
        id, code, name, market_type, period, trade_date,
        price_adjust, last_close, open_count, swept_count, broken_count,
        pools, answers
    """
    list_stmt = text(
        f"""
        SELECT {cols}
        FROM smc_liquidity_pool_snapshots
        WHERE {where_sql}
        ORDER BY code ASC
        LIMIT :lim OFFSET :off
        """
    )
    if expanding_binds:
        count_stmt = count_stmt.bindparams(*expanding_binds)
        sum_stmt = sum_stmt.bindparams(*expanding_binds)
        list_stmt = list_stmt.bindparams(*expanding_binds)

    total = int(db.execute(count_stmt, params).scalar() or 0)
    summary_row = db.execute(sum_stmt, params).fetchone()
    open_n = int(summary_row[0] or 0) if summary_row else 0
    swept_n = int(summary_row[1] or 0) if summary_row else 0
    broken_n = int(summary_row[2] or 0) if summary_row else 0

    rows = db.execute(
        list_stmt,
        {**params, "lim": size, "off": (page_n - 1) * size},
    ).fetchall()

    items = [_row_to_item(r, include_answers=include_answers) for r in rows]
    return {
        "ok": True,
        "mode": "list",
        "source": "snapshot",
        "error": None,
        "asof": td,
        "trade_date": td,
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


def get_liquidity_pool_snapshot(
    db: Session,
    *,
    code: str,
    trade_date: Optional[str] = None,
    market_type: str = "CN",
    period: str = "daily",
) -> Optional[Dict[str, Any]]:
    """读取单标的扫荡池快照（含 answers）。"""
    symbol = str(code or "").strip()
    if not symbol:
        return None
    mkt = (market_type or "CN").strip().upper() or "CN"
    prd = (period or "daily").strip().lower() or "daily"
    is_wl = _is_watchlist_market(mkt)
    wl_codes: Optional[List[str]] = None
    if is_wl:
        wl_codes = _load_system_watchlist_codes(db)
        norm_sym = _normalize_watchlist_code(symbol)
        if not wl_codes or (symbol.upper() not in wl_codes and norm_sym not in wl_codes):
            return None
        symbol = norm_sym or symbol

    td = _as_iso_date(trade_date) or _latest_snapshot_date(
        db,
        market_type=mkt,
        period=prd,
        watchlist_codes=wl_codes,
    )
    if not td:
        return None
    is_pg = _is_postgres(db)
    td_val: Any = _as_date_obj(td) if is_pg else td
    if is_wl:
        stmt = text(
            """
            SELECT
                id, code, name, market_type, period, trade_date,
                price_adjust, last_close, open_count, swept_count, broken_count,
                pools, answers
            FROM smc_liquidity_pool_snapshots
            WHERE code = :code
              AND trade_date = :td
              AND market_type IN :wl_mkts
              AND period = :prd
            LIMIT 1
            """
        ).bindparams(bindparam("wl_mkts", expanding=True))
        row = db.execute(
            stmt,
            {
                "code": symbol,
                "td": td_val,
                "wl_mkts": list(_WATCHLIST_BASE_MARKETS),
                "prd": prd,
            },
        ).fetchone()
    else:
        row = db.execute(
            text(
                """
                SELECT
                    id, code, name, market_type, period, trade_date,
                    price_adjust, last_close, open_count, swept_count, broken_count,
                    pools, answers
                FROM smc_liquidity_pool_snapshots
                WHERE code = :code
                  AND trade_date = :td
                  AND market_type = :mkt
                  AND period = :prd
                LIMIT 1
                """
            ),
            {"code": symbol, "td": td_val, "mkt": mkt, "prd": prd},
        ).fetchone()
    if not row:
        return None
    item = _row_to_item(row, include_answers=True)
    item["mode"] = "one"
    return item


def list_pool_snapshot_dates(
    db: Session,
    *,
    market_type: str = "CN",
    period: str = "daily",
    limit: int = 60,
) -> List[Dict[str, Any]]:
    mkt = (market_type or "CN").strip().upper() or "CN"
    prd = (period or "daily").strip().lower() or "daily"
    lim = max(1, min(365, int(limit)))
    if _is_watchlist_market(mkt):
        wl_codes = _load_system_watchlist_codes(db)
        if not wl_codes:
            return []
        stmt = text(
            """
            SELECT trade_date, COUNT(*) AS total,
                   COALESCE(SUM(open_count), 0) AS open_n,
                   COALESCE(SUM(swept_count), 0) AS swept_n,
                   COALESCE(SUM(broken_count), 0) AS broken_n
            FROM smc_liquidity_pool_snapshots
            WHERE market_type IN :wl_mkts
              AND period = :prd
              AND code IN :wl_codes
            GROUP BY trade_date
            ORDER BY trade_date DESC
            LIMIT :lim
            """
        ).bindparams(
            bindparam("wl_mkts", expanding=True),
            bindparam("wl_codes", expanding=True),
        )
        rows = db.execute(
            stmt,
            {
                "wl_mkts": list(_WATCHLIST_BASE_MARKETS),
                "prd": prd,
                "wl_codes": wl_codes,
                "lim": lim,
            },
        ).fetchall()
    else:
        rows = db.execute(
            text(
                """
                SELECT trade_date, COUNT(*) AS total,
                       COALESCE(SUM(open_count), 0) AS open_n,
                       COALESCE(SUM(swept_count), 0) AS swept_n,
                       COALESCE(SUM(broken_count), 0) AS broken_n
                FROM smc_liquidity_pool_snapshots
                WHERE market_type = :mkt AND period = :prd
                GROUP BY trade_date
                ORDER BY trade_date DESC
                LIMIT :lim
                """
            ),
            {"mkt": mkt, "prd": prd, "lim": lim},
        ).fetchall()
    return [
        {
            "trade_date": _as_iso_date(r[0]),
            "total": int(r[1] or 0),
            "open": int(r[2] or 0),
            "swept": int(r[3] or 0),
            "broken": int(r[4] or 0),
        }
        for r in rows
    ]
