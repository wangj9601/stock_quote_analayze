# -*- coding: utf-8 -*-
"""SMC 独立策略引擎：单票评估（evaluate_one）、多日高速评估（evaluate_range）与分批低内存选股（screen_market）。"""

from __future__ import annotations

import bisect
import gc
import logging
from datetime import date
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy.orm import Session

from .config import DEFAULT_SMC_CONFIG, SMC_SETUP, deep_merge_config
from .data_loader import SMCDataLoader, is_st_name, norm_stock_code
from .entry_detector import detect_entry
from .setup_detector import detect_setup

logger = logging.getLogger(__name__)

ProgressCb = Callable[[int, int, str], None]
CancelCheck = Callable[[], bool]


def evaluate_one(
    bars: Sequence[Dict[str, Any]],
    *,
    code: str = "",
    name: str = "",
    trade_date: Optional[str] = None,
    config: Optional[Dict[str, Any]] = None,
    weekly_bear: bool = False,
) -> Optional[Dict[str, Any]]:
    """对单只标的截至 trade_date 的正序前复权日线做一次 SMC 策略评估。"""
    if not bars or len(bars) < 10:
        return None
    cfg = deep_merge_config(DEFAULT_SMC_CONFIG, config)
    if bool(cfg.get("exclude_st", True)) and is_st_name(name):
        return None

    setup = detect_setup(
        bars,
        code=code,
        trade_date=trade_date,
        config=cfg,
        weekly_bear=weekly_bear,
    )
    if not setup.get("ok") or not setup.get("setup_ok"):
        return None

    entry = detect_entry(setup, bars, config=cfg)
    if not entry.get("setup_ok"):
        return None

    zone = setup.get("zone") if isinstance(setup.get("zone"), dict) else {}
    plan = setup.get("trade_plan") if isinstance(setup.get("trade_plan"), dict) else {}
    retest = setup.get("retest") if isinstance(setup.get("retest"), dict) else {}
    conf = retest.get("confirmation") if isinstance(retest.get("confirmation"), dict) else {}
    idm = setup.get("idm_hint") if isinstance(setup.get("idm_hint"), dict) else {}
    chain = setup.get("chain") if isinstance(setup.get("chain"), dict) else {}
    event = setup.get("event") if isinstance(setup.get("event"), dict) else {}

    return {
        "code": norm_stock_code(code),
        "name": str(name or ""),
        "trade_date": str(setup.get("asof") or trade_date or "")[:10],
        "signal_type": entry.get("signal_type") or SMC_SETUP,
        "signal_type_label": entry.get("signal_type_label"),
        "setup_ok": True,
        "entry_signal": bool(entry.get("entry_signal")),
        "score": float(entry.get("score") or 0.0),
        "close": setup.get("close"),
        "trade_grade": setup.get("trade_grade"),
        "sweep_resonance": bool(setup.get("sweep_resonance")),
        "idm_detected": bool(idm.get("detected") and idm.get("mode") == "post_sweep_idm"),
        "retest_value": setup.get("retest_value"),
        "retest_pattern": conf.get("pattern"),
        "retest_pattern_label": conf.get("pattern_label"),
        "zone_kind": zone.get("kind"),
        "zone_low": zone.get("low"),
        "zone_high": zone.get("high"),
        "zone_distance_pct": setup.get("zone_distance_pct"),
        "stop_loss": plan.get("stop_loss") if plan.get("valid") else None,
        "tp1": plan.get("tp1") if plan.get("valid") else None,
        "tp2": plan.get("tp2") if plan.get("valid") else None,
        "rr_tp1": plan.get("rr_tp1") if plan.get("valid") else None,
        "rr_tp2": plan.get("rr_tp2") if plan.get("valid") else None,
        "rr_grade": plan.get("rr_grade") if plan.get("valid") else None,
        "risk_pct": plan.get("risk_pct") if plan.get("valid") else None,
        "weekly_bear": bool(weekly_bear),
        "pd_zone": setup.get("pd_zone"),
        "pd_position_pct": setup.get("pd_position_pct"),
        "detail": {
            "weekly_bear": bool(weekly_bear),
            "score_breakdown": entry.get("score_breakdown") or {},
            "event": event,
            "sweep": chain.get("sweep"),
            "displacement": setup.get("displacement"),
            "retest": retest,
            "trade_plan": plan if plan else None,
            "idm_hint": idm,
            "premium_discount": setup.get("premium_discount"),
            "ob_volume_ratio": setup.get("ob_volume_ratio"),
            "ob_volume_confirmed": bool(setup.get("ob_volume_confirmed")),
            "ob_wide_zone": bool(setup.get("ob_wide_zone")),
            "zone_limit_locked": bool(setup.get("zone_limit_locked")),
            "smc_summary": (setup.get("smc") or {}).get("summary"),
        },
    }


def evaluate_range(
    raw_bars: Sequence[Dict[str, Any]],
    dates: Sequence[str],
    *,
    code: str = "",
    name: str = "",
    factors: Optional[Sequence[Tuple[date, float]]] = None,
    config: Optional[Dict[str, Any]] = None,
    weekly_bear_dates: Optional[Set[str]] = None,
) -> List[Dict[str, Any]]:
    """对单只标的按多个交易日截断评点；按分红锚点分段缓存点时前复权，与逐日 evaluate_one 100% 一致。"""
    if not raw_bars or not dates:
        return []
    cfg = deep_merge_config(DEFAULT_SMC_CONFIG, config)
    if bool(cfg.get("exclude_st", True)) and is_st_name(name):
        return []

    loader = SMCDataLoader()
    lookback = int(cfg.get("lookback_bars") or 180)
    dates_all = [str(b.get("date") or "")[:10] for b in raw_bars]
    factor_dates = [fd for fd, _fv in (factors or [])]
    qfq_cache: Dict[int, List[Dict[str, Any]]] = {}
    bear_set = {str(d)[:10] for d in (weekly_bear_dates or set()) if d}

    def _bars_asof(asof_d: date) -> List[Dict[str, Any]]:
        if not factors:
            return list(raw_bars)
        key = bisect.bisect_right(factor_dates, asof_d)
        cached = qfq_cache.get(key)
        if cached is not None:
            return cached
        if key == 0:
            adj = list(raw_bars)
        else:
            adj, _ = loader.apply_qfq_asof(raw_bars, factors[:key], asof_d)
        qfq_cache[key] = adj
        return adj

    out: List[Dict[str, Any]] = []
    for d in dates:
        ds = str(d)[:10]
        pos = bisect.bisect_right(dates_all, ds)
        if pos < 10 or dates_all[pos - 1] != ds:
            continue
        asof_d = date.fromisoformat(ds)
        adj_all = _bars_asof(asof_d)
        sub = adj_all[max(0, pos - lookback) : pos]
        try:
            row = evaluate_one(
                sub,
                code=code,
                name=name,
                trade_date=ds,
                config=cfg,
                weekly_bear=(ds in bear_set),
            )
        except Exception as exc:
            logger.debug("SMC evaluate_range skip %s %s: %s", code, ds, exc)
            continue
        if row is not None:
            out.append(row)
    return out


def screen_market(
    db: Session,
    *,
    trade_date: Optional[str] = None,
    config: Optional[Dict[str, Any]] = None,
    market_type: str = "CN",
    stock_codes: Optional[Sequence[str]] = None,
    cn_board_segments: Optional[Sequence[str]] = None,
    entry_only: bool = True,
    min_score: Optional[float] = None,
    batch_size: int = 150,
    progress_cb: Optional[ProgressCb] = None,
    cancel_check: Optional[CancelCheck] = None,
) -> Dict[str, Any]:
    """低内存分批全市场 SMC 策略扫描（适配阿里云 3.5GB 内存限制）。"""
    cfg = deep_merge_config(DEFAULT_SMC_CONFIG, config)
    loader = SMCDataLoader()
    td = str(trade_date or "")[:10] or loader.latest_trade_date(db, market_type=market_type)
    if not td:
        return {"ok": False, "trade_date": None, "items": [], "screened": 0}

    codes = loader.list_universe_codes(
        db,
        start_date=td,
        end_date=td,
        market_type=market_type,
        stock_codes=stock_codes,
        cn_board_segments=cn_board_segments,
    )
    score_floor = float(min_score) if min_score is not None else float(cfg.get("min_score") or 70.0)
    results: List[Dict[str, Any]] = []
    total_codes = len(codes)
    bs = max(20, int(batch_size or 150))

    for i in range(0, total_codes, bs):
        if cancel_check and cancel_check():
            break
        chunk = codes[i : i + bs]
        by_code, names, factors_map = loader.preload_chunk(
            db,
            codes=chunk,
            start_date=td,
            end_date=td,
            market_type=market_type,
        )
        weekly_bear_map = loader.preload_weekly_bear_dates(
            db,
            codes=chunk,
            target_dates=[td],
            market_type=market_type,
        )
        for code in chunk:
            raw_bars = by_code.get(code) or []
            if not raw_bars:
                continue
            rows = evaluate_range(
                raw_bars,
                [td],
                code=code,
                name=names.get(code) or "",
                factors=factors_map.get(code),
                config=cfg,
                weekly_bear_dates=weekly_bear_map.get(code),
            )
            for r in rows:
                if entry_only and not r.get("entry_signal"):
                    continue
                if float(r.get("score") or 0.0) < score_floor:
                    continue
                results.append(r)

        if progress_cb:
            progress_cb(min(i + len(chunk), total_codes), total_codes, f"已扫描 {min(i + len(chunk), total_codes)}/{total_codes}")
        del by_code, factors_map
        gc.collect()

    results.sort(
        key=lambda r: (
            0 if r.get("entry_signal") else 1,
            -float(r.get("score") or 0.0),
            -float(r.get("rr_tp2") or 0.0),
            str(r.get("code") or ""),
        )
    )
    return {
        "ok": True,
        "trade_date": td,
        "market_type": market_type,
        "screened": total_codes,
        "hit_count": len(results),
        "items": results,
    }
