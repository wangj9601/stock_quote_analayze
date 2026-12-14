# -*- coding: utf-8 -*-
"""近端看涨扫单软对齐：证据、排序、开关。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from sqlalchemy import text

from backend_core.recommend.smc_strategy_align import apply_primary_smc_alignment
from backend_core.recommend.smc_sweep_align import (
    SWEEP_EVIDENCE_BIT,
    join_sweep_summary,
    load_recent_bull_sweeps,
    note_with_sweep,
    sweep_soft_align_enabled,
)
from backend_core.recommend.structure_rules import _sort_key, cap_idea_items

_batch_path = Path(__file__).resolve().with_name("test_smc_events_batch.py")
_batch_spec = importlib.util.spec_from_file_location("smc_events_batch_helpers", _batch_path)
_batch = importlib.util.module_from_spec(_batch_spec)
assert _batch_spec and _batch_spec.loader
_batch_spec.loader.exec_module(_batch)
_make_sqlite_session = _batch._make_sqlite_session

ASOF = "2024-02-10"


def _ensure_sweep_table(db) -> None:
    db.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS smc_liquidity_sweeps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code VARCHAR(32) NOT NULL,
                name VARCHAR(200),
                market_type VARCHAR(10) NOT NULL DEFAULT 'CN',
                period VARCHAR(16) NOT NULL DEFAULT 'daily',
                trade_date TEXT NOT NULL,
                direction VARCHAR(16) NOT NULL,
                direction_label VARCHAR(32),
                pool_side VARCHAR(16),
                pool_kind VARCHAR(24),
                pool_price DOUBLE PRECISION,
                pool_date TEXT,
                wick DOUBLE PRECISION,
                close DOUBLE PRECISION,
                penetration_pct DOUBLE PRECISION,
                price_adjust VARCHAR(10) NOT NULL DEFAULT 'qfq',
                detail TEXT,
                created_at TEXT,
                updated_at TEXT,
                UNIQUE (code, trade_date, market_type, period)
            )
            """
        )
    )
    db.commit()


def _insert_sweep(db, code: str, trade_date: str, direction: str = "bullish") -> None:
    db.execute(
        text(
            """
            INSERT INTO smc_liquidity_sweeps (
                code, name, market_type, period, trade_date, direction, direction_label,
                pool_side, pool_kind, pool_price, pool_date, close, penetration_pct, price_adjust
            ) VALUES (
                :code, '测试', 'CN', 'daily', :td, :dir, '看涨扫单',
                'sell_side', 'equal_lows', 14.0, '2024-02-06', 14.5, 4.2, 'qfq'
            )
            """
        ),
        {"code": code, "td": trade_date, "dir": direction},
    )
    db.commit()


def test_load_recent_bull_sweeps_keeps_latest_in_window(monkeypatch):
    monkeypatch.delenv("ENABLE_SMC_SWEEP_SOFT_ALIGN", raising=False)
    db = _make_sqlite_session()
    _ensure_sweep_table(db)
    _insert_sweep(db, "600001", "2024-02-05")
    _insert_sweep(db, "600001", "2024-02-09")
    _insert_sweep(db, "600002", "2024-02-01")  # 超出 6 日窗口
    _insert_sweep(db, "600003", "2024-02-08", direction="bearish")

    got = load_recent_bull_sweeps(db, ["600001", "600002", "600003"], ASOF, lookback_days=6)
    assert "600001" in got
    assert got["600001"]["trade_date"] == "2024-02-09"
    assert "600002" not in got
    assert "600003" not in got


def test_load_respects_disable_switch(monkeypatch):
    monkeypatch.setenv("ENABLE_SMC_SWEEP_SOFT_ALIGN", "false")
    assert sweep_soft_align_enabled() is False
    db = _make_sqlite_session()
    _ensure_sweep_table(db)
    _insert_sweep(db, "600001", "2024-02-09")
    assert load_recent_bull_sweeps(db, ["600001"], ASOF) == {}


def test_note_and_summary_helpers():
    sweep = {"trade_date": "2024-02-09"}
    assert SWEEP_EVIDENCE_BIT in note_with_sweep("量比 1.80", sweep)
    assert note_with_sweep("量比 1.80", None) == "量比 1.80"
    text = join_sweep_summary("趋势延续", sweep)
    assert "近端看涨扫单（2024-02-09）" in text
    assert join_sweep_summary(text, sweep) == text  # 不重复


def test_align_attaches_sweep_evidence_without_changing_action():
    pack = {
        "recent_bull": {
            "trade_date": ASOF,
            "event_key": "bos_bullish",
            "level": 19.0,
            "close": 20.0,
            "ob_dir": "bullish",
            "ob_low": 19.2,
            "ob_high": 20.4,
        },
        "latest_daily": None,
        "prior_highs": [],
        "recent_bull_sweep": {
            "trade_date": "2024-02-09",
            "direction": "bullish",
            "pool_side": "sell_side",
            "pool_kind": "equal_lows",
            "pool_price": 14.0,
        },
    }
    out = apply_primary_smc_alignment(
        primary_strategy="urt",
        strategy_row={"ma20": 19.0, "close": 20.0},
        gms_row={},
        action="buy",
        summary="原摘要",
        stop_zone={"price": 18.0, "source": "strategy"},
        close=20.0,
        flow_signal=None,
        role=None,
        pack=pack,
        asof=ASOF,
    )
    assert out["action"] == "buy"
    assert out["evidence"]["has_recent_bull_sweep"] is True
    assert out["evidence"]["recent_bull_sweep"]["trade_date"] == "2024-02-09"
    assert SWEEP_EVIDENCE_BIT in out["summary"]


def test_structure_sort_prefers_sweep_boost():
    a = {
        "action": "buy",
        "code": "600002",
        "board_flow_rank": 1,
        "stock_net": 1e8,
        "rs_rating": 80,
        "role": "mid",
        "sweep_rank_boost": False,
    }
    b = {
        "action": "buy",
        "code": "600001",
        "board_flow_rank": 1,
        "stock_net": 1e8,
        "rs_rating": 80,
        "role": "mid",
        "sweep_rank_boost": True,
    }
    assert _sort_key(b) < _sort_key(a)
    capped = cap_idea_items([a, b])
    assert capped[0]["code"] == "600001"
