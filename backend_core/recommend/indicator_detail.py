"""推荐条目的推导明细。

每一行都保留英文键，并给出中文说明、当时的数值和判定参数。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

EVENT_ZH = {
    "choch_bullish": "看涨性质转换（CHOCH）",
    "choch_bearish": "看跌性质转换（CHOCH）",
    "bos_bullish": "看涨结构突破（BOS）",
    "bos_bearish": "看跌结构跌破（BOS）",
    "structure_shift_unconfirmed": "结构转换未确认",
}

FLOW_ZH = {
    "main_uptrend": "主升确认",
    "reversal_alert": "反转预警",
    "weak_inflow": "弱势流入",
    "ebb_exit": "退潮离场",
    "left_ambush": "左侧潜伏",
    "bleeding": "持续失血",
    "improve_bid": "改善承接",
    "improve_hollow": "改善中空",
}

REASON_ZH = {
    "rs_missing": "相对强度评级缺失，只列入观察",
    "left_ambush": "落后但资金回流，轨迹未进入改善前只观察",
    "away_from_zone": "现价不在看涨订单块或未回补缺口内",
    "limit_up": "涨停，不作为可执行",
    "stock_smc_bear": "个股当日结构事件看跌",
    "board_gate_avoid": "板块短线闸门为回避，买入改为观察",
    "board_gate_watch": "板块短线闸门为观望，买入改为观察",
    "flow_rotation_risk": "行业资金×轮动交叉信号为风险",
    "style_index_bear": "对应风格指数立场走弱",
    "style_smc_bear": "对应风格指数当日结构看跌",
    "below_bull_ob": "收盘跌破看涨订单块下沿",
    "stock_flow_out": "个股主力净流入为负",
    "midlong_avoid_medium": "中长线闸门回避，中线思路改为观察",
    "late_upper_shadow": "尾盘长上影，降为观察",
    "late_false_break": "尾盘假突破，降为观察",
    "out_of_weekly_pool": "不在周观察池内",
    "market_bear": "大盘立场走弱",
    "board_weak": "板块短窗斜率过弱",
    "e_slope_floor": "环境乘数触及地板",
    "theme_board_cap": "同一主题板块名额已满",
    "volume_quiet": "事件日或截至日量能未放大到 1.5 倍均量",
    "volume_heavy": "截至日放量且收盘低于开盘",
    "volume_chase": "没有结构事件却放量，视为追高",
    "room_tight": "现价距离此前 20 日高点不足 5%",
    "stop_too_wide": "止损太宽",
    "reward_risk_short": "盈亏比不足",
    "weekly_stale": "周线事件已超过 8 周",
    "zone_pierced": "事件日以来最低价已打穿买区下沿",
    "stock_flow_heavy": "个股主力净流出占成交额超过 10%",
    "csb_lps_below_ob": "回踩收盘未守住看涨订单块",
}

ZONE_ZH = {
    "smc_ob": "看涨订单块（OB）",
    "smc_fvg": "看涨未回补缺口（FVG）",
    "smc_level": "突破位到收盘的价带",
    "smc_swing": "被突破摆动高点下方",
}

STANCE_ZH = {"bull": "走强", "bear": "走弱", "neutral": "中性"}

RS_PARAM = {
    "rotation_repair": "有值时低于 50 剔除；缺失仍保留",
    "trend_pullback": "可执行要求 ≥ 80；缺失只观察；有值且低于 80 剔除",
    "structure_turn": "这条思路不用 RS 做门槛",
    "weekly_hold": "这条思路不用 RS 做门槛",
}


def _px(value: Any) -> Optional[str]:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    text = f"{num:.4f}".rstrip("0").rstrip(".")
    return text


def _money(value: Any) -> Optional[str]:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    sign = "-" if num < 0 else ""
    abs_num = abs(num)
    if abs_num >= 1e8:
        return f"{sign}{abs_num / 1e8:.2f} 亿元"
    if abs_num >= 1e4:
        return f"{sign}{abs_num / 1e4:.2f} 万元"
    return f"{sign}{abs_num:.0f} 元"


def _yn(value: Any) -> str:
    return "是" if bool(value) else "否"


def _row(en: str, zh: str, value: Any, param: str = "", group: str = "") -> Optional[Dict[str, str]]:
    if value is None or value == "":
        return None
    return {
        "group": group,
        "en": en,
        "zh": zh,
        "value": str(value),
        "param": param or "",
    }


def _add(rows: List[Dict[str, str]], en: str, zh: str, value: Any, param: str = "", group: str = "") -> None:
    item = _row(en, zh, value, param, group)
    if item:
        rows.append(item)


def build_structure_indicators(
    row: Dict[str, Any],
    decision: Dict[str, Any],
    zone: Dict[str, Any],
    reasons: List[str],
    *,
    action: str,
    position: str,
) -> List[Dict[str, str]]:
    """结构资金一条清单的推导明细。"""
    evidence = decision.get("evidence") if isinstance(decision.get("evidence"), dict) else {}
    idea_key = str(row.get("idea_key") or "")
    rows: List[Dict[str, str]] = []
    _add(rows, "idea", "思路", row.get("idea_name") or idea_key, idea_key, "思路")

    signal_key = str(row.get("signal_key") or evidence.get("signal_key") or "")
    signal_zh = FLOW_ZH.get(signal_key, row.get("signal_label") or "")
    _add(
        rows,
        signal_key or "flow_signal",
        signal_zh or "行业资金×相对轮动",
        signal_key or row.get("signal_label"),
        " ".join(
            bit
            for bit in (
                str(row.get("signal_label") or ""),
                f"级别 {evidence.get('signal_level')}" if evidence.get("signal_level") else "",
            )
            if bit
        ),
        "行业",
    )
    _add(rows, "role", "板块角色", row.get("role_label") or row.get("role"), str(row.get("role") or ""), "行业")
    _add(
        rows,
        "RS Rating",
        "相对强度评级",
        row.get("rs_rating") if row.get("rs_rating") is not None else "缺失",
        RS_PARAM.get(idea_key, ""),
        "强度",
    )

    event_key = str(row.get("event_key") or "")
    _add(
        rows,
        event_key or "event_key",
        EVENT_ZH.get(event_key, "结构事件"),
        event_key or "无",
        f"事件日 {row.get('event_date')}" if row.get("event_date") else "",
        "结构",
    )
    _add(rows, "level", "被突破或跌破的摆动位", _px(row.get("level")), "结构转折只查事件日之后最近 2 日收盘有没有跌回该价位", "结构")
    _add(rows, "compare_close", "对照收盘（截至日未复权）", _px(row.get("compare_close")), "结构价位、买区、失效位已按复权因子换算到截至日口径", "结构")
    quote = row.get("quote") if isinstance(row.get("quote"), dict) else {}
    _add(rows, "close", "未复权收盘", _px(quote.get("close") if quote.get("close") is not None else row.get("raw_close")), "", "结构")
    _add(
        rows,
        "OB",
        "订单块",
        _band(row.get("ob_dir"), row.get("ob_low"), row.get("ob_high")),
        "看涨订单块内才作为买区；方向 bullish 为看涨",
        "结构",
    )
    _add(
        rows,
        "FVG",
        "公允价值缺口",
        _band(row.get("fvg_dir"), row.get("fvg_low"), row.get("fvg_high")),
        "没有看涨订单块时，才用看涨未回补缺口",
        "结构",
    )
    source = str((zone or {}).get("source") or "")
    if zone and zone.get("low") is not None:
        _add(
            rows,
            source or "buy_zone",
            ZONE_ZH.get(source, "买区"),
            f"{_px(zone.get('low'))} ~ {_px(zone.get('high'))}",
            ZONE_ZH.get(source, source),
            "价位",
        )
    if zone and zone.get("stop") is not None:
        _add(rows, "stop", "失效位", _px(zone.get("stop")), "订单块或缺口下沿 × 0.99；结构转折不在带内时用突破位 × 0.99", "价位")
    _add(rows, "limit_up", "涨停", _yn(row.get("is_limit_up")), "涨停改为观察", "价位")
    _add_volume_space(rows, row)

    weekly_key = str(row.get("weekly_event_key") or "")
    _add(
        rows,
        weekly_key or "weekly_event",
        "周线事件 " + (EVENT_ZH.get(weekly_key, "") if weekly_key else "无"),
        weekly_key or "无",
        "周线看跌 " + _yn(row.get("weekly_bear")),
        "周期",
    )
    if row.get("daily_bearish") is not None:
        _add(rows, "daily_bearish", "当日日线结构看跌", _yn(row.get("daily_bearish")), "周线承接遇到当日看跌事件改为观察", "周期")

    style = evidence.get("style_index") if isinstance(evidence.get("style_index"), dict) else {}
    style_name = style.get("name") or style.get("ts_code")
    stance = str(evidence.get("style_stance") or "")
    _add(
        rows,
        style.get("ts_code") or "style_index",
        "风格指数",
        style_name,
        STANCE_ZH.get(stance, stance),
        "环境",
    )
    _add(rows, "style_smc_bear", "风格指数结构看跌", _yn(evidence.get("style_smc_bear")), "", "环境")
    _add(rows, "gate_short", "短线闸门", evidence.get("gate_short") or "未覆盖", "回避或观望会把买入改为观察", "环境")
    _add(rows, "gate_mid", "中长线闸门", evidence.get("gate_mid") or "未覆盖", "中长线回避且短线可配时，中线思路改为观察，短线思路标仅短线", "环境")
    _add(rows, "stock_smc_bear", "个股结构看跌", _yn(evidence.get("stock_smc_bear")), "", "环境")
    _add(rows, "below_bull_ob", "收盘在看涨订单块下方", _yn(evidence.get("below_bull_ob")), "", "环境")
    flow_text = _money(evidence.get("stock_flow"))
    _add(
        rows,
        "main_net_inflow",
        "主力净流入",
        flow_text if flow_text is not None else ("流出" if evidence.get("stock_flow_out") else "未覆盖"),
        "净流出占截至日成交额超过 10% 记为 stock_flow_heavy，买入改为观察；成交额缺失时，净流入小于 0 仍降级",
        "环境",
    )
    _add(rows, "strategy_overlap", "同时有策略买点", _yn(row.get("strategy_overlap")), "两边都保留", "结论")
    _add(rows, action or "action", "立场", position or action, "", "结论")
    for reason in reasons:
        key = str(reason)
        _add(rows, key, REASON_ZH.get(key, "降级原因"), "触发", REASON_ZH.get(key, ""), "降级")
    return rows


def _judge(payload: Dict[str, Any], *, open_note: str = "") -> str:
    status = str(payload.get("status") or "uncovered")
    label = {"pass": "通过", "downgrade": "降级"}.get(status, "未覆盖")
    note = str(payload.get("note") or "")
    if status == "pass" and open_note:
        note = open_note
    if note and label != "未覆盖":
        return f"{label}（{note}）"
    return label


def _add_volume_space(rows: List[Dict[str, str]], row: Dict[str, Any]) -> None:
    volume = row.get("volume") if isinstance(row.get("volume"), dict) else {}
    space = row.get("space") if isinstance(row.get("space"), dict) else {}
    ratio = volume.get("ratio")
    _add(
        rows,
        "volume_ratio",
        "截至日量比",
        _px(ratio) if ratio is not None else "未覆盖",
        _volume_param(str(volume.get("mode") or "")),
        "量能",
    )
    _add(rows, "volume_judge", "量能判定", _judge(volume) if volume else "未覆盖", "", "量能")
    event_ratio = volume.get("event_ratio")
    if event_ratio is not None:
        _add(
            rows,
            "event_volume_ratio",
            "事件日量比",
            _px(event_ratio),
            "事件发生在 1–5 个交易日前时，事件日量比须 ≥ 1.5",
            "量能",
        )
    room = space.get("room")
    if room is None:
        room_text = "未覆盖"
        space_judge = _judge(space) if space else "未覆盖"
    else:
        room_text = f"{float(room) * 100:.2f}%"
        open_note = "空间打开" if float(room) <= 0 else ""
        space_judge = _judge(space, open_note=open_note)
    _add(
        rows,
        "room_ratio",
        "上方空间",
        room_text,
        "（此前 20 日最高价 − 未复权收盘）/ 未复权收盘；不含截至日。不足 5% 降级，刚好 5% 通过；收盘不低于前高为空间打开",
        "空间",
    )
    _add(rows, "space_judge", "空间判定", space_judge, "", "空间")
    if space.get("prior_high") is not None:
        _add(rows, "prior_high", "此前 20 日最高价", _px(space.get("prior_high")), "不含截至日当天", "空间")
    _add_payoff(rows, row)


def _add_payoff(rows: List[Dict[str, str]], row: Dict[str, Any]) -> None:
    payoff = row.get("payoff") if isinstance(row.get("payoff"), dict) else {}
    distance = payoff.get("distance")
    if distance is None:
        distance_text = "未覆盖"
    else:
        distance_text = f"{float(distance) * 100:.2f}%"
    _add(
        rows,
        "stop_distance",
        "止损距离",
        distance_text if payoff else "未覆盖",
        "（收盘 − 失效位）/ 收盘；超过 8% 降级，刚好 8% 通过。没有失效位为未覆盖",
        "盈亏",
    )
    reward = payoff.get("reward_risk")
    if reward is None:
        reward_text = "未覆盖"
    else:
        reward_text = f"{float(reward):.2f}"
    _add(
        rows,
        "reward_risk",
        "盈亏比",
        reward_text,
        "上方空间 / 止损距离；小于 1.5 降级，刚好 1.5 通过。上方空间未覆盖或已经打开时不计算",
        "盈亏",
    )
    _add(rows, "payoff_judge", "盈亏判定", _judge(payoff) if payoff else "未覆盖", "", "盈亏")
    if row.get("weekly_age_weeks") is not None:
        _add(
            rows,
            "weekly_age_weeks",
            "周线事件年龄",
            f"{float(row.get('weekly_age_weeks')):.1f} 周",
            "超过 8 周降为观察；截至日收盘跌破周线突破位 × 0.99 则剔除",
            "周期",
        )
    if row.get("board_flow_rank") is not None:
        _add(
            rows,
            "board_flow_rank",
            "板块资金名次",
            row.get("board_flow_rank"),
            "按当日行业主力净流入从高到低，1 为最高。排序时排在相对强度之前",
            "资金",
        )


def _volume_param(mode: str) -> str:
    if mode == "quiet":
        return "事件当天：截至日量比 ≥ 1.5 通过，刚好 1.5 通过，不看阴阳。事件在 1–5 日前：改看事件日量比 ≥ 1.5，截至日量比 ≤ 1.0 为缩量回踩；截至日量比 > 1.5 且收阴才降级"
    if mode == "heavy":
        return "事件当天：截至日量比 > 1.5 且收阴才降级。事件在 1–5 日前：事件日量比须 ≥ 1.5；截至日量比 ≤ 1.0 为缩量回踩，截至日量比 > 1.5 且收阴才降级"
    if mode == "chase":
        return "无结构事件的轮动修复：量比 > 1.5 不论阴阳都降级。不要求放量"
    return "有效成交量不足 10 天、或截至日无成交量时为未覆盖，不降级"


def _band(direction: Any, low: Any, high: Any) -> Optional[str]:
    lo = _px(low)
    hi = _px(high)
    if lo is None and hi is None:
        return None
    side = {"bullish": "看涨", "bearish": "看跌"}.get(str(direction or ""), str(direction or "方向未知"))
    return f"{side} {lo or '-'} ~ {hi or '-'}"


def build_strategy_indicators(item: Dict[str, Any]) -> List[Dict[str, str]]:
    """从已落库的策略买点条目整理明细，不重新算分。"""
    rows: List[Dict[str, str]] = []
    strategies = item.get("strategies") or []
    _add(rows, "primary_strategy", "主策略", item.get("primary_strategy"), "、".join(str(s) for s in strategies), "策略")
    if strategies:
        _add(rows, "strategies", "共振策略", "、".join(str(s) for s in strategies), "命中策略数 × 10 进入共振分", "策略")
    detail = item.get("score_detail") if isinstance(item.get("score_detail"), dict) else {}
    score_rows = (
        ("resonance", "共振分", detail.get("resonance_note")),
        ("quality", "质量分", detail.get("quality_note")),
        ("action_bonus", "立场加分", detail.get("action_note")),
        ("role_bonus", "角色加分", detail.get("role_note")),
        ("theme_bonus", "主题加分", detail.get("theme_note")),
        ("flow_bonus", "资金轮动加分", detail.get("flow_note")),
        ("S_base", "基础分", "共振 + 质量 + 立场 + 角色 + 主题 + 资金轮动"),
        ("S_sr", "筹码峰贴合", detail.get("s_sr_note")),
        ("E_slope", "环境乘数", detail.get("e_slope_note")),
    )
    key_map = {"S_base": "s_base", "S_sr": "s_sr", "E_slope": "e_slope"}
    for en, zh, param in score_rows:
        raw_key = key_map.get(en, en)
        if detail.get(raw_key) is None:
            continue
        _add(rows, en, zh, detail.get(raw_key), str(param or ""), "得分")
    if item.get("recommend_score") is not None:
        _add(rows, "S_total", "推荐分", item.get("recommend_score"), "max(0, (0.7×S_base + 0.3×S_sr) × E_slope)", "得分")

    evidence = item.get("evidence") if isinstance(item.get("evidence"), dict) else {}
    e_info = evidence.get("e_slope") if isinstance(evidence.get("e_slope"), dict) else {}
    _add(rows, "E_market", "大盘环境乘数", e_info.get("e_market"), "沪深300近20日斜率映射", "环境")
    _add(rows, "E_board", "板块环境乘数", e_info.get("e_board"), "与大盘取较小值", "环境")
    _add(rows, "board_slope_20", "板块20日斜率", e_info.get("board_slope_20"), f"地板 {e_info.get('floor')}" if e_info.get("floor") is not None else "", "环境")
    _add(rows, "floor_hit", "环境乘数触及地板", _yn(e_info.get("floor_hit")) if "floor_hit" in e_info else None, "", "环境")
    _add(rows, "regime", "场景", item.get("regime") or evidence.get("regime"), "", "环境")
    _add(rows, "market_stance", "大盘立场", STANCE_ZH.get(str(evidence.get("market_stance") or ""), evidence.get("market_stance")), "", "环境")

    board_env = item.get("board_env") if isinstance(item.get("board_env"), dict) else {}
    slopes = board_env.get("slopes") if isinstance(board_env.get("slopes"), dict) else {}
    for window, payload in slopes.items():
        slope = payload.get("sector_slope") if isinstance(payload, dict) else payload
        _add(rows, f"sector_slope_{window}", f"板块{window}日斜率", slope, "", "板块")
    fund = board_env.get("fund_flow") if isinstance(board_env.get("fund_flow"), dict) else {}
    _add(rows, "board_main_net_inflow", "行业主力净流入", _money(fund.get("main_net_inflow")), fund.get("trade_date") or "", "板块")

    ctx = evidence.get("context") if isinstance(evidence.get("context"), dict) else {}
    style = ctx.get("style_index") if isinstance(ctx.get("style_index"), dict) else {}
    _add(rows, style.get("ts_code") or "style_index", "风格指数", style.get("name") or style.get("ts_code"), STANCE_ZH.get(str(ctx.get("style_stance") or ""), str(ctx.get("style_stance") or "")), "环境")
    _add(rows, "gate_short", "短线闸门", ctx.get("gate_short"), "", "环境")
    _add(rows, "gate_mid", "中长线闸门", ctx.get("gate_mid"), "", "环境")
    signal_key = str(ctx.get("signal_key") or "")
    _add(rows, signal_key or "flow_signal", FLOW_ZH.get(signal_key, "行业资金×轮动"), signal_key or ctx.get("signal_label"), str(ctx.get("signal_label") or ""), "环境")
    if "stock_smc_bear" in ctx:
        _add(rows, "stock_smc_bear", "个股结构看跌", _yn(ctx.get("stock_smc_bear")), "", "环境")
    if "below_bull_ob" in ctx:
        _add(rows, "below_bull_ob", "收盘在看涨订单块下方", _yn(ctx.get("below_bull_ob")), "", "环境")
    flow_text = _money(ctx.get("stock_flow"))
    if flow_text is not None or "stock_flow_out" in ctx:
        _add(rows, "main_net_inflow", "主力净流入", flow_text or ("流出" if ctx.get("stock_flow_out") else "未流出"), "", "环境")

    quote = item.get("quote") if isinstance(item.get("quote"), dict) else {}
    _add(rows, "close", "收盘", _px(quote.get("close")), "", "价位")
    if quote.get("pct_chg") is not None:
        _add(rows, "pct_chg", "涨跌幅", f"{quote.get('pct_chg')}%", "", "价位")
    if quote.get("n_day_gain_pct") is not None:
        _add(rows, "n_day_gain", "近端涨幅", f"{quote.get('n_day_gain_pct')}%", "防追高用", "价位")
    _add(rows, "limit_up", "涨停", _yn(quote.get("is_limit_up")) if "is_limit_up" in quote else None, "", "价位")
    buy = item.get("buy_zone") if isinstance(item.get("buy_zone"), dict) else {}
    if buy:
        _add(rows, str(buy.get("source") or "buy_zone"), ZONE_ZH.get(str(buy.get("source") or ""), "买区"), _span(buy), ZONE_ZH.get(str(buy.get("source") or ""), ""), "价位")
    stop = item.get("stop_zone") if isinstance(item.get("stop_zone"), dict) else {}
    if stop:
        _add(rows, "stop", "止损", _px(stop.get("price") if stop.get("price") is not None else stop.get("low")), str(stop.get("source") or ""), "价位")
    take = item.get("take_profit")
    if isinstance(take, dict):
        _add(rows, "take_profit", "止盈", _span(take) or take.get("label"), "", "价位")
    elif take not in (None, ""):
        _add(rows, "take_profit", "止盈", take, "", "价位")
    _add(rows, "position_hint", "仓位提示", item.get("position_hint"), "", "结论")
    gms_st = evidence.get("gms_structure") if isinstance(evidence.get("gms_structure"), dict) else {}
    tag_zh = {
        "right_resonance": "右侧共振",
        "left_ob_hold": "看涨订单块承接",
        "weekly_hold": "周线承接",
        "weekly_bear": "周线看跌，右侧仅短线",
        "urt_bos": "趋势延续",
        "urt_choch": "结构转多",
        "csb_probe_ob": "订单块承接",
        "csb_breakout": "突破共振",
        "csb_swing_open": "摆动高点未破",
        "csb_lps_ob": "回踩订单块",
        "sbbr_turn": "箱体内结构转多",
        "sbbr_ob": "订单块与防守区重合",
        "sbbr_scale_out": "看跌结构先减仓",
        "sbbr_box_confirm": "结构确认箱体上沿",
    }.get(str(gms_st.get("tag") or ""))
    _add(rows, "gms_tag", "结构价位", tag_zh, EVENT_ZH.get(str(gms_st.get("recent_bull_key") or gms_st.get("weekly_event_key") or ""), ""), "结构")
    if gms_st.get("weekly_event_key"):
        _add(
            rows,
            "weekly_event_key",
            "周线结构",
            EVENT_ZH.get(str(gms_st.get("weekly_event_key")), gms_st.get("weekly_event_key")),
            "",
            "结构",
        )
    if gms_st.get("gms_left_same_direction"):
        _add(rows, "gms_left_same_direction", "与GMS左侧", "同向", "", "结构")
    for reason in item.get("constraint_reasons") or []:
        key = str(reason)
        _add(rows, key, REASON_ZH.get(key, "约束"), "触发", REASON_ZH.get(key, ""), "降级")
    return rows


def _span(zone: Dict[str, Any]) -> Optional[str]:
    low = _px(zone.get("low"))
    high = _px(zone.get("high"))
    price = _px(zone.get("price"))
    if low and high:
        return f"{low} ~ {high}"
    return price or low or high
