"""白名单脚本/模块校验测试。"""

from __future__ import annotations

import os
import sys

import pytest

from backend_core.job_manager import whitelist as wl


@pytest.fixture()
def root(tmp_path, monkeypatch):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "ok.py").write_text("print('hi')\n", encoding="utf-8")
    (tmp_path / "scripts" / "note.txt").write_text("x", encoding="utf-8")
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "bad.py").write_text("print('x')\n", encoding="utf-8")
    monkeypatch.delenv("JOB_SCRIPT_WHITELIST_DIRS", raising=False)
    return tmp_path


@pytest.mark.parametrize(
    "target",
    [
        "../a.py",
        "scripts/../other/bad.py",
        "C:/x.py",
        "/etc/x.py",
        "scripts/note.txt",
        "scripts/missing.py",
        "other/bad.py",
        "module:os",
        "module:backend_core.job_manager.runner",
        "module:scripts.",
        "",
    ],
)
def test_whitelist_rejects(root, target):
    with pytest.raises(ValueError):
        wl.validate_handler_target(target, root)


def test_whitelist_rejects_symlink_escape(root):
    link = root / "scripts" / "link.py"
    try:
        os.symlink(root / "other" / "bad.py", link)
    except (OSError, NotImplementedError):
        pytest.skip("无法创建符号链接")
    with pytest.raises(ValueError):
        wl.validate_handler_target("scripts/link.py", root)


def test_whitelist_accepts(root):
    wl.validate_handler_target("scripts/ok.py", root)
    wl.validate_handler_target("module:backend_core.schedulers.news_scheduler", root)
    wl.validate_handler_target("module:scripts.foo", root)


def test_env_extends_dirs(root, monkeypatch):
    monkeypatch.setenv("JOB_SCRIPT_WHITELIST_DIRS", "other")
    wl.validate_handler_target("other/bad.py", root)


def test_build_command_script(root):
    cmd = wl.build_script_command("scripts/ok.py", ["--a", "1"], sys.executable, root)
    assert cmd == [sys.executable, str((root / "scripts" / "ok.py").resolve()), "--a", "1"]


def test_build_command_module(root):
    cmd = wl.build_script_command("module:scripts.foo", ["x"], "py", root)
    assert cmd == ["py", "-m", "scripts.foo", "x"]


def test_args_must_be_str_list(root):
    with pytest.raises(ValueError):
        wl.build_script_command("scripts/ok.py", ["ok", 1], sys.executable, root)
    with pytest.raises(ValueError):
        wl.build_script_command("scripts/ok.py", "--a 1", sys.executable, root)


def test_list_whitelisted_scripts(root):
    assert wl.list_whitelisted_scripts(root) == ["scripts/ok.py"]
