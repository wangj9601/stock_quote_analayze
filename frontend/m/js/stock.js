/**
 * 移动端个股详情与K线页控制器（m/js/stock.js）
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };

    function renderPlanRiskHtml(plan) {
        if (!plan || typeof plan !== 'object') return '';
        var parts = [];
        var tf = plan.trash_filter && typeof plan.trash_filter === 'object' ? plan.trash_filter : null;
        var ff = plan.fundamental_flags && typeof plan.fundamental_flags === 'object' ? plan.fundamental_flags : null;
        if (tf) {
            var flags = Array.isArray(tf.trash_risk_flags) ? tf.trash_risk_flags : [];
            var flagTxt = flags.map(function (f) { return (f && f.label) || ''; }).filter(Boolean).join('；');
            var cov = tf.trash_data_coverage && typeof tf.trash_data_coverage === 'object' ? tf.trash_data_coverage : {};
            var comp = String(tf.trash_data_completeness || cov.completeness || '').toLowerCase();
            var compLabel = comp === 'full' ? '完整' : comp === 'partial' ? '部分缺失' : comp === 'error' ? '查询降级' : '仅盘面/公告初筛';
            var missing = Array.isArray(cov.missing_items) ? cov.missing_items.filter(Boolean) : [];
            parts.push('<div class="m-pa-note"><strong>垃圾股排雷：</strong>' +
                esc(tf.trash_risk_label || tf.trash_risk_level || '--') +
                ' · 风险分 ' + esc(tf.trash_risk_score != null ? tf.trash_risk_score : '--') +
                ' · 完整度 ' + esc(compLabel) +
                (cov.board_label ? ' · ' + esc(cov.board_label) : '') +
                (tf.trash_hard_blocked ? ' · 命中硬过滤红线' : '') +
                (flagTxt ? '<br>' + esc(flagTxt) : '') +
                (Array.isArray(tf.trash_block_reasons) && tf.trash_block_reasons.length
                    ? '<br>硬过滤红线：' + esc(tf.trash_block_reasons.join('；'))
                    : '') +
                (missing.length ? '<br>缺失项：' + esc(missing.join('、')) : '') +
                '</div>');
        }
        if (ff) {
            var ffFlags = Array.isArray(ff.flags) ? ff.flags : [];
            var ffTxt = ffFlags.map(function (f) { return (f && f.label) || ''; }).filter(Boolean).join('；');
            var fina = ff.fina && typeof ff.fina === 'object' ? ff.fina : null;
            var finaTxt = '';
            if (fina) {
                var bits = [];
                if (fina.end_date) bits.push('报告期 ' + fina.end_date);
                if (fina.roe != null) bits.push('ROE ' + Number(fina.roe).toFixed(1) + '%');
                if (fina.q_profit_yoy != null) bits.push('净利同比 ' + Number(fina.q_profit_yoy).toFixed(1) + '%');
                finaTxt = bits.join(' · ');
            }
            parts.push('<div class="m-pa-note"><strong>基本面排雷：</strong>' +
                esc(ff.risk_label || ff.risk_level || '--') +
                (finaTxt ? ' · ' + esc(finaTxt) : '') +
                (ffTxt ? '<br>' + esc(ffTxt) : '') +
                '</div>');
        }
        return parts.join('');
    }
    var params = new URLSearchParams(win.location.search || '');
    var stockCode = (params.get('code') || params.get('symbol') || '').trim();
    var stockName = (params.get('name') || '').trim();
    var marketParam = (params.get('market') || '').trim().toLowerCase();
    var isHk = marketParam === 'hk' || /^\d{5}$/.test(stockCode) || /\.hk$/i.test(stockCode);

    var state = {
        quote: null,
        period: 'daily',
        adjust: 'qfq',
        mainInd: 'ma',
        subInd: 'vol',
        auctionDate: '',
        deepTab: 'diag',
        klineRows: [],
        klineInd: null,
        minuteRows: [],
        inWatchlist: false,
        chartCtrl: null,
        shell: null,
        deepCache: {},
        bundleData: null,
        deepReq: 0,
        mainForceChart: null,
        marginChart: null,
        newsFilter: ''
    };

    var TRACE_LINKS = [
        { label: 'URT 上升趋势追溯', page: 'stock_urt_trace.html' },
        { label: 'URT 评分明细', page: 'stock_urt_score_detail.html' },
        { label: 'CSB 通道突破追溯', page: 'stock_csb_trace.html' },
        { label: 'CSB 评分明细', page: 'stock_csb_score_detail.html' },
        { label: 'SMC 结构事件追溯', page: 'stock_smc_trace.html' },
        { label: 'SMC 评分明细', page: 'stock_smc_score_detail.html' },
        { label: 'GMS 多维融合追溯', page: 'stock_gms_trace.html' },
        { label: 'GMS 评分明细', page: 'stock_gms_score_detail.html' },
        { label: 'SBBR 做小做底追溯', page: 'stock_sbbr_trace.html' },
        { label: 'SBBR 评分明细', page: 'stock_sbbr_score_detail.html' },
        { label: 'RPE 策略追溯', page: 'stock_rpe_trace.html' },
        { label: 'RPE 评分明细', page: 'stock_rpe_score_detail.html' },
        { label: 'RS 相对强度追溯', page: 'stock_rs_trace.html' },
        { label: 'CUPB 杯柄形态追溯', page: 'stock_cupb_trace.html' },
        { label: 'VSB 三倍量追溯', page: 'stock_vsb_trace.html' },
        { label: '技术指标数据', page: 'indicator_data.html' }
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
        var prevEl = doc.getElementById('mQPrev');
        if (prevEl) prevEl.textContent = win.MFormat.price(q.pre_close != null ? q.pre_close : q.yesterday_close);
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

            var endDate = win.MParse.localDate();
            var startDate = state.period === 'daily' ? '2023-01-01' : '2015-01-01';
            var kUrl = (isHk ? '/api/stock/hk/kline_hist' : '/api/stock/kline_hist') +
                '?code=' + encodeURIComponent(stockCode) +
                '&period=' + encodeURIComponent(state.period) +
                '&start_date=' + startDate +
                '&end_date=' + endDate +
                '&adjust=' + encodeURIComponent(isHk ? '' : state.adjust) +
                '&indicator=macd,kdj,rsi,boll';

            var kRes = await win.MApi.get(kUrl, { skipRedirect: true });
            var rows = (kRes && Array.isArray(kRes.data)) ? kRes.data : [];
            state.klineRows = rows;
            state.klineInd = (win.MKlineInd && rows.length) ? win.MKlineInd.enrich(rows) : null;
            state.chartCtrl.hideLoading();
            if (!rows.length) {
                state.chartCtrl.setReadout('暂无K线数据');
                return;
            }
            renderKlineChart(rows);
            state.chartCtrl.setReadout(formatKlineReadout(rows[rows.length - 1], rows.length - 1));
            var paBox = doc.getElementById('mStockPaBox');
            if (paBox && state.bundleData && win.MPaView && state.deepTab === 'diag') {
                win.MPaView.render(paBox, state.bundleData, {
                    assetType: 'stock',
                    showSectorContrib: false,
                    foldLimit: 5,
                    fallbackCloses: state.klineRows
                });
            }
        } catch (err) {
            state.chartCtrl.hideLoading();
            state.chartCtrl.setReadout('图表加载失败：' + esc(err.message));
        }
    }

    function lineSeries(name, data, color, axis) {
        return {
            name: name,
            type: 'line',
            data: data,
            showSymbol: false,
            xAxisIndex: axis || 0,
            yAxisIndex: axis || 0,
            lineStyle: { width: 1.2, color: color }
        };
    }

    function renderKlineChart(rows) {
        var dates = rows.map(function (r) { return r.date || r.trade_date; });
        var ohlc = rows.map(function (r) { return [Number(r.open), Number(r.close), Number(r.low), Number(r.high)]; });
        var ind = state.klineInd || {};
        var startPct = rows.length > 90 ? Math.max(0, Math.round((1 - 90 / rows.length) * 100)) : 0;
        var series = [
            {
                name: 'K线',
                type: 'candlestick',
                data: ohlc,
                itemStyle: { color: '#f23645', color0: '#089981', borderColor: '#f23645', borderColor0: '#089981' }
            }
        ];
        if (state.mainInd === 'ema') {
            series.push(lineSeries('EMA12', ind.ema12, '#fbbf24'));
            series.push(lineSeries('EMA26', ind.ema26, '#3b82f6'));
        } else if (state.mainInd === 'boll') {
            series.push(lineSeries('BOLL上', ind.boll_upper, '#f59e0b'));
            series.push(lineSeries('BOLL中', ind.boll_mid, '#a855f7'));
            series.push(lineSeries('BOLL下', ind.boll_lower, '#22d3ee'));
        } else {
            series.push(lineSeries('MA5', ind.ma5, '#fbbf24'));
            series.push(lineSeries('MA10', ind.ma10, '#3b82f6'));
            series.push(lineSeries('MA20', ind.ma20, '#a855f7'));
            series.push(lineSeries('MA60', ind.ma60, '#10b981'));
        }

        if (state.subInd === 'macd') {
            series.push({
                name: 'MACD',
                type: 'bar',
                xAxisIndex: 1,
                yAxisIndex: 1,
                data: (ind.macd || []).map(function (v) {
                    var n = Number(v);
                    return { value: isFinite(n) ? n : null, itemStyle: { color: n >= 0 ? 'rgba(242,54,69,0.7)' : 'rgba(8,153,129,0.7)' } };
                })
            });
            series.push(lineSeries('DIF', ind.dif, '#fbbf24', 1));
            series.push(lineSeries('DEA', ind.dea, '#3b82f6', 1));
        } else if (state.subInd === 'kdj') {
            series.push(lineSeries('K', ind.k, '#fbbf24', 1));
            series.push(lineSeries('D', ind.d, '#3b82f6', 1));
            series.push(lineSeries('J', ind.j, '#a855f7', 1));
        } else if (state.subInd === 'rsi') {
            series.push(lineSeries('RSI6', ind.rsi6, '#fbbf24', 1));
            series.push(lineSeries('RSI12', ind.rsi12, '#3b82f6', 1));
            series.push(lineSeries('RSI24', ind.rsi24, '#a855f7', 1));
        } else {
            var kVols = rows.map(function (r) {
                var up = Number(r.close) >= Number(r.open);
                return { value: Number(r.volume || 0), itemStyle: { color: up ? 'rgba(242,54,69,0.65)' : 'rgba(8,153,129,0.65)' } };
            });
            series.push({ name: '成交量', type: 'bar', xAxisIndex: 1, yAxisIndex: 1, data: kVols });
            series.push(lineSeries('MAVOL5', ind.mavol5, '#fbbf24', 1));
            series.push(lineSeries('MAVOL10', ind.mavol10, '#3b82f6', 1));
        }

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
            series: series
        });
    }

    function indText(arr, idx, digits) {
        if (!arr || arr[idx] == null || !isFinite(Number(arr[idx]))) return '--';
        return Number(arr[idx]).toFixed(digits == null ? 2 : digits);
    }

    function formatKlineReadout(r, idx) {
        if (!r) return '';
        var d = r.date || r.trade_date || '';
        var html = '<span>' + esc(d) + '</span>' +
            '<span>开 ' + win.MFormat.price(r.open) + '</span>' +
            '<span>高 ' + win.MFormat.price(r.high) + '</span>' +
            '<span>低 ' + win.MFormat.price(r.low) + '</span>' +
            '<span class="' + win.MFormat.trendClass(Number(r.close) - Number(r.open)) + '">收 ' + win.MFormat.price(r.close) + '</span>';
        var ind = state.klineInd;
        if (!ind || idx == null) return html;
        if (state.mainInd === 'ema') html += '<span>EMA12 ' + indText(ind.ema12, idx) + '</span>';
        else if (state.mainInd === 'boll') html += '<span>BOLL ' + indText(ind.boll_mid, idx) + '</span>';
        else html += '<span>MA5 ' + indText(ind.ma5, idx) + '</span>';
        if (state.subInd === 'macd') html += '<span>DIF ' + indText(ind.dif, idx, 3) + '</span>';
        else if (state.subInd === 'kdj') html += '<span>K ' + indText(ind.k, idx, 1) + '</span>';
        else if (state.subInd === 'rsi') html += '<span>RSI6 ' + indText(ind.rsi6, idx, 1) + '</span>';
        return html;
    }

    function syncIndicatorBars() {
        var mainBar = doc.getElementById('mStockMainIndBar');
        var subBar = doc.getElementById('mStockSubIndBar');
        var hide = state.period === 'minute';
        if (mainBar) mainBar.style.display = hide ? 'none' : '';
        if (subBar) subBar.style.display = hide ? 'none' : '';
    }

    function boardHref(board, kind) {
        var code = board.board_code || '';
        var name = board.board_name || code;
        return '/m/board_detail.html?code=' + encodeURIComponent(code) +
            '&name=' + encodeURIComponent(name) +
            '&kind=' + encodeURIComponent(kind) +
            '&board_code_source=' + encodeURIComponent(board.board_code_source || 'tonghuashun');
    }

    function renderBoardTags(list, kind) {
        return (list || []).map(function (b) {
            var name = b.board_name || b.board_code || '';
            if (!name) return '';
            return '<a class="m-stock-board-tag" href="' + boardHref(b, kind) + '">' + esc(name) + '</a>';
        }).join('');
    }

    async function loadIndustryBoards() {
        var box = doc.getElementById('mStockBoards');
        if (!box || isHk || !stockCode) return;
        try {
            var res = await win.MApi.get(
                '/api/market/stock/' + encodeURIComponent(stockCode) + '/industry_boards?board_code_source=tonghuashun',
                { skipRedirect: true }
            );
            var payload = (res && res.data) ? res.data : res;
            var industry = (payload && payload.industry_boards) || [];
            var concept = (payload && payload.concept_boards) || [];
            if (!industry.length && !concept.length && payload && Array.isArray(payload.boards)) {
                industry = payload.boards.filter(function (b) { return String(b.board_type || '') === 'industry'; });
                concept = payload.boards.filter(function (b) { return String(b.board_type || '') === 'concept'; });
            }
            if (!industry.length && !concept.length) {
                box.hidden = true;
                box.innerHTML = '';
                return;
            }
            var html = '';
            if (industry.length) {
                html += '<div class="m-stock-board-row"><span class="m-stock-board-label">行业</span><div class="m-stock-board-tags">' +
                    renderBoardTags(industry, 'industry') + '</div></div>';
            }
            if (concept.length) {
                html += '<div class="m-stock-board-row"><span class="m-stock-board-label">概念</span><div class="m-stock-board-tags">' +
                    renderBoardTags(concept.slice(0, 8), 'concept') + '</div></div>';
            }
            box.innerHTML = html;
            box.hidden = false;
        } catch (_) {
            box.hidden = true;
        }
    }

    function zoneText(z) {
        if (!z || typeof z !== 'object') return '--';
        if (z.low != null && z.high != null) return win.MFormat.price(z.low) + ' – ' + win.MFormat.price(z.high);
        if (z.price != null) return win.MFormat.price(z.price);
        if (Array.isArray(z.prices) && z.prices.length) return win.MFormat.price(z.prices[0]);
        return '--';
    }

    function strategyRows(strategy) {
        if (!strategy) return [];
        if (win.MParse && typeof win.MParse.multiStrategyRows === 'function') {
            return win.MParse.multiStrategyRows(strategy);
        }
        if (Array.isArray(strategy.results)) return strategy.results;
        return [];
    }

    function isAuthFailure(err) {
        var status = err && err.status;
        var msg = String((err && err.message) || '');
        return status === 401 || status === 403 || /权限|登录/.test(msg);
    }

    function isStaleDeepReq(reqId) {
        return reqId != null && reqId !== state.deepReq;
    }

    async function renderDiagFromBundle(body, reqId) {
        var res;
        function renderPublicDiagFallback(title) {
            if (isStaleDeepReq(reqId)) return;
            body.innerHTML =
                '<div class="m-state-box"><div class="m-state-title">' + esc(title) + '</div>' +
                '<div class="m-state-desc">集合竞价、主力资金流向与两融仍可查看；SMC 与阻力支撑需分析权限。</div></div>' +
                '<div id="mStockAuctionBox" class="m-card" style="padding:12px;margin-bottom:10px;"></div>' +
                '<div id="mStockMainForceBox" class="m-card" style="padding:12px;margin-bottom:10px;"></div>' +
                '<div id="mStockMarginBox" class="m-card" style="padding:12px;margin-bottom:10px;"></div>';
            loadAuctionCard();
            loadMainForceCard();
            loadMarginCard();
        }

        try {
            res = await win.MApi.get('/api/analysis/stock-analysis-bundle?code=' + encodeURIComponent(stockCode) + '&use_realtime=false', { skipRedirect: true, timeoutMs: 90000 });
        } catch (err) {
            if (isStaleDeepReq(reqId)) return;
            if (isAuthFailure(err)) {
                renderPublicDiagFallback('无个股分析权限或未登录');
                return;
            }
            win.MUI.renderError(body, err.message, function () { loadDeepTab('diag'); });
            return;
        }
        if (isStaleDeepReq(reqId)) return;
        if (res && res.success === false) {
            if (isAuthFailure({ status: res.status, message: res.message || res.detail })) {
                renderPublicDiagFallback('无个股分析权限或未登录');
                return;
            }
            win.MUI.renderError(body, res.message || '个股分析失败', function () { loadDeepTab('diag'); });
            return;
        }
        var data = (res && res.data) ? res.data : (res || {});
        state.bundleData = data;

        var tp = data.trade_plan || {};
        var plan = tp.plan || null;
        if (tp.ok !== true) {
            try {
                var fb = await win.MApi.post('/api/analysis/stock-integrated-trade-plan', { code: stockCode, date: data.trade_date || undefined }, { skipRedirect: true });
                var fbData = (fb && fb.data) ? fb.data : fb;
                plan = (fbData && (fbData.plan || fbData)) || plan;
            } catch (fbErr) {
                tp.error = (fbErr && fbErr.message) || tp.error || '综合交易计划回退失败';
            }
        }
        if (isStaleDeepReq(reqId)) return;

        var html = '';
        if (plan && typeof plan === 'object') {
            var st = plan.short_term || {};
            var mt = plan.medium_term || {};
            var notes = Array.isArray(plan.smc_notes) ? plan.smc_notes : [];
            html += '<div class="m-card" style="padding:12px;margin-bottom:10px;">' +
                '<div class="m-card-title" style="margin-bottom:8px;">综合交易计划</div>' +
                '<div class="m-kv-list">' +
                    '<div class="m-kv-item"><span class="m-kv-key">短线立场</span><span class="m-kv-val">' + esc(plan.stance_short_label || st.action_label || '--') + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">中长线立场</span><span class="m-kv-val">' + esc(plan.stance_medium_label || mt.bias_label || '--') + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">主策略</span><span class="m-kv-val">' + esc(plan.primary_strategy_name || plan.primary_strategy || '--') + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">观察区</span><span class="m-kv-val m-num">' + zoneText(st.entry_zone) + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">失效参考</span><span class="m-kv-val m-num">' + zoneText(st.stop_zone) + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">压力/止盈</span><span class="m-kv-val m-num">' + zoneText(st.take_profit) + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">盈亏比</span><span class="m-kv-val m-num">' + (plan.plan_rr != null ? win.MFormat.price(plan.plan_rr) : (plan.structure_rr != null ? win.MFormat.price(plan.structure_rr) : '--')) + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">信心</span><span class="m-kv-val">' + esc(plan.confidence || '--') + '</span></div>' +
                '</div>' +
                (notes.length ? '<div class="m-pa-note">' + notes.map(function (n) { return esc(n); }).join('<br>') + '</div>' : '') +
                renderPlanRiskHtml(plan) +
                '<p class="m-pa-note">' + esc(plan.disclaimer || '规则模板，非投资建议。') + '</p></div>';
        } else {
            html += '<div class="m-card" style="padding:12px;margin-bottom:10px;"><div class="m-card-title">综合交易计划</div><div class="m-state-desc">' + esc((tp && tp.error) || '暂无综合交易计划') + '</div></div>';
        }

        var order = ['rpe', 'sbbr', 'gms', 'urt'];
        var nameMap = { rpe: 'RPE', sbbr: 'SBBR', gms: 'GMS', urt: 'URT' };
        var traceMap = { rpe: 'stock_rpe_trace.html', sbbr: 'stock_sbbr_trace.html', gms: 'stock_gms_trace.html', urt: 'stock_urt_trace.html' };
        var rows = strategyRows(data.strategy);
        var byKey = {};
        rows.forEach(function (r) {
            var sid = String((r && (r.strategy || r.id || r.name)) || '').toLowerCase();
            if (sid) byKey[sid] = r;
        });
        var qs = 'code=' + encodeURIComponent(stockCode) + '&name=' + encodeURIComponent(stockName) + (isHk ? '&market=hk' : '');
        html += '<div class="m-card" style="padding:12px;margin-bottom:10px;"><div class="m-card-title" style="margin-bottom:8px;">四策略</div><div class="m-strategy-grid">' +
            order.map(function (key) {
                var r = byKey[key] || {};
                var hit = r.hit === true || r.is_hit === true || r.status === 'hit';
                var scoreText = r.score_display || (r.score != null ? win.MFormat.price(r.score, 1) : '--');
                return '<a class="m-strategy-card" href="/m/' + traceMap[key] + '?' + qs + '">' +
                    '<div style="display:flex;justify-content:space-between;gap:6px;"><strong>' + nameMap[key] + '</strong>' +
                    '<span class="m-badge ' + (hit ? 'm-pill-gold' : 'm-pill-blue') + '">' + (hit ? '命中' : '未命中') + '</span></div>' +
                    '<div class="m-num" style="margin-top:6px;font-weight:700;">' + esc(scoreText) + '</div>' +
                    '<div style="font-size:12px;color:var(--m-text-muted);margin-top:4px;line-height:1.45;">' + esc(r.reason || r.summary || r.signal || '') + '</div></a>';
            }).join('') + '</div></div>';

        var rs = data.rs || {};
        html += '<div class="m-card" style="padding:12px;margin-bottom:10px;"><div class="m-card-title" style="margin-bottom:8px;">RS Rating</div>';
        if (rs.ok !== true) {
            html += '<div class="m-state-desc">' + esc(rs.error || rs.reason || '相对强度暂不可用') + '</div>';
        } else {
            var rd = rs.data || {};
            html += '<div class="m-rs-hero"><div class="m-rs-score m-num">' + esc(rd.rs_rating != null ? rd.rs_rating : '--') + '</div>' +
                '<div>' + esc(rd.strength_label || '') + '</div></div>' +
                '<div class="m-kv-list">' +
                    '<div class="m-kv-item"><span class="m-kv-key">覆盖率</span><span class="m-kv-val m-num">' + (rd.coverage_ratio != null ? (Number(rd.coverage_ratio) * (Number(rd.coverage_ratio) <= 1 ? 100 : 1)).toFixed(1) + '%' : '--') + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">样本数</span><span class="m-kv-val m-num">' + esc(rd.universe_size != null ? rd.universe_size : '--') + '</span></div>' +
                '</div>' +
                '<div class="m-pa-grid">' +
                    '<div class="m-pa-stat"><span>63日</span><strong class="m-num">' + (rd.roc_63 != null ? win.MFormat.pct(rd.roc_63) : '--') + '</strong></div>' +
                    '<div class="m-pa-stat"><span>126日</span><strong class="m-num">' + (rd.roc_126 != null ? win.MFormat.pct(rd.roc_126) : '--') + '</strong></div>' +
                    '<div class="m-pa-stat"><span>189日</span><strong class="m-num">' + (rd.roc_189 != null ? win.MFormat.pct(rd.roc_189) : '--') + '</strong></div>' +
                    '<div class="m-pa-stat"><span>252日</span><strong class="m-num">' + (rd.roc_252 != null ? win.MFormat.pct(rd.roc_252) : '--') + '</strong></div>' +
                '</div>' +
                '<a class="m-btn m-btn-ghost" style="margin-top:8px;display:inline-flex;" href="/m/stock_rs_trace.html?' + qs + '">RS 追溯</a>';
        }
        html += '</div><div id="mStockPaBox"></div>' +
            '<div id="mStockAuctionBox" class="m-card" style="padding:12px;margin-bottom:10px;"></div>' +
            '<div id="mStockMainForceBox" class="m-card" style="padding:12px;margin-bottom:10px;"></div>' +
            '<div id="mStockMarginBox" class="m-card" style="padding:12px;margin-bottom:10px;"></div>';
        if (isStaleDeepReq(reqId)) return;
        body.innerHTML = html;
        if (win.MPaView) {
            win.MPaView.render(doc.getElementById('mStockPaBox'), data, {
                assetType: 'stock',
                showSectorContrib: false,
                foldLimit: 5,
                fallbackCloses: state.klineRows
            });
        }
        loadAuctionCard(data.auction);
        loadMainForceCard();
        loadMarginCard();
    }

    function fmtAuctionVol(v) {
        var n = Number(v);
        if (!isFinite(n)) return '--';
        if (Math.abs(n) >= 1e4) return (n / 1e4).toFixed(2) + '万手';
        return n.toFixed(0) + '手';
    }

    async function loadAuctionCard(bundleAuction) {
        var box = doc.getElementById('mStockAuctionBox');
        if (!box) return;
        win.MUI.renderSkeleton(box, 3, 'lines');
        var auctionDay = state.auctionDate || '';
        try {
            var data = (!state.auctionDate && bundleAuction && bundleAuction.ok && bundleAuction.data) ? bundleAuction.data : null;
            if (data && data.trade_date) auctionDay = data.trade_date;
            if (!data) {
                if (!auctionDay) {
                    try {
                        var latest = await win.MApi.get('/api/market/auction/list?page=1&page_size=1&stage=final', { skipRedirect: true });
                        auctionDay = (latest && latest.trade_date) || '';
                    } catch (_) {}
                }
                var aq = '/api/market/auction/stock/' + encodeURIComponent(stockCode);
                if (auctionDay) aq += '?date=' + encodeURIComponent(auctionDay);
                var res = await win.MApi.get(aq, { skipRedirect: true });
                data = (res && res.data) ? res.data : null;
                if (data && data.trade_date) auctionDay = data.trade_date;
            }
            var dateBar = '<div class="m-date-filter-row"><label class="m-stock-board-label" for="mStockAuctionDate">竞价日</label>' +
                '<input class="m-date-input" id="mStockAuctionDate" type="date" value="' + esc(auctionDay) + '"></div>';
            if (!data) {
                box.innerHTML = '<div class="m-card-title">集合竞价</div>' + dateBar + '<div class="m-stock-auction-empty"></div>';
                bindAuctionDate(box);
                win.MUI.renderEmpty(box.querySelector('.m-stock-auction-empty'), '暂无集合竞价数据');
                return;
            }
            box.innerHTML =
                '<div class="m-card-title" style="margin-bottom:8px;">集合竞价</div>' +
                dateBar +
                '<div class="m-flow-cards">' +
                    '<div class="m-pa-stat"><span>竞价价格</span><strong class="m-num">' + win.MFormat.price(data.auction_price) + '</strong></div>' +
                    '<div class="m-pa-stat"><span>竞价涨幅</span><strong class="m-num ' + win.MFormat.trendClass(data.auction_pct) + '">' + win.MFormat.pct(data.auction_pct) + '</strong></div>' +
                    '<div class="m-pa-stat"><span>竞价成交量</span><strong class="m-num">' + fmtAuctionVol(data.auction_volume) + '</strong></div>' +
                    '<div class="m-pa-stat"><span>竞价量比</span><strong class="m-num">' + win.MFormat.price(data.auction_volume_ratio) + '</strong></div>' +
                    '<div class="m-pa-stat"><span>未匹配量</span><strong class="m-num">' + fmtAuctionVol(data.auction_unmatched) + '</strong></div>' +
                    '<div class="m-pa-stat"><span>相对昨成交</span><strong class="m-num">' + win.MFormat.pct(data.auction_yesterday_ratio_pct) + '</strong></div>' +
                '</div>' +
                '<p class="m-pa-note">竞价日 ' + esc(data.trade_date || '--') + ' · 阶段 ' + esc(data.auction_phase || data.data_status || '--') + '</p>';
            bindAuctionDate(box);
        } catch (err) {
            box.innerHTML = '<div class="m-card-title">集合竞价</div>' +
                '<div class="m-date-filter-row"><label class="m-stock-board-label" for="mStockAuctionDate">竞价日</label>' +
                '<input class="m-date-input" id="mStockAuctionDate" type="date" value="' + esc(auctionDay || state.auctionDate || '') + '"></div>' +
                '<div class="m-stock-auction-error"></div>';
            bindAuctionDate(box);
            win.MUI.renderError(box.querySelector('.m-stock-auction-error'), err.message, function () { loadAuctionCard(bundleAuction); });
        }
    }

    function bindAuctionDate(box) {
        var input = box && box.querySelector('#mStockAuctionDate');
        if (!input) return;
        input.addEventListener('change', function () {
            state.auctionDate = input.value || '';
            loadAuctionCard(null);
        });
    }

    function hkMainForceMsg(msg) {
        var s = String(msg || '');
        return s.indexOf('主力入场判定一期仅支持 A 股') >= 0 || s.indexOf('仅支持 A 股') >= 0 || s.indexOf('主力分档仅支持 A 股') >= 0;
    }

    function flowNet(r) {
        if (!r) return null;
        if (r.net_amount != null) return r.net_amount;
        if (r.main_net_inflow != null) return r.main_net_inflow;
        if (r.net_inflow != null) return r.net_inflow;
        return r.main_force_net;
    }

    async function loadMainForceCard() {
        var box = doc.getElementById('mStockMainForceBox');
        if (!box) return;
        win.MUI.renderSkeleton(box, 3, 'lines');
        if (isHk) {
            box.innerHTML = '<div class="m-card-title">主力资金流向</div><div class="m-state-desc">主力入场判定一期仅支持 A 股</div>';
            return;
        }
        try {
            var emSeries = [];
            var mfe = (state.bundleData && state.bundleData.main_force_entry && state.bundleData.main_force_entry.data) || null;
            var emRes = await win.MApi.get('/api/stock_fund_flow/em/daily?code=' + encodeURIComponent(stockCode) + '&days=60', { skipRedirect: true }).catch(function (err) {
                if (hkMainForceMsg(err && err.message)) return { success: false, message: err.message };
                throw err;
            });
            if (emRes && emRes.success === false && hkMainForceMsg(emRes.message)) {
                box.innerHTML = '<div class="m-card-title">主力资金流向</div><div class="m-state-desc">' + esc(emRes.message || '主力入场判定一期仅支持 A 股') + '</div>';
                return;
            }
            var emData = emRes && emRes.data;
            if (emData && Array.isArray(emData.series)) emSeries = emData.series;
            else if (Array.isArray(emData)) emSeries = emData;
            if (!mfe) {
                var mfeRes = await win.MApi.get('/api/stock_fund_flow/main_force_entry?code=' + encodeURIComponent(stockCode) + '&days=60', { skipRedirect: true }).catch(function (err) {
                    if (hkMainForceMsg(err && err.message)) return { success: false, message: err.message };
                    return null;
                });
                if (mfeRes && mfeRes.success === false && hkMainForceMsg(mfeRes.message)) {
                    box.innerHTML = '<div class="m-card-title">主力资金流向</div><div class="m-state-desc">' + esc(mfeRes.message) + '</div>';
                    return;
                }
                mfe = mfeRes && mfeRes.data ? mfeRes.data : mfe;
            }
            if (!emSeries.length) {
                win.MUI.renderEmpty(box, '暂无主力资金流向数据');
                return;
            }
            var last = emSeries[emSeries.length - 1] || {};
            var last10 = emSeries.slice(-10);
            var sum10 = last10.reduce(function (acc, r) { return acc + (Number(r.main_net_inflow) || 0); }, 0);
            box.innerHTML =
                '<div class="m-card-title" style="margin-bottom:8px;">主力资金流向</div>' +
                '<div class="m-flow-cards">' +
                    '<div class="m-pa-stat"><span>最新主力</span><strong class="m-num ' + win.MFormat.trendClass(last.main_net_inflow) + '">' + win.MFormat.amount(last.main_net_inflow) + '</strong></div>' +
                    '<div class="m-pa-stat"><span>超大单</span><strong class="m-num ' + win.MFormat.trendClass(last.super_large_net_inflow) + '">' + win.MFormat.amount(last.super_large_net_inflow) + '</strong></div>' +
                    '<div class="m-pa-stat"><span>大单</span><strong class="m-num ' + win.MFormat.trendClass(last.large_net_inflow) + '">' + win.MFormat.amount(last.large_net_inflow) + '</strong></div>' +
                    '<div class="m-pa-stat"><span>近10日主力合计</span><strong class="m-num ' + win.MFormat.trendClass(sum10) + '">' + win.MFormat.amount(sum10) + '</strong></div>' +
                '</div>' +
                (mfe && (mfe.verdict_label || mfe.verdict) ? '<p class="m-pa-note">结论：' + esc(mfe.verdict_label || mfe.verdict) + '</p>' : '') +
                '<div id="mStockMainForceChart"></div>';
            if (state.mainForceChart) {
                try { state.mainForceChart.dispose(); } catch (_) {}
                state.mainForceChart = null;
            }
            var chartBox = doc.getElementById('mStockMainForceChart');
            var ctrl = win.MChart.create(chartBox, { height: 220 });
            state.mainForceChart = ctrl;
            ctrl.setOption({
                legend: { data: ['主力净流入', '大单净流入'], textStyle: { color: '#9aa5b5', fontSize: 10 } },
                grid: { left: 52, right: 10, top: 28, bottom: 26 },
                tooltip: { trigger: 'axis', showContent: false },
                xAxis: { type: 'category', data: emSeries.map(function (r) { return r.trade_date || r.date || ''; }), axisLabel: { color: '#637083', fontSize: 10 } },
                yAxis: { splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } }, axisLabel: { color: '#9aa5b5', fontSize: 10 } },
                series: [
                    { name: '主力净流入', type: 'bar', data: emSeries.map(function (r) {
                        var v = Number(r.main_net_inflow) || 0;
                        return { value: v, itemStyle: { color: v >= 0 ? '#f23645' : '#089981' } };
                    }) },
                    { name: '大单净流入', type: 'line', data: emSeries.map(function (r) { return r.large_net_inflow != null ? Number(r.large_net_inflow) : null; }), showSymbol: false, lineStyle: { color: '#e5b342' } }
                ]
            });
        } catch (err) {
            if (hkMainForceMsg(err.message)) {
                box.innerHTML = '<div class="m-card-title">主力资金流向</div><div class="m-state-desc">主力入场判定一期仅支持 A 股</div>';
                return;
            }
            win.MUI.renderError(box, err.message, loadMainForceCard);
        }
    }

    async function loadMarginCard() {
        var box = doc.getElementById('mStockMarginBox');
        if (!box) return;
        win.MUI.renderSkeleton(box, 3, 'lines');
        var riskMap = { none: '未见踩踏旁证', low: '踩踏风险偏低', mid: '踩踏风险中等', high: '踩踏风险偏高' };
        try {
            var pair = await Promise.all([
                win.MApi.get('/api/stock/' + encodeURIComponent(stockCode) + '/margin', { skipRedirect: true }),
                win.MApi.get('/api/stock/' + encodeURIComponent(stockCode) + '/margin/signal', { skipRedirect: true })
            ]);
            var rows = (pair[0] && Array.isArray(pair[0].data)) ? pair[0].data : [];
            var sig = (pair[1] && pair[1].data) ? pair[1].data : pair[1];
            if (!rows.length && !(sig && sig.available)) {
                win.MUI.renderEmpty(box, '暂无两融数据');
                return;
            }
            var risk = (sig && sig.squeeze_risk) || 'none';
            box.innerHTML =
                '<div class="m-card-title" style="margin-bottom:8px;">两融</div>' +
                '<div class="m-badge m-pill-gold">' + esc((sig && sig.squeeze_label) || riskMap[risk] || riskMap.none) + '</div>' +
                (sig && sig.rzye != null ? '<div class="m-flow-cards" style="margin-top:8px;">' +
                    '<div class="m-pa-stat"><span>融资余额</span><strong class="m-num">' + win.MFormat.amount(sig.rzye) + '</strong></div>' +
                    '<div class="m-pa-stat"><span>融资净买入</span><strong class="m-num ' + win.MFormat.trendClass(sig.rz_net) + '">' + win.MFormat.amount(sig.rz_net) + '</strong></div>' +
                    '<div class="m-pa-stat"><span>拥挤度</span><strong class="m-num">' + (sig.crowding != null ? (Number(sig.crowding) * 100).toFixed(2) + '%' : '--') + '</strong></div>' +
                    '<div class="m-pa-stat"><span>披露日</span><strong class="m-num">' + esc(sig.trade_date || '--') + '</strong></div>' +
                '</div>' : '') +
                (sig && sig.reading ? '<p class="m-pa-note">' + esc(sig.reading) + '</p>' : '') +
                '<div id="mStockMarginChart" style="margin-top:8px;"></div>';
            if (!rows.length) return;
            if (state.marginChart) {
                try { state.marginChart.dispose(); } catch (_) {}
                state.marginChart = null;
            }
            var chartBox = doc.getElementById('mStockMarginChart');
            var ctrl = win.MChart.create(chartBox, { height: 220 });
            state.marginChart = ctrl;
            ctrl.setOption({
                legend: { data: ['融资余额', '融资净买入'], textStyle: { color: '#9aa5b5', fontSize: 10 } },
                grid: { left: 52, right: 44, top: 28, bottom: 26 },
                tooltip: { trigger: 'axis', showContent: false },
                xAxis: { type: 'category', data: rows.map(function (r) { return r.trade_date || ''; }), axisLabel: { color: '#637083', fontSize: 10 } },
                yAxis: [
                    { splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } }, axisLabel: { color: '#9aa5b5', fontSize: 10 } },
                    { splitLine: { show: false }, axisLabel: { color: '#9aa5b5', fontSize: 10 } }
                ],
                series: [
                    { name: '融资余额', type: 'line', data: rows.map(function (r) { return r.rzye; }), showSymbol: false, yAxisIndex: 0, lineStyle: { color: '#3b82f6' } },
                    { name: '融资净买入', type: 'bar', data: rows.map(function (r) { return r.rz_net; }), yAxisIndex: 1, itemStyle: { color: '#e5b342' } }
                ]
            });
        } catch (err) {
            win.MUI.renderError(box, err.message, loadMarginCard);
        }
    }

    async function renderFlowTab(body, reqId) {
        var foldFlow = false;
        var flowChartCtrl = null;
        if (isStaleDeepReq(reqId)) return;
        body.innerHTML =
            '<div id="mStockMainForceBox" class="m-card" style="padding:12px;margin-bottom:10px;"></div>' +
            '<div id="mStockFlowBox" class="m-card" style="padding:12px;margin-bottom:10px;"></div>' +
            '<div id="mStockMarginBox" class="m-card" style="padding:12px;margin-bottom:10px;"></div>';

        async function loadMainForce() {
            return loadMainForceCard();
        }

        async function loadFund() {
            var box = doc.getElementById('mStockFlowBox');
            win.MUI.renderSkeleton(box, 3, 'lines');
            try {
                var fRes = await win.MApi.get('/api/stock_fund_flow/daily?code=' + encodeURIComponent(stockCode) + '&days=20', { skipRedirect: true });
                if (isStaleDeepReq(reqId) || !box) return;
                var fData = (fRes && fRes.data && !Array.isArray(fRes.data)) ? fRes.data : null;
                var series = (fData && Array.isArray(fData.series)) ? fData.series : ((fRes && Array.isArray(fRes.data)) ? fRes.data : []);
                if (!series.length) {
                    win.MUI.renderEmpty(box, '暂无资金流向数据');
                    return;
                }
                var analysis = (fData && fData.analysis && typeof fData.analysis === 'object') ? fData.analysis : {};
                function paint() {
                    var vis = foldFlow ? series.slice().reverse() : series.slice().reverse().slice(0, 5);
                    box.innerHTML =
                        '<div class="m-card-title" style="margin-bottom:8px;">个股资金</div>' +
                        (analysis.net_sum != null ? '<div class="m-kv-list"><div class="m-kv-item"><span class="m-kv-key">区间净流入</span><span class="m-kv-val m-num ' + win.MFormat.trendClass(analysis.net_sum) + '">' + win.MFormat.amount(analysis.net_sum) + '</span></div></div>' : '') +
                        '<div id="mStockFlowChart"></div>' +
                        '<div class="m-kv-list">' + vis.map(function (r) {
                            var net = flowNet(r);
                            var extra = [];
                            if (r.inflow_amount != null) extra.push('流入 ' + win.MFormat.amount(r.inflow_amount));
                            if (r.outflow_amount != null) extra.push('流出 ' + win.MFormat.amount(r.outflow_amount));
                            extra.push('净流入 ' + win.MFormat.amount(net));
                            return '<div class="m-kv-item"><span class="m-kv-key m-num">' + esc(r.trade_date || r.date || '--') +
                                '<div style="font-size:11px;color:var(--m-text-muted);margin-top:2px;">' + extra.join(' · ') + '</div></span>' +
                                '<span class="m-kv-val m-num ' + win.MFormat.trendClass(net) + '">' + win.MFormat.amount(net) + '</span></div>';
                        }).join('') + '</div>' +
                        (series.length > 5 ? '<button type="button" class="m-pa-fold-btn" id="mStockFlowFold">' + (foldFlow ? '收起' : '展开全部') + '</button>' : '');
                    var chartBox = doc.getElementById('mStockFlowChart');
                    if (flowChartCtrl && typeof flowChartCtrl.dispose === 'function') {
                        try { flowChartCtrl.dispose(); } catch (_) {}
                    }
                    flowChartCtrl = win.MChart.create(chartBox, { height: 200 });
                    var ctrl = flowChartCtrl;
                    ctrl.setOption({
                        grid: { left: 52, right: 10, top: 14, bottom: 26 },
                        tooltip: { trigger: 'axis', showContent: false },
                        xAxis: { type: 'category', data: series.map(function (r) { return r.trade_date || r.date || ''; }), axisLabel: { color: '#637083', fontSize: 10 } },
                        yAxis: { splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } }, axisLabel: { color: '#9aa5b5', fontSize: 10 } },
                        series: [{ type: 'bar', data: series.map(function (r) {
                            var v = Number(flowNet(r)) || 0;
                            return { value: v, itemStyle: { color: v >= 0 ? '#f23645' : '#089981' } };
                        }) }]
                    });
                    var foldBtn = doc.getElementById('mStockFlowFold');
                    if (foldBtn) foldBtn.addEventListener('click', function () { foldFlow = !foldFlow; paint(); });
                }
                paint();
            } catch (err) {
                win.MUI.renderError(box, err.message, loadFund);
            }
        }

        async function loadMargin() {
            return loadMarginCard();
        }

        await Promise.all([loadMainForce(), loadFund(), loadMargin()]);
    }

    function newsTypeLabel(t) {
        var s = String(t || '').toLowerCase();
        if (s === 'announcement' || s === 'notice') return '公告';
        if (s === 'research' || s === 'report') return '研报';
        return '新闻';
    }

    function newsPdfUrl(item) {
        var raw = item && (item.url || item.pdf_url || item.link);
        var url = String(raw || '').trim();
        if (!url || !/^https?:\/\//i.test(url)) return '';
        var base = (win.Config && typeof win.Config.getApiUrl === 'function') ? win.Config.getApiUrl('') : '';
        return String(base).replace(/\/+$/, '') + '/api/stock/news/pdf_redirect?url=' + encodeURIComponent(url) +
            '&title=' + encodeURIComponent(item.title || 'PDF文档');
    }

    function openStockNewsDetail(item) {
        if (!item || !win.MDrawer) return;
        var content = item.content || item.summary || item.description || '暂无正文内容';
        var pdf = newsPdfUrl(item);
        win.MDrawer.open({
            title: item.title || '资讯正文',
            full: true,
            content:
                '<div style="font-size:17px;font-weight:700;line-height:1.45;margin-bottom:8px;">' + esc(item.title || '--') + '</div>' +
                '<div style="font-size:12px;color:var(--m-text-muted);margin-bottom:14px;">' +
                    esc([newsTypeLabel(item.type), item.source, item.publish_time || item.date, item.rating].filter(Boolean).join(' · ')) +
                '</div>' +
                (pdf ? '<a class="m-btn m-btn-gold m-btn-block" style="margin-bottom:12px;" href="' + esc(pdf) + '" target="_blank" rel="noopener noreferrer">打开原文</a>' : '') +
                '<div style="font-size:14px;line-height:1.75;color:var(--m-text);white-space:pre-wrap;">' + esc(content) + '</div>'
        });
    }

    async function loadDeepTab(tab) {
        state.deepTab = tab;
        var reqId = (state.deepReq = (state.deepReq || 0) + 1);
        var body = doc.getElementById('mStockDeepBody');
        if (!body) return;
        win.MUI.renderSkeleton(body, 4, 'lines');

        try {
            if (tab === 'diag') {
                await renderDiagFromBundle(body, reqId);
                return;
            }

            if (tab === 'flow') {
                await renderFlowTab(body, reqId);
                return;
            }

            if (tab === 'fin') {
                var finRes = await win.MApi.get('/api/stock/latest_financial?code=' + encodeURIComponent(stockCode), { skipRedirect: true });
                if (isStaleDeepReq(reqId)) return;
                var fin = (finRes && finRes.data) ? finRes.data : finRes;
                if (!fin || typeof fin !== 'object' || !Object.keys(fin).length) {
                    win.MUI.renderEmpty(body, '暂无财务数据');
                    return;
                }
                var finLabels = {
                    report_date: '报告期',
                    pe: '市盈率(PE)',
                    pe_ttm: '市盈率(TTM)',
                    pe_dynamic: '动态市盈率',
                    pb: '市净率(PB)',
                    ps: '市销率(PS)',
                    roe: '净资产收益率(%)',
                    roa: '资产收益率(%)',
                    gross_margin: '毛利率(%)',
                    net_margin: '净利率(%)',
                    debt_ratio: '资产负债率(%)',
                    revenue: '营业收入',
                    revenue_yoy: '营收同比(%)',
                    profit: '净利润',
                    net_profit: '净利润',
                    profit_yoy: '净利同比(%)',
                    operating_cash_flow: '经营现金流',
                    eps: '每股收益',
                    bps: '每股净资产',
                    total_assets: '总资产',
                    total_liabilities: '总负债',
                    total_market_value: '总市值',
                    circulating_market_value: '流通市值'
                };
                var finOrder = [
                    'report_date', 'pe', 'pe_ttm', 'pb', 'roe', 'roa',
                    'gross_margin', 'net_margin', 'debt_ratio',
                    'revenue', 'revenue_yoy', 'profit', 'net_profit', 'profit_yoy',
                    'operating_cash_flow', 'eps', 'bps'
                ];
                var seen = {};
                var entries = [];
                finOrder.forEach(function (k) {
                    if (fin[k] != null && fin[k] !== '') {
                        entries.push([k, fin[k]]);
                        seen[k] = true;
                    }
                });
                Object.keys(fin).forEach(function (k) {
                    if (seen[k] || fin[k] == null || fin[k] === '' || typeof fin[k] === 'object') return;
                    entries.push([k, fin[k]]);
                });
                if (!entries.length) {
                    win.MUI.renderEmpty(body, '暂无财务数据');
                    return;
                }
                if (isStaleDeepReq(reqId)) return;
                body.innerHTML = '<div class="m-kv-list">' + entries.slice(0, 12).map(function (kv) {
                    var key = kv[0];
                    var val = kv[1];
                    var text = val;
                    if (key === 'revenue' || key === 'profit' || key === 'net_profit' || key === 'operating_cash_flow' || key === 'total_assets' || key === 'total_liabilities' || key === 'total_market_value' || key === 'circulating_market_value') {
                        text = win.MFormat.amount(val);
                    } else if (key === 'roe' || key === 'roa' || key === 'gross_margin' || key === 'net_margin' || key === 'debt_ratio' || key === 'revenue_yoy' || key === 'profit_yoy') {
                        text = win.MFormat.price(val, 2) + '%';
                    } else if (key === 'pe' || key === 'pe_ttm' || key === 'pe_dynamic' || key === 'pb' || key === 'ps' || key === 'eps' || key === 'bps') {
                        text = win.MFormat.price(val, 2);
                    }
                    return '<div class="m-kv-item"><span class="m-kv-key">' + esc(finLabels[key] || key) + '</span><span class="m-kv-val m-num">' + esc(text) + '</span></div>';
                }).join('') + '</div>';
                return;
            }

            if (tab === 'news') {
                var nRes = await win.MApi.get(
                    '/api/stock/news/news_combined?symbol=' + encodeURIComponent(stockCode) +
                    '&news_limit=50&announcement_limit=20&research_limit=10',
                    { skipRedirect: true, timeoutMs: 90000 }
                );
                if (isStaleDeepReq(reqId)) return;
                var nList = (nRes && Array.isArray(nRes.data)) ? nRes.data : ((nRes && Array.isArray(nRes.news)) ? nRes.news : []);
                if (!nList.length) {
                    win.MUI.renderEmpty(body, '暂无个股资讯');
                    return;
                }
                var newsFilter = state.newsFilter || '';
                function paintNews() {
                    var shown = nList.filter(function (n) {
                        if (!newsFilter) return true;
                        var t = String(n.type || '').toLowerCase();
                        if (newsFilter === 'announcement') return t === 'announcement' || t === 'notice';
                        if (newsFilter === 'research') return t === 'research' || t === 'report';
                        return t !== 'announcement' && t !== 'notice' && t !== 'research' && t !== 'report';
                    });
                    body.innerHTML =
                        '<div class="m-hscroll" style="margin-bottom:8px;">' +
                            '<button type="button" class="m-chip' + (!newsFilter ? ' active' : '') + '" data-news-filter="">全部</button>' +
                            '<button type="button" class="m-chip' + (newsFilter === 'news' ? ' active' : '') + '" data-news-filter="news">新闻</button>' +
                            '<button type="button" class="m-chip' + (newsFilter === 'announcement' ? ' active' : '') + '" data-news-filter="announcement">公告</button>' +
                            '<button type="button" class="m-chip' + (newsFilter === 'research' ? ' active' : '') + '" data-news-filter="research">研报</button>' +
                        '</div>' +
                        (shown.length ? shown.map(function (n, idx) {
                            return '<button type="button" class="m-kv-item m-stock-news-item" data-news-idx="' + idx + '" style="flex-direction:column;align-items:flex-start;gap:4px;width:100%;text-align:left;background:transparent;border-left:0;border-right:0;border-top:0;padding:10px 0;">' +
                                '<div style="font-size:13px;font-weight:600;color:var(--m-text)">' + esc(n.title || n.news_title || '--') + '</div>' +
                                '<div style="font-size:11px;color:var(--m-text-muted)">' +
                                    esc([newsTypeLabel(n.type), n.publish_time || n.date || '', n.source, n.rating].filter(Boolean).join(' · ')) +
                                '</div>' +
                            '</button>';
                        }).join('') : '<div class="m-state-desc">该分类暂无资讯</div>');
                    body.querySelectorAll('[data-news-filter]').forEach(function (btn) {
                        btn.addEventListener('click', function () {
                            newsFilter = btn.getAttribute('data-news-filter') || '';
                            state.newsFilter = newsFilter;
                            paintNews();
                        });
                    });
                    body.querySelectorAll('[data-news-idx]').forEach(function (btn) {
                        btn.addEventListener('click', function () {
                            var idx = Number(btn.getAttribute('data-news-idx'));
                            openStockNewsDetail(shown[idx]);
                        });
                    });
                }
                paintNews();
            }
        } catch (err) {
            if (isStaleDeepReq(reqId)) return;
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

    function renderWatchlistBtn() {
        var btn = doc.getElementById('mActWatchlist');
        if (!btn) return;
        if (state.inWatchlist) {
            btn.innerHTML = '<span class="m-gold">★</span><span>已自选</span>';
        } else {
            btn.innerHTML = '<span>☆</span><span>加自选</span>';
        }
    }

    async function syncWatchlistState() {
        if (!stockCode || !win.MApi.isLoggedIn()) {
            state.inWatchlist = false;
            renderWatchlistBtn();
            return;
        }
        try {
            var res = await win.MApi.get('/api/watchlist', { skipRedirect: true });
            var list = (res && Array.isArray(res.data)) ? res.data : (Array.isArray(res) ? res : []);
            var hit = list.some(function (it) {
                var c = (it && (it.code || it.stock_code)) || '';
                return String(c).replace(/\.(SH|SZ|BJ)$/i, '') === String(stockCode).replace(/\.(SH|SZ|BJ)$/i, '');
            });
            state.inWatchlist = !!hit;
        } catch (_) {
            state.inWatchlist = false;
        }
        renderWatchlistBtn();
    }

    async function toggleWatchlist() {
        if (!win.MApi.isLoggedIn()) {
            win.MUI.toast('请先登录后管理自选', 'warn');
            win.MApi.redirectToLogin();
            return;
        }
        try {
            if (!state.inWatchlist) {
                await win.MApi.post('/api/watchlist', {
                    stock_code: stockCode,
                    stock_name: stockName || stockCode,
                    group_name: '默认分组'
                });
                state.inWatchlist = true;
                renderWatchlistBtn();
                win.MUI.toast('已加入自选', 'success');
            } else {
                var u = win.MApi.getUserInfo();
                await win.MApi.post('/api/watchlist/delete_by_code', {
                    user_id: u && u.id,
                    stock_code: stockCode
                });
                state.inWatchlist = false;
                renderWatchlistBtn();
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
            height: 300,
            onReadout: function (idx) {
                if (state.period === 'minute') {
                    var m = state.minuteRows[idx];
                    return m ? ('时间 ' + esc(m.time) + ' · 价格 ' + win.MFormat.price(m.price) + ' · 量 ' + win.MFormat.volume(m.volume)) : null;
                }
                return formatKlineReadout(state.klineRows[idx], idx);
            }
        });

        doc.querySelectorAll('#mStockPeriodBar [data-period]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                doc.querySelectorAll('#mStockPeriodBar [data-period]').forEach(function (b) { b.classList.remove('active'); });
                btn.classList.add('active');
                state.period = btn.dataset.period;
                syncIndicatorBars();
                loadChart();
            });
        });

        doc.querySelectorAll('#mStockMainIndBar [data-main-ind]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                doc.querySelectorAll('#mStockMainIndBar [data-main-ind]').forEach(function (b) { b.classList.remove('active'); });
                btn.classList.add('active');
                state.mainInd = btn.dataset.mainInd;
                if (state.klineRows.length) {
                    renderKlineChart(state.klineRows);
                    state.chartCtrl.setReadout(formatKlineReadout(state.klineRows[state.klineRows.length - 1], state.klineRows.length - 1));
                }
            });
        });

        doc.querySelectorAll('#mStockSubIndBar [data-sub-ind]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                doc.querySelectorAll('#mStockSubIndBar [data-sub-ind]').forEach(function (b) { b.classList.remove('active'); });
                btn.classList.add('active');
                state.subInd = btn.dataset.subInd;
                if (state.klineRows.length) {
                    renderKlineChart(state.klineRows);
                    state.chartCtrl.setReadout(formatKlineReadout(state.klineRows[state.klineRows.length - 1], state.klineRows.length - 1));
                }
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
        loadIndustryBoards();
        loadChart();
        loadDeepTab('diag');
        syncWatchlistState();
        syncIndicatorBars();
    });
})(window, document);
