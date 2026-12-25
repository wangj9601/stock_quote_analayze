# -*- coding: utf-8 -*-
"""CSB 信号定时预计算。

日终/区间入库与版本选股门槛分离：
- 买入层：只写入「买点且 score≥地板分」（默认 50，可用 CSB_PRECOMPUTE_MIN_SCORE /
  配置 precompute_min_score 覆盖）；选股页读侧默认同地板分；回测等可显式传更高
  min_score（版本默认 80）。
- 观察层：用 watch_setup 略宽 SETUP 门槛全市场扫描，按 score 取 TopN（默认 20）
  写入 CSB_SETUP；与已有买点代码去重。扫描占位仍写。
"""

from __future__ import annotations

import copy
import logging
import os
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import func

logger = logging.getLogger(__name__)

_DEFAULT_STORAGE_MIN_SCORE = 50.0
_DEFAULT_WATCH_SETUP_CAP = 20

# 进程内区间刷新进度（与 daemon 线程同进程；多 worker 时仅本 worker 可见）
_TRACE_REFRESH_LOCK = threading.Lock()
_TRACE_REFRESH_STATUS: Dict[int, Dict[str, Any]] = {}


def resolve_csb_watch_setup_cap(cfg: Optional[Dict[str, Any]] = None) -> int:
    """观察层 SETUP 日频封顶。watch_setup.enabled=False 或 cap≤0 则关闭观察写库。"""
    raw_env = (os.getenv("CSB_WATCH_SETUP_CAP") or "").strip()
    if raw_env:
        try:
            return max(0, int(float(raw_env)))
        except (TypeError, ValueError):
            pass
    if not isinstance(cfg, dict):
        return _DEFAULT_WATCH_SETUP_CAP
    watch = cfg.get("watch_setup")
    if isinstance(watch, dict):
        if watch.get("enabled") is False:
            return 0
        if watch.get("cap") is not None:
            try:
                return max(0, int(float(watch.get("cap"))))
            except (TypeError, ValueError):
                pass
    return _DEFAULT_WATCH_SETUP_CAP


def cfg_with_watch_setup(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """观察扫描配置：合并 watch_setup 对 channel/dry_vol 的放宽，min_score=0。"""
    out = copy.deepcopy(cfg or {})
    watch = out.get("watch_setup") if isinstance(out.get("watch_setup"), dict) else {}
    for section in ("channel", "dry_vol"):
        override = watch.get(section) if isinstance(watch.get(section), dict) else None
        if not override:
            continue
        base = out.get(section) if isinstance(out.get(section), dict) else {}
        merged = copy.deepcopy(base)
        merged.update(copy.deepcopy(override))
        out[section] = merged
    out["min_score"] = 0.0
    return out


def select_csb_watch_setup_rows(
    rows: List[Dict[str, Any]],
    *,
    cap: int,
    exclude_codes: Optional[set] = None,
) -> List[Dict[str, Any]]:
    """保留 setup_ok 且非买点的观察行，按 score 降序取 TopN；排除已有买点代码。"""
    if int(cap) <= 0:
        return []
    banned = {str(c).zfill(6) if str(c).isdigit() else str(c) for c in (exclude_codes or set())}
    candidates: List[Dict[str, Any]] = []
    for r in rows or []:
        if not r.get("setup_ok"):
            continue
        if r.get("entry_signal") or r.get("buy_signal"):
            continue
        code = str(r.get("code") or "")
        code_n = code.zfill(6) if code.isdigit() else code
        if code_n in banned or code in banned:
            continue
        row = dict(r)
        row["signal_type"] = "CSB_SETUP"
        row["entry_signal"] = False
        row["buy_signal"] = False
        candidates.append(row)

    def _score(item: Dict[str, Any]) -> float:
        try:
            return float(item.get("score") if item.get("score") is not None else -1)
        except (TypeError, ValueError):
            return -1.0

    candidates.sort(key=_score, reverse=True)
    return candidates[: int(cap)]


def resolve_csb_precompute_storage_min_score(cfg: Optional[Dict[str, Any]] = None) -> float:
    """预计算入库地板分。环境变量优先，其次配置，默认 50。"""
    raw = (os.getenv("CSB_PRECOMPUTE_MIN_SCORE") or "").strip()
    if raw:
        try:
            return max(0.0, float(raw))
        except (TypeError, ValueError):
            pass
    if isinstance(cfg, dict) and cfg.get("precompute_min_score") is not None:
        try:
            return max(0.0, float(cfg.get("precompute_min_score")))
        except (TypeError, ValueError):
            pass
    return _DEFAULT_STORAGE_MIN_SCORE


def cfg_with_precompute_storage_floor(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """扫描用配置：把 min_score 换成入库地板分，其它参数不变。"""
    out = copy.deepcopy(cfg or {})
    out["min_score"] = resolve_csb_precompute_storage_min_score(cfg)
    return out


def filter_csb_rows_for_storage(
    rows: List[Dict[str, Any]],
    *,
    min_score: float,
) -> List[Dict[str, Any]]:
    """保留买点且 score≥地板分的行（与 screen(require_entry=True) 口径一致）。"""
    kept: List[Dict[str, Any]] = []
    floor = float(min_score)
    for r in rows or []:
        if not (r.get("entry_signal") or r.get("buy_signal")):
            continue
        try:
            score = float(r.get("score") if r.get("score") is not None else -1)
        except (TypeError, ValueError):
            score = -1.0
        if score >= floor:
            kept.append(r)
    return kept


def get_csb_trace_refresh_status(config_id: Optional[int] = None) -> Dict[str, Any]:
    """查询区间强制刷新进度。config_id 为空时返回最近一次任务。"""
    with _TRACE_REFRESH_LOCK:
        if config_id is not None:
            st = _TRACE_REFRESH_STATUS.get(int(config_id))
            return dict(st) if st else {"phase": "idle", "config_id": int(config_id)}
        if not _TRACE_REFRESH_STATUS:
            return {"phase": "idle"}
        latest = max(
            _TRACE_REFRESH_STATUS.values(),
            key=lambda x: str(x.get("started_at") or ""),
        )
        return dict(latest)


def _set_csb_trace_refresh_status(config_id: int, **fields: Any) -> None:
    cid = int(config_id)
    with _TRACE_REFRESH_LOCK:
        cur = dict(_TRACE_REFRESH_STATUS.get(cid) or {})
        cur.update(fields)
        cur["config_id"] = cid
        cur["updated_at"] = datetime.now().isoformat(timespec="seconds")
        _TRACE_REFRESH_STATUS[cid] = cur


def begin_csb_trace_refresh_status(
    config_id: int,
    *,
    start_date: str,
    end_date: str,
    purge_first: bool,
) -> tuple[Dict[str, Any], bool]:
    """启动前写入 running。返回 (状态, already_running)。"""
    cid = int(config_id)
    with _TRACE_REFRESH_LOCK:
        cur = _TRACE_REFRESH_STATUS.get(cid)
        if cur and str(cur.get("phase") or "") == "running":
            return dict(cur), True
        st = {
            "phase": "running",
            "config_id": cid,
            "start_date": str(start_date)[:10],
            "end_date": str(end_date)[:10],
            "purge_first": bool(purge_first),
            "progress": 0,
            "message": "已启动，准备删除区间内旧 trace…",
            "purged_rows": 0,
            "precompute_hits": 0,
            "precomputed_days": 0,
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "finished_at": None,
            "error": None,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        _TRACE_REFRESH_STATUS[cid] = st
        return dict(st), False


def _env_bool(key: str, default: bool = True) -> bool:
    raw = (os.getenv(key) or "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "y", "on")


def resolve_csb_trade_date(db) -> str:
    from backend_api.models import HistoricalQuotes

    latest = db.query(func.max(HistoricalQuotes.date)).scalar()
    if latest:
        return latest.strftime("%Y-%m-%d") if hasattr(latest, "strftime") else str(latest)[:10]
    return datetime.now().strftime("%Y-%m-%d")


def list_precompute_config_ids(db) -> List[int]:
    from backend_api.models import CSBStrategyConfig

    rows = (
        db.query(CSBStrategyConfig.id)
        .filter(
            CSBStrategyConfig.is_active.is_(True),
            (
                (CSBStrategyConfig.is_default.is_(True))
                | (CSBStrategyConfig.precompute_enabled.is_(True))
            ),
        )
        .order_by(CSBStrategyConfig.id.asc())
        .all()
    )
    return [int(r[0]) for r in rows]


def run_csb_precompute_for_config(
    config_id: int,
    *,
    trade_date: Optional[str] = None,
    limit: Optional[int] = None,
) -> dict:
    from backend_api.database import SessionLocal
    from backend_core.strategies.csb.config import CSBConfigManager
    from backend_core.strategies.csb.data_loader import CSBDataLoader
    from backend_core.strategies.csb.strategy_engine import CSBStrategyEngine
    from backend_core.strategies.csb.trace_store import mark_date_scanned, upsert_trace_rows

    db = SessionLocal()
    started = datetime.now()
    try:
        cm = CSBConfigManager()
        cm.ensure_default_row(db)
        cfg = cm.get_config(config_id, db=db)
        storage_floor = resolve_csb_precompute_storage_min_score(cfg)
        scan_cfg = cfg_with_precompute_storage_floor(cfg)
        setup_cap = resolve_csb_watch_setup_cap(cfg)
        loader = CSBDataLoader(db)
        date_s = trade_date or resolve_csb_trade_date(db)
        date_s = loader.resolve_effective_trade_date(date_s)
        stocks = loader.list_a_share_candidates(limit=limit)
        # 买入层 + 观察层：CSB_FAST_PRECOMPUTE=1 时单遍扫描（零口径漂移，减少一遍全市场 DB 拉取）
        entry_engine = CSBStrategyEngine(loader, scan_cfg)
        setup_rows: List[Dict[str, Any]] = []
        if _env_bool("CSB_FAST_PRECOMPUTE", True) and hasattr(entry_engine, "screen_entry_and_watch"):
            watch_cfg = cfg_with_watch_setup(cfg) if setup_cap > 0 else None
            hits, watch_hits = entry_engine.screen_entry_and_watch(
                stocks,
                as_of_end_date=date_s,
                entry_config=scan_cfg,
                watch_config=watch_cfg,
            )
            if setup_cap > 0:
                exclude = {str(r.get("code") or "") for r in hits}
                setup_rows = select_csb_watch_setup_rows(
                    watch_hits, cap=setup_cap, exclude_codes=exclude
                )
        else:
            hits = entry_engine.screen(
                stocks, as_of_end_date=date_s, require_entry=True, max_results=0
            )
            if setup_cap > 0:
                watch_cfg = cfg_with_watch_setup(cfg)
                watch_engine = CSBStrategyEngine(loader, watch_cfg)
                watch_hits = watch_engine.screen(
                    stocks,
                    as_of_end_date=date_s,
                    require_entry=False,
                    require_setup=True,
                    max_results=0,
                )
                exclude = {str(r.get("code") or "") for r in hits}
                setup_rows = select_csb_watch_setup_rows(
                    watch_hits, cap=setup_cap, exclude_codes=exclude
                )
        rows_to_write = list(hits) + list(setup_rows)
        written = upsert_trace_rows(db, config_id=config_id, rows=rows_to_write)
        mark_date_scanned(
            db,
            config_id=config_id,
            trade_date=date_s,
            extra={
                "hits": len(hits),
                "entry_hits": len(hits),
                "setup_written": len(setup_rows),
                "setup_cap": setup_cap,
                "candidates": len(stocks),
                "scope": "full_market",
                "written": written,
                "storage_min_score": storage_floor,
                "selection_min_score": cfg.get("min_score"),
            },
        )
        elapsed = (datetime.now() - started).total_seconds()
        logger.info(
            "CSB 预计算完成 config_id=%s date=%s entry=%s setup=%s written=%s floor=%.1f elapsed=%.1fs",
            config_id,
            date_s,
            len(hits),
            len(setup_rows),
            written,
            storage_floor,
            elapsed,
        )
        return {
            "success": True,
            "config_id": config_id,
            "trade_date": date_s,
            "candidates": len(stocks),
            "hits": len(hits),
            "entry_hits": len(hits),
            "setup_written": len(setup_rows),
            "setup_cap": setup_cap,
            "written": written,
            "storage_min_score": storage_floor,
            "selection_min_score": cfg.get("min_score"),
            "elapsed_sec": elapsed,
        }
    except Exception as e:
        logger.exception("CSB 预计算失败 config_id=%s: %s", config_id, e)
        return {"success": False, "config_id": config_id, "error": str(e)}
    finally:
        db.close()


def run_csb_trace_refresh_range(
    config_id: int,
    *,
    start_date: str,
    end_date: str,
    purge_first: bool = True,
    stock_pool: Optional[List[str]] = None,
) -> dict:
    from backend_api.database import SessionLocal
    from backend_core.strategies.csb.backtest_runner import _ensure_trace_for_backtest_range, _trading_dates
    from backend_core.strategies.csb.config import CSBConfigManager
    from backend_core.strategies.csb.data_loader import CSBDataLoader
    from backend_core.strategies.csb.strategy_engine import CSBStrategyEngine
    from backend_core.strategies.csb.trace_store import delete_trace_for_config_in_range

    started = datetime.now()
    cid = int(config_id)
    _set_csb_trace_refresh_status(
        cid,
        phase="running",
        start_date=str(start_date)[:10],
        end_date=str(end_date)[:10],
        purge_first=bool(purge_first),
        progress=1,
        message="删除区间内旧 trace…",
        error=None,
        finished_at=None,
    )
    db = SessionLocal()
    try:
        cm = CSBConfigManager()
        cm.ensure_default_row(db)
        cfg = cm.get_config(cid, db=db)
        storage_floor = resolve_csb_precompute_storage_min_score(cfg)
        scan_cfg = cfg_with_precompute_storage_floor(cfg)
        # 仅删区间内数据；整版清空请用「清空该版本 trace」
        purged = (
            delete_trace_for_config_in_range(
                db,
                config_id=cid,
                start_date=str(start_date)[:10],
                end_date=str(end_date)[:10],
            )
            if purge_first
            else 0
        )
        _set_csb_trace_refresh_status(
            cid,
            purged_rows=purged,
            progress=5,
            message=f"已删除区间内 {purged} 行，开始全市场扫描…",
        )
        dates = _trading_dates(db, start_date, end_date)
        if not dates:
            err = "区间内无交易日"
            _set_csb_trace_refresh_status(
                cid,
                phase="failed",
                progress=100,
                message=err,
                error=err,
                finished_at=datetime.now().isoformat(timespec="seconds"),
            )
            return {"success": False, "error": err, "purged_rows": purged}

        def _progress(pct: int, msg: str) -> None:
            # 删除阶段占 0～5，扫描占 5～99
            mapped = 5 + int(max(0, min(100, pct)) * 0.94)
            _set_csb_trace_refresh_status(cid, progress=mapped, message=msg)

        loader = CSBDataLoader(db)
        # 区间补算按入库地板分落库；选股页默认同地板分读，回测可显式传更高 min_score
        engine = CSBStrategyEngine(loader, scan_cfg)
        meta = _ensure_trace_for_backtest_range(
            db,
            dates=dates,
            config_id=cid,
            cfg=cfg,
            loader=loader,
            engine=engine,
            stock_pool=stock_pool,
            progress_cb=_progress,
            progress_start=0,
            progress_end=100,
        )
        elapsed = (datetime.now() - started).total_seconds()
        result = {
            "success": True,
            "config_id": cid,
            "start_date": str(start_date)[:10],
            "end_date": str(end_date)[:10],
            "purged_rows": purged,
            "elapsed_sec": elapsed,
            **meta,
        }
        _set_csb_trace_refresh_status(
            cid,
            phase="completed",
            progress=100,
            message=(
                f"完成：删除 {purged} 行，补算 {int(meta.get('precomputed_days') or 0)} 日，"
                f"买点 {int(meta.get('precompute_hits') or 0)} 条，耗时 {elapsed:.0f}s"
            ),
            purged_rows=purged,
            precompute_hits=int(meta.get("precompute_hits") or 0),
            precomputed_days=int(meta.get("precomputed_days") or 0),
            finished_at=datetime.now().isoformat(timespec="seconds"),
            error=None,
        )
        return result
    except Exception as e:
        logger.exception("CSB 区间 trace 刷新失败: %s", e)
        _set_csb_trace_refresh_status(
            cid,
            phase="failed",
            progress=100,
            message=f"失败：{e}",
            error=str(e),
            finished_at=datetime.now().isoformat(timespec="seconds"),
        )
        return {"success": False, "error": str(e)}
    finally:
        db.close()


def scheduled_csb_signals_cn(
    *,
    trade_date: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    purge_first: bool = False,
):
    """CSB 信号预计算。

    - 无日期：按日终逻辑跑最新交易日（周末跳过）
    - trade_date：单日重算（含 dual-write）
    - start_date/end_date：按交易日循环 dual-write；可 purge_first 先清区间旧 trace
    """
    from backend_core.data_collectors.workflow.signal_count import pack_signal_runs

    td = (str(trade_date).strip()[:10] if trade_date else "") or None
    sd = (str(start_date).strip()[:10] if start_date else "") or None
    ed = (str(end_date).strip()[:10] if end_date else "") or None
    if sd and not ed:
        ed = sd
    if ed and not sd:
        sd = ed
    if td and not sd and not ed:
        sd = td
        ed = td
    explicit_range = bool(sd or ed or td)

    if not explicit_range and datetime.now().weekday() >= 5:
        return {"skipped": True, "reason": "周末跳过"}
    if not _env_bool("ENABLE_CSB_PRECOMPUTE", True):
        return {"skipped": True, "reason": "ENABLE_CSB_PRECOMPUTE=false"}
    from backend_api.database import SessionLocal

    db = SessionLocal()
    try:
        ids = list_precompute_config_ids(db)
        dates: List[str]
        if explicit_range:
            from backend_core.strategies.csb.backtest_runner import _trading_dates

            dates = _trading_dates(db, sd or ed, ed or sd)  # type: ignore[arg-type]
        else:
            dates = [None]  # type: ignore[list-item]
    finally:
        db.close()

    if not ids:
        return {"skipped": True, "reason": "无预计算版本"}
    if explicit_range and not dates:
        return {"success": False, "error": "区间内无交易日", "results": []}

    parts: List[Dict[str, Any]] = []
    for cid in ids:
        if purge_first and explicit_range and sd and ed:
            from backend_core.strategies.csb.trace_store import (
                delete_trace_for_config_in_range,
            )

            purge_db = SessionLocal()
            try:
                purged = delete_trace_for_config_in_range(
                    purge_db,
                    config_id=cid,
                    start_date=sd,
                    end_date=ed,
                )
            finally:
                purge_db.close()
            logger.info(
                "CSB 区间预计算前清理 config_id=%s %s~%s purged=%s",
                cid,
                sd,
                ed,
                purged,
            )
        for day in dates:
            parts.append(
                run_csb_precompute_for_config(
                    cid,
                    trade_date=day,
                )
            )
    packed = pack_signal_runs(parts)
    if explicit_range:
        packed["start_date"] = sd
        packed["end_date"] = ed
        packed["trade_dates"] = [d for d in dates if d]
        packed["purge_first"] = bool(purge_first)
    return packed
