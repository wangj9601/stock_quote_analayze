# -*- coding: utf-8 -*-
"""综合交易策略合成：fixture 覆盖冲突、无命中、GMS 左侧买点。"""

from backend_core.analysis.integrated_trade_plan import build_integrated_trade_plan


def _base_pack(*, urt_hit=False, gms_hit=False, urt_row=None, gms_row=None):
    summaries = {
        "urt": {"hit": urt_hit, "name": "URT", "label": "买点" if urt_hit else "未命中", "reason": "test"},
        "gms": {"hit": gms_hit, "name": "GMS", "label": "左侧" if gms_hit else "未命中", "reason": "test"},
        "sbbr": {"hit": False, "name": "SBBR", "label": "未命中", "reason": "test"},
        "rpe": {"hit": False, "name": "RPE", "label": "未命中", "reason": "test"},
    }
    rows = {}
    if urt_row is not None:
        rows["urt"] = urt_row
    if gms_row is not None:
        rows["gms"] = gms_row
    return {"summaries": summaries, "rows": rows}


def test_urt_hit_pattern_bull_weekly_counter_trend_conflicts():
    ctx = {
        "meta": {"code": "600519", "trade_date": "2026-08-20"},
        "strategy_pack": _base_pack(
            urt_hit=True,
            urt_row={
                "buy_signal": True,
                "close": 10.0,
                "nearest_support": 9.5,
                "nearest_resistance": 11.0,
                "score_total": 70,
            },
        ),
        "levels": {
            "data": {
                "nearest_support": 9.5,
                "nearest_resistance": 11.0,
                "last_close": 10.0,
            }
        },
        "pattern": {"tactical": {"short_bias": "看多"}},
        "swing": {
            "data": {
                "market_structure": {"trend": "uptrend", "trend_label": "上升趋势"},
                "weekly": {"trend": "downtrend", "trend_label": "下降趋势"},
                "counter_trend_note": "日线偏多但周线逆势，短线宜谨慎",
            }
        },
        "gann": None,
    }
    plan = build_integrated_trade_plan(ctx)
    assert plan["primary_strategy"] == "urt"
    assert plan["stance_short"] == "buy"
    conflicts = " ".join(plan.get("conflicts") or [])
    assert "逆势" in conflicts or "周线" in conflicts


def test_no_strategy_hit_watch_with_structure_levels():
    ctx = {
        "meta": {"code": "000001"},
        "strategy_pack": _base_pack(),
        "levels": {
            "data": {
                "nearest_support": 8.0,
                "nearest_resistance": 9.0,
                "current_price": 8.5,
            }
        },
        "pattern": None,
        "swing": None,
        "gann": None,
    }
    plan = build_integrated_trade_plan(ctx)
    assert plan["primary_strategy"] == "none"
    assert plan["stance_short"] == "watch"
    assert plan["short_term"]["action"] == "watch"
    kl = plan.get("key_levels") or {}
    assert kl.get("close") == 8.5
    assert kl.get("support") == 8.0
    entry = plan["short_term"].get("entry_zone")
    assert entry is not None
    assert entry.get("basis") == "structure_watch"
    assert entry.get("low") is not None
    assert plan["medium_term"].get("watch_zone") is not None
    assert plan["short_term"].get("take_profit") is not None


def test_gms_left_buy_with_kde_support_short_buy_zone():
    ctx = {
        "meta": {"code": "600000"},
        "strategy_pack": _base_pack(
            gms_hit=True,
            gms_row={
                "left_buy_signal": True,
                "buy_type": "左侧",
                "nearest_support": 10.0,
                "nearest_resistance": 12.0,
                "close": 10.5,
                "score_total": 75,
            },
        ),
        "levels": {
            "data": {
                "nearest_support": 10.0,
                "nearest_resistance": 12.0,
                "last_close": 10.5,
            }
        },
        "pattern": None,
        "swing": None,
        "gann": None,
    }
    plan = build_integrated_trade_plan(ctx)
    assert plan["primary_strategy"] == "gms"
    assert plan["stance_short"] == "buy"
    entry = plan["short_term"].get("entry_zone")
    assert entry is not None
    assert entry.get("low") is not None or entry.get("price") is not None


def test_buy_intersects_bullish_ob_and_tightens_stop():
    ctx = {
        "meta": {"code": "600519"},
        "strategy_pack": _base_pack(
            urt_hit=True,
            urt_row={
                "buy_signal": True,
                "close": 10.2,
                "nearest_support": 10.0,
                "nearest_resistance": 11.0,
                "score_total": 72,
            },
        ),
        "levels": {
            "data": {
                "nearest_support": 10.0,
                "nearest_resistance": 11.0,
                "last_close": 10.2,
            }
        },
        "pattern": {"tactical": {"short_bias": "看多"}},
        "swing": {
            "data": {
                "market_structure": {
                    "trend": "uptrend",
                    "trend_label": "上升趋势",
                    "smc": {
                        "ok": True,
                        "last_event": {
                            "type": "bos",
                            "direction": "bullish",
                            "event_key": "bos_bullish",
                            "level": 10.5,
                        },
                        "order_blocks": [
                            {
                                "direction": "bullish",
                                "low": 9.9,
                                "high": 10.15,
                                "status": "active",
                            }
                        ],
                        "fvgs": [],
                    },
                },
                "weekly": {"trend": "uptrend", "trend_label": "上升趋势"},
            }
        },
        "gann": None,
    }
    plan = build_integrated_trade_plan(ctx)
    assert plan["stance_short"] == "buy"
    entry = plan["short_term"]["entry_zone"]
    assert entry["basis"] == "smc_ob_intersect"
    assert entry["low"] >= 9.9
    assert entry["high"] <= 10.15
    stop = plan["short_term"]["stop_zone"]
    assert stop["basis"] == "smc_ob_stop"
    assert stop["price"] >= round(9.9 * 0.995, 2) - 0.01
    assert any("OB" in n for n in (plan.get("smc_notes") or []))


def test_buy_bearish_choch_keeps_buy_lowers_confidence():
    ctx = {
        "meta": {"code": "000001"},
        "strategy_pack": _base_pack(
            urt_hit=True,
            urt_row={
                "buy_signal": True,
                "close": 10.0,
                "nearest_support": 9.5,
                "nearest_resistance": 11.0,
                "score_total": 70,
            },
        ),
        "levels": {
            "data": {
                "nearest_support": 9.5,
                "nearest_resistance": 11.0,
                "last_close": 10.0,
            }
        },
        "pattern": {"tactical": {"short_bias": "看多"}},
        "swing": {
            "data": {
                "market_structure": {
                    "trend": "transition",
                    "trend_label": "趋势转换",
                    "smc": {
                        "ok": True,
                        "last_event": {
                            "type": "choch",
                            "direction": "bearish",
                            "event_key": "choch_bearish",
                            "level": 9.8,
                        },
                        "order_blocks": [
                            {
                                "direction": "bearish",
                                "low": 10.2,
                                "high": 10.5,
                                "status": "active",
                            }
                        ],
                        "fvgs": [],
                    },
                },
                "weekly": {"trend": "downtrend", "trend_label": "下降趋势"},
                "counter_trend_note": "日线与周线冲突",
            }
        },
        "gann": None,
    }
    plan = build_integrated_trade_plan(ctx)
    assert plan["stance_short"] == "buy"  # 不取消买点
    assert plan["confidence"] == "low"
    conflicts = " ".join(plan.get("conflicts") or [])
    assert "试错" in conflicts or "CHOCH" in conflicts
    assert "看多" in conflicts and "CHOCH" in conflicts  # 形态与 CHOCH 并列


def test_watch_prefers_bullish_ob_over_kde():
    ctx = {
        "meta": {"code": "000002"},
        "strategy_pack": _base_pack(),
        "levels": {
            "data": {
                "nearest_support": 8.0,
                "nearest_resistance": 9.0,
                "current_price": 8.5,
            }
        },
        "pattern": None,
        "swing": {
            "data": {
                "market_structure": {
                    "trend": "uptrend",
                    "smc": {
                        "ok": True,
                        "last_event": {
                            "type": "bos",
                            "direction": "bullish",
                            "event_key": "bos_bullish",
                        },
                        "order_blocks": [
                            {
                                "direction": "bullish",
                                "low": 8.2,
                                "high": 8.4,
                                "status": "active",
                            }
                        ],
                        "fvgs": [],
                    },
                }
            }
        },
        "gann": None,
    }
    plan = build_integrated_trade_plan(ctx)
    assert plan["stance_short"] == "watch"
    entry = plan["short_term"]["entry_zone"]
    assert entry["basis"] == "smc_ob_watch"
    assert abs(entry["low"] - 8.2) < 0.01


def test_decision_lines_and_gann_is_advisory_only():
    ctx = {
        "strategy_pack": _base_pack(),
        "levels": {
            "data": {
                "nearest_support": 9.0,
                "nearest_resistance": 11.0,
                "current_price": 10.0,
            }
        },
        "gann": {
            "data": {
                "gann_trend": {
                    "ok": True,
                    "verdict": {"bias": "bullish", "bias_label": "偏多"},
                    "time_windows": [
                        {"bars": 90, "status": "near", "status_label": "临近"}
                    ],
                }
            }
        },
    }
    plan = build_integrated_trade_plan(ctx)
    assert plan["decision_lines"][0] == "今天：无交易资格（0/4）"
    assert plan["decision_lines"][1].startswith("唯一观察") or plan["decision_lines"][1].startswith("触发")
    # 江恩不再单独把中长线立场投为 bull
    assert plan["stance_medium"] == "neutral"
    assert plan["medium_term"]["gann_note"] == "江恩偏多"
    # 时间窗移出 exit_triggers，仅保留于 gann_time_windows
    assert not any("江恩时间窗" in t for t in plan["medium_term"]["exit_triggers"])
    assert any("江恩时间窗" in t for t in plan["medium_term"]["gann_time_windows"])


def test_p0_weak_rs_outflow_and_auction_lower_confidence():
    ctx = {
        "meta": {"code": "600519"},
        "strategy_pack": _base_pack(
            urt_hit=True,
            urt_row={
                "buy_signal": True,
                "close": 10.0,
                "nearest_support": 9.5,
                "nearest_resistance": 11.5,
                "score_total": 75,
            },
        ),
        "levels": {
            "data": {
                "nearest_support": 9.5,
                "nearest_resistance": 11.5,
                "last_close": 10.0,
            }
        },
        "rs": {"ok": True, "data": {"rs_rating": 22, "strength_label": "弱势"}},
        "main_force_entry": {
            "ok": True,
            "data": {"verdict": "net_outflow", "verdict_label": "净流出"},
        },
        "fund_flow": {
            "ok": True,
            "data": {
                "analysis": {"net_sum": -5000000},
                "series": [
                    {"net_amount": -100000},
                    {"net_amount": -200000},
                    {"net_amount": -150000},
                    {"net_amount": -50000},
                    {"net_amount": 10000},
                ],
            },
        },
        "auction": {"ok": True, "data": {"change_percent": -3.6}},
    }
    plan = build_integrated_trade_plan(ctx)
    assert plan["stance_short"] == "buy"
    assert plan["confidence"] == "low"
    assert plan["signal_checks"]["rs"]["status"] == "weak"
    assert plan["signal_checks"]["main_force_entry"]["verdict"] == "net_outflow"
    assert plan["signal_checks"]["fund_flow"]["status"] == "outflow"
    assert plan["signal_checks"]["auction"]["status"] == "weak"
    conflicts = " ".join(plan["conflicts"])
    assert "RS" in conflicts and "净流出" in conflicts and "集合竞价" in conflicts


def test_p0_medium_term_uses_weekly_monthly_and_sepa():
    ctx = {
        "strategy_pack": _base_pack(),
        "levels": {
            "data": {
                "nearest_support": 9.0,
                "nearest_resistance": 11.0,
                "current_price": 10.0,
            }
        },
        "swing": {
            "data": {
                "market_structure": {"trend": "uptrend", "trend_label": "上升趋势"},
                "weekly": {"trend": "uptrend", "trend_label": "上升趋势"},
                "monthly": {"trend": "uptrend", "trend_label": "上升趋势"},
                "sepa_trend": {
                    "ok": True,
                    "ok_count": 8,
                    "conditions": {1: True, 2: True},
                    "metrics": {
                        "ma60": 9.6,
                        "ma120": 8.9,
                        "ma200": 8.2,
                        "ma_periods": [60, 120, 200],
                        "ma_basis": "cn_60_120_200",
                        "trend_quality": 92.5,
                    },
                    "failed": [],
                },
            }
        },
        "gann": {
            "data": {
                "gann_trend": {
                    "ok": True,
                    "verdict": {"bias": "bearish", "bias_label": "偏空"},
                }
            }
        },
    }
    plan = build_integrated_trade_plan(ctx)
    assert plan["stance_medium"] == "bull"
    assert plan["medium_term"]["ma60"] == 9.6
    assert plan["medium_term"]["ma120"] == 8.9
    assert plan["medium_term"]["ma200"] == 8.2
    assert plan["medium_term"]["ma_basis"] == "cn_60_120_200"
    assert plan["medium_term"]["monthly_trend"] == "uptrend"
    assert "SEPA 8/8达标" in plan["stance_medium_label"]
    assert "MA60" in plan["medium_term"]["holding_plan"]
    assert "MA120" in plan["medium_term"]["holding_plan"]


def test_p1_resonance_rr_threshold_and_market_context_gate():
    pack = _base_pack(
        urt_hit=True,
        urt_row={
            "buy_signal": True,
            "close": 10.0,
            "nearest_support": 9.5,
            "nearest_resistance": 11.5,
            "score_total": 72,
        },
        gms_hit=True,
        gms_row={
            "left_buy_signal": True,
            "close": 10.0,
            "nearest_support": 9.5,
            "nearest_resistance": 11.5,
            "score_total": 82,
        },
    )
    pack["summaries"]["urt"]["score"] = 72
    pack["summaries"]["gms"]["score"] = 82

    # 高分 GMS 在共振排序中优先
    plan = build_integrated_trade_plan(
        {
            "strategy_pack": pack,
            "levels": {
                "data": {
                    "nearest_support": 9.5,
                    "nearest_resistance": 11.5,
                    "last_close": 10.0,
                }
            },
            "config": {"min_plan_rr": 5.0},
            "market_context": {
                "ok": True,
                "data": {
                    "index": {"ok": True, "index_name": "上证指数", "regime": "bear", "regime_label": "偏空"},
                    "sector": {"ok": True, "board_name": "白酒", "strength": "weak", "strength_label": "弱势"},
                },
            },
        }
    )
    assert plan["resonance"]["hit_count"] == 2
    assert plan["resonance"]["level"] == "double"
    assert plan["primary_strategy"] == "gms"
    assert plan["plan_rr_threshold"] == 5.0
    assert plan["plan_rr_threshold_source"] == "config"
    # 盈亏比不足 5.0 被降级为 watch
    assert plan["stance_short"] == "watch"
    assert plan["market_context"]["headwind"] is True


def test_p2_fundamental_flags_and_odds_profile():
    from backend_core.analysis.fundamental_flags import (
        evaluate_fundamental_flags,
        scan_notice_risks,
    )

    risks = scan_notice_risks(
        [
            {"notice_title": "关于收到证监会立案告知书的公告", "publish_date": "2026-12-01"},
            {"notice_title": "股东减持股份计划公告", "publish_date": "2026-12-05"},
        ]
    )
    assert any(r["severity"] == "high" and r["keyword"] == "立案" for r in risks)
    ff = evaluate_fundamental_flags(
        name="*ST测试",
        fina={"end_date": "20260930", "q_netprofit_yoy": -55.0, "roe": -4.2},
        notice_risks=risks,
    )
    assert ff["risk_level"] == "high"
    assert ff["high_risk_count"] >= 2

    plan = build_integrated_trade_plan(
        {
            "strategy_pack": _base_pack(
                urt_hit=True,
                urt_row={
                    "buy_signal": True,
                    "close": 10.0,
                    "nearest_support": 9.5,
                    "nearest_resistance": 11.5,
                    "score_total": 75,
                },
            ),
            "levels": {
                "data": {
                    "nearest_support": 9.5,
                    "nearest_resistance": 11.5,
                    "last_close": 10.0,
                }
            },
            "fundamental_flags": {"ok": True, "data": ff},
        }
    )
    assert plan["confidence"] == "low"
    assert any("排雷" in c for c in plan["conflicts"])
    assert plan["odds_profile"]["source"] == "pending_backtest"


def test_trade_plan_keeps_trash_filter_detail():
    trash = {
        "trash_risk_level": "low",
        "trash_risk_label": "低风险提示",
        "trash_risk_score": 10,
        "trash_hard_blocked": False,
        "trash_block_reasons": [],
        "trash_risk_flags": [
            {"code": "negative_roe", "severity": "low", "label": "ROE 为负（-2.2%）", "score": 10}
        ],
        "trash_data_completeness": "full",
        "trash_data_coverage": {
            "board_label": "主板",
            "completeness": "full",
            "has_risk_snapshot": True,
            "annual_snapshot_years": 3,
            "has_fina_indicator": True,
            "has_notice_risk": False,
            "total_mv_yuan": 1.2e10,
            "avg_amount_20d_yuan": 3.5e7,
            "missing_items": [],
        },
    }
    plan = build_integrated_trade_plan(
        {
            "strategy_pack": _base_pack(),
            "trash_filter": trash,
        }
    )
    assert plan["trash_filter"]["trash_risk_score"] == 10
    assert plan["trash_filter"]["trash_risk_flags"][0]["label"].startswith("ROE 为负")
    assert plan["trash_filter"]["trash_data_coverage"]["board_label"] == "主板"
