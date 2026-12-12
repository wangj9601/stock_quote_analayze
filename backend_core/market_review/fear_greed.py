# -*- coding: utf-8 -*-
"""A股恐惧贪婪指数（复盘用）：0=极度恐慌，100=极度贪婪。

分项取滚动历史分位后等权合成。描述当日情绪水位，不作择时信号。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

LOOKBACK = 252
MIN_HIST = 40
DISCLAIMER = "恐惧贪婪指数为规则合成情绪水位，描述历史相对位置，不作择时或买卖信号。"

_LABELS = (
    (25, "极度恐慌"),
    (45, "恐慌"),
    (55, "中性"),
    (75, "贪婪"),
    (101, "极度贪婪"),
)


def _safe(v: Any) -> Optional[float]:
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f:
        return None
    return f


def _as_dict(v: Any) -> Dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _percentile(hist: Sequence[float], value: Optional[float]) -> Optional[float]:
    if value is None or not hist:
        return None
    n = sum(1 for x in hist if x <= value)
    return round(100.0 * n / len(hist), 1)


def _label(score: Optional[float]) -> str:
    if score is None:
        return "未知"
    for upper, name in _LABELS:
        if score < upper:
            return name
    return "极度贪婪"


def _extract_raw_from_row(row: Dict[str, Any]) -> Dict[str, Optional[float]]:
    """从日复盘行提取分项原始值（越高越偏贪婪，波动/TRIN 已反向）。"""
    rules = _as_dict(row.get("rules_json"))
    env = _as_dict(rules.get("market_env"))
    breadth = _as_dict(env.get("breadth"))
    margin = _as_dict(env.get("margin"))
    fgi = _as_dict(env.get("fgi"))
    raw_existing = _as_dict(fgi.get("raw"))
    if raw_existing:
        return {k: _safe(v) for k, v in raw_existing.items()}

    sh_pct = None
    for idx in env.get("indexes") or []:
        name = str(idx.get("name") or "")
        if "上证" in name:
            sh_pct = _safe(idx.get("pct_chg"))
            break

    zt = _safe(row.get("limit_up_count"))
    dt = _safe(breadth.get("limit_down_count"))
    limit_ratio = None
    if zt is not None:
        denom = zt + (dt if dt is not None else 0.0)
        limit_ratio = zt / denom if denom > 0 else 1.0

    up_ratio = _safe(breadth.get("up_ratio"))
    trin = _safe(breadth.get("trin"))
    # TRIN 越高越恐慌 → 取负后再分位，分位仍「越高越贪婪」
    trin_inv = -trin if trin is not None else None

    rzye_delta_pct = _safe(margin.get("rzye_delta_pct"))
    lo_p = _safe(row.get("lo_percentile"))
    hi_p = _safe(row.get("hi_percentile"))
    dual = None
    if lo_p is not None and hi_p is not None:
        dual = (lo_p + hi_p) / 2.0
    elif lo_p is not None:
        dual = lo_p
    elif hi_p is not None:
        dual = hi_p

    return {
        "momentum": sh_pct,
        "breadth": up_ratio,
        "volume": _safe(row.get("vol_trillion")),
        "leverage": rzye_delta_pct,
        "limit_ratio": limit_ratio,
        "trin_inv": trin_inv,
        "dual_curve": dual,
        "prev_cb": _safe(row.get("prev_cb_return")),
    }


def _load_hist_rows(db: Session, trade_date: str, limit: int = LOOKBACK) -> List[Dict[str, Any]]:
    try:
        rows = db.execute(
            text(
                """
                SELECT trade_date, vol_trillion, limit_up_count, prev_cb_return,
                       lo_percentile, hi_percentile, rules_json
                FROM market_daily_review
                WHERE trade_date < :d
                ORDER BY trade_date DESC
                LIMIT :lim
                """
            ),
            {"d": trade_date[:10], "lim": limit},
        ).mappings().all()
    except Exception:
        logger.exception("恐惧贪婪历史加载失败 %s", trade_date)
        try:
            db.rollback()
        except Exception:
            pass
        return []
    out = [dict(r) for r in rows]
    out.reverse()
    return out


def _component_scores(
    today_raw: Dict[str, Optional[float]],
    hist_raws: Sequence[Dict[str, Optional[float]]],
) -> Dict[str, Optional[float]]:
    keys = (
        "momentum",
        "breadth",
        "volume",
        "leverage",
        "limit_ratio",
        "trin_inv",
        "dual_curve",
        "prev_cb",
    )
    out: Dict[str, Optional[float]] = {}
    for key in keys:
        # dual_curve 本身已是 0–100 分位，直接用
        if key == "dual_curve":
            out[key] = (
                round(today_raw[key], 1) if today_raw.get(key) is not None else None
            )
            continue
        hist_vals = [
            float(r[key])
            for r in hist_raws
            if r.get(key) is not None
        ]
        if len(hist_vals) < MIN_HIST and key != "dual_curve":
            # 样本不足时仍给今日相对值，但标为弱可用：用短窗
            if len(hist_vals) < 10:
                out[key] = None
                continue
        out[key] = _percentile(hist_vals, today_raw.get(key))
    return out


def compute_fear_greed(
    db: Session,
    trade_date: str,
    *,
    metrics: Optional[Dict[str, Any]] = None,
    market_env: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """计算当日恐惧贪婪指数，写入 market_env.fgi 结构。"""
    d = trade_date[:10]
    metrics = metrics or {}
    market_env = market_env or {}

    today_row = {
        "trade_date": d,
        "vol_trillion": metrics.get("vol_trillion", market_env.get("vol_trillion")),
        "limit_up_count": metrics.get("limit_up_count"),
        "prev_cb_return": metrics.get("prev_cb_return"),
        "lo_percentile": metrics.get("lo_percentile"),
        "hi_percentile": metrics.get("hi_percentile"),
        "rules_json": {
            "market_env": {
                "breadth": market_env.get("breadth"),
                "margin": market_env.get("margin"),
                "indexes": market_env.get("indexes"),
            }
        },
    }
    today_raw = _extract_raw_from_row(today_row)
    hist_rows = _load_hist_rows(db, d, LOOKBACK)
    hist_raws = [_extract_raw_from_row(r) for r in hist_rows]
    components = _component_scores(today_raw, hist_raws)

    usable = [v for v in components.values() if v is not None]
    score = round(sum(usable) / len(usable), 1) if usable else None
    hist_n = len(hist_rows)

    return {
        "available": score is not None,
        "trade_date": d,
        "score": score,
        "label": _label(score),
        "components": components,
        "raw": {k: (None if v is None else round(float(v), 6)) for k, v in today_raw.items()},
        "hist_days": hist_n,
        "component_count": len(usable),
        "disclaimer": DISCLAIMER,
        "note": None
        if hist_n >= MIN_HIST
        else (f"历史样本 {hist_n} 日，分位稳定性偏弱" if score is not None else "样本不足，暂无读数"),
    }


def summarize_period_fgi(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """周/月：只读日快照 rules_json.market_env.fgi。"""
    series: List[Dict[str, Any]] = []
    for row in rows:
        env = _as_dict(_as_dict(row.get("rules_json")).get("market_env"))
        fgi = _as_dict(env.get("fgi"))
        score = _safe(fgi.get("score"))
        if score is None and not fgi.get("available"):
            continue
        series.append(
            {
                "trade_date": str(row.get("trade_date") or "")[:10],
                "score": score,
                "label": fgi.get("label") or _label(score),
            }
        )
    scores = [p["score"] for p in series if p.get("score") is not None]
    if not scores:
        return {
            "available": False,
            "series": [],
            "covered_days": 0,
            "note": "区间内日复盘尚无恐惧贪婪指数，请先重算日复盘。",
        }

    def _avg(vals: List[float]) -> Optional[float]:
        return round(sum(vals) / len(vals), 1) if vals else None

    extreme_fear = sum(1 for s in scores if s < 25)
    fear = sum(1 for s in scores if 25 <= s < 45)
    neutral = sum(1 for s in scores if 45 <= s < 55)
    greed = sum(1 for s in scores if 55 <= s < 75)
    extreme_greed = sum(1 for s in scores if s >= 75)
    return {
        "available": True,
        "series": series,
        "covered_days": len(series),
        "avg_score": _avg(scores),
        "min_score": round(min(scores), 1),
        "max_score": round(max(scores), 1),
        "start": series[0],
        "end": series[-1],
        "extreme_fear_days": extreme_fear,
        "fear_days": fear,
        "neutral_days": neutral,
        "greed_days": greed,
        "extreme_greed_days": extreme_greed,
        "disclaimer": DISCLAIMER,
        "note": None,
    }


def fgi_blurb(fgi: Dict[str, Any]) -> str:
    if not fgi or not fgi.get("available"):
        return ""
    if fgi.get("series") is not None:
        # period
        return (
            f"恐惧贪婪日均 {fgi.get('avg_score')}（{fgi.get('min_score')}–{fgi.get('max_score')}），"
            f"极恐 {int(fgi.get('extreme_fear_days') or 0)} 天、恐慌 {int(fgi.get('fear_days') or 0)} 天、"
            f"贪婪 {int(fgi.get('greed_days') or 0)} 天、极贪 {int(fgi.get('extreme_greed_days') or 0)} 天。"
        )
    return f"恐惧贪婪指数 {fgi.get('score')}（{fgi.get('label')}）。"
