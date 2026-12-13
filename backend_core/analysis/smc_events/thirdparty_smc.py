# -*- coding: utf-8 -*-
"""第三方 smartmoneyconcepts 现算适配（只读，不入库）。

管理端「SMC*-第三方组件」菜单专用。生产自研 ``smc_engine`` / 事件表口径不变。
依赖可选：未安装时 ``available()`` 为 False，API 返回明确提示。
"""

from __future__ import annotations

import logging
import math
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from backend_core.analysis.smc_events.batch_engine import (
    DEFAULT_LOOKBACK_BARS,
    INDEX_BOARD_MARKET_TYPES,
    _normalize_market_type,
    _normalize_period,
    _period_calendar_buffer_days,
    _preload_daily_bars_range,
    _preload_local_adj_factors,
    _resolve_latest_trade_date,
    apply_local_qfq_point_in_time,
)
from backend_core.analysis.smc_events.monthly_support import (
    daily_bars_to_monthly_for_smc,
)
from backend_core.analysis.smc_events.weekly_support import (
    daily_bars_to_weekly_for_smc,
)

logger = logging.getLogger(__name__)

DEFAULT_SWING_LENGTH = 5
DEFAULT_RANGE_PERCENT = 0.01
SOURCE_NAME = "smartmoneyconcepts"


def available() -> Tuple[bool, Optional[str]]:
    """返回 (是否可用, 不可用原因)。"""
    try:
        from smartmoneyconcepts import smc  # noqa: F401
        import pandas as pd  # noqa: F401
    except ImportError as exc:
        return False, f"缺少可选依赖 smartmoneyconcepts/pandas：{exc}"
    return True, None


def _is_num(v: Any) -> bool:
    try:
        if v is None:
            return False
        f = float(v)
        return not math.isnan(f)
    except (TypeError, ValueError):
        return False


def _num(v: Any) -> Optional[float]:
    if not _is_num(v):
        return None
    return round(float(v), 4)


def _bars_to_df(bars: Sequence[Dict[str, Any]]):
    import pandas as pd

    df = pd.DataFrame(
        [
            {
                "open": float(b["open"]),
                "high": float(b["high"]),
                "low": float(b["low"]),
                "close": float(b["close"]),
                "volume": float(b.get("volume") or 0),
            }
            for b in bars
        ]
    )
    df.index = pd.to_datetime([str(b["date"])[:10] for b in bars])
    return df


def resample_bars_for_period(
    daily: Sequence[Dict[str, Any]],
    period: str,
    asof: str,
    lookback: int,
) -> List[Dict[str, Any]]:
    """日线按周期聚成第三方计算用的 K 线。周线用周五标签，月线用月末交易日。"""
    lb = max(60, min(400, int(lookback or DEFAULT_LOOKBACK_BARS)))
    prd = _normalize_period(period)
    if prd == "weekly":
        return daily_bars_to_weekly_for_smc(daily, through_friday=asof, max_bars=lb)
    if prd == "monthly":
        return daily_bars_to_monthly_for_smc(daily, through_month_end=asof, max_bars=lb)
    bars = list(daily or [])
    if len(bars) > lb:
        bars = bars[-lb:]
    return bars


def _prepare_bars(
    db: Session,
    *,
    code: str,
    market_type: str,
    period: str,
    asof: Optional[str],
    lookback: int,
) -> Dict[str, Any]:
    symbol = str(code or "").strip()
    mkt = _normalize_market_type(market_type)
    prd = _normalize_period(period)
    if not symbol:
        return {"ok": False, "error": "请填写代码"}

    day = str(asof or "")[:10] or _resolve_latest_trade_date(db, market_type=mkt)
    if not day:
        return {"ok": False, "error": "没有可用行情", "code": symbol, "market_type": mkt}

    lb = max(60, min(400, int(lookback or DEFAULT_LOOKBACK_BARS)))
    cal_buf = max(_period_calendar_buffer_days(prd), lb * 2 + 30)
    min_date = (date.fromisoformat(day) - timedelta(days=cal_buf)).isoformat()
    by_code, names = _preload_daily_bars_range(
        db,
        min_date=min_date,
        max_date=day,
        market_type=mkt,
        stock_codes=[symbol],
    )
    daily = list(by_code.get(symbol) or [])
    if len(daily) < 30:
        return {
            "ok": False,
            "error": f"样本不足（日线 {len(daily)} 根）",
            "code": symbol,
            "name": names.get(symbol) or "",
            "asof": day,
            "market_type": mkt,
            "period": prd,
        }

    factors = None
    price_adjust = "none"
    if mkt not in INDEX_BOARD_MARKET_TYPES:
        factors_map = _preload_local_adj_factors(db, stock_codes=[symbol])
        factors = factors_map.get(symbol)
        if factors:
            asof_d = date.fromisoformat(day)
            daily, price_adjust = apply_local_qfq_point_in_time(daily, factors, asof_d)
            price_adjust = price_adjust or "qfq"

    bars = resample_bars_for_period(daily, prd, day, lb)
    if len(bars) < 30:
        return {
            "ok": False,
            "error": f"样本不足（{prd} {len(bars)} 根）",
            "code": symbol,
            "name": names.get(symbol) or "",
            "asof": day,
            "market_type": mkt,
            "period": prd,
        }

    return {
        "ok": True,
        "code": symbol,
        "name": names.get(symbol) or "",
        "asof": day,
        "market_type": mkt,
        "period": prd,
        "price_adjust": price_adjust,
        "bars": bars,
        "bar_count": len(bars),
        "last_close": _num(bars[-1].get("close")),
    }


def _mitigated_index(raw: Any) -> Optional[int]:
    """库里 0 表示尚未被后续 K 线触及。"""
    if not _is_num(raw):
        return None
    idx = int(float(raw))
    return idx if idx > 0 else None


def _excess_pct(close: Optional[float], level: Optional[float]) -> Optional[float]:
    if close is None or level is None or level == 0:
        return None
    return round((close - level) / level * 100.0, 2)


def _zone_row(
    *,
    index: int,
    dates: Sequence[str],
    direction: str,
    high: Optional[float],
    low: Optional[float],
    mitigated: Optional[int],
    kind: str,
) -> Dict[str, Any]:
    open_label = "活跃" if kind == "ob" else "未回补"
    done_label = "已缓解" if kind == "ob" else "已回补"
    status = "open" if mitigated is None else "mitigated"
    return {
        "index": index,
        "trade_date": dates[index],
        "direction": direction,
        "direction_label": "看涨" if direction == "bullish" else "看跌",
        "high": high,
        "low": low,
        "mitigated_index": mitigated,
        "mitigated_date": dates[mitigated] if mitigated is not None and mitigated < len(dates) else None,
        "status": status,
        "status_label": open_label if status == "open" else done_label,
        "source": SOURCE_NAME,
    }


def _nearest_zone(
    zones: Sequence[Dict[str, Any]], close: Optional[float]
) -> Optional[Dict[str, Any]]:
    if close is None or not zones:
        return None

    def dist(zone: Dict[str, Any]) -> float:
        low = zone.get("low")
        high = zone.get("high")
        if low is None or high is None:
            return 1e18
        if close < float(low):
            return float(low) - close
        if close > float(high):
            return close - float(high)
        return 0.0

    return min(zones, key=dist)


def _attach_zone_snapshot(
    events: List[Dict[str, Any]],
    order_blocks: Sequence[Dict[str, Any]],
    fvgs: Sequence[Dict[str, Any]],
) -> None:
    """按事件当根 K 线，统计当时仍有效的 OB / 未回补 FVG。"""
    for event in events:
        bar_i = int(event["index"])
        close = event.get("close")
        event["excess_pct"] = _excess_pct(close, event.get("level"))
        for prefix, zones in (("ob", order_blocks), ("fvg", fvgs)):
            alive = []
            for zone in zones:
                if int(zone["index"]) > bar_i:
                    continue
                mit = zone.get("mitigated_index")
                if mit is not None and int(mit) <= bar_i:
                    continue
                alive.append(zone)
            nearest = _nearest_zone(alive, close)
            count_key = "active_ob_count" if prefix == "ob" else "open_fvg_count"
            event[count_key] = len(alive)
            event[f"nearest_{prefix}_low"] = None if nearest is None else nearest.get("low")
            event[f"nearest_{prefix}_high"] = None if nearest is None else nearest.get("high")
            event[f"nearest_{prefix}_direction"] = None if nearest is None else nearest.get("direction")


def run_thirdparty_structure(
    bars: Sequence[Dict[str, Any]],
    *,
    swing_length: int = DEFAULT_SWING_LENGTH,
) -> Dict[str, Any]:
    """对已准备好的 OHLC 跑第三方结构事件 / FVG / OB。"""
    ok, err = available()
    if not ok:
        return {"ok": False, "error": err, "source": SOURCE_NAME}

    from smartmoneyconcepts import smc

    ohlc = _bars_to_df(bars)
    dates = [str(b["date"])[:10] for b in bars]
    swing_n = max(2, min(50, int(swing_length or DEFAULT_SWING_LENGTH)))
    swing = smc.swing_highs_lows(ohlc, swing_length=swing_n)
    bos_choch = smc.bos_choch(ohlc, swing, close_break=True)

    ob = None
    ob_err: Optional[str] = None
    try:
        ob = smc.ob(ohlc, swing, close_mitigation=False)
    except Exception as exc:  # noqa: BLE001
        ob_err = str(exc)
        logger.warning("smartmoneyconcepts.ob failed: %s", exc)

    fvg = smc.fvg(ohlc, join_consecutive=False)

    events: List[Dict[str, Any]] = []
    for i in range(len(ohlc)):
        bos_v = bos_choch["BOS"].iloc[i] if "BOS" in bos_choch.columns else None
        choch_v = bos_choch["CHOCH"].iloc[i] if "CHOCH" in bos_choch.columns else None
        level = bos_choch["Level"].iloc[i] if "Level" in bos_choch.columns else None
        close = _num(bars[i].get("close"))
        if _is_num(bos_v) and float(bos_v) != 0:
            direction = "bullish" if float(bos_v) > 0 else "bearish"
            events.append(
                {
                    "index": i,
                    "trade_date": dates[i],
                    "event_type": "bos",
                    "direction": direction,
                    "direction_label": "看涨" if direction == "bullish" else "看跌",
                    "event_key": f"bos_{direction}",
                    "event_key_label": "看涨结构延续" if direction == "bullish" else "看跌结构延续",
                    "level": _num(level),
                    "close": close,
                    "source": SOURCE_NAME,
                }
            )
        if _is_num(choch_v) and float(choch_v) != 0:
            direction = "bullish" if float(choch_v) > 0 else "bearish"
            events.append(
                {
                    "index": i,
                    "trade_date": dates[i],
                    "event_type": "choch",
                    "direction": direction,
                    "direction_label": "看涨" if direction == "bullish" else "看跌",
                    "event_key": f"choch_{direction}",
                    "event_key_label": "看涨性质转换" if direction == "bullish" else "看跌性质转换",
                    "level": _num(level),
                    "close": close,
                    "source": SOURCE_NAME,
                }
            )

    fvgs: List[Dict[str, Any]] = []
    for i in range(len(ohlc)):
        v = fvg["FVG"].iloc[i] if "FVG" in fvg.columns else None
        if not _is_num(v) or float(v) == 0:
            continue
        direction = "bullish" if float(v) > 0 else "bearish"
        fvgs.append(
            _zone_row(
                index=i,
                dates=dates,
                direction=direction,
                high=_num(fvg["Top"].iloc[i]) if "Top" in fvg.columns else None,
                low=_num(fvg["Bottom"].iloc[i]) if "Bottom" in fvg.columns else None,
                mitigated=_mitigated_index(
                    fvg["MitigatedIndex"].iloc[i] if "MitigatedIndex" in fvg.columns else None
                ),
                kind="fvg",
            )
        )

    obs: List[Dict[str, Any]] = []
    if ob is not None:
        for i in range(len(ohlc)):
            v = ob["OB"].iloc[i] if "OB" in ob.columns else None
            if not _is_num(v) or float(v) == 0:
                continue
            direction = "bullish" if float(v) > 0 else "bearish"
            obs.append(
                _zone_row(
                    index=i,
                    dates=dates,
                    direction=direction,
                    high=_num(ob["Top"].iloc[i]) if "Top" in ob.columns else None,
                    low=_num(ob["Bottom"].iloc[i]) if "Bottom" in ob.columns else None,
                    mitigated=_mitigated_index(
                        ob["MitigatedIndex"].iloc[i] if "MitigatedIndex" in ob.columns else None
                    ),
                    kind="ob",
                )
            )

    _attach_zone_snapshot(events, obs, fvgs)

    return {
        "ok": True,
        "source": SOURCE_NAME,
        "swing_length": swing_n,
        "swing_count": int((swing["HighLow"].fillna(0) != 0).sum())
        if "HighLow" in swing.columns
        else 0,
        "events": events,
        "fvgs": fvgs,
        "order_blocks": obs,
        "ob_error": ob_err,
        "summary": {
            "events": len(events),
            "bullish": sum(1 for e in events if e["direction"] == "bullish"),
            "bearish": sum(1 for e in events if e["direction"] == "bearish"),
            "choch": sum(1 for e in events if e["event_type"] == "choch"),
            "bos": sum(1 for e in events if e["event_type"] == "bos"),
            "fvgs": len(fvgs),
            "order_blocks": len(obs),
            "by_event_key": {
                "choch_bullish": sum(1 for e in events if e["event_key"] == "choch_bullish"),
                "choch_bearish": sum(1 for e in events if e["event_key"] == "choch_bearish"),
                "bos_bullish": sum(1 for e in events if e["event_key"] == "bos_bullish"),
                "bos_bearish": sum(1 for e in events if e["event_key"] == "bos_bearish"),
            },
        },
    }


def run_thirdparty_liquidity(
    bars: Sequence[Dict[str, Any]],
    *,
    swing_length: int = DEFAULT_SWING_LENGTH,
    range_percent: float = DEFAULT_RANGE_PERCENT,
) -> Dict[str, Any]:
    """第三方 liquidity：等高/等低池，以及 Swept 索引。"""
    ok, err = available()
    if not ok:
        return {"ok": False, "error": err, "source": SOURCE_NAME}

    from smartmoneyconcepts import smc

    ohlc = _bars_to_df(bars)
    dates = [str(b["date"])[:10] for b in bars]
    swing_n = max(2, min(50, int(swing_length or DEFAULT_SWING_LENGTH)))
    rng = float(range_percent if range_percent is not None else DEFAULT_RANGE_PERCENT)
    rng = max(0.001, min(0.1, rng))

    swing = smc.swing_highs_lows(ohlc, swing_length=swing_n)
    liq = smc.liquidity(ohlc, swing, range_percent=rng)

    pools: List[Dict[str, Any]] = []
    sweeps: List[Dict[str, Any]] = []
    for i in range(len(ohlc)):
        v = liq["Liquidity"].iloc[i] if "Liquidity" in liq.columns else None
        if not _is_num(v) or float(v) == 0:
            continue
        # 文档：1=bullish liquidity（买侧等高）, -1=bearish（卖侧等低）
        side = "buy_side" if float(v) > 0 else "sell_side"
        level = _num(liq["Level"].iloc[i]) if "Level" in liq.columns else None
        end_idx = liq["End"].iloc[i] if "End" in liq.columns else None
        swept_idx = liq["Swept"].iloc[i] if "Swept" in liq.columns else None
        end_i = int(end_idx) if _is_num(end_idx) else None
        swept_i = int(swept_idx) if _is_num(swept_idx) else None
        end_date = dates[end_i] if end_i is not None and 0 <= end_i < len(dates) else None
        swept_date = (
            dates[swept_i] if swept_i is not None and 0 <= swept_i < len(dates) else None
        )
        status = "swept" if swept_date else "open"
        above = side == "buy_side"
        place = "上方等高" if above else "下方等低"
        level_txt = f"{level:.2f}" if level is not None else "--"
        pool_note = (
            f"{place} {level_txt}，{swept_date} 已扫"
            if swept_date
            else f"{place} {level_txt}，尚未被扫"
        )
        pool = {
            "index": i,
            "trade_date": dates[i],
            "formed_date": dates[i],
            "side": side,
            "side_label": "上方" if above else "下方",
            "direction": "bearish" if above else "bullish",
            "direction_label": "上方" if above else "下方",
            "kind": "equal_highs" if above else "equal_lows",
            "kind_label": "等高" if above else "等低",
            "event_key_label": pool_note,
            "price": level,
            "level": level,
            "end_index": end_i,
            "end_date": end_date,
            "swept_index": swept_i,
            "swept_date": swept_date,
            "status": status,
            "status_label": "已扫" if status == "swept" else "未扫",
            "source": SOURCE_NAME,
        }
        pools.append(pool)
        if swept_date:
            direction = "bearish" if above else "bullish"
            sweeps.append(
                {
                    "trade_date": swept_date,
                    "event_type": "sweep",
                    "direction": direction,
                    "direction_label": "看跌" if direction == "bearish" else "看涨",
                    "event_key_label": f"扫过{place} {level_txt}（池子形成于 {dates[i]}）",
                    "level": level,
                    "pool_side": side,
                    "pool_kind": pool["kind"],
                    "pool_price": level,
                    "pool_date": dates[i],
                    "close": _num(bars[swept_i].get("close")) if swept_i is not None else None,
                    "source": SOURCE_NAME,
                }
            )

    return {
        "ok": True,
        "source": SOURCE_NAME,
        "swing_length": swing_n,
        "range_percent": rng,
        "pools": pools,
        "sweeps": sweeps,
        "summary": {
            "pools": len(pools),
            "open": sum(1 for p in pools if p["status"] == "open"),
            "swept": sum(1 for p in pools if p["status"] == "swept"),
            "sweeps": len(sweeps),
            "bullish": sum(1 for s in sweeps if s["direction"] == "bullish"),
            "bearish": sum(1 for s in sweeps if s["direction"] == "bearish"),
        },
    }


def analyze_thirdparty_events(
    db: Session,
    *,
    code: str,
    market_type: str = "CN",
    period: str = "daily",
    asof: Optional[str] = None,
    lookback: int = DEFAULT_LOOKBACK_BARS,
    swing_length: int = DEFAULT_SWING_LENGTH,
) -> Dict[str, Any]:
    ok, err = available()
    if not ok:
        return {
            "ok": False,
            "error": err,
            "source": SOURCE_NAME,
            "hint": "请在当前运行环境执行：pip install smartmoneyconcepts pandas",
        }
    prep = _prepare_bars(
        db,
        code=code,
        market_type=market_type,
        period=period,
        asof=asof,
        lookback=lookback,
    )
    if not prep.get("ok"):
        return {**prep, "source": SOURCE_NAME}
    struct = run_thirdparty_structure(prep["bars"], swing_length=swing_length)
    if not struct.get("ok"):
        return {
            **prep,
            "ok": False,
            "error": struct.get("error") or "第三方结构计算失败",
            "source": SOURCE_NAME,
        }
    return {
        "ok": True,
        "source": SOURCE_NAME,
        "code": prep["code"],
        "name": prep["name"],
        "asof": prep["asof"],
        "market_type": prep["market_type"],
        "period": prep["period"],
        "price_adjust": prep["price_adjust"],
        "bar_count": prep["bar_count"],
        "last_close": prep["last_close"],
        "swing_length": struct["swing_length"],
        "swing_count": struct["swing_count"],
        "events": struct["events"],
        "fvgs": struct["fvgs"],
        "order_blocks": struct["order_blocks"],
        "ob_error": struct.get("ob_error"),
        "summary": struct["summary"],
        "caveat": (
            "第三方摆动点=swing_length 窗口高低点；与自研分形 ZigZag+ATR 不同，"
            "结果仅供对照，不写回 smc_structure_events。"
        ),
    }


def analyze_thirdparty_liquidity(
    db: Session,
    *,
    code: str,
    market_type: str = "CN",
    period: str = "daily",
    asof: Optional[str] = None,
    lookback: int = DEFAULT_LOOKBACK_BARS,
    swing_length: int = DEFAULT_SWING_LENGTH,
    range_percent: float = DEFAULT_RANGE_PERCENT,
) -> Dict[str, Any]:
    ok, err = available()
    if not ok:
        return {
            "ok": False,
            "error": err,
            "source": SOURCE_NAME,
            "hint": "请在当前运行环境执行：pip install smartmoneyconcepts pandas",
        }
    prep = _prepare_bars(
        db,
        code=code,
        market_type=market_type,
        period=period,
        asof=asof,
        lookback=lookback,
    )
    if not prep.get("ok"):
        return {**prep, "source": SOURCE_NAME}
    liq = run_thirdparty_liquidity(
        prep["bars"],
        swing_length=swing_length,
        range_percent=range_percent,
    )
    if not liq.get("ok"):
        return {
            **prep,
            "ok": False,
            "error": liq.get("error") or "第三方扫荡池计算失败",
            "source": SOURCE_NAME,
        }
    return {
        "ok": True,
        "source": SOURCE_NAME,
        "code": prep["code"],
        "name": prep["name"],
        "asof": prep["asof"],
        "market_type": prep["market_type"],
        "period": prep["period"],
        "price_adjust": prep["price_adjust"],
        "bar_count": prep["bar_count"],
        "last_close": prep["last_close"],
        "swing_length": liq["swing_length"],
        "range_percent": liq["range_percent"],
        "pools": liq["pools"],
        "sweeps": liq["sweeps"],
        "summary": liq["summary"],
        "caveat": (
            "第三方 liquidity=等高/等低聚合；与自研扫荡池（摆动+等高等低+穿越）口径不同，"
            "结果仅供对照，不写回 smc_liquidity_sweeps。"
        ),
    }
