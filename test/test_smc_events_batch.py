# -*- coding: utf-8 -*-
"""SMC 结构事件批算引擎、金标一致性与存储层单元测试。"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, List, Tuple

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend_api.utils.adj_quotes import apply_qfq_to_bars
from backend_core.analysis.market_structure import analyze_market_structure
from backend_core.analysis.smc_engine import (
    _last_swing,
    _trend_from_labels,
    adaptive_break_mults,
    detect_structure_events,
    parse_ohlc_bars,
    trend_to_structure_bias,
)
from backend_core.analysis.smc_events.batch_engine import (
    FULL_HISTORY_MAX_CODES,
    apply_local_qfq_point_in_time,
    compute_smc_events_for_date,
    compute_smc_events_for_full_history,
    compute_smc_events_for_range,
    evaluate_single_stock_smc_event,
    resolve_quote_history_span,
)
from backend_core.analysis.smc_events.storage import (
    delete_stale_smc_events,
    export_smc_events_rows,
    get_smc_event_detail,
    list_available_event_dates,
    query_smc_events,
    upsert_smc_events,
)
from backend_core.analysis.swing_zigzag import (
    DEFAULT_FRACTAL,
    DEFAULT_MIN_SWING_BARS,
)


def _make_breakout_bars(
    start: date,
    n_days: int = 80,
    *,
    break_on_last: bool = True,
    direction: str = "bullish",
) -> List[Dict[str, Any]]:
    """生成带清晰摆动峰谷且可选在末日破位触发 BOS/CHOCH 的合成日线。"""
    # 构造明显的下降或上升波段，然后在最后一天突破前摆动极值
    anchors: List[Tuple[int, float]]
    if direction == "bullish":
        anchors = [
            (0, 20.0),
            (10, 24.0),
            (20, 18.0),
            (32, 22.0),
            (44, 15.0),
            (56, 19.0),
            (68, 14.0),
            (n_days - 2, 18.2),
        ]
        last_close = 21.5 if break_on_last else 17.0
    else:
        anchors = [
            (0, 14.0),
            (10, 18.0),
            (20, 16.0),
            (32, 22.0),
            (44, 19.0),
            (56, 26.0),
            (68, 22.0),
            (n_days - 2, 23.0),
        ]
        last_close = 18.0 if break_on_last else 23.5

    # 线性插值到每个交易日
    closes: List[float] = [0.0] * n_days
    for idx in range(len(anchors) - 1):
        i0, p0 = anchors[idx]
        i1, p1 = anchors[idx + 1]
        span = max(1, i1 - i0)
        for k in range(i0, i1 + 1):
            if k < n_days:
                closes[k] = p0 + (p1 - p0) * (k - i0) / span
    closes[n_days - 1] = last_close

    bars: List[Dict[str, Any]] = []
    cur = start
    for i in range(n_days):
        while cur.weekday() >= 5:
            cur += timedelta(days=1)
        c = round(closes[i], 2)
        prev_c = round(closes[i - 1], 2) if i > 0 else c
        o = round((prev_c + c) / 2.0, 2)
        h = round(max(o, c) * 1.015, 2)
        lo = round(min(o, c) * 0.985, 2)
        bars.append(
            {
                "date": cur.isoformat(),
                "open": o,
                "high": h,
                "low": lo,
                "close": c,
                "volume": 100000.0 + i * 100.0,
            }
        )
        cur += timedelta(days=1)
    return bars


def _naive_detect_structure_events(ohlc, labeled, confirm_right=2, atr=None):
    """未优化的朴素 O(N*M) 参考实现，用于验证微优化 100% 金标等价。"""
    events = []
    broken_high_keys = set()
    broken_low_keys = set()
    for bar in ohlc:
        i = int(bar["index"])
        close = float(bar["close"])
        active = [
            p for p in labeled if p.get("index") is not None and int(p["index"]) + confirm_right < i
        ]
        if len(active) < 2:
            continue
        trend, _ = _trend_from_labels(active)
        bias = trend_to_structure_bias(trend)
        lh = _last_swing(active, "high")
        ll = _last_swing(active, "low")
        cands = []
        if lh is not None:
            lvl = float(lh["price"])
            key = (lh.get("date"), round(lvl, 2), "high")
            up_m, _ = adaptive_break_mults(lvl, atr)
            if key not in broken_high_keys and close >= lvl * up_m:
                ek = "choch_bullish" if bias == "bearish" else ("bos_bullish" if bias == "bullish" else "structure_shift_unconfirmed")
                cands.append((ek, bar["date"], round(lvl, 2), round(close, 2)))
                broken_high_keys.add(key)
        if ll is not None:
            lvl = float(ll["price"])
            key = (ll.get("date"), round(lvl, 2), "low")
            _, dn_m = adaptive_break_mults(lvl, atr)
            if key not in broken_low_keys and close <= lvl * dn_m:
                ek = "choch_bearish" if bias == "bullish" else ("bos_bearish" if bias == "bearish" else "structure_shift_unconfirmed")
                cands.append((ek, bar["date"], round(lvl, 2), round(close, 2)))
                broken_low_keys.add(key)
        if len(cands) == 1:
            events.append(cands[0])
        elif len(cands) > 1:
            events.append(max(cands, key=lambda x: abs(x[3] / x[2] - 1.0)))
    return events


def _make_sqlite_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE historical_quotes (
                    code TEXT NOT NULL,
                    date TEXT NOT NULL,
                    open REAL,
                    high REAL,
                    low REAL,
                    close REAL,
                    volume REAL,
                    name TEXT
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE stock_adj_factor (
                    code TEXT NOT NULL,
                    trade_date TEXT NOT NULL,
                    adj_factor REAL NOT NULL
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE smc_structure_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code VARCHAR(20) NOT NULL,
                    name VARCHAR(200),
                    market_type VARCHAR(10) NOT NULL DEFAULT 'CN',
                    period VARCHAR(16) NOT NULL DEFAULT 'daily',
                    trade_date TEXT NOT NULL,
                    event_type VARCHAR(16) NOT NULL,
                    direction VARCHAR(16) NOT NULL,
                    event_key VARCHAR(40) NOT NULL,
                    event_key_label VARCHAR(64),
                    level DOUBLE PRECISION,
                    level_date TEXT,
                    close DOUBLE PRECISION,
                    excess_pct DOUBLE PRECISION,
                    buffer_mult DOUBLE PRECISION,
                    atr DOUBLE PRECISION,
                    trend VARCHAR(24),
                    trend_label VARCHAR(32),
                    structure_bias VARCHAR(16),
                    structure_bias_label VARCHAR(16),
                    price_adjust VARCHAR(10) NOT NULL DEFAULT 'qfq',
                    active_ob_count INTEGER NOT NULL DEFAULT 0,
                    open_fvg_count INTEGER NOT NULL DEFAULT 0,
                    nearest_ob_direction VARCHAR(16),
                    nearest_ob_low DOUBLE PRECISION,
                    nearest_ob_high DOUBLE PRECISION,
                    nearest_fvg_direction VARCHAR(16),
                    nearest_fvg_low DOUBLE PRECISION,
                    nearest_fvg_high DOUBLE PRECISION,
                    smc_summary TEXT,
                    detail TEXT,
                    created_at TEXT,
                    updated_at TEXT,
                    UNIQUE (code, trade_date, market_type, period)
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE smc_liquidity_sweeps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code VARCHAR(32) NOT NULL,
                    name VARCHAR(200),
                    market_type VARCHAR(10) NOT NULL DEFAULT 'CN',
                    period VARCHAR(16) NOT NULL DEFAULT 'daily',
                    trade_date TEXT NOT NULL,
                    direction VARCHAR(16) NOT NULL,
                    direction_label VARCHAR(32),
                    pool_side VARCHAR(16),
                    pool_kind VARCHAR(24),
                    pool_price DOUBLE PRECISION,
                    pool_date TEXT,
                    wick DOUBLE PRECISION,
                    close DOUBLE PRECISION,
                    penetration_pct DOUBLE PRECISION,
                    price_adjust VARCHAR(10) NOT NULL DEFAULT 'qfq',
                    detail TEXT,
                    created_at TEXT,
                    updated_at TEXT,
                    UNIQUE (code, trade_date, market_type, period)
                )
                """
            )
        )
    return sessionmaker(bind=engine)()


def test_detect_structure_events_optimization_matches_naive_golden():
    """验证 detect_structure_events 指针优化与朴素参考实现 100% 等价。"""
    for direction in ("bullish", "bearish"):
        bars = _make_breakout_bars(date(2026, 1, 5), 80, break_on_last=True, direction=direction)
        ms = analyze_market_structure(bars, max_bars=180, period="daily")
        assert ms["ok"] is True
        ohlc = parse_ohlc_bars(bars)
        labeled = ms["points"]
        got = detect_structure_events(ohlc, labeled, confirm_right=DEFAULT_FRACTAL, atr=ms["atr"])
        naive = _naive_detect_structure_events(ohlc, labeled, confirm_right=DEFAULT_FRACTAL, atr=ms["atr"])
        got_tuples = [(e["event_key"], e["bar_date"], e["level"], e["close"]) for e in got]
        assert got_tuples == naive


def test_batch_eval_matches_single_stock_api_golden_with_qfq():
    """验证单股批算 + 本地前复权与个股分析页 apply_qfq_to_bars + analyze_market_structure 100% 一致。"""
    bars = _make_breakout_bars(date(2026, 2, 2), 80, break_on_last=True, direction="bullish")
    last_date = bars[-1]["date"]
    mid_date = date.fromisoformat(bars[40]["date"])
    future_date = date.fromisoformat(last_date) + timedelta(days=10)
    factors = [
        (date.fromisoformat(bars[0]["date"]), 0.8),
        (mid_date, 1.0),
        (future_date, 1.5),  # 未来除权因子，Point-in-Time 必须忽略
    ]

    rec, status = evaluate_single_stock_smc_event(
        "600001", "测试股A", bars, factors, last_date
    )
    assert status == "hit"
    assert rec is not None
    assert rec["price_adjust"] == "qfq"

    # 与点时手动 apply_qfq_to_bars + analyze_market_structure 金标对比
    expected_qfq = apply_qfq_to_bars(bars, factors[:2])
    expected_ms = analyze_market_structure(
        expected_qfq,
        max_bars=180,
        fractal_left=DEFAULT_FRACTAL,
        fractal_right=DEFAULT_FRACTAL,
        min_swing_bars=DEFAULT_MIN_SWING_BARS,
        max_points=12,
        period="daily",
    )
    expected_smc = expected_ms["smc"]
    expected_ev = expected_smc["last_event"]
    assert expected_ev is not None
    assert expected_ev["bar_date"] == last_date
    assert rec["event_type"] == expected_ev["type"]
    assert rec["direction"] == expected_ev["direction"]
    assert rec["event_key"] == expected_ev["event_key"]
    assert rec["level"] == expected_ev["level"]
    assert rec["level_date"] == expected_ev["level_date"]
    assert rec["close"] == expected_ev["close"]
    assert rec["excess_pct"] == expected_ev["excess_pct"]
    assert rec["buffer_mult"] == expected_ev["buffer_mult"]
    assert rec["trend"] == expected_ms["trend"]
    assert rec["structure_bias"] == expected_smc["structure_bias"]
    assert rec["active_ob_count"] == sum(
        1 for b in expected_smc["order_blocks"] if b.get("status") == "active"
    )
    assert rec["open_fvg_count"] == sum(
        1 for f in expected_smc["fvgs"] if f.get("status") in ("open", "partial")
    )


def test_local_qfq_degrades_to_none_without_factors():
    bars = _make_breakout_bars(date(2026, 2, 2), 80, break_on_last=True, direction="bearish")
    last_date = bars[-1]["date"]
    adj_bars, mode = apply_local_qfq_point_in_time(bars, None, date.fromisoformat(last_date))
    assert mode == "none"
    assert adj_bars[0]["close"] == bars[0]["close"]

    rec, status = evaluate_single_stock_smc_event("000001", "无因子股", bars, None, last_date)
    assert status == "hit"
    assert rec is not None
    assert rec["price_adjust"] == "none"
    assert rec["direction"] == "bearish"


def test_batch_date_range_and_stale_cleanup_in_sqlite(monkeypatch):
    """验证单日入库、重跑幂等清理幽灵事件、以及区间内存切片与逐日计算一致。"""
    db = _make_sqlite_session()
    try:
        bars_bull = _make_breakout_bars(date(2026, 1, 5), 80, break_on_last=True, direction="bullish")
        bars_bear = _make_breakout_bars(date(2026, 1, 5), 80, break_on_last=True, direction="bearish")
        bars_quiet = _make_breakout_bars(date(2026, 1, 5), 80, break_on_last=False, direction="bullish")
        last_date = bars_bull[-1]["date"]
        prev_date = bars_bull[-2]["date"]

        for code, nm, seq in [
            ("600001", "多头突破股", bars_bull),
            ("600002", "*ST空头破位", bars_bear),
            ("600003", "无事件静默股", bars_quiet),
        ]:
            for b in seq:
                db.execute(
                    text(
                        """
                        INSERT INTO historical_quotes (code, date, open, high, low, close, volume, name)
                        VALUES (:c, :d, :o, :h, :l, :cl, :v, :nm)
                        """
                    ),
                    {
                        "c": code,
                        "d": b["date"],
                        "o": b["open"],
                        "h": b["high"],
                        "l": b["low"],
                        "cl": b["close"],
                        "v": b["volume"],
                        "nm": nm,
                    },
                )
        # 给 600001 写一条本地复权因子
        db.execute(
            text("INSERT INTO stock_adj_factor (code, trade_date, adj_factor) VALUES ('600001', '2026-01-05', 1.0)")
        )
        # 预塞一条“幽灵旧记录”在 600003 的 last_date，验证重跑会被清理
        upsert_smc_events(
            db,
            [
                {
                    "code": "600003",
                    "name": "无事件静默股",
                    "market_type": "CN",
                    "period": "daily",
                    "trade_date": last_date,
                    "event_type": "bos",
                    "direction": "bullish",
                    "event_key": "bos_bullish",
                    "event_key_label": "看涨结构延续",
                    "price_adjust": "none",
                }
            ],
        )
        db.commit()

        res = compute_smc_events_for_date(
            db, trade_date=last_date, market_type="CN", period="daily", workers=1, persist=True
        )
        assert res["ok"] is True
        assert res["screened"] == 3
        assert res["hit_count"] == 2
        assert res["saved"] == 2
        assert res["deleted_stale"] == 1  # 幽灵旧记录 600003 被清理

        # 查询列表 + 统计 + 排除 ST + 详情 + 可用日期 + 导出
        q_all = query_smc_events(db, trade_date=last_date)
        assert q_all["total"] == 2
        assert q_all["summary"]["total"] == 2
        assert q_all["summary"]["bullish"] == 1
        assert q_all["summary"]["bearish"] == 1

        q_no_st = query_smc_events(db, trade_date=last_date, exclude_st=True)
        assert q_no_st["total"] == 1
        assert q_no_st["items"][0]["code"] == "600001"
        assert q_no_st["items"][0]["price_adjust"] == "qfq"

        detail = get_smc_event_detail(db, q_no_st["items"][0]["id"])
        assert detail is not None
        assert "last_event" in detail["detail"]

        dates = list_available_event_dates(db)
        assert len(dates) == 1
        assert dates[0]["trade_date"] == last_date

        exported = export_smc_events_rows(db, trade_date=last_date)
        assert len(exported) == 2

        # 区间回填 [prev_date, last_date] 与逐日结果一致
        r_range = compute_smc_events_for_range(
            db, start_date=prev_date, end_date=last_date, workers=1, persist=True
        )
        assert r_range["ok"] is True
        assert r_range["dates"] == [prev_date, last_date]
        last_day_res = r_range["results"][-1]
        assert last_day_res["trade_date"] == last_date
        assert last_day_res["hit_count"] == 2
        assert last_day_res["deleted_stale"] == 0

        # 每只股票单独成批，结果应与一次全量加载一致
        monkeypatch.setenv("SMC_EVENTS_CODE_BATCH", "1")
        res_batched = compute_smc_events_for_date(
            db, trade_date=last_date, market_type="CN", period="daily", workers=1, persist=True
        )
        assert res_batched["screened"] == 3
        assert res_batched["hit_count"] == 2
        assert res_batched["saved"] == 2
        assert res_batched["deleted_stale"] == 0
        assert query_smc_events(db, trade_date=last_date)["total"] == 2
    finally:
        db.close()


def test_full_history_uses_symbol_quote_span_not_other_codes():
    """全部历史补算只覆盖指定代码自身的首尾日线，不扫同表其它股票。"""
    db = _make_sqlite_session()
    try:
        target = _make_breakout_bars(date(2026, 1, 5), 80, break_on_last=True, direction="bullish")
        other = _make_breakout_bars(date(2025, 6, 2), 40, break_on_last=True, direction="bearish")
        for code, nm, seq in (
            ("600519", "贵州茅台", target),
            ("000001", "其它股票", other),
        ):
            for b in seq:
                db.execute(
                    text(
                        """
                        INSERT INTO historical_quotes (code, date, open, high, low, close, volume, name)
                        VALUES (:c, :d, :o, :h, :l, :cl, :v, :nm)
                        """
                    ),
                    {
                        "c": code,
                        "d": b["date"],
                        "o": b["open"],
                        "h": b["high"],
                        "l": b["low"],
                        "cl": b["close"],
                        "v": b["volume"],
                        "nm": nm,
                    },
                )
        db.commit()

        span = resolve_quote_history_span(db, market_type="CN", stock_codes=["600519"])
        assert span is not None
        assert span[0] == target[0]["date"]
        assert span[1] == target[-1]["date"]
        assert span[2] == 1

        missing = compute_smc_events_for_full_history(
            db, market_type="CN", stock_codes=["999999"], workers=1, persist=True
        )
        assert missing["ok"] is False
        assert "没有可用日线" in missing["error"]

        too_many = compute_smc_events_for_full_history(
            db,
            market_type="CN",
            stock_codes=[f"{i:06d}" for i in range(FULL_HISTORY_MAX_CODES + 1)],
            workers=1,
            persist=False,
        )
        assert too_many["ok"] is False

        out = compute_smc_events_for_full_history(
            db, market_type="CN", stock_codes=["600519"], workers=1, persist=True
        )
        assert out["ok"] is True
        assert out["basis"] == "full_history"
        assert out["history_start"] == target[0]["date"]
        assert out["history_end"] == target[-1]["date"]
        assert out["lookback_bars"] == 180
        assert out["stock_codes"] == ["600519"]
        assert target[-1]["date"] in out["dates"]
        saved_codes = {
            row[0]
            for row in db.execute(text("SELECT DISTINCT code FROM smc_structure_events")).fetchall()
        }
        assert "000001" not in saved_codes
        assert saved_codes <= {"600519"}
    finally:
        db.close()


def test_index_history_span_uses_ts_code():
    db = _make_sqlite_session()
    try:
        db.execute(
            text(
                """
                CREATE TABLE index_historical_quotes (
                    ts_code TEXT NOT NULL,
                    trade_date TEXT NOT NULL,
                    open REAL,
                    high REAL,
                    low REAL,
                    close REAL,
                    vol REAL,
                    name TEXT
                )
                """
            )
        )
        db.execute(
            text(
                """
                INSERT INTO index_historical_quotes
                    (ts_code, trade_date, open, high, low, close, vol, name)
                VALUES
                    ('000001.SH', '2024-01-02', 1, 2, 1, 1.5, 10, '上证指数'),
                    ('000001.SH', '2026-11-28', 3, 4, 2, 3.5, 12, '上证指数'),
                    ('399001.SZ', '2020-01-02', 1, 2, 1, 1.2, 8, '深证成指')
                """
            )
        )
        db.commit()
        span = resolve_quote_history_span(
            db, market_type="CN_IDX", stock_codes=["000001.SH"]
        )
        assert span == ("2024-01-02", "2026-11-28", 1)
        assert resolve_quote_history_span(db, market_type="CN_IDX", stock_codes=["000002.SH"]) is None
    finally:
        db.close()
