# -*- coding: utf-8 -*-
"""个股分析 Bundle 跨进程版本感知预压缩 LRU 缓存（P2）。

护栏设计：
1. 默认关闭（SSA_BUNDLE_CACHE_ENABLED=0），支持灰度开启与一键回滚；
2. 跨进程一致性：通过 PostgreSQL `analysis_cache_versions` 表的 (global, stock:{code})
   双版本校验，任意 worker/采集进程写库后递增版本即立刻失效，附加 TTL 兜底；
3. 按总字节上限淘汰（默认 32 MB/worker），预存 gzip 字节，按 Accept-Encoding 返回；
4. 防竞态：计算前读取版本，写入前复核版本未变；
5. 部分失败结果不写入缓存；同 Key 并发未命中做 Singleflight 合并。
"""

from __future__ import annotations

import gzip
import json
import logging
import os
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, Optional, Sequence, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# 算法/响应契约版本：发布变更时递增即可自然失效旧缓存
ALGORITHM_VERSION = "v3-csb-p2"


def is_bundle_cache_enabled() -> bool:
    raw = os.getenv("SSA_BUNDLE_CACHE_ENABLED", "0")
    return str(raw or "0").strip().lower() in ("1", "true", "yes", "on")


def _cache_max_bytes() -> int:
    try:
        mb = int(os.getenv("SSA_BUNDLE_CACHE_MAX_MB", "32"))
        return max(4, min(256, mb)) * 1024 * 1024
    except (TypeError, ValueError):
        return 32 * 1024 * 1024


def _cache_ttl_sec() -> float:
    try:
        sec = float(os.getenv("SSA_BUNDLE_CACHE_TTL_SEC", "300"))
        return max(10.0, min(86400.0, sec))
    except (TypeError, ValueError):
        return 300.0


def get_cache_versions(db: Session, code: str) -> Tuple[int, int]:
    """一次主键点查读取 (global_version, stock_version)；表不存在时优雅降级为 (0, 0)。"""
    stock_scope = f"stock:{str(code or '').strip()}"
    try:
        rows = db.execute(
            text(
                """
                SELECT scope, version
                FROM analysis_cache_versions
                WHERE scope IN ('global', :stock_scope)
                """
            ),
            {"stock_scope": stock_scope},
        ).fetchall()
        g_ver = 1
        s_ver = 0
        for sc, ver in rows:
            if sc == "global":
                g_ver = int(ver or 1)
            elif sc == stock_scope:
                s_ver = int(ver or 0)
        return g_ver, s_ver
    except Exception as e:
        logger.debug("get_cache_versions fallback: %s", e)
        try:
            db.rollback()
        except Exception:
            pass
        return 0, 0


def bump_cache_version(db: Session, *, scope: str = "global") -> None:
    """递增全局或单股缓存版本（写入口调用，事务提交后跨进程立即生效）。"""
    sc = str(scope or "global").strip()[:64] or "global"
    try:
        with db.begin_nested():
            db.execute(
                text(
                    """
                    INSERT INTO analysis_cache_versions (scope, version, updated_at)
                    VALUES (:scope, 2, NOW())
                    ON CONFLICT (scope)
                    DO UPDATE SET version = analysis_cache_versions.version + 1,
                                  updated_at = NOW()
                    """
                ),
                {"scope": sc},
            )
    except Exception as e:
        logger.debug("bump_cache_version skip scope=%s: %s", sc, e)


class _ByteBoundedGzipLRU:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: "OrderedDict[Tuple[Any, ...], Tuple[float, bytes]]" = OrderedDict()
        self._total_bytes: int = 0
        self._inflight: Dict[Tuple[Any, ...], threading.Event] = {}

    def get(self, key: Tuple[Any, ...]) -> Optional[bytes]:
        now = time.monotonic()
        ttl = _cache_ttl_sec()
        with self._lock:
            item = self._entries.get(key)
            if item is None:
                return None
            ts, gz_bytes = item
            if (now - ts) > ttl:
                self._entries.pop(key, None)
                self._total_bytes = max(0, self._total_bytes - len(gz_bytes))
                return None
            self._entries.move_to_end(key)
            return gz_bytes

    def put(self, key: Tuple[Any, ...], gz_bytes: bytes) -> None:
        max_b = _cache_max_bytes()
        size = len(gz_bytes)
        if size > max_b:
            return
        now = time.monotonic()
        with self._lock:
            old = self._entries.pop(key, None)
            if old is not None:
                self._total_bytes = max(0, self._total_bytes - len(old[1]))
            self._entries[key] = (now, gz_bytes)
            self._total_bytes += size
            while self._total_bytes > max_b and self._entries:
                _, (_, ev_bytes) = self._entries.popitem(last=False)
                self._total_bytes = max(0, self._total_bytes - len(ev_bytes))

    def acquire_singleflight(self, key: Tuple[Any, ...]) -> Tuple[bool, Optional[threading.Event]]:
        """返回 (is_leader, wait_event)。非 leader 等待 leader 完成再重查缓存。"""
        with self._lock:
            ev = self._inflight.get(key)
            if ev is not None:
                return False, ev
            self._inflight[key] = threading.Event()
            return True, None

    def release_singleflight(self, key: Tuple[Any, ...]) -> None:
        with self._lock:
            ev = self._inflight.pop(key, None)
            if ev is not None:
                ev.set()

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._total_bytes = 0


_BUNDLE_CACHE = _ByteBoundedGzipLRU()


def build_cache_key(
    *,
    code: str,
    market: str,
    requested_date: Optional[str],
    strategies: Sequence[str],
    global_ver: int,
    stock_ver: int,
) -> Tuple[Any, ...]:
    from datetime import datetime, timedelta, timezone

    # 未指定日期时纳入上海时区自然日，防止跨日或周末/交易日切换读到前一日集合竞价/最新日
    sh_today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    date_sem = (str(requested_date).strip()[:10] if requested_date else f"latest:{sh_today}")
    return (
        ALGORITHM_VERSION,
        str(code).strip(),
        str(market or "CN").upper(),
        date_sem,
        tuple(str(s).strip().lower() for s in strategies),
        int(global_ver),
        int(stock_ver),
    )


def serialize_and_compress(payload: Dict[str, Any]) -> bytes:
    raw = json.dumps(payload, ensure_ascii=False, default=str, separators=(",", ":")).encode("utf-8")
    return gzip.compress(raw, compresslevel=4)


def decompress_if_needed(gz_bytes: bytes, accept_encoding: str) -> Tuple[bytes, Dict[str, str]]:
    ae = str(accept_encoding or "").lower()
    headers = {"Vary": "Accept-Encoding"}
    if "gzip" in ae:
        headers["Content-Encoding"] = "gzip"
        return gz_bytes, headers
    return gzip.decompress(gz_bytes), headers


def get_cached_gz(key: Tuple[Any, ...]) -> Optional[bytes]:
    return _BUNDLE_CACHE.get(key)


def put_cached_gz(key: Tuple[Any, ...], gz_bytes: bytes) -> None:
    _BUNDLE_CACHE.put(key, gz_bytes)


def acquire_singleflight(key: Tuple[Any, ...]) -> Tuple[bool, Optional[threading.Event]]:
    return _BUNDLE_CACHE.acquire_singleflight(key)


def release_singleflight(key: Tuple[Any, ...]) -> None:
    _BUNDLE_CACHE.release_singleflight(key)


def clear_bundle_cache() -> None:
    _BUNDLE_CACHE.clear()
