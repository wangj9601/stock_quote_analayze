"""板块分析 P0-a 单测：角色 ID 合并、规范板码批量复用、RPE 不截断、板数与成分并集上限。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from backend_api.stock.board_analysis_routes import (
    BoardSignalsPostRequest,
    get_board_signals,
    post_board_signals,
)
from backend_core.analysis.board_signals import (
    BOARD_SIGNALS_MAX_BOARDS,
    _merge_role_tag_maps,
    _role_tag_map_from_extracted,
    collect_board_signals,
)


class TestRoleTagMergeFix:
    def test_single_board_leader_overrides_mid(self):
        extracted = {
            "leaders": [{"code": "600001"}],
            "mids": [{"code": "600001"}, {"code": "600002"}],
        }
        m = _role_tag_map_from_extracted(extracted)
        assert m["600001"] == [{"id": "board_leader", "label": "龙头"}]
        assert m["600002"] == [{"id": "board_mid", "label": "中军"}]

    def test_cross_board_leader_overrides_mid_and_compat_legacy_ids(self):
        m1 = {"600001": [{"id": "leader", "label": "龙头"}], "600002": [{"id": "mid", "label": "中军"}]}
        m2 = {"600001": [{"id": "board_mid", "label": "中军"}], "600002": [{"id": "board_leader", "label": "龙头"}]}
        m3 = {"600001": [{"id": "mid", "label": "中军"}], "600002": [{"id": "leader", "label": "龙头"}]}
        merged = _merge_role_tag_maps(m1, m2, m3)
        assert merged["600001"] == [{"id": "board_leader", "label": "龙头"}]
        assert merged["600002"] == [{"id": "board_leader", "label": "龙头"}]


class TestCollectBoardSignalsP0:
    def test_canonical_resolve_batch_and_rpe_no_500_truncation(self):
        db = MagicMock()
        meta_881121 = {
            "board_type": "concept",
            "board_code": "885001",
            "board_name": "大概念板",
            "board_code_source": "tonghuashun",
            "board_code_source_label": "同花顺",
        }
        # 600 只成分股，超过旧的 500 截断线
        cons_600 = [{"code": f"{600000 + i:06d}", "name": f"股{i}"} for i in range(600)]
        rpe_captured = {}

        def _fake_rpe(_db, **kwargs):
            rpe_captured.update(kwargs)
            return [{"code": "600000", "entry_signal": True, "signal_type": "catch_up"}]

        def _fake_resolve(_db, kind, bc, board_code_source=None, board_name=None):
            return meta_881121 if bc == "BK9001" else None

        with (
            patch(
                "backend_api.utils.industry_board_query.resolve_board_for_roles",
                side_effect=_fake_resolve,
            ),
            patch(
                "backend_api.utils.industry_board_query.list_boards_constituent_codes_batch",
                return_value={"885001": cons_600},
            ) as mock_cons_batch,
            patch(
                "backend_core.board_roles.service.fetch_boards_roles_batch",
                return_value={
                    "trade_date": "2026-12-28",
                    "items": [
                        {
                            "board_code": "885001",
                            "board_name": "大概念板",
                            "leaders": [{"code": "600000", "name": "股0"}],
                            "mids": [{"code": "600000", "name": "股0"}],
                        }
                    ],
                    "missing_codes": [],
                },
            ) as mock_roles_batch,
            patch(
                "backend_core.analysis.board_signals._run_rpe",
                side_effect=_fake_rpe,
            ),
            patch(
                "backend_core.analysis.board_signals.batch_load_ohlc_bars",
                return_value={},
            ),
        ):
            out = collect_board_signals(
                db,
                board_kind="concept",
                board_codes=["BK9001", "NO_SUCH"],
                strategies=["rpe"],
            )

        assert mock_cons_batch.call_count == 1
        assert mock_roles_batch.call_count == 1
        assert out["board"]["board_count"] == 1
        assert out["board"]["missing_codes"] == ["NO_SUCH"]
        assert len(out["board"]["roles_items"]) == 1
        # RPE 收到规范板码且不截断（min_max_results >= 5000）
        assert rpe_captured["board_codes"] == ["885001"]
        assert rpe_captured["min_max_results"] >= 5000
        # 龙头覆盖中军
        rpe_item = out["strategies"]["rpe"]["items"][0]
        assert rpe_item["role_tags"] == [{"id": "board_leader", "label": "龙头"}]

    def test_limits_boards_and_members_return_400(self):
        db = MagicMock()
        too_many_boards = [f"88{i:04d}" for i in range(BOARD_SIGNALS_MAX_BOARDS + 1)]
        r_post = post_board_signals(
            BoardSignalsPostRequest(board_kind="industry", board_codes=too_many_boards), db
        )
        assert r_post.status_code == 400

        r_get = get_board_signals(
            board_kind="industry",
            board_code=None,
            board_codes=",".join(too_many_boards),
            board_code_source="tonghuashun",
            board_name=None,
            strategies="gms",
            db=db,
            _user=None,
        )
        assert r_get.status_code == 400

        # 成分超 3000 硬上限
        cons_over = [{"code": f"{600000 + i:06d}", "name": f"股{i}"} for i in range(3005)]
        with (
            patch(
                "backend_api.utils.industry_board_query.resolve_board_for_roles",
                return_value={
                    "board_type": "concept",
                    "board_code": "885001",
                    "board_name": "超大板",
                    "board_code_source": "tonghuashun",
                    "board_code_source_label": "同花顺",
                },
            ),
            patch(
                "backend_api.utils.industry_board_query.list_boards_constituent_codes_batch",
                return_value={"885001": cons_over},
            ),
        ):
            r_mem = post_board_signals(
                BoardSignalsPostRequest(board_kind="concept", board_codes=["885001"]), db
            )
        assert r_mem.status_code == 400
