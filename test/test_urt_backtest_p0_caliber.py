# -*- coding: utf-8 -*-
"""URT P0 口径修复回测端到端验证：
1) 过窄结构止损不静默跳过，走 stop_too_tight 安全回退；
2) 分批阻力止盈按限价成交近似结算（非收盘价），且 structure_exit_stats 正确计入 structure_target；
3) 组合出场原因补全 structure_target+horizon_end / structure_target+fallback_trail。
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from backend_core.strategies.urt import backtest_runner as br
from backend_core.strategies.urt.config import URTConfigManager


def _setup_backtest_mocks(
    monkeypatch,
    *,
    signal_row: dict,
    future_bars: list,
    cfg_overrides: dict | None = None,
):
    signal_date = str(signal_row.get("signal_date") or "2026-07-01")[:10]
    base_cfg = URTConfigManager().get_default_config()
    if cfg_overrides:
        base_cfg.update(cfg_overrides)

    monkeypatch.setattr(br, "_trading_dates", lambda _db, _s, _e: [signal_date])
    monkeypatch.setattr(br, "_future_bars", lambda _db, _c, _d, _n: list(future_bars))
    monkeypatch.setattr(
        br,
        "query_buy_signals_for_date",
        lambda _db, trade_date, config_id, min_score: [dict(signal_row)],
    )
    monkeypatch.setattr(br, "_ensure_trace_for_backtest_range", lambda *a, **k: {})
    monkeypatch.setattr(br.URTConfigManager, "ensure_default_row", lambda self, db: None)
    monkeypatch.setattr(br.URTConfigManager, "get_config", lambda self, sid, db=None: dict(base_cfg))
    monkeypatch.setattr(
        br.URTConfigManager,
        "merge_overrides",
        lambda self, cfg, **k: {**cfg, **k},
    )
    monkeypatch.setattr(
        "backend_core.analysis.smc_price.lookup_breakout_invalidation",
        lambda _db, _code, _d: None,
    )


def test_backtest_tight_stop_falls_back_instead_of_skipping(monkeypatch):
    """极近支撑（止损距入场 < 3%）不应被静默丢弃，而应走 stop_too_tight 回退。"""
    db = MagicMock()
    sig = {
        "code": "000001",
        "name": "测试股",
        "signal_date": "2026-07-01",
        "close": 10.0,
        "score": 80.0,
        "volume_multiple": 3.5,
        "nearest_support": 9.95,  # 9.95 * 0.98 = 9.751 -> 距离 2.49% < 3%
        "nearest_resistance": 12.0,
        "kde_ok": True,
        "structure_rr": 2.2,
        "score_detail": {
            "parts": {"ma_bull": {"score": 8.0}},
            "structure": {
                "nearest_support": 9.95,
                "nearest_resistance": 12.0,
                "kde_ok": True,
                "rr": 2.2,
            },
        },
    }
    future = [
        {"date": "2026-07-02", "open": 10.0, "high": 10.2, "low": 9.9, "close": 10.1},
        {"date": "2026-07-03", "open": 10.1, "high": 10.3, "low": 9.6, "close": 9.7},
        {"date": "2026-07-04", "open": 9.7, "high": 10.4, "low": 9.65, "close": 10.3},
    ]
    _setup_backtest_mocks(monkeypatch, signal_row=sig, future_bars=future)

    res = br.run_urt_backtest(
        db,
        start_date="2026-07-01",
        end_date="2026-07-05",
        strategy_config_id=1,
        horizon_days=3,
        use_trace=True,
        exit_mode="structure_exit",
    )
    sm = res["summary"]
    assert sm["total_signals"] == 1
    row = res["details"][0]
    assert row["structure_fallback"] is True
    assert row["fallback_reason"] == "stop_too_tight"
    assert row["stop_basis"] == "pct_fallback_stop_too_tight"
    assert row["stop_price"] == pytest.approx(9.2, abs=1e-4)
    # 9.7 未跌破回退止损 9.2，最终到期以 10.3 收盘
    assert row["exit_reason"] == "horizon_end"
    assert row["pnl_pct"] == pytest.approx(3.0, abs=1e-2)
    ses = sm["structure_exit_stats"]
    assert ses["fallback_stop_too_tight"] == 1
    assert ses["fallback_stop_too_tight_rate"] == 1.0


def test_backtest_partial_target_fill_price_and_stats(monkeypatch):
    """盘中触及阻力后回落：首腿按阻力价结算，余仓走 fallback_trail，且 structure_target 统计不为 0。"""
    db = MagicMock()
    sig = {
        "code": "000002",
        "name": "阻力分批股",
        "signal_date": "2026-07-01",
        "close": 10.0,
        "score": 82.0,
        "volume_multiple": 3.8,
        "nearest_support": 9.5,
        "nearest_resistance": 11.0,  # 相对入场 10.0 上行 +10% >= 5%
        "kde_ok": True,
        "structure_rr": 2.0,
        "score_detail": {
            "parts": {"ma_bull": {"score": 8.0}},
            "structure": {
                "nearest_support": 9.5,
                "nearest_resistance": 11.0,
                "kde_ok": True,
                "rr": 2.0,
            },
        },
    }
    # 第 2 日冲高 11.2 触及阻力 11.0，收盘 10.85（触发首腿阻力分批按 11.0 结算）
    # 第 3 日回落收在 10.50（跌破 11.2*0.96=10.752，余仓走 fallback_trail）
    future = [
        {"date": "2026-07-02", "open": 10.0, "high": 10.3, "low": 9.9, "close": 10.2},
        {"date": "2026-07-03", "open": 10.3, "high": 11.2, "low": 10.1, "close": 10.85},
        {"date": "2026-07-04", "open": 10.8, "high": 10.9, "low": 10.4, "close": 10.5},
    ]
    _setup_backtest_mocks(
        monkeypatch,
        signal_row=sig,
        future_bars=future,
        cfg_overrides={
            "structure_partial_exit_enabled": True,
            "structure_partial_exit_frac": 0.5,
        },
    )

    res = br.run_urt_backtest(
        db,
        start_date="2026-07-01",
        end_date="2026-07-05",
        strategy_config_id=1,
        horizon_days=3,
        use_trace=True,
        exit_mode="structure_exit",
    )
    sm = res["summary"]
    assert sm["total_signals"] == 1
    row = res["details"][0]
    assert row["partial_exit"] is True
    assert row["partial_exit_price"] == pytest.approx(11.0, abs=1e-4)
    assert row["exit_reason"] == "fallback_trail"
    assert row["exit_reason_combo"] == "structure_target+fallback_trail"
    # 首腿 50% 按阻力 11.0 (+10.0%)，余仓 50% 按 10.5 (+5.0%) -> +7.5%
    assert row["pnl_pct"] == pytest.approx(7.5, abs=1e-2)

    ses = sm["structure_exit_stats"]
    assert ses["partial_exit_count"] == 1
    assert ses["structure_target"] == 1
    assert ses["structure_target_full"] == 0
    assert ses["structure_target_partial"] == 1
    assert ses["structure_target_rate"] == 1.0
    assert sum(sm["exit_reason_dist"].values()) == sm["total_signals"]


def test_backtest_partial_target_then_horizon_end_combo(monkeypatch):
    """首腿触及阻力分批后，余仓持有到期：组合原因应记为 structure_target+horizon_end。"""
    db = MagicMock()
    sig = {
        "code": "000003",
        "name": "阻力到期股",
        "signal_date": "2026-07-01",
        "close": 10.0,
        "score": 82.0,
        "volume_multiple": 3.8,
        "nearest_support": 9.5,
        "nearest_resistance": 11.0,
        "kde_ok": True,
        "structure_rr": 2.0,
        "score_detail": {
            "parts": {"ma_bull": {"score": 8.0}},
            "structure": {
                "nearest_support": 9.5,
                "nearest_resistance": 11.0,
                "kde_ok": True,
                "rr": 2.0,
            },
        },
    }
    # 第 2 日冲高 11.2 触及阻力 11.0，收盘 10.9（未破 11.2*0.96=10.752），第 3 日到期收 10.85
    future = [
        {"date": "2026-07-02", "open": 10.0, "high": 10.3, "low": 9.9, "close": 10.2},
        {"date": "2026-07-03", "open": 10.3, "high": 11.2, "low": 10.1, "close": 10.9},
        {"date": "2026-07-04", "open": 10.9, "high": 11.0, "low": 10.8, "close": 10.85},
    ]
    _setup_backtest_mocks(
        monkeypatch,
        signal_row=sig,
        future_bars=future,
        cfg_overrides={
            "structure_partial_exit_enabled": True,
            "structure_partial_exit_frac": 0.5,
        },
    )

    res = br.run_urt_backtest(
        db,
        start_date="2026-07-01",
        end_date="2026-07-05",
        strategy_config_id=1,
        horizon_days=3,
        use_trace=True,
        exit_mode="structure_exit",
    )
    sm = res["summary"]
    assert sm["total_signals"] == 1
    row = res["details"][0]
    assert row["partial_exit"] is True
    assert row["partial_exit_price"] == pytest.approx(11.0, abs=1e-4)
    assert row["exit_reason"] == "horizon_end"
    assert row["exit_reason_combo"] == "structure_target+horizon_end"
    # 首腿 50% 按阻力 11.0 (+10.0%)，余仓 50% 按收盘 10.85 (+8.5%) -> +9.25%
    assert row["pnl_pct"] == pytest.approx(9.25, abs=1e-2)
    ses = sm["structure_exit_stats"]
    assert ses["structure_target"] == 1
    assert ses["structure_target_partial"] == 1
    assert ses["horizon_end"] == 1
