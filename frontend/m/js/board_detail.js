/**
 * 移动端板块详情页控制器（m/js/board_detail.js）
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };
    var params = new URLSearchParams(win.location.search || '');
    var code = (params.get('code') || params.get('board_code') || '').trim();
    var name = (params.get('name') || params.get('board_name') || '').trim();
    var kind = (params.get('kind') || params.get('board_type') || 'industry').trim();

    doc.addEventListener('DOMContentLoaded', async function () {
        win.MShell.mountSecondary({
            title: name || code || '板块详情',
            subtitle: (kind === 'concept' ? '概念板块' : '行业板块') + (code ? (' · ' + code) : '')
        });

        doc.getElementById('mBoardHeaderCard').innerHTML =
            '<div style="font-size:18px;font-weight:700">' + esc(name || code || '板块') + '</div>' +
            '<div style="font-size:12px;color:var(--m-text-muted);margin-top:4px;">代码：' + esc(code || '--') + ' · 类型：' + (kind === 'concept' ? '概念板块' : '行业板块') + '</div>';

        var box = doc.getElementById('mBoardMembers');
        win.MUI.renderSkeleton(box, 5, 'lines');

        try {
            var boardPath = kind === 'concept' ? 'concept_board' : 'industry_board';
            var q = new URLSearchParams({ page: '1', page_size: '80', board_code_source: 'tonghuashun' });
            if (name) q.set('board_name', name);
            var url = '/api/market/' + boardPath + '/' + encodeURIComponent(code || name) + '/stocks?' + q.toString();
            var res = await win.MApi.get(url, { skipRedirect: true });
            var list = (res && Array.isArray(res.data)) ? res.data : (Array.isArray(res && res.items) ? res.items : []);
            doc.getElementById('mBoardCount').textContent = '共 ' + list.length + ' 只';
            if (!list.length) {
                win.MUI.renderEmpty(box, '暂无成分股数据');
                return;
            }
            box.innerHTML = '';
            win.MUI.createBatchList({
                container: box,
                items: list,
                batchSize: 40,
                renderItem: function (s) {
                    var sc = s.code || s.stock_code || '';
                    var sn = s.name || s.stock_name || sc;
                    var price = s.current_price != null ? s.current_price : (s.current != null ? s.current : s.close);
                    var pct = s.change_percent != null ? s.change_percent : s.pct_chg;
                    var a = doc.createElement('a');
                    a.className = 'm-quote-row';
                    a.style.padding = '10px 0';
                    a.style.background = 'transparent';
                    a.href = '/m/stock.html?code=' + encodeURIComponent(sc) + '&name=' + encodeURIComponent(sn);
                    a.innerHTML =
                        '<div style="min-width:0"><div class="m-quote-name">' + esc(sn) + '</div><div class="m-quote-code m-num">' + esc(sc) + '</div></div>' +
                        '<div class="m-quote-mid"><div class="m-quote-price m-num">' + win.MFormat.price(price) + '</div></div>' +
                        '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(pct) + '">' + win.MFormat.pct(pct) + '</div>';
                    return a;
                }
            });
        } catch (err) {
            win.MUI.renderError(box, err.message);
        }
    });
})(window, document);
