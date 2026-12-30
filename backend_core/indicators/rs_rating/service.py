"""个股 RS Rating as-of 查询（A 股 rs_ratings / 港股 rs_ratings_hk）。"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from .config import MARKET_TYPE, MARKET_TYPE_HK, PRICE_ADJUST, strength_label, window_weight_pairs


def _date_str(v: Any) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, date):
        return v.isoformat()
    s = str(v).strip()
    return s[:10] if s else None


def _normalize_cn_code(code: str) -> str:
    code_n = str(code or "").strip()
    if code_n.isdigit():
        return code_n.zfill(6) if len(code_n) <= 6 else code_n
    return code_n


def _normalize_hk_code(code: str) -> str:
    code_n = str(code or "").strip().upper()
    if code_n.startswith("HK") and len(code_n) > 2:
        code_n = code_n[2:]
    if code_n.isdigit():
        return code_n.zfill(5) if len(code_n) <= 5 else code_n
    return code_n


def _is_hk_market(market_type: str, code: str) -> bool:
    mt = (market_type or "").strip().upper()
    if mt == MARKET_TYPE_HK:
        return True
    code_n = str(code or "").strip()
    return len(code_n) == 5 and code_n.isdigit()


def get_rs_rating_for_stock(
    db: Session,
    code: str,
    *,
    asof: Optional[str] = None,
    market_type: str = MARKET_TYPE,
) -> Dict[str, Any]:
    """
    读取预计算表；指定 asof 时取 <= asof 的最近一条，否则取最新一条。
    港股读 ``rs_ratings_hk``，A 股读 ``rs_ratings``。
    """
    if _is_hk_market(market_type, code):
        return _get_rs_rating_hk(db, code, asof=asof)
    return _get_rs_rating_cn(db, code, asof=asof, market_type=market_type or MARKET_TYPE)


def _get_rs_rating_cn(
    db: Session,
    code: str,
    *,
    asof: Optional[str] = None,
    market_type: str = MARKET_TYPE,
) -> Dict[str, Any]:
    from backend_api.models import RSRatings

    code_n = _normalize_cn_code(code)
    q = db.query(RSRatings).filter(
        RSRatings.code == code_n,
        RSRatings.market_type == market_type,
    )
    if asof:
        asof_s = asof[:10]
        q = q.filter(RSRatings.date <= asof_s)
    row = q.order_by(RSRatings.date.desc()).first()
    if not row:
        return {
            "success": False,
            "code": code_n,
            "message": "尚未预计算或历史不足",
            "reason": "not_found",
            "data": None,
        }

    rating = row.rs_rating
    data = {
        "code": row.code,
        "trade_date": _date_str(row.date),
        "market_type": row.market_type or MARKET_TYPE,
        "rs_rating": int(rating) if rating is not None else None,
        "rs_raw": row.rs_raw,
        "roc_63": row.roc_63,
        "roc_126": row.roc_126,
        "roc_189": row.roc_189,
        "roc_252": row.roc_252,
        "universe_size": row.universe_size,
        "coverage_ratio": row.coverage_ratio,
        "strength_label": strength_label(int(rating) if rating is not None else None),
        "windows": window_weight_pairs(),
        "price_adjust": PRICE_ADJUST,
        "asof": asof[:10] if asof else _date_str(row.date),
    }
    if rating is None:
        cov = row.coverage_ratio
        try:
            cov_pct = f"{float(cov) * 100:.1f}%" if cov is not None else "--"
        except (TypeError, ValueError):
            cov_pct = "--"
        return {
            "success": True,
            "code": code_n,
            "message": f"已有加权得分，但当日覆盖率 {cov_pct} 不足 90%，未发布评级",
            "reason": "rating_unpublished",
            "data": data,
        }
    return {
        "success": True,
        "code": code_n,
        "message": "ok",
        "reason": None,
        "data": data,
    }


def _get_rs_rating_hk(
    db: Session,
    code: str,
    *,
    asof: Optional[str] = None,
) -> Dict[str, Any]:
    from backend_api.models import RSRatingsHK

    code_n = _normalize_hk_code(code)
    q = db.query(RSRatingsHK).filter(RSRatingsHK.code == code_n)
    if asof:
        asof_s = asof[:10]
        q = q.filter(RSRatingsHK.date <= asof_s)
    row = q.order_by(RSRatingsHK.date.desc()).first()
    if not row:
        return {
            "success": False,
            "code": code_n,
            "message": "尚未预计算或历史不足",
            "reason": "not_found",
            "data": None,
        }

    rating = row.rs_rating
    data = {
        "code": row.code,
        "trade_date": _date_str(row.date),
        "market_type": MARKET_TYPE_HK,
        "rs_rating": int(rating) if rating is not None else None,
        "rs_raw": row.rs_raw,
        "roc_63": row.roc_63,
        "roc_126": row.roc_126,
        "roc_189": row.roc_189,
        "roc_252": row.roc_252,
        "universe_size": row.universe_size,
        "coverage_ratio": row.coverage_ratio,
        "strength_label": strength_label(int(rating) if rating is not None else None),
        "windows": window_weight_pairs(),
        "price_adjust": PRICE_ADJUST,
        "asof": asof[:10] if asof else _date_str(row.date),
    }
    if rating is None:
        cov = row.coverage_ratio
        try:
            cov_pct = f"{float(cov) * 100:.1f}%" if cov is not None else "--"
        except (TypeError, ValueError):
            cov_pct = "--"
        return {
            "success": True,
            "code": code_n,
            "message": f"已有加权得分，但当日覆盖率 {cov_pct} 不足 90%，未发布评级",
            "reason": "rating_unpublished",
            "data": data,
        }
    return {
        "success": True,
        "code": code_n,
        "message": "ok",
        "reason": None,
        "data": data,
    }


def list_rs_rating_history(
    db: Session,
    code: str,
    *,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    limit: int = 120,
    market_type: str = MARKET_TYPE,
) -> Dict[str, Any]:
    """按股票拉取 RS 历史序列（日期降序）。"""
    if _is_hk_market(market_type, code):
        return _list_rs_rating_history_hk(
            db, code, start_date=start_date, end_date=end_date, limit=limit
        )
    return _list_rs_rating_history_cn(
        db,
        code,
        start_date=start_date,
        end_date=end_date,
        limit=limit,
        market_type=market_type or MARKET_TYPE,
    )


def _list_rs_rating_history_cn(
    db: Session,
    code: str,
    *,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    limit: int = 120,
    market_type: str = MARKET_TYPE,
) -> Dict[str, Any]:
    from backend_api.models import RSRatings, StockBasicInfo

    code_n = _normalize_cn_code(code)
    lim = max(1, min(int(limit or 120), 500))
    q = db.query(RSRatings).filter(
        RSRatings.code == code_n,
        RSRatings.market_type == market_type,
    )
    if start_date:
        q = q.filter(RSRatings.date >= start_date[:10])
    if end_date:
        q = q.filter(RSRatings.date <= end_date[:10])
    rows = q.order_by(RSRatings.date.desc()).limit(lim).all()
    name = None
    try:
        basic = db.query(StockBasicInfo).filter(StockBasicInfo.code == code_n).first()
        if basic:
            name = basic.name
    except Exception:
        name = None

    items: List[Dict[str, Any]] = []
    for row in rows:
        rating = row.rs_rating
        items.append(
            {
                "code": row.code,
                "date": _date_str(row.date),
                "market_type": MARKET_TYPE,
                "rs_rating": int(rating) if rating is not None else None,
                "rs_raw": row.rs_raw,
                "roc_63": row.roc_63,
                "roc_126": row.roc_126,
                "roc_189": row.roc_189,
                "roc_252": row.roc_252,
                "universe_size": row.universe_size,
                "coverage_ratio": row.coverage_ratio,
                "strength_label": strength_label(
                    int(rating) if rating is not None else None
                ),
                "price_adjust": PRICE_ADJUST,
            }
        )
    return {
        "success": True,
        "code": code_n,
        "name": name,
        "market_type": MARKET_TYPE,
        "count": len(items),
        "limit": lim,
        "start_date": start_date[:10] if start_date else None,
        "end_date": end_date[:10] if end_date else None,
        "price_adjust": PRICE_ADJUST,
        "data": items,
        "message": "ok" if items else "暂无历史预计算记录",
    }


def _list_rs_rating_history_hk(
    db: Session,
    code: str,
    *,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    limit: int = 120,
) -> Dict[str, Any]:
    from backend_api.models import RSRatingsHK, StockBasicInfoHK

    code_n = _normalize_hk_code(code)
    lim = max(1, min(int(limit or 120), 500))
    q = db.query(RSRatingsHK).filter(RSRatingsHK.code == code_n)
    if start_date:
        q = q.filter(RSRatingsHK.date >= start_date[:10])
    if end_date:
        q = q.filter(RSRatingsHK.date <= end_date[:10])
    rows = q.order_by(RSRatingsHK.date.desc()).limit(lim).all()
    name = None
    try:
        basic = (
            db.query(StockBasicInfoHK).filter(StockBasicInfoHK.code == code_n).first()
        )
        if basic:
            name = basic.name
    except Exception:
        name = None

    items: List[Dict[str, Any]] = []
    for row in rows:
        rating = row.rs_rating
        items.append(
            {
                "code": row.code,
                "date": _date_str(row.date),
                "market_type": MARKET_TYPE_HK,
                "rs_rating": int(rating) if rating is not None else None,
                "rs_raw": row.rs_raw,
                "roc_63": row.roc_63,
                "roc_126": row.roc_126,
                "roc_189": row.roc_189,
                "roc_252": row.roc_252,
                "universe_size": row.universe_size,
                "coverage_ratio": row.coverage_ratio,
                "strength_label": strength_label(
                    int(rating) if rating is not None else None
                ),
                "price_adjust": PRICE_ADJUST,
            }
        )
    return {
        "success": True,
        "code": code_n,
        "name": name,
        "market_type": MARKET_TYPE_HK,
        "count": len(items),
        "limit": lim,
        "start_date": start_date[:10] if start_date else None,
        "end_date": end_date[:10] if end_date else None,
        "price_adjust": PRICE_ADJUST,
        "data": items,
        "message": "ok" if items else "暂无历史预计算记录",
    }


_RS_SORT_WHITELIST: Dict[str, str] = {
    "rs_rating": "r.rs_rating",
    "rps_20": "r.rps_20",
    "rps_50": "r.rps_50",
    "rps_120": "r.rps_120",
    "rs_delta_5": "r.rs_delta_5",
    "rs_delta_10": "r.rs_delta_10",
    "rps20_delta_5": "r.rps20_delta_5",
    "rps20_delta_10": "r.rps20_delta_10",
    "roc_63": "r.roc_63",
    "roc_126": "r.roc_126",
    "roc_189": "r.roc_189",
    "roc_252": "r.roc_252",
    "avg_amount_20": "r.avg_amount_20",
    "bias_20": "r.bias_20",
    "drawdown_250": "r.drawdown_250",
}

_RS_PRESET_SQL: Dict[str, str] = {
    "startup": "r.rps_20 >= 85 AND r.rps_50 >= 75 AND r.rps20_delta_10 >= 10",
    "uptrend_pullback": "r.rs_rating >= 85 AND r.bias_20 >= -0.03 AND r.bias_20 <= 0.05",
    "resonance": "r.rps_20 >= 85 AND r.rps_50 >= 85 AND r.rps_120 >= 85",
}

_GENERIC_CONCEPT_KEYWORDS = (
    "融资融券",
    "沪股通",
    "深股通",
    "转融券",
    "富时罗素",
    "标普概念",
    "标准普尔",
    "MSCI",
    "昨日涨停",
    "昨日连板",
    "昨日触板",
    "百元股",
    "机构重仓",
    "基金重仓",
    "社保重仓",
    "QFII重仓",
    "HS300_",
    "ZZ500_",
    "SZ50_",
    "上证50",
    "沪深300",
    "中证500",
    "创业板综",
    "AH股",
    "AB股",
    "ST股",
    "预盈预增",
    "预亏预减",
    "股权激励",
    "破净股",
    "高送转",
    "送转预期",
)


def _is_generic_concept(board_name: str) -> bool:
    name = (board_name or "").strip()
    if not name:
        return True
    return any(kw in name for kw in _GENERIC_CONCEPT_KEYWORDS)


def list_rs_ratings_page(
    db: Session,
    *,
    market: str = "CN",
    keyword: str = "",
    date: Optional[str] = None,
    min_rating: Optional[int] = None,
    cn_board_segments: Optional[List[str]] = None,
    sort_by: Optional[str] = None,
    sort_dir: str = "desc",
    preset: Optional[str] = None,
    min_amount: Optional[float] = None,
    max_bias_20: Optional[float] = None,
    industry: Optional[str] = None,
    concept_code: Optional[str] = None,
    include_short_history: bool = False,
    page: int = 1,
    page_size: int = 50,
) -> Dict[str, Any]:
    """
    分页列出预计算 RS 排行。
    market=CN → rs_ratings + stock_basic_info（支持多周期 RPS、策略预设、行业/概念共振聚合）；
    market=HK → rs_ratings_hk + stock_basic_info_hk（忽略 CN 专用参数，保持旧结构）。
    """
    from sqlalchemy import text

    from backend_api.utils.cn_listed_board_filter import normalize_multi_board_segments
    from backend_core.strategies.volume_shrink_breakout.data_loader import (
        VSB_BOARD_PREFIX_GROUPS,
    )

    mkt = (market or "CN").strip().upper()
    if mkt not in ("CN", "HK"):
        mkt = "CN"
    page = max(1, int(page or 1))
    page_size = max(1, min(200, int(page_size or 50)))

    if mkt == "HK":
        rating_table = "rs_ratings_hk"
        basic_table = "stock_basic_info_hk"
        market_filter_sql = ""
        market_params: Dict[str, Any] = {}
    else:
        rating_table = "rs_ratings"
        basic_table = "stock_basic_info"
        market_filter_sql = " AND r.market_type = 'CN'"
        market_params = {}

    asof = (date or "").strip()[:10] or None
    if not asof:
        max_sql = f"SELECT MAX(date) FROM {rating_table}"
        if mkt == "CN":
            max_sql += " WHERE market_type = 'CN' AND rs_rating IS NOT NULL"
        else:
            max_sql += " WHERE rs_rating IS NOT NULL"
        row = db.execute(text(max_sql)).fetchone()
        asof = str(row[0]).strip()[:10] if row and row[0] else None
        if not asof:
            max_sql2 = f"SELECT MAX(date) FROM {rating_table}"
            if mkt == "CN":
                max_sql2 += " WHERE market_type = 'CN'"
            row2 = db.execute(text(max_sql2)).fetchone()
            asof = str(row2[0]).strip()[:10] if row2 and row2[0] else None
    if not asof:
        return {
            "success": True,
            "data": [],
            "total": 0,
            "page": page,
            "page_size": page_size,
            "asof": None,
            "market": mkt,
            "cn_board_segments": [],
            "sector_summary": [],
            "concept_summary": [],
            "message": "尚无 RS 预计算数据",
        }

    where_parts = ["r.date = :asof"]
    params: Dict[str, Any] = {"asof": asof, **market_params}
    if market_filter_sql:
        where_parts.insert(0, "r.market_type = 'CN'")

    kw = (keyword or "").strip()
    if kw:
        where_parts.append("(r.code ILIKE :kw OR COALESCE(b.name, '') ILIKE :kw)")
        params["kw"] = f"%{kw}%"
    if min_rating is not None:
        where_parts.append("r.rs_rating >= :min_rating")
        params["min_rating"] = int(min_rating)

    board_keys: List[str] = []
    board_out: List[str] = []
    order_sql = "r.rs_rating DESC NULLS LAST, r.rs_raw DESC NULLS LAST, r.code ASC"

    if mkt == "CN":
        if not include_short_history:
            where_parts.append("r.rs_rating IS NOT NULL")

        board_keys = normalize_multi_board_segments(cn_board_segments)
        if board_keys:
            prefix_conds: List[str] = []
            pi = 0
            for key in board_keys:
                for pref in VSB_BOARD_PREFIX_GROUPS.get(key, ()):
                    pname = f"bp{pi}"
                    pi += 1
                    prefix_conds.append(f"r.code LIKE :{pname}")
                    params[pname] = f"{pref}%"
            if prefix_conds:
                where_parts.append("(" + " OR ".join(prefix_conds) + ")")
            seen_b = set()
            for k in board_keys:
                label_key = "MAIN" if k in ("SH_MAIN", "SZ_MAIN") else k
                if label_key not in seen_b:
                    seen_b.add(label_key)
                    board_out.append(label_key)

        preset_key = (preset or "").strip().lower()
        if preset_key in _RS_PRESET_SQL:
            where_parts.append(_RS_PRESET_SQL[preset_key])

        if min_amount is not None:
            where_parts.append("r.avg_amount_20 IS NOT NULL AND r.avg_amount_20 >= :min_amount")
            params["min_amount"] = float(min_amount)

        if max_bias_20 is not None:
            where_parts.append("r.bias_20 IS NOT NULL AND r.bias_20 <= :max_bias_20")
            params["max_bias_20"] = float(max_bias_20)

        ind = (industry or "").strip()
        if ind:
            where_parts.append("COALESCE(NULLIF(TRIM(b.industry), ''), '未分类') = :industry")
            params["industry"] = ind

        cc = (concept_code or "").strip()
        if cc:
            where_parts.append(
                "EXISTS (SELECT 1 FROM concept_board_constituents cbc "
                "WHERE cbc.stock_code = r.code AND cbc.board_code = :concept_code)"
            )
            params["concept_code"] = cc

        sort_key = (sort_by or "rs_rating").strip().lower()
        sort_col = _RS_SORT_WHITELIST.get(sort_key, "r.rs_rating")
        dir_sql = "ASC" if str(sort_dir or "").strip().lower() == "asc" else "DESC"
        if sort_col == "r.rs_rating" and dir_sql == "DESC":
            order_sql = "r.rs_rating DESC NULLS LAST, r.rs_raw DESC NULLS LAST, r.code ASC"
        else:
            order_sql = f"{sort_col} {dir_sql} NULLS LAST, r.rs_raw DESC NULLS LAST, r.code ASC"

    where_sql = " AND ".join(where_parts)
    total = (
        db.execute(
            text(
                f"""
                SELECT COUNT(1)
                FROM {rating_table} r
                LEFT JOIN {basic_table} b ON b.code = r.code
                WHERE {where_sql}
                """
            ),
            params,
        ).scalar()
        or 0
    )

    select_cols = (
        """
        r.code,
        b.name,
        r.date,
        r.rs_rating,
        r.rs_raw,
        r.roc_63,
        r.roc_126,
        r.roc_189,
        r.roc_252,
        r.universe_size,
        r.coverage_ratio
        """
        if mkt == "HK"
        else """
        r.code,
        b.name,
        b.industry,
        r.date,
        r.rs_rating,
        r.rs_raw,
        r.roc_63,
        r.roc_126,
        r.roc_189,
        r.roc_252,
        r.rps_20,
        r.rps_50,
        r.rps_120,
        r.rs_delta_5,
        r.rs_delta_10,
        r.rps20_delta_5,
        r.rps20_delta_10,
        r.avg_amount_20,
        r.bias_20,
        r.drawdown_250,
        r.universe_size,
        r.coverage_ratio
        """
    )

    offset = (page - 1) * page_size
    query_params = {**params, "limit": page_size, "offset": offset}
    rows = (
        db.execute(
            text(
                f"""
                SELECT
                    {select_cols}
                FROM {rating_table} r
                LEFT JOIN {basic_table} b ON b.code = r.code
                WHERE {where_sql}
                ORDER BY {order_sql}
                LIMIT :limit OFFSET :offset
                """
            ),
            query_params,
        )
        .mappings()
        .all()
    )

    data: List[Dict[str, Any]] = []
    for r in rows:
        rating = r.get("rs_rating")
        item: Dict[str, Any] = {
            "code": r.get("code"),
            "name": r.get("name"),
            "date": str(r.get("date") or "")[:10],
            "market": mkt,
            "rs_rating": int(rating) if rating is not None else None,
            "rs_raw": r.get("rs_raw"),
            "roc_63": r.get("roc_63"),
            "roc_126": r.get("roc_126"),
            "roc_189": r.get("roc_189"),
            "roc_252": r.get("roc_252"),
            "universe_size": r.get("universe_size"),
            "coverage_ratio": r.get("coverage_ratio"),
            "strength_label": strength_label(
                int(rating) if rating is not None else None
            ),
        }
        if mkt == "CN":
            ind_val = (r.get("industry") or "").strip() or "未分类"
            avg_amt = r.get("avg_amount_20")
            item.update(
                {
                    "industry": ind_val,
                    "rps_20": int(r["rps_20"]) if r.get("rps_20") is not None else None,
                    "rps_50": int(r["rps_50"]) if r.get("rps_50") is not None else None,
                    "rps_120": int(r["rps_120"]) if r.get("rps_120") is not None else None,
                    "rs_delta_5": int(r["rs_delta_5"]) if r.get("rs_delta_5") is not None else None,
                    "rs_delta_10": int(r["rs_delta_10"]) if r.get("rs_delta_10") is not None else None,
                    "rps20_delta_5": int(r["rps20_delta_5"]) if r.get("rps20_delta_5") is not None else None,
                    "rps20_delta_10": int(r["rps20_delta_10"]) if r.get("rps20_delta_10") is not None else None,
                    "avg_amount_20": float(avg_amt) if avg_amt is not None else None,
                    "avg_amount_20_yi": round(float(avg_amt) / 1e8, 2) if avg_amt is not None else None,
                    "bias_20": r.get("bias_20"),
                    "drawdown_250": r.get("drawdown_250"),
                }
            )
        data.append(item)

    sector_summary: List[Dict[str, Any]] = []
    concept_summary: List[Dict[str, Any]] = []
    if mkt == "CN" and int(total) > 0:
        try:
            sec_rows = (
                db.execute(
                    text(
                        f"""
                        SELECT
                            COALESCE(NULLIF(TRIM(b.industry), ''), '未分类') AS sector_name,
                            COUNT(1) AS sector_cnt
                        FROM rs_ratings r
                        LEFT JOIN stock_basic_info b ON b.code = r.code
                        WHERE {where_sql}
                        GROUP BY COALESCE(NULLIF(TRIM(b.industry), ''), '未分类')
                        ORDER BY sector_cnt DESC, sector_name ASC
                        LIMIT 10
                        """
                    ),
                    params,
                )
                .mappings()
                .all()
            )
            for sr in sec_rows:
                sname = sr.get("sector_name")
                scnt = sr.get("sector_cnt")
                if sname is None or scnt is None:
                    continue
                cnt_i = int(scnt)
                sector_summary.append(
                    {
                        "name": str(sname),
                        "count": cnt_i,
                        "ratio": round(cnt_i / float(total), 4),
                    }
                )
        except Exception as e:
            logger.warning("rs_ratings sector_summary failed: %s", e)

        try:
            con_rows = (
                db.execute(
                    text(
                        f"""
                        WITH filtered_codes AS (
                            SELECT DISTINCT r.code
                            FROM rs_ratings r
                            LEFT JOIN stock_basic_info b ON b.code = r.code
                            WHERE {where_sql}
                        ),
                        board_totals AS (
                            SELECT board_code, COUNT(DISTINCT stock_code) AS total_count
                            FROM concept_board_constituents
                            GROUP BY board_code
                            HAVING COUNT(DISTINCT stock_code) BETWEEN 3 AND 500
                        )
                        SELECT
                            cb.board_code AS board_code,
                            COALESCE(NULLIF(TRIM(cb.board_name), ''), cb.board_code) AS board_name,
                            COUNT(DISTINCT cbc.stock_code) AS hit_count,
                            bt.total_count AS total_count
                        FROM filtered_codes fc
                        INNER JOIN concept_board_constituents cbc ON cbc.stock_code = fc.code
                        INNER JOIN board_totals bt ON bt.board_code = cbc.board_code
                        INNER JOIN concept_board_basic_info cb ON cb.board_code = cbc.board_code
                        GROUP BY cb.board_code, cb.board_name, bt.total_count
                        HAVING COUNT(DISTINCT cbc.stock_code) >= 2
                        ORDER BY (COUNT(DISTINCT cbc.stock_code)::float * COUNT(DISTINCT cbc.stock_code)::float / bt.total_count) DESC,
                                 hit_count DESC,
                                 cb.board_code ASC
                        LIMIT 30
                        """
                    ),
                    params,
                )
                .mappings()
                .all()
            )
            for cr in con_rows:
                bcode = cr.get("board_code")
                bname = cr.get("board_name")
                hcnt = cr.get("hit_count")
                tcnt = cr.get("total_count")
                if not bcode or hcnt is None or tcnt is None or int(tcnt) <= 0:
                    continue
                if _is_generic_concept(str(bname or "")):
                    continue
                hi = int(hcnt)
                ti = int(tcnt)
                concept_summary.append(
                    {
                        "board_code": str(bcode),
                        "board_name": str(bname or bcode),
                        "hit_count": hi,
                        "total_count": ti,
                        "hit_ratio": round(hi / float(ti), 4),
                    }
                )
                if len(concept_summary) >= 10:
                    break
        except Exception as e:
            logger.warning("rs_ratings concept_summary failed: %s", e)

    return {
        "success": True,
        "data": data,
        "total": int(total),
        "page": page,
        "page_size": page_size,
        "asof": asof,
        "market": mkt,
        "cn_board_segments": board_out,
        "sector_summary": sector_summary,
        "concept_summary": concept_summary,
        "message": "ok" if data else "当前条件下无数据",
    }
