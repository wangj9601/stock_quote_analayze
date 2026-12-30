# -*- coding: utf-8 -*-
"""市场分析 v2（P0-a / P0-b / P1）后端回归测试：两融 A 股宇宙、写接口鉴权与权限隔离。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend_api.auth import get_current_user_or_admin
from backend_api.database import get_db
from backend_api.models import Admin, User
from backend_api.permission_registry_data import (
    ADMIN_ONLY_PERMISSION_CODES,
    PERMISSION_REGISTRY,
)
from backend_api.stock.board_gate_routes import router as gate_router
from backend_api.stock.board_observe_routes import router as observe_router
from backend_api.stock.margin import _ashare_clause, _is_ashare_code, router as margin_router


def _make_app() -> FastAPI:
    app = FastAPI()
    app.include_router(margin_router)
    app.include_router(gate_router)
    app.include_router(observe_router)
    return app


def test_margin_ashare_code_filter():
    for code in ("000001", "300750", "600519", "688981", "430047", "830799", "871001", "920001"):
        assert _is_ashare_code(code), f"should keep A-share code: {code}"
    for non_ashare in ("510300", "159915", "019547", "113050", "128012", "204001", "510050", "abc", ""):
        assert not _is_ashare_code(non_ashare), f"should exclude non-A-share code: {non_ashare}"
    clause = _ashare_clause("m.code")
    assert "m.code" in clause
    assert "LIKE '600%'" in clause
    assert "LIKE '000%'" in clause
    assert "LIKE '0%'" not in clause
    assert "LIKE '92%'" in clause


def test_margin_rank_universe_validation_and_side_top():
    app = _make_app()
    fake_db = MagicMock()
    app.dependency_overrides[get_db] = lambda: fake_db
    client = TestClient(app)

    resp = client.get("/api/stock/margin/rank?metric=rzye_drop_5d&universe=invalid")
    assert resp.status_code == 400

    with patch("backend_api.stock.margin.resolve_margin_trade_date", return_value="2026-12-10"):
        fake_res = MagicMock()
        fake_res.mappings.return_value.all.return_value = [
            {"code": "000001", "name": "平安银行", "rzye": 80.0, "rzmre": 10.0, "rz_net": 2.0, "rzye_prev": 100.0, "drop_5d": 0.2},
            {"code": "600519", "name": "贵州茅台", "rzye": 90.0, "rzmre": 12.0, "rz_net": 3.0, "rzye_prev": 100.0, "drop_5d": 0.1},
        ]
        fake_db.execute.return_value = fake_res
        resp_top = client.get("/api/stock/margin/rank?metric=rzye_drop_5d&side=top")
        assert resp_top.status_code == 200
        body = resp_top.json()
        assert body["success"] is True
        assert body["data"]["universe"] == "ashare"
        assert body["data"]["side"] == "top"
        # 降幅最大（0.2）排在第一位
        assert body["data"]["items"][0]["code"] == "000001"
        assert body["data"]["items"][0]["value"] == 0.2
        executed_sql = str(fake_db.execute.call_args[0][0])
        assert "LENGTH(TRIM(code)) = 6" in executed_sql

        fake_db.execute.reset_mock()
        resp_all = client.get("/api/stock/margin/rank?metric=rzye_drop_5d&side=top&universe=all")
        assert resp_all.status_code == 200
        assert resp_all.json()["data"]["universe"] == "all"
        executed_sql_all = str(fake_db.execute.call_args[0][0])
        assert "LENGTH(TRIM(code)) = 6" not in executed_sql_all


def test_gate_and_observe_endpoints_require_auth():
    app = _make_app()
    fake_db = MagicMock()
    app.dependency_overrides[get_db] = lambda: fake_db
    client = TestClient(app)

    assert client.get("/api/board_gate/list").status_code == 401
    assert client.post("/api/board_gate/compute?sync=true").status_code == 401
    assert client.get("/api/board_observe/candidates").status_code == 401
    assert client.post("/api/board_observe/compute?sync=true").status_code == 401
    assert client.post("/api/board_observe/adopt", json={"board_codes": ["881155"]}).status_code == 401


def test_gate_and_observe_write_forbidden_for_standard_user():
    app = _make_app()
    fake_db = MagicMock()
    normal_user = User(id=10, username="normal_u", status="active")
    app.dependency_overrides[get_db] = lambda: fake_db
    app.dependency_overrides[get_current_user_or_admin] = lambda: normal_user
    client = TestClient(app)

    with patch("backend_api.permissions.user_has_permission", return_value=False):
        assert client.post("/api/board_gate/compute?sync=true").status_code == 403
        assert client.post("/api/board_observe/compute?sync=true").status_code == 403
        assert client.post("/api/board_observe/adopt", json={"board_codes": ["881155"]}).status_code == 403


def test_observe_adopt_uses_actor_username_and_gate_list_filters_source():
    app = _make_app()
    fake_db = MagicMock()
    admin_actor = Admin(id=1, username="sys_admin")
    app.dependency_overrides[get_db] = lambda: fake_db
    app.dependency_overrides[get_current_user_or_admin] = lambda: admin_actor
    client = TestClient(app)

    # 1) board_gate/list 必须过滤 board_code_source
    with patch("backend_core.board_gates.storage.resolve_asof_trade_date", return_value="2026-12-30"):
        res_empty = MagicMock()
        res_empty.mappings.return_value.all.return_value = []
        fake_db.execute.return_value = res_empty
        r_list = client.get("/api/board_gate/list?board_code_source=tonghuashun")
        assert r_list.status_code == 200
        assert r_list.json()["data"] == []
        sql_txt = str(fake_db.execute.call_args[0][0])
        params = fake_db.execute.call_args[0][1]
        assert "board_code_source = :src" in sql_txt
        assert params["src"] == "tonghuashun"

    # 2) observe/adopt 必须忽略伪造 updated_by，写入当前登录管理员名
    captured_updated_by = []

    def _fake_apply(db, *, board_code, trade_observe_flag, observe_source, updated_by):
        captured_updated_by.append(updated_by)
        return {"ok": True, "board_code": board_code, "trade_observe_flag": trade_observe_flag}

    row_mock = {"board_code": "881155", "action": "suggest_in", "observe_lock": "follow", "evidence_json": {}}
    exec_rows = MagicMock()
    exec_rows.mappings.return_value.all.return_value = [row_mock]
    exec_count = MagicMock()
    exec_count.scalar.return_value = 5
    fake_db.execute.side_effect = [exec_rows, exec_count]

    with patch("backend_core.board_gates.storage.resolve_asof_trade_date", return_value="2026-12-30"), \
         patch("backend_core.board_observe.storage.apply_observe_flag", side_effect=_fake_apply):
        r_adopt = client.post(
            "/api/board_observe/adopt",
            json={"board_codes": ["881155"], "updated_by": "spoofed_attacker"},
        )
        assert r_adopt.status_code == 200
        assert r_adopt.json()["success"] is True
        assert captured_updated_by == ["sys_admin"]


def test_admin_only_permission_codes_registered():
    codes = {item["code"] for item in PERMISSION_REGISTRY}
    assert "channel.analyze.tab.market.btn.gate_compute" in codes
    assert "channel.analyze.tab.market.btn.observe_adopt" in codes
    assert ADMIN_ONLY_PERMISSION_CODES >= {
        "channel.analyze.tab.market.btn.gate_compute",
        "channel.analyze.tab.market.btn.observe_adopt",
    }
