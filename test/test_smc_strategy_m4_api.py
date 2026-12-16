# -*- coding: utf-8 -*-
"""SMC 独立策略 M4 端到端 API 单元测试：管理端 /api/admin/smc-strategy 与前台 /api/stock/smc-strategy。"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend_api.admin.smc_strategy_admin_routes import (
    _require_admin,
    router as admin_router,
)
from backend_api.database import get_db
from backend_api.models import (
    SMCBacktestTask,
    SMCBacktestTrade,
    SMCSignalTrace,
    SMCStrategyConfig,
)
from backend_api.stock.smc_strategy_frontend_routes import router as frontend_router
from backend_core.strategies.smc import SMC_RETEST_CONFIRM, SMC_SETUP
from backend_core.strategies.smc.signal_storage import (
    mark_date_scanned,
    upsert_signal_traces,
)


def _make_app_and_db():
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    for model in (SMCStrategyConfig, SMCSignalTrace, SMCBacktestTask, SMCBacktestTrade):
        model.__table__.create(bind=eng, checkfirst=True)
    SessionLocal = sessionmaker(bind=eng)
    db = SessionLocal()
    db.execute(
        text(
            "CREATE TABLE historical_quotes (code TEXT, date TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL, name TEXT)"
        )
    )
    db.execute(
        text("CREATE TABLE stock_adj_factor (code TEXT, source TEXT, trade_date TEXT, adj_factor REAL)")
    )
    db.commit()

    app = FastAPI()
    app.include_router(admin_router)
    app.include_router(frontend_router)

    def _override_db():
        s = SessionLocal()
        try:
            yield s
        finally:
            s.close()

    class _DummyAdmin:
        username = "tester"

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[_require_admin] = lambda: _DummyAdmin()
    return TestClient(app), db


def test_admin_and_frontend_smc_strategy_routes_end_to_end():
    client, db = _make_app_and_db()
    try:
        # 1) 默认参数与参数版本 CRUD
        r_def = client.get("/api/admin/smc-strategy/default-params")
        assert r_def.status_code == 200
        assert r_def.json()["data"]["min_score"] == 70.0

        r_list = client.get("/api/admin/smc-strategy/strategy-configs")
        assert r_list.status_code == 200
        assert len(r_list.json()["data"]) == 1
        default_id = r_list.json()["data"][0]["id"]

        r_new = client.post(
            "/api/admin/smc-strategy/strategy-configs",
            json={
                "name": "SMC高频测试版",
                "version_label": "v1.2",
                "config_params": {"enable_bos_pullback": True, "min_score": 65.0},
            },
        )
        assert r_new.status_code == 200
        new_id = r_new.json()["data"]["id"]
        assert r_new.json()["data"]["config_params"]["enable_bos_pullback"] is True

        r_upd = client.put(
            f"/api/admin/smc-strategy/strategy-configs/{new_id}",
            json={"description": "已更新"},
        )
        assert r_upd.status_code == 200
        assert r_upd.json()["data"]["description"] == "已更新"

        # 2) 预写入信号，测试管理端 /signals、/trace/stats 和前台 /screen、/history
        upsert_signal_traces(
            db,
            [
                {
                    "code": "600001",
                    "name": "测试主板",
                    "trade_date": "2026-12-10",
                    "signal_type": SMC_RETEST_CONFIRM,
                    "setup_ok": True,
                    "entry_signal": True,
                    "score": 86.0,
                    "close": 12.5,
                    "trade_grade": "S",
                    "sweep_resonance": True,
                    "idm_detected": True,
                    "retest_pattern": "pin_bar_bull",
                    "zone_kind": "ob_fvg_overlap",
                    "zone_low": 12.0,
                    "zone_high": 12.6,
                    "stop_loss": 11.8,
                    "tp1": 13.5,
                    "tp2": 14.8,
                    "rr_tp2": 3.2,
                    "risk_pct": 5.6,
                },
                {
                    "code": "300001",
                    "name": "测试创业",
                    "trade_date": "2026-12-10",
                    "signal_type": SMC_SETUP,
                    "setup_ok": True,
                    "entry_signal": False,
                    "score": 60.0,
                    "close": 20.0,
                },
            ],
            config_id=default_id,
        )
        mark_date_scanned(db, trade_date="2026-12-10", config_id=default_id)

        r_sig = client.get("/api/admin/smc-strategy/signals?trade_date=2026-12-10")
        assert r_sig.status_code == 200
        assert r_sig.json()["data"]["total"] == 2
        assert r_sig.json()["data"]["scanned"] is True

        r_stats = client.get(f"/api/admin/smc-strategy/trace/stats?config_id={default_id}")
        assert r_stats.status_code == 200
        assert r_stats.json()["data"]["total_rows"] == 2

        # 前台选股接口（严选仅入场信号）
        r_scr = client.get(
            "/api/stock/smc-strategy/screen?scope=market&trade_date=2026-12-10&entry_only=true&strict_quality=true"
        )
        assert r_scr.status_code == 200
        scr = r_scr.json()
        assert scr["source"] == "trace_cache"
        assert scr["total"] == 1
        assert scr["items"][0]["code"] == "600001"
        assert scr["items"][0]["trade_grade"] == "S"

        # 前台可用版本与单股历史
        r_fc = client.get("/api/stock/smc-strategy/configs")
        assert r_fc.status_code == 200
        assert len(r_fc.json()["data"]) >= 1

        # 清理测试缓存与版本
        r_purge = client.post(
            "/api/admin/smc-strategy/trace/purge",
            json={"config_id": default_id},
        )
        assert r_purge.status_code == 200
        assert r_purge.json()["deleted_rows"] >= 2

        r_del = client.delete(f"/api/admin/smc-strategy/strategy-configs/{new_id}")
        assert r_del.status_code == 200
        assert r_del.json()["deleted"] is True
    finally:
        db.close()
