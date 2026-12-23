/**
 * 移动端策略选股页控制器（m/js/screening.js）
 * - 策略参数全部收纳至 m-drawer；支持耗时接口 AbortController 取消与重试
 * - 结果卡片流采用 MUI.createBatchList 分批渲染，点击看明细或直达个股/策略追溯
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };

    var STRATEGIES = {
        urt: {
            name: 'URT 上升趋势',
            tracePage: 'stock_urt_trace.html',
            slow: true,
            buildUrl: function (f) {
                var scope = f.scope === 'watchlist' || f.scope === 'hk' || f.scope === 'industry_board' || f.scope === 'concept_board' ? f.scope : 'cn';
                var q = new URLSearchParams({
                    scope: scope,
                    prefer_cache: scope === 'cn' || scope === 'hk' ? 'true' : 'false',
                    force_realtime: 'false'
                });
                if (f.minScore !== '' && isFinite(Number(f.minScore))) q.set('min_score', f.minScore);
                if (f.tradeDate) q.set('date', f.tradeDate);
                if (f.boardSegment) q.set('cn_board_segment', f.boardSegment);
                if (scope === 'industry_board' && f.boardCode) q.set('industry_board_code', f.boardCode);
                if (scope === 'concept_board' && f.boardCode) q.set('concept_board_code', f.boardCode);
                if (f.includeNonBuy) q.set('include_non_buy', 'true');
                return '/api/screening/urt-strategy?' + q.toString();
            }
        },
        csb: {
            name: 'CSB 通道突破',
            tracePage: 'stock_csb_trace.html',
            buildUrl: function (f) {
                var scope = f.scope === 'watchlist' || f.scope === 'industry_board' || f.scope === 'concept_board' ? f.scope : 'market';
                var q = new URLSearchParams({
                    scope: scope,
                    entry_only: f.entryOnly === false ? 'false' : 'true',
                    trace_only: 'true',
                    max_results: String(f.limit || 200)
                });
                if (f.tradeDate) q.set('date', f.tradeDate);
                if (f.signalType) q.set('signal_type', f.signalType);
                if (f.boardSegment) q.set('cn_board_segment', f.boardSegment);
                if (scope === 'industry_board' && f.boardCode) q.set('industry_board_code', f.boardCode);
                if (scope === 'concept_board' && f.boardCode) q.set('concept_board_code', f.boardCode);
                return '/api/screening/csb-strategy?' + q.toString();
            }
        },
        smc: {
            name: 'SMC 结构事件',
            tracePage: 'stock_smc_trace.html',
            needWatchlistCodes: true,
            buildUrl: function (f, extraCodes) {
                var scope = f.scope === 'watchlist' || f.scope === 'industry_board' || f.scope === 'concept_board' ? f.scope : 'market';
                var q = new URLSearchParams({
                    scope: scope,
                    entry_only: f.entryOnly === true ? 'true' : 'false',
                    strict_quality: 'false',
                    trace_only: 'true'
                });
                if (f.tradeDate) q.set('trade_date', f.tradeDate);
                if (f.signalType) q.set('signal_type', f.signalType);
                if (f.boardSegment) q.set('cn_board_segments', f.boardSegment);
                if ((scope === 'watchlist' || scope === 'industry_board' || scope === 'concept_board') && extraCodes && extraCodes.length) {
                    q.set('stock_codes', extraCodes.join(','));
                }
                return '/api/stock/smc-strategy/screen?' + q.toString();
            }
        },
        gms: {
            name: 'GMS 多维融合',
            tracePage: 'stock_gms_trace.html',
            slow: true,
            buildUrl: function (f) {
                var scope = f.scope === 'watchlist' || f.scope === 'hk' || f.scope === 'etf' || f.scope === 'industry_board' || f.scope === 'concept_board' ? f.scope : 'cn';
                var timeframe = f.timeframe === 'weekly' && scope !== 'hk' && scope !== 'etf' ? 'weekly' : 'daily';
                var q = new URLSearchParams({
                    scope: scope,
                    trace_only: 'true',
                    timeframe: timeframe
                });
                if (f.minScore !== '' && isFinite(Number(f.minScore))) q.set('min_score', f.minScore);
                if (f.tradeDate) q.set('date', f.tradeDate);
                if (f.buyType) q.set('buy_type_filter', f.buyType);
                if (f.boardSegment) q.set('cn_board_segment', f.boardSegment);
                if (scope === 'industry_board' && f.boardCode) q.set('industry_board_code', f.boardCode);
                if (scope === 'concept_board' && f.boardCode) q.set('concept_board_code', f.boardCode);
                return '/api/screening/gms-strategy?' + q.toString();
            }
        },
        sbbr: {
            name: 'SBBR 做小做底',
            tracePage: 'stock_sbbr_trace.html',
            buildUrl: function (f) {
                var scope = f.scope === 'watchlist' || f.scope === 'industry_board' || f.scope === 'concept_board' ? f.scope : 'market';
                var q = new URLSearchParams({
                    scope: scope,
                    entry_only: f.entryOnly === false ? 'false' : 'true',
                    require_bottom: 'true',
                    require_size: 'true',
                    trace_only: 'true',
                    max_results: String(f.limit || 200)
                });
                if (f.tradeDate) q.set('date', f.tradeDate);
                if (f.boardSegment) q.set('cn_board_segment', f.boardSegment);
                if (scope === 'industry_board' && f.boardCode) q.set('industry_board_code', f.boardCode);
                if (scope === 'concept_board' && f.boardCode) q.set('concept_board_code', f.boardCode);
                return '/api/screening/sbbr-strategy?' + q.toString();
            }
        },
        rpe: {
            name: 'RPE 策略',
            tracePage: 'stock_rpe_trace.html',
            buildUrl: function (f) {
                var scope = f.scope === 'watchlist' || f.scope === 'industry_board' || f.scope === 'concept_board' ? f.scope : 'cn';
                var q = new URLSearchParams({
                    scope: scope,
                    entry_only: f.entryOnly === true ? 'true' : 'false',
                    adjust: 'none',
                    trace_only: 'true',
                    max_results: String(f.limit || 200)
                });
                if (f.tradeDate) q.set('date', f.tradeDate);
                if (f.signalType) q.set('signal_type', f.signalType);
                if (scope === 'industry_board' && f.boardCode) q.set('industry_board_code', f.boardCode);
                if (scope === 'concept_board' && f.boardCode) q.set('concept_board_code', f.boardCode);
                return '/api/screening/rpe-strategy?' + q.toString();
            }
        },
        cupb: {
            name: 'CUPB 杯柄形态',
            tracePage: 'stock_cupb_trace.html',
            buildUrl: function (f) {
                var q = new URLSearchParams({ limit: String(f.limit || 100), offset: '0' });
                if (f.tradeDate) q.set('trade_date', f.tradeDate);
                if (f.signalType) q.set('status', f.signalType);
                if (f.boardSegment) q.set('cn_board_segments', f.boardSegment);
                return '/api/stock/cupb/signals?' + q.toString();
            }
        },
        sepa: {
            name: 'SEPA 趋势模板',
            tracePage: 'stock_rs_trace.html',
            slow: true,
            buildUrl: function (f) {
                var q = new URLSearchParams({ limit_codes: '300' });
                if (f.tradeDate) q.set('trade_date', f.tradeDate);
                if (f.signalType) q.set('status', f.signalType);
                if (f.includeForming) q.set('include_forming', 'true');
                return '/api/stock/sepa/screen?' + q.toString();
            }
        },
        vsb: {
            name: '三倍量观察',
            tracePage: 'stock_vsb_trace.html',
            buildUrl: function (f) {
                var q = new URLSearchParams({ page: '1', page_size: String(f.limit || 100) });
                if (f.keyword) q.set('keyword', f.keyword);
                return '/api/stock/triple-volume-observe/list?' + q.toString();
            }
        },
        pvfrs: {
            name: 'PVFRS 策略',
            tracePage: 'stock_pvfrs_trace.html',
            buildUrl: function (f) {
                return '/api/screening/pvfrs-strategy?scope=' + encodeURIComponent(f.scope === 'watchlist' ? 'watchlist' : 'all');
            }
        },
        'cyb-midline': {
            name: '创业板中线',
            tracePage: 'stock_cyb_midline_trace.html',
            slow: true,
            buildUrl: function () { return '/api/screening/cyb-midline-strategy?months=4'; }
        },
        'parking-apron': {
            name: '停机坪',
            tracePage: 'stock_parking_apron_trace.html',
            slow: true,
            buildUrl: function () { return '/api/screening/parking-apron-strategy'; }
        },
        'backtrace-ma250': {
            name: '回踩年线',
            tracePage: 'stock_backtrace_ma250_trace.html',
            slow: true,
            buildUrl: function () { return '/api/screening/backtrace-ma250-strategy'; }
        },
        'high-tight-flag': {
            name: '高而窄的旗形',
            tracePage: 'stock_high_tight_flag_trace.html',
            slow: true,
            buildUrl: function () { return '/api/screening/high-tight-flag-strategy'; }
        },
        'one-yang-three-lines': {
            name: '一阳穿三线',
            tracePage: 'stock_one_yang_trace.html',
            slow: true,
            buildUrl: function () {
                return '/api/screening/one-yang-three-lines?min_increase_percent=3&min_body_ratio=0.7&min_cross_lines=3&min_volume_ratio=2&min_turnover_rate=3&max_turnover_rate=10&recent_days=1&ma_periods=5,10,20,30';
            }
        },
        canslim: {
            name: 'CANSLIM',
            tracePage: 'stock_rs_trace.html',
            slow: true,
            buildUrl: function (f) {
                var q = new URLSearchParams({
                    market_filter: '1', filter_c: '1', filter_a: '1', filter_n: '1',
                    filter_s: '1', filter_l: '1', a_require_growth: '1'
                });
                if (f.tradeDate) q.set('asof', f.tradeDate);
                return '/api/screening/canslim?' + q.toString();
            }
        }
    };

    var OBSERVE_SOURCE = {
        urt: 'urt', csb: 'csb', smc: 'smc', gms: 'gms', sbbr: 'sbbr', rpe: 'rpe',
        vsb: 'triple_volume'
    };

    var SORT_OPTIONS = [
        { key: 'score', label: '综合分（高→低）' },
        { key: 'pct_desc', label: '涨跌幅（高→低）' },
        { key: 'pct_asc', label: '涨跌幅（低→高）' },
        { key: 'price_desc', label: '现价（高→低）' }
    ];

    var state = {
        strategy: 'urt',
        filters: {
            scope: 'all',
            minScore: '',
            tradeDate: '',
            keyword: '',
            boardCode: '',
            boardSegment: '',
            signalType: '',
            buyType: '',
            timeframe: 'daily',
            entryOnly: false,
            includeNonBuy: false,
            includeForming: false,
            limit: 200
        },
        sortKey: 'score',
        rawItems: [],
        lastMeta: '',
        abortCtrl: null,
        batchCtrl: null
    };

    function extractItems(res) {
        return win.MParse.pickList(res);
    }

    function normalizeItem(it) {
        return {
            code: it.code || it.stock_code || it.symbol || '',
            name: it.name || it.stock_name || it.code || '',
            price: it.current_price != null ? it.current_price : (it.current != null ? it.current : (it.close != null ? it.close : it.price)),
            pct: it.change_percent != null ? it.change_percent : (it.pct_chg != null ? it.pct_chg : it.change_pct),
            score: it.total_score != null ? it.total_score : (it.score != null ? it.score : (it.composite_score != null ? it.composite_score : it.rs_rating)),
            signal: it.signal || it.signal_label || it.grade || it.stage || it.pattern || '',
            tradeDate: it.trade_date || it.signal_date || it.date || '',
            raw: it
        };
    }

    function getDisplayItems() {
        var list = state.rawItems.slice();
        if (state.filters.keyword) {
            var kw = state.filters.keyword.toLowerCase();
            list = list.filter(function (x) {
                return x.code.toLowerCase().indexOf(kw) !== -1 || x.name.toLowerCase().indexOf(kw) !== -1;
            });
        }
        if (state.filters.minScore !== '' && isFinite(Number(state.filters.minScore))) {
            var ms = Number(state.filters.minScore);
            list = list.filter(function (x) { return x.score == null || Number(x.score) >= ms; });
        }
        function toNumOr(v, fallback) {
            if (v == null || v === '' || typeof v === 'boolean') return fallback;
            var n = Number(v);
            return isFinite(n) ? n : fallback;
        }
        list.sort(function (a, b) {
            if (state.sortKey === 'score') return toNumOr(b.score, -999) - toNumOr(a.score, -999);
            if (state.sortKey === 'pct_desc') return toNumOr(b.pct, -999) - toNumOr(a.pct, -999);
            if (state.sortKey === 'pct_asc') return toNumOr(a.pct, 999) - toNumOr(b.pct, 999);
            if (state.sortKey === 'price_desc') return toNumOr(b.price, -999) - toNumOr(a.price, -999);
            return 0;
        });
        return list;
    }

    function openDetailDrawer(item) {
        var cfg = STRATEGIES[state.strategy] || STRATEGIES.urt;
        var qs = 'code=' + encodeURIComponent(item.code) + '&name=' + encodeURIComponent(item.name) + (state.filters.scope === 'hk' ? '&market=hk' : '');
        var entries = Object.entries(item.raw || {}).filter(function (kv) {
            return kv[1] != null && typeof kv[1] !== 'object';
        }).slice(0, 18);
        var labelOf = (win.MTraceShell && win.MTraceShell.formatKey)
            ? win.MTraceShell.formatKey
            : function (k) { return k; };
        var valOf = (win.MTraceShell && win.MTraceShell.formatVal)
            ? win.MTraceShell.formatVal
            : function (v) { return String(v); };

        win.MDrawer.open({
            title: item.name + ' (' + item.code + ')',
            content:
                '<div class="m-grid-2" style="margin-bottom:14px;">' +
                    '<a class="m-btn m-btn-primary" href="/m/stock.html?' + qs + '">看个股K线</a>' +
                    '<a class="m-btn m-btn-gold" href="/m/' + cfg.tracePage + '?' + qs + '">策略追溯</a>' +
                '</div>' +
                '<div class="m-kv-list">' + entries.map(function (kv) {
                    return '<div class="m-kv-item"><span class="m-kv-key">' + esc(labelOf(kv[0])) + '</span><span class="m-kv-val m-num">' + esc(valOf(kv[1])) + '</span></div>';
                }).join('') + '</div>'
        });
    }

    function renderList() {
        var container = doc.getElementById('mScreenList');
        var countEl = doc.getElementById('mScreenCountText');
        if (state.batchCtrl) {
            state.batchCtrl.destroy();
            state.batchCtrl = null;
        }
        var items = getDisplayItems();
        if (countEl) {
            countEl.textContent = (STRATEGIES[state.strategy].name) + ' · 共 ' + items.length + ' 只' + (state.lastMeta ? (' · ' + state.lastMeta) : '');
        }

        state.batchCtrl = win.MUI.createBatchList({
            container: container,
            items: items,
            batchSize: 40,
            emptyTitle: '未命中符合条件的标的',
            emptyDesc: '可点击「筛选条件」调整范围或最低评分',
            renderItem: function (item) {
                var card = doc.createElement('div');
                card.className = 'm-card';
                card.style.marginBottom = '10px';
                var cfg = STRATEGIES[state.strategy];
                var qs = 'code=' + encodeURIComponent(item.code) + '&name=' + encodeURIComponent(item.name) + (state.filters.scope === 'hk' ? '&market=hk' : '');
                card.innerHTML =
                    '<div style="display:flex;align-items:center;justify-content:space-between;gap:10px;">' +
                        '<div style="min-width:0;flex:1;">' +
                            '<div style="display:flex;align-items:center;gap:6px;">' +
                                '<span style="font-size:15px;font-weight:700;" class="m-ellipsis">' + esc(item.name) + '</span>' +
                                '<span class="m-num" style="font-size:12px;color:var(--m-text-muted)">' + esc(item.code) + '</span>' +
                            '</div>' +
                            '<div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:6px;">' +
                                (item.score != null ? '<span class="m-badge m-pill-gold m-num">评分 ' + win.MFormat.price(item.score, 1) + '</span>' : '') +
                                (item.signal ? '<span class="m-badge m-pill-blue">' + esc(item.signal) + '</span>' : '') +
                                (item.tradeDate ? '<span class="m-badge m-pill-flat m-num">' + esc(item.tradeDate) + '</span>' : '') +
                            '</div>' +
                        '</div>' +
                        '<div style="text-align:right;flex-shrink:0;">' +
                            '<div class="m-num" style="font-size:16px;font-weight:700">' + win.MFormat.price(item.price) + '</div>' +
                            '<div class="m-num ' + win.MFormat.trendClass(item.pct) + '" style="font-size:13px;font-weight:600">' + win.MFormat.pct(item.pct) + '</div>' +
                        '</div>' +
                    '</div>' +
                    '<div style="display:flex;gap:8px;margin-top:10px;padding-top:10px;border-top:1px solid var(--m-border);">' +
                        '<a class="m-chip" style="flex:1" href="/m/stock.html?' + qs + '">个股行情</a>' +
                        '<a class="m-chip" style="flex:1" href="/m/' + cfg.tracePage + '?' + qs + '">策略追溯</a>' +
                        '<button type="button" class="m-chip m-detail-btn" style="flex:1">因子明细</button>' +
                        '<button type="button" class="m-chip m-observe-btn" style="flex:1">加入观察</button>' +
                    '</div>';
                card.querySelector('.m-detail-btn').addEventListener('click', function () {
                    openDetailDrawer(item);
                });
                card.querySelector('.m-observe-btn').addEventListener('click', async function (ev) {
                    var btn = ev.currentTarget;
                    if (!win.MApi.isLoggedIn()) {
                        win.MApi.redirectToLogin();
                        return;
                    }
                    btn.disabled = true;
                    try {
                        await win.MApi.post('/api/stock/trade-observe/add', {
                            source: OBSERVE_SOURCE[state.strategy] || 'stock_analysis',
                            code: item.code,
                            name: item.name,
                            market: state.filters.scope === 'hk' ? 'HK' : 'CN',
                            signal_date: item.tradeDate || null,
                            snapshot: item.raw || {}
                        });
                        btn.textContent = '已加入';
                        win.MUI.toast('已加入交易观察', 'success');
                    } catch (err) {
                        btn.disabled = false;
                        win.MUI.toast(err.message || '加入观察失败', 'error');
                    }
                });
                return card;
            }
        });
    }

    async function runScreening() {
        var container = doc.getElementById('mScreenList');
        var cfg = STRATEGIES[state.strategy] || STRATEGIES.urt;
        if (state.abortCtrl) {
            try { state.abortCtrl.abort(); } catch (_) {}
        }
        state.abortCtrl = typeof AbortController !== 'undefined' ? new AbortController() : null;

        container.innerHTML =
            '<div class="m-state-box">' +
                '<div class="m-state-title">正在运行 ' + esc(cfg.name) + ' ...</div>' +
                '<div class="m-state-desc">' + (cfg.slow ? '全市场扫描可能耗时较长，可随时取消或切自选范围' : '正在拉取策略结果') + '</div>' +
                '<button type="button" class="m-btn m-btn-ghost" id="mCancelScreenBtn">取消本次筛选</button>' +
            '</div>';

        var cancelBtn = doc.getElementById('mCancelScreenBtn');
        if (cancelBtn) {
            cancelBtn.addEventListener('click', function () {
                if (state.abortCtrl) state.abortCtrl.abort();
                win.MUI.renderEmpty(container, '已取消筛选', '可调整筛选范围后重新运行');
            });
        }

        try {
            var extraCodes = null;
            if (cfg.needWatchlistCodes && state.filters.scope === 'watchlist') {
                var wlRes = await win.MApi.get('/api/watchlist', { skipRedirect: true });
                var wlList = (wlRes && Array.isArray(wlRes.data)) ? wlRes.data : [];
                extraCodes = wlList.map(function (w) { return String(w.stock_code || w.code || '').trim(); }).filter(Boolean);
                if (!extraCodes.length) {
                    state.rawItems = [];
                    state.lastMeta = '自选股为空';
                    renderList();
                    return;
                }
            }
            if (cfg.needWatchlistCodes && (state.filters.scope === 'industry_board' || state.filters.scope === 'concept_board')) {
                if (!state.filters.boardCode) {
                    win.MUI.renderEmpty(container, '请先选择板块', '打开筛选条件，选择行业或概念板块后再运行');
                    return;
                }
                var boardPath = state.filters.scope === 'concept_board' ? 'concept_board' : 'industry_board';
                var stockRes = await win.MApi.get(
                    '/api/market/' + boardPath + '/' + encodeURIComponent(state.filters.boardCode) +
                    '/stocks?page=1&page_size=200&board_code_source=tonghuashun',
                    { skipRedirect: true }
                );
                var stockPayload = stockRes && stockRes.data != null ? stockRes.data : stockRes;
                var stockList = Array.isArray(stockPayload) ? stockPayload
                    : (stockPayload && Array.isArray(stockPayload.stocks) ? stockPayload.stocks
                        : (stockPayload && Array.isArray(stockPayload.items) ? stockPayload.items : win.MParse.pickList(stockRes)));
                extraCodes = stockList.map(function (s) { return String(s.code || s.stock_code || '').trim(); }).filter(Boolean);
                if (!extraCodes.length) {
                    state.rawItems = [];
                    state.lastMeta = '该板块暂无成分股';
                    renderList();
                    return;
                }
            }
            if ((state.filters.scope === 'industry_board' || state.filters.scope === 'concept_board') && !state.filters.boardCode) {
                win.MUI.renderEmpty(container, '请先选择板块', '打开筛选条件，选择行业或概念板块后再运行');
                return;
            }
            var url = cfg.buildUrl(state.filters, extraCodes);
            var res = await win.MApi.get(url, {
                signal: state.abortCtrl ? state.abortCtrl.signal : undefined,
                timeoutMs: cfg.slow ? 120000 : 45000,
                retries: 0,
                skipRedirect: true
            });
            var asof = (res && (res.asof_date || res.search_date || res.trade_date || (res.data && res.data.trade_date))) || '';
            state.lastMeta = asof ? ('基准日 ' + asof) : '';
            state.rawItems = extractItems(res).map(normalizeItem);
            renderList();
        } catch (err) {
            if (err && err.name === 'AbortError') return;
            win.MUI.renderError(container, err.message, runScreening);
        }
    }

    function defaultFilters() {
        return {
            scope: 'all',
            minScore: '',
            tradeDate: '',
            keyword: '',
            boardCode: '',
            boardSegment: '',
            signalType: '',
            buyType: '',
            timeframe: 'daily',
            entryOnly: false,
            includeNonBuy: false,
            includeForming: false,
            limit: 200
        };
    }

    function scopeOptions(strategy) {
        if (strategy === 'gms') {
            return [
                ['all', '全市场 A 股'],
                ['hk', '港股'],
                ['etf', 'ETF'],
                ['watchlist', '我的自选股'],
                ['industry_board', '行业板块'],
                ['concept_board', '概念板块']
            ];
        }
        if (strategy === 'urt') {
            return [
                ['all', '全市场 A 股'],
                ['hk', '港股'],
                ['watchlist', '我的自选股'],
                ['industry_board', '行业板块'],
                ['concept_board', '概念板块']
            ];
        }
        if (strategy === 'pvfrs') {
            return [
                ['all', '全市场'],
                ['watchlist', '我的自选股']
            ];
        }
        if (strategy === 'cupb' || strategy === 'sepa' || strategy === 'vsb' ||
            strategy === 'cyb-midline' || strategy === 'parking-apron' || strategy === 'backtrace-ma250' ||
            strategy === 'high-tight-flag' || strategy === 'one-yang-three-lines' || strategy === 'canslim') {
            return [['all', '全市场']];
        }
        return [
            ['all', '全市场'],
            ['watchlist', '我的自选股'],
            ['industry_board', '行业板块'],
            ['concept_board', '概念板块']
        ];
    }

    function signalOptions(strategy) {
        if (strategy === 'gms') return [['', '不限买点'], ['buy_only', '仅左右侧买点'], ['left', '仅左侧'], ['right', '仅右侧']];
        if (strategy === 'csb') return [['', '不限信号'], ['CSB_PROBE', '试探'], ['CSB_BREAKOUT', '突破']];
        if (strategy === 'smc') return [['', '不限信号'], ['SMC_SETUP', '结构准备'], ['SMC_RETEST_CONFIRM', '回踩确认'], ['SMC_IDM_REVERSAL', '诱多反转'], ['SMC_BOS_PULLBACK', '突破回踩']];
        if (strategy === 'rpe') return [['', '不限信号'], ['catch_up', '补涨'], ['lead', '领涨']];
        if (strategy === 'cupb') return [['', '全部形态'], ['forming', '形成中'], ['confirmed', '已确认']];
        if (strategy === 'sepa') return [['', '默认就位'], ['ready', '就位'], ['quiet', '收缩'], ['breakout', '突破'], ['forming', '形成中'], ['extended', '远离枢轴']];
        return [];
    }

    async function fillBoardSelect(selectEl, scope, selected) {
        if (!selectEl) return;
        selectEl.innerHTML = '<option value="">加载板块…</option>';
        try {
            var url = scope === 'concept_board'
                ? '/api/market/concept_board/list?board_code_source=tonghuashun'
                : '/api/market/industry_board/catalog?board_code_source=tonghuashun';
            var res = await win.MApi.get(url, { skipRedirect: true });
            var list = win.MParse.pickList(res);
            selectEl.innerHTML = '<option value="">请选择板块</option>' + list.map(function (b) {
                var code = b.board_code || b.code || '';
                var name = b.board_name || b.name || code;
                return '<option value="' + esc(code) + '"' + (code === selected ? ' selected' : '') + '>' + esc(name) + '</option>';
            }).join('');
        } catch (err) {
            selectEl.innerHTML = '<option value="">板块列表加载失败</option>';
        }
    }

    function openFilterDrawer() {
        var f = state.filters;
        var strategy = state.strategy;
        var scopes = scopeOptions(strategy);
        var signals = signalOptions(strategy);
        var showBoardScope = scopes.some(function (s) { return s[0] === 'industry_board'; });
        var drawer = win.MDrawer.open({
            title: '筛选条件（' + STRATEGIES[strategy].name + '）',
            content:
                '<div class="m-field">' +
                    '<label class="m-label">选股范围</label>' +
                    '<select class="m-select" id="mFScope">' +
                        scopes.map(function (s) {
                            return '<option value="' + s[0] + '"' + (f.scope === s[0] ? ' selected' : '') + '>' + s[1] + '</option>';
                        }).join('') +
                    '</select>' +
                '</div>' +
                (showBoardScope ? '<div class="m-field" id="mFBoardWrap"' + ((f.scope === 'industry_board' || f.scope === 'concept_board') ? '' : ' hidden') + '>' +
                    '<label class="m-label">板块</label><select class="m-select" id="mFBoard"></select></div>' : '') +
                (strategy === 'gms' ? '<div class="m-field"><label class="m-label">周期</label><select class="m-select" id="mFTimeframe"><option value="daily"' + (f.timeframe !== 'weekly' ? ' selected' : '') + '>日线</option><option value="weekly"' + (f.timeframe === 'weekly' ? ' selected' : '') + '>周线</option></select></div>' : '') +
                (signals.length ? '<div class="m-field"><label class="m-label">信号类型</label><select class="m-select" id="mFSignal">' +
                    signals.map(function (s) {
                        var current = strategy === 'gms' ? f.buyType : f.signalType;
                        return '<option value="' + s[0] + '"' + (current === s[0] ? ' selected' : '') + '>' + s[1] + '</option>';
                    }).join('') + '</select></div>' : '') +
                ((strategy === 'csb' || strategy === 'sbbr' || strategy === 'rpe' || strategy === 'smc')
                    ? '<div class="m-field"><label class="m-label">仅入场信号</label><select class="m-select" id="mFEntry"><option value="1"' + (f.entryOnly ? ' selected' : '') + '>是</option><option value="0"' + (!f.entryOnly ? ' selected' : '') + '>否</option></select></div>'
                    : '') +
                (strategy === 'urt' ? '<div class="m-field"><label class="m-label">包含非买点高分行</label><select class="m-select" id="mFNonBuy"><option value="0"' + (!f.includeNonBuy ? ' selected' : '') + '>否</option><option value="1"' + (f.includeNonBuy ? ' selected' : '') + '>是</option></select></div>' : '') +
                (strategy === 'sepa' ? '<div class="m-field"><label class="m-label">包含形成中</label><select class="m-select" id="mFForming"><option value="0"' + (!f.includeForming ? ' selected' : '') + '>否</option><option value="1"' + (f.includeForming ? ' selected' : '') + '>是</option></select></div>' : '') +
                (strategy !== 'sepa' && strategy !== 'vsb' && strategy !== 'pvfrs'
                    ? '<div class="m-field"><label class="m-label">A股板型</label><select class="m-select" id="mFSegment"><option value="">不限</option><option value="MAIN"' + (f.boardSegment === 'MAIN' ? ' selected' : '') + '>主板</option><option value="CYB"' + (f.boardSegment === 'CYB' ? ' selected' : '') + '>创业板</option><option value="KCB"' + (f.boardSegment === 'KCB' ? ' selected' : '') + '>科创板</option><option value="BJ"' + (f.boardSegment === 'BJ' ? ' selected' : '') + '>北交所</option></select></div>'
                    : '') +
                '<div class="m-field">' +
                    '<label class="m-label">最低评分（可选）</label>' +
                    '<input type="number" inputmode="decimal" class="m-input" id="mFMinScore" value="' + esc(f.minScore) + '" placeholder="例如 70">' +
                '</div>' +
                '<div class="m-field">' +
                    '<label class="m-label">指定交易日（可选）</label>' +
                    '<input type="date" class="m-input" id="mFDate" value="' + esc(f.tradeDate) + '">' +
                '</div>' +
                '<div class="m-field">' +
                    '<label class="m-label">代码 / 名称过滤</label>' +
                    '<input type="search" class="m-input" id="mFKeyword" value="' + esc(f.keyword) + '" placeholder="输入关键词在结果中筛选">' +
                '</div>',
            footerHtml:
                '<button type="button" class="m-btn m-btn-ghost" style="flex:1" data-act="reset">重置</button>' +
                '<button type="button" class="m-btn m-btn-gold" style="flex:1" data-act="apply">应用并筛选</button>'
        });

        var scopeEl = drawer.bodyEl.querySelector('#mFScope');
        var boardWrap = drawer.bodyEl.querySelector('#mFBoardWrap');
        var boardEl = drawer.bodyEl.querySelector('#mFBoard');
        function syncBoard() {
            if (!boardWrap || !scopeEl) return;
            var need = scopeEl.value === 'industry_board' || scopeEl.value === 'concept_board';
            boardWrap.hidden = !need;
            if (need) fillBoardSelect(boardEl, scopeEl.value, f.boardCode);
        }
        if (scopeEl) scopeEl.addEventListener('change', syncBoard);
        syncBoard();

        drawer.footerEl.querySelector('[data-act="reset"]').addEventListener('click', function () {
            state.filters = defaultFilters();
            state.filters.entryOnly = defaultEntryOnly(state.strategy);
            drawer.close();
            runScreening();
        });
        drawer.footerEl.querySelector('[data-act="apply"]').addEventListener('click', function () {
            state.filters.scope = scopeEl ? scopeEl.value : 'all';
            state.filters.boardCode = boardEl && !boardWrap.hidden ? boardEl.value : '';
            state.filters.minScore = drawer.bodyEl.querySelector('#mFMinScore').value.trim();
            state.filters.tradeDate = drawer.bodyEl.querySelector('#mFDate').value.trim();
            state.filters.keyword = drawer.bodyEl.querySelector('#mFKeyword').value.trim();
            var tf = drawer.bodyEl.querySelector('#mFTimeframe');
            state.filters.timeframe = tf ? tf.value : 'daily';
            var sig = drawer.bodyEl.querySelector('#mFSignal');
            if (strategy === 'gms') state.filters.buyType = sig ? sig.value : '';
            else state.filters.signalType = sig ? sig.value : '';
            var entry = drawer.bodyEl.querySelector('#mFEntry');
            if (entry) state.filters.entryOnly = entry.value === '1';
            var nonBuy = drawer.bodyEl.querySelector('#mFNonBuy');
            if (nonBuy) state.filters.includeNonBuy = nonBuy.value === '1';
            var forming = drawer.bodyEl.querySelector('#mFForming');
            if (forming) state.filters.includeForming = forming.value === '1';
            var seg = drawer.bodyEl.querySelector('#mFSegment');
            state.filters.boardSegment = seg ? seg.value : '';
            if ((state.filters.scope === 'industry_board' || state.filters.scope === 'concept_board') && !state.filters.boardCode) {
                win.MUI.toast('请选择板块', 'warn');
                return;
            }
            drawer.close();
            runScreening();
        });
    }

    function openSortDrawer() {
        var drawer = win.MDrawer.open({
            title: '结果排序',
            content: '<div style="display:flex;flex-direction:column;gap:8px;">' +
                SORT_OPTIONS.map(function (o) {
                    return '<button type="button" class="m-btn ' + (state.sortKey === o.key ? 'm-btn-gold' : 'm-btn-ghost') + ' m-btn-block" data-skey="' + o.key + '">' + o.label + '</button>';
                }).join('') + '</div>'
        });
        drawer.bodyEl.querySelectorAll('[data-skey]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                state.sortKey = btn.dataset.skey;
                var label = (SORT_OPTIONS.find(function (x) { return x.key === state.sortKey; }) || {}).label || '综合分';
                doc.getElementById('mScreenSortBtn').textContent = '⇅ ' + label.split('（')[0] + ' ▾';
                drawer.close();
                renderList();
            });
        });
    }

    function defaultEntryOnly(strategy) {
        return strategy === 'csb' || strategy === 'sbbr' || strategy === 'smc';
    }

    function selectStrategy(key) {
        if (!STRATEGIES[key]) key = 'urt';
        state.strategy = key;
        state.filters.entryOnly = defaultEntryOnly(key);
        state.filters.signalType = '';
        state.filters.buyType = '';
        if (key !== 'gms') state.filters.timeframe = 'daily';
        var allowed = scopeOptions(key).map(function (s) { return s[0]; });
        if (allowed.indexOf(state.filters.scope) === -1) {
            state.filters.scope = 'all';
            state.filters.boardCode = '';
        }
        var activeBtn = null;
        doc.querySelectorAll('#mScreenTabs [data-strategy]').forEach(function (b) {
            var isAct = b.dataset.strategy === key;
            b.classList.toggle('active', isAct);
            if (isAct) activeBtn = b;
        });
        if (activeBtn && typeof activeBtn.scrollIntoView === 'function') {
            try { activeBtn.scrollIntoView({ inline: 'center', behavior: 'smooth', block: 'nearest' }); } catch (_) {}
        }
        runScreening();
    }

    doc.addEventListener('DOMContentLoaded', function () {
        win.MShell.mountPrimary({ activeTab: 'screening', title: '选股' });

        doc.querySelectorAll('#mScreenTabs [data-strategy]').forEach(function (btn) {
            btn.addEventListener('click', function () { selectStrategy(btn.dataset.strategy); });
        });
        doc.getElementById('mScreenFilterBtn').addEventListener('click', openFilterDrawer);
        doc.getElementById('mScreenSortBtn').addEventListener('click', openSortDrawer);
        doc.getElementById('mScreenRunBtn').addEventListener('click', runScreening);

        var hash = (win.location.hash || '').toLowerCase();
        var params = new URLSearchParams(win.location.search || '');
        var initKey = params.get('strategy') || params.get('tab') || (hash.indexOf('vsb') !== -1 ? 'vsb' : 'urt');
        selectStrategy(initKey);
    });
})(window, document);
