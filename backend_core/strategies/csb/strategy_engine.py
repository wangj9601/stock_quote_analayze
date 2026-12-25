# -*- coding: utf-8 -*-
"""CSB 策略引擎：单票评估 + 全市场扫描。"""

from __future__ import annotations

import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Tuple

from backend_core.strategies.precompute_progress import maybe_log_precompute_progress

from .config import (
    BUY_SIGNAL_TYPES,
    CSB_BREAKOUT,
    CSB_LPS,
    CSBConfigManager,
    CSB_PROBE,
    CSB_SETUP,
)
from .channel import build_channel_series, channel_state_at
from .data_loader import CSBDataLoader, _norm_code, history_calendar_days_for_fetch
from .entry_detector import detect_entry

logger = logging.getLogger(__name__)

ProgressCb = Callable[[int, int, str], None]
CancelCheck = Callable[[], bool]


def _screen_workers() -> int:
    raw = (os.getenv("CSB_SCREEN_WORKERS") or "").strip()
    if raw.isdigit():
        return max(1, min(16, int(raw)))
    n = os.cpu_count() or 4
    return max(1, min(4, n))


def _eval_range_enabled() -> bool:
    raw = (os.getenv("CSB_EVAL_RANGE") or "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def _fast_precompute_enabled() -> bool:
    raw = (os.getenv("CSB_FAST_PRECOMPUTE") or "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def _evaluate_one_with_series(
    bars: List[Dict[str, Any]],
    *,
    code: str,
    name: str,
    trade_date: str,
    cfg: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """单日评估复用预计算通道序列（与 evaluate_one 口径 100% 一致，避免回溯重复算 MA）。"""
    if not bars:
        return None
    if not _eval_range_enabled():
        return evaluate_one(bars, code=code, name=name, trade_date=trade_date, config=cfg)
    series = build_channel_series(bars, cfg)
    end_idx = len(bars) - 1

    def _channel_at(idx: int) -> Dict[str, Any]:
        return channel_state_at(series, idx, cfg)

    return evaluate_one(
        bars,
        code=code,
        name=name,
        trade_date=trade_date,
        config=cfg,
        channel=_channel_at(end_idx),
        channel_provider=_channel_at,
    )


def evaluate_range(
    bars: List[Dict[str, Any]],
    dates: List[str],
    *,
    code: str = "",
    name: str = "",
    config: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """一次构建通道序列，按多日评点；字段口径对齐逐日 ``evaluate_one``。"""
    if not bars or not dates:
        return []
    cfg = config or CSBConfigManager().get_default_config()
    wanted = {str(d)[:10] for d in dates if str(d).strip()}
    date_to_end: Dict[str, int] = {}
    for i, b in enumerate(bars):
        ds = str(b.get("date") or "")[:10]
        if ds in wanted:
            date_to_end[ds] = i
    if not date_to_end:
        return []

    series = build_channel_series(bars, cfg)

    def _channel_at(end_idx: int) -> Dict[str, Any]:
        return channel_state_at(series, end_idx, cfg)

    out: List[Dict[str, Any]] = []
    for d in dates:
        ds = str(d)[:10]
        end_i = date_to_end.get(ds)
        if end_i is None:
            continue
        try:
            sub = bars[: end_i + 1]
            row = evaluate_one(
                sub,
                code=code,
                name=name,
                trade_date=ds,
                config=cfg,
                channel=_channel_at(end_i),
                channel_provider=_channel_at,
            )
        except Exception as e:
            logger.debug("CSB evaluate_range skip %s %s: %s", code, ds, e)
            continue
        if row:
            out.append(row)
    return out


def _hits_for_stock_dates(
    code: str,
    name: str,
    hist_asc: List[Dict[str, Any]],
    dates: List[str],
    cfg: Dict[str, Any],
    *,
    require_entry: bool = True,
) -> List[Dict[str, Any]]:
    """对已拉正序行情，按多个交易日截断评点。"""
    if not hist_asc or not dates:
        return []
    min_score = float(cfg.get("min_score") or 0)
    out: List[Dict[str, Any]] = []

    if _eval_range_enabled():
        try:
            rows = evaluate_range(
                hist_asc, dates, code=code, name=name, config=cfg
            )
        except Exception as e:
            logger.debug("CSB evaluate_range failed %s: %s; fallback legacy", code, e)
            rows = None
        if rows is not None:
            for row in rows:
                if require_entry and not row.get("entry_signal"):
                    continue
                if require_entry and float(row.get("score") or 0) < min_score:
                    continue
                out.append(row)
            return out

    wanted = {str(d)[:10] for d in dates}
    date_to_end: Dict[str, int] = {}
    for i, b in enumerate(hist_asc):
        ds = str(b.get("date") or "")[:10]
        if ds in wanted:
            date_to_end[ds] = i
    for d in dates:
        end_i = date_to_end.get(str(d)[:10])
        if end_i is None:
            continue
        try:
            sub = hist_asc[: end_i + 1]
            row = evaluate_one(sub, code=code, name=name, trade_date=d, config=cfg)
        except Exception as e:
            logger.debug("CSB range-screen skip %s %s: %s", code, d, e)
            continue
        if not row:
            continue
        if require_entry and not row.get("entry_signal"):
            continue
        if require_entry and float(row.get("score") or 0) < min_score:
            continue
        out.append(row)
    return out


def _filter_screen_row(
    row: Optional[Dict[str, Any]],
    *,
    require_entry: bool,
    require_setup: bool,
    min_score: float,
) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    if require_setup and not row.get("setup_ok"):
        return None
    if require_entry and not row.get("entry_signal"):
        return None
    if require_entry and float(row.get("score") or 0) < min_score:
        return None
    return row


def compute_score_detail(result: Dict[str, Any], config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    SETUP/入场质量综合分（0～100）及分项明细。
    分项：粘合天数≤25、≥30日加权、粘合带宽≤15、回踩≤15、地量10、换手10、Spring、PROBE+12 / LPS+16 / BREAKOUT+20。
    """
    pcfg = (config or {}).get("premium") or {}
    ch = result.get("channel") or {}
    sq_days = float(ch.get("squeeze_days") or 0)
    # 粘合天数在约 20 日附近最高，过短或过长都降分。
    squeeze_days_score = max(0.0, 25.0 - abs(sq_days - 20.0) * 1.25)

    band_lo = float(pcfg.get("squeeze_band_lo", 16))
    band_hi = float(pcfg.get("squeeze_band_hi", 25))
    prem_pts = float(pcfg.get("squeeze_bonus", 8.0))
    squeeze_premium = prem_pts if band_lo <= sq_days <= band_hi else 0.0
    spring_pts = float(pcfg.get("spring_bonus", 6.0)) if result.get("spring_ok") else 0.0

    sq_pct = ch.get("squeeze_pct")
    if sq_pct is not None:
        # 带宽约 2% 最高，极窄或明显张开都降分。
        squeeze_pct_score = max(0.0, 15.0 * (1.0 - abs(float(sq_pct) - 0.02) / 0.02))
    else:
        squeeze_pct_score = 0.0

    touches = float(result.get("touch_count") or 0)
    touch_score = max(0.0, 15.0 - abs(touches - 4.5) * 4.0)

    dry_ok = bool((result.get("dry_vol") or {}).get("dry_ok"))
    dry_score = 10.0 if dry_ok else 0.0

    turnover_ok = bool(result.get("turnover_ok"))
    turnover_score = 10.0 if turnover_ok else 0.0

    signal_type = result.get("signal_type")
    entry_bonus = 0.0
    vol_bonus = 0.0
    vm = result.get("vol_expand_mult")
    entry_cfg = (config or {}).get("entry") or {}
    vol_ref = float(entry_cfg.get("vol_expand_mult") or pcfg.get("vol_expand_mult") or 2.0)
    if vol_ref <= 0:
        vol_ref = 2.0
    if signal_type == CSB_PROBE:
        entry_bonus = 12.0
        probe_vr = result.get("vol_ratio_5_20")
        probe_max = float(entry_cfg.get("vol_ratio_probe_max") or 0.8)
        if probe_max <= 0:
            probe_max = 0.8
        # PROBE 要求缩量：5/20 量比越小（越缩量）得分越高，避免越放量越加分的反向奖励。
        if probe_vr is not None:
            try:
                pvr = float(probe_vr)
                if pvr > 0:
                    vol_bonus = max(0.0, min(10.0, 10.0 * (1.0 - pvr / probe_max)))
            except (TypeError, ValueError):
                vol_bonus = 0.0
    elif signal_type == CSB_BREAKOUT:
        entry_bonus = 20.0
        # 倍数是比值，不能直接当分数：达到突破阈值即满分，更高倍数不再加分。
        if vm is not None and float(vm) > 0:
            vol_bonus = min(10.0, 10.0 * float(vm) / vol_ref)
    elif signal_type == CSB_LPS:
        entry_bonus = 16.0
        lps_vr = result.get("lps_vol_ratio")
        lps_max = float(entry_cfg.get("lps_vol_ratio_max") or 0.8)
        if lps_max <= 0:
            lps_max = 0.8
        # LPS 为突破后缩量回踩：相对突破日缩量越充分得分越高。
        if lps_vr is not None:
            try:
                lvr = float(lps_vr)
                if lvr > 0:
                    vol_bonus = max(0.0, min(10.0, 10.0 * (1.0 - lvr / lps_max)))
            except (TypeError, ValueError):
                vol_bonus = 0.0

    raw = (
        squeeze_days_score
        + squeeze_premium
        + squeeze_pct_score
        + touch_score
        + dry_score
        + turnover_score
        + spring_pts
        + entry_bonus
        + vol_bonus
    )
    total = round(min(100.0, raw), 2)

    return {
        "total": total,
        "parts": {
            "squeeze_days": {
                "score": round(squeeze_days_score, 2),
                "max": 25.0,
                "value": sq_days,
                "formula": "max(0, 25 − |squeeze_days − 20| × 1.25)",
            },
            "squeeze_premium": {
                "score": round(squeeze_premium, 2),
                "max": prem_pts,
                "value": sq_days,
                "formula": f"粘合 {band_lo:.0f}～{band_hi:.0f} 日 +{prem_pts:.0f}",
            },
            "spring": {
                "score": round(spring_pts, 2),
                "max": float(pcfg.get("spring_bonus", 6.0)),
                "ok": bool(result.get("spring_ok")),
                "formula": "近端出现 Spring +6",
            },
            "squeeze_pct": {
                "score": round(squeeze_pct_score, 2),
                "max": 15.0,
                "value": float(sq_pct) if sq_pct is not None else None,
                "formula": "max(0, 15 × (1 − |squeeze_pct − 0.02| / 0.02))",
            },
            "touches": {
                "score": round(touch_score, 2),
                "max": 15.0,
                "value": touches,
                "formula": "max(0, 15 − |touch_count − 4.5| × 4)",
            },
            "dry_vol": {
                "score": round(dry_score, 2),
                "max": 10.0,
                "ok": dry_ok,
                "formula": "地量成立 +10",
            },
            "turnover": {
                "score": round(turnover_score, 2),
                "max": 10.0,
                "ok": turnover_ok,
                "formula": "20日均换手达标 +10",
            },
            "entry_type": {
                "score": round(entry_bonus, 2),
                "max": 20.0,
                "signal_type": signal_type,
                "formula": "PROBE +12 / LPS +16 / BREAKOUT +20",
            },
            "vol_expand": {
                "score": round(vol_bonus, 2),
                "max": 10.0,
                "value": float(vm) if vm is not None else None,
                "formula": f"PROBE 用 vol_ratio_5_20，BREAKOUT 用放量倍数：min(10, 10×倍数/{vol_ref:g})",
            },
        },
    }


def compute_score(result: Dict[str, Any], config: Dict[str, Any]) -> float:
    """SETUP/入场质量综合分（0～100）。"""
    return float(compute_score_detail(result, config).get("total") or 0.0)


def evaluate_one(
    bars: List[Dict[str, Any]],
    *,
    code: str = "",
    name: str = "",
    trade_date: Optional[str] = None,
    config: Optional[Dict[str, Any]] = None,
    channel: Optional[Dict[str, Any]] = None,
    channel_provider=None,
) -> Optional[Dict[str, Any]]:
    """
    纯函数友好：给定正序 bars 评估 CSB 信号。
    channel / channel_provider：区间扫描注入预计算通道，口径与现算一致。
    """
    cfg = config or CSBConfigManager().get_default_config()
    min_bars = int(cfg.get("min_listing_bars") or 250)
    if len(bars) < min_bars:
        return None

    entry = detect_entry(
        bars, cfg, channel=channel, channel_provider=channel_provider
    )
    td = trade_date or (str(bars[-1].get("date") or "")[:10] if bars else "")
    signal_type = entry.get("signal_type")
    if not signal_type and entry.get("setup_ok"):
        signal_type = CSB_SETUP

    # 入场评估时 entry.signal_type 可能尚未落到 SETUP；评分按最终展示类型一致
    score_entry = dict(entry)
    score_entry["signal_type"] = signal_type
    score_detail = compute_score_detail(score_entry, cfg)

    setup_keys = (
        "reason", "turnover_avg_20", "turnover_ok", "touch_count", "touch_episodes",
        "touch_ok", "ma250", "dry_vol", "wyckoff", "up_down_vol_ratio", "channel", "setup_ok",
        "spring_ok", "spring_count", "spring_low",
        "multi_day_spring_ok", "multi_day_spring_count", "multi_day_springs",
        "poc_price", "poc_dist_pct", "poc_tag",
    )
    entry_keys = (
        "entry_kind", "vol_expand_mult", "expand_basis", "vol_ratio_5_20", "break_line",
        "body_pct", "upper_shadow_ratio", "expand_ok", "shrink_ok",
        "pattern_ok", "body_ok", "shadow_ok", "resistance",
        "near_lower_ok", "spring_today", "distribution_trap",
        "lps_breakout_date", "lps_price", "pullback_ok", "hold_ok", "turn_ok",
        "probe_price", "breakout_price",
    )
    row: Dict[str, Any] = {
        "code": _norm_code(code),
        "name": name,
        "trade_date": td,
        "signal_date": td,
        "date": td,
        "signal_type": signal_type,
        "setup_ok": bool(entry.get("setup_ok")),
        "entry_signal": bool(entry.get("entry_signal")),
        "entry_kind": entry.get("entry_kind"),
        "close": entry.get("channel", {}).get("close"),
        "channel_lower": entry.get("channel", {}).get("lower"),
        "channel_upper": entry.get("channel", {}).get("upper"),
        "squeeze_days": entry.get("channel", {}).get("squeeze_days"),
        "squeeze_pct": entry.get("channel", {}).get("squeeze_pct"),
        "hh20": entry.get("channel", {}).get("hh20"),
        "resistance": entry.get("channel", {}).get("resistance") or entry.get("resistance"),
        "touch_count": entry.get("touch_count"),
        "touch_episodes": entry.get("touch_episodes") or [],
        "entry_low": entry.get("entry_low"),
        "vol_expand_mult": entry.get("vol_expand_mult"),
        "vol_ratio_5_20": entry.get("vol_ratio_5_20"),
        "up_down_vol_ratio": entry.get("up_down_vol_ratio"),
        "multi_day_spring_ok": bool(entry.get("multi_day_spring_ok")),
        "poc_price": entry.get("poc_price"),
        "poc_dist_pct": entry.get("poc_dist_pct"),
        "poc_tag": entry.get("poc_tag"),
        "score_detail": score_detail,
        "detail": {
            "setup": {k: entry.get(k) for k in setup_keys if entry.get(k) is not None},
            "entry": {k: entry.get(k) for k in entry_keys if entry.get(k) is not None},
            "score": score_detail,
        },
    }
    row["score"] = float(score_detail.get("total") or 0.0)
    row["buy_signal"] = signal_type in BUY_SIGNAL_TYPES
    pos = cfg.get("position") or {}
    if signal_type == CSB_PROBE:
        row["suggested_position"] = pos.get("probe_pct")
    elif signal_type == CSB_BREAKOUT:
        row["suggested_position"] = pos.get("breakout_add_pct")
    elif signal_type == CSB_LPS:
        row["suggested_position"] = pos.get("lps_add_pct")
    return row


class CSBStrategyEngine:
    def __init__(self, loader: Optional[CSBDataLoader] = None, config: Optional[Dict[str, Any]] = None):
        self.loader = loader or CSBDataLoader()
        self.config_manager = CSBConfigManager()
        self.config = config or self.config_manager.get_default_config()

    def _load_hist_map(
        self,
        stock_rows: List[Tuple[str, str]],
        start_s: str,
        end_s: str,
        *,
        chunk_size: Optional[int] = None,
    ) -> Optional[Dict[str, List[Dict[str, Any]]]]:
        codes = [str(c) for c, _n in stock_rows]
        try:
            return self.loader.load_bars_batch(
                codes,
                start_date=start_s,
                end_date=end_s,
                chunk_size=chunk_size,
            )
        except Exception as e:
            try:
                if getattr(self.loader, "_db", None) is not None:
                    self.loader._db.rollback()
            except Exception:
                pass
            logger.warning("CSB 批量拉行情失败，回退逐股: %s", e)
            return None

    def evaluate_code(
        self,
        code: str,
        *,
        name: str = "",
        date: Optional[str] = None,
        config: Optional[Dict[str, Any]] = None,
        bars: Optional[List[Dict[str, Any]]] = None,
    ) -> Optional[Dict[str, Any]]:
        cfg = config or self.config
        scan = cfg.get("scan") or {}
        hist_n = int(scan.get("history_bars", 280))
        code_n = _norm_code(code)
        asof = str(date)[:10] if date else None
        if asof:
            asof = self.loader.resolve_effective_trade_date(asof)

        if bars is not None:
            bars_full = CSBDataLoader.truncate_bars_asof(list(bars), asof)
        else:
            bars_full = self.loader.load_bars(code_n, end_date=asof, limit=hist_n)
            bars_full = CSBDataLoader.truncate_bars_asof(bars_full, asof)

        if len(bars_full) < int(cfg.get("min_listing_bars") or 250):
            return None

        if not name:
            candidates = self.loader.list_a_share_candidates(stock_codes=[code_n])
            name = candidates[0][1] if candidates else ""

        return evaluate_one(
            bars_full,
            code=code_n,
            name=name,
            trade_date=asof or bars_full[-1]["date"],
            config=cfg,
        )

    def screen(
        self,
        stocks: List[Tuple[str, str]],
        *,
        as_of_end_date: Optional[str] = None,
        config: Optional[Dict[str, Any]] = None,
        require_entry: bool = False,
        require_setup: bool = False,
        max_results: Optional[int] = None,
        progress_cb: Optional[ProgressCb] = None,
        cancel_check: Optional[CancelCheck] = None,
    ) -> List[Dict[str, Any]]:
        """全市场/池扫描：分块批量拉 K + 线程池评点（对齐 URT）。"""
        cfg = config or self.config
        scan = cfg.get("scan") or {}
        if max_results is not None:
            max_n = int(max_results)
        else:
            raw_n = scan.get("max_results")
            try:
                max_n = int(raw_n) if raw_n is not None else 0
            except (TypeError, ValueError):
                max_n = 0
        trade_date = self.loader.resolve_effective_trade_date(as_of_end_date)
        min_score = float(cfg.get("min_score") or 0)
        cal_days = history_calendar_days_for_fetch(cfg)
        start_s, end_s = CSBDataLoader.default_date_window(cal_days, trade_date)
        n_chunk = CSBDataLoader.resolve_hist_batch_chunk_size(
            start_date=start_s, end_date=end_s
        )
        workers = _screen_workers()
        total = len(stocks)
        results: List[Dict[str, Any]] = []

        logger.info(
            "CSB 全市场扫描 stocks=%s window=%s~%s batch_codes=%s workers=%s",
            total,
            start_s,
            end_s,
            n_chunk,
            workers,
        )
        progress_state: Dict[str, Any] = {"last": 0}

        for i in range(0, total, n_chunk):
            if cancel_check and cancel_check():
                break
            chunk = stocks[i : i + n_chunk]
            hist_map = self._load_hist_map(chunk, start_s, end_s, chunk_size=n_chunk)
            jobs: List[Tuple[str, str, List[Dict[str, Any]]]] = []
            for code, name in chunk:
                code_n = _norm_code(code)
                if hist_map is not None:
                    hist = list(hist_map.get(code_n) or hist_map.get(code) or [])
                else:
                    hist = self.loader.load_bars_range(
                        code_n, start_date=start_s, end_date=end_s
                    )
                jobs.append((code_n, str(name or ""), hist))

            def _run_job(item: Tuple[str, str, List[Dict[str, Any]]]) -> Optional[Dict[str, Any]]:
                code, name, hist = item
                try:
                    sub = CSBDataLoader.truncate_bars_asof(hist, trade_date)
                    row = _evaluate_one_with_series(
                        sub, code=code, name=name, trade_date=trade_date, cfg=cfg
                    )
                    return _filter_screen_row(
                        row,
                        require_entry=require_entry,
                        require_setup=require_setup,
                        min_score=min_score,
                    )
                except Exception as e:
                    logger.debug("CSB evaluate %s failed: %s", code, e)
                    return None

            if workers <= 1 or len(jobs) <= 1:
                chunk_rows = [_run_job(j) for j in jobs]
            else:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    chunk_rows = list(pool.map(_run_job, jobs))
            for row in chunk_rows:
                if row:
                    results.append(row)
            done = min(total, i + len(chunk))
            maybe_log_precompute_progress(
                logger, "CSB", done, total, state=progress_state
            )
            if progress_cb:
                progress_cb(done, total, f"扫描 {done}/{total}")

        results.sort(
            key=lambda r: (
                1 if r.get("signal_type") == CSB_BREAKOUT else 0,
                1 if r.get("signal_type") == CSB_LPS else 0,
                1 if r.get("signal_type") == CSB_PROBE else 0,
                1 if r.get("setup_ok") else 0,
                float(r.get("score") or 0),
            ),
            reverse=True,
        )
        if max_n > 0:
            return results[:max_n]
        return results

    def screen_entry_and_watch(
        self,
        stocks: List[Tuple[str, str]],
        *,
        as_of_end_date: Optional[str] = None,
        entry_config: Dict[str, Any],
        watch_config: Optional[Dict[str, Any]] = None,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """单遍全市场扫描，同时产出买入层与观察层候选（减少一次全市场 DB 拉取与通道计算）。"""
        trade_date = self.loader.resolve_effective_trade_date(as_of_end_date)
        entry_min_score = float(entry_config.get("min_score") or 0)
        watch_min_score = float((watch_config or {}).get("min_score") or 0)
        cal_days = max(
            history_calendar_days_for_fetch(entry_config),
            history_calendar_days_for_fetch(watch_config) if watch_config else 0,
        )
        start_s, end_s = CSBDataLoader.default_date_window(cal_days, trade_date)
        n_chunk = CSBDataLoader.resolve_hist_batch_chunk_size(
            start_date=start_s, end_date=end_s
        )
        workers = _screen_workers()
        total = len(stocks)
        entry_results: List[Dict[str, Any]] = []
        watch_results: List[Dict[str, Any]] = []
        progress_state: Dict[str, Any] = {"last": 0}

        logger.info(
            "CSB 单遍双层扫描 stocks=%s window=%s~%s batch_codes=%s workers=%s watch=%s",
            total,
            start_s,
            end_s,
            n_chunk,
            workers,
            bool(watch_config),
        )

        for i in range(0, total, n_chunk):
            chunk = stocks[i : i + n_chunk]
            hist_map = self._load_hist_map(chunk, start_s, end_s, chunk_size=n_chunk)
            jobs: List[Tuple[str, str, List[Dict[str, Any]]]] = []
            for code, name in chunk:
                code_n = _norm_code(code)
                if hist_map is not None:
                    hist = list(hist_map.get(code_n) or hist_map.get(code) or [])
                else:
                    hist = self.loader.load_bars_range(
                        code_n, start_date=start_s, end_date=end_s
                    )
                jobs.append((code_n, str(name or ""), hist))

            def _run_dual(
                item: Tuple[str, str, List[Dict[str, Any]]],
            ) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
                code, name, hist = item
                try:
                    sub = CSBDataLoader.truncate_bars_asof(hist, trade_date)
                    if not sub:
                        return None, None
                    e_raw = _evaluate_one_with_series(
                        sub, code=code, name=name, trade_date=trade_date, cfg=entry_config
                    )
                    e_row = _filter_screen_row(
                        e_raw,
                        require_entry=True,
                        require_setup=False,
                        min_score=entry_min_score,
                    )
                    w_row = None
                    if watch_config is not None:
                        w_raw = _evaluate_one_with_series(
                            sub, code=code, name=name, trade_date=trade_date, cfg=watch_config
                        )
                        w_row = _filter_screen_row(
                            w_raw,
                            require_entry=False,
                            require_setup=True,
                            min_score=watch_min_score,
                        )
                    return e_row, w_row
                except Exception as e:
                    logger.debug("CSB dual evaluate %s failed: %s", code, e)
                    return None, None

            if workers <= 1 or len(jobs) <= 1:
                pairs = [_run_dual(j) for j in jobs]
            else:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    pairs = list(pool.map(_run_dual, jobs))
            for e_row, w_row in pairs:
                if e_row:
                    entry_results.append(e_row)
                if w_row:
                    watch_results.append(w_row)
            done = min(total, i + len(chunk))
            maybe_log_precompute_progress(
                logger, "CSB", done, total, state=progress_state
            )

        sort_key = lambda r: (
            1 if r.get("signal_type") == CSB_BREAKOUT else 0,
            1 if r.get("signal_type") == CSB_LPS else 0,
            1 if r.get("signal_type") == CSB_PROBE else 0,
            1 if r.get("setup_ok") else 0,
            float(r.get("score") or 0),
        )
        entry_results.sort(key=sort_key, reverse=True)
        watch_results.sort(key=sort_key, reverse=True)
        return entry_results, watch_results

    def screen_universe_for_dates(
        self,
        stocks: List[Tuple[str, str]],
        dates: List[str],
        *,
        require_entry: bool = True,
        require_pass: Optional[bool] = None,
        progress_cb: Optional[ProgressCb] = None,
        cancel_check: Optional[CancelCheck] = None,
        chunk_size: Optional[int] = None,
        stock_offset: int = 0,
        chunk_hits_cb: Optional[Callable[[List[Dict[str, Any]], int, int], None]] = None,
    ) -> Tuple[Dict[str, List[Dict[str, Any]]], bool]:
        """一次拉齐 [最早日-回看, 最晚日] 行情，内存中按日评点（对齐 URT）。

        require_pass：历史别名，等同 require_entry。
        stock_offset：跳过已完成股票数（检查点续跑）。
        chunk_hits_cb(chunk_hits, done_stocks, total)：每批完成后回调（增量落库/检查点）。
        """
        if require_pass is not None:
            require_entry = bool(require_pass)

        date_list = [str(d)[:10] for d in dates if str(d).strip()]
        date_list = list(dict.fromkeys(date_list))
        hits_by_date: Dict[str, List[Dict[str, Any]]] = {d: [] for d in date_list}
        if not stocks or not date_list:
            return hits_by_date, True

        cfg = self.config
        cal_days = history_calendar_days_for_fetch(cfg)
        start_s, _ = CSBDataLoader.default_date_window(cal_days, min(date_list))
        end_s = max(date_list)
        n_chunk = CSBDataLoader.resolve_hist_batch_chunk_size(
            start_date=start_s, end_date=end_s, chunk_size=chunk_size
        )
        workers = _screen_workers()
        total = len(stocks)
        try:
            offset = max(0, min(total, int(stock_offset or 0)))
        except (TypeError, ValueError):
            offset = 0
        done_stocks = offset

        logger.info(
            "CSB 区间扫描 stocks=%s offset=%s days=%s window=%s~%s batch_codes=%s workers=%s",
            total,
            offset,
            len(date_list),
            start_s,
            end_s,
            n_chunk,
            workers,
        )
        progress_state: Dict[str, Any] = {"last": done_stocks}
        if progress_cb:
            progress_cb(
                done_stocks,
                total,
                f"区间一次扫描 {done_stocks}/{total} 只（{len(date_list)} 个交易日）",
            )

        for i in range(offset, total, n_chunk):
            if cancel_check and cancel_check():
                logger.info("CSB 区间扫描已取消 stocks_done=%s/%s", done_stocks, total)
                return hits_by_date, False
            chunk = stocks[i : i + n_chunk]
            t_fetch0 = time.perf_counter()
            hist_map = self._load_hist_map(chunk, start_s, end_s, chunk_size=n_chunk)
            jobs: List[Tuple[str, str, List[Dict[str, Any]]]] = []
            for code, name in chunk:
                code_n = _norm_code(code)
                if hist_map is not None:
                    hist = list(hist_map.get(code_n) or hist_map.get(code) or [])
                else:
                    try:
                        hist = self.loader.load_bars_range(
                            code_n, start_date=start_s, end_date=end_s
                        )
                    except Exception as e:
                        logger.debug("CSB range fetch skip %s: %s", code_n, e)
                        hist = []
                jobs.append((code_n, str(name or ""), hist))
            fetch_ms = (time.perf_counter() - t_fetch0) * 1000.0

            def _run_job(item: Tuple[str, str, List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
                code, name, hist = item
                return _hits_for_stock_dates(
                    code, name, hist, date_list, cfg, require_entry=require_entry
                )

            t_eval0 = time.perf_counter()
            if workers <= 1 or len(jobs) <= 1:
                chunk_hits = [_run_job(j) for j in jobs]
            else:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    chunk_hits = list(pool.map(_run_job, jobs))
            eval_ms = (time.perf_counter() - t_eval0) * 1000.0
            flat_hits: List[Dict[str, Any]] = []
            for hits in chunk_hits:
                for h in hits:
                    d = str(h.get("signal_date") or "")[:10]
                    if d in hits_by_date:
                        hits_by_date[d].append(h)
                    flat_hits.append(h)
            done_stocks = min(total, i + len(chunk))
            maybe_log_precompute_progress(
                logger,
                "CSB",
                done_stocks,
                total,
                state=progress_state,
                extra=(
                    f"（区间 {len(date_list)} 日 fetch_ms={fetch_ms:.0f} "
                    f"eval_ms={eval_ms:.0f} hits={len(flat_hits)}）"
                ),
            )
            if chunk_hits_cb:
                try:
                    chunk_hits_cb(flat_hits, done_stocks, total)
                except Exception as e:
                    logger.debug("CSB chunk_hits_cb failed: %s", e)
            if progress_cb:
                progress_cb(
                    done_stocks,
                    total,
                    f"区间一次扫描 {done_stocks}/{total} 只（{len(date_list)} 个交易日）",
                )

        for d in date_list:
            hits_by_date[d].sort(key=lambda x: float(x.get("score") or 0), reverse=True)
        return hits_by_date, True
