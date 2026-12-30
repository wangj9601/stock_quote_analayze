// 分析页面功能模块
const AnalysisPage = {
    currentTab: 'board-analysis',
    currentStockCode: '', // 当前分析的股票代码
    _scriptPromises: {},
    _booted: {},
    _tabSeq: 0,

    /** 非默认 Tab 的脚本。板块分析留在 HTML 里同步加载。 */
    TAB_SCRIPTS: {
        'leader-mid': [
            'js/leader_mid_analysis.js?v=20261229-lm-p2',
        ],
        'stock-ai': [
            'js/echarts.min.js',
            'js/echarts_theme.js?v=20261030-theme',
            'js/margin_ui.js?v=20261031-margin-read',
            'js/kde_levels_tool.js?v=20261015-idxlv',
            'js/pattern_tool.js?v=20260921d',
            'js/market_structure_tool.js?v=20261213-smc-zone',
            'js/gann_trend_tool.js?v=20260917c',
            'js/stock_trade_plan.js?v=20261228-trash-detail',
            'js/page_scroll_fab.js',
            'js/stock_analysis_pdf.js?v=20261228-trash-detail',
            'js/stock_analysis_png.js',
            'js/stock_multi_strategy.js?v=20261127-rs-cov',
        ],
        'index-ai': [
            'js/kde_levels_tool.js?v=20261015-idxlv',
            'js/pattern_tool.js?v=20260921d',
            'js/market_structure_tool.js?v=20261213-smc-zone',
            'js/gann_trend_tool.js?v=20260917c',
            'js/stock_trade_plan.js?v=20261228-trash-detail',
            'js/stock_analysis_png.js',
            'js/index_analysis_pdf.js?v=20261116-iia',
            'js/pa_analysis_view.js?v=20261116-iia',
            'js/index_analysis.js?v=20261116-iia',
        ],
        'industry-index-ai': [
            'js/kde_levels_tool.js?v=20261116-iia',
            'js/pattern_tool.js?v=20260921d',
            'js/market_structure_tool.js?v=20261213-smc-zone',
            'js/gann_trend_tool.js?v=20260917c',
            'js/stock_analysis_png.js',
            'js/index_analysis_pdf.js?v=20261119-flow',
            'js/pa_analysis_view.js?v=20261116-iia',
            'js/board_flow_focus.js?v=20261119-flow2',
            'js/industry_index_analysis.js?v=20261119-pick',
        ],
        'concept-index-ai': [
            'js/kde_levels_tool.js?v=20261118-cia',
            'js/pattern_tool.js?v=20260921d',
            'js/market_structure_tool.js?v=20261213-smc-zone',
            'js/gann_trend_tool.js?v=20260917c',
            'js/stock_analysis_png.js',
            'js/index_analysis_pdf.js?v=20261119-flow',
            'js/pa_analysis_view.js?v=20261116-iia',
            'js/board_flow_focus.js?v=20261119-flow2',
            'js/concept_index_analysis.js?v=20261119-pick',
        ],
        'rs-rating': [
            'js/rs_rating_analysis.js?v=20261007-rsa',
        ],
        'trade-observe': [
            'js/margin_ui.js?v=20261031-margin-read',
            'js/trade_observe.js?v=20261217-smc',
            'js/trade_desk.js?v=20261213-desk',
        ],
        recommend: [
            'js/structure_list.js?v=20261206-dedupe',
            'js/recommend.js?v=20261219-structure-recompute',
        ],
        'market-analysis': [
            'js/echarts.min.js',
            'js/echarts_theme.js?v=20261030-theme',
            'js/margin_ui.js?v=20261230-ma-v2',
            'js/board_gate_ui.js?v=20261230-ma-v2',
            'js/market_analysis.js?v=20261230-ma-v2',
        ],
        'market-review': [
            'js/echarts.min.js',
            'js/page_scroll_fab.js',
            'js/review_common.js?v=20261223-review-opt',
            'js/daily_review.js?v=20261230-ma-v2',
            'js/period_review.js?v=20261223-review-opt',
        ],
        'technical-tools': [
            'js/kde_levels_tool.js?v=20261015-idxlv',
            'js/pattern_tool.js?v=20260921d',
        ],
    },

    loadScript(src) {
        if (this._scriptPromises[src]) return this._scriptPromises[src];
        const path = src.split('?')[0];
        const existing = document.querySelector(
            `script[src="${src}"], script[src^="${path}?"], script[src="${path}"]`
        );
        if (existing) {
            this._scriptPromises[src] = Promise.resolve();
            return this._scriptPromises[src];
        }
        const pending = new Promise((resolve, reject) => {
            const el = document.createElement('script');
            el.src = src;
            el.onload = () => resolve();
            el.onerror = () => {
                if (path.endsWith('echarts.min.js') && el.dataset.fallback !== '1') {
                    el.dataset.fallback = '1';
                    el.src = 'https://cdn.jsdelivr.net/npm/echarts@5.4.3/dist/echarts.min.js';
                    return;
                }
                reject(new Error(`加载失败: ${src}`));
            };
            document.body.appendChild(el);
        });
        pending.catch(() => {
            if (this._scriptPromises[src] === pending) delete this._scriptPromises[src];
        });
        this._scriptPromises[src] = pending;
        return pending;
    },

    async ensureTabScripts(tabId) {
        const list = this.TAB_SCRIPTS[tabId] || [];
        for (const src of list) {
            await this.loadScript(src);
        }
        this.bootTabModules(tabId);
    },

    bootTabModules(tabId) {
        const once = (key, fn) => {
            if (this._booted[key]) return;
            this._booted[key] = true;
            try {
                fn();
            } catch (err) {
                console.error(err);
                this._booted[key] = false;
            }
        };
        const needsTools = tabId === 'stock-ai' || tabId === 'technical-tools' || tabId === 'index-ai' || tabId === 'industry-index-ai' || tabId === 'concept-index-ai';
        if (needsTools) {
            once('kde', () => {
                if (window.KdeLevelsTool) KdeLevelsTool.init();
            });
            once('pattern', () => {
                if (window.PatternTool) PatternTool.init();
            });
        }
        if (tabId === 'leader-mid') {
            once('leader', () => {
                if (window.LeaderMidAnalysis) LeaderMidAnalysis.init();
            });
        }
        if (tabId === 'stock-ai') {
            once('ssa', () => {
                if (window.StockMultiStrategy) StockMultiStrategy.init();
            });
        }
        if (tabId === 'index-ai') {
            once('index', () => {
                if (!window.IndexAnalysis) return;
                const orig = IndexAnalysis.redirectDeepLinkIfNeeded;
                IndexAnalysis.redirectDeepLinkIfNeeded = () => false;
                try {
                    IndexAnalysis.init();
                } finally {
                    IndexAnalysis.redirectDeepLinkIfNeeded = orig;
                }
            });
        }
        if (tabId === 'industry-index-ai') {
            once('industry-index', () => {
                if (window.IndustryIndexAnalysis) IndustryIndexAnalysis.init();
            });
        }
        if (tabId === 'concept-index-ai') {
            once('concept-index', () => {
                if (window.ConceptIndexAnalysis) ConceptIndexAnalysis.init();
            });
        }
        if (tabId === 'market-analysis') {
            once('market', () => {
                if (window.MarketAnalysis) MarketAnalysis.init();
            });
        }
        if (tabId === 'market-review') {
            once('review-scroll-fab', () => this.bindReviewScrollFab());
        }
    },

    bindReviewScrollFab() {
        if (!window.PageScrollFab || typeof window.PageScrollFab.bindDual !== 'function') return;
        window.PageScrollFab.bindDual({
            fabId: 'drScrollFab',
            topBtnId: 'drScrollTopBtn',
            bottomBtnId: 'drScrollBottomBtn',
            showTopAfterPx: 240,
            nearBottomPx: 120,
            onlyWhenScrollable: true,
        });
        if (typeof window.PageScrollFab.setVisible === 'function') {
            window.PageScrollFab.setVisible('drScrollFab', true);
        }
    },

    syncReviewScrollFab() {
        const fab = document.getElementById('drScrollFab');
        const opts = fab && fab._scrollFabDualOpts;
        if (opts && window.PageScrollFab && typeof window.PageScrollFab.syncDual === 'function') {
            window.PageScrollFab.syncDual(opts);
        }
    },

    syncReviewScrollFabSoon(delayMs) {
        const ms = typeof delayMs === 'number' ? delayMs : 80;
        window.setTimeout(() => this.syncReviewScrollFab(), ms);
    },

    redirectIndexDeepLink() {
        try {
            const params = new URLSearchParams(window.location.search || '');
            const tab = (params.get('tab') || '').trim();
            const index = (params.get('index') || params.get('code') || '').trim();
            if (tab === 'index-ai' && index) {
                const popup = params.get('popup') === '1' ? '&popup=1' : '';
                window.location.replace(`index_detail.html?index=${encodeURIComponent(index)}${popup}`);
                return true;
            }
            const boardCode = (params.get('board_code') || '').trim();
            if (tab === 'industry-index-ai' && boardCode) {
                const popup = params.get('popup') === '1' ? '&popup=1' : '';
                const q = new URLSearchParams({
                    board_kind: 'industry',
                    board_code: boardCode,
                    board_code_source: params.get('board_code_source') || 'tonghuashun',
                    analyze: '1',
                });
                window.location.replace(`board_detail.html?${q.toString()}${popup}`);
                return true;
            }
            if (tab === 'concept-index-ai' && boardCode) {
                const popup = params.get('popup') === '1' ? '&popup=1' : '';
                const q = new URLSearchParams({
                    board_kind: 'concept',
                    board_code: boardCode,
                    board_code_source: params.get('board_code_source') || 'tonghuashun',
                    analyze: '1',
                });
                window.location.replace(`board_detail.html?${q.toString()}${popup}`);
                return true;
            }
        } catch (e) { /* ignore */ }
        return false;
    },

    isTradeChannel() {
        try {
            if (window.__ANALYSIS_CHANNEL__ === 'trade') return true;
            const params = new URLSearchParams(window.location.search || '');
            return (params.get('channel') || '').toLowerCase() === 'trade';
        } catch (e) {
            return false;
        }
    },

    applyTradeChannelMode() {
        const trade = this.isTradeChannel();
        const tradeTabs = new Set(['trade-observe', 'recommend']);
        document.querySelectorAll('.analysis-tabs .tab-nav .analysis-tab').forEach((btn) => {
            const id = btn.dataset.tab;
            if (trade) {
                const show = tradeTabs.has(id);
                if (show) {
                    btn.hidden = false;
                    btn.removeAttribute('aria-hidden');
                    btn.style.removeProperty('display');
                    delete btn.dataset.permHiddenByOther;
                } else {
                    btn.hidden = true;
                    btn.setAttribute('aria-hidden', 'true');
                    btn.style.display = 'none';
                    btn.dataset.permHiddenByOther = '1';
                }
                return;
            }
            if (id === 'recommend' || id === 'trade-observe') {
                btn.hidden = true;
                btn.setAttribute('aria-hidden', 'true');
                btn.style.display = 'none';
                btn.dataset.permHiddenByOther = '1';
            }
        });
        if (!trade) return;
        const title = document.getElementById('analysisPageTitle');
        if (title) title.textContent = '交易';
        const tabNav = document.querySelector('.analysis-tabs .tab-nav');
        if (tabNav) {
            tabNav.hidden = false;
            tabNav.removeAttribute('aria-hidden');
            tabNav.style.removeProperty('display');
        }
        document.body.classList.add('trade-channel-page');
    },

    // 初始化
    init() {
        if (window.StockTradeLink && StockTradeLink.redirectFromAnalysisDeepLink()) {
            return;
        }
        if (this.redirectIndexDeepLink()) return;
        this.applyTradeChannelMode();
        this.bindEvents();
        if (window.BoardAnalysis) BoardAnalysis.init();
        this.applyPopupWindowMode();
        let initialTab = this.resolveInitialTab();
        if (this.isTradeChannel()) {
            if (initialTab !== 'recommend' && initialTab !== 'trade-observe') {
                initialTab = 'trade-observe';
            }
        }
        if (initialTab && initialTab !== this.currentTab) {
            const tabBtn = document.querySelector(`.analysis-tab[data-tab="${initialTab}"]`);
            if (tabBtn) {
                this.switchTab(initialTab);
                this.updateActiveTab(tabBtn);
            } else {
                // 权限可能隐藏了 Tab 按钮，仍按 URL / 批量深链切换面板
                this.switchTab(initialTab);
            }
        } else {
            this.loadTabData(this.currentTab);
        }
        this.startDataUpdate();

        // 确保搜索弹窗隐藏
        const searchModal = document.getElementById('searchModal');
        if (searchModal) {
            searchModal.classList.remove('show');
        }
    },

    applyPopupWindowMode() {
        try {
            const params = new URLSearchParams(window.location.search || '');
            if (params.get('popup') === '1') {
                document.documentElement.classList.add('analysis-popup-window');
                document.body.classList.add('analysis-popup-window');
            }
        } catch (e) { /* ignore */ }
    },

    MARKET_ANALYSIS_SECTIONS: new Set([
        'maStockFlowSection',
        'maMarginSection',
        'maBoardFlowSection',
        'maSlopeSection',
        'maGateSection',
        'maObserveCandSection',
    ]),

    resolveInitialTab() {
        try {
            const params = new URLSearchParams(window.location.search || '');
            const batch = (params.get('batch') || '').trim();
            // 批量交易分析必须落在个股分析工作台
            if (batch === 'selected' || batch === 'watchlist') return 'stock-ai';
            const hash = (window.location.hash || '').replace(/^#/, '').trim();
            if (hash && this.MARKET_ANALYSIS_SECTIONS.has(hash)) {
                this._pendingMarketHash = hash;
            }
            const sub = (params.get('sub') || '').trim();
            if (sub) this._pendingMarketSub = sub;
            const tab = (params.get('tab') || '').trim();
            if (tab && document.getElementById(tab)) return tab;
            if (hash && this.MARKET_ANALYSIS_SECTIONS.has(hash)) return 'market-analysis';
            if (hash && document.getElementById(hash)) return hash;
        } catch (e) { /* ignore */ }
        return null;
    },

    // 绑定事件
    bindEvents() {
        // 分析标签切换（事件委托，避免节点被权限脚本改写后失效）
        const tabNav = document.querySelector('.analysis-tabs .tab-nav') || document.querySelector('.analysis-tabs');
        if (tabNav && !tabNav.dataset.analysisTabBound) {
            tabNav.dataset.analysisTabBound = '1';
            tabNav.addEventListener('click', (e) => {
                const tab = e.target && e.target.closest ? e.target.closest('.analysis-tab') : null;
                if (!tab || !tabNav.contains(tab)) return;
                if (tab.hasAttribute('hidden') || tab.getAttribute('aria-hidden') === 'true') return;
                if (tab.style && tab.style.display === 'none') return;
                const tabId = tab.dataset.tab;
                if (!tabId || tabId === 'strategy') return;
                e.preventDefault();
                this.switchTab(tabId);
                this.updateActiveTab(tab);
            });
        }

        // 兼容：仍给按钮挂一份（老逻辑）
        document.querySelectorAll('.analysis-tab').forEach(tab => {
            if (tab.dataset.analysisTabDirectBound) return;
            tab.dataset.analysisTabDirectBound = '1';
            tab.addEventListener('click', (e) => {
                if (tabNav && tabNav.dataset.analysisTabBound) return; // 已由委托处理
                const tabId = tab.dataset.tab;
                if (!tabId || tabId === 'strategy') return;
                e.preventDefault();
                this.switchTab(tabId);
                this.updateActiveTab(tab);
            });
        });

        // 技术工具按钮
        document.querySelectorAll('.tool-btn').forEach(btn => {
            btn.addEventListener('click', (e) => {
                const card = e.target.closest('.tool-card');
                if (!card) return;
                const action = btn.getAttribute('data-tool-action')
                    || card.getAttribute('data-tool')
                    || '';
                const toolName = (card.querySelector('h3') || {}).textContent || '';
                this.useTechnicalTool(toolName, action);
            });
        });

        const reviewRoot = document.getElementById('market-review');
        if (reviewRoot && !reviewRoot.dataset.subBound) {
            reviewRoot.dataset.subBound = '1';
            reviewRoot.addEventListener('click', (e) => {
                const btn = e.target && e.target.closest ? e.target.closest('.dr-subtab') : null;
                if (!btn || !reviewRoot.contains(btn)) return;
                e.preventDefault();
                this.showReviewSub(btn.dataset.review);
            });
        }

        // 报告过滤器
        document.querySelectorAll('.filter-select').forEach(select => {
            select.addEventListener('change', () => {
                this.filterReports();
            });
        });

        // 报告点击事件
        document.addEventListener('click', (e) => {
            if (e.target.closest('.report-item')) {
                const reportTitle = e.target.closest('.report-item').querySelector('h4').textContent;
                this.openReport(reportTitle);
            }
        });
    },

    // 切换标签
    switchTab(tabId) {
        if (tabId === 'daily-review' || tabId === 'weekly-review' || tabId === 'monthly-review') {
            this._reviewSub = tabId;
            tabId = 'market-review';
            const reviewBtn = document.querySelector('.analysis-tab[data-tab="market-review"]');
            if (reviewBtn) this.updateActiveTab(reviewBtn);
        }
        this.currentTab = tabId;

        // 隐藏所有面板
        document.querySelectorAll('.tab-panel').forEach(panel => {
            panel.classList.remove('active');
        });

        // 显示目标面板
        const targetPanel = document.getElementById(tabId);
        if (targetPanel) {
            targetPanel.classList.add('active');
            // 若权限脚本误藏了工作区，但 Tab 可点，则强制露出内容
            if (tabId === 'recommend') {
                const wb = targetPanel.querySelector('.recommend-workbench');
                if (wb && wb.style.display === 'none') {
                    wb.style.removeProperty('display');
                    wb.removeAttribute('aria-hidden');
                }
            }
        }

        try {
            const cur = new URLSearchParams(window.location.search || '');
            const batch = (cur.get('batch') || '').trim();
            // 批量深链勿改写 URL：避免超长 codes 被 replaceState 截断/破坏，导致无法启动批量分析
            if (batch !== 'selected' && batch !== 'watchlist') {
                const url = new URL(window.location.href);
                if (tabId && tabId !== 'board-analysis') {
                    url.searchParams.set('tab', tabId);
                } else {
                    url.searchParams.delete('tab');
                }
                window.history.replaceState({}, '', url.pathname + url.search + url.hash);
            }
        } catch (e) { /* ignore */ }

        // 根据标签加载相应数据
        this.loadTabData(tabId);
    },

    // 更新活动标签
    updateActiveTab(activeTab) {
        document.querySelectorAll('.analysis-tab').forEach(tab => {
            tab.classList.remove('active');
        });
        activeTab.classList.add('active');
    },

    showReviewSub(panelId) {
        const root = document.getElementById('market-review');
        if (!root || !panelId) return;
        this._reviewSub = panelId;
        root.querySelectorAll('.dr-subtab').forEach((btn) => {
            const on = btn.dataset.review === panelId;
            btn.classList.toggle('active', on);
            btn.setAttribute('aria-selected', on ? 'true' : 'false');
        });
        root.querySelectorAll('.dr-subpanel').forEach((panel) => {
            panel.classList.toggle('active', panel.id === panelId);
        });
        let activeDate = '';
        if (panelId === 'daily-review' && window.DailyReviewPage) {
            DailyReviewPage.init();
            activeDate = DailyReviewPage.tradeDate();
        }
        if (panelId === 'weekly-review' && window.PeriodReviewWeek) {
            PeriodReviewWeek.init();
            activeDate = PeriodReviewWeek.anchor();
        }
        if (panelId === 'monthly-review' && window.PeriodReviewMonth) {
            PeriodReviewMonth.init();
            activeDate = PeriodReviewMonth.anchor();
        }
        if (window.ReviewCommon && typeof window.ReviewCommon.syncUrl === 'function') {
            window.ReviewCommon.syncUrl(panelId, activeDate);
        }
        this.syncReviewScrollFabSoon(120);
    },

    // 加载标签数据
    async loadTabData(tabId) {
        const seq = ++this._tabSeq;
        try {
            await this.ensureTabScripts(tabId);
        } catch (err) {
            console.error(err);
            if (window.CommonUtils) CommonUtils.showToast('功能模块加载失败，请刷新重试', 'error');
            return;
        }
        if (seq !== this._tabSeq) return;
        switch (tabId) {
            case 'board-analysis':
                break;
            case 'leader-mid':
                if (window.LeaderMidAnalysis) LeaderMidAnalysis.ensureCatalogs();
                break;
            case 'stock-ai':
                if (window.StockMultiStrategy) {
                    if (typeof StockMultiStrategy.syncScrollFab === 'function') {
                        window.setTimeout(() => StockMultiStrategy.syncScrollFab(), 80);
                    }
                    let isBatch = false;
                    try {
                        const batch = (new URLSearchParams(window.location.search || '').get('batch') || '').trim();
                        isBatch = batch === 'selected' || batch === 'watchlist';
                    } catch (e) { /* ignore */ }
                    if (isBatch) {
                        // 批量深链：立即启动，勿先走自选加载（其中含登录硬跳转，会打断批量）
                        StockMultiStrategy.bootstrapFromUrl();
                    } else {
                        // 先拉自选列表（codes 兜底可补名称），再处理 URL 单只启动
                        void Promise.resolve(StockMultiStrategy.loadWatchlistOptions())
                            .finally(() => StockMultiStrategy.bootstrapFromUrl());
                    }
                }
                break;
            case 'index-ai':
                if (window.IndexAnalysis) {
                    IndexAnalysis.init();
                } else if (window.IndexAnalysisPanel) {
                    void IndexAnalysisPanel.ensureReady();
                }
                break;
            case 'industry-index-ai':
                if (window.IndustryIndexAnalysis) {
                    IndustryIndexAnalysis.init();
                }
                break;
            case 'concept-index-ai':
                if (window.ConceptIndexAnalysis) {
                    ConceptIndexAnalysis.init();
                }
                break;
            case 'rs-rating':
                if (window.RsRatingAnalysis) {
                    RsRatingAnalysis.init();
                }
                break;
            case 'trade-observe':
                if (window.UnifiedTradeObserve) {
                    UnifiedTradeObserve.refresh();
                }
                break;
            case 'recommend':
                if (window.RecommendPage) {
                    const run = () => {
                        try {
                            if (!RecommendPage._inited) {
                                return Promise.resolve(RecommendPage.init());
                            }
                            return Promise.resolve(RecommendPage.reload());
                        } catch (err) {
                            console.error('[recommend] init/reload failed', err);
                            const tbody = document.getElementById('recommendTbody');
                            if (tbody) {
                                tbody.innerHTML = `<tr><td colspan="13" class="empty">策略推荐初始化失败，请刷新页面重试</td></tr>`;
                            }
                            return Promise.resolve();
                        }
                    };
                    Promise.resolve(run()).catch((err) => {
                        console.error('[recommend] async failed', err);
                        const tbody = document.getElementById('recommendTbody');
                        if (tbody) {
                            tbody.innerHTML = `<tr><td colspan="13" class="empty">策略推荐加载异常</td></tr>`;
                        }
                    });
                } else {
                    console.warn('[recommend] RecommendPage 未加载');
                    const tbody = document.getElementById('recommendTbody');
                    if (tbody) {
                        tbody.innerHTML = `<tr><td colspan="13" class="empty">推荐模块脚本未加载，请强制刷新（Ctrl+F5）</td></tr>`;
                    }
                }
                break;
            case 'market-analysis': {
                const maOpts = {
                    hash: this._pendingMarketHash || (window.location.hash || '').replace(/^#/, '').trim(),
                    sub: this._pendingMarketSub || '',
                };
                this._pendingMarketHash = '';
                this._pendingMarketSub = '';
                if (window.MarketAnalysis) MarketAnalysis.load(maOpts);
                else this.loadMarketAnalysis();
                break;
            }
            case 'market-review':
                this.bindReviewScrollFab();
                this.showReviewSub(this._reviewSub || 'daily-review');
                this.syncReviewScrollFabSoon(160);
                break;
            case 'technical-tools':
                this.loadTechnicalTools();
                break;
            case 'strategy':
                this.loadStrategy();
                break;
            case 'reports':
                this.loadReports();
                break;
        }
    },

    // 执行快速分析
    async performQuickAnalysis() {
        const stockInput = document.querySelector('.stock-input');
        const query = stockInput.value.trim();

        if (!query) {
            CommonUtils.showToast('请输入股票代码或名称', 'warning');
            return;
        }

        // 解析出股票代码（处理“000001 平安银行”这种格式）
        let stockCode = query;
        if (query.includes(' ')) {
            stockCode = query.split(' ')[0];
        }

        // 保存当前分析的股票代码
        this.currentStockCode = stockCode;

        // 显示分析结果
        await this.showAnalysisResult(stockCode);

        // 如果当前在分析报告标签页，自动刷新行情
        if (this.currentTab === 'reports') {
            this.loadReports();
        }
    },

    // 显示分析结果
    async showAnalysisResult(stockCode) {
        const resultDiv = document.getElementById('analysisResult');

        // 显示加载动画
        resultDiv.innerHTML = `
            <div style="text-align: center; color: #6b7280; padding: 3rem;">
                <div class="loading-spinner" style="font-size: 2.5rem; margin-bottom: 1rem; animation: rotate 2s linear infinite;">⏳</div>
                <p style="font-size: 1.1rem;">正在调用 Gemini AI 引擎深度分析 ${stockCode}...</p>
                <p style="font-size: 0.85rem; color: #9ca3af; margin-top: 0.5rem;">分析包含：技术指标、趋势预测、压力位及 AI 见解</p>
            </div>
            <style>
                @keyframes rotate { from { transform: rotate(0deg); } to { transform: rotate(360deg); } }
            </style>
        `;

        try {
            const url = `${API_BASE_URL}/api/analysis/stock/${stockCode}`;
            const resp = await authFetch(url);

            if (!resp.ok) {
                const errorData = await resp.json();
                throw new Error(errorData.message || '分析请求失败');
            }

            const result = await resp.json();
            if (!result.success && !result.data) {
                throw new Error(result.message || '获取分析结果失败');
            }

            const data = result.data;
            const rec = data.trading_recommendation || {};
            const pred = data.price_prediction || {};
            const ai = data.ai_insight || 'AI 分析暂时不可用';

            // 格式化 AI 文本 (处理换行)
            const formattedAiInsight = ai.replace(/\n/g, '<br>');

            resultDiv.innerHTML = `
                <div class="analysis-result-content" style="padding: 1.5rem; animation: fadeIn 0.5s ease-out;">
                    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 1.5rem; border-bottom: 1px solid #f1f5f9; padding-bottom: 1rem;">
                        <div>
                            <h3 style="font-size: 1.4rem; font-weight: 700; color: #1e293b; margin-bottom: 4px;">${stockCode} 智能分析报告</h3>
                            <div style="font-size: 0.85rem; color: #64748b;">分析时间：${data.analysis_time}</div>
                        </div>
                        <div style="text-align: right;">
                            <div style="font-size: 2.5rem; font-weight: 800; color: ${rec.strength > 75 ? '#16a34a' : rec.strength > 50 ? '#f59e0b' : '#dc2626'}; line-height: 1;">${Math.round(rec.strength || 0)}<span style="font-size: 1rem; font-weight: 500;">分</span></div>
                            <div style="font-size: 0.85rem; color: #64748b; margin-top: 5px;">多空强度</div>
                        </div>
                    </div>
                    
                    <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 1rem; margin-bottom: 1.5rem;">
                        <div style="background: #f8fafc; padding: 1.2rem; border-radius: 10px; border: 1px solid #f1f5f9;">
                            <div style="font-size: 0.85rem; color: #64748b; margin-bottom: 0.5rem;">投资建议</div>
                            <div style="font-size: 1.25rem; font-weight: 700; color: ${rec.action === 'buy' ? '#16a34a' : rec.action === 'sell' ? '#dc2626' : '#64748b'};">
                                ${rec.action === 'buy' ? '强烈建议买入' : rec.action === 'sell' ? '建议减持/离场' : '建议持股观望'}
                            </div>
                        </div>
                        <div style="background: #f8fafc; padding: 1.2rem; border-radius: 10px; border: 1px solid #f1f5f9;">
                            <div style="font-size: 0.85rem; color: #64748b; margin-bottom: 0.5rem;">风险等级</div>
                            <div style="font-size: 1.25rem; font-weight: 700; color: ${rec.risk_level === 'low' ? '#16a34a' : rec.risk_level === 'medium' ? '#f59e0b' : '#dc2626'};">
                                ${rec.risk_level === 'low' ? '低风险' : rec.risk_level === 'medium' ? '中等风险' : '高风险'}
                            </div>
                        </div>
                        <div style="background: #f8fafc; padding: 1.2rem; border-radius: 10px; border: 1px solid #f1f5f9;">
                            <div style="font-size: 0.85rem; color: #64748b; margin-bottom: 0.5rem;">30日目标价</div>
                            <div style="font-size: 1.25rem; font-weight: 700; color: #1e293b;">¥ ${pred.target_price || '--'}</div>
                            <div style="font-size: 0.75rem; color: ${pred.change_percent >= 0 ? '#16a34a' : '#dc2626'}; margin-top: 2px;">
                                预期跌涨: ${pred.change_percent > 0 ? '+' : ''}${pred.change_percent}%
                            </div>
                        </div>
                    </div>
                    
                    <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 1.5rem;">
                        <div style="background: #fdf2f2; padding: 1.2rem; border-radius: 10px; border: 1px solid #fee2e2;">
                            <h4 style="font-size: 1rem; font-weight: 700; color: #991b1b; margin-bottom: 0.8rem; display: flex; align-items: center;">
                                <span style="margin-right: 8px;">🎯</span> 关键支撑/阻力位
                            </h4>
                            <div style="display: flex; flex-direction: column; gap: 8px;">
                                <div style="display: flex; justify-content: space-between; font-size: 0.9rem;">
                                    <span style="color: #ef4444;">阻力位:</span>
                                    <span style="font-weight: 600;">${(data.key_levels.resistance_levels || []).join(' / ') || '无'}</span>
                                </div>
                                <div style="display: flex; justify-content: space-between; font-size: 0.9rem;">
                                    <span style="color: #22c55e;">支撑位:</span>
                                    <span style="font-weight: 600;">${(data.key_levels.support_levels || []).join(' / ') || '无'}</span>
                                </div>
                            </div>
                        </div>
                        
                        <div style="background: #f0f9ff; padding: 1.2rem; border-radius: 10px; border: 1px solid #e0f2fe;">
                            <h4 style="font-size: 1rem; font-weight: 700; color: #075985; margin-bottom: 0.8rem; display: flex; align-items: center;">
                                <span style="margin-right: 8px;">🤖</span> Gemini AI 深度见解
                            </h4>
                            <div style="color: #0c4a6e; font-size: 0.9rem; line-height: 1.6; max-height: 200px; overflow-y: auto; white-space: pre-wrap;">
                                ${formattedAiInsight}
                            </div>
                        </div>
                    </div>

                    <div style="margin-top: 1.5rem; font-size: 0.8rem; color: #94a3b8; text-align: center;">
                        * AI 分析结果基于历史数据及技术指标，不构成投资建议，股市有风险，入市需谨慎。
                    </div>
                </div>
            `;
        } catch (e) {
            console.error('分析失败:', e);
            resultDiv.innerHTML = `
                <div style="text-align: center; color: #dc2626; padding: 2rem;">
                    <div style="font-size: 2rem; margin-bottom: 1rem;">⚠️</div>
                    <p>分析失败: ${e.message}</p>
                    <button class="btn btn-primary" onclick="AnalysisPage.performQuickAnalysis()" style="margin-top: 1rem;">重试</button>
                </div>
            `;
            CommonUtils.showToast(e.message, 'error');
        }
    },

    // 加载市场分析（占位回退；正常走 MarketAnalysis）
    loadMarketAnalysis() {
        console.warn('[market-analysis] MarketAnalysis 未加载');
    },

    // 加载技术工具
    loadTechnicalTools() {
        if (window.KdeLevelsTool) KdeLevelsTool.loadKdeWatchlistOptions();
        if (window.PatternTool) PatternTool.loadWatchlist();
        // URL ?tool=resistance-support|pattern 时自动展开
        try {
            const params = new URLSearchParams(window.location.search || '');
            const tool = (params.get('tool') || '').trim();
            const hash = (window.location.hash || '').replace(/^#/, '').trim();
            if (tool === 'resistance-support' || hash === 'resistance-support' || hash === 'kde-levels') {
                this.openResistanceSupportTool({ scroll: true });
            }
            if (tool === 'pattern' || hash === 'pattern') {
                this.openPatternTool({ scroll: true });
            }
        } catch (e) { /* ignore */ }
    },

    openResistanceSupportTool(opts = {}) {
        const panel = document.getElementById('toolLevelsPanel');
        const btn = document.getElementById('toolLevelsToggleBtn');
        if (panel) {
            panel.hidden = false;
        }
        if (btn) btn.textContent = '收起工具';
        if (window.KdeLevelsTool) KdeLevelsTool.loadKdeWatchlistOptions();
        if (opts.scroll) {
            const card = document.getElementById('toolResistanceSupport');
            if (card && typeof card.scrollIntoView === 'function') {
                card.scrollIntoView({ behavior: 'smooth', block: 'start' });
            }
        }
    },

    openPatternTool(opts = {}) {
        const panel = document.getElementById('toolPatternPanel');
        const btn = document.getElementById('toolPatternToggleBtn');
        const card = document.getElementById('toolPatternRecognition');
        if (panel) panel.hidden = false;
        if (card) card.classList.add('is-tool-expanded');
        if (btn) btn.textContent = '收起工具';
        if (window.PatternTool) {
            PatternTool.loadWatchlist();
            PatternTool.syncModeUi();
        }
        if (opts.scroll) {
            if (card && typeof card.scrollIntoView === 'function') {
                card.scrollIntoView({ behavior: 'smooth', block: 'start' });
            }
        }
    },

    closePatternTool() {
        const panel = document.getElementById('toolPatternPanel');
        const btn = document.getElementById('toolPatternToggleBtn');
        const card = document.getElementById('toolPatternRecognition');
        if (panel) panel.hidden = true;
        if (card) card.classList.remove('is-tool-expanded');
        if (btn) btn.textContent = '使用工具';
    },

    // 使用技术工具
    useTechnicalTool(toolName, action) {
        const key = (action || '').trim() || String(toolName || '');
        if (key === 'resistance-support' || String(toolName || '').includes('阻力支撑')) {
            const panel = document.getElementById('toolLevelsPanel');
            if (panel && !panel.hidden) {
                panel.hidden = true;
                const btn = document.getElementById('toolLevelsToggleBtn');
                if (btn) btn.textContent = '使用工具';
                return;
            }
            this.openResistanceSupportTool({ scroll: true });
            CommonUtils.showToast('已打开阻力支撑位计算', 'info');
            return;
        }
        if (key === 'pattern' || String(toolName || '').includes('形态')) {
            const panel = document.getElementById('toolPatternPanel');
            if (panel && !panel.hidden) {
                this.closePatternTool();
                return;
            }
            this.openPatternTool({ scroll: true });
            CommonUtils.showToast('已打开形态识别', 'info');
            return;
        }
        if (key === 'screener' || String(toolName || '').includes('选股')) {
            window.location.href = 'screening.html';
            return;
        }
        CommonUtils.showToast(`${toolName || '该工具'} 即将开放`, 'info');
    },

    // 加载投资策略
    loadStrategy() {
        this.updateStrategyRecommendations();
    },

    // 更新策略推荐
    updateStrategyRecommendations() {
        // 策略推荐已在HTML中静态定义，这里可以添加动态更新逻辑
        const strategyItems = document.querySelectorAll('.strategy-item');

        strategyItems.forEach(item => {
            const stockTags = item.querySelectorAll('.stock-tag');
            stockTags.forEach(tag => {
                // 添加点击事件
                tag.addEventListener('click', () => {
                    const stockName = tag.textContent;
                    CommonUtils.showToast(`查看${stockName}详情`, 'info');
                    // 实际项目中这里会跳转到股票详情页
                });
                tag.style.cursor = 'pointer';
            });
        });
    },

    // 加载分析报告
    loadReports() {
        this.loadReportsList();
    },

    // 加载报告列表 (现在改为加载本周每一天的历史行情)
    async loadReportsList() {
        const tableBody = document.getElementById('weeklyQuotesBody');
        const reportTitle = document.getElementById('reportTitle');
        if (!tableBody) return;

        // 计算本周日期范围
        const now = new Date();
        const day = now.getDay(); // 0 是周日, 1 是周一...
        const diffToMonday = day === 0 ? 6 : day - 1; // 如果是周日，回退6天到周一

        const monday = new Date(now);
        monday.setDate(now.getDate() - diffToMonday);

        const formatDate = (d) => d.toISOString().split('T')[0];
        const startDate = formatDate(monday);
        const endDate = formatDate(now);

        // 设置标题
        if (this.currentStockCode) {
            reportTitle.textContent = `${this.currentStockCode} 本周每日行情 (${startDate} 至 ${endDate})`;
        } else {
            reportTitle.textContent = `本周市场每日行情 (默认示例)`;
        }

        try {
            // 使用日线接口查询指定日期范围
            let url = `${API_BASE_URL}/api/quotes/history?page=1&size=10&start_date=${startDate}&end_date=${endDate}`;
            if (this.currentStockCode) {
                url += `&code=${this.currentStockCode}`;
            } else {
                url += `&code=000001`;
            }

            const resp = await authFetch(url);
            if (!resp.ok) throw new Error('获取日线数据失败');

            const result = await resp.json();
            // 注意：/api/quotes/history 返回的结构是 { items: [...], total: ... }
            const items = result.items || [];

            if (items.length === 0) {
                tableBody.innerHTML = `<tr><td colspan="10" style="padding: 3rem; text-align: center; color: #94a3b8;">未找到该股票在本周 (${startDate} ~ ${endDate}) 的每日行情数据</td></tr>`;
                return;
            }

            // 获取股票名称（如果有的话）
            const firstItem = items[0];
            if (this.currentStockCode) {
                // 如果后端没返回名称，我们可以尝试从 items 中找或者保持原样
            }

            // 渲染表格
            tableBody.innerHTML = items.map(item => {
                const changePercent = item.change_percent || 0;
                const changeColor = changePercent >= 0 ? '#dc2626' : '#16a34a';
                const sign = changePercent > 0 ? '+' : '';

                // 格式化日期 (处理可能的 ISO 格式或 Date 对象)
                let displayDate = item.date;
                if (typeof displayDate === 'string' && displayDate.includes('T')) {
                    displayDate = displayDate.split('T')[0];
                }

                return `
                    <tr style="border-bottom: 1px solid #f1f5f9; transition: background 0.2s;" onmouseover="this.style.background='#f8fafc'" onmouseout="this.style.background='transparent'">
                        <td style="padding: 1rem; color: #1e293b; font-weight: 500;">${item.code}</td>
                        <td style="padding: 1rem; color: #1e293b;">${item.name || '--'}</td>
                        <td style="padding: 1rem; color: #64748b;">${displayDate}</td>
                        <td style="padding: 1rem; color: #1e293b;">${(item.open || 0).toFixed(2)}</td>
                        <td style="padding: 1rem; color: #dc2626; font-weight: 500;">${(item.high || 0).toFixed(2)}</td>
                        <td style="padding: 1rem; color: #16a34a; font-weight: 500;">${(item.low || 0).toFixed(2)}</td>
                        <td style="padding: 1rem; color: ${changeColor}; font-weight: 600;">
                            ${(item.close || 0).toFixed(2)}
                            <span style="font-size: 0.75rem; margin-left: 4px;">(${sign}${changePercent.toFixed(2)}%)</span>
                        </td>
                        <td style="padding: 1rem; color: #64748b;">${(function(v){ v=Number(v)||0; if(v>=1e8) return (v/1e8).toFixed(2)+'亿手'; if(v>=1e4) return (v/1e4).toFixed(2)+'万手'; return v.toFixed(0)+'手'; })(item.volume)}</td>
                        <td style="padding: 1rem; color: #64748b;">${((item.amount || 0) / 100000000).toFixed(2)}亿</td>
                        <td style="padding: 1rem; color: #64748b;">${item.turnover_rate ? item.turnover_rate.toFixed(2) + '%' : '--'}</td>
                    </tr>
                `;
            }).join('');

        } catch (e) {
            console.error('加载每日行情失败:', e);
            tableBody.innerHTML = `<tr><td colspan="10" style="padding: 3rem; text-align: center; color: #dc2626;">数据加载失败: ${e.message}</td></tr>`;
        }
    },

    // 过滤报告
    filterReports() {
        const filters = document.querySelectorAll('.filter-select');
        const typeFilter = filters[0].value;
        const industryFilter = filters[1].value;

        CommonUtils.showToast(`筛选条件：${typeFilter}/${industryFilter}`, 'info');

        // 实际项目中这里会根据过滤条件重新加载报告列表
    },

    // 打开报告
    openReport(reportTitle) {
        CommonUtils.showToast(`打开报告：${reportTitle}`, 'info');
        // 实际项目中这里会打开报告详情页面
    },

    // 开始数据更新（定期刷新已关闭）
    startDataUpdate() {}
};

// DOM加载完成后初始化
document.addEventListener('DOMContentLoaded', () => {
    AnalysisPage.init();
}); 