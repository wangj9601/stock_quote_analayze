# -*- coding: utf-8 -*-
"""大盘环境与所属行业板块强弱上下文（只读本地库，失败优雅降级）。"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def _f(v: Any) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def _sma(vals: List[float], period: int) -> Optional[float]:
    if len(vals) < period or period <= 0:
        return None
    return sum(vals[-period:]) / float(period)


def _compute_index_regime(
    db: Session,
    *,
    market: str,
    asof: Optional[str] = None,
) -> Dict[str, Any]:
    """根据指数近 80 个交易日收盘价 vs MA20/MA60 判定大盘环境。"""
    is_hk = (market or "CN").upper() == "HK"
    try:
        if is_hk:
            sql = """
                SELECT date AS trade_date, close, name, code
                FROM hk_index_historical_quotes
                WHERE close IS NOT NULL
            """
            params: Dict[str, Any] = {}
            if asof:
                sql += " AND CAST(date AS VARCHAR(10)) <= :asof"
                params["asof"] = str(asof)[:10]
            sql += " ORDER BY date DESC LIMIT 80"
            rows = db.execute(text(sql), params).mappings().all()
            index_name = str(rows[0].get("name") or "恒生指数") if rows else "恒生指数"
        else:
            sql = """
                SELECT trade_date, close, name, ts_code
                FROM index_historical_quotes
                WHERE (ts_code = '000001.SH' OR code = '000001' OR code = 'sh000001')
                  AND close IS NOT NULL
            """
            params = {}
            if asof:
                sql += " AND CAST(trade_date AS VARCHAR(10)) <= :asof"
                params["asof"] = str(asof)[:10]
            sql += " ORDER BY trade_date DESC LIMIT 80"
            rows = db.execute(text(sql), params).mappings().all()
            index_name = str(rows[0].get("name") or "上证指数") if rows else "上证指数"
    except Exception as e:
        logger.debug("market_context index query failed: %s", e)
        try:
            db.rollback()
        except Exception:
            pass
        return {"ok": False, "regime": "unknown", "regime_label": "未知", "error": str(e)}

    closes = [_f(r.get("close")) for r in reversed(rows or [])]
    closes = [c for c in closes if c is not None and c > 0]
    if len(closes) < 20:
        return {
            "ok": False,
            "index_name": index_name,
            "regime": "unknown",
            "regime_label": "样本不足",
            "bars_used": len(closes),
        }

    last = closes[-1]
    ma20 = _sma(closes, 20)
    ma60 = _sma(closes, 60)
    chg_20d = (last / closes[-21] - 1.0) * 100.0 if len(closes) >= 21 and closes[-21] > 0 else None
    chg_5d = (last / closes[-6] - 1.0) * 100.0 if len(closes) >= 6 and closes[-6] > 0 else None

    if ma20 is not None and ma60 is not None:
        if last >= ma20 and ma20 >= ma60:
            regime, label = "bull", "偏多"
        elif last < ma20 and last < ma60:
            regime, label = "bear", "偏空"
        else:
            regime, label = "neutral", "震荡"
    elif ma20 is not None:
        if last >= ma20 * 1.005:
            regime, label = "bull", "偏多"
        elif last <= ma20 * 0.995:
            regime, label = "bear", "偏空"
        else:
            regime, label = "neutral", "震荡"
    else:
        regime, label = "neutral", "震荡"

    return {
        "ok": True,
        "index_name": index_name,
        "asof": str(rows[0].get("trade_date"))[:10] if rows else None,
        "close": round(last, 2),
        "ma20": round(ma20, 2) if ma20 is not None else None,
        "ma60": round(ma60, 2) if ma60 is not None else None,
        "chg_5d_pct": round(chg_5d, 2) if chg_5d is not None else None,
        "chg_20d_pct": round(chg_20d, 2) if chg_20d is not None else None,
        "regime": regime,
        "regime_label": label,
    }


def _compute_sector_context(
    db: Session,
    *,
    code: str,
    market: str,
    asof: Optional[str] = None,
) -> Dict[str, Any]:
    """查询个股所属行业板块的近 5/20 日涨跌与资金流强弱。"""
    if (market or "CN").upper() == "HK":
        return {"ok": False, "strength": "unknown", "strength_label": "港股暂不支持"}

    code_n = str(code or "").strip()
    try:
        board = db.execute(
            text(
                """
                SELECT board_code, board_name
                FROM industry_board_constituents
                WHERE stock_code = :code
                LIMIT 1
                """
            ),
            {"code": code_n},
        ).mappings().first()
    except Exception as e:
        logger.debug("market_context board lookup failed: %s", e)
        try:
            db.rollback()
        except Exception:
            pass
        return {"ok": False, "strength": "unknown", "strength_label": "板块查询失败"}

    if not board or not board.get("board_code"):
        return {"ok": False, "strength": "unknown", "strength_label": "未关联行业板块"}

    board_code = str(board["board_code"])
    board_name = str(board.get("board_name") or board_code)

    closes: List[float] = []
    try:
        sql = """
            SELECT date, close
            FROM industry_board_historical_quotes
            WHERE board_code = :bcode AND close IS NOT NULL
        """
        params: Dict[str, Any] = {"bcode": board_code}
        if asof:
            sql += " AND CAST(date AS VARCHAR(10)) <= :asof"
            params["asof"] = str(asof)[:10]
        sql += " ORDER BY date DESC LIMIT 30"
        b_rows = db.execute(text(sql), params).mappings().all()
        closes = [_f(r.get("close")) for r in reversed(b_rows or [])]
        closes = [c for c in closes if c is not None and c > 0]
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        closes = []

    main_net_5d: Optional[float] = None
    try:
        sql_ff = """
            SELECT main_net_inflow
            FROM board_fund_flow_daily
            WHERE board_code = :bcode AND board_kind = 'industry'
        """
        params_ff: Dict[str, Any] = {"bcode": board_code}
        if asof:
            sql_ff += " AND CAST(trade_date AS VARCHAR(10)) <= :asof"
            params_ff["asof"] = str(asof)[:10]
        sql_ff += " ORDER BY trade_date DESC LIMIT 5"
        ff_rows = db.execute(text(sql_ff), params_ff).mappings().all()
        vals = [_f(r.get("main_net_inflow")) for r in ff_rows or []]
        vals = [v for v in vals if v is not None]
        if vals:
            main_net_5d = sum(vals)
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        main_net_5d = None

    if not closes and main_net_5d is None:
        return {
            "ok": False,
            "board_code": board_code,
            "board_name": board_name,
            "strength": "unknown",
            "strength_label": "无板块行情",
        }

    chg_5d = (closes[-1] / closes[-6] - 1.0) * 100.0 if len(closes) >= 6 and closes[-6] > 0 else None
    chg_20d = (closes[-1] / closes[-21] - 1.0) * 100.0 if len(closes) >= 21 and closes[-21] > 0 else None
    ma20 = _sma(closes, 20)

    score = 0
    if chg_5d is not None:
        score += 1 if chg_5d > 1.0 else (-1 if chg_5d < -1.0 else 0)
    if chg_20d is not None:
        score += 1 if chg_20d > 3.0 else (-1 if chg_20d < -3.0 else 0)
    if ma20 is not None and closes:
        score += 1 if closes[-1] >= ma20 else -1
    if main_net_5d is not None:
        score += 1 if main_net_5d > 0 else (-1 if main_net_5d < 0 else 0)

    if score >= 2:
        strength, label = "strong", "强势"
    elif score <= -2:
        strength, label = "weak", "弱势"
    else:
        strength, label = "neutral", "中性"

    return {
        "ok": True,
        "board_code": board_code,
        "board_name": board_name,
        "chg_5d_pct": round(chg_5d, 2) if chg_5d is not None else None,
        "chg_20d_pct": round(chg_20d, 2) if chg_20d is not None else None,
        "main_net_5d": round(main_net_5d, 2) if main_net_5d is not None else None,
        "strength": strength,
        "strength_label": label,
    }


def compute_market_context(
    db: Session,
    *,
    code: str,
    market: str = "CN",
    asof: Optional[str] = None,
) -> Dict[str, Any]:
    """统一返回大盘环境 + 行业板块强弱上下文。"""
    index_ctx = _compute_index_regime(db, market=market, asof=asof)
    sector_ctx = _compute_sector_context(db, code=code, market=market, asof=asof)
    ok = bool(index_ctx.get("ok") or sector_ctx.get("ok"))
    return {
        "ok": ok,
        "data": {
            "market": (market or "CN").upper(),
            "index": index_ctx,
            "sector": sector_ctx,
        },
        "error": None if ok else "暂无大盘/板块环境数据",
    }
