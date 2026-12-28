"""白名单脚本/模块校验与命令构造（防路径穿越、防命令注入）。"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import List, Optional, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DIRS = ("scripts", "manual_scripts")
DEFAULT_MODULE_PREFIXES = ("scripts.", "manual_scripts.", "backend_core.schedulers.")
MODULE_PREFIX = "module:"
_MODULE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)+$")


def _whitelist_dirs() -> List[str]:
    raw = os.getenv("JOB_SCRIPT_WHITELIST_DIRS", "")
    extra = [d.strip().strip("/\\") for d in raw.split(",") if d.strip()]
    return list(DEFAULT_DIRS) + [d for d in extra if d not in DEFAULT_DIRS]


def _module_prefixes() -> List[str]:
    prefixes = list(DEFAULT_MODULE_PREFIXES)
    for d in _whitelist_dirs():
        p = d.replace("/", ".").replace("\\", ".") + "."
        if p not in prefixes:
            prefixes.append(p)
    return prefixes


def _resolve_script(target: str, root: Path) -> Path:
    if not target or target.strip() != target:
        raise ValueError("脚本路径不能为空或含首尾空白")
    p = Path(target)
    if p.is_absolute() or re.match(r"^[A-Za-z]:", target) or target.startswith(("/", "\\")):
        raise ValueError("不允许绝对路径")
    if ".." in p.parts:
        raise ValueError("不允许路径穿越")
    if p.suffix.lower() != ".py":
        raise ValueError("仅允许 .py 脚本")
    root = root.resolve()
    full = (root / p).resolve()  # 解析符号链接后再判定
    allowed = [(root / d).resolve() for d in _whitelist_dirs()]
    if not any(full.is_relative_to(a) for a in allowed):
        raise ValueError("脚本不在白名单目录内")
    if not full.is_file():
        raise ValueError("脚本文件不存在")
    return full


def validate_handler_target(target: str, project_root: Optional[Path] = None) -> None:
    """校验脚本路径或 module:xxx 模块，非法抛 ValueError。"""
    root = project_root or PROJECT_ROOT
    if target and target.startswith(MODULE_PREFIX):
        mod = target[len(MODULE_PREFIX):]
        if not _MODULE_RE.match(mod):
            raise ValueError("模块名格式非法")
        if not any(mod.startswith(p) for p in _module_prefixes()):
            raise ValueError("模块不在白名单前缀内")
        return
    _resolve_script(target, root)


def build_script_command(
    target: str,
    args: Sequence[str],
    python_exe: str,
    project_root: Optional[Path] = None,
) -> List[str]:
    """构造命令行 list（shell=False 使用）。"""
    if not isinstance(args, (list, tuple)) or not all(isinstance(a, str) for a in args):
        raise ValueError("args 必须是字符串数组")
    root = project_root or PROJECT_ROOT
    validate_handler_target(target, root)
    if target.startswith(MODULE_PREFIX):
        return [python_exe, "-m", target[len(MODULE_PREFIX):], *args]
    return [python_exe, str(_resolve_script(target, root)), *args]


def list_whitelisted_scripts(project_root: Optional[Path] = None) -> List[str]:
    """列出白名单目录下的 .py 脚本（相对路径，/ 分隔）。"""
    root = (project_root or PROJECT_ROOT).resolve()
    out: List[str] = []
    for d in _whitelist_dirs():
        base = (root / d).resolve()
        if not base.is_dir() or not base.is_relative_to(root):
            continue
        for f in sorted(base.rglob("*.py")):
            if "__pycache__" in f.parts:
                continue
            try:
                validate_handler_target(f.relative_to(root).as_posix(), root)
            except ValueError:
                continue
            out.append(f.relative_to(root).as_posix())
    return out
