# -*- coding: utf-8 -*-
"""管理端自选股管理 API 单元测试。"""

from __future__ import annotations

from datetime import datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend_api.admin.watchlist_admin_routes import _require_admin, router as wl_router
from backend_api.database import get_db
from backend_api.models import Base, User, Watchlist


def _make_client():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(
        bind=engine,
        tables=[User.__table__, Watchlist.__table__],
    )
    SessionLocal = sessionmaker(bind=engine)
    db = SessionLocal()

    u1 = User(id=1, username="alice", email="a@test.com", password_hash="x")
    u2 = User(id=2, username="bob", email="b@test.com", password_hash="x")
    db.add_all([u1, u2])
    db.add_all(
        [
            Watchlist(
                user_id=1,
                stock_code="600519",
                stock_name="贵州茅台",
                group_name="核心",
                created_at=datetime(2026, 12, 20, 10, 0, 0),
            ),
            Watchlist(
                user_id=2,
                stock_code="SH600519",
                stock_name="贵州茅台",
                group_name="default",
                created_at=datetime(2026, 12, 21, 10, 0, 0),
            ),
            Watchlist(
                user_id=1,
                stock_code="000001",
                stock_name="平安银行",
                group_name="银行",
                created_at=datetime(2026, 12, 22, 10, 0, 0),
            ),
            Watchlist(
                user_id=2,
                stock_code="00700.HK",
                stock_name="腾讯控股",
                group_name="港股",
                created_at=datetime(2026, 12, 23, 10, 0, 0),
            ),
        ]
    )
    db.commit()

    app = FastAPI()
    app.include_router(wl_router)
    app.dependency_overrides[_require_admin] = lambda: type("AdminStub", (), {"username": "admin"})()

    def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    return TestClient(app), db


def test_watchlist_admin_list_and_delete_flows():
    client, db = _make_client()
    try:
        # 1. 用户列表
        r_users = client.get("/api/admin/watchlist/users")
        assert r_users.status_code == 200
        users = r_users.json()["data"]["items"]
        assert len(users) == 2

        # 2. 按股票汇总（600519 与 SH600519 自动归并）
        r_stocks = client.get("/api/admin/watchlist/stocks")
        assert r_stocks.status_code == 200
        s_data = r_stocks.json()["data"]
        assert s_data["total"] == 3
        first = s_data["items"][0]
        assert first["stock_code"] == "600519"
        assert first["user_count"] == 2
        assert first["record_count"] == 2

        # 3. 按股票代码强制全删（传入 600519，同时清除 600519 和 SH600519）
        r_force = client.post(
            "/api/admin/watchlist/force-delete-stocks",
            json={"stock_codes": ["600519"]},
        )
        assert r_force.status_code == 200
        f_data = r_force.json()["data"]
        assert f_data["deleted_count"] == 2
        assert f_data["affected_users"] == 2

        # 4. 明细查询确认仅剩 2 条
        r_recs = client.get("/api/admin/watchlist/records")
        assert r_recs.status_code == 200
        recs = r_recs.json()["data"]["items"]
        assert len(recs) == 2

        # 5. 删除单条记录
        rec_id = recs[0]["id"]
        r_del_one = client.delete(f"/api/admin/watchlist/records/{rec_id}")
        assert r_del_one.status_code == 200
        assert r_del_one.json()["data"]["deleted_id"] == rec_id

        # 6. 按 ID 批量删除剩余记录
        rest_id = recs[1]["id"]
        r_batch = client.post(
            "/api/admin/watchlist/batch-delete-records",
            json={"ids": [rest_id]},
        )
        assert r_batch.status_code == 200
        assert r_batch.json()["data"]["deleted_count"] == 1

        # 7. 确认已全部清空
        r_empty = client.get("/api/admin/watchlist/records")
        assert r_empty.status_code == 200
        assert r_empty.json()["data"]["total"] == 0
    finally:
        db.close()


def test_watchlist_admin_force_delete_scoped_to_user():
    client, db = _make_client()
    try:
        # 仅删除 user_id=1 的 600519，不影响 user_id=2 的 SH600519
        r = client.post(
            "/api/admin/watchlist/force-delete-stocks",
            json={"stock_codes": ["600519"], "user_id": 1},
        )
        assert r.status_code == 200
        assert r.json()["data"]["deleted_count"] == 1
        assert r.json()["data"]["affected_users"] == 1

        r_check = client.get("/api/admin/watchlist/records?keyword=600519")
        assert r_check.status_code == 200
        items = r_check.json()["data"]["items"]
        assert len(items) == 1
        assert items[0]["user_id"] == 2
    finally:
        db.close()
