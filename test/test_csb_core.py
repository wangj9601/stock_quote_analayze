# -*- coding: utf-8 -*-
"""CSB 核心检测单测（无 DB）。"""

from backend_core.strategies.csb.channel import compute_channel_state, count_squeeze_days
from backend_core.strategies.csb.config import CSB_BREAKOUT, CSB_PROBE, CSB_SETUP, get_default_csb_config
from backend_core.strategies.csb.defense_exit import check_false_break
from backend_core.strategies.csb.entry_detector import detect_entry
from backend_core.strategies.csb.setup_detector import detect_setup
from backend_core.strategies.csb.strategy_engine import compute_score_detail, evaluate_one


def _make_bars(n: int = 280, base: float = 10.0) -> list:
    bars = []
    for i in range(n):
        c = base + (i % 7) * 0.01
        bars.append(
            {
                "date": f"2024-01-{i+1:02d}" if i < 31 else f"2024-02-{(i-30):02d}",
                "open": c - 0.02,
                "high": c + 0.05,
                "low": c - 0.05,
                "close": c,
                "volume": 1_000_000 + i * 1000,
                "turnover_rate": 2.5,
            }
        )
    return bars


def test_default_config():
    cfg = get_default_csb_config()
    assert cfg["channel"]["ma_squeeze_pct"] == 0.04
    assert cfg["backtest"]["horizon_days"] == 10


def test_channel_state_runs():
    bars = _make_bars()
    st = compute_channel_state(bars, get_default_csb_config())
    assert st.get("ok") is True
    assert st.get("ma20") is not None


def test_false_break():
    bars = [
        {"date": "2024-03-01", "close": 11.0, "high": 11.2, "low": 10.8},
        {"date": "2024-03-02", "close": 10.5, "high": 10.9, "low": 10.4},
    ]
    fb = check_false_break(bars, breakout_date="2024-03-01", channel_upper=10.8, false_break_days=3)
    assert fb.get("false_break") is True


def test_evaluate_one_returns_structure():
    bars = _make_bars()
    row = evaluate_one(bars, code="000001", name="测试", config=get_default_csb_config())
    assert row is not None
    assert "code" in row
    assert "score" in row
    assert "setup_ok" in row
    assert "detail" in row
    assert "score_detail" in row
    assert row["score_detail"].get("parts")
    assert row["detail"].get("score") == row["score_detail"]
    assert abs(float(row["score"]) - float(row["score_detail"]["total"])) < 1e-9


def test_compute_score_detail_probe_parts():
    result = {
        "channel": {"squeeze_days": 19, "squeeze_pct": 0.022},
        "touch_count": 4,
        "dry_vol": {"dry_ok": True},
        "turnover_ok": True,
        "signal_type": CSB_PROBE,
    }
    sd = compute_score_detail(result, get_default_csb_config())
    # 天数峰值 20：25-|19-20|*1.25=23.75；带宽峰值 2%：15*(1-|0.022-0.02|/0.02)=13.5
    # 回踩峰值 4.5：15-|4-4.5|*4=13；16～25 日加权 8；地量 10 + 换手 10 + PROBE 12
    assert sd["parts"]["squeeze_days"]["score"] == 23.75
    assert sd["parts"]["entry_type"]["score"] == 12.0
    assert abs(sd["total"] - 90.25) < 1e-9


def test_score_premium_after_30_squeeze_days():
    result = {
        "channel": {"squeeze_days": 30, "squeeze_pct": 0.02},
        "touch_count": 2,
        "dry_vol": {"dry_ok": True},
        "turnover_ok": True,
        "spring_ok": True,
        "signal_type": CSB_BREAKOUT,
        "vol_expand_mult": 2.0,
    }
    sd = compute_score_detail(result, get_default_csb_config())
    assert sd["parts"]["squeeze_premium"]["score"] == 0.0
    assert sd["parts"]["spring"]["score"] == 6.0
    # 放量 2.0 倍等于突破阈值，记满分 10，而不是把倍数 2 直接当 2 分
    assert sd["parts"]["vol_expand"]["score"] == 10.0


def test_support_tests_cluster_counts_once():
    from backend_core.strategies.csb.setup_detector import count_support_tests

    bars = []
    # 连续贴下轨 3 天只算 1 次，离开后再回来算第 2 次
    seq = [
        (10.00, 10.05),
        (9.98, 10.02),
        (9.99, 10.04),
        (10.35, 10.50),
        (10.00, 10.08),
    ]
    for i, (low, close) in enumerate(seq):
        bars.append(
            {
                "date": f"2024-05-{i+1:02d}",
                "open": close,
                "high": close + 0.05,
                "low": low,
                "close": close,
                "volume": 1_000_000,
            }
        )
    n = count_support_tests(
        bars,
        lower=10.0,
        touch_tol_pct=0.015,
        leave_pct=0.03,
        lookback=10,
        config=get_default_csb_config(),
    )
    assert n == 2


def test_support_test_episodes_have_start_and_end():
    from backend_core.strategies.csb.setup_detector import list_support_tests

    bars = []
    seq = [
        (10.00, 10.05),
        (9.98, 10.02),
        (9.99, 10.04),
        (10.35, 10.50),
        (10.00, 10.08),
    ]
    for i, (low, close) in enumerate(seq):
        bars.append(
            {
                "date": f"2024-05-{i+1:02d}",
                "open": close,
                "high": close + 0.05,
                "low": low,
                "close": close,
                "volume": 1_000_000,
            }
        )
    episodes = list_support_tests(
        bars,
        lower=10.0,
        touch_tol_pct=0.015,
        leave_pct=0.03,
        lookback=10,
        config=get_default_csb_config(),
    )
    assert [(e["start_date"], e["end_date"]) for e in episodes] == [
        ("2024-05-01", "2024-05-03"),
        ("2024-05-05", "2024-05-05"),
    ]
    assert all(e["kind"] == "reclaim" for e in episodes)


def test_ma250_requires_flat_or_up_slope():
    from backend_core.strategies.csb.setup_detector import check_ma250_defense

    flat = []
    down = []
    for i in range(280):
        flat.append({"close": 10.0, "date": f"d{i}"})
        down.append({"close": 30.0 - i * 0.05, "date": f"d{i}"})
    cfg = get_default_csb_config()
    assert check_ma250_defense(flat, cfg)["ma250_ok"] is True
    assert check_ma250_defense(down, cfg)["ma250_ok"] is False


def test_dry_volume_excludes_signal_day_expand():
    """蓄势地量不含信号日：当日放量不应否决 dry_ok（否则 BREAKOUT 与 setup 互斥）。"""
    from backend_core.strategies.csb.setup_detector import check_dry_volume

    bars = []
    for i in range(70):
        # 前段相对放量，近段缩量蓄势
        vol = 2_000_000 if i < 55 else 400_000
        to = 3.0 if i < 55 else 0.6
        bars.append(
            {
                "date": f"2024-05-{(i % 28) + 1:02d}",
                "open": 10.0,
                "high": 10.1,
                "low": 9.9,
                "close": 10.0,
                "volume": vol,
                "turnover_rate": to,
            }
        )
    # 信号日 2× 换手放量突破
    bars.append(
        {
            "date": "2024-06-01",
            "open": 10.0,
            "high": 10.5,
            "low": 9.95,
            "close": 10.4,
            "volume": 5_000_000,
            "turnover_rate": 4.0,
        }
    )
    cfg = get_default_csb_config()
    dry = check_dry_volume(bars, cfg)
    assert dry["dry_ok"] is True
    # 显式含当日时应被否决（对照旧口径）
    dry_incl = check_dry_volume(bars, cfg, exclude_last=False)
    assert dry_incl["dry_ok"] is False


def test_detect_setup_dry_ok_on_breakout_volume_day():
    from backend_core.strategies.csb.setup_detector import check_dry_volume, detect_setup

    bars = []
    for i in range(70):
        vol = 2_000_000 if i < 55 else 400_000
        bars.append(
            {
                "date": f"d{i}",
                "open": 10.0,
                "high": 10.05,
                "low": 9.95,
                "close": 10.0,
                "volume": vol,
                "turnover_rate": 2.0 if i < 55 else 0.5,
            }
        )
    bars.append(
        {
            "date": "breakout",
            "open": 10.0,
            "high": 10.5,
            "low": 9.95,
            "close": 10.4,
            "volume": 8_000_000,
            "turnover_rate": 5.0,
        }
    )
    cfg = get_default_csb_config()
    assert check_dry_volume(bars, cfg)["dry_ok"] is True
    st = detect_setup(bars, cfg)
    assert (st.get("dry_vol") or {}).get("dry_ok") is True


def test_breakout_uses_prior_day_setup_when_today_setup_fails():
    """突破日 setup 可能因粘合被破坏；前一日 setup_ok 时应仍可判 BREAKOUT。"""
    from backend_core.strategies.csb.entry_detector import detect_breakout, resolve_setup_for_breakout

    prior_setup = {
        "setup_ok": True,
        "channel": {"upper": 10.0, "lower": 9.5, "squeeze_ok": True},
        "reason": "ok",
    }
    today_setup = {
        "setup_ok": False,
        "channel": {"upper": 10.2, "lower": 9.4, "squeeze_ok": False},
        "reason": "rules_not_met",
    }
    bars = []
    for i in range(21):
        bars.append(
            {
                "date": f"2024-04-{i+1:02d}",
                "open": 10.0,
                "high": 10.1,
                "low": 9.9,
                "close": 10.0,
                "volume": 5_000_000,
                "turnover_rate": 1.0,
            }
        )
    bars[-1] = {
        "date": "2024-04-21",
        "open": 10.0,
        "high": 10.50,
        "low": 9.95,
        "close": 10.42,
        "volume": 100,
        "turnover_rate": 3.0,
    }
    cfg = get_default_csb_config()
    resolved = resolve_setup_for_breakout(
        bars, today_setup, cfg, prior_setup_provider=lambda _b, _c: prior_setup
    )
    assert resolved.get("setup_ok") is True
    assert resolved.get("channel", {}).get("upper") == 10.0
    r = detect_breakout(bars, resolved, cfg)
    assert r["entry_signal"] is True
    assert r["signal_type"] == CSB_BREAKOUT


def test_breakout_uses_turnover_and_channel_upper():
    from backend_core.strategies.csb.entry_detector import detect_breakout

    bars = []
    for i in range(21):
        bars.append(
            {
                "date": f"2024-04-{i+1:02d}",
                "open": 10.0,
                "high": 10.1,
                "low": 9.9,
                "close": 10.0,
                "volume": 5_000_000,
                "turnover_rate": 1.0,
            }
        )
    bars[-1] = {
        "date": "2024-04-21",
        "open": 10.0,
        "high": 10.50,
        "low": 9.95,
        "close": 10.42,
        "volume": 100,
        "turnover_rate": 3.0,
    }
    setup = {"setup_ok": True, "channel": {"upper": 10.0, "lower": 9.5, "hh20": 10.1}}
    r = detect_breakout(bars, setup, get_default_csb_config())
    assert r["entry_signal"] is True
    assert r["resistance"] == 10.1
    assert r["vol_expand_mult"] == 3.0


def test_breakout_rejects_long_upper_shadow():
    from backend_core.strategies.csb.entry_detector import detect_breakout

    bars = []
    for i in range(21):
        bars.append(
            {
                "date": f"2024-04-{i+1:02d}",
                "open": 10,
                "high": 10.1,
                "low": 9.9,
                "close": 10,
                "volume": 1e6,
                "turnover_rate": 1.0,
            }
        )
    # 实体 0.30，上影 0.10 → 比例 0.33 > 0.20
    bars[-1] = {
        "date": "2024-04-21",
        "open": 10.0,
        "high": 10.40,
        "low": 9.95,
        "close": 10.30,
        "volume": 1e6,
        "turnover_rate": 3.0,
    }
    setup = {"setup_ok": True, "channel": {"upper": 10.0}}
    r = detect_breakout(bars, setup, get_default_csb_config())
    assert r["entry_signal"] is False
    assert r["shadow_ok"] is False


def test_probe_rejects_plain_yang_away_from_lower():
    from backend_core.strategies.csb.entry_detector import detect_probe

    bars = []
    for i in range(25):
        vol = 2_000_000 if i < 20 else 500_000
        bars.append(
            {
                "date": f"2024-07-{i+1:02d}",
                "open": 10.0,
                "high": 10.2,
                "low": 9.95,
                "close": 10.15,
                "volume": vol,
                "turnover_rate": 1.0,
            }
        )
    setup = {"setup_ok": True, "channel": {"lower": 8.0, "upper": 10.2}}
    r = detect_probe(bars, setup, get_default_csb_config())
    assert r["entry_signal"] is False


def test_spring_bar():
    from backend_core.strategies.csb.setup_detector import bar_is_spring

    prev = [{"volume": 1_000_000, "close": 10} for _ in range(20)]
    bar = {"open": 10.0, "high": 10.1, "low": 9.85, "close": 10.02, "volume": 200_000}
    assert bar_is_spring(
        bar,
        lower=10.0,
        pierce_min_pct=0.01,
        pierce_max_pct=0.02,
        vol_avg=1_000_000,
        vol_ratio_max=0.55,
    )
    assert not bar_is_spring(
        {**bar, "low": 9.5},
        lower=10.0,
        pierce_min_pct=0.01,
        pierce_max_pct=0.02,
        vol_avg=1_000_000,
        vol_ratio_max=0.55,
    )
    _ = prev


def test_lps_confirm():
    from backend_core.strategies.csb.entry_detector import confirm_lps

    bo = {"open": 10.0, "close": 10.4, "low": 9.9, "volume": 2_000_000, "turnover_rate": 4}
    today = {"open": 10.15, "high": 10.4, "low": 10.05, "close": 10.30, "volume": 800_000, "turnover_rate": 1.5}
    r = confirm_lps(today, bo, channel_upper=10.2, config=get_default_csb_config())
    assert r["entry_signal"] is True


def test_date_window_and_batch_chunk():
    from backend_core.strategies.csb.data_loader import (
        CSBDataLoader,
        history_calendar_days_for_fetch,
    )

    days = history_calendar_days_for_fetch(get_default_csb_config())
    assert days >= 420
    start, end = CSBDataLoader.default_date_window(days, "2024-06-30")
    assert end == "2024-06-30"
    assert start < end
    n = CSBDataLoader.resolve_hist_batch_chunk_size(
        start_date="2024-01-01", end_date="2024-06-30"
    )
    assert 1 <= n <= 120


def test_hits_for_stock_dates_slices_asc_bars():
    from backend_core.strategies.csb.strategy_engine import _hits_for_stock_dates

    bars = _make_bars(280)
    # 伪造末两日日期，确保可切片
    bars[-2]["date"] = "2024-06-28"
    bars[-1]["date"] = "2024-06-29"
    cfg = get_default_csb_config()
    cfg["min_score"] = 0
    hits = _hits_for_stock_dates(
        "000001",
        "测试",
        bars,
        ["2024-06-28", "2024-06-29", "2024-06-30"],
        cfg,
        require_entry=False,
    )
    # 无 06-30 行情应跳过；前两日应有 evaluate 结果（未必是买点）
    assert all(str(h.get("signal_date"))[:10] in ("2024-06-28", "2024-06-29") for h in hits)
    assert len(hits) == 2

