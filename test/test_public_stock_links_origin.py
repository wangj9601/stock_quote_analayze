"""管理端 publicStockLinks 的 admin→www 规则（用纯逻辑复刻，避免跑 Vite）。"""


def public_site_origin(hostname: str, protocol: str = "https:") -> str:
    if hostname in ("localhost", "127.0.0.1"):
        return ""
    if hostname.startswith("admin."):
        return f"{protocol}//www.{hostname[len('admin.') :]}"
    return ""


def public_page_url(path_and_query: str, hostname: str, protocol: str = "https:") -> str:
    raw = (path_and_query or "").strip() or "/"
    path = raw if raw.startswith("/") else f"/{raw}"
    origin = public_site_origin(hostname, protocol)
    return f"{origin}{path}" if origin else path


def test_admin_subdomain_maps_to_www():
    assert (
        public_site_origin("admin.xworld-wangxw.top")
        == "https://www.xworld-wangxw.top"
    )
    assert (
        public_site_origin("admin.icemaplecity.com") == "https://www.icemaplecity.com"
    )


def test_localhost_keeps_relative():
    assert public_site_origin("localhost") == ""
    assert public_page_url("/stock_sbbr_trace.html?code=000561", "localhost") == (
        "/stock_sbbr_trace.html?code=000561"
    )


def test_sbbr_history_url_on_admin():
    url = public_page_url(
        "/stock_sbbr_trace.html?code=000561&name=%E7%83%BD%E7%81%AB%E7%94%B5%E5%AD%90",
        "admin.xworld-wangxw.top",
    )
    assert url.startswith("https://www.xworld-wangxw.top/stock_sbbr_trace.html?")
    assert "code=000561" in url
