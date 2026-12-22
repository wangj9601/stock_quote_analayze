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

RETEST_PATTERN_LABELS_ZH: Dict[str, str] = {
    "pin_bar_bull": "看涨长下影（Pin Bar）",
    "pin_bar_bear": "看跌长上影（Pin Bar）",
    "engulfing_bull": "看涨吞没",
    "engulfing_bear": "看跌吞没",
    "shrink_hold_bull": "缩量止跌阳线",
    "shrink_hold_bear": "缩量滞涨阴线",
    "none": "无",
    "unknown": "未知",
}

EXIT_REASON_LABELS_ZH: Dict[str, str] = {
    "structure_stop": "结构止损",
    "breakeven_stop": "保本止损",
    "horizon_exit": "到期平仓",
    "tp2_liquidity": "TP2流动性止盈",
    "ma_trail": "均线跟踪止盈",
    "bearish_choch": "看跌CHOCH离场",
    "time_stop": "时间止损离场",
    "exit_blocked": "跌停阻塞强平",
    "target_hit": "触及目标止盈",
    "stop_loss": "止损离场",
    "no_future_bars": "无后续K线",
    "none": "无",
    "unknown": "未知",
}


def signal_type_label_zh(value: Any) -> str:
    key = str(value or "").strip()
    if not key:
        return ""
    return SIGNAL_TYPE_LABELS_ZH.get(key, key)


def retest_pattern_label_zh(value: Any) -> str:
    key = str(value or "").strip()
    if not key:
        return ""
    return RETEST_PATTERN_LABELS_ZH.get(key, key)


def exit_reason_label_zh(value: Any) -> str:
    key = str(value or "").strip()
    if not key:
        return ""
    return EXIT_REASON_LABELS_ZH.get(key, key)


DEFAULT_SMC_CONFIG: Dict[str, Any] = {
    "lookback_bars": 180,
    "fractal": 2,
    "min_abs_excess_pct": 0.8,
    "max_zone_distance_pct": 10.0,
    "sweep_lookback_days": 14,
    "min_rr_tp2": 1.5,
    "max_rr_tp2": None,
    "min_risk_pct": 0.0,
    "max_risk_pct": 12.0,
    "idm_max_chase_pct": 8.0,
    "enable_idm_reversal": True,
    "enable_bos_pullback": False,
    "require_retest_confirmation": True,
    # 3年实证：shrink_hold_bull(PF=0.75/-0.87%) 显著负收益，默认仅保留 pin_bar_bull / engulfing_bull
    "allowed_retest_patterns": ["engulfing_bull", "pin_bar_bull"],
    "allowed_zone_kinds": ["ob_fvg_overlap", "ob", "fvg"],
    "require_trade_grade": True,  # 3年实证：trade_grade=None(PF=0.71/-0.74%) 拖累收益
    "require_post_sweep_idm": False,  # 可选超精简开关（3年实证 post_sweep_idm PF=1.40）
    "weekly_bear_penalty": 8.0,
    # P1 实证参数与 AB 对照开关
    "ob_zone_mode": "full",  # full | body | mid_upper（3年实证保留 full）
    "skip_limit_locked_zone": False,
    "require_discount_on_entry": True,  # 3年实证：premium 溢价区 PF=0.68 负收益，默认拦截
    "max_entry_pd_pct": 55.0,
    "min_score": 70.0,
    "precompute_min_score": 50.0,
    "watch_setup_cap": 30,
    "exclude_st": True,
    "index_gate": {
        "enabled": False,
        "index_code": "000001",
        "ma_period": 20,
    },
    "exit": {
        "trail_ma_period": 10,
        "move_sl_to_breakeven_on_tp1": True,
        "exit_on_bearish_choch": True,
        "max_hold_days": 20,
    },
}

# P2 3年全市场实证胜出模板（SMC-A2）：MTM收益 +4.48%->+6.13%、最大回撤 13.43%->12.56%、Sharpe 0.22->0.29
SMC_V2_EXIT_OVERLAY: Dict[str, Any] = {
    "exit": {
        "time_stop_days": 12,
        "time_stop_min_gain_pct": 0.02,
        "tp1_partial_exit_enabled": False,
        "defer_on_limit_down": True,
        "max_exit_delay_days": 5,
        "apply_l1_cost": True,
        "commission_bps": 5.0,
        "slippage_bps": 5.0,
        "stamp_duty_bps": 5.0,
    },
}


def get_smc_v2_exit_config(base: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """返回基于 3 年全市场 A/B 实证固化的 SMC v2 出场配置（不得覆盖 DEFAULT_SMC_CONFIG）。"""
    src = copy.deepcopy(base) if isinstance(base, dict) else copy.deepcopy(DEFAULT_SMC_CONFIG)
    exit_cur = dict(src.get("exit") or {})
    exit_cur.update(copy.deepcopy(SMC_V2_EXIT_OVERLAY["exit"]))
    src["exit"] = exit_cur
    return src


def filter_signal_row_by_config(row: Dict[str, Any], cfg: Dict[str, Any]) -> bool:
    """按参数版本的质量收紧规则过滤已缓存/已生成的买点记录（保证 trace 缓存与现算口径一致）。"""
    if not isinstance(row, dict) or not isinstance(cfg, dict):
        return True
    sig_type = str(row.get("signal_type") or "")
    if not bool(cfg.get("enable_idm_reversal", True)) and sig_type == SMC_IDM_REVERSAL:
        return False
    if not bool(cfg.get("enable_bos_pullback", False)) and sig_type == SMC_BOS_PULLBACK:
        return False

    rr_val = row.get("rr_tp2")
    min_rr = cfg.get("min_rr_tp2")
    max_rr = cfg.get("max_rr_tp2")
    if rr_val is not None:
        try:
            rr_f = float(rr_val)
            if min_rr is not None and rr_f < float(min_rr):
                return False
            if max_rr is not None and float(max_rr) > 0 and rr_f > float(max_rr):
                return False
        except (TypeError, ValueError):
            pass

    risk_val = row.get("risk_pct")
    min_risk = cfg.get("min_risk_pct")
    max_risk = cfg.get("max_risk_pct")
    if risk_val is not None:
        try:
            rk_f = float(risk_val)
            if min_risk is not None and float(min_risk) > 0 and rk_f < float(min_risk):
                return False
            if max_risk is not None and float(max_risk) > 0 and rk_f > float(max_risk):
                return False
        except (TypeError, ValueError):
            pass

    allowed_patterns = cfg.get("allowed_retest_patterns")
    if isinstance(allowed_patterns, (list, tuple, set)) and len(allowed_patterns) > 0:
        if sig_type in (SMC_RETEST_CONFIRM, SMC_BOS_PULLBACK):
            pat = str(row.get("retest_pattern") or "").strip()
            if pat and pat not in set(str(x) for x in allowed_patterns):
                return False

    allowed_zones = cfg.get("allowed_zone_kinds")
    if isinstance(allowed_zones, (list, tuple, set)) and len(allowed_zones) > 0:
        zk = str(row.get("zone_kind") or "").strip().lower()
        if zk and zk not in set(str(x).lower() for x in allowed_zones):
            return False

    if bool(cfg.get("require_trade_grade", True)):
        if "trade_grade" in row and not str(row.get("trade_grade") or "").strip():
            return False

    if bool(cfg.get("require_post_sweep_idm", False)):
        if not bool(row.get("idm_detected")):
            return False

    if bool(cfg.get("require_discount_on_entry", True)):
        pd_pos = row.get("pd_position_pct")
        if pd_pos is None and isinstance(row.get("detail"), dict):
            pd_meta = row["detail"].get("premium_discount")
            if isinstance(pd_meta, dict):
                pd_pos = pd_meta.get("position_pct")
        if pd_pos is not None:
            try:
                if float(pd_pos) > float(cfg.get("max_entry_pd_pct") or 55.0):
                    return False
            except (TypeError, ValueError):
                pass

    return True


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
