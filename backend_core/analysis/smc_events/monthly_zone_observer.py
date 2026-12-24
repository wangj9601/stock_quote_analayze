# -*- coding: utf-8 -*-
"""全 A 股月线看涨 OB / FVG 接近或进入观察扫描引擎。

口径说明：
- 月线 OB/FVG 基于「截至 scan_date 的最近已收盘月末」聚合成的月线计算（与 SMC 月线事件同口径，区间稳定不重绘）；
- 对比价格取 scan_date 当日（点时前复权后）的日线收盘价；
- 若在已收盘月末之后、scan_date 之前的当月日线中，收盘价已跌破某看涨 OB/FVG 下沿，则视为当月已击穿失效，不再纳入观察；
- 仅入库已进入（inside）或距区间上沿 <= max_near_pct（默认 15%）的股票；管理端查询默认筛选 5%。
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from backend_core.analysis.market_structure import analyze_market_structure
from backend_core.analysis.smc_events.batch_engine import (
    MIN_REQUIRED_BARS,
    _load_cn_holidays,
    _load_trading_dates_in_range,
    _preload_daily_bars_range,
    _preload_local_adj_factors,
    _resolve_latest_trade_date,
    apply_local_qfq_point_in_time,
)
from backend_core.analysis.smc_events.monthly_support import (
    MONTHLY_LOOKBACK_BARS,
    MONTHLY_LOOKBACK_CALENDAR_DAYS,
    MONTHLY_MIN_SWING_BARS,
    daily_bars_to_monthly_for_smc,
    resolve_smc_monthly_target_month_end,
)
from backend_core.analysis.smc_events.monthly_zone_storage import (
    MAX_STORED_NEAR_PCT,
    delete_stale_monthly_zone_observations,
    upsert_monthly_zone_observations,
)

logger = logging.getLogger(__name__)

_SCAN_LOCK = threading.Lock()
_SCAN_STATUS: Dict[str, Any] = {
    "running": False,
    "started_at": None,
    "finished_at": None,
    "trade_date": None,
    "closed_month_end": None,
    "scanned": 0,
    "total": 0,
    "hits": 0,
    "resonance": 0,
    "inside": 0,
    "near": 0,
    "elapsed_sec": 0.0,
    "error": None,
    "message": "",
}


def get_monthly_zone_scan_status() -> Dict[str, Any]:
    with _SCAN_LOCK:
        return dict(_SCAN_STATUS)


def classify_zone_relation(
    last_close: Optional[float],
    low: Optional[float],
    high: Optional[float],
    *,
    max_near_pct: float = MAX_STORED_NEAR_PCT,
) -> Tuple[Optional[str], Optional[float], Optional[float]]:
    """判断最新收盘价与看涨价区 [low, high] 的位置关系。

    返回 (relation, dist_pct, depth_pct):
    - inside: low <= close <= high, dist_pct=0.0, depth_pct=(high-close)/(high-low)*100
    - near:   close > high 且 (close-high)/high*100 <= max_near_pct
    - 其他（远离或已跌破下沿）：(None, None, None)
    """
    if last_close is None or low is None or high is None:
        return None, None, None
    c = float(last_close)
    lo = float(low)
    hi = float(high)
    if c <= 0 or lo <= 0 or hi <= 0 or lo > hi:
        return None, None, None
    if lo <= c <= hi:
        depth = round((hi - c) / (hi - lo) * 100.0, 1) if hi > lo else 100.0
        return "inside", 0.0, depth
    if c > hi:
        dist = (c - hi) / hi * 100.0
        if dist <= float(max_near_pct):
            return "near", round(dist, 2), None
    return None, None, None


def zones_overlap(
    a_low: Optional[float],
    a_high: Optional[float],
    b_low: Optional[float],
    b_high: Optional[float],
) -> bool:
    if a_low is None or a_high is None or b_low is None or b_high is None:
        return False
    return max(float(a_low), float(b_low)) <= min(float(a_high), float(b_high))


def _is_broken_after_month_end(
    post_month_bars: Sequence[Dict[str, Any]],
    zone_low: Optional[float],
) -> bool:
    """已收盘月末之后，当月日线收盘是否已经跌破价区下沿。"""
    if zone_low is None or not post_month_bars:
        return False
    lo = float(zone_low)
    for b in post_month_bars:
        c = b.get("close")
        if c is not None and float(c) < lo:
            return True
    return False


def _zone_sort_key(z: Dict[str, Any]) -> Tuple[int, float, str]:
    rel_rank = 0 if z.get("relation") == "inside" else 1
    dist = float(z.get("dist_pct") or 0.0)
    dt = str(z.get("bar_date") or z.get("end_date") or "")
    # 同一位置关系与距离下，日期越新越靠前（用负序字符编码）
    inv_dt = "".join(chr(255 - min(255, ord(ch))) for ch in dt)
    return (rel_rank, dist, inv_dt)


def evaluate_stock_monthly_bullish_zones(
    code: str,
    name: str,
    bars_window: Sequence[Dict[str, Any]],
    factors: Optional[Sequence[Tuple[date, float]]],
    target_date_s: str,
    closed_month_end: str,
    *,
    max_near_pct: float = MAX_STORED_NEAR_PCT,
) -> Optional[Dict[str, Any]]:
    """评估单只 A 股是否接近或进入已收盘月线看涨 OB / FVG。"""
    if not bars_window or len(bars_window) < MIN_REQUIRED_BARS:
        return None
    last_raw_date = str(bars_window[-1].get("date") or "")[:10]
    if last_raw_date != target_date_s:
        return None

    asof_d = date.fromisoformat(target_date_s)
    adj_daily, price_adjust = apply_local_qfq_point_in_time(bars_window, factors, asof_d)
    if not adj_daily:
        return None

    last_bar = adj_daily[-1]
    last_close = float(last_bar["close"])
    daily_low = float(last_bar["low"])
    daily_high = float(last_bar["high"])

    monthly_bars = daily_bars_to_monthly_for_smc(
        adj_daily,
        through_month_end=closed_month_end,
        max_bars=MONTHLY_LOOKBACK_BARS,
    )
    if len(monthly_bars) < MIN_REQUIRED_BARS:
        return None

    ms = analyze_market_structure(
        monthly_bars,
        max_bars=MONTHLY_LOOKBACK_BARS,
        min_swing_bars=MONTHLY_MIN_SWING_BARS,
        price_adjust=price_adjust,
    )
    smc = ms.get("smc") or {}
    if not ms.get("ok") or not smc.get("ok"):
        return None

    post_month_bars = [
        b for b in adj_daily if str(b.get("date") or "")[:10] > closed_month_end
    ]

    matched_obs: List[Dict[str, Any]] = []
    for ob in smc.get("order_blocks") or []:
        if ob.get("direction") != "bullish" or ob.get("status") != "active":
            continue
        if _is_broken_after_month_end(post_month_bars, ob.get("low")):
            continue
        rel, dist_pct, depth_pct = classify_zone_relation(
            last_close, ob.get("low"), ob.get("high"), max_near_pct=max_near_pct
        )
        if rel is None:
            continue
        matched_obs.append(
            {
                "low": ob.get("low"),
                "high": ob.get("high"),
                "mid": ob.get("mid"),
                "height_pct": ob.get("height_pct"),
                "wide_zone": bool(ob.get("wide_zone")),
                "volume_confirmed": bool(ob.get("volume_confirmed")),
                "volume_ratio": ob.get("volume_ratio"),
                "limit_locked": bool(ob.get("limit_locked")),
                "source_event": ob.get("source_event"),
                "bar_date": ob.get("bar_date"),
                "event_bar_date": ob.get("event_bar_date"),
                "relation": rel,
                "dist_pct": dist_pct,
                "depth_pct": depth_pct,
            }
        )

    matched_fvgs: List[Dict[str, Any]] = []
    for fvg in smc.get("fvgs") or []:
        if fvg.get("direction") != "bullish" or fvg.get("status") not in ("open", "partial"):
            continue
        if _is_broken_after_month_end(post_month_bars, fvg.get("low")):
            continue
        rel, dist_pct, depth_pct = classify_zone_relation(
            last_close, fvg.get("low"), fvg.get("high"), max_near_pct=max_near_pct
        )
        if rel is None:
            continue
        matched_fvgs.append(
            {
                "low": fvg.get("low"),
                "high": fvg.get("high"),
                "mid": fvg.get("mid"),
                "status": fvg.get("status"),
                "limit_locked": bool(fvg.get("limit_locked")),
                "start_date": fvg.get("start_date"),
                "end_date": fvg.get("end_date"),
                "relation": rel,
                "dist_pct": dist_pct,
                "depth_pct": depth_pct,
            }
        )

    if not matched_obs and not matched_fvgs:
        return None

    matched_obs.sort(key=_zone_sort_key)
    matched_fvgs.sort(key=_zone_sort_key)
    top_ob = matched_obs[0] if matched_obs else None
    top_fvg = matched_fvgs[0] if matched_fvgs else None

    has_ob = top_ob is not None
    has_fvg = top_fvg is not None
    if has_ob and has_fvg:
        match_type = "resonance"
    elif has_ob:
        match_type = "ob"
    else:
        match_type = "fvg"

    overlap = False
    if has_ob and has_fvg:
        for ob_item in matched_obs:
            for fvg_item in matched_fvgs:
                if zones_overlap(
                    ob_item.get("low"),
                    ob_item.get("high"),
                    fvg_item.get("low"),
                    fvg_item.get("high"),
                ):
                    overlap = True
                    break
            if overlap:
                break

    candidates: List[Tuple[int, float, str]] = []
    if top_ob is not None:
        candidates.append(
            (0 if top_ob["relation"] == "inside" else 1, float(top_ob["dist_pct"] or 0.0), str(top_ob["relation"]))
        )
    if top_fvg is not None:
        candidates.append(
            (0 if top_fvg["relation"] == "inside" else 1, float(top_fvg["dist_pct"] or 0.0), str(top_fvg["relation"]))
        )
    candidates.sort(key=lambda x: (x[0], x[1]))
    best_dist = round(candidates[0][1], 2)
    best_rel = candidates[0][2]

    le = smc.get("last_event") or {}
    return {
        "trade_date": target_date_s,
        "closed_month_end": closed_month_end,
        "code": code,
        "name": name,
        "price_adjust": price_adjust,
        "close": round(last_close, 4),
        "daily_low": round(daily_low, 4),
        "daily_high": round(daily_high, 4),
        "monthly_trend": ms.get("trend"),
        "monthly_trend_label": ms.get("trend_label") or "",
        "structure_bias": smc.get("structure_bias"),
        "last_event_key": le.get("event_key"),
        "last_event_date": le.get("bar_date"),
        "has_ob": has_ob,
        "ob_relation": top_ob["relation"] if top_ob else None,
        "ob_dist_pct": top_ob["dist_pct"] if top_ob else None,
        "ob_depth_pct": top_ob["depth_pct"] if top_ob else None,
        "ob_low": top_ob["low"] if top_ob else None,
        "ob_high": top_ob["high"] if top_ob else None,
        "ob_mid": top_ob["mid"] if top_ob else None,
        "ob_bar_date": top_ob["bar_date"] if top_ob else None,
        "ob_source_event": top_ob["source_event"] if top_ob else None,
        "ob_volume_confirmed": bool(top_ob["volume_confirmed"]) if top_ob else False,
        "ob_height_pct": top_ob["height_pct"] if top_ob else None,
        "ob_count": len(matched_obs),
        "has_fvg": has_fvg,
        "fvg_relation": top_fvg["relation"] if top_fvg else None,
        "fvg_dist_pct": top_fvg["dist_pct"] if top_fvg else None,
        "fvg_depth_pct": top_fvg["depth_pct"] if top_fvg else None,
        "fvg_low": top_fvg["low"] if top_fvg else None,
        "fvg_high": top_fvg["high"] if top_fvg else None,
        "fvg_mid": top_fvg["mid"] if top_fvg else None,
        "fvg_status": top_fvg["status"] if top_fvg else None,
        "fvg_end_date": top_fvg["end_date"] if top_fvg else None,
        "fvg_count": len(matched_fvgs),
        "match_type": match_type,
        "best_relation": best_rel,
        "best_dist_pct": best_dist,
        "zones_overlap": overlap,
        "detail": {
            "matched_obs": matched_obs,
            "matched_fvgs": matched_fvgs,
            "last_event": le,
            "monthly_bar_count": len(monthly_bars),
            "closed_month_end": closed_month_end,
            "structure_bias_label": smc.get("structure_bias_label"),
            "smc_summary": smc.get("summary") or "",
        },
    }


def scan_monthly_bullish_zones(
    db: Session,
    *,
    trade_date: Optional[str] = None,
    stock_codes: Optional[Sequence[str]] = None,
    max_near_pct: float = MAX_STORED_NEAR_PCT,
    persist: bool = True,
    progress_cb: Optional[Callable[[int, int, int], None]] = None,
) -> Dict[str, Any]:
    """扫描全 A 股（或指定代码），筛选接近或进入已收盘月线看涨 OB/FVG 的股票。"""
    t0 = time.perf_counter()
    target_date_s = (trade_date or "").strip()[:10] or _resolve_latest_trade_date(db, "CN")
    if not target_date_s:
        raise ValueError("未能解析到可用的 A 股最新交易日")

    target_d = date.fromisoformat(target_date_s)
    min_d = target_d - timedelta(days=MONTHLY_LOOKBACK_CALENDAR_DAYS)
    min_date_s = min_d.isoformat()

    cal_start = (target_d - timedelta(days=120)).isoformat()
    cal_end = (target_d + timedelta(days=40)).isoformat()
    trade_dates = _load_trading_dates_in_range(db, cal_start, target_date_s, market_type="CN")
    holidays = _load_cn_holidays(db, cal_start, cal_end)
    closed_month_end = resolve_smc_monthly_target_month_end(
        target_date_s, trade_dates, holidays=holidays
    )
    if not closed_month_end:
        raise ValueError(f"未能解析 {target_date_s} 对应的最近已收盘月末")

    clean_codes = [str(c).strip() for c in (stock_codes or []) if str(c).strip()] or None
    by_code, code_to_name = _preload_daily_bars_range(
        db,
        min_date=min_date_s,
        max_date=target_date_s,
        market_type="CN",
        stock_codes=clean_codes,
    )
    factors_map = _preload_local_adj_factors(db, stock_codes=clean_codes)

    codes = sorted(by_code.keys())
    total = len(codes)
    records: List[Dict[str, Any]] = []
    skipped = 0
    resonance_cnt = 0
    inside_cnt = 0
    near_cnt = 0

    for idx, code in enumerate(codes, 1):
        bars = by_code[code]
        if not bars:
            skipped += 1
            continue
        rec = evaluate_stock_monthly_bullish_zones(
            code=code,
            name=code_to_name.get(code, ""),
            bars_window=bars,
            factors=factors_map.get(code),
            target_date_s=target_date_s,
            closed_month_end=closed_month_end,
            max_near_pct=max_near_pct,
        )
        if rec is not None:
            records.append(rec)
            if rec["match_type"] == "resonance":
                resonance_cnt += 1
            if rec["best_relation"] == "inside":
                inside_cnt += 1
            else:
                near_cnt += 1
        if progress_cb and (idx % 200 == 0 or idx == total):
            progress_cb(idx, total, len(records))

    saved = 0
    deleted = 0
    if persist:
        saved = upsert_monthly_zone_observations(db, records)
        keep_codes = [r["code"] for r in records]
        deleted = delete_stale_monthly_zone_observations(
            db,
            target_date_s,
            keep_codes,
            scope_codes=clean_codes,
        )

    elapsed = round(time.perf_counter() - t0, 2)
    return {
        "trade_date": target_date_s,
        "closed_month_end": closed_month_end,
        "max_near_pct": float(max_near_pct),
        "total_stocks": total,
        "skipped": skipped,
        "hits": len(records),
        "resonance": resonance_cnt,
        "inside": inside_cnt,
        "near": near_cnt,
        "saved": saved,
        "deleted_stale": deleted,
        "elapsed_sec": elapsed,
    }


def _scan_worker(
    trade_date: Optional[str],
    stock_codes: Optional[List[str]],
    max_near_pct: float,
) -> None:
    from backend_core.database.db import SessionLocal

    db = SessionLocal()
    try:
        def _on_progress(done: int, total: int, hits: int) -> None:
            with _SCAN_LOCK:
                _SCAN_STATUS["scanned"] = done
                _SCAN_STATUS["total"] = total
                _SCAN_STATUS["hits"] = hits
                _SCAN_STATUS["message"] = f"正在扫描 {done}/{total}，已命中 {hits} 只"

        res = scan_monthly_bullish_zones(
            db,
            trade_date=trade_date,
            stock_codes=stock_codes,
            max_near_pct=max_near_pct,
            persist=True,
            progress_cb=_on_progress,
        )
        with _SCAN_LOCK:
            _SCAN_STATUS.update(
                {
                    "running": False,
                    "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "trade_date": res["trade_date"],
                    "closed_month_end": res["closed_month_end"],
                    "scanned": res["total_stocks"],
                    "total": res["total_stocks"],
                    "hits": res["hits"],
                    "resonance": res["resonance"],
                    "inside": res["inside"],
                    "near": res["near"],
                    "elapsed_sec": res["elapsed_sec"],
                    "error": None,
                    "message": (
                        f"扫描完成：{res['trade_date']}（已收盘月 {res['closed_month_end']}），"
                        f"共 {res['total_stocks']} 只，命中 {res['hits']} 只"
                        f"（已进入 {res['inside']} / 接近 {res['near']} / 共振 {res['resonance']}），"
                        f"耗时 {res['elapsed_sec']}s"
                    ),
                }
            )
    except Exception as exc:
        logger.exception("月线看涨 OB/FVG 扫描失败")
        try:
            db.rollback()
        except Exception:
            pass
        with _SCAN_LOCK:
            _SCAN_STATUS.update(
                {
                    "running": False,
                    "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "error": str(exc),
                    "message": f"扫描失败: {exc}",
                }
            )
    finally:
        db.close()


def launch_monthly_zone_scan_async(
    *,
    trade_date: Optional[str] = None,
    stock_codes: Optional[Sequence[str]] = None,
    max_near_pct: float = MAX_STORED_NEAR_PCT,
) -> Tuple[bool, Dict[str, Any]]:
    """异步启动全市场扫描任务。返回 (是否新启动, 当前状态字典)。"""
    with _SCAN_LOCK:
        if _SCAN_STATUS.get("running"):
            return False, dict(_SCAN_STATUS)
        _SCAN_STATUS.update(
            {
                "running": True,
                "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "finished_at": None,
                "trade_date": (trade_date or "").strip()[:10] or None,
                "closed_month_end": None,
                "scanned": 0,
                "total": 0,
                "hits": 0,
                "resonance": 0,
                "inside": 0,
                "near": 0,
                "elapsed_sec": 0.0,
                "error": None,
                "message": "正在加载行情数据与本地复权因子…",
            }
        )
        snapshot = dict(_SCAN_STATUS)

    codes_list = [str(c).strip() for c in (stock_codes or []) if str(c).strip()] or None
    t = threading.Thread(
        target=_scan_worker,
        args=(trade_date, codes_list, float(max_near_pct)),
        daemon=True,
        name="smc-monthly-zone-scan",
    )
    t.start()
    return True, snapshot
