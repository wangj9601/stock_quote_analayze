# -*- coding: utf-8 -*-
"""阿里云：近 3 年全市场 SMC 独立策略全量回归 + P1 开关 AB 对照（低内存半年分段）。

用法（阿里云服务器上）:
  nohup /opt/stock_quote/.venv/bin/python /opt/stock_quote/current/scripts/run_smc_3y_regression_aliyun.py \
    > /opt/stock_quote/shared/logs/smc_3y_regression.log 2>&1 &

可选环境变量:
  SMC_REG_START_DATE=2023-12-18
  SMC_REG_END_DATE=2026-12-17
  SMC_REG_BATCH_SIZE=60
  SMC_REG_PROFILES=baseline,discount_entry,ob_body,ob_mid_upper
  SMC_REG_OUT_DIR=/opt/stock_quote/shared/reports/smc_3y_regression_latest
"""

from __future__ import annotations

import gc
import json
import os
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

from dotenv import load_dotenv

APP_ROOT = Path(__file__).resolve().parents[1]
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

env_file = Path("/opt/stock_quote/shared/.env")
if env_file.exists():
    load_dotenv(env_file, override=True)

from backend_core.database.db import SessionLocal
from backend_core.strategies.smc.backtest_factor_report import build_factor_report
from backend_core.strategies.smc.backtest_runner import SMCBacktestRunner
from backend_core.strategies.smc.backtest_storage import export_trades_csv_bytes
from backend_core.strategies.smc.data_loader import SMCDataLoader


def _install_short_session_loader_patch() -> None:
    """长回归期间每次批量读库均使用独立短连接并自动重试，根治 PG SSL 空闲断连。"""
    orig_preload = SMCDataLoader.preload_chunk
    orig_weekly = getattr(SMCDataLoader, "preload_weekly_bear_dates", None)

    def _safe_preload(self, db, *args, **kwargs):
        last_exc = None
        for attempt in range(3):
            s = SessionLocal()
            try:
                return orig_preload(self, s, *args, **kwargs)
            except Exception as exc:
                last_exc = exc
                print(f"[SMC-3Y-REG][WARN] preload_chunk attempt {attempt + 1} failed: {exc}", flush=True)
                time.sleep(2 * (attempt + 1))
            finally:
                try:
                    s.close()
                except Exception:
                    pass
        raise last_exc

    SMCDataLoader.preload_chunk = _safe_preload  # type: ignore[assignment]

    if orig_weekly is not None:
        def _safe_weekly(self, db, *args, **kwargs):
            last_exc = None
            for attempt in range(3):
                s = SessionLocal()
                try:
                    return orig_weekly(self, s, *args, **kwargs)
                except Exception as exc:
                    last_exc = exc
                    print(f"[SMC-3Y-REG][WARN] preload_weekly_bear_dates attempt {attempt + 1} failed: {exc}", flush=True)
                    time.sleep(2 * (attempt + 1))
                finally:
                    try:
                        s.close()
                    except Exception:
                        pass
            raise last_exc

        SMCDataLoader.preload_weekly_bear_dates = _safe_weekly  # type: ignore[assignment]

PROFILES: Dict[str, Tuple[str, Dict[str, Any]]] = {
    "purified": (
        "3年实证提纯默认(禁溢价<=55%+禁shrink_hold+需交易级+强化IDM/强位移)",
        {},
    ),
    "purified_idm": (
        "3年实证超精简版(提纯+仅保留post_sweep_idm共振)",
        {"require_post_sweep_idm": True},
    ),
    "baseline": (
        "原P0基线对照(无折价限制+含shrink_hold+不限交易级)",
        {
            "require_discount_on_entry": False,
            "allowed_retest_patterns": ["shrink_hold_bull", "engulfing_bull", "pin_bar_bull"],
            "require_trade_grade": False,
        },
    ),
    "discount_entry": (
        "P1-A: 回踩折价过滤(max_entry_pd_pct<=75%)",
        {
            "require_discount_on_entry": True,
            "max_entry_pd_pct": 75.0,
            "allowed_retest_patterns": ["shrink_hold_bull", "engulfing_bull", "pin_bar_bull"],
            "require_trade_grade": False,
        },
    ),
    "ob_body": (
        "P1-B: OB实体买区(ob_zone_mode=body)",
        {"ob_zone_mode": "body"},
    ),
    "ob_mid_upper": (
        "P1-C: OB中轴上半区(ob_zone_mode=mid_upper)",
        {"ob_zone_mode": "mid_upper"},
    ),
}


def _half_year_chunks(start_s: str, end_s: str) -> List[Tuple[str, str]]:
    s = date.fromisoformat(start_s)
    e = date.fromisoformat(end_s)
    chunks: List[Tuple[str, str]] = []
    cur = s
    while cur <= e:
        if cur.month <= 6:
            seg_end = date(cur.year, 6, 30)
        else:
            seg_end = date(cur.year, 12, 31)
        if seg_end > e:
            seg_end = e
        chunks.append((cur.isoformat(), seg_end.isoformat()))
        cur = seg_end + timedelta(days=1)
    return chunks


def _fmt(v: Any, suffix: str = "") -> str:
    if v is None:
        return "--"
    return f"{float(v):.2f}{suffix}"


def _md_bucket_table(title: str, buckets: Dict[str, Dict[str, Any]]) -> List[str]:
    lines = [
        f"### {title}",
        "",
        "| 分组 | 交易笔数 | 胜率 | 均收益 | 中位收益 | 盈亏比(PF) | 均持仓(天) | 均最大浮盈 | 均最大回撤 |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for k, st in (buckets or {}).items():
        lines.append(
            f"| {k} | {st.get('count', 0)} | {_fmt(st.get('win_rate'), '%')} | {_fmt(st.get('avg_return_pct'), '%')} "
            f"| {_fmt(st.get('median_return_pct'), '%')} | {_fmt(st.get('profit_factor'))} "
            f"| {_fmt(st.get('avg_hold_days'))} | {_fmt(st.get('avg_max_up_pct'), '%')} | {_fmt(st.get('avg_max_drawdown_pct'), '%')} |"
        )
    lines.append("")
    return lines


def _render_report(
    *,
    start_s: str,
    end_s: str,
    results: Dict[str, Dict[str, Any]],
) -> str:
    lines = [
        "# 阿里云 3 年全市场 SMC 策略全量回归与 AB 对照报告",
        "",
        f"- 生成时间：`{datetime.now().isoformat(timespec='seconds')}`",
        f"- 回归区间：`{start_s}` ~ `{end_s}`（`use_trace=False` 全量现算，`exit_mode=structure_exit`，`entry_price_mode=next_open`）",
        "",
        "## 一、各方案总体对比",
        "",
        "| 方案 | 说明 | 信号数 | 跳过一字涨停 | 成交笔数 | 胜率 | 均收益 | 中位收益 | 盈亏比(PF) | 均持仓(天) | 耗时(s) |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for key, item in results.items():
        s = item["summary"]
        lines.append(
            f"| `{key}` | {item['label']} | {s.get('signal_count', 0)} | {s.get('skipped_unfillable_limit_up', 0)} "
            f"| {s.get('total_trades', 0)} | {_fmt(s.get('win_rate'), '%')} | {_fmt(s.get('avg_return_pct'), '%')} "
            f"| {_fmt(s.get('median_return_pct'), '%')} | {_fmt(s.get('profit_factor'))} "
            f"| {_fmt(s.get('avg_hold_days'))} | {_fmt(s.get('elapsed_sec'))} |"
        )
    lines.append("")

    for key, item in results.items():
        s = item["summary"]
        lines.append(f"## 二、方案 `{key}` 因子归因明细（{item['label']}）")
        lines.append("")
        lines.extend(_md_bucket_table("按买点类型（by_signal_type）", s.get("by_signal_type") or {}))
        lines.extend(_md_bucket_table("按交易等级（by_trade_grade）", s.get("by_trade_grade") or {}))
        lines.extend(_md_bucket_table("按周线看跌状态（by_weekly_bear）", s.get("by_weekly_bear") or {}))
        lines.extend(_md_bucket_table("按折价/溢价区（by_pd_zone）", s.get("by_pd_zone") or {}))
        lines.extend(_md_bucket_table("按位移轨道（by_displacement_kind）", s.get("by_displacement_kind") or {}))
        lines.extend(_md_bucket_table("按OB量能确认（by_ob_volume）", s.get("by_ob_volume") or {}))
        lines.extend(_md_bucket_table("按大盘环境（by_market_regime）", s.get("by_market_regime") or {}))
        lines.extend(_md_bucket_table("按出场原因（by_exit_reason）", s.get("by_exit_reason") or {}))
        lines.extend(_md_bucket_table("按IDM软标签（by_idm）", s.get("by_idm") or {}))
        lines.extend(_md_bucket_table("按回踩确认形态（by_retest_pattern）", s.get("by_retest_pattern") or {}))
    return "\n".join(lines)


def main() -> int:
    end_s = (os.environ.get("SMC_REG_END_DATE") or date.today().isoformat()).strip()[:10]
    default_start = (date.fromisoformat(end_s) - timedelta(days=365 * 3)).isoformat()
    start_s = (os.environ.get("SMC_REG_START_DATE") or default_start).strip()[:10]
    batch_size = max(20, int(os.environ.get("SMC_REG_BATCH_SIZE") or "60"))
    profile_keys = [
        p.strip()
        for p in (os.environ.get("SMC_REG_PROFILES") or "baseline,discount_entry,ob_body,ob_mid_upper").split(",")
        if p.strip() in PROFILES
    ]
    if not profile_keys:
        profile_keys = ["baseline"]

    out_root = Path(
        os.environ.get("SMC_REG_OUT_DIR")
        or f"/opt/stock_quote/shared/reports/smc_3y_regression_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    )
    out_root.mkdir(parents=True, exist_ok=True)
    latest_link = Path("/opt/stock_quote/shared/reports/smc_3y_regression_latest")
    chunks = _half_year_chunks(start_s, end_s)

    print(
        f"[SMC-3Y-REG] 启动 3 年全量回归 range={start_s}~{end_s} chunks={len(chunks)} "
        f"batch_size={batch_size} profiles={profile_keys} out={out_root}",
        flush=True,
    )

    _install_short_session_loader_patch()
    runner = SMCBacktestRunner()
    all_results: Dict[str, Dict[str, Any]] = {}

    for pkey in profile_keys:
        label, override = PROFILES[pkey]
        p_dir = out_root / pkey
        p_dir.mkdir(parents=True, exist_ok=True)
        existing_summary_path = p_dir / "summary.json"
        if existing_summary_path.exists():
            try:
                existing_sum = json.loads(existing_summary_path.read_text(encoding="utf-8"))
                all_results[pkey] = {"label": label, "summary": existing_sum}
                print(
                    f"[SMC-3Y-REG] === 跳过已完成方案 {pkey}: trades={existing_sum.get('total_trades')} "
                    f"win={existing_sum.get('win_rate')}% pf={existing_sum.get('profit_factor')} ===",
                    flush=True,
                )
                continue
            except Exception as exc:
                print(f"[SMC-3Y-REG][WARN] 读取已有 {existing_summary_path} 失败，将重跑: {exc}", flush=True)

        t_profile = time.perf_counter()
        merged_trades: List[Dict[str, Any]] = []
        total_signals = 0
        total_skipped_lu = 0
        seg_summaries: List[Dict[str, Any]] = []

        print(f"[SMC-3Y-REG] === 开始方案 {pkey}: {label} ===", flush=True)
        for idx, (seg_s, seg_e) in enumerate(chunks, start=1):
            seg_cache_path = p_dir / f"seg_{idx}_{seg_s}_{seg_e}.json"
            if seg_cache_path.exists():
                try:
                    cached_seg = json.loads(seg_cache_path.read_text(encoding="utf-8"))
                    seg_trades = list(cached_seg.get("trades") or [])
                    seg_meta = cached_seg.get("meta") or {}
                    merged_trades.extend(seg_trades)
                    total_signals += int(seg_meta.get("signal_count") or 0)
                    total_skipped_lu += int(seg_meta.get("skipped_unfillable_limit_up") or 0)
                    seg_summaries.append(seg_meta)
                    print(
                        f"[SMC-3Y-REG] [{pkey}] 复用已完成分段 {idx}/{len(chunks)} ({seg_s}~{seg_e}): trades={len(seg_trades)}",
                        flush=True,
                    )
                    continue
                except Exception as exc:
                    print(f"[SMC-3Y-REG][WARN] 读取分段缓存失败，将重跑: {exc}", flush=True)

            t_seg = time.perf_counter()
            print(f"[SMC-3Y-REG] [{pkey}] 分段 {idx}/{len(chunks)}: {seg_s} ~ {seg_e}", flush=True)
            db = SessionLocal()
            try:
                res = runner.run(
                    db,
                    start_date=seg_s,
                    end_date=seg_e,
                    config_override=override or None,
                    exit_mode="structure_exit",
                    horizon_days=20,
                    use_trace=False,
                    entry_price_mode="next_open",
                    market_type="CN",
                    batch_size=batch_size,
                )
            finally:
                try:
                    db.close()
                except Exception:
                    pass

            seg_trades = list(res.get("trades") or [])
            seg_sum = res.get("summary") or {}
            merged_trades.extend(seg_trades)
            total_signals += int(seg_sum.get("signal_count") or 0)
            total_skipped_lu += int(seg_sum.get("skipped_unfillable_limit_up") or 0)
            seg_meta = {
                "start_date": seg_s,
                "end_date": seg_e,
                "signal_count": int(seg_sum.get("signal_count") or 0),
                "skipped_unfillable_limit_up": int(seg_sum.get("skipped_unfillable_limit_up") or 0),
                "trades": len(seg_trades),
                "win_rate": seg_sum.get("win_rate"),
                "avg_return_pct": seg_sum.get("avg_return_pct"),
                "profit_factor": seg_sum.get("profit_factor"),
                "elapsed_sec": round(time.perf_counter() - t_seg, 2),
            }
            seg_summaries.append(seg_meta)
            seg_cache_path.write_text(
                json.dumps({"meta": seg_meta, "trades": seg_trades}, ensure_ascii=False),
                encoding="utf-8",
            )
            print(
                f"[SMC-3Y-REG] [{pkey}] 分段 {seg_s}~{seg_e} 完成: "
                f"signals={seg_sum.get('signal_count', 0)} trades={len(seg_trades)} "
                f"win={seg_sum.get('win_rate')}% pf={seg_sum.get('profit_factor')} "
                f"skipped_lu={seg_sum.get('skipped_unfillable_limit_up', 0)} "
                f"elapsed={time.perf_counter() - t_seg:.1f}s",
                flush=True,
            )
            # 每段写一次检查点
            (p_dir / "segments.json").write_text(
                json.dumps(seg_summaries, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            del res, seg_trades
            gc.collect()

        elapsed_p = round(time.perf_counter() - t_profile, 2)
        summary = build_factor_report(
            merged_trades,
            meta={
                "profile": pkey,
                "label": label,
                "config_override": override,
                "start_date": start_s,
                "end_date": end_s,
                "exit_mode": "structure_exit",
                "entry_price_mode": "next_open",
                "use_trace": False,
                "signal_count": total_signals,
                "skipped_unfillable_limit_up": total_skipped_lu,
                "elapsed_sec": elapsed_p,
                "segments": seg_summaries,
            },
        )
        (p_dir / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (p_dir / "trades.csv").write_bytes(export_trades_csv_bytes(merged_trades))
        all_results[pkey] = {"label": label, "summary": summary}

        # 每跑完一个方案就刷新总报告，便于随时查看阶段成果
        report_md = _render_report(start_s=start_s, end_s=end_s, results=all_results)
        (out_root / "report.md").write_text(report_md, encoding="utf-8")
        (out_root / "all_summaries.json").write_text(
            json.dumps({k: v["summary"] for k, v in all_results.items()}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(
            f"[SMC-3Y-REG] === 方案 {pkey} 全部完成: trades={len(merged_trades)} "
            f"win={summary.get('win_rate')}% avg={summary.get('avg_return_pct')}% "
            f"pf={summary.get('profit_factor')} elapsed={elapsed_p}s ===",
            flush=True,
        )
        del merged_trades
        gc.collect()

    try:
        if latest_link.is_symlink() or latest_link.exists():
            latest_link.unlink()
        latest_link.symlink_to(out_root)
    except Exception:
        pass

    print(f"[SMC-3Y-REG] 全部方案完成！报告路径: {out_root / 'report.md'}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
