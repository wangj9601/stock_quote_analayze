"""SBBR 策略引擎：单票评估 + 全市场扫描。"""

from __future__ import annotations

import gc
import logging
import os
from typing import Any, Dict, List, Optional

from backend_core.strategies.gms.structure_levels import (
    compute_structure_levels,
    empty_structure,
    kde_bars_limit,
)
from backend_core.strategies.precompute_progress import maybe_log_precompute_progress

from .bottom_detector import detect_bottom
from .config import SBBRConfigManager
from .data_loader import SBBRDataLoader, _norm_code
from .defense_exit import calc_defense_band, check_defense_breach, evaluate_exit_factors
from .entry_detector import detect_entry
from .position_advisor import advise_position
from .size_filter import evaluate_size
from .support_confirm import evaluate_support_confirm

logger = logging.getLogger(__name__)


def _find_entry_idx(bars: List[Dict[str, Any]], entry_date: Optional[str]) -> Optional[int]:
    if not entry_date or not bars:
        return None
    ed = str(entry_date)[:10]
    for i, b in enumerate(bars):
        if str(b.get("date") or "")[:10] == ed:
            return i
    # 找不到精确日：取首个 >= entry_date 的 bar
    for i, b in enumerate(bars):
        if str(b.get("date") or "")[:10] >= ed:
            return i
    return None


_SBBR_BATCH_TARGET_ROWS = 12_000


def sbbr_bars_batch_size(scan: Optional[Dict[str, Any]], bars_per_code: int) -> int:
    """每批股票数。

    ``SBBR_BARS_BATCH_SIZE`` 优先。否则不超过 ``scan.batch_size``，
    并按每只 K 线根数把单批压在约 1.2 万行，避免 800 根窗口按 200 只一次装入。
    """
    raw = (os.getenv("SBBR_BARS_BATCH_SIZE") or "").strip()
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            logger.warning("SBBR_BARS_BATCH_SIZE=%s 无效，改用配置", raw)
    try:
        configured = int((scan or {}).get("batch_size") or 200)
    except (TypeError, ValueError):
        configured = 200
    configured = max(1, configured)
    per = max(int(bars_per_code or 1), 1)
    by_rows = max(1, _SBBR_BATCH_TARGET_ROWS // per)
    return max(1, min(configured, by_rows))


def _bars_for_strategy(bars: List[Dict[str, Any]], history_bars: int) -> List[Dict[str, Any]]:
    """筑底/入场仍用较短窗口，避免过长历史改变横盘振幅语义。"""
    n = max(int(history_bars or 120), 30)
    if len(bars) <= n:
        return bars
    return bars[-n:]


def build_sbbr_insufficient_row(
    code: str,
    *,
    name: str = "",
    trade_date: Optional[str] = None,
    bar_count: int = 0,
    close: Optional[float] = None,
    reason: str = "insufficient_bars",
) -> Dict[str, Any]:
    """个股模式占位行：行情不足或无法完整计算时仍返回可展示字段。"""
    code_n = _norm_code(code)
    date_s = (str(trade_date)[:10] if trade_date else None) or None
    detail = {
        "calc_ok": False,
        "calc_reason": reason,
        "bar_count": int(bar_count or 0),
        "asof_date": date_s,
    }
    return {
        "code": code_n,
        "symbol": code_n,
        "name": name or "",
        "date": date_s,
        "market_type": "CN",
        "close": close,
        "total_mv": None,
        "circ_mv": None,
        "circ_shares_yi": None,
        "size_ok": False,
        "size_reason": reason,
        "bottom_mode": None,
        "bottom_matched": False,
        "entry_signal": False,
        "entry_low": None,
        "defense_low": None,
        "defense_high": None,
        "defense_buffer_pct": None,
        "ma20": None,
        "volume_ratio": None,
        "box_support": None,
        "box_resistance": None,
        "window_high": None,
        "window_low": None,
        "box_frozen": None,
        "box_lock_date": None,
        "nearest_support": None,
        "nearest_resistance": None,
        "kde_ok": False,
        "kde_reason": reason,
        "kde_lookback_used": None,
        "position_advice": {},
        "exit_flags": {},
        "calc_ok": False,
        "calc_reason": reason,
        "detail": detail,
    }


class SBBRStrategyEngine:
    def __init__(self, db_session=None, config: Optional[Dict] = None):
        self.loader = SBBRDataLoader(db_session)
        self.config_manager = SBBRConfigManager()
        self.config = config or self.config_manager.get_config()

    def evaluate_code(
        self,
        code: str,
        *,
        date: Optional[str] = None,
        config: Optional[Dict] = None,
        share_info: Optional[Dict] = None,
        market_returns: Optional[List[float]] = None,
        bars: Optional[List[Dict[str, Any]]] = None,
    ) -> Optional[Dict[str, Any]]:
        cfg = config or self.config
        scan_cfg = cfg.get("scan") or {}
        code_n = _norm_code(code)
        hist_n = int(scan_cfg.get("history_bars", 120))
        load_n = max(hist_n, kde_bars_limit(cfg))
        # date 由调用方（screen/API）对齐为有效交易日；此处仅按 asof 截断 K 线
        asof = (str(date)[:10] if date else None)
        if bars is not None:
            bars_full = SBBRDataLoader.truncate_bars_asof(list(bars), asof)
        else:
            bars_full = self.loader.load_bars(code_n, end_date=asof, limit=load_n)
            bars_full = SBBRDataLoader.truncate_bars_asof(bars_full, asof)
        if len(bars_full) < 30:
            return None
        bars_win = _bars_for_strategy(bars_full, hist_n)

        close = bars_win[-1]["close"]
        info = share_info or self.loader.load_share_map([code_n], as_of_date=asof).get(code_n) or {}
        size = evaluate_size(
            total_shares=info.get("total_shares"),
            free_float_shares=info.get("free_float_shares"),
            close=close,
            config=cfg,
            total_mv_yi=info.get("total_mv_yi"),
            circ_mv_yi=info.get("circ_mv_yi"),
        )

        mrets = market_returns
        if mrets is None:
            mrets = self.loader.load_market_returns(end_date=asof or bars_win[-1]["date"])

        bottom = detect_bottom(bars_win, mrets, cfg)
        entry = detect_entry(
            bars_win,
            mrets,
            bottom_matched=bool(bottom.get("matched")),
            config=cfg,
            bottom_mode=bottom.get("mode") or bottom.get("bottom_mode"),
        )

        defense = None
        if entry.get("entry_signal") and entry.get("entry_low"):
            defense = calc_defense_band(float(entry["entry_low"]), cfg)

        # 选股日仅试探建议，不因筑底命中误触发加仓
        pos = advise_position(
            current_stage=None,
            allocated_pct=0,
            open_positions=0,
            total_capital=None,
            has_new_support=False,
            config=cfg,
        )

        bars_desc = list(reversed(bars_full))
        structure = compute_structure_levels(bars_desc, cfg, price=close) or empty_structure()
        box_support = bottom.get("support")
        box_resistance = bottom.get("resistance")
        bottom_detail = dict(bottom.get("detail") or {})
        if bottom.get("window_high") is not None:
            bottom_detail.setdefault("window_high", bottom.get("window_high"))
        if bottom.get("window_low") is not None:
            bottom_detail.setdefault("window_low", bottom.get("window_low"))

        trade_date = asof or bars_win[-1]["date"]
        detail = {
            "bottom": bottom_detail,
            "entry": {
                k: entry.get(k)
                for k in (
                    "reason",
                    "cross_up",
                    "shrink_ok",
                    "expand_ok",
                    "market_ok",
                    "market_cum_ret",
                    "market_required",
                    "volume_ratio",
                )
            },
            "support": box_support,
            "resistance": box_resistance,
            "window_high": bottom.get("window_high") or bottom_detail.get("window_high"),
            "window_low": bottom.get("window_low") or bottom_detail.get("window_low"),
            "box_frozen": bottom_detail.get("box_frozen"),
            "box_lock_date": bottom_detail.get("box_lock_date"),
            "circ_shares_yi": size.get("circ_shares_yi"),
            "structure": {
                "nearest_support": structure.get("nearest_support"),
                "nearest_resistance": structure.get("nearest_resistance"),
                "kde_ok": structure.get("kde_ok"),
                "kde_reason": structure.get("kde_reason"),
                "kde_lookback_used": structure.get("kde_lookback_used"),
            },
            "asof_date": trade_date,
            "bar_end_date": bars_win[-1]["date"],
        }
        return {
            "code": code_n,
            "symbol": code_n,
            "name": info.get("name"),
            "date": trade_date,
            "market_type": "CN",
            "close": close,
            "total_mv": size.get("total_mv"),
            "circ_mv": size.get("circ_mv"),
            "circ_shares_yi": size.get("circ_shares_yi"),
            "size_ok": size.get("size_ok"),
            "size_reason": size.get("size_reason"),
            "bottom_mode": bottom.get("mode"),
            "bottom_matched": bool(bottom.get("matched")),
            "entry_signal": bool(entry.get("entry_signal")),
            "entry_low": entry.get("entry_low"),
            "defense_low": (defense or {}).get("defense_low"),
            "defense_high": (defense or {}).get("defense_high"),
            "defense_buffer_pct": (defense or {}).get("buffer_pct"),
            "ma20": entry.get("ma20"),
            "volume_ratio": entry.get("volume_ratio"),
            "box_support": box_support,
            "box_resistance": box_resistance,
            "window_high": detail.get("window_high"),
            "window_low": detail.get("window_low"),
            "box_frozen": detail.get("box_frozen"),
            "box_lock_date": detail.get("box_lock_date"),
            "nearest_support": structure.get("nearest_support"),
            "nearest_resistance": structure.get("nearest_resistance"),
            "kde_ok": structure.get("kde_ok"),
            "kde_reason": structure.get("kde_reason"),
            "kde_lookback_used": structure.get("kde_lookback_used"),
            "position_advice": pos,
            "exit_flags": {},
            "calc_ok": True,
            "calc_reason": None,
            "detail": detail,
        }

    @staticmethod
    def _calendar_days_span(start_s: str, end_s: str) -> int:
        from datetime import datetime as _dt

        a = _dt.strptime(start_s[:10], "%Y-%m-%d").date()
        b = _dt.strptime(end_s[:10], "%Y-%m-%d").date()
        return abs((b - a).days)

    def evaluate_history(
        self,
        code: str,
        *,
        start_date: str,
        end_date: str,
        config: Optional[Dict] = None,
        entry_only: bool = False,
        require_bottom: bool = False,
        require_size: bool = False,
        max_calendar_days: int = 180,
        max_trade_days: int = 120,
    ) -> Dict[str, Any]:
        """
        单股按交易日序列做 asof 回溯（仅用 ≤ 当日 K 线）。

        一次拉齐窗口内行情与大盘收益，按日截断计算，控制跨度上限以保护性能。
        """
        cfg = config or self.config
        scan_cfg = cfg.get("scan") or {}
        code_n = _norm_code(code)
        start_s = str(start_date)[:10]
        end_s = str(end_date)[:10]
        if start_s > end_s:
            raise ValueError("开始日期不能晚于结束日期")
        span = self._calendar_days_span(start_s, end_s)
        if span > int(max_calendar_days):
            raise ValueError(f"日期跨度不得超过 {int(max_calendar_days)} 个自然日（当前 {span}）")

        hist_n = int(scan_cfg.get("history_bars", 120))
        load_n = max(hist_n, kde_bars_limit(cfg)) + int(max_trade_days) + 5
        end_eff = self.loader.resolve_effective_trade_date(end_s)
        bars_all = self.loader.load_bars(code_n, end_date=end_eff, limit=load_n)
        bars_all = SBBRDataLoader.truncate_bars_asof(bars_all, end_eff)
        trade_dates = [b["date"] for b in bars_all if start_s <= b["date"] <= end_eff]
        if len(trade_dates) > int(max_trade_days):
            trade_dates = trade_dates[-int(max_trade_days) :]

        # 大盘收益：上证指数 index_historical_quotes，带日期按 asof 切片，避免按日重复查库
        mkt_lookback = max(80, int(((cfg.get("entry") or {}).get("market_lookback_days") or 5)) + 20)
        idx_bars = self.loader.load_index_bars(
            "000001.SH",
            end_date=end_eff,
            limit=load_n + mkt_lookback,
        )
        idx_bars = SBBRDataLoader.truncate_bars_asof(idx_bars, end_eff)
        dated_mrets: List[tuple] = []
        for i in range(1, len(idx_bars)):
            p0 = float(idx_bars[i - 1].get("close") or 0)
            p1 = float(idx_bars[i].get("close") or 0)
            ret = (p1 - p0) / p0 if p0 > 0 else 0.0
            dated_mrets.append((idx_bars[i]["date"], ret))

        share_info = self.loader.load_share_map([code_n], as_of_date=end_eff).get(code_n) or {}

        rows: List[Dict[str, Any]] = []
        for d in trade_dates:
            mrets = [r for dd, r in dated_mrets if dd <= d][-mkt_lookback:]
            row = self.evaluate_code(
                code_n,
                date=d,
                config=cfg,
                share_info=share_info,
                market_returns=mrets,
                bars=bars_all,
            )
            if not row:
                continue
            # 结果日期以实际 bar 末日为准（与选股 asof 对齐一致）
            row["date"] = d
            if row.get("detail") and isinstance(row["detail"], dict):
                row["detail"] = dict(row["detail"])
                row["detail"]["asof_date"] = d
            if require_size and not row.get("size_ok"):
                continue
            if require_bottom and not row.get("bottom_matched"):
                continue
            if entry_only and not row.get("entry_signal"):
                continue
            rows.append(row)

        rows.sort(key=lambda r: r.get("date") or "", reverse=True)
        return {
            "code": code_n,
            "start_date": start_s,
            "end_date": end_s,
            "end_date_effective": end_eff,
            "trade_days": len(trade_dates),
            "calendar_span_days": span,
            "data": rows,
            "total": len(rows),
            "source": "live",
            "source_label": "实时回溯",
        }

    def evaluate_position(
        self,
        code: str,
        *,
        entry_price: float,
        entry_date: Optional[str],
        defense_anchor_low: Optional[float],
        defense_buffer_pct: Optional[float],
        stage: Optional[str],
        allocated_pct: float,
        open_positions: int,
        date: Optional[str] = None,
        config: Optional[Dict] = None,
    ) -> Dict[str, Any]:
        cfg = config or self.config
        scan_cfg = cfg.get("scan") or {}
        hist_n = int(scan_cfg.get("history_bars", 120))
        load_n = max(hist_n, kde_bars_limit(cfg))
        code_n = _norm_code(code)
        asof = (str(date)[:10] if date else None)
        if asof:
            asof = self.loader.resolve_effective_trade_date(asof)
        bars_full = self.loader.load_bars(code_n, end_date=asof, limit=load_n)
        bars_full = SBBRDataLoader.truncate_bars_asof(bars_full, asof)
        if not bars_full:
            return {"ok": False, "reason": "no_bars"}
        bars = _bars_for_strategy(bars_full, hist_n)

        info = self.loader.load_share_map([code_n], as_of_date=asof or bars_full[-1]["date"]).get(code_n) or {}
        free_float = info.get("free_float_shares")

        if defense_anchor_low:
            band = calc_defense_band(float(defense_anchor_low), cfg)
            if defense_buffer_pct is not None:
                buf = float(defense_buffer_pct)
                band = {
                    "defense_low": float(defense_anchor_low) * (1.0 - buf),
                    "defense_high": float(defense_anchor_low),
                    "buffer_pct": buf,
                }
        else:
            band = {"defense_low": 0.0, "defense_high": 0.0, "buffer_pct": 0.03}

        breach = check_defense_breach(bars_full, float(band["defense_low"]))
        entry_idx = _find_entry_idx(bars_full, entry_date)
        exit_info = evaluate_exit_factors(
            bars_full,
            entry_price=float(entry_price),
            entry_idx=entry_idx,
            free_float_shares=free_float,
            config=cfg,
        )

        mrets = self.loader.load_market_returns(end_date=asof or bars_full[-1]["date"])
        bottom = detect_bottom(bars, mrets, cfg)
        box_support = bottom.get("support")
        box_resistance = bottom.get("resistance")

        close = float(bars_full[-1]["close"])
        bars_desc = list(reversed(bars_full))
        structure = compute_structure_levels(bars_desc, cfg, price=close) or empty_structure()

        support_confirm = evaluate_support_confirm(
            close=close,
            defense_low=float(band["defense_low"]),
            defense_breached=bool(breach.get("breached")),
            nearest_support=structure.get("nearest_support"),
            kde_ok=bool(structure.get("kde_ok")),
            box_resistance=box_resistance,
            bars=bars_full,
            config=cfg,
        )

        pos = advise_position(
            current_stage=stage,
            allocated_pct=allocated_pct,
            open_positions=open_positions,
            total_capital=None,
            has_new_support=bool(support_confirm.get("confirmed")),
            config=cfg,
        )
        return {
            "ok": True,
            "code": code_n,
            "date": asof or bars_full[-1]["date"],
            "close": close,
            "defense": band,
            "defense_breach": breach,
            "exit_flags": exit_info,
            "position_advice": pos,
            "box_support": box_support,
            "box_resistance": box_resistance,
            "nearest_support": structure.get("nearest_support"),
            "nearest_resistance": structure.get("nearest_resistance"),
            "kde_ok": structure.get("kde_ok"),
            "kde_reason": structure.get("kde_reason"),
            "kde_lookback_used": structure.get("kde_lookback_used"),
            "support_confirm": support_confirm,
        }

    def screen(
        self,
        codes: Optional[List[str]] = None,
        *,
        date: Optional[str] = None,
        resolved_asof: Optional[str] = None,
        config: Optional[Dict] = None,
        require_entry: bool = False,
        require_size: bool = True,
        require_bottom: bool = False,
        max_results: Optional[int] = None,
        always_return: bool = False,
    ) -> List[Dict[str, Any]]:
        cfg = config or self.config
        scan_cfg = cfg.get("scan") or {}
        max_n = max_results if max_results is not None else int(scan_cfg.get("max_results", 200))

        # 个股补算已有基准日时跳过 historical_quotes 全表 MAX(date)（生产可达分钟级）。
        raw_asof = str(resolved_asof or "").strip()[:10]
        locked = (
            raw_asof
            if len(raw_asof) == 10 and raw_asof[4] == "-" and raw_asof[7] == "-"
            else ""
        )
        if locked:
            trade_date = locked
        else:
            requested = (str(date)[:10] if date else None)
            trade_date = self.loader.resolve_effective_trade_date(requested)
        market_returns = self.loader.load_market_returns(end_date=trade_date)

        if codes:
            universe_infos = self.loader.load_share_map(codes, as_of_date=trade_date)
            code_list = [_norm_code(c) for c in codes]
        else:
            universe = self.loader.build_size_universe(cfg, trade_date=trade_date)
            universe_infos = {u["code"]: u for u in universe}
            code_list = list(universe_infos.keys())

        results: List[Dict[str, Any]] = []
        total = len(code_list)
        progress_state: Dict[str, Any] = {"last": 0}
        hist_n = int(scan_cfg.get("history_bars", 120))
        load_n = max(hist_n, kde_bars_limit(cfg))
        batch_size = sbbr_bars_batch_size(scan_cfg, load_n)
        batch_load = getattr(self.loader, "load_bars_batch", None)
        use_batch = callable(batch_load)
        if total:
            logger.info(
                "SBBR 开始分批扫描 codes=%s batch=%s bars=%s",
                total,
                batch_size,
                load_n,
            )
        done = 0
        for start in range(0, total, batch_size):
            batch = code_list[start : start + batch_size]
            before = len(results)
            bars_by: Optional[Dict[str, List[Dict[str, Any]]]] = None
            if use_batch:
                try:
                    bars_by = batch_load(batch, end_date=trade_date, limit=load_n) or {}
                except Exception as e:
                    logger.warning("SBBR 批量拉行情失败，本批改逐票: %s", e)
                    bars_by = None
            for code in batch:
                done += 1
                try:
                    info = universe_infos.get(_norm_code(code)) or {}
                    bars = None
                    bar_count = 0
                    close_hint = None
                    if bars_by is not None:
                        code_n = _norm_code(code)
                        bars = bars_by.get(code_n)
                        if bars is None:
                            bars = []
                    if bars is not None:
                        bars_asof = SBBRDataLoader.truncate_bars_asof(list(bars), trade_date)
                        bar_count = len(bars_asof)
                        if bars_asof:
                            close_hint = bars_asof[-1].get("close")
                    row = self.evaluate_code(
                        code,
                        date=trade_date,
                        config=cfg,
                        share_info=info,
                        market_returns=market_returns,
                        bars=bars,
                    )
                    if not row:
                        if always_return:
                            results.append(
                                build_sbbr_insufficient_row(
                                    code,
                                    name=str(info.get("name") or ""),
                                    trade_date=trade_date,
                                    bar_count=bar_count,
                                    close=close_hint,
                                    reason="insufficient_bars",
                                )
                            )
                        continue
                    if require_size and not row.get("size_ok"):
                        continue
                    if require_bottom and not row.get("bottom_matched"):
                        continue
                    if require_entry and not row.get("entry_signal"):
                        continue
                    results.append(row)
                except Exception as e:
                    logger.debug("SBBR evaluate %s failed: %s", code, e)
                    if always_return:
                        info = universe_infos.get(_norm_code(code)) or {}
                        results.append(
                            build_sbbr_insufficient_row(
                                code,
                                name=str(info.get("name") or ""),
                                trade_date=trade_date,
                                reason="evaluate_failed",
                            )
                        )
                    continue
                finally:
                    maybe_log_precompute_progress(
                        logger, "SBBR", done, total, state=progress_state
                    )
            logger.info(
                "SBBR 预计算进度 %s/%s batch=%s hits=%s",
                done,
                total,
                len(batch),
                len(results) - before,
            )
            del bars_by
            gc.collect()

        # 优先入场信号，其次筑底
        results.sort(
            key=lambda r: (
                1 if r.get("entry_signal") else 0,
                1 if r.get("bottom_matched") else 0,
                -(r.get("volume_ratio") or 0),
            ),
            reverse=True,
        )
        return results[:max_n]
