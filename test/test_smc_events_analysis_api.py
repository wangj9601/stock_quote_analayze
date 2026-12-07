# -*- coding: utf-8 -*-
"""分析页 SMC 事件：按标的读库历史 + 单标的补算。"""

from __future__ import annotations

from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend_api.database import get_db
from backend_api.stock.smc_events_analysis_routes import router as smc_analysis_router
from backend_core.analysis.smc_events.storage import upsert_smc_events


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
    return sessionmaker(bind=engine)()


def _seed(db):
    upsert_smc_events(
        db,
        [
            {
                "code": "600519",
                "name": "贵州茅台",
                "market_type": "CN",
                "period": "daily",
                "trade_date": "2026-11-30",
                "event_type": "choch",
                "direction": "bullish",
                "event_key": "choch_bullish",
                "event_key_label": "看涨性质转换",
                "level": 1500.0,
                "level_date": "2026-11-20",
                "close": 1520.0,
                "excess_pct": 1.2,
                "price_adjust": "qfq",
                "smc_summary": "CHOCH @ 1500",
            },
            {
                "code": "600519",
                "name": "贵州茅台",
                "market_type": "CN",
                "period": "daily",
                "trade_date": "2026-11-20",
                "event_type": "bos",
                "direction": "bearish",
                "event_key": "bos_bearish",
                "event_key_label": "看跌结构延续",
                "level": 1480.0,
                "close": 1470.0,
                "price_adjust": "qfq",
            },
            {
                "code": "000001.SH",
                "name": "上证指数",
                "market_type": "CN_IDX",
                "period": "daily",
                "trade_date": "2026-11-30",
                "event_type": "bos",
                "direction": "bullish",
                "event_key": "bos_bullish",
                "event_key_label": "看涨结构延续",
                "level": 3900.0,
                "close": 3920.0,
                "price_adjust": "none",
            },
        ],
    )
    db.commit()


def _client(db):
    app = FastAPI()
    app.include_router(smc_analysis_router)

    def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    from backend_api.stock import smc_events_analysis_routes as mod

    app.dependency_overrides[mod._require_analyze_perm] = lambda: None
    return TestClient(app)


def test_list_symbol_events_prefers_exact_code_and_asof():
    db = _make_sqlite_session()
    _seed(db)
    client = _client(db)

    r = client.get(
        "/api/analysis/smc-events",
        params={
            "code": "600519",
            "market_type": "CN",
            "asof": "2026-11-30",
            "days": 60,
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success"] is True
    data = body["data"]
    assert data["code"] == "600519"
    assert data["market_type"] == "CN"
    assert data["asof"] == "2026-11-30"
    assert data["asof_event"] is not None
    assert data["asof_event"]["event_key"] == "choch_bullish"
    assert data["asof_source"] == "db"
    assert len(data["history"]) >= 2
    assert all(h["code"] == "600519" for h in data["history"])


def test_list_symbol_events_asof_miss_marks_live_fallback():
    db = _make_sqlite_session()
    _seed(db)
    client = _client(db)

    r = client.get(
        "/api/analysis/smc-events",
        params={"code": "600519", "market_type": "CN", "asof": "2026-12-01", "days": 60},
    )
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["asof_event"] is None
    assert data["asof_source"] == "none"
    assert len(data["history"]) >= 1


def test_recompute_requires_code_and_calls_range():
    db = _make_sqlite_session()
    client = _client(db)

    with patch(
        "backend_api.stock.smc_events_analysis_routes.compute_smc_events_for_range",
        return_value={
            "ok": True,
            "saved": 3,
            "hit_count": 3,
            "screened": 10,
            "trade_date": None,
            "dates": ["2026-11-01", "2026-12-01"],
        },
    ) as mocked:
        r = client.post(
            "/api/analysis/smc-events/recompute",
            json={
                "code": "600519",
                "market_type": "CN",
                "mode": "days",
                "days": 60,
            },
        )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success"] is True
    assert body["data"]["saved"] == 3
    mocked.assert_called_once()
    kwargs = mocked.call_args.kwargs
    assert kwargs["stock_codes"] == ["600519"]
    assert kwargs["market_type"] == "CN"


def test_recompute_today_mode_calls_for_date():
    db = _make_sqlite_session()
    client = _client(db)

    with patch(
        "backend_api.stock.smc_events_analysis_routes.compute_smc_events_for_date",
        return_value={
            "ok": True,
            "saved": 1,
            "hit_count": 1,
            "screened": 1,
            "trade_date": "2026-12-01",
        },
    ) as mocked:
        r = client.post(
            "/api/analysis/smc-events/recompute",
            json={
                "code": "881101",
                "market_type": "CN_IND",
                "mode": "today",
                "trade_date": "2026-12-01",
            },
        )
    assert r.status_code == 200, r.text
    kwargs = mocked.call_args.kwargs
    assert kwargs["stock_codes"] == ["881101"]
    assert kwargs["trade_date"] == "2026-12-01"
    assert kwargs["market_type"] == "CN_IND"


class _FakeUser:
    id = 1
    username = "tester"


class _FakeWatchlistQuery:
    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return [("600519", "贵州茅台")]


def _client_with_user(db):
    app = FastAPI()
    app.include_router(smc_analysis_router)

    def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    from backend_api.stock import smc_events_analysis_routes as mod

    app.dependency_overrides[mod._require_analyze_perm] = lambda: None
    app.dependency_overrides[mod.get_current_user] = lambda: _FakeUser()
    return TestClient(app)


def test_watchlist_recent_returns_events_in_trading_window():
    from datetime import date as date_cls

    db = _make_sqlite_session()
    _seed(db)
    db.query = lambda *args, **kwargs: _FakeWatchlistQuery()
    client = _client_with_user(db)

    with patch(
        "backend_api.stock.smc_events_analysis_routes.recent_trading_days",
        return_value=[
            date_cls(2026, 11, 26),
            date_cls(2026, 11, 27),
            date_cls(2026, 11, 28),
            date_cls(2026, 11, 30),
            date_cls(2026, 12, 1),
        ],
    ):
        r = client.get(
            "/api/analysis/smc-events/watchlist-recent",
            params={"trading_days": 5, "period": "daily", "asof": "2026-12-01"},
        )

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success"] is True
    items = body["data"]["items"]
    assert any(it["code"] == "600519" and it["trade_date"] == "2026-11-30" for it in items)
    assert all(it["trade_date"] >= "2026-11-26" for it in items)
    # 11-20 的事件应被交易日窗口排除
    assert all(it["trade_date"] != "2026-11-20" for it in items)


def test_watchlist_recent_empty_watchlist():
    db = _make_sqlite_session()
    _seed(db)

    class _EmptyQ(_FakeWatchlistQuery):
        def all(self):
            return []

    db.query = lambda *args, **kwargs: _EmptyQ()
    client = _client_with_user(db)
    r = client.get("/api/analysis/smc-events/watchlist-recent", params={"trading_days": 5})
    assert r.status_code == 200
    assert r.json()["data"]["items"] == []
    assert r.json()["data"]["count"] == 0
