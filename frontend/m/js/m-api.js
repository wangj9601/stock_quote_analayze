/**
 * 移动端统一请求层与格式化工具
 * - 复用 ../js/config.js 的 Config.getApiUrl()
 * - 自动附带 Bearer Token；GET 网络抖动指数退避重试（最多 2 次）
 * - 401 自动记录当前地址并跳转 /m/login.html?redirect=...
 * - 桥接 window.authFetch / window.smartFetch，无缝兼容 ../js/permission.js
 */
(function (win) {
    'use strict';

    var AUTH_REQUIRED_PREFIXES = [
        '/api/watchlist',
        '/api/auth/',
        '/api/analysis/',
        '/api/stock/history',
        '/api/trading_notes',
        '/api/user/',
        '/api/admin/',
        '/api/simtrade',
        '/api/stock/triple-volume-observe',
        '/api/stock/triple-volume-trade-observe',
        '/api/stock/gms-trade-observe',
        '/api/stock/gms-formal-trade',
        '/api/stock/trade-observe',
        '/api/stock/formal-trade',
        '/api/stock/urt-trade-observe',
        '/api/stock/urt-formal-trade',
        '/api/stock/vsb-observe-stocks',
        '/api/recommend',
        '/api/stock/trade-desk'
    ];

    function resolveUrl(pathOrUrl) {
        if (/^https?:\/\//i.test(pathOrUrl)) return pathOrUrl;
        if (win.Config && typeof win.Config.getApiUrl === 'function') {
            return win.Config.getApiUrl(pathOrUrl);
        }
        return pathOrUrl.charAt(0) === '/' ? pathOrUrl : ('/' + pathOrUrl);
    }

    function getToken() {
        try {
            return win.localStorage.getItem('access_token') || win.localStorage.getItem('token') || '';
        } catch (_) {
            return '';
        }
    }

    function getUserInfo() {
        try {
            var raw = win.localStorage.getItem('userInfo');
            return raw ? JSON.parse(raw) : null;
        } catch (_) {
            return null;
        }
    }

    function clearAuthStorage() {
        ['access_token', 'userInfo', 'token'].forEach(function (k) {
            try { win.localStorage.removeItem(k); } catch (_) {}
        });
    }

    var redirectingToLogin = false;

    function redirectToMobileLogin() {
        if (redirectingToLogin) return;
        if (win.location.pathname.indexOf('/m/login.html') !== -1) return;
        redirectingToLogin = true;
        var ret = encodeURIComponent(win.location.pathname + win.location.search + win.location.hash);
        win.location.replace('/m/login.html?redirect=' + ret);
    }

    function sleep(ms, signal) {
        return new Promise(function (resolve, reject) {
            if (signal && signal.aborted) {
                reject(new DOMException('Aborted', 'AbortError'));
                return;
            }
            var t = win.setTimeout(resolve, ms);
            if (signal) {
                signal.addEventListener('abort', function () {
                    win.clearTimeout(t);
                    reject(new DOMException('Aborted', 'AbortError'));
                }, { once: true });
            }
        });
    }

    async function rawRequest(pathOrUrl, options) {
        var opts = Object.assign({}, options || {});
        var url = resolveUrl(pathOrUrl);
        var method = String(opts.method || 'GET').toUpperCase();
        var retries = typeof opts.retries === 'number' ? opts.retries : (method === 'GET' ? 2 : 0);
        var skipRedirect = !!opts.skipRedirect;
        var timeoutMs = typeof opts.timeoutMs === 'number' ? opts.timeoutMs : 30000;

        var headers = Object.assign({}, opts.headers || {});
        var token = getToken();
        if (token && !headers.Authorization && !headers.authorization) {
            headers.Authorization = 'Bearer ' + token;
        }
        if (opts.body && typeof opts.body === 'object' && !(opts.body instanceof FormData)) {
            if (!headers['Content-Type'] && !headers['content-type']) {
                headers['Content-Type'] = 'application/json';
            }
            opts.body = JSON.stringify(opts.body);
        }

        var externalSignal = opts.signal;
        var attempt = 0;
        var lastError = null;
        while (attempt <= retries) {
            var controller = null;
            var timer = null;
            var timedOut = false;
            var activeSignal = externalSignal;
            var attemptOpts = Object.assign({}, opts, { headers: headers, method: method });
            delete attemptOpts.retries;
            delete attemptOpts.skipRedirect;
            delete attemptOpts.timeoutMs;
            if (!externalSignal && timeoutMs > 0 && typeof AbortController !== 'undefined') {
                controller = new AbortController();
                activeSignal = controller.signal;
                attemptOpts.signal = controller.signal;
                timer = win.setTimeout(function () {
                    timedOut = true;
                    controller.abort();
                }, timeoutMs);
            }
            try {
                var resp = await win.fetch(url, attemptOpts);
                if (timer) win.clearTimeout(timer);
                if (resp.status === 401) {
                    if (!skipRedirect && !MApi._redirecting401) {
                        MApi._redirecting401 = true;
                        clearAuthStorage();
                        redirectToMobileLogin();
                    }
                    return resp;
                }
                if (resp.status >= 500 && attempt < retries) {
                    attempt++;
                    await sleep(450 * Math.pow(2, attempt - 1), externalSignal);
                    continue;
                }
                return resp;
            } catch (err) {
                if (timer) win.clearTimeout(timer);
                lastError = err;
                if (err && err.name === 'AbortError') {
                    if (timedOut) {
                        var timeoutErr = new Error('请求超时，请稍后重试');
                        timeoutErr.name = 'AbortError';
                        throw timeoutErr;
                    }
                    throw err;
                }
                if (attempt < retries) {
                    attempt++;
                    await sleep(450 * Math.pow(2, attempt - 1), externalSignal);
                    continue;
                }
                throw lastError;
            }
        }
        throw lastError || new Error('网络请求失败');
    }

    async function requestJson(pathOrUrl, options) {
        var resp = await rawRequest(pathOrUrl, options);
        var text = await resp.text();
        var data = null;
        try {
            data = text ? JSON.parse(text) : {};
        } catch (_) {
            data = { raw: text };
        }
        if (!resp.ok) {
            var msg = (data && (data.detail || data.message || data.error)) || ('请求失败 (' + resp.status + ')');
            var err = new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
            err.status = resp.status;
            err.data = data;
            if (resp.status === 401 && MApi._redirecting401) {
                err.redirecting = true;
            }
            throw err;
        }
        return data;
    }

    function needsAuth(url) {
        var s = String(url || '');
        return AUTH_REQUIRED_PREFIXES.some(function (p) { return s.indexOf(p) !== -1; });
    }

    // 兼容 ../js/permission.js 所需的全局 authFetch / smartFetch
    win.authFetch = function (url, options) {
        return rawRequest(url, options);
    };
    win.smartFetch = function (url, options) {
        var opts = Object.assign({}, options || {});
        if (!needsAuth(url)) {
            opts.skipRedirect = true;
        }
        return rawRequest(url, opts);
    };

    var MApi = {
        resolveUrl: resolveUrl,
        getToken: getToken,
        getUserInfo: getUserInfo,
        isLoggedIn: function () { return !!getToken(); },
        clearAuth: clearAuthStorage,
        redirectToLogin: redirectToMobileLogin,
        fetch: rawRequest,
        json: requestJson,
        get: function (path, options) {
            return requestJson(path, Object.assign({ method: 'GET' }, options || {}));
        },
        post: function (path, body, options) {
            return requestJson(path, Object.assign({ method: 'POST', body: body }, options || {}));
        },
        put: function (path, body, options) {
            return requestJson(path, Object.assign({ method: 'PUT', body: body }, options || {}));
        },
        del: function (path, options) {
            return requestJson(path, Object.assign({ method: 'DELETE' }, options || {}));
        }
    };

    var MFormat = {
        escapeHtml: function (str) {
            return String(str == null ? '' : str)
                .replace(/&/g, '&amp;')
                .replace(/</g, '&lt;')
                .replace(/>/g, '&gt;')
                .replace(/"/g, '&quot;')
                .replace(/'/g, '&#39;');
        },
        trendClass: function (val) {
            if (val == null || val === '' || typeof val === 'boolean') return 'm-flat';
            var n = Number(val);
            if (!isFinite(n) || n === 0) return 'm-flat';
            return n > 0 ? 'm-up' : 'm-down';
        },
        trendBgClass: function (val) {
            if (val == null || val === '' || typeof val === 'boolean') return 'm-bg-flat';
            var n = Number(val);
            if (!isFinite(n) || n === 0) return 'm-bg-flat';
            return n > 0 ? 'm-bg-up' : 'm-bg-down';
        },
        price: function (val, digits) {
            if (val == null || val === '' || typeof val === 'boolean') return '--';
            var n = Number(val);
            if (!isFinite(n)) return '--';
            return n.toFixed(typeof digits === 'number' ? digits : 2);
        },
        pct: function (val, digits) {
            if (val == null || val === '' || typeof val === 'boolean') return '--';
            var n = Number(val);
            if (!isFinite(n)) return '--';
            var d = typeof digits === 'number' ? digits : 2;
            return (n > 0 ? '+' : '') + n.toFixed(d) + '%';
        },
        signed: function (val, digits) {
            if (val == null || val === '' || typeof val === 'boolean') return '--';
            var n = Number(val);
            if (!isFinite(n)) return '--';
            var d = typeof digits === 'number' ? digits : 2;
            return (n > 0 ? '+' : '') + n.toFixed(d);
        },
        amount: function (val) {
            if (val == null || val === '' || typeof val === 'boolean') return '--';
            var n = Number(val);
            if (!isFinite(n)) return '--';
            var abs = Math.abs(n);
            if (abs >= 1e8) return (n / 1e8).toFixed(2) + '亿';
            if (abs >= 1e4) return (n / 1e4).toFixed(2) + '万';
            return n.toFixed(0);
        },
        volume: function (val) {
            if (val == null || val === '' || typeof val === 'boolean') return '--';
            var n = Number(val);
            if (!isFinite(n)) return '--';
            var abs = Math.abs(n);
            if (abs >= 1e8) return (n / 1e8).toFixed(2) + '亿';
            if (abs >= 1e4) return (n / 1e4).toFixed(1) + '万';
            return n.toFixed(0);
        }
    };

    var _scrollLocks = {};
    var MScrollLock = {
        lock: function (token) {
            var key = String(token || 'default');
            _scrollLocks[key] = true;
            if (win.document && win.document.body) win.document.body.classList.add('m-scroll-locked');
        },
        unlock: function (token) {
            var key = String(token || 'default');
            delete _scrollLocks[key];
            if (!Object.keys(_scrollLocks).length && win.document && win.document.body) {
                win.document.body.classList.remove('m-scroll-locked');
            }
        }
    };

    win.MApi = MApi;
    win.MFormat = MFormat;
    win.MScrollLock = MScrollLock;
})(window);
