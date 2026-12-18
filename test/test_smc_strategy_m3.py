# -*- coding: utf-8 -*-
"""SMC 独立策略 M3 单元测试：三模式回测引擎、因子归因报告、任务/交易落库与 CSV 导出。"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend_api.models import (
    SMCBacktestTask,
    SMCBacktestTrade,
    SMCSignalTrace,
    SMCStrategyConfig,
)
from backend_core.strategies.smc import (
    SMC_IDM_REVERSAL,
    SMC_RETEST_CONFIRM,
    SMCConfigManager,
)
from backend_core.strategies.smc.backtest_factor_report import build_factor_report
from backend_core.strategies.smc.backtest_storage import SMCBacktestStorage
from backend_core.strategies.smc.backtest_worker import run_backtest_task_sync
from backend_core.strategies.smc.signal_storage import upsert_signal_traces


def _make_db():
    eng = create_engine("sqlite:///:memory:")
    for model in (SMCStrategyConfig, SMCSignalTrace, SMCBacktestTask, SMCBacktestTrade):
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


def test_backtest_factor_report_metrics_and_groupings():
    trades = [
        {
            "code": "600001",
            "signal_type": SMC_RETEST_CONFIRM,
            "trade_grade": "S",
            "exit_reason": "tp2_liquidity",
            "return_pct": 12.0,
            "max_up_pct": 14.0,
            "max_drawdown_pct": -1.5,
            "hold_days": 6,
            "detail": {"idm_detected": True, "retest_pattern": "pin_bar_bull", "rr_grade": "excellent"},
        },
        {
            "code": "600002",
            "signal_type": SMC_IDM_REVERSAL,
            "trade_grade": "A",
            "exit_reason": "structure_stop",
            "return_pct": -4.0,
            "max_up_pct": 1.0,
            "max_drawdown_pct": -4.5,
            "hold_days": 3,
            "detail": {"idm_detected": False, "retest_pattern": None, "rr_grade": "acceptable"},
        },
    ]
    rep = build_factor_report(trades, meta={"exit_mode": "structure_exit"})
    assert rep["total_trades"] == 2
    assert rep["win_rate"] == 50.0
    assert rep["avg_return_pct"] == 4.0
    assert rep["profit_factor"] == 3.0
    assert rep["by_signal_type"]["回踩确认买点"]["win_rate"] == 100.0
    assert rep["by_trade_grade"]["S"]["avg_return_pct"] == 12.0
    assert rep["by_idm"]["扫单后二次诱盘"]["win_rate"] == 100.0
    assert rep["by_retest_pattern"]["看涨长下影（Pin Bar）"]["count"] == 1
    assert rep["by_exit_reason"]["TP2流动性止盈"]["count"] == 1


def test_backtest_runner_from_trace_cache_three_modes_and_storage_roundtrip():
    db = _make_db()
    try:
        cm = SMCConfigManager()
        cfg = cm.ensure_default_config(db)

        # 构造两只股票：600001 信号后一路上涨触及 TP2=12.0；600002 信号后跌破止损 SL=9.5
        base = date(2026, 10, 1)
        sig_date = (base + timedelta(days=5)).isoformat()
        for i in range(15):
            dt = (base + timedelta(days=i)).isoformat()
            # 600001: 信号日收盘 10.0，之后涨到 12.2
            px1 = 10.0 if i <= 5 else 10.0 + (i - 5) * 0.45
            db.execute(
                text(
                    "INSERT INTO historical_quotes VALUES ('600001', :dt, :o, :h, :l, :c, 1500, '上涨股')"
                ),
                {"dt": dt, "o": px1 - 0.1, "h": px1 + 0.2, "l": px1 - 0.15, "c": px1},
            )
            # 600002: 信号日收盘 10.0，次日跌破 9.4
            px2 = 10.0 if i <= 5 else 9.3
            db.execute(
                text(
                    "INSERT INTO historical_quotes VALUES ('600002', :dt, :o, :h, :l, :c, 1500, '止损股')"
                ),
                {"dt": dt, "o": px2 + 0.1, "h": px2 + 0.15, "l": px2 - 0.1, "c": px2},
            )
        db.commit()

        upsert_signal_traces(
            db,
            [
                {
                    "code": "600001",
                    "name": "上涨股",
                    "trade_date": sig_date,
                    "signal_type": SMC_RETEST_CONFIRM,
                    "setup_ok": True,
                    "entry_signal": True,
                    "score": 88.0,
                    "close": 10.0,
                    "trade_grade": "S",
                    "sweep_resonance": True,
                    "idm_detected": True,
                    "retest_pattern": "pin_bar_bull",
                    "stop_loss": 9.5,
                    "tp1": 11.0,
                    "tp2": 12.0,
                    "rr_tp2": 4.0,
                    "risk_pct": 5.0,
                    "detail": {"trade_plan": {"rr_grade": "excellent"}},
                },
                {
                    "code": "600002",
                    "name": "止损股",
                    "trade_date": sig_date,
                    "signal_type": SMC_IDM_REVERSAL,
                    "setup_ok": True,
                    "entry_signal": True,
                    "score": 76.0,
                    "close": 10.0,
                    "trade_grade": "A",
                    "sweep_resonance": False,
                    "idm_detected": True,
                    "stop_loss": 9.5,
                    "tp1": 11.0,
                    "tp2": 12.0,
                    "rr_tp2": 4.0,
                    "risk_pct": 5.0,
                    "detail": {"trade_plan": {"rr_grade": "excellent"}},
                },
            ],
            config_id=cfg.id,
        )

        storage = SMCBacktestStorage()
        bt_cfg = {
            "start_date": sig_date,
            "end_date": sig_date,
            "strategy_config_id": cfg.id,
            "exit_mode": "structure_exit",
            "horizon_days": 10,
            "min_score": 70.0,
            "use_trace": True,
        }
        tid = storage.create_task(db, name="M3结构出场测试", config=bt_cfg)
        res = run_backtest_task_sync(tid, bt_cfg, db=db)
        assert res["ok"] is True

        task = storage.get_task(db, tid)
        assert task["status"] == "completed"
        assert task["has_csv"] is True
        assert task["summary"]["signal_source"] == "trace_cache"
        assert task["summary"]["total_trades"] == 2
        assert task["summary"]["win_rate"] == 50.0

        trades_page = storage.list_trades(db, tid)
        assert trades_page["total"] == 2
        by_code = {t["code"]: t for t in trades_page["items"]}
        assert by_code["600001"]["entry_date"] > by_code["600001"]["signal_date"]
        assert by_code["600001"]["exit_date"] > by_code["600001"]["entry_date"]
        assert by_code["600001"]["exit_reason"] == "tp2_liquidity"
        assert by_code["600001"]["return_pct"] == 15.94
        assert by_code["600002"]["entry_date"] > by_code["600002"]["signal_date"]
        assert by_code["600002"]["exit_date"] > by_code["600002"]["entry_date"]
        assert by_code["600002"]["exit_reason"] == "structure_stop"
        assert by_code["600002"]["is_win"] is False

        csv_bytes = storage.get_csv_bytes(db, tid)
        csv_text = csv_bytes.decode("utf-8-sig") if csv_bytes else ""
        assert "上涨股" in csv_text
        assert "回踩确认买点" in csv_text
        assert "TP2流动性止盈" in csv_text or "结构止损" in csv_text
        assert "\u2060600001" in csv_text  # 代码列文本前缀，避免 Excel 丢前导零

        # 命中率模式对照
        hr_cfg = {**bt_cfg, "exit_mode": "hit_rate", "target_pct": 0.10}
        tid_hr = storage.create_task(db, name="M3命中率对照", config=hr_cfg)
        res_hr = run_backtest_task_sync(tid_hr, hr_cfg, db=db)
        assert res_hr["ok"] is True
        assert res_hr["summary"]["by_exit_reason"]["触及目标止盈"]["count"] == 1

        listed = storage.list_tasks(db)
        assert listed["total"] == 2
        assert storage.delete_task(db, tid_hr) is True
        assert storage.list_tasks(db)["total"] == 1
    finally:
        db.close()
