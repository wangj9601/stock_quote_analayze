# -*- coding: utf-8 -*-
"""URT 对外选股入口（优先读 urt_signal_trace）。"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from .config import URTConfigManager
from .data_loader import (
    URTDataLoader,
    code_matches_urt_boards,
    is_hk_stock_code,
    normalize_urt_board_keys,
)
from .strategy_engine import URTStrategyEngine
from .trace_store import (
    dates_ready_for_universe_backtest,
    get_trace_freshness,
    query_buy_signals_for_date,
)

logger = logging.getLogger(__name__)


class URTFrontendInterface:
    @staticmethod
    def _resolve_config_id(db: Session, config_id: Optional[int], cm: URTConfigManager) -> Optional[int]:
        if config_id is not None:
            return int(config_id)
        try:
            from backend_api.models import URTStrategyConfig

            row = (
                db.query(URTStrategyConfig)
                .filter(URTStrategyConfig.is_default.is_(True), URTStrategyConfig.is_active.is_(True))
                .order_by(URTStrategyConfig.id.asc())
                .first()
            )
            return int(row.id) if row else None
        except Exception:
            return None

    @staticmethod
    def screen(
        db: Session,
        *,
        scope: str = "all",
        limit: Optional[int] = None,
        stock_codes: Optional[List[str]] = None,
        boards: Optional[List[str]] = None,
        screening_date: Optional[str] = None,
        config_id: Optional[int] = None,
        volume_multiple: Optional[float] = None,
        min_score: Optional[float] = None,
        use_turnover: Optional[bool] = None,
        use_volume_ratio: Optional[bool] = None,
        min_turnover: Optional[float] = None,
        min_volume_ratio: Optional[float] = None,
        prefer_cache: bool = True,
        force_realtime: bool = False,
        trace_only: bool = False,
        skip_screening_filters: bool = False,
        signal_quality_mode: Optional[str] = None,
        market: str = "CN",
        include_non_buy: bool = False,
    ) -> Dict[str, Any]:
        """
        skip_screening_filters=True（单股 / 自选 / 行业 / 概念）：不按硬筛/最低得分过滤结果列表，
        实时计算信号明细（含未通过买点），得分原样返回；正式买点仍由 buy_signal 标识。
        全部A股/港股全量选股仍 require_pass（硬筛 + min_score）。

        prefer_cache=True（默认）：无参数覆盖时优先读 urt_signal_trace。
        force_realtime=True：跳过预计算，强制现算。
        trace_only=True：任意范围只读 urt_signal_trace，不调用现算；无记录则空列表。
        include_non_buy=True：读缓存时包含预计算入库的非买点高分行（默认仅正式买点）。
        """
        include_non_buy = bool(include_non_buy)
        cm = URTConfigManager()
        try:
            cm.ensure_default_row(db)
        except Exception:
            pass

        # 非全量列表且未要求只读采集：忽略筛选覆盖，强制现算明细（含未买点）。
        # trace_only 时保留覆盖项，只用来过滤已采集买点。
        if skip_screening_filters and not trace_only:
            volume_multiple = None
            min_score = None
            use_turnover = None
            use_volume_ratio = None
            min_turnover = None
            min_volume_ratio = None
            force_realtime = True
            prefer_cache = False
            trace_only = False
        elif trace_only:
            force_realtime = False
            prefer_cache = True

        resolved_id = URTFrontendInterface._resolve_config_id(db, config_id, cm)
        base = cm.get_config(resolved_id, db=db)
        cfg = cm.merge_overrides(
            base,
            volume_multiple=volume_multiple,
            min_score=min_score,
            use_turnover=use_turnover,
            use_volume_ratio=use_volume_ratio,
            min_turnover=min_turnover,
            min_volume_ratio=min_volume_ratio,
        )
        quality_mode = (signal_quality_mode or cfg.get("signal_quality_mode") or "standard").strip().lower()
        if quality_mode not in ("standard", "premium"):
            quality_mode = "standard"
        from .signal_filters import (
            build_signal_filter_from_cfg,
            needs_confluence_enrichment,
            passes_signal_factor_filter,
            signal_quality_mode_label,
        )

        quality_filter = build_signal_filter_from_cfg(cfg, quality_mode)
        do_confluence_enrich = needs_confluence_enrichment(cfg, quality_filter)

        def _apply_quality_filter(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
            if not quality_filter or not rows:
                return rows
            from backend_core.strategies.urt.signal_detector import build_buy_logic

            work = list(rows)
            if do_confluence_enrich:
                from backend_core.strategies.urt.backtest_runner import (
                    _enrich_signal_confluence_structure,
                )

                cache: Dict[tuple, Dict[str, Any]] = {}
                work = [
                    _enrich_signal_confluence_structure(db, r, cfg, cache=cache)
                    for r in work
                ]

            out: List[Dict[str, Any]] = []
            for row in work:
                r = dict(row)
                is_buy = bool(r.get("buy_signal"))
                if skip_screening_filters:
                    if is_buy and not passes_signal_factor_filter(r, quality_filter):
                        r["buy_signal"] = False
                        r["ma_bull_mid_gate_ok"] = r.get("ma_bull_mid_gate_ok")
                        r["buy_logic"] = build_buy_logic(r, cfg)
                    out.append(r)
                elif include_non_buy and not is_buy:
                    # 非买点观察行：仍按最低得分入库展示，不套用买点信号质量闸
                    out.append(r)
                elif passes_signal_factor_filter(r, quality_filter):
                    out.append(r)
            return out

        mkt = str(market or "CN").strip().upper()
        loader = URTDataLoader(db, market=mkt)
        effective = URTDataLoader.resolve_effective_history_end_date(db, screening_date, market=mkt)
        today_s = datetime.now().strftime("%Y-%m-%d")
        req_norm = (screening_date or "").strip()[:10] or None
        hint: Optional[str] = None
        if effective != (req_norm or today_s):
            if req_norm:
                hint = (
                    f"基准日 {req_norm} 在历史行情表中无数据或尚未入库，"
                    f"已改用表内最新交易日 {effective}。"
                )
            else:
                hint = f"当前自然日 {today_s} 无行情数据，已改用表内最新交易日 {effective}。"
        if skip_screening_filters:
            list_hint = (
                "当前数据来源：不按硬筛/最低得分过滤列表（对齐 GMS），"
                "得分原样返回；是否正式买点见「买点」列。"
            )
            hint = f"{hint} {list_hint}" if hint else list_hint

        board_keys = normalize_urt_board_keys(boards)
        overrides_active = any(
            x is not None
            for x in (
                volume_multiple,
                min_score,
                use_turnover,
                use_volume_ratio,
                min_turnover,
                min_volume_ratio,
            )
        )

        data: List[Dict[str, Any]] = []
        data_source = "realtime"
        cache_served = False
        non_buy_available_count = 0
        require_pass = not skip_screening_filters
        scope_norm = str(scope or "all").strip().lower()
        # scope=watchlist 时必须显式传入股票池；空列表=无标的，禁止回落到全市场
        if scope_norm == "watchlist" and stock_codes is None:
            logger.warning("URT screen scope=watchlist 但未传 stock_codes，返回空结果（拒绝全市场）")
            return {
                "success": True,
                "data": [],
                "total": 0,
                "strategy_name": "上升趋势策略",
                "scope": scope,
                "parameters": {
                    "config_id": resolved_id,
                    "market": mkt,
                    "screening_date_requested": req_norm,
                    "screening_date_effective": effective,
                    "data_source": "none",
                    "skip_screening_filters": bool(skip_screening_filters),
                },
                "search_date": effective,
                "data_source": "none",
                "skip_screening_filters": bool(skip_screening_filters),
                "message": "scope=watchlist 需要 stock_codes",
            }

        # 无 Query 覆盖时优先读预计算；限定股票池 / A 股板块后再过滤。
        # 勾选 MAIN/SZ_SME 等也必须可读缓存，否则误走全量实时扫描，生产易 502。
        # 当日已预计算但买点为 0（或板块过滤后为空）也视为缓存命中，禁止再全市场实时扫。
        # 单股跳过筛选时不走「仅买点」缓存，避免未过筛股票查不到
        if (
            prefer_cache
            and not force_realtime
            and (not overrides_active or trace_only)
            and resolved_id is not None
            and (require_pass or trace_only)
        ):
            try:
                cached = query_buy_signals_for_date(
                    db,
                    trade_date=effective,
                    config_id=resolved_id,
                    min_score=float(cfg.get("min_score") or 70),
                    limit=None if stock_codes is not None else limit,
                    buy_only=not include_non_buy,
                ) or []
                date_trace_ready = False
                if (stock_codes is None and mkt != "HK") or trace_only:
                    try:
                        date_trace_ready = effective in dates_ready_for_universe_backtest(
                            db,
                            config_id=int(resolved_id),
                            dates=[effective],
                            stock_pool=list(stock_codes) if stock_codes is not None else None,
                        )
                    except Exception as e:
                        logger.debug("URT date_trace_ready check failed: %s", e)

                if cached or date_trace_ready:
                    if cached:
                        if stock_codes is not None:
                            if mkt == "HK":
                                allow = {
                                    str(c).strip().zfill(5) if str(c).strip().isdigit() else str(c).strip()
                                    for c in stock_codes
                                }
                                cached = [
                                    r
                                    for r in cached
                                    if str(r.get("code") or "").strip() in allow
                                    or str(r.get("code") or "").strip().zfill(5) in allow
                                ]
                            else:
                                allow = {
                                    str(c).strip().zfill(6) if str(c).strip().isdigit() else str(c).strip()
                                    for c in stock_codes
                                }
                                cached = [
                                    r
                                    for r in cached
                                    if str(r.get("code") or "").zfill(6) in allow
                                    or str(r.get("code")) in allow
                                ]
                        elif mkt == "HK":
                            cached = [
                                r for r in cached if is_hk_stock_code(str(r.get("code") or ""))
                            ]
                        else:
                            cached = [
                                r
                                for r in cached
                                if not is_hk_stock_code(str(r.get("code") or ""))
                            ]
                        if board_keys and mkt != "HK":
                            cached = [
                                r
                                for r in cached
                                if code_matches_urt_boards(r.get("code"), board_keys)
                            ]
                        if volume_multiple is not None:
                            threshold = float(volume_multiple)
                            cached = [
                                r
                                for r in cached
                                if float(r.get("volume_multiple") or 0) >= threshold
                            ]
                        if cached:
                            from backend_core.strategies.urt.signal_detector import build_buy_logic

                            for row in cached:
                                row["buy_logic"] = build_buy_logic(row, cfg)
                                row["filter_ok"] = row["buy_logic"].get("filter_ok")
                                row["score_ok"] = row["buy_logic"].get("score_ok")
                            data = _apply_quality_filter(cached)
                            data.sort(
                                key=lambda x: (
                                    0 if x.get("buy_signal") else 1,
                                    -float(x.get("score") or 0),
                                ),
                            )
                            if limit and len(data) > int(limit):
                                data = data[: int(limit)]
                        else:
                            data = []
                    else:
                        data = []
                    data_source = "urt_signal_trace"
                    cache_served = True
                    if not data:
                        empty_label = "采集信号" if include_non_buy else "正式买点"
                        empty_tip: Optional[str] = None
                        # 默认仅买点时：若当日其实有非买点观察行，明确提示勾选后刷新，
                        # 避免只看到「改用最新交易日」却不知道为何是 0 条。
                        if not include_non_buy and (stock_codes is None) and not board_keys:
                            try:
                                probe = query_buy_signals_for_date(
                                    db,
                                    trade_date=effective,
                                    config_id=resolved_id,
                                    min_score=float(cfg.get("min_score") or 70),
                                    limit=None,
                                    buy_only=False,
                                ) or []
                                n_obs = sum(1 for r in probe if not r.get("buy_signal"))
                                if n_obs > 0:
                                    non_buy_available_count = n_obs
                                    empty_tip = (
                                        f"基准日 {effective} 无正式买点，另有 {n_obs} 条非买点观察行；"
                                        "请勾选「允许非买点信号」后再次点「刷新筛选」。"
                                    )
                            except Exception as e:
                                logger.debug("URT non-buy probe failed: %s", e)
                        if empty_tip is None:
                            if stock_codes is not None or board_keys:
                                empty_tip = (
                                    f"基准日 {effective} 的已采集信号中，当前范围没有{empty_label}。"
                                )
                            elif date_trace_ready:
                                empty_tip = (
                                    f"基准日 {effective} 已有预计算，当日无符合条件的{empty_label}。"
                                )
                        if empty_tip:
                            hint = f"{hint} {empty_tip}" if hint else empty_tip
            except Exception as e:
                logger.debug("URT cache read failed: %s", e)

        if not cache_served and not data:
            if trace_only:
                msg = (
                    f"该基准日没有已采集的上升趋势信号（基准日 {effective}，config_id={resolved_id}）。"
                    "请等待每日采集，选股页不重新计算。"
                )
                if stock_codes is not None or board_keys:
                    msg = (
                        f"所选范围在基准日 {effective} 没有已采集的上升趋势信号"
                        f"（config_id={resolved_id}）。选股页不重新计算。"
                    )
                if hint:
                    msg = f"{hint} {msg}"
                # 与做小做底一致：有记录显示、无记录空列表，不把「未采集」当成接口失败。
                return {
                    "success": True,
                    "data": [],
                    "total": 0,
                    "strategy_name": "上升趋势策略",
                    "scope": scope,
                    "parameters": {
                        "config_id": resolved_id,
                        "market": mkt,
                        "screening_date_requested": req_norm,
                        "screening_date_effective": effective,
                        "data_source": "none",
                        "boards": board_keys,
                        "need_precompute": True,
                        "prefer_cache": True,
                        "trace_only": True,
                        "skip_screening_filters": bool(skip_screening_filters),
                        "signal_quality_mode": quality_mode,
                        "signal_quality_mode_label": signal_quality_mode_label(quality_mode),
                    },
                    "search_date": effective,
                    "data_source": "none",
                    "need_precompute": True,
                    "prefer_cache": True,
                    "trace_only": True,
                    "skip_screening_filters": bool(skip_screening_filters),
                    "signal_quality_mode": quality_mode,
                    "signal_quality_mode_label": signal_quality_mode_label(quality_mode),
                    "message": msg,
                }

            pool_codes = stock_codes if stock_codes is not None else None

            # 全市场且无预计算：默认同步实时计算。
            # 设 URT_ALLOW_FULL_MARKET_REALTIME=0 可恢复快速失败（避免生产网关 502）。
            # 页面勾选「优先/仅读预计算」(trace_only) 时同样不回退全量现算。
            deny_full_rt = (os.getenv("URT_ALLOW_FULL_MARKET_REALTIME") or "1").strip().lower() in (
                "0",
                "false",
                "no",
                "off",
            )
            full_market = pool_codes is None and not limit
            # deny_full_rt 默认仅拦 A 股全量；页面 trace_only 对 A/H 全市场均生效。
            # 有 Query 参数覆盖时必须现算，忽略 trace_only。
            if full_market and (
                (deny_full_rt and mkt != "HK")
                or (trace_only and not overrides_active)
            ):
                msg = (
                    f"全市场暂无可用预计算（基准日 {effective}，config_id={resolved_id}）。"
                    "请先在管理端执行 URT 预计算，或改用自选股/缩小范围；"
                    "直接全量实时扫描易导致网关 502。"
                )
                if hint:
                    msg = f"{hint} {msg}"
                return {
                    "success": False,
                    "data": [],
                    "total": 0,
                    "strategy_name": "上升趋势策略",
                    "scope": scope,
                    "parameters": {
                        "config_id": resolved_id,
                        "market": mkt,
                        "screening_date_requested": req_norm,
                        "screening_date_effective": effective,
                        "data_source": "none",
                        "boards": board_keys,
                        "need_precompute": True,
                        "prefer_cache": bool(prefer_cache),
                        "trace_only": bool(trace_only),
                        "signal_quality_mode": quality_mode,
                        "signal_quality_mode_label": signal_quality_mode_label(quality_mode),
                    },
                    "search_date": effective,
                    "data_source": "none",
                    "need_precompute": True,
                    "prefer_cache": bool(prefer_cache),
                    "trace_only": bool(trace_only),
                    "signal_quality_mode": quality_mode,
                    "signal_quality_mode_label": signal_quality_mode_label(quality_mode),
                    "message": msg,
                }

            if mkt == "HK":
                stocks = loader.list_hk_share_candidates(
                    limit=limit if pool_codes is None else None,
                    stock_codes=pool_codes,
                )
            else:
                stocks = loader.list_a_share_candidates(
                    limit=limit if pool_codes is None else None,
                    stock_codes=pool_codes,
                    boards=board_keys or None,
                )
            if limit and pool_codes is not None and len(stocks) > int(limit):
                stocks = stocks[: int(limit)]

            engine = URTStrategyEngine(loader, cfg)
            data = engine.screen_universe(
                stocks,
                as_of_end_date=effective,
                require_pass=require_pass,
            )
            data = _apply_quality_filter(data)
            data.sort(key=lambda x: float(x.get("score") or 0), reverse=True)
            data_source = "realtime"

        parameters_out = {
            "ma_period": cfg.get("ma_period"),
            "volume_lookback": cfg.get("volume_lookback"),
            "volume_multiple": cfg.get("volume_multiple"),
            "min_score": cfg.get("min_score"),
            "yang_rule_a": cfg.get("yang_rule_a"),
            "yang_rule_b": cfg.get("yang_rule_b"),
            "use_turnover": cfg.get("use_turnover"),
            "use_volume_ratio": cfg.get("use_volume_ratio"),
            "min_turnover": cfg.get("min_turnover"),
            "min_volume_ratio": cfg.get("min_volume_ratio"),
            "limit": limit,
            "boards": board_keys,
            "config_id": resolved_id,
            "market": mkt,
            "screening_date_requested": req_norm,
            "screening_date_effective": effective,
            "data_source": data_source,
            "prefer_cache": bool(prefer_cache) and not force_realtime,
            "trace_only": bool(trace_only),
            "include_non_buy": bool(include_non_buy),
            "non_buy_available_count": int(non_buy_available_count),
            "skip_screening_filters": bool(skip_screening_filters),
            "signal_quality_mode": quality_mode,
            "signal_quality_mode_label": signal_quality_mode_label(quality_mode),
        }
        out: Dict[str, Any] = {
            "success": True,
            "data": data,
            "total": len(data),
            "strategy_name": "上升趋势策略",
            "scope": scope,
            "parameters": parameters_out,
            "search_date": effective,
            "data_source": data_source,
            "prefer_cache": bool(prefer_cache) and not force_realtime,
            "trace_only": bool(trace_only),
            "include_non_buy": bool(include_non_buy),
            "non_buy_available_count": int(non_buy_available_count),
            "skip_screening_filters": bool(skip_screening_filters),
            "signal_quality_mode": quality_mode,
            "signal_quality_mode_label": signal_quality_mode_label(quality_mode),
        }
        if hint:
            out["message"] = hint
        if resolved_id is not None:
            freshness = get_trace_freshness(db, config_id=int(resolved_id))
            out["config_updated_at"] = freshness.get("config_updated_at")
            out["trace_computed_at"] = freshness.get("trace_computed_at")
            # 仅读缓存时「陈旧」有意义；实时重算不标 stale
            out["stale"] = bool(freshness.get("stale")) and data_source == "urt_signal_trace"
            out["need_recompute"] = freshness.get("need_recompute")
            parameters_out["stale"] = out["stale"]
            parameters_out["need_recompute"] = out["need_recompute"]
        return out
