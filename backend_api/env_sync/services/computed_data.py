# -*- coding: utf-8 -*-
"""预计算 / 复盘结果表 export·import（须日期范围）。

含：RS、策略 signal_trace、指数日线、板块资金流、涨停池、复盘、推荐简报、结构资金、SMC结构事件。
信号表带 config_name，导入时按配置名解析本地 config_id（建议先同步策略配置）。
"""

from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Set, Tuple, Type

from sqlalchemy import Date as SADate
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import text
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
    BoardFundFlowDaily,
    CSBSignalTrace,
    CSBStrategyConfig,
    CupbSignalTrace,
    CupbStrategyConfig,
    GMSSignalTrace,
    GMSStrategyConfig,
    IndexHistoricalQuotes,
    RPESignalTrace,
    RPEStrategyConfig,
    RSRatings,
    SBBRSignalTrace,
    SBBRStrategyConfig,
    SEPASignalScan,
    SEPASignalTrace,
    SMCStrategyConfig,
    StockRecommendBrief,
    StockStructureIdea,
    URTSignalTrace,
    URTStrategyConfig,
)

logger = logging.getLogger(__name__)

DEFAULT_COMPUTED_MAX_DAYS = 366
UPSERT_CHUNK = 500

COMPUTED_TABLES = (
    "rs_ratings",
    "rs_ratings_hk",
    "gms_signal_trace",
    "gms_signal_trace_weekly",
    "mean_frequency_resonance_indicators_weekly",
    "urt_signal_trace",
    "csb_signal_trace",
    "sbbr_signal_trace",
    "rpe_signal_trace",
    "sepa_signal_trace",
    "sepa_signal_scan",
    "cupb_signal_trace",
    "smc_signal_trace",
    "index_historical_quotes",
    "hk_index_historical_quotes",
    "industry_board_historical_quotes",
    "concept_board_historical_quotes",
    "industry_board_daily_metrics",
    "concept_board_daily_metrics",
    "board_fund_flow_daily",
    "board_gate_daily",
    "board_fund_flow_features",
    "board_rs_ratings",
    "board_valuation_daily",
    "board_observe_candidate_daily",
    "stock_zt_pool_daily",
    "stock_auction_daily",
    "stock_auction_benchmark",
    "market_daily_review",
    "market_daily_mainline_hits",
    "stock_recommend_brief",
    "stock_structure_idea",
    "smc_structure_events",
    "smc_liquidity_pool_snapshots",
    "smc_liquidity_sweeps",
)

# 每日采集补齐的 18 张表声明式配置：统一走原生 SQL 导出 + PG COPY/SQLite 回退导入
# 每项键: date_col, conflict_cols, fields, json_fields(可选), date_fields(可选), config_model(可选)
EXTRA_COMPUTED_RAW_SPECS: Dict[str, Dict[str, Any]] = {
    "rs_ratings_hk": {
        "date_col": "date",
        "conflict_cols": ["code", "date"],
        "fields": [
            "code", "date", "rs_raw", "rs_rating",
            "roc_63", "roc_126", "roc_189", "roc_252",
            "universe_size", "coverage_ratio", "created_at", "updated_at",
        ],
    },
    "hk_index_historical_quotes": {
        "date_col": "date",
        "conflict_cols": ["code", "date"],
        "fields": [
            "code", "name", "date", "open", "high", "low", "close",
            "volume", "amount", "change", "pct_chg", "collected_source", "collected_date",
        ],
    },
    "industry_board_historical_quotes": {
        "date_col": "trade_date",
        "date_fields": {"trade_date"},
        "conflict_cols": ["board_code", "trade_date"],
        "fields": [
            "board_code", "trade_date", "board_name", "open", "high", "low", "close",
            "volume", "amount", "collected_source", "update_time",
        ],
    },
    "concept_board_historical_quotes": {
        "date_col": "trade_date",
        "date_fields": {"trade_date"},
        "conflict_cols": ["board_code", "trade_date"],
        "fields": [
            "board_code", "trade_date", "board_name", "open", "high", "low", "close",
            "volume", "amount", "collected_source", "update_time",
        ],
    },
    "industry_board_daily_metrics": {
        "date_col": "slope_asof_date",
        "date_fields": {"slope_asof_date"},
        "conflict_cols": ["board_code", "slope_asof_date", "sector_slope_window"],
        "fields": [
            "board_code", "slope_asof_date", "sector_slope", "sector_slope_window",
            "member_count_used", "updated_at", "slope_source", "slope_r2", "slope_n",
        ],
    },
    "concept_board_daily_metrics": {
        "date_col": "slope_asof_date",
        "date_fields": {"slope_asof_date"},
        "conflict_cols": ["board_code", "slope_asof_date", "sector_slope_window"],
        "fields": [
            "board_code", "slope_asof_date", "sector_slope", "sector_slope_window",
            "member_count_used", "updated_at", "slope_source", "slope_r2", "slope_n",
        ],
    },
    "board_gate_daily": {
        "date_col": "trade_date",
        "date_fields": {"trade_date"},
        "conflict_cols": ["board_kind", "board_code_source", "board_code", "trade_date"],
        "json_fields": {"evidence_json", "degraded_json"},
        "fields": [
            "board_kind", "board_code_source", "board_code", "trade_date",
            "board_name", "trade_observe_flag", "short_raw", "short_state",
            "short_confirm_count", "midlong_raw", "midlong_state",
            "midlong_confirm_count", "conflict_action", "evidence_json",
            "degraded_json", "shadow_hard_filter_hint", "v2_enabled", "updated_at",
        ],
    },
    "board_fund_flow_features": {
        "date_col": "trade_date",
        "date_fields": {"trade_date"},
        "conflict_cols": ["board_kind", "board_code_source", "board_code", "trade_date"],
        "fields": [
            "board_kind", "board_code_source", "board_code", "trade_date",
            "inflow_streak", "outflow_streak", "pos_days_5", "pos_days_20",
            "net_sum_5", "net_sum_20", "day_net", "fund_stage", "updated_at",
        ],
    },
    "board_rs_ratings": {
        "date_col": "trade_date",
        "date_fields": {"trade_date"},
        "conflict_cols": ["board_kind", "board_code", "trade_date"],
        "fields": [
            "board_kind", "board_code", "trade_date", "rs_raw", "rs_rating",
            "rs_observe", "rs_source", "universe", "member_rs_median", "updated_at",
        ],
    },
    "board_valuation_daily": {
        "date_col": "trade_date",
        "date_fields": {"trade_date"},
        "conflict_cols": ["board_kind", "board_code", "trade_date"],
        "fields": [
            "board_kind", "board_code", "trade_date", "board_pe_median",
            "board_pb_median", "board_roe_median", "pe_pct", "pb_pct",
            "coverage_ratio", "valuation_unknown", "member_count",
            "valid_pe_count", "updated_at",
        ],
    },
    "board_observe_candidate_daily": {
        "date_col": "trade_date",
        "date_fields": {"trade_date"},
        "conflict_cols": ["board_code", "board_code_source", "trade_date"],
        "json_fields": {"evidence_json", "veto_json"},
        "fields": [
            "board_code", "board_code_source", "trade_date", "board_name",
            "trade_observe_flag", "observe_lock", "action", "score",
            "sticky_count", "adoptable", "rank_in", "evidence_json",
            "veto_json", "updated_at",
        ],
    },
    "stock_auction_daily": {
        "date_col": "trade_date",
        "conflict_cols": ["trade_date", "code", "auction_phase"],
        "fields": [
            "trade_date", "code", "auction_phase", "thscode", "name", "data_status",
            "auction_price", "auction_pct", "auction_volume", "auction_volume_shares",
            "auction_amount", "auction_unmatched", "auction_unmatched_shares",
            "auction_turnover_pct", "auction_yesterday_ratio_pct", "auction_volume_ratio",
            "pre_close_price", "open_price", "last_price", "float_market_cap",
            "source", "response_timestamp", "created_at", "updated_at",
        ],
    },
    "stock_auction_benchmark": {
        "date_col": "trade_date",
        "conflict_cols": ["trade_date", "seq"],
        "json_fields": {"tags"},
        "fields": [
            "trade_date", "seq", "thscode", "code", "name", "auction_pct",
            "tags", "source", "response_timestamp", "created_at", "updated_at",
        ],
    },
    "gms_signal_trace_weekly": {
        "date_col": "date",
        "conflict_cols": ["code", "date", "market_type", "config_id"],
        "config_model": GMSStrategyConfig,
        "json_fields": {"risk_tags", "score_detail"},
        "fields": [
            "code", "date", "market_type", "config_id",
            "score_total", "score_accumulation", "score_momentum", "signal_strength",
            "buy_type", "left_buy_signal", "right_buy_signal", "sell_signal",
            "accumulation_grade", "momentum_grade", "delta", "d", "ratio_d20",
            "ratio_d1", "fz_ratio", "volume_ratio", "instant_deviation",
            "rising_days", "falling_days", "score_acc_fz", "score_acc_balance",
            "score_acc_volume", "score_mom_ratio_d1", "score_mom_deviation",
            "score_mom_volume", "acc_fz_judge", "acc_balance_judge",
            "acc_volume_judge", "mom_ratio_d1_judge", "mom_deviation_judge",
            "mom_volume_judge", "created_at", "risk_tags", "score_detail",
        ],
    },
    "mean_frequency_resonance_indicators_weekly": {
        "date_col": "date",
        "conflict_cols": ["code", "date", "market_type"],
        "fields": [
            "code", "date", "market_type", "macro_displacement_delta", "amplitude",
            "ratio_d20", "ratio_d1", "instant_deviation", "rising_days_z",
            "falling_days_f", "efficiency_m20_minus_m", "ma20_d", "ma60_d",
            "mavol20_m", "bias", "d1", "d1_date", "d20", "d20_date", "created_at",
        ],
    },
    "smc_liquidity_pool_snapshots": {
        "date_col": "trade_date",
        "date_fields": {"trade_date"},
        "conflict_cols": ["code", "trade_date", "market_type", "period"],
        "json_fields": {"pools", "answers"},
        "fields": [
            "code", "name", "market_type", "period", "trade_date", "price_adjust",
            "last_close", "open_count", "swept_count", "broken_count",
            "pools", "answers", "created_at", "updated_at",
        ],
    },
    "smc_liquidity_sweeps": {
        "date_col": "trade_date",
        "date_fields": {"trade_date", "pool_date"},
        "conflict_cols": ["code", "trade_date", "market_type", "period"],
        "json_fields": {"detail"},
        "fields": [
            "code", "name", "market_type", "period", "trade_date",
            "direction", "direction_label", "pool_side", "pool_kind",
            "pool_price", "pool_date", "wick", "close", "penetration_pct",
            "price_adjust", "detail", "created_at", "updated_at",
        ],
    },
    "smc_signal_trace": {
        "date_col": "trade_date",
        "date_fields": {"trade_date"},
        "conflict_cols": ["code", "trade_date", "config_id", "signal_type"],
        "config_model": SMCStrategyConfig,
        "json_fields": {"detail"},
        "fields": [
            "code", "name", "market_type", "trade_date", "config_id", "signal_type",
            "setup_ok", "entry_signal", "score", "close_price", "trade_grade",
            "sweep_resonance", "idm_detected", "retest_pattern", "zone_kind",
            "zone_low", "zone_high", "stop_loss", "tp1", "tp2", "rr_tp2",
            "risk_pct", "detail", "created_at", "updated_at",
        ],
    },
}

# detail 含 order_blocks/fvgs/points，单行可达数 KB；整年同步易 OOM/500。
# 默认不同步 detail（列表字段 + smc_summary 足够；需要时设 ENV_SYNC_SMC_INCLUDE_DETAIL=1）。
SMC_EVENT_FIELDS_CORE = [
    "code",
    "name",
    "market_type",
    "period",
    "trade_date",
    "event_type",
    "direction",
    "event_key",
    "event_key_label",
    "level",
    "level_date",
    "close",
    "excess_pct",
    "buffer_mult",
    "atr",
    "trend",
    "trend_label",
    "structure_bias",
    "structure_bias_label",
    "price_adjust",
    "active_ob_count",
    "open_fvg_count",
    "nearest_ob_direction",
    "nearest_ob_low",
    "nearest_ob_high",
    "nearest_fvg_direction",
    "nearest_fvg_low",
    "nearest_fvg_high",
    "smc_summary",
    "created_at",
    "updated_at",
]
SMC_EVENT_FIELDS = list(SMC_EVENT_FIELDS_CORE) + ["detail"]
SMC_EVENT_JSON_FIELDS = frozenset({"detail"})


def _smc_sync_fields(*, include_detail: Optional[bool] = None) -> List[str]:
    if include_detail is None:
        flag = (os.getenv("ENV_SYNC_SMC_INCLUDE_DETAIL") or "").strip().lower()
        include_detail = flag in ("1", "true", "yes", "on")
    return list(SMC_EVENT_FIELDS if include_detail else SMC_EVENT_FIELDS_CORE)

ZT_POOL_FIELDS = [
    "code",
    "trade_date",
    "name",
    "change_percent",
    "price",
    "amount",
    "float_mv",
    "total_mv",
    "turnover_rate",
    "seal_fund",
    "first_seal_time",
    "last_seal_time",
    "break_count",
    "limit_stats",
    "board_count",
    "industry",
    "source",
    "collected_at",
]

REVIEW_FIELDS = [
    "trade_date",
    "vol_trillion",
    "limit_up_count",
    "cb_count",
    "height",
    "prev_cb_return",
    "lo_value",
    "hi_value",
    "sp_value",
    "lo_percentile",
    "hi_percentile",
    "sp_percentile",
    "limit_source",
    "hard_gates",
    "season",
    "season_detail",
    "rules_json",
    "mainline_json",
    "viewpoint_md",
    "advice_md",
    "viewpoint_override",
    "advice_override",
    "computed_at",
    "updated_at",
]

MAINLINE_FIELDS = [
    "trade_date",
    "board_type",
    "board_code",
    "board_name",
    "hit",
    "hit_reasons",
    "change_percent",
    "limit_up_count",
    "net_inflow",
    "created_at",
]

# PostgreSQL jsonb 列：绑定参数须 json 文本 + CAST(... AS jsonb)
# （与 backend_core.market_review.compute 写入路径一致；dict/list 不能直接适配）
REVIEW_JSON_FIELDS = frozenset(
    {"hard_gates", "season_detail", "rules_json", "mainline_json"}
)
MAINLINE_JSON_FIELDS = frozenset({"hit_reasons"})


def _json_bind(value: Any) -> Any:
    """将 dict/list 序列化为 JSON 字符串，供 CAST(:x AS jsonb) 使用。"""
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, default=str)


def max_computed_sync_days() -> int:
    try:
        return max(
            1,
            int(os.getenv("ENV_SYNC_COMPUTED_MAX_DAYS") or DEFAULT_COMPUTED_MAX_DAYS),
        )
    except ValueError:
        return DEFAULT_COMPUTED_MAX_DAYS


def _model_fields(model: Type) -> List[str]:
    return [c.key for c in sa_inspect(model).mapper.column_attrs]


def _row_dict(row: Any, fields: List[str]) -> Dict[str, Any]:
    return {f: json_safe(getattr(row, f, None)) for f in fields}


def _cfg_name_by_id(db: Session, model: Type) -> Dict[int, str]:
    tname = getattr(model, "__tablename__", "") or ""
    if tname and not table_exists(db, tname):
        return {}
    return {int(r.id): str(r.name) for r in db.query(model.id, model.name).all()}


def _cfg_id_by_name(db: Session, model: Type) -> Dict[str, int]:
    tname = getattr(model, "__tablename__", "") or ""
    if tname and not table_exists(db, tname):
        return {}
    return {str(r.name): int(r.id) for r in db.query(model.id, model.name).all()}


def _resolve_config_id(
    raw: Dict[str, Any],
    name_map: Dict[str, int],
    *,
    table: str,
    result: Dict[str, Any],
) -> Optional[int]:
    name = (raw.get("config_name") or "").strip()
    if name and name in name_map:
        return name_map[name]
    # 回退：同环境同 id（不推荐跨环境）
    cid = raw.get("config_id")
    if cid is not None and not name:
        try:
            return int(cid)
        except (TypeError, ValueError):
            pass
    result["skipped"] += 1
    result["errors"].append(
        f"{table}: 无法解析 config_name={name!r} config_id={cid!r}（请先同步对应策略配置）"
    )
    return None


def _export_orm_range(
    db: Session,
    model: Type,
    *,
    date_attr: str,
    start: date,
    end: date,
    fields: List[str],
    extra_filter=None,
) -> List[Dict[str, Any]]:
    tname = getattr(model, "__tablename__", "") or ""
    if tname and not table_exists(db, tname):
        logger.warning("env_sync export skip missing table: %s", tname)
        return []
    col = getattr(model, date_attr)
    # Date 列用 date；String/Text 列用 ISO 字符串
    col_type = col.property.columns[0].type
    if isinstance(col_type, SADate):
        lo, hi = start, end
    else:
        lo, hi = start.isoformat(), end.isoformat()
    q = db.query(model).filter(col >= lo, col <= hi)
    if extra_filter is not None:
        q = q.filter(extra_filter)
    q = q.order_by(col)
    return [_row_dict(r, fields) for r in q.all()]


def _export_raw(
    db: Session,
    table: str,
    *,
    date_col: str,
    start: date,
    end: date,
    fields: List[str],
) -> List[Dict[str, Any]]:
    if not table_exists(db, table):
        logger.warning("env_sync export skip missing table: %s", table)
        return []
    cols = ", ".join(fields)
    sql = text(
        f"""
        SELECT {cols} FROM {table}
        WHERE {date_col} >= :sd AND {date_col} <= :ed
        ORDER BY {date_col}
        """
    )
    rows = db.execute(
        sql, {"sd": start.isoformat(), "ed": end.isoformat()}
    ).mappings().all()
    return [{k: json_safe(r.get(k)) for k in fields} for r in rows]


def export_computed_results(
    db: Session,
    *,
    start: date,
    end: date,
    tables: Optional[Set[str]] = None,
    env_label: str = "local",
) -> Dict[str, Any]:
    want = tables or set(COMPUTED_TABLES)
    items: Dict[str, Any] = {}
    meta = {"start_date": start.isoformat(), "end_date": end.isoformat()}

    gms_names = _cfg_name_by_id(db, GMSStrategyConfig) if "gms_signal_trace" in want else {}
    urt_names = _cfg_name_by_id(db, URTStrategyConfig) if "urt_signal_trace" in want else {}
    csb_names = _cfg_name_by_id(db, CSBStrategyConfig) if "csb_signal_trace" in want else {}
    sbbr_names = _cfg_name_by_id(db, SBBRStrategyConfig) if "sbbr_signal_trace" in want else {}
    rpe_names = _cfg_name_by_id(db, RPEStrategyConfig) if "rpe_signal_trace" in want else {}
    cupb_names = _cfg_name_by_id(db, CupbStrategyConfig) if "cupb_signal_trace" in want else {}

    if "rs_ratings" in want:
        fields = _model_fields(RSRatings)
        items["rs_ratings"] = _export_orm_range(
            db, RSRatings, date_attr="date", start=start, end=end, fields=fields
        )

    if "gms_signal_trace" in want:
        fields = _model_fields(GMSSignalTrace)
        rows = _export_orm_range(
            db,
            GMSSignalTrace,
            date_attr="date",
            start=start,
            end=end,
            fields=fields,
        )
        for r in rows:
            cid = r.get("config_id")
            if cid is not None:
                r["config_name"] = gms_names.get(int(cid))
        items["gms_signal_trace"] = rows

    if "urt_signal_trace" in want:
        fields = _model_fields(URTSignalTrace)
        rows = _export_orm_range(
            db, URTSignalTrace, date_attr="date", start=start, end=end, fields=fields
        )
        for r in rows:
            cid = r.get("config_id")
            if cid is not None:
                r["config_name"] = urt_names.get(int(cid))
        items["urt_signal_trace"] = rows

    if "csb_signal_trace" in want:
        fields = _model_fields(CSBSignalTrace)
        rows = _export_orm_range(
            db, CSBSignalTrace, date_attr="trade_date", start=start, end=end, fields=fields
        )
        for r in rows:
            cid = r.get("config_id")
            if cid is not None:
                r["config_name"] = csb_names.get(int(cid))
        items["csb_signal_trace"] = rows

    if "sbbr_signal_trace" in want:
        fields = _model_fields(SBBRSignalTrace)
        rows = _export_orm_range(
            db,
            SBBRSignalTrace,
            date_attr="trade_date",
            start=start,
            end=end,
            fields=fields,
        )
        for r in rows:
            cid = r.get("config_id")
            if cid is not None:
                r["config_name"] = sbbr_names.get(int(cid))
        items["sbbr_signal_trace"] = rows

    if "rpe_signal_trace" in want:
        fields = _model_fields(RPESignalTrace)
        rows = _export_orm_range(
            db,
            RPESignalTrace,
            date_attr="trade_date",
            start=start,
            end=end,
            fields=fields,
        )
        for r in rows:
            cid = r.get("config_id")
            if cid is not None:
                r["config_name"] = rpe_names.get(int(cid))
        items["rpe_signal_trace"] = rows

    if "sepa_signal_trace" in want:
        fields = _model_fields(SEPASignalTrace)
        items["sepa_signal_trace"] = _export_orm_range(
            db,
            SEPASignalTrace,
            date_attr="trade_date",
            start=start,
            end=end,
            fields=fields,
        )
        # 选股页没有 scan 会当成未预计算。勾选 SEPA 信号时一并带上同日覆盖记录。
        scan_fields = _model_fields(SEPASignalScan)
        items["sepa_signal_scan"] = _export_orm_range(
            db,
            SEPASignalScan,
            date_attr="trade_date",
            start=start,
            end=end,
            fields=scan_fields,
        )

    if "cupb_signal_trace" in want:
        fields = _model_fields(CupbSignalTrace)
        rows = _export_orm_range(
            db,
            CupbSignalTrace,
            date_attr="trade_date",
            start=start,
            end=end,
            fields=fields,
        )
        for r in rows:
            cid = r.get("config_id")
            if cid is not None:
                r["config_name"] = cupb_names.get(int(cid))
        items["cupb_signal_trace"] = rows

    if "index_historical_quotes" in want:
        fields = _model_fields(IndexHistoricalQuotes)
        items["index_historical_quotes"] = _export_orm_range(
            db,
            IndexHistoricalQuotes,
            date_attr="trade_date",
            start=start,
            end=end,
            fields=fields,
        )

    if "board_fund_flow_daily" in want:
        fields = _model_fields(BoardFundFlowDaily)
        items["board_fund_flow_daily"] = _export_orm_range(
            db,
            BoardFundFlowDaily,
            date_attr="trade_date",
            start=start,
            end=end,
            fields=fields,
        )

    if "stock_zt_pool_daily" in want:
        items["stock_zt_pool_daily"] = _export_raw(
            db,
            "stock_zt_pool_daily",
            date_col="trade_date",
            start=start,
            end=end,
            fields=ZT_POOL_FIELDS,
        )

    if "market_daily_review" in want:
        items["market_daily_review"] = _export_raw(
            db,
            "market_daily_review",
            date_col="trade_date",
            start=start,
            end=end,
            fields=REVIEW_FIELDS,
        )

    if "market_daily_mainline_hits" in want:
        items["market_daily_mainline_hits"] = _export_raw(
            db,
            "market_daily_mainline_hits",
            date_col="trade_date",
            start=start,
            end=end,
            fields=MAINLINE_FIELDS,
        )

    if "stock_recommend_brief" in want:
        fields = _model_fields(StockRecommendBrief)
        items["stock_recommend_brief"] = _export_orm_range(
            db,
            StockRecommendBrief,
            date_attr="asof_date",
            start=start,
            end=end,
            fields=fields,
        )

    if "stock_structure_idea" in want:
        fields = _model_fields(StockStructureIdea)
        items["stock_structure_idea"] = _export_orm_range(
            db,
            StockStructureIdea,
            date_attr="asof_date",
            start=start,
            end=end,
            fields=fields,
        )

    if "smc_structure_events" in want:
        items["smc_structure_events"] = _export_raw(
            db,
            "smc_structure_events",
            date_col="trade_date",
            start=start,
            end=end,
            fields=_smc_sync_fields(),
        )

    # 声明式补齐的每日采集表
    cfg_name_cache: Dict[Type, Dict[int, str]] = {}
    for tname, spec in EXTRA_COMPUTED_RAW_SPECS.items():
        if tname not in want:
            continue
        rows = _export_raw(
            db,
            tname,
            date_col=spec["date_col"],
            start=start,
            end=end,
            fields=spec["fields"],
        )
        cfg_model = spec.get("config_model")
        if cfg_model is not None and rows:
            if cfg_model not in cfg_name_cache:
                cfg_name_cache[cfg_model] = _cfg_name_by_id(db, cfg_model)
            nmap = cfg_name_cache[cfg_model]
            for r in rows:
                cid = r.get("config_id")
                if cid is not None:
                    r["config_name"] = nmap.get(int(cid))
        items[tname] = rows

    bundle = make_bundle(module="computed_results", items=items, env_label=env_label)
    bundle["date_range"] = meta
    return bundle


def _upsert_orm(
    db: Session,
    model: Type,
    *,
    pk_fields: Tuple[str, ...],
    rows: List[Dict[str, Any]],
    result: Dict[str, Any],
    skip_fields: Optional[Set[str]] = None,
) -> None:
    skip = set(skip_fields or ()) | {"id", "config_name"}
    fields = [f for f in _model_fields(model) if f not in skip]
    if not rows:
        return

    def _row_by_row(batch_rows: List[Dict[str, Any]]) -> None:
        for raw in batch_rows:
            pk = {}
            ok = True
            for k in pk_fields:
                v = raw.get(k)
                if k in ("trade_date", "asof_date", "slope_asof_date"):
                    v = parse_date(v)
                if v is None or v == "":
                    ok = False
                    break
                pk[k] = v
            if not ok:
                result["skipped"] += 1
                continue
            try:
                with db.begin_nested():
                    q = db.query(model)
                    for k, v in pk.items():
                        q = q.filter(getattr(model, k) == v)
                    existing = q.first()
                    payload: Dict[str, Any] = {}
                    for f in fields:
                        if f in pk_fields:
                            continue
                        if f not in raw:
                            continue
                        val = raw.get(f)
                        if f.endswith("_at") or f in (
                            "computed_at",
                            "updated_at",
                            "generated_at",
                            "collected_at",
                            "update_time",
                            "collected_date",
                        ):
                            val = parse_dt(val)
                        elif f in ("trade_date", "asof_date", "slope_asof_date"):
                            val = parse_date(val)
                        payload[f] = val
                    if existing:
                        for k, v in payload.items():
                            setattr(existing, k, v)
                        result["updated"] += 1
                    else:
                        db.add(model(**{**pk, **payload}))
                        result["created"] += 1
            except Exception as e:
                result["errors"].append(f"{model.__tablename__}/{pk}: {e}")

    if is_postgresql(db):
        prepared_pg: List[Dict[str, Any]] = []
        for raw in rows:
            item: Dict[str, Any] = {}
            ok = True
            for k in pk_fields:
                v = raw.get(k)
                if k in ("trade_date", "asof_date", "slope_asof_date"):
                    v = parse_date(v)
                if v is None or v == "":
                    ok = False
                    break
                item[k] = v
            if not ok:
                result["skipped"] += 1
                continue
            for f in fields:
                if f in pk_fields:
                    continue
                val = raw.get(f)
                if f.endswith("_at") or f in (
                    "computed_at",
                    "updated_at",
                    "generated_at",
                    "collected_at",
                    "update_time",
                    "collected_date",
                ):
                    val = parse_dt(val)
                elif f in ("trade_date", "asof_date", "slope_asof_date"):
                    val = parse_date(val)
                item[f] = val
            prepared_pg.append(item)
        if prepared_pg:
            pg_copy_upsert_dicts(
                db,
                table=model.__tablename__,
                fields=fields,
                conflict_cols=list(pk_fields),
                rows=prepared_pg,
                result=result,
                skip_cols=skip,
                fallback_fn=_row_by_row,
            )
        return

    _row_by_row(rows)


def _import_raw_upsert(
    db: Session,
    table: str,
    *,
    conflict_cols: List[str],
    fields: List[str],
    rows: List[Dict[str, Any]],
    result: Dict[str, Any],
    json_fields: Optional[Set[str]] = None,
    date_fields: Optional[Set[str]] = None,
) -> None:
    if not table_exists(db, table):
        result["errors"].append(f"{table}: 目标库缺少表，请先执行迁移")
        return
    if not rows:
        return

    json_cols = set(json_fields or ())
    date_cols = set(date_fields or ())
    bind = db.get_bind()
    dialect = getattr(getattr(bind, "dialect", None), "name", "") or ""
    prepared: List[Dict[str, Any]] = []
    for raw in rows:
        row = {}
        ok = True
        for f in fields:
            v = raw.get(f)
            if f in date_cols:
                v = parse_date(v)
            if f in conflict_cols and (v is None or v == ""):
                ok = False
                break
            if f.endswith("_at") or f in (
                "computed_at",
                "updated_at",
                "collected_at",
                "update_time",
                "collected_date",
            ):
                v = parse_dt(v)
            elif f in json_cols:
                v = _json_bind(v)
            row[f] = v
        if not ok:
            result["skipped"] += 1
            continue
        prepared.append(row)

    if not prepared:
        return

    def _ph(f: str) -> str:
        if dialect == "postgresql" and f in json_cols:
            return f"CAST(:{f} AS jsonb)"
        return f":{f}"

    if dialect == "postgresql":
        pg_copy_upsert_dicts(
            db,
            table=table,
            fields=fields,
            conflict_cols=conflict_cols,
            rows=prepared,
            result=result,
            skip_cols={"id"},
        )
        return

    # SQLite / 其它：逐行（json 列存文本）
    for row in prepared:
        try:
            with db.begin_nested():
                where = " AND ".join(f"{c} = :{c}" for c in conflict_cols)
                exists = db.execute(
                    text(f"SELECT 1 FROM {table} WHERE {where} LIMIT 1"),
                    {c: row[c] for c in conflict_cols},
                ).fetchone()
                if exists:
                    sets = ", ".join(f"{f} = :{f}" for f in fields if f not in conflict_cols)
                    if sets:
                        db.execute(
                            text(
                                f"UPDATE {table} SET {sets} WHERE {where}"
                            ),
                            row,
                        )
                    result["updated"] += 1
                else:
                    cols = ", ".join(fields)
                    ph = ", ".join(f":{f}" for f in fields)
                    db.execute(text(f"INSERT INTO {table} ({cols}) VALUES ({ph})"), row)
                    result["created"] += 1
        except Exception as e:
            result["errors"].append(f"{table}/{row}: {e}")
    db.commit()


def import_computed_results(
    db: Session,
    bundle: Dict[str, Any],
    *,
    tables: Optional[Set[str]] = None,
) -> Dict[str, Any]:
    result = empty_result()
    items = (bundle or {}).get("items") or {}
    want = tables or set(COMPUTED_TABLES)

    gms_ids = _cfg_id_by_name(db, GMSStrategyConfig) if "gms_signal_trace" in want else {}
    urt_ids = _cfg_id_by_name(db, URTStrategyConfig) if "urt_signal_trace" in want else {}
    csb_ids = _cfg_id_by_name(db, CSBStrategyConfig) if "csb_signal_trace" in want else {}
    sbbr_ids = _cfg_id_by_name(db, SBBRStrategyConfig) if "sbbr_signal_trace" in want else {}
    rpe_ids = _cfg_id_by_name(db, RPEStrategyConfig) if "rpe_signal_trace" in want else {}
    cupb_ids = _cfg_id_by_name(db, CupbStrategyConfig) if "cupb_signal_trace" in want else {}

    if "rs_ratings" in want:
        rows = items.get("rs_ratings") or []
        prepared = []
        for raw in rows:
            code = str(raw.get("code") or "").strip()
            d = str(raw.get("date") or "").strip()[:10]
            mt = str(raw.get("market_type") or "CN").strip() or "CN"
            if not code or not d:
                result["skipped"] += 1
                continue
            prepared.append({**raw, "code": code, "date": d, "market_type": mt})
        _upsert_orm(
            db,
            RSRatings,
            pk_fields=("code", "date", "market_type"),
            rows=prepared,
            result=result,
        )
        db.commit()

    if "gms_signal_trace" in want:
        prepared = []
        for raw in items.get("gms_signal_trace") or []:
            cid = _resolve_config_id(raw, gms_ids, table="gms_signal_trace", result=result)
            if cid is None:
                continue
            code = str(raw.get("code") or "").strip()
            d = str(raw.get("date") or "").strip()[:10]
            mt = str(raw.get("market_type") or "CN").strip() or "CN"
            if not code or not d:
                result["skipped"] += 1
                continue
            prepared.append({**raw, "code": code, "date": d, "market_type": mt, "config_id": cid})
        _upsert_orm(
            db,
            GMSSignalTrace,
            pk_fields=("code", "date", "market_type", "config_id"),
            rows=prepared,
            result=result,
        )
        db.commit()

    if "urt_signal_trace" in want:
        prepared = []
        for raw in items.get("urt_signal_trace") or []:
            cid = _resolve_config_id(raw, urt_ids, table="urt_signal_trace", result=result)
            if cid is None:
                continue
            code = str(raw.get("code") or "").strip()
            d = str(raw.get("date") or "").strip()[:10]
            if not code or not d:
                result["skipped"] += 1
                continue
            prepared.append({**raw, "code": code, "date": d, "config_id": cid})
        _upsert_orm(
            db,
            URTSignalTrace,
            pk_fields=("code", "date", "config_id"),
            rows=prepared,
            result=result,
        )
        db.commit()

    if "csb_signal_trace" in want:
        prepared = []
        for raw in items.get("csb_signal_trace") or []:
            cid = _resolve_config_id(raw, csb_ids, table="csb_signal_trace", result=result)
            if cid is None:
                continue
            code = str(raw.get("code") or "").strip()
            td = parse_date(raw.get("trade_date"))
            st = str(raw.get("signal_type") or "").strip()
            if not code or not td or not st:
                result["skipped"] += 1
                continue
            prepared.append(
                {**raw, "code": code, "trade_date": td, "config_id": cid, "signal_type": st}
            )
        _upsert_orm(
            db,
            CSBSignalTrace,
            pk_fields=("code", "trade_date", "config_id", "signal_type"),
            rows=prepared,
            result=result,
            skip_fields={"id"},
        )
        db.commit()

    if "sbbr_signal_trace" in want:
        prepared = []
        for raw in items.get("sbbr_signal_trace") or []:
            cid = _resolve_config_id(raw, sbbr_ids, table="sbbr_signal_trace", result=result)
            if cid is None:
                continue
            code = str(raw.get("code") or "").strip()
            td = parse_date(raw.get("trade_date"))
            if not code or not td:
                result["skipped"] += 1
                continue
            prepared.append({**raw, "code": code, "trade_date": td, "config_id": cid})
        _upsert_orm(
            db,
            SBBRSignalTrace,
            pk_fields=("code", "trade_date", "config_id"),
            rows=prepared,
            result=result,
            skip_fields={"id"},
        )
        db.commit()

    if "rpe_signal_trace" in want:
        prepared = []
        for raw in items.get("rpe_signal_trace") or []:
            cid = _resolve_config_id(raw, rpe_ids, table="rpe_signal_trace", result=result)
            if cid is None:
                continue
            code = str(raw.get("code") or "").strip()
            td = parse_date(raw.get("trade_date"))
            mt = str(raw.get("market_type") or "CN").strip() or "CN"
            if not code or not td:
                result["skipped"] += 1
                continue
            prepared.append(
                {**raw, "code": code, "trade_date": td, "market_type": mt, "config_id": cid}
            )
        _upsert_orm(
            db,
            RPESignalTrace,
            pk_fields=("code", "trade_date", "market_type", "config_id", "sector_id"),
            rows=prepared,
            result=result,
            skip_fields={"id"},
        )
        db.commit()

    if "sepa_signal_trace" in want:
        prepared = []
        for raw in items.get("sepa_signal_trace") or []:
            code = str(raw.get("code") or "").strip()
            td = parse_date(raw.get("trade_date"))
            status = str(raw.get("vcp_status") or "").strip()
            if not code or not td or not status:
                result["skipped"] += 1
                continue
            prepared.append(
                {**raw, "code": code, "trade_date": td, "vcp_status": status}
            )
        _upsert_orm(
            db,
            SEPASignalTrace,
            pk_fields=("code", "trade_date"),
            rows=prepared,
            result=result,
            skip_fields={"id"},
        )
        db.commit()

    if "sepa_signal_trace" in want or "sepa_signal_scan" in want:
        prepared = []
        for raw in items.get("sepa_signal_scan") or []:
            td = parse_date(raw.get("trade_date"))
            if not td:
                result["skipped"] += 1
                continue
            prepared.append({**raw, "trade_date": td})
        _upsert_orm(
            db,
            SEPASignalScan,
            pk_fields=("trade_date",),
            rows=prepared,
            result=result,
            skip_fields={"id"},
        )
        db.commit()

    if "cupb_signal_trace" in want:
        prepared = []
        for raw in items.get("cupb_signal_trace") or []:
            cid = _resolve_config_id(raw, cupb_ids, table="cupb_signal_trace", result=result)
            if cid is None:
                continue
            code = str(raw.get("code") or "").strip()
            td = parse_date(raw.get("trade_date"))
            if not code or not td:
                result["skipped"] += 1
                continue
            prepared.append({**raw, "code": code, "trade_date": td, "config_id": cid})
        _upsert_orm(
            db,
            CupbSignalTrace,
            pk_fields=("code", "trade_date", "config_id"),
            rows=prepared,
            result=result,
            skip_fields={"id"},
        )
        db.commit()

    if "index_historical_quotes" in want:
        prepared = []
        for raw in items.get("index_historical_quotes") or []:
            ts = str(raw.get("ts_code") or "").strip()
            td = parse_date(raw.get("trade_date"))
            if not ts or not td:
                result["skipped"] += 1
                continue
            prepared.append({**raw, "ts_code": ts, "trade_date": td})
        _upsert_orm(
            db,
            IndexHistoricalQuotes,
            pk_fields=("ts_code", "trade_date"),
            rows=prepared,
            result=result,
        )
        db.commit()

    if "board_fund_flow_daily" in want:
        prepared = []
        for raw in items.get("board_fund_flow_daily") or []:
            kind = str(raw.get("board_kind") or "").strip()
            src = str(raw.get("board_code_source") or "tonghuashun").strip()
            code = str(raw.get("board_code") or "").strip()
            td = parse_date(raw.get("trade_date"))
            if not kind or not code or not td:
                result["skipped"] += 1
                continue
            prepared.append(
                {
                    **raw,
                    "board_kind": kind,
                    "board_code_source": src,
                    "board_code": code,
                    "trade_date": td,
                }
            )
        _upsert_orm(
            db,
            BoardFundFlowDaily,
            pk_fields=("board_kind", "board_code_source", "board_code", "trade_date"),
            rows=prepared,
            result=result,
        )
        db.commit()

    if "stock_zt_pool_daily" in want:
        _import_raw_upsert(
            db,
            "stock_zt_pool_daily",
            conflict_cols=["code", "trade_date"],
            fields=ZT_POOL_FIELDS,
            rows=items.get("stock_zt_pool_daily") or [],
            result=result,
        )

    if "market_daily_review" in want:
        _import_raw_upsert(
            db,
            "market_daily_review",
            conflict_cols=["trade_date"],
            fields=REVIEW_FIELDS,
            rows=items.get("market_daily_review") or [],
            result=result,
            json_fields=set(REVIEW_JSON_FIELDS),
        )

    if "market_daily_mainline_hits" in want:
        _import_raw_upsert(
            db,
            "market_daily_mainline_hits",
            conflict_cols=["trade_date", "board_type", "board_code"],
            fields=MAINLINE_FIELDS,
            rows=items.get("market_daily_mainline_hits") or [],
            result=result,
            json_fields=set(MAINLINE_JSON_FIELDS),
        )

    if "stock_recommend_brief" in want:
        prepared = []
        for raw in items.get("stock_recommend_brief") or []:
            hz = str(raw.get("horizon") or "").strip()
            ad = parse_date(raw.get("asof_date"))
            if not hz or not ad:
                result["skipped"] += 1
                continue
            prepared.append({**raw, "horizon": hz, "asof_date": ad})
        _upsert_orm(
            db,
            StockRecommendBrief,
            pk_fields=("horizon", "asof_date"),
            rows=prepared,
            result=result,
            skip_fields={"id"},
        )
        db.commit()

    if "stock_structure_idea" in want:
        prepared = []
        for raw in items.get("stock_structure_idea") or []:
            ad = parse_date(raw.get("asof_date"))
            idea_key = str(raw.get("idea_key") or "").strip()
            if not ad or not idea_key:
                result["skipped"] += 1
                continue
            prepared.append({**raw, "asof_date": ad, "idea_key": idea_key})
        _upsert_orm(
            db,
            StockStructureIdea,
            pk_fields=("asof_date", "idea_key"),
            rows=prepared,
            result=result,
            skip_fields={"id"},
        )
        db.commit()

    if "smc_structure_events" in want:
        smc_rows = items.get("smc_structure_events") or []
        # 包内带 detail 才写入；默认导出不含 detail，避免把库内已有 detail 覆盖成 NULL
        include_detail = any(isinstance(r, dict) and "detail" in r for r in smc_rows)
        smc_fields = _smc_sync_fields(include_detail=include_detail)
        _import_raw_upsert(
            db,
            "smc_structure_events",
            conflict_cols=["code", "trade_date", "market_type", "period"],
            fields=smc_fields,
            rows=smc_rows,
            result=result,
            json_fields=set(SMC_EVENT_JSON_FIELDS) if include_detail else set(),
            date_fields={"trade_date", "level_date"},
        )

    # 声明式补齐的每日采集表
    cfg_id_cache: Dict[Type, Dict[str, int]] = {}
    for tname, spec in EXTRA_COMPUTED_RAW_SPECS.items():
        if tname not in want:
            continue
        raw_rows = items.get(tname) or []
        if not raw_rows:
            continue
        cfg_model = spec.get("config_model")
        if cfg_model is not None:
            if cfg_model not in cfg_id_cache:
                cfg_id_cache[cfg_model] = _cfg_id_by_name(db, cfg_model)
            imap = cfg_id_cache[cfg_model]
            mapped_rows: List[Dict[str, Any]] = []
            for raw in raw_rows:
                cid = _resolve_config_id(raw, imap, table=tname, result=result)
                if cid is None:
                    continue
                mapped_rows.append({**raw, "config_id": cid})
            raw_rows = mapped_rows
        _import_raw_upsert(
            db,
            tname,
            conflict_cols=list(spec["conflict_cols"]),
            fields=list(spec["fields"]),
            rows=raw_rows,
            result=result,
            json_fields=set(spec.get("json_fields") or ()),
            date_fields=set(spec.get("date_fields") or ()),
        )

    return result


def iter_computed_results_push_chunks(
    bundle: Dict[str, Any],
    *,
    chunk_rows: int,
) -> List[Dict[str, Any]]:
    """按表、按行切开 computed_results bundle。"""
    chunk_rows = max(1, int(chunk_rows))
    items = (bundle or {}).get("items") or {}
    base = {k: v for k, v in bundle.items() if k != "items"}

    parts: List[tuple] = []
    for key in COMPUTED_TABLES:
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
