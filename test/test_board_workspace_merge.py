# -*- coding: utf-8 -*-
"""板块分析 × 龙头中军合并优化（P0 + P1）回归测试。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from backend_api.permission_registry_data import PERMISSION_REGISTRY
from backend_core.analysis.board_signals import collect_leader_mid_strategy_hits


def test_leader_mid_observe_permission_registered_in_backend():
    codes = {item["code"] for item in PERMISSION_REGISTRY}
    assert "channel.analyze.tab.leader_mid.btn.observe" in codes
    assert "channel.analyze.tab.leader_mid.btn.run" in codes
    assert "channel.analyze.tab.leader_mid.btn.gms_watchlist" in codes
    assert "channel.analyze.tab.board" in codes
    assert "channel.analyze.tab.leader_mid" in codes


def test_collect_leader_mid_includes_gates_by_code():
    fake_db = MagicMock()
    fake_batch = {
        "trade_date": "2026-12-30",
        "items": [
            {
                "board_code": "881155",
                "board_name": "半导体",
                "board_change_percent_est": 2.3,
                "leaders": [
                    {
                        "code": "688981",
                        "name": "中芯国际",
                        "change_percent": 5.2,
                        "current_price": 88.5,
                        "board_role": "leader",
                        "board_role_label": "龙头",
                        "board_role_score": 92.0,
                        "role_reason": "领涨",
                    }
                ],
                "mids": [],
            }
        ],
        "missing_codes": [],
    }
    fake_gates = {
        "881155": {
            "board_code": "881155",
            "board_kind": "industry",
            "board_code_source": "tonghuashun",
            "trade_date": "2026-12-30",
            "board_name": "半导体",
            "trade_observe_flag": True,
            "short_state": "可配",
            "midlong_state": "可配",
            "conflict_action": "full",
            "shadow_hard_filter_hint": "would_full",
        }
    }

    with patch("backend_core.board_roles.service.fetch_boards_roles_batch", return_value=fake_batch), \
         patch("backend_core.analysis.board_signals._load_board_gates_by_code", return_value=fake_gates) as mock_gates, \
         patch("backend_core.analysis.board_signals._run_gms", return_value=[]), \
         patch("backend_core.analysis.board_signals._levels_for_codes", return_value={}):
        out = collect_leader_mid_strategy_hits(
            fake_db,
            board_kind="industry",
            board_codes=["881155"],
            board_code_source="tonghuashun",
            strategies=["gms"],
            include_levels=False,
            concurrent=False,
        )

    assert out["board"]["gates_by_code"]["881155"]["short_state"] == "可配"
    mock_gates.assert_called_once()
    kwargs = mock_gates.call_args.kwargs
    assert kwargs["board_kind"] == "industry"
    assert kwargs["board_code_source"] == "tonghuashun"
    assert kwargs["board_codes"] == ["881155"]


def test_collect_leader_mid_gates_empty_table_degrades_safely():
    fake_db = MagicMock()
    fake_batch = {
        "trade_date": "2026-12-30",
        "items": [
            {
                "board_code": "885999",
                "board_name": "算力概念",
                "board_change_percent_est": 1.1,
                "leaders": [],
                "mids": [],
            }
        ],
        "missing_codes": [],
    }
    with patch("backend_core.board_roles.service.fetch_boards_roles_batch", return_value=fake_batch), \
         patch("backend_core.analysis.board_signals._load_board_gates_by_code", return_value={}):
        out = collect_leader_mid_strategy_hits(
            fake_db,
            board_kind="concept",
            board_codes=["885999"],
            board_code_source="tonghuashun",
            strategies=["gms"],
            include_levels=False,
            concurrent=False,
        )

    assert out["board"]["gates_by_code"] == {}
    assert out["items"] == []
