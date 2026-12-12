# -*- coding: utf-8 -*-
"""导出交易级 SMC 候选（只读过滤，不改宽事件表）。

用法::

    cd /opt/stock_quote/current
    /opt/stock_quote/run_prod.sh test/export_smc_trade_grade.py --days 31
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="导出交易级 SMC")
    parser.add_argument("--days", type=int, default=31)
    parser.add_argument("--start")
    parser.add_argument("--end")
    parser.add_argument("--min-excess", type=float, default=0.8)
    parser.add_argument(
        "--include-bos",
        action="store_true",
        help="纳入 BOS+同向OB（等级 C；默认关闭）",
    )
    parser.add_argument("--out-dir", default="")
    parser.add_argument("--exclude-st", action="store_true", default=True)
    parser.add_argument("--include-st", action="store_true", help="不过滤 ST")
    args = parser.parse_args(list(argv) if argv is not None else None)

    end = (args.end or date.today().isoformat())[:10]
    start = (args.start or (date.fromisoformat(end) - timedelta(days=max(1, args.days))).isoformat())[
        :10
    ]
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = (
        Path(args.out_dir)
        if args.out_dir
        else (ROOT / "exported_docs" / "smc_trade_grade" / stamp)
    )
    out_dir.mkdir(parents=True, exist_ok=True)

    from backend_core.analysis.smc_events.storage import export_smc_events_rows
    from backend_core.database.db import SessionLocal

    exclude_st = not bool(args.include_st)
    db = SessionLocal()
    try:
        rows = export_smc_events_rows(
            db,
            start_date=start,
            end_date=end,
            trade_grade=True,
            min_abs_excess_pct=float(args.min_excess),
            include_bos_continuation=bool(args.include_bos),
            exclude_st=exclude_st,
            market_type="CN",
            period="daily",
            limit=10000,
        )
    finally:
        db.close()

    # 宽事件对照计数（同区间，不过滤交易级）
    db = SessionLocal()
    try:
        wide = export_smc_events_rows(
            db,
            start_date=start,
            end_date=end,
            trade_grade=False,
            exclude_st=exclude_st,
            market_type="CN",
            period="daily",
            limit=10000,
        )
    finally:
        db.close()

    by_grade = Counter(str(r.get("trade_grade") or "") for r in rows)
    by_side = Counter(str(r.get("trade_side") or "") for r in rows)
    by_key = Counter(str(r.get("event_key") or "") for r in rows)

    summary: Dict[str, Any] = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "start": start,
        "end": end,
        "min_abs_excess_pct": float(args.min_excess),
        "include_bos_continuation": bool(args.include_bos),
        "exclude_st": exclude_st,
        "wide_event_count": len(wide),
        "trade_grade_count": len(rows),
        "compression_ratio": (
            round(len(rows) / len(wide), 4) if wide else None
        ),
        "by_grade": dict(by_grade),
        "by_side": dict(by_side),
        "by_event_key": dict(by_key),
        "out_dir": str(out_dir),
        "rules": {
            "exclude": ["structure_shift_unconfirmed"],
            "grades": {
                "A": "CHOCH + 同向活跃 OB（默认开）",
                "B": "CHOCH + 同向未补 FVG（默认开）",
                "C": "BOS + 同向活跃 OB（默认关，--include-bos）",
            },
            "note": "不自动下单；价区仅供观察/人工确认。",
        },
    }

    fields = [
        "trade_date",
        "code",
        "name",
        "event_key",
        "event_key_label",
        "direction",
        "trade_grade",
        "trade_side",
        "trade_side_label",
        "excess_pct",
        "level",
        "close",
        "trade_zone_kind",
        "trade_zone_low",
        "trade_zone_high",
        "trade_hint",
        "smc_summary",
    ]
    csv_path = out_dir / "trade_grade_events.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)

    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    md = [
        "# 交易级 SMC 导出",
        "",
        f"- 区间：`{start}` ~ `{end}`",
        f"- 宽事件：`{len(wide)}` → 交易级：`{len(rows)}`"
        + (
            f"（压缩至 {summary['compression_ratio']:.1%}）"
            if summary["compression_ratio"] is not None
            else ""
        ),
        f"- 超幅下限：`{args.min_excess}%`",
        f"- 等级分布：`{dict(by_grade)}`",
        f"- 方向分布：`{dict(by_side)}`",
        "",
        "## 规则",
        "",
        "- 排除 `structure_shift_unconfirmed`",
        "- A：CHOCH + 同向活跃 OB",
        "- B：CHOCH + 同向未补 FVG",
        "- C：BOS + 同向活跃 OB",
        "- 不自动下单，价区仅供交易观察/人工确认",
        "",
        f"明细：`{csv_path.name}`",
        "",
    ]
    (out_dir / "report.md").write_text("\n".join(md), encoding="utf-8")
    print(json.dumps({"success": True, **summary}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
