# -*- coding: utf-8 -*-
"""CUPB（带柄杯底）离线胜率回测与阈值校准脚本。

从 PostgreSQL 的 cupb_signal_trace 读取历史已确认（confirmed）信号，
结合后续日线行情计算持有 5/10/20/60 个交易日的：
- 胜率（收益 > 0 占比）
- 平均收益 / 中位收益
- 平均最大回撤（相对确认日收盘价）
- 破位率（期间最低价跌破柄低 handle_low_price 占比）

按以下维度分桶统计，辅助校准阈值：
- grade（A/B/C）
- volume_score（0~4）
- extended_pivot（买点内 ≤5% vs 已远离 >5%）
- cup_depth_pct 分桶
- handle_retrace_pct 分桶

示例：
    python scripts/backtest_cupb.py --start-date 2025-01-01 --end-date 2026-12-01
    python scripts/backtest_cupb.py --config-id 1 --horizons 5,10,20,60 --out-csv artifacts/cupb_bt.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _to_float(v: Any) -> Optional[float]:
    if v is None or v == "":
        return None
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def _bar_date(bar: Dict[str, Any]) -> str:
    raw = bar.get("date") if bar.get("date") is not None else bar.get("trade_date")
    return str(raw or "")[:10]


def _bucket_cup_depth(depth_pct: Optional[float]) -> str:
    if depth_pct is None:
        return "unknown"
    if depth_pct < 12:
        return "<12%"
    if depth_pct < 25:
        return "12-25%"
    if depth_pct <= 33:
        return "25-33%"
    if depth_pct <= 45:
        return "33-45%"
    return ">45%"


def _bucket_handle_retrace(retrace_pct: Optional[float]) -> str:
    if retrace_pct is None:
        return "unknown"
    if retrace_pct < 15:
        return "<15%"
    if retrace_pct < 30:
        return "15-30%"
    if retrace_pct <= 45:
        return "30-45%"
    return ">45%"


def _bucket_pivot(sig: Dict[str, Any]) -> str:
    ext = sig.get("extended_pivot")
    if ext is True:
        return "extended(>5%)"
    if ext is False:
        return "in_pivot(<=5%)"
    dist = _to_float(sig.get("dist_to_rim_pct"))
    if dist is None:
        return "unknown"
    return "extended(>5%)" if dist > 5.0 else "in_pivot(<=5%)"


def deduplicate_signals(
    signals: Sequence[Dict[str, Any]],
    *,
    dedup_days: int = 20,
) -> List[Dict[str, Any]]:
    """对同一只股票在 dedup_days 个自然日内重复出现的确认信号去重，保留最早一条。"""
    if dedup_days <= 0:
        return list(signals)
    ordered = sorted(
        signals,
        key=lambda r: (
            str(r.get("code") or ""),
            str(r.get("confirm_date") or r.get("trade_date") or ""),
            str(r.get("trade_date") or ""),
        ),
    )
    kept: List[Dict[str, Any]] = []
    last_dt_by_code: Dict[str, datetime] = {}
    for s in ordered:
        code = str(s.get("code") or "")
        anchor = str(s.get("confirm_date") or s.get("trade_date") or "")[:10]
        if not code or not anchor:
            continue
        try:
            dt = datetime.strptime(anchor, "%Y-%m-%d")
        except ValueError:
            continue
        prev = last_dt_by_code.get(code)
        if prev is not None and (dt - prev).days < dedup_days:
            continue
        last_dt_by_code[code] = dt
        kept.append(s)
    return kept


def evaluate_signal_returns(
    signal: Dict[str, Any],
    bars_asc: Sequence[Dict[str, Any]],
    *,
    horizons: Sequence[int] = (5, 10, 20, 60),
) -> Optional[Dict[str, Any]]:
    """计算单条已确认信号在后续各持有期的收益、最大回撤与破柄低标记。"""
    entry_date = str(signal.get("confirm_date") or signal.get("trade_date") or "")[:10]
    if not entry_date or not bars_asc:
        return None

    idx: Optional[int] = None
    for i, b in enumerate(bars_asc):
        d = _bar_date(b)
        if d >= entry_date:
            idx = i
            break
    if idx is None:
        return None

    entry_close = _to_float(bars_asc[idx].get("close"))
    if entry_close is None or entry_close <= 0:
        return None

    handle_low = _to_float(signal.get("handle_low_price"))
    rim = _to_float(signal.get("rim"))
    dist_to_rim_pct = _to_float(signal.get("dist_to_rim_pct"))
    if dist_to_rim_pct is None and rim and rim > 0:
        dist_to_rim_pct = round((entry_close / rim - 1.0) * 100.0, 2)

    out: Dict[str, Any] = {
        "code": str(signal.get("code") or ""),
        "name": str(signal.get("name") or ""),
        "trade_date": str(signal.get("trade_date") or "")[:10],
        "confirm_date": entry_date,
        "entry_date": _bar_date(bars_asc[idx]),
        "entry_close": round(entry_close, 4),
        "grade": str(signal.get("grade") or "unknown").upper(),
        "volume_score": signal.get("volume_score"),
        "cup_depth_pct": _to_float(signal.get("cup_depth_pct")),
        "handle_retrace_pct": _to_float(signal.get("handle_retrace_pct")),
        "rim": rim,
        "handle_low_price": handle_low,
        "dist_to_rim_pct": dist_to_rim_pct,
        "extended_pivot": signal.get("extended_pivot"),
    }

    for h in horizons:
        end_i = idx + int(h)
        if end_i >= len(bars_asc):
            out[f"ret_{h}d"] = None
            out[f"mdd_{h}d"] = None
            out[f"break_handle_{h}d"] = None
            continue
        future = bars_asc[idx + 1 : end_i + 1]
        exit_close = _to_float(future[-1].get("close"))
        if exit_close is None or exit_close <= 0:
            out[f"ret_{h}d"] = None
            out[f"mdd_{h}d"] = None
            out[f"break_handle_{h}d"] = None
            continue

        ret_pct = (exit_close / entry_close - 1.0) * 100.0
        min_low = min(
            (_to_float(b.get("low")) or _to_float(b.get("close")) or entry_close)
            for b in future
        )
        mdd_pct = min(0.0, (min_low / entry_close - 1.0) * 100.0)
        break_handle = (handle_low is not None and min_low < handle_low)

        out[f"ret_{h}d"] = round(ret_pct, 2)
        out[f"mdd_{h}d"] = round(mdd_pct, 2)
        out[f"break_handle_{h}d"] = break_handle

    return out


def summarize_buckets(
    records: Sequence[Dict[str, Any]],
    *,
    key_fn: Callable[[Dict[str, Any]], str],
    horizons: Sequence[int] = (5, 10, 20, 60),
) -> List[Dict[str, Any]]:
    groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in records:
        groups[str(key_fn(r))].append(r)

    summary: List[Dict[str, Any]] = []
    for bucket in sorted(groups.keys()):
        items = groups[bucket]
        row: Dict[str, Any] = {"bucket": bucket, "total": len(items)}
        for h in horizons:
            rets = [r[f"ret_{h}d"] for r in items if r.get(f"ret_{h}d") is not None]
            mdds = [r[f"mdd_{h}d"] for r in items if r.get(f"mdd_{h}d") is not None]
            brks = [r[f"break_handle_{h}d"] for r in items if r.get(f"break_handle_{h}d") is not None]
            n = len(rets)
            row[f"n_{h}d"] = n
            if n:
                row[f"win_{h}d"] = round(sum(1 for x in rets if x > 0) / n * 100.0, 1)
                row[f"avg_ret_{h}d"] = round(sum(rets) / n, 2)
                row[f"med_ret_{h}d"] = round(statistics.median(rets), 2)
                row[f"avg_mdd_{h}d"] = round(sum(mdds) / len(mdds), 2) if mdds else None
                row[f"brk_rate_{h}d"] = round(sum(1 for b in brks if b) / len(brks) * 100.0, 1) if brks else None
            else:
                row[f"win_{h}d"] = None
                row[f"avg_ret_{h}d"] = None
                row[f"med_ret_{h}d"] = None
                row[f"avg_mdd_{h}d"] = None
                row[f"brk_rate_{h}d"] = None
        summary.append(row)
    return summary


def _print_table(title: str, rows: Sequence[Dict[str, Any]], horizons: Sequence[int]) -> None:
    print(f"\n=== {title} ===")
    if not rows:
        print("（无样本）")
        return
    cols = ["bucket", "total"]
    for h in horizons:
        cols.extend([f"n_{h}d", f"win_{h}d", f"avg_ret_{h}d", f"med_ret_{h}d", f"avg_mdd_{h}d", f"brk_rate_{h}d"])
    header = " | ".join(f"{c:>13}" if i > 0 else f"{c:<16}" for i, c in enumerate(cols))
    print(header)
    print("-" * len(header))
    for r in rows:
        parts = []
        for i, c in enumerate(cols):
            val = r.get(c)
            txt = "—" if val is None else str(val)
            parts.append(f"{txt:>13}" if i > 0 else f"{txt:<16}")
        print(" | ".join(parts))


def _load_confirmed_signals(
    db,
    *,
    start_date: Optional[str],
    end_date: Optional[str],
    config_id: Optional[int],
) -> List[Dict[str, Any]]:
    from backend_api.models import CupbSignalTrace

    q = db.query(CupbSignalTrace).filter(CupbSignalTrace.status == "confirmed")
    if start_date:
        d0 = datetime.strptime(start_date[:10], "%Y-%m-%d").date()
        q = q.filter(CupbSignalTrace.trade_date >= d0)
    if end_date:
        d1 = datetime.strptime(end_date[:10], "%Y-%m-%d").date()
        q = q.filter(CupbSignalTrace.trade_date <= d1)
    if config_id is not None:
        q = q.filter(CupbSignalTrace.config_id == int(config_id))

    out: List[Dict[str, Any]] = []
    for r in q.all():
        detail = r.detail or {}
        out.append(
            {
                "code": str(r.code),
                "name": r.name or "",
                "trade_date": r.trade_date.isoformat() if r.trade_date else "",
                "confirm_date": r.confirm_date,
                "rim": r.rim,
                "handle_low_price": r.handle_low_price,
                "cup_depth_pct": r.cup_depth_pct,
                "handle_retrace_pct": r.handle_retrace_pct,
                "grade": detail.get("grade"),
                "volume_score": detail.get("volume_score"),
                "dist_to_rim_pct": detail.get("dist_to_rim_pct"),
                "extended_pivot": detail.get("extended_pivot"),
            }
        )
    return out


def _load_forward_bars(
    db,
    codes: Iterable[str],
    *,
    max_horizon: int,
    price_adjust: str,
) -> Dict[str, List[Dict[str, Any]]]:
    from sqlalchemy import text
    from backend_core.analysis.chart_patterns.scanner import apply_qfq_to_code_bars

    code_list = sorted({str(c).strip() for c in codes if c})
    if not code_list:
        return {}

    sql = text(
        """
        SELECT code, date, open, high, low, close, volume
        FROM historical_quotes
        WHERE code = ANY(:codes)
        ORDER BY code ASC, date ASC
        """
    )
    rows = db.execute(sql, {"codes": code_list}).fetchall()
    by_code: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_code[str(row[0])].append(
            {
                "date": row[1].isoformat() if hasattr(row[1], "isoformat") else str(row[1])[:10],
                "open": row[2],
                "high": row[3],
                "low": row[4],
                "close": row[5],
                "volume": row[6],
            }
        )

    if price_adjust == "qfq":
        for code in list(by_code.keys()):
            try:
                adj, _ = apply_qfq_to_code_bars(db, code, by_code[code])
                by_code[code] = adj
            except Exception:
                pass
    _ = max_horizon
    return by_code


def _write_csv(path: str, records: Sequence[Dict[str, Any]]) -> None:
    if not records:
        return
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(records[0].keys())
    with out_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)
    print(f"\n明细已导出: {out_path}")


def _write_json(path: str, payload: Dict[str, Any]) -> None:
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"汇总已导出: {out_path}")


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="CUPB 离线胜率回测与阈值校准脚本")
    p.add_argument("--start-date", default=None, help="信号起始日 YYYY-MM-DD")
    p.add_argument("--end-date", default=None, help="信号结束日 YYYY-MM-DD")
    p.add_argument("--config-id", type=int, default=None, help="策略配置版本 ID")
    p.add_argument("--horizons", default="5,10,20,60", help="持有交易日数，逗号分隔")
    p.add_argument("--dedup-days", type=int, default=20, help="同股去重自然日窗口，0=不去重")
    p.add_argument("--price-adjust", choices=("none", "qfq"), default="none", help="行情复权口径")
    p.add_argument("--out-csv", default=None, help="导出逐笔明细 CSV 路径")
    p.add_argument("--out-json", default=None, help="导出汇总统计 JSON 路径")
    return p.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    horizons: Tuple[int, ...] = tuple(
        sorted({int(x.strip()) for x in str(args.horizons).split(",") if x.strip()})
    )
    if not horizons:
        raise SystemExit("horizons 不能为空")

    from backend_api.database import SessionLocal

    db = SessionLocal()
    try:
        raw_signals = _load_confirmed_signals(
            db,
            start_date=args.start_date,
            end_date=args.end_date,
            config_id=args.config_id,
        )
        deduped = deduplicate_signals(raw_signals, dedup_days=args.dedup_days)
        print(
            f"读取已确认信号 {len(raw_signals)} 条，去重({args.dedup_days}d)后 {len(deduped)} 条"
        )
        if not deduped:
            return 0

        bars_by_code = _load_forward_bars(
            db,
            [s["code"] for s in deduped],
            max_horizon=max(horizons),
            price_adjust=args.price_adjust,
        )
        records: List[Dict[str, Any]] = []
        for sig in deduped:
            res = evaluate_signal_returns(
                sig, bars_by_code.get(sig["code"]) or [], horizons=horizons
            )
            if res:
                records.append(res)
        print(f"有效可回测样本: {len(records)} 条")
    finally:
        db.close()

    dimensions: List[Tuple[str, Callable[[Dict[str, Any]], str]]] = [
        ("总体 (ALL)", lambda _r: "ALL"),
        ("按等级 (grade)", lambda r: str(r.get("grade") or "unknown")),
        ("按量价分 (volume_score)", lambda r: str(r.get("volume_score")) if r.get("volume_score") is not None else "unknown"),
        ("按买点偏离度 (pivot)", _bucket_pivot),
        ("按杯深 (cup_depth_pct)", lambda r: _bucket_cup_depth(_to_float(r.get("cup_depth_pct")))),
        ("按柄回撤 (handle_retrace_pct)", lambda r: _bucket_handle_retrace(_to_float(r.get("handle_retrace_pct")))),
    ]

    summary_payload: Dict[str, Any] = {
        "meta": {
            "start_date": args.start_date,
            "end_date": args.end_date,
            "config_id": args.config_id,
            "horizons": list(horizons),
            "dedup_days": args.dedup_days,
            "price_adjust": args.price_adjust,
            "sample_count": len(records),
        },
        "dimensions": {},
    }
    for title, fn in dimensions:
        rows = summarize_buckets(records, key_fn=fn, horizons=horizons)
        summary_payload["dimensions"][title] = rows
        _print_table(title, rows, horizons)

    if args.out_csv:
        _write_csv(args.out_csv, records)
    if args.out_json:
        _write_json(args.out_json, summary_payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
