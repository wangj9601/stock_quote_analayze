"""RPE 策略引擎。"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional

from backend_core.strategies.precompute_progress import maybe_log_precompute_progress

from .config import RPEConfigManager
from .data_loader import RPEDataLoader, _norm_code
from .filters import (
    catch_up_quality_filter,
    compute_rpe_rank_score,
    liquidity_ok,
    sector_correlation_ok,
    structure_break,
    structure_filter,
)
from .kde_levels import (
    KDE_LOOKBACK_MAX,
    extract_kde_levels_expand_support,
    nearest_levels,
)
from .sector_benchmark import (
    compute_amount_weighted_return_benchmark,
    compute_equal_weight_return_benchmark,
    compute_vwap_benchmark,
    index_closes_to_benchmark,
    resolve_benchmark_mode,
)
from .signal_detector import detect_signal
from .trade_structure_plan import build_structure_plan, evaluate_exit_hints
from .zscore import latest_zscore

logger = logging.getLogger(__name__)

# screen_board(sector_slope=...) 未传入时仍按库内板斜率解析
_SLOPE_UNSET = object()


def _bars_for_lookback(bars: List[Dict[str, Any]], lookback: int) -> List[Dict[str, Any]]:
    """评估用 K 线截断到 lookback（与日终选股一致，避免全历史 KDE 带宽过大）。"""
    n = max(1, int(lookback))
    if not bars or len(bars) <= n:
        return bars
    return bars[-n:]


def _zinfo_from_bars(
    bars: List[Dict[str, Any]],
    benchmark: List[Dict[str, float]],
    trade_date: str,
    lookback: int,
    z_window: int,
    min_need: int,
) -> Optional[Dict[str, Any]]:
    """与 evaluate_in_sector 同一截断口径，只算末日 Z。"""
    if not bars or len(bars) < min_need:
        return None
    if trade_date and bars[-1]["date"] > trade_date:
        bars = [b for b in bars if b["date"] <= trade_date]
        if not bars:
            return None
    bars = _bars_for_lookback(bars, lookback)
    if len(bars) < min_need:
        return None
    closes_map = {b["date"]: b["close"] for b in bars}
    return latest_zscore(closes_map, benchmark, z_window)


class RPEStrategyEngine:
    def __init__(
        self,
        db_session=None,
        config: Optional[Dict] = None,
        board_code_source: Optional[str] = None,
    ):
        self.loader = RPEDataLoader(db_session, board_code_source=board_code_source)
        self.config_manager = RPEConfigManager()
        self.config = config or self.config_manager.get_config()
        # 同一只股票的 KDE 只依赖自身量价，概念板之间复用
        self._kde_level_cache: Dict[tuple, Dict[str, Any]] = {}
        self._kde_by_code_date: Dict[tuple, Dict[str, Any]] = {}

    def evaluate_in_sector(
        self,
        code: str,
        *,
        sector_id: str,
        sector_name: str,
        panel: Dict[str, List[Dict[str, Any]]],
        benchmark: List[Dict[str, float]],
        slope: Optional[float],
        trade_date: str,
        config: Optional[Dict] = None,
        name: Optional[str] = None,
        signal_candidates_only: bool = False,
        zinfo: Optional[Dict[str, Any]] = None,
        slope_r2: Optional[float] = None,
        slope_short: Optional[float] = None,
        sector_member_count: Optional[int] = None,
        benchmark_mode: Optional[str] = None,
        benchmark_source: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        cfg = config or self.config
        code_n = _norm_code(code)
        bars = panel.get(code_n)
        min_need = int(cfg.get("z_window", 40)) + 5
        if not bars or len(bars) < min_need:
            return None

        # 若评估日不是最新 bar，先按日截断
        if trade_date and bars[-1]["date"] > trade_date:
            bars = [b for b in bars if b["date"] <= trade_date]
            if not bars:
                return None

        # Z/流动性用 lookback_days；KDE 可额外扩到 kde_lookback_max（支撑缺失时递推）
        lookback = max(int(cfg.get("lookback_days", 250)), min_need)
        kde_max = max(
            lookback,
            int(cfg.get("kde_lookback_max", KDE_LOOKBACK_MAX)),
        )
        # panel 可能已拉到 kde_max；Z 仍只用近 lookback 日，保证信号口径稳定
        bars_full = _bars_for_lookback(bars, kde_max)
        bars = _bars_for_lookback(bars_full, lookback)
        if len(bars) < min_need:
            return None

        if zinfo is None:
            closes_map = {b["date"]: b["close"] for b in bars}
            zinfo = latest_zscore(closes_map, benchmark, int(cfg.get("z_window", 40)))
        if not zinfo:
            return None

        z_lead = float(cfg.get("z_lead", 2.0))
        z_catch = float(cfg.get("z_catch_up", -1.5))
        z_val = zinfo.get("z_score")
        catch_hit = z_val is not None and float(z_val) <= z_catch
        lead_hit = z_val is not None and float(z_val) >= z_lead
        # 日终预计算 / 选股只要有信号类型：区间内不做 KDE（scipy 多窗是主耗时）
        if signal_candidates_only and not catch_hit and not lead_hit:
            return None

        price = float(zinfo["price"])
        kde = self._cached_kde_levels(
            code_n,
            bars_full,
            price=price,
            cfg=cfg,
            lookback=lookback,
            kde_max=kde_max,
        )
        near = nearest_levels(price, kde.get("support_levels") or [], kde.get("resistance_levels") or [])
        struct = structure_filter(
            price,
            near.get("nearest_support"),
            near.get("nearest_resistance"),
            min_rr=float(cfg.get("min_rr_to_resistance", 1.5)),
            min_upside_pct=float(cfg.get("min_upside_pct", 0.0) or 0.0),
            min_downside_pct=float(cfg.get("min_downside_pct", 0.0) or 0.0),
            max_downside_pct=float(cfg.get("max_downside_pct", 0.0) or 0.0),
        )
        liq_cfg = cfg.get("liquidity") or {}
        liq = liquidity_ok(
            bars,
            lookback=int(liq_cfg.get("lookback_days", 20)),
            min_avg_amount=float(liq_cfg.get("min_avg_amount", 5_000_000)),
            min_avg_turnover_rate=float(liq_cfg.get("min_avg_turnover_rate", 0.8)),
            stock_code=code_n,
            liq_cfg=liq_cfg,
        )
        mode = resolve_benchmark_mode(benchmark_mode or cfg.get("benchmark_mode"))
        raw_ratio = zinfo.get("raw_ratio", zinfo.get("ratio"))
        ratio_out = zinfo.get("ratio")
        ratio_base_date = zinfo.get("ratio_base_date")
        if mode != "vwap_legacy":
            base = zinfo.get("ratio_base")
            if base and float(base) > 0 and raw_ratio is not None:
                ratio_out = float(raw_ratio) / float(base)
        stock_closes = {b["date"]: b["close"] for b in bars}
        bench_levels = {
            str(b.get("date")): float(b["i_t"])
            for b in (benchmark or [])
            if b.get("date") and b.get("i_t")
        }
        qcfg = cfg.get("catch_up_quality") or {}
        quality = catch_up_quality_filter(
            bars, benchmark, code=code_n, name=name, cfg=qcfg
        )
        corr_info = sector_correlation_ok(
            stock_closes,
            bench_levels,
            corr_window=int(qcfg.get("corr_window", 60) or 60),
            corr_min_obs=int(qcfg.get("corr_min_obs", 40) or 40),
            min_sector_corr=float(qcfg.get("min_sector_corr", 0.35) or 0.35),
        )
        sector_corr = quality.get("sector_corr")
        if sector_corr is None:
            sector_corr = corr_info.get("corr")
        quality_ok = True
        if catch_hit and bool(qcfg.get("enabled", False)):
            quality_ok = bool(quality.get("quality_ok"))
        sig = detect_signal(
            z_score=zinfo.get("z_score"),
            sector_slope=slope,
            structure_valid=bool(struct.get("structure_valid")),
            liquidity_ok=bool(liq.get("liquidity_ok")),
            config=cfg,
            slope_r2=slope_r2,
            slope_short=slope_short,
            quality_ok=quality_ok,
        )
        plan = build_structure_plan(
            entry_price=price,
            nearest_support=near.get("nearest_support"),
            nearest_resistance=near.get("nearest_resistance"),
        )
        min_rr = float(cfg.get("min_rr_to_resistance", 1.5))
        enable_veto = bool(cfg.get("enable_trend_veto", True))
        enable_lead_trade = bool(cfg.get("enable_lead_trade", False))
        veto = bool(sig.get("trend_veto"))
        struct_ok = bool(struct.get("structure_valid"))
        liq_ok = bool(liq.get("liquidity_ok"))
        liq_lookback = int(liq_cfg.get("lookback_days", 20))
        liq_amt_gate = liq.get("min_avg_amount_applied")
        if liq_amt_gate is None:
            liq_amt_gate = float(liq_cfg.get("min_avg_amount", 5_000_000))
        liq_tr_gate = liq.get("min_avg_turnover_rate_applied")
        if liq_tr_gate is None:
            liq_tr_gate = float(liq_cfg.get("min_avg_turnover_rate", 0.8))
        liq_seg_label = liq.get("board_segment_label") or "默认"
        judgment_steps = [
            {
                "name": "补涨 Z 阈值",
                "rule": f"Z ≤ {z_catch}",
                "actual": z_val,
                "pass": catch_hit,
            },
            {
                "name": "领涨 Z 阈值",
                "rule": f"Z ≥ {z_lead}",
                "actual": z_val,
                "pass": lead_hit,
            },
            {
                "name": "板块趋势否决",
                "rule": (
                    f"60日斜率≥{cfg.get('min_sector_slope_60', 0)}"
                    + (
                        f" 且 R²≥{cfg.get('min_sector_slope_r2')}"
                        if float(cfg.get("min_sector_slope_r2") or 0) > 0
                        else ""
                    )
                    + (
                        " 且短窗斜率≥0"
                        if cfg.get("enable_short_slope_veto")
                        else ""
                    )
                    if enable_veto
                    else "已关闭"
                ),
                "actual": slope,
                "pass": (not veto) if enable_veto else True,
                "note": sig.get("trend_veto_reason"),
            },
            {
                "name": "结构过滤",
                "rule": f"站上支撑且盈亏比≥{min_rr}",
                "actual": struct.get("rr"),
                "pass": struct_ok,
                "note": struct.get("reason"),
            },
            {
                "name": "补涨质量",
                "rule": "相关性+自身跌幅+当日跌幅+非跌停+非ST（仅 catch_up）"
                if bool((cfg.get("catch_up_quality") or {}).get("enabled"))
                else "已关闭",
                "actual": sector_corr,
                "pass": (quality_ok if catch_hit else True),
                "note": ",".join(quality.get("failed") or []) or quality.get("reason"),
            },
            {
                "name": "流动性",
                "rule": (
                    f"{liq_seg_label}近{liq_lookback}日均额≥{liq_amt_gate}"
                    f"（人民币元）且换手≥{liq_tr_gate}%"
                ),
                "actual": liq.get("avg_amount"),
                "pass": liq_ok,
                "note": (
                    f"{liq.get('reason')}; "
                    f"换手={liq.get('avg_turnover_rate')}; "
                    f"分档={liq.get('board_segment')}"
                ),
            },
            {
                "name": "入场信号",
                "rule": (
                    "catch_up：未否决+结构+流动性；"
                    f"lead：enable_lead_trade={enable_lead_trade} 时同理"
                ),
                "actual": sig.get("signal_type"),
                "pass": bool(sig.get("entry_signal")),
                "note": sig.get("reason"),
            },
        ]
        price_adjust = "qfq" if any(b.get("price_adjust") == "qfq" for b in bars_full) else "none"
        rank_score = compute_rpe_rank_score(
            sector_corr=sector_corr,
            slope_60=slope,
            z_score=zinfo.get("z_score"),
            rr=struct.get("rr"),
        )
        formula_detail = (
            "比价 R=P/I（分子=个股收盘，分母=板块量权基准）；"
            "补涨主路径：Z≤z_catch_up；领涨默认仅观察；"
            "流动性按上市板别分层均额（人民币元）+ 换手；"
            "离场仅认收盘跌破结构支撑，不用固定百分比止损。"
            if mode == "vwap_legacy"
            else (
                "比价为相对净值比 R_norm=(P_t/P_t0)/(I_t/I_t0)；"
                "分母为板块基准指数/收益链，不是量权均价；"
                "补涨主路径：Z≤z_catch_up；领涨默认仅观察；"
                "硬离场认收盘跌破结构支撑，另给比价回归/阻力/时间提示。"
            )
        )
        return {
            "code": code_n,
            "symbol": code_n,
            "name": name,
            "date": zinfo.get("date") or trade_date,
            "market_type": "CN",
            "sector_id": sector_id,
            "sector_name": sector_name,
            "z_score": zinfo.get("z_score"),
            "ratio": ratio_out,
            "close": price,
            "sector_slope": slope,
            "signal_type": sig.get("signal_type"),
            "entry_signal": bool(sig.get("entry_signal")),
            "watch_only": bool(sig.get("watch_only")),
            "trend_veto": bool(sig.get("trend_veto")),
            "support_levels": kde.get("support_levels") or [],
            "resistance_levels": kde.get("resistance_levels") or [],
            "nearest_support": near.get("nearest_support"),
            "nearest_resistance": near.get("nearest_resistance"),
            "structure_valid": bool(struct.get("structure_valid")),
            "liquidity_ok": bool(liq.get("liquidity_ok")),
            "structure_plan": plan,
            "price_adjust": price_adjust,
            "detail": {
                "signal_reason": sig.get("reason"),
                "structure": struct,
                "liquidity": liq,
                "kde_reason": kde.get("reason"),
                "bw": kde.get("bw"),
                "i_t": zinfo.get("i_t"),
                "price_adjust": price_adjust,
                "raw_ratio": raw_ratio,
                "ratio_base_date": ratio_base_date,
                "benchmark_mode": mode,
                "benchmark_source": benchmark_source
                or ("vwap" if mode == "vwap_legacy" else None),
                "sector_corr": sector_corr,
                "sector_member_count": sector_member_count,
                "rpe_rank_score": rank_score,
                "slope_r2": slope_r2,
                "slope_short": slope_short,
                "catch_up_quality": quality,
                "z_window": int(cfg.get("z_window", 40)),
                "lookback_days_applied": lookback,
                "kde_lookback_used": kde.get("lookback_used"),
                "kde_lookback_expanded": bool(kde.get("lookback_expanded")),
                "bars_used": len(bars),
                "bars_full_for_kde": len(bars_full),
                "thresholds": {
                    "z_lead": z_lead,
                    "z_catch_up": z_catch,
                    "min_rr_to_resistance": min_rr,
                    "enable_trend_veto": enable_veto,
                    "enable_lead_trade": enable_lead_trade,
                    "kde_base_factor": float(cfg.get("kde_base_factor", 1.0)),
                    "kde_min_bw": float(cfg.get("kde_min_bw", 0.01)),
                    "kde_max_bw": float(cfg.get("kde_max_bw", 0.08)),
                    "kde_expand_factor_decay": float(cfg.get("kde_expand_factor_decay", 0.85)),
                    "kde_lookback_step": int(cfg.get("kde_lookback_step", 250)),
                    "kde_lookback_max": kde_max,
                    "sector_slope_window": int(cfg.get("sector_slope_window", 60)),
                    "sector_slope_transform": str(cfg.get("sector_slope_transform") or "log"),
                    "liquidity_board_segment": liq.get("board_segment"),
                    "liquidity_min_avg_amount": liq_amt_gate,
                    "liquidity_min_avg_turnover_rate": liq_tr_gate,
                },
                "judgment": {
                    "formula": "入场 = (catch_up 或 允许交易的 lead) AND 未趋势否决 AND 结构有效 AND 流动性通过",
                    "formula_detail": formula_detail,
                    "steps": judgment_steps,
                },
            },
        }

    def evaluate_position(
        self,
        code: str,
        *,
        structure_support: Optional[float],
        date: Optional[str] = None,
        entry_price: Optional[float] = None,
        entry_date: Optional[str] = None,
        sector_id: Optional[str] = None,
        config_id: Optional[int] = None,
        structure_resistance: Optional[float] = None,
        allow_live_z: bool = True,
    ) -> Dict[str, Any]:
        cfg = self.config
        adjust = str(cfg.get("price_adjust") or "none").strip().lower() or "none"
        bars = self.loader.load_bars(code, end_date=date, limit=80, adjust=adjust)
        if not bars:
            return {"ok": False, "reason": "no_bars"}
        close = bars[-1]["close"]
        high = bars[-1].get("high")
        z_score = None
        hold_days = None
        z_source = None
        if entry_price is not None and sector_id:
            z_score, z_source = self._resolve_position_z(
                code,
                sector_id=str(sector_id),
                trade_date=bars[-1]["date"],
                config_id=config_id,
                allow_live=allow_live_z,
            )
        if entry_date:
            hold_days = sum(1 for b in bars if str(b.get("date") or "") > str(entry_date)[:10])
        hints = evaluate_exit_hints(
            close=float(close),
            high=None if high is None else float(high),
            structure_support=structure_support,
            structure_resistance=structure_resistance,
            entry_price=entry_price,
            z_score=z_score,
            hold_days=hold_days,
            exit_rules=cfg.get("exit_rules") or {},
        )
        return {
            "ok": True,
            "code": _norm_code(code),
            "date": bars[-1]["date"],
            "close": close,
            "structure_support": structure_support,
            "structure_resistance": structure_resistance,
            "structure_break": bool(hints.get("structure_break")),
            "exit_hints": hints.get("exit_hints") or [],
            "hard_exit": hints.get("hard_exit"),
            "z_score": z_score,
            "z_source": z_source,
            "hold_days": hold_days,
            "pnl": hints.get("pnl"),
            "auto_close_on_hint": False,
        }

    def _resolve_position_z(
        self,
        code: str,
        *,
        sector_id: str,
        trade_date: str,
        config_id: Optional[int],
        allow_live: bool,
    ) -> tuple:
        """日终 trace 优先；缺失时允许单股现算。批量列表应关闭 allow_live。"""
        cache = getattr(self, "_pos_z_cache", None)
        if cache is None:
            self._pos_z_cache = {}
            cache = self._pos_z_cache
        cid = int(config_id) if config_id is not None else int(
            (self.config or {}).get("_config_id") or 0
        )
        key = (str(sector_id), str(trade_date)[:10], cid, _norm_code(code))
        if key in cache:
            return cache[key]
        db = getattr(self.loader, "_db", None)
        if db is not None and cid:
            try:
                from datetime import datetime as _dt

                from backend_api.models import RPESignalTrace

                d = _dt.strptime(str(trade_date)[:10], "%Y-%m-%d").date()
                row = (
                    db.query(RPESignalTrace)
                    .filter(
                        RPESignalTrace.code == _norm_code(code),
                        RPESignalTrace.trade_date == d,
                        RPESignalTrace.config_id == cid,
                        RPESignalTrace.sector_id == str(sector_id),
                    )
                    .first()
                )
                if row is not None and row.z_score is not None:
                    cache[key] = (float(row.z_score), "trace")
                    return cache[key]
            except Exception:
                try:
                    db.rollback()
                except Exception:
                    pass
        if not allow_live:
            cache[key] = (None, "missing")
            return cache[key]
        try:
            rows = self.screen_board(
                sector_id,
                sector_id,
                date=trade_date,
                include_no_signal=True,
                codes_filter={_norm_code(code)},
                price_adjust=str(self.config.get("price_adjust") or "none"),
            )
            z = None
            for r in rows:
                if r.get("code") == _norm_code(code) and r.get("z_score") is not None:
                    z = float(r["z_score"])
                    break
            cache[key] = (z, "live" if z is not None else "missing")
            return cache[key]
        except Exception:
            cache[key] = (None, "missing")
            return cache[key]

    def _resolve_board_trend_slope(
        self,
        board_code: str,
        *,
        board_kind: str = "industry",
        end_date: Optional[str] = None,
        window: int = 60,
    ) -> Optional[float]:
        """趋势否决用板斜率：优先读库，缺失则现算入库（与行情/GMS 同口径）。"""
        from backend_core.board_metrics.sector_slope_store import (
            ensure_board_sector_slope,
            load_board_sector_slopes,
        )

        db = getattr(self.loader, "_db", None)
        if db is None:
            return None
        kind = str(board_kind or "industry").strip().lower()
        if kind == "index":
            return None  # 指数板块暂无板斜率日表
        if kind not in ("industry", "concept"):
            kind = "industry"
        win = int(window or 60)
        try:
            stored = load_board_sector_slopes(
                db,
                [board_code],
                board_kind=kind,
                asof_date=end_date,
                window=win,
            )
            row = (stored or {}).get(board_code) or {}
            if row.get("sector_slope") is not None:
                return float(row["sector_slope"])
        except Exception as e:
            logger.debug("RPE load board slope failed %s: %s", board_code, e)
            try:
                db.rollback()
            except Exception:
                pass
        try:
            filled = ensure_board_sector_slope(
                db,
                board_code,
                board_kind=kind,
                end_date=end_date,
                window=win,
                commit=True,
            )
            if filled and filled.get("sector_slope") is not None:
                return float(filled["sector_slope"])
        except Exception as e:
            logger.warning("RPE ensure board slope failed %s: %s", board_code, e)
            try:
                db.rollback()
            except Exception:
                pass
        return None

    def _resolve_board_trend_pack(
        self,
        board_code: str,
        *,
        board_kind: str = "industry",
        end_date: Optional[str] = None,
        window: int = 60,
        short_window: int = 20,
    ) -> Dict[str, Any]:
        from backend_core.board_metrics.sector_slope_store import (
            ensure_board_sector_slope,
            load_board_sector_slopes,
        )

        empty = {
            "sector_slope": None,
            "slope_r2": None,
            "slope_short": None,
        }
        db = getattr(self.loader, "_db", None)
        if db is None:
            slope = self._resolve_board_trend_slope(
                board_code, board_kind=board_kind, end_date=end_date, window=window
            )
            empty["sector_slope"] = slope
            return empty
        kind = str(board_kind or "industry").strip().lower()
        if kind == "index":
            return empty
        if kind not in ("industry", "concept"):
            kind = "industry"
        pack = dict(empty)
        try:
            stored60 = load_board_sector_slopes(
                db, [board_code], board_kind=kind, asof_date=end_date, window=int(window)
            )
            row60 = (stored60 or {}).get(board_code) or {}
            if row60.get("sector_slope") is None:
                filled = ensure_board_sector_slope(
                    db,
                    board_code,
                    board_kind=kind,
                    end_date=end_date,
                    window=int(window),
                    commit=True,
                )
                row60 = filled or row60
            if row60.get("sector_slope") is not None:
                pack["sector_slope"] = float(row60["sector_slope"])
            if row60.get("slope_r2") is not None:
                pack["slope_r2"] = float(row60["slope_r2"])
        except Exception as e:
            logger.debug("RPE slope pack 60 failed %s: %s", board_code, e)
            try:
                db.rollback()
            except Exception:
                pass
        try:
            stored_s = load_board_sector_slopes(
                db,
                [board_code],
                board_kind=kind,
                asof_date=end_date,
                window=int(short_window),
            )
            row_s = (stored_s or {}).get(board_code) or {}
            if row_s.get("sector_slope") is None:
                filled_s = ensure_board_sector_slope(
                    db,
                    board_code,
                    board_kind=kind,
                    end_date=end_date,
                    window=int(short_window),
                    commit=True,
                )
                row_s = filled_s or row_s
            if row_s.get("sector_slope") is not None:
                pack["slope_short"] = float(row_s["sector_slope"])
        except Exception as e:
            logger.debug("RPE slope pack short failed %s: %s", board_code, e)
            try:
                db.rollback()
            except Exception:
                pass
        return pack

    def _build_board_benchmark(
        self,
        *,
        board_code: str,
        board_kind: str,
        panel: Dict[str, List[Dict[str, Any]]],
        date_members: Dict[str, Any],
        end_date: Optional[str],
        lookback: int,
        min_need: int,
        cfg: Dict[str, Any],
        price_adjust: str,
    ) -> Dict[str, Any]:
        mode = resolve_benchmark_mode(cfg.get("benchmark_mode"))
        min_members = int((cfg.get("scan") or {}).get("min_sector_members", 5))
        if mode == "vwap_legacy":
            bm = compute_vwap_benchmark(date_members)
            return {"benchmark": bm, "benchmark_mode": mode, "benchmark_source": "vwap"}

        db = getattr(self.loader, "_db", None)
        if db is not None and str(board_kind or "") in ("industry", "concept"):
            try:
                from backend_core.board_metrics.sector_slope_store import (
                    load_board_index_closes,
                )

                closes = load_board_index_closes(
                    db,
                    board_code,
                    board_kind=board_kind,
                    end_date=end_date,
                    lookback=max(int(lookback), min_need + 5),
                )
                if len(closes) >= int(min_need):
                    return {
                        "benchmark": index_closes_to_benchmark(closes),
                        "benchmark_mode": mode,
                        "benchmark_source": "ths_index",
                    }
            except Exception as e:
                logger.debug("RPE index benchmark fallback %s: %s", board_code, e)
                try:
                    db.rollback()
                except Exception:
                    pass

        chain_panel = panel
        # 回退收益链要求前复权成分；若当前评估口径不是 qfq，另拉一份 qfq 面板
        if str(price_adjust or "none") != "qfq":
            try:
                codes = list(panel.keys())
                chain_panel = self.loader.load_sector_panel(
                    codes,
                    end_date=end_date,
                    lookback=lookback,
                    adjust="qfq",
                )
            except Exception:
                chain_panel = panel
        if mode == "amount_weight_return":
            bm = compute_amount_weighted_return_benchmark(
                chain_panel, min_members=min_members
            )
            src = "amount_weight_return"
        else:
            bm = compute_equal_weight_return_benchmark(
                chain_panel, min_members=min_members
            )
            src = "equal_weight_return"
        return {"benchmark": bm, "benchmark_mode": mode, "benchmark_source": src}

    def _cached_kde_levels(
        self,
        code: str,
        bars_full: List[Dict[str, Any]],
        *,
        price: float,
        cfg: Dict[str, Any],
        lookback: int,
        kde_max: int,
    ) -> Dict[str, Any]:
        """KDE 只看个股量价。同一配置、同一截断窗口下跨概念板复用。"""
        first = bars_full[0]["date"] if bars_full else ""
        last = bars_full[-1]["date"] if bars_full else ""
        step = int(cfg.get("kde_lookback_step", 250))
        base_factor = float(cfg.get("kde_base_factor", 1.0))
        grid_points = int(cfg.get("kde_grid_points", 200))
        min_bw = float(cfg.get("kde_min_bw", 0.01))
        max_bw = float(cfg.get("kde_max_bw", 0.08))
        decay = float(cfg.get("kde_expand_factor_decay", 0.85))
        fast_rpe = (os.getenv("RPE_FAST_PRECOMPUTE") or "1").strip().lower() not in (
            "0",
            "false",
            "no",
            "off",
        )
        cd_key = (
            code,
            last,
            round(float(price), 4),
            int(lookback),
            int(kde_max),
            step,
            round(base_factor, 6),
            grid_points,
            round(min_bw, 6),
            round(max_bw, 6),
            round(decay, 6),
        )
        if fast_rpe:
            cached_cd = self._kde_by_code_date.get(cd_key)
            if cached_cd is not None:
                return cached_cd
        key = (
            code,
            first,
            last,
            len(bars_full),
            round(float(price), 4),
            int(lookback),
            int(kde_max),
            step,
            round(base_factor, 6),
            grid_points,
            round(min_bw, 6),
            round(max_bw, 6),
            round(decay, 6),
        )
        cached = self._kde_level_cache.get(key)
        if cached is not None:
            if fast_rpe:
                self._kde_by_code_date[cd_key] = cached
            return cached
        kde = extract_kde_levels_expand_support(
            [b["close"] for b in bars_full],
            [b["volume"] for b in bars_full],
            price=price,
            initial_lookback=lookback,
            step=step,
            max_lookback=kde_max,
            base_factor=base_factor,
            grid_points=grid_points,
            min_bw=min_bw,
            max_bw=max_bw,
            expand_factor_decay=decay,
        )
        self._kde_level_cache[key] = kde
        if fast_rpe and (len(bars_full) >= kde_max or kde.get("ok")):
            self._kde_by_code_date[cd_key] = kde
        return kde

    def screen_board(
        self,
        board_code: str,
        board_name: str,
        *,
        date: Optional[str] = None,
        config: Optional[Dict] = None,
        entry_only: bool = False,
        board_kind: str = "industry",
        include_no_signal: bool = False,
        members: Optional[List[Dict[str, str]]] = None,
        sector_slope: Any = _SLOPE_UNSET,
        codes_filter: Optional[set] = None,
        price_adjust: Optional[str] = None,
        factor_source: str = "auto",
        refresh_factor: bool = False,
    ) -> List[Dict[str, Any]]:
        cfg = config or self.config
        lookback = int(cfg.get("lookback_days", 250))
        kde_max = max(lookback, int(cfg.get("kde_lookback_max", KDE_LOOKBACK_MAX)))
        min_members = int((cfg.get("scan") or {}).get("min_sector_members", 5))
        if members is None:
            members = self.loader.load_board_members(board_code, board_kind=board_kind)
        if len(members) < min_members:
            return []
        codes = [m["code"] for m in members]
        name_map = {m["code"]: (m.get("name") or None) for m in members}
        # 单股/自选目标股若不在成分列表（编码差异等），仍并入面板以便评估
        if codes_filter:
            for c in codes_filter:
                cn = _norm_code(c)
                if cn and cn not in name_map:
                    codes.append(cn)
                    name_map[cn] = None
        # 成分表缺名 / 自选并入时补 stock_basic_info
        missing_names = [c for c, n in name_map.items() if not (str(n or "").strip())]
        if missing_names:
            try:
                filled = self.loader.load_stock_names(missing_names)
                for c in missing_names:
                    if filled.get(c):
                        name_map[c] = filled[c]
            except Exception as e:
                logger.warning("screen_board 补全股票名称失败 board=%s: %s", board_code, e)
        adjust_n = str(
            price_adjust
            if price_adjust not in (None, "")
            else (cfg.get("price_adjust") or "none")
        ).strip().lower() or "none"
        # 非明细场景：Z 落在区间内不会落库/展示，跳过 KDE；panel 先按 lookback 拉，
        # 仅信号候选再扩到 kde_max（概念全市场预计算的主耗时来自 KDE + 过长日线）。
        candidates_only = not bool(include_no_signal)
        panel_lookback = lookback if candidates_only else kde_max
        panel = self.loader.load_sector_panel(
            codes,
            end_date=date,
            lookback=panel_lookback,
            adjust=adjust_n,
            factor_source=factor_source,
            refresh_factor=refresh_factor,
        )
        if len(panel) < min_members:
            return []
        date_members = self.loader.build_date_members(panel)
        z_win_need = int(cfg.get("z_window", 40)) + 5
        bm_info = self._build_board_benchmark(
            board_code=board_code,
            board_kind=board_kind,
            panel=panel,
            date_members=date_members,
            end_date=date,
            lookback=max(lookback, kde_max),
            min_need=z_win_need,
            cfg=cfg,
            price_adjust=adjust_n,
        )
        benchmark = bm_info.get("benchmark") or []
        if len(benchmark) < z_win_need:
            return []
        slope_window = int(cfg.get("sector_slope_window", 60))
        short_window = int(cfg.get("sector_slope_short_window", 20) or 20)
        slope_r2 = None
        slope_short = None
        if sector_slope is _SLOPE_UNSET:
            pack = self._resolve_board_trend_pack(
                board_code,
                board_kind=board_kind,
                end_date=date,
                window=slope_window,
                short_window=short_window,
            )
            slope = pack.get("sector_slope")
            slope_r2 = pack.get("slope_r2")
            slope_short = pack.get("slope_short")
        elif isinstance(sector_slope, dict):
            slope = sector_slope.get("sector_slope")
            slope_r2 = sector_slope.get("slope_r2")
            slope_short = sector_slope.get("slope_short")
            slope = None if slope is None else float(slope)
        else:
            slope = None if sector_slope is None else float(sector_slope)
        trade_date = date or (benchmark[-1]["date"] if benchmark else self.loader.resolve_trade_date())
        member_count = len(members)

        # 全成分建基准；仅对目标代码评估（单股/自选过滤时）
        eval_codes = list(panel.keys())
        if codes_filter is not None:
            filt = {_norm_code(c) for c in codes_filter}
            eval_codes = [c for c in eval_codes if c in filt]
            # 目标股有日线但未进 panel 键名时再补一次
            for c in filt:
                if c not in panel:
                    bars = self.loader.load_bars(
                        c,
                        end_date=date,
                        limit=panel_lookback,
                        adjust=adjust_n,
                        factor_source=factor_source,
                        refresh_factor=refresh_factor,
                    )
                    if bars:
                        panel[c] = bars
                        eval_codes.append(c)

        z_lead = float(cfg.get("z_lead", 2.0))
        z_catch = float(cfg.get("z_catch_up", -1.5))
        z_win = int(cfg.get("z_window", 40))
        min_need = z_win + 5
        z_by_code: Dict[str, Dict[str, Any]] = {}
        for code in eval_codes:
            zinfo = _zinfo_from_bars(
                panel.get(code) or [],
                benchmark,
                trade_date,
                lookback,
                z_win,
                min_need,
            )
            if zinfo and zinfo.get("z_score") is not None:
                z_by_code[code] = zinfo

        # 候选路径：Z 触阈值的股票再补足 KDE 回看（已命中跨板 KDE 缓存的股票直接跳过 DB 扩展查库）
        if candidates_only and kde_max > lookback:
            fast_rpe = (os.getenv("RPE_FAST_PRECOMPUTE") or "1").strip().lower() not in (
                "0",
                "false",
                "no",
                "off",
            )
            step = int(cfg.get("kde_lookback_step", 250))
            base_factor = float(cfg.get("kde_base_factor", 1.0))
            grid_points = int(cfg.get("kde_grid_points", 200))
            min_bw = float(cfg.get("kde_min_bw", 0.01))
            max_bw = float(cfg.get("kde_max_bw", 0.08))
            decay = float(cfg.get("kde_expand_factor_decay", 0.85))
            need_extend: List[str] = []
            for code, zinfo in z_by_code.items():
                z_val = float(zinfo["z_score"])
                if z_val <= z_catch or z_val >= z_lead:
                    bars = panel.get(code) or []
                    if len(bars) < kde_max:
                        if fast_rpe and bars:
                            last_d = bars[-1].get("date") or ""
                            px = float(bars[-1].get("close") or 0)
                            cd_key = (
                                code,
                                last_d,
                                round(px, 4),
                                int(lookback),
                                int(kde_max),
                                step,
                                round(base_factor, 6),
                                grid_points,
                                round(min_bw, 6),
                                round(max_bw, 6),
                                round(decay, 6),
                            )
                            if cd_key in self._kde_by_code_date:
                                continue
                        need_extend.append(code)
            if need_extend:
                extended = self.loader.load_bars_batch(
                    need_extend,
                    end_date=date,
                    limit=kde_max,
                    adjust=adjust_n,
                    factor_source=factor_source,
                    refresh_factor=refresh_factor,
                    store_cache=False,
                )
                for code, bars in extended.items():
                    if bars:
                        panel[code] = bars

        results = []
        for code in eval_codes:
            zinfo = z_by_code.get(code)
            if candidates_only:
                if not zinfo:
                    continue
                z_val = float(zinfo["z_score"])
                if not (z_val <= z_catch or z_val >= z_lead):
                    continue
            try:
                row = self.evaluate_in_sector(
                    code,
                    sector_id=board_code,
                    sector_name=board_name,
                    panel=panel,
                    benchmark=benchmark,
                    slope=slope,
                    trade_date=trade_date,
                    config=cfg,
                    name=name_map.get(code),
                    signal_candidates_only=candidates_only,
                    zinfo=zinfo,
                    slope_r2=None if slope_r2 is None else float(slope_r2),
                    slope_short=None if slope_short is None else float(slope_short),
                    sector_member_count=member_count,
                    benchmark_mode=bm_info.get("benchmark_mode"),
                    benchmark_source=bm_info.get("benchmark_source"),
                )
                if not row:
                    continue
                if entry_only and not row.get("entry_signal"):
                    continue
                # 选股默认只要有信号类型；单股明细可返回区间内（in_band）结果
                if (
                    not include_no_signal
                    and not row.get("signal_type")
                    and not row.get("entry_signal")
                ):
                    continue
                results.append(row)
            except Exception as e:
                logger.debug("RPE evaluate %s in %s failed: %s", code, board_code, e)
        return results

    def _resolve_boards_for_codes(
        self,
        codes: List[str],
        board_kind: str,
    ) -> List[Dict[str, str]]:
        """
        为代码列表解析**固定主板块**（每只股票只对应一个板块）。
        优先指定 kind（默认行业）；无归属则回退概念。
        同 kind 多板块：scan.primary_board_pick=fewest 取成分最少，否则取最多。
        返回项含 board_code / board_name / board_kind（按板块去重）。
        """
        kind = str(board_kind or "industry").strip().lower()
        if kind not in ("industry", "concept", "index"):
            kind = "industry"
        jobs: List[Dict[str, str]] = []
        seen = set()
        for c in codes:
            scan = (self.config or {}).get("scan") or {}
            pick = str(scan.get("primary_board_pick") or "most").strip().lower()
            max_by = scan.get("max_members_by_kind") or {}
            picked = self.loader.resolve_primary_board(
                c,
                board_kind=kind,
                allow_fallback=(kind == "industry"),
                pick=pick,
                min_members=int(scan.get("min_sector_members", 5) or 5),
                max_members_by_kind=max_by,
            )
            if not picked:
                continue
            use_kind = str(picked.get("board_kind") or kind)
            key = (str(picked["board_code"]), use_kind)
            if key in seen:
                continue
            seen.add(key)
            jobs.append(
                {
                    "board_code": str(picked["board_code"]),
                    "board_name": str(picked.get("board_name") or picked["board_code"]),
                    "board_kind": use_kind,
                }
            )
        return jobs

    def screen(
        self,
        *,
        date: Optional[str] = None,
        config: Optional[Dict] = None,
        board_codes: Optional[List[str]] = None,
        codes: Optional[List[str]] = None,
        entry_only: bool = False,
        signal_type: Optional[str] = None,
        max_results: Optional[int] = None,
        board_kind: str = "industry",
        include_no_signal: bool = False,
        price_adjust: Optional[str] = None,
        factor_source: str = "auto",
        refresh_factor: bool = False,
    ) -> List[Dict[str, Any]]:
        cfg = config or self.config
        scan = cfg.get("scan") or {}
        max_n = max_results if max_results is not None else int(scan.get("max_results", 200))
        trade_date = date or self.loader.resolve_trade_date()
        kind = str(board_kind or "industry").strip().lower()
        if kind not in ("industry", "concept", "index"):
            kind = "industry"
        code_filter = {_norm_code(c) for c in codes} if codes else None
        adjust_n = str(
            price_adjust
            if price_adjust not in (None, "")
            else (cfg.get("price_adjust") or "none")
        ).strip().lower() or "none"

        board_jobs: List[Dict[str, str]]
        if board_codes:
            all_boards = {b["board_code"]: b for b in self.loader.list_boards(kind)}
            board_jobs = []
            for bc in board_codes:
                b = all_boards.get(bc)
                if not b:
                    looked = self.loader.lookup_board_name(bc, board_kind=kind)
                    b = {"board_code": bc, "board_name": looked or bc}
                board_jobs.append(
                    {
                        "board_code": b["board_code"],
                        "board_name": b.get("board_name") or b["board_code"],
                        "board_kind": kind,
                    }
                )
        elif codes:
            # 自选/单股：按个股归属板块建簇（行业优先，无则概念）
            board_jobs = self._resolve_boards_for_codes(list(codes), kind)
        else:
            # 全市场：读配置 scan.board_kind（旧默认 concept；rpe_v2 为 industry）
            kind = str(scan.get("board_kind") or "concept").strip().lower()
            if kind not in ("industry", "concept", "index"):
                kind = "concept"
            boards = self.loader.list_boards(kind, limit=scan.get("max_boards"))
            filt = getattr(self.loader, "filter_boards_by_member_cap", None)
            if callable(filt):
                filtered = filt(boards, kind, scan)
                if isinstance(filtered, list):
                    boards = filtered
            board_jobs = [
                {
                    "board_code": b["board_code"],
                    "board_name": b.get("board_name") or b["board_code"],
                    "board_kind": kind,
                }
                for b in boards
            ]

        results: List[Dict[str, Any]] = []
        total_boards = len(board_jobs)
        progress_state: Dict[str, Any] = {"last": 0}
        for idx, b in enumerate(board_jobs, start=1):
            rows = self.screen_board(
                b["board_code"],
                b.get("board_name") or b["board_code"],
                date=trade_date,
                config=cfg,
                entry_only=False,
                board_kind=b.get("board_kind") or kind,
                include_no_signal=include_no_signal,
                codes_filter=code_filter,
                price_adjust=adjust_n,
                factor_source=factor_source,
                refresh_factor=refresh_factor,
            )
            for r in rows:
                if code_filter is not None and r["code"] not in code_filter:
                    continue
                if entry_only and not r.get("entry_signal"):
                    continue
                if signal_type and r.get("signal_type") != signal_type:
                    continue
                results.append(r)
            maybe_log_precompute_progress(
                logger,
                "RPE",
                idx,
                total_boards,
                state=progress_state,
                extra="板块",
            )

        # 同股多板块去重（显式多选板块时仍可能撞车）：保留 |z| 最大
        # 与 load_traces(dedupe_by_code=True) / 选股页读预计算对齐
        # 单股/自选路径已固定主板块，通常不会产生同股多行
        from .signal_storage import dedupe_rpe_rows_by_code

        out = dedupe_rpe_rows_by_code(
            results,
            board_kind=kind,
            dedupe_rule=str(scan.get("dedupe_rule") or "abs_z"),
        )
        return out[:max_n]
