# -*- coding: utf-8 -*-
"""出站 HTTP（连生产 env-sync 网关）。

本机部分环境中 httpx/requests（底层 urllib3）对生产 HTTPS 会触发 WinError 10054，
而标准库 http.client 稳定可用，故这里统一基于 http.client 实现：
- 线程局部 Keep-Alive 连接复用（避免 200+ 分片反复 TCP/TLS 握手）
- 共享 SSLContext（省去每次新建连接重新加载系统根证书开销）
- 响应 Content-Length 完整性校验（防公网半截截断）
- 幂等请求有限次指数退避重试（应对公网瞬断 / RemoteDisconnected / WinError 10054）
- 安全：拒绝私网 / 回环 / 链路本地等地址，降低 SSRF 风险。
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import logging
import os
import socket
import ssl
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

_SSL_CONTEXT_LOCK = threading.Lock()
_SHARED_SSL_CONTEXT: Optional[ssl.SSLContext] = None
_THREAD_LOCAL = threading.local()

_RETRYABLE_EXC = (
    http.client.HTTPException,
    ConnectionError,
    TimeoutError,
    socket.timeout,
    OSError,
)
_RETRYABLE_HTTP_STATUS = frozenset({502, 503, 504})


def _get_ssl_context() -> ssl.SSLContext:
    global _SHARED_SSL_CONTEXT
    if _SHARED_SSL_CONTEXT is None:
        with _SSL_CONTEXT_LOCK:
            if _SHARED_SSL_CONTEXT is None:
                _SHARED_SSL_CONTEXT = ssl.create_default_context()
    return _SHARED_SSL_CONTEXT


def _conn_pool() -> Dict[Tuple[str, str, int], http.client.HTTPConnection]:
    pool = getattr(_THREAD_LOCAL, "conns", None)
    if pool is None:
        pool = {}
        _THREAD_LOCAL.conns = pool
    return pool


def close_thread_connections() -> None:
    """关闭当前线程缓存的 Keep-Alive 连接。"""
    pool = getattr(_THREAD_LOCAL, "conns", None)
    if not pool:
        return
    for conn in list(pool.values()):
        try:
            conn.close()
        except Exception:
            pass
    pool.clear()


def _acquire_connection(
    scheme: str, host: str, port: int, timeout: float
) -> http.client.HTTPConnection:
    pool = _conn_pool()
    key = (scheme, host, port)
    conn = pool.get(key)
    if conn is not None:
        conn.timeout = timeout
        if conn.sock is not None:
            try:
                conn.sock.settimeout(timeout)
            except Exception:
                pass
        return conn
    if scheme == "https":
        conn = http.client.HTTPSConnection(
            host, port=port, timeout=timeout, context=_get_ssl_context()
        )
    else:
        conn = http.client.HTTPConnection(host, port=port, timeout=timeout)
    pool[key] = conn
    return conn


def _discard_connection(scheme: str, host: str, port: int) -> None:
    pool = _conn_pool()
    conn = pool.pop((scheme, host, port), None)
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass


@dataclass
class RemoteResponse:
    status_code: int
    text: str
    content: bytes = b""

    def json(self) -> Any:
        return json.loads(self.text or "null")


_BLOCKED_NETWORKS = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


def _ip_is_blocked(ip: ipaddress._BaseAddress) -> bool:
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    ):
        return True
    for net in _BLOCKED_NETWORKS:
        if ip in net:
            return True
    return False


def _allow_private_outbound() -> bool:
    """开发/测试或显式开关下允许访问内网（本地联调 env-sync）。"""
    flag = (os.getenv("ENV_SYNC_ALLOW_PRIVATE_URLS") or "").strip().lower()
    if flag in ("1", "true", "yes", "on"):
        return True
    env = (os.getenv("ENVIRONMENT") or "development").strip().lower()
    return env in ("development", "dev", "local", "test")


def assert_url_allowed_for_outbound(url: str) -> None:
    """校验出站 URL：仅 http(s)；生产默认拒绝内网/保留地址（防 SSRF）。"""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"不支持的 URL scheme: {parsed.scheme}")
    host = parsed.hostname
    if not host:
        raise ValueError(f"无效 URL: {url}")
    if _allow_private_outbound():
        return
    try:
        literal = ipaddress.ip_address(host)
        if _ip_is_blocked(literal):
            raise ValueError(f"禁止访问内网/保留地址: {host}")
        return
    except ValueError as e:
        if "禁止访问" in str(e):
            raise
        pass

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos: Sequence = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise ValueError(f"无法解析主机名: {host}") from e
    if not infos:
        raise ValueError(f"无法解析主机名: {host}")
    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if _ip_is_blocked(ip):
            raise ValueError(f"禁止访问内网/保留地址: {host} -> {addr}")


def _request(
    method: str,
    url: str,
    *,
    headers: Optional[Mapping[str, str]] = None,
    json_body: Any = None,
    raw_body: Optional[bytes] = None,
    timeout: float = 30.0,
    binary: bool = False,
    retries: int = 1,
) -> RemoteResponse:
    assert_url_allowed_for_outbound(url)
    parsed = urlparse(url)
    if not parsed.hostname:
        raise ValueError(f"无效 URL: {url}")

    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    body: Optional[bytes] = None
    hdrs: Dict[str, str] = {k: str(v) for k, v in (headers or {}).items()}
    hdrs.setdefault("Connection", "keep-alive")
    if raw_body is not None:
        body = raw_body
        hdrs["Content-Length"] = str(len(body))
    elif json_body is not None:
        body = json.dumps(json_body, ensure_ascii=False, default=str).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
        hdrs["Content-Length"] = str(len(body))

    scheme = parsed.scheme
    host = parsed.hostname
    port = parsed.port or (443 if scheme == "https" else 80)
    attempts = max(1, int(retries))
    last_exc: Optional[BaseException] = None

    for attempt in range(attempts):
        conn = _acquire_connection(scheme, host, port, timeout)
        try:
            conn.request(method.upper(), path, body=body, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()

            # 校验 Content-Length（若服务端声明了长度但读取截断，丢弃连接并重试）
            cl_hdr = resp.getheader("Content-Length")
            if cl_hdr is not None and method.upper() != "HEAD":
                try:
                    expected_len = int(cl_hdr.strip())
                    if expected_len >= 0 and len(raw) != expected_len:
                        raise http.client.IncompleteRead(raw, expected_len - len(raw))
                except ValueError:
                    pass

            # 若对端声明关闭连接，主动从池中移除
            conn_hdr = (resp.getheader("Connection") or "").lower()
            if resp.will_close or "close" in conn_hdr:
                _discard_connection(scheme, host, port)

            if resp.status in _RETRYABLE_HTTP_STATUS and attempt + 1 < attempts:
                _discard_connection(scheme, host, port)
                time.sleep(min(4.0, 0.5 * (2**attempt)))
                continue

            if binary:
                return RemoteResponse(status_code=resp.status, text="", content=raw)
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                text = raw.decode("utf-8", errors="replace")
            return RemoteResponse(status_code=resp.status, text=text, content=raw)
        except _RETRYABLE_EXC as e:
            last_exc = e
            _discard_connection(scheme, host, port)
            if attempt + 1 < attempts:
                logger.warning(
                    "env_sync http retry %d/%d %s %s: %s",
                    attempt + 1,
                    attempts,
                    method,
                    path,
                    e,
                )
                time.sleep(min(4.0, 0.5 * (2**attempt)))
                continue
            raise
        except Exception:
            _discard_connection(scheme, host, port)
            raise

    if last_exc is not None:
        raise last_exc
    raise RuntimeError(f"HTTP 请求失败: {method} {url}")


def get(
    url: str,
    *,
    headers: Optional[Mapping[str, str]] = None,
    timeout: float = 30.0,
    retries: int = 3,
) -> RemoteResponse:
    return _request("GET", url, headers=headers, timeout=timeout, retries=retries)


def get_bytes(
    url: str,
    *,
    headers: Optional[Mapping[str, str]] = None,
    timeout: float = 30.0,
    retries: int = 3,
) -> RemoteResponse:
    return _request(
        "GET", url, headers=headers, timeout=timeout, binary=True, retries=retries
    )


def post(
    url: str,
    *,
    headers: Optional[Mapping[str, str]] = None,
    json_body: Any = None,
    raw_body: Optional[bytes] = None,
    timeout: float = 30.0,
    retries: int = 1,
) -> RemoteResponse:
    return _request(
        "POST",
        url,
        headers=headers,
        json_body=json_body,
        raw_body=raw_body,
        timeout=timeout,
        retries=retries,
    )
