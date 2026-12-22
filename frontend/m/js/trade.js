/**
 * 移动端交易工作台控制器（m/js/trade.js）
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };
    var currentTab = 'position';
    var observeSource = '';
    var OBSERVE_SOURCES = [
        ['', '全部来源'],
        ['gms', 'GMS'],
        ['urt', 'URT'],
        ['sbbr', 'SBBR'],
        ['rpe', 'RPE'],
        ['csb', '通道突破'],
        ['smc', '聪明钱结构'],
        ['triple_volume', '3倍量'],
        ['stock_analysis', '个股分析'],
        ['gann_trend', '江恩趋势'],
        ['recommend', '策略推荐'],
        ['market_review', '复盘启动']
    ];

    function sourceLabel(src) {
        var hit = OBSERVE_SOURCES.filter(function (x) { return x[0] === src; })[0];
        return hit ? hit[1] : (src || '');
    }

    function openPlanDrawer(presetCode, presetName) {
        if (!win.MApi.isLoggedIn()) {
            win.MUI.toast('请先登录后记录交易计划', 'warn');
            win.MApi.redirectToLogin();
            return;
        }
        var drawer = win.MDrawer.open({
            title: '新增交易计划 / 观察',
            full: true,
            content:
                '<form id="mPlanForm">' +
                    '<div class="m-field"><label class="m-label">股票代码</label><input class="m-input" name="stock_code" value="' + esc(presetCode || '') + '" placeholder="如 600519" required></div>' +
                    '<div class="m-field"><label class="m-label">股票名称</label><input class="m-input" name="stock_name" value="' + esc(presetName || '') + '" placeholder="如 贵州茅台"></div>' +
                    '<div class="m-grid-2">' +
                        '<div class="m-field"><label class="m-label">计划买入价</label><input type="number" step="0.01" inputmode="decimal" class="m-input" name="buy_price" placeholder="选填"></div>' +
                        '<div class="m-field"><label class="m-label">止损价</label><input type="number" step="0.01" inputmode="decimal" class="m-input" name="stop_loss" placeholder="选填"></div>' +
                    '</div>' +
                    '<div class="m-field"><label class="m-label">交易逻辑与备注</label><textarea class="m-textarea" name="note" placeholder="记录入场条件、仓位比例、退出纪律..."></textarea></div>' +
                '</form>',
            footerHtml:
                '<button type="button" class="m-btn m-btn-ghost" style="flex:1" data-act="cancel">取消</button>' +
                '<button type="button" class="m-btn m-btn-gold" style="flex:1" data-act="save">保存计划</button>'
        });

        drawer.footerEl.querySelector('[data-act="cancel"]').addEventListener('click', drawer.close);
        drawer.footerEl.querySelector('[data-act="save"]').addEventListener('click', async function () {
            var form = drawer.bodyEl.querySelector('#mPlanForm');
            var code = form.stock_code.value.trim();
            var name = form.stock_name.value.trim();
            if (!code) {
                win.MUI.toast('请输入股票代码', 'warn');
                return;
            }
            try {
                await win.MApi.post('/api/stock/trade-observe/add', {
                    code: code,
                    name: name || code,
                    source: 'stock_analysis',
                    extra: {
                        buy_price: form.buy_price.value ? Number(form.buy_price.value) : null,
                        stop_loss: form.stop_loss.value ? Number(form.stop_loss.value) : null,
                        note: form.note.value.trim()
                    }
                });
                win.MUI.toast('交易计划已保存', 'success');
                drawer.close();
                loadTab(currentTab);
            } catch (err) {
                win.MUI.toast('保存失败：' + err.message, 'error');
            }
        });
    }

    async function loadSummary() {
        try {
            var [desk, formal, obs] = await Promise.all([
                win.MApi.get('/api/stock/trade-desk/workbench', { skipRedirect: true }).catch(function () { return null; }),
                win.MApi.get('/api/stock/formal-trade/list?page=1&page_size=200', { skipRedirect: true }).catch(function () { return null; }),
                win.MApi.get('/api/stock/trade-observe/list?page=1&page_size=200', { skipRedirect: true }).catch(function () { return null; })
            ]);
            var cash = win.MParse.cashAmount(desk);
            if (cash != null) {
                doc.getElementById('mCashVal').textContent = win.MFormat.amount(cash);
            }
            var fList = win.MParse.pickList(formal);
            var oList = win.MParse.pickList(obs);
            doc.getElementById('mPosCountVal').textContent = fList.length + ' 只';
            doc.getElementById('mObsCountVal').textContent = oList.length + ' 只';
        } catch (_) {}
    }

    function renderStockCards(box, list, emptyTitle) {
        if (!list || !list.length) {
            win.MUI.renderEmpty(box, emptyTitle || '暂无记录');
            return;
        }
        box.innerHTML = '';
        win.MUI.createBatchList({
            container: box,
            items: list,
            batchSize: 30,
            renderItem: function (it) {
                var code = it.stock_code || it.code || '';
                var name = it.stock_name || it.name || code;
                var extra = (it.extra && typeof it.extra === 'object') ? it.extra : {};
                var price = it.current_price != null ? it.current_price
                    : (it.entry_price != null ? it.entry_price
                        : (it.price != null ? it.price
                            : (it.buy_price != null ? it.buy_price : extra.buy_price)));
                var pct = it.pnl_percent != null ? it.pnl_percent
                    : (it.profit_pct != null ? it.profit_pct
                        : (it.change_percent != null ? it.change_percent : it.pct_chg));
                var srcLabel = sourceLabel(it.source);
                var note = it.notes || it.note || extra.note || it.trade_hint || it.reason || it.strategy || '';
                var card = doc.createElement('a');
                card.className = 'm-card';
                card.style.display = 'block';
                card.href = '/m/stock.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name);
                card.innerHTML =
                    '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">' +
                        '<div style="min-width:0"><div style="font-size:15px;font-weight:700">' + esc(name) + ' <span class="m-num" style="font-size:12px;color:var(--m-text-muted)">' + esc(code) + '</span></div>' +
                        (srcLabel && currentTab === 'observe' ? '<span class="m-badge m-pill-blue" style="margin-top:4px;">' + esc(srcLabel) + '</span>' : '') +
                        (note ? '<div style="font-size:12px;color:var(--m-text-secondary);margin-top:4px;" class="m-ellipsis">' + esc(note) + '</div>' : '') + '</div>' +
                        '<div style="text-align:right;flex-shrink:0">' +
                            '<div class="m-num" style="font-weight:700">' + win.MFormat.price(price) + '</div>' +
                            (pct != null ? '<div class="m-num ' + win.MFormat.trendClass(pct) + '" style="font-size:12px;">' + win.MFormat.pct(pct) + '</div>' : '') +
                        '</div>' +
                    '</div>';
                return card;
            }
        });
    }

    async function loadTab(tab) {
        currentTab = tab;
        doc.querySelectorAll('#mTradeTabs [data-tab]').forEach(function (b) {
            b.classList.toggle('active', b.dataset.tab === tab);
        });
        var box = doc.getElementById('mTradeContent');
        win.MUI.renderSkeleton(box, 4, 'cards');

        try {
            if (tab === 'position') {
                var res = await win.MApi.get('/api/stock/formal-trade/list?page=1&page_size=200', { skipRedirect: true });
                var list = win.MParse.pickList(res);
                renderStockCards(box, list, '暂无正式持仓标的');
                return;
            }
            if (tab === 'plan') {
                var wRes = await win.MApi.get('/api/stock/trade-desk/workbench', { skipRedirect: true });
                var items = win.MParse.checklistItems(wRes);
                renderStockCards(box, items, '暂无待执行交易计划');
                return;
            }
            if (tab === 'observe') {
                box.innerHTML = '<div class="m-hscroll" id="mObserveSourceBar" style="margin-bottom:10px;">' +
                    OBSERVE_SOURCES.map(function (s) {
                        return '<button type="button" class="m-chip' + (observeSource === s[0] ? ' active' : '') + '" data-src="' + esc(s[0]) + '">' + esc(s[1]) + '</button>';
                    }).join('') + '</div><div id="mObserveList"></div>';
                box.querySelectorAll('[data-src]').forEach(function (btn) {
                    btn.addEventListener('click', function () {
                        observeSource = btn.getAttribute('data-src') || '';
                        loadTab('observe');
                    });
                });
                var listBox = box.querySelector('#mObserveList');
                if (!win.MApi.isLoggedIn()) {
                    win.MUI.renderEmpty(listBox, '请先登录后查看交易观察', '登录后可按来源筛选观察池');
                    return;
                }
                win.MUI.renderSkeleton(listBox, 3, 'cards');
                var oUrl = '/api/stock/trade-observe/list?page=1&page_size=200';
                if (observeSource) oUrl += '&source=' + encodeURIComponent(observeSource);
                var oRes = await win.MApi.get(oUrl, { skipRedirect: true });
                var oList = win.MParse.pickList(oRes);
                renderStockCards(listBox, oList, observeSource ? '该来源暂无交易观察标的' : '暂无交易观察标的');
                return;
            }
            if (tab === 'records') {
                var rRes = await win.MApi.get('/api/trading_notes/trade_logs', { skipRedirect: true });
                var rList = win.MParse.pickList(rRes);
                renderStockCards(box, rList, '暂无交易记录');
                return;
            }
            if (tab === 'recommend') {
                var recRes = await win.MApi.get('/api/recommend/brief?horizon=daily', { skipRedirect: true });
                var brief = (recRes && recRes.data && !Array.isArray(recRes.data)) ? recRes.data : null;
                var recList = brief && Array.isArray(brief.items)
                    ? brief.items
                    : ((recRes && Array.isArray(recRes.data)) ? recRes.data : (Array.isArray(recRes && recRes.items) ? recRes.items : []));
                renderStockCards(box, recList, '今日暂无策略推荐');
                if (brief && (brief.asof_date || brief.summary)) {
                    var head = doc.createElement('div');
                    head.className = 'm-card';
                    head.style.marginBottom = '10px';
                    head.innerHTML =
                        '<div style="font-size:12px;color:var(--m-gold);font-weight:600;">每日策略推荐简报' + (brief.asof_date ? (' · ' + esc(brief.asof_date)) : '') + '</div>' +
                        (brief.summary ? '<div style="font-size:12px;color:var(--m-text-secondary);margin-top:6px;line-height:1.55;">' + esc(brief.summary) + '</div>' : '');
                    box.insertBefore(head, box.firstChild);
                }
            }
        } catch (err) {
            win.MUI.renderError(box, err.message, function () { loadTab(tab); });
        }
    }

    doc.addEventListener('DOMContentLoaded', function () {
        win.MShell.mountPrimary({ activeTab: 'more', title: '交易' });

        doc.querySelectorAll('#mTradeTabs [data-tab]').forEach(function (btn) {
            btn.addEventListener('click', function () { loadTab(btn.dataset.tab); });
        });

        var params = new URLSearchParams(win.location.search || '');
        var presetCode = params.get('code') || '';
        var presetName = params.get('name') || '';

        doc.getElementById('mTradeNewPlanBtn').addEventListener('click', function () {
            openPlanDrawer(presetCode, presetName);
        });

        loadSummary();
        loadTab(params.get('tab') || 'position');

        if (presetCode) {
            openPlanDrawer(presetCode, presetName);
        }
    });
})(window, document);
