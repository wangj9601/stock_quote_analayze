# -*- coding: utf-8 -*-
"""同步编排：export / import 多模块（支持细粒度资源勾选 + 行情日期范围）。"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from backend_api.env_sync import expand_modules, needs_date_range, split_resources
from backend_api.env_sync.services.computed_data import (
    export_computed_results,
    import_computed_results,
    max_computed_sync_days,
)
from backend_api.env_sync.services.market_data import (
    export_adj_factors,
    export_board_data,
    export_fina_indicator,
    export_fund_flow,
    export_quotes,
    export_stock_basic,
    import_adj_factors,
    import_board_data,
    import_fina_indicator,
    import_fund_flow,
    import_quotes,
    import_stock_basic,
    max_adj_factor_sync_days,
    max_fina_sync_days,
    max_fund_flow_sync_days,
    max_quote_sync_days,
    validate_date_range,
)
from backend_api.env_sync.services.strategy_configs import (
    export_strategy_configs,
    import_strategy_configs,
)
from backend_api.env_sync.services.trade_observe import (
    export_trade_observe,
    import_trade_observe,
)
from backend_api.env_sync.services.permissions_resources import (
    export_permissions_resources,
    import_permissions_resources,
)
from backend_api.env_sync.services.user_accounts import (
    export_user_accounts,
    import_user_accounts,
)


def _env_label() -> str:
    return (os.getenv("ENVIRONMENT") or "unknown").strip() or "unknown"


def normalize_modules(modules: List[str] | None) -> List[str]:
    """兼容旧接口名：展开为细粒度资源列表。"""
    return expand_modules(modules)


def resolve_sync_date_range(
    modules: List[str] | None = None,
    *,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> Dict[str, Any]:
    """按所选模块校验日期（与 export 同一套上限），供 pull 预检与 export 共用。"""
    resources = expand_modules(modules)
    parts = split_resources(resources)
    has_quotes = bool(parts["quotes"])
    has_fund_flow = bool(parts["fund_flow"])
    has_computed = bool(parts["computed"])
    has_adj = bool(parts["adj_factors"])
    has_fina = bool(parts["fina"])

    # 行情/资金流/预计算复盘强制日期（默认跨度 366 天）；复权因子/财务指标日期可选（不填=全库）
    if has_quotes or has_fund_flow or has_computed:
        lim = max_quote_sync_days()
        if has_fund_flow:
            lim = max(lim, max_fund_flow_sync_days())
        if has_computed:
            lim = max(lim, max_computed_sync_days())
        labels = []
        if has_quotes:
            labels.append("行情")
        if has_fund_flow:
            labels.append("资金流")
        if has_computed:
            labels.append("预计算/复盘")
        return validate_date_range(
            start_date,
            end_date,
            require=True,
            max_days=lim,
            label="/".join(labels),
        )
    if has_adj or has_fina or start_date or end_date:
        # 复权与财务共用可选日期；跨度取更宽的上限，避免勾选财务时被复权上限误伤
        lim = max_adj_factor_sync_days()
        if has_fina:
            lim = max(lim, max_fina_sync_days())
        label = "财务指标" if has_fina and not has_adj else (
            "复权因子" if has_adj and not has_fina else "数据"
        )
        return validate_date_range(
            start_date,
            end_date,
            require=False,
            max_days=lim,
            label=label,
        )
    return validate_date_range(
        start_date,
        end_date,
        require=needs_date_range(resources),
    )


def export_modules(
    db: Session,
    modules: List[str] | None = None,
    *,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> Dict[str, Any]:
    resources = expand_modules(modules)
    parts = split_resources(resources)
    date_range = resolve_sync_date_range(
        resources, start_date=start_date, end_date=end_date
    )

    bundles: Dict[str, Any] = {}
    label = _env_label()

    def _stage(name: str, fn):
        try:
            return fn()
        except Exception as e:
            # 确保调用方可 rollback；附带阶段名便于排查
            raise RuntimeError(f"export 阶段 [{name}] 失败: {type(e).__name__}: {e}") from e

    if parts["strategy"]:
        bundles["strategy_configs"] = _stage(
            "strategy_configs",
            lambda: export_strategy_configs(
                db, env_label=label, tables=parts["strategy"]
            ),
        )
    if parts["observe"]:
        bundles["trade_observe"] = _stage(
            "trade_observe",
            lambda: export_trade_observe(
                db, env_label=label, tables=parts["observe"]
            ),
        )
    if parts["basic"]:
        bundles["stock_basic"] = _stage(
            "stock_basic",
            lambda: export_stock_basic(
                db, env_label=label, tables=set(parts["basic"])
            ),
        )
    if parts["board"]:
        bundles["board_data"] = _stage(
            "board_data",
            lambda: export_board_data(
                db, env_label=label, tables=set(parts["board"])
            ),
        )
    if parts["quotes"]:
        bundles["quotes"] = _stage(
            "quotes",
            lambda: export_quotes(
                db,
                start=date_range["start"],
                end=date_range["end"],
                tables=set(parts["quotes"]),
                env_label=label,
            ),
        )
    if parts["fund_flow"]:
        bundles["fund_flow"] = _stage(
            "fund_flow",
            lambda: export_fund_flow(
                db,
                start=date_range["start"],
                end=date_range["end"],
                tables=set(parts["fund_flow"]),
                env_label=label,
            ),
        )
    if parts["computed"]:
        bundles["computed_results"] = _stage(
            "computed_results",
            lambda: export_computed_results(
                db,
                start=date_range["start"],
                end=date_range["end"],
                tables=set(parts["computed"]),
                env_label=label,
            ),
        )
    if parts["adj_factors"]:
        adj_start = date_range["start"]
        adj_end = date_range["end"]
        bundles["adj_factors"] = _stage(
            "adj_factors",
            lambda: export_adj_factors(
                db,
                start=adj_start,
                end=adj_end,
                tables=set(parts["adj_factors"]),
                env_label=label,
            ),
        )
    if parts["fina"]:
        fina_start = date_range["start"]
        fina_end = date_range["end"]
        bundles["fina_indicator"] = _stage(
            "fina_indicator",
            lambda: export_fina_indicator(
                db,
                start=fina_start,
                end=fina_end,
                tables=set(parts["fina"]),
                env_label=label,
            ),
        )
    if parts["permissions"]:
        bundles["permissions_resources"] = _stage(
            "permissions_resources",
            lambda: export_permissions_resources(
                db, env_label=label, tables=parts["permissions"]
            ),
        )
    if parts["user_accounts"]:
        bundles["user_accounts"] = _stage(
            "user_accounts",
            lambda: export_user_accounts(
                db, env_label=label, tables=parts["user_accounts"]
            ),
        )

    out: Dict[str, Any] = {"success": True, "modules": resources, "bundles": bundles}
    if date_range["start"] and date_range["end"]:
        out["date_range"] = {
            "start_date": date_range["start"].isoformat(),
            "end_date": date_range["end"].isoformat(),
        }
    elif parts["adj_factors"] or parts["fina"]:
        # 复权/财务不填日期表示全库；has_adj 只存在于 resolve_sync_date_range，这里不能引用。
        out["date_range"] = {"mode": "full"}
    return out


def import_modules(
    db: Session,
    bundles: Dict[str, Any],
    *,
    modules: List[str] | None = None,
) -> Dict[str, Any]:
    """
    bundles: {
      strategy_configs|trade_observe|stock_basic|board_data|quotes|fund_flow|computed_results|adj_factors|fina_indicator|permissions_resources|user_accounts: SyncBundle
    }
    modules: 可选，限制导入细项；为空则导入包内全部 items。
    """
    results: Dict[str, Any] = {}
    selected = expand_modules(modules) if modules else None
    parts = split_resources(selected) if selected else None

    if "strategy_configs" in (bundles or {}):
        tables = parts["strategy"] if parts else None
        results["strategy_configs"] = import_strategy_configs(
            db, bundles["strategy_configs"], tables=tables
        )
    if "trade_observe" in (bundles or {}):
        tables = parts["observe"] if parts else None
        results["trade_observe"] = import_trade_observe(
            db, bundles["trade_observe"], tables=tables
        )
    if "stock_basic" in (bundles or {}):
        tables = set(parts["basic"]) if parts else None
        results["stock_basic"] = import_stock_basic(
            db, bundles["stock_basic"], tables=tables
        )
    if "board_data" in (bundles or {}):
        tables = set(parts["board"]) if parts else None
        results["board_data"] = import_board_data(
            db, bundles["board_data"], tables=tables
        )
    if "quotes" in (bundles or {}):
        tables = set(parts["quotes"]) if parts else None
        results["quotes"] = import_quotes(db, bundles["quotes"], tables=tables)
    if "fund_flow" in (bundles or {}):
        tables = set(parts["fund_flow"]) if parts else None
        results["fund_flow"] = import_fund_flow(
            db, bundles["fund_flow"], tables=tables
        )
    if "computed_results" in (bundles or {}):
        tables = set(parts["computed"]) if parts else None
        results["computed_results"] = import_computed_results(
            db, bundles["computed_results"], tables=tables
        )
    if "adj_factors" in (bundles or {}):
        tables = set(parts["adj_factors"]) if parts else None
        results["adj_factors"] = import_adj_factors(
            db, bundles["adj_factors"], tables=tables
        )
    if "fina_indicator" in (bundles or {}):
        tables = set(parts["fina"]) if parts else None
        results["fina_indicator"] = import_fina_indicator(
            db, bundles["fina_indicator"], tables=tables
        )
    if "permissions_resources" in (bundles or {}):
        tables = parts["permissions"] if parts else None
        results["permissions_resources"] = import_permissions_resources(
            db, bundles["permissions_resources"], tables=tables
        )
    if "user_accounts" in (bundles or {}):
        tables = parts["user_accounts"] if parts else None
        results["user_accounts"] = import_user_accounts(
            db, bundles["user_accounts"], tables=tables
        )
    return {"success": True, "results": results}
