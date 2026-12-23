# -*- coding: utf-8 -*-
"""复盘事件日历与外部变量查询服务。"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List

from sqlalchemy import text
from sqlalchemy.orm import Session

from backend_core.data_collectors.akshare.review_events_external import (
    ensure_events_tables,
)

logger = logging.getLogger(__name__)


def _f(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        x = float(v)
        return None if x != x else x
    except (TypeError, ValueError):
        return None


def get_events_and_external(
    db: Session,
    trade_date: str,
    horizon_days: int = 7,
    restricted_limit: int = 500,
) -> Dict[str, Any]:
    """查询未来 horizon_days 日的事件（解禁/IPO）及最近一日外部变量（汇率/期货/港股指数）。"""
    ensure_events_tables(db)
    d = trade_date[:10]
    try:
        end_d = (
            datetime.strptime(d, "%Y-%m-%d").date() + timedelta(days=max(horizon_days, 1))
        ).strftime("%Y-%m-%d")
    except ValueError:
        end_d = d

    # 1. 限售解禁
    restricted_rows: List[Dict[str, Any]] = []
    restricted_total_yi = 0.0
    restricted_total_count = 0
    try:
        cnt_row = db.execute(
            text(
                """
                SELECT COUNT(*), COALESCE(SUM(actual_value_yuan), 0)
                FROM market_event_restricted_release
                WHERE release_date >= :s AND release_date <= :e
                """
            ),
            {"s": d, "e": end_d},
        ).first()
        if cnt_row:
            restricted_total_count = int(cnt_row[0] or 0)
            restricted_total_yi = round(float(cnt_row[1] or 0) / 1e8, 2)
        lim = max(1, min(int(restricted_limit or 500), 2000))
        rows = db.execute(
            text(
                """
                SELECT release_date, code, name, share_type, actual_value_yuan,
                       float_ratio_pct, pre_20d_pct
                FROM market_event_restricted_release
                WHERE release_date >= :s AND release_date <= :e
                ORDER BY actual_value_yuan DESC NULLS LAST, release_date ASC
                LIMIT :lim
                """
            ),
            {"s": d, "e": end_d, "lim": lim},
        ).mappings().all()
        for r in rows:
            val_yuan = _f(r.get("actual_value_yuan"))
            ratio = _f(r.get("float_ratio_pct"))
            restricted_rows.append(
                {
                    "release_date": r.get("release_date"),
                    "code": r.get("code"),
                    "name": r.get("name"),
                    "share_type": r.get("share_type"),
                    "value_yi": round(val_yuan / 1e8, 2) if val_yuan is not None else None,
                    "float_ratio_pct": round(ratio * 100, 2) if (ratio is not None and abs(ratio) <= 1.0) else (round(ratio, 2) if ratio is not None else None),
                    "pre_20d_pct": round(_f(r.get("pre_20d_pct")), 2) if _f(r.get("pre_20d_pct")) is not None else None,
                }
            )
    except Exception as exc:
        logger.warning("查询限售解禁失败: %s", exc)
        db.rollback()

    # 2. 新股 IPO
    ipo_rows: List[Dict[str, Any]] = []
    try:
        rows = db.execute(
            text(
                """
                SELECT code, name, apply_date, listing_date, pay_date,
                       issue_price, issue_pe, total_issue_wan
                FROM market_event_ipo
                WHERE (apply_date >= :s AND apply_date <= :e)
                   OR (listing_date >= :s AND listing_date <= :e)
                   OR (pay_date >= :s AND pay_date <= :e)
                ORDER BY COALESCE(apply_date, listing_date, pay_date) ASC
                LIMIT 15
                """
            ),
            {"s": d, "e": end_d},
        ).mappings().all()
        for r in rows:
            ipo_rows.append(
                {
                    "code": r.get("code"),
                    "name": r.get("name"),
                    "apply_date": r.get("apply_date"),
                    "listing_date": r.get("listing_date"),
                    "pay_date": r.get("pay_date"),
                    "issue_price": _f(r.get("issue_price")),
                    "issue_pe": _f(r.get("issue_pe")),
                    "total_issue_wan": _f(r.get("total_issue_wan")),
                }
            )
    except Exception as exc:
        logger.warning("查询 IPO 日历失败: %s", exc)
        db.rollback()

    # 3. 外汇与全球期货（取 <= trade_date 最近一日快照，若无则取最新一日）
    fx_rows: List[Dict[str, Any]] = []
    futures_rows: List[Dict[str, Any]] = []
    ext_date = None
    try:
        ext_date = db.execute(
            text("SELECT MAX(trade_date) FROM market_external_snapshot WHERE trade_date <= :d"),
            {"d": d},
        ).scalar()
        if not ext_date:
            ext_date = db.execute(text("SELECT MAX(trade_date) FROM market_external_snapshot")).scalar()
        if ext_date:
            ext_d = str(ext_date)[:10]
            rows = db.execute(
                text(
                    """
                    SELECT category, symbol, name, price, change_pct, bid_price, ask_price
                    FROM market_external_snapshot
                    WHERE trade_date = :d
                    ORDER BY category ASC, symbol ASC
                    """
                ),
                {"d": ext_d},
            ).mappings().all()
            for r in rows:
                item = {
                    "symbol": r.get("symbol"),
                    "name": r.get("name"),
                    "price": _f(r.get("price")),
                    "change_pct": _f(r.get("change_pct")),
                }
                if r.get("category") == "fx":
                    fx_rows.append(item)
                else:
                    futures_rows.append(item)
    except Exception as exc:
        logger.warning("查询外部变量快照失败: %s", exc)
        db.rollback()

    # 4. 港股指数对照（复用现有 hk_index_historical_quotes）
    hk_rows: List[Dict[str, Any]] = []
    try:
        hk_d = db.execute(
            text("SELECT MAX(date) FROM hk_index_historical_quotes WHERE date <= :d"),
            {"d": d},
        ).scalar()
        if hk_d:
            rows = db.execute(
                text(
                    """
                    SELECT code, name, close, pct_chg, date
                    FROM hk_index_historical_quotes
                    WHERE date = :d
                    ORDER BY code ASC
                    LIMIT 8
                    """
                ),
                {"d": str(hk_d)[:10]},
            ).mappings().all()
            for r in rows:
                hk_rows.append(
                    {
                        "code": r.get("code"),
                        "name": r.get("name"),
                        "close": _f(r.get("close")),
                        "change_percent": _f(r.get("pct_chg")),
                        "trade_date": str(r.get("date"))[:10] if r.get("date") else None,
                    }
                )
    except Exception as exc:
        logger.warning("查询港股指数对照失败: %s", exc)
        db.rollback()

    return {
        "trade_date": d,
        "end_date": end_d,
        "horizon_days": horizon_days,
        "restricted": {
            "total_count": restricted_total_count,
            "total_value_yi": restricted_total_yi,
            "rows": restricted_rows,
        },
        "ipo": {
            "count": len(ipo_rows),
            "rows": ipo_rows,
        },
        "external": {
            "snapshot_date": str(ext_date)[:10] if ext_date else None,
            "fx": fx_rows,
            "futures": futures_rows[:12],
            "hk_indexes": hk_rows,
        },
    }
