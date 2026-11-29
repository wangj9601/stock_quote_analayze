# -*- coding: utf-8 -*-
"""URT：板块筛选可读缓存 + 空缓存命中 + 全市场无预计算可实时计算。"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

project_root = Path(__file__).resolve().parents[1]
for p in (str(project_root), str(project_root / "backend_api"), str(project_root / "backend_core")):
    if p not in sys.path:
        sys.path.insert(0, p)

from backend_core.strategies.urt.data_loader import (  # noqa: E402
    code_matches_urt_boards,
    normalize_urt_board_keys,
)
from backend_core.strategies.urt.frontend_interface import URTFrontendInterface  # noqa: E402

CFG = {
    "ma_period": 20,
    "volume_lookback": 20,
    "volume_multiple": 2.0,
    "min_score": 70,
    "yang_rule_a": True,
    "yang_rule_b": True,
    "use_turnover": False,
    "use_volume_ratio": False,
    "min_turnover": 0,
    "min_volume_ratio": 0,
    "signal_quality_mode": "standard",
}


def test_code_matches_urt_boards():
    assert code_matches_urt_boards("600519", ["SH_MAIN"]) is True
    assert code_matches_urt_boards("002230", ["SZ_SME"]) is True
    assert code_matches_urt_boards("000001", ["SZ_MAIN", "SZ_SME"]) is True
    assert code_matches_urt_boards("300750", ["SH_MAIN", "SZ_SME"]) is False
    assert code_matches_urt_boards("600519", None) is True
    assert normalize_urt_board_keys(["MAIN"]) == []


def test_screen_uses_cache_when_boards_set():
    rows = [
        {"code": "600519", "name": "茅台", "buy_signal": True, "score": 80},
        {"code": "002230", "name": "讯飞", "buy_signal": True, "score": 75},
        {"code": "300750", "name": "宁德", "buy_signal": True, "score": 90},
    ]
    db = MagicMock()
    with patch.object(URTFrontendInterface, "_resolve_config_id", return_value=1), patch(
        "backend_core.strategies.urt.frontend_interface.URTConfigManager"
    ) as CM, patch(
        "backend_core.strategies.urt.frontend_interface.URTDataLoader"
    ) as Loader, patch(
        "backend_core.strategies.urt.frontend_interface.query_buy_signals_for_date",
        return_value=rows,
    ) as q, patch(
        "backend_core.strategies.urt.frontend_interface.dates_ready_for_universe_backtest",
        return_value=set(),
    ), patch(
        "backend_core.strategies.urt.frontend_interface.get_trace_freshness",
        return_value={"stale": False, "need_recompute": False, "config_updated_at": None, "trace_computed_at": None},
    ), patch(
        "backend_core.strategies.urt.signal_detector.build_buy_logic",
        return_value={"filter_ok": True, "score_ok": True},
    ):
        cm = CM.return_value
        cm.get_config.return_value = CFG
        cm.merge_overrides.return_value = CFG
        Loader.resolve_effective_history_end_date.return_value = "2026-09-05"
        Loader.return_value = MagicMock()
        out = URTFrontendInterface.screen(
            db, scope="all", boards=["SH_MAIN", "SZ_SME"], config_id=1, prefer_cache=True, market="CN"
        )
    assert q.called
    assert q.call_args.kwargs.get("buy_only") is True
    assert {r["code"] for r in out["data"]} == {"600519", "002230"}
    assert out["data_source"] == "urt_signal_trace"
    assert out.get("include_non_buy") is False


def test_include_non_buy_reads_non_buy_cache_rows():
    """勾选允许非买点：缓存查询 buy_only=False，非买点高分行可进列表。"""
    rows = [
        {"code": "600519", "name": "茅台", "buy_signal": False, "score": 72, "volume_multiple": 3.0},
        {"code": "000001", "name": "平安", "buy_signal": True, "score": 80, "volume_multiple": 3.0},
        {"code": "300750", "name": "宁德", "buy_signal": False, "score": 71, "volume_multiple": 2.5},
    ]
    db = MagicMock()
    with patch.object(URTFrontendInterface, "_resolve_config_id", return_value=1), patch(
        "backend_core.strategies.urt.frontend_interface.URTConfigManager"
    ) as CM, patch(
        "backend_core.strategies.urt.frontend_interface.URTDataLoader"
    ) as Loader, patch(
        "backend_core.strategies.urt.frontend_interface.query_buy_signals_for_date",
        return_value=rows,
    ) as q, patch(
        "backend_core.strategies.urt.frontend_interface.dates_ready_for_universe_backtest",
        return_value={"2026-09-05"},
    ), patch(
        "backend_core.strategies.urt.frontend_interface.get_trace_freshness",
        return_value={"stale": False, "need_recompute": False, "config_updated_at": None, "trace_computed_at": None},
    ), patch(
        "backend_core.strategies.urt.signal_detector.build_buy_logic",
        return_value={"filter_ok": False, "score_ok": True},
    ), patch(
        "backend_core.strategies.urt.signal_filters.passes_signal_factor_filter",
        return_value=True,
    ):
        cm = CM.return_value
        cm.get_config.return_value = CFG
        cm.merge_overrides.return_value = CFG
        Loader.resolve_effective_history_end_date.return_value = "2026-09-05"
        Loader.return_value = MagicMock()
        out = URTFrontendInterface.screen(
            db,
            scope="all",
            config_id=1,
            prefer_cache=True,
            trace_only=True,
            include_non_buy=True,
            market="CN",
        )
    assert q.called
    assert q.call_args.kwargs.get("buy_only") is False
    codes = [r["code"] for r in out["data"]]
    assert codes[0] == "000001"  # 正式买点优先
    assert set(codes) == {"600519", "000001", "300750"}
    assert out.get("include_non_buy") is True
    assert out["data_source"] == "urt_signal_trace"


def test_empty_buy_signals_but_date_ready_uses_cache():
    """已预计算但当日无买点：应缓存命中空结果，禁止实时全扫。"""
    db = MagicMock()
    with patch.object(URTFrontendInterface, "_resolve_config_id", return_value=1), patch(
        "backend_core.strategies.urt.frontend_interface.URTConfigManager"
    ) as CM, patch(
        "backend_core.strategies.urt.frontend_interface.URTDataLoader"
    ) as Loader, patch(
        "backend_core.strategies.urt.frontend_interface.query_buy_signals_for_date",
        return_value=[],
    ), patch(
        "backend_core.strategies.urt.frontend_interface.dates_ready_for_universe_backtest",
        return_value={"2026-09-05"},
    ), patch(
        "backend_core.strategies.urt.frontend_interface.get_trace_freshness",
        return_value={"stale": False, "need_recompute": False, "config_updated_at": None, "trace_computed_at": None},
    ), patch(
        "backend_core.strategies.urt.frontend_interface.URTStrategyEngine"
    ) as Eng:
        cm = CM.return_value
        cm.get_config.return_value = CFG
        cm.merge_overrides.return_value = CFG
        Loader.resolve_effective_history_end_date.return_value = "2026-09-05"
        Loader.return_value = MagicMock()
        out = URTFrontendInterface.screen(db, scope="all", config_id=1, prefer_cache=True, market="CN")
    assert out["success"] is True
    assert out["data"] == []
    assert out["data_source"] == "urt_signal_trace"
    Eng.assert_not_called()


def test_empty_buys_hints_available_non_buy_rows():
    """仅买点为空但有非买点观察行时，文案应提示勾选「允许非买点信号」。"""
    obs = [
        {"code": "600939", "name": "a", "buy_signal": False, "score": 74.0, "volume_multiple": 2.0},
        {"code": "601216", "name": "b", "buy_signal": False, "score": 73.0, "volume_multiple": 2.0},
    ]

    def _query(*_a, **kwargs):
        return [] if kwargs.get("buy_only", True) else list(obs)

    db = MagicMock()
    with patch.object(URTFrontendInterface, "_resolve_config_id", return_value=1), patch(
        "backend_core.strategies.urt.frontend_interface.URTConfigManager"
    ) as CM, patch(
        "backend_core.strategies.urt.frontend_interface.URTDataLoader"
    ) as Loader, patch(
        "backend_core.strategies.urt.frontend_interface.query_buy_signals_for_date",
        side_effect=_query,
    ), patch(
        "backend_core.strategies.urt.frontend_interface.dates_ready_for_universe_backtest",
        return_value={"2026-11-27"},
    ), patch(
        "backend_core.strategies.urt.frontend_interface.get_trace_freshness",
        return_value={"stale": False, "need_recompute": False, "config_updated_at": None, "trace_computed_at": None},
    ), patch(
        "backend_core.strategies.urt.frontend_interface.URTStrategyEngine"
    ) as Eng:
        cm = CM.return_value
        cm.get_config.return_value = CFG
        cm.merge_overrides.return_value = CFG
        Loader.resolve_effective_history_end_date.return_value = "2026-11-27"
        Loader.return_value = MagicMock()
        out = URTFrontendInterface.screen(
            db, scope="all", config_id=1, prefer_cache=True, trace_only=True, market="CN"
        )
    assert out["success"] is True
    assert out["data"] == []
    assert out.get("non_buy_available_count") == 2
    assert "非买点观察行" in (out.get("message") or "")
    assert "允许非买点信号" in (out.get("message") or "")
    Eng.assert_not_called()


def test_full_market_no_precompute_failfast():
    """无预计算时默认快速失败，避免拖成网关 502。"""
    db = MagicMock()
    fake_stocks = [(f"{i:06d}", f"n{i}") for i in range(600)]
    with patch.object(URTFrontendInterface, "_resolve_config_id", return_value=1), patch(
        "backend_core.strategies.urt.frontend_interface.URTConfigManager"
    ) as CM, patch(
        "backend_core.strategies.urt.frontend_interface.URTDataLoader"
    ) as Loader, patch(
        "backend_core.strategies.urt.frontend_interface.query_buy_signals_for_date",
        return_value=[],
    ), patch(
        "backend_core.strategies.urt.frontend_interface.dates_ready_for_universe_backtest",
        return_value=set(),
    ), patch(
        "backend_core.strategies.urt.frontend_interface.get_trace_freshness",
        return_value={"stale": False, "need_recompute": False, "config_updated_at": None, "trace_computed_at": None},
    ), patch.dict("os.environ", {"URT_ALLOW_FULL_MARKET_REALTIME": "0"}, clear=False):
        cm = CM.return_value
        cm.get_config.return_value = CFG
        cm.merge_overrides.return_value = CFG
        Loader.resolve_effective_history_end_date.return_value = "2026-09-05"
        loader = MagicMock()
        loader.list_a_share_candidates.return_value = fake_stocks
        Loader.return_value = loader
        out = URTFrontendInterface.screen(db, scope="all", config_id=1, prefer_cache=True, market="CN")
    assert out["success"] is False
    assert out.get("need_precompute") is True
    assert "预计算" in (out.get("message") or "")


def test_full_market_no_precompute_allows_realtime():
    """无预计算时默认允许全市场实时计算。"""
    db = MagicMock()
    fake_stocks = [(f"{i:06d}", f"n{i}") for i in range(3)]
    hit = {"code": "600519", "name": "茅台", "buy_signal": True, "score": 80}
    with patch.object(URTFrontendInterface, "_resolve_config_id", return_value=1), patch(
        "backend_core.strategies.urt.frontend_interface.URTConfigManager"
    ) as CM, patch(
        "backend_core.strategies.urt.frontend_interface.URTDataLoader"
    ) as Loader, patch(
        "backend_core.strategies.urt.frontend_interface.query_buy_signals_for_date",
        return_value=[],
    ), patch(
        "backend_core.strategies.urt.frontend_interface.dates_ready_for_universe_backtest",
        return_value=set(),
    ), patch(
        "backend_core.strategies.urt.frontend_interface.get_trace_freshness",
        return_value={"stale": False, "need_recompute": False, "config_updated_at": None, "trace_computed_at": None},
    ), patch(
        "backend_core.strategies.urt.frontend_interface.URTStrategyEngine"
    ) as Eng, patch.dict("os.environ", {"URT_ALLOW_FULL_MARKET_REALTIME": "1"}, clear=False):
        cm = CM.return_value
        cm.get_config.return_value = CFG
        cm.merge_overrides.return_value = CFG
        Loader.resolve_effective_history_end_date.return_value = "2026-09-21"
        loader = MagicMock()
        loader.list_a_share_candidates.return_value = fake_stocks
        Loader.return_value = loader
        Eng.return_value.screen_universe.return_value = [hit]
        out = URTFrontendInterface.screen(db, scope="all", config_id=1, prefer_cache=True, market="CN")
    assert out["success"] is True
    assert out["data_source"] == "realtime"
    assert out["data"] and out["data"][0]["code"] == "600519"
    Eng.return_value.screen_universe.assert_called_once()


def test_trace_only_blocks_full_market_realtime_even_when_env_allows():
    """选股页 trace_only：无采集时返回空列表，不回退全量现算。"""
    db = MagicMock()
    with patch.object(URTFrontendInterface, "_resolve_config_id", return_value=1), patch(
        "backend_core.strategies.urt.frontend_interface.URTConfigManager"
    ) as CM, patch(
        "backend_core.strategies.urt.frontend_interface.URTDataLoader"
    ) as Loader, patch(
        "backend_core.strategies.urt.frontend_interface.query_buy_signals_for_date",
        return_value=[],
    ), patch(
        "backend_core.strategies.urt.frontend_interface.dates_ready_for_universe_backtest",
        return_value=set(),
    ), patch(
        "backend_core.strategies.urt.frontend_interface.get_trace_freshness",
        return_value={"stale": False, "need_recompute": False, "config_updated_at": None, "trace_computed_at": None},
    ), patch(
        "backend_core.strategies.urt.frontend_interface.URTStrategyEngine"
    ) as Eng, patch.dict("os.environ", {"URT_ALLOW_FULL_MARKET_REALTIME": "1"}, clear=False):
        cm = CM.return_value
        cm.get_config.return_value = CFG
        cm.merge_overrides.return_value = CFG
        Loader.resolve_effective_history_end_date.return_value = "2026-09-21"
        Loader.return_value = MagicMock()
        out = URTFrontendInterface.screen(
            db,
            scope="all",
            config_id=1,
            prefer_cache=True,
            trace_only=True,
            market="CN",
        )
    assert out["success"] is True
    assert out.get("data") == []
    assert out.get("need_precompute") is True
    assert out.get("trace_only") is True
    assert "不重新计算" in (out.get("message") or "")
    Eng.assert_not_called()


def test_trace_only_watchlist_reads_cache_not_realtime():
    """自选/个股 trace_only：只过滤已采集买点，不现算明细。"""
    rows = [
        {"code": "600519", "name": "茅台", "buy_signal": True, "score": 88, "volume_multiple": 3.2},
        {"code": "000001", "name": "平安", "buy_signal": True, "score": 75, "volume_multiple": 2.1},
    ]
    db = MagicMock()
    with patch.object(URTFrontendInterface, "_resolve_config_id", return_value=1), patch(
        "backend_core.strategies.urt.frontend_interface.URTConfigManager"
    ) as CM, patch(
        "backend_core.strategies.urt.frontend_interface.URTDataLoader"
    ) as Loader, patch(
        "backend_core.strategies.urt.frontend_interface.query_buy_signals_for_date",
        return_value=rows,
    ), patch(
        "backend_core.strategies.urt.frontend_interface.dates_ready_for_universe_backtest",
        return_value={"2026-09-28"},
    ), patch(
        "backend_core.strategies.urt.frontend_interface.get_trace_freshness",
        return_value={"stale": False, "need_recompute": False, "config_updated_at": None, "trace_computed_at": None},
    ), patch(
        "backend_core.strategies.urt.frontend_interface.URTStrategyEngine"
    ) as Eng, patch(
        "backend_core.strategies.urt.signal_detector.build_buy_logic",
        return_value={"filter_ok": True, "score_ok": True},
    ):
        cm = CM.return_value
        cm.get_config.return_value = CFG
        cm.merge_overrides.return_value = CFG
        Loader.resolve_effective_history_end_date.return_value = "2026-09-28"
        Loader.return_value = MagicMock()
        out = URTFrontendInterface.screen(
            db,
            scope="watchlist",
            config_id=1,
            stock_codes=["600519", "300001"],
            prefer_cache=True,
            trace_only=True,
            skip_screening_filters=True,
            market="CN",
        )
    assert out["success"] is True
    assert out["data_source"] == "urt_signal_trace"
    assert [r["code"] for r in out["data"]] == ["600519"]
    Eng.assert_not_called()


def test_cache_hits_sorted_by_score_desc():
    """全市场读预计算后按信号得分降序，limit 在过滤后截取。"""
    rows = [
        {"code": "000001", "name": "a", "buy_signal": True, "score": 71},
        {"code": "600519", "name": "b", "buy_signal": True, "score": 91},
        {"code": "000002", "name": "c", "buy_signal": True, "score": 80},
    ]
    db = MagicMock()
    with patch.object(URTFrontendInterface, "_resolve_config_id", return_value=1), patch(
        "backend_core.strategies.urt.frontend_interface.URTConfigManager"
    ) as CM, patch(
        "backend_core.strategies.urt.frontend_interface.URTDataLoader"
    ) as Loader, patch(
        "backend_core.strategies.urt.frontend_interface.query_buy_signals_for_date",
        return_value=rows,
    ), patch(
        "backend_core.strategies.urt.frontend_interface.dates_ready_for_universe_backtest",
        return_value=set(),
    ), patch(
        "backend_core.strategies.urt.frontend_interface.get_trace_freshness",
        return_value={"stale": False, "need_recompute": False, "config_updated_at": None, "trace_computed_at": None},
    ), patch(
        "backend_core.strategies.urt.signal_detector.build_buy_logic",
        return_value={"filter_ok": True, "score_ok": True},
    ):
        cm = CM.return_value
        cm.get_config.return_value = CFG
        cm.merge_overrides.return_value = CFG
        Loader.resolve_effective_history_end_date.return_value = "2026-09-28"
        Loader.return_value = MagicMock()
        out = URTFrontendInterface.screen(
            db, scope="all", config_id=1, prefer_cache=True, market="CN", limit=2
        )
    assert out["data_source"] == "urt_signal_trace"
    assert [r["code"] for r in out["data"]] == ["600519", "000002"]


if __name__ == "__main__":
    test_code_matches_urt_boards()
    test_screen_uses_cache_when_boards_set()
    test_empty_buy_signals_but_date_ready_uses_cache()
    test_full_market_no_precompute_failfast()
    test_full_market_no_precompute_allows_realtime()
    test_trace_only_blocks_full_market_realtime_even_when_env_allows()
    test_trace_only_watchlist_reads_cache_not_realtime()
    test_cache_hits_sorted_by_score_desc()
    print("test_urt_board_cache_filter.py: all passed")
