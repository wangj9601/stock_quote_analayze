"""RPE 回测：命中率 + 结构破位交易模拟（信号日对齐 / 费用 / T+1 / 组合净值）。"""

from __future__ import annotations

import logging
import math
import threading
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from .backtest_storage import RPEBacktestStorage
from .config import RPEConfigManager
from .filters import structure_break
from .listed_board import resolve_limit_pct
from .strategy_engine import RPEStrategyEngine
from .trade_structure_plan import evaluate_exit_hints
from .zscore import relative_ratio_series, rolling_zscore

logger = logging.getLogger(__name__)


def _add_calendar_days(date_s: str, days: int) -> str:
    d = datetime.strptime(str(date_s)[:10], "%Y-%m-%d")
    return (d + timedelta(days=int(days))).strftime("%Y-%m-%d")


def _coverage_end(signal_date: str, horizon: int, delay: int) -> str:
    return _add_calendar_days(signal_date, int(horizon) * 3 + int(delay) * 3 + 40)


def _cost_rates(cfg: Dict[str, Any]) -> Tuple[float, float, float]:
    bt = cfg.get("backtest") or {}
    commission = float(bt.get("commission_bps", 5.0) or 0.0) / 10000.0
    slippage = float(bt.get("slippage_bps", 5.0) or 0.0) / 10000.0
    stamp = float(bt.get("stamp_duty_bps", 5.0) or 0.0) / 10000.0
    return commission, slippage, stamp


def _load_signal_window(
    engine,
    code: str,
    signal_date: str,
    *,
    horizon: int,
    delay: int,
    price_adjust: str,
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    coverage = _coverage_end(signal_date, horizon, delay)
    # 不截断 limit：coverage 距信号日可能超过 horizon+80 根，必须让信号日落在序列中
    bars = engine.loader.load_bars(
        code,
        end_date=coverage,
        limit=None,
        adjust=price_adjust,
    )
    dates = [b["date"] for b in bars]
    if signal_date not in dates:
        return bars, "signal_date_missing"
    return bars, None


def _is_one_word_limit(bar: Dict[str, Any], prev_close: float, limit_pct: float, *, up: bool) -> bool:
    try:
        o = float(bar.get("open") or 0)
        h = float(bar.get("high") or 0)
        l = float(bar.get("low") or 0)
        c = float(bar.get("close") or 0)
    except (TypeError, ValueError):
        return False
    if prev_close <= 0 or o <= 0:
        return False
    if abs(h - l) > 1e-8 or abs(h - o) > 1e-8:
        return False
    if up:
        return o >= prev_close * (1.0 + float(limit_pct)) - 1e-8
    return o <= prev_close * (1.0 - float(limit_pct)) + 1e-8


def _scan_kind(engine, strategy_cfg, config) -> str:
    raw = (
        config.get("board_kind")
        or (strategy_cfg.get("scan") or {}).get("board_kind")
        or "concept"
    )
    kind = str(raw).strip().lower()
    return kind if kind in ("industry", "concept", "index") else "concept"


def run_rpe_backtest(task_id: str, config: Dict[str, Any]) -> Dict[str, Any]:
    storage = RPEBacktestStorage()
    storage.update_task(
        task_id, status="running", started_at=datetime.now(), progress=1, message="running"
    )
    try:
        cm = RPEConfigManager()
        strategy_cfg = cm.get_config(config.get("strategy_config_id"))
        engine = RPEStrategyEngine(config=strategy_cfg)
        start = str(config.get("start_date"))
        end = str(config.get("end_date"))
        bt_cfg = strategy_cfg.get("backtest") or {}
        horizon = int(config.get("horizon_days") or bt_cfg.get("horizon_days", 40))
        target = float(
            config.get("target_relative_pct") or bt_cfg.get("target_relative_pct", 0.08)
        )
        bt_type = str(config.get("backtest_type") or "signal_hit_rate")
        board_code = config.get("board_code")
        max_boards_raw = config.get("max_boards")
        if max_boards_raw in (None, "", 0, "0"):
            max_boards = None
        else:
            max_boards = int(max_boards_raw)
        date_step = max(1, int(config.get("date_step") or bt_cfg.get("date_step") or 1))
        delay = int(bt_cfg.get("max_exit_delay_days", 5) or 5)
        kind = _scan_kind(engine, strategy_cfg, config)
        price_adjust = str(strategy_cfg.get("price_adjust") or "none")
        benchmark_mode = str(strategy_cfg.get("benchmark_mode") or "vwap_legacy")

        boards = engine.loader.list_boards(kind, limit=max_boards)
        if board_code:
            boards = [b for b in boards if b["board_code"] == board_code] or [
                {"board_code": board_code, "board_name": board_code}
            ]
        if not boards:
            raise ValueError("no boards")
        filt = getattr(engine.loader, "filter_boards_by_member_cap", None)
        if callable(filt):
            filtered = filt(boards, kind, strategy_cfg.get("scan") or {})
            if isinstance(filtered, list):
                boards = filtered

        sample_code = None
        members0 = engine.loader.load_board_members(
            boards[0]["board_code"], board_kind=kind
        )
        if members0:
            sample_code = members0[0]["code"]
        bars0 = engine.loader.load_bars(
            sample_code or "000001",
            end_date=end,
            limit=horizon + 200,
            adjust=price_adjust,
        )
        sample_dates = [b["date"] for b in bars0 if start <= b["date"] <= end]

        samples: List[Dict] = []
        for di, d in enumerate(sample_dates[::date_step]):
            scan_boards = boards if max_boards is None else boards[:max_boards]
            for b in scan_boards:
                rows = engine.screen_board(
                    b["board_code"],
                    b.get("board_name") or b["board_code"],
                    date=d,
                    config=strategy_cfg,
                    entry_only=True,
                    board_kind=kind,
                    price_adjust=price_adjust,
                )
                samples.extend(rows)
            if di % 3 == 0:
                storage.update_task(
                    task_id,
                    progress=min(10 + int(50 * di / max(1, len(sample_dates[::date_step]))), 60),
                    message=f"signals={len(samples)}",
                )

        meta = {
            "board_kind": kind,
            "price_adjust": price_adjust,
            "benchmark_mode": benchmark_mode,
            "date_step": date_step,
            "max_boards": max_boards,
            "horizon_days": horizon,
        }
        if bt_type == "trade_simulation":
            summary = _simulate(
                engine,
                samples,
                horizon,
                strategy_cfg=strategy_cfg,
                delay=delay,
                price_adjust=price_adjust,
            )
        else:
            summary = _hit_rate(
                engine,
                samples,
                horizon,
                target,
                delay=delay,
                price_adjust=price_adjust,
            )
        summary.update(meta)

        storage.update_task(
            task_id,
            status="completed",
            progress=100,
            message="done",
            summary=summary,
            completed_at=datetime.now(),
        )
        return summary
    except Exception as e:
        logger.exception("RPE backtest failed: %s", e)
        storage.update_task(
            task_id, status="failed", error=str(e), message="failed", completed_at=datetime.now()
        )
        raise


def _hit_rate(engine, samples, horizon, target, *, delay=5, price_adjust="none") -> Dict[str, Any]:
    hit = 0
    skipped = 0
    details = []
    for s in samples:
        signal_date = str(s.get("date") or "")[:10]
        bars, err = _load_signal_window(
            engine,
            s["code"],
            signal_date,
            horizon=horizon,
            delay=delay,
            price_adjust=price_adjust,
        )
        if err:
            skipped += 1
            details.append(
                {
                    "code": s["code"],
                    "date": signal_date,
                    "ok": False,
                    "skip_reason": err,
                }
            )
            continue
        dates = [b["date"] for b in bars]
        i = dates.index(signal_date)
        future = bars[i + 1 : i + 1 + horizon]
        entry = float(s.get("close") or 0)
        if entry <= 0 or not future:
            skipped += 1
            details.append(
                {
                    "code": s["code"],
                    "date": signal_date,
                    "ok": False,
                    "skip_reason": "no_future",
                }
            )
            continue
        support = s.get("nearest_support")
        target_px = entry * (1 + target)
        t_hit = None
        t_break = None
        for fi, b in enumerate(future, start=1):
            if t_hit is None and float(b.get("high") or 0) >= target_px:
                t_hit = fi
            if t_break is None and structure_break(b["close"], support):
                t_break = fi
        ok = t_hit is not None and (t_break is None or t_hit < t_break)
        if ok:
            hit += 1
        details.append(
            {
                "code": s["code"],
                "date": signal_date,
                "hit_target": t_hit is not None,
                "structure_break": t_break is not None,
                "t_hit": t_hit,
                "t_break": t_break,
                "ok": ok,
            }
        )
    scored = [d for d in details if not d.get("skip_reason")]
    total = len(scored)
    return {
        "summary_schema_version": 2,
        "backtest_type": "signal_hit_rate",
        "total_samples": total,
        "skipped": skipped,
        "hit_count": hit,
        "hit_rate": (hit / total) if total else 0.0,
        "details_preview": details[:50],
    }


def _rank_key(sample: Dict[str, Any], rule: str):
    if rule == "rank":
        detail = sample.get("detail") or {}
        score = detail.get("rpe_rank_score")
        if score is None:
            score = sample.get("rpe_rank_score") or 0.0
        return (
            float(score),
            abs(float(sample.get("z_score") or 0)),
        )
    return (abs(float(sample.get("z_score") or 0)),)


def _simulate(
    engine,
    samples,
    horizon,
    *,
    strategy_cfg: Dict[str, Any],
    delay: int,
    price_adjust: str,
) -> Dict[str, Any]:
    commission, slippage, stamp = _cost_rates(strategy_cfg)
    bt_cfg = strategy_cfg.get("backtest") or {}
    max_pos = max(1, int(bt_cfg.get("max_positions", 10) or 10))
    dedupe_rule = str((strategy_cfg.get("scan") or {}).get("dedupe_rule") or "abs_z")
    exit_rules = strategy_cfg.get("exit_rules") or {}

    prepared: List[Dict[str, Any]] = []
    skipped = 0
    skip_reasons: Dict[str, int] = {}
    for s in samples:
        signal_date = str(s.get("date") or "")[:10]
        bars, err = _load_signal_window(
            engine,
            s["code"],
            signal_date,
            horizon=horizon,
            delay=delay,
            price_adjust=price_adjust,
        )
        if err:
            skipped += 1
            skip_reasons[err] = skip_reasons.get(err, 0) + 1
            continue
        dates = [b["date"] for b in bars]
        i = dates.index(signal_date)
        if i + 1 >= len(bars):
            skipped += 1
            skip_reasons["no_next_bar"] = skip_reasons.get("no_next_bar", 0) + 1
            continue
        prepared.append({"sample": s, "bars": bars, "idx": i, "signal_date": signal_date})

    # 交易日轴：用样本信号日并集不够，改为所有未来 bar 日期
    all_dates = sorted(
        {b["date"] for p in prepared for b in p["bars"] if b["date"] >= p["signal_date"]}
    )
    by_entry_date: Dict[str, List[Dict[str, Any]]] = {}
    for p in prepared:
        entry_bar = p["bars"][p["idx"] + 1]
        by_entry_date.setdefault(entry_bar["date"], []).append(p)

    # 为每个涉及到的板块预计算/缓存基准序列，用于持仓期间逐日动态重算 Z-score（修复静态 z_score 导致 z_reversion_exit 永不触发）
    z_window = max(5, int(strategy_cfg.get("z_window", 40) or 40))
    board_kind = str((strategy_cfg.get("scan") or {}).get("board_kind") or "concept").strip().lower()
    bench_cache: Dict[str, Optional[List[Dict[str, float]]]] = {}
    max_sim_date = all_dates[-1] if all_dates else None

    def _get_sector_benchmark(sector_id: Optional[str]) -> Optional[List[Dict[str, float]]]:
        if not sector_id:
            return None
        sid = str(sector_id)
        if sid in bench_cache:
            return bench_cache[sid]
        bm: Optional[List[Dict[str, float]]] = None
        try:
            db = getattr(getattr(engine, "loader", None), "_db", None)
            if db is not None and board_kind in ("industry", "concept"):
                from backend_core.board_metrics.sector_slope_store import load_board_index_closes
                from .sector_benchmark import index_closes_to_benchmark

                closes_idx = load_board_index_closes(
                    db,
                    sid,
                    board_kind=board_kind,
                    end_date=max_sim_date,
                    lookback=max(len(all_dates) + z_window + 60, 400),
                )
                if closes_idx and len(closes_idx) >= z_window:
                    bm = index_closes_to_benchmark(closes_idx)
        except Exception:
            bm = None
        bench_cache[sid] = bm
        return bm

    def _build_z_by_date(sample: Dict[str, Any], bars: List[Dict[str, Any]]) -> Dict[str, float]:
        if isinstance(sample.get("z_by_date"), dict) and sample["z_by_date"]:
            return {str(k)[:10]: float(v) for k, v in sample["z_by_date"].items() if v is not None}
        sid = sample.get("sector_id") or sample.get("board_code")
        bm = _get_sector_benchmark(sid)
        if not bm:
            return {}
        stock_closes = {
            str(b["date"])[:10]: float(b["close"])
            for b in bars
            if b.get("date") and b.get("close") is not None and float(b["close"]) > 0
        }
        rel = relative_ratio_series(stock_closes, bm)
        if len(rel) < z_window:
            return {}
        zs = rolling_zscore([r["ratio"] for r in rel], z_window)
        return {
            str(rel[idx]["date"])[:10]: float(zv)
            for idx, zv in enumerate(zs)
            if zv is not None
        }

    cash = 1.0
    equity_curve = []
    util_curve = []
    open_pos: List[Dict[str, Any]] = []
    trades: List[Dict[str, Any]] = []
    hard_only_trades: List[Dict[str, Any]] = []
    wins = 0
    blocked = 0

    def _mtm() -> float:
        val = cash
        for pos in open_pos:
            val += pos["shares"] * pos["last_px"]
        return val

    for d in all_dates:
        # 先处理离场
        still = []
        for pos in open_pos:
            bar = pos["bars_by_date"].get(d)
            if bar is None:
                still.append(pos)
                continue
            pos["last_px"] = float(bar.get("close") or pos["last_px"])
            pos["hold_days"] += 1
            if pos["hold_days"] < 1:
                still.append(pos)
                continue
            # T+1：买入当日不得卖
            if d <= pos["entry_date"]:
                still.append(pos)
                continue
            limit_pct = resolve_limit_pct(pos["code"], pos.get("name"))
            prev_close = pos.get("prev_close") or pos["entry_px"]
            one_word_down = _is_one_word_limit(bar, float(prev_close), limit_pct, up=False)
            cur_z = (pos.get("z_by_date") or {}).get(d, pos.get("z_score"))
            eff_exit_rules = exit_rules
            if bool(exit_rules.get("regime_adaptive_z_enabled", False)):
                # L2 板块趋势自适应 Z 回归目标：强势上涨板块适当放宽至 +0.5 吃足补涨，弱震荡保持默认 0.0
                slp = pos.get("sector_slope")
                if slp is not None and float(slp) >= float(exit_rules.get("strong_sector_slope_min", 0.0015)):
                    eff_exit_rules = {
                        **exit_rules,
                        "z_reversion_target": max(
                            float(exit_rules.get("z_reversion_target", 0.0)),
                            float(exit_rules.get("strong_sector_z_target", 0.5)),
                        ),
                    }
            hints = evaluate_exit_hints(
                close=float(bar["close"]),
                high=float(bar.get("high") or bar["close"]),
                structure_support=pos.get("support"),
                structure_resistance=pos.get("resistance"),
                entry_price=pos["entry_px"],
                z_score=cur_z,
                hold_days=pos["hold_days"],
                exit_rules=eff_exit_rules,
            )
            reason = None
            exit_px = None
            if hints.get("structure_break"):
                reason = "structure_break"
                exit_px = float(bar["close"])
            elif hints.get("exit_hints"):
                reason = hints["exit_hints"][0]
                if reason == "resistance_hit" and pos.get("resistance"):
                    exit_px = float(pos["resistance"])
                else:
                    exit_px = float(bar["close"])
            elif pos["hold_days"] >= horizon:
                reason = "horizon"
                exit_px = float(bar["close"])

            if reason and one_word_down:
                pos["exit_delay"] = int(pos.get("exit_delay") or 0) + 1
                if pos["exit_delay"] <= delay:
                    still.append(pos)
                    pos["prev_close"] = float(bar["close"])
                    continue
                reason = "exit_blocked"
                exit_px = float(bar["close"])
                blocked += 1

            if reason:
                sell_px = float(exit_px) * (1.0 - slippage)
                proceeds = pos["shares"] * sell_px
                proceeds *= 1.0 - commission - stamp
                cash += proceeds
                ret = proceeds / pos["cost"] - 1.0 if pos["cost"] else 0.0
                rec = {
                    "code": pos["code"],
                    "sector_id": pos.get("sector_id"),
                    "signal_date": pos["signal_date"],
                    "entry_date": pos["entry_date"],
                    "exit_date": d,
                    "entry": pos["entry_px"],
                    "exit": exit_px,
                    "return": ret,
                    "exit_reason": reason,
                    "sector_slope": pos.get("sector_slope"),
                    "sector_corr": pos.get("sector_corr"),
                    "rr": pos.get("rr"),
                    "downside_pct": pos.get("downside_pct"),
                }
                trades.append(rec)
                if ret > 0:
                    wins += 1
            else:
                pos["prev_close"] = float(bar["close"])
                still.append(pos)
        open_pos = still

        # 开仓：当日为信号次日
        cands = list(by_entry_date.get(d) or [])
        cands.sort(key=lambda p: _rank_key(p["sample"], "rank" if dedupe_rule == "rank" else "abs_z"), reverse=True)
        free = max_pos - len(open_pos)
        eq_now = _mtm()
        slot_value = eq_now / max_pos
        for p in cands:
            if free <= 0:
                break
            s = p["sample"]
            bars = p["bars"]
            i = p["idx"]
            entry_bar = bars[i + 1]
            prev_close = float(bars[i].get("close") or 0)
            limit_pct = resolve_limit_pct(s.get("code"), s.get("name"))
            if _is_one_word_limit(entry_bar, prev_close, limit_pct, up=True):
                skipped += 1
                skip_reasons["limit_up_skip"] = skip_reasons.get("limit_up_skip", 0) + 1
                continue
            raw_open = float(entry_bar.get("open") or entry_bar.get("close") or 0)
            if raw_open <= 0:
                skipped += 1
                continue
            buy_px = raw_open * (1.0 + slippage)
            unit_cost = buy_px * (1.0 + commission)
            if unit_cost <= 0 or cash <= 0:
                continue
            alloc = min(slot_value, cash)
            shares = alloc / unit_cost
            cost = shares * unit_cost
            cash -= cost
            detail = s.get("detail") or {}
            struct = detail.get("structure") or {}
            open_pos.append(
                {
                    "code": s["code"],
                    "name": s.get("name"),
                    "sector_id": s.get("sector_id") or s.get("board_code"),
                    "signal_date": p["signal_date"],
                    "entry_date": d,
                    "entry_px": raw_open,
                    "shares": shares,
                    "cost": cost,
                    "last_px": float(entry_bar.get("close") or raw_open),
                    "hold_days": 0,
                    "support": s.get("nearest_support"),
                    "resistance": s.get("nearest_resistance"),
                    "z_score": s.get("z_score"),
                    "z_by_date": _build_z_by_date(s, bars),
                    "sector_slope": s.get("sector_slope"),
                    "sector_corr": detail.get("sector_corr"),
                    "rr": struct.get("rr"),
                    "downside_pct": struct.get("downside_pct"),
                    "bars_by_date": {b["date"]: b for b in bars},
                    "prev_close": float(entry_bar.get("close") or raw_open),
                    "exit_delay": 0,
                }
            )
            free -= 1

        eq = _mtm()
        invested = eq - cash
        equity_curve.append({"date": d, "equity": eq})
        util_curve.append({"date": d, "utilization": (invested / eq) if eq else 0.0})

    # 未平仓按最后价记账
    for pos in open_pos:
        sell_px = float(pos["last_px"]) * (1.0 - slippage)
        proceeds = pos["shares"] * sell_px * (1.0 - commission - stamp)
        cash += proceeds
        ret = proceeds / pos["cost"] - 1.0 if pos["cost"] else 0.0
        trades.append(
            {
                "code": pos["code"],
                "sector_id": pos.get("sector_id"),
                "signal_date": pos["signal_date"],
                "entry_date": pos["entry_date"],
                "exit_date": all_dates[-1] if all_dates else pos["entry_date"],
                "entry": pos["entry_px"],
                "exit": pos["last_px"],
                "return": ret,
                "exit_reason": "horizon",
                "sector_slope": pos.get("sector_slope"),
                "sector_corr": pos.get("sector_corr"),
                "rr": pos.get("rr"),
                "downside_pct": pos.get("downside_pct"),
            }
        )
        if ret > 0:
            wins += 1

    eq_vals = [x["equity"] for x in equity_curve] or [1.0]
    peak = eq_vals[0]
    max_dd = 0.0
    for v in eq_vals:
        peak = max(peak, v)
        if peak > 0:
            max_dd = max(max_dd, (peak - v) / peak)
    rets = []
    for i in range(1, len(eq_vals)):
        if eq_vals[i - 1] > 0:
            rets.append(eq_vals[i] / eq_vals[i - 1] - 1.0)
    ann = 0.0
    sharpe = 0.0
    if rets:
        mu = sum(rets) / len(rets)
        var = sum((x - mu) ** 2 for x in rets) / len(rets)
        sd = math.sqrt(var)
        ann = (1.0 + mu) ** 252 - 1.0
        sharpe = (mu / sd * math.sqrt(252)) if sd > 1e-12 else 0.0
    n = len(trades)
    avg_util = (
        sum(x["utilization"] for x in util_curve) / len(util_curve) if util_curve else 0.0
    )
    hard_cmp = _hard_stop_only_stats(prepared, horizon, delay, commission, slippage, stamp)
    return {
        "summary_schema_version": 2,
        "backtest_type": "trade_simulation",
        "total_trades": n,
        "skipped": skipped,
        "skip_reasons": skip_reasons,
        "exit_blocked": blocked,
        "win_rate": (wins / n) if n else 0.0,
        "total_return": (eq_vals[-1] - 1.0) if eq_vals else 0.0,
        "max_drawdown": max_dd,
        "annualized_return": ann,
        "sharpe": sharpe,
        "avg_utilization": avg_util,
        "equity_curve": equity_curve[:400],
        "utilization_curve": util_curve[:400],
        "hard_stop_only": hard_cmp,
        "attribution": _attribution(trades),
        "details_preview": trades[:50],
        "commission_bps": commission * 10000.0,
        "slippage_bps": slippage * 10000.0,
        "stamp_duty_bps": stamp * 10000.0,
        "max_positions": max_pos,
    }


def _hard_stop_only_stats(prepared, horizon, delay, commission, slippage, stamp) -> Dict[str, Any]:
    """仅硬止损对照：结构破位或到期离场，不计提示平仓。"""
    rets = []
    for p in prepared:
        bars = p["bars"]
        i = p["idx"]
        if i + 1 >= len(bars):
            continue
        entry_bar = bars[i + 1]
        raw_open = float(entry_bar.get("open") or entry_bar.get("close") or 0)
        if raw_open <= 0:
            continue
        buy = raw_open * (1.0 + slippage) * (1.0 + commission)
        support = p["sample"].get("nearest_support")
        future = bars[i + 2 : i + 2 + horizon]  # T+1 买入后下一交易日起可卖
        if not future:
            future = bars[i + 1 : i + 2]
        exit_px = float(future[-1]["close"]) if future else raw_open
        for b in future:
            if structure_break(b["close"], support):
                exit_px = float(b["close"])
                break
        sell = exit_px * (1.0 - slippage) * (1.0 - commission - stamp)
        rets.append(sell / buy - 1.0)
    n = len(rets)
    wins = sum(1 for r in rets if r > 0)
    return {
        "total_trades": n,
        "win_rate": (wins / n) if n else 0.0,
        "avg_return": (sum(rets) / n) if n else 0.0,
    }


def _bucket_slope(v: Optional[float], cuts: Tuple[float, float]) -> str:
    if v is None:
        return "missing"
    if v < cuts[0]:
        return "low"
    if v < cuts[1]:
        return "mid"
    return "high"


def _attribution(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
    slopes = [t.get("sector_slope") for t in trades if t.get("sector_slope") is not None]
    cuts = (0.0, 0.0)
    if len(slopes) >= 3:
        ordered = sorted(float(x) for x in slopes)
        cuts = (ordered[len(ordered) // 3], ordered[(2 * len(ordered)) // 3])

    def _agg(groups: Dict[str, List[float]]) -> Dict[str, Any]:
        out = {}
        for k, vs in groups.items():
            n = len(vs)
            out[k] = {
                "n": n,
                "avg_return": (sum(vs) / n) if n else 0.0,
                "win_rate": (sum(1 for x in vs if x > 0) / n) if n else 0.0,
            }
        return out

    slope_g: Dict[str, List[float]] = {}
    corr_g: Dict[str, List[float]] = {}
    down_g: Dict[str, List[float]] = {}
    rr_g: Dict[str, List[float]] = {}
    exit_g: Dict[str, List[float]] = {}
    for t in trades:
        ret = float(t.get("return") or 0)
        slope_g.setdefault(_bucket_slope(t.get("sector_slope"), cuts), []).append(ret)
        rho = t.get("sector_corr")
        if rho is None:
            ck = "missing"
        elif float(rho) < 0.35:
            ck = "<0.35"
        elif float(rho) < 0.55:
            ck = "0.35-0.55"
        else:
            ck = ">=0.55"
        corr_g.setdefault(ck, []).append(ret)
        dp = t.get("downside_pct")
        if dp is None:
            dk = "missing"
        elif float(dp) < 0.03:
            dk = "<3%"
        elif float(dp) <= 0.06:
            dk = "3%-6%"
        elif float(dp) <= 0.10:
            dk = "6%-10%"
        else:
            dk = ">10%"
        down_g.setdefault(dk, []).append(ret)
        rr = t.get("rr")
        if rr is None:
            rk = "no_resistance"
        elif float(rr) < 1.5:
            rk = "<1.5"
        elif float(rr) < 2.5:
            rk = "1.5-2.5"
        else:
            rk = ">=2.5"
        rr_g.setdefault(rk, []).append(ret)
        exit_g.setdefault(str(t.get("exit_reason") or "unknown"), []).append(ret)

    exit_share = {}
    n = len(trades) or 1
    for k, vs in exit_g.items():
        exit_share[k] = {
            "n": len(vs),
            "share": len(vs) / n,
            "avg_return": (sum(vs) / len(vs)) if vs else 0.0,
        }
    return {
        "slope_tercile": _agg(slope_g),
        "sector_corr": _agg(corr_g),
        "downside_pct": _agg(down_g),
        "rr": _agg(rr_g),
        "exit_reason": exit_share,
    }


def start_backtest_async(task_id: str, config: Dict[str, Any]) -> None:
    t = threading.Thread(target=run_rpe_backtest, args=(task_id, config), daemon=True)
    t.start()
