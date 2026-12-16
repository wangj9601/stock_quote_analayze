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
                var d = r.date || r.trade_date || '--';
                var card = doc.createElement('div');
                card.className = 'm-card';
                var keys = Object.keys(r).filter(function (k) {
                    return k.toLowerCase().indexOf(curCat) !== -1 && r[k] != null;
                }).slice(0, 4);
                if (!keys.length) keys = Object.keys(r).filter(function (k) { return k !== 'date' && k !== 'trade_date' && r[k] != null; }).slice(0, 4);
                card.innerHTML =
                    '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">' +
                        '<span class="m-num" style="font-weight:700">' + esc(d) + '</span>' +
                        '<a class="m-chip" style="height:26px;" href="/m/indicator_details.html?code=' + encodeURIComponent(code) + '&date=' + encodeURIComponent(d) + '">当日详情 ›</a>' +
                    '</div>' +
                    '<div class="m-grid-2">' + keys.map(function (k) {
                        return '<div style="font-size:12px;"><span style="color:var(--m-text-muted)">' + esc(k) + '：</span><span class="m-num">' + esc(r[k]) + '</span></div>';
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
                '&start_date=' + start.toISOString().split('T')[0] +
                '&end_date=' + end.toISOString().split('T')[0];
            var res = await win.MApi.get(url, { skipRedirect: true });
            cachedRows = (res && Array.isArray(res.data)) ? res.data : [];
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
