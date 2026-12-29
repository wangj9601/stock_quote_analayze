"""批量板块龙头/中军接口与服务单测。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from backend_api.market_routes import (
    MAX_BOARD_ROLES_BATCH,
    BoardRolesBatchRequest,
    _handle_board_roles_batch,
)
from backend_core.board_roles.service import (
    extract_leader_mid_from_payload,
    fetch_board_roles_payload,
    fetch_boards_roles_batch,
)


def _sample_quotes():
    return {
        "600001": {
            "name_rt": "龙头甲",
            "current_price": 20.0,
            "change_percent": 9.95,
            "amount": 5e8,
            "circulating_market_value": 6e10,
            "total_market_value": 8e10,
        },
        "600002": {
            "name_rt": "中军乙",
            "current_price": 30.0,
            "change_percent": 6.2,
            "amount": 3e8,
            "circulating_market_value": 9e10,
            "total_market_value": 1e11,
        },
        "600003": {
            "name_rt": "普通丙",
            "current_price": 15.0,
            "change_percent": 3.0,
            "amount": 1e8,
            "circulating_market_value": 4e10,
            "total_market_value": 5e10,
        },
        "600004": {
            "name_rt": "普通丁",
            "current_price": 12.0,
            "change_percent": 1.2,
            "amount": 8e7,
            "circulating_market_value": 3e10,
            "total_market_value": 3.5e10,
        },
        "600005": {
            "name_rt": "普通戊",
            "current_price": 10.0,
            "change_percent": 0.5,
            "amount": 6e7,
            "circulating_market_value": 2e10,
            "total_market_value": 2.5e10,
        },
        "600006": {
            "name_rt": "普通己",
            "current_price": 8.0,
            "change_percent": 0.2,
            "amount": 5e7,
            "circulating_market_value": 1.5e10,
            "total_market_value": 2e10,
        },
        "600007": {
            "name_rt": "普通庚",
            "current_price": 9.0,
            "change_percent": -0.5,
            "amount": 4e7,
            "circulating_market_value": 1.2e10,
            "total_market_value": 1.5e10,
        },
        "600008": {
            "name_rt": "普通辛",
            "current_price": 11.0,
            "change_percent": -1.0,
            "amount": 3e7,
            "circulating_market_value": 1.0e10,
            "total_market_value": 1.2e10,
        },
    }


def _sample_cons():
    return [{"code": c, "name": v["name_rt"]} for c, v in _sample_quotes().items()]


class TestFetchBoardsRolesBatch:
    def test_batch_matches_single_and_handles_missing_and_empty(self):
        """验证：精确命中、代码/同名映射、解析失败进 missing_codes、空成分，且与单板逐字段一致。"""
        db = MagicMock()
        meta_map = {
            "881121": {
                "board_type": "industry",
                "board_code": "881121",
                "board_name": "半导体",
                "board_code_source": "tonghuashun",
                "board_code_source_label": "同花顺",
            },
            # 模拟东财码/旧码经 resolve_board_for_roles 映射为同花顺规范码
            "BK0481": {
                "board_type": "industry",
                "board_code": "881121",
                "board_name": "半导体",
                "board_code_source": "tonghuashun",
                "board_code_source_label": "同花顺",
            },
            # 空成分板
            "881999": {
                "board_type": "industry",
                "board_code": "881999",
                "board_name": "空板块",
                "board_code_source": "tonghuashun",
                "board_code_source_label": "同花顺",
            },
        }

        def _fake_resolve(_db, btype, bcode, board_code_source=None, board_name=None):
            return meta_map.get(bcode)

        quotes = _sample_quotes()
        cons_881121 = _sample_cons()

        with (
            patch(
                "backend_core.board_roles.service.resolve_board_for_roles",
                side_effect=_fake_resolve,
            ),
            patch(
                "backend_core.board_roles.service.list_boards_constituent_codes_batch",
                return_value={"881121": cons_881121, "881999": []},
            ) as mock_batch_cons,
            patch(
                "backend_core.board_roles.service.list_board_constituent_codes",
                return_value=cons_881121,
            ),
            patch(
                "backend_core.board_roles.service._latest_ashare_trade_date",
                return_value="2026-12-28",
            ) as mock_td,
            patch(
                "backend_core.board_roles.service._load_quotes_and_shares_maps",
                return_value=("2026-12-28", quotes, {}),
            ) as mock_quotes,
        ):
            batch_out = fetch_boards_roles_batch(
                db,
                board_type="industry",
                board_codes=["881121", "BK0481", "881999", "NO_SUCH_BOARD"],
                board_code_source="tonghuashun",
            )

            # 仅查 1 次最新交易日、1 次批量成分、1 次批量行情
            assert mock_td.call_count == 1
            assert mock_batch_cons.call_count == 1
            assert mock_quotes.call_count == 1

            assert batch_out["trade_date"] == "2026-12-28"
            assert batch_out["missing_codes"] == ["NO_SUCH_BOARD"]
            assert len(batch_out["items"]) == 3

            # 对比单板结果：逐字段完全一致
            single_payload = fetch_board_roles_payload(
                db,
                board_type="industry",
                board_code="881121",
                board_code_source="tonghuashun",
            )
            single_summary = extract_leader_mid_from_payload(single_payload)

            item_exact = batch_out["items"][0]
            item_mapped = batch_out["items"][1]
            item_empty = batch_out["items"][2]

            for key in (
                "board_code",
                "board_name",
                "board_code_source",
                "board_change_percent_est",
                "leaders",
                "mids",
            ):
                assert item_exact[key] == single_summary[key]
                assert item_mapped[key] == single_summary[key]

            assert item_mapped["requested_board_code"] == "BK0481"
            assert item_empty["board_code"] == "881999"
            assert item_empty["leaders"] == []
            assert item_empty["mids"] == []

    def test_batch_endpoint_validation(self):
        db = MagicMock()
        # 空列表 400
        res_empty = _handle_board_roles_batch(
            "industry", BoardRolesBatchRequest(board_codes=[]), db
        )
        assert res_empty.status_code == 400

        # 超限 400
        too_many = [f"88{i:04d}" for i in range(MAX_BOARD_ROLES_BATCH + 1)]
        res_over = _handle_board_roles_batch(
            "concept", BoardRolesBatchRequest(board_codes=too_many), db
        )
        assert res_over.status_code == 400
