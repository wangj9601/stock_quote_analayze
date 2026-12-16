# -*- coding: utf-8 -*-
"""GMS 策略多维融合优化（P0/P1/P2）专项单元测试。"""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock, patch

import pytest

from backend_core.strategies.gms.backtest_runner import _simulate_trade_exit, resolve_adaptive_exit_params
from backend_core.strategies.gms.config import GMSConfigManager
from backend_core.strategies.gms.confluence_context import ConfluenceRangeCache
from backend_core.strategies.gms.risk_tags import build_risk_tags, detect_trend_break
from backend_core.strategies.gms.scoring.penalties import BonusEngine, PenaltyEngine
from backend_core.strategies.gms.scoring.tiered_dual_max import TieredDualMaxScorer
from backend_core.strategies.gms.scoring.tiered_dual_penalty import TieredDualPenaltyScorer
from backend_core.strategies.gms.signal_detector import GMSSignalDetector
from backend_core.strategies.gms.trade_price_plan import compute_price_plan


def _base_right_buy_row(**overrides):
    row = {
        "code": "300750",
        "date": "2026-12-15",
        "market_type": "CN",
        "macro_displacement_delta": 0.4,
        "ma20_d": 20.0,
        "ratio_d20": 0.02,
        "ratio_d1": 0.02,
        "instant_deviation": 0.5,
        "rising_days_z": 12,
        "falling_days_f": 8,
        "mavol20_m": 100000.0,
        "efficiency_m20_minus_m": 120000.0,
        "volume_ratio": 2.2,
        "ma60_d": 19.0,
    }
    row.update(overrides)
    return row


def _base_left_buy_row(**overrides):
    row = {
        "code": "600519",
        "date": "2026-12-15",
        "market_type": "CN",
        "macro_displacement_delta": -0.15,
        "ma20_d": 20.0,
        "ratio_d20": -0.0075,
        "ratio_d1": -0.0075,
        "instant_deviation": -0.1,
        "rising_days_z": 5,
        "falling_days_f": 15,
        "mavol20_m": 100000.0,
        "efficiency_m20_minus_m": -45000.0,
        "volume_ratio": 0.55,
        "ma60_d": 19.5,
    }
    row.update(overrides)
    return row


class TestP0BugFixes:
    def test_momentum_fade_triggers_in_tiered_dual_penalty(self):
        cfg = GMSConfigManager().get_default_config()
        cfg["scoring"]["mechanism"] = "tiered_dual_penalty"
        cfg["scoring"]["momentum_batch_threshold"] = 80
        cfg["scoring"]["penalty_rules"] = [
            {"id": "momentum_fade", "enabled": True, "points": 6, "label": "动量衰减"}
        ]
        # 动量分为正但低于 80，且 F/Z < 0.5
        row = _base_right_buy_row(
            rising_days_z=15,
            falling_days_f=5,  # fz_ratio = 0.333 < 0.5
            ratio_d1=0.0005,   # 半档 20分
            volume_ratio=1.6,  # 20分
        )
        scorer = TieredDualPenaltyScorer(cfg)
        ind = scorer.calculate(row, instant_deviation_series=[0.1, 0.2, 0.3])
        assert ind is not None
        assert ind.score_penalty_deduction == 6.0
        assert any(p["id"] == "momentum_fade" for p in ind.penalty_details)

    def test_excessive_deviation_reads_exit_overbought_ratio(self):
        cfg = GMSConfigManager().get_default_config()
        cfg["exit"]["overbought_ratio"] = 0.10
        cfg["scoring"]["penalty_rules"] = [
            {"id": "excessive_deviation", "enabled": True, "points": 12}
        ]
        row = _base_right_buy_row(ratio_d20=0.12)
        deduction, details = PenaltyEngine(cfg).apply(row)
        assert deduction == 12.0
        assert details[0]["id"] == "excessive_deviation"

        ind = TieredDualMaxScorer(cfg).calculate(row)
        tags = build_risk_tags(ind, cfg, sell=True)
        assert any("10%" in t["reason"] for t in tags if t["id"] == "overbought")

    def test_left_buy_min_amount_filters_low_liquidity(self):
        cfg = GMSConfigManager().get_default_config()
        cfg["left_buy"]["min_amount"] = 50_000_000
        scorer = TieredDualMaxScorer(cfg)
        detector = GMSSignalDetector(cfg)

        ind_low = scorer.calculate(_base_left_buy_row(amount=10_000_000))
        ind_ok = scorer.calculate(_base_left_buy_row(amount=80_000_000))
        assert ind_low is not None and ind_low.amount == 10_000_000
        assert detector.detect_left_buy(ind_low) is False
        assert detector.detect_left_buy(ind_ok) is True

    def test_detect_trend_break_respects_days(self):
        assert detect_trend_break([19.0, 18.5, 18.0], [20.0, 20.0, 20.0], days=3) is True
        assert detect_trend_break([21.0, 18.5, 18.0], [20.0, 20.0, 20.0], days=3) is False
        assert detect_trend_break([21.0, 18.5, 18.0], [20.0, 20.0, 20.0], days=2) is True


class TestP1ConfluenceV2Scoring:
    def test_right_buy_main_outflow_and_smc_style_penalties_with_regrade(self):
        cfg = GMSConfigManager().get_confluence_v2_config()
        row = _base_right_buy_row(
            main_net_inflow=-25_000_000.0,
            main_net_inflow_pct=-4.5,
            weekly_smc_bear=True,
            weekly_smc_event="choch_bearish",
            daily_smc_bear=True,
            daily_smc_event="bos_bearish",
            board_short_state="avoid",
            style_stance="bear",
            style_index_code="399006",
            market_season="冬",
            is_index_rebound=True,
        )
        scorer = TieredDualPenaltyScorer(cfg)
        ind = scorer.calculate(row, instant_deviation_series=[0.2, 0.3, 0.5])
        assert ind is not None
        assert ind.score_base_total == 100.0
        # 15(主力净流出) + 10(周线SMC看跌) + 12(板块回避) + 15(风格指数偏弱) = 52（daily_smc_bear 默认关闭）
        assert ind.score_penalty_deduction == 52.0
        assert ind.score_total == 48.0
        # 开启 regrade_after_penalty 后，总分 < 60 应清空高等级标签
        assert ind.momentum_grade == ""
        tags = build_risk_tags(ind, cfg, right_buy=True)
        tag_ids = {t["id"] for t in tags}
        assert "weekly_smc_bear" in tag_ids
        assert "market_season_winter" in tag_ids
        assert "index_rebound_warning" in tag_ids

    def test_left_buy_exempts_board_weak_when_accumulating_and_gets_sweep_bonus(self):
        cfg = GMSConfigManager().get_confluence_v2_config()
        row = _base_left_buy_row(
            board_weak=True,
            sector_slope=-0.002,
            board_fund_stage="accumulate",
            board_short_state="avoid",
            recent_bull_sweep=True,
            main_force_status="accumulating",
        )
        scorer = TieredDualPenaltyScorer(cfg)
        ind = scorer.calculate(row)
        assert ind is not None
        penalty_ids = {p["id"] for p in ind.penalty_details}
        # 左侧蓄势 + 板块底部吸筹 -> 豁免 board_weak，且 board_gate_avoid 减半为 6 分
        assert "board_weak" not in penalty_ids
        assert "board_gate_avoid" in penalty_ids
        assert ind.score_penalty_deduction == 6.0
        # 正向共振加分：left_buy_smc_sweep_ob(8)（main_force_accumulating 默认关闭）
        assert ind.score_bonus_addition == 8.0
        assert ind.score_total == 100.0  # clamp(100 - 6 + 8, 0, 100)

    def test_bonus_engine_respects_cap(self):
        cfg = GMSConfigManager().get_confluence_v2_config()
        cfg["scoring"]["bonus_cap"] = 10.0
        for r in cfg["scoring"]["bonus_rules"]:
            r["enabled"] = True
        row = _base_right_buy_row(
            score_momentum=90.0,
            delta=0.5,
            main_force_status="accumulating",
            daily_smc_bull=True,
            board_short_state="alloc",
            board_rs_rating=85.0,
        )
        addition, details = BonusEngine(cfg).apply(row)
        assert len(details) == 3
        assert addition == 10.0

    def test_resolve_adaptive_exit_params(self):
        bear_p = resolve_adaptive_exit_params(style_stance="bear", target_pct=0.08)
        bull_p = resolve_adaptive_exit_params(style_stance="bull", target_pct=0.08)
        assert bear_p["exit_regime"] == "bear_defensive"
        assert bear_p["partial_take_profit_r"] == 1.0
        assert bear_p["trail_pct"] == 0.05
        assert bear_p["time_stop_bars"] == 10
        assert bull_p["exit_regime"] == "trend_standard"
        assert bull_p["partial_take_profit_r"] == 2.0
        assert bull_p["trail_pct"] == 0.08

    def test_confluence_range_cache_lookup_and_graceful_fallback(self):
        cache = ConfluenceRangeCache()
        cache.stock_to_board["300750"] = "881121"
        cache.fund_flow_by_code["300750"] = (
            ["2026-12-11", "2026-12-12", "2026-12-15"],
            [
                {"trade_date": "2026-12-11", "main_net_inflow": 1e7, "main_net_inflow_pct": 2.0},
                {"trade_date": "2026-12-12", "main_net_inflow": 2e7, "main_net_inflow_pct": 3.5},
                {"trade_date": "2026-12-15", "main_net_inflow": 3e7, "main_net_inflow_pct": 4.2},
            ],
        )
        cache.weekly_smc_by_code["300750"] = (
            ["2026-12-05"],
            [{"trade_date": "2026-12-05", "event_key": "choch_bearish"}],
        )
        cache.sweeps_by_code["300750"] = (
            ["2026-12-14"],
            [{"trade_date": "2026-12-14", "direction": "bullish", "pool_kind": "swing_low", "pool_price": 19.5}],
        )
        cache.board_gate_by_code["881121"] = (
            ["2026-12-15"],
            [{"trade_date": "2026-12-15", "board_name": "电池", "short_state": "alloc", "midlong_state": "alloc"}],
        )
        ctx = cache.get("300750", "2026-12-15", market_type="CN", close_price=20.5)
        assert ctx["main_force_status"] == "accumulating"
        assert ctx["weekly_smc_bear"] is True
        assert ctx["recent_bull_sweep"] is True
        assert ctx["board_short_state"] == "alloc"
        assert ctx["style_index_code"] == "399006"
        # 无记录标的优雅降级
        empty_ctx = cache.get("000001", "2026-12-15", market_type="CN")
        assert empty_ctx["recent_bull_sweep"] is False
        assert empty_ctx.get("main_net_inflow") is None


class TestP2StructuredPlanAndBacktestExit:
    def test_trade_price_plan_uses_structure_stop_and_resistance_tp(self):
        fake_db = MagicMock()
        with patch(
            "backend_core.strategies.gms.trade_price_plan._get_entry_open_next_day",
            return_value=10.0,
        ):
            plan = compute_price_plan(
                fake_db,
                market="CN",
                code="300750",
                signal_date=date(2026, 12, 15),
                snapshot={"buy_type": "右侧", "current_price": 10.0, "d_ma20": 9.8},
                target_pct=0.05,
                stop_loss_pct=0.06,
                overbought_ratio=0.15,
                structure_context={
                    "smc_invalidation_price": 9.65,  # -3.5%，严格于固定 -6% 且在 [2%,10%] 带宽内
                    "nearest_resistance": 11.2,      # 11.2*0.995 = 11.144，盈亏比 > 3
                    "main_cost_center": 9.75,
                },
            )
        assert plan["stop_loss_source"] == "smc_invalidation"
        assert plan["stop_loss_price"] == 9.65
        assert plan["take_profit_source"] == "kde_resistance"
        assert plan["take_profit_price"] == round(11.2 * 0.995, 4)
        assert plan["main_cost_center"] == 9.75
        assert plan["buy_price_alt"]["main_cost_center"] == 9.75

    def test_backtest_simulate_exit_supports_atr_trail_and_signal_exit(self):
        bars = [
            {"date": "2026-12-16", "open": 10.0, "high": 10.4, "low": 9.9, "close": 10.3},
            {"date": "2026-12-17", "open": 10.3, "high": 11.2, "low": 10.2, "close": 11.1},
            {"date": "2026-12-18", "open": 11.1, "high": 11.15, "low": 10.4, "close": 10.5},
        ]
        # 1) 测试 ATR 跟踪止损：atr=0.2, trail_atr_k=2.0 -> 第2天最高11.2后跟踪止损线抬至 11.2 - 0.4 = 10.8，第3天低点10.4触发止损
        res_atr = _simulate_trade_exit(
            entry_open=10.0,
            bars=bars,
            target_pct=0.20,
            stop_loss_pct=0.08,
            commission_bps=0,
            slippage_bps=0,
            atr_period=14,
            init_stop_atr_k=0.0,
            trail_stop_mode="atr",
            trail_atr_k=2.0,
            trail_pct=0.15,
            breakeven_trigger_r=10.0,
            profit_lock_trigger_r=10.0,
            profit_lock_r=0.5,
            partial_take_profit_r=0.0,
            partial_take_ratio=0.0,
            time_stop_bars=0,
            use_atr_stop=True,
            atr_value=0.2,
        )
        assert res_atr["exit_reason"] == "止损"
        assert res_atr["exit_date"] == "2026-12-18"
        assert res_atr["exit_price"] == 10.8

        # 2) 测试 GMS 信号出场
        res_sig = _simulate_trade_exit(
            entry_open=10.0,
            bars=bars,
            target_pct=0.20,
            stop_loss_pct=0.08,
            commission_bps=0,
            slippage_bps=0,
            atr_period=14,
            init_stop_atr_k=0.0,
            trail_stop_mode="percent",
            trail_atr_k=0.0,
            trail_pct=0.15,
            breakeven_trigger_r=10.0,
            profit_lock_trigger_r=10.0,
            profit_lock_r=0.5,
            partial_take_profit_r=0.0,
            partial_take_ratio=0.0,
            time_stop_bars=0,
            exit_signal_dates={"2026-12-17"},
        )
        assert res_sig["exit_reason"] == "信号出场"
        assert res_sig["exit_date"] == "2026-12-17"
        assert res_sig["exit_price"] == 11.1
