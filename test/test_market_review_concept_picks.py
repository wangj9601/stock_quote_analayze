# -*- coding: utf-8 -*-
"""日/周复盘：概念焦点进入个股推荐宇宙。"""

from backend_core.market_review.picks import (
    CONCEPT_SCORE_BONUS,
    assemble_picks,
    collect_daily_concept_focus,
)
from backend_core.market_review.period import _period_startup_concept_boards
from backend_core.market_review.period_picks import assemble_period_picks


def test_collect_daily_concept_focus_merges_mainline_and_startup():
    focus = collect_daily_concept_focus(
        [
            {"board_code": "C1", "board_name": "人工智能", "today_hit": True, "hit_count": 5},
            {"board_code": "C2", "board_name": "IT服务概念", "today_hit": True, "hit_count": 3},
            {"board_code": "C3", "board_name": "未上榜", "today_hit": False, "hit_count": 9},
        ],
        {
            "rows": [
                {"board_kind": "concept", "board_code": "C9", "board_name": "固态电池", "stance": "启动"},
                {"board_kind": "industry", "board_code": "I1", "board_name": "电池", "stance": "启动"},
                {"board_kind": "concept", "board_code": "C8", "board_name": "虚火板", "stance": "不确认"},
            ]
        },
        ["IT服务"],
        max_boards=8,
    )
    codes = [x["board_code"] for x in focus]
    assert codes[0] == "C2"  # 名称贴合行业优先
    assert "C1" in codes
    assert "C9" in codes
    assert "I1" not in codes
    assert "C8" not in codes
    assert "C3" not in codes


def test_assemble_picks_unions_concept_and_boosts_score():
    picks = assemble_picks(
        constituents={"000001"},
        quotes={
            "000001": {"name": "平安银行", "change_percent": 1.2},
            "600519": {"name": "贵州茅台", "change_percent": 0.8},
        },
        zt_rows=[],
        strategy_by_code={
            "000001": {"name": "平安银行", "strategies": ["gms"], "best_score": 50},
            "600519": {"name": "贵州茅台", "strategies": ["urt"], "best_score": 50},
        },
        roles={},
        season="夏",
        gates_passed=3,
        gates_total=5,
        tape_label="平量",
        tape_volume="flat",
        main={"board_code": "I1", "board_name": "银行"},
        sideline_rep=None,
        prev_zt_codes=set(),
        concept_codes={"600519"},
        brief_stance={},
        industry_name="银行",
        concept_by_code={"600519": "白酒概念"},
        startup_concept_codes={"600519"},
        concept_focus_note="概念焦点：白酒概念。",
    )
    assert picks["mode"] == "plan"
    assert "概念焦点" in (picks.get("note") or "")
    by_code = {r["code"]: r for r in picks["track"]}
    assert "600519" in by_code  # 概念成分并入宇宙
    assert by_code["600519"]["concept"] == "白酒概念"
    assert by_code["600519"]["score"] >= CONCEPT_SCORE_BONUS


def test_period_startup_concept_boards_and_score_bonus():
    boards = _period_startup_concept_boards(
        {
            "startup": {
                "concept": {
                    "persistent": [
                        {"board_code": "C1", "board_name": "人工智能", "startup_days": 3, "watch_days": 0, "persistent": True}
                    ],
                    "rows": [
                        {"board_code": "C2", "board_name": "弱概念", "startup_days": 0, "watch_days": 1, "persistent": False}
                    ],
                }
            }
        }
    )
    assert [b["board_code"] for b in boards] == ["C1"]

    picks = assemble_period_picks(
        kind="week",
        constituents={
            "000001": {
                "name": "平安银行",
                "industry": "银行",
                "overlap_days": 2,
                "concept": "人工智能",
                "startup_concept": True,
            }
        },
        stats={
            "000001": {
                "name": "平安银行",
                "period_pct": 4.0,
                "last_close": 12.0,
                "mid": 11.0,
                "last_change": 1.0,
            }
        },
        zt_rows=[],
        roles={},
        daily_track_counts={"000001": 1},
        season="夏",
        gates_passed=3,
        gates_total=5,
        tape_label="平量",
        tape_volume="flat",
        has_main=True,
        sideline_rows=[],
        faded=[],
        last_avoid=[],
    )
    assert picks["mode"] == "plan"
    assert picks["track"][0]["concept"] == "人工智能"
    assert picks["track"][0]["startup_concept"] is True
    assert picks["track"][0]["score"] >= 20 + 5 + 3
