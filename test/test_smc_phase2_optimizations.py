# -*- coding: utf-8 -*-
"""SMC 二期演进优化（P0/P1/P2）单元测试。"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend_core.analysis.smc_engine import (
    analyze_smc,
    compute_premium_discount,
    detect_fvgs,
    detect_order_blocks,
    detect_structure_events,
)
from backend_core.analysis.swing_zigzag import wilder_atr, wilder_atr_series
from backend_core.strategies.execution import unfillable_limit_up
from backend_core.strategies.smc.backtest_factor_report import build_factor_report
from backend_core.strategies.smc.data_loader import SMCDataLoader
from backend_core.strategies.smc.entry_detector import detect_entry


def _make_bars(n: int = 30, base: float = 10.0):
    d0 = date(2025, 1, 2)
    bars = []
    for i in range(n):
        c = base + (i % 5) * 0.2
        bars.append(
            {
                "index": i,
                "date": (d0 + timedelta(days=i)).isoformat(),
                "open": round(c - 0.1, 2),
                "high": round(c + 0.3, 2),
                "low": round(c - 0.3, 2),
                "close": round(c, 2),
                "volume": 1000.0,
            }
        )
    return bars


def test_p0_preload_weekly_bear_dates_point_in_time():
    """P0.1：周线看跌仅对事件日及之后生效，绝不前视，出现看涨事件即解除。"""
    engine = create_engine("sqlite:///:memory:")
    Session = sessionmaker(bind=engine)
    db = Session()
    try:
        db.execute(
            text(
                """
                CREATE TABLE smc_structure_events (
                    code TEXT,
                    market_type TEXT,
                    period TEXT,
                    trade_date TEXT,
                    direction TEXT,
                    structure_bias TEXT,
                    trend TEXT
                )
                """
            )
        )
        db.execute(
            text(
                """
                INSERT INTO smc_structure_events
                (code, market_type, period, trade_date, direction, structure_bias, trend)
                VALUES
                ('000001', 'CN', 'weekly', '2025-03-07', 'bearish', 'bearish', 'downtrend'),
                ('000001', 'CN', 'weekly', '2025-04-04', 'bullish', 'bullish', 'uptrend')
                """
            )
        )
        db.commit()

        loader = SMCDataLoader()
        bear_map = loader.preload_weekly_bear_dates(
            db,
            codes=["000001"],
            target_dates=[
                "2025-03-06",  # 周线看跌前一日：不可前视
                "2025-03-07",  # 周线看跌当日：命中
                "2025-03-20",  # 45天内仍为看跌：命中
                "2025-04-04",  # 已有新周线看涨覆盖：不再看跌
            ],
            market_type="CN",
        )
        assert bear_map.get("000001") == {"2025-03-07", "2025-03-20"}
    finally:
        db.close()


def test_p0_max_events_none_returns_full_events():
    """P0.2：analyze_smc(max_events=None) 不受默认 12 条截断限制。"""
    d0 = date(2024, 1, 2)
    bars = []
    labeled = []
    # 构造 16 次清晰交替波段突破
    price = 10.0
    idx = 0
    for cycle in range(16):
        # 4 根拉升形成高点，再 4 根回落形成低点
        for step in range(4):
            price += 0.6
            bars.append(
                {
                    "date": (d0 + timedelta(days=idx)).isoformat(),
                    "open": round(price - 0.2, 2),
                    "high": round(price + 0.1, 2),
                    "low": round(price - 0.3, 2),
                    "close": round(price, 2),
                    "volume": 1000.0,
                }
            )
            idx += 1
        labeled.append(
            {
                "index": idx - 1,
                "kind": "high",
                "price": bars[-1]["high"],
                "date": bars[-1]["date"],
                "structure": "HH" if cycle > 0 else "—",
            }
        )
        for step in range(4):
            price -= 0.45
            bars.append(
                {
                    "date": (d0 + timedelta(days=idx)).isoformat(),
                    "open": round(price + 0.2, 2),
                    "high": round(price + 0.3, 2),
                    "low": round(price - 0.1, 2),
                    "close": round(price, 2),
                    "volume": 1000.0,
                }
            )
            idx += 1
        labeled.append(
            {
                "index": idx - 1,
                "kind": "low",
                "price": bars[-1]["low"],
                "date": bars[-1]["date"],
                "structure": "HL" if cycle > 0 else "—",
            }
        )

    res_default = analyze_smc(bars, labeled, confirm_right=1)
    res_full = analyze_smc(bars, labeled, confirm_right=1, max_events=None)
    assert len(res_default["events"]) <= 12
    assert len(res_full["events"]) > 12


def test_p0_unfillable_limit_up_constraint():
    """P0.3：主板一字涨停判定不可成交。"""
    assert unfillable_limit_up("600519", 10.0, {"open": 11.0, "low": 11.0, "high": 11.0, "close": 11.0}) is True
    assert unfillable_limit_up("600519", 10.0, {"open": 10.5, "low": 10.2, "high": 11.0, "close": 11.0}) is False


def test_p1_premium_discount_and_entry_guard():
    """P1.1：折价/溢价区计算 + 回踩入场阶段可选高位过滤。"""
    bars = _make_bars(10)
    labeled = [
        {"index": 2, "kind": "low", "price": 10.0, "date": bars[2]["date"]},
        {"index": 6, "kind": "high", "price": 20.0, "date": bars[6]["date"]},
    ]
    pd_low = compute_premium_discount(bars, labeled, last_close=13.0)
    assert pd_low["ok"] is True
    assert pd_low["zone"] == "discount"
    assert pd_low["position_pct"] == 30.0

    pd_high = compute_premium_discount(bars, labeled, last_close=18.5)
    assert pd_high["zone"] == "premium"
    assert pd_high["position_pct"] == 85.0

    setup = {
        "ok": True,
        "setup_ok": True,
        "event": {"event_key": "choch_bullish"},
        "retest_value": "held",
        "retest": {"confirmation": {"confirmed": True, "pattern": "pin_bar_bull"}},
        "trade_plan": {"valid": True, "rr_tp2": 2.5, "risk_pct": 5.0},
        "zone": {"kind": "ob", "low": 17.5, "high": 18.2},
        "pd_zone": "premium",
        "pd_position_pct": 85.0,
    }
    # 关闭折价过滤时放行
    e_open = detect_entry(setup, bars, config={"require_discount_on_entry": False})
    assert e_open["entry_signal"] is True
    # 默认配置（require_discount_on_entry=True, max_entry_pd_pct=55.0）拦截溢价区追单
    e_default = detect_entry(setup, bars)
    assert e_default["entry_signal"] is False
    # 折价区（<=55%）放行
    setup_low = {**setup, "pd_zone": "discount", "pd_position_pct": 35.0, "trade_grade": "S"}
    assert detect_entry(setup_low, bars)["entry_signal"] is True


def test_p1_ob_extra_metrics_and_factor_report():
    """P1.2 & P1.3：OB 附加实体区/量比/超宽/一字板标记 + 回测因子归因新分组。"""
    bars = _make_bars(25, base=10.0)
    # 第 20 根放量阴线作为 OB，区间宽 > 8%
    bars[20].update({"open": 10.4, "close": 10.1, "high": 10.6, "low": 9.6, "volume": 2500.0})
    events = [
        {
            "type": "choch",
            "direction": "bullish",
            "event_key": "choch_bullish",
            "bar_index": 22,
            "bar_date": bars[22]["date"],
            "leg_start_index": 18,
        }
    ]
    obs = detect_order_blocks(bars, events)
    assert len(obs) == 1
    ob = obs[0]
    assert ob["low"] == 9.6 and ob["high"] == 10.6
    assert ob["body_low"] == 10.1 and ob["body_high"] == 10.4
    assert ob["wide_zone"] is True
    assert ob["volume_confirmed"] is True
    assert ob["volume_ratio"] >= 2.0
    assert ob["limit_locked"] is False

    trades = [
        {
            "signal_type": "SMC_RETEST_CONFIRM",
            "trade_grade": "S",
            "exit_reason": "tp2_liq",
            "return_pct": 8.0,
            "hold_days": 5,
            "detail": {
                "displacement_kind": "strong_impulse",
                "pd_zone": "discount",
                "weekly_bear": False,
                "ob_volume_confirmed": True,
                "market_regime": "bull",
            },
        },
        {
            "signal_type": "SMC_RETEST_CONFIRM",
            "trade_grade": "A",
            "exit_reason": "stop_loss",
            "return_pct": -4.0,
            "hold_days": 3,
            "detail": {
                "displacement_kind": "fvg",
                "pd_zone": "premium",
                "weekly_bear": True,
                "ob_volume_confirmed": False,
                "market_regime": "bear",
            },
        },
    ]
    rep = build_factor_report(trades)
    assert "strong_impulse" in rep["by_displacement_kind"]
    assert "discount" in rep["by_pd_zone"]
    assert "weekly_bear" in rep["by_weekly_bear"]
    assert "vol_confirmed" in rep["by_ob_volume"]
    assert "bull" in rep["by_market_regime"]


def test_p2_rolling_atr_and_stock_only_ex_div_guard():
    """P2：滚动 ATR 无前视 + 个股无复权除权保护（不误伤指数/板块）。"""
    d0 = date(2025, 1, 2)
    parsed = [
        (d0 + timedelta(days=i), 10.0 + i * 0.1 + 0.5, 10.0 + i * 0.1 - 0.5, 10.0 + i * 0.1)
        for i in range(20)
    ]
    series = wilder_atr_series(parsed)
    assert len(series) == 20
    assert series[0] is None
    assert series[-1] == wilder_atr(parsed)

    # 构造除权日大断层（下跌 20%）
    bars = [
        {"index": 0, "date": "2025-01-02", "open": 20.0, "high": 20.2, "low": 19.8, "close": 20.0},
        {"index": 1, "date": "2025-01-03", "open": 20.0, "high": 20.1, "low": 19.9, "close": 20.0},
        {"index": 2, "date": "2025-01-06", "open": 15.8, "high": 16.0, "low": 15.5, "close": 15.9},
    ]
    # 默认关闭：仍产生看跌 FVG
    assert len(detect_fvgs(bars, price_adjust="none", guard_ex_dividend_gap=False)) == 1
    # 开启保护且为个股：跳过除权假看跌 FVG
    assert len(detect_fvgs(bars, price_adjust="none", is_index_or_board=False, guard_ex_dividend_gap=True)) == 0
    # 指数/板块强制不拦截
    assert len(detect_fvgs(bars, price_adjust="none", is_index_or_board=True, guard_ex_dividend_gap=True)) == 1


def test_closure_weekly_bear_direction_and_long_horizon():
    """收口：周线以最新事件 direction 为准（不被未翻转的 bias 误判），且 >45 天持续看跌不失效。"""
    engine = create_engine("sqlite:///:memory:")
    Session = sessionmaker(bind=engine)
    db = Session()
    try:
        db.execute(
            text(
                """
                CREATE TABLE smc_structure_events (
                    code TEXT, market_type TEXT, period TEXT, trade_date TEXT,
                    event_key TEXT, direction TEXT, structure_bias TEXT, trend TEXT
                )
                """
            )
        )
        db.execute(
            text(
                """
                INSERT INTO smc_structure_events
                (code, market_type, period, trade_date, event_key, direction, structure_bias, trend)
                VALUES
                ('000001', 'CN', 'weekly', '2025-01-10', 'bos_bearish', 'bearish', 'bearish', 'downtrend'),
                ('000001', 'CN', 'weekly', '2025-04-18', 'choch_bullish', 'bullish', 'bearish', 'downtrend'),
                ('000001', 'CN', 'daily',  '2025-03-12', 'choch_bearish', 'bearish', 'bearish', 'downtrend')
                """
            )
        )
        db.commit()
        loader = SMCDataLoader()
        bear_map = loader.preload_weekly_bear_dates(
            db,
            codes=["000001"],
            target_dates=[
                "2025-03-20",  # 距 01-10 已 69 天（>45天）：仍保持看跌
                "2025-04-18",  # 周线已出 choch_bullish（尽管 bias 仍 bearish）：立即解除看跌
            ],
            market_type="CN",
        )
        assert bear_map.get("000001") == {"2025-03-20"}

        # 点时日线看跌 CHOCH 读取（按单股覆盖度返回）
        pit_choch, covered = loader.preload_daily_bearish_choch_dates(
            db, codes=["000001", "000002"], start_date="2025-03-01", end_date="2025-04-01", market_type="CN"
        )
        assert pit_choch == {"000001": {"2025-03-12"}}
        assert covered == {"000001"}
        assert "000002" not in covered
    finally:
        db.close()


def test_closure_trace_row_restores_weekly_bear_and_pd():
    """收口：trace_store.row_to_dict 正确恢复 weekly_bear 与 pd_zone。"""
    from types import SimpleNamespace
    from backend_core.strategies.smc.trace_store import row_to_dict

    fake_row = SimpleNamespace(
        id=1,
        code="000001",
        name="平安银行",
        market_type="CN",
        trade_date=date(2025, 3, 20),
        config_id=1,
        signal_type="SMC_RETEST_CONFIRM",
        setup_ok=True,
        entry_signal=True,
        score=78.0,
        close_price=12.5,
        trade_grade="S",
        sweep_resonance=True,
        idm_detected=False,
        retest_pattern="pin_bar_bull",
        zone_kind="ob",
        zone_low=12.0,
        zone_high=12.4,
        stop_loss=11.8,
        tp1=13.5,
        tp2=14.5,
        rr_tp2=2.8,
        risk_pct=5.6,
        detail={
            "weekly_bear": True,
            "premium_discount": {"zone": "discount", "position_pct": 32.5},
        },
        updated_at=None,
    )
    d = row_to_dict(fake_row)
    assert d["weekly_bear"] is True
    assert d["pd_zone"] == "discount"
    assert d["pd_position_pct"] == 32.5


def test_closure_merged_ob_aggregates_extra_fields():
    """收口：合并 OB 后实体区、高度、一字板与量能字段与并集高低点自洽。"""
    from backend_core.analysis.smc_engine import merge_order_blocks

    m1 = {
        "direction": "bullish",
        "status": "active",
        "low": 10.0,
        "high": 10.6,
        "body_low": 10.1,
        "body_high": 10.4,
        "limit_locked": False,
        "volume_confirmed": True,
        "volume_ratio": 1.8,
        "bar_date": "2025-01-05",
        "bar_index": 5,
    }
    m2 = {
        "direction": "bullish",
        "status": "active",
        "low": 10.2,
        "high": 11.0,
        "body_low": 10.3,
        "body_high": 10.9,
        "limit_locked": True,
        "volume_confirmed": False,
        "volume_ratio": 0.9,
        "bar_date": "2025-01-08",
        "bar_index": 8,
    }
    merged = merge_order_blocks([m1, m2], last_close=11.2)
    assert len(merged) == 1
    ob = merged[0]
    assert ob["low"] == 10.0 and ob["high"] == 11.0
    assert ob["body_low"] == 10.1 and ob["body_high"] == 10.9
    assert ob["wide_zone"] is True
    assert ob["limit_locked"] is False
    assert ob["volume_confirmed"] is True
    assert ob["volume_ratio"] == 1.8


def test_closure_preload_market_regime():
    """收口：大盘指数相对 MA20 划分 bull/bear。"""
    engine = create_engine("sqlite:///:memory:")
    Session = sessionmaker(bind=engine)
    db = Session()
    try:
        db.execute(
            text("CREATE TABLE index_historical_quotes (ts_code TEXT, trade_date TEXT, close REAL)")
        )
        d0 = date(2025, 1, 2)
        for i in range(25):
            # 稳步上涨，均在线上 -> bull
            db.execute(
                text("INSERT INTO index_historical_quotes VALUES ('000300.SH', :d, :c)"),
                {"d": (d0 + timedelta(days=i)).isoformat(), "c": 3500.0 + i * 10.0},
            )
        db.commit()
        loader = SMCDataLoader()
        reg = loader.preload_market_regime(
            db, start_date="2025-01-20", end_date="2025-01-26", market_type="CN"
        )
        assert reg.get("2025-01-26") == "bull"
    finally:
        db.close()


def test_purified_entry_filters_shrink_hold_and_none_grade():
    """提纯规则：拦截 shrink_hold_bull、拦截 trade_grade=None，保留 pin_bar/engulfing + 折价区。"""
    bars = _make_bars(10)
    base = {
        "ok": True,
        "setup_ok": True,
        "event": {"event_key": "choch_bullish"},
        "retest_value": "held",
        "retest": {"confirmation": {"confirmed": True, "pattern": "pin_bar_bull"}},
        "trade_plan": {"valid": True, "rr_tp2": 2.5, "risk_pct": 5.0},
        "zone": {"kind": "ob", "low": 10.0, "high": 10.5},
        "pd_zone": "discount",
        "pd_position_pct": 38.0,
        "trade_grade": "S",
        "displacement": {"kind": "strong_impulse"},
    }
    res_ok = detect_entry(base, bars)
    assert res_ok["entry_signal"] is True

    # 1) shrink_hold_bull 被默认配置拦截
    res_shrink = detect_entry(
        {**base, "retest": {"confirmation": {"confirmed": True, "pattern": "shrink_hold_bull"}}},
        bars,
    )
    assert res_shrink["entry_signal"] is False

    # 2) trade_grade=None 被默认配置拦截
    res_no_grade = detect_entry({**base, "trade_grade": None}, bars)
    assert res_no_grade["entry_signal"] is False

    # 3) strong_impulse 评分高于 fvg
    res_fvg = detect_entry({**base, "displacement": {"kind": "fvg"}}, bars)
    assert res_ok["score"] > res_fvg["score"]


def test_ob_zone_mode_recomputes_trade_plan(monkeypatch):
    """专项断言：ob_zone_mode='mid_upper' 改写买区后，同步重算 trade_plan 的 stop_loss 与 rr_tp2。"""
    from backend_core.strategies.smc import setup_detector

    bars = _make_bars(20, base=10.0)
    bars[15].update({"open": 10.5, "high": 11.0, "low": 9.8, "close": 10.8})
    bars[18].update({"open": 10.7, "high": 10.9, "low": 10.4, "close": 10.6})
    bars[19].update({"open": 10.6, "high": 10.8, "low": 10.45, "close": 10.65})

    fake_ms = {
        "ok": True,
        "asof": bars[-1]["date"],
        "last_close": 10.65,
        "atr": 0.3,
        "smc": {
            "ok": True,
            "last_event": {
                "event_key": "choch_bullish",
                "type": "choch",
                "direction": "bullish",
                "bar_index": 14,
                "bar_date": bars[14]["date"],
                "level": 10.2,
                "close": 10.5,
                "excess_pct": 2.94,
            },
            "order_blocks": [
                {
                    "direction": "bullish",
                    "status": "active",
                    "bar_date": bars[12]["date"],
                    "low": 9.6,
                    "high": 10.6,
                    "mid": 10.1,
                    "body_low": 9.9,
                    "body_high": 10.4,
                    "limit_locked": False,
                    "volume_confirmed": True,
                    "volume_ratio": 1.5,
                    "wide_zone": True,
                }
            ],
            "fvgs": [],
            "premium_discount": {"ok": True, "zone": "discount", "position_pct": 35.0},
            "price_action": {
                "active": {
                    "direction": "bullish",
                    "sweep": {"bar_date": bars[11]["date"], "wick": 10.2, "pool_price": 9.9},
                    "displacement": {"kind": "fvg"},
                    "ob": {"bar_date": bars[12]["date"], "low": 9.6, "high": 10.6},
                    "structure": {
                        "event_key": "choch_bullish",
                        "type": "choch",
                        "direction": "bullish",
                        "bar_index": 14,
                        "bar_date": bars[14]["date"],
                        "level": 10.2,
                        "close": 10.5,
                        "excess_pct": 2.94,
                    },
                    "retest": {
                        "value": "held",
                        "zone": {"kind": "ob", "direction": "bullish", "low": 9.6, "high": 10.6},
                        "confirmation": {"confirmed": True, "pattern": "pin_bar_bull"},
                    },
                    "target": {"price": 12.5, "kind": "swing_high", "side": "buy_side"},
                    "trade_plan": {"valid": True, "stop_loss": 9.55, "rr_tp2": 1.68, "risk_pct": 10.33},
                }
            },
        },
    }
    monkeypatch.setattr(setup_detector, "analyze_market_structure", lambda *a, **kw: fake_ms)

    s_full = setup_detector.detect_setup(bars, code="000001", config={"ob_zone_mode": "full"})
    s_mid = setup_detector.detect_setup(bars, code="000001", config={"ob_zone_mode": "mid_upper"})
    assert s_full["trade_plan"]["stop_loss"] == 9.55
    assert s_mid["zone"]["low"] == 10.1
    # 重算后 stop_loss 上移（风险收窄），不再沿用原 9.55
    assert s_mid["trade_plan"]["stop_loss"] > s_full["trade_plan"]["stop_loss"]
    assert s_mid["trade_plan"]["rr_tp2"] != s_full["trade_plan"]["rr_tp2"]
