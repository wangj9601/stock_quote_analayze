# -*- coding: utf-8 -*-
"""SMC 独立策略买点检测与 0~100 分多维度评分引擎。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from .config import (
    DEFAULT_SMC_CONFIG,
    SIGNAL_TYPE_LABELS_ZH,
    SMC_BOS_PULLBACK,
    SMC_IDM_REVERSAL,
    SMC_RETEST_CONFIRM,
    SMC_SETUP,
    deep_merge_config,
)


def _f(v: Any) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def _is_shrink_volume(bars: Sequence[Dict[str, Any]]) -> bool:
    if len(bars) < 6:
        return False
    v_now = _f(bars[-1].get("volume"))
    if v_now is None or v_now <= 0:
        return False
    prev_vols = [_f(b.get("volume")) for b in bars[-6:-1]]
    valid = [v for v in prev_vols if v is not None and v > 0]
    if len(valid) < 3:
        return False
    return v_now <= 0.85 * (sum(valid) / len(valid))


def score_smc_setup(
    setup: Dict[str, Any],
    bars: Sequence[Dict[str, Any]],
    cfg: Dict[str, Any],
) -> Tuple[float, Dict[str, Any]]:
    """0~100 分四维度评分模型，返回 (总分, 得分明细)。"""
    sweep_res = bool(setup.get("sweep_resonance"))
    idm = setup.get("idm_hint") if isinstance(setup.get("idm_hint"), dict) else {}
    idm_ok = bool(idm.get("detected") and idm.get("mode") == "post_sweep_idm")
    weekly_bear = bool(setup.get("weekly_bear"))
    weekly_penalty = float(cfg.get("weekly_bear_penalty") or 8.0)

    # 1. 结构与流动性共振（0~32，post_sweep_idm 3年实证 PF=1.40 提权）
    s_struct = 0.0
    if sweep_res:
        s_struct += 12.0
    if idm_ok:
        s_struct += 12.0
    if not weekly_bear:
        s_struct += 8.0
    else:
        s_struct = max(0.0, s_struct - weekly_penalty)

    # 2. 位移与价区质量（0~27，strong_impulse 3年实证 PF=1.37~1.59 提权）
    zone = setup.get("zone") if isinstance(setup.get("zone"), dict) else {}
    z_kind = str(zone.get("kind") or "").lower()
    if z_kind == "ob_fvg_overlap":
        z_pts = 15.0
    elif z_kind == "ob":
        z_pts = 12.0
    elif z_kind == "fvg":
        z_pts = 8.0
    else:
        z_pts = 0.0
    disp = setup.get("displacement") if isinstance(setup.get("displacement"), dict) else None
    disp_kind = str(disp.get("kind") or "").lower() if disp is not None else ""
    if disp_kind == "strong_impulse":
        disp_pts = 12.0
    elif disp is not None:
        disp_pts = 10.0
    else:
        disp_pts = 0.0
    s_zone = z_pts + disp_pts

    # 3. 回踩与日线确认（0~25）
    retest_val = str(setup.get("retest_value") or "")
    retest = setup.get("retest") if isinstance(setup.get("retest"), dict) else {}
    conf = retest.get("confirmation") if isinstance(retest.get("confirmation"), dict) else {}
    conf_ok = bool(conf.get("confirmed"))
    shrink_vol = _is_shrink_volume(bars)
    s_retest = 0.0
    if retest_val == "held":
        s_retest += 10.0
    if conf_ok:
        s_retest += 10.0
    if shrink_vol:
        s_retest += 5.0

    # 4. 盈亏比与止损空间（0~20）
    plan = setup.get("trade_plan") if isinstance(setup.get("trade_plan"), dict) else {}
    s_rr = 0.0
    rr_tp2 = _f(plan.get("rr_tp2")) if plan.get("valid") else None
    risk_pct = _f(plan.get("risk_pct")) if plan.get("valid") else None
    if rr_tp2 is not None:
        if rr_tp2 >= 2.5:
            s_rr += 12.0
        elif rr_tp2 >= 1.5:
            s_rr += 8.0
    if risk_pct is not None:
        if risk_pct <= 6.0:
            s_rr += 8.0
        elif risk_pct <= 10.0:
            s_rr += 5.0

    total = round(min(100.0, max(0.0, s_struct + s_zone + s_retest + s_rr)), 2)
    breakdown = {
        "structure_liquidity": round(s_struct, 2),
        "displacement_zone": round(s_zone, 2),
        "retest_confirmation": round(s_retest, 2),
        "rr_risk": round(s_rr, 2),
        "total": total,
        "factors": {
            "sweep_resonance": sweep_res,
            "post_sweep_idm": idm_ok,
            "weekly_bear": weekly_bear,
            "zone_kind": z_kind or None,
            "has_displacement": disp is not None,
            "displacement_kind": disp.get("kind") if isinstance(disp, dict) else None,
            "retest_held": retest_val == "held",
            "retest_confirmed": conf_ok,
            "retest_pattern": conf.get("pattern"),
            "shrink_volume": shrink_vol,
            "pd_zone": setup.get("pd_zone"),
            "pd_position_pct": setup.get("pd_position_pct"),
            "ob_volume_confirmed": bool(setup.get("ob_volume_confirmed")),
            "ob_wide_zone": bool(setup.get("ob_wide_zone")),
            "zone_limit_locked": bool(setup.get("zone_limit_locked")),
            "rr_tp2": rr_tp2,
            "risk_pct": risk_pct,
        },
    }
    return total, breakdown


def detect_entry(
    setup: Dict[str, Any],
    bars: Sequence[Dict[str, Any]],
    *,
    config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """在 Setup 基础上判定是否触发正式买点（3 类买点优先级：RETEST_CONFIRM > IDM_REVERSAL > BOS_PULLBACK）。"""
    cfg = deep_merge_config(DEFAULT_SMC_CONFIG, config)
    if not setup.get("ok") or not setup.get("setup_ok"):
        return {
            "setup_ok": False,
            "entry_signal": False,
            "signal_type": None,
            "signal_type_label": None,
            "score": 0.0,
            "score_breakdown": {},
        }

    score, breakdown = score_smc_setup(setup, bars, cfg)
    event = setup.get("event") if isinstance(setup.get("event"), dict) else {}
    ev_key = str(event.get("event_key") or "").lower()
    retest_val = str(setup.get("retest_value") or "")
    retest = setup.get("retest") if isinstance(setup.get("retest"), dict) else {}
    conf = retest.get("confirmation") if isinstance(retest.get("confirmation"), dict) else {}
    conf_ok = bool(conf.get("confirmed"))
    idm = setup.get("idm_hint") if isinstance(setup.get("idm_hint"), dict) else {}
    idm_ok = bool(idm.get("detected") and idm.get("mode") == "post_sweep_idm")
    plan = setup.get("trade_plan") if isinstance(setup.get("trade_plan"), dict) else {}
    zone = setup.get("zone") if isinstance(setup.get("zone"), dict) else {}
    z_kind = str(zone.get("kind") or "").lower()
    z_dist = _f(setup.get("zone_distance_pct"))

    min_rr = float(cfg.get("min_rr_tp2") or 1.5)
    max_rr_raw = cfg.get("max_rr_tp2")
    max_rr = float(max_rr_raw) if (max_rr_raw is not None and float(max_rr_raw) > 0) else None
    min_risk = float(cfg.get("min_risk_pct") or 0.0)
    max_risk = float(cfg.get("max_risk_pct") or 12.0)
    max_chase = float(cfg.get("idm_max_chase_pct") or 8.0)
    req_conf = bool(cfg.get("require_retest_confirmation", True))
    enable_idm = bool(cfg.get("enable_idm_reversal", True))
    enable_bos = bool(cfg.get("enable_bos_pullback", False))
    allowed_patterns_raw = cfg.get("allowed_retest_patterns")
    allowed_patterns = (
        {str(x) for x in allowed_patterns_raw if x}
        if isinstance(allowed_patterns_raw, (list, tuple, set)) and len(allowed_patterns_raw) > 0
        else None
    )
    allowed_zones_raw = cfg.get("allowed_zone_kinds")
    allowed_zones = (
        {str(x).lower() for x in allowed_zones_raw if x}
        if isinstance(allowed_zones_raw, (list, tuple, set)) and len(allowed_zones_raw) > 0
        else None
    )
    req_discount = bool(cfg.get("require_discount_on_entry", True))
    max_pd_pct = float(cfg.get("max_entry_pd_pct") or 55.0)
    pd_pos = _f(setup.get("pd_position_pct"))
    pd_ok = (not req_discount) or (pd_pos is None) or (pd_pos <= max_pd_pct)

    req_grade = bool(cfg.get("require_trade_grade", True))
    grade_ok = (not req_grade) or ("trade_grade" not in setup) or bool(str(setup.get("trade_grade") or "").strip())
    req_idm = bool(cfg.get("require_post_sweep_idm", False))
    idm_gate_ok = (not req_idm) or idm_ok

    rr_val = _f(plan.get("rr_tp2"))
    risk_val = _f(plan.get("risk_pct"))
    plan_ok = bool(
        plan.get("valid")
        and rr_val is not None
        and rr_val >= min_rr
        and (max_rr is None or rr_val <= max_rr)
        and risk_val is not None
        and risk_val >= min_risk
        and risk_val <= max_risk
        and (allowed_zones is None or not z_kind or z_kind in allowed_zones)
        and pd_ok
        and grade_ok
        and idm_gate_ok
    )
    conf_pattern = str(conf.get("pattern") or "").strip()
    pattern_ok = allowed_patterns is None or (not conf_pattern) or (conf_pattern in allowed_patterns)

    signal_type: Optional[str] = None
    entry_signal = False

    # 买点 1：SMC_RETEST_CONFIRM（主买点：看涨 CHOCH + 回踩守住 + 日线确认形态 + 盈亏比达标）
    if (
        ev_key == "choch_bullish"
        and retest_val == "held"
        and ((conf_ok and pattern_ok) or not req_conf)
        and plan_ok
    ):
        signal_type = SMC_RETEST_CONFIRM
        entry_signal = True
    # 买点 2：SMC_IDM_REVERSAL（二次诱盘反转：Sweep + post_sweep_idm + 看涨 CHOCH + 距价区不远 + 盈亏比达标）
    elif (
        enable_idm
        and ev_key == "choch_bullish"
        and bool(setup.get("sweep_resonance"))
        and idm_ok
        and (z_dist is None or z_dist <= max_chase)
        and plan_ok
    ):
        signal_type = SMC_IDM_REVERSAL
        entry_signal = True
    # 买点 3：SMC_BOS_PULLBACK（趋势延续回踩买点：需开关打开 + BOS + 回踩 OB 守住 + 确认）
    elif (
        enable_bos
        and ev_key == "bos_bullish"
        and retest_val == "held"
        and z_kind in ("ob", "ob_fvg_overlap")
        and ((conf_ok and pattern_ok) or not req_conf)
        and plan_ok
    ):
        signal_type = SMC_BOS_PULLBACK
        entry_signal = True
    else:
        # 尚未触发精准买点，落入观察层 SMC_SETUP（杜绝 CHOCH 当日追高）
        signal_type = SMC_SETUP
        entry_signal = False

    return {
        "setup_ok": True,
        "entry_signal": entry_signal,
        "signal_type": signal_type,
        "signal_type_label": SIGNAL_TYPE_LABELS_ZH.get(signal_type or "", signal_type),
        "score": score,
        "score_breakdown": breakdown,
    }
