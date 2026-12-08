# -*- coding: utf-8 -*-
"""重算结构资金清单：单日 / 按月 / 按年 / 自定义区间。

示例（在仓库根或 current 目录）:
  python test\\rerun_structure_ideas_today.py
  python test\\rerun_structure_ideas_today.py --asof 2026-12-08
  python test\\rerun_structure_ideas_today.py --month 2026-12
  python test\\rerun_structure_ideas_today.py --year 2026
  python test\\rerun_structure_ideas_today.py --start 2026-11-01 --end 2026-12-08
"""

from __future__ import annotations

import argparse
import calendar
import json
import sys
import time
from pathlib import Path


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="重算结构资金清单（单日/月/年/区间）")
    parser.add_argument("--asof", default="", help="单日 YYYY-MM-DD；不填其它范围时默认最近交易日")
    parser.add_argument("--month", default="", help="整月 YYYY-MM，例如 2026-12")
    parser.add_argument("--year", default="", help="整年 YYYY，例如 2026")
    parser.add_argument("--start", default="", help="起始日 YYYY-MM-DD（需同时给 --end）")
    parser.add_argument("--end", default="", help="结束日 YYYY-MM-DD（需同时给 --start）")
    parser.add_argument(
        "--progress",
        default="",
        help="可选：已完成日期清单文件，断点续跑时跳过其中日期",
    )
    return parser.parse_args()


def _resolve_range(args: argparse.Namespace) -> tuple[str | None, str | None]:
    """返回 (start, end)；单日默认模式返回 (None, None) 表示交给 generate 解析最近交易日。"""
    asof = (args.asof or "").strip()[:10]
    month = (args.month or "").strip()
    year = (args.year or "").strip()
    start = (args.start or "").strip()[:10]
    end = (args.end or "").strip()[:10]

    modes = [
        bool(asof),
        bool(month),
        bool(year),
        bool(start or end),
    ]
    if sum(1 for on in modes if on) > 1:
        raise SystemExit("请只使用一种范围：--asof / --month / --year / --start+--end")

    if asof:
        return asof, asof

    if month:
        try:
            y_text, m_text = month.split("-", 1)
            y, m = int(y_text), int(m_text)
            if m < 1 or m > 12:
                raise ValueError
        except ValueError:
            raise SystemExit("--month 格式应为 YYYY-MM，例如 2026-12") from None
        last = calendar.monthrange(y, m)[1]
        return f"{y:04d}-{m:02d}-01", f"{y:04d}-{m:02d}-{last:02d}"

    if year:
        try:
            y = int(year)
            if y < 1990 or y > 2100:
                raise ValueError
        except ValueError:
            raise SystemExit("--year 格式应为 YYYY，例如 2026") from None
        return f"{y:04d}-01-01", f"{y:04d}-12-31"

    if start or end:
        if not start or not end:
            raise SystemExit("--start 与 --end 需同时提供")
        if start > end:
            raise SystemExit("--start 不能晚于 --end")
        return start, end

    return None, None


def _load_done(path: str) -> set[str]:
    if not path:
        return set()
    file = Path(path)
    if not file.exists():
        return set()
    return {line.strip() for line in file.read_text(encoding="utf-8").splitlines() if line.strip()}


def _mark_done(path: str, day: str) -> None:
    if not path:
        return
    with Path(path).open("a", encoding="utf-8") as handle:
        handle.write(day + "\n")


def _trade_days(session, start: str, end: str) -> list[str]:
    from sqlalchemy import text

    rows = session.execute(
        text(
            """
            SELECT DISTINCT CAST(date AS TEXT)
            FROM historical_quotes
            WHERE CAST(date AS TEXT) >= :start
              AND CAST(date AS TEXT) <= :end
            ORDER BY 1
            """
        ),
        {"start": start, "end": end},
    ).fetchall()
    return [str(row[0])[:10] for row in rows]


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    args = _parse_args()
    start, end = _resolve_range(args)

    from backend_api.database import SessionLocal
    from backend_core.recommend.structure_ideas import generate_structure_ideas

    # 单日默认：不指定范围时只跑最近交易日
    if start is None and end is None:
        db = SessionLocal()
        try:
            result = generate_structure_ideas(db, asof_date=None, persist=True)
            print(json.dumps(result, ensure_ascii=False, default=str, indent=2)[:4000])
            return 0
        except Exception as exc:
            print(f"FAILED: {exc}", file=sys.stderr)
            raise
        finally:
            db.close()

    assert start and end
    db = SessionLocal()
    try:
        days = _trade_days(db, start, end)
    finally:
        db.close()

    if start == end:
        # 指定单日：即使不是 historical_quotes 里的日，也仍尝试按 asof 解析
        if not days:
            days = [start]
    elif not days:
        print(f"区间 {start} ~ {end} 无交易日行情，跳过", file=sys.stderr)
        return 1

    done = _load_done(args.progress)
    pending = [day for day in days if day not in done]
    print(
        f"范围 {start} ~ {end} · 交易日 {len(days)} · 待算 {len(pending)} · 跳过 {len(days) - len(pending)}",
        flush=True,
    )

    failed: list[str] = []
    for index, day in enumerate(pending, 1):
        started = time.time()
        session = SessionLocal()
        try:
            result = generate_structure_ideas(session, asof_date=day, persist=True)
            bits = []
            for idea in result.get("ideas") or []:
                counts = (idea.get("summary") or {}).get("counts") or {}
                bits.append(
                    f"{idea.get('idea_key')} {counts.get('executable', 0)}/{counts.get('watch', 0)}"
                )
            print(
                f"{index}/{len(pending)} {day} {' '.join(bits)} {time.time() - started:.1f}s",
                flush=True,
            )
            _mark_done(args.progress, day)
        except Exception as exc:
            print(f"FAILED {day}: {exc}", file=sys.stderr)
            failed.append(day)
            try:
                session.rollback()
            except Exception:
                pass
        finally:
            session.close()

    print(f"结束：成功 {len(pending) - len(failed)}，失败 {failed}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
