"""Phase 1a：多周期独立 RPS、技术因子与预计算零漂移单测。"""

from __future__ import annotations

import importlib.util
import os
import sys
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend_core.indicators.rs_rating.calculator import (  # noqa: E402
    compute_avg_amount,
    compute_bias,
    compute_drawdown,
    rank_rps_column,
)
from backend_core.indicators.rs_rating.scheduled_precompute import (  # noqa: E402
    run_rs_rating_precompute,
)


def test_compute_bias_and_drawdown():
    closes = [10.0] * 19 + [12.0]  # MA20 = (190 + 12)/20 = 10.1
    bias = compute_bias(closes, 20)
    assert bias is not None
    assert abs(bias - (12.0 / 10.1 - 1.0)) < 1e-9

    assert compute_bias([10.0] * 19, 20) is None

    dd = compute_drawdown([10.0, 20.0, 15.0], 250)
    assert dd is not None
    assert abs(dd - (-0.25)) < 1e-9


def test_compute_avg_amount_filters_suspended_days():
    # 停牌日为 0 或 None，不计入均值；有效天数 < 10 返回 None
    short_amts = [1e8, 0.0, None] * 3  # 仅 3 个有效日
    assert compute_avg_amount(short_amts, window=20, min_valid_days=10) is None

    valid_amts = [0.0, None] + [2e8] * 10 + [4e8] * 10
    avg = compute_avg_amount(valid_amts, window=20, min_valid_days=10)
    assert avg is not None
    assert abs(avg - 3e8) < 1e-3


def test_rank_rps_column_independent_and_unpublished():
    rows = [
        {"code": "a", "roc_20": 0.10},
        {"code": "b", "roc_20": 0.30},
        {"code": "c", "roc_20": None},
    ]
    rank_rps_column(rows, roc_key="roc_20", rps_key="rps_20", publish_ratings=True)
    assert rows[0]["rps_20"] == 1
    assert rows[1]["rps_20"] == 99
    assert rows[2]["rps_20"] is None

    rank_rps_column(rows, roc_key="roc_20", rps_key="rps_20", publish_ratings=False)
    assert all(r["rps_20"] is None for r in rows)


def test_run_precompute_rps_universes_and_zero_drift():
    # 构造 12 只股票：
    # - 10 只 >= 253 根（满足综合 RS 宇宙，覆盖率 10/12=83.3%？不行，我们要 11 只 >=253，1 只 80 根 -> 11/12=91.7% >= 90%）
    # 调整为：10 只 >=253 根 + 1 只 80 根（60~120 间）+ 0 只，不对：10/11 = 90.9% >= 90%!
    # 再加 1 只 40 根（<60）会拉低覆盖率到 10/12=83.3%，正好可以用来测两个场景！
    candidates = [f"{i:06d}" for i in range(1, 12)]  # 11 只
    closes_map = {}
    amount_map = {}
    for i in range(1, 11):
        code = f"{i:06d}"
        # 260 根单调递增，不同斜率
        closes_map[code] = [10.0 + t * (0.01 * i) for t in range(260)]
        amount_map[code] = [1e8 * i] * 25
    # 第 11 只：80 根（>=60 且 <121），涨幅极高
    closes_map["000011"] = [10.0 + t * 0.5 for t in range(80)]
    amount_map["000011"] = [5e8] * 20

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
            return_value=(closes_map, amount_map, {"qfq_codes": 11}),
        ),
        patch(
            "backend_core.indicators.rs_rating.scheduled_precompute.upsert_rs_ratings",
            side_effect=fake_upsert,
        ),
    ):
        res = run_rs_rating_precompute(trade_date="2026-12-28")

    assert res["ok"] is True
    assert res["publish_ratings"] is True
    assert res["universe_size"] == 10  # 综合宇宙仍为 10，未受 80 根股票影响
    assert res["rps20_universe_size"] == 11
    assert res["rps120_universe_size"] == 10

    by_code = {r["code"]: r for r in captured["rows"]}
    assert "000011" in by_code
    short_row = by_code["000011"]
    assert short_row["rs_rating"] is None
    assert short_row["rs_raw"] is None
    assert short_row["rps_20"] == 99  # 短期涨幅最大
    assert short_row["rps_50"] == 99
    assert short_row["rps_120"] is None
    assert abs(short_row["avg_amount_20"] - 5e8) < 1e-3

    # 综合 RS 在 10 只老股内排名 1..99
    assert by_code["000010"]["rs_rating"] == 99
    assert by_code["000001"]["rs_rating"] == 1


def test_run_precompute_skips_under_60_bars_and_respects_coverage_gate():
    # 10 只 >=253 根 + 2 只 40 根（<60 根） -> 覆盖率 10/12 = 83.3% < 90%
    candidates = [f"{i:06d}" for i in range(1, 13)]
    closes_map = {
        f"{i:06d}": [10.0 + t * 0.01 for t in range(260)] for i in range(1, 11)
    }
    closes_map["000011"] = [10.0 + t * 0.5 for t in range(40)]
    closes_map["000012"] = [10.0 + t * 0.5 for t in range(40)]
    amount_map = {c: [1e8] * 20 for c in candidates}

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
            return_value=(closes_map, amount_map, {"qfq_codes": 12}),
        ),
        patch(
            "backend_core.indicators.rs_rating.scheduled_precompute.upsert_rs_ratings",
            side_effect=fake_upsert,
        ),
    ):
        res = run_rs_rating_precompute(trade_date="2026-12-28")

    assert res["ok"] is True
    assert res["publish_ratings"] is False
    codes_saved = {r["code"] for r in captured["rows"]}
    # <60 根的次新股不落库
    assert "000011" not in codes_saved
    assert "000012" not in codes_saved
    # 覆盖率不足日，综合 RS 与 RPS 均不发布
    for r in captured["rows"]:
        assert r["rs_rating"] is None
        assert r["rps_20"] is None
        assert r["rps_50"] is None
        assert r["rps_120"] is None


def test_alembic_0029_revision_metadata():
    path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "alembic",
        "versions",
        "20261230_1300_0029_rs_ratings_cn_rps_columns.py",
    )
    spec = importlib.util.spec_from_file_location("rev0029", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.revision == "0029_rs_ratings_cn_rps_columns"
    assert mod.down_revision == "0028_earnings_forecast_table"
    assert callable(mod.upgrade)
    assert callable(mod.downgrade)
