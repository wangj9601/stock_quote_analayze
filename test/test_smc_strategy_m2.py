# -*- coding: utf-8 -*-
"""SMC 独立策略 M2 单元测试：signal_storage / trace_store / scheduled_precompute / 工作流节点注册。"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend_api.models import SMCSignalTrace, SMCStrategyConfig
from backend_core.strategies.smc import (
    SMC_IDM_REVERSAL,
    SMC_RETEST_CONFIRM,
    SMC_SETUP,
    SMCConfigManager,
)
from backend_core.strategies.smc.scheduled_precompute import (
    _select_day_rows_for_storage,
    scheduled_smc_signals_cn,
)
from backend_core.strategies.smc.signal_storage import (
    delete_stale_date_traces,
    is_date_scanned,
    load_traces,
    mark_date_scanned,
    purge_trace_range,
    query_trace_by_code,
    upsert_signal_traces,
)


def _make_db():
    eng = create_engine("sqlite:///:memory:")
    for model in (SMCStrategyConfig, SMCSignalTrace):
        model.__table__.create(bind=eng, checkfirst=True)
    db = sessionmaker(bind=eng)()
    db.execute(
        text(
            """
            CREATE TABLE historical_quotes (
                code TEXT, date TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL, name TEXT
            )
            """
        )
    )
    db.execute(
        text(
            """
            CREATE TABLE stock_adj_factor (
                code TEXT, source TEXT, trade_date TEXT, adj_factor REAL
            )
            """
        )
    )
    db.commit()
    return db


def test_signal_storage_upsert_idempotent_stale_cleanup_and_queries():
    db = _make_db()
    try:
        cm = SMCConfigManager()
        cfg = cm.ensure_default_config(db)

        rows = [
            {
                "code": "600001",
                "name": "主板股",
                "trade_date": "2026-12-10",
                "signal_type": SMC_RETEST_CONFIRM,
                "setup_ok": True,
                "entry_signal": True,
                "score": 88.0,
                "close": 12.5,
                "trade_grade": "S",
                "sweep_resonance": True,
                "idm_detected": False,
                "retest_pattern": "pin_bar_bull",
                "zone_kind": "ob_fvg_overlap",
                "zone_low": 12.0,
                "zone_high": 12.6,
                "stop_loss": 11.8,
                "tp1": 13.5,
                "tp2": 14.8,
                "rr_tp2": 3.29,
                "risk_pct": 5.6,
                "detail": {"note": "test"},
            },
            {
                "code": "300001",
                "name": "创业股",
                "trade_date": "2026-12-10",
                "signal_type": SMC_SETUP,
                "setup_ok": True,
                "entry_signal": False,
                "score": 62.0,
                "close": 20.0,
                "trade_grade": "A",
            },
        ]
        assert upsert_signal_traces(db, rows, config_id=cfg.id) == 2
        # 幂等重跑更新分数
        rows[0]["score"] = 91.5
        assert upsert_signal_traces(db, [rows[0]], config_id=cfg.id) == 1

        mark_date_scanned(db, trade_date="2026-12-10", config_id=cfg.id)
        assert is_date_scanned(db, trade_date="2026-12-10", config_id=cfg.id) is True

        all_items = load_traces(db, trade_date="2026-12-10", config_id=cfg.id)
        assert [it["code"] for it in all_items] == ["600001", "300001"]
        assert all_items[0]["score"] == 91.5

        buy_only = load_traces(db, trade_date="2026-12-10", config_id=cfg.id, entry_only=True)
        assert [it["code"] for it in buy_only] == ["600001"]

        cyb_only = load_traces(db, trade_date="2026-12-10", config_id=cfg.id, cn_board_segments=["CYB"])
        assert [it["code"] for it in cyb_only] == ["300001"]

        hist = query_trace_by_code(db, code="600001", config_id=cfg.id)
        assert len(hist) == 1 and hist[0]["signal_type"] == SMC_RETEST_CONFIRM

        removed = delete_stale_date_traces(
            db,
            trade_date="2026-12-10",
            config_id=cfg.id,
            keep_keys=[("600001", SMC_RETEST_CONFIRM)],
        )
        assert removed == 1
        assert len(load_traces(db, trade_date="2026-12-10", config_id=cfg.id)) == 1

        purged = purge_trace_range(db, config_id=cfg.id, start_date="2026-12-10", end_date="2026-12-10")
        assert purged >= 2  # 含占位行
        assert is_date_scanned(db, trade_date="2026-12-10", config_id=cfg.id) is False
    finally:
        db.close()


def test_select_day_rows_for_storage_floor_and_watch_cap():
    rows = [
        {"code": "000001", "entry_signal": True, "signal_type": SMC_RETEST_CONFIRM, "score": 82.0},
        {"code": "000002", "entry_signal": True, "signal_type": SMC_IDM_REVERSAL, "score": 45.0},  # 低于地板分 50
        {"code": "000001", "entry_signal": False, "signal_type": SMC_SETUP, "score": 78.0},  # 与买点同代码去重
        {"code": "000003", "entry_signal": False, "signal_type": SMC_SETUP, "score": 70.0},
        {"code": "000004", "entry_signal": False, "signal_type": SMC_SETUP, "score": 65.0},
        {"code": "000005", "entry_signal": False, "signal_type": SMC_SETUP, "score": 60.0},
    ]
    selected, n_buy, n_setup = _select_day_rows_for_storage(rows, storage_floor=50.0, watch_cap=2)
    assert n_buy == 1
    assert n_setup == 2
    assert [r["code"] for r in selected] == ["000001", "000003", "000004"]


def test_scheduled_precompute_end_to_end_on_sqlite():
    db = _make_db()
    try:
        base = date(2026, 10, 1)
        for i in range(45):
            dt = (base + timedelta(days=i)).isoformat()
            px = 12.0 + (i % 7) * 0.3
            db.execute(
                text(
                    """
                    INSERT INTO historical_quotes (code, date, open, high, low, close, volume, name)
                    VALUES ('600519', :dt, :o, :h, :l, :c, 1500, '测试茅台')
                    """
                ),
                {"dt": dt, "o": px - 0.1, "h": px + 0.25, "l": px - 0.25, "c": px},
            )
        db.commit()
        target = (base + timedelta(days=44)).isoformat()

        res = scheduled_smc_signals_cn(trade_date=target, db=db)
        assert res["ok"] is True
        assert len(res["configs"]) == 1
        cid = res["configs"][0]
        assert is_date_scanned(db, trade_date=target, config_id=cid) is True
    finally:
        db.close()


def test_workflow_node_smc_strategy_signals_cn_registered():
    from backend_core.data_collectors.workflow.node_registry import get_node

    node = get_node("smc_strategy_signals_cn")
    assert node is not None
    assert node.category == "strategy"
    assert "SMC" in node.name
