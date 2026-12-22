/**
 * 移动端轻量级分析工作台（m/js/analysis.js）
 * 按 Tab 懒加载对应模块接口，避免桌面端 192KB 一次性渲染卡顿
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };
    var currentTab = 'board-analysis';
    var subState = {
        boardKind: 'industry',
        flowKind: 'board',
        flowBoardKind: 'industry',
        flowPeriod: 'day',
        flowView: 'rank',
        rotationKind: 'industry',
        rsMarket: 'CN',
        reviewKind: 'day',
        reviewDate: win.MParse.localDate(),
        reviewDateSynced: false
    };
    var flowChartCtrl = null;

    function disposeFlowChart() {
        if (flowChartCtrl) {
            try { flowChartCtrl.dispose(); } catch (_) {}
            flowChartCtrl = null;
        }
    }

    function toYi(v) {
        var n = Number(v);
        return isFinite(n) ? n / 1e8 : null;
    }

    function chip(active, attr, value, label) {
        return '<button type="button" class="m-chip' + (active ? ' active' : '') + '" ' + attr + '="' + value + '">' + label + '</button>';
    }

    var EXTRA_LABELS = {
        code: '股票代码', stock_code: '股票代码', name: '股票名称', stock_name: '股票名称',
        board_code: '板块代码', board_name: '板块名称', trade_date: '交易日期', date: '日期',
        change_percent: '涨跌幅(%)', pct_chg: '涨跌幅(%)', score: '评分', total_score: '综合评分',
        signal: '信号', role: '角色', reason: '原因', net_inflow: '净流入', amount: '成交额',
        report_date: '报告期', pe: '市盈率', pb: '市净率', roe: '净资产收益率(%)', roa: '资产收益率(%)',
        revenue: '营业收入', profit: '净利润', eps: '每股收益', bps: '每股净资产',
        vol_trillion: '成交额(万亿)', vol_delta_yi: '成交额变化(亿)', above_2t: '成交额是否过2万亿',
        limit_up_count: '涨停家数', cb_count: '连板家数', height: '连板高度',
        prev_cb_return: '昨日连板今日均涨幅(%)', lo_value: '低位涨跌幅(%)', hi_value: '高位涨跌幅(%)',
        sp_value: '高低位差(%)', lo_percentile: '低位百分位', hi_percentile: '高位百分位',
        sp_percentile: '高低差百分位', season: '情绪周期', limit_source: '涨停数据来源',
        sh_gap_to_high20: '上证距20日高点', created_at: '创建时间', updated_at: '更新时间',
        computed_at: '计算时间',
        viewpoint_override: '观点已人工修订', advice_override: '建议已人工修订',
        rs_ratio: 'RS-Ratio', rs_momentum: 'RS-Momentum', quadrant: '轮动象限'
    };

    var QUADRANT_LABELS = {
        leading: '领先', weakening: '转弱', lagging: '落后', improving: '改善', neutral: '中性'
    };

    function labelOf(k) {
        if (EXTRA_LABELS[k]) return EXTRA_LABELS[k];
        if (win.MTraceShell && typeof win.MTraceShell.formatKey === 'function') {
            return win.MTraceShell.formatKey(k);
        }
        return k;
    }

    function formatDrawerVal(v) {
        if (win.MTraceShell && typeof win.MTraceShell.formatVal === 'function') {
            return win.MTraceShell.formatVal(v);
        }
        if (typeof v === 'boolean') return v ? '是' : '否';
        if (typeof v === 'number' && isFinite(v)) {
            return Number.isInteger(v) ? String(v) : Number(v).toFixed(2);
        }
        return String(v);
    }

    function openItemDrawer(title, raw) {
        var entries = Object.entries(raw || {}).filter(function (kv) {
            return kv[1] != null && typeof kv[1] !== 'object';
        }).slice(0, 20);
        win.MDrawer.open({
            title: title || '详细数据',
            content: '<div class="m-kv-list">' + entries.map(function (kv) {
                return '<div class="m-kv-item"><span class="m-kv-key">' + esc(labelOf(kv[0])) + '</span><span class="m-kv-val m-num">' + esc(formatDrawerVal(kv[1])) + '</span></div>';
            }).join('') + '</div>'
        });
    }

    function renderSubBar(html) {
        var el = doc.getElementById('mAnaSubBar');
        if (el) el.innerHTML = html || '';
        return el;
    }

    // 1. 板块信号分析：先列行情板，再按 board_code 调 board-signals（接口必填板代码）
    async function loadBoardAnalysis(box) {
        var sub = renderSubBar(
            '<button type="button" class="m-chip' + (subState.boardKind === 'industry' ? ' active' : '') + '" data-bk="industry">行业板块</button>' +
            '<button type="button" class="m-chip' + (subState.boardKind === 'concept' ? ' active' : '') + '" data-bk="concept">概念板块</button>'
        );
        sub.querySelectorAll('[data-bk]').forEach(function (b) {
            b.addEventListener('click', function () {
                subState.boardKind = b.dataset.bk;
                loadModule('board-analysis');
            });
        });

        win.MUI.renderSkeleton(box, 5, 'cards');
        try {
            var listUrl = subState.boardKind === 'concept'
                ? '/api/market/concept_board/list?board_code_source=tonghuashun'
                : '/api/market/industry_board/list?board_code_source=tonghuashun';
            var res = await win.MApi.get(listUrl, { skipRedirect: true });
            var list = win.MParse.pickList(res);
            if (!list.length) {
                win.MUI.renderEmpty(box, '暂无板块行情列表');
                return;
            }
            list = list.slice().sort(function (a, b) {
                var pa = Number(a.change_percent != null ? a.change_percent : a.pct_chg) || -999;
                var pb = Number(b.change_percent != null ? b.change_percent : b.pct_chg) || -999;
                return pb - pa;
            }).slice(0, 50);

            box.innerHTML = '';
            win.MUI.createBatchList({
                container: box,
                items: list,
                batchSize: 30,
                renderItem: function (b) {
                    var name = b.board_name || b.name || b.board_code || '--';
                    var code = b.board_code || b.code || '';
                    var pct = b.change_percent != null ? b.change_percent : b.pct_chg;
                    var card = doc.createElement('div');
                    card.className = 'm-card';
                    card.innerHTML =
                        '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">' +
                            '<div style="min-width:0"><div style="font-size:15px;font-weight:700" class="m-ellipsis">' + esc(name) + '</div>' +
                            '<div style="font-size:11px;color:var(--m-text-muted);margin-top:4px;" class="m-num">' + esc(code || '--') +
                            (b.leading_stock_name ? (' · 领涨 ' + esc(b.leading_stock_name)) : '') + '</div></div>' +
                            '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(pct) + '">' + win.MFormat.pct(pct) + '</div>' +
                        '</div>' +
                        '<div style="display:flex;gap:8px;margin-top:10px;">' +
                            '<a class="m-chip" style="flex:1" href="/m/board_detail.html?code=' + encodeURIComponent(code) +
                                '&name=' + encodeURIComponent(name) + '&kind=' + encodeURIComponent(subState.boardKind) +
                                '&board_code_source=tonghuashun">板块详情</a>' +
                            '<button type="button" class="m-chip m-ana-signal" style="flex:1">策略信号</button>' +
                        '</div>';
                    card.querySelector('.m-ana-signal').addEventListener('click', function () {
                        openBoardSignalsDrawer(name, code, subState.boardKind);
                    });
                    return card;
                }
            });
        } catch (err) {
            win.MUI.renderError(box, err.message, function () { loadModule('board-analysis'); });
        }
    }

    async function openBoardSignalsDrawer(boardName, boardCode, boardKind) {
        if (!boardCode) {
            if (win.MUI && win.MUI.toast) win.MUI.toast('缺少板块代码');
            return;
        }
        var drawer = win.MDrawer.open({
            title: (boardName || boardCode) + ' · 策略信号',
            content: '<div class="m-state-desc">正在计算板块策略信号…</div>'
        });
        try {
            var q = new URLSearchParams({
                board_kind: boardKind || 'industry',
                board_code: boardCode,
                board_name: boardName || '',
                board_code_source: 'tonghuashun',
                strategies: 'gms,urt,sbbr,rpe'
            });
            var res = await win.MApi.get('/api/analysis/board-signals?' + q.toString(), { skipRedirect: true });
            var data = (res && res.data) ? res.data : res;
            var board = (data && data.board) ? data.board : {};
            var hits = [];
            if (Array.isArray(data && data.hits)) hits = data.hits;
            else if (Array.isArray(data && data.stocks)) hits = data.stocks;
            else if (Array.isArray(data && data.items)) hits = data.items;
            else if (data && data.strategies && typeof data.strategies === 'object') {
                Object.keys(data.strategies).forEach(function (k) {
                    var bucket = data.strategies[k] || {};
                    var items = Array.isArray(bucket.items) ? bucket.items : [];
                    if (!items.length) {
                        hits.push({
                            strategy: k,
                            label: String(k).toUpperCase(),
                            score_display: '命中 ' + (bucket.total != null ? bucket.total : 0),
                            reason: '策略命中合计'
                        });
                        return;
                    }
                    items.slice(0, 12).forEach(function (it) {
                        hits.push(Object.assign({ strategy: k }, it || {}));
                    });
                });
            }

            var html = '<div class="m-kv-list" style="margin-bottom:10px;">' +
                '<div class="m-kv-item"><span class="m-kv-key">板块</span><span class="m-kv-val">' + esc(board.board_name || boardName) + '</span></div>' +
                '<div class="m-kv-item"><span class="m-kv-key">代码</span><span class="m-kv-val m-num">' + esc(board.board_code || boardCode) + '</span></div>' +
                '<div class="m-kv-item"><span class="m-kv-key">成分数</span><span class="m-kv-val m-num">' +
                    esc(board.constituent_count != null ? board.constituent_count : (board.total != null ? board.total : '--')) +
                '</span></div></div>';

            if (!hits.length) {
                html += '<div class="m-state-desc">该板暂无策略命中明细，可进板块详情查看成分股</div>';
            } else {
                html += '<div class="m-kv-list">' + hits.slice(0, 30).map(function (h) {
                    var code = h.code || h.stock_code || h.strategy || '';
                    var name = h.name || h.stock_name || h.label || h.strategy || code;
                    var score = h.score_display || h.score || h.total_score;
                    var signal = h.signal || h.buy_type || h.reason || '';
                    var href = (h.code || h.stock_code)
                        ? ('/m/stock.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name))
                        : '';
                    var inner =
                        '<div style="display:flex;justify-content:space-between;gap:8px;"><div style="font-weight:700">' + esc(name) +
                        (code && code !== name ? (' <span class="m-num" style="font-size:11px;color:var(--m-text-muted)">' + esc(code) + '</span>') : '') +
                        '</div>' + (score != null && score !== '' ? ('<span class="m-badge m-pill-gold m-num">' + esc(score) + '</span>') : '') + '</div>' +
                        (signal ? ('<div style="font-size:12px;color:var(--m-text-muted);margin-top:4px;line-height:1.45;">' + esc(signal) + '</div>') : '');
                    return href
                        ? ('<a class="m-kv-item" href="' + href + '" style="flex-direction:column;align-items:stretch;gap:2px;">' + inner + '</a>')
                        : ('<div class="m-kv-item" style="flex-direction:column;align-items:stretch;gap:2px;">' + inner + '</div>');
                }).join('') + '</div>';
            }

            drawer.setContent(html);
        } catch (err) {
            drawer.setContent('<div class="m-state-desc" style="color:#f23645">' + esc(err.message || '分析失败') + '</div>');
        }
    }

    // 2. 领涨中军
    async function loadLeaderMid(box) {
        var sub = renderSubBar(
            '<button type="button" class="m-chip' + (subState.boardKind === 'industry' ? ' active' : '') + '" data-bk="industry">行业</button>' +
            '<button type="button" class="m-chip' + (subState.boardKind === 'concept' ? ' active' : '') + '" data-bk="concept">概念</button>'
        );
        sub.querySelectorAll('[data-bk]').forEach(function (b) {
            b.addEventListener('click', function () {
                subState.boardKind = b.dataset.bk;
                loadModule('leader-mid');
            });
        });
        win.MUI.renderSkeleton(box, 5, 'cards');
        try {
            var q = new URLSearchParams({
                board_kind: subState.boardKind || 'industry',
                board_code: 'all',
                limit: '60'
            });
            var res = await win.MApi.get('/api/analysis/leader-mid-signals?' + q.toString(), { skipRedirect: true });
            var payload = (res && res.data && !Array.isArray(res.data)) ? res.data : res;
            var list = win.MParse.pickList(payload && payload.items ? payload : res);
            if (!list.length) {
                win.MUI.renderEmpty(box, '暂无领涨中军信号');
                return;
            }
            box.innerHTML = '';
            win.MUI.createBatchList({
                container: box,
                items: list,
                batchSize: 30,
                renderItem: function (s) {
                    var code = s.code || s.stock_code || '';
                    var name = s.name || s.stock_name || code;
                    var pct = s.change_percent != null ? s.change_percent : s.pct_chg;
                    var card = doc.createElement('div');
                    card.className = 'm-card';
                    card.innerHTML =
                        '<a href="/m/stock.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name) + '" style="display:flex;justify-content:space-between;align-items:center;gap:8px;">' +
                            '<div style="min-width:0"><div style="font-size:15px;font-weight:700">' + esc(name) + ' <span class="m-num" style="font-size:12px;color:var(--m-text-muted)">' + esc(code) + '</span></div>' +
                            '<div style="display:flex;gap:6px;margin-top:4px;">' +
                                ((s.board_role_label || s.role) ? '<span class="m-badge m-pill-gold">' + esc(s.board_role_label || s.role) + '</span>' : '') +
                                ((s.board_labels || s.board_name) ? '<span class="m-badge m-pill-blue">' + esc(s.board_labels || s.board_name) + '</span>' : '') +
                            '</div></div>' +
                            '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(pct) + '">' + win.MFormat.pct(pct) + '</div>' +
                        '</a>';
                    return card;
                }
            });
        } catch (err) {
            win.MUI.renderError(box, err.message, function () { loadModule('leader-mid'); });
        }
    }

    function renderRankChart(list) {
        var box = doc.getElementById('mAnaFlowChart');
        if (!box || !win.MChart) return;
        disposeFlowChart();
        flowChartCtrl = win.MChart.create(box, { height: 240, defaultReadout: '主力净流入，单位亿元' });
        var top = list.slice(0, 12);
        var names = top.map(function (it) { return it.board_name || it.name || it.stock_name || it.board_code || it.code || '--'; });
        var values = top.map(function (it) {
            var yi = toYi(win.MParse.netInflow(it));
            return {
                value: yi,
                itemStyle: { color: yi >= 0 ? 'rgba(242,54,69,0.75)' : 'rgba(8,153,129,0.75)' }
            };
        });
        flowChartCtrl.setOption({
            grid: { left: 72, right: 12, top: 12, bottom: 28 },
            tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' }, showContent: false },
            xAxis: { type: 'value', axisLabel: { color: '#9aa5b5', fontSize: 10 }, splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } } },
            yAxis: { type: 'category', data: names.slice().reverse(), axisLabel: { color: '#d9e2ec', fontSize: 10, width: 64, overflow: 'truncate' } },
            series: [{ type: 'bar', data: values.slice().reverse(), barWidth: 12 }]
        });
        flowChartCtrl.setReadout('净流入前 ' + top.length + ' · 单位亿元');
    }

    function renderTrendChart(trend, isBoard) {
        var box = doc.getElementById('mAnaFlowChart');
        if (!box || !win.MChart) return;
        disposeFlowChart();
        flowChartCtrl = win.MChart.create(box, { height: 240, defaultReadout: '按住图表查看净流入' });
        var dates = (trend && trend.dates) || [];
        var agg = trend && trend.aggregate ? trend.aggregate : {};
        var aggSeries = isBoard ? (agg.main_net_inflow || []) : (agg.net_amount || []);
        var series = [{
            name: '合计净流入',
            type: 'line',
            showSymbol: false,
            data: aggSeries.map(toYi),
            lineStyle: { width: 2, color: '#e5b342' }
        }];
        ((trend && trend.top_entities) || []).slice(0, 3).forEach(function (ent, idx) {
            var colors = ['#3b82f6', '#a855f7', '#22d3ee'];
            var raw = isBoard ? (ent.main_net_inflow || []) : (ent.net_amount || []);
            series.push({
                name: ent.board_name || ent.name || ent.board_code || ent.code || ('Top' + (idx + 1)),
                type: 'line',
                showSymbol: false,
                data: raw.map(toYi),
                lineStyle: { width: 1.2, color: colors[idx] }
            });
        });
        flowChartCtrl.setOption({
            grid: { left: 42, right: 10, top: 28, bottom: 28 },
            legend: { top: 0, textStyle: { color: '#9aa5b5', fontSize: 10 } },
            tooltip: { trigger: 'axis', showContent: false },
            xAxis: { type: 'category', data: dates, axisLabel: { color: '#637083', fontSize: 10 } },
            yAxis: { scale: true, axisLabel: { color: '#9aa5b5', fontSize: 10 }, splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } } },
            series: series
        });
        var last = aggSeries.length ? toYi(aggSeries[aggSeries.length - 1]) : null;
        flowChartCtrl.setReadout((trend.start_date || '') + ' 至 ' + (trend.end_date || '') + ' · 最新合计 ' + (last != null ? last.toFixed(2) : '--') + ' 亿');
    }

    // 3. 大盘与资金排行
    async function loadMarketAnalysis(box) {
        var isBoard = subState.flowKind !== 'stock';
        var sub = renderSubBar(
            chip(isBoard, 'data-fk', 'board', '板块资金') +
            chip(!isBoard, 'data-fk', 'stock', '个股资金') +
            (isBoard ? chip(subState.flowBoardKind !== 'concept', 'data-fbk', 'industry', '行业') + chip(subState.flowBoardKind === 'concept', 'data-fbk', 'concept', '概念') : '') +
            chip(subState.flowPeriod === 'day', 'data-fp', 'day', '日') +
            chip(subState.flowPeriod === 'week', 'data-fp', 'week', '周') +
            chip(subState.flowPeriod === 'month', 'data-fp', 'month', '月') +
            chip(subState.flowView !== 'trend', 'data-fv', 'rank', '排行') +
            chip(subState.flowView === 'trend', 'data-fv', 'trend', '趋势')
        );
        sub.querySelectorAll('[data-fk],[data-fbk],[data-fp],[data-fv]').forEach(function (b) {
            b.addEventListener('click', function () {
                if (b.dataset.fk) subState.flowKind = b.dataset.fk;
                if (b.dataset.fbk) subState.flowBoardKind = b.dataset.fbk;
                if (b.dataset.fp) subState.flowPeriod = b.dataset.fp;
                if (b.dataset.fv) subState.flowView = b.dataset.fv;
                loadModule('market-analysis');
            });
        });

        win.MUI.renderSkeleton(box, 5, 'cards');
        try {
            var period = subState.flowPeriod || 'day';
            if (subState.flowView === 'trend') {
                var trendUrl = isBoard
                    ? '/api/board_fund_flow/trend_series?board_kind=' + encodeURIComponent(subState.flowBoardKind || 'industry') +
                        '&period=' + encodeURIComponent(period) + '&board_code_source=tonghuashun&top_n=5'
                    : '/api/stock_fund_flow/trend_series?period=' + encodeURIComponent(period) + '&top_n=5';
                var trendRes = await win.MApi.get(trendUrl, { skipRedirect: true });
                var trend = (trendRes && trendRes.data) ? trendRes.data : trendRes;
                if (!trend || !Array.isArray(trend.dates) || !trend.dates.length) {
                    win.MUI.renderEmpty(box, '暂无资金趋势数据');
                    return;
                }
                box.innerHTML = '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">' +
                    (isBoard ? '板块' : '个股') + '资金趋势</div><div id="mAnaFlowChart"></div></div>';
                renderTrendChart(trend, isBoard);
                return;
            }

            var url = isBoard
                ? '/api/board_fund_flow/rank?board_kind=' + encodeURIComponent(subState.flowBoardKind || 'industry') +
                    '&period=' + encodeURIComponent(period) + '&board_code_source=tonghuashun'
                : '/api/stock_fund_flow/rank?period=' + encodeURIComponent(period) + '&sides=50';
            var res = await win.MApi.get(url, { skipRedirect: true });
            var list = win.MParse.pickList(res);
            if (!list.length) {
                win.MUI.renderEmpty(box, '暂无资金排行数据');
                return;
            }
            list = list.slice().sort(function (a, b) {
                return Number(win.MParse.netInflow(b) || 0) - Number(win.MParse.netInflow(a) || 0);
            });
            box.innerHTML = '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">净流入排行</div><div id="mAnaFlowChart"></div></div>' +
                '<div class="m-card" style="padding:0;overflow:hidden;">' + list.slice(0, 50).map(function (it) {
                var name = it.board_name || it.name || it.stock_name || '--';
                var code = it.board_code || it.code || it.stock_code || '';
                var net = win.MParse.netInflow(it);
                var pct = it.change_percent != null ? it.change_percent : it.pct_chg;
                var href = isBoard
                    ? ('/m/board_detail.html?code=' + encodeURIComponent(code || name) + '&name=' + encodeURIComponent(name) +
                        '&kind=' + encodeURIComponent(subState.flowBoardKind || 'industry') + '&board_code_source=tonghuashun')
                    : ('/m/stock.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name));
                return '<a class="m-quote-row" href="' + href + '">' +
                    '<div style="min-width:0"><div class="m-quote-name">' + esc(name) + '</div><div class="m-quote-code m-num">' + esc(code) +
                    (it.inflow_amount != null ? (' · 流入 ' + win.MFormat.amount(it.inflow_amount)) : '') + '</div></div>' +
                    '<div class="m-quote-mid"><div class="m-num ' + win.MFormat.trendClass(net) + '" style="font-size:13px;font-weight:700">' + win.MFormat.amount(net) + '</div><div class="m-quote-sub">主力净流入</div></div>' +
                    '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(pct) + '">' + win.MFormat.pct(pct) + '</div>' +
                '</a>';
            }).join('') + '</div>';
            renderRankChart(list);
        } catch (err) {
            win.MUI.renderError(box, err.message, function () { loadModule('market-analysis'); });
        }
    }

    // 4. 板块轮动
    async function loadRotation(box) {
        var kind = subState.rotationKind === 'concept' ? 'concept' : 'industry';
        var sub = renderSubBar(
            '<button type="button" class="m-chip' + (kind === 'industry' ? ' active' : '') + '" data-rk="industry">行业板块</button>' +
            '<button type="button" class="m-chip' + (kind === 'concept' ? ' active' : '') + '" data-rk="concept">概念板块</button>'
        );
        sub.querySelectorAll('[data-rk]').forEach(function (b) {
            b.addEventListener('click', function () {
                subState.rotationKind = b.dataset.rk;
                loadModule('rotation');
            });
        });
        win.MUI.renderSkeleton(box, 4, 'cards');
        try {
            var res = await win.MApi.get('/api/market/rotation?window=10&lookback=250&board_kind=' + encodeURIComponent(kind), { skipRedirect: true });
            var payload = (res && res.data && !Array.isArray(res.data)) ? res.data : (res || {});
            var list = Array.isArray(payload.boards) ? payload.boards.slice()
                : ((res && Array.isArray(res.data)) ? res.data : (Array.isArray(res && res.boards) ? res.boards : []));
            if (!list.length) {
                win.MUI.renderEmpty(box, '暂无板块轮动数据', payload.note || '');
                return;
            }
            list.sort(function (a, b) {
                var pa = rotationLastPoint(a);
                var pb = rotationLastPoint(b);
                var ra = Number(pa.rs_ratio);
                var rb = Number(pb.rs_ratio);
                if (!isFinite(ra)) ra = -999;
                if (!isFinite(rb)) rb = -999;
                return rb - ra;
            });
            box.innerHTML = list.slice(0, 40).map(function (b) {
                var name = b.board_name || b.name || '--';
                var code = b.board_code || b.code || name;
                var tip = rotationLastPoint(b);
                var quadKey = tip.quadrant || b.quadrant || b.stage || b.status || '';
                var stage = QUADRANT_LABELS[quadKey] || quadKey;
                var rs = tip.rs_ratio != null ? tip.rs_ratio : b.rs_ratio;
                var mom = tip.rs_momentum != null ? tip.rs_momentum : b.rs_momentum;
                var href = '/m/board_detail.html?code=' + encodeURIComponent(code) +
                    '&name=' + encodeURIComponent(name) + '&kind=' + encodeURIComponent(kind) +
                    '&board_code_source=tonghuashun';
                return '<a class="m-card" href="' + href + '" style="display:flex;justify-content:space-between;align-items:center;gap:10px;">' +
                    '<div style="min-width:0"><div style="font-weight:700" class="m-ellipsis">' + esc(name) + '</div>' +
                    (stage ? '<span class="m-badge m-pill-gold" style="margin-top:4px;">' + esc(stage) + '</span>' : '') +
                    (mom != null ? '<div style="font-size:11px;color:var(--m-text-muted);margin-top:4px;" class="m-num">动量 ' + win.MFormat.price(mom, 2) + '</div>' : '') +
                    '</div>' +
                    '<div class="m-num" style="font-size:16px;font-weight:700;text-align:right;">' +
                        (rs != null ? win.MFormat.price(rs, 2) : '--') +
                        '<div style="font-size:11px;color:var(--m-text-muted);font-weight:500;">RS-Ratio</div>' +
                    '</div>' +
                '</a>';
            }).join('');
        } catch (err) {
            win.MUI.renderError(box, err.message, function () { loadModule('rotation'); });
        }
    }

    function rotationLastPoint(board) {
        if (board && Array.isArray(board.points) && board.points.length) {
            return board.points[board.points.length - 1] || {};
        }
        return board || {};
    }

    function fmtNum(v, digits) {
        if (v == null || v === '') return '';
        if (typeof v === 'boolean') return v ? '是' : '否';
        var n = Number(v);
        if (!isFinite(n)) return String(v);
        if (Number.isInteger(n) && digits == null) return String(n);
        return n.toFixed(digits == null ? 2 : digits);
    }

    function kvRows(pairs) {
        return '<div class="m-kv-list">' + pairs.filter(function (p) { return p[1] != null && p[1] !== ''; }).map(function (p) {
            var val = p[1];
            if (typeof val === 'number' || (typeof val === 'string' && val !== '' && isFinite(Number(val)) && String(val).indexOf('/') === -1)) {
                val = fmtNum(val);
            } else if (typeof val === 'boolean') {
                val = val ? '是' : '否';
            }
            return '<div class="m-kv-item"><span class="m-kv-key">' + esc(p[0]) + '</span><span class="m-kv-val m-num">' + esc(val) + '</span></div>';
        }).join('') + '</div>';
    }

    function textCard(title, text) {
        if (!text) return '';
        return '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">' + esc(title) + '</div><div style="font-size:13px;line-height:1.65;white-space:pre-wrap;">' + esc(text) + '</div></div>';
    }

    function renderDailyReview(d) {
        var rules = d.rules_json || {};
        var env = rules.market_env || {};
        var breadth = env.breadth || {};
        var tape = rules.tape || {};
        var gates = d.hard_gates || {};
        var mainline = d.mainline_json || {};
        var html = '';
        html += textCard('复盘核心结论', d.viewpoint_md || rules.summary || '');
        html += textCard('操作建议', d.advice_md || '');
        html += '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">盘面与广度</div>' + kvRows([
            ['交易日', d.trade_date],
            ['季节', d.season],
            ['盘面', tape.label],
            ['成交额(万亿)', d.vol_trillion],
            ['涨停 / 跌停', (d.limit_up_count != null ? d.limit_up_count : '--') + ' / ' + (breadth.limit_down_count != null ? breadth.limit_down_count : '--')],
            ['上涨 / 下跌 / 平盘', (breadth.up_count != null ? breadth.up_count : '--') + ' / ' + (breadth.down_count != null ? breadth.down_count : '--') + ' / ' + (breadth.flat_count != null ? breadth.flat_count : '--')],
            ['上涨占比', breadth.up_ratio != null ? (Number(breadth.up_ratio) * 100).toFixed(1) + '%' : ''],
            ['阿姆士 TRIN', breadth.trin],
            ['连板 / 高度', (d.cb_count != null ? d.cb_count : '--') + ' / ' + (d.height != null ? d.height : '--')],
            ['昨连板收益%', d.prev_cb_return],
            ['Lo / Hi / Sp', [d.lo_value, d.hi_value, d.sp_value].map(function (v) { return v != null ? fmtNum(v) : '--'; }).join(' / ')]
        ]) + '</div>';
        var gateItems = Array.isArray(gates.items) ? gates.items : [];
        html += '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">硬门槛 ' + esc(gates.rate || ((gates.passed != null && gates.total != null) ? (gates.passed + '/' + gates.total) : '')) + '</div>';
        html += gateItems.length ? kvRows(gateItems.map(function (g) {
            var gateVal = g.value;
            if (typeof gateVal === 'boolean') gateVal = gateVal ? '是' : '否';
            else if (gateVal != null && isFinite(Number(gateVal))) gateVal = fmtNum(gateVal);
            return [(g.name || g.id || '门槛') + (g.standard ? (' · ' + g.standard) : ''), (g.passed ? '达标' : '未达标') + (gateVal != null && gateVal !== '' ? (' · ' + gateVal) : '')];
        })) : '<div class="m-state-desc">暂无硬门槛明细</div>';
        html += '</div>';
        var rows = Array.isArray(mainline.rows) ? mainline.rows.slice(0, 8) : [];
        html += '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">主线</div>' +
            (mainline.summary ? '<p class="m-pa-note">' + esc(mainline.summary) + '</p>' : '') +
            (rows.length ? kvRows(rows.map(function (r) {
                return [r.board_name || r.board_code || '主线', (r.tier_label || '') + (r.today_status ? (' · ' + r.today_status) : '') + (r.hits_10d != null ? (' · 近10日 ' + r.hits_10d) : '')];
            })) : '<div class="m-state-desc">暂无主线明细</div>') + '</div>';
        var startup = mainline.startup;
        var stockStartup = mainline.stock_startup;
        html += '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">启动观察</div>';
        if (!startup && !stockStartup) {
            html += '<div class="m-state-desc">这份复盘还没有启动观察，重算当日复盘后显示。</div>';
        } else {
            if (startup && startup.summary) html += '<p class="m-pa-note">' + esc(startup.summary) + '</p>';
            var srows = (startup && Array.isArray(startup.rows) ? startup.rows : []).slice(0, 8);
            if (srows.length) html += kvRows(srows.map(function (r) {
                return [r.board_name || r.board_code || '板块', (r.stance || '') + (r.signal_label ? (' · ' + r.signal_label) : '')];
            }));
            if (stockStartup && stockStartup.summary) html += '<p class="m-pa-note">' + esc(stockStartup.summary) + '</p>';
            var strows = (stockStartup && Array.isArray(stockStartup.rows) ? stockStartup.rows : []).slice(0, 8);
            if (strows.length) html += kvRows(strows.map(function (r) {
                return [(r.name || r.stock_name || r.code || '个股'), (r.stance || '') + (r.signal_label ? (' · ' + r.signal_label) : '')];
            }));
        }
        html += '</div>';
        return html;
    }

    function renderPeriodReview(d) {
        var html = '';
        html += textCard('区间结论', d.viewpoint_md || d.note || '');
        html += textCard('操作建议', d.advice_md || '');
        html += '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">区间指标</div>' + kvRows([
            ['区间', d.period_key || ''],
            ['日均成交(万亿)', d.vol_avg],
            ['上期日均(万亿)', d.prev_vol_avg],
            ['期末季节', d.end_season],
            ['季节切换', d.season_switches],
            ['季节路径', Array.isArray(d.seasons) ? d.seasons.join(' → ') : '']
        ]) + '</div>';
        var breadth = d.breadth || {};
        var startB = breadth.start || {};
        var endB = breadth.end || {};
        html += '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">区间广度</div>' + kvRows([
            ['日均上涨占比', breadth.avg_up_ratio != null ? (Number(breadth.avg_up_ratio) * 100).toFixed(1) + '%' : ''],
            ['普涨 / 分歧 / 普跌', (breadth.broad_up_days != null ? breadth.broad_up_days : '--') + ' / ' + (breadth.mixed_days != null ? breadth.mixed_days : '--') + ' / ' + (breadth.broad_down_days != null ? breadth.broad_down_days : '--')],
            ['日均 TRIN', breadth.avg_trin],
            ['区间合成 TRIN', breadth.period_trin],
            ['期初上涨占比', startB.up_ratio != null ? (Number(startB.up_ratio) * 100).toFixed(1) + '%' : ''],
            ['期末上涨占比', endB.up_ratio != null ? (Number(endB.up_ratio) * 100).toFixed(1) + '%' : ''],
            ['说明', breadth.gap_note || d.note || '']
        ]) + '</div>';
        var gates = Array.isArray(d.gates) ? d.gates.slice(0, 8) : [];
        if (gates.length) {
            html += '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">硬门槛达标天数</div>' +
                kvRows(gates.map(function (g) {
                    return [g.name || g.id || '门槛', (g.passed_days != null ? g.passed_days : 0) + '/' + (g.total_days != null ? g.total_days : '--')];
                })) + '</div>';
        }
        var lines = Array.isArray(d.mainlines) ? d.mainlines.slice(0, 8) : [];
        html += '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">区间主线</div>' +
            (lines.length ? kvRows(lines.map(function (r) {
                var days = r.hit_days != null ? r.hit_days : r.days;
                return [r.board_name || r.name || r.board_code || '主线', (days != null ? ('上榜 ' + days + ' 日') : '') + (r.tier_label || r.end_label ? (' · ' + (r.tier_label || r.end_label)) : '') + (r.persistent ? ' · 持续' : '')];
            })) : '<div class="m-state-desc">暂无区间主线</div>') + '</div>';
        var startup = d.startup;
        var stockStartup = d.stock_startup;
        if (startup || stockStartup) {
            html += '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">启动观察</div>';
            if (startup && startup.summary) html += '<p class="m-pa-note">' + esc(startup.summary) + '</p>';
            var srows = (startup && Array.isArray(startup.rows) ? startup.rows : []).slice(0, 8);
            if (srows.length) html += kvRows(srows.map(function (r) {
                return [r.board_name || r.board_code || '板块', (r.startup_days != null ? ('启动 ' + r.startup_days + ' 日') : (r.stance || '')) + (r.signal_label ? (' · ' + r.signal_label) : '')];
            }));
            if (stockStartup && stockStartup.summary) html += '<p class="m-pa-note">' + esc(stockStartup.summary) + '</p>';
            var strows = (stockStartup && Array.isArray(stockStartup.rows) ? stockStartup.rows : []).slice(0, 8);
            if (strows.length) html += kvRows(strows.map(function (r) {
                return [(r.name || r.stock_name || r.code || '个股'), (r.startup_days != null ? ('启动 ' + r.startup_days + ' 日') : (r.stance || ''))];
            }));
            html += '</div>';
        }
        return html;
    }

    // 5. 每日 / 周 / 月复盘
    async function loadDailyReview(box) {
        var sub = renderSubBar(
            chip(subState.reviewKind === 'day', 'data-rknd', 'day', '日复盘') +
            chip(subState.reviewKind === 'week', 'data-rknd', 'week', '周复盘') +
            chip(subState.reviewKind === 'month', 'data-rknd', 'month', '月复盘') +
            '<input type="date" id="mReviewDateInput" class="m-date-input" value="' + esc(subState.reviewDate) + '">'
        );
        sub.querySelectorAll('[data-rknd]').forEach(function (b) {
            b.addEventListener('click', function () {
                subState.reviewKind = b.dataset.rknd;
                loadModule('market-review');
            });
        });
        var inp = sub.querySelector('#mReviewDateInput');
        if (inp) {
            inp.addEventListener('change', function () {
                subState.reviewDate = inp.value;
                loadModule('market-review');
            });
        }

        win.MUI.renderSkeleton(box, 4, 'cards');
        try {
            if (!subState.reviewDateSynced) {
                try {
                    var latestRes = await win.MApi.get('/api/market_review/daily?trade_date=' + encodeURIComponent(subState.reviewDate), { skipRedirect: true });
                    var resolved = (latestRes && (latestRes.resolved_trade_date || (latestRes.data && latestRes.data.trade_date))) || '';
                    if (resolved) subState.reviewDate = String(resolved).slice(0, 10);
                    if (inp && subState.reviewDate) inp.value = subState.reviewDate;
                } catch (_) {}
                subState.reviewDateSynced = true;
            }
            if (subState.reviewKind === 'week' || subState.reviewKind === 'month') {
                var pres = await win.MApi.get(
                    '/api/market_review/period?type=' + encodeURIComponent(subState.reviewKind) +
                    '&date=' + encodeURIComponent(subState.reviewDate),
                    { skipRedirect: true }
                );
                var pd = (pres && pres.data) ? pres.data : pres;
                if (!pd || typeof pd !== 'object') {
                    win.MUI.renderEmpty(box, '该区间暂无复盘报告');
                    return;
                }
                box.innerHTML = renderPeriodReview(pd);
                return;
            }
            var res = await win.MApi.get('/api/market_review/daily?trade_date=' + encodeURIComponent(subState.reviewDate), { skipRedirect: true });
            var d = (res && res.data) ? res.data : res;
            if (!d || typeof d !== 'object') {
                win.MUI.renderEmpty(box, '当日暂无复盘报告');
                return;
            }
            var resolvedDay = (res && res.resolved_trade_date) || d.trade_date || subState.reviewDate;
            if (resolvedDay) {
                subState.reviewDate = String(resolvedDay).slice(0, 10);
                if (inp) inp.value = subState.reviewDate;
            }
            var fallbackNote = (res && res.fallback_used)
                ? '<div class="m-card"><div class="m-state-desc">所选日期暂无快照，已显示 ' + esc(subState.reviewDate) + ' 的复盘。</div></div>'
                : '';
            box.innerHTML = fallbackNote + renderDailyReview(d);
        } catch (err) {
            if (err && err.status === 404) {
                win.MUI.renderEmpty(box, subState.reviewKind === 'day' ? '当日暂无复盘报告' : '该区间暂无复盘快照', err.message || '');
                return;
            }
            win.MUI.renderError(box, err.message, function () { loadModule('market-review'); });
        }
    }

    // 6. RS 强度评分
    async function loadRsRating(box) {
        var market = subState.rsMarket === 'HK' ? 'HK' : 'CN';
        var sub = renderSubBar(
            '<button type="button" class="m-chip' + (market === 'CN' ? ' active' : '') + '" data-rm="CN">A股</button>' +
            '<button type="button" class="m-chip' + (market === 'HK' ? ' active' : '') + '" data-rm="HK">港股</button>'
        );
        sub.querySelectorAll('[data-rm]').forEach(function (b) {
            b.addEventListener('click', function () {
                subState.rsMarket = b.dataset.rm;
                loadModule('rs-rating');
            });
        });
        win.MUI.renderSkeleton(box, 5, 'cards');
        try {
            var res = await win.MApi.get('/api/analysis/rs-ratings?market=' + encodeURIComponent(market) + '&page=1&page_size=60', { skipRedirect: true });
            var list = win.MParse.pickList(res);
            if (!list.length) {
                win.MUI.renderEmpty(box, '暂无 RS 强度数据');
                return;
            }
            box.innerHTML = '';
            win.MUI.createBatchList({
                container: box,
                items: list,
                batchSize: 30,
                renderItem: function (s) {
                    var code = s.code || s.stock_code || '';
                    var name = s.name || s.stock_name || code;
                    var rs = s.rs_rating != null ? s.rs_rating : s.score;
                    var href = '/m/stock_rs_trace.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name) +
                        (market === 'HK' ? '&market=hk' : '');
                    var card = doc.createElement('a');
                    card.className = 'm-quote-row';
                    card.href = href;
                    card.innerHTML =
                        '<div style="min-width:0"><div class="m-quote-name">' + esc(name) + '</div><div class="m-quote-code m-num">' + esc(code) + '</div></div>' +
                        '<div class="m-quote-mid"><div class="m-quote-price m-num">' +
                        (s.rs_raw != null ? win.MFormat.price(s.rs_raw, 2) : (s.close != null ? win.MFormat.price(s.close) : win.MFormat.price(s.price))) +
                        '</div>' +
                        (s.strength_label ? ('<div class="m-quote-sub">' + esc(s.strength_label) + '</div>') : '<div class="m-quote-sub">原始强度</div>') + '</div>' +
                        '<div class="m-pct-box m-num m-pill-gold">RS ' + win.MFormat.price(rs, 0) + '</div>';
                    return card;
                }
            });
        } catch (err) {
            win.MUI.renderError(box, err.message, function () { loadModule('rs-rating'); });
        }
    }

    function loadModule(tab) {
        currentTab = tab;
        doc.querySelectorAll('#mAnaTabs [data-tab]').forEach(function (b) {
            b.classList.toggle('active', b.dataset.tab === tab);
        });
        var box = doc.getElementById('mAnaContainer');
        if (!box) return;
        if (tab !== 'market-analysis') disposeFlowChart();
        if (tab === 'board-analysis') return loadBoardAnalysis(box);
        if (tab === 'leader-mid') return loadLeaderMid(box);
        if (tab === 'market-analysis') return loadMarketAnalysis(box);
        if (tab === 'rotation') return loadRotation(box);
        if (tab === 'market-review') return loadDailyReview(box);
        if (tab === 'rs-rating') return loadRsRating(box);
        return loadBoardAnalysis(box);
    }

    doc.addEventListener('DOMContentLoaded', function () {
        var params = new URLSearchParams(win.location.search || '');
        var ch = params.get('channel');
        var tab = params.get('tab');
        // 兼容桌面深链 ?channel=trade&tab=trade-observe / recommend
        if (ch === 'trade' || tab === 'trade-observe' || tab === 'recommend') {
            var targetTab = tab === 'recommend' ? 'recommend' : 'observe';
            win.location.replace('/m/trade.html?tab=' + targetTab);
            return;
        }

        win.MShell.mountPrimary({ activeTab: 'more', title: '分析' });

        doc.querySelectorAll('#mAnaTabs [data-tab]').forEach(function (btn) {
            btn.addEventListener('click', function () { loadModule(btn.dataset.tab); });
        });

        loadModule(tab || 'board-analysis');
    });
})(window, document);
