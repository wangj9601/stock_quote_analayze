# -*- coding: utf-8 -*-
"""环境同步分片：按日导出并写入 gzip JSON。"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from backend_api.env_sync import allows_optional_date_range, needs_date_range
from backend_api.env_sync.artifacts import write_manifest
from backend_api.env_sync.pg_bulk import is_postgresql
from backend_api.env_sync.services import export_modules, normalize_modules
from backend_api.env_sync.services.user_accounts import iter_user_account_chunks
from backend_api.env_sync.v2_csv import V2_SUPPORTED_RESOURCES, export_table_v2_csv_parts


def max_job_parts() -> int:
    try:
        return max(1, int(os.getenv("ENV_SYNC_JOB_MAX_PARTS") or "400"))
    except ValueError:
        return 400


def job_row_chunk() -> int:
    try:
        return max(50, int(os.getenv("ENV_SYNC_JOB_ROW_CHUNK") or "10000"))
    except ValueError:
        return 10000


def gzip_compress_level() -> int:
    """默认 gzip level=3：兼顾 3.5 GiB 云主机 CPU 与压缩率；窄带宽可设 ENV_SYNC_GZIP_LEVEL=6。"""
    try:
        lv = int(os.getenv("ENV_SYNC_GZIP_LEVEL") or "3")
        return max(1, min(9, lv))
    except ValueError:
        return 3


def _parse_day(s: Optional[str]) -> Optional[date]:
    if not s:
        return None
    return datetime.strptime(str(s).strip()[:10], "%Y-%m-%d").date()


def _iter_days(start: date, end: date):
    cur = start
    while cur <= end:
        yield cur
        cur += timedelta(days=1)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_part_json(path: Path, payload: Dict[str, Any]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
    with gzip.open(path, "wb", compresslevel=gzip_compress_level()) as gz:
        gz.write(raw)
    return sha256_file(path)


def read_part_json(path: Path) -> Dict[str, Any]:
    with gzip.open(path, "rb") as gz:
        return json.loads(gz.read().decode("utf-8"))


def _count_rows(bundles: Dict[str, Any]) -> int:
    n = 0
    for b in (bundles or {}).values():
        items = (b or {}).get("items") or {}
        for v in items.values():
            if isinstance(v, list):
                n += len(v)
    return n


def _split_bundle_by_rows(
    bundle_key: str,
    bundle: Dict[str, Any],
    *,
    chunk_rows: int,
) -> List[Dict[str, Any]]:
    """若单 bundle 行数过大，按 items 中最大 list 切开。"""
    items = (bundle or {}).get("items") or {}
    if not items:
        return [bundle]
    # 找最大 list
    best_k = None
    best_n = 0
    for k, v in items.items():
        if isinstance(v, list) and len(v) > best_n:
            best_k, best_n = k, len(v)
    if best_k is None or best_n <= chunk_rows:
        return [bundle]
    out: List[Dict[str, Any]] = []
    rows = items[best_k]
    for i in range(0, len(rows), chunk_rows):
        part_items = dict(items)
        part_items[best_k] = rows[i : i + chunk_rows]
        # 其它 list 字段仅在第一片保留，避免重复放大；配置类通常单 list
        if i > 0:
            for k, v in list(part_items.items()):
                if k != best_k and isinstance(v, list):
                    part_items[k] = []
        nb = dict(bundle)
        nb["items"] = part_items
        out.append(nb)
    return out


def _pieces_for_bundle(
    bundle_key: str,
    bundle: Dict[str, Any],
    *,
    chunk_rows: int,
) -> List[Dict[str, Any]]:
    """用户与自选股按 username 切，避免把同一用户拆到两片后误删自选。"""
    if bundle_key == "user_accounts":
        return iter_user_account_chunks(bundle, chunk_rows=chunk_rows)
    return _split_bundle_by_rows(bundle_key, bundle, chunk_rows=chunk_rows)


def build_export_parts(
    db: Session,
    modules: Optional[Sequence[str]],
    *,
    start_date: Optional[str],
    end_date: Optional[str],
    dest: Path,
    env_label: str = "local",
    protocol: str = "v1",
) -> Dict[str, Any]:
    """按模块导出到 dest/parts/*.json.gz（v1）或 *.csv.gz（v2 PG 直通），并写 manifest.json。"""
    t_start = time.perf_counter()
    mods = normalize_modules(list(modules) if modules else None)
    dest = Path(dest)
    parts_dir = dest / "parts"
    parts_dir.mkdir(parents=True, exist_ok=True)

    use_v2 = (str(protocol or "v1").strip().lower() == "v2") and is_postgresql(db)
    v2_mods = [m for m in mods if use_v2 and m in V2_SUPPORTED_RESOURCES]
    v1_mods = [m for m in mods if m not in v2_mods]

    dated = [m for m in v1_mods if needs_date_range([m])]
    optional_dated = [
        m for m in v1_mods if not needs_date_range([m]) and allows_optional_date_range([m])
    ]
    undated = [
        m
        for m in v1_mods
        if not needs_date_range([m]) and not allows_optional_date_range([m])
    ]

    part_meta: List[Dict[str, Any]] = []
    export_warnings: List[str] = []
    seq = 0
    max_parts = max_job_parts()
    row_chunk = job_row_chunk()
    gz_level = gzip_compress_level()

    def _next_seq() -> int:
        nonlocal seq
        seq += 1
        if seq > max_parts:
            raise ValueError(
                f"分片数超过上限 ENV_SYNC_JOB_MAX_PARTS={max_parts}，请缩短日期或减少模块"
            )
        return seq

    def _emit(payload: Dict[str, Any], *, label: str) -> None:
        cur_seq = _next_seq()
        name = f"{cur_seq:04d}.{label}.json.gz"
        path = parts_dir / name
        digest = write_part_json(path, payload)
        bundles = payload.get("bundles") or {}
        part_meta.append(
            {
                "name": name,
                "format": "v1_json",
                "sha256": digest,
                "size": path.stat().st_size,
                "rows": _count_rows(bundles),
                "label": label,
                "modules": payload.get("modules") or list(bundles.keys()),
            }
        )

    def _collect_warnings(bundles: Dict[str, Any]) -> None:
        for bd in (bundles or {}).values():
            for w in (bd or {}).get("export_warnings") or []:
                export_warnings.append(str(w))

    # V2 PG 原生 COPY TO STDOUT (CSV) -> 流式 Gzip 直通
    if v2_mods:
        if any(needs_date_range([m]) for m in v2_mods):
            sd_chk = _parse_day(start_date)
            ed_chk = _parse_day(end_date)
            if not sd_chk or not ed_chk:
                raise ValueError("含行情/资金流/预计算模块时必须指定 start_date 与 end_date")
            if ed_chk < sd_chk:
                raise ValueError("end_date 不能早于 start_date")
        for tbl in v2_mods:
            emitted_v2 = export_table_v2_csv_parts(
                db,
                table=tbl,
                start_date=start_date,
                end_date=end_date,
                parts_dir=parts_dir,
                next_seq=_next_seq,
                compresslevel=gz_level,
            )
            part_meta.extend(emitted_v2)

    if undated:
        exported = export_modules(db, undated, start_date=None, end_date=None)
        bundles = exported.get("bundles") or {}
        _collect_warnings(bundles)
        for bk, bd in bundles.items():
            for piece in _pieces_for_bundle(bk, bd, chunk_rows=row_chunk):
                _emit(
                    {
                        "bundles": {bk: piece},
                        "modules": undated,
                        "date_range": exported.get("date_range"),
                    },
                    label=f"{bk}",
                )

    if optional_dated:
        # 复权因子/财务指标：若用户传入日期区间，透传该区间（增量过滤）；未传日期才全库导出
        opt_sd = start_date if (start_date and end_date) else None
        opt_ed = end_date if (start_date and end_date) else None
        exported = export_modules(db, optional_dated, start_date=opt_sd, end_date=opt_ed)
        bundles = exported.get("bundles") or {}
        _collect_warnings(bundles)
        for bk, bd in bundles.items():
            for piece in _pieces_for_bundle(bk, bd, chunk_rows=row_chunk):
                _emit(
                    {
                        "bundles": {bk: piece},
                        "modules": optional_dated,
                        "date_range": exported.get("date_range"),
                    },
                    label=f"{bk}",
                )

    if dated:
        sd = _parse_day(start_date)
        ed = _parse_day(end_date)
        if not sd or not ed:
            raise ValueError("含行情/资金流等模块时必须指定 start_date 与 end_date")
        if ed < sd:
            raise ValueError("end_date 不能早于 start_date")
        days = list(_iter_days(sd, ed))
        dated_emitted = 0
        last_empty_bundles: Optional[Tuple[str, Dict[str, Any]]] = None
        for day in days:
            ds = day.isoformat()
            exported = export_modules(db, dated, start_date=ds, end_date=ds)
            bundles = exported.get("bundles") or {}
            _collect_warnings(bundles)
            if not bundles:
                continue
            for bk, bd in bundles.items():
                if len(days) > 1 and _count_rows({bk: bd}) == 0:
                    # 多日区间中跳过休市/无数据空日，避免产生大量无用空分片与 HTTP 往返
                    last_empty_bundles = (ds, bundles)
                    continue
                for piece in _pieces_for_bundle(bk, bd, chunk_rows=row_chunk):
                    _emit(
                        {
                            "bundles": {bk: piece},
                            "modules": dated,
                            "date_range": {"start_date": ds, "end_date": ds},
                        },
                        label=f"{bk}.{ds}",
                    )
                    dated_emitted += 1
        # 若多日区间内所有天均无数据，保留 1 个空分片，避免下游报"导出结果为空"
        if dated_emitted == 0 and last_empty_bundles is not None:
            ds, bundles = last_empty_bundles
            for bk, bd in bundles.items():
                _emit(
                    {
                        "bundles": {bk: bd},
                        "modules": dated,
                        "date_range": {"start_date": ds, "end_date": ds},
                    },
                    label=f"{bk}.{ds}",
                )

    if export_warnings and not any((p.get("rows") or 0) > 0 for p in part_meta):
        detail = "; ".join(export_warnings)
        if len(detail) > 1500:
            detail = detail[:1500] + "…"
        raise RuntimeError(f"导出无数据: {detail}")

    export_ms = int((time.perf_counter() - t_start) * 1000)
    total_bytes = sum(int(p.get("size") or 0) for p in part_meta)
    total_rows = sum(int(p.get("rows") or 0) for p in part_meta)

    manifest = {
        "protocol_version": "v2" if use_v2 else "v1",
        "gzip_level": gz_level,
        "modules": mods,
        "start_date": start_date,
        "end_date": end_date,
        "part_count": len(part_meta),
        "parts": part_meta,
        "export_ms": export_ms,
        "bytes_gz": total_bytes,
        "rows_total": total_rows,
        "created_at": datetime.now().isoformat(sep=" ", timespec="seconds"),
        "env_label": env_label,
        "warnings": export_warnings,
    }
    write_manifest(dest, manifest)
    return manifest
