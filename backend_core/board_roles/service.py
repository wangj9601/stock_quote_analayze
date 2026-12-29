"""从 DB 取成分 + 实时行情并标注龙头/中军。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from backend_api.utils.board_code_source import (
    DEFAULT_BOARD_CODE_SOURCE,
    board_code_source_label,
)
from backend_api.utils.industry_board_query import (
    list_board_constituent_codes,
    list_boards_constituent_codes_batch,
    resolve_board_for_roles,
)
from backend_core.board_roles.classify import (
    ROLE_LABELS,
    ROLE_LEADER,
    ROLE_MID,
    board_change_percent_est,
    classify_board_roles,
    role_tag_from_row,
)
from backend_core.strategies.sbbr.size_filter import calc_mv_yi


def _normalize_stock_code(code: str) -> str:
    s = str(code).strip()
    if s.isdigit() and len(s) < 6:
        return s.zfill(6)
    return s


def _latest_ashare_trade_date(db: Session) -> Optional[str]:
    row = db.execute(
        text(
            """
            SELECT MAX(trade_date) AS latest_date
            FROM stock_realtime_quote
            WHERE change_percent IS NOT NULL
            """
        )
    ).fetchone()
    return str(row[0]) if row and row[0] else None


def _load_quotes_and_shares_maps(
    db: Session,
    codes: Sequence[str],
    *,
    trade_date: Optional[str] = None,
) -> Tuple[Optional[str], Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """批量加载最新实时行情与缺失市值的股本兜底数据（单次 expanding bindparam）。"""
    uniq: List[str] = []
    seen: set = set()
    for c in codes or []:
        nc = _normalize_stock_code(c)
        if nc and nc not in seen:
            seen.add(nc)
            uniq.append(nc)

    quote_map: Dict[str, Dict[str, Any]] = {}
    shares_map: Dict[str, Dict[str, Any]] = {}
    if not uniq:
        return trade_date, quote_map, shares_map

    td = trade_date if trade_date is not None else _latest_ashare_trade_date(db)
    if not td:
        return None, quote_map, shares_map

    # 分批避免超大规模 IN 语句参数过多（如 > 5000）
    chunk_size = 2000
    quote_sql = text(
        """
        SELECT code, name, current_price, change_percent, amount,
               circulating_market_value, total_market_value
        FROM stock_realtime_quote
        WHERE trade_date = :trade_date AND code IN :codes
        """
    ).bindparams(bindparam("codes", expanding=True))
    for i in range(0, len(uniq), chunk_size):
        chunk = uniq[i : i + chunk_size]
        for row in db.execute(
            quote_sql, {"trade_date": td, "codes": chunk}
        ).fetchall():
            quote_map[str(row[0])] = {
                "name_rt": row[1],
                "current_price": row[2],
                "change_percent": float(row[3]) if row[3] is not None else None,
                "amount": float(row[4]) if row[4] is not None else None,
                "circulating_market_value": (
                    float(row[5]) if row[5] is not None else None
                ),
                "total_market_value": float(row[6]) if row[6] is not None else None,
            }

    need_shares = [
        c
        for c in uniq
        if not (quote_map.get(c) or {}).get("circulating_market_value")
    ]
    if need_shares:
        shares_sql = text(
            """
            SELECT code, free_float_shares, total_shares
            FROM stock_basic_info
            WHERE code IN :codes
            """
        ).bindparams(bindparam("codes", expanding=True))
        for i in range(0, len(need_shares), chunk_size):
            chunk = need_shares[i : i + chunk_size]
            for row in db.execute(shares_sql, {"codes": chunk}).fetchall():
                shares_map[str(row[0])] = {
                    "free_float_shares": row[1],
                    "total_shares": row[2],
                }

    return td, quote_map, shares_map


def _build_enriched_items(
    constituents: Sequence[Dict[str, str]],
    quote_map: Dict[str, Dict[str, Any]],
    shares_map: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for c in constituents:
        code = _normalize_stock_code(c.get("code") or "")
        if not code:
            continue
        q = quote_map.get(code, {})
        price = q.get("current_price")
        circ = q.get("circulating_market_value")
        if circ is None or circ <= 0:
            sh = shares_map.get(code) or {}
            # calc_mv_yi 返回亿元；实时表通常为元。统一用元参与分位：亿元 * 1e8
            circ_yi = calc_mv_yi(sh.get("free_float_shares"), price)
            if circ_yi is not None:
                circ = circ_yi * 1e8
        items.append(
            {
                "code": code,
                "name": c.get("name") or q.get("name_rt") or code,
                "change_percent": q.get("change_percent"),
                "current_price": price,
                "amount": q.get("amount"),
                "circulating_market_value": circ,
                "total_market_value": q.get("total_market_value"),
            }
        )
    return items


def enrich_constituents_with_quotes(
    db: Session, constituents: Sequence[Dict[str, str]]
) -> List[Dict[str, Any]]:
    """成分列表 + 最新实时行情/市值。"""
    if not constituents:
        return []
    codes = [_normalize_stock_code(c["code"]) for c in constituents if c.get("code")]
    _, quote_map, shares_map = _load_quotes_and_shares_maps(db, codes)
    return _build_enriched_items(constituents, quote_map, shares_map)


def fetch_board_roles_payload(
    db: Session,
    *,
    board_type: str,
    board_code: str,
    board_code_source: Optional[str] = None,
    board_name: Optional[str] = None,
    limit: Optional[int] = None,
    sort_by_change: bool = True,
) -> Optional[Dict[str, Any]]:
    """
    解析板块来源 → 成分 → 行情 → 角色。
    解析失败返回 None（调用方 404）；无成分返回空 stocks。
    """
    meta = resolve_board_for_roles(
        db,
        board_type,
        board_code,
        board_code_source=board_code_source,
        board_name=board_name,
    )
    if not meta:
        return None

    cons = list_board_constituent_codes(db, meta["board_type"], meta["board_code"])
    items = enrich_constituents_with_quotes(db, cons)
    classify_board_roles(items)
    if sort_by_change:
        items.sort(
            key=lambda x: (
                x["change_percent"] if x.get("change_percent") is not None else -1e9
            ),
            reverse=True,
        )
    est = board_change_percent_est(items)
    if limit is not None:
        items = items[: max(0, int(limit))]
    return {
        "board_type": meta["board_type"],
        "board_code": meta["board_code"],
        "board_name": meta["board_name"],
        "board_code_source": meta["board_code_source"],
        "board_code_source_label": meta["board_code_source_label"],
        "board_change_percent_est": est,
        "stocks": items,
        "total": len(cons),
        "data_source": f"{meta['board_type']}_board_constituents",
    }


def enrich_screening_results_with_role_tags(
    db: Session,
    results: List[Dict[str, Any]],
    *,
    board_type: str,
    board_codes: Sequence[str],
    board_code_source: Optional[str] = None,
) -> None:
    """按所选板为选股结果挂 role_tags（多板取 score 最高角色）。"""
    if not results or not board_codes:
        return
    source = board_code_source or DEFAULT_BOARD_CODE_SOURCE
    # code -> best (score, tag)
    best: Dict[str, Any] = {}
    for bc in board_codes:
        payload = fetch_board_roles_payload(
            db,
            board_type=board_type,
            board_code=str(bc).strip(),
            board_code_source=source,
            limit=None,
        )
        if not payload:
            continue
        for row in payload.get("stocks") or []:
            tag = role_tag_from_row(row)
            if not tag:
                continue
            code = _normalize_stock_code(str(row.get("code") or ""))
            role = row.get("board_role")
            role_rank = 0 if role == ROLE_LEADER else 1 if role == ROLE_MID else 2
            score = float(row.get("board_role_score") or 0)
            prev = best.get(code)
            # 龙头优先于中军，同角色再比综合分
            better = False
            if prev is None:
                better = True
            else:
                prev_rank, prev_score = prev[0], prev[1]
                if role_rank < prev_rank:
                    better = True
                elif role_rank == prev_rank and score > prev_score:
                    better = True
            if better:
                reason = tag.get("reason") or ""
                label_src = board_code_source_label(payload["board_code_source"])
                tag = dict(tag)
                tag["reason"] = (
                    f"[{payload['board_name']}/{label_src}] {reason}".strip()
                )
                best[code] = (role_rank, score, tag)

    for item in results:
        code = _normalize_stock_code(
            str(item.get("code") or item.get("symbol") or "")
        )
        hit = best.get(code)
        item["role_tags"] = [hit[2]] if hit else []


def extract_leader_mid_from_payload(payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """从 fetch_board_roles_payload 结果抽出龙头/中军列表（供选股页摘要）。"""
    empty = {
        "board_code": None,
        "board_name": None,
        "board_code_source": None,
        "board_change_percent_est": None,
        "leaders": [],
        "mids": [],
    }
    if not payload:
        return empty
    leaders: List[Dict[str, Any]] = []
    mids: List[Dict[str, Any]] = []
    for row in payload.get("stocks") or []:
        role = row.get("board_role")
        if role not in (ROLE_LEADER, ROLE_MID):
            continue
        item = {
            "code": _normalize_stock_code(str(row.get("code") or "")),
            "name": row.get("name") or row.get("stock_name") or "",
            "change_percent": row.get("change_percent"),
            "current_price": row.get("current_price"),
            "board_role": role,
            "board_role_label": ROLE_LABELS.get(role) or role,
            "board_role_score": row.get("board_role_score"),
            "role_reason": row.get("role_reason") or "",
        }
        if not item["code"]:
            continue
        if role == ROLE_LEADER:
            leaders.append(item)
        else:
            mids.append(item)
    leaders.sort(key=lambda x: float(x.get("board_role_score") or 0), reverse=True)
    mids.sort(key=lambda x: float(x.get("board_role_score") or 0), reverse=True)
    return {
        "board_code": payload.get("board_code"),
        "board_name": payload.get("board_name"),
        "board_code_source": payload.get("board_code_source"),
        "board_change_percent_est": payload.get("board_change_percent_est"),
        "leaders": leaders,
        "mids": mids,
    }


def fetch_boards_roles_batch(
    db: Session,
    *,
    board_type: str,
    board_codes: Sequence[str],
    board_code_source: Optional[str] = None,
    board_names: Optional[Dict[str, str]] = None,
    sort_by_change: bool = True,
) -> Dict[str, Any]:
    """批量获取多个板块的龙头/中军摘要。

    严格复用 resolve_board_for_roles 保持精确匹配、代码映射、同花顺同名回退与不静默换源语义；
    解析失败的板码记入 missing_codes，其余正常继续。
    整批仅查 1 次最新交易日，并批量读取成分、实时行情与股本兜底。
    """
    uniq_req: List[str] = []
    seen_req: set = set()
    for bc in board_codes or []:
        c = str(bc or "").strip()
        if c and c not in seen_req:
            seen_req.add(c)
            uniq_req.append(c)

    if not uniq_req:
        return {"trade_date": None, "items": [], "missing_codes": []}

    name_map = board_names or {}
    resolved_entries: List[Tuple[str, Dict[str, Any]]] = []
    missing_codes: List[str] = []
    canonical_codes: List[str] = []
    seen_canonical: set = set()

    for req_code in uniq_req:
        meta = resolve_board_for_roles(
            db,
            board_type,
            req_code,
            board_code_source=board_code_source,
            board_name=name_map.get(req_code),
        )
        if not meta:
            missing_codes.append(req_code)
            continue
        resolved_entries.append((req_code, meta))
        cc = str(meta["board_code"]).strip()
        if cc and cc not in seen_canonical:
            seen_canonical.add(cc)
            canonical_codes.append(cc)

    if not resolved_entries:
        return {"trade_date": None, "items": [], "missing_codes": missing_codes}

    btype_norm = resolved_entries[0][1]["board_type"]
    cons_by_board = list_boards_constituent_codes_batch(
        db, btype_norm, canonical_codes
    )

    all_stock_codes: List[str] = []
    for cc in canonical_codes:
        for row in cons_by_board.get(cc) or []:
            if row.get("code"):
                all_stock_codes.append(row["code"])

    trade_date = _latest_ashare_trade_date(db)
    _, quote_map, shares_map = _load_quotes_and_shares_maps(
        db, all_stock_codes, trade_date=trade_date
    )

    summary_items: List[Dict[str, Any]] = []
    for req_code, meta in resolved_entries:
        cc = str(meta["board_code"]).strip()
        cons = cons_by_board.get(cc) or []
        items = _build_enriched_items(cons, quote_map, shares_map)
        classify_board_roles(items)
        if sort_by_change:
            items.sort(
                key=lambda x: (
                    x["change_percent"]
                    if x.get("change_percent") is not None
                    else -1e9
                ),
                reverse=True,
            )
        est = board_change_percent_est(items)
        payload = {
            "board_type": meta["board_type"],
            "board_code": meta["board_code"],
            "board_name": meta["board_name"],
            "board_code_source": meta["board_code_source"],
            "board_code_source_label": meta["board_code_source_label"],
            "board_change_percent_est": est,
            "stocks": items,
            "total": len(cons),
            "data_source": f"{meta['board_type']}_board_constituents",
        }
        summary = extract_leader_mid_from_payload(payload)
        summary["requested_board_code"] = req_code
        summary["board_code_source_label"] = meta["board_code_source_label"]
        summary_items.append(summary)

    return {
        "trade_date": trade_date,
        "items": summary_items,
        "missing_codes": missing_codes,
    }


def _recent_hist_trade_dates(db: Session, lookback_days: int = 5) -> List[str]:
    """从 historical_quotes 获取最近 lookback_days 个交易日（升序 YYYY-MM-DD）。"""
    n = max(1, min(20, int(lookback_days or 5)))
    rows = db.execute(
        text(
            """
            SELECT DISTINCT date
            FROM historical_quotes
            WHERE change_percent IS NOT NULL
            ORDER BY date DESC
            LIMIT :lim
            """
        ),
        {"lim": n},
    ).fetchall()
    dates: List[str] = []
    for r in rows:
        d = r[0]
        if d is None:
            continue
        ds = d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else str(d)[:10]
        dates.append(ds)
    dates.reverse()
    return dates


def fetch_boards_roles_recent_batch(
    db: Session,
    *,
    board_type: str,
    board_codes: Sequence[str],
    board_code_source: Optional[str] = None,
    board_names: Optional[Dict[str, str]] = None,
    lookback_days: int = 5,
) -> Dict[str, Any]:
    """近 N 日主线核心只读回溯（不落库、不改 v1 分类公式）。

    对窗口内每个交易日复用 classify_board_roles，按「入选频次 → 最高分 → 最近入选」聚合，
    解决板块收绿回调日当日短线角色为空、无法检索 GMS/URT 回踩买点的痛点。
    """
    from backend_core.board_roles.classify import LEADER_MAX, MID_MAX

    uniq_req: List[str] = []
    seen_req: set = set()
    for bc in board_codes or []:
        c = str(bc or "").strip()
        if c and c not in seen_req:
            seen_req.add(c)
            uniq_req.append(c)

    if not uniq_req:
        return {
            "trade_date": None,
            "window_dates": [],
            "role_mode": "recent_5d",
            "items": [],
            "missing_codes": [],
        }

    name_map = board_names or {}
    resolved_entries: List[Tuple[str, Dict[str, Any]]] = []
    missing_codes: List[str] = []
    canonical_codes: List[str] = []
    seen_canonical: set = set()

    for req_code in uniq_req:
        meta = resolve_board_for_roles(
            db,
            board_type,
            req_code,
            board_code_source=board_code_source,
            board_name=name_map.get(req_code),
        )
        if not meta:
            missing_codes.append(req_code)
            continue
        resolved_entries.append((req_code, meta))
        cc = str(meta["board_code"]).strip()
        if cc and cc not in seen_canonical:
            seen_canonical.add(cc)
            canonical_codes.append(cc)

    if not resolved_entries:
        return {
            "trade_date": None,
            "window_dates": [],
            "role_mode": "recent_5d",
            "items": [],
            "missing_codes": missing_codes,
        }

    window_dates = _recent_hist_trade_dates(db, lookback_days=lookback_days)
    if not window_dates:
        return {
            "trade_date": None,
            "window_dates": [],
            "role_mode": "recent_5d",
            "items": [],
            "missing_codes": missing_codes,
        }

    btype_norm = resolved_entries[0][1]["board_type"]
    cons_by_board = list_boards_constituent_codes_batch(
        db, btype_norm, canonical_codes
    )

    all_codes_set: set = set()
    for cc in canonical_codes:
        for row in cons_by_board.get(cc) or []:
            nc = _normalize_stock_code(row.get("code") or "")
            if nc:
                all_codes_set.add(nc)
    all_codes = sorted(all_codes_set)

    # 批量加载历史日线与流通股本
    hist_by_date: Dict[str, Dict[str, Dict[str, Any]]] = {d: {} for d in window_dates}
    shares_map: Dict[str, Any] = {}
    chunk_size = 2000
    if all_codes:
        hist_sql = text(
            """
            SELECT code, date, name, close, change_percent, amount
            FROM historical_quotes
            WHERE date >= :d_start AND date <= :d_end AND code IN :codes
            """
        ).bindparams(bindparam("codes", expanding=True))
        d_start, d_end = window_dates[0], window_dates[-1]
        for i in range(0, len(all_codes), chunk_size):
            chunk = all_codes[i : i + chunk_size]
            for r in db.execute(
                hist_sql, {"d_start": d_start, "d_end": d_end, "codes": chunk}
            ).fetchall():
                ds = r[1].strftime("%Y-%m-%d") if hasattr(r[1], "strftime") else str(r[1])[:10]
                if ds not in hist_by_date:
                    continue
                nc = _normalize_stock_code(str(r[0]))
                hist_by_date[ds][nc] = {
                    "name": r[2],
                    "close": float(r[3]) if r[3] is not None else None,
                    "change_percent": float(r[4]) if r[4] is not None else None,
                    "amount": float(r[5]) if r[5] is not None else None,
                }

        sh_sql = text(
            """
            SELECT code, free_float_shares
            FROM stock_basic_info
            WHERE code IN :codes
            """
        ).bindparams(bindparam("codes", expanding=True))
        for i in range(0, len(all_codes), chunk_size):
            chunk = all_codes[i : i + chunk_size]
            for r in db.execute(sh_sql, {"codes": chunk}).fetchall():
                shares_map[_normalize_stock_code(str(r[0]))] = r[1]

    latest_date = window_dates[-1]
    win_n = len(window_dates)
    summary_items: List[Dict[str, Any]] = []

    for req_code, meta in resolved_entries:
        cc = str(meta["board_code"]).strip()
        cons = cons_by_board.get(cc) or []
        agg: Dict[str, Dict[str, Any]] = {}
        latest_day_items: List[Dict[str, Any]] = []

        for d in window_dates:
            day_quotes = hist_by_date.get(d) or {}
            day_items: List[Dict[str, Any]] = []
            for c in cons:
                code = _normalize_stock_code(c.get("code") or "")
                if not code:
                    continue
                hq = day_quotes.get(code)
                if not hq:
                    continue
                close_p = hq.get("close")
                circ_yi = calc_mv_yi(shares_map.get(code), close_p)
                circ = circ_yi * 1e8 if circ_yi is not None else None
                day_items.append(
                    {
                        "code": code,
                        "name": c.get("name") or hq.get("name") or code,
                        "change_percent": hq.get("change_percent"),
                        "current_price": close_p,
                        "amount": hq.get("amount"),
                        "circulating_market_value": circ,
                    }
                )
            if d == latest_date:
                latest_day_items = day_items
            if not day_items:
                continue
            classify_board_roles(day_items)
            for row in day_items:
                role = row.get("board_role")
                if role not in (ROLE_LEADER, ROLE_MID):
                    continue
                code = row["code"]
                score = float(row.get("board_role_score") or 0)
                rec = agg.get(code)
                if rec is None:
                    latest_hq = (hist_by_date.get(latest_date) or {}).get(code) or {}
                    rec = {
                        "code": code,
                        "name": row.get("name") or code,
                        "change_percent": latest_hq.get("change_percent"),
                        "current_price": latest_hq.get("close"),
                        "leader_days": 0,
                        "mid_days": 0,
                        "max_score": score,
                        "last_role_date": d,
                        "last_role": role,
                    }
                    agg[code] = rec
                if role == ROLE_LEADER:
                    rec["leader_days"] += 1
                else:
                    rec["mid_days"] += 1
                if score > rec["max_score"]:
                    rec["max_score"] = score
                if d >= rec["last_role_date"]:
                    rec["last_role_date"] = d
                    rec["last_role"] = role

        leaders_cand: List[Dict[str, Any]] = []
        mids_cand: List[Dict[str, Any]] = []
        for rec in agg.values():
            appear = rec["leader_days"] + rec["mid_days"]
            is_leader = rec["leader_days"] > 0
            role_key = ROLE_LEADER if is_leader else ROLE_MID
            parts_txt = []
            if rec["leader_days"]:
                parts_txt.append(f"龙头{rec['leader_days']}天")
            if rec["mid_days"]:
                parts_txt.append(f"中军{rec['mid_days']}天")
            item = {
                "code": rec["code"],
                "name": rec["name"],
                "change_percent": rec["change_percent"],
                "current_price": rec["current_price"],
                "board_role": role_key,
                "board_role_label": ROLE_LABELS[role_key],
                "board_role_score": round(rec["max_score"], 2),
                "role_reason": (
                    f"近{win_n}日回溯：{'/'.join(parts_txt)}"
                    f"（最高分{round(rec['max_score'], 1)}，最近{rec['last_role_date']}）"
                ),
                "appear_days": appear,
                "window_days": win_n,
                "leader_days": rec["leader_days"],
                "mid_days": rec["mid_days"],
                "last_role_date": rec["last_role_date"],
            }
            if is_leader:
                leaders_cand.append(item)
            else:
                mids_cand.append(item)

        leaders_cand.sort(
            key=lambda x: (
                int(x["leader_days"]),
                int(x["appear_days"]),
                float(x["board_role_score"] or 0),
            ),
            reverse=True,
        )
        mids_cand.sort(
            key=lambda x: (
                int(x["appear_days"]),
                float(x["board_role_score"] or 0),
            ),
            reverse=True,
        )

        est = board_change_percent_est(latest_day_items)
        summary_items.append(
            {
                "board_code": meta["board_code"],
                "requested_board_code": req_code,
                "board_name": meta["board_name"],
                "board_code_source": meta["board_code_source"],
                "board_code_source_label": meta["board_code_source_label"],
                "board_change_percent_est": est,
                "leaders": leaders_cand[:LEADER_MAX],
                "mids": mids_cand[:MID_MAX],
            }
        )

    return {
        "trade_date": latest_date,
        "window_dates": window_dates,
        "role_mode": "recent_5d",
        "items": summary_items,
        "missing_codes": missing_codes,
    }
