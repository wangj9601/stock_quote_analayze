"""RS Rating 全市场日终预计算（供采集流程节点调用）。

价格口径：前复权（库内 stock_adj_factor 现算，不打外网）。
"""

from __future__ import annotations

import datetime as dt
import logging
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from .calculator import (
    apply_rs_deltas,
    compute_avg_amount,
    compute_bias,
    compute_drawdown,
    compute_rs_raw,
    rank_cross_section,
    rank_rps_column,
    roc,
)
from .config import (
    AVG_AMOUNT_MIN_DAYS,
    AVG_AMOUNT_WINDOW,
    BIAS_WINDOW,
    DRAWDOWN_WINDOW,
    LOOKBACK_CALENDAR_DAYS,
    MARKET_TYPE,
    PRICE_ADJUST,
    RPS_MIN_BARS_120,
    RPS_MIN_BARS_SHORT,
    RS_WINDOWS,
    coverage_allows_publish,
    coverage_threshold,
)
from .qfq_closes import build_qfq_close_and_amount_map
from .storage import upsert_rs_ratings
from .universe import list_candidate_codes

logger = logging.getLogger(__name__)

PRELOAD_BATCH = 500


def _normalize_date_str(date_val: Any) -> str:
    if isinstance(date_val, dt.datetime):
        return date_val.strftime("%Y-%m-%d")
    if isinstance(date_val, dt.date):
        return date_val.isoformat()
    s = str(date_val).strip()
    if len(s) >= 10 and s[4] == "-":
        return s[:10]
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return s


def resolve_trade_date(session: Session, trade_date: Optional[str] = None) -> str:
    if trade_date:
        return _normalize_date_str(trade_date)
    row = session.execute(
        text("SELECT MAX(date) FROM historical_quotes")
    ).fetchone()
    if not row or not row[0]:
        raise ValueError("historical_quotes 无数据，无法解析交易日")
    return _normalize_date_str(row[0])


def load_lagged_ratings(
    session: Session,
    trade_date: str,
    *,
    market_type: str = MARKET_TYPE,
    lags: Tuple[int, ...] = (5, 10),
) -> Dict[int, Dict[str, Tuple[Optional[int], Optional[int]]]]:
    """查询 trade_date 之前第 N 个已发布交易日的 (rs_rating, rps_20) 映射。"""
    if not lags:
        return {}
    max_lag = max(int(x) for x in lags)
    if max_lag < 1:
        return {}
    date_rows = session.execute(
        text(
            """
            SELECT DISTINCT date
            FROM rs_ratings
            WHERE market_type = :market_type
              AND date < :trade_date
              AND (rs_rating IS NOT NULL OR rps_20 IS NOT NULL)
            ORDER BY date DESC
            LIMIT :max_lag
            """
        ),
        {
            "market_type": market_type,
            "trade_date": trade_date[:10],
            "max_lag": max_lag,
        },
    ).fetchall()
    pub_dates = [str(r[0]).strip()[:10] for r in date_rows if r and r[0]]
    lag_to_date: Dict[int, str] = {}
    for lag in lags:
        if len(pub_dates) >= lag:
            lag_to_date[lag] = pub_dates[lag - 1]
    if not lag_to_date:
        return {}

    ref_dates = sorted(set(lag_to_date.values()))
    stmt = text(
        """
        SELECT code, date, rs_rating, rps_20
        FROM rs_ratings
        WHERE market_type = :market_type
          AND date IN :ref_dates
        """
    ).bindparams(bindparam("ref_dates", expanding=True))
    rows = session.execute(
        stmt,
        {"market_type": market_type, "ref_dates": ref_dates},
    ).fetchall()

    by_date: Dict[str, Dict[str, Tuple[Optional[int], Optional[int]]]] = {}
    for code, d, rs_val, rps20_val in rows:
        ds = str(d).strip()[:10]
        cs = str(code).strip()
        by_date.setdefault(ds, {})[cs] = (
            int(rs_val) if rs_val is not None else None,
            int(rps20_val) if rps20_val is not None else None,
        )
    return {lag: by_date.get(ref_d, {}) for lag, ref_d in lag_to_date.items()}


def run_rs_rating_precompute(
    *,
    trade_date: Optional[str] = None,
    codes: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    from backend_api.database import SessionLocal

    db = SessionLocal()
    t0 = time.time()
    try:
        date_s = resolve_trade_date(db, trade_date)
        candidates = list_candidate_codes(db, date_s, codes=codes)
        pool_size = len(candidates)
        logger.info(
            "RS Rating precompute start date=%s candidates=%s price_adjust=%s",
            date_s,
            pool_size,
            PRICE_ADJUST,
        )
        if pool_size == 0:
            return {
                "ok": True,
                "trade_date": date_s,
                "price_adjust": PRICE_ADJUST,
                "candidate_count": 0,
                "universe_size": 0,
                "coverage_ratio": 0.0,
                "publish_ratings": False,
                "saved": 0,
                "elapsed_sec": round(time.time() - t0, 2),
            }

        closes_map, amount_map, qfq_stats = build_qfq_close_and_amount_map(
            db,
            candidates,
            date_s,
            lookback_calendar_days=LOOKBACK_CALENDAR_DAYS,
            batch_size=PRELOAD_BATCH,
        )
        need_bars = max(RS_WINDOWS) + 1
        raw_rows: List[Dict[str, Any]] = []
        for code in candidates:
            series = closes_map.get(code) or []
            if len(series) < need_bars:
                continue
            computed = compute_rs_raw(series)
            if not computed:
                continue
            raw_rows.append({"code": code, **computed})

        universe_size = len(raw_rows)
        coverage = (universe_size / pool_size) if pool_size else 0.0
        publish = coverage_allows_publish(coverage, MARKET_TYPE)
        ranked = rank_cross_section(raw_rows, publish_ratings=publish)
        ranked_by_code: Dict[str, Dict[str, Any]] = {r["code"]: r for r in ranked}

        # 独立 RPS 宇宙与技术因子：有效前复权序列 >= 60 根的标的均可入围 rps_20/50
        all_rows: List[Dict[str, Any]] = []
        for code in candidates:
            series = closes_map.get(code) or []
            base = ranked_by_code.get(code)
            if base is None and len(series) < RPS_MIN_BARS_SHORT:
                continue
            row: Dict[str, Any] = (
                dict(base)
                if base is not None
                else {
                    "code": code,
                    "rs_raw": None,
                    "rs_rating": None,
                    "roc_63": None,
                    "roc_126": None,
                    "roc_189": None,
                    "roc_252": None,
                }
            )
            row["universe_size"] = universe_size
            row["coverage_ratio"] = coverage

            if len(series) >= RPS_MIN_BARS_SHORT:
                row["_roc_20"] = roc(series, 20)
                row["_roc_50"] = roc(series, 50)
            else:
                row["_roc_20"] = None
                row["_roc_50"] = None
            row["_roc_120"] = roc(series, 120) if len(series) >= RPS_MIN_BARS_120 else None

            row["bias_20"] = compute_bias(series, BIAS_WINDOW)
            row["drawdown_250"] = compute_drawdown(series, DRAWDOWN_WINDOW)
            row["avg_amount_20"] = compute_avg_amount(
                amount_map.get(code) or [],
                window=AVG_AMOUNT_WINDOW,
                min_valid_days=AVG_AMOUNT_MIN_DAYS,
            )
            all_rows.append(row)

        rank_rps_column(all_rows, roc_key="_roc_20", rps_key="rps_20", publish_ratings=publish)
        rank_rps_column(all_rows, roc_key="_roc_50", rps_key="rps_50", publish_ratings=publish)
        rank_rps_column(all_rows, roc_key="_roc_120", rps_key="rps_120", publish_ratings=publish)

        lagged_map = (
            load_lagged_ratings(db, date_s, market_type=MARKET_TYPE, lags=(5, 10))
            if publish
            else {}
        )
        apply_rs_deltas(all_rows, lagged_map, publish_ratings=publish, lags=(5, 10))

        saved = upsert_rs_ratings(db, all_rows, trade_date=date_s, market_type=MARKET_TYPE)
        summary = {
            "ok": True,
            "trade_date": date_s,
            "price_adjust": PRICE_ADJUST,
            "candidate_count": pool_size,
            "universe_size": universe_size,
            "rps20_universe_size": sum(1 for r in all_rows if r.get("_roc_20") is not None),
            "rps120_universe_size": sum(1 for r in all_rows if r.get("_roc_120") is not None),
            "coverage_ratio": round(coverage, 4),
            "publish_ratings": publish,
            "saved": saved,
            "qfq_stats": qfq_stats,
            "elapsed_sec": round(time.time() - t0, 2),
        }
        if not publish:
            logger.warning(
                "RS Rating coverage %.2f%% < %.0f%% — ratings not published",
                coverage * 100,
                coverage_threshold() * 100,
            )
        logger.info("RS Rating precompute done: %s", summary)
        return summary
    except Exception as e:
        db.rollback()
        logger.exception("RS Rating precompute failed: %s", e)
        return {"ok": False, "error": str(e)}
    finally:
        db.close()


def scheduled_rs_rating_cn():
    try:
        return run_rs_rating_precompute()
    except Exception as e:
        logger.exception("scheduled_rs_rating_cn failed: %s", e)
        return {"ok": False, "error": str(e)}
