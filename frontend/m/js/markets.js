/**
 * 移动端行情页控制器（m/js/markets.js）
 * Tab：A股 / 港股 / 板块 / 专题
 * A股含两市融资摘要 + 排行；专题含热力/资金/轮动/龙虎/竞价等核心入口
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };
    var state = {
        tab: 'cn',
        rankType: 'rise',
        boardKind: 'industry',
        special: 'heatmap',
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

    var SPECIAL_PILLS = [
        { key: 'heatmap', label: '热力图' },
        { key: 'fund', label: '资金气泡' },
        { key: 'rotation', label: '相对轮动' },
        { key: 'dragon', label: '龙虎榜' },
        { key: 'auction', label: '集合竞价' }
    ];

    function fmtYi(v) {
        var n = Number(v);
        if (!isFinite(n)) return '--';
        return (n / 1e8).toFixed(2);
    }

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
        if (state.tab === 'special') {
            wrap.innerHTML = SPECIAL_PILLS.map(function (p) {
                return '<button type="button" class="m-chip' + (state.special === p.key ? ' active' : '') + '" data-sp="' + p.key + '">' + p.label + '</button>';
            }).join('');
            wrap.querySelectorAll('[data-sp]').forEach(function (btn) {
                btn.addEventListener('click', function () {
                    state.special = btn.dataset.sp;
                    renderSubPills();
                    loadSpecial();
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

    async function loadMarginCard() {
        var box = doc.getElementById('mMarketsMarginCard');
        if (!box) return;
        if (state.tab !== 'cn') {
            box.innerHTML = '';
            box.style.display = 'none';
            return;
        }
        box.style.display = '';
        try {
            var res = await win.MApi.get('/api/stock/margin/market/summary', { skipRedirect: true });
            var d = (res && res.data) ? res.data : res;
            if (!d || d.available === false) {
                box.innerHTML = '';
                return;
            }
            var delta = d.rzye_delta;
            var deltaCls = win.MFormat.trendClass(delta);
            box.innerHTML =
                '<div class="m-card" style="margin-bottom:10px;">' +
                    '<div class="m-card-header" style="margin-bottom:8px;">' +
                        '<div class="m-card-title">两市融资余额</div>' +
                        '<span style="font-size:11px;color:var(--m-text-muted)">' + esc(d.trade_date || '') + '</span>' +
                    '</div>' +
                    '<div class="m-grid-3">' +
                        '<div><div style="font-size:11px;color:var(--m-text-muted)">融资余额</div>' +
                            '<div class="m-num" style="font-size:16px;font-weight:700">' + fmtYi(d.rzye_sum) + '<span style="font-size:11px;font-weight:400"> 亿</span></div></div>' +
                        '<div><div style="font-size:11px;color:var(--m-text-muted)">日环比</div>' +
                            '<div class="m-num ' + deltaCls + '" style="font-size:16px;font-weight:700">' +
                                (delta != null ? ((delta >= 0 ? '+' : '') + fmtYi(delta) + ' 亿') : '--') +
                            '</div></div>' +
                        '<div><div style="font-size:11px;color:var(--m-text-muted)">净买入</div>' +
                            '<div class="m-num ' + win.MFormat.trendClass(d.rz_net_sum) + '" style="font-size:16px;font-weight:700">' +
                                fmtYi(d.rz_net_sum) + '<span style="font-size:11px;font-weight:400"> 亿</span></div></div>' +
                    '</div>' +
                '</div>';
        } catch (_) {
            box.innerHTML = '';
        }
    }

    async function loadIndicesStrip(market) {
        var strip = doc.getElementById('mMarketsIndicesStrip');
        if (!strip) return;
        if (state.tab === 'boards' || state.tab === 'special') {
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
                var fb = await win.MApi.get('/api/market/industry_board', { skipRedirect: true });
                list = (fb && Array.isArray(fb.data)) ? fb.data : [];
            }
            if (!list.length) {
                win.MUI.renderEmpty(listWrap, '暂无板块数据');
                return;
            }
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

    function renderSimpleRows(listWrap, rows) {
        if (!rows.length) {
            win.MUI.renderEmpty(listWrap, '暂无数据');
            return;
        }
        listWrap.innerHTML = '<div class="m-card" style="padding:0;overflow:hidden;">' + rows.join('') + '</div>';
    }

    async function loadSpecial() {
        var heat = doc.getElementById('mMarketsBoardHeat');
        var listWrap = doc.getElementById('mMarketsListWrap');
        if (heat) heat.innerHTML = '';
        win.MUI.renderSkeleton(listWrap, 6, 'cards');
        try {
            if (state.special === 'heatmap') {
                var hm = await win.MApi.get('/api/market/heatmap?board_kind=industry', { skipRedirect: true });
                var hmData = (hm && hm.data) ? hm.data : hm;
                var boards = (hmData && Array.isArray(hmData.children)) ? hmData.children : (hmData && Array.isArray(hmData.boards) ? hmData.boards : []);
                if (!boards.length && hmData && Array.isArray(hmData.items)) boards = hmData.items;
                boards = boards.slice().sort(function (a, b) {
                    return Number(b.change_percent || b.pct || 0) - Number(a.change_percent || a.pct || 0);
                }).slice(0, 40);
                renderSimpleRows(listWrap, boards.map(function (b) {
                    var name = b.name || b.board_name || b.code || '--';
                    var code = b.board_code || b.code || name;
                    var pct = b.change_percent != null ? b.change_percent : b.pct;
                    var href = '/m/board_detail.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name) + '&kind=industry';
                    return '<a class="m-quote-row" href="' + href + '">' +
                        '<div style="min-width:0"><div class="m-quote-name">' + esc(name) + '</div><div class="m-quote-code">热力图 · 行业</div></div>' +
                        '<div class="m-quote-mid"><div class="m-quote-sub m-num">' + esc(code) + '</div></div>' +
                        '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(pct) + '">' + win.MFormat.pct(pct) + '</div></a>';
                }));
                return;
            }
            if (state.special === 'fund') {
                var fb = await win.MApi.get('/api/market/fund-bubbles?board_kind=industry', { skipRedirect: true });
                var fbData = (fb && fb.data) ? fb.data : fb;
                var bubbles = Array.isArray(fbData) ? fbData
                    : (fbData && Array.isArray(fbData.items) ? fbData.items
                        : (fbData && Array.isArray(fbData.bubbles) ? fbData.bubbles : []));
                bubbles = bubbles.slice(0, 40);
                renderSimpleRows(listWrap, bubbles.map(function (b) {
                    var name = b.board_name || b.name || '--';
                    var code = b.board_code || b.code || name;
                    var net = b.net_inflow != null ? b.net_inflow : (b.main_net != null ? b.main_net : b.value);
                    var pct = b.change_percent != null ? b.change_percent : b.pct;
                    var href = '/m/board_detail.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name) + '&kind=industry';
                    return '<a class="m-quote-row" href="' + href + '">' +
                        '<div style="min-width:0"><div class="m-quote-name">' + esc(name) + '</div>' +
                        '<div class="m-quote-code">净流入 ' + esc(win.MFormat.amount(net)) + '</div></div>' +
                        '<div class="m-quote-mid"><div class="m-quote-sub m-num">' + esc(code) + '</div></div>' +
                        '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(pct) + '">' + win.MFormat.pct(pct) + '</div></a>';
                }));
                return;
            }
            if (state.special === 'rotation') {
                var rot = await win.MApi.get('/api/market/rotation?board_kind=industry', { skipRedirect: true });
                var rotData = (rot && rot.data) ? rot.data : rot;
                var items = Array.isArray(rotData) ? rotData
                    : (rotData && Array.isArray(rotData.items) ? rotData.items
                        : (rotData && Array.isArray(rotData.latest) ? rotData.latest
                            : (rotData && Array.isArray(rotData.boards) ? rotData.boards : [])));
                if (!items.length && rotData && typeof rotData === 'object') {
                    var series = rotData.series || rotData.days;
                    if (Array.isArray(series) && series.length) {
                        var last = series[series.length - 1];
                        items = (last && (last.boards || last.items || last.data)) || [];
                    }
                }
                items = items.slice(0, 40);
                renderSimpleRows(listWrap, items.map(function (b) {
                    var name = b.board_name || b.name || '--';
                    var code = b.board_code || b.code || name;
                    var tip = null;
                    if (Array.isArray(b.points) && b.points.length) {
                        tip = b.points[b.points.length - 1];
                    }
                    var rs = tip
                        ? (tip.rs_ratio != null ? tip.rs_ratio : (tip.rs != null ? tip.rs : tip.rs_momentum))
                        : (b.rs != null ? b.rs : (b.rs_ratio != null ? b.rs_ratio : b.relative_strength));
                    var quad = tip
                        ? (tip.quadrant || tip.stage || '')
                        : (b.quadrant || b.stage || '');
                    var href = '/m/board_detail.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name) + '&kind=industry';
                    return '<a class="m-quote-row" href="' + href + '">' +
                        '<div style="min-width:0"><div class="m-quote-name">' + esc(name) + '</div>' +
                        '<div class="m-quote-code">' + esc(quad || '相对轮动') + '</div></div>' +
                        '<div class="m-quote-mid"><div class="m-quote-price m-num">RS ' + esc(rs != null ? win.MFormat.price(rs, 2) : '--') + '</div></div>' +
                        '<div class="m-pct-box m-num" style="background:var(--m-flat-bg);color:var(--m-text-secondary);font-size:11px;">' + esc(quad ? String(quad).slice(0, 4) : '轮动') + '</div></a>';
                }));
                return;
            }
            if (state.special === 'dragon') {
                var dt = await win.MApi.get('/api/market/dragon-tiger?board_type=all', { skipRedirect: true });
                var dtData = (dt && dt.data) ? dt.data : dt;
                var stocks = (dtData && Array.isArray(dtData.items)) ? dtData.items : [];
                if (heat && dtData && dtData.trade_date) {
                    heat.innerHTML = '<div style="font-size:12px;color:var(--m-text-muted);margin-bottom:8px;">披露日 ' + esc(dtData.trade_date) +
                        (dtData.stock_count != null ? (' · ' + dtData.stock_count + ' 只') : '') + '</div>';
                }
                renderSimpleRows(listWrap, stocks.slice(0, 50).map(function (s) {
                    var code = s.code || '';
                    var name = s.name || code;
                    var pct = s.change_percent;
                    var href = '/m/stock.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name);
                    return '<a class="m-quote-row" href="' + href + '">' +
                        '<div style="min-width:0"><div class="m-quote-name">' + esc(name) + '</div>' +
                        '<div class="m-quote-code m-num m-ellipsis">' + esc(code) + (s.reason ? (' · ' + s.reason) : '') + '</div></div>' +
                        '<div class="m-quote-mid"><div class="m-quote-sub m-num">净买 ' + esc(fmtYi(s.net_value)) + '亿</div></div>' +
                        '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(pct) + '">' + win.MFormat.pct(pct) + '</div></a>';
                }));
                return;
            }
            if (state.special === 'auction') {
                var aq = await win.MApi.get('/api/market/auction/list?page=1&page_size=40', { skipRedirect: true });
                var aqItems = Array.isArray(aq && aq.items) ? aq.items
                    : (aq && aq.data && Array.isArray(aq.data.items) ? aq.data.items
                        : (aq && Array.isArray(aq.data) ? aq.data : []));
                renderSimpleRows(listWrap, aqItems.map(function (s) {
                    var code = s.code || '';
                    var name = s.name || code;
                    var pct = s.auction_pct != null ? s.auction_pct : s.change_percent;
                    var href = '/m/stock.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name);
                    return '<a class="m-quote-row" href="' + href + '">' +
                        '<div style="min-width:0"><div class="m-quote-name">' + esc(name) + '</div>' +
                        '<div class="m-quote-code m-num">' + esc(code) + ' · 竞价量 ' + esc(win.MFormat.volume(s.auction_volume)) + '</div></div>' +
                        '<div class="m-quote-mid"><div class="m-quote-price m-num">' + win.MFormat.price(s.auction_price) + '</div></div>' +
                        '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(pct) + '">' + win.MFormat.pct(pct) + '</div></a>';
                }));
                return;
            }
            win.MUI.renderEmpty(listWrap, '未知专题');
        } catch (err) {
            win.MUI.renderError(listWrap, err.message, loadSpecial);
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
        loadMarginCard();
        if (tab === 'boards') {
            loadIndicesStrip('cn');
            loadBoards();
        } else if (tab === 'special') {
            loadIndicesStrip('cn');
            loadSpecial();
        } else {
            loadIndicesStrip(tab === 'hk' ? 'hk' : 'cn');
            loadRanking(false);
        }
    }

    doc.addEventListener('DOMContentLoaded', function () {
        win.MShell.mountPrimary({ activeTab: 'markets', title: '行情' });

        var params = new URLSearchParams(win.location.search || '');
        var initTab = params.get('tab') || 'cn';
        if (['cn', 'hk', 'boards', 'special'].indexOf(initTab) === -1) {
            // 兼容旧链接 tab=rank
            initTab = (initTab === 'rank') ? 'cn' : 'cn';
        }

        doc.querySelectorAll('#mMarketsMainTabs .m-segment-btn').forEach(function (btn) {
            btn.addEventListener('click', function () {
                switchTab(btn.dataset.tab);
            });
        });

        switchTab(initTab);
    });
})(window, document);
