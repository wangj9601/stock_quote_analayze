# -*- coding: utf-8 -*-
"""URT P1 出场机制增强单元测试：
1) ATR 动态止损下限及最大封顶；
2) 移动止盈 arm_mode（intraday / next_day / close）防同日假武装；
3) 移动止盈分档阶梯回撤；
4) 回测双边交易成本扣减、profit_factor 与 preloaded_signals_by_date 内存复用。
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from backend_core.strategies.urt import backtest_runner as br
from backend_core.strategies.urt.config import URTConfigManager
from backend_core.strategies.urt.signal_detector import (
    resolve_structure_exit_levels,
    step_structure_fallback_protection,
)


def test_atr_stop_widens_tight_support_and_respects_max_loss_cap():
    # 默认关闭：仍按 P0 走 stop_too_tight (-8%)
    off = resolve_structure_exit_levels(
        entry_price=10.0,
        nearest_support=9.95,  # 9.95*0.98=9.751 (距离 2.49% < 3%)
        nearest_resistance=12.0,
        cfg={
            "structure_stop_buffer_pct": 0.02,
            "min_stop_distance_pct": 0.03,
            "structure_fallback_stop_loss_pct": 8.0,
            "structure_atr_stop_enabled": False,
        },
        atr=0.35,
    )
    assert off["fallback_reason"] == "stop_too_tight"
    assert off["stop_price"] == pytest.approx(9.2, abs=1e-4)
    assert not off.get("atr_stop_applied")

    # 开启 ATR 动态下限：atr=0.35, k=1.5 -> entry - 0.525 = 9.475 (-5.25%)，宽于 9.751 且不超过 8% 封顶
    widened = resolve_structure_exit_levels(
        entry_price=10.0,
        nearest_support=9.95,
        nearest_resistance=12.0,
        cfg={
            "structure_stop_buffer_pct": 0.02,
            "min_stop_distance_pct": 0.03,
            "structure_atr_stop_enabled": True,
            "structure_atr_stop_k": 1.5,
            "structure_stop_max_loss_pct": 8.0,
        },
        atr=0.35,
    )
    assert widened["structure_fallback"] is False
    assert widened["stop_basis"] == "structure_atr_stop"
    assert widened["atr_stop_applied"] is True
    assert widened["stop_price"] == pytest.approx(9.475, abs=1e-4)

    # 极端高 ATR（atr=0.8 -> 10 - 1.2 = 8.8）：应被最大止损 8% 封顶在 9.2
    capped = resolve_structure_exit_levels(
        entry_price=10.0,
        nearest_support=9.95,
        nearest_resistance=12.0,
        cfg={
            "structure_stop_buffer_pct": 0.02,
            "min_stop_distance_pct": 0.03,
            "structure_atr_stop_enabled": True,
            "structure_atr_stop_k": 1.5,
            "structure_stop_max_loss_pct": 8.0,
        },
        atr=0.8,
    )
    assert capped["stop_basis"] == "structure_atr_stop"
    assert capped["stop_price"] == pytest.approx(9.2, abs=1e-4)


def test_protection_next_day_prevents_same_day_whipsaw():
    # 同日盘中冲高 +7% 后尾盘回落至 -0.5%
    base_cfg = {
        "structure_protect_arm_pct": 0.065,
        "structure_protect_trail_drawdown_pct": 0.04,
    }

    # intraday：当日武装并立即触发 breakeven_stop
    r_intra = step_structure_fallback_protection(
        entry_price=10.0,
        peak_high=10.7,
        last_close=9.95,
        stop_price=9.2,
        armed=False,
        cfg={**base_cfg, "structure_protect_arm_mode": "intraday"},
    )
    assert r_intra["armed"] is True
    assert r_intra["exit_reason"] in ("breakeven_stop", "fallback_trail")

    # next_day：当日武装（止损抬至保本），但当日不退出；次日再收盘跌破才触发
    r_next_d1 = step_structure_fallback_protection(
        entry_price=10.0,
        peak_high=10.7,
        last_close=9.95,
        stop_price=9.2,
        armed=False,
        cfg={**base_cfg, "structure_protect_arm_mode": "next_day"},
    )
    assert r_next_d1["armed"] is True
    assert r_next_d1["stop_price"] >= 10.0
    assert r_next_d1["exit_reason"] is None

    r_next_d2 = step_structure_fallback_protection(
        entry_price=10.0,
        peak_high=10.7,
        last_close=9.95,
        stop_price=r_next_d1["stop_price"],
        armed=r_next_d1["armed"],
        cfg={**base_cfg, "structure_protect_arm_mode": "next_day"},
    )
    assert r_next_d2["exit_reason"] in ("breakeven_stop", "fallback_trail")

    # close：收盘仅 -0.5%，不武装；次日收盘 +7% 才武装（且当日仍不退出）
    r_close_d1 = step_structure_fallback_protection(
        entry_price=10.0,
        peak_high=10.7,
        last_close=9.95,
        stop_price=9.2,
        armed=False,
        cfg={**base_cfg, "structure_protect_arm_mode": "close"},
    )
    assert r_close_d1["armed"] is False
    assert r_close_d1["exit_reason"] is None

    r_close_d2 = step_structure_fallback_protection(
        entry_price=10.0,
        peak_high=10.8,
        last_close=10.7,
        stop_price=9.2,
        armed=False,
        cfg={**base_cfg, "structure_protect_arm_mode": "close"},
    )
    assert r_close_d2["armed"] is True
    assert r_close_d2["exit_reason"] is None


def test_protection_tiered_trail_tightens_with_gain():
    cfg = {
        "structure_protect_arm_pct": 0.065,
        "structure_protect_trail_drawdown_pct": 0.04,
        "structure_protect_tiered_trail_enabled": True,
        "structure_protect_trail_tiers": [
            {"min_gain": 0.20, "trail_pct": 0.025},
            {"min_gain": 0.12, "trail_pct": 0.035},
            {"min_gain": 0.065, "trail_pct": 0.045},
        ],
    }
    # +8% -> 4.5% 回撤
    s1 = step_structure_fallback_protection(
        entry_price=10.0, peak_high=10.8, last_close=10.6, stop_price=9.2, armed=True, cfg=cfg
    )
    assert s1["effective_trail_pct"] == pytest.approx(0.045, abs=1e-4)
    assert s1["stop_price"] == pytest.approx(10.8 * (1 - 0.045), abs=1e-4)

    # +15% -> 3.5% 回撤
    s2 = step_structure_fallback_protection(
        entry_price=10.0, peak_high=11.5, last_close=11.3, stop_price=9.2, armed=True, cfg=cfg
    )
    assert s2["effective_trail_pct"] == pytest.approx(0.035, abs=1e-4)
    assert s2["stop_price"] == pytest.approx(11.5 * (1 - 0.035), abs=1e-4)

    # +25% -> 2.5% 回撤
    s3 = step_structure_fallback_protection(
        entry_price=10.0, peak_high=12.5, last_close=12.3, stop_price=9.2, armed=True, cfg=cfg
    )
    assert s3["effective_trail_pct"] == pytest.approx(0.025, abs=1e-4)
    assert s3["stop_price"] == pytest.approx(12.5 * (1 - 0.025), abs=1e-4)


def test_backtest_round_trip_cost_and_preloaded_signals(monkeypatch):
    db = MagicMock()
    base_cfg = URTConfigManager().get_default_config()

    monkeypatch.setattr(br, "_trading_dates", lambda _db, _s, _e: ["2026-07-01", "2026-07-10"])
    monkeypatch.setattr(br.URTConfigManager, "ensure_default_row", lambda self, db: None)
    monkeypatch.setattr(br.URTConfigManager, "get_config", lambda self, sid, db=None: dict(base_cfg))
    monkeypatch.setattr(
        "backend_core.analysis.smc_price.lookup_breakout_invalidation",
        lambda _db, _code, _d: None,
    )
    # 若尝试触发 DB 预计算补算或 trace 查询，立即报错证明 preloaded_signals_by_date 完全绕开 DB 扫描
    monkeypatch.setattr(
        br,
        "_ensure_trace_for_backtest_range",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not precompute DB")),
    )
    monkeypatch.setattr(
        br,
        "query_buy_signals_for_date",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not query trace DB")),
    )

    def _mock_future(_db, code, after_date, limit):
        if code == "000001":
            # 盈利 +5.0%
            return [
                {"date": "2026-07-02", "open": 10.0, "high": 10.3, "low": 9.9, "close": 10.2},
                {"date": "2026-07-03", "open": 10.2, "high": 10.6, "low": 10.1, "close": 10.5},
            ]
        # 000002 亏损 -2.0%
        return [
            {"date": "2026-07-11", "open": 10.0, "high": 10.1, "low": 9.8, "close": 9.9},
            {"date": "2026-07-12", "open": 9.9, "high": 10.0, "low": 9.7, "close": 9.8},
        ]

    monkeypatch.setattr(br, "_future_bars", _mock_future)

    preloaded = {
        "2026-07-01": [
            {
                "code": "000001",
                "name": "盈利股",
                "signal_date": "2026-07-01",
                "close": 10.0,
                "score": 80.0,
                "volume_multiple": 3.5,
                "nearest_support": 9.5,
                "nearest_resistance": 12.0,
                "kde_ok": True,
                "structure_rr": 2.0,
                "score_detail": {"parts": {"ma_bull": {"score": 8.0}}, "structure": {"atr": 0.25}},
            }
        ],
        "2026-07-10": [
            {
                "code": "000002",
                "name": "亏损股",
                "signal_date": "2026-07-10",
                "close": 10.0,
                "score": 80.0,
                "volume_multiple": 3.5,
                "nearest_support": 9.5,
                "nearest_resistance": 12.0,
                "kde_ok": True,
                "structure_rr": 2.0,
                "score_detail": {"parts": {"ma_bull": {"score": 8.0}}, "structure": {"atr": 0.25}},
            }
        ],
    }

    res = br.run_urt_backtest(
        db,
        start_date="2026-07-01",
        end_date="2026-07-15",
        strategy_config_id=1,
        horizon_days=2,
        use_trace=True,
        exit_mode="structure_exit",
        config_overrides={"backtest_round_trip_cost_pct": 0.002},
        preloaded_signals_by_date=preloaded,
    )
    sm = res["summary"]
    assert sm["total_signals"] == 2
    assert sm["round_trip_cost_pct"] == pytest.approx(0.002, abs=1e-6)
    # 000001: +5.0% -> 净 +4.8%; 000002: -2.0% -> 净 -2.2%
    assert res["details"][0]["gross_pnl_pct"] == pytest.approx(5.0, abs=1e-2)
    assert res["details"][0]["pnl_pct"] == pytest.approx(4.8, abs=1e-2)
    assert res["details"][1]["gross_pnl_pct"] == pytest.approx(-2.0, abs=1e-2)
    assert res["details"][1]["pnl_pct"] == pytest.approx(-2.2, abs=1e-2)
    assert sm["avg_gross_pnl_pct"] == pytest.approx(1.5, abs=1e-2)
    assert sm["avg_pnl_pct"] == pytest.approx(1.3, abs=1e-2)
    # profit_factor = 4.8 / 2.2 = 2.1818
    assert sm["profit_factor"] == pytest.approx(4.8 / 2.2, abs=1e-3)
