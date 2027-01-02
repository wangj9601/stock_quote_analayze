"""板块与龙头/中军策略命中查询工具。"""

from typing import Any, Dict, List
from sqlalchemy.orm import Session

from backend_api.agent.tools.registry import ToolDef


def _handle_get_leader_mid_hits(
    args: Dict[str, Any], db: Session, _user_id: int
) -> Dict[str, Any]:
    board_kind = str(args.get("board_kind") or "concept").strip().lower()
    if board_kind not in ("industry", "concept"):
        board_kind = "concept"
    board_code = str(args.get("board_code") or "all").strip()
    board_name = args.get("board_name")
    raw_strats = args.get("strategies")
    if isinstance(raw_strats, list) and raw_strats:
        strategies = [str(s).strip().lower() for s in raw_strats if str(s).strip()]
    else:
        strategies = ["gms", "urt", "sbbr", "rpe"]

    from backend_core.analysis.board_signals import collect_leader_mid_strategy_hits

    data = collect_leader_mid_strategy_hits(
        db,
        board_kind=board_kind,
        board_code=board_code,
        board_codes=None,
        board_code_source="tonghuashun",
        board_name=str(board_name).strip() if board_name else None,
        strategies=strategies,
        include_levels=False,
    )
    if isinstance(data, dict):
        # 裁剪大列表避免上下文溢出
        slim: Dict[str, Any] = {}
        for k, v in data.items():
            if isinstance(v, list) and len(v) > 20:
                slim[k] = v[:20]
                slim[f"{k}_truncated_from"] = len(v)
            else:
                slim[k] = v
        return slim
    return {"board_kind": board_kind, "board_code": board_code, "data": data}


def get_board_tools() -> List[ToolDef]:
    return [
        ToolDef(
            name="get_leader_mid_hits",
            label="查询板块龙头与中军命中",
            description="查询行业或概念板块的龙头与中军标的在 GMS、URT、SBBR（做小做底）、RPE（比价效应）上的最新策略命中矩阵。",
            parameters={
                "type": "object",
                "properties": {
                    "board_kind": {
                        "type": "string",
                        "enum": ["concept", "industry"],
                        "description": "板块类型：concept（概念）或 industry（行业），默认 concept",
                    },
                    "board_code": {
                        "type": "string",
                        "description": "板块代码，或传 'all' 汇总该类型下全部板块",
                    },
                    "board_name": {
                        "type": "string",
                        "description": "可选，板块名称关键词",
                    },
                    "strategies": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "可选，策略列表，默认 ['gms','urt','sbbr','rpe']",
                    },
                },
            },
            handler=_handle_get_leader_mid_hits,
        )
    ]
