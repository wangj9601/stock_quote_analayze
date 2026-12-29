// API 地址策略：本地开发通常「静态页一个端口 + 后端 5000、无 Nginx」；生产经 Nginx 与页面同域，用相对路径 /api/...
// 强制覆盖：在加载本文件之后设置 window.API_BASE_URL = 'http://...'

function _isPrivateLanHostname(hostname) {
    if (!hostname) return false;
    if (hostname === 'localhost' || hostname === '127.0.0.1') return true;
    if (hostname.startsWith('192.168.')) return true;
    if (hostname.startsWith('10.')) return true;
    return /^172\.(1[6-9]|2[0-9]|3[01])\./.test(hostname);
}

/** 页面是否落在 80/443（或协议默认端口），多用于生产 Nginx */
function _isNginxLikeSitePort(port) {
    const p = String(port || '');
    return p === '' || p === '80' || p === '443';
}

/** 归一化 API_BASE_URL，兼容 `:5000` 这类不完整配置 */
function _normalizeApiBaseUrl(baseUrl) {
    let base = String(baseUrl || '').trim();
    if (!base) return '';
    if (base.startsWith(':')) {
        const protocol = window.location.protocol || 'http:';
        const host = window.location.hostname || 'localhost';
        base = `${protocol}//${host}${base}`;
    }
    return base.replace(/\/+$/, '');
}

const Config = {
    getEnvironment() {
        const hostname = window.location.hostname;

        if (hostname === 'www.icemaplecity.com' || hostname === 'icemaplecity.com' || hostname === 'erp.icemaplecity.com') {
            return 'production';
        }

        if (hostname === 'localhost' || hostname === '127.0.0.1' || hostname.startsWith('192.168.')) {
            return 'development';
        }

        return 'development';
    },

    /**
     * API 根地址（不含 /api 路径）。
     * - 空字符串：与页面同源，由 Nginx 反代 /api（生产或内网 80/443）。
     * - http(s)://host:5000：本地无 Nginx、前端与后端不同端口时使用。
     */
    getApiBaseUrl() {
        if (typeof window !== 'undefined' && typeof window.API_BASE_URL === 'string' && window.API_BASE_URL.length) {
            return _normalizeApiBaseUrl(window.API_BASE_URL);
        }

        const hostname = window.location.hostname;
        const protocol = window.location.protocol;
        const port = window.location.port;

        // 已知公网生产域名：一律走 Nginx，与页面同域
        if (hostname === 'www.icemaplecity.com' || hostname === 'icemaplecity.com' || hostname === 'erp.icemaplecity.com') {
            return '';
        }

        // 前端与后端同端口（例如后端托管静态页）
        if (String(port) === '5000') {
            return '';
        }

        // 本机：无 Nginx 时常见为 localhost:8000 + 后端 :5000
        if (hostname === 'localhost' || hostname === '127.0.0.1') {
            if (!_isNginxLikeSitePort(port)) {
                return _normalizeApiBaseUrl(`${protocol}//${hostname}:5000`);
            }
            return '';
        }

        // 内网 IP：80/443（或默认端口）视为前面有 Nginx；其它端口视为本地静态服务直连后端
        if (_isPrivateLanHostname(hostname)) {
            if (_isNginxLikeSitePort(port)) {
                return '';
            }
            return _normalizeApiBaseUrl(`${protocol}//${hostname}:5000`);
        }

        // 其它公网域名：默认生产同域 + Nginx
        return '';
    },

    getApiUrl(path) {
        const baseUrl = this.getApiBaseUrl();
        const apiPath = path.startsWith('/') ? path : `/${path}`;

        if (baseUrl) {
            return `${baseUrl}${apiPath}`;
        }
        return apiPath;
    },

    getEnvironmentInfo() {
        return {
            environment: this.getEnvironment(),
            hostname: window.location.hostname,
            protocol: window.location.protocol,
            apiBaseUrl: this.getApiBaseUrl()
        };
    }
};

window.Config = Config;

// =============================================================================
// 前端网站自动版本检测与无感刷新（PC 端与移动端共用，无需用户手动 Ctrl+F5）
// =============================================================================
(function setupFrontendAutoVersionRefresh() {
    if (typeof window === 'undefined' || typeof document === 'undefined') return;
    if (window.__FRONTEND_AUTO_REFRESH_INSTALLED__) return;
    window.__FRONTEND_AUTO_REFRESH_INSTALLED__ = true;

    const host = String(window.location.hostname || '').toLowerCase();
    // 本机单机调试（localhost / 127.0.0.1）不自动刷新，避免打断开发
    if (!host || host === 'localhost' || host === '127.0.0.1') return;

    const RELOADED_KEY = 'frontend_auto_reloaded_build_id';
    const CHECK_THROTTLE_MS = 30 * 1000;
    const POLL_INTERVAL_MS = 3 * 60 * 1000;

    let baselineBuildId = '';
    let lastCheckAt = 0;
    let reloading = false;

    function showRefreshBanner(text) {
        try {
            if (!document.body) return;
            const id = '__frontend_version_refresh_toast__';
            if (document.getElementById(id)) return;
            const el = document.createElement('div');
            el.id = id;
            el.textContent = text;
            el.style.cssText =
                'position:fixed;top:16px;left:50%;transform:translateX(-50%);z-index:2147483647;' +
                'background:rgba(15,23,42,0.92);color:#fff;padding:8px 16px;border-radius:6px;' +
                'font-size:13px;line-height:1.4;box-shadow:0 6px 20px rgba(0,0,0,0.22);' +
                'pointer-events:none;white-space:nowrap;';
            document.body.appendChild(el);
        } catch (_) {
            // ignore
        }
    }

    function triggerReload(targetBuildId) {
        if (reloading) return;
        try {
            const prev = sessionStorage.getItem(RELOADED_KEY);
            if (prev && prev === targetBuildId) return;
            sessionStorage.setItem(RELOADED_KEY, targetBuildId);
        } catch (_) {
            // ignore
        }
        reloading = true;
        showRefreshBanner('检测到系统已升级，正在自动刷新到最新版本…');
        window.setTimeout(function () {
            window.location.reload();
        }, 600);
    }

    async function fetchRemoteBuildId() {
        try {
            const resp = await fetch('/version.json?t=' + Date.now(), {
                method: 'GET',
                cache: 'no-store',
                headers: {
                    'Cache-Control': 'no-cache, no-store, must-revalidate',
                    'Pragma': 'no-cache'
                }
            });
            if (!resp.ok) return '';
            const ct = resp.headers.get('content-type') || '';
            if (ct.indexOf('json') === -1) return '';
            const data = await resp.json();
            return data && data.buildId ? String(data.buildId).trim() : '';
        } catch (_) {
            return '';
        }
    }

    async function checkVersion(force) {
        if (reloading) return;
        const now = Date.now();
        if (!force && now - lastCheckAt < CHECK_THROTTLE_MS) return;
        lastCheckAt = now;

        const remoteId = await fetchRemoteBuildId();
        if (!remoteId) return;

        if (!baselineBuildId) {
            baselineBuildId = remoteId;
            return;
        }
        if (remoteId !== baselineBuildId) {
            triggerReload(remoteId);
        }
    }

    // 首次加载记录当前版本基线
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', function () {
            void checkVersion(true);
        }, { once: true });
    } else {
        void checkVersion(true);
    }

    // 切回标签页 / 聚焦 / bfcache 恢复时检测
    document.addEventListener('visibilitychange', function () {
        if (document.visibilityState === 'visible') {
            void checkVersion(false);
        }
    });
    window.addEventListener('focus', function () {
        void checkVersion(false);
    });
    window.addEventListener('pageshow', function (ev) {
        if (ev && ev.persisted) {
            void checkVersion(true);
        }
    });

    // 常驻页面定时静默检测
    window.setInterval(function () {
        if (document.visibilityState === 'visible') {
            void checkVersion(false);
        }
    }, POLL_INTERVAL_MS);
})();
