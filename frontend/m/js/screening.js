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
                var q = new URLSearchParams({
                    scope: f.scope === 'watchlist' ? 'watchlist' : 'cn',
                    prefer_cache: 'true',
                    force_realtime: 'false'
                });
                if (f.minScore !== '' && isFinite(Number(f.minScore))) q.set('min_score', f.minScore);
                if (f.tradeDate) q.set('date', f.tradeDate);
                return '/api/screening/urt-strategy?' + q.toString();
            }
        },
        csb: {
            name: 'CSB 通道突破',
            tracePage: 'stock_csb_trace.html',
            buildUrl: function (f) {
                var q = new URLSearchParams({
                    scope: f.scope === 'watchlist' ? 'watchlist' : 'market',
                    entry_only: 'true',
                    trace_only: 'true',
                    max_results: String(f.limit || 200)
                });
                if (f.tradeDate) q.set('date', f.tradeDate);
                return '/api/screening/csb-strategy?' + q.toString();
            }
        },
        smc: {
            name: 'SMC 结构事件',
            tracePage: 'stock_smc_trace.html',
            needWatchlistCodes: true,
            buildUrl: function (f, extraCodes) {
                var scope = f.scope === 'watchlist' ? 'watchlist' : 'market';
                var q = new URLSearchParams({
                    scope: scope,
                    entry_only: 'false',
                    strict_quality: 'false',
                    trace_only: 'true'
                });
                if (f.tradeDate) q.set('trade_date', f.tradeDate);
                if (scope === 'watchlist' && extraCodes && extraCodes.length) {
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
                var q = new URLSearchParams({
                    scope: f.scope === 'watchlist' ? 'watchlist' : 'cn',
                    trace_only: 'true'
                });
                if (f.minScore !== '' && isFinite(Number(f.minScore))) q.set('min_score', f.minScore);
                if (f.tradeDate) q.set('date', f.tradeDate);
                return '/api/screening/gms-strategy?' + q.toString();
            }
        },
        sbbr: {
            name: 'SBBR 做小做底',
            tracePage: 'stock_sbbr_trace.html',
            buildUrl: function (f) {
                var q = new URLSearchParams({
                    scope: f.scope === 'watchlist' ? 'watchlist' : 'market',
                    entry_only: 'true',
                    require_bottom: 'true',
                    require_size: 'true',
                    trace_only: 'true',
                    max_results: String(f.limit || 200)
                });
                if (f.tradeDate) q.set('date', f.tradeDate);
                return '/api/screening/sbbr-strategy?' + q.toString();
            }
        },
        rpe: {
            name: 'RPE 策略',
            tracePage: 'stock_rpe_trace.html',
            buildUrl: function (f) {
                var q = new URLSearchParams({
                    scope: f.scope === 'watchlist' ? 'watchlist' : 'cn',
                    entry_only: 'false',
                    adjust: 'none',
                    trace_only: 'true',
                    max_results: String(f.limit || 200)
                });
                if (f.tradeDate) q.set('date', f.tradeDate);
                return '/api/screening/rpe-strategy?' + q.toString();
            }
        },
        cupb: {
            name: 'CUPB 杯柄形态',
            tracePage: 'stock_cupb_trace.html',
            buildUrl: function (f) {
                var q = new URLSearchParams({ page: '1', page_size: String(f.limit || 100) });
                if (f.tradeDate) q.set('trade_date', f.tradeDate);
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
            tracePage: 'stock_urt_trace.html',
            buildUrl: function (f) {
                return '/api/screening/pvfrs-strategy?scope=' + encodeURIComponent(f.scope === 'watchlist' ? 'watchlist' : 'all');
            }
        }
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
            limit: 200
        },
        sortKey: 'score',
        rawItems: [],
        lastMeta: '',
        abortCtrl: null,
        batchCtrl: null
    };

    function extractItems(res) {
        if (!res) return [];
        if (Array.isArray(res)) return res;
        if (Array.isArray(res.data)) return res.data;
        if (res.data && Array.isArray(res.data.items)) return res.data.items;
        if (res.data && Array.isArray(res.data.results)) return res.data.results;
        if (Array.isArray(res.items)) return res.items;
        if (Array.isArray(res.results)) return res.results;
        if (Array.isArray(res.signals)) return res.signals;
        return [];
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
        list.sort(function (a, b) {
            if (state.sortKey === 'score') return (Number(b.score) || -999) - (Number(a.score) || -999);
            if (state.sortKey === 'pct_desc') return (Number(b.pct) || -999) - (Number(a.pct) || -999);
            if (state.sortKey === 'pct_asc') return (Number(a.pct) || 999) - (Number(b.pct) || 999);
            if (state.sortKey === 'price_desc') return (Number(b.price) || -999) - (Number(a.price) || -999);
            return 0;
        });
        return list;
    }

    function openDetailDrawer(item) {
        var cfg = STRATEGIES[state.strategy] || STRATEGIES.urt;
        var qs = 'code=' + encodeURIComponent(item.code) + '&name=' + encodeURIComponent(item.name);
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
                var qs = 'code=' + encodeURIComponent(item.code) + '&name=' + encodeURIComponent(item.name);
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
                    '</div>';
                card.querySelector('.m-detail-btn').addEventListener('click', function () {
                    openDetailDrawer(item);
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

    function openFilterDrawer() {
        var f = state.filters;
        var drawer = win.MDrawer.open({
            title: '筛选条件（' + STRATEGIES[state.strategy].name + '）',
            content:
                '<div class="m-field">' +
                    '<label class="m-label">选股范围</label>' +
                    '<select class="m-select" id="mFScope">' +
                        '<option value="all"' + (f.scope === 'all' ? ' selected' : '') + '>全市场 A 股（预计算秒出）</option>' +
                        '<option value="watchlist"' + (f.scope === 'watchlist' ? ' selected' : '') + '>我的自选股</option>' +
                    '</select>' +
                '</div>' +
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

        drawer.footerEl.querySelector('[data-act="reset"]').addEventListener('click', function () {
            state.filters = { scope: 'all', minScore: '', tradeDate: '', keyword: '', limit: 200 };
            drawer.close();
            runScreening();
        });
        drawer.footerEl.querySelector('[data-act="apply"]').addEventListener('click', function () {
            state.filters.scope = drawer.bodyEl.querySelector('#mFScope').value;
            state.filters.minScore = drawer.bodyEl.querySelector('#mFMinScore').value.trim();
            state.filters.tradeDate = drawer.bodyEl.querySelector('#mFDate').value.trim();
            state.filters.keyword = drawer.bodyEl.querySelector('#mFKeyword').value.trim();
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

    function selectStrategy(key) {
        if (!STRATEGIES[key]) key = 'urt';
        state.strategy = key;
        doc.querySelectorAll('#mScreenTabs [data-strategy]').forEach(function (b) {
            b.classList.toggle('active', b.dataset.strategy === key);
        });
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
