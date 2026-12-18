"""RPE 前端选股接口：优先读 trace；跨口径对照现算不写 trace。"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


def _cfg_adjust(cfg: Dict[str, Any]) -> str:
    raw = str((cfg or {}).get("price_adjust") or "none").strip().lower()
    return raw if raw in ("none", "qfq") else "none"


def _cfg_board_kind(cfg: Dict[str, Any]) -> str:
    raw = str(((cfg or {}).get("scan") or {}).get("board_kind") or "concept").strip().lower()
    return raw if raw in ("industry", "concept", "index") else "concept"


class RPEFrontendInterface:
    @staticmethod
    def get_selection_results(
        *,
        date: Optional[str] = None,
        config_id: Optional[int] = None,
        scope: str = "cn",
        codes: Optional[List[str]] = None,
        board_code: Optional[str] = None,
        board_codes: Optional[List[str]] = None,
        board_kind: str = "industry",
        board_code_source: Optional[str] = None,
        entry_only: bool = False,
        signal_type: Optional[str] = None,
        trace_only: bool = False,
        max_results: int = 200,
        include_no_signal: bool = False,
        adjust: Optional[str] = None,
        factor_source: str = "auto",
        refresh_factor: bool = False,
        db=None,
    ) -> Dict[str, Any]:
        from backend_api.database import SessionLocal

        from .config import RPEConfigManager
        from .signal_storage import load_traces, upsert_signal_traces
        from .strategy_engine import RPEStrategyEngine

        own = db is None
        session = db or SessionLocal()
        try:
            cm = RPEConfigManager()
            cid = int(config_id) if config_id is not None else cm.get_default_config_id()
            cfg = cm.get_config(cid)
            engine = RPEStrategyEngine(
                db_session=session,
                config=cfg,
                board_code_source=board_code_source,
            )
            trade_date = date or engine.loader.resolve_trade_date()
            kind = str(board_kind or "industry").strip().lower()
            if kind not in ("industry", "concept", "index"):
                kind = "industry"
            cfg_adjust = _cfg_adjust(cfg)
            scan_kind = _cfg_board_kind(cfg)
            if adjust in (None, ""):
                adjust_n = cfg_adjust
            else:
                adjust_n = str(adjust).strip().lower() or cfg_adjust
            if adjust_n not in ("none", "qfq"):
                adjust_n = cfg_adjust
            use_trace = bool(trace_only) and adjust_n == cfg_adjust

            resolved_boards: Optional[List[str]] = None
            if board_codes:
                resolved_boards = [str(c).strip() for c in board_codes if str(c).strip()]
            elif board_code:
                resolved_boards = [str(board_code).strip()]

            full_market = scope == "cn" and not resolved_boards and not codes
            if full_market and not use_trace:
                kind = scan_kind

            scan = cfg.get("scan") or {}
            if use_trace and full_market:
                rows = load_traces(
                    session,
                    trade_date=trade_date,
                    config_id=cid,
                    entry_only=entry_only,
                    signal_type=signal_type,
                    limit=max_results,
                    include_no_signal=include_no_signal,
                    board_kind=scan_kind,
                    dedupe_rule=str(scan.get("dedupe_rule") or "abs_z"),
                )
                message = None
                need_precompute = False
                if not rows:
                    probe = []
                    if entry_only or signal_type:
                        probe = load_traces(
                            session,
                            trade_date=trade_date,
                            config_id=cid,
                            entry_only=False,
                            signal_type=None,
                            limit=1,
                            include_no_signal=False,
                        )
                    if probe:
                        if entry_only:
                            message = (
                                f"基准日 {trade_date} 已有预计算，但当日无符合条件的入场买点"
                                f"（config_id={cid}）。选股页不自动全市场现算；可取消「仅入场信号」查看全部信号。"
                            )
                        else:
                            message = (
                                f"基准日 {trade_date} 已有预计算，但当前信号类型过滤后无结果"
                                f"（config_id={cid}）。选股页不自动全市场现算。"
                            )
                    else:
                        need_precompute = True
                        message = (
                            f"基准日 {trade_date} 没有已采集的比价效应信号"
                            f"（config_id={cid}）。请等待日终预计算，选股页不自动全市场现算。"
                        )
                return {
                    "data": rows,
                    "search_date": trade_date,
                    "config_id": cid,
                    "source": "trace",
                    "price_adjust": cfg_adjust,
                    "total": len(rows),
                    "board_kind": scan_kind,
                    "benchmark_mode": cfg.get("benchmark_mode") or "vwap_legacy",
                    "need_precompute": need_precompute,
                    "message": message,
                }

            message = None
            if codes and not resolved_boards:
                board_jobs = engine._resolve_boards_for_codes(list(codes), kind)
                if not board_jobs:
                    message = "未找到所选股票的行业/概念/指数板块归属，无法计算比价效应"
                    return {
                        "data": [],
                        "search_date": trade_date,
                        "config_id": cid,
                        "source": "live_qfq" if adjust_n == "qfq" else "live",
                        "price_adjust": adjust_n,
                        "total": 0,
                        "message": message,
                    }

            rows = engine.screen(
                date=trade_date,
                config=cfg,
                board_codes=resolved_boards,
                codes=codes,
                entry_only=entry_only,
                signal_type=signal_type,
                max_results=max_results,
                board_kind=kind,
                include_no_signal=include_no_signal,
                price_adjust=adjust_n,
                factor_source=factor_source or "auto",
                refresh_factor=bool(refresh_factor),
            )

            # 仅当请求口径与配置口径一致时回写；跨口径对照走 live
            if adjust_n == cfg_adjust:
                to_save = [
                    r
                    for r in rows
                    if r.get("signal_type") or r.get("entry_signal")
                ]
                if to_save:
                    try:
                        upsert_signal_traces(
                            session, to_save, config_id=cid, trade_date=trade_date
                        )
                    except Exception as e:
                        logger.warning("RPE save traces skipped: %s", e)

            out: Dict[str, Any] = {
                "data": rows,
                "search_date": trade_date,
                "config_id": cid,
                "source": "live_qfq" if adjust_n == "qfq" else "live",
                "price_adjust": adjust_n,
                "total": len(rows),
                "board_kind": kind if full_market else kind,
                "benchmark_mode": cfg.get("benchmark_mode") or "vwap_legacy",
            }
            if not rows and resolved_boards:
                min_members = int((cfg.get("scan") or {}).get("min_sector_members", 5))
                reasons = []
                for bc in resolved_boards:
                    members = engine.loader.load_board_members(bc, board_kind=kind)
                    if len(members) < min_members:
                        reasons.append(
                            f"板块 {bc} 有效成分 {len(members)} 只（需≥{min_members}；可能选中了无成分的重复编码）"
                        )
                if reasons:
                    out["message"] = "；".join(reasons)
                else:
                    out["message"] = (
                        "已定位板块但未能计算出有效 Z-Score（可能日线不足、成分过少或前复权因子缺失）"
                        if adjust_n == "qfq"
                        else "已定位板块但未能计算出有效 Z-Score（可能日线不足或成分股过少）"
                    )
            elif not rows and codes and include_no_signal:
                out["message"] = (
                    "已定位板块但未能计算出有效 Z-Score（可能日线不足、成分股过少或前复权因子缺失）"
                    if adjust_n == "qfq"
                    else "已定位板块但未能计算出有效 Z-Score（可能日线不足或成分股过少）"
                )
            return out
        finally:
            if own:
                session.close()
