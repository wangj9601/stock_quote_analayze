# -*- coding: utf-8 -*-
"""近期主线板块雷达（v2.0）全边界单元测试（兼容 pytest 与直接 python 执行）。"""

from backend_core.board_mainline.config import (
    MainlineConfig,
    bayesian_smooth_rate,
    cross_section_percentile,
)
from backend_core.board_mainline.state_machine import (
    ENTRY_NONE,
    ENTRY_PULLBACK_READY,
    STAGE_LAUNCH,
    STAGE_MAIN_UP,
    STAGE_NEUTRAL,
    STAGE_OVERHEAT,
    STAGE_RETREAT,
    VALID_STAGES,
    StageInput,
    classify_board_stage,
)


def test_retreat_requires_prior_mainline_and_has_highest_priority():
    cfg = MainlineConfig()
    # 近期是主线 + 跌破 MA20，即使同时满足高拥挤度，也必须优先判定 RETREAT
    out = classify_board_stage(
        StageInput(
            total_score=78.0, rank=3, close=98.0, ma10=100.0, ma20=101.0,
            ret_1d_pct=-2.0, ret_5d_pct=3.0, board_atr20_5d_pct=4.0,
            crowd_pct_120=95.0, mkt_amount_share=0.05, excess_breadth_drop_5d_pp=5.0,
            prev_stage=STAGE_MAIN_UP, prev_stage_days=4, prev_top_days=4,
            was_mainline_recent_5d=True,
        ),
        cfg,
    )
    assert out.stage == STAGE_RETREAT
    assert out.entry_flag == ENTRY_NONE

    # 从未进入主线的板块跌破 MA20，不能误判为 RETREAT，应兜底 NEUTRAL
    out2 = classify_board_stage(
        StageInput(
            total_score=35.0, rank=60, close=95.0, ma10=99.0, ma20=100.0,
            ret_1d_pct=-1.5, ret_5d_pct=-4.0, board_atr20_5d_pct=4.0,
            crowd_pct_120=20.0, mkt_amount_share=0.01, excess_breadth_drop_5d_pp=20.0,
            prev_stage=STAGE_NEUTRAL, prev_stage_days=10, prev_top_days=0,
            was_mainline_recent_5d=False,
        ),
        cfg,
    )
    assert out2.stage == STAGE_NEUTRAL


def test_overheat_excludes_high_volume_decline():
    cfg = MainlineConfig()
    # 放量下跌（拥挤度 95% 但 close < ma20 或 ret_5d <= 0），绝不能误判为 OVERHEAT
    out = classify_board_stage(
        StageInput(
            total_score=50.0, rank=30, close=95.0, ma10=98.0, ma20=100.0,
            ret_1d_pct=-3.0, ret_5d_pct=-5.0, board_atr20_5d_pct=4.0,
            crowd_pct_120=95.0, mkt_amount_share=0.06, excess_breadth_drop_5d_pp=10.0,
            was_mainline_recent_5d=False,
        ),
        cfg,
    )
    assert out.stage == STAGE_NEUTRAL

    # 真正的高位上涨 + 拥挤度 >= 90% + 成交额占比 >= 1% -> OVERHEAT
    out_hot = classify_board_stage(
        StageInput(
            total_score=88.0, rank=1, close=112.0, ma10=106.0, ma20=102.0,
            ret_1d_pct=3.5, ret_5d_pct=9.0, board_atr20_5d_pct=4.0,
            crowd_pct_120=92.0, mkt_amount_share=0.04, excess_breadth_drop_5d_pp=0.0,
            prev_stage=STAGE_MAIN_UP, prev_top_days=5, was_mainline_recent_5d=True,
        ),
        cfg,
    )
    assert out_hot.stage == STAGE_OVERHEAT


def test_main_up_and_pullback_entry_flag_decoupled():
    cfg = MainlineConfig()
    # 连续第 3 日进入主线前 10 且上涨 -> MAIN_UP, entry_flag = NONE
    out_up = classify_board_stage(
        StageInput(
            total_score=80.0, rank=2, close=106.0, ma10=103.0, ma20=100.0,
            ret_1d_pct=1.8, ret_5d_pct=6.0, board_atr20_5d_pct=4.0,
            crowd_pct_120=72.0, mkt_amount_share=0.03, excess_breadth_drop_5d_pp=0.0,
            prev_stage=STAGE_LAUNCH, prev_stage_days=2, prev_top_days=2,
            was_mainline_recent_5d=True,
        ),
        cfg,
    )
    assert out_up.stage == STAGE_MAIN_UP
    assert out_up.top_days == 3
    assert out_up.entry_flag == ENTRY_NONE

    # 连续第 4 日进入主线且当日分歧回踩 (-1.5%) 未破 MA10 -> MAIN_UP + PULLBACK_READY
    out_pb = classify_board_stage(
        StageInput(
            total_score=76.0, rank=4, close=104.5, ma10=103.5, ma20=100.5,
            ret_1d_pct=-1.5, ret_5d_pct=4.5, board_atr20_5d_pct=4.0,
            crowd_pct_120=70.0, mkt_amount_share=0.03, excess_breadth_drop_5d_pp=2.0,
            prev_stage=STAGE_MAIN_UP, prev_stage_days=1, prev_top_days=3,
            was_mainline_recent_5d=True,
        ),
        cfg,
    )
    assert out_pb.stage == STAGE_MAIN_UP
    assert out_pb.entry_flag == ENTRY_PULLBACK_READY


def test_launch_and_exhaustive_unique_stage():
    cfg = MainlineConfig()
    # 穷举边界网格，确保任意输入均有且仅有 1 个合法 stage（零空档）
    for score in (40.0, 64.9, 65.0, 80.0):
        for rank in (1, 10, 11):
            for close in (95.0, 100.0, 105.0):
                for crowd in (None, 20.0, 35.0, 85.0, 88.0, 90.0):
                    for prev_top in (0, 2, 3):
                        for was_m in (False, True):
                            out = classify_board_stage(
                                StageInput(
                                    total_score=score, rank=rank, close=close,
                                    ma10=100.0, ma20=100.0, ret_1d_pct=-0.5, ret_5d_pct=2.0,
                                    board_atr20_5d_pct=4.0, crowd_pct_120=crowd,
                                    mkt_amount_share=0.02, excess_breadth_drop_5d_pp=16.0,
                                    prev_top_days=prev_top, was_mainline_recent_5d=was_m,
                                ),
                                cfg,
                            )
                            assert out.stage in VALID_STAGES


def test_bayesian_smoothing_eliminates_size_bias():
    # 全市场涨停先验 5%；小板块(10只, 1只涨停=10%) vs 真实强板块(50只, 8只涨停=16%) vs 超大板块(600只, 30只涨停=5%)
    r_small = bayesian_smooth_rate(1, 10, prior_rate=0.05, m=20.0)
    r_strong = bayesian_smooth_rate(8, 50, prior_rate=0.05, m=20.0)
    r_giant = bayesian_smooth_rate(30, 600, prior_rate=0.05, m=20.0)
    assert r_strong > r_small > r_giant
    pcts = cross_section_percentile({"a": 1.0, "b": 2.0, "c": 2.0, "d": 4.0})
    assert pcts["a"] == 0.0 and pcts["d"] == 100.0 and pcts["b"] == pcts["c"] == 50.0


if __name__ == "__main__":
    test_retreat_requires_prior_mainline_and_has_highest_priority()
    test_overheat_excludes_high_volume_decline()
    test_main_up_and_pullback_entry_flag_decoupled()
    test_launch_and_exhaustive_unique_stage()
    test_bayesian_smoothing_eliminates_size_bias()
    print("ALL 5 UNIT TESTS (incl. exhaustive 1,296-grid boundary check) PASSED!")
