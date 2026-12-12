"""成交口径、GMS 方向硬条件、URT 结构失效、CSB 带状评分。"""

from backend_core.strategies.csb.config import get_default_csb_config
from backend_core.strategies.csb.strategy_engine import compute_score_detail
from backend_core.strategies.execution import (
    cap_loss_stop,
    gap_up_exceeds,
    unfillable_limit_up,
)
from backend_core.strategies.gms.models import GMSIndicators
from backend_core.strategies.gms.signal_detector import GMSSignalDetector
from backend_core.strategies.urt.risk_tags import evaluate_structure_hard_gate


def test_limit_up_open_is_not_fillable_and_gap_is_skipped():
    bar = {"open": 11.0, "high": 11.0, "low": 11.0, "close": 11.0}
    assert unfillable_limit_up("000001", 10.0, bar) is True
    assert unfillable_limit_up("300001", 10.0, bar) is False
    assert gap_up_exceeds(10.0, 10.4, 0.03) is True
    assert gap_up_exceeds(10.0, 10.2, 0.03) is False


def test_loss_cap_keeps_tighter_stop():
    assert abs(cap_loss_stop(10.0, 9.0, 0.06) - 9.4) < 1e-9
    assert cap_loss_stop(10.0, 9.7, 0.06) == 9.7


def test_gms_grade_does_not_skip_direction():
    ind = GMSIndicators(
        code="000001",
        date="2026-04-22",
        market_type="CN",
        delta=0.2,
        d=10.0,
        ratio_d20=0.01,
        ratio_d1=0.01,
        instant_deviation=-0.2,
        rising_days=12,
        falling_days=8,
        avg_volume_20d=100.0,
        current_volume=70.0,
        volume_ratio=0.7,
        score_accumulation=90.0,
        accumulation_grade="S",
        momentum_grade="",
    )
    assert GMSSignalDetector({}).detect_left_buy(ind) is False


def test_urt_missing_kde_blocks_buy():
    gate = evaluate_structure_hard_gate(
        {"kde_ok": False},
        {"structure_rr_hard_gate_enabled": True},
        price=10.0,
    )
    assert gate["blocked"] is True
    assert "结构无效" in gate["reasons"]


def test_csb_score_peaks_mid_squeeze_not_longest():
    cfg = get_default_csb_config()
    mid = compute_score_detail(
        {
            "channel": {"squeeze_days": 20, "squeeze_pct": 0.02},
            "touch_count": 4,
            "signal_type": "CSB_PROBE",
        },
        cfg,
    )
    long = compute_score_detail(
        {
            "channel": {"squeeze_days": 40, "squeeze_pct": 0.02},
            "touch_count": 4,
            "signal_type": "CSB_PROBE",
        },
        cfg,
    )
    assert mid["parts"]["squeeze_premium"]["score"] == 8.0
    assert long["parts"]["squeeze_premium"]["score"] == 0.0
    assert mid["parts"]["squeeze_days"]["score"] > long["parts"]["squeeze_days"]["score"]


def test_slot_book_does_not_compound_overlapping_full_positions():
    from backend_core.strategies.execution import simulate_slot_book

    overlap = [
        {"code": "a", "entry_date": "2024-01-02", "exit_date": "2024-01-10", "pnl_pct": 0.10},
        {"code": "b", "entry_date": "2024-01-03", "exit_date": "2024-01-11", "pnl_pct": 0.20},
    ]
    book = simulate_slot_book(overlap, position_fraction=1.0, max_positions=5)
    assert overlap[0]["book_accepted"] is True
    assert overlap[1]["book_accepted"] is False
    assert book["skipped"] == 1
    assert abs(book["total_return"] - 0.10) < 1e-9

    same_day = [
        {"code": "a", "entry_date": "2024-01-02", "exit_date": "2024-01-10", "pnl_pct": 0.10},
        {"code": "b", "entry_date": "2024-01-02", "exit_date": "2024-01-10", "pnl_pct": 0.20},
    ]
    capped = simulate_slot_book(same_day, position_fraction=0.4, max_positions=1)
    assert same_day[0]["book_accepted"] is True
    assert same_day[1]["book_accepted"] is False
    assert abs(capped["total_return"] - 0.04) < 1e-9

    sequential = [
        {"code": "a", "entry_date": "2024-01-02", "exit_date": "2024-01-05", "pnl_pct": 0.10},
        {"code": "b", "entry_date": "2024-01-06", "exit_date": "2024-01-10", "pnl_pct": 0.10},
    ]
    rolled = simulate_slot_book(sequential, position_fraction=1.0, max_positions=1)
    assert sequential[0]["book_accepted"] is True
    assert sequential[1]["book_accepted"] is True
    assert abs(rolled["total_return"] - 0.21) < 1e-9


def test_asof_market_value_ignores_today_share_count():
    from backend_core.strategies.sbbr.config import get_default_sbbr_config
    from backend_core.strategies.sbbr.size_filter import (
        evaluate_size,
        finalize_share_info,
        market_value_yi,
    )

    assert abs(market_value_yi(8_000_000_000) - 80) < 1e-9
    cfg = get_default_sbbr_config()
    # 今天股本若拿去乘旧收盘价会得到几千亿，信号日市值仍是 80 亿。
    row = evaluate_size(
        total_shares=50_000_000_000,
        free_float_shares=None,
        close=10.0,
        config=cfg,
        total_mv_yi=80,
    )
    assert row["size_ok"] is True
    assert abs(row["total_mv"] - 80) < 1e-6

    missing = {"total_shares": 1e9, "free_float_shares": 1e9, "shares_source": "basic_info"}
    finalize_share_info(missing, "2020-01-02")
    assert missing["total_shares"] is None
    assert missing["shares_source"] == "missing_asof"
    kept = {"total_shares": 1e9, "total_mv_yi": 80, "shares_source": "basic_info"}
    finalize_share_info(kept, "2020-01-02")
    assert kept["total_shares"] == 1e9
    assert kept["shares_source"] == "realtime_asof"
