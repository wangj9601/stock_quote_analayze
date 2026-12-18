# -*- coding: utf-8 -*-
"""SMC 独立策略前台服务层：选股（优先读 smc_signal_trace，支持自选/板块/个股现算）与单股历史追溯。"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy.orm import Session

from .config import SMCConfigManager, filter_signal_row_by_config
from .data_loader import SMCDataLoader, norm_stock_code
from .scheduled_precompute import resolve_smc_storage_min_score
from .signal_storage import (
    is_date_scanned,
    load_traces,
    query_trace_by_code,
    upsert_signal_traces,
)
from .strategy_engine import evaluate_range, screen_market


class SMCFrontendInterface:
    """前台网站选股与单股历史查询统一入口。"""

    def resolve_config(self, db: Session, config_id: Optional[int] = None):
        cm = SMCConfigManager()
        warning = None
        if config_id is not None:
            row = cm.get_config_row(db, int(config_id))
            if row is not None:
                return row, cm.merge_config(row.config_params), None
            warning = f"参数版本不存在: {config_id}，已改用默认版本"
        row = cm.ensure_default_config(db)
        return row, cm.merge_config(row.config_params), warning

    def screen(
        self,
        db: Session,
        *,
        scope: str = "market",
        trade_date: Optional[str] = None,
        config_id: Optional[int] = None,
        signal_type: Optional[str] = None,
        entry_only: bool = True,
        strict_quality: bool = True,
        trace_only: bool = True,
        stock_code: Optional[str] = None,
        stock_codes: Optional[Sequence[str]] = None,
        cn_board_segments: Optional[Sequence[str]] = None,
        market_type: str = "CN",
        limit: int = 200,
    ) -> Dict[str, Any]:
        cfg_row, cfg, warning = self.resolve_config(db, config_id)
        loader = SMCDataLoader()
        td = str(trade_date or "")[:10] or loader.latest_trade_date(db, market_type=market_type)
        if not td:
            return {
                "success": True,
                "trade_date": None,
                "config_id": int(cfg_row.id),
                "source": "none",
                "items": [],
                "total": 0,
                "warning": warning or "暂无可用行情日期",
            }

        scope_n = str(scope or "market").strip().lower()
        min_score = float(cfg.get("min_score") or 70.0) if strict_quality else resolve_smc_storage_min_score(cfg)
        min_rr = float(cfg.get("min_rr_tp2") or 1.5) if strict_quality else 0.0

        # 全市场优先读 smc_signal_trace 预计算缓存（避免全市场现算网关超时）
        if scope_n == "market" and trace_only:
            scanned = is_date_scanned(db, trade_date=td, config_id=int(cfg_row.id))
            items = load_traces(
                db,
                trade_date=td,
                config_id=int(cfg_row.id),
                entry_only=bool(entry_only),
                signal_type=signal_type,
                min_score=(min_score if entry_only else None),
                cn_board_segments=cn_board_segments,
                limit=limit,
            )
            if strict_quality and entry_only:
                items = [
                    it
                    for it in items
                    if (it.get("rr_tp2") is None or float(it["rr_tp2"]) >= min_rr)
                    and filter_signal_row_by_config(it, cfg)
                ]
            hint = None
            idx_gate_cfg = cfg.get("index_gate") if isinstance(cfg.get("index_gate"), dict) else {}
            if strict_quality and entry_only and bool(idx_gate_cfg.get("enabled")):
                idx_code = str(idx_gate_cfg.get("index_code") or "000001").strip()
                idx_ma = int(idx_gate_cfg.get("ma_period") or 20)
                pass_dates = loader.index_gate_pass_dates(
                    db,
                    start_date=td,
                    end_date=td,
                    index_code=idx_code,
                    ma_period=idx_ma,
                )
                if pass_dates is not None and td not in pass_dates:
                    items = []
                    hint = f"大盘环境闸门未开启：指数 {idx_code} 当日收盘低于 MA{idx_ma}，已自动屏蔽左侧买点（取消「严选过滤」可查看宽池）。"
            if not scanned and not items and not hint:
                hint = "该交易日尚未完成 SMC 策略全市场预计算，请先在管理端触发预计算，或切换自选/板块/个股现算。"
            return {
                "success": True,
                "trade_date": td,
                "config_id": int(cfg_row.id),
                "config_name": cfg_row.name,
                "source": "trace_cache",
                "scanned": scanned,
                "total": len(items),
                "items": items,
                "warning": warning,
                "hint": hint,
            }

        # 自选 / 板块 / 个股 / 显式关闭 trace_only：走低内存现算
        codes_filter: Optional[List[str]] = None
        if scope_n == "single":
            c = norm_stock_code(stock_code)
            if not c:
                return {
                    "success": False,
                    "trade_date": td,
                    "config_id": int(cfg_row.id),
                    "items": [],
                    "total": 0,
                    "warning": "请输入股票代码",
                }
            codes_filter = [c]
        elif stock_codes:
            codes_filter = [norm_stock_code(c) for c in stock_codes if str(c).strip()]

        res = screen_market(
            db,
            trade_date=td,
            config=cfg,
            market_type=market_type,
            stock_codes=codes_filter,
            cn_board_segments=cn_board_segments,
            entry_only=bool(entry_only),
            min_score=(min_score if entry_only else 0.0),
        )
        items = res.get("items") or []
        if signal_type:
            items = [it for it in items if str(it.get("signal_type") or "") == str(signal_type).strip()]
        if strict_quality and entry_only:
            items = [
                it
                for it in items
                if (it.get("rr_tp2") is None or float(it["rr_tp2"]) >= min_rr)
            ]
        items = items[: max(1, int(limit or 200))]
        return {
            "success": True,
            "trade_date": td,
            "config_id": int(cfg_row.id),
            "config_name": cfg_row.name,
            "source": "live_scan",
            "scanned": True,
            "screened": res.get("screened", 0),
            "total": len(items),
            "items": items,
            "warning": warning,
        }

    def stock_history(
        self,
        db: Session,
        *,
        code: str,
        config_id: Optional[int] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        days: int = 180,
        entry_only: bool = False,
        force_recompute: bool = False,
        market_type: str = "CN",
    ) -> Dict[str, Any]:
        from backend_api.models import SMCSignalTrace
        from .config import SMC_TRACE_SCANNED_MARKER

        c = norm_stock_code(code)
        cm = SMCConfigManager()
        cfg_row, cfg, warning = self.resolve_config(db, config_id)
        active_configs = [
            {
                "id": int(r.id),
                "name": r.name,
                "version_label": r.version_label,
                "is_default": bool(r.is_default),
            }
            for r in cm.list_configs(db, active_only=True)
        ]

        loader = SMCDataLoader()
        latest_td = loader.latest_trade_date(db, market_type=market_type)
        if not latest_td:
            return {
                "success": True,
                "code": c,
                "name": "",
                "config_id": int(cfg_row.id),
                "config_name": cfg_row.name,
                "configs": active_configs,
                "items": [],
                "total": 0,
                "warning": "暂无行情数据",
            }

        end_s = str(end_date or "").strip()[:10] or latest_td
        if end_s > latest_td:
            end_s = latest_td
        try:
            end_d = date.fromisoformat(end_s)
        except ValueError:
            end_d = date.fromisoformat(latest_td)
            end_s = latest_td

        if start_date and str(start_date).strip():
            start_s = str(start_date).strip()[:10]
            try:
                start_d = date.fromisoformat(start_s)
            except ValueError:
                start_d = end_d - timedelta(days=180)
                start_s = start_d.isoformat()
        else:
            start_d = end_d - timedelta(days=max(10, int(days or 180)))
            start_s = start_d.isoformat()

        if start_d > end_d:
            start_d, end_d = end_d, start_d
            start_s, end_s = start_d.isoformat(), end_d.isoformat()

        # 单股追溯跨度护栏：最多 366 天 / 260 个交易日
        if (end_d - start_d).days > 366:
            start_d = end_d - timedelta(days=366)
            start_s = start_d.isoformat()
            warning = (warning + "；" if warning else "") + "日期跨度超过 366 天，已自动截断至近 366 天"

        target_dates = loader.trading_dates(db, start_s, end_s, market_type=market_type)
        if len(target_dates) > 260:
            target_dates = target_dates[-260:]
            start_s = target_dates[0]
            start_d = date.fromisoformat(start_s)

        stock_name = ""
        cached_rows: List[Dict[str, Any]] = []
        scanned_dates: set[str] = set()

        if force_recompute:
            db.query(SMCSignalTrace).filter(
                SMCSignalTrace.config_id == int(cfg_row.id),
                SMCSignalTrace.market_type == market_type,
                SMCSignalTrace.code == c,
                SMCSignalTrace.trade_date >= start_d,
                SMCSignalTrace.trade_date <= end_d,
            ).delete(synchronize_session=False)
            db.commit()
            missing_dates = list(target_dates)
        else:
            cached_rows = query_trace_by_code(
                db,
                code=c,
                config_id=int(cfg_row.id),
                start_date=start_s,
                end_date=end_s,
                limit=500,
            )
            for r in cached_rows:
                r["source"] = "trace"
                if not stock_name and r.get("name"):
                    stock_name = str(r["name"])
            scanned_q = (
                db.query(SMCSignalTrace.trade_date)
                .filter(
                    SMCSignalTrace.config_id == int(cfg_row.id),
                    SMCSignalTrace.market_type == market_type,
                    SMCSignalTrace.code == SMC_TRACE_SCANNED_MARKER,
                    SMCSignalTrace.trade_date >= start_d,
                    SMCSignalTrace.trade_date <= end_d,
                )
                .all()
            )
            scanned_dates = {
                (r[0].isoformat() if hasattr(r[0], "isoformat") else str(r[0])[:10])
                for r in scanned_q
                if r and r[0] is not None
            }
            covered_dates = scanned_dates | {str(r.get("trade_date") or "")[:10] for r in cached_rows}
            missing_dates = [d for d in target_dates if d not in covered_dates]

        computed_rows: List[Dict[str, Any]] = []
        if missing_dates:
            by_code, names, factors_map = loader.preload_chunk(
                db,
                codes=[c],
                start_date=missing_dates[0],
                end_date=missing_dates[-1],
                market_type=market_type,
            )
            if names.get(c):
                stock_name = str(names.get(c))
            raw_bars = by_code.get(c) or []
            if raw_bars:
                weekly_bear_map = loader.preload_weekly_bear_dates(
                    db,
                    codes=[c],
                    target_dates=missing_dates,
                    market_type=market_type,
                )
                computed_rows = evaluate_range(
                    raw_bars,
                    missing_dates,
                    code=c,
                    name=stock_name,
                    factors=factors_map.get(c),
                    config=cfg,
                    weekly_bear_dates=weekly_bear_map.get(c),
                )
                for r in computed_rows:
                    r["source"] = "computed"
                if computed_rows:
                    upsert_signal_traces(db, computed_rows, config_id=int(cfg_row.id), market_type=market_type)
                    db.commit()
        elif not stock_name:
            _, names, _ = loader.preload_chunk(
                db,
                codes=[c],
                start_date=end_s,
                end_date=end_s,
                market_type=market_type,
            )
            if names.get(c):
                stock_name = str(names.get(c))

        merged_by_date: Dict[str, Dict[str, Any]] = {}
        for r in cached_rows:
            td_k = str(r.get("trade_date") or "")[:10]
            if td_k:
                merged_by_date[td_k] = r
        for r in computed_rows:
            td_k = str(r.get("trade_date") or "")[:10]
            if td_k:
                merged_by_date[td_k] = r

        items = list(merged_by_date.values())
        if entry_only:
            items = [r for r in items if bool(r.get("entry_signal"))]
        items.sort(key=lambda r: str(r.get("trade_date") or ""), reverse=True)

        cached_days = len(target_dates) - len(missing_dates)
        computed_days = len(missing_dates)
        if force_recompute:
            source_summary = "live_recompute"
        elif computed_days == 0:
            source_summary = "trace_cache"
        elif cached_days == 0:
            source_summary = "live_recompute"
        else:
            source_summary = "mixed"

        return {
            "success": True,
            "code": c,
            "name": stock_name,
            "config_id": int(cfg_row.id),
            "config_name": cfg_row.name,
            "configs": active_configs,
            "start_date": start_s,
            "end_date": end_s,
            "source": source_summary,
            "cached_days": cached_days,
            "computed_days": computed_days,
            "total_trading_days": len(target_dates),
            "total": len(items),
            "items": items,
            "warning": warning,
        }
