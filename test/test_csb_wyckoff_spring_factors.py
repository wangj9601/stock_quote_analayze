# -*- coding: utf-8 -*-
"""CSB 威科夫涨跌量比、多日 Spring 洗盘及回测因子分桶单测。"""

from backend_core.strategies.csb.backtest_factor_report import (
    build_factor_buckets,
    flatten_score_factors,
)
from backend_core.strategies.csb.config import get_default_csb_config
from backend_core.strategies.csb.setup_detector import (
    compute_wyckoff_accum,
    find_multi_day_springs,
)
from backend_core.strategies.csb.strategy_engine import evaluate_one


def _bar(day: int, o: float, h: float, l: float, c: float, v: float, to: float = 2.0):
    return {
        "date": f"2024-06-{day:02d}",
        "open": o,
        "high": h,
        "low": l,
        "close": c,
        "volume": v,
        "turnover_rate": to,
    }


def test_wyckoff_accum_ratio_and_optional_gate():
    bars = []
    # 前 10 根：5 阳线(量 200)、5 阴线(量 100) -> 均量比 2.0
    for i in range(1, 11):
        if i % 2 == 1:
            bars.append(_bar(i, 10.0, 10.2, 9.95, 10.15, 200.0))
        else:
            bars.append(_bar(i, 10.15, 10.2, 9.95, 10.0, 100.0))
    # 最后一根（当日）大阴线放天量，exclude_last=True 时不应污染通道统计
    bars.append(_bar(11, 10.5, 10.5, 9.5, 9.6, 10_000.0))

    cfg_default = get_default_csb_config()
    w = compute_wyckoff_accum(bars, cfg_default, exclude_last=True)
    assert w["up_days"] == 5
    assert w["down_days"] == 5
    assert abs(float(w["up_down_vol_ratio"]) - 2.0) < 1e-6
    assert w["wyckoff_ok"] is True

    # 开启门槛：要求 >= 2.2 应不通过
    cfg_strict = get_default_csb_config()
    cfg_strict["wyckoff"]["min_up_down_vol_ratio"] = 2.2
    w_strict = compute_wyckoff_accum(bars, cfg_strict, exclude_last=True)
    assert w_strict["wyckoff_ok"] is False


def test_find_multi_day_springs_recover_within_window():
    lower = 10.0
    bars = [
        _bar(1, 10.1, 10.2, 10.05, 10.15, 100.0),
        _bar(2, 10.1, 10.15, 9.85, 9.90, 120.0),   # 跌破下轨 1.5%，当日未收回
        _bar(3, 9.90, 9.98, 9.82, 9.95, 110.0),    # 次日仍未收回
        _bar(4, 9.96, 10.12, 9.94, 10.08, 180.0),  # 第 2 日反包站回下轨之上
        _bar(5, 10.08, 10.2, 10.02, 10.15, 130.0),
        _bar(6, 10.15, 10.5, 10.10, 10.45, 300.0),  # 当日（被 exclude_last 排除）
    ]
    events = find_multi_day_springs(bars, lower=lower, config=get_default_csb_config(), exclude_last=True)
    assert len(events) == 1
    assert events[0]["break_date"] == "2024-06-02"
    assert events[0]["recover_date"] == "2024-06-04"
    assert events[0]["recover_bars"] == 2
    assert abs(float(events[0]["pierce_pct"]) - 0.018) < 1e-4


def test_find_multi_day_springs_rejects_deep_breakdown():
    lower = 10.0
    bars = [
        _bar(1, 10.1, 10.2, 10.05, 10.15, 100.0),
        _bar(2, 10.0, 10.05, 9.0, 9.2, 500.0),     # 跌破 10% > multi_day_pierce_max_pct(8%)
        _bar(3, 9.2, 10.1, 9.1, 10.05, 400.0),
        _bar(4, 10.05, 10.2, 10.0, 10.15, 200.0),
    ]
    events = find_multi_day_springs(bars, lower=lower, config=get_default_csb_config(), exclude_last=True)
    assert events == []


def test_evaluate_one_and_factor_buckets_include_new_factors():
    bars = []
    for i in range(280):
        c = 10.0 + (i % 5) * 0.01
        is_up = (i % 2 == 0)
        o = c - 0.03 if is_up else c + 0.03
        v = 1_500_000.0 if is_up else 1_000_000.0
        bars.append(
            {
                "date": f"2024-{(i // 28) + 1:02d}-{(i % 28) + 1:02d}",
                "open": o,
                "high": max(o, c) + 0.02,
                "low": min(o, c) - 0.02,
                "close": c,
                "volume": v,
                "turnover_rate": 2.0,
            }
        )
    row = evaluate_one(bars, code="000001", name="测试", config=get_default_csb_config())
    assert row is not None
    assert row.get("up_down_vol_ratio") is not None
    assert abs(float(row["up_down_vol_ratio"]) - 1.5) < 1e-4
    assert "multi_day_spring_ok" in row

    flat = flatten_score_factors(row)
    assert abs(float(flat["up_down_vol_ratio"]) - 1.5) < 1e-4
    assert isinstance(flat["multi_day_spring_ok"], bool)

    # 验证新因子与天量分桶
    details = [
        {"vol_expand_mult": 2.1, "up_down_vol_ratio": 1.45, "multi_day_spring_ok": True, "hit_target": True, "pnl_pct": 5.0, "max_gain_pct": 8.0},
        {"vol_expand_mult": 4.2, "up_down_vol_ratio": 0.85, "multi_day_spring_ok": False, "hit_target": False, "pnl_pct": -3.0, "max_gain_pct": 1.0},
    ]
    buckets = build_factor_buckets(details)
    vol_labels = {b["bucket"] for b in buckets["vol_expand_mult"]["bins"]}
    assert "[1.6,2.8)" in vol_labels
    assert "≥3.5(天量)" in vol_labels

    rv_labels = {b["bucket"] for b in buckets["up_down_vol_ratio"]["bins"]}
    assert "<1.0(跌放涨缩)" in rv_labels
    assert "≥1.3(强吸筹)" in rv_labels

    mds_labels = {b["bucket"] for b in buckets["multi_day_spring_ok"]["bins"]}
    assert "有多日Spring" in mds_labels
    assert "无多日Spring" in mds_labels


def test_v3_wyckoff_spring_config_and_all_up_bars_and_poc_bucket():
    from backend_core.strategies.csb.config import get_csb_v3_wyckoff_spring_config

    cfg = get_csb_v3_wyckoff_spring_config()
    assert cfg["wyckoff"]["min_up_down_vol_ratio"] == 0.9
    assert cfg["spring"]["require_multi_day_spring"] is True
    assert cfg["spring"]["include_multi_day_in_spring_ok"] is True

    # 全阳线无阴线时，开启门槛仍应视为需求占优通过
    all_up = [_bar(i, 10.0, 10.2, 9.95, 10.15, 100.0) for i in range(1, 15)]
    w = compute_wyckoff_accum(all_up, cfg, exclude_last=True)
    assert w["wyckoff_ok"] is True

    # POC 偏离度分桶
    details = [
        {"poc_dist_pct": 0.015, "hit_target": True, "pnl_pct": 4.0, "max_gain_pct": 7.0},
        {"poc_dist_pct": 0.08, "hit_target": False, "pnl_pct": -5.0, "max_gain_pct": 1.0},
    ]
    buckets = build_factor_buckets(details)
    poc_labels = {b["bucket"] for b in buckets["poc_dist_pct"]["bins"]}
    assert "≤3%(强重合)" in poc_labels
    assert ">6%(偏离)" in poc_labels
