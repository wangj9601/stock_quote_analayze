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
