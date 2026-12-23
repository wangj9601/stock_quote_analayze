# -*- coding: utf-8 -*-
"""复盘事件日历与外部变量采集器（AkShare）。

覆盖已实测可用的数据源：
- 限售解禁：ak.stock_restricted_release_detail_em -> market_event_restricted_release
- 新股 IPO：ak.stock_new_ipo_cninfo -> market_event_ipo
- 外汇现货：ak.fx_spot_quote -> market_external_snapshot (category='fx')
- 全球期货：ak.futures_global_spot_em（可选，耗时较长）-> market_external_snapshot (category='futures')
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

import akshare as ak
import pandas as pd
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend_core.database.db import SessionLocal

logger = logging.getLogger(__name__)

_EVENTS_TABLES_READY = False

_FUTURES_KEYWORDS = (
    "A50",
    "富时中国",
    "黄金",
    "白银",
    "原油",
    "布伦特",
    "WTI",
    "伦铜",
    "美铜",
    "纳斯达克",
    "纳指",
    "标普",
    "道琼斯",
    "恒生",
    "美元指数",
)


def _norm_date(val: Any) -> Optional[str]:
    if val is None:
        return None
    try:
        if pd.isna(val):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(val, (datetime, date)):
        return val.strftime("%Y-%m-%d")
    s = str(val).strip()
    if not s or s.lower() in ("nat", "nan", "none", "-", "--"):
        return None
    s = s.replace("/", "-")
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return s[:10]


def _f(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        if pd.isna(val):
            return None
    except (TypeError, ValueError):
        pass
    try:
        x = float(val)
        return None if x != x else x
    except (TypeError, ValueError):
        return None


def _norm_code(val: Any) -> str:
    s = str(val or "").strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return s.zfill(6) if s.isdigit() and len(s) <= 6 else s


def ensure_events_tables(db: Session, force: bool = False) -> None:
    """幂等创建事件日历与外部变量快照表。"""
    global _EVENTS_TABLES_READY
    if _EVENTS_TABLES_READY and not force:
        return
    db.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS market_event_restricted_release (
                release_date        VARCHAR(10) NOT NULL,
                code                VARCHAR(16) NOT NULL,
                name                VARCHAR(64),
                share_type          VARCHAR(128),
                release_shares      DOUBLE PRECISION,
                actual_shares       DOUBLE PRECISION,
                actual_value_yuan   DOUBLE PRECISION,
                float_ratio_pct     DOUBLE PRECISION,
                prev_close          DOUBLE PRECISION,
                pre_20d_pct         DOUBLE PRECISION,
                updated_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (release_date, code)
            )
            """
        )
    )
    db.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS market_event_ipo (
                code                VARCHAR(16) PRIMARY KEY,
                name                VARCHAR(64),
                apply_date          VARCHAR(10),
                listing_date        VARCHAR(10),
                pay_date            VARCHAR(10),
                issue_price         DOUBLE PRECISION,
                issue_pe            DOUBLE PRECISION,
                total_issue_wan     DOUBLE PRECISION,
                win_rate            DOUBLE PRECISION,
                updated_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
    )
    db.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS market_external_snapshot (
                trade_date          VARCHAR(10) NOT NULL,
                category            VARCHAR(16) NOT NULL,
                symbol              VARCHAR(48) NOT NULL,
                name                VARCHAR(64),
                price               DOUBLE PRECISION,
                change_pct          DOUBLE PRECISION,
                bid_price           DOUBLE PRECISION,
                ask_price           DOUBLE PRECISION,
                source              VARCHAR(32),
                updated_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (trade_date, category, symbol)
            )
            """
        )
    )
    db.commit()
    _EVENTS_TABLES_READY = True


def collect_restricted_release(
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    db: Optional[Session] = None,
) -> Dict[str, Any]:
    """采集限售解禁明细。"""
    today = date.today()
    s = (start_date or today.strftime("%Y-%m-%d")).replace("-", "")[:8]
    e = (end_date or (today + timedelta(days=30)).strftime("%Y-%m-%d")).replace("-", "")[:8]

    own = db is None
    if own:
        db = SessionLocal()
    assert db is not None
    try:
        ensure_events_tables(db)
        df = ak.stock_restricted_release_detail_em(start_date=s, end_date=e)
        if df is None or df.empty:
            return {"success": True, "count": 0, "start_date": s, "end_date": e}
        stmt = text(
            """
            INSERT INTO market_event_restricted_release (
                release_date, code, name, share_type, release_shares,
                actual_shares, actual_value_yuan, float_ratio_pct,
                prev_close, pre_20d_pct, updated_at
            ) VALUES (
                :release_date, :code, :name, :share_type, :release_shares,
                :actual_shares, :actual_value_yuan, :float_ratio_pct,
                :prev_close, :pre_20d_pct, CURRENT_TIMESTAMP
            )
            ON CONFLICT (release_date, code) DO UPDATE SET
                name              = EXCLUDED.name,
                share_type        = EXCLUDED.share_type,
                release_shares    = EXCLUDED.release_shares,
                actual_shares     = EXCLUDED.actual_shares,
                actual_value_yuan = EXCLUDED.actual_value_yuan,
                float_ratio_pct   = EXCLUDED.float_ratio_pct,
                prev_close        = EXCLUDED.prev_close,
                pre_20d_pct       = EXCLUDED.pre_20d_pct,
                updated_at        = CURRENT_TIMESTAMP
            """
        )
        saved = 0
        for _, row in df.iterrows():
            rd = _norm_date(row.get("解禁时间"))
            code = _norm_code(row.get("股票代码"))
            if not rd or not code:
                continue
            db.execute(
                stmt,
                {
                    "release_date": rd,
                    "code": code,
                    "name": str(row.get("股票简称") or code)[:64],
                    "share_type": str(row.get("限售股类型") or "")[:128],
                    "release_shares": _f(row.get("解禁数量")),
                    "actual_shares": _f(row.get("实际解禁数量")),
                    "actual_value_yuan": _f(row.get("实际解禁市值")),
                    "float_ratio_pct": _f(row.get("占解禁前流通市值比例")),
                    "prev_close": _f(row.get("解禁前一交易日收盘价")),
                    "pre_20d_pct": _f(row.get("解禁前20日涨跌幅")),
                },
            )
            saved += 1
        db.commit()
        return {"success": True, "count": saved, "start_date": s, "end_date": e}
    except Exception as exc:
        logger.exception("采集限售解禁失败: %s", exc)
        db.rollback()
        return {"success": False, "error": str(exc), "count": 0}
    finally:
        if own:
            db.close()


def collect_ipo_calendar(db: Optional[Session] = None) -> Dict[str, Any]:
    """采集巨潮新股 IPO 日历。"""
    own = db is None
    if own:
        db = SessionLocal()
    assert db is not None
    try:
        ensure_events_tables(db)
        df = ak.stock_new_ipo_cninfo()
        if df is None or df.empty:
            return {"success": True, "count": 0}
        stmt = text(
            """
            INSERT INTO market_event_ipo (
                code, name, apply_date, listing_date, pay_date,
                issue_price, issue_pe, total_issue_wan, win_rate, updated_at
            ) VALUES (
                :code, :name, :apply_date, :listing_date, :pay_date,
                :issue_price, :issue_pe, :total_issue_wan, :win_rate, CURRENT_TIMESTAMP
            )
            ON CONFLICT (code) DO UPDATE SET
                name            = EXCLUDED.name,
                apply_date      = EXCLUDED.apply_date,
                listing_date    = EXCLUDED.listing_date,
                pay_date        = EXCLUDED.pay_date,
                issue_price     = EXCLUDED.issue_price,
                issue_pe        = EXCLUDED.issue_pe,
                total_issue_wan = EXCLUDED.total_issue_wan,
                win_rate        = EXCLUDED.win_rate,
                updated_at      = CURRENT_TIMESTAMP
            """
        )
        saved = 0
        for _, row in df.iterrows():
            # 注意巨潮返回字段存在“证劵代码”拼写
            code = _norm_code(row.get("证劵代码") or row.get("证券代码"))
            if not code:
                continue
            db.execute(
                stmt,
                {
                    "code": code,
                    "name": str(row.get("证券简称") or code)[:64],
                    "apply_date": _norm_date(row.get("申购日期")),
                    "listing_date": _norm_date(row.get("上市日期")),
                    "pay_date": _norm_date(row.get("中签缴款日")),
                    "issue_price": _f(row.get("发行价")),
                    "issue_pe": _f(row.get("发行市盈率")),
                    "total_issue_wan": _f(row.get("总发行数量")),
                    "win_rate": _f(row.get("上网发行中签率")),
                },
            )
            saved += 1
        db.commit()
        return {"success": True, "count": saved}
    except Exception as exc:
        logger.exception("采集 IPO 日历失败: %s", exc)
        db.rollback()
        return {"success": False, "error": str(exc), "count": 0}
    finally:
        if own:
            db.close()


def collect_fx_snapshot(
    trade_date: Optional[str] = None,
    db: Optional[Session] = None,
) -> Dict[str, Any]:
    """采集外汇现货快照（关注 USD/CNY 等主要货币对）。"""
    d = _norm_date(trade_date) or datetime.now().strftime("%Y-%m-%d")
    own = db is None
    if own:
        db = SessionLocal()
    assert db is not None
    try:
        ensure_events_tables(db)
        df = ak.fx_spot_quote()
        if df is None or df.empty:
            return {"success": True, "count": 0, "trade_date": d}
        stmt = text(
            """
            INSERT INTO market_external_snapshot (
                trade_date, category, symbol, name, price, change_pct,
                bid_price, ask_price, source, updated_at
            ) VALUES (
                :trade_date, 'fx', :symbol, :name, :price, NULL,
                :bid_price, :ask_price, 'ak_fx_spot', CURRENT_TIMESTAMP
            )
            ON CONFLICT (trade_date, category, symbol) DO UPDATE SET
                name       = EXCLUDED.name,
                price      = EXCLUDED.price,
                bid_price  = EXCLUDED.bid_price,
                ask_price  = EXCLUDED.ask_price,
                updated_at = CURRENT_TIMESTAMP
            """
        )
        saved = 0
        for _, row in df.iterrows():
            pair = str(row.get("货币对") or "").strip()
            if not pair:
                continue
            bid = _f(row.get("买报价"))
            ask = _f(row.get("卖报价"))
            mid = round((bid + ask) / 2.0, 5) if (bid is not None and ask is not None) else (bid or ask)
            db.execute(
                stmt,
                {
                    "trade_date": d,
                    "symbol": pair[:48],
                    "name": pair[:64],
                    "price": mid,
                    "bid_price": bid,
                    "ask_price": ask,
                },
            )
            saved += 1
        db.commit()
        return {"success": True, "count": saved, "trade_date": d}
    except Exception as exc:
        logger.exception("采集外汇快照失败: %s", exc)
        db.rollback()
        return {"success": False, "error": str(exc), "count": 0}
    finally:
        if own:
            db.close()


def collect_global_futures_snapshot(
    trade_date: Optional[str] = None,
    db: Optional[Session] = None,
) -> Dict[str, Any]:
    """采集全球期货快照（仅保留 A50/黄金/原油/铜/主要股指等关键品种）。"""
    d = _norm_date(trade_date) or datetime.now().strftime("%Y-%m-%d")
    own = db is None
    if own:
        db = SessionLocal()
    assert db is not None
    try:
        ensure_events_tables(db)
        df = ak.futures_global_spot_em()
        if df is None or df.empty:
            return {"success": True, "count": 0, "trade_date": d}
        stmt = text(
            """
            INSERT INTO market_external_snapshot (
                trade_date, category, symbol, name, price, change_pct,
                bid_price, ask_price, source, updated_at
            ) VALUES (
                :trade_date, 'futures', :symbol, :name, :price, :change_pct,
                NULL, NULL, 'ak_futures_global', CURRENT_TIMESTAMP
            )
            ON CONFLICT (trade_date, category, symbol) DO UPDATE SET
                name       = EXCLUDED.name,
                price      = EXCLUDED.price,
                change_pct = EXCLUDED.change_pct,
                updated_at = CURRENT_TIMESTAMP
            """
        )
        saved = 0
        for _, row in df.iterrows():
            name = str(row.get("名称") or "").strip()
            code = str(row.get("代码") or "").strip()
            if not name or not code:
                continue
            if not any(kw.lower() in name.lower() or kw.lower() in code.lower() for kw in _FUTURES_KEYWORDS):
                continue
            price = _f(row.get("最新价"))
            if price is None:
                continue
            db.execute(
                stmt,
                {
                    "trade_date": d,
                    "symbol": code[:48],
                    "name": name[:64],
                    "price": price,
                    "change_pct": _f(row.get("涨跌幅")),
                },
            )
            saved += 1
        db.commit()
        return {"success": True, "count": saved, "trade_date": d}
    except Exception as exc:
        logger.exception("采集全球期货快照失败: %s", exc)
        db.rollback()
        return {"success": False, "error": str(exc), "count": 0}
    finally:
        if own:
            db.close()


def collect_all_review_events(
    trade_date: Optional[str] = None,
    include_futures: bool = False,
) -> Dict[str, Any]:
    """一键采集复盘事件日历与外部变量。"""
    d = _norm_date(trade_date) or datetime.now().strftime("%Y-%m-%d")
    start = d
    end = (datetime.strptime(d, "%Y-%m-%d").date() + timedelta(days=30)).strftime("%Y-%m-%d")
    db = SessionLocal()
    try:
        ensure_events_tables(db)
        out: Dict[str, Any] = {
            "trade_date": d,
            "restricted_release": collect_restricted_release(start, end, db=db),
            "ipo": collect_ipo_calendar(db=db),
            "fx": collect_fx_snapshot(d, db=db),
        }
        if include_futures:
            out["futures"] = collect_global_futures_snapshot(d, db=db)
        return out
    finally:
        db.close()
