# -*- coding: utf-8 -*-
"""全策略统一垃圾股排雷过滤中间件（覆盖 GMS / VSB / URT / RPE / CSB / SMC / CUPB / SEPA / SBBR / PVFRS 等）。

支持统一查询参数：
- `exclude_trash`: `1/0/true/false`（缺省视为 `1` 开启）
- `trash_mode`: `hard`（默认：硬过滤直接剔除 + 保留标的打标） | `shadow`（仅打标不剔除） | `off`（关闭）

仅拦截选股列表类 GET 请求；出现任何异常自动 fail-open 放行原响应，绝不阻塞选股主流程。
"""

from __future__ import annotations

import json
import logging
from typing import Any, Callable, Dict, List, Optional, Tuple

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from backend_api.database import SessionLocal
from backend_core.analysis.trash_stock_filter import (
    TrashStockFilterConfig,
    apply_trash_stock_filter,
)

logger = logging.getLogger(__name__)

# 策略路径 → 默认排雷预设映射（未列出路径默认使用 standard；用户显式传 trash_preset 优先覆盖）
_STRATEGY_PRESET_MAP: Dict[str, str] = {
    "/api/screening/canslim": "strict",
    "/api/stock/sepa/screen": "strict",
}


def resolve_trash_preset(path: str, query_params: Any) -> str:
    """解析排雷预设：用户查询参数 trash_preset > 策略默认映射 > 全局默认 standard。"""
    raw = query_params.get("trash_preset")
    if raw is not None:
        p = str(raw).strip().lower()
        if p in ("standard", "strict"):
            return p
    norm_p = (path or "").rstrip("/")
    for prefix, preset in _STRATEGY_PRESET_MAP.items():
        if norm_p == prefix or norm_p.startswith(prefix + "/"):
            return preset
    return "standard"

# 不需要拦截的非选股列表子路径
_SCREENING_EXCLUDED_PREFIXES = (
    "/api/screening/pvfrs-params",
    "/api/screening/canslim/config",
    "/api/screening/trash-filter",
    "/api/screening/test-pvfrs",
    "/api/screening/vsb-signals/recalculate",
)

# 独立路由前缀下的选股列表接口
_EXTRA_SCREENING_PATHS = (
    "/api/stock/smc-strategy/screen",
    "/api/stock/cupb/signals",
    "/api/stock/sepa/screen",
)


def is_trash_filter_target(method: str, path: str) -> bool:
    """判定该请求是否属于需要统一垃圾股排雷的选股列表接口。"""
    if (method or "").upper() != "GET":
        return False
    p = (path or "").rstrip("/")
    if not p:
        return False
    for ex in _SCREENING_EXCLUDED_PREFIXES:
        if p == ex or p.startswith(ex + "/"):
            return False
    if p.startswith("/api/screening/"):
        return True
    return p in _EXTRA_SCREENING_PATHS


def parse_trash_mode(query_params: Any) -> str:
    """从查询参数解析 trash_mode（默认 hard）。"""
    raw_excl = query_params.get("exclude_trash")
    if raw_excl is not None:
        s = str(raw_excl).strip().lower()
        if s in ("0", "false", "no", "off", "n"):
            return "off"
    raw_mode = query_params.get("trash_mode")
    if raw_mode is not None:
        m = str(raw_mode).strip().lower()
        if m in ("hard", "shadow", "off"):
            return m
    return "hard"


def _detect_code_key(items: List[Dict[str, Any]]) -> Optional[str]:
    for sample in items[:5]:
        if not isinstance(sample, dict):
            continue
        for key in ("code", "stock_code", "symbol"):
            if sample.get(key) is not None and str(sample.get(key)).strip():
                return key
    return None


def _detect_name_key(items: List[Dict[str, Any]]) -> str:
    for sample in items[:5]:
        if not isinstance(sample, dict):
            continue
        for key in ("name", "stock_name"):
            if sample.get(key) is not None:
                return key
    return "name"


def _detect_price_key(items: List[Dict[str, Any]]) -> Optional[str]:
    for sample in items[:5]:
        if not isinstance(sample, dict):
            continue
        for key in ("current_price", "close", "close_price", "latest_price", "price"):
            if sample.get(key) is not None:
                return key
    return None


def _extract_asof_date(payload: Dict[str, Any], query_params: Any) -> Optional[str]:
    for k in ("trade_date", "search_date", "asof_date", "date"):
        v = query_params.get(k)
        if v:
            return str(v)[:10]
        v = payload.get(k)
        if v:
            return str(v)[:10]
    data = payload.get("data")
    if isinstance(data, dict):
        for k in ("trade_date", "search_date", "asof_date"):
            v = data.get(k)
            if v:
                return str(v)[:10]
    return None


def _filter_list_in_payload(
    payload: Dict[str, Any],
    items: List[Any],
    *,
    apply_fn: Callable[..., Tuple[List[Dict[str, Any]], Dict[str, Any]]],
    asof_date: Optional[str],
    mode: str,
) -> Optional[Tuple[List[Any], Dict[str, Any]]]:
    if not items or not isinstance(items[0], dict):
        return None
    code_key = _detect_code_key(items)  # type: ignore[arg-type]
    if not code_key:
        return None
    name_key = _detect_name_key(items)  # type: ignore[arg-type]
    price_key = _detect_price_key(items)  # type: ignore[arg-type]
    return apply_fn(
        items,
        code_key=code_key,
        name_key=name_key,
        price_key=price_key,
        asof_date=asof_date,
        mode=mode,
    )


def apply_trash_filter_to_payload(
    payload: Any,
    *,
    apply_fn: Callable[..., Tuple[List[Dict[str, Any]], Dict[str, Any]]],
    asof_date: Optional[str] = None,
    mode: str = "hard",
) -> Tuple[Any, Optional[Dict[str, Any]]]:
    """
    识别常见选股响应 JSON 结构并执行统一排雷：
    - {"data": [...]}
    - {"data": {"items": [...]}}  (CUPB 等)
    - {"data": {"rows": [...]}}   (SEPA 等)
    - {"data": {"signals": [...]}}
    - {"items": [...]} / {"rows": [...]} / {"signals": [...]}
    """
    if not isinstance(payload, dict) or mode == "off":
        return payload, None

    data = payload.get("data")
    stats: Optional[Dict[str, Any]] = None

    if isinstance(data, list):
        res = _filter_list_in_payload(payload, data, apply_fn=apply_fn, asof_date=asof_date, mode=mode)
        if res is not None:
            new_list, stats = res
            payload["data"] = new_list
            if isinstance(payload.get("total"), int):
                payload["total"] = len(new_list)
            if isinstance(payload.get("count"), int):
                payload["count"] = len(new_list)
            payload["trash_filter_stats"] = stats
            return payload, stats

    if isinstance(data, dict):
        for list_key in ("items", "rows", "signals", "stocks", "list"):
            candidate = data.get(list_key)
            if isinstance(candidate, list) and candidate:
                res = _filter_list_in_payload(
                    payload, candidate, apply_fn=apply_fn, asof_date=asof_date, mode=mode
                )
                if res is not None:
                    new_list, stats = res
                    data[list_key] = new_list
                    if isinstance(data.get("total"), int):
                        # 对于分页接口（如 CUPB）按剔除量扣减 total，避免负值
                        data["total"] = max(0, data["total"] - int(stats.get("blocked_count") or 0))
                    if isinstance(data.get("count"), int):
                        data["count"] = len(new_list)
                    data["trash_filter_stats"] = stats
                    payload["trash_filter_stats"] = stats
                    return payload, stats

    for list_key in ("items", "rows", "signals", "stocks", "list"):
        candidate = payload.get(list_key)
        if isinstance(candidate, list) and candidate:
            res = _filter_list_in_payload(
                payload, candidate, apply_fn=apply_fn, asof_date=asof_date, mode=mode
            )
            if res is not None:
                new_list, stats = res
                payload[list_key] = new_list
                if isinstance(payload.get("total"), int):
                    payload["total"] = max(0, payload["total"] - int(stats.get("blocked_count") or 0))
                if isinstance(payload.get("count"), int):
                    payload["count"] = len(new_list)
                payload["trash_filter_stats"] = stats
                return payload, stats

    return payload, None


class TrashStockFilterMiddleware(BaseHTTPMiddleware):
    """为全站选股策略 GET 接口统一接入垃圾股排雷查询参数与结果打标/硬过滤。"""

    async def dispatch(self, request: Request, call_next):
        if not is_trash_filter_target(request.method, request.url.path):
            return await call_next(request)

        mode = parse_trash_mode(request.query_params)
        if mode == "off":
            return await call_next(request)

        response = await call_next(request)
        if response.status_code != 200:
            return response
        content_type = (response.headers.get("content-type") or "").lower()
        if "application/json" not in content_type:
            return response

        try:
            body_chunks: List[bytes] = []
            async for chunk in response.body_iterator:
                if isinstance(chunk, str):
                    body_chunks.append(chunk.encode("utf-8"))
                else:
                    body_chunks.append(chunk)
            raw_body = b"".join(body_chunks)
            if not raw_body:
                return response
            payload = json.loads(raw_body.decode("utf-8"))
            if not isinstance(payload, dict) or payload.get("success") is False:
                return Response(
                    content=raw_body,
                    status_code=response.status_code,
                    headers={k: v for k, v in response.headers.items() if k.lower() != "content-length"},
                    media_type="application/json",
                )

            asof_date = _extract_asof_date(payload, request.query_params)
            preset = resolve_trash_preset(request.url.path, request.query_params)
            cfg = TrashStockFilterConfig.strict() if preset == "strict" else TrashStockFilterConfig.standard()
            db = SessionLocal()
            try:
                def _apply(items, **kwargs):
                    return apply_trash_stock_filter(db, items, config=cfg, **kwargs)

                new_payload, stats = apply_trash_filter_to_payload(
                    payload,
                    apply_fn=_apply,
                    asof_date=asof_date,
                    mode=mode,
                )
            finally:
                db.close()

            if stats is None:
                return Response(
                    content=raw_body,
                    status_code=response.status_code,
                    headers={k: v for k, v in response.headers.items() if k.lower() != "content-length"},
                    media_type="application/json",
                )

            stats["preset"] = preset
            new_bytes = json.dumps(new_payload, ensure_ascii=False, default=str).encode("utf-8")
            headers = {k: v for k, v in response.headers.items() if k.lower() != "content-length"}
            headers["X-Trash-Filter-Mode"] = mode
            headers["X-Trash-Filter-Preset"] = preset
            headers["X-Trash-Filter-Blocked"] = str(stats.get("blocked_count", 0))
            headers["X-Trash-Filter-Warned"] = str(stats.get("warned_count", 0))
            comp = stats.get("completeness_breakdown") or {}
            incomplete_cnt = int(comp.get("partial", 0)) + int(comp.get("minimal", 0)) + int(comp.get("error", 0))
            headers["X-Trash-Filter-Incomplete"] = str(incomplete_cnt)
            return Response(
                content=new_bytes,
                status_code=response.status_code,
                headers=headers,
                media_type="application/json",
            )
        except Exception as e:
            logger.warning("TrashStockFilterMiddleware fail-open on %s: %s", request.url.path, e)
            fallback = await call_next(request)
            fallback.headers["X-Trash-Filter-Degraded"] = "1"
            return fallback
