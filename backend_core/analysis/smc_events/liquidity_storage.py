# -*- coding: utf-8 -*-
"""流动性扫单事件的写入与查询。扫荡池日快照见 liquidity_pool_storage。"""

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


def _serialize_detail(detail: Any) -> str:
    if detail is None:
        return "{}"
    if isinstance(detail, str):
        return detail
    return json.dumps(detail, ensure_ascii=False, default=str)


def _deserialize_detail(raw: Any) -> Dict[str, Any]:
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def upsert_liquidity_sweeps(
    db: Session,
    rows: Sequence[Dict[str, Any]],
    *,
    batch_size: int = 500,
) -> int:
    if not rows:
        return 0
    is_pg = _is_postgres(db)
    detail_expr = "CAST(:detail AS jsonb)" if is_pg else ":detail"
    now = datetime.now()
    sql = text(
        f"""
        INSERT INTO smc_liquidity_sweeps (
            code, name, market_type, period, trade_date,
            direction, direction_label, pool_side, pool_kind,
            pool_price, pool_date, wick, close, penetration_pct,
            price_adjust, detail, created_at, updated_at
        ) VALUES (
            :code, :name, :market_type, :period, :trade_date,
            :direction, :direction_label, :pool_side, :pool_kind,
            :pool_price, :pool_date, :wick, :close, :penetration_pct,
            :price_adjust, {detail_expr}, :created_at, :updated_at
        )
        ON CONFLICT (code, trade_date, market_type, period) DO UPDATE SET
            name = EXCLUDED.name,
            direction = EXCLUDED.direction,
            direction_label = EXCLUDED.direction_label,
            pool_side = EXCLUDED.pool_side,
            pool_kind = EXCLUDED.pool_kind,
            pool_price = EXCLUDED.pool_price,
            pool_date = EXCLUDED.pool_date,
            wick = EXCLUDED.wick,
            close = EXCLUDED.close,
            penetration_pct = EXCLUDED.penetration_pct,
            price_adjust = EXCLUDED.price_adjust,
            detail = EXCLUDED.detail,
            updated_at = EXCLUDED.updated_at
        """
    )
    saved = 0
    payloads: List[Dict[str, Any]] = []
    for row in rows:
        td = _as_date_obj(row.get("trade_date")) if is_pg else _as_iso_date(row.get("trade_date"))
        pool_date = row.get("pool_date")
        pool_date_val = _as_date_obj(pool_date) if is_pg else _as_iso_date(pool_date)
        payloads.append(
            {
                "code": row.get("code"),
                "name": row.get("name") or "",
                "market_type": row.get("market_type") or "CN",
                "period": row.get("period") or "daily",
                "trade_date": td,
                "direction": row.get("direction") or "",
                "direction_label": row.get("direction_label") or "",
                "pool_side": row.get("pool_side"),
                "pool_kind": row.get("pool_kind"),
                "pool_price": row.get("pool_price"),
                "pool_date": pool_date_val,
                "wick": row.get("wick"),
                "close": row.get("close"),
                "penetration_pct": row.get("penetration_pct"),
                "price_adjust": row.get("price_adjust") or "none",
                "detail": _serialize_detail(row.get("detail")),
                "created_at": now,
                "updated_at": now,
            }
        )
    for i in range(0, len(payloads), batch_size):
        db.execute(sql, payloads[i : i + batch_size])
        saved += len(payloads[i : i + batch_size])
    return saved


def delete_stale_liquidity_sweeps(
    db: Session,
    *,
    trade_date: str,
    market_type: str = "CN",
    period: str = "daily",
    keep_codes: Sequence[str] = (),
    scope_codes: Optional[Sequence[str]] = None,
) -> int:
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
            DELETE FROM smc_liquidity_sweeps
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
                DELETE FROM smc_liquidity_sweeps
                WHERE trade_date = :td AND market_type = :mkt AND period = :prd
                """
            ),
            {"td": td_val, "mkt": market_type, "prd": period},
        )
        return int(res.rowcount or 0)
    stmt = text(
        """
        DELETE FROM smc_liquidity_sweeps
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


_COLUMNS = """
    id, code, name, market_type, period, trade_date,
    direction, direction_label, pool_side, pool_kind,
    pool_price, pool_date, wick, close, penetration_pct,
    price_adjust, updated_at
"""


def _row_to_item(row: Any, *, with_detail: bool = False) -> Dict[str, Any]:
    item = {
        "id": row[0],
        "code": row[1],
        "name": row[2],
        "market_type": row[3],
        "period": row[4],
        "trade_date": _as_iso_date(row[5]),
        "direction": row[6],
        "direction_label": row[7],
        "pool_side": row[8],
        "pool_kind": row[9],
        "pool_price": row[10],
        "pool_date": _as_iso_date(row[11]),
        "wick": row[12],
        "close": row[13],
        "penetration_pct": row[14],
        "price_adjust": row[15],
        "updated_at": row[16].isoformat() if hasattr(row[16], "isoformat") else row[16],
    }
    if with_detail:
        item["detail"] = _deserialize_detail(row[17] if len(row) > 17 else None)
    return item


def query_liquidity_sweeps(
    db: Session,
    *,
    trade_date: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    code_or_name: Optional[str] = None,
    direction: Optional[str] = None,
    pool_side: Optional[str] = None,
    market_type: str = "CN",
    period: str = "daily",
    page: int = 1,
    page_size: int = 50,
) -> Dict[str, Any]:
    is_pg = _is_postgres(db)
    where = ["period = :prd"]
    params: Dict[str, Any] = {"prd": period}
    expanding_binds: List[Any] = []

    if _is_watchlist_market(market_type):
        wl_codes = _load_system_watchlist_codes(db)
        if not wl_codes:
            return {
                "items": [],
                "total": 0,
                "page": int(page),
                "page_size": int(page_size),
                "summary": {"total": 0, "bullish": 0, "bearish": 0},
            }
        where.append("market_type IN :wl_mkts")
        where.append("code IN :wl_codes")
        params["wl_mkts"] = list(_WATCHLIST_BASE_MARKETS)
        params["wl_codes"] = wl_codes
        expanding_binds.append(bindparam("wl_mkts", expanding=True))
        expanding_binds.append(bindparam("wl_codes", expanding=True))
    else:
        where.append("market_type = :mkt")
        params["mkt"] = market_type

    if trade_date:
        where.append("trade_date = :td")
        params["td"] = _as_date_obj(trade_date) if is_pg else _as_iso_date(trade_date)
    else:
        if start_date:
            where.append("trade_date >= :start_date")
            params["start_date"] = _as_date_obj(start_date) if is_pg else _as_iso_date(start_date)
        if end_date:
            where.append("trade_date <= :end_date")
            params["end_date"] = _as_date_obj(end_date) if is_pg else _as_iso_date(end_date)
    if direction:
        where.append("direction = :direction")
        params["direction"] = direction
    if pool_side:
        where.append("pool_side = :pool_side")
        params["pool_side"] = pool_side
    if code_or_name:
        where.append("(code LIKE :kw OR name LIKE :kw)")
        params["kw"] = f"%{code_or_name.strip()}%"
    clause = " AND ".join(where)

    count_stmt = text(f"SELECT COUNT(*) FROM smc_liquidity_sweeps WHERE {clause}")
    list_stmt = text(
        f"""
        SELECT {_COLUMNS}
        FROM smc_liquidity_sweeps
        WHERE {clause}
        ORDER BY trade_date DESC, code ASC
        LIMIT :limit OFFSET :offset
        """
    )
    bull_stmt = text(
        f"""
        SELECT COUNT(*) FROM smc_liquidity_sweeps
        WHERE {clause} AND direction = 'bullish'
        """
    )
    if expanding_binds:
        count_stmt = count_stmt.bindparams(*expanding_binds)
        list_stmt = list_stmt.bindparams(*expanding_binds)
        bull_stmt = bull_stmt.bindparams(*expanding_binds)

    total = db.execute(count_stmt, params).scalar()
    offset = max(0, (int(page) - 1) * int(page_size))
    rows = db.execute(
        list_stmt,
        {**params, "limit": int(page_size), "offset": offset},
    ).fetchall()
    bullish = db.execute(bull_stmt, params).scalar()
    return {
        "items": [_row_to_item(r) for r in rows],
        "total": int(total or 0),
        "page": int(page),
        "page_size": int(page_size),
        "summary": {
            "total": int(total or 0),
            "bullish": int(bullish or 0),
            "bearish": int(total or 0) - int(bullish or 0),
        },
    }


def get_liquidity_sweep_detail(db: Session, sweep_id: int) -> Optional[Dict[str, Any]]:
    row = db.execute(
        text(
            f"""
            SELECT {_COLUMNS}, detail
            FROM smc_liquidity_sweeps
            WHERE id = :id
            """
        ),
        {"id": int(sweep_id)},
    ).fetchone()
    if not row:
        return None
    return _row_to_item(row, with_detail=True)


def list_sweep_dates(
    db: Session,
    *,
    market_type: str = "CN",
    period: str = "daily",
    limit: int = 60,
) -> List[Dict[str, Any]]:
    if _is_watchlist_market(market_type):
        wl_codes = _load_system_watchlist_codes(db)
        if not wl_codes:
            return []
        stmt = text(
            """
            SELECT trade_date, COUNT(*) AS total,
                   SUM(CASE WHEN direction = 'bullish' THEN 1 ELSE 0 END) AS bullish
            FROM smc_liquidity_sweeps
            WHERE market_type IN :wl_mkts
              AND period = :prd
              AND code IN :wl_codes
            GROUP BY trade_date
            ORDER BY trade_date DESC
            LIMIT :limit
            """
        ).bindparams(
            bindparam("wl_mkts", expanding=True),
            bindparam("wl_codes", expanding=True),
        )
        rows = db.execute(
            stmt,
            {
                "wl_mkts": list(_WATCHLIST_BASE_MARKETS),
                "prd": period,
                "wl_codes": wl_codes,
                "limit": int(limit),
            },
        ).fetchall()
    else:
        rows = db.execute(
            text(
                """
                SELECT trade_date, COUNT(*) AS total,
                       SUM(CASE WHEN direction = 'bullish' THEN 1 ELSE 0 END) AS bullish
                FROM smc_liquidity_sweeps
                WHERE market_type = :mkt AND period = :prd
                GROUP BY trade_date
                ORDER BY trade_date DESC
                LIMIT :limit
                """
            ),
            {"mkt": market_type, "prd": period, "limit": int(limit)},
        ).fetchall()
    out = []
    for trade_date, total, bullish in rows:
        out.append(
            {
                "trade_date": _as_iso_date(trade_date),
                "total": int(total or 0),
                "bullish": int(bullish or 0),
                "bearish": int(total or 0) - int(bullish or 0),
            }
        )
    return out
