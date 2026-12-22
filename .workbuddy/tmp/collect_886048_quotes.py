# -*- coding: utf-8 -*-
"""阿里云：回补同花顺概念 886048 英伟达概念约 4 年日 K（含 SMC 日线回看缓冲）。"""
import json
import sys

sys.path.insert(0, "/opt/stock_quote/current")

from backend_core.data_collectors.akshare.board_historical_ths import (
    BoardHistoricalThsCollector,
)

result = BoardHistoricalThsCollector().collect(
    mode="backfill",
    years_back=4,
    board_kinds=["concept"],
    board_codes=["886048"],
)
summary = {
    k: result.get(k)
    for k in (
        "success",
        "mode",
        "start_date",
        "end_date",
        "boards_ok",
        "boards_failed",
        "rows",
        "details",
    )
}
print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
raise SystemExit(0 if result.get("success") else 1)
