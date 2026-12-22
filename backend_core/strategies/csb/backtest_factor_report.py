# -*- coding: utf-8 -*-
"""CSB 回测：因子分桶与 hit_rate 对照（简化版）。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple


PART_SCORE_FIELDS: List[Tuple[str, str, str]] = [
    ("squeeze_days", "f_squeeze_days", "粘合天数"),
    ("squeeze_pct", "f_squeeze_pct", "粘合带宽"),
    ("touch_count", "f_touch_count", "回踩次数"),
    ("vol_expand_mult", "f_vol_expand", "放量倍数"),
    ("vol_ratio_5_20", "f_vol_ratio_5_20", "5/20量比"),
]

RAW_HEADER_ZH: Dict[str, str] = {
    "squeeze_days": "粘合天数",
    "squeeze_pct": "粘合带宽(%)",
    "touch_count": "回踩次数",
    "vol_expand_mult": "放量倍数",
    "up_down_vol_ratio": "威科夫涨跌量比",
    "multi_day_spring_ok": "多日Spring洗盘",
    "poc_dist_pct": "POC筹码偏离度",
    "poc_tag": "筹码峰标签",
    "channel_upper": "通道上轨",
    "channel_lower": "通道下轨",
    "horizon_pnl_pct": "满观察期盈亏(%)",
    "horizon_exit_price": "满观察期收盘",
}


def _f(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _score_parts(sig: Dict[str, Any]) -> Dict[str, Any]:
    """分项分使用 0～满分的点数，不回写粘合天数、带宽、回踩次数、放量倍数的原始量。"""
    sd = sig.get("score_detail")
    if not isinstance(sd, dict):
        detail = sig.get("detail") if isinstance(sig.get("detail"), dict) else {}
        nested = detail.get("score")
        sd = nested if isinstance(nested, dict) else None
    parts = sd.get("parts") if isinstance(sd, dict) else None
    if isinstance(parts, dict) and parts:
        return parts

    from .strategy_engine import compute_score_detail

    detail = sig.get("detail") if isinstance(sig.get("detail"), dict) else {}
    setup = detail.get("setup") if isinstance(detail.get("setup"), dict) else {}
    sch = setup.get("channel") if isinstance(setup.get("channel"), dict) else {}
    entry = detail.get("entry") if isinstance(detail.get("entry"), dict) else {}
    channel: Dict[str, Any] = dict(sig.get("channel") or {}) if isinstance(sig.get("channel"), dict) else {}
    for key in ("squeeze_days", "squeeze_pct", "lower", "upper"):
        if channel.get(key) is None and sch.get(key) is not None:
            channel[key] = sch.get(key)
    if sig.get("squeeze_days") is not None:
        channel["squeeze_days"] = sig.get("squeeze_days")
    if sig.get("squeeze_pct") is not None:
        channel["squeeze_pct"] = sig.get("squeeze_pct")
    payload = dict(sig)
    payload["channel"] = channel
    if payload.get("touch_count") is None:
        payload["touch_count"] = setup.get("touch_count")
    if payload.get("vol_expand_mult") is None:
        payload["vol_expand_mult"] = entry.get("vol_expand_mult")
    if payload.get("dry_vol") is None and isinstance(setup.get("dry_vol"), dict):
        payload["dry_vol"] = setup.get("dry_vol")
    if payload.get("turnover_ok") is None and setup.get("turnover_ok") is not None:
        payload["turnover_ok"] = setup.get("turnover_ok")
    if payload.get("spring_ok") is None and setup.get("spring_ok") is not None:
        payload["spring_ok"] = setup.get("spring_ok")
    return compute_score_detail(payload).get("parts") or {}


def flatten_score_factors(sig: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    sig = sig if isinstance(sig, dict) else {}
    out: Dict[str, Any] = {}
    parts = _score_parts(sig)
    part_score_keys = {
        "f_squeeze_days": "squeeze_days",
        "f_squeeze_pct": "squeeze_pct",
        "f_touch_count": "touches",
        "f_vol_expand": "vol_expand",
    }
    for col, part_key in part_score_keys.items():
        part = parts.get(part_key) if isinstance(parts.get(part_key), dict) else {}
        out[col] = _round(_f(part.get("score")), 2)
    out["squeeze_days"] = sig.get("squeeze_days")
    out["squeeze_pct"] = _round(_f(sig.get("squeeze_pct")), 4)
    out["touch_count"] = sig.get("touch_count")
    out["vol_expand_mult"] = _round(_f(sig.get("vol_expand_mult")), 4)
    vr = _f(sig.get("vol_ratio_5_20"))
    if vr is None and isinstance(sig.get("detail"), dict):
        entry = sig["detail"].get("entry") or {}
        vr = _f(entry.get("vol_ratio_5_20"))
    out["vol_ratio_5_20"] = _round(vr, 4)
    # PROBE 无放量倍数时，用 5/20 量比回填，便于导出与分桶
    if out.get("vol_expand_mult") is None and vr is not None:
        out["vol_expand_mult"] = _round(vr, 4)
    setup_d = (sig.get("detail") or {}).get("setup") if isinstance(sig.get("detail"), dict) else {}
    setup_d = setup_d if isinstance(setup_d, dict) else {}
    wyckoff_rv = _f(sig.get("up_down_vol_ratio"))
    if wyckoff_rv is None:
        wyckoff_rv = _f(setup_d.get("up_down_vol_ratio"))
    if wyckoff_rv is None and isinstance(setup_d.get("wyckoff"), dict):
        wyckoff_rv = _f(setup_d["wyckoff"].get("up_down_vol_ratio"))
    out["up_down_vol_ratio"] = _round(wyckoff_rv, 4)
    mds = sig.get("multi_day_spring_ok")
    if mds is None:
        mds = setup_d.get("multi_day_spring_ok")
    out["multi_day_spring_ok"] = bool(mds) if mds is not None else None
    poc_dist = _f(sig.get("poc_dist_pct"))
    if poc_dist is None:
        poc_dist = _f(setup_d.get("poc_dist_pct"))
    out["poc_dist_pct"] = _round(poc_dist, 4)
    poc_tag = sig.get("poc_tag")
    if poc_tag is None:
        poc_tag = setup_d.get("poc_tag")
    out["poc_tag"] = poc_tag
    out["channel_upper"] = _round(_f(sig.get("channel_upper")), 4)
    out["channel_lower"] = _round(_f(sig.get("channel_lower")), 4)
    return out


def _round(v: Optional[float], n: int = 4) -> Optional[float]:
    if v is None:
        return None
    return round(v, n)


def attach_horizon_metrics(row: Dict[str, Any], future: Sequence[Dict[str, Any]], entry_price: float) -> Dict[str, Any]:
    if not future or not entry_price:
        return row
    last = future[-1]
    close = last.get("close") or last.get("open")
    try:
        px = float(close) if close is not None else None
    except (TypeError, ValueError):
        px = None
    if px is None or px <= 0:
        return row
    row["horizon_exit_price"] = round(px, 4)
    row["horizon_pnl_pct"] = round((px / float(entry_price) - 1.0) * 100.0, 2)
    return row


def enrich_detail_with_factors(
    row: Dict[str, Any],
    sig: Optional[Dict[str, Any]],
    future: Sequence[Dict[str, Any]],
    entry_price: float,
) -> Dict[str, Any]:
    row.update(flatten_score_factors(sig))
    attach_horizon_metrics(row, future, entry_price)
    return row


def _metrics_for_rows(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(rows)
    if not n:
        return {"total": 0, "hit": 0, "hit_rate": 0.0, "win_count": 0, "win_rate": 0.0, "avg_pnl_pct": 0.0, "avg_max_gain_pct": 0.0}
    hits = sum(1 for r in rows if r.get("hit_target"))
    wins = sum(1 for r in rows if (_f(r.get("pnl_pct")) or 0) > 0)
    return {
        "total": n,
        "hit": hits,
        "hit_rate": round(hits / n, 4),
        "win_count": wins,
        "win_rate": round(wins / n, 4),
        "avg_pnl_pct": round(sum(_f(r.get("pnl_pct")) or 0 for r in rows) / n, 2),
        "avg_max_gain_pct": round(sum(_f(r.get("max_gain_pct")) or 0 for r in rows) / n, 2),
    }


def assign_score_buckets(details: Sequence[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for r in details:
        sv = _f(r.get("score"))
        if sv is None:
            bucket = "未知"
        elif sv < 60:
            bucket = "[0,60)"
        elif sv < 70:
            bucket = "[60,70)"
        elif sv < 80:
            bucket = "[70,80)"
        elif sv < 90:
            bucket = "[80,90)"
        else:
            bucket = "[90,100]"
        grouped.setdefault(bucket, []).append(r)
    return {name: _metrics_for_rows(rows) for name, rows in grouped.items()}


_FACTOR_BIN_SPECS = [
    ("squeeze_days", "粘合天数", [(None, 15.0, "<15"), (15.0, 20.0, "[15,20)"), (20.0, None, "≥20")]),
    (
        "vol_expand_mult",
        "放量倍数",
        [(None, 1.6, "<1.6"), (1.6, 2.8, "[1.6,2.8)"), (2.8, 3.5, "[2.8,3.5)"), (3.5, None, "≥3.5(天量)")],
    ),
    ("touch_count", "回踩次数", [(None, 2.0, "<2"), (2.0, 3.0, "[2,3)"), (3.0, None, "≥3")]),
    (
        "up_down_vol_ratio",
        "威科夫涨跌量比",
        [(None, 1.0, "<1.0(跌放涨缩)"), (1.0, 1.15, "[1.0,1.15)"), (1.15, 1.3, "[1.15,1.3)"), (1.3, None, "≥1.3(强吸筹)")],
    ),
    (
        "multi_day_spring_ok",
        "多日Spring洗盘",
        [(None, 0.5, "无多日Spring"), (0.5, None, "有多日Spring")],
    ),
    (
        "poc_dist_pct",
        "POC筹码偏离度",
        [(None, 0.03, "≤3%(强重合)"), (0.03, 0.06, "3%~6%"), (0.06, None, ">6%(偏离)")],
    ),
]


def _bin_value(v: Optional[float], edges) -> Optional[str]:
    if v is None:
        return None
    for lo, hi, label in edges:
        if lo is not None and v < lo:
            continue
        if hi is not None and v >= hi:
            continue
        return label
    return None


def build_factor_buckets(details: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for field, label, edges in _FACTOR_BIN_SPECS:
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        for r in details:
            name = _bin_value(_f(r.get(field)), edges)
            if name:
                grouped.setdefault(name, []).append(r)
        if grouped:
            out[field] = {
                "label": label,
                "field": field,
                "bins": [{"bucket": k, **_metrics_for_rows(v)} for k, v in grouped.items()],
            }
    return out


def build_hit_rate_compare(details: Sequence[Dict[str, Any]], exit_mode: str) -> Dict[str, Any]:
    n = len(details)
    m = _metrics_for_rows(details)
    hz = [_f(r.get("horizon_pnl_pct")) for r in details]
    hz_ok = [v for v in hz if v is not None]
    return {
        "sample": "same_trades",
        "exit_mode": exit_mode,
        "total": n,
        "hit_count": m["hit"],
        "hit_rate": m["hit_rate"],
        "avg_max_gain_pct": m["avg_max_gain_pct"],
        "actual": {
            "win_count": m["win_count"],
            "win_rate": m["win_rate"],
            "avg_pnl_pct": m["avg_pnl_pct"],
        },
        "horizon_hold": {
            "avg_pnl_pct": round(sum(hz_ok) / len(hz_ok), 2) if hz_ok else None,
            "coverage": len(hz_ok),
        },
    }


_BAD_EXIT_REASONS = frozenset({"channel_fail", "baseline_stop", "false_break"})

EXIT_REASON_ZH: Dict[str, str] = {
    "channel_fail": "通道失效",
    "baseline_stop": "基准止损",
    "false_break": "假突破",
    "ma_trail": "阶梯跟踪止损",
    "distribution": "派发离场",
    "horizon_end": "到期平仓",
    "stop_loss": "固定止损",
    "take_profit": "目标止盈",
}


def _row_is_bad(r: Dict[str, Any]) -> bool:
    return str(r.get("exit_reason") or "").strip().lower() in _BAD_EXIT_REASONS


def _extended_metrics(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    base = _metrics_for_rows(rows)
    n = base["total"]
    bad = sum(1 for r in rows if _row_is_bad(r))
    bars = [int(r.get("bars_held") or 0) for r in rows if r.get("bars_held") is not None]
    base["bad_count"] = bad
    base["bad_rate"] = round(bad / n, 4) if n else 0.0
    base["avg_bars_held"] = round(sum(bars) / len(bars), 2) if bars else 0.0
    return base


def _quarter_of(day_s: str) -> Optional[str]:
    s = str(day_s or "")[:10]
    if len(s) < 7 or s[4] != "-":
        return None
    try:
        y = int(s[:4])
        m = int(s[5:7])
        if not (1 <= m <= 12):
            return None
        q = (m - 1) // 3 + 1
        return f"{y}-Q{q}"
    except ValueError:
        return None


def build_period_breakdown(details: Sequence[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """按季度与按月分组统计（Walk-Forward 稳定性评估）。"""
    by_q: Dict[str, List[Dict[str, Any]]] = {}
    by_m: Dict[str, List[Dict[str, Any]]] = {}
    for r in details or []:
        day = str(r.get("signal_date") or r.get("entry_date") or "")[:10]
        q = _quarter_of(day)
        if q:
            by_q.setdefault(q, []).append(r)
        if len(day) >= 7:
            by_m.setdefault(day[:7], []).append(r)
    quarters = [{"quarter": k, **_extended_metrics(by_q[k])} for k in sorted(by_q.keys())]
    months = [{"month": k, **_extended_metrics(by_m[k])} for k in sorted(by_m.keys())]
    return {"by_quarter": quarters, "by_month": months}


def build_exit_reason_breakdown(details: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    total = len(details or [])
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for r in details or []:
        reason = str(r.get("exit_reason") or "unknown").strip() or "unknown"
        grouped.setdefault(reason, []).append(r)
    rows: List[Dict[str, Any]] = []
    for reason, items in grouped.items():
        m = _extended_metrics(items)
        rows.append(
            {
                "exit_reason": reason,
                "exit_reason_label": EXIT_REASON_ZH.get(reason, reason),
                "ratio": round(len(items) / total, 4) if total else 0.0,
                **m,
            }
        )
    rows.sort(key=lambda x: (-x["total"], x["exit_reason"]))
    return rows


def build_signal_type_breakdown(details: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    total = len(details or [])
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for r in details or []:
        st = str(r.get("signal_type") or "UNKNOWN").strip() or "UNKNOWN"
        grouped.setdefault(st, []).append(r)
    rows: List[Dict[str, Any]] = []
    for st, items in grouped.items():
        m = _extended_metrics(items)
        rows.append(
            {
                "signal_type": st,
                "ratio": round(len(items) / total, 4) if total else 0.0,
                **m,
            }
        )
    rows.sort(key=lambda x: (-x["total"], x["signal_type"]))
    return rows


def build_backtest_analysis_report(
    summary: Dict[str, Any],
    details: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """根据回测明细与汇总指标自动生成中文总结、诊断问题与结构化优化建议。"""
    n = len(details or [])
    m = _extended_metrics(details or [])
    periods = build_period_breakdown(details or [])
    quarters = periods["by_quarter"]
    months = periods["by_month"]
    exits = build_exit_reason_breakdown(details or [])
    sig_types = build_signal_type_breakdown(details or [])
    score_buckets = summary.get("by_score_bucket") if isinstance(summary.get("by_score_bucket"), dict) else assign_score_buckets(details or [])

    avg_pnl = float(m["avg_pnl_pct"])
    hit_rate = float(m["hit_rate"])
    win_rate = float(m["win_rate"])
    bad_rate = float(m["bad_rate"])

    pos_q = sum(1 for q in quarters if float(q.get("avg_pnl_pct") or 0) > 0)
    pos_q_ratio = round(pos_q / len(quarters), 4) if quarters else 0.0

    highlights: List[str] = []
    issues: List[str] = []
    suggestions: List[Dict[str, str]] = []

    if n == 0:
        return {
            "overall_grade": "样本不足",
            "conclusion": (
                f"回测区间（{summary.get('start_date') or '-'} ~ {summary.get('end_date') or '-'}）"
                "未触发有效交易信号，无法评估策略收益表现。"
            ),
            "metrics_snapshot": {
                "total_signals": 0,
                "avg_pnl_pct": 0.0,
                "hit_rate": 0.0,
                "win_rate": 0.0,
                "bad_rate": 0.0,
                "positive_quarter_ratio": 0.0,
            },
            "highlights": [],
            "issues": ["区间内有效入场信号为 0，可能受限于预计算缺失、最低分门槛过高或大盘过滤阻断。"],
            "suggestions": [
                {
                    "priority": "P0",
                    "title": "核查预计算覆盖与入场门槛",
                    "reason": "当前区间有效交易笔数为 0，缺乏可验证样本。",
                    "action": "先执行 CSB 区间信号预计算，或适度放宽 min_score / 检查大盘 MA20 过滤与 allowed_signal_types 配置。",
                }
            ],
        }

    # 1. 总体评级
    if n < 30:
        grade = "样本不足"
    elif avg_pnl >= 1.0 and bad_rate <= 0.30 and win_rate >= 0.45:
        grade = "良好"
    elif avg_pnl > 0 and bad_rate <= 0.40:
        grade = "一般"
    else:
        grade = "待优化"

    # 2. 亮点识别
    if avg_pnl > 0:
        highlights.append(f"整体期望值为正（均盈亏 {avg_pnl:+.2f}%，胜率 {win_rate * 100:.1f}%，命中率 {hit_rate * 100:.1f}%）。")
    if bad_rate <= 0.30:
        highlights.append(f"结构失效止损占比控制在 {bad_rate * 100:.1f}%（≤30% 目标线内），风控纪律较稳健。")
    if quarters and pos_q_ratio >= 0.60:
        highlights.append(f"跨季度稳定性较好，{len(quarters)} 个季度中有 {pos_q} 个实现正平均盈亏（{pos_q_ratio * 100:.0f}%）。")
    best_exit = max(exits, key=lambda x: float(x.get("avg_pnl_pct") or -999), default=None)
    if best_exit and float(best_exit.get("avg_pnl_pct") or 0) > 2.0:
        highlights.append(
            f"主要盈利来源为「{best_exit['exit_reason_label']}」（{best_exit['total']} 笔，均盈亏 {best_exit['avg_pnl_pct']:+.2f}%）。"
        )

    # 3. 问题诊断与优化建议
    if n < 50:
        issues.append(f"有效样本仅 {n} 笔（低于 50 笔统计稳健下限），结论存在过拟合风险。")
        suggestions.append(
            {
                "priority": "P1",
                "title": "扩大样本区间或做跨年 Walk-Forward 验证",
                "reason": f"当前样本 {n} 笔偏少，单月波动即可显著改变均盈亏。",
                "action": "建议至少覆盖 1–2 年行情进行按季滚动回测，并确保各季度样本分布均衡后再固化默认参数。",
            }
        )

    if bad_rate > 0.30:
        issues.append(f"结构失效止损（通道失效/基准止损/假突破）占比高达 {bad_rate * 100:.1f}%，是主要亏损来源。")
        suggestions.append(
            {
                "priority": "P0",
                "title": "收紧入场质量门并优化止损缓冲",
                "reason": f"结构失效占比 {bad_rate * 100:.1f}% 超过 30% 控制目标。",
                "action": "在 SETUP/回测过滤中启用通道宽度 ≥ 2% 与回踩 4–5 次约束，同时核查单笔最大亏损硬顶（max_loss_pct=6%）及确认天数。",
            }
        )

    bo_lps_cnt = sum(
        int(x["total"])
        for x in sig_types
        if "BREAKOUT" in str(x["signal_type"]).upper() or "LPS" in str(x["signal_type"]).upper()
    )
    if bo_lps_cnt == 0:
        issues.append("样本 100% 为单一类型，BREAKOUT / LPS 买点触发为 0，三级阶梯加仓未发挥作用。")
        suggestions.append(
            {
                "priority": "P0",
                "title": "复核 BREAKOUT/LPS 触发条件",
                "reason": "区间内 BREAKOUT 与 LPS 均为 0 笔，策略退化为单一 PROBE 试仓。",
                "action": "检查 break_pct（默认 2%）、vol_expand_mult（默认 2.0）与 body_min_pct（默认 1.5%），确认 hh20 突破参照下具备有效触发量。",
            }
        )

    # 评分单调性检查
    hi_b = score_buckets.get("[90,100]") or score_buckets.get("[80,90)")
    lo_b = score_buckets.get("[70,80)") or score_buckets.get("[60,70)")
    if hi_b and lo_b and int(hi_b.get("total") or 0) >= 5 and int(lo_b.get("total") or 0) >= 5:
        if float(hi_b.get("avg_pnl_pct") or 0) + 0.5 < float(lo_b.get("avg_pnl_pct") or 0):
            issues.append(
                f"高分桶均盈亏（{hi_b['avg_pnl_pct']:+.2f}%）反而低于低分桶（{lo_b['avg_pnl_pct']:+.2f}%），评分区分度不足。"
            )
            suggestions.append(
                {
                    "priority": "P0",
                    "title": "校准综合评分分项权重",
                    "reason": "高分段未能跑赢低分段，单纯提高 min_score 无法改善收益。",
                    "action": "结合因子分桶表重新校准粘合天数、粘合带宽与回踩次数的甜区权重，验证分桶收益恢复单调递增。",
                }
            )

    # 跟踪止损是否过早离场
    trail_row = next((x for x in exits if x["exit_reason"] == "ma_trail"), None)
    if (
        trail_row
        and int(trail_row["total"]) >= 5
        and float(trail_row.get("avg_max_gain_pct") or 0) >= 5.0
        and float(trail_row.get("avg_pnl_pct") or 0) < 1.5
    ):
        issues.append(
            f"阶梯跟踪止损组平均最大涨幅 {trail_row['avg_max_gain_pct']:.2f}%，但最终均盈亏仅 {trail_row['avg_pnl_pct']:+.2f}%，存在过早止盈现象。"
        )
        suggestions.append(
            {
                "priority": "P1",
                "title": "适度提高跟踪武装阈值或放宽回撤空间",
                "reason": "浮盈回吐前被过早扫出，截断了趋势主升段。",
                "action": "可评估将 trail_arm_gain 从 5.5% 调整至 6%–7%，或保持常态 MA20 跟踪、仅在利润保护后收紧快线。",
            }
        )

    # 月度/季度集中亏损检查
    if months:
        worst_m = min(months, key=lambda x: float(x.get("avg_pnl_pct") or 0))
        if int(worst_m.get("total") or 0) >= 5 and float(worst_m.get("avg_pnl_pct") or 0) <= -2.0:
            issues.append(
                f"{worst_m['month']} 出现集中亏损（{worst_m['total']} 笔，均盈亏 {worst_m['avg_pnl_pct']:+.2f}%），显示策略对市场环境敏感。"
            )
            suggestions.append(
                {
                    "priority": "P2",
                    "title": "强化大盘择时与单行业拥挤度上限",
                    "reason": f"{worst_m['month']} 弱市扎堆开仓显著拖累整体收益。",
                    "action": "确保开启 require_index_above_ma20，并将单行业单日上限 max_signals_per_board 收紧至 3 以内，避免同板块同日共振回撤。",
                }
            )

    if not suggestions:
        suggestions.append(
            {
                "priority": "P2",
                "title": "保持当前主参数并持续做季度样本外跟踪",
                "reason": "当前核心指标（均盈亏、结构失效占比、跨季稳定性）整体达标。",
                "action": "建议通过工作流定期按季度/年度复测，重点观察浮盈延展持有期与三级阶梯组合收益表现。",
            }
        )

    conclusion = (
        f"本次回测（{summary.get('start_date') or '-'} ~ {summary.get('end_date') or '-'}）共产生 {n} 笔交易，"
        f"综合评级「{grade}」：命中率 {hit_rate * 100:.2f}%、胜率 {win_rate * 100:.2f}%、"
        f"均盈亏 {avg_pnl:+.2f}%、平均最大涨幅 {m['avg_max_gain_pct']:.2f}%，"
        f"结构失效止损占比 {bad_rate * 100:.1f}%。"
    )
    if quarters:
        conclusion += f" 分季度看，{len(quarters)} 个季度中 {pos_q} 个为正收益。"

    return {
        "overall_grade": grade,
        "conclusion": conclusion,
        "metrics_snapshot": {
            "total_signals": n,
            "avg_pnl_pct": avg_pnl,
            "hit_rate": hit_rate,
            "win_rate": win_rate,
            "bad_rate": bad_rate,
            "positive_quarter_ratio": pos_q_ratio,
        },
        "highlights": highlights,
        "issues": issues,
        "suggestions": suggestions,
    }
