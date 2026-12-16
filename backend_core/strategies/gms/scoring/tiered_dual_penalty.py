"""
增强版打分：标准阶梯分 + 可配置减分项。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..models import GMSIndicators
from .penalties import BonusEngine, PenaltyEngine
from .tiered_dual_max import TieredDualMaxScorer

MECHANISM_ID = "tiered_dual_penalty"


class TieredDualPenaltyScorer:
    """GMS 增强版：基础分后减分（并支持可选正向共振加分与减分后重评等级）。"""

    mechanism_id = MECHANISM_ID

    def __init__(self, config: Optional[Dict] = None):
        self.config = config or {}
        self._base = TieredDualMaxScorer(self.config)
        self._penalty_engine = PenaltyEngine(self.config)
        self._bonus_engine = BonusEngine(self.config)

    def calculate(
        self,
        row: Dict[str, Any],
        instant_deviation_series: Optional[List[float]] = None,
    ) -> Optional[GMSIndicators]:
        ind = self._base.calculate(row, instant_deviation_series)
        if ind is None:
            return None
        base_total = float(ind.score_total)
        eval_row = dict(row)
        eval_row.setdefault("score_momentum", ind.score_momentum)
        eval_row.setdefault("score_accumulation", ind.score_accumulation)
        eval_row.setdefault("fz_ratio", ind.fz_ratio)
        eval_row.setdefault("volume_ratio", ind.volume_ratio)
        eval_row.setdefault("delta", ind.delta)
        eval_row.setdefault("instant_deviation", ind.instant_deviation)
        eval_row.setdefault("ratio_d20", ind.ratio_d20)
        eval_row.setdefault("ratio_d1", ind.ratio_d1)
        eval_row.setdefault("d20", ind.d + ind.instant_deviation)

        deduction, details = self._penalty_engine.apply(eval_row)
        addition, bonus_details = self._bonus_engine.apply(eval_row)
        final_total = max(0.0, min(100.0, base_total - deduction + addition))

        ind.score_base_total = base_total
        ind.score_penalty_deduction = deduction
        ind.penalty_details = details
        ind.score_bonus_addition = addition
        ind.bonus_details = bonus_details
        ind.score_total = final_total
        ind.scoring_mechanism = MECHANISM_ID

        scoring_cfg = self.config.get("scoring") or {}
        if scoring_cfg.get("regrade_after_penalty"):
            watch_th = float(scoring_cfg.get("watch_threshold") or 60.0)
            if final_total < watch_th:
                ind.accumulation_grade = ""
                ind.momentum_grade = ""
            else:
                if ind.accumulation_grade == "S" and final_total < self._base.acc_s_threshold:
                    ind.accumulation_grade = "A" if final_total >= self._base.acc_a_threshold else ""
                elif ind.accumulation_grade == "A" and final_total < self._base.acc_a_threshold:
                    ind.accumulation_grade = ""
                if ind.momentum_grade == "全速切入" and final_total < self._base.mom_full_threshold:
                    ind.momentum_grade = "分批买入" if final_total >= self._base.mom_batch_threshold else ""
                elif ind.momentum_grade == "分批买入" and final_total < self._base.mom_batch_threshold:
                    ind.momentum_grade = ""

        return ind

    def __getattr__(self, name: str):
        return getattr(self._base, name)
