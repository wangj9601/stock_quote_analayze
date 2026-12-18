"""RPE 策略配置管理。"""

from __future__ import annotations

import copy
import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_CACHE: Dict[int, Dict] = {}


def get_default_rpe_config() -> Dict[str, Any]:
    return {
        "lookback_days": 250,
        "z_window": 40,
        "z_lead": 2.0,
        "z_catch_up": -1.5,
        "sector_slope_window": 60,
        # 与行情板块详情 / GMS 入库一致：对 ln(I_t) 回归（跨板可比）；none 为历史绝对价位斜率
        "sector_slope_transform": "log",
        "enable_trend_veto": True,
        "enable_lead_trade": False,
        "kde_base_factor": 1.0,
        "kde_grid_points": 200,
        # 带宽上限与扩窗衰减：打断「抹平→扩窗→更平滑」；max_bw≤0 表示不设上限
        "kde_min_bw": 0.01,
        "kde_max_bw": 0.08,
        "kde_expand_factor_decay": 0.85,
        # 支撑缺失时 KDE 回看：250 → +250 → +250，上限约 3 年交易日
        "kde_lookback_step": 250,
        "kde_lookback_max": 750,
        "min_rr_to_resistance": 1.5,
        "liquidity": {
            "lookback_days": 20,
            # 兼容旧配置：无 by_board 时全市场回退该值（元）
            "min_avg_amount": 5_000_000.0,
            "min_avg_turnover_rate": 0.8,
            # 分层绝对均额门槛（人民币元，非手数）
            "min_avg_amount_by_board": {
                "MAIN": 30_000_000.0,
                "SZ_SME": 20_000_000.0,
                "CYB": 15_000_000.0,
                "KCB": 15_000_000.0,
                "BJ": 5_000_000.0,
                "DEFAULT": 5_000_000.0,
            },
        },
        "scan": {
            "max_results": 200,
            "min_sector_members": 5,
            "max_boards": None,
            "board_kind": "concept",
            "max_members_by_kind": {"industry": None, "concept": None, "index": None},
            "primary_board_pick": "most",
            "dedupe_rule": "abs_z",
        },
        "backtest": {
            "horizon_days": 40,
            "target_relative_pct": 0.08,
            "commission_bps": 5.0,
            "slippage_bps": 5.0,
            "stamp_duty_bps": 5.0,
            "max_positions": 10,
            "max_exit_delay_days": 5,
            "date_step": 1,
        },
        # 旧行为安全值：深合并不得把存量 default 静默升级为优化口径
        "price_adjust": "none",
        "benchmark_mode": "vwap_legacy",
        "sector_slope_short_window": 20,
        "enable_short_slope_veto": False,
        "min_sector_slope_60": 0.0,
        "min_sector_slope_r2": 0.0,
        "veto_on_missing_slope": False,
        "catch_up_quality": {
            "enabled": False,
            "corr_window": 60,
            "corr_min_obs": 40,
            "min_sector_corr": 0.35,
            "self_return_window": 20,
            "min_self_return_20d": -0.12,
            "min_self_return_5d": -0.08,
            "min_daily_return": -0.05,
            "exclude_st": True,
        },
        "min_upside_pct": 0.0,
        "min_downside_pct": 0.0,
        "max_downside_pct": 0.0,
        "kde_price_field": "close",
        "kde_weight_field": "volume",
        "exit_rules": {
            "z_reversion_target": 0.0,
            "require_positive_pnl_for_z_exit": True,
            "max_hold_days": 15,
            "time_stop_min_return": 0.03,
            "time_stop_max_z": -1.0,
            "auto_close_on_hint": False,
        },
    }


def get_optimized_rpe_config() -> Dict[str, Any]:
    """优化配置 rpe_v2 模板。不得写入 get_default_rpe_config()。"""
    base = get_default_rpe_config()
    overlay = {
        "price_adjust": "qfq",
        "benchmark_mode": "index_or_ew",
        "enable_short_slope_veto": True,
        "min_sector_slope_60": 0.0005,
        "min_sector_slope_r2": 0.15,
        "veto_on_missing_slope": True,
        "catch_up_quality": {
            **(base.get("catch_up_quality") or {}),
            "enabled": True,
        },
        "min_upside_pct": 0.06,
        "min_downside_pct": 0.015,
        "max_downside_pct": 0.10,
        "scan": {
            **(base.get("scan") or {}),
            "board_kind": "industry",
            "max_members_by_kind": {"industry": None, "concept": 500, "index": None},
            "primary_board_pick": "fewest",
            "dedupe_rule": "rank",
        },
    }
    return RPEConfigManager()._deep_merge(base, overlay)


class RPEConfigManager:
    def get_default_config(self) -> Dict:
        return get_default_rpe_config()

    def _deep_merge(self, base: Dict, override: Dict) -> Dict:
        result = copy.deepcopy(base)
        for k, v in (override or {}).items():
            if k in result and isinstance(result[k], dict) and isinstance(v, dict):
                result[k] = self._deep_merge(result[k], v)
            else:
                result[k] = v
        return result

    def _session(self):
        from backend_api.database import SessionLocal

        return SessionLocal()

    def _invalidate_cache(self, config_id: Optional[int] = None) -> None:
        if config_id is None:
            _CACHE.clear()
        else:
            _CACHE.pop(config_id, None)

    def _ensure_default_row_exists(self, db) -> int:
        from backend_api.models import RPEStrategyConfig

        row = (
            db.query(RPEStrategyConfig)
            .filter(RPEStrategyConfig.is_default.is_(True))
            .order_by(RPEStrategyConfig.id.asc())
            .first()
        )
        if row:
            return int(row.id)
        row = RPEStrategyConfig(
            name="default",
            description="RPE 默认参数",
            config_params=self.get_default_config(),
            is_default=True,
            is_active=True,
            precompute_enabled=True,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return int(row.id)

    def _ensure_optimized_row_exists(self, db) -> Optional[int]:
        """新建 rpe_v2，不覆盖、不切换旧 default。"""
        from backend_api.models import RPEStrategyConfig

        row = (
            db.query(RPEStrategyConfig)
            .filter(RPEStrategyConfig.name == "rpe_v2")
            .first()
        )
        if row:
            return int(row.id)
        row = RPEStrategyConfig(
            name="rpe_v2",
            description="RPE 优化配置（qfq / 指数基准 / 质量过滤）；不自动切为系统默认",
            config_params=get_optimized_rpe_config(),
            is_default=False,
            is_active=True,
            precompute_enabled=False,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return int(row.id)

    def get_config(self, config_id: Optional[int] = None) -> Dict:
        if config_id is not None and config_id in _CACHE:
            return copy.deepcopy(_CACHE[config_id])
        db = self._session()
        try:
            from backend_api.models import RPEStrategyConfig

            if config_id is None:
                cid = self._ensure_default_row_exists(db)
                row = db.query(RPEStrategyConfig).filter(RPEStrategyConfig.id == cid).first()
            else:
                row = db.query(RPEStrategyConfig).filter(RPEStrategyConfig.id == int(config_id)).first()
            if not row:
                return self.get_default_config()
            merged = self._deep_merge(self.get_default_config(), dict(row.config_params or {}))
            _CACHE[int(row.id)] = copy.deepcopy(merged)
            merged["_config_id"] = int(row.id)
            return merged
        except Exception as e:
            logger.warning("读取 RPE 配置失败，使用默认: %s", e)
            return self.get_default_config()
        finally:
            db.close()

    def get_default_config_id(self) -> int:
        db = self._session()
        try:
            return self._ensure_default_row_exists(db)
        finally:
            db.close()

    def list_configs(self, active_only: bool = True) -> List[Dict]:
        db = self._session()
        try:
            from backend_api.models import RPEStrategyConfig

            self._ensure_default_row_exists(db)
            self._ensure_optimized_row_exists(db)
            q = db.query(RPEStrategyConfig)
            if active_only:
                q = q.filter(RPEStrategyConfig.is_active.is_(True))
            rows = q.order_by(RPEStrategyConfig.is_default.desc(), RPEStrategyConfig.id.asc()).all()
            return [
                {
                    "id": int(r.id),
                    "name": r.name,
                    "description": r.description,
                    "is_default": bool(r.is_default),
                    "is_active": bool(r.is_active),
                    "precompute_enabled": bool(getattr(r, "precompute_enabled", False)),
                    "config_params": dict(r.config_params or {}),
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                    "updated_at": r.updated_at.isoformat() if r.updated_at else None,
                }
                for r in rows
            ]
        finally:
            db.close()

    def create_config(
        self,
        name: str,
        config_params: Optional[Dict] = None,
        description: str = "",
        set_default: bool = False,
    ) -> Dict:
        db = self._session()
        try:
            from backend_api.models import RPEStrategyConfig

            params = self._deep_merge(self.get_default_config(), config_params or {})
            if set_default:
                db.query(RPEStrategyConfig).update({"is_default": False})
            row = RPEStrategyConfig(
                name=name,
                description=description or "",
                config_params=params,
                is_default=bool(set_default),
                is_active=True,
                precompute_enabled=False,
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            self._invalidate_cache()
            return {"id": int(row.id), "name": row.name, "is_default": bool(row.is_default)}
        finally:
            db.close()

    def update_config(self, config_id: int, patch: Dict) -> Dict:
        db = self._session()
        try:
            from backend_api.models import RPEStrategyConfig

            row = db.query(RPEStrategyConfig).filter(RPEStrategyConfig.id == int(config_id)).first()
            if not row:
                raise ValueError(f"config_id={config_id} not found")
            if "name" in patch and patch["name"]:
                row.name = str(patch["name"])
            if "description" in patch:
                row.description = str(patch.get("description") or "")
            if "config_params" in patch and isinstance(patch["config_params"], dict):
                row.config_params = self._deep_merge(self.get_default_config(), patch["config_params"])
            if "is_active" in patch:
                row.is_active = bool(patch["is_active"])
            if "precompute_enabled" in patch:
                row.precompute_enabled = bool(patch["precompute_enabled"])
            db.commit()
            self._invalidate_cache(int(config_id))
            return {"id": int(row.id), "ok": True}
        finally:
            db.close()

    def set_default(self, config_id: int) -> Dict:
        db = self._session()
        try:
            from backend_api.models import RPEStrategyConfig

            row = db.query(RPEStrategyConfig).filter(RPEStrategyConfig.id == int(config_id)).first()
            if not row:
                raise ValueError(f"config_id={config_id} not found")
            db.query(RPEStrategyConfig).update({"is_default": False})
            row.is_default = True
            db.commit()
            self._invalidate_cache()
            return {"id": int(row.id), "is_default": True}
        finally:
            db.close()

    def list_precompute_config_ids(self) -> List[int]:
        try:
            configs = self.list_configs(active_only=True)
            ids = [
                int(c["id"])
                for c in configs
                if c.get("is_default") or c.get("precompute_enabled")
            ]
            return list(dict.fromkeys(ids)) or [self.get_default_config_id()]
        except Exception:
            return [self.get_default_config_id()]
