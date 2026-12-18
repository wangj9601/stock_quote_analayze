"""RPE 日终预计算。扫描口径读配置 scan.board_kind。"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


def _signal_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """只保留补涨/领涨。区间内无信号成分不落库。"""
    return [r for r in rows if r.get("signal_type") or r.get("entry_signal")]


def _qfq_factor_drop_note(
    dropped: int, requested: int, *, threshold: float = 0.05
) -> str:
    """缺因子剔除占比说明；超过阈值追加 WARN，供预计算 message 与日志使用。"""
    if int(requested or 0) <= 0:
        return ""
    ratio = float(dropped) / float(requested)
    note = f" qfq_factor_drop={int(dropped)}/{int(requested)}({ratio:.2%})"
    if ratio > float(threshold):
        logger.warning("RPE qfq 缺因子剔除占比超过 5%%: %s", note.strip())
        note += " WARN>5%"
    return note


def _preload_board_slopes(
    db,
    board_codes: List[str],
    *,
    board_kind: str,
    trade_date: str,
    window: int,
    short_window: int,
) -> Optional[Dict[str, Dict[str, Any]]]:
    """一次读出 60 日与短窗斜率；缺失的板合并现算。失败返回 None，调用方改逐板解析。"""
    try:
        from backend_core.board_metrics.sector_slope_store import (
            load_board_sector_slopes,
            refresh_board_sector_slopes,
        )

        kind = str(board_kind or "concept")
        stored60 = load_board_sector_slopes(
            db, board_codes, board_kind=kind, asof_date=trade_date, window=window
        )
        stored_s = load_board_sector_slopes(
            db, board_codes, board_kind=kind, asof_date=trade_date, window=short_window
        )
        missing = [
            c
            for c in board_codes
            if (stored60.get(c) or {}).get("sector_slope") is None
            or (stored_s.get(c) or {}).get("sector_slope") is None
        ]
        if missing:
            refresh_board_sector_slopes(
                db,
                board_kind=kind,
                board_codes=missing,
                end_date=trade_date,
                window=window,
                commit=True,
            )
            stored60 = load_board_sector_slopes(
                db, board_codes, board_kind=kind, asof_date=trade_date, window=window
            )
            stored_s = load_board_sector_slopes(
                db, board_codes, board_kind=kind, asof_date=trade_date, window=short_window
            )
        out: Dict[str, Dict[str, Any]] = {}
        for c in board_codes:
            r60 = stored60.get(c) or {}
            rs = stored_s.get(c) or {}
            out[c] = {
                "sector_slope": r60.get("sector_slope"),
                "slope_r2": r60.get("slope_r2"),
                "slope_short": rs.get("sector_slope"),
            }
        return out
    except Exception as e:
        logger.warning("RPE slope preload skipped: %s", e)
        try:
            db.rollback()
        except Exception:
            pass
        return None


def _refresh_open_position_z(db, engine, *, config_id: int, trade_date: str, cfg: Dict[str, Any]) -> int:
    """对观察池与未平仓正式交易补算当日 Z（含 in_band），写入 trace。"""
    from backend_api.models import RPEFormalTrade, RPETradeObserveStock

    from .signal_storage import upsert_signal_traces

    pairs = set()
    try:
        for r in db.query(RPETradeObserveStock).all():
            code = str(getattr(r, "code", "") or "").strip()
            snap = getattr(r, "signal_snapshot_json", None) or {}
            sector_id = str((snap or {}).get("sector_id") or "").strip()
            if code:
                pairs.add((code, sector_id))
        for r in db.query(RPEFormalTrade).filter(RPEFormalTrade.status == "open").all():
            code = str(getattr(r, "code", "") or "").strip()
            snap = getattr(r, "last_eval_json", None) or {}
            sector_id = str((snap or {}).get("sector_id") or "").strip()
            if code:
                pairs.add((code, sector_id))
    except Exception as e:
        logger.warning("RPE 持仓 Z 补算列表读取失败: %s", e)
        try:
            db.rollback()
        except Exception:
            pass
        return 0

    saved = 0
    price_adjust = str(cfg.get("price_adjust") or "none")
    for code, sector_id in pairs:
        try:
            kind = str((cfg.get("scan") or {}).get("board_kind") or "industry")
            if not sector_id:
                primary = engine.loader.resolve_primary_board(
                    code,
                    board_kind="industry",
                    allow_fallback=True,
                    pick=str((cfg.get("scan") or {}).get("primary_board_pick") or "most"),
                    min_members=int((cfg.get("scan") or {}).get("min_sector_members", 5) or 5),
                    max_members_by_kind=(cfg.get("scan") or {}).get("max_members_by_kind") or {},
                )
                if not primary:
                    continue
                sector_id = str(primary["board_code"])
                kind = str(primary.get("board_kind") or kind)
                sector_name = str(primary.get("board_name") or sector_id)
            else:
                sector_name = engine.loader.lookup_board_name(sector_id, board_kind=kind) or sector_id
            rows = engine.screen_board(
                sector_id,
                sector_name,
                date=trade_date,
                config=cfg,
                board_kind=kind,
                include_no_signal=True,
                codes_filter={code},
                price_adjust=price_adjust,
            )
            if rows:
                saved += upsert_signal_traces(
                    db, rows, config_id=int(config_id), trade_date=trade_date
                )
        except Exception as e:
            logger.debug("RPE 持仓 Z 补算失败 %s: %s", code, e)
    return saved


def run_rpe_precompute(
    *,
    config_id: Optional[int] = None,
    trade_date: Optional[str] = None,
    max_boards: Optional[int] = None,
    max_results: Optional[int] = None,
) -> Dict[str, Any]:
    """按配置板块口径逐板比价并落库。

    同一股票在不同板块上各写一行（sector_id 区分），不做跨板去重。
    """
    del max_results
    from backend_api.database import SessionLocal

    from backend_core.strategies.precompute_progress import maybe_log_precompute_progress

    from .adj_factor_gate import check_qfq_precompute_gate
    from .config import RPEConfigManager
    from .signal_storage import delete_traces_for_date, upsert_signal_traces
    from .strategy_engine import RPEStrategyEngine

    cm = RPEConfigManager()
    cid = int(config_id) if config_id is not None else cm.get_default_config_id()
    cfg = cm.get_config(cid)
    scan = cfg.get("scan") or {}
    limit = max_boards if max_boards is not None else scan.get("max_boards")
    partial = limit is not None
    kind = str(scan.get("board_kind") or "concept").strip().lower()
    if kind not in ("industry", "concept", "index"):
        kind = "concept"
    price_adjust = str(cfg.get("price_adjust") or "none").strip().lower() or "none"

    db = SessionLocal()
    try:
        engine = RPEStrategyEngine(db_session=db, config=cfg)
        date_s = trade_date or engine.loader.resolve_trade_date()

        if price_adjust == "qfq":
            gate = check_qfq_precompute_gate(db, trade_date=date_s)
            if not gate.get("ok"):
                msg = gate.get("reason") or "adj_factor_cn_daily 未就绪"
                logger.error("RPE qfq 预计算中止 config_id=%s: %s", cid, msg)
                try:
                    from datetime import datetime

                    from backend_api.models import RPEPrecomputeRun

                    db.add(
                        RPEPrecomputeRun(
                            config_id=cid,
                            trade_date=__import__("datetime").datetime.strptime(date_s[:10], "%Y-%m-%d").date(),
                            market="CN",
                            status="failed",
                            stock_count=0,
                            message=msg,
                            created_at=datetime.now(),
                        )
                    )
                    db.commit()
                except Exception:
                    db.rollback()
                return {
                    "ok": False,
                    "config_id": cid,
                    "trade_date": date_s,
                    "error": msg,
                    "board_kind": kind,
                    "price_adjust": price_adjust,
                }

        boards = engine.loader.list_boards(kind, limit=limit)
        filt = getattr(engine.loader, "filter_boards_by_member_cap", None)
        if callable(filt):
            filtered = filt(boards, kind, scan)
            if isinstance(filtered, list):
                boards = filtered
        logger.info(
            "RPE precompute start config_id=%s date=%s kind=%s boards=%s partial=%s adjust=%s",
            cid,
            date_s,
            kind,
            len(boards),
            partial,
            price_adjust,
        )
        if not boards:
            return {
                "ok": False,
                "config_id": cid,
                "trade_date": date_s,
                "error": f"未找到同花顺{kind}板块",
                "board_kind": kind,
            }

        sector_ids = [str(b.get("board_code") or "").strip() for b in boards]
        sector_ids = [s for s in sector_ids if s]

        members_by_board = None
        load_grouped = getattr(engine.loader, "load_board_members_grouped", None)
        if callable(load_grouped):
            grouped = load_grouped(kind)
            if isinstance(grouped, dict) and grouped:
                members_by_board = grouped
        if members_by_board is None and kind == "concept":
            load_members = getattr(engine.loader, "load_concept_members_grouped", None)
            if callable(load_members):
                grouped = load_members()
                if isinstance(grouped, dict) and grouped:
                    members_by_board = grouped
        slope_window = int(cfg.get("sector_slope_window", 60))
        short_window = int(cfg.get("sector_slope_short_window", 20) or 20)
        slope_by_board = _preload_board_slopes(
            db,
            sector_ids,
            board_kind=kind,
            trade_date=date_s,
            window=slope_window,
            short_window=short_window,
        )

        removed = delete_traces_for_date(
            db,
            config_id=cid,
            trade_date=date_s,
            sector_ids=sector_ids if partial else None,
        )

        saved = 0
        screened = 0
        entry_count = 0
        failed_boards = 0
        requested_codes: set[str] = set()
        progress_state: Dict[str, Any] = {"last": 0}
        total_boards = len(boards)
        for idx, board in enumerate(boards, start=1):
            board_code = str(board.get("board_code") or "").strip()
            if not board_code:
                continue
            board_name = str(board.get("board_name") or board_code)
            try:
                screen_kw: Dict[str, Any] = {}
                members = None
                if members_by_board is not None:
                    members = members_by_board.get(board_code, [])
                    screen_kw["members"] = members
                elif price_adjust == "qfq":
                    load_one = getattr(engine.loader, "load_board_members", None)
                    if callable(load_one):
                        loaded = load_one(board_code, board_kind=kind)
                        if isinstance(loaded, list):
                            members = loaded
                            screen_kw["members"] = members
                if slope_by_board is not None:
                    screen_kw["sector_slope"] = slope_by_board.get(board_code)
                if members is not None:
                    for m in members:
                        code = str((m or {}).get("code") or "").strip()
                        if code:
                            requested_codes.add(code)
                rows = engine.screen_board(
                    board_code,
                    board_name,
                    date=date_s,
                    config=cfg,
                    entry_only=False,
                    board_kind=kind,
                    include_no_signal=False,
                    price_adjust=price_adjust,
                    factor_source="auto",
                    refresh_factor=False,
                    **screen_kw,
                )
                rows = _signal_rows(rows)
                if rows:
                    saved += upsert_signal_traces(
                        db, rows, config_id=cid, trade_date=date_s
                    )
            except Exception as e:
                failed_boards += 1
                logger.exception("RPE board %s failed: %s", board_code, e)
                try:
                    db.rollback()
                except Exception:
                    pass
                continue
            screened += len(rows)
            entry_count += sum(1 for r in rows if r.get("entry_signal"))
            maybe_log_precompute_progress(
                logger,
                "RPE",
                idx,
                total_boards,
                state=progress_state,
                every=10,
                extra=f"{kind}板块",
            )

        pos_saved = 0
        try:
            pos_saved = _refresh_open_position_z(
                db, engine, config_id=cid, trade_date=date_s, cfg=cfg
            )
        except Exception as e:
            logger.warning("RPE 持仓 Z 补算跳过: %s", e)

        warn = ""
        dropped_factor = 0
        if price_adjust == "qfq" and requested_codes:
            dropped_set = set()
            getter = getattr(engine.loader, "qfq_dropped_codes", None)
            if callable(getter):
                raw_dropped = getter()
                if isinstance(raw_dropped, (set, list, tuple)):
                    dropped_set = {str(c).strip() for c in raw_dropped if str(c).strip()}
            dropped_factor = len(requested_codes & dropped_set)
            warn = _qfq_factor_drop_note(dropped_factor, len(requested_codes))

        try:
            from datetime import datetime

            from backend_api.models import RPEPrecomputeRun

            db.add(
                RPEPrecomputeRun(
                    config_id=cid,
                    trade_date=datetime.strptime(date_s[:10], "%Y-%m-%d").date(),
                    market="CN",
                    status="completed",
                    stock_count=screened,
                    message=(
                        f"board_kind={kind} adjust={price_adjust} saved={saved} "
                        f"boards={total_boards} removed={removed} failed_boards={failed_boards} "
                        f"partial={partial} pos_z={pos_saved}{warn}"
                    ),
                    created_at=datetime.now(),
                )
            )
            db.commit()
        except Exception as e:
            db.rollback()
            logger.warning("RPE precompute run log skipped: %s", e)

        summary = {
            "ok": True,
            "config_id": cid,
            "trade_date": date_s,
            "board_kind": kind,
            "price_adjust": price_adjust,
            "boards": total_boards,
            "partial": partial,
            "removed": removed,
            "failed_boards": failed_boards,
            "screened": screened,
            "saved": saved,
            "entry_count": entry_count,
            "position_z_saved": pos_saved,
            "qfq_factor_drop": dropped_factor if price_adjust == "qfq" else 0,
            "qfq_factor_requested": len(requested_codes) if price_adjust == "qfq" else 0,
        }
        logger.info("RPE precompute done: %s", summary)
        return summary
    except Exception as e:
        db.rollback()
        logger.exception("RPE precompute failed: %s", e)
        return {"ok": False, "error": str(e), "board_kind": kind}
    finally:
        db.close()


def scheduled_rpe_signals_cn():
    try:
        from .config import RPEConfigManager

        cm = RPEConfigManager()
        ids = cm.list_precompute_config_ids()
        results = []
        for cid in ids:
            results.append(run_rpe_precompute(config_id=cid))
        ok = all(bool(r.get("ok")) for r in results) if results else False
        return {"ok": ok, "results": results}
    except Exception as e:
        logger.exception("scheduled_rpe_signals_cn failed: %s", e)
        return {"ok": False, "error": str(e)}
