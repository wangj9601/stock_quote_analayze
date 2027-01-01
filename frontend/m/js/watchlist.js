/**
 * 移动端自选股页控制器（m/js/watchlist.js）
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };
    var state = {
        userId: null,
        groups: ['全部'],
        groupRecords: [],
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

    function rsToneClass(stock) {
        var rating = stock && stock.rs_rating;
        if (rating != null && rating !== '' && !isNaN(Number(rating))) {
            var r = Number(rating);
            if (r >= 90) return ' is-rs-very-strong';
            if (r >= 70) return ' is-rs-strong';
            if (r >= 50) return ' is-rs-neutral';
            if (r >= 30) return ' is-rs-weak';
            return ' is-rs-very-weak';
        }
        var label = String((stock && stock.strength_label) || '');
        if (label.indexOf('很强') !== -1) return ' is-rs-very-strong';
        if (label.indexOf('偏强') !== -1) return ' is-rs-strong';
        if (label.indexOf('中性') !== -1) return ' is-rs-neutral';
        if (label.indexOf('偏弱') !== -1) return ' is-rs-weak';
        if (label.indexOf('很弱') !== -1) return ' is-rs-very-weak';
        return '';
    }

    function smcToneClass(stock) {
        var ev = stock && stock.smc_event;
        if (!ev) return '';
        var dir = String(ev.direction || '').toLowerCase();
        if (dir === 'bullish' || dir === 'bull' || dir === 'up') return ' is-bull';
        if (dir === 'bearish' || dir === 'bear' || dir === 'down') return ' is-bear';
        var label = String(ev.event_key_label || ev.event_key || '');
        if (label.indexOf('看涨') !== -1) return ' is-bull';
        if (label.indexOf('看跌') !== -1) return ' is-bear';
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

        var moveBtn = drawer.bodyEl.querySelector('#mWlMoveBtn');
        var delBtn = drawer.bodyEl.querySelector('#mWlDelBtn');

        moveBtn.addEventListener('click', async function () {
            var nextGroup = drawer.bodyEl.querySelector('#mWlMoveGroupSel').value;
            if (!nextGroup || nextGroup === stock.group) {
                drawer.close();
                return;
            }
            moveBtn.disabled = true;
            delBtn.disabled = true;
            var deleted = false;
            try {
                await win.MApi.post('/api/watchlist/delete_by_code', { user_id: state.userId, stock_code: code });
                deleted = true;
                await win.MApi.post('/api/watchlist', { stock_code: code, stock_name: name, group_name: nextGroup });
                win.MUI.toast('已移至「' + nextGroup + '」', 'success');
                drawer.close();
                await loadWatchlist();
            } catch (err) {
                if (deleted) {
                    try {
                        await win.MApi.post('/api/watchlist', { stock_code: code, stock_name: name, group_name: stock.group });
                        win.MUI.toast('移组失败，已尝试恢复原分组：' + err.message, 'error');
                    } catch (_) {
                        win.MUI.toast('移组失败且恢复异常，请重新添加：' + err.message, 'error');
                    }
                } else {
                    win.MUI.toast('移组失败：' + err.message, 'error');
                }
            } finally {
                moveBtn.disabled = false;
                delBtn.disabled = false;
            }
        });

        delBtn.addEventListener('click', async function () {
            moveBtn.disabled = true;
            delBtn.disabled = true;
            try {
                await win.MApi.post('/api/watchlist/delete_by_code', { user_id: state.userId, stock_code: code });
                win.MUI.toast(name + ' 已移出自选', 'info');
                drawer.close();
                await loadWatchlist();
            } catch (err) {
                win.MUI.toast('删除失败：' + err.message, 'error');
            } finally {
                moveBtn.disabled = false;
                delBtn.disabled = false;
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
                row.className = 'm-quote-row m-quote-row-wl';
                var href = '/m/stock.html?code=' + encodeURIComponent(s.code) + '&name=' + encodeURIComponent(s.name) + (s.market ? '&market=' + encodeURIComponent(s.market) : '');
                var badgeVal = state.pctMode === 'pct' ? win.MFormat.pct(s.pct) : win.MFormat.signed(s.change);
                var subMetric = s.volumeRatio != null ? ('量比 ' + win.MFormat.price(s.volumeRatio)) : (s.turnoverRate != null ? ('换 ' + win.MFormat.price(s.turnoverRate) + '%') : s.group);
                row.innerHTML =
                    '<a href="' + href + '" style="min-width:0;display:block;">' +
                        '<div class="m-quote-name">' + esc(s.name) + '</div>' +
                        '<div class="m-quote-code m-num"><span>' + esc(s.code) + '</span><span class="m-badge m-pill-flat">' + esc(s.group) + '</span></div>' +
                        '<div class="m-quote-sub m-wl-context' + rsToneClass(s) + '" title="' + esc(rsHintText(s)) + '">' + esc(rsHintText(s)) + '</div>' +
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
            state.groupRecords = [];
            win.MParse.pickList(grpRes).forEach(function (g) {
                var name = typeof g === 'string' ? g : (g.group_name || g.name);
                if (typeof g === 'object' && g) {
                    state.groupRecords.push({ id: g.id, name: name === 'default' ? '默认分组' : name, rawName: name });
                }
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

    function groupRawName(displayName) {
        return displayName === '默认分组' ? 'default' : displayName;
    }

    function findGroupRecord(displayName) {
        var raw = groupRawName(displayName);
        return state.groupRecords.filter(function (g) { return g.rawName === raw || g.name === displayName; })[0] || null;
    }

    async function downloadWatchlistExport() {
        try {
            var resp = await win.MApi.fetch('/api/watchlist/export?format=csv');
            if (!resp.ok) throw new Error('导出失败 (' + resp.status + ')');
            var blob = await resp.blob();
            var blobUrl = URL.createObjectURL(blob);
            var a = doc.createElement('a');
            a.href = blobUrl;
            a.download = 'watchlist.csv';
            a.click();
            win.setTimeout(function () { URL.revokeObjectURL(blobUrl); }, 1500);
        } catch (err) {
            win.MUI.toast(err.message || '导出失败', 'error');
        }
    }

    function openManageGroupsDrawer() {
        var rows = state.groupRecords.filter(function (g) { return g.rawName !== 'default'; });
        var drawer = win.MDrawer.open({
            title: '管理分组',
            content:
                '<div class="m-field"><label class="m-label">新建分组</label>' +
                    '<div style="display:flex;gap:8px;"><input class="m-input" id="mWlNewGroupName" placeholder="分组名称" style="flex:1;min-width:0;">' +
                    '<button type="button" class="m-btn m-btn-gold" id="mWlCreateGroupBtn" style="flex-shrink:0;min-width:72px;white-space:nowrap;">新建</button></div></div>' +
                '<div id="mWlGroupManageList">' +
                    (rows.length ? rows.map(function (g) {
                        return '<div class="m-kv-item" style="gap:8px;">' +
                            '<span class="m-kv-key">' + esc(g.name) + '</span>' +
                            '<span style="display:flex;gap:6px;">' +
                                '<button type="button" class="m-chip" data-rename="' + esc(g.id) + '">重命名</button>' +
                                '<button type="button" class="m-chip" data-delg="' + esc(g.id) + '">删除</button>' +
                            '</span></div>';
                    }).join('') : '<div class="m-state-desc">暂无自定义分组</div>') +
                '</div>' +
                '<div style="display:flex;gap:8px;margin-top:12px;">' +
                    '<button type="button" class="m-btn m-btn-ghost" style="flex:1" id="mWlExportBtn">导出自选</button>' +
                    '<label class="m-btn m-btn-ghost" style="flex:1;position:relative;overflow:hidden;">导入自选' +
                        '<input type="file" id="mWlImportFile" accept=".csv,.txt,.xls,.xlsx" style="position:absolute;inset:0;opacity:0;">' +
                    '</label>' +
                '</div>'
        });
        var createBtn = drawer.bodyEl.querySelector('#mWlCreateGroupBtn');
        createBtn.addEventListener('click', async function () {
            var name = drawer.bodyEl.querySelector('#mWlNewGroupName').value.trim();
            if (!name) return;
            createBtn.disabled = true;
            try {
                await win.MApi.post('/api/watchlist/groups', { user_id: state.userId, group_name: name });
                win.MUI.toast('分组已创建', 'success');
                drawer.close();
                await loadWatchlist();
            } catch (err) {
                createBtn.disabled = false;
                win.MUI.toast(err.message || '创建失败', 'error');
            }
        });
        drawer.bodyEl.querySelectorAll('[data-rename]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                var id = btn.getAttribute('data-rename');
                var rec = state.groupRecords.filter(function (g) { return String(g.id) === String(id); })[0];
                var rDrawer = win.MDrawer.open({
                    title: '重命名分组',
                    content: '<div class="m-field"><label class="m-label">新分组名称</label><input class="m-input" id="mWlRenameInput" value="' + esc(rec ? rec.name : '') + '" placeholder="请输入分组名称"></div>',
                    footerHtml:
                        '<button type="button" class="m-btn m-btn-ghost" style="flex:1" data-act="cancel">取消</button>' +
                        '<button type="button" class="m-btn m-btn-gold" style="flex:1" data-act="ok">保存</button>'
                });
                rDrawer.footerEl.querySelector('[data-act="cancel"]').addEventListener('click', rDrawer.close);
                var okBtn = rDrawer.footerEl.querySelector('[data-act="ok"]');
                okBtn.addEventListener('click', async function () {
                    var next = rDrawer.bodyEl.querySelector('#mWlRenameInput').value.trim();
                    if (!next) {
                        win.MUI.toast('请输入分组名称', 'warn');
                        return;
                    }
                    okBtn.disabled = true;
                    try {
                        await win.MApi.put('/api/watchlist/groups/' + encodeURIComponent(id), { group_name: next });
                        win.MUI.toast('已重命名', 'success');
                        rDrawer.close();
                        drawer.close();
                        await loadWatchlist();
                    } catch (err) {
                        okBtn.disabled = false;
                        win.MUI.toast(err.message || '重命名失败', 'error');
                    }
                });
            });
        });
        drawer.bodyEl.querySelectorAll('[data-delg]').forEach(function (btn) {
            btn.addEventListener('click', async function () {
                btn.disabled = true;
                try {
                    await win.MApi.del('/api/watchlist/groups/' + encodeURIComponent(btn.getAttribute('data-delg')));
                    win.MUI.toast('分组已删除', 'success');
                    drawer.close();
                    await loadWatchlist();
                } catch (err) {
                    btn.disabled = false;
                    win.MUI.toast(err.message || '删除失败', 'error');
                }
            });
        });
        drawer.bodyEl.querySelector('#mWlExportBtn').addEventListener('click', downloadWatchlistExport);
        drawer.bodyEl.querySelector('#mWlImportFile').addEventListener('change', async function (ev) {
            var file = ev.target.files && ev.target.files[0];
            if (!file) return;
            var fd = new FormData();
            fd.append('file', file);
            try {
                await win.MApi.post('/api/watchlist/import?group_name=' + encodeURIComponent(groupRawName(state.currentGroup === '全部' ? '默认分组' : state.currentGroup)), fd);
                win.MUI.toast('导入完成', 'success');
                drawer.close();
                await loadWatchlist();
            } catch (err) {
                win.MUI.toast(err.message || '导入失败', 'error');
            }
        });
    }

    doc.addEventListener('DOMContentLoaded', function () {
        win.MShell.mountPrimary({ activeTab: 'watchlist', title: '自选' });

        doc.getElementById('mWlAddBtn').addEventListener('click', openAddStockDrawer);
        var manageBtn = doc.getElementById('mWlManageBtn');
        if (manageBtn) manageBtn.addEventListener('click', openManageGroupsDrawer);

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
