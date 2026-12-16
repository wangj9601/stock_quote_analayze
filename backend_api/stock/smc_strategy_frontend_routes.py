# -*- coding: utf-8 -*-
"""SMC 独立策略前台 API：选股列表、单股历史追溯、可用参数版本。"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from backend_api.database import get_db
from backend_core.strategies.smc.config import SMCConfigManager
from backend_core.strategies.smc.frontend_interface import SMCFrontendInterface

router = APIRouter(prefix="/api/stock/smc-strategy", tags=["SMC Strategy Frontend"])


def _parse_csv(raw: Optional[str]) -> Optional[List[str]]:
    if not raw:
        return None
    items = [x.strip() for x in str(raw).replace("，", ",").split(",") if x.strip()]
    return items or None


@router.get("/configs")
def list_smc_frontend_configs(db: Session = Depends(get_db)) -> Dict[str, Any]:
    cm = SMCConfigManager()
    cm.ensure_default_config(db)
    rows = cm.list_configs(db, active_only=True)
    return {
        "success": True,
        "data": [
            {
                "id": int(r.id),
                "name": r.name,
                "version_label": r.version_label,
                "is_default": bool(r.is_default),
                "precompute_enabled": bool(r.precompute_enabled),
            }
            for r in rows
        ],
    }


@router.get("/screen")
def screen_smc_strategy(
    scope: str = Query("market", description="market | watchlist | industry_board | concept_board | single"),
    trade_date: Optional[str] = Query(None, description="基准日 YYYY-MM-DD"),
    config_id: Optional[int] = Query(None, description="参数版本 ID"),
    signal_type: Optional[str] = Query(None, description="SMC_SETUP | SMC_RETEST_CONFIRM | SMC_IDM_REVERSAL | SMC_BOS_PULLBACK"),
    entry_only: bool = Query(True, description="仅入场信号"),
    strict_quality: bool = Query(True, description="严选过滤（得分≥版本门槛且盈亏比达标）"),
    trace_only: bool = Query(True, description="全市场优先仅读预计算缓存"),
    stock_code: Optional[str] = Query(None, description="scope=single 时的股票代码"),
    stock_codes: Optional[str] = Query(None, description="逗号分隔代码列表（自选/板块展开传入）"),
    cn_board_segments: Optional[str] = Query(None, description="逗号分隔 A 股板型：MAIN,CYB,SZ_SME,KCB,BJ"),
    market_type: str = Query("CN"),
    limit: int = Query(200, ge=1, le=500),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    iface = SMCFrontendInterface()
    return iface.screen(
        db,
        scope=scope,
        trade_date=trade_date,
        config_id=config_id,
        signal_type=signal_type,
        entry_only=entry_only,
        strict_quality=strict_quality,
        trace_only=trace_only,
        stock_code=stock_code,
        stock_codes=_parse_csv(stock_codes),
        cn_board_segments=_parse_csv(cn_board_segments),
        market_type=market_type,
        limit=limit,
    )


@router.get("/history/{code}")
def get_smc_stock_history(
    code: str,
    config_id: Optional[int] = Query(None),
    start_date: Optional[str] = Query(None, description="开始日期 YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="结束日期 YYYY-MM-DD"),
    days: int = Query(180, ge=1, le=730),
    entry_only: bool = Query(False, description="仅看入场信号"),
    force_recompute: bool = Query(False, description="强制覆盖重算"),
    market_type: str = Query("CN"),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    iface = SMCFrontendInterface()
    return iface.stock_history(
        db,
        code=code,
        config_id=config_id,
        start_date=start_date,
        end_date=end_date,
        days=days,
        entry_only=entry_only,
        force_recompute=force_recompute,
        market_type=market_type,
    )
