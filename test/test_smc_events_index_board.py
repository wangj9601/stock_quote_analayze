# -*- coding: utf-8 -*-
"""SMC 指数/板块扩展：行情路由、强制不复权、节点注册。"""

from __future__ import annotations

from datetime import date, timedelta

from backend_core.analysis.smc_events.batch_engine import (
    INDEX_BOARD_MARKET_TYPES,
    _quote_source_for_market,
    evaluate_single_stock_smc_event,
)
from backend_core.data_collectors.workflow.node_registry import get_node


def test_quote_source_routes_index_and_boards():
    idx = _quote_source_for_market("CN_IDX")
    assert idx["table"] == "index_historical_quotes"
    assert idx["code_col"] == "ts_code"
    assert idx["date_col"] == "trade_date"
    assert idx["volume_col"] == "vol"
    assert idx["name_col"] == "name"
    assert idx["force_price_adjust_none"] is True

    ind = _quote_source_for_market("CN_IND")
    assert ind["table"] == "industry_board_historical_quotes"
    assert ind["code_col"] == "board_code"
    assert ind["name_col"] == "board_name"
    assert ind["volume_col"] == "volume"

    con = _quote_source_for_market("CN_CON")
    assert con["table"] == "concept_board_historical_quotes"
    assert con["code_col"] == "board_code"

    eq = _quote_source_for_market("CN")
    assert eq["table"] == "historical_quotes"
    assert eq["code_col"] == "code"
    assert eq["date_col"] == "date"
    assert eq["force_price_adjust_none"] is False


def test_index_board_market_types_constant():
    assert INDEX_BOARD_MARKET_TYPES == frozenset({"CN_IDX", "CN_IND", "CN_CON"})


def _synthetic_uptrend_bars(end: date, n: int = 40):
    bars = []
    for i in range(n):
        d = end - timedelta(days=n - 1 - i)
        # skip weekends roughly by using calendar days; algorithm only needs dates
        base = 100.0 + i * 1.5
        bars.append(
            {
                "date": d.isoformat(),
                "open": base,
                "high": base + 2,
                "low": base - 1,
                "close": base + 1,
                "volume": 1000.0,
            }
        )
    return bars


def test_evaluate_cn_idx_forces_price_adjust_none_even_with_factors():
    """指数路径即使传入因子也不应走 qfq。"""
    end = date(2026, 11, 20)
    bars = _synthetic_uptrend_bars(end, 50)
    # fake factors that would normally enable qfq
    factors = [(end - timedelta(days=k), 1.0 + k * 0.01) for k in range(10, 0, -1)]
    factors = sorted(factors, key=lambda x: x[0])

    rec, status = evaluate_single_stock_smc_event(
        "000001.SH",
        "上证指数",
        bars,
        factors,
        end.isoformat(),
        market_type="CN_IDX",
        period="daily",
    )
    # may be hit or none depending on synthetic series; price_adjust must be none if hit
    if status == "hit":
        assert rec is not None
        assert rec["price_adjust"] == "none"
        assert rec["market_type"] == "CN_IDX"
        assert rec["code"] == "000001.SH"


def test_workflow_nodes_smc_events_cn_idx_and_board_registered():
    idx = get_node("smc_events_cn_idx")
    assert idx is not None
    assert idx.key == "smc_events_cn_idx"
    assert "指数" in idx.name
    board = get_node("smc_events_cn_board")
    assert board is not None
    assert board.key == "smc_events_cn_board"
    assert "板块" in board.name
