# -*- coding: utf-8 -*-
"""指数实时采集：振幅异常与失败回滚。"""

import pandas as pd
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend_core.data_collectors.akshare import realtime_index_spot_ak as mod


def quote(code, name, **overrides):
    row = {
        "代码": code,
        "名称": name,
        "最新价": 101.0,
        "涨跌额": 1.0,
        "涨跌幅": 1.0,
        "今开": 100.0,
        "昨收": 100.0,
        "最高": 104.0,
        "最低": 98.0,
        "成交量": 1000.0,
        "成交额": 100000.0,
    }
    row.update(overrides)
    return row


@pytest.fixture
def env(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'index.db'}")
    sessions = sessionmaker(bind=engine)
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE index_realtime_quotes (
                code TEXT, name TEXT, price REAL, change REAL, pct_chg REAL,
                open REAL, pre_close REAL, high REAL, low REAL, volume REAL,
                amount REAL, amplitude REAL, volume_ratio REAL,
                update_time TEXT, collect_time TEXT, index_spot_type INT,
                PRIMARY KEY (code, update_time, index_spot_type)
            )
        """))
        conn.execute(text("""
            CREATE TABLE realtime_collect_operation_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                operation_type TEXT NOT NULL,
                operation_desc TEXT NOT NULL,
                affected_rows INTEGER,
                status TEXT NOT NULL,
                error_message TEXT,
                created_at TIMESTAMP
            )
        """))
        conn.execute(text("""
            INSERT INTO index_realtime_quotes (code, name, price, update_time, index_spot_type)
            VALUES ('sh000001', '上证指数', 3000, '2026-12-24 19:59:00', 2),
                   ('sz399001', '深证成指', 10000, '2026-12-24 19:59:00', 3)
        """))

    collector = mod.RealtimeIndexSpotAkCollector(db_path=str(tmp_path / "unused.db"))
    monkeypatch.setattr(collector, "_init_db", sessions)

    def set_sina(rows):
        monkeypatch.setattr(mod.ak, "stock_zh_index_spot_sina", lambda: pd.DataFrame(rows))

    yield collector, engine, set_sina
    engine.dispose()


def snapshot(engine):
    with engine.connect() as conn:
        rows = [dict(r) for r in conn.execute(text(
            "SELECT code, price, amplitude, update_time FROM index_realtime_quotes ORDER BY code"
        )).mappings()]
        logs = [dict(r) for r in conn.execute(text(
            "SELECT status, affected_rows, error_message FROM realtime_collect_operation_logs"
        )).mappings()]
    return rows, logs


@pytest.mark.parametrize("bad", [
    {"昨收": 0.0},
    {"昨收": None},
    {"昨收": float("nan")},
    {"昨收": "-"},
    {"昨收": -1.0},
    {"最高": float("nan")},
    {"最低": None},
])
def test_invalid_amplitude_keeps_following_shenzhen_indices(env, bad):
    collector, engine, set_sina = env
    set_sina([
        quote("sh000001", "上证指数"),
        quote("sh000867", "港中小企", **bad),
        quote("sz399001", "深证成指"),
        quote("sz399006", "创业板指"),
        quote("sh000300", "沪深300"),
    ])

    result = collector.collect_quotes()

    assert result is not None
    rows, logs = snapshot(engine)
    by_code = {r["code"]: r for r in rows}
    assert set(by_code) == {"sh000001", "sh000867", "sz399001", "sz399006", "sh000300"}
    assert by_code["sh000867"]["amplitude"] is None
    assert by_code["sh000001"]["amplitude"] == pytest.approx(6.0)
    assert by_code["sz399001"]["amplitude"] == pytest.approx(6.0)
    assert logs[0]["status"] == "success"
    assert logs[0]["affected_rows"] == 5


def test_eastmoney_amplitude_is_preserved(env, monkeypatch):
    collector, engine, _ = env

    def fail():
        raise RuntimeError("sina unavailable")

    monkeypatch.setattr(mod.ak, "stock_zh_index_spot_sina", fail)
    monkeypatch.setattr(collector, "_fetch_em_index_spot", lambda: pd.DataFrame([
        dict(quote("000001", "上证指数", 振幅=0.0), index_spot_type=2),
        dict(quote("399001", "深证成指", 振幅=None), index_spot_type=3),
    ]))

    assert collector.collect_quotes() is not None
    rows, _ = snapshot(engine)
    by_code = {r["code"]: r for r in rows}
    assert by_code["000001"]["amplitude"] == 0.0
    assert by_code["399001"]["amplitude"] == pytest.approx(6.0)


@pytest.mark.parametrize("failure", ["database", "source"])
def test_failure_rolls_back_and_records_error(env, monkeypatch, failure):
    collector, engine, set_sina = env
    before, _ = snapshot(engine)
    if failure == "database":
        with engine.begin() as conn:
            conn.execute(text("""
                CREATE TRIGGER fail_index_insert BEFORE INSERT ON index_realtime_quotes
                WHEN NEW.code = 'sh000867'
                BEGIN
                    SELECT RAISE(ABORT, 'simulated database failure');
                END
            """))
        set_sina([
            quote("sh000001", "上证指数"),
            quote("sh000867", "异常指数"),
            quote("sz399006", "创业板指"),
        ])
    else:
        def fail():
            raise RuntimeError("source unavailable")
        monkeypatch.setattr(collector, "_fetch_sina_index_spot", fail)
        monkeypatch.setattr(collector, "_fetch_em_index_spot", fail)

    assert collector.collect_quotes() is None
    after, logs = snapshot(engine)
    assert after == before
    assert len(logs) == 1
    assert logs[0]["status"] == "error"
    assert logs[0]["affected_rows"] == 0
    assert logs[0]["error_message"]
