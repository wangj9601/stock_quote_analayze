/**
 * 移动端个人中心页控制器（m/js/profile.js）
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };

    function renderUserCard(user) {
        var card = doc.getElementById('mProfileUserCard');
        if (!card) return;
        if (!user) {
            card.innerHTML =
                '<div style="display:flex;align-items:center;justify-content:space-between;gap:12px;">' +
                    '<div><div style="font-size:16px;font-weight:700">未登录</div><div style="font-size:12px;color:var(--m-text-muted);margin-top:4px;">登录后同步自选股、交易计划与专属策略权限</div></div>' +
                    '<a class="m-btn m-btn-gold" href="/m/login.html?redirect=%2Fm%2Fprofile.html">去登录</a>' +
                '</div>';
            var logoutBtn = doc.getElementById('mLogoutBtn');
            if (logoutBtn) logoutBtn.classList.add('m-hidden');
            return;
        }
        var name = user.nickname || user.username || '用户';
        var sub = [user.username ? ('账号：' + user.username) : '', user.email || ''].filter(Boolean).join(' · ');
        card.innerHTML =
            '<div style="display:flex;align-items:center;gap:12px;">' +
                '<div class="m-topbar-avatar" style="width:46px;height:46px;font-size:18px;">' + esc(name.slice(0, 1).toUpperCase()) + '</div>' +
                '<div style="min-width:0;flex:1;">' +
                    '<div style="font-size:17px;font-weight:700" class="m-ellipsis">' + esc(name) + '</div>' +
                    '<div style="font-size:12px;color:var(--m-text-secondary);margin-top:3px;" class="m-ellipsis">' + esc(sub || '已登录') + '</div>' +
                '</div>' +
            '</div>';
    }

    function renderPermissions() {
        var roleBadge = doc.getElementById('mRoleBadge');
        var permTags = doc.getElementById('mPermTags');
        if (!win.PermissionEngine) return;
        var role = win.PermissionEngine.role;
        var roleName = (role && (role.name || role.code)) || '标准用户';
        if (roleBadge) roleBadge.textContent = roleName;

        var perms = Array.from(win.PermissionEngine.permissions || []);
        if (!permTags) return;
        if (!perms.length) {
            permTags.innerHTML = '<span style="font-size:12px;color:var(--m-text-muted)">暂无细粒度权限数据</span>';
            return;
        }
        var channels = perms.filter(function (p) { return /^channel\.[^.]+$/.test(p); });
        var showList = channels.length ? channels : perms.slice(0, 12);
        var registry = win.PERMISSION_REGISTRY || [];
        var nameByCode = {};
        registry.forEach(function (r) {
            if (r && r.code) nameByCode[r.code] = r.name || r.code;
        });
        function permLabel(code) {
            if (nameByCode[code]) return nameByCode[code];
            // 未注册时做可读兜底：channel.home → 首页频道
            var parts = String(code || '').split('.');
            if (parts[0] === 'channel' && parts.length === 2) {
                return parts[1] + ' 频道';
            }
            return code;
        }
        permTags.innerHTML = showList.map(function (code) {
            return '<span class="m-chip" style="height:26px;font-size:11px;" title="' + esc(code) + '">' + esc(permLabel(code)) + '</span>';
        }).join('') + (perms.length > showList.length ? '<span style="font-size:11px;color:var(--m-text-muted);align-self:center;">共 ' + perms.length + ' 项</span>' : '');
    }

    function initViewModeSegment() {
        var seg = doc.getElementById('mViewModeSegment');
        var hint = doc.getElementById('mViewModeHint');
        if (!seg) return;
        var current = win.BFViewportRouter ? win.BFViewportRouter.getMode() : 'auto';
        var labels = { auto: '当前：自动', mobile: '当前：手机版', desktop: '当前：桌面版' };
        if (hint) hint.textContent = labels[current] || '';

        seg.querySelectorAll('.m-segment-btn').forEach(function (btn) {
            btn.classList.toggle('active', btn.dataset.mode === current);
            btn.addEventListener('click', function () {
                var mode = btn.dataset.mode;
                seg.querySelectorAll('.m-segment-btn').forEach(function (b) {
                    b.classList.toggle('active', b.dataset.mode === mode);
                });
                if (hint) hint.textContent = labels[mode] || '';
                if (win.BFViewportRouter) {
                    if (mode === 'desktop') {
                        win.MUI.toast('正在切换为桌面版...', 'info');
                        win.BFViewportRouter.switchToDesktop();
                    } else {
                        win.BFViewportRouter.setMode(mode);
                        win.MUI.toast('已更新为：' + (mode === 'auto' ? '自动识别' : '始终手机版'), 'success');
                    }
                }
            });
        });
    }

    function openChangePasswordDrawer() {
        if (!win.MApi.isLoggedIn()) {
            win.MUI.toast('请先登录', 'warn');
            return;
        }
        var drawer = win.MDrawer.open({
            title: '修改密码',
            content:
                '<form id="mChangePwdForm">' +
                    '<div class="m-field"><label class="m-label">当前密码</label><input type="password" class="m-input" name="old_password" required autocomplete="current-password"></div>' +
                    '<div class="m-field"><label class="m-label">新密码（至少 6 位）</label><input type="password" class="m-input" name="new_password" required minlength="6" autocomplete="new-password"></div>' +
                    '<div class="m-field"><label class="m-label">确认新密码</label><input type="password" class="m-input" name="confirm_password" required minlength="6" autocomplete="new-password"></div>' +
                '</form>',
            footerHtml:
                '<button type="button" class="m-btn m-btn-ghost" style="flex:1" data-act="cancel">取消</button>' +
                '<button type="button" class="m-btn m-btn-gold" style="flex:1" data-act="submit">确认修改</button>'
        });

        drawer.footerEl.querySelector('[data-act="cancel"]').addEventListener('click', drawer.close);
        drawer.footerEl.querySelector('[data-act="submit"]').addEventListener('click', async function () {
            var form = drawer.bodyEl.querySelector('#mChangePwdForm');
            var oldPwd = form.old_password.value;
            var newPwd = form.new_password.value;
            var confirmPwd = form.confirm_password.value;
            if (!oldPwd || !newPwd) {
                win.MUI.toast('请填写完整密码信息', 'warn');
                return;
            }
            if (newPwd.length < 6) {
                win.MUI.toast('新密码至少 6 位', 'warn');
                return;
            }
            if (newPwd !== confirmPwd) {
                win.MUI.toast('两次输入的新密码不一致', 'error');
                return;
            }
            try {
                var qs = 'old_password=' + encodeURIComponent(oldPwd) + '&new_password=' + encodeURIComponent(newPwd);
                await win.MApi.put('/api/users/me/password?' + qs);
                win.MUI.toast('密码修改成功', 'success');
                drawer.close();
            } catch (err) {
                win.MUI.toast((err && err.message) || '修改密码失败', 'error');
            }
        });
    }

    doc.addEventListener('DOMContentLoaded', async function () {
        win.MShell.mountPrimary({ activeTab: 'more', title: '我的' });
        initViewModeSegment();

        var localUser = win.MApi.getUserInfo();
        renderUserCard(localUser);
        renderPermissions();

        if (win.MApi.isLoggedIn()) {
            try {
                var status = await win.MApi.get('/api/auth/status', { skipRedirect: true });
                if (status && status.user) {
                    win.localStorage.setItem('userInfo', JSON.stringify(status.user));
                    renderUserCard(status.user);
                }
            } catch (_) {}
            win.setTimeout(renderPermissions, 400);
        }

        doc.getElementById('mChangePwdBtn').addEventListener('click', openChangePasswordDrawer);
        doc.getElementById('mClearCacheBtn').addEventListener('click', function () {
            try {
                win.localStorage.removeItem('stockBasicInfo');
                win.localStorage.removeItem('bf_m_search_history');
            } catch (_) {}
            win.MUI.toast('本地缓存已清理', 'success');
        });
        doc.getElementById('mLogoutBtn').addEventListener('click', async function () {
            try {
                await win.MApi.post('/api/auth/logout', {}, { skipRedirect: true });
            } catch (_) {}
            win.MApi.clearAuth();
            try {
                win.localStorage.removeItem('userPermissions');
                win.localStorage.removeItem('userRole');
            } catch (_) {}
            win.MUI.toast('已退出登录', 'info');
            win.setTimeout(function () {
                win.location.replace('/m/login.html');
            }, 250);
        });
    });
})(window, document);
