# -*- coding: utf-8 -*-
"""可选：有 smartmoneyconcepts 时测第三方适配层；未安装则跳过。不写库。"""

from __future__ import annotations

import importlib.util
from datetime import date, timedelta

import pytest

from backend_core.analysis.smc_events.thirdparty_smc import (
    available,
    run_thirdparty_liquidity,
    run_thirdparty_structure,
)

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("smartmoneyconcepts") is None
    or importlib.util.find_spec("pandas") is None,
    reason="optional dep smartmoneyconcepts/pandas not installed",
)


def _bars(n: int = 120):
    base = date(2024, 1, 2)
    out = []
    price = 20.0
    for i in range(n):
        if i < n * 0.55:
            price -= 0.08
        else:
            price += 0.18
        out.append(
            {
                "date": (base + timedelta(days=i)).isoformat(),
                "open": round(price + 0.05, 4),
                "high": round(price + 0.35, 4),
                "low": round(price - 0.3, 4),
                "close": round(price, 4),
                "volume": 1000.0 + i,
            }
        )
    return out


def test_available_true_when_installed():
    ok, err = available()
    assert ok is True
    assert err is None


def test_structure_returns_events_keys():
    data = run_thirdparty_structure(_bars(), swing_length=5)
    assert data["ok"] is True
    assert "events" in data
    assert "fvgs" in data
    assert "order_blocks" in data
    assert data["source"] == "smartmoneyconcepts"


def test_liquidity_returns_pools_keys():
    data = run_thirdparty_liquidity(_bars(), swing_length=5, range_percent=0.01)
    assert data["ok"] is True
    assert "pools" in data
    assert "sweeps" in data
    assert data["summary"]["pools"] == len(data["pools"])
