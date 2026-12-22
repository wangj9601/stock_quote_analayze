# -*- coding: utf-8 -*-
"""CSB 策略配置：默认参数 + csb_strategy_configs 多版本。"""

from __future__ import annotations

import copy
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_CACHE: Dict[int, Dict[str, Any]] = {}

# 信号类型常量
CSB_SETUP = "CSB_SETUP"
CSB_PROBE = "CSB_PROBE"
CSB_BREAKOUT = "CSB_BREAKOUT"
CSB_LPS = "CSB_LPS"
CSB_FALSE_BREAK = "CSB_FALSE_BREAK"
CSB_STOP = "CSB_STOP"
CSB_TRAIL = "CSB_TRAIL"
CSB_DISTRIBUTE = "CSB_DISTRIBUTE"

BUY_SIGNAL_TYPES = frozenset({CSB_PROBE, CSB_BREAKOUT, CSB_LPS})

# 全市场扫描占位
CSB_TRACE_SCANNED_MARKER = "__CSB_SCANNED__"
# 单股某日已评估但无信号：避免历史追溯反复现算。选股列表不展示。
CSB_STOCK_DAY_SCANNED = "SCANNED"


def get_default_csb_config() -> Dict[str, Any]:
    return {
        "channel": {
            "ma_squeeze_pct": 0.04,
            "min_squeeze_pct": None,
            "min_channel_width_pct": None,
            "squeeze_days": 15,
            "touch_tol_pct": 0.015,
            "min_touches": 2,
            "max_touches": 0,
            "touch_leave_pct": 0.03,
            "touch_lookback": 60,
        },
        "ma250": {
            "slope_min": -0.0005,
        },
        "spring": {
            "pierce_min_pct": 0.01,
            "pierce_max_pct": 0.02,
            "vol_ratio_max": 0.55,
            "multi_day_lookback": 15,
            "multi_day_recover_days": 3,
            "multi_day_pierce_min_pct": 0.005,
            "multi_day_pierce_max_pct": 0.08,
            "include_multi_day_in_spring_ok": False,
            "require_multi_day_spring": False,
        },
        "wyckoff": {
            "lookback": 20,
            "min_up_down_vol_ratio": None,
        },
        "turnover": {
            "min_avg_20": 1.0,
        },
        "dry_vol": {
            "dry_vol_ratio": 0.55,
            "lookback_short": 5,
            "lookback_long": 60,
        },
        "entry": {
            "vol_ratio_probe_max": 0.8,
            "vol_expand_mult": 2.0,
            "break_pct": 0.02,
            "body_min_pct": 0.015,
            "upper_shadow_max_ratio": 0.30,
            "lps_window": 3,
            "lps_vol_ratio_max": 0.80,
        },
        "position": {
            "probe_pct": 0.12,
            "breakout_add_pct": 0.25,
            "lps_add_pct": 0.12,
        },
        "defense": {
            "false_break_days": 3,
            "trail_ma": 20,
            "trail_ma_fast": 10,
            "stop_buffer_pct": 0.0,
            # PROBE 基准止损：对齐结构出场 v3（缓冲 2%、连续 3 日）
            "probe_stop_buffer_pct": 0.02,
            "probe_stop_confirm_days": 3,
            "trail_arm_gain": 0.055,
            "max_loss_pct": 0.06,
            "extend_horizon_days": 20,
            "extend_min_gain": 0.03,
            "swing_window": 2,
            # 利润保护：前高浮盈达阈值后抬升跟踪地板、改用快线，并可按相对前高回撤离场
            "profit_lock_gain": 0.10,
            "profit_lock_floor_pct": 0.05,
            "profit_lock_giveback_pct": 0.08,
            # PROBE 通道失效：下轨缓冲 1.5%、连续 3 日（出场 v3）
            "channel_fail_buffer_pct": 0.015,
            "channel_fail_confirm_days": 3,
            "distribution_min_gain": 0.08,
            "distribution_turnover_mult": 2.0,
            "distribution_body_max": 0.03,
            "distribution_shadow_max": 0.20,
        },
        "scan": {
            "history_bars": 280,
            "max_results": 0,
            "batch_size": 200,
        },
        "backtest": {
            "horizon_days": 10,
            "target_pct": 0.10,
            "commission_bps": 5,
            "slippage_bps": 5,
            # 经 2–3 年跨周期回测验证的默认硬门：通道宽≥2%、回踩4–5次、单行业≤3
            "min_touch_count": 4,
            "max_touch_count": 5,
            "min_channel_width_pct": 0.02,
            "min_entry_pos_in_channel": None,
            "probe_min_score": None,
            "max_signals_per_day": 0,
            "max_signals_per_board": 3,
            "probe_target_pct": 0.06,
            "require_index_above_ma20": True,
            "allowed_signal_types": None,
        },
        "premium": {
            "squeeze_days_min": 30,
            "squeeze_band_lo": 16,
            "squeeze_band_hi": 25,
            "squeeze_bonus": 8.0,
            "spring_bonus": 6.0,
            "min_touches": 3,
            "vol_expand_mult": 2.5,
        },
        # 版本选股/回测门槛（显式传 min_score 时用）；选股页默认读入库地板分（CSB_PRECOMPUTE_MIN_SCORE，默认 50）
        "min_score": 80.0,
        "min_listing_bars": 250,
        "signal_quality_mode": "standard",
        # 预计算观察层：略宽 SETUP，按 score 取 TopN 写 CSB_SETUP；买入层仍用上方严参
        "watch_setup": {
            "enabled": True,
            "cap": 20,
            # 仅观察层：相对买入 SETUP 放宽，保证枯竭市仍有日频名单；买入层不改
            "channel": {
                "squeeze_days": 10,
                "min_touches": 1,
                "ma_squeeze_pct": 0.05,
            },
            "dry_vol": {
                "dry_vol_ratio": 0.80,
            },
        },
    }


# P2 全市场 734 笔实证胜出模板（CSB-C3）：MTM 累计 +48.54%->+54.19%、Sharpe 0.87->0.95、最大回撤稳锁 17.09%
CSB_V2_EXIT_OVERLAY: Dict[str, Any] = {
    "defense": {
        "profit_lock_partial_ratio": 0.40,
        "use_atr_giveback": True,
        "atr_giveback_mult": 2.0,
    },
    "backtest": {
        "apply_l1_cost": True,
        "commission_bps": 5.0,
        "slippage_bps": 5.0,
        "stamp_duty_bps": 5.0,
    },
}


def get_csb_v2_exit_config(base: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """返回基于全市场 734 笔 A/B 实证固化的 CSB v2 出场配置（不污染 get_default_csb_config）。"""
    src = copy.deepcopy(base) if isinstance(base, dict) else get_default_csb_config()
    for section, vals in CSB_V2_EXIT_OVERLAY.items():
        cur = dict(src.get(section) or {})
        cur.update(copy.deepcopy(vals))
        src[section] = cur
    return src


# 4 年全市场实证胜出模板（2022-08~2026-12，structure_exit）：
# 严格基线(分≥80)：胜率 52.2%->59.7%，均盈亏 +1.61%->+2.22%，失效止损 33.3%->30.6%；
# 宽样本池(分≥50)：胜率 51.7%->62.4%，均盈亏 +1.01%->+2.02%，失效止损 35.6%->30.7%。
CSB_V3_WYCKOFF_SPRING_OVERLAY: Dict[str, Any] = {
    "wyckoff": {
        "lookback": 20,
        "min_up_down_vol_ratio": 0.9,
    },
    "spring": {
        "include_multi_day_in_spring_ok": True,
        "require_multi_day_spring": True,
    },
}


def get_csb_v3_wyckoff_spring_config(base: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """返回基于 4 年全市场实证固化的威科夫量价(>=0.9) + 多日 Spring 洗盘配置。"""
    src = copy.deepcopy(base) if isinstance(base, dict) else get_default_csb_config()
    for section, vals in CSB_V3_WYCKOFF_SPRING_OVERLAY.items():
        cur = dict(src.get(section) or {})
        cur.update(copy.deepcopy(vals))
        src[section] = cur
    return src


class CSBConfigManager:
    """CSB 配置管理器（对齐 SBBR/RPE）。"""

    def get_default_config(self) -> Dict[str, Any]:
        return get_default_csb_config()

    def _deep_merge(self, base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
        result = copy.deepcopy(base)
        for k, v in (override or {}).items():
            if k in result and isinstance(result[k], dict) and isinstance(v, dict):
                result[k] = self._deep_merge(result[k], v)
            else:
                result[k] = copy.deepcopy(v)
        return result

    def _session(self):
        from backend_api.database import SessionLocal

        return SessionLocal()

    def _invalidate_cache(self, config_id: Optional[int] = None) -> None:
        if config_id is None:
            _CACHE.clear()
        else:
            _CACHE.pop(int(config_id), None)

    def _ensure_default_row_exists(self, db) -> int:
        from backend_api.models import CSBStrategyConfig

        row = (
            db.query(CSBStrategyConfig)
            .filter(CSBStrategyConfig.is_default.is_(True))
            .order_by(CSBStrategyConfig.id.asc())
            .first()
        )
        if row:
            return int(row.id)
        row = CSBStrategyConfig(
            name="default",
            description="CSB 默认参数",
            config_params=self.get_default_config(),
            is_default=True,
            is_active=True,
            precompute_enabled=True,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return int(row.id)

    def ensure_default_row(self, db) -> Optional[int]:
        try:
            cid = self._ensure_default_row_exists(db)
            # 同 config_id 静默升到出场 v3 + 分≥80（仅改写工厂旧值）
            try:
                from backend_api.models import CSBStrategyConfig

                row = db.query(CSBStrategyConfig).filter(CSBStrategyConfig.id == int(cid)).first()
                params = dict(row.config_params or {}) if row else {}
                d = params.get("defense") or {}
                need = False
                try:
                    need = need or abs(float(params.get("min_score", 80)) - 60.0) < 1e-9
                except (TypeError, ValueError):
                    need = True
                try:
                    need = need or abs(float(d.get("probe_stop_buffer_pct", 0.02)) - 0.01) < 1e-9
                except (TypeError, ValueError):
                    need = True
                try:
                    need = need or int(d.get("probe_stop_confirm_days", 3)) == 2
                except (TypeError, ValueError):
                    need = True
                if need:
                    self.sync_default_row_baseline(db)
            except Exception as up_e:
                logger.debug("CSB default baseline sync skipped: %s", up_e)
            return cid
        except Exception as e:
            logger.warning("CSB ensure_default_row failed: %s", e)
            try:
                db.rollback()
            except Exception:
                pass
            return None

    def get_config(self, config_id: Optional[int] = None, db=None) -> Dict[str, Any]:
        if config_id is not None and config_id in _CACHE:
            return copy.deepcopy(_CACHE[int(config_id)])

        own_db = db is None
        if own_db:
            db = self._session()
        try:
            from backend_api.models import CSBStrategyConfig

            if config_id is None:
                cid = self._ensure_default_row_exists(db)
                row = db.query(CSBStrategyConfig).filter(CSBStrategyConfig.id == cid).first()
            else:
                row = (
                    db.query(CSBStrategyConfig)
                    .filter(CSBStrategyConfig.id == int(config_id), CSBStrategyConfig.is_active.is_(True))
                    .first()
                )
            if not row:
                return self.get_default_config()
            merged = self._apply_v2_runtime(self._deep_merge(self.get_default_config(), dict(row.config_params or {})))
            _CACHE[int(row.id)] = copy.deepcopy(merged)
            merged["_config_id"] = int(row.id)
            return merged
        except Exception as e:
            logger.warning("CSB get_config failed: %s", e)
            return self.get_default_config()
        finally:
            if own_db and db is not None:
                db.close()

    def _apply_v2_runtime(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        """已落库的工厂旧值在读取时升到当前基线，避免旧配置整包覆盖新默认。

        只改写已知工厂旧值；用户改成其他数值的保留。
        """
        entry = cfg.setdefault("entry", {})
        try:
            if abs(float(entry.get("upper_shadow_max_ratio", 0.20)) - 0.30) < 1e-9:
                entry["upper_shadow_max_ratio"] = 0.20
        except (TypeError, ValueError):
            entry["upper_shadow_max_ratio"] = 0.20
        prem = cfg.setdefault("premium", {})
        try:
            if int(prem.get("squeeze_days_min", 30)) == 20:
                prem["squeeze_days_min"] = 30
        except (TypeError, ValueError):
            prem["squeeze_days_min"] = 30
        defense = cfg.setdefault("defense", {})
        if "stop_buffer_pct" not in defense:
            defense["stop_buffer_pct"] = 0.0
        # 旧工厂 1%/2 日 → 出场 v3：2%/3 日
        try:
            if abs(float(defense.get("probe_stop_buffer_pct", 0.02)) - 0.01) < 1e-9:
                defense["probe_stop_buffer_pct"] = 0.02
        except (TypeError, ValueError):
            defense["probe_stop_buffer_pct"] = 0.02
        try:
            if int(defense.get("probe_stop_confirm_days", 3)) == 2:
                defense["probe_stop_confirm_days"] = 3
        except (TypeError, ValueError):
            defense["probe_stop_confirm_days"] = 3
        defense.setdefault("probe_stop_buffer_pct", 0.02)
        defense.setdefault("probe_stop_confirm_days", 3)
        # 旧工厂默认 0.5%/2 日 → 升到 1.5%/3 日；用户改过的其它值保留
        try:
            if abs(float(defense.get("channel_fail_buffer_pct", 0.015)) - 0.005) < 1e-9:
                defense["channel_fail_buffer_pct"] = 0.015
        except (TypeError, ValueError):
            defense["channel_fail_buffer_pct"] = 0.015
        try:
            if int(defense.get("channel_fail_confirm_days", 3)) == 2:
                defense["channel_fail_confirm_days"] = 3
        except (TypeError, ValueError):
            defense["channel_fail_confirm_days"] = 3
        defense.setdefault("channel_fail_buffer_pct", 0.015)
        defense.setdefault("channel_fail_confirm_days", 3)
        defense.setdefault("profit_lock_gain", 0.10)
        defense.setdefault("profit_lock_floor_pct", 0.05)
        defense.setdefault("profit_lock_giveback_pct", 0.08)
        defense.setdefault("max_loss_pct", 0.06)
        try:
            if abs(float(defense.get("trail_arm_gain", 0.055)) - 0.03) < 1e-9:
                defense["trail_arm_gain"] = 0.055
        except (TypeError, ValueError):
            defense["trail_arm_gain"] = 0.055
        entry = cfg.setdefault("entry", {})
        try:
            if abs(float(entry.get("body_min_pct", 0.015)) - 0.03) < 1e-9:
                entry["body_min_pct"] = 0.015
        except (TypeError, ValueError):
            entry["body_min_pct"] = 0.015
        try:
            if abs(float(entry.get("upper_shadow_max_ratio", 0.30)) - 0.20) < 1e-9:
                entry["upper_shadow_max_ratio"] = 0.30
        except (TypeError, ValueError):
            entry["upper_shadow_max_ratio"] = 0.30
        prem = cfg.setdefault("premium", {})
        prem.setdefault("squeeze_band_lo", 16)
        prem.setdefault("squeeze_band_hi", 25)
        # 旧工厂 min_score=60 → 80（基线）；其它自定义分数保留
        try:
            if abs(float(cfg.get("min_score", 80)) - 60.0) < 1e-9:
                cfg["min_score"] = 80.0
        except (TypeError, ValueError):
            cfg["min_score"] = 80.0
        bt = cfg.setdefault("backtest", {})
        # 将旧工厂默认值（0/None/8）升级到跨年验证基线；自定义非零值保留
        if bt.get("min_touch_count") in (None, 0):
            bt["min_touch_count"] = 4
        if bt.get("max_touch_count") in (None, 0):
            bt["max_touch_count"] = 5
        if bt.get("min_channel_width_pct") in (None, ""):
            bt["min_channel_width_pct"] = 0.02
        bt.setdefault("min_entry_pos_in_channel", None)
        bt.setdefault("probe_min_score", None)
        bt.setdefault("max_signals_per_day", 0)
        if bt.get("max_signals_per_board") in (None, 8):
            bt["max_signals_per_board"] = 3
        bt.setdefault("probe_target_pct", 0.06)
        bt.setdefault("require_index_above_ma20", True)
        bt.setdefault("allowed_signal_types", None)
        return cfg

    def sync_default_row_baseline(self, db) -> Optional[Dict[str, Any]]:
        """将默认参数版本落库值升到当前基线（同 config_id，无需重跑预计算）。"""
        from backend_api.models import CSBStrategyConfig

        row = (
            db.query(CSBStrategyConfig)
            .filter(CSBStrategyConfig.is_default.is_(True))
            .order_by(CSBStrategyConfig.id.asc())
            .first()
        )
        if not row:
            return None
        merged = self._apply_v2_runtime(
            self._deep_merge(self.get_default_config(), dict(row.config_params or {}))
        )
        # 去掉运行期附加字段再落库
        to_store = copy.deepcopy(merged)
        to_store.pop("_config_id", None)
        row.config_params = to_store
        if not (row.description or "").strip() or "基线" not in str(row.description or ""):
            row.description = "CSB 默认参数（出场 v3 + 分≥80 + 利润保护；同 config_id 升级，无需重跑预计算）"
        db.commit()
        self._invalidate_cache(int(row.id))
        return {
            "config_id": int(row.id),
            "min_score": to_store.get("min_score"),
            "defense": {
                k: (to_store.get("defense") or {}).get(k)
                for k in (
                    "probe_stop_buffer_pct",
                    "probe_stop_confirm_days",
                    "channel_fail_buffer_pct",
                    "channel_fail_confirm_days",
                    "profit_lock_gain",
                    "profit_lock_floor_pct",
                    "profit_lock_giveback_pct",
                )
            },
        }

    def merge_overrides(self, base: Optional[Dict[str, Any]] = None, **overrides) -> Dict[str, Any]:
        cfg = copy.deepcopy(base or self.get_default_config())
        for key in ("min_score", "min_listing_bars", "signal_quality_mode"):
            if key in overrides and overrides[key] is not None:
                cfg[key] = overrides[key]
        for sect in (
            "channel", "ma250", "spring", "wyckoff", "turnover", "dry_vol", "entry",
            "position", "defense", "scan", "backtest", "premium",
        ):
            if overrides.get(sect) is not None:
                cfg[sect] = self._deep_merge(cfg.get(sect) or {}, overrides[sect])
        return cfg

    def list_configs(self, db, *, active_only: bool = False) -> List[Dict[str, Any]]:
        from backend_api.models import CSBStrategyConfig

        q = db.query(CSBStrategyConfig).order_by(CSBStrategyConfig.id.asc())
        if active_only:
            q = q.filter(CSBStrategyConfig.is_active.is_(True))
        return [self._serialize_row(r) for r in q.all()]

    def get_config_row(self, db, config_id: int):
        from backend_api.models import CSBStrategyConfig

        return db.query(CSBStrategyConfig).filter(CSBStrategyConfig.id == int(config_id)).first()

    def _serialize_row(self, row) -> Dict[str, Any]:
        return {
            "id": row.id,
            "name": row.name,
            "description": row.description,
            "config_params": row.config_params,
            "is_active": bool(row.is_active),
            "is_default": bool(row.is_default),
            "precompute_enabled": bool(getattr(row, "precompute_enabled", False)),
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }

    def list_precompute_config_ids(self, db) -> List[int]:
        from backend_api.models import CSBStrategyConfig

        rows = (
            db.query(CSBStrategyConfig.id)
            .filter(
                CSBStrategyConfig.is_active.is_(True),
                (
                    (CSBStrategyConfig.is_default.is_(True))
                    | (CSBStrategyConfig.precompute_enabled.is_(True))
                ),
            )
            .order_by(CSBStrategyConfig.id.asc())
            .all()
        )
        return [int(r[0]) for r in rows]

    def create_config(
        self,
        db,
        *,
        name: str,
        config_params: Optional[Dict[str, Any]] = None,
        description: str = "",
        is_active: bool = True,
        is_default: bool = False,
        precompute_enabled: bool = False,
    ) -> int:
        from backend_api.models import CSBStrategyConfig

        params = self._deep_merge(self.get_default_config(), config_params or {})
        if is_default:
            db.query(CSBStrategyConfig).filter(CSBStrategyConfig.is_default.is_(True)).update(
                {"is_default": False}
            )
        row = CSBStrategyConfig(
            name=name,
            description=description,
            config_params=params,
            is_active=is_active,
            is_default=is_default,
            precompute_enabled=bool(precompute_enabled),
            created_at=datetime.now(),
            updated_at=datetime.now(),
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        self._invalidate_cache()
        return int(row.id)

    def update_config(
        self,
        db,
        config_id: int,
        *,
        name: Optional[str] = None,
        description: Optional[str] = None,
        config_params: Optional[Dict[str, Any]] = None,
        is_active: Optional[bool] = None,
        is_default: Optional[bool] = None,
        precompute_enabled: Optional[bool] = None,
    ) -> bool:
        from backend_api.models import CSBStrategyConfig

        row = self.get_config_row(db, config_id)
        if not row:
            return False
        if name is not None:
            row.name = name
        if description is not None:
            row.description = description
        if config_params is not None:
            row.config_params = self._deep_merge(self.get_default_config(), config_params)
        if is_active is not None:
            row.is_active = is_active
        if is_default is True:
            db.query(CSBStrategyConfig).filter(CSBStrategyConfig.is_default.is_(True)).update(
                {"is_default": False}
            )
            row.is_default = True
        elif is_default is False:
            row.is_default = False
        if precompute_enabled is not None:
            row.precompute_enabled = bool(precompute_enabled)
        row.updated_at = datetime.now()
        db.commit()
        self._invalidate_cache(config_id)
        return True
