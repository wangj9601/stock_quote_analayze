# -*- coding: utf-8 -*-
"""导出交易级 SMC 候选并计算 5D/10D/20D 实盘胜率对照统计（只读，不改库）。

用法::

    cd /opt/stock_quote/current
    /opt/stock_quote/run_prod.sh test/export_smc_trade_grade.py --days 180
"""

from __future__ import annotations

import argparse
import bisect
import csv
import gc
import json
import statistics
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _horizon_stats(
    rows: Sequence[Dict[str, Any]],
    horizons: Sequence[int] = (5, 10, 20),
) -> Dict[str, Any]:
    out: Dict[str, Any] = {"count": len(rows)}
    for h in horizons:
        vals = [
            float(r[f"ret_{h}d"])
            for r in rows
            if r.get(f"ret_{h}d") is not None and r.get(f"ret_{h}d") != ""
        ]
        if not vals:
            out[f"n_{h}d"] = 0
            out[f"win_rate_{h}d"] = None
            out[f"avg_ret_{h}d"] = None
            out[f"med_ret_{h}d"] = None
            continue
        wins = [v for v in vals if v > 0]
        losses = [v for v in vals if v < 0]
        avg_win = (sum(wins) / len(wins)) if wins else None
        avg_loss = (abs(sum(losses) / len(losses))) if losses else None
        payoff = (
            round(avg_win / avg_loss, 2)
            if (avg_win is not None and avg_loss is not None and avg_loss > 1e-9)
            else None
        )
        out[f"n_{h}d"] = len(vals)
        out[f"win_rate_{h}d"] = round(len(wins) / len(vals) * 100.0, 2)
        out[f"avg_ret_{h}d"] = round(sum(vals) / len(vals), 2)
        out[f"med_ret_{h}d"] = round(statistics.median(vals), 2)
        out[f"payoff_{h}d"] = payoff
    return out


def _fmt_pct(v: Any) -> str:
    if v is None:
        return "--"
    return f"{float(v):.2f}%"


def _md_group_table(title: str, groups: List[Tuple[str, Dict[str, Any]]]) -> List[str]:
    lines = [
        f"## {title}",
        "",
        "| 分组 | 样本数 | 5D有效 | 5D胜率 | 5D均收益 | 10D有效 | 10D胜率 | 10D均收益 | 20D有效 | 20D胜率 | 20D均收益 | 20D中位收益 | 20D盈亏比 |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for label, st in groups:
        payoff_s = f"{float(st['payoff_20d']):.2f}" if st.get("payoff_20d") is not None else "--"
        lines.append(
            f"| {label} | {st['count']} | {st['n_5d']} | {_fmt_pct(st['win_rate_5d'])} | {_fmt_pct(st['avg_ret_5d'])} "
            f"| {st['n_10d']} | {_fmt_pct(st['win_rate_10d'])} | {_fmt_pct(st['avg_ret_10d'])} "
            f"| {st['n_20d']} | {_fmt_pct(st['win_rate_20d'])} | {_fmt_pct(st['avg_ret_20d'])} | {_fmt_pct(st['med_ret_20d'])} | {payoff_s} |"
        )
    lines.append("")
    return lines


def _enrich_returns_and_pa(
    db: Any,
    rows: List[Dict[str, Any]],
    *,
    recompute_pa: bool = True,
) -> None:
    """批量加载行情与复权因子，计算 5D/10D/20D 顺向收益；对缺少新版字段的历史事件现算 price_action。"""
    if not rows:
        return

    from backend_core.analysis.market_structure import analyze_market_structure
    from backend_core.analysis.smc_events.batch_engine import (
        DEFAULT_FRACTAL,
        DEFAULT_LOOKBACK_BARS,
        LOOKBACK_CALENDAR_BUFFER_DAYS,
        _preload_daily_bars_range,
        _preload_local_adj_factors,
        apply_local_qfq_point_in_time,
    )

    codes = sorted({str(r.get("code") or "").strip() for r in rows if str(r.get("code") or "").strip()})
    trade_dates = [str(r.get("trade_date") or "")[:10] for r in rows if r.get("trade_date")]
    if not codes or not trade_dates:
        return

    min_td = date.fromisoformat(min(trade_dates))
    max_td = date.fromisoformat(max(trade_dates))
    load_start = (min_td - timedelta(days=LOOKBACK_CALENDAR_BUFFER_DAYS)).isoformat()
    load_end = (max_td + timedelta(days=45)).isoformat()

    rows_by_code: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        c = str(r.get("code") or "").strip()
        if c:
            rows_by_code.setdefault(c, []).append(r)

    batch_size = 150
    for start_i in range(0, len(codes), batch_size):
        chunk_codes = codes[start_i : start_i + batch_size]
        by_code, _names = _preload_daily_bars_range(
            db,
            min_date=load_start,
            max_date=load_end,
            market_type="CN",
            stock_codes=chunk_codes,
        )
        factors_map = _preload_local_adj_factors(db, stock_codes=chunk_codes)

        for code in chunk_codes:
            raw_bars = by_code.get(code) or []
            factors = factors_map.get(code)
            qfq_dates: List[str] = []
            qfq_bars: List[Dict[str, Any]] = []
            dates_raw: List[str] = []
            if raw_bars:
                dates_raw = [str(b["date"])[:10] for b in raw_bars]
                last_d = date.fromisoformat(dates_raw[-1])
                qfq_bars, _ = apply_local_qfq_point_in_time(raw_bars, factors, last_d)
                qfq_dates = [str(b["date"])[:10] for b in qfq_bars]

            for r in rows_by_code.get(code) or []:
                td_s = str(r.get("trade_date") or "")[:10]
                direction = str(r.get("direction") or "").lower()

                pa: Dict[str, Any] = {}
                if recompute_pa and raw_bars and td_s:
                    pos = bisect.bisect_right(dates_raw, td_s)
                    window = raw_bars[max(0, pos - DEFAULT_LOOKBACK_BARS) : pos]
                    if len(window) >= 10:
                        adj_win, _ = apply_local_qfq_point_in_time(
                            window, factors, date.fromisoformat(td_s)
                        )
                        ms = analyze_market_structure(
                            adj_win,
                            max_bars=DEFAULT_LOOKBACK_BARS,
                            fractal_left=DEFAULT_FRACTAL,
                            fractal_right=DEFAULT_FRACTAL,
                            max_points=12,
                            period="daily",
                        )
                        smc = ms.get("smc") if isinstance(ms.get("smc"), dict) else {}
                        if isinstance(smc.get("price_action"), dict):
                            pa = smc["price_action"]

                active = pa.get("active") if isinstance(pa.get("active"), dict) else {}
                idm = pa.get("idm_hint") if isinstance(pa.get("idm_hint"), dict) else (
                    active.get("idm_hint") if isinstance(active.get("idm_hint"), dict) else {}
                )
                retest = active.get("retest") if isinstance(active.get("retest"), dict) else {}
                conf = retest.get("confirmation") if isinstance(retest.get("confirmation"), dict) else {}
                plan = pa.get("trade_plan") if isinstance(pa.get("trade_plan"), dict) else (
                    active.get("trade_plan") if isinstance(active.get("trade_plan"), dict) else {}
                )
                disp = active.get("displacement") if isinstance(active.get("displacement"), dict) else {}

                r["displacement_kind"] = disp.get("kind") or ""
                r["idm_detected"] = bool(idm.get("detected"))
                r["idm_mode"] = idm.get("mode") or ""
                r["retest_value"] = retest.get("value") or ""
                r["retest_confirmed"] = bool(conf.get("confirmed"))
                r["retest_pattern"] = conf.get("pattern") or ""
                r["plan_rr_tp2"] = plan.get("rr_tp2") if plan.get("valid") else ""
                r["plan_rr_grade"] = plan.get("rr_grade") if plan.get("valid") else ""

                for h in (5, 10, 20):
                    r[f"ret_{h}d"] = None
                if not qfq_bars or not td_s:
                    continue
                idx = bisect.bisect_left(qfq_dates, td_s)
                if idx >= len(qfq_bars) or qfq_dates[idx] != td_s:
                    continue
                c0 = float(qfq_bars[idx]["close"])
                if c0 <= 0:
                    continue
                sign = 1.0 if direction == "bullish" else -1.0
                for h in (5, 10, 20):
                    if idx + h < len(qfq_bars):
                        ch = float(qfq_bars[idx + h]["close"])
                        r[f"ret_{h}d"] = round(((ch - c0) / c0) * 100.0 * sign, 2)

        del by_code, factors_map
        gc.collect()


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="导出交易级 SMC 并计算 5D/10D/20D 胜率对照")
    parser.add_argument("--days", type=int, default=31)
    parser.add_argument("--start")
    parser.add_argument("--end")
    parser.add_argument("--min-excess", type=float, default=0.8)
    parser.add_argument(
        "--include-bos",
        action="store_true",
        help="纳入 BOS+同向OB（等级 C；默认关闭）",
    )
    parser.add_argument("--no-recompute-pa", action="store_true", help="跳过对历史旧事件现算新版 price_action")
    parser.add_argument("--out-dir", default="")
    parser.add_argument("--exclude-st", action="store_true", default=True)
    parser.add_argument("--include-st", action="store_true", help="不过滤 ST")
    args = parser.parse_args(list(argv) if argv is not None else None)

    end = (args.end or date.today().isoformat())[:10]
    start = (args.start or (date.fromisoformat(end) - timedelta(days=max(1, args.days))).isoformat())[
        :10
    ]
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = (
        Path(args.out_dir)
        if args.out_dir
        else (ROOT / "exported_docs" / "smc_trade_grade" / stamp)
    )
    out_dir.mkdir(parents=True, exist_ok=True)

    from backend_core.analysis.smc_events.storage import export_smc_events_rows, query_smc_events
    from backend_core.database.db import SessionLocal

    exclude_st = not bool(args.include_st)
    db = SessionLocal()
    try:
        rows = export_smc_events_rows(
            db,
            start_date=start,
            end_date=end,
            trade_grade=True,
            min_abs_excess_pct=float(args.min_excess),
            include_bos_continuation=bool(args.include_bos),
            include_detail=False,
            exclude_st=exclude_st,
            market_type="CN",
            period="daily",
            limit=10000,
        )
        wide_q = query_smc_events(
            db,
            start_date=start,
            end_date=end,
            trade_grade=False,
            exclude_st=exclude_st,
            market_type="CN",
            period="daily",
            page=1,
            page_size=1,
        )
        wide_count = int(wide_q.get("total") or 0)
        _enrich_returns_and_pa(db, rows, recompute_pa=not bool(args.no_recompute_pa))
    finally:
        db.close()

    by_grade = Counter(str(r.get("trade_grade") or "") for r in rows)
    by_side = Counter(str(r.get("trade_side") or "") for r in rows)
    by_key = Counter(str(r.get("event_key") or "") for r in rows)
    by_idm = Counter("detected" if r.get("idm_detected") else "none" for r in rows)
    by_retest_conf = Counter("confirmed" if r.get("retest_confirmed") else "none" for r in rows)

    long_rows = [r for r in rows if r.get("trade_side") == "long"]
    grade_order = ["S", "A", "B", "C"] if args.include_bos else ["S", "A", "B"]

    perf_by_grade = {g: _horizon_stats([r for r in rows if r.get("trade_grade") == g]) for g in grade_order}
    perf_long_by_grade = {
        g: _horizon_stats([r for r in long_rows if r.get("trade_grade") == g]) for g in grade_order
    }
    perf_by_idm = {
        "idm_true": _horizon_stats([r for r in rows if r.get("idm_detected")]),
        "idm_false": _horizon_stats([r for r in rows if not r.get("idm_detected")]),
        "post_sweep_idm": _horizon_stats([r for r in rows if r.get("idm_mode") == "post_sweep_idm"]),
    }
    perf_long_by_idm = {
        "idm_true": _horizon_stats([r for r in long_rows if r.get("idm_detected")]),
        "idm_false": _horizon_stats([r for r in long_rows if not r.get("idm_detected")]),
    }
    perf_by_retest_conf = {
        "confirmed": _horizon_stats([r for r in rows if r.get("retest_confirmed")]),
        "unconfirmed": _horizon_stats([r for r in rows if not r.get("retest_confirmed")]),
    }
    perf_by_displacement = {
        "fvg": _horizon_stats([r for r in rows if r.get("displacement_kind") == "fvg"]),
        "strong_impulse": _horizon_stats([r for r in rows if r.get("displacement_kind") == "strong_impulse"]),
        "none": _horizon_stats([r for r in rows if not r.get("displacement_kind")]),
    }

    summary: Dict[str, Any] = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "start": start,
        "end": end,
        "min_abs_excess_pct": float(args.min_excess),
        "include_bos_continuation": bool(args.include_bos),
        "exclude_st": exclude_st,
        "wide_event_count": wide_count,
        "trade_grade_count": len(rows),
        "compression_ratio": round(len(rows) / wide_count, 4) if wide_count else None,
        "by_grade": dict(by_grade),
        "by_side": dict(by_side),
        "by_event_key": dict(by_key),
        "by_idm_hint": dict(by_idm),
        "by_retest_confirmation": dict(by_retest_conf),
        "perf_by_grade": perf_by_grade,
        "perf_long_by_grade": perf_long_by_grade,
        "perf_by_idm": perf_by_idm,
        "perf_long_by_idm": perf_long_by_idm,
        "perf_by_retest_conf": perf_by_retest_conf,
        "perf_by_displacement": perf_by_displacement,
        "out_dir": str(out_dir),
    }

    fields = [
        "trade_date",
        "code",
        "name",
        "event_key",
        "event_key_label",
        "direction",
        "trade_grade",
        "sweep_resonance",
        "prior_sweep_date",
        "prior_sweep_pool_price",
        "trade_side",
        "trade_side_label",
        "excess_pct",
        "level",
        "close",
        "trade_zone_kind",
        "trade_zone_low",
        "trade_zone_high",
        "displacement_kind",
        "retest_value",
        "retest_confirmed",
        "retest_pattern",
        "idm_detected",
        "idm_mode",
        "plan_rr_tp2",
        "plan_rr_grade",
        "ret_5d",
        "ret_10d",
        "ret_20d",
        "trade_hint",
        "smc_summary",
    ]
    csv_path = out_dir / "trade_grade_events.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)

    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    md = [
        "# 交易级 SMC 实盘胜率对照报告",
        "",
        f"- 区间：`{start}` ~ `{end}`",
        f"- 宽事件：`{wide_count}` → 交易级：`{len(rows)}`"
        + (
            f"（压缩至 {summary['compression_ratio']:.1%}）"
            if summary["compression_ratio"] is not None
            else ""
        ),
        f"- 超幅下限：`{args.min_excess}%`",
        f"- 等级分布：`{dict(by_grade)}`",
        f"- 方向分布：`{dict(by_side)}`",
        f"- IDM 软标签分布：`{dict(by_idm)}`",
        f"- 回踩确认形态分布：`{dict(by_retest_conf)}`",
        "",
    ]
    md.extend(_md_group_table("全样本按交易等级对照（顺向收益）", [(f"等级 {g}", perf_by_grade[g]) for g in grade_order]))
    md.extend(_md_group_table("纯做多（Long）按交易等级对照", [(f"做多·等级 {g}", perf_long_by_grade[g]) for g in grade_order]))
    md.extend(
        _md_group_table(
            "全样本 IDM 软标签对照",
            [
                ("idm_detected = True (post_sweep_idm)", perf_by_idm["idm_true"]),
                ("idm_detected = False", perf_by_idm["idm_false"]),
            ],
        )
    )
    md.extend(
        _md_group_table(
            "纯做多（Long）IDM 软标签对照",
            [
                ("做多·idm_detected = True", perf_long_by_idm["idm_true"]),
                ("做多·idm_detected = False", perf_long_by_idm["idm_false"]),
            ],
        )
    )
    md.extend(
        _md_group_table(
            "回踩日线确认形态对照",
            [
                ("retest_confirmed = True", perf_by_retest_conf["confirmed"]),
                ("retest_confirmed = False", perf_by_retest_conf["unconfirmed"]),
            ],
        )
    )
    md.extend(
        _md_group_table(
            "位移轨道对照（FVG vs 强实体位移）",
            [
                ("fvg", perf_by_displacement["fvg"]),
                ("strong_impulse", perf_by_displacement["strong_impulse"]),
                ("无位移", perf_by_displacement["none"]),
            ],
        )
    )
    md.extend([f"明细 CSV：`{csv_path.name}`", ""])
    (out_dir / "report.md").write_text("\n".join(md), encoding="utf-8")
    print(json.dumps({"success": True, "out_dir": str(out_dir), "trade_grade_count": len(rows)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
