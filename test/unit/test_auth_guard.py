# -*- coding: utf-8 -*-
"""
Batch 1 安全止血 CI 守卫测试：
1. 扫描所有已注册 /api/admin/* 路由，除显式白名单外必须挂载管理员鉴权依赖；
2. 校验 3 条 VSB 重算写接口均绑定认证依赖且未登录返回 401；
3. 冒烟测试关键管理端接口未登录返回 401；
4. 校验全局异常处理在生产模式脱敏（不泄露异常原文）且返回 trace_id；
5. 校验 VSB 重算频控逻辑超限返回 429。
"""

from __future__ import annotations

import asyncio
from typing import Iterable, Set, Tuple

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from backend_api.main import app, global_exception_handler
from backend_api.stock.vsb_signal_routes import (
    _VSB_REPLAY_HITS,
    _VSB_SINGLE_HITS,
    check_vsb_recalculate_rate_limit,
)

# 仅允许显式记录的极少数 /api/admin/* 路由豁免管理员鉴权
ADMIN_AUTH_WHITELIST: Set[Tuple[str, str]] = {
    ("POST", "/api/admin/auth/login"),
    ("POST", "/api/admin/auth/refresh"),
    ("POST", "/api/admin/auth/logout"),
    # 用户站 indicator_data.js / m/js/indicator_data.js 仍按只读方式调用，计划于 Batch 3 迁至用户路由
    ("GET", "/api/admin/indicators/history"),
}

# 允许已登录前台用户或管理员共同只读访问的 /api/admin/* 路由（仍强制要求认证，不得裸奔）
ADMIN_USER_READONLY_ALLOWLIST: Set[Tuple[str, str]] = {
    ("GET", "/api/admin/triple-volume-observe/list"),
    ("GET", "/api/admin/triple-volume-observe/export"),
}

# 识别为有效管理员鉴权的依赖函数名集合（含包装函数）
ADMIN_DEP_NAMES: Set[str] = {
    "get_current_admin",
    "get_current_admin_user",
    "_require_admin",
    "require_admin",
    "require_admin_or_permission",
    "verify_admin_token",
}

# 识别为有效登录鉴权的依赖函数名集合
AUTH_DEP_NAMES: Set[str] = ADMIN_DEP_NAMES | {
    "get_current_user",
    "get_current_user_or_admin",
    "require_permission",
    "require_any_permission",
}


def _collect_dependency_names(dependant) -> Set[str]:
    """递归收集 APIRoute.dependant 及其子依赖中的可调用对象名称。"""
    names: Set[str] = set()
    if dependant is None:
        return names
    call = getattr(dependant, "call", None)
    if call is not None:
        name = getattr(call, "__name__", "") or type(call).__name__
        names.add(name)
        # 处理闭包包装（如 require_admin_or_permission 返回的内部校验函数）
        qualname = getattr(call, "__qualname__", "")
        for part in qualname.split("."):
            if part and part != "<locals>":
                names.add(part)
    for sub in getattr(dependant, "dependencies", ()) or ():
        names |= _collect_dependency_names(sub)
    return names


def _iter_api_routes() -> Iterable[APIRoute]:
    for route in app.routes:
        if isinstance(route, APIRoute):
            yield route


def test_all_admin_routes_require_admin_auth():
    """除显式白名单外，所有 /api/admin/* 路由必须绑定管理员鉴权依赖。"""
    unprotected = []
    for route in _iter_api_routes():
        if not route.path.startswith("/api/admin/"):
            continue
        dep_names = _collect_dependency_names(route.dependant)
        has_admin_auth = bool(dep_names & ADMIN_DEP_NAMES)
        for method in sorted(route.methods or ()):
            if method in ("HEAD", "OPTIONS"):
                continue
            if (method, route.path) in ADMIN_AUTH_WHITELIST:
                continue
            if (method, route.path) in ADMIN_USER_READONLY_ALLOWLIST:
                if not (dep_names & AUTH_DEP_NAMES):
                    unprotected.append(f"{method} {route.path} (readonly-allowlist missing auth, deps={sorted(dep_names)})")
                continue
            if not has_admin_auth:
                unprotected.append(f"{method} {route.path} (deps={sorted(dep_names)})")

    assert not unprotected, (
        "发现未绑定管理员鉴权的 /api/admin/* 路由:\n  - " + "\n  - ".join(unprotected)
    )


def test_vsb_recalculate_write_routes_require_auth():
    """三条非 /api/admin 前缀的 VSB 重算写接口必须绑定登录鉴权依赖。"""
    expected_paths = {
        "/api/vsb/signals/recalculate",
        "/api/screening/vsb-signals/recalculate",
        "/api/stock/vsb-signals/recalculate",
    }
    found = set()
    for route in _iter_api_routes():
        if route.path in expected_paths and "POST" in (route.methods or set()):
            found.add(route.path)
            dep_names = _collect_dependency_names(route.dependant)
            assert dep_names & AUTH_DEP_NAMES, (
                f"写接口 POST {route.path} 缺少认证依赖，当前依赖: {sorted(dep_names)}"
            )
    assert found == expected_paths, f"未找到全部 VSB 重算接口，实际匹配: {sorted(found)}"


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/api/admin/gms/system/status"),
        ("GET", "/api/admin/csb/system/status"),
        ("POST", "/api/admin/csb/trace/purge"),
        ("GET", "/api/admin/urt/system/status"),
        ("POST", "/api/admin/urt/trace/purge"),
        ("GET", "/api/admin/pvfrs/strategy/configs"),
        ("GET", "/api/admin/etf/stats"),
        ("GET", "/api/admin/logs/tables"),
        ("GET", "/api/admin/operation-logs/info"),
        ("GET", "/api/admin/users/test"),
        ("POST", "/api/vsb/signals/recalculate?code=000001"),
        ("POST", "/api/screening/vsb-signals/recalculate?code=000001"),
        ("POST", "/api/stock/vsb-signals/recalculate?code=000001"),
    ],
)
def test_unauthenticated_requests_rejected(method: str, path: str):
    """未携带认证凭据调用高危接口必须返回 401/403。"""
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.request(method, path)
    assert resp.status_code in (401, 403), (
        f"未登录调用 {method} {path} 预期 401/403，实际返回 {resp.status_code}: {resp.text[:200]}"
    )


def test_global_exception_handler_sanitizes_in_production(monkeypatch):
    """生产模式下全局异常处理器不得向外泄露异常原文，且必须返回 trace_id。"""
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DEBUG", "false")

    class _DummyURL:
        path = "/api/test-boom"

    class _DummyReq:
        method = "GET"
        url = _DummyURL()
        headers = {}

    secret_msg = "FATAL: password authentication failed for user postgres at 127.0.0.1"
    resp = asyncio.run(global_exception_handler(_DummyReq(), RuntimeError(secret_msg)))
    assert resp.status_code == 500
    body_text = resp.body.decode("utf-8")
    assert secret_msg not in body_text
    assert "trace_id" in body_text
    assert "INTERNAL_ERROR" in body_text


def test_vsb_rate_limit_blocks_burst():
    """VSB 重算频控：超过单分钟上限时必须抛出 429。"""
    actor = "unit_test_actor_rate_limit"
    _VSB_SINGLE_HITS.pop(actor, None)
    _VSB_REPLAY_HITS.pop(actor, None)

    for _ in range(6):
        check_vsb_recalculate_rate_limit(actor, replay_range=False)
    with pytest.raises(HTTPException) as exc_info:
        check_vsb_recalculate_rate_limit(actor, replay_range=False)
    assert exc_info.value.status_code == 429

    check_vsb_recalculate_rate_limit(actor, replay_range=True)
    with pytest.raises(HTTPException) as exc_info2:
        check_vsb_recalculate_rate_limit(actor, replay_range=True)
    assert exc_info2.value.status_code == 429

    _VSB_SINGLE_HITS.pop(actor, None)
    _VSB_REPLAY_HITS.pop(actor, None)
