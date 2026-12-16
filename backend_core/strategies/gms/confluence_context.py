# -*- coding: utf-8 -*-
"""
GMS 多维上下文富集模块（只读预计算表，严禁触发外部网络请求）。

融合系统四大最新分析底座：
1. 指数与市场情绪：index_historical_quotes、smc_structure_events(CN_IDX)、market_daily_review
2. 板块闸门与轮动：board_gate_daily、board_fund_flow_features、board_rs_ratings、industry_board_daily_metrics
3. 个股主力资金流：stock_fund_flow_em_daily
4. 多周期 SMC 与扫单：smc_structure_events(daily/weekly)、smc_liquidity_sweeps
"""

from __future__ import annotations

import bisect
import json
import logging
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

BULL_SMC_EVENTS = {"choch_bullish", "bos_bullish"}
BEAR_SMC_EVENTS = {"choch_bearish", "bos_bearish"}


def _iso_date(v: Any) -> str:
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return str(v or "").strip()[:10]


def _shift_days(date_str: str, delta_days: int) -> str:
    try:
        d = date.fromisoformat(date_str[:10])
        return (d + timedelta(days=delta_days)).isoformat()
    except Exception:
        return date_str[:10]


def _safe_float(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def _parse_json_obj(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            obj = json.loads(raw)
            return obj if isinstance(obj, dict) else {}
        except Exception:
            return {}
    return {}


def _resolve_style_index_code(code: str) -> str:
    """按 A 股代码前缀映射对应风格指数（返回 6 位纯代码）。"""
    try:
        from backend_core.recommend.context_layers import resolve_style_index

        info = resolve_style_index(code)
        if isinstance(info, dict) and info.get("ts_code"):
            return str(info["ts_code"]).strip().split(".")[0]
    except Exception:
        pass
    c = str(code or "").strip().split(".")[0]
    if c.startswith(("688", "689")):
        return "000688"
    if c.startswith(("300", "301")):
        return "399006"
    if c.startswith(("000", "001", "002", "003")):
        return "399001"
    return "000001"


def _compute_stance_from_closes(closes: Sequence[float]) -> str:
    """基于升序收盘序列判定指数立场：bull / neutral / bear。"""
    try:
        from backend_core.recommend.context_layers import stance_from_closes

        # stance_from_closes 要求最新日期在前（降序）
        return stance_from_closes(list(reversed(closes)))
    except Exception:
        if len(closes) < 20:
            return "neutral"
        ma20 = sum(closes[-20:]) / 20.0
        last = closes[-1]
        prev5 = closes[-6] if len(closes) >= 6 else closes[0]
        if last > ma20 and last >= prev5:
            return "bull"
        if last < ma20 and last <= prev5:
            return "bear"
        return "neutral"


def _resolve_primary_boards(db: Session, codes: Sequence[str]) -> Dict[str, str]:
    """解析个股所属同花顺主行业板（直接复用 board_resonance.batch_resolve_primary_boards）。"""
    clean_codes = sorted({str(c).strip() for c in codes if str(c).strip()})
    if not clean_codes:
        return {}
    try:
        from .board_resonance import batch_resolve_primary_boards

        resolved = batch_resolve_primary_boards(db, clean_codes, board_code_source="tonghuashun")
        return {
            str(sc).strip(): str(info.get("board_code") or "").strip()
            for sc, info in resolved.items()
            if isinstance(info, dict) and info.get("board_code")
        }
    except Exception as e:
        try:
            db.rollback()
        except Exception:
            pass
        logger.debug("GMS confluence resolve primary boards skipped: %s", e)
        return {}


class ConfluenceRangeCache:
    """
    区间批量预取缓存，供回测引擎与批量预计算 O(log N) 内存查询。
    所有字段均来自已落库表；缺失时安全返回空字段。
    """

    def __init__(self) -> None:
        self.stock_to_board: Dict[str, str] = {}
        # code -> (sorted_dates, rows_by_date_list)
        self.fund_flow_by_code: Dict[str, Tuple[List[str], List[Dict[str, Any]]]] = {}
        self.daily_smc_by_code: Dict[str, Tuple[List[str], List[Dict[str, Any]]]] = {}
        self.weekly_smc_by_code: Dict[str, Tuple[List[str], List[Dict[str, Any]]]] = {}
        self.sweeps_by_code: Dict[str, Tuple[List[str], List[Dict[str, Any]]]] = {}
        self.board_gate_by_code: Dict[str, Tuple[List[str], List[Dict[str, Any]]]] = {}
        self.board_fund_by_code: Dict[str, Tuple[List[str], List[Dict[str, Any]]]] = {}
        self.board_rs_by_code: Dict[str, Tuple[List[str], List[Dict[str, Any]]]] = {}
        self.board_slope_by_code: Dict[str, Tuple[List[str], List[Dict[str, Any]]]] = {}
        self.index_closes_by_code: Dict[str, Tuple[List[str], List[float]]] = {}
        self.index_smc_by_code: Dict[str, Tuple[List[str], List[Dict[str, Any]]]] = {}
        self.market_review_by_date: Dict[str, Dict[str, Any]] = {}

    @staticmethod
    def _latest_le(
        series: Optional[Tuple[List[str], List[Dict[str, Any]]]],
        trade_date: str,
        *,
        max_lookback_days: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        if not series:
            return None
        dates, items = series
        idx = bisect.bisect_right(dates, trade_date) - 1
        if idx < 0:
            return None
        d_hit = dates[idx]
        if max_lookback_days is not None:
            min_d = _shift_days(trade_date, -max_lookback_days)
            if d_hit < min_d:
                return None
        return items[idx]

    @staticmethod
    def _recent_window(
        series: Optional[Tuple[List[str], List[Dict[str, Any]]]],
        trade_date: str,
        lookback_days: int,
    ) -> List[Dict[str, Any]]:
        if not series:
            return []
        dates, items = series
        min_d = _shift_days(trade_date, -lookback_days)
        lo = bisect.bisect_left(dates, min_d)
        hi = bisect.bisect_right(dates, trade_date)
        return items[lo:hi]

    def get(self, code: str, trade_date: str, *, market_type: str = "CN", close_price: Optional[float] = None) -> Dict[str, Any]:
        td = _iso_date(trade_date)
        c = str(code or "").strip()
        out: Dict[str, Any] = {}

        # 1. 个股主力资金流（仅 CN）
        if market_type == "CN":
            ff_series = self.fund_flow_by_code.get(c)
            if ff_series:
                dates, items = ff_series
                idx = bisect.bisect_right(dates, td) - 1
                if idx >= 0 and dates[idx] == td:
                    cur = items[idx]
                    out["main_net_inflow"] = cur.get("main_net_inflow")
                    out["main_net_inflow_pct"] = cur.get("main_net_inflow_pct")
                    # 近 5 个记录日合计
                    start_idx = max(0, idx - 4)
                    win = items[start_idx : idx + 1]
                    nets = [x["main_net_inflow"] for x in win if x.get("main_net_inflow") is not None]
                    if nets:
                        net_5d = sum(nets)
                        out["main_net_5d_sum"] = net_5d
                        pos_days = sum(1 for v in nets if v > 0)
                        cur_pct = cur.get("main_net_inflow_pct") or 0.0
                        if pos_days >= 3 and net_5d > 0:
                            out["main_force_status"] = "accumulating"
                        elif cur_pct >= 3.0 and (cur.get("main_net_inflow") or 0.0) > 0:
                            out["main_force_status"] = "pulse"
                        elif net_5d < 0 and (cur.get("main_net_inflow") or 0.0) < 0:
                            out["main_force_status"] = "net_outflow"

        # 2. 多周期 SMC 事件与流动性扫单（CN / HK 均支持）
        daily_recent = self._recent_window(self.daily_smc_by_code.get(c), td, lookback_days=5)
        if daily_recent:
            latest_ev = daily_recent[-1]
            ev_key = str(latest_ev.get("event_key") or "").strip().lower()
            ev_date = str(latest_ev.get("trade_date") or "")
            out["daily_smc_event"] = ev_key
            out["daily_smc_event_date"] = ev_date
            # 近 2 个自然日/交易日内出现看跌结构事件
            min_bear_d = _shift_days(td, -3)
            if ev_key in BEAR_SMC_EVENTS and ev_date >= min_bear_d:
                out["daily_smc_bear"] = True
            else:
                out["daily_smc_bear"] = False
            # 近 4 个自然日内出现看涨结构突破
            min_bull_d = _shift_days(td, -4)
            out["daily_smc_bull"] = any(
                str(e.get("event_key") or "").lower() in BULL_SMC_EVENTS and str(e.get("trade_date") or "") >= min_bull_d
                for e in daily_recent
            )
            # 失效价与 OB/FVG 承接检测
            ob_low = _safe_float(latest_ev.get("nearest_ob_low"))
            ob_high = _safe_float(latest_ev.get("nearest_ob_high"))
            ob_dir = str(latest_ev.get("nearest_ob_direction") or "").lower()
            fvg_low = _safe_float(latest_ev.get("nearest_fvg_low"))
            fvg_high = _safe_float(latest_ev.get("nearest_fvg_high"))
            fvg_dir = str(latest_ev.get("nearest_fvg_direction") or "").lower()
            if ob_low is not None and ob_dir == "bullish":
                out["smc_invalidation_price"] = round(ob_low * 0.99, 4)
            elif ev_key in BULL_SMC_EVENTS and _safe_float(latest_ev.get("level")) is not None:
                out["smc_invalidation_price"] = round(float(latest_ev["level"]) * 0.99, 4)
            if close_price is not None and close_price > 0:
                in_ob = (
                    ob_dir == "bullish"
                    and ob_low is not None
                    and ob_high is not None
                    and (ob_low * 0.99 <= close_price <= ob_high * 1.01)
                )
                in_fvg = (
                    fvg_dir == "bullish"
                    and fvg_low is not None
                    and fvg_high is not None
                    and (fvg_low * 0.99 <= close_price <= fvg_high * 1.01)
                )
                out["in_bull_ob_or_fvg"] = bool(in_ob or in_fvg)

        weekly_latest = self._latest_le(self.weekly_smc_by_code.get(c), td, max_lookback_days=60)
        if weekly_latest:
            wk_key = str(weekly_latest.get("event_key") or "").strip().lower()
            out["weekly_smc_event"] = wk_key
            out["weekly_smc_bear"] = wk_key in BEAR_SMC_EVENTS
            out["weekly_smc_bull"] = wk_key in BULL_SMC_EVENTS

        recent_sweeps = self._recent_window(self.sweeps_by_code.get(c), td, lookback_days=7)
        if recent_sweeps:
            out["recent_bull_sweep"] = any(
                str(s.get("direction") or "").lower() == "bullish" for s in recent_sweeps
            )
        else:
            out["recent_bull_sweep"] = False

        # 3. 板块双闸门、资金阶段、RS、斜率（仅 CN）
        if market_type == "CN":
            bc = self.stock_to_board.get(c)
            if bc:
                out["primary_board_code"] = bc
                bg = self._latest_le(self.board_gate_by_code.get(bc), td, max_lookback_days=5)
                if bg:
                    out["board_short_state"] = bg.get("short_state")
                    out["board_midlong_state"] = bg.get("midlong_state")
                    if bg.get("board_name"):
                        out["primary_board_name"] = bg.get("board_name")
                bf = self._latest_le(self.board_fund_by_code.get(bc), td, max_lookback_days=5)
                if bf:
                    out["board_fund_stage"] = bf.get("fund_stage")
                    out["board_net_sum_5"] = bf.get("net_sum_5")
                brs = self._latest_le(self.board_rs_by_code.get(bc), td, max_lookback_days=5)
                if brs:
                    out["board_rs_rating"] = brs.get("rs_rating")
                bsl = self._latest_le(self.board_slope_by_code.get(bc), td, max_lookback_days=5)
                if bsl:
                    slope_val = _safe_float(bsl.get("sector_slope"))
                    out["sector_slope"] = slope_val
                    if slope_val is not None:
                        out["board_weak"] = slope_val < 0.0

        # 4. 风格指数立场、CN_IDX SMC 与全市场复盘情绪（仅 CN）
        if market_type == "CN":
            style_code = _resolve_style_index_code(c)
            out["style_index_code"] = style_code
            idx_series = self.index_closes_by_code.get(style_code)
            if idx_series:
                idates, icloses = idx_series
                pos = bisect.bisect_right(idates, td)
                if pos >= 20:
                    out["style_stance"] = _compute_stance_from_closes(icloses[max(0, pos - 30) : pos])
            idx_smc = self._recent_window(self.index_smc_by_code.get(style_code), td, lookback_days=3)
            if idx_smc:
                out["style_smc_bear"] = any(
                    str(e.get("event_key") or "").lower() in BEAR_SMC_EVENTS for e in idx_smc
                )
            else:
                out["style_smc_bear"] = False

            mr = self.market_review_by_date.get(td)
            if mr:
                out["market_season"] = mr.get("season")
                out["market_fgi"] = mr.get("fgi")
                out["is_index_rebound"] = bool(mr.get("is_index_rebound"))

        return out


def prefetch_gms_confluence_context_range(
    db: Session,
    codes: Sequence[str],
    start_date: str,
    end_date: str,
    *,
    market_type: str = "CN",
) -> ConfluenceRangeCache:
    """
    一次性批量预取 [start_date, end_date] 期间所需的多维上下文。
    用于 GMS 回测与批量选股/预计算，避免 N+1 查询；缺表或无数据时静默降级。
    """
    cache = ConfluenceRangeCache()
    clean_codes = sorted({str(c).strip() for c in codes if str(c).strip()})
    if not clean_codes:
        return cache

    sd = _iso_date(start_date)
    ed = _iso_date(end_date)
    ff_start = _shift_days(sd, -15)
    smc_daily_start = _shift_days(sd, -10)
    smc_weekly_start = _shift_days(sd, -75)
    idx_start = _shift_days(sd, -60)

    # 1. 个股主力资金流（CN）
    if market_type == "CN":
        try:
            stmt = text(
                """
                SELECT code, trade_date, main_net_inflow, main_net_inflow_pct
                FROM stock_fund_flow_em_daily
                WHERE code IN :codes AND trade_date >= :sd AND trade_date <= :ed
                ORDER BY code, trade_date
                """
            ).bindparams(bindparam("codes", expanding=True))
            grouped: Dict[str, Tuple[List[str], List[Dict[str, Any]]]] = {}
            for code_v, td_v, net_v, pct_v in db.execute(stmt, {"codes": clean_codes, "sd": ff_start, "ed": ed}).fetchall():
                sc = str(code_v).strip()
                ds = _iso_date(td_v)
                bucket = grouped.setdefault(sc, ([], []))
                bucket[0].append(ds)
                bucket[1].append(
                    {
                        "trade_date": ds,
                        "main_net_inflow": _safe_float(net_v),
                        "main_net_inflow_pct": _safe_float(pct_v),
                    }
                )
            cache.fund_flow_by_code = grouped
        except Exception as e:
            try:
                db.rollback()
            except Exception:
                pass
            logger.debug("GMS prefetch stock_fund_flow_em_daily skipped: %s", e)

    # 2. 个股 SMC 事件（日线 + 周线）
    if market_type in ("CN", "HK"):
        try:
            stmt = text(
                """
                SELECT code, trade_date, period, event_key, level,
                       nearest_ob_direction, nearest_ob_low, nearest_ob_high,
                       nearest_fvg_direction, nearest_fvg_low, nearest_fvg_high
                FROM smc_structure_events
                WHERE market_type = :mt AND period IN ('daily', 'weekly')
                  AND code IN :codes AND trade_date >= :sd AND trade_date <= :ed
                ORDER BY code, period, trade_date
                """
            ).bindparams(bindparam("codes", expanding=True))
            d_grouped: Dict[str, Tuple[List[str], List[Dict[str, Any]]]] = {}
            w_grouped: Dict[str, Tuple[List[str], List[Dict[str, Any]]]] = {}
            for row in db.execute(stmt, {"mt": market_type, "codes": clean_codes, "sd": smc_weekly_start, "ed": ed}).fetchall():
                sc = str(row[0]).strip()
                ds = _iso_date(row[1])
                per = str(row[2] or "daily").strip().lower()
                item = {
                    "trade_date": ds,
                    "event_key": row[3],
                    "level": _safe_float(row[4]),
                    "nearest_ob_direction": row[5],
                    "nearest_ob_low": _safe_float(row[6]),
                    "nearest_ob_high": _safe_float(row[7]),
                    "nearest_fvg_direction": row[8],
                    "nearest_fvg_low": _safe_float(row[9]),
                    "nearest_fvg_high": _safe_float(row[10]),
                }
                if per == "daily" and ds >= smc_daily_start:
                    b = d_grouped.setdefault(sc, ([], []))
                    b[0].append(ds)
                    b[1].append(item)
                elif per == "weekly":
                    b = w_grouped.setdefault(sc, ([], []))
                    b[0].append(ds)
                    b[1].append(item)
            cache.daily_smc_by_code = d_grouped
            cache.weekly_smc_by_code = w_grouped
        except Exception as e:
            try:
                db.rollback()
            except Exception:
                pass
            logger.debug("GMS prefetch smc_structure_events skipped: %s", e)

        # 2b. 流动性扫单事件
        try:
            stmt = text(
                """
                SELECT code, trade_date, direction, pool_kind, pool_price
                FROM smc_liquidity_sweeps
                WHERE market_type = :mt AND period = 'daily'
                  AND code IN :codes AND trade_date >= :sd AND trade_date <= :ed
                ORDER BY code, trade_date
                """
            ).bindparams(bindparam("codes", expanding=True))
            sw_grouped: Dict[str, Tuple[List[str], List[Dict[str, Any]]]] = {}
            for sc_v, td_v, dir_v, kind_v, px_v in db.execute(
                stmt, {"mt": market_type, "codes": clean_codes, "sd": smc_daily_start, "ed": ed}
            ).fetchall():
                sc = str(sc_v).strip()
                ds = _iso_date(td_v)
                b = sw_grouped.setdefault(sc, ([], []))
                b[0].append(ds)
                b[1].append(
                    {
                        "trade_date": ds,
                        "direction": dir_v,
                        "pool_kind": kind_v,
                        "pool_price": _safe_float(px_v),
                    }
                )
            cache.sweeps_by_code = sw_grouped
        except Exception as e:
            try:
                db.rollback()
            except Exception:
                pass
            logger.debug("GMS prefetch smc_liquidity_sweeps skipped: %s", e)

    # 3. 板块双闸门、资金阶段、RS 与 60 日斜率（仅 CN）
    if market_type == "CN":
        cache.stock_to_board = _resolve_primary_boards(db, clean_codes)
        board_codes = sorted(set(cache.stock_to_board.values()))
        if board_codes:
            b_start = _shift_days(sd, -10)
            try:
                stmt = text(
                    """
                    SELECT board_code, trade_date, board_name, short_state, midlong_state
                    FROM board_gate_daily
                    WHERE board_kind = 'industry' AND board_code_source = 'tonghuashun'
                      AND board_code IN :bcodes AND trade_date >= :sd AND trade_date <= :ed
                    ORDER BY board_code, trade_date
                    """
                ).bindparams(bindparam("bcodes", expanding=True))
                bg_grouped: Dict[str, Tuple[List[str], List[Dict[str, Any]]]] = {}
                for bc_v, td_v, bname, ss, ms in db.execute(stmt, {"bcodes": board_codes, "sd": b_start, "ed": ed}).fetchall():
                    bc = str(bc_v).strip()
                    ds = _iso_date(td_v)
                    b = bg_grouped.setdefault(bc, ([], []))
                    b[0].append(ds)
                    b[1].append({"trade_date": ds, "board_name": bname, "short_state": ss, "midlong_state": ms})
                cache.board_gate_by_code = bg_grouped
            except Exception as e:
                try:
                    db.rollback()
                except Exception:
                    pass
                logger.debug("GMS prefetch board_gate_daily skipped: %s", e)

            try:
                stmt = text(
                    """
                    SELECT board_code, trade_date, fund_stage, net_sum_5
                    FROM board_fund_flow_features
                    WHERE board_kind = 'industry' AND board_code_source = 'tonghuashun'
                      AND board_code IN :bcodes AND trade_date >= :sd AND trade_date <= :ed
                    ORDER BY board_code, trade_date
                    """
                ).bindparams(bindparam("bcodes", expanding=True))
                bf_grouped: Dict[str, Tuple[List[str], List[Dict[str, Any]]]] = {}
                for bc_v, td_v, stage_v, ns5 in db.execute(stmt, {"bcodes": board_codes, "sd": b_start, "ed": ed}).fetchall():
                    bc = str(bc_v).strip()
                    ds = _iso_date(td_v)
                    b = bf_grouped.setdefault(bc, ([], []))
                    b[0].append(ds)
                    b[1].append({"trade_date": ds, "fund_stage": stage_v, "net_sum_5": _safe_float(ns5)})
                cache.board_fund_by_code = bf_grouped
            except Exception as e:
                try:
                    db.rollback()
                except Exception:
                    pass
                logger.debug("GMS prefetch board_fund_flow_features skipped: %s", e)

            try:
                stmt = text(
                    """
                    SELECT board_code, trade_date, rs_rating
                    FROM board_rs_ratings
                    WHERE board_kind = 'industry'
                      AND board_code IN :bcodes AND trade_date >= :sd AND trade_date <= :ed
                    ORDER BY board_code, trade_date
                    """
                ).bindparams(bindparam("bcodes", expanding=True))
                brs_grouped: Dict[str, Tuple[List[str], List[Dict[str, Any]]]] = {}
                for bc_v, td_v, rs_v in db.execute(stmt, {"bcodes": board_codes, "sd": b_start, "ed": ed}).fetchall():
                    bc = str(bc_v).strip()
                    ds = _iso_date(td_v)
                    b = brs_grouped.setdefault(bc, ([], []))
                    b[0].append(ds)
                    b[1].append({"trade_date": ds, "rs_rating": _safe_float(rs_v)})
                cache.board_rs_by_code = brs_grouped
            except Exception as e:
                try:
                    db.rollback()
                except Exception:
                    pass
                logger.debug("GMS prefetch board_rs_ratings skipped: %s", e)

            try:
                stmt = text(
                    """
                    SELECT board_code, slope_asof_date, sector_slope, slope_r2
                    FROM industry_board_daily_metrics
                    WHERE sector_slope_window = 60
                      AND board_code IN :bcodes AND slope_asof_date >= :sd AND slope_asof_date <= :ed
                    ORDER BY board_code, slope_asof_date
                    """
                ).bindparams(bindparam("bcodes", expanding=True))
                bsl_grouped: Dict[str, Tuple[List[str], List[Dict[str, Any]]]] = {}
                for bc_v, td_v, sl_v, r2_v in db.execute(stmt, {"bcodes": board_codes, "sd": b_start, "ed": ed}).fetchall():
                    bc = str(bc_v).strip()
                    ds = _iso_date(td_v)
                    b = bsl_grouped.setdefault(bc, ([], []))
                    b[0].append(ds)
                    b[1].append({"trade_date": ds, "sector_slope": _safe_float(sl_v), "slope_r2": _safe_float(r2_v)})
                cache.board_slope_by_code = bsl_grouped
            except Exception as e:
                try:
                    db.rollback()
                except Exception:
                    pass
                logger.debug("GMS prefetch industry_board_daily_metrics skipped: %s", e)

        # 4. 风格指数收盘序列 + 风格指数 SMC + 市场复盘情绪（仅 CN）
        style_codes = sorted({_resolve_style_index_code(c) for c in clean_codes} | {"000300"})
        style_ts_codes = sorted(
            {
                (f"{c}.SH" if c.startswith(("000", "880")) else f"{c}.SZ")
                for c in style_codes
            }
            | set(style_codes)
        )
        try:
            stmt = text(
                """
                SELECT COALESCE(code, ts_code) AS idx_code, trade_date, close
                FROM index_historical_quotes
                WHERE (code IN :icodes OR ts_code IN :itscodes)
                  AND trade_date >= :sd AND trade_date <= :ed
                ORDER BY idx_code, trade_date
                """
            ).bindparams(
                bindparam("icodes", expanding=True),
                bindparam("itscodes", expanding=True),
            )
            idx_grouped: Dict[str, Tuple[List[str], List[float]]] = {}
            for ic_v, dt_v, cl_v in db.execute(
                stmt, {"icodes": style_codes, "itscodes": style_ts_codes, "sd": idx_start, "ed": ed}
            ).fetchall():
                cl = _safe_float(cl_v)
                if cl is None or cl <= 0:
                    continue
                ic = str(ic_v).strip().split(".")[0]
                ds = _iso_date(dt_v)
                b = idx_grouped.setdefault(ic, ([], []))
                b[0].append(ds)
                b[1].append(cl)
            cache.index_closes_by_code = idx_grouped
        except Exception as e:
            try:
                db.rollback()
            except Exception:
                pass
            logger.debug("GMS prefetch index_historical_quotes skipped: %s", e)

        try:
            stmt = text(
                """
                SELECT code, trade_date, event_key
                FROM smc_structure_events
                WHERE market_type = 'CN_IDX' AND period = 'daily'
                  AND code IN :icodes AND trade_date >= :sd AND trade_date <= :ed
                ORDER BY code, trade_date
                """
            ).bindparams(bindparam("icodes", expanding=True))
            ismc_grouped: Dict[str, Tuple[List[str], List[Dict[str, Any]]]] = {}
            for ic_v, td_v, ek_v in db.execute(stmt, {"icodes": style_codes, "sd": smc_daily_start, "ed": ed}).fetchall():
                ic = str(ic_v).strip().split(".")[0]
                ds = _iso_date(td_v)
                b = ismc_grouped.setdefault(ic, ([], []))
                b[0].append(ds)
                b[1].append({"trade_date": ds, "event_key": ek_v})
            cache.index_smc_by_code = ismc_grouped
        except Exception as e:
            try:
                db.rollback()
            except Exception:
                pass
            logger.debug("GMS prefetch CN_IDX smc_structure_events skipped: %s", e)

        try:
            stmt = text(
                """
                SELECT trade_date, season, rules_json
                FROM market_daily_review
                WHERE trade_date >= :sd AND trade_date <= :ed
                """
            )
            for td_v, season_v, rules_raw in db.execute(stmt, {"sd": sd, "ed": ed}).fetchall():
                rules_obj = _parse_json_obj(rules_raw)
                cache.market_review_by_date[_iso_date(td_v)] = {
                    "season": season_v,
                    "fgi": _safe_float(rules_obj.get("fgi")),
                    "is_index_rebound": bool(rules_obj.get("is_index_rebound")),
                }
        except Exception as e:
            try:
                db.rollback()
            except Exception:
                pass
            logger.debug("GMS prefetch market_daily_review skipped: %s", e)

    return cache


def load_gms_confluence_context_for_date(
    db: Session,
    codes: Sequence[str],
    trade_date: str,
    *,
    market_type: str = "CN",
) -> ConfluenceRangeCache:
    """单日选股/预计算快捷入口（复用区间批量预取逻辑）。"""
    td = _iso_date(trade_date)
    return prefetch_gms_confluence_context_range(db, codes, td, td, market_type=market_type)
