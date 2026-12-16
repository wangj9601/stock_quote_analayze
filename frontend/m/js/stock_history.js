/**
 * 移动端历史行情页控制器（m/js/stock_history.js）
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };
    var params = new URLSearchParams(win.location.search || '');
    var code = (params.get('code') || params.get('symbol') || '').trim();
    var name = (params.get('name') || '').trim();
    var days = 30;

    function fmtDate(d) {
        return d.toISOString().split('T')[0];
    }

    function openRowDrawer(r) {
        var rows = [
            ['交易日期', r.date || r.trade_date || '--'],
            ['开盘价', win.MFormat.price(r.open)],
            ['最高价', win.MFormat.price(r.high)],
            ['最低价', win.MFormat.price(r.low)],
            ['收盘价', win.MFormat.price(r.close)],
            ['涨跌幅', win.MFormat.pct(r.change_percent != null ? r.change_percent : r.pct_chg)],
            ['涨跌额', win.MFormat.signed(r.change != null ? r.change : r.change_amount)],
            ['成交量', win.MFormat.volume(r.volume)],
            ['成交额', win.MFormat.amount(r.amount != null ? r.amount : r.turnover)],
            ['换手率', r.turnover_rate != null ? (win.MFormat.price(r.turnover_rate) + '%') : '--'],
            ['振幅', r.amplitude != null ? (win.MFormat.price(r.amplitude) + '%') : '--']
        ];
        win.MDrawer.open({
            title: (name || code) + ' · ' + (r.date || r.trade_date || ''),
            content: '<div class="m-kv-list">' + rows.map(function (kv) {
                return '<div class="m-kv-item"><span class="m-kv-key">' + kv[0] + '</span><span class="m-kv-val m-num">' + esc(kv[1]) + '</span></div>';
            }).join('') + '</div>'
        });
    }

    async function loadHistory() {
        var box = doc.getElementById('mHistContainer');
        if (!code) {
            win.MUI.renderEmpty(box, '缺少股票代码', '请从个股详情页进入历史行情');
            return;
        }
        win.MUI.renderSkeleton(box, 6, 'lines');
        var end = new Date();
        var start = new Date(end.getTime() - days * 86400000);
        try {
            var url = '/api/stock/history?code=' + encodeURIComponent(code) +
                '&start_date=' + fmtDate(start) + '&end_date=' + fmtDate(end) + '&page=1&size=200';
            var res = await win.MApi.get(url, { skipRedirect: true });
            var list = (res && Array.isArray(res.data)) ? res.data : (Array.isArray(res && res.items) ? res.items : []);
            if (!list.length) {
                win.MUI.renderEmpty(box, '该区间暂无历史行情数据');
                return;
            }
            box.innerHTML =
                '<table class="m-table-4">' +
                    '<thead><tr><th>日期</th><th>收盘</th><th>涨跌幅</th><th>成交额</th></tr></thead>' +
                    '<tbody id="mHistTbody"></tbody>' +
                '</table>';
            var tbody = doc.getElementById('mHistTbody');
            list.forEach(function (r) {
                var pct = r.change_percent != null ? r.change_percent : r.pct_chg;
                var tr = doc.createElement('tr');
                tr.innerHTML =
                    '<td class="m-num">' + esc(r.date || r.trade_date || '--') + '</td>' +
                    '<td class="m-num" style="font-weight:600">' + win.MFormat.price(r.close) + '</td>' +
                    '<td class="m-num ' + win.MFormat.trendClass(pct) + '" style="font-weight:600">' + win.MFormat.pct(pct) + '</td>' +
                    '<td class="m-num" style="color:var(--m-text-secondary)">' + win.MFormat.amount(r.amount != null ? r.amount : r.turnover) + '</td>';
                tr.addEventListener('click', function () { openRowDrawer(r); });
                tbody.appendChild(tr);
            });
        } catch (err) {
            win.MUI.renderError(box, err.message, loadHistory);
        }
    }

    doc.addEventListener('DOMContentLoaded', function () {
        win.MShell.mountSecondary({
            title: (name || code || '历史行情') + ' · 历史',
            subtitle: code
        });
        doc.querySelectorAll('#mHistRangeBar [data-days]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                doc.querySelectorAll('#mHistRangeBar [data-days]').forEach(function (b) { b.classList.remove('active'); });
                btn.classList.add('active');
                days = Number(btn.dataset.days) || 30;
                loadHistory();
            });
        });
        loadHistory();
    });
})(window, document);
