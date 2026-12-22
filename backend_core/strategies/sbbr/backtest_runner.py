"""SBBR 回测：命中率 + 交易模拟。"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from .backtest_storage import SBBRBacktestStorage
from .config import SBBRConfigManager
from .data_loader import SBBRDataLoader
from .defense_exit import (
    calc_defense_band,
    calc_effective_defense_band,
    evaluate_exit_factors,
)
from .strategy_engine import SBBRStrategyEngine
from backend_core.strategies.execution import simulate_slot_book
from backend_core.strategies.exit_engine import (
    CostConfig,
    ExitLeg,
    calc_blended_legs_return,
    calc_roundtrip_net_return,
    unfillable_limit_down,
    unfillable_limit_up,
)
from backend_core.strategies.exit_engine.primitives import evaluate_time_stop

logger = logging.getLogger(__name__)


def _is_limit_up_one_word(
    bar: Dict[str, Any],
    prev_close: float,
    code: str = "600000",
    name: Optional[str] = None,
) -> bool:
    """判断是否为 T+1 开盘一字涨停（无法正常买入），复用 L1 分板块涨跌停规则。"""
    return unfillable_limit_up(code, prev_close, bar, name)


def _is_limit_down_one_word(
    bar: Dict[str, Any],
    prev_close: float,
    code: str = "600000",
    name: Optional[str] = None,
) -> bool:
    """判断是否为一字跌停（无法正常卖出），复用 L1 分板块涨跌停规则（主板10%/双创20%/北交30%/ST5%）。"""
    return unfillable_limit_down(code, prev_close, bar, name)


def _net_return(entry_price: float, exit_price: float, cfg: Dict[str, Any]) -> Dict[str, float]:
    """扣除双边手续费、滑点与可选印花税后的净收益率（复用 L1 cost_model）。"""
    bcfg = (cfg or {}).get("backtest") or {}
    cost = CostConfig(
        commission_bps=max(0.0, float(bcfg.get("commission_bps", 5.0) or 0.0)),
        slippage_bps=max(0.0, float(bcfg.get("slippage_bps", 5.0) or 0.0)),
        stamp_duty_bps=max(0.0, float(bcfg.get("stamp_duty_bps", 0.0) or 0.0)),
    )
    res = calc_roundtrip_net_return(entry_price, exit_price, cost, market_type="CN")
    return {
        "gross_pnl_pct": res["gross_pnl_pct"],
        "pnl_pct": res["net_pnl_pct"],
        "cost_bps_roundtrip": res["cost_bps_roundtrip"],
    }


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

        # 交易日取自股票池第一只或平安银行，截止回测结束日，支持 3 年+ 长周期。
        sample_dates: List[str] = []
        ref_code = codes[0] if codes else "000001"
        bars0 = loader.load_bars(ref_code, end_date=end, limit=max(horizon + 1000, 1200))
        sample_dates = [b["date"] for b in bars0 if start <= b["date"] <= end]

        storage.update_task(task_id, progress=10, message=f"codes={len(codes)} dates={len(sample_dates)}")

        # 预加载区间上证指数日收益，避免在日期 × 股票循环中重复查库
        idx_bars = loader.load_index_bars("000001.SH", end_date=end, limit=max(horizon + 1200, 1400))
        dated_mrets: List[tuple] = []
        for ii in range(1, len(idx_bars)):
            p0 = float(idx_bars[ii - 1].get("close") or 0)
            p1 = float(idx_bars[ii].get("close") or 0)
            dated_mrets.append((idx_bars[ii]["date"], ((p1 - p0) / p0) if p0 > 0 else 0.0))

        # 全市场模式（未指定股票池）：按基准日做小宇宙分层抽样 universe_limit 只，
        # 避免在日期循环中每天重复全表扫库导致耗时数十分钟。
        universe_limit = max(1, int(config.get("universe_limit") or 80))
        if not pool:
            uni = loader.build_size_universe(strategy_cfg, trade_date=end)
            if len(uni) > universe_limit:
                step_u = len(uni) / float(universe_limit)
                picked: List[str] = []
                seen_u: set[str] = set()
                for ui in range(universe_limit):
                    c = str(uni[min(len(uni) - 1, int(ui * step_u))]["code"])
                    if c not in seen_u:
                        seen_u.add(c)
                        picked.append(c)
                codes = picked
            else:
                codes = [str(u["code"]) for u in uni]

        # 预加载全量 K 线与股本信息到内存，显著减少 SQL 次数
        bars_cache: Dict[str, List[Dict[str, Any]]] = {}
        share_cache: Dict[str, Dict[str, Any]] = {}
        if codes:
            hist_n = int((strategy_cfg.get("scan") or {}).get("history_bars", 120))
            need_bars = max(len(sample_dates) + hist_n + 120, 400)
            batch_fn = getattr(loader, "load_bars_batch", None)
            if callable(batch_fn):
                for bi in range(0, len(codes), 30):
                    chunk = codes[bi : bi + 30]
                    bars_cache.update(batch_fn(chunk, end_date=end, limit=need_bars) or {})
            else:
                for c in codes:
                    bars_cache[str(c)] = loader.load_bars(str(c), end_date=end, limit=need_bars)
            share_cache = loader.load_share_map(codes, as_of_date=end) or {}

        samples = []
        # 默认每个交易日都扫。入场是单日金叉，隔日采样会漏掉信号。
        step = max(1, int(config.get("date_step") or 1))
        open_until: Dict[str, str] = {}
        for di, d in enumerate(sample_dates[::step]):
            mrets_map = {dd: r for dd, r in dated_mrets if dd <= d}
            day_codes = codes
            for code in day_codes:
                busy = open_until.get(str(code))
                if busy and d <= busy:
                    continue
                row = engine.evaluate_code(
                    code,
                    date=d,
                    config=strategy_cfg,
                    market_returns=mrets_map,
                    bars=bars_cache.get(str(code)),
                    share_info=share_cache.get(str(code)),
                    skip_kde_if_no_entry=True,
                )
                if not row or not row.get("entry_signal"):
                    continue
                if str(code) in share_cache:
                    row["free_float_shares"] = share_cache[str(code)].get("free_float_shares")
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
            summary = _simulate_trades(
                loader, samples, horizon, target_pct, strategy_cfg, bars_cache=bars_cache
            )
        else:
            summary = _hit_rate(
                loader, samples, horizon, target_pct, strategy_cfg, bars_cache=bars_cache
            )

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


def _bars_through_horizon(
    loader,
    code: str,
    signal_date: str,
    horizon: int,
    bars_cache: Optional[Dict[str, List[Dict[str, Any]]]] = None,
):
    """取包含信号日及其后至少一个观察期的 K 线。

    优先复用内存 bars_cache（零截断且免重复查库）；无缓存时将 limit 放宽至 horizon*3+40，
    避免倒序 LIMIT 过小把较早的历史信号日截断丢失。
    """
    from datetime import datetime, timedelta

    if bars_cache and str(code) in bars_cache and bars_cache[str(code)]:
        return bars_cache[str(code)]

    try:
        end = (datetime.strptime(str(signal_date)[:10], "%Y-%m-%d") + timedelta(days=int(horizon) * 3)).strftime(
            "%Y-%m-%d"
        )
    except ValueError:
        end = None
    return loader.load_bars(code, end_date=end, limit=max(int(horizon) * 3 + 40, 220))


def _hit_rate(
    loader,
    samples,
    horizon,
    target_pct,
    cfg,
    *,
    bars_cache: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    hit = 0
    details = []
    pnl_sum = 0.0
    # 按 (code, date) 去重，保留同一只股票在长周期内间隔超过观察期的多次独立信号
    seen = set()
    for s in samples:
        code = str(s["code"])
        sig_date = str(s["date"])[:10]
        key = (code, sig_date)
        if key in seen:
            continue
        bars = _bars_through_horizon(loader, code, sig_date, horizon, bars_cache=bars_cache)
        dates = [b["date"] for b in bars]
        if sig_date not in dates:
            continue
        i = dates.index(sig_date)
        if i + 1 >= len(bars):
            continue
        future = bars[i + 1 : i + 1 + horizon]
        entry = float(future[0].get("open") or future[0].get("close") or 0)
        if entry <= 0 or len(future) < 2:
            continue
        seen.add(key)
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
                "bottom_mode": s.get("bottom_mode"),
                "sbbr_score": s.get("sbbr_score"),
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
    summary = {
        "summary_schema_version": 2,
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
    summary.update(_build_backtest_report(summary, details, "signal_hit_rate", cfg))
    return summary


def _simulate_trades(
    loader,
    samples,
    horizon,
    target_pct,
    cfg,
    *,
    bars_cache: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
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
        bars = _bars_through_horizon(loader, code, s["date"], horizon, bars_cache=bars_cache)
        dates = [b["date"] for b in bars]
        if s["date"] not in dates:
            continue
        i = dates.index(s["date"])
        if i + 1 >= len(bars):
            continue
        # T+1 open（过滤一字涨停无法买入的情况，按板块自动识别涨停幅度）
        sig_close = float(bars[i].get("close") or 0)
        if _is_limit_up_one_word(bars[i + 1], sig_close, code=code, name=s.get("name")):
            continue
        entry_idx = i + 1
        entry = float(bars[entry_idx]["open"] or bars[entry_idx]["close"])
        future = bars[entry_idx : entry_idx + horizon]
        if entry <= 0 or len(future) < 2:
            continue
        anchor_low = float(s.get("entry_low") or (entry * 0.99))
        buf_override = s.get("defense_buffer_pct")
        free_float = s.get("free_float_shares")
        exit_price = float(future[-1]["close"] or entry)
        exit_reason = "horizon"
        exit_date = future[-1]["date"]
        ecfg = (cfg or {}).get("exit") or {}
        ts_days = max(0, int(ecfg.get("time_stop_days") or 0))
        ts_min_gain = float(ecfg.get("time_stop_min_gain_pct") if ecfg.get("time_stop_min_gain_pct") is not None else 0.03)
        tf_partial_ratio = min(1.0, max(0.1, float(ecfg.get("three_factors_partial_ratio") if ecfg.get("three_factors_partial_ratio") is not None else 1.0)))
        partial_leg: Optional[ExitLeg] = None

        for offset in range(1, len(future)):
            b = future[offset]
            prev_c = float(future[offset - 1].get("close") or 0)
            # 一字跌停无法卖出，顺延至下一交易日（按板块自动识别跌停幅度）
            if _is_limit_down_one_word(b, prev_c, code=code, name=s.get("name")):
                continue
            cur_idx = entry_idx + offset
            eff_band = calc_effective_defense_band(
                anchor_low,
                entry,
                future[:offset],
                cfg,
                buffer_pct_override=float(buf_override) if buf_override is not None else None,
            )
            eff_def_low = float(eff_band["defense_low"])
            if float(b.get("close") or 0) < eff_def_low:
                exit_price = float(b["close"])
                exit_reason = f"defense_{eff_band.get('defense_mode', 'initial')}"
                exit_date = b["date"]
                break
            if float(b.get("high") or 0) >= entry * (1 + target_pct):
                exit_price = entry * (1 + target_pct)
                exit_reason = "target"
                exit_date = b["date"]
                break
            exit_info = evaluate_exit_factors(
                bars[: cur_idx + 1],
                entry_price=entry,
                entry_idx=entry_idx,
                free_float_shares=free_float,
                config=cfg,
            )
            flags_n = len(exit_info.get("flags") or [])
            if exit_info.get("all_ok") or (flags_n >= 2 and tf_partial_ratio >= 0.999):
                exit_price = float(b["close"])
                exit_reason = "three_factors"
                exit_date = b["date"]
                break
            if flags_n >= 2 and tf_partial_ratio < 0.999 and partial_leg is None:
                partial_leg = ExitLeg(
                    date=str(b["date"]),
                    price=float(b["close"]),
                    fraction=tf_partial_ratio,
                    reason="three_factors_partial",
                )
            if ts_days > 0 and partial_leg is None:
                ts_hit = evaluate_time_stop(
                    bars_held=offset,
                    entry_price=entry,
                    last_close=float(b.get("close") or entry),
                    max_hold_without_progress=ts_days,
                    min_gain_pct=ts_min_gain,
                )
                if ts_hit:
                    exit_price = float(b["close"])
                    exit_reason = ts_hit
                    exit_date = b["date"]
                    break

        held_until[code] = str(exit_date)
        if partial_leg is not None:
            bcfg = (cfg or {}).get("backtest") or {}
            cost_obj = CostConfig(
                commission_bps=max(0.0, float(bcfg.get("commission_bps", 5.0) or 0.0)),
                slippage_bps=max(0.0, float(bcfg.get("slippage_bps", 5.0) or 0.0)),
                stamp_duty_bps=max(0.0, float(bcfg.get("stamp_duty_bps", 0.0) or 0.0)),
            )
            rem_leg = ExitLeg(
                date=str(exit_date),
                price=float(exit_price),
                fraction=1.0 - float(partial_leg.fraction),
                reason=exit_reason,
            )
            blended = calc_blended_legs_return(entry, [partial_leg, rem_leg], cost_obj, market_type="CN")
            ret_info = {
                "gross_pnl_pct": blended["gross_pnl_pct"],
                "pnl_pct": blended["net_pnl_pct"],
                "cost_bps_roundtrip": blended["cost_bps_roundtrip"],
            }
            exit_price = blended["blended_exit_price"]
        else:
            ret_info = _net_return(entry, exit_price, cfg)
        price_ret = ret_info["pnl_pct"]
        trades.append(
            {
                "code": s["code"],
                "name": s.get("name"),
                "signal_date": s["date"],
                "date": s["date"],
                "bottom_mode": s.get("bottom_mode"),
                "sbbr_score": s.get("sbbr_score"),
                "entry_date": str(bars[entry_idx]["date"]),
                "exit_date": str(exit_date),
                "entry": entry,
                "exit": exit_price,
                "gross_pnl_pct": ret_info["gross_pnl_pct"],
                "pnl_pct": price_ret,
                "cost_bps_roundtrip": ret_info["cost_bps_roundtrip"],
                "return": price_ret,
                "exit_reason": exit_reason,
                "ok": price_ret > 0,
            }
        )

    # 同日多信号按 sbbr_score 降序优先建仓，避免低分信号先占用有限槽位
    trades.sort(
        key=lambda t: (
            str(t.get("entry_date") or ""),
            -float(t.get("sbbr_score") or 0.0),
            str(t.get("code") or ""),
        )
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
    summary = {
        "summary_schema_version": 2,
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
    summary.update(_build_backtest_report(summary, accepted, "trade_simulation", cfg))
    return summary


def _build_backtest_report(
    summary: Dict[str, Any],
    rows: List[Dict[str, Any]],
    bt_type: str,
    cfg: Dict[str, Any],
) -> Dict[str, Any]:
    """根据回测真实结果生成结构化诊断指标、结论与可执行的策略优化建议。"""
    n = len(rows)
    pnls = [float(r.get("pnl_pct") or 0.0) for r in rows]
    gross_pnls = [float(r.get("gross_pnl_pct") if r.get("gross_pnl_pct") is not None else (r.get("pnl_pct") or 0.0)) for r in rows]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]

    avg_pnl = (sum(pnls) / n) if n else 0.0
    avg_gross_pnl = (sum(gross_pnls) / n) if n else 0.0
    avg_win = (sum(wins) / len(wins)) if wins else 0.0
    avg_loss = (sum(losses) / len(losses)) if losses else 0.0
    payoff_ratio = (avg_win / abs(avg_loss)) if (wins and losses and abs(avg_loss) > 1e-9) else None
    profit_factor = (sum(wins) / abs(sum(losses))) if (wins and losses and abs(sum(losses)) > 1e-9) else None

    # 按筑底模式拆分统计
    by_mode: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        m = str(r.get("bottom_mode") or "unknown")
        bucket = by_mode.setdefault(m, {"count": 0, "wins": 0, "pnl_sum": 0.0})
        bucket["count"] += 1
        p = float(r.get("pnl_pct") or 0.0)
        if p > 0:
            bucket["wins"] += 1
        bucket["pnl_sum"] += p
    by_bottom_mode: Dict[str, Dict[str, Any]] = {}
    for m, b in by_mode.items():
        cnt = b["count"]
        by_bottom_mode[m] = {
            "count": cnt,
            "win_rate": round(b["wins"] / cnt, 4) if cnt else 0.0,
            "avg_pnl_pct": round(b["pnl_sum"] / cnt, 4) if cnt else 0.0,
        }

    # 按评分高低拆分（若有 sbbr_score）
    scored = [r for r in rows if r.get("sbbr_score") is not None]
    high_score = [r for r in scored if float(r.get("sbbr_score") or 0) >= 70.0]
    low_score = [r for r in scored if float(r.get("sbbr_score") or 0) < 70.0]
    score_split = None
    if high_score and low_score:
        score_split = {
            "high_gte_70": {
                "count": len(high_score),
                "win_rate": round(sum(1 for r in high_score if float(r.get("pnl_pct") or 0) > 0) / len(high_score), 4),
                "avg_pnl_pct": round(sum(float(r.get("pnl_pct") or 0) for r in high_score) / len(high_score), 4),
            },
            "low_lt_70": {
                "count": len(low_score),
                "win_rate": round(sum(1 for r in low_score if float(r.get("pnl_pct") or 0) > 0) / len(low_score), 4),
                "avg_pnl_pct": round(sum(float(r.get("pnl_pct") or 0) for r in low_score) / len(low_score), 4),
            },
        }

    suggestions: List[Dict[str, Any]] = []
    rate_val = float(summary.get("win_rate") if bt_type == "trade_simulation" else summary.get("hit_rate") or 0.0)
    max_dd = float(summary.get("max_drawdown") or 0.0)
    total_ret = float(summary.get("total_return") or 0.0)
    by_exit = summary.get("by_exit_reason") or {}
    skipped = int(summary.get("book_trades_skipped") or 0)

    if n == 0:
        suggestions.append(
            {
                "priority": "P0",
                "category": "样本覆盖",
                "title": "回测期内未产生有效入场样本",
                "finding": "当前时间窗与参数组合下有效成交/样本数为 0，无法评估统计显著性。",
                "action": "建议拉长回测区间（如 1 年）、扩大 universe_limit（如 200~300）或适当放宽 entry.shrink_volume_ratio_max（0.75→0.85）与 bottom.max_range_pct（0.35→0.40）。",
            }
        )
    elif n < 15:
        suggestions.append(
            {
                "priority": "P1",
                "category": "样本覆盖",
                "title": f"有效样本量偏少（仅 {n} 笔）",
                "finding": f"入场信号共 {summary.get('entry_count', n)} 次，最终统计 {n} 笔，小样本下胜率与盈亏比易受单只个股波动干扰。",
                "action": "建议扩大回测时间范围至 12 个月以上、将 date_step 设为 1、或提高全市场 universe_limit 至 200+ 做稳健性验证。",
            }
        )

    if n > 0:
        # 1) 胜率诊断
        if rate_val < 0.45:
            suggestions.append(
                {
                    "priority": "P0",
                    "category": "入场质量",
                    "title": f"胜率/命中率偏低（{rate_val * 100:.1f}%）",
                    "finding": f"当前 {n} 笔样本中盈利占比 {rate_val * 100:.1f}%，平均单笔净收益 {avg_pnl * 100:+.2f}%。",
                    "action": "建议提升入场门槛：开启大盘共振过滤（entry.require_market_sync_down 或加入板块强弱过滤），并仅保留 sbbr_score >= 70 的高分信号。",
                }
            )
        elif rate_val >= 0.55 and avg_pnl > 0:
            suggestions.append(
                {
                    "priority": "P2",
                    "category": "策略优势",
                    "title": f"胜率与单笔期望表现稳健（{rate_val * 100:.1f}%）",
                    "finding": f"当前胜率 {rate_val * 100:.1f}%，平均单笔净收益 {avg_pnl * 100:+.2f}%，策略选股方向具备正向统计优势。",
                    "action": "可进一步按行业/市值分层验证，并结合五三二加仓规则放大高分标的仓位效率。",
                }
            )

        # 2) 盈亏比诊断
        if payoff_ratio is not None and payoff_ratio < 1.2:
            suggestions.append(
                {
                    "priority": "P0",
                    "category": "止盈与盈亏比",
                    "title": f"盈亏比偏低（{payoff_ratio:.2f}）",
                    "finding": f"平均盈利 {avg_win * 100:+.2f}% 相对平均亏损 {avg_loss * 100:+.2f}% 的赔率不足 1.2，盈利单拿不住或止损过宽。",
                    "action": "建议适当提高 target_pct 或拉宽移动回撤止盈阈值（defense.trailing_drawdown_pct 10%→12%），同时严格执行初始防守止损避免深套。",
                }
            )

        # 3) 离场原因归因
        if bt_type == "trade_simulation" and by_exit:
            def_init = int(by_exit.get("defense_initial") or 0) + int(by_exit.get("defense") or 0)
            def_be_tr = int(by_exit.get("defense_breakeven") or 0) + int(by_exit.get("defense_trailing") or 0)
            horizon_cnt = int(by_exit.get("horizon") or 0)
            if def_init / n >= 0.45:
                suggestions.append(
                    {
                        "priority": "P0",
                        "category": "风控防守",
                        "title": f"初始防守止损占比偏高（{def_init}/{n}，{def_init / n * 100:.1f}%）",
                        "finding": "近半数交易触发初始防守止损，说明入场点容易遭遇假突破或防守带偏紧被洗出。",
                        "action": "建议：1）核查 ATR 防守缓冲上限（defense.buffer_max_pct 可试探 0.05→0.06）；2）收紧入场放量区间（expand_volume_ratio_min 1.05→1.2）过滤无量假突破。",
                    }
                )
            if horizon_cnt / n >= 0.40:
                suggestions.append(
                    {
                        "priority": "P1",
                        "category": "持仓效率",
                        "title": f"持有到期平仓占比偏高（{horizon_cnt}/{n}，{horizon_cnt / n * 100:.1f}%）",
                        "finding": "大量持仓在观察期内既未触达目标也未触发止损，资金长期横盘占用效率偏低。",
                        "action": "建议增加时间止损规则（如买入后 10~15 个交易日仍未脱离成本区 +3% 则换股），提升资金周转率。",
                    }
                )
            if def_be_tr > 0:
                suggestions.append(
                    {
                        "priority": "P2",
                        "category": "风控防守",
                        "title": f"动态保本/移动止盈已生效（保护 {def_be_tr} 笔）",
                        "finding": f"有 {def_be_tr} 笔交易在盈利后触发保本或移动回撤离场，有效防止利润大幅回吐。",
                        "action": "可根据不同市况微调 defense.breakeven_trigger_pct（默认 15%）与 trailing_drawdown_pct（默认 10%）。",
                    }
                )
        elif bt_type == "signal_hit_rate":
            breached_cnt = sum(1 for r in rows if r.get("defense_breached"))
            if breached_cnt / n >= 0.45:
                suggestions.append(
                    {
                        "priority": "P0",
                        "category": "风控防守",
                        "title": f"防守破位率偏高（{breached_cnt}/{n}，{breached_cnt / n * 100:.1f}%）",
                        "finding": "较多信号在观察期内收盘跌破防守下沿，存在假突破或洗盘击穿风险。",
                        "action": "建议提高入场 K 线实体与放量门槛，或结合大盘/板块趋势做二次过滤。",
                    }
                )

        # 4) 仓位槽位拥挤诊断
        if bt_type == "trade_simulation" and skipped > n:
            suggestions.append(
                {
                    "priority": "P1",
                    "category": "仓位与排序",
                    "title": f"因持仓上限跳过较多信号（跳过 {skipped} 笔 vs 成交 {n} 笔）",
                    "finding": f"最大同时持仓 {summary.get('max_open_positions', 3)} 只，大量信号被槽位拦截，排序优先级对最终收益影响极大。",
                    "action": "建议同日多信号严格按 sbbr_score 降序优先建仓，避免先到先得占用宝贵仓位。",
                }
            )

        # 5) 最大回撤诊断
        if bt_type == "trade_simulation" and max_dd >= 0.15:
            suggestions.append(
                {
                    "priority": "P0",
                    "category": "组合风控",
                    "title": f"组合最大回撤偏高（{max_dd * 100:.1f}%）",
                    "finding": f"模拟交易期间最大回撤达 {max_dd * 100:.1f}%（累计收益 {total_ret * 100:+.1f}%）。",
                    "action": "建议引入大盘弱势降仓开关（如上证指数位于 MA60 下方时单笔试探仓由 50% 降至 30%），控制极端单边市回撤。",
                }
            )

        # 6) 评分分层效果验证
        if score_split:
            hi_wr = score_split["high_gte_70"]["win_rate"]
            lo_wr = score_split["low_lt_70"]["win_rate"]
            if hi_wr > lo_wr + 0.05:
                suggestions.append(
                    {
                        "priority": "P1",
                        "category": "评分过滤",
                        "title": f"高分信号显著优于低分信号（≥70分胜率 {hi_wr * 100:.1f}% vs <70分 {lo_wr * 100:.1f}%）",
                        "finding": f"质量评分分层有效：≥70 分均收益 {score_split['high_gte_70']['avg_pnl_pct'] * 100:+.2f}%，明显好于 <70 分（{score_split['low_lt_70']['avg_pnl_pct'] * 100:+.2f}%）。",
                        "action": "建议在实战选股与交易模拟中将 sbbr_score >= 70 设为推荐入场过滤线。",
                    }
                )

    if not suggestions:
        suggestions.append(
            {
                "priority": "P2",
                "category": "综合评估",
                "title": "各项核心指标处于健康区间",
                "finding": f"共统计 {n} 笔样本，胜率/命中率 {rate_val * 100:.1f}%，单笔均净收益 {avg_pnl * 100:+.2f}%。",
                "action": "建议继续扩大跨市场周期（牛/熊/震荡市）样本复测，验证参数长期稳定性。",
            }
        )

    if n == 0:
        conclusion = "回测期内未触发有效入场交易，建议放宽筛选条件或扩大时间与股票池范围后重测。"
    elif bt_type == "trade_simulation":
        conclusion = (
            f"本次交易模拟共触发入场信号 {summary.get('entry_count', n)} 次，实际成交 {n} 笔（槽位跳过 {skipped} 笔）；"
            f"胜率 {rate_val * 100:.1f}%，组合净收益 {total_ret * 100:+.2f}%，最大回撤 {max_dd * 100:.2f}%，"
            f"单笔均净收益 {avg_pnl * 100:+.2f}%（盈亏比 {f'{payoff_ratio:.2f}' if payoff_ratio is not None else '-'}）。"
        )
    else:
        conclusion = (
            f"本次命中率回测共触发入场信号 {summary.get('entry_count', n)} 次，有效评估 {n} 笔；"
            f"命中率 {rate_val * 100:.1f}%，单笔均收益 {avg_pnl * 100:+.2f}%（平均盈利 {avg_win * 100:+.2f}% / 平均亏损 {avg_loss * 100:+.2f}%）。"
        )

    return {
        "report_metrics": {
            "avg_pnl_pct": round(avg_pnl, 4),
            "avg_gross_pnl_pct": round(avg_gross_pnl, 4),
            "avg_win_pct": round(avg_win, 4),
            "avg_loss_pct": round(avg_loss, 4),
            "payoff_ratio": round(payoff_ratio, 2) if payoff_ratio is not None else None,
            "profit_factor": round(profit_factor, 2) if profit_factor is not None else None,
            "win_count": len(wins),
            "loss_count": len(losses),
        },
        "by_bottom_mode": by_bottom_mode,
        "score_split": score_split,
        "report_conclusion": conclusion,
        "optimization_suggestions": suggestions,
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
