# -*- coding: utf-8 -*-
"""阶段三（P2）单变量 A/B 实证对比脚本（在百度云运行）：

1. SMC 3 年全市场 113 笔信号单变量 A/B（~5 秒完成）：
   - A0 (Baseline): tp1_partial=False, time_stop=0
   - A1 (TP1分批50%): tp1_partial=True (50%), time_stop=0
   - A2 (时间止损12日): tp1_partial=False, time_stop=12d (<+2%)
   - A3 (组合): tp1_partial=True (50%) + time_stop=12d (<+2%)
2. GMS 60 池 1 年单变量 A/B（仅扫 1 次信号，对同一批信号分别重放 3 组出场参数）：
   - G0 (Baseline): trail_arm_r=0.0, stop_loss_pct=0.06
   - G1 (P2武装门槛+1R): trail_arm_r=1.0, stop_loss_pct=0.06
   - G2 (P2武装门槛+1R + 止损8%): trail_arm_r=1.0, stop_loss_pct=0.08
   - G3 (P2武装门槛+1R + 历史ATR止损): trail_arm_r=1.0, use_atr_stop=True, stop_loss_pct=0.08

全部统一按 L1 三费（5+5+5 bps）+ 逐日盯市 MTM（5 槽 / 20% 仓）评估。
"""

from __future__ import annotations

import csv
import json
import os
import sys
import time
from datetime import date, datetime, timedelta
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
)
from backend_core.strategies.exit_engine.primitives import calc_historical_atr
from backend_core.strategies.gms.backtest_runner import (
    _get_entry_open_next_day_cn,
    _get_future_ohlc_cn,
    _get_observation_window_end_cn,
    _get_trading_dates_cn,
    _simulate_trade_exit as gms_sim_exit,
)
from backend_core.strategies.gms.frontend_interface import GMSFrontendInterface
from backend_core.strategies.smc.backtest_runner import _bearish_choch_dates_for_bars
from backend_core.strategies.smc.data_loader import SMCDataLoader
from backend_core.strategies.smc.defense_exit import simulate_trade_exit as smc_sim_exit

OUT_DIR = os.path.join(ROOT, "exported_docs", "p2_ab_experiments_20261222")
SMC_3Y_CSV = os.path.join(ROOT, "exported_docs", "smc_3y_purified_20261220", "purified", "trades.csv")
BASELINE_JSON = os.path.join(ROOT, "exported_docs", "honest_baseline_fast_20261221", "honest_baseline_summary.json")
L1_COST = CostConfig(commission_bps=5.0, slippage_bps=5.0, stamp_duty_bps=5.0)
START_DATE = "2025-11-01"
END_DATE = "2026-11-01"


def _norm_date(s: str) -> str:
    s = str(s or "").strip().replace("/", "-")
    parts = s.split("-")
    if len(parts) == 3:
        return f"{parts[0].zfill(4)}-{parts[1].zfill(2)}-{parts[2].zfill(2)}"
    return s[:10]


def load_price_series(codes: Sequence[str], start_date: str, end_date: str) -> Dict[str, Dict[str, float]]:
    uniq = sorted({str(c).strip() for c in codes if str(c).strip()})
    if not uniq:
        return {}
    out: Dict[str, Dict[str, float]] = {}
    db = SessionLocal()
    try:
        for i in range(0, len(uniq), 150):
            chunk = uniq[i : i + 150]
            rows = db.execute(
                text(
                    """
                    SELECT code, CAST(date AS TEXT), close
                    FROM historical_quotes
                    WHERE code = ANY(:codes)
                      AND CAST(date AS TEXT) >= :s
                      AND CAST(date AS TEXT) <= :e
                      AND close IS NOT NULL AND close > 0
                    """
                ),
                {"codes": chunk, "s": start_date, "e": end_date},
            ).fetchall()
            for c, d, cl in rows:
                out.setdefault(str(c).strip(), {})[str(d)[:10]] = float(cl)
    finally:
        db.close()
    return out


def summarize_group(label: str, trades: Sequence[Dict[str, Any]], *, elapsed_sec: float) -> Dict[str, Any]:
    n = len(trades)
    if n == 0:
        return {"group": label, "trades": 0, "elapsed_sec": round(elapsed_sec, 2)}
    gross_list = [float(t["gross_pnl_pct"]) for t in trades]
    net_list = [float(t["net_pnl_pct"]) for t in trades]
    wins_net = [x for x in net_list if x > 0]
    losses_net = [x for x in net_list if x < 0]
    pf_net = (sum(wins_net) / abs(sum(losses_net))) if losses_net else (99.0 if wins_net else 0.0)
    wins_g = [x for x in gross_list if x > 0]
    losses_g = [x for x in gross_list if x < 0]
    pf_g = (sum(wins_g) / abs(sum(losses_g))) if losses_g else (99.0 if wins_g else 0.0)

    exit_dist: Dict[str, int] = {}
    horizon_n = 0
    partial_n = 0
    for t in trades:
        r = str(t.get("exit_reason") or "unknown")
        exit_dist[r] = exit_dist.get(r, 0) + 1
        if r in ("horizon_exit", "horizon_end", "时间出场", "到期平仓"):
            horizon_n += 1
        if t.get("partial_taken"):
            partial_n += 1

    min_d = min(str(t["entry_date"])[:10] for t in trades)
    max_d = max(str(t["exit_date"])[:10] for t in trades)
    prices = load_price_series([t["code"] for t in trades], min_d, max_d)
    book = simulate_mtm_portfolio(trades, price_series_by_code=prices, max_positions=5, position_fraction=0.20)
    return {
        "group": label,
        "trades": n,
        "partial_count": partial_n,
        "net_win_rate_pct": round(len(wins_net) / n * 100.0, 2),
        "avg_gross_pnl_pct": round(sum(gross_list) / n * 100.0, 2),
        "avg_net_pnl_pct": round(sum(net_list) / n * 100.0, 2),
        "pf_gross": round(pf_g, 2),
        "pf_net": round(pf_net, 2),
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


def run_smc_3y_ab() -> List[Dict[str, Any]]:
    """基于 SMC 3 年全市场 113 笔信号，拉取百度云真实日线与 PIT 看跌 CHOCH，重放 4 组 A/B 出场。"""
    t0 = time.perf_counter()
    raw_sigs: List[Dict[str, Any]] = []
    with open(SMC_3Y_CSV, "r", encoding="utf-8-sig", errors="replace") as f:
        sample_line = f.readline()
        f.seek(0)
        delim = "\t" if sample_line.count("\t") >= sample_line.count(",") else ","
        reader = csv.reader(f, delimiter=delim)
        next(reader, None)
        for row in reader:
            if len(row) < 15:
                continue
            code = "".join(ch for ch in str(row[1]) if ch.isdigit()).zfill(6)
            try:
                ep = float(row[10])
                sc = float(row[4]) if row[4] else 75.0
            except ValueError:
                continue
            raw_sigs.append(
                {
                    "code": code,
                    "name": str(row[2]).strip(),
                    "signal_date": _norm_date(row[0]),
                    "entry_date": _norm_date(row[9]),
                    "entry_price_csv": ep,
                    "orig_reason": str(row[13]).strip(),
                    "orig_exit_price": float(row[12]),
                    "score": sc,
                }
            )

    # 预加载涉事标的的日线与复权因子
    codes = sorted({s["code"] for s in raw_sigs})
    min_sd = min(s["signal_date"] for s in raw_sigs)
    max_sd = max(s["signal_date"] for s in raw_sigs)
    future_end = (date.fromisoformat(max_sd) + timedelta(days=60)).isoformat()

    db = SessionLocal()
    try:
        loader = SMCDataLoader()
        by_code, _names, factors_map = loader.preload_chunk(
            db, codes=codes, start_date=min_sd, end_date=future_end, market_type="CN"
        )
        pit_choch, pit_covered = loader.preload_daily_bearish_choch_dates(
            db, codes=codes, start_date=min_sd, end_date=future_end, market_type="CN"
        )
    finally:
        db.close()

    # 为每笔信号准备局部前复权窗口和锚定价位（SL=-6%近似或由原止损反推，TP1=+6%，TP2=+12%或原TP2）
    prepared = []
    for s in raw_sigs:
        raw_bars = by_code.get(s["code"]) or []
        if not raw_bars:
            continue
        raw_dates = [str(b["date"])[:10] for b in raw_bars]
        if s["signal_date"] not in raw_dates:
            continue
        r_idx = raw_dates.index(s["signal_date"])
        if r_idx + 2 >= len(raw_bars):
            continue
        win_lo = max(0, r_idx - 26)
        win_hi = min(len(raw_bars), r_idx + 23)
        local_raw = raw_bars[win_lo:win_hi]
        asof_d = date.fromisoformat(str(local_raw[-1]["date"])[:10])
        qfq_bars, _ = loader.apply_qfq_asof(local_raw, factors_map.get(s["code"]), asof_d)
        idx = r_idx - win_lo
        entry_bar = qfq_bars[idx + 1]
        entry_px = float(entry_bar.get("open") or entry_bar.get("close") or 0.0)
        if entry_px <= 0:
            continue
        future = qfq_bars[idx + 2 :]
        closes_before = [float(b["close"]) for b in qfq_bars[max(0, idx - 24) : idx + 2]]
        # 用信号日前 10 根最低点构造结构止损（限幅 [3%, 10%]），TP1=entry+1.2R，TP2=entry+2.4R
        recent_low = min(float(b["low"]) for b in qfq_bars[max(0, idx - 10) : idx + 1] if b.get("low"))
        sl = max(entry_px * 0.90, min(entry_px * 0.97, recent_low * 0.995))
        risk = max(entry_px * 0.03, entry_px - sl)
        tp1 = entry_px + 1.2 * risk
        tp2 = entry_px + 2.4 * risk
        bear_dates = pit_choch.get(s["code"], set()) if s["code"] in pit_covered else set()
        prepared.append(
            {
                "code": s["code"],
                "name": s["name"],
                "entry_date": str(entry_bar["date"])[:10],
                "entry_price": entry_px,
                "future": future,
                "closes_before": closes_before,
                "sl": sl,
                "tp1": tp1,
                "tp2": tp2,
                "bear_dates": bear_dates,
                "score": s["score"],
            }
        )

    print(f"[P2-AB] SMC prepared={len(prepared)}/{len(raw_sigs)} in {time.perf_counter()-t0:.2f}s", flush=True)

    configs = [
        ("SMC-A0: Baseline(全仓无时间止损)", {"tp1_partial_exit_enabled": False, "time_stop_days": 0}),
        ("SMC-A1: P2 TP1分批平50%", {"tp1_partial_exit_enabled": True, "tp1_partial_ratio": 0.50, "time_stop_days": 0}),
        ("SMC-A2: P2 时间止损12日(<+2%)", {"tp1_partial_exit_enabled": False, "time_stop_days": 12, "time_stop_min_gain_pct": 0.02}),
        ("SMC-A3: P2 组合(TP1分批50%+时间止损12日)", {"tp1_partial_exit_enabled": True, "tp1_partial_ratio": 0.50, "time_stop_days": 12, "time_stop_min_gain_pct": 0.02}),
    ]
    out: List[Dict[str, Any]] = []
    for label, exit_ovr in configs:
        tg = time.perf_counter()
        trades = []
        for p in prepared:
            sim = smc_sim_exit(
                p["future"],
                entry_price=p["entry_price"],
                stop_loss=p["sl"],
                tp1=p["tp1"],
                tp2=p["tp2"],
                exit_mode="structure_exit",
                horizon_days=20,
                closes_before=p["closes_before"],
                bearish_choch_dates=p["bear_dates"],
                config={"exit": exit_ovr},
                code=p["code"],
                name=p["name"],
                cost=L1_COST,
                defer_on_limit_down=True,
            )
            if not sim.get("closed"):
                continue
            trades.append(
                {
                    "code": p["code"],
                    "entry_date": p["entry_date"],
                    "exit_date": sim["exit_date"],
                    "entry_price": p["entry_price"],
                    "exit_price": sim["exit_price"],
                    "exit_reason": sim["exit_reason"],
                    "gross_pnl_pct": float(sim["gross_return_pct"]) / 100.0,
                    "net_pnl_pct": float(sim["return_pct"]) / 100.0,
                    "partial_taken": bool(sim.get("partial_taken")),
                    "score": p["score"],
                }
            )
        out.append(summarize_group(label, trades, elapsed_sec=time.perf_counter() - tg))
    return out


def run_gms_pool_ab() -> List[Dict[str, Any]]:
    """对诚实基线同一 60 只股票池仅扫描 1 次 GMS 信号，然后重放 4 组 P2 出场参数。"""
    t0 = time.perf_counter()
    if os.path.exists(BASELINE_JSON):
        with open(BASELINE_JSON, "r", encoding="utf-8") as f:
            pool = json.load(f).get("pool") or []
    else:
        pool = []
    db = SessionLocal()
    try:
        dates = _get_trading_dates_cn(db, START_DATE, END_DATE)
        iface = GMSFrontendInterface(db)
        iface.set_selection_config(min_score=70, max_results=10000)

        signals = []
        block_until: Dict[str, str] = {}
        for td in dates:
            try:
                rows = iface.get_selection_results(date=td, stock_pool=pool, market="cn")
            except Exception:
                continue
            for r in sorted(rows, key=lambda x: str(x.get("code") or "")):
                if not (r.get("left_buy_signal") or r.get("right_buy_signal")):
                    continue
                code = str(r.get("code") or "").strip().zfill(6)
                if code in block_until and td <= block_until[code]:
                    continue
                entry_open = _get_entry_open_next_day_cn(db, code, td)
                future_bars = _get_future_ohlc_cn(db, code, td, 20)
                if not entry_open or entry_open <= 0 or not future_bars:
                    continue
                obs_end = _get_observation_window_end_cn(db, code, td, 20)
                block_until[code] = obs_end or td
                # 加载入场前 20 根历史 K 线计算严格无前视历史 ATR
                hist_rows = db.execute(
                    text(
                        """
                        SELECT date, high, low, close
                        FROM historical_quotes
                        WHERE code = :c AND CAST(date AS TEXT) <= :d
                        ORDER BY date DESC LIMIT 20
                        """
                    ),
                    {"c": code, "d": td},
                ).fetchall()
                prior_bars = [
                    {"date": str(hr[0])[:10], "high": float(hr[1]), "low": float(hr[2]), "close": float(hr[3])}
                    for hr in reversed(hist_rows)
                    if hr[1] is not None and hr[2] is not None and hr[3] is not None
                ]
                hist_atr = calc_historical_atr(prior_bars, period=14)
                signals.append(
                    {
                        "code": code,
                        "signal_date": td,
                        "entry_date": future_bars[0]["date"],
                        "entry_open": float(entry_open),
                        "future_bars": future_bars,
                        "hist_atr": hist_atr,
                        "score": float(r.get("score_total") or 70.0),
                    }
                )
    finally:
        db.close()

    print(f"[P2-AB] GMS scanned {len(signals)} signals in {time.perf_counter()-t0:.2f}s", flush=True)

    variants = [
        ("GMS-G0: Baseline(arm=0R, SL=6%)", dict(stop_loss_pct=0.06, trail_arm_r=0.0, use_atr_stop=False, trail_stop_mode="percent")),
        ("GMS-G1: P2 武装门槛+1R(SL=6%)", dict(stop_loss_pct=0.06, trail_arm_r=1.0, use_atr_stop=False, trail_stop_mode="percent")),
        ("GMS-G2: P2 武装门槛+1R(SL=8%)", dict(stop_loss_pct=0.08, trail_arm_r=1.0, use_atr_stop=False, trail_stop_mode="percent")),
        ("GMS-G3: P2 武装+1R + 历史ATR止损(k=2.2)", dict(stop_loss_pct=0.08, trail_arm_r=1.0, use_atr_stop=True, trail_stop_mode="atr")),
    ]
    out: List[Dict[str, Any]] = []
    for label, kw in variants:
        tg = time.perf_counter()
        trades = []
        for s in signals:
            sim = gms_sim_exit(
                entry_open=s["entry_open"],
                bars=s["future_bars"],
                target_pct=0.08,
                stop_loss_pct=kw["stop_loss_pct"],
                commission_bps=5.0,
                slippage_bps=5.0,
                stamp_duty_bps=5.0,
                atr_period=14,
                init_stop_atr_k=2.2,
                trail_stop_mode=kw["trail_stop_mode"],
                trail_atr_k=3.0,
                trail_pct=0.08,
                breakeven_trigger_r=1.0,
                profit_lock_trigger_r=2.0,
                profit_lock_r=0.5,
                partial_take_profit_r=2.0,
                partial_take_ratio=0.4,
                time_stop_bars=15,
                min_exit_bar=1,
                use_atr_stop=kw["use_atr_stop"],
                atr_value=s["hist_atr"],
                code=s["code"],
                defer_on_limit_down=True,
                trail_arm_r=kw["trail_arm_r"],
            )
            gross = (float(sim["exit_price"]) / s["entry_open"] - 1.0) if s["entry_open"] > 0 else 0.0
            trades.append(
                {
                    "code": s["code"],
                    "entry_date": s["entry_date"],
                    "exit_date": sim["exit_date"],
                    "entry_price": s["entry_open"],
                    "exit_price": sim["exit_price"],
                    "exit_reason": sim["exit_reason"],
                    "gross_pnl_pct": gross,
                    "net_pnl_pct": float(sim["pnl_pct"]),
                    "partial_taken": bool(sim.get("partial_take_profit_applied")),
                    "score": s["score"],
                }
            )
        out.append(summarize_group(label, trades, elapsed_sec=time.perf_counter() - tg))
    return out


def render_report(smc_res: List[Dict[str, Any]], gms_res: List[Dict[str, Any]]) -> str:
    def _tbl(rows: List[Dict[str, Any]]) -> List[str]:
        out = [
            "| 实验组 | 样本数 | 分批笔数 | 净胜率(%) | 均毛收益(%) | 均净收益(%) | PF(毛) | PF(净) | 到期占比(%) | MTM累计(%) | MTM最大回撤(%) | Sharpe | Calmar | 资金利用率(%) |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for r in rows:
            if r.get("trades", 0) == 0:
                out.append(f"| {r['group']} | 0 | - | - | - | - | - | - | - | - | - | - | - | - |")
                continue
            out.append(
                f"| {r['group']} | {r['trades']} | {r.get('partial_count', 0)} | {r['net_win_rate_pct']:.1f} | "
                f"{r['avg_gross_pnl_pct']:+.2f} | {r['avg_net_pnl_pct']:+.2f} | {r['pf_gross']:.2f} | {r['pf_net']:.2f} | "
                f"{r['horizon_share_pct']:.1f} | {r['mtm_total_return_pct']:+.2f} | {r['mtm_max_dd_pct']:.2f} | "
                f"{r['mtm_sharpe']:.2f} | {r['mtm_calmar']:.2f} | {r['mtm_avg_util_pct']:.1f} |"
            )
        return out

    lines = [
        "# 阶段三（P2）单变量 A/B 实证对比报告（SMC 3年全市场 & GMS 60池1年）",
        "",
        f"- **生成时间**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "- **L1 统一尺子**：双边佣金 5 bps + 双边滑点 5 bps + A 股卖出印花税 5 bps；分板一字跌停顺延；逐日盯市 MTM（5 槽 / 20% 仓）",
        "",
        "## 一、SMC 3 年全市场（113 笔信号）单变量 A/B 对比",
        "",
        *_tbl(smc_res),
        "",
        "### SMC 各组出场原因分布",
    ]
    for r in smc_res:
        dist = "、".join(f"`{k}`:{v}" for k, v in sorted((r.get("exit_reason_dist") or {}).items(), key=lambda x: -x[1]))
        lines.append(f"- **{r['group']}**：{dist}")

    lines.extend([
        "",
        "## 二、GMS 60 池 1 年单变量 A/B 对比",
        "",
        *_tbl(gms_res),
        "",
        "### GMS 各组出场原因分布",
    ])
    for r in gms_res:
        dist = "、".join(f"`{k}`:{v}" for k, v in sorted((r.get("exit_reason_dist") or {}).items(), key=lambda x: -x[1]))
        lines.append(f"- **{r['group']}**：{dist}")
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    print("[P2-AB] Starting SMC 3Y A/B ...", flush=True)
    smc_res = run_smc_3y_ab()
    print("[P2-AB] SMC 3Y A/B done. Starting GMS 60-pool A/B ...", flush=True)
    gms_res = run_gms_pool_ab()
    md = render_report(smc_res, gms_res)
    md_path = os.path.join(OUT_DIR, "p2_ab_report.md")
    json_path = os.path.join(OUT_DIR, "p2_ab_summary.json")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(md)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump({"smc_ab": smc_res, "gms_ab": gms_res}, f, ensure_ascii=False, indent=2)
    print(f"[P2-AB] Report written to {md_path}", flush=True)


if __name__ == "__main__":
    main()
