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
from .defense_exit import (
    calc_defense_band,
    calc_effective_defense_band,
    check_defense_breach,
    evaluate_exit_factors,
)
from .entry_detector import detect_entry
from .position_advisor import advise_position
from .size_filter import evaluate_size
from .support_confirm import evaluate_support_confirm

logger = logging.getLogger(__name__)


def _calc_avg_amount_20d_wan(bars: List[Dict[str, Any]], days: int = 20) -> Optional[float]:
    """计算近 N 日日均成交额（万元）。全缺失或全为 0 时返回 None（不误杀）。"""
    if not bars:
        return None
    tail = bars[-days:]
    amts: List[float] = []
    for b in tail:
        raw = b.get("amount")
        if raw is None:
            continue
        try:
            v = float(raw)
        except (TypeError, ValueError):
            continue
        if v > 0:
            amts.append(v)
    if not amts:
        return None
    return (sum(amts) / float(len(amts))) / 1e4


def compute_sbbr_score(
    *,
    close: float,
    size: Dict[str, Any],
    bottom: Dict[str, Any],
    entry: Dict[str, Any],
    defense: Optional[Dict[str, Any]],
    structure: Dict[str, Any],
) -> Dict[str, Any]:
    """计算 SBBR 连续质量评分（0~100），用于候选中优中选优。"""
    # 1. 筑底质量（0~35）
    bottom_score = 0.0
    if bottom.get("matched"):
        bottom_score += 12.0
        b_det = bottom.get("detail") or {}
        rng = bottom.get("range_pct")
        if rng is not None:
            # 振幅越紧致（如 0.15~0.25）得分越高
            tightness = max(0.0, min(1.0, (0.38 - float(rng)) / 0.25))
            bottom_score += 10.0 * tightness
        elif bottom.get("mode") == "panic_accumulation":
            bottom_score += 6.0
        up_v = float(b_det.get("up_vol_avg") or 0.0)
        dn_v = float(b_det.get("down_vol_avg") or 0.0)
        if up_v > 0 and dn_v > 0:
            vr = up_v / dn_v
            bottom_score += 8.0 * max(0.0, min(1.0, (vr - 1.0) / 0.6))
        touches = int(bottom.get("touches") or 0)
        if 2 <= touches <= 4:
            bottom_score += 5.0
        elif touches > 4:
            bottom_score += 3.0

    # 2. 入场质量（0~35）
    entry_score = 0.0
    if entry.get("entry_signal"):
        entry_score += 18.0
    if entry.get("cross_up"):
        entry_score += 4.0
    if entry.get("shrink_ok"):
        entry_score += 5.0
    if entry.get("expand_ok"):
        vr = float(entry.get("volume_ratio") or 0.0)
        # 1.2~2.0 倍温和放量得分最高
        if 1.15 <= vr <= 2.1:
            entry_score += 5.0
        else:
            entry_score += 3.0
    if entry.get("candle_ok"):
        entry_score += 3.0

    # 3. 盈亏比/上方空间（0~20）
    rr_score = 0.0
    res_candidates = [
        x
        for x in (bottom.get("resistance"), structure.get("nearest_resistance"))
        if x is not None and float(x) > close
    ]
    resist = min(float(x) for x in res_candidates) if res_candidates else None
    def_low = (defense or {}).get("defense_low") or bottom.get("support")
    if close > 0 and def_low and float(def_low) > 0 and float(def_low) < close:
        risk = max((close - float(def_low)) / close, 0.02)
        if resist is not None:
            reward = (resist - close) / close
            rr = reward / risk
            rr_score = 20.0 * max(0.0, min(1.0, rr / 3.0))
        else:
            # 无明确上方压制（已突破或上方空间开阔）给中等偏上分
            rr_score = 14.0
    elif bottom.get("matched"):
        rr_score = 8.0

    # 4. 市值契合度（0~10）：做小黄金区间 30~150 亿得分最高
    mv_score = 0.0
    tmv = size.get("total_mv")
    if size.get("size_ok") and tmv is not None:
        mv = float(tmv)
        if 30.0 <= mv <= 150.0:
            mv_score = 10.0
        elif 20.0 <= mv < 30.0 or 150.0 < mv <= 220.0:
            mv_score = 7.0
        else:
            mv_score = 4.0

    total = round(min(100.0, bottom_score + entry_score + rr_score + mv_score), 1)
    return {
        "total": total,
        "bottom": round(bottom_score, 1),
        "entry": round(entry_score, 1),
        "risk_reward": round(rr_score, 1),
        "size_fit": round(mv_score, 1),
    }


def _resolve_share_info_asof(
    base_info: Dict[str, Any],
    share_history: List[Dict[str, Any]],
    asof_date: str,
) -> Dict[str, Any]:
    """按历史日期 d 匹配 <= d 的最新市值记录，避免把期末未来 total_mv_yi 复用到历史日。"""
    d = str(asof_date)[:10]
    info = dict(base_info or {})
    matched: Optional[Dict[str, Any]] = None
    for rec in share_history or []:
        qd = str(rec.get("quote_date") or "")[:10]
        if qd and qd <= d:
            matched = rec
        elif qd > d:
            break
    if matched is not None:
        info["total_mv_yi"] = matched.get("total_mv_yi")
        info["circ_mv_yi"] = matched.get("circ_mv_yi")
        if matched.get("total_shares"):
            info["total_shares"] = matched["total_shares"]
        if matched.get("free_float_shares"):
            info["free_float_shares"] = matched["free_float_shares"]
        info["mv_trade_date"] = matched.get("quote_date")
        info["shares_source"] = "realtime_asof"
        return info

    # 没有 <= d 的实时市值快照：若 base_info 带有晚于 d 的期末市值，剥离未来市值，
    # 改由 evaluate_size 用股本 * 当日收盘价计算（或因缺市值判定）
    mv_d = str(info.get("mv_trade_date") or "")[:10]
    if mv_d and mv_d > d:
        info["total_mv_yi"] = None
        info["circ_mv_yi"] = None
        info["mv_trade_date"] = None
        info["shares_source"] = "fallback_shares_x_close"
    return info


def _load_market_returns_any(loader: Any, *, end_date: Optional[str]) -> Any:
    """优先拉取按日映射的大盘收益，兼容仅实现 load_market_returns 的 mock loader。"""
    map_fn = getattr(loader, "load_market_returns_map", None)
    if callable(map_fn):
        return map_fn(end_date=end_date)
    return loader.load_market_returns(end_date=end_date)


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


def _sbbr_fast_screen_enabled() -> bool:
    return (os.getenv("SBBR_FAST_SCREEN") or "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )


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
        "sbbr_score": None,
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
        skip_kde_if_no_entry: bool = False,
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
        avg_amt_20d_wan = _calc_avg_amount_20d_wan(bars_win, days=20)
        size = evaluate_size(
            total_shares=info.get("total_shares"),
            free_float_shares=info.get("free_float_shares"),
            close=close,
            config=cfg,
            total_mv_yi=info.get("total_mv_yi"),
            circ_mv_yi=info.get("circ_mv_yi"),
            name=info.get("name"),
            avg_amount_20d_wan=avg_amt_20d_wan,
        )

        mrets = market_returns
        if mrets is None:
            mrets = _load_market_returns_any(self.loader, end_date=asof or bars_win[-1]["date"])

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
            defense = calc_defense_band(float(entry["entry_low"]), cfg, bars=bars_win)

        # 选股日仅试探建议，不因筑底命中误触发加仓
        pos = advise_position(
            current_stage=None,
            allocated_pct=0,
            open_positions=0,
            total_capital=None,
            has_new_support=False,
            config=cfg,
        )

        if skip_kde_if_no_entry and not entry.get("entry_signal"):
            structure = empty_structure()
        else:
            bars_desc = list(reversed(bars_full))
            structure = compute_structure_levels(bars_desc, cfg, price=close) or empty_structure()
        score_info = compute_sbbr_score(
            close=float(close),
            size=size,
            bottom=bottom,
            entry=entry,
            defense=defense,
            structure=structure,
        )
        # 可选质量分门槛：开启 min_entry_score > 0 时拦截低分入场信号
        min_score = float(((cfg.get("entry") or {}).get("min_entry_score") or 0.0))
        if min_score > 0 and entry.get("entry_signal") and float(score_info["total"]) < min_score:
            entry = dict(entry)
            entry["entry_signal"] = False
            entry["reason"] = "score_below_min"
            defense = None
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
                    "shrink_ratio",
                    "vol_quantile",
                    "expand_ok",
                    "candle_ok",
                    "day_gain_pct",
                    "upper_shadow_ratio",
                    "market_ok",
                    "market_cum_ret",
                    "market_required",
                    "volume_ratio",
                )
            },
            "score_breakdown": score_info,
            "avg_amount_20d_wan": avg_amt_20d_wan,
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
            "sbbr_score": score_info["total"],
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
        hist_fn = getattr(self.loader, "load_share_history_for_code", None)
        share_history = hist_fn(code_n, end_date=end_eff) if callable(hist_fn) else []

        rows: List[Dict[str, Any]] = []
        for d in trade_dates:
            mrets_map = {dd: r for dd, r in dated_mrets if dd <= d}
            day_share = _resolve_share_info_asof(share_info, share_history, d)
            row = self.evaluate_code(
                code_n,
                date=d,
                config=cfg,
                share_info=day_share,
                market_returns=mrets_map,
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

        entry_idx = _find_entry_idx(bars_full, entry_date)
        bars_post = bars_full[entry_idx:] if (entry_idx is not None and 0 <= entry_idx < len(bars_full)) else []
        if defense_anchor_low:
            band = calc_effective_defense_band(
                float(defense_anchor_low),
                float(entry_price),
                bars_post,
                cfg,
                buffer_pct_override=float(defense_buffer_pct) if defense_buffer_pct is not None else None,
                bars_full=bars_full,
            )
        else:
            band = {
                "defense_low": 0.0,
                "initial_defense_low": 0.0,
                "defense_high": 0.0,
                "buffer_pct": 0.03,
                "defense_mode": "none",
            }

        breach = check_defense_breach(bars_full, float(band["defense_low"]))
        exit_info = evaluate_exit_factors(
            bars_full,
            entry_price=float(entry_price),
            entry_idx=entry_idx,
            free_float_shares=free_float,
            config=cfg,
        )

        mrets = _load_market_returns_any(self.loader, end_date=asof or bars_full[-1]["date"])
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
        market_returns = _load_market_returns_any(self.loader, end_date=trade_date)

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

        # 两阶段按需精算：require_bottom 或 require_entry 时，95%+ 股票不满足筑底/入场条件，
        # 先仅拉 hist_n(120) 根完成 size/bottom/entry 粗筛，仅对极少数候选股补拉 load_n(750) 根算 KDE。
        two_stage = (
            _sbbr_fast_screen_enabled()
            and not always_return
            and (require_bottom or require_entry)
            and load_n > hist_n
            and use_batch
            and total > 0
        )
        eval_codes = code_list
        if two_stage:
            fast_batch = sbbr_bars_batch_size(scan_cfg, hist_n)
            logger.info(
                "SBBR 启动两阶段粗筛 codes=%s stage1_batch=%s stage1_bars=%s stage2_bars=%s",
                total,
                fast_batch,
                hist_n,
                load_n,
            )
            candidates: List[str] = []
            s1_done = 0
            for start in range(0, total, fast_batch):
                batch = code_list[start : start + fast_batch]
                try:
                    bars_by = batch_load(batch, end_date=trade_date, limit=hist_n) or {}
                except Exception as e:
                    logger.warning("SBBR 粗筛批量拉行情失败，本批直接进入精算: %s", e)
                    candidates.extend(batch)
                    s1_done += len(batch)
                    continue
                for code in batch:
                    s1_done += 1
                    try:
                        code_n = _norm_code(code)
                        info = universe_infos.get(code_n) or {}
                        bars = bars_by.get(code_n) or []
                        bars_asof = SBBRDataLoader.truncate_bars_asof(list(bars), trade_date)
                        if len(bars_asof) < 30:
                            continue
                        bars_win = _bars_for_strategy(bars_asof, hist_n)
                        if require_size:
                            close = bars_win[-1]["close"]
                            avg_amt = _calc_avg_amount_20d_wan(bars_win, days=20)
                            size = evaluate_size(
                                total_shares=info.get("total_shares"),
                                free_float_shares=info.get("free_float_shares"),
                                close=close,
                                config=cfg,
                                total_mv_yi=info.get("total_mv_yi"),
                                circ_mv_yi=info.get("circ_mv_yi"),
                                name=info.get("name"),
                                avg_amount_20d_wan=avg_amt,
                            )
                            if not size.get("size_ok"):
                                continue
                        bottom = detect_bottom(bars_win, market_returns, cfg)
                        if require_bottom and not bottom.get("matched"):
                            continue
                        if require_entry:
                            entry = detect_entry(
                                bars_win,
                                market_returns,
                                bottom_matched=bool(bottom.get("matched")),
                                config=cfg,
                                bottom_mode=bottom.get("mode") or bottom.get("bottom_mode"),
                            )
                            if not entry.get("entry_signal"):
                                continue
                        candidates.append(code)
                    except Exception as e:
                        logger.debug("SBBR stage1 %s failed: %s", code, e)
                        continue
                    finally:
                        maybe_log_precompute_progress(
                            logger, "SBBR-S1", s1_done, total, state=progress_state
                        )
                del bars_by
                gc.collect()
            logger.info(
                "SBBR 两阶段粗筛完成 total=%s candidates=%s (跳过 %.1f%%)",
                total,
                len(candidates),
                (1.0 - len(candidates) / float(total)) * 100.0 if total else 0.0,
            )
            eval_codes = candidates
            total = len(eval_codes)
            progress_state = {"last": 0}

        if total:
            logger.info(
                "SBBR 开始分批扫描 codes=%s batch=%s bars=%s",
                total,
                batch_size,
                load_n,
            )
        done = 0
        for start in range(0, total, batch_size):
            batch = eval_codes[start : start + batch_size]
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

        # 优先入场信号，其次筑底，再按综合质量分与量能比降序
        results.sort(
            key=lambda r: (
                1 if r.get("entry_signal") else 0,
                1 if r.get("bottom_matched") else 0,
                float(r.get("sbbr_score") or 0.0),
                float(r.get("volume_ratio") or 0.0),
            ),
            reverse=True,
        )
        return results[:max_n]
