# -*- coding: utf-8 -*-
"""分析页 · 波段与趋势结构 API。"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from backend_api.database import get_db
from backend_api.permissions import require_permission

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/analysis/market-structure", tags=["波段与趋势"])


@router.get("/{code}")
async def market_structure_for_stock(
    code: str,
    asof: Optional[str] = Query(None),
    lookback: int = Query(180, ge=60, le=400),
    adjust: str = Query("none", description="价格口径：none=不复权，qfq=前复权现算"),
    refresh_factor: bool = Query(False),
    factor_source: str = Query("auto"),
    max_points: int = Query(12, ge=4, le=24),
    pattern_short_bias: Optional[str] = Query(
        None,
        description="可选：形态 tactical.short_bias，用于生成对照句（不改写趋势）",
    ),
    use_realtime: bool = Query(
        False, description="叠加最新实时价为当日 K 线末根后再算波段结构"
    ),
    db: Session = Depends(get_db),
    _perm: None = Depends(require_permission("channel.analyze.tab.technical")),
):
    from backend_api.stock.stock_analysis_routes import resolve_levels_stock_identifier
    from backend_core.analysis.chart_patterns.scanner import (
        apply_qfq_to_code_bars,
        normalize_price_adjust,
    )
    from backend_core.analysis.market_structure import (
        aggregate_daily_to_weekly,
        analyze_market_structure,
        contrast_with_pattern_bias,
        weekly_counter_trend_caution,
    )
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

    try:
        adjust_n = normalize_price_adjust(adjust)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    resolved = resolve_levels_stock_identifier(db, code)
    status = resolved.get("status")
    if status == "ambiguous":
        raise HTTPException(status_code=400, detail={"message": "代码不唯一", **resolved})
    if status == "not_found":
        raise HTTPException(status_code=404, detail=resolved.get("message") or "未找到股票")
    stock_code = normalize_equity_code(resolved.get("code") or code)
    if not stock_code or (
        stock_code.isdigit() and len(stock_code) not in (5, 6)
    ):
        raise HTTPException(status_code=400, detail="无效股票代码（A股6位，港股5位）")

    market = infer_market_type(stock_code) or "CN"
    realtime_meta: Optional[Dict[str, Any]] = None
    # 日线 lookback；周线最多 400 根日线；月线需约 60 根月 K（~1600 根日线）
    daily_fetch = max(int(lookback), min(400, int(lookback) * 5))
    monthly_daily_fetch = max(daily_fetch, 1600)
    if use_realtime and not asof:
        from backend_core.analysis.realtime_bars import load_bars_with_realtime

        bars, realtime_meta, asof_s = load_bars_with_realtime(
            db, stock_code, lookback=monthly_daily_fetch, asof=None, prefer_live=True
        )
    else:
        asof_s = resolve_effective_trade_date(db, asof, market=market)
        bars_map = batch_load_ohlc_asc(
            db, [stock_code], lookback=monthly_daily_fetch, asof=asof_s
        )
        bars = bars_map.get(stock_code) or []
        if use_realtime:
            from backend_core.analysis.realtime_bars import apply_realtime_to_code_bars

            bars, realtime_meta = apply_realtime_to_code_bars(
                db, stock_code, bars, prefer_live=True
            )
            if realtime_meta and realtime_meta.get("trade_date"):
                asof_s = str(realtime_meta["trade_date"])[:10]
    adj_meta: Optional[Dict[str, Any]] = None
    if adjust_n == "qfq":
        try:
            bars, adj_meta = apply_qfq_to_code_bars(
                db,
                stock_code,
                bars,
                refresh_factor=refresh_factor,
                factor_source=factor_source or "auto",
            )
        except AdjQuotesError as e:
            raise HTTPException(status_code=400, detail=e.message) from e
        except Exception as e:
            logger.exception("波段结构前复权失败 code=%s", stock_code)
            raise HTTPException(status_code=500, detail=f"前复权处理失败: {e}") from e

    daily_bars = bars[-int(lookback) :] if len(bars) > int(lookback) else bars
    names = load_names(db, [stock_code])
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

    weekly_src_bars = bars[-daily_fetch:] if len(bars) > daily_fetch else bars
    weekly_bars = aggregate_daily_to_weekly(weekly_src_bars, week_label="friday")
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

    # 月线实时结构（与管理端「SMC 月线看涨 OB/FVG 观察」同口径：仅已收盘月 + 近 60 根月 K）
    monthly_ms: Optional[Dict[str, Any]] = None
    try:
        from datetime import date as _date, timedelta as _timedelta

        from backend_core.analysis.smc_events.batch_engine import (
            _load_cn_holidays,
            _load_trading_dates_in_range,
        )
        from backend_core.analysis.smc_events.monthly_support import (
            MONTHLY_LOOKBACK_BARS,
            MONTHLY_MIN_SWING_BARS,
            daily_bars_to_monthly_for_smc,
            resolve_smc_monthly_target_month_end,
        )
        from backend_core.analysis.smc_events.monthly_zone_observer import (
            _is_broken_after_month_end,
            classify_zone_relation,
            zones_overlap,
        )

        eff_asof = str(ms.get("asof") or asof_s or "")[:10]
        closed_month_end: Optional[str] = None
        if eff_asof and len(eff_asof) == 10:
            eff_d = _date.fromisoformat(eff_asof)
            cal_start = (eff_d - _timedelta(days=120)).isoformat()
            cal_end = (eff_d + _timedelta(days=40)).isoformat()
            cal_mkt = "HK" if market == "HK" else "CN"
            t_dates = _load_trading_dates_in_range(db, cal_start, eff_asof, market_type=cal_mkt)
            hols = _load_cn_holidays(db, cal_start, cal_end) if cal_mkt == "CN" else None
            closed_month_end = resolve_smc_monthly_target_month_end(
                eff_asof, t_dates, holidays=hols
            )

        monthly_bars = daily_bars_to_monthly_for_smc(
            bars,
            through_month_end=closed_month_end,
            max_bars=MONTHLY_LOOKBACK_BARS,
        )
        monthly_ms = analyze_market_structure(
            monthly_bars,
            max_bars=MONTHLY_LOOKBACK_BARS,
            fractal_left=DEFAULT_FRACTAL,
            fractal_right=DEFAULT_FRACTAL,
            min_swing_bars=MONTHLY_MIN_SWING_BARS,
            max_points=max_points,
            period="monthly",
        )
        monthly_ms["closed_month_end"] = closed_month_end
        monthly_ms["pattern_contrast"] = contrast_with_pattern_bias(
            str(monthly_ms.get("trend") or ""),
            pattern_short_bias,
            period_zh="月线",
        )

        # 计算当前最新价相对已收盘月线看涨 OB / FVG 的位置提示（口径与月线观察页一致）
        last_close = ms.get("last_close")
        m_smc = monthly_ms.get("smc") or {}
        if last_close is not None and m_smc.get("ok"):
            post_bars = (
                [b for b in bars if str(b.get("date") or "")[:10] > closed_month_end]
                if closed_month_end
                else []
            )
            bull_obs = []
            for ob in m_smc.get("order_blocks") or []:
                if ob.get("direction") != "bullish" or ob.get("status") != "active":
                    continue
                if _is_broken_after_month_end(post_bars, ob.get("low")):
                    continue
                rel, dist, depth = classify_zone_relation(
                    last_close, ob.get("low"), ob.get("high"), max_near_pct=15.0
                )
                if rel:
                    bull_obs.append(
                        {
                            "low": ob.get("low"),
                            "high": ob.get("high"),
                            "bar_date": ob.get("bar_date"),
                            "relation": rel,
                            "dist_pct": dist,
                            "depth_pct": depth,
                        }
                    )
            bull_fvgs = []
            for fvg in m_smc.get("fvgs") or []:
                if fvg.get("direction") != "bullish" or fvg.get("status") not in ("open", "partial"):
                    continue
                if _is_broken_after_month_end(post_bars, fvg.get("low")):
                    continue
                rel, dist, depth = classify_zone_relation(
                    last_close, fvg.get("low"), fvg.get("high"), max_near_pct=15.0
                )
                if rel:
                    bull_fvgs.append(
                        {
                            "low": fvg.get("low"),
                            "high": fvg.get("high"),
                            "end_date": fvg.get("end_date"),
                            "relation": rel,
                            "dist_pct": dist,
                            "depth_pct": depth,
                        }
                    )
            overlap = any(
                zones_overlap(o.get("low"), o.get("high"), f.get("low"), f.get("high"))
                for o in bull_obs
                for f in bull_fvgs
            )
            if bull_obs or bull_fvgs:
                monthly_ms["bullish_zone_hit"] = {
                    "last_close": last_close,
                    "overlap": overlap,
                    "obs": bull_obs,
                    "fvgs": bull_fvgs,
                }
    except Exception as exc:
        logger.warning("计算月线实时波段结构失败 code=%s: %s", stock_code, exc)
        monthly_ms = None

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
        "name": names.get(stock_code) or resolved.get("name") or "",
        "asof": ms.get("asof") or asof_s,
        "price_adjust": price_adjust,
        "market_structure": ms,
        "weekly": weekly_ms,
        "monthly": monthly_ms,
        "counter_trend_caution": bool(caution),
        "counter_trend_note": (caution or {}).get("text") if caution else None,
        "use_realtime": bool(use_realtime),
    }
    if realtime_meta:
        out["realtime"] = realtime_meta
    return out
