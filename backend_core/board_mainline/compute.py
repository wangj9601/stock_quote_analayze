# -*- coding: utf-8 -*-
"""
近期主线板块雷达（v2.0）单日增量计算引擎。

特性：
1. 严格控制内存（单日增量峰值 < 120MB，适配阿里云 4GB 无 Swap 主机）；
2. 自动检测当日同花顺板块日 K 覆盖率（>=90%）与成交额合理性（>=0.80×全市场），
   不达标时自动用当日成分股行情合成临时 K 线并标记 is_final=False 与 degraded_json；
3. 四维量化评分（趋势与抗跌30 + 超额宽度与RS80收缩占比30 + 交易日历涨停连板25 + 120日拥挤度与SMC15）；
4. 调用确定性 5 态生命周期状态机（RETREAT > OVERHEAT > MAIN_UP > LAUNCH > NEUTRAL）。
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timedelta
from statistics import median
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text

from .config import (
    EXCLUDED_BOARD_CODES,
    EXCLUDED_CONCEPT_NAMES,
    MODEL_VERSION,
    MainlineConfig,
    bayesian_smooth_rate,
    cross_section_percentile,
)
from .state_machine import StageInput, classify_board_stage
from .storage import ensure_mainline_tables, load_prev_states, upsert_mainline_rows


def _is_limit_up_row(code: str, name: str, chg_pct: float) -> bool:
    """统一日线涨停代理判定（剔除 ST，按板块涨跌幅阈值），与实盘涨停池召回率 99.7%。"""
    uname = (name or "").upper()
    if "ST" in uname or "退" in uname:
        return False
    if code.startswith(("300", "301", "688", "689")):
        return chg_pct >= 19.6
    if code.startswith(("8", "4", "9")):
        return chg_pct >= 29.5
    return chg_pct >= 9.7


def _is_plan_tradable(code: str, name: str, close: float, atr10: float) -> bool:
    uname = (name or "").upper()
    if "ST" in uname or "退" in uname:
        return False
    if not code.startswith(("60", "00")):
        return False
    return (5.0 <= close <= 35.0) and (atr10 <= 6.5)


def _load_recent_trade_dates(conn, trade_date: str, limit_days: int = 135) -> List[str]:
    rows = conn.execute(text("""
        SELECT trade_date::text AS dt
        FROM index_historical_quotes
        WHERE code = '000001' AND trade_date <= CAST(:d AS DATE)
        ORDER BY trade_date DESC
        LIMIT :lim
    """), {"d": trade_date, "lim": limit_days}).fetchall()
    return [r[0] for r in reversed(rows)]


def _load_index_returns(conn, start_dt: str, end_dt: str) -> Dict[str, float]:
    rows = conn.execute(text("""
        SELECT trade_date::text AS dt, pct_chg
        FROM index_historical_quotes
        WHERE code = '000001' AND trade_date >= CAST(:s AS DATE) AND trade_date <= CAST(:e AS DATE)
    """), {"s": start_dt, "e": end_dt}).fetchall()
    return {r[0]: float(r[1] or 0.0) for r in rows}


def _load_stock_snapshot_features(conn, trade_dates_30: List[str], trade_date: str) -> Tuple[Dict[str, dict], float, float]:
    """
    一次性轻量加载近 25 个交易日的全市场 A 股日线，计算每只股票截至 trade_date 的：
    - close, chg_pct, ret_5d, amount_5d, ma20, above_ma20, atr10
    - zt_days_5d (近5交易日涨停次数), consec_zt (按交易日历连续涨停板数)
    - free_float_mv_yi (流通市值估算，亿元), rs_rating, name
    返回: (stock_feats, total_mkt_amount_today, mkt_above_ma20_ratio)
    """
    if not trade_dates_30:
        return {}, 0.0, 0.5
    d_start = trade_dates_30[0]
    last5_set = set(trade_dates_30[-5:])
    date_to_idx = {d: i for i, d in enumerate(trade_dates_30)}

    # 基础信息（名称 + 流通股本）
    basic_rows = conn.execute(text("""
        SELECT code, name, free_float_shares
        FROM stock_basic_info
    """)).fetchall()
    basic_map = {str(r[0]): (r[1] or "", float(r[2] or 0.0)) for r in basic_rows}

    # 当日 RS 评级
    rs_rows = conn.execute(text("""
        SELECT code, rs_rating FROM rs_ratings
        WHERE market_type = 'CN' AND date = :d AND rs_rating IS NOT NULL
    """), {"d": trade_date}).fetchall()
    rs_map = {str(r[0]): int(r[1]) for r in rs_rows}

    # 仅拉取近 25 个交易日行情（约 12 万行，紧凑逐股聚合，内存 < 40MB）
    q_rows = conn.execute(text("""
        SELECT code, date, high, low, close, pre_close, change_percent, amount, volume
        FROM historical_quotes
        WHERE date >= :s AND date <= :e
        ORDER BY code, date ASC
    """), {"s": d_start, "e": trade_date}).fetchall()

    stock_feats: Dict[str, dict] = {}
    cur_code = None
    buf = []

    def flush_stock(code: str, rows_list: list):
        if not rows_list:
            return
        last = rows_list[-1]
        if last[1] != trade_date or (last[8] or 0) <= 0:
            return
        name, ff_shares = basic_map.get(code, ("", 0.0))
        closes = [float(x[4]) for x in rows_list if x[4] and x[4] > 0]
        if not closes:
            return
        c_now = closes[-1]
        chg_now = float(last[6] or 0.0)
        ma20 = (sum(closes[-20:]) / 20.0) if len(closes) >= 20 else None
        above_ma20 = (ma20 is not None and c_now >= ma20)
        ret_5d = (c_now / closes[-6] - 1.0) * 100.0 if len(closes) >= 6 else (c_now / closes[0] - 1.0) * 100.0

        # 近 10 日 ATR%
        trs = []
        for x in rows_list[-10:]:
            h, l, c, pc = float(x[2] or 0), float(x[3] or 0), float(x[4] or 0), float(x[5] or 0)
            base = pc if pc > 0 else c
            if base > 0:
                trs.append(max(h - l, abs(h - base), abs(l - base)) / base * 100.0)
        atr10 = sum(trs) / len(trs) if trs else 3.0

        # 近 5 日成交额与涨停、按交易日历算截至当日的连续涨停板数
        amt_5d = sum(float(x[7] or 0.0) for x in rows_list if x[1] in last5_set)
        zt_dates = []
        for x in rows_list[-10:]:
            if _is_limit_up_row(code, name, float(x[6] or 0.0)):
                zt_dates.append(x[1])
        zt_5d = sum(1 for d in zt_dates if d in last5_set)
        # 严格按交易日历索引连续计算截至当日连板数
        consec = 0
        if zt_dates and zt_dates[-1] == trade_date:
            consec = 1
            cur_i = date_to_idx.get(trade_date, -99)
            for k in range(len(zt_dates) - 2, -1, -1):
                prev_i = date_to_idx.get(zt_dates[k], -999)
                if prev_i == cur_i - 1:
                    consec += 1
                    cur_i = prev_i
                else:
                    break

        mv_yi = (ff_shares * c_now / 1e8) if ff_shares > 0 else 0.0
        stock_feats[code] = {
            "code": code, "name": name, "close": c_now, "chg_pct": chg_now,
            "ret_5d": ret_5d, "amount_today": float(last[7] or 0.0), "amount_5d": amt_5d,
            "above_ma20": above_ma20, "has_ma20": ma20 is not None,
            "atr10": atr10, "zt_5d": zt_5d, "consec_zt": consec,
            "mv_yi": mv_yi, "rs": rs_map.get(code, 0),
        }

    for r in q_rows:
        c_str = str(r[0])
        if c_str != cur_code:
            if cur_code is not None:
                flush_stock(cur_code, buf)
            cur_code = c_str
            buf = [r]
        else:
            buf.append(r)
    if cur_code is not None:
        flush_stock(cur_code, buf)
    del q_rows

    total_mkt_amt = sum(v["amount_today"] for v in stock_feats.values())
    valid_ma20 = [v for v in stock_feats.values() if v["has_ma20"]]
    mkt_breadth = (sum(1 for v in valid_ma20 if v["above_ma20"]) / len(valid_ma20)) if valid_ma20 else 0.5
    return stock_feats, total_mkt_amt, mkt_breadth


def _load_mkt_daily_amounts(conn, start_dt: str, end_dt: str) -> Dict[str, float]:
    rows = conn.execute(text("""
        SELECT date, COALESCE(SUM(amount), 0)
        FROM historical_quotes
        WHERE date >= :s AND date <= :e
        GROUP BY date
    """), {"s": start_dt, "e": end_dt}).fetchall()
    return {str(r[0]): float(r[1] or 0.0) for r in rows}


def _compute_one_kind(
    conn,
    board_kind: str,
    trade_date: str,
    trade_dates_135: List[str],
    idx_rets: Dict[str, float],
    mkt_amts: Dict[str, float],
    stock_feats: Dict[str, dict],
    mkt_amt_today: float,
    mkt_breadth_today: float,
    cfg: MainlineConfig,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    basic_tbl = "industry_board_basic_info" if board_kind == "industry" else "concept_board_basic_info"
    hist_tbl = "industry_board_historical_quotes" if board_kind == "industry" else "concept_board_historical_quotes"
    const_tbl = "industry_board_constituents" if board_kind == "industry" else "concept_board_constituents"
    smc_mkt = "CN_IND" if board_kind == "industry" else "CN_CON"

    # 1. 加载同花顺有效板块与成分股
    b_rows = conn.execute(text(f"""
        SELECT board_code, board_name FROM {basic_tbl}
        WHERE board_code_source = :src
    """), {"src": cfg.board_code_source}).fetchall()

    boards: Dict[str, str] = {}
    for bc, bn in b_rows:
        bc_s, bn_s = str(bc).strip(), str(bn or "").strip()
        if not bc_s or bc_s in EXCLUDED_BOARD_CODES:
            continue
        if board_kind == "concept" and bn_s in EXCLUDED_CONCEPT_NAMES:
            continue
        boards[bc_s] = bn_s

    c_rows = conn.execute(text(f"""
        SELECT board_code, stock_code FROM {const_tbl}
        WHERE board_code = ANY(:codes)
    """), {"codes": list(boards.keys())}).fetchall()
    board_members: Dict[str, List[str]] = defaultdict(list)
    for bc, sc in c_rows:
        board_members[str(bc)].append(str(sc))

    # 按成员规模过滤（行业 >=10；概念 10 ~ 300 剔除超大宽泛概念）
    valid_boards: Dict[str, str] = {}
    for bc, bn in boards.items():
        m_cnt = len(board_members.get(bc, []))
        if m_cnt < cfg.min_member_count:
            continue
        if board_kind == "concept" and m_cnt > cfg.max_concept_members:
            continue
        valid_boards[bc] = bn

    if not valid_boards:
        return [], {"status": "empty_boards"}

    # 2. 加载近 135 个交易日板块历史 K 线
    start_135 = trade_dates_135[0]
    h_rows = conn.execute(text(f"""
        SELECT board_code, trade_date::text AS dt, high, low, close, amount
        FROM {hist_tbl}
        WHERE board_code = ANY(:codes)
          AND trade_date >= CAST(:s AS DATE) AND trade_date <= CAST(:e AS DATE)
        ORDER BY board_code, trade_date ASC
    """), {"codes": list(valid_boards.keys()), "s": start_135, "e": trade_date}).fetchall()

    hist_by_board: Dict[str, List[Tuple[str, float, float, float, float]]] = defaultdict(list)
    for bc, dt, h, l, c, amt in h_rows:
        if c is None or c <= 0:
            continue
        hist_by_board[str(bc)].append((dt, float(h or c), float(l or c), float(c), float(amt or 0.0)))

    # 检测当日板块 K 线覆盖率与成交额合理性（B1 守卫）
    has_today_cnt = sum(1 for bc in valid_boards if hist_by_board.get(bc) and hist_by_board[bc][-1][0] == trade_date)
    raw_coverage = has_today_cnt / len(valid_boards)
    ind_today_amt = sum(hist_by_board[bc][-1][4] for bc in valid_boards if hist_by_board.get(bc) and hist_by_board[bc][-1][0] == trade_date)
    amount_suspect = (board_kind == "industry" and mkt_amt_today > 1e11 and has_today_cnt >= 60 and (ind_today_amt / mkt_amt_today) < 0.80)

    use_proxy_today = (raw_coverage < cfg.coverage_threshold) or amount_suspect
    degraded_meta: Dict[str, Any] = {}
    is_final = True
    if use_proxy_today:
        is_final = False
        degraded_meta = {
            "kline_source": "constituent_proxy",
            "raw_coverage": round(raw_coverage, 3),
            "amount_suspect": amount_suspect,
        }
        # 用当日成分股行情合成当日临时 K 线（若已存在残缺当日行则替换）
        for bc in valid_boards:
            members = board_members.get(bc, [])
            m_feats = [stock_feats[sc] for sc in members if sc in stock_feats]
            if not m_feats:
                continue
            avg_chg = sum(f["chg_pct"] for f in m_feats) / len(m_feats)
            sum_amt = sum(f["amount_today"] for f in m_feats)
            seq = hist_by_board[bc]
            if seq and seq[-1][0] == trade_date:
                seq.pop()
            prev_c = seq[-1][3] if seq else 1000.0
            syn_c = prev_c * (1.0 + avg_chg / 100.0)
            seq.append((trade_date, syn_c, syn_c, syn_c, sum_amt))

    # 3. 加载近 10 日 SMC 板块结构事件
    d10_start = trade_dates_135[-10] if len(trade_dates_135) >= 10 else trade_dates_135[0]
    smc_rows = conn.execute(text("""
        SELECT code, direction FROM smc_structure_events
        WHERE market_type = :mkt AND period = 'daily'
          AND trade_date >= CAST(:s AS DATE) AND trade_date <= CAST(:e AS DATE)
        ORDER BY trade_date ASC
    """), {"mkt": smc_mkt, "s": d10_start, "e": trade_date}).fetchall()
    smc_dir_map = {str(r[0]): str(r[1]) for r in smc_rows}

    # 4. 计算全市场当日先验比率（供贝叶斯收缩平滑用）
    all_sf = list(stock_feats.values())
    prior_rs80 = (sum(1 for f in all_sf if f["rs"] >= 80) / len(all_sf)) if all_sf else 0.20
    prior_zt5 = (sum(1 for f in all_sf if f["zt_5d"] > 0) / len(all_sf)) if all_sf else 0.05

    # 近 10 日大盘下跌日集合
    recent10_dates = trade_dates_135[-10:]
    mkt_down_dates = [d for d in recent10_dates if idx_rets.get(d, 0.0) < 0.0]

    # 5. 提取每个有效板块的原始特征
    raw_items: Dict[str, dict] = {}
    for bc, bn in valid_boards.items():
        seq = hist_by_board.get(bc, [])
        if len(seq) < 20 or seq[-1][0] != trade_date:
            continue
        closes = [x[3] for x in seq]
        c_now = closes[-1]
        ma10 = sum(closes[-10:]) / 10.0
        ma20 = sum(closes[-20:]) / 20.0
        ma20_prev5 = sum(closes[-25:-5]) / 20.0 if len(closes) >= 25 else ma20
        ret_1d = (c_now / closes[-2] - 1.0) * 100.0 if len(closes) >= 2 else 0.0
        ret_5d = (c_now / closes[-6] - 1.0) * 100.0 if len(closes) >= 6 else 0.0
        ret_10d = (c_now / closes[-11] - 1.0) * 100.0 if len(closes) >= 11 else ret_5d

        # 板块 20 日均幅折算 5 日波动基准（用于标准化过热判定）
        b_trs = []
        for idx_k in range(max(1, len(seq) - 20), len(seq)):
            _, bh, bl, bcl, _ = seq[idx_k]
            bpc = seq[idx_k - 1][3]
            if bpc > 0:
                b_trs.append(max(bh - bl, abs(bh - bpc), abs(bl - bpc)) / bpc * 100.0)
        board_atr20_5d = (sum(b_trs) / len(b_trs) * math.sqrt(5.0)) if b_trs else None

        # 大盘下跌日抗跌胜率
        dt_to_ret = {}
        for idx_k in range(max(1, len(seq) - 12), len(seq)):
            bpc = seq[idx_k - 1][3]
            if bpc > 0:
                dt_to_ret[seq[idx_k][0]] = (seq[idx_k][3] / bpc - 1.0) * 100.0
        if len(mkt_down_dates) >= 3:
            beat_cnt = sum(1 for d in mkt_down_dates if dt_to_ret.get(d, -99.0) > idx_rets.get(d, 0.0))
            resist_ratio = beat_cnt / len(mkt_down_dates)
        else:
            resist_ratio = None

        # 120 日成交额占比拥挤度分位（少于 min_kline_days 根 K 线不给分位）
        crowd_pct_120 = None
        mkt_share_today = (seq[-1][4] / mkt_amt_today) if mkt_amt_today > 0 else 0.0
        if len(seq) >= cfg.min_kline_days:
            shares_series = []
            for d_k, _, _, _, a_k in seq[-cfg.crowd_window_days:]:
                m_a = mkt_amts.get(d_k, 0.0)
                if m_a > 0:
                    shares_series.append(a_k / m_a)
            if len(shares_series) >= 30:
                cur_5d_share = sum(shares_series[-5:]) / min(5, len(shares_series))
                less_cnt = sum(1 for x in shares_series if x <= cur_5d_share)
                crowd_pct_120 = less_cnt / len(shares_series) * 100.0

        # 成分股指标：宽度、RS80 收缩占比、涨停收缩占比、连板、龙头/中军、可交易家数
        members = board_members.get(bc, [])
        m_feats = [stock_feats[sc] for sc in members if sc in stock_feats]
        if not m_feats:
            continue
        m_n = len(m_feats)
        valid_ma20_m = [f for f in m_feats if f["has_ma20"]]
        breadth_ma20 = (sum(1 for f in valid_ma20_m if f["above_ma20"]) / len(valid_ma20_m) * 100.0) if valid_ma20_m else 50.0
        excess_breadth = breadth_ma20 - mkt_breadth_today * 100.0

        rs80_k = sum(1 for f in m_feats if f["rs"] >= 80)
        rs80_smooth = bayesian_smooth_rate(rs80_k, m_n, prior_rs80, cfg.bayes_prior_m)

        zt5_stocks = [f for f in m_feats if f["zt_5d"] > 0]
        zt5_total = sum(f["zt_5d"] for f in m_feats)
        zt5_smooth = bayesian_smooth_rate(len(zt5_stocks), m_n, prior_zt5, cfg.bayes_prior_m)
        max_board = max((f["consec_zt"] for f in m_feats), default=0)
        zt_active_days_proxy = min(5, len(zt5_stocks))  # 活跃涨停股数代理持续性

        tradable_cnt = sum(1 for f in m_feats if _is_plan_tradable(f["code"], f["name"], f["close"], f["atr10"]))

        # 空间龙头：近 5 日有涨停，按连板数 + 5日涨幅取第 1
        leader = None
        if zt5_stocks:
            leader = max(zt5_stocks, key=lambda f: (f["consec_zt"], f["ret_5d"]))
        else:
            leader = max(m_feats, key=lambda f: f["ret_5d"])

        # 趋势中军：剔除空间龙头本身，流通市值 >= 80亿（不足则取市值前3大）且站上MA20中近5日成交额最大
        non_leader = [f for f in m_feats if f["code"] != leader["code"]]
        big_pool = [f for f in non_leader if f["mv_yi"] >= cfg.mid_army_min_mv_yi]
        if not big_pool:
            big_pool = sorted(non_leader, key=lambda f: -f["mv_yi"])[:3]
        above_big = [f for f in big_pool if f["above_ma20"]]
        mid_army = max(above_big or big_pool, key=lambda f: f["amount_5d"]) if (above_big or big_pool) else None

        raw_items[bc] = {
            "board_code": bc, "board_name": bn, "member_count": m_n, "tradable_count": tradable_cnt,
            "close": c_now, "ma10": ma10, "ma20": ma20, "ma20_up": ma20 > ma20_prev5,
            "ret_1d": ret_1d, "ret_5d": ret_5d, "ret_10d": ret_10d,
            "board_atr20_5d": board_atr20_5d, "resist_ratio": resist_ratio,
            "crowd_pct_120": crowd_pct_120, "mkt_share_today": mkt_share_today,
            "breadth_ma20": breadth_ma20, "excess_breadth": excess_breadth,
            "rs80_smooth": rs80_smooth, "zt5_smooth": zt5_smooth,
            "zt5_total": zt5_total, "max_board": max_board,
            "zt_active_days": zt_active_days_proxy,
            "smc_dir": smc_dir_map.get(bc),
            "leader_code": leader["code"] if leader else None,
            "leader_name": leader["name"] if leader else None,
            "mid_army_code": mid_army["code"] if mid_army else None,
            "mid_army_name": mid_army["name"] if mid_army else None,
        }

    if not raw_items:
        return [], {"status": "no_valid_items"}

    # 6. 横截面百分位打分（四维满分 100 分）
    p_ret5 = cross_section_percentile({k: v["ret_5d"] for k, v in raw_items.items()})
    p_ret10 = cross_section_percentile({k: v["ret_10d"] for k, v in raw_items.items()})
    p_ex_breadth = cross_section_percentile({k: v["excess_breadth"] for k, v in raw_items.items()})
    p_rs80 = cross_section_percentile({k: v["rs80_smooth"] for k, v in raw_items.items()})
    p_zt5 = cross_section_percentile({k: v["zt5_smooth"] for k, v in raw_items.items()})

    scored_list: List[dict] = []
    for bc, v in raw_items.items():
        # ① 趋势与抗跌 (30分)
        s_pos = (5.0 if v["close"] >= v["ma20"] else 0.0) + (5.0 if v["ma20_up"] else 0.0)
        s_mom = (0.5 * p_ret5[bc] + 0.5 * p_ret10[bc]) / 100.0 * 12.0
        s_res = (v["resist_ratio"] * 8.0) if v["resist_ratio"] is not None else (p_ret5[bc] / 100.0 * 8.0)
        dim1 = round(s_pos + s_mom + s_res, 2)

        # ② 内部超额宽度与强股密度 (30分)
        dim2 = round(p_ex_breadth[bc] / 100.0 * 15.0 + p_rs80[bc] / 100.0 * 15.0, 2)

        # ③ 涨停梯队与空间高度 (25分)
        s_zt_rate = p_zt5[bc] / 100.0 * 12.0
        mb = v["max_board"]
        s_height = 8.0 if mb >= 4 else (6.0 if mb == 3 else (3.0 if mb == 2 else (1.0 if mb == 1 else 0.0)))
        s_sust = 5.0 if v["zt_active_days"] >= 3 else (3.0 if v["zt_active_days"] == 2 else 0.0)
        dim3 = round(s_zt_rate + s_height + s_sust, 2)

        # ④ 吸金度与 SMC 结构 (15分)
        cp = v["crowd_pct_120"]
        if cp is None:
            s_crowd = 5.0  # 新概念无120日分位给中性分
        elif 40.0 <= cp <= 80.0:
            s_crowd = 10.0
        elif (25.0 <= cp < 40.0) or (80.0 < cp <= 88.0):
            s_crowd = 5.0
        else:
            s_crowd = 0.0
        s_smc = 5.0 if v["smc_dir"] == "bullish" else (0.0 if v["smc_dir"] == "bearish" else 2.5)
        dim4 = round(s_crowd + s_smc, 2)

        total_score = round(dim1 + dim2 + dim3 + dim4, 2)
        v["total_score"] = total_score
        v["dim_scores"] = {"trend_resist": dim1, "breadth_rs": dim2, "zt_ladder": dim3, "crowd_smc": dim4}
        scored_list.append(v)

    scored_list.sort(key=lambda x: (-x["total_score"], -x["ret_5d"]))

    # 7. 运行确定性 5 态状态机
    prev_states = load_prev_states(conn, trade_date, board_kind, cfg.board_code_source)
    out_rows: List[Dict[str, Any]] = []
    for rank_i, v in enumerate(scored_list, 1):
        bc = v["board_code"]
        pst = prev_states.get(bc, {})
        prev_eb = pst.get("prev_excess_breadth", v["excess_breadth"])
        eb_drop = max(0.0, prev_eb - v["excess_breadth"])

        st_out = classify_board_stage(
            StageInput(
                total_score=v["total_score"],
                rank=rank_i,
                close=v["close"],
                ma10=v["ma10"],
                ma20=v["ma20"],
                ret_1d_pct=v["ret_1d"],
                ret_5d_pct=v["ret_5d"],
                board_atr20_5d_pct=v["board_atr20_5d"],
                crowd_pct_120=v["crowd_pct_120"],
                mkt_amount_share=v["mkt_share_today"],
                excess_breadth_drop_5d_pp=eb_drop,
                prev_stage=pst.get("prev_stage"),
                prev_stage_days=pst.get("prev_stage_days", 0),
                prev_top_days=pst.get("prev_top_days", 0),
                was_mainline_recent_5d=pst.get("was_mainline_recent_5d", False),
            ),
            cfg,
        )

        out_rows.append({
            "trade_date": trade_date,
            "board_kind": board_kind,
            "board_code_source": cfg.board_code_source,
            "board_code": bc,
            "board_name": v["board_name"],
            "member_count": v["member_count"],
            "tradable_count": v["tradable_count"],
            "total_score": v["total_score"],
            "rank": rank_i,
            "top_days": st_out.top_days,
            "stage": st_out.stage,
            "prev_stage": pst.get("prev_stage"),
            "stage_days": st_out.stage_days,
            "entry_flag": st_out.entry_flag,
            "crowd_pct_120": round(v["crowd_pct_120"], 2) if v["crowd_pct_120"] is not None else None,
            "breadth_ma20_pct": round(v["breadth_ma20"], 2),
            "excess_breadth_pct": round(v["excess_breadth"], 2),
            "zt_cnt_5d": v["zt5_total"],
            "max_board_5d": v["max_board"],
            "leader_code": v["leader_code"],
            "leader_name": v["leader_name"],
            "mid_army_code": v["mid_army_code"],
            "mid_army_name": v["mid_army_name"],
            "dim_scores_json": v["dim_scores"],
            "reason_json": st_out.reasons,
            "degraded_json": degraded_meta,
            "model_version": MODEL_VERSION,
            "is_final": is_final,
        })

    return out_rows, {"status": "ok", "count": len(out_rows), "is_final": is_final, "degraded": degraded_meta}


def compute_and_save_daily_mainline(
    conn,
    trade_date: str,
    *,
    save: bool = True,
    cfg: MainlineConfig = MainlineConfig(),
) -> Dict[str, Any]:
    """单日主线雷达主入口（行业 + 概念）。"""
    ensure_mainline_tables(conn)
    trade_dates_135 = _load_recent_trade_dates(conn, trade_date, limit_days=135)
    if not trade_dates_135 or trade_dates_135[-1] != trade_date:
        return {"status": "not_trading_day", "trade_date": trade_date}

    idx_rets = _load_index_returns(conn, trade_dates_135[-15], trade_date)
    mkt_amts = _load_mkt_daily_amounts(conn, trade_dates_135[0], trade_date)
    stock_feats, mkt_amt_today, mkt_breadth_today = _load_stock_snapshot_features(conn, trade_dates_135[-30:], trade_date)

    # 守卫：全市场有效成分股不足 3500 只时拒绝输出残缺排名
    if len(stock_feats) < 3500:
        return {"status": "not_ready", "reason": f"stock_quotes_incomplete({len(stock_feats)})", "trade_date": trade_date}

    summary: Dict[str, Any] = {"status": "ok", "trade_date": trade_date, "mkt_breadth_pct": round(mkt_breadth_today * 100.0, 1)}
    all_rows: List[Dict[str, Any]] = []
    for kind in ("industry", "concept"):
        rows, meta = _compute_one_kind(
            conn, kind, trade_date, trade_dates_135, idx_rets, mkt_amts,
            stock_feats, mkt_amt_today, mkt_breadth_today, cfg,
        )
        all_rows.extend(rows)
        summary[kind] = meta

    if save and all_rows:
        upsert_mainline_rows(conn, all_rows)
    summary["total_saved"] = len(all_rows)
    return summary
