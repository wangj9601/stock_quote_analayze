# -*- coding: utf-8 -*-
"""SMC 独立策略回测运行器：支持 Trace 缓存/实时扫描双源信号 + hit_rate / risk_exit / structure_exit 三模式出场。"""

from __future__ import annotations

import bisect
import gc
import logging
import time
from datetime import date, timedelta
from typing import Any, Callable, Dict, List, Optional, Sequence, Set

from sqlalchemy.orm import Session

from backend_core.analysis.market_structure import analyze_market_structure
from backend_core.strategies.execution import unfillable_limit_up

from .backtest_factor_report import build_factor_report
from .backtest_storage import export_trades_csv_bytes
from .config import (
    DEFAULT_SMC_CONFIG,
    SMC_TRACE_SCANNED_MARKER,
    SMCConfigManager,
    deep_merge_config,
    filter_signal_row_by_config,
)
from .data_loader import SMCDataLoader, filter_codes_by_cn_segments
from .defense_exit import simulate_trade_exit
from .strategy_engine import evaluate_range

logger = logging.getLogger(__name__)

ProgressCb = Callable[[int, str], None]
CancelCheck = Callable[[], bool]


def _load_trace_signals_in_range(
    db: Session,
    *,
    config_id: int,
    start_date: str,
    end_date: str,
    min_score: float,
    market_type: str = "CN",
    stock_codes: Optional[Sequence[str]] = None,
    cn_board_segments: Optional[Sequence[str]] = None,
    signal_types: Optional[Sequence[str]] = None,
) -> List[Dict[str, Any]]:
    from backend_api.models import SMCSignalTrace
    from .trace_store import row_to_dict

    d0 = date.fromisoformat(str(start_date)[:10])
    d1 = date.fromisoformat(str(end_date)[:10])
    q = db.query(SMCSignalTrace).filter(
        SMCSignalTrace.config_id == int(config_id),
        SMCSignalTrace.market_type == market_type,
        SMCSignalTrace.trade_date >= d0,
        SMCSignalTrace.trade_date <= d1,
        SMCSignalTrace.code != SMC_TRACE_SCANNED_MARKER,
        SMCSignalTrace.entry_signal.is_(True),
        SMCSignalTrace.score >= float(min_score),
    )
    if stock_codes:
        q = q.filter(SMCSignalTrace.code.in_(list(stock_codes)))
    if signal_types:
        q = q.filter(SMCSignalTrace.signal_type.in_(list(signal_types)))
    rows = q.order_by(SMCSignalTrace.trade_date.asc(), SMCSignalTrace.score.desc()).all()
    items = [row_to_dict(r) for r in rows]
    if cn_board_segments:
        allowed = set(filter_codes_by_cn_segments([it["code"] for it in items], cn_board_segments))
        items = [it for it in items if it["code"] in allowed]
    return items


def _bearish_choch_dates_for_bars(
    qfq_bars: Sequence[Dict[str, Any]],
    *,
    fractal: int = 2,
    eval_dates: Optional[Set[str]] = None,
) -> Set[str]:
    """扫描看跌 CHOCH 日期集合，供 structure_exit 降级路径离场判定。

    smc_engine 内部已通过 confirm_right 等待分形确认，事件 bar_date 即为确认破位当日，
    不得再次偏移 +fractal。当传入 eval_dates 时，按日期截断 K 线逐日现算（无未来函数），
    以严格对齐 smc_structure_events 点时表口径。
    """
    if len(qfq_bars) < 12:
        return set()
    bars_list = list(qfq_bars)
    if eval_dates:
        out: Set[str] = set()
        for idx, b in enumerate(bars_list):
            dt = str(b.get("date") or "")[:10]
            if not dt or dt not in eval_dates or idx + 1 < 12:
                continue
            window_bars = bars_list[max(0, idx + 1 - 180) : idx + 1]
            ms = analyze_market_structure(
                window_bars,
                max_bars=len(window_bars),
                fractal_left=fractal,
                fractal_right=fractal,
                max_points=24,
                period="daily",
                max_events=None,
            )
            smc = ms.get("smc") if isinstance(ms.get("smc"), dict) else {}
            events = smc.get("events") if isinstance(smc.get("events"), list) else []
            for ev in events:
                if (
                    isinstance(ev, dict)
                    and str(ev.get("event_key") or "") == "choch_bearish"
                    and str(ev.get("bar_date") or "")[:10] == dt
                ):
                    out.add(dt)
                    break
        return out

    ms = analyze_market_structure(
        bars_list,
        max_bars=max(len(bars_list), 180),
        fractal_left=fractal,
        fractal_right=fractal,
        max_points=24,
        period="daily",
        max_events=None,
    )
    smc = ms.get("smc") if isinstance(ms.get("smc"), dict) else {}
    events = smc.get("events") if isinstance(smc.get("events"), list) else []
    out: Set[str] = set()
    for ev in events:
        if isinstance(ev, dict) and str(ev.get("event_key") or "") == "choch_bearish":
            bd = str(ev.get("bar_date") or "")[:10]
            if bd:
                out.add(bd)
    return out


class SMCBacktestRunner:
    """SMC 策略历史回测执行器（低内存分批，零前视偏差）。"""

    def run(
        self,
        db: Session,
        *,
        start_date: str,
        end_date: str,
        strategy_config_id: Optional[int] = None,
        config_override: Optional[Dict[str, Any]] = None,
        exit_mode: str = "structure_exit",
        target_pct: float = 0.10,
        horizon_days: int = 20,
        min_score: Optional[float] = None,
        use_trace: bool = True,
        entry_price_mode: str = "next_open",
        market_type: str = "CN",
        stock_codes: Optional[Sequence[str]] = None,
        cn_board_segments: Optional[Sequence[str]] = None,
        signal_types: Optional[Sequence[str]] = None,
        batch_size: int = 150,
        progress_cb: Optional[ProgressCb] = None,
        cancel_check: Optional[CancelCheck] = None,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        s_date = str(start_date)[:10]
        e_date = str(end_date)[:10]
        if s_date > e_date:
            s_date, e_date = e_date, s_date

        cm = SMCConfigManager()
        loader = SMCDataLoader()
        cfg_row = (
            cm.get_config_row(db, int(strategy_config_id))
            if strategy_config_id is not None
            else cm.get_default_config_row(db)
        )
        base_params = (
            cfg_row.config_params
            if (cfg_row is not None and isinstance(cfg_row.config_params, dict))
            else DEFAULT_SMC_CONFIG
        )
        cfg = deep_merge_config(cm.merge_config(base_params), config_override)
        score_floor = float(min_score) if min_score is not None else float(cfg.get("min_score") or 70.0)
        sig_type_set = {str(x).strip() for x in (signal_types or []) if str(x).strip()}

        # 1) 获取信号列表（优先 trace 缓存，无覆盖或 use_trace=False 时实时分批扫描）
        signals: List[Dict[str, Any]] = []
        signal_source = "live_scan"
        if use_trace and cfg_row is not None:
            cached = _load_trace_signals_in_range(
                db,
                config_id=int(cfg_row.id),
                start_date=s_date,
                end_date=e_date,
                min_score=score_floor,
                market_type=market_type,
                stock_codes=stock_codes,
                cn_board_segments=cn_board_segments,
                signal_types=signal_types,
            )
            if cached:
                signals = [r for r in cached if filter_signal_row_by_config(r, cfg)]
                signal_source = "trace_cache"

        if not signals:
            target_dates = loader.trading_dates(db, s_date, e_date, market_type=market_type)
            codes = loader.list_universe_codes(
                db,
                start_date=s_date,
                end_date=e_date,
                market_type=market_type,
                stock_codes=stock_codes,
                cn_board_segments=cn_board_segments,
            )
            bs = max(20, int(batch_size or 150))
            total_codes = len(codes)
            for i in range(0, total_codes, bs):
                if cancel_check and cancel_check():
                    return {"cancelled": True, "summary": None, "trades": [], "csv_bytes": b""}
                chunk = codes[i : i + bs]
                by_code, names, factors_map = loader.preload_chunk(
                    db,
                    codes=chunk,
                    start_date=s_date,
                    end_date=e_date,
                    market_type=market_type,
                )
                weekly_bear_map = loader.preload_weekly_bear_dates(
                    db,
                    codes=chunk,
                    target_dates=target_dates,
                    market_type=market_type,
                )
                for code in chunk:
                    raw_bars = by_code.get(code) or []
                    if not raw_bars:
                        continue
                    rows = evaluate_range(
                        raw_bars,
                        target_dates,
                        code=code,
                        name=names.get(code) or "",
                        factors=factors_map.get(code),
                        config=cfg,
                        weekly_bear_dates=weekly_bear_map.get(code),
                    )
                    for r in rows:
                        if not r.get("entry_signal"):
                            continue
                        if float(r.get("score") or 0.0) < score_floor:
                            continue
                        if sig_type_set and str(r.get("signal_type") or "") not in sig_type_set:
                            continue
                        signals.append(r)
                if progress_cb:
                    done = min(i + len(chunk), total_codes)
                    progress_cb(min(55, int(done * 55 / max(1, total_codes))), f"扫描信号 {done}/{total_codes}")
                del by_code, factors_map
                gc.collect()
        else:
            if progress_cb:
                progress_cb(55, f"从预计算缓存加载 {len(signals)} 条买点信号")

        # 1.5) 大盘指数环境闸门（如配置 index_gate.enabled=True：仅允许指数站上 MA_N 的交易日开仓）
        idx_gate_cfg = cfg.get("index_gate") if isinstance(cfg.get("index_gate"), dict) else {}
        skipped_index_gate = 0
        if bool(idx_gate_cfg.get("enabled")):
            idx_code = str(idx_gate_cfg.get("index_code") or "000001").strip()
            idx_ma = int(idx_gate_cfg.get("ma_period") or 20)
            pass_dates = loader.index_gate_pass_dates(
                db,
                start_date=s_date,
                end_date=e_date,
                index_code=idx_code,
                ma_period=idx_ma,
            )
            if pass_dates is not None:
                before_n = len(signals)
                signals = [
                    s for s in signals if str(s.get("trade_date") or "")[:10] in pass_dates
                ]
                skipped_index_gate = before_n - len(signals)

        # 2) 按股票分批加载未来持仓 K 线并模拟出场
        signals_by_code: Dict[str, List[Dict[str, Any]]] = {}
        for sig in signals:
            c = str(sig.get("code") or "").strip()
            if c:
                signals_by_code.setdefault(c, []).append(sig)

        hit_codes = sorted(signals_by_code.keys())
        future_end = (date.fromisoformat(e_date) + timedelta(days=max(45, int(horizon_days) * 2 + 15))).isoformat()
        trades: List[Dict[str, Any]] = []
        skipped_overlap = 0
        skipped_unfillable_limit_up = 0
        market_regime_map = loader.preload_market_regime(
            db,
            start_date=s_date,
            end_date=e_date,
            market_type=market_type,
        )
        bs = max(20, int(batch_size or 150))
        total_hit = len(hit_codes)
        fractal = int(cfg.get("fractal") or 2)

        for i in range(0, total_hit, bs):
            if cancel_check and cancel_check():
                return {"cancelled": True, "summary": None, "trades": [], "csv_bytes": b""}
            chunk = hit_codes[i : i + bs]
            by_code, _names, factors_map = loader.preload_chunk(
                db,
                codes=chunk,
                start_date=s_date,
                end_date=future_end,
                market_type=market_type,
            )
            pit_bear_choch_map, pit_covered_codes = (
                loader.preload_daily_bearish_choch_dates(
                    db,
                    codes=chunk,
                    start_date=s_date,
                    end_date=future_end,
                    market_type=market_type,
                )
                if exit_mode == "structure_exit"
                else ({}, set())
            )
            for code in chunk:
                raw_bars = by_code.get(code) or []
                if not raw_bars:
                    continue
                code_factors = factors_map.get(code)
                raw_dates = [str(b["date"])[:10] for b in raw_bars]

                code_signals = sorted(
                    signals_by_code.get(code) or [],
                    key=lambda s: (str(s.get("trade_date") or "")[:10], -float(s.get("score") or 0.0)),
                )
                active_exit_date: Optional[str] = None

                for sig in code_signals:
                    sd = str(sig.get("trade_date") or "")[:10]
                    raw_idx = bisect.bisect_left(raw_dates, sd)
                    if raw_idx >= len(raw_bars) or raw_dates[raw_idx] != sd:
                        continue
                    if raw_idx + 1 >= len(raw_bars):
                        continue

                    # P0-6 净化：仅对本笔交易局部窗口按「窗口末日」做点时前复权，
                    # 严禁锚定到整个回测区间末日导致未来除权因子改写历史持仓价格。
                    win_lo = max(0, raw_idx - (180 if (exit_mode == "structure_exit" and code not in pit_covered_codes) else 26))
                    win_hi = min(len(raw_bars), raw_idx + max(1, int(horizon_days or 20)) + 3)
                    local_raw = raw_bars[win_lo:win_hi]
                    trade_asof_d = date.fromisoformat(str(local_raw[-1]["date"])[:10])
                    qfq_bars, _ = loader.apply_qfq_asof(local_raw, code_factors, trade_asof_d)
                    qfq_dates = [str(b["date"])[:10] for b in qfq_bars]
                    idx = raw_idx - win_lo

                    if entry_price_mode == "next_open":
                        # A股盘后出信号、次日(T+1)开盘买入，且买入当日不可卖出，最早于 T+2 起检查出场
                        if idx + 2 >= len(qfq_bars):
                            continue
                        next_bar = qfq_bars[idx + 1]
                        if unfillable_limit_up(code, qfq_bars[idx]["close"], next_bar):
                            skipped_unfillable_limit_up += 1
                            continue
                        entry_px = float(next_bar.get("open") or next_bar.get("close") or 0.0)
                        entry_dt = qfq_dates[idx + 1]
                        future = qfq_bars[idx + 2 :]
                        closes_before = [float(b["close"]) for b in qfq_bars[max(0, idx - 24) : idx + 2]]
                    else:
                        if idx > 0 and unfillable_limit_up(code, qfq_bars[idx - 1]["close"], qfq_bars[idx]):
                            skipped_unfillable_limit_up += 1
                            continue
                        entry_px = float(qfq_bars[idx]["close"])
                        entry_dt = sd
                        future = qfq_bars[idx + 1 :]
                        closes_before = [float(b["close"]) for b in qfq_bars[max(0, idx - 25) : idx + 1]]
                    if entry_px <= 0:
                        continue

                    # 持仓周期内禁止同标的重复开新仓（新入场日须严格晚于上一笔出场日）
                    if active_exit_date is not None and entry_dt <= active_exit_date:
                        skipped_overlap += 1
                        continue

                    if exit_mode == "structure_exit":
                        if code in pit_covered_codes:
                            bear_dates = pit_bear_choch_map.get(code) or set()
                        else:
                            eval_dates_set = {
                                str(b.get("date") or "")[:10]
                                for b in future[: max(1, int(horizon_days or 20))]
                                if b.get("date")
                            }
                            bear_dates = _bearish_choch_dates_for_bars(
                                qfq_bars,
                                fractal=fractal,
                                eval_dates=eval_dates_set,
                            )
                    else:
                        bear_dates = set()

                    # 若前复权锚点与信号日存在微小比例差异，同步缩放 stop_loss / tp1 / tp2
                    sig_close = float(sig.get("close") or sig.get("close_price") or 0.0)
                    ratio = (float(qfq_bars[idx]["close"]) / sig_close) if sig_close > 0 else 1.0
                    sl = (float(sig["stop_loss"]) * ratio) if sig.get("stop_loss") is not None else None
                    tp1 = (float(sig["tp1"]) * ratio) if sig.get("tp1") is not None else None
                    tp2 = (float(sig["tp2"]) * ratio) if sig.get("tp2") is not None else None

                    sim = simulate_trade_exit(
                        future,
                        entry_price=entry_px,
                        stop_loss=sl,
                        tp1=tp1,
                        tp2=tp2,
                        exit_mode=exit_mode,
                        target_pct=target_pct,
                        horizon_days=horizon_days,
                        closes_before=closes_before,
                        bearish_choch_dates=bear_dates,
                        config=cfg,
                        code=code,
                        name=sig.get("name"),
                    )
                    if not sim.get("closed"):
                        continue

                    exit_dt_str = str(sim.get("exit_date") or "")[:10]
                    if exit_dt_str:
                        active_exit_date = exit_dt_str

                    sig_detail = sig.get("detail") if isinstance(sig.get("detail"), dict) else {}
                    disp = sig_detail.get("displacement") if isinstance(sig_detail.get("displacement"), dict) else {}
                    pd_meta = sig_detail.get("premium_discount") if isinstance(sig_detail.get("premium_discount"), dict) else {}
                    trades.append(
                        {
                            "code": code,
                            "name": sig.get("name") or "",
                            "signal_date": sd,
                            "signal_type": sig.get("signal_type"),
                            "score": sig.get("score"),
                            "trade_grade": sig.get("trade_grade"),
                            "entry_date": entry_dt,
                            "entry_price": round(entry_px, 2),
                            "exit_date": sim.get("exit_date"),
                            "exit_price": sim.get("exit_price"),
                            "exit_reason": sim.get("exit_reason"),
                            "return_pct": sim.get("return_pct"),
                            "max_up_pct": sim.get("max_up_pct"),
                            "max_drawdown_pct": sim.get("max_drawdown_pct"),
                            "hold_days": sim.get("hold_days"),
                            "is_win": sim.get("is_win"),
                            "detail": {
                                "sweep_resonance": bool(sig.get("sweep_resonance")),
                                "idm_detected": bool(sig.get("idm_detected")),
                                "retest_pattern": sig.get("retest_pattern"),
                                "rr_grade": sig.get("rr_grade")
                                or (sig_detail.get("trade_plan") or {}).get("rr_grade"),
                                "displacement_kind": disp.get("kind") or "none",
                                "pd_zone": sig.get("pd_zone") or pd_meta.get("zone") or "unknown",
                                "pd_position_pct": sig.get("pd_position_pct")
                                if sig.get("pd_position_pct") is not None
                                else pd_meta.get("position_pct"),
                                "weekly_bear": bool(sig.get("weekly_bear")),
                                "ob_volume_confirmed": bool(sig_detail.get("ob_volume_confirmed")),
                                "ob_wide_zone": bool(sig_detail.get("ob_wide_zone")),
                                "zone_limit_locked": bool(sig_detail.get("zone_limit_locked")),
                                "market_regime": sig_detail.get("market_regime")
                                or market_regime_map.get(sd)
                                or "unknown",
                                "tp1_reached": bool(sim.get("tp1_reached")),
                            },
                        }
                    )

            if progress_cb:
                done = min(i + len(chunk), total_hit)
                pct = 55 + int(done * 40 / max(1, total_hit))
                progress_cb(min(95, pct), f"模拟持仓出场 {done}/{total_hit}")
            del by_code, factors_map
            gc.collect()

        elapsed = round(time.perf_counter() - t0, 2)
        summary = build_factor_report(
            trades,
            meta={
                "start_date": s_date,
                "end_date": e_date,
                "exit_mode": exit_mode,
                "entry_price_mode": entry_price_mode,
                "target_pct": float(target_pct),
                "horizon_days": int(horizon_days),
                "min_score": score_floor,
                "signal_source": signal_source,
                "signal_count": len(signals),
                "skipped_overlap_signals": skipped_overlap,
                "skipped_unfillable_limit_up": skipped_unfillable_limit_up,
                "skipped_index_gate_signals": skipped_index_gate,
                "index_gate": idx_gate_cfg if bool(idx_gate_cfg.get("enabled")) else None,
                "elapsed_sec": elapsed,
            },
        )
        csv_bytes = export_trades_csv_bytes(trades)
        if progress_cb:
            progress_cb(100, f"回测完成：{len(trades)} 笔交易，耗时 {elapsed}s")
        return {
            "cancelled": False,
            "summary": summary,
            "trades": trades,
            "csv_bytes": csv_bytes,
        }
