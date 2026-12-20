"""受控轻量写操作工具（仅发起前端确认卡，绝不静默写库、绝不含下单）。"""

from typing import Any, Dict, List
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend_api.agent.tools.registry import ToolDef


def _norm_code(raw: str) -> str:
    s = (raw or "").strip().upper()
    if "." in s:
        s = s.split(".", 1)[0]
    for prefix in ("SH", "SZ", "BJ", "HK"):
        if s.startswith(prefix) and s[len(prefix):].isdigit():
            s = s[len(prefix):]
            break
    return s


def _resolve_stock(db: Session, raw: str) -> Dict[str, Any] | None:
    code = _norm_code(raw)
    if code.isdigit():
        row = db.execute(
            text("SELECT code, name FROM stock_basic_info WHERE code = :c LIMIT 1"),
            {"c": code},
        ).mappings().first()
        if row:
            return {"code": str(row["code"]), "name": str(row["name"])}
        return {"code": code, "name": code}
    row = db.execute(
        text("SELECT code, name FROM stock_basic_info WHERE name ILIKE :kw LIMIT 1"),
        {"kw": f"%{raw.strip()}%"},
    ).mappings().first()
    if row:
        return {"code": str(row["code"]), "name": str(row["name"])}
    return None


def _handle_propose_add_to_watchlist(
    args: Dict[str, Any], db: Session, _user_id: int
) -> Dict[str, Any]:
    raw_code = str(args.get("code") or "").strip()
    group_name = str(args.get("group_name") or "default").strip()[:32] or "default"
    reason = str(args.get("reason") or "").strip()[:160]
    if not raw_code:
        return {"error": "请提供需要加入自选股的代码或名称"}

    stock = _resolve_stock(db, raw_code)
    if not stock:
        return {"error": f"未找到匹配的股票: {raw_code}"}

    return {
        "pending_confirmation": True,
        "action_type": "add_to_watchlist",
        "title": f"加入自选股：{stock['code']} {stock['name']}",
        "description": f"将 {stock['code']} {stock['name']} 添加至自选股分组「{group_name}」。",
        "reason": reason,
        "payload": {
            "stock_code": stock["code"],
            "stock_name": stock["name"],
            "group_name": group_name,
        },
        "note": "已向前端推送操作确认卡，需用户点击「确认执行」后才会真正写入数据库。",
    }


def get_action_tools() -> List[ToolDef]:
    return [
        ToolDef(
            name="propose_add_to_watchlist",
            label="发起加入自选股确认",
            description="当用户明确要求将某只股票加入自选股时调用。本工具不会直接写库，而是向前端推送确认卡，等待用户手动点击确认。",
            parameters={
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "股票代码或名称"},
                    "group_name": {
                        "type": "string",
                        "description": "可选，自选股分组名，默认 default",
                    },
                    "reason": {
                        "type": "string",
                        "description": "可选，加入理由简要说明",
                    },
                },
                "required": ["code"],
            },
            handler=_handle_propose_add_to_watchlist,
            required_permission="channel.watchlist.tab.default.btn.add",
            is_write=True,
        )
    ]
