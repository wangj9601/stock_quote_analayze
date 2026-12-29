# -*- coding: utf-8 -*-
"""前端静态服务：版本探测 buildId 与分级 Cache-Control 策略单元测试。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = str(Path(__file__).resolve().parents[1])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import start_frontend


def test_frontend_cache_control_policy():
    # 生产环境：HTML 与 version.json 严格禁止缓存
    assert "no-store" in start_frontend.cache_control_for_path("/index.html", production=True)
    assert "no-store" in start_frontend.cache_control_for_path("/version.json", production=True)
    assert "no-store" in start_frontend.cache_control_for_path("/m/version.json", production=True)
    assert "no-store" in start_frontend.cache_control_for_path("/", production=True)

    # 生产环境：无内容 hash 的 JS / CSS 必须走协商缓存 no-cache，避免 7 天强缓存导致需 Ctrl+F5
    assert start_frontend.cache_control_for_path("/js/config.js", production=True) == "no-cache"
    assert start_frontend.cache_control_for_path("/css/common.css", production=True) == "no-cache"
    assert start_frontend.cache_control_for_path("/components/header.js", production=True) == "no-cache"

    # 生产环境：字体/图片等不可变媒体资源仍可 7 天强缓存
    assert "max-age=604800" in start_frontend.cache_control_for_path("/fonts/a.woff2", production=True)
    assert "max-age=604800" in start_frontend.cache_control_for_path("/favicon.ico", production=True)


def test_compute_frontend_build_info_changes_on_file_update(tmp_path):
    f1 = tmp_path / "index.html"
    f1.write_text("<html>v1</html>", encoding="utf-8")

    # 重置缓存以确保立即计算
    start_frontend._version_cache_state["checked_at"] = 0.0
    info1 = start_frontend.compute_frontend_build_info(str(tmp_path))
    assert info1["buildId"]
    assert info1["builtAt"]

    # 模拟发版更新文件（推进 mtime）
    st = f1.stat()
    os.utime(f1, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
    start_frontend._version_cache_state["checked_at"] = 0.0
    info2 = start_frontend.compute_frontend_build_info(str(tmp_path))
    assert info2["buildId"] != info1["buildId"]
