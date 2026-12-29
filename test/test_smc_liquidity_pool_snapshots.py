# -*- coding: utf-8 -*-
"""扫荡池日快照：入库、读库、幂等清理、节点注册。"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import text

from backend_core.analysis.smc_events.liquidity_pool_batch import (
    compute_liquidity_pool_snapshots_for_date,
)
from backend_core.analysis.smc_events.liquidity_pool_storage import (
    delete_stale_liquidity_pool_snapshots,
    get_liquidity_pool_snapshot,
    query_liquidity_pool_snapshots,
    upsert_liquidity_pool_snapshots,
)
from backend_core.data_collectors.workflow.node_registry import get_node
import importlib.util
from pathlib import Path

_batch_path = Path(__file__).resolve().with_name("test_smc_events_batch.py")
_batch_spec = importlib.util.spec_from_file_location("smc_events_batch_helpers", _batch_path)
_batch = importlib.util.module_from_spec(_batch_spec)
assert _batch_spec and _batch_spec.loader
_batch_spec.loader.exec_module(_batch)
_make_sqlite_session = _batch._make_sqlite_session


def _ensure_snapshot_table(db) -> None:
    db.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS smc_liquidity_pool_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code VARCHAR(32) NOT NULL,
                name VARCHAR(200),
                market_type VARCHAR(10) NOT NULL DEFAULT 'CN',
                period VARCHAR(16) NOT NULL DEFAULT 'daily',
                trade_date TEXT NOT NULL,
                price_adjust VARCHAR(10) NOT NULL DEFAULT 'qfq',
                last_close DOUBLE PRECISION,
                open_count INTEGER NOT NULL DEFAULT 0,
                swept_count INTEGER NOT NULL DEFAULT 0,
                broken_count INTEGER NOT NULL DEFAULT 0,
                pools TEXT NOT NULL DEFAULT '[]',
                answers TEXT NOT NULL DEFAULT '{}',
                created_at TEXT,
                updated_at TEXT,
                UNIQUE (code, trade_date, market_type, period)
            )
            """
        )
    )
    db.commit()


def test_upsert_and_query_pool_snapshots_roundtrip():
    db = _make_sqlite_session()
    _ensure_snapshot_table(db)
    saved = upsert_liquidity_pool_snapshots(
        db,
        [
            {
                "code": "600001",
                "name": "测试",
                "market_type": "CN",
                "period": "daily",
                "trade_date": "2024-02-10",
                "price_adjust": "qfq",
                "last_close": 15.2,
                "open_count": 2,
                "swept_count": 1,
                "broken_count": 0,
                "pools": [
                    {
                        "side": "sell_side",
                        "kind": "equal_lows",
                        "price": 14.0,
                        "status": "swept",
                        "status_label": "已扫",
                    }
                ],
                "answers": {
                    "imbalance_after_sweep": {
                        "asked": "扫后失衡？",
                        "value": "yes",
                        "text": "有同向 FVG",
                    }
                },
            }
        ],
    )
    db.commit()
    assert saved == 1

    listed = query_liquidity_pool_snapshots(
        db, trade_date="2024-02-10", market_type="CN", period="daily"
    )
    assert listed["total"] == 1
    assert listed["items"][0]["code"] == "600001"
    assert listed["summary"]["open"] == 2
    assert listed["source"] == "snapshot"

    one = get_liquidity_pool_snapshot(
        db, code="600001", trade_date="2024-02-10", market_type="CN", period="daily"
    )
    assert one is not None
    assert one["answers"]["imbalance_after_sweep"]["value"] == "yes"
    assert one["pools"][0]["status"] == "swept"


def test_delete_stale_pool_snapshots_scoped():
    db = _make_sqlite_session()
    _ensure_snapshot_table(db)
    upsert_liquidity_pool_snapshots(
        db,
        [
            {
                "code": "600001",
                "name": "A",
                "market_type": "CN",
                "period": "daily",
                "trade_date": "2024-02-10",
                "pools": [],
                "answers": {},
            },
            {
                "code": "600002",
                "name": "B",
                "market_type": "CN",
                "period": "daily",
                "trade_date": "2024-02-10",
                "pools": [],
                "answers": {},
            },
        ],
    )
    db.commit()
    deleted = delete_stale_liquidity_pool_snapshots(
        db,
        trade_date="2024-02-10",
        market_type="CN",
        period="daily",
        keep_codes=["600001"],
        scope_codes=["600001", "600002"],
    )
    db.commit()
    assert deleted == 1
    listed = query_liquidity_pool_snapshots(db, trade_date="2024-02-10")
    assert listed["total"] == 1
    assert listed["items"][0]["code"] == "600001"


def test_compute_snapshots_for_seeded_quotes():
    db = _make_sqlite_session()
    _ensure_snapshot_table(db)
    start = date(2024, 6, 1)
    asof = (start + timedelta(days=39)).isoformat()
    for i in range(40):
        px = 10.0 + (i % 5) * 0.4
        db.execute(
            text(
                """
                INSERT INTO historical_quotes
                (code, date, open, high, low, close, volume, name)
                VALUES ('000001', :date, :px, :high, :low, :px, 1000, '平安')
                """
            ),
            {
                "date": (start + timedelta(days=i)).isoformat(),
                "px": px,
                "high": px + 0.3,
                "low": px - 0.3,
            },
        )
    db.commit()

    out = compute_liquidity_pool_snapshots_for_date(
        db,
        trade_date=asof,
        market_type="CN",
        period="daily",
        stock_codes=["000001"],
        persist=True,
    )
    assert out["ok"] is True
    assert out["screened"] == 1
    assert out["saved"] >= 0
    # 样本足够时应写入
    assert out["saved"] == 1
    one = get_liquidity_pool_snapshot(db, code="000001", trade_date=asof)
    assert one is not None
    assert "answers" in one
    assert isinstance(one["pools"], list)


def test_smc_liquidity_pools_cn_node_registered():
    node = get_node("smc_liquidity_pools_cn")
    assert node is not None
    assert node.name == "SMC扫荡池日快照(A股)"
    assert "smc_liquidity_pool_snapshots" in (node.description or "")


def test_smc_liquidity_watchlist_filter_for_sweeps_and_pools():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend_api.admin.smc_liquidity_admin_routes import (
        _require_admin,
        router as liq_router,
    )
    from backend_api.database import get_db
    from backend_core.analysis.smc_events.liquidity_storage import upsert_liquidity_sweeps

    db = _make_sqlite_session()
    _ensure_snapshot_table(db)
    db.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS watchlist (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                stock_code VARCHAR(32)
            )
            """
        )
    )
    db.execute(
        text(
            "INSERT INTO watchlist (user_id, stock_code) VALUES (1, 'SH600519'), (2, '00700.HK')"
        )
    )
    upsert_liquidity_sweeps(
        db,
        [
            {
                "code": "600519",
                "name": "贵州茅台",
                "market_type": "CN",
                "period": "daily",
                "trade_date": "2026-12-28",
                "direction": "bullish",
                "direction_label": "看涨扫单",
                "pool_side": "sell_side",
                "pool_kind": "swing_low",
                "pool_price": 1500.0,
                "pool_date": "2026-12-10",
                "wick": 1495.0,
                "close": 1520.0,
                "penetration_pct": 0.33,
                "price_adjust": "qfq",
            },
            {
                "code": "000001",
                "name": "平安银行",
                "market_type": "CN",
                "period": "daily",
                "trade_date": "2026-12-28",
                "direction": "bearish",
                "direction_label": "看跌扫单",
                "pool_side": "buy_side",
                "pool_kind": "swing_high",
                "pool_price": 11.0,
                "pool_date": "2026-12-10",
                "wick": 11.2,
                "close": 10.8,
                "penetration_pct": 1.82,
                "price_adjust": "qfq",
            },
            {
                "code": "00700",
                "name": "腾讯控股",
                "market_type": "HK",
                "period": "daily",
                "trade_date": "2026-12-28",
                "direction": "bullish",
                "direction_label": "看涨扫单",
                "pool_side": "sell_side",
                "pool_kind": "equal_lows",
                "pool_price": 400.0,
                "pool_date": "2026-12-12",
                "wick": 398.0,
                "close": 405.0,
                "penetration_pct": 0.5,
                "price_adjust": "qfq",
            },
        ],
    )
    upsert_liquidity_pool_snapshots(
        db,
        [
            {
                "code": "600519",
                "name": "贵州茅台",
                "market_type": "CN",
                "period": "daily",
                "trade_date": "2026-12-28",
                "price_adjust": "qfq",
                "last_close": 1520.0,
                "open_count": 2,
                "swept_count": 1,
                "broken_count": 0,
                "pools": [{"side": "sell_side", "kind": "swing_low", "price": 1500.0, "status": "open"}],
                "answers": {},
            },
            {
                "code": "000001",
                "name": "平安银行",
                "market_type": "CN",
                "period": "daily",
                "trade_date": "2026-12-28",
                "price_adjust": "qfq",
                "last_close": 10.8,
                "open_count": 3,
                "swept_count": 0,
                "broken_count": 1,
                "pools": [{"side": "buy_side", "kind": "swing_high", "price": 11.0, "status": "open"}],
                "answers": {},
            },
        ],
    )
    db.commit()

    app = FastAPI()
    app.include_router(liq_router)
    app.dependency_overrides[_require_admin] = lambda: object()

    def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    client = TestClient(app)

    try:
        # 1. 扫单事件 WATCHLIST 过滤
        r_sw = client.get("/api/admin/smc-liquidity/sweeps?market_type=WATCHLIST&period=daily")
        assert r_sw.status_code == 200
        sw_data = r_sw.json()["data"]
        assert sw_data["total"] == 2
        assert {it["code"] for it in sw_data["items"]} == {"600519", "00700"}
        assert sw_data["summary"]["bullish"] == 2

        r_sw_dates = client.get("/api/admin/smc-liquidity/sweeps/dates?market_type=WATCHLIST&period=daily")
        assert r_sw_dates.status_code == 200
        assert r_sw_dates.json()["data"]["items"][0]["total"] == 2

        # 2. 扫荡池读库快照 WATCHLIST 过滤（列表 + 单标的）
        r_pl = client.get(
            "/api/admin/smc-liquidity/pools?market_type=WATCHLIST&period=daily&source=snapshot"
        )
        assert r_pl.status_code == 200
        pl_data = r_pl.json()["data"]
        assert pl_data["total"] == 1
        assert pl_data["items"][0]["code"] == "600519"
        assert pl_data["summary"]["open"] == 2

        r_pl_one_ok = client.get(
            "/api/admin/smc-liquidity/pools?code=600519&market_type=WATCHLIST&period=daily&source=snapshot"
        )
        assert r_pl_one_ok.status_code == 200
        assert r_pl_one_ok.json()["data"]["ok"] is True

        r_pl_one_miss = client.get(
            "/api/admin/smc-liquidity/pools?code=000001&market_type=WATCHLIST&period=daily&source=snapshot"
        )
        assert r_pl_one_miss.status_code == 200
        assert r_pl_one_miss.json()["data"]["ok"] is False

        r_pl_dates = client.get(
            "/api/admin/smc-liquidity/pools/dates?market_type=WATCHLIST&period=daily"
        )
        assert r_pl_dates.status_code == 200
        assert r_pl_dates.json()["data"]["items"][0]["total"] == 1

        # 3. 清空自选股后安全返回空
        db.execute(text("DELETE FROM watchlist"))
        db.commit()
        r_empty_sw = client.get("/api/admin/smc-liquidity/sweeps?market_type=WATCHLIST&period=daily")
        assert r_empty_sw.status_code == 200
        assert r_empty_sw.json()["data"]["total"] == 0

        r_empty_pl = client.get(
            "/api/admin/smc-liquidity/pools?market_type=WATCHLIST&period=daily&source=snapshot"
        )
        assert r_empty_pl.status_code == 200
        assert r_empty_pl.json()["data"]["total"] == 0
    finally:
        db.close()
