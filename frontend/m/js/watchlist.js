/**
 * 移动端自选股页控制器（m/js/watchlist.js）
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };
    var state = {
        userId: null,
        groups: ['全部'],
        currentGroup: '全部',
        stocks: [],
        sortKey: 'default',
        sortDir: 'desc',
        pctMode: 'pct', // 'pct' | 'change'
        batchCtrl: null
    };

    async function ensureUserId() {
        var u = win.MApi.getUserInfo();
        if (u && u.id) {
            state.userId = u.id;
            return u.id;
        }
        var status = await win.MApi.get('/api/auth/status');
        if (status && status.user && status.user.id) {
            win.localStorage.setItem('userInfo', JSON.stringify(status.user));
            state.userId = status.user.id;
            return status.user.id;
        }
        return null;
    }

    function normalizeStock(item) {
        var price = item.current_price != null ? item.current_price : (item.current != null ? item.current : item.price);
        var pct = item.change_percent != null ? item.change_percent : item.pct_chg;
        var change = item.change_amount != null ? item.change_amount : item.change;
        if ((change == null || !isFinite(Number(change))) && price != null && pct != null && isFinite(Number(price)) && isFinite(Number(pct))) {
            var p = Number(price);
            var r = Number(pct);
            if (1 + r / 100 !== 0) change = p - p / (1 + r / 100);
        }
        return {
            code: item.code || item.stock_code || '',
            name: item.name || item.stock_name || item.code || '',
            group: (function () {
                var g = item.group_name || item.group || '默认分组';
                return (g === 'default') ? '默认分组' : g;
            })(),
            price: price,
            change: change,
            pct: pct,
            volumeRatio: item.volume_ratio,
            turnoverRate: item.turnover_rate != null ? item.turnover_rate : item.rate,
            market: item.market || '',
            rs_rating: null,
            rs_date: null,
            strength_label: null,
            smc_event: null
        };
    }

    function lookupCardContext(map, code) {
        if (!map || code == null) return null;
        if (map[code]) return map[code];
        var raw = String(code).trim();
        if (map[raw]) return map[raw];
        if (/^\d{1,6}$/.test(raw)) {
            var cn = raw.padStart(6, '0');
            if (map[cn]) return map[cn];
            if (raw.length <= 5) {
                var hk = raw.padStart(5, '0');
                if (map[hk]) return map[hk];
            }
        }
        return null;
    }

    function rsHintText(stock) {
        if (stock.rs_rating == null || stock.rs_rating === '') return 'RS --';
        return 'RS ' + stock.rs_rating + (stock.strength_label ? ' ' + stock.strength_label : '');
    }

    function smcHintText(stock) {
        var ev = stock.smc_event;
        if (!ev || !ev.trade_date) return 'SMC --';
        return 'SMC ' + String(ev.trade_date).slice(5) + ' ' + (ev.event_key_label || ev.event_key || '结构事件');
    }

    function smcToneClass(stock) {
        var dir = stock.smc_event && String(stock.smc_event.direction || '').toLowerCase();
        if (dir === 'bullish') return ' is-bull';
        if (dir === 'bearish') return ' is-bear';
        return '';
    }

    function renderGroups() {
        var wrap = doc.getElementById('mWlGroups');
        if (!wrap) return;
        wrap.innerHTML = state.groups.map(function (g) {
            return '<button type="button" class="m-chip' + (state.currentGroup === g ? ' active' : '') + '" data-group="' + esc(g) + '">' + esc(g) + '</button>';
        }).join('');
        wrap.querySelectorAll('[data-group]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                state.currentGroup = btn.dataset.group;
                renderGroups();
                renderStocks();
            });
        });
    }

    function getFilteredAndSorted() {
        var list = state.currentGroup === '全部'
            ? state.stocks.slice()
            : state.stocks.filter(function (s) { return s.group === state.currentGroup; });

        if (state.sortKey !== 'default') {
            var dir = state.sortDir === 'asc' ? 1 : -1;
            list.sort(function (a, b) {
                var va = state.sortKey === 'price' ? Number(a.price) : Number(a.pct);
                var vb = state.sortKey === 'price' ? Number(b.price) : Number(b.pct);
                if (!isFinite(va)) va = -Infinity;
                if (!isFinite(vb)) vb = -Infinity;
                return (va - vb) * dir;
            });
        }
        return list;
    }

    function openRowActionsDrawer(stock) {
        var code = stock.code;
        var name = stock.name;
        var q = 'code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name) + (stock.market ? '&market=' + encodeURIComponent(stock.market) : '');
        var groupsOpts = state.groups.filter(function (g) { return g !== '全部'; });
        if (!groupsOpts.length) groupsOpts = ['默认分组'];

        var drawer = win.MDrawer.open({
            title: name + ' (' + code + ')',
            content:
                '<div class="m-grid-2" style="margin-bottom:14px;">' +
                    '<a class="m-btn m-btn-ghost" href="/m/stock.html?' + q + '">个股行情</a>' +
                    '<a class="m-btn m-btn-ghost" href="/m/stock_history.html?' + q + '">历史行情</a>' +
                    '<a class="m-btn m-btn-ghost" href="/m/stock_urt_trace.html?' + q + '">URT 追溯</a>' +
                    '<a class="m-btn m-btn-ghost" href="/m/stock_smc_trace.html?' + q + '">SMC 追溯</a>' +
                '</div>' +
                '<div class="m-field">' +
                    '<label class="m-label">移动到分组</label>' +
                    '<div style="display:flex;gap:8px;">' +
                        '<select class="m-select" id="mWlMoveGroupSel">' +
                            groupsOpts.map(function (g) {
                                return '<option value="' + esc(g) + '"' + (g === stock.group ? ' selected' : '') + '>' + esc(g) + '</option>';
                            }).join('') +
                        '</select>' +
                        '<button type="button" class="m-btn m-btn-primary" id="mWlMoveBtn" style="flex-shrink:0;">移组</button>' +
                    '</div>' +
                '</div>' +
                '<button type="button" class="m-btn m-btn-danger m-btn-block" id="mWlDelBtn">移出自选</button>'
        });

        drawer.bodyEl.querySelector('#mWlMoveBtn').addEventListener('click', async function () {
            var nextGroup = drawer.bodyEl.querySelector('#mWlMoveGroupSel').value;
            if (!nextGroup || nextGroup === stock.group) {
                drawer.close();
                return;
            }
            try {
                await win.MApi.post('/api/watchlist/delete_by_code', { user_id: state.userId, stock_code: code });
                await win.MApi.post('/api/watchlist', { stock_code: code, stock_name: name, group_name: nextGroup });
                win.MUI.toast('已移至「' + nextGroup + '」', 'success');
                drawer.close();
                await loadWatchlist();
            } catch (err) {
                win.MUI.toast('移组失败：' + err.message, 'error');
            }
        });

        drawer.bodyEl.querySelector('#mWlDelBtn').addEventListener('click', async function () {
            try {
                await win.MApi.post('/api/watchlist/delete_by_code', { user_id: state.userId, stock_code: code });
                win.MUI.toast(name + ' 已移出自选', 'info');
                drawer.close();
                await loadWatchlist();
            } catch (err) {
                win.MUI.toast('删除失败：' + err.message, 'error');
            }
        });
    }

    function openAddStockDrawer() {
        var groupsOpts = state.groups.filter(function (g) { return g !== '全部'; });
        if (!groupsOpts.length) groupsOpts = ['默认分组'];
        var drawer = win.MDrawer.open({
            title: '添加自选股',
            content:
                '<div class="m-field">' +
                    '<label class="m-label">选择分组</label>' +
                    '<select class="m-select" id="mWlAddGroup">' +
                        groupsOpts.map(function (g) {
                            return '<option value="' + esc(g) + '"' + (g === state.currentGroup ? ' selected' : '') + '>' + esc(g) + '</option>';
                        }).join('') +
                    '</select>' +
                '</div>' +
                '<div class="m-field">' +
                    '<label class="m-label">搜索股票代码或名称</label>' +
                    '<input type="search" class="m-input" id="mWlAddInput" placeholder="如 600519 或 贵州茅台" autocomplete="off">' +
                '</div>' +
                '<div id="mWlAddResults"></div>'
        });

        var inp = drawer.bodyEl.querySelector('#mWlAddInput');
        var resBox = drawer.bodyEl.querySelector('#mWlAddResults');
        var groupSel = drawer.bodyEl.querySelector('#mWlAddGroup');
        var timer = null;

        inp.addEventListener('input', function () {
            var kw = inp.value.trim();
            if (timer) win.clearTimeout(timer);
            if (!kw) {
                resBox.innerHTML = '';
                return;
            }
            timer = win.setTimeout(async function () {
                resBox.innerHTML = '<div style="padding:12px;text-align:center;color:var(--m-text-muted);font-size:12px;">搜索中...</div>';
                try {
                    var data = await win.MApi.get('/api/stock/list?query=' + encodeURIComponent(kw) + '&limit=15', { skipRedirect: true });
                    var list = (data && Array.isArray(data.data)) ? data.data : [];
                    if (!list.length) {
                        resBox.innerHTML = '<div style="padding:12px;text-align:center;color:var(--m-text-muted);font-size:12px;">未找到匹配股票</div>';
                        return;
                    }
                    resBox.innerHTML = list.map(function (s) {
                        return '<div class="m-search-row">' +
                            '<div><div style="font-weight:600">' + esc(s.name || s.code) + '</div><div class="m-num" style="font-size:11px;color:var(--m-text-muted)">' + esc(s.code) + '</div></div>' +
                            '<button type="button" class="m-chip active m-pick-add" data-code="' + esc(s.code) + '" data-name="' + esc(s.name || s.code) + '">+ 加入</button>' +
                        '</div>';
                    }).join('');
                    resBox.querySelectorAll('.m-pick-add').forEach(function (btn) {
                        btn.addEventListener('click', async function () {
                            btn.disabled = true;
                            try {
                                await win.MApi.post('/api/watchlist', {
                                    stock_code: btn.dataset.code,
                                    stock_name: btn.dataset.name,
                                    group_name: groupSel.value || '默认分组'
                                });
                                win.MUI.toast('已加入自选', 'success');
                                drawer.close();
                                await loadWatchlist();
                            } catch (err) {
                                win.MUI.toast('加入失败：' + err.message, 'error');
                                btn.disabled = false;
                            }
                        });
                    });
                } catch (err) {
                    resBox.innerHTML = '<div style="padding:12px;text-align:center;color:var(--m-up);font-size:12px;">' + esc(err.message) + '</div>';
                }
            }, 220);
        });
        win.setTimeout(function () { inp.focus(); }, 100);
    }

    function renderStocks() {
        var container = doc.getElementById('mWlListContainer');
        if (!container) return;
        if (state.batchCtrl) {
            state.batchCtrl.destroy();
            state.batchCtrl = null;
        }
        var list = getFilteredAndSorted();
        state.batchCtrl = win.MUI.createBatchList({
            container: container,
            items: list,
            batchSize: 40,
            emptyTitle: '当前分组暂无自选股',
            emptyDesc: '点击右上角「+ 加自选」快速添加关注标的',
            renderItem: function (s) {
                var row = doc.createElement('div');
                row.className = 'm-quote-row';
                var href = '/m/stock.html?code=' + encodeURIComponent(s.code) + '&name=' + encodeURIComponent(s.name) + (s.market ? '&market=' + encodeURIComponent(s.market) : '');
                var badgeVal = state.pctMode === 'pct' ? win.MFormat.pct(s.pct) : win.MFormat.signed(s.change);
                var subMetric = s.volumeRatio != null ? ('量比 ' + win.MFormat.price(s.volumeRatio)) : (s.turnoverRate != null ? ('换 ' + win.MFormat.price(s.turnoverRate) + '%') : s.group);
                row.innerHTML =
                    '<a href="' + href + '" style="min-width:0;display:block;">' +
                        '<div class="m-quote-name">' + esc(s.name) + '</div>' +
                        '<div class="m-quote-code m-num"><span>' + esc(s.code) + '</span><span class="m-badge m-pill-flat">' + esc(s.group) + '</span></div>' +
                        '<div class="m-quote-sub m-wl-context" title="' + esc(rsHintText(s)) + '">' + esc(rsHintText(s)) + '</div>' +
                        '<div class="m-quote-sub m-wl-context' + smcToneClass(s) + '" title="' + esc(smcHintText(s)) + '">' + esc(smcHintText(s)) + '</div>' +
                    '</a>' +
                    '<a href="' + href + '" class="m-quote-mid" style="display:block;">' +
                        '<div class="m-quote-price m-num">' + win.MFormat.price(s.price) + '</div>' +
                        '<div class="m-quote-sub m-num">' + esc(subMetric) + '</div>' +
                    '</a>' +
                    '<div style="display:flex;align-items:center;justify-content:flex-end;gap:4px;">' +
                        '<button type="button" class="m-pct-box m-num ' + win.MFormat.trendBgClass(s.pct) + ' m-wl-pct-toggle" style="min-width:68px;">' + badgeVal + '</button>' +
                        '<button type="button" class="m-wl-more-btn" aria-label="更多操作" style="min-width:24px;min-height:44px;color:var(--m-text-muted);font-size:16px;">⋮</button>' +
                    '</div>';

                row.querySelector('.m-wl-pct-toggle').addEventListener('click', function (e) {
                    e.stopPropagation();
                    state.pctMode = state.pctMode === 'pct' ? 'change' : 'pct';
                    var head = doc.getElementById('mWlPctColHead');
                    if (head) head.textContent = (state.pctMode === 'pct' ? '涨跌幅' : '涨跌额') + ' ▾';
                    renderStocks();
                });
                row.querySelector('.m-wl-more-btn').addEventListener('click', function (e) {
                    e.stopPropagation();
                    openRowActionsDrawer(s);
                });
                return row;
            }
        });
    }

    async function enrichCardContext() {
        if (!state.stocks.length) return;
        try {
            var res = await win.MApi.get('/api/watchlist/card-context', { skipRedirect: true });
            var map = (res && res.success && res.data) ? res.data : {};
            state.stocks.forEach(function (s) {
                var ctx = lookupCardContext(map, s.code);
                s.rs_rating = ctx && ctx.rs_rating != null ? ctx.rs_rating : null;
                s.rs_date = ctx && ctx.rs_date ? ctx.rs_date : null;
                s.strength_label = ctx && ctx.strength_label ? ctx.strength_label : null;
                s.smc_event = ctx && ctx.smc_event ? ctx.smc_event : null;
            });
        } catch (err) {
            // 旁证失败不阻断自选列表
        }
    }

    async function loadWatchlist() {
        var container = doc.getElementById('mWlListContainer');
        win.MUI.renderSkeleton(container, 6, 'cards');
        try {
            var uid = await ensureUserId();
            if (!uid) {
                win.MApi.redirectToLogin();
                return;
            }
            var [wlRes, grpRes] = await Promise.all([
                win.MApi.get('/api/watchlist?user_id=' + encodeURIComponent(uid)),
                win.MApi.get('/api/watchlist/groups?user_id=' + encodeURIComponent(uid), { skipRedirect: true }).catch(function () { return null; })
            ]);
            var rawList = win.MParse.pickList(wlRes);
            state.stocks = rawList.map(normalizeStock);
            await enrichCardContext();

            var gSet = new Set(['全部']);
            win.MParse.pickList(grpRes).forEach(function (g) {
                var name = typeof g === 'string' ? g : (g.group_name || g.name);
                if (name === 'default') name = '默认分组';
                if (name) gSet.add(name);
            });
            state.stocks.forEach(function (s) { if (s.group) gSet.add(s.group); });
            state.groups = Array.from(gSet);
            if (state.groups.indexOf(state.currentGroup) === -1) state.currentGroup = '全部';

            renderGroups();
            renderStocks();
        } catch (err) {
            win.MUI.renderError(container, err.message, loadWatchlist);
        }
    }

    doc.addEventListener('DOMContentLoaded', function () {
        win.MShell.mountPrimary({ activeTab: 'watchlist', title: '自选' });

        doc.getElementById('mWlAddBtn').addEventListener('click', openAddStockDrawer);

        doc.querySelectorAll('#mWlSortHead [data-sort]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                var key = btn.dataset.sort;
                if (state.sortKey === key) {
                    state.sortDir = state.sortDir === 'desc' ? 'asc' : 'desc';
                } else {
                    state.sortKey = key;
                    state.sortDir = 'desc';
                }
                renderStocks();
            });
        });

        loadWatchlist();
    });
})(window, document);
