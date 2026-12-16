"""SBBR 策略配置管理（代码默认 + PostgreSQL sbbr_strategy_configs 多版本）。"""

from __future__ import annotations

import copy
import logging
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_CACHE: Dict[int, Dict] = {}


def get_default_sbbr_config() -> Dict[str, Any]:
    return {
        "size": {
            # 总市值（亿元）
            "total_mv_min_yi": 20.0,
            "total_mv_max_yi": 300.0,
            # 流通股本仅在 match_mode=all 时作为附加条件
            "circ_shares_min_yi": 5.0,
            "circ_shares_max_yi": None,
            # any=只看总市值；all=总市值与流通股本都要达标
            "match_mode": "any",
            "require_shares": True,
            "exclude_unknown_size": True,
            # 风险与流动性基础过滤
            "exclude_st": True,
            "min_avg_amount_20d_wan": 3000.0,
        },
        "bottom": {
            "lookback_days": 60,
            # 箱体振幅上限；0.60 易把下跌通道当横盘，默认收紧到 0.35
            "max_range_pct": 0.35,
            "touch_tol_pct": 0.02,
            # 独立回踩波段计数：相邻两次触底至少间隔 touch_min_gap_bars 根 K 线
            "touch_min_gap_bars": 5,
            "min_touches": 2,
            "max_touches": 6,
            "up_volume_gt_down": True,
            # 趋势过滤：近窗收盘跌幅 ≤ 该阈值则拒绝 range_accumulation
            "max_close_drop_pct": -0.12,
            # 趋势过滤：收盘相对 OLS 日斜率（slope/mean）低于此值拒绝
            "min_close_slope_norm": -0.002,
            # 新低序列：后半段最低相对前半再低 ≥ half_low_drop_pct 则拒绝
            "reject_new_low_seq": True,
            "half_low_drop_pct": 0.05,
            # 高低点时间序：最高落在前 high_early_frac、最低落在后 (1-low_late_frac) → 拒绝
            "reject_high_before_low": True,
            "high_early_frac": 0.40,
            "low_late_frac": 0.60,
            # 均线环境：价相对 MA 不宜深度空头，MA 不宜明显下行（不影响 panic 路径）
            "require_ma_env": True,
            "ma_env_period": 60,
            "ma_env_max_discount_pct": -0.12,
            "ma_env_min_slope_norm": -0.0015,
            "panic_market_drop_pct": -0.02,
            "panic_stock_drop_pct": -0.05,
            "panic_reclaim_ma20": True,
            # 横盘箱体：首次命中冻结支撑/阻力，失效后再识别（避免滚动窗阻力天天变）
            "freeze_box": True,
            "box_break_support_pct": 0.03,
            "box_break_resist_pct": 0.05,
            "box_max_unmatched_bars": 8,
            "box_max_lock_bars": 60,
        },
        "entry": {
            "ma_period": 20,
            "shrink_volume_ratio_max": 0.75,
            "shrink_base_days": 20,
            "shrink_vol_quantile_max": 0.35,
            "expand_volume_ratio_min": 1.05,
            "expand_volume_ratio_max": 2.5,
            "require_bullish_candle": True,
            "max_upper_shadow_ratio": 0.50,
            "max_entry_day_gain_pct": 0.095,
            "require_market_sync_down": False,  # 暂时仅计算展示，不作为入场硬筛
            "panic_require_market_sync_down": False,
            "panic_relax_shrink": True,
            # 黄金坑反包质量门槛：防止暴跌后弱势缩量反抽污染信号池
            "panic_min_body_gain_pct": 0.015,
            "panic_min_expand_ratio": 1.25,
            # 可选质量分硬过滤（>0 时低于该分的入场信号将被拦截）
            "min_entry_score": 0.0,
            "market_lookback_days": 5,
            "market_drop_pct": -0.01,
        },
        "defense": {
            "buffer_min_pct": 0.02,
            "buffer_max_pct": 0.05,
            "default_buffer_pct": 0.03,
            # ATR 自适应防守缓冲与盈利移动止损/保本止损
            "use_atr_buffer": True,
            "atr_period": 14,
            "atr_buffer_mult": 1.0,
            "breakeven_trigger_pct": 0.15,
            "breakeven_lock_pct": 0.01,
            "trailing_trigger_pct": 0.30,
            "trailing_drawdown_pct": 0.10,
        },
        "support_confirm": {
            # 站上箱体阻力容差（阻力转支撑）
            "box_resistance_tol_pct": 0.01,
            "ma_period": 20,
        },
        "exit": {
            "space_pcts": [0.20, 0.40, 0.70],
            "high_consolidate_days": 15,
            "high_consolidate_range_pct": 0.15,
            "turnover_sum_days": 5,
            "turnover_sum_pct": 100.0,
        },
        "position": {
            "probe_pct": 50.0,
            "add_pct": 30.0,
            "reserve_cash_pct": 20.0,
            "max_open_positions": 3,
            "small_capital_max_positions": 2,
            "small_capital_threshold": 1_000_000.0,
        },
        # 与 GMS/URT/RPE 同口径 KDE（亦可写在 structure/kde 子节）
        "kde_lookback_days": 60,
        "kde_lookback_initial": 60,
        "kde_lookback_step": 250,
        "kde_lookback_max": 750,
        "kde_base_factor": 1.0,
        "kde_grid_points": 200,
        "structure": {
            "kde_lookback_days": 60,
            "kde_lookback_initial": 60,
            "kde_lookback_step": 250,
            "kde_lookback_max": 750,
        },
        "scan": {
            "batch_size": 200,
            "max_results": 200,
            "history_bars": 120,
        },
        "alert": {
            "enable_entry": True,
            "enable_defense_breach": True,
            "enable_exit": True,
        },
        "backtest": {
            "horizon_days": 60,
            "target_pct": 0.12,
            "commission_bps": 5.0,
            "slippage_bps": 5.0,
        },
    }


class SBBRConfigManager:
    """SBBR 配置管理器。"""

    def get_default_config(self) -> Dict:
        return get_default_sbbr_config()

    def _deep_merge(self, base: Dict, override: Dict) -> Dict:
        result = copy.deepcopy(base)
        for k, v in (override or {}).items():
            if k in result and isinstance(result[k], dict) and isinstance(v, dict):
                result[k] = self._deep_merge(result[k], v)
            else:
                result[k] = v
        return result

    def _migrate_legacy_size_circ_defaults(self, params: Dict) -> Tuple[Dict, bool]:
        """纠正误用「流通市值」过滤，并迁移旧默认做小区间。

        - circ_mv 5~10 / 20~200 → 改为流通股本口径并移除 circ_mv_*
        - 旧默认总市值上限 200 → 300
        - 旧默认流通股上限 10 → 取消上限（None）
        - 缺省 match_mode → any（总市值或流通股本任一达标）
        """
        out = copy.deepcopy(params or {})
        size = dict(out.get("size") or {})
        changed = False

        try:
            t_min = float(size["total_mv_min_yi"]) if "total_mv_min_yi" in size else None
            t_max = float(size["total_mv_max_yi"]) if "total_mv_max_yi" in size else None
        except (TypeError, ValueError):
            t_min, t_max = None, None
        if t_min is None:
            size["total_mv_min_yi"] = 20.0
            changed = True
        if t_max is None:
            size["total_mv_max_yi"] = 300.0
            changed = True
        elif abs(float(t_max) - 200.0) < 1e-9:
            # 精确匹配旧默认上限才改写，保留用户自定义上限
            size["total_mv_max_yi"] = 300.0
            changed = True

        has_legacy_circ_mv = "circ_mv_min_yi" in size or "circ_mv_max_yi" in size
        if has_legacy_circ_mv:
            try:
                c_min = float(size.get("circ_mv_min_yi", 20))
                c_max = float(size.get("circ_mv_max_yi", 200))
            except (TypeError, ValueError):
                c_min = c_max = None
            is_old_5_10 = (
                c_min is not None
                and c_max is not None
                and abs(c_min - 5.0) < 1e-9
                and abs(c_max - 10.0) < 1e-9
            )
            is_wrong_20_200 = (
                c_min is not None
                and c_max is not None
                and abs(c_min - 20.0) < 1e-9
                and abs(c_max - 200.0) < 1e-9
            )
            if is_old_5_10 or is_wrong_20_200:
                if "circ_shares_min_yi" not in size:
                    size["circ_shares_min_yi"] = 5.0
                    changed = True
                size["circ_shares_max_yi"] = None
                size.pop("circ_mv_min_yi", None)
                size.pop("circ_mv_max_yi", None)
                changed = True

        if "circ_shares_min_yi" not in size:
            size["circ_shares_min_yi"] = 5.0
            changed = True
        if "circ_shares_max_yi" not in size:
            size["circ_shares_max_yi"] = None
            changed = True
        else:
            try:
                old_s_max = size.get("circ_shares_max_yi")
                if old_s_max is not None and abs(float(old_s_max) - 10.0) < 1e-9:
                    size["circ_shares_max_yi"] = None
                    changed = True
            except (TypeError, ValueError):
                size["circ_shares_max_yi"] = None
                changed = True

        if "match_mode" not in size:
            size["match_mode"] = "any"
            changed = True

        if changed:
            out["size"] = size
            return out, True
        return out, False

    def _migrate_legacy_bottom_range_defaults(self, params: Dict) -> Tuple[Dict, bool]:
        """将库内旧默认 max_range_pct=0.60 收紧为 0.35（仅精确匹配旧默认时改写）。"""
        out = copy.deepcopy(params or {})
        bottom = dict(out.get("bottom") or {})
        changed = False
        if "max_range_pct" in bottom:
            try:
                old = float(bottom["max_range_pct"])
            except (TypeError, ValueError):
                old = None
            if old is not None and abs(old - 0.60) < 1e-9:
                bottom["max_range_pct"] = 0.35
                changed = True
        if changed:
            out["bottom"] = bottom
            return out, True
        return out, False

    def _migrate_legacy_entry_market_soft(self, params: Dict) -> Tuple[Dict, bool]:
        """一次性迁移：旧默认 require_market_sync_down=true → false。
        记录迁移标记后，若用户手动再次开启 true，不再强制覆写回 false。
        """
        out = copy.deepcopy(params or {})
        migrations = list(out.get("_migrations") or [])
        if "entry_market_soft_v1" in migrations:
            return out, False
        entry = dict(out.get("entry") or {})
        changed = False
        if "require_market_sync_down" not in entry:
            entry["require_market_sync_down"] = False
            changed = True
        elif entry.get("require_market_sync_down") is True:
            entry["require_market_sync_down"] = False
            changed = True
        migrations.append("entry_market_soft_v1")
        out["entry"] = entry
        out["_migrations"] = migrations
        return out, True

    def _session(self):
        from backend_api.database import SessionLocal

        return SessionLocal()

    def _invalidate_cache(self, config_id: Optional[int] = None) -> None:
        if config_id is None:
            _CACHE.clear()
        else:
            _CACHE.pop(config_id, None)

    def _ensure_default_row_exists(self, db) -> int:
        from backend_api.models import SBBRStrategyConfig

        row = (
            db.query(SBBRStrategyConfig)
            .filter(SBBRStrategyConfig.is_default.is_(True))
            .order_by(SBBRStrategyConfig.id.asc())
            .first()
        )
        if row:
            return int(row.id)

        row = SBBRStrategyConfig(
            name="default",
            description="SBBR 默认参数",
            config_params=self.get_default_config(),
            is_default=True,
            is_active=True,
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
            from backend_api.models import SBBRStrategyConfig

            if config_id is None:
                cid = self._ensure_default_row_exists(db)
                row = db.query(SBBRStrategyConfig).filter(SBBRStrategyConfig.id == cid).first()
            else:
                row = (
                    db.query(SBBRStrategyConfig)
                    .filter(SBBRStrategyConfig.id == int(config_id))
                    .first()
                )
            if not row:
                return self.get_default_config()
            stored, changed = self._migrate_legacy_size_circ_defaults(dict(row.config_params or {}))
            stored2, changed2 = self._migrate_legacy_bottom_range_defaults(stored)
            stored3, changed3 = self._migrate_legacy_entry_market_soft(stored2)
            stored = stored3
            changed = changed or changed2 or changed3
            if changed:
                row.config_params = stored
                try:
                    db.commit()
                    logger.info(
                        "SBBR config_id=%s 配置已迁移（做小口径/箱体振幅/大盘软筛）",
                        row.id,
                    )
                except Exception as e:
                    db.rollback()
                    logger.warning("SBBR 配置迁移落库失败: %s", e)
            merged = self._deep_merge(self.get_default_config(), stored)
            _CACHE[int(row.id)] = copy.deepcopy(merged)
            merged["_config_id"] = int(row.id)
            return merged
        except Exception as e:
            logger.warning("读取 SBBR 配置失败，使用默认: %s", e)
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
            from backend_api.models import SBBRStrategyConfig

            self._ensure_default_row_exists(db)
            q = db.query(SBBRStrategyConfig)
            if active_only:
                q = q.filter(SBBRStrategyConfig.is_active.is_(True))
            rows = q.order_by(SBBRStrategyConfig.is_default.desc(), SBBRStrategyConfig.id.asc()).all()
            return [
                {
                    "id": int(r.id),
                    "name": r.name,
                    "description": r.description,
                    "is_default": bool(r.is_default),
                    "is_active": bool(r.is_active),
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
            from backend_api.models import SBBRStrategyConfig

            params = self._deep_merge(self.get_default_config(), config_params or {})
            if set_default:
                db.query(SBBRStrategyConfig).update({"is_default": False})
            row = SBBRStrategyConfig(
                name=name,
                description=description or "",
                config_params=params,
                is_default=bool(set_default),
                is_active=True,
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
            from backend_api.models import SBBRStrategyConfig

            row = db.query(SBBRStrategyConfig).filter(SBBRStrategyConfig.id == int(config_id)).first()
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
            db.commit()
            self._invalidate_cache(int(config_id))
            return {"id": int(row.id), "ok": True}
        finally:
            db.close()

    def set_default(self, config_id: int) -> Dict:
        db = self._session()
        try:
            from backend_api.models import SBBRStrategyConfig

            row = db.query(SBBRStrategyConfig).filter(SBBRStrategyConfig.id == int(config_id)).first()
            if not row:
                raise ValueError(f"config_id={config_id} not found")
            db.query(SBBRStrategyConfig).update({"is_default": False})
            row.is_default = True
            db.commit()
            self._invalidate_cache()
            return {"id": int(row.id), "is_default": True}
        finally:
            db.close()

    def list_precompute_config_ids(self) -> List[int]:
        try:
            configs = self.list_configs(active_only=True)
            ids = [int(c["id"]) for c in configs if c.get("is_default") or c.get("is_active")]
            return list(dict.fromkeys(ids)) or [self.get_default_config_id()]
        except Exception:
            return [self.get_default_config_id()]
