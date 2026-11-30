# -*- coding: utf-8 -*-
"""个股 SMC 列表旁路：挂宽基/所属行业/所属概念当日结构事件。"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

# 默认宽基（可用环境变量 SMC_CONTEXT_INDEX_CODES 覆盖，逗号分隔 ts_code）
_DEFAULT_INDEX_TS_CODES = (
    "000001.SH",  # 上证综指
    "399001.SZ",  # 深证成指
    "399006.SZ",  # 创业板指
    "000300.SH",  # 沪深300
)


def _index_ts_codes() -> List[str]:
    raw = (os.getenv("SMC_CONTEXT_INDEX_CODES") or "").strip()
    if not raw:
        return list(_DEFAULT_INDEX_TS_CODES)
    return [x.strip() for x in raw.split(",") if x.strip()]


def _event_brief(row: Any) -> Dict[str, Any]:
    return {
        "id": int(row[0]) if row[0] is not None else None,
        "code": row[1],
        "name": row[2],
        "market_type": row[3],
        "trade_date": str(row[4])[:10] if row[4] is not None else None,
        "event_type": row[5],
        "direction": row[6],
        "event_key": row[7],
        "event_key_label": row[8],
        "smc_summary": row[9] or "",
    }


def _fetch_events(
    db: Session,
    *,
    trade_date: str,
    market_type: str,
    codes: Sequence[str],
) -> Dict[str, Dict[str, Any]]:
    codes_list = [str(c).strip() for c in codes if str(c).strip()]
    if not codes_list:
        return {}
    stmt = text(
        """
        SELECT id, code, name, market_type, trade_date,
               event_type, direction, event_key, event_key_label, smc_summary
        FROM smc_structure_events
        WHERE trade_date = :td
          AND market_type = :mkt
          AND period = 'daily'
          AND code IN :codes
        """
    ).bindparams(bindparam("codes", expanding=True))
    rows = db.execute(
        stmt, {"td": trade_date, "mkt": market_type, "codes": codes_list}
    ).fetchall()
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        out[str(r[1])] = _event_brief(r)
    return out


def _map_industry(db: Session, stock_codes: Sequence[str]) -> Dict[str, str]:
    """stock_code -> primary industry board_code。"""
    codes = [str(c).strip() for c in stock_codes if str(c).strip()]
    if not codes:
        return {}
    mapping: Dict[str, str] = {}
    try:
        stmt = text(
            """
            SELECT stock_code, board_code
            FROM industry_board_constituents
            WHERE stock_code IN :codes
            ORDER BY stock_code ASC, board_code ASC
            """
        ).bindparams(bindparam("codes", expanding=True))
        for sc, bc in db.execute(stmt, {"codes": codes}).fetchall():
            sc_s = str(sc)
            if sc_s not in mapping:
                mapping[sc_s] = str(bc)
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
    return mapping


def _map_concepts(db: Session, stock_codes: Sequence[str]) -> Dict[str, List[str]]:
    codes = [str(c).strip() for c in stock_codes if str(c).strip()]
    if not codes:
        return {}
    mapping: Dict[str, List[str]] = {}
    try:
        stmt = text(
            """
            SELECT stock_code, board_code
            FROM concept_board_constituents
            WHERE stock_code IN :codes
            ORDER BY stock_code ASC, board_code ASC
            """
        ).bindparams(bindparam("codes", expanding=True))
        for sc, bc in db.execute(stmt, {"codes": codes}).fetchall():
            mapping.setdefault(str(sc), []).append(str(bc))
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
    return mapping


def build_stock_smc_context(
    db: Session,
    *,
    trade_date: str,
    stock_codes: Sequence[str],
    include_index: bool = True,
    include_industry: bool = True,
    include_concepts: bool = False,
) -> Dict[str, Any]:
    """为个股列表构造旁路结构事件（默认宽基+行业开，概念关）。"""
    td = str(trade_date or "")[:10]
    codes = [str(c).strip() for c in stock_codes if str(c).strip()]
    result: Dict[str, Any] = {
        "trade_date": td,
        "defaults": {
            "include_index": True,
            "include_industry": True,
            "include_concepts": False,
        },
        "index_events": [],
        "by_stock": {},
    }
    if not td or not codes:
        return result

    if include_index:
        idx_map = _fetch_events(
            db, trade_date=td, market_type="CN_IDX", codes=_index_ts_codes()
        )
        result["index_events"] = list(idx_map.values())

    ind_map_codes = _map_industry(db, codes) if include_industry else {}
    con_map_codes = _map_concepts(db, codes) if include_concepts else {}

    all_ind = sorted(set(ind_map_codes.values()))
    all_con: List[str] = []
    for lst in con_map_codes.values():
        all_con.extend(lst)
    all_con = sorted(set(all_con))

    ind_events = (
        _fetch_events(db, trade_date=td, market_type="CN_IND", codes=all_ind)
        if all_ind
        else {}
    )
    con_events = (
        _fetch_events(db, trade_date=td, market_type="CN_CON", codes=all_con)
        if all_con
        else {}
    )

    for sc in codes:
        entry: Dict[str, Any] = {}
        if include_industry:
            bc = ind_map_codes.get(sc)
            entry["industry"] = ind_events.get(bc) if bc else None
            entry["industry_board_code"] = bc
        if include_concepts:
            bcs = con_map_codes.get(sc) or []
            entry["concepts"] = [con_events[b] for b in bcs if b in con_events]
            entry["concept_board_codes"] = bcs
        result["by_stock"][sc] = entry

    return result
