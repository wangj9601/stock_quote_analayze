# -*- coding: utf-8 -*-
"""分析频道：板块多策略信号聚合与一键加入观察。"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend_api.auth import get_current_user, get_current_user_optional
from backend_api.database import get_db
from backend_api.models import User
from backend_api.permissions import require_permission

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/analysis", tags=["板块分析"])


class BoardObserveRequest(BaseModel):
    strategy: str = Field(..., description="gms|urt|sbbr|rpe")
    code: str = Field(..., min_length=1, max_length=20)
    name: Optional[str] = None
    market: Optional[str] = "CN"
    signal_date: Optional[str] = None
    note: Optional[str] = None
    snapshot: Optional[Dict[str, Any]] = None


class GmsStrategyWatchlistStockItem(BaseModel):
    code: str = Field(..., min_length=1, max_length=20)
    name: Optional[str] = None
    market: Optional[str] = "CN"
    role: Optional[str] = Field(None, description="leader|mid，仅备注用")


class GmsStrategyWatchlistAddRequest(BaseModel):
    """分析频道：将板块龙头/中军写入 GMS 策略观察股（gms_strategy_version_stocks）。"""

    stocks: List[GmsStrategyWatchlistStockItem] = Field(
        ..., min_length=1, max_length=50, description="待加入股票，最多 50 只"
    )
    remark: Optional[str] = Field(None, description="写入观察股备注；默认分析频道口径")
    board_code: Optional[str] = None
    board_name: Optional[str] = None


_GMS_WATCHLIST_PERMS = (
    "channel.analyze.tab.board.btn.gms_watchlist",
    "channel.analyze.tab.leader_mid.btn.gms_watchlist",
    # 兼容已有「加入交易观察」权限（交易观察侧已会同步策略观察股）
    "channel.analyze.tab.board.btn.observe",
    "channel.analyze.tab.leader_mid.btn.observe",
)

_BOARD_OBSERVE_PERMS = (
    "channel.analyze.tab.board.btn.observe",
    "channel.analyze.tab.leader_mid.btn.observe",
)


def _require_gms_strategy_watchlist_perm(db: Session, user: User) -> None:
    from backend_api.permissions import get_effective_permission_codes

    codes = set(get_effective_permission_codes(db, user))
    if not codes.intersection(_GMS_WATCHLIST_PERMS):
        raise HTTPException(
            status_code=403,
            detail="无权限加入 GMS 策略观察股",
        )


def _require_board_observe_perm(db: Session, user: User) -> None:
    from backend_api.permissions import get_effective_permission_codes

    codes = set(get_effective_permission_codes(db, user))
    if not codes.intersection(_BOARD_OBSERVE_PERMS):
        raise HTTPException(
            status_code=403,
            detail="无权限加入交易观察",
        )


class BoardSignalsPostRequest(BaseModel):
    board_kind: str = Field(..., description="industry | concept")
    board_code: Optional[str] = Field(None, description="单板代码")
    board_codes: Optional[List[str]] = Field(None, description="多板代码列表（上限 200）")
    board_code_source: str = Field("tonghuashun")
    board_name: Optional[str] = None
    strategies: Optional[List[str]] = Field(
        None, description="策略列表：gms/urt/sbbr/rpe；空则默认全部"
    )
    include_gates: bool = Field(True, description="是否附带所选板块最新入场闸门快照")


class LeaderMidSignalsPostRequest(BaseModel):
    board_kind: str = Field(..., description="industry | concept")
    board_code: Optional[str] = Field(None, description="单板代码或 all")
    board_codes: Optional[List[str]] = Field(None, description="多板代码列表")
    board_code_source: str = Field("tonghuashun")
    board_name: Optional[str] = None
    strategies: Optional[List[str]] = Field(
        None, description="策略列表：gms/urt/sbbr/rpe；空则默认全部"
    )
    include_gates: bool = Field(True, description="是否附带所选板块最新入场闸门快照")
    include_levels: bool = Field(True, description="是否同步计算 KDE/参考价位")
    role_mode: str = Field("today", description="today（当日短线）| recent_5d（近5日主线回溯）")


class LeaderMidLevelsPostRequest(BaseModel):
    codes: List[str] = Field(default_factory=list, description="股票代码列表（上限 500）")
    asof: Optional[str] = None


def _parse_strategies(raw: Optional[str]) -> List[str]:
    if not raw or not str(raw).strip():
        return ["gms", "urt", "sbbr", "rpe"]
    parts = [p.strip().lower() for p in str(raw).split(",") if p.strip()]
    allowed = {"gms", "urt", "sbbr", "rpe"}
    out = [p for p in parts if p in allowed]
    return out or ["gms", "urt", "sbbr", "rpe"]


def _parse_stock_strategies(raw: Optional[str]) -> List[str]:
    if not raw or not str(raw).strip():
        return ["gms", "urt", "sbbr", "csb"]
    parts = [p.strip().lower() for p in str(raw).split(",") if p.strip()]
    allowed = {"gms", "urt", "sbbr", "csb"}
    out = [p for p in parts if p in allowed]
    return out or ["gms", "urt", "sbbr", "csb"]


def _parse_date(raw: Optional[str]) -> Optional[date]:
    if not raw:
        return None
    try:
        return datetime.strptime(str(raw).strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _norm_code(code: str) -> str:
    c = str(code or "").strip()
    if c.isdigit() and len(c) <= 6:
        return c.zfill(6)
    return c


@router.get("/board-signals")
def get_board_signals(
    board_kind: str = Query(..., description="industry | concept"),
    board_code: Optional[str] = Query(
        None, description="单板代码；与 board_codes 二选一"
    ),
    board_codes: Optional[str] = Query(
        None, description="多板代码，逗号分隔；优先于 board_code"
    ),
    board_code_source: str = Query("tonghuashun"),
    board_name: Optional[str] = Query(None),
    strategies: Optional[str] = Query(
        None, description="逗号分隔：gms,urt,sbbr,rpe；默认全部"
    ),
    db: Session = Depends(get_db),
    _user: Optional[User] = Depends(get_current_user_optional),
):
    """按行业/概念板聚合四策略命中，并附买卖建议与 Fib/Pivot 参考价。

    支持 board_codes 多选（成分并集跑策略）。
    """
    kind = (board_kind or "").strip().lower()
    if kind not in ("industry", "concept"):
        return JSONResponse(
            {"success": False, "message": "board_kind 须为 industry 或 concept"},
            status_code=400,
        )
    codes_list = [
        p.strip()
        for p in str(board_codes or "").split(",")
        if p and str(p).strip()
    ]
    single = (board_code or "").strip()
    if not codes_list and not single:
        return JSONResponse(
            {"success": False, "message": "请提供 board_code 或 board_codes"},
            status_code=400,
        )
    try:
        from backend_core.analysis.board_signals import (
            BoardSignalsLimitError,
            collect_board_signals,
        )

        data = collect_board_signals(
            db,
            board_kind=kind,
            board_code="" if codes_list else single,
            board_codes=codes_list or None,
            board_code_source=board_code_source,
            board_name=board_name,
            strategies=_parse_strategies(strategies),
        )
        return {"success": True, "data": data}
    except BoardSignalsLimitError as e:
        return JSONResponse({"success": False, "message": str(e)}, status_code=400)
    except Exception as e:
        logger.exception("board-signals failed")
        try:
            db.rollback()
        except Exception:
            pass
        return JSONResponse(
            {"success": False, "message": f"板块分析失败: {e}"},
            status_code=500,
        )


@router.post("/board-signals")
def post_board_signals(
    body: BoardSignalsPostRequest = Body(...),
    db: Session = Depends(get_db),
    _user: Optional[User] = Depends(get_current_user_optional),
):
    """POST 版板块多策略信号聚合（支持多板 JSON 传参、200 板与 3000 成分护栏）。"""
    kind = (body.board_kind or "").strip().lower()
    if kind not in ("industry", "concept"):
        return JSONResponse(
            {"success": False, "message": "board_kind 须为 industry 或 concept"},
            status_code=400,
        )
    codes_list = [
        str(c or "").strip() for c in (body.board_codes or []) if str(c or "").strip()
    ]
    codes_list = list(dict.fromkeys(codes_list))
    single = (body.board_code or "").strip()
    if not codes_list and not single:
        return JSONResponse(
            {"success": False, "message": "请提供 board_code 或 board_codes"},
            status_code=400,
        )
    raw_strats = ",".join(body.strategies) if body.strategies else None
    try:
        from backend_core.analysis.board_signals import (
            BoardSignalsLimitError,
            collect_board_signals,
        )

        data = collect_board_signals(
            db,
            board_kind=kind,
            board_code="" if codes_list else single,
            board_codes=codes_list or None,
            board_code_source=body.board_code_source or "tonghuashun",
            board_name=body.board_name,
            strategies=_parse_strategies(raw_strats),
            include_gates=bool(body.include_gates),
        )
        return {"success": True, "data": data}
    except BoardSignalsLimitError as e:
        return JSONResponse({"success": False, "message": str(e)}, status_code=400)
    except Exception as e:
        logger.exception("post board-signals failed")
        try:
            db.rollback()
        except Exception:
            pass
        return JSONResponse(
            {"success": False, "message": f"板块分析失败: {e}"},
            status_code=500,
        )


@router.get("/rs-ratings")
def list_analysis_rs_ratings(
    market: str = Query("CN", description="市场：CN=A股 / HK=港股"),
    keyword: str = Query("", description="代码或名称关键字"),
    date: Optional[str] = Query(None, description="交易日 YYYY-MM-DD；缺省取最新有数据日"),
    min_rating: Optional[int] = Query(None, ge=1, le=99, description="最低综合 RS 评级过滤"),
    cn_board_segments: Optional[List[str]] = Query(
        None,
        description="A股板块多选：MAIN/CYB/SZ_SME/KCB/BJ；仅 market=CN 生效",
    ),
    sort_by: Optional[str] = Query(None, description="排序字段白名单；仅 market=CN 生效"),
    sort_dir: str = Query("desc", description="排序方向：desc/asc"),
    preset: Optional[str] = Query(None, description="快捷观察池：startup/uptrend_pullback/resonance"),
    min_amount: Optional[float] = Query(None, ge=0, description="最低20日均成交额（元）"),
    max_bias_20: Optional[float] = Query(None, description="最大20日均线乖离率（小数）"),
    industry: Optional[str] = Query(None, description="所属行业过滤"),
    concept_code: Optional[str] = Query(None, description="概念板块代码过滤"),
    include_short_history: bool = Query(False, description="是否包含60~252根K线的次新股"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _perm: None = Depends(require_permission("channel.analyze.tab.rs")),
):
    """分析频道：A/H 股相对强度排行（读预计算表，支持 CN 多周期与行业/概念共振聚合）。"""
    try:
        from backend_core.indicators.rs_rating.service import list_rs_ratings_page

        return list_rs_ratings_page(
            db,
            market=market,
            keyword=keyword,
            date=date,
            min_rating=min_rating,
            cn_board_segments=cn_board_segments,
            sort_by=sort_by,
            sort_dir=sort_dir,
            preset=preset,
            min_amount=min_amount,
            max_bias_20=max_bias_20,
            industry=industry,
            concept_code=concept_code,
            include_short_history=include_short_history,
            page=page,
            page_size=page_size,
        )
    except Exception as e:
        logger.exception("rs-ratings 列表失败: %s", e)
        return JSONResponse(
            {"success": False, "message": str(e), "data": []},
            status_code=500,
        )


@router.get("/rs-rating")
def get_rs_rating(
    code: Optional[str] = Query(None, description="股票代码或名称"),
    stock_code: Optional[str] = Query(None, description="同 code，兼容别名"),
    date: Optional[str] = Query(None, description="基准日 YYYY-MM-DD，可选"),
    db: Session = Depends(get_db),
    _perm: None = Depends(require_permission("channel.analyze.tab.stock_ai")),
):
    """个股 IBD 风格相对强度 RS Rating（读预计算表，不现算全市场）。"""
    raw = (code or stock_code or "").strip()
    if not raw:
        return JSONResponse(
            {"success": False, "message": "请提供股票代码或名称"},
            status_code=400,
        )
    try:
        from backend_api.stock.stock_analysis_routes import resolve_levels_stock_identifier
        from backend_core.indicators.rs_rating.service import get_rs_rating_for_stock

        resolved = resolve_levels_stock_identifier(db, raw)
        status = resolved.get("status")
        if status == "ambiguous":
            return JSONResponse(
                {
                    "success": False,
                    "message": resolved.get("message") or "匹配到多只股票，请选择",
                    "candidates": resolved.get("candidates") or [],
                },
                status_code=400,
            )
        if status == "not_found" or not resolved.get("code"):
            return JSONResponse(
                {
                    "success": False,
                    "message": resolved.get("message") or "未找到匹配股票",
                },
                status_code=404,
            )
        # 港股走独立表 rs_ratings_hk；A 股走 rs_ratings
        market = (resolved.get("market") or resolved.get("market_type") or "CN").upper()
        code_n = str(resolved["code"]).strip()
        is_hk = market == "HK" or (len(code_n) == 5 and code_n.isdigit())
        is_cn = market != "HK" and len(code_n) == 6 and code_n.isdigit()
        if not is_hk and not is_cn:
            return JSONResponse(
                {
                    "success": False,
                    "message": "相对强度 RS Rating 仅支持 A 股（6 位）或港股（5 位）",
                    "reason": "market_unsupported",
                },
                status_code=400,
            )
        result = get_rs_rating_for_stock(
            db,
            code_n,
            asof=date,
            market_type="HK" if is_hk else "CN",
        )
        if not result.get("success") and result.get("reason") == "not_found":
            return JSONResponse(
                {
                    "success": False,
                    "message": result.get("message") or "尚未预计算",
                    "reason": result.get("reason"),
                    "code": code_n,
                    "name": resolved.get("name"),
                    "data": None,
                },
                status_code=404,
            )
        data = result.get("data") or {}
        if resolved.get("name") and "name" not in data:
            data["name"] = resolved.get("name")
        return {
            "success": True,
            "message": result.get("message") or "ok",
            "reason": result.get("reason"),
            "data": data,
        }
    except Exception as e:
        logger.exception("rs-rating 查询失败: %s", e)
        return JSONResponse(
            {"success": False, "message": str(e)},
            status_code=500,
        )


@router.get("/rs-rating/history")
def get_rs_rating_history(
    code: Optional[str] = Query(None, description="股票代码或名称"),
    stock_code: Optional[str] = Query(None, description="同 code，兼容别名"),
    start_date: Optional[str] = Query(None, description="起始日 YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="结束日 YYYY-MM-DD"),
    limit: int = Query(120, ge=1, le=500, description="最多返回条数"),
    db: Session = Depends(get_db),
    _perm: None = Depends(require_permission("channel.analyze.tab.stock_ai")),
):
    """个股 RS Rating 历史序列（读预计算表，日期降序）。"""
    raw = (code or stock_code or "").strip()
    if not raw:
        return JSONResponse(
            {"success": False, "message": "请提供股票代码或名称"},
            status_code=400,
        )
    try:
        from backend_api.stock.stock_analysis_routes import resolve_levels_stock_identifier
        from backend_core.indicators.rs_rating.service import list_rs_rating_history

        resolved = resolve_levels_stock_identifier(db, raw)
        status = resolved.get("status")
        if status == "ambiguous":
            return JSONResponse(
                {
                    "success": False,
                    "message": resolved.get("message") or "匹配到多只股票，请选择",
                    "candidates": resolved.get("candidates") or [],
                },
                status_code=400,
            )
        if status == "not_found" or not resolved.get("code"):
            return JSONResponse(
                {
                    "success": False,
                    "message": resolved.get("message") or "未找到匹配股票",
                },
                status_code=404,
            )
        code_n = str(resolved["code"]).strip()
        market = (resolved.get("market") or resolved.get("market_type") or "CN").upper()
        is_hk = market == "HK" or (len(code_n) == 5 and code_n.isdigit())
        is_cn = market != "HK" and len(code_n) == 6 and code_n.isdigit()
        if not is_hk and not is_cn:
            return JSONResponse(
                {
                    "success": False,
                    "message": "相对强度 RS Rating 仅支持 A 股（6 位）或港股（5 位）",
                    "reason": "market_unsupported",
                },
                status_code=400,
            )
        result = list_rs_rating_history(
            db,
            code_n,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
            market_type="HK" if is_hk else "CN",
        )
        if resolved.get("name") and not result.get("name"):
            result["name"] = resolved.get("name")
        return result
    except Exception as e:
        logger.exception("rs-rating history 查询失败: %s", e)
        return JSONResponse(
            {"success": False, "message": str(e)},
            status_code=500,
        )


class RsForcePrecomputeRequest(BaseModel):
    trade_date: Optional[str] = Field(
        None, description="单日 YYYY-MM-DD；缺省取行情最新交易日"
    )
    start_date: Optional[str] = Field(None, description="区间起点（需与 end_date 同用）")
    end_date: Optional[str] = Field(None, description="区间终点（需与 start_date 同用）")
    market: Optional[str] = Field(
        "CN", description="市场：CN=A股写入 rs_ratings；HK=港股写入 rs_ratings_hk"
    )


@router.post("/rs-rating/precompute")
def post_rs_rating_force_precompute(
    body: RsForcePrecomputeRequest = Body(...),
    _perm: None = Depends(require_permission("channel.analyze.tab.stock_ai")),
):
    """强制重算指定交易日（或短区间）的全市场 RS 截面；异步任务。"""
    from backend_core.indicators.rs_rating.force_precompute import (
        resolve_force_trade_dates,
        start_precompute,
    )

    try:
        market = (body.market or "CN").strip().upper()
        if market not in ("CN", "HK"):
            return JSONResponse(
                {"success": False, "message": "market 仅支持 CN 或 HK"},
                status_code=400,
            )
        dates = resolve_force_trade_dates(
            trade_date=body.trade_date,
            start_date=body.start_date,
            end_date=body.end_date,
            market=market,
        )
        task_id = start_precompute(dates, market=market)
        table = "rs_ratings_hk" if market == "HK" else "rs_ratings"
        return {
            "success": True,
            "task_id": task_id,
            "trade_dates": dates,
            "market": market,
            "message": (
                f"已启动{'港股' if market == 'HK' else 'A股'}全市场强制预计算"
                f"（{len(dates)} 日，写入 {table}）。"
                "RS 为截面排名，不可只算单票。"
            ),
        }
    except ValueError as e:
        return JSONResponse({"success": False, "message": str(e)}, status_code=400)
    except RuntimeError as e:
        return JSONResponse({"success": False, "message": str(e)}, status_code=409)
    except Exception as e:
        logger.exception("rs-rating force precompute 启动失败: %s", e)
        return JSONResponse({"success": False, "message": str(e)}, status_code=500)


@router.get("/rs-rating/precompute/{task_id}")
def get_rs_rating_force_precompute(
    task_id: str,
    _perm: None = Depends(require_permission("channel.analyze.tab.stock_ai")),
):
    """查询强制预计算任务进度。"""
    from backend_core.indicators.rs_rating.force_precompute import get_task

    task = get_task(task_id)
    if not task:
        return JSONResponse(
            {"success": False, "message": "任务不存在或已过期"},
            status_code=404,
        )
    return {"success": True, "data": task}


@router.get("/multi-strategy-check")
def get_multi_strategy_check(
    code: Optional[str] = Query(None, description="股票代码或名称"),
    stock_code: Optional[str] = Query(None, description="同 code，兼容别名"),
    date: Optional[str] = Query(None, description="基准日 YYYY-MM-DD，可选"),
    strategies: Optional[str] = Query(
        None, description="逗号分隔：gms,urt,sbbr,rpe；默认全部"
    ),
    use_realtime: bool = Query(
        False,
        description="实时分析：拉取最新现价元数据；策略按实时交易日尽量现算",
    ),
    db: Session = Depends(get_db),
    _perm: None = Depends(require_permission("channel.analyze.tab.stock_ai")),
):
    """个股四策略命中/得分聚合（对齐选股 scope=single 评估口径）。"""
    raw = (code or stock_code or "").strip()
    if not raw:
        return JSONResponse(
            {"success": False, "message": "请提供股票代码或名称"},
            status_code=400,
        )
    try:
        from backend_api.stock.stock_analysis_routes import resolve_levels_stock_identifier
        from backend_core.analysis.stock_multi_strategy import (
            collect_stock_multi_strategy_check,
        )

        resolved = resolve_levels_stock_identifier(db, raw)
        status = resolved.get("status")
        if status == "ambiguous":
            return JSONResponse(
                {
                    "success": False,
                    "message": resolved.get("message") or "匹配到多只股票，请选择",
                    "candidates": resolved.get("candidates") or [],
                },
                status_code=400,
            )
        if status == "not_found" or not resolved.get("code"):
            return JSONResponse(
                {
                    "success": False,
                    "message": resolved.get("message") or "未找到匹配股票",
                    "candidates": [],
                },
                status_code=404,
            )
        data = collect_stock_multi_strategy_check(
            db,
            code=str(resolved["code"]),
            name=resolved.get("name") or "",
            date=date,
            strategies=_parse_strategies(strategies),
            use_realtime=bool(use_realtime),
        )
        return {"success": True, "data": data}
    except Exception as e:
        logger.exception("multi-strategy-check failed")
        try:
            db.rollback()
        except Exception:
            pass
        return JSONResponse(
            {"success": False, "message": f"个股多策略分析失败: {e}"},
            status_code=500,
        )


@router.get("/stock-analysis-bundle")
def get_stock_analysis_bundle(
    request: Request,
    code: Optional[str] = Query(None, description="股票代码或名称"),
    stock_code: Optional[str] = Query(None, description="同 code，兼容别名"),
    date: Optional[str] = Query(None, description="基准日 YYYY-MM-DD，可选"),
    strategies: Optional[str] = Query(
        None, description="逗号分隔：gms,urt,sbbr,csb；默认全部"
    ),
    use_realtime: bool = Query(
        False,
        description="实时分析：拉取最新现价；明细与策略按实时口径",
    ),
    db: Session = Depends(get_db),
    _perm: None = Depends(require_permission("channel.analyze.tab.stock_ai")),
):
    """个股分析统一入口：四策略（GMS/URT/SBBR/CSB）+ RS/资金/阻力/形态/波段/江恩 + 综合交易计划。"""
    raw = (code or stock_code or "").strip()
    if not raw:
        return JSONResponse(
            {"success": False, "message": "请提供股票代码或名称"},
            status_code=400,
        )
    parsed_strategies = _parse_stock_strategies(strategies)
    try:
        from backend_core.analysis import bundle_cache
        from backend_core.analysis.stock_analysis_bundle import (
            _resolve_stock,
            build_stock_analysis_bundle,
        )

        # P2 跨进程版本感知预压缩缓存（默认关闭 SSA_BUNDLE_CACHE_ENABLED=0，权限校验已在依赖中完成）
        if not use_realtime and bundle_cache.is_bundle_cache_enabled():
            resolved = _resolve_stock(db, raw)
            if resolved.get("status") == "ok" and resolved.get("code"):
                code_n = str(resolved["code"])
                market_n = str(resolved.get("market") or resolved.get("market_type") or "CN").upper()
                g_ver, s_ver = bundle_cache.get_cache_versions(db, code_n)
                ckey = bundle_cache.build_cache_key(
                    code=code_n,
                    market=market_n,
                    requested_date=date,
                    strategies=parsed_strategies,
                    global_ver=g_ver,
                    stock_ver=s_ver,
                )
                ae = request.headers.get("accept-encoding", "") if request is not None else ""
                hit_gz = bundle_cache.get_cached_gz(ckey)
                if hit_gz is not None:
                    body_bytes, hdrs = bundle_cache.decompress_if_needed(hit_gz, ae)
                    hdrs["X-Bundle-Cache"] = "HIT"
                    return Response(content=body_bytes, media_type="application/json; charset=utf-8", headers=hdrs)

                is_leader, wait_ev = bundle_cache.acquire_singleflight(ckey)
                if not is_leader and wait_ev is not None:
                    wait_ev.wait(timeout=15.0)
                    hit_gz2 = bundle_cache.get_cached_gz(ckey)
                    if hit_gz2 is not None:
                        body_bytes, hdrs = bundle_cache.decompress_if_needed(hit_gz2, ae)
                        hdrs["X-Bundle-Cache"] = "HIT-SF"
                        return Response(content=body_bytes, media_type="application/json; charset=utf-8", headers=hdrs)
                    is_leader = False

                try:
                    result = build_stock_analysis_bundle(
                        db,
                        code=code_n,
                        name=str(resolved.get("name") or ""),
                        date=date,
                        strategies=parsed_strategies,
                        use_realtime=False,
                    )
                    if not result.get("success"):
                        status = int(result.get("http_status") or 400)
                        body = {
                            "success": False,
                            "message": result.get("message") or "分析失败",
                        }
                        if result.get("candidates") is not None:
                            body["candidates"] = result.get("candidates") or []
                        return JSONResponse(body, status_code=status)

                    resp_obj = {"success": True, "data": result.get("data")}
                    d_out = result.get("data") or {}
                    core_ok = all(
                        isinstance(d_out.get(k), dict) and bool(d_out[k].get("ok"))
                        for k in ("levels", "pattern", "swing", "gann", "trade_plan")
                    ) and not d_out.get("strategy_error")
                    if core_ok:
                        g_ver_after, s_ver_after = bundle_cache.get_cache_versions(db, code_n)
                        if (g_ver_after, s_ver_after) == (g_ver, s_ver):
                            gz_bytes = bundle_cache.serialize_and_compress(resp_obj)
                            bundle_cache.put_cached_gz(ckey, gz_bytes)
                            body_bytes, hdrs = bundle_cache.decompress_if_needed(gz_bytes, ae)
                            hdrs["X-Bundle-Cache"] = "MISS"
                            return Response(content=body_bytes, media_type="application/json; charset=utf-8", headers=hdrs)
                    return resp_obj
                finally:
                    if is_leader:
                        bundle_cache.release_singleflight(ckey)

        result = build_stock_analysis_bundle(
            db,
            code=raw,
            date=date,
            strategies=parsed_strategies,
            use_realtime=bool(use_realtime),
        )
        if not result.get("success"):
            status = int(result.get("http_status") or 400)
            body = {
                "success": False,
                "message": result.get("message") or "分析失败",
            }
            if result.get("candidates") is not None:
                body["candidates"] = result.get("candidates") or []
            return JSONResponse(body, status_code=status)
        return {"success": True, "data": result.get("data")}
    except Exception as e:
        logger.exception("stock-analysis-bundle failed")
        try:
            db.rollback()
        except Exception:
            pass
        return JSONResponse(
            {"success": False, "message": f"个股综合分析失败: {e}"},
            status_code=500,
        )


class StockIntegratedTradePlanBody(BaseModel):
    code: str = Field(..., min_length=1, max_length=32, description="股票代码")
    date: Optional[str] = Field(None, description="基准日 YYYY-MM-DD")
    snapshots: Optional[Dict[str, Any]] = Field(
        None,
        description="前端已拉取的分析快照：strategy/levels/pattern/swing/gann",
    )


@router.post("/stock-integrated-trade-plan")
def post_stock_integrated_trade_plan(
    body: StockIntegratedTradePlanBody,
    db: Session = Depends(get_db),
    _perm: None = Depends(require_permission("channel.analyze.tab.stock_ai")),
):
    """个股分析：整合四策略、结构位、形态、波段与江恩，输出短线/中长线交易策略。"""
    raw = (body.code or "").strip()
    if not raw:
        return JSONResponse(
            {"success": False, "message": "请提供股票代码"},
            status_code=400,
        )
    try:
        from backend_api.stock.stock_analysis_routes import resolve_levels_stock_identifier
        from backend_core.analysis.integrated_trade_plan import build_integrated_trade_plan
        from backend_core.analysis.stock_multi_strategy import collect_strategy_raw_rows

        resolved = resolve_levels_stock_identifier(db, raw)
        status = resolved.get("status")
        if status == "ambiguous":
            return JSONResponse(
                {
                    "success": False,
                    "message": resolved.get("message") or "匹配到多只股票，请选择",
                    "candidates": resolved.get("candidates") or [],
                },
                status_code=400,
            )
        if status == "not_found" or not resolved.get("code"):
            return JSONResponse(
                {
                    "success": False,
                    "message": resolved.get("message") or "未找到匹配股票",
                },
                status_code=404,
            )
        code_n = str(resolved["code"])
        trade_date = (str(body.date).strip()[:10] if body.date else None)

        snapshots = body.snapshots if isinstance(body.snapshots, dict) else {}
        strategy_pack = snapshots.get("strategy")
        if not isinstance(strategy_pack, dict) or not strategy_pack.get("summaries"):
            strategy_pack = collect_strategy_raw_rows(db, code=code_n, date=trade_date)

        ctx = {
            "meta": {
                "code": code_n,
                "name": resolved.get("name") or "",
                "trade_date": trade_date or strategy_pack.get("trade_date"),
            },
            "strategy_pack": strategy_pack,
            "levels": snapshots.get("levels"),
            "pattern": snapshots.get("pattern"),
            "swing": snapshots.get("swing"),
            "gann": snapshots.get("gann"),
            "fundamental_flags": None,
            "trash_filter": None,
        }
        try:
            from backend_core.analysis.fundamental_flags import compute_fundamental_flags

            ctx["fundamental_flags"] = compute_fundamental_flags(
                db,
                code=code_n,
                name=resolved.get("name") or "",
                market="CN",
                asof=trade_date,
            )
        except Exception:
            logger.debug("trade-plan fundamental enrich skip code=%s", code_n)
        try:
            from backend_core.analysis.trash_stock_filter import evaluate_stock_trash_detail

            ctx["trash_filter"] = evaluate_stock_trash_detail(
                db,
                code=code_n,
                name=resolved.get("name") or "",
                asof_date=trade_date,
            )
        except Exception:
            logger.debug("trade-plan trash enrich skip code=%s", code_n)
        plan = build_integrated_trade_plan(ctx)
        return {
            "success": True,
            "data": {
                "stock": {"code": code_n, "name": resolved.get("name") or ""},
                "trade_date": ctx["meta"].get("trade_date"),
                "plan": plan,
            },
        }
    except Exception as e:
        logger.exception("stock-integrated-trade-plan failed")
        try:
            db.rollback()
        except Exception:
            pass
        return JSONResponse(
            {"success": False, "message": f"综合交易策略合成失败: {e}"},
            status_code=500,
        )


@router.get("/leader-mid-signals")
def get_leader_mid_signals(
    board_kind: str = Query(..., description="industry | concept"),
    board_code: Optional[str] = Query(
        None, description="单板代码；all/全部=该类型下全部板块"
    ),
    board_codes: Optional[str] = Query(
        None, description="多板代码，逗号分隔；优先于 board_code"
    ),
    board_code_source: str = Query("tonghuashun"),
    board_name: Optional[str] = Query(None),
    strategies: Optional[str] = Query(
        None, description="逗号分隔：gms,urt,sbbr,rpe；默认全部"
    ),
    role_mode: str = Query("today", description="today（当日短线）| recent_5d（近5日主线回溯）"),
    db: Session = Depends(get_db),
    _user: Optional[User] = Depends(get_current_user_optional),
):
    """板块龙头+中军在 GMS/URT/SBBR/RPE 上的命中矩阵。

    支持 board_codes 多选，或 board_code=all 汇总全部板块。
    """
    kind = (board_kind or "").strip().lower()
    if kind not in ("industry", "concept"):
        return JSONResponse(
            {"success": False, "message": "board_kind 须为 industry 或 concept"},
            status_code=400,
        )
    codes_list = [
        p.strip()
        for p in str(board_codes or "").split(",")
        if p and str(p).strip()
    ]
    single = (board_code or "").strip()
    if not codes_list and not single:
        return JSONResponse(
            {"success": False, "message": "请提供 board_code 或 board_codes"},
            status_code=400,
        )
    try:
        from backend_core.analysis.board_signals import collect_leader_mid_strategy_hits

        data = collect_leader_mid_strategy_hits(
            db,
            board_kind=kind,
            board_code="" if codes_list else single,
            board_codes=codes_list or None,
            board_code_source=board_code_source,
            board_name=board_name,
            strategies=_parse_strategies(strategies),
            role_mode=role_mode,
        )
        return {"success": True, "data": data}
    except Exception as e:
        logger.exception("leader-mid-signals failed")
        try:
            db.rollback()
        except Exception:
            pass
        return JSONResponse(
            {"success": False, "message": f"龙头中军分析失败: {e}"},
            status_code=500,
        )


@router.post("/leader-mid-signals")
def post_leader_mid_signals(
    body: LeaderMidSignalsPostRequest = Body(...),
    db: Session = Depends(get_db),
    _user: Optional[User] = Depends(get_current_user_optional),
):
    """POST 版龙头中军四策略命中查询（支持大批量板码、按需策略、可选两段式 levels）。"""
    kind = (body.board_kind or "").strip().lower()
    if kind not in ("industry", "concept"):
        return JSONResponse(
            {"success": False, "message": "board_kind 须为 industry 或 concept"},
            status_code=400,
        )
    codes_list = [
        str(c or "").strip() for c in (body.board_codes or []) if str(c or "").strip()
    ]
    codes_list = list(dict.fromkeys(codes_list))
    single = (body.board_code or "").strip()
    if not codes_list and not single:
        return JSONResponse(
            {"success": False, "message": "请提供 board_code 或 board_codes"},
            status_code=400,
        )
    if len(codes_list) > 200:
        return JSONResponse(
            {"success": False, "message": f"单次最多查询 200 个板块，当前 {len(codes_list)} 个"},
            status_code=400,
        )
    raw_strats = ",".join(body.strategies) if body.strategies else None
    try:
        from backend_core.analysis.board_signals import collect_leader_mid_strategy_hits

        data = collect_leader_mid_strategy_hits(
            db,
            board_kind=kind,
            board_code="" if codes_list else single,
            board_codes=codes_list or None,
            board_code_source=body.board_code_source or "tonghuashun",
            board_name=body.board_name,
            strategies=_parse_strategies(raw_strats),
            include_levels=bool(body.include_levels),
            role_mode=body.role_mode or "today",
        )
        return {"success": True, "data": data}
    except Exception as e:
        logger.exception("post leader-mid-signals failed")
        try:
            db.rollback()
        except Exception:
            pass
        return JSONResponse(
            {"success": False, "message": f"龙头中军分析失败: {e}"},
            status_code=500,
        )


@router.post("/leader-mid-levels")
def post_leader_mid_levels(
    body: LeaderMidLevelsPostRequest = Body(...),
    db: Session = Depends(get_db),
    _user: Optional[User] = Depends(get_current_user_optional),
):
    """按股票代码列表批量获取 KDE 与参考价位（供两段式按需回填）。"""
    uniq = list(dict.fromkeys(_norm_code(c) for c in (body.codes or []) if _norm_code(c)))
    if not uniq:
        return JSONResponse({"success": False, "message": "请提供股票代码"}, status_code=400)
    if len(uniq) > 500:
        return JSONResponse(
            {"success": False, "message": f"单次最多查询 500 只股票，当前 {len(uniq)} 只"},
            status_code=400,
        )
    try:
        from backend_core.analysis.board_signals import (
            _compute_nearest_level_metrics,
            _levels_for_codes,
        )

        levels_map = _levels_for_codes(db, uniq)
        items = {}
        for c, lv in levels_map.items():
            lc = lv.get("last_close")
            metrics = _compute_nearest_level_metrics(
                lc, lv.get("kde_support"), lv.get("kde_resistance"), lv.get("reference_levels")
            )
            items[c] = {
                **lv,
                "price_for_distance": lc,
                "price_source": "daily_close" if lc is not None else None,
                **metrics,
            }
        return {"success": True, "data": {"asof": body.asof, "items": items}}
    except Exception as e:
        logger.exception("post leader-mid-levels failed")
        try:
            db.rollback()
        except Exception:
            pass
        return JSONResponse(
            {"success": False, "message": f"参考价位计算失败: {e}"},
            status_code=500,
        )


@router.post("/board-signals/observe")
def add_board_signal_observe(
    body: BoardObserveRequest = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """一键加入对应策略交易观察池（板块分析/龙头中军共用权限）。"""
    _require_board_observe_perm(db, user)
    strategy = (body.strategy or "").strip().lower()
    code = _norm_code(body.code)
    if not code:
        raise HTTPException(status_code=400, detail="股票代码无效")
    if strategy not in ("gms", "urt", "sbbr", "rpe"):
        raise HTTPException(status_code=400, detail="strategy 须为 gms/urt/sbbr/rpe")

    market = (body.market or "CN").strip().upper() or "CN"
    snap = dict(body.snapshot or {})
    if body.note:
        snap["analysis_note"] = body.note
    advice = snap.get("trade_advice") if isinstance(snap.get("trade_advice"), dict) else {}
    if advice.get("summary") and "analysis_note" not in snap:
        snap["analysis_note"] = advice.get("summary")

    sig_date = _parse_date(body.signal_date) or _parse_date(
        snap.get("search_date") or snap.get("signal_date") or snap.get("date")
    )
    if sig_date is None:
        sig_date = date.today()

    try:
        if strategy == "gms":
            return _add_gms(db, user, code, body.name, market, sig_date, snap)
        if strategy == "urt":
            return _add_urt(db, user, code, body.name, market, sig_date, snap)
        if strategy == "sbbr":
            return _add_sbbr(db, user, code, body.name, market, sig_date, snap)
        return _add_rpe(db, user, code, body.name, market, sig_date, snap)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("board observe failed")
        try:
            db.rollback()
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=f"加入观察失败: {e}")


def _add_gms(db, user, code, name, market, sig_date, snap):
    from backend_api.gms_trade_observe_routes import attach_price_plan_to_snapshot
    from backend_api.services.gms_strategy_watchlist import ensure_gms_strategy_watchlist_stock
    from backend_api import trade_observe_service as svc

    ensure_gms_strategy_watchlist_stock(db, market=market, code=code, name=name)
    snapshot_with_plan = attach_price_plan_to_snapshot(
        db, snap, market=market, code=code, signal_date=sig_date
    )
    before_codes = set(svc.list_observe_codes(db, user.id, source=svc.SOURCE_GMS))
    row = svc.add_observe(
        db,
        user,
        source=svc.SOURCE_GMS,
        code=code,
        market=market,
        name=name,
        signal_date=sig_date,
        snapshot=snapshot_with_plan,
        extra={"key_focus_flag": False},
    )
    key = svc.code_key(market, code)
    duplicated = key in before_codes
    return {"success": True, "id": row.id, "duplicated": duplicated, "strategy": "gms"}


def _add_urt(db, user, code, name, market, sig_date, snap):
    from backend_api import trade_observe_service as svc

    before_codes = set(svc.list_observe_codes(db, user.id, source=svc.SOURCE_URT))
    row = svc.add_observe(
        db,
        user,
        source=svc.SOURCE_URT,
        code=code,
        market=market,
        name=name,
        signal_date=sig_date,
        snapshot=snap,
    )
    key = svc.code_key(market, code)
    duplicated = key in before_codes
    return {"success": True, "id": row.id, "duplicated": duplicated, "strategy": "urt"}


def _add_sbbr(db, user, code, name, market, sig_date, snap):
    from backend_api.models import SBBRTradeObserveStock

    existing = (
        db.query(SBBRTradeObserveStock)
        .filter(
            SBBRTradeObserveStock.user_id == user.id,
            SBBRTradeObserveStock.market == market,
            SBBRTradeObserveStock.code == code,
        )
        .first()
    )
    if existing:
        return {"success": True, "id": existing.id, "duplicated": True, "strategy": "sbbr"}
    row = SBBRTradeObserveStock(
        user_id=user.id,
        market=market,
        code=code,
        name=name,
        signal_snapshot_json=snap,
        signal_date=sig_date,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"success": True, "id": row.id, "strategy": "sbbr"}


def _add_rpe(db, user, code, name, market, sig_date, snap):
    from backend_api.models import RPETradeObserveStock
    from backend_api.rpe_routes import _ensure_rpe_trade_observe_schema

    _ensure_rpe_trade_observe_schema()
    existing = (
        db.query(RPETradeObserveStock)
        .filter(
            RPETradeObserveStock.user_id == user.id,
            RPETradeObserveStock.market == market,
            RPETradeObserveStock.code == code,
        )
        .first()
    )
    if existing:
        return {"success": True, "id": existing.id, "duplicated": True, "strategy": "rpe"}
    row = RPETradeObserveStock(
        user_id=user.id,
        market=market,
        code=code,
        name=name,
        signal_snapshot_json=snap,
        signal_date=sig_date,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"success": True, "id": row.id, "strategy": "rpe"}


@router.post("/gms-strategy-watchlist/add")
def add_gms_strategy_watchlist_from_analysis(
    body: GmsStrategyWatchlistAddRequest = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """
    将股票加入启用中的 GMS 策略观察股池（gms_strategy_version_stocks）。
    支持单只或多只；已存在则跳过，不另起存储。
    """
    _require_gms_strategy_watchlist_perm(db, user)
    from backend_api.services.gms_strategy_watchlist import (
        BOARD_ROLE_REMARK,
        add_gms_strategy_watchlist_stocks_batch,
    )

    remark = (body.remark or "").strip() or BOARD_ROLE_REMARK
    board_hint = (body.board_name or body.board_code or "").strip()
    if board_hint and BOARD_ROLE_REMARK in remark:
        remark = f"{BOARD_ROLE_REMARK}（{board_hint}）"

    stocks = [
        {
            "code": _norm_code(item.code),
            "name": item.name,
            "market": (item.market or "CN").strip().upper() or "CN",
            "role": item.role,
        }
        for item in body.stocks
    ]
    try:
        summary = add_gms_strategy_watchlist_stocks_batch(db, stocks, remark=remark)
        db.commit()
    except Exception as e:
        logger.exception("gms strategy watchlist add failed")
        try:
            db.rollback()
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=f"加入 GMS 策略观察股失败: {e}")

    return {
        "success": True,
        "added": summary["added"],
        "skipped": summary["skipped"],
        "failed": summary["failed"],
        "total": summary["total"],
        "version_id": summary.get("version_id"),
        "items": summary["items"],
        "message": (
            f"新增 {summary['added']}，跳过 {summary['skipped']}，失败 {summary['failed']}"
        ),
    }
