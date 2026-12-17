# -*- coding: utf-8 -*-
"""SMC 独立策略定时预计算与历史区间补算（低内存分批 + 短连接，适配阿里云 3.5GB）。

入库分层口径（对齐 CSB）：
- 买入层：entry_signal=True 且 score >= precompute_min_score（默认 50.0）；
- 观察层：SMC_SETUP 按 score 降序取每日 TopN（默认 30），与当日买点代码去重；
- 扫描占位：每个扫描完成的交易日写入 __SCANNED__ 占位行。
"""

from __future__ import annotations

import gc
import logging
import os
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from .config import SMC_SETUP, SMCConfigManager
from .data_loader import SMCDataLoader
from .signal_storage import (
    delete_stale_date_traces,
    mark_date_scanned,
    purge_trace_range,
    upsert_signal_traces,
)
from .strategy_engine import evaluate_range

logger = logging.getLogger(__name__)

_DEFAULT_STORAGE_MIN_SCORE = 50.0
_DEFAULT_WATCH_SETUP_CAP = 30
_DEFAULT_BATCH_SIZE = 150

_TRACE_REFRESH_LOCK = threading.Lock()
_TRACE_REFRESH_STATUS: Dict[int, Dict[str, Any]] = {}


def resolve_smc_storage_min_score(cfg: Optional[Dict[str, Any]] = None) -> float:
    raw = (os.getenv("SMC_PRECOMPUTE_MIN_SCORE") or "").strip()
    if raw:
        try:
            return max(0.0, float(raw))
        except ValueError:
            pass
    if isinstance(cfg, dict) and cfg.get("precompute_min_score") is not None:
        try:
            return max(0.0, float(cfg["precompute_min_score"]))
        except (TypeError, ValueError):
            pass
    return _DEFAULT_STORAGE_MIN_SCORE


def resolve_smc_watch_setup_cap(cfg: Optional[Dict[str, Any]] = None) -> int:
    raw = (os.getenv("SMC_WATCH_SETUP_CAP") or "").strip()
    if raw:
        try:
            return max(0, int(float(raw)))
        except ValueError:
            pass
    if isinstance(cfg, dict) and cfg.get("watch_setup_cap") is not None:
        try:
            return max(0, int(float(cfg["watch_setup_cap"])))
        except (TypeError, ValueError):
            pass
    return _DEFAULT_WATCH_SETUP_CAP


def list_precompute_config_ids(db: Session) -> List[int]:
    cm = SMCConfigManager()
    rows = cm.list_configs(db, active_only=True)
    enabled = [int(r.id) for r in rows if bool(r.precompute_enabled)]
    if enabled:
        return enabled
    default_row = cm.ensure_default_config(db)
    return [int(default_row.id)]


def begin_smc_trace_refresh_status(config_id: int, *, start_date: str, end_date: str) -> Dict[str, Any]:
    now = datetime.now().isoformat(timespec="seconds")
    st = {
        "config_id": int(config_id),
        "status": "running",
        "start_date": start_date,
        "end_date": end_date,
        "progress": 0,
        "message": "正在初始化预计算...",
        "started_at": now,
        "updated_at": now,
        "finished_at": None,
        "summary": None,
        "error": None,
    }
    with _TRACE_REFRESH_LOCK:
        _TRACE_REFRESH_STATUS[int(config_id)] = st
    return dict(st)


def _update_refresh_status(config_id: int, **kwargs: Any) -> None:
    with _TRACE_REFRESH_LOCK:
        st = _TRACE_REFRESH_STATUS.get(int(config_id))
        if not st:
            return
        st.update(kwargs)
        st["updated_at"] = datetime.now().isoformat(timespec="seconds")


def get_smc_trace_refresh_status(config_id: int) -> Optional[Dict[str, Any]]:
    with _TRACE_REFRESH_LOCK:
        st = _TRACE_REFRESH_STATUS.get(int(config_id))
        return dict(st) if st else None


def _select_day_rows_for_storage(
    day_rows: Sequence[Dict[str, Any]],
    *,
    storage_floor: float,
    watch_cap: int,
) -> Tuple[List[Dict[str, Any]], int, int]:
    """按买入地板分 + 观察 TopN 筛选当日入库信号，并返回 (最终入库列表, 买点数, 观察数)。"""
    buys = [
        r
        for r in day_rows
        if bool(r.get("entry_signal")) and float(r.get("score") or 0.0) >= storage_floor
    ]
    buys.sort(key=lambda r: (-float(r.get("score") or 0.0), str(r.get("code") or "")))
    buy_codes = {str(r.get("code") or "") for r in buys}

    setups: List[Dict[str, Any]] = []
    if watch_cap > 0:
        cand_setups = [
            r
            for r in day_rows
            if not bool(r.get("entry_signal"))
            and str(r.get("signal_type") or "") == SMC_SETUP
            and str(r.get("code") or "") not in buy_codes
        ]
        cand_setups.sort(key=lambda r: (-float(r.get("score") or 0.0), str(r.get("code") or "")))
        setups = cand_setups[:watch_cap]

    return buys + setups, len(buys), len(setups)


def run_smc_trace_refresh_range(
    config_id: int,
    *,
    start_date: str,
    end_date: str,
    purge_first: bool = True,
    market_type: str = "CN",
    batch_size: int = _DEFAULT_BATCH_SIZE,
    stock_codes: Optional[Sequence[str]] = None,
    db: Optional[Session] = None,
) -> Dict[str, Any]:
    """低内存分批区间补算（也用于单日全市场预计算）。"""
    from backend_api.database import SessionLocal

    t0 = time.perf_counter()
    s_date = str(start_date)[:10]
    e_date = str(end_date)[:10]
    if s_date > e_date:
        s_date, e_date = e_date, s_date

    cm = SMCConfigManager()
    loader = SMCDataLoader()
    own_db = db is None
    sess = db if db is not None else SessionLocal()
    try:
        cfg_row = cm.get_config_row(sess, int(config_id))
        if cfg_row is None:
            raise ValueError(f"SMC 参数版本不存在: {config_id}")
        cfg = cm.merge_config(cfg_row.config_params if isinstance(cfg_row.config_params, dict) else {})
        target_dates = loader.trading_dates(sess, s_date, e_date, market_type=market_type)
        codes = loader.list_universe_codes(
            sess,
            start_date=s_date,
            end_date=e_date,
            market_type=market_type,
            stock_codes=stock_codes,
        )
        if purge_first and target_dates and stock_codes is None:
            purge_trace_range(
                sess,
                config_id=int(config_id),
                start_date=s_date,
                end_date=e_date,
                market_type=market_type,
            )
    finally:
        if own_db:
            sess.close()

    if not target_dates or not codes:
        summary = {
            "ok": True,
            "config_id": int(config_id),
            "start_date": s_date,
            "end_date": e_date,
            "dates": len(target_dates),
            "screened": len(codes),
            "saved": 0,
            "buy_count": 0,
            "setup_count": 0,
            "elapsed_sec": round(time.perf_counter() - t0, 2),
        }
        _update_refresh_status(int(config_id), status="completed", progress=100, summary=summary, finished_at=datetime.now().isoformat(timespec="seconds"))
        return summary

    storage_floor = resolve_smc_storage_min_score(cfg)
    watch_cap = resolve_smc_watch_setup_cap(cfg)
    by_day_raw: Dict[str, List[Dict[str, Any]]] = {td: [] for td in target_dates}

    bs = max(20, int(batch_size or _DEFAULT_BATCH_SIZE))
    total_codes = len(codes)
    for start_i in range(0, total_codes, bs):
        chunk = codes[start_i : start_i + bs]
        r_sess = db if db is not None else SessionLocal()
        try:
            by_code, names, factors_map = loader.preload_chunk(
                r_sess,
                codes=chunk,
                start_date=s_date,
                end_date=e_date,
                market_type=market_type,
            )
            weekly_bear_map = loader.preload_weekly_bear_dates(
                r_sess,
                codes=chunk,
                target_dates=target_dates,
                market_type=market_type,
            )
        finally:
            if own_db:
                r_sess.close()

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
                td_k = str(r.get("trade_date") or "")[:10]
                if td_k in by_day_raw:
                    by_day_raw[td_k].append(r)

        done_n = min(start_i + len(chunk), total_codes)
        pct = min(95, int(done_n * 95 / max(1, total_codes)))
        _update_refresh_status(
            int(config_id),
            progress=pct,
            message=f"已扫描 {done_n}/{total_codes} 只标的",
        )
        del by_code, factors_map
        gc.collect()

    total_saved = 0
    total_buys = 0
    total_setups = 0
    w_sess = db if db is not None else SessionLocal()
    try:
        for td in target_dates:
            selected, n_buy, n_setup = _select_day_rows_for_storage(
                by_day_raw.get(td) or [],
                storage_floor=storage_floor,
                watch_cap=watch_cap,
            )
            if selected:
                total_saved += upsert_signal_traces(
                    w_sess,
                    selected,
                    config_id=int(config_id),
                    trade_date=td,
                    market_type=market_type,
                )
            if not purge_first and stock_codes is None:
                keep_keys = [(str(r["code"]), str(r["signal_type"])) for r in selected]
                delete_stale_date_traces(
                    w_sess,
                    trade_date=td,
                    config_id=int(config_id),
                    keep_keys=keep_keys,
                    market_type=market_type,
                )
            if stock_codes is None:
                mark_date_scanned(w_sess, trade_date=td, config_id=int(config_id), market_type=market_type)
            total_buys += n_buy
            total_setups += n_setup
    finally:
        if own_db:
            w_sess.close()

    summary = {
        "ok": True,
        "config_id": int(config_id),
        "start_date": s_date,
        "end_date": e_date,
        "dates": len(target_dates),
        "screened": total_codes,
        "saved": total_saved,
        "buy_count": total_buys,
        "setup_count": total_setups,
        "storage_min_score": storage_floor,
        "watch_setup_cap": watch_cap,
        "elapsed_sec": round(time.perf_counter() - t0, 2),
    }
    _update_refresh_status(
        int(config_id),
        status="completed",
        progress=100,
        message=f"完成：买点 {total_buys} 条，观察 {total_setups} 条",
        summary=summary,
        finished_at=datetime.now().isoformat(timespec="seconds"),
    )
    logger.info("SMC 策略预计算完成: %s", summary)
    return summary


def run_smc_precompute_for_config(
    config_id: int,
    *,
    trade_date: Optional[str] = None,
    market_type: str = "CN",
    batch_size: int = _DEFAULT_BATCH_SIZE,
    stock_codes: Optional[Sequence[str]] = None,
    db: Optional[Session] = None,
) -> Dict[str, Any]:
    """单日预计算入口。"""
    from backend_api.database import SessionLocal

    loader = SMCDataLoader()
    td = str(trade_date or "")[:10]
    if not td:
        own = db is None
        sess = db if db is not None else SessionLocal()
        try:
            td = loader.latest_trade_date(sess, market_type=market_type) or ""
        finally:
            if own:
                sess.close()
    if not td:
        return {"ok": False, "error": "no_trade_date", "saved": 0}
    return run_smc_trace_refresh_range(
        config_id,
        start_date=td,
        end_date=td,
        purge_first=False,
        market_type=market_type,
        batch_size=batch_size,
        stock_codes=stock_codes,
        db=db,
    )


def scheduled_smc_signals_cn(
    *,
    trade_date: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    purge_first: bool = False,
    batch_size: int = _DEFAULT_BATCH_SIZE,
    db: Optional[Session] = None,
) -> Dict[str, Any]:
    """定时工作流主入口：对所有启用 precompute_enabled 的 SMC 参数版本执行日终/区间预计算。"""
    from backend_api.database import SessionLocal

    own = db is None
    sess = db if db is not None else SessionLocal()
    try:
        config_ids = list_precompute_config_ids(sess)
    finally:
        if own:
            sess.close()

    results: List[Dict[str, Any]] = []
    total_saved = 0
    total_buys = 0
    total_setups = 0
    for cid in config_ids:
        if start_date or end_date:
            s = str(start_date or end_date)[:10]
            e = str(end_date or start_date)[:10]
            res = run_smc_trace_refresh_range(
                cid,
                start_date=s,
                end_date=e,
                purge_first=purge_first,
                market_type="CN",
                batch_size=batch_size,
                db=db,
            )
        else:
            res = run_smc_precompute_for_config(
                cid,
                trade_date=trade_date,
                market_type="CN",
                batch_size=batch_size,
                db=db,
            )
        results.append(res)
        total_saved += int(res.get("saved") or 0)
        total_buys += int(res.get("buy_count") or 0)
        total_setups += int(res.get("setup_count") or 0)

    return {
        "ok": True,
        "configs": config_ids,
        "count": total_saved,
        "buy_count": total_buys,
        "setup_count": total_setups,
        "results": results,
    }
