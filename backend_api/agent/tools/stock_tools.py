"""股票行情、支撑阻力与 SMC 结构事件只读工具。"""

from typing import Any, Dict, List
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend_api.agent.tools.registry import ToolDef, safe_int


def _norm_code(raw: str) -> str:
    s = (raw or "").strip().upper()
    if "." in s:
        s = s.split(".", 1)[0]
    for prefix in ("SH", "SZ", "BJ", "HK"):
        if s.startswith(prefix) and s[len(prefix):].isdigit():
            s = s[len(prefix):]
            break
    return s


def _handle_get_stock_quote(args: Dict[str, Any], db: Session, _user_id: int) -> Dict[str, Any]:
    code = _norm_code(str(args.get("code") or ""))
    if not code:
        return {"error": "请提供有效的股票代码或名称"}

    # 先按代码精确匹配基础信息与最新日线；若非纯数字则按名称模糊搜索
    if not code.isdigit():
        rows = db.execute(
            text(
                """
                SELECT code, name
                FROM stock_basic_info
                WHERE name ILIKE :kw
                LIMIT 5
                """
            ),
            {"kw": f"%{args.get('code', '').strip()}%"},
        ).mappings().all()
        if not rows:
            return {"error": f"未找到名称包含 '{args.get('code')}' 的股票"}
        if len(rows) > 1:
            return {
                "matched_candidates": [dict(r) for r in rows],
                "note": "匹配到多只股票，请确认具体代码后再查询。",
            }
        code = str(rows[0]["code"])

    basic = db.execute(
        text("SELECT code, name FROM stock_basic_info WHERE code = :code LIMIT 1"),
        {"code": code},
    ).mappings().first()

    # 读取最近 5 个交易日行情（historical_quotes）
    hist_rows = db.execute(
        text(
            """
            SELECT date, open, high, low, close, volume, amount, change_percent, turnover_rate
            FROM historical_quotes
            WHERE code = :code
            ORDER BY date DESC
            LIMIT 5
            """
        ),
        {"code": code},
    ).mappings().all()

    recent_bars: List[Dict[str, Any]] = []
    for r in hist_rows:
        recent_bars.append(
            {
                "date": str(r["date"])[:10] if r.get("date") is not None else None,
                "open": float(r["open"]) if r.get("open") is not None else None,
                "high": float(r["high"]) if r.get("high") is not None else None,
                "low": float(r["low"]) if r.get("low") is not None else None,
                "close": float(r["close"]) if r.get("close") is not None else None,
                "change_percent": float(r["change_percent"])
                if r.get("change_percent") is not None
                else None,
                "volume": float(r["volume"]) if r.get("volume") is not None else None,
                "amount": float(r["amount"]) if r.get("amount") is not None else None,
                "turnover_rate": float(r["turnover_rate"])
                if r.get("turnover_rate") is not None
                else None,
            }
        )

    return {
        "code": code,
        "name": basic["name"] if basic else None,
        "source": "historical_quotes",
        "latest_date": recent_bars[0]["date"] if recent_bars else None,
        "latest": recent_bars[0] if recent_bars else None,
        "recent_5_bars": recent_bars,
        "trace_url": f"stock.html?code={code}",
    }


def _handle_get_key_levels(args: Dict[str, Any], db: Session, _user_id: int) -> Dict[str, Any]:
    code = _norm_code(str(args.get("code") or ""))
    adj_type = str(args.get("adj_type") or "qfq").lower()
    if adj_type not in ("qfq", "none", "hfq"):
        adj_type = "qfq"
    if not code:
        return {"error": "请提供股票代码"}

    from backend_api.stock.stock_analysis_routes import _compute_levels_payload

    payload = _compute_levels_payload(
        db=db,
        code=code,
        adjust=adj_type,
    )
    if isinstance(payload, dict):
        payload.setdefault("requested_adj_type", adj_type)
        return payload
    return {"code": code, "adj_type": adj_type, "data": payload}


def _handle_get_smc_events(args: Dict[str, Any], db: Session, _user_id: int) -> Dict[str, Any]:
    code = _norm_code(str(args.get("code") or "")) or None
    limit = safe_int(args.get("limit"), 10, 1, 30)

    from backend_core.analysis.smc_events.storage import query_smc_events

    res = query_smc_events(db, code_or_name=code, page_size=limit)
    if isinstance(res, dict):
        return res
    return {"code": code, "events": res}


def get_stock_tools() -> List[ToolDef]:
    return [
        ToolDef(
            name="get_stock_quote",
            label="查询个股行情与近期 K 线",
            description="根据股票代码或名称查询基础信息与最近 5 个交易日日线行情（含涨跌幅、成交量、成交额、换手率）。",
            parameters={
                "type": "object",
                "properties": {
                    "code": {
                        "type": "string",
                        "description": "股票代码（如 000001、600519）或中文名称关键词",
                    }
                },
                "required": ["code"],
            },
            handler=_handle_get_stock_quote,
        ),
        ToolDef(
            name="get_key_levels",
            label="计算支撑位与阻力位",
            description="计算个股的关键支撑位、阻力位与相关参考区间，显式区分复权口径（默认前复权 qfq）。",
            parameters={
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "股票代码"},
                    "adj_type": {
                        "type": "string",
                        "enum": ["qfq", "none"],
                        "description": "复权口径，默认 qfq（前复权）",
                    },
                },
                "required": ["code"],
            },
            handler=_handle_get_key_levels,
        ),
        ToolDef(
            name="get_smc_events",
            label="查询 SMC 聪明钱结构事件",
            description="查询个股或全市场最近的 SMC 结构事件（BOS/CHoCH/OB/FVG 等）。",
            parameters={
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "可选，指定股票代码"},
                    "limit": {"type": "integer", "description": "返回条数，默认 10，最大 30"},
                },
            },
            handler=_handle_get_smc_events,
        ),
    ]
