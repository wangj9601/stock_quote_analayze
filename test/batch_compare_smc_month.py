# -*- coding: utf-8 -*-
"""近一个月 SMC 批量对照（自研 vs smartmoneyconcepts），只读不改生产逻辑。

输出（默认 exported_docs/smc_compare/）：
  - summary.json           汇总
  - events_compare.csv     逐条库内事件 vs 第三方是否同日同向命中
  - codes_compare.csv      逐股窗口内事件交集统计
  - report.md              可读摘要

用法（生产）::

    cd /opt/stock_quote/current
    /opt/stock_quote/run_prod.sh test/batch_compare_smc_month.py --days 31
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("batch_compare_smc_month")


def _require_third_party() -> None:
    try:
        import pandas  # noqa: F401
        from smartmoneyconcepts import smc  # noqa: F401
    except ImportError as e:
        raise SystemExit(
            "缺少 smartmoneyconcepts/pandas。请先在当前 venv 安装后再跑。\n"
            f"原始错误: {e}"
        ) from e


def _parse_day(text: str) -> str:
    return str(text or "").strip().replace("/", "-")[:10]


def _load_event_rows(db, start: str, end: str) -> List[Dict[str, Any]]:
    from sqlalchemy import text

    rows = db.execute(
        text(
            """
            SELECT code,
                   trade_date::text AS trade_date,
                   event_type,
                   direction,
                   event_key,
                   level,
                   close,
                   market_type,
                   period
            FROM smc_structure_events
            WHERE market_type = 'CN'
              AND period = 'daily'
              AND trade_date::text >= :start
              AND trade_date::text <= :end
            ORDER BY trade_date, code
            """
        ),
        {"start": start, "end": end},
    ).fetchall()
    out: List[Dict[str, Any]] = []
    for r in rows:
        out.append(
            {
                "code": str(r[0]).zfill(6) if str(r[0]).isdigit() else str(r[0]),
                "trade_date": str(r[1])[:10],
                "event_type": str(r[2] or "").lower(),
                "direction": str(r[3] or "").lower(),
                "event_key": r[4],
                "level": float(r[5]) if r[5] is not None else None,
                "close": float(r[6]) if r[6] is not None else None,
                "market_type": r[7],
                "period": r[8],
            }
        )
    return out


def _load_bars(db, code: str, end: str, lookback: int) -> List[Dict[str, Any]]:
    from sqlalchemy import text

    rows = db.execute(
        text(
            """
            SELECT CAST(date AS TEXT) AS d, open, high, low, close, volume
            FROM historical_quotes
            WHERE code = :code
              AND CAST(date AS TEXT) <= :end
              AND open IS NOT NULL AND high IS NOT NULL
              AND low IS NOT NULL AND close IS NOT NULL
            ORDER BY CAST(date AS TEXT) DESC
            LIMIT :lim
            """
        ),
        {"code": code, "end": end, "lim": max(60, int(lookback))},
    ).fetchall()
    bars: List[Dict[str, Any]] = []
    for r in reversed(rows):
        bars.append(
            {
                "date": str(r[0])[:10],
                "open": float(r[1]),
                "high": float(r[2]),
                "low": float(r[3]),
                "close": float(r[4]),
                "volume": float(r[5] or 0),
            }
        )
    return bars


def _compare_helpers():
    """加载同目录对照脚本中的只读辅助函数（不依赖 test 包导入）。"""
    import importlib.util

    path = Path(__file__).resolve().parent / "compare_smc_with_smartmoneyconcepts.py"
    spec = importlib.util.spec_from_file_location("compare_smc_with_smartmoneyconcepts", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载 {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _third_party_event_keys(
    bars: Sequence[Dict[str, Any]],
    *,
    swing_length: int,
    start: str,
    end: str,
    helpers: Any,
) -> Set[Tuple[str, str, str]]:
    third = helpers._run_third_party(bars, swing_length=swing_length)
    keys: Set[Tuple[str, str, str]] = set()
    for e in third.get("events") or []:
        d = str(e.get("date") or "")[:10]
        if d < start or d > end:
            continue
        keys.add((d, str(e.get("type") or "").lower(), str(e.get("direction") or "").lower()))
    return keys


def _ours_event_keys(
    bars: Sequence[Dict[str, Any]],
    *,
    start: str,
    end: str,
    helpers: Any,
) -> Set[Tuple[str, str, str]]:
    ours_full = helpers._run_ours(bars)
    smc = ours_full.get("smc") or {}
    keys: Set[Tuple[str, str, str]] = set()
    for e in helpers._ours_events(smc if isinstance(smc, dict) else {}):
        d = str(e.get("date") or "")[:10]
        if d < start or d > end:
            continue
        keys.add((d, str(e.get("type") or "").lower(), str(e.get("direction") or "").lower()))
    return keys


def _write_csv(path: Path, fieldnames: Sequence[str], rows: Sequence[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(fieldnames), extrasaction="ignore")
        w.writeheader()
        for row in rows:
            w.writerow(row)


def _write_report_md(path: Path, summary: Dict[str, Any]) -> None:
    lines = [
        "# SMC 近一个月对照报告（自研 vs smartmoneyconcepts）",
        "",
        f"- 生成时间：`{summary.get('generated_at')}`",
        f"- 区间：`{summary.get('start')}` ~ `{summary.get('end')}`",
        f"- 库内日线事件：`{summary.get('db_event_count')}`",
        f"- 涉及股票：`{summary.get('code_count')}`",
        f"- 成功对照股票：`{summary.get('compared_codes')}`",
        f"- 失败/跳过：`{summary.get('failed_codes')}`",
        f"- swing_length：`{summary.get('swing_length')}`",
        f"- lookback bars：`{summary.get('lookback')}`",
        "",
        "## 库内事件命中第三方（同日+类型+方向）",
        "",
        f"- 命中：`{summary.get('db_hit_third')}`",
        f"- 未命中：`{summary.get('db_miss_third')}`",
        f"- 命中率：`{summary.get('db_hit_rate')}`",
        "",
        "## 说明",
        "",
        "- 只读对照，**未**写入 `smc_structure_events`，**未**改生产 SMC 逻辑。",
        "- 两边摆动点定义不同，不一致是预期；本报告用于口径差异分析。",
        "- 明细见同目录 `events_compare.csv`、`codes_compare.csv`、`summary.json`。",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="近一个月 SMC 批量对照")
    parser.add_argument("--days", type=int, default=31, help="日历天数（默认 31≈一个月）")
    parser.add_argument("--start", help="起始日 YYYY-MM-DD（优先于 --days）")
    parser.add_argument("--end", help="结束日 YYYY-MM-DD（默认今天）")
    parser.add_argument("--swing-length", type=int, default=5)
    parser.add_argument("--lookback", type=int, default=180)
    parser.add_argument(
        "--out-dir",
        default="",
        help="输出目录（默认 exported_docs/smc_compare/<stamp>）",
    )
    parser.add_argument("--limit-codes", type=int, default=0, help="最多对照 N 只股票（0=不限）")
    parser.add_argument("--workers", type=int, default=4, help="并行线程数（默认 4）")
    args = parser.parse_args(list(argv) if argv is not None else None)

    _require_third_party()

    end = _parse_day(args.end) if args.end else date.today().isoformat()
    if args.start:
        start = _parse_day(args.start)
    else:
        start = (date.fromisoformat(end) - timedelta(days=max(1, int(args.days)))).isoformat()

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = Path(args.out_dir) if args.out_dir else (ROOT / "exported_docs" / "smc_compare" / stamp)
    out_dir.mkdir(parents=True, exist_ok=True)

    from backend_core.database.db import SessionLocal

    db = SessionLocal()
    try:
        events = _load_event_rows(db, start, end)
    finally:
        db.close()

    codes = sorted({e["code"] for e in events})
    if args.limit_codes and args.limit_codes > 0:
        codes = codes[: int(args.limit_codes)]
    logger.info(
        "区间 %s..%s 库内事件=%s 股票=%s workers=%s out=%s",
        start,
        end,
        len(events),
        len(codes),
        args.workers,
        out_dir,
    )

    helpers = _compare_helpers()
    third_by_code: Dict[str, Set[Tuple[str, str, str]]] = {}
    code_rows: List[Dict[str, Any]] = []
    failed = 0
    code_set = set(codes)
    workers = max(1, int(args.workers))

    def _one(code: str) -> Dict[str, Any]:
        local = SessionLocal()
        try:
            bars = _load_bars(local, code, end, args.lookback)
            if len(bars) < 40:
                return {
                    "code": code,
                    "bars": len(bars),
                    "status": "skip_short_bars",
                    "ours_events": 0,
                    "third_events": 0,
                    "intersection": 0,
                    "only_ours": 0,
                    "only_third": 0,
                    "third_keys": [],
                }
            ours_keys = _ours_event_keys(
                bars, start=start, end=end, helpers=helpers
            )
            third_keys = _third_party_event_keys(
                bars,
                swing_length=int(args.swing_length),
                start=start,
                end=end,
                helpers=helpers,
            )
            inter = ours_keys & third_keys
            return {
                "code": code,
                "bars": len(bars),
                "status": "ok",
                "ours_events": len(ours_keys),
                "third_events": len(third_keys),
                "intersection": len(inter),
                "only_ours": len(ours_keys - third_keys),
                "only_third": len(third_keys - ours_keys),
                "third_keys": [list(k) for k in third_keys],
            }
        except Exception as e:  # noqa: BLE001
            return {
                "code": code,
                "bars": 0,
                "status": f"error:{e}",
                "ours_events": 0,
                "third_events": 0,
                "intersection": 0,
                "only_ours": 0,
                "only_third": 0,
                "third_keys": [],
            }
        finally:
            local.close()

    done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_one, c): c for c in codes}
        for fut in as_completed(futs):
            row = fut.result()
            done += 1
            keys_raw = row.pop("third_keys", []) or []
            if row.get("status") == "ok":
                third_by_code[row["code"]] = {
                    (str(k[0]), str(k[1]), str(k[2])) for k in keys_raw
                }
            else:
                failed += 1
            code_rows.append(row)
            if done % 50 == 0 or done == len(codes):
                logger.info("进度 %s/%s failed=%s", done, len(codes), failed)
    code_rows.sort(key=lambda r: r.get("code") or "")

    event_rows: List[Dict[str, Any]] = []
    hit = 0
    miss = 0
    for ev in events:
        if ev["code"] not in code_set:
            continue
        key = (ev["trade_date"], ev["event_type"], ev["direction"])
        third_keys = third_by_code.get(ev["code"]) or set()
        matched = key in third_keys
        if matched:
            hit += 1
        else:
            miss += 1
        event_rows.append(
            {
                "code": ev["code"],
                "trade_date": ev["trade_date"],
                "event_type": ev["event_type"],
                "direction": ev["direction"],
                "event_key": ev["event_key"],
                "level": ev["level"],
                "close": ev["close"],
                "third_party_hit": "Y" if matched else "N",
            }
        )

    compared_ok = sum(1 for r in code_rows if r["status"] == "ok")
    total_eval = hit + miss
    summary = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "start": start,
        "end": end,
        "swing_length": int(args.swing_length),
        "lookback": int(args.lookback),
        "db_event_count": len(events),
        "code_count": len(codes),
        "compared_codes": compared_ok,
        "failed_codes": failed,
        "db_events_evaluated": total_eval,
        "db_hit_third": hit,
        "db_miss_third": miss,
        "db_hit_rate": (round(hit / total_eval, 4) if total_eval else None),
        "out_dir": str(out_dir),
        "caveat": (
            "自研=分形 ZigZag+ATR 缓冲；第三方=swing_length 窗口。"
            "不一致为预期，仅作口径对照。"
        ),
    }

    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    _write_csv(
        out_dir / "events_compare.csv",
        [
            "code",
            "trade_date",
            "event_type",
            "direction",
            "event_key",
            "level",
            "close",
            "third_party_hit",
        ],
        event_rows,
    )
    _write_csv(
        out_dir / "codes_compare.csv",
        [
            "code",
            "bars",
            "status",
            "ours_events",
            "third_events",
            "intersection",
            "only_ours",
            "only_third",
        ],
        code_rows,
    )
    _write_report_md(out_dir / "report.md", summary)
    logger.info(
        "完成 hit=%s miss=%s rate=%s -> %s",
        hit,
        miss,
        summary["db_hit_rate"],
        out_dir,
    )
    print(json.dumps({"success": True, **summary}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
