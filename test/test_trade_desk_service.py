# -*- coding: utf-8 -*-
"""交易决策台：预检与硬规则（不连库的轻量用例）。"""

from backend_api.trade_desk_service import (
    DEFAULT_SETTINGS,
    HARD_RULES_CATALOG,
    hard_rules_for_code,
)


def test_default_settings_keys():
    assert "max_position_pct" in DEFAULT_SETTINGS
    assert DEFAULT_SETTINGS["max_open_positions"] == 10


def test_hard_rules_catalog_nonempty():
    assert len(HARD_RULES_CATALOG) >= 4
    assert any("T+1" in r["text"] for r in HARD_RULES_CATALOG)


def test_hard_rules_for_st_name():
    rules = hard_rules_for_code("000001", "ST示例")
    assert rules
    assert any("ST" in r["text"] for r in rules)
