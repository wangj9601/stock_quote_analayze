# -*- coding: utf-8 -*-
"""统一交易观察 / 正式交易 API 单测（内存 SQLite）。"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend_api.auth import get_current_user
from backend_api.database import get_db
from backend_api.formal_trade_routes import router as formal_router
from backend_api.models import FormalTrade, TradeObserveHistory, TradeObserveStock, User
from backend_api.trade_observe_routes import router as observe_router


@pytest.fixture
def memory_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    User.__table__.create(bind=engine)
    TradeObserveStock.__table__.create(bind=engine)
    TradeObserveHistory.__table__.create(bind=engine)
    FormalTrade.__table__.create(bind=engine)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = Session()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


@pytest.fixture
def test_user(memory_db):
    u = User(
        id=1,
        username="unified_observe_tester",
        email="unified_observe_tester@example.com",
        password_hash="x",
        role="user",
        status="active",
    )
    memory_db.add(u)
    memory_db.commit()
    memory_db.refresh(u)
    return u


@pytest.fixture
def client(memory_db, test_user):
    app = FastAPI()
    app.include_router(observe_router)
    app.include_router(formal_router)

    def override_db():
        try:
            yield memory_db
        finally:
            pass

    def override_user():
        return test_user

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    return TestClient(app)


def test_add_list_filter_source_and_codes(client):
    r1 = client.post(
        "/api/stock/trade-observe/add",
        json={
            "source": "urt",
            "code": "600000",
            "market": "CN",
            "name": "浦发银行",
            "signal_date": "2026-08-14",
            "snapshot": {"score": 70},
        },
    )
    assert r1.status_code == 200, r1.text
    assert r1.json()["source"] == "urt"

    r2 = client.post(
        "/api/stock/trade-observe/add",
        json={
            "source": "stock_analysis",
            "code": "600000",
            "market": "CN",
            "name": "浦发银行",
            "signal_date": "2026-08-14",
        },
    )
    assert r2.status_code == 200
    assert r2.json()["id"] != r1.json()["id"]

    all_list = client.get("/api/stock/trade-observe/list")
    assert all_list.status_code == 200
    assert all_list.json()["total"] == 2

    urt_only = client.get("/api/stock/trade-observe/list?source=urt")
    assert urt_only.json()["total"] == 1
    assert urt_only.json()["items"][0]["source"] == "urt"

    codes = client.get("/api/stock/trade-observe/codes")
    assert codes.status_code == 200
    assert "CN:600000" in codes.json()


def test_add_gann_trend_source(client):
    r = client.post(
        "/api/stock/trade-observe/add",
        json={
            "source": "gann_trend",
            "code": "600562",
            "market": "CN",
            "name": "国睿科技",
            "signal_date": "2026-08-21",
            "snapshot": {"bias": "bearish", "summary": "偏空"},
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["source"] == "gann_trend"
    assert body["code"] == "600562"

    filtered = client.get("/api/stock/trade-observe/list?source=gann_trend")
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["source"] == "gann_trend"

    codes = client.get("/api/stock/trade-observe/codes?source=gann_trend")
    assert codes.status_code == 200
    assert "CN:600562" in codes.json()


def test_add_market_review_source(client):
    r = client.post(
        "/api/stock/trade-observe/add",
        json={
            "source": "market_review",
            "code": "300021",
            "market": "CN",
            "name": "大禹节水",
            "signal_date": "2026-12-11",
            "snapshot": {"stance": "启动", "reason": "结构转折"},
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["source"] == "market_review"
    assert body["code"] == "300021"

    filtered = client.get("/api/stock/trade-observe/list?source=market_review")
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["source"] == "market_review"

    codes = client.get("/api/stock/trade-observe/codes?source=market_review")
    assert codes.status_code == 200
    assert "CN:300021" in codes.json()


def test_from_observe_and_duplicate_open(client):
    obs = client.post(
        "/api/stock/trade-observe/add",
        json={
            "source": "gms",
            "code": "000001",
            "market": "CN",
            "name": "平安银行",
            "signal_date": "2026-08-14",
        },
    )
    assert obs.status_code == 200
    oid = obs.json()["id"]

    formal = client.post(
        f"/api/stock/formal-trade/from-observe/{oid}",
        json={"entry_price": 10.5, "position_lots": 2},
    )
    assert formal.status_code == 200, formal.text
    assert formal.json()["status"] == "open"
    assert formal.json()["source"] == "gms"
    trade_id = formal.json()["id"]

    # 转入正式后观察行会移除；同 observe_id 再转应 404
    again = client.post(
        f"/api/stock/formal-trade/from-observe/{oid}",
        json={"entry_price": 11.0, "position_lots": 1},
    )
    assert again.status_code == 404

    codes = client.get("/api/stock/formal-trade/codes")
    assert "CN:000001" in codes.json()

    closed = client.patch(
        f"/api/stock/formal-trade/{trade_id}",
        json={"exit_price": 11.0, "status": "closed"},
    )
    assert closed.status_code == 200
    assert closed.json()["status"] == "closed"
    assert closed.json().get("pnl_percent") is not None


def test_remove_observe_writes_history(client, memory_db):
    obs = client.post(
        "/api/stock/trade-observe/add",
        json={
            "source": "rpe",
            "code": "300001",
            "signal_date": "2026-08-01",
        },
    )
    oid = obs.json()["id"]
    rm = client.delete(f"/api/stock/trade-observe/{oid}")
    assert rm.status_code == 200
    assert client.get("/api/stock/trade-observe/list?source=rpe").json()["total"] == 0
    hist = client.get("/api/stock/trade-observe/history")
    assert hist.status_code == 200
    assert hist.json()["total"] >= 1


def test_batch_remove_observe(client, memory_db):
    ids = []
    for code in ("300010", "300011", "300012"):
        obs = client.post(
            "/api/stock/trade-observe/add",
            json={
                "source": "recommend",
                "code": code,
                "signal_date": "2026-08-01",
            },
        )
        assert obs.status_code == 200
        ids.append(obs.json()["id"])
    assert client.get("/api/stock/trade-observe/list?source=recommend").json()["total"] == 3

    bad = client.post("/api/stock/trade-observe/batch-remove", json={"ids": []})
    assert bad.status_code == 422

    rm = client.post(
        "/api/stock/trade-observe/batch-remove",
        json={"ids": [ids[0], ids[1], 99999999]},
    )
    assert rm.status_code == 200
    body = rm.json()
    assert body["removed"] == 2
    assert 99999999 in body["missing"]
    assert client.get("/api/stock/trade-observe/list?source=recommend").json()["total"] == 1

    left = client.delete(f"/api/stock/trade-observe/{ids[2]}")
    assert left.status_code == 200
    assert client.get("/api/stock/trade-observe/list?source=recommend").json()["total"] == 0


def test_add_smc_source(client):
    r = client.post(
        "/api/stock/trade-observe/add",
        json={
            "source": "smc",
            "code": "002470",
            "market": "CN",
            "name": "金正大",
            "signal_date": "2026-12-16",
            "snapshot": {
                "source": "smc",
                "signal_type": "SMC_RETEST_CONFIRM",
                "trade_grade": "S",
                "score": 87.0,
                "close": 1.57,
                "stop_loss": 1.48,
            },
            "extra": {"source": "smc", "signal_type": "SMC_RETEST_CONFIRM", "trade_grade": "S"},
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["source"] == "smc"

    codes = client.get("/api/stock/trade-observe/codes?source=smc")
    assert codes.status_code == 200
    assert "CN:002470" in codes.json()

    lst = client.get("/api/stock/trade-observe/list?source=smc")
    assert lst.status_code == 200
    assert lst.json()["total"] == 1
    assert lst.json()["items"][0]["code"] == "002470"
