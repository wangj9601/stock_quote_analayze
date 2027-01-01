# -*- coding: utf-8 -*-
"""日线 SMC：CHOCH/BOS、订单块（OB）、公允价值缺口（FVG），以及扫单事件链。

复用 ZigZag 标注点与收盘破位缓冲。事件链回答扫单后的失衡、结构是否因此转换、
回踩是否成立、下一笔流动性在哪里。不替代形态 tactical，不入策略硬筛。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from backend_core.analysis.swing_zigzag import PRICE_DECIMALS, wilder_atr

# 与 market_structure 破位缓冲对齐（避免循环导入，常量本地维护）
# 未给 ATR 时仍用 0.5% 下限；给出 ATR 后取 max(0.5%, 0.3×ATR/价位)。
BOS_BREAK_FLOOR_PCT = 0.005
BOS_BREAK_ATR_FRAC = 0.3
BOS_BREAK_MULT_UP = 1.0 + BOS_BREAK_FLOOR_PCT
BOS_BREAK_MULT_DOWN = 1.0 - BOS_BREAK_FLOOR_PCT

_EVENT_KEY_ZH = {
    "structure_shift_unconfirmed": "结构位移未确认",
    "choch_bullish": "看涨性质转换",
    "choch_bearish": "看跌性质转换",
    "bos_bullish": "看涨结构延续",
    "bos_bearish": "看跌结构延续",
}
_ZONE_STATUS_ZH = {
    "active": "活跃",
    "open": "未回补",
    "partial": "部分回补",
    "filled": "已回补",
    "mitigated": "已缓解",
}
FVG_ATR_MULT = 0.15
FVG_MIN_PCT = 0.003
MAX_ORDER_BLOCKS = 6
MAX_FVGS = 8
DEFAULT_CONFIRM_RIGHT = 2
# 同向区间重叠比例（重叠长度 / 较窄区高度）≥ 该阈值即合并；包含关系记 1.0。
# 设为 > 1.0 可关闭合并（如 1.01）。
ZONE_MERGE_OVERLAP_RATIO = 0.5
# 区间 mid 距现价超过该百分比 → relevance=remote（历史残余，默认折叠）
REMOTE_DISTANCE_PCT = 20.0
# OB 超宽区提示阈值（区间高度 / 中轴 >= 8%）
OB_WIDE_ZONE_PCT = 8.0
# OB 防前视量能均线窗口与确认倍数
OB_VOL_MA_WINDOW = 20
OB_VOL_CONFIRM_RATIO = 1.2
# A 股一字板最小涨跌幅门槛（兼容 ST 5%、主板 10%、创业/科创 20%、北交所 30%）
LIMIT_LOCKED_MIN_PCT = 0.045
# 个股无复权疑似除权向下断层门槛（仅 guard_ex_dividend_gap=True 时启用）
EX_DIV_GAP_OPEN_MULT = 0.895
EX_DIV_GAP_HIGH_MULT = 0.905
# 波段折价/溢价区划分阈值（%）
PD_DISCOUNT_MAX_PCT = 45.0
PD_PREMIUM_MIN_PCT = 55.0

STRUCTURE_BIAS_LABELS = {
    "bullish": "看涨",
    "bearish": "看跌",
    "neutral": "中性",
}
STRUCTURE_BIAS_NOTE = (
    "结构偏向由 HH/HL 趋势映射，单次 CHOCH/BOS 不会立刻改写；"
    "出现 choch 与偏向相反时表示「已有性质转换迹象，大结构尚未确认翻转」。"
)


def _trend_from_labels(
    points: Sequence[Dict[str, Any]],
    *,
    forbid_count_override_latest: bool = True,
    split_mixed_legs: bool = True,
):
    from backend_core.analysis.market_structure import _trend_from_labels as _fn

    return _fn(
        points,
        forbid_count_override_latest=forbid_count_override_latest,
        split_mixed_legs=split_mixed_legs,
    )


def structure_bias_meta(bias: str) -> Dict[str, str]:
    """结构偏向展示元数据：与 last_event/CHOCH 解耦，避免 UI 误读为同步翻转。"""
    b = str(bias or "").strip().lower()
    if b not in STRUCTURE_BIAS_LABELS:
        b = "neutral"
    return {
        "structure_bias": b,
        "structure_bias_label": STRUCTURE_BIAS_LABELS[b],
        "structure_bias_basis": "hh_hl_trend",
        "structure_bias_note": STRUCTURE_BIAS_NOTE,
    }


def _f(v: Any) -> Optional[float]:
    try:
        if v is None or v == "":
            return None
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def _as_date(v: Any) -> Optional[date]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()[:10]
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        try:
            return date.fromisoformat(s)
        except ValueError:
            pass
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def _round_px(v: Any) -> Optional[float]:
    try:
        if v is None:
            return None
        return round(float(v), PRICE_DECIMALS)
    except (TypeError, ValueError):
        return None


def parse_ohlc_bars(bars: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """解析为带 index 的 OHLC 列表；无 open 时用前收近似，可选保留 volume。"""
    raw: List[Tuple[date, Optional[float], float, float, float, Optional[float]]] = []
    for b in bars or []:
        if not isinstance(b, dict):
            continue
        d = _as_date(b.get("date") or b.get("trade_date"))
        h = _f(b.get("high"))
        lo = _f(b.get("low"))
        c = _f(b.get("close"))
        o = _f(b.get("open"))
        v = _f(b.get("volume"))
        if d is None or h is None or lo is None or c is None:
            continue
        if h < lo:
            h, lo = lo, h
        raw.append((d, o, h, lo, c, v))
    raw.sort(key=lambda x: x[0])
    out: List[Dict[str, Any]] = []
    prev_c: Optional[float] = None
    for i, (d, o, h, lo, c, v) in enumerate(raw):
        open_px = o if o is not None else (prev_c if prev_c is not None else c)
        item: Dict[str, Any] = {
            "index": i,
            "date": d.isoformat(),
            "open": float(open_px),
            "high": float(h),
            "low": float(lo),
            "close": float(c),
        }
        if v is not None:
            item["volume"] = float(v)
        out.append(item)
        prev_c = float(c)
    return out


def _parsed_hlc_for_atr(
    ohlc: Sequence[Dict[str, Any]],
) -> List[Tuple[date, float, float, float]]:
    rows: List[Tuple[date, float, float, float]] = []
    for b in ohlc:
        d = _as_date(b.get("date"))
        if d is None:
            continue
        rows.append((d, float(b["high"]), float(b["low"]), float(b["close"])))
    return rows


def trend_to_structure_bias(trend: str) -> str:
    t = str(trend or "").strip().lower()
    if t == "uptrend":
        return "bullish"
    if t == "downtrend":
        return "bearish"
    return "neutral"


def _break_context_bias(
    trend: str,
    trend_meta: Optional[Dict[str, Any]] = None,
    *,
    split_mixed_legs: bool = True,
) -> str:
    """破位分类语境偏向。

    - uptrend / downtrend 直接映射 bullish / bearish
    - transition 区分前序主趋势（例如前空后多 bull_pair_after_bear 语境仍属空头转多，
      向上破位归 choch_bullish 而非落入 structure_shift_unconfirmed）
    - 当 split_mixed_legs=True 时，扩张/收敛震荡与混合交叉（expanding_range /
      contracting_range / mixed_legs / single_*_pair）严格保持 neutral，不再按近 8 点数量硬凑 CHOCH
    - range / insufficient 保持 neutral
    """
    base = trend_to_structure_bias(trend)
    if base != "neutral":
        return base
    if str(trend or "").strip().lower() != "transition":
        return "neutral"
    meta = trend_meta or {}
    reason = str(meta.get("reason") or "")
    if reason == "bull_pair_after_bear":
        return "bearish"
    if reason == "bear_pair_after_bull":
        return "bullish"
    if split_mixed_legs:
        return "neutral"
    bull_cnt = int(meta.get("hh") or 0) + int(meta.get("hl") or 0)
    bear_cnt = int(meta.get("lh") or 0) + int(meta.get("ll") or 0)
    if bear_cnt >= 2 and bear_cnt > bull_cnt:
        return "bearish"
    if bull_cnt >= 2 and bull_cnt > bear_cnt:
        return "bullish"
    return "neutral"


def _protected_swing_for_side(
    active: Sequence[Dict[str, Any]],
    side: str,
) -> Optional[Dict[str, Any]]:
    """识别主结构受保护摆动位（Protected Swing）。

    - side == "high"（空头语境受保护高点）：制造最近一个 LL（若无则取近 8 点最低 low）之前的最后一个确认高点。
    - side == "low"（多头语境受保护低点）：制造最近一个 HH（若无则取近 8 点最高 high）之前的最后一个确认低点。
    """
    if not active:
        return None
    if side == "high":
        anchor_idx: Optional[int] = None
        for idx in range(len(active) - 1, -1, -1):
            p = active[idx]
            if p.get("kind") == "low" and p.get("structure") == "LL":
                anchor_idx = idx
                break
        if anchor_idx is None:
            recent_start = max(0, len(active) - 8)
            lows = [
                (idx, float(active[idx]["price"]))
                for idx in range(recent_start, len(active))
                if active[idx].get("kind") == "low" and active[idx].get("price") is not None
            ]
            if lows:
                anchor_idx = min(lows, key=lambda x: x[1])[0]
        if anchor_idx is not None:
            for idx in range(anchor_idx - 1, -1, -1):
                if active[idx].get("kind") == "high" and active[idx].get("price") is not None:
                    return active[idx]
        return _last_swing(active, "high")

    # side == "low"
    anchor_idx = None
    for idx in range(len(active) - 1, -1, -1):
        p = active[idx]
        if p.get("kind") == "high" and p.get("structure") == "HH":
            anchor_idx = idx
            break
    if anchor_idx is None:
        recent_start = max(0, len(active) - 8)
        highs = [
            (idx, float(active[idx]["price"]))
            for idx in range(recent_start, len(active))
            if active[idx].get("kind") == "high" and active[idx].get("price") is not None
        ]
        if highs:
            anchor_idx = max(highs, key=lambda x: x[1])[0]
    if anchor_idx is not None:
        for idx in range(anchor_idx - 1, -1, -1):
            if active[idx].get("kind") == "low" and active[idx].get("price") is not None:
                return active[idx]
    return _last_swing(active, "low")


def _apply_zone_relevance(
    zones: Sequence[Dict[str, Any]],
    *,
    last_close: float,
    remote_pct: float = REMOTE_DISTANCE_PCT,
) -> None:
    """就地标注 relevance=near|remote；remote 表示远离现价的历史残余。"""
    thr = max(0.0, float(remote_pct))
    for z in zones:
        mid = _f(z.get("mid"))
        if mid is None:
            lo, hi = _f(z.get("low")), _f(z.get("high"))
            if lo is not None and hi is not None:
                mid = (lo + hi) / 2.0
                z["mid"] = _round_px(mid)
        dist = _f(z.get("distance_pct"))
        if dist is None and mid is not None and last_close:
            dist = abs(float(mid) - float(last_close)) / float(last_close) * 100.0
            z["distance_pct"] = round(dist, 3)
        if dist is not None and float(dist) >= thr:
            z["relevance"] = "remote"
        else:
            z["relevance"] = "near"


def _sort_zones_near_first(
    zones: Sequence[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """near 优先，同组内按 _recency_key 新→旧。"""
    near = [z for z in zones if z.get("relevance") != "remote"]
    remote = [z for z in zones if z.get("relevance") == "remote"]
    near.sort(key=_recency_key, reverse=True)
    remote.sort(key=_recency_key, reverse=True)
    return near + remote


def _last_swing(
    points: Sequence[Dict[str, Any]], kind: str
) -> Optional[Dict[str, Any]]:
    for p in reversed(points):
        if p.get("kind") == kind and p.get("price") is not None:
            return p
    return None


def event_key_zh(key: Optional[str]) -> str:
    k = str(key or "").strip()
    return _EVENT_KEY_ZH.get(k, k)


def zone_status_zh(status: Optional[str], relevance: Optional[str] = None) -> str:
    raw = str(status or "").strip()
    label = _ZONE_STATUS_ZH.get(raw, raw)
    if str(relevance or "") == "remote":
        label = f"{label}·远离现价" if label else "远离现价"
    return label or "--"


def break_buffer_pct(level: float, atr: Optional[float]) -> float:
    """破位缓冲比例：max(0.5%, 0.3×ATR/价位)。ATR 为价格单位。"""
    pct = BOS_BREAK_FLOOR_PCT
    try:
        lvl = abs(float(level))
        a = float(atr) if atr is not None else 0.0
    except (TypeError, ValueError):
        return pct
    if lvl > 0 and a > 0:
        pct = max(BOS_BREAK_FLOOR_PCT, BOS_BREAK_ATR_FRAC * a / lvl)
    return pct


def adaptive_break_mults(
    level: float,
    atr: Optional[float],
    *,
    break_mult_up: float = BOS_BREAK_MULT_UP,
    break_mult_down: float = BOS_BREAK_MULT_DOWN,
) -> Tuple[float, float]:
    """显式改写倍数时尊重调用方；否则在有 ATR 时按波动率放大缓冲。"""
    custom = (
        abs(float(break_mult_up) - BOS_BREAK_MULT_UP) > 1e-12
        or abs(float(break_mult_down) - BOS_BREAK_MULT_DOWN) > 1e-12
    )
    if custom or atr is None:
        return float(break_mult_up), float(break_mult_down)
    pct = break_buffer_pct(level, atr)
    return 1.0 + pct, 1.0 - pct


def _classify_break(
    *,
    bias: str,
    break_side: str,
) -> Tuple[str, str, Optional[str]]:
    """返回 (type, direction, event_key)。neutral 破位 → bos + structure_shift_unconfirmed 标记由调用方加。"""
    if break_side == "high":
        direction = "bullish"
        if bias == "bearish":
            return "choch", direction, "choch_bullish"
        if bias == "bullish":
            return "bos", direction, "bos_bullish"
        return "bos", direction, "structure_shift_unconfirmed"
    # break_side == "low"
    direction = "bearish"
    if bias == "bullish":
        return "choch", direction, "choch_bearish"
    if bias == "bearish":
        return "bos", direction, "bos_bearish"
    return "bos", direction, "structure_shift_unconfirmed"


def _atr_at(
    atr_series: Optional[Sequence[Optional[float]]],
    idx: int,
    fallback_atr: Optional[float],
) -> Optional[float]:
    if atr_series is not None and 0 <= idx < len(atr_series):
        v = atr_series[idx]
        if v is not None and float(v) > 0:
            return float(v)
    return fallback_atr


def _is_limit_locked_bar(
    bar: Dict[str, Any],
    prev_close: Optional[float],
) -> bool:
    """识别 A 股一字涨跌停板：high == low 且相对前收涨跌幅 >= 4.5%。"""
    h = _f(bar.get("high"))
    lo = _f(bar.get("low"))
    c = _f(bar.get("close"))
    if h is None or lo is None or c is None:
        return False
    if abs(h - lo) > 1e-6:
        return False
    if prev_close is None or prev_close <= 0:
        return False
    return abs(c - prev_close) / prev_close >= LIMIT_LOCKED_MIN_PCT


def _is_suspected_ex_dividend_gap(
    bar: Dict[str, Any],
    prev_close: Optional[float],
    *,
    price_adjust: Optional[str] = None,
    is_index_or_board: bool = False,
    enabled: bool = False,
) -> bool:
    """仅个股无复权（price_adjust='none' 且非指数/板块）且显式开启时，识别疑似除权断层。"""
    if not enabled or is_index_or_board:
        return False
    if str(price_adjust or "").strip().lower() != "none":
        return False
    if prev_close is None or prev_close <= 0:
        return False
    o = _f(bar.get("open"))
    h = _f(bar.get("high"))
    if o is None or h is None:
        return False
    return o < prev_close * EX_DIV_GAP_OPEN_MULT and h < prev_close * EX_DIV_GAP_HIGH_MULT


def _rolling_vol_ratios(
    ohlc: Sequence[Dict[str, Any]],
    window: int = OB_VOL_MA_WINDOW,
) -> Dict[int, Optional[float]]:
    """防前视逐日量比 vol[i] / mean(vol[max(0,i-window):i])；无量能返回 None。"""
    out: Dict[int, Optional[float]] = {}
    vols: List[Optional[float]] = [_f(b.get("volume")) for b in ohlc]
    w = max(2, int(window))
    for pos, b in enumerate(ohlc):
        idx = int(b["index"])
        v = vols[pos]
        if v is None or v <= 0:
            out[idx] = None
            continue
        hist = [x for x in vols[max(0, pos - w) : pos] if x is not None and x > 0]
        if len(hist) < 3:
            out[idx] = None
            continue
        avg_v = sum(hist) / len(hist)
        out[idx] = round(v / avg_v, 3) if avg_v > 0 else None
    return out


def compute_premium_discount(
    ohlc: Sequence[Dict[str, Any]],
    labeled: Sequence[Dict[str, Any]],
    last_close: Optional[float] = None,
) -> Dict[str, Any]:
    """计算当前收盘价在最近确认波段中的折价/溢价区（Premium / Discount）。"""
    empty: Dict[str, Any] = {
        "ok": False,
        "zone": "unknown",
        "zone_label": "未知",
        "position_pct": None,
        "range_low": None,
        "range_high": None,
        "equilibrium": None,
        "anchor_basis": "none",
    }
    if not ohlc:
        return empty
    c = float(last_close) if last_close is not None else float(ohlc[-1]["close"])
    last_h = _last_swing(labeled, "high")
    last_l = _last_swing(labeled, "low")
    anchor_basis = "zigzag_pair"
    if last_h is not None and last_l is not None:
        r_hi = float(last_h["price"])
        r_lo = float(last_l["price"])
    else:
        anchor_basis = "window_extremes"
        r_hi = max(float(b["high"]) for b in ohlc)
        r_lo = min(float(b["low"]) for b in ohlc)
    if r_hi <= r_lo:
        return empty
    eq = (r_hi + r_lo) / 2.0
    pos_pct = (c - r_lo) / (r_hi - r_lo) * 100.0
    if pos_pct <= PD_DISCOUNT_MAX_PCT:
        zone, label = "discount", "折价区"
    elif pos_pct >= PD_PREMIUM_MIN_PCT:
        zone, label = "premium", "溢价区"
    else:
        zone, label = "equilibrium", "均衡区"
    return {
        "ok": True,
        "zone": zone,
        "zone_label": label,
        "position_pct": round(pos_pct, 2),
        "range_low": _round_px(r_lo),
        "range_high": _round_px(r_hi),
        "equilibrium": _round_px(eq),
        "anchor_basis": anchor_basis,
        "range_low_date": last_l.get("date") if last_l else None,
        "range_high_date": last_h.get("date") if last_h else None,
    }


def detect_structure_events(
    ohlc: Sequence[Dict[str, Any]],
    labeled: Sequence[Dict[str, Any]],
    *,
    confirm_right: int = DEFAULT_CONFIRM_RIGHT,
    break_mult_up: float = BOS_BREAK_MULT_UP,
    break_mult_down: float = BOS_BREAK_MULT_DOWN,
    atr: Optional[float] = None,
    atr_series: Optional[Sequence[Optional[float]]] = None,
    price_adjust: Optional[str] = None,
    is_index_or_board: bool = False,
    guard_ex_dividend_gap: bool = False,
    forbid_count_override_latest: bool = True,
    split_mixed_legs: bool = True,
    protected_swing_mode: bool = True,
) -> List[Dict[str, Any]]:
    """沿 K 线扫描：用已确认摆动点判定 BOS/CHOCH。"""
    if len(ohlc) < 3 or len(labeled) < 2:
        return []

    events: List[Dict[str, Any]] = []
    broken_high_keys: set = set()
    broken_low_keys: set = set()
    cr = max(0, int(confirm_right))

    indexed_labeled: List[Tuple[int, Dict[str, Any]]] = [
        (int(p["index"]), p) for p in labeled if p.get("index") is not None
    ]
    is_monotonic = all(
        indexed_labeled[k][0] <= indexed_labeled[k + 1][0]
        for k in range(len(indexed_labeled) - 1)
    ) and all(
        int(ohlc[k]["index"]) <= int(ohlc[k + 1]["index"])
        for k in range(len(ohlc) - 1)
    )

    ptr = 0
    active_cache: List[Dict[str, Any]] = []
    trend = "insufficient"
    tmeta: Dict[str, Any] = {}
    bias = "neutral"
    last_high: Optional[Dict[str, Any]] = None
    last_low: Optional[Dict[str, Any]] = None
    prot_high: Optional[Dict[str, Any]] = None
    prot_low: Optional[Dict[str, Any]] = None
    prev_close: Optional[float] = None
    # 主结构受保护位是否已被收盘有效突破（按最近一次兑现方向记录）
    major_shift_confirmed_dir: Optional[str] = None

    for pos, bar in enumerate(ohlc):
        i = int(bar["index"])
        close = float(bar["close"])
        bar_atr = _atr_at(atr_series, pos, atr)
        ex_div_gap = _is_suspected_ex_dividend_gap(
            bar,
            prev_close,
            price_adjust=price_adjust,
            is_index_or_board=is_index_or_board,
            enabled=guard_ex_dividend_gap,
        )
        prev_close = close

        if is_monotonic:
            changed = False
            while ptr < len(indexed_labeled) and indexed_labeled[ptr][0] + cr < i:
                active_cache.append(indexed_labeled[ptr][1])
                ptr += 1
                changed = True
            active = active_cache
            if len(active) < 2:
                continue
            if changed:
                trend, tmeta = _trend_from_labels(
                    active,
                    forbid_count_override_latest=forbid_count_override_latest,
                    split_mixed_legs=split_mixed_legs,
                )
                bias = _break_context_bias(
                    trend, tmeta, split_mixed_legs=split_mixed_legs
                )
                last_high = _last_swing(active, "high")
                last_low = _last_swing(active, "low")
                if protected_swing_mode:
                    prot_high = _protected_swing_for_side(active, "high")
                    prot_low = _protected_swing_for_side(active, "low")
                    if trend == "uptrend":
                        major_shift_confirmed_dir = "bullish"
                    elif trend == "downtrend":
                        major_shift_confirmed_dir = "bearish"
        else:
            active = [p for idx_p, p in indexed_labeled if idx_p + cr < i]
            if len(active) < 2:
                continue
            trend, tmeta = _trend_from_labels(
                active,
                forbid_count_override_latest=forbid_count_override_latest,
                split_mixed_legs=split_mixed_legs,
            )
            bias = _break_context_bias(
                trend, tmeta, split_mixed_legs=split_mixed_legs
            )
            last_high = _last_swing(active, "high")
            last_low = _last_swing(active, "low")
            if protected_swing_mode:
                prot_high = _protected_swing_for_side(active, "high")
                prot_low = _protected_swing_for_side(active, "low")

        candidates: List[Dict[str, Any]] = []
        if last_high is not None:
            lvl = float(last_high["price"])
            key = (last_high.get("date"), round(lvl, PRICE_DECIMALS), "high")
            up_m, _down_m = adaptive_break_mults(
                lvl, bar_atr, break_mult_up=break_mult_up, break_mult_down=break_mult_down
            )
            thr = lvl * up_m
            if key not in broken_high_keys and close >= thr:
                eff_bias = bias
                is_internal: Optional[bool] = None
                prot_px: Optional[float] = None
                prot_dt: Optional[str] = None
                if protected_swing_mode:
                    if prot_high is not None and prot_high.get("price") is not None:
                        prot_px = float(prot_high["price"])
                        prot_dt = prot_high.get("date")
                        p_up_m, _ = adaptive_break_mults(
                            prot_px,
                            bar_atr,
                            break_mult_up=break_mult_up,
                            break_mult_down=break_mult_down,
                        )
                        clears_prot = (lvl >= prot_px) or (close >= prot_px * p_up_m)
                        is_internal = not clears_prot
                    else:
                        is_internal = False
                    # 若主结构空翻多此前已由收盘有效兑现，再破更新 HH 归为 BOS 看涨
                    if (
                        not is_internal
                        and major_shift_confirmed_dir == "bullish"
                        and trend == "transition"
                        and str(tmeta.get("reason") or "") == "bull_pair_after_bear"
                    ):
                        eff_bias = "bullish"

                etype, direction, ekey = _classify_break(bias=eff_bias, break_side="high")
                ev_item: Dict[str, Any] = {
                    "type": etype,
                    "direction": direction,
                    "event_key": ekey,
                    "event_key_label": event_key_zh(ekey),
                    "buffer_mult": round(up_m, 6),
                    "level": _round_px(lvl),
                    "level_date": last_high.get("date"),
                    "level_index": last_high.get("index"),
                    "bar_date": bar.get("date"),
                    "bar_index": i,
                    "close": _round_px(close),
                    "excess_pct": round((close / lvl - 1.0) * 100.0, 3) if lvl else None,
                    "structure_bias": eff_bias,
                    "leg_start_index": _leg_start_index(active, "bullish"),
                }
                if protected_swing_mode:
                    ev_item["is_internal"] = bool(is_internal)
                    ev_item["protected_level"] = _round_px(prot_px)
                    ev_item["protected_date"] = prot_dt
                candidates.append(ev_item)
                broken_high_keys.add(key)
        if last_low is not None and not ex_div_gap:
            lvl = float(last_low["price"])
            key = (last_low.get("date"), round(lvl, PRICE_DECIMALS), "low")
            _up_m, down_m = adaptive_break_mults(
                lvl, bar_atr, break_mult_up=break_mult_up, break_mult_down=break_mult_down
            )
            thr = lvl * down_m
            if key not in broken_low_keys and close <= thr:
                eff_bias = bias
                is_internal = None
                prot_px = None
                prot_dt = None
                if protected_swing_mode:
                    if prot_low is not None and prot_low.get("price") is not None:
                        prot_px = float(prot_low["price"])
                        prot_dt = prot_low.get("date")
                        _, p_down_m = adaptive_break_mults(
                            prot_px,
                            bar_atr,
                            break_mult_up=break_mult_up,
                            break_mult_down=break_mult_down,
                        )
                        clears_prot = (lvl <= prot_px) or (close <= prot_px * p_down_m)
                        is_internal = not clears_prot
                    else:
                        is_internal = False
                    if (
                        not is_internal
                        and major_shift_confirmed_dir == "bearish"
                        and trend == "transition"
                        and str(tmeta.get("reason") or "") == "bear_pair_after_bull"
                    ):
                        eff_bias = "bearish"
                    elif (
                        not is_internal
                        and major_shift_confirmed_dir == "bullish"
                        and trend == "transition"
                        and str(tmeta.get("reason") or "") == "bull_pair_after_bear"
                    ):
                        eff_bias = "bullish"

                etype, direction, ekey = _classify_break(bias=eff_bias, break_side="low")
                ev_item = {
                    "type": etype,
                    "direction": direction,
                    "event_key": ekey,
                    "event_key_label": event_key_zh(ekey),
                    "buffer_mult": round(down_m, 6),
                    "level": _round_px(lvl),
                    "level_date": last_low.get("date"),
                    "level_index": last_low.get("index"),
                    "bar_date": bar.get("date"),
                    "bar_index": i,
                    "close": _round_px(close),
                    "excess_pct": round((close / lvl - 1.0) * 100.0, 3) if lvl else None,
                    "structure_bias": eff_bias,
                    "leg_start_index": _leg_start_index(active, "bearish"),
                }
                if protected_swing_mode:
                    ev_item["is_internal"] = bool(is_internal)
                    ev_item["protected_level"] = _round_px(prot_px)
                    ev_item["protected_date"] = prot_dt
                candidates.append(ev_item)
                broken_low_keys.add(key)

        if not candidates:
            continue
        chosen_ev = (
            candidates[0]
            if len(candidates) == 1
            else max(candidates, key=lambda c: abs(float(c.get("excess_pct") or 0)))
        )
        events.append(chosen_ev)
        if protected_swing_mode and not chosen_ev.get("is_internal"):
            if chosen_ev.get("event_key") in ("choch_bullish", "bos_bullish"):
                major_shift_confirmed_dir = "bullish"
            elif chosen_ev.get("event_key") in ("choch_bearish", "bos_bearish"):
                major_shift_confirmed_dir = "bearish"

    return events


def _leg_start_index(active: Sequence[Dict[str, Any]], direction: str) -> Optional[int]:
    """冲动腿起点：看涨破位取最近摆动低；看跌破位取最近摆动高。"""
    if direction == "bullish":
        p = _last_swing(active, "low")
    else:
        p = _last_swing(active, "high")
    if p is None or p.get("index") is None:
        return None
    return int(p["index"])


def _is_bearish_candle(bar: Dict[str, Any], prev_close: Optional[float]) -> bool:
    o = _f(bar.get("open"))
    c = _f(bar.get("close"))
    if o is not None and c is not None:
        return c < o
    if c is not None and prev_close is not None:
        return c < prev_close
    return False


def _is_bullish_candle(bar: Dict[str, Any], prev_close: Optional[float]) -> bool:
    o = _f(bar.get("open"))
    c = _f(bar.get("close"))
    if o is not None and c is not None:
        return c > o
    if c is not None and prev_close is not None:
        return c > prev_close
    return False


def _ob_mitigation_status(
    ohlc: Sequence[Dict[str, Any]],
    after_index: int,
    lo: float,
    hi: float,
    direction: str,
) -> str:
    """从破位事件之后逐根检查：一旦收盘击穿防守沿即永久 mitigated，不再因反弹复活。"""
    for bar in ohlc:
        if int(bar["index"]) < after_index:
            continue
        c = float(bar["close"])
        if direction == "bullish" and c < lo:
            return "mitigated"
        if direction == "bearish" and c > hi:
            return "mitigated"
    return "active"


def detect_order_blocks(
    ohlc: Sequence[Dict[str, Any]],
    events: Sequence[Dict[str, Any]],
    *,
    max_blocks: int = MAX_ORDER_BLOCKS,
) -> List[Dict[str, Any]]:
    """由结构事件回溯冲动腿内最后反向 K，生成 OB（保持原定义，附加实体区、量比与一字板标记）。"""
    if not ohlc or not events:
        return []
    by_idx = {int(b["index"]): b for b in ohlc}
    vol_ratios = _rolling_vol_ratios(ohlc)
    last_close = float(ohlc[-1]["close"])
    blocks: List[Dict[str, Any]] = []

    for ev in events:
        direction = str(ev.get("direction") or "")
        bar_index = ev.get("bar_index")
        leg_start = ev.get("leg_start_index")
        if bar_index is None:
            continue
        end_i = int(bar_index)
        start_i = int(leg_start) if leg_start is not None else max(0, end_i - 20)
        if start_i > end_i:
            start_i, end_i = end_i, start_i

        chosen: Optional[Dict[str, Any]] = None
        for i in range(end_i - 1, start_i - 1, -1):
            bar = by_idx.get(i)
            if bar is None:
                continue
            prev = by_idx.get(i - 1)
            prev_c = float(prev["close"]) if prev else None
            if direction == "bullish" and _is_bearish_candle(bar, prev_c):
                chosen = bar
                break
            if direction == "bearish" and _is_bullish_candle(bar, prev_c):
                chosen = bar
                break
        if chosen is None:
            # 回退：腿起点蜡烛
            chosen = by_idx.get(start_i) or by_idx.get(end_i)

        if chosen is None:
            continue

        lo = float(chosen["low"])
        hi = float(chosen["high"])
        op = float(chosen.get("open") if chosen.get("open") is not None else chosen["close"])
        cl = float(chosen["close"])
        b_lo, b_hi = (op, cl) if op <= cl else (cl, op)
        # 从破位 K 线（若 OB 就是该根，则从其后一根）起逐根检查是否曾被收盘击穿
        chosen_idx = int(chosen.get("index") or 0)
        prev_bar = by_idx.get(chosen_idx - 1)
        prev_c = float(prev_bar["close"]) if prev_bar else None
        limit_locked = _is_limit_locked_bar(chosen, prev_c)
        v_ratio = vol_ratios.get(chosen_idx)
        vol_confirmed = bool(v_ratio is not None and v_ratio >= OB_VOL_CONFIRM_RATIO)

        check_from = end_i if end_i > chosen_idx else chosen_idx + 1
        status = _ob_mitigation_status(ohlc, check_from, lo, hi, direction)

        mid = (lo + hi) / 2.0
        height_pct = round((hi - lo) / mid * 100.0, 3) if mid > 0 else None
        wide_zone = bool(height_pct is not None and height_pct >= OB_WIDE_ZONE_PCT)
        blocks.append(
            {
                "direction": direction,
                "low": _round_px(lo),
                "high": _round_px(hi),
                "mid": _round_px(mid),
                "body_low": _round_px(b_lo),
                "body_high": _round_px(b_hi),
                "height_pct": height_pct,
                "wide_zone": wide_zone,
                "volume_ratio": v_ratio,
                "volume_confirmed": vol_confirmed,
                "limit_locked": limit_locked,
                "status": status,
                "source_event": ev.get("event_key") or ev.get("type"),
                "event_type": ev.get("type"),
                "bar_date": chosen.get("date"),
                "bar_index": chosen.get("index"),
                "event_bar_date": ev.get("bar_date"),
                "distance_pct": round(abs(last_close - mid) / last_close * 100.0, 3)
                if last_close
                else None,
            }
        )

    # 近端优先：按事件顺序倒序去重，再按日期新→旧截断
    blocks.reverse()
    deduped: List[Dict[str, Any]] = []
    seen = set()
    for b in blocks:
        key = (b.get("direction"), b.get("low"), b.get("high"), b.get("bar_date"))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(b)
    deduped.sort(
        key=lambda x: (
            str(x.get("bar_date") or x.get("event_bar_date") or ""),
            int(x.get("bar_index") or 0),
        ),
        reverse=True,
    )
    return deduped[: max(1, int(max_blocks))]


def detect_fvgs(
    ohlc: Sequence[Dict[str, Any]],
    *,
    atr: Optional[float] = None,
    atr_series: Optional[Sequence[Optional[float]]] = None,
    max_fvgs: int = MAX_FVGS,
    atr_mult: float = FVG_ATR_MULT,
    min_pct: float = FVG_MIN_PCT,
    price_adjust: Optional[str] = None,
    is_index_or_board: bool = False,
    guard_ex_dividend_gap: bool = False,
) -> List[Dict[str, Any]]:
    """三连 K 线公允价值缺口（支持可选逐日滚动 ATR、一字板标注与个股除权断层开关）。"""
    n = len(ohlc)
    if n < 3:
        return []
    last_close = float(ohlc[-1]["close"])
    found: List[Dict[str, Any]] = []

    for i in range(2, n):
        a = ohlc[i - 2]
        b = ohlc[i - 1]
        c = ohlc[i]
        bar_atr = _atr_at(atr_series, i, atr)
        ref_close = float(c["close"]) if atr_series is not None else last_close
        min_gap = max(
            (float(bar_atr) * atr_mult) if bar_atr and bar_atr > 0 else 0.0,
            ref_close * float(min_pct),
        )
        limit_locked = _is_limit_locked_bar(b, float(a["close"])) or _is_limit_locked_bar(
            c, float(b["close"])
        )
        ex_div_gap = _is_suspected_ex_dividend_gap(
            b,
            float(a["close"]),
            price_adjust=price_adjust,
            is_index_or_board=is_index_or_board,
            enabled=guard_ex_dividend_gap,
        ) or _is_suspected_ex_dividend_gap(
            c,
            float(b["close"]),
            price_adjust=price_adjust,
            is_index_or_board=is_index_or_board,
            enabled=guard_ex_dividend_gap,
        )
        # 看涨：i-2 高 < i 低
        if float(a["high"]) < float(c["low"]):
            gap_lo = float(a["high"])
            gap_hi = float(c["low"])
            height = gap_hi - gap_lo
            if height < min_gap:
                continue
            status = _fvg_fill_status(ohlc, i + 1, gap_lo, gap_hi, "bullish")
            mid = (gap_lo + gap_hi) / 2.0
            found.append(
                {
                    "direction": "bullish",
                    "low": _round_px(gap_lo),
                    "high": _round_px(gap_hi),
                    "mid": _round_px(mid),
                    "height": _round_px(height),
                    "limit_locked": limit_locked,
                    "status": status,
                    "start_date": a.get("date"),
                    "end_date": c.get("date"),
                    "bar_index": i,
                    "distance_pct": round(abs(last_close - mid) / last_close * 100.0, 3)
                    if last_close
                    else None,
                }
            )
        # 看跌：i-2 低 > i 高
        if float(a["low"]) > float(c["high"]) and not ex_div_gap:
            gap_hi = float(a["low"])
            gap_lo = float(c["high"])
            height = gap_hi - gap_lo
            if height < min_gap:
                continue
            status = _fvg_fill_status(ohlc, i + 1, gap_lo, gap_hi, "bearish")
            mid = (gap_lo + gap_hi) / 2.0
            found.append(
                {
                    "direction": "bearish",
                    "low": _round_px(gap_lo),
                    "high": _round_px(gap_hi),
                    "mid": _round_px(mid),
                    "height": _round_px(height),
                    "limit_locked": limit_locked,
                    "status": status,
                    "start_date": a.get("date"),
                    "end_date": c.get("date"),
                    "bar_index": i,
                    "distance_pct": round(abs(last_close - mid) / last_close * 100.0, 3)
                    if last_close
                    else None,
                }
            )

    # 按形成日新→旧；同日用 bar_index 近端优先
    found.sort(
        key=lambda f: (
            str(f.get("end_date") or f.get("start_date") or ""),
            int(f.get("bar_index") or 0),
        ),
        reverse=True,
    )
    return found[: max(1, int(max_fvgs))]


def _fvg_fill_status(
    ohlc: Sequence[Dict[str, Any]],
    from_index: int,
    gap_lo: float,
    gap_hi: float,
    direction: str,
) -> str:
    touched = False
    for j in range(from_index, len(ohlc)):
        bar = ohlc[j]
        lo, hi = float(bar["low"]), float(bar["high"])
        if hi < gap_lo or lo > gap_hi:
            continue
        touched = True
        # 完全穿越：看涨 FVG 被向下完全穿过（low < gap_lo 且曾进入）；简化：收盘越过对侧
        close = float(bar["close"])
        if direction == "bullish" and close < gap_lo:
            return "filled"
        if direction == "bearish" and close > gap_hi:
            return "filled"
        # 整根覆盖区间
        if lo <= gap_lo and hi >= gap_hi:
            return "filled"
    return "partial" if touched else "open"


def _zone_overlap_ratio(
    a_lo: float, a_hi: float, b_lo: float, b_hi: float
) -> float:
    """重叠长度 / 较窄区间高度；包含关系记 1.0，无重叠记 0。"""
    inter = min(a_hi, b_hi) - max(a_lo, b_lo)
    if inter <= 0:
        return 0.0
    base = min(a_hi - a_lo, b_hi - b_lo)
    if base <= 0:
        return 0.0
    return inter / base


def _merge_by_overlap(
    zones: Sequence[Dict[str, Any]],
    *,
    min_overlap_ratio: float,
    group_key,
) -> List[List[Dict[str, Any]]]:
    """并查集：同组（同方向）且重叠达标者归为一簇。区间数 <= 十余条，O(n^2) 足够。"""
    n = len(zones)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i in range(n):
        for j in range(i + 1, n):
            if group_key(zones[i]) != group_key(zones[j]):
                continue
            if (
                _zone_overlap_ratio(
                    float(zones[i]["low"]),
                    float(zones[i]["high"]),
                    float(zones[j]["low"]),
                    float(zones[j]["high"]),
                )
                >= min_overlap_ratio
            ):
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[rj] = ri

    groups: Dict[int, List[Dict[str, Any]]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(zones[i])
    return list(groups.values())


def _recency_key(z: Dict[str, Any]) -> Tuple[str, int]:
    return (
        str(z.get("bar_date") or z.get("event_bar_date") or z.get("end_date") or ""),
        int(z.get("bar_index") or 0),
    )


_SOURCE_PRIORITY = {
    "choch_bullish": 3,
    "choch_bearish": 3,
    "bos_bullish": 2,
    "bos_bearish": 2,
}


def _pick_source_event(members: Sequence[Dict[str, Any]]) -> Optional[str]:
    """合并区来源：结构意义更强的优先（choch > bos > unconfirmed），同级取最近。"""

    def key(m: Dict[str, Any]):
        src = str(m.get("source_event") or m.get("event_type") or "")
        return (_SOURCE_PRIORITY.get(src, 1), _recency_key(m))

    return str(max(members, key=key).get("source_event") or max(members, key=key).get("event_type") or "") or None


def merge_order_blocks(
    blocks: Sequence[Dict[str, Any]],
    *,
    limit: Optional[int] = None,
    last_close: Optional[float] = None,
    min_overlap_ratio: float = ZONE_MERGE_OVERLAP_RATIO,
) -> List[Dict[str, Any]]:
    """同向重叠订单块合并为一条带，消除语义重复的阻力/支撑带。

    - 仅合并同向；重叠比例 >= min_overlap_ratio（> 1.0 视为关闭）
    - 合并后区间取并集；状态 active 优先；来源 choch > bos > unconfirmed
    - 合并簇追加 merged_count / merged_from（原始区间列表），单条区不动原字段
    """
    items: List[Dict[str, Any]] = []
    for b in blocks or []:
        if not isinstance(b, dict):
            continue
        lo = _f(b.get("low"))
        hi = _f(b.get("high"))
        if lo is None or hi is None:
            continue
        if lo > hi:
            lo, hi = hi, lo
        z = dict(b)
        z["low"], z["high"] = lo, hi
        items.append(z)
    if not items:
        return []
    if float(min_overlap_ratio) > 1.0:
        out = list(items)
    else:
        clusters = _merge_by_overlap(
            items,
            min_overlap_ratio=float(min_overlap_ratio),
            group_key=lambda z: (
                str(z.get("direction") or ""),
                str(z.get("status") or ""),
            ),
        )
        out = [_finalize_merged_ob(c, last_close=last_close) for c in clusters]

    out.sort(key=_recency_key, reverse=True)
    if limit is not None:
        out = out[: max(1, int(limit))]
    return out


def _finalize_merged_ob(
    members: Sequence[Dict[str, Any]], *, last_close: Optional[float]
) -> Dict[str, Any]:
    if len(members) == 1:
        return dict(members[0])
    lo = min(float(m["low"]) for m in members)
    hi = max(float(m["high"]) for m in members)
    mid = (lo + hi) / 2.0
    newest = max(members, key=_recency_key)
    merged = dict(newest)
    merged["low"] = _round_px(lo)
    merged["high"] = _round_px(hi)
    merged["mid"] = _round_px(mid)
    body_los = [_f(m.get("body_low")) for m in members if _f(m.get("body_low")) is not None]
    body_his = [_f(m.get("body_high")) for m in members if _f(m.get("body_high")) is not None]
    if body_los and body_his:
        merged["body_low"] = _round_px(min(body_los))
        merged["body_high"] = _round_px(max(body_his))
    height_pct = round((hi - lo) / mid * 100.0, 3) if mid > 0 else None
    merged["height_pct"] = height_pct
    merged["wide_zone"] = bool(height_pct is not None and height_pct >= OB_WIDE_ZONE_PCT)
    merged["limit_locked"] = all(bool(m.get("limit_locked")) for m in members)
    merged["volume_confirmed"] = any(bool(m.get("volume_confirmed")) for m in members)
    v_ratios = [_f(m.get("volume_ratio")) for m in members if _f(m.get("volume_ratio")) is not None]
    merged["volume_ratio"] = round(max(v_ratios), 3) if v_ratios else None
    merged["status"] = "active" if any(m.get("status") == "active" for m in members) else "mitigated"
    src = _pick_source_event(members)
    if src:
        merged["source_event"] = src
    if last_close:
        merged["distance_pct"] = round(
            abs(float(last_close) - mid) / float(last_close) * 100.0, 3
        )
    merged["merged_count"] = len(members)
    merged["merged_from"] = sorted(
        [[_round_px(m["low"]), _round_px(m["high"])] for m in members],
        key=lambda r: (r[0] if r[0] is not None else 0.0),
    )
    return merged


def merge_fvgs(
    fvgs: Sequence[Dict[str, Any]],
    *,
    limit: Optional[int] = None,
    min_overlap_ratio: float = ZONE_MERGE_OVERLAP_RATIO,
) -> List[Dict[str, Any]]:
    """同向重叠 FVG 合并为一条缺口带；状态 open > partial > filled。"""
    items: List[Dict[str, Any]] = []
    for f in fvgs or []:
        if not isinstance(f, dict):
            continue
        lo = _f(f.get("low"))
        hi = _f(f.get("high"))
        if lo is None or hi is None:
            continue
        if lo > hi:
            lo, hi = hi, lo
        z = dict(f)
        z["low"], z["high"] = lo, hi
        items.append(z)
    if not items:
        return []
    if float(min_overlap_ratio) > 1.0:
        out = list(items)
    else:
        clusters = _merge_by_overlap(
            items,
            min_overlap_ratio=float(min_overlap_ratio),
            group_key=lambda z: (
                str(z.get("direction") or ""),
                "filled" if str(z.get("status") or "") == "filled" else "alive",
            ),
        )
        out = [_finalize_merged_fvg(c) for c in clusters]

    out.sort(key=_recency_key, reverse=True)
    if limit is not None:
        out = out[: max(1, int(limit))]
    return out


_FVG_STATUS_PRIORITY = {"open": 3, "partial": 2, "filled": 1}


def _finalize_merged_fvg(members: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    if len(members) == 1:
        return dict(members[0])
    lo = min(float(m["low"]) for m in members)
    hi = max(float(m["high"]) for m in members)
    newest = max(members, key=_recency_key)
    merged = dict(newest)
    merged["low"] = _round_px(lo)
    merged["high"] = _round_px(hi)
    merged["mid"] = _round_px((lo + hi) / 2.0)
    merged["height"] = _round_px(hi - lo)
    merged["status"] = max(
        (str(m.get("status") or "filled") for m in members),
        key=lambda s: _FVG_STATUS_PRIORITY.get(s, 0),
    )
    starts = [str(m.get("start_date")) for m in members if m.get("start_date")]
    merged["start_date"] = min(starts) if starts else newest.get("start_date")
    merged["merged_count"] = len(members)
    merged["merged_from"] = sorted(
        [[_round_px(m["low"]), _round_px(m["high"])] for m in members],
        key=lambda r: (r[0] if r[0] is not None else 0.0),
    )
    return merged


def event_to_bos_like(event: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """兼容旧 last_bos_like 字段。"""
    if not event:
        return None
    direction = str(event.get("direction") or "")
    if direction == "bullish":
        btype = "break_swing_high"
        label = "收盘越过近期摆动高点"
        if event.get("type") == "choch":
            label = "CHOCH：收盘越过摆动高点（空头语境转多）"
    else:
        btype = "break_swing_low"
        label = "收盘跌破近期摆动低点"
        if event.get("type") == "choch":
            label = "CHOCH：收盘跌破摆动低点（多头语境转空）"
    return {
        "type": btype,
        "label": label,
        "level": event.get("level"),
        "level_date": event.get("level_date"),
        "close": event.get("close"),
        "buffer_mult": event.get("buffer_mult")
        if event.get("buffer_mult") is not None
        else (BOS_BREAK_MULT_UP if direction == "bullish" else BOS_BREAK_MULT_DOWN),
        "excess_pct": event.get("excess_pct"),
        "smc_type": event.get("type"),
        "smc_event_key": event.get("event_key"),
        "direction": direction,
    }


def build_smc_summary(
    last_event: Optional[Dict[str, Any]],
    order_blocks: Sequence[Dict[str, Any]],
    fvgs: Sequence[Dict[str, Any]],
) -> str:
    parts: List[str] = []
    if last_event:
        et = str(last_event.get("type") or "").upper()
        ek = event_key_zh(str(last_event.get("event_key") or ""))
        direction = "多" if last_event.get("direction") == "bullish" else "空"
        lvl = last_event.get("level")
        parts.append(
            f"最近结构事件 {et}（{ek or direction}）"
            f"{f' @ {lvl}' if lvl is not None else ''}（{last_event.get('bar_date') or '--'}）"
        )
    active_ob = next((b for b in order_blocks if b.get("status") == "active"), None)
    if active_ob:
        d = "看涨" if active_ob.get("direction") == "bullish" else "看跌"
        parts.append(
            f"活跃{d}OB [{active_ob.get('low')}–{active_ob.get('high')}]"
        )
    open_fvg = next((f for f in fvgs if f.get("status") in ("open", "partial")), None)
    if open_fvg:
        d = "看涨" if open_fvg.get("direction") == "bullish" else "看跌"
        st = zone_status_zh(open_fvg.get("status"))
        parts.append(
            f"{d}FVG({st}) [{open_fvg.get('low')}–{open_fvg.get('high')}]"
        )
    if not parts:
        return "暂无显著 CHOCH/BOS、活跃订单块或未填 FVG。"
    return "；".join(parts) + "。"


def analyze_smc(
    bars: Sequence[Dict[str, Any]],
    labeled_zigzag: Sequence[Dict[str, Any]],
    *,
    confirm_right: int = DEFAULT_CONFIRM_RIGHT,
    atr: Optional[float] = None,
    atr_series: Optional[Sequence[Optional[float]]] = None,
    price_adjust: Optional[str] = None,
    is_index_or_board: bool = False,
    guard_ex_dividend_gap: bool = False,
    max_events: Optional[int] = 12,
    max_order_blocks: int = MAX_ORDER_BLOCKS,
    max_fvgs: int = MAX_FVGS,
    zone_merge_ratio: float = ZONE_MERGE_OVERLAP_RATIO,
    remote_pct: float = REMOTE_DISTANCE_PCT,
    align_trend_confirm: bool = True,
    forbid_count_override_latest: bool = True,
    split_mixed_legs: bool = True,
    protected_swing_mode: bool = True,
) -> Dict[str, Any]:
    """SMC 结构，外加扫单事件链的四个回答与波段折价/溢价区。"""
    from backend_core.analysis.smc_price_action import build_price_action_chain

    ohlc = parse_ohlc_bars(bars)
    empty = {
        "ok": False,
        "events": [],
        "last_event": None,
        "order_blocks": [],
        "fvgs": [],
        "premium_discount": compute_premium_discount([], labeled_zigzag or []),
        "summary": "样本不足，暂无 SMC 结构事件。",
        "price_action": build_price_action_chain(
            [],
            labeled_zigzag or [],
            [],
            [],
            [],
            confirm_right=confirm_right,
            atr=atr,
        ),
    }
    empty.update(structure_bias_meta("neutral"))
    if len(ohlc) < 3 or len(labeled_zigzag) < 2:
        return empty

    if atr is None:
        atr = atr_series[-1] if atr_series else wilder_atr(_parsed_hlc_for_atr(ohlc))

    last_bar_idx = int(ohlc[-1]["index"])
    if align_trend_confirm:
        confirmed_for_trend = [
            p
            for p in labeled_zigzag
            if p.get("index") is not None and int(p["index"]) + int(confirm_right) < last_bar_idx
        ]
    else:
        confirmed_for_trend = labeled_zigzag
    trend, trend_meta = _trend_from_labels(
        confirmed_for_trend,
        forbid_count_override_latest=forbid_count_override_latest,
        split_mixed_legs=split_mixed_legs,
    )
    bias = trend_to_structure_bias(trend)
    break_bias = _break_context_bias(
        trend, trend_meta, split_mixed_legs=split_mixed_legs
    )
    bias_meta = structure_bias_meta(bias)
    events = detect_structure_events(
        ohlc,
        labeled_zigzag,
        confirm_right=confirm_right,
        atr=atr,
        atr_series=atr_series,
        price_adjust=price_adjust,
        is_index_or_board=is_index_or_board,
        guard_ex_dividend_gap=guard_ex_dividend_gap,
        forbid_count_override_latest=forbid_count_override_latest,
        split_mixed_legs=split_mixed_legs,
        protected_swing_mode=protected_swing_mode,
    )
    last_event = events[-1] if events else None
    # 若历史扫描无事件，用最新收盘对全链做一次即时判定（与旧 last_bos_like 对齐）
    if last_event is None and ohlc:
        snap = _snapshot_last_event(ohlc[-1], labeled_zigzag, break_bias, atr=atr)
        if snap:
            events = [snap]
            last_event = snap

    last_close = float(ohlc[-1]["close"])
    premium_discount = compute_premium_discount(ohlc, labeled_zigzag, last_close=last_close)
    # 事件链要用全部 OB/FVG；展示列表仍只合并近端，避免把更早的缺口挤进面板。
    raw_obs_all = detect_order_blocks(
        ohlc,
        events,
        max_blocks=max(len(events), int(max_order_blocks) * 3, 1),
    )
    raw_fvgs_all = detect_fvgs(
        ohlc,
        atr=atr,
        atr_series=atr_series,
        max_fvgs=max(len(ohlc), 1),
        price_adjust=price_adjust,
        is_index_or_board=is_index_or_board,
        guard_ex_dividend_gap=guard_ex_dividend_gap,
    )
    price_action = build_price_action_chain(
        ohlc,
        labeled_zigzag,
        events,
        raw_obs_all,
        raw_fvgs_all,
        confirm_right=confirm_right,
        atr=atr,
    )
    raw_obs = raw_obs_all[: max(3, int(max_order_blocks) * 3)]
    order_blocks = merge_order_blocks(
        raw_obs,
        limit=None,
        last_close=last_close,
        min_overlap_ratio=zone_merge_ratio,
    )
    raw_fvgs = raw_fvgs_all[: max(4, int(max_fvgs) * 3)]
    fvgs = merge_fvgs(raw_fvgs, limit=None, min_overlap_ratio=zone_merge_ratio)
    _apply_zone_relevance(order_blocks, last_close=last_close, remote_pct=remote_pct)
    _apply_zone_relevance(fvgs, last_close=last_close, remote_pct=remote_pct)
    order_blocks = _sort_zones_near_first(order_blocks)[: max(1, int(max_order_blocks))]
    fvgs = _sort_zones_near_first(fvgs)[: max(1, int(max_fvgs))]
    summary = build_smc_summary(last_event, order_blocks, fvgs)
    out_events = events[-int(max_events) :] if (max_events is not None and int(max_events) > 0) else list(events)

    return {
        "ok": True,
        **bias_meta,
        "events": out_events,
        "last_event": last_event,
        "order_blocks": order_blocks,
        "fvgs": fvgs,
        "premium_discount": premium_discount,
        "summary": summary,
        "price_action": price_action,
        "params": {
            "confirm_right": int(confirm_right),
            "break_mult_up": BOS_BREAK_MULT_UP,
            "break_mult_down": BOS_BREAK_MULT_DOWN,
            "break_floor_pct": BOS_BREAK_FLOOR_PCT,
            "break_atr_frac": BOS_BREAK_ATR_FRAC,
            "break_buffer_pct": round(break_buffer_pct(last_close, atr), 6),
            "fvg_atr_mult": FVG_ATR_MULT,
            "fvg_min_pct": FVG_MIN_PCT,
            "max_order_blocks": int(max_order_blocks),
            "max_fvgs": int(max_fvgs),
            "zone_merge_ratio": float(zone_merge_ratio),
            "remote_distance_pct": float(remote_pct),
            "rolling_atr": bool(atr_series is not None),
            "guard_ex_dividend_gap": bool(guard_ex_dividend_gap),
            "displacement_bars": price_action["params"]["displacement_bars"],
            "structure_link_bars": price_action["params"]["structure_link_bars"],
        },
    }


def _snapshot_last_event(
    last_bar: Dict[str, Any],
    labeled: Sequence[Dict[str, Any]],
    bias: str,
    *,
    atr: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    close = float(last_bar["close"])
    last_high = _last_swing(labeled, "high")
    last_low = _last_swing(labeled, "low")
    candidates: List[Dict[str, Any]] = []
    if last_high is not None:
        lvl = float(last_high["price"])
        up_m, _down_m = adaptive_break_mults(lvl, atr)
        if close >= lvl * up_m:
            etype, direction, ekey = _classify_break(bias=bias, break_side="high")
            candidates.append(
                {
                    "type": etype,
                    "direction": direction,
                    "event_key": ekey,
                    "event_key_label": event_key_zh(ekey),
                    "buffer_mult": round(up_m, 6),
                    "level": _round_px(lvl),
                    "level_date": last_high.get("date"),
                    "level_index": last_high.get("index"),
                    "bar_date": last_bar.get("date"),
                    "bar_index": last_bar.get("index"),
                    "close": _round_px(close),
                    "excess_pct": round((close / lvl - 1.0) * 100.0, 3),
                    "structure_bias": bias,
                    "leg_start_index": _leg_start_index(labeled, "bullish"),
                }
            )
    if last_low is not None:
        lvl = float(last_low["price"])
        _up_m, down_m = adaptive_break_mults(lvl, atr)
        if close <= lvl * down_m:
            etype, direction, ekey = _classify_break(bias=bias, break_side="low")
            candidates.append(
                {
                    "type": etype,
                    "direction": direction,
                    "event_key": ekey,
                    "event_key_label": event_key_zh(ekey),
                    "buffer_mult": round(down_m, 6),
                    "level": _round_px(lvl),
                    "level_date": last_low.get("date"),
                    "level_index": last_low.get("index"),
                    "bar_date": last_bar.get("date"),
                    "bar_index": last_bar.get("index"),
                    "close": _round_px(close),
                    "excess_pct": round((close / lvl - 1.0) * 100.0, 3),
                    "structure_bias": bias,
                    "leg_start_index": _leg_start_index(labeled, "bearish"),
                }
            )
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    return max(candidates, key=lambda c: abs(float(c.get("excess_pct") or 0)))
