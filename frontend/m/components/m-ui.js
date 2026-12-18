/**
 * 移动端基础 UI 反馈与长列表分批加载组件（m-ui.js）
 * 包含：骨架屏、顶部 Toast、空态/错误重试占位、触底分批加载控制器
 */
(function (win, doc) {
    'use strict';

    var toastWrap = null;

    function ensureToastWrap() {
        if (toastWrap && doc.body.contains(toastWrap)) return toastWrap;
        toastWrap = doc.createElement('div');
        toastWrap.className = 'm-toast-wrap';
        toastWrap.setAttribute('aria-live', 'polite');
        doc.body.appendChild(toastWrap);
        return toastWrap;
    }

    function toast(message, type, durationMs) {
        var wrap = ensureToastWrap();
        var item = doc.createElement('div');
        item.className = 'm-toast' + (type ? ' m-toast-' + type : '');
        item.textContent = String(message || '');
        wrap.appendChild(item);
        win.setTimeout(function () {
            if (item.parentNode) item.parentNode.removeChild(item);
        }, typeof durationMs === 'number' ? durationMs : 2400);
    }

    function renderSkeleton(container, count, kind) {
        if (!container) return;
        var n = count || 4;
        var html = '';
        for (var i = 0; i < n; i++) {
            if (kind === 'lines') {
                html += '<div class="m-skeleton m-skeleton-line" style="width:' + (95 - (i % 3) * 14) + '%"></div>';
            } else {
                html += '<div class="m-skeleton m-skeleton-card"></div>';
            }
        }
        container.innerHTML = html;
    }

    function renderEmpty(container, title, desc) {
        if (!container) return;
        var esc = win.MFormat ? win.MFormat.escapeHtml : function (s) { return String(s || ''); };
        container.innerHTML =
            '<div class="m-state-box">' +
                '<div class="m-state-icon">○</div>' +
                '<div class="m-state-title">' + esc(title || '暂无数据') + '</div>' +
                (desc ? '<div class="m-state-desc">' + esc(desc) + '</div>' : '') +
            '</div>';
    }

    function renderError(container, message, onRetry) {
        if (!container) return;
        var esc = win.MFormat ? win.MFormat.escapeHtml : function (s) { return String(s || ''); };
        container.innerHTML =
            '<div class="m-state-box">' +
                '<div class="m-state-icon m-up">!</div>' +
                '<div class="m-state-title">加载失败</div>' +
                '<div class="m-state-desc">' + esc(message || '网络异常，请稍后重试') + '</div>' +
                (typeof onRetry === 'function' ? '<button type="button" class="m-btn m-btn-ghost m-retry-btn">重试</button>' : '') +
            '</div>';
        if (typeof onRetry === 'function') {
            var btn = container.querySelector('.m-retry-btn');
            if (btn) btn.addEventListener('click', onRetry);
        }
    }

    /**
     * 长列表触底分批渲染控制器（防止低端手机浏览器卡顿）
     * @param {Object} cfg { container, items, batchSize=40, renderItem(item, idx), emptyTitle, emptyDesc }
     */
    function createBatchList(cfg) {
        var container = cfg.container;
        var batchSize = cfg.batchSize || 40;
        var items = Array.isArray(cfg.items) ? cfg.items : [];
        var rendered = 0;
        var observer = null;
        var sentinel = null;

        function destroy() {
            if (observer) {
                observer.disconnect();
                observer = null;
            }
            if (sentinel && sentinel.parentNode) {
                sentinel.parentNode.removeChild(sentinel);
            }
            sentinel = null;
        }

        function appendNextBatch() {
            if (!container || rendered >= items.length) {
                if (sentinel) sentinel.textContent = items.length ? '已加载全部 ' + items.length + ' 条' : '';
                if (observer) observer.disconnect();
                return;
            }
            var end = Math.min(rendered + batchSize, items.length);
            var frag = doc.createDocumentFragment();
            var tmp = doc.createElement('div');
            for (var i = rendered; i < end; i++) {
                var res = cfg.renderItem(items[i], i);
                if (typeof res === 'string') {
                    tmp.innerHTML = res;
                    while (tmp.firstChild) frag.appendChild(tmp.firstChild);
                } else if (res instanceof Node) {
                    frag.appendChild(res);
                }
            }
            if (sentinel && sentinel.parentNode === container) {
                container.insertBefore(frag, sentinel);
            } else {
                container.appendChild(frag);
            }
            rendered = end;
            if (rendered >= items.length) {
                if (sentinel) sentinel.textContent = '已加载全部 ' + items.length + ' 条';
                if (observer) observer.disconnect();
            } else if (sentinel) {
                sentinel.textContent = '加载更多 (' + rendered + '/' + items.length + ')';
            }
        }

        function setItems(nextItems) {
            destroy();
            items = Array.isArray(nextItems) ? nextItems : [];
            rendered = 0;
            if (!container) return;
            container.innerHTML = '';
            if (!items.length) {
                renderEmpty(container, cfg.emptyTitle || '暂无记录', cfg.emptyDesc || '');
                return;
            }
            sentinel = doc.createElement('div');
            sentinel.style.cssText = 'text-align:center;padding:14px 12px;font-size:12px;color:var(--m-text-muted);cursor:pointer;';
            sentinel.addEventListener('click', appendNextBatch);
            container.appendChild(sentinel);

            appendNextBatch();

            if (rendered < items.length && typeof IntersectionObserver !== 'undefined') {
                observer = new IntersectionObserver(function (entries) {
                    if (entries.some(function (e) { return e.isIntersecting; })) {
                        appendNextBatch();
                    }
                }, { rootMargin: '160px 0px' });
                observer.observe(sentinel);
            }
        }

        // 空数组也必须走 setItems，否则会残留骨架屏/旧列表，永远不出现空态
        setItems(items);

        return {
            setItems: setItems,
            appendNextBatch: appendNextBatch,
            destroy: destroy
        };
    }

    win.MUI = {
        toast: toast,
        renderSkeleton: renderSkeleton,
        renderEmpty: renderEmpty,
        renderError: renderError,
        createBatchList: createBatchList
    };
})(window, document);
