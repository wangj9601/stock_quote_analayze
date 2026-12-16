/**
 * 移动端单个指标明细页控制器（m/js/indicator_details.js）
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };
    var params = new URLSearchParams(win.location.search || '');
    var code = (params.get('code') || '').trim();
    var date = (params.get('date') || '').trim();

    doc.addEventListener('DOMContentLoaded', async function () {
        win.MShell.mountSecondary({ title: '指标明细', subtitle: [code, date].filter(Boolean).join(' · ') });
        var box = doc.getElementById('mIndDetailBody');
        if (!code) {
            win.MUI.renderEmpty(box, '缺少股票代码');
            return;
        }
        win.MUI.renderSkeleton(box, 5, 'lines');
        try {
            var q = 'code=' + encodeURIComponent(code) + (date ? '&date=' + encodeURIComponent(date) : '');
            var res = await win.MApi.get('/api/admin/indicators/details?' + q, { skipRedirect: true });
            var data = (res && res.data) ? res.data : res;
            if (!data || typeof data !== 'object') {
                win.MUI.renderEmpty(box, '暂无指标明细');
                return;
            }
            var entries = Object.entries(data).filter(function (kv) { return kv[1] != null && typeof kv[1] !== 'object'; });
            box.innerHTML = '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">全量指标数值</div><div class="m-kv-list">' +
                entries.map(function (kv) {
                    return '<div class="m-kv-item"><span class="m-kv-key">' + esc(kv[0]) + '</span><span class="m-kv-val m-num">' + esc(kv[1]) + '</span></div>';
                }).join('') + '</div></div>';
        } catch (err) {
            win.MUI.renderError(box, err.message);
        }
    });
})(window, document);
