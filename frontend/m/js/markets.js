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
        specialKind: 'industry',
        dragonDate: '',
        dragonType: 'all',
        auctionDate: '',
        auctionStage: 'final',
        auctionPage: 1,
        auctionItems: [],
        auctionTotal: 0,
        heatmapBoardCode: null,
        heatmapPayload: null,
        rotationPayload: null,
        rotationIndex: 0,
        chartCtrl: null,
        page: 1,
        pageSize: 40,
        items: [],
        total: 0,
        loading: false,
        rankReqId: 0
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
        { key: 'hot', label: '热门关注' },
        { key: 'stats', label: '市场统计' },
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

    function fmtBoardAmountYi(v) {
        var n = Number(v);
        if (!isFinite(n)) return '';
        var yi = Math.abs(n) >= 1e6 ? n / 1e8 : n;
        return yi.toFixed(2) + '亿';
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
            var html = SPECIAL_PILLS.map(function (p) {
                return '<button type="button" class="m-chip' + (state.special === p.key ? ' active' : '') + '" data-sp="' + p.key + '">' + p.label + '</button>';
            }).join('');
            if (state.special === 'heatmap' || state.special === 'fund' || state.special === 'rotation') {
                html += '<button type="button" class="m-chip' + (state.specialKind === 'industry' ? ' active' : '') + '" data-skind="industry">行业</button>' +
                    '<button type="button" class="m-chip' + (state.specialKind === 'concept' ? ' active' : '') + '" data-skind="concept">概念</button>';
            }
            wrap.innerHTML = html;
            wrap.querySelectorAll('[data-sp]').forEach(function (btn) {
                btn.addEventListener('click', function () {
                    state.special = btn.dataset.sp;
                    state.heatmapBoardCode = null;
                    renderSubPills();
                    loadSpecial();
                });
            });
            wrap.querySelectorAll('[data-skind]').forEach(function (btn) {
                btn.addEventListener('click', function () {
                    state.specialKind = btn.dataset.skind;
                    state.heatmapBoardCode = null;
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
        var myReq = ++state.rankReqId;
        var heat = doc.getElementById('mMarketsBoardHeat');
        var listWrap = doc.getElementById('mMarketsListWrap');
        if (heat) heat.innerHTML = '';
        win.MUI.renderSkeleton(listWrap, 6, 'cards');
        try {
            var url = state.boardKind === 'concept'
                ? '/api/market/concept_board/list?board_code_source=tonghuashun'
                : '/api/market/industry_board/list?board_code_source=tonghuashun';
            var res = await win.MApi.get(url, { skipRedirect: true });
            if (myReq !== state.rankReqId || state.tab !== 'boards') return;
            var list = win.MParse.pickList(res);
            if (!list.length) {
                var fbUrl = state.boardKind === 'concept' ? '/api/market/concept_board' : '/api/market/industry_board';
                var fb = await win.MApi.get(fbUrl, { skipRedirect: true });
                list = win.MParse.pickList(fb);
            }
            if (!list.length) {
                win.MUI.renderEmpty(listWrap, '暂无板块数据');
                return;
            }
            list = list.slice().sort(function (a, b) {
                return Number(b.change_percent || 0) - Number(a.change_percent || 0);
            });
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
                    var leader = win.MParse.boardLeader(b);
                    var amount = win.MParse.boardAmount(b);
                    var href = '/m/board_detail.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name) + '&kind=' + state.boardKind;
                    return '<a class="m-quote-row" href="' + href + '">' +
                        '<div style="min-width:0"><div class="m-quote-name">' + esc(name) + '</div>' +
                        '<div class="m-quote-code">' + esc(leader ? ('领涨：' + leader) : code) + '</div></div>' +
                        '<div class="m-quote-mid"><div class="m-quote-sub m-num">' + (amount != null ? fmtBoardAmountYi(amount) : '') + '</div></div>' +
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
        if (append && state.loading) return;
        var myReq = ++state.rankReqId;
        state.loading = true;
        var heat = doc.getElementById('mMarketsBoardHeat');
        var listWrap = doc.getElementById('mMarketsListWrap');
        if (heat) heat.innerHTML = '';
        if (!append) win.MUI.renderSkeleton(listWrap, 6, 'cards');

        try {
            var isHk = state.tab === 'hk';
            var rankType = win.MParse.rankingType(state.rankType);
            var url = isHk
                ? '/api/stock/hk_quote_board_list?ranking_type=' + encodeURIComponent(rankType) + '&page=' + state.page + '&page_size=' + state.pageSize
                : '/api/stock/quote_board_list?ranking_type=' + encodeURIComponent(rankType) + '&market=all&page=' + state.page + '&page_size=' + state.pageSize;
            var res = await win.MApi.get(url, { skipRedirect: true });
            if (myReq !== state.rankReqId) return;
            var list = win.MParse.pickList(res);
            state.total = (res && res.total) || list.length;
            state.items = append ? state.items.concat(list) : list;
            renderRankingList();
        } catch (err) {
            if (myReq !== state.rankReqId) return;
            if (!append) {
                win.MUI.renderError(listWrap, err.message, function () { loadRanking(false); });
            } else {
                state.page = Math.max(1, state.page - 1);
                win.MUI.toast('加载更多失败：' + err.message, 'error');
            }
        } finally {
            if (myReq === state.rankReqId) state.loading = false;
        }
    }

    function renderSimpleRows(listWrap, rows) {
        if (!rows.length) {
            win.MUI.renderEmpty(listWrap, '暂无数据');
            return;
        }
        listWrap.innerHTML = '<div class="m-card" style="padding:0;overflow:hidden;">' + rows.join('') + '</div>';
    }

    function disposeChart() {
        if (state.chartCtrl && typeof state.chartCtrl.dispose === 'function') {
            try { state.chartCtrl.dispose(); } catch (_) {}
        }
        state.chartCtrl = null;
    }

    function boardHref(code, name) {
        return '/m/board_detail.html?code=' + encodeURIComponent(code) +
            '&name=' + encodeURIComponent(name || code) +
            '&kind=' + encodeURIComponent(state.specialKind || 'industry') +
            '&board_code_source=tonghuashun';
    }

    function signedPct(v) {
        var n = Number(v);
        if (!isFinite(n)) return '--';
        return (n > 0 ? '+' : '') + n.toFixed(2) + '%';
    }

    function bubbleSize(yi) {
        var mag = Math.abs(Number(yi) || 0);
        var size = 10 + 13 * Math.log10(1 + mag);
        return Math.max(10, Math.min(42, size));
    }

    var QUAD_COLOR = {
        leading: '#d61f28',
        weakening: '#c9a227',
        lagging: '#0f9d5c',
        improving: '#6f8cff',
        neutral: '#8b9aab'
    };

    function mountSpecialChart(host, height) {
        disposeChart();
        if (!host || !win.MChart) return null;
        state.chartCtrl = win.MChart.create(host, {
            height: height || 320,
            showReadout: false,
            allowFullscreen: true
        });
        return state.chartCtrl;
    }

    function renderHeatmapChart() {
        var payload = state.heatmapPayload || { boards: [] };
        var board = null;
        if (state.heatmapBoardCode) {
            board = (payload.boards || []).filter(function (b) { return b.board_code === state.heatmapBoardCode; })[0] || null;
        }
        var host = doc.getElementById('mMarketsChart');
        var ctrl = mountSpecialChart(host, 380);
        if (!ctrl) return;
        var nodes = board
            ? (board.stocks || []).map(function (stock) {
                return {
                    name: stock.name,
                    code: stock.code,
                    value: stock.value,
                    change_percent: stock.change_percent,
                    itemStyle: { color: stock.color || '#2a3140' }
                };
            })
            : (payload.boards || []).map(function (item) {
                return {
                    name: item.board_name,
                    board_code: item.board_code,
                    change_percent: item.change_percent,
                    value: item.value,
                    itemStyle: { color: '#161c24' },
                    children: (item.stocks || []).map(function (stock) {
                        return {
                            name: stock.name,
                            code: stock.code,
                            value: stock.value,
                            change_percent: stock.change_percent,
                            itemStyle: { color: stock.color || '#2a3140' }
                        };
                    })
                };
            });
        if (!nodes.length) {
            ctrl.setReadout('暂无热力图数据');
            return;
        }
        var marketView = !board;
        ctrl.setOption({
            tooltip: {
                trigger: 'item',
                confine: true,
                formatter: function (params) {
                    var d = params.data || {};
                    if (d.code) return d.name + ' ' + d.code + '<br/>' + signedPct(d.change_percent);
                    return (d.name || '') + '<br/>' + signedPct(d.change_percent);
                }
            },
            series: [{
                type: 'treemap',
                roam: false,
                nodeClick: false,
                breadcrumb: { show: false },
                left: 0, right: 0, top: 0, bottom: 0,
                label: {
                    show: true,
                    color: '#f7fafc',
                    fontSize: 10,
                    formatter: function (params) {
                        var d = params.data || {};
                        if (!d.code) return '';
                        return d.name + '\n' + signedPct(d.change_percent);
                    }
                },
                upperLabel: {
                    show: marketView,
                    height: 20,
                    color: '#d9e2ec',
                    fontSize: 11,
                    backgroundColor: '#121820',
                    formatter: function (params) {
                        var d = params.data || {};
                        return (d.name || '') + '  ' + signedPct(d.change_percent);
                    }
                },
                itemStyle: { borderColor: '#0e141b', borderWidth: 1, gapWidth: marketView ? 2 : 1 },
                data: nodes
            }]
        });
        var chart = ctrl.getInstance();
        if (chart) {
            chart.off('click');
            chart.on('click', function (params) {
                var d = (params && params.data) || {};
                if (d.code) {
                    win.location.href = '/m/stock.html?code=' + encodeURIComponent(d.code) + '&name=' + encodeURIComponent(d.name || '');
                    return;
                }
                if (d.board_code && !state.heatmapBoardCode) {
                    state.heatmapBoardCode = d.board_code;
                    renderHeatmapPanel();
                }
            });
        }
    }

    function renderHeatmapPanel() {
        var heat = doc.getElementById('mMarketsBoardHeat');
        var listWrap = doc.getElementById('mMarketsListWrap');
        var payload = state.heatmapPayload || {};
        var board = null;
        if (state.heatmapBoardCode) {
            board = (payload.boards || []).filter(function (b) { return b.board_code === state.heatmapBoardCode; })[0] || null;
        }
        if (heat) {
            heat.innerHTML =
                '<div class="m-card" style="margin-bottom:10px;">' +
                    '<div class="m-card-header" style="margin-bottom:8px;">' +
                        '<div class="m-card-title">热力图</div>' +
                        '<span style="font-size:11px;color:var(--m-text-muted)">' + esc(payload.trade_date || '') +
                            ' · ' + esc(payload.board_count || 0) + ' 个板块</span>' +
                    '</div>' +
                    (board
                        ? '<button type="button" class="m-chip" id="mHeatmapBack">← 返回全市场 · ' + esc(board.board_name) + '</button>'
                        : '<div style="font-size:12px;color:var(--m-text-muted);margin-bottom:8px;">点击板块标题下钻，点击个股进入详情</div>') +
                    '<div id="mMarketsChart" style="margin-top:8px;"></div>' +
                '</div>';
            var back = doc.getElementById('mHeatmapBack');
            if (back) {
                back.addEventListener('click', function () {
                    state.heatmapBoardCode = null;
                    renderHeatmapPanel();
                });
            }
        }
        renderHeatmapChart();
        var boards = (payload.boards || []).slice().sort(function (a, b) {
            return Number(b.change_percent || 0) - Number(a.change_percent || 0);
        }).slice(0, 20);
        if (board) {
            renderSimpleRows(listWrap, (board.stocks || []).slice(0, 40).map(function (s) {
                var href = '/m/stock.html?code=' + encodeURIComponent(s.code || '') + '&name=' + encodeURIComponent(s.name || '');
                return '<a class="m-quote-row" href="' + href + '">' +
                    '<div style="min-width:0"><div class="m-quote-name">' + esc(s.name || s.code) + '</div><div class="m-quote-code m-num">' + esc(s.code || '') + '</div></div>' +
                    '<div class="m-quote-mid"><div class="m-quote-price m-num">' + win.MFormat.price(s.current_price) + '</div></div>' +
                    '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(s.change_percent) + '">' + win.MFormat.pct(s.change_percent) + '</div></a>';
            }));
            return;
        }
        renderSimpleRows(listWrap, boards.map(function (b) {
            return '<a class="m-quote-row" href="' + boardHref(b.board_code, b.board_name) + '">' +
                '<div style="min-width:0"><div class="m-quote-name">' + esc(b.board_name || b.board_code) + '</div><div class="m-quote-code">热力图</div></div>' +
                '<div class="m-quote-mid"><div class="m-quote-sub m-num">' + esc(b.board_code || '') + '</div></div>' +
                '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(b.change_percent) + '">' + win.MFormat.pct(b.change_percent) + '</div></a>';
        }));
    }

    function renderFundChart(payload) {
        var items = (payload && payload.items) || [];
        var host = doc.getElementById('mMarketsChart');
        var ctrl = mountSpecialChart(host, 340);
        if (!ctrl) return;
        if (!items.length) return;
        var labeled = {};
        items.slice().sort(function (a, b) {
            return Math.abs(b.main_net_yi) - Math.abs(a.main_net_yi);
        }).slice(0, 8).forEach(function (it) { labeled[it.board_code] = 1; });
        ctrl.setOption({
            grid: { left: 46, right: 12, top: 28, bottom: 36 },
            tooltip: {
                trigger: 'item',
                confine: true,
                formatter: function (params) {
                    var d = params.data || {};
                    var v = params.value || [];
                    return (d.name || '') + '<br/>涨跌幅 ' + signedPct(v[0]) + '<br/>净流入 ' + (v[1] != null ? Number(v[1]).toFixed(2) + '亿' : '--');
                }
            },
            xAxis: {
                type: 'value',
                name: '涨跌幅%',
                nameTextStyle: { color: '#8b9aab', fontSize: 10 },
                axisLabel: { color: '#8b9aab', fontSize: 10 },
                splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } }
            },
            yAxis: {
                type: 'value',
                name: '净流入(亿)',
                nameTextStyle: { color: '#8b9aab', fontSize: 10 },
                axisLabel: { color: '#8b9aab', fontSize: 10 },
                splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } }
            },
            series: [{
                type: 'scatter',
                data: items.map(function (item) {
                    var color = item.direction === 'in' ? '#d61f28' : (item.direction === 'out' ? '#0f9d5c' : '#8b9aab');
                    return {
                        name: item.board_name,
                        board_code: item.board_code,
                        value: [item.change_percent, item.main_net_yi],
                        itemStyle: { color: color, opacity: 0.82 }
                    };
                }),
                symbolSize: function (value) { return bubbleSize(value[1]); },
                label: {
                    show: true,
                    color: '#f7fafc',
                    fontSize: 10,
                    formatter: function (params) {
                        var d = params.data || {};
                        return labeled[d.board_code] ? d.name : '';
                    }
                },
                labelLayout: { hideOverlap: true },
                markLine: {
                    silent: true,
                    symbol: 'none',
                    lineStyle: { color: 'rgba(217,226,236,0.35)', type: 'dashed' },
                    data: [{ xAxis: 0 }, { yAxis: 0 }]
                }
            }]
        });
        var chart = ctrl.getInstance();
        if (chart) {
            chart.off('click');
            chart.on('click', function (params) {
                var d = (params && params.data) || {};
                if (d.board_code) win.location.href = boardHref(d.board_code, d.name);
            });
        }
    }

    function renderRotationChart() {
        var payload = state.rotationPayload || {};
        var dates = payload.dates || [];
        var boards = payload.boards || [];
        var index = state.rotationIndex;
        if (index < 0 || index >= dates.length) index = Math.max(0, dates.length - 1);
        state.rotationIndex = index;
        var host = doc.getElementById('mMarketsChart');
        var ctrl = mountSpecialChart(host, 340);
        if (!ctrl) return;
        var trail = 5;
        var series = [{
            type: 'line',
            data: [],
            silent: true,
            markLine: {
                silent: true,
                symbol: 'none',
                lineStyle: { color: 'rgba(217,226,236,0.35)' },
                data: [{ xAxis: 100 }, { yAxis: 100 }]
            }
        }];
        var minX = 100, maxX = 100, minY = 100, maxY = 100;
        boards.forEach(function (board) {
            var pts = Array.isArray(board.points) ? board.points : [];
            var slice = pts.slice(Math.max(0, index - trail + 1), index + 1).filter(function (p) {
                return p && p.rs_ratio != null && p.rs_momentum != null;
            });
            if (!slice.length) return;
            slice.forEach(function (p) {
                minX = Math.min(minX, Number(p.rs_ratio));
                maxX = Math.max(maxX, Number(p.rs_ratio));
                minY = Math.min(minY, Number(p.rs_momentum));
                maxY = Math.max(maxY, Number(p.rs_momentum));
            });
            var head = slice[slice.length - 1];
            var tone = QUAD_COLOR[head.quadrant] || QUAD_COLOR.neutral;
            series.push({
                name: board.board_name,
                type: 'line',
                data: slice.map(function (p) { return [p.rs_ratio, p.rs_momentum]; }),
                showSymbol: true,
                symbolSize: 7,
                lineStyle: { width: 1.4, color: tone },
                itemStyle: { color: tone },
                board_code: board.board_code
            });
        });
        var padX = Math.max(0.8, (maxX - minX) * 0.12);
        var padY = Math.max(0.8, (maxY - minY) * 0.12);
        ctrl.setOption({
            grid: { left: 42, right: 12, top: 20, bottom: 32 },
            tooltip: { trigger: 'item', confine: true },
            xAxis: {
                type: 'value', min: minX - padX, max: maxX + padX, name: '相对强弱',
                nameTextStyle: { color: '#8b9aab', fontSize: 10 },
                axisLabel: { color: '#8b9aab', fontSize: 10, formatter: function (v) { return Number(v).toFixed(1); } },
                splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } }
            },
            yAxis: {
                type: 'value', min: minY - padY, max: maxY + padY, name: '相对动量',
                nameTextStyle: { color: '#8b9aab', fontSize: 10 },
                axisLabel: { color: '#8b9aab', fontSize: 10, formatter: function (v) { return Number(v).toFixed(1); } },
                splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } }
            },
            series: series
        });
        var chart = ctrl.getInstance();
        if (chart) {
            chart.off('click');
            chart.on('click', function (params) {
                var code = params && params.seriesName
                    ? ((boards.filter(function (b) { return b.board_name === params.seriesName; })[0] || {}).board_code)
                    : null;
                if (code) win.location.href = boardHref(code, params.seriesName);
            });
        }
    }

    async function loadSpecial() {
        var heat = doc.getElementById('mMarketsBoardHeat');
        var listWrap = doc.getElementById('mMarketsListWrap');
        disposeChart();
        if (heat) heat.innerHTML = '';
        win.MUI.renderSkeleton(listWrap, 6, 'cards');
        var kind = state.specialKind === 'concept' ? 'concept' : 'industry';
        try {
            if (state.special === 'hot') {
                if (heat) {
                    heat.innerHTML = '<div class="m-state-desc" style="margin-bottom:8px;">按成交量排序的真实热门标的，来自行情榜。</div>';
                }
                var hotRes = await win.MApi.get('/api/stock/quote_board_list?ranking_type=volume&market=all&page=1&page_size=30', { skipRedirect: true });
                var hotList = win.MParse.pickList(hotRes);
                renderSimpleRows(listWrap, hotList.map(function (s) {
                    var code = s.code || s.stock_code || '';
                    var name = s.name || s.stock_name || code;
                    var pct = s.change_percent != null ? s.change_percent : s.pct_chg;
                    var href = '/m/stock.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name);
                    return '<a class="m-quote-row" href="' + href + '">' +
                        '<div style="min-width:0"><div class="m-quote-name">' + esc(name) + '</div>' +
                        '<div class="m-quote-code m-num">' + esc(code) + (s.amount != null ? (' · 额 ' + win.MFormat.amount(s.amount)) : '') + '</div></div>' +
                        '<div class="m-quote-mid"><div class="m-quote-price m-num">' + win.MFormat.price(s.current_price != null ? s.current_price : s.current) + '</div></div>' +
                        '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(pct) + '">' + win.MFormat.pct(pct) + '</div></a>';
                }));
                return;
            }
            if (state.special === 'stats') {
                var [idxRes, riseRes, fallRes, reviewRes] = await Promise.all([
                    win.MApi.get('/api/market/indices', { skipRedirect: true }).catch(function () { return null; }),
                    win.MApi.get('/api/stock/quote_board_list?ranking_type=rise&market=all&page=1&page_size=1', { skipRedirect: true }).catch(function () { return null; }),
                    win.MApi.get('/api/stock/quote_board_list?ranking_type=fall&market=all&page=1&page_size=1', { skipRedirect: true }).catch(function () { return null; }),
                    win.MApi.get('/api/market_review/daily', { skipRedirect: true }).catch(function () { return null; })
                ]);
                var indices = (idxRes && Array.isArray(idxRes.data)) ? idxRes.data : [];
                var review = (reviewRes && reviewRes.data) ? reviewRes.data : reviewRes;
                var rules = (review && review.rules_json) || {};
                var breadth = ((rules.market_env || {}).breadth) || {};
                var volSum = indices.reduce(function (acc, it) { return acc + (Number(it.volume) || 0); }, 0);
                if (heat) heat.innerHTML = '';
                listWrap.innerHTML =
                    '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">市场统计</div>' +
                    '<div class="m-kv-list">' +
                        '<div class="m-kv-item"><span class="m-kv-key">核心指数成交量合计</span><span class="m-kv-val m-num">' + win.MFormat.volume(volSum) + '</span></div>' +
                        '<div class="m-kv-item"><span class="m-kv-key">上涨家数</span><span class="m-kv-val m-num">' + esc(breadth.up_count != null ? breadth.up_count : '--') + '</span></div>' +
                        '<div class="m-kv-item"><span class="m-kv-key">下跌家数</span><span class="m-kv-val m-num">' + esc(breadth.down_count != null ? breadth.down_count : '--') + '</span></div>' +
                        '<div class="m-kv-item"><span class="m-kv-key">涨停 / 跌停</span><span class="m-kv-val m-num">' +
                            esc((review && review.limit_up_count != null ? review.limit_up_count : '--') + ' / ' + (breadth.limit_down_count != null ? breadth.limit_down_count : '--')) +
                        '</span></div>' +
                        '<div class="m-kv-item"><span class="m-kv-key">涨幅榜覆盖</span><span class="m-kv-val m-num">' + esc((riseRes && riseRes.total) != null ? riseRes.total : '--') + '</span></div>' +
                        '<div class="m-kv-item"><span class="m-kv-key">跌幅榜覆盖</span><span class="m-kv-val m-num">' + esc((fallRes && fallRes.total) != null ? fallRes.total : '--') + '</span></div>' +
                    '</div></div>' +
                    (indices.length ? '<div class="m-card" style="padding:0;overflow:hidden;">' + indices.slice(0, 8).map(function (idx) {
                        var pct = idx.change_percent;
                        return '<a class="m-quote-row" href="/m/index_detail.html?code=' + encodeURIComponent(idx.code || '') + '&name=' + encodeURIComponent(idx.name || '') + '">' +
                            '<div style="min-width:0"><div class="m-quote-name">' + esc(idx.name || idx.code) + '</div>' +
                            '<div class="m-quote-code m-num">量 ' + win.MFormat.volume(idx.volume) + '</div></div>' +
                            '<div class="m-quote-mid"><div class="m-quote-price m-num">' + win.MFormat.price(idx.current) + '</div></div>' +
                            '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(pct) + '">' + win.MFormat.pct(pct) + '</div></a>';
                    }).join('') + '</div>' : '');
                return;
            }
            if (state.special === 'heatmap') {
                var hm = await win.MApi.get('/api/market/heatmap?board_kind=' + encodeURIComponent(kind), { skipRedirect: true });
                state.heatmapPayload = (hm && hm.data) ? hm.data : hm;
                if (!(state.heatmapPayload && Array.isArray(state.heatmapPayload.boards) && state.heatmapPayload.boards.length)) {
                    win.MUI.renderEmpty(listWrap, '暂无热力图数据');
                    return;
                }
                renderHeatmapPanel();
                return;
            }
            if (state.special === 'fund') {
                var fb = await win.MApi.get('/api/market/fund-bubbles?board_kind=' + encodeURIComponent(kind), { skipRedirect: true });
                var fbData = (fb && fb.data) ? fb.data : fb;
                var bubbles = Array.isArray(fbData.items) ? fbData.items : win.MParse.pickList(fb);
                if (!bubbles.length) {
                    win.MUI.renderEmpty(listWrap, '暂无资金气泡数据');
                    return;
                }
                if (heat) {
                    heat.innerHTML =
                        '<div class="m-card" style="margin-bottom:10px;">' +
                            '<div class="m-card-header" style="margin-bottom:8px;">' +
                                '<div class="m-card-title">资金气泡</div>' +
                                '<span style="font-size:11px;color:var(--m-text-muted)">' + esc(fbData.trade_date || '') +
                                    ' · 流入 ' + esc(fbData.in_count || 0) + ' · 流出 ' + esc(fbData.out_count || 0) + '</span>' +
                            '</div>' +
                            '<div style="font-size:12px;color:var(--m-text-muted);margin-bottom:8px;">横轴涨跌幅，纵轴主力净流入。气泡大小表示资金规模。</div>' +
                            '<div id="mMarketsChart"></div>' +
                        '</div>';
                }
                renderFundChart(fbData);
                renderSimpleRows(listWrap, bubbles.slice().sort(function (a, b) {
                    return Math.abs(b.main_net_yi || 0) - Math.abs(a.main_net_yi || 0);
                }).slice(0, 30).map(function (b) {
                    var name = b.board_name || b.name || '--';
                    var code = b.board_code || b.code || name;
                    var net = win.MParse.netInflow(b);
                    var pct = b.change_percent != null ? b.change_percent : b.pct;
                    return '<a class="m-quote-row" href="' + boardHref(code, name) + '">' +
                        '<div style="min-width:0"><div class="m-quote-name">' + esc(name) + '</div>' +
                        '<div class="m-quote-code">净流入 ' + esc(win.MFormat.amount(net)) + '</div></div>' +
                        '<div class="m-quote-mid"><div class="m-quote-sub m-num">' + esc(code) + '</div></div>' +
                        '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(pct) + '">' + win.MFormat.pct(pct) + '</div></a>';
                }));
                return;
            }
            if (state.special === 'rotation') {
                var rot = await win.MApi.get('/api/market/rotation?window=10&lookback=250&board_kind=' + encodeURIComponent(kind), { skipRedirect: true });
                var rotData = (rot && rot.data) ? rot.data : rot;
                state.rotationPayload = rotData;
                var items = Array.isArray(rotData.boards) ? rotData.boards : win.MParse.pickList(rot);
                if (!items.length) {
                    win.MUI.renderEmpty(listWrap, '暂无相对轮动数据');
                    return;
                }
                var dates = rotData.dates || [];
                state.rotationIndex = Math.max(0, dates.length - 1);
                if (heat) {
                    heat.innerHTML =
                        '<div class="m-card" style="margin-bottom:10px;">' +
                            '<div class="m-card-header" style="margin-bottom:8px;">' +
                                '<div class="m-card-title">相对轮动</div>' +
                                '<span id="mRotationDateLabel" style="font-size:11px;color:var(--m-text-muted)">' + esc(dates[state.rotationIndex] || '') +
                                    ' · 相对' + esc(rotData.benchmark_name || '沪深300') + '</span>' +
                            '</div>' +
                            '<div style="font-size:12px;color:var(--m-text-muted);margin-bottom:8px;">横轴相对强弱，纵轴相对动量。拖动日期可回看轨迹。</div>' +
                            '<input type="range" id="mRotationSlider" min="0" max="' + Math.max(0, dates.length - 1) + '" value="' + state.rotationIndex + '" style="width:100%;margin-bottom:8px;">' +
                            '<div id="mMarketsChart"></div>' +
                        '</div>';
                    var slider = doc.getElementById('mRotationSlider');
                    var dateLbl = doc.getElementById('mRotationDateLabel');
                    if (slider) {
                        slider.addEventListener('input', function () {
                            state.rotationIndex = Number(slider.value) || 0;
                            if (dateLbl) {
                                dateLbl.textContent = (dates[state.rotationIndex] || '') + ' · 相对' + (rotData.benchmark_name || '沪深300');
                            }
                            renderRotationChart();
                        });
                    }
                }
                renderRotationChart();
                renderSimpleRows(listWrap, items.slice(0, 30).map(function (b) {
                    var name = b.board_name || b.name || '--';
                    var code = b.board_code || b.code || name;
                    var tip = (Array.isArray(b.points) && b.points.length) ? b.points[b.points.length - 1] : {};
                    var rs = tip.rs_ratio;
                    var quad = win.MParse.quadrantLabel(tip.quadrant || '');
                    return '<a class="m-quote-row" href="' + boardHref(code, name) + '">' +
                        '<div style="min-width:0"><div class="m-quote-name">' + esc(name) + '</div>' +
                        '<div class="m-quote-code">' + esc(quad || '相对轮动') + '</div></div>' +
                        '<div class="m-quote-mid"><div class="m-quote-price m-num">RS ' + esc(rs != null ? win.MFormat.price(rs, 2) : '--') + '</div></div>' +
                        '<div class="m-pct-box m-num" style="background:var(--m-flat-bg);color:var(--m-text-secondary);font-size:11px;">' + esc(quad || '轮动') + '</div></a>';
                }));
                return;
            }
            if (state.special === 'dragon') {
                var dtUrl = '/api/market/dragon-tiger?board_type=' + encodeURIComponent(state.dragonType || 'all');
                if (state.dragonDate) dtUrl += '&date=' + encodeURIComponent(state.dragonDate);
                var dt = await win.MApi.get(dtUrl, { skipRedirect: true });
                var dtData = (dt && dt.data) ? dt.data : dt;
                var stocks = win.MParse.pickList(dt);
                if (heat) {
                    heat.innerHTML =
                        '<div class="m-date-filter-row">' +
                            '<input class="m-date-input" id="mDragonDate" type="date" value="' + esc(state.dragonDate || (dtData && dtData.trade_date) || '') + '">' +
                            '<button type="button" class="m-chip' + (state.dragonType === 'all' ? ' active' : '') + '" data-lhb="all">全部</button>' +
                            '<button type="button" class="m-chip' + (state.dragonType === 'org' ? ' active' : '') + '" data-lhb="org">机构</button>' +
                            '<button type="button" class="m-chip' + (state.dragonType === 'hot_money' ? ' active' : '') + '" data-lhb="hot_money">游资</button>' +
                        '</div>' +
                        '<div style="font-size:12px;color:var(--m-text-muted);margin-bottom:8px;">披露日 ' + esc((dtData && dtData.trade_date) || '--') +
                        (dtData && dtData.stock_count != null ? (' · ' + dtData.stock_count + ' 只') : '') + '</div>';
                    var dragonDateEl = heat.querySelector('#mDragonDate');
                    if (dragonDateEl) {
                        dragonDateEl.addEventListener('change', function () {
                            state.dragonDate = dragonDateEl.value || '';
                            loadSpecial();
                        });
                    }
                    heat.querySelectorAll('[data-lhb]').forEach(function (btn) {
                        btn.addEventListener('click', function () {
                            state.dragonType = btn.getAttribute('data-lhb') || 'all';
                            loadSpecial();
                        });
                    });
                }
                renderSimpleRows(listWrap, stocks.slice(0, 50).map(function (s) {
                    var code = s.code || '';
                    var name = s.name || code;
                    var pct = s.change_percent;
                    var href = '/m/stock.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name);
                    var netVal = Number(s.net_value);
                    var netLabel = (isFinite(netVal) && netVal < 0) ? '净卖 ' : '净买 ';
                    var netCls = isFinite(netVal) ? win.MFormat.trendClass(netVal) : '';
                    return '<a class="m-quote-row" href="' + href + '">' +
                        '<div style="min-width:0"><div class="m-quote-name">' + esc(name) + '</div>' +
                        '<div class="m-quote-code m-num m-ellipsis">' + esc(code) + (s.reason ? (' · ' + esc(s.reason)) : '') + '</div></div>' +
                        '<div class="m-quote-mid"><div class="m-quote-sub m-num ' + netCls + '">' + netLabel + esc(fmtYi(s.net_value)) + '亿</div></div>' +
                        '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(pct) + '">' + win.MFormat.pct(pct) + '</div></a>';
                }));
                return;
            }
            if (state.special === 'auction') {
                await loadAuction(false);
                return;
            }
            win.MUI.renderEmpty(listWrap, '未知专题');
        } catch (err) {
            win.MUI.renderError(listWrap, err.message, loadSpecial);
        }
    }

    async function loadAuction(append) {
        var heat = doc.getElementById('mMarketsBoardHeat');
        var listWrap = doc.getElementById('mMarketsListWrap');
        if (!append) {
            state.auctionPage = 1;
            state.auctionItems = [];
        }
        var aqUrl = '/api/market/auction/list?page=' + state.auctionPage + '&page_size=40&stage=' + encodeURIComponent(state.auctionStage || 'final');
        if (state.auctionDate) aqUrl += '&date=' + encodeURIComponent(state.auctionDate);
        var aq = await win.MApi.get(aqUrl, { skipRedirect: true });
        var aqItems = win.MParse.pickList(aq);
        state.auctionTotal = (aq && aq.total) || (append ? state.auctionItems.length + aqItems.length : aqItems.length);
        state.auctionItems = append ? state.auctionItems.concat(aqItems) : aqItems;
        if (heat && !append) {
            heat.innerHTML =
                '<div class="m-date-filter-row">' +
                    '<input class="m-date-input" id="mAuctionDate" type="date" value="' + esc(state.auctionDate || (aq && aq.trade_date) || '') + '">' +
                    '<button type="button" class="m-chip' + (state.auctionStage === 'final' ? ' active' : '') + '" data-aq-stage="final">收盘竞价</button>' +
                    '<button type="button" class="m-chip' + (state.auctionStage === 'live' ? ' active' : '') + '" data-aq-stage="live">实时竞价</button>' +
                '</div>' +
                '<div style="font-size:12px;color:var(--m-text-muted);margin-bottom:8px;">竞价日 ' + esc((aq && aq.trade_date) || '--') +
                (aq && aq.total != null ? (' · ' + aq.total + ' 只') : '') + '</div>';
            var auctionDateEl = heat.querySelector('#mAuctionDate');
            if (auctionDateEl) {
                auctionDateEl.addEventListener('change', function () {
                    state.auctionDate = auctionDateEl.value || '';
                    loadSpecial();
                });
            }
            heat.querySelectorAll('[data-aq-stage]').forEach(function (btn) {
                btn.addEventListener('click', function () {
                    state.auctionStage = btn.getAttribute('data-aq-stage') || 'final';
                    loadSpecial();
                });
            });
        }
        renderSimpleRows(listWrap, state.auctionItems.map(function (s) {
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
        if (state.auctionItems.length < state.auctionTotal) {
            var more = doc.createElement('button');
            more.type = 'button';
            more.className = 'm-btn m-btn-ghost m-btn-block';
            more.textContent = '加载更多';
            more.addEventListener('click', function () {
                state.auctionPage += 1;
                loadAuction(true);
            });
            listWrap.appendChild(more);
        }
    }

    function switchTab(tab) {
        disposeChart();
        state.rankReqId = (state.rankReqId || 0) + 1;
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
