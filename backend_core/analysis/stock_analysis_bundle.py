# -*- coding: utf-8 -*-
"""个股分析统一编排：四策略 + 明细模块 + 综合交易计划。

供 GET /api/analysis/stock-analysis-bundle 调用；明细任务各自独立 Session，避免跨线程共用。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

_DETAIL_WORKERS = 7
_SH_TZ = timezone(timedelta(hours=8))


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() not in ("0", "false", "no", "off")


def _env_int(name: str, default: int, *, min_val: int = 1, max_val: int = 32) -> int:
    try:
        v = int(os.getenv(name, str(default)))
        return max(min_val, min(max_val, v))
    except (TypeError, ValueError):
        return default


# P1 服务端并发限流：2 连接/请求下默认 4 并发仅占 8 连接（远低于 15 上限）
_BUNDLE_SEMAPHORE_LIMIT = _env_int("SSA_CONCURRENCY_LIMIT", 4, min_val=1, max_val=16)
_BUNDLE_SEMAPHORE = threading.BoundedSemaphore(_BUNDLE_SEMAPHORE_LIMIT)


def _is_cn_trading_auction_window(day: str) -> bool:
    """判断给定日期是否为上海时区当日工作日且已过集合竞价开盘时间（09:15 后）。"""
    now_sh = datetime.now(_SH_TZ)
    today_s = now_sh.strftime("%Y-%m-%d")
    if str(day or "")[:10] != today_s:
        return False
    if now_sh.weekday() >= 5:
        return False
    return (now_sh.hour, now_sh.minute) >= (9, 15)


def _session_local():
    from backend_api.database import SessionLocal

    return SessionLocal()


def _err_section(message: str) -> Dict[str, Any]:
    return {"ok": False, "error": message or "失败", "payload": None}


def _compute_rs(db: Session, code: str, name: str, asof: Optional[str], market: str) -> Dict[str, Any]:
    from backend_core.indicators.rs_rating.service import get_rs_rating_for_stock

    code_n = str(code).strip()
    market_u = (market or "CN").upper()
    is_hk = market_u == "HK" or (len(code_n) == 5 and code_n.isdigit())
    is_cn = market_u != "HK" and len(code_n) == 6 and code_n.isdigit()
    if not is_hk and not is_cn:
        return {
            "ok": False,
            "data": None,
            "reason": "market_unsupported",
            "error": "相对强度 RS Rating 仅支持 A 股（6 位）或港股（5 位）",
            "payload": None,
        }
    result = get_rs_rating_for_stock(
        db,
        code_n,
        asof=asof,
        market_type="HK" if is_hk else "CN",
    )
    if not result.get("success") and result.get("reason") == "not_found":
        return {
            "ok": False,
            "data": None,
            "reason": result.get("reason"),
            "error": result.get("message") or "尚未预计算",
            "payload": {
                "success": False,
                "message": result.get("message") or "尚未预计算",
                "reason": result.get("reason"),
                "code": code_n,
                "name": name,
                "data": None,
            },
        }
    data = result.get("data") or {}
    if name and "name" not in data:
        data["name"] = name
    payload = {
        "success": True,
        "message": result.get("message") or "ok",
        "reason": result.get("reason"),
        "data": data,
    }
    return {
        "ok": True,
        "data": data,
        "reason": result.get("reason"),
        "error": None,
        "payload": payload,
    }


def _compute_fund_flow(db: Session, code: str) -> Dict[str, Any]:
    from backend_api.stock.stock_fund_flow import compute_daily_fund_flow

    body = compute_daily_fund_flow(db, code, days=20)
    if not body.get("success"):
        return {
            "ok": False,
            "data": None,
            "error": body.get("message") or "资金流向加载失败",
            "payload": body,
        }
    return {
        "ok": True,
        "data": body.get("data") or {},
        "error": None,
        "payload": body,
    }


def _compute_main_force_entry(
    db: Session,
    code: str,
    *,
    ctx: Any = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    from backend_api.stock.stock_fund_flow import compute_main_force_entry_response
    from backend_api.utils.equity_code import is_hk_equity_code

    if is_hk_equity_code(code):
        mfe_err = {
            "ok": False,
            "data": None,
            "error": "主力入场判定一期仅支持 A 股",
            "payload": None,
        }
        em_err = {
            "ok": False,
            "data": None,
            "error": "主力分档仅支持 A 股",
            "unsupported": True,
        }
        return mfe_err, em_err
    preloaded_quotes = getattr(ctx, "_latest_bars_raw", None) if ctx is not None else None
    body = compute_main_force_entry_response(
        db,
        code,
        days=60,
        include_em_daily_days=10,
        preloaded_quotes=preloaded_quotes,
    )
    em_raw = body.pop("_em_daily", None) if isinstance(body, dict) else None
    if isinstance(em_raw, dict) and em_raw.get("success") and em_raw.get("data"):
        em_out = {"ok": True, "data": em_raw.get("data"), "error": None}
    else:
        em_out = {
            "ok": False,
            "data": None,
            "error": (em_raw or {}).get("message") if isinstance(em_raw, dict) else "暂无主力分档数据",
            "empty": True,
        }
    if not body.get("success"):
        return (
            {
                "ok": False,
                "data": None,
                "error": body.get("message") or "主力入场判定暂不可用",
                "payload": body,
            },
            em_out,
        )
    return (
        {
            "ok": True,
            "data": body.get("data") or {},
            "error": None,
            "payload": body,
        },
        em_out,
    )


def _compute_margin(db: Session, code: str, *, market: str = "CN") -> Dict[str, Any]:
    from backend_api.stock.margin import compute_margin_bundle_for_stock

    if str(market or "CN").upper() == "HK" or (str(code).isdigit() and len(str(code)) == 5):
        return {
            "ok": False,
            "code": str(code).strip(),
            "series": [],
            "signal": None,
            "error": "两融仅支持 A 股",
            "unsupported": True,
        }
    return compute_margin_bundle_for_stock(db, code, days=60, with_lhb=True)


def _compute_auction(
    db: Session,
    code: str,
    *,
    trade_date: Optional[str] = None,
    use_realtime: bool = False,
    market: str = "CN",
) -> Dict[str, Any]:
    """集合竞价分级策略：
    - 非 A 股（如港股）：直接返回不支持（0 SQL / 0 外呼）；
    - 历史基准日 / 非交易日：仅读本地库，禁止外呼；
    - 交易日盘中（09:15 后）本地缺失：
      - SSA_AUCTION_LIVE_MODE=trading_async（默认）：主接口直接返回缺失并标记 can_async_refresh=True，
        由前端单股异步补拉（批量不外呼）；仅当 use_realtime=True 时同步尝试 live=True；
      - SSA_AUCTION_LIVE_MODE=off：一律只读本地库；
      - SSA_AUCTION_LIVE_MODE=legacy：保留旧行为。
    """
    from backend_api.services.auction_service import query_auction_stock, sh_today

    code_n = str(code or "").strip()
    market_u = (market or "CN").upper()
    if market_u == "HK" or (code_n.isdigit() and len(code_n) == 5):
        return {
            "ok": False,
            "data": None,
            "error": "集合竞价仅支持 A 股",
            "payload": None,
            "can_async_refresh": False,
        }

    day = (str(trade_date).strip()[:10] if trade_date else None) or sh_today()
    live_mode = (os.getenv("SSA_AUCTION_LIVE_MODE") or "trading_async").strip().lower()
    in_trading_window = _is_cn_trading_auction_window(day)

    try:
        body = query_auction_stock(
            db,
            code_n,
            trade_date=day,
            auction_phase="final",
            live=False,
        )
        if body.get("success") and body.get("data"):
            return {
                "ok": True,
                "data": body.get("data") or {},
                "error": None,
                "payload": body,
                "can_async_refresh": False,
            }

        should_sync_live = (
            (live_mode == "legacy")
            or (live_mode == "trading_async" and bool(use_realtime) and in_trading_window)
        )
        if should_sync_live:
            body = query_auction_stock(
                db,
                code_n,
                trade_date=day,
                auction_phase="final",
                live=True,
            )
            if body.get("success") and body.get("data"):
                return {
                    "ok": True,
                    "data": body.get("data") or {},
                    "error": None,
                    "payload": body,
                    "can_async_refresh": False,
                }

        can_async = bool(live_mode == "trading_async" and in_trading_window and not use_realtime)
        err = body.get("message") or "集合竞价暂无数据"
        return {
            "ok": False,
            "data": None,
            "error": err,
            "payload": body,
            "can_async_refresh": can_async,
            "trade_date": day,
        }
    except Exception as e:
        return {
            "ok": False,
            "data": None,
            "error": str(e) or "集合竞价加载失败",
            "payload": None,
            "can_async_refresh": False,
        }


def _compute_levels(
    db: Session,
    code: str,
    *,
    use_realtime: bool,
    ctx: Any = None,
) -> Dict[str, Any]:
    from backend_api.stock.stock_analysis_routes import _compute_levels_payload

    adjust = "none" if use_realtime else "qfq"
    preloaded_hist = None
    preloaded_adj_meta = None
    preloaded_rt = None
    if ctx is not None and ctx.has_latest_bars():
        preloaded_rt = getattr(ctx, "realtime_meta", None) if use_realtime else None
        effective_adj = "none" if (use_realtime and preloaded_rt and preloaded_rt.get("current_price") is not None) else adjust
        preloaded_hist, preloaded_adj_meta = ctx.bars_for_levels(adjust=effective_adj, max_bars=750)
    status, body = _compute_levels_payload(
        code,
        8,
        db=db,
        adjust=adjust,
        factor_source="auto",
        use_realtime=bool(use_realtime),
        preloaded_historical_data=preloaded_hist,
        preloaded_adj_meta=preloaded_adj_meta,
        preloaded_realtime_meta=preloaded_rt,
    )
    ok = bool(body.get("success") is not False and body.get("data"))
    fetched = {
        "httpOk": int(status) < 400,
        "ok": ok,
        "data": body.get("data") or {},
        "message": body.get("message") or "",
        "candidates": body.get("candidates") or [],
        "payload": body,
    }
    return {
        "ok": ok,
        "data": body.get("data") if ok else (body.get("data") or None),
        "error": None if ok else (body.get("message") or "阻力支撑计算失败"),
        "payload": fetched,
    }


def _compute_pattern(
    db: Session,
    code: str,
    name: str,
    *,
    asof: Optional[str],
    use_realtime: bool,
    gms_future: Optional[Future] = None,
    ctx: Any = None,
) -> Dict[str, Any]:
    from backend_api.stock.pattern_routes import _UNSET, _parse_types, _tactical_enrichment
    from backend_core.analysis.chart_patterns.engine import detect_all_counted
    from backend_core.analysis.chart_patterns.scanner import (
        apply_qfq_to_code_bars,
        normalize_price_adjust,
    )
    from backend_core.strategies.double_bottom.data_loader import (
        batch_load_ohlc_asc,
        load_names,
        resolve_effective_trade_date,
    )

    try:
        from backend_api.utils.adj_quotes import AdjQuotesError
    except ImportError:
        from utils.adj_quotes import AdjQuotesError  # type: ignore
    try:
        from backend_api.utils.equity_code import (
            infer_market_type,
            normalize_equity_code,
        )
    except ImportError:
        from utils.equity_code import (  # type: ignore
            infer_market_type,
            normalize_equity_code,
        )

    adjust_n = normalize_price_adjust("none" if use_realtime else "qfq")
    stock_code = normalize_equity_code(code) or str(code).strip()
    market = infer_market_type(stock_code) or "CN"
    lookback = 160
    realtime_meta: Optional[Dict[str, Any]] = None
    adj_meta: Optional[Dict[str, Any]] = None
    if ctx is not None:
        asof_s = ctx.asof
        realtime_meta = ctx.realtime_meta
        bars, bars_raw, adj_meta = ctx.bars_for_ohlc(lookback=lookback, adjust=adjust_n)
        names = {stock_code: ctx.name or name or ""}
    else:
        if use_realtime and not asof:
            from backend_core.analysis.realtime_bars import load_bars_with_realtime

            bars, realtime_meta, asof_s = load_bars_with_realtime(
                db, stock_code, lookback=lookback, asof=None, prefer_live=True
            )
        else:
            asof_s = resolve_effective_trade_date(db, asof, market=market)
            bars_map = batch_load_ohlc_asc(db, [stock_code], lookback=lookback, asof=asof_s)
            bars = bars_map.get(stock_code) or []
            if use_realtime:
                from backend_core.analysis.realtime_bars import apply_realtime_to_code_bars

                bars, realtime_meta = apply_realtime_to_code_bars(
                    db, stock_code, bars, prefer_live=True
                )
                if realtime_meta and realtime_meta.get("trade_date"):
                    asof_s = str(realtime_meta["trade_date"])[:10]
        bars_raw = list(bars)
        if adjust_n == "qfq":
            try:
                bars, adj_meta = apply_qfq_to_code_bars(
                    db,
                    stock_code,
                    bars,
                    refresh_factor=False,
                    factor_source="auto",
                )
            except AdjQuotesError as e:
                raise ValueError(e.message) from e
        names = load_names(db, [stock_code])
    type_list = _parse_types(None)
    cup_ref_bars = bars_raw if adjust_n == "qfq" else None
    if len(bars) >= 30:
        hits_all, invalidated_count = detect_all_counted(
            bars,
            types=type_list or None,
            include_invalidated=True,
            ref_bars=cup_ref_bars,
        )
    else:
        hits_all, invalidated_count = [], 0
    hits = [h for h in hits_all if str(h.get("status") or "") != "invalidated"]

    precomputed_gms: Any = _UNSET
    if gms_future is not None and _env_bool("SSA_GMS_DEDUPE_ENABLED", True):
        try:
            gms_pack = gms_future.result(timeout=15.0)
            if isinstance(gms_pack, dict) and gms_pack.get("asof") == str(asof_s or "")[:10]:
                precomputed_gms = gms_pack.get("gms")
        except Exception as e:
            logger.debug("pattern reuse GMS skip code=%s: %s", stock_code, e)
            precomputed_gms = _UNSET

    vp, confluence, rpe, gms, classic = _tactical_enrichment(
        db,
        bars,
        stock_code,
        asof_s,
        include_rpe=False,
        precomputed_gms=precomputed_gms,
    )
    from backend_core.analysis.market_structure import (
        aggregate_daily_to_weekly,
        analyze_market_structure,
    )
    from backend_core.analysis.pattern_tactical import (
        annotate_hits_breakout_probe,
        build_pattern_tactical,
        market_snapshot_from_bars,
    )
    from backend_core.analysis.swing_zigzag import (
        DEFAULT_FRACTAL,
        DEFAULT_MIN_SWING_BARS,
    )

    weekly_bars = aggregate_daily_to_weekly(bars, week_label="friday")
    weekly_ms = analyze_market_structure(
        weekly_bars,
        max_bars=max(40, min(120, len(weekly_bars))),
        fractal_left=DEFAULT_FRACTAL,
        fractal_right=DEFAULT_FRACTAL,
        min_swing_bars=max(1, DEFAULT_MIN_SWING_BARS // 2 or 1),
        max_points=12,
        period="weekly",
    )
    weekly_trend = str(weekly_ms.get("trend") or "") if weekly_ms.get("ok") else None

    tactical = build_pattern_tactical(
        hits_all,
        confluence=confluence,
        vp=vp,
        rpe=rpe,
        gms=gms,
        invalidated_count=invalidated_count,
        asof=asof_s,
        market=market_snapshot_from_bars(bars),
        classic=classic,
        bars=bars,
        weekly_trend=weekly_trend,
    )
    hits = annotate_hits_breakout_probe(hits, tactical)

    payload: Dict[str, Any] = {
        "success": True,
        "code": stock_code,
        "name": names.get(stock_code) or name or "",
        "asof": asof_s,
        "price_adjust": adjust_n,
        "bar_count": len(bars),
        "hit_count": len(hits),
        "invalidated_count": invalidated_count,
        "items": hits,
        "tactical": tactical,
        "use_realtime": bool(use_realtime),
    }
    if adj_meta:
        payload["adj_meta"] = adj_meta
    if realtime_meta:
        payload["realtime"] = realtime_meta
    return {
        "ok": True,
        "items": hits,
        "invalidated_count": invalidated_count,
        "code": stock_code,
        "name": payload["name"],
        "asof": asof_s or "",
        "price_adjust": adjust_n,
        "tactical": tactical,
        "error": None,
        "payload": payload,
    }


def _compute_swing(
    db: Session,
    code: str,
    name: str,
    *,
    asof: Optional[str],
    use_realtime: bool,
    pattern_short_bias: Optional[str] = None,
    rs_rank: Optional[float] = None,
    ctx: Any = None,
) -> Dict[str, Any]:
    from backend_core.analysis.chart_patterns.scanner import (
        apply_qfq_to_code_bars,
        normalize_price_adjust,
    )
    from backend_core.analysis.market_structure import (
        aggregate_daily_to_monthly,
        aggregate_daily_to_weekly,
        analyze_market_structure,
        contrast_with_pattern_bias,
        weekly_counter_trend_caution,
    )
    from backend_core.analysis.sepa.config import TrendConfig
    from backend_core.analysis.sepa.trend import compute_trend_template
    from backend_core.analysis.swing_zigzag import (
        DEFAULT_FRACTAL,
        DEFAULT_MIN_SWING_BARS,
    )
    from backend_core.strategies.double_bottom.data_loader import (
        batch_load_ohlc_asc,
        load_names,
        resolve_effective_trade_date,
    )

    try:
        from backend_api.utils.adj_quotes import AdjQuotesError
    except ImportError:
        from utils.adj_quotes import AdjQuotesError  # type: ignore
    try:
        from backend_api.utils.equity_code import (
            infer_market_type,
            normalize_equity_code,
        )
    except ImportError:
        from utils.equity_code import (  # type: ignore
            infer_market_type,
            normalize_equity_code,
        )

    adjust_n = normalize_price_adjust("none" if use_realtime else "qfq")
    stock_code = normalize_equity_code(code) or str(code).strip()
    market = infer_market_type(stock_code) or "CN"
    lookback = 180
    max_points = 12
    realtime_meta: Optional[Dict[str, Any]] = None
    adj_meta: Optional[Dict[str, Any]] = None
    daily_fetch = max(int(lookback), min(400, int(lookback) * 5))
    if ctx is not None:
        asof_s = ctx.asof
        realtime_meta = ctx.realtime_meta
        bars, _bars_raw_sw, adj_meta = ctx.bars_for_ohlc(lookback=daily_fetch, adjust=adjust_n)
        names = {stock_code: ctx.name or name or ""}
    else:
        if use_realtime and not asof:
            from backend_core.analysis.realtime_bars import load_bars_with_realtime

            bars, realtime_meta, asof_s = load_bars_with_realtime(
                db, stock_code, lookback=daily_fetch, asof=None, prefer_live=True
            )
        else:
            asof_s = resolve_effective_trade_date(db, asof, market=market)
            bars_map = batch_load_ohlc_asc(db, [stock_code], lookback=daily_fetch, asof=asof_s)
            bars = bars_map.get(stock_code) or []
            if use_realtime:
                from backend_core.analysis.realtime_bars import apply_realtime_to_code_bars

                bars, realtime_meta = apply_realtime_to_code_bars(
                    db, stock_code, bars, prefer_live=True
                )
                if realtime_meta and realtime_meta.get("trade_date"):
                    asof_s = str(realtime_meta["trade_date"])[:10]
        if adjust_n == "qfq":
            try:
                bars, adj_meta = apply_qfq_to_code_bars(
                    db,
                    stock_code,
                    bars,
                    refresh_factor=False,
                    factor_source="auto",
                )
            except AdjQuotesError as e:
                raise ValueError(e.message) from e
        names = load_names(db, [stock_code])

    daily_bars = bars[-int(lookback) :] if len(bars) > int(lookback) else bars
    ms = analyze_market_structure(
        daily_bars,
        max_bars=lookback,
        fractal_left=DEFAULT_FRACTAL,
        fractal_right=DEFAULT_FRACTAL,
        min_swing_bars=DEFAULT_MIN_SWING_BARS,
        max_points=max_points,
        period="daily",
    )
    contrast = contrast_with_pattern_bias(
        str(ms.get("trend") or ""),
        pattern_short_bias,
        period_zh="日线",
    )
    ms["pattern_contrast"] = contrast

    weekly_bars = aggregate_daily_to_weekly(bars, week_label="friday")
    weekly_lookback = max(40, min(120, int(lookback) // 2 + 20))
    weekly_ms = analyze_market_structure(
        weekly_bars,
        max_bars=weekly_lookback,
        fractal_left=DEFAULT_FRACTAL,
        fractal_right=DEFAULT_FRACTAL,
        min_swing_bars=max(1, DEFAULT_MIN_SWING_BARS // 2 or 1),
        max_points=max_points,
        period="weekly",
    )
    weekly_contrast = contrast_with_pattern_bias(
        str(weekly_ms.get("trend") or ""),
        pattern_short_bias,
        period_zh="周线",
    )
    weekly_ms["pattern_contrast"] = weekly_contrast

    # P0：月线市场结构 + SEPA 8 条趋势模板
    monthly_bars = aggregate_daily_to_monthly(bars)
    monthly_ms = analyze_market_structure(
        monthly_bars,
        max_bars=max(24, min(60, len(monthly_bars))),
        fractal_left=2,
        fractal_right=2,
        min_swing_bars=1,
        max_points=10,
        period="monthly",
    )
    try:
        # 个股分析采用 A 股看盘口径 MA60 / MA120 / MA200（SEPA 独立选股默认 50/150/200 不变）
        cn_trend_cfg = TrendConfig(ma_short=60, ma_mid=120, ma_long=200)
        sepa_trend = compute_trend_template(bars, rs_rank=rs_rank, cfg=cn_trend_cfg)
        metrics = sepa_trend.get("metrics")
        if isinstance(metrics, dict) and metrics:
            if metrics.get("ma50") is not None:
                metrics["ma60"] = metrics.get("ma50")
            if metrics.get("ma150") is not None:
                metrics["ma120"] = metrics.get("ma150")
            metrics["ma_periods"] = [60, 120, 200]
            metrics["ma_basis"] = "cn_60_120_200"
    except Exception as e:
        logger.debug("sepa trend template compute failed code=%s: %s", stock_code, e)
        sepa_trend = {"ok": False, "ok_count": 0, "conditions": {}, "metrics": {}, "failed": [], "reason": str(e)}

    caution = weekly_counter_trend_caution(
        str(weekly_ms.get("trend") or ""),
        pattern_short_bias,
    )
    if caution:
        ms["counter_trend_caution"] = True
        ms["counter_trend_note"] = caution.get("text")
        weekly_ms["counter_trend_caution"] = True
        weekly_ms["counter_trend_note"] = caution.get("text")
    else:
        ms["counter_trend_caution"] = False
        ms["counter_trend_note"] = None
        weekly_ms["counter_trend_caution"] = False
        weekly_ms["counter_trend_note"] = None

    price_adjust = {
        "mode": adjust_n,
        "applied": bool(adjust_n == "qfq"),
    }
    if isinstance(adj_meta, dict):
        price_adjust.update(adj_meta)

    out: Dict[str, Any] = {
        "success": True,
        "code": stock_code,
        "name": names.get(stock_code) or name or "",
        "asof": ms.get("asof") or asof_s,
        "price_adjust": price_adjust,
        "market_structure": ms,
        "weekly": weekly_ms,
        "monthly": monthly_ms,
        "sepa_trend": sepa_trend,
        "counter_trend_caution": bool(caution),
        "counter_trend_note": (caution or {}).get("text") if caution else None,
        "use_realtime": bool(use_realtime),
    }
    if realtime_meta:
        out["realtime"] = realtime_meta
    ok = bool(ms.get("ok") is not False)
    return {
        "ok": ok,
        "data": out,
        "code": stock_code,
        "name": out["name"],
        "asof": out.get("asof") or "",
        "error": None,
        "payload": out,
    }


def _compute_gann(
    db: Session,
    code: str,
    name: str,
    *,
    asof: Optional[str],
    use_realtime: bool,
    ctx: Any = None,
) -> Dict[str, Any]:
    from backend_core.analysis.chart_patterns.scanner import (
        apply_qfq_to_code_bars,
        normalize_price_adjust,
    )
    from backend_core.analysis.gann_trend import analyze_gann_trend
    from backend_core.analysis.swing_zigzag import (
        DEFAULT_FRACTAL,
        DEFAULT_MIN_SWING_BARS,
    )
    from backend_core.strategies.double_bottom.data_loader import (
        batch_load_ohlc_asc,
        load_names,
        resolve_effective_trade_date,
    )

    try:
        from backend_api.utils.adj_quotes import AdjQuotesError
    except ImportError:
        from utils.adj_quotes import AdjQuotesError  # type: ignore
    try:
        from backend_api.utils.equity_code import (
            infer_market_type,
            normalize_equity_code,
        )
    except ImportError:
        from utils.equity_code import (  # type: ignore
            infer_market_type,
            normalize_equity_code,
        )

    adjust_n = normalize_price_adjust("none" if use_realtime else "qfq")
    stock_code = normalize_equity_code(code) or str(code).strip()
    market = infer_market_type(stock_code) or "CN"
    lookback = 180
    realtime_meta: Optional[Dict[str, Any]] = None
    adj_meta: Optional[Dict[str, Any]] = None
    if ctx is not None:
        asof_s = ctx.asof
        realtime_meta = ctx.realtime_meta
        bars, _bars_raw_gn, adj_meta = ctx.bars_for_ohlc(lookback=int(lookback), adjust=adjust_n)
        names = {stock_code: ctx.name or name or ""}
    else:
        if use_realtime and not asof:
            from backend_core.analysis.realtime_bars import load_bars_with_realtime

            bars, realtime_meta, asof_s = load_bars_with_realtime(
                db, stock_code, lookback=int(lookback), asof=None, prefer_live=True
            )
        else:
            asof_s = resolve_effective_trade_date(db, asof, market=market)
            bars_map = batch_load_ohlc_asc(db, [stock_code], lookback=int(lookback), asof=asof_s)
            bars = bars_map.get(stock_code) or []
            if use_realtime:
                from backend_core.analysis.realtime_bars import apply_realtime_to_code_bars

                bars, realtime_meta = apply_realtime_to_code_bars(
                    db, stock_code, bars, prefer_live=True
                )
                if realtime_meta and realtime_meta.get("trade_date"):
                    asof_s = str(realtime_meta["trade_date"])[:10]
        if adjust_n == "qfq":
            try:
                bars, adj_meta = apply_qfq_to_code_bars(
                    db,
                    stock_code,
                    bars,
                    refresh_factor=False,
                    factor_source="auto",
                )
            except AdjQuotesError as e:
                raise ValueError(e.message) from e
        names = load_names(db, [stock_code])

    daily_bars = bars[-int(lookback) :] if len(bars) > int(lookback) else bars
    gann = analyze_gann_trend(
        daily_bars,
        max_bars=lookback,
        fractal_left=DEFAULT_FRACTAL,
        fractal_right=DEFAULT_FRACTAL,
        min_swing_bars=DEFAULT_MIN_SWING_BARS,
        scale_override=None,
    )
    price_adjust = {
        "mode": adjust_n,
        "applied": bool(adjust_n == "qfq"),
    }
    if isinstance(adj_meta, dict):
        price_adjust.update(adj_meta)

    out: Dict[str, Any] = {
        "success": True,
        "code": stock_code,
        "name": names.get(stock_code) or name or "",
        "asof": gann.get("asof") or asof_s,
        "price_adjust": price_adjust,
        "gann_trend": gann,
        "use_realtime": bool(use_realtime),
    }
    if realtime_meta:
        out["realtime"] = realtime_meta
    g = gann or {}
    return {
        "ok": bool(g.get("ok")),
        "data": out,
        "code": stock_code,
        "name": out["name"],
        "asof": out.get("asof") or "",
        "error": None,
        "payload": out,
    }


def _run_with_own_session(fn: Callable[[Session], Dict[str, Any]], label: str) -> Dict[str, Any]:
    db = _session_local()
    try:
        return fn(db)
    except Exception as e:
        logger.exception("stock-analysis-bundle detail %s failed", label)
        try:
            db.rollback()
        except Exception:
            pass
        return _err_section(str(e) or f"{label}失败")
    finally:
        try:
            db.close()
        except Exception:
            pass


def _compute_market_context(
    db: Session,
    *,
    code: str,
    market: str,
    asof: Optional[str],
) -> Dict[str, Any]:
    from backend_core.analysis.market_context import compute_market_context

    return compute_market_context(db, code=code, market=market, asof=asof)


def _compute_fundamental_flags(
    db: Session,
    *,
    code: str,
    name: str,
    market: str,
    asof: Optional[str],
) -> Dict[str, Any]:
    from backend_core.analysis.fundamental_flags import compute_fundamental_flags

    return compute_fundamental_flags(db, code=code, name=name, market=market, asof=asof)


def _build_trade_plan(
    db: Session,
    *,
    code: str,
    name: str,
    trade_date: Optional[str],
    strategy_data: Optional[Dict[str, Any]],
    levels: Optional[Dict[str, Any]],
    pattern: Optional[Dict[str, Any]],
    swing: Optional[Dict[str, Any]],
    gann: Optional[Dict[str, Any]],
    rs: Optional[Dict[str, Any]] = None,
    fund_flow: Optional[Dict[str, Any]] = None,
    main_force_entry: Optional[Dict[str, Any]] = None,
    auction: Optional[Dict[str, Any]] = None,
    market_context: Optional[Dict[str, Any]] = None,
    fundamental_flags: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    from backend_core.analysis.integrated_trade_plan import (
        _pick_primary_strategy,
        build_integrated_trade_plan,
    )
    from backend_core.analysis.stock_multi_strategy import collect_strategy_raw_rows
    from backend_core.analysis.strategy_odds import fetch_strategy_odds_profile

    strategy_pack = None
    if isinstance(strategy_data, dict):
        # collect_stock_multi_strategy_check 返回已含 summaries；trade plan 期望 strategy_pack
        if strategy_data.get("summaries"):
            strategy_pack = {
                "summaries": strategy_data.get("summaries"),
                "trade_date": strategy_data.get("trade_date") or trade_date,
                "stock": strategy_data.get("stock"),
            }
        elif strategy_data.get("strategy_pack"):
            strategy_pack = strategy_data.get("strategy_pack")
    if not isinstance(strategy_pack, dict) or not strategy_pack.get("summaries"):
        strategy_pack = collect_strategy_raw_rows(db, code=code, date=trade_date)

    snapshots_levels = None
    if levels and levels.get("data"):
        snapshots_levels = {"data": levels.get("data")}
    snapshots_pattern = None
    if pattern and (pattern.get("tactical") is not None or pattern.get("items")):
        snapshots_pattern = {
            "tactical": pattern.get("tactical"),
            "items": pattern.get("items") or [],
        }
    snapshots_swing = None
    if swing and swing.get("data"):
        snapshots_swing = {"data": swing.get("data")}
    snapshots_gann = None
    if gann and gann.get("data"):
        snapshots_gann = {"data": gann.get("data")}

    # P2：根据命中主策略读取真实回测胜率/赔率摘要（无数据优雅降级）
    odds_profile = None
    try:
        sums = (strategy_pack or {}).get("summaries") if isinstance(strategy_pack, dict) else {}
        primary_key = _pick_primary_strategy(sums if isinstance(sums, dict) else {})
        if primary_key and primary_key != "none":
            odds_profile = fetch_strategy_odds_profile(db, primary_key)
    except Exception as e:
        logger.debug("fetch_strategy_odds_profile skip code=%s: %s", code, e)
        odds_profile = None

    ctx = {
        "meta": {
            "code": code,
            "name": name or "",
            "trade_date": trade_date or (strategy_pack or {}).get("trade_date"),
        },
        "strategy_pack": strategy_pack,
        "levels": snapshots_levels,
        "pattern": snapshots_pattern,
        "swing": snapshots_swing,
        "gann": snapshots_gann,
        "rs": rs if isinstance(rs, dict) else None,
        "fund_flow": fund_flow if isinstance(fund_flow, dict) else None,
        "main_force_entry": main_force_entry if isinstance(main_force_entry, dict) else None,
        "auction": auction if isinstance(auction, dict) else None,
        "market_context": market_context if isinstance(market_context, dict) else None,
        "fundamental_flags": fundamental_flags if isinstance(fundamental_flags, dict) else None,
        "odds_profile": odds_profile,
        "trash_filter": None,
    }
    try:
        from backend_core.analysis.trash_stock_filter import evaluate_stock_trash_detail

        ctx["trash_filter"] = evaluate_stock_trash_detail(
            db,
            code=code,
            name=name or "",
            asof_date=trade_date or (strategy_pack or {}).get("trade_date"),
        )
    except Exception as e:
        logger.debug("evaluate_stock_trash_detail skip code=%s: %s", code, e)
        ctx["trash_filter"] = None
    plan = build_integrated_trade_plan(ctx)
    return {
        "ok": True,
        "plan": plan,
        "code": code,
        "name": name or "",
        "trade_date": ctx["meta"].get("trade_date") or trade_date or "",
        "error": None,
    }


def _resolve_stock(db: Session, raw: str) -> Dict[str, Any]:
    from backend_api.stock.stock_analysis_routes import resolve_levels_stock_identifier

    return resolve_levels_stock_identifier(db, raw)


def build_stock_analysis_bundle(
    db: Session,
    *,
    code: str,
    name: str = "",
    date: Optional[str] = None,
    strategies: Optional[List[str]] = None,
    use_realtime: bool = False,
) -> Dict[str, Any]:
    """
    编排个股分析全包。

    返回:
      - 成功: {"success": True, "data": {...}}
      - 歧义/未找到: {"success": False, "message": ..., "candidates": [...], "http_status": 400|404}
    """
    raw = (code or "").strip()
    if not raw:
        return {
            "success": False,
            "message": "请提供股票代码或名称",
            "candidates": [],
            "http_status": 400,
        }

    from backend_core.analysis.stock_multi_strategy import collect_stock_multi_strategy_check

    resolved = _resolve_stock(db, raw)
    status = resolved.get("status")
    if status == "ambiguous":
        return {
            "success": False,
            "message": resolved.get("message") or "匹配到多只股票，请选择",
            "candidates": resolved.get("candidates") or [],
            "http_status": 400,
        }
    if status == "not_found" or not resolved.get("code"):
        return {
            "success": False,
            "message": resolved.get("message") or "未找到匹配股票",
            "candidates": [],
            "http_status": 404,
        }

    code_n = str(resolved["code"])
    name_n = (resolved.get("name") or name or "").strip()
    market = (resolved.get("market") or resolved.get("market_type") or "CN").upper()
    strat_list = strategies or ["gms", "urt", "sbbr", "csb"]
    asof_for_details = None if use_realtime else ((str(date).strip()[:10] if date else None) or None)

    t_start = time.perf_counter()
    _BUNDLE_SEMAPHORE.acquire()
    pool_wait_ms = (time.perf_counter() - t_start) * 1000.0
    try:
        return _build_stock_analysis_bundle_inner(
            db,
            code_n=code_n,
            name_n=name_n,
            market=market,
            date=date,
            strat_list=strat_list,
            asof_for_details=asof_for_details,
            use_realtime=bool(use_realtime),
            pool_wait_ms=pool_wait_ms,
        )
    finally:
        _BUNDLE_SEMAPHORE.release()


def _extract_gms_snapshot_from_strategy(strategy_res: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not isinstance(strategy_res, dict):
        return None
    sp = strategy_res.get("strategy_pack") if isinstance(strategy_res.get("strategy_pack"), dict) else {}
    sums = sp.get("summaries") if isinstance(sp.get("summaries"), dict) else {}
    pack = sums.get("gms")
    if not isinstance(pack, dict):
        return None
    detail = pack.get("detail") if isinstance(pack.get("detail"), dict) else {}
    sc = pack.get("score")
    if sc is None:
        for k in ("score_total", "total_score", "score"):
            if detail.get(k) is not None:
                sc = detail.get(k)
                break
    gms_out = None
    if sc is not None:
        gms_out = {
            "score": sc,
            "score_total": sc,
            "hit": bool(pack.get("hit")),
            "label": pack.get("label"),
            "detail": detail or None,
        }
    return {
        "asof": str(strategy_res.get("trade_date") or "")[:10],
        "gms": gms_out,
    }


def _run_isolated_on_session(
    db: Session,
    fn: Callable[[Session], Any],
    label: str,
    default_err_fn: Optional[Callable[[str], Any]] = None,
) -> Any:
    """在共用 Session 内使用 SAVEPOINT 隔离单个子模块异常，避免污染主事务。"""
    try:
        with db.begin_nested():
            return fn(db)
    except Exception as e:
        logger.exception("stock-analysis-bundle detail %s failed", label)
        msg = str(e) or f"{label}失败"
        return default_err_fn(msg) if default_err_fn else _err_section(msg)


def _build_stock_analysis_bundle_inner(
    db: Session,
    *,
    code_n: str,
    name_n: str,
    market: str,
    date: Optional[str],
    strat_list: List[str],
    asof_for_details: Optional[str],
    use_realtime: bool,
    pool_wait_ms: float,
) -> Dict[str, Any]:
    from backend_core.analysis.stock_multi_strategy import collect_stock_multi_strategy_check

    t_inner = time.perf_counter()
    gms_future: Optional[Future] = Future() if ("gms" in strat_list and _env_bool("SSA_GMS_DEDUPE_ENABLED", True)) else None

    def job_strategy(s: Session) -> Dict[str, Any]:
        try:
            out = collect_stock_multi_strategy_check(
                s,
                code=code_n,
                name=name_n,
                date=date,
                strategies=strat_list,
                use_realtime=bool(use_realtime),
            )
            if gms_future is not None and not gms_future.done():
                gms_future.set_result(_extract_gms_snapshot_from_strategy(out))
            return out
        except Exception as exc:
            if gms_future is not None and not gms_future.done():
                gms_future.set_result(None)
            raise exc

    def job_rs(s: Session) -> Dict[str, Any]:
        return _compute_rs(s, code_n, name_n, asof_for_details, market)

    def job_ff(s: Session) -> Dict[str, Any]:
        return _compute_fund_flow(s, code_n)

    def job_mfe(s: Session) -> Dict[str, Any]:
        return _compute_main_force_entry(s, code_n)

    def job_auction(s: Session) -> Dict[str, Any]:
        return _compute_auction(
            s,
            code_n,
            trade_date=asof_for_details,
            use_realtime=bool(use_realtime),
            market=market,
        )

    def job_market_context(s: Session) -> Dict[str, Any]:
        return _compute_market_context(
            s,
            code=code_n,
            market=market,
            asof=asof_for_details,
        )

    def job_fundamental_flags(s: Session) -> Dict[str, Any]:
        return _compute_fundamental_flags(
            s,
            code=code_n,
            name=name_n,
            market=market,
            asof=asof_for_details,
        )

    use_ctx = _env_bool("SSA_BUNDLE_CONTEXT_ENABLED", True)
    em_fund_flow: Dict[str, Any] = {"ok": False, "data": None, "error": "暂无主力分档数据"}
    margin_sec: Dict[str, Any] = {"ok": False, "code": code_n, "series": [], "signal": None, "error": "无两融数据"}

    if use_ctx:
        # P1 2-连接架构：子线程独立连接跑 strategy，主连接用 SAVEPOINT 跑共享上下文 + 明细计算
        with ThreadPoolExecutor(max_workers=1) as pool:
            strat_fut = pool.submit(_run_with_own_session, job_strategy, "strategy")

            ctx = None
            try:
                from backend_core.analysis.stock_analysis_context import StockAnalysisContext

                with db.begin_nested():
                    ctx = StockAnalysisContext.build(
                        db,
                        code=code_n,
                        name=name_n,
                        market=market,
                        asof=asof_for_details,
                        use_realtime=bool(use_realtime),
                    )
            except Exception as e:
                logger.warning("StockAnalysisContext build fallback code=%s: %s", code_n, e)
                ctx = None

            rs = _run_isolated_on_session(db, job_rs, "rs")
            fund_flow = _run_isolated_on_session(db, job_ff, "fund_flow")
            mfe_pair = _run_isolated_on_session(
                db,
                lambda s: _compute_main_force_entry(s, code_n, ctx=ctx),
                "main_force_entry",
                default_err_fn=lambda msg: (_err_section(msg), {"ok": False, "data": None, "error": msg}),
            )
            if isinstance(mfe_pair, tuple) and len(mfe_pair) == 2:
                main_force_entry, em_fund_flow = mfe_pair
            else:
                main_force_entry = mfe_pair if isinstance(mfe_pair, dict) else _err_section("主力入场判定暂不可用")
            margin_sec = _run_isolated_on_session(
                db,
                lambda s: _compute_margin(s, code_n, market=market),
                "margin",
                default_err_fn=lambda msg: {"ok": False, "code": code_n, "series": [], "signal": None, "error": msg},
            )
            auction = _run_isolated_on_session(db, job_auction, "auction")
            levels = _run_isolated_on_session(
                db,
                lambda s: _compute_levels(s, code_n, use_realtime=bool(use_realtime), ctx=ctx),
                "levels",
            )
            gann = _run_isolated_on_session(
                db,
                lambda s: _compute_gann(
                    s, code_n, name_n, asof=asof_for_details, use_realtime=bool(use_realtime), ctx=ctx
                ),
                "gann",
            )
            market_context = _run_isolated_on_session(db, job_market_context, "market_context")
            fundamental_flags = _run_isolated_on_session(db, job_fundamental_flags, "fundamental_flags")
            pattern = _run_isolated_on_session(
                db,
                lambda s: _compute_pattern(
                    s,
                    code_n,
                    name_n,
                    asof=asof_for_details,
                    use_realtime=bool(use_realtime),
                    gms_future=gms_future,
                    ctx=ctx,
                ),
                "pattern",
            )
            try:
                strategy_raw = strat_fut.result()
            except Exception as e:
                strategy_raw = _err_section(str(e) or "strategy失败")
    else:
        def job_mfe_legacy(s: Session) -> Dict[str, Any]:
            mfe_r, _em_r = _compute_main_force_entry(s, code_n)
            return mfe_r

        def job_levels(s: Session) -> Dict[str, Any]:
            return _compute_levels(s, code_n, use_realtime=bool(use_realtime))

        def job_pattern(s: Session) -> Dict[str, Any]:
            return _compute_pattern(
                s,
                code_n,
                name_n,
                asof=asof_for_details,
                use_realtime=bool(use_realtime),
                gms_future=gms_future,
            )

        def job_gann(s: Session) -> Dict[str, Any]:
            return _compute_gann(
                s,
                code_n,
                name_n,
                asof=asof_for_details,
                use_realtime=bool(use_realtime),
            )

        parallel_specs: List[Tuple[str, Callable[[Session], Dict[str, Any]]]] = [
            ("strategy", job_strategy),
            ("rs", job_rs),
            ("fund_flow", job_ff),
            ("main_force_entry", job_mfe_legacy),
            ("auction", job_auction),
            ("levels", job_levels),
            ("pattern", job_pattern),
            ("gann", job_gann),
            ("market_context", job_market_context),
            ("fundamental_flags", job_fundamental_flags),
        ]
        results: Dict[str, Dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=_DETAIL_WORKERS) as pool:
            futures = {
                pool.submit(_run_with_own_session, fn, label): label
                for label, fn in parallel_specs
            }
            for fut in as_completed(futures):
                label = futures[fut]
                try:
                    results[label] = fut.result()
                except Exception as e:
                    results[label] = _err_section(str(e) or f"{label}失败")

        ctx = None
        rs = results.get("rs") or _err_section("相对强度加载失败")
        fund_flow = results.get("fund_flow") or _err_section("资金流向加载失败")
        main_force_entry = results.get("main_force_entry") or _err_section(
            "主力入场判定暂不可用"
        )
        auction = results.get("auction") or _err_section("集合竞价加载失败")
        levels = results.get("levels") or _err_section("阻力支撑计算失败")
        pattern = results.get("pattern") or _err_section("形态识别失败")
        gann = results.get("gann") or _err_section("江恩趋势分析失败")
        market_context = results.get("market_context") or _err_section("大盘/板块环境加载失败")
        fundamental_flags = results.get("fundamental_flags") or _err_section("基本面/公告排雷加载失败")
        strategy_raw = results.get("strategy") or {}
    strategy_data: Optional[Dict[str, Any]] = None
    strategy_error: Optional[str] = None
    if isinstance(strategy_raw, dict) and strategy_raw.get("ok") is False and "results" not in strategy_raw:
        strategy_error = str(strategy_raw.get("error") or "个股多策略分析失败")
    elif isinstance(strategy_raw, dict):
        strategy_data = strategy_raw
    else:
        strategy_error = "个股多策略分析失败"

    trade_date = ""
    if use_realtime and isinstance(strategy_data, dict):
        trade_date = (
            strategy_data.get("realtime_trade_date")
            or ((strategy_data.get("realtime") or {}).get("trade_date"))
            or strategy_data.get("trade_date")
            or (date or "")
        )
    elif isinstance(strategy_data, dict):
        trade_date = strategy_data.get("trade_date") or (date or "")
    else:
        trade_date = date or ""
    trade_date = str(trade_date or "")[:10]
    stock = (
        (strategy_data or {}).get("stock")
        if isinstance(strategy_data, dict)
        else None
    ) or {"code": code_n, "name": name_n}

    # 补齐 pattern 失败时的结构字段，供前端渲染
    if not pattern.get("ok"):
        pattern.setdefault("items", [])
        pattern.setdefault("code", code_n)
        pattern.setdefault("name", name_n)
        pattern.setdefault("asof", trade_date or "")
        pattern.setdefault("price_adjust", "none" if use_realtime else "qfq")
        pattern.setdefault("tactical", None)
        pattern.setdefault("invalidated_count", 0)

    bias = None
    if pattern.get("ok") and isinstance(pattern.get("tactical"), dict):
        bias = pattern["tactical"].get("short_bias")

    rs_rank_val = None
    if isinstance(rs, dict) and rs.get("ok") and isinstance(rs.get("data"), dict):
        raw_rs = rs["data"].get("rs_rating")
        if raw_rs is not None:
            try:
                rs_rank_val = float(raw_rs)
            except (TypeError, ValueError):
                rs_rank_val = None

    if use_ctx:
        swing = _run_isolated_on_session(
            db,
            lambda s: _compute_swing(
                s,
                code_n,
                name_n,
                asof=asof_for_details,
                use_realtime=bool(use_realtime),
                pattern_short_bias=str(bias) if bias else None,
                rs_rank=rs_rank_val,
                ctx=ctx,
            ),
            "swing",
        )
    else:
        swing = _run_with_own_session(
            lambda s: _compute_swing(
                s,
                code_n,
                name_n,
                asof=asof_for_details,
                use_realtime=bool(use_realtime),
                pattern_short_bias=str(bias) if bias else None,
                rs_rank=rs_rank_val,
            ),
            "swing",
        )
    if not swing.get("ok"):
        swing.setdefault("data", None)
        swing.setdefault("code", code_n)
        swing.setdefault("name", name_n)
        swing.setdefault("asof", trade_date or "")

    trade_plan: Dict[str, Any]
    try:
        trade_plan = _build_trade_plan(
            db,
            code=code_n,
            name=name_n,
            trade_date=trade_date or None,
            strategy_data=strategy_data,
            levels=levels if levels.get("ok") else None,
            pattern=pattern if pattern.get("ok") else None,
            swing=swing if swing.get("ok") else None,
            gann=gann if gann.get("ok") else None,
            rs=rs if rs.get("ok") else None,
            fund_flow=fund_flow if fund_flow.get("ok") else None,
            main_force_entry=main_force_entry if main_force_entry.get("ok") else None,
            auction=auction if auction.get("ok") else None,
            market_context=market_context if market_context.get("ok") else None,
            fundamental_flags=fundamental_flags if fundamental_flags.get("ok") else None,
        )
    except Exception as e:
        logger.exception("stock-analysis-bundle trade_plan failed code=%s", code_n)
        try:
            db.rollback()
        except Exception:
            pass
        trade_plan = {
            "ok": False,
            "plan": None,
            "code": code_n,
            "name": name_n,
            "trade_date": trade_date or "",
            "error": str(e) or "综合交易策略合成失败",
        }

    data = {
        "strategy": strategy_data,
        "strategy_error": strategy_error,
        "stock": stock,
        "trade_date": trade_date,
        "use_realtime": bool(use_realtime),
        "realtime": (strategy_data or {}).get("realtime") if strategy_data else None,
        "rs": rs,
        "fund_flow": fund_flow,
        "em_fund_flow": em_fund_flow if use_ctx else None,
        "margin": margin_sec if use_ctx else None,
        "main_force_entry": main_force_entry,
        "auction": auction,
        "levels": levels,
        "pattern": pattern,
        "swing": swing,
        "gann": gann,
        "market_context": market_context,
        "fundamental_flags": fundamental_flags,
        "trade_plan": trade_plan,
    }
    total_ms = (time.perf_counter() - t_inner) * 1000.0
    partial_fail_count = sum(
        1
        for sec in (rs, fund_flow, main_force_entry, auction, levels, pattern, swing, gann, trade_plan)
        if isinstance(sec, dict) and not sec.get("ok")
    )
    logger.info(
        "stock-analysis-bundle code=%s market=%s rt=%s total_ms=%.1f pool_wait_ms=%.1f partial_fail=%d",
        code_n,
        market,
        bool(use_realtime),
        total_ms,
        pool_wait_ms,
        partial_fail_count,
    )
    return {"success": True, "data": data}
