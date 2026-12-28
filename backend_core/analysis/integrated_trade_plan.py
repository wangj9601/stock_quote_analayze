# -*- coding: utf-8 -*-
"""个股分析 · 综合交易策略合成（短线 + 中长线）。"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from backend_core.analysis.trade_advice import (
    TRADE_MIN_PLAN_RR as PLAN_MIN_RR,
    _compute_plan_rr,
    _entry_mid,
    _tp_price,
    build_trade_advice,
)

# P1：盈亏比默认分档（可通过 ctx["config"]["min_plan_rr"] 或环境变量 INTEGRATED_PLAN_MIN_RR 覆盖）
DEFAULT_MIN_PLAN_RR_SINGLE = 1.5
DEFAULT_MIN_PLAN_RR_RESONANT = 1.2

_STRATEGY_PRIORITY = ("urt", "gms", "csb", "sbbr")
_ACTION_LABELS = {
    "buy": "买入/承接",
    "watch": "观察",
    "avoid": "回避",
    "sell": "减仓/离场",
}
_STANCE_MEDIUM_MAP = {
    "uptrend": ("bull", "偏多"),
    "downtrend": ("bear", "偏空"),
    "transition": ("neutral", "转换观察"),
    "range": ("neutral", "震荡"),
    "insufficient": ("neutral", "样本不足"),
}
_GANN_BIAS_MAP = {
    "bull": ("bull", "江恩偏多"),
    "bullish": ("bull", "江恩偏多"),
    "bear": ("bear", "江恩偏空"),
    "bearish": ("bear", "江恩偏空"),
    "near": ("neutral", "江恩临界"),
    "neutral": ("neutral", "江恩中性"),
    "insufficient": ("neutral", ""),
}


def _f(v: Any) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _fmt_px(v: Any) -> str:
    x = _f(v)
    return f"{x:.2f}" if x is not None else "--"


def _plan_rr_from_advice(advice: Dict[str, Any]) -> Optional[float]:
    """SMC 调整价区后，按最终入场中值/止损/止盈重算盈亏比。"""
    stop = advice.get("stop_zone") if isinstance(advice.get("stop_zone"), dict) else {}
    entry = _entry_mid(advice.get("buy_zone"))
    if entry is None:
        entry = _f((advice.get("key_levels") or {}).get("close"))
    return _compute_plan_rr(entry, _f(stop.get("price")), _tp_price(advice.get("take_profit")))


def _resolve_close_from_levels(levels: Optional[Dict[str, Any]]) -> Optional[float]:
    """从 levels 快照解析现价（兼容 current_price / realtime_price / last_close）。"""
    if not levels or not isinstance(levels, dict):
        return None
    for key in ("current_price", "realtime_price", "last_close", "close"):
        v = _f(levels.get(key))
        if v is not None and v > 0:
            return v
    classic = levels.get("classic_levels") or levels.get("classic") or {}
    if isinstance(classic, dict):
        for key in ("last_close", "anchor_price"):
            v = _f(classic.get(key))
            if v is not None and v > 0:
                return v
    return None


def _best_support_level(levels: Optional[Dict[str, Any]]) -> Optional[float]:
    if not levels or not isinstance(levels, dict):
        return None
    classic = levels.get("classic_levels") or levels.get("classic") or {}
    conf = classic.get("confluence_zones") if isinstance(classic, dict) else {}
    if not conf:
        conf = levels.get("confluence_zones") or {}
    if isinstance(conf, dict) and conf.get("ok"):
        nz = conf.get("nearest_support_zone") or {}
        if isinstance(nz, dict):
            center = _f(nz.get("center"))
            if center is not None:
                return center
    return _f(levels.get("nearest_support"))


def _best_resistance_level(levels: Optional[Dict[str, Any]]) -> Optional[float]:
    if not levels or not isinstance(levels, dict):
        return None
    classic = levels.get("classic_levels") or levels.get("classic") or {}
    conf = classic.get("confluence_zones") if isinstance(classic, dict) else {}
    if not conf:
        conf = levels.get("confluence_zones") or {}
    if isinstance(conf, dict) and conf.get("ok"):
        nz = conf.get("nearest_resistance_zone") or {}
        if isinstance(nz, dict):
            center = _f(nz.get("center"))
            if center is not None:
                return center
    return _f(levels.get("nearest_resistance"))


def _structure_watch_zones(
    *,
    support: Optional[float],
    resistance: Optional[float],
    close: Optional[float],
) -> Dict[str, Any]:
    """无策略命中时：用结构位生成观察区（非正式买点）。"""
    watch_entry = None
    stop_zone = None
    take_profit = None
    medium_watch = None

    if support is not None:
        buf = 0.015
        lo = round(support * (1 - buf), 2)
        hi = round(support * (1 + buf), 2)
        watch_entry = {
            "low": lo,
            "high": hi,
            "price": round(support, 2),
            "basis": "structure_watch",
            "label": f"结构支撑观察区（非买点）≈{_fmt_px(support)}",
        }
        stop_px = round(support * 0.98, 2)
        stop_zone = {
            "price": stop_px,
            "low": stop_px,
            "basis": "structure_invalidation",
            "label": f"跌破支撑观察区失效参考 ≈{_fmt_px(stop_px)}",
        }
        medium_watch = {
            "low": lo,
            "high": hi,
            "price": round(support, 2),
            "basis": "structure_support",
            "label": f"回踩结构支撑 {_fmt_px(support)} 附近观察企稳",
        }

    if resistance is not None:
        take_profit = {
            "prices": [round(resistance, 2)],
            "price": round(resistance, 2),
            "basis": "structure_resistance",
            "label": f"结构阻力观察目标 ≈{_fmt_px(resistance)}",
        }

    summary = "暂无策略正式买点，关注结构支撑附近是否企稳"
    if support is not None and close is not None:
        if close <= support * 1.02:
            summary = (
                f"现价 {_fmt_px(close)} 临近支撑 {_fmt_px(support)}，"
                "观察是否企稳；未触发策略买点前不宜追涨"
            )
        else:
            summary = (
                f"现价 {_fmt_px(close)}，可关注回踩支撑 {_fmt_px(support)} 附近能否企稳"
            )
    elif support is not None:
        summary = f"暂无策略正式买点，关注结构支撑 {_fmt_px(support)} 附近是否企稳"

    return {
        "watch_entry": watch_entry,
        "stop_zone": stop_zone,
        "take_profit": take_profit,
        "medium_watch": medium_watch,
        "summary": summary,
    }


def _zone_txt(z: Optional[Dict[str, Any]]) -> str:
    if not z or not isinstance(z, dict):
        return "--"
    lo, hi = _f(z.get("low")), _f(z.get("high"))
    px = _f(z.get("price"))
    if lo is not None and hi is not None:
        return f"{_fmt_px(lo)} – {_fmt_px(hi)}"
    if px is not None:
        return _fmt_px(px)
    if lo is not None:
        return _fmt_px(lo)
    return "--"


def _levels_to_reference(levels: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not levels or not isinstance(levels, dict):
        return None
    classic = levels.get("classic_levels") or levels.get("classic") or {}
    vp = levels.get("volume_profile") or {}
    conf = classic.get("confluence_zones") or levels.get("confluence_zones") or {}
    ref: Dict[str, Any] = {
        "ok": True,
        "last_close": _resolve_close_from_levels(levels),
        "nearest_support": levels.get("nearest_support"),
        "nearest_resistance": levels.get("nearest_resistance"),
        "nearest_fib_support": classic.get("nearest_fib_support"),
        "nearest_fib_resistance": classic.get("nearest_fib_resistance"),
        "nearest_cam_support": classic.get("nearest_cam_support"),
        "nearest_cam_resistance": classic.get("nearest_cam_resistance"),
        "nearest_pivot_support": classic.get("nearest_pivot_support"),
        "nearest_pivot_resistance": classic.get("nearest_pivot_resistance"),
        "volume_profile": vp if isinstance(vp, dict) else {},
        "confluence_zones": conf if isinstance(conf, dict) else {},
        "nearest_vp_support": vp.get("nearest_support") if isinstance(vp, dict) else None,
        "nearest_vp_resistance": vp.get("nearest_resistance") if isinstance(vp, dict) else None,
        "support_levels": levels.get("support_levels") if isinstance(levels.get("support_levels"), list) else [],
        "resistance_levels": levels.get("resistance_levels")
        if isinstance(levels.get("resistance_levels"), list)
        else [],
    }
    if conf.get("ok"):
        nz_s = conf.get("nearest_support_zone") or {}
        nz_r = conf.get("nearest_resistance_zone") or {}
        if isinstance(nz_s, dict) and nz_s.get("center") is not None:
            ref["nearest_confluence_support"] = nz_s.get("center")
        if isinstance(nz_r, dict) and nz_r.get("center") is not None:
            ref["nearest_confluence_resistance"] = nz_r.get("center")
    return ref


def _analyze_strategy_resonance(summaries: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """统计四策略命中共振情况。"""
    hits = [key for key in _STRATEGY_PRIORITY if (summaries.get(key) or {}).get("hit")]
    count = len(hits)
    if count == 0:
        level, label = "none", "无策略命中"
    elif count == 1:
        level, label = "single", "单策略孤立信号"
    elif count == 2:
        level, label = "double", "双策略共振"
    else:
        level, label = "strong", f"强共振（{count}/{len(_STRATEGY_PRIORITY)}）"
    return {
        "hit_count": count,
        "total": len(_STRATEGY_PRIORITY),
        "hit_strategies": hits,
        "level": level,
        "level_label": label,
    }


def _pick_primary_strategy(summaries: Dict[str, Dict[str, Any]]) -> str:
    """选择主策略：按策略命中优先级 + 数值得分微调（有分且高于基准优先）。"""
    hits = [key for key in _STRATEGY_PRIORITY if (summaries.get(key) or {}).get("hit")]
    if not hits:
        return "none"
    if len(hits) == 1:
        return hits[0]

    def _rank_key(k: str) -> tuple:
        s = summaries.get(k) or {}
        score = _f(s.get("score"))
        prio = len(_STRATEGY_PRIORITY) - _STRATEGY_PRIORITY.index(k)
        # 仅对有可比总分（GMS/URT）且明显高分者给予前置加权
        strong_score = 1 if (k in ("urt", "gms") and score is not None and score >= 75.0) else 0
        return (strong_score, prio, score if score is not None else -1e9)

    return max(hits, key=_rank_key)


def _resolve_min_plan_rr(ctx: Dict[str, Any], resonance: Dict[str, Any]) -> tuple:
    """解析盈亏比阈值，返回 (min_rr, source)。"""
    cfg = ctx.get("config") if isinstance(ctx.get("config"), dict) else {}
    raw_cfg = _f(cfg.get("min_plan_rr"))
    if raw_cfg is not None and raw_cfg > 0:
        return float(raw_cfg), "config"
    env_raw = _f(os.getenv("INTEGRATED_PLAN_MIN_RR"))
    if env_raw is not None and env_raw > 0:
        return float(env_raw), "env"
    if int(resonance.get("hit_count") or 0) >= 2:
        return DEFAULT_MIN_PLAN_RR_RESONANT, "default_resonant"
    return DEFAULT_MIN_PLAN_RR_SINGLE, "default_single"


def _trend_stance(trend: Optional[str]) -> tuple:
    t = (trend or "insufficient").strip().lower()
    return _STANCE_MEDIUM_MAP.get(t, ("neutral", "趋势不明"))


def _merge_medium_stance(*stances: str) -> str:
    vals = [s for s in stances if s]
    if not vals:
        return "neutral"
    if "bear" in vals and "bull" not in vals:
        return "bear"
    if "bull" in vals and "bear" not in vals:
        return "bull"
    return "neutral"


def _compute_medium_stance(
    *,
    weekly_st: str,
    monthly_st: str,
    sepa_info: Dict[str, Any],
) -> tuple:
    """中长线立场：由周线 + 月线 + SEPA 趋势模板综合判定（不含江恩等权投票）。"""
    votes = {"bull": 0, "bear": 0}
    labels: List[str] = []

    if weekly_st in ("bull", "bear"):
        votes[weekly_st] += 1
    if monthly_st in ("bull", "bear"):
        votes[monthly_st] += 1

    sepa_ok = bool(sepa_info.get("available"))
    sepa_passed = bool(sepa_info.get("ok"))
    sepa_count = _f(sepa_info.get("ok_count"))
    if sepa_ok:
        if sepa_passed or (sepa_count is not None and sepa_count >= 7):
            votes["bull"] += 1
            labels.append(f"SEPA {int(sepa_count or 0)}/8达标")
        elif sepa_count is not None and sepa_count <= 3:
            votes["bear"] += 1
            labels.append(f"SEPA {int(sepa_count)}/8偏弱")
        elif sepa_count is not None:
            labels.append(f"SEPA {int(sepa_count)}/8过渡")

    if votes["bull"] >= 2 and votes["bear"] == 0:
        return "bull", labels
    if votes["bear"] >= 2 and votes["bull"] == 0:
        return "bear", labels
    if votes["bull"] > votes["bear"] and (weekly_st == "bull" or monthly_st == "bull"):
        return "bull", labels
    if votes["bear"] > votes["bull"] and (weekly_st == "bear" or monthly_st == "bear"):
        return "bear", labels
    return "neutral", labels


def _lower_confidence(conf: str, floor: str = "low") -> str:
    order = {"low": 0, "medium": 1, "high": 2}
    cur = order.get(str(conf or "medium"), 1)
    tgt = order.get(floor, 0)
    if floor == "step_down":
        nxt = max(0, cur - 1)
        return ("low", "medium", "high")[nxt]
    return ("low", "medium", "high")[min(cur, tgt)]


def _extract_section_data(snap: Any) -> Dict[str, Any]:
    if not isinstance(snap, dict):
        return {}
    if snap.get("ok") is False and not snap.get("data"):
        return {}
    data = snap.get("data")
    if isinstance(data, dict):
        return data
    if snap.get("ok") is not False:
        return snap
    return {}


def _apply_flow_and_rs_rules(
    *,
    ctx: Dict[str, Any],
    action: str,
    confidence: str,
    evidence: List[str],
    conflicts: List[str],
) -> tuple:
    """P0：将 RS、资金流向、主力入场、集合竞价接入决策闭环。"""
    conf_n = str(confidence or "medium")
    checks: Dict[str, Any] = {}

    # 1. RS 相对强度
    rs_data = _extract_section_data(ctx.get("rs"))
    rs_rating = _f(rs_data.get("rs_rating"))
    if rs_rating is not None:
        rs_label = str(rs_data.get("strength_label") or "")
        status = "neutral"
        if rs_rating < 30:
            status = "weak"
            msg = f"RS 相对强度极弱（{int(rs_rating)}，{rs_label or '弱势'}）"
            if action == "buy":
                conflicts.append(f"{msg}：逆势追买风险高，降置信为低")
                conf_n = _lower_confidence(conf_n, "low")
            else:
                evidence.append(msg)
        elif rs_rating < 50:
            status = "subpar"
            msg = f"RS 相对强度偏弱（{int(rs_rating)}）"
            if action == "buy" and conf_n == "high":
                conf_n = _lower_confidence(conf_n, "medium")
            evidence.append(msg)
        elif rs_rating >= 80:
            status = "strong"
            evidence.append(f"RS 相对强度强势（{int(rs_rating)}，{rs_label or '领涨'}）")
        else:
            evidence.append(f"RS 相对强度中等（{int(rs_rating)}）")
        checks["rs"] = {
            "ok": True,
            "rs_rating": int(rs_rating),
            "status": status,
            "label": rs_label or status,
        }
    else:
        checks["rs"] = {"ok": False, "status": "unavailable"}

    # 2. 主力入场判定
    mfe_data = _extract_section_data(ctx.get("main_force_entry"))
    mfe_verdict = str(mfe_data.get("verdict") or "").strip().lower()
    if mfe_verdict and mfe_verdict != "insufficient_data":
        mfe_label = str(mfe_data.get("verdict_label") or mfe_verdict)
        if mfe_verdict == "net_outflow":
            if action == "buy":
                conflicts.append(f"主力入场判定为「{mfe_label}」：与买点背离，降置信为低")
                conf_n = _lower_confidence(conf_n, "low")
            else:
                evidence.append(f"主力资金：{mfe_label}")
        elif mfe_verdict in ("accumulating", "high_catch"):
            evidence.append(f"主力资金：{mfe_label}（正面印证）")
        else:
            evidence.append(f"主力资金：{mfe_label}")
        checks["main_force_entry"] = {
            "ok": True,
            "verdict": mfe_verdict,
            "label": mfe_label,
        }
    else:
        checks["main_force_entry"] = {"ok": False, "status": "unavailable"}

    # 3. 20 日资金流向
    ff_data = _extract_section_data(ctx.get("fund_flow"))
    ff_analysis = ff_data.get("analysis") if isinstance(ff_data.get("analysis"), dict) else {}
    ff_series = ff_data.get("series") if isinstance(ff_data.get("series"), list) else []
    net_sum = _f(ff_analysis.get("net_sum"))
    recent5 = ff_series[-5:] if ff_series else []
    recent5_nets = [_f(r.get("net_amount")) for r in recent5 if isinstance(r, dict)]
    recent5_nets = [x for x in recent5_nets if x is not None]
    outflow_days_5 = sum(1 for x in recent5_nets if x < 0)
    recent5_sum = sum(recent5_nets) if recent5_nets else None

    if net_sum is not None or recent5_sum is not None:
        sustained_outflow = bool(
            (net_sum is not None and net_sum < 0)
            and (outflow_days_5 >= 4 or (recent5_sum is not None and recent5_sum < 0))
        )
        sustained_inflow = bool(
            (net_sum is not None and net_sum > 0)
            and (recent5_sum is not None and recent5_sum > 0)
            and outflow_days_5 <= 1
        )
        if sustained_outflow:
            msg = f"20日资金净额为负且近5日{outflow_days_5}日净流出（持续流出）"
            if action == "buy":
                conflicts.append(f"{msg}：宜等待止跌承接")
                conf_n = _lower_confidence(conf_n, "medium")
            else:
                evidence.append(msg)
            ff_status = "outflow"
        elif sustained_inflow:
            evidence.append("20日资金净流入且近5日维持流入")
            ff_status = "inflow"
        else:
            ff_status = "neutral"
        checks["fund_flow"] = {
            "ok": True,
            "status": ff_status,
            "net_sum": net_sum,
            "recent5_net_sum": recent5_sum,
            "recent5_outflow_days": outflow_days_5,
        }
    else:
        checks["fund_flow"] = {"ok": False, "status": "unavailable"}

    # 4. 集合竞价（仅短线开盘参考）
    auc_data = _extract_section_data(ctx.get("auction"))
    auc_pct = _f(
        auc_data.get("change_percent")
        or auc_data.get("pct_chg")
        or auc_data.get("open_pct")
        or auc_data.get("auction_change_pct")
    )
    if auc_pct is not None:
        if auc_pct <= -3.0:
            if action == "buy":
                conflicts.append(f"集合竞价大幅低开（{auc_pct:+.2f}%），警惕开盘抛压")
            else:
                evidence.append(f"集合竞价大幅低开（{auc_pct:+.2f}%）")
            auc_status = "weak"
        elif auc_pct >= 2.0:
            evidence.append(f"集合竞价偏强（{auc_pct:+.2f}%）")
            auc_status = "strong"
        else:
            auc_status = "neutral"
        checks["auction"] = {"ok": True, "change_percent": round(auc_pct, 2), "status": auc_status}
    else:
        checks["auction"] = {"ok": False, "status": "unavailable"}

    return conf_n, checks, evidence, conflicts


def _apply_market_context_gate(
    *,
    ctx: Dict[str, Any],
    action: str,
    confidence: str,
    evidence: List[str],
    conflicts: List[str],
) -> tuple:
    """P1：大盘环境 + 所属行业板块强弱顶部闸门。"""
    conf_n = str(confidence or "medium")
    mc_data = _extract_section_data(ctx.get("market_context"))
    index_ctx = mc_data.get("index") if isinstance(mc_data.get("index"), dict) else {}
    sector_ctx = mc_data.get("sector") if isinstance(mc_data.get("sector"), dict) else {}

    idx_regime = str(index_ctx.get("regime") or "unknown")
    sec_strength = str(sector_ctx.get("strength") or "unknown")
    idx_name = str(index_ctx.get("index_name") or "大盘")
    sec_name = str(sector_ctx.get("board_name") or "行业板块")

    if index_ctx.get("ok"):
        evidence.append(f"大盘环境（{idx_name}）：{index_ctx.get('regime_label') or idx_regime}")
        if idx_regime == "bear" and action == "buy":
            conflicts.append(f"大盘环境偏空（{idx_name}）：系统性逆风，强制降置信/控仓")
            conf_n = _lower_confidence(conf_n, "low")

    if sector_ctx.get("ok"):
        evidence.append(f"板块强弱（{sec_name}）：{sector_ctx.get('strength_label') or sec_strength}")
        if sec_strength == "weak" and action == "buy":
            conflicts.append(f"所属板块弱势（{sec_name}）：缺乏板块共振，谨防补跌")
            if conf_n == "high":
                conf_n = _lower_confidence(conf_n, "medium")

    if idx_regime == "bull" and sec_strength == "strong" and action == "buy":
        evidence.append("大盘与所属板块双顺风共振")

    summary = {
        "index": index_ctx if index_ctx else None,
        "sector": sector_ctx if sector_ctx else None,
        "headwind": bool(idx_regime == "bear" or sec_strength == "weak"),
        "tailwind": bool(idx_regime == "bull" and sec_strength == "strong"),
    }
    return conf_n, summary, evidence, conflicts


def _apply_fundamental_gate(
    *,
    ctx: Dict[str, Any],
    action: str,
    confidence: str,
    evidence: List[str],
    conflicts: List[str],
) -> tuple:
    """P2：基本面与近期公告排雷闸门。"""
    conf_n = str(confidence or "medium")
    ff_data = _extract_section_data(ctx.get("fundamental_flags"))
    if not ff_data:
        return conf_n, None, evidence, conflicts

    high_cnt = int(ff_data.get("high_risk_count") or 0)
    mid_cnt = int(ff_data.get("medium_risk_count") or 0)
    flags = ff_data.get("flags") if isinstance(ff_data.get("flags"), list) else []
    high_labels = [str(f.get("label") or "") for f in flags if f.get("severity") == "high" and f.get("label")]
    mid_labels = [str(f.get("label") or "") for f in flags if f.get("severity") == "medium" and f.get("label")]
    pos_labels = [str(f.get("label") or "") for f in flags if f.get("severity") == "positive" and f.get("label")]

    if high_cnt > 0:
        detail = "；".join(high_labels[:2])
        if action == "buy":
            conflicts.append(f"基本面/公告高风险排雷命中（{detail}）：降置信为低")
            conf_n = _lower_confidence(conf_n, "low")
        else:
            evidence.append(f"排雷高风险：{detail}")
    elif mid_cnt > 0:
        detail = "；".join(mid_labels[:2])
        if action == "buy" and conf_n == "high":
            conf_n = _lower_confidence(conf_n, "medium")
        evidence.append(f"排雷关注：{detail}")

    if pos_labels:
        evidence.append(f"基本面亮点：{'；'.join(pos_labels[:2])}")

    return conf_n, ff_data, evidence, conflicts


def _decision_lines(
    *,
    summaries: Dict[str, Dict[str, Any]],
    primary: str,
    primary_name: str,
    action: str,
    advice: Dict[str, Any],
    conflicts: List[str],
) -> List[str]:
    """报告顶部三句：资格、触发、最大风险。后面的模块只作证据。"""
    hits = sum(1 for key in _STRATEGY_PRIORITY if (summaries.get(key) or {}).get("hit"))
    action_label = _ACTION_LABELS.get(action, action)
    if action == "buy":
        line1 = f"今天：有交易资格（{hits}/4，主策略 {primary_name}）"
    elif primary == "none":
        line1 = "今天：无交易资格（0/4）"
    else:
        line1 = f"今天：无买入资格（{hits}/4 有信号，已降为{action_label}）"

    entry = advice.get("buy_zone") if isinstance(advice.get("buy_zone"), dict) else None
    entry_label = str((entry or {}).get("label") or "").strip()
    if action == "buy" and entry_label:
        line2 = f"触发：{entry_label}"
    elif entry_label:
        line2 = f"唯一观察：{entry_label}"
    else:
        line2 = "触发：暂无待执行价位"

    stop = advice.get("stop_zone") if isinstance(advice.get("stop_zone"), dict) else None
    stop_label = str((stop or {}).get("label") or "").strip()
    if stop_label:
        line3 = f"最大风险：{stop_label}"
    elif conflicts:
        line3 = f"最大风险：{conflicts[0]}"
    else:
        line3 = "最大风险：暂无单独失效位"
    return [line1, line2, line3]


def _short_bias_label(bias: Optional[str]) -> str:
    b = (bias or "").strip().lower()
    if b in ("看多", "bull", "bullish"):
        return "看多"
    if b in ("看空", "bear", "bearish"):
        return "看空"
    if b in ("震荡", "range", "neutral"):
        return "震荡"
    if b == "insufficient":
        return "样本不足"
    return bias or ""


def _build_row_for_advice(
    raw_row: Optional[Dict[str, Any]],
    *,
    levels: Optional[Dict[str, Any]],
    tactical: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    row = dict(raw_row or {})
    lv = levels or {}
    if lv.get("nearest_support") is not None:
        row["nearest_support"] = lv.get("nearest_support")
    if lv.get("nearest_resistance") is not None:
        row["nearest_resistance"] = lv.get("nearest_resistance")
    if isinstance(lv.get("support_levels"), list):
        row["support_levels"] = lv.get("support_levels")
    if isinstance(lv.get("resistance_levels"), list):
        row["resistance_levels"] = lv.get("resistance_levels")
    lc = _resolve_close_from_levels(lv)
    if lc is not None:
        row["close"] = lc
        row["last_close"] = lc
    st = row.get("structure") if isinstance(row.get("structure"), dict) else {}
    if not st and lv:
        st = {}
        if lv.get("nearest_support") is not None:
            st["nearest_support"] = lv.get("nearest_support")
        if lv.get("nearest_resistance") is not None:
            st["nearest_resistance"] = lv.get("nearest_resistance")
        if st:
            row["structure"] = st
    if tactical and isinstance(tactical, dict):
        row["pattern_tactical"] = tactical
        row["tactical"] = tactical
    return row


def _extract_ms(swing: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not swing or not isinstance(swing, dict):
        return {}
    data = swing.get("data") if isinstance(swing.get("data"), dict) else swing
    ms = data.get("market_structure") if isinstance(data.get("market_structure"), dict) else data
    weekly = data.get("weekly") if isinstance(data.get("weekly"), dict) else {}
    monthly = data.get("monthly") if isinstance(data.get("monthly"), dict) else {}
    sepa = data.get("sepa_trend") if isinstance(data.get("sepa_trend"), dict) else {}
    smc = ms.get("smc") if isinstance(ms.get("smc"), dict) else {}
    last_ev = smc.get("last_event") if isinstance(smc.get("last_event"), dict) else None
    bull_ob = None
    bear_ob = None
    for b in smc.get("order_blocks") or []:
        if not isinstance(b, dict) or b.get("status") != "active":
            continue
        d = str(b.get("direction") or "")
        if d == "bullish" and bull_ob is None:
            bull_ob = b
        elif d == "bearish" and bear_ob is None:
            bear_ob = b
    bull_fvg = None
    for f in smc.get("fvgs") or []:
        if not isinstance(f, dict):
            continue
        if f.get("direction") != "bullish":
            continue
        if f.get("status") not in ("open", "partial"):
            continue
        bull_fvg = f
        break
    return {
        "daily_trend": ms.get("trend"),
        "daily_trend_label": ms.get("trend_label") or ms.get("trend"),
        "weekly_trend": weekly.get("trend"),
        "weekly_trend_label": weekly.get("trend_label") or weekly.get("trend"),
        "monthly_trend": monthly.get("trend"),
        "monthly_trend_label": monthly.get("trend_label") or monthly.get("trend"),
        "sepa_trend": {
            "available": bool(sepa.get("conditions")),
            "ok": bool(sepa.get("ok")),
            "ok_count": sepa.get("ok_count"),
            "metrics": sepa.get("metrics") or {},
            "failed": sepa.get("failed") or [],
            "reason": sepa.get("reason") or "",
        }
        if sepa
        else {"available": False, "ok": False, "ok_count": None, "metrics": {}, "failed": []},
        "counter_trend_note": data.get("counter_trend_note") or ms.get("counter_trend_note"),
        "summary": ms.get("summary"),
        "weekly_summary": weekly.get("summary"),
        "smc_summary": smc.get("summary"),
        "smc_last_event": last_ev,
        "smc_active_ob": bull_ob or bear_ob,
        "smc_bull_ob": bull_ob,
        "smc_bear_ob": bear_ob,
        "smc_bull_fvg": bull_fvg,
        "smc_ok": bool(smc.get("ok")),
    }


def _zone_range(z: Optional[Dict[str, Any]]) -> Optional[tuple]:
    if not z or not isinstance(z, dict):
        return None
    lo, hi = _f(z.get("low")), _f(z.get("high"))
    px = _f(z.get("price"))
    if lo is not None and hi is not None:
        if lo > hi:
            lo, hi = hi, lo
        return (lo, hi)
    if px is not None:
        return (px, px)
    if lo is not None:
        return (lo, lo)
    if hi is not None:
        return (hi, hi)
    return None


def _intersect_entry_with_band(
    entry: Optional[Dict[str, Any]],
    band_lo: float,
    band_hi: float,
    *,
    label: str,
    basis: str,
) -> Optional[Dict[str, Any]]:
    """买入/观察区与 SMC 价带取交集；无交集返回 None。"""
    if band_lo > band_hi:
        band_lo, band_hi = band_hi, band_lo
    rng = _zone_range(entry)
    if rng is None:
        mid = round((band_lo + band_hi) / 2.0, 2)
        return {
            "low": round(band_lo, 2),
            "high": round(band_hi, 2),
            "price": mid,
            "basis": basis,
            "label": label,
        }
    lo, hi = rng
    ilo, ihi = max(lo, band_lo), min(hi, band_hi)
    if ilo > ihi:
        return None
    mid = round((ilo + ihi) / 2.0, 2)
    return {
        "low": round(ilo, 2),
        "high": round(ihi, 2),
        "price": mid,
        "basis": basis,
        "label": label,
    }


def _band_from_block(block: Dict[str, Any]) -> Optional[tuple]:
    lo, hi = _f(block.get("low")), _f(block.get("high"))
    if lo is None or hi is None:
        return None
    if lo > hi:
        lo, hi = hi, lo
    return (lo, hi)


def _tighten_long_stop(
    stop_zone: Optional[Dict[str, Any]],
    floor: float,
    *,
    label: str,
) -> Dict[str, Any]:
    """多头止损抬至 floor（更严）；保留原止损若已更高。"""
    floor = round(float(floor), 2)
    old_px = None
    if stop_zone and isinstance(stop_zone, dict):
        old_px = _f(stop_zone.get("price"))
        if old_px is None:
            old_px = _f(stop_zone.get("low"))
    new_px = floor if old_px is None else max(old_px, floor)
    return {
        "price": round(new_px, 2),
        "low": round(new_px, 2),
        "basis": "smc_ob_stop",
        "label": label,
    }


def _smc_event_flags(last_ev: Optional[Dict[str, Any]]) -> Dict[str, bool]:
    if not last_ev:
        return {
            "choch_bull": False,
            "choch_bear": False,
            "bos_bull": False,
            "bos_bear": False,
        }
    et = str(last_ev.get("type") or "").lower()
    direction = str(last_ev.get("direction") or "").lower()
    return {
        "choch_bull": et == "choch" and direction == "bullish",
        "choch_bear": et == "choch" and direction == "bearish",
        "bos_bull": et == "bos" and direction == "bullish",
        "bos_bear": et == "bos" and direction == "bearish",
    }


def _apply_smc_soft_overlay(
    *,
    advice: Dict[str, Any],
    action: str,
    confidence: str,
    ms_info: Dict[str, Any],
    short_bias: str,
    evidence: List[str],
    conflicts: List[str],
) -> tuple:
    """
    策略定资格；SMC 软调价区与置信。
    不取消策略买点；FVG 单独不开仓；不做空。
    """
    notes: List[str] = []
    action_n = str(action or "watch")
    conf_n = str(confidence or "medium")
    flags = _smc_event_flags(ms_info.get("smc_last_event"))
    bull_ob = ms_info.get("smc_bull_ob") if isinstance(ms_info.get("smc_bull_ob"), dict) else None
    bear_ob = ms_info.get("smc_bear_ob") if isinstance(ms_info.get("smc_bear_ob"), dict) else None
    bull_fvg = ms_info.get("smc_bull_fvg") if isinstance(ms_info.get("smc_bull_fvg"), dict) else None

    if action_n == "buy":
        entry = advice.get("buy_zone") if isinstance(advice.get("buy_zone"), dict) else None
        applied = False
        if bull_ob:
            band = _band_from_block(bull_ob)
            if band:
                inter = _intersect_entry_with_band(
                    entry,
                    band[0],
                    band[1],
                    label=f"策略买区 ∩ 看涨OB [{_fmt_px(band[0])}–{_fmt_px(band[1])}]",
                    basis="smc_ob_intersect",
                )
                if inter:
                    advice["buy_zone"] = inter
                    floor = band[0] * 0.995
                    advice["stop_zone"] = _tighten_long_stop(
                        advice.get("stop_zone") if isinstance(advice.get("stop_zone"), dict) else None,
                        floor,
                        label=f"止损参考：OB下沿缓冲 ≈{_fmt_px(floor)}",
                    )
                    notes.append("买入区已与活跃看涨OB取交集；止损按OB下沿收紧")
                    evidence.append(f"SMC调仓：买区∩看涨OB [{_fmt_px(band[0])}–{_fmt_px(band[1])}]")
                    applied = True
                else:
                    notes.append("活跃看涨OB与策略买区无重合，保留原买区")
                    evidence.append("SMC：看涨OB与买区未重合，价区未改")
        if not applied and bull_fvg:
            band = _band_from_block(bull_fvg)
            if band:
                inter = _intersect_entry_with_band(
                    entry,
                    band[0],
                    band[1],
                    label=f"策略买区 ∩ 看涨FVG [{_fmt_px(band[0])}–{_fmt_px(band[1])}]",
                    basis="smc_fvg_intersect",
                )
                if inter:
                    advice["buy_zone"] = inter
                    notes.append("买入区已与未填看涨FVG取交集（FVG不单独开仓）")
                    evidence.append(
                        f"SMC调仓：买区∩看涨FVG [{_fmt_px(band[0])}–{_fmt_px(band[1])}]"
                    )
                    applied = True
                else:
                    notes.append("看涨FVG与策略买区无重合，保留原买区")

        if flags["choch_bear"] or bear_ob:
            conflicts.append("SMC结构偏空（看跌CHOCH或活跃看跌OB）：不取消策略买点，仅试错仓、降置信")
            conf_n = "low"
            notes.append("结构转空旁证：仓位降级为试错")

    elif action_n == "watch":
        if flags["choch_bear"]:
            advice["summary"] = (
                "看跌CHOCH后暂无策略买点：等结构再确认，勿把观察区当作隐性买点"
            )
            notes.append("看跌CHOCH：观察区降级为结构等待")
            conf_n = "low"
        elif bull_ob:
            band = _band_from_block(bull_ob)
            if band:
                mid = round((band[0] + band[1]) / 2.0, 2)
                advice["buy_zone"] = {
                    "low": round(band[0], 2),
                    "high": round(band[1], 2),
                    "price": mid,
                    "basis": "smc_ob_watch",
                    "label": f"看涨OB观察区（非买点）[{_fmt_px(band[0])}–{_fmt_px(band[1])}]",
                }
                stop_px = round(band[0] * 0.98, 2)
                advice["stop_zone"] = {
                    "price": stop_px,
                    "low": stop_px,
                    "basis": "smc_ob_invalidation",
                    "label": f"跌破看涨OB下沿失效参考 ≈{_fmt_px(stop_px)}",
                }
                advice["deeper_watch"] = dict(advice["buy_zone"])
                advice["summary"] = (
                    f"暂无策略正式买点；优先观察回踩看涨OB [{_fmt_px(band[0])}–{_fmt_px(band[1])}] 是否企稳"
                )
                notes.append("无策略命中：观察区优先用活跃看涨OB")
                evidence.append(
                    f"SMC观察：看涨OB [{_fmt_px(band[0])}–{_fmt_px(band[1])}]（非买点）"
                )
        elif bull_fvg:
            band = _band_from_block(bull_fvg)
            if band:
                mid = round((band[0] + band[1]) / 2.0, 2)
                advice["buy_zone"] = {
                    "low": round(band[0], 2),
                    "high": round(band[1], 2),
                    "price": mid,
                    "basis": "smc_fvg_watch",
                    "label": f"看涨FVG观察区（非买点）[{_fmt_px(band[0])}–{_fmt_px(band[1])}]",
                }
                advice["deeper_watch"] = dict(advice["buy_zone"])
                advice["summary"] = (
                    f"暂无策略正式买点；可关注未填看涨FVG [{_fmt_px(band[0])}–{_fmt_px(band[1])}] 回补企稳"
                )
                notes.append("无策略命中：观察区次选未填看涨FVG")
                evidence.append(
                    f"SMC观察：看涨FVG [{_fmt_px(band[0])}–{_fmt_px(band[1])}]（非买点）"
                )

    # 日周冲突 + 反向 CHOCH → 强制低置信
    has_counter = bool(ms_info.get("counter_trend_note"))
    weekly_bear = str(ms_info.get("weekly_trend") or "") == "downtrend"
    if action_n == "buy" and (has_counter or weekly_bear) and flags["choch_bear"]:
        conflicts.append("日周逆势叠加看跌CHOCH：强制低置信，仅试错或不做")
        conf_n = "low"
    if action_n == "buy" and has_counter and flags["choch_bull"]:
        # 逆势中出现看涨 CHOCH：仍低置信，但可作旁证
        notes.append("日周冲突下出现看涨CHOCH，仅作结构旁证，不抬置信")
        if conf_n == "high":
            conf_n = "medium"

    # 形态与 CHOCH 并列不覆盖
    if short_bias == "看空" and flags["choch_bull"]:
        conflicts.append("形态短线看空与看涨CHOCH并存：并列对照，互不覆盖")
    if short_bias == "看多" and flags["choch_bear"]:
        conflicts.append("形态短线看多与看跌CHOCH并存：并列对照，互不覆盖")

    if notes:
        advice["smc_notes"] = notes
        # 摘要尾部轻量标注
        base_sum = str(advice.get("summary") or "").strip()
        tag = "；".join(notes[:2])
        if tag and tag not in base_sum:
            advice["summary"] = f"{base_sum}｜{tag}" if base_sum else tag

    return advice, action_n, conf_n, evidence, conflicts


def _extract_gann(gann: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not gann or not isinstance(gann, dict):
        return {}
    data = gann.get("data") if isinstance(gann.get("data"), dict) else gann
    gt = data.get("gann_trend") if isinstance(data.get("gann_trend"), dict) else {}
    verdict = gt.get("verdict") if isinstance(gt.get("verdict"), dict) else {}
    tw = gt.get("time_windows") if isinstance(gt.get("time_windows"), list) else []
    near_tw = [w for w in tw if isinstance(w, dict) and w.get("status") in ("near", "active", "due")]
    return {
        "ok": bool(gt.get("ok")),
        "bias": verdict.get("bias"),
        "bias_label": verdict.get("bias_label") or verdict.get("bias"),
        "summary": verdict.get("summary"),
        "disclaimer": gt.get("disclaimer"),
        "near_time_windows": near_tw[:3],
    }


def build_integrated_trade_plan(ctx: Dict[str, Any]) -> Dict[str, Any]:
    """合成综合交易策略。ctx 含 strategy_pack / levels / pattern / swing / gann / meta。"""
    meta = ctx.get("meta") if isinstance(ctx.get("meta"), dict) else {}
    strategy_pack = ctx.get("strategy_pack") if isinstance(ctx.get("strategy_pack"), dict) else {}
    summaries = strategy_pack.get("summaries") if isinstance(strategy_pack.get("summaries"), dict) else {}
    raw_rows = strategy_pack.get("rows") if isinstance(strategy_pack.get("rows"), dict) else {}

    levels_data = None
    lv_snap = ctx.get("levels")
    if isinstance(lv_snap, dict):
        levels_data = lv_snap.get("data") if isinstance(lv_snap.get("data"), dict) else lv_snap
    ref = _levels_to_reference(levels_data)

    pattern_snap = ctx.get("pattern") if isinstance(ctx.get("pattern"), dict) else {}
    tactical = pattern_snap.get("tactical") if isinstance(pattern_snap.get("tactical"), dict) else None
    short_bias = _short_bias_label(
        (tactical or {}).get("short_bias") or (tactical or {}).get("bias")
    )

    ms_info = _extract_ms(ctx.get("swing"))
    gann_info = _extract_gann(ctx.get("gann"))

    resonance = _analyze_strategy_resonance(summaries)
    primary = _pick_primary_strategy(summaries)
    evidence: List[str] = []
    conflicts: List[str] = []

    primary_summary = summaries.get(primary) or {}
    if primary != "none":
        evidence.append(
            f"主策略 {primary_summary.get('name') or primary.upper()}："
            f"{primary_summary.get('label') or '--'}（{primary_summary.get('reason') or ''}）"
        )
        if resonance["hit_count"] >= 2:
            hit_names = "/".join(s.upper() for s in resonance["hit_strategies"])
            evidence.append(f"多策略共振：{resonance['level_label']}（{hit_names}）")
        else:
            evidence.append("单策略信号（1/4），注意结合量价与环境二次确认")
    else:
        evidence.append("四策略均未命中：以结构位与趋势旁证为主")

    if levels_data:
        ns, nr = levels_data.get("nearest_support"), levels_data.get("nearest_resistance")
        if ns is not None or nr is not None:
            evidence.append(
                f"结构位：支撑 {_fmt_px(ns)} / 阻力 {_fmt_px(nr)}"
            )

    if short_bias:
        evidence.append(f"形态短线：{short_bias}")
    if ms_info.get("daily_trend_label"):
        evidence.append(f"日线趋势：{ms_info.get('daily_trend_label')}")
    if ms_info.get("weekly_trend_label"):
        evidence.append(f"周线趋势：{ms_info.get('weekly_trend_label')}")
    if ms_info.get("monthly_trend_label"):
        evidence.append(f"月线趋势：{ms_info.get('monthly_trend_label')}")
    sepa_info = ms_info.get("sepa_trend") or {}
    if sepa_info.get("available"):
        sepa_cnt = sepa_info.get("ok_count")
        sepa_q = (sepa_info.get("metrics") or {}).get("trend_quality")
        evidence.append(
            f"SEPA趋势模板：{sepa_cnt}/8 {'达标' if sepa_info.get('ok') else '未达标'}"
            + (f"（质量 {sepa_q}）" if sepa_q is not None else "")
        )
    last_ev = ms_info.get("smc_last_event")
    if isinstance(last_ev, dict) and last_ev.get("type"):
        evidence.append(
            f"SMC：{str(last_ev.get('type') or '').upper()}"
            f"{('·' + str(last_ev.get('event_key'))) if last_ev.get('event_key') else ''}"
            f"{(' @ ' + str(last_ev.get('level'))) if last_ev.get('level') is not None else ''}"
        )
    active_ob = ms_info.get("smc_active_ob")
    if isinstance(active_ob, dict):
        d = "看涨" if active_ob.get("direction") == "bullish" else "看跌"
        evidence.append(
            f"活跃{d}OB [{active_ob.get('low')}–{active_ob.get('high')}]"
        )
    if gann_info.get("bias_label"):
        evidence.append(f"江恩几何旁证：{gann_info.get('bias_label')}（不参与中长线等权投票）")

    # trade advice from primary strategy
    advice: Dict[str, Any] = {}
    if primary != "none":
        raw = raw_rows.get(primary)
        row = _build_row_for_advice(raw, levels=levels_data, tactical=tactical)
        advice = build_trade_advice(primary, row, reference_levels=ref)
    else:
        # 无命中：结构观察区（非正式买点）
        kde_s = _best_support_level(levels_data)
        kde_r = _best_resistance_level(levels_data)
        lc = _resolve_close_from_levels(levels_data)
        struct = _structure_watch_zones(support=kde_s, resistance=kde_r, close=lc)
        advice = {
            "action": "watch",
            "confidence": "low",
            "summary": struct["summary"],
            "buy_zone": struct["watch_entry"],
            "stop_zone": struct["stop_zone"],
            "take_profit": struct["take_profit"],
            "deeper_watch": struct["medium_watch"],
            "kde_support": round(kde_s, 2) if kde_s is not None else None,
            "kde_resistance": round(kde_r, 2) if kde_r is not None else None,
            "key_levels": {
                "support": round(kde_s, 2) if kde_s is not None else None,
                "resistance": round(kde_r, 2) if kde_r is not None else None,
                "close": round(lc, 2) if lc is not None else None,
            },
            "horizon": None,
            "sell_triggers": [],
        }
        if kde_s is not None:
            evidence.append(f"观察回踩支撑 {_fmt_px(kde_s)} 附近（非买点）")
        if lc is not None:
            evidence.append(f"现价 {_fmt_px(lc)}")

    action = str(advice.get("action") or "watch")
    confidence = str(advice.get("confidence") or "medium")

    # P1：多策略共振抬升无冲突时的初始置信度
    if action == "buy" and resonance["hit_count"] >= 2 and confidence == "medium":
        confidence = "high"

    # SMC 软增强：不改策略资格，只调价区/置信/冲突
    advice, action, confidence, evidence, conflicts = _apply_smc_soft_overlay(
        advice=advice,
        action=action,
        confidence=confidence,
        ms_info=ms_info,
        short_bias=short_bias,
        evidence=evidence,
        conflicts=conflicts,
    )

    min_plan_rr, rr_threshold_source = _resolve_min_plan_rr(ctx, resonance)
    plan_rr = _plan_rr_from_advice(advice)
    if action == "buy" and plan_rr is not None and plan_rr < min_plan_rr:
        action = "watch"
        confidence = "low"
        conflicts.append(
            f"按入场/止损/止盈测算盈亏比仅≈{plan_rr:.2f}，不足 {min_plan_rr:.1f}，降级为观察"
        )

    # 形态与短线 action 冲突
    if short_bias == "看空" and action == "buy":
        conflicts.append("形态短线偏空，与策略买点并存，宜降仓或等待确认")
        confidence = "low"
    elif short_bias == "看多" and action == "watch":
        if confidence == "low" and not (
            _smc_event_flags(ms_info.get("smc_last_event")).get("choch_bear")
        ):
            confidence = "medium"

    # P0：RS / 资金流 / 主力入场 / 集合竞价 规则闭环
    confidence, signal_checks, evidence, conflicts = _apply_flow_and_rs_rules(
        ctx=ctx,
        action=action,
        confidence=confidence,
        evidence=evidence,
        conflicts=conflicts,
    )

    # P1：大盘环境 + 所属板块强弱顶部闸门
    confidence, market_context_summary, evidence, conflicts = _apply_market_context_gate(
        ctx=ctx,
        action=action,
        confidence=confidence,
        evidence=evidence,
        conflicts=conflicts,
    )

    # P2：基本面与公告排雷闸门
    confidence, fundamental_summary, evidence, conflicts = _apply_fundamental_gate(
        ctx=ctx,
        action=action,
        confidence=confidence,
        evidence=evidence,
        conflicts=conflicts,
    )

    daily_st, daily_lab = _trend_stance(ms_info.get("daily_trend"))
    weekly_st, weekly_lab = _trend_stance(ms_info.get("weekly_trend"))
    monthly_st, monthly_lab = _trend_stance(ms_info.get("monthly_trend"))
    if ms_info.get("counter_trend_note"):
        conflicts.append(str(ms_info["counter_trend_note"]))
    elif daily_st == "bull" and weekly_st == "bear":
        conflicts.append("日线偏多但周线偏空，短线与中长线节奏可能不一致")
    elif daily_st == "bear" and weekly_st == "bull":
        conflicts.append("日线偏空但周线偏多，宜等待日线企稳再跟")

    # 江恩仅作几何旁证，不再与周线等权合并
    _gann_st, gann_lab = _GANN_BIAS_MAP.get(
        str(gann_info.get("bias") or "").lower(), ("neutral", "")
    )
    stance_medium, sepa_labels = _compute_medium_stance(
        weekly_st=weekly_st,
        monthly_st=monthly_st,
        sepa_info=sepa_info,
    )
    stance_medium_labels: List[str] = []
    if weekly_lab and weekly_lab != "样本不足":
        stance_medium_labels.append(f"周线{weekly_lab}")
    if monthly_lab and monthly_lab != "样本不足":
        stance_medium_labels.append(f"月线{monthly_lab}")
    stance_medium_labels.extend(sepa_labels)
    if not stance_medium_labels:
        stance_medium_labels.append(weekly_lab or "中性观察")
    bias_label = " / ".join([x for x in stance_medium_labels if x])

    if action == "buy" and stance_medium == "bear":
        conflicts.append("短线有买点但中长线偏空，宜小仓或快进快出")
        if confidence == "high":
            confidence = "medium"

    horizon = advice.get("horizon") if isinstance(advice.get("horizon"), dict) else {}
    medium_watch = None
    if horizon.get("medium_term") and isinstance(horizon["medium_term"], dict):
        medium_watch = horizon["medium_term"].get("watch")
    if not medium_watch:
        medium_watch = advice.get("deeper_watch")

    ma20 = None
    if horizon.get("medium_term") and isinstance(horizon["medium_term"], dict):
        ma20 = horizon["medium_term"].get("ma20")
    sepa_metrics = sepa_info.get("metrics") if isinstance(sepa_info.get("metrics"), dict) else {}
    ma60 = sepa_metrics.get("ma60")
    if ma60 is None:
        ma60 = sepa_metrics.get("ma50")
    ma120 = sepa_metrics.get("ma120")
    if ma120 is None:
        ma120 = sepa_metrics.get("ma150")
    ma200 = sepa_metrics.get("ma200")

    exit_triggers: List[str] = []
    if advice.get("sell_triggers"):
        for t in advice["sell_triggers"]:
            if isinstance(t, dict) and t.get("label"):
                exit_triggers.append(str(t["label"]))
    if weekly_st == "bear":
        exit_triggers.append("周线趋势转弱或跌破最近 HL 结构")
    if monthly_st == "bear":
        exit_triggers.append("月线结构处于下降趋势，反弹注意逢高减仓")
    # 江恩时间窗已从退出触发器中移出，仅作为弱提示保留于 gann_time_windows
    gann_tw_notes: List[str] = []
    if gann_info.get("near_time_windows"):
        for w in gann_info["near_time_windows"]:
            gann_tw_notes.append(
                f"江恩时间窗 {w.get('label') or w.get('bars') or w.get('window')}（{w.get('status_label') or w.get('status')}，仅弱提示）"
            )
    stop_z = advice.get("stop_zone")
    if stop_z:
        exit_triggers.append(f"跌破止损参考 {_zone_txt(stop_z)}")

    holding_parts: List[str] = []
    if stance_medium == "bull":
        holding_parts.append("中长线偏多：回踩关键均线或结构支撑不破可持有或分批加仓")
    elif stance_medium == "bear":
        holding_parts.append("中长线偏空：反弹至压力附近宜减仓，不宜重仓抄底")
    else:
        holding_parts.append("中长线震荡：区间操作，突破/跌破结构再顺势")
    if ma20 is not None:
        holding_parts.append(f"MA20≈{_fmt_px(ma20)} 作短波段回撤观察")
    if ma60 is not None and ma200 is not None:
        holding_parts.append(
            f"均线 MA60≈{_fmt_px(ma60)} / MA120≈{_fmt_px(ma120)} / MA200≈{_fmt_px(ma200)}"
        )
    if medium_watch and isinstance(medium_watch, dict) and medium_watch.get("label"):
        holding_parts.append(str(medium_watch["label"]))

    tactical_analysis = (tactical or {}).get("analysis") if isinstance((tactical or {}).get("analysis"), dict) else {}
    mt_nlg = tactical_analysis.get("mediumTerm") or (tactical or {}).get("mediumTerm")
    if mt_nlg:
        holding_parts.append(str(mt_nlg)[:160])

    short_triggers: List[str] = []
    if action == "buy":
        short_triggers.append("买入区企稳后可分批建仓")
    elif action == "watch":
        short_triggers.append("等待策略买点或形态确认后再介入")
        bz_watch = advice.get("buy_zone")
        watch_bases = (
            "structure_watch",
            "smc_ob_watch",
            "smc_fvg_watch",
            "gms_right_wait",
        )
        if (
            bz_watch
            and isinstance(bz_watch, dict)
            and bz_watch.get("basis") in watch_bases
        ):
            short_triggers.append("当前仅为结构/SMC观察区，非策略正式买点")
    bz = advice.get("buy_zone")
    if bz and bz.get("label"):
        short_triggers.append(str(bz["label"]))
    tp = advice.get("take_profit")
    if tp and isinstance(tp, dict) and tp.get("label"):
        short_triggers.append(f"止盈：{tp['label']}")
    for note in advice.get("smc_notes") or []:
        if note and note not in short_triggers:
            short_triggers.append(str(note))

    medium_summary = "；".join(holding_parts[:3]) if holding_parts else "暂无明确中长线计划，以周线趋势与结构位为主"
    primary_name = primary_summary.get("name") if primary != "none" else "无命中"
    decision_lines = _decision_lines(
        summaries=summaries,
        primary=primary,
        primary_name=str(primary_name or "无命中"),
        action=action,
        advice=advice,
        conflicts=conflicts,
    )

    odds_in = ctx.get("odds_profile") if isinstance(ctx.get("odds_profile"), dict) else None
    odds_profile = odds_in or {
        "available": False,
        "source": "pending_backtest",
        "strategy": primary,
        "win_rate": None,
        "avg_rr": plan_rr,
        "expected_return": None,
        "sample_size": None,
        "note": "待接入同类策略信号历史回测胜率/期望收益统计",
    }

    return {
        "stance_short": action,
        "stance_short_label": _ACTION_LABELS.get(action, action),
        "stance_medium": stance_medium,
        "stance_medium_label": bias_label or "中性观察",
        "confidence": confidence,
        "primary_strategy": primary,
        "primary_strategy_name": primary_name,
        "resonance": resonance,
        "decision_lines": decision_lines,
        "short_term": {
            "action": action,
            "action_label": _ACTION_LABELS.get(action, action),
            "entry_zone": advice.get("buy_zone"),
            "stop_zone": advice.get("stop_zone"),
            "take_profit": advice.get("take_profit"),
            "triggers": short_triggers,
            "summary": advice.get("summary") or "",
            "evidence": [e for e in evidence if "短线" in e or "策略" in e or "结构" in e or "SMC" in e or "RS" in e or "资金" in e or "竞价" in e][:10],
        },
        "medium_term": {
            "bias": stance_medium,
            "bias_label": bias_label,
            "watch_zone": medium_watch,
            "ma20": ma20,
            "ma60": ma60,
            "ma120": ma120,
            "ma200": ma200,
            "ma_basis": "cn_60_120_200",
            "monthly_trend": ms_info.get("monthly_trend"),
            "monthly_trend_label": ms_info.get("monthly_trend_label"),
            "sepa_trend": sepa_info,
            "gann_note": gann_lab or None,
            "gann_time_windows": gann_tw_notes,
            "holding_plan": "；".join(holding_parts),
            "exit_triggers": exit_triggers[:6],
            "summary": medium_summary,
            "evidence": [
                e for e in evidence
                if "周线" in e or "月线" in e or "SEPA" in e or "日线" in e or "江恩" in e
            ][:8],
        },
        "key_levels": advice.get("key_levels") or {
            "support": advice.get("kde_support"),
            "resistance": advice.get("kde_resistance"),
            "close": _resolve_close_from_levels(levels_data),
        },
        "structure_rr": advice.get("structure_rr"),
        "plan_rr": plan_rr,
        "plan_rr_threshold": min_plan_rr,
        "plan_rr_threshold_source": rr_threshold_source,
        "signal_checks": signal_checks,
        "market_context": market_context_summary,
        "fundamental_flags": fundamental_summary,
        "trash_filter": ctx.get("trash_filter") if isinstance(ctx.get("trash_filter"), dict) else None,
        "odds_profile": odds_profile,
        "conflicts": conflicts,
        "evidence": evidence,
        "smc_notes": list(advice.get("smc_notes") or []),
        "disclaimer": (
            "以上为规则模板合成的短线/中长线参考：四策略定交易资格，"
            "RS/资金流/大盘板块/基本面排雷做置信与风险闸门，"
            "中长线由周线+月线+SEPA趋势模板判定（江恩仅作几何旁证），不构成投资建议。"
        ),
    }
