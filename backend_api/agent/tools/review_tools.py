"""每日复盘快照只读工具。"""

from datetime import date
from typing import Any, Dict, List
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend_api.agent.tools.registry import ToolDef


def _trim_snapshot(snap: Dict[str, Any]) -> Dict[str, Any]:
    """裁剪过长的数组字段，保留复盘核心口径与指标。"""
    out: Dict[str, Any] = {}
    for k, v in snap.items():
        if isinstance(v, list) and len(v) > 15:
            out[k] = v[:15]
            out[f"{k}_truncated_from"] = len(v)
        else:
            out[k] = v
    return out


def _handle_get_daily_market_review(
    args: Dict[str, Any], db: Session, _user_id: int
) -> Dict[str, Any]:
    raw_date = str(args.get("trade_date") or "").strip()[:10]
    if not raw_date:
        raw_date = date.today().isoformat()

    from backend_core.market_review.compute import get_review_snapshot

    snap = get_review_snapshot(db, raw_date)
    resolved_date = raw_date
    fallback_used = False
    if not snap:
        row = db.execute(
            text(
                """
                SELECT trade_date
                FROM market_daily_review
                WHERE trade_date <= :d
                ORDER BY trade_date DESC
                LIMIT 1
                """
            ),
            {"d": raw_date},
        ).first()
        if row and row[0]:
            resolved_date = str(row[0])[:10]
            snap = get_review_snapshot(db, resolved_date)
            fallback_used = resolved_date != raw_date

    if not snap:
        return {"error": f"暂无 {raw_date} 及之前的每日复盘快照"}

    return {
        "requested_trade_date": raw_date,
        "resolved_trade_date": resolved_date,
        "fallback_used": fallback_used,
        "snapshot": _trim_snapshot(snap),
    }


def get_review_tools() -> List[ToolDef]:
    return [
        ToolDef(
            name="get_daily_market_review",
            label="读取每日复盘快照",
            description="获取指定交易日（或最近可用交易日）的每日复盘结构化快照，包含量能 Vol、连板 CB/H、五项硬门槛、主线板块、启动观察、情绪周期与双曲线 Lo/Hi/Spread 及数据口径 limit_source。",
            parameters={
                "type": "object",
                "properties": {
                    "trade_date": {
                        "type": "string",
                        "description": "可选，交易日期 YYYY-MM-DD；不传则返回最新可用快照",
                    }
                },
            },
            handler=_handle_get_daily_market_review,
        )
    ]
