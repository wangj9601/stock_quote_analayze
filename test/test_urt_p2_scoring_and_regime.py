# -*- coding: utf-8 -*-
"""URT P2 因子诊断与打分优化单元测试：
1) 一字涨停板质量分特判；
2) yang_medium 超额阳线梯度模式（excess）；
3) structure_rr 甜区封顶衰减模式；
4) exclude_structure_rr_ge 过滤构建；
5) 大盘趋势 Regime 滤网（market_regime_filter_enabled）与 preloaded min_score 过滤。
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from backend_core.strategies.urt import backtest_runner as br
from backend_core.strategies.urt.config import URTConfigManager
from backend_core.strategies.urt.indicators import compute_candle_quality
from backend_core.strategies.urt.scoring import (
    _structure_position_score,
    _yang_medium_score,
)
from backend_core.strategies.urt.signal_filters import build_signal_filter_from_cfg


def test_compute_candle_quality_handles_flat_limit_up():
    # 一字涨停板：high==low==open==close=11.0，前收 10.0 (+10%)
    bars = [
        {"open": 11.0, "close": 11.0, "high": 11.0, "low": 11.0, "volume": 5000.0},
        {"open": 9.8, "close": 10.0, "high": 10.1, "low": 9.7, "volume": 2000.0},
        {"open": 9.6, "close": 9.8, "high": 9.9, "low": 9.5, "volume": 1500.0},
    ]
    q = compute_candle_quality(bars, window=3)
    assert q["breakout_body_ratio"] == 1.0
    assert q["breakout_amplitude"] == pytest.approx(0.1, abs=1e-4)
    assert q["quality_raw"] > 0.7


def test_yang_medium_excess_mode_breaks_constant_score():
    cfg_ratio = URTConfigManager().merge_overrides(None, yang_medium_score_mode="ratio")
    cfg_excess = URTConfigManager().merge_overrides(None, yang_medium_score_mode="excess")

    # 刚过门槛（10日6阳、15日8阳、20日10阳）vs 强势连阳（10日9阳、15日13阳、20日17阳）
    bare = {
        "yang_medium_ok": True,
        "yang_count_10": 6,
        "yang_count_15": 8,
        "yang_count_20": 10,
    }
    strong = {
        "yang_medium_ok": True,
        "yang_count_10": 9,
        "yang_count_15": 13,
        "yang_count_20": 17,
    }
    s_bare_r, _ = _yang_medium_score(bare, cfg_ratio)
    s_strong_r, _ = _yang_medium_score(strong, cfg_ratio)
    assert s_bare_r == 5.0 and s_strong_r == 5.0

    s_bare_e, m_bare = _yang_medium_score(bare, cfg_excess)
    s_strong_e, _ = _yang_medium_score(strong, cfg_excess)
    assert m_bare["mode"] == "excess"
    assert s_bare_e == pytest.approx(2.0, abs=1e-4)  # 0.4 * 5.0
    assert s_strong_e > s_bare_e + 1.5


def test_structure_rr_cap_decay_mode():
    cfg_off = URTConfigManager().merge_overrides(None, structure_rr_score_cap_enabled=False)
    cfg_on = URTConfigManager().merge_overrides(
        None,
        structure_rr_score_cap_enabled=True,
        structure_rr_score_decay_start=3.0,
        structure_rr_score_decay_zero=4.0,
    )
    # 关闭时 RR=4.5 仍拿满分 9.0
    _, meta_off = _structure_position_score(
        {"close": 100.0, "nearest_support": 99.0, "structure_rr": 4.5, "kde_ok": True},
        cfg_off,
    )
    assert meta_off["rr_score"] == 9.0

    # 开启后：RR=3.0 得满分 9.0，RR=3.5 衰减至 4.5，RR=4.0 衰减至 0.0
    _, m30 = _structure_position_score(
        {"close": 100.0, "nearest_support": 99.0, "structure_rr": 3.0, "kde_ok": True},
        cfg_on,
    )
    _, m35 = _structure_position_score(
        {"close": 100.0, "nearest_support": 99.0, "structure_rr": 3.5, "kde_ok": True},
        cfg_on,
    )
    _, m40 = _structure_position_score(
        {"close": 100.0, "nearest_support": 99.0, "structure_rr": 4.0, "kde_ok": True},
        cfg_on,
    )
    assert m30["rr_score"] == 9.0
    assert m35["rr_score"] == pytest.approx(4.5, abs=1e-2)
    assert m35["rr_reason"] == "rr_high_decay"
    assert m40["rr_score"] == 0.0
    assert m40["rr_reason"] == "rr_too_high_decay"


def test_build_signal_filter_includes_exclude_structure_rr_ge():
    flt = build_signal_filter_from_cfg({"exclude_structure_rr_ge": 4.0}, "standard")
    assert flt is not None
    assert flt["exclude_structure_rr_ge"] == 4.0


def test_backtest_market_regime_filter_blocks_bearish_days(monkeypatch):
    db = MagicMock()
    base_cfg = URTConfigManager().get_default_config()

    monkeypatch.setattr(br, "_trading_dates", lambda _db, _s, _e: ["2026-07-01", "2026-07-10"])
    monkeypatch.setattr(br.URTConfigManager, "ensure_default_row", lambda self, db: None)
    monkeypatch.setattr(br.URTConfigManager, "get_config", lambda self, sid, db=None: dict(base_cfg))
    monkeypatch.setattr(
        br,
        "_load_market_regime_map",
        lambda _db, **k: {"2026-07-01": False, "2026-07-10": True},
    )
    monkeypatch.setattr(
        "backend_core.analysis.smc_price.lookup_breakout_invalidation",
        lambda _db, _code, _d: None,
    )
    monkeypatch.setattr(
        br,
        "_future_bars",
        lambda _db, _c, _d, _n: [
            {"date": "2026-07-11", "open": 10.0, "high": 10.5, "low": 9.9, "close": 10.4},
            {"date": "2026-07-12", "open": 10.4, "high": 10.8, "low": 10.2, "close": 10.6},
        ],
    )

    preloaded = {
        "2026-07-01": [
            {
                "code": "000001",
                "name": "大盘弱势日股",
                "signal_date": "2026-07-01",
                "close": 10.0,
                "score": 80.0,
                "volume_multiple": 3.5,
                "nearest_support": 9.5,
                "nearest_resistance": 12.0,
                "kde_ok": True,
                "structure_rr": 2.0,
                "score_detail": {"parts": {"ma_bull": {"score": 8.0}}, "structure": {"atr": 0.25}},
            }
        ],
        "2026-07-10": [
            {
                "code": "000002",
                "name": "大盘强势日股",
                "signal_date": "2026-07-10",
                "close": 10.0,
                "score": 78.0,
                "volume_multiple": 3.5,
                "nearest_support": 9.5,
                "nearest_resistance": 12.0,
                "kde_ok": True,
                "structure_rr": 2.0,
                "score_detail": {"parts": {"ma_bull": {"score": 8.0}}, "structure": {"atr": 0.25}},
            }
        ],
    }

    res = br.run_urt_backtest(
        db,
        start_date="2026-07-01",
        end_date="2026-07-15",
        strategy_config_id=1,
        horizon_days=2,
        use_trace=True,
        exit_mode="structure_exit",
        config_overrides={"market_regime_filter_enabled": True, "market_regime_index_code": "000300"},
        preloaded_signals_by_date=preloaded,
    )
    sm = res["summary"]
    assert sm["total_signals"] == 1
    assert res["details"][0]["code"] == "000002"
    assert sm["market_regime_filter"]["enabled"] is True
    assert sm["market_regime_filter"]["blocked_days"] == 1
