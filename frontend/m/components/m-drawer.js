/**
 * 移动端通用底部/全屏二级抽屉组件（m-drawer.js）
 * 支持：半屏/全屏模式、遮罩点击关闭、下拉手势关闭、背景滚动锁定、自定义底部操作栏
 */
(function (win, doc) {
    'use strict';

    var activeCount = 0;

    function lockBodyScroll() {
        activeCount++;
        if (activeCount === 1) {
            doc.body.classList.add('m-scroll-locked');
        }
    }

    function unlockBodyScroll() {
        activeCount = Math.max(0, activeCount - 1);
        if (activeCount === 0) {
            doc.body.classList.remove('m-scroll-locked');
        }
    }

    function openDrawer(options) {
        var opts = Object.assign({
            title: '',
            content: '',
            full: false,
            footerHtml: '',
            onClose: null,
            closeOnBackdrop: true
        }, options || {});

        var backdrop = doc.createElement('div');
        backdrop.className = 'm-drawer-backdrop';

        var drawer = doc.createElement('section');
        drawer.className = 'm-drawer' + (opts.full ? ' m-drawer-full' : '');
        drawer.setAttribute('role', 'dialog');
        drawer.setAttribute('aria-modal', 'true');
        if (opts.title) drawer.setAttribute('aria-label', opts.title);

        drawer.innerHTML =
            '<div class="m-drawer-handle-area"><div class="m-drawer-handle"></div></div>' +
            '<div class="m-drawer-header">' +
                '<div class="m-drawer-title"></div>' +
                '<button type="button" class="m-drawer-close" aria-label="关闭">×</button>' +
            '</div>' +
            '<div class="m-drawer-body"></div>' +
            (opts.footerHtml ? '<div class="m-drawer-footer">' + opts.footerHtml + '</div>' : '');

        var titleEl = drawer.querySelector('.m-drawer-title');
        var bodyEl = drawer.querySelector('.m-drawer-body');
        var closeBtn = drawer.querySelector('.m-drawer-close');
        var handleArea = drawer.querySelector('.m-drawer-handle-area');

        titleEl.textContent = opts.title || '';
        if (typeof opts.content === 'string') {
            bodyEl.innerHTML = opts.content;
        } else if (opts.content instanceof Node) {
            bodyEl.appendChild(opts.content);
        }

        doc.body.appendChild(backdrop);
        doc.body.appendChild(drawer);
        lockBodyScroll();

        var closed = false;
        function close() {
            if (closed) return;
            closed = true;
            backdrop.classList.remove('open');
            drawer.classList.remove('open');
            drawer.style.transform = '';
            win.removeEventListener('keydown', onKeyDown);
            win.setTimeout(function () {
                if (backdrop.parentNode) backdrop.parentNode.removeChild(backdrop);
                if (drawer.parentNode) drawer.parentNode.removeChild(drawer);
                unlockBodyScroll();
                if (typeof opts.onClose === 'function') opts.onClose();
            }, 220);
        }

        function onKeyDown(e) {
            if (e.key === 'Escape') close();
        }
        win.addEventListener('keydown', onKeyDown);

        closeBtn.addEventListener('click', close);
        if (opts.closeOnBackdrop) {
            backdrop.addEventListener('click', close);
        }

        // 下拉手势关闭
        var startY = 0;
        var currentY = 0;
        var dragging = false;

        function onTouchStart(e) {
            if (!e.touches || e.touches.length !== 1) return;
            var fromHandle = handleArea.contains(e.target) || e.target.closest('.m-drawer-header');
            if (!fromHandle && bodyEl.scrollTop > 0) return;
            startY = e.touches[0].clientY;
            currentY = startY;
            dragging = true;
            drawer.style.transition = 'none';
        }

        function onTouchMove(e) {
            if (!dragging || !e.touches || e.touches.length !== 1) return;
            currentY = e.touches[0].clientY;
            var delta = currentY - startY;
            if (delta > 0) {
                drawer.style.transform = 'translateY(' + delta + 'px)';
            }
        }

        function onTouchEnd() {
            if (!dragging) return;
            dragging = false;
            drawer.style.transition = '';
            var delta = currentY - startY;
            if (delta > 90) {
                close();
            } else {
                drawer.style.transform = '';
            }
        }

        drawer.addEventListener('touchstart', onTouchStart, { passive: true });
        drawer.addEventListener('touchmove', onTouchMove, { passive: true });
        drawer.addEventListener('touchend', onTouchEnd, { passive: true });

        // 下一帧触发入场动画
        win.requestAnimationFrame(function () {
            backdrop.classList.add('open');
            drawer.classList.add('open');
        });

        return {
            el: drawer,
            bodyEl: bodyEl,
            footerEl: drawer.querySelector('.m-drawer-footer'),
            setTitle: function (t) { titleEl.textContent = t || ''; },
            setContent: function (htmlOrNode) {
                if (typeof htmlOrNode === 'string') {
                    bodyEl.innerHTML = htmlOrNode;
                } else if (htmlOrNode instanceof Node) {
                    bodyEl.innerHTML = '';
                    bodyEl.appendChild(htmlOrNode);
                }
            },
            close: close
        };
    }

    win.MDrawer = {
        open: openDrawer
    };
})(window, document);
