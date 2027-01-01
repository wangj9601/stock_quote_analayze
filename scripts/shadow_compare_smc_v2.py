# -*- coding: utf-8 -*-
"""全 A 股 2 年期 SMC v2 新旧逻辑 Point-in-Time 影子对照回测脚本（只读，不写生产库）。

对照三组口径：
  - Baseline：现行线上逻辑
  - Exp-1（阶段 2A）：趋势确认时点对齐 + 禁止计数压过最新 LL/LH + mixed_legs 拆分
  - Exp-2（阶段 2B）：Exp-1 + ZigZag 相对波幅（时点滚动 ATR）+ 受保护位 is_internal 分层与合成顺序

用法示例：
  # 快速抽样验证（含 688291 标杆样本）
  python scripts/shadow_compare_smc_v2.py --start-date 2024-07-01 --end-date 2026-06-30 --max-codes 200

  # 全 A 股 2 年期完整影子对照（默认 4 进程，每批 200 只低内存防 OOM）
  python scripts/shadow_compare_smc_v2.py --start-date 2024-07-01 --end-date 2026-06-30 --workers 4 --batch-size 200
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import bindparam, text

from backend_api.utils.adj_quotes import apply_qfq_to_bars
from backend_core.analysis.market_structure import (
    _label_hhhl,
    _trend_from_labels,
    analyze_market_structure,
)
from backend_core.analysis.smc_engine import (
    _break_context_bias,
    _snapshot_last_event,
    detect_structure_events,
    parse_ohlc_bars,
)
from backend_core.analysis.smc_events.trade_grade import classify_trade_grade
from backend_core.analysis.swing_zigzag import (
    DEFAULT_FRACTAL,
    DEFAULT_MAX_BARS,
    MIN_DEPTH_PCT,
    _augment_with_window_extremes,
    _depth_threshold,
    _parse_bars,
    find_fractal_pivots,
    wilder_atr,
    wilder_atr_series,
    zigzag_from_fractals,
)

LOOKBACK_BARS = DEFAULT_MAX_BARS  # 180
CALENDAR_BUFFER_DAYS = 320
PINNED_BENCHMARK_CODES = ("688291",)
VARIANTS = ("baseline", "exp1", "exp2")

VARIANT_KWARGS: Dict[str, Dict[str, bool]] = {
    "baseline": {
        "align_trend_confirm": False,
        "forbid_count_override_latest": False,
        "split_mixed_legs": False,
        "use_relative_zigzag": False,
        "protected_swing_mode": False,
    },
    "exp1": {
        "align_trend_confirm": True,
        "forbid_count_override_latest": True,
        "split_mixed_legs": True,
        "use_relative_zigzag": False,
        "protected_swing_mode": False,
    },
    "exp2": {
        "align_trend_confirm": True,
        "forbid_count_override_latest": True,
        "split_mixed_legs": True,
        "use_relative_zigzag": True,
        "protected_swing_mode": True,
    },
}


def _norm_date(v: Any) -> str:
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return str(v or "").strip()[:10]


def _pick_nearest_zone(zones: Sequence[Dict[str, Any]], close: Any) -> Optional[Dict[str, Any]]:
    if not zones:
        return None
    try:
        c = float(close) if close is not None else None
    except (TypeError, ValueError):
        c = None

    def key(z: Dict[str, Any]):
        lo, hi = z.get("low"), z.get("high")
        if c is not None and lo is not None and hi is not None:
            lo_f, hi_f = float(lo), float(hi)
            if lo_f > hi_f:
                lo_f, hi_f = hi_f, lo_f
            dist = (lo_f - c) if c < lo_f else ((c - hi_f) if c > hi_f else 0.0)
        else:
            dist = float(z.get("distance_pct") or 1e18)
        return (dist, -int(z.get("bar_index") or 0))

    return min(zones, key=key)


def _fast_stage1_event(
    ohlc: List[Dict[str, Any]],
    labeled: List[Dict[str, Any]],
    *,
    target_date: str,
    atr: Optional[float],
    atr_series: Optional[List[Optional[float]]],
    kwargs: Dict[str, bool],
) -> Optional[Dict[str, Any]]:
    """快速判断窗口末日 target_date 是否触发结构事件。"""
    if len(ohlc) < 9 or len(labeled) < 2:
        return None
    events = detect_structure_events(
        ohlc,
        labeled,
        confirm_right=DEFAULT_FRACTAL,
        atr=atr,
        atr_series=atr_series,
        forbid_count_override_latest=kwargs["forbid_count_override_latest"],
        split_mixed_legs=kwargs["split_mixed_legs"],
        protected_swing_mode=kwargs["protected_swing_mode"],
    )
    le = events[-1] if events else None
    if le is None and ohlc:
        last_idx = int(ohlc[-1]["index"])
        pts = (
            [p for p in labeled if p.get("index") is not None and int(p["index"]) + DEFAULT_FRACTAL < last_idx]
            if kwargs["align_trend_confirm"]
            else labeled
        )
        trend, tmeta = _trend_from_labels(
            pts,
            forbid_count_override_latest=kwargs["forbid_count_override_latest"],
            split_mixed_legs=kwargs["split_mixed_legs"],
        )
        bias = _break_context_bias(
            trend, tmeta, split_mixed_legs=kwargs["split_mixed_legs"]
        )
        le = _snapshot_last_event(ohlc[-1], labeled, bias, atr=atr)
    if le and str(le.get("bar_date") or "")[:10] == target_date:
        return le
    return None


def _build_grade_row(ms: Dict[str, Any], le: Dict[str, Any], code: str, td: str) -> Dict[str, Any]:
    smc = ms.get("smc") or {}
    obs = list(smc.get("order_blocks") or [])
    fvgs = list(smc.get("fvgs") or [])
    active_obs = [b for b in obs if b.get("status") == "active"]
    open_fvgs = [f for f in fvgs if f.get("status") in ("open", "partial")]
    nob = _pick_nearest_zone(active_obs, le.get("close"))
    nfvg = _pick_nearest_zone(open_fvgs, le.get("close"))
    return {
        "code": code,
        "trade_date": td,
        "event_type": le.get("type") or "",
        "direction": le.get("direction") or "",
        "event_key": le.get("event_key") or "",
        "close": le.get("close"),
        "excess_pct": le.get("excess_pct"),
        "active_ob_count": len(active_obs),
        "open_fvg_count": len(open_fvgs),
        "nearest_ob_direction": nob.get("direction") if nob else None,
        "nearest_ob_low": nob.get("low") if nob else None,
        "nearest_ob_high": nob.get("high") if nob else None,
        "nearest_fvg_direction": nfvg.get("direction") if nfvg else None,
        "nearest_fvg_low": nfvg.get("low") if nfvg else None,
        "nearest_fvg_high": nfvg.get("high") if nfvg else None,
    }


def _forward_returns(bars: List[Dict[str, Any]], idx: int, direction: str) -> Dict[str, Optional[float]]:
    base_c = float(bars[idx]["close"])
    sign = 1.0 if direction == "bullish" else -1.0
    out: Dict[str, Optional[float]] = {}
    for h in (5, 10, 20):
        j = idx + h
        if j < len(bars) and base_c > 0:
            ret = (float(bars[j]["close"]) / base_c - 1.0) * 100.0 * sign
            out[f"t{h}"] = round(ret, 3)
        else:
            out[f"t{h}"] = None
    return out


def _empty_bucket() -> Dict[str, Any]:
    return {
        "total": 0,
        "by_event_key": {
            "choch_bullish": 0,
            "choch_bearish": 0,
            "bos_bullish": 0,
            "bos_bearish": 0,
            "structure_shift_unconfirmed": 0,
        },
        "trade_grade_default": 0,
        "trade_grade_with_bos": 0,
        "trade_grade_major_only": 0,
        "internal_count": 0,
        "major_count": 0,
        "ret_all": {"t5": [], "t10": [], "t20": []},
        "ret_choch_major": {"t5": [], "t10": [], "t20": []},
        "ret_choch_internal": {"t5": [], "t10": [], "t20": []},
        "ret_tg_default": {"t5": [], "t10": [], "t20": []},
    }


def _process_stock_chunk(
    chunk: List[Tuple[str, str, List[Dict[str, Any]], str, str]],
) -> Dict[str, Any]:
    """Worker：对一批股票执行严格 Point-in-Time 三口径影子对照。"""
    stats = {v: _empty_bucket() for v in VARIANTS}
    diff_samples: List[Dict[str, Any]] = []
    benchmark_samples: List[Dict[str, Any]] = []

    for code, name, bars, start_date, end_date in chunk:
        if len(bars) < 20:
            continue
        is_benchmark = code in PINNED_BENCHMARK_CODES
        for idx, b in enumerate(bars):
            td = b["date"]
            if td < start_date or td > end_date:
                continue
            win_start = max(0, idx - LOOKBACK_BARS + 1)
            win_bars = bars[win_start : idx + 1]
            if len(win_bars) < 15:
                continue

            # 复用一次 parsed / pivots / atr_series 加速三组 Stage 1
            parsed = _parse_bars(win_bars)
            if len(parsed) < 9:
                continue
            atr_series = wilder_atr_series(parsed)
            atr = atr_series[-1] if atr_series else wilder_atr(parsed)
            last_close = float(parsed[-1][3])
            depth = _depth_threshold(last_close, atr)
            pivots = find_fractal_pivots(parsed, left=DEFAULT_FRACTAL, right=DEFAULT_FRACTAL)
            pivots = _augment_with_window_extremes(parsed, pivots)

            zz_abs = zigzag_from_fractals(pivots, depth=depth)
            zz_rel = zigzag_from_fractals(
                pivots, depth=depth, min_depth_pct=MIN_DEPTH_PCT, atr_series=atr_series
            )
            labeled_abs = _label_hhhl(
                [
                    {
                        "index": int(z["index"]),
                        "kind": z["kind"],
                        "price": round(float(z["price"]), 2),
                        "date": z["date"],
                        "confirmed": True,
                    }
                    for z in zz_abs
                ]
            )
            labeled_rel = _label_hhhl(
                [
                    {
                        "index": int(z["index"]),
                        "kind": z["kind"],
                        "price": round(float(z["price"]), 2),
                        "date": z["date"],
                        "confirmed": True,
                    }
                    for z in zz_rel
                ]
            )
            ohlc = parse_ohlc_bars(win_bars)

            day_hits: Dict[str, Optional[Dict[str, Any]]] = {}
            for v in VARIANTS:
                kw = VARIANT_KWARGS[v]
                lbl = labeled_rel if kw["use_relative_zigzag"] else labeled_abs
                a_ser = atr_series if kw["use_relative_zigzag"] else None
                le = _fast_stage1_event(
                    ohlc, lbl, target_date=td, atr=atr, atr_series=a_ser, kwargs=kw
                )
                day_hits[v] = le

            if not any(day_hits.values()):
                continue

            # Stage 2：仅对当日触发样本跑完整 analyze_market_structure 与 trade_grade
            day_records: Dict[str, Optional[Dict[str, Any]]] = {}
            for v in VARIANTS:
                if day_hits[v] is None:
                    day_records[v] = None
                    continue
                kw = VARIANT_KWARGS[v]
                ms = analyze_market_structure(win_bars, max_bars=LOOKBACK_BARS, **kw)
                smc = ms.get("smc") or {}
                le = smc.get("last_event")
                if not ms.get("ok") or not smc.get("ok") or not le or str(le.get("bar_date") or "")[:10] != td:
                    day_records[v] = None
                    continue

                row_g = _build_grade_row(ms, le, code, td)
                tg_def, _ = classify_trade_grade(row_g, include_bos_continuation=False)
                tg_bos, _ = classify_trade_grade(row_g, include_bos_continuation=True)
                rets = _forward_returns(bars, idx, str(le.get("direction") or ""))
                is_int = le.get("is_internal")

                bk = stats[v]
                bk["total"] += 1
                ek = str(le.get("event_key") or "")
                bk["by_event_key"][ek] = bk["by_event_key"].get(ek, 0) + 1
                if tg_def is not None:
                    bk["trade_grade_default"] += 1
                    if not is_int:
                        bk["trade_grade_major_only"] += 1
                if tg_bos is not None:
                    bk["trade_grade_with_bos"] += 1
                if is_int is True:
                    bk["internal_count"] += 1
                elif is_int is False:
                    bk["major_count"] += 1

                for h in ("t5", "t10", "t20"):
                    rv = rets[h]
                    if rv is None:
                        continue
                    bk["ret_all"][h].append(rv)
                    if tg_def is not None:
                        bk["ret_tg_default"][h].append(rv)
                    if ek in ("choch_bullish", "choch_bearish"):
                        if is_int is True:
                            bk["ret_choch_internal"][h].append(rv)
                        else:
                            bk["ret_choch_major"][h].append(rv)

                day_records[v] = {
                    "event_key": ek,
                    "trend": ms.get("trend"),
                    "trend_reason": (ms.get("trend_meta") or {}).get("reason"),
                    "level": le.get("level"),
                    "level_date": le.get("level_date"),
                    "close": le.get("close"),
                    "excess_pct": le.get("excess_pct"),
                    "break_bias": le.get("structure_bias"),
                    "is_internal": is_int,
                    "protected_level": le.get("protected_level"),
                    "protected_date": le.get("protected_date"),
                    "tg_default": tg_def.get("trade_grade") if tg_def else None,
                    "tg_bos": tg_bos.get("trade_grade") if tg_bos else None,
                    **rets,
                }

            b_rec = day_records["baseline"]
            e1_rec = day_records["exp1"]
            e2_rec = day_records["exp2"]

            sample_row = {
                "code": code,
                "name": name,
                "trade_date": td,
                "base_event": b_rec["event_key"] if b_rec else "",
                "base_trend": f"{b_rec['trend']}/{b_rec['trend_reason']}" if b_rec else "",
                "base_level": b_rec["level"] if b_rec else "",
                "base_tg": b_rec["tg_default"] if b_rec else "",
                "exp1_event": e1_rec["event_key"] if e1_rec else "",
                "exp1_trend": f"{e1_rec['trend']}/{e1_rec['trend_reason']}" if e1_rec else "",
                "exp2_event": e2_rec["event_key"] if e2_rec else "",
                "exp2_trend": f"{e2_rec['trend']}/{e2_rec['trend_reason']}" if e2_rec else "",
                "exp2_level": e2_rec["level"] if e2_rec else "",
                "exp2_protected": e2_rec["protected_level"] if e2_rec else "",
                "exp2_is_internal": e2_rec["is_internal"] if e2_rec else "",
                "exp2_tg": e2_rec["tg_default"] if e2_rec else "",
                "close": (e2_rec or b_rec or e1_rec)["close"],
                "t5": (e2_rec or b_rec or e1_rec)["t5"],
                "t10": (e2_rec or b_rec or e1_rec)["t10"],
                "t20": (e2_rec or b_rec or e1_rec)["t20"],
            }
            if is_benchmark:
                benchmark_samples.append(sample_row)
            elif len(diff_samples) < 80:
                b_ek = b_rec["event_key"] if b_rec else ""
                e2_ek = e2_rec["event_key"] if e2_rec else ""
                e2_int = e2_rec["is_internal"] if e2_rec else None
                if b_ek != e2_ek or e2_int is True:
                    diff_samples.append(sample_row)

    return {
        "stats": stats,
        "diff_samples": diff_samples,
        "benchmark_samples": benchmark_samples,
    }


def _merge_bucket(dst: Dict[str, Any], src: Dict[str, Any]) -> None:
    dst["total"] += src["total"]
    for k, v in src["by_event_key"].items():
        dst["by_event_key"][k] = dst["by_event_key"].get(k, 0) + v
    dst["trade_grade_default"] += src["trade_grade_default"]
    dst["trade_grade_with_bos"] += src["trade_grade_with_bos"]
    dst["trade_grade_major_only"] += src["trade_grade_major_only"]
    dst["internal_count"] += src["internal_count"]
    dst["major_count"] += src["major_count"]
    for rk in ("ret_all", "ret_choch_major", "ret_choch_internal", "ret_tg_default"):
        for h in ("t5", "t10", "t20"):
            dst[rk][h].extend(src[rk][h])


def _summarize_rets(vals: List[float]) -> Tuple[int, Optional[float], Optional[float], Optional[float]]:
    n = len(vals)
    if n == 0:
        return 0, None, None, None
    s = sorted(vals)
    mean_v = sum(s) / n
    med_v = s[n // 2] if n % 2 == 1 else (s[n // 2 - 1] + s[n // 2]) / 2.0
    win_rate = sum(1 for x in s if x > 0) / n * 100.0
    return n, round(mean_v, 2), round(med_v, 2), round(win_rate, 2)


def _load_codes(db, start_date: str, end_date: str, max_codes: Optional[int], exclude_st: bool) -> List[str]:
    rows = db.execute(
        text(
            """
            SELECT code, MAX(name) AS nm
            FROM historical_quotes
            WHERE date >= :d0 AND date <= :d1
              AND high IS NOT NULL AND low IS NOT NULL AND close IS NOT NULL
            GROUP BY code
            ORDER BY code ASC
            """
        ),
        {"d0": start_date, "d1": end_date},
    ).fetchall()
    codes: List[str] = []
    for r in rows:
        c = str(r[0] or "").strip()
        nm = str(r[1] or "")
        if not c:
            continue
        if exclude_st and ("ST" in nm.upper() or "退" in nm):
            continue
        codes.append(c)
    if max_codes and len(codes) > max_codes:
        pinned = [c for c in PINNED_BENCHMARK_CODES if c in codes]
        step = max(1, len(codes) // max(1, max_codes - len(pinned)))
        sampled = codes[::step][: max(0, max_codes - len(pinned))]
        merged = list(dict.fromkeys(pinned + sampled))
        return merged
    return codes


def _load_batch_bars(
    db, codes: List[str], load_start: str, load_end: str
) -> List[Tuple[str, str, List[Dict[str, Any]]]]:
    q_stmt = text(
        """
        SELECT code, name, date, open, high, low, close, volume
        FROM historical_quotes
        WHERE code IN :codes AND date >= :d0 AND date <= :d1
          AND high IS NOT NULL AND low IS NOT NULL AND close IS NOT NULL
        ORDER BY code ASC, date ASC
        """
    ).bindparams(bindparam("codes", expanding=True))
    q_rows = db.execute(q_stmt, {"codes": codes, "d0": load_start, "d1": load_end}).fetchall()

    # 只读加载本地前复权因子（不触发网络）
    adj_map: Dict[str, Dict[str, float]] = {}
    try:
        a_stmt = text(
            """
            SELECT code, trade_date, adj_factor
            FROM stock_adj_factor
            WHERE code IN :codes AND trade_date >= :d0 AND trade_date <= :d1
              AND adj_factor IS NOT NULL
            """
        ).bindparams(bindparam("codes", expanding=True))
        for r in db.execute(a_stmt, {"codes": codes, "d0": load_start, "d1": load_end}).fetchall():
            adj_map.setdefault(str(r[0]), {})[_norm_date(r[1])] = float(r[2])
    except Exception:
        pass

    by_code: Dict[str, List[Dict[str, Any]]] = {}
    names: Dict[str, str] = {}
    for r in q_rows:
        c = str(r[0])
        if r[1]:
            names[c] = str(r[1])
        by_code.setdefault(c, []).append(
            {
                "date": _norm_date(r[2]),
                "open": float(r[3]) if r[3] is not None else float(r[6]),
                "high": float(r[4]),
                "low": float(r[5]),
                "close": float(r[6]),
                "volume": float(r[7]) if r[7] is not None else None,
            }
        )

    out: List[Tuple[str, str, List[Dict[str, Any]]]] = []
    for c in codes:
        raw_bars = by_code.get(c) or []
        if not raw_bars:
            continue
        fmap = adj_map.get(c)
        if fmap:
            try:
                qfq_bars, _ = apply_qfq_to_bars(raw_bars, fmap)
            except Exception:
                qfq_bars = raw_bars
        else:
            qfq_bars = raw_bars
        out.append((c, names.get(c, ""), qfq_bars))
    return out


def _write_reports(
    *,
    out_dir: Path,
    start_date: str,
    end_date: str,
    total_codes: int,
    elapsed_sec: float,
    agg_stats: Dict[str, Dict[str, Any]],
    benchmark_samples: List[Dict[str, Any]],
    diff_samples: List[Dict[str, Any]],
) -> Tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = f"{start_date}_{end_date}"
    md_path = out_dir / f"smc_v2_shadow_compare_{tag}.md"
    csv_path = out_dir / f"smc_v2_shadow_samples_{tag}.csv"

    # 写抽检 CSV
    all_samples = benchmark_samples + diff_samples[:60]
    fieldnames = [
        "code", "name", "trade_date", "close",
        "base_event", "base_trend", "base_level", "base_tg",
        "exp1_event", "exp1_trend",
        "exp2_event", "exp2_trend", "exp2_level", "exp2_protected", "exp2_is_internal", "exp2_tg",
        "t5", "t10", "t20",
    ]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for row in all_samples:
            w.writerow({k: row.get(k, "") for k in fieldnames})

    # 写 Markdown 报告
    lines: List[str] = [
        f"# SMC v2 新旧逻辑 Point-in-Time 影子对照报告（{start_date} ~ {end_date}）",
        "",
        f"- **标的数**：`{total_codes}` 只 A 股",
        f"- **执行耗时**：`{elapsed_sec:.1f}` 秒",
        f"- **样本明细 CSV**：`{csv_path.name}`",
        "",
        "## 1. 事件量级与交易级收录对照",
        "",
        "| 指标 | Baseline（现行） | Exp-1（阶段2A） | Exp-2（阶段2B） | Exp-2 vs Baseline |",
        "| :--- | ---: | ---: | ---: | ---: |",
    ]
    b, e1, e2 = agg_stats["baseline"], agg_stats["exp1"], agg_stats["exp2"]

    def _pct_delta(new_v: int, old_v: int) -> str:
        if old_v == 0:
            return "--"
        return f"{(new_v - old_v) / old_v * 100:+.1f}%"

    rows_tbl = [
        ("宽事件总触发", b["total"], e1["total"], e2["total"]),
        ("CHOCH · 看涨", b["by_event_key"]["choch_bullish"], e1["by_event_key"]["choch_bullish"], e2["by_event_key"]["choch_bullish"]),
        ("CHOCH · 看跌", b["by_event_key"]["choch_bearish"], e1["by_event_key"]["choch_bearish"], e2["by_event_key"]["choch_bearish"]),
        ("BOS · 看涨", b["by_event_key"]["bos_bullish"], e1["by_event_key"]["bos_bullish"], e2["by_event_key"]["bos_bullish"]),
        ("BOS · 看跌", b["by_event_key"]["bos_bearish"], e1["by_event_key"]["bos_bearish"], e2["by_event_key"]["bos_bearish"]),
        ("结构位移未确认", b["by_event_key"]["structure_shift_unconfirmed"], e1["by_event_key"]["structure_shift_unconfirmed"], e2["by_event_key"]["structure_shift_unconfirmed"]),
        ("**默认交易级 (S/A/B)**", b["trade_grade_default"], e1["trade_grade_default"], e2["trade_grade_default"]),
        ("默认交易级（仅主结构）", b["trade_grade_major_only"], e1["trade_grade_major_only"], e2["trade_grade_major_only"]),
        ("含 BOS 延续交易级 (S/A/B/C)", b["trade_grade_with_bos"], e1["trade_grade_with_bos"], e2["trade_grade_with_bos"]),
        ("Exp-2 内部结构 (`is_internal=True`)", 0, 0, e2["internal_count"]),
        ("Exp-2 主结构 (`is_internal=False`)", 0, 0, e2["major_count"]),
    ]
    for label, v0, v1, v2 in rows_tbl:
        lines.append(f"| {label} | {v0} | {v1} | {v2} | {_pct_delta(v2, v0)} |")

    lines.extend([
        "",
        "## 2. 触发后策略收益与胜率对照（按信号方向计收益）",
        "",
        "| 分组 | 口径 | 样本数(T+10) | T+5 均值 / 胜率 | T+10 均值 / 胜率 | T+20 均值 / 胜率 |",
        "| :--- | :--- | ---: | :---: | :---: | :---: |",
    ])
    for v_name, v_label in (("baseline", "Baseline"), ("exp1", "Exp-1"), ("exp2", "Exp-2")):
        st = agg_stats[v_name]
        for grp, grp_label in (
            ("ret_all", "全部宽事件"),
            ("ret_tg_default", "默认交易级(S/A/B)"),
            ("ret_choch_major", "主结构 CHOCH"),
            ("ret_choch_internal", "内部结构 CHOCH"),
        ):
            n5, m5, _, w5 = _summarize_rets(st[grp]["t5"])
            n10, m10, _, w10 = _summarize_rets(st[grp]["t10"])
            n20, m20, _, w20 = _summarize_rets(st[grp]["t20"])
            if n5 == 0 and n10 == 0 and n20 == 0:
                continue
            f5 = f"{m5:+.2f}% / {w5:.1f}%" if m5 is not None else "--"
            f10 = f"{m10:+.2f}% / {w10:.1f}%" if m10 is not None else "--"
            f20 = f"{m20:+.2f}% / {w20:.1f}%" if m20 is not None else "--"
            lines.append(f"| {grp_label} | {v_label} | {n10} | {f5} | {f10} | {f20} |")

    lines.extend([
        "",
        "## 3. 标杆样本核对（688291 金橙子等）",
        "",
        "| 代码 | 日期 | 收盘 | Baseline 事件 | Exp-1 事件 | Exp-2 事件 | 破位价 / 受保护位 | 内部? | T+10 |",
        "| :--- | :--- | ---: | :--- | :--- | :--- | :--- | :---: | ---: |",
    ])
    for r in benchmark_samples[-20:]:
        lines.append(
            f"| {r['code']} {r['name']} | {r['trade_date']} | {r['close']} | "
            f"{r['base_event'] or '--'} | {r['exp1_event'] or '--'} | {r['exp2_event'] or '--'} | "
            f"{r['exp2_level'] or r['base_level']} / {r['exp2_protected'] or '--'} | "
            f"{r['exp2_is_internal']} | {r['t10'] if r['t10'] is not None else '--'} |"
        )

    lines.extend([
        "",
        "## 4. 新旧分歧抽检样本（前 30 笔）",
        "",
        "| 代码 | 日期 | Baseline | Exp-2 | Exp-2 趋势原因 | 破位/受保护位 | 内部? | T+10 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :---: | ---: |",
    ])
    for r in diff_samples[:30]:
        lines.append(
            f"| {r['code']} {r['name']} | {r['trade_date']} | "
            f"{r['base_event'] or '--'} ({r['base_tg'] or '-'}) | "
            f"{r['exp2_event'] or '--'} ({r['exp2_tg'] or '-'}) | "
            f"{r['exp2_trend'] or '--'} | "
            f"{r['exp2_level'] or r['base_level']} / {r['exp2_protected'] or '--'} | "
            f"{r['exp2_is_internal']} | {r['t10'] if r['t10'] is not None else '--'} |"
        )

    md_path.write_text("\n".join(lines), encoding="utf-8")
    return md_path, csv_path


def main() -> None:
    parser = argparse.ArgumentParser(description="全 A 股 SMC v2 新旧逻辑 Point-in-Time 影子对照")
    parser.add_argument("--start-date", type=str, default=None, help="回测开始日 YYYY-MM-DD（默认近 2 年）")
    parser.add_argument("--end-date", type=str, default=None, help="回测结束日 YYYY-MM-DD（默认库内最新日）")
    parser.add_argument("--workers", type=int, default=4, help="并发进程数（阿里云建议 1~2）")
    parser.add_argument("--batch-size", type=int, default=200, help="单批股票数（防 OOM）")
    parser.add_argument("--max-codes", type=int, default=None, help="抽样股票上限（留空跑全 A 股）")
    parser.add_argument("--exclude-st", action="store_true", help="排除 ST / 退市股")
    parser.add_argument("--out-dir", type=str, default=str(ROOT / "reports"), help="报告输出目录")
    args = parser.parse_args()

    from backend_api.database import SessionLocal

    t0 = time.time()
    db = SessionLocal()
    try:
        latest = db.execute(text("SELECT MAX(date) FROM historical_quotes")).scalar()
        end_date = args.end_date or _norm_date(latest)
        end_d = date.fromisoformat(end_date)
        start_date = args.start_date or (end_d - timedelta(days=730)).isoformat()
        load_start = (date.fromisoformat(start_date) - timedelta(days=CALENDAR_BUFFER_DAYS)).isoformat()
        load_end = (end_d + timedelta(days=40)).isoformat()
        codes = _load_codes(db, start_date, end_date, args.max_codes, args.exclude_st)
    finally:
        try:
            db.close()
        except Exception:
            pass

    print(f"[shadow] 区间={start_date}~{end_date}, 标的数={len(codes)}, workers={args.workers}, batch={args.batch_size}")

    agg_stats = {v: _empty_bucket() for v in VARIANTS}
    benchmark_samples: List[Dict[str, Any]] = []
    diff_samples: List[Dict[str, Any]] = []

    bs = max(1, int(args.batch_size))
    workers = max(1, int(args.workers))
    executor = ProcessPoolExecutor(max_workers=workers) if workers > 1 else None
    try:
        for offset in range(0, len(codes), bs):
            batch_codes = codes[offset : offset + bs]
            db_b = SessionLocal()
            try:
                batch_data = _load_batch_bars(db_b, batch_codes, load_start, load_end)
            finally:
                try:
                    db_b.close()
                except Exception:
                    pass

            tasks = [(c, nm, bars, start_date, end_date) for c, nm, bars in batch_data]
            if not tasks:
                continue

            if executor is None or len(tasks) < 8:
                results = [_process_stock_chunk(tasks)]
            else:
                sub_sz = max(1, (len(tasks) + workers - 1) // workers)
                sub_chunks = [tasks[i : i + sub_sz] for i in range(0, len(tasks), sub_sz)]
                results = list(executor.map(_process_stock_chunk, sub_chunks))

            for r in results:
                for v in VARIANTS:
                    _merge_bucket(agg_stats[v], r["stats"][v])
                benchmark_samples.extend(r["benchmark_samples"])
                if len(diff_samples) < 200:
                    diff_samples.extend(r["diff_samples"])

            done = min(offset + bs, len(codes))
            print(
                f"[shadow] 进度 {done}/{len(codes)} ({done / max(1, len(codes)) * 100:.1f}%) "
                f"| base={agg_stats['baseline']['total']} exp1={agg_stats['exp1']['total']} exp2={agg_stats['exp2']['total']} "
                f"| 耗时={time.time() - t0:.1f}s",
                flush=True,
            )
    finally:
        if executor is not None:
            executor.shutdown(wait=True)

    elapsed = time.time() - t0
    md_path, csv_path = _write_reports(
        out_dir=Path(args.out_dir),
        start_date=start_date,
        end_date=end_date,
        total_codes=len(codes),
        elapsed_sec=elapsed,
        agg_stats=agg_stats,
        benchmark_samples=benchmark_samples,
        diff_samples=diff_samples,
    )
    print(f"[shadow] 完成！耗时={elapsed:.1f}s")
    print(f"[shadow] Markdown 报告: {md_path}")
    print(f"[shadow] 抽检样本 CSV : {csv_path}")


if __name__ == "__main__":
    main()
