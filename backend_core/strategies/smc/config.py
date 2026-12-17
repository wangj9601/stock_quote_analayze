# -*- coding: utf-8 -*-
"""SMC 独立策略常量、默认参数与多版本参数管理器（对标 CSBConfigManager）。"""

from __future__ import annotations

import copy
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from .json_safe import sanitize_for_pg_json

# 观察层与买入层信号常量
SMC_SETUP = "SMC_SETUP"
SMC_RETEST_CONFIRM = "SMC_RETEST_CONFIRM"
SMC_IDM_REVERSAL = "SMC_IDM_REVERSAL"
SMC_BOS_PULLBACK = "SMC_BOS_PULLBACK"

BUY_SIGNAL_TYPES = (
    SMC_RETEST_CONFIRM,
    SMC_IDM_REVERSAL,
    SMC_BOS_PULLBACK,
)
ALL_ENTRY_AND_SETUP_TYPES = (SMC_SETUP,) + BUY_SIGNAL_TYPES

# 出场/防守信号常量
SMC_STOP = "SMC_STOP"
SMC_CHOCH_EXIT = "SMC_CHOCH_EXIT"
SMC_TP1_PARTIAL = "SMC_TP1_PARTIAL"
SMC_TP2_LIQ = "SMC_TP2_LIQ"
SMC_TRAIL = "SMC_TRAIL"

EXIT_SIGNAL_TYPES = (
    SMC_STOP,
    SMC_CHOCH_EXIT,
    SMC_TP1_PARTIAL,
    SMC_TP2_LIQ,
    SMC_TRAIL,
)

# 扫描占位代码（与 CSB / URT 对齐）
SMC_TRACE_SCANNED_MARKER = "__SCANNED__"

SIGNAL_TYPE_LABELS_ZH: Dict[str, str] = {
    SMC_SETUP: "结构观察(等待回踩)",
    SMC_RETEST_CONFIRM: "回踩确认买点",
    SMC_IDM_REVERSAL: "二次诱盘反转买点",
    SMC_BOS_PULLBACK: "趋势延续回踩买点",
    SMC_STOP: "结构止损出场",
    SMC_CHOCH_EXIT: "看跌CHOCH离场",
    SMC_TP1_PARTIAL: "TP1保本减仓",
    SMC_TP2_LIQ: "TP2流动性止盈",
    SMC_TRAIL: "均线跟踪止盈",
}

DEFAULT_SMC_CONFIG: Dict[str, Any] = {
    "lookback_bars": 180,
    "fractal": 2,
    "min_abs_excess_pct": 0.8,
    "max_zone_distance_pct": 10.0,
    "sweep_lookback_days": 14,
    "min_rr_tp2": 1.5,
    "max_risk_pct": 12.0,
    "idm_max_chase_pct": 8.0,
    "enable_bos_pullback": False,
    "require_retest_confirmation": True,
    "weekly_bear_penalty": 8.0,
    # P1 可选 AB 对照开关（默认关闭，不改变基线）
    "ob_zone_mode": "full",  # full | body | mid_upper
    "skip_limit_locked_zone": False,
    "require_discount_on_entry": False,
    "max_entry_pd_pct": 75.0,
    "min_score": 70.0,
    "precompute_min_score": 50.0,
    "watch_setup_cap": 30,
    "exclude_st": True,
    "exit": {
        "trail_ma_period": 10,
        "move_sl_to_breakeven_on_tp1": True,
        "exit_on_bearish_choch": True,
        "max_hold_days": 20,
    },
}


def deep_merge_config(base: Dict[str, Any], override: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    if not isinstance(override, dict):
        return out
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge_config(out[k], v)
        elif v is not None:
            out[k] = copy.deepcopy(v)
    return out


class SMCConfigManager:
    """SMC 策略多版本参数管理器（smc_strategy_configs）。"""

    def get_default_config(self) -> Dict[str, Any]:
        return copy.deepcopy(DEFAULT_SMC_CONFIG)

    def merge_config(self, params: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        return deep_merge_config(DEFAULT_SMC_CONFIG, params)

    def list_configs(self, db: Session, *, active_only: bool = False) -> List[Any]:
        from backend_api.models import SMCStrategyConfig

        q = db.query(SMCStrategyConfig)
        if active_only:
            q = q.filter(SMCStrategyConfig.is_active.is_(True))
        return q.order_by(SMCStrategyConfig.is_default.desc(), SMCStrategyConfig.id.asc()).all()

    def get_config_row(self, db: Session, config_id: int) -> Optional[Any]:
        from backend_api.models import SMCStrategyConfig

        return db.query(SMCStrategyConfig).filter(SMCStrategyConfig.id == int(config_id)).first()

    def get_default_config_row(self, db: Session) -> Optional[Any]:
        from backend_api.models import SMCStrategyConfig

        row = (
            db.query(SMCStrategyConfig)
            .filter(SMCStrategyConfig.is_default.is_(True), SMCStrategyConfig.is_active.is_(True))
            .order_by(SMCStrategyConfig.id.asc())
            .first()
        )
        if row is not None:
            return row
        return (
            db.query(SMCStrategyConfig)
            .filter(SMCStrategyConfig.is_active.is_(True))
            .order_by(SMCStrategyConfig.id.asc())
            .first()
        )

    def ensure_default_config(self, db: Session) -> Any:
        from backend_api.models import SMCStrategyConfig

        existing = self.get_default_config_row(db)
        if existing is not None:
            return existing
        now = datetime.now()
        row = SMCStrategyConfig(
            name="SMC默认基线",
            version_label="v1.0",
            description="基于近180天A股实盘对照验证的默认基线：聚焦回踩确认与二次诱盘反转买点",
            config_params=sanitize_for_pg_json(self.get_default_config()),
            is_active=True,
            is_default=True,
            precompute_enabled=True,
            created_by="system",
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row

    def create_config(
        self,
        db: Session,
        *,
        name: str,
        config_params: Optional[Dict[str, Any]] = None,
        version_label: Optional[str] = None,
        description: Optional[str] = None,
        is_active: bool = True,
        is_default: bool = False,
        precompute_enabled: bool = False,
        created_by: Optional[str] = None,
    ) -> Any:
        from backend_api.models import SMCStrategyConfig

        if is_default:
            db.query(SMCStrategyConfig).filter(SMCStrategyConfig.is_default.is_(True)).update(
                {"is_default": False}, synchronize_session=False
            )
        now = datetime.now()
        merged = self.merge_config(config_params)
        row = SMCStrategyConfig(
            name=str(name).strip(),
            version_label=(str(version_label).strip() if version_label else None),
            description=description,
            config_params=sanitize_for_pg_json(merged),
            is_active=bool(is_active),
            is_default=bool(is_default),
            precompute_enabled=bool(precompute_enabled),
            created_by=created_by,
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row

    def update_config(
        self,
        db: Session,
        config_id: int,
        *,
        name: Optional[str] = None,
        config_params: Optional[Dict[str, Any]] = None,
        version_label: Optional[str] = None,
        description: Optional[str] = None,
        is_active: Optional[bool] = None,
        is_default: Optional[bool] = None,
        precompute_enabled: Optional[bool] = None,
    ) -> Optional[Any]:
        from backend_api.models import SMCStrategyConfig

        row = self.get_config_row(db, config_id)
        if row is None:
            return None
        if is_default is True:
            db.query(SMCStrategyConfig).filter(
                SMCStrategyConfig.id != row.id,
                SMCStrategyConfig.is_default.is_(True),
            ).update({"is_default": False}, synchronize_session=False)
        if name is not None:
            row.name = str(name).strip()
        if version_label is not None:
            row.version_label = str(version_label).strip() or None
        if description is not None:
            row.description = description
        if config_params is not None:
            row.config_params = sanitize_for_pg_json(self.merge_config(config_params))
        if is_active is not None:
            row.is_active = bool(is_active)
        if is_default is not None:
            row.is_default = bool(is_default)
        if precompute_enabled is not None:
            row.precompute_enabled = bool(precompute_enabled)
        row.updated_at = datetime.now()
        db.commit()
        db.refresh(row)
        return row

    def delete_config(self, db: Session, config_id: int) -> bool:
        row = self.get_config_row(db, config_id)
        if row is None:
            return False
        db.delete(row)
        db.commit()
        return True

    def row_to_dict(self, row: Any) -> Dict[str, Any]:
        return {
            "id": int(row.id),
            "name": row.name,
            "version_label": row.version_label,
            "description": row.description,
            "config_params": self.merge_config(row.config_params if isinstance(row.config_params, dict) else {}),
            "is_active": bool(row.is_active),
            "is_default": bool(row.is_default),
            "precompute_enabled": bool(row.precompute_enabled),
            "created_by": row.created_by,
            "created_at": row.created_at.isoformat(timespec="seconds") if row.created_at else None,
            "updated_at": row.updated_at.isoformat(timespec="seconds") if row.updated_at else None,
        }
