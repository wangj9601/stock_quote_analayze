# -*- coding: utf-8 -*-
"""A 股龙虎榜与机构席位日频定时采集器（阶段 4-P0）。

对齐审查意见 I5：
1. 定时拉取 all（全量榜）与 hot_money（游资榜）并调用现有 persist_dragon_tiger 落库；
2. 若同花顺 Fuyao 不可用回退至东财导致 org_net_value 为空，自动补充调用
   ak.stock_lhb_jgmmtj_em 按股票代码汇总机构净买额并去重反填，确保机构合力特征可用；
3. 严禁使用 after_1d/2d/5d 事后收益字段进入任何选股或主线特征。
"""

from __future__ import annotations

import logging
import math
import os
import sys
from collections import defaultdict
from datetime import date
from typing import Any, Dict, Optional

if os.getcwd() not in sys.path:
    sys.path.insert(0, os.getcwd())

from sqlalchemy import text

from backend_api.stock.dragon_tiger import load_dragon_tiger, norm_code
from backend_api.stock.dragon_tiger_store import persist_dragon_tiger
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


def _backfill_em_org_net(trade_date_dash: str) -> int:
    """用东方财富机构买卖每日统计（stock_lhb_jgmmtj_em）补充当日机构净买额（去重汇总）。"""
    import akshare as ak

    ymd = trade_date_dash.replace("-", "")
    try:
        df = ak.stock_lhb_jgmmtj_em(start_date=ymd, end_date=ymd)
    except Exception as exc:
        logger.warning("stock_lhb_jgmmtj_em 拉取失败 date=%s: %s", trade_date_dash, exc)
        return 0
    if df is None or df.empty:
        return 0

    # 同一股票可能因单日/三日榜重复出现，按 code 取净买额均值或去重（优先保留单条最大绝对值避免重复累加）
    org_by_code: Dict[str, float] = {}
    for rec in df.to_dict(orient="records"):
        code = norm_code(rec.get("代码"))
        if not code:
            continue
        net = _sf(rec.get("机构买入净额"))
        if net is None:
            b = _sf(rec.get("机构买入总额")) or 0.0
            s = _sf(rec.get("机构卖出总额")) or 0.0
            net = b - s
        if code not in org_by_code or abs(net) > abs(org_by_code[code]):
            org_by_code[code] = net

    if not org_by_code:
        return 0

    session = SessionLocal()
    updated = 0
    try:
        for code, org_net in org_by_code.items():
            res = session.execute(text("""
                UPDATE dragon_tiger_stock
                SET org_net_value = :org_net
                WHERE trade_date = CAST(:d AS DATE)
                  AND board_type = 'all'
                  AND code = :code
                  AND org_net_value IS NULL
            """), {"org_net": org_net, "d": trade_date_dash, "code": code})
            updated += int(res.rowcount or 0)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
    return updated


def collect_dragon_tiger_daily(trade_date: Optional[str] = None) -> Dict[str, Any]:
    dt_dash = (trade_date or "").strip()[:10] or date.today().strftime("%Y-%m-%d")
    summary: Dict[str, Any] = {"trade_date": dt_dash, "all": {}, "hot_money": {}, "org_backfilled": 0}

    for bt in ("all", "hot_money"):
        out = load_dragon_tiger(bt, dt_dash)
        if out.get("success") and isinstance(out.get("data"), dict):
            data = out["data"]
            persist_dragon_tiger(data)
            summary[bt] = {
                "ok": True,
                "source": data.get("source"),
                "count": len(data.get("items") or []),
            }
        else:
            summary[bt] = {"ok": False, "message": out.get("message")}

    # 若 all 榜为东财兜底（缺少机构净额），自动补充机构席位净买额
    if summary["all"].get("ok") and summary["all"].get("source") != "fuyao":
        summary["org_backfilled"] = _backfill_em_org_net(dt_dash)

    summary["success"] = bool(summary["all"].get("ok"))
    return summary


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="定时采集龙虎榜与机构席位明细")
    parser.add_argument("--trade-date", default="", help="YYYY-MM-DD（默认今日）")
    args = parser.parse_args()
    print(collect_dragon_tiger_daily(args.trade_date or None))
