"""共振弱转强入场检测。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def _f(v) -> Optional[float]:
    try:
        if v is None:
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _sma(values: List[float], period: int) -> Optional[float]:
    if len(values) < period:
        return None
    chunk = values[-period:]
    if any(x <= 0 for x in chunk):
        return None
    return sum(chunk) / period


def detect_entry(
    bars: List[Dict[str, Any]],
    market_returns: Any,
    *,
    bottom_matched: bool,
    config: Dict[str, Any],
    bottom_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """
    入场：筑底成立 + 大盘近期调整 + 底部缩量后收盘上穿 MA20 且微放量。
    bars 时间正序。
    """
    ecfg = (config or {}).get("entry") or {}
    if not bottom_matched:
        return {"entry_signal": False, "reason": "no_bottom"}

    if len(bars) < 25:
        return {"entry_signal": False, "reason": "insufficient_bars"}

    closes = [_f(b.get("close")) or 0.0 for b in bars]
    opens = [_f(b.get("open")) or 0.0 for b in bars]
    highs = [_f(b.get("high")) or 0.0 for b in bars]
    volumes = [_f(b.get("volume")) or 0.0 for b in bars]
    lows = [_f(b.get("low")) or 0.0 for b in bars]

    ma_period = int(ecfg.get("ma_period", 20))
    ma_today = _sma(closes, ma_period)
    ma_yest = _sma(closes[:-1], ma_period)
    if ma_today is None or ma_yest is None:
        return {"entry_signal": False, "reason": "no_ma"}

    last_c = closes[-1]
    prev_c = closes[-2]
    last_o = opens[-1] if opens[-1] > 0 else last_c
    last_h = highs[-1] if highs[-1] > 0 else max(last_o, last_c)
    last_l = lows[-1] if lows[-1] > 0 else min(last_o, last_c)
    cross_up = prev_c <= ma_yest and last_c > ma_today

    # 缩量：支持长周期均量对比（默认前 5 日 vs 更早 20 日）或处于近 60 日低分位地量
    vol5 = volumes[-6:-1]
    base_days = max(5, int(ecfg.get("shrink_base_days", 20)))
    vol_base = volumes[-(6 + base_days) : -6] if len(volumes) >= 7 else []
    if not vol_base:
        vol_base = volumes[:-6]
    avg_recent = sum(vol5) / len(vol5) if vol5 else 0.0
    avg_base = sum(vol_base) / len(vol_base) if vol_base else avg_recent
    shrink_max = float(ecfg.get("shrink_volume_ratio_max", 0.75))
    shrink_ratio = (avg_recent / avg_base) if avg_base > 0 else None
    ratio_shrink_ok = shrink_ratio is not None and shrink_ratio <= shrink_max

    # 长期持续地量兜底：近 5 日均量不超过近 60 日成交量分位阈值
    vol_hist = [v for v in volumes[-61:-1] if v > 0]
    q_max = float(ecfg.get("shrink_vol_quantile_max", 0.35))
    vol_quantile: Optional[float] = None
    quantile_shrink_ok = False
    if vol_hist and avg_recent > 0 and q_max > 0:
        sorted_vh = sorted(vol_hist)
        # 计算 avg_recent 在历史成交量中的中点秩分位，避免并列极低地量把自身分位推高
        lt_cnt = sum(1 for v in sorted_vh if v < avg_recent)
        eq_cnt = sum(1 for v in sorted_vh if v == avg_recent)
        vol_quantile = (lt_cnt + 0.5 * eq_cnt) / float(len(sorted_vh))
        # 需历史成交量存在一定波动，避免常数序列恒定触发
        if sorted_vh[-1] > sorted_vh[0] * 1.05:
            quantile_shrink_ok = vol_quantile <= q_max

    shrink_ok = bool(ratio_shrink_ok or quantile_shrink_ok)

    # 今日放量倍数
    exp_min = float(ecfg.get("expand_volume_ratio_min", 1.05))
    exp_max = float(ecfg.get("expand_volume_ratio_max", 2.5))
    vol_ratio = (volumes[-1] / avg_recent) if avg_recent > 0 else 0.0
    expand_ok = exp_min <= vol_ratio <= exp_max

    # K 线质量约束：收阳/非大阴线、避免长上影诱多、过滤一字/涨停买不进
    require_bull = bool(ecfg.get("require_bullish_candle", True))
    max_shadow = float(ecfg.get("max_upper_shadow_ratio", 0.50))
    max_gain = float(ecfg.get("max_entry_day_gain_pct", 0.095))
    day_gain = ((last_c - prev_c) / prev_c) if prev_c > 0 else 0.0
    bull_ok = (not require_bull) or (last_c >= last_o)
    bar_span = last_h - last_l
    upper_shadow_ratio = ((last_h - max(last_o, last_c)) / bar_span) if bar_span > 1e-9 else 0.0
    shadow_ok = (max_shadow <= 0) or (upper_shadow_ratio <= max_shadow)
    gain_ok = (max_gain <= 0) or (day_gain <= max_gain)
    candle_ok = bool(bull_ok and shadow_ok and gain_ok)

    # 大盘共振：始终计算供明细展示；默认不作为入场硬筛（require_market_sync_down=false）
    lookback = int(ecfg.get("market_lookback_days", 5))
    drop = float(ecfg.get("market_drop_pct", -0.01))
    if isinstance(market_returns, dict):
        asof_d = str(bars[-1].get("date") or "")[:10]
        sorted_items = sorted(
            (str(k)[:10], float(v))
            for k, v in market_returns.items()
            if v is not None and (not asof_d or str(k)[:10] <= asof_d)
        )
        recent_m = [v for _, v in sorted_items[-lookback:]]
    else:
        recent_m = list(market_returns[-lookback:]) if market_returns else []
    if not recent_m:
        market_ok = True  # 无大盘数据时视为放行（展示用）
        market_cum_ret = None
    else:
        cum = 1.0
        for r in recent_m:
            cum *= 1.0 + float(r)
        market_cum_ret = cum - 1.0
        market_ok = market_cum_ret <= drop

    require_mkt = bool(ecfg.get("require_market_sync_down", False))
    panic = str(bottom_mode or "") == "panic_accumulation"
    panic_need_mkt = bool(ecfg.get("panic_require_market_sync_down", False))
    panic_relax_shrink = bool(ecfg.get("panic_relax_shrink", True))
    need_mkt = require_mkt or (panic and panic_need_mkt)
    if need_mkt and not recent_m:
        market_ok = False
    eff_shrink_ok = True if (panic and panic_relax_shrink) else shrink_ok

    # 黄金坑反包质量门槛：要求实体阳线力度 + 温和放量，过滤弱反弹
    panic_quality_ok = True
    body_gain = ((last_c - last_o) / last_o) if last_o > 0 else 0.0
    if panic:
        p_min_body = float(ecfg.get("panic_min_body_gain_pct", 0.015))
        p_min_exp = float(ecfg.get("panic_min_expand_ratio", 1.25))
        panic_quality_ok = (body_gain >= p_min_body) and (vol_ratio >= p_min_exp)

    entry = bool(
        cross_up
        and eff_shrink_ok
        and expand_ok
        and candle_ok
        and panic_quality_ok
        and (market_ok if need_mkt else True)
    )
    return {
        "entry_signal": entry,
        "reason": "ok" if entry else "rules_not_met",
        "ma20": ma_today,
        "close": last_c,
        "volume_ratio": vol_ratio,
        "shrink_ratio": shrink_ratio,
        "vol_quantile": vol_quantile,
        "day_gain_pct": day_gain,
        "body_gain_pct": body_gain,
        "upper_shadow_ratio": upper_shadow_ratio,
        "cross_up": cross_up,
        "shrink_ok": shrink_ok,
        "expand_ok": expand_ok,
        "candle_ok": candle_ok,
        "panic_quality_ok": panic_quality_ok,
        "market_ok": market_ok,
        "market_cum_ret": market_cum_ret,
        "market_required": need_mkt,
        "entry_low": lows[-1],
        "signal_date": str(bars[-1].get("date") or "")[:10],
    }
