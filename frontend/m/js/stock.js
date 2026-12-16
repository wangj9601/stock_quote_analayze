/**
 * 移动端个股详情与K线页控制器（m/js/stock.js）
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };
    var params = new URLSearchParams(win.location.search || '');
    var stockCode = (params.get('code') || params.get('symbol') || '').trim();
    var stockName = (params.get('name') || '').trim();
    var marketParam = (params.get('market') || '').trim().toLowerCase();
    var isHk = marketParam === 'hk' || /^\d{5}$/.test(stockCode);

    var state = {
        quote: null,
        period: 'daily',
        adjust: 'qfq',
        deepTab: 'diag',
        klineRows: [],
        minuteRows: [],
        inWatchlist: false,
        chartCtrl: null,
        shell: null,
        deepCache: {}
    };

    var TRACE_LINKS = [
        { label: 'URT 上升趋势追溯', page: 'stock_urt_trace.html' },
        { label: 'URT 评分明细', page: 'stock_urt_score_detail.html' },
        { label: 'CSB 通道突破追溯', page: 'stock_csb_trace.html' },
        { label: 'SMC 结构事件追溯', page: 'stock_smc_trace.html' },
        { label: 'GMS 多维融合追溯', page: 'stock_gms_trace.html' },
        { label: 'SBBR 做小做底追溯', page: 'stock_sbbr_trace.html' },
        { label: 'RPE 策略追溯', page: 'stock_rpe_trace.html' },
        { label: 'RS 相对强度追溯', page: 'stock_rs_trace.html' },
        { label: 'CUPB 杯柄形态追溯', page: 'stock_cupb_trace.html' },
        { label: 'VSB 三倍量追溯', page: 'stock_vsb_trace.html' }
    ];

    function renderQuote(q) {
        state.quote = q;
        if (q.name && !stockName) {
            stockName = q.name;
            if (state.shell) state.shell.setTitle(stockName, stockCode + (isHk ? ' · HK' : ' · A股'));
        }
        var price = q.current_price != null ? q.current_price : (q.current != null ? q.current : (q.close != null ? q.close : q.price));
        var chg = q.change_amount != null ? q.change_amount : q.change;
        var pct = q.change_percent != null ? q.change_percent : q.pct_chg;
        var cls = win.MFormat.trendClass(pct);

        var pEl = doc.getElementById('mStockPrice');
        var cEl = doc.getElementById('mStockChange');
        if (pEl) {
            pEl.textContent = win.MFormat.price(price);
            pEl.className = 'm-stock-price-big m-num ' + cls;
        }
        if (cEl) {
            cEl.textContent = win.MFormat.signed(chg) + '   ' + win.MFormat.pct(pct);
            cEl.className = 'm-num ' + cls;
        }
        doc.getElementById('mQOpen').textContent = win.MFormat.price(q.open);
        doc.getElementById('mQHigh').textContent = win.MFormat.price(q.high);
        doc.getElementById('mQLow').textContent = win.MFormat.price(q.low);
        doc.getElementById('mQVol').textContent = win.MFormat.volume(q.volume);
        doc.getElementById('mQAmt').textContent = win.MFormat.amount(q.turnover != null ? q.turnover : q.amount);
        doc.getElementById('mQTurn').textContent = (q.turnover_rate != null || q.rate != null)
            ? (win.MFormat.price(q.turnover_rate != null ? q.turnover_rate : q.rate) + '%')
            : '--';
    }

    async function loadQuote() {
        try {
            var url = isHk
                ? '/api/stock/hk/realtime_quote_by_code?code=' + encodeURIComponent(stockCode)
                : '/api/stock/realtime_quote_by_code?code=' + encodeURIComponent(stockCode);
            var res = await win.MApi.get(url, { skipRedirect: true });
            var q = (res && res.data) ? res.data : res;
            if (q && typeof q === 'object') renderQuote(q);
        } catch (err) {
            win.MUI.toast('行情加载失败：' + err.message, 'error');
        }
    }

    function openMoreQuoteDrawer() {
        var q = state.quote || {};
        var rows = [
            ['昨收', win.MFormat.price(q.pre_close != null ? q.pre_close : q.yesterday_close)],
            ['今开', win.MFormat.price(q.open)],
            ['最高', win.MFormat.price(q.high)],
            ['最低', win.MFormat.price(q.low)],
            ['振幅', q.amplitude != null ? win.MFormat.pct(q.amplitude) : '--'],
            ['量比', q.volume_ratio != null ? win.MFormat.price(q.volume_ratio) : '--'],
            ['市盈率(动)', q.pe_dynamic != null ? win.MFormat.price(q.pe_dynamic) : (q.pe != null ? win.MFormat.price(q.pe) : '--')],
            ['市净率', q.pb != null ? win.MFormat.price(q.pb) : '--'],
            ['总市值', q.total_market_value != null ? win.MFormat.amount(q.total_market_value) : '--'],
            ['流通市值', q.circulating_market_value != null ? win.MFormat.amount(q.circulating_market_value) : '--']
        ];
        win.MDrawer.open({
            title: (stockName || stockCode) + ' 盘口明细',
            content: '<div class="m-kv-list">' + rows.map(function (r) {
                return '<div class="m-kv-item"><span class="m-kv-key">' + r[0] + '</span><span class="m-kv-val m-num">' + esc(r[1]) + '</span></div>';
            }).join('') + '</div>'
        });
    }

    async function loadChart() {
        if (!state.chartCtrl) return;
        state.chartCtrl.showLoading('加载图表中...');
        try {
            if (state.period === 'minute') {
                var mUrl = isHk
                    ? '/api/stock/hk/minute_data_by_code?code=' + encodeURIComponent(stockCode)
                    : '/api/stock/minute_data_by_code?code=' + encodeURIComponent(stockCode);
                var mRes = await win.MApi.get(mUrl, { skipRedirect: true });
                var list = (mRes && Array.isArray(mRes.data)) ? mRes.data : [];
                state.minuteRows = list;
                state.chartCtrl.hideLoading();
                if (!list.length) {
                    state.chartCtrl.setReadout('暂无分时数据');
                    return;
                }
                var times = list.map(function (i) { return i.time; });
                var prices = list.map(function (i) { return Number(i.price); });
                var vols = list.map(function (i) { return Number(i.volume || 0); });
                state.chartCtrl.setOption({
                    grid: [
                        { left: 46, right: 10, top: 14, height: '58%' },
                        { left: 46, right: 10, top: '76%', height: '18%' }
                    ],
                    tooltip: { trigger: 'axis', axisPointer: { type: 'cross' }, showContent: false },
                    xAxis: [
                        { type: 'category', data: times, axisLine: { lineStyle: { color: '#2b3547' } }, axisLabel: { color: '#637083', fontSize: 10 } },
                        { type: 'category', gridIndex: 1, data: times, axisLabel: { show: false }, axisLine: { show: false } }
                    ],
                    yAxis: [
                        { scale: true, splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } }, axisLabel: { color: '#9aa5b5', fontSize: 10 } },
                        { gridIndex: 1, splitNumber: 2, axisLabel: { show: false }, splitLine: { show: false } }
                    ],
                    series: [
                        { type: 'line', data: prices, showSymbol: false, lineStyle: { width: 1.5, color: '#3b82f6' }, areaStyle: { color: 'rgba(59,130,246,0.12)' } },
                        { type: 'bar', xAxisIndex: 1, yAxisIndex: 1, data: vols, itemStyle: { color: 'rgba(229,179,66,0.55)' } }
                    ]
                });
                var last = list[list.length - 1];
                state.chartCtrl.setReadout('时间 ' + esc(last.time) + ' · 价格 ' + win.MFormat.price(last.price) + ' · 量 ' + win.MFormat.volume(last.volume));
                return;
            }

            var endDate = new Date().toISOString().split('T')[0];
            var startDate = state.period === 'daily' ? '2024-01-01' : '2018-01-01';
            var kUrl = (isHk ? '/api/stock/hk/kline_hist' : '/api/stock/kline_hist') +
                '?code=' + encodeURIComponent(stockCode) +
                '&period=' + encodeURIComponent(state.period) +
                '&start_date=' + startDate +
                '&end_date=' + endDate +
                '&adjust=' + encodeURIComponent(state.adjust);

            var kRes = await win.MApi.get(kUrl, { skipRedirect: true });
            var rows = (kRes && Array.isArray(kRes.data)) ? kRes.data : [];
            state.klineRows = rows;
            state.chartCtrl.hideLoading();
            if (!rows.length) {
                state.chartCtrl.setReadout('暂无K线数据');
                return;
            }
            var dates = rows.map(function (r) { return r.date || r.trade_date; });
            var ohlc = rows.map(function (r) { return [Number(r.open), Number(r.close), Number(r.low), Number(r.high)]; });
            var kVols = rows.map(function (r) {
                var up = Number(r.close) >= Number(r.open);
                return { value: Number(r.volume || 0), itemStyle: { color: up ? 'rgba(242,54,69,0.65)' : 'rgba(8,153,129,0.65)' } };
            });
            var startPct = rows.length > 90 ? Math.max(0, Math.round((1 - 90 / rows.length) * 100)) : 0;

            state.chartCtrl.setOption({
                grid: [
                    { left: 48, right: 10, top: 12, height: '58%' },
                    { left: 48, right: 10, top: '75%', height: '18%' }
                ],
                tooltip: { trigger: 'axis', axisPointer: { type: 'cross' }, showContent: false },
                dataZoom: [
                    { type: 'inside', xAxisIndex: [0, 1], start: startPct, end: 100 }
                ],
                xAxis: [
                    { type: 'category', data: dates, axisLine: { lineStyle: { color: '#2b3547' } }, axisLabel: { color: '#637083', fontSize: 10 } },
                    { type: 'category', gridIndex: 1, data: dates, axisLabel: { show: false }, axisLine: { show: false } }
                ],
                yAxis: [
                    { scale: true, splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } }, axisLabel: { color: '#9aa5b5', fontSize: 10 } },
                    { gridIndex: 1, splitNumber: 2, axisLabel: { show: false }, splitLine: { show: false } }
                ],
                series: [
                    {
                        type: 'candlestick',
                        data: ohlc,
                        itemStyle: { color: '#f23645', color0: '#089981', borderColor: '#f23645', borderColor0: '#089981' }
                    },
                    { type: 'bar', xAxisIndex: 1, yAxisIndex: 1, data: kVols }
                ]
            });

            var lastRow = rows[rows.length - 1];
            state.chartCtrl.setReadout(formatKlineReadout(lastRow));
        } catch (err) {
            state.chartCtrl.hideLoading();
            state.chartCtrl.setReadout('图表加载失败：' + esc(err.message));
        }
    }

    function formatKlineReadout(r) {
        if (!r) return '';
        var d = r.date || r.trade_date || '';
        return '<span>' + esc(d) + '</span>' +
            '<span>开 ' + win.MFormat.price(r.open) + '</span>' +
            '<span>高 ' + win.MFormat.price(r.high) + '</span>' +
            '<span>低 ' + win.MFormat.price(r.low) + '</span>' +
            '<span class="' + win.MFormat.trendClass(Number(r.close) - Number(r.open)) + '">收 ' + win.MFormat.price(r.close) + '</span>';
    }

    async function loadDeepTab(tab) {
        state.deepTab = tab;
        var body = doc.getElementById('mStockDeepBody');
        if (!body) return;
        win.MUI.renderSkeleton(body, 4, 'lines');

        try {
            if (tab === 'diag') {
                var [ana, urt] = await Promise.all([
                    win.MApi.get('/api/analysis/stock/' + encodeURIComponent(stockCode), { skipRedirect: true }).catch(function () { return null; }),
                    win.MApi.get('/api/stock/urt-score-detail?code=' + encodeURIComponent(stockCode), { skipRedirect: true }).catch(function () { return null; })
                ]);
                var blocks = [];
                if (urt && (urt.data || urt.score != null)) {
                    var u = urt.data || urt;
                    blocks.push('<div class="m-score-hero"><div><div style="font-size:12px;color:var(--m-text-secondary)">URT 上升趋势综合评分</div><div style="font-size:12px;color:var(--m-text-muted);margin-top:4px;">' + esc(u.signal || u.grade || '可点击下方策略追溯查看详情') + '</div></div><div class="m-score-big m-num">' + win.MFormat.price(u.total_score != null ? u.total_score : u.score, 1) + '</div></div>');
                }
                if (ana && (ana.data || ana.summary || ana.analysis)) {
                    var a = ana.data || ana;
                    var summary = a.summary || a.recommendation || a.conclusion || a.trend || '已获取个股技术面分析数据';
                    blocks.push('<div style="font-size:13px;line-height:1.6;color:var(--m-text);margin-bottom:10px;">' + esc(typeof summary === 'string' ? summary : JSON.stringify(summary)) + '</div>');
                }
                if (!blocks.length) {
                    win.MUI.renderEmpty(body, '暂无诊断摘要', '可点击底部「策略追溯」查看各单策略详细得分');
                } else {
                    body.innerHTML = blocks.join('');
                }
                return;
            }

            if (tab === 'flow') {
                var fRes = await win.MApi.get('/api/stock_fund_flow/daily?code=' + encodeURIComponent(stockCode), { skipRedirect: true });
                var fList = (fRes && Array.isArray(fRes.data)) ? fRes.data.slice(0, 10) : [];
                if (!fList.length) {
                    win.MUI.renderEmpty(body, '暂无资金流向数据');
                    return;
                }
                body.innerHTML = '<div class="m-kv-list">' + fList.map(function (r) {
                    var net = r.main_net_inflow != null ? r.main_net_inflow : (r.net_inflow != null ? r.net_inflow : r.main_force_net);
                    return '<div class="m-kv-item"><span class="m-kv-key m-num">' + esc(r.date || r.trade_date || '--') + '</span>' +
                        '<span class="m-kv-val m-num ' + win.MFormat.trendClass(net) + '">主力 ' + win.MFormat.amount(net) + '</span></div>';
                }).join('') + '</div>';
                return;
            }

            if (tab === 'fin') {
                var finRes = await win.MApi.get('/api/stock/latest_financial?code=' + encodeURIComponent(stockCode), { skipRedirect: true });
                var fin = (finRes && finRes.data) ? finRes.data : finRes;
                if (!fin || typeof fin !== 'object' || !Object.keys(fin).length) {
                    win.MUI.renderEmpty(body, '暂无财务数据');
                    return;
                }
                var entries = Object.entries(fin).filter(function (kv) { return kv[1] != null && kv[1] !== ''; }).slice(0, 12);
                body.innerHTML = '<div class="m-kv-list">' + entries.map(function (kv) {
                    return '<div class="m-kv-item"><span class="m-kv-key">' + esc(kv[0]) + '</span><span class="m-kv-val m-num">' + esc(kv[1]) + '</span></div>';
                }).join('') + '</div>';
                return;
            }

            if (tab === 'news') {
                var nRes = await win.MApi.get('/api/stock/news/news_combined?symbol=' + encodeURIComponent(stockCode) + '&news_limit=10', { skipRedirect: true });
                var nList = (nRes && Array.isArray(nRes.data)) ? nRes.data : ((nRes && Array.isArray(nRes.news)) ? nRes.news : []);
                if (!nList.length) {
                    win.MUI.renderEmpty(body, '暂无个股资讯');
                    return;
                }
                body.innerHTML = nList.slice(0, 12).map(function (n) {
                    return '<div class="m-kv-item" style="flex-direction:column;gap:4px;">' +
                        '<div style="font-size:13px;font-weight:600;color:var(--m-text)">' + esc(n.title || n.news_title || '--') + '</div>' +
                        '<div style="font-size:11px;color:var(--m-text-muted)">' + esc((n.publish_time || n.date || '') + (n.source ? ' · ' + n.source : '')) + '</div>' +
                    '</div>';
                }).join('');
            }
        } catch (err) {
            win.MUI.renderError(body, err.message, function () { loadDeepTab(tab); });
        }
    }

    function openTraceDrawer() {
        var qs = 'code=' + encodeURIComponent(stockCode) + '&name=' + encodeURIComponent(stockName) + (isHk ? '&market=hk' : '');
        win.MDrawer.open({
            title: '选择策略追溯 / 评分详情',
            content: '<div class="m-grid-2">' + TRACE_LINKS.map(function (t) {
                return '<a class="m-btn m-btn-ghost" style="font-size:12px;padding:0 10px;" href="/m/' + t.page + '?' + qs + '">' + esc(t.label) + '</a>';
            }).join('') + '</div>'
        });
    }

    async function toggleWatchlist() {
        if (!win.MApi.isLoggedIn()) {
            win.MUI.toast('请先登录后管理自选', 'warn');
            win.MApi.redirectToLogin();
            return;
        }
        var btn = doc.getElementById('mActWatchlist');
        try {
            if (!state.inWatchlist) {
                await win.MApi.post('/api/watchlist', {
                    stock_code: stockCode,
                    stock_name: stockName || stockCode,
                    group_name: '默认分组'
                });
                state.inWatchlist = true;
                if (btn) btn.innerHTML = '<span class="m-gold">★</span><span>已自选</span>';
                win.MUI.toast('已加入自选', 'success');
            } else {
                var u = win.MApi.getUserInfo();
                await win.MApi.post('/api/watchlist/delete_by_code', {
                    user_id: u && u.id,
                    stock_code: stockCode
                });
                state.inWatchlist = false;
                if (btn) btn.innerHTML = '<span>☆</span><span>加自选</span>';
                win.MUI.toast('已移出自选', 'info');
            }
        } catch (err) {
            win.MUI.toast('操作失败：' + err.message, 'error');
        }
    }

    doc.addEventListener('DOMContentLoaded', function () {
        if (!stockCode) {
            state.shell = win.MShell.mountSecondary({ title: '个股详情', subtitle: '未指定股票代码' });
            win.MUI.renderEmpty(doc.querySelector('main'), '缺少股票代码参数', '请点击右上角搜股选择标的');
            return;
        }

        state.shell = win.MShell.mountSecondary({
            title: stockName || stockCode,
            subtitle: stockCode + (isHk ? ' · HK' : ' · A股')
        });

        var qs = 'code=' + encodeURIComponent(stockCode) + '&name=' + encodeURIComponent(stockName) + (isHk ? '&market=hk' : '');
        doc.getElementById('mActHistory').href = '/m/stock_history.html?' + qs;
        doc.getElementById('mActPlan').href = '/m/trade.html?' + qs;
        doc.getElementById('mActTrace').addEventListener('click', openTraceDrawer);
        doc.getElementById('mActWatchlist').addEventListener('click', toggleWatchlist);
        doc.getElementById('mStockMoreQuoteBtn').addEventListener('click', openMoreQuoteDrawer);

        state.chartCtrl = win.MChart.create(doc.getElementById('mStockChartBox'), {
            height: 270,
            onReadout: function (idx) {
                if (state.period === 'minute') {
                    var m = state.minuteRows[idx];
                    return m ? ('时间 ' + esc(m.time) + ' · 价格 ' + win.MFormat.price(m.price) + ' · 量 ' + win.MFormat.volume(m.volume)) : null;
                }
                return formatKlineReadout(state.klineRows[idx]);
            }
        });

        doc.querySelectorAll('#mStockPeriodBar [data-period]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                doc.querySelectorAll('#mStockPeriodBar [data-period]').forEach(function (b) { b.classList.remove('active'); });
                btn.classList.add('active');
                state.period = btn.dataset.period;
                loadChart();
            });
        });

        doc.getElementById('mStockAdjustBtn').addEventListener('click', function (e) {
            state.adjust = state.adjust === 'qfq' ? 'none' : 'qfq';
            e.currentTarget.textContent = state.adjust === 'qfq' ? '前复权' : '不复权';
            if (state.period !== 'minute') loadChart();
        });

        doc.querySelectorAll('#mStockDeepTabs [data-dtab]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                doc.querySelectorAll('#mStockDeepTabs [data-dtab]').forEach(function (b) { b.classList.remove('active'); });
                btn.classList.add('active');
                loadDeepTab(btn.dataset.dtab);
            });
        });

        loadQuote();
        loadChart();
        loadDeepTab('diag');
    });
})(window, document);
