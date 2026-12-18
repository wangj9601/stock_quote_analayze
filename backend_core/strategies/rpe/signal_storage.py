"""RPE 信号落库。"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


def delete_traces_for_code_config(db, *, code: str, config_id: int, market_type: str = "CN") -> int:
    from backend_api.models import RPESignalTrace

    code_n = str(code or "").strip()
    if code_n.isdigit() and len(code_n) <= 6:
        code_n = code_n.zfill(6)
    n = (
        db.query(RPESignalTrace)
        .filter(
            RPESignalTrace.code == code_n,
            RPESignalTrace.config_id == int(config_id),
            RPESignalTrace.market_type == (market_type or "CN"),
        )
        .delete(synchronize_session=False)
    )
    db.commit()
    return int(n or 0)


def delete_traces_for_date(
    db,
    *,
    config_id: int,
    trade_date: str,
    market_type: str = "CN",
    sector_ids: Optional[List[str]] = None,
) -> int:
    """删除某配置某日的预计算行。

    sector_ids 为空表示清整日（全量重算）；传入时只清这些板块。
    """
    from backend_api.models import RPESignalTrace

    date_s = str(trade_date or "")[:10]
    try:
        d = datetime.strptime(date_s, "%Y-%m-%d").date()
    except ValueError:
        return 0
    q = db.query(RPESignalTrace).filter(
        RPESignalTrace.trade_date == d,
        RPESignalTrace.config_id == int(config_id),
        RPESignalTrace.market_type == (market_type or "CN"),
    )
    if sector_ids is not None:
        ids = [str(s).strip() for s in sector_ids if str(s or "").strip()]
        if not ids:
            return 0
        q = q.filter(RPESignalTrace.sector_id.in_(ids))
    n = q.delete(synchronize_session=False)
    db.commit()
    return int(n or 0)


def _trace_sector_id(row: Dict[str, Any]) -> Optional[str]:
    sector_id = str(row.get("sector_id") or "").strip()
    return sector_id or None


def _row_price_adjust(row: Dict[str, Any]) -> str:
    raw = row.get("price_adjust")
    if raw:
        return str(raw).strip().lower() or "none"
    detail = row.get("detail") or {}
    raw = detail.get("price_adjust")
    if raw:
        return str(raw).strip().lower() or "none"
    return "none"


def upsert_signal_traces(
    db,
    rows: List[Dict[str, Any]],
    *,
    config_id: int,
    trade_date: str,
) -> int:
    from backend_api.models import RPESignalTrace

    n = 0
    for r in rows:
        code = str(r.get("code") or r.get("symbol") or "").strip()
        if not code:
            continue
        date_s = str(r.get("date") or trade_date)[:10]
        try:
            d = datetime.strptime(date_s, "%Y-%m-%d").date()
        except ValueError:
            continue
        sector_id = _trace_sector_id(r)
        existing_q = db.query(RPESignalTrace).filter(
            RPESignalTrace.code == code,
            RPESignalTrace.trade_date == d,
            RPESignalTrace.config_id == int(config_id),
            RPESignalTrace.market_type == (r.get("market_type") or "CN"),
        )
        if sector_id is None:
            existing_q = existing_q.filter(RPESignalTrace.sector_id.is_(None))
        else:
            existing_q = existing_q.filter(RPESignalTrace.sector_id == sector_id)
        existing = existing_q.first()
        payload = dict(
            name=r.get("name"),
            sector_id=sector_id,
            sector_name=r.get("sector_name"),
            z_score=r.get("z_score"),
            ratio=r.get("ratio"),
            signal_type=r.get("signal_type"),
            entry_signal=bool(r.get("entry_signal")),
            watch_only=bool(r.get("watch_only")),
            trend_veto=bool(r.get("trend_veto")),
            sector_slope=r.get("sector_slope"),
            support_levels=r.get("support_levels") or [],
            resistance_levels=r.get("resistance_levels") or [],
            nearest_support=r.get("nearest_support"),
            nearest_resistance=r.get("nearest_resistance"),
            structure_valid=bool(r.get("structure_valid")),
            liquidity_ok=bool(r.get("liquidity_ok")),
            close_price=r.get("close"),
            detail=r.get("detail") or {},
            price_adjust=_row_price_adjust(r),
            updated_at=datetime.now(),
        )
        if existing:
            for k, v in payload.items():
                setattr(existing, k, v)
        else:
            db.add(
                RPESignalTrace(
                    code=code,
                    trade_date=d,
                    market_type=r.get("market_type") or "CN",
                    config_id=int(config_id),
                    created_at=datetime.now(),
                    **payload,
                )
            )
        n += 1
    try:
        db.commit()
    except Exception as e:
        db.rollback()
        logger.exception("RPE upsert_signal_traces failed: %s", e)
        raise
    return n


def _detail_of(r: Dict[str, Any]) -> Dict[str, Any]:
    d = r.get("detail")
    return d if isinstance(d, dict) else {}


def _rank_score(r: Dict[str, Any]) -> Optional[float]:
    v = r.get("rpe_rank_score")
    if v is None:
        v = _detail_of(r).get("rpe_rank_score")
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _member_count(r: Dict[str, Any]) -> Optional[int]:
    v = r.get("sector_member_count")
    if v is None:
        v = _detail_of(r).get("sector_member_count")
    try:
        return None if v is None else int(v)
    except (TypeError, ValueError):
        return None


def sort_rpe_selection_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """选股列表排序：入场 → catch_up → rank → |Z| → code。"""
    return sorted(
        rows,
        key=lambda r: (
            1 if r.get("entry_signal") else 0,
            1 if r.get("signal_type") == "catch_up" else 0,
            _rank_score(r) if _rank_score(r) is not None else 0.0,
            abs(r.get("z_score") or 0),
            str(r.get("code") or ""),
        ),
        reverse=True,
    )


def _better_row(
    cand: Dict[str, Any],
    prev: Dict[str, Any],
    *,
    board_kind: str,
    dedupe_rule: str,
) -> bool:
    if dedupe_rule != "rank":
        return abs(cand.get("z_score") or 0) > abs(prev.get("z_score") or 0)
    kind = str(board_kind or "").lower()
    if kind == "industry":
        c_n = _member_count(cand)
        p_n = _member_count(prev)
        if c_n is not None and p_n is not None and c_n != p_n:
            return c_n < p_n
    c_s = _rank_score(cand)
    p_s = _rank_score(prev)
    if c_s is None:
        c_s = 0.0
    if p_s is None:
        p_s = 0.0
    if c_s != p_s:
        return c_s > p_s
    c_z = abs(cand.get("z_score") or 0)
    p_z = abs(prev.get("z_score") or 0)
    if c_z != p_z:
        return c_z > p_z
    return str(cand.get("sector_id") or "") < str(prev.get("sector_id") or "")


def dedupe_rpe_rows_by_code(
    rows: List[Dict[str, Any]],
    *,
    board_kind: Optional[str] = None,
    dedupe_rule: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """同股多板块只留一行。

    旧规则 abs_z：保留 |Z| 最大。
    rank：行业按成分最少 → rank → |Z| → board_code；概念按 rank → |Z| → board_code。
    """
    rule = str(dedupe_rule or "").strip().lower()
    if not rule:
        # 行内已有 rank 分时走新规则，否则保持旧 |Z|
        if any(_rank_score(r) is not None for r in (rows or [])):
            rule = "rank"
        else:
            rule = "abs_z"
    kind = str(board_kind or "").strip().lower()
    ordered = sort_rpe_selection_rows(list(rows or []))
    dedup: Dict[str, Dict[str, Any]] = {}
    for r in ordered:
        code = str(r.get("code") or "").strip()
        if not code:
            continue
        prev = dedup.get(code)
        if prev is None or _better_row(r, prev, board_kind=kind, dedupe_rule=rule):
            dedup[code] = r
    return sort_rpe_selection_rows(list(dedup.values()))


def _trace_to_row(r, trade_date: str) -> Dict[str, Any]:
    detail = r.detail or {}
    price_adjust = getattr(r, "price_adjust", None) or detail.get("price_adjust") or "none"
    return {
        "code": r.code,
        "symbol": r.code,
        "name": r.name,
        "date": r.trade_date.isoformat() if r.trade_date else trade_date,
        "market_type": r.market_type,
        "sector_id": r.sector_id,
        "sector_name": r.sector_name,
        "z_score": r.z_score,
        "ratio": r.ratio,
        "signal_type": r.signal_type,
        "entry_signal": r.entry_signal,
        "watch_only": r.watch_only,
        "trend_veto": r.trend_veto,
        "sector_slope": r.sector_slope,
        "support_levels": r.support_levels or [],
        "resistance_levels": r.resistance_levels or [],
        "nearest_support": r.nearest_support,
        "nearest_resistance": r.nearest_resistance,
        "structure_valid": r.structure_valid,
        "liquidity_ok": r.liquidity_ok,
        "close": r.close_price,
        "detail": detail,
        "config_id": r.config_id,
        "price_adjust": price_adjust,
        "rpe_rank_score": (detail or {}).get("rpe_rank_score"),
        "sector_member_count": (detail or {}).get("sector_member_count"),
    }


def load_traces(
    db,
    *,
    trade_date: str,
    config_id: int,
    entry_only: bool = False,
    signal_type: str = None,
    limit: int = 500,
    include_no_signal: bool = False,
    dedupe_by_code: bool = True,
    board_kind: Optional[str] = None,
    dedupe_rule: Optional[str] = None,
) -> List[Dict[str, Any]]:
    from backend_api.models import RPESignalTrace

    d = datetime.strptime(trade_date[:10], "%Y-%m-%d").date()
    q = db.query(RPESignalTrace).filter(
        RPESignalTrace.trade_date == d,
        RPESignalTrace.config_id == int(config_id),
    )
    if entry_only:
        q = q.filter(RPESignalTrace.entry_signal.is_(True))
    if signal_type:
        q = q.filter(RPESignalTrace.signal_type == signal_type)
    elif not include_no_signal:
        q = q.filter(RPESignalTrace.signal_type.isnot(None))
    q = q.order_by(RPESignalTrace.entry_signal.desc(), RPESignalTrace.z_score.asc())
    rows = q.all() if dedupe_by_code else q.limit(limit).all()
    out = [_trace_to_row(r, trade_date) for r in rows]
    if dedupe_by_code:
        out = dedupe_rpe_rows_by_code(out, board_kind=board_kind, dedupe_rule=dedupe_rule)
    try:
        max_n = max(1, int(limit))
    except (TypeError, ValueError):
        max_n = 500
    return out[:max_n]


def _parse_dt(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    s = str(value).strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s.replace(" ", "T") if "T" not in s and " " in s else s)
        return dt.replace(tzinfo=None) if dt.tzinfo else dt
    except Exception:
        return None


def _normalize_code(code: str) -> str:
    s = str(code or "").strip()
    if s.isdigit() and len(s) <= 6:
        return s.zfill(6)
    return s


def _admin_item_from_trace_row(r, *, trade_date: str) -> Dict[str, Any]:
    created = getattr(r, "created_at", None)
    updated = getattr(r, "updated_at", None)
    created_s = created.isoformat() if hasattr(created, "isoformat") else (str(created) if created else None)
    updated_s = updated.isoformat() if hasattr(updated, "isoformat") else (str(updated) if updated else None)
    date_s = r.trade_date.isoformat() if r.trade_date else trade_date
    detail = r.detail or {}
    return {
        "code": r.code,
        "symbol": r.code,
        "name": r.name,
        "date": date_s,
        "trade_date": date_s,
        "market_type": r.market_type,
        "sector_id": r.sector_id,
        "sector_name": r.sector_name,
        "z_score": r.z_score,
        "ratio": r.ratio,
        "signal_type": r.signal_type,
        "entry_signal": bool(r.entry_signal),
        "watch_only": r.watch_only,
        "trend_veto": r.trend_veto,
        "sector_slope": r.sector_slope,
        "support_levels": r.support_levels or [],
        "resistance_levels": r.resistance_levels or [],
        "nearest_support": r.nearest_support,
        "nearest_resistance": r.nearest_resistance,
        "structure_valid": r.structure_valid,
        "liquidity_ok": r.liquidity_ok,
        "close": r.close_price,
        "close_price": r.close_price,
        "detail": detail,
        "config_id": r.config_id,
        "price_adjust": getattr(r, "price_adjust", None) or detail.get("price_adjust") or "none",
        "created_at": created_s,
        "updated_at": updated_s,
    }


def list_admin_entry_signals(
    db,
    *,
    trade_date: str,
    config_id: int,
    code: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
) -> Dict[str, Any]:
    """管理端只读：按日列出预计算入场信号（分页 + 元数据，不触发 screen）。"""
    from backend_api.models import RPESignalTrace

    date_s = str(trade_date or "")[:10]
    cid = int(config_id)
    try:
        limit_n = int(limit if limit is not None else 50)
    except (TypeError, ValueError):
        limit_n = 50
    try:
        offset_n = int(offset if offset is not None else 0)
    except (TypeError, ValueError):
        offset_n = 0
    limit_n = min(max(1, limit_n), 2000)
    offset_n = max(0, offset_n)

    try:
        d = datetime.strptime(date_s, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError(f"trade_date 无效: {date_s}") from exc
    code_n: Optional[str] = None
    raw_code = str(code).strip() if code is not None else ""
    if raw_code:
        code_n = _normalize_code(raw_code)

    q = db.query(RPESignalTrace).filter(
        RPESignalTrace.trade_date == d,
        RPESignalTrace.config_id == cid,
    )
    if code_n:
        q = q.filter(RPESignalTrace.code == code_n)
    rows = list(q.all())

    last_written = None
    for row in rows:
        dt = _parse_dt(getattr(row, "updated_at", None)) or _parse_dt(getattr(row, "created_at", None))
        if dt is not None and (last_written is None or dt > last_written):
            last_written = dt

    entries = [row for row in rows if bool(getattr(row, "entry_signal", False))]
    entries.sort(
        key=lambda r: (
            float(r.z_score) if r.z_score is not None else float("inf"),
            str(r.code or ""),
        )
    )
    total = len(entries)
    page = entries[offset_n : offset_n + limit_n]
    return {
        "items": [_admin_item_from_trace_row(row, trade_date=date_s) for row in page],
        "total": total,
        "trade_date": date_s,
        "config_id": cid,
        "last_written_at": last_written.isoformat() if last_written else None,
        "has_any_trace": bool(rows),
    }


def _panel_as_of(
    panel: Dict[str, List[Dict[str, Any]]], trade_date: str
) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = {}
    for code, bars in panel.items():
        sliced = [b for b in bars if b.get("date") and b["date"] <= trade_date]
        if sliced:
            out[code] = sliced
    return out


def recompute_trace_for_stock(
    db,
    *,
    code: str,
    config_id: int,
    config: Optional[Dict[str, Any]] = None,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
) -> int:
    """
    对单股按**固定主板块**按交易日滚动重算 RPE 信号，写入 rpe_signal_trace。
    斜率与 screen_board 同源（入库板斜率 as-of）。
    """
    from .config import RPEConfigManager
    from .data_loader import RPEDataLoader, _norm_code
    from .strategy_engine import RPEStrategyEngine

    code_n = _norm_code(code)
    cfg = config or RPEConfigManager().get_config(config_id)
    z_window = int(cfg.get("z_window", 40))
    min_members = int((cfg.get("scan") or {}).get("min_sector_members", 5))
    min_need = z_window + 5
    scan = cfg.get("scan") or {}
    price_adjust = str(cfg.get("price_adjust") or "none")

    delete_traces_for_code_config(db, code=code_n, config_id=int(config_id))

    loader = RPEDataLoader(db)
    engine = RPEStrategyEngine(db_session=db, config=cfg)

    pick = str(scan.get("primary_board_pick") or "most")
    primary = loader.resolve_primary_board(
        code_n,
        board_kind="industry",
        allow_fallback=True,
        pick=pick,
        min_members=min_members,
        max_members_by_kind=scan.get("max_members_by_kind") or {},
    )
    if not primary:
        logger.info("RPE 单股重算 %s 无所属板块，跳过", code_n)
        return 0

    kind = str(primary.get("board_kind") or "industry")
    boards = [
        {
            "board_code": primary["board_code"],
            "board_name": primary.get("board_name") or primary["board_code"],
        }
    ]

    target_bars = loader.load_bars(code_n, limit=None, adjust=price_adjust)
    if len(target_bars) < min_need:
        logger.info("RPE 单股重算 %s 历史不足 bars=%s need=%s", code_n, len(target_bars), min_need)
        return 0

    dates = [b["date"] for b in target_bars]
    eval_dates = dates[min_need - 1 :]
    if not eval_dates:
        return 0

    board_ctx: List[Dict[str, Any]] = []
    for b in boards:
        members = loader.load_board_members(b["board_code"], board_kind=kind)
        if len(members) < min_members:
            continue
        codes = [m["code"] for m in members]
        name_map = {m["code"]: m.get("name") for m in members}
        if code_n not in {_norm_code(c) for c in codes}:
            codes.append(code_n)
        panel = loader.load_sector_panel(codes, lookback=None, adjust=price_adjust)
        if code_n not in panel or len(panel) < min_members:
            continue
        board_ctx.append(
            {
                "board_code": b["board_code"],
                "board_name": b.get("board_name") or b["board_code"],
                "name_map": name_map,
                "panel": panel,
                "member_count": len(members),
            }
        )

    if not board_ctx:
        logger.info("RPE 单股重算 %s 主板块成分不足，跳过 primary=%s", code_n, primary.get("board_code"))
        return 0

    logger.info(
        "RPE 单股全历史重算 %s config_id=%s primary_board=%s(%s) evaluable=%s",
        code_n,
        config_id,
        board_ctx[0]["board_code"],
        kind,
        len(eval_dates),
    )

    rows: List[Dict[str, Any]] = []
    total = len(eval_dates)
    batch_size = 80
    ctx = board_ctx[0]

    for idx, trade_date in enumerate(eval_dates):
        if progress_cb:
            progress_cb(idx + 1, total, f"正在计算 {trade_date}（{idx + 1}/{total}）")
        try:
            panel_d = _panel_as_of(ctx["panel"], trade_date)
            if code_n not in panel_d or len(panel_d[code_n]) < min_need:
                continue
            if len(panel_d) < min_members:
                continue
            date_members = loader.build_date_members(panel_d)
            lookback = int(cfg.get("lookback_days", 250))
            bm_info = engine._build_board_benchmark(
                board_code=ctx["board_code"],
                board_kind=kind,
                panel=panel_d,
                date_members=date_members,
                end_date=trade_date,
                lookback=lookback,
                min_need=min_need,
                cfg=cfg,
                price_adjust=price_adjust,
            )
            benchmark = bm_info.get("benchmark") or []
            if len(benchmark) < min_need:
                continue
            pack = engine._resolve_board_trend_pack(
                ctx["board_code"],
                board_kind=kind,
                end_date=trade_date,
                window=int(cfg.get("sector_slope_window", 60)),
                short_window=int(cfg.get("sector_slope_short_window", 20) or 20),
            )
            row = engine.evaluate_in_sector(
                code_n,
                sector_id=ctx["board_code"],
                sector_name=ctx["board_name"],
                panel=panel_d,
                benchmark=benchmark,
                slope=pack.get("sector_slope"),
                trade_date=trade_date,
                config=cfg,
                name=ctx["name_map"].get(code_n),
                slope_r2=pack.get("slope_r2"),
                slope_short=pack.get("slope_short"),
                sector_member_count=ctx.get("member_count"),
                benchmark_mode=bm_info.get("benchmark_mode"),
                benchmark_source=bm_info.get("benchmark_source"),
            )
            if row:
                rows.append(row)
        except Exception as e:
            logger.debug(
                "RPE recompute skip %s board=%s day=%s: %s",
                code_n,
                ctx.get("board_code"),
                trade_date,
                e,
            )

        if len(rows) >= batch_size:
            upsert_signal_traces(db, rows, config_id=int(config_id), trade_date=trade_date)
            rows = []

    if rows:
        upsert_signal_traces(db, rows, config_id=int(config_id), trade_date=eval_dates[-1])

    from backend_api.models import RPESignalTrace

    written = (
        db.query(RPESignalTrace)
        .filter(RPESignalTrace.code == code_n, RPESignalTrace.config_id == int(config_id))
        .count()
    )
    if progress_cb:
        progress_cb(written, written, f"写入完成（{written}/{written}）")
    logger.info("RPE 单股重算完成 %s written=%s", code_n, written)
    return int(written)
