/**
 * 移动端板块详情页控制器（m/js/board_detail.js）
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };
    var params = new URLSearchParams(win.location.search || '');
    var code = (params.get('code') || params.get('board_code') || '').trim();
    var name = (params.get('name') || params.get('board_name') || '').trim();
    var kindRaw = (params.get('kind') || params.get('board_type') || params.get('board_kind') || 'industry').trim().toLowerCase();
    var source = (params.get('board_code_source') || 'tonghuashun').trim() || 'tonghuashun';

    function boardKind() {
        return kindRaw === 'concept' ? 'concept' : 'industry';
    }

    var kind = boardKind();
    var FOLD = 5;
    var foldState = { leaders: false, mids: false, flow: false };

    function unwrapStocks(res) {
        if (!res) return { list: [], meta: {} };
        var d = res.data != null ? res.data : res;
        if (Array.isArray(d)) return { list: d, meta: {} };
        if (Array.isArray(d.stocks)) return { list: d.stocks, meta: d };
        if (Array.isArray(d.items)) return { list: d.items, meta: d };
        if (Array.isArray(d.top_stocks)) return { list: d.top_stocks, meta: d };
        return { list: [], meta: (d && typeof d === 'object') ? d : {} };
    }

    function roleList(detail, listKey, oneKey) {
        if (!detail) return [];
        if (Array.isArray(detail[listKey]) && detail[listKey].length) return detail[listKey];
        if (detail[oneKey]) return [detail[oneKey]];
        return [];
    }

    function foldBtn(key, total) {
        if (total <= FOLD) return '';
        return '<button type="button" class="m-pa-fold-btn" data-board-fold="' + key + '">' +
            (foldState[key] ? '收起' : '展开全部') + '</button>';
    }

    function bindFold(container, rerender) {
        if (!container) return;
        container.querySelectorAll('[data-board-fold]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                var key = btn.getAttribute('data-board-fold');
                foldState[key] = !foldState[key];
                rerender();
            });
        });
    }

    function roleRows(list, expanded) {
        var vis = expanded ? list : list.slice(0, FOLD);
        if (!vis.length) return '<div class="m-state-desc">暂无</div>';
        return vis.map(function (s) {
            var sc = s.code || s.stock_code || '';
            var sn = s.name || s.stock_name || sc;
            var sp = s.change_percent != null ? s.change_percent : s.pct_chg;
            return '<a class="m-pa-row" href="/m/stock.html?code=' + encodeURIComponent(sc) + '&name=' + encodeURIComponent(sn) + '">' +
                '<span>' + esc(sn) + ' <em>' + esc(sc) + '</em></span>' +
                '<span class="m-num ' + win.MFormat.trendClass(sp) + '">' + win.MFormat.pct(sp) + '</span></a>';
        }).join('');
    }

    var CONFLICT = {
        hold_no_new: '持有不新开',
        ultrashort_only: '仅超短',
        block_new_buy: '禁新开',
        downweight: '降权',
        full: '全量',
        neutral: '—'
    };
    var STAGE = {
        accumulate: '吸筹',
        markup: '主升',
        distribute: '分流',
        decline: '衰退',
        churn: '震荡'
    };

    function pctile(v) {
        if (v == null || v === '') return '--';
        var n = Number(v);
        if (!isFinite(n)) return '--';
        if (n <= 1) return (n * 100).toFixed(0) + '%';
        return n.toFixed(0) + '%';
    }

    doc.addEventListener('DOMContentLoaded', async function () {
        var shell = win.MShell.mountSecondary({
            title: name || code || '板块详情',
            subtitle: (kind === 'concept' ? '概念板块' : '行业板块') + (code ? (' · ' + code) : '')
        });

        doc.getElementById('mBoardHeaderCard').innerHTML =
            '<div style="font-size:18px;font-weight:700">' + esc(name || code || '板块') + '</div>' +
            '<div style="font-size:12px;color:var(--m-text-muted);margin-top:4px;">代码：' + esc(code || '--') + ' · 类型：' + (kind === 'concept' ? '概念板块' : '行业板块') + '</div>';

        var quoteBox = doc.getElementById('mBoardQuote');
        var rolesBox = doc.getElementById('mBoardRoles');
        var slopeBox = doc.getElementById('mBoardSlopeChart');
        var flowChartBox = doc.getElementById('mBoardFlowChart');
        var flowBox = doc.getElementById('mBoardFlow');
        var gateBox = doc.getElementById('mBoardGate');
        var paBox = doc.getElementById('mBoardPaBox');
        var box = doc.getElementById('mBoardMembers');
        win.MUI.renderSkeleton(quoteBox, 2, 'lines');
        win.MUI.renderSkeleton(rolesBox, 2, 'lines');
        win.MUI.renderSkeleton(flowBox, 2, 'lines');
        win.MUI.renderSkeleton(gateBox, 2, 'lines');
        win.MUI.renderSkeleton(paBox, 3, 'lines');
        win.MUI.renderSkeleton(box, 5, 'lines');

        if (!code && !name) {
            win.MUI.renderEmpty(quoteBox, '缺少板块代码');
            win.MUI.renderEmpty(flowBox, '缺少板块代码');
            win.MUI.renderEmpty(box, '请从行情或分析页带 board_code 进入');
            return;
        }

        var boardPath = kind === 'concept' ? 'concept_board' : 'industry_board';
        var displayCode = code;
        var displayName = name;
        var lastDetail = null;
        var lastFlow = [];
        var slopeCtrl = null;
        var flowCtrl = null;

        function fmtBoardAmount(v) {
            if (v == null || v === '') return '--';
            var n = Number(v);
            if (!isFinite(n)) return '--';
            if (Math.abs(n) >= 1e6) return win.MFormat.amount(n);
            return n.toFixed(2) + '亿';
        }

        function fmtBoardVolume(v) {
            if (v == null || v === '') return '--';
            var n = Number(v);
            if (!isFinite(n)) return '--';
            if (Math.abs(n) >= 1e6) return win.MFormat.volume(n);
            return n.toFixed(2);
        }

        function renderQuote(detail, meta, list) {
            var src = detail || {};
            var pct = (src.change_percent != null) ? src.change_percent : (meta && meta.board_change_percent_est);
            var pctLabel = (src.change_percent != null) ? '涨跌幅' : '估算涨跌幅';
            var pctCls = win.MFormat.trendClass(pct);
            var members = src.member_count != null ? src.member_count : (src.stock_count != null ? src.stock_count : (meta && meta.total != null ? meta.total : (list ? list.length : '--')));
            var up = src.up_count;
            var down = src.down_count;
            var flat = src.flat_count;
            quoteBox.innerHTML =
                '<div class="m-kv-list">' +
                    '<div class="m-kv-item"><span class="m-kv-key">指数点位</span><span class="m-kv-val m-num">' + win.MFormat.price(src.latest_price) + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">' + pctLabel + '</span><span class="m-kv-val m-num ' + pctCls + '">' + win.MFormat.pct(pct) + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">涨跌额</span><span class="m-kv-val m-num ' + win.MFormat.trendClass(src.change_amount) + '">' + (src.change_amount != null ? win.MFormat.signed(src.change_amount) : '--') + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">成交额</span><span class="m-kv-val m-num">' + fmtBoardAmount(src.amount) + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">成交量</span><span class="m-kv-val m-num">' + fmtBoardVolume(src.volume) + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">换手率</span><span class="m-kv-val m-num">' + (src.turnover_rate != null ? win.MFormat.price(src.turnover_rate) + '%' : '--') + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">涨跌家数</span><span class="m-kv-val m-num">' +
                        (up != null || down != null ? ('<span class="m-up">' + (up != null ? up : '--') + '</span> / <span class="m-down">' + (down != null ? down : '--') + '</span>' + (flat != null ? (' / ' + flat) : '')) : '--') +
                    '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">成分股数</span><span class="m-kv-val m-num">' + members + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">数据源</span><span class="m-kv-val">' + esc((meta && (meta.data_source || meta.board_code_source_label)) || src.board_code_source_label || source) + '</span></div>' +
                '</div>';
        }

        function renderRoles(detail) {
            lastDetail = detail || lastDetail;
            var d = lastDetail || {};
            var leaders = roleList(d, 'leaders', 'leader');
            var mids = roleList(d, 'mids', 'mid');
            var slopeText = '暂无斜率结论';
            if (d.sector_slope != null || d.sector_slope_short != null || d.slope_weak_note || d.board_trend_label) {
                var bits = [];
                if (d.board_trend_label) bits.push(d.board_trend_label);
                if (d.sector_slope_short != null) bits.push('短窗斜率 ' + Number(d.sector_slope_short).toFixed(4));
                if (d.sector_slope != null) bits.push('60日斜率 ' + Number(d.sector_slope).toFixed(4));
                if (d.slope_weak_note) bits.push(d.slope_weak_note);
                slopeText = bits.join(' · ') || slopeText;
            }
            rolesBox.innerHTML =
                '<div class="m-pa-sub"><div class="m-pa-sub-title">龙头</div>' + roleRows(leaders, foldState.leaders) + foldBtn('leaders', leaders.length) + '</div>' +
                '<div class="m-pa-sub"><div class="m-pa-sub-title">中军</div>' + roleRows(mids, foldState.mids) + foldBtn('mids', mids.length) + '</div>' +
                '<p class="m-pa-note">' + esc(slopeText) + '</p>';
            bindFold(rolesBox, function () { renderRoles(lastDetail); });
        }

        function renderSlope(data) {
            var seriesMap = (data && data.series) || {};
            var wins = [5, 10, 20, 60, 120];
            var colors = { 5: '#e5b342', 10: '#a78bfa', 20: '#22d3ee', 60: '#3b82f6', 120: '#f23645' };
            var dateSet = {};
            wins.forEach(function (w) {
                (seriesMap[String(w)] || []).forEach(function (p) {
                    if (p && p.date) dateSet[p.date] = true;
                });
            });
            var dates = Object.keys(dateSet).sort();
            if (!dates.length) {
                win.MUI.renderEmpty(slopeBox, '暂无斜率历史');
                return;
            }
            if (!slopeCtrl) slopeCtrl = win.MChart.create(slopeBox, { height: 240 });
            slopeCtrl.setOption({
                legend: { data: wins.map(function (w) { return w + '日'; }), textStyle: { color: '#9aa5b5', fontSize: 10 }, top: 0 },
                grid: { left: 48, right: 10, top: 28, bottom: 26 },
                tooltip: { trigger: 'axis', showContent: false },
                xAxis: { type: 'category', data: dates, axisLabel: { color: '#637083', fontSize: 10 } },
                yAxis: { scale: true, splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } }, axisLabel: { color: '#9aa5b5', fontSize: 10 } },
                series: wins.map(function (w) {
                    var map = {};
                    (seriesMap[String(w)] || []).forEach(function (p) { map[p.date] = p.sector_slope; });
                    return {
                        name: w + '日',
                        type: 'line',
                        showSymbol: false,
                        data: dates.map(function (d) { return map[d] != null ? Number(map[d]) : null; }),
                        lineStyle: { color: colors[w], width: 1.4 }
                    };
                })
            });
        }

        function renderFlow(items) {
            lastFlow = items || [];
            if (!lastFlow.length) {
                win.MUI.renderEmpty(flowChartBox, '暂无板块资金流数据');
                win.MUI.renderEmpty(flowBox, '暂无板块资金流数据');
                return;
            }
            var dates = lastFlow.map(function (r) { return r.trade_date || r.date || ''; });
            var vals = lastFlow.map(function (r) { return r.main_net_inflow != null ? Number(r.main_net_inflow) : 0; });
            if (!flowCtrl) flowCtrl = win.MChart.create(flowChartBox, { height: 220 });
            flowCtrl.setOption({
                grid: { left: 52, right: 10, top: 14, bottom: 26 },
                tooltip: { trigger: 'axis', showContent: false },
                xAxis: { type: 'category', data: dates, axisLabel: { color: '#637083', fontSize: 10 } },
                yAxis: { splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } }, axisLabel: { color: '#9aa5b5', fontSize: 10 } },
                series: [{
                    type: 'bar',
                    data: vals.map(function (v) {
                        return { value: v, itemStyle: { color: v >= 0 ? '#f23645' : '#089981' } };
                    })
                }]
            });
            var vis = foldState.flow ? lastFlow.slice().reverse() : lastFlow.slice().reverse().slice(0, FOLD);
            flowBox.innerHTML = '<div class="m-kv-list">' + vis.map(function (r) {
                var net = r.main_net_inflow != null ? r.main_net_inflow : r.net_inflow;
                return '<div class="m-kv-item"><span class="m-kv-key m-num">' + esc(r.trade_date || r.date || '--') + '</span>' +
                    '<span class="m-kv-val m-num ' + win.MFormat.trendClass(net) + '">主力 ' + win.MFormat.amount(net) + '</span></div>';
            }).join('') + '</div>' + foldBtn('flow', lastFlow.length);
            bindFold(flowBox, function () { renderFlow(lastFlow); });
        }

        function renderGate(row) {
            if (!row) {
                win.MUI.renderEmpty(gateBox, '暂无闸门快照。跑完日终「板块入场闸门」节点后再看。');
                return;
            }
            var ev = row.evidence_json;
            if (typeof ev === 'string') {
                try { ev = JSON.parse(ev); } catch (_) { ev = {}; }
            }
            ev = ev || {};
            var val = ev.valuation || {};
            gateBox.innerHTML =
                '<div class="m-kv-list">' +
                    '<div class="m-kv-item"><span class="m-kv-key">短线</span><span class="m-kv-val">' + esc(row.short_state || '--') + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">中长线</span><span class="m-kv-val">' + esc(kind === 'concept' ? '—' : (row.midlong_state || '未评估')) + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">冲突动作</span><span class="m-kv-val">' + esc(CONFLICT[row.conflict_action] || row.conflict_action || '—') + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">资金阶段</span><span class="m-kv-val">' + esc(STAGE[ev.fund_stage] || ev.fund_stage || '—') + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">走势</span><span class="m-kv-val">' + esc(ev.board_trend_label || '—') + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">板 RS</span><span class="m-kv-val m-num">' + esc(ev.board_rs != null ? ev.board_rs : '—') + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">PE / PB 分位</span><span class="m-kv-val m-num">' + pctile(val.pe_pct) + ' / ' + pctile(val.pb_pct) + '</span></div>' +
                '</div>';
        }

        async function loadDetail() {
            win.MUI.renderSkeleton(rolesBox, 2, 'lines');
            try {
                var q = new URLSearchParams({ board_code_source: source });
                if (name) q.set('board_name', name);
                var res = await win.MApi.get('/api/market/' + boardPath + '/' + encodeURIComponent(displayCode || name) + '/detail?include_roles=true&' + q.toString(), { skipRedirect: true });
                var d = (res && res.data) ? res.data : res;
                if (d && d.board_name) {
                    displayName = d.board_name;
                    displayCode = d.board_code || displayCode;
                    shell.setTitle(displayName, (kind === 'concept' ? '概念板块' : '行业板块') + ' · ' + (displayCode || ''));
                }
                renderQuote(d, { total: d && (d.member_count || d.stock_count), data_source: d && d.board_code_source_label }, []);
                renderRoles(d || {});
            } catch (err) {
                win.MUI.renderError(rolesBox, err.message, loadDetail);
            }
        }

        async function loadSlope() {
            try {
                var res = await win.MApi.get(
                    '/api/market/' + boardPath + '/' + encodeURIComponent(displayCode || name) + '/sector_slope_series?days=60&windows=5,10,20,60,120',
                    { skipRedirect: true }
                );
                renderSlope((res && res.data) ? res.data : res);
            } catch (err) {
                win.MUI.renderError(slopeBox, err.message, loadSlope);
            }
        }

        async function loadFlow() {
            win.MUI.renderSkeleton(flowBox, 2, 'lines');
            try {
                var flowRes = await win.MApi.get(
                    '/api/board_fund_flow/daily?board_code=' + encodeURIComponent(displayCode || code) +
                    '&board_kind=' + encodeURIComponent(kind) +
                    '&board_code_source=' + encodeURIComponent(source) +
                    '&days=20',
                    { skipRedirect: true }
                );
                var flowItems = [];
                if (flowRes) {
                    if (Array.isArray(flowRes.data)) flowItems = flowRes.data;
                    else if (flowRes.data && Array.isArray(flowRes.data.items)) flowItems = flowRes.data.items;
                    else if (flowRes.data && Array.isArray(flowRes.data.series)) flowItems = flowRes.data.series;
                }
                renderFlow(flowItems);
            } catch (err) {
                win.MUI.renderError(flowBox, err.message, loadFlow);
            }
        }

        async function loadGate() {
            win.MUI.renderSkeleton(gateBox, 2, 'lines');
            try {
                var res = await win.MApi.get(
                    '/api/board_gate/daily?board_code=' + encodeURIComponent(displayCode || code) +
                    '&board_kind=' + encodeURIComponent(kind) +
                    '&board_code_source=' + encodeURIComponent(source),
                    { skipRedirect: true }
                );
                renderGate((res && res.data) ? res.data : null);
            } catch (err) {
                win.MUI.renderError(gateBox, err.message, loadGate);
            }
        }

        async function loadPa() {
            win.MUI.renderSkeleton(paBox, 3, 'lines');
            try {
                var bundlePath = kind === 'concept'
                    ? '/api/analysis/concept-index-analysis-bundle?board_code='
                    : '/api/analysis/industry-index-analysis-bundle?board_code=';
                var res = await win.MApi.get(bundlePath + encodeURIComponent(displayCode || code), { skipRedirect: true, timeoutMs: 90000 });
                if (res && res.success === false) throw new Error(res.message || '板块分析失败');
                win.MPaView.render(paBox, (res && res.data) ? res.data : (res || {}), {
                    assetType: kind === 'concept' ? 'concept_index' : 'industry_index',
                    showSectorContrib: false,
                    foldLimit: 5
                });
            } catch (err) {
                var status = err && err.status;
                var msg = String((err && err.message) || '');
                if (status === 401 || status === 403 || /权限|登录/.test(msg)) {
                    paBox.innerHTML = '<div class="m-state-box"><div class="m-state-title">无板块分析权限或未登录</div></div>';
                    return;
                }
                win.MUI.renderError(paBox, err.message, loadPa);
            }
        }

        var memberPage = 1;
        var memberItems = [];
        var memberTotal = 0;
        var memberPageSize = 80;

        function renderMembers() {
            doc.getElementById('mBoardCount').textContent = '共 ' + memberTotal + ' 只';
            if (!memberItems.length) {
                win.MUI.renderEmpty(box, '暂无成分股数据');
                return;
            }
            box.innerHTML = '';
            win.MUI.createBatchList({
                container: box,
                items: memberItems,
                batchSize: 40,
                renderItem: function (s) {
                    var sc = s.code || s.stock_code || '';
                    var sn = s.name || s.stock_name || sc;
                    var price = s.current_price != null ? s.current_price : (s.current != null ? s.current : s.close);
                    var sp = s.change_percent != null ? s.change_percent : s.pct_chg;
                    var a = doc.createElement('a');
                    a.className = 'm-quote-row';
                    a.style.padding = '10px 0';
                    a.style.background = 'transparent';
                    a.href = '/m/stock.html?code=' + encodeURIComponent(sc) + '&name=' + encodeURIComponent(sn);
                    a.innerHTML =
                        '<div style="min-width:0"><div class="m-quote-name">' + esc(sn) + '</div><div class="m-quote-code m-num">' + esc(sc) + '</div></div>' +
                        '<div class="m-quote-mid"><div class="m-quote-price m-num">' + win.MFormat.price(price) + '</div></div>' +
                        '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(sp) + '">' + win.MFormat.pct(sp) + '</div>';
                    return a;
                }
            });
            if (memberItems.length < memberTotal) {
                var more = doc.createElement('button');
                more.type = 'button';
                more.className = 'm-btn m-btn-ghost m-btn-block';
                more.textContent = '加载更多';
                more.addEventListener('click', function () {
                    memberPage += 1;
                    loadMembers(true);
                });
                box.appendChild(more);
            }
        }

        async function loadMembers(append) {
            var q = new URLSearchParams({
                page: String(memberPage),
                page_size: String(memberPageSize),
                board_code_source: source
            });
            if (name) q.set('board_name', name);
            var url = '/api/market/' + boardPath + '/' + encodeURIComponent(code || name) + '/stocks?' + q.toString();
            var res = await win.MApi.get(url, { skipRedirect: true });
            var parsed = unwrapStocks(res);
            var list = parsed.list;
            var meta = parsed.meta || {};
            memberTotal = meta.total != null ? meta.total : (append ? memberItems.length + list.length : list.length);
            memberItems = append ? memberItems.concat(list) : list;
            if (!append) {
                displayName = meta.board_name || name || code;
                displayCode = meta.board_code || code;
                if (displayName) {
                    shell.setTitle(displayName, (kind === 'concept' ? '概念板块' : '行业板块') + ' · ' + (displayCode || ''));
                    doc.getElementById('mBoardHeaderCard').innerHTML =
                        '<div style="font-size:18px;font-weight:700">' + esc(displayName) + '</div>' +
                        '<div style="font-size:12px;color:var(--m-text-muted);margin-top:4px;">代码：' + esc(displayCode || '--') +
                        ' · 来源：' + esc(meta.board_code_source_label || source) + '</div>';
                }
                renderQuote(null, meta, memberItems);
            }
            renderMembers();
        }

        try {
            await loadMembers(false);
        } catch (err) {
            win.MUI.renderError(quoteBox, err.message);
            win.MUI.renderError(box, err.message);
            return;
        }

        loadDetail();
        loadSlope();
        loadFlow();
        loadGate();
        loadPa();
    });
})(window, document);
