# -*- coding: utf-8 -*-
"""URT 结构出场 A/B 回测：同区间批量对比并输出汇总表。

用法（项目根目录）:
  python manual_scripts/urt_ab_backtest.py
  python manual_scripts/urt_ab_backtest.py --start 2026-05-27 --end 2026-08-12
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

project_root = Path(__file__).resolve().parents[1]
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

from backend_api.database import SessionLocal
from backend_core.strategies.urt.backtest_runner import _trading_dates, run_urt_backtest
from backend_core.strategies.urt.config import URTConfigManager
from backend_core.strategies.urt.data_loader import URTDataLoader
from backend_core.strategies.urt.strategy_engine import URTStrategyEngine

START_DEFAULT = "2026-05-27"
END_DEFAULT = "2026-08-12"


SCENARIOS_CONFLUENCE: List[Dict[str, Any]] = [
    {
        "id": "E0_baseline",
        "label": "基线(对照)",
        "min_score": 70.0,
        "config_overrides": None,
        "signal_filter": None,
    },
    {
        "id": "E1_no_ma_bull_mid",
        "label": "排除均线多头分[4,7)",
        "min_score": 70.0,
        "config_overrides": None,
        "signal_filter": {"exclude_ma_bull_range": [4.0, 7.0]},
    },
    {
        "id": "E2_strong_void_filter",
        "label": "ma_mid+强共振非void",
        "min_score": 70.0,
        "config_overrides": None,
        "signal_filter": {
            "exclude_ma_bull_range": [4.0, 7.0],
            "require_support_tier_strong": True,
            "exclude_chips_void_support": True,
        },
    },
    {
        "id": "E3_hvz_near_gate",
        "label": "ma_mid+排除贴身HVZ≤1%",
        "min_score": 70.0,
        "config_overrides": None,
        "signal_filter": {
            "exclude_ma_bull_range": [4.0, 7.0],
            "exclude_hvz_near_resistance_max_pct": 1.0,
        },
    },
    {
        "id": "E4_zone_band_exit",
        "label": "区间带出场(low/high)",
        "min_score": 70.0,
        "config_overrides": {"structure_use_zone_band_exit": True},
        "signal_filter": None,
    },
    {
        "id": "E5_ma_mid_zone_band",
        "label": "ma_mid+区间带出场",
        "min_score": 70.0,
        "config_overrides": {"structure_use_zone_band_exit": True},
        "signal_filter": {"exclude_ma_bull_range": [4.0, 7.0]},
    },
    {
        "id": "E6_void_hvz",
        "label": "ma_mid+void+HVZ闸",
        "min_score": 70.0,
        "config_overrides": None,
        "signal_filter": {
            "exclude_ma_bull_range": [4.0, 7.0],
            "require_support_tier_strong": True,
            "exclude_chips_void_support": True,
            "exclude_hvz_near_resistance_max_pct": 1.0,
        },
    },
    {
        "id": "E7_combo_ma_void_band",
        "label": "ma_mid+void+区间带",
        "min_score": 70.0,
        "config_overrides": {"structure_use_zone_band_exit": True},
        "signal_filter": {
            "exclude_ma_bull_range": [4.0, 7.0],
            "require_support_tier_strong": True,
            "exclude_chips_void_support": True,
        },
    },
    {
        "id": "E8_full_combo",
        "label": "全组合(void+HVZ+ma+带)",
        "min_score": 70.0,
        "config_overrides": {"structure_use_zone_band_exit": True},
        "signal_filter": {
            "exclude_ma_bull_range": [4.0, 7.0],
            "require_support_tier_strong": True,
            "exclude_chips_void_support": True,
            "exclude_hvz_near_resistance_max_pct": 1.0,
        },
    },
]


SCENARIOS_FACTOR: List[Dict[str, Any]] = [
    {
        "id": "D0_baseline",
        "label": "基线(对照)",
        "min_score": 70.0,
        "config_overrides": None,
        "signal_filter": None,
    },
    {
        "id": "D1_no_ma_bull_mid",
        "label": "排除均线多头分[4,7)",
        "min_score": 70.0,
        "config_overrides": None,
        "signal_filter": {"exclude_ma_bull_range": [4.0, 7.0]},
    },
    {
        "id": "D2_no_score90",
        "label": "排除得分≥90",
        "min_score": 70.0,
        "config_overrides": None,
        "signal_filter": {"exclude_score_ge": 90.0},
    },
    {
        "id": "D3_near_support",
        "label": "仅距支撑≤2%",
        "min_score": 70.0,
        "config_overrides": None,
        "signal_filter": {"require_dist_to_support_max": 2.0},
    },
    {
        "id": "D4_exclude_weak",
        "label": "排除弱项(ma_mid+高得分)",
        "min_score": 70.0,
        "config_overrides": None,
        "signal_filter": {
            "exclude_ma_bull_range": [4.0, 7.0],
            "exclude_score_ge": 90.0,
        },
    },
    {
        "id": "D5_quality_combo",
        "label": "优质组合(近支撑+排弱项)",
        "min_score": 70.0,
        "config_overrides": None,
        "signal_filter": {
            "require_dist_to_support_max": 2.0,
            "exclude_ma_bull_range": [4.0, 7.0],
            "exclude_score_ge": 90.0,
        },
    },
    {
        "id": "D6_no_rr25",
        "label": "排除结构RR≥2.5",
        "min_score": 70.0,
        "config_overrides": None,
        "signal_filter": {"exclude_structure_rr_ge": 2.5},
    },
    {
        "id": "D7_full_quality",
        "label": "全优质(近支撑+排弱+量能≥3.5)",
        "min_score": 70.0,
        "config_overrides": {"volume_multiple": 3.5},
        "signal_filter": {
            "require_dist_to_support_max": 2.0,
            "exclude_ma_bull_range": [4.0, 7.0],
            "exclude_score_ge": 90.0,
        },
    },
]


def _trail_override(pct: float) -> Dict[str, Any]:
    return {
        "structure_protect_trail_drawdown_pct": pct,
        "structure_fallback_trail_drawdown_pct": pct,
    }


SCENARIOS: List[Dict[str, Any]] = [
    {
        "id": "A0_baseline",
        "label": "基线(当前默认)",
        "min_score": 70.0,
        "config_overrides": None,
    },
    {
        "id": "A1_vol35",
        "label": "量能硬筛≥3.5",
        "min_score": 70.0,
        "config_overrides": {"volume_multiple": 3.5},
    },
    {
        "id": "A2_vol35_trail5",
        "label": "量能≥3.5 + 回撤5%",
        "min_score": 70.0,
        "config_overrides": {"volume_multiple": 3.5, **_trail_override(0.05)},
    },
    {
        "id": "B1_trail5",
        "label": "仅峰值回撤5%",
        "min_score": 70.0,
        "config_overrides": _trail_override(0.05),
    },
    {
        "id": "B2_trail6",
        "label": "仅峰值回撤6%",
        "min_score": 70.0,
        "config_overrides": _trail_override(0.06),
    },
    {
        "id": "C1_min75",
        "label": "最低得分75",
        "min_score": 75.0,
        "config_overrides": None,
    },
    {
        "id": "C2_vol35_min75",
        "label": "量能≥3.5 + 得分≥75",
        "min_score": 75.0,
        "config_overrides": {"volume_multiple": 3.5},
    },
]


def _p1_base_overrides(cost: float, min_score: float = 70.0) -> Dict[str, Any]:
    """对齐 urt_config.json 默认口径，避免被 DB 中旧配置（如 vol=3.5 / use_turnover=false）干扰。"""
    file_cfg = URTConfigManager().load_file_config()
    return {
        "volume_multiple": file_cfg.get("volume_multiple", 3.0),
        "use_turnover": file_cfg.get("use_turnover", True),
        "turnover_hard_filter": file_cfg.get("turnover_hard_filter", True),
        "turnover_score_enabled": file_cfg.get("turnover_score_enabled", True),
        "min_turnover": file_cfg.get("min_turnover", 3.0),
        "min_score": float(min_score),
        "exclude_ma_bull_score_mid_enabled": file_cfg.get("exclude_ma_bull_score_mid_enabled", True),
        "backtest_round_trip_cost_pct": cost,
    }


def build_p1_exit_scenarios(cost: float = 0.002, min_score: float = 70.0) -> List[Dict[str, Any]]:
    ms = float(min_score)
    base = _p1_base_overrides(cost, min_score=ms)
    hvz_filter = {
        "exclude_ma_bull_range": [4.0, 7.0],
        "exclude_hvz_near_resistance_max_pct": 1.0,
    }
    return [
        {
            "id": "P1_0_baseline",
            "label": "P0新基线(含0.2%成本)",
            "min_score": ms,
            "config_overrides": dict(base),
            "signal_filter": {"exclude_ma_bull_range": [4.0, 7.0]},
        },
        {
            "id": "P1_1_atr_stop",
            "label": "+ATR动态止损(k=1.5)",
            "min_score": ms,
            "config_overrides": {
                **base,
                "structure_atr_stop_enabled": True,
                "structure_atr_stop_k": 1.5,
                "structure_stop_max_loss_pct": 8.0,
            },
            "signal_filter": {"exclude_ma_bull_range": [4.0, 7.0]},
        },
        {
            "id": "P1_2_trail_fix",
            "label": "+保护次日生效与分档",
            "min_score": ms,
            "config_overrides": {
                **base,
                "structure_protect_arm_mode": "next_day",
                "structure_protect_tiered_trail_enabled": True,
            },
            "signal_filter": {"exclude_ma_bull_range": [4.0, 7.0]},
        },
        {
            "id": "P1_2b_close_arm",
            "label": "+保护收盘武装与分档",
            "min_score": ms,
            "config_overrides": {
                **base,
                "structure_protect_arm_mode": "close",
                "structure_protect_tiered_trail_enabled": True,
            },
            "signal_filter": {"exclude_ma_bull_range": [4.0, 7.0]},
        },
        {
            "id": "P1_3_hvz_gate",
            "label": "+排除贴身HVZ≤1%",
            "min_score": ms,
            "config_overrides": dict(base),
            "signal_filter": dict(hvz_filter),
        },
        {
            "id": "P1_4_atr_trail",
            "label": "+ATR止损+保护修复分档",
            "min_score": ms,
            "config_overrides": {
                **base,
                "structure_atr_stop_enabled": True,
                "structure_atr_stop_k": 1.5,
                "structure_stop_max_loss_pct": 8.0,
                "structure_protect_arm_mode": "next_day",
                "structure_protect_tiered_trail_enabled": True,
            },
            "signal_filter": {"exclude_ma_bull_range": [4.0, 7.0]},
        },
        {
            "id": "P1_5_full_combo",
            "label": "全组合(ATR+保护+HVZ)",
            "min_score": ms,
            "config_overrides": {
                **base,
                "structure_atr_stop_enabled": True,
                "structure_atr_stop_k": 1.5,
                "structure_stop_max_loss_pct": 8.0,
                "structure_protect_arm_mode": "next_day",
                "structure_protect_tiered_trail_enabled": True,
            },
            "signal_filter": dict(hvz_filter),
        },
    ]


def build_p2_factor_scenarios(cost: float = 0.002) -> List[Dict[str, Any]]:
    base70 = _p1_base_overrides(cost, min_score=70.0)
    base65 = _p1_base_overrides(cost, min_score=65.0)
    base55 = _p1_base_overrides(cost, min_score=55.0)
    ma_flt = {"exclude_ma_bull_range": [4.0, 7.0]}
    rr4_flt = {"exclude_ma_bull_range": [4.0, 7.0], "exclude_structure_rr_ge": 4.0}
    return [
        {
            "id": "P2_0_base_s70",
            "label": "基线(score≥70)",
            "min_score": 70.0,
            "config_overrides": dict(base70),
            "signal_filter": dict(ma_flt),
        },
        {
            "id": "P2_1_s70_no_rr4",
            "label": "score≥70 + 排RR≥4",
            "min_score": 70.0,
            "config_overrides": dict(base70),
            "signal_filter": dict(rr4_flt),
        },
        {
            "id": "P2_2_s70_regime",
            "label": "score≥70 + 沪深300≥MA20",
            "min_score": 70.0,
            "config_overrides": {**base70, "market_regime_filter_enabled": True},
            "signal_filter": dict(ma_flt),
        },
        {
            "id": "P2_3_s70_rr4_regime",
            "label": "score≥70+排RR≥4+大盘MA20",
            "min_score": 70.0,
            "config_overrides": {**base70, "market_regime_filter_enabled": True},
            "signal_filter": dict(rr4_flt),
        },
        {
            "id": "P2_4_s65_rr4_regime",
            "label": "score≥65+排RR≥4+大盘MA20",
            "min_score": 65.0,
            "config_overrides": {**base65, "market_regime_filter_enabled": True},
            "signal_filter": dict(rr4_flt),
        },
        {
            "id": "P2_5_s55_base",
            "label": "对照组(score≥55全量)",
            "min_score": 55.0,
            "config_overrides": dict(base55),
            "signal_filter": dict(ma_flt),
        },
        {
            "id": "P2_6_s55_rr4_regime",
            "label": "score≥55+排RR≥4+大盘MA20",
            "min_score": 55.0,
            "config_overrides": {**base55, "market_regime_filter_enabled": True},
            "signal_filter": dict(rr4_flt),
        },
    ]


def _compact_signal_for_cache(sig: Dict[str, Any]) -> Dict[str, Any]:
    sd = sig.get("score_detail") if isinstance(sig.get("score_detail"), dict) else {}
    st = sd.get("structure") if isinstance(sd.get("structure"), dict) else {}
    compact_st = {
        "nearest_support": st.get("nearest_support"),
        "nearest_resistance": st.get("nearest_resistance"),
        "atr": st.get("atr"),
        "rr": st.get("rr"),
        "kde_ok": st.get("kde_ok"),
        "kde_reason": st.get("kde_reason"),
        "structure_level_source": st.get("structure_level_source"),
        "confluence_ok": st.get("confluence_ok"),
        "confluence_zones": st.get("confluence_zones"),
        "confluence_support_zone": st.get("confluence_support_zone"),
        "confluence_resistance_zone": st.get("confluence_resistance_zone"),
    }
    return {
        "code": sig.get("code"),
        "name": sig.get("name"),
        "signal_date": sig.get("signal_date"),
        "close": sig.get("close"),
        "open": sig.get("open"),
        "score": sig.get("score"),
        "volume_multiple": sig.get("volume_multiple"),
        "yang_count_5": sig.get("yang_count_5"),
        "turnover_rate": sig.get("turnover_rate"),
        "turnover_median_n": sig.get("turnover_median_n"),
        "nearest_support": sig.get("nearest_support"),
        "nearest_resistance": sig.get("nearest_resistance"),
        "kde_ok": sig.get("kde_ok"),
        "kde_reason": sig.get("kde_reason"),
        "structure_rr": sig.get("structure_rr"),
        "ret_from_low_n": sig.get("ret_from_low_n"),
        "score_detail": {
            "parts": sd.get("parts"),
            "inputs": sd.get("inputs"),
            "structure": compact_st,
        },
    }


def _load_or_scan_signals(
    db,
    *,
    start: str,
    end: str,
    cache_path: Path,
    min_score: float = 70.0,
) -> Dict[str, List[Dict[str, Any]]]:
    ms = float(min_score)
    if cache_path.exists():
        try:
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
            if (
                isinstance(payload, dict)
                and payload.get("start") == start
                and payload.get("end") == end
                and abs(float(payload.get("scan_min_score", 70.0)) - ms) < 1e-6
                and isinstance(payload.get("signals_by_date"), dict)
            ):
                sbd = payload["signals_by_date"]
                total = sum(len(v) for v in sbd.values())
                print(
                    f">>> 命中信号缓存 {cache_path}（min_score={ms:g}）：{len(sbd)} 日，共 {total} 条买点",
                    flush=True,
                )
                return sbd
        except Exception as e:
            print(f">>> 读取信号缓存失败，将重扫: {e}", flush=True)

    cfg = URTConfigManager().load_file_config()
    cfg["min_score"] = ms
    loader = URTDataLoader(db)
    engine = URTStrategyEngine(loader, cfg)
    dates = _trading_dates(db, start, end)
    stocks = loader.list_a_share_candidates()
    print(
        f">>> 开始全市场信号扫描：{len(stocks)} 只 × {len(dates)} 日"
        f"（{start} ~ {end}，min_score={ms:g}，不污染 DB trace）...",
        flush=True,
    )

    def _prog(done: int, total: int, msg: str) -> None:
        if done == total or done % 500 == 0:
            print(f"    扫描进度: {done}/{total} - {msg}", flush=True)

    hits_by_date, completed = engine.screen_universe_for_dates(
        stocks,
        dates,
        require_pass=True,
        progress_cb=_prog,
    )
    if not completed:
        raise RuntimeError("全市场信号扫描未完整结束")

    compact: Dict[str, List[Dict[str, Any]]] = {
        d: [_compact_signal_for_cache(s) for s in rows]
        for d, rows in hits_by_date.items()
        if rows
    }
    total_hits = sum(len(v) for v in compact.values())
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(
            {
                "start": start,
                "end": end,
                "scan_min_score": ms,
                "signals_by_date": compact,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f">>> 扫描完成并缓存至 {cache_path}：共 {total_hits} 条买点", flush=True)
    return compact


def _pct(v: Any) -> str:
    if v is None:
        return "-"
    try:
        return f"{float(v) * 100:.2f}%"
    except (TypeError, ValueError):
        return "-"


def _num(v: Any, nd: int = 2) -> str:
    if v is None:
        return "-"
    try:
        return f"{float(v):.{nd}f}"
    except (TypeError, ValueError):
        return "-"


def _exit_share(summary: Dict[str, Any], key: str) -> str:
    ses = summary.get("structure_exit_stats") or {}
    total = int(summary.get("total_signals") or 0)
    if not total:
        return "-"
    n = int(ses.get(key) or 0)
    return f"{n} ({n / total * 100:.1f}%)"


def run_scenario(
    db,
    *,
    start: str,
    end: str,
    scenario: Dict[str, Any],
    preloaded_signals_by_date: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    print(f"\n>>> 运行 {scenario['id']} — {scenario['label']} ...", flush=True)
    result = run_urt_backtest(
        db,
        start_date=start,
        end_date=end,
        target_pct=0.10,
        horizon_days=10,
        min_score=scenario.get("min_score"),
        use_trace=True,
        stock_pool=None,
        exit_mode="structure_exit",
        config_overrides=scenario.get("config_overrides"),
        signal_filter=scenario.get("signal_filter"),
        signal_quality_mode=scenario.get("signal_quality_mode"),
        preloaded_signals_by_date=preloaded_signals_by_date,
    )
    sm = result.get("summary") or {}
    cmpd = sm.get("hit_rate_compare") or {}
    ses = sm.get("structure_exit_stats") or {}
    row = {
        "id": scenario["id"],
        "label": scenario["label"],
        "signals": sm.get("total_signals"),
        "hit_rate": sm.get("hit_rate"),
        "win_rate": sm.get("win_rate"),
        "avg_pnl_pct": sm.get("avg_pnl_pct"),
        "avg_gross_pnl_pct": sm.get("avg_gross_pnl_pct"),
        "profit_factor": sm.get("profit_factor"),
        "avg_max_gain_pct": sm.get("avg_max_gain_pct"),
        "avg_bars_held": sm.get("avg_bars_held"),
        "trail_exits": _exit_share(sm, "fallback_trail"),
        "structure_stop": _exit_share(sm, "structure_stop"),
        "structure_target": _exit_share(sm, "structure_target"),
        "horizon_end": _exit_share(sm, "horizon_end"),
        "fallback_too_tight": int(ses.get("fallback_stop_too_tight") or 0),
        "atr_stop_count": int(ses.get("atr_stop_count") or 0),
        "max_gain_gap": cmpd.get("max_gain_vs_actual_pnl_gap"),
        "horizon_gap": cmpd.get("horizon_vs_actual_pnl_gap"),
    }
    print(
        f"    信号 {row['signals']} · 命中率 {_pct(row['hit_rate'])} · "
        f"胜率 {_pct(row['win_rate'])} · 净均盈 {_num(row['avg_pnl_pct'])}% · "
        f"毛均盈 {_num(row['avg_gross_pnl_pct'])}% · PF {_num(row['profit_factor'])}",
        flush=True,
    )
    return row


def print_table(rows: List[Dict[str, Any]], *, group_label: str = "") -> None:
    headers = [
        ("label", "方案", 24),
        ("signals", "信号", 6),
        ("hit_rate", "命中率", 8),
        ("win_rate", "胜率", 8),
        ("avg_pnl_pct", "净均盈%", 8),
        ("profit_factor", "PF", 6),
        ("avg_max_gain_pct", "最大涨幅%", 9),
        ("structure_stop", "结构止损", 13),
        ("structure_target", "阻力止盈", 13),
        ("trail_exits", "移动止盈", 13),
    ]
    title = "URT 结构出场 A/B 汇总"
    if group_label:
        title += f" — {group_label}"
    print("\n" + "=" * 110)
    print(title)
    print("=" * 110)
    hdr = "".join(f"{title:<{width}}" for _, title, width in headers)
    print(hdr)
    print("-" * 110)
    for r in rows:
        line = ""
        for key, _, width in headers:
            val = r.get(key)
            if key in ("hit_rate", "win_rate"):
                text = _pct(val)
            elif key in ("avg_pnl_pct", "avg_gross_pnl_pct", "profit_factor", "avg_max_gain_pct", "avg_bars_held", "max_gain_gap"):
                text = _num(val)
            else:
                text = str(val if val is not None else "-")
            line += f"{text:<{width}}"
        print(line)
    print("=" * 110)


def pick_best(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    ok = [r for r in rows if r.get("avg_pnl_pct") is not None and r.get("signals")]
    if not ok:
        return None
    return max(ok, key=lambda r: float(r.get("avg_pnl_pct") or 0))


def main() -> int:
    parser = argparse.ArgumentParser(description="URT 结构出场 A/B 回测")
    parser.add_argument("--start", default=START_DEFAULT)
    parser.add_argument("--end", default=END_DEFAULT)
    parser.add_argument("--out", default="", help="可选：JSON 结果输出路径")
    parser.add_argument(
        "--group",
        choices=("default", "factor", "confluence", "p1_exit", "p2_factor"),
        default="confluence",
        help="default=参数A/B；factor=因子筛选C组；confluence=强共振融合实验；p1_exit=P1出场机制对照；p2_factor=P2因子与大盘滤网对照",
    )
    parser.add_argument("--signals-cache", default="", help="p1_exit/p2_factor 用预扫描信号 JSON 缓存路径")
    parser.add_argument("--cost", type=float, default=0.002, help="p1_exit/p2_factor 双边交易成本（小数，默认 0.002=0.2%）")
    parser.add_argument("--scan-min-score", type=float, default=70.0, help="p1_exit/p2_factor 扫描与回测使用的临时最低得分门槛（默认 70.0）")
    args = parser.parse_args()

    if args.group == "default":
        scenarios = SCENARIOS
        group_label = "参数A/B"
    elif args.group == "factor":
        scenarios = SCENARIOS_FACTOR
        group_label = "因子筛选C组"
    elif args.group == "p1_exit":
        ms = float(args.scan_min_score)
        scenarios = build_p1_exit_scenarios(cost=float(args.cost), min_score=ms)
        group_label = f"P1出场对照(成本{float(args.cost) * 100:.2f}%,min_score={ms:g})"
    elif args.group == "p2_factor":
        scenarios = build_p2_factor_scenarios(cost=float(args.cost))
        group_label = f"P2因子与大盘滤网对照(成本{float(args.cost) * 100:.2f}%)"
    else:
        scenarios = SCENARIOS_CONFLUENCE
        group_label = "强共振融合实验"

    use_cache_group = args.group in ("p1_exit", "p2_factor")
    mode_desc = "preloaded_signals(JSON缓存)" if use_cache_group else "use_trace=True"
    print(f"区间: {args.start} ~ {args.end} · 全市场 · 结构出场 · {group_label} · {mode_desc}")
    db = SessionLocal()
    rows: List[Dict[str, Any]] = []
    try:
        preloaded = None
        if use_cache_group:
            ms = 55.0 if args.group == "p2_factor" and abs(float(args.scan_min_score) - 70.0) < 1e-6 else float(args.scan_min_score)
            default_cache_name = (
                "_tmp_urt_p1_signals_1y.json"
                if abs(ms - 70.0) < 1e-6
                else f"_tmp_urt_p1_signals_1y_s{int(round(ms))}.json"
            )
            cache_path = (
                Path(args.signals_cache)
                if args.signals_cache
                else project_root / "test" / default_cache_name
            )
            preloaded = _load_or_scan_signals(
                db, start=args.start, end=args.end, cache_path=cache_path, min_score=ms
            )
        for sc in scenarios:
            rows.append(
                run_scenario(
                    db,
                    start=args.start,
                    end=args.end,
                    scenario=sc,
                    preloaded_signals_by_date=preloaded,
                )
            )
    finally:
        db.close()

    print_table(rows, group_label=group_label)
    best = pick_best(rows)
    if best:
        print(f"\n均盈亏最优: {best['label']} ({best['id']}) → {_num(best['avg_pnl_pct'])}%")
    baseline = next((r for r in rows if r["id"] in ("A0_baseline", "D0_baseline", "E0_baseline", "P1_0_baseline", "P2_0_base_s70")), None)
    if baseline and best and best["id"] not in ("A0_baseline", "D0_baseline", "E0_baseline", "P1_0_baseline", "P2_0_base_s70"):
        try:
            delta = float(best["avg_pnl_pct"]) - float(baseline["avg_pnl_pct"])
            print(f"相对基线提升: {delta:+.2f} pp")
        except (TypeError, ValueError):
            pass

    if args.out:
        out_path = Path(args.out)
    else:
        suffix = args.group
        out_path = project_root / "test" / f"_tmp_urt_ab_{suffix}_results.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n已写入 {out_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
