# -*- coding: utf-8 -*-
"""CSB 通道粘合突破策略 — 管理端 API（参数版本 + 预计算 + 回测）。"""

from __future__ import annotations

import json
import logging
import threading
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from backend_api.auth import get_current_admin
from backend_api.database import get_db
from backend_api.services.operation_logs_schema import ensure_operation_logs_system_schema
from backend_core.strategies.csb.config import CSBConfigManager

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/admin/csb",
    tags=["CSB Admin"],
    dependencies=[Depends(get_current_admin)],
)


class StrategyConfigCreateBody(BaseModel):
    name: str = Field(..., description="版本名称")
    config_params: Optional[Dict[str, Any]] = None
    version_label: Optional[str] = None
    description: Optional[str] = None
    is_active: bool = True
    is_default: bool = False
    precompute_enabled: bool = False
    created_by: Optional[str] = None


class StrategyConfigUpdateBody(BaseModel):
    name: Optional[str] = None
    config_params: Optional[Dict[str, Any]] = None
    version_label: Optional[str] = None
    description: Optional[str] = None
    is_active: Optional[bool] = None
    is_default: Optional[bool] = None
    precompute_enabled: Optional[bool] = None


class BacktestCreateBody(BaseModel):
    start_date: str
    end_date: str
    task_name: Optional[str] = None
    strategy_config_id: Optional[int] = None
    target_pct: float = 0.10
    target_pct_max: Optional[float] = Field(
        None,
        description="目标涨幅上限（小数）。缺省等于 target_pct；如 0.05 与 0.08 表示 5%～8%",
    )
    horizon_days: int = 10
    min_score: Optional[float] = None
    use_trace: bool = True
    exit_mode: str = Field(
        "hit_rate",
        description=(
            "出场模式: hit_rate=命中率(不止损) | risk_exit=纪律出场(止损/连跌/回撤) "
            "| structure_exit=结构出场(支撑止损/阻力止盈)"
        ),
    )
    stock_pool_mode: Optional[str] = Field(
        "all",
        description="股票池: all / single / custom / watchlist / gms_watchlist / industry_board / concept_board",
    )
    stock_code: Optional[str] = None
    stock_pool: Optional[List[str]] = None
    watchlist_user_id: Optional[int] = None
    industry_board_codes: Optional[List[str]] = None
    concept_board_codes: Optional[List[str]] = None
    cn_board_segment: Optional[str] = Field(
        None, description="A股板块(单选兼容): ALL/MAIN/CYB/SZ_SME/KCB/BJ"
    )
    cn_board_segments: Optional[List[str]] = Field(
        None, description="A股板块多选: MAIN/CYB/SZ_SME/KCB/BJ；空或不传=全部"
    )
    compare_hit_rate: Optional[bool] = Field(
        None,
        description="结构/纪律出场完成后是否自动再跑一条同配置命中率对照；默认对非 hit_rate 开启",
    )
    signal_quality_mode: Optional[str] = Field(
        "standard",
        description="信号质量: standard=标准 | premium=精选",
    )
    preset_id: Optional[str] = Field(
        None,
        description=(
            "回测优化预设: optimized_probe / breakout_lps_only / breakout_lps_v3 / hit_rate_probe "
            "/ structure_v2 / structure_v3 / structure_v4 / structure_v5 / structure_v6"
        ),
    )
    min_touch_count: Optional[int] = Field(
        None, ge=0, description="PROBE 最低回踩次数；0 或不传=不限制"
    )
    max_touch_count: Optional[int] = Field(
        None, ge=0, description="PROBE 最高回踩次数；0 或不传=不限制"
    )
    min_channel_width_pct: Optional[float] = Field(
        None,
        ge=0,
        description="最小通道宽度（相对收盘价小数，如 0.02=2%）；不传=不限制",
    )
    min_entry_pos_in_channel: Optional[float] = Field(
        None,
        description="最小入场通道位置 (价-下轨)/(上轨-下轨)，如 0=不低于下轨；不传=不限制",
    )
    probe_min_score: Optional[float] = Field(
        None, description="PROBE 额外最低得分（可高于全局 min_score）"
    )
    max_signals_per_day: Optional[int] = Field(
        None, ge=0, description="单日最多纳入信号数（按得分降序）；0=不限制"
    )
    allowed_signal_types: Optional[List[str]] = Field(
        None, description="允许的信号类型列表，如 CSB_PROBE / CSB_BREAKOUT / CSB_LPS"
    )
    defense_overrides: Optional[Dict[str, Any]] = Field(
        None,
        description="任务级防御参数覆盖，如 channel_fail_buffer_pct / channel_fail_confirm_days",
    )


class BatchDeleteBody(BaseModel):
    task_ids: List[str] = Field(default_factory=list)


class TracePurgeBody(BaseModel):
    config_id: int = Field(..., ge=1, description="参数版本 ID")


class TraceRefreshRangeBody(BaseModel):
    config_id: int = Field(..., ge=1, description="参数版本 ID")
    start_date: str = Field(..., description="开始日期 YYYY-MM-DD")
    end_date: str = Field(..., description="结束日期 YYYY-MM-DD")
    purge_first: bool = Field(
        True,
        description="刷新前先删除该版本在 start_date～end_date 内的 trace（非整版）",
    )


def write_csb_audit(
    db: Session,
    log_type: str,
    log_message: Dict[str, Any],
    *,
    affected_count: int = 0,
    log_status: str = "success",
    error_info: Optional[str] = None,
) -> None:
    if not log_type.startswith("csb_"):
        log_type = f"csb_{log_type}"
    try:
        ensure_operation_logs_system_schema(db)
        db.execute(
            text(
                """
                INSERT INTO operation_logs
                (log_type, log_message, affected_count, log_status, error_info, log_time)
                VALUES (:lt, :lm, :ac, :st, :err, NOW())
                """
            ),
            {
                "lt": log_type,
                "lm": json.dumps(log_message, ensure_ascii=False, default=str),
                "ac": affected_count,
                "st": log_status,
                "err": error_info,
            },
        )
        db.commit()
    except Exception as e:
        logger.warning("写入 CSB 审计日志失败: %s", e)
        try:
            db.rollback()
        except Exception:
            pass


def _resolve_effective_config_id(db: Session, mgr: CSBConfigManager) -> Optional[int]:
    from backend_api.models import CSBStrategyConfig

    mgr.ensure_default_row(db)
    row = (
        db.query(CSBStrategyConfig)
        .filter(CSBStrategyConfig.is_default.is_(True))
        .order_by(CSBStrategyConfig.id.asc())
        .first()
    )
    if not row:
        row = (
            db.query(CSBStrategyConfig)
            .filter(CSBStrategyConfig.is_active.is_(True))
            .order_by(CSBStrategyConfig.id.asc())
            .first()
        )
    return int(row.id) if row else None


def _get_config_meta(db: Session, mgr: CSBConfigManager, config_id: int) -> Dict[str, Any]:
    row = mgr.get_config_row(db, config_id)
    if not row:
        return {}
    data = mgr._serialize_row(row)
    effective_id = _resolve_effective_config_id(db, mgr)
    data["config_params"] = mgr.get_config(config_id, db=db)
    data["is_effective"] = effective_id is not None and int(config_id) == int(effective_id)
    if data.get("version_label") is None and hasattr(row, "version_label"):
        data["version_label"] = getattr(row, "version_label", None)
    return data


def _resolve_strategy_config_id(db: Session, config_id: Optional[int]) -> int:
    from backend_api.models import CSBStrategyConfig

    mgr = CSBConfigManager()
    mgr.ensure_default_row(db)
    if config_id is not None:
        row = mgr.get_config_row(db, int(config_id))
        if not row:
            raise HTTPException(status_code=404, detail=f"参数版本不存在: {config_id}")
        return int(config_id)
    row = (
        db.query(CSBStrategyConfig)
        .filter(CSBStrategyConfig.is_default.is_(True))
        .order_by(CSBStrategyConfig.id.asc())
        .first()
    )
    if not row:
        row = (
            db.query(CSBStrategyConfig)
            .filter(CSBStrategyConfig.is_active.is_(True))
            .order_by(CSBStrategyConfig.id.asc())
            .first()
        )
    if not row:
        raise HTTPException(status_code=400, detail="无可用 CSB 参数版本")
    return int(row.id)


def _resolve_signals_config_id(db: Session, config_id: Optional[int]) -> int:
    """信号查询：显式 config 校验存在；缺省先 default，再预计算启用版，再无则 400。"""
    mgr = CSBConfigManager()
    mgr.ensure_default_row(db)
    if config_id is not None:
        row = mgr.get_config_row(db, int(config_id))
        if not row:
            raise HTTPException(status_code=404, detail=f"参数版本不存在: {config_id}")
        return int(config_id)
    effective = _resolve_effective_config_id(db, mgr)
    if effective is not None:
        return int(effective)
    from backend_core.strategies.csb.scheduled_precompute import list_precompute_config_ids

    ids = list_precompute_config_ids(db) or mgr.list_precompute_config_ids(db)
    if ids:
        return int(ids[0])
    raise HTTPException(status_code=400, detail="无可用 CSB 参数版本")


def _normalize_a_code(code: str) -> str:
    s = str(code or "").strip()
    if s.isdigit() and len(s) <= 6:
        return s.zfill(6)
    return s


def _normalize_board_codes(raw: Optional[List[str]], *, upper: bool = False) -> List[str]:
    if not raw:
        return []
    out: List[str] = []
    for item in raw:
        for part in str(item or "").split(","):
            code = part.strip()
            if not code:
                continue
            if upper:
                code = code.upper()
            if code not in out:
                out.append(code)
    return out


def _normalize_cn_board_segment(raw: Optional[str]) -> Optional[str]:
    from backend_api.utils.cn_listed_board_filter import normalize_list_board_segment

    seg = (raw or "").strip().upper()
    if not seg or seg == "ALL":
        return None
    if not normalize_list_board_segment(seg):
        raise HTTPException(status_code=400, detail="cn_board_segment 无效，可选: ALL/MAIN/CYB/SZ_SME/KCB/BJ")
    return seg


def _resolve_cn_board_segments(
    segments: Optional[List[str]],
    legacy_single: Optional[str] = None,
) -> List[str]:
    """多选优先；兼容单字段。空/ALL → []（不限）。"""
    from backend_api.utils.cn_listed_board_filter import normalize_list_board_segment

    raws: List[str] = []
    if isinstance(segments, (list, tuple)) and segments:
        raws = [str(x).strip() for x in segments if str(x).strip()]
    elif legacy_single:
        # 兼容逗号拼接：MAIN,CYB
        raws = [p.strip() for p in str(legacy_single).split(",") if p.strip()]

    if not raws:
        return []
    if any(s.upper() == "ALL" for s in raws):
        return []

    out: List[str] = []
    seen = set()
    for s in raws:
        u = s.upper()
        if not normalize_list_board_segment(u):
            raise HTTPException(
                status_code=400,
                detail="cn_board_segment 无效，可选: ALL/MAIN/CYB/SZ_SME/KCB/BJ（可多选）",
            )
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def _apply_cn_board_segment(codes: List[str], board_segment: Optional[str]) -> List[str]:
    seg = _normalize_cn_board_segment(board_segment)
    if not seg:
        return codes
    from backend_api.utils.cn_listed_board_filter import filter_stock_codes_by_board_segment

    return filter_stock_codes_by_board_segment(codes, seg)


def _apply_cn_board_segments(codes: List[str], board_segments: Optional[List[str]]) -> List[str]:
    segs = [str(x).strip().upper() for x in (board_segments or []) if str(x).strip()]
    if not segs:
        return codes
    from backend_api.utils.cn_listed_board_filter import filter_stock_codes_by_board_segments

    return filter_stock_codes_by_board_segments(codes, segs)


def _distinct_watchlist_codes(db: Session, user_id: Optional[int] = None) -> List[str]:
    from backend_api.models import Watchlist

    q = db.query(Watchlist.stock_code)
    if user_id is not None:
        q = q.filter(Watchlist.user_id == int(user_id))
    rows = q.distinct().all()
    return sorted({_normalize_a_code(str(r[0])) for r in rows if r[0] and str(r[0]).strip()})


def _distinct_gms_strategy_stock_codes(db: Session) -> List[str]:
    from backend_api.models import GMSStrategyVersion, GMSStrategyVersionStock

    rows = (
        db.query(GMSStrategyVersionStock.stock_code)
        .join(GMSStrategyVersion, GMSStrategyVersion.id == GMSStrategyVersionStock.version_id)
        .filter(
            GMSStrategyVersion.is_active.is_(True),
            func.lower(func.trim(func.coalesce(GMSStrategyVersionStock.status, ""))) == "active",
            GMSStrategyVersionStock.market == "A",
        )
        .distinct()
        .all()
    )
    return sorted({_normalize_a_code(str(r[0])) for r in rows if r[0] and str(r[0]).strip()})


def _resolve_industry_codes(db: Session, raw: List[str]) -> tuple:
    from backend_api.models import IndustryBoardConstituent
    from backend_api.utils.bk_board_code import resolve_industry_board_codes

    bcodes = resolve_industry_board_codes(db, raw)
    if not bcodes:
        return [], []
    rows = (
        db.query(IndustryBoardConstituent.stock_code)
        .filter(IndustryBoardConstituent.board_code.in_(bcodes))
        .distinct()
        .all()
    )
    pool = sorted({_normalize_a_code(str(r[0])) for r in rows if r[0] and str(r[0]).strip()})
    return bcodes, pool


def _resolve_concept_codes(db: Session, raw: List[str]) -> tuple:
    from backend_api.models import ConceptBoardConstituent

    bcodes = _normalize_board_codes(raw, upper=True)
    if not bcodes:
        return [], []
    rows = (
        db.query(ConceptBoardConstituent.stock_code)
        .filter(ConceptBoardConstituent.board_code.in_(bcodes))
        .distinct()
        .all()
    )
    pool = sorted({_normalize_a_code(str(r[0])) for r in rows if r[0] and str(r[0]).strip()})
    return bcodes, pool


def _attach_csb_trade_meta(db: Session, config: Dict[str, Any]) -> Dict[str, Any]:
    from backend_core.strategies.csb.backtest_runner import build_csb_trade_meta

    mgr = CSBConfigManager()
    mgr.ensure_default_row(db)
    sid = config.get("strategy_config_id")
    strategy_cfg = mgr.get_config(int(sid) if sid is not None else None, db=db)
    min_score = config.get("min_score")
    if min_score is None:
        min_score = strategy_cfg.get("min_score")
    meta = build_csb_trade_meta(
        target_pct=float(config.get("target_pct", 0.10)),
        horizon_days=int(config.get("horizon_days", 10)),
        min_score=min_score,
        use_trace=bool(config.get("use_trace", True)),
        exit_mode=str(config.get("exit_mode") or "hit_rate"),
        cfg=strategy_cfg,
    )
    config["risk_params"] = meta["risk_params"]
    config["trade_logic"] = meta["trade_logic"]
    config["strategy_risk"] = meta["risk_params"]
    return config


def _build_backtest_config(db: Session, body: BacktestCreateBody) -> Dict[str, Any]:
    from backend_core.strategies.csb.backtest_presets import apply_backtest_preset
    from backend_core.strategies.csb.backtest_runner import resolve_target_pct_range

    if body.preset_id:
        try:
            merged = apply_backtest_preset(str(body.preset_id), body.model_dump())
            body = BacktestCreateBody(**merged)
        except KeyError:
            raise HTTPException(status_code=400, detail=f"未知回测预设: {body.preset_id}")
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"应用回测预设失败: {e}")

    mode = (body.stock_pool_mode or "all").strip() or "all"
    cn_segs = _resolve_cn_board_segments(body.cn_board_segments, body.cn_board_segment)
    cn_seg = cn_segs[0] if len(cn_segs) == 1 else (",".join(cn_segs) if cn_segs else None)
    target_lo, target_hi = resolve_target_pct_range(body.target_pct, body.target_pct_max)

    mgr = CSBConfigManager()
    mgr.ensure_default_row(db)
    effective_id = _resolve_effective_config_id(db, mgr)
    requested_id = body.strategy_config_id
    if requested_id is not None:
        try:
            requested_id = int(requested_id)
        except (TypeError, ValueError):
            requested_id = None
    resolved_id = requested_id if requested_id is not None else effective_id
    meta = _get_config_meta(db, mgr, int(resolved_id)) if resolved_id is not None else {}
    strategy_cfg = meta.get("config_params") if isinstance(meta.get("config_params"), dict) else {}
    package_min_score = strategy_cfg.get("min_score")
    try:
        package_min_score_f = float(package_min_score) if package_min_score is not None else None
    except (TypeError, ValueError):
        package_min_score_f = None

    min_score_override = body.min_score
    if min_score_override is not None:
        try:
            min_score_override = float(min_score_override)
        except (TypeError, ValueError):
            min_score_override = None

    params_diverged = False
    diverge_reasons: List[str] = []
    if (
        resolved_id is not None
        and effective_id is not None
        and int(resolved_id) != int(effective_id)
    ):
        params_diverged = True
        diverge_reasons.append("strategy_config_id_not_effective")
    if min_score_override is not None and (
        package_min_score_f is None or abs(float(min_score_override) - float(package_min_score_f)) > 1e-9
    ):
        params_diverged = True
        diverge_reasons.append("min_score_override")

    config: Dict[str, Any] = {
        "start_date": body.start_date,
        "end_date": body.end_date,
        "task_name": body.task_name,
        "strategy_config_id": resolved_id,
        "effective_config_id": effective_id,
        "config_name": meta.get("name"),
        "config_version_label": meta.get("version_label"),
        "is_effective_config": bool(meta.get("is_effective")),
        "package_min_score": package_min_score_f,
        "min_score": min_score_override,
        "min_score_override": min_score_override is not None,
        "params_diverged": params_diverged,
        "diverge_reasons": diverge_reasons,
        "target_pct": target_lo,
        "target_pct_max": target_hi,
        "horizon_days": body.horizon_days,
        "use_trace": body.use_trace,
        "exit_mode": (
            em
            if (em := (body.exit_mode or "hit_rate").strip().lower())
            in ("hit_rate", "risk_exit", "structure_exit")
            else "hit_rate"
        ),
        "stock_pool_mode": mode,
        "market": "cn",
    }
    sqm = (body.signal_quality_mode or "standard").strip().lower()
    if sqm not in ("standard", "premium"):
        sqm = "standard"
    config["signal_quality_mode"] = sqm
    if body.compare_hit_rate is None:
        config["compare_hit_rate"] = config["exit_mode"] in ("structure_exit", "risk_exit")
    else:
        config["compare_hit_rate"] = bool(body.compare_hit_rate)
    if body.preset_id:
        config["preset_id"] = str(body.preset_id).strip()
    if body.min_touch_count is not None:
        config["min_touch_count"] = int(body.min_touch_count)
    if body.max_touch_count is not None:
        config["max_touch_count"] = int(body.max_touch_count)
    if body.min_channel_width_pct is not None:
        config["min_channel_width_pct"] = float(body.min_channel_width_pct)
    if body.min_entry_pos_in_channel is not None:
        config["min_entry_pos_in_channel"] = float(body.min_entry_pos_in_channel)
    if body.probe_min_score is not None:
        config["probe_min_score"] = float(body.probe_min_score)
    if body.max_signals_per_day is not None:
        config["max_signals_per_day"] = int(body.max_signals_per_day)
    if body.allowed_signal_types:
        config["allowed_signal_types"] = [
            str(x).strip() for x in body.allowed_signal_types if str(x).strip()
        ]
    if isinstance(body.defense_overrides, dict) and body.defense_overrides:
        config["defense_overrides"] = {
            str(k): v for k, v in body.defense_overrides.items() if v is not None
        }
    if cn_segs:
        config["cn_board_segments"] = list(cn_segs)
        config["cn_board_segment"] = cn_seg

    if mode == "all":
        if cn_segs:
            from backend_api.models import StockBasicInfo

            rows = (
                db.query(StockBasicInfo.code)
                .filter(func.length(StockBasicInfo.code) == 6)
                .all()
            )
            codes = [_normalize_a_code(str(r[0])) for r in rows if r[0]]
            codes = _apply_cn_board_segments(codes, cn_segs)
            if not codes:
                raise HTTPException(status_code=400, detail="所选 A 股板块下无股票")
            config["stock_pool"] = codes
    elif mode == "single":
        code = _normalize_a_code(body.stock_code or "")
        if not code:
            raise HTTPException(status_code=400, detail="单股回测请填写股票代码")
        codes = _apply_cn_board_segments([code], cn_segs)
        if not codes:
            raise HTTPException(status_code=400, detail="股票代码不在所选 A 股板块内")
        config["stock_code"] = code
        config["stock_pool"] = codes
    elif mode == "custom":
        raw = body.stock_pool or []
        codes = [_normalize_a_code(c) for c in raw if str(c).strip()]
        codes = list(dict.fromkeys(codes))
        codes = _apply_cn_board_segments(codes, cn_segs)
        if not codes:
            raise HTTPException(status_code=400, detail="自定义股票列表为空")
        config["stock_pool"] = codes
    elif mode == "watchlist":
        uid = body.watchlist_user_id
        if uid is not None:
            config["watchlist_user_id"] = int(uid)
        codes = _distinct_watchlist_codes(db, user_id=uid)
        codes = _apply_cn_board_segments(codes, cn_segs)
        if not codes:
            raise HTTPException(status_code=400, detail="自选股列表为空")
        config["stock_pool"] = codes
    elif mode == "gms_watchlist":
        codes = _distinct_gms_strategy_stock_codes(db)
        codes = _apply_cn_board_segments(codes, cn_segs)
        if not codes:
            raise HTTPException(status_code=400, detail="GMS观察股(A股)列表为空，请先在 GMS 策略版本页维护观察股")
        config["stock_pool"] = codes
    elif mode == "industry_board":
        raw = _normalize_board_codes(body.industry_board_codes)
        if not raw:
            raise HTTPException(status_code=400, detail="请选择行业板块")
        bcodes, codes = _resolve_industry_codes(db, raw)
        codes = _apply_cn_board_segments(codes, cn_segs)
        if not codes:
            raise HTTPException(status_code=400, detail="行业板块下无成分股")
        config["industry_board_codes"] = bcodes
        config["stock_pool"] = codes
    elif mode == "concept_board":
        raw = _normalize_board_codes(body.concept_board_codes, upper=True)
        if not raw:
            raise HTTPException(status_code=400, detail="请选择概念板块")
        bcodes, codes = _resolve_concept_codes(db, raw)
        codes = _apply_cn_board_segments(codes, cn_segs)
        if not codes:
            raise HTTPException(status_code=400, detail="概念板块下无成分股")
        config["concept_board_codes"] = bcodes
        config["stock_pool"] = codes
    else:
        raise HTTPException(status_code=400, detail=f"不支持的股票池模式: {mode}")

    return _attach_csb_trade_meta(db, config)


@router.get("/system/status")
async def get_system_status(db: Session = Depends(get_db)):
    try:
        from backend_core.strategies.csb import backtest_storage

        running = backtest_storage.count_running_tasks()
        total_reports = backtest_storage.count_completed_reports()
        tasks = backtest_storage.list_tasks(limit=200)
        pending = sum(
            1 for t in tasks if str(t.get("status") or "").lower() in ("pending", "queued")
        )
        failed = sum(1 for t in tasks if str(t.get("status") or "").lower() == "failed")
        health = "ok"
        if failed > 3:
            health = "degraded"
        return {
            "success": True,
            "data": {
                "runningBacktests": running,
                "totalReports": total_reports,
                "pendingBacktests": pending,
                "failedBacktests": failed,
                "systemHealth": health,
            },
        }
    except Exception as e:
        logger.exception("CSB system/status 失败")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/audit-logs")
async def list_csb_audit_logs(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    log_type: Optional[str] = Query(None, description="如 csb_config_update"),
    db: Session = Depends(get_db),
):
    try:
        where = "WHERE log_type LIKE 'csb_%'"
        params: Dict[str, Any] = {"lim": limit, "off": offset}
        if log_type:
            where += " AND log_type = :lt"
            params["lt"] = log_type if log_type.startswith("csb_") else f"csb_{log_type}"
        rows = db.execute(
            text(
                f"""
                SELECT id, log_type, log_message, affected_count, log_status, error_info, log_time
                FROM operation_logs
                {where}
                ORDER BY log_time DESC
                LIMIT :lim OFFSET :off
                """
            ),
            params,
        ).mappings().all()
        items = []
        for r in rows:
            d = dict(r)
            if d.get("log_time") and hasattr(d["log_time"], "isoformat"):
                d["log_time"] = d["log_time"].isoformat()
            items.append(d)
        return {"success": True, "data": {"items": items, "limit": limit, "offset": offset}}
    except Exception as e:
        logger.exception("CSB audit-logs 查询失败")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/strategy-configs")
async def list_strategy_configs(
    active_only: bool = Query(False),
    db: Session = Depends(get_db),
):
    try:
        mgr = CSBConfigManager()
        mgr.ensure_default_row(db)
        return {"success": True, "data": mgr.list_configs(db, active_only=active_only)}
    except Exception as e:
        logger.exception("CSB strategy-configs list 失败")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/strategy-configs/{config_id}")
async def get_strategy_config(config_id: int, db: Session = Depends(get_db)):
    try:
        mgr = CSBConfigManager()
        row = mgr.get_config_row(db, config_id)
        if not row:
            raise HTTPException(status_code=404, detail="策略参数版本不存在")
        data = mgr._serialize_row(row)
        data["config_params"] = mgr.get_config(config_id, db=db)
        return {"success": True, "data": data}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("CSB strategy-config get 失败")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/strategy-configs")
async def create_strategy_config(body: StrategyConfigCreateBody, db: Session = Depends(get_db)):
    try:
        mgr = CSBConfigManager()
        mgr.ensure_default_row(db)
        new_id = mgr.create_config(
            db,
            name=body.name,
            config_params=body.config_params,
            description=body.description or "",
            is_active=body.is_active,
            is_default=body.is_default,
            precompute_enabled=body.precompute_enabled,
        )
        row = mgr.get_config_row(db, new_id)
        data = mgr._serialize_row(row)
        data["config_params"] = mgr.get_config(new_id, db=db)
        write_csb_audit(
            db,
            "csb_config_create",
            {"config_id": new_id, "name": body.name, "action": "create"},
        )
        return {"success": True, "data": data}
    except Exception as e:
        logger.exception("CSB strategy-config create 失败")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/strategy-configs/{config_id}")
@router.post("/strategy-configs/{config_id}/update")
async def update_strategy_config(
    config_id: int,
    body: StrategyConfigUpdateBody,
    db: Session = Depends(get_db),
):
    try:
        mgr = CSBConfigManager()
        if not mgr.get_config_row(db, config_id):
            raise HTTPException(status_code=404, detail="策略参数版本不存在")
        ok = mgr.update_config(
            db,
            config_id,
            name=body.name,
            description=body.description,
            config_params=body.config_params,
            is_active=body.is_active,
            is_default=body.is_default,
            precompute_enabled=body.precompute_enabled,
        )
        if not ok:
            raise HTTPException(status_code=400, detail="更新失败")
        row = mgr.get_config_row(db, config_id)
        data = mgr._serialize_row(row)
        data["config_params"] = mgr.get_config(config_id, db=db)
        write_csb_audit(
            db,
            "csb_config_update",
            {"config_id": config_id, "name": data.get("name"), "action": "update"},
        )
        return {
            "success": True,
            "data": data,
            "need_recompute": True,
            "message": "参数已保存；旧 trace 按 config_id 保留，建议对该版本重跑信号预计算或个股强制重算",
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("CSB strategy-config update 失败")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/default-params")
async def get_default_params():
    mgr = CSBConfigManager()
    return {"success": True, "data": mgr.get_default_config()}


@router.get("/watchlist-users")
async def list_watchlist_users(db: Session = Depends(get_db)):
    from backend_api.models import User, Watchlist

    try:
        rows = (
            db.query(
                User.id.label("user_id"),
                User.username.label("username"),
                func.count(Watchlist.id).label("watchlist_count"),
            )
            .join(Watchlist, Watchlist.user_id == User.id)
            .group_by(User.id, User.username)
            .having(func.count(Watchlist.id) > 0)
            .order_by(func.count(Watchlist.id).desc())
            .all()
        )
        data = [
            {
                "user_id": int(r.user_id),
                "username": r.username,
                "watchlist_count": int(r.watchlist_count or 0),
            }
            for r in rows
        ]
        return {"success": True, "data": data}
    except Exception as e:
        logger.exception("CSB watchlist-users 失败")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/screen-preview")
async def screen_preview(
    limit: int = Query(50, ge=1, le=500),
    date: Optional[str] = Query(None),
    config_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
):
    try:
        from backend_core.strategies.csb.frontend_interface import CSBFrontendInterface

        return CSBFrontendInterface.screen(
            db,
            scope="all",
            limit=limit,
            screening_date=date,
            config_id=config_id,
        )
    except Exception as e:
        logger.exception("CSB screen-preview 失败")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/precompute/run")
async def run_precompute(
    date: Optional[str] = Query(None, description="交易日 YYYY-MM-DD，空则取行情最新日"),
    config_id: Optional[int] = Query(None, description="参数版本；空则对所有预计算启用版本"),
    limit: Optional[int] = Query(None, ge=1, description="候选股上限（调试用）"),
):
    trade_date = (date or "").strip()[:10] or None

    def _job():
        from backend_core.strategies.csb.scheduled_precompute import (
            list_precompute_config_ids,
            run_csb_precompute_for_config,
        )
        from backend_api.database import SessionLocal

        if config_id is not None:
            run_csb_precompute_for_config(
                int(config_id),
                trade_date=trade_date,
                limit=limit,
            )
        else:
            db = SessionLocal()
            try:
                ids = list_precompute_config_ids(db)
            finally:
                db.close()
            for cid in ids:
                run_csb_precompute_for_config(cid, trade_date=trade_date, limit=limit)

    threading.Thread(target=_job, daemon=True, name="csb-precompute-manual").start()
    return {
        "success": True,
        "message": "预计算任务已启动",
        "date": trade_date,
        "config_id": config_id,
        "limit": limit,
    }


@router.get("/signals")
async def list_admin_signals(
    trade_date: Optional[str] = Query(None, description="交易日 YYYY-MM-DD，空则取行情最新日"),
    config_id: Optional[int] = Query(None, description="参数版本；空则默认/预计算版本"),
    code: Optional[str] = Query(None, description="可选股票代码"),
    limit: int = Query(50, ge=1, le=2000),
    offset: int = Query(0, ge=0),
    apply_selection_min_score: bool = Query(
        False, description="为 true 时按参数版本选股 min_score 过滤（默认关，仍显示入库全量）"
    ),
    min_score: Optional[float] = Query(
        None, description="可选显式得分门槛；若同时打开 apply_selection_min_score，以本参数为准"
    ),
    db: Session = Depends(get_db),
):
    """管理端只读：按日查询预计算入场信号（与日终口径一致，不改写入）。"""
    date_s = (trade_date or "").strip()[:10] or None
    if not date_s:
        from backend_core.strategies.csb.scheduled_precompute import resolve_csb_trade_date

        date_s = resolve_csb_trade_date(db)
    cid = _resolve_signals_config_id(db, config_id)
    from backend_core.strategies.csb.trace_store import list_admin_entry_signals

    selection_min: Optional[float] = None
    filter_min: Optional[float] = None
    if min_score is not None:
        try:
            filter_min = float(min_score)
        except (TypeError, ValueError):
            filter_min = None
    if apply_selection_min_score or filter_min is not None:
        try:
            cfg = CSBConfigManager().get_config(cid, db=db) or {}
            raw_sel = cfg.get("min_score")
            selection_min = float(raw_sel) if raw_sel is not None else None
        except (TypeError, ValueError):
            selection_min = None
        if filter_min is None and apply_selection_min_score:
            filter_min = selection_min

    return list_admin_entry_signals(
        db,
        trade_date=date_s,
        config_id=cid,
        code=code,
        limit=limit,
        offset=offset,
        min_score=filter_min,
        selection_min_score=selection_min,
    )


@router.get("/trace/stats")
async def get_trace_stats(
    config_id: int = Query(..., ge=1, description="参数版本 ID"),
    db: Session = Depends(get_db),
):
    from backend_api.models import CSBSignalTrace
    from backend_core.strategies.csb.config import CSB_TRACE_SCANNED_MARKER

    cid = _resolve_strategy_config_id(db, config_id)
    total = (
        db.query(CSBSignalTrace)
        .filter(
            CSBSignalTrace.config_id == cid,
            CSBSignalTrace.code != CSB_TRACE_SCANNED_MARKER,
        )
        .count()
    )
    return {
        "success": True,
        "data": {
            "config_id": cid,
            "total_rows": total,
        },
    }


@router.post("/trace/purge")
async def purge_trace(body: TracePurgeBody, db: Session = Depends(get_db)):
    from backend_core.strategies.csb.trace_store import delete_trace_for_config

    cid = _resolve_strategy_config_id(db, body.config_id)
    deleted = delete_trace_for_config(db, config_id=cid)
    write_csb_audit(
        db,
        "csb_trace_purge",
        {"config_id": cid, "deleted_rows": deleted},
        affected_count=deleted,
    )
    return {
        "success": True,
        "config_id": cid,
        "deleted_rows": deleted,
        "message": f"已清空参数版本 {cid} 的 trace（{deleted} 行）",
    }


@router.get("/trace/refresh-range/status")
async def get_trace_refresh_range_status(
    config_id: Optional[int] = Query(None, ge=1, description="参数版本；空则最近一次"),
):
    """查询「强制刷新区间预计算」进度（进程内状态，与后台线程同源）。"""
    from backend_core.strategies.csb.scheduled_precompute import get_csb_trace_refresh_status

    return {"success": True, "data": get_csb_trace_refresh_status(config_id)}


@router.post("/trace/refresh-range")
async def refresh_trace_range(body: TraceRefreshRangeBody, db: Session = Depends(get_db)):
    start_s = str(body.start_date)[:10]
    end_s = str(body.end_date)[:10]
    if start_s > end_s:
        raise HTTPException(status_code=400, detail="start_date 不能晚于 end_date")

    cid = _resolve_strategy_config_id(db, body.config_id)
    purge_first = bool(body.purge_first)

    from backend_core.strategies.csb.scheduled_precompute import begin_csb_trace_refresh_status

    status, already_running = begin_csb_trace_refresh_status(
        cid,
        start_date=start_s,
        end_date=end_s,
        purge_first=purge_first,
    )
    if already_running:
        return {
            "success": True,
            "message": "该参数版本的区间刷新仍在运行，请查看进度",
            "config_id": cid,
            "start_date": status.get("start_date") or start_s,
            "end_date": status.get("end_date") or end_s,
            "purge_first": bool(status.get("purge_first", purge_first)),
            "already_running": True,
            "status": status,
        }

    def _job():
        from backend_api.database import SessionLocal
        from backend_core.strategies.csb.scheduled_precompute import run_csb_trace_refresh_range

        result = run_csb_trace_refresh_range(
            cid,
            start_date=start_s,
            end_date=end_s,
            purge_first=purge_first,
        )
        audit_db = SessionLocal()
        try:
            purged = int(result.get("purged_rows") or 0)
            written = int(result.get("precompute_hits") or 0)
            days = int(result.get("precomputed_days") or 0)
            payload = {
                "phase": "completed" if result.get("success") else "failed",
                "config_id": cid,
                "start_date": start_s,
                "end_date": end_s,
                "purge_first": purge_first,
                "purged_rows": purged,
                "precomputed_days": days,
                "precompute_hits": written,
                "range_days": result.get("range_days"),
                "elapsed_sec": result.get("elapsed_sec"),
            }
            if result.get("error"):
                payload["error"] = str(result.get("error"))
            write_csb_audit(
                audit_db,
                "csb_trace_refresh_range_done",
                payload,
                affected_count=purged + written,
                log_status="success" if result.get("success") else "failed",
                error_info=str(result.get("error") or "") or None,
            )
        except Exception as e:
            logger.warning("CSB 区间刷新完成审计写入失败: %s", e)
        finally:
            try:
                audit_db.close()
            except Exception:
                pass

    threading.Thread(
        target=_job,
        daemon=True,
        name=f"csb-trace-refresh-{cid}",
    ).start()
    # 启动审计：影响数恒为 0（尚未删/写）；真正影响数见完成后的 csb_trace_refresh_range_done
    write_csb_audit(
        db,
        "csb_trace_refresh_range",
        {
            "phase": "started",
            "config_id": cid,
            "start_date": start_s,
            "end_date": end_s,
            "purge_first": purge_first,
        },
        affected_count=0,
    )
    return {
        "success": True,
        "message": "区间 trace 强制刷新已在后台启动",
        "config_id": cid,
        "start_date": start_s,
        "end_date": end_s,
        "purge_first": bool(body.purge_first),
        "already_running": False,
        "status": status,
    }


@router.get("/backtest-presets")
async def list_csb_backtest_presets():
    from backend_core.strategies.csb.backtest_presets import list_backtest_presets

    return {"success": True, "data": list_backtest_presets()}


@router.post("/backtests")
async def create_backtest(body: BacktestCreateBody, db: Session = Depends(get_db)):
    try:
        from backend_core.strategies.csb import backtest_storage, backtest_worker

        config = _build_backtest_config(db, body)
        task_id = backtest_storage.create_task(config, name=body.task_name)
        backtest_worker.start_backtest_task(task_id)
        write_csb_audit(
            db,
            "csb_backtest_create",
            {
                "task_id": task_id,
                "task_name": body.task_name,
                "stock_pool_mode": body.stock_pool_mode or "all",
                "stock_code": body.stock_code,
                "start_date": body.start_date,
                "end_date": body.end_date,
            },
        )
        return {"success": True, "task_id": task_id, "data": backtest_storage.get_task(task_id)}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("创建 CSB 回测失败")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/backtests")
async def list_backtests(
    limit: int = Query(50, ge=1, le=200),
    status: Optional[str] = Query(None),
):
    from backend_core.strategies.csb import backtest_storage

    return {"success": True, "data": backtest_storage.list_tasks(limit=limit, status=status)}


@router.get("/backtests/{task_id}")
async def get_backtest(task_id: str, db: Session = Depends(get_db)):
    from backend_core.strategies.csb import backtest_storage

    row = backtest_storage.get_task(task_id)
    if not row:
        raise HTTPException(status_code=404, detail="任务不存在")
    cfg = row.get("config") if isinstance(row.get("config"), dict) else {}
    summary = row.get("summary") if isinstance(row.get("summary"), dict) else {}
    if not cfg.get("trade_logic") or not cfg.get("risk_params"):
        try:
            patched = _attach_csb_trade_meta(db, dict(cfg))
            cfg = {**cfg, "trade_logic": patched.get("trade_logic"), "risk_params": patched.get("risk_params")}
            row = {**row, "config": cfg}
        except Exception:
            logger.exception("CSB 回测详情补齐交易逻辑失败 task=%s", task_id)
    if summary and (not summary.get("trade_logic") or not summary.get("risk_params")):
        row = {
            **row,
            "summary": {
                **summary,
                "trade_logic": summary.get("trade_logic") or cfg.get("trade_logic"),
                "risk_params": summary.get("risk_params") or cfg.get("risk_params"),
            },
        }
    return {"success": True, "data": row}


@router.get("/backtests/{task_id}/logs")
async def get_backtest_logs(task_id: str):
    from backend_core.strategies.csb import backtest_storage

    if not backtest_storage.get_task(task_id):
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"success": True, "data": {"logs": backtest_storage.get_task_logs(task_id)}}


@router.post("/backtests/{task_id}/cancel")
async def cancel_backtest(task_id: str):
    from backend_core.strategies.csb import backtest_storage, backtest_worker

    backtest_worker.request_cancel(task_id)
    ok = backtest_storage.cancel_task(task_id)
    return {"success": ok}


@router.post("/backtests/{task_id}/pause")
async def pause_backtest(task_id: str):
    from backend_core.strategies.csb import backtest_storage, backtest_worker

    backtest_worker.request_pause(task_id)
    ok = backtest_storage.pause_task(task_id)
    if not ok:
        backtest_worker.request_resume(task_id)
    return {"success": ok}


@router.post("/backtests/{task_id}/resume")
async def resume_backtest(task_id: str):
    from backend_core.strategies.csb import backtest_storage, backtest_worker

    row = backtest_storage.get_task(task_id)
    if not row:
        raise HTTPException(status_code=404, detail="任务不存在")
    if row.get("status") != "paused":
        return {"success": False, "message": "仅暂停中的任务可恢复"}

    # 同进程：唤醒阻塞中的 worker；进程重启后：从检查点重新拉起线程
    if backtest_worker.is_task_alive(task_id):
        backtest_worker.request_resume(task_id)
        ok = backtest_storage.resume_task(task_id)
        return {"success": ok, "mode": "in_process"}

    if not backtest_storage.prepare_checkpoint_resume(task_id):
        return {"success": False, "message": "无法从检查点续跑"}
    backtest_worker.request_resume(task_id)
    backtest_worker.start_backtest_task(task_id)
    return {"success": True, "mode": "checkpoint"}


@router.post("/backtests/{task_id}/rerun")
async def rerun_backtest(task_id: str):
    from backend_core.strategies.csb import backtest_storage, backtest_worker

    row = backtest_storage.get_task(task_id)
    if not row:
        raise HTTPException(status_code=404, detail="任务不存在")
    if row.get("status") in ("pending", "running", "paused"):
        raise HTTPException(status_code=400, detail="任务仍在运行中")
    if not backtest_storage.reset_task_for_rerun(task_id):
        raise HTTPException(status_code=400, detail="无法重新执行")
    backtest_worker.start_backtest_task(task_id)
    return {"success": True, "data": backtest_storage.get_task(task_id)}


@router.post("/backtests/{task_id}/delete")
async def delete_backtest(task_id: str):
    from backend_core.strategies.csb import backtest_storage

    return {"success": backtest_storage.delete_task(task_id)}


@router.post("/backtests/batch-delete")
async def batch_delete_backtests(body: BatchDeleteBody):
    from backend_core.strategies.csb import backtest_storage

    n = backtest_storage.batch_delete_tasks(body.task_ids or [])
    return {"success": True, "deleted": n}


@router.get("/backtests/{task_id}/export-pdf")
async def export_backtest_pdf(task_id: str, db: Session = Depends(get_db)):
    from urllib.parse import quote

    from backend_core.strategies.csb import backtest_storage
    from backend_core.strategies.csb.backtest_pdf import render_csb_backtest_pdf

    row = backtest_storage.get_task(task_id)
    if not row:
        raise HTTPException(status_code=404, detail="任务不存在")

    cfg = row.get("config") if isinstance(row.get("config"), dict) else {}
    summary = row.get("summary") if isinstance(row.get("summary"), dict) else {}
    if not cfg.get("trade_logic") or not cfg.get("risk_params"):
        try:
            patched = _attach_csb_trade_meta(db, dict(cfg))
            cfg = {
                **cfg,
                "trade_logic": patched.get("trade_logic"),
                "risk_params": patched.get("risk_params"),
            }
            row = {**row, "config": cfg}
        except Exception:
            logger.exception("CSB PDF 导出补齐交易逻辑失败 task=%s", task_id)
    if summary and (not summary.get("trade_logic") or not summary.get("risk_params")):
        row = {
            **row,
            "summary": {
                **summary,
                "trade_logic": summary.get("trade_logic") or cfg.get("trade_logic"),
                "risk_params": summary.get("risk_params") or cfg.get("risk_params"),
            },
        }

    try:
        pdf_bytes = render_csb_backtest_pdf(row)
        if not pdf_bytes:
            raise RuntimeError("xhtml2pdf 未安装，无法导出 PDF")
    except RuntimeError as e:
        msg = str(e)
        if "xhtml2pdf" in msg and "未安装" in msg:
            raise HTTPException(status_code=501, detail=msg) from e
        raise HTTPException(status_code=500, detail=msg) from e
    except Exception as e:
        logger.exception("CSB 回测 PDF 导出失败 task=%s", task_id)
        raise HTTPException(status_code=500, detail=f"导出PDF失败: {e}") from e

    short = (task_id or "")[:8] or "unknown"
    ascii_filename = f"csb_backtest_{short}.pdf"
    utf8_filename = quote(f"CSB回测详情_{short}.pdf")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{ascii_filename}"; '
                f"filename*=UTF-8''{utf8_filename}"
            )
        },
    )


@router.get("/backtests/{task_id}/export")
async def export_backtest(task_id: str):
    from backend_core.strategies.csb import backtest_storage

    raw = backtest_storage.get_details_csv(task_id)
    if not raw:
        raise HTTPException(status_code=404, detail="无明细可导出")
    return Response(
        content=raw,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="csb_backtest_{task_id[:8]}.csv"'},
    )


@router.get("/backtests/{task_id}/export-xlsx")
async def export_backtest_xlsx(task_id: str):
    from backend_core.strategies.csb import backtest_storage

    raw = backtest_storage.get_details_xlsx(task_id)
    if not raw:
        raise HTTPException(status_code=404, detail="无明细可导出")
    return Response(
        content=raw,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="csb_backtest_{task_id[:8]}.xlsx"'},
    )


@router.get("/reports")
async def list_reports(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    from backend_core.strategies.csb import backtest_storage

    return {"success": True, "data": {"reports": backtest_storage.list_reports(limit=limit, offset=offset)}}


@router.get("/reports/{report_id}")
async def get_report(report_id: str):
    from backend_core.strategies.csb import backtest_storage

    row = backtest_storage.get_report(report_id)
    if not row:
        raise HTTPException(status_code=404, detail="报告不存在")
    return {"success": True, "data": row}


@router.post("/reports/{report_id}/delete")
async def delete_report(report_id: str):
    from backend_core.strategies.csb import backtest_storage

    return {"success": backtest_storage.delete_task(report_id)}


@router.get("/reports/{report_id}/download")
async def download_report(report_id: str):
    from backend_core.strategies.csb import backtest_storage

    raw = backtest_storage.get_details_csv(report_id)
    if not raw:
        raise HTTPException(status_code=404, detail="无明细可下载")
    return Response(
        content=raw,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="csb_report_{report_id[:8]}.csv"'},
    )


@router.get("/reports/{report_id}/download-xlsx")
async def download_report_xlsx(report_id: str):
    from backend_core.strategies.csb import backtest_storage

    raw = backtest_storage.get_details_xlsx(report_id)
    if not raw:
        raise HTTPException(status_code=404, detail="无明细可下载")
    return Response(
        content=raw,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="csb_report_{report_id[:8]}.xlsx"'},
    )
