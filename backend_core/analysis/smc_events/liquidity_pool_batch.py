# -*- coding: utf-8 -*-
"""A 股个股日线扫荡池快照批算并入库。"""

from __future__ import annotations

import logging
import time
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from backend_core.analysis.smc_events.batch_engine import (
    _chunk_codes,
    _code_batch_size,
    _normalize_market_type,
    _normalize_period,
    _period_calendar_buffer_days,
    _preload_daily_bars_range,
    _preload_local_adj_factors,
    _resolve_latest_trade_date,
)
from backend_core.analysis.smc_events.liquidity_board import _board_from_bars
from backend_core.analysis.smc_events.liquidity_pool_storage import (
    delete_stale_liquidity_pool_snapshots,
    upsert_liquidity_pool_snapshots,
)

logger = logging.getLogger(__name__)


def _list_active_codes_for_day(
    db: Session,
    *,
    trade_date: str,
    stock_codes: Optional[Sequence[str]] = None,
) -> Tuple[List[str], Dict[str, str]]:
    """当日有有效 OHLC 的代码列表（及名称）。"""
    if stock_codes is not None:
        codes = [str(c).strip() for c in stock_codes if str(c).strip()]
        if not codes:
            return [], {}
        stmt = text(
            """
            SELECT code, MAX(name) AS name
            FROM historical_quotes
            WHERE date = :td
              AND code IN :codes
              AND high IS NOT NULL AND low IS NOT NULL AND close IS NOT NULL
            GROUP BY code
            ORDER BY code
            """
        ).bindparams(bindparam("codes", expanding=True))
        rows = db.execute(stmt, {"td": trade_date, "codes": codes}).fetchall()
        names = {str(r[0]): (r[1] or "") for r in rows if r and r[0]}
        ordered = [c for c in codes if c in names]
        return ordered, names

    rows = db.execute(
        text(
            """
            SELECT code, MAX(name) AS name
            FROM historical_quotes
            WHERE date = :td
              AND high IS NOT NULL AND low IS NOT NULL AND close IS NOT NULL
            GROUP BY code
            ORDER BY code
            """
        ),
        {"td": trade_date},
    ).fetchall()
    codes = [str(r[0]) for r in rows if r and r[0]]
    names = {str(r[0]): (r[1] or "") for r in rows if r and r[0]}
    return codes, names


def _board_to_snapshot_row(board: Dict[str, Any], *, trade_date: str) -> Optional[Dict[str, Any]]:
    if not board.get("ok"):
        return None
    return {
        "code": board.get("code"),
        "name": board.get("name") or "",
        "market_type": board.get("market_type") or "CN",
        "period": board.get("period") or "daily",
        "trade_date": trade_date,
        "price_adjust": board.get("price_adjust") or "none",
        "last_close": board.get("last_close"),
        "open_count": int(board.get("open_count") or 0),
        "swept_count": int(board.get("swept_count") or 0),
        "broken_count": int(board.get("broken_count") or 0),
        "pools": list(board.get("pools") or []),
        "answers": dict(board.get("answers") or {}),
    }


def compute_liquidity_pool_snapshots_for_date(
    db: Session,
    *,
    trade_date: Optional[str] = None,
    market_type: str = "CN",
    period: str = "daily",
    stock_codes: Optional[Sequence[str]] = None,
    persist: bool = True,
) -> Dict[str, Any]:
    """计算（并可选入库）单日 A 股个股扫荡池快照。一期仅 CN + daily。"""
    t0 = time.perf_counter()
    mkt = _normalize_market_type(market_type)
    prd = _normalize_period(period)
    if mkt != "CN" or prd != "daily":
        return {
            "ok": False,
            "error": "一期仅支持 market_type=CN 且 period=daily",
            "trade_date": None,
            "screened": 0,
            "saved": 0,
            "deleted_stale": 0,
            "period": prd,
            "market_type": mkt,
        }

    day = (trade_date or "").strip()[:10] or (_resolve_latest_trade_date(db, mkt) or "")
    if not day:
        return {
            "ok": False,
            "error": f"行情表无可用交易日 ({mkt})",
            "trade_date": None,
            "screened": 0,
            "saved": 0,
            "deleted_stale": 0,
            "period": prd,
            "market_type": mkt,
        }

    codes, names_hint = _list_active_codes_for_day(db, trade_date=day, stock_codes=stock_codes)
    if not codes:
        return {
            "ok": True,
            "trade_date": day,
            "screened": 0,
            "saved": 0,
            "deleted_stale": 0,
            "skipped": 0,
            "period": prd,
            "market_type": mkt,
            "message": "当日无有效行情代码",
        }

    cal_buf = _period_calendar_buffer_days(prd)
    min_date = (date.fromisoformat(day) - timedelta(days=cal_buf)).isoformat()
    batches = _chunk_codes(codes, _code_batch_size(cal_buf)) or [codes]

    snapshots: List[Dict[str, Any]] = []
    keep_ok: List[str] = []
    screened = 0
    skipped = 0
    saved = 0

    for batch_i, batch_codes in enumerate(batches, start=1):
        by_code, names = _preload_daily_bars_range(
            db,
            min_date=min_date,
            max_date=day,
            market_type=mkt,
            stock_codes=batch_codes,
        )
        for c, n in names_hint.items():
            names.setdefault(c, n)
        factors_map = _preload_local_adj_factors(db, stock_codes=batch_codes)
        batch_rows: List[Dict[str, Any]] = []
        for symbol in batch_codes:
            screened += 1
            try:
                board = _board_from_bars(
                    symbol=symbol,
                    name=names.get(symbol) or names_hint.get(symbol) or "",
                    bars=by_code.get(symbol) or [],
                    factors=factors_map.get(symbol),
                    day=day,
                    market_type=mkt,
                    period=prd,
                )
            except Exception:
                logger.exception("扫荡池快照计算失败 code=%s date=%s", symbol, day)
                skipped += 1
                continue
            row = _board_to_snapshot_row(board, trade_date=day)
            if row is None:
                skipped += 1
                continue
            batch_rows.append(row)
            keep_ok.append(str(symbol))
            if not persist:
                snapshots.append(row)

        if persist and batch_rows:
            saved += upsert_liquidity_pool_snapshots(db, batch_rows)
            db.commit()

        logger.info(
            "扫荡池快照批次 %s/%s date=%s codes=%s hits=%s",
            batch_i,
            len(batches),
            day,
            len(batch_codes),
            len(batch_rows),
        )

    deleted = 0
    if persist:
        scope = (
            [str(c).strip() for c in stock_codes if str(c).strip()]
            if stock_codes is not None
            else None
        )
        deleted = delete_stale_liquidity_pool_snapshots(
            db,
            trade_date=day,
            market_type=mkt,
            period=prd,
            keep_codes=keep_ok,
            scope_codes=scope,
        )
        db.commit()

    elapsed = time.perf_counter() - t0
    logger.info(
        "扫荡池快照完成 date=%s screened=%s saved=%s skipped=%s deleted=%s elapsed=%.2fs",
        day,
        screened,
        saved,
        skipped,
        deleted,
        elapsed,
    )
    out: Dict[str, Any] = {
        "ok": True,
        "trade_date": day,
        "market_type": mkt,
        "period": prd,
        "screened": screened,
        "saved": saved,
        "skipped": skipped,
        "deleted_stale": deleted,
        "elapsed_sec": round(elapsed, 2),
    }
    if not persist:
        out["items"] = snapshots
    return out


def compute_liquidity_pool_snapshots_for_range(
    db: Session,
    *,
    start_date: str,
    end_date: str,
    market_type: str = "CN",
    period: str = "daily",
    stock_codes: Optional[Sequence[str]] = None,
    persist: bool = True,
) -> Dict[str, Any]:
    """区间逐日扫荡池快照（一期仅 CN daily）。"""
    s = str(start_date).strip()[:10]
    e = str(end_date).strip()[:10]
    if s > e:
        s, e = e, s
    rows = db.execute(
        text(
            """
            SELECT DISTINCT date
            FROM historical_quotes
            WHERE date >= :s AND date <= :e
              AND high IS NOT NULL AND low IS NOT NULL AND close IS NOT NULL
            ORDER BY date
            """
        ),
        {"s": s, "e": e},
    ).fetchall()
    dates = [str(r[0])[:10] for r in rows if r and r[0]]
    if not dates:
        return {
            "ok": False,
            "error": f"区间内无交易日 {s}~{e}",
            "start_date": s,
            "end_date": e,
            "saved": 0,
            "screened": 0,
        }

    total_saved = 0
    total_screened = 0
    total_deleted = 0
    day_results: List[Dict[str, Any]] = []
    for d in dates:
        one = compute_liquidity_pool_snapshots_for_date(
            db,
            trade_date=d,
            market_type=market_type,
            period=period,
            stock_codes=stock_codes,
            persist=persist,
        )
        day_results.append(one)
        total_saved += int(one.get("saved") or 0)
        total_screened += int(one.get("screened") or 0)
        total_deleted += int(one.get("deleted_stale") or 0)
        if not one.get("ok"):
            return {
                "ok": False,
                "error": one.get("error") or f"{d} 快照失败",
                "start_date": s,
                "end_date": e,
                "dates": dates,
                "saved": total_saved,
                "screened": total_screened,
                "deleted_stale": total_deleted,
                "results": day_results,
            }

    return {
        "ok": True,
        "start_date": s,
        "end_date": e,
        "dates": dates,
        "trade_date": dates[-1] if dates else None,
        "market_type": _normalize_market_type(market_type),
        "period": _normalize_period(period),
        "screened": total_screened,
        "saved": total_saved,
        "deleted_stale": total_deleted,
        "results": day_results,
    }
