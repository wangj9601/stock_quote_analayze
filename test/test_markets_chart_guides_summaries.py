"""markets_chart_guides 摘要句式冒烟：用 Node 执行浏览器 IIFE 中的纯函数。"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "test" / "run_markets_chart_guides_smoke.js"


def _node_available() -> bool:
    return shutil.which("node") is not None


def test_summaries_via_node():
    if not _node_available():
        return
    proc = subprocess.run(
        ["node", str(RUNNER)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, (proc.stderr or "") + (proc.stdout or "")
    payload = json.loads((proc.stdout or "").strip().splitlines()[-1])
    assert payload.get("ok") is True
