#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
阿里云纯【聪明钱结构策略 (SMC)】单独模拟测试引擎（3万元资金，继承 v1.3 资金安全风控骨架）

自动覆盖两套纯 SMC 测试：
1. 【纯 SMC 结构事件策略 (smc_structure_events，全 16 个月 2025-09 ~ 2026-12)】：
   - 日线出现看涨 CHoCH（结构破转）或看涨 BOS（顺势突破）且存在下方有效看涨 OB / FVG 支撑区；
   - 5 日限价回踩挂单（挂在 OB/FVG 上沿），结构止损放在区下沿下方 1.5%；
   - 叠加 RS >= 70 + v1.3 风控（R=1.5%、MA60 牛熊线、浮盈+8%保本、TP1=+12%卖一半、破MA20移动止盈、10日冷却）。
2. 【纯 SMC 独立选股策略 (smc_signal_trace，全覆盖其库内全部可用区间)】：
   - 直接使用 smc_signal_trace 中 entry_signal = true（含 SMC_RETEST_CONFIRM / SMC_IDM_REVERSAL / SMC_BOS_PULLBACK），
   - 直接使用策略自带的 stop_loss 与 tp1/tp2 结构点位！
"""

from __future__ import annotations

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


def is_tradable_board(code: str, name: str) -> bool:
    if not code or len(code) != 6:
        return False
    uname = (name or "").upper()
    if "ST" in uname or "退" in uname:
        return False
    if code.startswith(("688", "689", "8", "4", "9", "300", "301")):
        return False
    return code.startswith(("60", "00"))


def calc_buy_fee(amount: float) -> float:
    return round(max(amount * 0.00025, 5.0) + amount * 0.00001, 2)


def calc_sell_fee(amount: float) -> float:
    return round(max(amount * 0.00025, 5.0) + amount * 0.0005 + amount * 0.00001, 2)


def load_market_regimes(conn, start_date: str, end_date: str):
    warm_s = (datetime.strptime(start_date, "%Y-%m-%d") - timedelta(days=110)).strftime("%Y-%m-%d")
    rows = conn.execute(text("""
        SELECT trade_date::text AS dt, close
        FROM index_historical_quotes
        WHERE code = '000001' AND trade_date >= :ws AND trade_date <= :e
        ORDER BY trade_date ASC
    """), {"ws": warm_s, "e": end_date}).fetchall()
    closes = [float(r[1]) for r in rows]
    dates = [r[0] for r in rows]
    trade_dates, regimes = [], {}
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
        cfg_map = {
            "GREEN":  {"state": "GREEN",  "max_pos": 3, "max_weight": 0.90},
            "YELLOW": {"state": "YELLOW", "max_pos": 2, "max_weight": 0.60},
            "ORANGE": {"state": "ORANGE", "max_pos": 0, "max_weight": 0.00},
            "RED":    {"state": "RED",    "max_pos": 0, "max_weight": 0.00},
        }
        regimes[dt] = cfg_map[state]
    return trade_dates, regimes


def load_quotes_and_ma(conn, codes: List[str], start_date: str, end_date: str):
    if not codes:
        return {}
    warm_s = (datetime.strptime(start_date, "%Y-%m-%d") - timedelta(days=55)).strftime("%Y-%m-%d")
    keep_from = (datetime.strptime(start_date, "%Y-%m-%d") - timedelta(days=5)).strftime("%Y-%m-%d")
    quotes = {}
    for i in range(0, len(codes), 150):
        chunk = codes[i:i + 150]
        rows = conn.execute(text("""
            SELECT code, date, open, high, low, close, pre_close, change_percent, volume
            FROM historical_quotes
            WHERE code = ANY(:codes) AND date >= :ws AND date <= :e
            ORDER BY code, date ASC
        """), {"codes": chunk, "ws": warm_s, "e": end_date}).fetchall()
        tr_hist = defaultdict(list)
        cl_hist = defaultdict(list)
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
            ma10 = sum(ch[-10:]) / 10.0 if n >= 10 else None
            ma20 = sum(ch[-20:]) / 20.0 if n >= 20 else None
            ma30 = sum(ch) / 30.0 if n >= 30 else None
            if dt < keep_from:
                continue
            if code not in quotes:
                quotes[code] = {}
            quotes[code][dt] = (float(o), float(h), float(l), cf, pc_val, float(chg or 0.0), float(vol or 0.0), atr10, ma10, ma20, ma30)
        del rows, tr_hist, cl_hist
    return quotes


def run_smc_backtest(label: str, trade_dates: List[str], regimes: dict, signals_by_date: dict, quotes: dict,
                     use_limit_retest: bool = True, capital: float = 30000.0, risk_pct: float = 0.015):
    cash = capital
    positions = []
    pending = {}
    trades = []
    equity_curve = []
    pos_seq = 0

    weekly_opens = defaultdict(int)
    week_start_eq = {}
    month_start_eq = {}
    half_risk_week = None
    freeze_days = 0
    wk_hits = m_hits = 0
    cooldown = {}
    consec_losses = 0

    def get_eq(dt):
        mv = sum(p["shares"] * (quotes.get(p["code"], {}).get(dt)[Q_CLOSE] if quotes.get(p["code"], {}).get(dt) else p["entry_price"]) for p in positions)
        return cash + mv

    for idx, dt in enumerate(trade_dates):
        d_obj = datetime.strptime(dt, "%Y-%m-%d").date()
        wk = (d_obj.isocalendar()[0], d_obj.isocalendar()[1])
        ym = dt[:7]
        eq_o = get_eq(dt)
        week_start_eq.setdefault(wk, eq_o)
        month_start_eq.setdefault(ym, eq_o)

        open_codes = {p["code"] for p in positions}
        open_inds = {p["industry"] for p in positions if p["industry"] != "未知行业"}
        open_cnt = len(positions)
        cash_before = cash

        # 1. 持仓风控（严格 T+1）
        still = []
        for p in positions:
            q = quotes.get(p["code"], {}).get(dt)
            if not q or q[Q_VOL] <= 0:
                still.append(p)
                continue
            if idx > 0:
                pq = quotes.get(p["code"], {}).get(trade_dates[idx - 1])
                if pq and pq[Q_CLOSE] > 0 and q[Q_PRE_CLOSE] > 0:
                    r = q[Q_PRE_CLOSE] / pq[Q_CLOSE]
                    if r < 0.88 or r > 1.12:
                        p["entry_price"] *= r
                        p["stop_price"] *= r
                        p["tp1_price"] *= r
                        p["shares"] = max(100, int(round(p["shares"] / r / 100.0)) * 100)
            p["hold_days"] += 1
            o, h, l, c = q[Q_OPEN], q[Q_HIGH], q[Q_LOW], q[Q_CLOSE]
            if abs(o - h) < 1e-6 and abs(o - l) < 1e-6 and q[Q_CHG] <= -9.5:
                still.append(p)
                continue

            closed = False
            if o <= p["stop_price"] or l <= p["stop_price"]:
                raw_px = o if o <= p["stop_price"] else p["stop_price"]
                ex_px = round(raw_px * 0.999, 3)
                amt = ex_px * p["shares"]
                fee = calc_sell_fee(amt)
                cash += amt - fee
                gross = (ex_px - p["entry_price"]) * p["shares"]
                reason = "保本/锁利止损" if p["tp1_hit"] else ("硬止损(跳空)" if o <= p["stop_price"] else "硬止损(盘中)")
                trades.append({
                    "pos_id": p["pos_id"], "code": p["code"], "name": p["name"], "industry": p["industry"],
                    "signal_type": p["signal_type"], "entry_date": p["entry_date"], "exit_date": dt,
                    "entry_price": round(p["entry_price"], 3), "exit_price": ex_px, "shares": p["shares"],
                    "gross_pnl": round(gross, 2), "fee": round(fee + p["total_fee"], 2),
                    "net_pnl": round(gross - fee - p["total_fee"], 2),
                    "ret_pct": round((ex_px / p["entry_price"] - 1.0) * 100.0, 2),
                    "hold_days": p["hold_days"], "exit_reason": reason
                })
                closed = True
                if not p["tp1_hit"]:
                    cooldown[p["code"]] = idx + 10

            if not closed and not p["tp1_hit"] and h >= p["tp1_price"]:
                p["tp1_hit"] = True
                if p["shares"] >= 200:
                    sell_sh = (p["shares"] // 200) * 100
                    ex_px = round(max(o, p["tp1_price"]) * 0.999, 3)
                    amt = ex_px * sell_sh
                    fee = calc_sell_fee(amt)
                    cash += amt - fee
                    gross = (ex_px - p["entry_price"]) * sell_sh
                    pf = round(p["total_fee"] * (sell_sh / p["shares"]), 2)
                    p["total_fee"] = round(p["total_fee"] - pf, 2)
                    trades.append({
                        "pos_id": p["pos_id"], "code": p["code"], "name": p["name"], "industry": p["industry"],
                        "signal_type": p["signal_type"], "entry_date": p["entry_date"], "exit_date": dt,
                        "entry_price": round(p["entry_price"], 3), "exit_price": ex_px, "shares": sell_sh,
                        "gross_pnl": round(gross, 2), "fee": round(fee + pf, 2),
                        "net_pnl": round(gross - fee - pf, 2),
                        "ret_pct": round((ex_px / p["entry_price"] - 1.0) * 100.0, 2),
                        "hold_days": p["hold_days"], "exit_reason": "TP1分批止盈"
                    })
                    p["shares"] -= sell_sh
                    p["stop_price"] = max(p["stop_price"], round(p["entry_price"] * 1.005, 3))
                else:
                    p["stop_price"] = max(p["stop_price"], round(p["entry_price"] * 1.03, 3))

            if not closed and not p["tp1_hit"]:
                if h >= p["entry_price"] * 1.08 or c >= p["entry_price"] * 1.07:
                    p["stop_price"] = max(p["stop_price"], round(p["entry_price"] * 1.005, 3))

            if not closed and p["hold_days"] >= 3:
                ma20 = q[Q_MA20]
                if ma20 and c < ma20 and (p["tp1_hit"] or c > p["entry_price"]):
                    ex_px = round(c * 0.999, 3)
                    amt = ex_px * p["shares"]
                    fee = calc_sell_fee(amt)
                    cash += amt - fee
                    gross = (ex_px - p["entry_price"]) * p["shares"]
                    trades.append({
                        "pos_id": p["pos_id"], "code": p["code"], "name": p["name"], "industry": p["industry"],
                        "signal_type": p["signal_type"], "entry_date": p["entry_date"], "exit_date": dt,
                        "entry_price": round(p["entry_price"], 3), "exit_price": ex_px, "shares": p["shares"],
                        "gross_pnl": round(gross, 2), "fee": round(fee + p["total_fee"], 2),
                        "net_pnl": round(gross - fee - p["total_fee"], 2),
                        "ret_pct": round((ex_px / p["entry_price"] - 1.0) * 100.0, 2),
                        "hold_days": p["hold_days"], "exit_reason": "移动止盈(破MA20)"
                    })
                    closed = True

            if not closed and not p["tp1_hit"] and p["hold_days"] >= 10:
                if (c / p["entry_price"] - 1.0) * 100.0 <= 2.0:
                    ex_px = round(c * 0.999, 3)
                    amt = ex_px * p["shares"]
                    fee = calc_sell_fee(amt)
                    cash += amt - fee
                    gross = (ex_px - p["entry_price"]) * p["shares"]
                    trades.append({
                        "pos_id": p["pos_id"], "code": p["code"], "name": p["name"], "industry": p["industry"],
                        "signal_type": p["signal_type"], "entry_date": p["entry_date"], "exit_date": dt,
                        "entry_price": round(p["entry_price"], 3), "exit_price": ex_px, "shares": p["shares"],
                        "gross_pnl": round(gross, 2), "fee": round(fee + p["total_fee"], 2),
                        "net_pnl": round(gross - fee - p["total_fee"], 2),
                        "ret_pct": round((ex_px / p["entry_price"] - 1.0) * 100.0, 2),
                        "hold_days": p["hold_days"], "exit_reason": "时间止损"
                    })
                    closed = True
                    cooldown[p["code"]] = idx + 10

            if not closed:
                still.append(p)
            else:
                ptot = sum(t["net_pnl"] for t in trades if t["pos_id"] == p["pos_id"])
                if ptot <= 0:
                    consec_losses += 1
                    if consec_losses >= 3:
                        freeze_days = max(freeze_days, 3)
                else:
                    consec_losses = 0
        positions = still

        # 2. 撮合挂单
        if freeze_days > 0:
            freeze_days -= 1
            pending.clear()
        elif idx > 0:
            prev_dt = trade_dates[idx - 1]
            reg = regimes[prev_dt]
            if reg["max_pos"] == 0:
                pending.clear()
            else:
                for ck in list(pending.keys()):
                    if pending[ck]["expire_idx"] < idx:
                        del pending[ck]
                ordered = sorted(pending.values(), key=lambda x: -x["score"])
                opened_today = 0
                slots = open_cnt
                for po in ordered:
                    if slots >= reg["max_pos"] or len(positions) >= reg["max_pos"]:
                        break
                    if weekly_opens[wk] >= 2 or opened_today >= 2:
                        break
                    if po["code"] in open_codes or any(p["code"] == po["code"] for p in positions):
                        pending.pop(po["code"], None)
                        continue
                    if cooldown.get(po["code"], -1) > idx:
                        pending.pop(po["code"], None)
                        continue
                    if po["industry"] != "未知行业" and (po["industry"] in open_inds or any(p["industry"] == po["industry"] for p in positions)):
                        continue
                    q = quotes.get(po["code"], {}).get(dt)
                    if not q or q[Q_VOL] <= 0:
                        continue
                    o, h, l, c = q[Q_OPEN], q[Q_HIGH], q[Q_LOW], q[Q_CLOSE]
                    if abs(o - h) < 1e-6 and abs(o - l) < 1e-6 and abs(q[Q_CHG]) >= 9.5:
                        continue

                    fill_px = None
                    if use_limit_retest and po["limit_price"] > 0:
                        if o <= po["stop_price"]:
                            pending.pop(po["code"], None)
                            continue
                        if l <= po["limit_price"]:
                            fill_px = round(min(o, po["limit_price"]) * 1.001, 3)
                    else:
                        pq = quotes.get(po["code"], {}).get(prev_dt)
                        if pq and pq[Q_CLOSE] > 0 and (o / pq[Q_CLOSE] - 1.0) * 100.0 <= 4.0:
                            fill_px = round(o * 1.001, 3)
                        pending.pop(po["code"], None)

                    if fill_px is None or not (5.0 <= fill_px <= 35.0):
                        continue

                    init_stop = po["stop_price"]
                    init_stop = min(init_stop, round(fill_px * 0.975, 3))
                    init_stop = max(init_stop, round(fill_px * 0.925, 3))
                    rps = fill_px - init_stop
                    if rps <= 0:
                        pending.pop(po["code"], None)
                        continue

                    eq_now = get_eq(dt)
                    cur_mv = eq_now - cash
                    if cur_mv / eq_now >= reg["max_weight"] - 0.05:
                        break
                    rmult = 0.5 if (half_risk_week == wk or consec_losses >= 2) else 1.0
                    sh_r = int(math.floor(eq_now * risk_pct * rmult / rps / 100.0)) * 100
                    avail = min(cash, cash_before)
                    max_amt = min(avail * 0.995, eq_now * 0.30, max(0.0, eq_now * reg["max_weight"] - cur_mv))
                    sh_c = int(math.floor(max_amt / fill_px / 100.0)) * 100
                    shares = min(sh_r, sh_c)
                    if shares < 100:
                        continue
                    cost = fill_px * shares
                    fee = calc_buy_fee(cost)
                    if cost + fee > avail:
                        shares -= 100
                        if shares < 100:
                            continue
                        cost = fill_px * shares
                        fee = calc_buy_fee(cost)

                    cash -= (cost + fee)
                    cash_before -= (cost + fee)
                    pos_seq += 1
                    tp1 = po.get("tp1_price") or round(fill_px * 1.12, 3)
                    if tp1 < fill_px * 1.08:
                        tp1 = round(fill_px * 1.12, 3)
                    positions.append({
                        "pos_id": pos_seq, "code": po["code"], "name": po["name"], "industry": po["industry"],
                        "signal_type": po["signal_type"], "entry_date": dt, "entry_price": fill_px,
                        "shares": shares, "stop_price": init_stop, "tp1_price": tp1,
                        "tp1_hit": False, "hold_days": 0, "total_fee": fee
                    })
                    pending.pop(po["code"], None)
                    weekly_opens[wk] += 1
                    opened_today += 1
                    slots += 1
                    if po["industry"] != "未知行业":
                        open_inds.add(po["industry"])

        # 3. T 日盘后新增 SMC 挂单
        if regimes[dt]["max_pos"] > 0 and freeze_days == 0:
            for sig in signals_by_date.get(dt, []):
                code = sig["code"]
                if any(p["code"] == code for p in positions) or cooldown.get(code, -1) > idx:
                    continue
                q_t = quotes.get(code, {}).get(dt)
                if not q_t or q_t[Q_VOL] <= 0 or q_t[Q_ATR10] > 6.5:
                    continue
                if not (5.0 <= q_t[Q_CLOSE] <= 35.0):
                    continue
                po = {**sig, "expire_idx": idx + (5 if use_limit_retest else 1)}
                if code not in pending or po["score"] > pending[code]["score"]:
                    pending[code] = po

        # 4. 净值与熔断
        end_eq = get_eq(dt)
        equity_curve.append({"date": dt, "equity": round(end_eq, 2)})
        if end_eq / week_start_eq[wk] - 1.0 <= -0.04 and half_risk_week != (wk[0], wk[1] + 1):
            half_risk_week = (wk[0], wk[1] + 1)
            wk_hits += 1
        if end_eq / month_start_eq[ym] - 1.0 <= -0.08 and freeze_days == 0:
            freeze_days = 5
            m_hits += 1

    # 汇总统计
    final_eq = equity_curve[-1]["equity"] if equity_curve else capital
    ret = (final_eq / capital - 1.0) * 100.0
    peak, max_dd, max_dd_dt = capital, 0.0, ""
    for pt in equity_curve:
        peak = max(peak, pt["equity"])
        dd = (pt["equity"] / peak - 1.0) * 100.0
        if dd < max_dd:
            max_dd, max_dd_dt = dd, pt["date"]

    by_pos = {}
    for tr in trades:
        pid = tr["pos_id"]
        if pid not in by_pos:
            by_pos[pid] = {
                "pos_id": pid, "code": tr["code"], "name": tr["name"], "signal_type": tr["signal_type"],
                "entry_date": tr["entry_date"], "exit_date": tr["exit_date"], "net_pnl": 0.0, "hold_days": tr["hold_days"]
            }
        by_pos[pid]["net_pnl"] += tr["net_pnl"]
        by_pos[pid]["exit_date"] = max(by_pos[pid]["exit_date"], tr["exit_date"])
        by_pos[pid]["hold_days"] = max(by_pos[pid]["hold_days"], tr["hold_days"])

    closed = list(by_pos.values())
    wins = [x for x in closed if x["net_pnl"] > 0]
    losses = [x for x in closed if x["net_pnl"] <= 0]
    aw = sum(x["net_pnl"] for x in wins) / len(wins) if wins else 0.0
    al = abs(sum(x["net_pnl"] for x in losses) / len(losses)) if losses else 0.0
    by_pnl = sorted(closed, key=lambda x: x["net_pnl"], reverse=True)
    tot_net = sum(x["net_pnl"] for x in closed)

    by_stype = defaultdict(list)
    for x in closed:
        by_stype[x["signal_type"]].append(x)

    print("\n" + "=" * 74)
    print(f"📊 [{label}] ({trade_dates[0]} ~ {trade_dates[-1]}, {len(trade_dates)} 交易日)")
    print("=" * 74)
    print(f"期末权益: {final_eq:,.2f} 元 | 总收益: {ret:+.2f}% | 最大回撤: {max_dd:.2f}% ({max_dd_dt}) | 熔断周/月: {wk_hits}/{m_hits}")
    print(f"已平仓: {len(closed)} 笔 | 周均开仓: {sum(weekly_opens.values()) / max(1, len(trade_dates)/5):.2f} | 胜率: {(len(wins)/len(closed)*100 if closed else 0):.1f}% | 盈亏比: {(aw/al if al else 0):.2f} (均盈+{aw:.0f}/均亏-{al:.0f})")
    if len(by_pnl) >= 2:
        print(f"去极值检验: 去Top1={tot_net - by_pnl[0]['net_pnl']:+.2f} | 去Top2={tot_net - by_pnl[0]['net_pnl'] - by_pnl[1]['net_pnl']:+.2f}")
    print("--- 分 SMC 信号类型 ---")
    for st, lst in sorted(by_stype.items()):
        sw = [x for x in lst if x["net_pnl"] > 0]
        sl = [x for x in lst if x["net_pnl"] <= 0]
        saw = sum(x["net_pnl"] for x in sw) / len(sw) if sw else 0
        sal = abs(sum(x["net_pnl"] for x in sl) / len(sl)) if sl else 0
        print(f"  {st:22s}: {len(lst):2d}笔 | 胜率 {len(sw)/len(lst)*100:5.1f}% | 盈亏比 {(saw/sal if sal else 0):4.2f} | 净盈亏 {sum(x['net_pnl'] for x in lst):+8.2f} 元")
    if by_pnl:
        print("Top3 盈利:", [(x["code"], x["name"], x["signal_type"], round(x["net_pnl"], 2), f"{x['entry_date']}~{x['exit_date']}") for x in by_pnl[:3]])
        print("Worst3 亏损:", [(x["code"], x["name"], x["signal_type"], round(x["net_pnl"], 2), f"{x['entry_date']}~{x['exit_date']}") for x in by_pnl[-3:]])
    return {"final_eq": final_eq, "ret": ret, "max_dd": max_dd, "trades": trades}


def main():
    with engine.connect() as conn:
        try:
            conn.execute(text("SET idle_in_transaction_session_timeout = '300s'"))
        except Exception:
            conn.rollback()

        # 先打印阿里云 smc_signal_trace 的完整数据范围
        print("=== 阿里云 smc_signal_trace 数据覆盖检查 ===", flush=True)
        rows = conn.execute(text("""
            SELECT signal_type, trade_grade, entry_signal, COUNT(1), MIN(trade_date), MAX(trade_date)
            FROM smc_signal_trace
            WHERE market_type = 'CN'
            GROUP BY signal_type, trade_grade, entry_signal
            ORDER BY COUNT(1) DESC LIMIT 15
        """)).fetchall()
        for r in rows:
            print(" ", r)

        basic_map = {str(r[0]): (r[1] or "", r[2] or "未知行业") for r in conn.execute(text("SELECT code, name, industry FROM stock_basic_info")).fetchall()}

        # ===== 实验 1：纯 SMC 结构事件策略 (2025-09-01 ~ 2026-12-31，全 16 个月) =====
        start_16, end_16 = "2025-09-01", "2026-12-31"
        trade_dates, regimes = load_market_regimes(conn, start_16, end_16)
        rs_rows = conn.execute(text("""
            SELECT date, code, rs_rating FROM rs_ratings
            WHERE market_type = 'CN' AND date >= :s AND date <= :e AND rs_rating >= 70
        """), {"s": start_16, "e": end_16}).fetchall()
        rs_map = {(r[0], str(r[1])): int(r[2]) for r in rs_rows if r[2] is not None}
        del rs_rows

        ev_rows = conn.execute(text("""
            SELECT code, trade_date::text AS dt, event_type, close,
                   nearest_ob_direction, nearest_ob_low, nearest_ob_high,
                   nearest_fvg_direction, nearest_fvg_low, nearest_fvg_high
            FROM smc_structure_events
            WHERE market_type = 'CN' AND period = 'daily' AND direction = 'bullish'
              AND trade_date >= :s AND trade_date <= :e
              AND (nearest_ob_direction = 'bullish' OR nearest_fvg_direction = 'bullish')
        """), {"s": start_16, "e": end_16}).fetchall()

        ev_signals = defaultdict(list)
        ev_codes = set()
        for code, dt, ev_type, close, ob_d, ob_l, ob_h, fvg_d, fvg_l, fvg_h in ev_rows:
            code = str(code)
            name, ind = basic_map.get(code, ("", "未知行业"))
            if not is_tradable_board(code, name):
                continue
            rs = rs_map.get((dt, code), 0)
            if rs < 75:
                continue
            cf = float(close or 0.0)
            if not (5.0 <= cf <= 35.0):
                continue
            # 取贴近下方 0%~10% 的看涨 OB 或 FVG
            zone = None
            if ob_d == "bullish" and ob_l and ob_h and ob_h > ob_l and cf * 0.88 <= ob_h <= cf * 1.015 and ob_l < cf * 0.995:
                zone = ("OB", float(ob_l), float(ob_h))
            elif fvg_d == "bullish" and fvg_l and fvg_h and fvg_h > fvg_l and cf * 0.88 <= fvg_h <= cf * 1.015 and fvg_l < cf * 0.995:
                zone = ("FVG", float(fvg_l), float(fvg_h))
            if not zone:
                continue
            zk, zl, zh = zone
            limit_px = round(min(zh * 1.003, cf * 0.995), 3)
            stop_px = round(zl * 0.985, 3)
            if stop_px >= limit_px * 0.985:
                stop_px = round(limit_px * 0.95, 3)
            if (limit_px - stop_px) / limit_px > 0.08:
                stop_px = round(limit_px * 0.93, 3)
            stype = f"SMC_{ev_type.upper()}_{zk}"
            score = rs + (10.0 if ev_type == "choch" else 5.0) + (5.0 if zk == "OB" else 0.0)
            ev_signals[dt].append({
                "code": code, "name": name, "industry": ind, "signal_type": stype,
                "score": score, "limit_price": limit_px, "stop_price": stop_px
            })
            ev_codes.add(code)

        print(f"\n[实验1数据] 纯SMC结构事件(RS>=75+看涨OB/FVG) 候选股={len(ev_codes)} | 信号条数={sum(len(v) for v in ev_signals.values())}", flush=True)
        quotes_1 = load_quotes_and_ma(conn, sorted(ev_codes), start_16, end_16)
        res1 = run_smc_backtest("纯SMC结构事件策略(CHoCH/BOS+OB/FVG回踩)", trade_dates, regimes, ev_signals, quotes_1, use_limit_retest=True)
        with open("/tmp/sim_aliyun_smc_events_only.json", "w", encoding="utf-8") as f:
            json.dump(res1, f, ensure_ascii=False, indent=2)

        # ===== 实验 2：纯 SMC 独立选股策略 (smc_signal_trace，若有 >= 20 个交易日历史则自动跑) =====
        st_rows = conn.execute(text("""
            SELECT code, trade_date::text AS dt, signal_type, trade_grade, score, close_price, zone_low, zone_high, stop_loss, tp1
            FROM smc_signal_trace
            WHERE market_type = 'CN' AND entry_signal = true
            ORDER BY trade_date ASC
        """)).fetchall()
        if st_rows:
            s_min, s_max = st_rows[0][1], st_rows[-1][1]
            td2, reg2 = load_market_regimes(conn, s_min, end_16)
            st_signals = defaultdict(list)
            st_codes = set()
            for code, dt, stype, grade, sc, close, zl, zh, sl, tp1 in st_rows:
                code = str(code)
                name, ind = basic_map.get(code, ("", "未知行业"))
                if not is_tradable_board(code, name):
                    continue
                cf = float(close or 0.0)
                if not (5.0 <= cf <= 35.0):
                    continue
                grade_bonus = {"S": 20.0, "A": 12.0, "B": 5.0}.get(str(grade or ""), 0.0)
                st_signals[dt].append({
                    "code": code, "name": name, "industry": ind,
                    "signal_type": f"{stype}({grade or '-'})",
                    "score": float(sc or 70.0) + grade_bonus,
                    "limit_price": 0.0,
                    "stop_price": float(sl) if sl and sl > 0 else round(cf * 0.94, 3),
                    "tp1_price": float(tp1) if tp1 and tp1 > cf else round(cf * 1.12, 3),
                })
                st_codes.add(code)
            print(f"\n[实验2数据] 纯SMC独立策略(smc_signal_trace) 区间={s_min}~{s_max} | 候选股={len(st_codes)} | 买点={sum(len(v) for v in st_signals.values())}", flush=True)
            if len(td2) >= 5 and st_codes:
                quotes_2 = load_quotes_and_ma(conn, sorted(st_codes), s_min, end_16)
                res2 = run_smc_backtest(f"纯SMC独立策略(smc_signal_trace {s_min}~{end_16})", td2, reg2, st_signals, quotes_2, use_limit_retest=False)
                with open("/tmp/sim_aliyun_smc_trace_only.json", "w", encoding="utf-8") as f:
                    json.dump(res2, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
