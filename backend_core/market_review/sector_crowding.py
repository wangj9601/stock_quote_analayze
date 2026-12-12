# -*- coding: utf-8 -*-
"""板块交易拥挤度（复盘用）。

主轴：成交额占比（板块流入+流出额 / 全市场同口径合计）的历史分位；
辅轴：相对 20 日均量的放大分位。综合分 = 两轴等权。≥80 记高拥挤。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence, Set

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

LOOKBACK_DAYS = 280  # 日历缓冲，约覆盖 252 交易日
MIN_HIST = 40
HIGH_CROWDING = 80.0
# 额占比过低的小板块即使相对量飙升也不标「高拥挤」，避免噪声
MIN_SHARE_PCT_FOR_HIGH = 1.0
SHARE_WEIGHT = 0.65
REL_WEIGHT = 0.35
TOP_N = 10
DISCLAIMER = (
    "板块拥挤度看成交集中度历史分位，是交易结构旁证，不代表基本面见顶或见底。"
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


def compute_sector_crowding(
    db: Session,
    trade_date: str,
    *,
    focus_codes: Optional[Sequence[str]] = None,
    top_n: int = TOP_N,
) -> Dict[str, Any]:
    """计算行业板块当日拥挤度排行。"""
    d = trade_date[:10]
    try:
        rows = db.execute(
            text(
                """
                WITH daily AS (
                    SELECT
                        trade_date::text AS trade_date,
                        board_code,
                        board_name,
                        COALESCE(inflow_amount, 0) + COALESCE(outflow_amount, 0) AS amt,
                        main_net_inflow,
                        change_percent
                    FROM board_fund_flow_daily
                    WHERE board_kind = 'industry'
                      AND board_code_source = 'tonghuashun'
                      AND trade_date <= CAST(:d AS date)
                      AND trade_date >= CAST(:d AS date) - (:lookback || ' days')::interval
                ),
                tot AS (
                    SELECT trade_date, SUM(amt) AS market_amt
                    FROM daily
                    GROUP BY trade_date
                ),
                enriched AS (
                    SELECT
                        d.trade_date,
                        d.board_code,
                        d.board_name,
                        d.amt,
                        d.main_net_inflow,
                        d.change_percent,
                        CASE
                            WHEN t.market_amt > 0 THEN d.amt / t.market_amt
                            ELSE NULL
                        END AS amount_share
                    FROM daily d
                    JOIN tot t ON t.trade_date = d.trade_date
                )
                SELECT *
                FROM enriched
                ORDER BY trade_date, board_code
                """
            ),
            {"d": d, "lookback": LOOKBACK_DAYS},
        ).mappings().all()
    except Exception:
        logger.exception("板块拥挤度查询失败 %s", d)
        try:
            db.rollback()
        except Exception:
            pass
        return {
            "available": False,
            "trade_date": d,
            "rows": [],
            "high_count": 0,
            "disclaimer": DISCLAIMER,
            "error": "板块资金流查询失败",
        }

    if not rows:
        return {
            "available": False,
            "trade_date": d,
            "rows": [],
            "high_count": 0,
            "disclaimer": DISCLAIMER,
            "error": "无行业资金流数据",
        }

    # board -> chronological points
    by_board: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        code = str(r.get("board_code") or "")
        if not code:
            continue
        by_board.setdefault(code, []).append(dict(r))

    today_rows: List[Dict[str, Any]] = []
    for code, pts in by_board.items():
        pts.sort(key=lambda x: str(x.get("trade_date")))
        if not pts or str(pts[-1].get("trade_date"))[:10] != d:
            continue
        cur = pts[-1]
        shares = [_safe(p.get("amount_share")) for p in pts if _safe(p.get("amount_share")) is not None]
        amts = [_safe(p.get("amt")) for p in pts if _safe(p.get("amt")) is not None]
        share = _safe(cur.get("amount_share"))
        amt = _safe(cur.get("amt"))
        share_pctile = _percentile(shares[:-1], share) if len(shares) > 1 else None
        # 相对 20 日均量
        rel = None
        rel_pctile = None
        if amt is not None and len(amts) >= 21:
            ma20 = sum(amts[-21:-1]) / 20.0
            if ma20 > 0:
                rel = amt / ma20
                rel_hist = []
                for i in range(20, len(amts)):
                    base = sum(amts[i - 20 : i]) / 20.0
                    if base > 0:
                        rel_hist.append(amts[i] / base)
                # exclude today from hist for percentile
                rel_pctile = _percentile(rel_hist[:-1] if rel_hist else [], rel)

        score = None
        if share_pctile is not None and rel_pctile is not None:
            score = round(SHARE_WEIGHT * share_pctile + REL_WEIGHT * rel_pctile, 1)
        elif share_pctile is not None:
            score = share_pctile
        elif rel_pctile is not None:
            score = rel_pctile
        hist_n = max(0, len(shares) - 1)
        if hist_n < MIN_HIST and score is None:
            continue
        yi = None
        if amt is not None:
            yi = round(amt / 1e8, 1)
        net = _safe(cur.get("main_net_inflow"))
        net_yi = None if net is None else round(net / 1e8, 1)
        share_pct = None if share is None else round(share * 100, 2)
        high = bool(
            score is not None
            and score >= HIGH_CROWDING
            and share_pct is not None
            and share_pct >= MIN_SHARE_PCT_FOR_HIGH
        )
        today_rows.append(
            {
                "board_code": code,
                "board_name": str(cur.get("board_name") or code),
                "amount_yi": yi,
                "amount_share": None if share is None else round(share, 6),
                "amount_share_pct": share_pct,
                "amount_share_percentile": share_pctile,
                "rel_volume": None if rel is None else round(rel, 3),
                "rel_volume_percentile": rel_pctile,
                "crowding": score,
                "high_crowding": high,
                "change_percent": _safe(cur.get("change_percent")),
                "main_net_inflow_yi": net_yi,
                "hist_days": hist_n,
            }
        )

    today_rows.sort(key=lambda r: (-(r.get("crowding") or -1), -(r.get("amount_share") or 0)))
    focus_set: Set[str] = {str(c) for c in (focus_codes or []) if c}
    focus_rows = [r for r in today_rows if r["board_code"] in focus_set]
    high_count = sum(1 for r in today_rows if r.get("high_crowding"))

    return {
        "available": bool(today_rows),
        "trade_date": d,
        "threshold": HIGH_CROWDING,
        "rows": today_rows[: max(1, int(top_n))],
        "focus": focus_rows,
        "high_count": high_count,
        "board_count": len(today_rows),
        "disclaimer": DISCLAIMER,
        "note": None if today_rows else "当日无可用行业拥挤度",
    }


def annotate_sector_with_crowding(
    sector: Dict[str, Any], crowding: Dict[str, Any]
) -> None:
    """把拥挤度挂到 sector 包，并给 main/sidelines/leaders 打标。"""
    sector["crowding"] = crowding
    by_code = {
        str(r.get("board_code")): r
        for r in (crowding.get("rows") or []) + (crowding.get("focus") or [])
        if r.get("board_code")
    }
    # also index all focus
    for r in crowding.get("focus") or []:
        if r.get("board_code"):
            by_code[str(r["board_code"])] = r

    def _stamp(row: Optional[Dict[str, Any]]) -> None:
        if not row or not isinstance(row, dict):
            return
        hit = by_code.get(str(row.get("board_code") or ""))
        if not hit:
            return
        row["crowding"] = hit.get("crowding")
        row["high_crowding"] = hit.get("high_crowding")
        row["amount_share_pct"] = hit.get("amount_share_pct")

    _stamp(sector.get("main") if isinstance(sector.get("main"), dict) else None)
    for side in sector.get("sidelines") or []:
        _stamp(side if isinstance(side, dict) else None)
    for lead in sector.get("leaders") or []:
        _stamp(lead if isinstance(lead, dict) else None)


def summarize_period_crowding(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """周/月：汇总每日高拥挤板块出现次数与期末榜。"""
    day_series: List[Dict[str, Any]] = []
    board_acc: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        mainline = _as_dict(row.get("mainline_json"))
        sector = _as_dict(mainline.get("sector"))
        crowding = _as_dict(sector.get("crowding"))
        day = str(row.get("trade_date") or "")[:10]
        if not crowding.get("available"):
            continue
        high_n = int(crowding.get("high_count") or 0)
        top = (crowding.get("rows") or [])[:3]
        day_series.append(
            {
                "trade_date": day,
                "high_count": high_n,
                "top": [
                    {
                        "board_name": t.get("board_name"),
                        "board_code": t.get("board_code"),
                        "crowding": t.get("crowding"),
                    }
                    for t in top
                ],
            }
        )
        for item in crowding.get("rows") or []:
            code = str(item.get("board_code") or "")
            if not code:
                continue
            slot = board_acc.setdefault(
                code,
                {
                    "board_code": code,
                    "board_name": item.get("board_name") or code,
                    "high_days": 0,
                    "appear_days": 0,
                    "sum_crowding": 0.0,
                    "n_crowding": 0,
                    "last_crowding": None,
                },
            )
            slot["appear_days"] += 1
            if item.get("high_crowding"):
                slot["high_days"] += 1
            sc = _safe(item.get("crowding"))
            if sc is not None:
                slot["sum_crowding"] += sc
                slot["n_crowding"] += 1
                slot["last_crowding"] = sc
            if item.get("board_name"):
                slot["board_name"] = item["board_name"]

    if not day_series:
        return {
            "available": False,
            "series": [],
            "boards": [],
            "covered_days": 0,
            "note": "区间内日复盘尚无板块拥挤度，请先重算日复盘。",
            "disclaimer": DISCLAIMER,
        }

    boards = []
    for slot in board_acc.values():
        avg = None
        if slot["n_crowding"]:
            avg = round(slot["sum_crowding"] / slot["n_crowding"], 1)
        boards.append(
            {
                "board_code": slot["board_code"],
                "board_name": slot["board_name"],
                "high_days": slot["high_days"],
                "appear_days": slot["appear_days"],
                "avg_crowding": avg,
                "last_crowding": slot["last_crowding"],
            }
        )
    boards.sort(key=lambda r: (-int(r.get("high_days") or 0), -(r.get("avg_crowding") or 0)))
    high_day_count = sum(1 for p in day_series if int(p.get("high_count") or 0) > 0)
    return {
        "available": True,
        "series": day_series,
        "boards": boards[:15],
        "covered_days": len(day_series),
        "high_crowding_days": high_day_count,
        "threshold": HIGH_CROWDING,
        "disclaimer": DISCLAIMER,
        "note": None,
    }


def crowding_blurb(crowding: Dict[str, Any]) -> str:
    if not crowding or not crowding.get("available"):
        return ""
    if crowding.get("boards") is not None and crowding.get("series") is not None:
        top = crowding.get("boards") or []
        names = [str(b.get("board_name")) for b in top[:3] if b.get("board_name")]
        bit = "、".join(names) if names else "—"
        return (
            f"高拥挤交易日 {int(crowding.get('high_crowding_days') or 0)}/"
            f"{int(crowding.get('covered_days') or 0)}；高频高拥挤板块：{bit}。"
        )
    high_n = int(crowding.get("high_count") or 0)
    top = crowding.get("rows") or []
    names = [str(r.get("board_name")) for r in top[:3] if r.get("board_name")]
    bit = "、".join(names) if names else "—"
    return f"高拥挤行业 {high_n} 个；拥挤度靠前：{bit}。"
