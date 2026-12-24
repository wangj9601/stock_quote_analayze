/**
 * 移动端 ECharts 封装组件（m-chart.js）
 * - 复用 ../js/echarts.min.js
 * - 支持暗色券商基础配置、顶部吸顶十字线读数条（避免手指遮挡）、捏合/滑块缩放、横屏全屏看图、页面卸载自动 dispose()
 */
(function (win, doc) {
    'use strict';

    var instances = new Set();

    function cleanupAll() {
        instances.forEach(function (ctrl) {
            try { ctrl.dispose(); } catch (_) {}
        });
        instances.clear();
    }

    win.addEventListener('pagehide', cleanupAll);
    win.addEventListener('beforeunload', cleanupAll);

    function createChart(containerEl, options) {
        if (!containerEl) throw new Error('MChart: containerEl 不能为空');
        var opts = Object.assign({
            height: 260,
            showReadout: true,
            allowFullscreen: true,
            defaultReadout: '按住图表拖动查看明细',
            onReadout: null
        }, options || {});

        containerEl.classList.add('m-chart-box');
        containerEl.innerHTML =
            (opts.showReadout ? '<div class="m-chart-readout m-num"></div>' : '') +
            '<div class="m-chart-canvas" style="height:' + opts.height + 'px"></div>' +
            (opts.allowFullscreen ? '<button type="button" class="m-chart-fs-btn" aria-label="全屏看图">⛶</button>' : '');

        var readoutEl = containerEl.querySelector('.m-chart-readout');
        var canvasEl = containerEl.querySelector('.m-chart-canvas');
        var fsBtn = containerEl.querySelector('.m-chart-fs-btn');
        if (readoutEl) readoutEl.textContent = opts.defaultReadout;

        var chart = null;
        var resizeObserver = null;
        var isFullscreen = false;
        var disposed = false;

        function ensureChart() {
            if (disposed) return null;
            if (!chart && win.echarts) {
                chart = win.echarts.init(canvasEl, null, { renderer: 'canvas' });
                chart.on('updateAxisPointer', function (event) {
                    if (!readoutEl) return;
                    var axesInfo = event && event.axesInfo;
                    if (!axesInfo || !axesInfo.length) return;
                    var idx = axesInfo[0].value;
                    if (typeof opts.onReadout === 'function') {
                        var html = opts.onReadout(idx, event);
                        if (html != null) readoutEl.innerHTML = html;
                    }
                });
            }
            return chart;
        }

        function resize() {
            if (chart && !disposed) {
                try { chart.resize(); } catch (_) {}
            }
        }

        if (typeof ResizeObserver !== 'undefined') {
            resizeObserver = new ResizeObserver(function () {
                resize();
            });
            resizeObserver.observe(canvasEl);
        }
        var orientTimer = null;
        function onOrientationChange() {
            if (orientTimer) win.clearTimeout(orientTimer);
            orientTimer = win.setTimeout(resize, 180);
        }
        function onKeyDown(e) {
            if (e.key === 'Escape' && isFullscreen) {
                toggleFullscreen();
            }
        }
        win.addEventListener('orientationchange', onOrientationChange);
        doc.addEventListener('keydown', onKeyDown);

        function toggleFullscreen() {
            isFullscreen = !isFullscreen;
            containerEl.classList.toggle('m-chart-fullscreen', isFullscreen);
            if (win.MScrollLock) {
                if (isFullscreen) win.MScrollLock.lock('chart-fs');
                else win.MScrollLock.unlock('chart-fs');
            } else {
                doc.body.classList.toggle('m-scroll-locked', isFullscreen);
            }
            if (fsBtn) {
                fsBtn.textContent = isFullscreen ? '✕' : '⛶';
                fsBtn.setAttribute('aria-label', isFullscreen ? '退出全屏' : '全屏看图');
            }
            try {
                if (isFullscreen && win.screen && win.screen.orientation && win.screen.orientation.lock) {
                    win.screen.orientation.lock('landscape').catch(function () {});
                } else if (!isFullscreen && win.screen && win.screen.orientation && win.screen.orientation.unlock) {
                    win.screen.orientation.unlock();
                }
            } catch (_) {}
            win.setTimeout(resize, 120);
            win.setTimeout(resize, 360);
        }

        if (fsBtn) {
            fsBtn.addEventListener('click', toggleFullscreen);
        }

        var ctrl = {
            setOption: function (option, notMerge) {
                var c = ensureChart();
                if (!c) return;
                var base = {
                    backgroundColor: 'transparent',
                    animation: false,
                    textStyle: { color: '#9aa5b5', fontSize: 11 }
                };
                c.setOption(Object.assign(base, option || {}), notMerge !== false);
            },
            setReadout: function (html) {
                if (readoutEl) readoutEl.innerHTML = html;
            },
            showLoading: function (text) {
                var c = ensureChart();
                if (c) {
                    c.showLoading('default', {
                        text: text || '加载中...',
                        color: '#e5b342',
                        textColor: '#9aa5b5',
                        maskColor: 'rgba(11,14,20,0.65)'
                    });
                }
            },
            hideLoading: function () {
                if (chart) chart.hideLoading();
            },
            resize: resize,
            toggleFullscreen: toggleFullscreen,
            getInstance: function () { return ensureChart(); },
            dispose: function () {
                if (disposed) return;
                disposed = true;
                if (isFullscreen) {
                    containerEl.classList.remove('m-chart-fullscreen');
                    if (win.MScrollLock) win.MScrollLock.unlock('chart-fs');
                    else doc.body.classList.remove('m-scroll-locked');
                }
                if (resizeObserver) resizeObserver.disconnect();
                if (orientTimer) win.clearTimeout(orientTimer);
                win.removeEventListener('orientationchange', onOrientationChange);
                doc.removeEventListener('keydown', onKeyDown);
                if (chart) {
                    try { chart.dispose(); } catch (_) {}
                    chart = null;
                }
                instances.delete(ctrl);
            }
        };

        instances.add(ctrl);
        return ctrl;
    }

    win.MChart = {
        create: createChart,
        disposeAll: cleanupAll
    };
})(window, document);
