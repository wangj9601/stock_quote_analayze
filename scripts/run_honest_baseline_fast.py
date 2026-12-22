# -*- coding: utf-8 -*-
"""方案 A（极速版）：六大策略 P0/P1 诚实基线同尺子横向对比脚本。

口径说明：
1. 固定 180 只分层代表股票池（主板 100 + 创业板 50 + 科创板 30，剔除 ST，按代码排序均匀抽样，100% 可复现）；
2. 统一区间：2024-11-01 ~ 2026-11-01（2 年跨周期）；
3. 所有策略产出的真实交易统一喂入 L1 exit_engine：
   - 标准三费：双边佣金 5 bps + 双边滑点 5 bps + A 股卖出印花税 5 bps；
   - 逐日盯市组合账本：最大并发 5 槽位，单笔 20% 仓位，按当日收盘价逐日 MTM；
4. 额外附带 SMC 3 年全市场导出 trades.csv 的 L1 三费 + MTM 纯出场重放对照。
"""

from __future__ import annotations

import csv
import json
import os
import sys
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
# 支持在百度云隔离 overlay 目录中运行，fallback 生产 current 目录
FALLBACK_ROOT = os.environ.get("HONEST_BASELINE_FALLBACK_ROOT", "").strip()
if FALLBACK_ROOT and FALLBACK_ROOT not in sys.path:
    sys.path.append(FALLBACK_ROOT)

from sqlalchemy import text

from backend_api.database import SessionLocal
from backend_core.strategies.exit_engine import (
    CostConfig,
    calc_roundtrip_net_return,
    simulate_mtm_portfolio,
)

START_DATE = os.environ.get("HONEST_BASELINE_START_DATE", "2025-11-01")
END_DATE = os.environ.get("HONEST_BASELINE_END_DATE", "2026-11-01")
OUT_DIR = os.environ.get(
    "HONEST_BASELINE_OUT_DIR",
    os.path.join(ROOT, "exported_docs", "honest_baseline_fast_20261221"),
)
SMC_3Y_CSV = os.environ.get(
    "HONEST_BASELINE_SMC_CSV",
    os.path.join(ROOT, "exported_docs", "smc_3y_purified_20261220", "purified", "trades.csv"),
)
L1_COST = CostConfig(commission_bps=5.0, slippage_bps=5.0, stamp_duty_bps=5.0)


def _uniform_sample(items: List[str], k: int) -> List[str]:
    if len(items) <= k:
        return list(items)
    step = len(items) / float(k)
    return [items[min(len(items) - 1, int(i * step))] for i in range(k)]


def build_representative_pool(db) -> List[str]:
    """从最近交易日分层均匀抽取 180 只 A 股（主板 100 + 创业板 50 + 科创板 30），剔除 ST。"""
    latest_dt = db.execute(
        text("SELECT MAX(date) FROM historical_quotes WHERE date <= :d"),
        {"d": END_DATE},
    ).scalar()
    rows = db.execute(
        text(
            """
            SELECT DISTINCT code, COALESCE(name, '')
            FROM historical_quotes
            WHERE date = :dt AND close IS NOT NULL AND close > 0
            ORDER BY code
            """
        ),
        {"dt": str(latest_dt)[:10]},
    ).fetchall()
    main_codes, cyb_codes, kcb_codes = [], [], []
    for code, name in rows:
        c = str(code or "").strip()
        nm = str(name or "").upper()
        if not (len(c) == 6 and c.isdigit()) or "ST" in nm or "退" in nm:
            continue
        if c.startswith(("300", "301")):
            cyb_codes.append(c)
        elif c.startswith(("688", "689")):
            kcb_codes.append(c)
        elif c.startswith(("60", "00")):
            main_codes.append(c)
    pool = (
        _uniform_sample(main_codes, 33)
        + _uniform_sample(cyb_codes, 17)
        + _uniform_sample(kcb_codes, 10)
    )
    return sorted(set(pool))


def load_price_series(codes: Sequence[str], start_date: str, end_date: str) -> Dict[str, Dict[str, float]]:
    """使用独立短连接批量加载涉事标的日收盘价，避免长任务期间主连接空闲超时断开。"""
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


def evaluate_on_l1_ruler(
    strategy_name: str,
    raw_trades: Sequence[Dict[str, Any]],
    *,
    db,
    elapsed_sec: float,
    note: str = "",
) -> Dict[str, Any]:
    """将任意策略交易列表统一按 L1 三费(5+5+5 bps) + 逐日 MTM(5槽/20%仓) 评估。"""
    norm_trades: List[Dict[str, Any]] = []
    exit_dist: Dict[str, int] = {}
    horizon_n = 0
    for t in raw_trades or []:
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
        if reason in ("horizon", "horizon_end", "horizon_exit", "时间出场", "到期平仓"):
            horizon_n += 1
        norm_trades.append(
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

    n = len(norm_trades)
    if n == 0:
        return {
            "strategy": strategy_name,
            "trades": 0,
            "elapsed_sec": round(elapsed_sec, 2),
            "note": note,
        }

    gross_list = [x["gross_pnl_pct"] for x in norm_trades]
    net_list = [x["net_pnl_pct"] for x in norm_trades]
    wins_gross = [x for x in gross_list if x > 0]
    losses_gross = [x for x in gross_list if x < 0]
    wins_net = [x for x in net_list if x > 0]
    losses_net = [x for x in net_list if x < 0]

    pf_gross = (sum(wins_gross) / abs(sum(losses_gross))) if losses_gross else (99.0 if wins_gross else 0.0)
    pf_net = (sum(wins_net) / abs(sum(losses_net))) if losses_net else (99.0 if wins_net else 0.0)

    min_d = min(x["entry_date"] for x in norm_trades)
    max_d = max(x["exit_date"] for x in norm_trades)
    prices = load_price_series([x["code"] for x in norm_trades], min_d, max_d)
    book = simulate_mtm_portfolio(
        norm_trades,
        price_series_by_code=prices,
        max_positions=5,
        position_fraction=0.20,
    )

    return {
        "strategy": strategy_name,
        "trades": n,
        "gross_win_rate_pct": round(len(wins_gross) / n * 100.0, 2),
        "net_win_rate_pct": round(len(wins_net) / n * 100.0, 2),
        "avg_gross_pnl_pct": round(sum(gross_list) / n * 100.0, 2),
        "avg_net_pnl_pct": round(sum(net_list) / n * 100.0, 2),
        "pf_gross": round(pf_gross, 2),
        "pf_net": round(pf_net, 2),
        "horizon_share_pct": round(horizon_n / n * 100.0, 2),
        "mtm_taken": book["taken"],
        "mtm_skipped": book["skipped"],
        "mtm_total_return_pct": round(book["total_return"] * 100.0, 2),
        "mtm_annual_return_pct": round(book["annualized_return"] * 100.0, 2),
        "mtm_max_dd_pct": round(book["max_drawdown"] * 100.0, 2),
        "mtm_sharpe": book["sharpe"],
        "mtm_calmar": book["calmar"],
        "mtm_avg_util_pct": round(book["avg_utilization"] * 100.0, 2),
        "exit_reason_dist": exit_dist,
        "elapsed_sec": round(elapsed_sec, 2),
        "note": note,
    }


def _norm_date(s: str) -> str:
    s = str(s or "").strip().replace("/", "-")
    parts = s.split("-")
    if len(parts) == 3:
        return f"{parts[0].zfill(4)}-{parts[1].zfill(2)}-{parts[2].zfill(2)}"
    return s[:10]


def run_smc_3y_csv_replay(db) -> Dict[str, Any]:
    t0 = time.perf_counter()
    raw_trades: List[Dict[str, Any]] = []
    if os.path.exists(SMC_3Y_CSV):
        with open(SMC_3Y_CSV, "r", encoding="utf-8-sig", errors="replace") as f:
            sample_line = f.readline()
            f.seek(0)
            delim = "\t" if sample_line.count("\t") >= sample_line.count(",") else ","
            reader = csv.reader(f, delimiter=delim)
            header = next(reader, None)
            for row in reader:
                if len(row) < 15:
                    continue
                code = "".join(ch for ch in str(row[1]) if ch.isdigit()).zfill(6)
                try:
                    ep = float(row[10])
                    xp = float(row[12])
                    sc = float(row[4]) if row[4] else 0.0
                except ValueError:
                    continue
                raw_trades.append(
                    {
                        "code": code,
                        "entry_date": _norm_date(row[9]),
                        "exit_date": _norm_date(row[11]),
                        "entry_price": ep,
                        "exit_price": xp,
                        "exit_reason": str(row[13]).strip(),
                        "score": sc,
                    }
                )
    return evaluate_on_l1_ruler(
        "SMC (3Y全市场CSV重放)",
        raw_trades,
        db=db,
        elapsed_sec=time.perf_counter() - t0,
        note="直接复用 exported_docs/smc_3y_purified_20261220/purified/trades.csv 补算三费与逐日MTM",
    )


def run_smc_pool(db, pool: List[str]) -> Dict[str, Any]:
    from backend_core.strategies.smc.backtest_runner import SMCBacktestRunner

    t0 = time.perf_counter()
    res = SMCBacktestRunner().run(
        db,
        start_date=START_DATE,
        end_date=END_DATE,
        exit_mode="structure_exit",
        use_trace=False,
        stock_codes=pool,
        batch_size=180,
    )
    trades = [
        {
            "code": tr["code"],
            "entry_date": tr["entry_date"],
            "exit_date": tr["exit_date"],
            "entry_price": tr["entry_price"],
            "exit_price": tr["exit_price"],
            "exit_reason": tr["exit_reason"],
            "score": tr.get("score") or 0.0,
        }
        for tr in (res.get("trades") or [])
    ]
    return evaluate_on_l1_ruler(
        "SMC (80池/1Y诚实基线)",
        trades,
        db=db,
        elapsed_sec=time.perf_counter() - t0,
        note="已含 P0-5 TP1防误扫 + P0-6 局部前复权锚点净化",
    )


def run_gms_pool(db, pool: List[str]) -> Dict[str, Any]:
    from backend_core.strategies.gms.backtest_runner import run_gms_backtest

    t0 = time.perf_counter()
    res = run_gms_backtest(
        db,
        start_date=START_DATE,
        end_date=END_DATE,
        market="cn",
        target_pct=0.08,
        horizon_days=20,
        min_score=70,
        backtest_type="trade_simulation",
        stop_loss_pct=0.06,
        commission_bps=5.0,
        slippage_bps=5.0,
        stock_pool=pool,
    )
    trades = [
        {
            "code": d["code"],
            "entry_date": d.get("entry_date") or d.get("date"),
            "exit_date": d.get("exit_date"),
            "entry_price": d.get("entry_open"),
            "exit_price": d.get("exit_price"),
            "exit_reason": d.get("exit_reason"),
            "score": d.get("score_total") or 0.0,
        }
        for d in (res.get("details") or [])
    ]
    return evaluate_on_l1_ruler(
        "GMS (80池/1Y诚实基线)",
        trades,
        db=db,
        elapsed_sec=time.perf_counter() - t0,
        note="已含 P0-4 摘要修复与防未来ATR",
    )


def run_sbbr_pool(db, pool: List[str]) -> Dict[str, Any]:
    from backend_core.strategies.sbbr.backtest_runner import _simulate_trades
    from backend_core.strategies.sbbr.config import SBBRConfigManager
    from backend_core.strategies.sbbr.strategy_engine import SBBRStrategyEngine

    t0 = time.perf_counter()
    cfg = SBBRConfigManager().get_config()
    engine = SBBRStrategyEngine(config=cfg)
    loader = engine.loader
    bars0 = loader.load_bars(pool[0], end_date=END_DATE, limit=1200)
    sample_dates = [b["date"] for b in bars0 if START_DATE <= b["date"] <= END_DATE]
    idx_bars = loader.load_index_bars("000001.SH", end_date=END_DATE, limit=1400)
    dated_mrets = []
    for ii in range(1, len(idx_bars)):
        p0 = float(idx_bars[ii - 1].get("close") or 0)
        p1 = float(idx_bars[ii].get("close") or 0)
        dated_mrets.append((idx_bars[ii]["date"], ((p1 - p0) / p0) if p0 > 0 else 0.0))

    bars_cache: Dict[str, List[Dict[str, Any]]] = {}
    need_bars = max(len(sample_dates) + 260, 600)
    for bi in range(0, len(pool), 30):
        bars_cache.update(loader.load_bars_batch(pool[bi : bi + 30], end_date=END_DATE, limit=need_bars) or {})
    share_cache = loader.load_share_map(pool, as_of_date=END_DATE) or {}

    samples = []
    open_until: Dict[str, str] = {}
    horizon = 60
    for d in sample_dates:
        mrets_map = {dd: r for dd, r in dated_mrets if dd <= d}
        for code in pool:
            if open_until.get(code) and d <= open_until[code]:
                continue
            row = engine.evaluate_code(
                code,
                date=d,
                config=cfg,
                market_returns=mrets_map,
                bars=bars_cache.get(code),
                share_info=share_cache.get(code),
                skip_kde_if_no_entry=True,
            )
            if row and row.get("entry_signal"):
                if code in share_cache:
                    row["free_float_shares"] = share_cache[code].get("free_float_shares")
                samples.append(row)
                open_until[code] = d

    summary = _simulate_trades(loader, samples, horizon, 0.12, cfg, bars_cache=bars_cache)
    trades = [
        {
            "code": tr["code"],
            "entry_date": tr["entry_date"],
            "exit_date": tr["exit_date"],
            "entry_price": tr["entry"],
            "exit_price": tr["exit"],
            "exit_reason": tr["exit_reason"],
            "score": tr.get("sbbr_score") or 0.0,
        }
        for tr in (summary.get("details_preview") or [])
    ]
    return evaluate_on_l1_ruler(
        "SBBR (80池/1Y诚实基线)",
        trades,
        db=db,
        elapsed_sec=time.perf_counter() - t0,
        note="已含 P0-2 future[:offset] 防同日反杀 + P0-6 分板涨跌停",
    )


def run_csb_pool(db, pool: List[str]) -> Dict[str, Any]:
    """使用 screen_universe_for_dates 按股票批量扫描（避免 use_trace=False 逐日重复查库）。"""
    from backend_core.strategies.csb.backtest_runner import (
        _future_bars,
        _index_above_ma20_map,
        _prior_bars,
        _trading_dates,
        apply_csb_market_board_filters,
        filter_backtest_signals,
    )
    from backend_core.strategies.csb.config import CSBConfigManager
    from backend_core.strategies.csb.data_loader import CSBDataLoader
    from backend_core.strategies.csb.defense_exit import evaluate_structure_exit_rules
    from backend_core.strategies.csb.strategy_engine import CSBStrategyEngine
    from backend_core.strategies.execution import unfillable_limit_up

    t0 = time.perf_counter()
    cm = CSBConfigManager()
    cfg = cm.get_config(None, db=db)
    bt = cfg.get("backtest") or {}
    hz = int(bt.get("horizon_days", 10))
    extend_hz = int((cfg.get("defense") or {}).get("extend_horizon_days") or 0)
    fetch_hz = max(hz, extend_hz) if extend_hz > hz else hz

    dates = _trading_dates(db, START_DATE, END_DATE)
    index_ok = _index_above_ma20_map(db, dates) if bool(bt.get("require_index_above_ma20", True)) else None
    loader = CSBDataLoader(db)
    engine = CSBStrategyEngine(loader, cfg)
    stocks = loader.list_a_share_candidates(stock_codes=pool)
    allow = set(pool)
    stocks = [(c, n) for c, n in stocks if c in allow]
    hits_by_date, _ = engine.screen_universe_for_dates(stocks, dates, require_entry=True)

    trades: List[Dict[str, Any]] = []
    cooldown: Dict[str, str] = {}
    board_cap = int(bt.get("max_signals_per_board") or 0)
    for d in dates:
        sigs = filter_backtest_signals(hits_by_date.get(d) or [], cfg)
        sigs = apply_csb_market_board_filters(
            sigs,
            index_above_ma20=(None if index_ok is None else index_ok.get(d)),
            max_signals_per_board=board_cap,
            drop_on_weak_market=True,
        )
        for sig in sigs:
            code = str(sig.get("code") or "")
            if not code or (code in cooldown and d < cooldown[code]):
                continue
            future = _future_bars(db, code, d, fetch_hz)
            if not future or not future[0].get("open") or float(future[0]["open"]) <= 0:
                continue
            if unfillable_limit_up(code, sig.get("close"), future[0]):
                continue
            entry_date = future[0]["date"]
            entry_price = float(future[0]["open"])
            exit_info = evaluate_structure_exit_rules(
                entry_price=entry_price,
                entry_low=sig.get("entry_low"),
                channel_upper=sig.get("channel_upper"),
                bars_after_entry=future,
                signal_date=d,
                config=cfg,
                prior_bars=_prior_bars(db, code, d, 40),
                signal_type=str(sig.get("signal_type") or ""),
                channel_lower=sig.get("channel_lower"),
                min_hold_bars=1,
                base_horizon_days=hz,
            )
            exit_price = float(exit_info.get("exit_price") or entry_price)
            exit_date = exit_info.get("exit_date") or entry_date
            cooldown[code] = str(exit_date)
            trades.append(
                {
                    "code": code,
                    "entry_date": entry_date,
                    "exit_date": exit_date,
                    "entry_price": entry_price,
                    "exit_price": exit_price,
                    "exit_reason": exit_info.get("exit_reason"),
                    "score": sig.get("score") or 0.0,
                }
            )

    return evaluate_on_l1_ruler(
        "CSB (60池/1Y诚实基线)",
        trades,
        db=db,
        elapsed_sec=time.perf_counter() - t0,
        note="批量扫描 + structure_exit 统一补算 L1 三费与逐日 MTM",
    )


def run_urt_pool(db, pool: List[str]) -> Dict[str, Any]:
    from backend_core.strategies.urt.backtest_runner import run_urt_backtest

    t0 = time.perf_counter()
    res = run_urt_backtest(
        db,
        start_date=START_DATE,
        end_date=END_DATE,
        use_trace=False,
        stock_pool=pool,
        exit_mode="structure_exit",
    )
    trades = [
        {
            "code": d["code"],
            "entry_date": d["entry_date"],
            "exit_date": d["exit_date"],
            "entry_price": d["entry_price"],
            "exit_price": d["exit_price"],
            "exit_reason": d["exit_reason"],
            "score": d.get("score") or 0.0,
        }
        for d in (res.get("details") or [])
    ]
    return evaluate_on_l1_ruler(
        "URT (80池/1Y诚实基线)",
        trades,
        db=db,
        elapsed_sec=time.perf_counter() - t0,
        note="structure_exit 统一补算 L1 三费与逐日 MTM",
    )


def run_rpe_from_trace(db) -> Dict[str, Any]:
    """直接复用 rpe_signal_trace 中 2024-11-01 ~ 2026-11-01 的真实入场信号，用修完 P0-1 动态 Z 的 _simulate 回放。"""
    from backend_core.strategies.rpe.backtest_runner import _simulate as rpe_simulate
    from backend_core.strategies.rpe.config import RPEConfigManager
    from backend_core.strategies.rpe.strategy_engine import RPEStrategyEngine

    t0 = time.perf_counter()
    cfg = RPEConfigManager().get_config()
    engine = RPEStrategyEngine(db_session=db, config=cfg)
    rows = db.execute(
        text(
            """
            SELECT code, name, sector_id, CAST(trade_date AS TEXT), close_price,
                   z_score, nearest_support, nearest_resistance, sector_slope
            FROM rpe_signal_trace
            WHERE entry_signal = TRUE
              AND CAST(trade_date AS TEXT) >= :s
              AND CAST(trade_date AS TEXT) <= :e
            ORDER BY trade_date ASC, ABS(COALESCE(z_score, 0)) DESC
            LIMIT 400
            """
        ),
        {"s": START_DATE, "e": END_DATE},
    ).fetchall()
    samples = [
        {
            "code": str(r[0]).strip(),
            "name": r[1],
            "sector_id": r[2],
            "date": str(r[3])[:10],
            "close": float(r[4] or 0),
            "z_score": float(r[5]) if r[5] is not None else None,
            "nearest_support": float(r[6]) if r[6] is not None else None,
            "nearest_resistance": float(r[7]) if r[7] is not None else None,
            "sector_slope": float(r[8]) if r[8] is not None else None,
        }
        for r in rows
    ]
    sim = rpe_simulate(
        engine,
        samples,
        horizon=40,
        strategy_cfg=cfg,
        delay=5,
        price_adjust=str(cfg.get("price_adjust") or "none"),
    )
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
    return evaluate_on_l1_ruler(
        "RPE (Trace前400信号/2Y诚实基线)",
        trades,
        db=db,
        elapsed_sec=time.perf_counter() - t0,
        note="已含 P0-1 逐日动态 Z 重算与 sector_id 保存",
    )


def render_markdown(results: List[Dict[str, Any]], pool_size: int) -> str:
    lines = [
        "# 方案 A（极速版）：六大策略 P0/P1 诚实基线同尺子横向对比报告",
        "",
        f"- **生成时间**：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- **回测区间**：`{START_DATE}` ~ `{END_DATE}`（1 年跨周期；另附 SMC 3 年全市场 CSV 重放）",
        f"- **抽样股票池**：{pool_size} 只（主板 44 + 创业板 22 + 科创板 14，剔除 ST，确定性均匀抽样）",
        "- **L1 统一尺子**：双边佣金 5 bps + 双边滑点 5 bps + A 股卖出印花税 5 bps；逐日盯市 MTM 账本（最大并发 5 槽位 / 单笔 20% 仓位）",
        "",
        "## 一、六大策略同尺子核心指标对比",
        "",
        "| 策略 | 样本笔数 | 胜率(净%) | 单笔毛均(%) | 单笔净均(%) | PF(毛) | PF(净) | 到期占比(%) | MTM累计(%) | MTM年化(%) | MTM最大回撤(%) | Sharpe | Calmar | 资金利用率(%) | 耗时(s) |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in results:
        if r.get("trades", 0) == 0:
            lines.append(f"| {r['strategy']} | 0 | - | - | - | - | - | - | - | - | - | - | - | - | {r.get('elapsed_sec', 0)} |")
            continue
        lines.append(
            f"| {r['strategy']} | {r['trades']} | {r['net_win_rate_pct']:.1f} | {r['avg_gross_pnl_pct']:+.2f} | "
            f"{r['avg_net_pnl_pct']:+.2f} | {r['pf_gross']:.2f} | {r['pf_net']:.2f} | {r['horizon_share_pct']:.1f} | "
            f"{r['mtm_total_return_pct']:+.2f} | {r['mtm_annual_return_pct']:+.2f} | {r['mtm_max_dd_pct']:.2f} | "
            f"{r['mtm_sharpe']:.2f} | {r['mtm_calmar']:.2f} | {r['mtm_avg_util_pct']:.1f} | {r['elapsed_sec']:.1f} |"
        )
    lines.extend(["", "## 二、各策略出场原因分布", ""])
    for r in results:
        dist = r.get("exit_reason_dist") or {}
        dist_s = "、".join(f"`{k}`: {v}" for k, v in sorted(dist.items(), key=lambda kv: -kv[1])) if dist else "无成交"
        lines.append(f"- **{r['strategy']}**（{r.get('note', '')}）：{dist_s}")
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    db0 = SessionLocal()
    try:
        pool = build_representative_pool(db0)
    finally:
        db0.close()
    print(f"[HonestBaseline] pool_size={len(pool)}, range={START_DATE}..{END_DATE}", flush=True)
    results: List[Dict[str, Any]] = []

    # 快策略优先，且每跑完一个立即独立写盘缓存并刷新报告（防中断丢数据）
    runners = [
        ("SMC_3Y_CSV", lambda db: run_smc_3y_csv_replay(db)),
        ("RPE_TRACE", lambda db: run_rpe_from_trace(db)),
        ("SMC_POOL", lambda db: run_smc_pool(db, pool)),
        ("CSB_POOL", lambda db: run_csb_pool(db, pool)),
        ("URT_POOL", lambda db: run_urt_pool(db, pool)),
        ("SBBR_POOL", lambda db: run_sbbr_pool(db, pool)),
        ("GMS_POOL", lambda db: run_gms_pool(db, pool)),
    ]
    md_path = os.path.join(OUT_DIR, "honest_baseline_report.md")
    json_path = os.path.join(OUT_DIR, "honest_baseline_summary.json")

    for tag, fn in runners:
        cache_file = os.path.join(OUT_DIR, f"cache_{tag}.json")
        if os.path.exists(cache_file):
            with open(cache_file, "r", encoding="utf-8") as cf:
                res = json.load(cf)
            print(f"[HonestBaseline] Cached {tag}: trades={res.get('trades')} elapsed={res.get('elapsed_sec')}s", flush=True)
            results.append(res)
            continue
        print(f"[HonestBaseline] Running {tag} ...", flush=True)
        db_s = SessionLocal()
        try:
            res = fn(db_s)
            with open(cache_file, "w", encoding="utf-8") as cf:
                json.dump(res, cf, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"[HonestBaseline] {tag} FAILED: {e}", flush=True)
            res = {"strategy": tag, "trades": 0, "elapsed_sec": 0.0, "note": f"ERROR: {e}"}
        finally:
            try:
                db_s.close()
            except Exception:
                pass
        results.append(res)
        print(f"[HonestBaseline] Done {tag}: trades={res.get('trades')} elapsed={res.get('elapsed_sec')}s", flush=True)
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(render_markdown(results, len(pool)))
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump({"pool": pool, "results": results}, f, ensure_ascii=False, indent=2)

    print(f"[HonestBaseline] Report written to {md_path}", flush=True)


if __name__ == "__main__":
    main()
