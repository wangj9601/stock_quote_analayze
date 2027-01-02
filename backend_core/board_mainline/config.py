# -*- coding: utf-8 -*-
"""近期主线板块雷达配置与基础数学工具（v2.0）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import FrozenSet

MODEL_VERSION = "v2.0"

# 剔除宽泛指数/资金属性/地域/停更重复类杂项概念（防超大宽泛概念常年霸榜）
EXCLUDED_CONCEPT_NAMES: FrozenSet[str] = frozenset({
    "融资融券", "转融券标的", "深股通", "沪股通", "富时罗素概念", "富时罗素概念股",
    "标普道琼斯A股", "MSCI概念", "证金持股", "汇金持股", "央企国企改革", "国企改革",
    "地方国企改革", "人民币贬值受益", "高股息精选", "同花顺漂亮100", "同花顺中特估100",
    "同花顺果指数", "同花顺出海50", "同花顺新质50", "专精特新", "海峡两岸", "西部大开发",
    "粤港澳大湾区", "长三角一体化", "京津冀一体化", "东北振兴", "新疆振兴",
    "ST板块", "昨日涨停", "昨日连板", "昨日触板", "次新股", "注册制次新股",
})

# 已知重复或停更的板块代码黑名单（如东财/旧码 BK1705 与同花顺 881166 重复）
EXCLUDED_BOARD_CODES: FrozenSet[str] = frozenset({
    "BK1705",
})


@dataclass(frozen=True)
class MainlineConfig:
    board_code_source: str = "tonghuashun"
    min_member_count: int = 10
    max_concept_members: int = 300        # 超过 300 只成分股的超大宽泛概念剔除或降权
    min_kline_days: int = 60              # 少于 60 根日 K 的新概念不参与 120 日分位排名
    coverage_threshold: float = 0.90      # 当日板块 K 线覆盖率门槛，不足则触发成分股合成降级
    bayes_prior_m: float = 20.0           # 贝叶斯收缩先验权重 m（消除小板块极端占比与大板块绝对计数偏差）

    # 主线候选门槛
    top_rank_cutoff: int = 10
    launch_min_score: float = 65.0

    # 拥挤度与过热阈值
    crowd_window_days: int = 120
    overheat_crowd_pct: float = 90.0
    overheat_min_mkt_share: float = 0.01  # 板块成交额至少占全市场 1.0% 才判定过热
    overheat_atr_mult: float = 2.5        # 5日涨幅 > 2.5 * 板块5日波动基准

    # 退潮阈值
    retreat_breadth_drop_pp: float = 15.0  # 5日超额宽度下降 >= 15 个百分点

    # 龙头与中军口径（与 board_roles 统一：80 亿门槛）
    mid_army_min_mv_yi: float = 80.0


def bayesian_smooth_rate(k: int, n: int, prior_rate: float, m: float = 20.0) -> float:
    """
    贝叶斯收缩平滑占比： (k + m * p0) / (n + m)
    同时避免小板块（10只里1只=10%）噪点与大板块（1000只里20只绝对值霸榜）偏差。
    """
    if n <= 0:
        return 0.0
    return (float(k) + m * max(0.0, float(prior_rate))) / (float(n) + m)


def cross_section_percentile(values: dict[str, float]) -> dict[str, float]:
    """将 {key: val} 转为横截面百分位 [0.0, 100.0]，支持并列均分。"""
    if not values:
        return {}
    items = sorted(values.items(), key=lambda kv: kv[1])
    n = len(items)
    if n == 1:
        return {items[0][0]: 50.0}
    out: dict[str, float] = {}
    i = 0
    while i < n:
        j = i
        while j + 1 < n and abs(items[j + 1][1] - items[i][1]) < 1e-12:
            j += 1
        avg_idx = (i + j) / 2.0
        pct = avg_idx / (n - 1) * 100.0
        for k in range(i, j + 1):
            out[items[k][0]] = pct
        i = j + 1
    return out
