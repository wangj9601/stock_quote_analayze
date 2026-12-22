# -*- coding: utf-8 -*-
"""GMS 专项单变量 A/B：盘中触价止损 vs 收盘确认止损 + 大盘上证 MA20 闸门（L1 三费 + 逐日 MTM）。"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime
from typing import Any, Dict, List, Set

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from sqlalchemy import text

from backend_api.database import SessionLocal
from backend_core.strategies.exit_engine.primitives import calc_historical_atr
from backend_core.strategies.gms.backtest_runner import (
    _get_entry_open_next_day_cn,
    _get_future_ohlc_cn,
    _get_observation_window_end_cn,
    _get_trading_dates_cn,
    _simulate_trade_exit as gms_sim_exit,
)
from backend_core.strategies.gms.frontend_interface import GMSFrontendInterface
from scripts.run_p2_ab_experiments import BASELINE_JSON, END_DATE, START_DATE, summarize_group

OUT_DIR = os.path.join(ROOT, "exported_docs", "gms_trigger_ab_20261222")


def load_index_above_ma20_dates(db, start_date: str, end_date: str) -> Set[str]:
    """加载上证指数收盘 >= MA20 的交易日集合（严格使用当日及历史收盘，无前视）。"""
    rows = db.execute(
        text(
            """
            SELECT CAST(trade_date AS TEXT) AS d, close
            FROM index_historical_quotes
            WHERE ts_code = '000001.SH'
              AND CAST(trade_date AS TEXT) >= '2025-08-01'
              AND CAST(trade_date AS TEXT) <= :e
              AND close IS NOT NULL
            ORDER BY CAST(trade_date AS TEXT) ASC
            """
        ),
        {"e": end_date},
    ).fetchall()
    closes = [(str(r[0])[:10], float(r[1])) for r in rows]
    ok_dates: Set[str] = set()
    for i, (d, c) in enumerate(closes):
        if i < 19 or d < start_date:
            continue
        ma20 = sum(x[1] for x in closes[i - 19 : i + 1]) / 20.0
        if c >= ma20:
            ok_dates.add(d)
    return ok_dates


def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    t0 = time.perf_counter()
    with open(BASELINE_JSON, "r", encoding="utf-8") as f:
        pool = json.load(f).get("pool") or []

    db = SessionLocal()
    try:
        dates = _get_trading_dates_cn(db, START_DATE, END_DATE)
        idx_ok_dates = load_index_above_ma20_dates(db, START_DATE, END_DATE)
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
                signals.append(
                    {
                        "code": code,
                        "signal_date": td,
                        "entry_date": future_bars[0]["date"],
                        "entry_open": float(entry_open),
                        "future_bars": future_bars,
                        "hist_atr": calc_historical_atr(prior_bars, period=14),
                        "score": float(r.get("score_total") or 70.0),
                        "idx_ok": td in idx_ok_dates,
                    }
                )
    finally:
        db.close()

    print(f"[GMS-AB] Scanned {len(signals)} signals (idx_ok={sum(1 for s in signals if s['idx_ok'])}) in {time.perf_counter()-t0:.1f}s", flush=True)

    variants = [
        ("G0: Baseline(盘中触价, arm=0R, SL=6%)", dict(stop_trigger="intraday", trail_arm_r=0.0, stop_loss_pct=0.06, use_atr=False, idx_gate=False)),
        ("G1: 盘中触价 + 武装1R + 历史ATR", dict(stop_trigger="intraday", trail_arm_r=1.0, stop_loss_pct=0.08, use_atr=True, idx_gate=False)),
        ("G2: 收盘确认止损 + 武装1R(SL=6%)", dict(stop_trigger="close", trail_arm_r=1.0, stop_loss_pct=0.06, use_atr=False, idx_gate=False)),
        ("G3: 收盘确认止损 + 武装1R + 历史ATR", dict(stop_trigger="close", trail_arm_r=1.0, stop_loss_pct=0.08, use_atr=True, idx_gate=False)),
        ("G4: 收盘确认止损 + 武装1R + 历史ATR + 大盘MA20闸门", dict(stop_trigger="close", trail_arm_r=1.0, stop_loss_pct=0.08, use_atr=True, idx_gate=True)),
    ]

    results = []
    for label, kw in variants:
        tg = time.perf_counter()
        trades = []
        for s in signals:
            if kw["idx_gate"] and not s["idx_ok"]:
                continue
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
                trail_stop_mode="atr" if kw["use_atr"] else "percent",
                trail_atr_k=3.0,
                trail_pct=0.08,
                breakeven_trigger_r=1.0,
                profit_lock_trigger_r=2.0,
                profit_lock_r=0.5,
                partial_take_profit_r=2.0,
                partial_take_ratio=0.4,
                time_stop_bars=15,
                min_exit_bar=1,
                use_atr_stop=kw["use_atr"],
                atr_value=s["hist_atr"],
                code=s["code"],
                defer_on_limit_down=True,
                trail_arm_r=kw["trail_arm_r"],
                stop_trigger=kw["stop_trigger"],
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
        results.append(summarize_group(label, trades, elapsed_sec=time.perf_counter() - tg))

    lines = [
        "# GMS 专项 A/B：盘中触价 vs 收盘确认止损 + 大盘 MA20 闸门",
        "",
        f"- **生成时间**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "- **L1 统一尺子**：双边佣金 5 bps + 双边滑点 5 bps + A 股卖出印花税 5 bps；分板一字跌停顺延；逐日盯市 MTM（5 槽 / 20% 仓）",
        "",
        "| 实验组 | 样本数 | 净胜率(%) | 均毛收益(%) | 均净收益(%) | PF(毛) | PF(净) | MTM累计(%) | MTM最大回撤(%) | Sharpe | Calmar | 止损笔数 |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in results:
        if r.get("trades", 0) == 0:
            continue
        stops = (r.get("exit_reason_dist") or {}).get("止损", 0)
        lines.append(
            f"| {r['group']} | {r['trades']} | {r['net_win_rate_pct']:.1f} | {r['avg_gross_pnl_pct']:+.2f} | "
            f"{r['avg_net_pnl_pct']:+.2f} | {r['pf_gross']:.2f} | {r['pf_net']:.2f} | {r['mtm_total_return_pct']:+.2f} | "
            f"{r['mtm_max_dd_pct']:.2f} | {r['mtm_sharpe']:.2f} | {r['mtm_calmar']:.2f} | {stops} |"
        )
    lines.append("")
    md_path = os.path.join(OUT_DIR, "gms_trigger_ab_report.md")
    json_path = os.path.join(OUT_DIR, "gms_trigger_ab_summary.json")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"[GMS-AB] Report written to {md_path}", flush=True)


if __name__ == "__main__":
    main()
