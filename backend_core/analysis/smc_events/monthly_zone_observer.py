# -*- coding: utf-8 -*-
"""全 A 股月线看涨 OB / FVG 接近或进入观察扫描引擎。

口径说明：
- 月线 OB/FVG 基于「截至 scan_date 的最近已收盘月末」聚合成的月线计算（与 SMC 月线事件同口径，区间稳定不重绘）；
- 对比价格取 scan_date 当日（点时前复权后）的日线收盘价；
- 若在已收盘月末之后、scan_date 之前的当月日线中，收盘价已跌破某看涨 OB/FVG 下沿，则视为当月已击穿失效，不再纳入观察；
- 仅入库已进入（inside）或距区间上沿 <= max_near_pct（默认 15%）的股票；管理端查询默认筛选 5%。
"""

from __future__ import annotations

import gc
import logging
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import bindparam, text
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
    load_monthly_zone_cache,
    load_system_watchlist_codes,
    read_monthly_zone_scan_state,
    try_acquire_monthly_zone_scan_state,
    upsert_monthly_zone_cache,
    upsert_monthly_zone_observations,
    write_monthly_zone_scan_state,
)

logger = logging.getLogger(__name__)

DEFAULT_SCAN_BATCH_SIZE = 150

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


def _sync_memory_status(state: Dict[str, Any]) -> Dict[str, Any]:
    with _SCAN_LOCK:
        _SCAN_STATUS.update(state)
        return dict(_SCAN_STATUS)


def _persist_scan_status(db: Optional[Session], state: Dict[str, Any]) -> Dict[str, Any]:
    snap = _sync_memory_status(state)
    own_db = False
    sess = db
    if sess is None:
        from backend_core.database.db import SessionLocal

        sess = SessionLocal()
        own_db = True
    try:
        saved = write_monthly_zone_scan_state(sess, snap)
        return _sync_memory_status(saved)
    except Exception as exc:
        logger.warning("写入月线观察共享扫描状态失败: %s", exc)
        try:
            sess.rollback()
        except Exception:
            pass
        return snap
    finally:
        if own_db and sess is not None:
            sess.close()


def get_monthly_zone_scan_status(db: Optional[Session] = None) -> Dict[str, Any]:
    """获取跨 worker 共享的扫描状态（优先读数据库状态表）。"""
    own_db = False
    sess = db
    if sess is None:
        from backend_core.database.db import SessionLocal

        sess = SessionLocal()
        own_db = True
    try:
        state = read_monthly_zone_scan_state(sess)
        return _sync_memory_status(state)
    except Exception as exc:
        logger.warning("读取月线观察共享扫描状态失败，回退进程内状态: %s", exc)
        with _SCAN_LOCK:
            return dict(_SCAN_STATUS)
    finally:
        if own_db and sess is not None:
            sess.close()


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


def _resolve_ref_factor_asof(
    factors: Optional[Sequence[Tuple[date, float]]],
    asof_d: date,
) -> Optional[float]:
    """返回 <= asof_d 的最新有效复权因子值；无因子返回 None。"""
    if not factors:
        return None
    ref: Optional[float] = None
    for fd, fv in factors:
        if fd <= asof_d and fv > 0:
            ref = float(fv)
        elif fd > asof_d:
            break
    return ref


def _factors_match(cached_factor: Optional[float], cur_factor: Optional[float]) -> bool:
    if cached_factor is None and cur_factor is None:
        return True
    if cached_factor is None or cur_factor is None:
        return False
    denom = max(abs(cached_factor), abs(cur_factor), 1e-12)
    return abs(cached_factor - cur_factor) / denom < 1e-9


def _extract_monthly_cache_entry(
    code: str,
    adj_daily: Sequence[Dict[str, Any]],
    *,
    price_adjust: str,
    adj_ref_factor: Optional[float],
    closed_month_end: str,
) -> Dict[str, Any]:
    """基于前复权日线计算截至 closed_month_end 的月线看涨 OB/FVG 缓存条目。"""
    empty_entry: Dict[str, Any] = {
        "code": code,
        "adj_ref_factor": adj_ref_factor,
        "price_adjust": price_adjust,
        "monthly_trend": None,
        "monthly_trend_label": "",
        "structure_bias": None,
        "structure_bias_label": "",
        "last_event_key": None,
        "last_event_date": None,
        "monthly_bar_count": 0,
        "smc_summary": "",
        "obs": [],
        "fvgs": [],
        "last_event": {},
    }
    monthly_bars = daily_bars_to_monthly_for_smc(
        adj_daily,
        through_month_end=closed_month_end,
        max_bars=MONTHLY_LOOKBACK_BARS,
    )
    if len(monthly_bars) < MIN_REQUIRED_BARS:
        empty_entry["monthly_bar_count"] = len(monthly_bars)
        return empty_entry

    ms = analyze_market_structure(
        monthly_bars,
        max_bars=MONTHLY_LOOKBACK_BARS,
        min_swing_bars=MONTHLY_MIN_SWING_BARS,
        period="monthly",
    )
    smc = ms.get("smc") or {}
    if not ms.get("ok") or not smc.get("ok"):
        empty_entry["monthly_bar_count"] = len(monthly_bars)
        return empty_entry

    bullish_obs: List[Dict[str, Any]] = []
    for ob in smc.get("order_blocks") or []:
        if ob.get("direction") != "bullish" or ob.get("status") != "active":
            continue
        bullish_obs.append(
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
            }
        )

    bullish_fvgs: List[Dict[str, Any]] = []
    for fvg in smc.get("fvgs") or []:
        if fvg.get("direction") != "bullish" or fvg.get("status") not in ("open", "partial"):
            continue
        bullish_fvgs.append(
            {
                "low": fvg.get("low"),
                "high": fvg.get("high"),
                "mid": fvg.get("mid"),
                "status": fvg.get("status"),
                "limit_locked": bool(fvg.get("limit_locked")),
                "start_date": fvg.get("start_date"),
                "end_date": fvg.get("end_date"),
            }
        )

    le = smc.get("last_event") or {}
    return {
        "code": code,
        "adj_ref_factor": adj_ref_factor,
        "price_adjust": price_adjust,
        "monthly_trend": ms.get("trend"),
        "monthly_trend_label": ms.get("trend_label") or "",
        "structure_bias": smc.get("structure_bias"),
        "structure_bias_label": smc.get("structure_bias_label") or "",
        "last_event_key": le.get("event_key"),
        "last_event_date": le.get("bar_date"),
        "monthly_bar_count": len(monthly_bars),
        "smc_summary": smc.get("summary") or "",
        "obs": bullish_obs,
        "fvgs": bullish_fvgs,
        "last_event": le,
    }


def _evaluate_from_cache_entry(
    cache_entry: Dict[str, Any],
    *,
    name: str,
    last_bar: Dict[str, Any],
    post_month_bars: Sequence[Dict[str, Any]],
    target_date_s: str,
    closed_month_end: str,
    max_near_pct: float = MAX_STORED_NEAR_PCT,
) -> Optional[Dict[str, Any]]:
    """基于月线 OB/FVG 缓存条目与当月日线，评估是否接近或进入价区。"""
    obs_src = cache_entry.get("obs") or []
    fvgs_src = cache_entry.get("fvgs") or []
    if not obs_src and not fvgs_src:
        return None

    last_close = float(last_bar["close"])
    daily_low = float(last_bar["low"])
    daily_high = float(last_bar["high"])

    matched_obs: List[Dict[str, Any]] = []
    for ob in obs_src:
        if _is_broken_after_month_end(post_month_bars, ob.get("low")):
            continue
        rel, dist_pct, depth_pct = classify_zone_relation(
            last_close, ob.get("low"), ob.get("high"), max_near_pct=max_near_pct
        )
        if rel is None:
            continue
        item = dict(ob)
        item["relation"] = rel
        item["dist_pct"] = dist_pct
        item["depth_pct"] = depth_pct
        matched_obs.append(item)

    matched_fvgs: List[Dict[str, Any]] = []
    for fvg in fvgs_src:
        if _is_broken_after_month_end(post_month_bars, fvg.get("low")):
            continue
        rel, dist_pct, depth_pct = classify_zone_relation(
            last_close, fvg.get("low"), fvg.get("high"), max_near_pct=max_near_pct
        )
        if rel is None:
            continue
        item = dict(fvg)
        item["relation"] = rel
        item["dist_pct"] = dist_pct
        item["depth_pct"] = depth_pct
        matched_fvgs.append(item)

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

    le = cache_entry.get("last_event") or {}
    return {
        "trade_date": target_date_s,
        "closed_month_end": closed_month_end,
        "code": cache_entry["code"],
        "name": name,
        "price_adjust": cache_entry.get("price_adjust") or "qfq",
        "close": round(last_close, 4),
        "daily_low": round(daily_low, 4),
        "daily_high": round(daily_high, 4),
        "monthly_trend": cache_entry.get("monthly_trend"),
        "monthly_trend_label": cache_entry.get("monthly_trend_label") or "",
        "structure_bias": cache_entry.get("structure_bias"),
        "last_event_key": cache_entry.get("last_event_key"),
        "last_event_date": cache_entry.get("last_event_date"),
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
            "monthly_bar_count": int(cache_entry.get("monthly_bar_count") or 0),
            "closed_month_end": closed_month_end,
            "structure_bias_label": cache_entry.get("structure_bias_label") or "",
            "smc_summary": cache_entry.get("smc_summary") or "",
        },
    }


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

    ref_factor = _resolve_ref_factor_asof(factors, asof_d)
    cache_entry = _extract_monthly_cache_entry(
        code,
        adj_daily,
        price_adjust=price_adjust,
        adj_ref_factor=ref_factor,
        closed_month_end=closed_month_end,
    )
    post_month_bars = [
        b for b in adj_daily if str(b.get("date") or "")[:10] > closed_month_end
    ]
    return _evaluate_from_cache_entry(
        cache_entry,
        name=name,
        last_bar=adj_daily[-1],
        post_month_bars=post_month_bars,
        target_date_s=target_date_s,
        closed_month_end=closed_month_end,
        max_near_pct=max_near_pct,
    )


def _list_active_cn_codes_and_names(
    db: Session,
    target_date_s: str,
    *,
    stock_codes: Optional[Sequence[str]] = None,
) -> Tuple[List[str], Dict[str, str]]:
    """一次查询基准交易日有有效 OHLC 的 A 股代码及名称映射，避免历史日线重复传输 name 列。"""
    codes_filter = sorted({str(c).strip() for c in (stock_codes or []) if str(c).strip()})
    if codes_filter:
        stmt = text(
            """
            SELECT code, MAX(name) AS name
            FROM historical_quotes
            WHERE date = :td
              AND code IN :codes
              AND high IS NOT NULL
              AND low IS NOT NULL
              AND close IS NOT NULL
            GROUP BY code
            ORDER BY code ASC
            """
        ).bindparams(bindparam("codes", expanding=True))
        rows = db.execute(stmt, {"td": target_date_s, "codes": codes_filter}).fetchall()
    else:
        stmt = text(
            """
            SELECT code, MAX(name) AS name
            FROM historical_quotes
            WHERE date = :td
              AND high IS NOT NULL
              AND low IS NOT NULL
              AND close IS NOT NULL
            GROUP BY code
            ORDER BY code ASC
            """
        )
        rows = db.execute(stmt, {"td": target_date_s}).fetchall()

    codes: List[str] = []
    names: Dict[str, str] = {}
    for code, nm in rows:
        cs = str(code or "").strip()
        if not cs:
            continue
        codes.append(cs)
        names[cs] = str(nm or "").strip()
    return codes, names


def _list_active_cn_codes_on_date(db: Session, target_date_s: str) -> List[str]:
    """仅查询基准交易日有有效 OHLC 的 A 股代码列表，避免全市场一次性加载导致 OOM。"""
    codes, _ = _list_active_cn_codes_and_names(db, target_date_s)
    return codes


def _preload_daily_bars_fast(
    db: Session,
    *,
    min_date: str,
    max_date: str,
    stock_codes: Sequence[str],
    exclusive_min: bool = False,
) -> Dict[str, List[Dict[str, Any]]]:
    """精简列加载 A 股日线（不含 name），降低数据库 I/O 与内存占用。"""
    if not stock_codes:
        return {}
    op = ">" if exclusive_min else ">="
    stmt = text(
        f"""
        SELECT code, date, open, high, low, close, volume
        FROM historical_quotes
        WHERE code IN :codes
          AND date {op} :min_date
          AND date <= :max_date
          AND high IS NOT NULL
          AND low IS NOT NULL
          AND close IS NOT NULL
        ORDER BY code ASC, date ASC
        """
    ).bindparams(bindparam("codes", expanding=True))
    rows = db.execute(
        stmt,
        {"codes": list(stock_codes), "min_date": min_date, "max_date": max_date},
    ).fetchall()

    by_code: Dict[str, List[Dict[str, Any]]] = {}
    for code, dt, o, h, lo, c, vol in rows:
        code_s = str(code)
        ds = dt.isoformat()[:10] if hasattr(dt, "isoformat") else str(dt)[:10]
        bucket = by_code.get(code_s)
        bar = {
            "date": ds,
            "open": float(o) if o is not None else None,
            "high": float(h),
            "low": float(lo),
            "close": float(c),
            "volume": float(vol) if vol is not None else None,
        }
        if bucket is None:
            by_code[code_s] = [bar]
        elif bucket[-1]["date"] == ds:
            bucket[-1] = bar
        else:
            bucket.append(bar)
    return by_code


def scan_monthly_bullish_zones(
    db: Session,
    *,
    trade_date: Optional[str] = None,
    stock_codes: Optional[Sequence[str]] = None,
    scope: str = "all",
    max_near_pct: float = MAX_STORED_NEAR_PCT,
    persist: bool = True,
    batch_size: int = DEFAULT_SCAN_BATCH_SIZE,
    use_cache: bool = True,
    progress_cb: Optional[Callable[[int, int, int], None]] = None,
) -> Dict[str, Any]:
    """低内存分批扫描全 A 股（或系统自选股 / 指定代码），支持同月 OB/FVG 缓存复用。"""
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

    scope_n = "watchlist" if str(scope or "all").strip().lower() == "watchlist" else "all"
    clean_codes = sorted({str(c).strip() for c in (stock_codes or []) if str(c).strip()}) or None
    if clean_codes is None and scope_n == "watchlist":
        wl_codes = load_system_watchlist_codes(db)
        if not wl_codes:
            return {
                "trade_date": target_date_s,
                "closed_month_end": closed_month_end,
                "scope": scope_n,
                "max_near_pct": float(max_near_pct),
                "total_stocks": 0,
                "skipped": 0,
                "hits": 0,
                "resonance": 0,
                "inside": 0,
                "near": 0,
                "cache_hits": 0,
                "cache_misses": 0,
                "saved": 0,
                "deleted_stale": 0,
                "elapsed_sec": round(time.perf_counter() - t0, 2),
            }
        clean_codes = wl_codes

    all_codes, code_to_name = _list_active_cn_codes_and_names(
        db, target_date_s, stock_codes=clean_codes
    )
    total = len(all_codes)
    step = max(20, min(int(batch_size or DEFAULT_SCAN_BATCH_SIZE), 500))

    if progress_cb:
        progress_cb(0, total, 0)

    factors_map = _preload_local_adj_factors(db, stock_codes=all_codes) if all_codes else {}
    cache_map: Dict[str, Dict[str, Any]] = (
        load_monthly_zone_cache(db, closed_month_end, stock_codes=clean_codes)
        if use_cache and all_codes
        else {}
    )

    hit_with_zones: List[str] = []
    hit_empty_count = 0
    miss_codes: List[str] = []

    for code in all_codes:
        cur_ref = _resolve_ref_factor_asof(factors_map.get(code), target_d)
        cached = cache_map.get(code)
        if cached is not None and _factors_match(cached.get("adj_ref_factor"), cur_ref):
            if cached.get("obs") or cached.get("fvgs"):
                hit_with_zones.append(code)
            else:
                hit_empty_count += 1
        else:
            miss_codes.append(code)

    records: List[Dict[str, Any]] = []
    skipped = 0
    resonance_cnt = 0
    inside_cnt = 0
    near_cnt = 0
    processed = hit_empty_count

    def _collect_rec(rec: Optional[Dict[str, Any]]) -> None:
        nonlocal resonance_cnt, inside_cnt, near_cnt
        if rec is None:
            return
        records.append(rec)
        if rec["match_type"] == "resonance":
            resonance_cnt += 1
        if rec["best_relation"] == "inside":
            inside_cnt += 1
        else:
            near_cnt += 1

    # 1) 缓存命中且有活跃看涨 OB/FVG：仅查当月 (closed_month_end, target_date_s] 日线（最多 ~22 天）
    if hit_with_zones:
        fast_step = 500
        for start in range(0, len(hit_with_zones), fast_step):
            batch_codes = hit_with_zones[start : start + fast_step]
            post_bars_map = _preload_daily_bars_fast(
                db,
                min_date=closed_month_end,
                max_date=target_date_s,
                stock_codes=batch_codes,
                exclusive_min=True,
            )
            # 若 target_date_s == closed_month_end（恰好月末收盘当日），需查当日单根日线作 last_bar
            if target_date_s == closed_month_end:
                day_bars_map = _preload_daily_bars_fast(
                    db,
                    min_date=target_date_s,
                    max_date=target_date_s,
                    stock_codes=batch_codes,
                    exclusive_min=False,
                )
            else:
                day_bars_map = post_bars_map

            for code in batch_codes:
                processed += 1
                day_bars = day_bars_map.get(code)
                if not day_bars or day_bars[-1]["date"] != target_date_s:
                    skipped += 1
                    continue
                post_bars = post_bars_map.get(code) or []
                rec = _evaluate_from_cache_entry(
                    cache_map[code],
                    name=code_to_name.get(code, ""),
                    last_bar=day_bars[-1],
                    post_month_bars=post_bars,
                    target_date_s=target_date_s,
                    closed_month_end=closed_month_end,
                    max_near_pct=max_near_pct,
                )
                _collect_rec(rec)

            del post_bars_map
            if progress_cb:
                progress_cb(processed, total, len(records))
    elif hit_empty_count > 0 and progress_cb:
        progress_cb(processed, total, len(records))

    # 2) 缓存未命中或当月复权因子变化：分批查 6 年精简日线重算并回写月度缓存
    for start in range(0, len(miss_codes), step):
        batch_codes = miss_codes[start : start + step]
        by_code = _preload_daily_bars_fast(
            db,
            min_date=min_date_s,
            max_date=target_date_s,
            stock_codes=batch_codes,
            exclusive_min=False,
        )
        new_cache_entries: List[Dict[str, Any]] = []

        for code in batch_codes:
            processed += 1
            bars = by_code.get(code)
            if not bars or len(bars) < MIN_REQUIRED_BARS or bars[-1]["date"] != target_date_s:
                skipped += 1
                continue
            factors = factors_map.get(code)
            adj_daily, price_adjust = apply_local_qfq_point_in_time(bars, factors, target_d)
            if not adj_daily:
                skipped += 1
                continue
            ref_factor = _resolve_ref_factor_asof(factors, target_d)
            cache_entry = _extract_monthly_cache_entry(
                code,
                adj_daily,
                price_adjust=price_adjust,
                adj_ref_factor=ref_factor,
                closed_month_end=closed_month_end,
            )
            new_cache_entries.append(cache_entry)
            post_month_bars = [b for b in adj_daily if b["date"] > closed_month_end]
            rec = _evaluate_from_cache_entry(
                cache_entry,
                name=code_to_name.get(code, ""),
                last_bar=adj_daily[-1],
                post_month_bars=post_month_bars,
                target_date_s=target_date_s,
                closed_month_end=closed_month_end,
                max_near_pct=max_near_pct,
            )
            _collect_rec(rec)

        if use_cache and persist and new_cache_entries:
            upsert_monthly_zone_cache(db, closed_month_end, new_cache_entries)

        del by_code, new_cache_entries
        gc.collect()

        if progress_cb:
            progress_cb(processed, total, len(records))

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
        "cache_hits": len(hit_with_zones) + hit_empty_count,
        "cache_misses": len(miss_codes),
        "saved": saved,
        "deleted_stale": deleted,
        "elapsed_sec": elapsed,
    }


def _scan_worker(
    trade_date: Optional[str],
    stock_codes: Optional[List[str]],
    max_near_pct: float,
    scope: str = "all",
) -> None:
    from backend_core.database.db import SessionLocal

    scope_label = "系统自选股" if (not stock_codes and str(scope or "").lower() == "watchlist") else ("指定代码" if stock_codes else "全 A 股")
    db = SessionLocal()
    try:
        def _on_progress(done: int, total: int, hits: int) -> None:
            with _SCAN_LOCK:
                cur = dict(_SCAN_STATUS)
            cur["running"] = True
            cur["scanned"] = done
            cur["total"] = total
            cur["hits"] = hits
            cur["message"] = (
                f"正在分批扫描（{scope_label}）{done}/{total}，已命中 {hits} 只"
                if total > 0
                else f"正在加载基准日股票列表（{scope_label}）…"
            )
            _persist_scan_status(None, cur)

        res = scan_monthly_bullish_zones(
            db,
            trade_date=trade_date,
            stock_codes=stock_codes,
            scope=scope,
            max_near_pct=max_near_pct,
            persist=True,
            progress_cb=_on_progress,
        )
        with _SCAN_LOCK:
            done_state = dict(_SCAN_STATUS)
        done_state.update(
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
                    f"扫描完成（{scope_label}）：{res['trade_date']}（已收盘月 {res['closed_month_end']}），"
                    f"共 {res['total_stocks']} 只，命中 {res['hits']} 只"
                    f"（已进入 {res['inside']} / 接近 {res['near']} / 共振 {res['resonance']}），"
                    f"耗时 {res['elapsed_sec']}s"
                ),
            }
        )
        _persist_scan_status(None, done_state)
    except Exception as exc:
        logger.exception("月线看涨 OB/FVG 扫描失败")
        try:
            db.rollback()
        except Exception:
            pass
        with _SCAN_LOCK:
            err_state = dict(_SCAN_STATUS)
        err_state.update(
            {
                "running": False,
                "finished_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "error": str(exc),
                "message": f"扫描失败: {exc}",
            }
        )
        _persist_scan_status(None, err_state)
    finally:
        db.close()


def _try_start_scan_state(
    trade_date: Optional[str],
    message: str,
) -> Tuple[bool, Dict[str, Any]]:
    from backend_core.database.db import SessionLocal

    initial_state = {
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
        "message": message,
    }
    db = SessionLocal()
    try:
        acquired, state = try_acquire_monthly_zone_scan_state(db, initial_state)
        return acquired, _sync_memory_status(state)
    finally:
        db.close()


def launch_monthly_zone_scan_async(
    *,
    trade_date: Optional[str] = None,
    stock_codes: Optional[Sequence[str]] = None,
    scope: str = "all",
    max_near_pct: float = MAX_STORED_NEAR_PCT,
) -> Tuple[bool, Dict[str, Any]]:
    """异步启动全市场或系统自选股分批扫描任务（跨 worker 共享状态）。返回 (是否新启动, 当前状态字典)。"""
    scope_n = "watchlist" if str(scope or "all").strip().lower() == "watchlist" else "all"
    scope_label = "系统自选股" if (not stock_codes and scope_n == "watchlist") else ("指定代码" if stock_codes else "全 A 股")
    acquired, snapshot = _try_start_scan_state(
        trade_date, f"正在准备分批扫描（{scope_label}）…"
    )
    if not acquired:
        return False, snapshot

    codes_list = [str(c).strip() for c in (stock_codes or []) if str(c).strip()] or None
    t = threading.Thread(
        target=_scan_worker,
        args=(trade_date, codes_list, float(max_near_pct), scope_n),
        daemon=True,
        name="smc-monthly-zone-scan",
    )
    t.start()
    return True, snapshot


def scheduled_smc_monthly_zone_observe_cn(
    *,
    trade_date: Optional[str] = None,
    max_near_pct: float = MAX_STORED_NEAR_PCT,
    force: bool = False,
) -> Dict[str, Any]:
    """日终定时任务：全 A 股分批扫描并入库月线看涨 OB/FVG 观察池。"""
    import os

    explicit_date = bool((trade_date or "").strip())
    if not explicit_date and not force:
        raw_flag = (os.getenv("ENABLE_SMC_MONTHLY_OBSERVE") or "").strip().lower()
        if raw_flag in ("0", "false", "no", "off", "n"):
            logger.info("SMC 月线看涨 OB/FVG 观察定时任务已禁用（ENABLE_SMC_MONTHLY_OBSERVE=false）")
            return {"skipped": True, "reason": "ENABLE_SMC_MONTHLY_OBSERVE=false"}
        from backend_core.data_collectors.workflow.session_guard import (
            cn_session_closed_today,
        )

        if cn_session_closed_today():
            logger.info("SMC 月线看涨 OB/FVG 观察定时任务：A 股休市/节假日跳过")
            return {"skipped": True, "reason": "A股休市/节假日跳过"}

    acquired, _ = _try_start_scan_state(
        trade_date, "定时任务：正在准备全 A 股分批扫描…"
    )
    if not acquired:
        logger.info("SMC 月线看涨 OB/FVG 观察扫描已在运行中，跳过本次定时触发")
        return {"skipped": True, "reason": "already_running"}

    logger.info("开始执行定时任务：SMC 月线看涨 OB/FVG 观察扫描")
    _scan_worker(trade_date, None, float(max_near_pct))
    status = get_monthly_zone_scan_status()
    if status.get("error"):
        logger.error("定时任务 SMC 月线看涨 OB/FVG 观察扫描失败: %s", status["error"])
    else:
        logger.info("定时任务 SMC 月线看涨 OB/FVG 观察扫描完成: %s", status.get("message"))
    return status
