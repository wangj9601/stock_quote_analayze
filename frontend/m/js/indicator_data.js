/**
 * 移动端指标数据页控制器（m/js/indicator_data.js）
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };
    var params = new URLSearchParams(win.location.search || '');
    var code = (params.get('code') || '').trim();
    var name = (params.get('name') || '').trim();
    var curCat = 'ma';
    var cachedRows = [];

    var FIELD_LABELS = {
        date: '日期',
        trade_date: '交易日期',
        ma5: 'MA5', ma10: 'MA10', ma20: 'MA20', ma30: 'MA30',
        ma60: 'MA60', ma120: 'MA120', ma200: 'MA200',
        dif: 'DIF', dea: 'DEA', macd: 'MACD柱', ema12: 'EMA12', ema26: 'EMA26',
        k: 'K', d: 'D', j: 'J', rsv: 'RSV',
        rsi6: 'RSI6', rsi12: 'RSI12', rsi24: 'RSI24',
        upper: '布林上轨', mid: '布林中轨', lower: '布林下轨',
        mavol5: '成交量MA5', mavol10: '成交量MA10', mavol20: '成交量MA20',
        mavol30: '成交量MA30', mavol60: '成交量MA60', mavol120: '成交量MA120', mavol200: '成交量MA200',
        macro_displacement_delta: '宏观位移Δ',
        instant_deviation: '即时偏离度',
        rising_days_z: '上涨天数Z',
        falling_days_f: '下跌天数F',
        efficiency_m20_minus_m: '进出效率',
        bias: '乖离率',
        ma20_d: 'MA20',
        mavol20_m: '成交量MA20'
    };

    function labelOf(k) {
        if (FIELD_LABELS[k]) return FIELD_LABELS[k];
        if (win.MTraceShell && typeof win.MTraceShell.formatKey === 'function') {
            return win.MTraceShell.formatKey(k);
        }
        return k;
    }

    function fmtVal(v) {
        if (typeof v === 'number' && isFinite(v)) {
            return Number.isInteger(v) ? String(v) : Number(v).toFixed(3);
        }
        return String(v);
    }

    function renderRows() {
        var box = doc.getElementById('mIndDataBody');
        if (!cachedRows.length) {
            win.MUI.renderEmpty(box, '暂无指标历史数据');
            return;
        }
        box.innerHTML = '';
        win.MUI.createBatchList({
            container: box,
            items: cachedRows,
            batchSize: 30,
            renderItem: function (r) {
                var row = win.MParse.flattenIndicatorRow(r);
                var d = row.date || row.trade_date || '--';
                var card = doc.createElement('div');
                card.className = 'm-card';
                var CAT_KEYS = {
                    ma: ['ma5', 'ma10', 'ma20', 'ma30', 'ma60', 'ma120', 'ma200'],
                    macd: ['macd', 'dif', 'dea', 'macd_dif', 'macd_dea', 'macd_hist', 'macd_bar'],
                    kdj: ['k', 'd', 'j', 'kdj_k', 'kdj_d', 'kdj_j'],
                    rsi: ['rsi', 'rsi6', 'rsi12', 'rsi24'],
                    boll: ['boll_upper', 'boll_mid', 'boll_lower', 'upper', 'mid', 'lower']
                };
                var keys = (CAT_KEYS[curCat] || []).filter(function (k) {
                    return row[k] != null;
                }).slice(0, 4);
                if (!keys.length) {
                    keys = Object.keys(row).filter(function (k) {
                        var kl = k.toLowerCase();
                        if (curCat === 'ma') return /^ma\d+$/.test(kl) && row[k] != null;
                        return kl.indexOf(curCat) !== -1 && row[k] != null;
                    }).slice(0, 4);
                }
                if (!keys.length) {
                    keys = Object.keys(row).filter(function (k) {
                        return k !== 'date' && k !== 'trade_date' && row[k] != null;
                    }).slice(0, 4);
                }
                card.innerHTML =
                    '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">' +
                        '<span class="m-num" style="font-weight:700">' + esc(d) + '</span>' +
                        '<a class="m-chip" style="height:26px;" href="/m/indicator_details.html?code=' + encodeURIComponent(code) + '&date=' + encodeURIComponent(d) + '">当日详情 ›</a>' +
                    '</div>' +
                    '<div class="m-grid-2">' + keys.map(function (k) {
                        return '<div style="font-size:12px;"><span style="color:var(--m-text-muted)">' + esc(labelOf(k)) + '：</span><span class="m-num">' + esc(fmtVal(row[k])) + '</span></div>';
                    }).join('') + '</div>';
                return card;
            }
        });
    }

    async function loadData() {
        var box = doc.getElementById('mIndDataBody');
        if (!code) {
            win.MUI.renderEmpty(box, '缺少股票代码', '请从个股详情进入技术指标');
            return;
        }
        win.MUI.renderSkeleton(box, 5, 'cards');
        var end = new Date();
        var start = new Date(end.getTime() - 60 * 86400000);
        try {
            var url = '/api/admin/indicators/history?code=' + encodeURIComponent(code) +
                '&start_date=' + win.MParse.localDate(start) +
                '&end_date=' + win.MParse.localDate(end);
            var res = await win.MApi.get(url, { skipRedirect: true });
            cachedRows = win.MParse.pickList(res);
            renderRows();
        } catch (err) {
            win.MUI.renderError(box, err.message, loadData);
        }
    }

    doc.addEventListener('DOMContentLoaded', function () {
        win.MShell.mountSecondary({ title: (name || code || '指标数据') + ' · 指标', subtitle: code });
        doc.querySelectorAll('#mIndCatBar [data-cat]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                doc.querySelectorAll('#mIndCatBar [data-cat]').forEach(function (b) { b.classList.remove('active'); });
                btn.classList.add('active');
                curCat = btn.dataset.cat;
                renderRows();
            });
        });
        loadData();
    });
})(window, document);
