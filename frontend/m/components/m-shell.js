/**
 * 移动端公共壳层组件（m-shell.js）
 * - 一级频道壳层：48px 顶栏（标题 + 胶囊搜股 + 个人头像）+ 56px 底部 5-Tab + 「更多」九宫格
 * - 二级详情壳层：48px 返回顶栏（返回 + 双行标题 + 快捷动作），不挂底部 5-Tab
 * - 全局搜股浮层（本地缓存 + /api/stock/list + 搜索历史）
 * - 按需 SMC 轻提示条、策略叠层选择条、权限引擎初始化
 */
(function (win, doc) {
    'use strict';

    var SEARCH_HISTORY_KEY = 'bf_m_search_history';

    var PRIMARY_TABS = [
        {
            key: 'home',
            label: '首页',
            href: '/m/index.html',
            perm: 'channel.home',
            icon: '<svg viewBox="0 0 24 24"><path d="M3 10.5L12 3l9 7.5"/><path d="M5 9.5V20h14V9.5"/></svg>'
        },
        {
            key: 'watchlist',
            label: '自选',
            href: '/m/watchlist.html',
            perm: 'channel.watchlist',
            icon: '<svg viewBox="0 0 24 24"><polygon points="12 3 15 9 21 9.8 16.5 14 17.7 20 12 17 6.3 20 7.5 14 3 9.8 9 9 12 3"/></svg>'
        },
        {
            key: 'markets',
            label: '行情',
            href: '/m/markets.html',
            perm: 'channel.quotes',
            icon: '<svg viewBox="0 0 24 24"><path d="M3 17l6-6 4 4 8-8"/><path d="M15 7h6v6"/></svg>'
        },
        {
            key: 'screening',
            label: '选股',
            href: '/m/screening.html',
            perm: 'channel.screening',
            icon: '<svg viewBox="0 0 24 24"><path d="M4 5h16l-6 7v6l-4 2v-8L4 5z"/></svg>'
        },
        {
            key: 'more',
            label: '更多',
            href: '#more',
            perm: '',
            icon: '<svg viewBox="0 0 24 24"><rect x="4" y="4" width="6" height="6" rx="1"/><rect x="14" y="4" width="6" height="6" rx="1"/><rect x="4" y="14" width="6" height="6" rx="1"/><rect x="14" y="14" width="6" height="6" rx="1"/></svg>'
        }
    ];

    var MORE_ITEMS = [
        { label: '分析', href: '/m/analysis.html', icon: '研', perm: 'channel.analyze' },
        { label: '交易', href: '/m/trade.html', icon: '交', perm: 'channel.trade' },
        { label: 'AI助手', href: '#agent', icon: '助', perm: '', action: 'agent' },
        { label: '我的', href: '/m/profile.html', icon: '我', perm: '' },
        { label: '五日涨跌', href: '/m/five_day_change_calculator.html', icon: '算', perm: '' },
        { label: '三倍量观察', href: '/m/triple_volume_observe.html', icon: '量', perm: 'channel.screening' },
        { label: '资讯', href: '/m/news.html', icon: '讯', perm: 'channel.news' }
    ];

    var agentLoading = null;

    function assetPrefix() {
        return (win.location.pathname || '').indexOf('/m/') === 0 ? '../' : '';
    }

    function loadCssOnce(href) {
        if (doc.querySelector('link[href="' + href + '"]')) return;
        var link = doc.createElement('link');
        link.rel = 'stylesheet';
        link.href = href;
        doc.head.appendChild(link);
    }

    function loadScriptOnce(src) {
        return new Promise(function (resolve, reject) {
            if (doc.querySelector('script[src="' + src + '"]')) {
                resolve();
                return;
            }
            var el = doc.createElement('script');
            el.src = src;
            el.onload = function () { resolve(); };
            el.onerror = function () { reject(new Error('脚本加载失败: ' + src)); };
            doc.body.appendChild(el);
        });
    }

    function ensureAgent() {
        if (win.BuiltinAgent) return Promise.resolve(win.BuiltinAgent);
        if (agentLoading) return agentLoading;
        var prefix = assetPrefix();
        loadCssOnce(prefix + 'css/agent_drawer.css?v=20261223e');
        loadCssOnce('/m/css/m-agent.css?v=20261223e');
        agentLoading = loadScriptOnce(prefix + 'js/agent_drawer.js?v=20261223e').then(function () {
            if (win.BuiltinAgent && typeof win.BuiltinAgent.init === 'function') {
                win.BuiltinAgent.init();
            }
            return win.BuiltinAgent;
        }).catch(function (err) {
            agentLoading = null;
            throw err;
        });
        return agentLoading;
    }

    function openAgent() {
        if (win.MApi && typeof win.MApi.isLoggedIn === 'function' && !win.MApi.isLoggedIn()) {
            if (win.MUI) win.MUI.toast('请先登录后使用 AI 投研助手', 'warn');
            win.setTimeout(function () {
                if (win.MApi && typeof win.MApi.redirectToLogin === 'function') {
                    win.MApi.redirectToLogin();
                }
            }, 300);
            return;
        }
        ensureAgent().then(function (agent) {
            if (agent && typeof agent.open === 'function') agent.open();
            else if (win.MUI) win.MUI.toast('AI 助手加载失败', 'error');
        }).catch(function (err) {
            if (win.MUI) win.MUI.toast((err && err.message) || 'AI 助手加载失败', 'error');
        });
    }

    function agentBtnHtml() {
        return '<button type="button" class="m-topbar-icon-btn m-agent-trigger" aria-label="打开 AI 投研助手" title="AI助手">助</button>';
    }

    function bindAgentButtons(root) {
        var scope = root || doc;
        scope.querySelectorAll('.m-agent-trigger').forEach(function (btn) {
            if (btn.dataset.agentBound === '1') return;
            btn.dataset.agentBound = '1';
            btn.addEventListener('click', function (e) {
                e.preventDefault();
                openAgent();
            });
        });
    }

    function esc(s) {
        if (win.MFormat) return win.MFormat.escapeHtml(s);
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function getUserInitial() {
        try {
            var u = win.MApi ? win.MApi.getUserInfo() : null;
            if (u && (u.username || u.nickname || u.name)) {
                return String(u.nickname || u.username || u.name).slice(0, 1).toUpperCase();
            }
        } catch (_) {}
        return '登';
    }

    function hasPerm(code) {
        if (!code) return true;
        if (win.PermissionEngine && typeof win.PermissionEngine.has === 'function') {
            return win.PermissionEngine.has(code);
        }
        return true;
    }

    function initPermissions() {
        if (!win.PermissionEngine) return;
        try {
            win.PermissionEngine.loadFromCache();
            var hasCachedPerms = win.PermissionEngine.permissions && win.PermissionEngine.permissions.size > 0;
            // 仅在已有权限数据时应用，避免未登录/空缓存时 guardChannel 将首页循环重定向至 index.html?denied=1
            if (hasCachedPerms) {
                win.PermissionEngine.applyToPage();
            }
            if (win.MApi && win.MApi.isLoggedIn()) {
                win.PermissionEngine.init();
            }
        } catch (_) {}
    }

    function getSearchHistory() {
        try {
            var raw = win.localStorage.getItem(SEARCH_HISTORY_KEY);
            var arr = raw ? JSON.parse(raw) : [];
            return Array.isArray(arr) ? arr.slice(0, 12) : [];
        } catch (_) {
            return [];
        }
    }

    function saveSearchHistory(item) {
        if (!item || !item.code) return;
        var list = getSearchHistory().filter(function (x) { return x.code !== item.code; });
        list.unshift({ code: item.code, name: item.name || '', market: item.market || '' });
        try {
            win.localStorage.setItem(SEARCH_HISTORY_KEY, JSON.stringify(list.slice(0, 12)));
        } catch (_) {}
    }

    async function searchStocks(keyword) {
        var kw = String(keyword || '').trim();
        if (!kw) return [];
        var kwLower = kw.toLowerCase();

        // 优先命中本地股票基础信息缓存
        try {
            var cached = win.localStorage.getItem('stockBasicInfo');
            if (cached) {
                var all = JSON.parse(cached);
                if (Array.isArray(all) && all.length) {
                    var matched = all.filter(function (s) {
                        var c = String(s.code || s.symbol || '').toLowerCase();
                        var n = String(s.name || '').toLowerCase();
                        return c.indexOf(kwLower) !== -1 || n.indexOf(kwLower) !== -1;
                    }).slice(0, 20);
                    if (matched.length) return matched;
                }
            }
        } catch (_) {}

        try {
            var url = '/api/stock/list?query=' + encodeURIComponent(kw) + '&limit=20';
            var data = win.MApi ? await win.MApi.get(url, { skipRedirect: true, retries: 1 }) : null;
            if (data && data.success && Array.isArray(data.data)) {
                return data.data;
            }
            if (Array.isArray(data)) return data;
        } catch (_) {}
        return [];
    }

    var searchOverlay = null;

    function openSearch() {
        if (!searchOverlay) {
            searchOverlay = doc.createElement('div');
            searchOverlay.className = 'm-search-overlay';
            searchOverlay.innerHTML =
                '<div class="m-search-head">' +
                    '<div class="m-search-input-wrap">' +
                        '<span style="color:var(--m-text-muted)">⌕</span>' +
                        '<input type="search" class="m-search-input" placeholder="输入股票代码 / 名称（如 600519）" autocomplete="off">' +
                    '</div>' +
                    '<button type="button" class="m-search-cancel">取消</button>' +
                '</div>' +
                '<div class="m-search-body"></div>';
            doc.body.appendChild(searchOverlay);

            var inputEl = searchOverlay.querySelector('.m-search-input');
            var cancelBtn = searchOverlay.querySelector('.m-search-cancel');
            var bodyEl = searchOverlay.querySelector('.m-search-body');
            var debounceTimer = null;
            var searchReqId = 0;

            function renderHistory() {
                var hist = getSearchHistory();
                if (!hist.length) {
                    bodyEl.innerHTML = '<div class="m-state-box"><div class="m-state-desc">输入代码或简称快速跳转个股行情</div></div>';
                    return;
                }
                bodyEl.innerHTML =
                    '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">' +
                        '<span style="font-size:12px;color:var(--m-text-secondary)">最近搜索</span>' +
                        '<button type="button" class="m-clear-hist" style="font-size:12px;color:var(--m-text-muted);padding:4px 8px;">清空</button>' +
                    '</div>' +
                    '<div style="display:flex;flex-wrap:wrap;gap:8px;">' +
                        hist.map(function (h) {
                            return '<button type="button" class="m-chip m-hist-chip" data-code="' + esc(h.code) + '" data-name="' + esc(h.name) + '" data-market="' + esc(h.market) + '">' +
                                esc(h.name ? (h.name + ' ' + h.code) : h.code) +
                            '</button>';
                        }).join('') +
                    '</div>';
                var clearBtn = bodyEl.querySelector('.m-clear-hist');
                if (clearBtn) {
                    clearBtn.addEventListener('click', function () {
                        try { win.localStorage.removeItem(SEARCH_HISTORY_KEY); } catch (_) {}
                        renderHistory();
                    });
                }
                bodyEl.querySelectorAll('.m-hist-chip').forEach(function (btn) {
                    btn.addEventListener('click', function () {
                        goStock(btn.dataset.code, btn.dataset.name, btn.dataset.market);
                    });
                });
            }

            function goStock(code, name, market) {
                saveSearchHistory({ code: code, name: name, market: market });
                closeSearch();
                var qs = 'code=' + encodeURIComponent(code);
                if (name) qs += '&name=' + encodeURIComponent(name);
                if (market) qs += '&market=' + encodeURIComponent(market);
                win.location.href = '/m/stock.html?' + qs;
            }

            function closeSearch() {
                searchReqId++;
                if (debounceTimer) { win.clearTimeout(debounceTimer); debounceTimer = null; }
                searchOverlay.classList.remove('open');
                if (win.MScrollLock) win.MScrollLock.unlock('search');
                else doc.body.classList.remove('m-scroll-locked');
            }

            cancelBtn.addEventListener('click', closeSearch);
            inputEl.addEventListener('input', function () {
                var val = inputEl.value.trim();
                searchReqId++;
                if (debounceTimer) win.clearTimeout(debounceTimer);
                if (!val) {
                    renderHistory();
                    return;
                }
                var myReqId = searchReqId;
                debounceTimer = win.setTimeout(async function () {
                    bodyEl.innerHTML = '<div class="m-state-box"><div class="m-state-desc">搜索中...</div></div>';
                    var list = await searchStocks(val);
                    if (myReqId !== searchReqId || inputEl.value.trim() !== val || !searchOverlay.classList.contains('open')) return;
                    if (!list.length) {
                        bodyEl.innerHTML = '<div class="m-state-box"><div class="m-state-title">未找到匹配标的</div><div class="m-state-desc">请检查股票代码或名称</div></div>';
                        return;
                    }
                    bodyEl.innerHTML = list.map(function (s) {
                        var code = s.code || s.symbol || '';
                        var name = s.name || '';
                        var market = s.market || '';
                        return '<div class="m-search-row" data-code="' + esc(code) + '" data-name="' + esc(name) + '" data-market="' + esc(market) + '">' +
                            '<div><div style="font-size:14px;font-weight:600">' + esc(name || code) + '</div>' +
                            '<div class="m-num" style="font-size:12px;color:var(--m-text-muted)">' + esc(code) + (market ? ' · ' + esc(market) : '') + '</div></div>' +
                            '<span style="color:var(--m-text-muted)">›</span>' +
                        '</div>';
                    }).join('');
                    bodyEl.querySelectorAll('.m-search-row').forEach(function (row) {
                        row.addEventListener('click', function () {
                            goStock(row.dataset.code, row.dataset.name, row.dataset.market);
                        });
                    });
                }, 200);
            });

            searchOverlay._openInit = function () {
                inputEl.value = '';
                renderHistory();
                win.setTimeout(function () { inputEl.focus(); }, 60);
            };
        }

        searchOverlay.classList.add('open');
        if (win.MScrollLock) win.MScrollLock.lock('search');
        else doc.body.classList.add('m-scroll-locked');
        searchOverlay._openInit();
    }

    function openMoreDrawer() {
        if (!win.MDrawer) return;
        var itemsHtml = MORE_ITEMS.map(function (item) {
            var hidden = !hasPerm(item.perm) ? ' style="display:none"' : '';
            var permAttr = item.perm ? ' data-perm="' + esc(item.perm) + '"' : '';
            if (item.action === 'agent') {
                return '<button type="button" class="m-more-item m-agent-trigger"' + permAttr + hidden + '>' +
                    '<span class="m-more-icon">' + esc(item.icon) + '</span>' +
                    '<span>' + esc(item.label) + '</span>' +
                '</button>';
            }
            return '<a class="m-more-item" href="' + esc(item.href) + '"' + permAttr + hidden + '>' +
                '<span class="m-more-icon">' + esc(item.icon) + '</span>' +
                '<span>' + esc(item.label) + '</span>' +
            '</a>';
        }).join('');

        var html =
            '<div class="m-more-grid">' + itemsHtml + '</div>' +
            '<div class="m-more-divider"></div>' +
            '<button type="button" class="m-btn m-btn-ghost m-btn-block m-switch-desktop-btn">切换为桌面版</button>';

        var drawer = win.MDrawer.open({
            title: '全部频道与工具',
            content: html
        });

        var switchBtn = drawer.bodyEl.querySelector('.m-switch-desktop-btn');
        if (switchBtn) {
            switchBtn.addEventListener('click', function () {
                drawer.close();
                if (win.BFViewportRouter) {
                    win.BFViewportRouter.switchToDesktop();
                } else {
                    win.location.href = '/index.html?view=desktop';
                }
            });
        }
        drawer.bodyEl.querySelectorAll('.m-agent-trigger').forEach(function (btn) {
            btn.addEventListener('click', function () {
                drawer.close();
                openAgent();
            });
        });
    }

    /**
     * 挂载一级频道页壳层（顶栏 + 底部 5-Tab）
     */
    function mountPrimary(cfg) {
        var opts = Object.assign({
            activeTab: 'home',
            title: '冰枫堂',
            showSearch: true,
            showRefresh: true,
            onRefresh: null
        }, cfg || {});

        doc.body.classList.add('m-has-topbar', 'm-has-tabbar');

        var topbar = doc.createElement('header');
        topbar.className = 'm-topbar';
        var loggedIn = win.MApi && win.MApi.isLoggedIn();
        var userHref = loggedIn ? '/m/profile.html' : '/m/login.html';
        var refreshBtnHtml = opts.showRefresh
            ? '<button type="button" class="m-topbar-icon-btn m-topbar-refresh-btn" aria-label="刷新行情">' +
                '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>' +
              '</button>'
            : '';
        topbar.innerHTML =
            '<div class="m-topbar-title">' + esc(opts.title) + '</div>' +
            (opts.showSearch
                ? '<button type="button" class="m-topbar-search-pill" aria-label="搜索股票"><span>⌕</span><span>搜代码 / 名称</span></button>'
                : '<div style="flex:1"></div>') +
            refreshBtnHtml +
            agentBtnHtml() +
            '<a class="m-topbar-icon-btn" href="' + userHref + '" aria-label="个人中心"><span class="m-topbar-avatar">' + esc(getUserInitial()) + '</span></a>';

        var searchBtn = topbar.querySelector('.m-topbar-search-pill');
        if (searchBtn) searchBtn.addEventListener('click', openSearch);
        var refreshBtn = topbar.querySelector('.m-topbar-refresh-btn');
        if (refreshBtn) {
            refreshBtn.addEventListener('click', function () {
                if (typeof opts.onRefresh === 'function') {
                    opts.onRefresh();
                } else {
                    win.location.reload();
                }
            });
        }
        bindAgentButtons(topbar);
        doc.body.insertBefore(topbar, doc.body.firstChild);

        var tabbar = doc.createElement('nav');
        tabbar.className = 'm-tabbar';
        tabbar.setAttribute('aria-label', '主导航');
        tabbar.innerHTML = PRIMARY_TABS.map(function (t) {
            var isActive = opts.activeTab === t.key;
            var permAttr = t.perm ? ' data-perm="' + esc(t.perm) + '"' : '';
            if (t.key === 'more') {
                return '<button type="button" class="m-tabbar-item' + (isActive ? ' active' : '') + '" data-tab-key="more">' +
                    t.icon + '<span>' + esc(t.label) + '</span></button>';
            }
            return '<a class="m-tabbar-item' + (isActive ? ' active' : '') + '" href="' + esc(t.href) + '"' + permAttr + '>' +
                t.icon + '<span>' + esc(t.label) + '</span></a>';
        }).join('');

        var moreBtn = tabbar.querySelector('[data-tab-key="more"]');
        if (moreBtn) moreBtn.addEventListener('click', openMoreDrawer);
        doc.body.appendChild(tabbar);

        initPermissions();
        return { topbar: topbar, tabbar: tabbar, openSearch: openSearch, openMore: openMoreDrawer };
    }

    /**
     * 挂载二级详情页壳层（返回顶栏，无底部 5-Tab）
     */
    function mountSecondary(cfg) {
        var opts = Object.assign({
            title: '',
            subtitle: '',
            fallbackHref: '/m/index.html',
            showSearch: true,
            actionsHtml: ''
        }, cfg || {});

        doc.body.classList.add('m-has-topbar');

        var topbar = doc.createElement('header');
        topbar.className = 'm-topbar';
        topbar.innerHTML =
            '<button type="button" class="m-topbar-icon-btn m-back-btn" aria-label="返回">' +
                '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 18 9 12 15 6"/></svg>' +
            '</button>' +
            '<div class="m-topbar-center">' +
                '<div class="m-topbar-center-main">' + esc(opts.title) + '</div>' +
                (opts.subtitle ? '<div class="m-topbar-center-sub m-num">' + esc(opts.subtitle) + '</div>' : '<div class="m-topbar-center-sub m-num m-hidden"></div>') +
            '</div>' +
            '<div class="m-topbar-actions">' +
                (opts.actionsHtml || '') +
                agentBtnHtml() +
                (opts.showSearch ? '<button type="button" class="m-topbar-icon-btn m-sec-search-btn" aria-label="搜股">⌕</button>' : '') +
            '</div>';

        var backBtn = topbar.querySelector('.m-back-btn');
        backBtn.addEventListener('click', function () {
            if (win.history.length > 1 && doc.referrer && doc.referrer.indexOf(win.location.origin) === 0) {
                win.history.back();
            } else {
                win.location.href = opts.fallbackHref;
            }
        });

        var secSearch = topbar.querySelector('.m-sec-search-btn');
        if (secSearch) secSearch.addEventListener('click', openSearch);
        bindAgentButtons(topbar);

        doc.body.insertBefore(topbar, doc.body.firstChild);
        initPermissions();

        var mainEl = topbar.querySelector('.m-topbar-center-main');
        var subEl = topbar.querySelector('.m-topbar-center-sub');
        return {
            topbar: topbar,
            openSearch: openSearch,
            setTitle: function (title, subtitle) {
                if (mainEl) mainEl.textContent = title || '';
                if (subEl) {
                    if (subtitle) {
                        subEl.textContent = subtitle;
                        subEl.classList.remove('m-hidden');
                    } else {
                        subEl.classList.add('m-hidden');
                    }
                }
            }
        };
    }

    /**
     * 按需挂载单行可关闭轻提示条（如 SMC 自选股提醒）
     */
    function mountNoticeBar(text, onClick) {
        if (!text) return null;
        var bar = doc.createElement('div');
        bar.className = 'm-notice-bar';
        bar.innerHTML =
            '<span>⚡</span>' +
            '<div class="m-notice-bar-text">' + esc(text) + '</div>' +
            '<button type="button" class="m-notice-bar-close" aria-label="关闭提示">×</button>';
        var textEl = bar.querySelector('.m-notice-bar-text');
        if (typeof onClick === 'function') {
            textEl.style.cursor = 'pointer';
            textEl.addEventListener('click', onClick);
        }
        bar.querySelector('.m-notice-bar-close').addEventListener('click', function () {
            if (bar.parentNode) bar.parentNode.removeChild(bar);
        });
        var main = doc.querySelector('.m-main, .m-main-flush, main');
        if (main && main.parentNode) {
            main.parentNode.insertBefore(bar, main);
        } else {
            doc.body.appendChild(bar);
        }
        return bar;
    }

    win.MShell = {
        mountPrimary: mountPrimary,
        mountSecondary: mountSecondary,
        mountNoticeBar: mountNoticeBar,
        openSearch: openSearch,
        openMore: openMoreDrawer,
        openAgent: openAgent
    };
})(window, document);
