/**
 * 移动端登录页控制器（m/js/login.js）
 */
(function (win, doc) {
    'use strict';

    function getSafeRedirect() {
        try {
            var params = new URLSearchParams(win.location.search || '');
            var raw = (params.get('redirect') || '').trim();
            if (!raw) return '/m/index.html';
            // 严禁反斜杠、控制字符、协议相对路径及跳回登录页，并通过 URL 同源校验防止开放重定向
            if (/[\r\n\\]/.test(raw) || /^\/[\\\/]/.test(raw)) return '/m/index.html';
            var resolved = new URL(raw, win.location.origin);
            if (resolved.origin === win.location.origin && resolved.pathname.indexOf('login.html') === -1) {
                return resolved.pathname + resolved.search + resolved.hash;
            }
        } catch (_) {}
        return '/m/index.html';
    }

    function showError(msg) {
        var el = doc.getElementById('mLoginError');
        if (!el) return;
        if (!msg) {
            el.classList.add('m-hidden');
            el.textContent = '';
        } else {
            el.textContent = msg;
            el.classList.remove('m-hidden');
        }
    }

    async function preloadStockCache() {
        try {
            if (win.localStorage.getItem('stockBasicInfo')) return;
            var res = await win.MApi.get('/api/stock/stock_basic_info_all', { skipRedirect: true, retries: 0, timeoutMs: 8000 });
            if (res && res.success && Array.isArray(res.data)) {
                win.localStorage.setItem('stockBasicInfo', JSON.stringify(res.data));
            }
        } catch (_) {}
    }

    doc.addEventListener('DOMContentLoaded', function () {
        var form = doc.getElementById('mLoginForm');
        var userInput = doc.getElementById('mUsername');
        var passInput = doc.getElementById('mPassword');
        var submitBtn = doc.getElementById('mLoginSubmit');
        var backHomeBtn = doc.getElementById('mBackHomeBtn');
        var switchDesktopBtn = doc.getElementById('mSwitchDesktopBtn');

        if (backHomeBtn) {
            backHomeBtn.addEventListener('click', function () {
                win.location.href = '/m/index.html';
            });
        }
        if (switchDesktopBtn) {
            switchDesktopBtn.addEventListener('click', function () {
                if (win.BFViewportRouter) {
                    win.BFViewportRouter.switchToDesktop();
                } else {
                    win.location.href = '/login.html?view=desktop';
                }
            });
        }

        // 软键盘弹出时确保当前输入框滚入视口
        [userInput, passInput].forEach(function (inp) {
            if (!inp) return;
            inp.addEventListener('focus', function () {
                win.setTimeout(function () {
                    try { inp.scrollIntoView({ block: 'center', behavior: 'smooth' }); } catch (_) {}
                }, 260);
            });
        });

        form.addEventListener('submit', async function (e) {
            e.preventDefault();
            showError('');
            var username = (userInput.value || '').trim();
            var password = passInput.value || '';
            if (!username || !password) {
                showError('请输入用户名和密码');
                return;
            }

            submitBtn.disabled = true;
            submitBtn.textContent = '登录中...';

            try {
                var result = await win.MApi.post('/api/auth/login', {
                    username: username,
                    password: password
                }, { skipRedirect: true });

                if (result && result.access_token && result.user) {
                    win.localStorage.setItem('access_token', result.access_token);
                    win.localStorage.setItem('userInfo', JSON.stringify(result.user));
                    if (win.PermissionEngine && Array.isArray(result.permissions)) {
                        win.PermissionEngine.setPermissions(result.permissions, result.role || null);
                    }
                    win.MUI.toast('登录成功', 'success');
                    preloadStockCache();
                    win.setTimeout(function () {
                        win.location.replace(getSafeRedirect());
                    }, 220);
                } else {
                    showError((result && (result.message || result.detail)) || '登录失败，请检查账号密码');
                    submitBtn.disabled = false;
                    submitBtn.textContent = '立即登录';
                }
            } catch (err) {
                showError((err && err.message) || '网络连接失败，请稍后重试');
                submitBtn.disabled = false;
                submitBtn.textContent = '立即登录';
            }
        });
    });
})(window, document);
