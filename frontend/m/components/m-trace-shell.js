/**
 * 10 个策略追溯/评分详情页的统一移动端渲染框架（m-trace-shell.js）
 * 统一结构：
 * 1. 二级返回顶栏（名称/代码 + 策略徽章 + 直达个股详情）
 * 2. 回溯周期选择条
 * 3. 结论摘要卡（综合分 / 信号状态 / 命中标签）
 * 4. 核心指标走势图（m-chart.js）
 * 5. 分项/逐日评分卡片流（点击弹出 m-drawer 查看完整原始因子）
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };

    function extractRows(res) {
        if (!res) return [];
        if (Array.isArray(res)) return res;
        if (Array.isArray(res.data)) return res.data;
        if (res.data && Array.isArray(res.data.history)) return res.data.history;
        if (res.data && Array.isArray(res.data.items)) return res.data.items;
        if (res.data && Array.isArray(res.data.signals)) return res.data.signals;
        if (res.data && Array.isArray(res.data.rows)) return res.data.rows;
        if (res.data && Array.isArray(res.data.records)) return res.data.records;
        if (Array.isArray(res.history)) return res.history;
        if (Array.isArray(res.items)) return res.items;
        if (Array.isArray(res.signals)) return res.signals;
        if (Array.isArray(res.rows)) return res.rows;
        return [];
    }

    function pickScore(obj) {
        if (!obj || typeof obj !== 'object') return null;
        var keys = ['total_score', 'score', 'composite_score', 'rs_rating', 'final_score', 'grade_score'];
        for (var i = 0; i < keys.length; i++) {
            if (obj[keys[i]] != null && isFinite(Number(obj[keys[i]]))) return Number(obj[keys[i]]);
        }
        return null;
    }

    function pickSignal(obj) {
        if (!obj || typeof obj !== 'object') return '';
        return obj.signal || obj.signal_label || obj.grade || obj.action || obj.event_type || obj.stage || obj.status || '';
    }

    var FIELD_LABELS = {
        code: '股票代码',
        stock_code: '股票代码',
        name: '股票名称',
        stock_name: '股票名称',
        trade_date: '交易日期',
        date: '日期',
        signal_date: '信号日期',
        asof_date: '基准日',
        search_date: '筛选日期',
        open: '开盘价',
        high: '最高价',
        low: '最低价',
        close: '收盘价',
        price: '现价',
        current_price: '现价',
        change: '涨跌额',
        change_percent: '涨跌幅(%)',
        pct_chg: '涨跌幅(%)',
        volume: '成交量',
        amount: '成交额',
        turnover: '成交额',
        turnover_rate: '换手率(%)',
        volume_ratio: '量比',
        total_score: '综合评分',
        score: '评分',
        composite_score: '综合分',
        final_score: '最终评分',
        grade_score: '评级分',
        rs_rating: 'RS 强度评级',
        signal: '信号',
        signal_type: '信号类型',
        signal_label: '信号标签',
        grade: '评级',
        stage: '阶段',
        status: '状态',
        action: '建议动作',
        entry_signal: '入场信号',
        buy_signal: '买点信号',
        buy_type: '买点类型',
        z_score: 'Z-Score 偏离度',
        nearest_support: '最近支撑位',
        nearest_resistance: '最近阻力位',
        stop_loss: '止损参考价',
        target_price: '目标参考价',
        structure_valid: '结构有效',
        liquidity_ok: '流动性达标',
        sector_name: '所属板块',
        board_name: '所属板块',
        reason: '触发原因',
        note: '备注',
        summary: '结论摘要',
        event_type: '事件类型',
        structure_type: '结构类型',
        liquidity_score: '流动性评分',
        swing_high: '摆动高点',
        swing_low: '摆动低点',
        bos: '结构突破(BOS)',
        choch: '结构转换(CHOCH)',
        fvg: '公允价值缺口(FVG)',
        ob: '订单块(OB)',
        bias: '乖离率',
        ma5: 'MA5',
        ma10: 'MA10',
        ma20: 'MA20',
        ma30: 'MA30',
        ma60: 'MA60',
        ma120: 'MA120',
        ma200: 'MA200',
        dif: 'DIF',
        dea: 'DEA',
        macd: 'MACD柱',
        k: 'KDJ-K',
        d: 'KDJ-D',
        j: 'KDJ-J',
        rsi6: 'RSI6',
        rsi12: 'RSI12',
        rsi24: 'RSI24',
        upper: '布林上轨',
        mid: '布林中轨',
        lower: '布林下轨',
        mavol5: '成交量MA5',
        mavol10: '成交量MA10',
        mavol20: '成交量MA20',
        mavol30: '成交量MA30',
        mavol60: '成交量MA60',
        pattern: '形态',
        horizon: '持仓周期',
        strategy: '策略',
        strategy_code: '策略代码',
        strategy_name: '策略名称',
        market_type: '市场类型',
        rs_rating_20: 'RS20',
        rs_rating_60: 'RS60',
        rs_rating_120: 'RS120',
        support: '支撑位',
        resistance: '阻力位',
        atr: 'ATR',
        risk_reward: '盈亏比',
        hit_count: '命中次数',
        consecutive_days: '连续天数',
        volume_shrink_ratio: '缩量比',
        breakout_pct: '突破幅度(%)',
        cup_depth: '杯深(%)',
        handle_depth: '柄深(%)',
        channel_upper: '通道上轨',
        channel_lower: '通道下轨',
        channel_mid: '通道中轨',
        relative_strength: '相对强度',
        peer_avg_pct: '同行均涨幅(%)',
        factor: '因子名',
        factor_value: '因子值',
        weight: '权重',
        contribution: '贡献分'
    };

    function formatKey(k) {
        if (!k) return '';
        if (FIELD_LABELS[k]) return FIELD_LABELS[k];
        // 常见 snake_case 兜底：去掉无意义前后缀，保留可读性
        return String(k)
            .replace(/_/g, ' ')
            .replace(/\bma(\d+)\b/gi, 'MA$1')
            .replace(/\brsi(\d+)\b/gi, 'RSI$1')
            .replace(/\bmavol(\d+)\b/gi, '成交量MA$1');
    }

    function formatVal(v) {
        if (typeof v === 'boolean') return v ? '是' : '否';
        if (typeof v === 'number' && isFinite(v)) {
            return Number.isInteger(v) ? String(v) : v.toFixed(2);
        }
        return String(v);
    }

    function calcDateRange(days) {
        var end = new Date();
        var start = new Date(end.getTime() - (Number(days) || 90) * 86400000);
        return {
            start: start.toISOString().split('T')[0],
            end: end.toISOString().split('T')[0]
        };
    }

    function openFactorDrawer(title, raw) {
        var entries = Object.entries(raw || {}).filter(function (kv) {
            return kv[1] != null && typeof kv[1] !== 'object';
        });
        win.MDrawer.open({
            title: title || '原始因子明细',
            content: entries.length
                ? '<div class="m-kv-list">' + entries.map(function (kv) {
                    return '<div class="m-kv-item"><span class="m-kv-key">' + esc(formatKey(kv[0])) + '</span><span class="m-kv-val m-num">' + esc(formatVal(kv[1])) + '</span></div>';
                }).join('') + '</div>'
                : '<div class="m-state-desc">无更多原始字段</div>'
        });
    }

    function mount(cfg) {
        var params = new URLSearchParams(win.location.search || '');
        var code = (params.get('code') || params.get('symbol') || '').trim();
        var name = (params.get('name') || '').trim();
        var days = Number(params.get('days') || cfg.defaultDays || 90);

        var stockHref = code ? ('/m/stock.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name)) : '/m/index.html';
        win.MShell.mountSecondary({
            title: (name || code || cfg.strategyName),
            subtitle: [code, cfg.strategyName].filter(Boolean).join(' · '),
            actionsHtml: code ? '<a class="m-topbar-icon-btn" href="' + stockHref + '" aria-label="看个股" style="font-size:12px;padding:0 8px;">个股</a>' : ''
        });

        var main = doc.getElementById('mTraceMain');
        if (!main) return;
        if (!code) {
            win.MUI.renderEmpty(main, '缺少股票代码参数', '请从个股详情或选股结果进入「' + cfg.strategyName + '」');
            return;
        }

        main.innerHTML =
            (cfg.hideRange ? '' :
                '<div class="m-hscroll" id="mTraceRangeBar" style="margin-bottom:10px;">' +
                    [30, 60, 90, 180].map(function (d) {
                        return '<button type="button" class="m-chip' + (d === days ? ' active' : '') + '" data-days="' + d + '">近' + d + '日</button>';
                    }).join('') +
                '</div>') +
            '<section id="mTraceHero"></section>' +
            '<section id="mTraceChartWrap" style="margin-bottom:12px;"></section>' +
            '<section class="m-card"><div class="m-card-header"><div class="m-card-title">逐日 / 分项评分明细</div><span id="mTraceCount" style="font-size:12px;color:var(--m-text-muted)"></span></div><div id="mTraceList"></div></section>';

        var chartCtrl = null;
        var batchCtrl = null;

        async function load() {
            var heroEl = doc.getElementById('mTraceHero');
            var chartWrap = doc.getElementById('mTraceChartWrap');
            var listEl = doc.getElementById('mTraceList');
            var countEl = doc.getElementById('mTraceCount');

            win.MUI.renderSkeleton(heroEl, 1, 'cards');
            win.MUI.renderSkeleton(listEl, 4, 'lines');

            try {
                var range = calcDateRange(days);
                var url = cfg.buildUrl(code, days, range);
                var res = await win.MApi.get(url, { skipRedirect: true, timeoutMs: 40000 });
                var rows = extractRows(res);
                var summaryObj = (res && res.summary) || (res && res.data && !Array.isArray(res.data) ? res.data : (rows[0] || res || {}));

                var heroScore = pickScore(summaryObj);
                var heroSignal = pickSignal(summaryObj);
                var hitDate = summaryObj.trade_date || summaryObj.date || summaryObj.signal_date || '';

                heroEl.innerHTML =
                    '<div class="m-score-hero">' +
                        '<div style="min-width:0;flex:1;">' +
                            '<div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">' +
                                '<span class="m-badge m-pill-gold">' + esc(cfg.strategyName) + '</span>' +
                                (heroSignal ? '<span class="m-badge m-pill-blue">' + esc(heroSignal) + '</span>' : '') +
                            '</div>' +
                            '<div style="font-size:12px;color:var(--m-text-secondary);margin-top:6px;">' +
                                esc(hitDate ? ('最新回溯日：' + hitDate) : ('标的：' + (name || code))) +
                            '</div>' +
                        '</div>' +
                        '<div style="text-align:right;flex-shrink:0;">' +
                            '<div class="m-score-big m-num">' + (heroScore != null ? win.MFormat.price(heroScore, 1) : '--') + '</div>' +
                            '<div style="font-size:11px;color:var(--m-text-muted)">综合评分</div>' +
                        '</div>' +
                    '</div>';

                // 渲染走势图（当有时间序列时）
                if (rows.length >= 2 && win.echarts) {
                    var ordered = rows.slice().reverse();
                    var dates = ordered.map(function (r) { return r.trade_date || r.date || r.signal_date || ''; });
                    var scores = ordered.map(function (r) { return pickScore(r); });
                    var closes = ordered.map(function (r) {
                        var c = r.close != null ? r.close : r.price;
                        return c != null ? Number(c) : null;
                    });
                    var hasScore = scores.some(function (v) { return v != null; });
                    var hasClose = closes.some(function (v) { return v != null; });

                    if (hasScore || hasClose) {
                        if (!chartCtrl) {
                            chartCtrl = win.MChart.create(chartWrap, { height: 220 });
                        }
                        var series = [];
                        if (hasScore) {
                            series.push({ name: '评分', type: 'line', data: scores, showSymbol: false, lineStyle: { width: 2, color: '#e5b342' } });
                        }
                        if (hasClose) {
                            series.push({ name: '收盘价', type: 'line', yAxisIndex: hasScore ? 1 : 0, data: closes, showSymbol: false, lineStyle: { width: 1.5, color: '#3b82f6' } });
                        }
                        var yAxes = [{ scale: true, splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } }, axisLabel: { color: '#9aa5b5', fontSize: 10 } }];
                        if (hasScore && hasClose) {
                            yAxes.push({ scale: true, splitLine: { show: false }, axisLabel: { color: '#637083', fontSize: 10 } });
                        }
                        chartCtrl.setOption({
                            grid: { left: 42, right: hasScore && hasClose ? 42 : 12, top: 14, bottom: 24 },
                            tooltip: { trigger: 'axis', axisPointer: { type: 'cross' }, showContent: false },
                            xAxis: { type: 'category', data: dates, axisLabel: { color: '#637083', fontSize: 10 } },
                            yAxis: yAxes,
                            series: series
                        });
                        chartCtrl.setReadout(cfg.strategyName + ' · 共 ' + ordered.length + ' 期走势');
                    } else {
                        chartWrap.innerHTML = '';
                    }
                } else {
                    chartWrap.innerHTML = '';
                }

                // 渲染逐日/分项列表
                if (batchCtrl) {
                    batchCtrl.destroy();
                    batchCtrl = null;
                }
                if (rows.length) {
                    countEl.textContent = '共 ' + rows.length + ' 条';
                    batchCtrl = win.MUI.createBatchList({
                        container: listEl,
                        items: rows,
                        batchSize: 30,
                        renderItem: function (r) {
                            var d = r.trade_date || r.date || r.signal_date || r.name || r.factor || '--';
                            var sc = pickScore(r);
                            var sig = pickSignal(r);
                            var pct = r.change_percent != null ? r.change_percent : r.pct_chg;
                            var row = doc.createElement('div');
                            row.className = 'm-kv-item';
                            row.style.cursor = 'pointer';
                            row.innerHTML =
                                '<div>' +
                                    '<div class="m-num" style="font-weight:600;color:var(--m-text)">' + esc(d) + '</div>' +
                                    (sig ? '<span class="m-badge m-pill-blue" style="margin-top:4px;">' + esc(sig) + '</span>' : '') +
                                '</div>' +
                                '<div style="text-align:right;">' +
                                    (sc != null ? '<div class="m-num m-gold" style="font-weight:700">分 ' + win.MFormat.price(sc, 1) + '</div>' : '') +
                                    (pct != null ? '<div class="m-num ' + win.MFormat.trendClass(pct) + '" style="font-size:12px;">' + win.MFormat.pct(pct) + '</div>' : '') +
                                    '<div style="font-size:11px;color:var(--m-text-muted)">点击看因子 ›</div>' +
                                '</div>';
                            row.addEventListener('click', function () {
                                openFactorDrawer(cfg.strategyName + ' · ' + d, r);
                            });
                            return row;
                        }
                    });
                } else if (summaryObj && typeof summaryObj === 'object' && Object.keys(summaryObj).length) {
                    // 评分详情单对象模式（如 stock_urt_score_detail）
                    var entries = Object.entries(summaryObj).filter(function (kv) { return kv[1] != null && typeof kv[1] !== 'object'; });
                    countEl.textContent = entries.length + ' 项因子';
                    listEl.innerHTML = '<div class="m-kv-list">' + entries.map(function (kv) {
                        return '<div class="m-kv-item"><span class="m-kv-key">' + esc(formatKey(kv[0])) + '</span><span class="m-kv-val m-num">' + esc(formatVal(kv[1])) + '</span></div>';
                    }).join('') + '</div>';
                } else {
                    countEl.textContent = '0 条';
                    win.MUI.renderEmpty(listEl, '暂无策略追溯记录');
                }
            } catch (err) {
                heroEl.innerHTML = '';
                win.MUI.renderError(listEl, err.message, load);
            }
        }

        var rangeBar = doc.getElementById('mTraceRangeBar');
        if (rangeBar) {
            rangeBar.querySelectorAll('[data-days]').forEach(function (btn) {
                btn.addEventListener('click', function () {
                    rangeBar.querySelectorAll('[data-days]').forEach(function (b) { b.classList.remove('active'); });
                    btn.classList.add('active');
                    days = Number(btn.dataset.days) || 90;
                    load();
                });
            });
        }

        load();
    }

    win.MTraceShell = {
        mount: mount,
        formatKey: formatKey,
        formatVal: formatVal,
        FIELD_LABELS: FIELD_LABELS
    };
})(window, document);
