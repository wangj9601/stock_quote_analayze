"""SBBR 策略优化专项单元测试（覆盖 P0/P1/P2/P3，无数据库依赖）。"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List

from backend_core.strategies.sbbr.bottom_detector import (
    detect_bottom,
    detect_panic_bottom,
    detect_range_bottom,
)
from backend_core.strategies.sbbr.backtest_runner import (
    _hit_rate,
    _is_limit_down_one_word,
    _is_limit_up_one_word,
    _net_return,
    _simulate_trades,
)
from backend_core.strategies.sbbr.config import SBBRConfigManager, get_default_sbbr_config
from backend_core.strategies.sbbr.defense_exit import (
    calc_defense_band,
    calc_effective_defense_band,
)
from backend_core.strategies.sbbr.entry_detector import detect_entry
from backend_core.strategies.sbbr.size_filter import evaluate_size
from backend_core.strategies.sbbr.strategy_engine import (
    _resolve_share_info_asof,
    compute_sbbr_score,
)


def _date_seq(n: int, start: str = "2024-01-01") -> List[str]:
    d0 = datetime.strptime(start, "%Y-%m-%d").date()
    return [(d0 + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(n)]


def _bar(date: str, o: float, h: float, l: float, c: float, v: float, amount: float = None, tr: float = None) -> Dict[str, Any]:
    return {
        "date": date,
        "open": o,
        "high": h,
        "low": l,
        "close": c,
        "volume": v,
        "amount": amount if amount is not None else c * v,
        "turnover_rate": tr,
    }


def test_p0_ma60_slope_filter_works_with_120_bars():
    """P0: 传入 120 根 K 线时，MA60 斜率过滤不再退化为 len=1 而失效。"""
    dates = _date_seq(120)
    bars: List[Dict[str, Any]] = []
    # 前 60 天从 25 暴跌到 10，后 60 天在 10 附近横盘；
    # 后 60 天窗内振幅/跌幅都平，但 MA60 仍在明显向下倾斜。
    for i in range(120):
        if i < 60:
            c = 25.0 - 15.0 * (i / 59.0)
            bars.append(_bar(dates[i], c, c * 1.01, c * 0.99, c, 100))
        else:
            j = i - 60
            if j in (5, 20, 35, 50):
                c, lo, hi, vol = 9.95, 9.90, 10.05, 50
            else:
                c, lo, hi, vol = 10.20, 10.12, 10.28, 120 if j % 2 == 0 else 80
            bars.append(_bar(dates[i], c, hi, lo, c, vol))

    res = detect_range_bottom(
        bars,
        lookback=60,
        max_range_pct=0.35,
        touch_tol_pct=0.02,
        min_touches=3,
        max_touches=4,
        require_up_vol_gt_down=False,
        require_ma_env=True,
        ma_env_period=60,
        ma_env_max_discount_pct=-0.30,  # 故意放宽折价，专门验证斜率拦住
        ma_env_min_slope_norm=-0.0015,
    )
    assert res["matched"] is False
    detail = res.get("detail") or {}
    assert detail.get("reason") == "ma_env_reject"
    ma_env = detail.get("ma_env") or {}
    assert ma_env.get("reason") == "ma_sloping_down"
    assert ma_env.get("ma_slope_norm") is not None
    assert ma_env["ma_slope_norm"] < -0.0015


def test_p0_panic_bottom_aligns_market_by_date_when_suspended():
    """P0: 个股停牌导致日期不连续时，按日期字典对齐大盘暴跌，不因尾部下标错位。"""
    # 构造 30 个交易日，其中第 26 个交易日（index 25）大盘暴跌 -3%、个股暴跌 -7%，
    # 但第 27 日个股停牌缺失（大盘仍有数据）。
    all_dates = _date_seq(31)
    market_map = {d: 0.002 for d in all_dates}
    panic_date = all_dates[25]
    market_map[panic_date] = -0.03

    bars: List[Dict[str, Any]] = []
    for idx, d in enumerate(all_dates):
        if idx == 27:
            continue  # 模拟停牌缺一根 K 线
        if idx < 25:
            c = 10.0
        elif idx == 25:
            c = 9.3  # 暴跌 -7%
        elif idx < 30:
            c = 9.5
        else:
            c = 10.3  # 末日收复 MA20
        bars.append(_bar(d, c, c * 1.01, c * 0.99, c, 100))

    res = detect_panic_bottom(
        bars,
        market_map,
        panic_market_drop_pct=-0.02,
        panic_stock_drop_pct=-0.05,
        reclaim_ma20=True,
    )
    assert res["matched"] is True
    assert res["mode"] == "panic_accumulation"
    assert res["detail"]["panic_date"] == panic_date


def test_p0_config_migration_respects_user_re_enable_market_sync():
    """P0: 已迁移过的配置若用户再次手动开启 require_market_sync_down=True，不应被覆写回 False。"""
    cm = SBBRConfigManager()
    # 首次未迁移的旧配置：true -> false 并打上迁移标记
    migrated, changed = cm._migrate_legacy_entry_market_soft(
        {"entry": {"require_market_sync_down": True}}
    )
    assert changed is True
    assert migrated["entry"]["require_market_sync_down"] is False
    assert "entry_market_soft_v1" in migrated.get("_migrations", [])

    # 用户手动重新开启 true 后再次读取：不得被覆写回 false
    migrated["entry"]["require_market_sync_down"] = True
    migrated2, changed2 = cm._migrate_legacy_entry_market_soft(migrated)
    assert changed2 is False
    assert migrated2["entry"]["require_market_sync_down"] is True


def test_p0_resolve_share_info_asof_prevents_future_mv_leak():
    """P0: 历史日期回溯不得复用期末未来的 total_mv_yi。"""
    base = {
        "code": "000001",
        "total_shares": 1e9,
        "free_float_shares": 6e8,
        "total_mv_yi": 500.0,  # 2024-06-30 的期末大市值
        "mv_trade_date": "2024-06-30",
    }
    history = [
        {"quote_date": "2024-03-01", "total_mv_yi": 80.0, "circ_mv_yi": 50.0, "total_shares": 1e9, "free_float_shares": 6e8},
        {"quote_date": "2024-06-30", "total_mv_yi": 500.0, "circ_mv_yi": 300.0, "total_shares": 1e9, "free_float_shares": 6e8},
    ]
    # 在 2024-04-01 回溯：应命中 2024-03-01 的 80 亿，而不是 500 亿
    s1 = _resolve_share_info_asof(base, history, "2024-04-01")
    assert s1["total_mv_yi"] == 80.0
    assert s1["mv_trade_date"] == "2024-03-01"

    # 在 2024-02-01 回溯（早于首条历史快照）：应剥离未来 500 亿市值
    s0 = _resolve_share_info_asof(base, history, "2024-02-01")
    assert s0["total_mv_yi"] is None
    assert s0["mv_trade_date"] is None


def test_p1_wave_touch_counting_avoids_false_positive_and_false_negative():
    """P1: 连续 3 天磨底只计 1 次独立回踩（防假阳性）；3 轮各 3 天的扎实多重底计 3 次（防假阴性）。"""
    dates = _date_seq(60)
    # 场景 1：仅在第 20、21、22 天连续磨底 3 天（单次探底），独立回踩应为 1，不应命中 min_touches=2
    bars_fp: List[Dict[str, Any]] = []
    for i in range(60):
        if i in (20, 21, 22):
            c, lo, hi, vol = 9.95, 9.90, 10.05, 50
        else:
            c, lo, hi, vol = 10.30, 10.22, 10.38, 120 if i % 2 == 0 else 80
        bars_fp.append(_bar(dates[i], c, hi, lo, c, vol))

    res_fp = detect_range_bottom(
        bars_fp,
        lookback=60,
        max_range_pct=0.35,
        touch_tol_pct=0.02,
        min_touches=2,
        max_touches=6,
        require_up_vol_gt_down=False,
        touch_min_gap_bars=5,
    )
    assert res_fp["touches"] == 1
    assert res_fp["detail"]["touch_bars"] == 3
    assert res_fp["matched"] is False

    # 场景 2：3 轮回踩（第 10~12、28~30、46~48 天），共 9 根触底 K 线，独立回踩应为 3 并命中
    bars_fn: List[Dict[str, Any]] = []
    touch_set = {10, 11, 12, 28, 29, 30, 46, 47, 48}
    for i in range(60):
        if i in touch_set:
            c, lo, hi, vol = 9.95, 9.90, 10.05, 50
        else:
            c, lo, hi, vol = 10.30, 10.22, 10.38, 120 if i % 2 == 0 else 80
        bars_fn.append(_bar(dates[i], c, hi, lo, c, vol))

    res_fn = detect_range_bottom(
        bars_fn,
        lookback=60,
        max_range_pct=0.35,
        touch_tol_pct=0.02,
        min_touches=2,
        max_touches=6,
        require_up_vol_gt_down=False,
        touch_min_gap_bars=5,
    )
    assert res_fn["touches"] == 3
    assert res_fn["detail"]["touch_bars"] == 9
    assert res_fn["matched"] is True


def test_p1_entry_long_horizon_dry_volume_and_candle_quality():
    """P1: 长期持续地量横盘（前 20 日均低量）也能通过缩量检测；假阴线/长上影会被 K 线质量拦截。"""
    cfg = get_default_sbbr_config()
    dates = _date_seq(60)
    # 前 35 天放量 200，后 24 天持续极致地量 50，第 60 天放量 80（量比 1.6）收阳上穿 MA20
    bars: List[Dict[str, Any]] = []
    for i in range(60):
        if i < 35:
            c, o, hi, lo, v = 10.0, 10.0, 10.2, 9.8, 200.0
        elif i < 59:
            c, o, hi, lo, v = 9.8, 9.8, 9.95, 9.7, 50.0
        else:
            # 末日：昨日收盘 9.8 <= MA20(9.8)，今日收阳 10.2 > MA20，放量 80（1.6x）
            o, c, hi, lo, v = 9.85, 10.20, 10.25, 9.80, 80.0
        bars.append(_bar(dates[i], o, hi, lo, c, v))

    ok = detect_entry(bars, {}, bottom_matched=True, config=cfg)
    assert ok["cross_up"] is True
    assert ok["shrink_ok"] is True
    assert ok["expand_ok"] is True
    assert ok["candle_ok"] is True
    assert ok["entry_signal"] is True

    # 改为高开低走假阴线（open=10.5, close=10.2）：应被 candle_ok 拦截
    bars_bear = list(bars)
    bars_bear[-1] = _bar(dates[-1], 10.50, 10.55, 10.15, 10.20, 80.0)
    bear = detect_entry(bars_bear, {}, bottom_matched=True, config=cfg)
    assert bear["candle_ok"] is False
    assert bear["entry_signal"] is False

    # 改为避雷针长上影（open=9.9, close=10.0, high=10.6, low=9.85 -> 上影占比 > 0.5）：应拦截
    bars_wick = list(bars)
    bars_wick[-1] = _bar(dates[-1], 9.90, 10.60, 9.85, 10.00, 80.0)
    wick = detect_entry(bars_wick, {}, bottom_matched=True, config=cfg)
    assert wick["candle_ok"] is False
    assert wick["entry_signal"] is False


def test_p1_panic_mode_decoupled_from_shrink_and_market_sync():
    """P1: 黄金坑模式不再被大盘 5 日继续下跌和前 5 日缩量死锁。"""
    cfg = get_default_sbbr_config()
    dates = _date_seq(35)
    bars: List[Dict[str, Any]] = []
    for i in range(35):
        if i < 33:
            c, o, v = 10.0, 10.0, 100.0
        elif i == 33:
            c, o, v = 9.5, 9.8, 120.0  # 昨日在 MA20 下方且未缩量
        else:
            o, c, v = 9.6, 10.25, 140.0  # 今日放量收阳上穿 MA20
        bars.append(_bar(dates[i], o, max(o, c) + 0.05, min(o, c) - 0.05, c, v))

    # 大盘近 5 日已反弹（+2%），黄金坑模式下仍应允许入场
    res = detect_entry(
        bars,
        [0.005] * 10,
        bottom_matched=True,
        config=cfg,
        bottom_mode="panic_accumulation",
    )
    assert res["market_ok"] is False
    assert res["entry_signal"] is True


def test_p1_size_filter_excludes_st_and_low_liquidity():
    """P1: 做小过滤默认排除 ST 股与 20 日均成交额低于 3000 万的僵尸股。"""
    cfg = get_default_sbbr_config()
    st_res = evaluate_size(
        total_shares=1e9,
        free_float_shares=6e8,
        close=10.0,
        config=cfg,
        name="*ST示例",
        avg_amount_20d_wan=8000.0,
    )
    assert st_res["size_ok"] is False
    assert st_res["size_reason"] == "st_excluded"

    low_liq = evaluate_size(
        total_shares=1e9,
        free_float_shares=6e8,
        close=10.0,
        config=cfg,
        name="正常科技",
        avg_amount_20d_wan=1200.0,
    )
    assert low_liq["size_ok"] is False
    assert low_liq["size_reason"] == "low_liquidity"

    ok = evaluate_size(
        total_shares=1e9,
        free_float_shares=6e8,
        close=10.0,
        config=cfg,
        name="正常科技",
        avg_amount_20d_wan=6000.0,
    )
    assert ok["size_ok"] is True


def test_p1_compute_sbbr_score_ranks_high_quality_entry_above_plain_bottom():
    """P1: 连续质量评分能区分优质入场信号与普通筑底票。"""
    s_entry = compute_sbbr_score(
        close=10.2,
        size={"size_ok": True, "total_mv": 80.0},
        bottom={
            "matched": True,
            "mode": "range_accumulation",
            "range_pct": 0.18,
            "touches": 3,
            "support": 9.8,
            "resistance": 11.8,
            "detail": {"up_vol_avg": 150.0, "down_vol_avg": 100.0},
        },
        entry={
            "entry_signal": True,
            "cross_up": True,
            "shrink_ok": True,
            "expand_ok": True,
            "candle_ok": True,
            "volume_ratio": 1.5,
        },
        defense={"defense_low": 9.7},
        structure={"nearest_resistance": 12.0},
    )
    s_plain = compute_sbbr_score(
        close=10.2,
        size={"size_ok": True, "total_mv": 280.0},
        bottom={
            "matched": True,
            "mode": "range_accumulation",
            "range_pct": 0.34,
            "touches": 5,
            "support": 9.0,
            "resistance": 10.5,
            "detail": {"up_vol_avg": 105.0, "down_vol_avg": 100.0},
        },
        entry={"entry_signal": False},
        defense=None,
        structure={},
    )
    assert 0 <= s_plain["total"] < s_entry["total"] <= 100
    assert s_entry["total"] >= 75.0


def test_p2_dynamic_defense_breakeven_and_trailing():
    """P2: 持仓盈利达 +15% 自动上移保本止损，达 +30% 启动移动回撤止盈。"""
    cfg = get_default_sbbr_config()
    dates = _date_seq(10)

    # 未达 +15%：维持初始防守
    post_init = [_bar(dates[0], 10.0, 10.5, 9.8, 10.4, 100)]
    b0 = calc_effective_defense_band(9.8, 10.0, post_init, cfg)
    assert b0["defense_mode"] == "initial"
    assert b0["defense_low"] < 9.8

    # 涨至 +18%：触发保本止损（entry * 1.01 = 10.1）
    post_be = [
        _bar(dates[0], 10.0, 10.5, 9.9, 10.4, 100),
        _bar(dates[1], 10.4, 11.8, 10.4, 11.6, 120),
    ]
    b1 = calc_effective_defense_band(9.8, 10.0, post_be, cfg)
    assert b1["defense_mode"] == "breakeven"
    assert abs(b1["defense_low"] - 10.1) < 1e-6

    # 涨至 +40%（高点 14.0）：触发移动回撤止盈（14.0 * 0.90 = 12.6）
    post_tr = post_be + [_bar(dates[2], 11.6, 14.0, 11.5, 13.8, 150)]
    b2 = calc_effective_defense_band(9.8, 10.0, post_tr, cfg)
    assert b2["defense_mode"] == "trailing"
    assert abs(b2["defense_low"] - 12.6) < 1e-6


def test_p2_atr_defense_buffer_clamped():
    """P2: ATR 自适应防守缓冲钳制在 [buffer_min_pct, buffer_max_pct] 内。"""
    cfg = get_default_sbbr_config()
    dates = _date_seq(20)
    # 极高波动日内振幅 12% -> 应钳制到上限 5%
    high_vol_bars = [_bar(dates[i], 10.0, 11.2, 9.8, 10.0, 100) for i in range(20)]
    band_hi = calc_defense_band(10.0, cfg, bars=high_vol_bars)
    assert abs(band_hi["buffer_pct"] - 0.05) < 1e-6

    # 极低波动日内振幅 0.5% -> 应钳制到下限 2%
    low_vol_bars = [_bar(dates[i], 10.0, 10.03, 9.98, 10.0, 100) for i in range(20)]
    band_lo = calc_defense_band(10.0, cfg, bars=low_vol_bars)
    assert abs(band_lo["buffer_pct"] - 0.02) < 1e-6


def test_p3_backtest_costs_and_limit_guards():
    """P3: 回测正确扣除双边手续费与滑点，并能识别一字涨跌停。"""
    cfg = get_default_sbbr_config()
    ret = _net_return(10.0, 11.0, cfg)
    assert abs(ret["gross_pnl_pct"] - 0.10) < 1e-9
    # 双边各 5bps 手续费 + 5bps 滑点 = 约 20bps 成本
    assert ret["pnl_pct"] < ret["gross_pnl_pct"]
    assert abs(ret["cost_bps_roundtrip"] - 20.0) < 1e-6

    assert _is_limit_up_one_word(_bar("2024-01-02", 11.0, 11.0, 11.0, 11.0, 10), 10.0) is True
    assert _is_limit_up_one_word(_bar("2024-01-02", 10.5, 11.0, 10.4, 11.0, 100), 10.0) is False
    assert _is_limit_down_one_word(_bar("2024-01-02", 9.0, 9.0, 9.0, 9.0, 10), 10.0) is True


def test_p3_simulate_trades_skips_one_word_limit_up_and_deducts_cost():
    """P3: 交易模拟跳过 T+1 一字涨停并扣除成本、输出毛/净收益率。"""
    dates = _date_seq(15)

    class _MockBTLoader:
        def load_bars(self, code, end_date=None, limit=120):
            if code == "000001":
                # 正常次日开盘买入，随后触发目标价
                bars = [_bar(dates[i], 10.0, 10.2, 9.8, 10.0, 100) for i in range(5)]
                bars.append(_bar(dates[5], 10.0, 10.3, 9.9, 10.2, 100))  # T+1 entry=10.0
                bars.append(_bar(dates[6], 10.2, 11.6, 10.1, 11.5, 120))  # hit target 12%
                bars.append(_bar(dates[7], 11.5, 11.7, 11.2, 11.4, 100))
                return bars
            else:
                # 000002: T+1 一字涨停无法买入
                bars = [_bar(dates[i], 10.0, 10.2, 9.8, 10.0, 100) for i in range(5)]
                bars.append(_bar(dates[5], 11.0, 11.0, 11.0, 11.0, 10))
                bars.append(_bar(dates[6], 11.2, 11.5, 11.0, 11.4, 100))
                return bars

    samples = [
        {"code": "000001", "name": "正常股", "date": dates[4], "close": 10.0, "entry_low": 9.8},
        {"code": "000002", "name": "一字板", "date": dates[4], "close": 10.0, "entry_low": 9.8},
    ]
    summary = _simulate_trades(_MockBTLoader(), samples, horizon=10, target_pct=0.12, cfg=get_default_sbbr_config())
    assert summary["total_trades"] == 1
    tr = summary["details_preview"][0]
    assert tr["code"] == "000001"
    assert tr["exit_reason"] == "target"
    assert tr["pnl_pct"] < tr["gross_pnl_pct"]


def test_p3_long_horizon_signals_not_truncated_and_multi_year_preserved():
    """P3: 长周期回测复用 bars_cache，早期历史信号不被倒序 LIMIT 截断，且同股跨年多次独立信号均被评估。"""
    dates = _date_seq(300, start="2024-01-01")
    bars = [_bar(dates[i], 10.0, 10.2, 9.8, 10.0, 100) for i in range(300)]
    # 两次相隔 150 天的独立信号，各自次日买入后第 3 天触及目标 +15%
    bars[22] = _bar(dates[22], 10.2, 11.6, 10.1, 11.5, 120)
    bars[172] = _bar(dates[172], 10.2, 11.6, 10.1, 11.5, 120)
    bars_cache = {"000001": bars}
    samples = [
        {"code": "000001", "name": "跨年股", "date": dates[20], "close": 10.0, "entry_low": 9.8, "sbbr_score": 80.0},
        {"code": "000001", "name": "跨年股", "date": dates[170], "close": 10.0, "entry_low": 9.8, "sbbr_score": 82.0},
    ]

    class _NoQueryLoader:
        def load_bars(self, *args, **kwargs):
            raise AssertionError("复用 bars_cache 时不应回库查询")

    hr = _hit_rate(_NoQueryLoader(), samples, horizon=60, target_pct=0.12, cfg=get_default_sbbr_config(), bars_cache=bars_cache)
    assert hr["total_samples"] == 2
    assert hr["hit_count"] == 2

    sim = _simulate_trades(_NoQueryLoader(), samples, horizon=60, target_pct=0.12, cfg=get_default_sbbr_config(), bars_cache=bars_cache)
    assert sim["total_trades"] == 2
    assert sim["win_rate"] == 1.0



