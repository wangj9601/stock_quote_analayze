# -*- coding: utf-8 -*-
"""
Batch 5：沪深港通（北向）现行披露口径采集器（严格遵循 2024-08-19 后交易所规则）。

说明：
- 沪深交易所自 2024-08-19 起停止公开北向日度净买入/净卖出及日度个股持股变动；
- 本模块仅采集仍在公开披露的：日度成交总额、成交笔数、前十大活跃成交证券名单（以及季度末后第5个交易日公布的季度持股数据）；
- 所有输出均携带 `disclosure_note` 标明现行口径，绝不虚构日度净流入。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

NORTHBOUND_DISCLOSURE_NOTE = (
    "沪深交易所自2024-08-19起停止公开北向日度净流入及日度个股持股，"
    "本数据为现行公开的沪深股通日度成交总额/成交笔数与前十大活跃成交股口径。"
)


def normalize_northbound_turnover_rows(raw_rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """标准化现行公开的北向日度成交总额与成交笔数记录（绝不含虚构净流入字段）。"""
    normalized: List[Dict[str, Any]] = []
    for row in raw_rows or []:
        trade_date = str(
            row.get("trade_date") or row.get("日期") or row.get("date") or ""
        ).strip()[:10]
        if not trade_date:
            continue
        channel = str(row.get("channel") or row.get("通道") or "northbound").strip()

        def _num(keys) -> Optional[float]:
            for k in keys:
                v = row.get(k)
                if v is not None and v != "":
                    try:
                        return float(v)
                    except (TypeError, ValueError):
                        continue
            return None

        turnover = _num(("turnover", "成交总额", "总成交额", "buy_sell_turnover"))
        trade_count = _num(("trade_count", "成交笔数", "总成交笔数"))
        normalized.append(
            {
                "trade_date": trade_date,
                "channel": channel,
                "turnover": turnover,
                "trade_count": int(trade_count) if trade_count is not None else None,
                "disclosure_note": NORTHBOUND_DISCLOSURE_NOTE,
            }
        )
    return normalized


def fetch_northbound_daily_turnover(limit: int = 20) -> Dict[str, Any]:
    """通过 AkShare 拉取现行公开的沪深股通日度成交概况（无网络/源变更时安全降级）。"""
    try:
        import akshare as ak
    except ImportError:
        return {
            "success": False,
            "data": [],
            "disclosure_note": NORTHBOUND_DISCLOSURE_NOTE,
            "error": "akshare 未安装",
        }

    try:
        fn = getattr(ak, "stock_hsgt_hist_em", None)
        if fn is None:
            return {
                "success": False,
                "data": [],
                "disclosure_note": NORTHBOUND_DISCLOSURE_NOTE,
                "error": "当前 akshare 版本缺少 stock_hsgt_hist_em 接口",
            }
        df = fn(symbol="北向资金")
        if df is None or df.empty:
            return {"success": True, "data": [], "disclosure_note": NORTHBOUND_DISCLOSURE_NOTE}
        tail = df.tail(max(1, int(limit))).to_dict(orient="records")
        rows = normalize_northbound_turnover_rows(tail)
        return {
            "success": True,
            "data": rows,
            "disclosure_note": NORTHBOUND_DISCLOSURE_NOTE,
        }
    except Exception as exc:
        logger.warning("拉取北向现行口径成交数据失败: %s", exc)
        return {
            "success": False,
            "data": [],
            "disclosure_note": NORTHBOUND_DISCLOSURE_NOTE,
            "error": str(exc),
        }
