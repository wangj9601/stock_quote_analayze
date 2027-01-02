#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
阶段 1：主线板块雷达（v2.0）16 个月本地离线对照回测脚本
（严格在本地执行，严禁在阿里云 4GB 生产机运行）

输出：
1. 样本内 (2025-09 ~ 2026-06) 与 样本外 (2026-07 ~ 2026-12) 分段评估；
2. 行业板块（主验证集）与概念板块（单列并注明当前成分股快照前视偏差）；
3. 各生命周期阶段 (LAUNCH / MAIN_UP / MAIN_UP+PULLBACK / OVERHEAT / RETREAT / NEUTRAL)
   未来 5 / 10 / 20 个交易日相对等权基准的超额收益与胜率；
4. 对照组：简单 10 日涨幅 Top 10 动量。
"""

from __future__ import annotations

import math
import os
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Dict, List, Tuple

from sqlalchemy import text

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from backend_api.database import engine
from backend_core.board_mainline.config import (
    EXCLUDED_BOARD_CODES,
    EXCLUDED_CONCEPT_NAMES,
    MainlineConfig,
    bayesian_smooth_rate,
    cross_section_percentile,
)
from backend_core.board_mainline.state_machine import (
    ENTRY_PULLBACK_READY,
    STAGE_LAUNCH,
    STAGE_MAIN_UP,
    STAGE_NEUTRAL,
    STAGE_OVERHEAT,
    STAGE_RETREAT,
    StageInput,
    classify_board_stage,
)


def _is_zt(code: str, name: str, chg: float) -> bool:
    u = (name or "").upper()
    if "ST" in u or "退" in u:
        return False
    if code.startswith(("300", "301", "688", "689")):
        return chg >= 19.6
    if code.startswith(("8", "4", "9")):
        return chg >= 29.5
    return chg >= 9.7


def run_backtest(start_date: str = "2025-09-01", end_date: str = "2026-12-25", split_date: str = "2026-07-01"):
    t0 = time.time()
    cfg = MainlineConfig()
    warm_s = (datetime.strptime(start_date, "%Y-%m-%d") - timedelta(days=190)).strftime("%Y-%m-%d")

    with engine.connect() as conn:
        # 1. 交易日历与上证指数涨跌
        idx_rows = conn.execute(text("""
            SELECT trade_date::text AS dt, pct_chg
            FROM index_historical_quotes
            WHERE code = '000001' AND trade_date >= CAST(:ws AS DATE) AND trade_date <= CAST(:e AS DATE)
            ORDER BY trade_date ASC
        """), {"ws": warm_s, "e": end_date}).fetchall()
        all_dates = [r[0] for r in idx_rows]
        idx_ret = {r[0]: float(r[1] or 0.0) for r in idx_rows}
        eval_dates = [d for d in all_dates if d >= start_date]
        date_idx = {d: i for i, d in enumerate(all_dates)}
        print(f"[加载] 交易日={len(eval_dates)} ({eval_dates[0]}~{eval_dates[-1]})", flush=True)

        # 2. 个股基础信息 + RS>=80 集合
        basic_map = {str(r[0]): (r[1] or "") for r in conn.execute(text("SELECT code, name FROM stock_basic_info")).fetchall()}
        rs80_by_date: Dict[str, set] = defaultdict(set)
        for dt, code in conn.execute(text("""
            SELECT date, code FROM rs_ratings
            WHERE market_type = 'CN' AND date >= :s AND date <= :e AND rs_rating >= 80
        """), {"s": start_date, "e": end_date}).fetchall():
            rs80_by_date[dt].add(str(code))

        # 3. 预加载全区间个股日线计算每日每只股票: above_ma20, is_zt, consec_zt, zt_5d, amount
        q_start = (datetime.strptime(start_date, "%Y-%m-%d") - timedelta(days=45)).strftime("%Y-%m-%d")
        q_rows = conn.execute(text("""
            SELECT code, date, close, change_percent, amount
            FROM historical_quotes
            WHERE date >= :s AND date <= :e
            ORDER BY code, date ASC
        """), {"s": q_start, "e": end_date}).fetchall()

        mkt_amt: Dict[str, float] = defaultdict(float)
        mkt_above_cnt: Dict[str, int] = defaultdict(int)
        mkt_valid_cnt: Dict[str, int] = defaultdict(int)
        # 按日期索引：above_ma20 集合、近5日有涨停集合、截至当日连板字典
        above_set: Dict[str, set] = defaultdict(set)
        valid_set: Dict[str, set] = defaultdict(set)
        zt5_set: Dict[str, set] = defaultdict(set)
        consec_map: Dict[str, Dict[str, int]] = defaultdict(dict)
        stock_day_chg_amt: Dict[str, Dict[str, Tuple[float, float]]] = defaultdict(dict)

        cur_c = None
        cl_win: List[float] = []
        zt_idx_win: List[int] = []
        consec_cur = 0
        last_zt_i = -999

        for code, dt, c, chg, amt in q_rows:
            if c is None or c <= 0:
                continue
            code = str(code)
            if code != cur_c:
                cur_c = code
                cl_win = []
                zt_idx_win = []
                consec_cur = 0
                last_zt_i = -999
            cf = float(c)
            chgf = float(chg or 0.0)
            amtf = float(amt or 0.0)
            cl_win.append(cf)
            if len(cl_win) > 20:
                cl_win.pop(0)
            di = date_idx.get(dt, -999)
            name = basic_map.get(code, "")
            is_z = _is_zt(code, name, chgf)
            if is_z:
                consec_cur = (consec_cur + 1) if (di == last_zt_i + 1) else 1
                last_zt_i = di
                zt_idx_win.append(di)
            else:
                consec_cur = 0
            while zt_idx_win and di - zt_idx_win[0] >= 5:
                zt_idx_win.pop(0)

            if dt >= start_date:
                mkt_amt[dt] += amtf
                stock_day_chg_amt[dt][code] = (chgf, amtf)
                if len(cl_win) >= 20:
                    mkt_valid_cnt[dt] += 1
                    valid_set[dt].add(code)
                    if cf >= sum(cl_win) / 20.0:
                        mkt_above_cnt[dt] += 1
                        above_set[dt].add(code)
                if zt_idx_win:
                    zt5_set[dt].add(code)
                if consec_cur > 0:
                    consec_map[dt][code] = consec_cur
        del q_rows
        print(f"[预计算] 个股日度特征完成 ({time.time()-t0:.1f}s)", flush=True)

        # 4. 分别回测 industry（主验证）与 concept（参考对照）
        for kind, klabel in (("industry", "行业板块（主验证集）"), ("concept", "概念板块（含快照前视偏差，单列参考）")):
            basic_tbl = "industry_board_basic_info" if kind == "industry" else "concept_board_basic_info"
            hist_tbl = "industry_board_historical_quotes" if kind == "industry" else "concept_board_historical_quotes"
            const_tbl = "industry_board_constituents" if kind == "industry" else "concept_board_constituents"

            b_rows = conn.execute(text(f"SELECT board_code, board_name FROM {basic_tbl} WHERE board_code_source = 'tonghuashun'")).fetchall()
            boards = {}
            for bc, bn in b_rows:
                bc_s, bn_s = str(bc).strip(), str(bn or "").strip()
                if not bc_s or bc_s in EXCLUDED_BOARD_CODES:
                    continue
                if kind == "concept" and bn_s in EXCLUDED_CONCEPT_NAMES:
                    continue
                boards[bc_s] = bn_s

            c_rows = conn.execute(text(f"SELECT board_code, stock_code FROM {const_tbl} WHERE board_code = ANY(:codes)"), {"codes": list(boards.keys())}).fetchall()
            members: Dict[str, List[str]] = defaultdict(list)
            for bc, sc in c_rows:
                members[str(bc)].append(str(sc))

            valid_boards = {
                bc: bn for bc, bn in boards.items()
                if len(members[bc]) >= cfg.min_member_count and (kind == "industry" or len(members[bc]) <= cfg.max_concept_members)
            }

            h_rows = conn.execute(text(f"""
                SELECT board_code, trade_date::text AS dt, high, low, close, amount
                FROM {hist_tbl}
                WHERE board_code = ANY(:codes) AND trade_date >= CAST(:ws AS DATE) AND trade_date <= CAST(:e AS DATE)
                ORDER BY board_code, trade_date ASC
            """), {"codes": list(valid_boards.keys()), "ws": warm_s, "e": end_date}).fetchall()

            # 组装板块完整时间序列：board_series[bc] = {dt: (h, l, c, amt)}
            b_data: Dict[str, Dict[str, Tuple[float, float, float, float]]] = defaultdict(dict)
            for bc, dt, h, l, c, amt in h_rows:
                if c and c > 0:
                    b_data[str(bc)][dt] = (float(h or c), float(l or c), float(c), float(amt or 0.0))

            # 构造按 all_dates 对齐的数组，便于 O(1) 计算历史特征与未来 5/10/20 日收益
            b_close_arr: Dict[str, List[float]] = {}
            b_amt_arr: Dict[str, List[float]] = {}
            b_tr_arr: Dict[str, List[float]] = {}
            for bc in valid_boards:
                cs, ams, trs = [], [], []
                prev_c = 0.0
                for d in all_dates:
                    rec = b_data[bc].get(d)
                    if rec:
                        bh, bl, bcl, ba = rec
                        tr = (max(bh - bl, abs(bh - prev_c), abs(bl - prev_c)) / prev_c * 100.0) if prev_c > 0 else 2.0
                        prev_c = bcl
                        cs.append(bcl)
                        ams.append(ba)
                        trs.append(tr)
                    else:
                        cs.append(prev_c)
                        ams.append(0.0)
                        trs.append(0.0)
                b_close_arr[bc] = cs
                b_amt_arr[bc] = ams
                b_tr_arr[bc] = trs

            # 状态机路径追踪
            prev_stage: Dict[str, str] = {}
            prev_stage_days: Dict[str, int] = defaultdict(int)
            prev_top_days: Dict[str, int] = defaultdict(int)
            prev_eb: Dict[str, float] = {}
            recent_top_hist: Dict[str, List[int]] = defaultdict(list)

            # 统计容器：split -> group_key -> horizon -> list of excess_ret
            stats = {
                "IS(样本内25-09~26-06)": defaultdict(lambda: defaultdict(list)),
                "OOS(样本外26-07~26-12)": defaultdict(lambda: defaultdict(list)),
            }

            for dt in eval_dates:
                ti = date_idx[dt]
                if ti + 20 >= len(all_dates):
                    break
                sp = "IS(样本内25-09~26-06)" if dt < split_date else "OOS(样本外26-07~26-12)"

                # 计算当日全板块等权未来 5/10/20 日基准收益
                fwd_b: Dict[int, Dict[str, float]] = {5: {}, 10: {}, 20: {}}
                for bc in valid_boards:
                    c0 = b_close_arr[bc][ti]
                    if c0 <= 0 or dt not in b_data[bc]:
                        continue
                    for h_days in (5, 10, 20):
                        ch = b_close_arr[bc][ti + h_days]
                        if ch > 0:
                            fwd_b[h_days][bc] = (ch / c0 - 1.0) * 100.0
                bench_fwd = {h: (sum(fwd_b[h].values()) / len(fwd_b[h]) if fwd_b[h] else 0.0) for h in (5, 10, 20)}

                # 准备当日截面特征
                mkt_b = (mkt_above_cnt[dt] / mkt_valid_cnt[dt] * 100.0) if mkt_valid_cnt[dt] > 0 else 50.0
                n_mkt = max(1, mkt_valid_cnt[dt])
                p_rs80 = len(rs80_by_date[dt]) / n_mkt
                p_zt5 = len(zt5_set[dt]) / n_mkt
                mkt_down_is = [k for k in range(max(1, ti - 9), ti + 1) if idx_ret.get(all_dates[k], 0.0) < 0]

                raw_day = {}
                for bc in valid_boards:
                    if dt not in b_data[bc] or ti < 25:
                        continue
                    cs = b_close_arr[bc]
                    c_now = cs[ti]
                    if c_now <= 0 or cs[ti - 20] <= 0:
                        continue
                    ma10 = sum(cs[ti - 9: ti + 1]) / 10.0
                    ma20 = sum(cs[ti - 19: ti + 1]) / 20.0
                    ma20_p5 = sum(cs[ti - 24: ti - 4]) / 20.0
                    ret1 = (c_now / cs[ti - 1] - 1.0) * 100.0 if cs[ti - 1] > 0 else 0.0
                    ret5 = (c_now / cs[ti - 5] - 1.0) * 100.0 if cs[ti - 5] > 0 else 0.0
                    ret10 = (c_now / cs[ti - 10] - 1.0) * 100.0 if cs[ti - 10] > 0 else ret5

                    tr_slice = [x for x in b_tr_arr[bc][ti - 19: ti + 1] if x > 0]
                    atr20_5d = (sum(tr_slice) / len(tr_slice) * math.sqrt(5.0)) if tr_slice else None

                    if len(mkt_down_is) >= 3:
                        beat = sum(1 for k in mkt_down_is if cs[k - 1] > 0 and (cs[k] / cs[k - 1] - 1.0) * 100.0 > idx_ret[all_dates[k]])
                        res_r = beat / len(mkt_down_is)
                    else:
                        res_r = None

                    # 120 日拥挤度分位
                    crowd = None
                    ams = b_amt_arr[bc]
                    mkt_sh = (ams[ti] / mkt_amt[dt]) if mkt_amt[dt] > 0 else 0.0
                    if ti >= 60:
                        shs = []
                        for k in range(max(0, ti - 119), ti + 1):
                            ma_k = mkt_amt.get(all_dates[k], 0.0)
                            if ma_k > 0 and ams[k] > 0:
                                shs.append(ams[k] / ma_k)
                        if len(shs) >= 30:
                            cur5 = sum(shs[-5:]) / min(5, len(shs))
                            crowd = sum(1 for x in shs if x <= cur5) / len(shs) * 100.0

                    mems = members[bc]
                    v_m = [sc for sc in mems if sc in valid_set[dt]]
                    if not v_m:
                        continue
                    abv_m = sum(1 for sc in v_m if sc in above_set[dt])
                    br_pct = abv_m / len(v_m) * 100.0
                    eb_pct = br_pct - mkt_b
                    rs_k = sum(1 for sc in mems if sc in rs80_by_date[dt])
                    zt_k = sum(1 for sc in mems if sc in zt5_set[dt])
                    max_b = max((consec_map[dt].get(sc, 0) for sc in mems), default=0)

                    raw_day[bc] = {
                        "c": c_now, "ma10": ma10, "ma20": ma20, "ma20_up": ma20 > ma20_p5,
                        "ret1": ret1, "ret5": ret5, "ret10": ret10, "atr20_5d": atr20_5d,
                        "res_r": res_r, "crowd": crowd, "mkt_sh": mkt_sh, "eb": eb_pct,
                        "rs_sm": bayesian_smooth_rate(rs_k, len(mems), p_rs80, cfg.bayes_prior_m),
                        "zt_sm": bayesian_smooth_rate(zt_k, len(mems), p_zt5, cfg.bayes_prior_m),
                        "max_b": max_b, "zt_k": zt_k,
                    }

                if len(raw_day) < 15:
                    continue

                pr5 = cross_section_percentile({k: v["ret5"] for k, v in raw_day.items()})
                pr10 = cross_section_percentile({k: v["ret10"] for k, v in raw_day.items()})
                peb = cross_section_percentile({k: v["eb"] for k, v in raw_day.items()})
                prs = cross_section_percentile({k: v["rs_sm"] for k, v in raw_day.items()})
                pzt = cross_section_percentile({k: v["zt_sm"] for k, v in raw_day.items()})

                scored = []
                for bc, v in raw_day.items():
                    d1 = (5.0 if v["c"] >= v["ma20"] else 0.0) + (5.0 if v["ma20_up"] else 0.0) + (0.5 * pr5[bc] + 0.5 * pr10[bc]) / 100.0 * 12.0 + (v["res_r"] * 8.0 if v["res_r"] is not None else pr5[bc] / 100.0 * 8.0)
                    d2 = peb[bc] / 100.0 * 15.0 + prs[bc] / 100.0 * 15.0
                    mb = v["max_b"]
                    d3 = pzt[bc] / 100.0 * 12.0 + (8.0 if mb >= 4 else (6.0 if mb == 3 else (3.0 if mb == 2 else (1.0 if mb == 1 else 0.0)))) + (5.0 if v["zt_k"] >= 3 else (3.0 if v["zt_k"] == 2 else 0.0))
                    cp = v["crowd"]
                    d4 = (5.0 if cp is None else (10.0 if 40.0 <= cp <= 80.0 else (5.0 if (25.0 <= cp < 40.0 or 80.0 < cp <= 88.0) else 0.0))) + 2.5
                    scored.append((bc, round(d1 + d2 + d3 + d4, 2), v))

                scored.sort(key=lambda x: (-x[1], -x[2]["ret5"]))

                # 对照组：简单 10 日涨幅 Top 10
                mom_top10 = {bc for bc, _ in sorted(((k, v["ret10"]) for k, v in raw_day.items()), key=lambda x: -x[1])[:10]}
                for bc in mom_top10:
                    for h_days in (5, 10, 20):
                        if bc in fwd_b[h_days]:
                            stats[sp]["对照组:10日动量Top10"][h_days].append(fwd_b[h_days][bc] - bench_fwd[h_days])

                for rank_i, (bc, sc, v) in enumerate(scored, 1):
                    was_m = any(ti - prev_i <= 5 for prev_i in recent_top_hist[bc])
                    eb_drop = max(0.0, prev_eb.get(bc, v["eb"]) - v["eb"])
                    st_out = classify_board_stage(
                        StageInput(
                            total_score=sc, rank=rank_i, close=v["c"], ma10=v["ma10"], ma20=v["ma20"],
                            ret_1d_pct=v["ret1"], ret_5d_pct=v["ret5"], board_atr20_5d_pct=v["atr20_5d"],
                            crowd_pct_120=v["crowd"], mkt_amount_share=v["mkt_sh"],
                            excess_breadth_drop_5d_pp=eb_drop,
                            prev_stage=prev_stage.get(bc), prev_stage_days=prev_stage_days[bc],
                            prev_top_days=prev_top_days[bc], was_mainline_recent_5d=was_m,
                        ),
                        cfg,
                    )
                    prev_stage[bc] = st_out.stage
                    prev_stage_days[bc] = st_out.stage_days
                    prev_top_days[bc] = st_out.top_days
                    prev_eb[bc] = v["eb"]
                    if st_out.top_days >= 1:
                        recent_top_hist[bc].append(ti)
                        if len(recent_top_hist[bc]) > 10:
                            recent_top_hist[bc].pop(0)

                    for h_days in (5, 10, 20):
                        if bc in fwd_b[h_days]:
                            ex_r = fwd_b[h_days][bc] - bench_fwd[h_days]
                            stats[sp][st_out.stage][h_days].append(ex_r)
                            if st_out.entry_flag == ENTRY_PULLBACK_READY:
                                stats[sp]["MAIN_UP+PULLBACK"][h_days].append(ex_r)

            print("\n" + "=" * 86)
            print(f"📊 {klabel} — 各阶段未来 5 / 10 / 20 日超额收益（相对等权全板块）")
            print("=" * 86)
            order = [STAGE_LAUNCH, STAGE_MAIN_UP, "MAIN_UP+PULLBACK", STAGE_OVERHEAT, STAGE_RETREAT, STAGE_NEUTRAL, "对照组:10日动量Top10"]
            for sp_name in ("IS(样本内25-09~26-06)", "OOS(样本外26-07~26-12)"):
                print(f"\n--- {sp_name} ---")
                print(f"  {'阶段/对照组':18s} | {'样本数':>6s} | {'5日超额(胜率)':>16s} | {'10日超额(胜率)':>16s} | {'20日超额(胜率)':>16s}")
                for g in order:
                    d5 = stats[sp_name][g][5]
                    d10 = stats[sp_name][g][10]
                    d20 = stats[sp_name][g][20]
                    if not d10:
                        continue
                    def fmt(arr):
                        avg = sum(arr) / len(arr)
                        wr = sum(1 for x in arr if x > 0) / len(arr) * 100.0
                        return f"{avg:+6.2f}%({wr:4.1f}%)"
                    print(f"  {g:18s} | {len(d10):6d} | {fmt(d5):>16s} | {fmt(d10):>16s} | {fmt(d20):>16s}")

    print(f"\n[完成] 总耗时 {time.time()-t0:.1f}s")


if __name__ == "__main__":
    run_backtest()
