"""结构资金四条思路的纯规则。

不读库。生成器把行情、事件和板块信号收成行，再交给这里筛选、降级和截断。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

IDEA_ROTATION = "rotation_repair"
IDEA_TURN = "structure_turn"
IDEA_PULLBACK = "trend_pullback"
IDEA_WEEKLY = "weekly_hold"

IDEA_NAMES = {
    IDEA_ROTATION: "轮动修复",
    IDEA_TURN: "结构转折",
    IDEA_PULLBACK: "主升回踩",
    IDEA_WEEKLY: "周线承接",
}

SHORT_IDEAS = frozenset({IDEA_ROTATION, IDEA_TURN})
MEDIUM_IDEAS = frozenset({IDEA_PULLBACK, IDEA_WEEKLY})

BULL_EVENT_KEYS = frozenset({"choch_bullish", "bos_bullish"})
BEAR_EVENT_KEYS = frozenset({"choch_bearish", "bos_bearish"})
BLOCKED_FLOW_KEYS = frozenset({"ebb_exit", "bleeding"})

TOP_EXECUTABLE = 8
TOP_WATCH = 8
RS_REPAIR_MIN = 50
RS_PULLBACK_MIN = 80
VOL_BREAKOUT_MIN = 1.5
VOL_HEAVY_MAX = 1.5
VOL_SHRINK_MAX = 1.0
ROOM_MIN = 0.05
SAMPLE_MIN = 10
SAMPLE_MAX = 20
STOP_DISTANCE_MAX = 0.08
REWARD_RISK_MIN = 1.5
WEEKLY_MAX_WEEKS = 8
WEEKLY_LEVEL_BUFFER = 0.99
FLOW_OUT_RATIO = 0.10
ROLE_BOARD_CAP = 30
# 主升确认 > 改善承接 > 左侧潜伏。改善承接即建议里的「改善竞价」。
BOARD_SIGNAL_RANK = {"main_uptrend": 0, "improve_bid": 1, "left_ambush": 2}


def factor_on(series: Optional[Sequence[Tuple[str, float]]], day: str) -> Optional[float]:
    """按日期升序的因子序列，取 day 当日或之前最近的一个（与 apply_qfq_to_bars 的前向填充一致）。"""
    day = str(day or "")[:10]
    if not day:
        return None
    found: Optional[float] = None
    for d, f in series or []:
        if str(d)[:10] <= day:
            found = f
        else:
            break
    return found


def price_scale(series: Optional[Sequence[Tuple[str, float]]], from_day: str, to_day: str) -> float:
    """from_day 的未复权价换到 to_day 未复权口径的乘数：f_from / f_to。缺因子按 1 处理。"""
    f_from = factor_on(series, from_day)
    f_to = factor_on(series, to_day)
    try:
        if f_from and f_to and float(f_from) > 0 and float(f_to) > 0:
            return float(f_from) / float(f_to)
    except (TypeError, ValueError):
        pass
    return 1.0


def rebase(value: Any, scale: float) -> Optional[float]:
    """价格乘口径系数；成交量请传 1/scale。"""
    if value is None:
        return None
    try:
        return round(float(value) * float(scale), 4)
    except (TypeError, ValueError):
        return None


def price_in_band(close: Any, low: Any, high: Any) -> bool:
    try:
        px = float(close)
        lo = float(low)
        hi = float(high)
    except (TypeError, ValueError):
        return False
    if lo > hi:
        lo, hi = hi, lo
    return lo <= px <= hi


def zone_from_levels(
    close: Any,
    ob_dir: Any,
    ob_low: Any,
    ob_high: Any,
    fvg_dir: Any,
    fvg_low: Any,
    fvg_high: Any,
    path_low: Any = None,
) -> Optional[Dict[str, Any]]:
    """看涨订单块优先，其次看涨未回补缺口。"""
    zone, _miss = pick_bull_zone(
        close, ob_dir, ob_low, ob_high, fvg_dir, fvg_low, fvg_high, path_low=path_low
    )
    return zone


def pick_bull_zone(
    close: Any,
    ob_dir: Any,
    ob_low: Any,
    ob_high: Any,
    fvg_dir: Any,
    fvg_low: Any,
    fvg_high: Any,
    path_low: Any = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """看涨订单块优先，其次看涨缺口。

    现价仍在带内，但事件日到截至日的最低价已跌破下沿时，这条带不再当买区。
    返回 (zone, miss)。miss 为 zone_pierced 表示曾有带被打穿；没有可用带时 miss 为 None。
    """
    saw_pierce = False
    for direction, low, high, source in (
        (ob_dir, ob_low, ob_high, "smc_ob"),
        (fvg_dir, fvg_low, fvg_high, "smc_fvg"),
    ):
        if str(direction or "") != "bullish" or not price_in_band(close, low, high):
            continue
        lo, hi = _ordered(low, high)
        if _pierced(path_low, lo):
            saw_pierce = True
            continue
        return {"low": lo, "high": hi, "source": source, "stop": round(lo * 0.99, 4)}, None
    if saw_pierce:
        return None, "zone_pierced"
    return None, None


def _pierced(path_low: Any, zone_low: float) -> bool:
    try:
        return path_low is not None and float(path_low) < float(zone_low)
    except (TypeError, ValueError):
        return False


def _ordered(low: Any, high: Any) -> Tuple[float, float]:
    lo = float(low)
    hi = float(high)
    if lo > hi:
        lo, hi = hi, lo
    return round(lo, 4), round(hi, 4)


def rs_gate(idea_key: str, rating: Any) -> str:
    """keep / drop / watch_only。"""
    if idea_key == IDEA_ROTATION:
        if rating is None:
            return "keep"
        try:
            return "drop" if float(rating) < RS_REPAIR_MIN else "keep"
        except (TypeError, ValueError):
            return "keep"
    if idea_key == IDEA_PULLBACK:
        if rating is None:
            return "watch_only"
        try:
            return "keep" if float(rating) >= RS_PULLBACK_MIN else "drop"
        except (TypeError, ValueError):
            return "watch_only"
    return "keep"


def _watch(action: str, reasons: List[str], reason: str) -> str:
    reasons.append(reason)
    return "watch" if action == "buy" else action


def _positive_numbers(values: Optional[Sequence[Any]]) -> List[float]:
    found: List[float] = []
    for value in values or []:
        try:
            num = float(value)
        except (TypeError, ValueError):
            continue
        if num > 0:
            found.append(num)
    return found


def assess_volume(
    idea_key: str,
    row: Dict[str, Any],
) -> Dict[str, Any]:
    """量能。事件当天沿用截至日量比。事件发生在 1–5 个交易日前时，先看事件日量比。

    数据不够时 status=uncovered，不因此降级。
    """
    mode = _volume_mode(idea_key, row)
    ratio = _volume_ratio(row.get("asof_volume"), row.get("prior_volumes"))
    base = {"ratio": ratio, "event_ratio": None, "mode": mode, "note": ""}
    offset = row.get("event_offset")
    if mode in ("quiet", "heavy") and isinstance(offset, int) and 1 <= offset <= 5:
        return _assess_aged_volume(row, base)
    if ratio is None or mode is None:
        return {**base, "status": "uncovered", "reason": None}
    if mode == "quiet":
        if ratio < VOL_BREAKOUT_MIN:
            return {**base, "status": "downgrade", "reason": "volume_quiet"}
        return {**base, "status": "pass", "reason": None}
    if mode == "chase":
        if ratio > VOL_HEAVY_MAX:
            return {**base, "status": "downgrade", "reason": "volume_chase"}
        return {**base, "status": "pass", "reason": None}
    if ratio <= VOL_HEAVY_MAX:
        return {**base, "status": "pass", "reason": None}
    return _heavy_candle(row, base)


def _assess_aged_volume(row: Dict[str, Any], base: Dict[str, Any]) -> Dict[str, Any]:
    """事件日要有放量确认；截至日缩量回踩不降级，放量收阴才降级。"""
    event_ratio = _volume_ratio(row.get("event_volume"), row.get("event_prior_volumes"))
    payload = {**base, "event_ratio": event_ratio}
    if event_ratio is not None and event_ratio < VOL_BREAKOUT_MIN:
        return {**payload, "status": "downgrade", "reason": "volume_quiet"}
    ratio = payload.get("ratio")
    if event_ratio is None and ratio is None:
        return {**payload, "status": "uncovered", "reason": None}
    if ratio is None:
        return {**payload, "status": "pass", "reason": None}
    if ratio <= VOL_SHRINK_MAX:
        return {**payload, "status": "pass", "reason": None, "note": "缩量回踩"}
    if ratio > VOL_HEAVY_MAX:
        return _heavy_candle(row, payload)
    return {**payload, "status": "pass", "reason": None}


def _heavy_candle(row: Dict[str, Any], payload: Dict[str, Any]) -> Dict[str, Any]:
    opened = _open_close(row)
    if opened is None:
        return {**payload, "status": "downgrade", "reason": "volume_heavy"}
    _open_px, close_px = opened
    if close_px < _open_px:
        return {**payload, "status": "downgrade", "reason": "volume_heavy"}
    return {**payload, "status": "pass", "reason": None, "note": "放量转强"}


def assess_space(row: Dict[str, Any]) -> Dict[str, Any]:
    """此前最多 20 日最高价到未复权收盘的空间。不含截至日当天。"""
    window = list(row.get("prior_highs") or [])[-SAMPLE_MAX:]
    highs = _positive_numbers(window)
    if len(highs) < SAMPLE_MIN:
        return {"room": None, "prior_high": None, "status": "uncovered", "reason": None}
    prior_high = max(highs)
    try:
        close = float(row.get("raw_close"))
    except (TypeError, ValueError):
        return {"room": None, "prior_high": round(prior_high, 4), "status": "uncovered", "reason": None}
    if close <= 0:
        return {"room": None, "prior_high": round(prior_high, 4), "status": "uncovered", "reason": None}
    room = (prior_high - close) / close
    payload = {"room": round(room, 6), "prior_high": round(prior_high, 4)}
    if room <= 0 or room >= ROOM_MIN:
        return {**payload, "status": "pass", "reason": None}
    return {**payload, "status": "downgrade", "reason": "room_tight"}


def assess_payoff(row: Dict[str, Any], zone: Optional[Dict[str, Any]], space: Dict[str, Any]) -> Dict[str, Any]:
    """止损距离 = (收盘 − 失效位) / 收盘。超过 8% 降为观察。

    上方空间有度量且大于 0 时，空间 / 止损距离小于 1.5 也降为观察。
    空间未覆盖，或收盘已不低于前高（空间打开），只检查止损距离。
    """
    dist = _stop_distance(row, zone)
    payload: Dict[str, Any] = {
        "distance": None if dist is None else round(dist, 6),
        "reward_risk": None,
        "reasons": [],
    }
    if dist is None or dist <= 0:
        return {**payload, "status": "uncovered"}
    reasons: List[str] = []
    if dist > STOP_DISTANCE_MAX:
        reasons.append("stop_too_wide")
    room = space.get("room") if isinstance(space, dict) else None
    room_status = str((space or {}).get("status") or "")
    if room_status == "uncovered" or room is None or _num(room) is None or float(room) <= 0:
        return {**payload, "reasons": reasons, "status": "downgrade" if reasons else "pass"}
    reward_risk = float(room) / dist
    payload["reward_risk"] = round(reward_risk, 4)
    if reward_risk < REWARD_RISK_MIN:
        reasons.append("reward_risk_short")
    return {**payload, "reasons": reasons, "status": "downgrade" if reasons else "pass"}


def _stop_distance(row: Dict[str, Any], zone: Optional[Dict[str, Any]]) -> Optional[float]:
    stop = (zone or {}).get("stop") if isinstance(zone, dict) else None
    close = row.get("raw_close")
    if close is None:
        close = row.get("compare_close")
    try:
        px = float(close)
        invalid = float(stop)
    except (TypeError, ValueError):
        return None
    if px <= 0 or invalid <= 0:
        return None
    return (px - invalid) / px


def _num(value: Any) -> Optional[float]:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _volume_mode(idea_key: str, row: Dict[str, Any]) -> Optional[str]:
    if idea_key == IDEA_TURN:
        return "quiet"
    if idea_key in (IDEA_PULLBACK, IDEA_WEEKLY):
        return "heavy"
    if idea_key == IDEA_ROTATION:
        if str(row.get("event_key") or "") in BULL_EVENT_KEYS:
            return "quiet"
        return "chase"
    return None


def _volume_ratio(asof_volume: Any, prior_volumes: Any) -> Optional[float]:
    try:
        current = float(asof_volume)
    except (TypeError, ValueError):
        return None
    if current <= 0:
        return None
    sample = _positive_numbers(list(prior_volumes or [])[-SAMPLE_MAX:])
    if len(sample) < SAMPLE_MIN:
        return None
    return round(current / (sum(sample) / len(sample)), 4)


def _open_close(row: Dict[str, Any]) -> Optional[Tuple[float, float]]:
    try:
        open_px = float(row.get("open"))
        close_px = float(row.get("raw_close"))
    except (TypeError, ValueError):
        return None
    if open_px <= 0 or close_px <= 0:
        return None
    return open_px, close_px


def screen_row(idea_key: str, row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """返回带初步 action 的行。不符合思路则 None。"""
    gate = rs_gate(idea_key, row.get("rs_rating"))
    if gate == "drop":
        return None
    reasons: List[str] = []
    action = "buy"
    if gate == "watch_only":
        action = "watch"
        reasons.append("rs_missing")

    signal_key = str(row.get("signal_key") or "")
    event_key = str(row.get("event_key") or "")
    role = str(row.get("role") or "")
    close = row.get("compare_close")

    if idea_key == IDEA_ROTATION:
        if signal_key not in ("improve_bid", "left_ambush"):
            return None
        qualified = role in ("leader", "mid") or event_key in BULL_EVENT_KEYS
        if not qualified:
            return None
        if signal_key == "left_ambush":
            action = "watch"
            reasons.append("left_ambush")
        zone, miss = pick_bull_zone(
            close,
            row.get("ob_dir"),
            row.get("ob_low"),
            row.get("ob_high"),
            row.get("fvg_dir"),
            row.get("fvg_low"),
            row.get("fvg_high"),
            path_low=row.get("path_low"),
        )
        if zone is None:
            action = _watch(action, reasons, miss or "away_from_zone")
    elif idea_key == IDEA_TURN:
        if event_key != "choch_bullish":
            return None
        if signal_key in BLOCKED_FLOW_KEYS:
            return None
        # 当日 CHOCH 的收盘天然站上突破位，不再用这一条当门槛。
        # 只查事件日之后、最近 2 个交易日的收盘有没有跌回去。
        if closes_fell_back(row.get("level"), row.get("post_event_closes")):
            return None
        level = row.get("level")
        zone, _miss = pick_bull_zone(
            close,
            row.get("ob_dir"),
            row.get("ob_low"),
            row.get("ob_high"),
            row.get("fvg_dir"),
            row.get("fvg_low"),
            row.get("fvg_high"),
            path_low=row.get("path_low"),
        )
        if zone is None and level is not None:
            try:
                lv = float(level)
                zone = {
                    "low": round(lv, 4),
                    "high": round(float(close), 4),
                    "source": "smc_level",
                    "stop": round(lv * 0.99, 4),
                }
            except (TypeError, ValueError):
                zone = None
    elif idea_key == IDEA_PULLBACK:
        if signal_key != "main_uptrend":
            return None
        if event_key not in BULL_EVENT_KEYS:
            return None
        zone, miss = pick_bull_zone(
            close,
            row.get("ob_dir"),
            row.get("ob_low"),
            row.get("ob_high"),
            row.get("fvg_dir"),
            row.get("fvg_low"),
            row.get("fvg_high"),
            path_low=row.get("path_low"),
        )
        if zone is None:
            action = _watch(action, reasons, miss or "away_from_zone")
    elif idea_key == IDEA_WEEKLY:
        weekly_key = str(row.get("weekly_event_key") or "")
        if weekly_key not in BULL_EVENT_KEYS:
            return None
        if signal_key in BLOCKED_FLOW_KEYS:
            return None
        if weekly_level_lost(row):
            return None
        # 周线区间优先，其次最近日线事件区间，最后近 5 日看涨事件区间。
        zone = None
        pierced = False
        for prefix, path_low in (
            ("weekly_", row.get("weekly_path_low")),
            ("daily_", row.get("path_low")),
            ("", row.get("path_low")),
        ):
            zone, miss = pick_bull_zone(
                close,
                row.get(f"{prefix}ob_dir"),
                row.get(f"{prefix}ob_low"),
                row.get(f"{prefix}ob_high"),
                row.get(f"{prefix}fvg_dir"),
                row.get(f"{prefix}fvg_low"),
                row.get(f"{prefix}fvg_high"),
                path_low=path_low,
            )
            if zone is not None:
                break
            pierced = pierced or miss == "zone_pierced"
        if zone is None:
            action = _watch(action, reasons, "zone_pierced" if pierced else "away_from_zone")
        if row.get("daily_bearish"):
            action = _watch(action, reasons, "stock_smc_bear")
        if weekly_event_stale(row):
            action = _watch(action, reasons, "weekly_stale")
    else:
        return None

    if row.get("is_limit_up"):
        action = _watch(action, reasons, "limit_up")

    volume = assess_volume(idea_key, row)
    space = assess_space(row)
    payoff = assess_payoff(row, zone, space)
    for reason in (volume.get("reason"), space.get("reason"), *(payoff.get("reasons") or [])):
        if reason:
            action = _watch(action, reasons, str(reason))

    return {
        "action": action,
        "reasons": reasons,
        "zone": zone,
        "weekly_bear": bool(row.get("weekly_bear")),
        "volume": volume,
        "space": space,
        "payoff": payoff,
    }


def apply_environment(
    idea_key: str,
    action: str,
    decision: Dict[str, Any],
    *,
    weekly_bear: bool = False,
) -> Tuple[str, List[str], Optional[str]]:
    """环境层降级。短线两条在「仅短线」时保留买入，中线两条改为观察。"""
    reasons = [str(r) for r in (decision.get("reasons") or []) if r]
    position: Optional[str] = None
    if decision.get("downgrade") and action == "buy":
        action = "watch"
    if decision.get("short_only"):
        if idea_key in MEDIUM_IDEAS and action == "buy":
            action = "watch"
            reasons.append("midlong_avoid_medium")
        elif idea_key in SHORT_IDEAS and action == "buy":
            position = "仅短线"
    if weekly_bear and idea_key == IDEA_TURN and action == "buy":
        position = "仅短线"
    return action, reasons, position


def cap_idea_items(items: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    ordered = sorted(items, key=_sort_key)
    buys = [row for row in ordered if row.get("action") == "buy"][:TOP_EXECUTABLE]
    watches = [row for row in ordered if row.get("action") != "buy"][:TOP_WATCH]
    return buys + watches


def _sort_key(row: Dict[str, Any]) -> tuple:
    """可执行优先。同一立场里，资金分在 RS 之前：板块资金名次，再看个股主力净流入。

    近端看涨扫单（结构转折/主升回踩软加分）排在资金名次之后、个股净流入之前。
    """
    rating = row.get("rs_rating")
    try:
        rs_missing = rating is None
        rs_val = -float(rating) if rating is not None else 0.0
    except (TypeError, ValueError):
        rs_missing = True
        rs_val = 0.0
    rank = row.get("board_flow_rank")
    try:
        rank_missing = rank is None
        rank_val = int(rank) if rank is not None else 0
    except (TypeError, ValueError):
        rank_missing = True
        rank_val = 0
    net = row.get("stock_net")
    try:
        net_missing = net is None
        net_val = -float(net) if net is not None else 0.0
    except (TypeError, ValueError):
        net_missing = True
        net_val = 0.0
    role = {"leader": 0, "mid": 1}.get(str(row.get("role") or ""), 2)
    # 0=有扫单加分，1=无；仅当 item 显式标记 sweep_rank_boost 时生效
    sweep_rank = 0 if row.get("sweep_rank_boost") else 1
    return (
        0 if row.get("action") == "buy" else 1,
        rank_missing,
        rank_val,
        sweep_rank,
        net_missing,
        net_val,
        rs_missing,
        rs_val,
        role,
        str(row.get("code") or ""),
    )


def closes_fell_back(level: Any, closes: Any) -> bool:
    """事件日之后的收盘（最多看最近 2 个）有没有跌回突破位。没有后续收盘则不算跌回。"""
    try:
        lv = float(level)
    except (TypeError, ValueError):
        return False
    recent = list(closes or [])[-2:]
    for px in recent:
        try:
            if float(px) < lv:
                return True
        except (TypeError, ValueError):
            continue
    return False


def weekly_level_lost(row: Dict[str, Any]) -> bool:
    """截至日收盘跌破周线突破位 × 0.99 则这条周线承接剔除。"""
    try:
        close = float(row.get("compare_close"))
        level = float(row.get("weekly_level"))
    except (TypeError, ValueError):
        return False
    if level <= 0:
        return False
    return close < level * WEEKLY_LEVEL_BUFFER


def weekly_event_stale(row: Dict[str, Any]) -> bool:
    """周线事件超过 8 周则降为观察。刚好 8 周仍保留。"""
    age = _num(row.get("weekly_age_weeks"))
    return age is not None and age > WEEKLY_MAX_WEEKS


def select_holding_bull(
    events: Sequence[Dict[str, Any]],
    keys: Optional[Sequence[str]] = None,
) -> Optional[Dict[str, Any]]:
    """近窗内按日期往后看。看跌 CHOCH/BOS 发生在看涨事件之后，看涨事件失效。"""
    wanted = frozenset(keys) if keys is not None else BULL_EVENT_KEYS
    ordered = sorted(events or [], key=lambda item: str((item or {}).get("trade_date") or ""))
    latest: Optional[Dict[str, Any]] = None
    for event in ordered:
        if not isinstance(event, dict):
            continue
        key = str(event.get("event_key") or "")
        day = str(event.get("trade_date") or "")[:10]
        if key in wanted:
            latest = event
        elif key in BEAR_EVENT_KEYS and latest is not None:
            bull_day = str(latest.get("trade_date") or "")[:10]
            if day > bull_day:
                latest = None
    return latest


def select_candidate_boards(
    by_board: Dict[str, Dict[str, Any]],
    keys: set,
    limit: int = ROLE_BOARD_CAP,
) -> List[str]:
    """先按信号优先级，再按当日主力净流入从高到低，取前 limit 个板块。"""
    found: List[Tuple[str, int, bool, float]] = []
    for code, item in (by_board or {}).items():
        key = str((item or {}).get("signal_key") or "")
        if key not in keys:
            continue
        net = _num((item or {}).get("main_net_inflow"))
        found.append((str(code), BOARD_SIGNAL_RANK.get(key, 9), net is None, -(net or 0.0)))
    found.sort(key=lambda row: (row[1], row[2], row[3], row[0]))
    return [row[0] for row in found[: max(0, int(limit))]]


def board_inflow_ranks(by_board: Dict[str, Dict[str, Any]]) -> Dict[str, int]:
    """当日主力净流入名次，1 为最高。没有净流入的板块不参与排名。"""
    scored: List[Tuple[str, float]] = []
    for code, item in (by_board or {}).items():
        net = _num((item or {}).get("main_net_inflow"))
        if net is None:
            continue
        scored.append((str(code), net))
    scored.sort(key=lambda row: (-row[1], row[0]))
    return {code: index + 1 for index, (code, _net) in enumerate(scored)}


def refine_stock_flow(reasons: Sequence[Any], net: Any, amount: Any) -> List[str]:
    """结构资金里，大幅净流出才降级：流出额占成交额超过 10%。

    成交额缺失时，沿用环境层「净流入为负就降级」。小额净流出不再降级。
    """
    kept = [str(reason) for reason in reasons if reason and str(reason) != "stock_flow_out"]
    had_out = any(str(reason) == "stock_flow_out" for reason in reasons or [])
    net_val = _num(net)
    amt = _num(amount)
    if net_val is not None and net_val < 0 and amt is not None and amt > 0:
        if abs(net_val) / amt > FLOW_OUT_RATIO:
            kept.append("stock_flow_heavy")
        return kept
    if had_out:
        kept.append("stock_flow_out")
    return kept


def event_trading_offset(asof: str, event_date: str, bar_dates: Sequence[str]) -> Optional[int]:
    """事件日到截至日相隔几个交易日。0 表示事件就在截至日。超过 5 日或日期不在 K 线里返回 None。"""
    asof = str(asof or "")[:10]
    event_date = str(event_date or "")[:10]
    if not asof or not event_date or event_date > asof:
        return None
    if event_date == asof:
        return 0
    days = sorted({str(day)[:10] for day in bar_dates if str(day or "")[:10] and str(day)[:10] <= asof})
    if event_date not in days:
        return None
    gap = len([day for day in days if event_date < day <= asof])
    if 1 <= gap <= 5:
        return gap
    return None


def age_in_weeks(event_day: Any, asof: Any) -> Optional[float]:
    """两个日期相差的周数。事件日晚于截至日时返回 None。"""
    from datetime import date

    try:
        start = date.fromisoformat(str(event_day)[:10])
        end = date.fromisoformat(str(asof)[:10])
    except (TypeError, ValueError):
        return None
    if end < start:
        return None
    return round((end - start).days / 7, 4)
