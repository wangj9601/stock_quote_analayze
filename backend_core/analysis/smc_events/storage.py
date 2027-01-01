# -*- coding: utf-8 -*-
"""SMC 结构事件 PostgreSQL 存储与查询层。"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

ALL_EVENT_KEYS = (
    "choch_bullish",
    "choch_bearish",
    "bos_bullish",
    "bos_bearish",
    "structure_shift_unconfirmed",
)

_SORT_COLUMNS = {
    "trade_date": "trade_date",
    "excess_pct": "ABS(COALESCE(excess_pct, 0))",
    "excess_pct_raw": "COALESCE(excess_pct, 0)",
    "code": "code",
    "active_ob_count": "active_ob_count",
    "open_fvg_count": "open_fvg_count",
}


def _is_postgres(db: Session) -> bool:
    try:
        bind = db.get_bind()
        return bind is not None and bind.dialect.name == "postgresql"
    except Exception:
        return True


def _as_iso_date(v: Any) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    s = str(v).strip()[:10]
    return s or None


def _as_date_obj(v: Any) -> Optional[date]:
    s = _as_iso_date(v)
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _serialize_detail(detail: Any) -> str:
    if detail is None:
        return "{}"
    if isinstance(detail, str):
        return detail
    return json.dumps(detail, ensure_ascii=False, default=str)


def _deserialize_detail(raw: Any) -> Dict[str, Any]:
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def _deserialize_zone_list(raw: Any) -> List[Dict[str, Any]]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [z for z in raw if isinstance(z, dict)]
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            return [z for z in parsed if isinstance(z, dict)] if isinstance(parsed, list) else []
        except Exception:
            return []
    return []


def _invert_date_key(s: str) -> Tuple[int, ...]:
    return tuple(-ord(ch) for ch in s)


def _extract_top_zones(
    zones: Sequence[Dict[str, Any]],
    close: Any,
    *,
    allowed_statuses: Sequence[str],
    limit: int = 3,
) -> List[Dict[str, Any]]:
    """按距事件收盘价的真实价距升序（同距离越新越优先）提取最多 limit 个有效区间。"""
    if not zones or limit <= 0:
        return []
    allowed = set(allowed_statuses)
    candidates = [
        z
        for z in zones
        if isinstance(z, dict)
        and z.get("status") in allowed
        and z.get("low") is not None
        and z.get("high") is not None
    ]
    if not candidates:
        return []

    try:
        c = float(close) if close is not None else None
    except (TypeError, ValueError):
        c = None

    def sort_key(z: Dict[str, Any]):
        lo = z.get("low")
        hi = z.get("high")
        if c is not None and lo is not None and hi is not None:
            try:
                lo_f, hi_f = float(lo), float(hi)
                if lo_f > hi_f:
                    lo_f, hi_f = hi_f, lo_f
                if c < lo_f:
                    dist = lo_f - c
                elif c > hi_f:
                    dist = c - hi_f
                else:
                    dist = 0.0
            except (TypeError, ValueError):
                dist = 1e18
        else:
            d_pct = z.get("distance_pct")
            try:
                dist = float(d_pct) if d_pct is not None else 1e18
            except (TypeError, ValueError):
                dist = 1e18
        rec_date = str(z.get("bar_date") or z.get("end_date") or z.get("event_bar_date") or "")
        try:
            rec_idx = int(z.get("bar_index") or 0)
        except (TypeError, ValueError):
            rec_idx = 0
        return (dist, -rec_idx, "" if not rec_date else _invert_date_key(rec_date))

    ordered = sorted(candidates, key=sort_key)[:limit]
    return [
        {
            "direction": z.get("direction"),
            "low": z.get("low"),
            "high": z.get("high"),
            "status": z.get("status"),
            "relevance": z.get("relevance"),
        }
        for z in ordered
    ]


def upsert_smc_events(
    db: Session,
    rows: Sequence[Dict[str, Any]],
    *,
    batch_size: int = 500,
) -> int:
    """批量 upsert SMC 结构事件到 smc_structure_events。"""
    if not rows:
        return 0

    is_pg = _is_postgres(db)
    detail_expr = "CAST(:detail AS jsonb)" if is_pg else ":detail"
    now = datetime.now()

    sql = text(
        f"""
        INSERT INTO smc_structure_events (
            code, name, market_type, period, trade_date,
            event_type, direction, event_key, event_key_label,
            level, level_date, close, excess_pct, buffer_mult, atr,
            trend, trend_label, structure_bias, structure_bias_label, price_adjust,
            active_ob_count, open_fvg_count,
            nearest_ob_direction, nearest_ob_low, nearest_ob_high,
            nearest_fvg_direction, nearest_fvg_low, nearest_fvg_high,
            smc_summary, detail, created_at, updated_at
        ) VALUES (
            :code, :name, :market_type, :period, :trade_date,
            :event_type, :direction, :event_key, :event_key_label,
            :level, :level_date, :close, :excess_pct, :buffer_mult, :atr,
            :trend, :trend_label, :structure_bias, :structure_bias_label, :price_adjust,
            :active_ob_count, :open_fvg_count,
            :nearest_ob_direction, :nearest_ob_low, :nearest_ob_high,
            :nearest_fvg_direction, :nearest_fvg_low, :nearest_fvg_high,
            :smc_summary, {detail_expr}, :created_at, :updated_at
        )
        ON CONFLICT (code, trade_date, market_type, period) DO UPDATE SET
            name = EXCLUDED.name,
            event_type = EXCLUDED.event_type,
            direction = EXCLUDED.direction,
            event_key = EXCLUDED.event_key,
            event_key_label = EXCLUDED.event_key_label,
            level = EXCLUDED.level,
            level_date = EXCLUDED.level_date,
            close = EXCLUDED.close,
            excess_pct = EXCLUDED.excess_pct,
            buffer_mult = EXCLUDED.buffer_mult,
            atr = EXCLUDED.atr,
            trend = EXCLUDED.trend,
            trend_label = EXCLUDED.trend_label,
            structure_bias = EXCLUDED.structure_bias,
            structure_bias_label = EXCLUDED.structure_bias_label,
            price_adjust = EXCLUDED.price_adjust,
            active_ob_count = EXCLUDED.active_ob_count,
            open_fvg_count = EXCLUDED.open_fvg_count,
            nearest_ob_direction = EXCLUDED.nearest_ob_direction,
            nearest_ob_low = EXCLUDED.nearest_ob_low,
            nearest_ob_high = EXCLUDED.nearest_ob_high,
            nearest_fvg_direction = EXCLUDED.nearest_fvg_direction,
            nearest_fvg_low = EXCLUDED.nearest_fvg_low,
            nearest_fvg_high = EXCLUDED.nearest_fvg_high,
            smc_summary = EXCLUDED.smc_summary,
            detail = EXCLUDED.detail,
            updated_at = EXCLUDED.updated_at
        """
    )

    payloads: List[Dict[str, Any]] = []
    for r in rows:
        td = _as_date_obj(r.get("trade_date")) if is_pg else _as_iso_date(r.get("trade_date"))
        ld = _as_date_obj(r.get("level_date")) if is_pg else _as_iso_date(r.get("level_date"))
        payloads.append(
            {
                "code": str(r.get("code") or ""),
                "name": str(r.get("name") or "")[:200],
                "market_type": str(r.get("market_type") or "CN"),
                "period": str(r.get("period") or "daily"),
                "trade_date": td,
                "event_type": str(r.get("event_type") or ""),
                "direction": str(r.get("direction") or ""),
                "event_key": str(r.get("event_key") or ""),
                "event_key_label": r.get("event_key_label"),
                "level": r.get("level"),
                "level_date": ld,
                "close": r.get("close"),
                "excess_pct": r.get("excess_pct"),
                "buffer_mult": r.get("buffer_mult"),
                "atr": r.get("atr"),
                "trend": r.get("trend"),
                "trend_label": r.get("trend_label"),
                "structure_bias": r.get("structure_bias"),
                "structure_bias_label": r.get("structure_bias_label"),
                "price_adjust": str(r.get("price_adjust") or "none"),
                "active_ob_count": int(r.get("active_ob_count") or 0),
                "open_fvg_count": int(r.get("open_fvg_count") or 0),
                "nearest_ob_direction": r.get("nearest_ob_direction"),
                "nearest_ob_low": r.get("nearest_ob_low"),
                "nearest_ob_high": r.get("nearest_ob_high"),
                "nearest_fvg_direction": r.get("nearest_fvg_direction"),
                "nearest_fvg_low": r.get("nearest_fvg_low"),
                "nearest_fvg_high": r.get("nearest_fvg_high"),
                "smc_summary": r.get("smc_summary"),
                "detail": _serialize_detail(r.get("detail")),
                "created_at": now,
                "updated_at": now,
            }
        )

    for i in range(0, len(payloads), max(1, int(batch_size))):
        db.execute(sql, payloads[i : i + batch_size])
    return len(payloads)


def delete_stale_smc_events(
    db: Session,
    *,
    trade_date: str,
    market_type: str = "CN",
    period: str = "daily",
    keep_codes: Sequence[str] = (),
    scope_codes: Optional[Sequence[str]] = None,
) -> int:
    """删除同一交易日作用域内本次未再命中的旧记录，确保重跑严格幂等。"""
    is_pg = _is_postgres(db)
    td_val: Any = _as_date_obj(trade_date) if is_pg else _as_iso_date(trade_date)
    keep_set = {str(c) for c in (keep_codes or []) if c}

    if scope_codes is not None:
        scope_list = [str(c) for c in scope_codes if c]
        if not scope_list:
            return 0
        to_delete = [c for c in scope_list if c not in keep_set]
        if not to_delete:
            return 0
        deleted = 0
        stmt = text(
            """
            DELETE FROM smc_structure_events
            WHERE trade_date = :td
              AND market_type = :mkt
              AND period = :prd
              AND code IN :codes
            """
        ).bindparams(bindparam("codes", expanding=True))
        for i in range(0, len(to_delete), 1000):
            res = db.execute(
                stmt,
                {
                    "td": td_val,
                    "mkt": market_type,
                    "prd": period,
                    "codes": to_delete[i : i + 1000],
                },
            )
            deleted += int(res.rowcount or 0)
        return deleted

    # 全市场作用域
    if not keep_set:
        res = db.execute(
            text(
                """
                DELETE FROM smc_structure_events
                WHERE trade_date = :td
                  AND market_type = :mkt
                  AND period = :prd
                """
            ),
            {"td": td_val, "mkt": market_type, "prd": period},
        )
        return int(res.rowcount or 0)

    keep_list = sorted(keep_set)
    stmt = text(
        """
        DELETE FROM smc_structure_events
        WHERE trade_date = :td
          AND market_type = :mkt
          AND period = :prd
          AND code NOT IN :keep_codes
        """
    ).bindparams(bindparam("keep_codes", expanding=True))
    res = db.execute(
        stmt,
        {"td": td_val, "mkt": market_type, "prd": period, "keep_codes": keep_list},
    )
    return int(res.rowcount or 0)


_WATCHLIST_MARKET_TYPE = "WATCHLIST"
_WATCHLIST_BASE_MARKETS = ("CN", "HK")


def _is_watchlist_market(market_type: Optional[str]) -> bool:
    return str(market_type or "").strip().upper() == _WATCHLIST_MARKET_TYPE


def _normalize_watchlist_code(raw: Any) -> str:
    s = str(raw or "").strip().upper()
    if not s:
        return ""
    if "." in s:
        head, tail = s.rsplit(".", 1)
        if tail in ("SH", "SZ", "BJ", "HK") and head:
            s = head
    if s.startswith(("SH", "SZ", "BJ", "HK")) and len(s) > 2:
        rest = s[2:]
        if rest.isdigit():
            s = rest
    return s


def _load_system_watchlist_codes(db: Session) -> List[str]:
    """查询系统全部用户的去重自选股代码（兼容前缀/后缀格式）。"""
    try:
        rows = db.execute(
            text(
                "SELECT DISTINCT stock_code FROM watchlist "
                "WHERE stock_code IS NOT NULL AND TRIM(stock_code) <> ''"
            )
        ).fetchall()
    except Exception as exc:
        logger.warning("查询系统自选股代码失败: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass
        return []
    codes = set()
    for r in rows:
        raw = str(r[0] or "").strip().upper()
        if not raw:
            continue
        norm = _normalize_watchlist_code(raw)
        if norm:
            codes.add(norm)
        if raw != norm:
            codes.add(raw)
    return sorted(codes)


def _latest_event_date(
    db: Session,
    *,
    market_type: str = "CN",
    period: str = "daily",
    watchlist_codes: Optional[Sequence[str]] = None,
) -> Optional[str]:
    if _is_watchlist_market(market_type):
        wl = list(watchlist_codes) if watchlist_codes is not None else _load_system_watchlist_codes(db)
        if not wl:
            return None
        stmt = text(
            """
            SELECT MAX(trade_date)
            FROM smc_structure_events
            WHERE market_type IN :mkts
              AND period = :prd
              AND code IN :wl_codes
            """
        ).bindparams(
            bindparam("mkts", expanding=True),
            bindparam("wl_codes", expanding=True),
        )
        val = db.execute(
            stmt,
            {"mkts": list(_WATCHLIST_BASE_MARKETS), "prd": period, "wl_codes": wl},
        ).scalar()
        return _as_iso_date(val)

    val = db.execute(
        text(
            """
            SELECT MAX(trade_date)
            FROM smc_structure_events
            WHERE market_type = :mkt AND period = :prd
            """
        ),
        {"mkt": market_type, "prd": period},
    ).scalar()
    return _as_iso_date(val)


def _build_where_clause(
    *,
    is_pg: bool,
    market_type: str,
    period: str,
    start_date: Optional[str],
    end_date: Optional[str],
    code_or_name: Optional[str],
    event_type: Optional[str],
    direction: Optional[str],
    event_keys: Optional[Sequence[str]],
    trend: Optional[str],
    price_adjust: Optional[str],
    exclude_st: bool,
    trade_grade: bool = False,
    min_abs_excess_pct: Optional[float] = None,
    include_bos_continuation: bool = False,
    only_grade_s: bool = False,
    watchlist_codes: Optional[Sequence[str]] = None,
) -> Tuple[str, Dict[str, Any], List[Any]]:
    clauses: List[str] = ["period = :prd"]
    params: Dict[str, Any] = {"prd": period}
    expanding_binds: List[Any] = []

    if _is_watchlist_market(market_type):
        wl = [str(c).strip() for c in (watchlist_codes or []) if str(c).strip()]
        if not wl:
            clauses.append("1 = 0")
        else:
            clauses.append("market_type IN :wl_mkts")
            clauses.append("code IN :wl_codes")
            params["wl_mkts"] = list(_WATCHLIST_BASE_MARKETS)
            params["wl_codes"] = wl
            expanding_binds.append(bindparam("wl_mkts", expanding=True))
            expanding_binds.append(bindparam("wl_codes", expanding=True))
    else:
        clauses.append("market_type = :mkt")
        params["mkt"] = market_type

    if start_date:
        clauses.append("trade_date >= :start_date")
        params["start_date"] = _as_date_obj(start_date) if is_pg else start_date
    if end_date:
        clauses.append("trade_date <= :end_date")
        params["end_date"] = _as_date_obj(end_date) if is_pg else end_date

    kw = (code_or_name or "").strip()
    if kw:
        if is_pg:
            clauses.append("(code ILIKE :kw OR COALESCE(name, '') ILIKE :kw)")
        else:
            clauses.append("(LOWER(code) LIKE LOWER(:kw) OR LOWER(COALESCE(name, '')) LIKE LOWER(:kw))")
        params["kw"] = f"%{kw}%"

    et = (event_type or "").strip().lower()
    if et in ("choch", "bos"):
        clauses.append("event_type = :event_type")
        params["event_type"] = et

    d = (direction or "").strip().lower()
    if d in ("bullish", "bearish"):
        clauses.append("direction = :direction")
        params["direction"] = d

    ek_list = [str(k).strip() for k in (event_keys or []) if str(k).strip()]
    if ek_list:
        clauses.append("event_key IN :event_keys")
        params["event_keys"] = ek_list
        expanding_binds.append(bindparam("event_keys", expanding=True))

    tr = (trend or "").strip().lower()
    if tr:
        clauses.append("trend = :trend")
        params["trend"] = tr

    pa = (price_adjust or "").strip().lower()
    if pa in ("qfq", "none"):
        clauses.append("price_adjust = :price_adjust")
        params["price_adjust"] = pa

    if exclude_st:
        clauses.append(
            "(name IS NULL OR (UPPER(name) NOT LIKE '%ST%' AND name NOT LIKE '%退%'))"
        )

    if trade_grade:
        from backend_core.analysis.smc_events.trade_grade import (
            DEFAULT_INCLUDE_BOS_CONTINUATION,
            DEFAULT_MIN_ABS_EXCESS_PCT,
            trade_grade_sql_predicates,
        )

        tg_sql, tg_params = trade_grade_sql_predicates(
            min_abs_excess_pct=(
                float(min_abs_excess_pct)
                if min_abs_excess_pct is not None
                else DEFAULT_MIN_ABS_EXCESS_PCT
            ),
            include_bos_continuation=bool(
                include_bos_continuation
                if include_bos_continuation is not None
                else DEFAULT_INCLUDE_BOS_CONTINUATION
            ),
            only_grade_s=bool(only_grade_s),
            is_pg=is_pg,
        )
        clauses.append(f"({tg_sql})")
        params.update(tg_params)

    return " AND ".join(clauses), params, expanding_binds


def _attach_prior_sweeps_for_items(
    db: Session,
    items: Sequence[Dict[str, Any]],
    *,
    market_type: str,
    period: str,
    lookback_days: int,
    is_pg: bool,
) -> None:
    """批量从 smc_liquidity_sweeps 加载前置同向扫单，就地挂载到 item['recent_sweep']。

    表缺失或查询异常时静默降级，不阻塞交易级主列表。
    """
    if not items:
        return
    codes = sorted({str(it.get("code") or "").strip() for it in items if str(it.get("code") or "").strip()})
    dates = [_as_date_obj(it.get("trade_date")) for it in items]
    valid_dates = [d for d in dates if d is not None]
    if not codes or not valid_dates:
        return
    lookback = max(0, int(lookback_days))
    d0 = min(valid_dates) - timedelta(days=lookback)
    d1 = max(valid_dates)
    try:
        is_wl = _is_watchlist_market(market_type)
        mkt_clause = "market_type IN :mkts" if is_wl else "market_type = :mkt"
        stmt = text(
            f"""
            SELECT code, trade_date, direction, pool_side, pool_kind,
                   pool_price, pool_date, penetration_pct
            FROM smc_liquidity_sweeps
            WHERE {mkt_clause}
              AND period = :prd
              AND code IN :codes
              AND trade_date >= :d0
              AND trade_date <= :d1
            ORDER BY trade_date DESC
            """
        )
        if is_wl:
            stmt = stmt.bindparams(
                bindparam("mkts", expanding=True),
                bindparam("codes", expanding=True),
            )
            exec_params: Dict[str, Any] = {
                "mkts": list(_WATCHLIST_BASE_MARKETS),
                "prd": period,
                "codes": codes,
                "d0": d0 if is_pg else d0.isoformat(),
                "d1": d1 if is_pg else d1.isoformat(),
            }
        else:
            stmt = stmt.bindparams(bindparam("codes", expanding=True))
            exec_params = {
                "mkt": market_type,
                "prd": period,
                "codes": codes,
                "d0": d0 if is_pg else d0.isoformat(),
                "d1": d1 if is_pg else d1.isoformat(),
            }
        rows = db.execute(stmt, exec_params).fetchall()
    except Exception as exc:
        logger.debug("加载前置扫单失败，跳过 S 级共振关联: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass
        return

    by_key: Dict[Tuple[str, str], List[Tuple[date, Dict[str, Any]]]] = {}
    for r in rows:
        code_s = str(r[0] or "").strip()
        sd = _as_date_obj(r[1])
        sdir = str(r[2] or "").strip().lower()
        if not code_s or sd is None or sdir not in ("bullish", "bearish"):
            continue
        by_key.setdefault((code_s, sdir), []).append(
            (
                sd,
                {
                    "trade_date": sd.isoformat(),
                    "direction": sdir,
                    "pool_side": r[3],
                    "pool_kind": r[4],
                    "pool_price": r[5],
                    "pool_date": _as_iso_date(r[6]),
                    "penetration_pct": r[7],
                },
            )
        )

    for it in items:
        code_s = str(it.get("code") or "").strip()
        sdir = str(it.get("direction") or "").strip().lower()
        ed = _as_date_obj(it.get("trade_date"))
        if not code_s or ed is None:
            continue
        cands = by_key.get((code_s, sdir)) or []
        for sd, payload in cands:
            delta = (ed - sd).days
            if 0 <= delta <= lookback:
                it["recent_sweep"] = payload
                break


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
    "pivots_lt_4": "摆动点不足",
    "no_labels": "无有效标注",
}

_BIAS_ZH: Dict[str, str] = {
    "bullish": "看涨",
    "bearish": "看跌",
    "neutral": "中性",
}


def _deserialize_json_obj(raw: Any) -> Dict[str, Any]:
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


def _deserialize_json_list(raw: Any) -> List[Any]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return raw
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="ignore")
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return []
        try:
            obj = json.loads(s)
            return obj if isinstance(obj, list) else []
        except Exception:
            return []
    return []


def _extract_structure_context(
    *,
    trend_meta: Dict[str, Any],
    points: Sequence[Any],
    last_event: Dict[str, Any],
    params: Dict[str, Any],
    trade_date: Optional[str] = None,
    max_chain: int = 6,
) -> Dict[str, Any]:
    """从 detail 子字段提取结构依据：原因、仅已确认的结构链、破位语境及主/内部标记。"""
    reason = str(trend_meta.get("reason") or "").strip() or None
    reason_label = _TREND_REASON_ZH.get(reason, reason or "") if reason else ""

    raw_bias = str(last_event.get("structure_bias") or "").strip().lower()
    break_bias = raw_bias if raw_bias in _BIAS_ZH else None
    break_bias_label = _BIAS_ZH.get(break_bias, "") if break_bias else ""

    is_internal_raw = last_event.get("is_internal")
    is_internal: Optional[bool] = (
        bool(is_internal_raw) if is_internal_raw is not None else None
    )

    # 仅拼接已完成右侧确认的摆动点标签，避免将当日未确认极值写进依据
    confirm_right = 2
    try:
        if params.get("confirm_right") is not None:
            confirm_right = max(0, int(params["confirm_right"]))
    except (TypeError, ValueError):
        confirm_right = 2

    bar_index: Optional[int] = None
    try:
        if last_event.get("bar_index") is not None:
            bar_index = int(last_event["bar_index"])
    except (TypeError, ValueError):
        bar_index = None

    td_s = str(trade_date or "")[:10]
    confirmed_labels: List[str] = []
    for p in points or []:
        if not isinstance(p, dict):
            continue
        st = str(p.get("structure") or "").strip()
        if st not in ("HH", "HL", "LH", "LL"):
            continue
        p_idx = p.get("index")
        if bar_index is not None and p_idx is not None:
            try:
                if int(p_idx) + confirm_right >= bar_index:
                    continue
            except (TypeError, ValueError):
                pass
        elif td_s:
            p_date = str(p.get("date") or "")[:10]
            if p_date and p_date >= td_s:
                continue
        confirmed_labels.append(st)

    chain = "→".join(confirmed_labels[-max(1, int(max_chain)) :]) if confirmed_labels else ""
    sample_bars: Optional[int] = None
    design_window: Optional[int] = None
    try:
        if params.get("sample_bars") is not None:
            sample_bars = int(params["sample_bars"])
    except (TypeError, ValueError):
        sample_bars = None
    try:
        if params.get("design_window") is not None:
            design_window = int(params["design_window"])
        elif params.get("max_bars") is not None:
            design_window = int(params["max_bars"])
    except (TypeError, ValueError):
        design_window = None
    return {
        "trend_reason": reason,
        "trend_reason_label": reason_label,
        "confirmed_structure_chain": chain,
        "break_context_bias": break_bias,
        "break_context_bias_label": break_bias_label,
        "is_internal": is_internal,
        "sample_bars": sample_bars,
        "design_window": design_window,
    }


def _row_to_item(
    r: Any,
    *,
    include_detail: bool = False,
    include_zone_preview: bool = False,
    zone_preview_limit: int = 3,
) -> Dict[str, Any]:
    m = r._mapping if hasattr(r, "_mapping") else r
    item: Dict[str, Any] = {
        "id": int(m["id"]),
        "code": str(m["code"]),
        "name": m["name"] or "",
        "market_type": m["market_type"],
        "period": m["period"],
        "trade_date": _as_iso_date(m["trade_date"]),
        "event_type": m["event_type"],
        "direction": m["direction"],
        "event_key": m["event_key"],
        "event_key_label": m["event_key_label"] or "",
        "level": m["level"],
        "level_date": _as_iso_date(m["level_date"]),
        "close": m["close"],
        "excess_pct": m["excess_pct"],
        "buffer_mult": m["buffer_mult"],
        "atr": m["atr"],
        "trend": m["trend"],
        "trend_label": m["trend_label"] or "",
        "structure_bias": m["structure_bias"],
        "structure_bias_label": m["structure_bias_label"] or "",
        "price_adjust": m["price_adjust"],
        "active_ob_count": int(m["active_ob_count"] or 0),
        "open_fvg_count": int(m["open_fvg_count"] or 0),
        "nearest_ob_direction": m["nearest_ob_direction"],
        "nearest_ob_low": m["nearest_ob_low"],
        "nearest_ob_high": m["nearest_ob_high"],
        "nearest_fvg_direction": m["nearest_fvg_direction"],
        "nearest_fvg_low": m["nearest_fvg_low"],
        "nearest_fvg_high": m["nearest_fvg_high"],
        "smc_summary": m["smc_summary"] or "",
        "updated_at": m["updated_at"].isoformat(timespec="seconds")
        if hasattr(m["updated_at"], "isoformat")
        else (str(m["updated_at"]) if m["updated_at"] is not None else None),
    }
    parsed_detail: Optional[Dict[str, Any]] = None
    if include_detail:
        parsed_detail = _deserialize_detail(m["detail"])
        item["detail"] = parsed_detail

    # 提取趋势原因、仅已确认的结构链、破位语境与主/内部标记
    has_ctx_cols = any(
        k in m
        for k in ("detail_trend_meta", "detail_points", "detail_last_event", "detail_params")
    )
    if has_ctx_cols or parsed_detail is not None or "detail" in m:
        if has_ctx_cols:
            t_meta = _deserialize_json_obj(m["detail_trend_meta"] if "detail_trend_meta" in m else None)
            pts = _deserialize_json_list(m["detail_points"] if "detail_points" in m else None)
            le = _deserialize_json_obj(m["detail_last_event"] if "detail_last_event" in m else None)
            prms = _deserialize_json_obj(m["detail_params"] if "detail_params" in m else None)
        else:
            if parsed_detail is None:
                parsed_detail = _deserialize_detail(m["detail"])
            t_meta = parsed_detail.get("trend_meta") if isinstance(parsed_detail.get("trend_meta"), dict) else {}
            pts = parsed_detail.get("points") if isinstance(parsed_detail.get("points"), list) else []
            le = parsed_detail.get("last_event") if isinstance(parsed_detail.get("last_event"), dict) else {}
            prms = parsed_detail.get("params") if isinstance(parsed_detail.get("params"), dict) else {}
        item.update(
            _extract_structure_context(
                trend_meta=t_meta,
                points=pts,
                last_event=le,
                params=prms,
                trade_date=item.get("trade_date"),
            )
        )

    if include_zone_preview:
        raw_obs: Any = None
        raw_fvgs: Any = None
        if "detail_order_blocks" in m or "detail_fvgs" in m:
            raw_obs = m["detail_order_blocks"] if "detail_order_blocks" in m else None
            raw_fvgs = m["detail_fvgs"] if "detail_fvgs" in m else None
        elif "detail" in m:
            if parsed_detail is None:
                parsed_detail = _deserialize_detail(m["detail"])
            raw_obs = parsed_detail.get("order_blocks")
            raw_fvgs = parsed_detail.get("fvgs")

        active_obs = _extract_top_zones(
            _deserialize_zone_list(raw_obs),
            item["close"],
            allowed_statuses=("active",),
            limit=zone_preview_limit,
        )
        if (
            not active_obs
            and item["active_ob_count"] > 0
            and item["nearest_ob_low"] is not None
            and item["nearest_ob_high"] is not None
        ):
            active_obs = [
                {
                    "direction": item["nearest_ob_direction"],
                    "low": item["nearest_ob_low"],
                    "high": item["nearest_ob_high"],
                    "status": "active",
                    "relevance": None,
                }
            ]

        open_fvgs = _extract_top_zones(
            _deserialize_zone_list(raw_fvgs),
            item["close"],
            allowed_statuses=("open", "partial"),
            limit=zone_preview_limit,
        )
        if (
            not open_fvgs
            and item["open_fvg_count"] > 0
            and item["nearest_fvg_low"] is not None
            and item["nearest_fvg_high"] is not None
        ):
            open_fvgs = [
                {
                    "direction": item["nearest_fvg_direction"],
                    "low": item["nearest_fvg_low"],
                    "high": item["nearest_fvg_high"],
                    "status": "open",
                    "relevance": None,
                }
            ]

        item["active_obs"] = active_obs
        item["open_fvgs"] = open_fvgs
    return item


def query_smc_events(
    db: Session,
    *,
    trade_date: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    code_or_name: Optional[str] = None,
    event_type: Optional[str] = None,
    direction: Optional[str] = None,
    event_keys: Optional[Sequence[str]] = None,
    trend: Optional[str] = None,
    price_adjust: Optional[str] = None,
    exclude_st: bool = False,
    trade_grade: bool = False,
    min_abs_excess_pct: Optional[float] = None,
    include_bos_continuation: bool = False,
    only_grade_s: bool = False,
    market_type: str = "CN",
    period: str = "daily",
    sort_by: str = "trade_date",
    sort_order: str = "desc",
    page: int = 1,
    page_size: int = 50,
) -> Dict[str, Any]:
    """分页查询事件列表，并返回同口径（不含 event_key 单项切换）的分布统计。"""
    is_pg = _is_postgres(db)
    wl_codes: Optional[List[str]] = (
        _load_system_watchlist_codes(db) if _is_watchlist_market(market_type) else None
    )
    latest_date = _latest_event_date(
        db,
        market_type=market_type,
        period=period,
        watchlist_codes=wl_codes,
    )

    eff_start = _as_iso_date(start_date)
    eff_end = _as_iso_date(end_date)
    td = _as_iso_date(trade_date)
    if td:
        eff_start = td
        eff_end = td
    elif not eff_start and not eff_end and latest_date:
        eff_start = latest_date
        eff_end = latest_date

    where_sql, params, binds = _build_where_clause(
        is_pg=is_pg,
        market_type=market_type,
        period=period,
        start_date=eff_start,
        end_date=eff_end,
        code_or_name=code_or_name,
        event_type=event_type,
        direction=direction,
        event_keys=event_keys,
        trend=trend,
        price_adjust=price_adjust,
        exclude_st=exclude_st,
        trade_grade=trade_grade,
        min_abs_excess_pct=min_abs_excess_pct,
        include_bos_continuation=include_bos_continuation,
        only_grade_s=only_grade_s,
        watchlist_codes=wl_codes,
    )

    # 概览统计：忽略 event_keys 本身过滤，以便用户在管理端点击胶囊切换时仍能看到 5 类总数
    # 交易级开启时统计也走交易级口径，避免胶囊与列表口径分裂
    summary_where, summary_params, summary_binds = _build_where_clause(
        is_pg=is_pg,
        market_type=market_type,
        period=period,
        start_date=eff_start,
        end_date=eff_end,
        code_or_name=code_or_name,
        event_type=event_type,
        direction=direction,
        event_keys=None,
        trend=trend,
        price_adjust=price_adjust,
        exclude_st=exclude_st,
        trade_grade=trade_grade,
        min_abs_excess_pct=min_abs_excess_pct,
        include_bos_continuation=include_bos_continuation,
        only_grade_s=only_grade_s,
        watchlist_codes=wl_codes,
    )

    count_stmt = text(f"SELECT COUNT(*) FROM smc_structure_events WHERE {where_sql}")
    if binds:
        count_stmt = count_stmt.bindparams(*binds)
    total = int(db.execute(count_stmt, params).scalar() or 0)

    summary_stmt = text(
        f"""
        SELECT event_key, direction, COUNT(*) AS cnt
        FROM smc_structure_events
        WHERE {summary_where}
        GROUP BY event_key, direction
        """
    )
    if summary_binds:
        summary_stmt = summary_stmt.bindparams(*summary_binds)
    summary_rows = db.execute(summary_stmt, summary_params).fetchall()

    by_event_key: Dict[str, int] = {k: 0 for k in ALL_EVENT_KEYS}
    bullish_count = 0
    bearish_count = 0
    summary_total = 0
    for ek, dr, cnt in summary_rows:
        c = int(cnt or 0)
        summary_total += c
        if ek in by_event_key:
            by_event_key[ek] += c
        else:
            by_event_key[str(ek)] = by_event_key.get(str(ek), 0) + c
        if dr == "bullish":
            bullish_count += c
        elif dr == "bearish":
            bearish_count += c

    sort_col = _SORT_COLUMNS.get(str(sort_by or "").strip(), "trade_date")
    sort_dir = "ASC" if str(sort_order or "").strip().lower() == "asc" else "DESC"
    order_clause = f"{sort_col} {sort_dir}, trade_date DESC, code ASC"

    pg = max(1, int(page))
    ps = max(1, min(200, int(page_size)))
    offset = (pg - 1) * ps

    zone_preview_cols = (
        "detail->'order_blocks' AS detail_order_blocks, detail->'fvgs' AS detail_fvgs, "
        "detail->'trend_meta' AS detail_trend_meta, detail->'points' AS detail_points, "
        "detail->'last_event' AS detail_last_event, detail->'params' AS detail_params,"
        if is_pg
        else "detail,"
    )
    list_stmt = text(
        f"""
        SELECT
            id, code, name, market_type, period, trade_date,
            event_type, direction, event_key, event_key_label,
            level, level_date, close, excess_pct, buffer_mult, atr,
            trend, trend_label, structure_bias, structure_bias_label, price_adjust,
            active_ob_count, open_fvg_count,
            nearest_ob_direction, nearest_ob_low, nearest_ob_high,
            nearest_fvg_direction, nearest_fvg_low, nearest_fvg_high,
            {zone_preview_cols}
            smc_summary, updated_at
        FROM smc_structure_events
        WHERE {where_sql}
        ORDER BY {order_clause}
        LIMIT :limit OFFSET :offset
        """
    )
    if binds:
        list_stmt = list_stmt.bindparams(*binds)
    rows = db.execute(list_stmt, {**params, "limit": ps, "offset": offset}).fetchall()
    items = [_row_to_item(r, include_detail=False, include_zone_preview=True) for r in rows]
    if trade_grade:
        from backend_core.analysis.smc_events.trade_grade import (
            DEFAULT_MIN_ABS_EXCESS_PCT,
            DEFAULT_SWEEP_LOOKBACK_DAYS,
            GRADE_S,
            enrich_trade_grade,
        )

        _attach_prior_sweeps_for_items(
            db,
            items,
            market_type=market_type,
            period=period,
            lookback_days=DEFAULT_SWEEP_LOOKBACK_DAYS,
            is_pg=is_pg,
        )
        min_ex = (
            float(min_abs_excess_pct)
            if min_abs_excess_pct is not None
            else DEFAULT_MIN_ABS_EXCESS_PCT
        )
        allowed = (GRADE_S,) if only_grade_s else None
        enriched: List[Dict[str, Any]] = []
        for it in items:
            eg = enrich_trade_grade(
                it,
                min_abs_excess_pct=min_ex,
                allowed_grades=allowed,
                include_bos_continuation=(False if only_grade_s else include_bos_continuation),
            )
            row_out = eg or it
            row_out.pop("recent_sweep", None)
            enriched.append(row_out)
        items = enriched

    return {
        "items": items,
        "total": total,
        "page": pg,
        "page_size": ps,
        "latest_trade_date": latest_date,
        "effective_start_date": eff_start,
        "effective_end_date": eff_end,
        "trade_grade": bool(trade_grade),
        "include_bos_continuation": bool(include_bos_continuation),
        "only_grade_s": bool(only_grade_s),
        "summary": {
            "total": summary_total,
            "bullish": bullish_count,
            "bearish": bearish_count,
            "by_event_key": by_event_key,
        },
    }


def get_smc_event_detail(db: Session, event_id: int) -> Optional[Dict[str, Any]]:
    row = db.execute(
        text(
            """
            SELECT
                id, code, name, market_type, period, trade_date,
                event_type, direction, event_key, event_key_label,
                level, level_date, close, excess_pct, buffer_mult, atr,
                trend, trend_label, structure_bias, structure_bias_label, price_adjust,
                active_ob_count, open_fvg_count,
                nearest_ob_direction, nearest_ob_low, nearest_ob_high,
                nearest_fvg_direction, nearest_fvg_low, nearest_fvg_high,
                smc_summary, detail, updated_at
            FROM smc_structure_events
            WHERE id = :eid
            LIMIT 1
            """
        ),
        {"eid": int(event_id)},
    ).fetchone()
    if not row:
        return None
    return _row_to_item(row, include_detail=True)


def list_smc_events_for_symbol(
    db: Session,
    *,
    code: str,
    market_type: str = "CN",
    period: str = "daily",
    asof: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    limit: int = 120,
) -> Dict[str, Any]:
    """分析页：精确 code 查询历史事件 + 可选 asof 当日事件。"""
    code_s = str(code or "").strip()
    mkt = str(market_type or "CN").strip().upper() or "CN"
    prd = str(period or "daily").strip().lower() or "daily"
    asof_s = _as_iso_date(asof)
    start_s = _as_iso_date(start_date)
    end_s = _as_iso_date(end_date) or asof_s
    lim = max(1, min(500, int(limit or 120)))

    is_pg = _is_postgres(db)
    clauses = ["market_type = :mkt", "period = :prd", "code = :code"]
    params: Dict[str, Any] = {"mkt": mkt, "prd": prd, "code": code_s}
    if start_s:
        clauses.append("trade_date >= :start_date")
        params["start_date"] = _as_date_obj(start_s) if is_pg else start_s
    if end_s:
        clauses.append("trade_date <= :end_date")
        params["end_date"] = _as_date_obj(end_s) if is_pg else end_s
    where_sql = " AND ".join(clauses)

    hist_stmt = text(
        f"""
        SELECT
            id, code, name, market_type, period, trade_date,
            event_type, direction, event_key, event_key_label,
            level, level_date, close, excess_pct, buffer_mult, atr,
            trend, trend_label, structure_bias, structure_bias_label, price_adjust,
            active_ob_count, open_fvg_count,
            nearest_ob_direction, nearest_ob_low, nearest_ob_high,
            nearest_fvg_direction, nearest_fvg_low, nearest_fvg_high,
            smc_summary, updated_at
        FROM smc_structure_events
        WHERE {where_sql}
        ORDER BY trade_date DESC, id DESC
        LIMIT :lim
        """
    )
    history_rows = db.execute(hist_stmt, {**params, "lim": lim}).fetchall()
    history = [_row_to_item(r, include_detail=False) for r in history_rows]

    asof_event = None
    if asof_s:
        for item in history:
            if str(item.get("trade_date") or "")[:10] == asof_s:
                asof_event = item
                break
        if asof_event is None:
            one = db.execute(
                text(
                    """
                    SELECT
                        id, code, name, market_type, period, trade_date,
                        event_type, direction, event_key, event_key_label,
                        level, level_date, close, excess_pct, buffer_mult, atr,
                        trend, trend_label, structure_bias, structure_bias_label, price_adjust,
                        active_ob_count, open_fvg_count,
                        nearest_ob_direction, nearest_ob_low, nearest_ob_high,
                        nearest_fvg_direction, nearest_fvg_low, nearest_fvg_high,
                        smc_summary, updated_at
                    FROM smc_structure_events
                    WHERE market_type = :mkt AND period = :prd AND code = :code
                      AND trade_date = :td
                    LIMIT 1
                    """
                ),
                {
                    "mkt": mkt,
                    "prd": prd,
                    "code": code_s,
                    "td": _as_date_obj(asof_s) if is_pg else asof_s,
                },
            ).fetchone()
            if one:
                asof_event = _row_to_item(one, include_detail=False)

    return {
        "code": code_s,
        "market_type": mkt,
        "period": prd,
        "asof": asof_s,
        "asof_event": asof_event,
        "asof_source": "db" if asof_event else "none",
        "history": history,
        "history_count": len(history),
        "start_date": start_s,
        "end_date": end_s,
    }


def list_available_event_dates(
    db: Session,
    *,
    market_type: str = "CN",
    period: str = "daily",
    limit: int = 60,
) -> List[Dict[str, Any]]:
    lim = max(1, min(365, int(limit)))
    if _is_watchlist_market(market_type):
        wl_codes = _load_system_watchlist_codes(db)
        if not wl_codes:
            return []
        stmt = text(
            """
            SELECT trade_date,
                   COUNT(*) AS total,
                   SUM(CASE WHEN direction = 'bullish' THEN 1 ELSE 0 END) AS bullish,
                   SUM(CASE WHEN direction = 'bearish' THEN 1 ELSE 0 END) AS bearish,
                   SUM(CASE WHEN event_type = 'choch' THEN 1 ELSE 0 END) AS choch
            FROM smc_structure_events
            WHERE market_type IN :mkts
              AND period = :prd
              AND code IN :wl_codes
            GROUP BY trade_date
            ORDER BY trade_date DESC
            LIMIT :lim
            """
        ).bindparams(
            bindparam("mkts", expanding=True),
            bindparam("wl_codes", expanding=True),
        )
        rows = db.execute(
            stmt,
            {
                "mkts": list(_WATCHLIST_BASE_MARKETS),
                "prd": period,
                "wl_codes": wl_codes,
                "lim": lim,
            },
        ).fetchall()
    else:
        rows = db.execute(
            text(
                """
                SELECT trade_date,
                       COUNT(*) AS total,
                       SUM(CASE WHEN direction = 'bullish' THEN 1 ELSE 0 END) AS bullish,
                       SUM(CASE WHEN direction = 'bearish' THEN 1 ELSE 0 END) AS bearish,
                       SUM(CASE WHEN event_type = 'choch' THEN 1 ELSE 0 END) AS choch
                FROM smc_structure_events
                WHERE market_type = :mkt AND period = :prd
                GROUP BY trade_date
                ORDER BY trade_date DESC
                LIMIT :lim
                """
            ),
            {"mkt": market_type, "prd": period, "lim": lim},
        ).fetchall()
    return [
        {
            "trade_date": _as_iso_date(r[0]),
            "total": int(r[1] or 0),
            "bullish": int(r[2] or 0),
            "bearish": int(r[3] or 0),
            "choch": int(r[4] or 0),
        }
        for r in rows
    ]


def export_smc_events_rows(
    db: Session,
    *,
    trade_date: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    code_or_name: Optional[str] = None,
    event_type: Optional[str] = None,
    direction: Optional[str] = None,
    event_keys: Optional[Sequence[str]] = None,
    trend: Optional[str] = None,
    price_adjust: Optional[str] = None,
    exclude_st: bool = False,
    trade_grade: bool = False,
    min_abs_excess_pct: Optional[float] = None,
    include_bos_continuation: bool = False,
    only_grade_s: bool = False,
    include_detail: bool = False,
    market_type: str = "CN",
    period: str = "daily",
    limit: int = 10000,
) -> List[Dict[str, Any]]:
    is_pg = _is_postgres(db)
    wl_codes: Optional[List[str]] = (
        _load_system_watchlist_codes(db) if _is_watchlist_market(market_type) else None
    )
    latest_date = _latest_event_date(
        db,
        market_type=market_type,
        period=period,
        watchlist_codes=wl_codes,
    )
    eff_start = _as_iso_date(start_date)
    eff_end = _as_iso_date(end_date)
    td = _as_iso_date(trade_date)
    if td:
        eff_start = td
        eff_end = td
    elif not eff_start and not eff_end and latest_date:
        eff_start = latest_date
        eff_end = latest_date

    where_sql, params, binds = _build_where_clause(
        is_pg=is_pg,
        market_type=market_type,
        period=period,
        start_date=eff_start,
        end_date=eff_end,
        code_or_name=code_or_name,
        event_type=event_type,
        direction=direction,
        event_keys=event_keys,
        trend=trend,
        price_adjust=price_adjust,
        exclude_st=exclude_st,
        trade_grade=trade_grade,
        min_abs_excess_pct=min_abs_excess_pct,
        include_bos_continuation=include_bos_continuation,
        only_grade_s=only_grade_s,
        watchlist_codes=wl_codes,
    )
    detail_col = ", detail" if include_detail else ""
    stmt = text(
        f"""
        SELECT
            id, code, name, market_type, period, trade_date,
            event_type, direction, event_key, event_key_label,
            level, level_date, close, excess_pct, buffer_mult, atr,
            trend, trend_label, structure_bias, structure_bias_label, price_adjust,
            active_ob_count, open_fvg_count,
            nearest_ob_direction, nearest_ob_low, nearest_ob_high,
            nearest_fvg_direction, nearest_fvg_low, nearest_fvg_high,
            smc_summary{detail_col}, updated_at
        FROM smc_structure_events
        WHERE {where_sql}
        ORDER BY trade_date DESC, ABS(COALESCE(excess_pct, 0)) DESC, code ASC
        LIMIT :lim
        """
    )
    if binds:
        stmt = stmt.bindparams(*binds)
    rows = db.execute(stmt, {**params, "lim": max(1, min(10000, int(limit)))}).fetchall()
    items = [_row_to_item(r, include_detail=include_detail) for r in rows]
    if trade_grade:
        from backend_core.analysis.smc_events.trade_grade import (
            DEFAULT_MIN_ABS_EXCESS_PCT,
            DEFAULT_SWEEP_LOOKBACK_DAYS,
            GRADE_S,
            enrich_trade_grade,
        )

        _attach_prior_sweeps_for_items(
            db,
            items,
            market_type=market_type,
            period=period,
            lookback_days=DEFAULT_SWEEP_LOOKBACK_DAYS,
            is_pg=is_pg,
        )
        min_ex = (
            float(min_abs_excess_pct)
            if min_abs_excess_pct is not None
            else DEFAULT_MIN_ABS_EXCESS_PCT
        )
        allowed = (GRADE_S,) if only_grade_s else None
        out: List[Dict[str, Any]] = []
        for it in items:
            eg = enrich_trade_grade(
                it,
                min_abs_excess_pct=min_ex,
                allowed_grades=allowed,
                include_bos_continuation=(False if only_grade_s else include_bos_continuation),
            )
            if eg:
                eg.pop("recent_sweep", None)
                out.append(eg)
        return out
    return items


def list_smc_events_for_codes(
    db: Session,
    *,
    codes: Sequence[str],
    market_types: Sequence[str] = ("CN", "HK"),
    period: str = "daily",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    limit: int = 200,
) -> List[Dict[str, Any]]:
    """按代码列表批量查询 SMC 事件（顶栏通知等场景）。"""
    code_list = [str(c).strip() for c in (codes or []) if str(c).strip()]
    if not code_list:
        return []

    mkt_list = [
        str(m).strip().upper()
        for m in (market_types or ("CN", "HK"))
        if str(m).strip()
    ] or ["CN", "HK"]
    prd = str(period or "daily").strip().lower() or "daily"
    start_s = _as_iso_date(start_date)
    end_s = _as_iso_date(end_date)
    lim = max(1, min(500, int(limit or 200)))
    is_pg = _is_postgres(db)

    clauses = [
        "period = :prd",
        "market_type IN :mkts",
        "code IN :codes",
    ]
    params: Dict[str, Any] = {
        "prd": prd,
        "mkts": tuple(mkt_list),
        "codes": tuple(code_list),
        "lim": lim,
    }
    if start_s:
        clauses.append("trade_date >= :start_date")
        params["start_date"] = _as_date_obj(start_s) if is_pg else start_s
    if end_s:
        clauses.append("trade_date <= :end_date")
        params["end_date"] = _as_date_obj(end_s) if is_pg else end_s

    stmt = text(
        f"""
        SELECT
            id, code, name, market_type, period, trade_date,
            event_type, direction, event_key, event_key_label,
            level, level_date, close, excess_pct, buffer_mult, atr,
            trend, trend_label, structure_bias, structure_bias_label, price_adjust,
            active_ob_count, open_fvg_count,
            nearest_ob_direction, nearest_ob_low, nearest_ob_high,
            nearest_fvg_direction, nearest_fvg_low, nearest_fvg_high,
            smc_summary, updated_at
        FROM smc_structure_events
        WHERE {" AND ".join(clauses)}
        ORDER BY trade_date DESC, id DESC
        LIMIT :lim
        """
    ).bindparams(
        bindparam("mkts", expanding=True),
        bindparam("codes", expanding=True),
    )
    rows = db.execute(stmt, params).fetchall()
    return [_row_to_item(r, include_detail=False) for r in rows]
