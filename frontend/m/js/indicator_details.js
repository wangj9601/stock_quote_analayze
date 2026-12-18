/**
 * 移动端单个指标明细页控制器（m/js/indicator_details.js）
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };
    var params = new URLSearchParams(win.location.search || '');
    var code = (params.get('code') || '').trim();
    var date = (params.get('date') || '').trim();

    var FIELD_LABELS = {
        code: '股票代码', name: '股票名称', date: '日期', trade_date: '交易日期',
        ma5: 'MA5', ma10: 'MA10', ma20: 'MA20', ma30: 'MA30',
        ma60: 'MA60', ma120: 'MA120', ma200: 'MA200',
        dif: 'DIF', dea: 'DEA', macd: 'MACD柱', ema12: 'EMA12', ema26: 'EMA26',
        k: 'KDJ-K', d: 'KDJ-D', j: 'KDJ-J', rsv: 'RSV',
        rsi6: 'RSI6', rsi12: 'RSI12', rsi24: 'RSI24',
        upper: '布林上轨', mid: '布林中轨', lower: '布林下轨',
        mavol5: '成交量MA5', mavol10: '成交量MA10', mavol20: '成交量MA20',
        mavol30: '成交量MA30', mavol60: '成交量MA60', mavol120: '成交量MA120', mavol200: '成交量MA200',
        macro_displacement_delta: '宏观位移Δ (d20-d1)',
        instant_deviation: '即时偏离度 (d20-d)',
        rising_days_z: '上涨天数 (Z)',
        falling_days_f: '下跌天数 (F)',
        efficiency_m20_minus_m: '进出效率 (Vol-MAVOL20)',
        bias: '乖离率 (Bias)',
        ma20_d: 'MA20 (d)',
        mavol20_m: '成交量MA20 (m)',
        open: '开盘价', high: '最高价', low: '最低价', close: '收盘价',
        volume: '成交量', amount: '成交额', turnover_rate: '换手率(%)'
    };

    var GROUP_ORDER = [
        { title: '均线 MA', keys: ['ma5', 'ma10', 'ma20', 'ma30', 'ma60', 'ma120', 'ma200'] },
        { title: 'MACD', keys: ['dif', 'dea', 'macd', 'ema12', 'ema26'] },
        { title: 'KDJ', keys: ['k', 'd', 'j', 'rsv'] },
        { title: 'RSI', keys: ['rsi6', 'rsi12', 'rsi24'] },
        { title: '布林带', keys: ['upper', 'mid', 'lower'] },
        { title: '成交量均线', keys: ['mavol5', 'mavol10', 'mavol20', 'mavol30', 'mavol60', 'mavol120', 'mavol200'] },
        { title: 'PVFRS', keys: ['macro_displacement_delta', 'instant_deviation', 'rising_days_z', 'falling_days_f', 'efficiency_m20_minus_m', 'bias', 'ma20_d', 'mavol20_m'] }
    ];

    function labelOf(k) {
        if (FIELD_LABELS[k]) return FIELD_LABELS[k];
        if (win.MTraceShell && typeof win.MTraceShell.formatKey === 'function') {
            return win.MTraceShell.formatKey(k);
        }
        return k;
    }

    function fmtVal(v) {
        if (typeof v === 'boolean') return v ? '是' : '否';
        if (typeof v === 'number' && isFinite(v)) {
            return Number.isInteger(v) ? String(v) : Number(v).toFixed(4);
        }
        return String(v);
    }

    function flattenData(data) {
        var flat = {};
        if (!data || typeof data !== 'object') return flat;
        Object.keys(data).forEach(function (k) {
            var v = data[k];
            if (v != null && typeof v === 'object' && !Array.isArray(v)) {
                Object.keys(v).forEach(function (sk) {
                    if (v[sk] != null && typeof v[sk] !== 'object') flat[sk] = v[sk];
                });
            } else if (v != null && typeof v !== 'object') {
                flat[k] = v;
            }
        });
        return flat;
    }

    function renderKv(entries) {
        return '<div class="m-kv-list">' + entries.map(function (kv) {
            return '<div class="m-kv-item"><span class="m-kv-key">' + esc(labelOf(kv[0])) + '</span><span class="m-kv-val m-num">' + esc(fmtVal(kv[1])) + '</span></div>';
        }).join('') + '</div>';
    }

    doc.addEventListener('DOMContentLoaded', async function () {
        win.MShell.mountSecondary({ title: '指标明细', subtitle: [code, date].filter(Boolean).join(' · ') });
        var box = doc.getElementById('mIndDetailBody');
        if (!code) {
            win.MUI.renderEmpty(box, '缺少股票代码');
            return;
        }
        win.MUI.renderSkeleton(box, 5, 'lines');
        try {
            var day = date || win.MParse.localDate();
            var q = 'code=' + encodeURIComponent(code) +
                '&start_date=' + encodeURIComponent(day) +
                '&end_date=' + encodeURIComponent(day);
            var res = await win.MApi.get('/api/admin/indicators/history?' + q, { skipRedirect: true });
            var rows = win.MParse.pickList(res);
            var data = rows.filter(function (r) { return String(r.date || r.trade_date || '') === day; })[0] || rows[0];
            if (!data || typeof data !== 'object') {
                win.MUI.renderEmpty(box, '暂无指标明细');
                return;
            }
            var flat = win.MParse.flattenIndicatorRow(data);
            var used = {};
            var html = '';
            GROUP_ORDER.forEach(function (g) {
                var entries = g.keys.filter(function (k) {
                    return flat[k] != null;
                }).map(function (k) {
                    used[k] = true;
                    return [k, flat[k]];
                });
                if (!entries.length) return;
                html += '<div class="m-card" style="margin-bottom:10px;"><div class="m-card-title" style="margin-bottom:8px;">' + esc(g.title) + '</div>' + renderKv(entries) + '</div>';
            });
            var rest = Object.keys(flat).filter(function (k) {
                return !used[k] && k !== 'code' && k !== 'name' && k !== 'date' && k !== 'trade_date';
            }).map(function (k) { return [k, flat[k]]; });
            if (rest.length) {
                html += '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">其他字段</div>' + renderKv(rest) + '</div>';
            }
            if (!html) {
                win.MUI.renderEmpty(box, '暂无指标明细');
                return;
            }
            box.innerHTML = html;
        } catch (err) {
            win.MUI.renderError(box, err.message);
        }
    });
})(window, document);
