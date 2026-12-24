# -*- coding: utf-8 -*-
"""全策略统一垃圾股排雷中间件单元测试。"""

from __future__ import annotations

from backend_api.trash_filter_middleware import (
    apply_trash_filter_to_payload,
    is_trash_filter_target,
    parse_trash_mode,
)


def _fake_apply(items, *, code_key="code", name_key="name", price_key=None, asof_date=None, mode="hard"):
    out = []
    blocked = 0
    warned = 0
    samples = []
    for row in items:
        r = dict(row)
        name = str(r.get(name_key) or "")
        is_st = "ST" in name.upper()
        r["trash_hard_blocked"] = is_st
        r["trash_risk_level"] = "high" if is_st else "none"
        if is_st:
            warned += 1
        if is_st and mode == "hard":
            blocked += 1
            samples.append({"code": r[code_key], "name": name, "reasons": ["ST"]})
            continue
        out.append(r)
    return out, {
        "mode": mode,
        "input_count": len(items),
        "output_count": len(out),
        "blocked_count": blocked,
        "warned_count": warned,
        "blocked_samples": samples,
    }


def test_target_paths_cover_all_strategies():
    for path in (
        "/api/screening/gms-strategy",
        "/api/screening/volume-shrink-breakout-strategy",
        "/api/screening/vsb-signals",
        "/api/screening/vsb-signals/by-date",
        "/api/screening/urt-strategy",
        "/api/screening/rpe-strategy",
        "/api/screening/csb-strategy",
        "/api/screening/sbbr-strategy",
        "/api/screening/pvfrs-strategy",
        "/api/screening/canslim",
        "/api/screening/one-yang-three-lines",
        "/api/screening/cyb-midline-strategy",
        "/api/stock/smc-strategy/screen",
        "/api/stock/cupb/signals",
        "/api/stock/sepa/screen",
    ):
        assert is_trash_filter_target("GET", path) is True, path

    assert is_trash_filter_target("POST", "/api/screening/trash-filter/evaluate") is False
    assert is_trash_filter_target("GET", "/api/screening/trash-filter/config") is False
    assert is_trash_filter_target("GET", "/api/screening/pvfrs-params") is False
    assert is_trash_filter_target("GET", "/api/screening/canslim/config") is False


def test_parse_trash_mode():
    assert parse_trash_mode({}) == "hard"
    assert parse_trash_mode({"exclude_trash": "0"}) == "off"
    assert parse_trash_mode({"exclude_trash": "false"}) == "off"
    assert parse_trash_mode({"trash_mode": "shadow"}) == "shadow"
    assert parse_trash_mode({"trash_mode": "hard"}) == "hard"
    assert parse_trash_mode({"exclude_trash": "1", "trash_mode": "shadow"}) == "shadow"


def test_apply_payload_flat_data_list():
    payload = {
        "success": True,
        "total": 2,
        "data": [
            {"code": "000001", "name": "*ST测试", "close": 2.0},
            {"code": "600519", "name": "优质股", "close": 100.0},
        ],
    }
    res, stats = apply_trash_filter_to_payload(payload, apply_fn=_fake_apply, mode="hard")
    assert len(res["data"]) == 1
    assert res["data"][0]["code"] == "600519"
    assert res["total"] == 1
    assert stats["blocked_count"] == 1
    assert res["trash_filter_stats"]["blocked_count"] == 1


def test_apply_payload_cupb_items_and_sepa_rows():
    cupb = {
        "success": True,
        "data": {
            "total": 2,
            "items": [
                {"code": "000002", "name": "ST风险"},
                {"code": "300750", "name": "宁德时代"},
            ],
        },
    }
    res_c, stats_c = apply_trash_filter_to_payload(cupb, apply_fn=_fake_apply, mode="hard")
    assert len(res_c["data"]["items"]) == 1
    assert res_c["data"]["total"] == 1
    assert stats_c["blocked_count"] == 1

    sepa = {
        "success": True,
        "data": {
            "count": 2,
            "rows": [
                {"code": "000003", "name": "ST风险"},
                {"code": "600036", "name": "招商银行"},
            ],
        },
    }
    res_s, stats_s = apply_trash_filter_to_payload(sepa, apply_fn=_fake_apply, mode="shadow")
    assert len(res_s["data"]["rows"]) == 2
    assert res_s["data"]["rows"][0]["trash_hard_blocked"] is True
    assert stats_s["blocked_count"] == 0
