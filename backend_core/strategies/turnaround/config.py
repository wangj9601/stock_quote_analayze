# -*- coding: utf-8 -*-
"""困境反转（Turnaround）独立策略配置与常量定义。

完全独立于 SMC / CSB / URT / DBLB 等其他策略模块，不共享配置表或信号状态。
"""

from __future__ import annotations

import copy
from typing import Any, Dict, Optional

# 策略标识与信号阶段常量
STRATEGY_CODE = "TURNAROUND"

SIGNAL_WATCH = "TURNAROUND_WATCH"                # 底部吸筹观察（箱体+放量滞跌）
SIGNAL_SPRING = "TURNAROUND_SPRING"              # Spring 流动性扫荡收回
SIGNAL_CHOCH_CONFIRM = "TURNAROUND_CHOCH_CONFIRM"  # 右侧看涨 CHoCH + 位移确认
SIGNAL_OB_RETEST = "TURNAROUND_OB_RETEST"        # CHoCH 后缩量回踩 OB 企稳确认

SIGNAL_STAGE_LABELS_ZH: Dict[str, str] = {
    SIGNAL_WATCH: "底部吸筹观察",
    SIGNAL_SPRING: "震仓收回观察",
    SIGNAL_CHOCH_CONFIRM: "右侧CHoCH确认",
    SIGNAL_OB_RETEST: "回踩OB确认买点",
}

SIGNAL_STAGE_PRIORITY: Dict[str, int] = {
    SIGNAL_OB_RETEST: 4,
    SIGNAL_CHOCH_CONFIRM: 3,
    SIGNAL_SPRING: 2,
    SIGNAL_WATCH: 1,
}

# 默认筛查参数（面向 A 股主板日线）
DEFAULT_TURNAROUND_CONFIG: Dict[str, Any] = {
    # ---------------- 标的池范围 ----------------
    "market_type": "CN",
    "cn_board_segments": ["MAIN"],  # 默认聚焦 A 股主板，可设为 ["MAIN", "SZ_SME", "CYB"] 或 ["ALL"]
    "exclude_st": True,
    "min_listing_bars": 200,        # 最少有效交易日 K 线数（避免次新股）
    "min_avg_amount_20d": 3e7,      # 近 20 日均成交额下限（3000 万元，过滤流动性枯竭标的）

    # ---------------- 第一层：基本面硬排雷 ----------------
    "notice_lookback_days": 180,
    "min_annual_revenue_yuan": 4e8,     # 主板默认安全垫（给 3 亿退市红线留安全垫）
    "board_min_annual_revenue_yuan": {  # 分板块安全垫（主板4亿 / 双创1.5亿 / 北交0.8亿）
        "MAIN": 4.0e8,
        "CYB": 1.5e8,
        "KCB": 1.5e8,
        "BJ": 0.8e8,
    },
    "max_pledge_ratio_pct": 60.0,       # 可选扩展字段：大股东质押率 <= 60%
    "max_goodwill_equity_ratio_pct": 30.0,  # 可选扩展字段：商誉/净资产 <= 30%
    "max_debt_ratio_pct": 65.0,         # 可选扩展字段：资产负债率 <= 65%
    "max_cash_debt_suspect_ratio": 0.25,  # 可选扩展字段：存贷双高判定辅助阈值（货币资金/总资产 与 有息负债/总资产 同时 >= 该值）
    "reject_on_high_risk_notice": True,
    "reject_on_audit_switch_notice": True,

    # ---------------- 第二层：基本面困境拐点 ----------------
    "require_fina_record": False,       # 若本地库暂无某只股票财务记录，是否直接剔除（默认 False，降级并标注）
    "min_q_sales_yoy_floor": -35.0,     # 单季营收同比底线（避免主业完全崩塌）
    "severe_sales_drop_yoy": -20.0,     # 营收大幅下滑警戒线
    "min_gross_margin_pct": 0.0,        # 可选扩展字段：毛利率底线（剔除长期负毛利）
    "require_positive_ocf_if_present": True,  # 若传入经营现金流且为负，扣分/剔除开关
    "strict_reject_negative_ocf": False,
    "fina_periods_lookback": 4,         # 读取最近 N 期财报判断环比/同比改善拐点

    # ---------------- 第三层：威科夫 + SMC 盘面结构 ----------------
    "long_lookback_bars": 250,          # 长周期高点回看（约 1 年，支持 250~500）
    "min_drawdown_pct": 35.0,           # 相对长周期高点的最小回撤（%）
    "range_bars": 80,                   # 吸筹箱体观察窗口（约 4 个月）
    "prior_decline_bars": 60,           # 箱体前的下跌对照窗口（用于量能对比）
    "max_range_amplitude_pct": 35.0,    # 箱体最大振幅 (HH-LL)/LL（%）
    "min_range_amplitude_pct": 8.0,     # 剔除完全死水无波动横盘（%）
    "min_accumulation_vol_ratio": 1.05, # 箱体均量 / 前期下跌均量，判断是否有资金承接换手
    "max_close_below_range_pct": 3.0,   # 当前收盘允许短暂低于箱体下沿的最大幅度（%）

    # 威科夫：努力与结果
    "stopping_vol_mult": 1.4,           # 放量滞跌成交量倍数（相对 20 日均量）
    "stopping_lower_shadow_ratio": 0.45,  # 放量滞跌下影线占整根振幅比例
    "climax_spike_vol_mult": 4.0,       # 脉冲出货检测：单日放量倍数
    "climax_spike_body_pct": 6.0,       # 脉冲出货检测：单日涨幅阈值（%）
    "reject_recent_pump_dump": True,    # 剔除近期明显脉冲诱多并跌回起点的股票
    "pump_dump_lookback_bars": 30,

    # SMC：分形 / Spring / CHoCH / Displacement / OB
    "fractal_window": 2,                # 分形左右各 N 根 K 线
    "spring_lookback_bars": 35,         # Spring 扫荡回看窗口
    "spring_max_reclaim_bars": 3,       # 跌破前低后需在 N 日内收回
    "spring_min_pierce_pct": 0.3,       # 跌破前低的最小幅度（过滤微噪声）
    "spring_max_pierce_pct": 12.0,      # 跌破前低的最大幅度（避免真实破位）
    "spring_reclaim_vol_mult": 1.1,     # 收回时相对 20 日均量的最低倍数
    "choch_lookback_bars": 30,          # 看涨 CHoCH 有效窗口
    "choch_displacement_body_pct": 2.5, # 有效位移：突破 K 线实体涨幅或 3 日累计位移门槛（%）
    "choch_close_pos_min": 0.6,         # 突破 K 线收盘位于日内振幅的最低分位（防长上影假突破）
    "ob_retest_tolerance_pct": 3.5,     # 回踩 OB 上沿/箱体上沿的容差（%）
    "pullback_vol_shrink_ratio": 0.75,  # 回踩均量 / 突破均量上限（供应枯竭确认）

    # 近似筹码分布（价格-成交量分桶）
    "chip_bins": 30,
    "chip_recent_bars": 60,
    "chip_prior_bars": 120,

    # ---------------- 筛选输出与门槛 ----------------
    "min_total_score": 45.0,            # 最低综合得分门槛（0~100）
    "min_stage": SIGNAL_WATCH,          # 默认保留吸筹观察及以上，可设为 SIGNAL_SPRING / SIGNAL_CHOCH_CONFIRM / SIGNAL_OB_RETEST
    "max_results": 50,
}


def merge_turnaround_config(overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """合并用户覆盖参数与默认配置，返回新字典（不修改全局默认）。"""
    cfg = copy.deepcopy(DEFAULT_TURNAROUND_CONFIG)
    if overrides:
        for k, v in overrides.items():
            if v is not None:
                cfg[k] = copy.deepcopy(v)
    return cfg


def signal_stage_label_zh(stage: Optional[str]) -> str:
    key = str(stage or "").strip()
    return SIGNAL_STAGE_LABELS_ZH.get(key, key or "未达标")
