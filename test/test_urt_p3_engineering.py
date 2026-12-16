# -*- coding: utf-8 -*-
"""URT P2 默认固化（实时选股接入）与 P3 工程提效（组合指标 + 批量预取）单元测试。"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from backend_core.strategies.urt.backtest_runner import (
    _compute_portfolio_metrics,
    _lookup_prefetched_smc_invalidation,
    _slice_future_bars,
)
from backend_core.strategies.urt.config import URTConfigManager
from backend_core.strategies.urt.signal_detector import build_buy_logic, evaluate_buy_signal
from backend_core.strategies.urt.strategy_engine import URTStrategyEngine


def test_p2_defaults_enabled_in_config():
    cfg = URTConfigManager().load_file_config()
    assert cfg["structure_rr_score_cap_enabled"] is True
    assert cfg["exclude_structure_rr_ge"] == 4.0
    assert cfg["market_regime_filter_enabled"] is True
    assert cfg["market_regime_index_code"] == "000300"
    assert cfg["market_regime_ma_period"] == 20
    assert cfg["backtest_max_concurrent_positions"] == 5


def test_realtime_market_regime_gate_blocks_weak_day():
    cfg = URTConfigManager().load_file_config()
    # require_pass=True 且 market_regime_ok=False 应直接返回 None
    assert evaluate_buy_signal([], cfg, require_pass=True, market_regime_ok=False) is None

    # build_buy_logic 展示超高 RR 闸与大盘趋势滤网
    detail = {
        "close": 10.5,
        "ma20": 10.0,
        "above_ma20": True,
        "yang_count_4": 3,
        "yang_count_5": 4,
        "volume_multiple": 3.5,
        "turnover_rate": 5.0,
        "yang_medium_ok": True,
        "ma_bull_ok": True,
        "score": 80.0,
        "structure_rr": 4.5,
        "rr_high_gate_ok": False,
        "market_regime_gate_ok": False,
    }
    logic = build_buy_logic(detail, cfg)
    ids = [s["id"] for s in logic["steps"]]
    assert "rr_high_gate" in ids
    assert "market_regime_gate" in ids
    assert logic["buy_signal"] is False


def test_strategy_engine_skips_scan_when_regime_is_bearish():
    cfg = URTConfigManager().load_file_config()
    loader = MagicMock()
    loader.fetch_market_regime_map.return_value = {"2026-10-15": False}
    engine = URTStrategyEngine(loader, cfg)
    res = engine.screen_universe([("000001", "平安银行")], as_of_end_date="2026-10-15", require_pass=True)
    assert res == []
    loader.fetch_historical_desc_batch.assert_not_called()


def test_compute_portfolio_metrics_slot_book():
    details = [
        {"code": "000001", "entry_date": "2026-07-01", "exit_date": "2026-07-05", "pnl_pct": 10.0, "score": 85},
        {"code": "000002", "entry_date": "2026-07-01", "exit_date": "2026-07-05", "pnl_pct": -10.0, "score": 80},
        {"code": "000003", "entry_date": "2026-07-02", "exit_date": "2026-07-06", "pnl_pct": 20.0, "score": 75},
    ]
    # 并发上限=2：前两笔占满 2 槽，第 3 笔在 07-02 被跳过
    pm = _compute_portfolio_metrics(details, max_concurrent_positions=2)
    assert pm["max_concurrent_positions"] == 2
    assert pm["taken_trades"] == 2
    assert pm["skipped_trades"] == 1
    assert pm["cumulative_return_pct"] == pytest.approx(0.0, abs=1e-2)
    # 两笔同日平仓（+10% 与 -10% 对冲），合并结算后不应出现虚假回撤
    assert pm["max_drawdown_pct"] == pytest.approx(0.0, abs=1e-2)
    assert len(pm["equity_curve"]) == 1


def test_prefetched_slice_and_smc_lookup():
    bars = [
        {"date": "2026-07-01", "open": 10.0, "high": 10.5, "low": 9.8, "close": 10.2},
        {"date": "2026-07-02", "open": 10.2, "high": 10.8, "low": 10.1, "close": 10.6},
        {"date": "2026-07-03", "open": 10.6, "high": 11.0, "low": 10.5, "close": 10.9},
    ]
    prefetched = {"000001": ([b["date"] for b in bars], bars)}
    sliced = _slice_future_bars(prefetched, "000001", "2026-07-01", 2)
    assert sliced is not None and len(sliced) == 2
    assert sliced[0]["date"] == "2026-07-02"
    assert _slice_future_bars(prefetched, "000002", "2026-07-01", 2) is None

    smc_evs = [
        {"date": "2026-06-28", "event_key": "bos_bullish", "level": 10.0, "ob_dir": "bullish", "ob_low": 9.8},
    ]
    smc_map = {"000001": (["2026-06-28"], smc_evs)}
    hit, px = _lookup_prefetched_smc_invalidation(smc_map, "000001", "2026-07-05")
    assert hit is True
    assert px == pytest.approx(9.8 * 0.99, abs=1e-4)
    # 超过 12 天窗口返回 None
    hit_old, px_old = _lookup_prefetched_smc_invalidation(smc_map, "000001", "2026-07-20")
    assert hit_old is True and px_old is None


def test_optimization_advice_and_pdf_html_sections():
    from backend_core.strategies.urt.backtest_runner import _build_optimization_advice
    from backend_core.strategies.urt.backtest_pdf import build_backtest_detail_html

    summary = {
        "total_signals": 18,
        "win_rate": 0.72,
        "avg_pnl_pct": 4.2,
        "avg_max_gain_pct": 14.5,
        "profit_factor": 4.8,
        "portfolio_metrics": {
            "max_concurrent_positions": 5,
            "taken_trades": 18,
            "skipped_trades": 0,
            "cumulative_return_pct": 15.6,
            "max_drawdown_pct": 1.2,
            "calmar_ratio": 13.0,
            "equity_curve": [{"date": "2026-06-10", "equity": 1.05, "drawdown": 0.0}],
        },
        "market_regime_filter": {
            "enabled": True,
            "index_code": "000300",
            "ma_period": 20,
            "blocked_days": 80,
        },
        "hit_rate_compare": {"max_gain_vs_actual_pnl_gap": 10.3},
        "structure_exit_stats": {"structure_stop_rate": 0.1, "fallback_stop_too_tight_rate": 0.3},
    }
    advice = _build_optimization_advice(summary, [], {"exclude_structure_rr_ge": 4.0})
    cats = [a["category"] for a in advice]
    assert "整体表现" in cats
    assert "信号密度" in cats
    assert "大盘滤网" in cats

    summary["optimization_advice"] = advice
    html = build_backtest_detail_html({"task_id": "t-1", "name": "URT-1Y", "status": "completed", "summary": summary})
    assert "组合表现（等权槽位）" in html
    assert "策略诊断与优化建议" in html
    assert "15.6%" in html
