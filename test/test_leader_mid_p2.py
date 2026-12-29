"""龙头中军 P2 优化单测：近 5 日主线核心只读回溯（含回调日不丢角色）与接口透传。"""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock, patch

from backend_core.analysis.board_signals import collect_leader_mid_strategy_hits
from backend_core.board_roles.service import fetch_boards_roles_recent_batch


class TestFetchBoardsRolesRecentBatch:
    def test_pullback_day_still_recovers_recent_leaders_and_mids(self):
        """最后一日全板收绿回调，近 5 日回溯仍应准确检出前几日主线龙头与中军。"""
        cons = [{"code": f"60000{i}", "name": f"标的{i}"} for i in range(1, 11)]
        window_dates = ["2026-12-24", "2026-12-25", "2026-12-28"]

        # 构造历史日线：前两日 600001 涨停龙头、600002 中军跟涨；第三日（最新日）全板回调收绿
        hist_rows = []
        for idx, d in enumerate(window_dates):
            dt = date.fromisoformat(d)
            for i in range(1, 11):
                code = f"60000{i}"
                if idx < 2:
                    chg = 9.95 if i == 1 else (6.5 if i == 2 else max(0.5, 5.0 - i * 0.4))
                else:
                    # 回调日全板收绿，按当日口径将无任何角色
                    chg = -2.0 - i * 0.1
                hist_rows.append((code, dt, f"标的{i}", 20.0, chg, 3e8 - i * 1e7))

        # 流通股本（100 亿股级别 × 20元 → 2000亿元，满足绝对市值门槛）
        shares_rows = [(f"60000{i}", 5e9 - i * 1e8) for i in range(1, 11)]

        db = MagicMock()
        call_n = {"n": 0}

        def _fake_execute(sql, params=None):
            call_n["n"] += 1
            res = MagicMock()
            if call_n["n"] == 1:
                res.fetchall.return_value = hist_rows
            else:
                res.fetchall.return_value = shares_rows
            return res

        db.execute.side_effect = _fake_execute

        meta = {
            "board_type": "industry",
            "board_code": "881121",
            "board_name": "半导体",
            "board_code_source": "tonghuashun",
            "board_code_source_label": "同花顺",
        }

        with (
            patch(
                "backend_core.board_roles.service.resolve_board_for_roles",
                return_value=meta,
            ),
            patch(
                "backend_core.board_roles.service._recent_hist_trade_dates",
                return_value=window_dates,
            ),
            patch(
                "backend_core.board_roles.service.list_boards_constituent_codes_batch",
                return_value={"881121": cons},
            ),
        ):
            out = fetch_boards_roles_recent_batch(
                db,
                board_type="industry",
                board_codes=["881121"],
                board_code_source="tonghuashun",
                lookback_days=5,
            )

        assert out["role_mode"] == "recent_5d"
        assert out["window_dates"] == window_dates
        assert out["trade_date"] == "2026-12-28"
        assert len(out["items"]) == 1

        board_item = out["items"][0]
        leaders = board_item["leaders"]
        mids = board_item["mids"]
        assert leaders and leaders[0]["code"] == "600001"
        assert leaders[0]["leader_days"] == 2
        assert leaders[0]["appear_days"] == 2
        assert leaders[0]["window_days"] == 3
        # 最新日涨跌幅为回调日的负值，但角色被成功回溯保留
        assert leaders[0]["change_percent"] < 0
        assert "近3日回溯" in leaders[0]["role_reason"]
        assert mids and any(m["code"] == "600002" for m in mids)


class TestCollectLeaderMidRecentMode:
    def test_recent_5d_mode_wired_through_collect_hits(self):
        db = MagicMock()
        mock_recent = {
            "trade_date": "2026-12-28",
            "window_dates": ["2026-12-22", "2026-12-23", "2026-12-24", "2026-12-25", "2026-12-28"],
            "role_mode": "recent_5d",
            "items": [
                {
                    "board_code": "881121",
                    "requested_board_code": "881121",
                    "board_name": "半导体",
                    "board_code_source": "tonghuashun",
                    "board_change_percent_est": -1.5,
                    "leaders": [
                        {
                            "code": "600001",
                            "name": "龙头甲",
                            "change_percent": -1.2,
                            "current_price": 19.5,
                            "board_role": "leader",
                            "board_role_label": "龙头",
                            "board_role_score": 93.0,
                            "role_reason": "近5日回溯：龙头3天",
                            "appear_days": 3,
                            "window_days": 5,
                            "leader_days": 3,
                            "mid_days": 0,
                            "last_role_date": "2026-12-25",
                        }
                    ],
                    "mids": [],
                }
            ],
            "missing_codes": [],
        }

        with (
            patch(
                "backend_core.board_roles.service.fetch_boards_roles_recent_batch",
                return_value=mock_recent,
            ) as mock_fn,
            patch(
                "backend_core.analysis.board_signals._run_gms",
                return_value=[{"code": "600001", "left_buy_signal": True, "buy_type": "左侧"}],
            ),
        ):
            res = collect_leader_mid_strategy_hits(
                db,
                board_kind="industry",
                board_code="881121",
                strategies=["gms"],
                include_levels=False,
                concurrent=False,
                role_mode="recent_5d",
            )

        assert mock_fn.call_count == 1
        assert res["board"]["role_mode"] == "recent_5d"
        assert len(res["board"]["window_dates"]) == 5
        assert len(res["items"]) == 1
        it = res["items"][0]
        assert it["appear_days"] == 3
        assert it["window_days"] == 5
        assert it["hits"]["gms"]["hit"] is True
