# -*- coding: utf-8 -*-
"""PG JSON 安全序列化工具（清理 NaN / Inf / date / numpy 标量）。"""

from __future__ import annotations

import math
from datetime import date, datetime
from typing import Any


def sanitize_for_pg_json(obj: Any) -> Any:
    if obj is None or isinstance(obj, (bool, str, int)):
        return obj
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {str(k): sanitize_for_pg_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [sanitize_for_pg_json(x) for x in obj]
    # 兼容 numpy 标量
    if hasattr(obj, "item") and callable(obj.item):
        try:
            return sanitize_for_pg_json(obj.item())
        except Exception:
            pass
    return str(obj)
