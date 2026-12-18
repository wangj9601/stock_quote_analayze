/**
 * 移动端指数详情页控制器（m/js/index_detail.js）
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };
    var params = new URLSearchParams(win.location.search || '');
    var code = (params.get('code') || params.get('index') || '000001').trim();
    var name = (params.get('name') || '').trim();

    var META_LABELS = {
        code: '指数代码',
        ts_code: '完整代码',
        name: '名称',
        current: '最新价',
        close: '收盘价',
        change: '涨跌额',
        change_percent: '涨跌幅%',
        pct_chg: '涨跌幅%',
        open: '开盘',
        high: '最高',
        low: '最低',
        pre_close: '昨收',
        volume: '成交量',
        amount: '成交额',
        update_time: '更新时间',
        asset_type: '资产类型'
    };

    var META_ORDER = [
        'name', 'code', 'ts_code', 'current', 'change', 'change_percent',
        'open', 'high', 'low', 'pre_close', 'volume', 'amount', 'update_time'
    ];

    function formatMetaValue(key, val) {
        if (val == null || val === '') return '--';
        if (key === 'change_percent' || key === 'pct_chg') return win.MFormat.pct(val);
        if (key === 'change' || key === 'current' || key === 'close' || key === 'open' || key === 'high' || key === 'low' || key === 'pre_close') {
            return win.MFormat.price(val);
        }
        if (key === 'amount') return win.MFormat.amount(val);
        if (key === 'volume') return win.MFormat.volume(val);
        if (key === 'asset_type') return val === 'index' ? '指数' : String(val);
        return String(val);
    }

    function isAuthFailure(err, res) {
        var status = (err && err.status) || (res && res.status);
        var msg = String((err && err.message) || (res && (res.message || res.detail)) || '');
        if (status === 401 || status === 403) return true;
        return /权限|登录/.test(msg);
    }

    doc.addEventListener('DOMContentLoaded', async function () {
        var shell = win.MShell.mountSecondary({ title: name || code, subtitle: code + ' · 指数' });
        var klineRows = [];
        var toolbar = { date: '', useRealtime: false };
        function formatBarReadout(r) {
            if (!r) return '';
            var d = r.date || r.trade_date || '';
            return '<span>' + esc(d) + '</span>' +
                '<span>开 ' + win.MFormat.price(r.open) + '</span>' +
                '<span>高 ' + win.MFormat.price(r.high) + '</span>' +
                '<span>低 ' + win.MFormat.price(r.low) + '</span>' +
                '<span class="' + win.MFormat.trendClass(Number(r.close) - Number(r.open)) + '">收 ' + win.MFormat.price(r.close) + '</span>';
        }
        var chartCtrl = win.MChart.create(doc.getElementById('mIdxChartBox'), {
            height: 260,
            onReadout: function (idx) {
                return formatBarReadout(klineRows[idx]);
            }
        });

        async function loadPa() {
            var box = doc.getElementById('mIdxPaBox');
            if (!box || !win.MPaView) return;
            win.MUI.renderSkeleton(box, 3, 'lines');
            try {
                var q = win.MPaView.buildIndexBundleQuery({
                    code: code,
                    date: toolbar.date,
                    useRealtime: toolbar.useRealtime
                });
                var res = await win.MApi.get('/api/analysis/index-analysis-bundle?' + q.toString(), { skipRedirect: true });
                if (res && res.success === false) {
                    var fail = new Error(res.message || res.detail || '指数分析失败');
                    fail.status = res.status;
                    throw fail;
                }
                var data = (res && res.data) ? res.data : res;
                win.MPaView.render(box, data || {}, {
                    assetType: 'index',
                    showSectorContrib: true,
                    foldLimit: 5,
                    fallbackCloses: klineRows
                });
            } catch (err) {
                if (isAuthFailure(err)) {
                    box.innerHTML = '<div class="m-state-box"><div class="m-state-title">无指数分析权限或未登录</div></div>';
                    return;
                }
                win.MUI.renderError(box, err.message, loadPa);
            }
        }

        var dateInput = doc.getElementById('mIdxTradeDate');
        var refreshBtn = doc.getElementById('mIdxRefreshBtn');
        var realtimeBtn = doc.getElementById('mIdxRealtimeBtn');
        if (dateInput) {
            dateInput.addEventListener('change', function () {
                toolbar.date = dateInput.value || '';
                toolbar.useRealtime = false;
                if (realtimeBtn) realtimeBtn.classList.remove('active');
                loadPa();
            });
        }
        if (refreshBtn) {
            refreshBtn.addEventListener('click', function () { loadPa(); });
        }
        if (realtimeBtn) {
            realtimeBtn.addEventListener('click', function () {
                toolbar.useRealtime = true;
                realtimeBtn.classList.add('active');
                loadPa();
            });
        }

        try {
            var [infoRes, kRes] = await Promise.all([
                win.MApi.get('/api/market/index/' + encodeURIComponent(code), { skipRedirect: true }).catch(function () { return null; }),
                win.MApi.get('/api/market/index/' + encodeURIComponent(code) + '/kline?limit=120', { skipRedirect: true }).catch(function () { return null; })
            ]);
            var info = (infoRes && infoRes.data) ? infoRes.data : (infoRes || {});
            if (info.name) shell.setTitle(info.name, (info.code || code) + ' · 指数');

            var pct = info.change_percent != null ? info.change_percent : info.pct_chg;
            var cls = win.MFormat.trendClass(pct);
            doc.getElementById('mIdxQuoteCard').innerHTML =
                '<div class="m-num ' + cls + '" style="font-size:30px;font-weight:800">' + win.MFormat.price(info.current != null ? info.current : info.close) + '</div>' +
                '<div class="m-num ' + cls + '" style="font-size:13px;margin-top:4px;">' + win.MFormat.signed(info.change) + ' &nbsp; ' + win.MFormat.pct(pct) + '</div>';

            var kPayload = (kRes && kRes.data) ? kRes.data : kRes;
            var rows = [];
            if (Array.isArray(kPayload)) rows = kPayload;
            else if (kPayload && Array.isArray(kPayload.bars)) rows = kPayload.bars;
            if (rows.length) {
                klineRows = rows;
                var dates = rows.map(function (r) { return r.date || r.trade_date; });
                var ohlc = rows.map(function (r) { return [Number(r.open), Number(r.close), Number(r.low), Number(r.high)]; });
                chartCtrl.setOption({
                    grid: { left: 52, right: 10, top: 14, bottom: 26 },
                    tooltip: { trigger: 'axis', axisPointer: { type: 'cross' }, showContent: false },
                    xAxis: { type: 'category', data: dates, axisLabel: { color: '#637083', fontSize: 10 } },
                    yAxis: { scale: true, splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } }, axisLabel: { color: '#9aa5b5', fontSize: 10 } },
                    series: [{ type: 'candlestick', data: ohlc, itemStyle: { color: '#f23645', color0: '#089981', borderColor: '#f23645', borderColor0: '#089981' } }]
                });
                var last = rows[rows.length - 1];
                chartCtrl.setReadout(formatBarReadout(last));
            } else {
                chartCtrl.setReadout('暂无指数K线数据');
            }

            var keys = META_ORDER.filter(function (k) { return info[k] != null && info[k] !== ''; });
            Object.keys(info).forEach(function (k) {
                if (keys.indexOf(k) >= 0) return;
                if (info[k] == null || typeof info[k] === 'object') return;
                if (!META_LABELS[k]) return;
                keys.push(k);
            });
            doc.getElementById('mIdxMetaList').innerHTML = keys.length
                ? '<div class="m-kv-list">' + keys.map(function (k) {
                    return '<div class="m-kv-item"><span class="m-kv-key">' + esc(META_LABELS[k] || k) + '</span><span class="m-kv-val m-num">' + esc(formatMetaValue(k, info[k])) + '</span></div>';
                }).join('') + '</div>'
                : '<div class="m-state-desc">暂无扩展指标</div>';
        } catch (err) {
            win.MUI.renderError(doc.getElementById('mIdxMetaList'), err.message);
        }

        loadPa();
    });
})(window, document);
