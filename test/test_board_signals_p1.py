"""板块分析 P1 单测：入场闸门精准查询/降级、个股箱体兜底空间%、并发开关默认关闭。"""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock, patch

from backend_core.analysis.board_signals import (
    _board_analysis_concurrency_config,
    _compute_nearest_level_metrics,
    _enrich_items,
    _load_board_gates_by_code,
)


class TestBoxFallbackLevelMetrics:
    def test_box_used_as_third_fallback_only_when_passed(self):
        # 未传 box_* 时（龙头中军口径）保持 共振 → KDE
        out_no_box = _compute_nearest_level_metrics(20.0, None, None, {})
        assert out_no_box["nearest_support_val"] is None
        assert out_no_box["nearest_support_src"] is None

        # 传入个股箱体（板块分析口径）时走 共振 → KDE → 箱体
        out_box = _compute_nearest_level_metrics(
            20.0, None, None, {}, box_support=19.0, box_resistance=21.5
        )
        assert out_box["nearest_support_val"] == 19.0
        assert out_box["nearest_support_src"] == "箱体"
        assert out_box["nearest_support_dist_pct"] == -5.0
        assert out_box["nearest_resistance_val"] == 21.5
        assert out_box["nearest_resistance_src"] == "箱体"
        assert out_box["nearest_resistance_dist_pct"] == 7.5

        # 有 KDE 时优先 KDE 而非箱体
        out_kde = _compute_nearest_level_metrics(
            20.0, 19.4, 20.6, {}, box_support=18.0, box_resistance=22.0
        )
        assert out_kde["nearest_support_src"] == "KDE"
        assert out_kde["nearest_resistance_src"] == "KDE"

    def test_enrich_items_attaches_price_for_distance_and_box_metrics(self):
        rows = [
            {
                "code": "600001",
                "name": "测试股",
                "entry_signal": True,
                "box_support": 18.5,
                "box_resistance": 21.0,
            }
        ]
        enriched = _enrich_items(
            "sbbr",
            rows,
            names={"600001": "测试股"},
            ref_by_code={},
            last_close_by_code={"600001": 20.0},
        )
        assert len(enriched) == 1
        it = enriched[0]
        assert it["price_for_distance"] == 20.0
        assert it["price_source"] == "daily_close"
        assert it["nearest_support_val"] == 18.5
        assert it["nearest_support_src"] == "箱体"
        assert it["nearest_support_dist_pct"] == -7.5
        assert it["nearest_resistance_val"] == 21.0
        assert it["nearest_resistance_src"] == "箱体"
        assert it["nearest_resistance_dist_pct"] == 5.0


class TestBoardGatesBatchLoader:
    def test_returns_empty_on_empty_table_or_error(self):
        db_empty = MagicMock()
        db_empty.execute.return_value.fetchall.return_value = []
        assert (
            _load_board_gates_by_code(
                db_empty,
                board_kind="industry",
                board_code_source="tonghuashun",
                board_codes=["881121"],
            )
            == {}
        )

        db_err = MagicMock()
        db_err.execute.side_effect = RuntimeError("table missing")
        assert (
            _load_board_gates_by_code(
                db_err,
                board_kind="concept",
                board_code_source="tonghuashun",
                board_codes=["885001"],
            )
            == {}
        )
        assert db_err.rollback.call_count == 1

    def test_concept_clears_midlong_state_and_keeps_short(self):
        db = MagicMock()
        db.execute.return_value.fetchall.return_value = [
            (
                "885001",
                date(2026, 12, 28),
                "半导体概念",
                False,
                "可配",
                "回避",  # 概念板中长线须置空
                "neutral",
                "would_full",
            )
        ]
        out = _load_board_gates_by_code(
            db,
            board_kind="concept",
            board_code_source="tonghuashun",
            board_codes=["885001"],
        )
        assert "885001" in out
        assert out["885001"]["short_state"] == "可配"
        assert out["885001"]["midlong_state"] is None
        assert out["885001"]["trade_date"] == "2026-12-28"


class TestBoardAnalysisConcurrencyDefaultOff:
    def test_default_disabled(self):
        with patch.dict("os.environ", {}, clear=False):
            enabled, workers = _board_analysis_concurrency_config()
            assert enabled is False
            assert 1 <= workers <= 3

        with patch.dict(
            "os.environ",
            {"BOARD_ANALYSIS_CONCURRENCY_ENABLED": "1", "BOARD_ANALYSIS_MAX_WORKERS": "9"},
            clear=False,
        ):
            enabled, workers = _board_analysis_concurrency_config()
            assert enabled is True
            assert workers == 3
