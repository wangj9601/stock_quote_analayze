from typing import List, Optional
import io
import re
import math
import logging
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File, Query
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy import desc, func, and_
from pydantic import BaseModel

from .models import (
    Watchlist, WatchlistGroup,
    WatchlistCreate, WatchlistInDB, WatchlistGroupCreate,
    WatchlistGroupInDB, User, StockRealtimeQuote, StockRealtimeQuoteHK,
    StockBasicInfo, StockBasicInfoHK
)
from .database import get_db
from .auth import get_current_user
from .permissions import require_permission

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/watchlist", tags=["watchlist"])

# OLE Compound Document（真 .xls）/ ZIP（.xlsx）魔数
_XLS_OLE_MAGIC = b"\xd0\xcf\x11\xe0"
_XLSX_ZIP_MAGIC = b"PK"


def _looks_like_binary_excel(content: bytes) -> bool:
    head = content[:8]
    return head.startswith(_XLS_OLE_MAGIC) or head.startswith(_XLSX_ZIP_MAGIC)


def _normalize_record_keys(item: dict) -> dict:
    """去掉券商导出表头前后空格（如华泰「    名称」）。"""
    out = {}
    for k, v in (item or {}).items():
        key = str(k).strip() if k is not None else ""
        if key:
            out[key] = v
    return out


def normalize_import_stock_code(raw: object) -> Optional[str]:
    """
    归一化导入代码。
    支持：600519 / 00700 / SH601811 / SZ002815 / BJ920527 / 600519.SH 等。
    过滤常见指数：SH000xxx、SZ399xxx。
    返回 A 股 6 位或港股 5 位数字串；无法识别返回 None。
    """
    if raw is None:
        return None
    s = str(raw).strip().upper()
    if not s or s in ("--", "NONE", "NULL", "NAN"):
        return None

    # 600519.SH / 00700.HK
    m_dot = re.match(r"^(\d{4,6})\.(SH|SZ|BJ|HK)$", s)
    if m_dot:
        num, exch = m_dot.group(1), m_dot.group(2)
        s = f"{exch}{num}"

    m = re.match(r"^(SH|SZ|BJ|HK)(\d{4,6})$", s)
    if m:
        exch, num = m.group(1), m.group(2)
        if exch == "SH" and num.startswith("000"):
            return None  # 上证指数系列
        if exch == "SZ" and num.startswith("399"):
            return None  # 深证成指等
        if exch == "HK":
            return num.zfill(5) if len(num) <= 5 else num[-5:]
        # SH/SZ/BJ A 股
        if len(num) <= 6 and num.isdigit():
            return num.zfill(6)
        return num[-6:] if len(num) > 6 else num

    # 纯数字
    if s.isdigit() and 4 <= len(s) <= 6:
        return s
    # 夹杂非数字时尽量抽出连续数字段
    digits = re.sub(r"\D", "", s)
    if digits.isdigit() and 4 <= len(digits) <= 6:
        return digits
    return None


def parse_watchlist_upload(filename: str, content: bytes) -> list:
    """
    解析上传文件为记录列表（dict）。
    华泰证券等客户端导出的 Table.xls 实为 GBK/Tab 文本，并非真正 Excel。
    """
    import pandas as pd

    name = (filename or "").lower()
    stocks: list = []

    def _from_dataframe(df: pd.DataFrame) -> list:
        records = df.to_dict("records")
        return [_normalize_record_keys(r) for r in records]

    if name.endswith(".txt"):
        text_content = None
        for enc in ("utf-8-sig", "utf-8", "gbk", "gb18030"):
            try:
                text_content = content.decode(enc)
                break
            except Exception:
                continue
        if text_content is None:
            text_content = content.decode("utf-8", errors="ignore")
        # 若首行像表头且含制表符，按 TSV 解析
        first = (text_content.splitlines() or [""])[0]
        if "\t" in first and ("代码" in first or "名称" in first or "code" in first.lower()):
            df = pd.read_csv(
                io.BytesIO(text_content.encode("utf-8")),
                sep="\t",
                dtype=str,
                keep_default_na=False,
            )
            return _from_dataframe(df)
        potential_codes = re.split(r"[,\n\r\t ]+", text_content)
        for c in potential_codes:
            c = c.strip()
            if c and c.isdigit() and 4 <= len(c) <= 6:
                stocks.append({"code": c})
        return stocks

    if name.endswith(".csv"):
        df = None
        for enc in ("utf-8-sig", "gbk", "gb18030", "utf-8"):
            try:
                df = pd.read_csv(
                    io.BytesIO(content), encoding=enc, dtype=str, keep_default_na=False
                )
                break
            except Exception:
                continue
        if df is None:
            df = pd.read_csv(io.BytesIO(content), dtype=str, keep_default_na=False)
        return _from_dataframe(df)

    if name.endswith((".xlsx", ".xls")):
        # 真 Excel
        if _looks_like_binary_excel(content):
            try:
                df = pd.read_excel(io.BytesIO(content), dtype=str, keep_default_na=False)
                return _from_dataframe(df)
            except Exception:
                pass
        # 伪 xls：券商 Table.xls（GBK + Tab），或失败后的文本回退
        last_err = None
        for enc in ("gbk", "gb18030", "utf-8-sig", "utf-8"):
            try:
                df = pd.read_csv(
                    io.BytesIO(content),
                    sep="\t",
                    encoding=enc,
                    dtype=str,
                    keep_default_na=False,
                )
                if df is not None and len(df.columns) >= 1:
                    return _from_dataframe(df)
            except Exception as e:
                last_err = e
                continue
        # 再试逗号分隔
        for enc in ("gbk", "gb18030", "utf-8-sig"):
            try:
                df = pd.read_csv(
                    io.BytesIO(content),
                    encoding=enc,
                    dtype=str,
                    keep_default_na=False,
                )
                return _from_dataframe(df)
            except Exception as e:
                last_err = e
                continue
        raise ValueError(
            f"无法解析 .xls/.xlsx（既非标准 Excel，也非可识别的券商文本表）: {last_err}"
        )

    raise ValueError("仅支持 .txt, .csv, .xlsx, .xls 格式")


def _latest_quotes_by_codes(db: Session, model, codes: list):
    """按代码取各自最新一条行情：先命中全表最新交易日，仅对极少数缺票代码回退子查询。"""
    if not codes:
        return []
    unique_codes = list(dict.fromkeys(codes))
    quote_map = {}

    latest_td = db.query(func.max(model.trade_date)).scalar()
    if latest_td is not None:
        latest_rows = (
            db.query(model)
            .filter(model.trade_date == latest_td, model.code.in_(unique_codes))
            .all()
        )
        for q in latest_rows:
            quote_map[q.code] = q

    missing = [c for c in unique_codes if c not in quote_map]
    if missing:
        subq = (
            db.query(
                model.code.label("code"),
                func.max(model.trade_date).label("max_date"),
            )
            .filter(model.code.in_(missing))
            .group_by(model.code)
            .subquery()
        )
        fallback_rows = (
            db.query(model)
            .join(
                subq,
                and_(
                    model.code == subq.c.code,
                    model.trade_date == subq.c.max_date,
                ),
            )
            .all()
        )
        for q in fallback_rows:
            quote_map.setdefault(q.code, q)

    return list(quote_map.values())


@router.get("", response_model=None)
async def get_watchlist(
    limit: Optional[int] = Query(None, ge=1, le=2000, description="只返回最近加入的前 N 条（含行情）"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """获取自选股列表（仅从实时行情表读取）"""
    try:
        user_id = current_user.id
        query = db.query(Watchlist).filter(
            Watchlist.user_id == user_id
        ).order_by(desc(Watchlist.created_at))
        if limit:
            query = query.limit(limit)
        watchlist_rows = query.all()
        logger.debug(
            "[watchlist] 用户ID=%s limit=%s 自选股代码=%s",
            user_id, limit, [row.stock_code for row in watchlist_rows],
        )
        if not watchlist_rows:
            return JSONResponse({'success': True, 'data': []})

        codes = [row.stock_code for row in watchlist_rows]
        unique_codes = list(dict.fromkeys(codes))
        names = {row.stock_code: row.stock_name for row in watchlist_rows}
        watchlist = []

        def safe_float(value):
            try:
                if value in [None, '', '-', '--']:
                    return None
                if isinstance(value, str):
                    cleaned = value.replace(',', '').strip()
                    if cleaned in ['', '-', '--']:
                        return None
                    value = cleaned
                result = float(value)
                if isinstance(result, float) and math.isnan(result):
                    return None
                return result
            except (ValueError, TypeError):
                return None

        # 按市场分流代码，避免拿大量 A 股代码扫港股表；并优先走全表最新交易日单次命中
        from backend_api.utils.equity_code import infer_market_type, normalize_equity_code

        a_codes: List[str] = []
        hk_codes: List[str] = []
        for c in unique_codes:
            norm = normalize_equity_code(c) or c
            if infer_market_type(norm) == "HK":
                hk_codes.append(c)
            else:
                a_codes.append(c)

        quote_map_a = {q.code: q for q in _latest_quotes_by_codes(db, StockRealtimeQuote, a_codes)}
        # 若有极少数未识别代码不在 A 股表，再补查港股表
        unresolved_for_hk = hk_codes + [c for c in a_codes if c not in quote_map_a and len(str(c).strip()) <= 5]
        quote_map_hk = {q.code: q for q in _latest_quotes_by_codes(db, StockRealtimeQuoteHK, unresolved_for_hk)}
        logger.debug("[watchlist] 行情命中: A股=%s/%s 港股=%s/%s", len(quote_map_a), len(a_codes), len(quote_map_hk), len(unresolved_for_hk))

        for row in watchlist_rows:
            code = row.stock_code
            q = quote_map_a.get(code)  # 优先使用A股数据
            
            # 如果A股数据不存在，尝试从港股获取
            if not q:
                q_hk = quote_map_hk.get(code)
                if q_hk:
                    logger.debug("[watchlist] %s 从港股表获取行情 trade_date=%s", code, getattr(q_hk, 'trade_date', None))
                    # 使用港股数据，字段映射
                    watchlist.append({
                        'code': code,
                        'name': names.get(code, '') or row.stock_name or code,
                        'group_name': row.group_name or 'default',
                        'watchlist_id': row.id,
                        'current_price': safe_float(getattr(q_hk, 'current_price', None)),
                        'change_percent': safe_float(getattr(q_hk, 'change_percent', None)),
                        'volume': safe_float(getattr(q_hk, 'volume', None)),
                        'amount': safe_float(getattr(q_hk, 'amount', None)),
                        'high': safe_float(getattr(q_hk, 'high', None)),
                        'low': safe_float(getattr(q_hk, 'low', None)),
                        'open': safe_float(getattr(q_hk, 'open', None)),
                        'pre_close': safe_float(getattr(q_hk, 'pre_close', None)),
                        'change_amount': safe_float(getattr(q_hk, 'change_amount', None)),  # 港股有change_amount字段
                        'turnover_rate': None,  # 港股表没有此字段
                        'pe_dynamic': None,  # 港股表没有此字段
                        'total_market_value': None,  # 港股表没有此字段
                        'pb_ratio': None,  # 港股表没有此字段
                        'circulating_market_value': None,  # 港股表没有此字段
                        'update_time': getattr(q_hk, 'update_time', None).isoformat() if q_hk and getattr(q_hk, 'update_time', None) else None
                    })
                    continue
            
            # 使用A股数据或空数据
            if not q:
                logger.debug("[watchlist] %s 无行情数据，但仍返回自选股记录", code)
            watchlist.append({
                'code': code,
                'name': names.get(code, '') or row.stock_name or code,
                'group_name': row.group_name or 'default',
                'watchlist_id': row.id,
                'current_price': safe_float(getattr(q, 'current_price', None)) if q else None,
                'change_percent': safe_float(getattr(q, 'change_percent', None)) if q else None,
                'volume': safe_float(getattr(q, 'volume', None)) if q else None,
                'amount': safe_float(getattr(q, 'amount', None)) if q else None,
                'high': safe_float(getattr(q, 'high', None)) if q else None,
                'low': safe_float(getattr(q, 'low', None)) if q else None,
                'open': safe_float(getattr(q, 'open', None)) if q else None,
                'pre_close': safe_float(getattr(q, 'pre_close', None)) if q else None,
                'change_amount': (
                    safe_float(getattr(q, 'current_price', None)) - safe_float(getattr(q, 'pre_close', None))
                    if q and safe_float(getattr(q, 'current_price', None)) is not None and safe_float(getattr(q, 'pre_close', None)) is not None
                    else (
                        safe_float(getattr(q, 'current_price', None)) * safe_float(getattr(q, 'change_percent', None)) / 100 / (1 + safe_float(getattr(q, 'change_percent', None)) / 100)
                        if q and safe_float(getattr(q, 'current_price', None)) is not None and safe_float(getattr(q, 'change_percent', None)) is not None
                        else None
                    )
                ),
                'turnover_rate': safe_float(getattr(q, 'turnover_rate', None)) if q else None,
                'pe_dynamic': safe_float(getattr(q, 'pe_dynamic', None)) if q else None,
                'total_market_value': safe_float(getattr(q, 'total_market_value', None)) if q else None,
                'pb_ratio': safe_float(getattr(q, 'pb_ratio', None)) if q else None,
                'circulating_market_value': safe_float(getattr(q, 'circulating_market_value', None)) if q else None,
                'update_time': getattr(q, 'update_time', None).isoformat() if q and getattr(q, 'update_time', None) else None
            })
        logger.debug("[watchlist] 最终返回条数: %s", len(watchlist))
        return JSONResponse({'success': True, 'data': watchlist})
    except Exception as e:
        logger.exception("[watchlist] 获取自选股列表异常")
        return JSONResponse({'success': False, 'message': str(e)}, status_code=500)


def _watchlist_card_codes(db: Session, user_id: int) -> List[str]:
    rows = (
        db.query(Watchlist.stock_code)
        .filter(Watchlist.user_id == user_id)
        .order_by(desc(Watchlist.created_at))
        .all()
    )
    out: List[str] = []
    seen = set()
    for (raw,) in rows:
        code = str(raw or "").strip()
        if not code or code in seen:
            continue
        seen.add(code)
        out.append(code)
    return out


def _latest_rs_for_codes(db: Session, codes: List[str], *, hk: bool) -> dict:
    """按代码取最新一条 RS 评级：先命中全表最新日期，仅对缺票代码回退子查询。"""
    from sqlalchemy import bindparam, text

    from backend_core.indicators.rs_rating.config import strength_label

    if not codes:
        return {}
    unique_codes = list(dict.fromkeys(codes))
    table = "rs_ratings_hk" if hk else "rs_ratings"
    market_filter = "" if hk else "WHERE market_type = 'CN'"
    market_and = "" if hk else "AND market_type = 'CN'"
    market_r_and = "" if hk else "AND r.market_type = 'CN'"
    out = {}

    try:
        latest_dt = db.execute(text(f"SELECT MAX(date) FROM {table} {market_filter}")).scalar()
        if latest_dt is not None:
            fast_stmt = text(
                f"""
                SELECT code, date, rs_rating
                FROM {table}
                WHERE date = :dt
                  AND code IN :codes
                  {market_and}
                """
            ).bindparams(bindparam("codes", expanding=True))
            for code, dt, rating in db.execute(
                fast_stmt, {"dt": latest_dt, "codes": unique_codes}
            ).fetchall():
                key = str(code or "").strip()
                if not key:
                    continue
                rating_i = int(rating) if rating is not None else None
                out[key] = {
                    "rs_rating": rating_i,
                    "rs_date": str(dt)[:10] if dt is not None else None,
                    "strength_label": strength_label(rating_i),
                }

        missing = [c for c in unique_codes if c not in out]
        if missing:
            fallback_stmt = text(
                f"""
                SELECT r.code, r.date, r.rs_rating
                FROM {table} r
                INNER JOIN (
                    SELECT code, MAX(date) AS date
                    FROM {table}
                    WHERE code IN :codes
                    {market_and}
                    GROUP BY code
                ) latest ON latest.code = r.code AND latest.date = r.date
                WHERE r.code IN :codes
                {market_r_and}
                """
            ).bindparams(bindparam("codes", expanding=True))
            for code, dt, rating in db.execute(fallback_stmt, {"codes": missing}).fetchall():
                key = str(code or "").strip()
                if not key or key in out:
                    continue
                rating_i = int(rating) if rating is not None else None
                out[key] = {
                    "rs_rating": rating_i,
                    "rs_date": str(dt)[:10] if dt is not None else None,
                    "strength_label": strength_label(rating_i),
                }
    except Exception as exc:
        logger.debug("[watchlist] 读取 RS 评级失败: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass
        return out
    return out


def _latest_smc_for_codes(db: Session, codes: List[str], market_type: str) -> dict:
    """按代码取最近一条日线 SMC 结构事件。"""
    from sqlalchemy import bindparam, text

    if not codes:
        return {}
    stmt = text(
        """
        SELECT e.code, e.trade_date, e.event_key, e.event_key_label, e.direction, e.event_type
        FROM smc_structure_events e
        INNER JOIN (
            SELECT code, MAX(trade_date) AS trade_date
            FROM smc_structure_events
            WHERE market_type = :mkt
              AND period = 'daily'
              AND code IN :codes
            GROUP BY code
        ) latest ON latest.code = e.code AND latest.trade_date = e.trade_date
        WHERE e.market_type = :mkt
          AND e.period = 'daily'
          AND e.code IN :codes
        """
    ).bindparams(bindparam("codes", expanding=True))
    try:
        rows = db.execute(stmt, {"mkt": market_type, "codes": list(codes)}).fetchall()
    except Exception as exc:
        logger.debug("[watchlist] 读取最近 SMC 事件失败: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass
        return {}
    out = {}
    for code, trade_date, event_key, label, direction, event_type in rows:
        key = str(code or "").strip()
        if not key or key in out:
            continue
        td = trade_date.isoformat() if hasattr(trade_date, "isoformat") else str(trade_date or "")[:10]
        out[key] = {
            "trade_date": td,
            "event_key": str(event_key or ""),
            "event_key_label": str(label or event_key or ""),
            "direction": str(direction or ""),
            "event_type": str(event_type or ""),
            "period": "daily",
        }
    return out


@router.get("/card-context", response_model=None)
async def get_watchlist_card_context(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """自选股卡片旁证：最新 RS 评级，以及最近一条日线 SMC 结构事件。"""
    from backend_api.utils.equity_code import infer_market_type, normalize_equity_code

    raw_codes = _watchlist_card_codes(db, int(current_user.id))
    if not raw_codes:
        return JSONResponse({"success": True, "data": {}})

    cn_codes: List[str] = []
    hk_codes: List[str] = []
    norm_of = {}
    for raw in raw_codes:
        norm = normalize_equity_code(raw) or raw
        norm_of[raw] = norm
        market = infer_market_type(norm)
        if market == "HK":
            hk_codes.append(norm)
        elif market == "CN":
            cn_codes.append(norm)

    rs_map = {}
    rs_map.update(_latest_rs_for_codes(db, cn_codes, hk=False))
    rs_map.update(_latest_rs_for_codes(db, hk_codes, hk=True))
    smc_map = {}
    smc_map.update(_latest_smc_for_codes(db, cn_codes, "CN"))
    smc_map.update(_latest_smc_for_codes(db, hk_codes, "HK"))

    data = {}
    for raw in raw_codes:
        norm = norm_of.get(raw) or raw
        rs = rs_map.get(norm) or rs_map.get(raw) or {}
        smc = smc_map.get(norm) or smc_map.get(raw)
        data[raw] = {
            "rs_rating": rs.get("rs_rating"),
            "rs_date": rs.get("rs_date"),
            "strength_label": rs.get("strength_label"),
            "smc_event": smc,
        }
    return JSONResponse({"success": True, "data": data})


@router.get("/codes", response_model=None)
async def get_watchlist_codes(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """轻量接口：仅返回自选股代码/名称/分组（按加入时间倒序、按代码去重），不查行情。"""
    try:
        rows = db.query(
            Watchlist.stock_code, Watchlist.stock_name, Watchlist.group_name
        ).filter(
            Watchlist.user_id == current_user.id
        ).order_by(desc(Watchlist.created_at)).all()
        seen = set()
        data = []
        for code, name, group_name in rows:
            if not code or code in seen:
                continue
            seen.add(code)
            data.append({
                'code': code,
                'name': name or code,
                'group_name': group_name or 'default',
            })
        return JSONResponse({'success': True, 'data': data})
    except Exception as e:
        logger.exception("[watchlist] 获取自选股代码异常")
        return JSONResponse({'success': False, 'message': str(e)}, status_code=500)

@router.get("/groups", response_model=List[WatchlistGroupInDB])
async def get_watchlist_groups(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """获取用户的自选股分组列表"""
    groups = db.query(WatchlistGroup).filter(
        WatchlistGroup.user_id == current_user.id
    ).order_by(desc(WatchlistGroup.created_at)).all()
    return groups

@router.post("", response_model=None)
async def add_to_watchlist(
    watchlist: WatchlistCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    _perm: None = Depends(require_permission("channel.watchlist.tab.default.btn.add")),
):
    """添加股票到自选股"""
    try:
        user_id = current_user.id
        print(f"[watchlist] 添加自选股请求 - 用户ID: {user_id}, 股票代码: {watchlist.stock_code}, 股票名称: {watchlist.stock_name}, 分组: {watchlist.group_name}")
        
        # 检查是否已存在
        existing = db.query(Watchlist).filter(
            Watchlist.user_id == user_id,
            Watchlist.stock_code == watchlist.stock_code,
            Watchlist.group_name == watchlist.group_name
        ).first()
        
        if existing:
            print(f"[watchlist] 股票已存在于自选股列表中")
            return JSONResponse(
                {'success': False, 'message': '该股票已在自选股列表中'},
                status_code=400
            )
        
        # 创建新的自选股记录
        db_watchlist = Watchlist(
            user_id=user_id,
            stock_code=watchlist.stock_code,
            stock_name=watchlist.stock_name,
            group_name=watchlist.group_name
        )
        db.add(db_watchlist)
        db.commit()
        db.refresh(db_watchlist)
        print(f"[watchlist] 自选股添加成功 - ID: {db_watchlist.id}")
        return JSONResponse({'success': True, 'data': db_watchlist.id})
    except Exception as e:
        print(f"[watchlist] 添加自选股异常: {str(e)}")
        db.rollback()
        return JSONResponse(
            {'success': False, 'message': f'添加失败: {str(e)}'},
            status_code=500
        )


class CollectIndicatorsRequest(BaseModel):
    """触发单只自选股历史行情采集与指标计算的请求体"""
    stock_code: str


def _collect_and_calculate_impl(stock_code: str) -> JSONResponse:
    """
    加入自选后的采集入口已停用：不再请求第三方行情接口。
    历史行情与指标由日常采集流水线写入本地库；本接口仅兼容旧前端调用，直接返回成功。
    """
    stock_code = (stock_code or "").strip()
    if not stock_code:
        return JSONResponse(
            {'success': False, 'message': '股票代码不能为空'},
            status_code=400
        )
    print(f"[watchlist] 已跳过第三方采集（接口停用）: {stock_code}")
    return JSONResponse({
        'success': True,
        'message': f'已跳过第三方采集：{stock_code}（加入自选不再拉取外部行情）',
        'skipped': True,
    })


@router.post("/collect-and-calculate-indicators", response_model=None)
async def collect_and_calculate_indicators(
    body: CollectIndicatorsRequest,
    current_user: User = Depends(get_current_user),
):
    """
    兼容旧前端：加入自选后可能仍会调用本接口。
    已停用第三方采集，立即返回成功，不访问 akshare/新浪等外部源。
    （POST JSON 版本）
    """
    return _collect_and_calculate_impl(body.stock_code)


@router.get("/collect-and-calculate-indicators", response_model=None)
async def collect_and_calculate_indicators_get(
    stock_code: str,
    current_user: User = Depends(get_current_user),
):
    """
    同一功能的 GET 版本（同样已停用第三方采集）：
    /api/watchlist/collect-and-calculate-indicators?stock_code=000001
    """
    return _collect_and_calculate_impl(stock_code)


@router.post("/groups", response_model=WatchlistGroupInDB)
async def create_watchlist_group(
    group: WatchlistGroupCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """创建自选股分组"""
    # 检查分组名是否已存在
    existing = db.query(WatchlistGroup).filter(
        WatchlistGroup.user_id == current_user.id,
        WatchlistGroup.group_name == group.group_name
    ).first()
    
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="该分组名已存在"
        )
    
    # 创建新的分组
    db_group = WatchlistGroup(
        user_id=current_user.id,
        group_name=group.group_name
    )
    db.add(db_group)
    db.commit()
    db.refresh(db_group)
    return db_group

@router.put("/{watchlist_id}/group")
async def update_watchlist_group(
    watchlist_id: int,
    group_name: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """更新自选股的分组"""
    # 检查自选股是否存在
    watchlist = db.query(Watchlist).filter(
        Watchlist.id == watchlist_id,
        Watchlist.user_id == current_user.id
    ).first()
    
    if not watchlist:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="自选股不存在"
        )
    
    # 检查新分组是否存在
    group = db.query(WatchlistGroup).filter(
        WatchlistGroup.user_id == current_user.id,
        WatchlistGroup.group_name == group_name
    ).first()
    
    if not group:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="分组不存在"
        )
    
    # 更新分组
    watchlist.group_name = group_name
    db.commit()
    return {"message": "分组更新成功"}

@router.delete("/{watchlist_id}")
async def remove_from_watchlist(
    watchlist_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    _perm: None = Depends(require_permission("channel.watchlist.tab.default.btn.delete")),
):
    """从自选股中删除股票"""
    # 检查自选股是否存在
    watchlist = db.query(Watchlist).filter(
        Watchlist.id == watchlist_id,
        Watchlist.user_id == current_user.id
    ).first()
    
    if not watchlist:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="自选股不存在"
        )
    
    # 删除自选股
    db.delete(watchlist)
    db.commit()
    return {"message": "删除成功"}


class DeleteByCodeRequest(BaseModel):
    stock_code: str
    user_id: Optional[int] = None  # 兼容旧客户端；服务端忽略，仅用当前登录用户

@router.post("/delete_by_code")
async def delete_watchlist_by_code(
    req: DeleteByCodeRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    _perm: None = Depends(require_permission("channel.watchlist.tab.default.btn.delete")),
):
    """根据股票代码删除当前用户的自选股（忽略客户端 user_id）"""
    stock_code = req.stock_code
    watchlist = db.query(Watchlist).filter(
        Watchlist.user_id == current_user.id,
        Watchlist.stock_code == stock_code
    ).first()

    if not watchlist:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="自选股不存在"
        )

    db.delete(watchlist)
    db.commit()
    return JSONResponse({'success': True, 'message': "删除成功"})


class WatchlistGroupRenameBody(BaseModel):
    group_name: str


class WatchlistGroupRenameByNameBody(BaseModel):
    old_name: str
    new_name: str
    user_id: Optional[int] = None


@router.put("/groups/rename")
async def rename_watchlist_group_by_name(
    body: WatchlistGroupRenameByNameBody,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """兼容桌面端按旧名重命名分组。"""
    old_name = str(body.old_name or "").strip()
    new_name = str(body.new_name or "").strip()
    if not old_name or not new_name:
        return JSONResponse({'success': False, 'message': '分组名不能为空'}, status_code=400)
    group = db.query(WatchlistGroup).filter(
        WatchlistGroup.user_id == current_user.id,
        WatchlistGroup.group_name == old_name
    ).first()
    if not group:
        return JSONResponse({'success': False, 'message': '分组不存在'}, status_code=404)
    try:
        await rename_watchlist_group(group.id, WatchlistGroupRenameBody(group_name=new_name), current_user, db)
        return JSONResponse({'success': True, 'message': '分组重命名成功'})
    except HTTPException as exc:
        return JSONResponse({'success': False, 'message': str(exc.detail)}, status_code=exc.status_code)


@router.put("/groups/{group_id}")
async def rename_watchlist_group(
    group_id: int,
    body: WatchlistGroupRenameBody,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """重命名自选股分组，并同步该分组下成分的 group_name。"""
    new_name = (body.group_name or "").strip()
    if not new_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="分组名不能为空"
        )

    group = db.query(WatchlistGroup).filter(
        WatchlistGroup.id == group_id,
        WatchlistGroup.user_id == current_user.id
    ).first()
    if not group:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="分组不存在"
        )
    if group.group_name == "default":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="不能重命名默认分组"
        )
    if new_name == group.group_name:
        return group

    existing = db.query(WatchlistGroup).filter(
        WatchlistGroup.user_id == current_user.id,
        WatchlistGroup.group_name == new_name
    ).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="该分组名已存在"
        )

    old_name = group.group_name
    group.group_name = new_name
    db.query(Watchlist).filter(
        Watchlist.user_id == current_user.id,
        Watchlist.group_name == old_name
    ).update({"group_name": new_name})
    db.commit()
    db.refresh(group)
    return group


@router.delete("/groups/{group_id}")
async def delete_watchlist_group(
    group_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """删除自选股分组"""
    # 检查分组是否存在
    group = db.query(WatchlistGroup).filter(
        WatchlistGroup.id == group_id,
        WatchlistGroup.user_id == current_user.id
    ).first()
    
    if not group:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="分组不存在"
        )
    
    # 检查是否为默认分组
    if group.group_name == "default":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="不能删除默认分组"
        )
    
    # 将该分组下的自选股移动到默认分组
    db.query(Watchlist).filter(
        Watchlist.user_id == current_user.id,
        Watchlist.group_name == group.group_name
    ).update({"group_name": "default"})
    
    # 删除分组
    db.delete(group)
    db.commit()
    return {"message": "分组删除成功"}

@router.get("/export")
async def export_watchlist(
    format: str = "csv",
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """导出自选股列表"""
    import pandas as pd

    try:
        user_id = current_user.id
        watchlist_rows = db.query(Watchlist).filter(
            Watchlist.user_id == user_id
        ).order_by(Watchlist.group_name, Watchlist.created_at).all()
        
        data = []
        for row in watchlist_rows:
            data.append({
                "代码": row.stock_code,
                "名称": row.stock_name,
                "分组": row.group_name,
                "添加时间": row.created_at.strftime('%Y-%m-%d %H:%M:%S')
            })
            
        if not data:
            # 即使没数据，也导出一个带表头的空表
            data = [{"代码": "", "名称": "", "分组": "", "添加时间": ""}]
            
        df = pd.DataFrame(data)
        
        if format.lower() == "xlsx":
            output = io.BytesIO()
            with pd.ExcelWriter(output, engine='openpyxl') as writer:
                df.to_excel(writer, index=False, sheet_name='我的自选股')
            output.seek(0)
            return StreamingResponse(
                output,
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": f"attachment; filename=watchlist_{datetime.now().strftime('%Y%m%d%H%M%S')}.xlsx"}
            )
        elif format.lower() == "txt":
            # 导出纯文本格式（代码 名称）
            output = io.StringIO()
            for row in data:
                output.write(f"{row['代码']} {row['名称']}\n")
            output_bytes = output.getvalue().encode('utf-8')
            return StreamingResponse(
                io.BytesIO(output_bytes),
                media_type="text/plain",
                headers={"Content-Disposition": f"attachment; filename=watchlist_{datetime.now().strftime('%Y%m%d%H%M%S')}.txt"}
            )
        else:
            # 默认导出 CSV
            output = io.StringIO()
            df.to_csv(output, index=False, encoding='utf-8-sig')
            output_bytes = output.getvalue().encode('utf-8-sig')
            return StreamingResponse(
                io.BytesIO(output_bytes),
                media_type="text/csv",
                headers={"Content-Disposition": f"attachment; filename=watchlist_{datetime.now().strftime('%Y%m%d%H%M%S')}.csv"}
            )
            
    except Exception as e:
        print(f"[watchlist] 导出异常: {str(e)}")
        return JSONResponse({'success': False, 'message': f'导出失败: {str(e)}'}, status_code=500)

@router.post("/import")
async def import_watchlist(
    file: UploadFile = File(...),
    group_name: str = "default",
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    _perm: None = Depends(require_permission("channel.watchlist.tab.default.btn.import")),
):
    """导入自选股列表。支持 CSV/TXT/真 Excel，以及华泰等券商 Table.xls（GBK+Tab 伪 xls）。"""
    try:
        user_id = current_user.id
        filename = file.filename or ""
        content = await file.read()

        try:
            stocks_to_import = parse_watchlist_upload(filename, content)
        except ValueError as ve:
            return JSONResponse({'success': False, 'message': str(ve)}, status_code=400)

        added_count = 0
        skipped_count = 0
        failed_count = 0
        skipped_index_count = 0

        def _resolve_code_by_name(name_str: str) -> Optional[str]:
            """按名称在基础表中查找股票代码"""
            n = str(name_str).strip()
            if not n:
                return None
            basic_a = db.query(StockBasicInfo).filter(StockBasicInfo.name == n).first()
            if basic_a and basic_a.code:
                return str(basic_a.code).zfill(6) if str(basic_a.code).isdigit() else str(basic_a.code)
            basic_hk = db.query(StockBasicInfoHK).filter(StockBasicInfoHK.name == n).first()
            if basic_hk and basic_hk.code:
                c = str(basic_hk.code).strip()
                return c.zfill(5) if c.isdigit() else c
            return None

        def _is_valid_stock_code(s: str) -> bool:
            """是否为有效股票代码格式（4-6位数字）"""
            s = str(s).strip()
            return bool(s and 4 <= len(s) <= 6 and s.isdigit())

        def _normalize_to_canonical_code(raw: str) -> Optional[str]:
            """归一化为规范代码：港股5位、A股6位。已为5位或6位则直接使用，不强制统一为6位。"""
            s = str(raw).strip()
            if not s or not s.isdigit():
                return None
            # 已为5位或6位则直接使用，符合要求
            if len(s) == 5 or len(s) == 6:
                return s
            # 4位需补齐：先查港股，再查A股
            if len(s) <= 5:
                for c in [s.zfill(5), s]:
                    basic_hk = db.query(StockBasicInfoHK).filter(StockBasicInfoHK.code == c).first()
                    if basic_hk and basic_hk.code is not None:
                        cstr = str(basic_hk.code).strip()
                        return cstr.zfill(5) if cstr.isdigit() else cstr
                for c in [s.zfill(6), s]:
                    basic_a = db.query(StockBasicInfo).filter(StockBasicInfo.code == c).first()
                    if not basic_a and c.isdigit():
                        try:
                            basic_a = db.query(StockBasicInfo).filter(
                                StockBasicInfo.code == f"{int(c):06d}"
                            ).first()
                        except Exception:
                            pass
                    if basic_a and basic_a.code is not None:
                        return str(basic_a.code).zfill(6) if str(basic_a.code).isdigit() else str(basic_a.code)
            else:
                # 6位：先查 A 股
                for c in [s.zfill(6), s]:
                    basic_a = db.query(StockBasicInfo).filter(StockBasicInfo.code == c).first()
                    if not basic_a and c.isdigit():
                        try:
                            basic_a = db.query(StockBasicInfo).filter(
                                StockBasicInfo.code == f"{int(c):06d}"
                            ).first()
                        except Exception:
                            pass
                    if basic_a and basic_a.code is not None:
                        return str(basic_a.code).zfill(6) if str(basic_a.code).isdigit() else str(basic_a.code)
                for c in [s.zfill(5), s]:
                    basic_hk = db.query(StockBasicInfoHK).filter(StockBasicInfoHK.code == c).first()
                    if basic_hk and basic_hk.code is not None:
                        cstr = str(basic_hk.code).strip()
                        return cstr.zfill(5) if cstr.isdigit() else cstr
            # 未找到：5位保持5位，6位保持6位
            return s.zfill(5) if len(s) <= 5 else s.zfill(6)

        for item in stocks_to_import:
            try:
                # 使用 savepoint 隔离每条记录，单条失败不影响后续
                with db.begin_nested():
                    item = _normalize_record_keys(item if isinstance(item, dict) else {})
                    # 尝试各种可能的键名（优先代码列）
                    code_val = (
                        item.get('code') or item.get('代码') or item.get('Stock Code') or
                        item.get('股票代码') or item.get('证券代码') or item.get('股票编号') or
                        item.get('ts_code') or item.get('Symbol')
                    )
                    if code_val is None and len(item) > 0:
                        code_val = list(item.values())[0]
                    if code_val is None:
                        continue

                    raw_code = str(code_val).strip()
                    # 券商前缀代码（SH/SZ/...）或纯数字
                    prefixed = normalize_import_stock_code(raw_code)
                    if prefixed is None and re.match(r'^(SH|SZ|BJ|HK)\d+', raw_code.upper()):
                        # 明确为指数等被过滤项
                        skipped_index_count += 1
                        continue

                    code = prefixed if prefixed else raw_code
                    if not str(code).isdigit() and any('\u4e00' <= ch <= '\u9fff' for ch in str(code)):
                        resolved = _resolve_code_by_name(str(code))
                        if resolved:
                            code = resolved
                        else:
                            continue

                    clean_code = str(code).split('.')[0].strip()
                    # 再次走归一化（处理残留前缀）
                    normalized = normalize_import_stock_code(clean_code)
                    if normalized is None and re.match(r'^(SH|SZ|BJ|HK)\d+', clean_code.upper()):
                        skipped_index_count += 1
                        continue
                    if normalized:
                        clean_code = normalized
                    elif len(clean_code) > 6 and clean_code.isdigit():
                        clean_code = clean_code[-6:]
                    if not _is_valid_stock_code(clean_code):
                        continue

                    # 归一化为规范代码：港股5位、A股6位
                    clean_code = _normalize_to_canonical_code(clean_code) or clean_code

                    existing = db.query(Watchlist).filter(
                        Watchlist.user_id == user_id,
                        Watchlist.stock_code == clean_code
                    ).first()
                    if existing:
                        skipped_count += 1
                        continue

                    name = (
                        item.get('name') or item.get('名称') or item.get('Stock Name') or
                        item.get('股票名称') or item.get('证券名称') or item.get('Name')
                    )
                    if name is not None:
                        name = str(name).strip()
                    if not name:
                        try:
                            # 5位代码从港股表取，6位从A股表取
                            if len(clean_code) == 5:
                                basic_hk = db.query(StockBasicInfoHK).filter(StockBasicInfoHK.code == clean_code).first()
                                name = basic_hk.name if basic_hk else clean_code
                            else:
                                basic_a = db.query(StockBasicInfo).filter(StockBasicInfo.code == clean_code).first()
                                if not basic_a and clean_code.isdigit():
                                    try:
                                        basic_a = db.query(StockBasicInfo).filter(
                                            StockBasicInfo.code == f"{int(clean_code):06d}"
                                        ).first()
                                    except Exception:
                                        pass
                                if basic_a:
                                    name = basic_a.name
                                else:
                                    basic_hk = db.query(StockBasicInfoHK).filter(StockBasicInfoHK.code == clean_code).first()
                                    name = basic_hk.name if basic_hk else clean_code
                        except Exception:
                            name = clean_code

                    db.add(Watchlist(
                        user_id=user_id,
                        stock_code=clean_code,
                        stock_name=name,
                        group_name=group_name
                    ))
                    db.flush()
                added_count += 1
            except Exception as item_err:
                failed_count += 1
                # savepoint 已自动回滚，继续处理下一条

        db.commit()
        msg = f'导入完成。成功导入 {added_count} 只股票，跳过 {skipped_count} 只已存在股票。'
        if skipped_index_count > 0:
            msg += f' 跳过 {skipped_index_count} 只指数。'
        if failed_count > 0:
            msg += f' {failed_count} 条导入失败已跳过。'
        return JSONResponse({'success': True, 'message': msg})
        
    except Exception as e:
        print(f"[watchlist] 导入异常: {str(e)}")
        db.rollback()
        return JSONResponse({'success': False, 'message': f'导入异常: {str(e)}'}, status_code=500)
