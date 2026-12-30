# -*- coding: utf-8 -*-
"""Phase 2：list_rs_ratings_page 排序白名单、策略预设、行业/概念共振与 HK 隔离单测。"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

project_root = Path(__file__).resolve().parents[1]
for p in (str(project_root), str(project_root / "backend_api"), str(project_root / "backend_core")):
    if p not in sys.path:
        sys.path.insert(0, p)

from backend_core.indicators.rs_rating.service import list_rs_ratings_page  # noqa: E402


def _make_cn_mock_db(seen_sqls, seen_params):
    db = MagicMock()

    def _execute(sql, params=None):
        sql_s = str(sql)
        seen_sqls.append(sql_s)
        if params is not None:
            seen_params.append(dict(params))
        m = MagicMock()
        if "MAX(date)" in sql_s:
            m.fetchone.return_value = ("2026-12-28",)
            return m
        if "COUNT(1)" in sql_s and "GROUP BY" not in sql_s:
            m.scalar.return_value = 2
            return m
        if "sector_name" in sql_s:
            m.mappings.return_value.all.return_value = [
                {"sector_name": "半导体", "sector_cnt": 2},
            ]
            return m
        if "concept_board_constituents" in sql_s and "board_totals" in sql_s:
            m.mappings.return_value.all.return_value = [
                {"board_code": "BK0001", "board_name": "融资融券", "hit_count": 2, "total_count": 400},
                {"board_code": "BK0002", "board_name": "人形机器人", "hit_count": 2, "total_count": 50},
            ]
            return m
        m.mappings.return_value.all.return_value = [
            {
                "code": "300001",
                "name": "特锐德",
                "industry": "电网设备",
                "date": "2026-12-28",
                "rs_rating": 92,
                "rs_raw": 1.15,
                "roc_63": 0.25,
                "roc_126": 0.40,
                "roc_189": 0.55,
                "roc_252": 0.70,
                "rps_20": 95,
                "rps_50": 90,
                "rps_120": 88,
                "rs_delta_5": 3,
                "rs_delta_10": 6,
                "rps20_delta_5": 5,
                "rps20_delta_10": 12,
                "avg_amount_20": 520000000.0,
                "bias_20": 0.032,
                "drawdown_250": -0.041,
                "universe_size": 5200,
                "coverage_ratio": 0.96,
            }
        ]
        return m

    db.execute.side_effect = _execute
    return db


def test_cn_filters_sort_whitelist_and_summaries():
    seen_sqls = []
    seen_params = []
    db = _make_cn_mock_db(seen_sqls, seen_params)

    with patch(
        "backend_api.utils.cn_listed_board_filter.normalize_multi_board_segments",
        return_value=[],
    ):
        out = list_rs_ratings_page(
            db,
            market="CN",
            sort_by="rps_20; DROP TABLE rs_ratings--",  # 非法注入应回落到默认
            sort_dir="asc",
            preset="startup",
            min_amount=300000000.0,
            max_bias_20=0.15,
            industry="半导体",
            concept_code="BK0002",
            include_short_history=False,
        )

    assert out["success"] is True
    assert out["total"] == 2
    row = out["data"][0]
    assert row["industry"] == "电网设备"
    assert row["rps_20"] == 95
    assert row["rps20_delta_10"] == 12
    assert row["avg_amount_20_yi"] == 5.2

    # 行业聚合与概念共振（应已过滤“融资融券”）
    assert out["sector_summary"] == [{"name": "半导体", "count": 2, "ratio": 1.0}]
    assert len(out["concept_summary"]) == 1
    assert out["concept_summary"][0]["board_code"] == "BK0002"
    assert out["concept_summary"][0]["board_name"] == "人形机器人"
    assert out["concept_summary"][0]["hit_ratio"] == 0.04

    joined_sql = "\n".join(seen_sqls)
    assert "DROP TABLE" not in joined_sql
    assert "r.rps_20 >= 85 AND r.rps_50 >= 75 AND r.rps20_delta_10 >= 10" in joined_sql
    assert "r.avg_amount_20 >= :min_amount" in joined_sql
    assert "r.bias_20 <= :max_bias_20" in joined_sql
    assert "r.rs_rating IS NOT NULL" in joined_sql
    assert "cbc.board_code = :concept_code" in joined_sql


def test_cn_valid_sort_and_short_history_toggle():
    seen_sqls = []
    seen_params = []
    db = _make_cn_mock_db(seen_sqls, seen_params)

    with patch(
        "backend_api.utils.cn_listed_board_filter.normalize_multi_board_segments",
        return_value=[],
    ):
        list_rs_ratings_page(
            db,
            market="CN",
            sort_by="rps_20",
            sort_dir="desc",
            include_short_history=True,
        )

    main_query = [s for s in seen_sqls if "ORDER BY" in s and "sector_name" not in s and "board_totals" not in s][0]
    assert "ORDER BY r.rps_20 DESC NULLS LAST" in main_query
    assert "r.rs_rating IS NOT NULL" not in main_query


def test_hk_ignores_cn_only_params():
    db = MagicMock()
    seen = []

    def _execute(sql, params=None):
        sql_s = str(sql)
        seen.append(sql_s)
        m = MagicMock()
        if "MAX(date)" in sql_s:
            m.fetchone.return_value = ("2026-10-14",)
            return m
        if "COUNT(1)" in sql_s:
            m.scalar.return_value = 0
            return m
        m.mappings.return_value.all.return_value = []
        return m

    db.execute.side_effect = _execute
    out = list_rs_ratings_page(
        db,
        market="HK",
        sort_by="rps_20",
        preset="startup",
        min_amount=300000000.0,
        max_bias_20=0.15,
        industry="半导体",
        concept_code="BK0002",
        include_short_history=True,
    )
    assert out["market"] == "HK"
    assert out["sector_summary"] == []
    assert out["concept_summary"] == []
    joined = "\n".join(seen)
    assert "rps_20" not in joined
    assert "concept_board_constituents" not in joined
