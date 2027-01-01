"""
选股策略API路由
提供创业板中线选股策略接口
"""

from fastapi import APIRouter, Depends, Query, HTTPException, status, Body
from fastapi.responses import JSONResponse
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session
from datetime import datetime
import logging
import asyncio
import math
import os
from typing import Optional, Dict, Any, List, Tuple, Union

# PVFRS 选股为 CPU 密集型，允许较长超时（秒）；Nginx 的 proxy_read_timeout 需 >= 此值
PVFRS_SCREENING_TIMEOUT = 300
# GMS 选股计算量大（全 A 约 6000+ 只），默认 600 秒；生产若仍出现 502，多为网关超时小于此值。
# 环境变量 GMS_SCREENING_TIMEOUT（秒）可覆盖；部署时请同步调大 Nginx location 的 proxy_read_timeout / send_timeout。
def _int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)).strip())
    except (TypeError, ValueError):
        return default


def _qflag(v: Optional[Union[str, int, bool]], default: bool = True) -> bool:
    """查询开关：兼容 1/0、true/false、yes/no。"""
    if v is None:
        return default
    if isinstance(v, bool):
        return v
    if isinstance(v, int):
        return v != 0
    s = str(v).strip().lower()
    if s in ("1", "true", "yes", "on", "y"):
        return True
    if s in ("0", "false", "no", "off", "n"):
        return False
    return default


GMS_SCREENING_TIMEOUT = max(60, _int_env("GMS_SCREENING_TIMEOUT", 600))
VSB_SCREENING_TIMEOUT = max(60, _int_env("VSB_SCREENING_TIMEOUT", 600))
URT_SCREENING_TIMEOUT = max(60, _int_env("URT_SCREENING_TIMEOUT", 600))
RPE_SCREENING_TIMEOUT = max(60, _int_env("RPE_SCREENING_TIMEOUT", 600))

from backend_api.services.gms_selection_snapshot import (
    build_param_hash,
    build_scope_key,
    enrich_trace_meta,
    load_snapshot,
    save_snapshot,
)
from backend_api.services.gms_job_tracker import note_screening_request, record_job_run

from jose import jwt, JWTError

from backend_api.auth import SECRET_KEY, ALGORITHM, AuthUserOrAdmin, get_current_admin, get_current_user_or_admin
from backend_api.permissions import require_admin_or_permission
from backend_api.models import Watchlist, TokenData

from backend_api.database import get_db, SessionLocal
from backend_api.models import MeanFrequencyResonanceIndicators
# 选股策略实现（pandas/numpy 重）改为各接口内按需导入，缩短启动时间

logger = logging.getLogger(__name__)
logger.info(
    "选股接口超时: PVFRS_SCREENING_TIMEOUT=%ss, GMS_SCREENING_TIMEOUT=%ss, "
    "VSB_SCREENING_TIMEOUT=%ss, URT_SCREENING_TIMEOUT=%ss, RPE_SCREENING_TIMEOUT=%ss"
    "（全A股请保证网关超时≥此值）",
    PVFRS_SCREENING_TIMEOUT,
    GMS_SCREENING_TIMEOUT,
    VSB_SCREENING_TIMEOUT,
    URT_SCREENING_TIMEOUT,
    RPE_SCREENING_TIMEOUT,
)

router = APIRouter(
    prefix="/api/screening",
    tags=["screening"],
    dependencies=[Depends(require_admin_or_permission("channel.screening"))],
)


def _fill_gms_indicator_fallback(db: Session, code: str, target_date: str, market_type: str) -> Optional[Dict[str, Any]]:
    """
    兜底：当 GMS 引擎输出的关键指标字段缺失/为空时，从指标表补齐。
    取 date<=target_date 的最近一条。
    """
    try:
        from sqlalchemy import desc
        row = (
            db.query(MeanFrequencyResonanceIndicators)
            .filter(
                MeanFrequencyResonanceIndicators.code == code,
                MeanFrequencyResonanceIndicators.market_type == market_type,
                MeanFrequencyResonanceIndicators.date <= str(target_date).strip()[:10],
            )
            .order_by(desc(MeanFrequencyResonanceIndicators.date))
            .first()
        )
        if not row:
            return None
        # 映射到前端需要的字段名（与 screening.js 的列一致）
        delta = getattr(row, "macro_displacement_delta", None)
        d = getattr(row, "ma20_d", None)
        rising_days = getattr(row, "rising_days_z", None)
        falling_days = getattr(row, "falling_days_f", None)
        ratio_d20 = getattr(row, "ratio_d20", None)
        ratio_d1 = getattr(row, "ratio_d1", None)
        instant_deviation = getattr(row, "instant_deviation", None)
        ratio_d = getattr(row, "bias", None)  # Δ20/d
        avg_volume_20d = getattr(row, "mavol20_m", None)  # m
        current_volume = None
        eff_m20_m = getattr(row, "efficiency_m20_minus_m", None)
        try:
            if avg_volume_20d is not None:
                current_volume = float(avg_volume_20d) + float(eff_m20_m or 0)  # m20
        except Exception:
            current_volume = None
        # F/Z
        fz_ratio = None
        try:
            if rising_days and float(rising_days) != 0:
                fz_ratio = float(falling_days or 0) / float(rising_days)
        except Exception:
            fz_ratio = None
        ratio_relative = None
        try:
            if delta is not None and d not in (None, 0):
                ratio_relative = float(delta) / float(d)
        except Exception:
            ratio_relative = None
        return {
            "delta": delta,
            "d_ma20": d,
            "rising_days": rising_days,
            "falling_days": falling_days,
            "ratio_d20": ratio_d20,
            "ratio_d1": ratio_d1,
            "ratio_d": ratio_d,
            "fz_ratio": fz_ratio,
            "ratio_relative": ratio_relative,
            "instant_deviation": instant_deviation,
            "avg_volume_20d": avg_volume_20d,
            "current_volume": current_volume,
        }
    except Exception:
        logger.debug("GMS 指标兜底补全失败 code=%s", code, exc_info=True)
        return None


def _resolve_gms_stock_name(db: Session, code: str, market_type_hint: Optional[str] = None) -> str:
    """
    GMS 列表展示用证券简称：与引擎 market 划分一致——A 股走 stock_basic_info，
    港股走 stock_basic_info_hk，沪深 ETF（如 159xxx/510xxx）走 fund_basic_info。
    """
    code = str(code).strip()
    if not code:
        return "股票"
    names = _batch_resolve_gms_stock_names(db, [(code, market_type_hint)])
    return names.get(code) or f"股票{code}"


def _batch_resolve_gms_stock_names(
    db: Session,
    pairs: List[tuple],
) -> Dict[str, str]:
    """
    批量解析证券简称，避免选股列表 N+1。
    pairs: [(code, market_type_hint), ...]
    """
    from backend_api.models import StockBasicInfo, StockBasicInfoHK, FundBasicInfo

    out: Dict[str, str] = {}
    if not pairs:
        return out

    cn_codes: List[str] = []
    hk_codes: List[str] = []
    etf_codes: List[str] = []
    all_codes: List[str] = []
    for code, mt_hint in pairs:
        c = str(code or "").strip()
        if not c:
            continue
        all_codes.append(c)
        mt = (mt_hint or "").strip().upper()
        if mt == "HK" or (len(c) == 5 and c.isdigit()):
            hk_codes.append(c)
        elif mt == "ETF" or (len(c) >= 6 and c.isdigit() and c[0] in "518"):
            etf_codes.append(c)
        else:
            cn_codes.append(c)
            # 6 位数字也可能是 ETF，一并查基金表
            if len(c) >= 6 and c.isdigit():
                etf_codes.append(c)

    cn_codes = list(dict.fromkeys(cn_codes))
    hk_codes = list(dict.fromkeys(hk_codes))
    etf_codes = list(dict.fromkeys(etf_codes))

    if cn_codes:
        for row in db.query(StockBasicInfo.code, StockBasicInfo.name).filter(
            StockBasicInfo.code.in_(cn_codes)
        ):
            if row.name:
                out[str(row.code).strip()] = row.name
    if hk_codes:
        for row in db.query(StockBasicInfoHK.code, StockBasicInfoHK.name).filter(
            StockBasicInfoHK.code.in_(hk_codes)
        ):
            if row.name and str(row.code).strip() not in out:
                out[str(row.code).strip()] = row.name
    if etf_codes:
        for row in db.query(FundBasicInfo.code, FundBasicInfo.name).filter(
            FundBasicInfo.code.in_(etf_codes)
        ):
            if row.name and str(row.code).strip() not in out:
                out[str(row.code).strip()] = row.name

    for c in all_codes:
        if c not in out:
            out[c] = f"股票{c}"
    return out


def _enrich_rpe_rows_with_stock_names(
    db: Session,
    rows: List[Any],
    fallback_name_map: Optional[Dict[str, str]] = None,
) -> None:
    """
    补全 RPE 选股结果证券简称。
    引擎名称多来自板块成分表 stock_name，常为空；此处优先已有 name/stock_name，
    其次 fallback（如自选股表），再批量查 stock_basic_info（与 GMS 一致）。
    """
    if not rows:
        return
    fb_map = fallback_name_map or {}
    need_pairs: List[tuple] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        code = str(r.get("code") or r.get("symbol") or "").strip()
        if not code:
            continue
        current = str(r.get("name") or r.get("stock_name") or "").strip()
        if current and not current.startswith("股票"):
            r["name"] = current
            r["stock_name"] = current
            continue
        fb = str(fb_map.get(code) or "").strip()
        if fb:
            r["name"] = fb
            r["stock_name"] = fb
            continue
        need_pairs.append((code, r.get("market_type") or "CN"))
    if not need_pairs:
        return
    name_map = _batch_resolve_gms_stock_names(db, need_pairs)
    for r in rows:
        if not isinstance(r, dict):
            continue
        code = str(r.get("code") or r.get("symbol") or "").strip()
        current = str(r.get("name") or r.get("stock_name") or "").strip()
        if current and not current.startswith("股票"):
            continue
        filled = name_map.get(code)
        if filled:
            r["name"] = filled
            r["stock_name"] = filled


def _enrich_rpe_rows_with_sector_names(
    db: Session,
    rows: List[Any],
    *,
    board_code_source: Optional[str] = None,
    prefer_ths_industry: bool = True,
) -> None:
    """
    补全/校正 RPE 列表「板块」列展示口径：
    1. prefer_ths_industry 时优先同花顺行业成分映射（与 GMS 所属行业一致）
    2. 否则保留建簇可读板块名（行业/概念选板范围与选板一致）
    3. 仍无映射时回退 stock_basic_info.industry，并标注「（基础信息）」
    4. 再无则显示「--」
    """
    if not rows:
        return
    try:
        from backend_api.utils.board_code_source import DEFAULT_BOARD_CODE_SOURCE
        from backend_api.utils.industry_board_query import (
            batch_industry_board_names_by_stock_codes,
        )
    except Exception:
        return

    src = board_code_source or DEFAULT_BOARD_CODE_SOURCE
    codes: List[str] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        code = _normalize_stock_code_for_gms_pool(
            str(r.get("code") or r.get("symbol") or "").strip()
        )
        if code and code.isdigit() and len(code) == 6:
            codes.append(code)
    codes = list(dict.fromkeys(codes))
    if not codes:
        return

    ths_map = batch_industry_board_names_by_stock_codes(
        db, codes, board_code_source=src
    ) or {}

    need_basic: List[str] = []
    for code in codes:
        ths = str(ths_map.get(code) or "").strip()
        if ths:
            continue
        need_basic.append(code)

    basic_map: Dict[str, str] = {}
    if need_basic:
        try:
            from backend_api.models import StockBasicInfo

            for row in (
                db.query(StockBasicInfo.code, StockBasicInfo.industry)
                .filter(StockBasicInfo.code.in_(need_basic))
                .all()
            ):
                ind = str(row.industry or "").strip()
                if ind and ind not in ("-", "--", "None", "null"):
                    basic_map[str(row.code).strip()] = ind
        except Exception:
            basic_map = {}

    for r in rows:
        if not isinstance(r, dict):
            continue
        code = _normalize_stock_code_for_gms_pool(
            str(r.get("code") or r.get("symbol") or "").strip()
        )
        sector_id = str(r.get("sector_id") or "").strip()
        current = str(r.get("sector_name") or "").strip()
        ths = str(ths_map.get(code) or "").strip()
        ths_display = (ths.split(",")[0].strip() if ths else "") or ths

        # 显式选板（行业/概念范围）：保留建簇名，仅在空/纯代码时回填
        if not prefer_ths_industry:
            if current and current not in ("-", "--") and current != sector_id:
                r["sector_name"] = current
                r.setdefault("sector_name_source", "cluster")
                continue
            if ths_display:
                r["sector_name"] = ths_display
                r["sector_name_source"] = "tonghuashun"
                continue
        else:
            # 自选/单股/全市场：所属板块展示优先同花顺行业
            if ths_display:
                r["sector_name"] = ths_display
                r["sector_name_source"] = "tonghuashun"
                continue
            if current and current not in ("-", "--") and current != sector_id:
                r["sector_name"] = current
                r.setdefault("sector_name_source", "cluster")
                continue

        basic = str(basic_map.get(code) or "").strip()
        if basic:
            r["sector_name"] = f"{basic}（基础信息）"
            r["sector_name_source"] = "stock_basic_info"
            continue
        r["sector_name"] = "--"
        r["sector_name_source"] = "none"


def _fallback_gms_indicator_market_type(symbol: str, scope: str, cn_codes: set) -> str:
    """与 strategy_engine 一致：用于指标表兜底查询的 market_type（CN / ETF / HK）。"""
    s = str(symbol or "").strip()
    if scope == "etf":
        return "ETF"
    if s in cn_codes:
        return "CN"
    if len(s) >= 6 and s.isdigit():
        from backend_api.utils.cn_listed_board_filter import is_cn_listed_equity_code

        if is_cn_listed_equity_code(s):
            return "CN"
        if s[0] in "518":
            return "ETF"
        return "HK"
    if len(s) == 5 and s.isdigit():
        return "HK"
    return "CN"


def _gms_strategy_config_meta(config_mgr, config_id: int, config: dict) -> dict:
    """当前 GMS 策略参数版本摘要（供前端得分明细展示）。"""
    row = config_mgr.get_config_row(int(config_id)) if config_id else None
    mechanism = (config.get("scoring") or {}).get("mechanism") or "tiered_dual_max"
    label = mechanism
    try:
        from backend_core.strategies.gms.scoring import get_mechanism_meta

        label = get_mechanism_meta(mechanism).get("label") or mechanism
    except Exception:
        pass
    return {
        "config_id": int(config_id),
        "config_name": (row.name if row else "") or "",
        "scoring_mechanism": mechanism,
        "scoring_mechanism_label": label,
        "strategy_config_id": int(config_id),
        "strategy_config_name": (row.name if row else "") or "",
    }


def _inject_gms_score_detail_meta(sd: Optional[dict], meta: dict) -> dict:
    if not isinstance(sd, dict):
        sd = {}
    for k in (
        "strategy_config_id",
        "strategy_config_name",
        "scoring_mechanism",
        "scoring_mechanism_label",
    ):
        if meta.get(k) is not None and sd.get(k) in (None, ""):
            sd[k] = meta[k]
    return sd


def _fill_gms_score_fallback(db: Session, code: str, target_date: str, market_type: str, config: dict) -> Optional[Dict[str, Any]]:
    """
    兜底：当 score_detail 为空或得分字段缺失时，使用指标表 + 当前配置重新计算得分明细。
    """
    try:
        from sqlalchemy import desc
        from backend_core.strategies.gms.indicators_calculator import GMSIndicatorsCalculator
        from backend_core.strategies.gms.signal_detector import GMSSignalDetector
        from backend_core.strategies.gms.data_loader import GMSDataLoader
        from backend_core.strategies.gms.scoring._helpers import resolve_mechanism_id

        date_str = str(target_date).strip()[:10]
        row = (
            db.query(MeanFrequencyResonanceIndicators)
            .filter(
                MeanFrequencyResonanceIndicators.code == code,
                MeanFrequencyResonanceIndicators.market_type == market_type,
                MeanFrequencyResonanceIndicators.date <= date_str,
            )
            .order_by(desc(MeanFrequencyResonanceIndicators.date))
            .first()
        )
        if not row:
            return None

        # 构造 calculator 需要的 row dict（对齐 GMSDataLoader 输出字段名）
        delta = getattr(row, "macro_displacement_delta", None)
        d = getattr(row, "ma20_d", None)
        mavol20_m = getattr(row, "mavol20_m", None)
        eff_m20_m = getattr(row, "efficiency_m20_minus_m", None)
        current_volume = (float(mavol20_m or 0) + float(eff_m20_m or 0)) if mavol20_m is not None else 0.0
        volume_ratio = (current_volume / float(mavol20_m)) if mavol20_m not in (None, 0) else None

        calc_row = {
            "code": code,
            "date": str(getattr(row, "date", date_str))[:10],
            "market_type": market_type,
            "macro_displacement_delta": delta,
            "ma20_d": d,
            "ratio_d20": getattr(row, "ratio_d20", None),
            "ratio_d1": getattr(row, "ratio_d1", None),
            "instant_deviation": getattr(row, "instant_deviation", None),
            "rising_days_z": getattr(row, "rising_days_z", 0),
            "falling_days_f": getattr(row, "falling_days_f", 0),
            "mavol20_m": mavol20_m,
            "efficiency_m20_minus_m": eff_m20_m,
            "ratio_d": getattr(row, "bias", None),
            "current_volume": current_volume,
            "volume_ratio": volume_ratio,
            "d1": getattr(row, "d1", None),
            "d1_date": getattr(row, "d1_date", None),
            "d20": getattr(row, "d20", None),
            "d20_date": getattr(row, "d20_date", None),
            "ma60_d": getattr(row, "ma60_d", None),
        }
        from backend_core.strategies.gms.ma60_source import (
            DEFAULT_MA60_FLAT_TOL,
            enrich_rows_ma60_d,
            enrich_rows_ma60_flat,
            resolve_ma60_flat_lookback_days,
        )

        enrich_rows_ma60_d(db, [calc_row])
        lookback = resolve_ma60_flat_lookback_days(config)
        enrich_rows_ma60_flat(
            db,
            [calc_row],
            lookback_days=lookback,
            tol=float((config.get("scoring") or {}).get("ma60_flat_tol") or DEFAULT_MA60_FLAT_TOL),
        )
        calc_row["ma60_flat_lookback_days"] = lookback

        from backend_core.strategies.gms.observation_range import (
            enrich_rows_observation_range,
            resolve_observation_period_days,
        )

        enrich_rows_observation_range(
            db,
            [calc_row],
            period_days=resolve_observation_period_days(config),
        )

        # 站稳 N 日：取最近 N 日的 instant_deviation 序列（最后一项为当日）
        stable_days = int((config.get("scoring") or {}).get("instant_deviation_stable_days", 3) or 3)
        series_rows = (
            db.query(MeanFrequencyResonanceIndicators.instant_deviation)
            .filter(
                MeanFrequencyResonanceIndicators.code == code,
                MeanFrequencyResonanceIndicators.market_type == market_type,
                MeanFrequencyResonanceIndicators.date <= date_str,
            )
            .order_by(desc(MeanFrequencyResonanceIndicators.date))
            .limit(max(1, stable_days))
            .all()
        )
        series = [float(r[0]) for r in reversed(series_rows) if r and r[0] is not None]  # 升序，末尾为当日
        ind = GMSIndicatorsCalculator(config).calculate(calc_row, instant_deviation_series=series if series else None)
        if not ind:
            return None

        detector = GMSSignalDetector(config)
        left = detector.detect_left_buy(ind)
        right = detector.detect_right_buy(ind)
        sell = detector.detect_sell(ind)
        buy_type_fb = "左侧" if left else ("右侧" if right else "")

        # 复用 strategy_engine 的 score_detail 结构（前端得分明细依赖这些 key）
        calculator = GMSIndicatorsCalculator(config)
        score_detail = {
            "score_accumulation": ind.score_accumulation,
            "score_balance": ind.score_balance,
            "score_momentum": ind.score_momentum,
            "score_total": ind.score_total,
            "accumulation_grade": getattr(ind, "accumulation_grade", ""),
            "momentum_grade": getattr(ind, "momentum_grade", ""),
            "accumulation_fz_min": calculator.accumulation_fz_min,
            "balance_ratio_max": calculator.balance_ratio_max,
            "momentum_volume_ratio_min": calculator.momentum_volume_ratio_min,
            "accumulation_s_threshold": calculator.acc_s_threshold,
            "accumulation_a_threshold": calculator.acc_a_threshold,
            "momentum_full_threshold": calculator.mom_full_threshold,
            "momentum_batch_threshold": calculator.mom_batch_threshold,
            "score_acc_fz": getattr(ind, "score_acc_fz", 0),
            "score_acc_balance": getattr(ind, "score_acc_balance", 0),
            "score_acc_volume": getattr(ind, "score_acc_volume", 0),
            "score_mom_ratio_d1": getattr(ind, "score_mom_ratio_d1", 0),
            "score_mom_deviation": getattr(ind, "score_mom_deviation", 0),
            "score_mom_volume": getattr(ind, "score_mom_volume", 0),
            "acc_fz_tiers": calculator.acc_fz_tiers,
            "balance_tiers": calculator.balance_tiers,
            "vol_shrink_tiers": calculator.vol_shrink_tiers,
            "ratio_d1_tiers": calculator.ratio_d1_tiers,
            "vol_attack_tiers": calculator.vol_attack_tiers,
            "weight_acc_fz": calculator.weight_acc_fz,
            "weight_acc_balance": calculator.weight_acc_balance,
            "weight_acc_volume": calculator.weight_acc_volume,
            "weight_mom_ratio_d1": calculator.weight_mom_ratio_d1,
            "weight_mom_deviation": calculator.weight_mom_deviation,
            "weight_mom_volume": calculator.weight_mom_volume,
            "acc_fz_judge": getattr(ind, "acc_fz_judge", ""),
            "acc_balance_judge": getattr(ind, "acc_balance_judge", ""),
            "acc_volume_judge": getattr(ind, "acc_volume_judge", ""),
            "mom_ratio_d1_judge": getattr(ind, "mom_ratio_d1_judge", ""),
            "mom_deviation_judge": getattr(ind, "mom_deviation_judge", ""),
            "mom_volume_judge": getattr(ind, "mom_volume_judge", ""),
            "delta": ind.delta,
            "d": ind.d,
            "d20": ind.d + ind.instant_deviation,
            "d1": ind.d + ind.instant_deviation - ind.delta,
            "d1_date": (ind.raw_row.get("d1_date") if ind.raw_row else None) or None,
            "d20_date": (ind.raw_row.get("d20_date") if ind.raw_row else None) or ind.date,
            "ratio_d20": ind.ratio_d20,
            "ratio_d1": ind.ratio_d1,
            "ratio_d": ind.ratio_d,
            "rising_days": ind.rising_days,
            "falling_days": ind.falling_days,
            "avg_volume_20d": ind.avg_volume_20d,
            "current_volume": ind.current_volume,
            "volume_ratio": ind.volume_ratio,
            "fz_ratio": ind.fz_ratio,
            "instant_deviation": ind.instant_deviation,
            "ma60_d": calc_row.get("ma60_d"),
            "ma60_d_lag": calc_row.get("ma60_d_lag"),
            "ma60_flat": calc_row.get("ma60_flat"),
            "ma60_flat_change_pct": calc_row.get("ma60_flat_change_pct"),
            "ma60_flat_lookback_days": calc_row.get("ma60_flat_lookback_days"),
            "observation_period_high": calc_row.get("observation_period_high"),
            "observation_period_low": calc_row.get("observation_period_low"),
            "observation_range_amplitude_pct": calc_row.get("observation_range_amplitude_pct"),
            "observation_range_period_days": calc_row.get("observation_range_period_days"),
            "scoring_mechanism": getattr(ind, "scoring_mechanism", "") or resolve_mechanism_id(config),
            "score_base_total": getattr(ind, "score_base_total", ind.score_total),
            "score_penalty_deduction": getattr(ind, "score_penalty_deduction", 0.0),
            "penalties": getattr(ind, "penalty_details", []) or [],
        }

        return {
            "score_total": ind.score_total,
            "score_accumulation": ind.score_accumulation,
            "score_momentum": ind.score_momentum,
            "accumulation_grade": getattr(ind, "accumulation_grade", ""),
            "momentum_grade": getattr(ind, "momentum_grade", ""),
            "score_detail": score_detail,
            "left_buy_signal": left,
            "right_buy_signal": right,
            "sell_signal": sell,
            "buy_type": buy_type_fb,
            # 同时补齐顶层关键指标，避免表格列仍为 --
            "delta": ind.delta,
            "d_ma20": ind.d,
            "rising_days": ind.rising_days,
            "falling_days": ind.falling_days,
            "ratio_d20": ind.ratio_d20,
            "ratio_d1": ind.ratio_d1,
            "fz_ratio": ind.fz_ratio,
        }
    except Exception:
        logger.debug("GMS 得分兜底计算失败 code=%s", code, exc_info=True)
        return None

# OAuth2 scheme (optional auth)
oauth2_scheme_optional = OAuth2PasswordBearer(tokenUrl="api/auth/login", auto_error=False)

# 添加调试日志
logger.info("stock_screening_routes.py 模块加载完成，开始注册路由...")
print("[DEBUG] stock_screening_routes.py 模块加载完成")

# 策略前端接口改为首次请求时再导入，避免启动扫描整套策略/pandas 依赖
create_frontend_interface = None
PVFRSConfigManager = None
PVFRSSystem = None
PVFRS_AVAILABLE = None  # type: ignore[assignment]

GMSFrontendInterface = None
GMSConfigManagerCls = None
GMS_AVAILABLE = None  # type: ignore[assignment]

VolumeShrinkBreakoutFrontendInterface = None
VSB_AVAILABLE = None  # type: ignore[assignment]

URTFrontendInterface = None
URT_AVAILABLE = None  # type: ignore[assignment]


def _ensure_pvfrs_imports() -> bool:
    global create_frontend_interface, PVFRSConfigManager, PVFRSSystem, PVFRS_AVAILABLE
    if PVFRS_AVAILABLE is not None:
        return bool(PVFRS_AVAILABLE)
    try:
        from backend_core.strategies.pvfrs.frontend_interface import create_frontend_interface as _cfi
        from backend_core.strategies.pvfrs.config import PVFRSConfigManager as _pcm
        from backend_core.strategies.pvfrs.pvfrs_system import PVFRSSystem as _ps
        create_frontend_interface = _cfi
        PVFRSConfigManager = _pcm
        PVFRSSystem = _ps
        PVFRS_AVAILABLE = True
        logger.info("PVFRS前端接口延迟导入成功")
    except Exception as e:
        logger.error("PVFRS前端接口延迟导入失败: %s", e)
        PVFRS_AVAILABLE = False
    return bool(PVFRS_AVAILABLE)


def _ensure_gms_imports() -> bool:
    global GMSFrontendInterface, GMSConfigManagerCls, GMS_AVAILABLE
    if GMS_AVAILABLE is not None:
        return bool(GMS_AVAILABLE)
    try:
        from backend_core.strategies.gms.frontend_interface import GMSFrontendInterface as _gfi
        from backend_core.strategies.gms.config import GMSConfigManager as _gcm
        GMSFrontendInterface = _gfi
        GMSConfigManagerCls = _gcm
        GMS_AVAILABLE = True
    except Exception as e:
        logger.warning("GMS 前端接口延迟导入失败: %s", e)
        GMS_AVAILABLE = False
    return bool(GMS_AVAILABLE)


def _ensure_vsb_imports() -> bool:
    global VolumeShrinkBreakoutFrontendInterface, VSB_AVAILABLE
    if VSB_AVAILABLE is not None:
        return bool(VSB_AVAILABLE)
    try:
        from backend_core.strategies.volume_shrink_breakout import (
            VolumeShrinkBreakoutFrontendInterface as _vsb,
        )
        VolumeShrinkBreakoutFrontendInterface = _vsb
        VSB_AVAILABLE = True
    except Exception as e:
        VolumeShrinkBreakoutFrontendInterface = None
        VSB_AVAILABLE = False
        logger.warning("VSB 策略模块延迟导入失败: %s", e)
    return bool(VSB_AVAILABLE)


def _ensure_urt_imports() -> bool:
    global URTFrontendInterface, URT_AVAILABLE
    if URT_AVAILABLE is not None:
        return bool(URT_AVAILABLE)
    try:
        from backend_core.strategies.urt import URTFrontendInterface as _urt
        URTFrontendInterface = _urt
        URT_AVAILABLE = True
    except Exception as e:
        URTFrontendInterface = None
        URT_AVAILABLE = False
        logger.warning("URT 策略模块延迟导入失败: %s", e)
    return bool(URT_AVAILABLE)

# PVFRS 策略参数（供选股界面显示与编辑）
PVFRS_PARAM_KEYS = [
    "observation_period", "buy_ratio_d20_max", "buy_exclude_sideways",
    "amplitude_flat_threshold", "buy_macro_displacement_min", "buy_instant_deviation_min",
    "buy_bias_min", "buy_relative_displacement_min",
]


@router.get("/pvfrs-params")
async def get_pvfrs_params():
    """获取 PVFARS 选股策略参数（供前端显示与编辑）"""
    if not _ensure_pvfrs_imports():
        return JSONResponse(
            status_code=503,
            content={"success": False, "message": "PVFARS 暂不可用", "data": {}}
        )
    try:
        config_manager = PVFRSConfigManager()
        config_manager.load_config()
        config = config_manager.get_current_config()
        params = {k: config.get(k) for k in PVFRS_PARAM_KEYS if k in config}
        params.setdefault("observation_period", 20)
        params.setdefault("buy_ratio_d20_max", 0.5)
        params.setdefault("buy_exclude_sideways", True)
        params.setdefault("amplitude_flat_threshold", 1e-6)
        params.setdefault("buy_macro_displacement_min", 0)
        params.setdefault("buy_instant_deviation_min", 0)
        params.setdefault("buy_bias_min", 0.02)
        params.setdefault("buy_relative_displacement_min", 0.05)
        return JSONResponse({"success": True, "data": params})
    except Exception as e:
        logger.exception("获取 PVFRS 参数失败")
        return JSONResponse(
            status_code=500,
            content={"success": False, "message": str(e), "data": {}}
        )


@router.post("/pvfrs-params")
async def save_pvfrs_params(
    body: Dict[str, Any] = Body(...),
    _admin=Depends(get_current_admin),
):
    """保存 PVFARS 选股策略参数"""
    if not _ensure_pvfrs_imports():
        return JSONResponse(
            status_code=503,
            content={"success": False, "message": "PVFARS 暂不可用"}
        )
    try:
        config_manager = PVFRSConfigManager()
        config_manager.load_config()
        updates = {k: v for k, v in body.items() if k in PVFRS_PARAM_KEYS}
        if not updates:
            return JSONResponse(
                status_code=400,
                content={"success": False, "message": "无有效参数"}
            )
        config_manager.update_config(updates)
        return JSONResponse({"success": True, "message": "参数已保存"})
    except Exception as e:
        logger.exception("保存 PVFRS 参数失败")
        return JSONResponse(
            status_code=500,
            content={"success": False, "message": str(e)}
        )


# PVFRS 路由定义
print("[DEBUG] 即将定义 /pvfrs-strategy 路由")
@router.get("/pvfrs-strategy")
async def get_pvfrs_strategy(
    date: str = Query(None, description="目标日期，格式：YYYY-MM-DD，不提供则使用当前日期"),
    limit: int = Query(None, ge=1, description="最大返回结果数量，不限制则返回所有符合条件的股票"),
    min_strength: float = Query(0.3, ge=0.0, le=1.0, description="最低信号强度阈值，默认0.3"),
    scope: str = Query("all", description="股票范围：all(全部), watchlist(自选)"),
    token: Optional[str] = Depends(oauth2_scheme_optional),
    db: Session = Depends(get_db)
):
    """PVFARS量价频幅度共振策略选股"""
    print(f"🔧 DEBUG: PVFRS路由被调用 - 日期: {date}, 限制: {limit}, 最低强度: {min_strength}")
    logger.info(f"开始执行PVFARS策略选股 - 日期: {date or '当前'}, 限制: {limit}, 最低强度: {min_strength}")
    
    # 检查PVFRS是否可用
    if not _ensure_pvfrs_imports():
        logger.error("PVFRS前端接口不可用")
        return JSONResponse(
            status_code=503,
            content={
                "success": False,
                "message": "PVFARS策略暂时不可用，请稍后重试",
                "error": "PVFARS frontend interface not available",
                "data": []
            }
        )
    
    try:
        
        # 参数验证
        if date:
            try:
                datetime.strptime(date, "%Y-%m-%d")
            except ValueError:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="日期格式错误，应为 YYYY-MM-DD"
                )
        
        # 加载策略配置并创建前端接口（使选股使用当前保存的 PVFRS 参数）
        config_manager = PVFRSConfigManager()
        config_manager.load_config()
        config = config_manager.get_current_config()
        pvfrs_system = PVFRSSystem(config)
        frontend_interface = create_frontend_interface(pvfrs_system=pvfrs_system)
        
        # 设置选股配置：【我的自选】时返回全部筛选结果（含信号强度30%以下），其他范围使用传入的最低强度
        effective_min_strength = 0.0 if scope == 'watchlist' else min_strength
        if limit is not None:
            frontend_interface.set_selection_config(max_results=limit, min_strength=effective_min_strength)
        else:
            frontend_interface.set_selection_config(max_results=10000, min_strength=effective_min_strength)
        
        # 获取选股结果
        stock_pool = None
        market = 'all'  # 默认为全部（A股+港股）
        
        # 处理不同的 scope
        if scope == 'watchlist':
            if not token:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="查看自选股需要登录",
                    headers={"WWW-Authenticate": "Bearer"},
                )
            
            try:
                # 验证 token
                payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
                username: str = payload.get("sub")
                if username is None:
                    raise HTTPException(status_code=401, detail="无效的认证凭据")
                
                # 获取用户信息
                from backend_api.models import User
                user = db.query(User).filter(User.username == username).first()
                if not user:
                    raise HTTPException(status_code=401, detail="用户不存在")
                
                # 查询自选股
                watchlist_items = db.query(Watchlist).filter(Watchlist.user_id == user.id).all()
                if not watchlist_items:
                    # 如果自选股为空，直接返回空结果
                    return JSONResponse({
                        "success": True,
                        "data": [],
                        "total": 0,
                        "search_date": date or datetime.now().strftime("%Y-%m-%d"),
                        "strategy_name": "PVFARS量价频幅度共振策略",
                        "scope": "watchlist",
                        "message": "您的自选股列表为空"
                    })
                
                stock_pool = [item.stock_code for item in watchlist_items]
                logger.info(f"用户 {username} 请求筛选自选股，共 {len(stock_pool)} 只")
                
            except JWTError:
                raise HTTPException(status_code=401, detail="无效的认证凭据")
        elif scope in ['cn', 'hk', 'all']:
            # 设置市场范围
            market = scope
            logger.info(f"请求筛选市场: {market}")
        else:
            # 兼容旧版本，如果传入的是其他值，默认也作为 'all' 处理
            market = 'all'
            logger.info(f"未知 scope '{scope}'，默认使用 'all'")
        
        # 选股为 CPU 密集型同步调用，放入线程池执行并设置超时，避免阻塞事件循环与网关超时
        loop = asyncio.get_event_loop()
        def _run_screening():
            return frontend_interface.get_selection_results(date, stock_pool=stock_pool, market=market)
        try:
            selection_results = await asyncio.wait_for(
                loop.run_in_executor(None, _run_screening),
                timeout=PVFRS_SCREENING_TIMEOUT
            )
        except asyncio.TimeoutError:
            logger.warning(f"PVFARS选股超时({PVFRS_SCREENING_TIMEOUT}s)，scope={scope}")
            return JSONResponse(
                status_code=504,
                content={
                    "success": False,
                    "message": f"选股计算超时（超过{PVFRS_SCREENING_TIMEOUT}秒），请缩小范围（如先选 A股 或 港股）或稍后重试",
                    "data": []
                }
            )
        
        # 批量获取实时行情数据（用于获取当前价格和涨跌幅）
        from backend_api.models import StockRealtimeQuote, StockRealtimeQuoteHK, HistoricalQuotes
        from sqlalchemy import func
        import pandas as pd
        
        # 获取所有股票代码
        stock_codes = [result.symbol for result in selection_results]
        
        # 从历史行情数据库获取最新日期（用于查询PVFRS指标数据）
        # 查询 historical_quotes 表中的最新日期
        try:
            latest_date_result = db.query(func.max(HistoricalQuotes.date)).scalar()
            if latest_date_result:
                # 将日期转换为字符串格式 YYYY-MM-DD（与PVFRS指标表中的date格式一致）
                if isinstance(latest_date_result, str):
                    target_date = latest_date_result.strip()
                elif hasattr(latest_date_result, 'strftime'):
                    # date 对象
                    target_date = latest_date_result.strftime("%Y-%m-%d")
                else:
                    # 其他类型，尝试转换为字符串
                    target_date = str(latest_date_result).strip()
                logger.info(f"[DEBUG] 从历史行情数据库获取最新日期: {target_date} (用于查询PVFRS指标数据)")
            else:
                # 如果历史行情表中没有数据，使用传入的日期或当前日期
                target_date = date or datetime.now().strftime("%Y-%m-%d")
                logger.warning(f"[WARNING] 历史行情数据库中没有数据，使用日期: {target_date}")
        except Exception as e:
            # 如果查询失败，使用传入的日期或当前日期
            target_date = date or datetime.now().strftime("%Y-%m-%d")
            logger.error(f"[ERROR] 查询历史行情数据库最新日期失败: {str(e)}，使用日期: {target_date}")
        
        # 初始化结果数据列表（提前定义，避免后续使用时未定义错误）
        results_data = []
        
        # 批量查询PVFRS指标数据（价格维度和频率维度）
        # 注意：CN和HK数据在同一张表中，不需要区分market_type
        pvfrs_indicators_map = {}  # {stock_code: {price_dim: ..., freq_dim: ...}}
        if stock_codes:
            # 确保日期格式正确（去除可能的空格）
            target_date_clean = target_date.strip()
            
            # 批量查询所有股票的PVFRS指标（不区分市场类型）
            pvfrs_indicators = db.query(MeanFrequencyResonanceIndicators).filter(
                MeanFrequencyResonanceIndicators.code.in_(stock_codes),
                MeanFrequencyResonanceIndicators.date == target_date_clean
            ).all()
            
            for indicator in pvfrs_indicators:
                pvfrs_indicators_map[indicator.code] = {
                    'macro_displacement_delta': indicator.macro_displacement_delta,
                    'ratio_d20': getattr(indicator, 'ratio_d20', None),
                    'ratio_d1': getattr(indicator, 'ratio_d1', None),
                    'rising_days_z': indicator.rising_days_z,
                    'falling_days_f': indicator.falling_days_f,
                    'market_type': indicator.market_type
                }
            
            logger.info(f"[DEBUG] 从PVFRS指标表查询数据: 目标日期='{target_date_clean}', 查询到{len(pvfrs_indicators)}条记录, "
                      f"股票代码={stock_codes[:5] if len(stock_codes) > 5 else stock_codes}...")  # 只显示前5个代码
            
            # 详细日志：显示前几条查询结果
            if len(pvfrs_indicators) > 0 and len(results_data) == 0:  # 只在第一次循环时显示
                for idx, ind in enumerate(pvfrs_indicators[:3]):
                    logger.info(f"[DEBUG] 查询结果示例 {idx+1}: 代码={ind.code}, 日期={ind.date}, 市场类型={ind.market_type}, "
                              f"上涨天数={ind.rising_days_z}, 下跌天数={ind.falling_days_f}")
            
            # 检查是否有股票在数据库中找不到数据
            missing_codes = [code for code in stock_codes if code not in pvfrs_indicators_map]
            if missing_codes and len(missing_codes) <= 10:  # 如果缺失的股票不多，记录日志
                logger.warning(f"[DEBUG] 以下股票在PVFRS指标表中未找到数据 (日期={target_date_clean}): {missing_codes}")
        
        if stock_codes:
            # 获取最新交易日期
            latest_date_result = pd.read_sql_query("""
                SELECT MAX(trade_date) as latest_date 
                FROM stock_realtime_quote 
                WHERE change_percent IS NOT NULL
            """, db.bind)
            
            latest_trade_date = None
            if not latest_date_result.empty and latest_date_result.iloc[0]['latest_date'] is not None:
                latest_trade_date = latest_date_result.iloc[0]['latest_date']
            
            # 批量查询实时行情（A股）
            realtime_quotes_a = {}
            if latest_trade_date:
                quotes_a = db.query(StockRealtimeQuote).filter(
                    StockRealtimeQuote.code.in_(stock_codes),
                    StockRealtimeQuote.trade_date == latest_trade_date
                ).all()
                realtime_quotes_a = {q.code: q for q in quotes_a}
            
            # 批量查询实时行情（港股）
            hk_codes = [code for code in stock_codes if (len(code) <= 5 and code.isdigit()) or (code.startswith('0') and len(code) == 5)]
            realtime_quotes_hk = {}
            if hk_codes and latest_trade_date:
                quotes_hk = db.query(StockRealtimeQuoteHK).filter(
                    StockRealtimeQuoteHK.code.in_(hk_codes),
                    StockRealtimeQuoteHK.trade_date == latest_trade_date
                ).all()
                realtime_quotes_hk = {q.code: q for q in quotes_hk}
        else:
            realtime_quotes_a = {}
            realtime_quotes_hk = {}
        
        # 转换为API响应格式（results_data已在上面初始化）
        for result in selection_results:
            result_dict = result.to_dict()
            
            # 确保股票名称字段是真实的真实名称
            current_name = result_dict.get('name', '')
            if not current_name or current_name.startswith('股票'):
                # 如果没有名称字段、名称为空，或者名称是以"股票"开头的默认值，尝试从数据库查询真实名称
                from backend_api.models import StockBasicInfo, StockBasicInfoHK
                
                # 清理股票代码格式
                stock_code = str(result.symbol).strip()
                
                # 尝试多种查询方式
                stock_info = None
                
                # 1. 判断是否为港股 (通常是5位数字，如 00700)
                is_hk = False
                if len(stock_code) <= 5 and stock_code.isdigit():
                    is_hk = True
                elif not (stock_code.startswith('6') or stock_code.startswith('0') or stock_code.startswith('3') or 
                          stock_code.startswith('SZ') or stock_code.startswith('SH')):
                    is_hk = True
                
                if is_hk:
                    # 查询港股基础信息
                    stock_info = db.query(StockBasicInfoHK).filter(StockBasicInfoHK.code == stock_code).first()
                    # 如果没找到且代码长度小于5，尝试补全为5位
                    if not stock_info and len(stock_code) < 5:
                        padded_code = stock_code.zfill(5)
                        stock_info = db.query(StockBasicInfoHK).filter(StockBasicInfoHK.code == padded_code).first()
                else:
                    # 查询A股基础信息
                    # 方式1：直接查询
                    stock_info = db.query(StockBasicInfo).filter(StockBasicInfo.code == stock_code).first()
                    
                    # 方式2：如果失败，尝试去掉SZ前缀
                    if not stock_info and stock_code.startswith('SZ'):
                        clean_code = stock_code[2:]
                        stock_info = db.query(StockBasicInfo).filter(StockBasicInfo.code == clean_code).first()
                    
                    # 方式3：如果失败，尝试去掉SH前缀
                    if not stock_info and stock_code.startswith('SH'):
                        clean_code = stock_code[2:]
                        stock_info = db.query(StockBasicInfo).filter(StockBasicInfo.code == clean_code).first()
                
                if stock_info and stock_info.name:
                    result_dict['name'] = stock_info.name
                    logger.debug(f"[DEBUG] 从数据库查询真实name: {stock_code} -> {stock_info.name}")
                else:
                    # 如果数据库中也没有，保留原样或使用股票代码作为名称
                    if not result_dict.get('name'):
                        result_dict['name'] = f"股票{stock_code}"
                    logger.warning(f"[WARNING] 无法找到股票真实名称，代码: {stock_code}")
            
            # 调试日志：检查name字段
            if len(results_data) < 3:  # 只打印前3条数据
                logger.info(f"[DEBUG] 股票 {result.symbol} 的name字段: '{result_dict.get('name', 'MISSING')}'")
            
            # 提取指标信息
            indicators = result_dict.get('indicators', {})
            
            # 从 resonance_analysis.details 中获取维度信息
            resonance_analysis = indicators.get('resonance_analysis', {})
            resonance_details = resonance_analysis.get('details', {})
            
            # 调试日志：输出指标结构信息
            if len(results_data) < 1:  # 只打印第一条数据的调试信息，避免日志过多
                logger.info(f"[DEBUG] resonance_details keys: {list(resonance_details.keys())}")
                logger.info(f"[DEBUG] indicators keys: {list(indicators.keys())}")
            
            # 优先从 resonance_analysis.details 中获取，如果不存在则从顶层 indicators 中获取
            price_indicators = resonance_details.get('price_indicators') or indicators.get('price_dimension') or {}
            frequency_indicators = resonance_details.get('frequency_indicators') or indicators.get('frequency_dimension') or {}
            volume_indicators = resonance_details.get('volume_indicators') or indicators.get('volume_dimension') or {}
            
            # log debug info if still empty
            if not price_indicators:
                logger.debug(f"Stock {result.symbol} missing price_indicators")
            entry_timing_analysis = indicators.get('entry_timing_analysis', {})
            
            # 从PVFRS指标数据表中获取价格维度和频率维度数据
            stock_code = result.symbol
            pvfrs_data = pvfrs_indicators_map.get(stock_code)
            
            # 价格维度状态 - 位移幅度数据（|Δ|、Δ/d₂₀、Δ/d₁、横盘）
            parts = []
            ampl = price_indicators.get('amplitude') if price_indicators and isinstance(price_indicators, dict) else None
            if ampl is not None:
                parts.append(f"位移幅度: {float(ampl):.2f}")
            rd20 = None
            if price_indicators and isinstance(price_indicators, dict) and price_indicators.get('ratio_d20') is not None:
                rd20 = price_indicators['ratio_d20']
            elif pvfrs_data and pvfrs_data.get('ratio_d20') is not None:
                rd20 = pvfrs_data['ratio_d20']
            if rd20 is not None:
                parts.append(f"Δ/d₂₀: {float(rd20) * 100:.2f}%")
            rd1 = None
            if price_indicators and isinstance(price_indicators, dict) and price_indicators.get('ratio_d1') is not None:
                rd1 = price_indicators['ratio_d1']
            elif pvfrs_data and pvfrs_data.get('ratio_d1') is not None:
                rd1 = pvfrs_data['ratio_d1']
            if rd1 is not None:
                parts.append(f"Δ/d₁: {float(rd1) * 100:.2f}%")
            sideways = price_indicators.get('is_sideways') if price_indicators and isinstance(price_indicators, dict) else None
            if sideways is not None:
                parts.append(f"横盘: {'是' if sideways else '否'}")
            price_dimension_status = " | ".join(parts) if parts else "--"
            
            # 频率维度状态 - 从PVFRS指标表获取（优先使用数据库数据）
            if pvfrs_data:
                # 注意：0 是有效值，不能使用 or 0，应该使用 is not None 判断
                rising_days_z = pvfrs_data.get('rising_days_z')
                falling_days_f = pvfrs_data.get('falling_days_f')
                
                if rising_days_z is not None and falling_days_f is not None:
                    # 使用数据库中的值（强制使用，不使用策略分析的值）
                    rising_days = int(rising_days_z)
                    falling_days = int(falling_days_f)
                    frequency_dimension_status = f"上涨{rising_days}天/下跌{falling_days}天"
                    
                    # 调试日志：对比数据库值和策略分析值
                    if len(results_data) < 3:  # 只打印前3条数据的调试信息
                        strategy_rising = frequency_indicators.get('rising_days') if frequency_indicators else None
                        strategy_falling = frequency_indicators.get('falling_days') if frequency_indicators else None
                        logger.info(f"[DEBUG] 股票 {stock_code} 频率维度 - 使用数据库值: 上涨{rising_days}天/下跌{falling_days}天, "
                                  f"策略分析值: 上涨{strategy_rising}天/下跌{strategy_falling}天, "
                                  f"目标日期: {target_date}")
                else:
                    # 如果数据库中有记录但字段为None，记录警告并尝试使用策略分析值
                    logger.warning(f"股票 {stock_code} 在PVFRS指标表中存在记录，但上涨/下跌天数字段为None，尝试使用策略分析值")
                    if frequency_indicators and isinstance(frequency_indicators, dict) and frequency_indicators:
                        rising_days = frequency_indicators.get('rising_days', 0) or 0
                        falling_days = frequency_indicators.get('falling_days', 0) or 0
                        frequency_dimension_status = f"上涨{rising_days}天/下跌{falling_days}天"
                    else:
                        frequency_dimension_status = "--"
            else:
                # 如果PVFRS表中没有数据，尝试从策略分析结果中获取（向后兼容）
                if frequency_indicators and isinstance(frequency_indicators, dict) and frequency_indicators:
                    rising_days = frequency_indicators.get('rising_days', 0) or 0
                    falling_days = frequency_indicators.get('falling_days', 0) or 0
                    frequency_dimension_status = f"上涨{rising_days}天/下跌{falling_days}天"
                    
                    # 调试日志：记录使用策略分析值的情况（重要警告）
                    if len(results_data) < 3:
                        logger.warning(f"[WARNING] 股票 {stock_code} 在PVFRS指标表中未找到数据 (日期={target_date})，使用策略分析值: "
                                     f"上涨{rising_days}天/下跌{falling_days}天。请检查数据库中是否有该股票该日期的数据。")
                else:
                    frequency_dimension_status = "--"
            
            # 成交量维度状态 - 显示实际数值
            if volume_indicators and isinstance(volume_indicators, dict) and volume_indicators:
                efficiency_ratio = volume_indicators.get('efficiency_ratio', 0) or 0
                # 显示效率比
                volume_dimension_status = f"效率比: {efficiency_ratio:.2f}"
            else:
                volume_dimension_status = "--"
            
            # 获取条件验证信息
            conditions_met = result_dict.get('conditions_met', {})
            
            # 共振状态
            resonance_detected = conditions_met.get("resonance_detected", False)
            three_dimension_resonance = conditions_met.get("three_dimension_resonance", False)
            if three_dimension_resonance or resonance_detected:
                resonance_status = "三维共振"
            elif conditions_met.get("price_dimension_met", False) and \
                 (conditions_met.get("frequency_dimension_met", False) or conditions_met.get("volume_dimension_met", False)):
                resonance_status = "部分共振"
            else:
                resonance_status = "--"
            
            # 入场时机状态（从 entry_timing_analysis 中提取）
            entry_timing_status = "--"
            if entry_timing_analysis and isinstance(entry_timing_analysis, dict):
                comprehensive_assessment = entry_timing_analysis.get('comprehensive_assessment', {})
                if comprehensive_assessment and isinstance(comprehensive_assessment, dict):
                    timing_score = comprehensive_assessment.get('score', 0)
                    optimal_timing = comprehensive_assessment.get('optimal_timing', False)
                    good_timing = comprehensive_assessment.get('good_timing', False)
                    
                    if optimal_timing:
                        entry_timing_status = f"最佳时机({timing_score:.2f})"
                    elif good_timing:
                        entry_timing_status = f"良好时机({timing_score:.2f})"
                    elif timing_score > 0:
                        entry_timing_status = f"评分:{timing_score:.2f}"
                else:
                    # 尝试直接获取评分
                    timing_score = entry_timing_analysis.get('timing_score', 0)
                    if timing_score > 0:
                        entry_timing_status = f"评分:{timing_score:.2f}"
            
            # 如果没有从 entry_timing_analysis 中获取到，尝试从 conditions_met 中获取
            if entry_timing_status == "--":
                entry_timing_met = conditions_met.get("entry_timing_optimized", False)
                if entry_timing_met:
                    entry_timing_status = "满足"
                else:
                    entry_timing_status = "--"
            
            # 获取当前价格和涨跌幅（从实时行情表）
            current_price = result_dict.get('price', None)  # 先使用历史数据中的价格
            change_percent = None
            
            # 优先从实时行情表获取
            realtime_quote = realtime_quotes_a.get(stock_code) or realtime_quotes_hk.get(stock_code)
            if realtime_quote:
                if hasattr(realtime_quote, 'current_price') and realtime_quote.current_price:
                    current_price = float(realtime_quote.current_price)
                if hasattr(realtime_quote, 'change_percent') and realtime_quote.change_percent is not None:
                    change_percent = float(realtime_quote.change_percent)
            
            # 投资建议（从 indicators 中提取）
            investment_advice_dict = indicators.get('investment_advice', {})
            if isinstance(investment_advice_dict, dict):
                investment_advice = investment_advice_dict.get('recommendation', '--')
                # 如果是英文，转换为中文
                if investment_advice == 'BUY':
                    investment_advice = '买入'
                elif investment_advice == 'HOLD':
                    investment_advice = '持有'
                elif investment_advice == 'WAIT':
                    investment_advice = '等待'
                elif investment_advice == 'SELL':
                    investment_advice = '卖出'
            else:
                investment_advice = "--"
            
            # 得分明细（供前端展示：共振强度、各维度得分）
            score_detail = indicators.get("score_detail", {})
            if not score_detail and resonance_analysis:
                resonance_details = resonance_analysis.get("details", {})
                dim_scores = resonance_details.get("dimension_scores", resonance_details.get("dimension_scores") or {})
                if isinstance(dim_scores, dict):
                    score_detail = {
                        "resonance_strength": resonance_analysis.get("resonance_strength") or resonance_details.get("resonance_strength"),
                        "price_score": dim_scores.get("price_score"),
                        "frequency_score": dim_scores.get("frequency_score"),
                        "volume_score": dim_scores.get("volume_score"),
                    }
            
            # 添加选股策略特有的字段
            result_dict.update({
                "strategy_type": "PVFARS",
                "signal_date": date or datetime.now().strftime("%Y-%m-%d"),
                # 添加前端期望的字段
                "current_price": current_price,  # 使用从实时行情表获取的价格
                "price_dimension_status": price_dimension_status,
                "frequency_dimension_status": frequency_dimension_status,
                "volume_dimension_status": volume_dimension_status,
                "resonance_status": resonance_status,
                "entry_timing_status": entry_timing_status,
                "investment_advice": investment_advice,
                "current_change_percent": change_percent if change_percent is not None else 0.0,  # 添加当前涨跌幅（前端期望的字段名）
                "score_detail": score_detail,  # 得分明细：共振强度、价格/频率/成交量维度得分
                # 保留原有的 analysis_dimensions 字段
                "analysis_dimensions": {
                    "price_dimension": conditions_met.get("price_dimension_met", False),
                    "frequency_dimension": conditions_met.get("frequency_dimension_met", False),
                    "volume_dimension": conditions_met.get("volume_dimension_met", False),
                    "resonance_detected": resonance_detected
                }
            })
            results_data.append(result_dict)
        
        logger.info(f"PVFARS策略选股执行完成，找到 {len(results_data)} 只符合条件的股票")
        
        return JSONResponse({
            "success": True,
            "data": results_data,
            "total": len(results_data),
            "search_date": date or datetime.now().strftime("%Y-%m-%d"),
            "strategy_name": "PVFARS量价频幅度共振策略",
            "parameters": {
                "limit": limit or "无限制",
                "min_strength": min_strength,
                "scope": scope
            }
        })
    
    except HTTPException:
        # 重新抛出HTTP异常
        raise
    except Exception as e:
        logger.error(f"执行PVFARS策略选股失败: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"PVFARS策略选股执行失败: {str(e)}"
        )
print("[DEBUG] /pvfrs-strategy 路由定义完成")

# 添加一个简单的测试路由
@router.get("/test-pvfrs")
async def test_pvfrs():
    """测试PVFRS路由是否工作"""
    return JSONResponse({
        "success": True,
        "message": "PVFRS测试路由工作正常",
        "pvfrs_available": _ensure_pvfrs_imports()
    })


def _normalize_stock_code_for_gms_pool(c: str) -> str:
    """与自选股池一致：归一化代码以便匹配指标表（A 股 6 位、港股 5 位等）。"""
    s = str(c).strip()
    if not s:
        return s
    if s.isdigit():
        if len(s) == 6 and s[0] in "603":
            return s.zfill(6)
        if len(s) <= 5:
            return s.zfill(5)
        return s.zfill(6)
    return s


def _normalize_gms_board_codes(
    raw: Optional[List[str]],
    *,
    upper: bool = False,
) -> List[str]:
    """解析 GMS 行业/概念板块代码列表（支持重复 query 参数或逗号分隔）。"""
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


def _gms_cn_stock_pool_by_board_segment(
    db: Session,
    target_date: str,
    board_segment: str,
) -> List[str]:
    """从当日 A 股行情池按板块代码段过滤（与 VSB boards 前缀一致）。"""
    return _gms_cn_stock_pool_by_board_segments(db, target_date, [board_segment])


def _gms_cn_stock_pool_by_board_segments(
    db: Session,
    target_date: str,
    board_segments: Optional[List[str]],
) -> List[str]:
    """多选板块并集：从当日 A 股行情池过滤。"""
    from backend_api.models import HistoricalQuotes
    from backend_api.utils.cn_listed_board_filter import normalize_multi_board_segments
    from backend_core.strategies.gms.frontend_interface import (
        _distinct_codes_from_quotes,
        _normalize_cn_pool_code,
        _resolve_pool_date_for_quotes,
    )
    from backend_core.strategies.volume_shrink_breakout.data_loader import code_matches_vsb_boards

    keys = normalize_multi_board_segments(board_segments)
    if not keys:
        return []
    eff = _resolve_pool_date_for_quotes(db, target_date, HistoricalQuotes)
    codes = _distinct_codes_from_quotes(db, HistoricalQuotes, eff, _normalize_cn_pool_code)
    return [c for c in codes if code_matches_vsb_boards(c, keys)]


def _gms_filter_stock_pool_by_board_segment(
    stock_pool: List[str],
    board_segment: str,
) -> List[str]:
    """在已有股票池内按 A 股代码段过滤（用于 GMS 观察股等固定列表）。"""
    return _gms_filter_stock_pool_by_board_segments(stock_pool, [board_segment])


def _gms_filter_stock_pool_by_board_segments(
    stock_pool: List[str],
    board_segments: Optional[List[str]],
) -> List[str]:
    """多选板块并集过滤已有股票池。"""
    from backend_api.utils.cn_listed_board_filter import filter_stock_codes_by_board_segments

    return filter_stock_codes_by_board_segments(stock_pool, board_segments)


_GMS_CN_BOARD_SEG_LABELS = {
    "MAIN": "主板",
    "CYB": "创业板",
    "SZ_SME": "中小板",
    "KCB": "科创板",
    "BJ": "北证",
}


def _gms_normalize_cn_board_segment_query(
    cn_board_segment: Optional[List[str]],
) -> List[str]:
    """解析多选 A 股板块；空列表=不限。无效值抛 400。"""
    from backend_api.utils.cn_listed_board_filter import normalize_list_board_segment

    raws: List[str] = []
    for x in cn_board_segment or []:
        s = str(x or "").strip()
        if s:
            raws.append(s)
    if not raws:
        return []
    if any(s.upper() == "ALL" for s in raws):
        return []
    out: List[str] = []
    seen = set()
    for one in raws:
        if not normalize_list_board_segment(one):
            raise HTTPException(
                status_code=400,
                detail="cn_board_segment 无效，可选: ALL/MAIN/CYB/SZ_SME/KCB/BJ（可多选）",
            )
        u = one.upper()
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def _gms_cn_board_seg_label(segs: List[str]) -> str:
    return "、".join(_GMS_CN_BOARD_SEG_LABELS.get(s, s) for s in segs)


def _resolve_gms_stock_code_from_input(db: Session, raw: str) -> Optional[str]:
    """
    将用户输入的代码或名称解析为 GMS 可用的证券代码。
    支持 6 位 A 股、5 位港股、SH/SZ 前缀及简称/代码模糊匹配。
    """
    s = str(raw or "").strip()
    if not s:
        return None
    upper = s.upper()
    if upper.startswith(("SH", "SZ")) and len(s) > 2:
        s = s[2:].strip()
    if s.isdigit():
        norm = _normalize_stock_code_for_gms_pool(s)
        return norm if norm else None

    from backend_api.models import StockBasicInfo, StockBasicInfoHK, FundBasicInfo

    def _code_from_row(row) -> str:
        return str(getattr(row, "code", "") or "").strip()

    for Model in (StockBasicInfo, StockBasicInfoHK, FundBasicInfo):
        row = db.query(Model).filter(Model.code == s).first()
        if row:
            return _code_from_row(row)
        norm = _normalize_stock_code_for_gms_pool(s)
        if norm and norm != s:
            row = db.query(Model).filter(Model.code == norm).first()
            if row:
                return _code_from_row(row)

    for Model in (StockBasicInfo, StockBasicInfoHK, FundBasicInfo):
        row = db.query(Model).filter(Model.name == s).first()
        if row:
            return _code_from_row(row)

    like = f"%{s}%"
    for Model in (StockBasicInfo, StockBasicInfoHK, FundBasicInfo):
        row = (
            db.query(Model)
            .filter((Model.code.like(like)) | (Model.name.like(like)))
            .first()
        )
        if row:
            return _code_from_row(row)
    return None


# GMS 策略选股路由（以前端页面参数为准，与前端共用同一套参数）
@router.get("/gms-strategy")
async def get_gms_strategy(
    date: str = Query(None, description="目标日期 YYYY-MM-DD"),
    limit: int = Query(None, ge=1, description="最大返回数量"),
    min_score: float = Query(0, ge=0, le=100, description="最低总分阈值"),
    scope: str = Query("all", description="股票范围: all/cn/hk/etf/watchlist/gms_watchlist/industry_board/concept_board"),
    watchlist_user_id: Optional[int] = Query(
        None,
        ge=1,
        description="scope=watchlist 时可选：指定该用户的自选股；需携带管理员 JWT（payload.is_admin=true）",
    ),
    gms_watchlist_market: str = Query(
        "all",
        description="scope=gms_watchlist 时筛选市场: all(全部) / cn(A股) / hk(港股)，对应表字段 market A/HK",
    ),
    cn_board_segment: Optional[List[str]] = Query(
        None,
        description="A 股板块可多选: MAIN/CYB/SZ_SME/KCB/BJ（可重复传参；不传或含 ALL 表示不限）",
    ),
    industry_board_code: Optional[List[str]] = Query(
        None,
        description="scope=industry_board 时必填：行业板块 BK 编码，可传多个（兼容历史名称，将自动解析）",
    ),
    concept_board_code: Optional[List[str]] = Query(
        None,
        description="scope=concept_board 时必填：概念板块代码，可传多个（如 BK0428）",
    ),
    board_code_source: Optional[str] = Query(
        None,
        description="行业/概念板块代码来源，默认 tonghuashun；用于龙头/中军 role_tags",
    ),
    exclude_st: bool = Query(
        False,
        description="为 true 时剔除 A 股 ST 类股票（名称含 ST，适用于各数据来源）",
    ),
    buy_type_filter: Optional[str] = Query(
        None,
        description="实战漏斗买点过滤: buy_only(仅左右侧买点) / left(仅左侧) / right(仅右侧)，留空不限",
    ),
    exclude_high_risk: bool = Query(
        False,
        description="为 true 时剔除高危减分项（右侧主力净流出、回避板、周线SMC看跌）",
    ),
    only_alloc_board: bool = Query(
        False,
        description="为 true 时仅保留主线可配行业板（board_gate_short_state=alloc 或非走弱强板；无闸门数据时放行）",
    ),
    # 前端传入的策略参数（覆盖 gms_config.json 默认值）
    accumulation_fz_min: Optional[float] = Query(None, description="蓄势 F/Z 下限"),
    balance_ratio_max: Optional[float] = Query(None, description="平衡 |Δ/d₂₀| 上限"),
    volume_ratio_min: Optional[float] = Query(None, description="动量量比下限"),
    ratio_d20_max: Optional[float] = Query(None, description="左侧买点 Δ/d₂₀ 上限"),
    volume_ratio_max: Optional[float] = Query(None, description="左侧买点地量 m₂₀/m 上限"),
    left_buy_min_accumulation: Optional[float] = Query(
        None,
        ge=0,
        le=100,
        description="左侧买点额外要求：均值收敛态得分≥此值，0 或不传沿用配置（默认 0 关闭）",
    ),
    watch_threshold: Optional[float] = Query(None, description="重点关注分数"),
    alert_threshold: Optional[float] = Query(None, description="动量突变预警分数"),
    overbought_ratio: Optional[float] = Query(None, description="乖离过大退出阈值"),
    # 双模块阶梯与执行标准（精细化评分）
    accumulation_s_threshold: Optional[float] = Query(None, description="均值收敛态 S 级阈值"),
    accumulation_a_threshold: Optional[float] = Query(None, description="均值收敛态 A 级阈值"),
    momentum_full_threshold: Optional[float] = Query(None, description="动量溢出态全速切入阈值"),
    momentum_batch_threshold: Optional[float] = Query(None, description="动量溢出态分批买入阈值"),
    instant_deviation_stable_days: Optional[int] = Query(None, description="推力支撑站稳天数"),
    # 评分权重（可配置）
    weight_acc_fz: Optional[float] = Query(None, description="均值收敛态 时间耗散 F/Z 权重"),
    weight_acc_balance: Optional[float] = Query(None, description="均值收敛态 引力粘合 |Δ/d| 权重"),
    weight_acc_volume: Optional[float] = Query(None, description="均值收敛态 成交量缩 权重"),
    weight_mom_ratio_d1: Optional[float] = Query(None, description="动量溢出态 盈亏反转 Δ/d₁ 权重"),
    weight_mom_deviation: Optional[float] = Query(None, description="动量溢出态 推力支撑 d₂₀-d 权重"),
    weight_mom_volume: Optional[float] = Query(None, description="动量溢出态 攻击强度 m₂₀/m 权重"),
    code: Optional[str] = Query(None, description="单个股票代码（如果提供，则忽略 scope）"),
    trace_only: bool = Query(
        False,
        description="已废弃：用户站选股一律只读 gms_signal_trace；传 false 亦不触发现算（现算仅日批/管理端）",
    ),
    use_snapshot: bool = Query(
        True,
        description="为 true 时优先读取当日筛选结果快照（相同 scope+参数）；用户站只读路径 miss 后不回写",
    ),
    config_id: Optional[int] = Query(
        None,
        ge=1,
        description="GMS 策略参数版本 ID，不传则用默认版本；gms_watchlist 可自动使用观察股分组绑定的版本",
    ),
    timeframe: str = Query(
        "daily",
        description="周期：daily（日线）| weekly（周线，读 gms_signal_trace_weekly；第一期仅 CN）",
    ),
    use_pagination: bool = Query(
        False,
        description="为 true 时对返回列表分页（仍先完成全量选股与组装，再截取当前页）；默认 false 保持与其它客户端兼容",
    ),
    page: int = Query(1, ge=1, description="分页页码，从 1 开始"),
    page_size: int = Query(100, ge=1, le=500, description="每页条数，默认 100"),
    token: Optional[str] = Depends(oauth2_scheme_optional),
    db: Session = Depends(get_db),
):
    """
    GMS 均值引力与动量突变策略选股（用户站只读预计算）。

    数据来源由 scope 决定：watchlist=当前用户自选股；gms_watchlist=管理端 GMS 观察股表（启用版本且 status=active）；
    industry_board=指定行业板块成分股；concept_board=指定概念板块成分股；cn/hk/etf=全市场对应品种。

    本接口强制只读 gms_signal_trace / snapshot，忽略 trace_only=false；缺失时返回 need_precompute，
    不在 HTTP 路径现算回填。现算写库仅日批 scheduled_precompute / 管理端补算入口。
    timeframe=weekly 时读周表，信号日为已收盘周周五标签。
    """
    if not _ensure_gms_imports():
        return JSONResponse(
            status_code=503,
            content={"success": False, "message": "GMS策略暂不可用", "data": []},
        )

    gms_timeframe = (timeframe or "daily").strip().lower()
    if gms_timeframe not in ("daily", "weekly"):
        gms_timeframe = "daily"

    try:
        from backend_core.config.config import is_etf_enabled
        if gms_timeframe == "weekly" and str(scope or "").strip().lower() in ("hk", "etf"):
            return JSONResponse(
                {
                    "success": True,
                    "data": [],
                    "total": 0,
                    "message": "GMS 周线第一期仅支持 A 股（CN）",
                    "timeframe": "weekly",
                    "scope": scope,
                }
            )
        if str(scope or "").strip().lower() == "etf" and not is_etf_enabled():
            return JSONResponse(
                {
                    "success": True,
                    "data": [],
                    "total": 0,
                    "search_date": (str(date).strip()[:10] if date else None),
                    "strategy_name": "GMS均值引力动量策略",
                    "scope": "etf",
                    "message": "ETF 功能已禁用（ENABLE_ETF=false）",
                    "enable_etf": False,
                    "paging": {
                        "enabled": use_pagination,
                        "page": 1,
                        "page_size": page_size if use_pagination else 0,
                        "total": 0,
                        "total_pages": 0,
                    },
                }
            )

        # 未传日期时，从行情/指标取最新可用日；周线再解析为已收盘周周五标签
        if date:
            try:
                datetime.strptime(str(date).strip()[:10], "%Y-%m-%d")
            except ValueError:
                raise HTTPException(status_code=400, detail="日期格式应为 YYYY-MM-DD")
            target_date = str(date).strip()[:10]
        else:
            try:
                from backend_api.models import MeanFrequencyResonanceIndicators, HistoricalQuotes, HistoricalQuotesHK
                from sqlalchemy import func
                candidates = []
                latest_hq_a = db.query(func.max(HistoricalQuotes.date)).scalar()
                if latest_hq_a:
                    d = latest_hq_a.strftime("%Y-%m-%d") if hasattr(latest_hq_a, "strftime") else str(latest_hq_a).strip()[:10]
                    candidates.append(d)
                latest_hq_hk = db.query(func.max(HistoricalQuotesHK.date)).scalar()
                if latest_hq_hk:
                    d = str(latest_hq_hk).strip()[:10]
                    candidates.append(d)
                if candidates:
                    target_date = max(candidates)
                    logger.info(f"GMS 使用历史行情表最近日期: {target_date}")
                else:
                    latest_ind = db.query(func.max(MeanFrequencyResonanceIndicators.date)).scalar()
                    if latest_ind:
                        target_date = str(latest_ind).strip()[:10]
                        logger.info(f"GMS 使用指标表最新日期: {target_date}")
                    else:
                        target_date = datetime.now().strftime("%Y-%m-%d")
                        logger.warning(f"GMS 无可用日期，使用当天: {target_date}")
            except Exception as e:
                target_date = datetime.now().strftime("%Y-%m-%d")
                logger.warning(f"GMS 获取最新日期失败: {e}，使用当天: {target_date}")

        if gms_timeframe == "weekly":
            from backend_core.strategies.gms.week_calendar import resolve_gms_week_end

            week_end = resolve_gms_week_end(db, target_date)
            if week_end:
                target_date = week_end
                logger.info("GMS 周线使用已收盘周: %s", target_date)
            else:
                logger.warning("GMS 周线无法解析已收盘周 as_of=%s", target_date)

        # A 股板块多选：空列表=不限；并集过滤（与 URT 一致）
        seg_list = _gms_normalize_cn_board_segment_query(cn_board_segment)
        seg_joined = ",".join(seg_list) if seg_list else ""
        seg_label = _gms_cn_board_seg_label(seg_list) if seg_list else ""

        stock_pool = None
        market = "all"
        resolved_industry_board_codes: Optional[List[str]] = None
        stock_pool_size = 0
        if code:
            resolved_code = _resolve_gms_stock_code_from_input(db, code)
            if not resolved_code:
                return JSONResponse(
                    {
                        "success": True,
                        "data": [],
                        "total": 0,
                        "search_date": target_date,
                        "strategy_name": "GMS均值引力动量策略",
                        "scope": "single",
                        "message": f"未找到与「{str(code).strip()}」匹配的股票，请检查代码或名称",
                        "paging": {
                            "enabled": use_pagination,
                            "page": 1,
                            "page_size": page_size if use_pagination else 0,
                            "total": 0,
                            "total_pages": 0,
                        },
                    }
                )
            stock_pool = [resolved_code]
            logger.info("GMS 单个股票查询: input=%s resolved=%s", code, resolved_code)
            market = "all"
        elif scope == "watchlist":
            if not token:
                raise HTTPException(status_code=401, detail="查看自选股需要登录")
            try:
                payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
                from backend_api.models import User
                if watchlist_user_id is not None:
                    if not payload.get("is_admin"):
                        raise HTTPException(status_code=403, detail="仅管理员可指定 watchlist_user_id")
                    user = db.query(User).filter(User.id == int(watchlist_user_id)).first()
                    if not user:
                        raise HTTPException(status_code=404, detail="指定用户不存在")
                else:
                    username = payload.get("sub")
                    if not username:
                        raise HTTPException(status_code=401, detail="无效的认证凭据")
                    user = db.query(User).filter(User.username == username).first()
                    if not user:
                        raise HTTPException(status_code=401, detail="用户不存在")
                watchlist_items = db.query(Watchlist).filter(Watchlist.user_id == user.id).all()
                if not watchlist_items:
                    return JSONResponse({
                        "success": True, "data": [], "total": 0,
                        "search_date": target_date, "strategy_name": "GMS均值引力动量策略",
                        "scope": "watchlist", "message": "您的自选股列表为空",
                        "paging": {
                            "enabled": use_pagination,
                            "page": 1,
                            "page_size": page_size if use_pagination else 0,
                            "total": 0,
                            "total_pages": 0,
                        },
                    })
                # 自选股代码归一化：与指标表一致（A 股 6 位、港股 5 位），便于匹配 mean_frequency_resonance_indicators
                stock_pool = list(
                    dict.fromkeys(_normalize_stock_code_for_gms_pool(item.stock_code) for item in watchlist_items)
                )
                stock_pool = [c for c in stock_pool if c]
                stock_pool_size = len(stock_pool)
                logger.info(f"GMS 数据来源=我的自选, 股票数={len(stock_pool)}")
                market = "all"
            except JWTError:
                raise HTTPException(status_code=401, detail="无效的认证凭据")
        elif scope == "gms_watchlist":
            from backend_api.models import GMSStrategyVersion, GMSStrategyVersionStock

            mraw = (gms_watchlist_market or "all").strip().lower()
            q_gms = (
                db.query(GMSStrategyVersionStock.stock_code)
                .join(GMSStrategyVersion, GMSStrategyVersion.id == GMSStrategyVersionStock.version_id)
                .filter(
                    GMSStrategyVersion.is_active == True,
                    func.lower(func.trim(func.coalesce(GMSStrategyVersionStock.status, ""))) == "active",
                )
            )
            if config_id is None:
                bound_ver = (
                    db.query(GMSStrategyVersion)
                    .filter(
                        GMSStrategyVersion.is_active == True,
                        GMSStrategyVersion.config_id.isnot(None),
                    )
                    .order_by(GMSStrategyVersion.id.asc())
                    .first()
                )
                if bound_ver and bound_ver.config_id:
                    config_id = int(bound_ver.config_id)
            if mraw in ("cn", "a"):
                q_gms = q_gms.filter(GMSStrategyVersionStock.market == "A")
            elif mraw in ("hk", "h"):
                q_gms = q_gms.filter(GMSStrategyVersionStock.market == "HK")
            rows_gms = q_gms.distinct().all()
            raw_codes = [str(r[0]).strip() for r in rows_gms if r[0] is not None and str(r[0]).strip()]
            stock_pool = list(dict.fromkeys(_normalize_stock_code_for_gms_pool(c) for c in raw_codes))
            stock_pool = [c for c in stock_pool if c]
            if not stock_pool:
                return JSONResponse(
                    {
                        "success": True,
                        "data": [],
                        "total": 0,
                        "search_date": target_date,
                        "strategy_name": "GMS均值引力动量策略",
                        "scope": "gms_watchlist",
                        "message": "GMS观察股列表为空（请在管理端「观察股管理」维护启用版本下的股票）",
                        "paging": {
                            "enabled": use_pagination,
                            "page": 1,
                            "page_size": page_size if use_pagination else 0,
                            "total": 0,
                            "total_pages": 0,
                        },
                    }
                )
            if seg_list:
                before = len(stock_pool)
                stock_pool = _gms_filter_stock_pool_by_board_segments(stock_pool, seg_list)
                if not stock_pool:
                    return JSONResponse(
                        {
                            "success": True,
                            "data": [],
                            "total": 0,
                            "search_date": target_date,
                            "strategy_name": "GMS均值引力动量策略",
                            "scope": "gms_watchlist",
                            "cn_board_segment": seg_joined or None,
                            "cn_board_segments": seg_list,
                            "message": f"GMS观察股在「{seg_label}」板块下无匹配股票",
                            "paging": {
                                "enabled": use_pagination,
                                "page": 1,
                                "page_size": page_size if use_pagination else 0,
                                "total": 0,
                                "total_pages": 0,
                            },
                        }
                    )
                logger.info(
                    "GMS 数据来源=GMS观察股 segments=%s market_filter=%s 股票数=%s->%s",
                    seg_list,
                    mraw,
                    before,
                    len(stock_pool),
                )
            stock_pool_size = len(stock_pool)
            market = "all"
            logger.info("GMS 数据来源=GMS观察股 market_filter=%s 股票数=%s", mraw, len(stock_pool))
        elif scope == "industry_board":
            from backend_api.models import IndustryBoardConstituent
            from backend_api.utils.bk_board_code import resolve_industry_board_codes

            bcodes = resolve_industry_board_codes(
                db, _normalize_gms_board_codes(industry_board_code)
            )
            resolved_industry_board_codes = bcodes
            if not bcodes:
                raw = _normalize_gms_board_codes(industry_board_code)
                raise HTTPException(
                    status_code=400,
                    detail=f"未找到行业板块：{('、'.join(raw) if raw else '请传 industry_board_code')}",
                )
            rows_ib = (
                db.query(IndustryBoardConstituent)
                .filter(IndustryBoardConstituent.board_code.in_(bcodes))
                .all()
            )
            raw_codes = [
                str(getattr(r, "stock_code", "") or "").strip()
                for r in rows_ib
                if getattr(r, "stock_code", None) is not None and str(getattr(r, "stock_code", "")).strip()
            ]
            stock_pool = list(dict.fromkeys(_normalize_stock_code_for_gms_pool(c) for c in raw_codes))
            stock_pool = [c for c in stock_pool if c]
            stock_pool_size = len(stock_pool)
            if not stock_pool:
                board_label = "、".join(bcodes)
                return JSONResponse(
                    {
                        "success": True,
                        "data": [],
                        "total": 0,
                        "search_date": target_date,
                        "strategy_name": "GMS均值引力动量策略",
                        "scope": "industry_board",
                        "industry_board_code": bcodes[0] if len(bcodes) == 1 else None,
                        "industry_board_codes": bcodes,
                        "message": f"行业板块「{board_label}」成分股为空（请在管理端维护板块成分股）",
                        "paging": {
                            "enabled": use_pagination,
                            "page": 1,
                            "page_size": page_size if use_pagination else 0,
                            "total": 0,
                            "total_pages": 0,
                        },
                    }
                )
            if seg_list:
                before = len(stock_pool)
                stock_pool = _gms_filter_stock_pool_by_board_segments(stock_pool, seg_list)
                stock_pool_size = len(stock_pool)
                if not stock_pool:
                    board_label = "、".join(bcodes)
                    return JSONResponse(
                        {
                            "success": True,
                            "data": [],
                            "total": 0,
                            "search_date": target_date,
                            "strategy_name": "GMS均值引力动量策略",
                            "scope": "industry_board",
                            "industry_board_code": bcodes[0] if len(bcodes) == 1 else None,
                            "industry_board_codes": bcodes,
                            "cn_board_segment": seg_joined or None,
                            "cn_board_segments": seg_list,
                            "message": f"行业板块「{board_label}」在「{seg_label}」下无匹配成分股",
                            "paging": {
                                "enabled": use_pagination,
                                "page": 1,
                                "page_size": page_size if use_pagination else 0,
                                "total": 0,
                                "total_pages": 0,
                            },
                        }
                    )
                logger.info(
                    "GMS 数据来源=行业板块 boards=%s segments=%s 股票数=%s->%s",
                    bcodes,
                    seg_list,
                    before,
                    len(stock_pool),
                )
            market = "cn"
            logger.info("GMS 数据来源=行业板块 boards=%s 股票数=%s", bcodes, len(stock_pool))
        elif scope == "concept_board":
            from backend_api.models import ConceptBoardConstituent

            bcodes = _normalize_gms_board_codes(concept_board_code, upper=True)
            if not bcodes:
                raise HTTPException(status_code=400, detail="scope=concept_board 时需传 concept_board_code")
            rows_cb = (
                db.query(ConceptBoardConstituent)
                .filter(ConceptBoardConstituent.board_code.in_(bcodes))
                .all()
            )
            raw_codes = [
                str(getattr(r, "stock_code", "") or "").strip()
                for r in rows_cb
                if getattr(r, "stock_code", None) is not None and str(getattr(r, "stock_code", "")).strip()
            ]
            stock_pool = list(dict.fromkeys(_normalize_stock_code_for_gms_pool(c) for c in raw_codes))
            stock_pool = [c for c in stock_pool if c]
            stock_pool_size = len(stock_pool)
            if not stock_pool:
                board_label = "、".join(bcodes)
                return JSONResponse(
                    {
                        "success": True,
                        "data": [],
                        "total": 0,
                        "search_date": target_date,
                        "strategy_name": "GMS均值引力动量策略",
                        "scope": "concept_board",
                        "concept_board_code": bcodes[0] if len(bcodes) == 1 else None,
                        "concept_board_codes": bcodes,
                        "message": f"概念板块「{board_label}」成分股为空（请在管理端维护板块成分股）",
                        "paging": {
                            "enabled": use_pagination,
                            "page": 1,
                            "page_size": page_size if use_pagination else 0,
                            "total": 0,
                            "total_pages": 0,
                        },
                    }
                )
            if seg_list:
                before = len(stock_pool)
                stock_pool = _gms_filter_stock_pool_by_board_segments(stock_pool, seg_list)
                stock_pool_size = len(stock_pool)
                if not stock_pool:
                    board_label = "、".join(bcodes)
                    return JSONResponse(
                        {
                            "success": True,
                            "data": [],
                            "total": 0,
                            "search_date": target_date,
                            "strategy_name": "GMS均值引力动量策略",
                            "scope": "concept_board",
                            "concept_board_code": bcodes[0] if len(bcodes) == 1 else None,
                            "concept_board_codes": bcodes,
                            "cn_board_segment": seg_joined or None,
                            "cn_board_segments": seg_list,
                            "message": f"概念板块「{board_label}」在「{seg_label}」下无匹配成分股",
                            "paging": {
                                "enabled": use_pagination,
                                "page": 1,
                                "page_size": page_size if use_pagination else 0,
                                "total": 0,
                                "total_pages": 0,
                            },
                        }
                    )
                logger.info(
                    "GMS 数据来源=概念板块 boards=%s segments=%s 股票数=%s->%s",
                    bcodes,
                    seg_list,
                    before,
                    len(stock_pool),
                )
            market = "cn"
            logger.info("GMS 数据来源=概念板块 boards=%s 股票数=%s", bcodes, len(stock_pool))
        elif scope == "cn":
            market = "cn"
            if seg_list:
                stock_pool = _gms_cn_stock_pool_by_board_segments(db, target_date, seg_list)
                stock_pool_size = len(stock_pool)
                if not stock_pool:
                    return JSONResponse(
                        {
                            "success": True,
                            "data": [],
                            "total": 0,
                            "search_date": target_date,
                            "strategy_name": "GMS均值引力动量策略",
                            "scope": "cn",
                            "cn_board_segment": seg_joined or None,
                            "cn_board_segments": seg_list,
                            "message": f"A股「{seg_label}」在 {target_date} 行情池中无可用股票",
                            "paging": {
                                "enabled": use_pagination,
                                "page": 1,
                                "page_size": page_size if use_pagination else 0,
                                "total": 0,
                                "total_pages": 0,
                            },
                        }
                    )
                logger.info("GMS 数据来源=全部A股 segments=%s 股票数=%s", seg_list, len(stock_pool))
        elif scope == "hk":
            market = "hk"
        elif scope == "etf":
            market = "etf"
        else:
            market = "all"

        config_mgr = GMSConfigManagerCls()
        resolved_config_id = config_mgr.resolve_config_id(
            config_id, timeframe=gms_timeframe
        )
        config = config_mgr.get_config(resolved_config_id) if GMS_AVAILABLE else {}
        gms_config_meta = _gms_strategy_config_meta(config_mgr, resolved_config_id, config) if GMS_AVAILABLE else {}
        # 以前端传入参数覆盖 config（前后端共用同一套参数）
        if accumulation_fz_min is not None:
            config.setdefault("scoring", {})["accumulation_fz_min"] = accumulation_fz_min
        if balance_ratio_max is not None:
            config.setdefault("scoring", {})["balance_ratio_max"] = balance_ratio_max
        if volume_ratio_min is not None:
            config.setdefault("scoring", {})["momentum_volume_ratio_min"] = volume_ratio_min
        if watch_threshold is not None:
            config.setdefault("scoring", {})["watch_threshold"] = watch_threshold
        if alert_threshold is not None:
            config.setdefault("scoring", {})["alert_threshold"] = alert_threshold
        if ratio_d20_max is not None:
            config.setdefault("left_buy", {})["ratio_d20_abs_max"] = ratio_d20_max
        if volume_ratio_max is not None:
            config.setdefault("left_buy", {})["volume_ratio_max"] = volume_ratio_max
        if left_buy_min_accumulation is not None:
            config.setdefault("left_buy", {})["min_accumulation_score"] = left_buy_min_accumulation
        if overbought_ratio is not None:
            config.setdefault("exit", {})["overbought_ratio"] = overbought_ratio
        if volume_ratio_min is not None:
            config.setdefault("right_buy", {})["volume_ratio_min"] = volume_ratio_min
        if accumulation_s_threshold is not None:
            config.setdefault("scoring", {})["accumulation_s_threshold"] = accumulation_s_threshold
        if accumulation_a_threshold is not None:
            config.setdefault("scoring", {})["accumulation_a_threshold"] = accumulation_a_threshold
        if momentum_full_threshold is not None:
            config.setdefault("scoring", {})["momentum_full_threshold"] = momentum_full_threshold
        if momentum_batch_threshold is not None:
            config.setdefault("scoring", {})["momentum_batch_threshold"] = momentum_batch_threshold
        if instant_deviation_stable_days is not None:
            config.setdefault("scoring", {})["instant_deviation_stable_days"] = instant_deviation_stable_days
        if weight_acc_fz is not None:
            config.setdefault("scoring", {})["weight_acc_fz"] = weight_acc_fz
        if weight_acc_balance is not None:
            config.setdefault("scoring", {})["weight_acc_balance"] = weight_acc_balance
        if weight_acc_volume is not None:
            config.setdefault("scoring", {})["weight_acc_volume"] = weight_acc_volume
        if weight_mom_ratio_d1 is not None:
            config.setdefault("scoring", {})["weight_mom_ratio_d1"] = weight_mom_ratio_d1
        if weight_mom_deviation is not None:
            config.setdefault("scoring", {})["weight_mom_deviation"] = weight_mom_deviation
        if weight_mom_volume is not None:
            config.setdefault("scoring", {})["weight_mom_volume"] = weight_mom_volume
        max_results = limit or 10000

        scope_key = build_scope_key(
            scope,
            cn_board_segment=(
                seg_joined or None
                if scope in ("cn", "gms_watchlist", "industry_board", "concept_board")
                else None
            ),
            industry_board_codes=industry_board_code if scope == "industry_board" else None,
            concept_board_codes=concept_board_code if scope == "concept_board" else None,
            gms_watchlist_market=gms_watchlist_market if scope == "gms_watchlist" else None,
        )
        # 用户站选股强制只读：忽略 Query trace_only=false，禁止 HTTP 现算与 snapshot 回写。
        eff_trace_only = True
        param_hash = build_param_hash(
            {
                "min_score": min_score,
                "exclude_st": exclude_st,
                "left_buy_min_accumulation": left_buy_min_accumulation,
                "trace_only": eff_trace_only,
                "config_id": resolved_config_id,
                "industry_board_codes": sorted(industry_board_code) if industry_board_code else None,
                "concept_board_codes": sorted(concept_board_code) if concept_board_code else None,
            }
        )
        snapshot_results = None
        if use_snapshot and not code and scope in ("cn", "hk", "etf", "all", "industry_board", "concept_board"):
            snapshot_results = load_snapshot(db, target_date, resolved_config_id, scope_key, param_hash)

        # 在 executor 内使用独立 Session，避免请求的 db 跨线程或已关闭导致 "identity map is no longer valid"
        def _run_gms(
            _target_date: str,
            _config: dict,
            _config_id: int,
            _min_score: float,
            _max_results: int,
            _trace_only: bool,
            _exclude_st: bool,
        ):
            session = SessionLocal()
            try:
                gms_if = GMSFrontendInterface(
                    session, _config, config_id=_config_id, timeframe=gms_timeframe
                )
                gms_if.set_selection_config(min_score=_min_score, max_results=_max_results)
                return gms_if.get_selection_results(
                    _target_date,
                    stock_pool,
                    market,
                    trace_only=_trace_only,
                    return_meta=True,
                    exclude_st=_exclude_st,
                )
            finally:
                session.close()

        loop = asyncio.get_event_loop()
        gms_meta: dict = dict(gms_config_meta)
        if snapshot_results is not None:
            selection_results = snapshot_results
            gms_meta_run = enrich_trace_meta(
                {
                    "from_snapshot": True,
                    "from_trace_count": len(snapshot_results),
                    "computed_count": 0,
                    "requested_count": len(snapshot_results),
                    "trace_complete": True,
                    "config_id": resolved_config_id,
                    "cache_layer": "snapshot",
                    "trace_only": True,
                    "need_precompute": False,
                }
            )
        else:
            selection_results, gms_meta_run = await asyncio.wait_for(
                loop.run_in_executor(
                    None,
                    lambda: _run_gms(
                        target_date, config, resolved_config_id, min_score, max_results, eff_trace_only, exclude_st
                    ),
                ),
                timeout=GMS_SCREENING_TIMEOUT,
            )
        gms_meta.update(gms_meta_run or {})
        gms_meta["trace_only"] = True
        gms_meta = enrich_trace_meta(gms_meta)
        note_screening_request(gms_meta, timed_out=False)
        if use_snapshot and snapshot_results is None and selection_results and not eff_trace_only:
            save_snapshot(db, target_date, resolved_config_id, scope_key, param_hash, selection_results)

        # 当指定日期无数据时，回退到指标表最新可用日期
        user_specified_date = bool(date)
        fallback_used = False
        if not selection_results and user_specified_date and stock_pool:
            try:
                from backend_api.models import MeanFrequencyResonanceIndicators
                from sqlalchemy import func
                fallback_date = db.query(func.max(MeanFrequencyResonanceIndicators.date)).scalar()
                if fallback_date:
                    fallback_date_str = str(fallback_date).strip()[:10]
                    if fallback_date_str != target_date:
                        logger.info(f"GMS 所选日期 {target_date} 无数据，回退到指标表最新日期 {fallback_date_str}")
                        selection_results, gms_meta_fb = await asyncio.wait_for(
                            loop.run_in_executor(
                                None,
                                lambda: _run_gms(
                                    fallback_date_str,
                                    config,
                                    resolved_config_id,
                                    min_score,
                                    max_results,
                                    eff_trace_only,
                                    exclude_st,
                                ),
                            ),
                            timeout=GMS_SCREENING_TIMEOUT,
                        )
                        gms_meta.update(gms_meta_fb or {})
                        gms_meta["trace_only"] = True
                        gms_meta = enrich_trace_meta(gms_meta)
                        target_date = fallback_date_str
                        fallback_used = bool(selection_results)
            except Exception as e:
                logger.warning(f"GMS 回退日期失败: {e}")

        if not selection_results:
            if gms_timeframe == "weekly":
                msg = (
                    f"周线信号日 {target_date} 暂无预计算结果"
                    "（请确认已跑 gms_signals_weekly_cn，且参数版本为周线标准版）"
                )
            elif user_specified_date:
                msg = f"所选日期 {target_date} 暂无指标数据"
            else:
                msg = ""
            return JSONResponse({
                "success": True,
                "data": [],
                "total": 0,
                "search_date": target_date,
                "strategy_name": "GMS均值引力动量策略",
                "message": msg,
                "timeframe": gms_timeframe,
                "gms_trace_meta": gms_meta,
                "trace_only": True,
                "paging": {
                    "enabled": use_pagination,
                    "page": 1,
                    "page_size": page_size if use_pagination else 0,
                    "total": 0,
                    "total_pages": 0,
                },
            })

        from backend_api.models import HistoricalQuotes, HistoricalQuotesHK
        from sqlalchemy import func

        stock_codes = [str(r["symbol"]).strip() for r in selection_results]
        code_to_gms_mt = {str(r["symbol"]).strip(): r.get("market_type") for r in selection_results}
        # 6 位：沪深京 A 股（含北交所 43/83/87/88/92 等），均从 A 股行情/基本信息表取数
        from backend_api.utils.cn_listed_board_filter import is_cn_listed_equity_code

        cn_codes = [c for c in stock_codes if c and is_cn_listed_equity_code(c)]
        cn_code_set = set(cn_codes)
        hk_codes = [c for c in stock_codes if c and c not in cn_codes]

        # 从历史行情表获取最近交易日收盘价（A股、港股分别查）
        hist_quotes_a = {}
        hist_quotes_hk = {}
        if cn_codes:
            latest_date_a = db.query(func.max(HistoricalQuotes.date)).scalar()
            if latest_date_a:
                quotes_a = db.query(HistoricalQuotes).filter(
                    HistoricalQuotes.code.in_(cn_codes),
                    HistoricalQuotes.date == latest_date_a,
                ).all()
                hist_quotes_a = {q.code: q for q in quotes_a}
        if hk_codes:
            latest_date_hk_row = db.query(func.max(HistoricalQuotesHK.date)).scalar()
            latest_date_hk = str(latest_date_hk_row).strip()[:10] if latest_date_hk_row else None
            if latest_date_hk:
                quotes_hk = db.query(HistoricalQuotesHK).filter(
                    HistoricalQuotesHK.code.in_(hk_codes),
                    HistoricalQuotesHK.date == latest_date_hk,
                ).all()
                hist_quotes_hk = {q.code: q for q in quotes_hk}

        results_data = []
        def _normalize_buy_type(raw_buy_type, left_signal, right_signal):
            """
            统一买点类型展示，避免历史 trace 脏值导致前端显示异常。
            优先按信号位判定，其次兼容旧值映射。
            """
            if left_signal:
                return "左侧"
            if right_signal:
                return "右侧"
            s = str(raw_buy_type or "").strip().lower()
            if s in ("左侧", "left", "left_buy", "leftbuy"):
                return "左侧"
            if s in ("右侧", "right", "right_buy", "rightbuy"):
                return "右侧"
            # 兼容历史值：如“左侧买入/右侧买入/left entry/right entry”等
            if ("左侧" in s) or ("left" in s):
                return "左侧"
            if ("右侧" in s) or ("right" in s):
                return "右侧"
            return "--"

        name_map = _batch_resolve_gms_stock_names(
            db,
            [
                (str(r["symbol"]).strip(), r.get("market_type"))
                for r in selection_results
                if r.get("symbol") is not None
            ],
        )

        for r in selection_results:
            code = str(r["symbol"]).strip()
            name = name_map.get(code) or f"股票{code}"

            current_price = r.get("d") or 0
            change_percent = None
            quote = hist_quotes_a.get(code) or hist_quotes_hk.get(code)
            if quote and hasattr(quote, "close") and quote.close is not None:
                current_price = float(quote.close)
            if quote and hasattr(quote, "change_percent") and quote.change_percent is not None:
                change_percent = float(quote.change_percent)

            st = r.get("score_total")
            signal_strength = (float(st) / 100.0) if st is not None and st > 0 else (r.get("signal_strength") or 0.0)
            left_signal = bool(r.get("left_buy_signal", False))
            right_signal = bool(r.get("right_buy_signal", False))
            buy_type_text = _normalize_buy_type(r.get("buy_type"), left_signal, right_signal)
            _sd = r.get("score_detail") if isinstance(r.get("score_detail"), dict) else {}
            _st = _sd.get("structure") if isinstance(_sd.get("structure"), dict) else {}
            results_data.append({
                "symbol": code,
                "code": code,
                "name": name,
                "signal_date": target_date,
                "score_total": r["score_total"],
                "score_accumulation": r.get("score_accumulation"),
                "score_momentum": r.get("score_momentum"),
                "accumulation_grade": r.get("accumulation_grade", ""),
                "momentum_grade": r.get("momentum_grade", ""),
                "signal_strength": signal_strength,
                "buy_type": buy_type_text,
                "current_price": current_price,
                "ratio_d20": r.get("ratio_d20"),
                "ratio_d1": r.get("ratio_d1"),
                "ratio_d": r.get("ratio_d"),
                "fz_ratio": r.get("fz_ratio"),
                "delta": r.get("delta"),
                "falling_days": r.get("falling_days"),
                "rising_days": r.get("rising_days"),
                "d_ma20": r.get("d"),
                "avg_volume_20d": r.get("avg_volume_20d"),
                "current_volume": r.get("current_volume"),
                "ratio_relative": (r.get("delta") / r.get("d")) if r.get("delta") is not None and r.get("d") is not None and r.get("d") != 0 else None,
                "current_change_percent": change_percent if change_percent is not None else 0.0,
                "score_detail": r.get("score_detail", {}),
                "left_buy_signal": left_signal,
                "right_buy_signal": right_signal,
                "sell_signal": r.get("sell_signal", False),
                "risk_tags": r.get("risk_tags") or [],
                "role_tags": [],
                # KDE 支撑/阻力（与 URT 同口径；优先顶层，其次 score_detail.structure）
                "nearest_support": r.get("nearest_support", _st.get("nearest_support")),
                "nearest_resistance": r.get("nearest_resistance", _st.get("nearest_resistance")),
                "support_levels": r.get("support_levels") or _st.get("support_levels") or [],
                "resistance_levels": r.get("resistance_levels") or _st.get("resistance_levels") or [],
            })

        if scope in ("industry_board", "concept_board"):
            try:
                from backend_api.utils.board_code_source import DEFAULT_BOARD_CODE_SOURCE
                from backend_core.board_roles.service import (
                    enrich_screening_results_with_role_tags,
                )

                _role_src = board_code_source or DEFAULT_BOARD_CODE_SOURCE
                if scope == "industry_board":
                    _role_codes = resolved_industry_board_codes or _normalize_gms_board_codes(
                        industry_board_code
                    )
                    enrich_screening_results_with_role_tags(
                        db,
                        results_data,
                        board_type="industry",
                        board_codes=_role_codes or [],
                        board_code_source=_role_src,
                    )
                else:
                    _role_codes = _normalize_gms_board_codes(concept_board_code)
                    enrich_screening_results_with_role_tags(
                        db,
                        results_data,
                        board_type="concept",
                        board_codes=_role_codes or [],
                        board_code_source=_role_src,
                    )
            except Exception as _role_ex:
                logger.warning("GMS 挂载板块 role_tags 失败: %s", _role_ex)

        # 兜底补全：避免前端出现“有信号但 Δ/F/Z/d 全空白 / 得分明细为空”
        # 仅对缺失关键字段的条目补全，且尽量不增加全市场的额外负担
        _gms_score_fb_used = 0
        for item in results_data:
            need_fill = (
                item.get("delta") is None
                or item.get("d_ma20") is None
                or item.get("rising_days") is None
                or item.get("falling_days") is None
                or item.get("ratio_d") is None
                or item.get("avg_volume_20d") is None
                or item.get("current_volume") is None
            )
            _sym = str(item.get("symbol") or "").strip()
            _gmt = code_to_gms_mt.get(_sym)
            if _gmt in ("CN", "HK", "ETF"):
                mt = _gmt
            else:
                mt = _fallback_gms_indicator_market_type(_sym, scope, cn_code_set)
            if need_fill:
                fallback = _fill_gms_indicator_fallback(db, item.get("symbol"), target_date, mt)
                if fallback:
                    # 仅填空字段，不覆盖已有值
                    for k, v in fallback.items():
                        if item.get(k) is None and v is not None:
                            item[k] = v
                    # ratio_relative 如果仍为空且可算则补
                    if item.get("ratio_relative") is None:
                        try:
                            if item.get("delta") is not None and item.get("d_ma20") not in (None, 0):
                                item["ratio_relative"] = float(item["delta"]) / float(item["d_ma20"])
                        except Exception:
                            pass

            sd = item.get("score_detail")
            # 兼容历史 trace：
            # 1) score_detail 为空/全空；
            # 2) 关键细项缺失（前端“计算指标细项”依赖这几个键）
            # 注意：仅缺 ma60_d 不触发整行重算（全市场 N 次极慢）；由明细面板可选展示。
            score_detail_empty = (
                not isinstance(sd, dict)
                or len(sd) == 0
                or all(v is None or v == "" for v in sd.values())
            )
            score_detail_missing_keys = False
            _mechanism = (config.get("scoring") or {}).get("mechanism") or "tiered_dual_max"
            if isinstance(sd, dict):
                required_keys = ("ratio_d", "avg_volume_20d", "current_volume")
                for k in required_keys:
                    if sd.get(k) is None or sd.get(k) == "":
                        score_detail_missing_keys = True
                        break
                if _mechanism == "tiered_dual_penalty" and sd.get("score_penalty_deduction") is None:
                    score_detail_missing_keys = True

            # 快照/完整 trace 命中时限制得分兜底：空明细必补；仅缺字段时最多 30 条，避免全市场逐只重算
            _cache_layer = str((gms_meta or {}).get("cache_layer") or "")
            _do_score_fallback = False
            if score_detail_empty or score_detail_missing_keys:
                if score_detail_empty or _cache_layer not in ("snapshot", "trace"):
                    _do_score_fallback = True
                elif _gms_score_fb_used < 30:
                    _gms_score_fb_used += 1
                    _do_score_fallback = True

            if _do_score_fallback:
                score_fallback = _fill_gms_score_fallback(db, item.get("symbol"), target_date, mt, config)
                if score_fallback:
                    # 兜底重算得分时保留已有 KDE structure（兜底函数本身不写 structure）
                    _prev_sd = item.get("score_detail") if isinstance(item.get("score_detail"), dict) else {}
                    _prev_st = (
                        _prev_sd.get("structure")
                        if isinstance(_prev_sd.get("structure"), dict)
                        else None
                    )
                    for k, v in score_fallback.items():
                        if k == "score_detail":
                            new_sd = dict(v) if isinstance(v, dict) else {}
                            if _prev_st and not isinstance(new_sd.get("structure"), dict):
                                new_sd["structure"] = _prev_st
                            item["score_detail"] = new_sd
                            # 同步综合总分与信号强度，确保与 score_detail 一致（避免 trace 中 score_total=0 导致信号强度为 0）
                            sd_total = new_sd.get("score_total")
                            if sd_total is not None:
                                item["score_total"] = sd_total
                                item["signal_strength"] = float(sd_total) / 100.0 if float(sd_total) > 0 else 0.0
                        elif k in (
                            "left_buy_signal",
                            "right_buy_signal",
                            "sell_signal",
                            "buy_type",
                        ):
                            # 得分兜底已按当前配置重算，同步买点/卖点，避免「明细 100 分但标签仍为 trace 旧值」
                            item[k] = v
                        elif item.get(k) is None:
                            item[k] = v
                    item["buy_type"] = _normalize_buy_type(
                        None,
                        bool(item.get("left_buy_signal")),
                        bool(item.get("right_buy_signal")),
                    )

            item["score_detail"] = _inject_gms_score_detail_meta(item.get("score_detail"), gms_config_meta)
            # 兜底/注入后再次展平 structure，保证列表列有值
            _sd_final = item.get("score_detail") if isinstance(item.get("score_detail"), dict) else {}
            _st_final = _sd_final.get("structure") if isinstance(_sd_final.get("structure"), dict) else {}
            if _st_final:
                if item.get("nearest_support") is None:
                    item["nearest_support"] = _st_final.get("nearest_support")
                if item.get("nearest_resistance") is None:
                    item["nearest_resistance"] = _st_final.get("nearest_resistance")
                if not item.get("support_levels"):
                    item["support_levels"] = list(_st_final.get("support_levels") or [])
                if not item.get("resistance_levels"):
                    item["resistance_levels"] = list(_st_final.get("resistance_levels") or [])

        from backend_api.gms_trade_observe_routes import (
            _normalize_code as _gms_industry_norm_code,
            batch_resolve_industries_by_pairs,
        )

        _gms_industry_pairs: List[tuple[str, str]] = []
        for item in results_data:
            code = str(item.get("symbol") or item.get("code") or "").strip()
            if not code:
                continue
            mt = code_to_gms_mt.get(code)
            if mt not in ("CN", "HK", "ETF"):
                mt = _fallback_gms_indicator_market_type(code, scope, cn_code_set)
            market = "HK" if mt == "HK" else "CN"
            _gms_industry_pairs.append((market, code))
        _gms_industry_map = batch_resolve_industries_by_pairs(db, _gms_industry_pairs)
        for item in results_data:
            code = str(item.get("symbol") or item.get("code") or "").strip()
            if not code:
                item["industry"] = None
                continue
            mt = code_to_gms_mt.get(code)
            if mt not in ("CN", "HK", "ETF"):
                mt = _fallback_gms_indicator_market_type(code, scope, cn_code_set)
            market = "HK" if mt == "HK" else "CN"
            item["market"] = market
            item["industry"] = _gms_industry_map.get((market, _gms_industry_norm_code(code)))

        # 主行业板共振：斜率/涨跌旁证 + board_weak 软减分（资金流字段预留）
        try:
            from backend_api.utils.board_code_source import DEFAULT_BOARD_CODE_SOURCE
            from backend_core.strategies.gms.board_resonance import (
                enrich_results_with_board_resonance,
            )

            _br_src = board_code_source or DEFAULT_BOARD_CODE_SOURCE
            enrich_results_with_board_resonance(
                db,
                results_data,
                config=config,
                end_date=target_date,
                board_code_source=_br_src,
            )
        except Exception as _br_ex:
            logger.warning("GMS 行业板共振 enrich 失败: %s", _br_ex)

        # 实战漏斗精选过滤（在板块共振/闸门富集之后、分页之前执行，确保分页与导出口径一致）
        _bt_filter = str(buy_type_filter or "").strip().lower()
        if _bt_filter in ("buy_only", "left", "right") or exclude_high_risk or only_alloc_board or (min_score and float(min_score) > 0):
            _high_risk_penalty_ids = {"right_buy_main_outflow", "board_gate_avoid", "weekly_smc_bear"}
            _filtered_rows = []
            for _row in results_data:
                if min_score and float(min_score) > 0:
                    _st_val = _row.get("score_total")
                    if _st_val is None or float(_st_val) < float(min_score):
                        continue
                if _bt_filter:
                    _is_l = bool(_row.get("left_buy_signal")) or str(_row.get("buy_type") or "") == "左侧"
                    _is_r = bool(_row.get("right_buy_signal")) or str(_row.get("buy_type") or "") == "右侧"
                    if _bt_filter == "buy_only" and not (_is_l or _is_r):
                        continue
                    if _bt_filter == "left" and not _is_l:
                        continue
                    if _bt_filter == "right" and not _is_r:
                        continue
                if exclude_high_risk:
                    _sd = _row.get("score_detail") if isinstance(_row.get("score_detail"), dict) else {}
                    _pens = _sd.get("penalties") if isinstance(_sd.get("penalties"), list) else []
                    _pen_ids = {str(p.get("id") or "") for p in _pens if isinstance(p, dict) and p.get("applied", True)}
                    if _pen_ids & _high_risk_penalty_ids:
                        continue
                    _rtags = _row.get("risk_tags") if isinstance(_row.get("risk_tags"), list) else []
                    _rtag_ids = {
                        str(t.get("id") if isinstance(t, dict) else t or "").strip()
                        for t in _rtags
                    }
                    if _rtag_ids & {
                        "penalty_right_buy_main_outflow",
                        "penalty_board_gate_avoid",
                        "board_gate_avoid",
                        "weekly_smc_bear",
                        "penalty_weekly_smc_bear",
                    }:
                        continue
                    _bg_short = str(_row.get("board_gate_short_state") or "").strip().lower()
                    if _bg_short == "avoid":
                        continue
                if only_alloc_board:
                    _bg_short = str(_row.get("board_gate_short_state") or "").strip().lower()
                    if _bg_short:
                        if _bg_short != "alloc":
                            continue
                    elif _row.get("board_weak") is True:
                        continue
                _filtered_rows.append(_row)
            results_data = _filtered_rows

        observe_code_keys: set[str] = set()
        formal_trade_code_keys: set[str] = set()
        if token:
            try:
                from backend_api.models import User
                from backend_api.gms_trade_observe_routes import list_user_trade_observe_code_keys
                from backend_api.gms_formal_trade_routes import list_user_formal_trade_code_keys

                payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
                username = payload.get("sub")
                if username:
                    observe_user = db.query(User).filter(User.username == username).first()
                    if observe_user:
                        uid = int(observe_user.id)
                        observe_code_keys = set(
                            list_user_trade_observe_code_keys(db, uid)
                        )
                        formal_trade_code_keys = set(
                            list_user_formal_trade_code_keys(db, uid)
                        )
            except (JWTError, Exception):
                observe_code_keys = set()
                formal_trade_code_keys = set()
        observed_code_keys = observe_code_keys | formal_trade_code_keys
        for item in results_data:
            code = str(item.get("symbol") or item.get("code") or "").strip()
            if not code:
                item["in_trade_observe"] = False
                continue
            mt = item.get("market")
            if not mt:
                mt = code_to_gms_mt.get(code)
                if mt not in ("CN", "HK", "ETF"):
                    mt = _fallback_gms_indicator_market_type(code, scope, cn_code_set)
                mt = "HK" if mt == "HK" else "CN"
                item["market"] = mt
            market = "HK" if str(mt).upper() == "HK" else "CN"
            key = f"{market}:{_gms_industry_norm_code(code)}"
            item["in_trade_observe"] = key in observed_code_keys

        # 按信号强度由高到低排列
        def _gms_signal_sort_key(x):
            s = x.get("signal_strength")
            if s is not None:
                return float(s)
            st = x.get("score_total")
            return (float(st) / 100.0) if st is not None else 0.0
        results_data.sort(key=_gms_signal_sort_key, reverse=True)

        total_all = len(results_data)
        page_eff = 1
        total_pages = 0
        if use_pagination:
            total_pages = max(1, math.ceil(total_all / page_size)) if page_size and total_all > 0 else (0 if total_all == 0 else 1)
            page_eff = min(max(1, page), total_pages) if total_pages > 0 else 1
            start_idx = (page_eff - 1) * page_size
            results_data = results_data[start_idx : start_idx + page_size]
        else:
            total_pages = 1 if total_all > 0 else 0
            page_eff = 1

        # 分页/截取后：对仍缺 structure 的行补算 KDE（覆盖 snapshot 快路径与旧 trace）
        try:
            from backend_core.strategies.gms.frontend_interface import enrich_results_with_structure

            _st_cap = None
            if not code and not use_pagination and len(results_data) > 300:
                _st_cap = int(os.getenv("GMS_STRUCTURE_ENRICH_MAX", "300"))
            enrich_results_with_structure(
                db,
                results_data,
                config,
                date=target_date,
                config_id=resolved_config_id,
                persist=True,
                max_items=_st_cap,
            )
        except Exception as _st_e:
            logger.warning("GMS 选股结果 structure 补算跳过: %s", _st_e)

        resp = {
            "success": True,
            "data": results_data,
            "total": total_all,
            "search_date": target_date,
            "strategy_name": "GMS均值引力动量策略",
            "parameters": {
                "limit": limit or "无限制",
                "min_score": min_score,
                "scope": scope,
                "stock_pool_size": stock_pool_size,
                "industry_board_code": (
                    resolved_industry_board_codes[0]
                    if scope == "industry_board" and resolved_industry_board_codes
                    else None
                ),
                "industry_board_codes": (
                    resolved_industry_board_codes
                    if scope == "industry_board"
                    else None
                ),
                "concept_board_code": (
                    _normalize_gms_board_codes(concept_board_code, upper=True)[0]
                    if scope == "concept_board" and _normalize_gms_board_codes(concept_board_code, upper=True)
                    else None
                ),
                "concept_board_codes": (
                    _normalize_gms_board_codes(concept_board_code, upper=True)
                    if scope == "concept_board"
                    else None
                ),
                "exclude_st": exclude_st,
                "cn_board_segment": (
                    seg_joined or None
                    if scope in ("cn", "gms_watchlist", "industry_board", "concept_board")
                    else None
                ),
                "cn_board_segments": (
                    list(seg_list)
                    if scope in ("cn", "gms_watchlist", "industry_board", "concept_board")
                    and seg_list
                    else None
                ),
                "use_pagination": use_pagination,
                "page": page_eff,
                "page_size": page_size if use_pagination else total_all,
            },
            "gms_trace_meta": gms_meta,
            "trace_only": True,
            "paging": {
                "enabled": use_pagination,
                "page": page_eff,
                "page_size": page_size if use_pagination else total_all,
                "total": total_all,
                "total_pages": total_pages,
            },
        }
        if fallback_used and user_specified_date:
            resp["message"] = f"所选日期无指标数据，已使用最新可用日期 {target_date}"
        return JSONResponse(resp)
    except HTTPException:
        raise
    except asyncio.TimeoutError:
        note_screening_request(timed_out=True)
        record_job_run(
            db,
            "screening_timeout",
            "failed",
            trade_date=target_date if "target_date" in dir() else None,
            message=f"scope={scope}",
            meta={"timeout_sec": GMS_SCREENING_TIMEOUT},
        )
        logger.warning(f"GMS 选股超时({GMS_SCREENING_TIMEOUT}s)，scope={scope}")
        raise HTTPException(
            status_code=504,
            detail=f"GMS选股计算超时（超过{GMS_SCREENING_TIMEOUT}秒），请缩小范围或稍后重试",
        )
    except Exception as e:
        logger.error(f"GMS 策略选股失败: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"GMS策略选股失败: {str(e)}")


# 调试：打印路由对象中的所有路由
print(f"[DEBUG] router.routes count: {len(router.routes)}")
for route in router.routes:
    if hasattr(route, 'path'):
        print(f"[DEBUG] route path: {route.path}, methods: {getattr(route, 'methods', None)}")


@router.get("/cyb-midline-strategy")
async def get_cyb_midline_strategy(
    months: int = Query(4, ge=3, le=4, description="查询月数（3-4个月）"),
    db: Session = Depends(get_db)
):
    """
    创业板中线选股策略
    
    股票范围:
    - 创业板股票（代码以3开头）
    - 自动排除ST股票（包括ST、*ST、S*ST等所有ST类股票）
    
    策略条件：
    1. 第一个涨停（涨幅>=9.8%）
    2. 第一次回调不跌穿涨停底部
    3. 第二次上涨突破第一个涨停高点
    4. 中间有向上跳空和揉搓线
    5. 当前均线多头排列（MA5>MA10>MA20）
    
    Args:
        months: 查询月数，默认4个月
        db: 数据库会话
    
    Returns:
        符合条件的股票列表
    """
    try:
        logger.info(f"开始执行创业板中线选股策略，查询月数: {months}")
        
        from .stock_screening import StockScreeningStrategy

        # 执行选股策略
        results = StockScreeningStrategy.screening_cyb_midline_strategy(db, months=months)
        
        logger.info(f"选股策略执行完成，找到 {len(results)} 只符合条件的股票")
        
        return JSONResponse({
            "success": True,
            "data": results,
            "total": len(results),
            "search_date": datetime.now().strftime("%Y-%m-%d"),
            "months": months,
            "strategy_name": "创业板中线选股策略"
        })
        
    except Exception as e:
        logger.error(f"执行选股策略失败: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"选股策略执行失败: {str(e)}"
        )


@router.get("/parking-apron-strategy")
async def get_parking_apron_strategy(
    db: Session = Depends(get_db)
):
    """
    停机坪选股策略
    
    策略条件：
    1. 最近15日有涨幅大于9.5%，且必须是放量上涨
    2. 紧接的下个交易日必须高开，收盘价必须上涨，且与开盘价不能大于等于相差3%
    3. 接下2、3个交易日必须高开，收盘价必须上涨，且与开盘价不能大于等于相差3%，且每天涨跌幅在5%间
    
    Args:
        db: 数据库会话
    
    Returns:
        符合条件的股票列表
    """
    try:
        logger.info("开始执行停机坪选股策略")
        
        # 执行选股策略
        from .stock_screening import StockScreeningStrategy
        results = StockScreeningStrategy.screening_parking_apron_strategy(db)
        
        logger.info(f"停机坪选股策略执行完成，找到 {len(results)} 只符合条件的股票")
        
        return JSONResponse({
            "success": True,
            "data": results,
            "total": len(results),
            "search_date": datetime.now().strftime("%Y-%m-%d"),
            "strategy_name": "停机坪"
        })
        
    except Exception as e:
        logger.error(f"执行停机坪选股策略失败: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"停机坪选股策略执行失败: {str(e)}"
        )


@router.get("/backtrace-ma250-strategy")
async def get_backtrace_ma250_strategy(
    db: Session = Depends(get_db)
):
    """
    回踩年线选股策略
    
    策略条件：
    1. 时间段：前段=最近60交易日最高收盘价之前交易日(长度>0)，后段=最高价当日及后面的交易日
    2. 前段由年线(250日)以下向上突破
    3. 后段必须在年线以上运行，且后段最低价日与最高价日相差必须在10-50日间
    4. 回踩伴随缩量：最高价日交易量/后段最低价日交易量>2,后段最低价/最高价<0.8
    
    Args:
        db: 数据库会话
    
    Returns:
        符合条件的股票列表
    """
    try:
        logger.info("开始执行回踩年线选股策略")
        
        # 执行选股策略
        from .stock_screening import StockScreeningStrategy
        results = StockScreeningStrategy.screening_backtrace_ma250_strategy(db)
        
        logger.info(f"回踩年线选股策略执行完成，找到 {len(results)} 只符合条件的股票")
        
        return JSONResponse({
            "success": True,
            "data": results,
            "total": len(results),
            "search_date": datetime.now().strftime("%Y-%m-%d"),
            "strategy_name": "回踩年线"
        })
        
    except Exception as e:
        logger.error(f"执行回踩年线选股策略失败: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"回踩年线选股策略执行失败: {str(e)}"
        )


@router.get("/high-tight-flag-strategy")
async def get_high_tight_flag_strategy(
    db: Session = Depends(get_db)
):
    """
    高而窄的旗形选股策略
    
    策略条件：
    1. 必须至少上市交易60日
    2. 当日收盘价/之前24~10日的最低价>=1.9
    3. 之前24~10日必须连续两天涨幅大于等于9.5%
    
    Args:
        db: 数据库会话
    
    Returns:
        符合条件的股票列表
    """
    try:
        logger.info("开始执行高而窄的旗形选股策略")
        
        # 执行选股策略
        from .high_tight_flag_strategy import HighTightFlagStrategy
        results = HighTightFlagStrategy.screening_high_tight_flag_strategy(db)
        
        logger.info(f"高而窄的旗形选股策略执行完成，找到 {len(results)} 只符合条件的股票")
        
        return JSONResponse({
            "success": True,
            "data": results,
            "total": len(results),
            "search_date": datetime.now().strftime("%Y-%m-%d"),
            "strategy_name": "高而窄的旗形"
        })
        
    except Exception as e:
        logger.error(f"执行高而窄的旗形选股策略失败: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"高而窄的旗形选股策略执行失败: {str(e)}"
        )


@router.get("/canslim")
async def get_canslim_strategy(
    asof: Optional[str] = Query(None, description="基准日 YYYY-MM-DD，默认最新交易日"),
    market_filter: Optional[str] = Query("1", description="大盘 M：1/0 或 true/false，默认开"),
    filter_c: Optional[str] = Query("1", description="C：1/0 或 true/false，默认开"),
    filter_a: Optional[str] = Query("1", description="A：1/0 或 true/false，默认开"),
    filter_n: Optional[str] = Query("1", description="N：1/0 或 true/false，默认开"),
    filter_s: Optional[str] = Query("1", description="S：1/0 或 true/false，默认开"),
    filter_l: Optional[str] = Query("1", description="L：1/0 或 true/false，默认开"),
    a_require_growth: Optional[str] = Query("1", description="A 是否要求年增速：1=年增速+ROE，0=仅ROE"),
    rs_min: Optional[int] = Query(None, description="RS Rating 最低分，默认配置 80"),
    q_eps_yoy_min: Optional[float] = Query(None, description="C：单季同比下限 %，默认 25"),
    roe_min: Optional[float] = Query(None, description="A：ROE 下限 %，默认 17"),
    near_high_min_pct: Optional[float] = Query(None, description="N：距新高最低百分比，默认 85"),
    circ_shares_max_yi: Optional[float] = Query(None, description="S：流通股本上限（亿股），默认 20"),
    stock_code: Optional[str] = Query(None, description="可选：仅筛单只股票"),
    db: Session = Depends(get_db),
):
    """
    CAN SLIM 第一期选股：C+A+N+S+L 合取（各项可单独关闭），M 为大盘开关，I 不参与过滤。
    字母开关默认全开；传 1/0 或 true/false。
    依赖库内 stock_fina_indicator、rs_ratings、index_historical_quotes 等；不现场打外网。
    """
    try:
        from backend_core.strategies.canslim.frontend_interface import CanSlimFrontendInterface

        codes = None
        if stock_code and str(stock_code).strip():
            codes = [str(stock_code).strip().zfill(6)]

        iface = CanSlimFrontendInterface(db)
        result = iface.screen(
            asof=asof,
            codes=codes,
            market_filter=_qflag(market_filter, True),
            filter_c=_qflag(filter_c, True),
            filter_a=_qflag(filter_a, True),
            filter_n=_qflag(filter_n, True),
            filter_s=_qflag(filter_s, True),
            filter_l=_qflag(filter_l, True),
            a_require_growth=_qflag(a_require_growth, True),
            rs_min=rs_min,
            q_eps_yoy_min=q_eps_yoy_min,
            roe_min=roe_min,
            near_high_min_pct=near_high_min_pct,
            circ_shares_max_yi=circ_shares_max_yi,
        )
        data = result.get("data") or []
        return JSONResponse(
            {
                "success": bool(result.get("success", True)),
                "data": data,
                "total": int(result.get("total") or len(data)),
                "search_date": result.get("asof") or datetime.now().strftime("%Y-%m-%d"),
                "strategy_name": "CAN SLIM",
                "market": result.get("market"),
                "filters": result.get("filters"),
                "message": result.get("message"),
                "diagnostics": result.get("diagnostics"),
            }
        )
    except Exception as e:
        logger.error("执行 CAN SLIM 选股失败: %s", e)
        import traceback

        logger.error(traceback.format_exc())
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"CAN SLIM 选股失败: {str(e)}",
        )


@router.get("/canslim/config")
async def get_canslim_config(db: Session = Depends(get_db)):
    """返回 CAN SLIM 默认阈值配置（只读）。"""
    from backend_core.strategies.canslim.config import get_default_canslim_config

    return JSONResponse({"success": True, "data": get_default_canslim_config()})


@router.get("/keep-increasing-strategy")
async def get_keep_increasing_strategy(
    db: Session = Depends(get_db)
):
    """
    持续上涨（MA30向上）选股策略
    
    策略条件：
    1. 均线多头：30日前的30日均线 < 20日前的30日均线 < 10日前的30日均线 < 当日的30日均线
    2. 涨幅要求：(当日的30日均线 / 30日前的30日均线) > 1.2
    
    Args:
        db: 数据库会话
    
    Returns:
        符合条件的股票列表
    """
    try:
        logger.info("开始执行持续上涨（MA30向上）选股策略")
        
        # 执行选股策略
        from .keep_increasing_strategy import KeepIncreasingStrategy
        results = KeepIncreasingStrategy.screening_keep_increasing_strategy(db)
        
        logger.info(f"持续上涨（MA30向上）选股策略执行完成，找到 {len(results)} 只符合条件的股票")
        
        return JSONResponse({
            "success": True,
            "data": results,
            "total": len(results),
            "search_date": datetime.now().strftime("%Y-%m-%d"),
            "strategy_name": "持续上涨（MA30向上）"
        })
        
    except Exception as e:
        logger.error(f"执行持续上涨（MA30向上）选股策略失败: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"持续上涨（MA30向上）选股策略执行失败: {str(e)}"
        )


@router.get("/long-lower-shadow-strategy")
async def get_long_lower_shadow_strategy(
    lower_shadow_ratio: float = Query(1.0, ge=0.5, le=3.0, description="下影线长度 >= 实体长度的倍数（默认1.0倍）"),
    upper_shadow_ratio: float = Query(0.3, ge=0.1, le=0.5, description="上影线 <= 实体长度的比例（默认30%）"),
    min_amplitude: float = Query(0.02, ge=0.01, le=0.1, description="最小振幅要求（默认2%）"),
    recent_days: int = Query(2, ge=1, le=10, description="检查最近N个交易日（默认2天）"),
    db: Session = Depends(get_db)
):
    """
    长下影阳线选股策略（参数化版本）
    
    策略条件:
    1. 下跌趋势: 当日最低价 < MA20（20日移动平均线）
    2. 长下影线: 最近N个交易日内出现(阳线或阴线均可)
       - 下影线长度 >= 实体长度的X倍（可配置）
       - 上影线很短或几乎没有（<= 实体长度的Y%，可配置）
    3. 振幅: 出现长下影线当日振幅超过Z%（可配置）
    
    参数说明:
    - lower_shadow_ratio: 下影线倍数（0.5-3.0），默认1.0
    - upper_shadow_ratio: 上影线比例（0.1-0.5），默认0.3
    - min_amplitude: 最小振幅（0.01-0.1），默认0.02
    - recent_days: 检查天数（1-10），默认2
    
    Args:
        lower_shadow_ratio: 下影线长度倍数
        upper_shadow_ratio: 上影线比例
        min_amplitude: 最小振幅
        recent_days: 检查最近N天
        db: 数据库会话
    
    Returns:
        符合条件的股票列表
    """
    try:
        logger.info(f"开始执行长下影阳线选股策略 - 参数: 下影线倍数={lower_shadow_ratio}, "
                   f"上影线比例={upper_shadow_ratio}, 最小振幅={min_amplitude}, 检查天数={recent_days}")
        
        # 执行选股策略（传入参数）
        from .long_lower_shadow_strategy import LongLowerShadowStrategy
        results = LongLowerShadowStrategy.screening_long_lower_shadow_strategy(
            db, 
            lower_shadow_ratio=lower_shadow_ratio,
            upper_shadow_ratio=upper_shadow_ratio,
            min_amplitude=min_amplitude,
            recent_days=recent_days
        )
        
        logger.info(f"长下影阳线选股策略执行完成，找到 {len(results)} 只符合条件的股票")
        
        return JSONResponse({
            "success": True,
            "data": results,
            "total": len(results),
            "search_date": datetime.now().strftime("%Y-%m-%d"),
            "strategy_name": "长下影阳线",
            "parameters": {
                "lower_shadow_ratio": lower_shadow_ratio,
                "upper_shadow_ratio": upper_shadow_ratio,
                "min_amplitude": min_amplitude,
                "recent_days": recent_days
            }
        })
        
    except Exception as e:
        logger.error(f"执行长下影阳线选股策略失败: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"长下影阳线选股策略执行失败: {str(e)}"
        )


@router.get("/low-nine-strategy")
async def get_low_nine_strategy(
    limit: int = Query(None, description="限制处理股票数量（测试用，None表示处理所有）"),
    db: Session = Depends(get_db)
):
    """
    低九策略选股
    
    策略条件:
    应用于下跌趋势中，构成条件：
    连续 9 根K线（或交易日），每一天的收盘价都低于它前面第4天的收盘价。
    
    股票范围:
    - 全部A股
    - 自动排除ST股票（包括ST、*ST、S*ST等所有ST类股票）
    
    Args:
        limit: 限制处理股票数量（可选，用于测试）
        db: 数据库会话
    
    Returns:
        符合条件的股票列表
    """
    try:
        if limit:
            logger.info(f"开始执行低九策略选股（测试模式：限制 {limit} 只股票）")
        else:
            logger.info("开始执行低九策略选股（生产模式：处理所有股票）")
        
        # 执行选股策略
        from .low_nine_strategy import LowNineStrategy
        results = LowNineStrategy.screening_low_nine_strategy(db, limit=limit)
        
        logger.info(f"低九策略选股执行完成，找到 {len(results)} 只符合条件的股票")
        
        return JSONResponse({
            "success": True,
            "data": results,
            "total": len(results),
            "search_date": datetime.now().strftime("%Y-%m-%d"),
            "strategy_name": "低九策略",
            "test_mode": limit is not None,
            "limit": limit
        })
        
    except Exception as e:
        logger.error(f"执行低九策略选股失败: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"低九策略选股执行失败: {str(e)}"
        )


@router.get("/volume-shrink-breakout-strategy")
async def get_volume_shrink_breakout_strategy(
    scope: str = Query("all", description="股票范围: all(全A，可用 limit 压测), watchlist(当前登录用户自选股)"),
    limit: Optional[int] = Query(None, ge=1, description="限制扫描数量（测试用；全市场时强烈建议先设 limit）"),
    date: Optional[str] = Query(
        None,
        description="筛选基准日 YYYY-MM-DD；不传则按当前自然日。若 historical_quotes 无该日或晚于表内最新日，则自动用表内全局最新 date 作为 K 线窗口止日",
    ),
    volume_ratio: Optional[float] = Query(None, ge=1.0, le=30.0, description="爆量相对前一交易日倍数，默认读配置"),
    boom_lookback_min: Optional[int] = Query(None, ge=1, le=250, description="爆量日在最近 K 线中的最小下标"),
    boom_lookback_max: Optional[int] = Query(None, ge=1, le=250, description="爆量日在最近 K 线中的最大下标"),
    boards: Optional[List[str]] = Query(
        None,
        description="板块/代码段过滤，可多传：CYB创业板 KCB科创板 SH_MAIN沪市主板 SZ_MAIN深市主板 SZ_SME中小板；不传=全市场",
    ),
    persist: bool = Query(True, description="为 true 时将选股命中写入 volume_shrink_breakout_signals"),
    token: Optional[str] = Depends(oauth2_scheme_optional),
    db: Session = Depends(get_db),
):
    """
    3倍量缩量突破策略（独立 core 模块）。
    爆量：volume[k] >= volume_ratio * volume[k+1]；均线多头在爆量日；最新日缩量突破爆量日收盘。
    """
    if not _ensure_vsb_imports() or VolumeShrinkBreakoutFrontendInterface is None:
        return JSONResponse(
            status_code=503,
            content={"success": False, "message": "3倍量缩量突破策略模块不可用", "data": []},
        )

    stock_codes: Optional[List[str]] = None
    if scope == "watchlist":
        if not token:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="查看自选股需要登录",
                headers={"WWW-Authenticate": "Bearer"},
            )
        try:
            payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
            username: str = payload.get("sub")
            if username is None:
                raise HTTPException(status_code=401, detail="无效的认证凭据")
            from backend_api.models import User

            user = db.query(User).filter(User.username == username).first()
            if not user:
                raise HTTPException(status_code=401, detail="用户不存在")
            watchlist_items = db.query(Watchlist).filter(Watchlist.user_id == user.id).all()
            if not watchlist_items:
                from backend_core.strategies.volume_shrink_breakout.data_loader import VolumeShrinkBreakoutDataLoader

                eff = VolumeShrinkBreakoutDataLoader.resolve_effective_history_end_date(db, date)
                return JSONResponse(
                    {
                        "success": True,
                        "data": [],
                        "total": 0,
                        "search_date": eff,
                        "strategy_name": "3倍量缩量突破",
                        "scope": "watchlist",
                        "message": "您的自选股列表为空",
                    }
                )
            stock_codes = [str(item.stock_code).strip() for item in watchlist_items]
        except JWTError:
            raise HTTPException(status_code=401, detail="无效的认证凭据")
    elif scope != "all":
        raise HTTPException(status_code=400, detail="scope 仅支持 all 或 watchlist")

    loop = asyncio.get_event_loop()

    def _run():
        return VolumeShrinkBreakoutFrontendInterface.screen(
            db,
            scope=scope,
            limit=limit,
            stock_codes=stock_codes,
            volume_ratio=volume_ratio,
            boom_lookback_min=boom_lookback_min,
            boom_lookback_max=boom_lookback_max,
            boards=boards,
            persist_signals=persist,
            screening_date=date,
        )

    try:
        payload = await asyncio.wait_for(loop.run_in_executor(None, _run), timeout=VSB_SCREENING_TIMEOUT)
    except asyncio.TimeoutError:
        logger.warning("VSB 选股超时(%ss) scope=%s", VSB_SCREENING_TIMEOUT, scope)
        return JSONResponse(
            status_code=504,
            content={
                "success": False,
                "message": f"选股计算超时（超过{VSB_SCREENING_TIMEOUT}秒），请缩小范围或使用 limit",
                "data": [],
            },
        )

    return JSONResponse(payload)


@router.get("/urt-strategy")
async def get_urt_strategy(
    scope: str = Query(
        "cn",
        description="股票范围: cn|hk|all|watchlist|industry_board|concept_board|single",
    ),
    limit: Optional[int] = Query(None, ge=1, description="限制扫描数量（全市场建议先设 limit）"),
    date: Optional[str] = Query(None, description="筛选基准日 YYYY-MM-DD"),
    config_id: Optional[int] = Query(None, ge=1, description="URT 参数版本 ID"),
    volume_multiple: Optional[float] = Query(None, ge=1.0, le=30.0, description="量能相对近20日均量倍数"),
    min_score: Optional[float] = Query(None, ge=0, le=100, description="最低得分"),
    use_turnover: Optional[bool] = Query(None, description="是否启用换手率硬筛"),
    use_volume_ratio: Optional[bool] = Query(None, description="是否启用量比硬筛"),
    min_turnover: Optional[float] = Query(None, ge=0, description="最低换手率%"),
    min_volume_ratio: Optional[float] = Query(None, ge=0, description="最低量比"),
    signal_quality_mode: Optional[str] = Query(
        None,
        description="信号质量: 空=用参数版本（与预计算一致） | standard=标准 | premium=精选",
    ),
    prefer_cache: bool = Query(
        True,
        description="无参数覆盖时优先读 urt_signal_trace 预计算（全部A股/港股默认开启）",
    ),
    force_realtime: bool = Query(
        False,
        description="强制现算，跳过预计算缓存",
    ),
    trace_only: bool = Query(
        False,
        description="只读 urt_signal_trace：全市场/自选/板块/个股都不现场重算",
    ),
    include_non_buy: bool = Query(
        False,
        description="读预计算时是否包含非买点高分行（默认仅正式买点）；仍按 min_score 过滤",
    ),
    boards: Optional[List[str]] = Query(
        None,
        description="板块过滤：CYB/KCB/SH_MAIN/SZ_MAIN/SZ_SME/BJ（兼容旧参数）",
    ),
    cn_board_segment: Optional[List[str]] = Query(
        None,
        description="A 股板块可多选: MAIN/CYB/SZ_SME/KCB/BJ（与 GMS 标签一致；优先于 boards；不传或 ALL 表示不限）",
    ),
    industry_board_code: Optional[List[str]] = Query(
        None,
        description="scope=industry_board 时：行业板块 BK 编码，可多选",
    ),
    concept_board_code: Optional[List[str]] = Query(
        None,
        description="scope=concept_board 时：概念板块代码，可多选",
    ),
    board_code_source: Optional[str] = Query(
        None,
        description="行业/概念板块代码来源，默认 tonghuashun；用于龙头/中军 role_tags",
    ),
    stock_code: Optional[str] = Query(None, description="scope=single 时：股票代码或名称"),
    token: Optional[str] = Depends(oauth2_scheme_optional),
    db: Session = Depends(get_db),
):
    """
    上升趋势策略（URT）：站上 MA20 + 连阳（4日3阳或5日4阳）+ 量能倍数，按得分过滤。
    支持 A 股与港股全市场；数据来源对齐 GMS：全部A股 / 全部港股 / 我的自选 / 行业板块 / 概念板块 / 单只股票。
    全部A股/全部港股：应用硬筛 + min_score（可被 Query 覆盖）；默认优先读每日预计算 urt_signal_trace。
    trace_only=true 时任意范围只读每日采集，不现算；默认仅买点，include_non_buy=true 时含非买点高分行。
    未传 trace_only 时，自选/行业/概念/单股仍现算明细。
    """
    if not _ensure_urt_imports() or URTFrontendInterface is None:
        return JSONResponse(
            status_code=503,
            content={"success": False, "message": "上升趋势策略模块不可用", "data": []},
        )

    scope_raw = (scope or "cn").strip().lower()
    if scope_raw == "all":
        scope_raw = "cn"
    allowed = {"cn", "hk", "watchlist", "industry_board", "concept_board", "single"}
    if scope_raw not in allowed:
        raise HTTPException(
            status_code=400,
            detail="scope 仅支持 cn/hk/all/watchlist/industry_board/concept_board/single",
        )

    urt_market = "HK" if scope_raw == "hk" else "CN"

    from backend_core.strategies.urt.data_loader import URTDataLoader, normalize_urt_board_keys

    stock_codes: Optional[List[str]] = None
    boards_out: Optional[List[str]] = boards
    empty_msg: Optional[str] = None
    extra_meta: Dict[str, Any] = {}

    seg_list_raw = [
        str(s).strip().upper()
        for s in (cn_board_segment or [])
        if s is not None and str(s).strip()
    ]
    seg_list = [s for s in seg_list_raw if s != "ALL"]
    seg = ",".join(seg_list) if seg_list else ""
    if seg_list:
        from backend_api.utils.cn_listed_board_filter import normalize_list_board_segment

        mapped: List[str] = []
        for one in seg_list:
            keys = normalize_list_board_segment(one)
            if not keys:
                raise HTTPException(
                    status_code=400,
                    detail="cn_board_segment 无效，可选: ALL/MAIN/CYB/SZ_SME/KCB/BJ（可多选）",
                )
            for k in keys:
                ku = str(k).upper()
                if ku in ("SH_MAIN", "SZ_MAIN", "MAIN", "主板"):
                    mapped.extend(["SH_MAIN", "SZ_MAIN"])
                else:
                    mapped.append(ku)
        boards_out = normalize_urt_board_keys(mapped) or mapped
        extra_meta["cn_board_segments"] = seg_list

    if scope_raw == "watchlist":
        if not token:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="查看自选股需要登录",
                headers={"WWW-Authenticate": "Bearer"},
            )
        try:
            payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
            username: str = payload.get("sub")
            if username is None:
                raise HTTPException(status_code=401, detail="无效的认证凭据")
            from backend_api.models import User

            user = db.query(User).filter(User.username == username).first()
            if not user:
                raise HTTPException(status_code=401, detail="用户不存在")
            watchlist_items = db.query(Watchlist).filter(Watchlist.user_id == user.id).all()
            if not watchlist_items:
                empty_msg = "您的自选股列表为空"
                stock_codes = []
            else:
                stock_codes = [str(item.stock_code).strip() for item in watchlist_items]
        except JWTError:
            raise HTTPException(status_code=401, detail="无效的认证凭据")

    elif scope_raw == "industry_board":
        from backend_api.models import IndustryBoardConstituent
        from backend_api.utils.bk_board_code import resolve_industry_board_codes

        bcodes = resolve_industry_board_codes(
            db, _normalize_gms_board_codes(industry_board_code)
        )
        if not bcodes:
            raw = _normalize_gms_board_codes(industry_board_code)
            raise HTTPException(
                status_code=400,
                detail=f"未找到行业板块：{('、'.join(raw) if raw else '请传 industry_board_code')}",
            )
        rows_ib = (
            db.query(IndustryBoardConstituent)
            .filter(IndustryBoardConstituent.board_code.in_(bcodes))
            .all()
        )
        stock_codes = list(
            dict.fromkeys(
                _normalize_stock_code_for_gms_pool(str(getattr(r, "stock_code", "") or "").strip())
                for r in rows_ib
                if getattr(r, "stock_code", None) is not None
            )
        )
        stock_codes = [c for c in stock_codes if c]
        extra_meta["industry_board_codes"] = bcodes
        if not stock_codes:
            empty_msg = f"行业板块「{'、'.join(bcodes)}」成分股为空"

    elif scope_raw == "concept_board":
        from backend_api.models import ConceptBoardConstituent

        bcodes = _normalize_gms_board_codes(concept_board_code, upper=True)
        if not bcodes:
            raise HTTPException(status_code=400, detail="scope=concept_board 时需传 concept_board_code")
        rows_cb = (
            db.query(ConceptBoardConstituent)
            .filter(ConceptBoardConstituent.board_code.in_(bcodes))
            .all()
        )
        stock_codes = list(
            dict.fromkeys(
                _normalize_stock_code_for_gms_pool(str(getattr(r, "stock_code", "") or "").strip())
                for r in rows_cb
                if getattr(r, "stock_code", None) is not None
            )
        )
        stock_codes = [c for c in stock_codes if c]
        extra_meta["concept_board_codes"] = bcodes
        if not stock_codes:
            empty_msg = f"概念板块「{'、'.join(bcodes)}」成分股为空"

    elif scope_raw == "single":
        code = _resolve_gms_stock_code_from_input(db, stock_code or "")
        if not code:
            raise HTTPException(status_code=400, detail="未找到匹配的股票，请检查代码或名称")
        if not (str(code).isdigit() and len(str(code)) == 6):
            raise HTTPException(status_code=400, detail="上升趋势策略暂仅支持 A 股个股")
        stock_codes = [str(code).zfill(6)]
        extra_meta["stock_code"] = stock_codes[0]

    if empty_msg is not None and stock_codes is not None and len(stock_codes) == 0:
        eff = URTDataLoader.resolve_effective_history_end_date(db, date, market=urt_market)
        return JSONResponse(
            {
                "success": True,
                "data": [],
                "total": 0,
                "search_date": eff,
                "strategy_name": "上升趋势策略",
                "scope": scope_raw,
                "message": empty_msg,
                **extra_meta,
            }
        )

    if stock_codes and boards_out:
        from backend_core.strategies.volume_shrink_breakout.data_loader import code_matches_vsb_boards

        keys = normalize_urt_board_keys(boards_out) or boards_out
        stock_codes = [c for c in stock_codes if code_matches_vsb_boards(c, keys)]
        if not stock_codes:
            eff = URTDataLoader.resolve_effective_history_end_date(db, date, market=urt_market)
            return JSONResponse(
                {
                    "success": True,
                    "data": [],
                    "total": 0,
                    "search_date": eff,
                    "strategy_name": "上升趋势策略",
                    "scope": scope_raw,
                    "message": "当前 A 股板块过滤下无匹配股票",
                    "cn_board_segment": seg or None,
                    **extra_meta,
                }
            )

    screen_scope = "watchlist" if stock_codes is not None else "all"
    screen_boards = None if stock_codes is not None else boards_out
    # 对齐 GMS：非全市场（自选/行业/概念/单股）不按硬筛+最低得分过滤列表，得分原样返回；正式买点仍看 buy_signal
    skip_filters = scope_raw in ("single", "watchlist", "industry_board", "concept_board")
    sqm_raw = (signal_quality_mode or "").strip().lower()
    sqm = sqm_raw if sqm_raw in ("standard", "premium") else None

    # trace_only：网站选股页只读每日采集，自选/板块/单股也不现算。
    # 未传 trace_only：自选/板块/单股仍由 skip_filters 强制现算明细；全市场可 force_realtime。
    if trace_only:
        eff_prefer_cache = True
        eff_force_realtime = False
        eff_trace_only = True
        skip_filters = False
    else:
        eff_prefer_cache = bool(prefer_cache) and not force_realtime and not skip_filters
        eff_force_realtime = bool(force_realtime) or skip_filters
        eff_trace_only = False

    loop = asyncio.get_event_loop()

    def _run():
        return URTFrontendInterface.screen(
            db,
            scope=screen_scope,
            limit=limit if stock_codes is None else None,
            stock_codes=stock_codes,
            boards=screen_boards,
            screening_date=date,
            config_id=config_id,
            volume_multiple=None if skip_filters else volume_multiple,
            min_score=None if skip_filters else min_score,
            use_turnover=None if skip_filters else use_turnover,
            use_volume_ratio=None if skip_filters else use_volume_ratio,
            min_turnover=None if skip_filters else min_turnover,
            min_volume_ratio=None if skip_filters else min_volume_ratio,
            prefer_cache=eff_prefer_cache,
            force_realtime=eff_force_realtime,
            trace_only=eff_trace_only,
            skip_screening_filters=skip_filters,
            signal_quality_mode=sqm,
            market=urt_market,
            include_non_buy=bool(include_non_buy),
        )

    try:
        payload = await asyncio.wait_for(loop.run_in_executor(None, _run), timeout=URT_SCREENING_TIMEOUT)
    except asyncio.TimeoutError:
        logger.warning("URT 选股超时(%ss) scope=%s", URT_SCREENING_TIMEOUT, scope_raw)
        return JSONResponse(
            status_code=504,
            content={
                "success": False,
                "message": f"选股计算超时（超过{URT_SCREENING_TIMEOUT}秒），请缩小范围或使用 limit",
                "data": [],
            },
        )
    except Exception as e:
        logger.exception("URT 选股失败 scope=%s: %s", scope_raw, e)
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "message": f"上升趋势选股失败: {e}",
                "data": [],
            },
        )

    if isinstance(payload, dict):
        payload["scope"] = scope_raw
        if seg:
            payload["cn_board_segment"] = seg
        for k, v in extra_meta.items():
            payload[k] = v
        if limit and isinstance(payload.get("data"), list) and stock_codes is not None:
            data = payload["data"]
            if len(data) > int(limit):
                payload["data"] = data[: int(limit)]
                payload["total"] = len(payload["data"])
        if scope_raw in ("industry_board", "concept_board") and isinstance(
            payload.get("data"), list
        ):
            try:
                from backend_api.utils.board_code_source import DEFAULT_BOARD_CODE_SOURCE
                from backend_core.board_roles.service import (
                    enrich_screening_results_with_role_tags,
                )

                _role_src = board_code_source or DEFAULT_BOARD_CODE_SOURCE
                if scope_raw == "industry_board":
                    enrich_screening_results_with_role_tags(
                        db,
                        payload["data"],
                        board_type="industry",
                        board_codes=extra_meta.get("industry_board_codes") or [],
                        board_code_source=_role_src,
                    )
                else:
                    enrich_screening_results_with_role_tags(
                        db,
                        payload["data"],
                        board_type="concept",
                        board_codes=extra_meta.get("concept_board_codes") or [],
                        board_code_source=_role_src,
                    )
            except Exception as _role_ex:
                logger.warning("URT 挂载板块 role_tags 失败: %s", _role_ex)
    return JSONResponse(payload)


@router.get("/vsb-signals")
async def screening_get_vsb_signals_by_code(
    code: str = Query(..., description="股票代码"),
    start_date: Optional[str] = Query(None, description="signal_date 起（含）"),
    end_date: Optional[str] = Query(None, description="signal_date 止（含）"),
    limit: int = Query(200, ge=1, le=2000, description="最大条数"),
    db: Session = Depends(get_db),
):
    """VSB 信号历史（与 GET /api/stock/vsb-signals 同源；便于与选股同前缀走 Nginx）。"""
    from backend_api.services.vsb_signals_service import query_vsb_signals_by_code

    try:
        payload, err = query_vsb_signals_by_code(
            db, code=code, start_date=start_date, end_date=end_date, limit=limit
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if err == "model_unavailable":
        return JSONResponse(
            status_code=503,
            content={"success": False, "message": "VSB 信号模型不可用", "data": [], "total": 0},
        )
    if err == "table_missing":
        return JSONResponse(status_code=503, content=payload)
    if err == "bad_code":
        raise HTTPException(status_code=400, detail="股票代码不能为空")
    return JSONResponse(payload)


@router.get("/vsb-signals/by-date")
async def screening_get_vsb_signals_by_signal_date(
    signal_date: str = Query(..., description="信号日（突破日）YYYY-MM-DD"),
    limit: int = Query(500, ge=1, le=5000, description="最大条数"),
    db: Session = Depends(get_db),
):
    """按 signal_date 查询当日全市场已落库的 VSB 信号（与 GET /api/stock/vsb-signals/by-date 同源）。"""
    from backend_api.services.vsb_signals_service import query_vsb_signals_by_signal_date

    try:
        payload, err = query_vsb_signals_by_signal_date(db, signal_date=signal_date, limit=limit)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if err == "model_unavailable":
        return JSONResponse(
            status_code=503,
            content={"success": False, "message": "VSB 信号模型不可用", "data": [], "total": 0},
        )
    if err == "table_missing":
        return JSONResponse(status_code=503, content=payload)
    return JSONResponse(payload)


VSB_RECALCULATE_TIMEOUT_SEC = 120
VSB_REPLAY_TIMEOUT_SEC = 600


@router.post("/vsb-signals/recalculate")
async def screening_post_vsb_signals_recalculate(
    code: str = Query(..., description="6 位股票代码"),
    name: Optional[str] = Query(None, description="证券简称，可空"),
    search_date: Optional[str] = Query(None, description="落库 run_search_date，默认今日"),
    replay_range: bool = Query(False, description="为 true 时对 start_date～end_date 逐日切片重算并落库"),
    start_date: Optional[str] = Query(None, description="逐日回放起始 YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="逐日回放结束 YYYY-MM-DD"),
    volume_ratio: Optional[float] = Query(None, ge=1.0, le=30.0),
    boom_lookback_min: Optional[int] = Query(None, ge=1, le=250),
    boom_lookback_max: Optional[int] = Query(None, ge=1, le=250),
    db: Session = Depends(get_db),
    current_actor: AuthUserOrAdmin = Depends(get_current_user_or_admin),
):
    """单股重算 VSB 并落库（与 POST /api/vsb/signals/recalculate 同源）。"""
    from backend_api.stock.vsb_signal_routes import check_vsb_recalculate_rate_limit

    check_vsb_recalculate_rate_limit(
        f"{'admin' if current_actor.is_admin else 'user'}:{current_actor.username}",
        replay_range=replay_range,
    )
    if not _ensure_vsb_imports() or VolumeShrinkBreakoutFrontendInterface is None:
        return JSONResponse(
            status_code=503,
            content={
                "success": False,
                "message": "3倍量缩量突破策略模块不可用",
                "saved": 0,
                "hit": False,
                "data": [],
            },
        )

    if replay_range:
        rs = (start_date or "").strip()[:10]
        re = (end_date or "").strip()[:10]
        if not rs or not re:
            return JSONResponse(
                status_code=400,
                content={
                    "success": False,
                    "message": "replay_range=true 时必须同时提供 start_date 与 end_date（YYYY-MM-DD）",
                    "saved": 0,
                    "hit": False,
                    "data": [],
                },
            )
    else:
        rs = ""
        re = ""

    loop = asyncio.get_event_loop()
    timeout_sec = VSB_REPLAY_TIMEOUT_SEC if replay_range else VSB_RECALCULATE_TIMEOUT_SEC

    def _run():
        if replay_range:
            return VolumeShrinkBreakoutFrontendInterface.recalculate_range_replay_and_persist(
                db,
                code=code,
                name=name,
                search_date=search_date,
                replay_start=rs,
                replay_end=re,
                volume_ratio=volume_ratio,
                boom_lookback_min=boom_lookback_min,
                boom_lookback_max=boom_lookback_max,
            )
        return VolumeShrinkBreakoutFrontendInterface.recalculate_single_and_persist(
            db,
            code=code,
            name=name,
            search_date=search_date,
            volume_ratio=volume_ratio,
            boom_lookback_min=boom_lookback_min,
            boom_lookback_max=boom_lookback_max,
        )

    try:
        out = await asyncio.wait_for(loop.run_in_executor(None, _run), timeout=timeout_sec)
    except asyncio.TimeoutError:
        return JSONResponse(
            status_code=504,
            content={
                "success": False,
                "message": (
                    f"VSB 逐日回放超时（>{timeout_sec}s）"
                    if replay_range
                    else f"单股重算超时（>{timeout_sec}s）"
                ),
                "saved": 0,
                "hit": False,
                "data": [],
            },
        )
    if not out.get("success"):
        return JSONResponse(status_code=400, content=out)
    return JSONResponse(content=out)


@router.get("/one-yang-three-lines")
async def get_one_yang_three_lines_strategy(
    page: int = Query(1, ge=1, description="页码，从1开始"),
    page_size: int = Query(100, ge=1, le=500, description="每页数量，最大500"),
    start_date: str = Query(None, description="开始日期，格式：YYYY-MM-DD"),
    end_date: str = Query(None, description="结束日期，格式：YYYY-MM-DD"),
    # 一阳穿三线策略参数
    min_increase_percent: float = Query(3.0, ge=0, le=50, description="最小涨幅百分比（默认3%）"),
    min_body_ratio: float = Query(0.7, ge=0.1, le=1.0, description="最小实体占比（默认0.7）"),
    min_cross_lines: int = Query(3, ge=2, le=6, description="最小穿越均线数量（默认3）"),
    min_volume_ratio: float = Query(2.0, ge=0.1, le=10.0, description="最小成交量倍数（默认2.0）"),
    min_turnover_rate: float = Query(3.0, ge=0, le=50, description="最小换手率（默认3%）"),
    max_turnover_rate: float = Query(10.0, ge=0, le=100, description="最大换手率（默认10%）"),
    recent_days: int = Query(1, ge=1, le=10, description="检查最近N个交易日（默认1天）"),
    ma_periods: str = Query("5,10,20,30,60,120", description="均线周期，逗号分隔（默认5,10,20,30,60,120）"),
    db: Session = Depends(get_db)
):
    """
    一阳穿三线选股策略（又称"出水芙蓉"）
    
    策略条件:
    1. 长阳线：收盘价>开盘价，实体占比>=min_body_ratio，涨幅>=min_increase_percent%
    2. 穿越至少min_cross_lines条均线（从ma_periods中选择）
    3. 放量突破：成交量>=前5日平均成交量的min_volume_ratio倍
    4. 换手率范围：min_turnover_rate% - max_turnover_rate%
    5. 位置判别：根据60日最高价回撤幅度判断低位/中位/高位
    6. 乖离率计算：BIAS5/10/30，BIAS30>10%时风险提示
    7. 信号质量评分：综合穿线数量、成交量、换手率、位置、乖离率
    8. 检查天数：最近N个交易日内出现符合上述条件的形态
    
    股票范围:
    - 全部A股
    - 自动排除ST股票（包括ST、*ST、S*ST等所有ST类股票）
    
    Args:
        page: 页码（可选，默认1）
        page_size: 每页数量（可选，默认100，最大500）
        start_date: 开始日期（可选）
        end_date: 结束日期（可选）
        min_increase_percent: 最小涨幅百分比（默认3%）
        min_body_ratio: 最小实体占比（默认0.7）
        min_cross_lines: 最小穿越均线数量（默认3）
        min_volume_ratio: 最小成交量倍数（默认2.0）
        min_turnover_rate: 最小换手率（默认3%）
        max_turnover_rate: 最大换手率（默认10%）
        recent_days: 检查最近N个交易日（默认1天）
        ma_periods: 均线周期，逗号分隔（默认5,10,20,30,60,120）
        db: 数据库会话
    
    Returns:
        符合条件的股票列表，按信号质量评分降序排列
    """
    try:
        logger.info(f"开始执行一阳穿三线选股策略 - 页码: {page}, 每页: {page_size}, 检查最近 {recent_days} 天")
        if start_date:
            logger.info(f"日期范围: {start_date} 至 {end_date or '今天'}")
        
        # 参数验证
        if start_date:
            try:
                datetime.strptime(start_date, "%Y-%m-%d")
            except ValueError:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="开始日期格式错误，应为 YYYY-MM-DD"
                )
        
        if end_date:
            try:
                datetime.strptime(end_date, "%Y-%m-%d")
            except ValueError:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="结束日期格式错误，应为 YYYY-MM-DD"
                )
        
        if start_date and end_date and start_date > end_date:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="开始日期不能晚于结束日期"
            )
        
        # 解析均线周期参数
        try:
            ma_periods_list = [int(x.strip()) for x in ma_periods.split(',')]
            if len(ma_periods_list) < 2:
                raise ValueError("至少需要2个均线周期")
        except ValueError as e:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"均线周期参数错误: {str(e)}"
            )
        
        # 构建策略参数
        strategy_params = {
            'min_increase_percent': min_increase_percent,
            'min_body_ratio': min_body_ratio,
            'min_cross_lines': min_cross_lines,
            'min_volume_ratio': min_volume_ratio,
            'min_turnover_rate': min_turnover_rate,
            'max_turnover_rate': max_turnover_rate,
            'recent_days': recent_days,
            'ma_periods': ma_periods_list
        }
        
        logger.info(f"策略参数: {strategy_params}")
        
        # 执行选股策略
        from .one_yang_three_lines_strategy import OneYangThreeLinesStrategy
        all_results = OneYangThreeLinesStrategy.screening_one_yang_three_lines_strategy(db, **strategy_params)
        
        # 日期范围过滤（如果提供）
        if start_date or end_date:
            filtered_results = []
            for result in all_results:
                signal_date = result.get("signal_date", "")
                if start_date and signal_date < start_date:
                    continue
                if end_date and signal_date > end_date:
                    continue
                filtered_results.append(result)
            all_results = filtered_results
        
        # 分页处理
        total = len(all_results)
        start_idx = (page - 1) * page_size
        end_idx = start_idx + page_size
        paginated_results = all_results[start_idx:end_idx]
        
        logger.info(f"一阳穿三线选股策略执行完成，找到 {total} 只符合条件的股票，返回第 {page} 页（共 {len(paginated_results)} 只）")
        
        return JSONResponse({
            "success": True,
            "data": paginated_results,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": (total + page_size - 1) // page_size if total > 0 else 0,
            "search_date": datetime.now().strftime("%Y-%m-%d"),
            "strategy_name": "一阳穿三线",
            "date_range": {
                "start_date": start_date,
                "end_date": end_date
            } if start_date or end_date else None
        })
        
    except HTTPException:
        # 重新抛出HTTP异常
        raise
    except Exception as e:
        logger.error(f"执行一阳穿三线选股策略失败: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"一阳穿三线选股策略执行失败: {str(e)}"
        )


@router.get("/sbbr-strategy")
async def get_sbbr_strategy(
    scope: str = Query(
        "market",
        description="market|watchlist|reserve|industry_board|concept_board|single",
    ),
    date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    config_id: Optional[int] = Query(None),
    entry_only: bool = Query(False, description="仅返回入场信号"),
    require_bottom: bool = Query(True),
    require_size: bool = Query(True),
    trace_only: bool = Query(
        False,
        description="仅读 sbbr_signal_trace，不现场重算；个股在该基准日没有任何已采集记录时允许单独计算一次",
    ),
    cn_board_segment: Optional[List[str]] = Query(
        None,
        description="可选 A 股板型（可多选）: MAIN/CYB/SZ_SME/KCB/BJ；不传或不选=不限；与范围组合收窄股票池",
    ),
    industry_board_code: Optional[List[str]] = Query(
        None, description="scope=industry_board 时：行业板块 BK 编码，可多选"
    ),
    concept_board_code: Optional[List[str]] = Query(
        None, description="scope=concept_board 时：概念板块代码，可多选"
    ),
    board_code_source: Optional[str] = Query(
        None,
        description="行业/概念板块代码来源，默认 tonghuashun；用于龙头/中军 role_tags",
    ),
    stock_code: Optional[str] = Query(
        None, description="scope=single 时：股票代码或名称（仅 A 股）"
    ),
    watchlist_user_id: Optional[int] = Query(
        None,
        ge=1,
        description="scope=watchlist|reserve 时可选：指定该用户的自选股或储备箱；需管理员 JWT（payload.is_admin=true）",
    ),
    max_results: Optional[int] = Query(200, ge=1, le=2000),
    token: Optional[str] = Depends(oauth2_scheme_optional),
    db: Session = Depends(get_db),
):
    """做小做底（SBBR）全市场/自选/储备箱/行业·概念板块/个股选股；板型为额外过滤（可多选并集），不改变做小市值口径。

    trace_only=true 时全市场/自选/板块/储备箱只读每日采集写入的 sbbr_signal_trace，不调用策略现算。
    scope=single 且该股在基准日没有任何已采集记录时，按该基准日单独计算一次
    （不扫全表最新交易日，不写回采集表）；个股始终至少返回一行明细，不按 entry_only 隐藏，
    行情不足时返回 calc_ok=false 占位行。
    未传 trace_only 时仍可现算（管理端）；scope=single 现算同样绕过做小/筑底硬筛并始终出明细。
    管理员查询自选股或储备箱时传 watchlist_user_id，指定网站用户。
    """
    try:
        from backend_core.strategies.sbbr.config import SBBRConfigManager
        from backend_core.strategies.sbbr.signal_storage import load_traces
        from backend_core.strategies.sbbr.strategy_engine import SBBRStrategyEngine
        from backend_api.models import SBBRReserveBox, User, Watchlist
        from backend_api.utils.cn_listed_board_filter import (
            filter_stock_codes_by_board_segments,
        )
    except Exception as e:
        return JSONResponse(
            status_code=503,
            content={"success": False, "message": f"SBBR 模块不可用: {e}", "data": []},
        )

    scope_raw = (scope or "market").strip().lower()
    if scope_raw == "cn":
        scope_raw = "market"
    if scope_raw == "stock":
        scope_raw = "single"
    allowed_scopes = (
        "market",
        "watchlist",
        "reserve",
        "industry_board",
        "concept_board",
        "single",
    )
    if scope_raw not in allowed_scopes:
        raise HTTPException(
            status_code=400,
            detail="scope 仅支持 market|watchlist|reserve|industry_board|concept_board|single",
        )

    seg_list = _gms_normalize_cn_board_segment_query(cn_board_segment)
    seg_joined = ",".join(seg_list) if seg_list else ""
    seg_label = _gms_cn_board_seg_label(seg_list) if seg_list else ""

    def _apply_board_segment(codes: List[str]) -> List[str]:
        if not seg_list:
            return codes
        return filter_stock_codes_by_board_segments(codes, seg_list)

    def _norm_pool_codes(raw_codes: List[str]) -> List[str]:
        out: List[str] = []
        for c in raw_codes:
            n = _normalize_stock_code_for_gms_pool(str(c or "").strip())
            if n and n.isdigit() and len(n) == 6 and n not in out:
                out.append(n)
        return out

    cm = SBBRConfigManager()
    cid = int(config_id) if config_id is not None else cm.get_default_config_id()
    requested_date = (str(date).strip()[:10] if date else None) or None
    # 只读采集时不要扫 historical_quotes 全表 MAX(date)（生产可达分钟级）；
    # 现算路径仍用行情表对齐交易日。
    engine = None
    cfg = None
    if trace_only:
        trade_date, data_max_date = _sbbr_resolve_trace_asof_dates(
            db, config_id=cid, requested_date=requested_date
        )
    else:
        cfg = cm.get_config(cid)
        engine = SBBRStrategyEngine(db_session=db, config=cfg)
        trade_date = engine.loader.resolve_effective_trade_date(requested_date)
        data_max_date = trade_date if not requested_date else engine.loader.resolve_trade_date()

    def _sbbr_meta(source: str, message: Optional[str] = None) -> Dict[str, Any]:
        meta: Dict[str, Any] = {
            "success": True,
            "search_date": trade_date,
            "asof_date": trade_date,
            "requested_date": requested_date,
            "data_max_date": data_max_date,
            "strategy_name": "做小做底",
            "scope": scope_raw,
            "config_id": cid,
            "cn_board_segment": seg_joined or None,
            "cn_board_segments": list(seg_list) if seg_list else [],
            "cn_board_segment_label": seg_label or None,
            "source": source,
            "source_label": _sbbr_source_label(source),
        }
        if requested_date and requested_date != trade_date:
            meta["date_snapped"] = True
        if message:
            meta["message"] = message
        meta.update(extra_meta)
        return meta

    stock_codes = None
    extra_meta: Dict[str, Any] = {}
    user = None
    effective_max = max_results or 200
    pool_source = "trace" if trace_only else "live"

    if scope_raw in ("watchlist", "reserve"):
        if not token:
            raise HTTPException(status_code=401, detail="该 scope 需要登录")
        try:
            payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        except JWTError:
            raise HTTPException(status_code=401, detail="无效的认证凭据")
        if watchlist_user_id is not None:
            if not payload.get("is_admin"):
                raise HTTPException(status_code=403, detail="仅管理员可指定 watchlist_user_id")
            user = db.query(User).filter(User.id == int(watchlist_user_id)).first()
            if not user:
                raise HTTPException(status_code=404, detail="指定用户不存在")
        else:
            username = payload.get("sub")
            user = db.query(User).filter(User.username == username).first() if username else None
            if not user:
                if payload.get("is_admin"):
                    raise HTTPException(
                        status_code=400,
                        detail="管理员查询自选股或储备箱时请指定 watchlist_user_id",
                    )
                raise HTTPException(status_code=401, detail="用户不存在")
        extra_meta["watchlist_user_id"] = int(user.id)
        pool_label = "自选股" if scope_raw == "watchlist" else "储备箱"
        if scope_raw == "watchlist":
            stock_codes = [
                str(i.stock_code).strip()
                for i in db.query(Watchlist).filter(Watchlist.user_id == user.id).all()
            ]
        else:
            stock_codes = [
                str(i.stock_code).strip()
                for i in db.query(SBBRReserveBox).filter(SBBRReserveBox.user_id == user.id).all()
            ]
        stock_codes = _norm_pool_codes(stock_codes)
        stock_codes = _apply_board_segment(stock_codes)
        if not stock_codes:
            return JSONResponse(
                {
                    **_sbbr_meta(
                        pool_source,
                        f"{pool_label}为空" + ("（板型过滤后无匹配）" if seg_list else ""),
                    ),
                    "data": [],
                    "total": 0,
                }
            )
    elif scope_raw == "industry_board":
        from backend_api.models import IndustryBoardConstituent
        from backend_api.utils.bk_board_code import resolve_industry_board_codes

        bcodes = resolve_industry_board_codes(
            db, _normalize_gms_board_codes(industry_board_code)
        )
        if not bcodes:
            raw = _normalize_gms_board_codes(industry_board_code)
            raise HTTPException(
                status_code=400,
                detail=f"未找到行业板块：{('、'.join(raw) if raw else '请传 industry_board_code')}",
            )
        rows_ib = (
            db.query(IndustryBoardConstituent)
            .filter(IndustryBoardConstituent.board_code.in_(bcodes))
            .all()
        )
        stock_codes = _norm_pool_codes(
            [str(getattr(r, "stock_code", "") or "").strip() for r in rows_ib]
        )
        stock_codes = _apply_board_segment(stock_codes)
        extra_meta["industry_board_codes"] = bcodes
        if effective_max < 2000:
            effective_max = 2000
        if not stock_codes:
            return JSONResponse(
                {
                    **_sbbr_meta(
                        pool_source,
                        f"行业板块「{'、'.join(bcodes)}」成分股为空或板型过滤后无匹配",
                    ),
                    "data": [],
                    "total": 0,
                }
            )
    elif scope_raw == "concept_board":
        from backend_api.models import ConceptBoardConstituent
        from backend_api.utils.bk_board_code import resolve_concept_board_codes

        bcodes = _normalize_gms_board_codes(concept_board_code, upper=True)
        if not bcodes:
            raise HTTPException(status_code=400, detail="scope=concept_board 时需传 concept_board_code")
        try:
            resolved = resolve_concept_board_codes(db, bcodes)
            if resolved:
                bcodes = resolved
        except Exception:
            pass
        rows_cb = (
            db.query(ConceptBoardConstituent)
            .filter(ConceptBoardConstituent.board_code.in_(bcodes))
            .all()
        )
        stock_codes = _norm_pool_codes(
            [str(getattr(r, "stock_code", "") or "").strip() for r in rows_cb]
        )
        stock_codes = _apply_board_segment(stock_codes)
        extra_meta["concept_board_codes"] = bcodes
        if effective_max < 2000:
            effective_max = 2000
        if not stock_codes:
            return JSONResponse(
                {
                    **_sbbr_meta(
                        pool_source,
                        f"概念板块「{'、'.join(bcodes)}」成分股为空或板型过滤后无匹配",
                    ),
                    "data": [],
                    "total": 0,
                }
            )
    elif scope_raw == "single":
        resolved = _resolve_gms_stock_code_from_input(db, stock_code or "")
        if not resolved:
            raise HTTPException(status_code=400, detail="未找到匹配的股票，请检查代码或名称")
        if not (str(resolved).isdigit() and len(str(resolved)) == 6):
            raise HTTPException(status_code=400, detail="做小做底策略暂仅支持 A 股个股")
        stock_codes = [str(resolved).zfill(6)]
        extra_meta["stock_code"] = stock_codes[0]
        # 个股模式：只算这一只，不按板型再过滤
        if effective_max < 10:
            effective_max = 10
    elif scope_raw == "market" and seg_list and not trace_only:
        # 全市场现算 + 板型：先做小宇宙再按代码段收窄。只读采集信号时不建宇宙，直接按代码段过滤 trace。
        if engine is None:
            cfg = cm.get_config(cid)
            engine = SBBRStrategyEngine(db_session=db, config=cfg)
        universe = engine.loader.build_size_universe(cfg, trade_date=trade_date)
        stock_codes = _apply_board_segment([str(u.get("code") or "") for u in universe])
        if not stock_codes:
            return JSONResponse(
                {
                    **_sbbr_meta("live", "做小宇宙在所选板型下无匹配股票"),
                    "data": [],
                    "total": 0,
                }
            )

    # 个股：绕过做小/筑底硬筛（仍计算并返回 size_ok、bottom_matched），对齐 URT skip_filters
    eff_require_size = False if scope_raw == "single" else require_size
    eff_require_bottom = False if scope_raw == "single" else require_bottom

    if trace_only:
        # 先多取再按范围过滤，避免 limit 截在板块/自选过滤之前。
        # 个股固定取未按入场过滤的记录，以便区分「完全没有采集」和「有记录但不是入场」。
        loaded = load_traces(
            db,
            trade_date=trade_date,
            config_id=cid,
            entry_only=False if scope_raw == "single" else entry_only,
            limit=2000,
        )
        pooled = _sbbr_filter_trace_rows(
            loaded,
            stock_codes=stock_codes,
            seg_list=seg_list,
            require_bottom=eff_require_bottom,
            require_size=eff_require_size,
            effective_max=effective_max,
        )
        # 个股：不按「仅入场」隐藏行，始终展示该股明细（入场与否看 entry_signal 列）
        rows = pooled
        if scope_raw == "single" and stock_codes and not pooled:
            once_rows, once_msg = await _sbbr_calc_single_once(
                db,
                engine=engine,
                cfg=cfg or cm.get_config(cid),
                codes=list(stock_codes),
                trade_date=trade_date,
                entry_only=entry_only,
                effective_max=effective_max,
            )
            _sbbr_attach_role_tags(
                db,
                once_rows,
                scope_raw=scope_raw,
                board_code_source=board_code_source,
                industry_codes=extra_meta.get("industry_board_codes") or [],
                concept_codes=extra_meta.get("concept_board_codes") or [],
            )
            _sbbr_attach_industry_names(db, once_rows, board_code_source=board_code_source)
            return JSONResponse(
                {
                    **_sbbr_meta("live_once", once_msg),
                    "data": once_rows,
                    "total": len(once_rows),
                    "single_calc_once": True,
                }
            )
        _sbbr_attach_role_tags(
            db,
            rows,
            scope_raw=scope_raw,
            board_code_source=board_code_source,
            industry_codes=extra_meta.get("industry_board_codes") or [],
            concept_codes=extra_meta.get("concept_board_codes") or [],
        )
        _sbbr_attach_industry_names(db, rows, board_code_source=board_code_source)
        trace_msg = None
        if not rows:
            trace_msg = _sbbr_trace_empty_message(
                scope_raw,
                entry_only=entry_only,
                narrowed=bool(seg_list) or stock_codes is not None,
            )
        return JSONResponse(
            {
                **_sbbr_meta("trace", trace_msg),
                "data": rows,
                "total": len(rows),
            }
        )

    if engine is None:
        cfg = cm.get_config(cid)
        engine = SBBRStrategyEngine(db_session=db, config=cfg)

    loop = asyncio.get_event_loop()
    codes_arg = stock_codes

    def _run():
        return engine.screen(
            codes=codes_arg,
            date=trade_date,
            config=cfg,
            # 个股始终出明细行，不因无入场信号而丢弃
            require_entry=False if scope_raw == "single" else entry_only,
            require_size=eff_require_size,
            require_bottom=eff_require_bottom,
            max_results=effective_max,
            always_return=scope_raw == "single",
        )

    rows = await loop.run_in_executor(None, _run)
    _sbbr_attach_role_tags(
        db,
        rows,
        scope_raw=scope_raw,
        board_code_source=board_code_source,
        industry_codes=extra_meta.get("industry_board_codes") or [],
        concept_codes=extra_meta.get("concept_board_codes") or [],
    )
    _sbbr_attach_industry_names(db, rows, board_code_source=board_code_source)
    live_msg: Optional[str] = None
    if scope_raw == "single":
        if not rows:
            live_msg = "该股行情不足或无法计算策略明细"
        elif rows[0].get("calc_ok") is False:
            live_msg = "该股行情不足或无法完整计算，仍展示占位明细"
        elif entry_only and not rows[0].get("entry_signal"):
            live_msg = "该股无入场信号，仍展示策略明细"
        elif not rows[0].get("size_ok"):
            live_msg = "该股未通过做小过滤，仍展示策略明细（可展开「明细」查看市值/流通股）"
    return JSONResponse(
        {
            **_sbbr_meta("live", live_msg),
            "data": rows,
            "total": len(rows),
        }
    )


def _sbbr_resolve_trace_asof_dates(
    db: Session,
    *,
    config_id: int,
    requested_date: Optional[str],
) -> tuple:
    """只读采集路径：用 sbbr_signal_trace 对齐基准日，避免扫 historical_quotes。

    返回 (trade_date, data_max_date)，均为 YYYY-MM-DD。
    无任何采集记录时退回请求日或今天。
    """
    from sqlalchemy import func

    from backend_api.models import SBBRSignalTrace

    today_s = datetime.now().strftime("%Y-%m-%d")
    raw = (requested_date or "").strip()[:10] or None
    if raw:
        try:
            datetime.strptime(raw, "%Y-%m-%d")
        except ValueError:
            raw = None

    max_d = (
        db.query(func.max(SBBRSignalTrace.trade_date))
        .filter(SBBRSignalTrace.config_id == int(config_id))
        .scalar()
    )
    if max_d is None:
        # 该版本尚无采集：再试全表最新采集日，仍无则用请求日/今天
        max_d = db.query(func.max(SBBRSignalTrace.trade_date)).scalar()
    if max_d is None:
        fallback = raw or today_s
        return fallback, fallback

    max_s = max_d.strftime("%Y-%m-%d") if hasattr(max_d, "strftime") else str(max_d)[:10]
    if not raw:
        return max_s, max_s

    asof = (
        db.query(func.max(SBBRSignalTrace.trade_date))
        .filter(
            SBBRSignalTrace.config_id == int(config_id),
            SBBRSignalTrace.trade_date <= raw,
        )
        .scalar()
    )
    if asof is None:
        asof = (
            db.query(func.max(SBBRSignalTrace.trade_date))
            .filter(SBBRSignalTrace.trade_date <= raw)
            .scalar()
        )
    if asof is None:
        return max_s, max_s
    asof_s = asof.strftime("%Y-%m-%d") if hasattr(asof, "strftime") else str(asof)[:10]
    return asof_s, max_s


def _sbbr_filter_trace_rows(
    rows: List[Dict[str, Any]],
    *,
    stock_codes: Optional[List[str]],
    seg_list: List[str],
    require_bottom: bool,
    require_size: bool,
    effective_max: int,
) -> List[Dict[str, Any]]:
    """按范围、板型、做小/筑底过滤已采集信号，不触发策略计算。"""
    from backend_api.utils.cn_listed_board_filter import (
        filter_stock_codes_by_board_segments,
    )

    def _norm(code: Any) -> str:
        return _normalize_stock_code_for_gms_pool(str(code or ""))

    if stock_codes is not None:
        allow = {_norm(c) for c in stock_codes if _norm(c)}
        rows = [r for r in rows if _norm(r.get("code")) in allow]
    elif seg_list:
        row_codes = [_norm(r.get("code")) for r in rows]
        keep = set(filter_stock_codes_by_board_segments(row_codes, seg_list))
        rows = [r for r in rows if _norm(r.get("code")) in keep]
    if require_bottom:
        rows = [r for r in rows if r.get("bottom_matched")]
    if require_size:
        rows = [r for r in rows if r.get("size_ok")]
    cap = max(int(effective_max or 0), 0)
    return rows[:cap] if cap else []


def _sbbr_source_label(source: str) -> str:
    if source == "trace":
        return "预计算"
    if source == "live_once":
        return "单独计算"
    return "实时计算"


def _sbbr_single_live_once_message(rows: List[Dict[str, Any]], *, entry_only: bool) -> str:
    """个股无采集记录、补算一次后的说明。结果不写回 sbbr_signal_trace。"""
    base = "该股在该基准日没有已采集信号，已单独计算一次（未写入每日采集）"
    if not rows:
        return base + "，行情不足或无法计算"
    row0 = rows[0] or {}
    if row0.get("calc_ok") is False:
        return base + "，行情不足或无法完整计算，仍展示占位明细"
    if entry_only and not row0.get("entry_signal"):
        return base + "，无入场信号，仍展示策略明细"
    if not row0.get("size_ok"):
        return base + "。该股未通过做小过滤，仍展示策略明细"
    return base


async def _sbbr_calc_single_once(
    db: Session,
    *,
    engine,
    cfg,
    codes: List[str],
    trade_date: str,
    entry_only: bool,
    effective_max: int,
) -> tuple:
    """只算给定代码，基准日用采集对齐结果，避免全表 MAX(date)。

    个股始终返回明细行：忽略仅入场过滤；算不全时返回占位行。
    """
    from backend_core.strategies.sbbr.strategy_engine import (
        SBBRStrategyEngine,
        build_sbbr_insufficient_row,
    )

    if engine is None:
        engine = SBBRStrategyEngine(db_session=db, config=cfg)
    loop = asyncio.get_event_loop()
    codes_arg = list(codes)

    def _run():
        return engine.screen(
            codes=codes_arg,
            date=trade_date,
            resolved_asof=trade_date,
            config=cfg,
            require_entry=False,
            require_size=False,
            require_bottom=False,
            max_results=effective_max,
            always_return=True,
        )

    rows = await loop.run_in_executor(None, _run)
    if not rows and codes_arg:
        name = ""
        try:
            info = engine.loader.load_share_map(codes_arg, as_of_date=trade_date) or {}
            name = str((info.get(codes_arg[0]) or {}).get("name") or "")
        except Exception:
            name = ""
        rows = [
            build_sbbr_insufficient_row(
                codes_arg[0],
                name=name,
                trade_date=trade_date,
                reason="insufficient_bars",
            )
        ]
    return rows, _sbbr_single_live_once_message(rows, entry_only=entry_only)


def _sbbr_trace_empty_message(scope_raw: str, *, entry_only: bool, narrowed: bool) -> str:
    if scope_raw == "single":
        msg = "该股在该基准日没有已采集的做小做底信号"
    elif narrowed:
        msg = "所选范围内没有已采集的做小做底信号"
    else:
        msg = "该基准日没有已采集的做小做底信号"
    if entry_only:
        msg += "（已勾选仅入场）"
    return msg


def _sbbr_attach_role_tags(
    db: Session,
    rows: List[Dict[str, Any]],
    *,
    scope_raw: str,
    board_code_source: Optional[str],
    industry_codes: List[str],
    concept_codes: List[str],
) -> None:
    """industry/concept scope 时为 SBBR 结果挂 role_tags。"""
    if scope_raw not in ("industry_board", "concept_board") or not rows:
        return
    try:
        from backend_api.utils.board_code_source import DEFAULT_BOARD_CODE_SOURCE
        from backend_core.board_roles.service import (
            enrich_screening_results_with_role_tags,
        )

        _role_src = board_code_source or DEFAULT_BOARD_CODE_SOURCE
        if scope_raw == "industry_board":
            enrich_screening_results_with_role_tags(
                db,
                rows,
                board_type="industry",
                board_codes=industry_codes or [],
                board_code_source=_role_src,
            )
        else:
            enrich_screening_results_with_role_tags(
                db,
                rows,
                board_type="concept",
                board_codes=concept_codes or [],
                board_code_source=_role_src,
            )
    except Exception as _role_ex:
        logger.warning("SBBR 挂载板块 role_tags 失败: %s", _role_ex)


def _sbbr_attach_industry_names(
    db: Session,
    rows: List[Dict[str, Any]],
    *,
    board_code_source: Optional[str] = None,
) -> None:
    """为 SBBR 列表补全同花顺口径「所属行业板块」名称。"""
    if not rows:
        return
    try:
        from backend_api.utils.board_code_source import DEFAULT_BOARD_CODE_SOURCE
        from backend_api.utils.industry_board_query import (
            batch_industry_board_names_by_stock_codes,
        )
    except Exception:
        return

    # 策略信号列表固定同花顺行业口径
    src = DEFAULT_BOARD_CODE_SOURCE
    codes: List[str] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        code = _normalize_stock_code_for_gms_pool(
            str(r.get("code") or r.get("symbol") or "").strip()
        )
        if code and code.isdigit() and len(code) == 6:
            codes.append(code)
    codes = list(dict.fromkeys(codes))
    if not codes:
        return

    try:
        name_map = batch_industry_board_names_by_stock_codes(
            db, codes, board_code_source=src
        ) or {}
    except Exception as ex:
        logger.warning("SBBR 批量取同花顺行业名失败: %s", ex)
        name_map = {}

    for r in rows:
        if not isinstance(r, dict):
            continue
        code = _normalize_stock_code_for_gms_pool(
            str(r.get("code") or r.get("symbol") or "").strip()
        )
        display = str(name_map.get(code) or "").strip() if code else ""
        if display:
            r["industry_board_name"] = display
            r["sector_name"] = display
            r["sector_name_source"] = "tonghuashun"
        else:
            r.setdefault("industry_board_name", None)
            r.setdefault("sector_name", None)
            r.setdefault("sector_name_source", "none")


@router.get("/rpe-strategy")
async def get_rpe_strategy(
    scope: str = Query("cn", description="cn|watchlist|industry_board|concept_board|index_board|single"),
    date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    config_id: Optional[int] = Query(None),
    entry_only: bool = Query(False),
    signal_type: Optional[str] = Query(None, description="catch_up|lead"),
    board_code: Optional[str] = Query(None, description="兼容单板块代码"),
    industry_board_code: Optional[List[str]] = Query(
        None, description="scope=industry_board 时：行业板块代码，可多选"
    ),
    concept_board_code: Optional[List[str]] = Query(
        None, description="scope=concept_board 时：概念板块代码，可多选"
    ),
    index_board_code: Optional[List[str]] = Query(
        None, description="scope=index_board 时：指数板块代码，可多选"
    ),
    board_code_source: Optional[str] = Query(
        None,
        description="行业/概念/指数板块代码来源，默认 tonghuashun；用于龙头/中军 role_tags",
    ),
    stock_code: Optional[str] = Query(
        None, description="scope=single 时：股票代码或名称（如 000001 / 平安银行）"
    ),
    code: Optional[List[str]] = Query(
        None,
        description="限定重算的 A 股代码列表；全市场跨口径对照时必传当前列表代码",
    ),
    adjust: Optional[str] = Query(
        None,
        description="价格口径：未传则跟随当前配置 price_adjust；none / qfq",
    ),
    factor_source: str = Query(
        "auto",
        description="前复权因子源：auto|sina|baostock（仅 adjust=qfq 生效）",
    ),
    refresh_factor: bool = Query(False, description="强制重新拉取复权因子"),
    trace_only: bool = Query(False),
    max_results: Optional[int] = Query(200, ge=1, le=2000),
    token: Optional[str] = Depends(oauth2_scheme_optional),
    db: Session = Depends(get_db),
):
    """
    比价效应（RPE）选股。
    scope=single：按个股所属行业（无则概念）板块建簇，计算相对基准的 Z-Score/KDE/信号；
    跳过「仅有信号才返回」过滤，始终返回该股策略明细（含区间内 in_band）。
    scope=industry_board|concept_board|index_board：返回所选板块成分股策略结果，默认包含未出现信号的股票；
    勾选「仅入场信号」或指定 signal_type 时仍按条件过滤。
    scope=watchlist：按自选股代码列表解析所属板块后计算信号。
    adjust 未传时跟随配置 price_adjust；跨口径对照现算不回写 rpe_signal_trace。
    """
    try:
        from backend_core.strategies.rpe.frontend_interface import RPEFrontendInterface
        from backend_api.models import User, Watchlist
    except Exception as e:
        return JSONResponse(
            status_code=503,
            content={"success": False, "message": f"RPE 模块不可用: {e}", "data": []},
        )

    scope_raw = (scope or "cn").strip().lower()
    if scope_raw == "all":
        scope_raw = "cn"

    try:
        from backend_core.strategies.rpe.config import RPEConfigManager

        _rpe_cfg = RPEConfigManager().get_config(config_id)
    except Exception:
        _rpe_cfg = {}
    cfg_adjust = str((_rpe_cfg or {}).get("price_adjust") or "none").strip().lower() or "none"
    if cfg_adjust not in ("none", "qfq"):
        cfg_adjust = "none"
    if adjust in (None, ""):
        adjust_n = cfg_adjust
    else:
        adjust_n = str(adjust).strip().lower()
        if adjust_n not in ("none", "qfq"):
            raise HTTPException(status_code=400, detail="adjust 仅支持 none 或 qfq")
    cfg_scan_kind = str(((_rpe_cfg or {}).get("scan") or {}).get("board_kind") or "concept").strip().lower()
    if cfg_scan_kind not in ("industry", "concept", "index"):
        cfg_scan_kind = "concept"

    codes = None
    board_codes = None
    board_kind = "industry"
    extra_meta: Dict[str, Any] = {}
    include_no_signal = False
    watchlist_name_map: Dict[str, str] = {}

    # 显式 code 列表：全市场前复权重算 / 限定子集
    qfq_codes: List[str] = []
    if code:
        for c in code:
            n = _normalize_stock_code_for_gms_pool(str(c or "").strip())
            if n and n.isdigit() and len(n) == 6:
                qfq_codes.append(n)
        qfq_codes = list(dict.fromkeys(qfq_codes))

    if scope_raw in ("watchlist", "single"):
        if scope_raw == "single":
            if not stock_code or not str(stock_code).strip():
                raise HTTPException(status_code=400, detail="单股范围需要填写股票代码或名称")
            resolved = _resolve_gms_stock_code_from_input(db, stock_code)
            if not resolved:
                raise HTTPException(status_code=400, detail="未找到匹配的股票，请检查代码或名称")
            if not (str(resolved).isdigit() and len(str(resolved)) == 6):
                raise HTTPException(status_code=400, detail="比价效应策略暂仅支持 A 股个股")
            codes = [str(resolved).zfill(6)]
            extra_meta["stock_code"] = codes[0]
            # 单股：展示完整策略明细（含未触发买点）
            include_no_signal = True
        else:
            if not token:
                raise HTTPException(status_code=401, detail="watchlist 需要登录")
            try:
                payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
                username = payload.get("sub")
                user = db.query(User).filter(User.username == username).first()
                if not user:
                    raise HTTPException(status_code=401, detail="用户不存在")
            except JWTError:
                raise HTTPException(status_code=401, detail="无效的认证凭据")
            wl_rows = db.query(Watchlist).filter(Watchlist.user_id == user.id).all()
            codes = []
            for i in wl_rows:
                n = _normalize_stock_code_for_gms_pool(str(i.stock_code).strip())
                if n and n.isdigit() and len(n) == 6:
                    codes.append(n)
                    sn = str(getattr(i, "stock_name", None) or "").strip()
                    if sn:
                        watchlist_name_map[n] = sn
            codes = list(dict.fromkeys(codes))
            if not codes:
                return JSONResponse(
                    {
                        "success": True,
                        "data": [],
                        "total": 0,
                        "strategy_name": "比价效应",
                        "scope": scope_raw,
                        "message": "自选股为空或无有效 A 股代码",
                    }
                )
    elif scope_raw == "industry_board":
        board_kind = "industry"
        board_codes = _normalize_gms_board_codes(industry_board_code) or (
            [board_code] if board_code else []
        )
        if not board_codes:
            raise HTTPException(status_code=400, detail="industry_board 需要选择行业板块")
        try:
            from backend_api.utils.bk_board_code import resolve_industry_board_codes

            board_codes = resolve_industry_board_codes(db, board_codes)
        except Exception:
            pass
        if not board_codes:
            raise HTTPException(status_code=400, detail="未找到有效的行业板块代码")
        # 板块扫描：同时返回未触发 catch_up/lead 的成分股
        include_no_signal = True
    elif scope_raw == "concept_board":
        board_kind = "concept"
        board_codes = _normalize_gms_board_codes(concept_board_code, upper=True) or (
            [board_code] if board_code else []
        )
        if not board_codes:
            raise HTTPException(status_code=400, detail="concept_board 需要选择概念板块")
        try:
            from backend_api.utils.bk_board_code import resolve_concept_board_codes

            resolved = resolve_concept_board_codes(db, board_codes)
            if resolved:
                board_codes = resolved
        except Exception:
            pass
        if not board_codes:
            raise HTTPException(status_code=400, detail="未找到有效的概念板块代码")
        include_no_signal = True
    elif scope_raw == "index_board":
        board_kind = "index"
        board_codes = _normalize_gms_board_codes(index_board_code) or (
            [board_code] if board_code else []
        )
        if not board_codes:
            raise HTTPException(status_code=400, detail="index_board 需要选择指数板块")
        try:
            from backend_api.utils.bk_board_code import resolve_index_board_codes

            resolved = resolve_index_board_codes(db, board_codes)
            if resolved:
                board_codes = resolved
        except Exception:
            pass
        if not board_codes:
            raise HTTPException(status_code=400, detail="未找到有效的指数板块代码")
        include_no_signal = True
    elif scope_raw == "cn":
        # 全市场扫描口径跟随配置 scan.board_kind（旧 default=concept，rpe_v2=industry）
        board_kind = cfg_scan_kind
    else:
        raise HTTPException(
            status_code=400,
            detail="scope 仅支持 cn|watchlist|industry_board|concept_board|index_board|single",
        )

    # 全市场且口径与配置一致：允许读预计算，不要求 codes。
    # 仅跨口径全市场对照时，保留分批 codes 现算。
    if scope_raw == "cn" and adjust_n != cfg_adjust:
        if not qfq_codes:
            raise HTTPException(
                status_code=400,
                detail="全市场跨口径对照请先刷新筛选，再对当前列表执行（需传 code）",
            )
        codes = qfq_codes
        include_no_signal = True
    elif qfq_codes and scope_raw == "cn" and adjust_n == cfg_adjust:
        codes = qfq_codes
        include_no_signal = True

    # 单股明细时不强制 entry_only（与 URT 对齐：直接看策略信号）
    # 行业/概念板块：保留用户勾选的「仅入场」；未勾选时 include_no_signal 返回无信号成分股
    effective_entry_only = False if scope_raw == "single" else entry_only
    # 前复权重算列表：返回全部目标股，便于对照更新整表
    if adjust_n == "qfq" and codes:
        effective_entry_only = False
        include_no_signal = True
    # 勾选「仅入场」时无需强制 include_no_signal（引擎会按 entry_signal 过滤）
    if effective_entry_only:
        include_no_signal = False

    # 板块全成分展示：放宽上限，避免无信号股被截断
    effective_max = max_results or 200
    if scope_raw in ("industry_board", "concept_board", "index_board") and effective_max < 2000:
        effective_max = 2000
    if adjust_n == "qfq" and codes and effective_max < len(codes):
        effective_max = min(2000, len(codes))

    # 长耗时计算在线程池中用独立 Session；请求级 db 提前归还连接池，避免拖死其它接口（如观察池 add）
    try:
        db.close()
    except Exception:
        pass

    loop = asyncio.get_event_loop()
    _codes = codes
    _board_codes = board_codes
    _board_kind = board_kind
    _entry_only = effective_entry_only
    _signal_type = None if scope_raw == "single" else signal_type
    _trace_only = (
        trace_only
        and adjust_n == cfg_adjust
        and scope_raw == "cn"
        and not board_codes
        and not codes
    )
    _include_no_signal = include_no_signal
    _scope_for_engine = scope_raw if scope_raw == "cn" else "cn"
    _adjust = adjust_n
    _factor_source = (factor_source or "auto").strip().lower() or "auto"
    _refresh_factor = bool(refresh_factor)
    try:
        from backend_api.utils.board_code_source import DEFAULT_BOARD_CODE_SOURCE as _DEF_SRC

        _board_code_source = board_code_source or _DEF_SRC
    except Exception:
        _board_code_source = board_code_source or "tonghuashun"

    def _run():
        return RPEFrontendInterface.get_selection_results(
            date=date,
            config_id=config_id,
            scope=_scope_for_engine,
            codes=_codes,
            board_codes=_board_codes,
            board_kind=_board_kind,
            board_code_source=_board_code_source,
            entry_only=_entry_only,
            signal_type=_signal_type,
            trace_only=_trace_only,
            max_results=effective_max,
            include_no_signal=_include_no_signal,
            adjust=_adjust,
            factor_source=_factor_source,
            refresh_factor=_refresh_factor,
        )

    try:
        result = await asyncio.wait_for(
            loop.run_in_executor(None, _run),
            timeout=RPE_SCREENING_TIMEOUT,
        )
    except asyncio.TimeoutError:
        logger.warning("RPE 选股超时(%ss)，scope=%s adjust=%s", RPE_SCREENING_TIMEOUT, scope_raw, adjust_n)
        raise HTTPException(
            status_code=504,
            detail=f"RPE选股计算超时（超过{RPE_SCREENING_TIMEOUT}秒），请缩小范围或稍后重试",
        )

    data_rows = result.get("data") or []
    if scope_raw in ("industry_board", "concept_board", "index_board") and isinstance(data_rows, list) and data_rows:
        role_db = None
        try:
            from backend_api.utils.board_code_source import DEFAULT_BOARD_CODE_SOURCE
            from backend_core.board_roles.service import (
                enrich_screening_results_with_role_tags,
            )

            role_db = SessionLocal()
            _role_src = board_code_source or DEFAULT_BOARD_CODE_SOURCE
            enrich_screening_results_with_role_tags(
                role_db,
                data_rows,
                board_type=board_kind,
                board_codes=board_codes or [],
                board_code_source=_role_src,
            )
        except Exception as _role_ex:
            logger.warning("RPE 挂载板块 role_tags 失败: %s", _role_ex)
        finally:
            if role_db is not None:
                try:
                    role_db.close()
                except Exception:
                    pass

    # 列表展示兜底：名称 + 板块（同花顺行业优先）
    if isinstance(data_rows, list) and data_rows:
        enrich_db = None
        try:
            enrich_db = SessionLocal()
            _enrich_rpe_rows_with_stock_names(
                enrich_db,
                data_rows,
                fallback_name_map=watchlist_name_map or None,
            )
            _enrich_rpe_rows_with_sector_names(
                enrich_db,
                data_rows,
                board_code_source=_board_code_source,
                prefer_ths_industry=scope_raw
                not in ("industry_board", "concept_board", "index_board"),
            )
        except Exception as _enrich_ex:
            logger.warning("RPE 选股名称/板块补全失败: %s", _enrich_ex)
        finally:
            if enrich_db is not None:
                try:
                    enrich_db.close()
                except Exception:
                    pass

    return JSONResponse(
        {
            "success": True,
            "data": data_rows,
            "total": result.get("total") or 0,
            "search_date": result.get("search_date"),
            "strategy_name": "比价效应",
            "scope": scope_raw,
            "config_id": result.get("config_id"),
            "source": result.get("source"),
            "price_adjust": result.get("price_adjust") or adjust_n,
            "message": result.get("message"),
            "need_precompute": result.get("need_precompute"),
            "board_kind": result.get("board_kind") or (
                board_kind
                if scope_raw in ("industry_board", "concept_board", "index_board", "cn")
                else None
            ),
            "board_codes": board_codes,
            **extra_meta,
        }
    )


@router.get("/csb-strategy")
async def get_csb_strategy(
    scope: str = Query(
        "market",
        description="market|watchlist|single|industry_board|concept_board",
    ),
    date: Optional[str] = Query(None, description="筛选基准日 YYYY-MM-DD"),
    config_id: Optional[int] = Query(None, ge=1, description="CSB 参数版本 ID"),
    trace_only: bool = Query(False, description="仅读 csb_signal_trace（建议 scope=market）"),
    signal_type: Optional[str] = Query(None, description="CSB_PROBE|CSB_BREAKOUT 等"),
    entry_only: bool = Query(True, description="仅返回入场信号"),
    strict_quality: bool = Query(
        False,
        description="跨年验证严选过滤：分≥80、通道宽≥2%、回踩4–5次、单行业≤3只",
    ),
    cn_board_segment: Optional[List[str]] = Query(
        None,
        description="可选 A 股板型（可多选）: ALL/MAIN/CYB/SZ_SME/KCB/BJ；不传=不限",
    ),
    industry_board_code: Optional[List[str]] = Query(
        None, description="scope=industry_board 时：行业板块 BK 编码，可多选"
    ),
    concept_board_code: Optional[List[str]] = Query(
        None, description="scope=concept_board 时：概念板块代码，可多选"
    ),
    stock_code: Optional[str] = Query(None, description="scope=single 时：股票代码或名称"),
    max_results: Optional[int] = Query(
        10000, ge=1, le=10000, description="最大返回条数；默认不按 200 截断"
    ),
    token: Optional[str] = Depends(oauth2_scheme_optional),
    db: Session = Depends(get_db),
):
    """CSB 通道粘合突破选股。"""
    try:
        from backend_core.strategies.csb.config import CSBConfigManager
        from backend_core.strategies.csb.frontend_interface import CSBFrontendInterface
        from backend_api.models import User, Watchlist
        from backend_api.utils.cn_listed_board_filter import (
            filter_stock_codes_by_board_segments,
        )
    except Exception as e:
        return JSONResponse(
            status_code=503,
            content={"success": False, "message": f"CSB 模块不可用: {e}", "data": []},
        )

    scope_raw = (scope or "market").strip().lower()
    if scope_raw in ("cn", "all"):
        scope_raw = "market"
    allowed = ("market", "watchlist", "single", "industry_board", "concept_board")
    if scope_raw not in allowed:
        raise HTTPException(status_code=400, detail=f"scope 仅支持 {'|'.join(allowed)}")

    seg_list = _gms_normalize_cn_board_segment_query(cn_board_segment)
    seg_joined = ",".join(seg_list) if seg_list else ""
    seg_label = _gms_cn_board_seg_label(seg_list) if seg_list else ""

    def _apply_seg(codes: List[str]) -> List[str]:
        if not seg_list:
            return codes
        return filter_stock_codes_by_board_segments(codes, seg_list)

    def _filter_rows_by_seg(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if not seg_list or not rows:
            return rows
        codes = [str(r.get("code") or "").strip() for r in rows]
        keep = set(filter_stock_codes_by_board_segments(codes, seg_list))
        return [r for r in rows if str(r.get("code") or "").strip() in keep]

    def _norm_codes(raw_codes: List[str]) -> List[str]:
        out: List[str] = []
        for c in raw_codes:
            n = _normalize_stock_code_for_gms_pool(str(c or "").strip())
            if n and n.isdigit() and len(n) == 6 and n not in out:
                out.append(n)
        return out

    stock_codes: Optional[List[str]] = None
    extra_meta: Dict[str, Any] = {
        "cn_board_segment": seg_joined or None,
        "cn_board_segments": list(seg_list) if seg_list else [],
        "cn_board_segment_label": seg_label or None,
    }

    if scope_raw == "single":
        if not stock_code or not str(stock_code).strip():
            raise HTTPException(status_code=400, detail="单股范围需要填写股票代码或名称")
        resolved = _resolve_gms_stock_code_from_input(db, stock_code)
        if not resolved:
            raise HTTPException(status_code=400, detail="未找到匹配的股票，请检查代码或名称")
        stock_codes = _apply_seg([str(resolved).zfill(6)])
        extra_meta["stock_code"] = stock_codes[0] if stock_codes else str(resolved).zfill(6)
    elif scope_raw == "watchlist":
        if not token:
            raise HTTPException(status_code=401, detail="watchlist 需要登录")
        try:
            payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
            username = payload.get("sub")
            user = db.query(User).filter(User.username == username).first()
            if not user:
                raise HTTPException(status_code=401, detail="用户不存在")
        except JWTError:
            raise HTTPException(status_code=401, detail="无效的认证凭据")
        stock_codes = _apply_seg(
            _norm_codes([str(i.stock_code) for i in db.query(Watchlist).filter(Watchlist.user_id == user.id).all()])
        )
        if not stock_codes:
            return JSONResponse(
                {
                    "success": True,
                    "data": [],
                    "total": 0,
                    "strategy_name": "CSB通道突破",
                    "scope": scope_raw,
                    "message": "自选股为空" + ("（板型过滤后无匹配）" if seg_list else ""),
                    **extra_meta,
                }
            )
    elif scope_raw == "industry_board":
        from backend_api.models import IndustryBoardConstituent
        from backend_api.utils.bk_board_code import resolve_industry_board_codes

        bcodes = resolve_industry_board_codes(db, _normalize_gms_board_codes(industry_board_code))
        if not bcodes:
            raise HTTPException(status_code=400, detail="请选择有效的行业板块")
        rows_ib = (
            db.query(IndustryBoardConstituent)
            .filter(IndustryBoardConstituent.board_code.in_(bcodes))
            .distinct()
            .all()
        )
        stock_codes = _apply_seg(_norm_codes([str(r.stock_code) for r in rows_ib if r.stock_code]))
        extra_meta["industry_board_codes"] = bcodes
        if not stock_codes:
            return JSONResponse(
                {
                    "success": True,
                    "data": [],
                    "total": 0,
                    "strategy_name": "CSB通道突破",
                    "scope": scope_raw,
                    "message": "行业板块在选定板型下无匹配成分股" if seg_list else "行业板块成分股为空",
                    **extra_meta,
                }
            )
    elif scope_raw == "concept_board":
        from backend_api.models import ConceptBoardConstituent

        bcodes = _normalize_gms_board_codes(concept_board_code, upper=True)
        if not bcodes:
            raise HTTPException(status_code=400, detail="请选择有效的概念板块")
        rows_cb = (
            db.query(ConceptBoardConstituent)
            .filter(ConceptBoardConstituent.board_code.in_(bcodes))
            .distinct()
            .all()
        )
        stock_codes = _apply_seg(_norm_codes([str(r.stock_code) for r in rows_cb if r.stock_code]))
        extra_meta["concept_board_codes"] = bcodes
        if not stock_codes:
            return JSONResponse(
                {
                    "success": True,
                    "data": [],
                    "total": 0,
                    "strategy_name": "CSB通道突破",
                    "scope": scope_raw,
                    "message": "概念板块在选定板型下无匹配成分股" if seg_list else "概念板块成分股为空",
                    **extra_meta,
                }
            )

    cm = CSBConfigManager()
    cm.ensure_default_row(db)
    cid = int(config_id) if config_id is not None else None
    if cid is None:
        from backend_api.models import CSBStrategyConfig

        row = (
            db.query(CSBStrategyConfig)
            .filter(CSBStrategyConfig.is_default.is_(True))
            .order_by(CSBStrategyConfig.id.asc())
            .first()
        )
        cid = int(row.id) if row else None

    trade_date = (str(date).strip()[:10] if date else None) or None

    # 全市场 + 优先读预计算：先只读 trace；无覆盖时由前端去掉 trace_only 再请求触发现算落库
    result = CSBFrontendInterface.screen(
        db,
        scope="all",
        limit=max_results,
        stock_codes=stock_codes,
        screening_date=trade_date,
        config_id=cid,
        prefer_cache=True,
        force_realtime=False,
        require_entry=entry_only,
        trace_only=bool(trace_only and scope_raw == "market"),
        persist_realtime=True,
    )
    data_rows = result.get("data") or []
    if signal_type:
        data_rows = [r for r in data_rows if str(r.get("signal_type") or "") == signal_type]
    # 全市场未预先收窄代码池时，按板型对结果再过滤
    if scope_raw == "market" and seg_list:
        data_rows = _filter_rows_by_seg(data_rows)

    asof_eff = str(result.get("search_date") or trade_date or "")[:10]
    market_index_above_ma20: Optional[bool] = None
    market_filter_warning: Optional[str] = None
    try:
        from backend_core.strategies.csb.backtest_runner import (
            _index_above_ma20_map,
            apply_csb_market_board_filters,
            filter_backtest_signals,
        )

        if asof_eff:
            idx_map = _index_above_ma20_map(db, [asof_eff])
            if isinstance(idx_map, dict):
                market_index_above_ma20 = idx_map.get(asof_eff)
        if market_index_above_ma20 is False:
            market_filter_warning = "当前基准日上证指数收盘低于 MA20（弱市环境），建议谨慎开仓或以观察为主。"

        if strict_quality and data_rows:
            cfg_eff = cm.get_config(db, cid) if cid is not None else cm.get_default_config()
            min_sc = float(cfg_eff.get("min_score") or 80.0)
            data_rows = [r for r in data_rows if float(r.get("score") or 0) >= min_sc]
            data_rows = filter_backtest_signals(data_rows, cfg_eff)
            board_cap = int((cfg_eff.get("backtest") or {}).get("max_signals_per_board") or 3)
            data_rows = apply_csb_market_board_filters(
                data_rows,
                index_above_ma20=market_index_above_ma20,
                max_signals_per_board=board_cap,
                drop_on_weak_market=False,
            )
        elif data_rows:
            data_rows = apply_csb_market_board_filters(
                data_rows,
                index_above_ma20=market_index_above_ma20,
                max_signals_per_board=0,
                drop_on_weak_market=False,
            )
    except Exception:
        pass

    # 补齐通道宽度(%)字段供前端直接展示
    for r in data_rows:
        if r.get("channel_width_pct") is None:
            try:
                hi = float(r.get("channel_upper"))
                lo = float(r.get("channel_lower"))
                cl = float(r.get("close"))
                if hi > 0 and lo > 0 and cl > 0:
                    r["channel_width_pct"] = round((hi - lo) / cl, 6)
            except (TypeError, ValueError):
                pass

    return JSONResponse(
        {
            "success": bool(result.get("success", True)),
            "data": data_rows,
            "total": len(data_rows),
            "search_date": result.get("search_date"),
            "strategy_name": result.get("strategy_name") or "CSB通道突破",
            "scope": scope_raw,
            "config_id": result.get("config_id", cid),
            "source": result.get("source"),
            "message": result.get("message"),
            "need_precompute": result.get("need_precompute"),
            "trace_only": bool(trace_only and scope_raw == "market"),
            "strict_quality": bool(strict_quality),
            "market_index_above_ma20": market_index_above_ma20,
            "market_filter_warning": market_filter_warning,
            **extra_meta,
        }
    )


# ---------------------------------------------------------------------------
# 统一垃圾股排雷过滤工具（供本模块内全部选股策略复用）
# ---------------------------------------------------------------------------

def build_trash_filter_config(
    overrides: Optional[Dict[str, Any]] = None,
    *,
    preset: Optional[str] = None,
):
    """构建垃圾股排雷配置，支持 standard/strict 预设与按策略覆盖默认阈值。"""
    from backend_core.analysis.trash_stock_filter import TrashStockFilterConfig

    p = str(preset or "standard").strip().lower()
    cfg = TrashStockFilterConfig.strict() if p == "strict" else TrashStockFilterConfig.standard()
    if isinstance(overrides, dict):
        for k, v in overrides.items():
            if hasattr(cfg, k) and v is not None:
                setattr(cfg, k, v)
    return cfg


def apply_trash_filter_to_screening_items(
    db: Session,
    items: List[Dict[str, Any]],
    *,
    trash_mode: str = "hard",
    exclude_trash: Optional[Union[str, int, bool]] = None,
    code_key: str = "code",
    name_key: str = "name",
    price_key: Optional[str] = None,
    asof_date: Optional[str] = None,
    config_overrides: Optional[Dict[str, Any]] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    统一供全部选股策略复用的垃圾股排雷过滤入口：
    - 默认 `trash_mode="hard"`：硬过滤直接剔除高危标的，同时给保留标的打上风险提示标签。
    - `trash_mode="shadow"`：保留全部股票，仅附加风险等级/分数/标签/是否命中硬过滤。
    - `exclude_trash=0/false`：完全跳过排雷过滤。
    """
    from backend_core.analysis.trash_stock_filter import apply_trash_stock_filter

    if exclude_trash is not None and not _qflag(exclude_trash, default=True):
        eff_mode = "off"
    else:
        eff_mode = str(trash_mode or "hard").strip().lower()
        if eff_mode not in ("hard", "shadow", "off"):
            eff_mode = "hard"

    cfg = build_trash_filter_config(config_overrides)
    try:
        return apply_trash_stock_filter(
            db,
            items,
            code_key=code_key,
            name_key=name_key,
            price_key=price_key,
            asof_date=asof_date,
            mode=eff_mode,
            config=cfg,
        )
    except Exception as e:
        logger.warning("apply_trash_filter_to_screening_items failed (fail-open): %s", e)
        return list(items), {
            "mode": eff_mode,
            "input_count": len(items),
            "output_count": len(items),
            "blocked_count": 0,
            "warned_count": 0,
            "error": str(e),
        }


@router.get("/trash-filter/config")
async def get_trash_filter_config():
    """查询垃圾股排雷默认阈值、分板块红线与规则说明。"""
    from dataclasses import asdict
    from backend_core.analysis.trash_stock_filter import BOARD_RULES

    cfg = build_trash_filter_config()
    return JSONResponse(
        {
            "success": True,
            "default_mode": "hard",
            "supported_modes": ["hard", "shadow", "off"],
            "supported_presets": ["standard", "strict"],
            "board_rules": BOARD_RULES,
            "config": asdict(cfg),
        }
    )


@router.post("/trash-filter/evaluate")
async def evaluate_trash_filter_endpoint(
    payload: Dict[str, Any] = Body(...),
    db: Session = Depends(get_db),
):
    """对任意股票列表执行统一垃圾股排雷打标 / 硬过滤。"""
    raw_items = payload.get("items")
    codes = payload.get("codes")
    if not raw_items and isinstance(codes, list):
        raw_items = [{"code": str(c).strip()} for c in codes if str(c).strip()]
    if not isinstance(raw_items, list):
        raise HTTPException(status_code=400, detail="items 或 codes 必须为列表")

    trash_mode = str(payload.get("trash_mode") or payload.get("mode") or "hard").strip().lower()
    asof_date = payload.get("asof_date")
    config_overrides = payload.get("config") if isinstance(payload.get("config"), dict) else None

    filtered, stats = apply_trash_filter_to_screening_items(
        db,
        raw_items,
        trash_mode=trash_mode,
        code_key=str(payload.get("code_key") or "code"),
        name_key=str(payload.get("name_key") or "name"),
        price_key=payload.get("price_key"),
        asof_date=asof_date,
        config_overrides=config_overrides,
    )
    return JSONResponse(
        {
            "success": True,
            "data": filtered,
            "stats": stats,
        }
    )

