"""自研多策略信号与追溯查询工具。"""

from typing import Any, Dict, List
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from backend_api.agent.tools.registry import ToolDef, safe_int

# 与系统前端追溯页一一对应
_STRATEGY_TABLES = [
    ("GMS", "gms_signal_trace", "stock_gms_trace.html"),
    ("URT", "urt_signal_trace", "stock_urt_trace.html"),
    ("SBBR", "sbbr_signal_trace", "stock_sbbr_trace.html"),
    ("CSB", "csb_signal_trace", "stock_csb_trace.html"),
    ("SMC", "smc_strategy_signal_trace", "stock_smc_trace.html"),
    ("CUPB", "cupb_signal_trace", "stock_cupb_trace.html"),
    ("VSB", "volume_shrink_breakout_signal", "stock_vsb_trace.html"),
]


def _norm_code(raw: str) -> str:
    s = (raw or "").strip().upper()
    if "." in s:
        s = s.split(".", 1)[0]
    for prefix in ("SH", "SZ", "BJ", "HK"):
        if s.startswith(prefix) and s[len(prefix):].isdigit():
            s = s[len(prefix):]
            break
    return s


def _safe_latest_row(db: Session, table_name: str, code: str) -> Dict[str, Any] | None:
    insp = inspect(db.get_bind())
    if not insp.has_table(table_name):
        return None
    cols = {c["name"] for c in insp.get_columns(table_name)}
    code_col = "stock_code" if "stock_code" in cols else ("code" if "code" in cols else None)
    if not code_col:
        return None
    order_col = next(
        (c for c in ("trade_date", "signal_date", "date", "created_at", "id") if c in cols),
        None,
    )
    order_sql = f"ORDER BY {order_col} DESC" if order_col else ""
    row = db.execute(
        text(f'SELECT * FROM "{table_name}" WHERE "{code_col}" = :code {order_sql} LIMIT 1'),
        {"code": code},
    ).mappings().first()
    if not row:
        return None
    keep: Dict[str, Any] = {}
    for k, v in dict(row).items():
        if v is None or isinstance(v, (int, float, bool, str)):
            keep[k] = v
        else:
            keep[k] = str(v)[:32]
    # 控制字段数量避免上下文膨胀
    if len(keep) > 24:
        priority = [
            "stock_code",
            "code",
            "stock_name",
            "name",
            "trade_date",
            "signal_date",
            "date",
            "signal_type",
            "direction",
            "score",
            "total_score",
            "status",
            "phase_state",
            "action",
            "buy_signal",
            "risk_tags",
            "reason",
        ]
        slim = {k: keep[k] for k in priority if k in keep}
        for k, v in keep.items():
            if len(slim) >= 24:
                break
            slim.setdefault(k, v)
        return slim
    return keep


def _handle_get_stock_multi_strategy_signals(
    args: Dict[str, Any], db: Session, _user_id: int
) -> Dict[str, Any]:
    code = _norm_code(str(args.get("code") or ""))
    if not code:
        return {"error": "请提供股票代码"}

    results: List[Dict[str, Any]] = []
    for strategy_code, table_name, trace_page in _STRATEGY_TABLES:
        try:
            row = _safe_latest_row(db, table_name, code)
            results.append(
                {
                    "strategy": strategy_code,
                    "has_signal": row is not None,
                    "trace_url": f"{trace_page}?code={code}",
                    "latest_record": row,
                }
            )
        except Exception as exc:
            try:
                db.rollback()
            except Exception:
                pass
            results.append(
                {
                    "strategy": strategy_code,
                    "has_signal": False,
                    "trace_url": f"{trace_page}?code={code}",
                    "error": str(exc)[:120],
                }
            )

    hit_count = sum(1 for r in results if r.get("has_signal"))
    return {
        "code": code,
        "strategies_checked": len(results),
        "strategies_with_records": hit_count,
        "signals": results,
    }


def _handle_query_strategy_signals(
    args: Dict[str, Any], db: Session, _user_id: int
) -> Dict[str, Any]:
    strategy = str(args.get("strategy") or "").strip().upper()
    limit = safe_int(args.get("limit"), 15, 1, 30)
    mapping = {s: (t, p) for s, t, p in _STRATEGY_TABLES}
    if strategy not in mapping:
        return {
            "error": f"暂不支持策略 '{strategy}'",
            "supported_strategies": list(mapping.keys()),
        }

    table_name, trace_page = mapping[strategy]
    insp = inspect(db.get_bind())
    if not insp.has_table(table_name):
        return {"strategy": strategy, "error": f"数据表 {table_name} 不存在"}

    cols = {c["name"] for c in insp.get_columns(table_name)}
    order_col = next(
        (c for c in ("trade_date", "signal_date", "date", "created_at", "id") if c in cols),
        None,
    )
    order_sql = f'ORDER BY "{order_col}" DESC' if order_col else ""
    rows = db.execute(
        text(f'SELECT * FROM "{table_name}" {order_sql} LIMIT :lim'),
        {"lim": limit},
    ).mappings().all()

    items: List[Dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        slim: Dict[str, Any] = {}
        for k in (
            "stock_code",
            "code",
            "stock_name",
            "name",
            "trade_date",
            "signal_date",
            "date",
            "signal_type",
            "score",
            "total_score",
            "status",
            "phase_state",
            "risk_tags",
        ):
            if k in d and d[k] is not None:
                v = d[k]
                slim[k] = v if isinstance(v, (int, float, bool, str)) else str(v)[:32]
        code_val = slim.get("stock_code") or slim.get("code")
        if code_val:
            slim["trace_url"] = f"{trace_page}?code={code_val}"
        items.append(slim)

    return {
        "strategy": strategy,
        "table": table_name,
        "count": len(items),
        "items": items,
    }


def get_strategy_tools() -> List[ToolDef]:
    return [
        ToolDef(
            name="get_stock_multi_strategy_signals",
            label="汇总个股多策略信号",
            description="查询指定股票在 GMS、URT、SBBR（做小做底）、CSB（通道突破）、SMC、CUPB、VSB 等自研策略中的最新信号记录与追溯链接。",
            parameters={
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "股票代码，如 000001"}
                },
                "required": ["code"],
            },
            handler=_handle_get_stock_multi_strategy_signals,
        ),
        ToolDef(
            name="query_strategy_signals",
            label="查询指定策略最新信号列表",
            description="查询某一个自研策略最近产生的候选信号列表（支持 GMS/URT/SBBR/CSB/SMC/CUPB/VSB）。",
            parameters={
                "type": "object",
                "properties": {
                    "strategy": {
                        "type": "string",
                        "enum": ["GMS", "URT", "SBBR", "CSB", "SMC", "CUPB", "VSB"],
                        "description": "策略短码",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "返回条数，默认 15，最大 30",
                    },
                },
                "required": ["strategy"],
            },
            handler=_handle_query_strategy_signals,
        ),
    ]
