# -*- coding: utf-8 -*-
"""SMC 独立策略 Setup 检测层：复用 smc_engine + smc_price_action 提取结构上下文与观察资格。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from backend_core.analysis.market_structure import analyze_market_structure
from backend_core.analysis.smc_events.trade_grade import (
    classify_trade_grade,
    zone_distance_pct,
)
from backend_core.analysis.swing_zigzag import DEFAULT_FRACTAL, DEFAULT_MIN_SWING_BARS

from .config import DEFAULT_SMC_CONFIG, deep_merge_config


def _f(v: Any) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def _pick_bullish_chain(price_action: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """优先取当前活跃看涨扫单链；若最新链为看跌但近端链中有未失效看涨链，也可辅助参考。"""
    active = price_action.get("active")
    if isinstance(active, dict) and active.get("direction") == "bullish":
        return active
    return None


def _build_grade_row(
    *,
    code: str,
    trade_date: str,
    close: float,
    smc: Dict[str, Any],
    chain: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """构造用于 classify_trade_grade 的标准行，复用 Phase 1 的 S/A/B/C 评级逻辑。"""
    ev = None
    if isinstance(chain, dict) and isinstance(chain.get("structure"), dict):
        ev = chain["structure"]
    elif isinstance(smc.get("last_event"), dict):
        ev = smc["last_event"]
    if not isinstance(ev, dict):
        return None

    obs = [b for b in (smc.get("order_blocks") or []) if b.get("status") == "active"]
    fvgs = [f for f in (smc.get("fvgs") or []) if f.get("status") in ("open", "partial")]
    direction = str(ev.get("direction") or "").lower()
    bull_obs = [b for b in obs if b.get("direction") == direction]
    bull_fvgs = [f for f in fvgs if f.get("direction") == direction]

    nearest_ob = bull_obs[0] if bull_obs else (obs[0] if obs else None)
    nearest_fvg = bull_fvgs[0] if bull_fvgs else (fvgs[0] if fvgs else None)

    lvl = _f(ev.get("level"))
    ev_close = _f(ev.get("close")) or close
    excess = _f(ev.get("excess_pct"))
    if excess is None and lvl and lvl > 0 and ev_close:
        excess = round((ev_close / lvl - 1.0) * 100.0, 3)

    recent_sweep = None
    if isinstance(chain, dict) and isinstance(chain.get("sweep"), dict):
        sw = chain["sweep"]
        recent_sweep = {
            "trade_date": sw.get("bar_date"),
            "direction": chain.get("direction"),
            "pool_side": sw.get("pool_side"),
            "pool_kind": sw.get("pool_kind"),
            "pool_price": sw.get("pool_price"),
            "pool_date": sw.get("pool_date"),
        }

    return {
        "code": code,
        "trade_date": ev.get("bar_date") or trade_date,
        "event_key": ev.get("event_key"),
        "event_type": ev.get("type"),
        "direction": direction,
        "close": close,
        "excess_pct": excess if excess is not None else 1.0,
        "active_ob_count": len(obs),
        "nearest_ob_direction": nearest_ob.get("direction") if nearest_ob else None,
        "nearest_ob_low": nearest_ob.get("low") if nearest_ob else None,
        "nearest_ob_high": nearest_ob.get("high") if nearest_ob else None,
        "open_fvg_count": len(fvgs),
        "nearest_fvg_direction": nearest_fvg.get("direction") if nearest_fvg else None,
        "nearest_fvg_low": nearest_fvg.get("low") if nearest_fvg else None,
        "nearest_fvg_high": nearest_fvg.get("high") if nearest_fvg else None,
        "recent_sweep": recent_sweep,
    }


def detect_setup(
    bars: Sequence[Dict[str, Any]],
    *,
    code: str = "",
    trade_date: Optional[str] = None,
    config: Optional[Dict[str, Any]] = None,
    weekly_bear: bool = False,
) -> Dict[str, Any]:
    """检测 SMC 观察上下文（Setup）并返回供 entry_detector 使用的结构化特征包。"""
    cfg = deep_merge_config(DEFAULT_SMC_CONFIG, config)
    lookback = int(cfg.get("lookback_bars") or 180)
    fractal = int(cfg.get("fractal") or DEFAULT_FRACTAL)

    ms = analyze_market_structure(
        list(bars or []),
        max_bars=lookback,
        fractal_left=fractal,
        fractal_right=fractal,
        min_swing_bars=DEFAULT_MIN_SWING_BARS,
        max_points=12,
        period="daily",
    )
    smc = ms.get("smc") if isinstance(ms.get("smc"), dict) else {}
    if not ms.get("ok") or not smc.get("ok"):
        return {
            "ok": False,
            "setup_ok": False,
            "reason": "insufficient_bars",
            "ms": ms,
            "smc": smc,
        }

    asof = str(trade_date or ms.get("asof") or "")[:10]
    last_close = _f(ms.get("last_close")) or (_f(bars[-1].get("close")) if bars else None) or 0.0
    pa = smc.get("price_action") if isinstance(smc.get("price_action"), dict) else {}
    chain = _pick_bullish_chain(pa)

    # 判定结构事件与方向
    chain_struct = chain.get("structure") if isinstance(chain, dict) else None
    last_ev = smc.get("last_event") if isinstance(smc.get("last_event"), dict) else None
    enable_bos = bool(cfg.get("enable_bos_pullback", False))
    allowed_keys = {"choch_bullish", "bos_bullish"} if enable_bos else {"choch_bullish"}

    event = None
    if isinstance(chain_struct, dict) and str(chain_struct.get("event_key") or "") in allowed_keys:
        event = chain_struct
    elif isinstance(last_ev, dict) and str(last_ev.get("event_key") or "") in allowed_keys:
        event = last_ev

    # 评级（S/A/B/C）
    grade_row = _build_grade_row(
        code=code,
        trade_date=asof,
        close=last_close,
        smc=smc,
        chain=chain,
    )
    grade_payload = None
    if grade_row is not None:
        grade_payload, _ = classify_trade_grade(
            grade_row,
            min_abs_excess_pct=float(cfg.get("min_abs_excess_pct") or 0.8),
            include_bos_continuation=enable_bos,
            max_zone_distance_pct=float(cfg.get("max_zone_distance_pct") or 10.0),
            sweep_lookback_days=int(cfg.get("sweep_lookback_days") or 14),
        )

    retest = chain.get("retest") if isinstance(chain, dict) and isinstance(chain.get("retest"), dict) else {}
    retest_zone = retest.get("zone") if isinstance(retest.get("zone"), dict) else None
    retest_val = str(retest.get("value") or "not_ready")
    trade_plan = chain.get("trade_plan") if isinstance(chain, dict) and isinstance(chain.get("trade_plan"), dict) else None
    idm_hint = chain.get("idm_hint") if isinstance(chain, dict) and isinstance(chain.get("idm_hint"), dict) else {
        "detected": False,
        "mode": None,
        "mode_label": None,
    }
    displacement = chain.get("displacement") if isinstance(chain, dict) and isinstance(chain.get("displacement"), dict) else None

    # 若没有扫单链回踩区，尝试回退到交易级价区
    zone = dict(retest_zone) if isinstance(retest_zone, dict) else None
    if zone is None and isinstance(grade_payload, dict) and grade_payload.get("trade_zone_low") is not None:
        zone = {
            "kind": grade_payload.get("trade_zone_kind") or "ob",
            "direction": "bullish",
            "low": grade_payload.get("trade_zone_low"),
            "high": grade_payload.get("trade_zone_high"),
        }

    # 匹配关联 OB/FVG 的附加质量元数据（量比、实体区、超宽、一字板）
    obs_all = [b for b in (smc.get("order_blocks") or []) if isinstance(b, dict)]
    fvgs_all = [f for f in (smc.get("fvgs") or []) if isinstance(f, dict)]
    chain_ob = chain.get("ob") if isinstance(chain, dict) and isinstance(chain.get("ob"), dict) else None
    ref_ob = None
    if isinstance(chain_ob, dict) and chain_ob.get("bar_date"):
        ref_ob = next(
            (b for b in obs_all if b.get("bar_date") == chain_ob.get("bar_date") and b.get("direction") == "bullish"),
            None,
        )
    if ref_ob is None:
        ref_ob = next(
            (b for b in obs_all if b.get("status") == "active" and b.get("direction") == "bullish"),
            chain_ob,
        )
    ref_fvg = (chain.get("fvg") if isinstance(chain, dict) and isinstance(chain.get("fvg"), dict) else None) or next(
        (f for f in fvgs_all if f.get("status") in ("open", "partial") and f.get("direction") == "bullish"),
        None,
    )

    ob_zone_mode = str(cfg.get("ob_zone_mode") or "full").strip().lower()
    zone_adjusted = False
    if isinstance(zone, dict) and isinstance(ref_ob, dict) and str(zone.get("kind") or "") in ("ob", "ob_fvg_overlap"):
        b_lo = _f(ref_ob.get("body_low"))
        b_hi = _f(ref_ob.get("body_high"))
        mid_px = _f(ref_ob.get("mid"))
        hi_px = _f(ref_ob.get("high"))
        old_lo, old_hi = _f(zone.get("low")), _f(zone.get("high"))
        if ob_zone_mode == "body" and b_lo is not None and b_hi is not None and b_hi >= b_lo:
            zone["low"] = b_lo
            zone["high"] = b_hi
            zone["zone_mode"] = "body"
            zone_adjusted = (b_lo != old_lo) or (b_hi != old_hi)
        elif ob_zone_mode == "mid_upper" and mid_px is not None and hi_px is not None and hi_px >= mid_px:
            zone["low"] = mid_px
            zone["high"] = hi_px
            zone["zone_mode"] = "mid_upper"
            zone_adjusted = (mid_px != old_lo) or (hi_px != old_hi)
        else:
            zone["zone_mode"] = "full"

    # 若 ob_zone_mode 改写了买区，同步重算回踩状态、日线确认形态与交易计划（SL / TP / R:R）
    if zone_adjusted and isinstance(zone, dict) and isinstance(event, dict) and isinstance(chain, dict):
        from backend_core.analysis.smc_engine import parse_ohlc_bars
        from backend_core.analysis.smc_price_action import (
            _build_trade_plan,
            _detect_retest_confirmation,
            _judge_retest,
        )

        ohlc_sub = parse_ohlc_bars(bars)
        if len(ohlc_sub) > lookback:
            ohlc_sub = ohlc_sub[-lookback:]
            for idx_k, row_k in enumerate(ohlc_sub):
                row_k["index"] = idx_k
        ev_idx = event.get("bar_index")
        if ev_idx is None and event.get("bar_date"):
            ev_d = str(event.get("bar_date"))[:10]
            ev_idx = next((int(b["index"]) for b in ohlc_sub if str(b.get("date"))[:10] == ev_d), None)
        if ev_idx is not None:
            new_ret_detail = _judge_retest("bullish", zone, ohlc_sub, int(ev_idx))
            new_ret_val = "waiting" if new_ret_detail == "waiting_left" else new_ret_detail
            new_conf = (
                _detect_retest_confirmation("bullish", zone, ohlc_sub, int(ev_idx))
                if new_ret_detail == "held"
                else {
                    "confirmed": False,
                    "pattern": None,
                    "pattern_label": None,
                    "bar_date": None,
                    "close": None,
                }
            )
            retest_val = new_ret_val
            retest = {
                "value": new_ret_val,
                "detail": new_ret_detail,
                "zone": zone,
                "confirmation": new_conf,
            }
            sweep_dict = chain.get("sweep") if isinstance(chain.get("sweep"), dict) else {}
            target_dict = chain.get("target") if isinstance(chain.get("target"), dict) else None
            trade_plan = _build_trade_plan(
                direction="bullish",
                sweep=sweep_dict,
                event={**event, "bar_index": int(ev_idx)},
                retest_zone=zone,
                retest_value=new_ret_detail,
                target=target_dict,
                ohlc=ohlc_sub,
                close=last_close,
                atr=_f(ms.get("atr")),
            )

    zone_limit_locked = False
    if isinstance(zone, dict):
        zk = str(zone.get("kind") or "")
        if zk == "ob" and isinstance(ref_ob, dict):
            zone_limit_locked = bool(ref_ob.get("limit_locked"))
        elif zk == "fvg" and isinstance(ref_fvg, dict):
            zone_limit_locked = bool(ref_fvg.get("limit_locked"))
        elif zk == "ob_fvg_overlap":
            zone_limit_locked = bool(
                (isinstance(ref_ob, dict) and ref_ob.get("limit_locked"))
                or (isinstance(ref_fvg, dict) and ref_fvg.get("limit_locked"))
            )

    pd_meta = smc.get("premium_discount") if isinstance(smc.get("premium_discount"), dict) else {}

    zone_dist = (
        zone_distance_pct(last_close, zone.get("low"), zone.get("high"))
        if isinstance(zone, dict)
        else None
    )

    # Setup 资格：看涨结构事件 + 有效价区 + 距离可控 + 未回踩失败
    max_dist = float(cfg.get("max_zone_distance_pct") or 10.0)
    skip_locked = bool(cfg.get("skip_limit_locked_zone", False))
    setup_ok = bool(
        event is not None
        and zone is not None
        and retest_val != "failed"
        and (zone_dist is None or zone_dist <= max_dist)
        and (not skip_locked or not zone_limit_locked)
    )

    return {
        "ok": True,
        "setup_ok": setup_ok,
        "asof": asof,
        "close": last_close,
        "weekly_bear": bool(weekly_bear),
        "event": event,
        "chain": chain,
        "displacement": displacement,
        "zone": zone,
        "zone_distance_pct": zone_dist,
        "retest": retest,
        "retest_value": retest_val,
        "trade_plan": trade_plan,
        "idm_hint": idm_hint,
        "premium_discount": pd_meta,
        "pd_zone": pd_meta.get("zone"),
        "pd_position_pct": pd_meta.get("position_pct"),
        "ob_volume_ratio": ref_ob.get("volume_ratio") if isinstance(ref_ob, dict) else None,
        "ob_volume_confirmed": bool(ref_ob.get("volume_confirmed")) if isinstance(ref_ob, dict) else False,
        "ob_wide_zone": bool(ref_ob.get("wide_zone")) if isinstance(ref_ob, dict) else False,
        "zone_limit_locked": zone_limit_locked,
        "grade_payload": grade_payload,
        "trade_grade": grade_payload.get("trade_grade") if isinstance(grade_payload, dict) else None,
        "sweep_resonance": bool(
            (isinstance(grade_payload, dict) and grade_payload.get("sweep_resonance"))
            or (isinstance(chain, dict) and chain.get("direction") == "bullish" and chain.get("sweep"))
        ),
        "ms": ms,
        "smc": smc,
    }
