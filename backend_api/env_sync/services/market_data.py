# -*- coding: utf-8 -*-
"""行情 / 股票基本信息 / 板块成分股 export·import。"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional, Sequence, Set

from sqlalchemy import String, cast, or_, text
from sqlalchemy.orm import Session

from backend_api.env_sync.bundle import (
    empty_result,
    json_safe,
    make_bundle,
    parse_date,
    parse_dt,
    table_exists,
)
from backend_api.env_sync.pg_bulk import is_postgresql, pg_copy_upsert_dicts
from backend_api.models import (
    HistoricalQuotes,
    HistoricalQuotesHK,
    StockAdjFactor,
    StockBasicInfo,
    StockBasicInfoHK,
    StockFinaIndicator,
    StockFundFlowDaily,
    StockFundFlowDailyHK,
    StockFundFlowEmDaily,
    StockMarginDaily,
)
from backend_api.utils.board_code_source import (
    DEFAULT_BOARD_CODE_SOURCE,
    normalize_board_code_source,
)

QUOTE_TABLES = ("historical_quotes", "historical_quotes_hk")
FUND_FLOW_TABLES = (
    "stock_fund_flow_daily",
    "stock_fund_flow_daily_hk",
    "stock_fund_flow_em_daily",
    "stock_margin_daily",
)
ADJ_FACTOR_TABLES = ("stock_adj_factor",)
FINA_TABLES = ("stock_fina_indicator",)
BASIC_TABLES = ("stock_basic_info", "stock_basic_info_hk", "hk_index_basic_info")
HK_INDEX_BASIC_FIELDS = ["code", "name", "english_name", "created_at", "updated_at"]
BOARD_TABLES = (
    "industry_board_basic_info",
    "industry_board_constituents",
    "concept_board_basic_info",
    "concept_board_constituents",
    "index_board_basic_info",
    "index_board_constituents",
)

DEFAULT_QUOTE_MAX_DAYS = 366
# 个股资金流日表体量接近日 K，默认与行情同跨度；可用 ENV_SYNC_FUND_FLOW_MAX_DAYS 覆盖
DEFAULT_FUND_FLOW_MAX_DAYS = 366
# 复权因子体积远小于日 K：默认约 11 年（>10 年），可用环境变量覆盖
DEFAULT_ADJ_FACTOR_MAX_DAYS = 4018
# 财务报告期跨度默认约 15 年
DEFAULT_FINA_MAX_DAYS = 5500
UPSERT_CHUNK = 800

CN_FUND_FLOW_FIELDS = [
    "code",
    "trade_date",
    "name",
    "inflow_amount",
    "outflow_amount",
    "net_amount",
    "turnover_amount",
    "change_percent",
    "turnover_rate",
    "current_price",
    "source",
    "created_at",
    "updated_at",
]

EM_FUND_FLOW_FIELDS = [
    "code",
    "trade_date",
    "main_net_inflow",
    "main_net_inflow_pct",
    "super_large_net_inflow",
    "super_large_net_inflow_pct",
    "large_net_inflow",
    "large_net_inflow_pct",
    "mid_net_inflow",
    "mid_net_inflow_pct",
    "small_net_inflow",
    "small_net_inflow_pct",
    "close_price",
    "change_percent",
    "source",
    "created_at",
    "updated_at",
]

HK_FUND_FLOW_FIELDS = [
    "code",
    "trade_date",
    "name",
    "inflow_amount",
    "outflow_amount",
    "net_amount",
    "turnover_amount",
    "change_percent",
    "turnover_rate",
    "current_price",
    "outer_volume",
    "inner_volume",
    "source",
    "created_at",
    "updated_at",
]

MARGIN_DAILY_FIELDS = [
    "code",
    "trade_date",
    "name",
    "rzye",
    "rzmre",
    "rzche",
    "rqye",
    "rqyl",
    "rqmcl",
    "rqchl",
    "rzrqye",
    "source",
    "created_at",
    "updated_at",
]

FINA_FIELDS = [
    "code",
    "end_date",
    "ann_date",
    "ts_code",
    "eps",
    "q_eps",
    "basic_eps_yoy",
    "dt_eps_yoy",
    "q_eps_yoy",
    "q_profit_yoy",
    "q_netprofit_yoy",
    "q_sales_yoy",
    "roe",
    "roe_waa",
    "update_time",
]


def max_quote_sync_days() -> int:
    import os

    try:
        return max(1, int(os.getenv("ENV_SYNC_QUOTE_MAX_DAYS") or DEFAULT_QUOTE_MAX_DAYS))
    except ValueError:
        return DEFAULT_QUOTE_MAX_DAYS


def max_fund_flow_sync_days() -> int:
    import os

    try:
        return max(
            1,
            int(os.getenv("ENV_SYNC_FUND_FLOW_MAX_DAYS") or DEFAULT_FUND_FLOW_MAX_DAYS),
        )
    except ValueError:
        return DEFAULT_FUND_FLOW_MAX_DAYS


def max_adj_factor_sync_days() -> int:
    import os

    try:
        return max(
            1,
            int(os.getenv("ENV_SYNC_ADJ_FACTOR_MAX_DAYS") or DEFAULT_ADJ_FACTOR_MAX_DAYS),
        )
    except ValueError:
        return DEFAULT_ADJ_FACTOR_MAX_DAYS


def max_fina_sync_days() -> int:
    import os

    try:
        return max(1, int(os.getenv("ENV_SYNC_FINA_MAX_DAYS") or DEFAULT_FINA_MAX_DAYS))
    except ValueError:
        return DEFAULT_FINA_MAX_DAYS


def validate_date_range(
    start_date: Optional[str],
    end_date: Optional[str],
    *,
    require: bool = False,
    max_days: Optional[int] = None,
    label: str = "数据",
) -> Dict[str, Optional[date]]:
    sd = parse_date(start_date)
    ed = parse_date(end_date)
    if require or sd or ed:
        if not sd or not ed:
            raise ValueError(
                f"同步{label}时必须指定 start_date 与 end_date（YYYY-MM-DD）"
            )
        if sd > ed:
            raise ValueError("start_date 不能晚于 end_date")
        span = (ed - sd).days + 1
        lim = max_quote_sync_days() if max_days is None else max(1, int(max_days))
        if span > lim:
            raise ValueError(
                f"{label}日期跨度 {span} 天超过上限 {lim} 天，请缩小范围后分批同步"
            )
    return {"start": sd, "end": ed}


def _row_dict(row: Any, fields: List[str]) -> Dict[str, Any]:
    return {f: json_safe(getattr(row, f, None)) for f in fields}


def export_stock_basic(db: Session, *, tables: Optional[Set[str]] = None, env_label: str = "local") -> Dict[str, Any]:
    items: Dict[str, Any] = {}
    want = tables or set(BASIC_TABLES)
    if "stock_basic_info" in want:
        fields = [
            "code",
            "name",
            "industry",
            "listing_date",
            "total_shares",
            "free_float_shares",
            "shares_updated_at",
            "collect_enabled",
        ]
        items["stock_basic_info"] = [
            _row_dict(r, fields) for r in db.query(StockBasicInfo).order_by(StockBasicInfo.code).all()
        ]
    if "stock_basic_info_hk" in want:
        fields = [
            "code",
            "name",
            "create_date",
            "industry",
            "listing_date",
            "total_shares",
            "free_float_shares",
            "shares_updated_at",
            "collect_enabled",
        ]
        items["stock_basic_info_hk"] = [
            _row_dict(r, fields) for r in db.query(StockBasicInfoHK).order_by(StockBasicInfoHK.code).all()
        ]
    if "hk_index_basic_info" in want:
        if table_exists(db, "hk_index_basic_info"):
            rows = db.execute(
                text(
                    f"SELECT {', '.join(HK_INDEX_BASIC_FIELDS)} "
                    f"FROM hk_index_basic_info ORDER BY code"
                )
            ).mappings().all()
            items["hk_index_basic_info"] = [json_safe(dict(r)) for r in rows]
        else:
            items["hk_index_basic_info"] = []
    return make_bundle(module="stock_basic", items=items, env_label=env_label)


def import_stock_basic(
    db: Session,
    bundle: Dict[str, Any],
    *,
    tables: Optional[Set[str]] = None,
) -> Dict[str, Any]:
    result = empty_result()
    items = (bundle or {}).get("items") or {}
    want = tables or set(BASIC_TABLES)

    def upsert_cn(rows: List[Dict]):
        for raw in rows:
            code = str(raw.get("code") or "").strip()
            if not code:
                result["skipped"] += 1
                continue
            try:
                with db.begin_nested():
                    existing = db.query(StockBasicInfo).filter(StockBasicInfo.code == code).first()
                    payload = {
                        "name": raw.get("name") or code,
                        "industry": raw.get("industry"),
                        "listing_date": raw.get("listing_date"),
                        "total_shares": raw.get("total_shares"),
                        "free_float_shares": raw.get("free_float_shares"),
                        "shares_updated_at": parse_dt(raw.get("shares_updated_at")),
                        "collect_enabled": raw.get("collect_enabled")
                        if raw.get("collect_enabled") is not None
                        else True,
                    }
                    if existing:
                        for k, v in payload.items():
                            setattr(existing, k, v)
                        result["updated"] += 1
                    else:
                        db.add(StockBasicInfo(code=code, **payload))
                        result["created"] += 1
            except Exception as e:
                result["errors"].append(f"stock_basic_info/{code}: {e}")

    def upsert_hk(rows: List[Dict]):
        for raw in rows:
            code = str(raw.get("code") or "").strip()
            if not code:
                result["skipped"] += 1
                continue
            try:
                with db.begin_nested():
                    existing = db.query(StockBasicInfoHK).filter(StockBasicInfoHK.code == code).first()
                    payload = {
                        "name": raw.get("name") or code,
                        "create_date": parse_dt(raw.get("create_date")),
                        "industry": raw.get("industry"),
                        "listing_date": raw.get("listing_date"),
                        "total_shares": raw.get("total_shares"),
                        "free_float_shares": raw.get("free_float_shares"),
                        "shares_updated_at": parse_dt(raw.get("shares_updated_at")),
                        "collect_enabled": raw.get("collect_enabled")
                        if raw.get("collect_enabled") is not None
                        else True,
                    }
                    if existing:
                        for k, v in payload.items():
                            setattr(existing, k, v)
                        result["updated"] += 1
                    else:
                        db.add(StockBasicInfoHK(code=code, **payload))
                        result["created"] += 1
            except Exception as e:
                result["errors"].append(f"stock_basic_info_hk/{code}: {e}")

    def upsert_hk_index_basic(rows: List[Dict]):
        if not rows:
            return
        if not table_exists(db, "hk_index_basic_info"):
            result["errors"].append("hk_index_basic_info: 目标库缺少表，请先执行迁移")
            return
        for raw in rows:
            code = str(raw.get("code") or "").strip()
            if not code:
                result["skipped"] += 1
                continue
            try:
                with db.begin_nested():
                    exists = db.execute(
                        text("SELECT 1 FROM hk_index_basic_info WHERE code = :c"),
                        {"c": code},
                    ).first()
                    params = {
                        "code": code,
                        "name": raw.get("name") or code,
                        "english_name": raw.get("english_name"),
                        "created_at": parse_dt(raw.get("created_at")),
                        "updated_at": parse_dt(raw.get("updated_at")) or datetime.now(),
                    }
                    if exists:
                        db.execute(
                            text(
                                "UPDATE hk_index_basic_info SET name=:name, english_name=:english_name, "
                                "created_at=:created_at, updated_at=:updated_at WHERE code=:code"
                            ),
                            params,
                        )
                        result["updated"] += 1
                    else:
                        db.execute(
                            text(
                                "INSERT INTO hk_index_basic_info (code, name, english_name, created_at, updated_at) "
                                "VALUES (:code, :name, :english_name, :created_at, :updated_at)"
                            ),
                            params,
                        )
                        result["created"] += 1
            except Exception as e:
                result["errors"].append(f"hk_index_basic_info/{code}: {e}")

    if is_postgresql(db):
        if "stock_basic_info" in want:
            raw_rows = items.get("stock_basic_info") or []
            prepared_cn: List[Dict[str, Any]] = []
            for raw in raw_rows:
                code = str(raw.get("code") or "").strip()
                if not code:
                    result["skipped"] += 1
                    continue
                prepared_cn.append(
                    {
                        "code": code,
                        "name": raw.get("name") or code,
                        "industry": raw.get("industry"),
                        "listing_date": parse_date(raw.get("listing_date")),
                        "total_shares": raw.get("total_shares"),
                        "free_float_shares": raw.get("free_float_shares"),
                        "shares_updated_at": parse_dt(raw.get("shares_updated_at")),
                        "collect_enabled": raw.get("collect_enabled")
                        if raw.get("collect_enabled") is not None
                        else True,
                    }
                )
            pg_copy_upsert_dicts(
                db,
                table="stock_basic_info",
                fields=[
                    "code",
                    "name",
                    "industry",
                    "listing_date",
                    "total_shares",
                    "free_float_shares",
                    "shares_updated_at",
                    "collect_enabled",
                ],
                conflict_cols=["code"],
                rows=prepared_cn,
                result=result,
                fallback_fn=upsert_cn,
            )
        if "stock_basic_info_hk" in want:
            raw_rows = items.get("stock_basic_info_hk") or []
            prepared_hk: List[Dict[str, Any]] = []
            for raw in raw_rows:
                code = str(raw.get("code") or "").strip()
                if not code:
                    result["skipped"] += 1
                    continue
                prepared_hk.append(
                    {
                        "code": code,
                        "name": raw.get("name") or code,
                        "create_date": parse_dt(raw.get("create_date")),
                        "industry": raw.get("industry"),
                        "listing_date": parse_date(raw.get("listing_date")),
                        "total_shares": raw.get("total_shares"),
                        "free_float_shares": raw.get("free_float_shares"),
                        "shares_updated_at": parse_dt(raw.get("shares_updated_at")),
                        "collect_enabled": raw.get("collect_enabled")
                        if raw.get("collect_enabled") is not None
                        else True,
                    }
                )
            pg_copy_upsert_dicts(
                db,
                table="stock_basic_info_hk",
                fields=[
                    "code",
                    "name",
                    "create_date",
                    "industry",
                    "listing_date",
                    "total_shares",
                    "free_float_shares",
                    "shares_updated_at",
                    "collect_enabled",
                ],
                conflict_cols=["code"],
                rows=prepared_hk,
                result=result,
                fallback_fn=upsert_hk,
            )
        if "hk_index_basic_info" in want:
            raw_rows = items.get("hk_index_basic_info") or []
            prepared_idx: List[Dict[str, Any]] = []
            for raw in raw_rows:
                code = str(raw.get("code") or "").strip()
                if not code:
                    result["skipped"] += 1
                    continue
                prepared_idx.append(
                    {
                        "code": code,
                        "name": raw.get("name") or code,
                        "english_name": raw.get("english_name"),
                        "created_at": parse_dt(raw.get("created_at")),
                        "updated_at": parse_dt(raw.get("updated_at")) or datetime.now(),
                    }
                )
            pg_copy_upsert_dicts(
                db,
                table="hk_index_basic_info",
                fields=HK_INDEX_BASIC_FIELDS,
                conflict_cols=["code"],
                rows=prepared_idx,
                result=result,
                fallback_fn=upsert_hk_index_basic,
            )
        return result

    if "stock_basic_info" in want:
        upsert_cn(items.get("stock_basic_info") or [])
    if "stock_basic_info_hk" in want:
        upsert_hk(items.get("stock_basic_info_hk") or [])
    if "hk_index_basic_info" in want:
        upsert_hk_index_basic(items.get("hk_index_basic_info") or [])
    db.commit()
    return result


_BOARD_BASIC_PREFERRED = (
    "board_code",
    "board_name",
    "create_date",
    "trade_observe_flag",
    "frontend_visible_flag",
    "board_code_source",
)
_BOARD_CONSTITUENT_PREFERRED = (
    "board_code",
    "stock_code",
    "stock_name",
    "updated_at",
)


def _rollback_session(db: Session) -> None:
    """PostgreSQL 上一条 SQL 失败后事务即 aborted，必须 rollback 才能继续查下一张表。"""
    try:
        db.rollback()
    except Exception:
        pass


def _note_export_error(items: Dict[str, Any], label: str, exc: BaseException) -> None:
    items[label] = []
    items.setdefault("_errors", []).append(f"{label} export: {exc}")


def _information_schema_columns(conn, table_name: str) -> Optional[Set[str]]:
    """None 表示目录查询本身失败（SQLite 无 information_schema，或事务已 aborted）。"""
    try:
        rows = conn.execute(
            text(
                """
                SELECT column_name FROM information_schema.columns
                WHERE table_schema='public' AND table_name=:t
                """
            ),
            {"t": table_name},
        )
        return {r[0] for r in rows}
    except Exception:
        return None


def _columns_or_preferred(db: Session, table_name: str, preferred: Sequence[str]) -> List[str]:
    existing = _information_schema_columns(db.connection(), table_name)
    if existing is None:
        # 失败的目录查询会把 PostgreSQL / SQLite 事务打废，先清掉再决定回退列。
        _rollback_session(db)
        existing = _information_schema_columns(db.connection(), table_name)
        if existing is None:
            _rollback_session(db)
    if not existing:
        return list(preferred)
    return [c for c in preferred if c in existing]


def _board_basic_cols(db: Session, *, table_name: str = "industry_board_basic_info") -> List[str]:
    # 兼容不同迁移阶段的列。SQLite 无 information_schema 时回退全列（须含 board_code_source）。
    return _columns_or_preferred(db, table_name, _BOARD_BASIC_PREFERRED)


def _constituent_select_cols(db: Session, table_name: str) -> List[str]:
    return _columns_or_preferred(db, table_name, _BOARD_CONSTITUENT_PREFERRED)


def _resolve_board_source_for_sync(raw: Any) -> str:
    """同步写入用：有值则规范化，空值默认同花顺（避免 NULL 被 UI 显示成东方财富 LEGACY）。"""
    return normalize_board_code_source(
        (raw or {}).get("board_code_source") if isinstance(raw, dict) else raw
    ) or DEFAULT_BOARD_CODE_SOURCE


def export_board_data(db: Session, *, tables: Optional[Set[str]] = None, env_label: str = "local") -> Dict[str, Any]:
    items: Dict[str, Any] = {}
    want = tables or set(BOARD_TABLES)

    def fetch_all(sql: str) -> List[Dict[str, Any]]:
        rows = db.execute(text(sql)).mappings().all()
        return [json_safe(dict(r)) for r in rows]

    def export_basic(table: str) -> None:
        try:
            cols = _board_basic_cols(db, table_name=table)
            if not cols:
                raise RuntimeError("没有可导出的列")
            col_sql = ", ".join(cols)
            items[table] = fetch_all(
                f"SELECT {col_sql} FROM {table} ORDER BY board_code"
            )
        except Exception as e:
            # 不 rollback 的话，PostgreSQL 会把后续成分股查询打成
            # InFailedSqlTransaction，整单异步导出直接 failed。
            _rollback_session(db)
            _note_export_error(items, table, e)

    def export_constituents(table: str) -> None:
        if not table_exists(db, table):
            _note_export_error(items, table, "表不存在，已跳过")
            return
        try:
            cols = _constituent_select_cols(db, table)
            if "board_code" not in cols or "stock_code" not in cols:
                raise RuntimeError("缺少主键列 board_code/stock_code")
            order_cols = [c for c in ("board_code", "stock_code") if c in cols]
            items[table] = fetch_all(
                f"SELECT {', '.join(cols)} FROM {table} ORDER BY {', '.join(order_cols)}"
            )
        except Exception as e:
            _rollback_session(db)
            msg = str(e).lower().replace(" ", "")
            if "aborted" in msg or "infailedsqltransaction" in msg:
                try:
                    cols = _constituent_select_cols(db, table)
                    order_cols = [c for c in ("board_code", "stock_code") if c in cols]
                    items[table] = fetch_all(
                        f"SELECT {', '.join(cols)} FROM {table} ORDER BY {', '.join(order_cols)}"
                    )
                    return
                except Exception as retry_exc:
                    _rollback_session(db)
                    e = retry_exc
            raise RuntimeError(f"{table} export: {e}") from e

    # board basic via raw SQL (no ORM)
    if "industry_board_basic_info" in want:
        export_basic("industry_board_basic_info")
    if "concept_board_basic_info" in want:
        export_basic("concept_board_basic_info")
    if "index_board_basic_info" in want:
        export_basic("index_board_basic_info")

    if "industry_board_constituents" in want:
        export_constituents("industry_board_constituents")
    if "concept_board_constituents" in want:
        export_constituents("concept_board_constituents")
    if "index_board_constituents" in want:
        export_constituents("index_board_constituents")

    bundle = make_bundle(module="board_data", items={k: v for k, v in items.items() if not k.startswith("_")}, env_label=env_label)
    if items.get("_errors"):
        bundle["export_warnings"] = items["_errors"]
    return bundle


def import_board_data(
    db: Session,
    bundle: Dict[str, Any],
    *,
    tables: Optional[Set[str]] = None,
) -> Dict[str, Any]:
    result = empty_result()
    items = (bundle or {}).get("items") or {}
    want = tables or set(BOARD_TABLES)

    bind = db.get_bind()
    dialect = getattr(getattr(bind, "dialect", None), "name", "") or ""
    use_pg_bulk = dialect == "postgresql"

    def upsert_basic_row(table: str, rows: List[Dict]):
        for raw in rows:
            code = str(raw.get("board_code") or "").strip()
            if not code:
                result["skipped"] += 1
                continue
            name = raw.get("board_name")
            trade_flag = bool(raw.get("trade_observe_flag") or False)
            visible = raw.get("frontend_visible_flag")
            if visible is None:
                visible = True
            # 本地有 tonghuashun 必须写入；空值用默认同花顺，避免 NULL→UI 显示「东方财富」
            source = _resolve_board_source_for_sync(raw)
            try:
                with db.begin_nested():
                    try:
                        db.execute(
                            text(
                                f"""
                                INSERT INTO {table} (
                                    board_code, board_name, trade_observe_flag,
                                    frontend_visible_flag, board_code_source
                                )
                                VALUES (
                                    :board_code, :board_name, :trade_observe_flag,
                                    :frontend_visible_flag, :board_code_source
                                )
                                ON CONFLICT (board_code) DO UPDATE SET
                                  board_name = EXCLUDED.board_name,
                                  trade_observe_flag = EXCLUDED.trade_observe_flag,
                                  frontend_visible_flag = EXCLUDED.frontend_visible_flag,
                                  board_code_source = EXCLUDED.board_code_source
                                """
                            ),
                            {
                                "board_code": code,
                                "board_name": name,
                                "trade_observe_flag": trade_flag,
                                "frontend_visible_flag": bool(visible),
                                "board_code_source": source,
                            },
                        )
                    except Exception:
                        # 缺可选列时退回核心字段 + 尽力写 source
                        db.execute(
                            text(
                                f"""
                                INSERT INTO {table} (board_code, board_name, trade_observe_flag)
                                VALUES (:board_code, :board_name, :trade_observe_flag)
                                ON CONFLICT (board_code) DO UPDATE SET
                                  board_name = EXCLUDED.board_name,
                                  trade_observe_flag = EXCLUDED.trade_observe_flag
                                """
                            ),
                            {
                                "board_code": code,
                                "board_name": name,
                                "trade_observe_flag": trade_flag,
                            },
                        )
                        try:
                            db.execute(
                                text(
                                    f"""
                                    UPDATE {table}
                                    SET frontend_visible_flag = :v,
                                        board_code_source = :s
                                    WHERE board_code = :c
                                    """
                                ),
                                {"v": bool(visible), "s": source, "c": code},
                            )
                        except Exception:
                            try:
                                db.execute(
                                    text(
                                        f"UPDATE {table} SET board_code_source = :s WHERE board_code = :c"
                                    ),
                                    {"s": source, "c": code},
                                )
                            except Exception:
                                pass
                    result["updated"] += 1
            except Exception as e:
                try:
                    with db.begin_nested():
                        exists = db.execute(
                            text(f"SELECT 1 FROM {table} WHERE board_code = :c"),
                            {"c": code},
                        ).first()
                        if exists:
                            try:
                                db.execute(
                                    text(
                                        f"UPDATE {table} SET board_name=:n, trade_observe_flag=:f, "
                                        f"board_code_source=:s WHERE board_code=:c"
                                    ),
                                    {"n": name, "f": trade_flag, "s": source, "c": code},
                                )
                            except Exception:
                                db.execute(
                                    text(
                                        f"UPDATE {table} SET board_name=:n, trade_observe_flag=:f WHERE board_code=:c"
                                    ),
                                    {"n": name, "f": trade_flag, "c": code},
                                )
                            result["updated"] += 1
                        else:
                            try:
                                db.execute(
                                    text(
                                        f"INSERT INTO {table} (board_code, board_name, trade_observe_flag, board_code_source) "
                                        f"VALUES (:c,:n,:f,:s)"
                                    ),
                                    {"c": code, "n": name, "f": trade_flag, "s": source},
                                )
                            except Exception:
                                db.execute(
                                    text(
                                        f"INSERT INTO {table} (board_code, board_name, trade_observe_flag) "
                                        f"VALUES (:c,:n,:f)"
                                    ),
                                    {"c": code, "n": name, "f": trade_flag},
                                )
                            result["created"] += 1
                except Exception as e2:
                    result["errors"].append(f"{table}/{code}: {e2 or e}")

    def upsert_const_row(table: str, rows: List[Dict]):
        for raw in rows:
            bc = str(raw.get("board_code") or "").strip()
            sc = str(raw.get("stock_code") or "").strip()
            if not bc or not sc:
                result["skipped"] += 1
                continue
            try:
                with db.begin_nested():
                    sn = raw.get("stock_name")
                    ua = parse_dt(raw.get("updated_at")) or datetime.now()
                    exists = db.execute(
                        text(
                            f"SELECT 1 FROM {table} WHERE board_code=:b AND stock_code=:s"
                        ),
                        {"b": bc, "s": sc},
                    ).first()
                    if exists:
                        db.execute(
                            text(
                                f"UPDATE {table} SET stock_name=:n, updated_at=:u "
                                f"WHERE board_code=:b AND stock_code=:s"
                            ),
                            {"n": sn, "u": ua, "b": bc, "s": sc},
                        )
                        result["updated"] += 1
                    else:
                        db.execute(
                            text(
                                f"INSERT INTO {table} (board_code, stock_code, stock_name, updated_at) "
                                f"VALUES (:b,:s,:n,:u)"
                            ),
                            {"b": bc, "s": sc, "n": sn, "u": ua},
                        )
                        result["created"] += 1
            except Exception as e:
                result["errors"].append(f"{table}/{bc}/{sc}: {e}")

    def upsert_basic_pg_bulk(table: str, rows: List[Dict]):
        prepared: List[Dict[str, Any]] = []
        raw_kept: List[Dict] = []
        for raw in rows:
            code = str(raw.get("board_code") or "").strip()
            if not code:
                result["skipped"] += 1
                continue
            visible = raw.get("frontend_visible_flag")
            if visible is None:
                visible = True
            prepared.append(
                {
                    "board_code": code,
                    "board_name": raw.get("board_name"),
                    "trade_observe_flag": bool(raw.get("trade_observe_flag") or False),
                    "frontend_visible_flag": bool(visible),
                    "board_code_source": _resolve_board_source_for_sync(raw),
                }
            )
            raw_kept.append(raw)
        if not prepared:
            return
        pg_copy_upsert_dicts(
            db,
            table=table,
            fields=[
                "board_code",
                "board_name",
                "trade_observe_flag",
                "frontend_visible_flag",
                "board_code_source",
            ],
            conflict_cols=["board_code"],
            rows=prepared,
            result=result,
            fallback_fn=lambda chunk_rows: upsert_basic_row(table, chunk_rows),
        )

    def upsert_const_pg_bulk_safe(table: str, rows: List[Dict]):
        prepared: List[Dict[str, Any]] = []
        for raw in rows:
            bc = str(raw.get("board_code") or "").strip()
            sc = str(raw.get("stock_code") or "").strip()
            if not bc or not sc:
                result["skipped"] += 1
                continue
            prepared.append(
                {
                    "board_code": bc,
                    "stock_code": sc,
                    "stock_name": raw.get("stock_name"),
                    "updated_at": parse_dt(raw.get("updated_at")) or datetime.now(),
                }
            )
        if not prepared:
            return
        pg_copy_upsert_dicts(
            db,
            table=table,
            fields=["board_code", "stock_code", "stock_name", "updated_at"],
            conflict_cols=["board_code", "stock_code"],
            rows=prepared,
            result=result,
            fallback_fn=lambda chunk_rows: upsert_const_row(table, chunk_rows),
        )

    if use_pg_bulk:
        if "industry_board_basic_info" in want:
            upsert_basic_pg_bulk(
                "industry_board_basic_info", items.get("industry_board_basic_info") or []
            )
        if "concept_board_basic_info" in want:
            upsert_basic_pg_bulk(
                "concept_board_basic_info", items.get("concept_board_basic_info") or []
            )
        if "index_board_basic_info" in want:
            upsert_basic_pg_bulk(
                "index_board_basic_info", items.get("index_board_basic_info") or []
            )
        if "industry_board_constituents" in want:
            upsert_const_pg_bulk_safe(
                "industry_board_constituents", items.get("industry_board_constituents") or []
            )
        if "concept_board_constituents" in want:
            upsert_const_pg_bulk_safe(
                "concept_board_constituents", items.get("concept_board_constituents") or []
            )
        if "index_board_constituents" in want:
            upsert_const_pg_bulk_safe(
                "index_board_constituents", items.get("index_board_constituents") or []
            )
    else:
        if "industry_board_basic_info" in want:
            upsert_basic_row(
                "industry_board_basic_info", items.get("industry_board_basic_info") or []
            )
        if "concept_board_basic_info" in want:
            upsert_basic_row(
                "concept_board_basic_info", items.get("concept_board_basic_info") or []
            )
        if "index_board_basic_info" in want:
            upsert_basic_row(
                "index_board_basic_info", items.get("index_board_basic_info") or []
            )
        if "industry_board_constituents" in want:
            upsert_const_row(
                "industry_board_constituents", items.get("industry_board_constituents") or []
            )
        if "concept_board_constituents" in want:
            upsert_const_row(
                "concept_board_constituents", items.get("concept_board_constituents") or []
            )
        if "index_board_constituents" in want:
            upsert_const_row(
                "index_board_constituents", items.get("index_board_constituents") or []
            )
        db.commit()
    return result


BOARD_BASIC_ITEM_KEYS = (
    "industry_board_basic_info",
    "concept_board_basic_info",
    "index_board_basic_info",
)
BOARD_CONST_ITEM_KEYS = (
    "industry_board_constituents",
    "concept_board_constituents",
    "index_board_constituents",
)


def iter_board_data_push_chunks(
    bundle: Dict[str, Any],
    *,
    chunk_rows: int,
) -> List[Dict[str, Any]]:
    """将 board_data 按成分股行数切开；基础信息随首个分块一起推送。"""
    chunk_rows = max(1, int(chunk_rows))
    items = (bundle or {}).get("items") or {}
    base = {k: v for k, v in bundle.items() if k != "items"}

    basic_items = {
        k: list(items.get(k) or [])
        for k in BOARD_BASIC_ITEM_KEYS
        if (items.get(k) or [])
    }

    const_parts: List[tuple] = []
    for key in BOARD_CONST_ITEM_KEYS:
        rows = list(items.get(key) or [])
        if not rows:
            continue
        for i in range(0, len(rows), chunk_rows):
            const_parts.append((key, rows[i : i + chunk_rows], i, len(rows)))

    if not const_parts:
        if not basic_items and not any(items.get(k) for k in BOARD_TABLES):
            return [bundle]
        part = dict(base)
        part["items"] = dict(basic_items) if basic_items else dict(items)
        return [part]

    out: List[Dict[str, Any]] = []
    for idx, (key, rows, offset, total) in enumerate(const_parts):
        part = dict(base)
        part_items: Dict[str, Any] = {key: rows}
        if idx == 0 and basic_items:
            part_items = {**basic_items, **part_items}
        part["items"] = part_items
        part["chunk"] = {
            "table": key,
            "offset": offset,
            "size": len(rows),
            "total": total,
            "part": idx + 1,
            "parts": len(const_parts),
        }
        out.append(part)
    return out


CN_QUOTE_FIELDS = [
    "code",
    "ts_code",
    "name",
    "market",
    "date",
    "open",
    "close",
    "high",
    "low",
    "pre_close",
    "volume",
    "amount",
    "amplitude",
    "change_percent",
    "change",
    "turnover_rate",
    "collected_source",
    "collected_date",
    "cumulative_change_percent",
    "five_day_change_percent",
    "ten_day_change_percent",
    "thirty_day_change_percent",
    "sixty_day_change_percent",
    "remarks",
]

HK_QUOTE_FIELDS = [
    "code",
    "ts_code",
    "name",
    "english_name",
    "date",
    "open",
    "high",
    "low",
    "close",
    "pre_close",
    "volume",
    "amount",
    "change_amount",
    "amplitude",
    "turnover_rate",
    "change_percent",
    "five_day_change_percent",
    "ten_day_change_percent",
    "sixty_day_change_percent",
    "thirty_day_change_percent",
]


def export_quotes(
    db: Session,
    *,
    start: date,
    end: date,
    tables: Optional[Set[str]] = None,
    env_label: str = "local",
) -> Dict[str, Any]:
    want = tables or set(QUOTE_TABLES)
    items: Dict[str, Any] = {}
    meta = {"start_date": start.isoformat(), "end_date": end.isoformat()}
    # A股 historical_quotes.date 在生产 PG 常为 TEXT；ORM 标 Date 时直接与 date 比较会生成
    # `text >= date` 报错。统一 CAST 成字符串再按 YYYY-MM-DD 字典序比较（与 URT/GMS 一致）。
    sd, ed = start.isoformat(), end.isoformat()
    cn_date_text = cast(HistoricalQuotes.date, String)

    if "historical_quotes" in want:
        q = (
            db.query(HistoricalQuotes)
            .filter(cn_date_text >= sd, cn_date_text <= ed)
            .order_by(cn_date_text, HistoricalQuotes.code)
        )
        items["historical_quotes"] = [_row_dict(r, CN_QUOTE_FIELDS) for r in q.all()]

    if "historical_quotes_hk" in want:
        # 港股 date 为 TEXT，按 YYYY-MM-DD 字符串区间即可
        q = (
            db.query(HistoricalQuotesHK)
            .filter(HistoricalQuotesHK.date >= sd, HistoricalQuotesHK.date <= ed)
            .order_by(HistoricalQuotesHK.date, HistoricalQuotesHK.code)
        )
        items["historical_quotes_hk"] = [_row_dict(r, HK_QUOTE_FIELDS) for r in q.all()]

    bundle = make_bundle(module="quotes", items=items, env_label=env_label)
    bundle["date_range"] = meta
    return bundle


def import_quotes(
    db: Session,
    bundle: Dict[str, Any],
    *,
    tables: Optional[Set[str]] = None,
) -> Dict[str, Any]:
    result = empty_result()
    items = (bundle or {}).get("items") or {}
    want = tables or set(QUOTE_TABLES)

    def upsert_cn(rows: List[Dict]):
        for raw in rows:
            code = str(raw.get("code") or "").strip()
            d = parse_date(raw.get("date"))
            if not code or not d:
                result["skipped"] += 1
                continue
            d_key = d.isoformat()
            try:
                with db.begin_nested():
                    existing = (
                        db.query(HistoricalQuotes)
                        .filter(
                            HistoricalQuotes.code == code,
                            cast(HistoricalQuotes.date, String) == d_key,
                        )
                        .first()
                    )
                    payload = {f: raw.get(f) for f in CN_QUOTE_FIELDS if f not in ("code", "date")}
                    payload["collected_date"] = parse_dt(raw.get("collected_date"))
                    if existing:
                        for k, v in payload.items():
                            setattr(existing, k, v)
                        result["updated"] += 1
                    else:
                        db.add(HistoricalQuotes(code=code, date=d, **payload))
                        result["created"] += 1
            except Exception as e:
                result["errors"].append(f"historical_quotes/{code}/{d_key}: {e}")

    def upsert_hk(rows: List[Dict]):
        for raw in rows:
            code = str(raw.get("code") or "").strip()
            d = str(raw.get("date") or "").strip()[:10]
            if not code or not d:
                result["skipped"] += 1
                continue
            try:
                with db.begin_nested():
                    existing = (
                        db.query(HistoricalQuotesHK)
                        .filter(HistoricalQuotesHK.code == code, HistoricalQuotesHK.date == d)
                        .first()
                    )
                    payload = {f: raw.get(f) for f in HK_QUOTE_FIELDS if f not in ("code", "date")}
                    if existing:
                        for k, v in payload.items():
                            setattr(existing, k, v)
                        result["updated"] += 1
                    else:
                        db.add(HistoricalQuotesHK(code=code, date=d, **payload))
                        result["created"] += 1
            except Exception as e:
                result["errors"].append(f"historical_quotes_hk/{code}/{d}: {e}")

    def upsert_hk_index_basic(rows: List[Dict]):
        if not rows:
            return
        if not table_exists(db, "hk_index_basic_info"):
            result["errors"].append("hk_index_basic_info: 目标库缺少表，请先执行迁移")
            return
        for raw in rows:
            code = str(raw.get("code") or "").strip()
            if not code:
                result["skipped"] += 1
                continue
            try:
                with db.begin_nested():
                    exists = db.execute(
                        text("SELECT 1 FROM hk_index_basic_info WHERE code = :c"),
                        {"c": code},
                    ).first()
                    params = {
                        "code": code,
                        "name": raw.get("name") or code,
                        "english_name": raw.get("english_name"),
                        "created_at": parse_dt(raw.get("created_at")),
                        "updated_at": parse_dt(raw.get("updated_at")) or datetime.now(),
                    }
                    if exists:
                        db.execute(
                            text(
                                "UPDATE hk_index_basic_info SET name=:name, english_name=:english_name, "
                                "created_at=:created_at, updated_at=:updated_at WHERE code=:code"
                            ),
                            params,
                        )
                        result["updated"] += 1
                    else:
                        db.execute(
                            text(
                                "INSERT INTO hk_index_basic_info (code, name, english_name, created_at, updated_at) "
                                "VALUES (:code, :name, :english_name, :created_at, :updated_at)"
                            ),
                            params,
                        )
                        result["created"] += 1
            except Exception as e:
                result["errors"].append(f"hk_index_basic_info/{code}: {e}")

    if is_postgresql(db):
        if "historical_quotes" in want:
            prepared_cn: List[Dict[str, Any]] = []
            for raw in items.get("historical_quotes") or []:
                code = str(raw.get("code") or "").strip()
                d = parse_date(raw.get("date"))
                if not code or not d:
                    result["skipped"] += 1
                    continue
                row = {f: raw.get(f) for f in CN_QUOTE_FIELDS}
                row["code"] = code
                row["date"] = d.isoformat()
                row["collected_date"] = parse_dt(raw.get("collected_date"))
                prepared_cn.append(row)
            pg_copy_upsert_dicts(
                db,
                table="historical_quotes",
                fields=CN_QUOTE_FIELDS,
                conflict_cols=["code", "date"],
                rows=prepared_cn,
                result=result,
                fallback_fn=upsert_cn,
            )
        if "historical_quotes_hk" in want:
            prepared_hk: List[Dict[str, Any]] = []
            for raw in items.get("historical_quotes_hk") or []:
                code = str(raw.get("code") or "").strip()
                d = str(raw.get("date") or "").strip()[:10]
                if not code or not d:
                    result["skipped"] += 1
                    continue
                row = {f: raw.get(f) for f in HK_QUOTE_FIELDS}
                row["code"] = code
                row["date"] = d
                prepared_hk.append(row)
            pg_copy_upsert_dicts(
                db,
                table="historical_quotes_hk",
                fields=HK_QUOTE_FIELDS,
                conflict_cols=["code", "date"],
                rows=prepared_hk,
                result=result,
                fallback_fn=upsert_hk,
            )
        return result

    if "historical_quotes" in want:
        upsert_cn(items.get("historical_quotes") or [])
    if "historical_quotes_hk" in want:
        upsert_hk(items.get("historical_quotes_hk") or [])
    db.commit()
    return result


ADJ_FACTOR_FIELDS = [
    "code",
    "trade_date",
    "source",
    "adj_factor",
    "updated_at",
]


def export_adj_factors(
    db: Session,
    *,
    start: Optional[date] = None,
    end: Optional[date] = None,
    tables: Optional[Set[str]] = None,
    env_label: str = "local",
) -> Dict[str, Any]:
    """导出复权因子。

    - start/end 均给定：按 trade_date 闭区间过滤
    - 均未给定：全表导出
    """
    want = tables or set(ADJ_FACTOR_TABLES)
    items: Dict[str, Any] = {}
    use_range = start is not None and end is not None
    meta: Dict[str, Any] = {
        "mode": "range" if use_range else "full",
    }
    if use_range:
        meta["start_date"] = start.isoformat()
        meta["end_date"] = end.isoformat()

    if "stock_adj_factor" in want:
        q = db.query(StockAdjFactor)
        if use_range:
            q = q.filter(
                StockAdjFactor.trade_date >= start,
                StockAdjFactor.trade_date <= end,
            )
        q = q.order_by(
            StockAdjFactor.trade_date,
            StockAdjFactor.code,
            StockAdjFactor.source,
        )
        items["stock_adj_factor"] = [_row_dict(r, ADJ_FACTOR_FIELDS) for r in q.all()]

    bundle = make_bundle(module="adj_factors", items=items, env_label=env_label)
    bundle["date_range"] = meta
    return bundle


def _prepare_adj_factor_rows(
    raw_rows: List[Dict],
    result: Dict[str, Any],
) -> List[Dict[str, Any]]:
    prepared: List[Dict[str, Any]] = []
    for raw in raw_rows:
        code = str(raw.get("code") or "").strip()
        d = parse_date(raw.get("trade_date"))
        source = str(raw.get("source") or "").strip()
        adj = raw.get("adj_factor")
        if not code or not d or not source or adj is None:
            result["skipped"] += 1
            continue
        try:
            adj_f = float(adj)
        except (TypeError, ValueError):
            result["skipped"] += 1
            continue
        prepared.append(
            {
                "code": code,
                "trade_date": d,
                "source": source,
                "adj_factor": adj_f,
                "updated_at": parse_dt(raw.get("updated_at")) or datetime.now(),
            }
        )
    return prepared


def _import_adj_factors_orm(
    db: Session,
    prepared: List[Dict[str, Any]],
    result: Dict[str, Any],
) -> None:
    """SQLite / 小数据量：逐行 upsert，便于统计 created/updated。"""
    for row in prepared:
        code, d, source = row["code"], row["trade_date"], row["source"]
        try:
            with db.begin_nested():
                existing = (
                    db.query(StockAdjFactor)
                    .filter(
                        StockAdjFactor.code == code,
                        StockAdjFactor.trade_date == d,
                        StockAdjFactor.source == source,
                    )
                    .first()
                )
                if existing:
                    existing.adj_factor = row["adj_factor"]
                    existing.updated_at = row["updated_at"]
                    result["updated"] += 1
                else:
                    db.add(StockAdjFactor(**row))
                    result["created"] += 1
        except Exception as e:
            result["errors"].append(
                f"stock_adj_factor/{code}/{d.isoformat()}/{source}: {e}"
            )


def _import_adj_factors_pg_bulk(
    db: Session,
    prepared: List[Dict[str, Any]],
    result: Dict[str, Any],
) -> None:
    """PostgreSQL 原生 COPY -> TEMP TABLE -> INSERT ON CONFLICT DO UPDATE。"""
    pg_copy_upsert_dicts(
        db,
        table="stock_adj_factor",
        fields=["code", "trade_date", "adj_factor", "source", "updated_at"],
        conflict_cols=["code", "trade_date", "source"],
        rows=prepared,
        result=result,
        fallback_fn=lambda chunk: _import_adj_factors_orm(db, chunk, result),
    )


def import_adj_factors(
    db: Session,
    bundle: Dict[str, Any],
    *,
    tables: Optional[Set[str]] = None,
) -> Dict[str, Any]:
    result = empty_result()
    items = (bundle or {}).get("items") or {}
    want = tables or set(ADJ_FACTOR_TABLES)

    if "stock_adj_factor" not in want:
        return result

    prepared = _prepare_adj_factor_rows(items.get("stock_adj_factor") or [], result)
    if not prepared:
        return result

    bind = db.get_bind()
    dialect = getattr(getattr(bind, "dialect", None), "name", "") or ""
    if dialect == "postgresql":
        _import_adj_factors_pg_bulk(db, prepared, result)
    else:
        _import_adj_factors_orm(db, prepared, result)
        db.commit()
    return result


def iter_adj_factor_push_chunks(
    bundle: Dict[str, Any],
    *,
    chunk_rows: int,
) -> List[Dict[str, Any]]:
    """将 adj_factors bundle 按行数切开，供 Push 分多次 POST，避免生产 502/413。"""
    chunk_rows = max(1, int(chunk_rows))
    items = (bundle or {}).get("items") or {}
    rows = list(items.get("stock_adj_factor") or [])
    if len(rows) <= chunk_rows:
        return [bundle]
    base = {k: v for k, v in bundle.items() if k != "items"}
    out: List[Dict[str, Any]] = []
    total = len(rows)
    for i in range(0, total, chunk_rows):
        part = dict(base)
        part["items"] = {"stock_adj_factor": rows[i : i + chunk_rows]}
        part["chunk"] = {
            "offset": i,
            "size": min(chunk_rows, total - i),
            "total": total,
        }
        out.append(part)
    return out


def _ymd(d: Optional[date]) -> Optional[str]:
    if not d:
        return None
    return d.strftime("%Y%m%d")


def export_fina_indicator(
    db: Session,
    *,
    start: Optional[date] = None,
    end: Optional[date] = None,
    tables: Optional[Set[str]] = None,
    env_label: str = "local",
) -> Dict[str, Any]:
    """导出 stock_fina_indicator；日期可选。

    - 未传日期：全库导出（mode=full）
    - 传入日期区间：按公告日 ann_date（YYYYMMDD）或入库更新时间 update_time 落在区间内做增量过滤，
      避免将交易日历日误套到报告期 end_date 导致查空或误拖全库。
    """
    items: Dict[str, Any] = {}
    want = tables or set(FINA_TABLES)
    use_range = bool(start and end)
    start_ymd = _ymd(start)
    end_ymd = _ymd(end)
    meta: Dict[str, Any] = (
        {
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "filter": "ann_date_or_update_time",
        }
        if use_range
        else {"mode": "full"}
    )

    if "stock_fina_indicator" in want:
        q = db.query(StockFinaIndicator)
        if use_range and start_ymd and end_ymd and start and end:
            start_dt = datetime.combine(start, datetime.min.time())
            end_dt = datetime.combine(end, datetime.max.time())
            q = q.filter(
                or_(
                    (StockFinaIndicator.ann_date >= start_ymd)
                    & (StockFinaIndicator.ann_date <= end_ymd),
                    (StockFinaIndicator.update_time >= start_dt)
                    & (StockFinaIndicator.update_time <= end_dt),
                )
            )
        q = q.order_by(StockFinaIndicator.code, StockFinaIndicator.end_date)
        items["stock_fina_indicator"] = [_row_dict(r, FINA_FIELDS) for r in q.all()]

    bundle = make_bundle(module="fina_indicator", items=items, env_label=env_label)
    bundle["date_range"] = meta
    return bundle


def _prepare_fina_rows(
    raw_rows: List[Dict],
    result: Dict[str, Any],
) -> List[Dict[str, Any]]:
    prepared: List[Dict[str, Any]] = []
    for raw in raw_rows:
        code = str(raw.get("code") or "").strip()
        end_date = str(raw.get("end_date") or "").strip()
        if not code or not end_date or len(end_date) != 8:
            result["skipped"] += 1
            continue

        def _f(key: str) -> Optional[float]:
            v = raw.get(key)
            if v is None or v == "":
                return None
            try:
                return float(v)
            except (TypeError, ValueError):
                return None

        prepared.append(
            {
                "code": code,
                "end_date": end_date,
                "ann_date": (str(raw.get("ann_date") or "").strip() or None),
                "ts_code": (str(raw.get("ts_code") or "").strip() or None),
                "eps": _f("eps"),
                "q_eps": _f("q_eps"),
                "basic_eps_yoy": _f("basic_eps_yoy"),
                "dt_eps_yoy": _f("dt_eps_yoy"),
                "q_eps_yoy": _f("q_eps_yoy"),
                "q_profit_yoy": _f("q_profit_yoy"),
                "q_netprofit_yoy": _f("q_netprofit_yoy"),
                "q_sales_yoy": _f("q_sales_yoy"),
                "roe": _f("roe"),
                "roe_waa": _f("roe_waa"),
                "update_time": parse_dt(raw.get("update_time")) or datetime.now(),
            }
        )
    return prepared


def _import_fina_orm(
    db: Session,
    prepared: List[Dict[str, Any]],
    result: Dict[str, Any],
) -> None:
    for row in prepared:
        code, end_date = row["code"], row["end_date"]
        try:
            with db.begin_nested():
                existing = (
                    db.query(StockFinaIndicator)
                    .filter(
                        StockFinaIndicator.code == code,
                        StockFinaIndicator.end_date == end_date,
                    )
                    .first()
                )
                payload = {k: v for k, v in row.items() if k not in ("code", "end_date")}
                if existing:
                    for k, v in payload.items():
                        setattr(existing, k, v)
                    result["updated"] += 1
                else:
                    db.add(StockFinaIndicator(**row))
                    result["created"] += 1
        except Exception as e:
            result["errors"].append(f"stock_fina_indicator/{code}/{end_date}: {e}")


def _import_fina_pg_bulk(
    db: Session,
    prepared: List[Dict[str, Any]],
    result: Dict[str, Any],
) -> None:
    pg_copy_upsert_dicts(
        db,
        table="stock_fina_indicator",
        fields=FINA_FIELDS,
        conflict_cols=["code", "end_date"],
        rows=prepared,
        result=result,
        fallback_fn=lambda chunk: _import_fina_orm(db, chunk, result),
    )


def import_fina_indicator(
    db: Session,
    bundle: Dict[str, Any],
    *,
    tables: Optional[Set[str]] = None,
) -> Dict[str, Any]:
    result = empty_result()
    items = (bundle or {}).get("items") or {}
    want = tables or set(FINA_TABLES)

    if "stock_fina_indicator" not in want:
        return result

    prepared = _prepare_fina_rows(items.get("stock_fina_indicator") or [], result)
    if not prepared:
        return result

    bind = db.get_bind()
    dialect = getattr(getattr(bind, "dialect", None), "name", "") or ""
    if dialect == "postgresql":
        _import_fina_pg_bulk(db, prepared, result)
    else:
        _import_fina_orm(db, prepared, result)
        db.commit()
    return result


def iter_fina_indicator_push_chunks(
    bundle: Dict[str, Any],
    *,
    chunk_rows: int,
) -> List[Dict[str, Any]]:
    """将 fina_indicator bundle 按行数切开，供 Push 分多次 POST。"""
    chunk_rows = max(1, int(chunk_rows))
    items = (bundle or {}).get("items") or {}
    rows = list(items.get("stock_fina_indicator") or [])
    if len(rows) <= chunk_rows:
        return [bundle]
    base = {k: v for k, v in bundle.items() if k != "items"}
    out: List[Dict[str, Any]] = []
    total = len(rows)
    for i in range(0, total, chunk_rows):
        part = dict(base)
        part["items"] = {"stock_fina_indicator": rows[i : i + chunk_rows]}
        part["chunk"] = {
            "offset": i,
            "size": min(chunk_rows, total - i),
            "total": total,
        }
        out.append(part)
    return out


def export_fund_flow(
    db: Session,
    *,
    start: date,
    end: date,
    tables: Optional[Set[str]] = None,
    env_label: str = "local",
) -> Dict[str, Any]:
    """导出个股资金流日表（A股/港股）与两融日明细；trade_date 为 YYYY-MM-DD 字符串。"""
    want = tables or set(FUND_FLOW_TABLES)
    items: Dict[str, Any] = {}
    sd, ed = start.isoformat(), end.isoformat()
    meta = {"start_date": sd, "end_date": ed}

    if "stock_fund_flow_daily" in want:
        q = (
            db.query(StockFundFlowDaily)
            .filter(
                StockFundFlowDaily.trade_date >= sd,
                StockFundFlowDaily.trade_date <= ed,
            )
            .order_by(StockFundFlowDaily.trade_date, StockFundFlowDaily.code)
        )
        items["stock_fund_flow_daily"] = [
            _row_dict(r, CN_FUND_FLOW_FIELDS) for r in q.all()
        ]

    if "stock_fund_flow_daily_hk" in want:
        q = (
            db.query(StockFundFlowDailyHK)
            .filter(
                StockFundFlowDailyHK.trade_date >= sd,
                StockFundFlowDailyHK.trade_date <= ed,
            )
            .order_by(StockFundFlowDailyHK.trade_date, StockFundFlowDailyHK.code)
        )
        items["stock_fund_flow_daily_hk"] = [
            _row_dict(r, HK_FUND_FLOW_FIELDS) for r in q.all()
        ]

    if "stock_fund_flow_em_daily" in want:
        q = (
            db.query(StockFundFlowEmDaily)
            .filter(
                StockFundFlowEmDaily.trade_date >= sd,
                StockFundFlowEmDaily.trade_date <= ed,
            )
            .order_by(StockFundFlowEmDaily.trade_date, StockFundFlowEmDaily.code)
        )
        items["stock_fund_flow_em_daily"] = [
            _row_dict(r, EM_FUND_FLOW_FIELDS) for r in q.all()
        ]

    if "stock_margin_daily" in want:
        q = (
            db.query(StockMarginDaily)
            .filter(
                StockMarginDaily.trade_date >= sd,
                StockMarginDaily.trade_date <= ed,
            )
            .order_by(StockMarginDaily.trade_date, StockMarginDaily.code)
        )
        items["stock_margin_daily"] = [
            _row_dict(r, MARGIN_DAILY_FIELDS) for r in q.all()
        ]

    bundle = make_bundle(module="fund_flow", items=items, env_label=env_label)
    bundle["date_range"] = meta
    return bundle


def _prepare_margin_daily_rows(
    raw_rows: List[Dict],
    result: Dict[str, Any],
    *,
    table: str = "stock_margin_daily",
) -> List[Dict[str, Any]]:
    prepared: List[Dict[str, Any]] = []
    float_keys = [
        "rzye",
        "rzmre",
        "rzche",
        "rqye",
        "rqyl",
        "rqmcl",
        "rqchl",
        "rzrqye",
    ]
    for raw in raw_rows:
        code = str(raw.get("code") or "").strip()
        trade_date = str(raw.get("trade_date") or "").strip()[:10]
        if not code or not trade_date:
            result["skipped"] += 1
            continue

        def _f(key: str) -> Optional[float]:
            v = raw.get(key)
            if v is None or v == "":
                return None
            try:
                return float(v)
            except (TypeError, ValueError):
                return None

        row: Dict[str, Any] = {
            "code": code,
            "trade_date": trade_date,
            "name": (str(raw.get("name") or "").strip() or None),
            "source": (str(raw.get("source") or "").strip() or "tushare"),
            "created_at": parse_dt(raw.get("created_at")),
            "updated_at": parse_dt(raw.get("updated_at")),
        }
        for k in float_keys:
            row[k] = _f(k)
        prepared.append({k: row.get(k) for k in MARGIN_DAILY_FIELDS})
    return prepared


def _prepare_em_fund_flow_rows(
    raw_rows: List[Dict],
    result: Dict[str, Any],
    *,
    table: str = "stock_fund_flow_em_daily",
) -> List[Dict[str, Any]]:
    prepared: List[Dict[str, Any]] = []
    float_keys = [
        "main_net_inflow",
        "main_net_inflow_pct",
        "super_large_net_inflow",
        "super_large_net_inflow_pct",
        "large_net_inflow",
        "large_net_inflow_pct",
        "mid_net_inflow",
        "mid_net_inflow_pct",
        "small_net_inflow",
        "small_net_inflow_pct",
        "close_price",
        "change_percent",
    ]
    for raw in raw_rows:
        code = str(raw.get("code") or "").strip()
        trade_date = str(raw.get("trade_date") or "").strip()[:10]
        if not code or not trade_date:
            result["skipped"] += 1
            continue

        def _f(key: str) -> Optional[float]:
            v = raw.get(key)
            if v is None or v == "":
                return None
            try:
                return float(v)
            except (TypeError, ValueError):
                return None

        row: Dict[str, Any] = {
            "code": code,
            "trade_date": trade_date,
            "source": (str(raw.get("source") or "").strip() or "em"),
            "created_at": parse_dt(raw.get("created_at")),
            "updated_at": parse_dt(raw.get("updated_at")),
        }
        for k in float_keys:
            row[k] = _f(k)
        prepared.append({k: row.get(k) for k in EM_FUND_FLOW_FIELDS})
    return prepared


def _prepare_fund_flow_rows(
    raw_rows: List[Dict],
    fields: List[str],
    result: Dict[str, Any],
    *,
    table: str,
) -> List[Dict[str, Any]]:
    prepared: List[Dict[str, Any]] = []
    for raw in raw_rows:
        code = str(raw.get("code") or "").strip()
        trade_date = str(raw.get("trade_date") or "").strip()[:10]
        if not code or not trade_date:
            result["skipped"] += 1
            continue

        def _f(key: str) -> Optional[float]:
            v = raw.get(key)
            if v is None or v == "":
                return None
            try:
                return float(v)
            except (TypeError, ValueError):
                return None

        row: Dict[str, Any] = {
            "code": code,
            "trade_date": trade_date,
            "name": (str(raw.get("name") or "").strip() or None),
            "inflow_amount": _f("inflow_amount"),
            "outflow_amount": _f("outflow_amount"),
            "net_amount": _f("net_amount"),
            "turnover_amount": _f("turnover_amount"),
            "change_percent": _f("change_percent"),
            "turnover_rate": _f("turnover_rate"),
            "current_price": _f("current_price"),
            "source": (str(raw.get("source") or "").strip() or None),
            "created_at": parse_dt(raw.get("created_at")),
            "updated_at": parse_dt(raw.get("updated_at")),
        }
        if "outer_volume" in fields:
            row["outer_volume"] = _f("outer_volume")
            row["inner_volume"] = _f("inner_volume")
        # 仅保留目标字段，避免多余键
        prepared.append({k: row.get(k) for k in fields})
    return prepared


def _import_fund_flow_orm(
    db: Session,
    model: Any,
    prepared: List[Dict[str, Any]],
    result: Dict[str, Any],
    *,
    table: str,
) -> None:
    for row in prepared:
        code, trade_date = row["code"], row["trade_date"]
        try:
            with db.begin_nested():
                existing = (
                    db.query(model)
                    .filter(model.code == code, model.trade_date == trade_date)
                    .first()
                )
                payload = {
                    k: v for k, v in row.items() if k not in ("code", "trade_date")
                }
                if existing:
                    for k, v in payload.items():
                        setattr(existing, k, v)
                    result["updated"] += 1
                else:
                    db.add(model(**row))
                    result["created"] += 1
        except Exception as e:
            result["errors"].append(f"{table}/{code}/{trade_date}: {e}")


def _import_fund_flow_pg_bulk(
    db: Session,
    prepared: List[Dict[str, Any]],
    fields: List[str],
    result: Dict[str, Any],
    *,
    table: str,
    model: Any,
) -> None:
    pg_copy_upsert_dicts(
        db,
        table=table,
        fields=fields,
        conflict_cols=["code", "trade_date"],
        rows=prepared,
        result=result,
        fallback_fn=lambda chunk: _import_fund_flow_orm(db, model, chunk, result, table=table),
    )


def import_fund_flow(
    db: Session,
    bundle: Dict[str, Any],
    *,
    tables: Optional[Set[str]] = None,
) -> Dict[str, Any]:
    result = empty_result()
    items = (bundle or {}).get("items") or {}
    want = tables or set(FUND_FLOW_TABLES)

    bind = db.get_bind()
    dialect = getattr(getattr(bind, "dialect", None), "name", "") or ""
    is_pg = dialect == "postgresql"

    if "stock_fund_flow_daily" in want:
        prepared = _prepare_fund_flow_rows(
            items.get("stock_fund_flow_daily") or [],
            CN_FUND_FLOW_FIELDS,
            result,
            table="stock_fund_flow_daily",
        )
        if prepared:
            if is_pg:
                _import_fund_flow_pg_bulk(
                    db,
                    prepared,
                    CN_FUND_FLOW_FIELDS,
                    result,
                    table="stock_fund_flow_daily",
                    model=StockFundFlowDaily,
                )
            else:
                _import_fund_flow_orm(
                    db, StockFundFlowDaily, prepared, result, table="stock_fund_flow_daily"
                )
                db.commit()

    if "stock_fund_flow_daily_hk" in want:
        prepared = _prepare_fund_flow_rows(
            items.get("stock_fund_flow_daily_hk") or [],
            HK_FUND_FLOW_FIELDS,
            result,
            table="stock_fund_flow_daily_hk",
        )
        if prepared:
            if is_pg:
                _import_fund_flow_pg_bulk(
                    db,
                    prepared,
                    HK_FUND_FLOW_FIELDS,
                    result,
                    table="stock_fund_flow_daily_hk",
                    model=StockFundFlowDailyHK,
                )
            else:
                _import_fund_flow_orm(
                    db,
                    StockFundFlowDailyHK,
                    prepared,
                    result,
                    table="stock_fund_flow_daily_hk",
                )
                db.commit()

    if "stock_fund_flow_em_daily" in want:
        prepared = _prepare_em_fund_flow_rows(
            items.get("stock_fund_flow_em_daily") or [],
            result,
            table="stock_fund_flow_em_daily",
        )
        if prepared:
            if is_pg:
                _import_fund_flow_pg_bulk(
                    db,
                    prepared,
                    EM_FUND_FLOW_FIELDS,
                    result,
                    table="stock_fund_flow_em_daily",
                    model=StockFundFlowEmDaily,
                )
            else:
                _import_fund_flow_orm(
                    db,
                    StockFundFlowEmDaily,
                    prepared,
                    result,
                    table="stock_fund_flow_em_daily",
                )
                db.commit()

    if "stock_margin_daily" in want:
        prepared = _prepare_margin_daily_rows(
            items.get("stock_margin_daily") or [],
            result,
            table="stock_margin_daily",
        )
        if prepared:
            if is_pg:
                _import_fund_flow_pg_bulk(
                    db,
                    prepared,
                    MARGIN_DAILY_FIELDS,
                    result,
                    table="stock_margin_daily",
                    model=StockMarginDaily,
                )
            else:
                _import_fund_flow_orm(
                    db,
                    StockMarginDaily,
                    prepared,
                    result,
                    table="stock_margin_daily",
                )
                db.commit()

    return result


def iter_fund_flow_push_chunks(
    bundle: Dict[str, Any],
    *,
    chunk_rows: int,
) -> List[Dict[str, Any]]:
    """将 fund_flow bundle 按表、按行数切开，供 Push 分多次 POST。"""
    chunk_rows = max(1, int(chunk_rows))
    items = (bundle or {}).get("items") or {}
    base = {k: v for k, v in bundle.items() if k != "items"}

    parts: List[tuple] = []
    for key in FUND_FLOW_TABLES:
        rows = list(items.get(key) or [])
        if not rows:
            continue
        for i in range(0, len(rows), chunk_rows):
            parts.append((key, rows[i : i + chunk_rows], i, len(rows)))

    if not parts:
        return [bundle]

    out: List[Dict[str, Any]] = []
    for idx, (key, rows, offset, total) in enumerate(parts):
        part = dict(base)
        part["items"] = {key: rows}
        part["chunk"] = {
            "table": key,
            "offset": offset,
            "size": len(rows),
            "total": total,
            "part": idx + 1,
            "parts": len(parts),
        }
        out.append(part)
    return out
