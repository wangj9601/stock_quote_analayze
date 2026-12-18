/**
 * 移动端板块详情页控制器（m/js/board_detail.js）
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };
    var params = new URLSearchParams(win.location.search || '');
    var code = (params.get('code') || params.get('board_code') || '').trim();
    var name = (params.get('name') || params.get('board_name') || '').trim();
    var kind = (params.get('kind') || params.get('board_type') || params.get('board_kind') || 'industry').trim().toLowerCase();
    var source = (params.get('board_code_source') || 'tonghuashun').trim() || 'tonghuashun';
    if (kind !== 'concept') kind = 'industry';

    function unwrapStocks(res) {
        if (!res) return { list: [], meta: {} };
        var d = res.data != null ? res.data : res;
        if (Array.isArray(d)) return { list: d, meta: {} };
        if (Array.isArray(d.stocks)) return { list: d.stocks, meta: d };
        if (Array.isArray(d.items)) return { list: d.items, meta: d };
        if (Array.isArray(d.top_stocks)) return { list: d.top_stocks, meta: d };
        return { list: [], meta: (d && typeof d === 'object') ? d : {} };
    }

    doc.addEventListener('DOMContentLoaded', async function () {
        win.MShell.mountSecondary({
            title: name || code || '板块详情',
            subtitle: (kind === 'concept' ? '概念板块' : '行业板块') + (code ? (' · ' + code) : '')
        });

        doc.getElementById('mBoardHeaderCard').innerHTML =
            '<div style="font-size:18px;font-weight:700">' + esc(name || code || '板块') + '</div>' +
            '<div style="font-size:12px;color:var(--m-text-muted);margin-top:4px;">代码：' + esc(code || '--') + ' · 类型：' + (kind === 'concept' ? '概念板块' : '行业板块') + '</div>';

        var quoteBox = doc.getElementById('mBoardQuote');
        var flowBox = doc.getElementById('mBoardFlow');
        var box = doc.getElementById('mBoardMembers');
        win.MUI.renderSkeleton(quoteBox, 2, 'lines');
        win.MUI.renderSkeleton(flowBox, 2, 'lines');
        win.MUI.renderSkeleton(box, 5, 'lines');

        if (!code && !name) {
            win.MUI.renderEmpty(quoteBox, '缺少板块代码');
            win.MUI.renderEmpty(flowBox, '缺少板块代码');
            win.MUI.renderEmpty(box, '请从行情或分析页带 board_code 进入');
            return;
        }

        try {
            var boardPath = kind === 'concept' ? 'concept_board' : 'industry_board';
            var q = new URLSearchParams({
                page: '1',
                page_size: '80',
                board_code_source: source
            });
            if (name) q.set('board_name', name);
            var url = '/api/market/' + boardPath + '/' + encodeURIComponent(code || name) + '/stocks?' + q.toString();
            var res = await win.MApi.get(url, { skipRedirect: true });
            var parsed = unwrapStocks(res);
            var list = parsed.list;
            var meta = parsed.meta || {};

            var displayName = meta.board_name || name || code;
            var displayCode = meta.board_code || code;
            if (displayName) {
                win.MShell.mountSecondary({
                    title: displayName,
                    subtitle: (kind === 'concept' ? '概念板块' : '行业板块') + ' · ' + (displayCode || '')
                });
                doc.getElementById('mBoardHeaderCard').innerHTML =
                    '<div style="font-size:18px;font-weight:700">' + esc(displayName) + '</div>' +
                    '<div style="font-size:12px;color:var(--m-text-muted);margin-top:4px;">代码：' + esc(displayCode || '--') +
                    ' · 来源：' + esc(meta.board_code_source_label || source) + '</div>';
            }

            var pct = meta.board_change_percent_est;
            var pctCls = win.MFormat.trendClass(pct);
            quoteBox.innerHTML =
                '<div class="m-kv-list">' +
                    '<div class="m-kv-item"><span class="m-kv-key">估算涨跌幅</span><span class="m-kv-val m-num ' + pctCls + '">' + win.MFormat.pct(pct) + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">成分股数</span><span class="m-kv-val m-num">' + (meta.total != null ? meta.total : list.length) + '</span></div>' +
                    '<div class="m-kv-item"><span class="m-kv-key">数据源</span><span class="m-kv-val">' + esc(meta.data_source || meta.board_code_source_label || '--') + '</span></div>' +
                '</div>';

            // 资金流（按板代码查近几日）
            try {
                var flowRes = await win.MApi.get(
                    '/api/board_fund_flow/daily?board_code=' + encodeURIComponent(displayCode || code) +
                    '&board_kind=' + encodeURIComponent(kind) +
                    '&board_code_source=' + encodeURIComponent(meta.board_code_source || source) +
                    '&days=8',
                    { skipRedirect: true }
                ).catch(function () { return null; });
                var flowItems = [];
                if (flowRes) {
                    if (Array.isArray(flowRes.data)) flowItems = flowRes.data;
                    else if (flowRes.data && Array.isArray(flowRes.data.items)) flowItems = flowRes.data.items;
                    else if (flowRes.data && Array.isArray(flowRes.data.series)) flowItems = flowRes.data.series.slice().reverse();
                }
                if (!flowItems.length) {
                    win.MUI.renderEmpty(flowBox, '暂无板块资金流数据');
                } else {
                    flowBox.innerHTML = '<div class="m-kv-list">' + flowItems.slice(0, 8).map(function (r) {
                        var net = r.main_net_inflow != null ? r.main_net_inflow : r.net_inflow;
                        return '<div class="m-kv-item"><span class="m-kv-key m-num">' + esc(r.trade_date || r.date || '--') + '</span>' +
                            '<span class="m-kv-val m-num ' + win.MFormat.trendClass(net) + '">主力 ' + win.MFormat.amount(net) + '</span></div>';
                    }).join('') + '</div>';
                }
            } catch (_) {
                win.MUI.renderEmpty(flowBox, '暂无板块资金流数据');
            }

            var total = meta.total != null ? meta.total : list.length;
            doc.getElementById('mBoardCount').textContent = '共 ' + total + ' 只';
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
                    var sp = s.change_percent != null ? s.change_percent : s.pct_chg;
                    var a = doc.createElement('a');
                    a.className = 'm-quote-row';
                    a.style.padding = '10px 0';
                    a.style.background = 'transparent';
                    a.href = '/m/stock.html?code=' + encodeURIComponent(sc) + '&name=' + encodeURIComponent(sn);
                    a.innerHTML =
                        '<div style="min-width:0"><div class="m-quote-name">' + esc(sn) + '</div><div class="m-quote-code m-num">' + esc(sc) + '</div></div>' +
                        '<div class="m-quote-mid"><div class="m-quote-price m-num">' + win.MFormat.price(price) + '</div></div>' +
                        '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(sp) + '">' + win.MFormat.pct(sp) + '</div>';
                    return a;
                }
            });
        } catch (err) {
            win.MUI.renderError(quoteBox, err.message);
            win.MUI.renderEmpty(flowBox, '加载失败');
            win.MUI.renderError(box, err.message);
        }
    });
})(window, document);
