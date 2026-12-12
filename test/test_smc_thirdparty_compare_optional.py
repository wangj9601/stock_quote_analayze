# -*- coding: utf-8 -*-
"""可选：有 smartmoneyconcepts 时跑合成行情对照；未安装则跳过。不改生产 SMC。"""

from __future__ import annotations

import importlib.util

import pytest

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("smartmoneyconcepts") is None
    or importlib.util.find_spec("pandas") is None,
    reason="optional dep smartmoneyconcepts/pandas not installed",
)


def test_compare_smc_synthetic_runs():
    from test.compare_smc_with_smartmoneyconcepts import (
        _synthetic_bars,
        build_report,
    )

    rep = build_report(_synthetic_bars(100), swing_length=5, label="synthetic-test")
    assert rep["bars"] == 100
    assert "event_compare" in rep
    assert rep["ours"]["ok"] is True or rep["ours"]["ok"] is False
    # 第三方至少应返回结构（events 可为空，但键存在）
    assert isinstance(rep["smartmoneyconcepts"]["events"], list)
