# -*- coding: utf-8 -*-
"""环境同步异步 Job 后台执行。"""

from __future__ import annotations

import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from backend_api.database import SessionLocal
from backend_api.env_sync import remote_http
from backend_api.env_sync.artifacts import ensure_job_dirs, read_manifest
from backend_api.env_sync.job_store import (
    claim_running_slot,
    get_job,
    release_running_slot,
    update_job,
)
from backend_api.env_sync.part_io import (
    build_export_parts,
    gzip_compress_level,
    read_part_json,
    sha256_file,
)
from backend_api.env_sync.services import import_modules
from backend_api.env_sync.v2_csv import import_v2_csv_part

logger = logging.getLogger(__name__)


def _preferred_pull_protocol() -> str:
    p = (os.getenv("ENV_SYNC_PROTOCOL") or "v2").strip().lower()
    return p if p in ("v1", "v2") else "v2"


def _download_workers() -> int:
    """默认并发下载 2 路，适配阿里云 2 核 / 3.5 GiB 同机生产规格。"""
    try:
        return max(1, min(6, int(os.getenv("ENV_SYNC_DOWNLOAD_WORKERS") or "2")))
    except ValueError:
        return 2


def _prod_headers(key: str) -> Dict[str, str]:
    return {
        "X-Env-Sync-Key": key,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def format_remote_export_failure(info: Optional[Dict[str, Any]]) -> str:
    """把生产 job 的 error_message 带回来。summary 失败时通常为空，不能当成错误正文。"""
    info = info or {}
    status = info.get("status")
    stage = (info.get("stage") or "").strip() if isinstance(info.get("stage"), str) else info.get("stage")
    raw_err = info.get("error_message") or ""
    if not raw_err:
        raw_err = info.get("message") or ""
    err = raw_err if isinstance(raw_err, str) else str(raw_err)
    err = err.strip()
    if len(err) > 1500:
        err = err[:1500] + "…"
    bits = [f"status={status}"]
    if stage:
        bits.append(f"stage={stage}")
    if err:
        bits.append(f"err={err}")
    else:
        summary = info.get("summary")
        if isinstance(summary, dict) and summary:
            bits.append(f"summary={summary}")
        elif summary not in (None, {}, []):
            bits.append(f"summary={summary}")
    return "生产导出未成功: " + " ".join(bits)


def _record_job_failure(db, job_id: str, exc: BaseException) -> None:
    """失败事务先 rollback，否则 update_job 的 commit 会被 InFailedSqlTransaction 吃掉。"""
    try:
        db.rollback()
    except Exception:
        pass
    try:
        update_job(
            db,
            job_id,
            status="failed",
            stage="failed",
            error_message=f"{type(exc).__name__}: {exc}",
        )
    except Exception:
        logger.exception("failed to persist job error job=%s", job_id)


def _merge_results(dst: Dict[str, Any], src: Dict[str, Any]) -> None:
    for k, v in (src or {}).items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            for kk, vv in v.items():
                if isinstance(vv, (int, float)) and isinstance(dst[k].get(kk), (int, float)):
                    dst[k][kk] = dst[k].get(kk, 0) + vv
                elif kk == "errors" and isinstance(vv, list):
                    dst[k].setdefault("errors", []).extend(vv)
                else:
                    dst[k][kk] = vv
        else:
            dst[k] = v


def start_thread(target: Callable, *, name: str) -> None:
    t = threading.Thread(target=target, name=name, daemon=True)
    t.start()


def run_server_export_job(job_id: str, *, protocol: str = "v1") -> None:
    """生产侧：异步 export 落盘。"""
    db = SessionLocal()
    direction = "async_export"
    try:
        row = get_job(db, job_id)
        if not row:
            return
        if not claim_running_slot(direction, job_id):
            update_job(
                db,
                job_id,
                status="failed",
                stage="failed",
                error_message="已有同方向异步任务在运行",
            )
            return
        if not update_job(db, job_id, status="running", stage="exporting", progress=5, message="开始导出"):
            return
        dest = ensure_job_dirs(job_id)
        update_job(db, job_id, artifact_dir=str(dest))
        row = get_job(db, job_id)
        if row and row.cancel_requested:
            update_job(db, job_id, status="failed", stage="cancelled", error_message="已取消")
            return
        manifest = build_export_parts(
            db,
            row.modules if row else None,
            start_date=row.start_date if row else None,
            end_date=row.end_date if row else None,
            dest=dest,
            env_label="prod",
            protocol=protocol,
        )
        warns = list(manifest.get("warnings") or [])
        done_msg = f"导出完成，共 {manifest.get('part_count', 0)} 片"
        if warns:
            done_msg += f"（{len(warns)} 条导出警告）"
        summary: Dict[str, Any] = {
            "manifest": {
                "protocol_version": manifest.get("protocol_version") or "v1",
                "gzip_level": manifest.get("gzip_level"),
                "part_count": manifest.get("part_count"),
                "parts": manifest.get("parts"),
                "export_ms": manifest.get("export_ms"),
                "bytes_gz": manifest.get("bytes_gz"),
                "rows_total": manifest.get("rows_total"),
            }
        }
        if warns:
            summary["warnings"] = warns[:20]
        update_job(
            db,
            job_id,
            status="succeeded",
            stage="ready",
            progress=100,
            message=done_msg,
            summary=summary,
        )
    except Exception as e:
        logger.exception("async_export failed job=%s", job_id)
        _record_job_failure(db, job_id, e)
    finally:
        release_running_slot(direction, job_id)
        db.close()


def run_admin_push_job(job_id: str, *, prod_base_url: str, sync_key: str) -> None:
    """客户端：本地分片导出并上传到生产 import。"""
    db = SessionLocal()
    direction = "async_push"
    try:
        row = get_job(db, job_id)
        if not row:
            return
        if not claim_running_slot(direction, job_id):
            update_job(
                db,
                job_id,
                status="failed",
                stage="failed",
                error_message="已有异步 Push 在运行",
            )
            return
        update_job(db, job_id, status="running", stage="exporting", progress=5, message="本地导出分片")
        dest = ensure_job_dirs(job_id)
        update_job(db, job_id, artifact_dir=str(dest))
        row = get_job(db, job_id)
        manifest = build_export_parts(
            db,
            row.modules if row else None,
            start_date=row.start_date if row else None,
            end_date=row.end_date if row else None,
            dest=dest,
        )
        parts = list(manifest.get("parts") or [])
        if not parts:
            update_job(
                db,
                job_id,
                status="failed",
                stage="failed",
                error_message="导出结果为空",
            )
            return

        base = prod_base_url.rstrip("/")
        headers = _prod_headers(sync_key)
        merged: Dict[str, Any] = {}
        total = len(parts)
        remote_import_job_id: Optional[str] = None
        for i, meta in enumerate(parts):
            row = get_job(db, job_id)
            if row and row.cancel_requested:
                update_job(db, job_id, status="failed", stage="cancelled", error_message="已取消")
                return
            name = meta["name"]
            path = dest / "parts" / name
            payload = read_part_json(path)
            progress = 10 + int(80 * (i / max(total, 1)))
            update_job(
                db,
                job_id,
                stage="uploading",
                progress=progress,
                message=f"上传 {i + 1}/{total}: {name}",
            )
            url = f"{base}/api/env-sync/v1/jobs/import"
            body: Dict[str, Any] = {
                "client_job_id": job_id,
                "part_name": name,
                "part_index": i + 1,
                "part_total": total,
                "bundles": payload.get("bundles") or {},
                "modules": payload.get("modules"),
            }
            if remote_import_job_id:
                body["job_id"] = remote_import_job_id
            resp = remote_http.post(url, headers=headers, json_body=body, timeout=600.0)
            if resp.status_code != 200:
                raise RuntimeError(
                    f"生产 import 分片失败 HTTP {resp.status_code}: {(resp.text or '')[:400]}"
                )
            try:
                data = resp.json() or {}
                if data.get("job_id"):
                    remote_import_job_id = str(data["job_id"])
                    update_job(db, job_id, remote_job_id=remote_import_job_id)
                _merge_results(merged, data.get("results") or {})
            except Exception:
                pass

        update_job(
            db,
            job_id,
            status="succeeded",
            stage="succeeded",
            progress=100,
            message=f"Push 完成，共 {total} 片",
            summary={"results": merged, "part_count": total},
        )
    except Exception as e:
        logger.exception("async_push failed job=%s", job_id)
        _record_job_failure(db, job_id, e)
    finally:
        remote_http.close_thread_connections()
        release_running_slot(direction, job_id)
        db.close()


def run_admin_pull_job(job_id: str, *, prod_base_url: str, sync_key: str) -> None:
    """客户端：请求生产异步 export，下载分片并本地 import。"""
    db = SessionLocal()
    direction = "async_pull"
    try:
        row = get_job(db, job_id)
        if not row:
            return
        if not claim_running_slot(direction, job_id):
            update_job(
                db,
                job_id,
                status="failed",
                stage="failed",
                error_message="已有异步 Pull 在运行",
            )
            return
        update_job(db, job_id, status="running", stage="request_export", progress=5, message="请求生产导出")
        base = prod_base_url.rstrip("/")
        headers = _prod_headers(sync_key)
        create_url = f"{base}/api/env-sync/v1/jobs/export"
        req_proto = _preferred_pull_protocol()
        create_body = {
            "modules": row.modules,
            "start_date": row.start_date,
            "end_date": row.end_date,
            "protocol": req_proto,
        }
        t_export_start = time.perf_counter()
        resp = remote_http.post(create_url, headers=headers, json_body=create_body, timeout=60.0)
        if resp.status_code != 200:
            raise RuntimeError(
                f"生产创建 export job 失败 HTTP {resp.status_code}: {(resp.text or '')[:400]}"
            )
        remote_id = (resp.json() or {}).get("job_id")
        if not remote_id:
            raise RuntimeError("生产未返回 job_id")
        update_job(db, job_id, remote_job_id=str(remote_id), stage="wait_export", message="等待生产导出")

        # 轮询生产 job（0.5s 轻量轮询，减少导出完成后的空等）
        status_url = f"{base}/api/env-sync/v1/jobs/{remote_id}"
        remote_status = None
        remote_summary = None
        last_info: Dict[str, Any] = {}
        for _ in range(14400):  # 最多约 2h（0.5s 间隔）
            row = get_job(db, job_id)
            if row and row.cancel_requested:
                update_job(db, job_id, status="failed", stage="cancelled", error_message="已取消")
                return
            st = remote_http.get(status_url, headers=headers, timeout=30.0)
            if st.status_code != 200:
                raise RuntimeError(
                    f"查询生产 job 失败 HTTP {st.status_code}: {(st.text or '')[:300]}"
                )
            info = st.json() or {}
            last_info = info
            remote_status = info.get("status")
            remote_summary = info.get("summary")
            prog = info.get("progress")
            update_job(
                db,
                job_id,
                progress=min(40, int(prog or 0) // 2 + 5),
                message=f"生产导出中: {info.get('stage') or remote_status}",
            )
            if remote_status in ("succeeded", "failed"):
                break
            time.sleep(0.5)
        if remote_status != "succeeded":
            if not last_info:
                last_info = {"status": remote_status, "summary": remote_summary}
            raise RuntimeError(format_remote_export_failure(last_info))
        export_wait_ms = int((time.perf_counter() - t_export_start) * 1000)

        # 下载分片（Keep-Alive 复用 + 默认 2 路并发，适配小规格生产机）
        dest = ensure_job_dirs(job_id)
        update_job(db, job_id, artifact_dir=str(dest), stage="downloading", progress=45, message="下载分片")
        remote_manifest: Dict[str, Any] = {}
        parts = []
        if isinstance(remote_summary, dict):
            remote_manifest = remote_summary.get("manifest") or {}
            parts = remote_manifest.get("parts") or []
        if not parts:
            st = remote_http.get(status_url, headers=headers, timeout=30.0)
            info = st.json() or {}
            remote_manifest = (info.get("summary") or {}).get("manifest") or {}
            parts = remote_manifest.get("parts") or []
        if not parts:
            # 若选中的日期范围在 V2 模式下无任何数据行，正常视为 0 行完成
            if (remote_manifest.get("protocol_version") == "v2") and int(remote_manifest.get("rows_total") or 0) == 0:
                update_job(
                    db,
                    job_id,
                    status="succeeded",
                    stage="succeeded",
                    progress=100,
                    message="Pull 完成（区间内无数据，0 片）",
                    summary={
                        "results": {},
                        "part_count": 0,
                        "remote_job_id": remote_id,
                        "metrics": {
                            "protocol_version": "v2",
                            "export_ms": remote_manifest.get("export_ms") or export_wait_ms,
                            "download_ms": 0,
                            "import_ms": 0,
                            "bytes_gz": 0,
                            "rows_total": 0,
                            "part_count": 0,
                            "gzip_level": remote_manifest.get("gzip_level") or gzip_compress_level(),
                        },
                    },
                )
                return
            raise RuntimeError("生产 manifest 无分片")

        parts_dir = dest / "parts"
        parts_dir.mkdir(parents=True, exist_ok=True)
        total = len(parts)
        t_dl_start = time.perf_counter()
        downloaded_bytes = 0

        def _download_one(meta: Dict[str, Any]) -> int:
            name = meta["name"]
            url = f"{base}/api/env-sync/v1/jobs/{remote_id}/parts/{name}"
            raw = remote_http.get_bytes(url, headers=headers, timeout=600.0, retries=3)
            if raw.status_code != 200:
                raise RuntimeError(f"下载分片失败 HTTP {raw.status_code}: {name}")
            path = parts_dir / name
            path.write_bytes(raw.content)
            expect = meta.get("sha256")
            if expect and sha256_file(path) != expect:
                raise RuntimeError(f"分片校验失败: {name}")
            return len(raw.content)

        workers = min(_download_workers(), total)
        if workers <= 1:
            for i, meta in enumerate(parts):
                row = get_job(db, job_id)
                if row and row.cancel_requested:
                    update_job(db, job_id, status="failed", stage="cancelled", error_message="已取消")
                    return
                update_job(
                    db,
                    job_id,
                    progress=45 + int(25 * (i / max(total, 1))),
                    message=f"下载 {i + 1}/{total}: {meta['name']}",
                )
                downloaded_bytes += _download_one(meta)
        else:
            done_cnt = 0

            def _worker(m: Dict[str, Any]) -> int:
                try:
                    return _download_one(m)
                finally:
                    remote_http.close_thread_connections()

            with ThreadPoolExecutor(max_workers=workers) as pool:
                fut_map = {pool.submit(_worker, m): m for m in parts}
                for fut in as_completed(fut_map):
                    m = fut_map[fut]
                    downloaded_bytes += fut.result()
                    done_cnt += 1
                    row = get_job(db, job_id)
                    if row and row.cancel_requested:
                        update_job(db, job_id, status="failed", stage="cancelled", error_message="已取消")
                        return
                    update_job(
                        db,
                        job_id,
                        progress=45 + int(25 * (done_cnt / max(total, 1))),
                        message=f"下载 {done_cnt}/{total}: {m['name']}",
                    )
        download_ms = int((time.perf_counter() - t_dl_start) * 1000)

        # 本地导入（自动识别 v2_csv / v1_json）
        update_job(db, job_id, stage="importing", progress=75, message="本地导入")
        t_imp_start = time.perf_counter()
        merged: Dict[str, Any] = {}
        rows_total = 0
        for i, meta in enumerate(parts):
            row = get_job(db, job_id)
            if row and row.cancel_requested:
                update_job(db, job_id, status="failed", stage="cancelled", error_message="已取消")
                return
            name = meta["name"]
            rows_total += int(meta.get("rows") or 0)
            if meta.get("format") == "v2_csv" or name.endswith(".csv.gz"):
                part_res = import_v2_csv_part(db, path=parts_dir / name, meta=meta)
                _merge_results(merged, part_res)
            else:
                payload = read_part_json(parts_dir / name)
                result = import_modules(
                    db,
                    payload.get("bundles") or {},
                    modules=payload.get("modules"),
                )
                _merge_results(merged, result.get("results") or result or {})
            update_job(
                db,
                job_id,
                progress=75 + int(20 * ((i + 1) / max(total, 1))),
                message=f"导入 {i + 1}/{total}: {name}",
            )
        import_ms = int((time.perf_counter() - t_imp_start) * 1000)

        proto_used = remote_manifest.get("protocol_version") or (
            "v2" if any(m.get("format") == "v2_csv" for m in parts) else "v1"
        )
        metrics = {
            "protocol_version": proto_used,
            "export_ms": remote_manifest.get("export_ms") or export_wait_ms,
            "export_wait_ms": export_wait_ms,
            "download_ms": download_ms,
            "import_ms": import_ms,
            "bytes_gz": downloaded_bytes,
            "rows_total": rows_total,
            "part_count": total,
            "gzip_level": remote_manifest.get("gzip_level") or gzip_compress_level(),
        }
        update_job(
            db,
            job_id,
            status="succeeded",
            stage="succeeded",
            progress=100,
            message=f"Pull 完成（{proto_used}），共 {total} 片",
            summary={
                "results": merged,
                "part_count": total,
                "remote_job_id": remote_id,
                "metrics": metrics,
            },
        )
    except Exception as e:
        logger.exception("async_pull failed job=%s", job_id)
        _record_job_failure(db, job_id, e)
    finally:
        remote_http.close_thread_connections()
        release_running_slot(direction, job_id)
        db.close()
