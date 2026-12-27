# -*- coding: utf-8 -*-
"""困境反转独立策略：四层漏斗编排器与对外入口。"""

from __future__ import annotations

import argparse
import json
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy.orm import Session

from .config import (
    SIGNAL_STAGE_PRIORITY,
    SIGNAL_WATCH,
    STRATEGY_CODE,
    merge_turnaround_config,
)
from .data_loader import TurnaroundDataLoader
from .fundamental_filter import evaluate_turnaround_fundamentals
from .wyckoff_smc_detector import detect_wyckoff_smc_structure


class TurnaroundScreener:
    """困境反转选股筛查器（独立运行，不修改数据库，不依赖其他策略）。"""

    def __init__(
        self,
        config: Optional[Dict[str, Any]] = None,
        loader: Optional[TurnaroundDataLoader] = None,
    ) -> None:
        self.cfg = merge_turnaround_config(config)
        self.loader = loader or TurnaroundDataLoader()

    def screen_single(
        self,
        *,
        code: str,
        name: str,
        bars: Sequence[Dict[str, Any]],
        industry: str = "",
        fina_history: Optional[Sequence[Dict[str, Any]]] = None,
        notices: Optional[Sequence[Dict[str, Any]]] = None,
        extra_metrics: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """对单只股票执行完整四层评估（纯函数入口，便于回测/单测/外部调用）。"""
        fund = evaluate_turnaround_fundamentals(
            name=name,
            code=code,
            fina_history=fina_history,
            notices=notices,
            extra_metrics=extra_metrics,
            cfg=self.cfg,
        )
        if not fund["passed"]:
            return {
                "code": code,
                "name": name,
                "industry": industry,
                "passed": False,
                "blocked_layer": "fundamental_veto",
                "reject_reasons": fund["veto_reasons"],
                "fundamental": fund,
                "technical": None,
                "total_score": 0.0,
            }

        tech = detect_wyckoff_smc_structure(bars, self.cfg)
        if not tech["passed"]:
            return {
                "code": code,
                "name": name,
                "industry": industry,
                "passed": False,
                "blocked_layer": "wyckoff_smc_structure",
                "reject_reasons": [tech.get("reject_reason") or "盘面结构不符"],
                "fundamental": fund,
                "technical": tech,
                "total_score": 0.0,
            }

        total_score = round(min(100.0, float(fund["score"]) + float(tech["score"])), 2)
        min_score = float(self.cfg.get("min_total_score", 45.0))
        min_stage = str(self.cfg.get("min_stage") or SIGNAL_WATCH)
        stage_ok = SIGNAL_STAGE_PRIORITY.get(str(tech["stage"]), 0) >= SIGNAL_STAGE_PRIORITY.get(min_stage, 0)

        passed = total_score >= min_score and stage_ok
        reject_reasons: List[str] = []
        blocked_layer = None
        if not stage_ok:
            blocked_layer = "stage_threshold"
            reject_reasons.append(f"信号阶段未达标（当前{tech['stage']}，要求至少{min_stage}）")
        elif total_score < min_score:
            blocked_layer = "score_threshold"
            reject_reasons.append(f"综合得分未达门槛（{total_score:.1f} < {min_score:.1f}）")

        return {
            "strategy_code": STRATEGY_CODE,
            "code": code,
            "name": name,
            "industry": industry,
            "passed": passed,
            "blocked_layer": blocked_layer,
            "reject_reasons": reject_reasons,
            "stage": tech["stage"],
            "stage_label": tech["stage_label"],
            "total_score": total_score,
            "fundamental_score": fund["score"],
            "accum_score": tech["accum_score"],
            "smc_score": tech["smc_score"],
            "reasons": list(fund["reasons"]) + list(tech["reasons"]),
            "risk_notes": list(fund["risk_notes"]) + list(tech["risk_notes"]),
            "missing_fields": fund["missing_fields"],
            "risk_plan": tech["risk_plan"],
            "metrics": tech["metrics"],
            "smc": tech["smc"],
            "fundamental": fund,
        }

    def screen_db(
        self,
        db: Session,
        *,
        asof_date: Optional[str] = None,
        stock_codes: Optional[Sequence[str]] = None,
        chunk_size: int = 200,
    ) -> Dict[str, Any]:
        """从本地只读数据库批量执行困境反转筛查，返回漏斗统计与排序结果。"""
        ref_date = asof_date[:10] if asof_date else self.loader.latest_trade_date(db)
        if not ref_date:
            return {
                "strategy_code": STRATEGY_CODE,
                "asof_date": None,
                "funnel_stats": {"universe": 0, "passed": 0},
                "results": [],
                "error": "本地 historical_quotes 无可用交易日期",
            }

        universe = self.loader.list_universe(
            db,
            asof_date=ref_date,
            stock_codes=stock_codes,
            cn_board_segments=self.cfg.get("cn_board_segments"),
            exclude_st=bool(self.cfg.get("exclude_st", True)),
        )

        funnel = {
            "universe": len(universe),
            "fundamental_veto": 0,
            "wyckoff_smc_reject": 0,
            "stage_or_score_reject": 0,
            "passed": 0,
            "stage_counts": {},
        }
        hits: List[Dict[str, Any]] = []
        veto_items: List[Dict[str, Any]] = []

        # 按 long_lookback_bars 估算自然日缓冲（1 交易日约 1.5 自然日 + 余量）
        long_lb = int(self.cfg.get("long_lookback_bars", 250))
        cal_days = max(450, int(long_lb * 1.7) + 90)
        fina_periods = int(self.cfg.get("fina_periods_lookback", 4))
        notice_days = int(self.cfg.get("notice_lookback_days", 180))

        for i in range(0, len(universe), chunk_size):
            batch = universe[i : i + chunk_size]
            codes = [x["code"] for x in batch]
            bars_map = self.loader.preload_bars(
                db, codes=codes, asof_date=ref_date, calendar_lookback_days=cal_days
            )
            fina_map = self.loader.preload_fina_history(
                db, codes=codes, asof_date=ref_date, periods=fina_periods
            )
            notice_map = self.loader.preload_notices(
                db, codes=codes, asof_date=ref_date, lookback_days=notice_days
            )
            extra_map = self.loader.preload_financial_risk_metrics(
                db, codes=codes, asof_date=ref_date, periods=fina_periods
            )

            for item in batch:
                code = item["code"]
                res = self.screen_single(
                    code=code,
                    name=item.get("name", ""),
                    industry=item.get("industry", ""),
                    bars=bars_map.get(code) or [],
                    fina_history=fina_map.get(code) or [],
                    notices=notice_map.get(code) or [],
                    extra_metrics=extra_map.get(code),
                )
                if res["passed"]:
                    funnel["passed"] += 1
                    st = str(res["stage"])
                    funnel["stage_counts"][st] = funnel["stage_counts"].get(st, 0) + 1
                    hits.append(res)
                else:
                    bl = res.get("blocked_layer")
                    if bl == "fundamental_veto":
                        funnel["fundamental_veto"] += 1
                        veto_items.append(
                            {
                                "code": res["code"],
                                "name": res.get("name", ""),
                                "industry": res.get("industry", ""),
                                "reject_reasons": res.get("reject_reasons") or [],
                                "fundamental": res.get("fundamental") or {},
                            }
                        )
                    elif bl == "wyckoff_smc_reject" or bl == "wyckoff_smc_structure":
                        funnel["wyckoff_smc_reject"] += 1
                    else:
                        funnel["stage_or_score_reject"] += 1

        # 排序：阶段优先级 DESC -> 综合得分 DESC -> SMC右侧分 DESC
        hits.sort(
            key=lambda x: (
                SIGNAL_STAGE_PRIORITY.get(str(x.get("stage")), 0),
                float(x.get("total_score") or 0.0),
                float(x.get("smc_score") or 0.0),
            ),
            reverse=True,
        )
        max_results = int(self.cfg.get("max_results", 50))
        return {
            "strategy_code": STRATEGY_CODE,
            "asof_date": ref_date,
            "config_summary": {
                "cn_board_segments": self.cfg.get("cn_board_segments"),
                "min_drawdown_pct": self.cfg.get("min_drawdown_pct"),
                "range_bars": self.cfg.get("range_bars"),
                "max_range_amplitude_pct": self.cfg.get("max_range_amplitude_pct"),
                "min_total_score": self.cfg.get("min_total_score"),
                "min_stage": self.cfg.get("min_stage"),
            },
            "funnel_stats": funnel,
            "results": hits[:max_results],
            "veto_items": veto_items,
        }


def run_turnaround_screen(
    db: Session,
    *,
    asof_date: Optional[str] = None,
    stock_codes: Optional[Sequence[str]] = None,
    config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """便捷入口函数：执行一次只读困境反转筛查。"""
    return TurnaroundScreener(config=config).screen_db(
        db,
        asof_date=asof_date,
        stock_codes=stock_codes,
    )


def _cli_main() -> None:
    parser = argparse.ArgumentParser(description="困境反转独立策略选股筛查（只读本地库）")
    parser.add_argument("--asof", type=str, default=None, help="基准日期 YYYY-MM-DD（默认最新交易日）")
    parser.add_argument("--boards", type=str, default="MAIN", help="板块列表，逗号分隔，如 MAIN,SZ_SME 或 ALL")
    parser.add_argument("--codes", type=str, default=None, help="指定股票代码，逗号分隔（可选）")
    parser.add_argument("--min-stage", type=str, default=SIGNAL_WATCH, help="最低信号阶段")
    parser.add_argument("--min-score", type=float, default=45.0, help="最低综合得分")
    parser.add_argument("--top", type=int, default=20, help="输出前 N 条结果")
    parser.add_argument("--json", action="store_true", help="输出 JSON 格式")
    args = parser.parse_args()

    from backend_core.database.db import SessionLocal

    cfg = {
        "cn_board_segments": [s.strip().upper() for s in args.boards.split(",") if s.strip()],
        "min_stage": args.min_stage.strip().upper(),
        "min_total_score": args.min_score,
        "max_results": args.top,
    }
    codes = [c.strip() for c in args.codes.split(",") if c.strip()] if args.codes else None

    db = SessionLocal()
    try:
        report = run_turnaround_screen(db, asof_date=args.asof, stock_codes=codes, config=cfg)
    finally:
        db.close()

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return

    print(f"=== 困境反转筛查报告 ({report['asof_date']}) ===")
    print("漏斗统计:", json.dumps(report["funnel_stats"], ensure_ascii=False))
    print(f"\n命中 {len(report['results'])} 只（展示前 {args.top}）：")
    for idx, r in enumerate(report["results"], 1):
        rp = r["risk_plan"]
        reasons = "；".join(r["reasons"][:4])
        print(
            f"{idx:2d}. {r['code']} {r['name']} [{r['industry']}] "
            f"| 阶段={r['stage_label']} | 总分={r['total_score']:.1f} "
            f"(基本面{r['fundamental_score']:.1f}/吸筹{r['accum_score']:.1f}/SMC{r['smc_score']:.1f}) "
            f"| 现价={r['metrics']['latest_close']} 止损={rp['stop_price']}({rp['risk_pct']:.1f}%) RR={rp['rr_ratio']}"
        )
        print(f"    依据: {reasons}")


if __name__ == "__main__":
    _cli_main()
