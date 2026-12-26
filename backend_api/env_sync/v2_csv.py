# -*- coding: utf-8 -*-
"""V2 协议：PostgreSQL 原生 COPY TO STDOUT (CSV) -> 流式 Gzip 分片 -> COPY FROM STDIN 直通。

设计目标：
1. 云端 3.5 GiB / 0 Swap 小规格生产机零 Python dict 内存占用，避免 OOM。
2. 单表整段日期一次 COPY 导出，按压缩后体积（默认 3 MB/片）在 CSV 逻辑行边界切分，
   保留完整首行 header，绝不腰斩含换行符的字段（如 viewpoint_md / detail JSON）。
3. 导出/导入严格使用 (FORMAT CSV, HEADER TRUE, NULL '\\N')，原生对齐源库原值。
4. 仅针对 PostgreSQL 启用；SQLite 或 v1 客户端自动走原有 v1 JSON.gz 路径。
"""

from __future__ import annotations

import gzip
import hashlib
import logging
import os
import zlib
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session

from backend_api.env_sync.bundle import empty_result, table_exists
from backend_api.env_sync.pg_bulk import (
    CSV_NULL_TOKEN,
    get_table_columns_info,
    is_postgresql,
    pg_copy_export_csv_to_stream,
    pg_copy_upsert_csv_stream,
)
from backend_api.env_sync.services.computed_data import (
    EXTRA_COMPUTED_RAW_SPECS,
    MAINLINE_FIELDS,
    REVIEW_FIELDS,
    ZT_POOL_FIELDS,
    _cfg_id_by_name,
    _smc_sync_fields,
)
from backend_api.env_sync.services.market_data import (
    ADJ_FACTOR_FIELDS,
    CN_FUND_FLOW_FIELDS,
    CN_QUOTE_FIELDS,
    EM_FUND_FLOW_FIELDS,
    FINA_FIELDS,
    HK_FUND_FLOW_FIELDS,
    HK_INDEX_BASIC_FIELDS,
    HK_QUOTE_FIELDS,
    MARGIN_DAILY_FIELDS,
)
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


def target_part_gz_bytes() -> int:
    """单个 V2 CSV.gz 分片目标压缩体积（默认 3 MB，兼顾 Nginx 限制与连接效率）。"""
    try:
        mb = float(os.getenv("ENV_SYNC_PART_TARGET_MB") or "3.0")
        return max(256 * 1024, int(mb * 1024 * 1024))
    except ValueError:
        return 3 * 1024 * 1024


def _model_cols(model: Any, *, exclude: Set[str] = frozenset({"id"})) -> List[str]:
    return [c.key for c in sa_inspect(model).mapper.column_attrs if c.key not in exclude]


def _v2_table_specs() -> Dict[str, Dict[str, Any]]:
    """全部支持 V2 CSV.gz 直通的表规范。"""
    specs: Dict[str, Dict[str, Any]] = {
        # 基本信息
        "stock_basic_info": {
            "bundle": "stock_basic",
            "conflict_cols": ["code"],
            "fields": [
                "code", "name", "industry", "listing_date",
                "total_shares", "free_float_shares", "shares_updated_at", "collect_enabled",
            ],
        },
        "stock_basic_info_hk": {
            "bundle": "stock_basic",
            "conflict_cols": ["code"],
            "fields": [
                "code", "name", "create_date", "industry", "listing_date",
                "total_shares", "free_float_shares", "shares_updated_at", "collect_enabled",
            ],
        },
        "hk_index_basic_info": {
            "bundle": "stock_basic",
            "conflict_cols": ["code"],
            "fields": list(HK_INDEX_BASIC_FIELDS),
        },
        # 板块
        "industry_board_basic_info": {
            "bundle": "board_data",
            "conflict_cols": ["board_code"],
            "fields": ["board_code", "board_name", "create_date", "trade_observe_flag", "frontend_visible_flag", "board_code_source"],
        },
        "concept_board_basic_info": {
            "bundle": "board_data",
            "conflict_cols": ["board_code"],
            "fields": ["board_code", "board_name", "create_date", "trade_observe_flag", "frontend_visible_flag", "board_code_source"],
        },
        "index_board_basic_info": {
            "bundle": "board_data",
            "conflict_cols": ["board_code"],
            "fields": ["board_code", "board_name", "create_date", "trade_observe_flag", "frontend_visible_flag", "board_code_source"],
        },
        "industry_board_constituents": {
            "bundle": "board_data",
            "conflict_cols": ["board_code", "stock_code"],
            "fields": ["board_code", "stock_code", "stock_name", "updated_at"],
        },
        "concept_board_constituents": {
            "bundle": "board_data",
            "conflict_cols": ["board_code", "stock_code"],
            "fields": ["board_code", "stock_code", "stock_name", "updated_at"],
        },
        "index_board_constituents": {
            "bundle": "board_data",
            "conflict_cols": ["board_code", "stock_code"],
            "fields": ["board_code", "stock_code", "stock_name", "updated_at"],
        },
        # 行情
        "historical_quotes": {
            "bundle": "quotes",
            "date_col": "date",
            "date_mode": "iso_text",
            "conflict_cols": ["code", "date"],
            "fields": list(CN_QUOTE_FIELDS),
        },
        "historical_quotes_hk": {
            "bundle": "quotes",
            "date_col": "date",
            "date_mode": "iso_text",
            "conflict_cols": ["code", "date"],
            "fields": list(HK_QUOTE_FIELDS),
        },
        # 资金流 & 两融
        "stock_fund_flow_daily": {
            "bundle": "fund_flow",
            "date_col": "trade_date",
            "date_mode": "iso_text",
            "conflict_cols": ["code", "trade_date"],
            "fields": list(CN_FUND_FLOW_FIELDS),
        },
        "stock_fund_flow_daily_hk": {
            "bundle": "fund_flow",
            "date_col": "trade_date",
            "date_mode": "iso_text",
            "conflict_cols": ["code", "trade_date"],
            "fields": list(HK_FUND_FLOW_FIELDS),
        },
        "stock_fund_flow_em_daily": {
            "bundle": "fund_flow",
            "date_col": "trade_date",
            "date_mode": "iso_text",
            "conflict_cols": ["code", "trade_date"],
            "fields": list(EM_FUND_FLOW_FIELDS),
        },
        "stock_margin_daily": {
            "bundle": "fund_flow",
            "date_col": "trade_date",
            "date_mode": "iso_text",
            "conflict_cols": ["code", "trade_date"],
            "fields": list(MARGIN_DAILY_FIELDS),
        },
        # 复权因子 & 财务指标
        "stock_adj_factor": {
            "bundle": "adj_factors",
            "date_col": "trade_date",
            "date_mode": "date",
            "optional_date": True,
            "conflict_cols": ["code", "trade_date", "source"],
            "fields": list(ADJ_FACTOR_FIELDS),
        },
        "stock_fina_indicator": {
            "bundle": "fina_indicator",
            "date_mode": "fina_incremental",
            "optional_date": True,
            "conflict_cols": ["code", "end_date"],
            "fields": list(FINA_FIELDS),
        },
        # 原有预计算与复盘表
        "rs_ratings": {
            "bundle": "computed_results",
            "date_col": "date",
            "date_mode": "iso_text",
            "conflict_cols": ["code", "date", "market_type"],
            "fields": _model_cols(RSRatings),
        },
        "gms_signal_trace": {
            "bundle": "computed_results",
            "date_col": "date",
            "date_mode": "iso_text",
            "conflict_cols": ["code", "date", "market_type", "config_id"],
            "fields": _model_cols(GMSSignalTrace),
            "config_table": "gms_strategy_configs",
            "config_model": GMSStrategyConfig,
        },
        "urt_signal_trace": {
            "bundle": "computed_results",
            "date_col": "date",
            "date_mode": "iso_text",
            "conflict_cols": ["code", "date", "config_id"],
            "fields": _model_cols(URTSignalTrace),
            "config_table": "urt_strategy_configs",
            "config_model": URTStrategyConfig,
        },
        "csb_signal_trace": {
            "bundle": "computed_results",
            "date_col": "trade_date",
            "date_mode": "date",
            "conflict_cols": ["code", "trade_date", "config_id", "signal_type"],
            "fields": _model_cols(CSBSignalTrace),
            "config_table": "csb_strategy_configs",
            "config_model": CSBStrategyConfig,
        },
        "sbbr_signal_trace": {
            "bundle": "computed_results",
            "date_col": "trade_date",
            "date_mode": "date",
            "conflict_cols": ["code", "trade_date", "config_id"],
            "fields": _model_cols(SBBRSignalTrace),
            "config_table": "sbbr_strategy_configs",
            "config_model": SBBRStrategyConfig,
        },
        "rpe_signal_trace": {
            "bundle": "computed_results",
            "date_col": "trade_date",
            "date_mode": "date",
            "conflict_cols": ["code", "trade_date", "market_type", "config_id", "sector_id"],
            "fields": _model_cols(RPESignalTrace),
            "config_table": "rpe_strategy_configs",
            "config_model": RPEStrategyConfig,
        },
        "sepa_signal_trace": {
            "bundle": "computed_results",
            "date_col": "trade_date",
            "date_mode": "date",
            "conflict_cols": ["code", "trade_date"],
            "fields": _model_cols(SEPASignalTrace),
            "companion_tables": ["sepa_signal_scan"],
        },
        "sepa_signal_scan": {
            "bundle": "computed_results",
            "date_col": "trade_date",
            "date_mode": "date",
            "conflict_cols": ["trade_date"],
            "fields": _model_cols(SEPASignalScan),
        },
        "cupb_signal_trace": {
            "bundle": "computed_results",
            "date_col": "trade_date",
            "date_mode": "date",
            "conflict_cols": ["code", "trade_date", "config_id"],
            "fields": _model_cols(CupbSignalTrace),
            "config_table": "cupb_strategy_configs",
            "config_model": CupbStrategyConfig,
        },
        "index_historical_quotes": {
            "bundle": "computed_results",
            "date_col": "trade_date",
            "date_mode": "date",
            "conflict_cols": ["ts_code", "trade_date"],
            "fields": _model_cols(IndexHistoricalQuotes),
        },
        "board_fund_flow_daily": {
            "bundle": "computed_results",
            "date_col": "trade_date",
            "date_mode": "date",
            "conflict_cols": ["board_kind", "board_code_source", "board_code", "trade_date"],
            "fields": _model_cols(BoardFundFlowDaily),
        },
        "stock_zt_pool_daily": {
            "bundle": "computed_results",
            "date_col": "trade_date",
            "date_mode": "iso_text",
            "conflict_cols": ["code", "trade_date"],
            "fields": list(ZT_POOL_FIELDS),
        },
        "market_daily_review": {
            "bundle": "computed_results",
            "date_col": "trade_date",
            "date_mode": "iso_text",
            "conflict_cols": ["trade_date"],
            "fields": list(REVIEW_FIELDS),
        },
        "market_daily_mainline_hits": {
            "bundle": "computed_results",
            "date_col": "trade_date",
            "date_mode": "iso_text",
            "conflict_cols": ["trade_date", "board_type", "board_code"],
            "fields": list(MAINLINE_FIELDS),
        },
        "stock_recommend_brief": {
            "bundle": "computed_results",
            "date_col": "asof_date",
            "date_mode": "date",
            "conflict_cols": ["horizon", "asof_date"],
            "fields": _model_cols(StockRecommendBrief),
        },
        "stock_structure_idea": {
            "bundle": "computed_results",
            "date_col": "asof_date",
            "date_mode": "date",
            "conflict_cols": ["asof_date", "idea_key"],
            "fields": _model_cols(StockStructureIdea),
        },
        "smc_structure_events": {
            "bundle": "computed_results",
            "date_col": "trade_date",
            "date_mode": "date",
            "conflict_cols": ["code", "trade_date", "market_type", "period"],
            "fields": _smc_sync_fields(),
        },
    }
    # 合并 18 张补齐的每日采集表
    for tname, raw_spec in EXTRA_COMPUTED_RAW_SPECS.items():
        cfg_model = raw_spec.get("config_model")
        entry: Dict[str, Any] = {
            "bundle": "computed_results",
            "date_col": raw_spec["date_col"],
            "date_mode": "date" if raw_spec["date_col"] in (raw_spec.get("date_fields") or ()) else "iso_text",
            "conflict_cols": list(raw_spec["conflict_cols"]),
            "fields": list(raw_spec["fields"]),
        }
        if cfg_model is not None:
            entry["config_model"] = cfg_model
            entry["config_table"] = getattr(cfg_model, "__tablename__", "")
        specs[tname] = entry
    return specs


V2_SUPPORTED_RESOURCES: Set[str] = set(_v2_table_specs().keys())


class ChunkedCsvGzipWriter:
    """流式接收 PG COPY TO STDOUT (CSV, HEADER TRUE) 字节块，在 CSV 逻辑行边界按压缩体积切分。"""

    def __init__(
        self,
        *,
        parts_dir: Path,
        next_part_path: Callable[[], Tuple[Path, str]],
        target_gz_bytes: int,
        compresslevel: int = 3,
    ) -> None:
        self.parts_dir = parts_dir
        self.next_part_path = next_part_path
        self.target_gz_bytes = max(64 * 1024, int(target_gz_bytes))
        self.compresslevel = max(1, min(9, int(compresslevel)))

        self.header_bytes: Optional[bytes] = None
        self._buf = bytearray()
        self._in_quotes = False
        self._current_path: Optional[Path] = None
        self._current_name: str = ""
        self._current_file: Any = None
        self._current_gz: Any = None
        self._current_hasher: Any = None
        self._current_rows = 0
        self.emitted: List[Dict[str, Any]] = []

    def _open_new_part(self) -> None:
        path, name = self.next_part_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._current_path = path
        self._current_name = name
        self._current_file = path.open("wb")
        self._current_gz = gzip.GzipFile(
            fileobj=self._current_file, mode="wb", compresslevel=self.compresslevel
        )
        self._current_rows = 0
        if self.header_bytes:
            self._current_gz.write(self.header_bytes)

    def _close_current_part(self) -> None:
        if self._current_gz is None or self._current_file is None or self._current_path is None:
            return
        self._current_gz.close()
        self._current_file.close()
        path = self._current_path
        rows = self._current_rows
        name = self._current_name
        self._current_gz = None
        self._current_file = None
        self._current_path = None
        self._current_rows = 0
        if rows <= 0:
            try:
                path.unlink(missing_ok=True)
            except Exception:
                pass
            return
        h = hashlib.sha256()
        with path.open("rb") as f:
            for blk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(blk)
        self.emitted.append(
            {
                "name": name,
                "sha256": h.hexdigest(),
                "size": path.stat().st_size,
                "rows": rows,
            }
        )

    def _write_logical_line(self, line: bytes) -> None:
        if self.header_bytes is None:
            self.header_bytes = line
            return
        if self._current_gz is None:
            self._open_new_part()
        self._current_gz.write(line)
        self._current_rows += 1
        # 检查已写入磁盘的压缩字节数（近似估算，零额外压缩开销）
        if (
            self._current_rows % 200 == 0
            and self._current_file is not None
            and self._current_file.tell() >= self.target_gz_bytes
        ):
            self._close_current_part()

    def write(self, data: bytes) -> int:
        if not data:
            return 0
        # 使用 C 实现的 bytes.find(b'\n') + bytes.count(b'"') 扫描逻辑行尾，
        # 比 Python 逐字节循环快 30-50 倍（针对 urt_signal_trace 等百 MB 级 JSON 文本）。
        pos = 0
        start = 0
        n = len(data)
        in_q = self._in_quotes
        while pos < n:
            nl = data.find(b"\n", pos)
            if nl == -1:
                if data.count(b'"', pos, n) & 1:
                    in_q = not in_q
                break
            if data.count(b'"', pos, nl) & 1:
                in_q = not in_q
            if not in_q:
                if self._buf:
                    self._buf.extend(data[start : nl + 1])
                    self._write_logical_line(bytes(self._buf))
                    self._buf.clear()
                else:
                    self._write_logical_line(data[start : nl + 1])
                start = nl + 1
            pos = nl + 1
        if start < n:
            self._buf.extend(data[start:])
        self._in_quotes = in_q
        return n

    def finish(self) -> List[Dict[str, Any]]:
        if self._buf:
            self._write_logical_line(bytes(self._buf))
            self._buf.clear()
        self._close_current_part()
        return self.emitted


def _build_v2_select_sql(
    db: Session,
    table: str,
    spec: Dict[str, Any],
    *,
    start_date: Optional[str],
    end_date: Optional[str],
) -> Optional[str]:
    col_types = get_table_columns_info(db, table)
    if not col_types:
        return None

    # 过滤源库实际存在的列，并排除 ARRAY 残留列
    select_cols = [
        c
        for c in spec["fields"]
        if c in col_types and col_types[c].upper() != "ARRAY"
    ]
    if not select_cols:
        return None

    cfg_table = spec.get("config_table")
    has_cfg_join = bool(cfg_table and "config_id" in col_types and table_exists(db, cfg_table))

    if has_cfg_join:
        col_exprs = [f"t.{c}" for c in select_cols] + ["cfg.name AS config_name"]
        from_clause = f"FROM {table} t LEFT JOIN {cfg_table} cfg ON t.config_id = cfg.id"
        alias = "t."
    else:
        col_exprs = list(select_cols)
        from_clause = f"FROM {table}"
        alias = ""

    where_parts: List[str] = []
    date_mode = spec.get("date_mode")
    date_col = spec.get("date_col")
    if start_date and end_date:
        sd = str(start_date).strip()[:10]
        ed = str(end_date).strip()[:10]
        if date_mode == "fina_incremental":
            sd_ymd = sd.replace("-", "")
            ed_ymd = ed.replace("-", "")
            where_parts.append(
                f"(({alias}ann_date >= '{sd_ymd}' AND {alias}ann_date <= '{ed_ymd}') "
                f"OR ({alias}update_time >= '{sd} 00:00:00' AND {alias}update_time <= '{ed} 23:59:59.999999'))"
            )
        elif date_col and date_col in col_types:
            col_dt = col_types[date_col]
            if col_dt == "date":
                where_parts.append(
                    f"{alias}{date_col} >= DATE '{sd}' AND {alias}{date_col} <= DATE '{ed}'"
                )
            else:
                where_parts.append(
                    f"CAST({alias}{date_col} AS TEXT) >= '{sd}' AND CAST({alias}{date_col} AS TEXT) <= '{ed}'"
                )

    where_sql = (" WHERE " + " AND ".join(where_parts)) if where_parts else ""
    return f"SELECT {', '.join(col_exprs)} {from_clause}{where_sql}"


def export_table_v2_csv_parts(
    db: Session,
    *,
    table: str,
    start_date: Optional[str],
    end_date: Optional[str],
    parts_dir: Path,
    next_seq: Callable[[], int],
    compresslevel: int = 3,
) -> List[Dict[str, Any]]:
    """以 V2 CSV.gz 流式导出单张表（含伴随表，如 sepa_signal_trace -> sepa_signal_scan）。"""
    if not is_postgresql(db):
        raise RuntimeError("V2 CSV 导出仅支持 PostgreSQL")
    specs = _v2_table_specs()
    if table not in specs:
        return []

    targets = [table]
    for comp in specs[table].get("companion_tables") or []:
        if comp in specs:
            targets.append(comp)

    all_parts: List[Dict[str, Any]] = []
    target_bytes = target_part_gz_bytes()

    for tbl in targets:
        spec = specs[tbl]
        if not table_exists(db, tbl):
            logger.warning("v2_csv export skip missing table: %s", tbl)
            continue
        opt_sd = start_date if (start_date and end_date) else None
        opt_ed = end_date if (start_date and end_date) else None
        select_sql = _build_v2_select_sql(
            db, tbl, spec, start_date=opt_sd, end_date=opt_ed
        )
        if not select_sql:
            continue

        def _alloc_path(_tbl: str = tbl) -> Tuple[Path, str]:
            seq = next_seq()
            name = f"{seq:04d}.{_tbl}.csv.gz"
            return parts_dir / name, name

        writer = ChunkedCsvGzipWriter(
            parts_dir=parts_dir,
            next_part_path=_alloc_path,
            target_gz_bytes=target_bytes,
            compresslevel=compresslevel,
        )
        pg_copy_export_csv_to_stream(db, select_sql=select_sql, out_stream=writer)
        emitted = writer.finish()
        for meta in emitted:
            meta["format"] = "v2_csv"
            meta["table"] = tbl
            meta["bundle"] = spec["bundle"]
            meta["label"] = tbl
            meta["modules"] = [tbl]
            all_parts.append(meta)
    return all_parts


def import_v2_csv_part(
    db: Session,
    *,
    path: Path,
    meta: Dict[str, Any],
) -> Dict[str, Any]:
    """将单个 V2 CSV.gz 分片直接管道导入本地 PostgreSQL。"""
    table = str(meta.get("table") or "").strip()
    bundle_key = str(meta.get("bundle") or table)
    specs = _v2_table_specs()
    spec = specs.get(table)
    res = empty_result()
    if not spec:
        res["errors"].append(f"未知 V2 表: {table}")
        return {bundle_key: res}

    cfg_name_to_id: Optional[Dict[str, int]] = None
    cfg_model = spec.get("config_model")
    if cfg_model is not None:
        cfg_name_to_id = _cfg_id_by_name(db, cfg_model)

    cfg_table = spec.get("config_table")
    with gzip.open(path, "rb") as gz:
        pg_copy_upsert_csv_stream(
            db,
            table=table,
            conflict_cols=spec["conflict_cols"],
            csv_binary_stream=gz,
            result=res,
            skip_cols={"id", "config_name"},
            config_name_to_id=cfg_name_to_id,
            config_table=cfg_table,
        )
    return {bundle_key: res}
