# -*- coding: utf-8 -*-
"""决策工作台候选二次筛选单元测试（不连库）。"""

from backend_api.trade_desk_service import (
    DEFAULT_SETTINGS,
    _is_reinforced,
    _source_flags,
)


def test_source_flags_and_reinforce():
    assert _source_flags(["smc_trade_grade"])["smc"] is True
    assert _is_reinforced(["smc_trade_grade"]) is False
    assert _is_reinforced(["smc_trade_grade", "observe:manual"]) is True
    assert _is_reinforced(["smc_trade_grade", "review_startup"]) is True
    assert _is_reinforced(["observe:manual", "review_startup"]) is False


def test_default_filter_settings_are_strict():
    assert DEFAULT_SETTINGS["filter_smc_grades"] == ["A"]
    assert DEFAULT_SETTINGS["filter_smc_sides"] == ["long"]
    assert DEFAULT_SETTINGS["filter_smc_max"] == 12
    assert DEFAULT_SETTINGS["filter_require_reinforce"] is True
    assert DEFAULT_SETTINGS["filter_include_orphan_observe"] is False
    assert DEFAULT_SETTINGS["filter_include_orphan_startup"] is False
