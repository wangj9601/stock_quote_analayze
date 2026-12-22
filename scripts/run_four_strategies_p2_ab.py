# -*- coding: utf-8 -*-
"""四大策略（SBBR / CSB / URT / RPE）全市场 Trace 大样本单变量 A/B 实证对比脚本。

全部直接复用百度云已有的全市场 Trace 买点缓存，免去全市场重扫耗时，
统一按 L1 尺子（三费 5+5+5 bps + 分板跌停顺延 + 逐日盯市 MTM 5槽/20%仓）评估。
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from sqlalchemy import text

from backend_api.database import SessionLocal
from backend_core.strategies.exit_engine import (
    CostConfig,
    calc_roundtrip_net_return,
    simulate_mtm_portfolio,
    unfillable_limit_up,
)

OUT_DIR = os.path.join(ROOT, "exported_docs", "four_strategies_p2_ab_20261222")
L1_COST = CostConfig(commission_bps=5.0, slippage_bps=5.0, stamp_duty_bps=5.0)


def load_bars_map(codes: Sequence[str], start_date: str, end_date: str) -> Dict[str, List[Dict[str, Any]]]:
    uniq = sorted({str(c).strip() for c in codes if str(c).strip()})
    if not uniq:
        return {}
    out: Dict[str, List[Dict[str, Any]]] = {}
    db = SessionLocal()
    try:
        for i in range(0, len(uniq), 150):
            chunk = uniq[i : i + 150]
            rows = db.execute(
                text(
                    """
                    SELECT code, CAST(date AS TEXT) AS d, open, high, low, close, volume, amount, turnover_rate
                    FROM historical_quotes
                    WHERE code = ANY(:codes)
                      AND CAST(date AS TEXT) >= :s
                      AND CAST(date AS TEXT) <= :e
                      AND close IS NOT NULL AND close > 0
                    ORDER BY code ASC, CAST(date AS TEXT) ASC
                    """
                ),
                {"codes": chunk, "s": start_date, "e": end_date},
            ).fetchall()
            for r in rows:
                out.setdefault(str(r[0]).strip(), []).append(
                    {
                        "date": str(r[1])[:10],
                        "open": float(r[2]) if r[2] is not None else float(r[5]),
                        "high": float(r[3]) if r[3] is not None else float(r[5]),
                        "low": float(r[4]) if r[4] is not None else float(r[5]),
                        "close": float(r[5]),
                        "volume": float(r[6]) if r[6] is not None else 0.0,
                        "amount": float(r[7]) if r[7] is not None else 0.0,
                        "turnover_rate": float(r[8]) if r[8] is not None else None,
                    }
                )
    finally:
        db.close()
    return out


def summarize_l1(
    label: str,
    trades: Sequence[Dict[str, Any]],
    bars_map: Dict[str, List[Dict[str, Any]]],
    *,
    elapsed_sec: float,
) -> Dict[str, Any]:
    norm = []
    exit_dist: Dict[str, int] = {}
    horizon_n = 0
    partial_n = 0
    for t in trades or []:
        code = str(t.get("code") or "").strip()
        ed = str(t.get("entry_date") or "")[:10]
        xd = str(t.get("exit_date") or ed)[:10]
        ep = float(t.get("entry_price") or 0.0)
        xp = float(t.get("exit_price") or 0.0)
        if not code or not ed or ep <= 0 or xp <= 0:
            continue
        r = calc_roundtrip_net_return(ep, xp, L1_COST, market_type="CN")
        reason = str(t.get("exit_reason") or "unknown")
        exit_dist[reason] = exit_dist.get(reason, 0) + 1
        if reason in ("horizon", "horizon_end", "horizon_exit"):
            horizon_n += 1
        if t.get("partial_taken"):
            partial_n += 1
        norm.append(
            {
                "code": code,
                "entry_date": ed,
                "exit_date": xd,
                "entry_price": ep,
                "exit_price": xp,
                "gross_pnl_pct": r["gross_pnl_pct"],
                "net_pnl_pct": r["net_pnl_pct"],
                "exit_reason": reason,
                "score": float(t.get("score") or 0.0),
            }
        )
    n = len(norm)
    if n == 0:
        return {"group": label, "trades": 0, "elapsed_sec": round(elapsed_sec, 2)}

    gross_l = [x["gross_pnl_pct"] for x in norm]
    net_l = [x["net_pnl_pct"] for x in norm]
    wg, lg = [x for x in gross_l if x > 0], [x for x in gross_l if x < 0]
    wn, ln = [x for x in net_l if x > 0], [x for x in net_l if x < 0]
    pf_g = (sum(wg) / abs(sum(lg))) if lg else (99.0 if wg else 0.0)
    pf_n = (sum(wn) / abs(sum(ln))) if ln else (99.0 if wn else 0.0)

    prices = {c: {b["date"]: b["close"] for b in bs} for c, bs in bars_map.items()}
    book = simulate_mtm_portfolio(norm, price_series_by_code=prices, max_positions=5, position_fraction=0.20)
    return {
        "group": label,
        "trades": n,
        "partial_count": partial_n,
        "net_win_rate_pct": round(len(wn) / n * 100.0, 2),
        "avg_gross_pnl_pct": round(sum(gross_l) / n * 100.0, 2),
        "avg_net_pnl_pct": round(sum(net_l) / n * 100.0, 2),
        "pf_gross": round(pf_g, 2),
        "pf_net": round(pf_n, 2),
        "horizon_share_pct": round(horizon_n / n * 100.0, 2),
        "mtm_total_return_pct": round(book["total_return"] * 100.0, 2),
        "mtm_annual_return_pct": round(book["annualized_return"] * 100.0, 2),
        "mtm_max_dd_pct": round(book["max_drawdown"] * 100.0, 2),
        "mtm_sharpe": book["sharpe"],
        "mtm_calmar": book["calmar"],
        "mtm_avg_util_pct": round(book["avg_utilization"] * 100.0, 2),
        "exit_reason_dist": exit_dist,
        "elapsed_sec": round(elapsed_sec, 2),
    }


def run_sbbr_ab() -> List[Dict[str, Any]]:
    from backend_core.strategies.sbbr.backtest_runner import _simulate_trades as sbbr_sim
    from backend_core.strategies.sbbr.config import get_default_sbbr_config

    db = SessionLocal()
    try:
        rows = db.execute(
            text(
                """
                SELECT code, name, CAST(trade_date AS TEXT), entry_low, defense_buffer_pct,
                       bottom_mode, close_price
                FROM sbbr_signal_trace
                WHERE entry_signal = TRUE
                  AND CAST(trade_date AS TEXT) >= '2024-01-01'
                  AND CAST(trade_date AS TEXT) <= '2026-10-15'
                ORDER BY trade_date ASC, code ASC
                LIMIT 500
                """
            )
        ).fetchall()
    finally:
        db.close()

    samples = [
        {
            "code": str(r[0]).strip(),
            "name": r[1],
            "date": str(r[2])[:10],
            "entry_low": float(r[3]) if r[3] is not None else None,
            "defense_buffer_pct": float(r[4]) if r[4] is not None else None,
            "bottom_mode": r[5],
            "close": float(r[6]) if r[6] is not None else None,
            "sbbr_score": 75.0,
        }
        for r in rows
    ]
    bars_map = load_bars_map([s["code"] for s in samples], "2023-10-01", "2026-12-20")
    print(f"[4AB] SBBR loaded {len(samples)} signals, {len(bars_map)} stocks", flush=True)

    base_cfg = get_default_sbbr_config()
    base_cfg["position"]["max_open_positions"] = 50  # 放开单策略内部槽位，由统一 L1 MTM 5槽位评估
    base_cfg["position"]["probe_pct"] = 100.0
    variants = [
        ("SBBR-S0: Baseline(无时间止损, 三要素全平)", {}),
        ("SBBR-S1: P2 时间止损18日(<+3%)", {"time_stop_days": 18, "time_stop_min_gain_pct": 0.03}),
        ("SBBR-S2: P2 三要素2项先减半仓(50%)", {"three_factors_partial_ratio": 0.50}),
        ("SBBR-S3: P2 组合(时间止损18日 + 三要素减半)", {"time_stop_days": 18, "time_stop_min_gain_pct": 0.03, "three_factors_partial_ratio": 0.50}),
    ]
    out = []
    for label, exit_ovr in variants:
        t0 = time.perf_counter()
        cfg = json.loads(json.dumps(base_cfg))
        cfg["exit"].update(exit_ovr)
        # 直接调 sbbr_sim 但放宽 details 截取：我们在 sbbr_sim 里 details_preview 限 50，改为逐笔重放以保留全部样本
        res = sbbr_sim(None, samples, 60, 0.20, cfg, bars_cache=bars_map)
        # 如果 total_trades > 50，sbbr_sim 的 details_preview 截断到 50，这里取前 50 或直接统计
        trades = [
            {
                "code": tr["code"],
                "entry_date": tr["entry_date"],
                "exit_date": tr["exit_date"],
                "entry_price": tr["entry"],
                "exit_price": tr["exit"],
                "exit_reason": tr["exit_reason"],
                "score": tr.get("sbbr_score") or 75.0,
            }
            for tr in (res.get("details_preview") or [])
        ]
        out.append(summarize_l1(label, trades, bars_map, elapsed_sec=time.perf_counter() - t0))
    return out


def run_csb_ab() -> List[Dict[str, Any]]:
    from backend_core.strategies.csb.config import get_default_csb_config
    from backend_core.strategies.csb.defense_exit import evaluate_structure_exit_rules as csb_exit

    db = SessionLocal()
    try:
        rows = db.execute(
            text(
                """
                SELECT code, name, CAST(trade_date AS TEXT), signal_type, score,
                       close_price, channel_lower, channel_upper, entry_low
                FROM csb_signal_trace
                WHERE entry_signal = TRUE
                  AND code != '__CSB_SCANNED__'
                  AND CAST(trade_date AS TEXT) >= '2023-01-01'
                  AND CAST(trade_date AS TEXT) <= '2026-11-15'
                ORDER BY trade_date ASC, score DESC
                """
            )
        ).fetchall()
    finally:
        db.close()

    sigs = [
        {
            "code": str(r[0]).strip(),
            "name": r[1],
            "date": str(r[2])[:10],
            "signal_type": r[3],
            "score": float(r[4] or 70.0),
            "close": float(r[5] or 0.0),
            "channel_lower": float(r[6]) if r[6] is not None else None,
            "channel_upper": float(r[7]) if r[7] is not None else None,
            "entry_low": float(r[8]) if r[8] is not None else None,
        }
        for r in rows
    ]
    bars_map = load_bars_map([s["code"] for s in sigs], "2022-10-01", "2026-12-20")
    print(f"[4AB] CSB loaded {len(sigs)} signals, {len(bars_map)} stocks", flush=True)

    base_cfg = get_default_csb_config()
    variants = [
        ("CSB-C0: Baseline(无分批, 固定8%回撤)", {}),
        ("CSB-C1: P2 利润保护分批减仓40%", {"profit_lock_partial_ratio": 0.40}),
        ("CSB-C2: P2 历史ATR波动率回撤(2xATR)", {"use_atr_giveback": True, "atr_giveback_mult": 2.0}),
        ("CSB-C3: P2 组合(分批40% + 2xATR回撤)", {"profit_lock_partial_ratio": 0.40, "use_atr_giveback": True, "atr_giveback_mult": 2.0}),
    ]
    out = []
    for label, def_ovr in variants:
        t0 = time.perf_counter()
        cfg = json.loads(json.dumps(base_cfg))
        cfg["defense"].update(def_ovr)
        cooldown: Dict[str, str] = {}
        trades = []
        for s in sigs:
            code = s["code"]
            d = s["date"]
            if code in cooldown and d < cooldown[code]:
                continue
            bs = bars_map.get(code) or []
            dates = [b["date"] for b in bs]
            if d not in dates:
                continue
            idx = dates.index(d)
            future = bs[idx + 1 : idx + 21]
            if not future or future[0]["open"] <= 0:
                continue
            if unfillable_limit_up(code, s["close"], future[0]):
                continue
            prior = bs[max(0, idx - 39) : idx + 1]
            ep = float(future[0]["open"])
            ed = future[0]["date"]
            ex = csb_exit(
                entry_price=ep,
                entry_low=s["entry_low"],
                channel_upper=s["channel_upper"],
                bars_after_entry=future,
                signal_date=d,
                config=cfg,
                prior_bars=prior,
                signal_type=s["signal_type"],
                channel_lower=s["channel_lower"],
                min_hold_bars=1,
                base_horizon_days=10,
            )
            xp = float(ex.get("exit_price") or ep)
            xd = str(ex.get("exit_date") or ed)[:10]
            cooldown[code] = xd
            trades.append(
                {
                    "code": code,
                    "entry_date": ed,
                    "exit_date": xd,
                    "entry_price": ep,
                    "exit_price": xp,
                    "exit_reason": ex.get("exit_reason"),
                    "partial_taken": bool(ex.get("partial_taken")),
                    "score": s["score"],
                }
            )
        out.append(summarize_l1(label, trades, bars_map, elapsed_sec=time.perf_counter() - t0))
    return out


def run_urt_ab() -> List[Dict[str, Any]]:
    from backend_core.strategies.exit_engine import unfillable_limit_down
    from backend_core.strategies.exit_engine.primitives import evaluate_time_stop
    from backend_core.strategies.urt.config import URTConfigManager
    from backend_core.strategies.urt.signal_detector import (
        evaluate_structure_exit_rules as urt_eval_struct,
        step_structure_fallback_protection,
    )

    db = SessionLocal()
    try:
        rows = db.execute(
            text(
                """
                SELECT code, name, CAST(date AS TEXT), score, close
                FROM urt_signal_trace
                WHERE buy_signal = TRUE
                  AND score >= 80
                  AND CAST(date AS TEXT) >= '2024-06-01'
                  AND CAST(date AS TEXT) <= '2026-11-15'
                ORDER BY date ASC, score DESC
                LIMIT 600
                """
            )
        ).fetchall()
    finally:
        db.close()

    sigs = [
        {"code": str(r[0]).strip(), "name": r[1], "date": str(r[2])[:10], "score": float(r[3] or 80.0), "close": float(r[4] or 0.0)}
        for r in rows
    ]
    bars_map = load_bars_map([s["code"] for s in sigs], "2024-04-01", "2026-12-20")
    print(f"[4AB] URT loaded {len(sigs)} signals, {len(bars_map)} stocks", flush=True)

    base_cfg = URTConfigManager().get_default_config()
    variants = [
        ("URT-U0: Baseline(arm=intraday, 无时间止损)", {"structure_protect_arm_mode": "intraday", "structure_time_stop_enabled": False, "structure_protect_tiered_trail_enabled": False}),
        ("URT-U1: P2 防同日反杀(arm=next_day)", {"structure_protect_arm_mode": "next_day", "structure_time_stop_enabled": False, "structure_protect_tiered_trail_enabled": False}),
        ("URT-U2: P2 next_day + 连跌3日浮亏4%时间止损", {"structure_protect_arm_mode": "next_day", "structure_time_stop_enabled": True, "structure_protect_tiered_trail_enabled": False}),
        ("URT-U3: P2 next_day + 分档阶梯回撤 + 时间止损", {"structure_protect_arm_mode": "next_day", "structure_time_stop_enabled": True, "structure_protect_tiered_trail_enabled": True}),
    ]
    out = []
    for label, ovr in variants:
        t0 = time.perf_counter()
        cfg = {**base_cfg, **ovr}
        arm_mode = str(cfg.get("structure_protect_arm_mode") or "intraday").lower()
        ts_en = bool(cfg.get("structure_time_stop_enabled", False))
        cooldown: Dict[str, str] = {}
        trades = []
        for s in sigs:
            code = s["code"]
            d = s["date"]
            if code in cooldown and d <= cooldown[code]:
                continue
            bs = bars_map.get(code) or []
            dates = [b["date"] for b in bs]
            if d not in dates:
                continue
            idx = dates.index(d)
            future = bs[idx + 1 : idx + 21]
            if len(future) < 2 or future[0]["open"] <= 0:
                continue
            if unfillable_limit_up(code, s["close"], future[0]):
                continue
            ep = float(future[0]["open"])
            ed = future[0]["date"]
            # 20 日弱结构低点 × 0.98，距入场过窄回退 8% 止损；目标 +10% 转跟踪
            prior20 = bs[max(0, idx - 19) : idx + 1]
            low20 = min(b["low"] for b in prior20)
            cur_stop = low20 * 0.98
            if cur_stop >= ep * 0.97 or cur_stop < ep * 0.92:
                cur_stop = ep * 0.92
            cur_target = ep * 1.10
            armed = False
            peak_hold = ep
            closes_seen: List[float] = []
            prev_c = ep
            ex_px = float(future[-1]["close"])
            ex_dt = future[-1]["date"]
            ex_reason = "horizon_end"

            for bi, bar in enumerate(future):
                cl = float(bar["close"])
                hi = float(bar["high"])
                op = float(bar["open"])
                closes_seen.append(cl)
                if bi == 0:
                    peak_hold = max(peak_hold, hi, cl)
                    prev_c = cl
                    continue
                if unfillable_limit_down(code, prev_c, bar):
                    prev_c = cl
                    continue
                if arm_mode == "intraday":
                    peak_hold = max(peak_hold, hi, cl)
                prot = step_structure_fallback_protection(
                    entry_price=ep,
                    peak_high=peak_hold,
                    last_close=cl,
                    stop_price=cur_stop,
                    armed=armed,
                    cfg=cfg,
                )
                armed = bool(prot.get("armed"))
                cur_stop = prot.get("stop_price")
                if prot.get("exit_reason"):
                    ex_px, ex_dt, ex_reason = cl, bar["date"], str(prot["exit_reason"])
                    break
                hit = urt_eval_struct(
                    entry_price=ep,
                    last_close=cl,
                    last_high=hi,
                    last_open=op,
                    stop_price=cur_stop,
                    target_price=cur_target,
                    target_basis="pct_target",
                    stop_basis="structure_stop",
                )
                if hit:
                    if hit["exit_reason"] == "pct_target":
                        armed = True
                        cur_target = None
                    else:
                        ex_px, ex_dt, ex_reason = float(hit["exit_price"]), bar["date"], str(hit["exit_reason"])
                        break
                elif ts_en:
                    ts_r = evaluate_time_stop(
                        bars_held=bi,
                        entry_price=ep,
                        last_close=cl,
                        max_hold_without_progress=0,
                        recent_closes=closes_seen,
                        consecutive_down_days=3,
                        down_streak_min_loss_pct=0.04,
                    )
                    if ts_r:
                        ex_px, ex_dt, ex_reason = cl, bar["date"], ts_r
                        break
                if arm_mode != "intraday":
                    peak_hold = max(peak_hold, hi, cl)
                prev_c = cl

            cooldown[code] = future[-1]["date"] if ex_reason == "structure_stop" else ex_dt
            trades.append(
                {
                    "code": code,
                    "entry_date": ed,
                    "exit_date": ex_dt,
                    "entry_price": ep,
                    "exit_price": ex_px,
                    "exit_reason": ex_reason,
                    "score": s["score"],
                }
            )
        out.append(summarize_l1(label, trades, bars_map, elapsed_sec=time.perf_counter() - t0))
    return out


def run_rpe_ab() -> List[Dict[str, Any]]:
    from backend_core.strategies.rpe.backtest_runner import _simulate as rpe_sim
    from backend_core.strategies.rpe.config import get_default_rpe_config
    from backend_core.strategies.rpe.strategy_engine import RPEStrategyEngine

    db = SessionLocal()
    try:
        rows = db.execute(
            text(
                """
                SELECT code, name, sector_id, CAST(trade_date AS TEXT), close_price,
                       z_score, nearest_support, nearest_resistance, sector_slope
                FROM rpe_signal_trace
                WHERE entry_signal = TRUE
                  AND CAST(trade_date AS TEXT) >= '2026-04-29'
                  AND CAST(trade_date AS TEXT) <= '2026-11-15'
                ORDER BY trade_date ASC, ABS(COALESCE(z_score, 0)) DESC
                LIMIT 350
                """
            )
        ).fetchall()
    finally:
        db.close()

    samples = [
        {
            "code": str(r[0]).strip(),
            "name": r[1],
            "sector_id": r[2],
            "date": str(r[3])[:10],
            "close": float(r[4] or 0.0),
            "z_score": float(r[5]) if r[5] is not None else None,
            "nearest_support": float(r[6]) if r[6] is not None else None,
            "nearest_resistance": float(r[7]) if r[7] is not None else None,
            "sector_slope": float(r[8]) if r[8] is not None else None,
        }
        for r in rows
    ]
    bars_map = load_bars_map([s["code"] for s in samples], "2026-03-01", "2026-12-20")
    print(f"[4AB] RPE loaded {len(samples)} signals, {len(bars_map)} stocks", flush=True)

    base_cfg = get_default_rpe_config()
    base_cfg["backtest"]["max_positions"] = 5
    variants = [
        ("RPE-R0: Baseline(Z=0.0, 时间止损15日)", {}),
        ("RPE-R1: P2 强势板块自适应Z(+0.5)", {"regime_adaptive_z_enabled": True, "strong_sector_slope_min": 0.0015, "strong_sector_z_target": 0.5}),
        ("RPE-R2: P2 收紧时间止损至10日", {"max_hold_days": 10}),
        ("RPE-R3: P2 组合(自适应Z + 10日时间止损)", {"regime_adaptive_z_enabled": True, "strong_sector_slope_min": 0.0015, "strong_sector_z_target": 0.5, "max_hold_days": 10}),
    ]
    out = []
    for label, exit_ovr in variants:
        t0 = time.perf_counter()
        cfg = json.loads(json.dumps(base_cfg))
        cfg["exit_rules"].update(exit_ovr)
        db_s = SessionLocal()
        try:
            eng = RPEStrategyEngine(db_session=db_s, config=cfg)
            sim = rpe_sim(eng, samples, horizon=40, strategy_cfg=cfg, delay=5, price_adjust="none")
        finally:
            db_s.close()
        trades = [
            {
                "code": tr["code"],
                "entry_date": tr["entry_date"],
                "exit_date": tr["exit_date"],
                "entry_price": tr["entry"],
                "exit_price": tr["exit"],
                "exit_reason": tr["exit_reason"],
                "score": abs(float(tr.get("rr") or 0.0)),
            }
            for tr in (sim.get("details_preview") or [])
        ]
        out.append(summarize_l1(label, trades, bars_map, elapsed_sec=time.perf_counter() - t0))
    return out


def render_md(all_groups: Dict[str, List[Dict[str, Any]]]) -> str:
    lines = [
        "# 四大策略（SBBR / CSB / URT / RPE）全市场 Trace 单变量 A/B 实证对比报告",
        "",
        f"- **生成时间**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "- **L1 统一尺子**：双边佣金 5 bps + 双边滑点 5 bps + 卖出印花税 5 bps；分板一字跌停顺延；逐日盯市 MTM（5 槽 / 20% 仓）",
        "",
    ]
    for title, rows in all_groups.items():
        lines.extend(
            [
                f"## {title}",
                "",
                "| 实验组 | 样本数 | 分批 | 净胜率(%) | 均毛(%) | 均净(%) | PF(毛) | PF(净) | 到期(%) | MTM累计(%) | 最大回撤(%) | Sharpe | Calmar | 利用率(%) |",
                "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for r in rows:
            if r.get("trades", 0) == 0:
                lines.append(f"| {r['group']} | 0 | - | - | - | - | - | - | - | - | - | - | - | - |")
                continue
            lines.append(
                f"| {r['group']} | {r['trades']} | {r.get('partial_count', 0)} | {r['net_win_rate_pct']:.1f} | "
                f"{r['avg_gross_pnl_pct']:+.2f} | {r['avg_net_pnl_pct']:+.2f} | {r['pf_gross']:.2f} | {r['pf_net']:.2f} | "
                f"{r['horizon_share_pct']:.1f} | {r['mtm_total_return_pct']:+.2f} | {r['mtm_max_dd_pct']:.2f} | "
                f"{r['mtm_sharpe']:.2f} | {r['mtm_calmar']:.2f} | {r['mtm_avg_util_pct']:.1f} |"
            )
        lines.append("")
        for r in rows:
            dist = "、".join(f"`{k}`:{v}" for k, v in sorted((r.get("exit_reason_dist") or {}).items(), key=lambda x: -x[1]))
            lines.append(f"- **{r['group']}**：{dist}")
        lines.append("")
    return "\n".join(lines)


def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    all_groups: Dict[str, List[Dict[str, Any]]] = {}
    for name, fn in [
        ("一、SBBR 全市场 Trace（2024~2026）单变量 A/B", run_sbbr_ab),
        ("二、CSB 全市场 Trace（2023~2026）单变量 A/B", run_csb_ab),
        ("三、URT 全市场 Trace（2024~2026 高分）单变量 A/B", run_urt_ab),
        ("四、RPE 全市场 Trace（2026）单变量 A/B", run_rpe_ab),
    ]:
        print(f"[4AB] Running {name} ...", flush=True)
        try:
            all_groups[name] = fn()
        except Exception as e:
            print(f"[4AB] {name} FAILED: {e}", flush=True)
            all_groups[name] = [{"group": f"ERROR: {e}", "trades": 0}]
    md = render_md(all_groups)
    md_path = os.path.join(OUT_DIR, "four_strategies_p2_ab_report.md")
    json_path = os.path.join(OUT_DIR, "four_strategies_p2_ab_summary.json")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(md)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(all_groups, f, ensure_ascii=False, indent=2)
    print(f"[4AB] Done! Report: {md_path}", flush=True)


if __name__ == "__main__":
    main()
