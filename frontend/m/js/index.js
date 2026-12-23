/**
 * 移动端首页控制器（m/js/index.js）
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };
    var currentMarket = 'cn';
    var cachedIndices = { cn: null, hk: null };

    function renderIndices(list, market) {
        var grid = doc.getElementById('mCoreIndicesGrid');
        if (!grid) return;
        var top4 = (list || []).slice(0, 4);
        if (!top4.length) {
            win.MUI.renderEmpty(grid, '暂无指数数据');
            return;
        }
        grid.innerHTML = top4.map(function (idx) {
            var pct = idx.change_percent;
            var cls = win.MFormat.trendClass(pct);
            var href = '/m/index_detail.html?code=' + encodeURIComponent(idx.code || '') +
                '&name=' + encodeURIComponent(idx.name || '') +
                '&market=' + encodeURIComponent(market);
            var stamp = idx.timestamp || idx.update_time || '';
            return '<a class="m-index-card" href="' + href + '">' +
                '<div class="m-index-name">' + esc(idx.name || idx.code) + '</div>' +
                '<div class="m-index-price m-num ' + cls + '">' + win.MFormat.price(idx.current) + '</div>' +
                '<div class="m-index-change m-num ' + cls + '">' +
                    '<span>' + win.MFormat.signed(idx.change) + '</span>' +
                    '<span>' + win.MFormat.pct(pct) + '</span>' +
                '</div>' +
                '<div class="m-index-meta m-num" style="font-size:11px;color:var(--m-text-muted);margin-top:4px;">' +
                    '量 ' + win.MFormat.volume(idx.volume) + (stamp ? (' · ' + esc(String(stamp).slice(0, 19))) : '') +
                '</div>' +
            '</a>';
        }).join('');
    }

    async function loadIndices(market) {
        currentMarket = market;
        var grid = doc.getElementById('mCoreIndicesGrid');
        if (cachedIndices[market]) {
            renderIndices(cachedIndices[market], market);
            return;
        }
        if (grid) {
            grid.innerHTML = '<div class="m-skeleton m-skeleton-card" style="margin:0"></div>'.repeat(4);
        }
        try {
            var url = market === 'hk' ? '/api/market/hk-indices' : '/api/market/indices';
            var res = await win.MApi.get(url, { skipRedirect: true });
            var list = (res && res.success && Array.isArray(res.data)) ? res.data : (Array.isArray(res) ? res : []);
            cachedIndices[market] = list;
            if (market !== currentMarket) return;
            renderIndices(list, market);
        } catch (err) {
            if (market !== currentMarket) return;
            if (grid) {
                grid.innerHTML = '';
                var wrap = doc.createElement('div');
                wrap.style.gridColumn = '1 / -1';
                grid.appendChild(wrap);
                win.MUI.renderError(wrap, err.message, function () {
                    cachedIndices[market] = null;
                    loadIndices(market);
                });
            }
        }
    }

    async function openOtherIndicesDrawer() {
        var mktParam = currentMarket === 'hk' ? 'hk' : 'a';
        var drawer = win.MDrawer.open({
            title: '其他指数目录（' + (mktParam === 'hk' ? '港股' : 'A股') + '）',
            content:
                '<div class="m-field" style="margin-bottom:10px;">' +
                    '<input type="search" class="m-input" id="mIdxCatSearch" placeholder="输入指数代码或名称过滤" autocomplete="off">' +
                '</div>' +
                '<div id="mIdxCatBody"></div>'
        });
        var body = drawer.bodyEl.querySelector('#mIdxCatBody');
        var searchInp = drawer.bodyEl.querySelector('#mIdxCatSearch');
        var timer = null;

        async function fetchCatalog(kw) {
            win.MUI.renderSkeleton(body, 5, 'lines');
            try {
                var q = new URLSearchParams({ market: mktParam, page: '1', page_size: '60' });
                if (kw) q.set('keyword', kw);
                var res = await win.MApi.get('/api/market/index-catalog?' + q.toString(), { skipRedirect: true });
                var list = (res && Array.isArray(res.data)) ? res.data : (Array.isArray(res) ? res : []);
                if (!list.length && !kw) {
                    list = (cachedIndices[currentMarket] || []).slice(4);
                }
                if (!list.length) {
                    win.MUI.renderEmpty(body, kw ? '未找到匹配指数' : '暂无更多指数');
                    return;
                }
                body.innerHTML = list.slice(0, 60).map(function (item) {
                    var code = item.code || item.ts_code || '';
                    var name = item.name || code;
                    var pct = item.change_percent != null ? item.change_percent : item.pct_chg;
                    var href = '/m/index_detail.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name) + '&market=' + encodeURIComponent(currentMarket);
                    return '<a class="m-search-row" href="' + href + '">' +
                        '<div><div style="font-size:14px;font-weight:600">' + esc(name) + '</div><div class="m-num" style="font-size:11px;color:var(--m-text-muted)">' + esc(code) + '</div></div>' +
                        '<div class="m-num ' + win.MFormat.trendClass(pct) + '" style="font-weight:600">' + (pct != null ? win.MFormat.pct(pct) : '›') + '</div>' +
                    '</a>';
                }).join('');
            } catch (err) {
                win.MUI.renderError(body, err.message, function () { fetchCatalog(kw); });
            }
        }

        if (searchInp) {
            searchInp.addEventListener('input', function () {
                if (timer) win.clearTimeout(timer);
                timer = win.setTimeout(function () { fetchCatalog(searchInp.value.trim()); }, 250);
            });
        }
        fetchCatalog('');
    }

    function renderMiniStockList(container, items) {
        if (!items || !items.length) {
            win.MUI.renderEmpty(container, '暂无数据');
            return;
        }
        container.innerHTML = items.map(function (s) {
            var code = s.code || s.stock_code || '';
            var name = s.name || s.stock_name || code;
            var price = s.current_price != null ? s.current_price : (s.current != null ? s.current : s.price);
            var pct = s.change_percent != null ? s.change_percent : s.pct_chg;
            var href = '/m/stock.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name);
            return '<a class="m-quote-row" style="padding:10px 0;background:transparent;" href="' + href + '">' +
                '<div style="min-width:0"><div class="m-quote-name">' + esc(name) + '</div><div class="m-quote-code m-num">' + esc(code) + '</div></div>' +
                '<div class="m-quote-mid"><div class="m-quote-price m-num">' + win.MFormat.price(price) + '</div></div>' +
                '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(pct) + '">' + win.MFormat.pct(pct) + '</div>' +
            '</a>';
        }).join('');
    }

    async function loadWatchlistPreview() {
        var el = doc.getElementById('mHomeWatchlist');
        if (!el) return;
        if (!win.MApi.isLoggedIn()) {
            el.innerHTML = '<div style="display:flex;justify-content:space-between;align-items:center;padding:8px 0;">' +
                '<span style="font-size:13px;color:var(--m-text-secondary)">登录后查看个人自选股</span>' +
                '<a class="m-chip active" href="/m/login.html">去登录</a>' +
            '</div>';
            return;
        }
        win.MUI.renderSkeleton(el, 3, 'lines');
        try {
            var res = await win.MApi.get('/api/watchlist?limit=5', { skipRedirect: true });
            var list = (res && Array.isArray(res.data)) ? res.data.slice(0, 5) : [];
            renderMiniStockList(el, list);
        } catch (err) {
            win.MUI.renderError(el, err.message, loadWatchlistPreview);
        }
    }

    async function loadBoardsPreview() {
        var el = doc.getElementById('mHomeBoards');
        if (!el) return;
        el.innerHTML = '<div class="m-skeleton m-skeleton-line" style="height:56px"></div>'.repeat(4);
        try {
            var res = await win.MApi.get('/api/market/industry_board', { skipRedirect: true });
            var list = (res && Array.isArray(res.data)) ? res.data.slice(0, 6) : [];
            if (!list.length) {
                el.style.display = 'block';
                win.MUI.renderEmpty(el, '暂无板块数据');
                return;
            }
            el.style.display = '';
            el.innerHTML = list.map(function (b) {
                var name = b.board_name || b.name || b.board_code || '--';
                var code = b.board_code || b.code || name;
                var pct = b.change_percent;
                var cls = win.MFormat.trendClass(pct);
                var href = '/m/board_detail.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name);
                return '<a class="m-index-card" style="padding:10px" href="' + href + '">' +
                    '<div class="m-index-name" style="color:var(--m-text);font-weight:600">' + esc(name) + '</div>' +
                    '<div class="m-num ' + cls + '" style="font-size:16px;font-weight:700">' + win.MFormat.pct(pct) + '</div>' +
                '</a>';
            }).join('');
        } catch (err) {
            el.style.display = 'block';
            win.MUI.renderError(el, err.message, loadBoardsPreview);
        }
    }

    async function loadGainersPreview() {
        var el = doc.getElementById('mHomeGainers');
        if (!el) return;
        win.MUI.renderSkeleton(el, 3, 'lines');
        try {
            var res = await win.MApi.get('/api/stock/quote_board?limit=5', { skipRedirect: true });
            var list = (res && Array.isArray(res.data)) ? res.data.slice(0, 5) : [];
            renderMiniStockList(el, list);
        } catch (err) {
            win.MUI.renderError(el, err.message, loadGainersPreview);
        }
    }

    doc.addEventListener('DOMContentLoaded', function () {
        win.MShell.mountPrimary({ activeTab: 'home', title: '冰枫堂' });

        var seg = doc.getElementById('mHomeMarketSeg');
        if (seg) {
            seg.querySelectorAll('.m-segment-btn').forEach(function (btn) {
                btn.addEventListener('click', function () {
                    seg.querySelectorAll('.m-segment-btn').forEach(function (b) { b.classList.remove('active'); });
                    btn.classList.add('active');
                    loadIndices(btn.dataset.market);
                });
            });
        }

        var otherBtn = doc.getElementById('mOtherIndicesBtn');
        if (otherBtn) otherBtn.addEventListener('click', openOtherIndicesDrawer);

        loadIndices('cn');
        loadWatchlistPreview();
        loadBoardsPreview();
        loadGainersPreview();
    });
})(window, document);
