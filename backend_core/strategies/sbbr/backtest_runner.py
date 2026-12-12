"""SBBR 回测：命中率 + 交易模拟。"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from .backtest_storage import SBBRBacktestStorage
from .config import SBBRConfigManager
from .data_loader import SBBRDataLoader
from .defense_exit import calc_defense_band, evaluate_exit_factors
from .strategy_engine import SBBRStrategyEngine
from backend_core.strategies.execution import simulate_slot_book

logger = logging.getLogger(__name__)


def _parse_date(s: str):
    return datetime.strptime(s[:10], "%Y-%m-%d").date()


def run_sbbr_backtest(task_id: str, config: Dict[str, Any]) -> Dict[str, Any]:
    storage = SBBRBacktestStorage()
    storage.update_task(
        task_id,
        status="running",
        started_at=datetime.now(),
        progress=1,
        message="running",
    )
    try:
        cm = SBBRConfigManager()
        strategy_cfg = cm.get_config(config.get("strategy_config_id"))
        engine = SBBRStrategyEngine(config=strategy_cfg)
        loader = engine.loader

        start = str(config.get("start_date"))
        end = str(config.get("end_date"))
        horizon = int(config.get("horizon_days") or (strategy_cfg.get("backtest") or {}).get("horizon_days", 60))
        target_pct = float(config.get("target_pct") or (strategy_cfg.get("backtest") or {}).get("target_pct", 0.5))
        bt_type = str(config.get("backtest_type") or "signal_hit_rate")
        pool = config.get("stock_pool") or []

        if pool:
            codes = [str(c) for c in pool]
        else:
            codes = []

        # 交易日取自股票池第一只或平安银行，截止回测结束日，避免只用最近几十根。
        sample_dates: List[str] = []
        ref_code = codes[0] if codes else "000001"
        bars0 = loader.load_bars(ref_code, end_date=end, limit=max(horizon + 400, 500))
        sample_dates = [b["date"] for b in bars0 if start <= b["date"] <= end]

        storage.update_task(task_id, progress=10, message=f"codes={len(codes)} dates={len(sample_dates)}")

        samples = []
        # 默认每个交易日都扫。入场是单日金叉，隔日采样会漏掉信号。
        step = max(1, int(config.get("date_step") or 1))
        universe_limit = int(config.get("universe_limit") or 80)
        open_until: Dict[str, str] = {}
        for di, d in enumerate(sample_dates[::step]):
            if pool:
                day_codes = codes
            else:
                uni = loader.build_size_universe(strategy_cfg, trade_date=d)
                day_codes = [u["code"] for u in uni[:universe_limit]]
            for code in day_codes:
                busy = open_until.get(str(code))
                if busy and d <= busy:
                    continue
                row = engine.evaluate_code(code, date=d, config=strategy_cfg)
                if not row or not row.get("entry_signal"):
                    continue
                samples.append(row)
                try:
                    hold_end = (_parse_date(d) + timedelta(days=max(horizon, 1))).strftime("%Y-%m-%d")
                except Exception:
                    hold_end = d
                open_until[str(code)] = hold_end
            if di % 5 == 0:
                pct = 10 + int(50 * di / max(1, len(sample_dates[::step])))
                storage.update_task(
                    task_id,
                    progress=min(pct, 60),
                    message=f"entry_count={len(samples)}",
                )

        entry_count = len(samples)
        scope_meta = config.get("scope_meta") or {
            "stock_pool_mode": config.get("stock_pool_mode") or ("stocks" if pool else "market"),
            "stock_count": len(codes),
            "universe_limit": config.get("universe_limit"),
        }

        if bt_type == "trade_simulation":
            summary = _simulate_trades(loader, samples, horizon, target_pct, strategy_cfg)
        else:
            summary = _hit_rate(loader, samples, horizon, target_pct, strategy_cfg)

        summary["entry_count"] = entry_count
        summary["scope_meta"] = scope_meta
        summary["stock_pool_mode"] = scope_meta.get("stock_pool_mode")
        summary["universe_size"] = len(codes)

        storage.update_task(
            task_id,
            status="completed",
            progress=100,
            message=f"done entry={entry_count}",
            summary=summary,
            completed_at=datetime.now(),
        )
        return summary
    except Exception as e:
        logger.exception("SBBR backtest failed: %s", e)
        storage.update_task(
            task_id,
            status="failed",
            error=str(e),
            message="failed",
            completed_at=datetime.now(),
        )
        raise


def _bars_through_horizon(loader, code: str, signal_date: str, horizon: int):
    """取到信号日之后约一个观察期，而不是该股最近若干根。"""
    from datetime import datetime, timedelta

    try:
        end = (datetime.strptime(str(signal_date)[:10], "%Y-%m-%d") + timedelta(days=int(horizon) * 3)).strftime(
            "%Y-%m-%d"
        )
    except ValueError:
        end = None
    return loader.load_bars(code, end_date=end, limit=max(int(horizon) + 40, 80))


def _hit_rate(loader, samples, horizon, target_pct, cfg) -> Dict[str, Any]:
    hit = 0
    details = []
    pnl_sum = 0.0
    seen = set()
    for s in samples:
        code = str(s["code"])
        if code in seen:
            continue
        bars = _bars_through_horizon(loader, code, s["date"], horizon)
        dates = [b["date"] for b in bars]
        if s["date"] not in dates:
            continue
        i = dates.index(s["date"])
        if i + 1 >= len(bars):
            continue
        future = bars[i + 1 : i + 1 + horizon]
        entry = float(future[0].get("open") or future[0].get("close") or 0)
        if entry <= 0 or len(future) < 2:
            continue
        seen.add(code)
        target = entry * (1 + target_pct)
        defense_low = s.get("defense_low") or (entry * 0.97)
        exit_price = float(future[-1].get("close") or entry)
        hit_target = False
        breached = False
        # 入场当日不卖，从下一根开始按收盘防守、最高价目标判断。
        for b in future[1:]:
            if float(b.get("close") or 0) < defense_low:
                exit_price = float(b.get("close") or exit_price)
                breached = True
                break
            if float(b.get("high") or 0) >= target:
                exit_price = target
                hit_target = True
                break
        ok = (not breached) and (hit_target or exit_price > entry)
        pnl = exit_price / entry - 1.0
        pnl_sum += pnl
        if ok:
            hit += 1
        details.append(
            {
                "code": s["code"],
                "name": s.get("name"),
                "date": s["date"],
                "close": s.get("close"),
                "entry": entry,
                "exit": exit_price,
                "pnl_pct": pnl,
                "hit_target": hit_target,
                "defense_breached": breached,
                "ok": ok,
            }
        )
    total = len(details)
    entry_count = len(samples)
    entry_stocks = [
        {"code": d["code"], "name": d.get("name"), "date": d["date"], "ok": d["ok"]}
        for d in details
    ]
    hit_stocks = [e for e in entry_stocks if e.get("ok")]
    return {
        "summary_schema_version": 1,
        "backtest_type": "signal_hit_rate",
        "entry_count": entry_count,
        "total_samples": total,
        "hit_count": hit,
        "hit_rate": (hit / total) if total else 0.0,
        "avg_pnl_pct": (pnl_sum / total) if total else 0.0,
        "target_pct": target_pct,
        "horizon_days": horizon,
        "entry_stocks": entry_stocks[:100],
        "hit_stocks": hit_stocks[:100],
        "details_preview": details[:50],
    }


def _simulate_trades(loader, samples, horizon, target_pct, cfg) -> Dict[str, Any]:
    trades = []
    held_until: Dict[str, str] = {}
    pos_cfg = (cfg or {}).get("position") or {}
    try:
        max_names = int(pos_cfg.get("max_open_positions") or 3)
    except (TypeError, ValueError):
        max_names = 3
    try:
        probe = float(pos_cfg.get("probe_pct") or 50.0) / 100.0
    except (TypeError, ValueError):
        probe = 0.5
    probe = min(1.0, max(0.01, probe))
    for s in samples:
        code = str(s["code"])
        if code in held_until and str(s["date"]) <= held_until[code]:
            continue
        bars = _bars_through_horizon(loader, code, s["date"], horizon)
        dates = [b["date"] for b in bars]
        if s["date"] not in dates:
            continue
        i = dates.index(s["date"])
        if i + 1 >= len(bars):
            continue
        # T+1 open
        entry = float(bars[i + 1]["open"] or bars[i + 1]["close"])
        future = bars[i + 1 : i + 1 + horizon]
        if len(future) < 2:
            continue
        defense_low = s.get("defense_low") or entry * 0.97
        exit_price = future[-1]["close"] if future else entry
        exit_reason = "horizon"
        exit_date = future[-1]["date"]
        for b in future[1:]:
            if b["close"] < defense_low:
                exit_price = b["close"]
                exit_reason = "defense"
                exit_date = b["date"]
                break
            if b["high"] >= entry * (1 + target_pct):
                exit_price = entry * (1 + target_pct)
                exit_reason = "target"
                exit_date = b["date"]
                break
            exit_info = evaluate_exit_factors(
                bars[: dates.index(b["date"]) + 1],
                entry_price=entry,
                config=cfg,
            )
            if exit_info.get("suggest_partial_exit") or exit_info.get("all_ok"):
                exit_price = b["close"]
                exit_reason = "three_factors"
                exit_date = b["date"]
                break

        held_until[code] = str(exit_date)
        price_ret = exit_price / entry - 1.0
        trades.append(
            {
                "code": s["code"],
                "name": s.get("name"),
                "signal_date": s["date"],
                "date": s["date"],
                "entry_date": str(bars[i + 1]["date"]),
                "exit_date": str(exit_date),
                "entry": entry,
                "exit": exit_price,
                "pnl_pct": price_ret,
                "return": price_ret,
                "exit_reason": exit_reason,
                "ok": price_ret > 0,
            }
        )

    book = simulate_slot_book(
        trades,
        position_fraction=probe,
        max_positions=max_names,
    )
    accepted = [t for t in trades if t.get("book_accepted")]
    for t in accepted:
        t["return"] = float(t["pnl_pct"]) * probe
    wins = sum(1 for t in accepted if t["pnl_pct"] > 0)
    equity_curve = book["equity_curve"]
    equity_values = [1.0] + [pt["equity"] for pt in equity_curve]
    max_dd = abs(float(book["max_drawdown"]))

    n = len(accepted)
    entry_count = len(samples)
    entry_stocks = [
        {
            "code": t["code"],
            "name": t.get("name"),
            "date": t.get("signal_date") or t.get("date"),
            "ok": bool(t.get("ok")),
        }
        for t in accepted
    ]
    hit_stocks = [e for e in entry_stocks if e.get("ok")]
    return {
        "summary_schema_version": 1,
        "backtest_type": "trade_simulation",
        "entry_count": entry_count,
        "total_trades": n,
        "book_trades_skipped": int(book["skipped"]),
        "max_open_positions": int(book["max_positions"]),
        "position_fraction": probe,
        "win_rate": (wins / n) if n else 0.0,
        "total_return": float(book["total_return"]) if equity_values else 0.0,
        "max_drawdown": max_dd,
        "equity_curve": equity_values[:200],
        "by_exit_reason": _count_by(accepted, "exit_reason"),
        "entry_stocks": entry_stocks[:100],
        "hit_stocks": hit_stocks[:100],
        "details_preview": accepted[:50],
    }


def _count_by(rows: List[Dict], key: str) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for r in rows:
        k = str(r.get(key) or "")
        out[k] = out.get(k, 0) + 1
    return out


def start_backtest_async(task_id: str, config: Dict[str, Any]) -> None:
    t = threading.Thread(target=run_sbbr_backtest, args=(task_id, config), daemon=True)
    t.start()
