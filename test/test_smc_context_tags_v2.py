# -*- coding: utf-8 -*-
"""指数与板块优化 v2 · 阶段 1 单测（同花顺 88 行业归属、交易日滚动窗口、事件优选、sample_bars 透出）。"""

from __future__ import annotations

import json

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend_core.analysis.smc_events.context_tags import build_stock_smc_context
from backend_core.analysis.smc_events.storage import _extract_structure_context


def _make_memory_db():
    engine = create_engine("sqlite:///:memory:")
    Session = sessionmaker(bind=engine)
    db = Session()
    db.execute(
        text(
            """
            CREATE TABLE smc_structure_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT, name TEXT, market_type TEXT, period TEXT, trade_date TEXT,
                event_type TEXT, direction TEXT, event_key TEXT, event_key_label TEXT,
                smc_summary TEXT, trend TEXT, trend_label TEXT, level REAL, excess_pct REAL,
                detail TEXT
            )
            """
        )
    )
    db.execute(
        text(
            """
            CREATE TABLE index_historical_quotes (
                ts_code TEXT, trade_date TEXT, close REAL
            )
            """
        )
    )
    db.execute(
        text(
            """
            CREATE TABLE industry_board_historical_quotes (
                board_code TEXT, trade_date TEXT, close REAL
            )
            """
        )
    )
    db.execute(
        text(
            """
            CREATE TABLE industry_board_constituents (
                stock_code TEXT, board_code TEXT
            )
            """
        )
    )
    db.execute(
        text(
            """
            CREATE TABLE concept_board_constituents (
                stock_code TEXT, board_code TEXT
            )
            """
        )
    )
    db.commit()
    return db


def test_context_tags_ths_88_industry_and_trading_day_lookback():
    db = _make_memory_db()
    # 模拟跨周末交易日历：12-25(周五), 12-28(周一), 12-29(周二), 12-30(周三), 12-31(周四)
    tdays = ["2026-12-25", "2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31"]
    for d in tdays:
        db.execute(text("INSERT INTO index_historical_quotes VALUES ('000300.SH', :d, 4000.0)"), {"d": d})
        db.execute(text("INSERT INTO industry_board_historical_quotes VALUES ('881121', :d, 1500.0)"), {"d": d})
        db.execute(text("INSERT INTO industry_board_historical_quotes VALUES ('881199', :d, 1200.0)"), {"d": d})

    # 600519 同时挂了无行情的 BK0438 与有行情的同花顺 881121 / 881199
    db.execute(text("INSERT INTO industry_board_constituents VALUES ('600519', 'BK0438')"))
    db.execute(text("INSERT INTO industry_board_constituents VALUES ('600519', '881121')"))
    db.execute(text("INSERT INTO industry_board_constituents VALUES ('600519', '881199')"))

    # 宽基 000300.SH 在 12-25（距 12-31 共 4 个交易日，自然日是 6 天！）触发主结构 CHOCH 看涨
    # 并在 12-30 触发一条未确认位移；窗口优选应优先选中 12-25 的主结构 CHOCH
    db.execute(
        text(
            """
            INSERT INTO smc_structure_events
            (code, name, market_type, period, trade_date, event_type, direction, event_key, event_key_label, smc_summary, trend, trend_label, level, excess_pct, detail)
            VALUES
            ('000300.SH', '沪深300', 'CN_IDX', 'daily', '2026-12-25', 'choch', 'bullish', 'choch_bullish', '看涨性质转换', '主结构突破', 'transition', '趋势转换', 3950, 1.2, :d1),
            ('000300.SH', '沪深300', 'CN_IDX', 'daily', '2026-12-30', 'bos', 'bullish', 'structure_shift_unconfirmed', '结构位移未确认', '震荡', 'range', '震荡整理', 3990, 0.5, :d2),
            ('881121', '白酒(同花顺)', 'CN_IND', 'daily', '2026-12-29', 'choch', 'bullish', 'choch_bullish', '看涨性质转换', '行业转多', 'transition', '趋势转换', 1480, 1.8, :d3),
            ('BK0438', '酿酒(东财无行情)', 'CN_IND', 'daily', '2026-12-31', 'bos', 'bearish', 'bos_bearish', '看跌结构延续', '不应命中', 'downtrend', '下降趋势', 1000, -1.5, :d4)
            """
        ),
        {
            "d1": json.dumps({"trend_meta": {"reason": "bull_pair_after_bear"}, "last_event": {"is_internal": False}}),
            "d2": json.dumps({"trend_meta": {"reason": "expanding_range"}, "last_event": {"is_internal": True}}),
            "d3": json.dumps({"trend_meta": {"reason": "bull_pair_after_bear"}, "last_event": {"is_internal": False}}),
            "d4": json.dumps({"trend_meta": {"reason": "lh_ll"}, "last_event": {"is_internal": False}}),
        },
    )
    db.commit()

    # lookback_days=5 按交易日回退应包含 12-25（days_ago=4，尽管自然日相隔 6 天）
    res = build_stock_smc_context(
        db,
        trade_date="2026-12-31",
        stock_codes=["600519"],
        include_index=True,
        include_industry=True,
        include_concepts=False,
        lookback_days=5,
    )
    assert res["industry_standard"] == "ths_88"
    assert len(res["index_events"]) == 1
    idx_ev = res["index_events"][0]
    assert idx_ev["code"] == "000300.SH"
    assert idx_ev["event_key"] == "choch_bullish"
    assert idx_ev["days_ago"] == 4
    assert idx_ev["is_internal"] is False
    assert idx_ev["major_resonance_eligible"] is True

    st = res["by_stock"]["600519"]
    # 必须只匹配同花顺 88 体系，彻底排除 BK0438
    assert st["industry_board_codes"] == ["881121", "881199"]
    assert st["industry"]["code"] == "881121"
    assert st["industry"]["days_ago"] == 2
    assert st["industry"]["trend_reason_label"] == "空转多转换"

    # lookback_days=0 退回严格当日，两者均不应命中历史事件
    res0 = build_stock_smc_context(
        db,
        trade_date="2026-12-31",
        stock_codes=["600519"],
        include_index=True,
        include_industry=True,
        lookback_days=0,
    )
    assert res0["index_events"] == []
    assert res0["by_stock"]["600519"]["industry"] is None
    db.close()


def test_storage_extract_sample_bars_and_design_window():
    ctx = _extract_structure_context(
        trend_meta={"reason": "bull_pair_after_bear"},
        points=[],
        last_event={"bar_index": 51, "structure_bias": "bearish", "is_internal": False},
        params={"confirm_right": 2, "sample_bars": 52, "design_window": 180},
        trade_date="2026-12-31",
    )
    assert ctx["sample_bars"] == 52
    assert ctx["design_window"] == 180


def test_context_tags_weekly_and_monthly_periods():
    db = _make_memory_db()
    db.execute(text("INSERT INTO industry_board_historical_quotes VALUES ('881121', '2026-12-31', 1500.0)"))
    db.execute(text("INSERT INTO industry_board_constituents VALUES ('600519', '881121')"))
    db.execute(
        text(
            """
            INSERT INTO smc_structure_events
            (code, name, market_type, period, trade_date, event_type, direction, event_key, event_key_label, smc_summary, trend, trend_label, level, excess_pct, detail)
            VALUES
            ('600519', '贵州茅台', 'CN', 'weekly', '2027-01-01', 'choch', 'bullish', 'choch_bullish', '看涨性质转换', '周线突破', 'transition', '趋势转换', 1600, 2.0, :d1),
            ('000001.SH', '上证指数', 'CN_IDX', 'weekly', '2026-12-25', 'bos', 'bearish', 'bos_bearish', '看跌结构延续', '周线破位', 'downtrend', '下降趋势', 3200, -1.2, :d2),
            ('881121', '白酒(同花顺)', 'CN_IND', 'weekly', '2026-12-18', 'choch', 'bullish', 'choch_bullish', '看涨性质转换', '行业周线转多', 'transition', '趋势转换', 1480, 1.5, :d1),
            ('600519', '贵州茅台', 'CN', 'monthly', '2026-12-31', 'bos', 'bullish', 'bos_bullish', '看涨结构延续', '月线延续', 'uptrend', '上升趋势', 1550, 3.0, :d1),
            ('881121', '白酒(同花顺)', 'CN_IND', 'monthly', '2026-11-30', 'choch', 'bullish', 'choch_bullish', '看涨性质转换', '行业月线转多', 'transition', '趋势转换', 1450, 2.2, :d1)
            """
        ),
        {
            "d1": json.dumps({"trend_meta": {"reason": "bull_pair_after_bear"}, "last_event": {"is_internal": False}}),
            "d2": json.dumps({"trend_meta": {"reason": "lh_ll"}, "last_event": {"is_internal": False}}),
        },
    )
    db.commit()

    # 周线：基准日 2027-01-01，lookback_days=2（近2周）应覆盖 2027-01-01(0)、2026-12-25(1)、2026-12-18(2)
    res_w = build_stock_smc_context(
        db,
        trade_date="2027-01-01",
        stock_codes=["600519"],
        period="weekly",
        lookback_days=2,
    )
    assert res_w["period"] == "weekly"
    assert len(res_w["index_events"]) == 1
    assert res_w["index_events"][0]["code"] == "000001.SH"
    assert res_w["index_events"][0]["days_ago"] == 1
    ind_w = res_w["by_stock"]["600519"]["industry"]
    assert ind_w is not None
    assert ind_w["code"] == "881121"
    assert ind_w["days_ago"] == 2

    # 月线：基准日 2026-12-31，lookback_days=1（近1月）应命中 2026-11-30(1)
    res_m = build_stock_smc_context(
        db,
        trade_date="2026-12-31",
        stock_codes=["600519"],
        period="monthly",
        lookback_days=1,
    )
    assert res_m["period"] == "monthly"
    ind_m = res_m["by_stock"]["600519"]["industry"]
    assert ind_m is not None
    assert ind_m["code"] == "881121"
    assert ind_m["days_ago"] == 1
    db.close()
