/**
 * 移动端行情页控制器（m/js/markets.js）
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };
    var state = {
        tab: 'cn',
        rankType: 'rise',
        boardKind: 'industry',
        page: 1,
        pageSize: 40,
        items: [],
        total: 0,
        loading: false
    };

    var RANK_PILLS = [
        { key: 'rise', label: '涨幅榜' },
        { key: 'fall', label: '跌幅榜' },
        { key: 'turnover', label: '换手率' },
        { key: 'volume', label: '成交量' }
    ];

    var BOARD_PILLS = [
        { key: 'industry', label: '行业板块' },
        { key: 'concept', label: '概念板块' }
    ];

    function renderSubPills() {
        var wrap = doc.getElementById('mMarketsSubPills');
        if (!wrap) return;
        if (state.tab === 'boards') {
            wrap.innerHTML = BOARD_PILLS.map(function (p) {
                return '<button type="button" class="m-chip' + (state.boardKind === p.key ? ' active' : '') + '" data-bkind="' + p.key + '">' + p.label + '</button>';
            }).join('');
            wrap.querySelectorAll('[data-bkind]').forEach(function (btn) {
                btn.addEventListener('click', function () {
                    state.boardKind = btn.dataset.bkind;
                    renderSubPills();
                    loadBoards();
                });
            });
            return;
        }
        wrap.innerHTML = RANK_PILLS.map(function (p) {
            return '<button type="button" class="m-chip' + (state.rankType === p.key ? ' active' : '') + '" data-rtype="' + p.key + '">' + p.label + '</button>';
        }).join('');
        wrap.querySelectorAll('[data-rtype]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                state.rankType = btn.dataset.rtype;
                state.page = 1;
                state.items = [];
                renderSubPills();
                loadRanking(false);
            });
        });
    }

    async function loadIndicesStrip(market) {
        var strip = doc.getElementById('mMarketsIndicesStrip');
        if (!strip) return;
        if (state.tab === 'boards') {
            strip.innerHTML = '';
            return;
        }
        try {
            var url = market === 'hk' ? '/api/market/hk-indices' : '/api/market/indices';
            var res = await win.MApi.get(url, { skipRedirect: true });
            var list = (res && Array.isArray(res.data)) ? res.data.slice(0, 6) : [];
            strip.innerHTML = list.map(function (idx) {
                var cls = win.MFormat.trendClass(idx.change_percent);
                var href = '/m/index_detail.html?code=' + encodeURIComponent(idx.code || '') + '&name=' + encodeURIComponent(idx.name || '') + '&market=' + market;
                return '<a class="m-index-card" style="min-width:128px;padding:8px 10px;flex-shrink:0;" href="' + href + '">' +
                    '<div class="m-index-name">' + esc(idx.name || idx.code) + '</div>' +
                    '<div class="m-num ' + cls + '" style="font-size:15px;font-weight:700">' + win.MFormat.price(idx.current) + '</div>' +
                    '<div class="m-num ' + cls + '" style="font-size:11px;">' + win.MFormat.pct(idx.change_percent) + '</div>' +
                '</a>';
            }).join('');
        } catch (_) {
            strip.innerHTML = '';
        }
    }

    async function loadBoards() {
        var heat = doc.getElementById('mMarketsBoardHeat');
        var listWrap = doc.getElementById('mMarketsListWrap');
        if (heat) heat.innerHTML = '';
        win.MUI.renderSkeleton(listWrap, 6, 'cards');
        try {
            var url = state.boardKind === 'concept'
                ? '/api/market/concept_board/list?board_code_source=tonghuashun'
                : '/api/market/industry_board/list?board_code_source=tonghuashun';
            var res = await win.MApi.get(url, { skipRedirect: true });
            var list = (res && Array.isArray(res.data)) ? res.data : (Array.isArray(res) ? res : []);
            if (!list.length) {
                // 降级到 /api/market/industry_board
                var fb = await win.MApi.get('/api/market/industry_board', { skipRedirect: true });
                list = (fb && Array.isArray(fb.data)) ? fb.data : [];
            }
            if (!list.length) {
                win.MUI.renderEmpty(listWrap, '暂无板块数据');
                return;
            }
            // 前 6 个做 2x3 热力卡片
            var top6 = list.slice(0, 6);
            if (heat) {
                heat.innerHTML = '<div class="m-card-title" style="margin-bottom:8px;">领涨热力</div><div class="m-grid-3">' +
                    top6.map(function (b) {
                        var name = b.board_name || b.name || b.board_code || '--';
                        var code = b.board_code || b.code || name;
                        var pct = Number(b.change_percent || 0);
                        var bg = pct > 0 ? 'var(--m-up-bg)' : (pct < 0 ? 'var(--m-down-bg)' : 'var(--m-flat-bg)');
                        var cls = win.MFormat.trendClass(pct);
                        var href = '/m/board_detail.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name) + '&kind=' + state.boardKind;
                        return '<a class="m-index-card" style="padding:10px 8px;background:' + bg + ';border-color:transparent;" href="' + href + '">' +
                            '<div class="m-index-name" style="color:var(--m-text);font-weight:600">' + esc(name) + '</div>' +
                            '<div class="m-num ' + cls + '" style="font-size:15px;font-weight:700">' + win.MFormat.pct(pct) + '</div>' +
                        '</a>';
                    }).join('') + '</div>';
            }
            listWrap.innerHTML = '<div class="m-card" style="padding:0;overflow:hidden;">' +
                list.map(function (b) {
                    var name = b.board_name || b.name || b.board_code || '--';
                    var code = b.board_code || b.code || name;
                    var pct = b.change_percent;
                    var leader = b.leading_stock || b.top_stock || '';
                    var href = '/m/board_detail.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name) + '&kind=' + state.boardKind;
                    return '<a class="m-quote-row" href="' + href + '">' +
                        '<div style="min-width:0"><div class="m-quote-name">' + esc(name) + '</div>' +
                        '<div class="m-quote-code">' + esc(leader ? ('领涨：' + leader) : code) + '</div></div>' +
                        '<div class="m-quote-mid"><div class="m-quote-sub m-num">' + (b.turnover ? win.MFormat.amount(b.turnover) : '') + '</div></div>' +
                        '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(pct) + '">' + win.MFormat.pct(pct) + '</div>' +
                    '</a>';
                }).join('') + '</div>';
        } catch (err) {
            win.MUI.renderError(listWrap, err.message, loadBoards);
        }
    }

    function renderRankingList() {
        var listWrap = doc.getElementById('mMarketsListWrap');
        if (!listWrap) return;
        if (!state.items.length) {
            win.MUI.renderEmpty(listWrap, '暂无排行数据');
            return;
        }
        var isHk = state.tab === 'hk';
        var rowsHtml = state.items.map(function (s) {
            var code = s.code || '';
            var name = s.name || code;
            var price = s.current_price != null ? s.current_price : (s.current != null ? s.current : s.price);
            var pct = s.change_percent != null ? s.change_percent : s.pct_chg;
            var sub = state.rankType === 'turnover' && (s.rate != null || s.turnover_rate != null)
                ? ('换 ' + win.MFormat.price(s.rate != null ? s.rate : s.turnover_rate) + '%')
                : ('量 ' + win.MFormat.volume(s.volume));
            var href = '/m/stock.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name) + (isHk ? '&market=hk' : '');
            return '<a class="m-quote-row" href="' + href + '">' +
                '<div style="min-width:0"><div class="m-quote-name">' + esc(name) + '</div><div class="m-quote-code m-num">' + esc(code) + '</div></div>' +
                '<div class="m-quote-mid"><div class="m-quote-price m-num">' + win.MFormat.price(price) + '</div><div class="m-quote-sub m-num">' + esc(sub) + '</div></div>' +
                '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(pct) + '">' + win.MFormat.pct(pct) + '</div>' +
            '</a>';
        }).join('');

        var hasMore = state.items.length < state.total;
        listWrap.innerHTML =
            '<div class="m-card" style="padding:0;overflow:hidden;">' + rowsHtml + '</div>' +
            (hasMore ? '<button type="button" id="mMarketsLoadMore" class="m-btn m-btn-ghost m-btn-block">加载更多 (' + state.items.length + '/' + state.total + ')</button>' : '');

        var moreBtn = doc.getElementById('mMarketsLoadMore');
        if (moreBtn) {
            moreBtn.addEventListener('click', function () {
                state.page++;
                loadRanking(true);
            });
        }
    }

    async function loadRanking(append) {
        if (state.loading) return;
        state.loading = true;
        var heat = doc.getElementById('mMarketsBoardHeat');
        var listWrap = doc.getElementById('mMarketsListWrap');
        if (heat) heat.innerHTML = '';
        if (!append) win.MUI.renderSkeleton(listWrap, 6, 'cards');

        try {
            var isHk = state.tab === 'hk';
            var url = isHk
                ? '/api/stock/hk_quote_board_list?ranking_type=' + encodeURIComponent(state.rankType) + '&page=' + state.page + '&page_size=' + state.pageSize
                : '/api/stock/quote_board_list?ranking_type=' + encodeURIComponent(state.rankType) + '&market=all&page=' + state.page + '&page_size=' + state.pageSize;
            var res = await win.MApi.get(url, { skipRedirect: true });
            var list = (res && Array.isArray(res.data)) ? res.data : [];
            state.total = (res && res.total) || list.length;
            state.items = append ? state.items.concat(list) : list;
            renderRankingList();
        } catch (err) {
            if (!append) {
                win.MUI.renderError(listWrap, err.message, function () { loadRanking(false); });
            } else {
                win.MUI.toast('加载更多失败：' + err.message, 'error');
            }
        } finally {
            state.loading = false;
        }
    }

    function switchTab(tab) {
        state.tab = tab;
        state.page = 1;
        state.items = [];
        doc.querySelectorAll('#mMarketsMainTabs .m-segment-btn').forEach(function (b) {
            b.classList.toggle('active', b.dataset.tab === tab);
        });
        renderSubPills();
        if (tab === 'boards') {
            loadIndicesStrip('cn');
            loadBoards();
        } else {
            loadIndicesStrip(tab === 'hk' ? 'hk' : 'cn');
            loadRanking(false);
        }
    }

    doc.addEventListener('DOMContentLoaded', function () {
        win.MShell.mountPrimary({ activeTab: 'markets', title: '行情' });

        var params = new URLSearchParams(win.location.search || '');
        var initTab = params.get('tab') || 'cn';
        if (['cn', 'hk', 'boards', 'rank'].indexOf(initTab) === -1) initTab = 'cn';

        doc.querySelectorAll('#mMarketsMainTabs .m-segment-btn').forEach(function (btn) {
            btn.addEventListener('click', function () {
                switchTab(btn.dataset.tab);
            });
        });

        switchTab(initTab);
    });
})(window, document);
