# -*- coding: utf-8 -*-
"""环境同步异步任务产物目录（本机磁盘）。"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

logger = logging.getLogger(__name__)


def _dir_creatable(path: Path) -> bool:
    """目录已存在且可写，或父目录可写（之后由 ensure_job_dirs 创建）。"""
    try:
        if path.is_dir():
            return os.access(path, os.W_OK | os.X_OK)
        parent = path.parent
        return parent.is_dir() and os.access(parent, os.W_OK | os.X_OK)
    except OSError:
        return False


def pick_writable_dir(candidates: Iterable[Path]) -> Optional[Path]:
    for raw in candidates:
        path = Path(raw)
        if _dir_creatable(path):
            return path
    return None


def resolve_artifact_root() -> Path:
    """解析产物根目录。

    优先级：ENV_SYNC_ARTIFACT_ROOT → 可写的 /opt/stock_quote/shared/env_sync
    → 仓库 shared/env_sync → /tmp/stock_quote_env_sync。

    生产若只建了 `/opt/stock_quote/shared` 但 `env_sync` 不可写，不能卡死在该路径上，
    否则异步导出一启动就 PermissionError，管理端只能看到空的 status=failed。
    """
    override = (os.getenv("ENV_SYNC_ARTIFACT_ROOT") or "").strip()
    if override:
        return Path(override).expanduser().resolve()

    repo_root = Path(__file__).resolve().parents[2]
    opt = Path("/opt/stock_quote/shared/env_sync")
    repo = repo_root / "shared" / "env_sync"
    tmp = Path("/tmp/stock_quote_env_sync")
    chosen = pick_writable_dir((opt, repo, tmp))
    if chosen is None:
        return opt.resolve() if Path("/opt/stock_quote/shared").is_dir() else repo.resolve()
    resolved = chosen.resolve()
    if chosen == opt:
        return resolved
    if Path("/opt/stock_quote/shared").is_dir():
        logger.warning(
            "env_sync 产物目录 %s 不可写，改用 %s",
            opt,
            resolved,
        )
    return resolved


def job_dir(job_id: str, *, root: Optional[Path] = None) -> Path:
    base = root or resolve_artifact_root()
    safe = "".join(c for c in (job_id or "") if c.isalnum() or c in "-_")
    if not safe or safe != job_id:
        raise ValueError(f"非法 job_id: {job_id!r}")
    return base / safe


def ensure_job_dirs(job_id: str, *, root: Optional[Path] = None) -> Path:
    d = job_dir(job_id, root=root)
    (d / "parts").mkdir(parents=True, exist_ok=True)
    return d


def write_manifest(dest: Path, data: Dict[str, Any]) -> Path:
    path = dest / "manifest.json"
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    return path


def read_manifest(dest: Path) -> Dict[str, Any]:
    path = dest / "manifest.json"
    if not path.is_file():
        raise FileNotFoundError(f"缺少 manifest: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def artifact_ttl_days() -> int:
    try:
        return max(1, int(os.getenv("ENV_SYNC_ARTIFACT_TTL_DAYS") or "7"))
    except ValueError:
        return 7
