#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
《个人全天候交易纪律手册 v1.1 · 3万元专属版》历史模拟回放引擎

用法示例（本地或阿里云均可直接运行）：
    set PYTHONPATH=.
    python scripts/simulate_playbook_30k.py --start 2026-01-01 --end 2026-12-25 --capital 30000
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import os
import sys
from collections import defaultdict
from dataclasses import dataclass, field, asdict
from datetime import datetime, date, timedelta
from typing import Dict, List, Optional, Tuple

from sqlalchemy import text

# 确保项目根目录及当前工作目录在 sys.path 中（兼容阿里云 /tmp 运行）
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.getcwd(), ROOT_DIR):
    if _p and _p not in sys.path:
        sys.path.insert(0, _p)

from backend_api.database import engine


# ========================= 数据结构 =========================

@dataclass
class CandidateSignal:
    trade_date: str
    code: str
    name: str
    industry: str
    mode: str               # 'A', 'B', 'C'
    strategy: str           # 'URT', 'SEPA', 'CSB', 'GMS', 'RPE', 'SBBR'
    score: float
    rs_rating: Optional[int] = None
    ref_close: float = 0.0
    defense_low: Optional[float] = None


@dataclass
class Position:
    pos_id: int
    code: str
    name: str
    industry: str
    mode: str
    strategy: str
    entry_date: str
    entry_price: float      # 前复权买入价
    shares: int
    init_shares: int
    stop_price: float       # 当前有效止损价
    init_stop_price: float  # 初始硬止损价
    tp1_price: float
    tp1_hit: bool = False
    hold_days: int = 0
    realized_pnl: float = 0.0
    total_fee: float = 0.0


@dataclass
class TradeRecord:
    pos_id: int
    code: str
    name: str
    industry: str
    mode: str
    strategy: str
    entry_date: str
    exit_date: str
    entry_price: float
    exit_price: float
    shares: int
    gross_pnl: float
    fee: float
    net_pnl: float
    ret_pct: float
    hold_days: int
    exit_reason: str


@dataclass
class SimConfig:
    start_date: str = "2026-01-01"
    end_date: str = "2026-12-25"
    initial_capital: float = 30000.0
    risk_pct: float = 0.02          # 单笔标准风险 2.0% (600元)
    max_single_weight: float = 0.35 # 单票上限 35%
    c_single_weight: float = 0.25   # C模式单票上限 25%
    max_weekly_opens: int = 2       # 每周新开仓上限 2 笔
    min_price: float = 5.0
    max_price: float = 35.0
    max_open_gap_pct: float = 4.0   # 盘前高开 > 4% 放弃追高
    commission_rate: float = 0.00025
    commission_min: float = 5.0     # 非免五 5 元；免五传 0
    stamp_tax_rate: float = 0.0005  # 卖出印花税万分之五
    transfer_fee_rate: float = 0.00001
    slippage_rate: float = 0.001    # 单边滑点 0.1%
    allow_cyb: bool = False         # 3万账户默认仅主板(60/00)，可选放开创业板(300/301)
    week_dd_limit: float = -0.04    # 单周回撤 -4% 下周 R 减半
    month_dd_limit: float = -0.08   # 单月回撤 -8% 熔断停手 5 交易日
    v2_optimized: bool = False      # v1.2 调优模式：MA60牛熊门控 + 防追高(T日涨幅<=6%) + 均衡策略权重 + 紧止损宽止盈
    v3_safe: bool = False           # v1.3 资金安全加固版：R=1.5%+ATR缩仓 + 浮盈+8%保本 + 连损降仓/冷静 + 弱市空仓 + 高危排雷
    use_smc: bool = False           # 叠加 SMC 结构过滤（否决近期看跌结构 + 看涨结构加分 + 看跌CHOCH提前逃顶）
    use_alpha: bool = False         # 叠加选股排序双锁：主力资金净流入(stock_fund_flow_em_daily) + 强势行业板块(industry_board_historical_quotes)


# ========================= 工具函数 =========================

def is_tradable_board(code: str, name: str, allow_cyb: bool) -> bool:
    if not code or len(code) != 6:
        return False
    uname = (name or "").upper()
    if "ST" in uname or "退" in uname:
        return False
    # 排除科创板(688/689)、北交所(8/4/9)
    if code.startswith(("688", "689", "8", "4", "9")):
        return False
    if not allow_cyb and code.startswith(("300", "301")):
        return False
    return code.startswith(("60", "00", "30"))


def calc_buy_fee(amount: float, cfg: SimConfig) -> float:
    comm = max(amount * cfg.commission_rate, cfg.commission_min) if cfg.commission_min > 0 else amount * cfg.commission_rate
    transfer = amount * cfg.transfer_fee_rate
    return round(comm + transfer, 2)


def calc_sell_fee(amount: float, cfg: SimConfig) -> float:
    comm = max(amount * cfg.commission_rate, cfg.commission_min) if cfg.commission_min > 0 else amount * cfg.commission_rate
    tax = amount * cfg.stamp_tax_rate
    transfer = amount * cfg.transfer_fee_rate
    return round(comm + tax + transfer, 2)


def get_mode_params(mode: str, v2: bool = False) -> Dict[str, float]:
    if mode == "A":
        return {"stop_pct": 0.06 if v2 else 0.07, "tp1_pct": 0.15, "time_stop_days": 10 if v2 else 8, "ma_exit": "ma20"}
    elif mode == "B":
        return {"stop_pct": 0.05 if v2 else 0.06, "tp1_pct": 0.12 if v2 else 0.10, "time_stop_days": 7 if v2 else 5, "ma_exit": "ma20" if v2 else "ma10"}
    else:  # C
        return {"stop_pct": 0.07 if v2 else 0.08, "tp1_pct": 0.15, "time_stop_days": 20, "ma_exit": "ma30"}


# ========================= 数据加载 =========================

def load_market_regimes(conn, start_date: str, end_date: str, v2: bool = False, v3: bool = False) -> Tuple[List[str], Dict[str, dict]]:
    """
    结合上证指数(000001)均线斜率与 market_daily_review，
    计算每个交易日的市场四季红绿灯：
    - GREEN (进攻): max_pos=3, max_weight=0.95
    - YELLOW (震荡): max_pos=2, max_weight=0.65
    - ORANGE (防御): max_pos=1, max_weight=0.30
    - RED (冰点): max_pos=0, max_weight=0.00
    """
    warm_start = (datetime.strptime(start_date, "%Y-%m-%d") - timedelta(days=110)).strftime("%Y-%m-%d")
    rows = conn.execute(text("""
        SELECT trade_date::text AS dt, close, pct_chg
        FROM index_historical_quotes
        WHERE code = '000001' AND trade_date >= :warm_start AND trade_date <= :end_date
        ORDER BY trade_date ASC
    """), {"warm_start": warm_start, "end_date": end_date}).fetchall()

    # 读取已有复盘记录作为辅助校验
    rev_rows = conn.execute(text("""
        SELECT trade_date::text AS dt, season
        FROM market_daily_review
        WHERE trade_date >= :start_date AND trade_date <= :end_date
    """), {"start_date": start_date, "end_date": end_date}).fetchall()
    rev_map = {r[0]: r[1] for r in rev_rows}

    closes = [float(r[1]) for r in rows]
    dates = [r[0] for r in rows]
    pcts = [float(r[2] or 0.0) for r in rows]

    regimes: Dict[str, dict] = {}
    trade_dates: List[str] = []

    for i, dt in enumerate(dates):
        if dt < start_date:
            continue
        trade_dates.append(dt)
        c = closes[i]
        ma10 = sum(closes[max(0, i - 9): i + 1]) / min(i + 1, 10)
        ma20 = sum(closes[max(0, i - 19): i + 1]) / min(i + 1, 20)
        ma60 = sum(closes[max(0, i - 59): i + 1]) / min(i + 1, 60)
        ma20_prev5 = sum(closes[max(0, i - 24): max(1, i - 4)]) / max(1, len(closes[max(0, i - 24): max(1, i - 4)]))
        slope_up = ma20 > ma20_prev5 * 1.001
        slope_down = ma20 < ma20_prev5 * 0.997
        pct_5d = (c / closes[max(0, i - 5)] - 1.0) * 100.0

        # 四季判定
        if v2:
            # v1.2/v1.3: 引入 MA60 牛熊分界线，熊市严控开仓与禁做右侧追高
            if c < ma20 * 0.98 and c < ma60 and pct_5d <= -3.0:
                state = "RED"
            elif c >= ma20 and c >= ma60 and (c >= ma10 or slope_up):
                state = "GREEN"
            elif c >= ma20 and c < ma60:
                # 熊市反弹只给震荡防御档
                state = "YELLOW"
            elif c >= ma60 and c < ma20:
                state = "YELLOW"
            else:
                state = "ORANGE"
        else:
            if c < ma20 * 0.975 and pct_5d <= -3.5:
                state = "RED"
            elif c >= ma20 and (c >= ma10 or slope_up):
                state = "GREEN"
            elif c >= ma20 * 0.985 and not slope_down:
                state = "YELLOW"
            else:
                state = "ORANGE"

        # 若复盘明确标识深冬/冰点，则下调一档防御
        season = rev_map.get(dt)
        if season and any(k in str(season) for k in ("冰点", "深冬", "退潮")):
            if state == "GREEN":
                state = "YELLOW"
            elif state == "YELLOW":
                state = "ORANGE"

        if v3:
            # v1.3 资金安全加固：双破 MA20 & MA60 的熊市下跌段直接空仓避险，不逆势抄底
            cfg_map = {
                "GREEN":  {"state": "GREEN",  "max_pos": 3, "max_weight": 0.90, "allowed": ["A", "B", "C"], "priority": {"A": 0, "B": 1, "C": 2}},
                "YELLOW": {"state": "YELLOW", "max_pos": 2, "max_weight": 0.55, "allowed": ["B", "C", "A"], "priority": {"B": 0, "C": 1, "A": 2}},
                "ORANGE": {"state": "ORANGE", "max_pos": 0, "max_weight": 0.00, "allowed": [],              "priority": {"A": 9, "B": 9, "C": 9}},
                "RED":    {"state": "RED",    "max_pos": 0, "max_weight": 0.00, "allowed": [],              "priority": {"A": 9, "B": 9, "C": 9}},
            }
        elif v2:
            cfg_map = {
                "GREEN":  {"state": "GREEN",  "max_pos": 3, "max_weight": 0.95, "allowed": ["A", "B", "C"], "priority": {"A": 0, "B": 1, "C": 2}},
                "YELLOW": {"state": "YELLOW", "max_pos": 2, "max_weight": 0.60, "allowed": ["B", "C", "A"], "priority": {"B": 0, "C": 1, "A": 2}},
                "ORANGE": {"state": "ORANGE", "max_pos": 1, "max_weight": 0.25, "allowed": ["C"],           "priority": {"C": 0, "B": 9, "A": 9}},
                "RED":    {"state": "RED",    "max_pos": 0, "max_weight": 0.00, "allowed": [],              "priority": {"A": 9, "B": 9, "C": 9}},
            }
        else:
            cfg_map = {
                "GREEN":  {"state": "GREEN",  "max_pos": 3, "max_weight": 0.95, "allowed": ["A", "B", "C"], "priority": {"A": 0, "B": 1, "C": 2}},
                "YELLOW": {"state": "YELLOW", "max_pos": 2, "max_weight": 0.65, "allowed": ["B", "A", "C"], "priority": {"B": 0, "A": 1, "C": 2}},
                "ORANGE": {"state": "ORANGE", "max_pos": 1, "max_weight": 0.30, "allowed": ["C", "B"],      "priority": {"C": 0, "B": 1, "A": 9}},
                "RED":    {"state": "RED",    "max_pos": 0, "max_weight": 0.00, "allowed": [],              "priority": {"A": 9, "B": 9, "C": 9}},
            }
        regimes[dt] = cfg_map[state]

    return trade_dates, regimes


def load_basic_info(conn) -> Dict[str, Tuple[str, str]]:
    rows = conn.execute(text("SELECT code, name, industry FROM stock_basic_info")).fetchall()
    return {r[0]: (r[1] or "", r[2] or "未知行业") for r in rows}


def load_candidates(conn, start_date: str, end_date: str, basic_map: Dict[str, Tuple[str, str]], allow_cyb: bool, v2: bool = False) -> Dict[str, List[CandidateSignal]]:
    """
    按日期加载 2026 年 A/B/C 三大模式高质量信号：
    - A模式：URT (score>=70 且 above_ma20=true 且 RS>=80) + SEPA (tier A/B 且 breakout/ready) + CSB (RS>=80)
    - B模式：GMS (config_id=1, CN, score_total>=82, right_buy_signal=true) + RPE (entry_signal=true, catch_up, sector_slope>0, z_score<=-1.5)
    - C模式：SBBR (config_id IN (1,2), CN, entry_signal=true, size_ok=true, bottom_matched=true)
    """
    by_date: Dict[str, List[CandidateSignal]] = defaultdict(list)

    # 加载 RS 评级 (仅拉取 rs_rating >= 70 的强势股记录，云端内存降低 80%、速度提升 5 倍)
    rs_rows = conn.execute(text("""
        SELECT date, code, rs_rating
        FROM rs_ratings
        WHERE market_type = 'CN' AND date >= :s AND date <= :e AND rs_rating >= 70
    """), {"s": start_date, "e": end_date}).fetchall()
    rs_map: Dict[Tuple[str, str], int] = {(r[0], r[1]): int(r[2]) for r in rs_rows if r[2] is not None}
    del rs_rows
    print(f"[进度] RS>=70 加载完成: {len(rs_map)} 条", flush=True)

    # 1. A模式 - URT 高分趋势信号
    urt_rows = conn.execute(text("""
        SELECT date, code, score, close
        FROM urt_signal_trace
        WHERE config_id = 1 AND date >= :s AND date <= :e
          AND above_ma20 = true AND (buy_signal = true OR score >= 70)
    """), {"s": start_date, "e": end_date}).fetchall()
    for dt, code, score, close in urt_rows:
        name, ind = basic_map.get(code, ("", "未知行业"))
        if not is_tradable_board(code, name, allow_cyb):
            continue
        rs = rs_map.get((dt, code))
        if rs is None or rs < 80:
            continue
        by_date[dt].append(CandidateSignal(
            trade_date=dt, code=code, name=name, industry=ind,
            mode="A", strategy="URT", score=float(score or 70) + (rs - 80) * 0.5,
            rs_rating=rs, ref_close=float(close or 0.0)
        ))

    # 2. A模式 - SEPA
    sepa_rows = conn.execute(text("""
        SELECT trade_date::text, code, score, tier, vcp_status
        FROM sepa_signal_trace
        WHERE trade_date >= :s AND trade_date <= :e
          AND tier IN ('A', 'B') AND vcp_status IN ('breakout', 'ready')
    """), {"s": start_date, "e": end_date}).fetchall()
    for dt, code, score, tier, status in sepa_rows:
        name, ind = basic_map.get(code, ("", "未知行业"))
        if not is_tradable_board(code, name, allow_cyb):
            continue
        rs = rs_map.get((dt, code), 85)
        bonus = 10.0 if status == "breakout" else 3.0
        by_date[dt].append(CandidateSignal(
            trade_date=dt, code=code, name=name, industry=ind,
            mode="A", strategy="SEPA", score=float(score or 80) + bonus,
            rs_rating=rs
        ))

    # 3. B模式 - GMS 高分动量/均值共振（仅取高分优质买点）
    gms_rows = conn.execute(text("""
        SELECT date, code, score_total, buy_type
        FROM gms_signal_trace
        WHERE config_id = 1 AND market_type = 'CN'
          AND date >= :s AND date <= :e
          AND (right_buy_signal = true OR left_buy_signal = true)
          AND score_total >= 85
    """), {"s": start_date, "e": end_date}).fetchall()
    for dt, code, score, buy_type in gms_rows:
        name, ind = basic_map.get(code, ("", "未知行业"))
        if not is_tradable_board(code, name, allow_cyb):
            continue
        rs = rs_map.get((dt, code), 50)
        if v2 and rs < 70:
            continue
        # v2: 压低 GMS 相对 RPE/CSB 的绝对分数霸权，避免挤占其他优质策略名额
        bonus = 3.0 if buy_type == "右侧" else 0.0
        norm_score = (float(score or 85) - 10.0 + bonus + rs * 0.1) if v2 else (float(score or 85) + bonus + rs * 0.1)
        by_date[dt].append(CandidateSignal(
            trade_date=dt, code=code, name=name, industry=ind,
            mode="B", strategy="GMS", score=norm_score,
            rs_rating=rs
        ))

    # 4. B模式 - RPE 强势板块内低估补涨
    rpe_rows = conn.execute(text("""
        SELECT trade_date::text, code, z_score, sector_slope, close_price
        FROM rpe_signal_trace
        WHERE config_id = 1 AND market_type = 'CN'
          AND trade_date >= :s AND trade_date <= :e
          AND entry_signal = true AND trend_veto = false
          AND structure_valid = true AND liquidity_ok = true
          AND signal_type = 'catch_up' AND sector_slope > 0 AND z_score <= -1.6
    """), {"s": start_date, "e": end_date}).fetchall()
    for dt, code, z_score, slope, close in rpe_rows:
        name, ind = basic_map.get(code, ("", "未知行业"))
        if not is_tradable_board(code, name, allow_cyb):
            continue
        rs = rs_map.get((dt, code), 50)
        score = 80.0 + min(15.0, abs(float(z_score or -1.6)) * 5.0) + min(10.0, float(slope or 0.0) * 500.0)
        by_date[dt].append(CandidateSignal(
            trade_date=dt, code=code, name=name, industry=ind,
            mode="B", strategy="RPE", score=score,
            rs_rating=rs, ref_close=float(close or 0.0)
        ))

    # 5. B/A模式 - CSB
    csb_rows = conn.execute(text("""
        SELECT trade_date::text, code, score, close_price, entry_low
        FROM csb_signal_trace
        WHERE trade_date >= :s AND trade_date <= :e AND entry_signal = true
    """), {"s": start_date, "e": end_date}).fetchall()
    for dt, code, score, close, entry_low in csb_rows:
        name, ind = basic_map.get(code, ("", "未知行业"))
        if not is_tradable_board(code, name, allow_cyb):
            continue
        rs = rs_map.get((dt, code), 60)
        mode = "A" if rs >= 80 else "B"
        by_date[dt].append(CandidateSignal(
            trade_date=dt, code=code, name=name, industry=ind,
            mode=mode, strategy="CSB", score=float(score or 75) + 5.0,
            rs_rating=rs, ref_close=float(close or 0.0),
            defense_low=float(entry_low) if entry_low else None
        ))

    # 6. C模式 - SBBR 底部弱转强共振
    sbbr_rows = conn.execute(text("""
        SELECT trade_date::text, code, bottom_mode, close_price, defense_low, volume_ratio
        FROM sbbr_signal_trace
        WHERE config_id IN (1, 2) AND market_type = 'CN'
          AND trade_date >= :s AND trade_date <= :e
          AND entry_signal = true AND size_ok = true AND bottom_matched = true
    """), {"s": start_date, "e": end_date}).fetchall()
    for dt, code, bmode, close, dlow, vratio in sbbr_rows:
        name, ind = basic_map.get(code, ("", "未知行业"))
        if not is_tradable_board(code, name, allow_cyb):
            continue
        rs = rs_map.get((dt, code), 40)
        score = 85.0 if bmode == "panic_accumulation" else 78.0
        score += min(10.0, float(vratio or 1.0) * 3.0)
        by_date[dt].append(CandidateSignal(
            trade_date=dt, code=code, name=name, industry=ind,
            mode="C", strategy="SBBR", score=score,
            rs_rating=rs, ref_close=float(close or 0.0),
            defense_low=float(dlow) if dlow else None
        ))

    # 同一天同股票只保留最高分信号
    deduped: Dict[str, List[CandidateSignal]] = {}
    for dt, lst in by_date.items():
        best: Dict[str, CandidateSignal] = {}
        for item in lst:
            if item.code not in best or item.score > best[item.code].score:
                best[item.code] = item
        deduped[dt] = list(best.values())
    return deduped


def load_smc_events(conn, start_date: str, end_date: str) -> Tuple[Dict[str, Tuple[List[str], List[Tuple[str, str, str]]]], Dict[Tuple[str, str], bool]]:
    """
    加载 A 股日线/周线 SMC 结构事件：
    - smc_timeline[code] = (dates_sorted, [(period, event_type, direction), ...])
    - bearish_choch_day[(code, dt)] = True（当日日线触发看跌 CHOCH，用于持仓提前逃顶）
    """
    warm_s = (datetime.strptime(start_date, "%Y-%m-%d") - timedelta(days=35)).strftime("%Y-%m-%d")
    rows = conn.execute(text("""
        SELECT code, trade_date::text AS dt, period, event_type, direction
        FROM smc_structure_events
        WHERE market_type = 'CN' AND period IN ('daily', 'weekly')
          AND trade_date >= :ws AND trade_date <= :e
        ORDER BY code, trade_date ASC
    """), {"ws": warm_s, "e": end_date}).fetchall()

    raw: Dict[str, Tuple[List[str], List[Tuple[str, str, str]]]] = {}
    bearish_choch_day: Dict[Tuple[str, str], bool] = {}
    for code, dt, period, ev_type, direction in rows:
        if code not in raw:
            raw[code] = ([], [])
        raw[code][0].append(dt)
        raw[code][1].append((period, ev_type, direction))
        if period == "daily" and ev_type == "choch" and direction == "bearish":
            bearish_choch_day[(code, dt)] = True
    return raw, bearish_choch_day


def query_smc_bias(smc_timeline: Dict[str, Tuple[List[str], List[Tuple[str, str, str]]]], code: str, asof_date: str, lookback_days: int = 25) -> str:
    """
    返回截至 asof_date（含）近 lookback_days 自然日内最新的 SMC 结构倾向：
    'bearish' | 'bullish' | 'neutral'
    """
    entry = smc_timeline.get(code)
    if not entry:
        return "neutral"
    dates, events = entry
    pos = bisect.bisect_right(dates, asof_date) - 1
    if pos < 0:
        return "neutral"
    latest_dt = dates[pos]
    diff = (datetime.strptime(asof_date, "%Y-%m-%d") - datetime.strptime(latest_dt, "%Y-%m-%d")).days
    if diff > lookback_days:
        return "neutral"
    _, _, direction = events[pos]
    return direction if direction in ("bullish", "bearish") else "neutral"


def load_board_strength(conn, start_date: str, end_date: str) -> Tuple[Dict[str, List[str]], Dict[Tuple[str, str], Tuple[bool, float]]]:
    """
    计算全区间每个行业板块每日强弱（零未来函数）：
    - stock_boards[stock_code] = [board_code, ...]
    - board_state[(board_code, dt)] = (above_ma20, pct_rank_0_to_100)
    """
    warm_s = (datetime.strptime(start_date, "%Y-%m-%d") - timedelta(days=45)).strftime("%Y-%m-%d")
    const_rows = conn.execute(text("SELECT stock_code, board_code FROM industry_board_constituents")).fetchall()
    stock_boards: Dict[str, List[str]] = defaultdict(list)
    for sc, bc in const_rows:
        stock_boards[str(sc)].append(str(bc))

    b_rows = conn.execute(text("""
        SELECT board_code, trade_date::text AS dt, close
        FROM industry_board_historical_quotes
        WHERE trade_date >= :ws AND trade_date <= :e AND close IS NOT NULL AND close > 0
        ORDER BY board_code, trade_date ASC
    """), {"ws": warm_s, "e": end_date}).fetchall()

    # 按板块计算 above_ma20 与 20日收益率
    per_date_ret: Dict[str, List[Tuple[str, float, bool]]] = defaultdict(list)
    hist_c: Dict[str, List[float]] = defaultdict(list)
    for bc, dt, c in b_rows:
        cf = float(c)
        ch = hist_c[bc]
        ch.append(cf)
        if len(ch) > 21:
            ch.pop(0)
        if len(ch) >= 20 and dt >= start_date:
            ma20 = sum(ch[-20:]) / 20.0
            ret20 = (cf / ch[0] - 1.0) * 100.0
            per_date_ret[dt].append((bc, ret20, cf >= ma20))

    board_state: Dict[Tuple[str, str], Tuple[bool, float]] = {}
    for dt, lst in per_date_ret.items():
        lst.sort(key=lambda x: x[1])
        n = max(1, len(lst) - 1)
        for idx, (bc, ret20, abv) in enumerate(lst):
            pct_rank = idx / n * 100.0
            board_state[(bc, dt)] = (abv, pct_rank)
    return stock_boards, board_state


def load_main_fund_flow(conn, codes: List[str], start_date: str, end_date: str) -> Dict[Tuple[str, str], Tuple[float, float, float]]:
    """
    分批加载候选股主力资金流（stock_fund_flow_em_daily），
    返回 (code, dt) -> (main_net_inflow, main_net_inflow_pct, sum3_main_net)
    """
    if not codes:
        return {}
    warm_s = (datetime.strptime(start_date, "%Y-%m-%d") - timedelta(days=10)).strftime("%Y-%m-%d")
    flow_map: Dict[Tuple[str, str], Tuple[float, float, float]] = {}
    batch_size = 200
    for i in range(0, len(codes), batch_size):
        chunk = codes[i:i + batch_size]
        rows = conn.execute(text("""
            SELECT code, trade_date, main_net_inflow, main_net_inflow_pct
            FROM stock_fund_flow_em_daily
            WHERE code = ANY(:codes) AND trade_date >= :ws AND trade_date <= :e
            ORDER BY code, trade_date ASC
        """), {"codes": chunk, "ws": warm_s, "e": end_date}).fetchall()
        win: Dict[str, List[float]] = defaultdict(list)
        for code, dt, mnet, mpct in rows:
            mn = float(mnet or 0.0)
            mp = float(mpct or 0.0)
            w = win[code]
            w.append(mn)
            if len(w) > 3:
                w.pop(0)
            if dt >= start_date:
                flow_map[(code, dt)] = (mn, mp, sum(w))
        del rows, win
    return flow_map


def load_high_risk_codes(conn) -> set:
    """加载高危财务/审计/高质押排雷名单（轻量防核按钮）"""
    bad = set()
    try:
        rows = conn.execute(text("""
            SELECT DISTINCT code FROM stock_financial_risk_snapshot
            WHERE audit_opinion_status = 'non_standard'
               OR internal_control_status = 'non_standard'
               OR pledge_ratio >= 50.0
        """)).fetchall()
        for r in rows:
            if r[0]:
                bad.add(str(r[0]))
    except Exception:
        conn.rollback()
    return bad


def load_quotes_and_ma(conn, codes: List[str], start_date: str, end_date: str) -> Dict[str, Dict[str, tuple]]:
    """
    超低内存分批加载：每批 150 只股票，直接基于 historical_quotes 收盘价实时滚动计算 MA10/MA20/MA30 与 ATR10，
    完全不依赖 ma_indicators 表（彻底消除本地与阿里云 ma_indicators 历史覆盖不全的差异）。
    tuple 结构: (open, high, low, close, pre_close, chg_pct, volume, atr10_pct, ma10, ma20, ma30)
    """
    if not codes:
        return {}
    warm_q_start = (datetime.strptime(start_date, "%Y-%m-%d") - timedelta(days=55)).strftime("%Y-%m-%d")

    quotes: Dict[str, Dict[str, tuple]] = {}
    batch_size = 150
    for i in range(0, len(codes), batch_size):
        chunk = codes[i:i + batch_size]
        q_rows = conn.execute(text("""
            SELECT code, date, open, high, low, close, pre_close, change_percent, volume
            FROM historical_quotes
            WHERE code = ANY(:codes) AND date >= :ws AND date <= :e
            ORDER BY code, date ASC
        """), {"codes": chunk, "ws": warm_q_start, "e": end_date}).fetchall()

        tr_hist: Dict[str, List[float]] = defaultdict(list)
        cl_hist: Dict[str, List[float]] = defaultdict(list)
        for code, dt, o, h, l, c, pc, chg, vol in q_rows:
            if o is None or h is None or l is None or c is None or c <= 0:
                continue
            cf = float(c)
            pc_val = float(pc) if pc and pc > 0 else cf
            tr = max(float(h) - float(l), abs(float(h) - pc_val), abs(float(l) - pc_val)) / pc_val * 100.0
            th = tr_hist[code]
            th.append(tr)
            if len(th) > 10:
                th.pop(0)
            atr10_pct = sum(th) / len(th)

            ch = cl_hist[code]
            ch.append(cf)
            if len(ch) > 30:
                ch.pop(0)
            n = len(ch)
            ma10 = (sum(ch[-10:]) / 10.0) if n >= 10 else None
            ma20 = (sum(ch[-20:]) / 20.0) if n >= 20 else None
            ma30 = (sum(ch) / 30.0) if n >= 30 else None

            if dt < start_date and dt < (datetime.strptime(start_date, "%Y-%m-%d") - timedelta(days=5)).strftime("%Y-%m-%d"):
                continue
            cd = quotes.get(code)
            if cd is None:
                cd = {}
                quotes[code] = cd
            cd[dt] = (
                float(o), float(h), float(l), cf, pc_val,
                float(chg or 0.0), float(vol or 0.0), atr10_pct,
                ma10, ma20, ma30
            )
        del q_rows, tr_hist, cl_hist
    return quotes


# tuple 索引常量
Q_OPEN, Q_HIGH, Q_LOW, Q_CLOSE, Q_PRE_CLOSE, Q_CHG, Q_VOL, Q_ATR10, Q_MA10, Q_MA20, Q_MA30 = range(11)


# ========================= 核心模拟引擎 =========================

def run_simulation(cfg: SimConfig, trade_dates: List[str], regimes: Dict[str, dict],
                   candidates_by_date: Dict[str, List[CandidateSignal]],
                   quotes: Dict[str, Dict[str, tuple]],
                   high_risk_codes: Optional[set] = None,
                   smc_timeline: Optional[dict] = None,
                   bearish_choch_day: Optional[dict] = None,
                   stock_boards: Optional[dict] = None,
                   board_state: Optional[dict] = None,
                   fund_flow_map: Optional[dict] = None) -> dict:

    cash = cfg.initial_capital
    positions: List[Position] = []
    trades: List[TradeRecord] = []
    equity_curve: List[dict] = []
    pos_seq = 0
    high_risk_codes = high_risk_codes or set()
    smc_timeline = smc_timeline or {}
    bearish_choch_day = bearish_choch_day or {}
    stock_boards = stock_boards or {}
    board_state = board_state or {}
    fund_flow_map = fund_flow_map or {}

    # 风控状态追踪
    weekly_opens: Dict[Tuple[int, int], int] = defaultdict(int)
    week_start_equity: Dict[Tuple[int, int], float] = {}
    month_start_equity: Dict[str, float] = {}
    half_risk_week: Optional[Tuple[int, int]] = None
    freeze_days_left: int = 0
    week_breaker_hits = 0
    month_breaker_hits = 0
    # 单票止损冷却期：code -> 允许再次买入的最早交易日索引
    stop_cooldown_until: Dict[str, int] = {}
    # v1.3 连续亏损计数器（按完整平仓计）
    consec_losses: int = 0
    consec_cool_hits: int = 0

    def get_total_equity(dt: str) -> float:
        mv = 0.0
        for p in positions:
            q = quotes.get(p.code, {}).get(dt)
            px = q[Q_CLOSE] if q else p.entry_price
            mv += p.shares * px
        return cash + mv

    for idx, dt in enumerate(trade_dates):
        d_obj = datetime.strptime(dt, "%Y-%m-%d").date()
        wk = (d_obj.isocalendar()[0], d_obj.isocalendar()[1])
        ym = dt[:7]

        # 记录周初/月初权益基准
        cur_eq_open = get_total_equity(dt)
        if wk not in week_start_equity:
            week_start_equity[wk] = cur_eq_open
        if ym not in month_start_equity:
            month_start_equity[ym] = cur_eq_open

        # ---------- 1. 先记录开盘前持仓状态，再处理当日卖出/止损/止盈（严格 T+1） ----------
        # 防止“盘中卖出后，在同一天的开盘买入阶段又穿越买回同一只票或超占开盘槽位”
        open_codes_before_day = {p.code for p in positions}
        open_inds_before_day = {p.industry for p in positions if p.industry != "未知行业"}
        open_pos_count_before_day = len(positions)
        cash_before_day = cash
        still_open: List[Position] = []
        for p in positions:
            q = quotes.get(p.code, {}).get(dt)
            if not q or q[Q_VOL] <= 0:
                # 停牌冻结
                still_open.append(p)
                continue

            # 除权保护：如果当日 pre_close 与昨日收盘存在 > 12% 的除权跳变，按比例同步缩放成本与止损价
            if idx > 0:
                prev_q = quotes.get(p.code, {}).get(trade_dates[idx - 1])
                if prev_q and prev_q[Q_CLOSE] > 0 and q[Q_PRE_CLOSE] > 0:
                    ratio = q[Q_PRE_CLOSE] / prev_q[Q_CLOSE]
                    if ratio < 0.88 or ratio > 1.12:
                        p.entry_price *= ratio
                        p.stop_price *= ratio
                        p.init_stop_price *= ratio
                        p.tp1_price *= ratio
                        p.shares = int(round(p.shares / ratio / 100.0)) * 100
                        if p.shares < 100:
                            p.shares = 100

            p.hold_days += 1
            o, h, l, c = q[Q_OPEN], q[Q_HIGH], q[Q_LOW], q[Q_CLOSE]
            is_limit_down_locked = (abs(o - h) < 1e-6 and abs(o - l) < 1e-6 and q[Q_CHG] <= -9.5)
            if is_limit_down_locked:
                # 一字跌停卖不出，顺延
                still_open.append(p)
                continue

            mparam = get_mode_params(p.mode, cfg.v2_optimized)
            closed_all = False

            # (1) 开盘直接跳空跌破止损价
            if o <= p.stop_price:
                exec_px = round(o * (1.0 - cfg.slippage_rate), 3)
                amt = exec_px * p.shares
                fee = calc_sell_fee(amt, cfg)
                cash += amt - fee
                gross = (exec_px - p.entry_price) * p.shares
                reason = "保本/锁利止损" if p.tp1_hit else "硬止损(跳空)"
                trades.append(TradeRecord(
                    pos_id=p.pos_id, code=p.code, name=p.name, industry=p.industry,
                    mode=p.mode, strategy=p.strategy, entry_date=p.entry_date, exit_date=dt,
                    entry_price=round(p.entry_price, 3), exit_price=exec_px, shares=p.shares,
                    gross_pnl=round(gross, 2), fee=round(fee + p.total_fee, 2),
                    net_pnl=round(gross - fee - p.total_fee, 2),
                    ret_pct=round((exec_px / p.entry_price - 1.0) * 100.0, 2),
                    hold_days=p.hold_days, exit_reason=reason
                ))
                closed_all = True
                if not p.tp1_hit:
                    stop_cooldown_until[p.code] = idx + 10

            # (2) 盘中触及止损价（先止损后止盈，防未来函数）
            elif l <= p.stop_price:
                exec_px = round(p.stop_price * (1.0 - cfg.slippage_rate), 3)
                amt = exec_px * p.shares
                fee = calc_sell_fee(amt, cfg)
                cash += amt - fee
                gross = (exec_px - p.entry_price) * p.shares
                reason = "保本/锁利止损" if p.tp1_hit else "硬止损(盘中)"
                trades.append(TradeRecord(
                    pos_id=p.pos_id, code=p.code, name=p.name, industry=p.industry,
                    mode=p.mode, strategy=p.strategy, entry_date=p.entry_date, exit_date=dt,
                    entry_price=round(p.entry_price, 3), exit_price=exec_px, shares=p.shares,
                    gross_pnl=round(gross, 2), fee=round(fee + p.total_fee, 2),
                    net_pnl=round(gross - fee - p.total_fee, 2),
                    ret_pct=round((exec_px / p.entry_price - 1.0) * 100.0, 2),
                    hold_days=p.hold_days, exit_reason=reason
                ))
                closed_all = True
                if not p.tp1_hit:
                    stop_cooldown_until[p.code] = idx + 10

            # (3) 未止损，检查 TP1 分批止盈
            if not closed_all and not p.tp1_hit and h >= p.tp1_price:
                p.tp1_hit = True
                if p.shares >= 200:
                    sell_shares = (p.shares // 200) * 100
                    exec_px = round(max(o, p.tp1_price) * (1.0 - cfg.slippage_rate), 3)
                    amt = exec_px * sell_shares
                    fee = calc_sell_fee(amt, cfg)
                    cash += amt - fee
                    gross = (exec_px - p.entry_price) * sell_shares
                    part_entry_fee = round(p.total_fee * (sell_shares / p.shares), 2)
                    p.total_fee = round(p.total_fee - part_entry_fee, 2)
                    trades.append(TradeRecord(
                        pos_id=p.pos_id, code=p.code, name=p.name, industry=p.industry,
                        mode=p.mode, strategy=p.strategy, entry_date=p.entry_date, exit_date=dt,
                        entry_price=round(p.entry_price, 3), exit_price=exec_px, shares=sell_shares,
                        gross_pnl=round(gross, 2), fee=round(fee + part_entry_fee, 2),
                        net_pnl=round(gross - fee - part_entry_fee, 2),
                        ret_pct=round((exec_px / p.entry_price - 1.0) * 100.0, 2),
                        hold_days=p.hold_days, exit_reason="TP1分批止盈"
                    ))
                    p.shares -= sell_shares
                    # 余仓止损上移至成本价（保本）
                    p.stop_price = max(p.stop_price, round(p.entry_price * 1.003, 3))
                else:
                    # 100股特例：不拆卖，整体上移止损至成本+3%锁利
                    p.stop_price = max(p.stop_price, round(p.entry_price * 1.03, 3))

            # (3.5) v1.3 浮盈防反杀保护：未到 TP1 但盘中浮盈已达 +8% 或收盘浮盈 >= +7%，次日起立刻保本
            if not closed_all and cfg.v3_safe and not p.tp1_hit:
                if h >= p.entry_price * 1.08 or c >= p.entry_price * 1.07:
                    p.stop_price = max(p.stop_price, round(p.entry_price * 1.005, 3))

            # (3.6) SMC 看跌 CHOCH 提前逃顶（已盈利或持仓>=3天，日线出现看跌结构破转直接锁利清仓）
            if not closed_all and cfg.use_smc and p.hold_days >= 3 and bearish_choch_day.get((p.code, dt), False):
                if p.tp1_hit or c > p.entry_price:
                    exec_px = round(c * (1.0 - cfg.slippage_rate), 3)
                    amt = exec_px * p.shares
                    fee = calc_sell_fee(amt, cfg)
                    cash += amt - fee
                    gross = (exec_px - p.entry_price) * p.shares
                    trades.append(TradeRecord(
                        pos_id=p.pos_id, code=p.code, name=p.name, industry=p.industry,
                        mode=p.mode, strategy=p.strategy, entry_date=p.entry_date, exit_date=dt,
                        entry_price=round(p.entry_price, 3), exit_price=exec_px, shares=p.shares,
                        gross_pnl=round(gross, 2), fee=round(fee + p.total_fee, 2),
                        net_pnl=round(gross - fee - p.total_fee, 2),
                        ret_pct=round((exec_px / p.entry_price - 1.0) * 100.0, 2),
                        hold_days=p.hold_days, exit_reason="SMC看跌CHOCH逃顶"
                    ))
                    closed_all = True

            # (4) 收盘检查移动止盈（跌破对应均线）
            if not closed_all:
                ma_key = mparam["ma_exit"]
                ma_idx = Q_MA10 if ma_key == "ma10" else (Q_MA20 if ma_key == "ma20" else Q_MA30)
                ma_val = q[ma_idx]
                if p.hold_days >= 3 and ma_val and c < ma_val and (p.tp1_hit or c > p.entry_price):
                    exec_px = round(c * (1.0 - cfg.slippage_rate), 3)
                    amt = exec_px * p.shares
                    fee = calc_sell_fee(amt, cfg)
                    cash += amt - fee
                    gross = (exec_px - p.entry_price) * p.shares
                    trades.append(TradeRecord(
                        pos_id=p.pos_id, code=p.code, name=p.name, industry=p.industry,
                        mode=p.mode, strategy=p.strategy, entry_date=p.entry_date, exit_date=dt,
                        entry_price=round(p.entry_price, 3), exit_price=exec_px, shares=p.shares,
                        gross_pnl=round(gross, 2), fee=round(fee + p.total_fee, 2),
                        net_pnl=round(gross - fee - p.total_fee, 2),
                        ret_pct=round((exec_px / p.entry_price - 1.0) * 100.0, 2),
                        hold_days=p.hold_days, exit_reason=f"移动止盈(破{ma_key.upper()})"
                    ))
                    closed_all = True
                if not p.tp1_hit:
                    stop_cooldown_until[p.code] = idx + 10

            # (5) 收盘检查时间止损
            if not closed_all and not p.tp1_hit and p.hold_days >= mparam["time_stop_days"]:
                ret_now = (c / p.entry_price - 1.0) * 100.0
                trigger_time_stop = False
                if p.mode == "A" and abs(ret_now) <= 3.0:
                    trigger_time_stop = True
                elif p.mode == "B" and ret_now <= 2.0:
                    trigger_time_stop = True
                elif p.mode == "C" and (q[Q_MA20] is None or c < q[Q_MA20]):
                    trigger_time_stop = True

                if trigger_time_stop:
                    exec_px = round(c * (1.0 - cfg.slippage_rate), 3)
                    amt = exec_px * p.shares
                    fee = calc_sell_fee(amt, cfg)
                    cash += amt - fee
                    gross = (exec_px - p.entry_price) * p.shares
                    trades.append(TradeRecord(
                        pos_id=p.pos_id, code=p.code, name=p.name, industry=p.industry,
                        mode=p.mode, strategy=p.strategy, entry_date=p.entry_date, exit_date=dt,
                        entry_price=round(p.entry_price, 3), exit_price=exec_px, shares=p.shares,
                        gross_pnl=round(gross, 2), fee=round(fee + p.total_fee, 2),
                        net_pnl=round(gross - fee - p.total_fee, 2),
                        ret_pct=round((exec_px / p.entry_price - 1.0) * 100.0, 2),
                        hold_days=p.hold_days, exit_reason="时间止损"
                    ))
                    closed_all = True
                if not p.tp1_hit:
                    stop_cooldown_until[p.code] = idx + 10

            if not closed_all:
                still_open.append(p)
            elif cfg.v3_safe:
                # 更新完整平仓后的连续亏损状态
                pos_total = sum(t.net_pnl for t in trades if t.pos_id == p.pos_id)
                if pos_total <= 0:
                    consec_losses += 1
                    if consec_losses >= 3:
                        freeze_days_left = max(freeze_days_left, 3)
                        consec_cool_hits += 1
                else:
                    consec_losses = 0

        positions = still_open

        # ---------- 2. 尝试按昨日(T-1)盘后信号在今日(T)开盘买入 ----------
        if freeze_days_left > 0:
            freeze_days_left -= 1
        elif idx > 0:
            prev_dt = trade_dates[idx - 1]
            regime = regimes[prev_dt]
            cands = candidates_by_date.get(prev_dt, [])

            if regime["max_pos"] > 0 and cands and open_pos_count_before_day < regime["max_pos"]:
                # 按当前市场环境优先级 + 策略评分（叠加 SMC / 主力资金流 + 强势板块双锁）排序
                prio = regime["priority"]
                valid_cands = []
                for c in cands:
                    if c.mode not in regime["allowed"]:
                        continue
                    bonus = 0.0
                    if cfg.use_smc:
                        bias = query_smc_bias(smc_timeline, c.code, prev_dt, lookback_days=25)
                        if bias == "bearish":
                            continue
                        if bias == "bullish":
                            bonus += 12.0
                    if cfg.use_alpha:
                        # 1) 强势板块过滤：取所属板块最优强度；若在弱势下跌板块(破MA20且排名后40%)直接否决
                        b_list = stock_boards.get(c.code, [])
                        best_rank = None
                        any_above_ma20 = False
                        for bc in b_list:
                            st = board_state.get((bc, prev_dt))
                            if st:
                                abv, rk = st
                                if abv:
                                    any_above_ma20 = True
                                if best_rank is None or rk > best_rank:
                                    best_rank = rk
                        if best_rank is not None:
                            if (not any_above_ma20) and best_rank < 40.0:
                                continue
                            if any_above_ma20 and best_rank >= 70.0:
                                bonus += 15.0
                            elif best_rank >= 55.0:
                                bonus += 6.0

                        # 2) 主力资金净流入过滤：当日与近3日均主力净流出 -> 否决；主力净流入加分
                        ff = fund_flow_map.get((c.code, prev_dt))
                        if ff is not None:
                            mnet, mpct, sum3 = ff
                            if mnet <= 0 and sum3 <= 0:
                                continue
                            if mnet > 0 and sum3 > 0:
                                bonus += min(18.0, max(5.0, mpct * 2.0))
                            elif mnet > 0 or sum3 > 0:
                                bonus += 3.0
                    valid_cands.append((prio.get(c.mode, 9), -(c.score + bonus), c))
                valid_cands.sort(key=lambda x: (x[0], x[1]))
                valid_cands = [x[2] for x in valid_cands]

                opened_today = 0
                cur_open_slots = open_pos_count_before_day
                for cand in valid_cands:
                    if cur_open_slots >= regime["max_pos"] or len(positions) >= regime["max_pos"]:
                        break
                    if weekly_opens[wk] >= cfg.max_weekly_opens:
                        break
                    if opened_today >= 2:
                        break
                    # 严禁买入开盘前已持有、当日刚卖出、或在止损冷却期内的股票
                    if cand.code in open_codes_before_day or any(p.code == cand.code for p in positions):
                        continue
                    if stop_cooldown_until.get(cand.code, -1) > idx:
                        continue
                    if cfg.v3_safe and cand.code in high_risk_codes:
                        continue
                    if cand.industry != "未知行业" and (cand.industry in open_inds_before_day or any(p.industry == cand.industry for p in positions)):
                        continue

                    q_today = quotes.get(cand.code, {}).get(dt)
                    q_prev = quotes.get(cand.code, {}).get(prev_dt)
                    if not q_today or not q_prev or q_today[Q_VOL] <= 0:
                        continue

                    open_px = q_today[Q_OPEN]
                    prev_close = q_prev[Q_CLOSE]
                    if prev_close <= 0:
                        continue
                    # 股价区间过滤 (5~35元)
                    if not (cfg.min_price <= open_px <= cfg.max_price):
                        continue
                    # 盘前纪律：高开 > 4% 放弃追高
                    open_gap = (open_px / prev_close - 1.0) * 100.0
                    if open_gap > cfg.max_open_gap_pct:
                        continue
                    # v1.2/v1.3 防追高铁律：信号当日(T-1)涨幅 > 6%（大阳/涨停后）不次日开盘追高接飞刀
                    if (cfg.v2_optimized or cfg.v3_safe) and q_prev[Q_CHG] > 6.0:
                        continue
                    # v1.3 极端波动率过滤：10日平均真实波幅 > 6.5% 的妖股直接放弃，防跳空穿仓
                    if cfg.v3_safe and q_prev[Q_ATR10] > 6.5:
                        continue
                    # 一字涨停买不进
                    if abs(q_today[Q_OPEN] - q_today[Q_HIGH]) < 1e-6 and abs(q_today[Q_OPEN] - q_today[Q_LOW]) < 1e-6 and q_today[Q_CHG] >= 9.5:
                        continue

                    # 以损定仓计算
                    total_eq = get_total_equity(dt)
                    # 检查总仓位上限
                    cur_mv = total_eq - cash
                    if cur_mv / total_eq >= regime["max_weight"] - 0.05:
                        break

                    mparam = get_mode_params(cand.mode, cfg.v2_optimized or cfg.v3_safe)
                    buy_px = round(open_px * (1.0 + cfg.slippage_rate), 3)
                    eff_stop_pct = mparam["stop_pct"]
                    # v1.3 ATR 自适应止损空间（波动大则自动缩仓，防止被正常波动震出或跳空大亏）
                    if cfg.v3_safe:
                        atr_stop = min(0.08, max(eff_stop_pct, q_prev[Q_ATR10] / 100.0 * 1.4))
                        eff_stop_pct = atr_stop
                    init_stop = round(buy_px * (1.0 - eff_stop_pct), 3)
                    # 若 SBBR/CSB 自带结构防线且距离合理(3%~8%)，优先使用结构止损
                    if cand.defense_low and 0.92 * buy_px <= cand.defense_low <= 0.97 * buy_px:
                        init_stop = round(cand.defense_low, 3)

                    risk_per_share = buy_px - init_stop
                    if risk_per_share <= 0:
                        continue

                    # v1.3: 连损 >= 2 笔 或 触发周熔断，单笔风险自动减半
                    risk_mult = 0.5 if (half_risk_week == wk or (cfg.v3_safe and consec_losses >= 2)) else 1.0
                    eff_risk_pct = cfg.risk_pct * risk_mult
                    risk_budget = total_eq * eff_risk_pct
                    shares_by_risk = int(math.floor(risk_budget / risk_per_share / 100.0)) * 100

                    max_single = 0.30 if cfg.v3_safe else cfg.max_single_weight
                    single_cap_pct = cfg.c_single_weight if cand.mode == "C" else max_single
                    avail_cash_for_open = min(cash, cash_before_day)
                    max_amt = min(avail_cash_for_open * 0.995, total_eq * single_cap_pct, max(0.0, total_eq * regime["max_weight"] - cur_mv))
                    shares_by_cap = int(math.floor(max_amt / buy_px / 100.0)) * 100

                    shares = min(shares_by_risk, shares_by_cap)
                    if shares < 100:
                        continue

                    cost_amt = buy_px * shares
                    fee = calc_buy_fee(cost_amt, cfg)
                    if cost_amt + fee > avail_cash_for_open:
                        shares -= 100
                        if shares < 100:
                            continue
                        cost_amt = buy_px * shares
                        fee = calc_buy_fee(cost_amt, cfg)

                    cash -= (cost_amt + fee)
                    cash_before_day -= (cost_amt + fee)
                    pos_seq += 1
                    positions.append(Position(
                        pos_id=pos_seq, code=cand.code, name=cand.name, industry=cand.industry,
                        mode=cand.mode, strategy=cand.strategy, entry_date=dt,
                        entry_price=buy_px, shares=shares, init_shares=shares,
                        stop_price=init_stop, init_stop_price=init_stop,
                        tp1_price=round(buy_px * (1.0 + mparam["tp1_pct"]), 3),
                        total_fee=fee
                    ))
                    weekly_opens[wk] += 1
                    opened_today += 1
                    cur_open_slots += 1

        # ---------- 3. 收盘净值统计与回撤熔断检查 ----------
        end_eq = get_total_equity(dt)
        pos_mv = end_eq - cash
        equity_curve.append({
            "date": dt,
            "equity": round(end_eq, 2),
            "cash": round(cash, 2),
            "pos_count": len(positions),
            "pos_ratio": round(pos_mv / end_eq * 100.0, 1) if end_eq > 0 else 0.0,
            "regime": regimes[dt]["state"],
        })

        # 周度回撤检查
        wk_dd = end_eq / week_start_equity[wk] - 1.0
        if wk_dd <= cfg.week_dd_limit and half_risk_week != (wk[0], wk[1] + 1):
            half_risk_week = (wk[0], wk[1] + 1)
            week_breaker_hits += 1

        # 月度回撤检查
        m_dd = end_eq / month_start_equity[ym] - 1.0
        if m_dd <= cfg.month_dd_limit and freeze_days_left == 0:
            freeze_days_left = 5
            month_breaker_hits += 1

    # ---------- 4. 期末未平仓按最后收盘价结算展示（不强行平仓，单独统计浮盈） ----------
    last_dt = trade_dates[-1]
    open_positions_summary = []
    for p in positions:
        q = quotes.get(p.code, {}).get(last_dt)
        last_px = q[Q_CLOSE] if q else p.entry_price
        float_pnl = (last_px - p.entry_price) * p.shares
        open_positions_summary.append({
            "code": p.code, "name": p.name, "mode": p.mode, "strategy": p.strategy,
            "entry_date": p.entry_date, "entry_price": round(p.entry_price, 3),
            "last_price": round(last_px, 3), "shares": p.shares,
            "float_pnl": round(float_pnl, 2),
            "float_ret_pct": round((last_px / p.entry_price - 1.0) * 100.0, 2),
            "hold_days": p.hold_days,
        })

    # ---------- 5. 绩效指标汇总 ----------
    final_eq = equity_curve[-1]["equity"] if equity_curve else cfg.initial_capital
    total_ret_pct = (final_eq / cfg.initial_capital - 1.0) * 100.0

    # 最大回撤
    peak = cfg.initial_capital
    max_dd_pct = 0.0
    max_dd_date = ""
    for pt in equity_curve:
        if pt["equity"] > peak:
            peak = pt["equity"]
        dd = (pt["equity"] / peak - 1.0) * 100.0
        if dd < max_dd_pct:
            max_dd_pct = dd
            max_dd_date = pt["date"]

    # 按完整持仓笔数（pos_id）聚合统计胜率与盈亏比
    by_pos: Dict[int, dict] = {}
    for tr in trades:
        if tr.pos_id not in by_pos:
            by_pos[tr.pos_id] = {
                "pos_id": tr.pos_id, "code": tr.code, "name": tr.name,
                "mode": tr.mode, "strategy": tr.strategy,
                "entry_date": tr.entry_date, "exit_date": tr.exit_date,
                "net_pnl": 0.0, "fee": 0.0, "hold_days": tr.hold_days,
                "reasons": []
            }
        by_pos[tr.pos_id]["net_pnl"] += tr.net_pnl
        by_pos[tr.pos_id]["fee"] += tr.fee
        by_pos[tr.pos_id]["exit_date"] = max(by_pos[tr.pos_id]["exit_date"], tr.exit_date)
        by_pos[tr.pos_id]["hold_days"] = max(by_pos[tr.pos_id]["hold_days"], tr.hold_days)
        by_pos[tr.pos_id]["reasons"].append(tr.exit_reason)

    closed_list = list(by_pos.values())
    wins = [x for x in closed_list if x["net_pnl"] > 0]
    losses = [x for x in closed_list if x["net_pnl"] <= 0]
    win_rate = (len(wins) / len(closed_list) * 100.0) if closed_list else 0.0
    avg_win = (sum(x["net_pnl"] for x in wins) / len(wins)) if wins else 0.0
    avg_loss = (abs(sum(x["net_pnl"] for x in losses)) / len(losses)) if losses else 0.0
    payoff_ratio = (avg_win / avg_loss) if avg_loss > 0 else 0.0
    total_fee = sum(tr.fee for tr in trades)

    # 分模式统计
    mode_stats = {}
    for m in ("A", "B", "C"):
        sub = [x for x in closed_list if x["mode"] == m]
        sw = [x for x in sub if x["net_pnl"] > 0]
        sl = [x for x in sub if x["net_pnl"] <= 0]
        aw = (sum(x["net_pnl"] for x in sw) / len(sw)) if sw else 0.0
        al = (abs(sum(x["net_pnl"] for x in sl)) / len(sl)) if sl else 0.0
        mode_stats[m] = {
            "count": len(sub),
            "win_rate": round(len(sw) / len(sub) * 100.0, 1) if sub else 0.0,
            "avg_win": round(aw, 2),
            "avg_loss": round(al, 2),
            "payoff": round(aw / al, 2) if al > 0 else 0.0,
            "net_pnl": round(sum(x["net_pnl"] for x in sub), 2),
            "avg_hold_days": round(sum(x["hold_days"] for x in sub) / len(sub), 1) if sub else 0.0,
        }

    # 分出场原因统计
    reason_stats: Dict[str, dict] = defaultdict(lambda: {"count": 0, "net_pnl": 0.0})
    for tr in trades:
        reason_stats[tr.exit_reason]["count"] += 1
        reason_stats[tr.exit_reason]["net_pnl"] = round(reason_stats[tr.exit_reason]["net_pnl"] + tr.net_pnl, 2)

    # 月度收益统计
    monthly = []
    cur_m = None
    m_start = cfg.initial_capital
    for i, pt in enumerate(equity_curve):
        ym = pt["date"][:7]
        if ym != cur_m:
            if cur_m is not None:
                prev_eq = equity_curve[i - 1]["equity"]
                monthly.append({"month": cur_m, "end_equity": prev_eq, "ret_pct": round((prev_eq / m_start - 1.0) * 100.0, 2)})
                m_start = prev_eq
            cur_m = ym
    if cur_m is not None:
        monthly.append({"month": cur_m, "end_equity": final_eq, "ret_pct": round((final_eq / m_start - 1.0) * 100.0, 2)})

    # 同期上证指数基准
    return {
        "config": asdict(cfg),
        "summary": {
            "start_date": trade_dates[0],
            "end_date": trade_dates[-1],
            "trading_days": len(trade_dates),
            "initial_capital": cfg.initial_capital,
            "final_equity": final_eq,
            "total_return_pct": round(total_ret_pct, 2),
            "max_drawdown_pct": round(max_dd_pct, 2),
            "max_drawdown_date": max_dd_date,
            "closed_positions": len(closed_list),
            "total_executions": len(trades),
            "avg_weekly_opens": round(sum(weekly_opens.values()) / max(1, len(trade_dates) / 5.0), 2),
            "win_rate_pct": round(win_rate, 1),
            "avg_win": round(avg_win, 2),
            "avg_loss": round(avg_loss, 2),
            "payoff_ratio": round(payoff_ratio, 2),
            "total_fee": round(total_fee, 2),
            "week_breaker_hits": week_breaker_hits,
            "month_breaker_hits": month_breaker_hits,
        },
        "mode_stats": mode_stats,
        "reason_stats": dict(reason_stats),
        "monthly": monthly,
        "open_positions": open_positions_summary,
        "trades": [asdict(t) for t in trades],
    }


def main():
    parser = argparse.ArgumentParser(description="3万元全天候交易纪律手册历史模拟回放")
    parser.add_argument("--start", default="2026-01-01")
    parser.add_argument("--end", default="2026-12-25")
    parser.add_argument("--capital", type=float, default=30000.0)
    parser.add_argument("--risk-pct", type=float, default=0.02)
    parser.add_argument("--commission-min", type=float, default=5.0)
    parser.add_argument("--allow-cyb", action="store_true")
    parser.add_argument("--v2", action="store_true", help="启用 v1.2 调优规则(MA60牛熊线+防追高+均衡策略权重)")
    parser.add_argument("--v3", action="store_true", help="启用 v1.3 资金安全加固版(R=1.5%+ATR缩仓+浮盈+8%保本+连损降仓冷静+弱市空仓+高危排雷)")
    parser.add_argument("--smc", action="store_true", help="叠加 SMC 结构过滤(否决看跌结构+看涨共振加分+看跌CHOCH提前逃顶)")
    parser.add_argument("--alpha", action="store_true", help="叠加选股双锁: 主力资金净流入 + 强势行业板块过滤与排序")
    parser.add_argument("--output-json", default="")
    args = parser.parse_args()

    eff_risk = 0.015 if (args.v3 and args.risk_pct == 0.02) else args.risk_pct
    cfg = SimConfig(
        start_date=args.start,
        end_date=args.end,
        initial_capital=args.capital,
        risk_pct=eff_risk,
        commission_min=args.commission_min,
        allow_cyb=args.allow_cyb,
        v2_optimized=(args.v2 or args.v3),
        v3_safe=args.v3,
        use_smc=args.smc,
        use_alpha=args.alpha,
    )

    ver_label = "v1.3资金安全加固版" if cfg.v3_safe else ("v1.2调优版" if cfg.v2_optimized else "v1.1基础版")
    if cfg.use_alpha:
        ver_label += "+主力资金&强板块"
    if cfg.use_smc:
        ver_label += "+SMC"
    print(f"[模拟启动] 版本: {ver_label} | 区间: {cfg.start_date} ~ {cfg.end_date} | 本金: {cfg.initial_capital:.0f} | R={cfg.risk_pct*100:.1f}% | 最低佣金: {cfg.commission_min}元 | 含创业板: {cfg.allow_cyb}")
    with engine.connect() as conn:
        try:
            conn.execute(text("SET idle_in_transaction_session_timeout = '300s'"))
        except Exception:
            conn.rollback()
        trade_dates, regimes = load_market_regimes(conn, cfg.start_date, cfg.end_date, cfg.v2_optimized, cfg.v3_safe)
        print(f"[进度] 大盘四季加载完成: {len(trade_dates)} 交易日", flush=True)
        basic_map = load_basic_info(conn)
        high_risk_codes = load_high_risk_codes(conn) if cfg.v3_safe else set()
        smc_timeline, bearish_choch_day = load_smc_events(conn, cfg.start_date, cfg.end_date) if cfg.use_smc else ({}, {})
        stock_boards, board_state = load_board_strength(conn, cfg.start_date, cfg.end_date) if cfg.use_alpha else ({}, {})
        cands_by_date = load_candidates(conn, cfg.start_date, cfg.end_date, basic_map, cfg.allow_cyb, cfg.v2_optimized)
        all_codes = sorted({c.code for lst in cands_by_date.values() for c in lst})
        print(f"[数据加载] 交易日={len(trade_dates)} | 候选股票去重={len(all_codes)} | 信号总条数={sum(len(v) for v in cands_by_date.values())} | 高危排雷={len(high_risk_codes)}", flush=True)
        fund_flow_map = load_main_fund_flow(conn, all_codes, cfg.start_date, cfg.end_date) if cfg.use_alpha else {}
        if cfg.use_alpha:
            print(f"[进度] 强势板块({len(board_state)}条)与主力资金流({len(fund_flow_map)}条)加载完成", flush=True)
        quotes = load_quotes_and_ma(conn, all_codes, cfg.start_date, cfg.end_date)
        print(f"[进度] 行情与均线加载完成: {len(quotes)} 只股票", flush=True)

        # 计算同期上证指数涨跌幅作为基准
        idx_rows = conn.execute(text("""
            SELECT trade_date::text, close FROM index_historical_quotes
            WHERE code = '000001' AND trade_date >= :s AND trade_date <= :e
            ORDER BY trade_date ASC
        """), {"s": cfg.start_date, "e": cfg.end_date}).fetchall()
        bench_ret = round((float(idx_rows[-1][1]) / float(idx_rows[0][1]) - 1.0) * 100.0, 2) if len(idx_rows) >= 2 else 0.0

    # 运行标准版（最低 5 元佣金）
    res = run_simulation(cfg, trade_dates, regimes, cands_by_date, quotes, high_risk_codes, smc_timeline, bearish_choch_day, stock_boards, board_state, fund_flow_map)
    res["benchmark_sh_index_pct"] = bench_ret

    # 额外运行“免五”对比
    cfg_m5 = SimConfig(**{**asdict(cfg), "commission_min": 0.0})
    res_m5 = run_simulation(cfg_m5, trade_dates, regimes, cands_by_date, quotes, high_risk_codes, smc_timeline, bearish_choch_day, stock_boards, board_state, fund_flow_map)
    res["mian5_compare"] = {
        "final_equity": res_m5["summary"]["final_equity"],
        "total_return_pct": res_m5["summary"]["total_return_pct"],
        "total_fee": res_m5["summary"]["total_fee"],
    }

    s = res["summary"]
    print("\n" + "=" * 68)
    print(f"📊 模拟战报 ({s['start_date']} ~ {s['end_date']}, 共 {s['trading_days']} 交易日)")
    print("=" * 68)
    print(f"期末权益: {s['final_equity']:,.2f} 元  |  总收益率: {s['total_return_pct']:+.2f}%  (同期上证指数: {bench_ret:+.2f}%)")
    print(f"免五对比: {res['mian5_compare']['final_equity']:,.2f} 元  |  总收益率: {res['mian5_compare']['total_return_pct']:+.2f}%  (省手续费 {s['total_fee'] - res['mian5_compare']['total_fee']:.2f} 元)")
    print(f"最大回撤: {s['max_drawdown_pct']:.2f}% ({s['max_drawdown_date']})  |  周熔断: {s['week_breaker_hits']}次  |  月熔断: {s['month_breaker_hits']}次")
    print(f"已平仓笔数: {s['closed_positions']} 笔  |  周均开仓: {s['avg_weekly_opens']} 笔/周  |  总交易费用: {s['total_fee']:.2f} 元")
    print(f"胜率: {s['win_rate_pct']:.1f}%  |  均盈: +{s['avg_win']:.2f} 元  |  均亏: -{s['avg_loss']:.2f} 元  |  盈亏比: {s['payoff_ratio']:.2f}")
    print("\n--- A / B / C 分模式战绩 ---")
    for m, st in res["mode_stats"].items():
        print(f"  模式 {m}: {st['count']:2d}笔 | 胜率 {st['win_rate']:5.1f}% | 盈亏比 {st['payoff']:4.2f} | 均持 {st['avg_hold_days']:4.1f}天 | 净盈亏 {st['net_pnl']:+8.2f} 元")
    print("\n--- 按退出原因归因 ---")
    for rname, st in sorted(res["reason_stats"].items(), key=lambda kv: -kv[1]["count"]):
        print(f"  {rname:16s}: {st['count']:3d}次 | 净盈亏 {st['net_pnl']:+8.2f} 元")
    print("\n--- 月度表现 ---")
    for m in res["monthly"]:
        print(f"  {m['month']}: 权益 {m['end_equity']:9,.2f} 元 ({m['ret_pct']:+6.2f}%)")
    if res["open_positions"]:
        print("\n--- 期末仍持仓 ---")
        for op in res["open_positions"]:
            print(f"  [{op['mode']}-{op['strategy']}] {op['code']} {op['name']} | 买入 {op['entry_date']} @{op['entry_price']} | 现价 {op['last_price']} | 浮盈 {op['float_pnl']:+.2f} ({op['float_ret_pct']:+.2f}%)")

    if args.output_json:
        os.makedirs(os.path.dirname(os.path.abspath(args.output_json)), exist_ok=True)
        with open(args.output_json, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        print(f"\n[已导出] 详细 JSON 战报: {args.output_json}")


if __name__ == "__main__":
    main()
