# -*- coding: utf-8 -*-
"""指数（CN_IDX）、同花顺行业（CN_IND）、概念（CN_CON）2 年期 SMC 影子对照脚本（只读，不写库）。

对照三组口径（全部严格不复权 price_adjust='none'，按交易日 Point-in-Time 重算）：
  - Baseline (v1)：显式关闭全部 v2 开关
  - Exp-2 (v2 同参)：现行默认 v2 参数（守住一期 Q13 同参原则）
  - Exp-3 (低波动宽基候选)：仅针对低波动宽基/行业测试下调 MIN_DEPTH_PCT 与破位缓冲下限，
    并专门统计有效深度里「由百分比下限决定」与「由滚动 ATR 项决定」的天数占比。

用法示例：
  # 轻量标杆验证（6 只核心宽基 + 20 只同花顺行业，内存 < 50MB，约 10~20 秒）
  python scripts/shadow_compare_smc_index_board.py --start-date 2025-01-01 --end-date 2026-12-31 --benchmark-only

  # 全量指数 / 行业 / 概念 2 年影子对照
  python scripts/shadow_compare_smc_index_board.py --start-date 2025-01-01 --end-date 2026-12-31 --workers 4
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import bindparam, text

from backend_core.analysis.market_structure import (
    _label_hhhl,
    _trend_from_labels,
    analyze_market_structure,
)
from backend_core.analysis.smc_engine import (
    BOS_BREAK_FLOOR_PCT,
    _break_context_bias,
    _snapshot_last_event,
    detect_structure_events,
    parse_ohlc_bars,
)
from backend_core.analysis.smc_events.trade_grade import classify_trade_grade
from backend_core.analysis.swing_zigzag import (
    ATR_DEPTH_MULT,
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
BENCHMARK_INDICES = (
    "000001.SH",  # 上证综指
    "000300.SH",  # 沪深300
    "000016.SH",  # 上证50
    "399001.SZ",  # 深证成指
    "399006.SZ",  # 创业板指
    "000688.SH",  # 科创50
)
LOW_VOL_INDICES = frozenset({"000001.SH", "000300.SH", "000016.SH"})

QUOTE_META = {
    "CN_IDX": ("index_historical_quotes", "ts_code", "name", "trade_date", "vol"),
    "CN_IND": ("industry_board_historical_quotes", "board_code", "board_name", "trade_date", "volume"),
    "CN_CON": ("concept_board_historical_quotes", "board_code", "board_name", "trade_date", "volume"),
}


def _load_prod_env() -> None:
    try:
        from dotenv import load_dotenv
    except Exception:
        return
    for p in (Path("/opt/stock_quote/shared/.env"), ROOT / ".env"):
        if p.is_file():
            load_dotenv(p, override=False)


def _norm_date(v: Any) -> str:
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return str(v or "").strip()[:10]


def _forward_returns(bars: List[Dict[str, Any]], idx: int, direction: str) -> Dict[str, Optional[float]]:
    base_c = float(bars[idx]["close"])
    sign = 1.0 if direction == "bullish" else -1.0
    out: Dict[str, Optional[float]] = {}
    for h in (5, 10, 20):
        j = idx + h
        if j < len(bars) and base_c > 0:
            out[f"t{h}"] = round((float(bars[j]["close"]) / base_c - 1.0) * 100.0 * sign, 3)
        else:
            out[f"t{h}"] = None
    return out


def _empty_stat() -> Dict[str, Any]:
    return {
        "total": 0,
        "choch": 0,
        "bos": 0,
        "unconfirmed": 0,
        "tg_default": 0,
        "internal": 0,
        "major": 0,
        "ret_all": {"t5": [], "t10": [], "t20": []},
        "ret_tg": {"t5": [], "t10": [], "t20": []},
        "depth_floor_days": 0,
        "depth_atr_days": 0,
    }


def _summarize_rets(vals: List[float]) -> str:
    n = len(vals)
    if n == 0:
        return "--"
    mean_v = sum(vals) / n
    win_r = sum(1 for x in vals if x > 0) / n * 100.0
    return f"{mean_v:+.2f}% / {win_r:.1f}%"


def _run_variant_on_window(
    win_bars: List[Dict[str, Any]],
    td: str,
    variant: str,
    market_type: str,
    code: str,
) -> Tuple[Optional[Dict[str, Any]], Optional[bool]]:
    """返回 (当日事件记录或None, 有效深度是否由百分比下限决定)。"""
    parsed = _parse_bars(win_bars)
    if len(parsed) < 9:
        return None, None
    atr_series = wilder_atr_series(parsed)
    atr = atr_series[-1] if atr_series else wilder_atr(parsed)
    last_close = float(parsed[-1][3])

    # 统计当前窗口末日的有效深度主导项（百分比下限 vs ATR 项）
    if variant == "exp3":
        if market_type == "CN_IDX" and code in LOW_VOL_INDICES:
            min_pct = 0.015
            b_floor = 0.0025
        elif market_type == "CN_IND":
            min_pct = 0.018
            b_floor = 0.0035
        else:
            min_pct = MIN_DEPTH_PCT
            b_floor = BOS_BREAK_FLOOR_PCT
    else:
        min_pct = MIN_DEPTH_PCT
        b_floor = BOS_BREAK_FLOOR_PCT

    atr_pct = (ATR_DEPTH_MULT * float(atr) / last_close) if (atr and last_close > 0) else 0.0
    floor_dominant = min_pct >= atr_pct

    if variant == "baseline":
        ms = analyze_market_structure(
            win_bars,
            max_bars=LOOKBACK_BARS,
            align_trend_confirm=False,
            forbid_count_override_latest=False,
            split_mixed_legs=False,
            use_relative_zigzag=False,
            protected_swing_mode=False,
        )
        smc = ms.get("smc") or {}
        le = smc.get("last_event")
    elif variant == "exp2":
        ms = analyze_market_structure(
            win_bars,
            max_bars=LOOKBACK_BARS,
            align_trend_confirm=True,
            forbid_count_override_latest=True,
            split_mixed_legs=True,
            use_relative_zigzag=True,
            protected_swing_mode=True,
        )
        smc = ms.get("smc") or {}
        le = smc.get("last_event")
    else:
        # Exp-3：在 Exp-2 基础上按低波动分型调整 min_depth_pct 与破位缓冲下限
        depth = _depth_threshold(last_close, atr)
        pivots = find_fractal_pivots(parsed, left=DEFAULT_FRACTAL, right=DEFAULT_FRACTAL)
        pivots = _augment_with_window_extremes(parsed, pivots)
        zz = zigzag_from_fractals(
            pivots, depth=depth, min_depth_pct=min_pct, atr_series=atr_series
        )
        if len(zz) < 2:
            return None, floor_dominant
        labeled = _label_hhhl(
            [
                {
                    "index": int(z["index"]),
                    "kind": z["kind"],
                    "price": round(float(z["price"]), 2),
                    "date": z["date"],
                    "confirmed": True,
                }
                for z in zz
            ]
        )
        ohlc = parse_ohlc_bars(win_bars)
        events = detect_structure_events(
            ohlc,
            labeled,
            confirm_right=DEFAULT_FRACTAL,
            break_mult_up=1.0 + b_floor,
            break_mult_down=1.0 - b_floor,
            atr=atr,
            atr_series=atr_series,
            forbid_count_override_latest=True,
            split_mixed_legs=True,
            protected_swing_mode=True,
        )
        le = events[-1] if events else None
        if le is None and ohlc:
            last_idx = int(ohlc[-1]["index"])
            pts = [p for p in labeled if p.get("index") is not None and int(p["index"]) + DEFAULT_FRACTAL < last_idx]
            trend, tmeta = _trend_from_labels(pts, forbid_count_override_latest=True, split_mixed_legs=True)
            bias = _break_context_bias(trend, tmeta, split_mixed_legs=True)
            le = _snapshot_last_event(ohlc[-1], labeled, bias, atr=atr)
        ms = None
        smc = {}

    if not le or str(le.get("bar_date") or "")[:10] != td:
        return None, floor_dominant

    # 交易级粗判定（Exp-3 用相同 analyze_market_structure 获取 OB/FVG；或基于 excess_pct 门槛）
    if ms is None:
        ms = analyze_market_structure(win_bars, max_bars=LOOKBACK_BARS)
        smc = ms.get("smc") or {}
    obs = [b for b in (smc.get("order_blocks") or []) if b.get("status") == "active"]
    fvgs = [f for f in (smc.get("fvgs") or []) if f.get("status") in ("open", "partial")]
    nob = obs[0] if obs else None
    nfvg = fvgs[0] if fvgs else None
    row_g = {
        "code": code,
        "trade_date": td,
        "event_type": le.get("type") or "",
        "direction": le.get("direction") or "",
        "event_key": le.get("event_key") or "",
        "close": le.get("close"),
        "excess_pct": le.get("excess_pct"),
        "active_ob_count": len(obs),
        "open_fvg_count": len(fvgs),
        "nearest_ob_direction": nob.get("direction") if nob else None,
        "nearest_ob_low": nob.get("low") if nob else None,
        "nearest_ob_high": nob.get("high") if nob else None,
        "nearest_fvg_direction": nfvg.get("direction") if nfvg else None,
        "nearest_fvg_low": nfvg.get("low") if nfvg else None,
        "nearest_fvg_high": nfvg.get("high") if nfvg else None,
    }
    min_ex = 0.35 if (variant == "exp3" and market_type == "CN_IDX" and code in LOW_VOL_INDICES) else (
        0.5 if (variant == "exp3" and market_type == "CN_IND") else 0.8
    )
    tg, _ = classify_trade_grade(row_g, min_abs_excess_pct=min_ex, include_bos_continuation=False)
    return {
        "event_key": str(le.get("event_key") or ""),
        "event_type": str(le.get("type") or ""),
        "direction": str(le.get("direction") or ""),
        "level": le.get("level"),
        "close": le.get("close"),
        "excess_pct": le.get("excess_pct"),
        "is_internal": le.get("is_internal"),
        "protected_level": le.get("protected_level"),
        "tg": tg.get("trade_grade") if tg else None,
    }, floor_dominant


def _load_market_bars(
    db,
    market_type: str,
    load_start: str,
    load_end: str,
    only_codes: Optional[Sequence[str]] = None,
    max_codes: Optional[int] = None,
) -> List[Tuple[str, str, List[Dict[str, Any]]]]:
    tbl, ccol, ncol, dcol, vcol = QUOTE_META[market_type]
    where_extra = ""
    params: Dict[str, Any] = {"d0": load_start, "d1": load_end}
    if market_type == "CN_IND":
        where_extra += f" AND {ccol} LIKE '88%'"
    if only_codes:
        stmt = text(
            f"""
            SELECT {ccol}, {ncol}, {dcol}, open, high, low, close, {vcol}
            FROM {tbl}
            WHERE {ccol} IN :codes AND {dcol} >= :d0 AND {dcol} <= :d1
              AND high IS NOT NULL AND low IS NOT NULL AND close IS NOT NULL
            ORDER BY {ccol} ASC, {dcol} ASC
            """
        ).bindparams(bindparam("codes", expanding=True))
        rows = db.execute(stmt, {**params, "codes": list(only_codes)}).fetchall()
    else:
        rows = db.execute(
            text(
                f"""
                SELECT {ccol}, {ncol}, {dcol}, open, high, low, close, {vcol}
                FROM {tbl}
                WHERE {dcol} >= :d0 AND {dcol} <= :d1
                  AND high IS NOT NULL AND low IS NOT NULL AND close IS NOT NULL
                  {where_extra}
                ORDER BY {ccol} ASC, {dcol} ASC
                """
            ),
            params,
        ).fetchall()

    by_code: Dict[str, List[Dict[str, Any]]] = {}
    names: Dict[str, str] = {}
    for r in rows:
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
    codes = sorted(by_code.keys())
    if max_codes and len(codes) > max_codes:
        codes = codes[:max_codes]
    return [(c, names.get(c, ""), by_code[c]) for c in codes]


def main() -> None:
    parser = argparse.ArgumentParser(description="指数/同花顺行业/概念 SMC v2 影子对照")
    parser.add_argument("--start-date", type=str, default="2025-01-01")
    parser.add_argument("--end-date", type=str, default="2026-12-31")
    parser.add_argument("--benchmark-only", action="store_true", help="仅跑 6 只标杆宽基 + 20 只同花顺行业（极轻量，适合生产库只读体检）")
    parser.add_argument("--out-dir", type=str, default=str(ROOT / "reports"))
    args = parser.parse_args()

    _load_prod_env()
    from backend_api.database import SessionLocal

    t0 = time.time()
    load_start = (date.fromisoformat(args.start_date) - timedelta(days=CALENDAR_BUFFER_DAYS)).isoformat()
    load_end = (date.fromisoformat(args.end_date) + timedelta(days=40)).isoformat()

    markets = ("CN_IDX", "CN_IND") if args.benchmark_only else ("CN_IDX", "CN_IND", "CN_CON")
    db = SessionLocal()
    try:
        loaded: Dict[str, List[Tuple[str, str, List[Dict[str, Any]]]]] = {}
        for mkt in markets:
            if args.benchmark_only and mkt == "CN_IDX":
                loaded[mkt] = _load_market_bars(db, mkt, load_start, load_end, only_codes=BENCHMARK_INDICES)
            elif args.benchmark_only and mkt == "CN_IND":
                loaded[mkt] = _load_market_bars(db, mkt, load_start, load_end, max_codes=20)
            else:
                loaded[mkt] = _load_market_bars(db, mkt, load_start, load_end)
    finally:
        db.close()

    stats: Dict[str, Dict[str, Dict[str, Any]]] = {
        mkt: {v: _empty_stat() for v in ("baseline", "exp2", "exp3")} for mkt in markets
    }
    coverage_meta: Dict[str, Dict[str, int]] = {}
    bm_rows: List[Dict[str, Any]] = []

    for mkt in markets:
        items = loaded[mkt]
        short_cnt = sum(1 for _, _, b in items if len(b) < 60)
        full_cnt = sum(1 for _, _, b in items if len(b) >= 180)
        coverage_meta[mkt] = {"total": len(items), "ge_180": full_cnt, "lt_60": short_cnt}

        for code, name, bars in items:
            is_short = len(bars) < 60
            is_bm = mkt == "CN_IDX" and code in BENCHMARK_INDICES
            for idx, b in enumerate(bars):
                td = b["date"]
                if td < args.start_date or td > args.end_date:
                    continue
                win = bars[max(0, idx - LOOKBACK_BARS + 1) : idx + 1]
                if len(win) < 15:
                    continue

                day_res: Dict[str, Optional[Dict[str, Any]]] = {}
                for v in ("baseline", "exp2", "exp3"):
                    ev, floor_dom = _run_variant_on_window(win, td, v, mkt, code)
                    st = stats[mkt][v]
                    if floor_dom is True:
                        st["depth_floor_days"] += 1
                    elif floor_dom is False:
                        st["depth_atr_days"] += 1
                    day_res[v] = ev
                    if ev is None:
                        continue
                    st["total"] += 1
                    ek = ev["event_key"]
                    if ek == "structure_shift_unconfirmed":
                        st["unconfirmed"] += 1
                    elif ev["event_type"] == "choch":
                        st["choch"] += 1
                    else:
                        st["bos"] += 1
                    if ev["tg"] is not None:
                        st["tg_default"] += 1
                    if ev["is_internal"] is True:
                        st["internal"] += 1
                    elif ev["is_internal"] is False:
                        st["major"] += 1
                    if not is_short:
                        rets = _forward_returns(bars, idx, ev["direction"])
                        for h in ("t5", "t10", "t20"):
                            if rets[h] is not None:
                                st["ret_all"][h].append(rets[h])
                                if ev["tg"] is not None:
                                    st["ret_tg"][h].append(rets[h])

                if is_bm and any(day_res.values()):
                    ref = day_res["exp2"] or day_res["exp3"] or day_res["baseline"]
                    rets = _forward_returns(bars, idx, ref["direction"])
                    bm_rows.append(
                        {
                            "code": code,
                            "name": name,
                            "date": td,
                            "close": ref["close"],
                            "base": day_res["baseline"]["event_key"] if day_res["baseline"] else "--",
                            "exp2": day_res["exp2"]["event_key"] if day_res["exp2"] else "--",
                            "exp3": day_res["exp3"]["event_key"] if day_res["exp3"] else "--",
                            "exp2_int": day_res["exp2"]["is_internal"] if day_res["exp2"] else "",
                            "t10": rets["t10"],
                        }
                    )

    elapsed = time.time() - t0
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    mode_tag = "benchmark" if args.benchmark_only else "full"
    md_path = out_dir / f"smc_index_board_shadow_{mode_tag}_{args.start_date}_{args.end_date}.md"

    lines: List[str] = [
        f"# 指数与板块 SMC 影子对照报告（{mode_tag} · {args.start_date} ~ {args.end_date}）",
        "",
        f"- **耗时**：`{elapsed:.1f}s`",
        "",
        "## 1. 样本覆盖与有效深度主导项（百分比下限 vs 滚动 ATR）",
        "",
        "| 市场类型 | 标的总数 | 满180根 | <60根(不入2年胜率) | Exp-2 下限主导天数占比 | Exp-3 下限主导天数占比 |",
        "| :--- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for mkt in markets:
        cm = coverage_meta[mkt]
        s2, s3 = stats[mkt]["exp2"], stats[mkt]["exp3"]
        d2_tot = max(1, s2["depth_floor_days"] + s2["depth_atr_days"])
        d3_tot = max(1, s3["depth_floor_days"] + s3["depth_atr_days"])
        lines.append(
            f"| {mkt} | {cm['total']} | {cm['ge_180']} | {cm['lt_60']} | "
            f"{s2['depth_floor_days'] / d2_tot * 100:.1f}% | {s3['depth_floor_days'] / d3_tot * 100:.1f}% |"
        )

    lines.extend([
        "",
        "## 2. 三口径事件量级与收益对照",
        "",
        "| 市场 | 口径 | 宽事件 | CHOCH | BOS | 未确认 | 交易级(S/A/B) | 内部占比 | 宽事件 T+10 | 交易级 T+10 |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: |",
    ])
    for mkt in markets:
        for v in ("baseline", "exp2", "exp3"):
            st = stats[mkt][v]
            int_pct = f"{st['internal'] / max(1, st['internal'] + st['major']) * 100:.1f}%" if (st["internal"] + st["major"]) else "--"
            lines.append(
                f"| {mkt} | {v} | {st['total']} | {st['choch']} | {st['bos']} | {st['unconfirmed']} | "
                f"{st['tg_default']} | {int_pct} | {_summarize_rets(st['ret_all']['t10'])} | {_summarize_rets(st['ret_tg']['t10'])} |"
            )

    lines.extend([
        "",
        "## 3. 标杆宽基逐笔对照（最近 40 笔）",
        "",
        "| 指数 | 日期 | 收盘 | Baseline | Exp-2(同参) | Exp-3(低波) | Exp-2内部? | T+10 |",
        "| :--- | :--- | ---: | :--- | :--- | :--- | :---: | ---: |",
    ])
    for r in bm_rows[-40:]:
        lines.append(
            f"| {r['code']} {r['name']} | {r['date']} | {r['close']} | "
            f"{r['base']} | {r['exp2']} | {r['exp3']} | {r['exp2_int']} | {r['t10'] if r['t10'] is not None else '--'} |"
        )

    md_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"[index-board-shadow] 完成！耗时={elapsed:.1f}s | 报告={md_path}")


if __name__ == "__main__":
    main()
