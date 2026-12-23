# -*- coding: utf-8 -*-
"""复盘明日个股 / 预案验证：同一股票只保留一条。"""

from backend_core.market_review.picks import drop_zhab_overlapping_picks
from backend_core.market_review.plan_verify import (
    _extract_plan_items,
    unique_verify_items,
)


def _overlap_picks():
    return {
        "no_chase": [
            {
                "code": "002368",
                "name": "太极股份",
                "stance": "不追",
                "board_count": 3,
            }
        ],
        "track": [{"code": "600010", "name": "包钢股份", "stance": "观察"}],
        "sideline": [],
        "avoid": [],
        "zhab": {
            "setup": [
                {
                    "code": "002368",
                    "name": "太极股份",
                    "stance": "观察",
                    "box_low": 13.05,
                    "box_high": 14.32,
                    "signal_type": "setup",
                }
            ],
            "breakout": [],
        },
    }


def test_extract_plan_items_keeps_one_row_when_no_chase_overlaps_zhab_setup():
    items = _extract_plan_items(_overlap_picks())
    codes = [x["code"] for x in items]
    assert codes.count("002368") == 1
    kept = next(x for x in items if x["code"] == "002368")
    assert kept["bucket"] == "no_chase"
    assert kept["stance"] == "不追"
    assert "600010" in codes


def test_drop_zhab_overlapping_picks_removes_no_chase_code():
    picks = drop_zhab_overlapping_picks(_overlap_picks())
    setup_codes = [r["code"] for r in picks["zhab"]["setup"]]
    assert "002368" not in setup_codes
    assert picks["no_chase"][0]["code"] == "002368"


def test_unique_verify_items_keeps_no_chase_over_zhab_setup():
    rows = [
        {"plan_date": "2026-12-21", "bucket": "zhab_setup", "code": "002368", "name": "太极股份", "stance": "观察"},
        {"plan_date": "2026-12-21", "bucket": "no_chase", "code": "002368", "name": "太极股份", "stance": "不追"},
        {"plan_date": "2026-12-21", "bucket": "track", "code": "600010", "name": "包钢股份", "stance": "观察"},
    ]
    items = unique_verify_items(rows)
    codes = [x["code"] for x in items]
    assert codes.count("002368") == 1
    kept = next(x for x in items if x["code"] == "002368")
    assert kept["bucket"] == "no_chase"
    assert len(items) == 2


def test_markdown_lists_overlap_stock_once():
    from backend_core.market_review.render import _picks_markdown

    text = "\n".join(_picks_markdown(_overlap_picks()))
    assert text.count("太极股份") == 1
    assert "不追" in text
