# -*- coding: utf-8 -*-
"""困境反转独立策略：第三层威科夫 + SMC + 近似筹码分布日线检测（纯函数）。

输入格式：按日期升序排列的 K 线列表 `bars`，每条至少包含：
    date, open, high, low, close, volume
可选字段：amount

输出：
- 是否符合底部吸筹区间条件（passed）
- 信号阶段（TURNAROUND_WATCH / TURNAROUND_SPRING / TURNAROUND_CHOCH_CONFIRM / TURNAROUND_OB_RETEST）
- 盘面结构得分（0~65，分为吸筹与量价 0~35 + SMC右侧确认 0~30）
- 关键结构位与风控参考（箱体上下沿、Spring 低点、CHoCH 突破位、OB 区间、建议止损位、盈亏比）
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from .config import (
    SIGNAL_CHOCH_CONFIRM,
    SIGNAL_OB_RETEST,
    SIGNAL_SPRING,
    SIGNAL_WATCH,
    signal_stage_label_zh,
)


def _mean(vals: Sequence[float]) -> float:
    return sum(vals) / len(vals) if vals else 0.0


def _bar_close_pos(bar: Dict[str, Any]) -> float:
    hi = float(bar["high"])
    lo = float(bar["low"])
    cl = float(bar["close"])
    rng = hi - lo
    if rng <= 1e-12:
        return 0.5
    return max(0.0, min(1.0, (cl - lo) / rng))


def _bar_body_pct(bar: Dict[str, Any]) -> float:
    op = float(bar["open"])
    cl = float(bar["close"])
    if op <= 1e-12:
        return 0.0
    return (cl - op) / op * 100.0


def _bar_lower_shadow_ratio(bar: Dict[str, Any]) -> float:
    hi = float(bar["high"])
    lo = float(bar["low"])
    op = float(bar["open"])
    cl = float(bar["close"])
    rng = hi - lo
    if rng <= 1e-12:
        return 0.0
    lower = min(op, cl) - lo
    return max(0.0, min(1.0, lower / rng))


def _find_swings(bars: Sequence[Dict[str, Any]], w: int) -> Tuple[List[int], List[int]]:
    """识别分形波段高点（Swing High）与波段低点（Swing Low）索引。"""
    n = len(bars)
    sh: List[int] = []
    sl: List[int] = []
    if w < 1 or n < 2 * w + 1:
        return sh, sl
    for i in range(w, n - w):
        hi = float(bars[i]["high"])
        lo = float(bars[i]["low"])
        if all(hi >= float(bars[j]["high"]) for j in range(i - w, i + w + 1) if j != i) and (
            any(hi > float(bars[j]["high"]) for j in range(i - w, i + w + 1) if j != i)
        ):
            sh.append(i)
        if all(lo <= float(bars[j]["low"]) for j in range(i - w, i + w + 1) if j != i) and (
            any(lo < float(bars[j]["low"]) for j in range(i - w, i + w + 1) if j != i)
        ):
            sl.append(i)
    return sh, sl


def _is_bullish_retest_candle(prev_bar: Dict[str, Any], cur_bar: Dict[str, Any]) -> Optional[str]:
    """检测回踩支撑区的看涨确认K线形态。"""
    cur_close_pos = _bar_close_pos(cur_bar)
    cur_lshadow = _bar_lower_shadow_ratio(cur_bar)
    cur_op = float(cur_bar["open"])
    cur_cl = float(cur_bar["close"])
    prev_op = float(prev_bar["open"])
    prev_cl = float(prev_bar["close"])

    # 看涨长下影 Pin Bar
    if cur_lshadow >= 0.50 and cur_close_pos >= 0.55 and cur_cl >= cur_op * 0.995:
        return "pin_bar_bull"
    # 看涨吞没
    if (
        prev_cl < prev_op
        and cur_cl > cur_op
        and cur_op <= prev_cl * 1.005
        and cur_cl >= prev_op * 0.998
    ):
        return "engulfing_bull"
    return None


def _detect_pump_dump(
    bars: Sequence[Dict[str, Any]],
    *,
    lookback: int,
    vol_mult: float,
    body_pct: float,
) -> Optional[Dict[str, Any]]:
    """识别垃圾股典型的脉冲式放量诱多出货：单日巨量长阳后迅速跌回起点。"""
    n = len(bars)
    if n < 25:
        return None
    start = max(20, n - lookback)
    for i in range(start, n - 1):
        avg_v20 = _mean([float(b["volume"]) for b in bars[i - 20 : i]])
        if avg_v20 <= 1e-12:
            continue
        cur_v = float(bars[i]["volume"])
        bp = _bar_body_pct(bars[i])
        if cur_v >= avg_v20 * vol_mult and bp >= body_pct:
            origin = float(bars[i]["open"])
            # 看后续最多 5 根 K 线是否迅速反包跌回起点
            end_j = min(n, i + 6)
            later_min = min(float(bars[j]["close"]) for j in range(i + 1, end_j))
            if later_min <= origin * 1.015:
                return {
                    "spike_date": str(bars[i].get("date") or ""),
                    "vol_ratio": round(cur_v / avg_v20, 2),
                    "body_pct": round(bp, 2),
                    "origin_price": round(origin, 2),
                }
    return None


def _compute_chip_profile(
    bars: Sequence[Dict[str, Any]],
    *,
    bins: int,
) -> Optional[Dict[str, Any]]:
    """基于成交量-价格分桶计算近似筹码分布特征（重心价、峰值价、70%筹码区间宽度）。"""
    if len(bars) < 10:
        return None
    lo = min(float(b["low"]) for b in bars)
    hi = max(float(b["high"]) for b in bars)
    if hi <= lo + 1e-12:
        return None
    step = (hi - lo) / bins
    hist = [0.0] * bins
    total_vol = 0.0
    for b in bars:
        tp = (float(b["high"]) + float(b["low"]) + float(b["close"])) / 3.0
        vol = max(0.0, float(b["volume"]))
        idx = int((tp - lo) / step)
        if idx >= bins:
            idx = bins - 1
        hist[idx] += vol
        total_vol += vol
    if total_vol <= 1e-12:
        return None

    centers = [lo + (i + 0.5) * step for i in range(bins)]
    mean_price = sum(c * v for c, v in zip(centers, hist)) / total_vol
    peak_idx = max(range(bins), key=lambda i: hist[i])
    peak_price = centers[peak_idx]

    # 计算 15% ~ 85%（70%）筹码集中区间
    cum = 0.0
    p15 = lo
    p85 = hi
    for c, v in zip(centers, hist):
        cum += v / total_vol
        if cum >= 0.15 and p15 == lo:
            p15 = c
        if cum >= 0.85:
            p85 = c
            break
    conc_70 = (p85 - p15) / mean_price * 100.0 if mean_price > 1e-12 else 999.0
    return {
        "mean_price": round(mean_price, 3),
        "peak_price": round(peak_price, 3),
        "conc_70_pct": round(conc_70, 2),
    }


def detect_wyckoff_smc_structure(
    bars: Sequence[Dict[str, Any]],
    cfg: Dict[str, Any],
) -> Dict[str, Any]:
    """检测威科夫 + SMC 底部吸筹与右侧反转结构。"""
    n = len(bars)
    min_bars = max(int(cfg.get("range_bars", 80)) + int(cfg.get("prior_decline_bars", 60)), 120)
    if n < min_bars:
        return {
            "passed": False,
            "stage": None,
            "stage_label": "K线不足",
            "score": 0.0,
            "reject_reason": f"K线数量不足（{n} < {min_bars}）",
        }

    latest = bars[-1]
    latest_close = float(latest["close"])
    latest_date = str(latest.get("date") or "")

    # 流动性过滤：近 20 日均成交额
    recent_20 = bars[-20:]
    avg_amt_20 = _mean([
        float(b.get("amount") or (float(b["close"]) * float(b["volume"]) * 100.0))
        for b in recent_20
    ])
    # 若 amount 字段本身为元（本地库通常为元），直接使用；若缺失才按估算
    has_real_amount = all(b.get("amount") is not None and float(b.get("amount") or 0) > 0 for b in recent_20)
    if has_real_amount:
        avg_amt_20 = _mean([float(b["amount"]) for b in recent_20])
        min_amt = float(cfg.get("min_avg_amount_20d", 3e7))
        if avg_amt_20 < min_amt:
            return {
                "passed": False,
                "stage": None,
                "stage_label": "流动性不足",
                "score": 0.0,
                "reject_reason": f"近20日均成交额过低（{avg_amt_20 / 1e4:.0f}万 < {min_amt / 1e4:.0f}万）",
            }

    # -------- 1. 位置与吸筹箱体 --------
    long_lb = min(n, int(cfg.get("long_lookback_bars", 250)))
    long_window = bars[-long_lb:]
    long_high = max(float(b["high"]) for b in long_window)
    drawdown_pct = (long_high - latest_close) / long_high * 100.0 if long_high > 1e-12 else 0.0
    min_dd = float(cfg.get("min_drawdown_pct", 35.0))
    if drawdown_pct < min_dd:
        return {
            "passed": False,
            "stage": None,
            "stage_label": "位置偏高",
            "score": 0.0,
            "reject_reason": f"距{long_lb}日高点回撤不足（{drawdown_pct:.1f}% < {min_dd:.0f}%）",
        }

    range_bars = int(cfg.get("range_bars", 80))
    prior_bars = int(cfg.get("prior_decline_bars", 60))
    # 箱体窗口：剔除最后 1~5 根可能的突破 K 线时，同时保留完整区间用于当前价位置判定
    box_window = bars[-range_bars:]
    box_high = max(float(b["high"]) for b in box_window)
    box_low = min(float(b["low"]) for b in box_window)
    box_amp_pct = (box_high - box_low) / box_low * 100.0 if box_low > 1e-12 else 999.0

    max_amp = float(cfg.get("max_range_amplitude_pct", 35.0))
    min_amp = float(cfg.get("min_range_amplitude_pct", 8.0))
    if box_amp_pct > max_amp:
        return {
            "passed": False,
            "stage": None,
            "stage_label": "波动未收敛",
            "score": 0.0,
            "reject_reason": f"近{range_bars}日振幅过大（{box_amp_pct:.1f}% > {max_amp:.0f}%）",
        }
    if box_amp_pct < min_amp:
        return {
            "passed": False,
            "stage": None,
            "stage_label": "死水横盘",
            "score": 0.0,
            "reject_reason": f"近{range_bars}日振幅过小（{box_amp_pct:.1f}% < {min_amp:.0f}%）",
        }

    max_below_pct = float(cfg.get("max_close_below_range_pct", 3.0))
    if latest_close < box_low * (1.0 - max_below_pct / 100.0):
        return {
            "passed": False,
            "stage": None,
            "stage_label": "破位下行",
            "score": 0.0,
            "reject_reason": f"当前收盘跌破吸筹箱体下沿（{latest_close:.2f} < {box_low:.2f}）",
        }

    # 量能对比：箱体均量 vs 前期下跌均量
    prior_slice = bars[-(range_bars + prior_bars) : -range_bars]
    box_avg_vol = _mean([float(b["volume"]) for b in box_window])
    prior_avg_vol = _mean([float(b["volume"]) for b in prior_slice])
    accum_vol_ratio = box_avg_vol / prior_avg_vol if prior_avg_vol > 1e-12 else 1.0

    # -------- 2. 威科夫：脉冲诱多排除 + 放量滞跌 --------
    pump_dump = _detect_pump_dump(
        bars,
        lookback=int(cfg.get("pump_dump_lookback_bars", 30)),
        vol_mult=float(cfg.get("climax_spike_vol_mult", 4.0)),
        body_pct=float(cfg.get("climax_spike_body_pct", 6.0)),
    )
    if pump_dump and cfg.get("reject_recent_pump_dump", True):
        return {
            "passed": False,
            "stage": None,
            "stage_label": "脉冲出货嫌疑",
            "score": 0.0,
            "reject_reason": f"近期出现脉冲放量诱多并跌回起点（{pump_dump['spike_date']}，量比{pump_dump['vol_ratio']}倍）",
        }

    stopping_vol_mult = float(cfg.get("stopping_vol_mult", 1.4))
    stopping_lshadow = float(cfg.get("stopping_lower_shadow_ratio", 0.45))
    stopping_events: List[str] = []
    scan_start = max(20, n - min(range_bars, 60))
    for i in range(scan_start, n):
        avg_v = _mean([float(b["volume"]) for b in bars[i - 20 : i]])
        if avg_v <= 1e-12:
            continue
        cur_v = float(bars[i]["volume"])
        lsh = _bar_lower_shadow_ratio(bars[i])
        cpos = _bar_close_pos(bars[i])
        if cur_v >= avg_v * stopping_vol_mult and lsh >= stopping_lshadow and cpos >= 0.48:
            stopping_events.append(str(bars[i].get("date") or ""))

    # -------- 3. SMC：分形 / Spring / 看涨 CHoCH / OB 回踩 --------
    w = int(cfg.get("fractal_window", 2))
    sh_idxs, sl_idxs = _find_swings(bars, w)

    # Spring / 流动性扫荡收回
    spring_info: Optional[Dict[str, Any]] = None
    spring_lb = int(cfg.get("spring_lookback_bars", 35))
    reclaim_max = int(cfg.get("spring_max_reclaim_bars", 3))
    min_pierce = float(cfg.get("spring_min_pierce_pct", 0.3))
    max_pierce = float(cfg.get("spring_max_pierce_pct", 12.0))
    reclaim_vol_mult = float(cfg.get("spring_reclaim_vol_mult", 1.1))

    spring_start = max(20, n - spring_lb)
    for sl_idx in reversed(sl_idxs):
        if sl_idx >= n - 2:
            continue
        if sl_idx < max(0, n - range_bars - 20):
            break
        ref_low = float(bars[sl_idx]["low"])
        for i in range(max(spring_start, sl_idx + 1), n):
            cur_low = float(bars[i]["low"])
            if cur_low < ref_low:
                pierce_pct = (ref_low - cur_low) / ref_low * 100.0 if ref_low > 1e-12 else 0.0
                if pierce_pct < min_pierce or pierce_pct > max_pierce:
                    continue
                # 检查 reclaim_max 日内是否放量收回 ref_low 上方
                end_r = min(n, i + reclaim_max + 1)
                for r in range(i, end_r):
                    if float(bars[r]["close"]) > ref_low:
                        avg_v = _mean([float(b["volume"]) for b in bars[max(0, r - 20) : r]])
                        v_ratio = float(bars[r]["volume"]) / avg_v if avg_v > 1e-12 else 1.0
                        if v_ratio >= reclaim_vol_mult:
                            spring_info = {
                                "sweep_date": str(bars[i].get("date") or ""),
                                "reclaim_date": str(bars[r].get("date") or ""),
                                "ref_swing_low": round(ref_low, 2),
                                "spring_low": round(cur_low, 2),
                                "pierce_pct": round(pierce_pct, 2),
                                "reclaim_vol_ratio": round(v_ratio, 2),
                            }
                            break
                if spring_info:
                    break
        if spring_info:
            break

    # 看涨 CHoCH + 位移（Displacement）
    choch_info: Optional[Dict[str, Any]] = None
    choch_lb = int(cfg.get("choch_lookback_bars", 30))
    disp_body_min = float(cfg.get("choch_displacement_body_pct", 2.5))
    close_pos_min = float(cfg.get("choch_close_pos_min", 0.6))
    choch_start = max(20, n - choch_lb)

    for sh_idx in reversed(sh_idxs):
        if sh_idx >= n - 1:
            continue
        if sh_idx < max(0, n - range_bars - 15):
            break
        ref_high = float(bars[sh_idx]["high"])
        for i in range(max(choch_start, sh_idx + 1), n):
            cur_close = float(bars[i]["close"])
            prev_close = float(bars[i - 1]["close"])
            if cur_close > ref_high and prev_close <= ref_high:
                bp = _bar_body_pct(bars[i])
                cpos = _bar_close_pos(bars[i])
                # 3 日累计位移作为辅助确认
                base_3 = float(bars[max(0, i - 2)]["open"])
                disp_3 = (cur_close - base_3) / base_3 * 100.0 if base_3 > 1e-12 else 0.0
                if (bp >= disp_body_min or disp_3 >= disp_body_min * 1.4) and cpos >= close_pos_min:
                    avg_v = _mean([float(b["volume"]) for b in bars[max(0, i - 20) : i]])
                    v_ratio = float(bars[i]["volume"]) / avg_v if avg_v > 1e-12 else 1.0
                    # 寻找突破前最后一个阴线作为看涨订单块（Bullish OB）
                    ob_idx = None
                    for k in range(i - 1, max(0, i - 10), -1):
                        if float(bars[k]["close"]) < float(bars[k]["open"]):
                            ob_idx = k
                            break
                    ob_low = float(bars[ob_idx]["low"]) if ob_idx is not None else float(bars[i - 1]["low"])
                    ob_high = float(bars[ob_idx]["high"]) if ob_idx is not None else float(bars[i - 1]["high"])
                    # 确认突破后价格没有有效跌破 OB 下沿
                    post_low = min(float(bars[j]["close"]) for j in range(i, n))
                    if post_low >= ob_low * 0.985:
                        choch_info = {
                            "choch_idx": i,
                            "choch_date": str(bars[i].get("date") or ""),
                            "ref_swing_high": round(ref_high, 2),
                            "break_close": round(cur_close, 2),
                            "body_pct": round(bp, 2),
                            "vol_ratio": round(v_ratio, 2),
                            "ob_low": round(ob_low, 2),
                            "ob_high": round(ob_high, 2),
                            "ob_date": str(bars[ob_idx].get("date") or "") if ob_idx is not None else "",
                        }
                        break
        if choch_info:
            break

    # OB 回踩确认（供应枯竭 + 看涨反转K线）
    retest_info: Optional[Dict[str, Any]] = None
    if choch_info is not None:
        ci = int(choch_info["choch_idx"])
        ob_low = float(choch_info["ob_low"])
        ob_high = float(choch_info["ob_high"])
        tol = float(cfg.get("ob_retest_tolerance_pct", 3.5)) / 100.0
        # 突破后至少经历 1 根K线再判断回踩
        if n - 1 - ci >= 1:
            pullback_bars = bars[ci + 1 :]
            pb_avg_vol = _mean([float(b["volume"]) for b in pullback_bars])
            break_vol = float(bars[ci]["volume"])
            vol_shrink_ratio = pb_avg_vol / break_vol if break_vol > 1e-12 else 1.0
            near_ob_or_break = (
                float(latest["low"]) <= max(ob_high, float(choch_info["ref_swing_high"])) * (1.0 + tol)
                and latest_close >= ob_low * 0.99
            )
            candle_pat = _is_bullish_retest_candle(bars[-2], latest)
            shrink_ok = vol_shrink_ratio <= float(cfg.get("pullback_vol_shrink_ratio", 0.75))
            if near_ob_or_break and (shrink_ok or candle_pat is not None):
                retest_info = {
                    "retest_date": latest_date,
                    "vol_shrink_ratio": round(vol_shrink_ratio, 2),
                    "shrink_ok": shrink_ok,
                    "candle_pattern": candle_pat,
                }

    # -------- 4. 近似筹码下移与收敛 --------
    chip_recent = _compute_chip_profile(bars[-int(cfg.get("chip_recent_bars", 60)) :], bins=int(cfg.get("chip_bins", 30)))
    chip_prior_lb = int(cfg.get("chip_prior_bars", 120))
    chip_prior = _compute_chip_profile(
        bars[-(chip_prior_lb + 40) : -40] if n >= chip_prior_lb + 40 else bars[: max(20, n // 2)],
        bins=int(cfg.get("chip_bins", 30)),
    )
    chip_shifted_down = False
    chip_converged = False
    if chip_recent and chip_prior:
        chip_shifted_down = chip_recent["mean_price"] < chip_prior["mean_price"] * 0.96
        chip_converged = chip_recent["conc_70_pct"] < chip_prior["conc_70_pct"] * 0.92

    # -------- 5. 评分与阶段归类 --------
    # 吸筹与量价分（0~35）
    accum_score = 0.0
    reasons: List[str] = []
    risk_notes: List[str] = []

    accum_score += 8.0  # 通过回撤+箱体振幅+未破位基础筛选
    reasons.append(f"低位窄箱体吸筹（回撤{drawdown_pct:.1f}%，近{range_bars}日振幅{box_amp_pct:.1f}%）")

    min_vol_r = float(cfg.get("min_accumulation_vol_ratio", 1.05))
    if accum_vol_ratio >= min_vol_r:
        bonus = min(10.0, 5.0 + (accum_vol_ratio - min_vol_r) * 8.0)
        accum_score += bonus
        reasons.append(f"底部承接放量（箱体均量/下跌均量={accum_vol_ratio:.2f}）")
    elif accum_vol_ratio < 0.85:
        risk_notes.append(f"底部量能偏弱（箱体/下跌均量={accum_vol_ratio:.2f}）")

    if stopping_events:
        accum_score += min(9.0, 5.0 + 2.0 * len(stopping_events))
        reasons.append(f"威科夫放量滞跌{len(stopping_events)}次（最近{stopping_events[-1]}）")

    if chip_shifted_down:
        accum_score += 4.0
        reasons.append("筹码重心明显下移")
    if chip_converged:
        accum_score += 4.0
        reasons.append(f"底部筹码收敛（70%区间宽度{chip_recent['conc_70_pct']:.1f}%）")

    accum_score = max(0.0, min(35.0, round(accum_score, 2)))

    # SMC 右侧结构分（0~30）
    smc_score = 0.0
    if spring_info:
        smc_score += 10.0
        reasons.append(
            f"Spring震仓收回（{spring_info['sweep_date']}破{spring_info['ref_swing_low']}后收回，量比{spring_info['reclaim_vol_ratio']}）"
        )
    if choch_info:
        smc_score += 12.0
        reasons.append(
            f"看涨CHoCH有效突破（{choch_info['choch_date']}破{choch_info['ref_swing_high']}，实体+{choch_info['body_pct']:.1f}%）"
        )
    if retest_info:
        smc_score += 8.0
        pat_txt = f"/{retest_info['candle_pattern']}" if retest_info.get("candle_pattern") else ""
        reasons.append(f"回踩OB企稳（量缩比{retest_info['vol_shrink_ratio']:.2f}{pat_txt}）")

    smc_score = max(0.0, min(30.0, round(smc_score, 2)))

    # 判定阶段
    if retest_info and choch_info:
        stage = SIGNAL_OB_RETEST
    elif choch_info:
        stage = SIGNAL_CHOCH_CONFIRM
    elif spring_info:
        stage = SIGNAL_SPRING
    else:
        stage = SIGNAL_WATCH

    # 风控参考位（止损 / 上方阻力 / 盈亏比）：止损位须严格低于当前价
    stop_candidates = [box_low]
    if spring_info and float(spring_info["spring_low"]) < latest_close * 0.995:
        stop_candidates.insert(0, float(spring_info["spring_low"]))
    if choch_info and float(choch_info["ob_low"]) < latest_close * 0.995:
        stop_candidates.append(float(choch_info["ob_low"]))
    stop_price = min(stop_candidates[0], latest_close * 0.99)
    risk_pct = (latest_close - stop_price) / latest_close * 100.0 if latest_close > 1e-12 else 0.0
    target_price = long_high * 0.85 if long_high > latest_close * 1.1 else box_high * 1.15
    reward_pct = (target_price - latest_close) / latest_close * 100.0 if latest_close > 1e-12 else 0.0
    rr_ratio = round(reward_pct / risk_pct, 2) if risk_pct > 0.5 else None

    if pump_dump:
        risk_notes.append(f"存在早期脉冲波动（{pump_dump['spike_date']}）")

    return {
        "passed": True,
        "stage": stage,
        "stage_label": signal_stage_label_zh(stage),
        "score": round(accum_score + smc_score, 2),
        "accum_score": accum_score,
        "smc_score": smc_score,
        "reasons": reasons,
        "risk_notes": risk_notes,
        "metrics": {
            "latest_date": latest_date,
            "latest_close": round(latest_close, 2),
            "avg_amount_20d_wan": round(avg_amt_20 / 1e4, 1) if avg_amt_20 > 0 else None,
            "drawdown_pct": round(drawdown_pct, 2),
            "long_high": round(long_high, 2),
            "box_low": round(box_low, 2),
            "box_high": round(box_high, 2),
            "box_amp_pct": round(box_amp_pct, 2),
            "accum_vol_ratio": round(accum_vol_ratio, 2),
            "stopping_vol_count": len(stopping_events),
            "chip_shifted_down": chip_shifted_down,
            "chip_converged": chip_converged,
            "chip_recent": chip_recent,
            "chip_prior": chip_prior,
        },
        "smc": {
            "spring": spring_info,
            "choch": {k: v for k, v in choch_info.items() if k != "choch_idx"} if choch_info else None,
            "retest": retest_info,
        },
        "risk_plan": {
            "stop_price": round(stop_price, 2),
            "risk_pct": round(risk_pct, 2),
            "target_price": round(target_price, 2),
            "rr_ratio": rr_ratio,
        },
    }
