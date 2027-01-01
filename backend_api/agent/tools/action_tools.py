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


def _handle_propose_trade_plan(
    args: Dict[str, Any], db: Session, _user_id: int
) -> Dict[str, Any]:
    """发起交易观察计划草稿确认卡（绝不静默写库、绝不自动下单）。"""
    raw_code = str(args.get("code") or "").strip()
    if not raw_code:
        return {"error": "请提供股票代码或名称"}
    stock = _resolve_stock(db, raw_code)
    if not stock:
        return {"error": f"未找到匹配的股票: {raw_code}"}

    entry_zone = str(args.get("entry_zone") or "").strip()[:64]
    stop_price = args.get("stop_price")
    target_price = args.get("target_price")
    logic = str(args.get("logic") or "").strip()[:240]

    return {
        "pending_confirmation": True,
        "action_type": "propose_trade_plan",
        "title": f"交易观察计划草稿：{stock['code']} {stock['name']}",
        "description": (
            f"为 {stock['code']} {stock['name']} 生成人工交易计划草稿"
            f"（入场区间: {entry_zone or '待定'}，止损位: {stop_price or '待定'}，目标位: {target_price or '待定'}）。"
        ),
        "reason": logic,
        "payload": {
            "stock_code": stock["code"],
            "stock_name": stock["name"],
            "entry_zone": entry_zone,
            "stop_price": stop_price,
            "target_price": target_price,
            "logic": logic,
        },
        "note": "已向前端推送计划确认卡，需用户人工核对并确认后才记录至观察池；系统绝不自动下单。",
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
        ),
        ToolDef(
            name="propose_trade_plan",
            label="发起交易观察计划草稿确认",
            description="当用户要求记录某只股票的入场区间、止损位、目标位与核心逻辑时调用。本工具不直接写库、不下单，仅推送确认卡待用户人工确认。",
            parameters={
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "股票代码或名称"},
                    "entry_zone": {"type": "string", "description": "建议入场价格区间，如 12.50-12.80"},
                    "stop_price": {"type": "number", "description": "预设止损价位"},
                    "target_price": {"type": "number", "description": "预设目标价位"},
                    "logic": {"type": "string", "description": "核心交易逻辑与风控要点"},
                },
                "required": ["code"],
            },
            handler=_handle_propose_trade_plan,
            required_permission="channel.trade",
            is_write=True,
        ),
    ]
