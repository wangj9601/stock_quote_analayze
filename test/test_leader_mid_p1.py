"""龙头中军 P1 优化单测：RPE 防截断、空间%口径、POST 接口、并发隔离与观察权限。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from backend_api.stock.board_analysis_routes import (
    LeaderMidLevelsPostRequest,
    LeaderMidSignalsPostRequest,
    _require_board_observe_perm,
    post_leader_mid_levels,
    post_leader_mid_signals,
)
from backend_core.analysis.board_signals import (
    _compute_nearest_level_metrics,
    _run_rpe,
    collect_leader_mid_strategy_hits,
)


class TestComputeNearestLevelMetrics:
    def test_confluence_preferred_over_kde(self):
        ref = {
            "nearest_confluence_support": 18.0,
            "nearest_confluence_resistance": 22.0,
        }
        out = _compute_nearest_level_metrics(20.0, 17.5, 23.0, ref)
        assert out["nearest_support_val"] == 18.0
        assert out["nearest_support_src"] == "共振"
        assert out["nearest_support_dist_pct"] == -10.0
        assert out["nearest_resistance_val"] == 22.0
        assert out["nearest_resistance_src"] == "共振"
        assert out["nearest_resistance_dist_pct"] == 10.0

    def test_fallback_to_kde_and_missing_price(self):
        out = _compute_nearest_level_metrics(20.0, 19.4, 20.5, {})
        assert out["nearest_support_val"] == 19.4
        assert out["nearest_support_src"] == "KDE"
        assert out["nearest_support_dist_pct"] == -3.0
        assert out["nearest_resistance_val"] == 20.5
        assert out["nearest_resistance_src"] == "KDE"
        assert out["nearest_resistance_dist_pct"] == 2.5

        out_no_price = _compute_nearest_level_metrics(None, 19.4, 20.5, {})
        assert out_no_price["nearest_support_val"] == 19.4
        assert out_no_price["nearest_support_dist_pct"] is None
        assert out_no_price["nearest_resistance_dist_pct"] is None


class TestRunRpeNoTruncation:
    def test_passes_target_codes_and_high_max_results(self):
        captured = {}

        def _fake_get_selection_results(**kwargs):
            captured.update(kwargs)
            return {"data": [{"code": "600001", "entry_signal": True}]}

        db = MagicMock()
        with patch(
            "backend_core.strategies.rpe.frontend_interface.RPEFrontendInterface.get_selection_results",
            side_effect=_fake_get_selection_results,
        ):
            rows = _run_rpe(
                db,
                board_codes=["885001"],
                board_kind="concept",
                target_codes=["600001", "600002"],
            )

        assert captured["codes"] == ["600001", "600002"]
        assert captured["board_codes"] == ["885001"]
        assert captured["board_kind"] == "concept"
        assert captured["max_results"] >= 5000
        assert len(rows) == 1


class TestCollectLeaderMidP1:
    def _mock_roles_batch(self):
        return {
            "trade_date": "2026-12-28",
            "items": [
                {
                    "board_code": "881121",
                    "board_name": "半导体",
                    "board_change_percent_est": 2.5,
                    "leaders": [
                        {
                            "code": "600001",
                            "name": "龙头甲",
                            "change_percent": 9.9,
                            "current_price": 20.0,
                            "board_role": "leader",
                            "board_role_label": "龙头",
                            "board_role_score": 92.0,
                            "role_reason": "涨停领涨",
                        }
                    ],
                    "mids": [],
                }
            ],
            "missing_codes": [],
        }

    def test_include_levels_false_uses_realtime_price_fallback(self):
        db = MagicMock()
        with (
            patch(
                "backend_core.analysis.board_signals._list_boards_for_kind",
                return_value=[{"board_code": "881121", "board_name": "半导体"}],
            ),
            patch(
                "backend_core.board_roles.service.fetch_boards_roles_batch",
                return_value=self._mock_roles_batch(),
            ),
            patch(
                "backend_core.analysis.board_signals._run_gms",
                return_value=[{"code": "600001", "left_buy_signal": True, "buy_type": "左侧"}],
            ),
            patch(
                "backend_core.analysis.board_signals._levels_for_codes"
            ) as mock_levels,
        ):
            out = collect_leader_mid_strategy_hits(
                db,
                board_kind="industry",
                board_codes=["881121", "881122"],
                strategies=["gms"],
                include_levels=False,
                concurrent=False,
            )

        assert mock_levels.call_count == 0
        assert len(out["items"]) == 1
        item = out["items"][0]
        assert item["price_for_distance"] == 20.0
        assert item["price_source"] == "realtime_price"
        assert item["hits"]["gms"]["hit"] is True
        assert out["board"]["board_change_percent_est_map"] == {"881121": 2.5}

    def test_concurrent_isolates_strategy_error(self):
        db = MagicMock()
        fake_session = MagicMock()
        with (
            patch(
                "backend_core.analysis.board_signals._list_boards_for_kind",
                return_value=[{"board_code": "881121", "board_name": "半导体"}],
            ),
            patch(
                "backend_core.board_roles.service.fetch_boards_roles_batch",
                return_value=self._mock_roles_batch(),
            ),
            patch(
                "backend_api.database.SessionLocal",
                return_value=fake_session,
            ),
            patch(
                "backend_core.analysis.board_signals._run_gms",
                return_value=[{"code": "600001", "right_buy_signal": True, "buy_type": "右侧"}],
            ),
            patch(
                "backend_core.analysis.board_signals._run_urt",
                side_effect=RuntimeError("urt boom"),
            ),
        ):
            out = collect_leader_mid_strategy_hits(
                db,
                board_kind="industry",
                board_codes=["881121", "881122"],
                strategies=["gms", "urt"],
                include_levels=False,
                concurrent=True,
            )

        assert "urt" in out["errors"]
        assert "urt boom" in out["errors"]["urt"]
        assert out["items"][0]["hits"]["gms"]["hit"] is True
        assert out["items"][0]["hits"]["urt"]["hit"] is False
        assert fake_session.close.call_count == 2


class TestPostEndpointsAndPerms:
    def test_post_signals_validation(self):
        db = MagicMock()
        r_bad_kind = post_leader_mid_signals(
            LeaderMidSignalsPostRequest(board_kind="bad", board_codes=["881121"]), db
        )
        assert r_bad_kind.status_code == 400

        r_empty = post_leader_mid_signals(
            LeaderMidSignalsPostRequest(board_kind="industry", board_codes=[]), db
        )
        assert r_empty.status_code == 400

        r_over = post_leader_mid_signals(
            LeaderMidSignalsPostRequest(
                board_kind="concept",
                board_codes=[f"88{i:04d}" for i in range(201)],
            ),
            db,
        )
        assert r_over.status_code == 400

    def test_post_levels_validation_and_shape(self):
        db = MagicMock()
        assert post_leader_mid_levels(LeaderMidLevelsPostRequest(codes=[]), db).status_code == 400
        assert (
            post_leader_mid_levels(
                LeaderMidLevelsPostRequest(codes=[f"{i:06d}" for i in range(501)]), db
            ).status_code
            == 400
        )

        with patch(
            "backend_core.analysis.board_signals._levels_for_codes",
            return_value={
                "600001": {
                    "last_close": 20.0,
                    "kde_support": 19.0,
                    "kde_resistance": 21.0,
                    "kde_ok": True,
                    "reference_levels": {},
                }
            },
        ):
            res = post_leader_mid_levels(
                LeaderMidLevelsPostRequest(codes=["600001"], asof="2026-12-28"), db
            )
        assert res["success"] is True
        it = res["data"]["items"]["600001"]
        assert it["price_for_distance"] == 20.0
        assert it["nearest_support_dist_pct"] == -5.0

    def test_observe_perm_accepts_leader_mid_perm(self):
        db = MagicMock()
        user = MagicMock()
        with patch(
            "backend_api.permissions.get_effective_permission_codes",
            return_value=["channel.analyze.tab.leader_mid.btn.observe"],
        ):
            _require_board_observe_perm(db, user)

        with patch(
            "backend_api.permissions.get_effective_permission_codes",
            return_value=["channel.analyze.tab.leader_mid.btn.run"],
        ):
            with pytest.raises(HTTPException) as ei:
                _require_board_observe_perm(db, user)
            assert ei.value.status_code == 403
