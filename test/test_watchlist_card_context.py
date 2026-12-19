# -*- coding: utf-8 -*-
"""自选股卡片旁证：最新 RS 评级与最近日线 SMC 事件。"""
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


@pytest.fixture()
def client():
    from backend_api import watchlist_manage
    from backend_api.auth import get_current_user
    from backend_api.database import get_db
    from backend_api.models import Base, RSRatings, RSRatingsHK, User, Watchlist

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        engine,
        tables=[User.__table__, Watchlist.__table__, RSRatings.__table__, RSRatingsHK.__table__],
    )
    Session = sessionmaker(bind=engine)
    with Session() as s:
        s.execute(
            text(
                """
                CREATE TABLE smc_structure_events (
                    code TEXT,
                    market_type TEXT,
                    period TEXT,
                    trade_date TEXT,
                    event_key TEXT,
                    event_key_label TEXT,
                    direction TEXT,
                    event_type TEXT
                )
                """
            )
        )
        s.add_all(
            [
                Watchlist(
                    user_id=6,
                    stock_code="600519",
                    stock_name="贵州茅台",
                    group_name="default",
                    created_at=datetime(2026, 9, 1, 9, 0, 0),
                ),
                Watchlist(
                    user_id=6,
                    stock_code="00700",
                    stock_name="腾讯控股",
                    group_name="港股",
                    created_at=datetime(2026, 9, 1, 9, 1, 0),
                ),
                Watchlist(
                    user_id=6,
                    stock_code="000001",
                    stock_name="平安银行",
                    group_name="default",
                    created_at=datetime(2026, 9, 1, 9, 2, 0),
                ),
                RSRatings(
                    code="600519",
                    date="2026-12-17",
                    market_type="CN",
                    rs_rating=71,
                ),
                RSRatings(
                    code="600519",
                    date="2026-12-18",
                    market_type="CN",
                    rs_rating=88,
                ),
                RSRatingsHK(code="00700", date="2026-12-18", rs_rating=64),
            ]
        )
        s.execute(
            text(
                """
                INSERT INTO smc_structure_events
                (code, market_type, period, trade_date, event_key, event_key_label, direction, event_type)
                VALUES
                ('600519', 'CN', 'daily', '2026-12-10', 'bos_bullish', '看涨结构延续', 'bullish', 'bos'),
                ('600519', 'CN', 'daily', '2026-12-18', 'choch_bearish', '看跌性质转换', 'bearish', 'choch'),
                ('600519', 'CN', 'weekly', '2026-12-18', 'choch_bullish', '看涨性质转换', 'bullish', 'choch'),
                ('00700', 'HK', 'daily', '2026-12-16', 'bos_bullish', '看涨结构延续', 'bullish', 'bos')
                """
            )
        )
        s.commit()

    def _get_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app = FastAPI()
    app.include_router(watchlist_manage.router)
    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=6)
    with TestClient(app) as c:
        yield c


def test_card_context_returns_latest_rs_and_daily_smc(client):
    resp = client.get("/api/watchlist/card-context")
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    data = body["data"]

    moutai = data["600519"]
    assert moutai["rs_rating"] == 88
    assert moutai["rs_date"] == "2026-12-18"
    assert moutai["strength_label"] == "偏强"
    assert moutai["smc_event"]["trade_date"] == "2026-12-18"
    assert moutai["smc_event"]["event_key"] == "choch_bearish"
    assert moutai["smc_event"]["period"] == "daily"

    tencent = data["00700"]
    assert tencent["rs_rating"] == 64
    assert tencent["smc_event"]["event_key"] == "bos_bullish"

    ping_an = data["000001"]
    assert ping_an["rs_rating"] is None
    assert ping_an["smc_event"] is None
