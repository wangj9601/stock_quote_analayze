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

    var SCORE_KEYS = [
        'score_total', 'total_score', 'score', 'sbbr_score', 'composite_score',
        'rs_rating', 'final_score', 'grade_score'
    ];
    var CLOSE_KEYS = [
        'close', 'price', 'last_close', 'close_price', 'breakout_close', 'boom_close', 'current_price'
    ];
    var DATE_KEYS = ['trade_date', 'date', 'signal_date', 'asof_date', 'search_date'];
    var SKIP_KEYS = {
        success: 1, configs: 1, message: 1, warning: 1, source: 1, source_label: 1,
        cached_days: 1, computed_days: 1, recomputed_days: 1, trade_days: 1,
        total_trading_days: 1, gms_config_meta: 1, config_warning: 1,
        _from_cache: 1, phase_state_json: 1, signal_reminders_json: 1, boards_json: 1,
        detail: 1, items: 1, data: 1, rows: 1, history: 1, records: 1, signals: 1
    };
    var SIGNAL_TEXT = {
        catch_up: '补涨',
        lead: '领涨',
        confirmed: '已确认',
        forming: '形成中',
        watching: '观察中',
        SMC_SETUP: '结构观察',
        buy: '买点',
        sell: '卖出'
    };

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

    function toNumber(v) {
        if (v == null || v === '') return null;
        var n = Number(v);
        return isFinite(n) ? n : null;
    }

    function pickScore(obj) {
        if (!obj || typeof obj !== 'object') return null;
        for (var i = 0; i < SCORE_KEYS.length; i++) {
            var n = toNumber(obj[SCORE_KEYS[i]]);
            if (n != null) return n;
        }
        return null;
    }

    function pickClose(obj) {
        if (!obj || typeof obj !== 'object') return null;
        for (var i = 0; i < CLOSE_KEYS.length; i++) {
            var n = toNumber(obj[CLOSE_KEYS[i]]);
            if (n != null) return n;
        }
        return null;
    }

    function pickDate(obj) {
        if (!obj || typeof obj !== 'object') return '';
        for (var i = 0; i < DATE_KEYS.length; i++) {
            var v = obj[DATE_KEYS[i]];
            if (v) return String(v).slice(0, 10);
        }
        return '';
    }

    function textOf(v) {
        if (v == null || v === false || v === true) return '';
        var s = String(v).trim();
        if (!s || s === '--' || s === '无' || s === 'null' || s === 'undefined') return '';
        return s;
    }

    function mapSignalText(s) {
        if (!s) return '';
        return SIGNAL_TEXT[s] || s;
    }

    function clipSignal(s) {
        s = String(s || '').trim();
        if (s.length <= 18) return s;
        var cut = s.split(/[：:—]/)[0].trim();
        if (cut && cut.length <= 18) return cut;
        return s.slice(0, 16);
    }

    function pickSignal(obj) {
        if (!obj || typeof obj !== 'object') return '';
        var labeled = textOf(obj.signal_label) || textOf(obj.signal_type_label) || textOf(obj.signal);
        if (labeled) return clipSignal(mapSignalText(labeled));
        var buyType = textOf(obj.buy_type);
        if (buyType) return clipSignal(buyType);
        if (obj.left_buy_signal) return '左侧买点';
        if (obj.right_buy_signal) return '右侧买点';
        if (obj.sell_signal) return '卖出';
        var strength = textOf(obj.signal_strength_level) || textOf(obj.strength_label);
        var buyText = textOf(obj.buy_signal);
        if (strength && buyText) return clipSignal(strength + ' · 买点');
        if (strength) return clipSignal(strength);
        if (obj.entry_signal === true) return '入场';
        if (obj.buy_signal === true) return '买点';
        if (buyText) return clipSignal(buyText.indexOf('买点') >= 0 ? '买点' : buyText);
        var typed = textOf(obj.signal_type);
        if (typed) return clipSignal(mapSignalText(typed));
        if (obj.bottom_matched === true) return textOf(obj.bottom_mode) || '筑底';
        var grade = textOf(obj.grade);
        var status = textOf(obj.status);
        if (status) return clipSignal(mapSignalText(status) + (grade ? ' · ' + grade : ''));
        if (grade) return clipSignal(grade);
        return clipSignal(textOf(obj.action) || textOf(obj.event_type) || textOf(obj.retest_pattern_label) || textOf(obj.stage) || '');
    }

    function isDetailPayload(obj) {
        if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return false;
        if (Array.isArray(obj.data) || Array.isArray(obj.items) || Array.isArray(obj.history) || Array.isArray(obj.rows)) return false;
        if (obj.data && typeof obj.data === 'object' && (Array.isArray(obj.data.items) || Array.isArray(obj.data.history))) return false;
        return obj.score != null || obj.score_total != null || obj.score_detail != null || obj.fields != null || obj.buy_logic != null;
    }

    function sortRowsByDate(rows, desc) {
        return (rows || []).slice().sort(function (a, b) {
            var da = pickDate(a);
            var db = pickDate(b);
            if (da === db) return 0;
            if (!da) return 1;
            if (!db) return -1;
            return desc ? (da < db ? 1 : -1) : (da < db ? -1 : 1);
        });
    }

    function filterRowsByRange(rows, range) {
        if (!range || !range.start || !range.end) return rows || [];
        return (rows || []).filter(function (r) {
            var d = pickDate(r);
            if (!d) return true;
            return d >= range.start && d <= range.end;
        });
    }

    function rowDateSpan(rows, fallback) {
        var dates = (rows || []).map(pickDate).filter(Boolean).sort();
        if (!dates.length) return fallback || { start: '', end: '' };
        return { start: dates[0], end: dates[dates.length - 1] };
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
        last_close: '收盘价',
        close_price: '收盘价',
        breakout_close: '突破收盘价',
        boom_close: '放量日收盘价',
        change: '涨跌额',
        change_percent: '涨跌幅(%)',
        pct_chg: '涨跌幅(%)',
        current_change_percent: '涨跌幅(%)',
        volume: '成交量',
        amount: '成交额',
        turnover: '成交额',
        turnover_rate: '换手率(%)',
        volume_ratio: '量比',
        total_score: '综合评分',
        score_total: '综合评分',
        score: '评分',
        sbbr_score: 'SBBR评分',
        composite_score: '综合分',
        final_score: '最终评分',
        grade_score: '评级分',
        rs_rating: 'RS 强度评级',
        signal: '信号',
        signal_type: '信号类型',
        signal_type_label: '信号类型',
        signal_label: '信号标签',
        signal_strength: '信号强度',
        signal_strength_level: '信号强度',
        strength_label: '强弱标签',
        grade: '评级',
        stage: '阶段',
        status: '状态',
        action: '建议动作',
        entry_signal: '入场信号',
        buy_signal: '买点信号',
        buy_type: '买点类型',
        left_buy_signal: '左侧买点',
        right_buy_signal: '右侧买点',
        sell_signal: '卖出信号',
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
        cup_depth_pct: '杯深(%)',
        handle_depth: '柄深(%)',
        handle_retrace_pct: '柄回撤(%)',
        volume_score: '量能评分',
        channel_upper: '通道上轨',
        channel_lower: '通道下轨',
        channel_mid: '通道中轨',
        relative_strength: '相对强度',
        peer_avg_pct: '同行均涨幅(%)',
        factor: '因子名',
        factor_value: '因子值',
        weight: '权重',
        contribution: '贡献分',
        score_accumulation: '吸筹评分',
        score_momentum: '动量评分',
        accumulation_grade: '吸筹评级',
        momentum_grade: '动量评级',
        score_detail: '得分明细',
        buy_logic: '买点逻辑',
        filter_ok: '过滤通过',
        score_ok: '评分达标',
        filter_reason: '过滤原因',
        support_levels: '支撑位列表',
        resistance_levels: '阻力位列表',
        bottom_matched: '筑底匹配',
        bottom_mode: '筑底模式',
        size_ok: '市值达标',
        fields: '评分字段'
    };

    function humanizeKey(k) {
        if (!k) return '';
        if (FIELD_LABELS[k]) return FIELD_LABELS[k];
        return String(k)
            .replace(/_/g, ' ')
            .replace(/\bma(\d+)\b/gi, 'MA$1')
            .replace(/\brsi(\d+)\b/gi, 'RSI$1')
            .replace(/\bmavol(\d+)\b/gi, '成交量MA$1');
    }

    function formatKey(k) {
        if (!k) return '';
        if (FIELD_LABELS[k]) return FIELD_LABELS[k];
        var raw = String(k);
        var parts = raw.split('.');
        var leaf = parts[parts.length - 1];
        var leafBare = leaf.replace(/\[\d+\]/g, '');
        var leafLabel = (leafBare === 'name' && parts.length > 1)
            ? '名称'
            : (FIELD_LABELS[leafBare] || humanizeKey(leafBare));
        if (parts.length === 1) return leafLabel;
        var parent = parts[parts.length - 2];
        var parentBare = parent.replace(/\[\d+\]/g, '');
        var idx = (parent.match(/\[(\d+)\]/) || [])[1];
        var parentLabel = FIELD_LABELS[parentBare] || humanizeKey(parentBare);
        if (idx != null) parentLabel += '[' + idx + ']';
        return parentLabel + ' · ' + leafLabel;
    }

    function formatVal(v) {
        if (typeof v === 'boolean') return v ? '是' : '否';
        if (typeof v === 'number' && isFinite(v)) {
            return Number.isInteger(v) ? String(v) : v.toFixed(2);
        }
        if (Array.isArray(v)) {
            if (!v.length) return '--';
            if (v.every(function (x) { return x == null || typeof x !== 'object'; })) {
                return v.map(function (x) { return formatVal(x); }).join('、');
            }
            return v.length + ' 项';
        }
        if (v && typeof v === 'object') return '明细';
        return String(v);
    }

    function flattenFactorEntries(raw, prefix, depth, out) {
        out = out || [];
        depth = depth || 0;
        if (raw == null || depth > 3) return out;
        if (Array.isArray(raw)) {
            if (!raw.length) return out;
            if (raw.every(function (x) { return x == null || typeof x !== 'object'; })) {
                out.push([prefix || 'list', raw]);
            } else {
                raw.slice(0, 12).forEach(function (item, idx) {
                    flattenFactorEntries(item, (prefix || 'item') + '[' + idx + ']', depth + 1, out);
                });
            }
            return out;
        }
        if (typeof raw !== 'object') {
            if (prefix) out.push([prefix, raw]);
            return out;
        }
        Object.keys(raw).forEach(function (k) {
            if (SKIP_KEYS[k] || String(k).charAt(0) === '_') return;
            var v = raw[k];
            if (v == null || v === '') return;
            var key = prefix ? (prefix + '.' + k) : k;
            if (typeof v !== 'object') {
                out.push([key, v]);
            } else {
                flattenFactorEntries(v, key, depth + 1, out);
            }
        });
        return out;
    }

    function localYmd(d) {
        var x = d instanceof Date ? d : new Date();
        var m = x.getMonth() + 1;
        var day = x.getDate();
        return x.getFullYear() + '-' + (m < 10 ? '0' : '') + m + '-' + (day < 10 ? '0' : '') + day;
    }

    function calcDateRange(days) {
        var end = new Date();
        var start = new Date(end.getFullYear(), end.getMonth(), end.getDate() - (Number(days) || 90));
        return {
            start: localYmd(start),
            end: localYmd(end)
        };
    }

    function kvHtml(entries) {
        return '<div class="m-kv-list">' + entries.map(function (kv) {
            return '<div class="m-kv-item"><span class="m-kv-key">' + esc(formatKey(kv[0])) + '</span><span class="m-kv-val m-num">' + esc(formatVal(kv[1])) + '</span></div>';
        }).join('') + '</div>';
    }

    function openFactorDrawer(title, raw) {
        var entries = flattenFactorEntries(raw);
        win.MDrawer.open({
            title: title || '原始因子明细',
            content: entries.length
                ? kvHtml(entries)
                : '<div class="m-state-desc">无更多原始字段</div>'
        });
    }

    function isHkCode(code, market) {
        return String(market || '').toLowerCase() === 'hk' || /^\d{5}$/.test(String(code || ''));
    }

    async function fillMissingCloses(rows, code, market, range) {
        var need = (rows || []).some(function (r) { return pickClose(r) == null && pickDate(r); });
        if (!need || !rows.length) return rows;
        var span = rowDateSpan(rows, range);
        if (!span.start || !span.end) return rows;
        try {
            var hk = isHkCode(code, market);
            var url = (hk ? '/api/stock/hk/kline_hist' : '/api/stock/kline_hist') +
                '?code=' + encodeURIComponent(code) +
                '&period=daily&start_date=' + encodeURIComponent(span.start) +
                '&end_date=' + encodeURIComponent(span.end) +
                '&adjust=' + (hk ? '' : 'qfq');
            var kRes = await win.MApi.get(url, { skipRedirect: true, timeoutMs: 40000 });
            var krows = (kRes && Array.isArray(kRes.data)) ? kRes.data : [];
            var map = {};
            krows.forEach(function (kr) {
                var d = pickDate(kr);
                var c = pickClose(kr);
                if (d && c != null) map[d] = c;
            });
            return rows.map(function (r) {
                if (pickClose(r) != null) return r;
                var d = pickDate(r);
                if (d && map[d] != null) {
                    var copy = {};
                    Object.keys(r).forEach(function (k) { copy[k] = r[k]; });
                    copy.close = map[d];
                    return copy;
                }
                return r;
            });
        } catch (_) {
            return rows;
        }
    }

    function scoreCaption(obj) {
        if (obj && obj.rs_rating != null && obj.score == null && obj.score_total == null && obj.total_score == null) {
            return 'RS评级';
        }
        return '综合评分';
    }

    function mount(cfg) {
        var params = new URLSearchParams(win.location.search || '');
        var code = (params.get('code') || params.get('symbol') || '').trim();
        var name = (params.get('name') || '').trim();
        var market = (params.get('market') || '').trim();
        var days = Number(params.get('days') || cfg.defaultDays || 90);
        if (!isFinite(days) || days <= 0) days = Number(cfg.defaultDays) || 90;
        var rangeChoices = cfg.rangeChoices || [30, 60, 90, 180, 365];

        var stockHref = code ? ('/m/stock.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name) + (isHkCode(code, market) ? '&market=hk' : '')) : '/m/index.html';
        win.MShell.mountSecondary({
            title: (name || code || cfg.strategyName),
            subtitle: [code, cfg.strategyName].filter(Boolean).join(' · '),
            actionsHtml: code ? '<a class="m-topbar-icon-btn" href="' + esc(stockHref) + '" aria-label="看个股" style="font-size:12px;padding:0 8px;">个股</a>' : ''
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
                    rangeChoices.map(function (d) {
                        return '<button type="button" class="m-chip' + (d === days ? ' active' : '') + '" data-days="' + d + '">近' + d + '日</button>';
                    }).join('') +
                '</div>') +
            '<section id="mTraceHero"></section>' +
            '<section id="mTraceChartWrap" style="margin-bottom:12px;"></section>' +
            '<section class="m-card"><div class="m-card-header"><div class="m-card-title">逐日 / 分项评分明细</div><span id="mTraceCount" style="font-size:12px;color:var(--m-text-muted)"></span></div><div id="mTraceList"></div></section>';

        var chartCtrl = null;
        var batchCtrl = null;
        var loadSeq = 0;

        function clearChart(chartWrap) {
            if (chartCtrl) {
                try { chartCtrl.dispose(); } catch (_) {}
                chartCtrl = null;
            }
            if (chartWrap) chartWrap.innerHTML = '';
        }

        async function load() {
            var mySeq = ++loadSeq;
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
                if (mySeq !== loadSeq) return;
                var rows = extractRows(res);
                if (typeof cfg.filterRows === 'function') {
                    rows = cfg.filterRows(rows, code);
                } else if (cfg.matchCode) {
                    var normTarget = String(code || '').replace(/\.(SH|SZ|BJ|HK)$/i, '').toUpperCase();
                    rows = rows.filter(function (r) {
                        var rc = String((r && (r.code || r.stock_code || r.symbol)) || '').replace(/\.(SH|SZ|BJ|HK)$/i, '').toUpperCase();
                        return rc === normTarget;
                    });
                }
                if (!cfg.hideRange) rows = filterRowsByRange(rows, range);
                rows = await fillMissingCloses(rows, code, market, range);
                if (mySeq !== loadSeq) return;
                var newestFirst = sortRowsByDate(rows, true);
                var chrono = sortRowsByDate(rows, false);
                var latest = newestFirst[0] || null;
                var candidate = (res && res.data && !Array.isArray(res.data) && typeof res.data === 'object') ? res.data : res;
                var detailObj = (!rows.length && (isDetailPayload(candidate) || (cfg.allowDetailFallback && candidate && typeof candidate === 'object' && Object.keys(candidate).length > 0))) ? candidate : null;
                var summaryObj = detailObj || latest || {};

                var heroScore = pickScore(summaryObj);
                var heroSignal = pickSignal(summaryObj);
                var hitDate = pickDate(summaryObj);
                var heroClose = pickClose(summaryObj);

                heroEl.innerHTML =
                    '<div class="m-score-hero">' +
                        '<div style="min-width:0;flex:1;">' +
                            '<div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">' +
                                '<span class="m-badge m-pill-gold">' + esc(cfg.strategyName) + '</span>' +
                                (heroSignal ? '<span class="m-badge m-pill-blue">' + esc(heroSignal) + '</span>' : '') +
                            '</div>' +
                            '<div style="font-size:12px;color:var(--m-text-secondary);margin-top:6px;">' +
                                esc(hitDate ? ('最新回溯日：' + hitDate) : ('标的：' + (name || code))) +
                                (heroClose != null ? (' · 收盘 ' + win.MFormat.price(heroClose)) : '') +
                            '</div>' +
                        '</div>' +
                        '<div style="text-align:right;flex-shrink:0;">' +
                            '<div class="m-score-big m-num">' + (heroScore != null ? win.MFormat.price(heroScore, 1) : '--') + '</div>' +
                            '<div style="font-size:11px;color:var(--m-text-muted)">' + esc(scoreCaption(summaryObj)) + '</div>' +
                        '</div>' +
                    '</div>';

                if (chrono.length >= 2 && win.echarts) {
                    var dates = chrono.map(function (r) { return pickDate(r); });
                    var scores = chrono.map(function (r) { return pickScore(r); });
                    var closes = chrono.map(function (r) { return pickClose(r); });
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
                        chartCtrl.setReadout(cfg.strategyName + ' · 共 ' + chrono.length + ' 期走势');
                    } else {
                        clearChart(chartWrap);
                    }
                } else {
                    clearChart(chartWrap);
                }

                if (batchCtrl) {
                    batchCtrl.destroy();
                    batchCtrl = null;
                }
                if (newestFirst.length) {
                    countEl.textContent = '共 ' + newestFirst.length + ' 条';
                    batchCtrl = win.MUI.createBatchList({
                        container: listEl,
                        items: newestFirst,
                        batchSize: 30,
                        renderItem: function (r) {
                            var d = pickDate(r) || r.name || r.factor || '--';
                            var sc = pickScore(r);
                            var sig = pickSignal(r);
                            var cl = pickClose(r);
                            var pct = r.change_percent != null ? r.change_percent : (r.pct_chg != null ? r.pct_chg : r.current_change_percent);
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
                                    (cl != null ? '<div class="m-num" style="font-size:12px;">收 ' + win.MFormat.price(cl) + '</div>' : '') +
                                    (pct != null ? '<div class="m-num ' + win.MFormat.trendClass(pct) + '" style="font-size:12px;">' + win.MFormat.pct(pct) + '</div>' : '') +
                                    '<div style="font-size:11px;color:var(--m-text-muted)">点击看因子 ›</div>' +
                                '</div>';
                            row.addEventListener('click', function () {
                                openFactorDrawer(cfg.strategyName + ' · ' + d, r);
                            });
                            return row;
                        }
                    });
                } else if (detailObj) {
                    var entries = flattenFactorEntries(detailObj);
                    countEl.textContent = entries.length + ' 项因子';
                    listEl.innerHTML = entries.length ? kvHtml(entries) : '';
                    if (!entries.length) win.MUI.renderEmpty(listEl, '暂无策略追溯记录');
                } else {
                    countEl.textContent = '0 条';
                    win.MUI.renderEmpty(listEl, '暂无策略追溯记录', cfg.hideRange ? '' : '可切换更长回溯周期再试');
                }
            } catch (err) {
                if (mySeq !== loadSeq) return;
                clearChart(chartWrap);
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
        FIELD_LABELS: FIELD_LABELS,
        extractRows: extractRows,
        pickScore: pickScore,
        pickSignal: pickSignal,
        pickClose: pickClose,
        pickDate: pickDate,
        flattenFactorEntries: flattenFactorEntries,
        calcDateRange: calcDateRange,
        sortRowsByDate: sortRowsByDate,
        filterRowsByRange: filterRowsByRange,
        isDetailPayload: isDetailPayload
    };
})(window, document);
