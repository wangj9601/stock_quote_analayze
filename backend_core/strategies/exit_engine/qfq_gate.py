# -*- coding: utf-8 -*-
"""
L1 公共前复权（QFQ）fail-closed 门禁与点时前复权缩放器（Batch 4）。

目标：
- 将 RPE 已验证的 adj_factor fail-closed 机制下沉至多策略公共底座，供 GMS/URT/CSB/SBBR/RPE 共用；
- 当 strict=True 时，若锚点日或历史 bar 缺少复权因子则直接抛出 QFQGateError，绝不静默拿不复权价充数；
- 批量查询遵循低内存分块（默认 batch_size=250），适配阿里云 3.5GiB 无 Swap 生产环境。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Optional, Sequence

from sqlalchemy import bindparam, text

from backend_core.strategies.rpe.adj_factor_gate import (
    check_qfq_precompute_gate,
    latest_adj_factor_date,
    latest_quote_trade_date,
)

logger = logging.getLogger(__name__)


class QFQGateError(RuntimeError):
    """前复权 fail-closed 门禁拦截异常（缺复权因子或因子滞后于评估日）。"""


def check_public_qfq_gate(db, *, trade_date: str) -> Dict[str, Any]:
    """多策略公共前复权门禁检查：薄封装并统一返回结构。"""
    return check_qfq_precompute_gate(db, trade_date=trade_date)


def apply_qfq_to_bars(
    bars: Sequence[Dict[str, Any]],
    factor_by_date: Dict[str, float],
    *,
    asof_date: Optional[str] = None,
    strict: bool = True,
) -> List[Dict[str, Any]]:
    """对单只股票的历史日线 bar 序列执行点时前复权（Point-in-Time QFQ）。

    公式：``qfq_px[d] = raw_px[d] * (factor[d] / factor[anchor])``，其中 ``anchor`` 为
    ``asof_date``（若传入）或序列中最新一根 bar 的日期。
    """
    if not bars:
        return []
    ordered_dates = [str(b.get("date") or "")[:10] for b in bars]
    anchor_date = str(asof_date)[:10] if asof_date else max(d for d in ordered_dates if d)

    anchor_factor = _resolve_factor_on_or_before(factor_by_date, anchor_date)
    if anchor_factor is None or anchor_factor <= 0:
        if strict:
            raise QFQGateError(f"前复权门禁拦截：缺少锚点日 {anchor_date} 的有效复权因子")
        return [dict(b) for b in bars]

    out: List[Dict[str, Any]] = []
    for b in bars:
        dt = str(b.get("date") or "")[:10]
        f_dt = _resolve_factor_on_or_before(factor_by_date, dt)
        if f_dt is None or f_dt <= 0:
            if strict:
                raise QFQGateError(f"前复权门禁拦截：缺少交易日 {dt} 的有效复权因子")
            out.append(dict(b))
            continue
        ratio = float(f_dt) / float(anchor_factor)
        nb = dict(b)
        for col in ("open", "high", "low", "close", "pre_close"):
            val = nb.get(col)
            if val is not None and val != "":
                try:
                    nb[col] = round(float(val) * ratio, 6)
                except (TypeError, ValueError):
                    pass
        nb["qfq_ratio"] = round(ratio, 8)
        nb["price_adjust"] = "qfq"
        out.append(nb)
    return out


def _resolve_factor_on_or_before(factor_by_date: Dict[str, float], target_date: str) -> Optional[float]:
    """在 factor_by_date 中查找 <= target_date 的最近一条有效复权因子。"""
    if not factor_by_date or not target_date:
        return None
    if target_date in factor_by_date:
        val = factor_by_date[target_date]
        return float(val) if val is not None and float(val) > 0 else None
    candidates = [d for d in factor_by_date.keys() if d <= target_date]
    if not candidates:
        return None
    best_d = max(candidates)
    val = factor_by_date[best_d]
    return float(val) if val is not None and float(val) > 0 else None


def load_adj_factors_batched(
    db,
    codes: Iterable[str],
    *,
    start_date: str,
    end_date: str,
    batch_size: int = 250,
) -> Dict[str, Dict[str, float]]:
    """低内存分批读取 stock_adj_factor（字符串日期范围，适配阿里云 3.5GiB 内存约束）。"""
    code_list = sorted({str(c).strip() for c in codes if str(c).strip()})
    result: Dict[str, Dict[str, float]] = {}
    if not code_list:
        return result

    stmt = text(
        "SELECT code, trade_date::text AS td, adj_factor "
        "FROM stock_adj_factor "
        "WHERE code IN :codes AND trade_date::text >= :sd AND trade_date::text <= :ed "
        "ORDER BY code, trade_date"
    ).bindparams(bindparam("codes", expanding=True))

    step = max(1, int(batch_size or 250))
    for i in range(0, len(code_list), step):
        chunk = code_list[i : i + step]
        rows = db.execute(
            stmt,
            {"codes": chunk, "sd": str(start_date)[:10], "ed": str(end_date)[:10]},
        ).fetchall()
        for code, td, factor in rows:
            if factor is None:
                continue
            try:
                fv = float(factor)
            except (TypeError, ValueError):
                continue
            if fv > 0:
                result.setdefault(str(code), {})[str(td)[:10]] = fv
    return result


__all__ = [
    "QFQGateError",
    "apply_qfq_to_bars",
    "check_public_qfq_gate",
    "latest_adj_factor_date",
    "latest_quote_trade_date",
    "load_adj_factors_batched",
]
