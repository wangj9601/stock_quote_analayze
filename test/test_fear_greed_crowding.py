# -*- coding: utf-8 -*-
"""恐惧贪婪指数 / 板块拥挤度：纯函数与周期汇总。"""

from backend_core.market_review.fear_greed import (
    _label,
    fgi_blurb,
    summarize_period_fgi,
)
from backend_core.market_review.sector_crowding import (
    crowding_blurb,
    summarize_period_crowding,
)


def test_fgi_label_buckets():
    assert _label(10) == "极度恐慌"
    assert _label(30) == "恐慌"
    assert _label(50) == "中性"
    assert _label(60) == "贪婪"
    assert _label(90) == "极度贪婪"
    assert _label(None) == "未知"


def test_summarize_period_fgi():
    rows = [
        {
            "trade_date": "2026-11-18",
            "rules_json": {
                "market_env": {"fgi": {"available": True, "score": 20, "label": "极度恐慌"}}
            },
        },
        {
            "trade_date": "2026-11-19",
            "rules_json": {
                "market_env": {"fgi": {"available": True, "score": 70, "label": "贪婪"}}
            },
        },
        {
            "trade_date": "2026-11-20",
            "rules_json": {"market_env": {}},
        },
    ]
    out = summarize_period_fgi(rows)
    assert out["available"] is True
    assert out["covered_days"] == 2
    assert out["avg_score"] == 45.0
    assert out["extreme_fear_days"] == 1
    assert out["greed_days"] == 1
    assert "日均" in fgi_blurb(out)


def test_summarize_period_crowding():
    rows = [
        {
            "trade_date": "2026-11-19",
            "mainline_json": {
                "sector": {
                    "crowding": {
                        "available": True,
                        "high_count": 2,
                        "rows": [
                            {
                                "board_code": "881121",
                                "board_name": "半导体",
                                "crowding": 85,
                                "high_crowding": True,
                            },
                            {
                                "board_code": "881166",
                                "board_name": "军工装备",
                                "crowding": 60,
                                "high_crowding": False,
                            },
                        ],
                    }
                }
            },
        },
        {
            "trade_date": "2026-11-20",
            "mainline_json": {
                "sector": {
                    "crowding": {
                        "available": True,
                        "high_count": 1,
                        "rows": [
                            {
                                "board_code": "881121",
                                "board_name": "半导体",
                                "crowding": 90,
                                "high_crowding": True,
                            }
                        ],
                    }
                }
            },
        },
    ]
    out = summarize_period_crowding(rows)
    assert out["available"] is True
    assert out["high_crowding_days"] == 2
    assert out["boards"][0]["board_code"] == "881121"
    assert out["boards"][0]["high_days"] == 2
    assert "高拥挤" in crowding_blurb(out)


def test_empty_period_notes():
    assert summarize_period_fgi([])["available"] is False
    assert summarize_period_crowding([])["available"] is False


def test_aggregate_daily_rows_includes_fgi_crowding():
    from datetime import date

    from backend_core.market_review.period import aggregate_daily_rows

    rows = [
        {
            "trade_date": "2026-11-19",
            "vol_trillion": 1.5,
            "height": 5,
            "cb_count": 10,
            "season": "春",
            "lo_value": 20,
            "hi_value": 80,
            "sp_value": 60,
            "lo_percentile": 30,
            "hi_percentile": 40,
            "sp_percentile": 50,
            "hard_gates": {"items": []},
            "rules_json": {
                "tape": {"label": "分歧"},
                "market_env": {
                    "indexes": [],
                    "fgi": {"available": True, "score": 40, "label": "恐慌"},
                    "breadth": {"up_ratio": 0.4, "up_count": 2000, "down_count": 3000},
                },
            },
            "mainline_json": {
                "rows": [],
                "sector": {
                    "crowding": {
                        "available": True,
                        "high_count": 1,
                        "rows": [
                            {
                                "board_code": "881121",
                                "board_name": "半导体",
                                "crowding": 82,
                                "high_crowding": True,
                            }
                        ],
                    }
                },
            },
        }
    ]
    snap = aggregate_daily_rows(
        rows,
        kind="week",
        start=date(2026, 11, 16),
        end=date(2026, 11, 22),
        period_key="2026-W47",
    )
    assert snap["fgi"]["available"] is True
    assert snap["fgi"]["avg_score"] == 40.0
    assert snap["crowding"]["available"] is True
    assert snap["crowding"]["boards"][0]["board_name"] == "半导体"
