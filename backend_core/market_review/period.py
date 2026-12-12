# -*- coding: utf-8 -*-
"""周报 / 月报：汇总已有每日复盘，不逐日补算。"""

from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session

from backend_core.market_review.compute import (
    calc_arms_trin,
    concept_matches_focus,
    ensure_breadth_reading,
    summarize_breadth_rows,
)
from backend_core.market_review.rules import (
    BREADTH_RATIO,
    format_spread_pp,
    is_index_rebound,
    per_capita_multiple,
    shanghai_pct,
)
from backend_core.market_review.period_picks import (
    apply_period_triggers,
    assemble_period_picks,
)
from backend_core.market_review.period_render import clean_industry_name, render_period_markdown
from backend_core.market_review.picks import (
    _load_zt,
    _norm_code,
    _roles_for_board,
    enrich_picks,
)

logger = logging.getLogger(__name__)

STANCE_START = "启动"
STANCE_WATCH = "观察"
STANCE_HOLLOW = "不确认"
_STARTUP_STANCES = (STANCE_START, STANCE_WATCH, STANCE_HOLLOW)


def _f(v: Any) -> Optional[float]:
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _d(v: Any) -> str:
    if v is None:
        return ""
    if hasattr(v, "isoformat"):
        return v.isoformat()[:10]
    return str(v)[:10]


def _as_dict(v: Any) -> Dict[str, Any]:
    if isinstance(v, dict):
        return v
    if isinstance(v, str) and v.strip():
        try:
            parsed = json.loads(v)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def parse_anchor(raw: Optional[str]) -> date:
    if not raw:
        return date.today()
    s = str(raw).strip().replace("/", "-")
    if len(s) == 8 and s.isdigit():
        s = f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return date.fromisoformat(s[:10])


def period_bounds(kind: str, anchor: date) -> Tuple[date, date, str]:
    """自然周（周一至周日）或自然月。周键用 ISO 周。"""
    if kind == "month":
        start = anchor.replace(day=1)
        if start.month == 12:
            end = date(start.year, 12, 31)
        else:
            end = date(start.year, start.month + 1, 1) - timedelta(days=1)
        return start, end, f"{start.year}-{start.month:02d}"
    monday = anchor - timedelta(days=anchor.weekday())
    sunday = monday + timedelta(days=6)
    iso = monday.isocalendar()
    return monday, sunday, f"{iso.year}-W{iso.week:02d}"


def previous_bounds(kind: str, start: date) -> Tuple[date, date, str]:
    if kind == "month":
        prev_end = start - timedelta(days=1)
        return period_bounds("month", prev_end)
    return period_bounds("week", start - timedelta(days=1))


def weekday_gaps(start: date, end: date, have: Sequence[str]) -> List[str]:
    """区间内没有日复盘的周一至周五。休市日也会列在这里。"""
    known = {_d(x) for x in have}
    out: List[str] = []
    cur = start
    while cur <= end:
        if cur.weekday() < 5 and cur.isoformat() not in known:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def reconstruct_period_pct(first_close: Any, first_pct: Any, last_close: Any) -> Optional[float]:
    """用首日收盘和首日涨跌幅还原期初价，再对末日收盘算区间涨跌（百分数）。"""
    fc = _f(first_close)
    lc = _f(last_close)
    if fc is None or lc is None or fc == 0:
        return None
    fp = _f(first_pct)
    if fp is None:
        return (lc / fc - 1.0) * 100.0
    denom = 1.0 + fp / 100.0
    if denom == 0:
        return None
    prior = fc / denom
    if prior == 0:
        return None
    return (lc / prior - 1.0) * 100.0


def _on_list(row: Dict[str, Any]) -> bool:
    if row.get("today_hit") is True:
        return True
    status = str(row.get("today_status") or "")
    return "上榜" in status and "跌落" not in status


def select_persistent(boards: Sequence[Dict[str, Any]], n_days: int, kind: str) -> List[Dict[str, Any]]:
    """周至少 2 天；复盘日不足 3 天时用末日仍在榜的主线。月至少 5 天或不少于 30%。"""
    if n_days <= 0:
        return []
    horizon = "month" if kind == "month" else "week"
    if horizon == "week" and n_days < 3:
        return [dict(b) for b in boards if b.get("last_day_hit")]
    out = []
    for b in boards:
        hits = int(b.get("hit_days") or 0)
        if horizon == "week":
            if hits >= 2:
                out.append(dict(b))
        elif hits >= 5 or hits / float(n_days) >= 0.3:
            out.append(dict(b))
    return out


def select_persistent_startup(
    rows: Sequence[Dict[str, Any]],
    n_days: int,
    kind: str,
) -> List[Dict[str, Any]]:
    """启动持续改善：周启动≥2 或启动+观察≥3；短周看末日仍为启动/观察。月启动≥3 或启动+观察占比≥30%。"""
    if n_days <= 0:
        return []
    horizon = "month" if kind == "month" else "week"
    if horizon == "week" and n_days < 3:
        return [
            dict(r)
            for r in rows
            if str(r.get("last_stance") or "") in (STANCE_START, STANCE_WATCH)
        ]
    out: List[Dict[str, Any]] = []
    for row in rows:
        start_n = int(row.get("startup_days") or 0)
        watch_n = int(row.get("watch_days") or 0)
        active = start_n + watch_n
        if horizon == "week":
            if start_n >= 2 or active >= 3:
                out.append(dict(row))
        elif start_n >= 3 or active / float(n_days) >= 0.3:
            out.append(dict(row))
    return out


def _stance_bucket(stance: Any) -> Optional[str]:
    s = str(stance or "").strip()
    if s in _STARTUP_STANCES:
        return s
    return None


def _board_startup_kind(item: Dict[str, Any]) -> str:
    kind = str(item.get("board_kind") or item.get("board_type") or "").strip().lower()
    if kind in ("industry", "concept"):
        return kind
    return ""


def _accumulate_startup_entity(
    acc: Dict[str, Dict[str, Any]],
    *,
    key: str,
    day: str,
    last_day: str,
    stance: str,
    name: str,
    signal_label: str = "",
    reason: str = "",
    base: Optional[Dict[str, Any]] = None,
) -> None:
    slot = acc.setdefault(
        key,
        {
            "startup_days": 0,
            "watch_days": 0,
            "hollow_days": 0,
            "days": set(),
            "last_stance": "",
            "last_signal_label": "",
            "last_reason": "",
            **(base or {}),
        },
    )
    if "name" in slot and name:
        slot["name"] = name
    if "board_name" in slot:
        if base and base.get("board_name"):
            slot["board_name"] = base.get("board_name")
        elif name and "code" not in slot:
            slot["board_name"] = name
    # 同一实体同一天只计一次
    if any(str(d).startswith(f"{day}:") for d in slot["days"]):
        return
    slot["days"].add(f"{day}:{stance}")
    if stance == STANCE_START:
        slot["startup_days"] += 1
    elif stance == STANCE_WATCH:
        slot["watch_days"] += 1
    elif stance == STANCE_HOLLOW:
        slot["hollow_days"] += 1
    if day == last_day or not slot.get("last_stance"):
        slot["last_stance"] = stance
        if signal_label:
            slot["last_signal_label"] = signal_label
        if reason:
            slot["last_reason"] = reason


def _finalize_startup_rows(
    acc: Dict[str, Dict[str, Any]],
    *,
    n_days: int,
    kind: str,
    id_fields: Sequence[str],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    rows: List[Dict[str, Any]] = []
    for slot in acc.values():
        item = dict(slot)
        item.pop("days", None)
        item["active_days"] = (
            int(item.get("startup_days") or 0)
            + int(item.get("watch_days") or 0)
            + int(item.get("hollow_days") or 0)
        )
        rows.append(item)
    rows.sort(
        key=lambda r: (
            -int(r.get("startup_days") or 0),
            -int(r.get("watch_days") or 0),
            -int(r.get("active_days") or 0),
            str(r.get("board_name") or r.get("name") or ""),
        )
    )
    persistent = select_persistent_startup(rows, n_days, kind)
    persist_keys = {
        tuple(str(p.get(f) or "") for f in id_fields) for p in persistent
    }
    for row in rows:
        row["persistent"] = tuple(str(row.get(f) or "") for f in id_fields) in persist_keys
    persistent_out = [dict(r) for r in rows if r.get("persistent")]
    return rows, persistent_out


def aggregate_period_board_startup(
    rows: Sequence[Dict[str, Any]],
    *,
    kind: str,
    n_days: int,
) -> Dict[str, Any]:
    """汇总区间内每日板块启动观察（行业/概念）。只读日快照，不重算轮动。"""
    ordered = sorted(rows, key=lambda r: _d(r.get("trade_date")))
    last_day = _d(ordered[-1].get("trade_date")) if ordered else ""
    covered_days = 0
    industry_acc: Dict[str, Dict[str, Any]] = {}
    concept_acc: Dict[str, Dict[str, Any]] = {}
    person_counts = {
        "industry": {"startup": 0, "watch": 0, "hollow": 0},
        "concept": {"startup": 0, "watch": 0, "hollow": 0},
    }

    for row in ordered:
        day = _d(row.get("trade_date"))
        main = _as_dict(row.get("mainline_json"))
        pack = main.get("startup")
        if not isinstance(pack, dict):
            continue
        covered_days += 1
        for item in pack.get("rows") or []:
            if not isinstance(item, dict):
                continue
            stance = _stance_bucket(item.get("stance"))
            if not stance:
                continue
            board_kind = _board_startup_kind(item)
            if board_kind not in ("industry", "concept"):
                continue
            code = str(item.get("board_code") or "").strip()
            if not code:
                continue
            name = str(item.get("board_name") or code).strip() or code
            signal_label = str(item.get("signal_label") or item.get("signal_key") or "").strip()
            acc = industry_acc if board_kind == "industry" else concept_acc
            _accumulate_startup_entity(
                acc,
                key=code,
                day=day,
                last_day=last_day,
                stance=stance,
                name=name,
                signal_label=signal_label,
                base={
                    "board_code": code,
                    "board_name": name,
                    "board_kind": board_kind,
                },
            )
            if stance == STANCE_START:
                person_counts[board_kind]["startup"] += 1
            elif stance == STANCE_WATCH:
                person_counts[board_kind]["watch"] += 1
            else:
                person_counts[board_kind]["hollow"] += 1

    ind_rows, ind_persist = _finalize_startup_rows(
        industry_acc, n_days=n_days, kind=kind, id_fields=("board_code",)
    )
    con_rows, con_persist = _finalize_startup_rows(
        concept_acc, n_days=n_days, kind=kind, id_fields=("board_code",)
    )
    gap_note = ""
    if ordered and covered_days < len(ordered):
        gap_note = (
            f"已有日复盘 {len(ordered)} 天，其中 {covered_days} 天含板块启动观察字段；"
            "缺字段的日期未计入。"
        )
    elif not ordered:
        gap_note = "该区间没有每日复盘。"
    elif covered_days == 0:
        gap_note = "区间内日复盘尚无板块启动观察，请先重算对应日复盘。"

    def _side_summary(label: str, rows_side: List[Dict[str, Any]], persist: List[Dict[str, Any]], counts: Dict[str, int]) -> str:
        return (
            f"{label}：启动人次 {counts['startup']}、观察 {counts['watch']}、不确认 {counts['hollow']}；"
            f"去重 {len(rows_side)} 板，持续改善 {len(persist)}。"
        )

    summary_parts = []
    if covered_days:
        summary_parts.append(
            _side_summary("行业", ind_rows, ind_persist, person_counts["industry"])
        )
        summary_parts.append(
            _side_summary("概念", con_rows, con_persist, person_counts["concept"])
        )
    if gap_note:
        summary_parts.append(gap_note)
    return {
        "covered_days": covered_days,
        "gap_note": gap_note,
        "summary": "".join(summary_parts) if summary_parts else "暂无板块启动观察汇总。",
        "industry": {
            "rows": ind_rows,
            "persistent": ind_persist,
            "totals": person_counts["industry"],
        },
        "concept": {
            "rows": con_rows,
            "persistent": con_persist,
            "totals": person_counts["concept"],
        },
    }


def aggregate_period_stock_startup(
    rows: Sequence[Dict[str, Any]],
    *,
    kind: str,
    n_days: int,
) -> Dict[str, Any]:
    """汇总区间内每日个股启动观察。只读日快照。"""
    ordered = sorted(rows, key=lambda r: _d(r.get("trade_date")))
    last_day = _d(ordered[-1].get("trade_date")) if ordered else ""
    covered_days = 0
    acc: Dict[str, Dict[str, Any]] = {}
    person_counts = {"startup": 0, "watch": 0, "hollow": 0}

    for row in ordered:
        day = _d(row.get("trade_date"))
        main = _as_dict(row.get("mainline_json"))
        pack = main.get("stock_startup")
        if not isinstance(pack, dict):
            continue
        covered_days += 1
        for item in pack.get("rows") or []:
            if not isinstance(item, dict):
                continue
            stance = _stance_bucket(item.get("stance"))
            if not stance:
                continue
            code = str(item.get("code") or "").strip()
            if not code:
                continue
            name = str(item.get("name") or code).strip() or code
            board_name = str(item.get("board_name") or "").strip()
            signal_label = str(
                item.get("board_signal_label")
                or item.get("signal_label")
                or item.get("board_signal")
                or ""
            ).strip()
            reason = str(item.get("reason") or item.get("note") or "").strip()
            _accumulate_startup_entity(
                acc,
                key=code,
                day=day,
                last_day=last_day,
                stance=stance,
                name=name,
                signal_label=signal_label,
                reason=reason,
                base={
                    "code": code,
                    "name": name,
                    "board_name": board_name,
                },
            )
            if stance == STANCE_START:
                person_counts["startup"] += 1
            elif stance == STANCE_WATCH:
                person_counts["watch"] += 1
            else:
                person_counts["hollow"] += 1

    stock_rows, persistent = _finalize_startup_rows(
        acc, n_days=n_days, kind=kind, id_fields=("code",)
    )
    gap_note = ""
    if ordered and covered_days < len(ordered):
        gap_note = (
            f"已有日复盘 {len(ordered)} 天，其中 {covered_days} 天含个股启动观察字段；"
            "缺字段的日期未计入。"
        )
    elif not ordered:
        gap_note = "该区间没有每日复盘。"
    elif covered_days == 0:
        gap_note = "区间内日复盘尚无个股启动观察，请先重算对应日复盘。"

    summary = (
        f"个股：启动人次 {person_counts['startup']}、观察 {person_counts['watch']}、"
        f"不确认 {person_counts['hollow']}；去重 {len(stock_rows)} 只，持续改善 {len(persistent)}。"
    )
    if gap_note:
        summary = summary + gap_note
    elif covered_days == 0:
        summary = gap_note or "暂无个股启动观察汇总。"

    return {
        "covered_days": covered_days,
        "gap_note": gap_note,
        "summary": summary,
        "totals": person_counts,
        "rows": stock_rows,
        "persistent": persistent,
        "disclaimer": "规则合成参考，非投资建议。区间汇总不等于买卖点。",
    }


def startup_period_blurb(startup: Dict[str, Any], stock_startup: Dict[str, Any]) -> str:
    """周/月观点里的一句启动观察结论。"""
    parts: List[str] = []
    if int((startup or {}).get("covered_days") or 0):
        ind = ((startup.get("industry") or {}).get("persistent") or [])[:3]
        con = ((startup.get("concept") or {}).get("persistent") or [])[:3]
        ind_names = [str(x.get("board_name")) for x in ind if x.get("board_name")]
        con_names = [str(x.get("board_name")) for x in con if x.get("board_name")]
        if ind_names or con_names:
            chunk = []
            if ind_names:
                chunk.append("行业持续改善：" + "、".join(ind_names))
            if con_names:
                chunk.append("概念持续改善：" + "、".join(con_names))
            parts.append("；".join(chunk) + "。")
        elif startup.get("summary"):
            parts.append(str(startup.get("summary")))
    if int((stock_startup or {}).get("covered_days") or 0):
        names = [
            str(x.get("name") or x.get("code"))
            for x in (stock_startup.get("persistent") or [])[:3]
            if x.get("name") or x.get("code")
        ]
        totals = stock_startup.get("totals") or {}
        if names:
            parts.append(
                f"个股持续改善：{'、'.join(names)}（区间启动人次 {int(totals.get('startup') or 0)}）。"
            )
        else:
            parts.append(
                f"个股启动人次 {int(totals.get('startup') or 0)}、观察 {int(totals.get('watch') or 0)}。"
            )
    return "".join(parts)


def _avg(values: Sequence[Any]) -> Optional[float]:
    nums = [float(v) for v in values if _f(v) is not None]
    if not nums:
        return None
    return sum(nums) / len(nums)


_BREADTH_LABEL = {"broad_up": "普涨", "broad_down": "普跌", "mixed": "分歧"}


def _breadth_of_row(row: Dict[str, Any]) -> Dict[str, Any]:
    env = _as_dict(_as_dict(row.get("rules_json")).get("market_env"))
    breadth = env.get("breadth")
    return breadth if isinstance(breadth, dict) else {}


def _breadth_tag(up: Any, down: Any) -> str:
    """与日复盘同一门槛：上涨家数不少于下跌的 1.5 倍为普涨，反之为普跌。"""
    try:
        u = None if up is None else int(up)
        d = None if down is None else int(down)
    except (TypeError, ValueError):
        return "unknown"
    if u is None or d is None:
        return "unknown"
    if u > d and u >= d * BREADTH_RATIO:
        return "broad_up"
    if d > u and d >= u * BREADTH_RATIO:
        return "broad_down"
    return "mixed"


def _row_market_env(row: Dict[str, Any]) -> Dict[str, Any]:
    return _as_dict(_as_dict(row.get("rules_json")).get("market_env"))


def _row_index_rebound(row: Dict[str, Any]) -> bool:
    breadth = _breadth_of_row(row)
    flag = breadth.get("index_rebound")
    if flag is True or flag is False:
        return bool(flag)
    sh = _f(breadth.get("sh_pct"))
    if sh is None:
        sh = shanghai_pct(_row_market_env(row).get("indexes"))
    return is_index_rebound(breadth, sh)


def _pct_text(ratio: Any) -> str:
    n = _f(ratio)
    if n is None:
        return "—"
    return f"{round(n * 100, 1)}%"


def breadth_blurb(breadth: Dict[str, Any]) -> str:
    """周/月观点里的一句宽广度、额价差与阿姆士结论。"""
    if not breadth or not int(breadth.get("covered_days") or 0):
        return ""
    trin = breadth.get("avg_trin")
    trin_txt = "—" if trin is None else f"{float(trin):.2f}"
    mult = per_capita_multiple(trin)
    mult_txt = f"，上涨股人均成交额约为下跌股的 {mult} 倍" if mult is not None else ""
    parts = [
        (
            f"宽广度日均上涨占比 {_pct_text(breadth.get('avg_up_ratio'))}，"
            f"普涨 {int(breadth.get('broad_up_days') or 0)} 天、"
            f"分歧 {int(breadth.get('mixed_days') or 0)} 天、"
            f"普跌 {int(breadth.get('broad_down_days') or 0)} 天。"
        ),
        (
            f"日均涨额占比 {_pct_text(breadth.get('avg_up_amount_ratio'))}，"
            f"日均额价差 {format_spread_pp(breadth.get('avg_amount_spread'))} 个百分点，"
            f"指数型反弹 {int(breadth.get('index_rebound_days') or 0)} 天。"
        ),
        (
            f"阿姆士日均 TRIN {trin_txt}{mult_txt}，"
            f"小于1共 {int(breadth.get('trin_lt1_days') or 0)} 天，"
            f"大于1共 {int(breadth.get('trin_gt1_days') or 0)} 天。"
        ),
    ]
    if breadth.get("period_trin") is not None:
        parts.append(f"区间合成 TRIN {float(breadth['period_trin']):.2f}。")
    return "".join(parts)


def summarize_period_breadth(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """汇总区间内每日宽广度与阿姆士。只读日快照里的 breadth，不访问行情库。"""
    series: List[Dict[str, Any]] = []
    for row in rows:
        breadth = _breadth_of_row(row)
        day = _d(row.get("trade_date"))
        if not day:
            continue
        if (
            breadth.get("up_count") is None
            and breadth.get("up_ratio") is None
            and breadth.get("trin") is None
        ):
            continue
        tag = _breadth_tag(breadth.get("up_count"), breadth.get("down_count"))
        series.append(
            {
                "trade_date": day,
                "up_count": breadth.get("up_count"),
                "down_count": breadth.get("down_count"),
                "flat_count": breadth.get("flat_count"),
                "limit_down_count": breadth.get("limit_down_count"),
                "up_amount": breadth.get("up_amount"),
                "down_amount": breadth.get("down_amount"),
                "up_ratio": breadth.get("up_ratio"),
                "up_amount_ratio": breadth.get("up_amount_ratio"),
                "amount_spread": breadth.get("amount_spread"),
                "trin": breadth.get("trin"),
                "trin_basis": breadth.get("trin_basis") or "amount",
                "index_rebound": _row_index_rebound(row),
                "breadth_tag": tag,
                "breadth_label": _BREADTH_LABEL.get(tag, "—"),
            }
        )

    ratios = [p.get("up_ratio") for p in series]
    amount_ratios = [p.get("up_amount_ratio") for p in series]
    spreads = [p.get("amount_spread") for p in series]
    trins = [p.get("trin") for p in series if _f(p.get("trin")) is not None]
    limit_downs = [p.get("limit_down_count") for p in series]
    sum_up = sum_down = 0
    sum_up_amt = sum_down_amt = 0.0
    amount_days = 0
    for point in series:
        up_n = _f(point.get("up_count"))
        down_n = _f(point.get("down_count"))
        up_amt = _f(point.get("up_amount"))
        down_amt = _f(point.get("down_amount"))
        if up_n is None or down_n is None or up_amt is None or down_amt is None:
            continue
        if up_n <= 0 or down_n <= 0 or up_amt <= 0 or down_amt <= 0:
            continue
        sum_up += int(up_n)
        sum_down += int(down_n)
        sum_up_amt += up_amt
        sum_down_amt += down_amt
        amount_days += 1
    period_trin = calc_arms_trin(sum_up, sum_down, sum_up_amt, sum_down_amt) if amount_days else None
    avg_ratio = _avg(ratios)
    avg_amount_ratio = _avg(amount_ratios)
    avg_spread = _avg(spreads)
    avg_trin = _avg(trins)
    avg_ld = _avg(limit_downs)
    trin_nums = [float(t) for t in trins]

    def _side(pred) -> int:
        return sum(1 for t in trin_nums if pred(t))

    def _tags(tag: str) -> int:
        return sum(1 for p in series if p.get("breadth_tag") == tag)

    for point in series:
        point.pop("up_amount", None)
        point.pop("down_amount", None)
    first = series[0] if series else {}
    last = series[-1] if series else {}
    covered = len(series)
    reviewed = len([r for r in rows if _d(r.get("trade_date"))])
    gap_note = ""
    if reviewed and covered < reviewed:
        gap_note = f"已有日复盘 {reviewed} 天，其中 {covered} 天有宽广度 / 阿姆士。"
    return {
        "series": series,
        "covered_days": covered,
        "avg_up_ratio": None if avg_ratio is None else round(avg_ratio, 4),
        "avg_up_amount_ratio": None if avg_amount_ratio is None else round(avg_amount_ratio, 4),
        "avg_amount_spread": None if avg_spread is None else round(avg_spread, 4),
        "index_rebound_days": sum(1 for p in series if p.get("index_rebound")),
        "avg_trin": None if avg_trin is None else round(avg_trin, 4),
        "avg_limit_down": None if avg_ld is None else round(avg_ld, 1),
        "period_trin": period_trin,
        "period_trin_days": amount_days,
        "trin_lt1_days": _side(lambda t: t < 1),
        "trin_gt1_days": _side(lambda t: t > 1),
        "trin_eq1_days": _side(lambda t: t == 1),
        "broad_up_days": _tags("broad_up"),
        "broad_down_days": _tags("broad_down"),
        "mixed_days": _tags("mixed"),
        "start": {
            "trade_date": first.get("trade_date"),
            "up_ratio": first.get("up_ratio"),
            "trin": first.get("trin"),
        }
        if first
        else {},
        "end": {
            "trade_date": last.get("trade_date"),
            "up_ratio": last.get("up_ratio"),
            "trin": last.get("trin"),
        }
        if last
        else {},
        "trin_basis": "amount",
        "gap_note": gap_note,
    }


def fill_missing_breadth(db: Session, rows: List[Dict[str, Any]]) -> None:
    """日快照缺 TRIN 或上涨占比时，按当日行情在内存里补齐，不回写日复盘。"""
    missing: List[str] = []
    for row in rows:
        breadth = _breadth_of_row(row)
        day = _d(row.get("trade_date"))
        if not day:
            continue
        if (
            breadth.get("trin") is None
            or breadth.get("up_ratio") is None
            or "up_amount_ratio" not in breadth
        ):
            missing.append(day)
    by_date: Dict[str, List[Any]] = {day: [] for day in missing}
    if missing:
        try:
            fetched = db.execute(
                text(
                    """
                    SELECT date, code, name, change_percent, amount
                    FROM historical_quotes
                    WHERE date = ANY(:dates) AND change_percent IS NOT NULL
                    """
                ),
                {"dates": missing},
            ).fetchall()
            for item in fetched:
                key = str(item[0])[:10]
                if key in by_date:
                    by_date[key].append((item[1], item[2], item[3], item[4]))
        except Exception:
            logger.exception("周期宽广度补齐失败")
            db.rollback()
            by_date = {}
    for row in rows:
        day = _d(row.get("trade_date"))
        if day not in by_date:
            continue
        computed = summarize_breadth_rows(by_date.get(day) or [])
        if not computed:
            continue
        rules = _as_dict(row.get("rules_json"))
        env = _as_dict(rules.get("market_env"))
        old = env.get("breadth") if isinstance(env.get("breadth"), dict) else {}
        env["breadth"] = {**old, **computed}
        rules["market_env"] = env
        row["rules_json"] = rules
    for row in rows:
        day = _d(row.get("trade_date"))
        if not day:
            continue
        rules = _as_dict(row.get("rules_json"))
        env = _as_dict(rules.get("market_env"))
        breadth = env.get("breadth")
        if not isinstance(breadth, dict) or not breadth:
            continue
        try:
            ensure_breadth_reading(db, day, env)
        except Exception:
            logger.exception("周期指数型反弹补齐失败 %s", day)
            db.rollback()
            continue
        rules["market_env"] = env
        row["rules_json"] = rules


def aggregate_daily_rows(
    rows: Sequence[Dict[str, Any]],
    *,
    kind: str,
    start: date,
    end: date,
    period_key: str,
    prev_rows: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """只读已规范化的日快照，汇总区间正文。不含个股名单。"""
    ordered = sorted(rows, key=lambda r: _d(r.get("trade_date")))
    days = [_d(r.get("trade_date")) for r in ordered if _d(r.get("trade_date"))]
    first = ordered[0] if ordered else {}
    last = ordered[-1] if ordered else {}
    prev_ordered = sorted(prev_rows or [], key=lambda r: _d(r.get("trade_date")))

    indexes = _index_period(ordered)
    vol_vals = [r.get("vol_trillion") for r in ordered]
    prev_vol_vals = [r.get("vol_trillion") for r in prev_ordered]
    path = []
    for r in ordered:
        rules = _as_dict(r.get("rules_json"))
        tape = rules.get("tape") or {}
        path.append(
            {
                "trade_date": _d(r.get("trade_date")),
                "height": r.get("height"),
                "cb_count": r.get("cb_count"),
                "season": r.get("season"),
                "vol_trillion": r.get("vol_trillion"),
                "tape_label": tape.get("label") or "",
            }
        )
    seasons = [str(r.get("season")) for r in ordered if r.get("season")]
    switches = sum(1 for a, b in zip(seasons, seasons[1:]) if a != b)
    boards = _mainline_counts(ordered)
    persistent = select_persistent(boards, len(ordered), kind)
    persistent_codes = {str(b.get("board_code") or "") for b in persistent}
    for b in boards:
        b["persistent"] = str(b.get("board_code") or "") in persistent_codes

    last_main = _as_dict(last.get("mainline_json"))
    last_rules = _as_dict(last.get("rules_json"))
    gates = _gate_days(ordered)
    delta = {
        "height": _pair(first.get("height"), last.get("height")),
        "cb_count": _pair(first.get("cb_count"), last.get("cb_count")),
        "vol_trillion": _pair(first.get("vol_trillion"), last.get("vol_trillion")),
        "lo_value": _pair(first.get("lo_value"), last.get("lo_value")),
        "hi_value": _pair(first.get("hi_value"), last.get("hi_value")),
        "sp_value": _pair(first.get("sp_value"), last.get("sp_value")),
    }
    curve = {
        "lo": {
            **_pair(first.get("lo_value"), last.get("lo_value")),
            "end_percentile": last.get("lo_percentile"),
        },
        "hi": {
            **_pair(first.get("hi_value"), last.get("hi_value")),
            "end_percentile": last.get("hi_percentile"),
        },
        "sp": {
            **_pair(first.get("sp_value"), last.get("sp_value")),
            "end_percentile": last.get("sp_percentile"),
        },
    }
    gaps = weekday_gaps(start, end, days)
    note = ""
    if not ordered:
        note = "该区间没有每日复盘，请先完成日复盘。"
    elif gaps:
        note = "以下周一至周五没有日复盘（含可能休市）：" + "、".join(gaps)
    breadth = summarize_period_breadth(ordered)
    n_days = len(ordered)
    startup = aggregate_period_board_startup(ordered, kind=kind, n_days=n_days)
    stock_startup = aggregate_period_stock_startup(ordered, kind=kind, n_days=n_days)
    from backend_core.market_review.fear_greed import summarize_period_fgi
    from backend_core.market_review.sector_crowding import summarize_period_crowding

    fgi = summarize_period_fgi(ordered)
    crowding = summarize_period_crowding(ordered)

    return {
        "period_type": "month" if kind == "month" else "week",
        "period_key": period_key,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "trade_days": days,
        "day_count": len(days),
        "missing_weekdays": gaps,
        "note": note,
        "indexes": indexes,
        "vol_avg": None if _avg(vol_vals) is None else round(_avg(vol_vals), 2),
        "prev_vol_avg": None if _avg(prev_vol_vals) is None else round(_avg(prev_vol_vals), 2),
        "path": path,
        "delta": delta,
        "gates": gates,
        "mainlines": boards,
        "persistent_mainlines": persistent,
        "industry_confirm": last_main.get("industry_confirm") or {},
        "startup": startup,
        "stock_startup": stock_startup,
        "seasons": seasons,
        "season_switches": switches,
        "end_season": last.get("season") or "",
        "curve": curve,
        "end_tape": (last_rules.get("tape") or {}),
        "end_gates": _as_dict(last.get("hard_gates")),
        "end_sector": (last_main.get("sector") or {}),
        "breadth": breadth,
        "fgi": fgi,
        "crowding": crowding,
    }


def _pair(a: Any, b: Any) -> Dict[str, Any]:
    return {"from": a, "to": b}


def _index_period(rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_name: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        env = (_as_dict(row.get("rules_json")).get("market_env") or {})
        for idx in env.get("indexes") or []:
            name = str(idx.get("name") or idx.get("ts_code") or "").strip()
            if not name:
                continue
            slot = by_name.setdefault(name, {"name": name, "first": None, "last": None})
            if slot["first"] is None:
                slot["first"] = idx
            slot["last"] = idx
    out = []
    for slot in by_name.values():
        first, last = slot["first"] or {}, slot["last"] or {}
        pct = reconstruct_period_pct(first.get("close"), first.get("pct_chg"), last.get("close"))
        out.append(
            {
                "name": slot["name"],
                "start_close": first.get("close"),
                "end_close": last.get("close"),
                "period_pct": None if pct is None else round(pct, 2),
            }
        )
    return out


def _mainline_counts(rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    acc: Dict[str, Dict[str, Any]] = {}
    last_day = _d(rows[-1].get("trade_date")) if rows else ""
    for row in rows:
        day = _d(row.get("trade_date"))
        main = _as_dict(row.get("mainline_json"))
        for item in main.get("rows") or []:
            code = str(item.get("board_code") or "").strip()
            if not code:
                continue
            slot = acc.setdefault(
                code,
                {
                    "board_code": code,
                    "board_name": item.get("board_name") or code,
                    "hit_days": 0,
                    "days": set(),
                    "last_day_hit": False,
                    "tier_label": "",
                    "echelon": "",
                },
            )
            if item.get("board_name"):
                slot["board_name"] = item.get("board_name")
            if day == last_day:
                slot["tier_label"] = item.get("tier_label") or slot["tier_label"]
                slot["echelon"] = item.get("echelon") or slot["echelon"]
            if _on_list(item) and day not in slot["days"]:
                slot["days"].add(day)
                slot["hit_days"] += 1
                if day == last_day:
                    slot["last_day_hit"] = True
    out = []
    for slot in acc.values():
        slot = dict(slot)
        slot.pop("days", None)
        out.append(slot)
    out.sort(key=lambda r: (-int(r.get("hit_days") or 0), str(r.get("board_name") or "")))
    return out


def _gate_days(rows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    acc: Dict[Any, Dict[str, Any]] = {}
    total_days = 0
    for row in rows:
        gates = _as_dict(row.get("hard_gates"))
        items = gates.get("items") or []
        if not items:
            continue
        total_days += 1
        for it in items:
            gid = it.get("id")
            slot = acc.setdefault(
                gid,
                {
                    "id": gid,
                    "name": it.get("name") or "",
                    "standard": it.get("standard") or "",
                    "passed_days": 0,
                    "total_days": 0,
                },
            )
            slot["name"] = it.get("name") or slot["name"]
            slot["standard"] = it.get("standard") or slot["standard"]
            slot["total_days"] = total_days
            if it.get("passed"):
                slot["passed_days"] += 1
    for slot in acc.values():
        slot["total_days"] = total_days
    return [acc[k] for k in sorted(acc, key=lambda x: (x is None, str(x)))]


def draft_period_text(snap: Dict[str, Any]) -> Tuple[str, str]:
    kind = "本月" if snap.get("period_type") == "month" else "本周"
    nxt = "下月" if snap.get("period_type") == "month" else "下周"
    parts = [f"{kind}复盘区间 {snap.get('start_date')} 至 {snap.get('end_date')}，已有日复盘 {snap.get('day_count') or 0} 天。"]
    vols = []
    if snap.get("vol_avg") is not None:
        vols.append(f"日均成交 {snap.get('vol_avg')} 万亿")
    if snap.get("prev_vol_avg") is not None:
        vols.append(f"上一期日均 {snap.get('prev_vol_avg')} 万亿")
    if vols:
        parts.append("，".join(vols) + "。")
    sh = next((x for x in (snap.get("indexes") or []) if "上证" in str(x.get("name"))), None)
    if sh and sh.get("period_pct") is not None:
        parts.append(f"上证指数区间涨跌 {sh.get('period_pct')}%。")
    if snap.get("seasons"):
        parts.append(
            f"情绪路径 {' → '.join(snap.get('seasons') or [])}，切换 {snap.get('season_switches') or 0} 次，期末 {snap.get('end_season') or '—'}。"
        )
    blurb = breadth_blurb(snap.get("breadth") or {})
    if blurb:
        parts.append(blurb)
    from backend_core.market_review.fear_greed import fgi_blurb
    from backend_core.market_review.sector_crowding import crowding_blurb

    fgi_txt = fgi_blurb(snap.get("fgi") or {})
    if fgi_txt:
        parts.append(fgi_txt)
    crowd_txt = crowding_blurb(snap.get("crowding") or {})
    if crowd_txt:
        parts.append(crowd_txt)
    names = [str(b.get("board_name")) for b in (snap.get("persistent_mainlines") or [])[:3] if b.get("board_name")]
    if names:
        parts.append("持续主线：" + "、".join(names) + "。")
    else:
        parts.append("区间内没有达到持续天数的概念主线。")
    startup_blurb = startup_period_blurb(
        snap.get("startup") or {},
        snap.get("stock_startup") or {},
    )
    if startup_blurb:
        parts.append(startup_blurb)
    viewpoint = "".join(parts)

    picks = snap.get("picks") or {}
    if picks.get("mode") == "retreat":
        advice = f"期末缩量或没有主线，{nxt}只做回避，不新开跟踪。规则合成参考，非投资建议。"
    elif picks.get("mode") == "empty":
        advice = f"主线成分不足，{nxt}不新开名单。规则合成参考，非投资建议。"
    else:
        advice = f"{nxt}不追高开，回踩再看结构是否守住。规则合成参考，非投资建议。"
    if snap.get("note"):
        advice = snap["note"] + advice
    return viewpoint, advice


def _load_rows(db: Session, start: date, end: date) -> List[Dict[str, Any]]:
    rows = db.execute(
        text(
            """
            SELECT trade_date, vol_trillion, cb_count, height, lo_value, hi_value, sp_value,
                   lo_percentile, hi_percentile, sp_percentile, season,
                   hard_gates, rules_json, mainline_json
            FROM market_daily_review
            WHERE trade_date >= :s AND trade_date <= :e
            ORDER BY trade_date
            """
        ),
        {"s": start.isoformat(), "e": end.isoformat()},
    ).mappings().all()
    out = []
    for row in rows:
        item = dict(row)
        item["trade_date"] = _d(item.get("trade_date"))
        for k in ("hard_gates", "rules_json", "mainline_json"):
            item[k] = _as_dict(item.get(k))
        out.append(item)
    return out


def _concept_members(db: Session, board_codes: Sequence[str]) -> Dict[str, set]:
    clean = [str(c).strip() for c in board_codes if str(c or "").strip()]
    if not clean:
        return {}
    try:
        rows = db.execute(
            text(
                """
                SELECT board_code, stock_code
                FROM concept_board_constituents
                WHERE board_code = ANY(:codes)
                """
            ),
            {"codes": clean},
        ).fetchall()
    except Exception:
        logger.exception("概念成分查询失败")
        db.rollback()
        return {}
    out: Dict[str, set] = {}
    for board, stock in rows:
        code = _norm_code(stock)
        if not code:
            continue
        out.setdefault(str(board), set()).add(code)
    return out


def _load_industries(db: Session, codes: Sequence[str]) -> Dict[str, str]:
    """所属行业以同花顺行业板块为准，不用 stock_basic_info.industry。"""
    clean = [c for c in {_norm_code(x) for x in codes} if c]
    if not clean:
        return {}
    try:
        from backend_core.recommend.env import map_stocks_to_ths_industry

        mapped = map_stocks_to_ths_industry(db, clean)
    except Exception:
        logger.exception("同花顺行业查询失败")
        db.rollback()
        return {}
    out: Dict[str, str] = {}
    for code, info in (mapped or {}).items():
        if not isinstance(info, dict):
            continue
        if str(info.get("board_code_source") or "") != "tonghuashun":
            continue
        name = clean_industry_name(info.get("industry") or info.get("board_name"))
        key = _norm_code(code)
        if key and name:
            out[key] = name
    return out


def _load_range_stats(db: Session, start: str, end: str, codes: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    clean = [c for c in {_norm_code(x) for x in codes} if c]
    if not clean:
        return {}
    try:
        rows = db.execute(
            text(
                """
                SELECT code, name, high, low, close, change_percent, date
                FROM historical_quotes
                WHERE date >= :s AND date <= :e AND code = ANY(:codes)
                """
            ),
            {"s": start, "e": end, "codes": clean},
        ).fetchall()
    except Exception:
        logger.exception("区间行情查询失败")
        db.rollback()
        return {}
    bucket: Dict[str, List[tuple]] = {}
    for code, name, high, low, close, chg, dt in rows:
        key = _norm_code(code)
        bucket.setdefault(key, []).append((_d(dt), name, _f(high), _f(low), _f(close), _f(chg)))
    out: Dict[str, Dict[str, Any]] = {}
    for code, bars in bucket.items():
        bars.sort(key=lambda x: x[0])
        first = bars[0]
        last = bars[-1]
        highs = [b[2] for b in bars if b[2] is not None]
        lows = [b[3] for b in bars if b[3] is not None]
        period_high = max(highs) if highs else None
        period_low = min(lows) if lows else None
        mid = None
        if period_high is not None and period_low is not None:
            mid = (period_high + period_low) / 2.0
        pct = reconstruct_period_pct(first[4], first[5], last[4])
        out[code] = {
            "name": last[1] or first[1] or code,
            "period_pct": None if pct is None else round(pct, 2),
            "last_close": last[4],
            "last_change": last[5],
            "period_high": period_high,
            "period_low": period_low,
            "mid": mid,
        }
    return out


def _daily_track_counts(rows: Sequence[Dict[str, Any]]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for row in rows:
        picks = (_as_dict(row.get("rules_json")).get("picks") or {})
        for item in picks.get("track") or []:
            code = _norm_code(item.get("code"))
            if not code:
                continue
            counts[code] = counts.get(code, 0) + 1
    return counts


def _faded_names(rows: Sequence[Dict[str, Any]], stats: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not rows:
        return []
    half = max(1, len(rows) // 2)
    early = rows[:half]
    seen = set()
    out = []
    for row in early:
        picks = (_as_dict(row.get("rules_json")).get("picks") or {})
        for item in picks.get("no_chase") or []:
            code = _norm_code(item.get("code"))
            if not code or code in seen:
                continue
            st = stats.get(code) or {}
            pct = _f(st.get("period_pct"))
            last_chg = _f(st.get("last_change"))
            if (pct is not None and pct < 0) or (last_chg is not None and last_chg < 0):
                seen.add(code)
                out.append(
                    {
                        "code": code,
                        "name": item.get("name") or st.get("name") or code,
                        "reason": "由强转弱",
                    }
                )
    return out


def _last_avoid(last: Dict[str, Any]) -> List[Dict[str, Any]]:
    picks = (_as_dict(last.get("rules_json")).get("picks") or {})
    out = []
    for item in picks.get("avoid") or []:
        code = _norm_code(item.get("code"))
        if not code:
            continue
        out.append(
            {
                "code": code,
                "name": item.get("name") or code,
                "reason": item.get("reason") or "回避",
                "industry": item.get("industry") or "",
            }
        )
    return out


def _sideline_candidates(
    db: Session,
    last: Dict[str, Any],
    persistent: Sequence[Dict[str, Any]],
    stats: Dict[str, Dict[str, Any]],
    blocked: set,
) -> List[Dict[str, Any]]:
    sector = (_as_dict(last.get("mainline_json")).get("sector") or {})
    focus = [str(b.get("board_name") or "") for b in persistent]
    boards = []
    for row in sector.get("sidelines") or []:
        if _f(row.get("net_inflow")) is None or float(row["net_inflow"]) <= 0:
            continue
        if concept_matches_focus(row.get("board_name"), focus):
            continue
        boards.append(row)
    boards.sort(key=lambda r: -float(r.get("net_inflow") or 0))
    found: List[Dict[str, Any]] = []
    end = _d(last.get("trade_date"))
    for board in boards[:3]:
        code = str(board.get("board_code") or "").strip()
        if not code or not end:
            continue
        try:
            rows = db.execute(
                text(
                    """
                    SELECT h.code, h.name, h.change_percent
                    FROM industry_board_constituents c
                    JOIN historical_quotes h ON h.code = c.stock_code AND h.date = :d
                    WHERE c.board_code = :bc AND h.change_percent > 0
                    ORDER BY h.change_percent DESC
                    LIMIT 30
                    """
                ),
                {"d": end, "bc": code},
            ).fetchall()
        except Exception:
            logger.exception("支线成分查询失败")
            db.rollback()
            continue
        for stock, name, chg in rows:
            key = _norm_code(stock)
            if not key or key in blocked:
                continue
            st = stats.get(key) or {}
            found.append(
                {
                    "code": key,
                    "name": name or st.get("name") or key,
                    "industry": board.get("board_name") or "",
                    "change_percent": _f(chg),
                    "period_pct": st.get("period_pct"),
                }
            )
    return found


def _period_startup_concept_boards(summary: Dict[str, Any]) -> List[Dict[str, Any]]:
    """区间概念启动：持续改善优先，其次启动+观察天数≥2。"""
    startup_pack = summary.get("startup") if isinstance(summary.get("startup"), dict) else {}
    side = startup_pack.get("concept") if isinstance(startup_pack.get("concept"), dict) else {}
    seen: Set[str] = set()
    out: List[Dict[str, Any]] = []
    for row in list(side.get("persistent") or []) + list(side.get("rows") or []):
        if not isinstance(row, dict):
            continue
        bcode = str(row.get("board_code") or "").strip()
        if not bcode or bcode in seen:
            continue
        start_n = int(row.get("startup_days") or 0)
        watch_n = int(row.get("watch_days") or 0)
        if not row.get("persistent") and start_n + watch_n < 2:
            continue
        seen.add(bcode)
        out.append(dict(row))
    return out


def build_period_picks(db: Session, rows: Sequence[Dict[str, Any]], summary: Dict[str, Any]) -> Dict[str, Any]:
    kind = summary.get("period_type") or "week"
    persistent = summary.get("persistent_mainlines") or []
    startup_boards = _period_startup_concept_boards(summary)
    if not rows or (not persistent and not startup_boards):
        return assemble_period_picks(
            kind=kind,
            constituents={},
            stats={},
            zt_rows=[],
            roles={},
            daily_track_counts={},
            season=summary.get("end_season"),
            gates_passed=int((summary.get("end_gates") or {}).get("passed") or 0),
            gates_total=int((summary.get("end_gates") or {}).get("total") or 0),
            tape_label=(summary.get("end_tape") or {}).get("label"),
            tape_volume=(summary.get("end_tape") or {}).get("volume"),
            has_main=bool(persistent or startup_boards),
            sideline_rows=[],
            faded=[],
            last_avoid=[],
        )
    persistent_codes = {str(b.get("board_code") or "").strip() for b in persistent if b.get("board_code")}
    hit_by_code = {
        str(b.get("board_code")): int(b.get("hit_days") or 0)
        for b in persistent
        if b.get("board_code")
    }
    for row in startup_boards:
        bcode = str(row.get("board_code") or "").strip()
        if not bcode or bcode in hit_by_code:
            continue
        hit_by_code[bcode] = max(int(row.get("startup_days") or 0) + int(row.get("watch_days") or 0), 1)

    members = _concept_members(db, list(hit_by_code))
    ordered_boards = sorted(
        list(persistent) + [b for b in startup_boards if str(b.get("board_code") or "") not in persistent_codes],
        key=lambda b: -int(b.get("hit_days") or b.get("startup_days") or 0),
    )
    constituents: Dict[str, Dict[str, Any]] = {}
    for board in ordered_boards:
        bcode = str(board.get("board_code") or "").strip()
        is_startup_board = bcode not in persistent_codes
        for stock in members.get(bcode) or set():
            slot = constituents.setdefault(
                stock,
                {
                    "name": stock,
                    "industry": "",
                    "overlap_days": 0,
                    "concept": "",
                    "startup_concept": False,
                },
            )
            hits = hit_by_code.get(bcode, 0)
            if hits >= int(slot.get("overlap_days") or 0):
                slot["overlap_days"] = hits
                slot["concept"] = board.get("board_name") or bcode
            if is_startup_board:
                slot["startup_concept"] = True
    industries = _load_industries(db, list(constituents))
    for code, meta in constituents.items():
        meta["industry"] = industries.get(code) or ""

    start = summary.get("start_date") or ""
    end = summary.get("end_date") or ""
    stats = _load_range_stats(db, start, end, list(constituents))
    for code, st in stats.items():
        if code in constituents and st.get("name"):
            constituents[code]["name"] = st["name"]

    last = rows[-1]
    end_day = _d(last.get("trade_date"))
    zt_rows = _load_zt(db, end_day) if end_day else []
    sector = summary.get("end_sector") or {}
    main = sector.get("main") or {}
    roles = _roles_for_board(db, str(main.get("board_code") or "")) if main.get("board_code") else {}
    gates = summary.get("end_gates") or {}
    tape = summary.get("end_tape") or {}
    picks = assemble_period_picks(
        kind=kind,
        constituents=constituents,
        stats=stats,
        zt_rows=zt_rows,
        roles=roles,
        daily_track_counts=_daily_track_counts(rows),
        season=summary.get("end_season"),
        gates_passed=int(gates.get("passed") or 0),
        gates_total=int(gates.get("total") or 0),
        tape_label=tape.get("label"),
        tape_volume=tape.get("volume"),
        has_main=True,
        sideline_rows=[],
        faded=_faded_names(rows, stats),
        last_avoid=_last_avoid(last),
    )
    focus_names = []
    for b in list(persistent)[:4]:
        if b.get("board_name"):
            focus_names.append(str(b.get("board_name")))
    for b in startup_boards[:3]:
        name = str(b.get("board_name") or "")
        if name and name not in focus_names:
            focus_names.append(name)
    if focus_names and isinstance(picks, dict):
        prefix = "概念焦点：" + "、".join(focus_names) + "（含持续主线与启动改善）。"
        picks["note"] = prefix + (picks.get("note") or "")
        picks["concept_focus"] = focus_names
    if picks.get("mode") == "plan":
        side_codes = []
        # 先用末日涨幅挑候选，区间涨跌再补
        preview = _sideline_candidates(db, last, persistent, stats, set())
        side_codes = [r["code"] for r in preview]
        extra = _load_range_stats(db, start, end, side_codes)
        for row in preview:
            st = extra.get(row["code"]) or {}
            if st.get("period_pct") is not None:
                row["period_pct"] = st["period_pct"]
            if st.get("name"):
                row["name"] = st["name"]
        picks = assemble_period_picks(
            kind=kind,
            constituents=constituents,
            stats=stats,
            zt_rows=zt_rows,
            roles=roles,
            daily_track_counts=_daily_track_counts(rows),
            season=summary.get("end_season"),
            gates_passed=int(gates.get("passed") or 0),
            gates_total=int(gates.get("total") or 0),
            tape_label=tape.get("label"),
            tape_volume=tape.get("volume"),
            has_main=True,
            sideline_rows=preview,
            faded=_faded_names(rows, stats),
            last_avoid=_last_avoid(last),
        )
        try:
            picks = enrich_picks(db, end_day, picks)
        except Exception:
            logger.exception("周期名单指标补全失败")
            db.rollback()
        picks = apply_period_triggers(picks, kind)
    return picks


def build_period_snapshot(
    db: Session,
    kind: str,
    anchor: str,
    *,
    keep_overrides: bool = True,
) -> Dict[str, Any]:
    horizon = "month" if str(kind) == "month" else "week"
    day = parse_anchor(anchor)
    start, end, key = period_bounds(horizon, day)
    prev_start, prev_end, _prev_key = previous_bounds(horizon, start)
    rows = _load_rows(db, start, end)
    fill_missing_breadth(db, rows)
    prev_rows = _load_rows(db, prev_start, prev_end)
    summary = aggregate_daily_rows(
        rows,
        kind=horizon,
        start=start,
        end=end,
        period_key=key,
        prev_rows=prev_rows,
    )
    summary["anchor_date"] = day.isoformat()
    try:
        summary["picks"] = build_period_picks(db, rows, summary)
    except Exception:
        logger.exception("周期个股名单失败")
        db.rollback()
        summary["picks"] = {
            "disclaimer": "规则合成参考，非投资建议。",
            "note": "名单生成失败",
            "mode": "empty",
            "no_chase": [],
            "track": [],
            "sideline": [],
            "avoid": [],
        }
    viewpoint, advice = draft_period_text(summary)
    existing = db.execute(
        text(
            """
            SELECT viewpoint_md, advice_md, viewpoint_override, advice_override
            FROM market_period_review
            WHERE period_type = :t AND period_key = :k
            """
        ),
        {"t": horizon, "k": key},
    ).mappings().first()
    vp_override = bool(existing and existing.get("viewpoint_override"))
    ad_override = bool(existing and existing.get("advice_override"))
    if keep_overrides and vp_override and existing.get("viewpoint_md"):
        viewpoint = existing["viewpoint_md"]
    if keep_overrides and ad_override and existing.get("advice_md"):
        advice = existing["advice_md"]
    summary["viewpoint_md"] = viewpoint
    summary["advice_md"] = advice
    summary["viewpoint_override"] = vp_override
    summary["advice_override"] = ad_override
    _save_period(db, summary)
    summary["markdown"] = render_period_markdown(summary)
    return summary


def _save_period(db: Session, snap: Dict[str, Any]) -> None:
    payload = dict(snap)
    payload.pop("markdown", None)
    db.execute(
        text(
            """
            INSERT INTO market_period_review (
                period_type, period_key, start_date, end_date, snapshot_json,
                viewpoint_md, advice_md, viewpoint_override, advice_override,
                computed_at, updated_at
            ) VALUES (
                :period_type, :period_key, :start_date, :end_date, CAST(:snapshot_json AS jsonb),
                :viewpoint_md, :advice_md, :viewpoint_override, :advice_override,
                CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
            )
            ON CONFLICT (period_type, period_key) DO UPDATE SET
                start_date = EXCLUDED.start_date,
                end_date = EXCLUDED.end_date,
                snapshot_json = EXCLUDED.snapshot_json,
                viewpoint_md = EXCLUDED.viewpoint_md,
                advice_md = EXCLUDED.advice_md,
                viewpoint_override = EXCLUDED.viewpoint_override,
                advice_override = EXCLUDED.advice_override,
                computed_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            """
        ),
        {
            "period_type": snap.get("period_type"),
            "period_key": snap.get("period_key"),
            "start_date": snap.get("start_date"),
            "end_date": snap.get("end_date"),
            "snapshot_json": json.dumps(payload, ensure_ascii=False, default=str),
            "viewpoint_md": snap.get("viewpoint_md") or "",
            "advice_md": snap.get("advice_md") or "",
            "viewpoint_override": bool(snap.get("viewpoint_override")),
            "advice_override": bool(snap.get("advice_override")),
        },
    )
    db.commit()


def get_period_snapshot(db: Session, kind: str, anchor: str) -> Optional[Dict[str, Any]]:
    horizon = "month" if str(kind) == "month" else "week"
    _start, _end, key = period_bounds(horizon, parse_anchor(anchor))
    row = db.execute(
        text(
            """
            SELECT snapshot_json, viewpoint_md, advice_md, viewpoint_override, advice_override
            FROM market_period_review
            WHERE period_type = :t AND period_key = :k
            """
        ),
        {"t": horizon, "k": key},
    ).mappings().first()
    if not row:
        return None
    data = _as_dict(row.get("snapshot_json"))
    data["viewpoint_md"] = row.get("viewpoint_md") or data.get("viewpoint_md") or ""
    data["advice_md"] = row.get("advice_md") or data.get("advice_md") or ""
    data["viewpoint_override"] = bool(row.get("viewpoint_override"))
    data["advice_override"] = bool(row.get("advice_override"))
    data["period_type"] = data.get("period_type") or horizon
    data["period_key"] = data.get("period_key") or key
    _attach_period_breadth(db, data)
    data["markdown"] = render_period_markdown(data)
    return data


def _attach_period_breadth(db: Session, data: Dict[str, Any]) -> None:
    """旧周/月快照没有宽广度时，按区间日复盘补到本次读出结果，不回写库。"""
    breadth = data.get("breadth")
    if isinstance(breadth, dict) and breadth.get("series"):
        return
    start = str(data.get("start_date") or "")[:10]
    end = str(data.get("end_date") or "")[:10]
    if not start or not end:
        data["breadth"] = summarize_period_breadth([])
        return
    try:
        rows = _load_rows(db, date.fromisoformat(start), date.fromisoformat(end))
        fill_missing_breadth(db, rows)
        data["breadth"] = summarize_period_breadth(rows)
    except Exception:
        logger.exception("周期宽广度读时补齐失败 %s %s", start, end)
        try:
            db.rollback()
        except Exception:
            pass


def update_period_text(
    db: Session,
    kind: str,
    anchor: str,
    *,
    viewpoint_md: Optional[str] = None,
    advice_md: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    current = get_period_snapshot(db, kind, anchor)
    if not current:
        return None
    if viewpoint_md is not None:
        current["viewpoint_md"] = viewpoint_md
        current["viewpoint_override"] = True
    if advice_md is not None:
        current["advice_md"] = advice_md
        current["advice_override"] = True
    _save_period(db, current)
    return get_period_snapshot(db, kind, anchor)
