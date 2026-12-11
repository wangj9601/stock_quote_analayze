# -*- coding: utf-8 -*-
"""每日复盘：低迷后的板块启动观察。

不改主线上榜。只看相对轮动和当日资金的交叉，再用多窗斜率作旁证。
改善承接且此前仍落后或中长线仍弱 → 启动。
左侧潜伏且同样低迷 → 观察。
改善虚火单列不确认。全面走强、主升确认不进入本节。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

STANCE_START = "启动"
STANCE_WATCH = "观察"
STANCE_HOLLOW = "不确认"

SIGNAL_START = "improve_bid"
SIGNAL_WATCH = "left_ambush"
SIGNAL_HOLLOW = "improve_hollow"
SIGNAL_MAIN_UP = "main_uptrend"

TREND_EXCLUDE = "全面走强"
TREND_SHORT_BOUNCE = "长弱短强"
SLOPE_NOTE_BOUNCE = "短线反抽，中长线不配"
HOLLOW_NOTE = "位置在修、资金没跟"
SLOPE_UNCOVERED = "斜率未覆盖"

CAP_START = 8
CAP_WATCH = 8
CAP_HOLLOW = 5

_WINDOW_FIELDS = (
    (120, "sector_slope_120", "board_env_120"),
    (60, "sector_slope", "board_env"),
    (20, "sector_slope_20", "board_env_20"),
    (10, "sector_slope_short", "board_env_short"),
    (5, "sector_slope_5", "board_env_5"),
)
_ENV_SCORE = {"strong": 1, "neutral": 0, "weak": -1}
_STANCE_RANK = {STANCE_START: 0, STANCE_WATCH: 1, STANCE_HOLLOW: 2}


def previous_quadrant(points: Sequence[Dict[str, Any]], asof: str) -> Optional[str]:
    """取截至日前最后一条有象限的点。当天刚掉进落后不算一段时间低迷。"""
    day = str(asof or "")[:10]
    latest: Optional[str] = None
    for point in points or []:
        point_day = str(point.get("trade_date") or "")[:10]
        quadrant = str(point.get("quadrant") or "")
        if not point_day or not quadrant or point_day >= day:
            continue
        latest = quadrant
    return latest


def long_windows_weak(windows: Sequence[Dict[str, Any]]) -> bool:
    """120 与 60 日环境均值 ≤ -0.5，与「长弱短强」的长端同一把尺子。"""
    by_win: Dict[int, str] = {}
    for row in windows or []:
        try:
            window = int(row.get("window") or 0)
        except (TypeError, ValueError):
            continue
        env = str(row.get("env") or "")
        if env in _ENV_SCORE:
            by_win[window] = env
    long_envs = [by_win[w] for w in (120, 60) if w in by_win]
    if not long_envs:
        return False
    score = sum(_ENV_SCORE[env] for env in long_envs) / len(long_envs)
    return score <= -0.5


def _slope_note(trend_label: Optional[str], stance: str) -> str:
    parts: List[str] = []
    if stance == STANCE_HOLLOW:
        parts.append(HOLLOW_NOTE)
    label = str(trend_label or "").strip()
    if label == TREND_SHORT_BOUNCE:
        parts.append(SLOPE_NOTE_BOUNCE)
    elif label and label != "数据不足":
        parts.append(label)
    elif not parts:
        parts.append(SLOPE_UNCOVERED)
    return "；".join(parts)


def classify_startup_candidate(
    *,
    signal_key: Optional[str],
    today_quadrant: Optional[str],
    prior_quadrant: Optional[str],
    trend_label: Optional[str],
    long_weak: bool,
) -> Optional[Dict[str, str]]:
    """返回立场和斜率旁证。不够低迷、全面走强、主升确认都返回空。"""
    key = str(signal_key or "")
    label = str(trend_label or "")
    if label == TREND_EXCLUDE or key == SIGNAL_MAIN_UP:
        return None
    dormant = prior_quadrant == "lagging" or bool(long_weak)
    if key == SIGNAL_START and dormant:
        stance = STANCE_START
    elif key == SIGNAL_WATCH and str(today_quadrant or "") == "lagging" and dormant:
        stance = STANCE_WATCH
    elif key == SIGNAL_HOLLOW and dormant:
        stance = STANCE_HOLLOW
    else:
        return None
    return {"stance": stance, "slope_note": _slope_note(label, stance)}


def _empty_kind(note: str) -> Dict[str, Any]:
    return {
        "rows": [],
        "note": note,
        "counts": {"startup": 0, "watch": 0, "hollow": 0, "covered": False},
    }


def _cap(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    caps = {STANCE_START: CAP_START, STANCE_WATCH: CAP_WATCH, STANCE_HOLLOW: CAP_HOLLOW}
    kept: Dict[str, List[Dict[str, Any]]] = {k: [] for k in caps}
    ordered = sorted(
        rows,
        key=lambda row: (
            _STANCE_RANK.get(str(row.get("stance")), 9),
            -(float(row.get("change_percent") or -999) if row.get("stance") == STANCE_HOLLOW else 0),
            -(float(row.get("net_inflow") or 0)),
        ),
    )
    for row in ordered:
        stance = str(row.get("stance") or "")
        bucket = kept.get(stance)
        if bucket is None or len(bucket) >= caps[stance]:
            continue
        bucket.append(row)
    return kept[STANCE_START] + kept[STANCE_WATCH] + kept[STANCE_HOLLOW]


def _counts(rows: Sequence[Dict[str, Any]], *, covered: bool) -> Dict[str, Any]:
    return {
        "startup": sum(1 for row in rows if row.get("stance") == STANCE_START),
        "watch": sum(1 for row in rows if row.get("stance") == STANCE_WATCH),
        "hollow": sum(1 for row in rows if row.get("stance") == STANCE_HOLLOW),
        "covered": covered,
    }


def _kind_note(label: str, rows: Sequence[Dict[str, Any]], *, covered: bool, reason: str) -> str:
    if not covered:
        return f"{label}{reason}"
    counts = _counts(rows, covered=True)
    return (
        f"{label}：启动 {counts['startup']}、观察 {counts['watch']}、不确认 {counts['hollow']}。"
    )


def _trend_for_code(slopes: Dict[int, Dict[str, Dict[str, Any]]], code: str) -> Dict[str, Any]:
    from backend_core.board_metrics.sector_slope_store import slope_strong_threshold_for_window
    from backend_core.strategies.gms.board_resonance import (
        evaluate_board_environment,
        evaluate_multi_window_board_trend,
    )

    item: Dict[str, Any] = {}
    for window, slope_key, env_key in _WINDOW_FIELDS:
        row = (slopes.get(window) or {}).get(code) or {}
        judged = evaluate_board_environment(
            sector_slope_v=row.get("sector_slope"),
            board_change_percent=None,
            use_realtime_fallback=False,
            slope_r2=row.get("slope_r2"),
            sector_slope_window=window,
            slope_strong_threshold=slope_strong_threshold_for_window(window),
        )
        item[slope_key] = row.get("sector_slope")
        item[env_key] = judged.get("board_env")
    return evaluate_multi_window_board_trend(item)


def _select_rows(
    items: Sequence[Dict[str, Any]],
    points_by_code: Dict[str, Sequence[Dict[str, Any]]],
    slopes: Dict[int, Dict[str, Dict[str, Any]]],
    *,
    asof: str,
    board_kind: str,
) -> List[Dict[str, Any]]:
    chosen: List[Dict[str, Any]] = []
    for item in items:
        code = str(item.get("board_code") or "")
        if not code:
            continue
        trend = _trend_for_code(slopes, code)
        windows = trend.get("board_trend_windows") or []
        verdict = classify_startup_candidate(
            signal_key=item.get("signal_key"),
            today_quadrant=item.get("rotation_quadrant"),
            prior_quadrant=previous_quadrant(points_by_code.get(code) or [], asof),
            trend_label=trend.get("board_trend_label"),
            long_weak=long_windows_weak(windows),
        )
        if not verdict:
            continue
        net = item.get("main_net_inflow")
        yi = item.get("main_net_yi")
        try:
            yi_out = None if yi is None else round(float(yi), 1)
        except (TypeError, ValueError):
            yi_out = None
        chosen.append(
            {
                "board_kind": board_kind,
                "board_type": board_kind,
                "board_code": code,
                "board_name": item.get("board_name") or code,
                "stance": verdict["stance"],
                "signal_key": item.get("signal_key"),
                "signal_label": item.get("signal_label"),
                "quadrant": item.get("rotation_quadrant"),
                "rotation_label": item.get("rotation_label"),
                "change_percent": item.get("change_percent"),
                "net_inflow": net,
                "net_inflow_yi": yi_out,
                "trend_label": trend.get("board_trend_label"),
                "slope_note": verdict["slope_note"],
            }
        )
    return _cap(chosen)


def _load_kind(db: Session, trade_date: str, board_kind: str) -> Dict[str, Any]:
    from backend_api.utils.board_flow_bubbles import (
        ROTATION_LOOKBACK,
        ROTATION_WINDOW,
        build_fund_bubbles,
    )
    from backend_api.utils.board_rotation import fetch_industry_rotation
    from backend_core.board_metrics.sector_slope_store import load_board_sector_slopes_multi

    label = "概念" if board_kind == "concept" else "行业"
    rows = db.execute(
        text(
            """
            SELECT board_code, board_name, change_percent,
                   inflow_amount, outflow_amount, main_net_inflow
            FROM board_fund_flow_daily
            WHERE board_kind = :kind
              AND board_code_source = 'tonghuashun'
              AND trade_date = CAST(:td AS date)
            """
        ),
        {"kind": board_kind, "td": trade_date},
    ).mappings().all()
    if not rows:
        return _empty_kind(f"{label}当日无资金流，启动观察未覆盖。")

    rotation = fetch_industry_rotation(
        db,
        window=ROTATION_WINDOW,
        lookback=ROTATION_LOOKBACK,
        board_kind=board_kind,
        asof=trade_date,
    )
    if not (rotation or {}).get("boards"):
        reason = str((rotation or {}).get("note") or "相对轮动未覆盖，无法判断启动。")
        return _empty_kind(f"{label}{reason}")

    bubbles = build_fund_bubbles(trade_date, rows, board_kind=board_kind, rotation=rotation)
    points_by_code = {
        str(board.get("board_code")): list(board.get("points") or [])
        for board in rotation.get("boards") or []
        if board.get("board_code")
    }
    interesting = [
        item
        for item in bubbles.get("items") or []
        if item.get("signal_key") in (SIGNAL_START, SIGNAL_WATCH, SIGNAL_HOLLOW)
    ]
    codes = [str(item.get("board_code")) for item in interesting if item.get("board_code")]
    slopes: Dict[int, Dict[str, Dict[str, Any]]] = {}
    if codes:
        slopes = load_board_sector_slopes_multi(
            db,
            codes,
            board_kind=board_kind,
            asof_date=trade_date,
        )
    selected = _select_rows(
        interesting,
        points_by_code,
        slopes,
        asof=trade_date,
        board_kind=board_kind,
    )
    return {
        "rows": selected,
        "note": _kind_note(label, selected, covered=True, reason=""),
        "counts": _counts(selected, covered=True),
    }


def build_startup_watch(db: Session, trade_date: str) -> Dict[str, Any]:
    """行业、概念各算一批。某一侧失败不影响另一侧，也不改主线。"""
    day = str(trade_date or "")[:10]
    packs: Dict[str, Dict[str, Any]] = {}
    for kind in ("industry", "concept"):
        label = "概念" if kind == "concept" else "行业"
        try:
            packs[kind] = _load_kind(db, day, kind)
        except Exception:
            logger.exception("复盘启动观察失败 kind=%s trade_date=%s", kind, day)
            try:
                db.rollback()
            except Exception:
                pass
            packs[kind] = _empty_kind(f"{label}启动观察计算失败。")
    industry = packs["industry"]
    concept = packs["concept"]
    summary = f"{industry['note']}{concept['note']}全面走强和主升确认不在此列。"
    return {
        "rows": list(industry["rows"]) + list(concept["rows"]),
        "summary": summary,
        "industry": industry["counts"],
        "concept": concept["counts"],
    }
