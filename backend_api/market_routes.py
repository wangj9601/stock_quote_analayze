# backend_api/market_routes.py

from fastapi import APIRouter, Body, Depends, Query
from datetime import datetime
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
import logging
import math
import random
import threading
import traceback
import sqlite3
from typing import List, Optional
from sqlalchemy.orm import Session
from sqlalchemy import desc, text
from backend_api.database import SessionLocal, get_db
from backend_api.models import (
    IndexRealtimeQuotes,
    IndustryBoardRealtimeQuotes,
    IndustryBoardConstituent,
    HKIndexRealtimeQuotes,
)
from backend_api.utils.board_code_source import (
    DEFAULT_BOARD_CODE_SOURCE,
    normalize_board_code_source,
)
from backend_api.utils.board_flow_bubbles import fetch_industry_fund_bubbles
from backend_api.utils.board_rotation import fetch_industry_rotation
from backend_api.utils.market_heatmap import fetch_market_heatmap
from backend_api.utils.industry_board_query import (
    fetch_board_recent_limit_up_stocks,
    fetch_concept_board_detail,
    fetch_concept_board_list_with_metrics,
    fetch_index_board_catalog,
    fetch_industry_board_catalog,
    fetch_industry_board_detail,
    fetch_industry_board_list_with_metrics,
    get_stock_membership_boards,
)
from backend_core.board_roles.service import (
    fetch_board_roles_payload,
    fetch_boards_roles_batch,
    extract_leader_mid_from_payload,
)

MAX_BOARD_ROLES_BATCH = 200


class BoardRolesBatchRequest(BaseModel):
    board_codes: List[str] = Field(default_factory=list, description="板块代码列表")
    board_code_source: str = Field(
        DEFAULT_BOARD_CODE_SOURCE, description="板块代码来源，默认 tonghuashun"
    )
    board_names: Optional[dict] = Field(
        None, description="可选：{board_code: board_name}，用于同花顺同名映射"
    )



router = APIRouter(prefix="/api/market", tags=["market"])
logger = logging.getLogger(__name__)

def safe_float(value):
    """安全地将值转换为浮点数，处理 NaN 和无效值（不依赖 pandas）。"""
    try:
        if value in [None, '', '-']:
            return None
        f = float(value)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except (ValueError, TypeError):
        return None

def row_to_dict(row):
    d = {}
    for c in row.__table__.columns:
        v = getattr(row, c.name)
        if isinstance(v, datetime):
            d[c.name] = v.strftime('%Y-%m-%d %H:%M:%S')
        else:
            d[c.name] = v
    return d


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


def _fetch_board_constituents_with_quotes(
    db: Session,
    board_code: str,
    limit: int,
    sort_desc: bool = True,
    *,
    board_type: str = "industry",
    board_code_source: Optional[str] = None,
    board_name: Optional[str] = None,
) -> tuple:
    """
    成分股 + 实时行情 + 龙头/中军。
    返回 (items, meta_or_none)。meta 为 None 表示来源解析失败。
    """
    payload = fetch_board_roles_payload(
        db,
        board_type=board_type,
        board_code=board_code,
        board_code_source=board_code_source,
        board_name=board_name,
        limit=limit if limit and limit < 10000 else None,
        sort_by_change=sort_desc,
    )
    if payload is None:
        return [], None
    items = list(payload.get("stocks") or [])
    if limit and limit < 10000:
        items = items[:limit]
    return items, payload

# 获取市场指数数据(修改为从数据库 index_realtime_quotes 表中获取)
@router.get("/indices")
def get_market_indices(db: Session = Depends(get_db)):
    """获取市场指数数据(从数据库 index_realtime_quotes 表中获取)"""
    def map_index_fields(row, target_code):
        """映射字段，并标准化code为前端期望的格式"""
        return {
            "code": target_code,  # 使用标准化的代码（不带sh/sz前缀）
            "name": row.name,
            "current": row.price,
            "change": row.change,
            "change_percent": row.pct_chg,
            "volume": row.volume,
            "timestamp": row.update_time,
        }
    try:
        # 定义目标指数：名称和对应的标准代码
        target_indices = {
            '000001': ['上证指数'],  # 可能有sh000001格式
            '399001': ['深证成指', '深圳成指'],  # 支持两种名称
            '399006': ['创业板指'],
            '000300': ['沪深300'],
        }
        indices_data = []
        for target_code, possible_names in target_indices.items():
            # 尝试按名称匹配（支持多种可能的名称）
            row = None
            for name in possible_names:
                row = db.query(IndexRealtimeQuotes).filter(
                    IndexRealtimeQuotes.name == name
                ).order_by(IndexRealtimeQuotes.update_time.desc()).first()
                if row:
                    break
            
            # 如果按名称没找到，尝试按代码匹配（支持sh/sz前缀格式）
            if row is None:
                # 尝试直接匹配代码
                row = db.query(IndexRealtimeQuotes).filter(
                    IndexRealtimeQuotes.code == target_code
                ).order_by(IndexRealtimeQuotes.update_time.desc()).first()
            
            # 如果还是没找到，尝试匹配带前缀的代码
            if row is None:
                # 根据代码判断市场前缀：000开头是sh，399开头是sz
                if target_code.startswith('000'):
                    prefix_code = f'sh{target_code}'
                elif target_code.startswith('399') or target_code.startswith('159'):
                    prefix_code = f'sz{target_code}'
                else:
                    prefix_code = target_code
                
                row = db.query(IndexRealtimeQuotes).filter(
                    IndexRealtimeQuotes.code == prefix_code
                ).order_by(IndexRealtimeQuotes.update_time.desc()).first()
            
            if row:
                indices_data.append(map_index_fields(row, target_code))
        
        return JSONResponse({'success': True, 'data': indices_data})
    except Exception as e:
        import traceback
        return JSONResponse({
            'success': False, 
            'message': str(e),
            'traceback': traceback.format_exc()
        })


# 首页四张卡片已展示，目录默认把它们留在卡片上，搜索时仍可命中。
_HOME_PINNED_A = ("000001", "399001", "399006", "000300")
_HOME_PINNED_HK = ("HSI", "HSTECH", "HSCI", "HSCEI")

_A_INDEX_CATALOG_CTE = """
WITH normalized AS (
    SELECT
        CASE
            WHEN btrim(code) ~* '^(sh|sz)[0-9]+$'
                THEN lpad(right(substring(btrim(code) from 3), 6), 6, '0')
            WHEN btrim(code) ~ '^[0-9]+$'
                THEN lpad(right(btrim(code), 6), 6, '0')
            WHEN btrim(code) ~* '^[0-9]+\\.(sh|sz)$'
                THEN lpad(right(regexp_replace(btrim(code), '\\D', '', 'g'), 6), 6, '0')
            ELSE upper(btrim(code))
        END AS display_code,
        name,
        price,
        change,
        pct_chg,
        update_time
    FROM index_realtime_quotes
    WHERE code IS NOT NULL AND btrim(code) <> ''
),
latest AS (
    SELECT DISTINCT ON (display_code)
        display_code AS code,
        name,
        price,
        change,
        pct_chg,
        update_time
    FROM normalized
    WHERE display_code <> '' AND display_code <> '000000'
    ORDER BY display_code, update_time DESC NULLS LAST
)
"""

_HK_INDEX_CATALOG_CTE = """
WITH latest AS (
    SELECT
        upper(btrim(code)) AS code,
        name,
        price,
        change,
        pct_chg,
        update_time
    FROM hk_index_realtime_quotes
    WHERE trade_date = (SELECT MAX(trade_date) FROM hk_index_realtime_quotes)
      AND code IS NOT NULL
      AND btrim(code) <> ''
)
"""


def normalize_catalog_market(market: str) -> str:
    m = str(market or "").strip().lower()
    if m in ("hk", "hk-stock", "h"):
        return "hk"
    return "a"


def catalog_like_pattern(keyword: str) -> str:
    """去掉 LIKE 通配符后包成包含匹配；空关键词返回空串。"""
    raw = "".join(ch for ch in str(keyword or "").strip() if ch not in "%_\\")
    if not raw:
        return ""
    return f"%{raw}%"


def _catalog_item(row, market: str) -> dict:
    code = str(row[0] or "").strip()
    return {
        "code": code,
        "name": row[1] or code,
        "current": safe_float(row[2]),
        "change": safe_float(row[3]),
        "change_percent": safe_float(row[4]),
        "timestamp": row[5],
        "market": market,
    }


@router.get("/index-catalog")
def get_index_catalog(
    market: str = Query("a", description="a 或 hk"),
    keyword: str = Query("", description="代码或名称"),
    page: int = Query(1, ge=1),
    page_size: int = Query(40, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """首页「其他指数」目录：实时表全量，默认不含首页四张卡片。"""
    mkt = normalize_catalog_market(market)
    like = catalog_like_pattern(keyword)
    kw = keyword.strip() if like else ""
    pinned = _HOME_PINNED_HK if mkt == "hk" else _HOME_PINNED_A
    cte = _HK_INDEX_CATALOG_CTE if mkt == "hk" else _A_INDEX_CATALOG_CTE
    where = """
    WHERE (
        CAST(:kw AS text) = ''
        OR COALESCE(name, '') ILIKE :like
        OR code ILIKE :like
    )
    """
    if not kw:
        where += " AND code NOT IN :pinned"
    order = """
    ORDER BY
        CASE WHEN CAST(:kw AS text) = '' THEN pct_chg END DESC NULLS LAST,
        name ASC NULLS LAST,
        code ASC
    """
    params = {
        "kw": kw,
        "like": like or "%",
        "lim": page_size,
        "off": (page - 1) * page_size,
    }
    if not kw:
        params["pinned"] = list(pinned)
    try:
        from sqlalchemy import bindparam

        def _bind(stmt):
            if not kw:
                return stmt.bindparams(bindparam("pinned", expanding=True))
            return stmt

        count_params = {"kw": kw, "like": params["like"]}
        if not kw:
            count_params["pinned"] = params["pinned"]
        count_stmt = _bind(text(cte + " SELECT COUNT(*) FROM latest " + where))
        total = int(db.execute(count_stmt, count_params).scalar() or 0)
        list_stmt = _bind(
            text(
                cte
                + """
            SELECT code, name, price, change, pct_chg, update_time
            FROM latest
            """
                + where
                + order
                + " LIMIT :lim OFFSET :off"
            )
        )
        rows = db.execute(list_stmt, params).fetchall()
        return JSONResponse(
            {
                "success": True,
                "data": [_catalog_item(row, mkt) for row in rows],
                "total": total,
                "page": page,
                "page_size": page_size,
                "market": mkt,
            }
        )
    except Exception as e:
        logger.exception("index catalog failed")
        try:
            db.rollback()
        except Exception:
            pass
        return JSONResponse(
            {
                "success": False,
                "message": "指数列表读取失败",
                "error": str(e),
                "data": [],
                "total": 0,
            },
            status_code=500,
        )


def _fetch_hk_index_header(db: Session, code: str):
    raw = str(code or "").strip()
    if not raw:
        return None
    try:
        row = db.execute(
            text(
                """
                SELECT code, name, price, change, pct_chg, volume, amount,
                       open, high, low, pre_close, update_time
                FROM hk_index_realtime_quotes
                WHERE upper(btrim(code)) = upper(btrim(:c))
                ORDER BY trade_date DESC NULLS LAST
                LIMIT 1
                """
            ),
            {"c": raw},
        ).fetchone()
    except Exception:
        logger.exception("hk index header failed")
        try:
            db.rollback()
        except Exception:
            pass
        return None
    if not row:
        return None
    display = str(row[0] or raw).strip().upper()
    return {
        "code": display,
        "ts_code": display,
        "name": row[1] or display,
        "current": safe_float(row[2]),
        "change": safe_float(row[3]),
        "change_percent": safe_float(row[4]),
        "volume": safe_float(row[5]),
        "amount": safe_float(row[6]),
        "open": safe_float(row[7]),
        "high": safe_float(row[8]),
        "low": safe_float(row[9]),
        "pre_close": safe_float(row[10]),
        "update_time": row[11],
        "asset_type": "hk_index",
    }


def _fetch_hk_index_bars(db: Session, code: str, limit: int):
    raw = str(code or "").strip()
    if not raw:
        return []
    try:
        rows = db.execute(
            text(
                """
                SELECT date, open, high, low, close, volume, amount
                FROM hk_index_historical_quotes
                WHERE upper(btrim(code)) = upper(btrim(:c))
                ORDER BY date DESC
                LIMIT :lim
                """
            ),
            {"c": raw, "lim": int(limit)},
        ).fetchall()
    except Exception:
        logger.exception("hk index bars failed")
        try:
            db.rollback()
        except Exception:
            pass
        return []
    bars = []
    for r in reversed(rows or []):
        d = r[0]
        ds = d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else str(d or "")[:10]
        bars.append(
            {
                "date": ds,
                "open": safe_float(r[1]) or 0,
                "high": safe_float(r[2]) or 0,
                "low": safe_float(r[3]) or 0,
                "close": safe_float(r[4]) or 0,
                "volume": safe_float(r[5]) or 0,
                "amount": safe_float(r[6]) or 0,
            }
        )
    return bars


@router.get("/index/{code}")
def get_market_index_detail(code: str, db: Session = Depends(get_db)):
    """单指数详情抬头（实时表 + 身份解析）。"""
    try:
        from backend_core.analysis.index_bars import (
            fetch_index_realtime_quote,
            resolve_index_identity,
        )

        ident = resolve_index_identity(db, code)
        if not ident.get("ok"):
            hk = _fetch_hk_index_header(db, code)
            if hk:
                return JSONResponse({"success": True, "data": hk})
            return JSONResponse(
                {"success": False, "message": ident.get("message") or "未找到指数"},
                status_code=int(ident.get("http_status") or 404),
            )
        quote = fetch_index_realtime_quote(db, ident["code"]) or {}
        data = {
            "code": ident["code"],
            "ts_code": ident["ts_code"],
            "name": ident.get("name") or quote.get("name"),
            "current": quote.get("current_price"),
            "change": quote.get("change"),
            "change_percent": quote.get("change_percent"),
            "volume": quote.get("volume"),
            "amount": quote.get("amount"),
            "open": quote.get("open"),
            "high": quote.get("high"),
            "low": quote.get("low"),
            "pre_close": quote.get("pre_close"),
            "update_time": quote.get("update_time"),
            "asset_type": "index",
        }
        return JSONResponse({"success": True, "data": data})
    except Exception as e:
        return JSONResponse(
            {"success": False, "message": str(e), "traceback": traceback.format_exc()}
        )


@router.get("/index/{code}/kline")
def get_market_index_kline(
    code: str,
    limit: int = Query(120, ge=20, le=800),
    db: Session = Depends(get_db),
):
    """指数日 K（index_historical_quotes，正序）。"""
    try:
        from backend_core.analysis.index_bars import (
            load_index_ohlc_asc,
            resolve_index_identity,
        )

        ident = resolve_index_identity(db, code)
        if not ident.get("ok"):
            hk = _fetch_hk_index_header(db, code)
            bars = _fetch_hk_index_bars(db, code, int(limit))
            if hk or bars:
                return JSONResponse(
                    {
                        "success": True,
                        "data": {
                            "code": (hk or {}).get("code") or str(code).strip().upper(),
                            "ts_code": (hk or {}).get("ts_code") or str(code).strip().upper(),
                            "name": (hk or {}).get("name") or str(code).strip(),
                            "bars": bars,
                        },
                    }
                )
            return JSONResponse(
                {"success": False, "message": ident.get("message") or "未找到指数"},
                status_code=int(ident.get("http_status") or 404),
            )
        bars = load_index_ohlc_asc(db, ident["code"], lookback=int(limit), asof=None)
        return JSONResponse(
            {
                "success": True,
                "data": {
                    "code": ident["code"],
                    "ts_code": ident["ts_code"],
                    "name": ident.get("name"),
                    "bars": bars,
                },
            }
        )
    except Exception as e:
        return JSONResponse(
            {"success": False, "message": str(e), "traceback": traceback.format_exc()}
        )


def _board_kind_or_400(raw: Optional[str]):
    kind = (raw or "industry").strip().lower()
    if kind not in ("industry", "concept"):
        return None
    return kind


@router.get("/fund-bubbles")
def get_industry_fund_bubbles(
    board_kind: str = Query("industry", description="industry 行业 | concept 概念"),
    include_rotation: bool = Query(True, description="是否叠加相对轮动象限与交叉信号"),
    db: Session = Depends(get_db),
):
    """收盘后的同花顺行业或概念资金气泡。"""
    kind = _board_kind_or_400(board_kind)
    if kind is None:
        return JSONResponse(
            {"success": False, "message": "board_kind 应为 industry 或 concept"},
            status_code=400,
        )
    try:
        data = fetch_industry_fund_bubbles(
            db, board_kind=kind, include_rotation=include_rotation
        )
        return JSONResponse({"success": True, "data": data})
    except Exception as e:
        return JSONResponse(
            {
                "success": False,
                "message": "获取行业资金气泡失败",
                "error": str(e),
                "traceback": traceback.format_exc(),
            },
            status_code=500,
        )


@router.get("/rotation")
def get_industry_rotation(
    benchmark: str = Query("000300", description="基准指数，默认沪深300"),
    window: int = Query(10, ge=5, le=30, description="RS 与 RS-Ratio 的平滑窗口"),
    lookback: int = Query(250, ge=40, le=500, description="基准交易日根数（含平滑预热）"),
    board_kind: str = Query("industry", description="industry 行业 | concept 概念"),
    db: Session = Depends(get_db),
):
    """行业或概念相对轮动。返回可回放的日序列，拖尾由前端截取。"""
    kind = _board_kind_or_400(board_kind)
    if kind is None:
        return JSONResponse(
            {"success": False, "message": "board_kind 应为 industry 或 concept"},
            status_code=400,
        )
    try:
        data = fetch_industry_rotation(
            db,
            benchmark=benchmark,
            window=window,
            lookback=lookback,
            board_kind=kind,
        )
        return JSONResponse({"success": True, "data": data})
    except Exception as e:
        return JSONResponse(
            {
                "success": False,
                "message": "获取相对轮动失败",
                "error": str(e),
                "traceback": traceback.format_exc(),
            },
            status_code=500,
        )


@router.get("/heatmap")
def get_market_heatmap(
    board_kind: str = Query("industry", description="industry 行业 | concept 概念"),
    db: Session = Depends(get_db),
):
    """A 股同花顺热力图。行业一票一块，概念按所属概念重叠。"""
    kind = _board_kind_or_400(board_kind)
    if kind is None:
        return JSONResponse(
            {"success": False, "message": "board_kind 应为 industry 或 concept"},
            status_code=400,
        )
    try:
        data = fetch_market_heatmap(db, board_kind=kind)
        return JSONResponse({"success": True, "data": data})
    except Exception as e:
        return JSONResponse(
            {
                "success": False,
                "message": "获取热力图失败",
                "error": str(e),
                "traceback": traceback.format_exc(),
            },
            status_code=500,
        )


# 获取当日最新板块行情，按涨幅降序排序
@router.get("/industry_board")
def get_industry_board(db: Session = Depends(get_db)):
    """获取最新快照日期的行业板块行情，按涨幅降序排序（每板块取最新一条）。"""
    try:
        rows = db.execute(
            text(
                """
                WITH latest_day AS (
                    SELECT SUBSTR(CAST(MAX(update_time) AS TEXT), 1, 10) AS dt
                    FROM industry_board_realtime_quotes
                    WHERE update_time IS NOT NULL
                ),
                latest_per_board AS (
                    SELECT DISTINCT ON (q.board_code)
                           q.board_code,
                           q.board_name,
                           q.latest_price,
                           q.change_amount,
                           q.change_percent,
                           q.total_market_value,
                           q.volume,
                           q.amount,
                           q.turnover_rate,
                           q.up_count,
                           q.down_count,
                           q.leading_stock_name,
                           q.leading_stock_code,
                           q.leading_stock_change_percent,
                           q.update_time
                    FROM industry_board_realtime_quotes q
                    CROSS JOIN latest_day d
                    WHERE d.dt IS NOT NULL
                      AND SUBSTR(CAST(q.update_time AS TEXT), 1, 10) = d.dt
                    ORDER BY q.board_code, q.update_time DESC NULLS LAST
                )
                SELECT *
                FROM latest_per_board
                ORDER BY change_percent DESC NULLS LAST, update_time DESC NULLS LAST
                """
            )
        ).mappings().all()
        data = []
        for row in rows:
            d = dict(row)
            if isinstance(d.get("update_time"), datetime):
                d["update_time"] = d["update_time"].strftime('%Y-%m-%d %H:%M:%S')
            if not d.get("board_name") and d.get("board_code"):
                d["board_name"] = d["board_code"]
            data.append(d)
        return JSONResponse({'success': True, 'data': data})
    except Exception as e:
        tb = traceback.format_exc()
        return JSONResponse({
            'success': False, 'message': '获取板块行情数据失败',
            'error': str(e),
            'traceback': tb
        }, status_code=500)

# 行业板块目录（仅 basic_info，供 GMS 筛选等下拉使用）
@router.get("/industry_board/catalog")
def get_industry_board_catalog(
    board_code_source: Optional[str] = Query(
        None, description="可选：按来源过滤，如 tonghuashun"
    ),
    db: Session = Depends(get_db),
):
    """行业板块代码/名称列表；含代码来源，同名不同来源可并存。"""
    try:
        data = fetch_industry_board_catalog(
            db, board_code_source=board_code_source
        )
        return JSONResponse({"success": True, "data": data})
    except Exception as e:
        tb = traceback.format_exc()
        return JSONResponse(
            {
                "success": False,
                "message": "获取行业板块列表失败",
                "error": str(e),
                "traceback": tb,
            },
            status_code=500,
        )


@router.get("/industry_board/list")
def get_industry_board_list(
    board_code_source: str = Query(
        DEFAULT_BOARD_CODE_SOURCE,
        description="板块代码来源，默认 tonghuashun（全量列表）",
    ),
    db: Session = Depends(get_db),
):
    """行情页行业板列表：同花顺全量 + 实时行情字段 + 成分数 + 批量斜率。"""
    try:
        src = normalize_board_code_source(board_code_source) or DEFAULT_BOARD_CODE_SOURCE
        data = fetch_industry_board_list_with_metrics(db, board_code_source=src)
        return JSONResponse(
            {
                "success": True,
                "data": data,
                "total": len(data),
                "board_code_source": src,
            }
        )
    except Exception as e:
        tb = traceback.format_exc()
        return JSONResponse(
            {
                "success": False,
                "message": "获取行业板块列表失败",
                "error": str(e),
                "traceback": tb,
            },
            status_code=500,
        )


def _parse_board_codes_csv(raw: Optional[str]) -> Optional[List[str]]:
    if raw is None or not str(raw).strip():
        return None
    codes = [c.strip() for c in str(raw).split(",") if c.strip()]
    return codes or None


def _run_sector_slope_refresh_job(
    *,
    board_kind: str,
    board_code_source: str,
    board_codes: Optional[List[str]],
) -> dict:
    """独立会话执行斜率刷新（供同步接口与后台线程复用）。"""
    from backend_core.board_metrics.sector_slope_store import (
        ALLOWED_SLOPE_BOARD_CODE_SOURCE,
        refresh_board_sector_slopes,
        write_slope_collect_log,
    )

    src = normalize_board_code_source(board_code_source) or ALLOWED_SLOPE_BOARD_CODE_SOURCE
    kind = (board_kind or "industry").strip().lower()
    kinds = ["industry", "concept"] if kind == "both" else [kind]
    op_by_kind = {
        "industry": "industry_board_sector_slope",
        "concept": "concept_board_sector_slope",
    }
    write_slope_collect_log(
        operation_type="industry_board_sector_slope",
        operation_desc=f"开始：手动刷新斜率 board_kind={kind}",
        affected_rows=0,
        status="start",
    )
    session = SessionLocal()
    results = []
    try:
        for k in kinds:
            op = op_by_kind.get(k, "industry_board_sector_slope")
            try:
                written, total = refresh_board_sector_slopes(
                    session,
                    board_kind=k,
                    board_codes=board_codes,
                    board_code_source=src,
                    member_limit=None,
                    commit=True,
                )
                results.append(
                    {"board_kind": k, "written": int(written), "total": int(total)}
                )
                if total == 0:
                    st, err = "success", "无同花顺板可算"
                elif written <= 0:
                    st, err = "fail", f"尝试 {total} 板均无有效斜率写入"
                elif written < total:
                    st, err = "partial", f"写入 {written}/{total}"
                else:
                    st, err = "success", None
                write_slope_collect_log(
                    operation_type=op,
                    operation_desc=f"手动刷新同花顺{k}板斜率入库",
                    affected_rows=written,
                    status=st,
                    error_message=err,
                )
            except Exception as kind_err:
                logger.exception("sector slope refresh kind=%s failed: %s", k, kind_err)
                try:
                    session.rollback()
                except Exception:
                    pass
                results.append(
                    {
                        "board_kind": k,
                        "written": 0,
                        "total": 0,
                        "error": str(kind_err),
                    }
                )
                write_slope_collect_log(
                    operation_type=op,
                    operation_desc=f"手动刷新同花顺{k}板斜率入库",
                    affected_rows=0,
                    status="fail",
                    error_message=str(kind_err),
                )
        any_fail = any(r.get("error") for r in results) or any(
            int(r.get("written") or 0) <= 0 and int(r.get("total") or 0) > 0
            for r in results
        )
        return {
            "success": not any_fail,
            "board_code_source": src,
            "results": results,
            "written": sum(int(r.get("written") or 0) for r in results),
            "total": sum(int(r.get("total") or 0) for r in results),
        }
    except Exception as e:
        logger.exception("sector slope refresh job failed: %s", e)
        try:
            session.rollback()
        except Exception:
            pass
        write_slope_collect_log(
            operation_type="industry_board_sector_slope",
            operation_desc="手动刷新斜率失败",
            affected_rows=0,
            status="fail",
            error_message=str(e),
        )
        return {"success": False, "message": str(e), "results": results}
    finally:
        session.close()


@router.post("/industry_board/refresh_sector_slopes")
def refresh_industry_board_sector_slopes(
    board_code_source: str = Query(
        DEFAULT_BOARD_CODE_SOURCE,
        description="仅 tonghuashun 会计算；其它来源直接跳过",
    ),
    board_kind: str = Query(
        "industry",
        description="industry / concept / both（默认仅行业板）",
    ),
    board_codes: Optional[str] = Query(
        None,
        description="逗号分隔板码；空则全量同花顺对应表",
    ),
    sync: bool = Query(
        False,
        description="True 同步等待结果；False（默认）后台异步，避免全量超时",
    ),
):
    """手动刷新同花顺行业/概念板量权斜率并入库（复用采集后 refresh 逻辑）。

    行情列表只读库；库空时点此按钮或等下次行业板实时采集成功后的挂载刷新。
    打开详情时若单板缺失会现算入库，不必每次打开列表全量现算。
    """
    codes = _parse_board_codes_csv(board_codes)
    kind = (board_kind or "industry").strip().lower()
    if kind not in ("industry", "concept", "both"):
        return JSONResponse(
            {"success": False, "message": "board_kind 须为 industry / concept / both"},
            status_code=400,
        )
    src = normalize_board_code_source(board_code_source) or DEFAULT_BOARD_CODE_SOURCE
    if src != DEFAULT_BOARD_CODE_SOURCE:
        return JSONResponse(
            {
                "success": False,
                "message": f"斜率仅支持 tonghuashun，当前来源={src}",
                "written": 0,
                "total": 0,
            },
            status_code=400,
        )

    if sync:
        out = _run_sector_slope_refresh_job(
            board_kind=kind,
            board_code_source=src,
            board_codes=codes,
        )
        status = 200 if out.get("success") else 500
        return JSONResponse(out, status_code=status)

    def _bg():
        out = _run_sector_slope_refresh_job(
            board_kind=kind,
            board_code_source=src,
            board_codes=codes,
        )
        logger.info(
            "async refresh_sector_slopes done: success=%s written=%s total=%s",
            out.get("success"),
            out.get("written"),
            out.get("total"),
        )

    threading.Thread(target=_bg, daemon=True, name="industry-board-slope-refresh").start()
    kind_label = {
        "industry": "行业板",
        "concept": "概念板",
        "both": "行业/概念板",
    }.get(kind, "板块")
    return JSONResponse(
        {
            "success": True,
            "async": True,
            "message": (
                f"已启动后台斜率刷新（同花顺{kind_label}），"
                "完成后重新加载列表即可看到数值"
            ),
            "board_code_source": src,
            "board_kind": kind,
            "board_codes": codes,
        }
    )


@router.get("/industry_board/{board_code}/detail")
def get_industry_board_detail(
    board_code: str,
    board_code_source: str = Query(
        DEFAULT_BOARD_CODE_SOURCE, description="板块代码来源，默认 tonghuashun"
    ),
    board_name: Optional[str] = Query(None, description="可选：用于同名映射到同花顺板"),
    include_roles: bool = Query(True, description="是否附带龙头/中军"),
    compute_slope_if_missing: bool = Query(
        True, description="库中无斜率时是否现算全成分并入库"
    ),
    db: Session = Depends(get_db),
):
    """行业板详情：基本信息、实时行情、斜率与走弱判断、可选龙头/中军。"""
    try:
        data = fetch_industry_board_detail(
            db,
            board_code,
            board_code_source=board_code_source,
            board_name=board_name,
            include_roles=include_roles,
            compute_slope_if_missing=compute_slope_if_missing,
        )
        if not data:
            return JSONResponse(
                {
                    "success": False,
                    "message": (
                        f"未找到来源为 "
                        f"{board_code_source or DEFAULT_BOARD_CODE_SOURCE} "
                        f"的行业板块 {board_code}"
                    ),
                },
                status_code=404,
            )
        return JSONResponse({"success": True, "data": data})
    except Exception as e:
        tb = traceback.format_exc()
        return JSONResponse(
            {
                "success": False,
                "message": "获取行业板块详情失败",
                "error": str(e),
                "traceback": tb,
            },
            status_code=500,
        )


def _parse_slope_windows_query(raw: Optional[str]) -> list:
    from backend_core.board_metrics.sector_slope_store import DEFAULT_SLOPE_WINDOWS

    if not raw or not str(raw).strip():
        return list(DEFAULT_SLOPE_WINDOWS)
    out = []
    seen = set()
    for part in str(raw).replace("，", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            w = int(part)
        except ValueError:
            continue
        if w <= 0 or w in seen:
            continue
        seen.add(w)
        out.append(w)
    return out or list(DEFAULT_SLOPE_WINDOWS)


def _board_sector_slope_series_response(
    db: Session,
    *,
    board_code: str,
    board_kind: str,
    days: int,
    windows: Optional[str],
    asof_date: Optional[str],
):
    from backend_core.board_metrics.sector_slope_store import (
        load_board_sector_slope_series,
    )

    data = load_board_sector_slope_series(
        db,
        board_code,
        board_kind=board_kind,
        windows=_parse_slope_windows_query(windows),
        days=days,
        asof_date=asof_date,
    )
    return JSONResponse({"success": True, "data": data})


@router.get("/industry_board/{board_code}/sector_slope_series")
def get_industry_board_sector_slope_series(
    board_code: str,
    days: int = Query(60, ge=5, le=500, description="每个窗口最多返回最近 N 个交易日点"),
    windows: Optional[str] = Query(
        "5,10,20,60,120",
        description="逗号分隔窗口，默认 5,10,20,60,120",
    ),
    asof_date: Optional[str] = Query(None, description="可选截止日期 YYYY-MM-DD"),
    db: Session = Depends(get_db),
):
    """行业板斜率趋势序列：多窗口历史点，供详情页趋势图。"""
    try:
        return _board_sector_slope_series_response(
            db,
            board_code=board_code,
            board_kind="industry",
            days=days,
            windows=windows,
            asof_date=asof_date,
        )
    except Exception as e:
        tb = traceback.format_exc()
        return JSONResponse(
            {
                "success": False,
                "message": "获取行业板块斜率趋势失败",
                "error": str(e),
                "traceback": tb,
            },
            status_code=500,
        )


@router.get("/concept_board/list")
def get_concept_board_list(
    board_code_source: str = Query(
        DEFAULT_BOARD_CODE_SOURCE,
        description="板块代码来源，默认 tonghuashun（全量列表）",
    ),
    db: Session = Depends(get_db),
):
    """行情页概念板列表：同花顺全量 + 成分数 + 批量斜率（无独立实时行情表）。"""
    try:
        src = normalize_board_code_source(board_code_source) or DEFAULT_BOARD_CODE_SOURCE
        data = fetch_concept_board_list_with_metrics(db, board_code_source=src)
        return JSONResponse(
            {
                "success": True,
                "data": data,
                "total": len(data),
                "board_code_source": src,
                "board_kind": "concept",
            }
        )
    except Exception as e:
        tb = traceback.format_exc()
        return JSONResponse(
            {
                "success": False,
                "message": "获取概念板块列表失败",
                "error": str(e),
                "traceback": tb,
            },
            status_code=500,
        )


@router.get("/concept_board/{board_code}/detail")
def get_concept_board_detail(
    board_code: str,
    board_code_source: str = Query(
        DEFAULT_BOARD_CODE_SOURCE, description="板块代码来源，默认 tonghuashun"
    ),
    board_name: Optional[str] = Query(None, description="可选：板名称"),
    include_roles: bool = Query(True, description="是否附带龙头/中军"),
    compute_slope_if_missing: bool = Query(
        True, description="库中无斜率时是否现算全成分并入库"
    ),
    db: Session = Depends(get_db),
):
    """概念板详情：斜率与强弱、龙头/中军；实时指数类字段可能为空。"""
    try:
        data = fetch_concept_board_detail(
            db,
            board_code,
            board_code_source=board_code_source,
            board_name=board_name,
            include_roles=include_roles,
            compute_slope_if_missing=compute_slope_if_missing,
        )
        if not data:
            return JSONResponse(
                {
                    "success": False,
                    "message": (
                        f"未找到来源为 "
                        f"{board_code_source or DEFAULT_BOARD_CODE_SOURCE} "
                        f"的概念板块 {board_code}"
                    ),
                },
                status_code=404,
            )
        return JSONResponse({"success": True, "data": data})
    except Exception as e:
        tb = traceback.format_exc()
        return JSONResponse(
            {
                "success": False,
                "message": "获取概念板块详情失败",
                "error": str(e),
                "traceback": tb,
            },
            status_code=500,
        )


@router.get("/concept_board/{board_code}/sector_slope_series")
def get_concept_board_sector_slope_series(
    board_code: str,
    days: int = Query(60, ge=5, le=500, description="每个窗口最多返回最近 N 个交易日点"),
    windows: Optional[str] = Query(
        "5,10,20,60,120",
        description="逗号分隔窗口，默认 5,10,20,60,120",
    ),
    asof_date: Optional[str] = Query(None, description="可选截止日期 YYYY-MM-DD"),
    db: Session = Depends(get_db),
):
    """概念板斜率趋势序列：多窗口历史点，供详情页趋势图。"""
    try:
        return _board_sector_slope_series_response(
            db,
            board_code=board_code,
            board_kind="concept",
            days=days,
            windows=windows,
            asof_date=asof_date,
        )
    except Exception as e:
        tb = traceback.format_exc()
        return JSONResponse(
            {
                "success": False,
                "message": "获取概念板块斜率趋势失败",
                "error": str(e),
                "traceback": tb,
            },
            status_code=500,
        )


@router.post("/concept_board/refresh_sector_slopes")
def refresh_concept_board_sector_slopes(
    board_code_source: str = Query(DEFAULT_BOARD_CODE_SOURCE),
    board_codes: Optional[str] = Query(None),
    sync: bool = Query(False),
):
    """手动刷新同花顺概念板斜率（复用行业板刷新任务，board_kind=concept）。"""
    return refresh_industry_board_sector_slopes(
        board_code_source=board_code_source,
        board_kind="concept",
        board_codes=board_codes,
        sync=sync,
    )


# 获取概念板块列表（基本信息表）
@router.get("/concept_board")
def get_concept_board(db: Session = Depends(get_db)):
    """获取概念板块列表（从 concept_board_basic_info 读取，含代码来源）。"""
    try:
        from backend_api.utils.board_code_source import (
            LEGACY_DEFAULT_BOARD_CODE_SOURCE,
            board_code_source_label,
            resolve_board_code_source,
        )

        rows = db.execute(
            text(
                """
                SELECT b.board_code, b.board_name, b.create_date,
                       COALESCE(b.trade_observe_flag, FALSE) AS trade_observe_flag,
                       b.board_code_source,
                       COALESCE(cnt.n, 0) AS stock_count
                FROM concept_board_basic_info b
                LEFT JOIN (
                    SELECT board_code, COUNT(*) AS n
                    FROM concept_board_constituents
                    GROUP BY board_code
                ) cnt ON cnt.board_code = b.board_code
                WHERE b.board_code IS NOT NULL AND TRIM(b.board_code) <> ''
                  AND COALESCE(b.frontend_visible_flag, TRUE) = TRUE
                ORDER BY b.create_date DESC NULLS LAST, b.board_code
                """
            )
        ).fetchall()
        data = []
        for row in rows:
            source = resolve_board_code_source(
                row[4], fallback=LEGACY_DEFAULT_BOARD_CODE_SOURCE
            )
            try:
                stock_count = int(row[5] or 0)
            except (TypeError, ValueError):
                stock_count = 0
            data.append(
                {
                    "board_code": row[0],
                    "board_name": row[1],
                    "create_date": row[2].isoformat() if row[2] else None,
                    "trade_observe_flag": bool(row[3]),
                    "board_code_source": source,
                    "board_code_source_label": board_code_source_label(source),
                    "stock_count": stock_count,
                    "member_count": stock_count,
                }
            )
        return JSONResponse({"success": True, "data": data})
    except Exception as e:
        tb = traceback.format_exc()
        return JSONResponse(
            {
                "success": False,
                "message": "获取概念板块列表失败",
                "error": str(e),
                "traceback": tb,
            },
            status_code=500,
        )


@router.get("/index_board")
def get_index_board(db: Session = Depends(get_db)):
    """获取指数板块列表（从 index_board_basic_info 读取，含代码来源）。"""
    try:
        from backend_api.utils.board_code_source import (
            LEGACY_DEFAULT_BOARD_CODE_SOURCE,
            board_code_source_label,
            resolve_board_code_source,
        )

        data = fetch_index_board_catalog(db, frontend_only=True)
        for item in data:
            source = resolve_board_code_source(
                item.get("board_code_source"), fallback=LEGACY_DEFAULT_BOARD_CODE_SOURCE
            )
            item["board_code_source"] = source
            item["board_code_source_label"] = item.get(
                "board_code_source_label"
            ) or board_code_source_label(source)
            if "member_count" not in item and "stock_count" in item:
                item["member_count"] = item.get("stock_count")
        return JSONResponse({"success": True, "data": data})
    except Exception as e:
        tb = traceback.format_exc()
        return JSONResponse(
            {
                "success": False,
                "message": "获取指数板块列表失败",
                "error": str(e),
                "traceback": tb,
            },
            status_code=500,
        )


@router.get("/index_board/{board_code}/roles")
def get_index_board_roles(
    board_code: str,
    board_code_source: str = Query(
        DEFAULT_BOARD_CODE_SOURCE, description="板块代码来源，默认 tonghuashun"
    ),
    board_name: Optional[str] = Query(None, description="可选：板名称"),
    db: Session = Depends(get_db),
):
    """指数板龙头/中军摘要（选股页展示用）。"""
    try:
        payload = fetch_board_roles_payload(
            db,
            board_type="index",
            board_code=board_code,
            board_code_source=board_code_source,
            board_name=board_name,
            limit=None,
        )
        data = extract_leader_mid_from_payload(payload)
        if not data.get("board_code"):
            return JSONResponse(
                {"success": False, "message": "未找到指数板块或成分", "data": data},
                status_code=404,
            )
        return JSONResponse({"success": True, "data": data})
    except Exception as e:
        tb = traceback.format_exc()
        return JSONResponse(
            {
                "success": False,
                "message": "获取指数板龙头/中军失败",
                "error": str(e),
                "traceback": tb,
            },
            status_code=500,
        )


# 获取港股指数数据
@router.get("/hk-indices")
def get_hk_market_indices(db: Session = Depends(get_db)):
    """获取港股指数数据（从数据库 hk_index_realtime_quotes 表中获取当前日期的数据）"""
    try:
        # 获取当前日期
        current_date = datetime.now().strftime('%Y-%m-%d')
        
        # 查询当前日期的所有港股指数数据，如果没有则查询最新日期的数据
        rows = db.query(HKIndexRealtimeQuotes).filter(
            HKIndexRealtimeQuotes.trade_date == current_date
        ).all()
        
        # 如果当前日期没有数据，查询最新日期的数据
        if not rows:
            # 获取最新的交易日期
            latest_date_row = db.query(HKIndexRealtimeQuotes).order_by(
                desc(HKIndexRealtimeQuotes.trade_date)
            ).first()
            
            if latest_date_row:
                latest_date = latest_date_row.trade_date
                rows = db.query(HKIndexRealtimeQuotes).filter(
                    HKIndexRealtimeQuotes.trade_date == latest_date
                ).all()
        
        indices_data = []
        if rows:
            for row in rows:
                indices_data.append({
                    'code': row.code,
                    'name': row.name,
                    'current': row.price,
                    'change': row.change,
                    'change_percent': row.pct_chg,
                    'volume': row.volume or 0,
                    'timestamp': row.update_time or datetime.now().isoformat()
                })
        
        if indices_data:
            return JSONResponse({'success': True, 'data': indices_data})
        else:
            # 如果数据库没有数据，返回空数据提示
            return JSONResponse({
                'success': False,
                'message': '数据库中暂无港股指数数据，请先运行数据采集任务',
                'data': []
            })
        
    except Exception as e:
        import traceback
        tb = traceback.format_exc()
        print(f'[get_hk_market_indices] 获取港股指数数据异常: {str(e)}')
        print(tb)
        return JSONResponse({
            'success': False,
            'message': f'获取港股指数数据失败: {str(e)}',
            'error': str(e),
            'traceback': tb
        }, status_code=500)

def _board_stocks_response(
    db: Session,
    *,
    board_type: str,
    board_code: str,
    board_code_source: Optional[str],
    board_name: Optional[str],
    page: int,
    page_size: int,
):
    all_items, meta = _fetch_board_constituents_with_quotes(
        db,
        board_code,
        limit=10000,
        board_type=board_type,
        board_code_source=board_code_source,
        board_name=board_name,
    )
    if meta is None:
        return JSONResponse(
            {
                "success": False,
                "message": (
                    f"未找到来源为 "
                    f"{board_code_source or DEFAULT_BOARD_CODE_SOURCE} "
                    f"的板块 {board_code}（不回退其它来源成分）"
                ),
            },
            status_code=404,
        )
    total = int(meta.get("total") or len(all_items))
    start = (page - 1) * page_size
    items = all_items[start : start + page_size]
    return JSONResponse(
        {
            "success": True,
            "data": {
                "board_code": meta["board_code"],
                "board_name": meta["board_name"],
                "board_code_source": meta["board_code_source"],
                "board_code_source_label": meta["board_code_source_label"],
                "board_change_percent_est": meta.get("board_change_percent_est"),
                "stocks": items,
                "total": total,
                "page": page,
                "page_size": page_size,
                "data_source": meta.get("data_source"),
            },
        }
    )


def _board_top_stocks_response(
    db: Session,
    *,
    board_type: str,
    board_code: str,
    board_code_source: Optional[str],
    board_name: Optional[str],
    limit: int,
):
    top_stocks, meta = _fetch_board_constituents_with_quotes(
        db,
        board_code,
        limit=limit,
        board_type=board_type,
        board_code_source=board_code_source,
        board_name=board_name,
    )
    if meta is None:
        # 显式东财且无 basic_info 映射时，允许回退东财实时领涨（无角色）
        src = (board_code_source or DEFAULT_BOARD_CODE_SOURCE).strip().lower()
        if board_type == "industry" and src == "eastmoney":
            board_data = (
                db.query(IndustryBoardRealtimeQuotes)
                .filter(IndustryBoardRealtimeQuotes.board_code == board_code)
                .first()
            )
            display_name = (
                (board_data.board_name if board_data else None)
                or board_name
                or board_code
            )
            if board_data and board_data.leading_stock_name:
                return JSONResponse(
                    {
                        "success": True,
                        "data": {
                            "board_code": board_code,
                            "board_name": display_name,
                            "board_code_source": "eastmoney",
                            "board_code_source_label": "东方财富",
                            "top_stocks": [
                                {
                                    "code": board_data.leading_stock_code or "",
                                    "name": board_data.leading_stock_name,
                                    "change_percent": board_data.leading_stock_change_percent
                                    or 0.0,
                                }
                            ],
                            "total_stocks": 1,
                            "data_source": "industry_board_realtime_quotes",
                        },
                    }
                )
        return JSONResponse(
            {
                "success": False,
                "message": (
                    f"未找到来源为 "
                    f"{board_code_source or DEFAULT_BOARD_CODE_SOURCE} "
                    f"的板块 {board_code}（不回退其它来源成分）"
                ),
            },
            status_code=404,
        )

    if not top_stocks:
        return JSONResponse(
            {
                "success": False,
                "message": (
                    f"板块 {meta['board_name']} 暂无成分股数据，请先同步该来源成分股"
                ),
            }
        )

    return JSONResponse(
        {
            "success": True,
            "data": {
                "board_code": meta["board_code"],
                "board_name": meta["board_name"],
                "board_code_source": meta["board_code_source"],
                "board_code_source_label": meta["board_code_source_label"],
                "board_change_percent_est": meta.get("board_change_percent_est"),
                "top_stocks": top_stocks,
                "total_stocks": len(top_stocks),
                "data_source": meta.get("data_source"),
            },
        }
    )


@router.post("/industry_board/roles/batch")
def post_industry_board_roles_batch(
    body: BoardRolesBatchRequest = Body(...),
    db: Session = Depends(get_db),
):
    """批量获取行业板龙头/中军摘要（上限 200 板，解析失败进入 missing_codes）。"""
    return _handle_board_roles_batch("industry", body, db)


@router.post("/concept_board/roles/batch")
def post_concept_board_roles_batch(
    body: BoardRolesBatchRequest = Body(...),
    db: Session = Depends(get_db),
):
    """批量获取概念板龙头/中军摘要（上限 200 板，解析失败进入 missing_codes）。"""
    return _handle_board_roles_batch("concept", body, db)


def _handle_board_roles_batch(
    board_type: str,
    body: BoardRolesBatchRequest,
    db: Session,
):
    raw_codes = [str(c or "").strip() for c in (body.board_codes or []) if str(c or "").strip()]
    uniq_codes = list(dict.fromkeys(raw_codes))
    if not uniq_codes:
        return JSONResponse(
            {"success": False, "message": "请提供至少一个板块代码"},
            status_code=400,
        )
    if len(uniq_codes) > MAX_BOARD_ROLES_BATCH:
        return JSONResponse(
            {
                "success": False,
                "message": f"单次最多查询 {MAX_BOARD_ROLES_BATCH} 个板块，当前 {len(uniq_codes)} 个",
            },
            status_code=400,
        )
    try:
        data = fetch_boards_roles_batch(
            db,
            board_type=board_type,
            board_codes=uniq_codes,
            board_code_source=body.board_code_source or DEFAULT_BOARD_CODE_SOURCE,
            board_names=body.board_names if isinstance(body.board_names, dict) else None,
        )
        return JSONResponse({"success": True, "data": data})
    except Exception as e:
        tb = traceback.format_exc()
        label = "概念板" if board_type == "concept" else "行业板"
        return JSONResponse(
            {
                "success": False,
                "message": f"批量获取{label}龙头/中军失败",
                "error": str(e),
                "traceback": tb,
            },
            status_code=500,
        )


@router.get("/industry_board/{board_code}/roles")
def get_industry_board_roles(
    board_code: str,
    board_code_source: str = Query(
        DEFAULT_BOARD_CODE_SOURCE, description="板块代码来源，默认 tonghuashun"
    ),
    board_name: Optional[str] = Query(None, description="可选：用于同名映射到同花顺板"),
    db: Session = Depends(get_db),
):
    """行业板龙头/中军摘要（选股页展示用）。"""
    try:
        payload = fetch_board_roles_payload(
            db,
            board_type="industry",
            board_code=board_code,
            board_code_source=board_code_source,
            board_name=board_name,
            limit=None,
        )
        data = extract_leader_mid_from_payload(payload)
        if not data.get("board_code"):
            return JSONResponse(
                {"success": False, "message": "未找到行业板块或成分", "data": data},
                status_code=404,
            )
        return JSONResponse({"success": True, "data": data})
    except Exception as e:
        tb = traceback.format_exc()
        return JSONResponse(
            {
                "success": False,
                "message": "获取行业板龙头/中军失败",
                "error": str(e),
                "traceback": tb,
            },
            status_code=500,
        )


@router.get("/concept_board/{board_code}/roles")
def get_concept_board_roles(
    board_code: str,
    board_code_source: str = Query(
        DEFAULT_BOARD_CODE_SOURCE, description="板块代码来源，默认 tonghuashun"
    ),
    board_name: Optional[str] = Query(None, description="可选：板名称"),
    db: Session = Depends(get_db),
):
    """概念板龙头/中军摘要（选股页展示用）。"""
    try:
        payload = fetch_board_roles_payload(
            db,
            board_type="concept",
            board_code=board_code,
            board_code_source=board_code_source,
            board_name=board_name,
            limit=None,
        )
        data = extract_leader_mid_from_payload(payload)
        if not data.get("board_code"):
            return JSONResponse(
                {"success": False, "message": "未找到概念板块或成分", "data": data},
                status_code=404,
            )
        return JSONResponse({"success": True, "data": data})
    except Exception as e:
        tb = traceback.format_exc()
        return JSONResponse(
            {
                "success": False,
                "message": "获取概念板龙头/中军失败",
                "error": str(e),
                "traceback": tb,
            },
            status_code=500,
        )


@router.get("/industry_board/{board_code}/stocks")
def get_industry_board_stocks(
    board_code: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    board_code_source: str = Query(
        DEFAULT_BOARD_CODE_SOURCE, description="板块代码来源，默认 tonghuashun"
    ),
    board_name: Optional[str] = Query(None, description="可选：用于同名映射到同花顺板"),
    db: Session = Depends(get_db),
):
    """行业板块成分股（默认同花顺口径；含龙头/中军）。"""
    try:
        return _board_stocks_response(
            db,
            board_type="industry",
            board_code=board_code,
            board_code_source=board_code_source,
            board_name=board_name,
            page=page,
            page_size=page_size,
        )
    except Exception as e:
        tb = traceback.format_exc()
        return JSONResponse(
            {
                "success": False,
                "message": "获取板块成分股失败",
                "error": str(e),
                "traceback": tb,
            },
            status_code=500,
        )


@router.get("/industry_board/{board_code}/top_stocks")
def get_industry_board_top_stocks(
    board_code: str,
    board_name: str = None,
    limit: int = Query(10, ge=1, le=50),
    board_code_source: str = Query(
        DEFAULT_BOARD_CODE_SOURCE, description="板块代码来源，默认 tonghuashun"
    ),
    db: Session = Depends(get_db),
):
    """行业板内涨幅领先 + 龙头/中军（默认同花顺成分）。"""
    try:
        return _board_top_stocks_response(
            db,
            board_type="industry",
            board_code=board_code,
            board_code_source=board_code_source,
            board_name=board_name,
            limit=limit,
        )
    except Exception as e:
        tb = traceback.format_exc()
        return JSONResponse(
            {
                "success": False,
                "message": "获取板块龙头股数据失败",
                "error": str(e),
                "traceback": tb,
            },
            status_code=500,
        )


@router.get("/concept_board/{board_code}/stocks")
def get_concept_board_stocks(
    board_code: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    board_code_source: str = Query(
        DEFAULT_BOARD_CODE_SOURCE, description="板块代码来源，默认 tonghuashun"
    ),
    board_name: Optional[str] = Query(None, description="可选：用于同名映射到同花顺板"),
    db: Session = Depends(get_db),
):
    """概念板块成分股（默认同花顺口径；含龙头/中军）。"""
    try:
        return _board_stocks_response(
            db,
            board_type="concept",
            board_code=board_code,
            board_code_source=board_code_source,
            board_name=board_name,
            page=page,
            page_size=page_size,
        )
    except Exception as e:
        tb = traceback.format_exc()
        return JSONResponse(
            {
                "success": False,
                "message": "获取概念板块成分股失败",
                "error": str(e),
                "traceback": tb,
            },
            status_code=500,
        )


@router.get("/concept_board/{board_code}/top_stocks")
def get_concept_board_top_stocks(
    board_code: str,
    board_name: str = None,
    limit: int = Query(10, ge=1, le=50),
    board_code_source: str = Query(
        DEFAULT_BOARD_CODE_SOURCE, description="板块代码来源，默认 tonghuashun"
    ),
    db: Session = Depends(get_db),
):
    """概念板内涨幅领先 + 龙头/中军（默认同花顺成分）。"""
    try:
        return _board_top_stocks_response(
            db,
            board_type="concept",
            board_code=board_code,
            board_code_source=board_code_source,
            board_name=board_name,
            limit=limit,
        )
    except Exception as e:
        tb = traceback.format_exc()
        return JSONResponse(
            {
                "success": False,
                "message": "获取概念板块龙头股数据失败",
                "error": str(e),
                "traceback": tb,
            },
            status_code=500,
        )


def _board_limit_up_stocks_response(
    db: Session,
    *,
    board_type: str,
    board_code: str,
    board_code_source: Optional[str],
    board_name: Optional[str],
    days: int,
    wave_start_mode: str = "board_start",
    start_min_count: int = 2,
    leader_code: Optional[str] = None,
):
    data = fetch_board_recent_limit_up_stocks(
        db,
        board_type,
        board_code,
        board_code_source=board_code_source,
        board_name=board_name,
        days=days,
        wave_start_mode=wave_start_mode,
        start_min_count=start_min_count,
        leader_code=leader_code,
    )
    if not data:
        return JSONResponse(
            {
                "success": False,
                "message": (
                    f"未找到来源为 "
                    f"{board_code_source or DEFAULT_BOARD_CODE_SOURCE} "
                    f"的板块 {board_code}"
                ),
            },
            status_code=404,
        )
    return JSONResponse({"success": True, "data": data})


@router.get("/industry_board/{board_code}/limit_up_stocks")
def get_industry_board_limit_up_stocks(
    board_code: str,
    days: int = Query(60, ge=7, le=180, description="回溯自然日，默认60≈近2月"),
    wave_start_mode: str = Query(
        "board_start",
        description="起涨点：board_start|leader_first|scan_window",
    ),
    start_min_count: int = Query(
        2, ge=1, le=50, description="板块启动日阈值：当日涨停家数≥N"
    ),
    leader_code: Optional[str] = Query(None, description="龙头首板模式可选指定代码"),
    board_code_source: str = Query(
        DEFAULT_BOARD_CODE_SOURCE, description="板块代码来源，默认 tonghuashun"
    ),
    board_name: Optional[str] = Query(None, description="可选：用于同名映射到同花顺板"),
    db: Session = Depends(get_db),
):
    """行业板近窗涨停分析：本轮起涨点 + 自起涨日起涨停股列表。"""
    try:
        return _board_limit_up_stocks_response(
            db,
            board_type="industry",
            board_code=board_code,
            board_code_source=board_code_source,
            board_name=board_name,
            days=days,
            wave_start_mode=wave_start_mode,
            start_min_count=start_min_count,
            leader_code=leader_code,
        )
    except Exception as e:
        tb = traceback.format_exc()
        return JSONResponse(
            {
                "success": False,
                "message": "获取行业板块近2月涨停股失败",
                "error": str(e),
                "traceback": tb,
            },
            status_code=500,
        )


@router.get("/concept_board/{board_code}/limit_up_stocks")
def get_concept_board_limit_up_stocks(
    board_code: str,
    days: int = Query(60, ge=7, le=180, description="回溯自然日，默认60≈近2月"),
    wave_start_mode: str = Query(
        "board_start",
        description="起涨点：board_start|leader_first|scan_window",
    ),
    start_min_count: int = Query(
        2, ge=1, le=50, description="板块启动日阈值：当日涨停家数≥N"
    ),
    leader_code: Optional[str] = Query(None, description="龙头首板模式可选指定代码"),
    board_code_source: str = Query(
        DEFAULT_BOARD_CODE_SOURCE, description="板块代码来源，默认 tonghuashun"
    ),
    board_name: Optional[str] = Query(None, description="可选：板名称"),
    db: Session = Depends(get_db),
):
    """概念板近窗涨停分析：本轮起涨点 + 自起涨日起涨停股列表。"""
    try:
        return _board_limit_up_stocks_response(
            db,
            board_type="concept",
            board_code=board_code,
            board_code_source=board_code_source,
            board_name=board_name,
            days=days,
            wave_start_mode=wave_start_mode,
            start_min_count=start_min_count,
            leader_code=leader_code,
        )
    except Exception as e:
        tb = traceback.format_exc()
        return JSONResponse(
            {
                "success": False,
                "message": "获取概念板块近2月涨停股失败",
                "error": str(e),
                "traceback": tb,
            },
            status_code=500,
        )


@router.get("/stock/{code}/industry_boards")
def get_stock_industry_boards(
    code: str,
    board_code_source: Optional[str] = Query(
        DEFAULT_BOARD_CODE_SOURCE,
        description="板块代码来源，默认 tonghuashun（同花顺）；与选股页一致",
    ),
    db: Session = Depends(get_db),
):
    """个股所属行业/概念板块列表（默认按同花顺口径，行业与概念分组返回）。"""
    try:
        stock_code = _normalize_stock_code(code)
        src = normalize_board_code_source(board_code_source) or DEFAULT_BOARD_CODE_SOURCE
        data = get_stock_membership_boards(
            db, stock_code, board_code_source=src
        )
        return JSONResponse({
            "success": True,
            "data": data,
        })
    except Exception as e:
        tb = traceback.format_exc()
        return JSONResponse(
            {
                "success": False,
                "message": "获取个股行业板块失败",
                "error": str(e),
                "traceback": tb,
            },
            status_code=500,
        )