/**
 * 首屏分辨率判定与同域无损分流路由（同步加载于 <head> 顶部）
 * 规则：
 * 1. 仅手机竖屏/横屏自动进入 /m/<page>.html；iPad（含 iPad mini 744x1133）与 PC 保持桌面版。
 * 2. 支持 ?view=desktop|mobile|auto 强参，并持久化至 localStorage['bf_ui_mode']。
 * 3. 仅对 28 个正式业务页生效，测试/预览页不自动跳转；仅当 target !== current 时 replace，防死循环。
 */
(function (win, doc) {
    'use strict';

    var MODE_KEY = 'bf_ui_mode';
    var ALLOWED_PAGES = {
        'login.html': 1,
        'index.html': 1,
        'watchlist.html': 1,
        'markets.html': 1,
        'stock.html': 1,
        'profile.html': 1,
        'screening.html': 1,
        'analysis.html': 1,
        'trade.html': 1,
        'recommend.html': 1,
        'news.html': 1,
        'stock_history.html': 1,
        'index_detail.html': 1,
        'board_detail.html': 1,
        'indicator_data.html': 1,
        'indicator_details.html': 1,
        'stock_csb_trace.html': 1,
        'stock_cupb_trace.html': 1,
        'stock_gms_trace.html': 1,
        'stock_rpe_trace.html': 1,
        'stock_rs_trace.html': 1,
        'stock_sbbr_trace.html': 1,
        'stock_smc_trace.html': 1,
        'stock_urt_trace.html': 1,
        'stock_urt_score_detail.html': 1,
        'stock_gms_score_detail.html': 1,
        'stock_csb_score_detail.html': 1,
        'stock_sbbr_score_detail.html': 1,
        'stock_rpe_score_detail.html': 1,
        'stock_smc_score_detail.html': 1,
        'agent.html': 1,
        'stock_vsb_trace.html': 1,
        'five_day_change_calculator.html': 1,
        'triple_volume_observe.html': 1
    };

    // 渐进式灰度清单：null 表示全部 28 个白名单页面均已就绪并开放自动分流；
    // 对象映射时仅对清单内已交付页面启用自动跳转，避免未完成页 404。
    var READY_PAGES = null;

    function safeGetMode() {
        try {
            var v = win.localStorage.getItem(MODE_KEY);
            if (v === 'desktop' || v === 'mobile' || v === 'auto') return v;
        } catch (_) {}
        return 'auto';
    }

    function safeSetMode(mode) {
        if (mode !== 'desktop' && mode !== 'mobile' && mode !== 'auto') return;
        try {
            win.localStorage.setItem(MODE_KEY, mode);
        } catch (_) {}
    }

    function parseLocation() {
        var pathname = win.location.pathname || '/';
        var isMobile = /^\/m(\/|$)/.test(pathname);
        var rel = isMobile ? pathname.replace(/^\/m\/?/, '') : pathname.replace(/^\/+/, '');
        if (!rel || rel === '/') rel = 'index.html';
        // 仅处理顶层页面名，不处理子目录静态资源
        if (rel.indexOf('/') !== -1) {
            return { isMobile: isMobile, page: '', allowed: false, pathname: pathname };
        }
        return {
            isMobile: isMobile,
            page: rel,
            allowed: !!ALLOWED_PAGES[rel],
            pathname: pathname
        };
    }

    function isPageReady(page) {
        if (READY_PAGES === null) return true;
        return !!READY_PAGES[page];
    }

    function detectPhoneViewport() {
        var vw = win.innerWidth || (doc.documentElement && doc.documentElement.clientWidth) || 0;
        var vh = win.innerHeight || (doc.documentElement && doc.documentElement.clientHeight) || 0;
        if (!vw || !vh) return false;
        var sw = (win.screen && win.screen.width) ? win.screen.width : vw;
        var sh = (win.screen && win.screen.height) ? win.screen.height : vh;
        var screenShort = Math.min(sw, sh);
        var viewportShort = Math.min(vw, vh);
        var isPhoneLandscape = viewportShort <= 540 && Math.max(vw, vh) <= 960 && screenShort <= 540;
        var isPhonePortrait = vw < 768 && (screenShort <= 540 || vw <= 540);
        return isPhonePortrait || isPhoneLandscape;
    }

    function consumeViewQueryParam() {
        var search = win.location.search || '';
        if (!search || search.indexOf('view=') === -1) return null;
        try {
            var params = new URLSearchParams(search);
            var view = params.get('view');
            if (view === 'desktop' || view === 'mobile' || view === 'auto') {
                safeSetMode(view);
                params.delete('view');
                var nextSearch = params.toString();
                var cleanUrl = win.location.pathname + (nextSearch ? '?' + nextSearch : '') + (win.location.hash || '');
                if (win.history && win.history.replaceState) {
                    win.history.replaceState(null, '', cleanUrl);
                }
                return view;
            }
        } catch (_) {}
        return null;
    }

    function buildTargetPath(page, toMobile) {
        return toMobile ? ('/m/' + page) : ('/' + page);
    }

    function buildFullUrl(targetPath) {
        return targetPath + (win.location.search || '') + (win.location.hash || '');
    }

    function evaluateAndRoute(opts) {
        var force = opts && opts.force;
        var info = parseLocation();
        if (!info.allowed) return false;

        var mode = safeGetMode();
        var shouldUseMobile;
        if (mode === 'desktop') {
            shouldUseMobile = false;
        } else if (mode === 'mobile') {
            shouldUseMobile = true;
        } else {
            shouldUseMobile = detectPhoneViewport();
        }

        // 未就绪页面仅在非强制模式下拦截桌面->手机跳转；已在 /m/ 页或强制切桌面不受限
        if (shouldUseMobile && !info.isMobile && !force && !isPageReady(info.page)) {
            return false;
        }

        var targetPath = buildTargetPath(info.page, shouldUseMobile);
        var currentNormPath = info.isMobile ? ('/m/' + info.page) : ('/' + info.page);

        if (targetPath !== currentNormPath) {
            win.location.replace(buildFullUrl(targetPath));
            return true;
        }
        return false;
    }

    function isInputFocused() {
        var el = doc.activeElement;
        if (!el || !el.tagName) return false;
        var tag = el.tagName.toUpperCase();
        return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || el.isContentEditable;
    }

    function mountReturnToMobilePill() {
        var info = parseLocation();
        if (!info.allowed || info.isMobile) return;
        if (safeGetMode() !== 'desktop') return;
        if (!detectPhoneViewport()) return;
        if (!isPageReady(info.page)) return;
        if (doc.getElementById('bfReturnMobilePill')) return;

        var btn = doc.createElement('button');
        btn.id = 'bfReturnMobilePill';
        btn.type = 'button';
        btn.textContent = '切换手机版';
        btn.setAttribute('aria-label', '切换回手机版页面');
        btn.style.cssText = [
            'position:fixed',
            'right:12px',
            'bottom:calc(16px + env(safe-area-inset-bottom, 0px))',
            'z-index:9999',
            'padding:8px 14px',
            'border-radius:999px',
            'border:1px solid rgba(255,255,255,0.18)',
            'background:rgba(19,24,34,0.92)',
            'color:#edf2f7',
            'font-size:13px',
            'font-weight:600',
            'box-shadow:0 6px 18px rgba(0,0,0,0.35)',
            'cursor:pointer'
        ].join(';');
        btn.addEventListener('click', function () {
            api.switchToMobile();
        });
        doc.body && doc.body.appendChild(btn);
    }

    var api = {
        getMode: safeGetMode,
        setMode: function (mode) {
            safeSetMode(mode);
            evaluateAndRoute({ force: mode === 'desktop' });
        },
        switchToDesktop: function () {
            safeSetMode('desktop');
            evaluateAndRoute({ force: true });
        },
        switchToMobile: function () {
            safeSetMode('mobile');
            evaluateAndRoute({ force: true });
        },
        isMobilePath: function () {
            return parseLocation().isMobile;
        },
        isPhoneViewport: detectPhoneViewport,
        isPageReady: isPageReady,
        getAllowedPages: function () {
            return Object.keys(ALLOWED_PAGES);
        },
        getReadyPages: function () {
            return READY_PAGES === null ? Object.keys(ALLOWED_PAGES) : Object.keys(READY_PAGES);
        }
    };

    win.BFViewportRouter = api;

    // 1. 先处理 URL ?view= 强参
    var explicitView = consumeViewQueryParam();

    // 2. 首屏同步判定与分流
    var redirected = evaluateAndRoute({ force: explicitView === 'desktop' || explicitView === 'mobile' });
    if (redirected) return;

    // 3. 监听窗口尺寸变化（300ms 防抖，排除软键盘焦点场景）
    var resizeTimer = null;
    win.addEventListener('resize', function () {
        if (isInputFocused()) return;
        if (resizeTimer) win.clearTimeout(resizeTimer);
        resizeTimer = win.setTimeout(function () {
            if (!isInputFocused() && safeGetMode() === 'auto') {
                evaluateAndRoute();
            }
        }, 300);
    }, { passive: true });

    // 4. 手机端切桌面版后，在页面底部提供一键返回手机版入口
    if (doc.readyState === 'loading') {
        doc.addEventListener('DOMContentLoaded', mountReturnToMobilePill, { once: true });
    } else {
        mountReturnToMobilePill();
    }
})(window, document);
