# -*- coding: utf-8 -*-
"""PostgreSQL 原生 COPY -> TEMP STAGING -> INSERT ON CONFLICT 批量引擎。

核心设计约束：
1. 仅在 PostgreSQL 方言下启用；SQLite / 其它方言由调用方自动回退，保障内存单测兼容。
2. TEMP TABLE (ON COMMIT DROP) + COPY FROM STDIN + INSERT ... ON CONFLICT DO UPDATE
   严格处于同一事务内，提交即自动销毁临时表，无 WAL 膨胀、无残留。
3. 使用 FORMAT CSV + NULL '\\N'：
   - Python None -> 裸 \\N（PG 识别为 SQL NULL）
   - 字符串（含空串 ""、字面 "\\N"、含逗号/双引号/换行符、JSON/JSONB 文本）一律双引号包裹，
     内部双引号转义为 ""，100% 避免空串与 NULL 混淆及转义破坏。
4. 自动按目标表 information_schema.columns 过滤列，跳过目标库不存在的列或类型不兼容的
   历史残留列（例如 ARRAY），并自动排除非冲突键的自增 id。
5. 同批按 conflict_cols 去重（保留最后一条），避免 PG 报
   "ON CONFLICT DO UPDATE command cannot affect row a second time"。
6. 单批异常立即 rollback（杜绝 InFailedSqlTransaction），并支持调用方降级兜底。
"""

from __future__ import annotations

import csv
import io
import json
import logging
import math
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# 安全标识符校验，防止任何 SQL 拼接注入
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
DEFAULT_COPY_CHUNK = 10000
CSV_NULL_TOKEN = r"\N"


def _assert_ident(name: str) -> str:
    if not name or not _IDENT_RE.match(name):
        raise ValueError(f"非法 SQL 标识符: {name!r}")
    return name


def is_postgresql(db: Session) -> bool:
    bind = db.get_bind() if hasattr(db, "get_bind") else getattr(db, "bind", None)
    dialect = getattr(getattr(bind, "dialect", None), "name", "") or ""
    return dialect == "postgresql"


def get_table_columns_info(db: Session, table: str) -> Dict[str, str]:
    """查询 PostgreSQL public schema 下目标表的 {column_name: data_type}。"""
    _assert_ident(table)
    if not is_postgresql(db):
        return {}
    rows = db.execute(
        text(
            """
            SELECT column_name, data_type
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = :t
            ORDER BY ordinal_position
            """
        ),
        {"t": table},
    ).fetchall()
    return {str(r[0]): str(r[1]) for r in rows}


def _csv_escape_str(s: str) -> str:
    # PostgreSQL text/varchar 不允许 NUL 字节 (\x00)
    if "\x00" in s:
        s = s.replace("\x00", "")
    return '"' + s.replace('"', '""') + '"'


def _format_csv_cell(val: Any, col_type: Optional[str] = None) -> str:
    """将单个 Python 值格式化为 PostgreSQL COPY CSV (NULL '\\N') 单元格。"""
    if val is None:
        return CSV_NULL_TOKEN
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            return CSV_NULL_TOKEN
        return repr(val)
    if isinstance(val, Decimal):
        if val.is_nan() or val.is_infinite():
            return CSV_NULL_TOKEN
        return str(val)
    if isinstance(val, datetime):
        return _csv_escape_str(val.isoformat(sep=" "))
    if isinstance(val, date):
        return _csv_escape_str(val.isoformat())
    if isinstance(val, (dict, list)):
        return _csv_escape_str(json.dumps(val, ensure_ascii=False, default=str))
    if isinstance(val, (bytes, bytearray, memoryview)):
        return _csv_escape_str(bytes(val).decode("utf-8", errors="replace"))
    s = str(val)
    if col_type in ("json", "jsonb") and s == "":
        return CSV_NULL_TOKEN
    return _csv_escape_str(s)


def rows_to_csv_bytes(
    rows: Sequence[Dict[str, Any]],
    fields: Sequence[str],
    col_types: Optional[Dict[str, str]] = None,
) -> bytes:
    """将字典行序列编码为 PostgreSQL COPY CSV 字节流（无表头，NULL='\\N'）。"""
    types = col_types or {}
    lines: List[str] = []
    for row in rows:
        cells = [_format_csv_cell(row.get(f), types.get(f)) for f in fields]
        lines.append(",".join(cells))
    return ("\n".join(lines) + "\n").encode("utf-8") if lines else b""


def _dedupe_by_conflict(
    rows: Sequence[Dict[str, Any]],
    conflict_cols: Sequence[str],
) -> List[Dict[str, Any]]:
    """按冲突键去重，保留最后一条（保序）。"""
    if not rows or not conflict_cols:
        return list(rows)
    seen: Dict[Tuple[Any, ...], int] = {}
    out: List[Dict[str, Any]] = []
    for row in rows:
        key = tuple(row.get(c) for c in conflict_cols)
        if key in seen:
            out[seen[key]] = row
        else:
            seen[key] = len(out)
            out.append(row)
    return out


def pg_copy_upsert_dicts(
    db: Session,
    *,
    table: str,
    fields: Sequence[str],
    conflict_cols: Sequence[str],
    rows: Sequence[Dict[str, Any]],
    result: Dict[str, Any],
    chunk_size: int = DEFAULT_COPY_CHUNK,
    skip_cols: Optional[Set[str]] = None,
    fallback_fn: Optional[Callable[[List[Dict[str, Any]]], None]] = None,
    col_types_cache: Optional[Dict[str, Dict[str, str]]] = None,
) -> bool:
    """使用 PostgreSQL COPY -> TEMP TABLE -> INSERT ON CONFLICT DO UPDATE 批量合并字典行。

    返回值：True 表示已由 PG COPY 路径处理；False 表示非 PG 或目标表不存在（调用方决定是否报错/回退）。
    """
    if not is_postgresql(db):
        return False
    _assert_ident(table)
    if not rows:
        return True

    if col_types_cache is not None and table in col_types_cache:
        col_types = col_types_cache[table]
    else:
        col_types = get_table_columns_info(db, table)
        if col_types_cache is not None:
            col_types_cache[table] = col_types

    if not col_types:
        result["errors"].append(f"{table}: 目标库缺少表，请先执行迁移")
        return True

    skip = set(skip_cols or ())
    conflict_set = set(conflict_cols)
    # 校验冲突列全部存在
    for cc in conflict_cols:
        _assert_ident(cc)
        if cc not in col_types:
            result["errors"].append(f"{table}: 目标库缺少冲突列 {cc}")
            return True

    # 过滤目标库实际存在的列，并排除 ARRAY 等与标量不兼容的历史残留列
    effective_fields: List[str] = []
    for f in fields:
        _assert_ident(f)
        if f in skip and f not in conflict_set:
            continue
        if f not in col_types:
            continue
        # 避免历史库表残留 ARRAY 列（如 stock_basic_info_hk.shares_updated_at）导致整批 COPY 失败
        if col_types[f].upper() == "ARRAY" and f not in conflict_set:
            continue
        effective_fields.append(f)

    if not effective_fields:
        return True

    col_sql = ", ".join(effective_fields)
    conflict_sql = ", ".join(conflict_cols)
    update_cols = [f for f in effective_fields if f not in conflict_set]
    if update_cols:
        set_sql = ", ".join(f"{c} = EXCLUDED.{c}" for c in update_cols)
        conflict_action = f"DO UPDATE SET {set_sql}"
    else:
        conflict_action = "DO NOTHING"

    stg_name = f"_env_stg_{table}"[:60]
    _assert_ident(stg_name)

    merge_sql = f"""
        WITH upserted AS (
            INSERT INTO {table} ({col_sql})
            SELECT {col_sql} FROM {stg_name}
            ON CONFLICT ({conflict_sql}) {conflict_action}
            RETURNING (xmax = 0) AS is_insert
        )
        SELECT
            COALESCE(SUM(CASE WHEN is_insert THEN 1 ELSE 0 END), 0),
            COALESCE(SUM(CASE WHEN NOT is_insert THEN 1 ELSE 0 END), 0)
        FROM upserted
    """

    step = max(100, int(chunk_size))
    total_rows = list(rows)
    for i in range(0, len(total_rows), step):
        raw_chunk = total_rows[i : i + step]
        chunk = _dedupe_by_conflict(raw_chunk, conflict_cols)
        csv_bytes = rows_to_csv_bytes(chunk, effective_fields, col_types)
        if not csv_bytes:
            continue
        try:
            # 同一事务内完成：建临时表 -> COPY -> MERGE -> commit（自动 DROP 临时表）
            sa_conn = db.connection()
            raw_conn = sa_conn.connection
            with raw_conn.cursor() as cur:
                cur.execute(f"DROP TABLE IF EXISTS {stg_name}")
                cur.execute(
                    f"CREATE TEMP TABLE {stg_name} (LIKE {table} INCLUDING DEFAULTS) ON COMMIT DROP"
                )
                cur.copy_expert(
                    f"COPY {stg_name} ({col_sql}) FROM STDIN (FORMAT CSV, NULL '{CSV_NULL_TOKEN}')",
                    io.BytesIO(csv_bytes),
                )
                cur.execute(merge_sql)
                counts = cur.fetchone() or (0, 0)
            db.commit()
            result["created"] += int(counts[0] or 0)
            result["updated"] += int(counts[1] or 0)
        except Exception as e:
            logger.warning("pg_copy_upsert failed table=%s offset=%s: %s", table, i, e)
            try:
                db.rollback()
            except Exception:
                pass
            if fallback_fn is not None:
                result["errors"].append(f"{table} copy@{i}: {e}; fallback")
                try:
                    fallback_fn(raw_chunk)
                    db.commit()
                except Exception as fe:
                    try:
                        db.rollback()
                    except Exception:
                        pass
                    result["errors"].append(f"{table} fallback@{i}: {fe}")
            else:
                result["errors"].append(f"{table} copy@{i}: {e}")
    return True


def pg_copy_export_csv_to_stream(
    db: Session,
    *,
    select_sql: str,
    out_stream: Any,
) -> None:
    """将 PostgreSQL SELECT 结果直接通过 COPY TO STDOUT (FORMAT CSV, HEADER TRUE, NULL '\\N') 写入二进制流。

    注意：select_sql 必须由受信任内部逻辑构造且参数已安全转义/字面化。
    """
    if not is_postgresql(db):
        raise RuntimeError("pg_copy_export_csv_to_stream 仅支持 PostgreSQL")
    sa_conn = db.connection()
    raw_conn = sa_conn.connection
    copy_sql = (
        f"COPY ({select_sql}) TO STDOUT "
        f"(FORMAT CSV, HEADER TRUE, NULL '{CSV_NULL_TOKEN}')"
    )
    with raw_conn.cursor() as cur:
        cur.copy_expert(copy_sql, out_stream)


def pg_copy_upsert_csv_stream(
    db: Session,
    *,
    table: str,
    conflict_cols: Sequence[str],
    csv_binary_stream: Any,
    result: Dict[str, Any],
    skip_cols: Optional[Set[str]] = None,
    config_name_to_id: Optional[Dict[str, int]] = None,
    config_table: Optional[str] = None,
    col_types_cache: Optional[Dict[str, Dict[str, str]]] = None,
) -> bool:
    """将带表头的 CSV 二进制流（FORMAT CSV, HEADER TRUE, NULL '\\N'）直接导入 PostgreSQL 目标表。

    - 优先走 PostgreSQL 零解析直通管道：直接 COPY 全部列（含可选 config_name 临时列）到 TEMP TABLE，
      若需 config_name -> config_id 映射则在 PG SQL 层 JOIN config_table 完成，全程不经 Python 解析大 JSON。
    - 仅当源列与目标列不匹配（目标库缺列）时退回轻量 Python 列过滤。
    """
    if not is_postgresql(db):
        return False
    _assert_ident(table)

    if col_types_cache is not None and table in col_types_cache:
        col_types = col_types_cache[table]
    else:
        col_types = get_table_columns_info(db, table)
        if col_types_cache is not None:
            col_types_cache[table] = col_types

    if not col_types:
        result["errors"].append(f"{table}: 目标库缺少表，请先执行迁移")
        return True

    conflict_set = set(conflict_cols)
    for cc in conflict_cols:
        _assert_ident(cc)
        if cc not in col_types:
            result["errors"].append(f"{table}: 目标库缺少冲突列 {cc}")
            return True

    # 读取首行表头
    header_raw = csv_binary_stream.readline()
    if not header_raw:
        return True
    header_line = header_raw.decode("utf-8-sig").strip()
    if not header_line:
        return True
    src_cols = [c.strip() for c in next(csv.reader([header_line])) if c.strip()]
    if not src_cols:
        return True

    skip = set(skip_cols or ())
    has_cfg_name_col = "config_name" in src_cols
    need_cfg_map = (config_name_to_id is not None or bool(config_table)) and has_cfg_name_col

    # 决定最终写入的目标列
    target_cols: List[str] = []
    keep_indices: List[int] = []
    cfg_name_idx = src_cols.index("config_name") if has_cfg_name_col else -1
    cfg_id_idx = src_cols.index("config_id") if "config_id" in src_cols else -1

    for idx, c in enumerate(src_cols):
        if c == "config_name":
            continue
        _assert_ident(c)
        if c in skip and c not in conflict_set:
            continue
        if c not in col_types:
            continue
        if col_types[c].upper() == "ARRAY" and c not in conflict_set:
            continue
        target_cols.append(c)
        keep_indices.append(idx)

    if need_cfg_map and "config_id" not in target_cols and "config_id" in col_types:
        target_cols.append("config_id")

    if not target_cols:
        return True

    # 判断是否可以零解析直通（所有非 config_name 源列均在目标表中）
    non_cfg_src = [c for c in src_cols if c != "config_name"]
    can_sql_passthrough = (
        len(target_cols) == len(non_cfg_src)
        and target_cols == non_cfg_src
        and (not has_cfg_name_col or bool(config_table))
    )

    col_sql = ", ".join(target_cols)
    conflict_sql = ", ".join(conflict_cols)
    update_cols = [c for c in target_cols if c not in conflict_set]
    conflict_action = (
        "DO UPDATE SET " + ", ".join(f"{c} = EXCLUDED.{c}" for c in update_cols)
        if update_cols
        else "DO NOTHING"
    )
    stg_name = f"_env_stg_{table}"[:60]
    _assert_ident(stg_name)

    try:
        sa_conn = db.connection()
        raw_conn = sa_conn.connection
        with raw_conn.cursor() as cur:
            cur.execute(f"DROP TABLE IF EXISTS {stg_name}")
            cur.execute(
                f"CREATE TEMP TABLE {stg_name} (LIKE {table} INCLUDING DEFAULTS) ON COMMIT DROP"
            )
            if can_sql_passthrough:
                if has_cfg_name_col:
                    _assert_ident(str(config_table))
                    cur.execute(f"ALTER TABLE {stg_name} ADD COLUMN config_name TEXT")
                copy_cols_sql = ", ".join(src_cols)
                cur.copy_expert(
                    f"COPY {stg_name} ({copy_cols_sql}) FROM STDIN (FORMAT CSV, HEADER FALSE, NULL '{CSV_NULL_TOKEN}')",
                    csv_binary_stream,
                )
                if has_cfg_name_col and config_table:
                    # SQL 层完成 config_name -> config_id 映射（零 Python CSV 解析）
                    sel_exprs = [
                        "COALESCE(cfg.id, CASE WHEN NULLIF(TRIM(s.config_name), '') IS NULL THEN s.config_id ELSE NULL END) AS config_id"
                        if c == "config_id"
                        else f"s.{c}"
                        for c in target_cols
                    ]
                    conflict_exprs = [
                        "COALESCE(cfg.id, CASE WHEN NULLIF(TRIM(s.config_name), '') IS NULL THEN s.config_id ELSE NULL END)"
                        if c == "config_id"
                        else f"s.{c}"
                        for c in conflict_cols
                    ]
                    merge_sql = f"""
                        WITH mapped AS (
                            SELECT {', '.join(sel_exprs)}
                            FROM {stg_name} s
                            LEFT JOIN {config_table} cfg ON cfg.name = TRIM(s.config_name)
                            WHERE COALESCE(cfg.id, CASE WHEN NULLIF(TRIM(s.config_name), '') IS NULL THEN s.config_id ELSE NULL END) IS NOT NULL
                        ),
                        deduped AS (
                            SELECT DISTINCT ON ({conflict_sql}) {col_sql}
                            FROM mapped
                            ORDER BY {conflict_sql}
                        ),
                        upserted AS (
                            INSERT INTO {table} ({col_sql})
                            SELECT {col_sql} FROM deduped
                            ON CONFLICT ({conflict_sql}) {conflict_action}
                            RETURNING (xmax = 0) AS is_insert
                        )
                        SELECT
                            COALESCE(SUM(CASE WHEN is_insert THEN 1 ELSE 0 END), 0),
                            COALESCE(SUM(CASE WHEN NOT is_insert THEN 1 ELSE 0 END), 0)
                        FROM upserted
                    """
                    # 统计无法解析 config_name 而被跳过的行数
                    cur.execute(
                        f"""
                        SELECT COUNT(*) FROM {stg_name} s
                        LEFT JOIN {config_table} cfg ON cfg.name = TRIM(s.config_name)
                        WHERE COALESCE(cfg.id, CASE WHEN NULLIF(TRIM(s.config_name), '') IS NULL THEN s.config_id ELSE NULL END) IS NULL
                        """
                    )
                    skipped_cnt = int((cur.fetchone() or (0,))[0] or 0)
                    if skipped_cnt:
                        result["skipped"] += skipped_cnt
                        result["errors"].append(
                            f"{table}: {skipped_cnt} 行无法解析 config_name（请先同步对应策略配置）"
                        )
                else:
                    merge_sql = f"""
                        WITH upserted AS (
                            INSERT INTO {table} ({col_sql})
                            SELECT DISTINCT ON ({conflict_sql}) {col_sql}
                            FROM {stg_name}
                            ORDER BY {conflict_sql}
                            ON CONFLICT ({conflict_sql}) {conflict_action}
                            RETURNING (xmax = 0) AS is_insert
                        )
                        SELECT
                            COALESCE(SUM(CASE WHEN is_insert THEN 1 ELSE 0 END), 0),
                            COALESCE(SUM(CASE WHEN NOT is_insert THEN 1 ELSE 0 END), 0)
                        FROM upserted
                    """
            else:
                # 兜底路径：目标库缺列或未提供 config_table 时，轻量流式过滤
                text_in = io.TextIOWrapper(csv_binary_stream, encoding="utf-8", newline="")
                reader = csv.reader(text_in)
                out_buf = io.BytesIO()
                cfg_id_pos_in_target = (
                    target_cols.index("config_id") if "config_id" in target_cols else -1
                )
                for row in reader:
                    if not row:
                        continue
                    mapped_cid: Optional[int] = None
                    if need_cfg_map:
                        cname = row[cfg_name_idx].strip() if cfg_name_idx < len(row) else ""
                        if cname == CSV_NULL_TOKEN:
                            cname = ""
                        if cname and cname in (config_name_to_id or {}):
                            mapped_cid = config_name_to_id[cname]  # type: ignore[index]
                        else:
                            raw_cid = row[cfg_id_idx].strip() if (cfg_id_idx >= 0 and cfg_id_idx < len(row)) else ""
                            if raw_cid and raw_cid != CSV_NULL_TOKEN and not cname:
                                try:
                                    mapped_cid = int(raw_cid)
                                except ValueError:
                                    mapped_cid = None
                            if mapped_cid is None:
                                result["skipped"] += 1
                                result["errors"].append(
                                    f"{table}: 无法解析 config_name={cname!r}（请先同步对应策略配置）"
                                )
                                continue

                    out_cells: List[str] = []
                    for pos, src_i in enumerate(keep_indices):
                        if need_cfg_map and pos == cfg_id_pos_in_target:
                            out_cells.append(str(mapped_cid))
                            continue
                        val = row[src_i] if src_i < len(row) else CSV_NULL_TOKEN
                        if val == CSV_NULL_TOKEN:
                            out_cells.append(CSV_NULL_TOKEN)
                        else:
                            out_cells.append(_csv_escape_str(val))
                    if need_cfg_map and cfg_id_idx < 0:
                        out_cells.append(str(mapped_cid))
                    out_buf.write((",".join(out_cells) + "\n").encode("utf-8"))
                text_in.detach()
                out_buf.seek(0)
                if out_buf.getbuffer().nbytes > 0:
                    cur.copy_expert(
                        f"COPY {stg_name} ({col_sql}) FROM STDIN (FORMAT CSV, HEADER FALSE, NULL '{CSV_NULL_TOKEN}')",
                        out_buf,
                    )
                merge_sql = f"""
                    WITH upserted AS (
                        INSERT INTO {table} ({col_sql})
                        SELECT DISTINCT ON ({conflict_sql}) {col_sql}
                        FROM {stg_name}
                        ORDER BY {conflict_sql}
                        ON CONFLICT ({conflict_sql}) {conflict_action}
                        RETURNING (xmax = 0) AS is_insert
                    )
                    SELECT
                        COALESCE(SUM(CASE WHEN is_insert THEN 1 ELSE 0 END), 0),
                        COALESCE(SUM(CASE WHEN NOT is_insert THEN 1 ELSE 0 END), 0)
                    FROM upserted
                """
            cur.execute(merge_sql)
            counts = cur.fetchone() or (0, 0)
        db.commit()
        result["created"] += int(counts[0] or 0)
        result["updated"] += int(counts[1] or 0)
    except Exception as e:
        logger.warning("pg_copy_upsert_csv_stream failed table=%s: %s", table, e)
        try:
            db.rollback()
        except Exception:
            pass
        result["errors"].append(f"{table} csv_copy: {e}")
    return True
