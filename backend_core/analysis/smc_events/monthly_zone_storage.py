# -*- coding: utf-8 -*-
"""月线看涨 OB/FVG 观察策略存储与查询层。

说明：
- 仅入库距区间上沿 <= max_near_pct（默认 15%）或已进入区间的命中股票；
- 查询时按用户传入的 near_threshold_pct（默认 5%）实时动态过滤并重算有效状态与统计摘要，
  无需因切换观察阈值而重跑全市场扫描。
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

DEFAULT_NEAR_THRESHOLD_PCT = 5.0
MAX_STORED_NEAR_PCT = 15.0
TABLE_NAME = "smc_monthly_zone_observations"
SCAN_STATE_TABLE_NAME = "smc_monthly_zone_scan_state"
ZONE_CACHE_TABLE_NAME = "smc_monthly_zone_cache"
SCAN_STALE_TIMEOUT_SEC = 1800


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


def _to_float(v: Any) -> Optional[float]:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def ensure_monthly_zone_table(db: Session) -> None:
    """确保观察快照表及索引存在（兼容 PostgreSQL / SQLite）。"""
    if _is_postgres(db):
        ddl = f"""
        CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
            id BIGSERIAL PRIMARY KEY,
            trade_date DATE NOT NULL,
            closed_month_end DATE NOT NULL,
            code VARCHAR(20) NOT NULL,
            name VARCHAR(100) DEFAULT '',
            price_adjust VARCHAR(16) DEFAULT 'qfq',
            close DOUBLE PRECISION,
            daily_low DOUBLE PRECISION,
            daily_high DOUBLE PRECISION,
            monthly_trend VARCHAR(32),
            monthly_trend_label VARCHAR(64) DEFAULT '',
            structure_bias VARCHAR(32),
            last_event_key VARCHAR(64),
            last_event_date VARCHAR(16),
            has_ob BOOLEAN NOT NULL DEFAULT FALSE,
            ob_relation VARCHAR(16),
            ob_dist_pct DOUBLE PRECISION,
            ob_depth_pct DOUBLE PRECISION,
            ob_low DOUBLE PRECISION,
            ob_high DOUBLE PRECISION,
            ob_mid DOUBLE PRECISION,
            ob_bar_date VARCHAR(16),
            ob_source_event VARCHAR(64),
            ob_volume_confirmed BOOLEAN DEFAULT FALSE,
            ob_height_pct DOUBLE PRECISION,
            ob_count INTEGER NOT NULL DEFAULT 0,
            has_fvg BOOLEAN NOT NULL DEFAULT FALSE,
            fvg_relation VARCHAR(16),
            fvg_dist_pct DOUBLE PRECISION,
            fvg_depth_pct DOUBLE PRECISION,
            fvg_low DOUBLE PRECISION,
            fvg_high DOUBLE PRECISION,
            fvg_mid DOUBLE PRECISION,
            fvg_status VARCHAR(16),
            fvg_end_date VARCHAR(16),
            fvg_count INTEGER NOT NULL DEFAULT 0,
            match_type VARCHAR(16) NOT NULL,
            best_relation VARCHAR(16) NOT NULL,
            best_dist_pct DOUBLE PRECISION NOT NULL,
            zones_overlap BOOLEAN NOT NULL DEFAULT FALSE,
            detail TEXT DEFAULT '{{}}',
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT uq_smc_monthly_zone_date_code UNIQUE (trade_date, code)
        )
        """
        idx_sqls = [
            f"CREATE INDEX IF NOT EXISTS idx_smc_mz_date ON {TABLE_NAME} (trade_date)",
            f"CREATE INDEX IF NOT EXISTS idx_smc_mz_date_dist ON {TABLE_NAME} (trade_date, best_dist_pct)",
            f"CREATE INDEX IF NOT EXISTS idx_smc_mz_code ON {TABLE_NAME} (code)",
        ]
    else:
        ddl = f"""
        CREATE TABLE IF NOT EXISTS {TABLE_NAME} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trade_date TEXT NOT NULL,
            closed_month_end TEXT NOT NULL,
            code TEXT NOT NULL,
            name TEXT DEFAULT '',
            price_adjust TEXT DEFAULT 'qfq',
            close REAL,
            daily_low REAL,
            daily_high REAL,
            monthly_trend TEXT,
            monthly_trend_label TEXT DEFAULT '',
            structure_bias TEXT,
            last_event_key TEXT,
            last_event_date TEXT,
            has_ob INTEGER NOT NULL DEFAULT 0,
            ob_relation TEXT,
            ob_dist_pct REAL,
            ob_depth_pct REAL,
            ob_low REAL,
            ob_high REAL,
            ob_mid REAL,
            ob_bar_date TEXT,
            ob_source_event TEXT,
            ob_volume_confirmed INTEGER DEFAULT 0,
            ob_height_pct REAL,
            ob_count INTEGER NOT NULL DEFAULT 0,
            has_fvg INTEGER NOT NULL DEFAULT 0,
            fvg_relation TEXT,
            fvg_dist_pct REAL,
            fvg_depth_pct REAL,
            fvg_low REAL,
            fvg_high REAL,
            fvg_mid REAL,
            fvg_status TEXT,
            fvg_end_date TEXT,
            fvg_count INTEGER NOT NULL DEFAULT 0,
            match_type TEXT NOT NULL,
            best_relation TEXT NOT NULL,
            best_dist_pct REAL NOT NULL,
            zones_overlap INTEGER NOT NULL DEFAULT 0,
            detail TEXT DEFAULT '{{}}',
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (trade_date, code)
        )
        """
        idx_sqls = [
            f"CREATE INDEX IF NOT EXISTS idx_smc_mz_date ON {TABLE_NAME} (trade_date)",
            f"CREATE INDEX IF NOT EXISTS idx_smc_mz_date_dist ON {TABLE_NAME} (trade_date, best_dist_pct)",
            f"CREATE INDEX IF NOT EXISTS idx_smc_mz_code ON {TABLE_NAME} (code)",
        ]

    db.execute(text(ddl))
    for s in idx_sqls:
        db.execute(text(s))
    db.commit()


def _date_param(db: Session, val: Any) -> Any:
    if _is_postgres(db):
        return _as_date_obj(val)
    return _as_iso_date(val)


def upsert_monthly_zone_observations(
    db: Session,
    rows: Sequence[Dict[str, Any]],
) -> int:
    """批量写入/更新月线看涨 OB/FVG 观察记录。"""
    if not rows:
        return 0
    ensure_monthly_zone_table(db)

    is_pg = _is_postgres(db)
    stmt = text(
        f"""
        INSERT INTO {TABLE_NAME} (
            trade_date, closed_month_end, code, name, price_adjust,
            close, daily_low, daily_high,
            monthly_trend, monthly_trend_label, structure_bias,
            last_event_key, last_event_date,
            has_ob, ob_relation, ob_dist_pct, ob_depth_pct,
            ob_low, ob_high, ob_mid, ob_bar_date, ob_source_event,
            ob_volume_confirmed, ob_height_pct, ob_count,
            has_fvg, fvg_relation, fvg_dist_pct, fvg_depth_pct,
            fvg_low, fvg_high, fvg_mid, fvg_status, fvg_end_date, fvg_count,
            match_type, best_relation, best_dist_pct, zones_overlap,
            detail, updated_at
        ) VALUES (
            :trade_date, :closed_month_end, :code, :name, :price_adjust,
            :close, :daily_low, :daily_high,
            :monthly_trend, :monthly_trend_label, :structure_bias,
            :last_event_key, :last_event_date,
            :has_ob, :ob_relation, :ob_dist_pct, :ob_depth_pct,
            :ob_low, :ob_high, :ob_mid, :ob_bar_date, :ob_source_event,
            :ob_volume_confirmed, :ob_height_pct, :ob_count,
            :has_fvg, :fvg_relation, :fvg_dist_pct, :fvg_depth_pct,
            :fvg_low, :fvg_high, :fvg_mid, :fvg_status, :fvg_end_date, :fvg_count,
            :match_type, :best_relation, :best_dist_pct, :zones_overlap,
            :detail, CURRENT_TIMESTAMP
        )
        ON CONFLICT (trade_date, code) DO UPDATE SET
            closed_month_end = EXCLUDED.closed_month_end,
            name = EXCLUDED.name,
            price_adjust = EXCLUDED.price_adjust,
            close = EXCLUDED.close,
            daily_low = EXCLUDED.daily_low,
            daily_high = EXCLUDED.daily_high,
            monthly_trend = EXCLUDED.monthly_trend,
            monthly_trend_label = EXCLUDED.monthly_trend_label,
            structure_bias = EXCLUDED.structure_bias,
            last_event_key = EXCLUDED.last_event_key,
            last_event_date = EXCLUDED.last_event_date,
            has_ob = EXCLUDED.has_ob,
            ob_relation = EXCLUDED.ob_relation,
            ob_dist_pct = EXCLUDED.ob_dist_pct,
            ob_depth_pct = EXCLUDED.ob_depth_pct,
            ob_low = EXCLUDED.ob_low,
            ob_high = EXCLUDED.ob_high,
            ob_mid = EXCLUDED.ob_mid,
            ob_bar_date = EXCLUDED.ob_bar_date,
            ob_source_event = EXCLUDED.ob_source_event,
            ob_volume_confirmed = EXCLUDED.ob_volume_confirmed,
            ob_height_pct = EXCLUDED.ob_height_pct,
            ob_count = EXCLUDED.ob_count,
            has_fvg = EXCLUDED.has_fvg,
            fvg_relation = EXCLUDED.fvg_relation,
            fvg_dist_pct = EXCLUDED.fvg_dist_pct,
            fvg_depth_pct = EXCLUDED.fvg_depth_pct,
            fvg_low = EXCLUDED.fvg_low,
            fvg_high = EXCLUDED.fvg_high,
            fvg_mid = EXCLUDED.fvg_mid,
            fvg_status = EXCLUDED.fvg_status,
            fvg_end_date = EXCLUDED.fvg_end_date,
            fvg_count = EXCLUDED.fvg_count,
            match_type = EXCLUDED.match_type,
            best_relation = EXCLUDED.best_relation,
            best_dist_pct = EXCLUDED.best_dist_pct,
            zones_overlap = EXCLUDED.zones_overlap,
            detail = EXCLUDED.detail,
            updated_at = CURRENT_TIMESTAMP
        """
    )

    payload: List[Dict[str, Any]] = []
    for r in rows:
        has_ob = bool(r.get("has_ob"))
        has_fvg = bool(r.get("has_fvg"))
        ob_vol = bool(r.get("ob_volume_confirmed"))
        overlap = bool(r.get("zones_overlap"))
        payload.append(
            {
                "trade_date": _date_param(db, r["trade_date"]),
                "closed_month_end": _date_param(db, r["closed_month_end"]),
                "code": str(r["code"]).strip(),
                "name": str(r.get("name") or "").strip(),
                "price_adjust": str(r.get("price_adjust") or "qfq"),
                "close": _to_float(r.get("close")),
                "daily_low": _to_float(r.get("daily_low")),
                "daily_high": _to_float(r.get("daily_high")),
                "monthly_trend": r.get("monthly_trend"),
                "monthly_trend_label": str(r.get("monthly_trend_label") or ""),
                "structure_bias": r.get("structure_bias"),
                "last_event_key": r.get("last_event_key"),
                "last_event_date": r.get("last_event_date"),
                "has_ob": has_ob if is_pg else (1 if has_ob else 0),
                "ob_relation": r.get("ob_relation"),
                "ob_dist_pct": _to_float(r.get("ob_dist_pct")),
                "ob_depth_pct": _to_float(r.get("ob_depth_pct")),
                "ob_low": _to_float(r.get("ob_low")),
                "ob_high": _to_float(r.get("ob_high")),
                "ob_mid": _to_float(r.get("ob_mid")),
                "ob_bar_date": r.get("ob_bar_date"),
                "ob_source_event": r.get("ob_source_event"),
                "ob_volume_confirmed": ob_vol if is_pg else (1 if ob_vol else 0),
                "ob_height_pct": _to_float(r.get("ob_height_pct")),
                "ob_count": int(r.get("ob_count") or 0),
                "has_fvg": has_fvg if is_pg else (1 if has_fvg else 0),
                "fvg_relation": r.get("fvg_relation"),
                "fvg_dist_pct": _to_float(r.get("fvg_dist_pct")),
                "fvg_depth_pct": _to_float(r.get("fvg_depth_pct")),
                "fvg_low": _to_float(r.get("fvg_low")),
                "fvg_high": _to_float(r.get("fvg_high")),
                "fvg_mid": _to_float(r.get("fvg_mid")),
                "fvg_status": r.get("fvg_status"),
                "fvg_end_date": r.get("fvg_end_date"),
                "fvg_count": int(r.get("fvg_count") or 0),
                "match_type": str(r.get("match_type") or ""),
                "best_relation": str(r.get("best_relation") or ""),
                "best_dist_pct": float(r.get("best_dist_pct") or 0.0),
                "zones_overlap": overlap if is_pg else (1 if overlap else 0),
                "detail": _serialize_detail(r.get("detail")),
            }
        )

    chunk_size = 500
    for i in range(0, len(payload), chunk_size):
        db.execute(stmt, payload[i : i + chunk_size])
    db.commit()
    return len(payload)


def delete_stale_monthly_zone_observations(
    db: Session,
    trade_date: str,
    keep_codes: Sequence[str],
    *,
    scope_codes: Optional[Sequence[str]] = None,
) -> int:
    """清理指定扫描日下不再命中的旧记录。"""
    ensure_monthly_zone_table(db)
    td = _date_param(db, trade_date)
    keep = sorted({str(c).strip() for c in keep_codes if str(c).strip()})

    if scope_codes is not None:
        scope = sorted({str(c).strip() for c in scope_codes if str(c).strip()})
        if not scope:
            return 0
        to_delete = [c for c in scope if c not in set(keep)]
        if not to_delete:
            return 0
        stmt = text(
            f"DELETE FROM {TABLE_NAME} WHERE trade_date = :td AND code IN :codes"
        ).bindparams(bindparam("codes", expanding=True))
        res = db.execute(stmt, {"td": td, "codes": to_delete})
        db.commit()
        return int(res.rowcount or 0)

    if keep:
        stmt = text(
            f"DELETE FROM {TABLE_NAME} WHERE trade_date = :td AND code NOT IN :codes"
        ).bindparams(bindparam("codes", expanding=True))
        res = db.execute(stmt, {"td": td, "codes": keep})
    else:
        stmt = text(f"DELETE FROM {TABLE_NAME} WHERE trade_date = :td")
        res = db.execute(stmt, {"td": td})
    db.commit()
    return int(res.rowcount or 0)


def _ob_matches_threshold(row: Dict[str, Any], threshold: float) -> bool:
    if not row.get("has_ob"):
        return False
    rel = row.get("ob_relation")
    if rel == "inside":
        return True
    dist = _to_float(row.get("ob_dist_pct"))
    return rel == "near" and dist is not None and dist <= threshold


def _fvg_matches_threshold(row: Dict[str, Any], threshold: float) -> bool:
    if not row.get("has_fvg"):
        return False
    rel = row.get("fvg_relation")
    if rel == "inside":
        return True
    dist = _to_float(row.get("fvg_dist_pct"))
    return rel == "near" and dist is not None and dist <= threshold


def _row_to_dict(raw_mapping: Any, *, include_detail: bool = False) -> Dict[str, Any]:
    m = dict(raw_mapping)
    out: Dict[str, Any] = {
        "id": int(m["id"]),
        "trade_date": _as_iso_date(m.get("trade_date")),
        "closed_month_end": _as_iso_date(m.get("closed_month_end")),
        "code": str(m.get("code") or ""),
        "name": str(m.get("name") or ""),
        "price_adjust": str(m.get("price_adjust") or "qfq"),
        "close": _to_float(m.get("close")),
        "daily_low": _to_float(m.get("daily_low")),
        "daily_high": _to_float(m.get("daily_high")),
        "monthly_trend": m.get("monthly_trend"),
        "monthly_trend_label": str(m.get("monthly_trend_label") or ""),
        "structure_bias": m.get("structure_bias"),
        "last_event_key": m.get("last_event_key"),
        "last_event_date": m.get("last_event_date"),
        "has_ob": bool(m.get("has_ob")),
        "ob_relation": m.get("ob_relation"),
        "ob_dist_pct": _to_float(m.get("ob_dist_pct")),
        "ob_depth_pct": _to_float(m.get("ob_depth_pct")),
        "ob_low": _to_float(m.get("ob_low")),
        "ob_high": _to_float(m.get("ob_high")),
        "ob_mid": _to_float(m.get("ob_mid")),
        "ob_bar_date": m.get("ob_bar_date"),
        "ob_source_event": m.get("ob_source_event"),
        "ob_volume_confirmed": bool(m.get("ob_volume_confirmed")),
        "ob_height_pct": _to_float(m.get("ob_height_pct")),
        "ob_count": int(m.get("ob_count") or 0),
        "has_fvg": bool(m.get("has_fvg")),
        "fvg_relation": m.get("fvg_relation"),
        "fvg_dist_pct": _to_float(m.get("fvg_dist_pct")),
        "fvg_depth_pct": _to_float(m.get("fvg_depth_pct")),
        "fvg_low": _to_float(m.get("fvg_low")),
        "fvg_high": _to_float(m.get("fvg_high")),
        "fvg_mid": _to_float(m.get("fvg_mid")),
        "fvg_status": m.get("fvg_status"),
        "fvg_end_date": m.get("fvg_end_date"),
        "fvg_count": int(m.get("fvg_count") or 0),
        "match_type": str(m.get("match_type") or ""),
        "best_relation": str(m.get("best_relation") or ""),
        "best_dist_pct": float(m.get("best_dist_pct") or 0.0),
        "zones_overlap": bool(m.get("zones_overlap")),
        "updated_at": str(m.get("updated_at") or "") or None,
    }
    if include_detail:
        out["detail"] = _deserialize_detail(m.get("detail"))
    return out


def _apply_effective_threshold(item: Dict[str, Any], threshold: float) -> Optional[Dict[str, Any]]:
    """按查询阈值重新计算有效的 OB/FVG 命中状态。"""
    ob_ok = _ob_matches_threshold(item, threshold)
    fvg_ok = _fvg_matches_threshold(item, threshold)
    if not ob_ok and not fvg_ok:
        return None

    if ob_ok and fvg_ok:
        match_type = "resonance"
    elif ob_ok:
        match_type = "ob"
    else:
        match_type = "fvg"

    candidates: List[Tuple[int, float, str]] = []
    if ob_ok:
        rel = str(item["ob_relation"])
        dist = 0.0 if rel == "inside" else float(item["ob_dist_pct"] or 0.0)
        candidates.append((0 if rel == "inside" else 1, dist, rel))
    if fvg_ok:
        rel = str(item["fvg_relation"])
        dist = 0.0 if rel == "inside" else float(item["fvg_dist_pct"] or 0.0)
        candidates.append((0 if rel == "inside" else 1, dist, rel))
    candidates.sort(key=lambda x: (x[0], x[1]))
    best_dist = candidates[0][1]
    best_rel = candidates[0][2]

    out = dict(item)
    out["has_ob"] = ob_ok
    out["has_fvg"] = fvg_ok
    out["match_type"] = match_type
    out["best_relation"] = best_rel
    out["best_dist_pct"] = round(best_dist, 2)
    if not (ob_ok and fvg_ok):
        out["zones_overlap"] = False
    if not ob_ok:
        out["ob_relation"] = None
    if not fvg_ok:
        out["fvg_relation"] = None
    return out


def _is_st_name(name: str) -> bool:
    u = str(name or "").upper()
    return ("ST" in u) or ("退" in name)


def _normalize_scope(scope: Optional[str]) -> str:
    s = str(scope or "all").strip().lower()
    return "watchlist" if s == "watchlist" else "all"


def load_system_watchlist_codes(db: Session) -> List[str]:
    """查询整个系统所有用户的去重自选股代码（规范化去除交易所前缀）。"""
    try:
        rows = db.execute(
            text(
                "SELECT DISTINCT stock_code FROM watchlist "
                "WHERE stock_code IS NOT NULL AND TRIM(stock_code) <> ''"
            )
        ).fetchall()
    except Exception as exc:
        logger.warning("查询系统自选股列表失败: %s", exc)
        return []
    out = set()
    for r in rows:
        raw = str(r[0] or "").strip().upper()
        if not raw:
            continue
        if raw.startswith(("SH", "SZ", "BJ")) and len(raw) > 2:
            raw = raw[2:]
        out.add(raw)
    return sorted(out)


def list_available_observe_dates(db: Session, *, limit: int = 30) -> List[Dict[str, Any]]:
    ensure_monthly_zone_table(db)
    rows = db.execute(
        text(
            f"""
            SELECT trade_date,
                   MAX(closed_month_end) AS closed_month_end,
                   COUNT(*) AS total,
                   SUM(CASE WHEN match_type = 'resonance' THEN 1 ELSE 0 END) AS resonance,
                   SUM(CASE WHEN best_relation = 'inside' THEN 1 ELSE 0 END) AS inside_cnt
            FROM {TABLE_NAME}
            GROUP BY trade_date
            ORDER BY trade_date DESC
            LIMIT :lim
            """
        ),
        {"lim": max(1, min(int(limit), 120))},
    ).mappings().all()
    return [
        {
            "trade_date": _as_iso_date(r["trade_date"]),
            "closed_month_end": _as_iso_date(r["closed_month_end"]),
            "total": int(r["total"] or 0),
            "resonance": int(r["resonance"] or 0),
            "inside_count": int(r["inside_cnt"] or 0),
        }
        for r in rows
    ]


def _resolve_query_date(db: Session, trade_date: Optional[str]) -> Optional[str]:
    td = _as_iso_date(trade_date)
    if td:
        return td
    val = db.execute(text(f"SELECT MAX(trade_date) FROM {TABLE_NAME}")).scalar()
    return _as_iso_date(val) if val is not None else None


def _fetch_filtered_rows(
    db: Session,
    *,
    trade_date: Optional[str] = None,
    scope: str = "all",
    near_threshold_pct: float = DEFAULT_NEAR_THRESHOLD_PCT,
    relation: Optional[str] = None,
    match_type: Optional[str] = None,
    only_overlap: bool = False,
    exclude_st: bool = True,
    exclude_trash: bool = True,
    code_or_name: Optional[str] = None,
    monthly_trend: Optional[str] = None,
    sort_by: str = "best_dist_pct",
    sort_order: str = "asc",
) -> Tuple[Optional[str], Optional[str], List[Dict[str, Any]], Dict[str, int]]:
    ensure_monthly_zone_table(db)
    resolved_date = _resolve_query_date(db, trade_date)
    empty_summary = {
        "total": 0,
        "resonance": 0,
        "ob_only": 0,
        "fvg_only": 0,
        "ob_hit": 0,
        "fvg_hit": 0,
        "inside": 0,
        "near": 0,
        "overlap": 0,
        "trash_blocked_count": 0,
    }
    if not resolved_date:
        return None, None, [], empty_summary

    scope_n = _normalize_scope(scope)
    wl_codes: Optional[List[str]] = None
    if scope_n == "watchlist":
        wl_codes = load_system_watchlist_codes(db)
        if not wl_codes:
            return resolved_date, None, [], empty_summary

    threshold = max(0.0, min(float(near_threshold_pct), MAX_STORED_NEAR_PCT))
    where_parts = ["trade_date = :td"]
    params: Dict[str, Any] = {"td": _date_param(db, resolved_date)}

    if wl_codes is not None:
        where_parts.append("code IN :wl_codes")
        params["wl_codes"] = wl_codes

    kw = str(code_or_name or "").strip()
    if kw:
        where_parts.append("(UPPER(code) LIKE :kw OR UPPER(name) LIKE :kw)")
        params["kw"] = f"%{kw.upper()}%"

    tr = str(monthly_trend or "").strip()
    if tr:
        where_parts.append("monthly_trend = :tr")
        params["tr"] = tr

    sql_stmt = text(
        f"""
        SELECT id, trade_date, closed_month_end, code, name, price_adjust,
               close, daily_low, daily_high,
               monthly_trend, monthly_trend_label, structure_bias,
               last_event_key, last_event_date,
               has_ob, ob_relation, ob_dist_pct, ob_depth_pct,
               ob_low, ob_high, ob_mid, ob_bar_date, ob_source_event,
               ob_volume_confirmed, ob_height_pct, ob_count,
               has_fvg, fvg_relation, fvg_dist_pct, fvg_depth_pct,
               fvg_low, fvg_high, fvg_mid, fvg_status, fvg_end_date, fvg_count,
               match_type, best_relation, best_dist_pct, zones_overlap,
               updated_at
        FROM {TABLE_NAME}
        WHERE {' AND '.join(where_parts)}
        """
    )
    if wl_codes is not None:
        sql_stmt = sql_stmt.bindparams(bindparam("wl_codes", expanding=True))
    raw_rows = db.execute(sql_stmt, params).mappings().all()

    closed_month_end: Optional[str] = None
    candidates: List[Dict[str, Any]] = []

    for r in raw_rows:
        item = _row_to_dict(r, include_detail=False)
        if closed_month_end is None and item.get("closed_month_end"):
            closed_month_end = item["closed_month_end"]
        if exclude_st and _is_st_name(item.get("name") or ""):
            continue
        eff = _apply_effective_threshold(item, threshold)
        if eff is None:
            continue
        candidates.append(eff)

    summary = dict(empty_summary)
    if exclude_trash and candidates:
        try:
            from backend_core.analysis.trash_stock_filter import apply_trash_stock_filter

            candidates, trash_stats = apply_trash_stock_filter(
                db,
                candidates,
                code_key="code",
                name_key="name",
                price_key="close",
                asof_date=resolved_date,
                mode="hard",
            )
            summary["trash_blocked_count"] = int(trash_stats.get("blocked_count") or 0)
        except Exception as exc:
            logger.warning("月线观察策略执行垃圾股排雷失败，已放行原结果: %s", exc)

    filtered: List[Dict[str, Any]] = []
    rel_f = str(relation or "").strip().lower()
    mt_f = str(match_type or "").strip().lower()

    for eff in candidates:
        # 统计摘要基于当前阈值 + exclude_st + exclude_trash + 关键词/趋势条件
        summary["total"] += 1
        if eff["match_type"] == "resonance":
            summary["resonance"] += 1
        elif eff["match_type"] == "ob":
            summary["ob_only"] += 1
        elif eff["match_type"] == "fvg":
            summary["fvg_only"] += 1
        if eff["has_ob"]:
            summary["ob_hit"] += 1
        if eff["has_fvg"]:
            summary["fvg_hit"] += 1
        if eff["best_relation"] == "inside":
            summary["inside"] += 1
        else:
            summary["near"] += 1
        if eff["zones_overlap"]:
            summary["overlap"] += 1

        if rel_f in ("inside", "near") and eff["best_relation"] != rel_f:
            continue
        if mt_f == "resonance" and eff["match_type"] != "resonance":
            continue
        if mt_f == "ob" and not eff["has_ob"]:
            continue
        if mt_f == "fvg" and not eff["has_fvg"]:
            continue
        if mt_f == "ob_only" and eff["match_type"] != "ob":
            continue
        if mt_f == "fvg_only" and eff["match_type"] != "fvg":
            continue
        if only_overlap and not eff["zones_overlap"]:
            continue

        filtered.append(eff)

    reverse = str(sort_order or "asc").strip().lower() == "desc"
    sb = str(sort_by or "best_dist_pct").strip().lower()

    def _sort_key(x: Dict[str, Any]) -> Tuple[Any, ...]:
        if sb == "code":
            return (x.get("code") or "",)
        if sb == "close":
            return (float(x.get("close") or 0.0),)
        if sb == "match_type":
            rank = {"resonance": 0, "ob": 1, "fvg": 2}.get(x.get("match_type") or "", 9)
            return (rank, 0 if x.get("best_relation") == "inside" else 1, float(x.get("best_dist_pct") or 0.0))
        if sb == "ob_dist_pct":
            v = _to_float(x.get("ob_dist_pct"))
            return (1 if v is None else 0, 999.0 if v is None else v)
        if sb == "fvg_dist_pct":
            v = _to_float(x.get("fvg_dist_pct"))
            return (1 if v is None else 0, 999.0 if v is None else v)
        # 默认：已进入优先，距离升序，共振优先
        rel_rank = 0 if x.get("best_relation") == "inside" else 1
        mt_rank = {"resonance": 0, "ob": 1, "fvg": 2}.get(x.get("match_type") or "", 9)
        return (rel_rank, float(x.get("best_dist_pct") or 0.0), mt_rank, x.get("code") or "")

    filtered.sort(key=_sort_key, reverse=reverse)
    return resolved_date, closed_month_end, filtered, summary


def query_monthly_zone_observations(
    db: Session,
    *,
    trade_date: Optional[str] = None,
    scope: str = "all",
    near_threshold_pct: float = DEFAULT_NEAR_THRESHOLD_PCT,
    relation: Optional[str] = None,
    match_type: Optional[str] = None,
    only_overlap: bool = False,
    exclude_st: bool = True,
    exclude_trash: bool = True,
    code_or_name: Optional[str] = None,
    monthly_trend: Optional[str] = None,
    sort_by: str = "best_dist_pct",
    sort_order: str = "asc",
    page: int = 1,
    page_size: int = 50,
) -> Dict[str, Any]:
    resolved_date, closed_month_end, filtered, summary = _fetch_filtered_rows(
        db,
        trade_date=trade_date,
        scope=scope,
        near_threshold_pct=near_threshold_pct,
        relation=relation,
        match_type=match_type,
        only_overlap=only_overlap,
        exclude_st=exclude_st,
        exclude_trash=exclude_trash,
        code_or_name=code_or_name,
        monthly_trend=monthly_trend,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    total = len(filtered)
    p = max(1, int(page))
    ps = max(1, min(int(page_size), 200))
    offset = (p - 1) * ps
    items = filtered[offset : offset + ps]
    return {
        "trade_date": resolved_date,
        "closed_month_end": closed_month_end,
        "scope": _normalize_scope(scope),
        "near_threshold_pct": round(max(0.0, min(float(near_threshold_pct), MAX_STORED_NEAR_PCT)), 2),
        "total": total,
        "page": p,
        "page_size": ps,
        "items": items,
        "summary": summary,
    }


def export_monthly_zone_rows(
    db: Session,
    *,
    trade_date: Optional[str] = None,
    scope: str = "all",
    near_threshold_pct: float = DEFAULT_NEAR_THRESHOLD_PCT,
    relation: Optional[str] = None,
    match_type: Optional[str] = None,
    only_overlap: bool = False,
    exclude_st: bool = True,
    exclude_trash: bool = True,
    code_or_name: Optional[str] = None,
    monthly_trend: Optional[str] = None,
    sort_by: str = "best_dist_pct",
    sort_order: str = "asc",
) -> List[Dict[str, Any]]:
    _, _, filtered, _ = _fetch_filtered_rows(
        db,
        trade_date=trade_date,
        scope=scope,
        near_threshold_pct=near_threshold_pct,
        relation=relation,
        match_type=match_type,
        only_overlap=only_overlap,
        exclude_st=exclude_st,
        exclude_trash=exclude_trash,
        code_or_name=code_or_name,
        monthly_trend=monthly_trend,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    return filtered


def get_monthly_zone_detail(db: Session, record_id: int) -> Optional[Dict[str, Any]]:
    ensure_monthly_zone_table(db)
    row = db.execute(
        text(f"SELECT * FROM {TABLE_NAME} WHERE id = :rid"),
        {"rid": int(record_id)},
    ).mappings().first()
    if not row:
        return None
    return _row_to_dict(row, include_detail=True)


def _default_scan_state() -> Dict[str, Any]:
    return {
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


def ensure_monthly_zone_scan_state_table(db: Session) -> None:
    """确保多 worker 共享的扫描状态表存在（兼容 PostgreSQL / SQLite）。"""
    if _is_postgres(db):
        ddl = f"""
        CREATE TABLE IF NOT EXISTS {SCAN_STATE_TABLE_NAME} (
            id INTEGER PRIMARY KEY,
            running BOOLEAN NOT NULL DEFAULT FALSE,
            state_json TEXT NOT NULL DEFAULT '{{}}',
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    else:
        ddl = f"""
        CREATE TABLE IF NOT EXISTS {SCAN_STATE_TABLE_NAME} (
            id INTEGER PRIMARY KEY,
            running INTEGER NOT NULL DEFAULT 0,
            state_json TEXT NOT NULL DEFAULT '{{}}',
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """
    db.execute(text(ddl))
    db.commit()


def _parse_updated_at(val: Any) -> Optional[datetime]:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.replace(tzinfo=None)
    s = str(val).strip()
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        try:
            return datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None


def read_monthly_zone_scan_state(db: Session) -> Dict[str, Any]:
    """从数据库读取共享扫描状态（多 worker / 调度器跨进程一致）。"""
    ensure_monthly_zone_scan_state_table(db)
    row = db.execute(
        text(f"SELECT running, state_json, updated_at FROM {SCAN_STATE_TABLE_NAME} WHERE id = 1")
    ).mappings().first()
    base = _default_scan_state()
    if not row:
        return base
    parsed = _deserialize_detail(row.get("state_json"))
    base.update(parsed)
    base["running"] = bool(row.get("running"))
    if base["running"]:
        upd = _parse_updated_at(row.get("updated_at"))
        if upd is not None and (datetime.now() - upd).total_seconds() > SCAN_STALE_TIMEOUT_SEC:
            base["running"] = False
            if not base.get("error"):
                base["error"] = "上次扫描进程意外中断（已超时），请重新触发扫描"
                base["message"] = "扫描异常中断：进程意外退出，请重新点击扫描"
    return base


def write_monthly_zone_scan_state(db: Session, state: Dict[str, Any]) -> Dict[str, Any]:
    """写入共享扫描状态到数据库。"""
    ensure_monthly_zone_scan_state_table(db)
    merged = _default_scan_state()
    merged.update(state or {})
    is_pg = _is_postgres(db)
    running_val: Any = bool(merged["running"]) if is_pg else (1 if merged["running"] else 0)
    payload = _serialize_detail(merged)
    now_ts = datetime.now().replace(microsecond=0)
    updated_val: Any = now_ts if is_pg else now_ts.strftime("%Y-%m-%d %H:%M:%S")
    stmt = text(
        f"""
        INSERT INTO {SCAN_STATE_TABLE_NAME} (id, running, state_json, updated_at)
        VALUES (1, :running, :state_json, :updated_at)
        ON CONFLICT (id) DO UPDATE SET
            running = EXCLUDED.running,
            state_json = EXCLUDED.state_json,
            updated_at = EXCLUDED.updated_at
        """
    )
    db.execute(
        stmt,
        {"running": running_val, "state_json": payload, "updated_at": updated_val},
    )
    db.commit()
    return merged


def try_acquire_monthly_zone_scan_state(
    db: Session,
    initial_state: Dict[str, Any],
) -> Tuple[bool, Dict[str, Any]]:
    """原子尝试占用扫描锁并写入初始状态。若已有活跃任务运行则返回 (False, 当前状态)。"""
    ensure_monthly_zone_scan_state_table(db)
    is_pg = _is_postgres(db)
    lock_sql = (
        f"SELECT running, state_json, updated_at FROM {SCAN_STATE_TABLE_NAME} WHERE id = 1 FOR UPDATE"
        if is_pg
        else f"SELECT running, state_json, updated_at FROM {SCAN_STATE_TABLE_NAME} WHERE id = 1"
    )
    row = db.execute(text(lock_sql)).mappings().first()
    if row and bool(row.get("running")):
        upd = _parse_updated_at(row.get("updated_at"))
        is_stale = upd is not None and (datetime.now() - upd).total_seconds() > SCAN_STALE_TIMEOUT_SEC
        if not is_stale:
            cur = _default_scan_state()
            cur.update(_deserialize_detail(row.get("state_json")))
            cur["running"] = True
            db.commit()
            return False, cur

    saved = write_monthly_zone_scan_state(db, initial_state)
    return True, saved


def ensure_monthly_zone_cache_table(db: Session) -> None:
    """确保月线 OB/FVG 缓存表存在（按 closed_month_end + code 缓存，同月复用）。"""
    if _is_postgres(db):
        ddl = f"""
        CREATE TABLE IF NOT EXISTS {ZONE_CACHE_TABLE_NAME} (
            closed_month_end DATE NOT NULL,
            code VARCHAR(20) NOT NULL,
            adj_ref_factor DOUBLE PRECISION,
            price_adjust VARCHAR(16) DEFAULT 'qfq',
            monthly_trend VARCHAR(32),
            monthly_trend_label VARCHAR(64) DEFAULT '',
            structure_bias VARCHAR(32),
            structure_bias_label VARCHAR(64) DEFAULT '',
            last_event_key VARCHAR(64),
            last_event_date VARCHAR(16),
            monthly_bar_count INTEGER NOT NULL DEFAULT 0,
            smc_summary TEXT DEFAULT '',
            zones_json TEXT NOT NULL DEFAULT '{{}}',
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (closed_month_end, code)
        )
        """
    else:
        ddl = f"""
        CREATE TABLE IF NOT EXISTS {ZONE_CACHE_TABLE_NAME} (
            closed_month_end TEXT NOT NULL,
            code TEXT NOT NULL,
            adj_ref_factor REAL,
            price_adjust TEXT DEFAULT 'qfq',
            monthly_trend TEXT,
            monthly_trend_label TEXT DEFAULT '',
            structure_bias TEXT,
            structure_bias_label TEXT DEFAULT '',
            last_event_key TEXT,
            last_event_date TEXT,
            monthly_bar_count INTEGER NOT NULL DEFAULT 0,
            smc_summary TEXT DEFAULT '',
            zones_json TEXT NOT NULL DEFAULT '{{}}',
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (closed_month_end, code)
        )
        """
    db.execute(text(ddl))
    db.commit()


def load_monthly_zone_cache(
    db: Session,
    closed_month_end: str,
    *,
    stock_codes: Optional[Sequence[str]] = None,
) -> Dict[str, Dict[str, Any]]:
    """读取指定已收盘月末的月线看涨 OB/FVG 缓存，返回 code -> cache_entry。"""
    ensure_monthly_zone_cache_table(db)
    cme = _date_param(db, closed_month_end)
    codes_filter = [str(c).strip() for c in (stock_codes or []) if str(c).strip()]
    if codes_filter:
        stmt = text(
            f"""
            SELECT code, adj_ref_factor, price_adjust,
                   monthly_trend, monthly_trend_label, structure_bias, structure_bias_label,
                   last_event_key, last_event_date, monthly_bar_count, smc_summary, zones_json
            FROM {ZONE_CACHE_TABLE_NAME}
            WHERE closed_month_end = :cme AND code IN :codes
            """
        ).bindparams(bindparam("codes", expanding=True))
        rows = db.execute(stmt, {"cme": cme, "codes": codes_filter}).mappings().all()
    else:
        stmt = text(
            f"""
            SELECT code, adj_ref_factor, price_adjust,
                   monthly_trend, monthly_trend_label, structure_bias, structure_bias_label,
                   last_event_key, last_event_date, monthly_bar_count, smc_summary, zones_json
            FROM {ZONE_CACHE_TABLE_NAME}
            WHERE closed_month_end = :cme
            """
        )
        rows = db.execute(stmt, {"cme": cme}).mappings().all()

    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        code = str(r["code"]).strip()
        zones = _deserialize_detail(r.get("zones_json"))
        out[code] = {
            "code": code,
            "adj_ref_factor": _to_float(r.get("adj_ref_factor")),
            "price_adjust": str(r.get("price_adjust") or "qfq"),
            "monthly_trend": r.get("monthly_trend"),
            "monthly_trend_label": str(r.get("monthly_trend_label") or ""),
            "structure_bias": r.get("structure_bias"),
            "structure_bias_label": str(r.get("structure_bias_label") or ""),
            "last_event_key": r.get("last_event_key"),
            "last_event_date": r.get("last_event_date"),
            "monthly_bar_count": int(r.get("monthly_bar_count") or 0),
            "smc_summary": str(r.get("smc_summary") or ""),
            "obs": zones.get("obs") or [],
            "fvgs": zones.get("fvgs") or [],
            "last_event": zones.get("last_event") or {},
        }
    return out


def upsert_monthly_zone_cache(
    db: Session,
    closed_month_end: str,
    entries: Sequence[Dict[str, Any]],
) -> int:
    """批量写入/更新月线看涨 OB/FVG 缓存。"""
    if not entries:
        return 0
    ensure_monthly_zone_cache_table(db)
    cme = _date_param(db, closed_month_end)
    is_pg = _is_postgres(db)
    now_ts = datetime.now().replace(microsecond=0)
    updated_val: Any = now_ts if is_pg else now_ts.strftime("%Y-%m-%d %H:%M:%S")
    stmt = text(
        f"""
        INSERT INTO {ZONE_CACHE_TABLE_NAME} (
            closed_month_end, code, adj_ref_factor, price_adjust,
            monthly_trend, monthly_trend_label, structure_bias, structure_bias_label,
            last_event_key, last_event_date, monthly_bar_count, smc_summary,
            zones_json, updated_at
        ) VALUES (
            :cme, :code, :adj_ref_factor, :price_adjust,
            :monthly_trend, :monthly_trend_label, :structure_bias, :structure_bias_label,
            :last_event_key, :last_event_date, :monthly_bar_count, :smc_summary,
            :zones_json, :updated_at
        )
        ON CONFLICT (closed_month_end, code) DO UPDATE SET
            adj_ref_factor = EXCLUDED.adj_ref_factor,
            price_adjust = EXCLUDED.price_adjust,
            monthly_trend = EXCLUDED.monthly_trend,
            monthly_trend_label = EXCLUDED.monthly_trend_label,
            structure_bias = EXCLUDED.structure_bias,
            structure_bias_label = EXCLUDED.structure_bias_label,
            last_event_key = EXCLUDED.last_event_key,
            last_event_date = EXCLUDED.last_event_date,
            monthly_bar_count = EXCLUDED.monthly_bar_count,
            smc_summary = EXCLUDED.smc_summary,
            zones_json = EXCLUDED.zones_json,
            updated_at = EXCLUDED.updated_at
        """
    )
    payload: List[Dict[str, Any]] = []
    for e in entries:
        payload.append(
            {
                "cme": cme,
                "code": str(e["code"]).strip(),
                "adj_ref_factor": _to_float(e.get("adj_ref_factor")),
                "price_adjust": str(e.get("price_adjust") or "qfq"),
                "monthly_trend": e.get("monthly_trend"),
                "monthly_trend_label": str(e.get("monthly_trend_label") or ""),
                "structure_bias": e.get("structure_bias"),
                "structure_bias_label": str(e.get("structure_bias_label") or ""),
                "last_event_key": e.get("last_event_key"),
                "last_event_date": e.get("last_event_date"),
                "monthly_bar_count": int(e.get("monthly_bar_count") or 0),
                "smc_summary": str(e.get("smc_summary") or ""),
                "zones_json": _serialize_detail(
                    {
                        "obs": e.get("obs") or [],
                        "fvgs": e.get("fvgs") or [],
                        "last_event": e.get("last_event") or {},
                    }
                ),
                "updated_at": updated_val,
            }
        )
    chunk_size = 500
    for i in range(0, len(payload), chunk_size):
        db.execute(stmt, payload[i : i + chunk_size])
    db.commit()
    return len(payload)
