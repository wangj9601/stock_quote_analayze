/**
 * 移动端指数详情页控制器（m/js/index_detail.js）
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };
    var params = new URLSearchParams(win.location.search || '');
    var code = (params.get('code') || '000001').trim();
    var name = (params.get('name') || '').trim();

    doc.addEventListener('DOMContentLoaded', async function () {
        var shell = win.MShell.mountSecondary({ title: name || code, subtitle: code + ' · 指数' });
        var chartCtrl = win.MChart.create(doc.getElementById('mIdxChartBox'), { height: 260 });

        try {
            var [infoRes, kRes] = await Promise.all([
                win.MApi.get('/api/market/index/' + encodeURIComponent(code), { skipRedirect: true }).catch(function () { return null; }),
                win.MApi.get('/api/market/index/' + encodeURIComponent(code) + '/kline?limit=120', { skipRedirect: true }).catch(function () { return null; })
            ]);
            var info = (infoRes && infoRes.data) ? infoRes.data : (infoRes || {});
            if (info.name) shell.setTitle(info.name, code + ' · 指数');

            var pct = info.change_percent != null ? info.change_percent : info.pct_chg;
            var cls = win.MFormat.trendClass(pct);
            doc.getElementById('mIdxQuoteCard').innerHTML =
                '<div class="m-num ' + cls + '" style="font-size:30px;font-weight:800">' + win.MFormat.price(info.current != null ? info.current : info.close) + '</div>' +
                '<div class="m-num ' + cls + '" style="font-size:13px;margin-top:4px;">' + win.MFormat.signed(info.change) + ' &nbsp; ' + win.MFormat.pct(pct) + '</div>';

            var rows = (kRes && Array.isArray(kRes.data)) ? kRes.data : [];
            if (rows.length) {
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
                chartCtrl.setReadout((last.date || last.trade_date || '') + ' · 收 ' + win.MFormat.price(last.close) + ' · 高 ' + win.MFormat.price(last.high) + ' · 低 ' + win.MFormat.price(last.low));
            } else {
                chartCtrl.setReadout('暂无指数K线数据');
            }

            var metaEntries = Object.entries(info).filter(function (kv) { return kv[1] != null && typeof kv[1] !== 'object'; }).slice(0, 12);
            doc.getElementById('mIdxMetaList').innerHTML = metaEntries.length
                ? '<div class="m-kv-list">' + metaEntries.map(function (kv) {
                    return '<div class="m-kv-item"><span class="m-kv-key">' + esc(kv[0]) + '</span><span class="m-kv-val m-num">' + esc(kv[1]) + '</span></div>';
                }).join('') + '</div>'
                : '<div class="m-state-desc">暂无扩展指标</div>';
        } catch (err) {
            win.MUI.renderError(doc.getElementById('mIdxMetaList'), err.message);
        }
    });
})(window, document);
