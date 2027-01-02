#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
《GMS + URT + CSB 三策略 × SMC(OB/FVG) 精准回踩入场》3万元模拟回放引擎
完全继承 v1.3 资金安全风控骨架（R=1.5% + ATR过滤 + MA60牛熊线 + 浮盈+8%保本 + 破MA20移动止盈 + 10日冷却 + 连损降仓）

用法（阿里云或本地）：
    bash /opt/stock_quote/run_prod.sh /tmp/simulate_gms_urt_csb_smc.py --start 2025-09-01 --end 2026-12-31 --strict-zone
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import os
import sys
from collections import defaultdict
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from sqlalchemy import text

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.getcwd(), ROOT_DIR):
    if _p and _p not in sys.path:
        sys.path.insert(0, _p)

from backend_api.database import engine

Q_OPEN, Q_HIGH, Q_LOW, Q_CLOSE, Q_PRE_CLOSE, Q_CHG, Q_VOL, Q_ATR10, Q_MA10, Q_MA20, Q_MA30 = range(11)


@dataclass
class PendingOrder:
    code: str
    name: str
    industry: str
    strategy: str       # 'GMS', 'URT', 'CSB'
    signal_date: str
    score: float
    entry_kind: str     # 'SMC_OB', 'SMC_FVG', 'OPEN_FALLBACK'
    limit_price: float  # 限价买入价（0 表示次日开盘价）
    zone_low: float     # OB/FVG 区间下沿
    zone_high: float    # OB/FVG 区间上沿
    stop_price: float   # 结构止损价
    expire_idx: int     # 挂单过期交易日索引


@dataclass
class Position:
    pos_id: int
    code: str
    name: str
    industry: str
    strategy: str
    entry_kind: str
    entry_date: str
    entry_price: float
    shares: int
    init_shares: int
    stop_price: float
    init_stop_price: float
    tp1_price: float
    tp1_hit: bool = False
    hold_days: int = 0
    total_fee: float = 0.0


@dataclass
class TradeRecord:
    pos_id: int
    code: str
    name: str
    industry: str
    strategy: str
    entry_kind: str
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
    start_date: str = "2025-09-01"
    end_date: str = "2026-12-31"
    initial_capital: float = 30000.0
    risk_pct: float = 0.015
    max_single_weight: float = 0.30
    max_weekly_opens: int = 2
    min_price: float = 5.0
    max_price: float = 35.0
    max_atr10_pct: float = 6.5
    zone_valid_days: int = 5        # OB/FVG 限价挂单有效观察 5 个交易日
    strict_zone: bool = True        # True=仅做有看涨OB/FVG精准回踩的信号; False=无OB/FVG时允许URT/CSB开盘入场
    priority_tier: bool = False     # True=CSB/URT第一梯队优先，GMS严选(score>=90 & RS>=80 & 必须有SMC OB/FVG)做第二梯队补充
    commission_rate: float = 0.00025
    commission_min: float = 5.0
    stamp_tax_rate: float = 0.0005
    transfer_fee_rate: float = 0.00001
    slippage_rate: float = 0.001
    allow_cyb: bool = False


def is_tradable_board(code: str, name: str, allow_cyb: bool) -> bool:
    if not code or len(code) != 6:
        return False
    uname = (name or "").upper()
    if "ST" in uname or "退" in uname:
        return False
    if code.startswith(("688", "689", "8", "4", "9")):
        return False
    if not allow_cyb and code.startswith(("300", "301")):
        return False
    return code.startswith(("60", "00", "30"))


def calc_buy_fee(amount: float, cfg: SimConfig) -> float:
    comm = max(amount * cfg.commission_rate, cfg.commission_min) if cfg.commission_min > 0 else amount * cfg.commission_rate
    return round(comm + amount * cfg.transfer_fee_rate, 2)


def calc_sell_fee(amount: float, cfg: SimConfig) -> float:
    comm = max(amount * cfg.commission_rate, cfg.commission_min) if cfg.commission_min > 0 else amount * cfg.commission_rate
    return round(comm + amount * cfg.stamp_tax_rate + amount * cfg.transfer_fee_rate, 2)


def load_market_regimes(conn, start_date: str, end_date: str) -> Tuple[List[str], Dict[str, dict]]:
    warm_s = (datetime.strptime(start_date, "%Y-%m-%d") - timedelta(days=110)).strftime("%Y-%m-%d")
    rows = conn.execute(text("""
        SELECT trade_date::text AS dt, close
        FROM index_historical_quotes
        WHERE code = '000001' AND trade_date >= :ws AND trade_date <= :e
        ORDER BY trade_date ASC
    """), {"ws": warm_s, "e": end_date}).fetchall()

    rev_rows = conn.execute(text("""
        SELECT trade_date::text AS dt, season
        FROM market_daily_review
        WHERE trade_date >= :s AND trade_date <= :e
    """), {"s": start_date, "e": end_date}).fetchall()
    rev_map = {r[0]: r[1] for r in rev_rows}

    closes = [float(r[1]) for r in rows]
    dates = [r[0] for r in rows]
    trade_dates: List[str] = []
    regimes: Dict[str, dict] = {}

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
        pct_5d = (c / closes[max(0, i - 5)] - 1.0) * 100.0

        if c < ma20 * 0.98 and c < ma60 and pct_5d <= -3.0:
            state = "RED"
        elif c >= ma20 and c >= ma60 and (c >= ma10 or slope_up):
            state = "GREEN"
        elif c >= ma20 or c >= ma60:
            state = "YELLOW"
        else:
            state = "ORANGE"

        season = rev_map.get(dt)
        if season and any(k in str(season) for k in ("冰点", "深冬", "退潮")):
            if state == "GREEN":
                state = "YELLOW"
            elif state == "YELLOW":
                state = "ORANGE"

        cfg_map = {
            "GREEN":  {"state": "GREEN",  "max_pos": 3, "max_weight": 0.90},
            "YELLOW": {"state": "YELLOW", "max_pos": 2, "max_weight": 0.60},
            "ORANGE": {"state": "ORANGE", "max_pos": 0, "max_weight": 0.00},
            "RED":    {"state": "RED",    "max_pos": 0, "max_weight": 0.00},
        }
        regimes[dt] = cfg_map[state]
    return trade_dates, regimes


def load_basic_info(conn) -> Dict[str, Tuple[str, str]]:
    rows = conn.execute(text("SELECT code, name, industry FROM stock_basic_info")).fetchall()
    return {str(r[0]): (r[1] or "", r[2] or "未知行业") for r in rows}


def load_three_strategy_signals(conn, start_date: str, end_date: str, basic_map: Dict[str, Tuple[str, str]], allow_cyb: bool, priority_tier: bool = False) -> Dict[str, List[dict]]:
    """
    仅加载用户指定的 3 个主战策略：GMS、URT、CSB，做均衡归一化打分
    """
    rs_rows = conn.execute(text("""
        SELECT date, code, rs_rating
        FROM rs_ratings
        WHERE market_type = 'CN' AND date >= :s AND date <= :e AND rs_rating >= 70
    """), {"s": start_date, "e": end_date}).fetchall()
    rs_map = {(r[0], str(r[1])): int(r[2]) for r in rs_rows if r[2] is not None}
    del rs_rows

    by_date: Dict[str, List[dict]] = defaultdict(list)

    # 1. URT（上升趋势）：buy_signal=true 或 score>=70 且 RS>=75
    urt_rows = conn.execute(text("""
        SELECT date, code, buy_signal, score, close
        FROM urt_signal_trace
        WHERE date >= :s AND date <= :e AND above_ma20 = true AND (buy_signal = true OR score >= 70)
    """), {"s": start_date, "e": end_date}).fetchall()
    for dt, code, bsig, score, close in urt_rows:
        code = str(code)
        name, ind = basic_map.get(code, ("", "未知行业"))
        if not is_tradable_board(code, name, allow_cyb):
            continue
        rs = rs_map.get((dt, code), 0)
        if rs < 75:
            continue
        sc = float(score or 72.0) + (8.0 if bsig else 0.0) + (rs - 75) * 0.3
        by_date[dt].append({"code": code, "name": name, "industry": ind, "strategy": "URT", "score": sc, "ref_close": float(close or 0.0), "entry_low": None})

    # 2. CSB（通道收缩突破）：entry_signal=true
    csb_rows = conn.execute(text("""
        SELECT trade_date::text, code, score, close_price, entry_low, signal_type
        FROM csb_signal_trace
        WHERE trade_date >= :s AND trade_date <= :e AND entry_signal = true
    """), {"s": start_date, "e": end_date}).fetchall()
    for dt, code, score, close, elow, stype in csb_rows:
        code = str(code)
        name, ind = basic_map.get(code, ("", "未知行业"))
        if not is_tradable_board(code, name, allow_cyb):
            continue
        rs = rs_map.get((dt, code), 65)
        sc = float(score or 78.0) + 6.0 + max(0, rs - 70) * 0.2
        by_date[dt].append({"code": code, "name": name, "industry": ind, "strategy": "CSB", "score": sc, "ref_close": float(close or 0.0), "entry_low": float(elow) if elow else None})

    # 3. GMS（量价均值共振）：priority_tier 下严选 score_total>=90 且 RS>=80，防杂毛挤占 CSB/URT 名额
    gms_min_score = 90.0 if priority_tier else 85.0
    gms_min_rs = 80 if priority_tier else 70
    gms_rows = conn.execute(text("""
        SELECT date, code, score_total, buy_type
        FROM gms_signal_trace
        WHERE config_id = 1 AND market_type = 'CN'
          AND date >= :s AND date <= :e
          AND (left_buy_signal = true OR right_buy_signal = true)
          AND score_total >= :ms
    """), {"s": start_date, "e": end_date, "ms": gms_min_score}).fetchall()
    for dt, code, score, btype in gms_rows:
        code = str(code)
        name, ind = basic_map.get(code, ("", "未知行业"))
        if not is_tradable_board(code, name, allow_cyb):
            continue
        rs = rs_map.get((dt, code), 0)
        if rs < gms_min_rs:
            continue
        # 均衡权重，使 URT / CSB / GMS 处于同一打分维度
        sc = float(score or 85.0) - 8.0 + (2.0 if btype == "右侧" else 0.0) + (rs - 70) * 0.15
        by_date[dt].append({"code": code, "name": name, "industry": ind, "strategy": "GMS", "score": sc, "ref_close": 0.0, "entry_low": None})

    # 同日同股合并（若多策略同日共振，额外 +12 分）
    deduped: Dict[str, List[dict]] = {}
    for dt, lst in by_date.items():
        by_code: Dict[str, dict] = {}
        for item in lst:
            c = item["code"]
            if c not in by_code:
                by_code[c] = item
            else:
                prev = by_code[c]
                if item["strategy"] != prev["strategy"]:
                    # 多策略共振加分
                    if item["score"] > prev["score"]:
                        item["score"] += 12.0
                        by_code[c] = item
                    else:
                        prev["score"] += 12.0
                elif item["score"] > prev["score"]:
                    by_code[c] = item
        deduped[dt] = list(by_code.values())
    return deduped


def load_smc_ob_fvg(conn, codes: List[str], start_date: str, end_date: str) -> Dict[str, Tuple[List[str], List[tuple]]]:
    """
    分批加载候选股的 SMC 结构事件（含看涨/看跌方向、最近 OB 与 FVG 价格区间）。
    event tuple: (period, direction, ob_dir, ob_low, ob_high, fvg_dir, fvg_low, fvg_high)
    """
    if not codes:
        return {}
    warm_s = (datetime.strptime(start_date, "%Y-%m-%d") - timedelta(days=45)).strftime("%Y-%m-%d")
    timeline: Dict[str, Tuple[List[str], List[tuple]]] = {}
    batch_size = 250
    for i in range(0, len(codes), batch_size):
        chunk = codes[i:i + batch_size]
        rows = conn.execute(text("""
            SELECT code, trade_date::text AS dt, period, direction,
                   nearest_ob_direction, nearest_ob_low, nearest_ob_high,
                   nearest_fvg_direction, nearest_fvg_low, nearest_fvg_high
            FROM smc_structure_events
            WHERE market_type = 'CN' AND period IN ('daily', 'weekly')
              AND code = ANY(:codes) AND trade_date >= :ws AND trade_date <= :e
            ORDER BY code, trade_date ASC
        """), {"codes": chunk, "ws": warm_s, "e": end_date}).fetchall()
        for r in rows:
            code = str(r[0])
            if code not in timeline:
                timeline[code] = ([], [])
            timeline[code][0].append(r[1])
            timeline[code][1].append((
                r[2], r[3],
                r[4], float(r[5]) if r[5] is not None else None, float(r[6]) if r[6] is not None else None,
                r[7], float(r[8]) if r[8] is not None else None, float(r[9]) if r[9] is not None else None,
            ))
        del rows
    return timeline


def find_bullish_smc_zone(smc_timeline: dict, code: str, asof_date: str, cur_close: float) -> Optional[Tuple[str, float, float, str]]:
    """
    从截至 asof_date（含）近 35 自然日内的最新 SMC 事件中，提取最贴近当前价下方的看涨 OB 或 FVG 支撑区间。
    返回: (kind 'SMC_OB'|'SMC_FVG', zone_low, zone_high, smc_dir) 或 None
    """
    entry = smc_timeline.get(code)
    if not entry or cur_close <= 0:
        return None
    dates, events = entry
    pos = bisect.bisect_right(dates, asof_date) - 1
    if pos < 0:
        return None

    asof_dt = datetime.strptime(asof_date, "%Y-%m-%d")
    # 往前最多扫描最近 3 条事件（优先日线）
    best_zone = None
    best_dist = 999.0
    latest_dir = events[pos][1]

    for k in range(pos, max(-1, pos - 4), -1):
        ev_dt = datetime.strptime(dates[k], "%Y-%m-%d")
        if (asof_dt - ev_dt).days > 35:
            break
        period, direction, ob_dir, ob_l, ob_h, fvg_dir, fvg_l, fvg_h = events[k]
        candidates = []
        if ob_dir == "bullish" and ob_l and ob_h and ob_h > ob_l:
            candidates.append(("SMC_OB", ob_l, ob_h))
        if fvg_dir == "bullish" and fvg_l and fvg_h and fvg_h > fvg_l:
            candidates.append(("SMC_FVG", fvg_l, fvg_h))

        for kind, zl, zh in candidates:
            # 有效需求区条件：区间的上沿在当前价下方 0%~10% 内（或当前价正处于区间上沿附近 +-1.5% 内）
            if cur_close * 0.88 <= zh <= cur_close * 1.015 and zl < cur_close * 0.995:
                dist = abs(cur_close - zh) / cur_close
                # 优先选择离现价更近的支撑区（同等距离 OB 略优先于 FVG）
                eff_dist = dist - (0.005 if kind == "SMC_OB" else 0.0)
                if eff_dist < best_dist:
                    best_dist = eff_dist
                    best_zone = (kind, zl, zh, latest_dir)
    return best_zone


def load_quotes_and_ma(conn, codes: List[str], start_date: str, end_date: str) -> Dict[str, Dict[str, tuple]]:
    if not codes:
        return {}
    warm_s = (datetime.strptime(start_date, "%Y-%m-%d") - timedelta(days=55)).strftime("%Y-%m-%d")
    keep_from = (datetime.strptime(start_date, "%Y-%m-%d") - timedelta(days=5)).strftime("%Y-%m-%d")
    quotes: Dict[str, Dict[str, tuple]] = {}
    batch_size = 150
    for i in range(0, len(codes), batch_size):
        chunk = codes[i:i + batch_size]
        rows = conn.execute(text("""
            SELECT code, date, open, high, low, close, pre_close, change_percent, volume
            FROM historical_quotes
            WHERE code = ANY(:codes) AND date >= :ws AND date <= :e
            ORDER BY code, date ASC
        """), {"codes": chunk, "ws": warm_s, "e": end_date}).fetchall()
        tr_hist: Dict[str, List[float]] = defaultdict(list)
        cl_hist: Dict[str, List[float]] = defaultdict(list)
        for code, dt, o, h, l, c, pc, chg, vol in rows:
            if o is None or h is None or l is None or c is None or c <= 0:
                continue
            code = str(code)
            cf = float(c)
            pc_val = float(pc) if pc and pc > 0 else cf
            tr = max(float(h) - float(l), abs(float(h) - pc_val), abs(float(l) - pc_val)) / pc_val * 100.0
            th = tr_hist[code]
            th.append(tr)
            if len(th) > 10:
                th.pop(0)
            atr10 = sum(th) / len(th)

            ch = cl_hist[code]
            ch.append(cf)
            if len(ch) > 30:
                ch.pop(0)
            n = len(ch)
            ma10 = (sum(ch[-10:]) / 10.0) if n >= 10 else None
            ma20 = (sum(ch[-20:]) / 20.0) if n >= 20 else None
            ma30 = (sum(ch) / 30.0) if n >= 30 else None

            if dt < keep_from:
                continue
            cd = quotes.get(code)
            if cd is None:
                cd = {}
                quotes[code] = cd
            cd[dt] = (float(o), float(h), float(l), cf, pc_val, float(chg or 0.0), float(vol or 0.0), atr10, ma10, ma20, ma30)
        del rows, tr_hist, cl_hist
    return quotes


def run_simulation(cfg: SimConfig, trade_dates: List[str], regimes: Dict[str, dict],
                   cands_by_date: Dict[str, List[dict]], smc_timeline: dict,
                   quotes: Dict[str, Dict[str, tuple]]) -> dict:

    cash = cfg.initial_capital
    positions: List[Position] = []
    pending_orders: Dict[str, PendingOrder] = {}  # code -> PendingOrder (限价观察挂单池)
    trades: List[TradeRecord] = []
    equity_curve: List[dict] = []
    pos_seq = 0

    weekly_opens: Dict[Tuple[int, int], int] = defaultdict(int)
    week_start_eq: Dict[Tuple[int, int], float] = {}
    month_start_eq: Dict[str, float] = {}
    half_risk_week: Optional[Tuple[int, int]] = None
    freeze_days_left = 0
    week_breaker_hits = 0
    month_breaker_hits = 0
    stop_cooldown_until: Dict[str, int] = {}
    consec_losses = 0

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

        eq_open = get_total_equity(dt)
        if wk not in week_start_eq:
            week_start_eq[wk] = eq_open
        if ym not in month_start_eq:
            month_start_eq[ym] = eq_open

        open_codes_before_day = {p.code for p in positions}
        open_inds_before_day = {p.industry for p in positions if p.industry != "未知行业"}
        open_pos_count_before_day = len(positions)
        cash_before_day = cash

        # ---------- 1. 现有持仓盘中/收盘风控（严格 T+1） ----------
        still_open: List[Position] = []
        for p in positions:
            q = quotes.get(p.code, {}).get(dt)
            if not q or q[Q_VOL] <= 0:
                still_open.append(p)
                continue

            # 除权保护
            if idx > 0:
                prev_q = quotes.get(p.code, {}).get(trade_dates[idx - 1])
                if prev_q and prev_q[Q_CLOSE] > 0 and q[Q_PRE_CLOSE] > 0:
                    ratio = q[Q_PRE_CLOSE] / prev_q[Q_CLOSE]
                    if ratio < 0.88 or ratio > 1.12:
                        p.entry_price *= ratio
                        p.stop_price *= ratio
                        p.init_stop_price *= ratio
                        p.tp1_price *= ratio
                        p.shares = max(100, int(round(p.shares / ratio / 100.0)) * 100)

            p.hold_days += 1
            o, h, l, c = q[Q_OPEN], q[Q_HIGH], q[Q_LOW], q[Q_CLOSE]
            if abs(o - h) < 1e-6 and abs(o - l) < 1e-6 and q[Q_CHG] <= -9.5:
                still_open.append(p)
                continue

            closed_all = False
            if o <= p.stop_price:
                exec_px = round(o * (1.0 - cfg.slippage_rate), 3)
                amt = exec_px * p.shares
                fee = calc_sell_fee(amt, cfg)
                cash += amt - fee
                gross = (exec_px - p.entry_price) * p.shares
                reason = "保本/锁利止损" if p.tp1_hit else "硬止损(跳空)"
                trades.append(TradeRecord(
                    p.pos_id, p.code, p.name, p.industry, p.strategy, p.entry_kind,
                    p.entry_date, dt, round(p.entry_price, 3), exec_px, p.shares,
                    round(gross, 2), round(fee + p.total_fee, 2), round(gross - fee - p.total_fee, 2),
                    round((exec_px / p.entry_price - 1.0) * 100.0, 2), p.hold_days, reason
                ))
                closed_all = True
                if not p.tp1_hit:
                    stop_cooldown_until[p.code] = idx + 10
            elif l <= p.stop_price:
                exec_px = round(p.stop_price * (1.0 - cfg.slippage_rate), 3)
                amt = exec_px * p.shares
                fee = calc_sell_fee(amt, cfg)
                cash += amt - fee
                gross = (exec_px - p.entry_price) * p.shares
                reason = "保本/锁利止损" if p.tp1_hit else "硬止损(盘中)"
                trades.append(TradeRecord(
                    p.pos_id, p.code, p.name, p.industry, p.strategy, p.entry_kind,
                    p.entry_date, dt, round(p.entry_price, 3), exec_px, p.shares,
                    round(gross, 2), round(fee + p.total_fee, 2), round(gross - fee - p.total_fee, 2),
                    round((exec_px / p.entry_price - 1.0) * 100.0, 2), p.hold_days, reason
                ))
                closed_all = True
                if not p.tp1_hit:
                    stop_cooldown_until[p.code] = idx + 10

            # TP1 分批止盈
            if not closed_all and not p.tp1_hit and h >= p.tp1_price:
                p.tp1_hit = True
                if p.shares >= 200:
                    sell_sh = (p.shares // 200) * 100
                    exec_px = round(max(o, p.tp1_price) * (1.0 - cfg.slippage_rate), 3)
                    amt = exec_px * sell_sh
                    fee = calc_sell_fee(amt, cfg)
                    cash += amt - fee
                    gross = (exec_px - p.entry_price) * sell_sh
                    part_fee = round(p.total_fee * (sell_sh / p.shares), 2)
                    p.total_fee = round(p.total_fee - part_fee, 2)
                    trades.append(TradeRecord(
                        p.pos_id, p.code, p.name, p.industry, p.strategy, p.entry_kind,
                        p.entry_date, dt, round(p.entry_price, 3), exec_px, sell_sh,
                        round(gross, 2), round(fee + part_fee, 2), round(gross - fee - part_fee, 2),
                        round((exec_px / p.entry_price - 1.0) * 100.0, 2), p.hold_days, "TP1分批止盈"
                    ))
                    p.shares -= sell_sh
                    p.stop_price = max(p.stop_price, round(p.entry_price * 1.005, 3))
                else:
                    p.stop_price = max(p.stop_price, round(p.entry_price * 1.03, 3))

            # 浮盈 +8% 保本线
            if not closed_all and not p.tp1_hit:
                if h >= p.entry_price * 1.08 or c >= p.entry_price * 1.07:
                    p.stop_price = max(p.stop_price, round(p.entry_price * 1.005, 3))

            # 移动止盈（破 MA20）
            if not closed_all and p.hold_days >= 3:
                ma20 = q[Q_MA20]
                if ma20 and c < ma20 and (p.tp1_hit or c > p.entry_price):
                    exec_px = round(c * (1.0 - cfg.slippage_rate), 3)
                    amt = exec_px * p.shares
                    fee = calc_sell_fee(amt, cfg)
                    cash += amt - fee
                    gross = (exec_px - p.entry_price) * p.shares
                    trades.append(TradeRecord(
                        p.pos_id, p.code, p.name, p.industry, p.strategy, p.entry_kind,
                        p.entry_date, dt, round(p.entry_price, 3), exec_px, p.shares,
                        round(gross, 2), round(fee + p.total_fee, 2), round(gross - fee - p.total_fee, 2),
                        round((exec_px / p.entry_price - 1.0) * 100.0, 2), p.hold_days, "移动止盈(破MA20)"
                    ))
                    closed_all = True

            # 时间止损
            t_days = 10 if p.strategy == "URT" else 8
            if not closed_all and not p.tp1_hit and p.hold_days >= t_days:
                ret_now = (c / p.entry_price - 1.0) * 100.0
                if ret_now <= 2.0:
                    exec_px = round(c * (1.0 - cfg.slippage_rate), 3)
                    amt = exec_px * p.shares
                    fee = calc_sell_fee(amt, cfg)
                    cash += amt - fee
                    gross = (exec_px - p.entry_price) * p.shares
                    trades.append(TradeRecord(
                        p.pos_id, p.code, p.name, p.industry, p.strategy, p.entry_kind,
                        p.entry_date, dt, round(p.entry_price, 3), exec_px, p.shares,
                        round(gross, 2), round(fee + p.total_fee, 2), round(gross - fee - p.total_fee, 2),
                        round((exec_px / p.entry_price - 1.0) * 100.0, 2), p.hold_days, "时间止损"
                    ))
                    closed_all = True
                    stop_cooldown_until[p.code] = idx + 10

            if not closed_all:
                still_open.append(p)
            else:
                pos_total = sum(t.net_pnl for t in trades if t.pos_id == p.pos_id)
                if pos_total <= 0:
                    consec_losses += 1
                    if consec_losses >= 3:
                        freeze_days_left = max(freeze_days_left, 3)
                else:
                    consec_losses = 0

        positions = still_open

        # ---------- 2. 撮合挂单池（SMC OB/FVG 精准限价回踩买入） ----------
        if freeze_days_left > 0:
            freeze_days_left -= 1
            pending_orders.clear()
        elif idx > 0:
            prev_dt = trade_dates[idx - 1]
            regime = regimes[prev_dt]
            if regime["max_pos"] == 0:
                pending_orders.clear()
            else:
                # 清理过期挂单
                for code_k in list(pending_orders.keys()):
                    if pending_orders[code_k].expire_idx < idx:
                        del pending_orders[code_k]

                # 按分层优先级 + 是否SMC区间 + 分数排序
                if cfg.priority_tier:
                    ordered = sorted(
                        pending_orders.values(),
                        key=lambda x: (
                            0 if x.strategy in ("CSB", "URT") else 1,
                            0 if x.entry_kind != "OPEN_FALLBACK" else 1,
                            -x.score
                        )
                    )
                else:
                    ordered = sorted(pending_orders.values(), key=lambda x: (-1 if x.entry_kind != "OPEN_FALLBACK" else 0, -x.score))
                opened_today = 0
                cur_open_slots = open_pos_count_before_day

                for po in ordered:
                    if cur_open_slots >= regime["max_pos"] or len(positions) >= regime["max_pos"]:
                        break
                    if weekly_opens[wk] >= cfg.max_weekly_opens or opened_today >= 2:
                        break
                    if po.code in open_codes_before_day or any(p.code == po.code for p in positions):
                        pending_orders.pop(po.code, None)
                        continue
                    if stop_cooldown_until.get(po.code, -1) > idx:
                        pending_orders.pop(po.code, None)
                        continue
                    if po.industry != "未知行业" and (po.industry in open_inds_before_day or any(p.industry == po.industry for p in positions)):
                        continue

                    q = quotes.get(po.code, {}).get(dt)
                    if not q or q[Q_VOL] <= 0:
                        continue
                    o, h, l, c = q[Q_OPEN], q[Q_HIGH], q[Q_LOW], q[Q_CLOSE]
                    # 一字涨停或跌停不成交
                    if abs(o - h) < 1e-6 and abs(o - l) < 1e-6 and abs(q[Q_CHG]) >= 9.5:
                        continue

                    fill_px = None
                    if po.entry_kind in ("SMC_OB", "SMC_FVG"):
                        # 如果直接低开跌穿结构止损位，说明 OB/FVG 支撑失效，撤销挂单！
                        if o <= po.stop_price:
                            pending_orders.pop(po.code, None)
                            continue
                        # 盘中回踩到限价挂单价（且收盘/盘中未先跌穿？这里按限价挂单：只要 low <= limit_price 即成交）
                        if l <= po.limit_price:
                            # 若开盘就在限价下方（处于区间内部且高于止损），以开盘价成交；否则以限价成交
                            raw_fill = min(o, po.limit_price)
                            # 若当日收盘直接暴跌穿止损（极端同日打穿），仍需计入真实风险，不可偷看收盘价逃单
                            fill_px = round(raw_fill * (1.0 + cfg.slippage_rate), 3)
                    else:
                        # OPEN_FALLBACK（非严格模式下的 URT/CSB 次日开盘入场）
                        prev_q = quotes.get(po.code, {}).get(prev_dt)
                        if prev_q and prev_q[Q_CLOSE] > 0:
                            gap = (o / prev_q[Q_CLOSE] - 1.0) * 100.0
                            if gap <= 4.0 and prev_q[Q_CHG] <= 6.0:
                                fill_px = round(o * (1.0 + cfg.slippage_rate), 3)
                        pending_orders.pop(po.code, None)

                    if fill_px is None:
                        continue
                    if not (cfg.min_price <= fill_px <= cfg.max_price):
                        pending_orders.pop(po.code, None)
                        continue

                    # 确定最终止损位（贴合 OB/FVG 下沿，限制在 3%~7% 合理空间内）
                    if po.entry_kind in ("SMC_OB", "SMC_FVG"):
                        init_stop = po.stop_price
                        # 确保止损距离至少 2.5%，最多 7.5%
                        init_stop = min(init_stop, round(fill_px * 0.975, 3))
                        init_stop = max(init_stop, round(fill_px * 0.925, 3))
                    else:
                        init_stop = round(fill_px * (1.0 - min(0.075, max(0.055, q[Q_ATR10] / 100.0 * 1.4))), 3)

                    risk_per_share = fill_px - init_stop
                    if risk_per_share <= 0:
                        pending_orders.pop(po.code, None)
                        continue

                    total_eq = get_total_equity(dt)
                    cur_mv = total_eq - cash
                    if cur_mv / total_eq >= regime["max_weight"] - 0.05:
                        break

                    risk_mult = 0.5 if (half_risk_week == wk or consec_losses >= 2) else 1.0
                    risk_budget = total_eq * cfg.risk_pct * risk_mult
                    shares_by_risk = int(math.floor(risk_budget / risk_per_share / 100.0)) * 100
                    avail_cash = min(cash, cash_before_day)
                    max_amt = min(avail_cash * 0.995, total_eq * cfg.max_single_weight, max(0.0, total_eq * regime["max_weight"] - cur_mv))
                    shares_by_cap = int(math.floor(max_amt / fill_px / 100.0)) * 100
                    shares = min(shares_by_risk, shares_by_cap)
                    if shares < 100:
                        continue

                    cost_amt = fill_px * shares
                    fee = calc_buy_fee(cost_amt, cfg)
                    if cost_amt + fee > avail_cash:
                        shares -= 100
                        if shares < 100:
                            continue
                        cost_amt = fill_px * shares
                        fee = calc_buy_fee(cost_amt, cfg)

                    cash -= (cost_amt + fee)
                    cash_before_day -= (cost_amt + fee)
                    pos_seq += 1
                    tp1_pct = 0.15 if po.strategy == "URT" else 0.12
                    positions.append(Position(
                        pos_id=pos_seq, code=po.code, name=po.name, industry=po.industry,
                        strategy=po.strategy, entry_kind=po.entry_kind, entry_date=dt,
                        entry_price=fill_px, shares=shares, init_shares=shares,
                        stop_price=init_stop, init_stop_price=init_stop,
                        tp1_price=round(fill_px * (1.0 + tp1_pct), 3),
                        total_fee=fee
                    ))
                    pending_orders.pop(po.code, None)
                    weekly_opens[wk] += 1
                    opened_today += 1
                    cur_open_slots += 1
                    if po.industry != "未知行业":
                        open_inds_before_day.add(po.industry)

        # ---------- 3. 今日(T)盘后扫描 GMS/URT/CSB 信号 -> 融合 SMC OB/FVG 写入明日观察挂单池 ----------
        regime_today = regimes[dt]
        if regime_today["max_pos"] > 0 and freeze_days_left == 0:
            day_cands = cands_by_date.get(dt, [])
            for c in day_cands:
                code = c["code"]
                if any(p.code == code for p in positions) or stop_cooldown_until.get(code, -1) > idx:
                    continue
                q_t = quotes.get(code, {}).get(dt)
                if not q_t or q_t[Q_VOL] <= 0:
                    continue
                close_t = q_t[Q_CLOSE]
                if not (cfg.min_price <= close_t <= cfg.max_price):
                    continue
                if q_t[Q_ATR10] > cfg.max_atr10_pct:
                    continue

                zone = find_bullish_smc_zone(smc_timeline, code, dt, close_t)
                if zone is not None:
                    kind, zl, zh, smc_dir = zone
                    # 若当前 SMC 刚转空头则跳过
                    if smc_dir == "bearish":
                        continue
                    if cfg.priority_tier and c["strategy"] == "GMS" and q_t[Q_CHG] > 6.0:
                        continue
                    # 精准挂单价：看涨 OB/FVG 上沿（若现价已在区间内，挂在现价略下方 0.5% 接针）
                    limit_px = round(min(zh * 1.003, close_t * 0.995), 3)
                    # 结构止损放在支撑区下沿下方 1.5%
                    stop_px = round(zl * 0.985, 3)
                    if stop_px >= limit_px * 0.985:
                        stop_px = round(limit_px * 0.95, 3)
                    if (limit_px - stop_px) / limit_px > 0.08:
                        stop_px = round(limit_px * 0.93, 3)
                    po = PendingOrder(
                        code=code, name=c["name"], industry=c["industry"],
                        strategy=c["strategy"], signal_date=dt, score=c["score"] + 15.0,
                        entry_kind=kind, limit_price=limit_px, zone_low=zl, zone_high=zh,
                        stop_price=stop_px, expire_idx=idx + cfg.zone_valid_days
                    )
                    if code not in pending_orders or po.score > pending_orders[code].score:
                        pending_orders[code] = po
                elif not cfg.strict_zone and c["strategy"] in ("URT", "CSB") and q_t[Q_CHG] <= 6.0:
                    # 非严格模式：允许 URT / CSB 在无 OB/FVG 时走次日开盘补充（1日有效）
                    po = PendingOrder(
                        code=code, name=c["name"], industry=c["industry"],
                        strategy=c["strategy"], signal_date=dt, score=c["score"],
                        entry_kind="OPEN_FALLBACK", limit_price=0.0, zone_low=0.0, zone_high=0.0,
                        stop_price=round(close_t * 0.94, 3), expire_idx=idx + 1
                    )
                    if code not in pending_orders:
                        pending_orders[code] = po

        # ---------- 4. 收盘净值与周/月熔断 ----------
        end_eq = get_total_equity(dt)
        equity_curve.append({"date": dt, "equity": round(end_eq, 2), "pos_count": len(positions)})

        wk_dd = end_eq / week_start_eq[wk] - 1.0
        if wk_dd <= -0.04 and half_risk_week != (wk[0], wk[1] + 1):
            half_risk_week = (wk[0], wk[1] + 1)
            week_breaker_hits += 1
        m_dd = end_eq / month_start_eq[ym] - 1.0
        if m_dd <= -0.08 and freeze_days_left == 0:
            freeze_days_left = 5
            month_breaker_hits += 1

    # 汇总
    final_eq = equity_curve[-1]["equity"] if equity_curve else cfg.initial_capital
    total_ret = (final_eq / cfg.initial_capital - 1.0) * 100.0
    peak = cfg.initial_capital
    max_dd = 0.0
    max_dd_dt = ""
    for pt in equity_curve:
        if pt["equity"] > peak:
            peak = pt["equity"]
        dd = (pt["equity"] / peak - 1.0) * 100.0
        if dd < max_dd:
            max_dd = dd
            max_dd_dt = pt["date"]

    by_pos: Dict[int, dict] = {}
    for tr in trades:
        if tr.pos_id not in by_pos:
            by_pos[tr.pos_id] = {
                "pos_id": tr.pos_id, "code": tr.code, "name": tr.name,
                "strategy": tr.strategy, "entry_kind": tr.entry_kind,
                "entry_date": tr.entry_date, "exit_date": tr.exit_date,
                "net_pnl": 0.0, "hold_days": tr.hold_days, "reasons": []
            }
        by_pos[tr.pos_id]["net_pnl"] += tr.net_pnl
        by_pos[tr.pos_id]["exit_date"] = max(by_pos[tr.pos_id]["exit_date"], tr.exit_date)
        by_pos[tr.pos_id]["hold_days"] = max(by_pos[tr.pos_id]["hold_days"], tr.hold_days)
        by_pos[tr.pos_id]["reasons"].append(tr.exit_reason)

    closed = list(by_pos.values())
    wins = [x for x in closed if x["net_pnl"] > 0]
    losses = [x for x in closed if x["net_pnl"] <= 0]
    aw = sum(x["net_pnl"] for x in wins) / len(wins) if wins else 0.0
    al = abs(sum(x["net_pnl"] for x in losses) / len(losses)) if losses else 0.0

    # 分策略统计
    strat_stats = {}
    for st in ("GMS", "URT", "CSB"):
        sub = [x for x in closed if x["strategy"] == st]
        sw = [x for x in sub if x["net_pnl"] > 0]
        sl = [x for x in sub if x["net_pnl"] <= 0]
        saw = sum(x["net_pnl"] for x in sw) / len(sw) if sw else 0.0
        sal = abs(sum(x["net_pnl"] for x in sl) / len(sl)) if sl else 0.0
        strat_stats[st] = {
            "count": len(sub),
            "win_rate": round(len(sw) / len(sub) * 100.0, 1) if sub else 0.0,
            "payoff": round(saw / sal, 2) if sal > 0 else 0.0,
            "net_pnl": round(sum(x["net_pnl"] for x in sub), 2),
        }

    # 分入场方式统计
    kind_stats = {}
    for kd in ("SMC_OB", "SMC_FVG", "OPEN_FALLBACK"):
        sub = [x for x in closed if x["entry_kind"] == kd]
        if not sub:
            continue
        sw = [x for x in sub if x["net_pnl"] > 0]
        sl = [x for x in sub if x["net_pnl"] <= 0]
        saw = sum(x["net_pnl"] for x in sw) / len(sw) if sw else 0.0
        sal = abs(sum(x["net_pnl"] for x in sl) / len(sl)) if sl else 0.0
        kind_stats[kd] = {
            "count": len(sub),
            "win_rate": round(len(sw) / len(sub) * 100.0, 1),
            "payoff": round(saw / sal, 2) if sal > 0 else 0.0,
            "net_pnl": round(sum(x["net_pnl"] for x in sub), 2),
        }

    # 去极值检验
    by_pnl = sorted(closed, key=lambda x: x["net_pnl"], reverse=True)
    tot_net = sum(x["net_pnl"] for x in closed)
    ex_top1 = round(tot_net - by_pnl[0]["net_pnl"], 2) if len(by_pnl) >= 1 else 0.0
    ex_top2 = round(tot_net - by_pnl[0]["net_pnl"] - by_pnl[1]["net_pnl"], 2) if len(by_pnl) >= 2 else 0.0

    # 最大连亏
    max_cl, cur_cl, cur_ca, max_ca = 0, 0, 0.0, 0.0
    for x in sorted(closed, key=lambda k: k["pos_id"]):
        if x["net_pnl"] <= 0:
            cur_cl += 1
            cur_ca += x["net_pnl"]
            max_cl = max(max_cl, cur_cl)
            max_ca = min(max_ca, cur_ca)
        else:
            cur_cl, cur_ca = 0, 0.0

    return {
        "summary": {
            "start_date": trade_dates[0], "end_date": trade_dates[-1], "trading_days": len(trade_dates),
            "final_equity": final_eq, "total_return_pct": round(total_ret, 2),
            "max_drawdown_pct": round(max_dd, 2), "max_drawdown_date": max_dd_dt,
            "closed_positions": len(closed),
            "avg_weekly_opens": round(sum(weekly_opens.values()) / max(1, len(trade_dates) / 5.0), 2),
            "win_rate_pct": round(len(wins) / len(closed) * 100.0, 1) if closed else 0.0,
            "avg_win": round(aw, 2), "avg_loss": round(al, 2),
            "payoff_ratio": round(aw / al, 2) if al > 0 else 0.0,
            "total_fee": round(sum(t.fee for t in trades), 2),
            "week_breaker_hits": week_breaker_hits, "month_breaker_hits": month_breaker_hits,
            "ex_top1_pnl": ex_top1, "ex_top2_pnl": ex_top2,
            "max_consec_loss": max_cl, "max_consec_loss_amt": round(max_ca, 2),
        },
        "strat_stats": strat_stats,
        "kind_stats": kind_stats,
        "top3": [{"code": x["code"], "name": x["name"], "strategy": x["strategy"], "kind": x["entry_kind"], "net_pnl": round(x["net_pnl"], 2), "dates": f"{x['entry_date']}~{x['exit_date']}"} for x in by_pnl[:3]],
        "worst3": [{"code": x["code"], "name": x["name"], "strategy": x["strategy"], "kind": x["entry_kind"], "net_pnl": round(x["net_pnl"], 2), "dates": f"{x['entry_date']}~{x['exit_date']}"} for x in by_pnl[-3:]],
        "trades": [asdict(t) for t in trades],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2025-09-01")
    parser.add_argument("--end", default="2026-12-31")
    parser.add_argument("--capital", type=float, default=30000.0)
    parser.add_argument("--strict-zone", action="store_true", help="严格模式: 仅做SMC看涨OB/FVG限价回踩入场")
    parser.add_argument("--priority-tier", action="store_true", help="分层模式: CSB/URT第一梯队优先, GMS严选(score>=90&RS>=80&SMC OB/FVG)第二梯队补充")
    parser.add_argument("--output-json", default="")
    args = parser.parse_args()

    cfg = SimConfig(start_date=args.start, end_date=args.end, initial_capital=args.capital, strict_zone=args.strict_zone, priority_tier=args.priority_tier)
    mode_name = "CSB/URT优先+GMS严选×SMC(OB/FVG)" if cfg.priority_tier else ("严格SMC(OB/FVG)回踩挂单" if cfg.strict_zone else "SMC(OB/FVG)优先+URT/CSB开盘补充")
    print(f"[模拟启动] 三策略(GMS+URT+CSB) × {mode_name} | {cfg.start_date}~{cfg.end_date} | R={cfg.risk_pct*100:.1f}%", flush=True)

    with engine.connect() as conn:
        try:
            conn.execute(text("SET idle_in_transaction_session_timeout = '300s'"))
        except Exception:
            conn.rollback()
        trade_dates, regimes = load_market_regimes(conn, cfg.start_date, cfg.end_date)
        basic_map = load_basic_info(conn)
        cands = load_three_strategy_signals(conn, cfg.start_date, cfg.end_date, basic_map, cfg.allow_cyb, cfg.priority_tier)
        all_codes = sorted({c["code"] for lst in cands.values() for c in lst})
        print(f"[数据加载] 交易日={len(trade_dates)} | 候选股={len(all_codes)} | 信号数={sum(len(v) for v in cands.values())}", flush=True)
        smc_tl = load_smc_ob_fvg(conn, all_codes, cfg.start_date, cfg.end_date)
        quotes = load_quotes_and_ma(conn, all_codes, cfg.start_date, cfg.end_date)
        idx_rows = conn.execute(text("SELECT close FROM index_historical_quotes WHERE code='000001' AND trade_date>=:s AND trade_date<=:e ORDER BY trade_date ASC"), {"s": cfg.start_date, "e": cfg.end_date}).fetchall()
        bench = round((float(idx_rows[-1][0]) / float(idx_rows[0][0]) - 1.0) * 100.0, 2) if len(idx_rows) >= 2 else 0.0

    res = run_simulation(cfg, trade_dates, regimes, cands, smc_tl, quotes)
    s = res["summary"]
    print("\n" + "=" * 72)
    print(f"📊 战报 [{mode_name}] ({s['start_date']} ~ {s['end_date']})")
    print("=" * 72)
    print(f"期末权益: {s['final_equity']:,.2f} 元 | 总收益: {s['total_return_pct']:+.2f}% (上证: {bench:+.2f}%) | 最大回撤: {s['max_drawdown_pct']:.2f}%")
    print(f"平仓笔数: {s['closed_positions']} 笔 | 周均开仓: {s['avg_weekly_opens']} 笔 | 胜率: {s['win_rate_pct']:.1f}% | 盈亏比: {s['payoff_ratio']:.2f} (均盈+{s['avg_win']:.0f}/均亏-{s['avg_loss']:.0f})")
    print(f"资金安全体检: 去Top1净盈亏={s['ex_top1_pnl']:+.2f} | 去Top2净盈亏={s['ex_top2_pnl']:+.2f} | 最大连亏={s['max_consec_loss']}笔({s['max_consec_loss_amt']:.2f}元) | 周/月熔断={s['week_breaker_hits']}/{s['month_breaker_hits']}")
    print("--- 分策略 ---")
    for st, v in res["strat_stats"].items():
        print(f"  {st:4s}: {v['count']:2d}笔 | 胜率 {v['win_rate']:5.1f}% | 盈亏比 {v['payoff']:4.2f} | 净盈亏 {v['net_pnl']:+8.2f} 元")
    print("--- 分入场方式 ---")
    for kd, v in res["kind_stats"].items():
        print(f"  {kd:14s}: {v['count']:2d}笔 | 胜率 {v['win_rate']:5.1f}% | 盈亏比 {v['payoff']:4.2f} | 净盈亏 {v['net_pnl']:+8.2f} 元")
    print("Top3 盈利:", res["top3"])
    print("Worst3 亏损:", res["worst3"])

    if args.output_json:
        with open(args.output_json, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
