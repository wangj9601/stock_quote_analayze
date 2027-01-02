# -*- coding: utf-8 -*-
"""A 股炸板池（stock_zt_pool_zbgc_em）与跌停池（stock_zt_pool_dtgc_em）日频采集器。

设计要点（对齐审查意见 I7）：
1. 明确区分“接口采集成功但当日确实 0 条（如强牛市 0 跌停）”与“接口异常失败”，通过 stock_zb_dt_pool_runs 留痕；
2. 原始东财“所属行业”仅作参考留存，板块归属统一通过成分股映射，不直接与同花顺行业名称硬匹配；
3. 幂等覆盖写入，支持指定 trade_date 补采。
"""

from __future__ import annotations

import logging
import math
import os
import sys
from datetime import date, datetime
from typing import Any, Dict, List, Optional

if os.getcwd() not in sys.path:
    sys.path.insert(0, os.getcwd())

from sqlalchemy import text

from backend_core.database.db import SessionLocal

logger = logging.getLogger(__name__)


def _sf(v: Any) -> Optional[float]:
    if v is None:
        return None
    try:
        f = float(v)
        return None if (math.isnan(f) or math.isinf(f)) else f
    except (TypeError, ValueError):
        return None


def _si(v: Any, default: int = 0) -> int:
    f = _sf(v)
    return int(f) if f is not None else default


def _norm_code(raw: Any) -> str:
    digits = "".join(ch for ch in str(raw or "") if ch.isdigit())
    return digits.zfill(6) if digits and len(digits) <= 6 else digits[-6:]


def ensure_zb_dt_tables(session) -> None:
    session.execute(text("""
        CREATE TABLE IF NOT EXISTS stock_zb_dt_pool_daily (
            trade_date DATE NOT NULL,
            pool_type VARCHAR(8) NOT NULL,
            code VARCHAR(20) NOT NULL,
            name VARCHAR(100) NOT NULL DEFAULT '',
            industry VARCHAR(100) NOT NULL DEFAULT '',
            close_price DOUBLE PRECISION,
            pct_chg DOUBLE PRECISION,
            amount DOUBLE PRECISION,
            zha_count INTEGER NOT NULL DEFAULT 0,
            limit_days INTEGER NOT NULL DEFAULT 0,
            seal_amount DOUBLE PRECISION,
            collected_source VARCHAR(32) NOT NULL DEFAULT 'em',
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (trade_date, pool_type, code)
        )
    """))
    session.execute(text("""
        CREATE TABLE IF NOT EXISTS stock_zb_dt_pool_runs (
            trade_date DATE NOT NULL,
            pool_type VARCHAR(8) NOT NULL,
            status VARCHAR(16) NOT NULL,
            row_count INTEGER NOT NULL DEFAULT 0,
            message TEXT,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (trade_date, pool_type)
        )
    """))
    session.commit()


def _record_run(session, trade_date_dash: str, pool_type: str, status: str, row_count: int, message: str = "") -> None:
    session.execute(text("""
        INSERT INTO stock_zb_dt_pool_runs (trade_date, pool_type, status, row_count, message, updated_at)
        VALUES (CAST(:d AS DATE), :pt, :st, :cnt, :msg, CURRENT_TIMESTAMP)
        ON CONFLICT (trade_date, pool_type) DO UPDATE SET
            status = EXCLUDED.status,
            row_count = EXCLUDED.row_count,
            message = EXCLUDED.message,
            updated_at = CURRENT_TIMESTAMP
    """), {"d": trade_date_dash, "pt": pool_type, "st": status, "cnt": row_count, "msg": message[:500]})


def _save_pool_rows(session, trade_date_dash: str, pool_type: str, rows: List[Dict[str, Any]]) -> int:
    # 先清理当日该池旧数据，保证幂等重跑无残留
    session.execute(text("""
        DELETE FROM stock_zb_dt_pool_daily
        WHERE trade_date = CAST(:d AS DATE) AND pool_type = :pt
    """), {"d": trade_date_dash, "pt": pool_type})

    if not rows:
        return 0

    sql = text("""
        INSERT INTO stock_zb_dt_pool_daily (
            trade_date, pool_type, code, name, industry,
            close_price, pct_chg, amount, zha_count, limit_days, seal_amount,
            collected_source, updated_at
        ) VALUES (
            CAST(:trade_date AS DATE), :pool_type, :code, :name, :industry,
            :close_price, :pct_chg, :amount, :zha_count, :limit_days, :seal_amount,
            'em', CURRENT_TIMESTAMP
        )
        ON CONFLICT (trade_date, pool_type, code) DO UPDATE SET
            name = EXCLUDED.name,
            industry = EXCLUDED.industry,
            close_price = EXCLUDED.close_price,
            pct_chg = EXCLUDED.pct_chg,
            amount = EXCLUDED.amount,
            zha_count = EXCLUDED.zha_count,
            limit_days = EXCLUDED.limit_days,
            seal_amount = EXCLUDED.seal_amount,
            updated_at = CURRENT_TIMESTAMP
    """)
    for r in rows:
        session.execute(sql, r)
    return len(rows)


def collect_zb_dt_pool_daily(trade_date: Optional[str] = None) -> Dict[str, Any]:
    """
    采集指定交易日（默认今日）的东财炸板股池（zb）与跌停股池（dt）。
    """
    import akshare as ak

    if trade_date:
        dt_dash = trade_date.strip()[:10]
    else:
        dt_dash = date.today().strftime("%Y-%m-%d")
    ymd = dt_dash.replace("-", "")

    session = SessionLocal()
    result: Dict[str, Any] = {"trade_date": dt_dash, "zb": {}, "dt": {}}
    try:
        ensure_zb_dt_tables(session)

        # 1. 炸板股池
        try:
            df_zb = ak.stock_zt_pool_zbgc_em(date=ymd)
            zb_rows: List[Dict[str, Any]] = []
            if df_zb is not None and not df_zb.empty:
                for rec in df_zb.to_dict(orient="records"):
                    code = _norm_code(rec.get("代码"))
                    if not code:
                        continue
                    zb_rows.append({
                        "trade_date": dt_dash, "pool_type": "zb", "code": code,
                        "name": str(rec.get("名称") or "").strip(),
                        "industry": str(rec.get("所属行业") or "").strip(),
                        "close_price": _sf(rec.get("最新价")),
                        "pct_chg": _sf(rec.get("涨跌幅")),
                        "amount": _sf(rec.get("成交额")),
                        "zha_count": _si(rec.get("炸板次数"), 1),
                        "limit_days": 0,
                        "seal_amount": None,
                    })
            cnt = _save_pool_rows(session, dt_dash, "zb", zb_rows)
            _record_run(session, dt_dash, "zb", "ok" if cnt > 0 else "empty_ok", cnt, "ak.stock_zt_pool_zbgc_em")
            session.commit()
            result["zb"] = {"ok": True, "count": cnt}
        except Exception as exc:
            session.rollback()
            logger.warning("炸板股池采集失败 date=%s: %s", dt_dash, exc)
            _record_run(session, dt_dash, "zb", "failed", 0, f"{type(exc).__name__}: {exc}")
            session.commit()
            result["zb"] = {"ok": False, "error": str(exc)}

        # 2. 跌停股池
        try:
            df_dt = ak.stock_zt_pool_dtgc_em(date=ymd)
            dt_rows: List[Dict[str, Any]] = []
            if df_dt is not None and not df_dt.empty:
                for rec in df_dt.to_dict(orient="records"):
                    code = _norm_code(rec.get("代码"))
                    if not code:
                        continue
                    dt_rows.append({
                        "trade_date": dt_dash, "pool_type": "dt", "code": code,
                        "name": str(rec.get("名称") or "").strip(),
                        "industry": str(rec.get("所属行业") or "").strip(),
                        "close_price": _sf(rec.get("最新价")),
                        "pct_chg": _sf(rec.get("涨跌幅")),
                        "amount": _sf(rec.get("成交额")),
                        "zha_count": _si(rec.get("开板次数"), 0),
                        "limit_days": _si(rec.get("连续跌停"), 1),
                        "seal_amount": _sf(rec.get("封单资金")),
                    })
            cnt = _save_pool_rows(session, dt_dash, "dt", dt_rows)
            _record_run(session, dt_dash, "dt", "ok" if cnt > 0 else "empty_ok", cnt, "ak.stock_zt_pool_dtgc_em")
            session.commit()
            result["dt"] = {"ok": True, "count": cnt}
        except Exception as exc:
            session.rollback()
            logger.warning("跌停股池采集失败 date=%s: %s", dt_dash, exc)
            _record_run(session, dt_dash, "dt", "failed", 0, f"{type(exc).__name__}: {exc}")
            session.commit()
            result["dt"] = {"ok": False, "error": str(exc)}

        result["success"] = bool(result["zb"].get("ok") or result["dt"].get("ok"))
        return result
    finally:
        session.close()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="采集东财炸板池与跌停池")
    parser.add_argument("--trade-date", default="", help="YYYY-MM-DD（默认今日）")
    args = parser.parse_args()
    print(collect_zb_dt_pool_daily(args.trade_date or None))
