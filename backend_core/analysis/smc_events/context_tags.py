# -*- coding: utf-8 -*-
"""个股 SMC 列表旁路：挂宽基 / 同花顺(88)所属行业 / 所属概念结构事件。

规则要点（详见 docs/features/SMC指数与板块事件优化方案.md v2）：
1. 行业归属原则以同花顺（board_code LIKE '88%'）为准，排除无行情的 BK 混表；
2. 滚动窗口按对应 market_type 的真实交易日历回退 N 个交易日（禁止自然日减法），
   days_ago=0 严格表示事件日等于查询日；
3. 窗口内多条事件按优先级优选：主结构 CHOCH > 主结构 BOS > 内部结构 CHOCH > 内部结构 BOS > 未确认位移；
4. 默认宽基+行业开、概念关（遵循一期 Q8/Q11）；4 条默认宽基独立展示不硬合成单一方向。
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

# 默认宽基（可用环境变量 SMC_CONTEXT_INDEX_CODES 覆盖，逗号分隔 ts_code）
_DEFAULT_INDEX_TS_CODES = (
    "000001.SH",  # 上证综指
    "399001.SZ",  # 深证成指
    "399006.SZ",  # 创业板指
    "000300.SH",  # 沪深300
)

_MARKET_QUOTE_DATE_TABLE: Dict[str, Tuple[str, str]] = {
    "CN_IDX": ("index_historical_quotes", "trade_date"),
    "CN_IND": ("industry_board_historical_quotes", "trade_date"),
    "CN_CON": ("concept_board_historical_quotes", "trade_date"),
}

_TREND_REASON_ZH: Dict[str, str] = {
    "bull_pair_after_bear": "空转多转换",
    "bear_pair_after_bull": "多转空转换",
    "hh_hl": "连续抬升",
    "lh_ll": "连续降低",
    "hh_hl_count": "多头计数占优",
    "lh_ll_count": "空头计数占优",
    "expanding_range": "扩张震荡",
    "contracting_range": "收敛震荡",
    "single_bull_pair": "单组多头结构",
    "single_bear_pair": "单组空头结构",
    "mixed_legs": "高低点交叉",
    "no_clear_series": "无清晰序列",
}


def _index_ts_codes() -> List[str]:
    raw = (os.getenv("SMC_CONTEXT_INDEX_CODES") or "").strip()
    if not raw:
        return list(_DEFAULT_INDEX_TS_CODES)
    return [x.strip() for x in raw.split(",") if x.strip()]


def _parse_detail(raw: Any) -> Dict[str, Any]:
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="ignore")
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return {}
        try:
            obj = json.loads(s)
            return obj if isinstance(obj, dict) else {}
        except Exception:
            return {}
    return {}


def _resolve_trading_window(
    db: Session,
    *,
    market_type: str,
    trade_date: str,
    lookback_days: int,
    period: str = "daily",
) -> Tuple[List[str], Dict[str, int]]:
    """按对应 market_type 与 period 的真实交易/周期日历回退 N 个周期。

    返回 (有效日期列表, {iso_date: periods_ago})；0 严格表示等于 trade_date。
    """
    td = str(trade_date or "")[:10]
    lb = max(0, int(lookback_days or 0))
    prd = str(period or "daily").strip().lower()
    if prd not in ("daily", "weekly", "monthly"):
        prd = "daily"
    if not td:
        return [], {}
    if lb == 0:
        return [td], {td: 0}

    dates_desc: List[str] = []
    if prd == "daily":
        tbl_info = _MARKET_QUOTE_DATE_TABLE.get(market_type)
        if tbl_info:
            tbl, dcol = tbl_info
            try:
                rows = db.execute(
                    text(
                        f"""
                        SELECT DISTINCT {dcol}
                        FROM {tbl}
                        WHERE {dcol} <= :td
                        ORDER BY {dcol} DESC
                        LIMIT :lim
                        """
                    ),
                    {"td": td, "lim": lb + 1},
                ).fetchall()
                dates_desc = [str(r[0])[:10] for r in rows if r and r[0] is not None]
            except Exception:
                try:
                    db.rollback()
                except Exception:
                    pass

    if not dates_desc:
        try:
            rows = db.execute(
                text(
                    """
                    SELECT DISTINCT trade_date
                    FROM smc_structure_events
                    WHERE market_type = :mkt AND period = :prd AND trade_date <= :td
                    ORDER BY trade_date DESC
                    LIMIT :lim
                    """
                ),
                {"mkt": market_type, "prd": prd, "td": td, "lim": lb + 1},
            ).fetchall()
            dates_desc = [str(r[0])[:10] for r in rows if r and r[0] is not None]
        except Exception:
            try:
                db.rollback()
            except Exception:
                pass

    # 周/月线在特定市场类型事件稀疏时，回退用同周期全库事件日历对齐（确保至少覆盖近 N 周/月）
    if prd in ("weekly", "monthly") and len(dates_desc) < lb + 1:
        try:
            rows = db.execute(
                text(
                    """
                    SELECT DISTINCT trade_date
                    FROM smc_structure_events
                    WHERE period = :prd AND trade_date <= :td
                    ORDER BY trade_date DESC
                    LIMIT :lim
                    """
                ),
                {"prd": prd, "td": td, "lim": lb + 1},
            ).fetchall()
            merged = sorted(
                {d for d in dates_desc}
                | {str(r[0])[:10] for r in rows if r and r[0] is not None},
                reverse=True,
            )
            dates_desc = merged[: lb + 1]
        except Exception:
            try:
                db.rollback()
            except Exception:
                pass

    if not dates_desc:
        return [td], {td: 0}

    # 若查询日本身在日历里，索引即周期间隔；若不在（该类型当期无行情/事件），至少偏移 +1 避免误标为当期
    offset = 0 if dates_desc[0] == td else 1
    rank_map: Dict[str, int] = {}
    for idx, d_s in enumerate(dates_desc):
        rank_map[d_s] = idx + offset
    return dates_desc, rank_map


def _event_priority(ev: Dict[str, Any]) -> Tuple[int, int, float]:
    """优选排序键（越小越优先）：主结构 CHOCH > 主结构 BOS > 内部 CHOCH > 内部 BOS > 未确认，同级取最近。"""
    ek = str(ev.get("event_key") or "")
    is_int = ev.get("is_internal")
    days_ago = int(ev.get("days_ago") if ev.get("days_ago") is not None else 999)
    try:
        abs_ex = abs(float(ev.get("excess_pct") or 0.0))
    except (TypeError, ValueError):
        abs_ex = 0.0

    if ek == "structure_shift_unconfirmed":
        tier = 4
    elif is_int is True:
        tier = 2 if str(ev.get("event_type") or "") == "choch" else 3
    else:
        tier = 0 if str(ev.get("event_type") or "") == "choch" else 1
    return (tier, days_ago, -abs_ex)


def _event_brief(row: Any, *, rank_map: Dict[str, int]) -> Dict[str, Any]:
    td_s = str(row[4])[:10] if row[4] is not None else None
    detail = _parse_detail(row[14]) if len(row) > 14 else {}
    t_meta = detail.get("trend_meta") if isinstance(detail.get("trend_meta"), dict) else {}
    le = detail.get("last_event") if isinstance(detail.get("last_event"), dict) else {}
    reason = str(t_meta.get("reason") or "").strip() or None
    is_internal_raw = le.get("is_internal")
    is_internal: Optional[bool] = (
        bool(is_internal_raw) if is_internal_raw is not None else None
    )
    ek = str(row[7] or "")
    is_major_resonance_eligible = bool(
        ek != "structure_shift_unconfirmed" and is_internal is not True
    )
    return {
        "id": int(row[0]) if row[0] is not None else None,
        "code": row[1],
        "name": row[2],
        "market_type": row[3],
        "trade_date": td_s,
        "days_ago": rank_map.get(td_s, 0) if td_s else 0,
        "event_type": row[5],
        "direction": row[6],
        "event_key": ek,
        "event_key_label": row[8],
        "smc_summary": row[9] or "",
        "trend": row[10] if len(row) > 10 else None,
        "trend_label": (row[11] or "") if len(row) > 11 else "",
        "trend_reason": reason,
        "trend_reason_label": _TREND_REASON_ZH.get(reason, reason or "") if reason else "",
        "level": float(row[12]) if (len(row) > 12 and row[12] is not None) else None,
        "excess_pct": float(row[13]) if (len(row) > 13 and row[13] is not None) else None,
        "is_internal": is_internal,
        "major_resonance_eligible": is_major_resonance_eligible,
    }


def _fetch_events(
    db: Session,
    *,
    trade_date: str,
    market_type: str,
    codes: Sequence[str],
    lookback_days: int = 0,
    period: str = "daily",
) -> Dict[str, Dict[str, Any]]:
    codes_list = [str(c).strip() for c in codes if str(c).strip()]
    if not codes_list:
        return {}
    prd = str(period or "daily").strip().lower()
    if prd not in ("daily", "weekly", "monthly"):
        prd = "daily"
    valid_dates, rank_map = _resolve_trading_window(
        db,
        market_type=market_type,
        trade_date=trade_date,
        lookback_days=lookback_days,
        period=prd,
    )
    if not valid_dates:
        return {}
    stmt = text(
        """
        SELECT id, code, name, market_type, trade_date,
               event_type, direction, event_key, event_key_label, smc_summary,
               trend, trend_label, level, excess_pct, detail
        FROM smc_structure_events
        WHERE trade_date IN :dates
          AND market_type = :mkt
          AND period = :prd
          AND code IN :codes
        """
    ).bindparams(
        bindparam("dates", expanding=True),
        bindparam("codes", expanding=True),
    )
    rows = db.execute(
        stmt, {"dates": valid_dates, "mkt": market_type, "prd": prd, "codes": codes_list}
    ).fetchall()
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        code_s = str(r[1])
        brief = _event_brief(r, rank_map=rank_map)
        prev = out.get(code_s)
        if prev is None or _event_priority(brief) < _event_priority(prev):
            out[code_s] = brief
    return out


def _map_industry(db: Session, stock_codes: Sequence[str]) -> Dict[str, List[str]]:
    """stock_code -> 同花顺(88)行业 board_code 列表（优先对齐有行情记录的同花顺行业）。"""
    codes = [str(c).strip() for c in stock_codes if str(c).strip()]
    if not codes:
        return {}
    mapping: Dict[str, List[str]] = {}
    # 1. 优先限定同花顺 88% 且在 industry_board_historical_quotes 存在行情
    try:
        stmt = text(
            """
            SELECT DISTINCT ic.stock_code, ic.board_code
            FROM industry_board_constituents ic
            WHERE ic.stock_code IN :codes
              AND ic.board_code LIKE '88%'
              AND EXISTS (
                  SELECT 1 FROM industry_board_historical_quotes q
                  WHERE q.board_code = ic.board_code
              )
            ORDER BY ic.stock_code ASC, ic.board_code ASC
            """
        ).bindparams(bindparam("codes", expanding=True))
        for sc, bc in db.execute(stmt, {"codes": codes}).fetchall():
            mapping.setdefault(str(sc), []).append(str(bc))
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass

    if mapping:
        return mapping

    # 2. 兼容轻量测试环境（未建行情表或仅插入成分表时）：优先取 88%，无 88% 时回退全表
    try:
        stmt = text(
            """
            SELECT stock_code, board_code
            FROM industry_board_constituents
            WHERE stock_code IN :codes
            ORDER BY stock_code ASC,
                     CASE WHEN board_code LIKE '88%' THEN 0 ELSE 1 END ASC,
                     board_code ASC
            """
        ).bindparams(bindparam("codes", expanding=True))
        raw_by_stock: Dict[str, List[str]] = {}
        for sc, bc in db.execute(stmt, {"codes": codes}).fetchall():
            raw_by_stock.setdefault(str(sc), []).append(str(bc))
        for sc, bcs in raw_by_stock.items():
            ths = [b for b in bcs if b.startswith("88")]
            mapping[sc] = ths if ths else bcs[:1]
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
    lookback_days: int = 5,
    period: str = "daily",
) -> Dict[str, Any]:
    """为个股列表构造旁路结构事件（默认宽基+同花顺行业开，概念关；支持日/周/月滚动窗口）。"""
    td = str(trade_date or "")[:10]
    codes = [str(c).strip() for c in stock_codes if str(c).strip()]
    lb = max(0, min(20, int(lookback_days or 0)))
    prd = str(period or "daily").strip().lower()
    if prd not in ("daily", "weekly", "monthly"):
        prd = "daily"
    result: Dict[str, Any] = {
        "trade_date": td,
        "period": prd,
        "lookback_days": lb,
        "industry_standard": "ths_88",
        "defaults": {
            "include_index": True,
            "include_industry": True,
            "include_concepts": False,
            "lookback_days": 5 if prd == "daily" else (2 if prd == "weekly" else 1),
        },
        "index_events": [],
        "by_stock": {},
    }
    if not td or not codes:
        return result

    if include_index:
        idx_codes = _index_ts_codes()
        idx_map = _fetch_events(
            db,
            trade_date=td,
            market_type="CN_IDX",
            codes=idx_codes,
            lookback_days=lb,
            period=prd,
        )
        # 按默认宽基顺序独立展示，不硬合并为单一方向
        result["index_events"] = [idx_map[c] for c in idx_codes if c in idx_map]

    ind_map_codes = _map_industry(db, codes) if include_industry else {}
    con_map_codes = _map_concepts(db, codes) if include_concepts else {}

    all_ind = sorted({b for lst in ind_map_codes.values() for b in lst})
    all_con = sorted({b for lst in con_map_codes.values() for b in lst})

    ind_events = (
        _fetch_events(
            db,
            trade_date=td,
            market_type="CN_IND",
            codes=all_ind,
            lookback_days=lb,
            period=prd,
        )
        if all_ind
        else {}
    )
    con_events = (
        _fetch_events(
            db,
            trade_date=td,
            market_type="CN_CON",
            codes=all_con,
            lookback_days=lb,
            period=prd,
        )
        if all_con
        else {}
    )

    for sc in codes:
        entry: Dict[str, Any] = {}
        if include_industry:
            bcs = ind_map_codes.get(sc) or []
            matched_inds = [ind_events[b] for b in bcs if b in ind_events]
            matched_inds.sort(key=_event_priority)
            entry["industry_board_codes"] = bcs
            entry["industry_board_code"] = bcs[0] if bcs else None
            entry["industries"] = matched_inds
            entry["industry"] = matched_inds[0] if matched_inds else None
        if include_concepts:
            bcs = con_map_codes.get(sc) or []
            matched_cons = [con_events[b] for b in bcs if b in con_events]
            matched_cons.sort(key=_event_priority)
            entry["concepts"] = matched_cons
            entry["concept_board_codes"] = bcs
        result["by_stock"][sc] = entry

    return result
