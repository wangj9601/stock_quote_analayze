# -*- coding: utf-8 -*-
"""确保 /api/stock/list 不再依赖错误的 from models import。"""

from __future__ import annotations

import ast
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend_api.database import get_db
from backend_api.stock import stock_manage as mod


def test_stock_manage_list_does_not_import_bare_models():
    path = Path(__file__).resolve().parents[1] / "backend_api" / "stock" / "stock_manage.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "models":
            bad.append(node.lineno)
    assert not bad, f"stock_manage.py 仍存在 from models import（行 {bad}）"


def test_get_stocks_list_returns_cn_match():
    class _S:
        def __init__(self, code, name):
            self.code = code
            self.name = name

    class _Q:
        def __init__(self, rows):
            self._rows = rows

        def filter(self, *a, **k):
            return self

        def limit(self, n):
            self._rows = self._rows[:n]
            return self

        def all(self):
            return self._rows

        def distinct(self):
            return self

    class _DB:
        def query(self, *entities):
            name = getattr(entities[0], "__name__", "") if entities else ""
            if name == "StockBasicInfo":
                return _Q([_S("002708", "光洋股份")])
            return _Q([])

    app = FastAPI()
    app.include_router(mod.router)

    def _override():
        yield _DB()

    app.dependency_overrides[get_db] = _override
    client = TestClient(app)
    r = client.get("/api/stock/list", params={"query": "002708", "limit": 10})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success"] is True
    assert any(x["code"] == "002708" for x in body["data"])
