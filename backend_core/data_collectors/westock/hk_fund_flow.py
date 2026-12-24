# -*- coding: utf-8 -*-
"""基于 WeStockClient 的港股资金流小池子补充与按需兜底采集器。

定位：
- 全市场每日港股资金流仍由文件导入（hk_fund_flow_from_file.py）负责。
- 本模块仅用于：
  1. 自选股港股每日补充（受 WeStockClient.max_calls_per_run 熔断上限保护，默认 ≤50）。
  2. 单股详情页 / 策略候选股按需补采与兜底。
- 写入 stock_fund_flow_daily_hk 时标记 source='westock'，不覆盖已有 source='file' 记录。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

import pandas as pd
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend_core.data_collectors.westock import get_default_westock_client
from backend_core.database.db import SessionLocal

logger = logging.getLogger(__name__)

_PG_UPSERT_SQL = """
INSERT INTO stock_fund_flow_daily_hk (
    code, trade_date, name,
    inflow_amount, outflow_amount, net_amount,
    turnover_amount, change_percent, turnover_rate,
    current_price, outer_volume, inner_volume,
    source, created_at, updated_at
) VALUES (
    :code, :trade_date, :name,
    :inflow_amount, :outflow_amount, :net_amount,
    :turnover_amount, :change_percent, :turnover_rate,
    :current_price, :outer_volume, :inner_volume,
    :source, :created_at, :updated_at
)
ON CONFLICT (code, trade_date) DO UPDATE SET
    name = COALESCE(EXCLUDED.name, stock_fund_flow_daily_hk.name),
    inflow_amount = EXCLUDED.inflow_amount,
    outflow_amount = EXCLUDED.outflow_amount,
    net_amount = EXCLUDED.net_amount,
    current_price = COALESCE(EXCLUDED.current_price, stock_fund_flow_daily_hk.current_price),
    source = EXCLUDED.source,
    updated_at = EXCLUDED.updated_at
WHERE stock_fund_flow_daily_hk.source IS DISTINCT FROM 'file'
"""


def normalize_hk_code(code: Any) -> Optional[str]:
    """统一港股代码为 5 位数字字符串（如 HK00700 / 700 → 00700）。"""
    if code is None:
        return None
    s = str(code).strip()
    if not s:
        return None
    if "." in s:
        s = s.split(".", 1)[0].strip()
    low = s.lower()
    if low.startswith("hk"):
        s = s[2:].strip()
    if not s.isdigit():
        return None
    return s.zfill(5)


def _opt_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        if pd.isna(val):
            return None
    except (TypeError, ValueError):
        pass
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def map_hkfund_df_to_rows(
    code: str,
    df: pd.DataFrame,
    *,
    name: Optional[str] = None,
    now: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """将 WeStockClient.fetch_hkfund_df() 的结果映射为 stock_fund_flow_daily_hk 行。"""
    code_n = normalize_hk_code(code)
    if not code_n or df is None or df.empty:
        return []
    ts = now or datetime.now()
    rows: List[Dict[str, Any]] = []
    for raw in df.to_dict(orient="records"):
        td = str(raw.get("trade_date") or "").strip()[:10]
        if not td:
            continue
        main_in = _opt_float(raw.get("main_in"))
        retail_in = _opt_float(raw.get("retail_in"))
        main_out = _opt_float(raw.get("main_out"))
        retail_out = _opt_float(raw.get("retail_out"))
        main_net = _opt_float(raw.get("main_net_flow"))
        retail_net = _opt_float(raw.get("retail_net_flow"))
        total_net = _opt_float(raw.get("total_net_flow"))

        inflow = (
            (main_in or 0.0) + (retail_in or 0.0)
            if (main_in is not None or retail_in is not None)
            else None
        )
        outflow = (
            (main_out or 0.0) + (retail_out or 0.0)
            if (main_out is not None or retail_out is not None)
            else None
        )
        if total_net is not None:
            net_amount = total_net
        elif main_net is not None or retail_net is not None:
            net_amount = (main_net or 0.0) + (retail_net or 0.0)
        else:
            net_amount = None

        rows.append(
            {
                "code": code_n,
                "trade_date": td,
                "name": name,
                "inflow_amount": inflow,
                "outflow_amount": outflow,
                "net_amount": net_amount,
                "turnover_amount": None,
                "change_percent": None,
                "turnover_rate": None,
                "current_price": _opt_float(raw.get("close_price")),
                "outer_volume": None,
                "inner_volume": None,
                "source": "westock",
                "created_at": ts,
                "updated_at": ts,
            }
        )
    return rows


def upsert_hk_fund_flow_rows(db: Session, rows: Sequence[Dict[str, Any]]) -> int:
    """幂等写入 stock_fund_flow_daily_hk；已有 source='file' 的行不会被覆盖。"""
    if not rows:
        return 0
    bind = db.get_bind()
    dialect = getattr(getattr(bind, "dialect", None), "name", "") or ""
    if dialect == "postgresql":
        db.execute(text(_PG_UPSERT_SQL), list(rows))
        return len(rows)

    written = 0
    for r in rows:
        existing = db.execute(
            text(
                """
                SELECT source FROM stock_fund_flow_daily_hk
                WHERE code = :code AND trade_date = :trade_date
                LIMIT 1
                """
            ),
            {"code": r["code"], "trade_date": r["trade_date"]},
        ).fetchone()
        if existing and str(existing[0] or "").strip().lower() == "file":
            continue
        if existing:
            db.execute(
                text(
                    """
                    UPDATE stock_fund_flow_daily_hk
                    SET name = COALESCE(:name, name),
                        inflow_amount = :inflow_amount,
                        outflow_amount = :outflow_amount,
                        net_amount = :net_amount,
                        current_price = COALESCE(:current_price, current_price),
                        source = :source,
                        updated_at = :updated_at
                    WHERE code = :code AND trade_date = :trade_date
                    """
                ),
                r,
            )
        else:
            db.execute(
                text(
                    """
                    INSERT INTO stock_fund_flow_daily_hk (
                        code, trade_date, name,
                        inflow_amount, outflow_amount, net_amount,
                        turnover_amount, change_percent, turnover_rate,
                        current_price, outer_volume, inner_volume,
                        source, created_at, updated_at
                    ) VALUES (
                        :code, :trade_date, :name,
                        :inflow_amount, :outflow_amount, :net_amount,
                        :turnover_amount, :change_percent, :turnover_rate,
                        :current_price, :outer_volume, :inner_volume,
                        :source, :created_at, :updated_at
                    )
                    """
                ),
                r,
            )
        written += 1
    return written


def _lookup_hk_names(db: Session, codes: Sequence[str]) -> Dict[str, str]:
    if not codes:
        return {}
    names: Dict[str, str] = {}
    try:
        rows = db.execute(
            text(
                """
                SELECT code, name FROM stock_basic_info_hk
                WHERE code = ANY(:codes)
                """
            ),
            {"codes": list(codes)},
        ).fetchall()
        for c, n in rows:
            if c and n:
                names[str(c)] = str(n)
    except Exception:
        # SQLite 或无数组参数支持时跳过批量名称查询
        pass
    return names


def list_watchlist_hk_codes(db: Session, limit: Optional[int] = None) -> List[str]:
    """查询自选股中的港股代码（去重，按代码排序）。"""
    rows = db.execute(
        text(
            """
            SELECT DISTINCT w.stock_code
            FROM watchlist w
            INNER JOIN stock_basic_info_hk h ON h.code = w.stock_code
            ORDER BY w.stock_code
            """
        )
    ).fetchall()
    codes = []
    seen = set()
    for (raw_code,) in rows:
        c = normalize_hk_code(raw_code)
        if c and c not in seen:
            seen.add(c)
            codes.append(c)
            if limit and len(codes) >= limit:
                break
    return codes


def collect_westock_hk_fund_flow_for_codes(
    codes: Sequence[str],
    trade_date: Optional[str] = None,
    *,
    db: Optional[Session] = None,
    reset_quota: bool = False,
) -> Dict[str, Any]:
    """
    批量按指定港股列表使用 WeStockClient.fetch_hkfund_df 采集并写入 stock_fund_flow_daily_hk。
    受 WeStockClient.max_calls_per_run 熔断上限保护。
    """
    client = get_default_westock_client()
    if not client.enabled:
        return {
            "success": False,
            "source": "westock",
            "upserted": 0,
            "total_codes": 0,
            "error": "westock 兜底数据源已禁用",
        }
    if reset_quota:
        client.reset_call_count()

    norm_codes = []
    seen = set()
    for raw in codes:
        c = normalize_hk_code(raw)
        if c and c not in seen:
            seen.add(c)
            norm_codes.append(c)

    if not norm_codes:
        return {
            "success": True,
            "source": "westock",
            "upserted": 0,
            "total_codes": 0,
            "message": "无有效港股代码",
        }

    own_session = db is None
    session = db or SessionLocal()
    errors: List[str] = []
    all_rows: List[Dict[str, Any]] = []
    try:
        name_map = _lookup_hk_names(session, norm_codes)
        for code in norm_codes:
            try:
                df = client.fetch_hkfund_df(code, date=trade_date)
                if df is None or df.empty:
                    errors.append(f"{code}: empty")
                    continue
                all_rows.extend(map_hkfund_df_to_rows(code, df, name=name_map.get(code)))
            except Exception as exc:
                errors.append(f"{code}: {exc}")
                logger.warning("westock hkfund 采集 %s 失败: %s", code, exc)

        upserted = upsert_hk_fund_flow_rows(session, all_rows)
        if own_session:
            session.commit()
        return {
            "success": bool(upserted > 0 or not errors),
            "source": "westock",
            "trade_date": trade_date or (all_rows[0]["trade_date"] if all_rows else None),
            "total_codes": len(norm_codes),
            "upserted": upserted,
            "errors": errors or None,
        }
    except Exception as exc:
        if own_session:
            session.rollback()
        logger.exception("westock hkfund 落库失败: %s", exc)
        return {
            "success": False,
            "source": "westock",
            "total_codes": len(norm_codes),
            "upserted": 0,
            "error": str(exc),
        }
    finally:
        if own_session:
            session.close()


def collect_westock_watchlist_hk_fund_flow(
    trade_date: Optional[str] = None,
    *,
    limit: Optional[int] = None,
) -> Dict[str, Any]:
    """
    自选股港股资金流每日补充：从 watchlist 筛出港股，截断到熔断配额以内后调用 westock hkfund。
    """
    client = get_default_westock_client()
    max_cap = client.max_calls_per_run if client.max_calls_per_run > 0 else 50
    effective_limit = min(int(limit), max_cap) if limit and limit > 0 else max_cap

    session = SessionLocal()
    try:
        codes = list_watchlist_hk_codes(session, limit=effective_limit)
        if not codes:
            return {
                "success": True,
                "source": "westock",
                "total_codes": 0,
                "upserted": 0,
                "message": "自选股中无港股标的",
            }
        result = collect_westock_hk_fund_flow_for_codes(
            codes,
            trade_date=trade_date,
            db=session,
            reset_quota=True,
        )
        session.commit()
        return result
    except Exception as exc:
        session.rollback()
        logger.exception("自选股港股资金流(westock)补充失败: %s", exc)
        return {
            "success": False,
            "source": "westock",
            "total_codes": 0,
            "upserted": 0,
            "error": str(exc),
        }
    finally:
        session.close()


def ensure_hk_fund_flow_for_code(
    db: Session,
    code: str,
    trade_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    单股详情页 / 策略候选股按需补采与兜底：
    - 若指定 trade_date 且表中已有记录，直接跳过（不消耗配额）。
    - 否则调用一次 WeStockClient.fetch_hkfund_df 补写 stock_fund_flow_daily_hk。
    """
    code_n = normalize_hk_code(code)
    if not code_n:
        return {"success": False, "skipped": False, "upserted": 0, "error": "invalid hk code"}

    if trade_date:
        td_norm = str(trade_date).strip()[:10]
        exists_row = db.execute(
            text(
                """
                SELECT 1 FROM stock_fund_flow_daily_hk
                WHERE code = :code AND trade_date = :trade_date
                LIMIT 1
                """
            ),
            {"code": code_n, "trade_date": td_norm},
        ).fetchone()
        if exists_row is not None:
            return {"success": True, "skipped": True, "upserted": 0, "code": code_n}

    client = get_default_westock_client()
    if not client.enabled:
        return {"success": False, "skipped": True, "upserted": 0, "error": "westock disabled"}

    try:
        df = client.fetch_hkfund_df(code_n, date=trade_date)
        if df is None or df.empty:
            return {"success": False, "skipped": False, "upserted": 0, "code": code_n, "error": "empty"}
        name_map = _lookup_hk_names(db, [code_n])
        rows = map_hkfund_df_to_rows(code_n, df, name=name_map.get(code_n))
        upserted = upsert_hk_fund_flow_rows(db, rows)
        if upserted > 0:
            db.commit()
        return {"success": True, "skipped": False, "upserted": upserted, "code": code_n}
    except Exception as exc:
        try:
            db.rollback()
        except Exception:
            pass
        logger.warning("单股按需补采港股资金流 %s 失败: %s", code_n, exc)
        return {"success": False, "skipped": False, "upserted": 0, "code": code_n, "error": str(exc)}
