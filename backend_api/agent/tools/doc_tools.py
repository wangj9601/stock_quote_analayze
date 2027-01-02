"""内部文档轻量检索工具（RAG：strategies / features / indicators）。"""

import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

from sqlalchemy.orm import Session

from backend_api.agent.config import get_project_root
from backend_api.agent.tools.registry import ToolDef, safe_int

_SEARCH_DIRS = ("docs/strategies", "docs/features", "docs/indicators", "docs/specs")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]{2,}|[\u4e00-\u9fff]{2,}")


def _extract_tokens(query: str) -> List[str]:
    raw = [t.lower() for t in _TOKEN_RE.findall(query or "")]
    tokens: List[str] = []
    for t in raw:
        tokens.append(t)
        # 对较长中文词补充 2-gram，提高召回率
        if len(t) > 3 and re.fullmatch(r"[\u4e00-\u9fff]+", t):
            for i in range(len(t) - 1):
                tokens.append(t[i : i + 2])
    # 去重保留顺序
    seen = set()
    uniq: List[str] = []
    for t in tokens:
        if t not in seen:
            seen.add(t)
            uniq.append(t)
    return uniq[:20]


def _handle_search_internal_docs(
    args: Dict[str, Any], _db: Session, _user_id: int
) -> Dict[str, Any]:
    query = str(args.get("query") or "").strip()
    top_k = safe_int(args.get("top_k"), 4, 1, 8)
    if not query:
        return {"error": "请提供检索关键词"}

    tokens = _extract_tokens(query)
    if not tokens:
        tokens = [query.lower()]

    root = get_project_root()
    scored: List[Tuple[int, str, str]] = []

    for rel_dir in _SEARCH_DIRS:
        base: Path = root / rel_dir
        if not base.exists():
            continue
        for md_path in base.rglob("*.md"):
            try:
                content = md_path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if not content.strip():
                continue
            rel_path = md_path.relative_to(root).as_posix()
            rel_lower = rel_path.lower()
            chunks = [c.strip() for c in re.split(r"\n(?=#{1,3}\s)", content) if c.strip()]
            for ch in chunks:
                ch_lower = ch.lower()
                score = 0
                for tk in tokens:
                    if tk in rel_lower:
                        score += 3
                    cnt = ch_lower.count(tk)
                    if cnt:
                        score += min(cnt, 5)
                if score > 0:
                    snippet = ch[:700] + ("…" if len(ch) > 700 else "")
                    scored.append((score, rel_path, snippet))

    scored.sort(key=lambda x: x[0], reverse=True)
    hits = [
        {"score": s, "doc_path": p, "snippet": snip}
        for s, p, snip in scored[:top_k]
    ]
    return {"query": query, "count": len(hits), "results": hits}


def get_doc_tools() -> List[ToolDef]:
    return [
        ToolDef(
            name="search_internal_docs",
            label="检索内部策略与口径文档",
            description="在仓库 docs/strategies、docs/features、docs/indicators、docs/specs 下检索策略定义、指标口径、业务规则与系统设计说明，返回带文档路径出处的片段。",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "检索关键词，如 GMS 评分、RS Rating、每日复盘五项硬门槛"},
                    "top_k": {"type": "integer", "description": "返回片段数，默认 4，最大 8"},
                },
                "required": ["query"],
            },
            handler=_handle_search_internal_docs,
        )
    ]
