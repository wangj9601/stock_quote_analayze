# -*- coding: utf-8 -*-
"""交易级 SMC 过滤：等级、价区、超幅、排除未确认位移。"""

from __future__ import annotations

from backend_core.analysis.smc_events.trade_grade import (
    classify_trade_grade,
    filter_trade_grade_rows,
    is_trade_grade,
)


def _row(**kwargs):
    base = {
        "code": "600000",
        "trade_date": "2026-12-11",
        "event_key": "choch_bullish",
        "event_type": "choch",
        "direction": "bullish",
        "excess_pct": 1.2,
        "active_ob_count": 1,
        "nearest_ob_direction": "bullish",
        "nearest_ob_low": 10.0,
        "nearest_ob_high": 10.5,
        "open_fvg_count": 0,
        "nearest_fvg_direction": None,
        "nearest_fvg_low": None,
        "nearest_fvg_high": None,
    }
    base.update(kwargs)
    return base


def test_choch_with_ob_is_grade_a():
    payload, reason = classify_trade_grade(_row())
    assert reason is None
    assert payload["trade_grade"] == "A"
    assert payload["trade_side"] == "long"
    assert payload["trade_zone_kind"] == "ob"


def test_choch_with_fvg_only_is_grade_b():
    payload, reason = classify_trade_grade(
        _row(
            active_ob_count=0,
            nearest_ob_direction=None,
            nearest_ob_low=None,
            nearest_ob_high=None,
            open_fvg_count=1,
            nearest_fvg_direction="bullish",
            nearest_fvg_low=9.8,
            nearest_fvg_high=10.1,
        )
    )
    assert reason is None
    assert payload["trade_grade"] == "B"


def test_bos_disabled_by_default_and_requires_ob_when_enabled():
    disabled, reason0 = classify_trade_grade(
        _row(event_key="bos_bullish", event_type="bos")
    )
    assert disabled is None
    assert reason0 == "bos_continuation_disabled"

    ok, reason = classify_trade_grade(
        _row(
            event_key="bos_bullish",
            event_type="bos",
            active_ob_count=0,
            nearest_ob_direction=None,
            open_fvg_count=1,
            nearest_fvg_direction="bullish",
            nearest_fvg_low=9.8,
            nearest_fvg_high=10.1,
        ),
        include_bos_continuation=True,
    )
    assert ok is None
    assert reason == "bos_requires_aligned_ob"

    payload, reason2 = classify_trade_grade(
        _row(event_key="bos_bullish", event_type="bos"),
        include_bos_continuation=True,
    )
    assert reason2 is None
    assert payload["trade_grade"] == "C"


def test_reject_unconfirmed_and_weak_excess():
    assert not is_trade_grade(_row(event_key="structure_shift_unconfirmed"))
    assert not is_trade_grade(_row(excess_pct=0.2))


def test_reject_misaligned_zone():
    assert not is_trade_grade(
        _row(
            nearest_ob_direction="bearish",
            open_fvg_count=0,
        )
    )


def test_filter_sorts_and_enriches():
    rows = [
        _row(code="1", trade_date="2026-12-10", excess_pct=1.0),
        _row(code="2", trade_date="2026-12-11", excess_pct=2.0),
        _row(event_key="structure_shift_unconfirmed", code="3"),
    ]
    out = filter_trade_grade_rows(rows)
    assert len(out) == 2
    assert out[0]["code"] == "2"
    assert "trade_hint" in out[0]


def test_filter_same_day_sorts_grade_a_before_b_and_c_and_stronger_excess_first():
    rows = [
        _row(
            code="C1",
            trade_date="2026-12-11",
            event_key="bos_bullish",
            event_type="bos",
            excess_pct=5.0,
        ),
        _row(
            code="B1",
            trade_date="2026-12-11",
            active_ob_count=0,
            nearest_ob_direction=None,
            nearest_ob_low=None,
            nearest_ob_high=None,
            open_fvg_count=1,
            nearest_fvg_direction="bullish",
            nearest_fvg_low=9.8,
            nearest_fvg_high=10.1,
            excess_pct=4.0,
        ),
        _row(code="A_weak", trade_date="2026-12-11", excess_pct=1.2),
        _row(code="A_strong", trade_date="2026-12-11", excess_pct=3.5),
        _row(code="A_prev", trade_date="2026-12-10", excess_pct=9.0),
    ]
    out = filter_trade_grade_rows(rows, include_bos_continuation=True)
    assert [r["code"] for r in out] == ["A_strong", "A_weak", "B1", "C1", "A_prev"]


def test_reject_remote_zone_beyond_max_distance_and_fallback_to_near_fvg():
    # OB 距收盘 15%（> 默认 10%）且无 FVG -> 拒收 zone_too_far
    payload, reason = classify_trade_grade(
        _row(close=12.1, nearest_ob_low=10.0, nearest_ob_high=10.5)
    )
    assert payload is None
    assert reason == "zone_too_far"

    # OB 过远但有近端同向 FVG -> 降级为 B 级使用 FVG
    payload_b, reason_b = classify_trade_grade(
        _row(
            close=12.1,
            nearest_ob_low=10.0,
            nearest_ob_high=10.5,
            open_fvg_count=1,
            nearest_fvg_direction="bullish",
            nearest_fvg_low=11.5,
            nearest_fvg_high=11.9,
        )
    )
    assert reason_b is None
    assert payload_b["trade_grade"] == "B"
    assert payload_b["trade_zone_kind"] == "fvg"
    assert payload_b["trade_zone_distance_pct"] is not None
    assert payload_b["trade_zone_distance_pct"] <= 10.0

    # 放宽阈值到 20% 后原 OB 可评 A 级
    payload_a, reason_a = classify_trade_grade(
        _row(close=12.1, nearest_ob_low=10.0, nearest_ob_high=10.5),
        max_zone_distance_pct=20.0,
    )
    assert reason_a is None
    assert payload_a["trade_grade"] == "A"


def test_choch_ob_with_prior_sweep_upgrades_to_grade_s():
    payload, reason = classify_trade_grade(
        _row(
            trade_date="2026-12-11",
            recent_sweep={
                "trade_date": "2026-12-08",
                "direction": "bullish",
                "pool_side": "sell_side",
                "pool_kind": "equal_lows",
                "pool_price": 9.85,
                "penetration_pct": 0.42,
            },
        )
    )
    assert reason is None
    assert payload["trade_grade"] == "S"
    assert payload["sweep_resonance"] is True
    assert payload["prior_sweep_date"] == "2026-12-08"
    assert payload["prior_sweep_pool_kind"] == "equal_lows"
    assert payload["prior_sweep_pool_price"] == 9.85
    assert "扫单反转共振" in payload["trade_hint"]


def test_choch_ob_with_detail_price_action_sweep_upgrades_to_grade_s():
    payload, reason = classify_trade_grade(
        _row(
            trade_date="2026-12-11",
            detail={
                "price_action": {
                    "sweeps": [
                        {
                            "trade_date": "2026-12-05",
                            "direction": "bullish",
                            "pool_side": "sell_side",
                            "pool_kind": "swing_low",
                            "pool_price": 9.7,
                        },
                        {
                            "trade_date": "2026-12-09",
                            "direction": "bullish",
                            "pool_side": "sell_side",
                            "pool_kind": "equal_lows",
                            "pool_price": 9.9,
                        },
                    ]
                }
            },
        )
    )
    assert reason is None
    assert payload["trade_grade"] == "S"
    assert payload["prior_sweep_date"] == "2026-12-09"
    assert payload["prior_sweep_pool_price"] == 9.9


def test_sweep_direction_mismatch_or_out_of_window_stays_grade_a():
    # 方向相反 -> 不升格
    p_opp, r_opp = classify_trade_grade(
        _row(
            trade_date="2026-12-11",
            recent_sweep={"trade_date": "2026-12-09", "direction": "bearish", "pool_price": 11.2},
        )
    )
    assert r_opp is None
    assert p_opp["trade_grade"] == "A"
    assert p_opp["sweep_resonance"] is False

    # 超出默认 14 自然日窗口 -> 不升格
    p_old, r_old = classify_trade_grade(
        _row(
            trade_date="2026-12-11",
            recent_sweep={"trade_date": "2026-11-20", "direction": "bullish", "pool_price": 9.5},
        )
    )
    assert r_old is None
    assert p_old["trade_grade"] == "A"

    # 事件日之后的未来扫单 -> 严禁倒推
    p_future, r_future = classify_trade_grade(
        _row(
            trade_date="2026-12-11",
            recent_sweep={"trade_date": "2026-12-12", "direction": "bullish", "pool_price": 9.8},
        )
    )
    assert r_future is None
    assert p_future["trade_grade"] == "A"


def test_filter_same_day_sorts_grade_s_before_a_b_c():
    rows = [
        _row(code="A_strong", trade_date="2026-12-11", excess_pct=4.5),
        _row(
            code="S_mild",
            trade_date="2026-12-11",
            excess_pct=1.1,
            recent_sweep={"trade_date": "2026-12-09", "direction": "bullish", "pool_price": 9.9},
        ),
        _row(
            code="B1",
            trade_date="2026-12-11",
            active_ob_count=0,
            nearest_ob_direction=None,
            nearest_ob_low=None,
            nearest_ob_high=None,
            open_fvg_count=1,
            nearest_fvg_direction="bullish",
            nearest_fvg_low=9.8,
            nearest_fvg_high=10.1,
            excess_pct=3.0,
        ),
    ]
    out = filter_trade_grade_rows(rows)
    assert [r["code"] for r in out] == ["S_mild", "A_strong", "B1"]
    assert [r["trade_grade"] for r in out] == ["S", "A", "B"]


def test_storage_query_and_export_with_grade_s_and_only_grade_s():
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    from backend_core.analysis.smc_events.storage import (
        export_smc_events_rows,
        query_smc_events,
    )

    eng = create_engine("sqlite:///:memory:")
    SessionLocal = sessionmaker(bind=eng)
    db = SessionLocal()
    try:
        db.execute(
            text(
                """
                CREATE TABLE smc_structure_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code TEXT, name TEXT, market_type TEXT, period TEXT, trade_date TEXT,
                    event_type TEXT, direction TEXT, event_key TEXT, event_key_label TEXT,
                    level REAL, level_date TEXT, close REAL, excess_pct REAL, buffer_mult REAL, atr REAL,
                    trend TEXT, trend_label TEXT, structure_bias TEXT, structure_bias_label TEXT, price_adjust TEXT,
                    active_ob_count INTEGER, open_fvg_count INTEGER,
                    nearest_ob_direction TEXT, nearest_ob_low REAL, nearest_ob_high REAL,
                    nearest_fvg_direction TEXT, nearest_fvg_low REAL, nearest_fvg_high REAL,
                    smc_summary TEXT, detail TEXT, created_at TEXT, updated_at TEXT
                )
                """
            )
        )
        db.execute(
            text(
                """
                CREATE TABLE smc_liquidity_sweeps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code TEXT, name TEXT, market_type TEXT, period TEXT, trade_date TEXT,
                    direction TEXT, direction_label TEXT, pool_side TEXT, pool_kind TEXT,
                    pool_price REAL, pool_date TEXT, wick REAL, close REAL, penetration_pct REAL,
                    price_adjust TEXT, detail TEXT, created_at TEXT, updated_at TEXT
                )
                """
            )
        )
        # 600001: CHOCH + OB + 前置看涨扫单 -> S 级
        # 600002: CHOCH + OB 无前置扫单 -> A 级
        db.execute(
            text(
                """
                INSERT INTO smc_structure_events (
                    code, name, market_type, period, trade_date,
                    event_type, direction, event_key, event_key_label,
                    level, level_date, close, excess_pct, buffer_mult, atr,
                    trend, trend_label, structure_bias, structure_bias_label, price_adjust,
                    active_ob_count, open_fvg_count,
                    nearest_ob_direction, nearest_ob_low, nearest_ob_high,
                    smc_summary, detail
                ) VALUES
                ('600001', '共振股', 'CN', 'daily', '2026-12-11',
                 'choch', 'bullish', 'choch_bullish', '看涨性质转换',
                 10.5, '2026-12-01', 10.8, 2.85, 1.005, 0.3,
                 'transition', '趋势转换', 'bearish', '看跌', 'qfq',
                 1, 0, 'bullish', 10.0, 10.4, 'summary1', '{}'),
                ('600002', '普通A股', 'CN', 'daily', '2026-12-11',
                 'choch', 'bullish', 'choch_bullish', '看涨性质转换',
                 20.0, '2026-12-01', 20.6, 3.0, 1.005, 0.5,
                 'transition', '趋势转换', 'bearish', '看跌', 'qfq',
                 1, 0, 'bullish', 19.5, 20.1, 'summary2', '{}')
                """
            )
        )
        db.execute(
            text(
                """
                INSERT INTO smc_liquidity_sweeps (
                    code, name, market_type, period, trade_date,
                    direction, direction_label, pool_side, pool_kind,
                    pool_price, pool_date, wick, close, penetration_pct,
                    price_adjust, detail
                ) VALUES
                ('600001', '共振股', 'CN', 'daily', '2026-12-08',
                 'bullish', '看涨扫单', 'sell_side', 'equal_lows',
                 9.85, '2026-11-25', 9.78, 9.95, 0.71, 'qfq', '{}')
                """
            )
        )
        db.commit()

        res_all = query_smc_events(db, trade_date="2026-12-11", trade_grade=True)
        assert res_all["total"] == 2
        by_code = {it["code"]: it for it in res_all["items"]}
        assert by_code["600001"]["trade_grade"] == "S"
        assert by_code["600001"]["sweep_resonance"] is True
        assert by_code["600001"]["prior_sweep_date"] == "2026-12-08"
        assert "recent_sweep" not in by_code["600001"]
        assert by_code["600002"]["trade_grade"] == "A"
        assert by_code["600002"]["sweep_resonance"] is False

        res_s = query_smc_events(
            db, trade_date="2026-12-11", trade_grade=True, only_grade_s=True
        )
        assert res_s["total"] == 1
        assert [it["code"] for it in res_s["items"]] == ["600001"]
        assert res_s["items"][0]["trade_grade"] == "S"

        exp_s = export_smc_events_rows(
            db, trade_date="2026-12-11", trade_grade=True, only_grade_s=True
        )
        assert len(exp_s) == 1
        assert exp_s[0]["code"] == "600001"
        assert exp_s[0]["trade_grade"] == "S"
    finally:
        db.close()
