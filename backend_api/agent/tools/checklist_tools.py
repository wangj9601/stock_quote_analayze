"""「分析结论 → 今日人工执行清单」数据聚合工具。"""

from datetime import date
from typing import Any, Dict, List
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend_api.agent.tools.registry import ToolDef


def _handle_get_daily_action_checklist(
    args: Dict[str, Any], db: Session, user_id: int
) -> Dict[str, Any]:
    raw_date = str(args.get("trade_date") or "").strip()[:10] or date.today().isoformat()

    # 1. 获取最新每日复盘环境（五项硬门槛 / 情绪周期）
    review_summary: Dict[str, Any] = {}
    try:
        from backend_core.market_review.compute import get_review_snapshot

        snap = get_review_snapshot(db, raw_date)
        resolved = raw_date
        if not snap:
            row = db.execute(
                text(
                    """
                    SELECT trade_date FROM market_daily_review
                    WHERE trade_date <= :d ORDER BY trade_date DESC LIMIT 1
                    """
                ),
                {"d": raw_date},
            ).first()
            if row and row[0]:
                resolved = str(row[0])[:10]
                snap = get_review_snapshot(db, resolved)
        if snap:
            review_summary = {
                "resolved_trade_date": resolved,
                "limit_source": snap.get("limit_source"),
                "emotion_season": snap.get("emotion_season") or snap.get("season"),
                "hard_gates": snap.get("hard_gates") or snap.get("gates"),
                "vol": snap.get("vol") or snap.get("volume_trillion"),
                "cb_count": snap.get("cb_count") or snap.get("cb"),
                "max_height": snap.get("max_height") or snap.get("h"),
            }
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass

    # 2. 获取当前用户自选股（最多 25 只）
    watchlist_items: List[Dict[str, Any]] = []
    try:
        wl_rows = db.execute(
            text(
                """
                SELECT stock_code, stock_name, group_name
                FROM watchlist
                WHERE user_id = :uid
                ORDER BY created_at DESC
                LIMIT 25
                """
            ),
            {"uid": user_id},
        ).mappings().all()
        watchlist_items = [dict(r) for r in wl_rows]
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass

    wl_codes = [str(w["stock_code"]) for w in watchlist_items if w.get("stock_code")]

    # 3. 检查自选股近期 SMC 结构事件
    smc_hits: List[Dict[str, Any]] = []
    if wl_codes:
        try:
            from backend_core.analysis.smc_events.storage import query_smc_events

            for code in wl_codes[:10]:
                res = query_smc_events(db, code_or_name=code, page_size=2)
                events = res.get("items") if isinstance(res, dict) else res
                if isinstance(events, list):
                    for ev in events:
                        smc_hits.append({"stock_code": code, "event": ev})
        except Exception:
            try:
                db.rollback()
            except Exception:
                pass

    return {
        "requested_date": raw_date,
        "market_regime": review_summary,
        "watchlist_count": len(watchlist_items),
        "watchlist_codes": watchlist_items[:20],
        "watchlist_smc_hits": smc_hits[:15],
        "reminder": "本清单仅用于盘前/盘中/盘后人工复核与风控检查，不包含任何自动下单指令。",
    }


def get_checklist_tools() -> List[ToolDef]:
    return [
        ToolDef(
            name="get_daily_action_checklist",
            label="聚合今日人工执行清单数据",
            description="聚合最新每日复盘环境（情绪周期、五项硬门槛、数据口径）、当前用户自选股列表及自选股近期 SMC 结构事件，用于生成「分析结论 → 今日人工执行与风控检查清单」。",
            parameters={
                "type": "object",
                "properties": {
                    "trade_date": {
                        "type": "string",
                        "description": "可选，日期 YYYY-MM-DD",
                    }
                },
            },
            handler=_handle_get_daily_action_checklist,
        )
    ]
