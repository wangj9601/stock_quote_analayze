# -*- coding: utf-8 -*-
"""
近期主线板块确定性生命周期状态机（v2.0）。

严格保证：
1. 任意合法输入，有且仅有唯一一个 stage ∈ {RETREAT, OVERHEAT, MAIN_UP, LAUNCH, NEUTRAL}；
2. 优先级严格固定：RETREAT > OVERHEAT > MAIN_UP > LAUNCH > NEUTRAL；
3. 阶段（stage）与当日买点（entry_flag）完全解耦，零空档、零重叠。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from .config import MainlineConfig

STAGE_RETREAT = "RETREAT"
STAGE_OVERHEAT = "OVERHEAT"
STAGE_MAIN_UP = "MAIN_UP"
STAGE_LAUNCH = "LAUNCH"
STAGE_NEUTRAL = "NEUTRAL"

VALID_STAGES = (STAGE_RETREAT, STAGE_OVERHEAT, STAGE_MAIN_UP, STAGE_LAUNCH, STAGE_NEUTRAL)

ENTRY_PULLBACK_READY = "PULLBACK_READY"
ENTRY_NONE = "NONE"

STAGE_LABELS = {
    STAGE_LAUNCH: "🟢 启动期",
    STAGE_MAIN_UP: "🔵 主升期",
    STAGE_OVERHEAT: "🟡 高潮过热(禁追高)",
    STAGE_RETREAT: "🔴 退潮期",
    STAGE_NEUTRAL: "⚪ 中性观察",
}


@dataclass(frozen=True)
class StageInput:
    total_score: float
    rank: int
    close: float
    ma10: Optional[float]
    ma20: Optional[float]
    ret_1d_pct: float
    ret_5d_pct: float
    board_atr20_5d_pct: Optional[float]   # 板块 20 日均幅折算 5 日波动基准（%）
    crowd_pct_120: Optional[float]        # 120 日成交额占比分位 [0, 100]
    mkt_amount_share: float               # 当日板块成交额 / 全市场总成交额（如 0.035 表示 3.5%）
    excess_breadth_drop_5d_pp: float      # 近 5 日相对全市场超额宽度下降百分点（正数表示下降）
    prev_stage: Optional[str] = None
    prev_stage_days: int = 0
    prev_top_days: int = 0                # 截至昨日连续进入主线候选天数
    was_mainline_recent_5d: bool = False  # 近 5 日是否曾进入主线候选（RETREAT 前置条件）


@dataclass(frozen=True)
class StageOutput:
    stage: str
    stage_label: str
    top_days: int
    stage_days: int
    entry_flag: str
    reasons: List[str] = field(default_factory=list)


def classify_board_stage(inp: StageInput, cfg: MainlineConfig = MainlineConfig()) -> StageOutput:
    """确定性状态机：按 RETREAT > OVERHEAT > MAIN_UP > LAUNCH > NEUTRAL 判定唯一状态。"""
    is_top_today = (inp.rank > 0 and inp.rank <= cfg.top_rank_cutoff and inp.total_score >= cfg.launch_min_score)
    top_days = (inp.prev_top_days + 1) if is_top_today else 0

    above_ma10 = (inp.ma10 is not None and inp.close >= inp.ma10)
    below_ma10 = (inp.ma10 is not None and inp.close < inp.ma10)
    above_ma20 = (inp.ma20 is not None and inp.close >= inp.ma20)
    below_ma20 = (inp.ma20 is not None and inp.close < inp.ma20)

    reasons: List[str] = []
    stage: str = STAGE_NEUTRAL
    entry_flag: str = ENTRY_NONE

    # 1. RETREAT（退潮期）：仅对近期曾为主线的板块判定
    retreat_hit = False
    if inp.was_mainline_recent_5d or inp.prev_stage in (STAGE_LAUNCH, STAGE_MAIN_UP, STAGE_OVERHEAT):
        if below_ma20:
            retreat_hit = True
            reasons.append("收盘跌破MA20")
        elif below_ma10 and inp.excess_breadth_drop_5d_pp >= cfg.retreat_breadth_drop_pp:
            retreat_hit = True
            reasons.append(f"跌破MA10且超额宽度5日骤降{inp.excess_breadth_drop_5d_pp:.1f}pp")

    if retreat_hit:
        stage = STAGE_RETREAT
    else:
        # 2. OVERHEAT（高潮过热期）：必须处于高位或上涨（彻底排除放量下跌误判）
        overheat_hit = False
        if above_ma20 and inp.ret_5d_pct > 0 and inp.mkt_amount_share >= cfg.overheat_min_mkt_share:
            if inp.crowd_pct_120 is not None and inp.crowd_pct_120 >= cfg.overheat_crowd_pct:
                overheat_hit = True
                reasons.append(f"120日拥挤度分位{inp.crowd_pct_120:.1f}%>=90%")
            elif inp.board_atr20_5d_pct and inp.board_atr20_5d_pct > 0 and inp.ret_5d_pct > cfg.overheat_atr_mult * inp.board_atr20_5d_pct:
                overheat_hit = True
                reasons.append(f"5日涨幅{inp.ret_5d_pct:.1f}%超波动率基准{cfg.overheat_atr_mult}倍")

        if overheat_hit:
            stage = STAGE_OVERHEAT
        elif is_top_today and top_days >= 3:
            # 3. MAIN_UP（主升期）：连续 >=3 天位列主线候选且未退潮/过热
            stage = STAGE_MAIN_UP
            reasons.append(f"连续{top_days}日位列主线前{cfg.top_rank_cutoff}")
            # 独立买点标记：分歧回踩低吸（收阴或小幅震荡在 [-3%, 0%] 且未破 MA10）
            if -3.0 <= inp.ret_1d_pct <= 0.0 and above_ma10:
                entry_flag = ENTRY_PULLBACK_READY
                reasons.append("当日分歧回踩未破MA10")
        elif is_top_today and above_ma20:
            # 4. LAUNCH（启动期）：新晋主线候选，站上 MA20 且拥挤度处于合理区间 [35, 85]（无120日分位时放行）
            crowd_ok = (inp.crowd_pct_120 is None) or (35.0 <= inp.crowd_pct_120 <= 85.0)
            if crowd_ok:
                stage = STAGE_LAUNCH
                reasons.append(f"新晋主线第{inp.rank}名(分={inp.total_score:.1f})且站上MA20")
            else:
                stage = STAGE_NEUTRAL
                reasons.append(f"拥挤度分位{inp.crowd_pct_120:.1f}%不在启动健康区[35,85]")
        else:
            # 5. NEUTRAL（中性观察兜底）
            stage = STAGE_NEUTRAL
            if not is_top_today:
                reasons.append("未达主线前10或分数门槛")
            elif not above_ma20:
                reasons.append("未站上MA20")

    stage_days = (inp.prev_stage_days + 1) if (inp.prev_stage == stage) else 1
    return StageOutput(
        stage=stage,
        stage_label=STAGE_LABELS[stage],
        top_days=top_days,
        stage_days=stage_days,
        entry_flag=entry_flag,
        reasons=reasons,
    )
