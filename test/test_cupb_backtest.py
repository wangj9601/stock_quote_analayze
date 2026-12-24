# -*- coding: utf-8 -*-
"""scripts/backtest_cupb.py 核心纯函数单测。"""

from scripts.backtest_cupb import (
    _bucket_cup_depth,
    _bucket_handle_retrace,
    _bucket_pivot,
    deduplicate_signals,
    evaluate_signal_returns,
    summarize_buckets,
)


def test_deduplicate_signals():
    sigs = [
        {"code": "000001", "confirm_date": "2026-01-05"},
        {"code": "000001", "confirm_date": "2026-01-10"},  # 5 天内去重
        {"code": "000001", "confirm_date": "2026-02-01"},  # 超过 20 天保留
        {"code": "000002", "confirm_date": "2026-01-06"},
    ]
    out = deduplicate_signals(sigs, dedup_days=20)
    assert [(r["code"], r["confirm_date"]) for r in out] == [
        ("000001", "2026-01-05"),
        ("000001", "2026-02-01"),
        ("000002", "2026-01-06"),
    ]


def test_evaluate_signal_returns_and_summarize():
    sig = {
        "code": "000001",
        "name": "平安银行",
        "trade_date": "2026-01-01",
        "confirm_date": "2026-01-01",
        "rim": 10.0,
        "handle_low_price": 9.5,
        "cup_depth_pct": 20.0,
        "handle_retrace_pct": 25.0,
        "grade": "A",
        "volume_score": 4,
    }
    bars = [
        {"date": "2026-01-01", "low": 9.9, "close": 10.2},
        {"date": "2026-01-02", "low": 9.8, "close": 10.5},
        {"date": "2026-01-03", "low": 9.4, "close": 10.8},  # 破柄低 9.5
        {"date": "2026-01-04", "low": 10.6, "close": 11.22},
    ]
    res = evaluate_signal_returns(sig, bars, horizons=(2, 3))
    assert res is not None
    assert res["dist_to_rim_pct"] == 2.0
    assert res["ret_2d"] == round((10.8 / 10.2 - 1) * 100, 2)
    assert res["break_handle_2d"] is True
    assert res["ret_3d"] == round((11.22 / 10.2 - 1) * 100, 2)
    assert res["mdd_3d"] == round((9.4 / 10.2 - 1) * 100, 2)

    summary = summarize_buckets([res], key_fn=lambda r: r["grade"], horizons=(2, 3))
    assert len(summary) == 1
    assert summary[0]["bucket"] == "A"
    assert summary[0]["win_3d"] == 100.0
    assert summary[0]["brk_rate_2d"] == 100.0


def test_buckets():
    assert _bucket_cup_depth(20) == "12-25%"
    assert _bucket_cup_depth(30) == "25-33%"
    assert _bucket_cup_depth(40) == "33-45%"
    assert _bucket_handle_retrace(20) == "15-30%"
    assert _bucket_pivot({"extended_pivot": True}) == "extended(>5%)"
    assert _bucket_pivot({"extended_pivot": False}) == "in_pivot(<=5%)"
    assert _bucket_pivot({"dist_to_rim_pct": 6.2}) == "extended(>5%)"
    assert _bucket_pivot({"dist_to_rim_pct": 3.1}) == "in_pivot(<=5%)"
