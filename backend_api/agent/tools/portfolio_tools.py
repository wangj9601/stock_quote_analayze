# -*- coding: utf-8 -*-
"""Agent 持仓与交易观察池只读查询工具（Batch 5：打通 AI 助手与 TradeDesk 上下文）。"""

from __future__ import annotations

from typing import Any, Dict, List

from sqlalchemy import text
from sqlalchemy.orm import Session

from backend_api.agent.tools.registry import ToolDef, safe_int


def _handle_get_my_portfolio_and_observe(
    args: Dict[str, Any], db: Session, user_id: int
) -> Dict[str, Any]:
    """查询当前登录用户的正式持仓（formal_trades status='open'）与交易观察池（trade_observe_stocks）。"""
    limit = safe_int(args.get("limit"), 20, 1, 50)

    open_trades_rows = []
    observe_rows = []
    warnings: List[str] = []

    try:
        open_trades_rows = db.execute(
            text(
                """
                SELECT id, market, code, name, source, entry_price, position_lots,
                       signal_date, notes
                FROM formal_trades
                WHERE user_id = :uid AND status = 'open'
                ORDER BY id DESC
                LIMIT :lim
                """
            ),
            {"uid": user_id, "lim": limit},
        ).mappings().all()
    except Exception as exc:
        try:
            db.rollback()
        except Exception:
            pass
        warnings.append(f"正式持仓读取失败: {str(exc)[:80]}")

    try:
        observe_rows = db.execute(
            text(
                """
                SELECT id, market, code, name, source, signal_date
                FROM trade_observe_stocks
                WHERE user_id = :uid
                ORDER BY updated_at DESC
                LIMIT :lim
                """
            ),
            {"uid": user_id, "lim": limit},
        ).mappings().all()
    except Exception as exc:
        try:
            db.rollback()
        except Exception:
            pass
        warnings.append(f"交易观察池读取失败: {str(exc)[:80]}")

    return {
        "open_positions_count": len(open_trades_rows),
        "open_positions": [
            {
                "id": r["id"],
                "market": r["market"],
                "code": r["code"],
                "name": r["name"],
                "source": r["source"],
                "entry_price": float(r["entry_price"]) if r["entry_price"] is not None else None,
                "position_lots": int(r["position_lots"] or 0),
                "signal_date": str(r["signal_date"]) if r["signal_date"] else None,
                "notes": r["notes"],
            }
            for r in open_trades_rows
        ],
        "observe_stocks_count": len(observe_rows),
        "observe_stocks": [
            {
                "id": r["id"],
                "market": r["market"],
                "code": r["code"],
                "name": r["name"],
                "source": r["source"],
                "signal_date": str(r["signal_date"]) if r["signal_date"] else None,
            }
            for r in observe_rows
        ],
        "warnings": warnings or None,
        "note": "以上数据为当前登录用户在交易决策台中的实时持仓与观察池快照（仅作分析参考，不自动下单）。",
    }


def get_portfolio_tools() -> List[ToolDef]:
    return [
        ToolDef(
            name="get_my_portfolio_and_observe",
            label="查询我的持仓与交易观察池",
            description="读取当前用户在交易决策台中的在持正式交易记录与交易观察池列表，用于结合持仓给出风控与复盘建议。",
            parameters={
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "description": "可选，每类返回最大条数，默认 20（上限 50）",
                    }
                },
            },
            handler=_handle_get_my_portfolio_and_observe,
            required_permission="channel.trade",
            is_write=False,
        )
    ]
