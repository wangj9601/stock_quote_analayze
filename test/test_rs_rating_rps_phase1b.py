"""Phase 1b：rs_delta_5/10 与 rps20_delta_5/10 计算及升序回填单测。"""

from __future__ import annotations

import os
import sys
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend_core.indicators.rs_rating.calculator import apply_rs_deltas  # noqa: E402
from backend_core.indicators.rs_rating.scheduled_precompute import (  # noqa: E402
    load_lagged_ratings,
    run_rs_rating_precompute,
)


def test_apply_rs_deltas_normal_and_missing():
    rows = [
        {"code": "000001", "rs_rating": 90, "rps_20": 95},
        {"code": "000002", "rs_rating": None, "rps_20": 88},  # 短历史新股
        {"code": "000003", "rs_rating": 70, "rps_20": 60},  # 10日前无数据
    ]
    lagged = {
        5: {
            "000001": (85, 80),
            "000002": (None, 70),
            "000003": (75, 65),
        },
        10: {
            "000001": (80, 75),
            "000002": (None, None),
        },
    }
    apply_rs_deltas(rows, lagged, publish_ratings=True, lags=(5, 10))

    assert rows[0]["rs_delta_5"] == 5
    assert rows[0]["rs_delta_10"] == 10
    assert rows[0]["rps20_delta_5"] == 15
    assert rows[0]["rps20_delta_10"] == 20

    assert rows[1]["rs_delta_5"] is None
    assert rows[1]["rs_delta_10"] is None
    assert rows[1]["rps20_delta_5"] == 18
    assert rows[1]["rps20_delta_10"] is None

    assert rows[2]["rs_delta_5"] == -5
    assert rows[2]["rps20_delta_5"] == -5
    assert rows[2]["rs_delta_10"] is None
    assert rows[2]["rps20_delta_10"] is None


def test_apply_rs_deltas_unpublished_clears_all():
    rows = [{"code": "000001", "rs_rating": None, "rps_20": None}]
    lagged = {5: {"000001": (80, 80)}, 10: {"000001": (70, 70)}}
    apply_rs_deltas(rows, lagged, publish_ratings=False, lags=(5, 10))
    assert rows[0]["rs_delta_5"] is None
    assert rows[0]["rs_delta_10"] is None
    assert rows[0]["rps20_delta_5"] is None
    assert rows[0]["rps20_delta_10"] is None


def test_load_lagged_ratings_insufficient_history():
    mock_db = MagicMock()
    # 仅有 6 个已发布交易日：lag=5 有数据，lag=10 应为空
    pub_dates = [(f"2026-12-1{i}",) for i in range(6, 0, -1)]
    ref_rows = [
        ("000001", "2026-12-12", 82, 91),
        ("000002", "2026-12-12", None, 77),
    ]

    res1 = MagicMock()
    res1.fetchall.return_value = pub_dates
    res2 = MagicMock()
    res2.fetchall.return_value = ref_rows
    mock_db.execute.side_effect = [res1, res2]

    lagged = load_lagged_ratings(mock_db, "2026-12-18", lags=(5, 10))
    assert 5 in lagged
    assert 10 not in lagged
    assert lagged[5]["000001"] == (82, 91)
    assert lagged[5]["000002"] == (None, 77)


def test_run_precompute_populates_deltas():
    candidates = [f"{i:06d}" for i in range(1, 11)]
    closes_map = {
        f"{i:06d}": [10.0 + t * (0.01 * i) for t in range(260)] for i in range(1, 11)
    }
    amount_map = {c: [1e8] * 25 for c in candidates}
    lagged = {
        5: {"000010": (90, 88), "000001": (5, 10)},
        10: {"000010": (80, 70)},
    }
    captured = {}

    def fake_upsert(db, rows, *, trade_date, market_type):
        captured["rows"] = rows
        return len(rows)

    mock_db = MagicMock()
    with (
        patch("backend_api.database.SessionLocal", return_value=mock_db),
        patch(
            "backend_core.indicators.rs_rating.scheduled_precompute.list_candidate_codes",
            return_value=candidates,
        ),
        patch(
            "backend_core.indicators.rs_rating.scheduled_precompute.build_qfq_close_and_amount_map",
            return_value=(closes_map, amount_map, {"qfq_codes": 10}),
        ),
        patch(
            "backend_core.indicators.rs_rating.scheduled_precompute.load_lagged_ratings",
            return_value=lagged,
        ),
        patch(
            "backend_core.indicators.rs_rating.scheduled_precompute.upsert_rs_ratings",
            side_effect=fake_upsert,
        ),
    ):
        res = run_rs_rating_precompute(trade_date="2026-12-28")

    assert res["ok"] is True
    by_code = {r["code"]: r for r in captured["rows"]}
    assert by_code["000010"]["rs_delta_5"] == 99 - 90
    assert by_code["000010"]["rs_delta_10"] == 99 - 80
    assert by_code["000010"]["rps20_delta_5"] == 99 - 88
    assert by_code["000010"]["rps20_delta_10"] == 99 - 70
    assert by_code["000001"]["rs_delta_5"] == 1 - 5
    assert by_code["000001"]["rs_delta_10"] is None
