/**
 * 移动端交易工作台控制器（m/js/trade.js）
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };
    var currentTab = 'position';
    var observeSource = '';
    var recState = {
        horizon: 'daily',
        asof: '',
        source: 'brief',
        asofDates: [],
        observed: {}
    };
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

    function briefSummaryText(brief) {
        if (!brief) return '';
        var s = brief.summary;
        if (typeof s === 'string') return s;
        if (!s || typeof s !== 'object') {
            return brief.disclaimer || '';
        }
        var bits = [];
        var market = (s.market && s.market.stance) || brief.market_stance;
        if (market) bits.push('市场立场 ' + market);
        var regimeObj = s.regime || {};
        var regime = (typeof regimeObj === 'object' ? (regimeObj.regime || regimeObj.label) : regimeObj) || brief.regime;
        if (regime) bits.push('阶段 ' + regime);
        var counts = s.counts || {};
        if (counts.executable != null) bits.push('可执行 ' + counts.executable);
        if (counts.watch != null) bits.push('观察 ' + counts.watch);
        if (s.publish_window) bits.push(s.publish_window);
        if (brief.late_run || s.late_run) bits.push('尾盘确认');
        if (s.disclaimer) bits.push(s.disclaimer);
        return bits.join(' · ');
    }

    function flattenStructureIdeas(brief) {
        var ideas = brief && Array.isArray(brief.ideas) ? brief.ideas : [];
        var items = [];
        ideas.forEach(function (idea) {
            ((idea && idea.items) || []).forEach(function (it) {
                if (it) items.push(it);
            });
        });
        return items;
    }

    function structureWithheldText(code) {
        if (code === 'week_not_closed') return '本周尚未收盘，周推荐暂不出数（周五休市则在最后一个交易日出数）';
        if (code === 'month_not_closed') return '本月尚未到月末交易日，月推荐暂不出数';
        return '';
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

        var savePlanBtn = drawer.footerEl.querySelector('[data-act="save"]');
        drawer.footerEl.querySelector('[data-act="cancel"]').addEventListener('click', drawer.close);
        savePlanBtn.addEventListener('click', async function () {
            var form = drawer.bodyEl.querySelector('#mPlanForm');
            var code = form.stock_code.value.trim();
            var name = form.stock_name.value.trim();
            if (!code) {
                win.MUI.toast('请输入股票代码', 'warn');
                return;
            }
            var buyPrice = form.buy_price.value !== '' ? Number(form.buy_price.value) : null;
            var stopLoss = form.stop_loss.value !== '' ? Number(form.stop_loss.value) : null;
            if (buyPrice !== null && (!isFinite(buyPrice) || buyPrice <= 0)) {
                win.MUI.toast('买入价须为大于 0 的数字', 'warn');
                return;
            }
            if (stopLoss !== null && (!isFinite(stopLoss) || stopLoss <= 0)) {
                win.MUI.toast('止损价须为大于 0 的数字', 'warn');
                return;
            }
            savePlanBtn.disabled = true;
            try {
                var isHkCode = /^\d{5}$/.test(code) || /\.hk$/i.test(code);
                await win.MApi.post('/api/stock/trade-observe/add', {
                    code: code,
                    name: name || code,
                    market: isHkCode ? 'HK' : 'CN',
                    source: 'stock_analysis',
                    extra: {
                        buy_price: buyPrice,
                        stop_loss: stopLoss,
                        note: form.note.value.trim()
                    }
                });
                win.MUI.toast('交易计划已保存', 'success');
                drawer.close();
                loadTab(currentTab);
            } catch (err) {
                savePlanBtn.disabled = false;
                win.MUI.toast('保存失败：' + err.message, 'error');
            }
        });
    }

    function openNoteDrawer(title, placeholder, onSave) {
        var drawer = win.MDrawer.open({
            title: title,
            content: '<div class="m-field"><label class="m-label">备注</label><textarea class="m-textarea" id="mTradeNoteInput" placeholder="' + esc(placeholder || '') + '"></textarea></div>',
            footerHtml:
                '<button type="button" class="m-btn m-btn-ghost" style="flex:1" data-act="cancel">取消</button>' +
                '<button type="button" class="m-btn m-btn-gold" style="flex:1" data-act="ok">确定</button>'
        });
        drawer.footerEl.querySelector('[data-act="cancel"]').addEventListener('click', drawer.close);
        drawer.footerEl.querySelector('[data-act="ok"]').addEventListener('click', function () {
            var note = drawer.bodyEl.querySelector('#mTradeNoteInput').value.trim();
            drawer.close();
            onSave(note);
        });
    }

    function openFillDrawer(onSave) {
        var drawer = win.MDrawer.open({
            title: '回填成交',
            content:
                '<div class="m-field"><label class="m-label">成交价</label><input type="number" step="0.01" inputmode="decimal" class="m-input" id="mFillPrice"></div>' +
                '<div class="m-field"><label class="m-label">成交手数</label><input type="number" step="1" inputmode="numeric" class="m-input" id="mFillLots" value="1"></div>',
            footerHtml:
                '<button type="button" class="m-btn m-btn-ghost" style="flex:1" data-act="cancel">取消</button>' +
                '<button type="button" class="m-btn m-btn-gold" style="flex:1" data-act="ok">回填</button>'
        });
        drawer.footerEl.querySelector('[data-act="cancel"]').addEventListener('click', drawer.close);
        var okFillBtn = drawer.footerEl.querySelector('[data-act="ok"]');
        okFillBtn.addEventListener('click', function () {
            var price = Number(drawer.bodyEl.querySelector('#mFillPrice').value);
            var lots = Number(drawer.bodyEl.querySelector('#mFillLots').value || 0);
            if (!isFinite(price) || price <= 0) {
                win.MUI.toast('请输入成交价', 'warn');
                return;
            }
            if (!isFinite(lots) || lots <= 0 || Math.floor(lots) !== lots) {
                win.MUI.toast('成交手数须为正整数', 'warn');
                return;
            }
            okFillBtn.disabled = true;
            drawer.close();
            onSave(price, lots);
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

    function stockHref(it) {
        var code = it.stock_code || it.code || '';
        var name = it.stock_name || it.name || code;
        return '/m/stock.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name);
    }

    function cardBodyHtml(it) {
        var code = it.stock_code || it.code || '';
        var name = it.stock_name || it.name || code;
        var extra = (it.extra && typeof it.extra === 'object') ? it.extra : {};
        var quote = (it.quote && typeof it.quote === 'object') ? it.quote : {};
        var price = it.current_price != null ? it.current_price
            : (it.entry_price != null ? it.entry_price
                : (it.price != null ? it.price
                    : (it.buy_price != null ? it.buy_price
                        : (quote.close != null ? quote.close : extra.buy_price))));
        var pct = it.pnl_percent != null ? it.pnl_percent
            : (it.profit_pct != null ? it.profit_pct
                : (it.change_percent != null ? it.change_percent
                    : (it.pct_chg != null ? it.pct_chg : quote.pct_chg)));
        var srcLabel = sourceLabel(it.source);
        var note = it.notes || it.note || extra.note || it.trade_hint || it.reason || it.strategy || it.summary || '';
        var status = it.status || it.action || it.stance || '';
        return '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">' +
            '<div style="min-width:0"><div style="font-size:15px;font-weight:700">' + esc(name) + ' <span class="m-num" style="font-size:12px;color:var(--m-text-muted)">' + esc(code) + '</span></div>' +
            (srcLabel && currentTab === 'observe' ? '<span class="m-badge m-pill-blue" style="margin-top:4px;">' + esc(srcLabel) + '</span>' : '') +
            (status && currentTab === 'plan' ? '<span class="m-badge m-pill-gold" style="margin-top:4px;">' + esc(status) + '</span>' : '') +
            (note ? '<div style="font-size:12px;color:var(--m-text-secondary);margin-top:4px;" class="m-ellipsis">' + esc(note) + '</div>' : '') + '</div>' +
            '<div style="text-align:right;flex-shrink:0">' +
                '<div class="m-num" style="font-weight:700">' + win.MFormat.price(price) + '</div>' +
                (pct != null ? '<div class="m-num ' + win.MFormat.trendClass(pct) + '" style="font-size:12px;">' + win.MFormat.pct(pct) + '</div>' : '') +
            '</div>' +
        '</div>';
    }

    function renderStockCards(box, list, emptyTitle, mode) {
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
                var card = doc.createElement('div');
                card.className = 'm-card';
                card.innerHTML = '<a href="' + stockHref(it) + '" style="display:block;color:inherit;text-decoration:none;">' + cardBodyHtml(it) + '</a>';
                if (mode === 'plan' && it.id) {
                    var ops = doc.createElement('div');
                    ops.style.cssText = 'display:flex;gap:8px;margin-top:10px;padding-top:10px;border-top:1px solid var(--m-border);';
                    ops.innerHTML =
                        '<button type="button" class="m-chip" style="flex:1" data-plan="confirm">确认</button>' +
                        '<button type="button" class="m-chip" style="flex:1" data-plan="ordered">已下单</button>' +
                        '<button type="button" class="m-chip" style="flex:1" data-plan="fill">回填</button>';
                    ops.querySelector('[data-plan="confirm"]').addEventListener('click', function () {
                        openNoteDrawer('确认交易计划', '预检未通过时请填写备注', async function (note) {
                            try {
                                await win.MApi.post('/api/stock/trade-desk/checklist/items/' + it.id + '/confirm', { note: note, force: false });
                                win.MUI.toast('已确认', 'success');
                                loadTab('plan');
                            } catch (err) {
                                win.MUI.toast(err.message || '确认失败', 'error');
                            }
                        });
                    });
                    ops.querySelector('[data-plan="ordered"]').addEventListener('click', async function (ev) {
                        var btn = ev.currentTarget;
                        btn.disabled = true;
                        try {
                            await win.MApi.post('/api/stock/trade-desk/checklist/items/' + it.id + '/ordered', {});
                            win.MUI.toast('已标记人工下单', 'success');
                            loadTab('plan');
                        } catch (err) {
                            btn.disabled = false;
                            win.MUI.toast(err.message || '操作失败', 'error');
                        }
                    });
                    ops.querySelector('[data-plan="fill"]').addEventListener('click', function () {
                        openFillDrawer(async function (price, lots) {
                            try {
                                await win.MApi.post('/api/stock/trade-desk/checklist/items/' + it.id + '/fill', { fill_price: price, fill_lots: lots });
                                win.MUI.toast('已回填', 'success');
                                loadTab('plan');
                            } catch (err) {
                                win.MUI.toast(err.message || '回填失败', 'error');
                            }
                        });
                    });
                    card.appendChild(ops);
                }
                if (mode === 'observe' && it.id) {
                    var oOps = doc.createElement('div');
                    oOps.style.cssText = 'display:flex;gap:8px;margin-top:10px;padding-top:10px;border-top:1px solid var(--m-border);';
                    oOps.innerHTML =
                        '<button type="button" class="m-chip" style="flex:1" data-obs="formal">转正式</button>' +
                        '<button type="button" class="m-chip" style="flex:1" data-obs="remove">移出观察</button>';
                    oOps.querySelector('[data-obs="formal"]').addEventListener('click', async function (ev) {
                        var btn = ev.currentTarget;
                        btn.disabled = true;
                        try {
                            await win.MApi.post('/api/stock/formal-trade/from-observe/' + it.id, {});
                            win.MUI.toast('已转入正式交易', 'success');
                            loadSummary();
                            loadTab('observe');
                        } catch (err) {
                            btn.disabled = false;
                            win.MUI.toast(err.message || '转正式失败', 'error');
                        }
                    });
                    oOps.querySelector('[data-obs="remove"]').addEventListener('click', async function (ev) {
                        var btn = ev.currentTarget;
                        btn.disabled = true;
                        try {
                            await win.MApi.del('/api/stock/trade-observe/' + it.id);
                            win.MUI.toast('已移出观察', 'success');
                            loadSummary();
                            loadTab('observe');
                        } catch (err) {
                            btn.disabled = false;
                            win.MUI.toast(err.message || '移除失败', 'error');
                        }
                    });
                    card.appendChild(oOps);
                }
                if (mode === 'recommend') {
                    var rOps = doc.createElement('div');
                    rOps.style.cssText = 'display:flex;gap:8px;margin-top:10px;padding-top:10px;border-top:1px solid var(--m-border);';
                    var code = it.code || it.stock_code || '';
                    var added = recState.observed[code];
                    rOps.innerHTML = added
                        ? '<button type="button" class="m-chip" style="flex:1" disabled>已加入</button>'
                        : '<button type="button" class="m-chip active" style="flex:1" data-rec="observe">加入观察</button>';
                    var obsBtn = rOps.querySelector('[data-rec="observe"]');
                    if (obsBtn) {
                        obsBtn.addEventListener('click', async function () {
                            obsBtn.disabled = true;
                            try {
                                await win.MApi.post('/api/recommend/add-observe', {
                                    code: code,
                                    name: it.name || it.stock_name || code,
                                    asof_date: recState.asof,
                                    horizon: recState.horizon
                                });
                                recState.observed[code] = true;
                                obsBtn.textContent = '已加入';
                                win.MUI.toast('已加入交易观察', 'success');
                            } catch (err) {
                                obsBtn.disabled = false;
                                win.MUI.toast(err.message || '加入观察失败', 'error');
                            }
                        });
                    }
                    card.appendChild(rOps);
                }
                return card;
            }
        });
    }

    async function loadRecommendObserved() {
        recState.observed = {};
        try {
            var res = await win.MApi.get('/api/stock/trade-observe/codes?source=recommend', { skipRedirect: true });
            var list = Array.isArray(res) ? res : win.MParse.pickList(res);
            list.forEach(function (item) {
                var raw = String(item || '');
                var code = raw.indexOf(':') >= 0 ? raw.split(':').pop() : raw;
                if (code) recState.observed[code] = true;
            });
        } catch (_) {}
    }

    async function loadRecommendTab(box) {
        var subHtml =
            '<div class="m-hscroll" style="margin-bottom:8px;">' +
                '<button type="button" class="m-chip' + (recState.source === 'brief' ? ' active' : '') + '" data-rsrc="brief">策略简报</button>' +
                '<button type="button" class="m-chip' + (recState.source === 'structure' ? ' active' : '') + '" data-rsrc="structure">结构资金</button>' +
            '</div>' +
            '<div class="m-hscroll" style="margin-bottom:8px;">' +
                '<button type="button" class="m-chip' + (recState.horizon === 'daily' ? ' active' : '') + '" data-rhz="daily">日频</button>' +
                '<button type="button" class="m-chip' + (recState.horizon === 'weekly' ? ' active' : '') + '" data-rhz="weekly">周频</button>' +
                '<button type="button" class="m-chip' + (recState.horizon === 'monthly' ? ' active' : '') + '" data-rhz="monthly">月频</button>' +
                '<input type="date" class="m-date-input" id="mRecAsofInput" value="' + esc(recState.asof) + '">' +
            '</div>' +
            '<div id="mRecList"></div>';
        box.innerHTML = subHtml;
        box.querySelectorAll('[data-rsrc]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                recState.source = btn.getAttribute('data-rsrc');
                recState.asof = '';
                loadTab('recommend');
            });
        });
        box.querySelectorAll('[data-rhz]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                recState.horizon = btn.getAttribute('data-rhz');
                recState.asof = '';
                loadTab('recommend');
            });
        });
        var asofInp = box.querySelector('#mRecAsofInput');
        if (asofInp) {
            asofInp.addEventListener('change', function () {
                recState.asof = asofInp.value || '';
                loadTab('recommend');
            });
        }
        var listBox = box.querySelector('#mRecList');
        win.MUI.renderSkeleton(listBox, 4, 'cards');
        try {
            var datesPath = recState.source === 'structure'
                ? '/api/recommend/structure-ideas/asof-dates?limit=2000'
                : '/api/recommend/asof-dates?horizon=' + encodeURIComponent(recState.horizon) + '&limit=2000';
            var dateRes = await win.MApi.get(datesPath, { skipRedirect: true }).catch(function () { return null; });
            recState.asofDates = (dateRes && Array.isArray(dateRes.data)) ? dateRes.data : [];
            if (!recState.asof && recState.asofDates.length) recState.asof = recState.asofDates[0];
            if (asofInp && recState.asof) asofInp.value = recState.asof;

            var url = recState.source === 'structure'
                ? '/api/recommend/structure-ideas?horizon=' + encodeURIComponent(recState.horizon || 'daily')
                : '/api/recommend/brief?horizon=' + encodeURIComponent(recState.horizon);
            if (recState.asof) url += '&asof_date=' + encodeURIComponent(recState.asof);
            var recRes = await win.MApi.get(url, { skipRedirect: true });
            if (currentTab !== 'recommend') return;
            var brief = (recRes && recRes.data && !Array.isArray(recRes.data)) ? recRes.data : recRes;
            var recList = brief && Array.isArray(brief.items)
                ? brief.items
                : ((recRes && Array.isArray(recRes.data)) ? recRes.data : (Array.isArray(recRes && recRes.items) ? recRes.items : []));
            if (recState.source === 'structure') {
                recList = flattenStructureIdeas(brief);
            }
            if (brief && brief.asof_date) recState.asof = brief.asof_date;
            await loadRecommendObserved();
            var withheld = recState.source === 'structure' ? structureWithheldText(brief && brief.withheld) : '';
            renderStockCards(
                listBox,
                recList,
                withheld || (recState.source === 'structure' ? '该日暂无结构资金清单' : '今日暂无策略推荐'),
                'recommend'
            );
            var summary = withheld || briefSummaryText(brief);
            if (brief && (brief.asof_date || summary)) {
                var head = doc.createElement('div');
                head.className = 'm-card';
                head.style.marginBottom = '10px';
                head.innerHTML =
                    '<div style="font-size:12px;color:var(--m-gold);font-weight:600;">' +
                        (recState.source === 'structure' ? '结构资金清单' : '策略推荐简报') +
                        (brief.asof_date ? (' · ' + esc(brief.asof_date)) : '') +
                    '</div>' +
                    (summary ? '<div style="font-size:12px;color:var(--m-text-secondary);margin-top:6px;line-height:1.55;">' + esc(summary) + '</div>' : '');
                listBox.insertBefore(head, listBox.firstChild);
            }
        } catch (err) {
            if (recState.source === 'structure' && err && err.status === 404) {
                renderStockCards(listBox, [], '该日暂无结构资金清单', 'recommend');
                return;
            }
            win.MUI.renderError(listBox, err.message, function () { loadTab('recommend'); });
        }
    }

    var tabReqSeq = 0;

    async function loadTab(tab) {
        currentTab = tab;
        var mySeq = ++tabReqSeq;
        doc.querySelectorAll('#mTradeTabs [data-tab]').forEach(function (b) {
            b.classList.toggle('active', b.dataset.tab === tab);
        });
        var box = doc.getElementById('mTradeContent');
        win.MUI.renderSkeleton(box, 4, 'cards');

        try {
            if (tab === 'position') {
                var res = await win.MApi.get('/api/stock/formal-trade/list?page=1&page_size=200', { skipRedirect: true });
                if (mySeq !== tabReqSeq) return;
                var list = win.MParse.pickList(res);
                renderStockCards(box, list, '暂无正式持仓标的');
                return;
            }
            if (tab === 'plan') {
                var wRes = await win.MApi.get('/api/stock/trade-desk/workbench', { skipRedirect: true });
                if (mySeq !== tabReqSeq) return;
                var items = win.MParse.checklistItems(wRes);
                box.innerHTML = '<button type="button" class="m-btn m-btn-ghost m-btn-block" id="mPlanRefreshBtn" style="margin-bottom:10px;">刷新交易清单</button><div id="mPlanList"></div>';
                box.querySelector('#mPlanRefreshBtn').addEventListener('click', async function () {
                    try {
                        await win.MApi.post('/api/stock/trade-desk/checklist/refresh', {});
                        win.MUI.toast('清单已刷新', 'success');
                        loadTab('plan');
                    } catch (err) {
                        win.MUI.toast(err.message || '刷新失败', 'error');
                    }
                });
                renderStockCards(box.querySelector('#mPlanList'), items, '暂无待执行交易计划', 'plan');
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
                if (mySeq !== tabReqSeq) return;
                var oList = win.MParse.pickList(oRes);
                renderStockCards(listBox, oList, observeSource ? '该来源暂无交易观察标的' : '暂无交易观察标的', 'observe');
                return;
            }
            if (tab === 'records') {
                var rRes = await win.MApi.get('/api/trading_notes/trade_logs', { skipRedirect: true });
                if (mySeq !== tabReqSeq) return;
                var rList = win.MParse.pickList(rRes);
                renderStockCards(box, rList, '暂无交易记录');
                return;
            }
            if (tab === 'recommend') {
                await loadRecommendTab(box, mySeq);
            }
        } catch (err) {
            if (mySeq !== tabReqSeq) return;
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
