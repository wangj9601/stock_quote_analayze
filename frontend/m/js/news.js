/**
 * 移动端资讯页控制器（m/js/news.js）
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };
    var currentCat = '';
    var newsPage = 1;
    var newsItems = [];
    var newsTotal = 0;
    var newsBatchCtrl = null;

    async function openNewsDetail(item) {
        var drawer = win.MDrawer.open({
            title: item.title || '资讯正文',
            full: true,
            content: '<div id="mNewsDetailBody"></div>'
        });
        var body = drawer.bodyEl.querySelector('#mNewsDetailBody');
        win.MUI.renderSkeleton(body, 6, 'lines');

        var detail = item;
        if (item.id && !item.content) {
            try {
                var res = await win.MApi.get('/api/news/detail/' + encodeURIComponent(item.id), { skipRedirect: true });
                if (res && (res.data || res.content)) detail = res.data || res;
            } catch (_) {}
        }
        var content = detail.content || detail.summary || detail.description || '暂无正文内容';
        body.innerHTML =
            '<div style="font-size:17px;font-weight:700;line-height:1.45;margin-bottom:8px;">' + esc(detail.title || item.title) + '</div>' +
            '<div style="font-size:12px;color:var(--m-text-muted);margin-bottom:14px;">' +
                esc([detail.source, detail.publish_time || detail.created_at].filter(Boolean).join(' · ')) +
            '</div>' +
            '<div style="font-size:14px;line-height:1.75;color:var(--m-text);white-space:pre-wrap;">' + esc(content) + '</div>';
    }

    async function loadCategories() {
        var wrap = doc.getElementById('mNewsCats');
        try {
            var res = await win.MApi.get('/api/news/categories', { skipRedirect: true });
            var cats = (res && Array.isArray(res.data)) ? res.data : (Array.isArray(res) ? res : []);
            var html = '<button type="button" class="m-chip active" data-cat="">全部资讯</button>' +
                cats.map(function (c) {
                    var val = typeof c === 'string' ? c : (c.key || c.id || c.name);
                    var label = typeof c === 'string' ? c : (c.name || c.label || val);
                    return '<button type="button" class="m-chip" data-cat="' + esc(val) + '">' + esc(label) + '</button>';
                }).join('');
            wrap.innerHTML = html;
            wrap.querySelectorAll('[data-cat]').forEach(function (btn) {
                btn.addEventListener('click', function () {
                    currentCat = btn.dataset.cat;
                    wrap.querySelectorAll('[data-cat]').forEach(function (b) { b.classList.toggle('active', b === btn); });
                    loadNewsList(false);
                });
            });
        } catch (_) {}
    }

    async function loadNewsList(append) {
        var box = doc.getElementById('mNewsList');
        if (!append) {
            newsPage = 1;
            newsItems = [];
            win.MUI.renderSkeleton(box, 5, 'cards');
        }
        try {
            var q = new URLSearchParams({ page: newsPage, page_size: 40 });
            if (currentCat) q.set('category_id', currentCat);
            var res = await win.MApi.get('/api/news/list?' + q.toString(), { skipRedirect: true });
            var list = win.MParse.pickList(res);
            newsTotal = (res && (res.total || (res.data && res.data.total))) || (append ? newsItems.length + list.length : list.length);
            newsItems = append ? newsItems.concat(list) : list;
            if (!newsItems.length) {
                win.MUI.renderEmpty(box, '暂无资讯');
                return;
            }
            if (newsBatchCtrl) {
                newsBatchCtrl.destroy();
                newsBatchCtrl = null;
            }
            box.innerHTML = '';
            newsBatchCtrl = win.MUI.createBatchList({
                container: box,
                items: newsItems,
                batchSize: 25,
                renderItem: function (n) {
                    var card = doc.createElement('article');
                    card.className = 'm-card';
                    card.style.cursor = 'pointer';
                    card.innerHTML =
                        '<div style="font-size:15px;font-weight:600;line-height:1.45;margin-bottom:6px;">' + esc(n.title || '--') + '</div>' +
                        (n.summary ? '<div style="font-size:12px;color:var(--m-text-secondary);line-height:1.5;margin-bottom:8px;">' + esc(String(n.summary).slice(0, 90)) + '</div>' : '') +
                        '<div style="display:flex;justify-content:space-between;font-size:11px;color:var(--m-text-muted);">' +
                            '<span>' + esc(n.source || n.category || '财经') + '</span>' +
                            '<span class="m-num">' + esc(n.publish_time || n.created_at || '') + '</span>' +
                        '</div>';
                    card.addEventListener('click', function () { openNewsDetail(n); });
                    return card;
                }
            });
            if (newsItems.length < newsTotal || list.length >= 40) {
                if (list.length >= 40 && newsTotal <= newsItems.length) newsTotal = newsItems.length + 1;
                var more = doc.createElement('button');
                more.type = 'button';
                more.className = 'm-btn m-btn-ghost m-btn-block';
                more.textContent = '加载更多';
                more.addEventListener('click', function () {
                    newsPage += 1;
                    loadNewsList(true);
                });
                box.appendChild(more);
            }
        } catch (err) {
            win.MUI.renderError(box, err.message, function () { loadNewsList(false); });
        }
    }

    doc.addEventListener('DOMContentLoaded', function () {
        win.MShell.mountPrimary({ activeTab: 'more', title: '资讯' });
        loadCategories();
        loadNewsList(false);
    });
})(window, document);
