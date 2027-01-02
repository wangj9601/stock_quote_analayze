#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
阿里云每日盘后自动推送《次日交易计划单》
策略核心：CSB + URT + SMC_IDM_REVERSAL(S/A) × SMC 看涨 OB/FVG 精准限价挂单
风控底座：v1.3（3万元本金、R=1.5%/450元以损定仓、单票<=30%、MA60牛熊线、浮盈+8%保本、破MA20移动止盈）

用法示例（阿里云）：
    # 仅打印演练，不发推送
    bash /opt/stock_quote/run_prod.sh scripts/daily_next_day_trade_plan.py --dry-run --force

    # 正式生成并推送企业微信（默认给 user_id=6 / wechat_userid=k）
    bash /opt/stock_quote/run_prod.sh scripts/daily_next_day_trade_plan.py --send
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import os
import sys
from collections import defaultdict
from datetime import datetime, date, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from sqlalchemy import text

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.getcwd(), ROOT_DIR):
    if _p and _p not in sys.path:
        sys.path.insert(0, _p)

from backend_api.database import engine
from backend_core.wechat.wechat_service import WeChatService
from backend_core.board_mainline import compute_and_save_daily_mainline, load_top_mainlines
from backend_core.board_mainline.state_machine import STAGE_LABELS, ENTRY_PULLBACK_READY


def is_tradable_mainboard(code: str, name: str) -> bool:
    if not code or len(code) != 6:
        return False
    uname = (name or "").upper()
    if "ST" in uname or "退" in uname:
        return False
    if code.startswith(("688", "689", "8", "4", "9", "300", "301")):
        return False
    return code.startswith(("60", "00"))


def resolve_asof_date(conn, explicit_date: Optional[str], force: bool) -> Tuple[Optional[str], bool]:
    """
    确定基准交易日：
    - 若指定 explicit_date，直接校验并返回；
    - 否则取 index_historical_quotes(000001) 的最新交易日；若非 force 且最新交易日 != 今天，则视为休市跳过。
    """
    today_str = date.today().strftime("%Y-%m-%d")
    if explicit_date:
        return explicit_date, True

    row = conn.execute(text("""
        SELECT MAX(trade_date)::text FROM index_historical_quotes WHERE code = '000001'
    """)).fetchone()
    latest_dt = row[0] if row and row[0] else None
    if not latest_dt:
        return None, False

    if not force and latest_dt != today_str:
        return latest_dt, False
    return latest_dt, True


def compute_market_regime(conn, asof_date: str) -> dict:
    warm_s = (datetime.strptime(asof_date, "%Y-%m-%d") - timedelta(days=120)).strftime("%Y-%m-%d")
    rows = conn.execute(text("""
        SELECT trade_date::text AS dt, close, pct_chg
        FROM index_historical_quotes
        WHERE code = '000001' AND trade_date >= :ws AND trade_date <= :e
        ORDER BY trade_date ASC
    """), {"ws": warm_s, "e": asof_date}).fetchall()
    if len(rows) < 20:
        return {"state": "ORANGE", "label": "🟠 数据不足(保守空仓)", "max_pos": 0, "max_weight": 0.0, "close": 0.0, "ma20": 0.0, "ma60": 0.0, "pct_chg": 0.0}

    closes = [float(r[1]) for r in rows]
    c = closes[-1]
    pct_chg = float(rows[-1][2] or 0.0)
    ma10 = sum(closes[-10:]) / 10.0
    ma20 = sum(closes[-20:]) / 20.0
    ma60 = sum(closes[-60:]) / min(len(closes), 60)
    ma20_prev5 = sum(closes[-25:-5]) / max(1, len(closes[-25:-5]))
    slope_up = ma20 > ma20_prev5 * 1.001
    pct_5d = (c / closes[max(0, len(closes) - 6)] - 1.0) * 100.0

    season = None
    try:
        r_rev = conn.execute(text("SELECT season FROM market_daily_review WHERE trade_date = :d LIMIT 1"), {"d": asof_date}).fetchone()
        season = r_rev[0] if r_rev else None
    except Exception:
        conn.rollback()

    if c < ma20 * 0.98 and c < ma60 and pct_5d <= -3.0:
        state = "RED"
    elif c >= ma20 and c >= ma60 and (c >= ma10 or slope_up):
        state = "GREEN"
    elif c >= ma20 or c >= ma60:
        state = "YELLOW"
    else:
        state = "ORANGE"

    if season and any(k in str(season) for k in ("冰点", "深冬", "退潮")):
        if state == "GREEN":
            state = "YELLOW"
        elif state == "YELLOW":
            state = "ORANGE"

    meta = {
        "GREEN":  ("🟢 进攻期(牛市/主升)", 3, 0.90, "可正常按计划挂单，上限 3 只 / 总仓 ≤90%"),
        "YELLOW": ("🟡 震荡期(箱体/反弹)", 2, 0.55, "控仓防追高，上限 2 只 / 总仓 ≤55%"),
        "ORANGE": ("🟠 熊市防御(双破MA20&60)", 0, 0.00, "纪律空仓防守！严禁新开仓，以下仅作观察"),
        "RED":    ("🔴 冰点避险(系统踩踏)", 0, 0.00, "强制空仓保命！严禁新开仓"),
    }[state]
    return {
        "state": state, "label": meta[0], "max_pos": meta[1], "max_weight": meta[2], "advice": meta[3],
        "close": round(c, 2), "pct_chg": round(pct_chg, 2),
        "ma20": round(ma20, 2), "ma60": round(ma60, 2), "pct_5d": round(pct_5d, 2), "season": season or "-"
    }


def load_high_risk_codes(conn) -> set:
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


def collect_candidates(conn, asof_date: str, capital: float, risk_pct: float, top_n: int = 5) -> List[dict]:
    """
    收集当日 CSB + URT + SMC_IDM_REVERSAL(S/A) 信号，
    叠加 GMS 共振加分，融合 SMC 看涨 OB/FVG 精准限价挂单价、结构止损、以损定仓建议股数。
    """
    basic_map = {
        str(r[0]): (r[1] or "", r[2] or "未知行业")
        for r in conn.execute(text("SELECT code, name, industry FROM stock_basic_info")).fetchall()
    }
    high_risk = load_high_risk_codes(conn)

    rs_map = {
        str(r[0]): int(r[1])
        for r in conn.execute(text("""
            SELECT code, rs_rating FROM rs_ratings
            WHERE market_type = 'CN' AND date = :d AND rs_rating IS NOT NULL
        """), {"d": asof_date}).fetchall()
    }

    # GMS 高分共振名单（仅用于加分，不单独抢位）
    gms_bonus_set = {
        str(r[0])
        for r in conn.execute(text("""
            SELECT code FROM gms_signal_trace
            WHERE config_id = 1 AND market_type = 'CN' AND date = :d
              AND (left_buy_signal = true OR right_buy_signal = true) AND score_total >= 88
        """), {"d": asof_date}).fetchall()
    }

    raw_cands: Dict[str, dict] = {}

    def merge_cand(code: str, strategy: str, score: float, extra_sl: Optional[float] = None, extra_tp1: Optional[float] = None, note: str = ""):
        name, ind = basic_map.get(code, ("", "未知行业"))
        if not is_tradable_mainboard(code, name) or code in high_risk:
            return
        if code not in raw_cands:
            raw_cands[code] = {
                "code": code, "name": name, "industry": ind,
                "strategies": [strategy], "primary_strategy": strategy,
                "score": score, "extra_sl": extra_sl, "extra_tp1": extra_tp1, "notes": [note] if note else []
            }
        else:
            item = raw_cands[code]
            if strategy not in item["strategies"]:
                item["strategies"].append(strategy)
                item["score"] += 12.0  # 多策略共振加分
            if score > item["score"]:
                item["score"] = score
                item["primary_strategy"] = strategy
            if extra_sl and not item["extra_sl"]:
                item["extra_sl"] = extra_sl
            if extra_tp1 and not item["extra_tp1"]:
                item["extra_tp1"] = extra_tp1
            if note:
                item["notes"].append(note)

    # 1. CSB（第一核心：近 2 个交易日内有效突破/试探）
    d_minus_3 = (datetime.strptime(asof_date, "%Y-%m-%d") - timedelta(days=4)).strftime("%Y-%m-%d")
    for r in conn.execute(text("""
        SELECT code, score, entry_low, signal_type, trade_date::text
        FROM csb_signal_trace
        WHERE trade_date >= :ds AND trade_date <= :d AND entry_signal = true
        ORDER BY trade_date DESC
    """), {"ds": d_minus_3, "d": asof_date}).fetchall():
        code = str(r[0])
        rs = rs_map.get(code, 65)
        sc = float(r[1] or 78.0) + 10.0 + max(0, rs - 70) * 0.2
        if r[4] == asof_date:
            sc += 4.0
        merge_cand(code, "CSB", sc, float(r[2]) if r[2] else None, None, f"CSB({r[3]})@{r[4]}")

    # 2. URT（上升趋势右侧）
    for r in conn.execute(text("""
        SELECT code, buy_signal, score
        FROM urt_signal_trace
        WHERE date = :d AND above_ma20 = true AND (buy_signal = true OR score >= 70)
    """), {"d": asof_date}).fetchall():
        code = str(r[0])
        rs = rs_map.get(code, 0)
        if rs < 75:
            continue
        sc = float(r[2] or 72.0) + (10.0 if r[1] else 2.0) + (rs - 75) * 0.3
        merge_cand(code, "URT", sc, None, None, f"URT(RS={rs})")

    # 3. SMC_IDM_REVERSAL（3年跨周期实证正收益精华，仅取 S/A 级，排除 RETEST_CONFIRM）
    for r in conn.execute(text("""
        SELECT code, trade_grade, score, stop_loss, tp1, zone_low, zone_high
        FROM smc_signal_trace
        WHERE market_type = 'CN' AND trade_date = :d AND entry_signal = true
          AND signal_type = 'SMC_IDM_REVERSAL' AND (trade_grade IN ('S', 'A') OR trade_grade IS NULL)
    """), {"d": asof_date}).fetchall():
        code = str(r[0])
        g = r[1] or "S"
        sc = float(r[2] or 75.0) + (12.0 if g == "S" else 6.0)
        merge_cand(code, "SMC_IDM", sc, float(r[3]) if r[3] else None, float(r[4]) if r[4] else None, f"SMC_IDM({g})")

    if not raw_cands:
        return []

    cand_codes = sorted(raw_cands.keys())

    # 批量加载近 40 天行情，计算最新收盘、当日涨幅、ATR10、MA20
    warm_q = (datetime.strptime(asof_date, "%Y-%m-%d") - timedelta(days=50)).strftime("%Y-%m-%d")
    q_rows = conn.execute(text("""
        SELECT code, date, high, low, close, pre_close, change_percent
        FROM historical_quotes
        WHERE code = ANY(:codes) AND date >= :ws AND date <= :d
        ORDER BY code, date ASC
    """), {"codes": cand_codes, "ws": warm_q, "d": asof_date}).fetchall()

    q_info: Dict[str, dict] = {}
    tr_hist = defaultdict(list)
    cl_hist = defaultdict(list)
    for code, dt, h, l, c, pc, chg in q_rows:
        if h is None or l is None or c is None or c <= 0:
            continue
        code = str(code)
        cf = float(c)
        pc_v = float(pc) if pc and pc > 0 else cf
        tr = max(float(h) - float(l), abs(float(h) - pc_v), abs(float(l) - pc_v)) / pc_v * 100.0
        tr_hist[code].append(tr)
        if len(tr_hist[code]) > 10:
            tr_hist[code].pop(0)
        cl_hist[code].append(cf)
        if len(cl_hist[code]) > 20:
            cl_hist[code].pop(0)
        q_info[code] = {
            "date": dt, "close": cf, "chg_pct": float(chg or 0.0),
            "atr10": sum(tr_hist[code]) / len(tr_hist[code]),
            "ma20": sum(cl_hist[code]) / len(cl_hist[code]) if len(cl_hist[code]) >= 20 else None,
        }

    # 批量加载近 35 日 SMC 结构事件，提取看涨 OB / FVG 支撑区（顺势 BOS 优先，排除逆势看跌）
    warm_smc = (datetime.strptime(asof_date, "%Y-%m-%d") - timedelta(days=35)).strftime("%Y-%m-%d")
    smc_rows = conn.execute(text("""
        SELECT code, trade_date::text AS dt, period, event_type, direction,
               nearest_ob_direction, nearest_ob_low, nearest_ob_high,
               nearest_fvg_direction, nearest_fvg_low, nearest_fvg_high
        FROM smc_structure_events
        WHERE market_type = 'CN' AND period IN ('daily', 'weekly')
          AND code = ANY(:codes) AND trade_date >= :ws AND trade_date <= :d
        ORDER BY code, trade_date DESC
    """), {"codes": cand_codes, "ws": warm_smc, "d": asof_date}).fetchall()
    smc_by_code = defaultdict(list)
    for r in smc_rows:
        smc_by_code[str(r[0])].append(r)

    final_plans: List[dict] = []
    for code, item in raw_cands.items():
        qi = q_info.get(code)
        if not qi:
            continue
        close = qi["close"]
        # 硬纪律过滤：股价 5~35 元、ATR10 <= 6.5%、当日涨幅 <= 6%
        if not (5.0 <= close <= 35.0):
            continue
        if qi["atr10"] > 6.5 or qi["chg_pct"] > 6.0:
            continue

        # 查找 SMC 看涨 OB/FVG 精准支撑区
        evs = smc_by_code.get(code, [])
        if evs and evs[0][4] == "bearish":
            # 最新 SMC 事件刚转空头，直接跳过
            continue

        best_zone = None
        best_dist = 999.0
        for ev in evs[:4]:
            _, _, _, ev_type, direction, ob_d, ob_l, ob_h, fvg_d, fvg_l, fvg_h = ev
            # 严禁仅靠逆势 CHoCH 抄底
            zones = []
            if ob_d == "bullish" and ob_l and ob_h and ob_h > ob_l:
                zones.append(("SMC_OB", float(ob_l), float(ob_h)))
            if fvg_d == "bullish" and fvg_l and fvg_h and fvg_h > fvg_l:
                zones.append(("SMC_FVG", float(fvg_l), float(fvg_h)))
            for zk, zl, zh in zones:
                if close * 0.88 <= zh <= close * 1.015 and zl < close * 0.995:
                    dist = abs(close - zh) / close - (0.005 if zk == "SMC_OB" else 0.0)
                    if dist < best_dist:
                        best_dist = dist
                        best_zone = (zk, zl, zh)

        if code in gms_bonus_set:
            item["score"] += 8.0
            item["strategies"].append("GMS共振")

        if best_zone:
            zk, zl, zh = best_zone
            limit_px = round(min(zh * 1.003, close * 0.995), 2)
            stop_px = round(zl * 0.985, 2)
            stop_px = min(stop_px, round(limit_px * 0.975, 2))
            stop_px = max(stop_px, round(limit_px * 0.925, 2))
            entry_kind = f"{zk}限价回踩"
            zone_desc = f"[{zl:.2f}~{zh:.2f}]"
            item["score"] += 15.0
        else:
            limit_px = round(close * 0.995, 2)
            stop_pct = min(0.075, max(0.055, qi["atr10"] / 100.0 * 1.4))
            stop_px = round(item["extra_sl"], 2) if (item["extra_sl"] and 0.92 * limit_px <= item["extra_sl"] <= 0.975 * limit_px) else round(limit_px * (1.0 - stop_pct), 2)
            entry_kind = "次日回踩/开盘低吸"
            zone_desc = "无近距OB/FVG"

        rps = limit_px - stop_px
        if rps <= 0:
            continue
        stop_pct_real = round(rps / limit_px * 100.0, 2)
        risk_budget = capital * risk_pct
        sh_risk = int(math.floor(risk_budget / rps / 100.0)) * 100
        sh_cap = int(math.floor(capital * 0.30 / limit_px / 100.0)) * 100
        shares = min(sh_risk, sh_cap)
        if shares < 100:
            shares = 100 if (limit_px * 100 <= capital * 0.35) else 0
        if shares < 100:
            continue

        tp1_pct = 0.15 if item["primary_strategy"] == "URT" else 0.12
        tp1_px = round(item["extra_tp1"], 2) if (item["extra_tp1"] and item["extra_tp1"] >= limit_px * 1.09) else round(limit_px * (1.0 + tp1_pct), 2)
        be_px = round(limit_px * 1.08, 2)

        final_plans.append({
            "code": code, "name": item["name"], "industry": item["industry"],
            "strategies": "+".join(item["strategies"]),
            "primary_strategy": item["primary_strategy"],
            "rs": rs_map.get(code, 0),
            "close": round(close, 2), "chg_pct": round(qi["chg_pct"], 2), "atr10": round(qi["atr10"], 2),
            "entry_kind": entry_kind, "zone_desc": zone_desc,
            "limit_px": limit_px, "stop_px": stop_px, "stop_pct": stop_pct_real,
            "be_px": be_px, "tp1_px": tp1_px,
            "shares": shares, "est_amount": round(limit_px * shares, 0),
            "max_loss": round(rps * shares, 0),
            "score": round(item["score"], 1),
        })

    # 优先排有 SMC OB/FVG 支撑区 + CSB/URT/SMC_IDM 高分，且同行业去重只留最强 1 只
    final_plans.sort(key=lambda x: (0 if "SMC_" in x["entry_kind"] else 1, -x["score"]))
    picked = []
    seen_ind = set()
    for p in final_plans:
        if p["industry"] != "未知行业" and p["industry"] in seen_ind:
            continue
        picked.append(p)
        seen_ind.add(p["industry"])
        if len(picked) >= top_n:
            break
    return picked


def check_open_formal_trades(conn, user_id: int, asof_date: str) -> List[dict]:
    """检查 formal_trades 中当前未平仓持仓的风控状态（保本/破MA20/止损预警）"""
    alerts = []
    try:
        rows = conn.execute(text("""
            SELECT stock_code, stock_name, entry_price, position_lots, entry_date::text
            FROM formal_trades
            WHERE user_id = :uid AND status = 'open'
            ORDER BY entry_date ASC
        """), {"uid": user_id}).fetchall()
        if not rows:
            return []
        codes = [str(r[0]) for r in rows]
        warm = (datetime.strptime(asof_date, "%Y-%m-%d") - timedelta(days=45)).strftime("%Y-%m-%d")
        q_rows = conn.execute(text("""
            SELECT code, date, close FROM historical_quotes
            WHERE code = ANY(:codes) AND date >= :ws AND date <= :d
            ORDER BY code, date ASC
        """), {"codes": codes, "ws": warm, "d": asof_date}).fetchall()
        cl_map = defaultdict(list)
        for c, dt, px in q_rows:
            if px and px > 0:
                cl_map[str(c)].append(float(px))

        for code, name, entry_px, lots, edate in rows:
            code = str(code)
            ep = float(entry_px or 0.0)
            cls = cl_map.get(code, [])
            if not cls or ep <= 0:
                continue
            last_px = cls[-1]
            ma20 = sum(cls[-20:]) / 20.0 if len(cls) >= 20 else None
            ret = (last_px / ep - 1.0) * 100.0
            tips = []
            if ret <= -5.0:
                tips.append("⚠️ 逼近/触及硬止损(-5%~-6%)，严守纪律！")
            elif ret >= 12.0:
                tips.append("🎯 已达TP1(+12%)，建议减半落袋+余仓保本")
            elif ret >= 7.5:
                tips.append("🛡️ 浮盈达+8%，立刻将止损上移至成本价保本")
            if ma20 and last_px < ma20 and ret > 0:
                tips.append("📉 收盘跌破MA20，触发移动止盈清仓条件")
            alerts.append({
                "code": code, "name": name or code, "entry_px": ep, "last_px": round(last_px, 2),
                "ret_pct": round(ret, 2), "ma20": round(ma20, 2) if ma20 else None,
                "tip": "；".join(tips) if tips else "正常持有跟踪"
            })
    except Exception:
        conn.rollback()
    return alerts


def format_plan_message(
    asof_date: str,
    regime: dict,
    plans: List[dict],
    hold_alerts: List[dict],
    capital: float,
    mainline_data: Optional[dict] = None,
    mainline_mode: str = "shadow",
) -> str:
    lines = [
        f"📋【次日交易计划单】基准日 {asof_date}",
        f"——————————————",
        f"一、大盘红绿灯：{regime['label']}",
        f"• 上证 {regime['close']} ({regime['pct_chg']:+.2f}%) | MA20={regime['ma20']} | MA60={regime['ma60']}",
        f"• 纪律指令：{regime['advice']}",
        f"• 3万风控：单笔风险≤450元(1.5%) | 单票≤30% | 周开仓≤2笔",
        "",
    ]

    # 主线雷达影子展示段（shadow 模式仅展示，不干预选股排序）
    if mainline_mode != "off" and mainline_data:
        ind_top = mainline_data.get("industry") or []
        con_top = mainline_data.get("concept") or []
        is_proxy = any(not x.get("is_final", True) for x in (ind_top + con_top))
        proxy_tag = " [成分股合成临时值]" if is_proxy else ""
        bear_note = "（大盘空仓期，仅供观察严禁开仓）" if regime["max_pos"] == 0 else "（影子观察，龙头/中军仅供参考）"
        lines.append(f"二、今日主线板块雷达{proxy_tag}{bear_note}")
        if not ind_top and not con_top:
            lines.append("• 主线雷达数据未就绪，已降级跳过。")
        else:
            if ind_top:
                lines.append("【行业 Top 3】")
                for x in ind_top:
                    st_lbl = STAGE_LABELS.get(x["stage"], x["stage"])
                    pb_tag = " ·回踩买点" if x.get("entry_flag") == ENTRY_PULLBACK_READY else ""
                    cr = f"{x['crowd_pct_120']:.0f}%" if x.get("crowd_pct_120") is not None else "-"
                    lines.append(
                        f"• #{x['rank']} {x['board_name']} {x['total_score']}分 | {st_lbl}{pb_tag} | 拥挤{cr} 宽度{x['breadth_ma20_pct']:.0f}% | 龙:{x['leader_name'] or '-'} 军:{x['mid_army_name'] or '-'} (可买{x['tradable_count']}只)"
                    )
            if con_top:
                lines.append("【概念 Top 3】")
                for x in con_top:
                    st_lbl = STAGE_LABELS.get(x["stage"], x["stage"])
                    pb_tag = " ·回踩买点" if x.get("entry_flag") == ENTRY_PULLBACK_READY else ""
                    cr = f"{x['crowd_pct_120']:.0f}%" if x.get("crowd_pct_120") is not None else "-"
                    lines.append(
                        f"• #{x['rank']} {x['board_name']} {x['total_score']}分 | {st_lbl}{pb_tag} | 拥挤{cr} 宽度{x['breadth_ma20_pct']:.0f}% | 龙:{x['leader_name'] or '-'} 军:{x['mid_army_name'] or '-'} (可买{x['tradable_count']}只)"
                    )
        lines.append("")

    sec_plan = "三" if (mainline_mode != "off" and mainline_data) else "二"
    sec_hold = "四" if (mainline_mode != "off" and mainline_data) else "三"

    if regime["max_pos"] == 0:
        lines.append(f"{sec_plan}、明日挂单候选（⚠️ 熊市空仓期，仅观察严禁下单！）")
    else:
        lines.append(f"{sec_plan}、明日精准限价挂单（CSB+URT+SMC_IDM × OB/FVG，共 {len(plans)} 只）")

    if not plans:
        lines.append("• 今日无同时满足主战策略 + 排雷 + 5~35元 + 防追高的标的，明日空仓/持币等待。")
    else:
        for i, p in enumerate(plans, 1):
            lines.append(
                f"{i}. {p['code']} {p['name']} [{p['industry']}]"
            )
            lines.append(
                f"   策略:{p['strategies']} | RS:{p['rs']} | 昨收:{p['close']}({p['chg_pct']:+.1f}%) | ATR10:{p['atr10']}%"
            )
            lines.append(
                f"   方式:{p['entry_kind']} {p['zone_desc']}"
            )
            lines.append(
                f"   👉 限价:{p['limit_px']:.2f} | 止损:{p['stop_px']:.2f}(-{p['stop_pct']}%) | 保本:{p['be_px']:.2f} | TP1:{p['tp1_px']:.2f}"
            )
            lines.append(
                f"   💰 建议:{p['shares']}股(约{p['est_amount']:.0f}元，最大亏{p['max_loss']:.0f}元) | 5日有效/低开破止损撤单"
            )

    if hold_alerts:
        lines.append("")
        lines.append(f"{sec_hold}、现有持仓盘后风控体检")
        for h in hold_alerts:
            ma_s = f"MA20={h['ma20']}" if h["ma20"] else ""
            lines.append(f"• {h['code']} {h['name']} 成本{h['entry_px']}→现{h['last_px']}({h['ret_pct']:+.1f}%) {ma_s}")
            lines.append(f"  {h['tip']}")

    lines.append("")
    lines.append("📌 盘前铁律：高开>4%放弃追高；10日内止损过的票严禁买回；破MA20移动止盈。")
    return "\n".join(lines)


def sync_plans_to_trade_observe(conn, user_id: int, asof_date: str, regime: dict, plans: List[dict]) -> int:
    """
    将精选《次日交易计划单》幂等写入 trade_observe_stocks（网页“观察列表 / 决策工作台”可见）。
    使用 ON CONFLICT (user_id, market, code, source) DO UPDATE 避免重复插入。
    """
    if not plans:
        return 0
    if regime["max_pos"] == 0:
        print("[观察列表同步跳过] 当前大盘处于熊市/冰点空仓期，不自动写入观察列表以防误买。")
        return 0

    src_map = {"CSB": "csb", "URT": "urt", "SMC_IDM": "smc"}
    synced = 0
    for p in plans:
        source = src_map.get(p["primary_strategy"], "recommend")
        snap = {
            "signal_date": asof_date,
            "close": p["close"],
            "signal_price": p["close"],
            "score": p["score"],
            "rs_rating": p["rs"],
            "strategies": p["strategies"],
            "entry_kind": p["entry_kind"],
            "zone_desc": p["zone_desc"],
            "limit_buy_price": p["limit_px"],
            "stop_loss_price": p["stop_px"],
            "breakeven_price": p["be_px"],
            "tp1_price": p["tp1_px"],
            "suggested_shares": p["shares"],
            "est_amount": p["est_amount"],
            "max_loss": p["max_loss"],
        }
        note_text = (
            f"[次日计划v1.3] {p['strategies']} | {p['entry_kind']}{p['zone_desc']} | "
            f"限价{p['limit_px']:.2f} 止损{p['stop_px']:.2f}(-{p['stop_pct']}%) "
            f"保本{p['be_px']:.2f} TP1:{p['tp1_px']:.2f} | 建议{p['shares']}股(约{p['est_amount']:.0f}元,最大亏{p['max_loss']:.0f}元)"
        )
        extra = {
            "plan_tag": "next_day_plan_v1.3",
            "regime": regime["label"],
            "note": note_text,
            "limit_buy_price": p["limit_px"],
            "stop_loss_price": p["stop_px"],
            "tp1_price": p["tp1_px"],
            "suggested_shares": p["shares"],
        }
        conn.execute(text("""
            INSERT INTO trade_observe_stocks
                (user_id, market, code, name, source, signal_date, signal_snapshot_json, extra_json, created_at, updated_at)
            VALUES
                (:uid, 'CN', :code, :name, :src, :sdate, CAST(:snap AS jsonb), CAST(:extra AS jsonb), NOW(), NOW())
            ON CONFLICT (user_id, market, code, source)
            DO UPDATE SET
                name = EXCLUDED.name,
                signal_date = EXCLUDED.signal_date,
                signal_snapshot_json = EXCLUDED.signal_snapshot_json,
                extra_json = EXCLUDED.extra_json,
                updated_at = NOW()
        """), {
            "uid": user_id,
            "code": p["code"],
            "name": p["name"],
            "src": source,
            "sdate": asof_date,
            "snap": json.dumps(snap, ensure_ascii=False),
            "extra": json.dumps(extra, ensure_ascii=False),
        })
        synced += 1
    conn.commit()
    return synced


def send_wechat_chunked(user_ids: List[str], content: str, app_profile: Optional[str] = None) -> bool:
    """企业微信单条文本上限约 2048 字节，自动按行安全分段发送"""
    svc = WeChatService(app_profile=app_profile)
    chunks, cur = [], []
    cur_bytes = 0
    for line in content.splitlines():
        b = len((line + "\n").encode("utf-8"))
        if cur and cur_bytes + b > 1850:
            chunks.append("\n".join(cur))
            cur = [line]
            cur_bytes = b
        else:
            cur.append(line)
            cur_bytes += b
    if cur:
        chunks.append("\n".join(cur))

    ok_all = True
    for idx, ch in enumerate(chunks, 1):
        prefix = f"({idx}/{len(chunks)})\n" if len(chunks) > 1 else ""
        ok = svc.send_text_message(user_ids, prefix + ch)
        ok_all = ok_all and ok
    return ok_all


def main():
    parser = argparse.ArgumentParser(description="每日盘后生成并推送次日交易计划单")
    parser.add_argument("--asof-date", default="", help="指定基准交易日 YYYY-MM-DD（默认取最新交易日）")
    parser.add_argument("--capital", type=float, default=30000.0)
    parser.add_argument("--risk-pct", type=float, default=0.015)
    parser.add_argument("--top-n", type=int, default=5)
    parser.add_argument("--user-id", type=int, default=6, help="检查 formal_trades 持仓及默认企微接收人的 user_id")
    parser.add_argument("--wechat-user", default="", help="覆盖企微接收人 userid（默认从 users 表读取）")
    parser.add_argument("--app-profile", default="", help="企微应用 profile（空为默认主体，B 为第二主体）")
    parser.add_argument("--dry-run", action="store_true", help="仅打印并归档，不发推送")
    parser.add_argument("--send", action="store_true", help="正式发送企业微信推送")
    parser.add_argument("--sync-observe", action="store_true", help="同步写入网页「观察列表」(trade_observe_stocks)")
    parser.add_argument("--mainline-mode", choices=("off", "shadow", "active"), default="shadow", help="主线雷达联动模式(默认shadow仅展示不改排序)")
    parser.add_argument("--force", action="store_true", help="非交易日/非当日也强制生成")
    args = parser.parse_args()

    with engine.connect() as conn:
        asof_date, should_run = resolve_asof_date(conn, args.asof_date or None, args.force)
        if not asof_date:
            print("[跳过] 未查询到上证指数行情日期")
            return
        if not should_run:
            print(f"[休市跳过] 今日({date.today()})非交易日或收盘行情尚未归档（库内最新交易日={asof_date}），如需强制生成请加 --force")
            return

        regime = compute_market_regime(conn, asof_date)

        # 主线雷达（降级安全：任何异常不影响计划单正常生成）
        mainline_data: Optional[dict] = None
        if args.mainline_mode != "off":
            try:
                ind_top = load_top_mainlines(conn, asof_date, "industry", 3)
                con_top = load_top_mainlines(conn, asof_date, "concept", 3)
                if not ind_top and not con_top:
                    compute_and_save_daily_mainline(conn, asof_date, save=True)
                    ind_top = load_top_mainlines(conn, asof_date, "industry", 3)
                    con_top = load_top_mainlines(conn, asof_date, "concept", 3)
                mainline_data = {"industry": ind_top, "concept": con_top}
            except Exception as exc:
                conn.rollback()
                print(f"[主线雷达降级警告] {exc}")
                mainline_data = {"industry": [], "concept": []}

        plans = collect_candidates(conn, asof_date, args.capital, args.risk_pct, args.top_n)
        hold_alerts = check_open_formal_trades(conn, args.user_id, asof_date)

        # 可选：同步写入网页「观察列表」
        if args.sync_observe:
            n_sync = sync_plans_to_trade_observe(conn, args.user_id, asof_date, regime, plans)
            print(f"[观察列表同步] user_id={args.user_id} 已写入/更新 {n_sync} 只计划标的到 trade_observe_stocks")

        # 解析企微接收人
        wechat_uid = args.wechat_user.strip()
        if not wechat_uid:
            r_u = conn.execute(text("SELECT wechat_userid FROM users WHERE id = :uid"), {"uid": args.user_id}).fetchone()
            wechat_uid = (r_u[0] or "").strip() if r_u else ""

    msg = format_plan_message(asof_date, regime, plans, hold_alerts, args.capital, mainline_data=mainline_data, mainline_mode=args.mainline_mode)
    print(msg)

    # 归档保存
    archive_dir = Path("/opt/stock_quote/shared/logs/trade_plans") if Path("/opt/stock_quote/shared/logs").exists() else Path(ROOT_DIR) / "reports" / "trade_plans"
    try:
        archive_dir.mkdir(parents=True, exist_ok=True)
        out_file = archive_dir / f"plan_{asof_date}.md"
        out_file.write_text(msg, encoding="utf-8")
        print(f"\n[已归档] {out_file}")
    except Exception as e:
        print(f"[归档警告] {e}")

    if args.send and not args.dry_run:
        if not wechat_uid:
            print("[推送失败] 未找到有效的企业微信 wechat_userid")
            sys.exit(1)
        profile = args.app_profile.strip() or None
        ok = send_wechat_chunked([wechat_uid], msg, app_profile=profile)
        print(f"[企微推送] user={wechat_uid} profile={profile or 'default'} result={'成功' if ok else '失败'}")
        if not ok:
            sys.exit(1)


if __name__ == "__main__":
    main()
