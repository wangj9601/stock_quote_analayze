/**
 * 分析频道 · 个股综合分析（RPE / SBBR / GMS / URT + 阻力支撑 + 形态 + 波段趋势 + 江恩）
 */
const StockMultiStrategy = {
    API_BASE_URL: typeof API_BASE_URL !== 'undefined' ? API_BASE_URL : '',
    running: false,
    exporting: false,
    observing: false,
    gannObserving: false,
    lastStrategy: null,
    lastStrategyError: null,
    lastStock: null,
    lastTradeDate: null,
    lastLevels: null,
    lastRs: null,
    lastPattern: null,
    lastSwing: null,
    lastGann: null,
    lastTradePlan: null,
    lastEmFundFlow: null,
    lastMargin: null,
    mainFlowChart: null,
    marginChart: null,
    lastUseRealtime: false,
    lastRealtime: null,
    embeddedMode: false,
    MAX_WATCHLIST_BATCH: 0,
    /** 未勾选「一次分析全部」时的建议上限；0 表示不限制 */
    WATCHLIST_BATCH_SOFT_LIMIT: 15,
    /** 批量单票完整分析超时（毫秒）；含策略+明细，超时后 Abort 释放后端连接 */
    BATCH_FETCH_TIMEOUT_MS: 90000,
    /** 批量股票并行度：P1 单请求降为 2 连接 + 服务端信号量保护，可安全提升至 3 并发 */
    BATCH_CONCURRENCY: 3,
    /** 单票内明细接口并行度（相对强度/资金/阻力/形态/波段/江恩） */
    BATCH_DETAIL_CONCURRENCY: 2,
    stockSessions: {},
    activeSessionKey: null,
    watchlistStocks: [],
    industryBoardCatalog: [],
    conceptBoardCatalog: [],
    leaderStockOptions: [],
    industryLeaderStockOptions: [],
    conceptLeaderStockOptions: [],
    _industryCatalogLoaded: false,
    _conceptCatalogLoaded: false,

    init() {
        const btn = document.getElementById('ssaAnalyzeBtn');
        if (btn) {
            btn.addEventListener('click', () => this.analyze());
        }
        const rtBtn = document.getElementById('ssaRealtimeAnalyzeBtn');
        if (rtBtn) {
            rtBtn.addEventListener('click', () => this.analyze({ useRealtime: true }));
        }
        const exportBtn = document.getElementById('ssaExportPdfBtn');
        if (exportBtn) {
            exportBtn.addEventListener('click', () => this.exportPdf());
        }
        const exportPngBtn = document.getElementById('ssaExportPngBtn');
        if (exportPngBtn) {
            exportPngBtn.addEventListener('click', () => this.exportPng());
        }
        const observeBtn = document.getElementById('ssaTradeObserveBtn');
        if (observeBtn) {
            observeBtn.addEventListener('click', () => this.addTradeObserve());
        }
        const watchlistBtn = document.getElementById('ssaWatchlistBtn');
        if (watchlistBtn) {
            watchlistBtn.addEventListener('click', () => this.toggleWatchlist());
        }
        const gannObserveBtn = document.getElementById('ssaGannTradeObserveBtn');
        if (gannObserveBtn) {
            gannObserveBtn.addEventListener('click', () => this.addGannTradeObserve());
        }
        const codeInput = document.getElementById('ssaStockCode');
        if (codeInput) {
            codeInput.addEventListener('keydown', (e) => {
                if (e.key === 'Enter') {
                    e.preventDefault();
                    this.analyze();
                }
            });
            codeInput.addEventListener('input', () => {
                this.updateTradeObserveBtn();
                this.updateGannTradeObserveBtn();
                this.updateWatchlistBtn();
            });
        }
        this.bindWatchlistPanel();
        this.bindLeaderPanel();
        const dateEl = document.getElementById('ssaTradeDate');
        if (dateEl) {
            dateEl.addEventListener('change', () => this.updateTradeObserveBtn());
        }
        this.updateExportBtn();
        this.updateTradeObserveBtn();
        this.bindScrollFab();
        this._bindRsHistoryDelegation();
        this.bindMainForceTools();
        this.bindMainFundFlowTools();
        this.bindAuctionTools();
        void this.ensureUserWatchlistCodes().then(() => this.updateWatchlistBtn());
    },

    /** 个股详情页嵌入式面板：无代码输入框，按钮文案为「刷新」。 */
    initEmbedded() {
        if (this._embeddedInited) return;
        this._embeddedInited = true;
        this.embeddedMode = true;
        const btn = document.getElementById('ssaAnalyzeBtn');
        if (btn) {
            btn.textContent = '刷新';
            btn.addEventListener('click', () => this.analyze());
        }
        const rtBtn = document.getElementById('ssaRealtimeAnalyzeBtn');
        if (rtBtn) {
            rtBtn.addEventListener('click', () => this.analyze({ useRealtime: true }));
        }
        const exportBtn = document.getElementById('ssaExportPdfBtn');
        if (exportBtn) {
            exportBtn.addEventListener('click', () => this.exportPdf());
        }
        const exportPngBtn = document.getElementById('ssaExportPngBtn');
        if (exportPngBtn) {
            exportPngBtn.addEventListener('click', () => this.exportPng());
        }
        const observeBtn = document.getElementById('ssaTradeObserveBtn');
        if (observeBtn) {
            observeBtn.addEventListener('click', () => this.addTradeObserve());
        }
        const watchlistBtn = document.getElementById('ssaWatchlistBtn');
        if (watchlistBtn) {
            watchlistBtn.addEventListener('click', () => this.toggleWatchlist());
        }
        const gannObserveBtn = document.getElementById('ssaGannTradeObserveBtn');
        if (gannObserveBtn) {
            gannObserveBtn.addEventListener('click', () => this.addGannTradeObserve());
        }
        const dateEl = document.getElementById('ssaTradeDate');
        if (dateEl) {
            dateEl.addEventListener('change', () => this.updateTradeObserveBtn());
        }
        this.updateExportBtn();
        this.updateTradeObserveBtn();
        this._bindRsHistoryDelegation();
        this.bindMainForceTools();
        this.bindMainFundFlowTools();
        this.bindAuctionTools();
        void this.ensureUserWatchlistCodes().then(() => this.updateWatchlistBtn());
    },

    /** 委托绑定集合竞价「刷新竞价」按钮（兼容 Tab 切换 DOM 重绘）。 */
    bindAuctionTools() {
        if (this._auctionToolsBound) return;
        this._auctionToolsBound = true;
        document.addEventListener('click', (e) => {
            const btn = e.target && e.target.closest ? e.target.closest('#ssaAuctionRefreshBtn') : null;
            if (!btn || !btn.closest('#ssaAuctionBlock')) return;
            e.preventDefault();
            const code = btn.getAttribute('data-code') || this._currentAnalysisCode();
            const td = btn.getAttribute('data-date') || '';
            if (!code) return;
            void this.refreshAuctionLive(code, td, { silent: false });
        });
    },

    async refreshAuctionLive(code, tradeDate, opts) {
        const options = opts || {};
        const codeNorm = String(code || '').trim();
        if (!codeNorm || this._auctionRefreshingCode === codeNorm) return;
        const ownerKey = this.activeSessionKey || this._sessionKey(codeNorm);
        this._auctionRefreshingCode = codeNorm;
        const btn = document.getElementById('ssaAuctionRefreshBtn');
        if (btn) {
            btn.disabled = true;
            btn.textContent = '拉取中…';
        }
        try {
            const q = new URLSearchParams({ live: 'true', stage: 'final' });
            if (tradeDate) q.set('date', String(tradeDate).slice(0, 10));
            const resp = await this._authFetchTimeout(
                `${this.API_BASE_URL}/api/market/auction/stock/${encodeURIComponent(codeNorm)}?${q.toString()}`,
                {},
                6000
            );
            const payload = await resp.json().catch(() => ({}));
            // 防串会话：用户已切到别的股票 Tab 时直接丢弃 UI 更新
            if (this.activeSessionKey && this.activeSessionKey !== ownerKey) return;
            const auctionHost = document.getElementById('ssaAuctionHost');
            if (resp.ok && payload.success && payload.data && auctionHost) {
                this.lastAuction = { ok: true, data: payload.data, error: null, can_async_refresh: false };
                this.renderAuction(auctionHost, payload.data);
                this.setBlockOk('ssaAuctionStatus', '');
                const st = document.getElementById('ssaAuctionStatus');
                if (st) st.hidden = true;
                // 同步刷新综合交易计划，纳入新拉取的集合竞价证据
                if (typeof this.loadTradePlanSection === 'function') {
                    void this.loadTradePlanSection(codeNorm, this.lastTradeDate || '');
                }
                if (!options.silent && window.CommonUtils && CommonUtils.showToast) {
                    CommonUtils.showToast('已更新当日集合竞价并刷新综合策略', 'success');
                }
            } else if (!options.silent && window.CommonUtils && CommonUtils.showToast) {
                CommonUtils.showToast(payload.message || '集合竞价暂未获取到数据', 'warning');
            }
        } catch (e) {
            if (!options.silent && window.CommonUtils && CommonUtils.showToast) {
                CommonUtils.showToast((e && e.message) || '刷新集合竞价失败', 'warning');
            }
        } finally {
            if (this._auctionRefreshingCode === codeNorm) {
                this._auctionRefreshingCode = null;
            }
            const curBtn = document.getElementById('ssaAuctionRefreshBtn');
            if (curBtn) {
                curBtn.disabled = false;
                curBtn.textContent = '刷新竞价';
            }
        }
    },

    /**
     * 委托绑定主力资金流向「展开明细」「补采」。
     * 资金流向区块会整段重绘，直接绑节点会丢失。
     */
    bindMainFundFlowTools() {
        if (this._mainFundFlowToolsBound) return;
        this._mainFundFlowToolsBound = true;
        document.addEventListener('click', (e) => {
            const t = e.target && e.target.closest
                ? e.target.closest('#ssaMainFlowExpandBtn, #ssaMainFlowCollectBtn')
                : null;
            if (!t) return;
            if (!t.closest('#ssaFundFlowHost') && !t.closest('#ssaMainFlowMount')) return;
            e.preventDefault();
            if (t.id === 'ssaMainFlowCollectBtn') {
                void this.fetchMainForceData();
                return;
            }
            this.toggleMainFlowDetail();
        });
        window.addEventListener('resize', () => {
            if (this.mainFlowChart) {
                try { this.mainFlowChart.resize(); } catch (err) { /* ignore */ }
            }
        });
    },

    /**
     * 委托绑定主力入场工具按钮。
     * 会话 Tab 恢复会 innerHTML 重写 #ssaMainForceBlock，直接绑在节点上的监听会丢失。
     */
    bindMainForceTools() {
        if (this._mfeToolsBound) return;
        this._mfeToolsBound = true;
        document.addEventListener('click', (e) => {
            const t = e.target && e.target.closest ? e.target.closest(
                '#ssaMainForceFetchBtn, #ssaMainForceImportToggle, #ssaMainForceImportCancel, #ssaMainForceImportSubmit, #ssaMainForceImportTpl'
            ) : null;
            if (!t) return;
            if (!t.closest('#ssaMainForceBlock')) return;
            const id = t.id;
            if (id === 'ssaMainForceFetchBtn') {
                e.preventDefault();
                void this.fetchMainForceData();
                return;
            }
            if (id === 'ssaMainForceImportToggle') {
                e.preventDefault();
                this.toggleMainForceImport(null);
                return;
            }
            if (id === 'ssaMainForceImportCancel') {
                e.preventDefault();
                this.toggleMainForceImport(false);
                return;
            }
            if (id === 'ssaMainForceImportSubmit') {
                e.preventDefault();
                void this.submitMainForceImport();
                return;
            }
            if (id === 'ssaMainForceImportTpl') {
                e.preventDefault();
                window.open(
                    `${this.API_BASE_URL}/api/stock_fund_flow/em/import/template`,
                    '_blank',
                    'noopener'
                );
            }
        });
    },

    _currentAnalysisCode() {
        if (this.lastStock && this.lastStock.code) {
            return String(this.lastStock.code).trim();
        }
        const el = document.getElementById('ssaStockCode');
        const raw = el ? String(el.value || '').trim() : '';
        return raw.split(/\s+/)[0] || '';
    },

    toggleMainForceImport(show) {
        const panel = document.getElementById('ssaMainForceImportPanel');
        if (!panel) return;
        const next = show == null ? panel.hidden : !!show;
        panel.hidden = !next;
        if (next) {
            const ta = document.getElementById('ssaMainForceImportText');
            if (ta && ta.focus) ta.focus();
        }
    },

    _setMainForceImportStatus(message, kind) {
        const el = document.getElementById('ssaMainForceImportStatus');
        if (!el) return;
        if (!message) {
            el.hidden = true;
            el.textContent = '';
            el.className = 'ssa-mfe-import-status';
            return;
        }
        el.hidden = false;
        el.textContent = message;
        el.className = 'ssa-mfe-import-status' + (kind ? ` is-${kind}` : '');
    },

    _setMainForceCollectBusy(busy) {
        const fetchBtn = document.getElementById('ssaMainForceFetchBtn');
        const collectBtn = document.getElementById('ssaMainFlowCollectBtn');
        if (fetchBtn) {
            fetchBtn.disabled = !!busy;
            fetchBtn.textContent = busy ? '拉取中…' : '拉取数据';
        }
        if (collectBtn) {
            collectBtn.disabled = !!busy;
            collectBtn.textContent = busy ? '补采中…' : '补采';
            collectBtn.setAttribute('aria-busy', busy ? 'true' : 'false');
        }
    },

    async fetchMainForceData() {
        const code = this._currentAnalysisCode();
        if (!code) {
            CommonUtils.showToast('请先分析一只股票', 'warning');
            return;
        }
        if (this._mainForceCollecting) return;
        this._mainForceCollecting = true;
        this._setMainForceCollectBusy(true);
        this.setBlockLoading('ssaMainForceBlock', 'ssaMainForceStatus', '正在拉取 Tushare，失败将回退东财…');
        const fundFlowStatus = document.getElementById('ssaFundFlowStatus');
        if (fundFlowStatus) {
            fundFlowStatus.hidden = false;
            fundFlowStatus.className = 'ssa-block-status is-loading';
            fundFlowStatus.textContent = '正在补采主力分档（近 120 日）…';
        }
        try {
            const q = new URLSearchParams({
                code,
                source: 'auto',
                days: '120',
                sync: 'true',
            });
            const resp = await this._authFetchTimeout(
                `${this.API_BASE_URL}/api/stock_fund_flow/main_force/collect?${q.toString()}`,
                { method: 'POST' },
                120000
            );
            const payload = await resp.json().catch(() => ({}));
            if (!payload.success) {
                throw new Error(payload.message || '拉取失败');
            }
            const src = (payload.data && payload.data.source) || 'em';
            const n = (payload.data && payload.data.upserted) || 0;
            CommonUtils.showToast(`已写入 ${n} 日（${src}）`, 'success');
            await this.reloadMainForceEntry();
            if (fundFlowStatus) {
                fundFlowStatus.hidden = true;
                fundFlowStatus.textContent = '';
                fundFlowStatus.className = 'ssa-block-status';
            }
        } catch (e) {
            const msg = (e && e.message) || '拉取失败';
            this.setBlockError('ssaMainForceStatus', msg);
            if (fundFlowStatus) {
                fundFlowStatus.hidden = false;
                fundFlowStatus.className = 'ssa-block-status is-error';
                fundFlowStatus.textContent = msg;
            }
            CommonUtils.showToast(msg, 'error');
        } finally {
            this._mainForceCollecting = false;
            this._setMainForceCollectBusy(false);
        }
    },

    async submitMainForceImport() {
        const code = this._currentAnalysisCode();
        if (!code) {
            CommonUtils.showToast('请先分析一只股票', 'warning');
            return;
        }
        const fileEl = document.getElementById('ssaMainForceImportFile');
        const textEl = document.getElementById('ssaMainForceImportText');
        const unitEl = document.getElementById('ssaMainForceImportUnit');
        const file = fileEl && fileEl.files && fileEl.files[0];
        const text = textEl ? String(textEl.value || '').trim() : '';
        if (!file && !text) {
            this._setMainForceImportStatus('请选择文件或粘贴表格', 'error');
            return;
        }
        const submitBtn = document.getElementById('ssaMainForceImportSubmit');
        if (submitBtn) submitBtn.disabled = true;
        this._setMainForceImportStatus('正在写入…', 'loading');
        try {
            const fd = new FormData();
            fd.append('code', code);
            fd.append('amount_unit', (unitEl && unitEl.value) || 'auto');
            if (text) fd.append('text', text);
            if (file) fd.append('file', file);
            const resp = await this._authFetchTimeout(
                `${this.API_BASE_URL}/api/stock_fund_flow/em/import`,
                { method: 'POST', body: fd },
                60000
            );
            const payload = await resp.json().catch(() => ({}));
            if (!payload.success) {
                throw new Error(payload.message || '导入失败');
            }
            const n = (payload.data && payload.data.upserted) || 0;
            this._setMainForceImportStatus(`已写入 ${n} 日，正在重算…`, 'ok');
            CommonUtils.showToast(`已导入 ${n} 日分档数据`, 'success');
            await this.reloadMainForceEntry();
            this.toggleMainForceImport(false);
        } catch (e) {
            const msg = (e && e.message) || '导入失败';
            this._setMainForceImportStatus(msg, 'error');
            CommonUtils.showToast(msg, 'error');
        } finally {
            if (submitBtn) submitBtn.disabled = false;
        }
    },

    async reloadMainForceEntry() {
        const code = this._currentAnalysisCode();
        const mfeBlock = document.getElementById('ssaMainForceBlock');
        const mfeHost = document.getElementById('ssaMainForceHost');
        if (!code || !mfeHost) return;
        if (mfeBlock) mfeBlock.hidden = false;
        this.setBlockLoading('ssaMainForceBlock', 'ssaMainForceStatus', '正在重算主力入场…');
        try {
            const resp = await this._authFetchTimeout(
                `${this.API_BASE_URL}/api/stock_fund_flow/main_force_entry?code=${encodeURIComponent(code)}&days=60`,
                {},
                30000
            );
            const payload = await resp.json().catch(() => ({}));
            if (payload.success && payload.data) {
                this.lastMainForceEntry = { ok: true, data: payload.data, error: null };
                this.renderMainForceEntry(mfeHost, payload.data);
                this.setBlockOk('ssaMainForceStatus', '');
                const st = document.getElementById('ssaMainForceStatus');
                if (st) st.hidden = true;
            } else {
                this.lastMainForceEntry = {
                    ok: false,
                    data: null,
                    error: payload.message || '仍无分档数据',
                };
                this.renderMainForceEmpty(mfeHost, payload.message || '仍无分档数据');
                const st = document.getElementById('ssaMainForceStatus');
                if (st) st.hidden = true;
            }
            await this.loadMainFundFlow(code);
        } catch (e) {
            this.renderMainForceEmpty(mfeHost, (e && e.message) || '重算失败');
            await this.loadMainFundFlow(code);
        }
    },

    renderMainForceEmpty(host, message) {
        if (!host) return;
        const msg = message || '暂无主力分档数据';
        host.innerHTML = `
            <div class="ssa-mfe-empty">
              <p>${this.esc(msg)}</p>
              <p class="ssa-fund-flow-hint">点「拉取数据」会先走 Tushare moneyflow，失败再走东财；也可「导入数据」上传 CSV。同花顺净额不能替代分档主力。</p>
            </div>`;
    },

    /** 嵌入模式：由详情页传入 code/name 触发分析。 */
    async analyzeForCode(code, name) {
        const codeInput = document.getElementById('ssaStockCode');
        if (!codeInput) {
            this._pendingQuery = { code: String(code || '').trim(), name: String(name || '').trim() };
            return this.analyze();
        }
        const c = String(code || '').trim();
        const n = String(name || '').trim();
        codeInput.value = n ? `${c} ${n}` : c;
        this.embeddedMode = true;
        return this.analyze();
    },

    _resolveAnalyzeQuery() {
        const codeInput = document.getElementById('ssaStockCode');
        if (codeInput && (codeInput.value || '').trim()) {
            let query = (codeInput.value || '').trim();
            const firstToken = query.split(/\s+/)[0];
            const firstBody = /^(sh|sz|bj|hk)/i.test(firstToken) ? firstToken.slice(2) : firstToken;
            if (/^\d{4,6}$/.test(firstBody)) query = firstToken;
            return { query, firstToken };
        }
        if (this._pendingQuery && this._pendingQuery.code) {
            const c = this._pendingQuery.code;
            const n = this._pendingQuery.name || '';
            return { query: n ? `${c} ${n}` : c, firstToken: c.split(/\s+/)[0] };
        }
        return null;
    },

    /**
     * 从 URL 启动分析（仅执行一次）：
     * - ?batch=watchlist：自选股「全部交易分析」，每只一个 Tab
     * - ?batch=selected：板块/龙头中军勾选后的批量交易分析
     * - ?code=&name=：单只自动分析
     */
    bootstrapFromUrl() {
        if (this._urlBootstrapped) return;
        let params;
        try {
            params = new URLSearchParams(window.location.search || '');
        } catch (e) {
            return;
        }
        const batch = (params.get('batch') || '').trim();
        if (batch === 'watchlist' || batch === 'selected') {
            this._urlBootstrapped = true;
            // 等面板切换完成后再启动，避免首屏未就绪
            const run = () => {
                void this._bootstrapWatchlistBatch(params, batch).catch((err) => {
                    console.error('[StockMultiStrategy] 批量分析启动失败', err);
                    if (window.CommonUtils && CommonUtils.showToast) {
                        CommonUtils.showToast('批量分析启动失败，请重试', 'error');
                    }
                });
            };
            if (typeof window.requestAnimationFrame === 'function') {
                window.requestAnimationFrame(() => window.setTimeout(run, 0));
            } else {
                window.setTimeout(run, 0);
            }
            return;
        }
        const code = (params.get('code') || '').trim();
        const name = (params.get('name') || '').trim();
        if (!code) return;
        this._urlBootstrapped = true;
        const input = document.getElementById('ssaStockCode');
        if (input) {
            input.value = name ? `${code} ${name}` : code;
        }
        void this.analyze();
    },

    /** 读取并清除批量分析载荷（localStorage + sessionStorage，跨标签页） */
    _consumeWatchlistBatchStorage(batchKind) {
        const keys = [];
        if (batchKind === 'selected') {
            keys.push(
                (window.StockTradeLink && StockTradeLink.BATCH_STORAGE_KEY) ||
                    'ssa_trade_analysis_batch'
            );
        } else {
            keys.push('ssa_watchlist_batch');
            // 兼容：若自选入口改写为统一 key，仍可读
            keys.push(
                (window.StockTradeLink && StockTradeLink.BATCH_STORAGE_KEY) ||
                    'ssa_trade_analysis_batch'
            );
        }
        const stores = [];
        try {
            if (window.localStorage) stores.push(window.localStorage);
        } catch (e) { /* ignore */ }
        try {
            if (window.sessionStorage) stores.push(window.sessionStorage);
        } catch (e) { /* ignore */ }

        let stocks = [];
        for (const key of keys) {
            for (const store of stores) {
                let raw = null;
                try {
                    raw = store.getItem(key);
                } catch (e) {
                    continue;
                }
                if (!raw) continue;
                try {
                    const data = JSON.parse(raw);
                    const ts = Number(data && data.ts) || 0;
                    if (ts && Date.now() - ts > 5 * 60 * 1000) {
                        try { store.removeItem(key); } catch (e2) { /* ignore */ }
                        continue;
                    }
                    const list = Array.isArray(data && data.stocks) ? data.stocks : [];
                    const parsed = list
                        .map((s) => ({
                            code: String((s && s.code) || '').trim(),
                            name: String((s && (s.name || s.stock_name)) || '').trim(),
                        }))
                        .filter((s) => s.code);
                    if (parsed.length) {
                        stocks = parsed;
                        break;
                    }
                } catch (e) {
                    /* try next */
                }
            }
            if (stocks.length) break;
        }
        // 成功取到后再清除，避免解析失败时误删
        if (stocks.length) {
            for (const key of keys) {
                for (const store of stores) {
                    try { store.removeItem(key); } catch (e) { /* ignore */ }
                }
            }
        }
        return stocks;
    },

    /** 从 URL codes 参数解析股票列表（兼容 %2C 与异常 2C 前缀） */
    _parseBatchCodesParam(params) {
        const codesRaw = ((params && params.get('codes')) || '').trim();
        if (!codesRaw) return [];
        return codesRaw
            .split(/[,，\s]+/)
            .map((c) => {
                let t = String(c || '').trim();
                if (!t) return '';
                try {
                    t = decodeURIComponent(t).trim();
                } catch (e) { /* keep t */ }
                // 兼容错误编码产生的 "2C002603" 前缀
                if (/^2C\d{5,6}$/i.test(t)) t = t.slice(2);
                if (/^\d{1,6}$/.test(t)) t = t.padStart(6, '0');
                return t;
            })
            .filter(Boolean);
    },

    /**
     * 自选股 / 勾选角色批量入口：勾选「一次分析全部」、按只建 Tab 并并行分析。
     */
    async _bootstrapWatchlistBatch(params, batchKind) {
        const allowAllEl = document.getElementById('ssaAnalyzeAllSelected');
        if (allowAllEl) allowAllEl.checked = true;

        let stocks = this._consumeWatchlistBatchStorage(batchKind || 'watchlist');
        if (!stocks.length) {
            const codes = this._parseBatchCodesParam(params);
            // 仅尝试补名称；失败不影响按 codes 启动
            try {
                await this.loadWatchlistOptions();
            } catch (e) { /* ignore */ }
            const byCode = new Map(
                (this.watchlistStocks || []).map((s) => [String(s.code), s])
            );
            stocks = codes.map((code) => {
                const hit = byCode.get(code);
                return { code, name: (hit && hit.name) || '' };
            });
        }
        if (!stocks.length) {
            const msg =
                batchKind === 'selected' ? '未找到待分析的股票列表' : '未找到待分析的自选股';
            if (window.CommonUtils && CommonUtils.showToast) {
                CommonUtils.showToast(msg, 'warning');
            } else {
                console.warn('[StockMultiStrategy]', msg);
            }
            const empty = document.getElementById('ssaEmpty');
            if (empty) {
                empty.hidden = false;
                empty.textContent = msg + '（请从选股/板块重新勾选后打开）';
            }
            return;
        }

        this._watchlistSelectedCodes = new Set(stocks.map((s) => String(s.code)));
        try {
            this.updateWatchlistSummary();
        } catch (e) { /* ignore */ }
        await this.analyzeWatchlistBatch(stocks, { skipLargeConfirm: true });
    },

    bindScrollFab() {
        if (window.PageScrollFab && typeof window.PageScrollFab.bindDual === 'function') {
            window.PageScrollFab.bindDual({
                fabId: 'ssaScrollFab',
                topBtnId: 'ssaScrollTopBtn',
                bottomBtnId: 'ssaScrollBottomBtn',
                showTopAfterPx: 240,
                nearBottomPx: 120,
                onlyWhenScrollable: true,
            });
            if (typeof window.PageScrollFab.setVisible === 'function') {
                window.PageScrollFab.setVisible('ssaScrollFab', true);
            }
            return;
        }
        // 无公共模块时降级：不再绑定旧单按钮
    },

    syncScrollFab() {
        const fab = document.getElementById('ssaScrollFab');
        const opts = fab && fab._scrollFabDualOpts;
        if (opts && window.PageScrollFab && typeof window.PageScrollFab.syncDual === 'function') {
            window.PageScrollFab.syncDual(opts);
        }
    },

    scrollPageTop() {
        window.scrollTo({ top: 0, left: 0, behavior: 'smooth' });
        window.setTimeout(() => this.syncScrollFab(), 380);
    },

    scrollPageBottom() {
        const metrics =
            window.PageScrollFab && typeof window.PageScrollFab.scrollMetrics === 'function'
                ? window.PageScrollFab.scrollMetrics()
                : this._scrollMetrics();
        window.scrollTo({ top: metrics.scrollHeight, left: 0, behavior: 'smooth' });
        window.setTimeout(() => this.syncScrollFab(), 380);
    },

    _scrollMetrics() {
        const doc = document.documentElement;
        const body = document.body;
        const scrollTop =
            window.pageYOffset ||
            (doc && doc.scrollTop) ||
            (body && body.scrollTop) ||
            0;
        const viewport = window.innerHeight || (doc && doc.clientHeight) || 0;
        const scrollHeight = Math.max(
            doc ? doc.scrollHeight : 0,
            body ? body.scrollHeight : 0,
            doc ? doc.offsetHeight : 0,
            body ? body.offsetHeight : 0
        );
        return { scrollTop, viewport, scrollHeight };
    },

    bindWatchlistPanel() {
        if (this._watchlistBound || this.embeddedMode) return;
        const pickBtn = document.getElementById('ssaWatchlistPickBtn');
        const overlay = document.getElementById('ssaWatchlistPickerModal');
        if (!pickBtn || !overlay) return;
        this._watchlistBound = true;
        this._watchlistSelectedCodes = new Set();
        this._watchlistPickerDraft = new Set();

        pickBtn.addEventListener('click', () => {
            void this.openWatchlistPicker();
        });
        ['ssaWatchlistPickerClose', 'ssaWatchlistPickerCancel'].forEach((id) => {
            const el = document.getElementById(id);
            if (el) el.addEventListener('click', () => this.hideWatchlistPicker());
        });
        overlay.addEventListener('click', (e) => {
            if (e.target === overlay) this.hideWatchlistPicker();
        });
        const searchEl = document.getElementById('ssaWatchlistPickerSearch');
        if (searchEl) {
            searchEl.addEventListener('input', () => this.renderWatchlistPickerList());
            searchEl.addEventListener('keydown', (e) => {
                if (e.key === 'Escape') {
                    e.preventDefault();
                    this.hideWatchlistPicker();
                }
            });
        }
        const selAll = document.getElementById('ssaWatchlistPickerSelectAll');
        if (selAll) {
            selAll.addEventListener('click', () => this.watchlistPickerSelectAllVisible());
        }
        const clearBtn = document.getElementById('ssaWatchlistPickerClear');
        if (clearBtn) {
            clearBtn.addEventListener('click', () => this.watchlistPickerClearVisible());
        }
        const confirmBtn = document.getElementById('ssaWatchlistPickerConfirm');
        if (confirmBtn) {
            confirmBtn.addEventListener('click', () => this.confirmWatchlistPicker());
        }
        const listEl = document.getElementById('ssaWatchlistPickerList');
        if (listEl) {
            listEl.addEventListener('change', (e) => {
                const t = e.target;
                if (!t || !t.matches('input[type="checkbox"][data-code]')) return;
                const code = t.getAttribute('data-code') || '';
                if (!code) return;
                if (t.checked) this._watchlistPickerDraft.add(code);
                else this._watchlistPickerDraft.delete(code);
                this.updateWatchlistPickerCount();
            });
        }
        this.updateWatchlistSummary();
    },

    async openWatchlistPicker() {
        await this.loadWatchlistOptions();
        this._watchlistPickerDraft = new Set(this._watchlistSelectedCodes || []);
        const searchEl = document.getElementById('ssaWatchlistPickerSearch');
        if (searchEl) searchEl.value = '';
        this.renderWatchlistPickerList();
        const overlay = document.getElementById('ssaWatchlistPickerModal');
        if (overlay) {
            overlay.style.display = 'flex';
            overlay.setAttribute('aria-hidden', 'false');
        }
        if (searchEl) window.setTimeout(() => searchEl.focus(), 0);
    },

    hideWatchlistPicker() {
        const overlay = document.getElementById('ssaWatchlistPickerModal');
        if (overlay) {
            overlay.style.display = 'none';
            overlay.setAttribute('aria-hidden', 'true');
        }
    },

    _filteredWatchlistItems() {
        const q = String(document.getElementById('ssaWatchlistPickerSearch')?.value || '')
            .trim()
            .toLowerCase();
        const items = this.watchlistStocks || [];
        if (!q) return items.slice();
        return items.filter((item) => {
            const text = `${item.code || ''} ${item.name || ''}`.toLowerCase();
            return text.includes(q);
        });
    },

    updateWatchlistPickerCount() {
        const countEl = document.getElementById('ssaWatchlistPickerCount');
        if (!countEl) return;
        const total = (this.watchlistStocks || []).length;
        const filtered = this._filteredWatchlistItems().length;
        const selected = (this._watchlistPickerDraft || new Set()).size;
        const q = String(document.getElementById('ssaWatchlistPickerSearch')?.value || '').trim();
        if (q) {
            countEl.textContent = `匹配 ${filtered} / 共 ${total} · 已勾选 ${selected}`;
        } else {
            countEl.textContent = `共 ${total} 个可选 · 已勾选 ${selected}`;
        }
    },

    renderWatchlistPickerList() {
        const listEl = document.getElementById('ssaWatchlistPickerList');
        if (!listEl) return;
        const items = this._filteredWatchlistItems();
        this.updateWatchlistPickerCount();
        if (!(this.watchlistStocks || []).length) {
            listEl.innerHTML = '<div class="lm-board-picker-empty">暂无自选股，请先在自选页添加</div>';
            return;
        }
        if (!items.length) {
            listEl.innerHTML = '<div class="lm-board-picker-empty">无匹配股票</div>';
            return;
        }
        const draft = this._watchlistPickerDraft || new Set();
        listEl.innerHTML = items.map((item) => {
            const code = item.code || '';
            const name = item.name || '';
            const checked = draft.has(code) ? ' checked' : '';
            const title = name ? `${code} ${name}` : code;
            return `<label class="lm-board-picker-item" title="${this.escAttr(title)}">
                <input type="checkbox" data-code="${this.escAttr(code)}" data-name="${this.escAttr(name)}"${checked}>
                <span class="lm-board-picker-item-text">
                    <span class="lm-board-picker-name">${this.esc(name || code)}</span>
                    <span class="lm-board-picker-code">${this.esc(code)}</span>
                </span>
            </label>`;
        }).join('');
    },

    watchlistPickerSelectAllVisible() {
        this._filteredWatchlistItems().forEach((item) => {
            if (item.code) this._watchlistPickerDraft.add(item.code);
        });
        this.renderWatchlistPickerList();
    },

    watchlistPickerClearVisible() {
        this._filteredWatchlistItems().forEach((item) => {
            if (item.code) this._watchlistPickerDraft.delete(item.code);
        });
        this.renderWatchlistPickerList();
    },

    confirmWatchlistPicker() {
        this._watchlistSelectedCodes = new Set(this._watchlistPickerDraft || []);
        this.updateWatchlistSummary();
        this.hideWatchlistPicker();
    },

    updateWatchlistSummary() {
        const el = document.getElementById('ssaWatchlistSummary');
        if (!el) return;
        const selected = this.getSelectedWatchlistStocks();
        const n = selected.length;
        const total = (this.watchlistStocks || []).length;
        if (!n) {
            el.textContent = total
                ? `未选择自选股（共 ${total} 只），点击「选择自选」`
                : '未选择自选股，点击「选择自选」';
            return;
        }
        if (n <= 3) {
            el.textContent = `已选 ${n} 只：${selected.map((s) => (s.name ? `${s.code} ${s.name}` : s.code)).join('、')}`;
            return;
        }
        const preview = selected.slice(0, 2).map((s) => (s.name ? `${s.code} ${s.name}` : s.code)).join('、');
        el.textContent = `已选 ${n} 只：${preview} 等`;
    },

    getSelectedWatchlistStocks() {
        const codes = this._watchlistSelectedCodes || new Set();
        if (!codes.size) return [];
        const byCode = new Map((this.watchlistStocks || []).map((s) => [s.code, s]));
        return Array.from(codes).map((code) => {
            const hit = byCode.get(code);
            return { code, name: (hit && hit.name) || '' };
        }).filter((item) => item.code);
    },

    async loadWatchlistOptions() {
        if (this._watchlistLoaded) return;
        // 软检查：未登录时静默跳过（批量分析可用 URL codes / localStorage，不应被踢去登录页）
        try {
            const userInfo = CommonUtils.auth && typeof CommonUtils.auth.getUserInfo === 'function'
                ? CommonUtils.auth.getUserInfo()
                : null;
            if (!userInfo || !userInfo.id) return;
        } catch (e) {
            return;
        }
        try {
            const raw = await CommonUtils.watchlist.getItems();
            const seen = new Set();
            const items = [];
            raw.forEach((item) => {
                const code = String(item.code || item.stock_code || '').trim();
                if (!code || seen.has(code)) return;
                seen.add(code);
                const name = String(item.name || item.stock_name || '').trim();
                items.push({ code, name });
            });
            this.watchlistStocks = items;
            this._watchlistLoaded = true;
            this._userWatchlistCodes = new Set(
                items.map((s) => this._normalizeObserveCode(s.code)).filter(Boolean)
            );
            this.updateWatchlistSummary();
            this.updateWatchlistBtn();
        } catch (e) {
            console.warn('加载自选股失败', e);
        }
    },


    bindLeaderPanel() {
        if (this._leaderBound || this.embeddedMode) return;
        const industryBtn = document.getElementById('ssaLeaderPickBtn');
        const conceptBtn = document.getElementById('ssaConceptLeaderPickBtn');
        const overlay = document.getElementById('ssaLeaderPickerModal');
        if (!overlay || (!industryBtn && !conceptBtn)) return;
        this._leaderBound = true;
        this._leaderBoardKind = 'industry';
        this._industryLeaderSelectedBoardCodes = [];
        this._conceptLeaderSelectedBoardCodes = [];
        this._industryLeaderSelectedCodes = new Set();
        this._conceptLeaderSelectedCodes = new Set();
        this.industryLeaderStockOptions = [];
        this.conceptLeaderStockOptions = [];
        this._leaderBoardDraft = new Set();
        this._leaderStockDraft = new Set();
        this.leaderStockOptions = [];

        if (industryBtn) {
            industryBtn.addEventListener('click', () => {
                void this.openLeaderPicker('industry');
            });
        }
        if (conceptBtn) {
            conceptBtn.addEventListener('click', () => {
                void this.openLeaderPicker('concept');
            });
        }
        ['ssaLeaderPickerClose', 'ssaLeaderPickerCancel', 'ssaLeaderStockCancel'].forEach((id) => {
            const el = document.getElementById(id);
            if (el) el.addEventListener('click', () => this.hideLeaderPicker());
        });
        overlay.addEventListener('click', (e) => {
            if (e.target === overlay) this.hideLeaderPicker();
        });

        const boardSearch = document.getElementById('ssaLeaderBoardSearch');
        if (boardSearch) {
            boardSearch.addEventListener('input', () => this.renderLeaderBoardList());
            boardSearch.addEventListener('keydown', (e) => {
                if (e.key === 'Escape') {
                    e.preventDefault();
                    this.hideLeaderPicker();
                }
            });
        }
        const stockSearch = document.getElementById('ssaLeaderStockSearch');
        if (stockSearch) {
            stockSearch.addEventListener('input', () => this.renderLeaderStockList());
        }
        const boardSelAll = document.getElementById('ssaLeaderBoardSelectAll');
        if (boardSelAll) {
            boardSelAll.addEventListener('click', () => this.leaderBoardSelectAllVisible());
        }
        const boardClear = document.getElementById('ssaLeaderBoardClear');
        if (boardClear) {
            boardClear.addEventListener('click', () => this.leaderBoardClearVisible());
        }
        const onLoad = () => {
            void this.loadLeaderStocksFromBoards();
        };
        const loadBtn = document.getElementById('ssaLeaderLoadStocksBtn');
        if (loadBtn) loadBtn.addEventListener('click', onLoad);
        const loadBtnTop = document.getElementById('ssaLeaderLoadStocksBtnTop');
        if (loadBtnTop) loadBtnTop.addEventListener('click', onLoad);
        const backBtn = document.getElementById('ssaLeaderBackToBoards');
        if (backBtn) {
            backBtn.addEventListener('click', () => this.showLeaderBoardStep());
        }
        const stockSelAll = document.getElementById('ssaLeaderStockSelectAll');
        if (stockSelAll) {
            stockSelAll.addEventListener('click', () => this.leaderStockSelectAllVisible());
        }
        const stockClear = document.getElementById('ssaLeaderStockClear');
        if (stockClear) {
            stockClear.addEventListener('click', () => this.leaderStockClearVisible());
        }
        const onConfirm = () => this.confirmLeaderPicker();
        const confirmBtn = document.getElementById('ssaLeaderStockConfirm');
        if (confirmBtn) confirmBtn.addEventListener('click', onConfirm);
        const confirmBtnTop = document.getElementById('ssaLeaderStockConfirmTop');
        if (confirmBtnTop) confirmBtnTop.addEventListener('click', onConfirm);

        const boardList = document.getElementById('ssaLeaderBoardList');
        if (boardList) {
            boardList.addEventListener('change', (e) => {
                const t = e.target;
                if (!t || !t.matches('input[type="checkbox"][data-board-code]')) return;
                const code = t.getAttribute('data-board-code') || '';
                if (!code) return;
                if (t.checked) this._leaderBoardDraft.add(code);
                else this._leaderBoardDraft.delete(code);
                this.updateLeaderBoardCount();
            });
        }
        const stockList = document.getElementById('ssaLeaderStockList');
        if (stockList) {
            stockList.addEventListener('change', (e) => {
                const t = e.target;
                if (!t || !t.matches('input[type="checkbox"][data-code]')) return;
                const code = t.getAttribute('data-code') || '';
                if (!code) return;
                if (t.checked) this._leaderStockDraft.add(code);
                else this._leaderStockDraft.delete(code);
                this.updateLeaderStockCount();
            });
        }
        this.updateLeaderSummary('industry');
        this.updateLeaderSummary('concept');
    },

    _normalizeLeaderKind(kind) {
        return kind === 'concept' ? 'concept' : 'industry';
    },

    _leaderKindLabel(kind) {
        return this._normalizeLeaderKind(kind) === 'concept' ? '概念' : '行业';
    },

    _leaderIncludeMidChecked(kind) {
        const id = this._normalizeLeaderKind(kind) === 'concept'
            ? 'ssaConceptLeaderIncludeMid'
            : 'ssaLeaderIncludeMid';
        return !!document.getElementById(id)?.checked;
    },

    async openLeaderPicker(kind) {
        this._leaderBoardKind = this._normalizeLeaderKind(kind);
        await this.loadBoardCatalog(this._leaderBoardKind);
        const savedBoards = this._leaderBoardKind === 'concept'
            ? (this._conceptLeaderSelectedBoardCodes || [])
            : (this._industryLeaderSelectedBoardCodes || []);
        const savedCodes = this._leaderBoardKind === 'concept'
            ? (this._conceptLeaderSelectedCodes || new Set())
            : (this._industryLeaderSelectedCodes || new Set());
        this.leaderStockOptions = this._leaderBoardKind === 'concept'
            ? (this.conceptLeaderStockOptions || [])
            : (this.industryLeaderStockOptions || []);
        this._leaderBoardDraft = new Set(savedBoards);
        this._leaderStockDraft = new Set(savedCodes);
        const boardSearch = document.getElementById('ssaLeaderBoardSearch');
        if (boardSearch) boardSearch.value = '';
        const stockSearch = document.getElementById('ssaLeaderStockSearch');
        if (stockSearch) stockSearch.value = '';
        this.showLeaderBoardStep();
        this.renderLeaderBoardList();
        const overlay = document.getElementById('ssaLeaderPickerModal');
        if (overlay) {
            overlay.style.display = 'flex';
            overlay.setAttribute('aria-hidden', 'false');
        }
        if (boardSearch) window.setTimeout(() => boardSearch.focus(), 0);
    },

    hideLeaderPicker() {
        const overlay = document.getElementById('ssaLeaderPickerModal');
        if (overlay) {
            overlay.style.display = 'none';
            overlay.setAttribute('aria-hidden', 'true');
        }
    },

    showLeaderBoardStep() {
        const boards = document.getElementById('ssaLeaderStepBoards');
        const stocks = document.getElementById('ssaLeaderStepStocks');
        if (boards) boards.hidden = false;
        if (stocks) stocks.hidden = true;
        const label = this._leaderKindLabel(this._leaderBoardKind);
        const hint = document.getElementById('ssaLeaderPickerHint');
        if (hint) {
            hint.textContent =
                `步骤 1：勾选${label}板块 →「加载龙头」；步骤 2：勾选股票后确定。可选「含中军」。`;
        }
        const title = document.getElementById('ssaLeaderPickerTitle');
        if (title) title.textContent = `选择${label}龙头股 · 选板块`;
    },

    showLeaderStockStep() {
        const boards = document.getElementById('ssaLeaderStepBoards');
        const stocks = document.getElementById('ssaLeaderStepStocks');
        if (boards) boards.hidden = true;
        if (stocks) stocks.hidden = false;
        const label = this._leaderKindLabel(this._leaderBoardKind);
        const hint = document.getElementById('ssaLeaderPickerHint');
        if (hint) {
            const n = (this.leaderStockOptions || []).length;
            const includeMid = this._leaderIncludeMidChecked(this._leaderBoardKind);
            hint.textContent =
                `步骤 2：已加载 ${n} 只（${includeMid ? '龙头+中军' : '仅龙头'}），勾选后确定。`;
        }
        const title = document.getElementById('ssaLeaderPickerTitle');
        if (title) title.textContent = `选择${label}龙头股 · 选股票`;
    },

    async loadBoardCatalog(kind) {
        const k = this._normalizeLeaderKind(kind);
        if (k === 'concept') {
            if (this._conceptCatalogLoaded) return;
        } else if (this._industryCatalogLoaded) {
            return;
        }
        if (!CommonUtils.checkLoginAndHandleExpiry()) return;
        const path = k === 'concept' ? 'concept_board' : 'industry_board';
        const label = this._leaderKindLabel(k);
        try {
            const resp = await authFetch(
                `${this.API_BASE_URL}/api/market/${path}/list?board_code_source=tonghuashun`
            );
            if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
            const payload = await resp.json();
            const list = Array.isArray(payload.data) ? payload.data : [];
            if (k === 'concept') {
                this.conceptBoardCatalog = list;
                this._conceptCatalogLoaded = true;
            } else {
                this.industryBoardCatalog = list;
                this._industryCatalogLoaded = true;
            }
        } catch (e) {
            console.warn(`加载${label}板块失败`, e);
            CommonUtils.showToast(`加载${label}板块失败`, 'error');
        }
    },

    async loadIndustryBoardCatalog() {
        return this.loadBoardCatalog('industry');
    },

    _leaderBoardCatalog() {
        return this._leaderBoardKind === 'concept'
            ? (this.conceptBoardCatalog || [])
            : (this.industryBoardCatalog || []);
    },

    _filteredLeaderBoards() {
        const q = String(document.getElementById('ssaLeaderBoardSearch')?.value || '')
            .trim()
            .toLowerCase();
        const items = this._leaderBoardCatalog();
        if (!q) return items.slice();
        return items.filter((b) => {
            const text = `${b.board_code || ''} ${b.board_name || ''}`.toLowerCase();
            return text.includes(q);
        });
    },

    updateLeaderBoardCount() {
        const countEl = document.getElementById('ssaLeaderBoardCount');
        if (!countEl) return;
        const total = this._leaderBoardCatalog().length;
        const filtered = this._filteredLeaderBoards().length;
        const selected = (this._leaderBoardDraft || new Set()).size;
        const q = String(document.getElementById('ssaLeaderBoardSearch')?.value || '').trim();
        countEl.textContent = q
            ? `匹配 ${filtered} / 共 ${total} · 已勾选 ${selected}`
            : `共 ${total} 个可选 · 已勾选 ${selected}`;
    },

    renderLeaderBoardList() {
        const listEl = document.getElementById('ssaLeaderBoardList');
        if (!listEl) return;
        const items = this._filteredLeaderBoards();
        const label = this._leaderKindLabel(this._leaderBoardKind);
        this.updateLeaderBoardCount();
        if (!this._leaderBoardCatalog().length) {
            listEl.innerHTML = `<div class="lm-board-picker-empty">暂无${label}板块数据</div>`;
            return;
        }
        if (!items.length) {
            listEl.innerHTML = '<div class="lm-board-picker-empty">无匹配板块</div>';
            return;
        }
        const draft = this._leaderBoardDraft || new Set();
        listEl.innerHTML = items.map((b) => {
            const code = String(b.board_code || '').trim();
            const name = String(b.board_name || '').trim();
            const checked = draft.has(code) ? ' checked' : '';
            const title = name ? `${name}（${code}）` : code;
            return `<label class="lm-board-picker-item" title="${this.escAttr(title)}">
                <input type="checkbox" data-board-code="${this.escAttr(code)}"${checked}>
                <span class="lm-board-picker-item-text">
                    <span class="lm-board-picker-name">${this.esc(name || code)}</span>
                    <span class="lm-board-picker-code">${this.esc(code)}</span>
                </span>
            </label>`;
        }).join('');
    },

    leaderBoardSelectAllVisible() {
        this._filteredLeaderBoards().forEach((b) => {
            const code = String(b.board_code || '').trim();
            if (code) this._leaderBoardDraft.add(code);
        });
        this.renderLeaderBoardList();
    },

    leaderBoardClearVisible() {
        this._filteredLeaderBoards().forEach((b) => {
            const code = String(b.board_code || '').trim();
            if (code) this._leaderBoardDraft.delete(code);
        });
        this.renderLeaderBoardList();
    },

    async loadLeaderStocksFromBoards() {
        const boardCodes = Array.from(this._leaderBoardDraft || []);
        const label = this._leaderKindLabel(this._leaderBoardKind);
        if (!boardCodes.length) {
            CommonUtils.showToast(`请先勾选至少一个${label}板块`, 'warning');
            return;
        }
        if (boardCodes.length > 40) {
            const ok = window.confirm(
                `已选 ${boardCodes.length} 个板块，加载龙头可能较慢，是否继续？`
            );
            if (!ok) return;
        }
        const includeMid = this._leaderIncludeMidChecked(this._leaderBoardKind);
        const boardPath = this._leaderBoardKind === 'concept' ? 'concept_board' : 'industry_board';
        const loadBtns = [
            document.getElementById('ssaLeaderLoadStocksBtn'),
            document.getElementById('ssaLeaderLoadStocksBtnTop'),
        ].filter(Boolean);
        loadBtns.forEach((btn) => {
            btn.disabled = true;
            btn.textContent = '加载中…';
        });
        try {
            const byCode = new Map();
            const concurrency = 6;
            let idx = 0;
            const catalog = this._leaderBoardCatalog();
            const worker = async () => {
                while (idx < boardCodes.length) {
                    const i = idx;
                    idx += 1;
                    const boardCode = boardCodes[i];
                    const board = catalog.find(
                        (x) => String(x.board_code) === String(boardCode)
                    );
                    const boardName = board ? (board.board_name || boardCode) : boardCode;
                    try {
                        const url =
                            `${this.API_BASE_URL}/api/market/${boardPath}/` +
                            `${encodeURIComponent(boardCode)}/roles?board_code_source=tonghuashun`;
                        const resp = await authFetch(url);
                        if (!resp.ok) continue;
                        const payload = await resp.json();
                        const data = payload.data || {};
                        const leaders = Array.isArray(data.leaders) ? data.leaders : [];
                        const mids = includeMid && Array.isArray(data.mids) ? data.mids : [];
                        [...leaders, ...mids].forEach((item) => {
                            const code = String(item.code || item.stock_code || '').trim();
                            if (!code) return;
                            const name = String(item.name || item.stock_name || '').trim();
                            const role = String(item.board_role || '').toLowerCase() === 'mid'
                                ? 'mid'
                                : 'leader';
                            const prev = byCode.get(code);
                            if (!prev) {
                                byCode.set(code, {
                                    code,
                                    name,
                                    role,
                                    board_name: boardName,
                                    board_code: boardCode,
                                    board_kind: this._leaderBoardKind,
                                });
                                return;
                            }
                            if (prev.role !== 'leader' && role === 'leader') {
                                prev.role = 'leader';
                            }
                            if (boardName && !(prev.board_name || '').includes(boardName)) {
                                prev.board_name = prev.board_name
                                    ? `${prev.board_name}、${boardName}`
                                    : boardName;
                            }
                        });
                    } catch (e) {
                        console.warn('加载板块龙头失败', boardCode, e);
                    }
                }
            };
            await Promise.all(
                Array.from({ length: Math.min(concurrency, boardCodes.length) }, () => worker())
            );
            this.leaderStockOptions = Array.from(byCode.values()).sort((a, b) =>
                String(a.code).localeCompare(String(b.code))
            );
            if (this._leaderBoardKind === 'concept') {
                this.conceptLeaderStockOptions = this.leaderStockOptions.slice();
                this._conceptLeaderSelectedBoardCodes = boardCodes.slice();
            } else {
                this.industryLeaderStockOptions = this.leaderStockOptions.slice();
                this._industryLeaderSelectedBoardCodes = boardCodes.slice();
            }
            const prevSelected = this._leaderBoardKind === 'concept'
                ? (this._conceptLeaderSelectedCodes || new Set())
                : (this._industryLeaderSelectedCodes || new Set());
            this._leaderStockDraft = new Set(
                prevSelected.size
                    ? Array.from(prevSelected).filter((c) => byCode.has(c))
                    : this.leaderStockOptions.map((s) => s.code)
            );
            if (!this.leaderStockOptions.length) {
                CommonUtils.showToast(`所选${label}板块暂无龙头/中军数据`, 'warning');
                return;
            }
            this.showLeaderStockStep();
            this.renderLeaderStockList();
        } finally {
            loadBtns.forEach((btn) => {
                btn.disabled = false;
                btn.textContent = btn.id === 'ssaLeaderLoadStocksBtn' ? '加载龙头 →' : '加载龙头';
            });
        }
    },

    _filteredLeaderStocks() {
        const q = String(document.getElementById('ssaLeaderStockSearch')?.value || '')
            .trim()
            .toLowerCase();
        const items = this.leaderStockOptions || [];
        if (!q) return items.slice();
        return items.filter((item) => {
            const text = `${item.code || ''} ${item.name || ''} ${item.board_name || ''}`.toLowerCase();
            return text.includes(q);
        });
    },

    updateLeaderStockCount() {
        const countEl = document.getElementById('ssaLeaderStockCount');
        if (!countEl) return;
        const total = (this.leaderStockOptions || []).length;
        const filtered = this._filteredLeaderStocks().length;
        const selected = (this._leaderStockDraft || new Set()).size;
        const q = String(document.getElementById('ssaLeaderStockSearch')?.value || '').trim();
        countEl.textContent = q
            ? `匹配 ${filtered} / 共 ${total} · 已勾选 ${selected}`
            : `共 ${total} 个可选 · 已勾选 ${selected}`;
    },

    renderLeaderStockList() {
        const listEl = document.getElementById('ssaLeaderStockList');
        if (!listEl) return;
        const items = this._filteredLeaderStocks();
        this.updateLeaderStockCount();
        if (!(this.leaderStockOptions || []).length) {
            listEl.innerHTML = '<div class="lm-board-picker-empty">暂无龙头股，请返回重新选板加载</div>';
            return;
        }
        if (!items.length) {
            listEl.innerHTML = '<div class="lm-board-picker-empty">无匹配股票</div>';
            return;
        }
        const draft = this._leaderStockDraft || new Set();
        listEl.innerHTML = items.map((item) => {
            const code = item.code || '';
            const name = item.name || '';
            const role = item.role === 'mid' ? 'mid' : 'leader';
            const roleLabel = role === 'mid' ? '中军' : '龙头';
            const checked = draft.has(code) ? ' checked' : '';
            const boardMeta = item.board_name
                ? `<span class="ssa-leader-board-meta">${this.esc(item.board_name)}</span>`
                : '';
            const title = name ? `${code} ${name}` : code;
            return `<label class="lm-board-picker-item" title="${this.escAttr(title)}">
                <input type="checkbox" data-code="${this.escAttr(code)}" data-name="${this.escAttr(name)}"${checked}>
                <span class="lm-board-picker-item-text">
                    <span class="lm-board-picker-name">
                        ${this.esc(name || code)}
                        <span class="ssa-leader-role-tag${role === 'mid' ? ' is-mid' : ''}">${roleLabel}</span>
                    </span>
                    <span class="lm-board-picker-code">${this.esc(code)}</span>
                    ${boardMeta}
                </span>
            </label>`;
        }).join('');
    },

    leaderStockSelectAllVisible() {
        this._filteredLeaderStocks().forEach((item) => {
            if (item.code) this._leaderStockDraft.add(item.code);
        });
        this.renderLeaderStockList();
    },

    leaderStockClearVisible() {
        this._filteredLeaderStocks().forEach((item) => {
            if (item.code) this._leaderStockDraft.delete(item.code);
        });
        this.renderLeaderStockList();
    },

    confirmLeaderPicker() {
        const selected = new Set(this._leaderStockDraft || []);
        const boards = Array.from(this._leaderBoardDraft || []);
        if (this._leaderBoardKind === 'concept') {
            this._conceptLeaderSelectedCodes = selected;
            this.conceptLeaderStockOptions = (this.leaderStockOptions || []).slice();
            this._conceptLeaderSelectedBoardCodes = boards;
        } else {
            this._industryLeaderSelectedCodes = selected;
            this.industryLeaderStockOptions = (this.leaderStockOptions || []).slice();
            this._industryLeaderSelectedBoardCodes = boards;
        }
        this.updateLeaderSummary(this._leaderBoardKind);
        this.hideLeaderPicker();
    },

    updateLeaderSummary(kind) {
        const k = this._normalizeLeaderKind(kind || this._leaderBoardKind || 'industry');
        const elId = k === 'concept' ? 'ssaConceptLeaderSummary' : 'ssaLeaderSummary';
        const el = document.getElementById(elId);
        if (!el) return;
        const label = this._leaderKindLabel(k);
        const selected = this.getSelectedLeaderStocks(k);
        const n = selected.length;
        const boards = k === 'concept'
            ? (this._conceptLeaderSelectedBoardCodes || []).length
            : (this._industryLeaderSelectedBoardCodes || []).length;
        if (!n) {
            el.textContent = boards
                ? `未勾选龙头股（已备选板块 ${boards} 个），点击「选择${label}龙头」`
                : `未选择${label}龙头，点击「选择${label}龙头」`;
            return;
        }
        if (n <= 3) {
            el.textContent = `已选 ${n} 只：${selected.map((s) => (s.name ? `${s.code} ${s.name}` : s.code)).join('、')}`;
            return;
        }
        const preview = selected.slice(0, 2).map((s) => (s.name ? `${s.code} ${s.name}` : s.code)).join('、');
        el.textContent = `已选 ${n} 只：${preview} 等`;
    },

    getSelectedLeaderStocks(kind) {
        const k = kind ? this._normalizeLeaderKind(kind) : null;
        const packs = [];
        if (!k || k === 'industry') {
            packs.push({
                codes: this._industryLeaderSelectedCodes || new Set(),
                options: this.industryLeaderStockOptions || [],
            });
        }
        if (!k || k === 'concept') {
            packs.push({
                codes: this._conceptLeaderSelectedCodes || new Set(),
                options: this.conceptLeaderStockOptions || [],
            });
        }
        const map = new Map();
        packs.forEach(({ codes, options }) => {
            if (!codes || !codes.size) return;
            const byCode = new Map(options.map((s) => [s.code, s]));
            codes.forEach((code) => {
                if (!code || map.has(code)) return;
                const hit = byCode.get(code);
                map.set(code, { code, name: (hit && hit.name) || '' });
            });
        });
        return Array.from(map.values());
    },

    /** 自选 + 行业龙头 + 概念龙头 去重合并，供批量分析 */
    getSelectedBatchStocks() {
        const map = new Map();
        this.getSelectedWatchlistStocks().forEach((s) => {
            if (s.code) map.set(s.code, s);
        });
        this.getSelectedLeaderStocks().forEach((s) => {
            if (!s.code) return;
            if (!map.has(s.code)) map.set(s.code, s);
            else if (s.name && !map.get(s.code).name) map.set(s.code, s);
        });
        return Array.from(map.values());
    },

    _sessionKey(code) {
        let c = String(code || '').trim();
        if (/^(sh|sz|bj|hk)/i.test(c)) c = c.slice(2);
        return c || '';
    },

    _ensureStockTab(key, code, name) {
        if (!key || this.embeddedMode) return;
        if (!this.stockSessions) this.stockSessions = {};
        if (!this.stockSessions[key]) {
            this.stockSessions[key] = {
                key,
                code: code || key,
                name: name || '',
                status: 'pending',
                state: null,
                dom: null,
                errorMessage: '',
            };
        } else {
            if (code) this.stockSessions[key].code = code;
            if (name) this.stockSessions[key].name = name;
        }
        const tabsEl = document.getElementById('ssaStockTabs');
        if (tabsEl) tabsEl.hidden = false;
    },

    _sessionTradePlan(session) {
        if (!session) return null;
        const fromState = session.state && session.state.lastTradePlan;
        const fromBundle = session.bundle && session.bundle.tradePlan;
        const tp = fromState || fromBundle;
        if (!tp || !tp.ok) return null;
        return tp.plan || null;
    },

    /** 短线买入/承接，或中长线偏多 → Tab 角标星号 */
    _sessionIsBullish(session) {
        const plan = this._sessionTradePlan(session);
        if (!plan || typeof plan !== 'object') return false;
        const short = String(plan.stance_short || '').toLowerCase();
        const medium = String(plan.stance_medium || '').toLowerCase();
        if (short === 'buy') return true;
        if (medium === 'bull' || medium === 'bullish') return true;
        const shortLab = String(plan.stance_short_label || plan.short_term?.action_label || '');
        const mediumLab = String(plan.stance_medium_label || plan.medium_term?.bias_label || '');
        if (shortLab.includes('偏多') || mediumLab.includes('偏多')) return true;
        return false;
    },

    _renderStockTabs() {
        const host = document.getElementById('ssaStockTabs');
        if (!host || this.embeddedMode) return;
        if (!this.stockSessions) this.stockSessions = {};
        const keys = Object.keys(this.stockSessions);
        if (!keys.length) {
            host.hidden = true;
            host.innerHTML = '';
            return;
        }
        host.hidden = false;
        const canClose = !this._batchAnalyzing;
        host.innerHTML = keys.map((key) => {
            const s = this.stockSessions[key];
            const label = s.name ? `${s.code} ${s.name}` : s.code;
            const bullish = this._sessionIsBullish(s);
            const cls = [
                'ssa-stock-tab',
                key === this.activeSessionKey ? 'active' : '',
                s.status === 'loading' || s.status === 'fetched' ? 'is-loading' : '',
                s.status === 'error' ? 'is-error' : '',
                bullish ? 'is-bullish' : '',
            ].filter(Boolean).join(' ');
            const star = bullish
                ? `<span class="ssa-stock-tab-star" title="短线或中长线偏多" aria-label="短线或中长线偏多">★</span>`
                : '';
            const closeBtn = canClose
                ? `<span class="ssa-stock-tab-close" data-close-key="${this.escAttr(key)}" title="关闭" role="button" tabindex="0" aria-label="关闭 ${this.escAttr(label)}">×</span>`
                : '';
            return `<button type="button" class="${cls}" data-session-key="${this.escAttr(key)}" role="tab" aria-selected="${key === this.activeSessionKey ? 'true' : 'false'}">${star}<span class="ssa-stock-tab-label">${this.esc(label)}</span>${closeBtn}</button>`;
        }).join('');
        if (!host.dataset.bound) {
            host.dataset.bound = '1';
            host.addEventListener('click', (e) => {
                const closeEl = e.target.closest('.ssa-stock-tab-close[data-close-key]');
                if (closeEl) {
                    e.preventDefault();
                    e.stopPropagation();
                    this._closeStockTab(closeEl.getAttribute('data-close-key'));
                    return;
                }
                const btn = e.target.closest('.ssa-stock-tab[data-session-key]');
                if (!btn) return;
                this._switchStockTab(btn.getAttribute('data-session-key'), { persistPrevious: true });
            });
        }
    },

    _closeStockTab(key) {
        if (!key || this.embeddedMode || this._batchAnalyzing) return;
        if (!this.stockSessions || !this.stockSessions[key]) return;

        const keys = Object.keys(this.stockSessions);
        const closingActive = this.activeSessionKey === key;
        const idx = keys.indexOf(key);

        delete this.stockSessions[key];

        // 同步取消自选 / 行业龙头 / 概念龙头勾选状态（若仍在已选集合中）
        if (this._watchlistSelectedCodes && this._watchlistSelectedCodes.has(key)) {
            this._watchlistSelectedCodes.delete(key);
            this.updateWatchlistSummary();
        }
        let leaderChanged = false;
        if (this._industryLeaderSelectedCodes && this._industryLeaderSelectedCodes.has(key)) {
            this._industryLeaderSelectedCodes.delete(key);
            leaderChanged = true;
            this.updateLeaderSummary('industry');
        }
        if (this._conceptLeaderSelectedCodes && this._conceptLeaderSelectedCodes.has(key)) {
            this._conceptLeaderSelectedCodes.delete(key);
            leaderChanged = true;
            this.updateLeaderSummary('concept');
        }
        if (leaderChanged) {
            // summaries already refreshed above
        }

        const remain = Object.keys(this.stockSessions);
        if (!remain.length) {
            this.activeSessionKey = null;
            this._renderStockTabs();
            this.hideResultBlocks();
            const empty = document.getElementById('ssaEmpty');
            if (empty) {
                empty.hidden = false;
                empty.textContent = '已关闭全部标签。可重新选择自选股 / 行业龙头 / 概念龙头或输入代码后分析。';
            }
            this.updateExportBtn();
            return;
        }

        if (closingActive) {
            const nextKey = remain[Math.min(idx, remain.length - 1)] || remain[0];
            this._switchStockTab(nextKey, { persistPrevious: false });
        } else {
            this._renderStockTabs();
        }
    },

    _switchStockTab(key, opts) {
        if (!key || this.embeddedMode) return;
        const options = opts || {};
        const session = this.stockSessions && this.stockSessions[key];
        if (!session) return;

        // 批量分析进行中：允许切换到已拉取完成的 Tab（按需懒渲染），阻止切到仍在 loading 的 Tab
        if (this._batchAnalyzing && session.status === 'loading') {
            return;
        }

        if (options.persistPrevious && this.activeSessionKey && this.activeSessionKey !== key) {
            this._persistActiveSession();
        }
        this.activeSessionKey = key;
        const empty = document.getElementById('ssaEmpty');
        const codeInput = document.getElementById('ssaStockCode');
        if (codeInput && session.code) {
            codeInput.value = session.name ? `${session.code} ${session.name}` : session.code;
        }
        // P2 渐进懒渲染：首次切入 fetched 会话时再渲染并缓存 DOM，绝不打断其他 Tab
        if (session.status === 'fetched' && session.bundle) {
            this.hideCandidates();
            this.hideResultBlocks();
            this._applyAnalysisBundle(session.bundle);
            this._persistSessionKey(key);
            session.status = 'ready';
            session.bundle = null;
            this._renderStockTabs();
            if (empty) empty.hidden = true;
            return;
        }
        this._renderStockTabs();
        if (session.status === 'loading') {
            this.hideCandidates();
            this.hideResultBlocks();
            if (empty) {
                empty.hidden = false;
                empty.textContent = this._batchAnalyzing ? '批量分析进行中，请稍候…' : '正在分析…';
            }
            return;
        }
        if (session.state && session.dom) {
            this._restoreSession(session);
            if (empty) empty.hidden = true;
            return;
        }
        this.hideResultBlocks();
        if (empty) {
            if (session.status === 'error') {
                empty.hidden = false;
                empty.textContent = session.errorMessage || '分析失败';
            } else {
                empty.hidden = false;
                empty.textContent = '暂无分析结果';
            }
        }
    },

    _captureState() {
        return {
            lastStrategy: this.lastStrategy,
            lastStrategyError: this.lastStrategyError,
            lastStock: this.lastStock,
            lastTradeDate: this.lastTradeDate,
            lastLevels: this.lastLevels,
            lastRs: this.lastRs,
            lastFundFlow: this.lastFundFlow,
            lastEmFundFlow: this.lastEmFundFlow,
            lastMargin: this.lastMargin,
            lastAuction: this.lastAuction,
            lastPattern: this.lastPattern,
            lastSwing: this.lastSwing,
            lastGann: this.lastGann,
            lastTradePlan: this.lastTradePlan,
        };
    },

    _applyState(state) {
        if (!state) return;
        this.lastStrategy = state.lastStrategy;
        this.lastStrategyError = state.lastStrategyError;
        this.lastStock = state.lastStock;
        this.lastTradeDate = state.lastTradeDate;
        this.lastLevels = state.lastLevels;
        this.lastRs = state.lastRs;
        this.lastFundFlow = state.lastFundFlow;
        this.lastEmFundFlow = state.lastEmFundFlow;
        this.lastMargin = state.lastMargin || null;
        this.lastAuction = state.lastAuction;
        this.lastPattern = state.lastPattern;
        this.lastSwing = state.lastSwing;
        this.lastGann = state.lastGann;
        this.lastTradePlan = state.lastTradePlan;
    },

    _captureDom() {
        const pick = (id) => {
            const el = document.getElementById(id);
            if (!el) return { html: '', hidden: true, className: '', text: '' };
            return {
                html: el.innerHTML,
                hidden: !!el.hidden,
                className: el.className || '',
                text: el.textContent || '',
            };
        };
        return {
            meta: pick('ssaMeta'),
            strategy: pick('ssaResults'),
            strategyBlock: pick('ssaStrategyBlock'),
            rsHost: pick('ssaRsHost'),
            rsBlock: pick('ssaRsBlock'),
            rsStatus: pick('ssaRsStatus'),
            fundFlowHost: pick('ssaFundFlowHost'),
            fundFlowBlock: pick('ssaFundFlowBlock'),
            fundFlowStatus: pick('ssaFundFlowStatus'),
            mainForceHost: pick('ssaMainForceHost'),
            mainForceBlock: pick('ssaMainForceBlock'),
            mainForceStatus: pick('ssaMainForceStatus'),
            auctionHost: pick('ssaAuctionHost'),
            auctionBlock: pick('ssaAuctionBlock'),
            auctionStatus: pick('ssaAuctionStatus'),
            levelsHost: pick('ssaLevelsHost'),
            levelsBlock: pick('ssaLevelsBlock'),
            levelsStatus: pick('ssaLevelsStatus'),
            patternHost: pick('ssaPatternHost'),
            patternBlock: pick('ssaPatternBlock'),
            patternStatus: pick('ssaPatternStatus'),
            swingHost: pick('ssaSwingHost'),
            swingBlock: pick('ssaSwingBlock'),
            swingStatus: pick('ssaSwingStatus'),
            gannHost: pick('ssaGannHost'),
            gannBlock: pick('ssaGannBlock'),
            gannStatus: pick('ssaGannStatus'),
            planHost: pick('ssaTradePlanHost'),
            planBlock: pick('ssaTradePlanBlock'),
            planStatus: pick('ssaTradePlanStatus'),
        };
    },

    _restoreDom(dom) {
        if (!dom) return;
        const apply = (id, snap) => {
            const el = document.getElementById(id);
            if (!el || !snap) return;
            el.innerHTML = snap.html || '';
            el.hidden = !!snap.hidden;
            if (snap.className) el.className = snap.className;
        };
        apply('ssaMeta', dom.meta);
        apply('ssaResults', dom.strategy);
        apply('ssaStrategyBlock', dom.strategyBlock);
        apply('ssaRsHost', dom.rsHost);
        apply('ssaRsBlock', dom.rsBlock);
        apply('ssaRsStatus', dom.rsStatus);
        apply('ssaFundFlowHost', dom.fundFlowHost);
        apply('ssaFundFlowBlock', dom.fundFlowBlock);
        apply('ssaFundFlowStatus', dom.fundFlowStatus);
        apply('ssaMainForceHost', dom.mainForceHost);
        apply('ssaMainForceBlock', dom.mainForceBlock);
        apply('ssaMainForceStatus', dom.mainForceStatus);
        apply('ssaAuctionHost', dom.auctionHost);
        apply('ssaAuctionBlock', dom.auctionBlock);
        apply('ssaAuctionStatus', dom.auctionStatus);
        apply('ssaLevelsHost', dom.levelsHost);
        apply('ssaLevelsBlock', dom.levelsBlock);
        apply('ssaLevelsStatus', dom.levelsStatus);
        apply('ssaPatternHost', dom.patternHost);
        apply('ssaPatternBlock', dom.patternBlock);
        apply('ssaPatternStatus', dom.patternStatus);
        apply('ssaSwingHost', dom.swingHost);
        apply('ssaSwingBlock', dom.swingBlock);
        apply('ssaSwingStatus', dom.swingStatus);
        apply('ssaGannHost', dom.gannHost);
        apply('ssaGannBlock', dom.gannBlock);
        apply('ssaGannStatus', dom.gannStatus);
        apply('ssaTradePlanHost', dom.planHost);
        apply('ssaTradePlanBlock', dom.planBlock);
        apply('ssaTradePlanStatus', dom.planStatus);
    },

    _persistActiveSession() {
        if (!this.activeSessionKey || this.embeddedMode) return;
        if (!this.stockSessions) this.stockSessions = {};
        const session = this.stockSessions[this.activeSessionKey];
        if (!session) return;
        session.state = this._captureState();
        session.dom = this._captureDom();
        if (this.lastStock && this.lastStock.code) session.code = this.lastStock.code;
        if (this.lastStock && this.lastStock.name) session.name = this.lastStock.name;
    },

    _restoreSession(session) {
        this.hideCandidates();
        this._applyState(session.state);
        this._restoreDom(session.dom);
        // innerHTML 恢复会丢掉 KDE/VP「应用」监听，需按当前标的重新绑定
        this._rebindLevelsControls();
        // RS / 主力入场工具已改为 document 事件委托，恢复 DOM 后无需再绑
        this._bindRsHistoryDelegation();
        this.bindMainForceTools();
        this.bindMainFundFlowTools();
        this._rehydrateMainFundFlowChart();
        this._rehydrateMarginBlock();
        this.updateExportBtn();
        this.updateTradeObserveBtn();
        this.updateGannTradeObserveBtn();
        this.updateWatchlistBtn();
    },

    _levelsStockCode() {
        if (this.lastStock && this.lastStock.code) return String(this.lastStock.code).trim();
        const d = this.lastLevels && this.lastLevels.data;
        if (d && (d.stock_code || d.code)) return String(d.stock_code || d.code).trim();
        const input = document.getElementById('ssaStockCode');
        if (input && input.value) {
            const token = String(input.value).trim().split(/\s+/)[0] || '';
            const body = /^(sh|sz|bj|hk)/i.test(token) ? token.slice(2) : token;
            if (/^\d{4,6}$/.test(body)) return token;
        }
        return '';
    },

    _rebindLevelsControls() {
        const host = document.getElementById('ssaLevelsHost');
        if (!host || typeof KdeLevelsTool === 'undefined') return;
        if (typeof KdeLevelsTool.rebindEmbeddedControls !== 'function') return;
        if (!host.querySelector('.ssa-kde-lookback-apply') && !host.querySelector('.ssa-vp-lookback-apply')) {
            return;
        }
        const code = this._levelsStockCode();
        KdeLevelsTool.rebindEmbeddedControls(host, {
            code,
            adjust: 'qfq',
            factor_source: 'auto',
            max_levels: 8,
            onUpdated: (result) => {
                this.lastLevels = {
                    ok: !!result.ok,
                    data: result.data || {},
                    error: result.ok ? null : (result.message || '阻力支撑计算失败'),
                };
                this.updateExportBtn();
                this._persistActiveSession();
            },
        });
    },

    hideCandidates() {
        const box = document.getElementById('ssaCandidates');
        const list = document.getElementById('ssaCandidateList');
        if (box) box.hidden = true;
        if (list) list.innerHTML = '';
    },

    clearExportState() {
        this.lastStrategy = null;
        this.lastStrategyError = null;
        this.lastStock = null;
        this.lastTradeDate = null;
        this.lastLevels = null;
        this.lastRs = null;
        this.lastFundFlow = null;
        this.lastEmFundFlow = null;
        this.lastMargin = null;
        this.disposeMainFlowChart();
        this.disposeMarginChart();
        this.lastAuction = null;
        this.lastPattern = null;
        this.lastSwing = null;
        this.lastGann = null;
        this.lastTradePlan = null;
        const planHost = document.getElementById('ssaTradePlanHost');
        if (planHost) planHost.innerHTML = '';
        const observeBtn = document.getElementById('ssaTradeObserveBtn');
        if (observeBtn) {
            observeBtn.classList.remove('is-added');
            delete observeBtn.dataset.observeCode;
            observeBtn.textContent = '交易观察';
        }
        this.resetGannTradeObserveBtn();
        this.updateExportBtn();
        this.updateTradeObserveBtn();
    },

    hasExportableResult() {
        return !!(
            this.lastStrategy ||
            this.lastLevels ||
            this.lastRs ||
            this.lastFundFlow ||
            this.lastAuction ||
            this.lastPattern ||
            this.lastSwing ||
            this.lastGann ||
            this.lastTradePlan ||
            this.lastStrategyError
        );
    },

    updateExportBtn() {
        const ok = this.hasExportableResult();
        const pdfBtn = document.getElementById('ssaExportPdfBtn');
        const pngBtn = document.getElementById('ssaExportPngBtn');
        if (pdfBtn) {
            pdfBtn.disabled = !ok || this.exporting;
            if (!this.exporting) pdfBtn.textContent = '导出 PDF';
        }
        if (pngBtn) {
            pngBtn.disabled = !ok || this.exporting;
            if (!this.exporting) pngBtn.textContent = '导出 PNG';
        }
        this.updateTradeObserveBtn();
        this.updateWatchlistBtn();
    },

    _normalizeObserveCode(raw) {
        let c = String(raw || '').trim();
        if (!c) return '';
        if (/^(sh|sz|bj|hk)/i.test(c)) c = c.slice(2);
        c = c.split(/[\s/|]/)[0].trim();
        if (/^\d+$/.test(c) && c.length === 5) return c.padStart(5, '0');
        if (/^\d+$/.test(c) && c.length <= 6) return c.padStart(6, '0');
        return '';
    },

    _inferObserveMarket(code) {
        const c = String(code || '').trim();
        if (c.length === 5 && /^\d+$/.test(c)) return 'HK';
        return 'CN';
    },

    _urtObserveKey(market, code) {
        const m = (market || 'CN').toUpperCase();
        const c = this._normalizeObserveCode(code);
        return c ? `${m}:${c}` : `${m}:`;
    },

    resolveObserveStock() {
        const fromLast = this.lastStock || {};
        let code = this._normalizeObserveCode(fromLast.code);
        let name = (fromLast.name || '').trim();
        if (!code) {
            const input = document.getElementById('ssaStockCode');
            const query = ((input && input.value) || '').trim();
            const firstToken = query.split(/\s+/)[0] || '';
            code = this._normalizeObserveCode(firstToken);
            if (code && query.length > firstToken.length) {
                name = query.slice(firstToken.length).trim() || name;
            }
        }
        if (!code) return null;
        return {
            code,
            name: name || code,
            market: this._inferObserveMarket(code),
        };
    },

    resolveObserveSignalDate() {
        const fromStrategy = this.lastStrategy && this.lastStrategy.trade_date
            ? String(this.lastStrategy.trade_date).slice(0, 10)
            : '';
        if (fromStrategy) return fromStrategy;
        if (this.lastTradeDate) return String(this.lastTradeDate).slice(0, 10);
        const dateEl = document.getElementById('ssaTradeDate');
        const asof = dateEl && dateEl.value ? String(dateEl.value).slice(0, 10) : '';
        if (asof) return asof;
        const swingAsof = this.lastSwing && this.lastSwing.asof
            ? String(this.lastSwing.asof).slice(0, 10)
            : '';
        if (swingAsof) return swingAsof;
        const gannAsof = this.lastGann && this.lastGann.asof
            ? String(this.lastGann.asof).slice(0, 10)
            : '';
        return gannAsof || '';
    },

    updateTradeObserveBtn() {
        const btn = document.getElementById('ssaTradeObserveBtn');
        if (!btn) return;
        if (this.observing) {
            btn.disabled = true;
            return;
        }
        const stock = this.resolveObserveStock();
        const ok = !!(stock && stock.code);
        const markedCode = btn.dataset.observeCode || '';
        if (btn.classList.contains('is-added')) {
            if (stock && stock.code && markedCode && markedCode !== stock.code) {
                btn.classList.remove('is-added');
                delete btn.dataset.observeCode;
                btn.textContent = '交易观察';
                btn.disabled = !ok;
                return;
            }
            btn.disabled = true;
            btn.textContent = '已观察';
            return;
        }
        btn.disabled = !ok;
        btn.textContent = '交易观察';
    },

    async ensureUserWatchlistCodes(force) {
        if (!force && this._userWatchlistCodes instanceof Set) return;
        const set = new Set();
        try {
            const userInfo = CommonUtils.auth && CommonUtils.auth.getUserInfo
                ? CommonUtils.auth.getUserInfo()
                : null;
            if (!userInfo || !userInfo.id) {
                this._userWatchlistCodes = set;
                return;
            }
            const raw = await CommonUtils.watchlist.getItems({ force: !!force });
            raw.forEach((item) => {
                const code = this._normalizeObserveCode(item.code || item.stock_code);
                if (code) set.add(code);
            });
        } catch (e) {
            console.warn('加载自选股状态失败', e);
        }
        this._userWatchlistCodes = set;
    },

    _isCurrentInWatchlist(code) {
        const c = this._normalizeObserveCode(code);
        if (!c || !(this._userWatchlistCodes instanceof Set)) return false;
        return this._userWatchlistCodes.has(c);
    },

    updateWatchlistBtn() {
        const btn = document.getElementById('ssaWatchlistBtn');
        if (!btn) return;
        if (this._watchlistToggling) {
            btn.disabled = true;
            return;
        }
        const stock = this.resolveObserveStock();
        const ok = !!(stock && stock.code);
        btn.disabled = !ok;
        if (!ok) {
            btn.classList.remove('is-watchlisted');
            btn.textContent = '加自选';
            btn.title = '将当前股票加入自选股';
            return;
        }
        const inList = this._isCurrentInWatchlist(stock.code);
        if (inList) {
            btn.classList.add('is-watchlisted');
            btn.textContent = '取消自选';
            btn.title = `从自选股中移除 ${stock.name || stock.code}`;
        } else {
            btn.classList.remove('is-watchlisted');
            btn.textContent = '加自选';
            btn.title = `将 ${stock.name || stock.code} 加入自选股`;
        }
    },

    async toggleWatchlist() {
        if (this._watchlistToggling) return;
        if (!CommonUtils.checkLoginAndHandleExpiry()) return;
        const stock = this.resolveObserveStock();
        if (!stock || !stock.code) {
            CommonUtils.showToast('请先输入有效的股票代码', 'warning');
            return;
        }
        await this.ensureUserWatchlistCodes();
        if (this._isCurrentInWatchlist(stock.code)) {
            await this.removeCurrentFromWatchlist(stock);
        } else {
            await this.addCurrentToWatchlist(stock);
        }
    },

    async addCurrentToWatchlist(stock) {
        const btn = document.getElementById('ssaWatchlistBtn');
        this._watchlistToggling = true;
        if (btn) {
            btn.disabled = true;
            btn.textContent = '加入中…';
        }
        try {
            const userInfo = CommonUtils.auth.getUserInfo();
            const res = await authFetch(`${this.API_BASE_URL}/api/watchlist`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    user_id: userInfo.id,
                    stock_code: stock.code,
                    stock_name: stock.name || stock.code,
                    group_name: 'default',
                }),
            });
            const result = await res.json().catch(() => ({}));
            if (!res.ok || !result.success) {
                throw new Error(result.message || `添加失败 ${res.status}`);
            }
            if (!(this._userWatchlistCodes instanceof Set)) {
                this._userWatchlistCodes = new Set();
            }
            this._userWatchlistCodes.add(stock.code);
            if (Array.isArray(this.watchlistStocks)
                && !this.watchlistStocks.some((s) => this._normalizeObserveCode(s.code) === stock.code)) {
                this.watchlistStocks.push({ code: stock.code, name: stock.name || '' });
            }
            CommonUtils.showToast(`已添加 ${stock.name || stock.code} 到自选股`, 'success');
            // 加入自选仅写库，不再调用第三方接口拉取历史行情/指标
        } catch (e) {
            console.error('添加到自选股失败', e);
            CommonUtils.showToast(e.message || '添加自选失败', 'error');
        } finally {
            this._watchlistToggling = false;
            this.updateWatchlistBtn();
        }
    },

    async removeCurrentFromWatchlist(stock) {
        const btn = document.getElementById('ssaWatchlistBtn');
        this._watchlistToggling = true;
        if (btn) {
            btn.disabled = true;
            btn.textContent = '移除中…';
        }
        try {
            const userInfo = CommonUtils.auth.getUserInfo();
            const res = await authFetch(`${this.API_BASE_URL}/api/watchlist/delete_by_code`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    user_id: userInfo.id,
                    stock_code: stock.code,
                }),
            });
            const result = await res.json().catch(() => ({}));
            if (!res.ok || !result.success) {
                throw new Error(result.message || `移除失败 ${res.status}`);
            }
            if (this._userWatchlistCodes instanceof Set) {
                this._userWatchlistCodes.delete(stock.code);
            }
            if (Array.isArray(this.watchlistStocks)) {
                this.watchlistStocks = this.watchlistStocks.filter(
                    (s) => this._normalizeObserveCode(s.code) !== stock.code
                );
            }
            CommonUtils.showToast(`已从自选股中移除 ${stock.name || stock.code}`, 'info');
        } catch (e) {
            console.error('从自选股删除失败', e);
            CommonUtils.showToast(e.message || '取消自选失败', 'error');
        } finally {
            this._watchlistToggling = false;
            this.updateWatchlistBtn();
        }
    },

    updateGannTradeObserveBtn() {
        const btn = document.getElementById('ssaGannTradeObserveBtn');
        if (!btn) return;
        if (this.gannObserving) {
            btn.disabled = true;
            return;
        }
        const stock = this.resolveObserveStock();
        const gannOk = !!(this.lastGann && this.lastGann.ok && !this.lastGann.error);
        const ok = !!(stock && stock.code && gannOk);
        const markedCode = btn.dataset.observeCode || '';
        if (btn.classList.contains('is-added')) {
            if (stock && stock.code && markedCode && markedCode !== stock.code) {
                btn.classList.remove('is-added');
                delete btn.dataset.observeCode;
                btn.textContent = '交易观察';
                btn.disabled = !ok;
                return;
            }
            btn.disabled = true;
            btn.textContent = '已观察';
            return;
        }
        btn.disabled = !ok;
        btn.textContent = '交易观察';
    },

    resetGannTradeObserveBtn() {
        const btn = document.getElementById('ssaGannTradeObserveBtn');
        if (!btn) return;
        btn.classList.remove('is-added');
        delete btn.dataset.observeCode;
        btn.textContent = '交易观察';
        btn.disabled = true;
    },

    async addGannTradeObserve() {
        if (this.gannObserving) return;
        if (!CommonUtils.checkLoginAndHandleExpiry()) return;
        const stock = this.resolveObserveStock();
        if (!stock || !stock.code) {
            CommonUtils.showToast('请先输入有效的股票代码并完成分析', 'warning');
            return;
        }
        if (!this.lastGann || !this.lastGann.ok || this.lastGann.error) {
            CommonUtils.showToast('请先完成江恩趋势预测后再加入观察', 'warning');
            return;
        }
        const signalDate = this.resolveObserveSignalDate();
        if (!signalDate) {
            CommonUtils.showToast('请先指定基准日，或先点击「分析」以确定交易日', 'warning');
            const dateEl = document.getElementById('ssaTradeDate');
            if (dateEl) dateEl.focus();
            return;
        }

        const btn = document.getElementById('ssaGannTradeObserveBtn');
        const key = this._urtObserveKey(stock.market, stock.code);
        this.gannObserving = true;
        if (btn) {
            btn.disabled = true;
            btn.textContent = '加入中…';
            btn.classList.remove('is-added');
            delete btn.dataset.observeCode;
        }

        try {
            const [obsRes, formalRes] = await Promise.all([
                authFetch(`${this.API_BASE_URL}/api/stock/trade-observe/codes?source=gann_trend`),
                authFetch(`${this.API_BASE_URL}/api/stock/formal-trade/codes`),
            ]);
            const obsCodes = obsRes.ok ? await obsRes.json().catch(() => []) : [];
            const formalCodes = formalRes.ok ? await formalRes.json().catch(() => []) : [];
            const obsSet = new Set(Array.isArray(obsCodes) ? obsCodes : []);
            const formalSet = new Set(Array.isArray(formalCodes) ? formalCodes : []);
            if (formalSet.has(key)) {
                CommonUtils.showToast('该股票已在正式交易中', 'info');
                if (btn) {
                    btn.textContent = '已观察';
                    btn.classList.add('is-added');
                    btn.dataset.observeCode = stock.code;
                    btn.disabled = true;
                }
                return;
            }
            if (obsSet.has(key)) {
                CommonUtils.showToast('已在江恩趋势交易观察列表中', 'info');
                if (btn) {
                    btn.textContent = '已观察';
                    btn.classList.add('is-added');
                    btn.dataset.observeCode = stock.code;
                    btn.disabled = true;
                }
                return;
            }

            const g = (this.lastGann.data && this.lastGann.data.gann_trend) || {};
            const verdict = g.verdict || {};
            const res = await authFetch(`${this.API_BASE_URL}/api/stock/trade-observe/add`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    code: stock.code,
                    market: stock.market,
                    name: stock.name || stock.code,
                    signal_date: signalDate,
                    source: 'gann_trend',
                    snapshot: {
                        source: 'gann_trend',
                        code: stock.code,
                        name: stock.name || stock.code,
                        signal_date: signalDate,
                        trade_date: signalDate,
                        bias: verdict.bias || g.bias || null,
                        bias_label: verdict.bias_label || null,
                        summary: verdict.summary || null,
                        asof: this.lastGann.asof || signalDate,
                    },
                }),
            });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) {
                const msg = data.detail || data.message || `加入失败(${res.status})`;
                throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
            }
            CommonUtils.showToast(`已加入交易观察（江恩趋势）：${stock.name || stock.code}`, 'success');
            if (btn) {
                btn.textContent = '已观察';
                btn.classList.add('is-added');
                btn.dataset.observeCode = stock.code;
                btn.disabled = true;
            }
        } catch (e) {
            CommonUtils.showToast(e.message || '加入交易观察失败', 'error');
            if (btn) {
                btn.textContent = '交易观察';
                btn.classList.remove('is-added');
                delete btn.dataset.observeCode;
            }
        } finally {
            this.gannObserving = false;
            if (btn && !btn.classList.contains('is-added')) {
                this.updateGannTradeObserveBtn();
            }
        }
    },

    async addTradeObserve() {
        if (this.observing) return;
        if (!CommonUtils.checkLoginAndHandleExpiry()) return;
        const stock = this.resolveObserveStock();
        if (!stock || !stock.code) {
            CommonUtils.showToast('请先输入有效的股票代码', 'warning');
            const codeInput = document.getElementById('ssaStockCode');
            if (codeInput) codeInput.focus();
            return;
        }
        const signalDate = this.resolveObserveSignalDate();
        if (!signalDate) {
            CommonUtils.showToast('请先指定基准日，或先点击「分析」以确定交易日', 'warning');
            const dateEl = document.getElementById('ssaTradeDate');
            if (dateEl) dateEl.focus();
            return;
        }

        const btn = document.getElementById('ssaTradeObserveBtn');
        const key = this._urtObserveKey(stock.market, stock.code);
        this.observing = true;
        if (btn) {
            btn.disabled = true;
            btn.textContent = '加入中…';
            btn.classList.remove('is-added');
            delete btn.dataset.observeCode;
        }

        try {
            const [obsRes, formalRes] = await Promise.all([
                authFetch(`${this.API_BASE_URL}/api/stock/trade-observe/codes`),
                authFetch(`${this.API_BASE_URL}/api/stock/formal-trade/codes`),
            ]);
            const obsCodes = obsRes.ok ? await obsRes.json().catch(() => []) : [];
            const formalCodes = formalRes.ok ? await formalRes.json().catch(() => []) : [];
            const obsSet = new Set(Array.isArray(obsCodes) ? obsCodes : []);
            const formalSet = new Set(Array.isArray(formalCodes) ? formalCodes : []);
            if (formalSet.has(key)) {
                CommonUtils.showToast('该股票已在正式交易中', 'info');
                if (btn) {
                    btn.textContent = '已观察';
                    btn.classList.add('is-added');
                    btn.dataset.observeCode = stock.code;
                    btn.disabled = true;
                }
                return;
            }
            if (obsSet.has(key)) {
                CommonUtils.showToast('已在交易观察列表中', 'info');
                if (btn) {
                    btn.textContent = '已观察';
                    btn.classList.add('is-added');
                    btn.dataset.observeCode = stock.code;
                    btn.disabled = true;
                }
                return;
            }

            const res = await authFetch(`${this.API_BASE_URL}/api/stock/trade-observe/add`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    code: stock.code,
                    market: stock.market,
                    name: stock.name || stock.code,
                    signal_date: signalDate,
                    source: 'stock_analysis',
                    snapshot: {
                        source: 'stock_ai',
                        code: stock.code,
                        name: stock.name || stock.code,
                        signal_date: signalDate,
                        trade_date: signalDate,
                    },
                }),
            });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) {
                const msg = data.detail || data.message || `加入失败(${res.status})`;
                throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
            }
            CommonUtils.showToast(`已加入交易观察：${stock.name || stock.code}`, 'success');
            if (btn) {
                btn.textContent = '已观察';
                btn.classList.add('is-added');
                btn.dataset.observeCode = stock.code;
                btn.disabled = true;
            }
        } catch (e) {
            CommonUtils.showToast(e.message || '加入交易观察失败', 'error');
            if (btn) {
                btn.textContent = '交易观察';
                btn.classList.remove('is-added');
                delete btn.dataset.observeCode;
            }
        } finally {
            this.observing = false;
            if (btn && !btn.classList.contains('is-added')) {
                this.updateTradeObserveBtn();
            }
        }
    },

    /** 价格行为专区：任一子块可见则展开外层 */
    syncPaSectionVisibility() {
        const wrap = document.getElementById('ssaPaSection');
        if (!wrap) return;
        const any = ['ssaSwingBlock', 'ssaPatternBlock', 'ssaLevelsBlock'].some((id) => {
            const el = document.getElementById(id);
            return el && !el.hidden;
        });
        wrap.hidden = !any;
    },

    hideResultBlocks() {
        ['ssaTradePlanBlock', 'ssaStrategyBlock', 'ssaRsBlock', 'ssaFundFlowBlock', 'ssaMarginBlock', 'ssaMainForceBlock', 'ssaPaSection', 'ssaLevelsBlock', 'ssaPatternBlock', 'ssaSwingBlock', 'ssaGannBlock'].forEach((id) => {
            const el = document.getElementById(id);
            if (el) el.hidden = true;
        });
        const planHost = document.getElementById('ssaTradePlanHost');
        const rsHost = document.getElementById('ssaRsHost');
        const fundFlowHost = document.getElementById('ssaFundFlowHost');
        const marginHost = document.getElementById('ssaMarginHost');
        const mainForceHost = document.getElementById('ssaMainForceHost');
        const levelsHost = document.getElementById('ssaLevelsHost');
        const patternHost = document.getElementById('ssaPatternHost');
        const swingHost = document.getElementById('ssaSwingHost');
        const gannHost = document.getElementById('ssaGannHost');
        if (planHost) planHost.innerHTML = '';
        if (rsHost) rsHost.innerHTML = '';
        this.disposeMainFlowChart();
        this.disposeMarginChart();
        if (fundFlowHost) fundFlowHost.innerHTML = '';
        if (marginHost) marginHost.innerHTML = '';
        if (mainForceHost) mainForceHost.innerHTML = '';
        if (levelsHost) levelsHost.innerHTML = '';
        if (patternHost) patternHost.innerHTML = '';
        if (swingHost) swingHost.innerHTML = '';
        if (gannHost) gannHost.innerHTML = '';
        const rsStatus = document.getElementById('ssaRsStatus');
        const fundFlowStatus = document.getElementById('ssaFundFlowStatus');
        const marginStatus = document.getElementById('ssaMarginStatus');
        const mainForceStatus = document.getElementById('ssaMainForceStatus');
        const levelsStatus = document.getElementById('ssaLevelsStatus');
        const patternStatus = document.getElementById('ssaPatternStatus');
        const swingStatus = document.getElementById('ssaSwingStatus');
        const gannStatus = document.getElementById('ssaGannStatus');
        const planStatus = document.getElementById('ssaTradePlanStatus');
        [rsStatus, fundFlowStatus, marginStatus, mainForceStatus, levelsStatus, patternStatus, swingStatus, gannStatus, planStatus].forEach((status) => {
            if (status) {
                status.textContent = '';
                status.hidden = false;
                status.className = 'ssa-block-status';
            }
        });
        this.clearExportState();
    },

    setBlockLoading(blockId, statusId, text) {
        const block = document.getElementById(blockId);
        const status = document.getElementById(statusId);
        if (block) block.hidden = false;
        if (status) {
            status.hidden = false;
            status.className = 'ssa-block-status is-loading';
            status.textContent = text || '加载中…';
        }
        if (['ssaSwingBlock', 'ssaPatternBlock', 'ssaLevelsBlock'].includes(blockId)) {
            this.syncPaSectionVisibility();
        }
    },

    setBlockError(statusId, message) {
        const status = document.getElementById(statusId);
        if (status) {
            status.hidden = false;
            status.className = 'ssa-block-status is-error';
            status.textContent = message || '加载失败';
        }
    },

    setBlockOk(statusId, message) {
        const status = document.getElementById(statusId);
        if (status) {
            status.className = 'ssa-block-status is-ok';
            status.textContent = message || '';
            if (!message) status.hidden = true;
            else status.hidden = false;
        }
    },

    renderCandidates(candidates, message) {
        const box = document.getElementById('ssaCandidates');
        const list = document.getElementById('ssaCandidateList');
        const title = box && box.querySelector('.ssa-candidates-title');
        if (!box || !list) return;
        if (title) title.textContent = message || '匹配到多只股票，请选择：';
        list.innerHTML = (candidates || []).map((item) => {
            const code = String(item.code || '').trim();
            const name = String(item.name || '').trim();
            const label = name ? `${code} ${name}` : code;
            return `<li><button type="button" class="ssa-candidate-btn" data-code="${this.escAttr(code)}">${this.esc(label)}</button></li>`;
        }).join('');
        list.querySelectorAll('.ssa-candidate-btn').forEach((btn) => {
            btn.addEventListener('click', () => {
                const code = btn.getAttribute('data-code') || '';
                const input = document.getElementById('ssaStockCode');
                if (input) input.value = code;
                this.hideCandidates();
                this.analyze();
            });
        });
        box.hidden = false;
        this.hideResultBlocks();
        const meta = document.getElementById('ssaMeta');
        const empty = document.getElementById('ssaEmpty');
        if (meta) meta.hidden = true;
        if (empty) empty.hidden = true;
    },

    _persistSessionKey(key) {
        if (!key || this.embeddedMode) return;
        if (!this.stockSessions) this.stockSessions = {};
        const session = this.stockSessions[key];
        if (!session) return;
        const prevActive = this.activeSessionKey;
        this.activeSessionKey = key;
        session.state = this._captureState();
        session.dom = this._captureDom();
        if (this.lastStock && this.lastStock.code) session.code = this.lastStock.code;
        if (this.lastStock && this.lastStock.name) session.name = this.lastStock.name;
        this.activeSessionKey = prevActive;
    },

    async _mapPool(items, concurrency, worker) {
        const list = Array.isArray(items) ? items : [];
        const limit = Math.max(1, concurrency || 1);
        let idx = 0;
        const runners = Array.from({ length: Math.min(limit, list.length) }, async () => {
            while (idx < list.length) {
                const cur = idx;
                idx += 1;
                await worker(list[cur], cur);
            }
        });
        await Promise.all(runners);
    },

    /**
     * 带超时的 authFetch；可传入外部 AbortSignal（整票分析共用，超时一并取消）。
     */
    async _authFetchTimeout(url, options, timeoutMs) {
        const ms = Math.max(5000, Number(timeoutMs) || this.BATCH_FETCH_TIMEOUT_MS || 90000);
        const baseOpts = options || {};
        if (typeof AbortController === 'undefined') {
            return authFetch(url, baseOpts);
        }
        const ctrl = new AbortController();
        const onAbort = () => {
            try { ctrl.abort(); } catch (e) { /* ignore */ }
        };
        if (baseOpts.signal) {
            if (baseOpts.signal.aborted) onAbort();
            else baseOpts.signal.addEventListener('abort', onAbort, { once: true });
        }
        const timer = setTimeout(onAbort, ms);
        try {
            return await authFetch(url, { ...baseOpts, signal: ctrl.signal });
        } catch (e) {
            if (e && (e.name === 'AbortError' || String(e.message || '').includes('abort'))) {
                throw new Error(`请求超时（>${Math.round(ms / 1000)}s），请检查后端是否在跑或刚热重载`);
            }
            throw e;
        } finally {
            clearTimeout(timer);
        }
    },

    _isAbortError(e) {
        if (!e) return false;
        if (e.name === 'AbortError') return true;
        const msg = String(e.message || e || '');
        return /abort|超时|timeout/i.test(msg);
    },

    /** 优先 window，避免个别环境下裸标识符解析不到全局 const */
    _analysisTool(name) {
        try {
            if (typeof window !== 'undefined' && window[name]) return window[name];
        } catch (e) { /* ignore */ }
        try {
            if (typeof globalThis !== 'undefined' && globalThis[name]) return globalThis[name];
        } catch (e2) { /* ignore */ }
        return null;
    },

    async _fetchAnalysisBundle(code, name, asof, opts) {
        const options = opts || {};
        const useRealtime = !!options.useRealtime;
        const timeoutMs = options.timeoutMs;
        const query = name ? (code + ' ' + name) : code;
        const q = new URLSearchParams({ code: query });
        if (asof && !useRealtime) q.set('date', asof);
        if (useRealtime) q.set('use_realtime', 'true');

        let bundleCtrl = null;
        let bundleTimer = null;
        if (timeoutMs && typeof AbortController !== 'undefined') {
            bundleCtrl = new AbortController();
            bundleTimer = setTimeout(() => {
                try { bundleCtrl.abort(); } catch (e) { /* ignore */ }
            }, Math.max(5000, Number(timeoutMs) || 90000));
        }
        const signal = bundleCtrl ? bundleCtrl.signal : options.signal;
        const fetchOpts = signal ? { signal } : {};

        try {
            const resp = await authFetch(
                this.API_BASE_URL + '/api/analysis/stock-analysis-bundle?' + q.toString(),
                fetchOpts
            );
            const payload = await resp.json().catch(() => ({}));
            const candidates = Array.isArray(payload.candidates) ? payload.candidates : [];
            if (candidates.length > 1 || (candidates.length > 0 && !payload.data)) {
                const err = new Error(payload.message || '股票代码不唯一，请使用精确代码');
                err.candidates = candidates;
                err.bundleMessage = payload.message || '';
                throw err;
            }
            if (!resp.ok || !payload.success) {
                const err = new Error(payload.message || payload.detail || ('分析失败 ' + resp.status));
                if (candidates.length) {
                    err.candidates = candidates;
                    err.bundleMessage = payload.message || '';
                }
                throw err;
            }
            return this._normalizeServerBundle(payload.data || {}, { useRealtime, asof, code, name });
        } catch (e) {
            if (timeoutMs && this._isAbortError(e)) {
                throw new Error(
                    '分析超时（>' + Math.round(Number(timeoutMs) / 1000) + 's），请检查后端是否过载或刚热重载'
                );
            }
            throw e;
        } finally {
            if (bundleTimer) clearTimeout(bundleTimer);
        }
    },

    _normalizeServerBundle(data, opts) {
        const options = opts || {};
        const useRealtime = !!options.useRealtime;
        const strategyData = data.strategy || null;
        const strategyError = data.strategy_error || null;
        const stock = data.stock || { code: options.code, name: options.name || '' };
        const tradeDate = data.trade_date
            || (strategyData && (strategyData.realtime_trade_date || strategyData.trade_date))
            || options.asof
            || '';
        const resolvedCode = (stock && stock.code) || options.code || '';

        const rsRaw = data.rs || {};
        const rs = {
            ok: !!rsRaw.ok,
            data: rsRaw.data || null,
            reason: rsRaw.reason || null,
            error: rsRaw.error || (rsRaw.ok ? null : '相对强度加载失败'),
        };

        const ffRaw = data.fund_flow || {};
        const fundFlow = {
            ok: !!ffRaw.ok,
            data: ffRaw.data || null,
            error: ffRaw.error || (ffRaw.ok ? null : '资金流向加载失败'),
        };

        const emRaw = data.em_fund_flow;
        const emFundFlow = emRaw && typeof emRaw === 'object'
            ? {
                ok: !!emRaw.ok,
                data: emRaw.data || null,
                error: emRaw.error || (emRaw.ok ? null : '暂无主力分档数据'),
                unsupported: !!emRaw.unsupported,
                empty: !!emRaw.empty,
            }
            : null;

        const mgRaw = data.margin;
        const margin = mgRaw && typeof mgRaw === 'object'
            ? {
                ok: !!mgRaw.ok,
                code: mgRaw.code || resolvedCode,
                series: Array.isArray(mgRaw.series) ? mgRaw.series : [],
                signal: mgRaw.signal || null,
                error: mgRaw.error || (mgRaw.ok ? null : '无两融数据'),
                unsupported: !!mgRaw.unsupported,
            }
            : null;

        const mfeRaw = data.main_force_entry || {};
        const mainForceEntry = {
            ok: !!mfeRaw.ok,
            data: mfeRaw.data || null,
            error: mfeRaw.error || (mfeRaw.ok ? null : '主力入场判定暂不可用'),
        };

        const aqRaw = data.auction || {};
        const auction = {
            ok: !!aqRaw.ok,
            data: aqRaw.data || null,
            error: aqRaw.error || (aqRaw.ok ? null : '集合竞价加载失败'),
            can_async_refresh: !!aqRaw.can_async_refresh,
            trade_date: aqRaw.trade_date || '',
        };

        const lvRaw = data.levels || {};
        const levelsFetched = lvRaw.payload || null;
        const levels = {
            ok: !!lvRaw.ok,
            data: lvRaw.data || (levelsFetched && levelsFetched.data) || null,
            error: lvRaw.error || (lvRaw.ok ? null : '阻力支撑计算失败'),
            fetched: levelsFetched,
        };

        const ptRaw = data.pattern || {};
        const patternFetched = ptRaw.payload || null;
        const patternCode = ptRaw.code || (patternFetched && patternFetched.code) || resolvedCode;
        const patternName = ptRaw.name
            || (patternFetched && patternFetched.name)
            || (stock && stock.name)
            || options.name
            || '';
        const patternItems = (ptRaw.items || (patternFetched && patternFetched.items) || []).map((h) => ({
            ...(h || {}),
            code: (h && (h.code || h.stock_code)) || patternCode,
            name: (h && (h.name || h.stock_name)) || patternName,
        }));
        const pattern = {
            ok: !!ptRaw.ok,
            items: patternItems,
            invalidated_count: ptRaw.invalidated_count
                || (patternFetched && patternFetched.invalidated_count)
                || 0,
            code: patternCode,
            name: patternName,
            asof: ptRaw.asof || (patternFetched && patternFetched.asof) || tradeDate || '',
            price_adjust: ptRaw.price_adjust
                || (patternFetched && patternFetched.price_adjust)
                || (useRealtime ? 'none' : 'qfq'),
            tactical: ptRaw.tactical || (patternFetched && patternFetched.tactical) || null,
            error: ptRaw.error || (ptRaw.ok ? null : '形态识别失败'),
            fetched: patternFetched,
        };

        const swRaw = data.swing || {};
        const swingFetched = swRaw.payload || swRaw.data || null;
        const swing = {
            ok: !!swRaw.ok,
            data: swRaw.data || swingFetched,
            code: swRaw.code || (swingFetched && swingFetched.code) || resolvedCode,
            name: swRaw.name || (swingFetched && swingFetched.name) || '',
            asof: swRaw.asof || (swingFetched && swingFetched.asof) || tradeDate || '',
            error: swRaw.error || (swRaw.ok ? null : '波段趋势分析失败'),
            fetched: swingFetched,
        };

        const gnRaw = data.gann || {};
        const gannFetched = gnRaw.payload || gnRaw.data || null;
        const gOk = gnRaw.ok != null
            ? !!gnRaw.ok
            : !!(gannFetched && gannFetched.gann_trend && gannFetched.gann_trend.ok);
        const gann = {
            ok: gOk,
            data: gnRaw.data || gannFetched,
            code: gnRaw.code || (gannFetched && gannFetched.code) || resolvedCode,
            name: gnRaw.name || (gannFetched && gannFetched.name) || '',
            asof: gnRaw.asof || (gannFetched && gannFetched.asof) || tradeDate || '',
            error: gnRaw.error || (gOk ? null : '江恩趋势分析失败'),
            fetched: gannFetched,
        };

        const tpRaw = data.trade_plan || {};
        const tradePlan = {
            ok: !!tpRaw.ok,
            plan: tpRaw.plan || null,
            code: tpRaw.code || resolvedCode,
            name: tpRaw.name || (stock && stock.name) || '',
            trade_date: tpRaw.trade_date || tradeDate || '',
            error: tpRaw.error || (tpRaw.ok ? null : '综合交易策略合成失败'),
        };

        return {
            strategyData,
            strategyError,
            stock,
            tradeDate,
            rs,
            fundFlow,
            emFundFlow,
            margin,
            mainForceEntry,
            auction,
            levels,
            pattern,
            swing,
            gann,
            tradePlan,
            useRealtime,
            realtime: data.realtime || (strategyData && strategyData.realtime) || null,
        };
    },

    _applyAnalysisBundle(bundle) {
        if (!bundle) return;
        this.hideCandidates();
        this.lastStrategyError = bundle.strategyError || null;
        this.lastStock = bundle.stock || null;
        this.lastTradeDate = bundle.tradeDate || null;
        this.lastUseRealtime = !!bundle.useRealtime;
        this.lastRealtime = bundle.realtime || (bundle.strategyData && bundle.strategyData.realtime) || null;
        this.lastRs = bundle.rs
            ? {
                ok: bundle.rs.ok,
                data: bundle.rs.data,
                reason: bundle.rs.reason || null,
                error: bundle.rs.error,
            }
            : null;
        this.lastFundFlow = bundle.fundFlow
            ? {
                ok: bundle.fundFlow.ok,
                data: bundle.fundFlow.data,
                error: bundle.fundFlow.error,
            }
            : null;
        this.lastMainForceEntry = bundle.mainForceEntry
            ? {
                ok: bundle.mainForceEntry.ok,
                data: bundle.mainForceEntry.data,
                error: bundle.mainForceEntry.error,
            }
            : null;
        this.lastAuction = bundle.auction
            ? {
                ok: bundle.auction.ok,
                data: bundle.auction.data,
                error: bundle.auction.error,
            }
            : null;
        this.lastLevels = bundle.levels
            ? {
                ok: bundle.levels.ok,
                data: bundle.levels.data,
                error: bundle.levels.error,
            }
            : null;
        this.lastPattern = bundle.pattern
            ? {
                ok: bundle.pattern.ok,
                items: bundle.pattern.items || [],
                invalidated_count: bundle.pattern.invalidated_count || 0,
                code: bundle.pattern.code,
                name: bundle.pattern.name || '',
                asof: bundle.pattern.asof || '',
                price_adjust: bundle.pattern.price_adjust || 'qfq',
                tactical: bundle.pattern.tactical || null,
                error: bundle.pattern.error,
            }
            : null;
        this.lastSwing = bundle.swing
            ? {
                ok: bundle.swing.ok,
                data: bundle.swing.data,
                code: bundle.swing.code,
                name: bundle.swing.name || '',
                asof: bundle.swing.asof || '',
                error: bundle.swing.error,
            }
            : null;
        this.lastGann = bundle.gann
            ? {
                ok: bundle.gann.ok,
                data: bundle.gann.data,
                code: bundle.gann.code,
                name: bundle.gann.name || '',
                asof: bundle.gann.asof || '',
                error: bundle.gann.error,
            }
            : null;
        this.lastTradePlan = bundle.tradePlan || null;

        if (bundle.strategyData) {
            this.renderStrategyResult(bundle.strategyData);
        } else if (bundle.strategyError) {
            const strategyBlock = document.getElementById('ssaStrategyBlock');
            const strategyHost = document.getElementById('ssaResults');
            this.lastStrategy = null;
            if (strategyBlock && strategyHost) {
                strategyBlock.hidden = false;
                strategyHost.innerHTML = `<div class="ssa-block-status is-error">${this.esc(bundle.strategyError)}</div>`;
            }
        }

        // 相对强度 RS
        const rsBlock = document.getElementById('ssaRsBlock');
        const rsHost = document.getElementById('ssaRsHost');
        if (rsBlock && rsHost) {
            if (bundle.rs && bundle.rs.ok && bundle.rs.data) {
                rsBlock.hidden = false;
                this.renderRsRating(rsHost, bundle.rs.data, bundle.rs.reason, null);
                this.setBlockOk('ssaRsStatus', '');
                const st = document.getElementById('ssaRsStatus');
                if (st) st.hidden = true;
            } else {
                rsBlock.hidden = false;
                rsHost.innerHTML = `<p class="ssa-rs-empty">${this.esc((bundle.rs && bundle.rs.error) || '相对强度暂不可用')}</p>`;
                this.setBlockError('ssaRsStatus', (bundle.rs && bundle.rs.error) || '相对强度暂不可用');
            }
        }

        // 资金流向（同花顺）+ 主力资金分档（日终 Tushare 为主，同批请求摘要/走势）
        const fundFlowBlock = document.getElementById('ssaFundFlowBlock');
        const fundFlowHost = document.getElementById('ssaFundFlowHost');
        if (fundFlowBlock && fundFlowHost) {
            fundFlowBlock.hidden = false;
            if (bundle.fundFlow && bundle.fundFlow.ok && bundle.fundFlow.data) {
                this.renderFundFlow(fundFlowHost, bundle.fundFlow.data);
                this.setBlockOk('ssaFundFlowStatus', '');
                const st = document.getElementById('ssaFundFlowStatus');
                if (st) st.hidden = true;
            } else {
                fundFlowHost.innerHTML = `<p class="ssa-fund-flow-empty">${this.esc((bundle.fundFlow && bundle.fundFlow.error) || '资金流向暂不可用')}</p>`;
                this._ensureMainFundFlowMount(fundFlowHost);
                this.setBlockError('ssaFundFlowStatus', (bundle.fundFlow && bundle.fundFlow.error) || '资金流向暂不可用');
            }
            const ffCode = (bundle.stock && bundle.stock.code) || this._currentAnalysisCode();
            if (bundle.emFundFlow) {
                const mount = this._ensureMainFundFlowMount(fundFlowHost);
                if (mount) {
                    const emData = bundle.emFundFlow.data;
                    const emSeries = emData && Array.isArray(emData.series) ? emData.series : [];
                    if (bundle.emFundFlow.ok && emData && emSeries.length) {
                        this.lastEmFundFlow = { ok: true, data: emData, error: null };
                        this.renderMainFundFlow(mount, emData);
                    } else {
                        const emMsg = bundle.emFundFlow.error || '暂无主力分档数据';
                        this.lastEmFundFlow = { ok: false, data: null, error: emMsg };
                        this.renderMainFundFlowEmpty(mount, emMsg);
                    }
                }
            } else {
                void this.loadMainFundFlow(ffCode);
            }
        }

        // 两融踩踏旁证（优先消费 bundle 合并数据，零二次 HTTP 请求）
        const marginBlock = document.getElementById('ssaMarginBlock');
        if (marginBlock) {
            marginBlock.hidden = false;
            const mCode = (bundle.stock && bundle.stock.code) || this._currentAnalysisCode();
            if (bundle.margin) {
                const ownerKey = this.activeSessionKey || this._sessionKey(mCode);
                const token = this._beginMarginLoad(ownerKey);
                this._commitMargin(ownerKey, token, {
                    ok: !!bundle.margin.ok,
                    code: bundle.margin.code || mCode,
                    series: bundle.margin.series || [],
                    signal: bundle.margin.signal || null,
                    error: bundle.margin.error || null,
                });
            } else {
                void this.loadMarginBlock(mCode);
            }
        }

        // 主力入场
        const mfeBlock = document.getElementById('ssaMainForceBlock');
        const mfeHost = document.getElementById('ssaMainForceHost');
        if (mfeBlock && mfeHost) {
            mfeBlock.hidden = false;
            if (bundle.mainForceEntry && bundle.mainForceEntry.ok && bundle.mainForceEntry.data) {
                this.renderMainForceEntry(mfeHost, bundle.mainForceEntry.data);
                this.setBlockOk('ssaMainForceStatus', '');
                const st = document.getElementById('ssaMainForceStatus');
                if (st) st.hidden = true;
            } else {
                this.renderMainForceEmpty(
                    mfeHost,
                    (bundle.mainForceEntry && bundle.mainForceEntry.error) || '暂无主力分档数据'
                );
                const st = document.getElementById('ssaMainForceStatus');
                if (st) st.hidden = true;
            }
        }

        // 集合竞价
        const auctionBlock = document.getElementById('ssaAuctionBlock');
        const auctionHost = document.getElementById('ssaAuctionHost');
        if (auctionBlock && auctionHost) {
            auctionBlock.hidden = false;
            const aqCode = (bundle.stock && bundle.stock.code) || this._currentAnalysisCode();
            const isCnA = /^\d{6}$/.test(String(aqCode || '').trim());
            if (bundle.auction && bundle.auction.ok && bundle.auction.data) {
                this.renderAuction(auctionHost, bundle.auction.data);
                this.setBlockOk('ssaAuctionStatus', '');
                const st = document.getElementById('ssaAuctionStatus');
                if (st) st.hidden = true;
            } else {
                const aqDate = (bundle.auction && bundle.auction.trade_date) || '';
                const refreshHtml = isCnA
                    ? ` <button type="button" class="btn btn-secondary btn-sm" id="ssaAuctionRefreshBtn" data-code="${this.escAttr(aqCode)}" data-date="${this.escAttr(aqDate)}">刷新竞价</button>`
                    : '';
                auctionHost.innerHTML = `<p class="ssa-auction-empty">${this.esc((bundle.auction && bundle.auction.error) || '集合竞价暂不可用')}${refreshHtml}</p>`;
                this.setBlockError('ssaAuctionStatus', (bundle.auction && bundle.auction.error) || '集合竞价暂不可用');
                // 交易日盘中单股模式自动异步补拉（批量模式禁止自动外呼，避免 429）
                if (!this._batchAnalyzing && isCnA && bundle.auction && bundle.auction.can_async_refresh) {
                    void this.refreshAuctionLive(aqCode, aqDate, { silent: true });
                }
            }
        }

        // 阻力支撑
        const levelsBlock = document.getElementById('ssaLevelsBlock');
        const levelsHost = document.getElementById('ssaLevelsHost');
        if (levelsBlock && levelsHost) {
            levelsBlock.hidden = false;
            if (bundle.levels && bundle.levels.fetched && this._analysisTool('KdeLevelsTool')) {
                const Levels = this._analysisTool('KdeLevelsTool');
                const fetched = bundle.levels.fetched;
                Levels.renderEmbedded(levelsHost, fetched.data || {}, fetched.ok, fetched.message, {
                    code: this._levelsStockCode()
                        || (fetched.data && (fetched.data.stock_code || fetched.data.code))
                        || (bundle.stock && bundle.stock.code)
                        || '',
                    adjust: 'qfq',
                    factor_source: 'auto',
                    max_levels: 8,
                    onUpdated: (result) => {
                        this.lastLevels = {
                            ok: !!result.ok,
                            data: result.data || {},
                            error: result.ok ? null : (result.message || '阻力支撑计算失败'),
                        };
                        this.updateExportBtn();
                        this._persistActiveSession();
                    },
                });
                this.setBlockOk('ssaLevelsStatus', '');
                const st = document.getElementById('ssaLevelsStatus');
                if (st) st.hidden = true;
            } else {
                levelsHost.innerHTML = '';
                this.setBlockError('ssaLevelsStatus', (bundle.levels && bundle.levels.error) || '阻力支撑计算失败');
            }
        }

        // 形态
        const patternBlock = document.getElementById('ssaPatternBlock');
        const patternHost = document.getElementById('ssaPatternHost');
        if (patternBlock && patternHost) {
            patternBlock.hidden = false;
            if (bundle.pattern && bundle.pattern.fetched && this._analysisTool('PatternTool')) {
                const PT = this._analysisTool('PatternTool');
                const fetched = bundle.pattern.fetched;
                const invN = fetched.invalidated_count || 0;
                const meta = `个股 ${this.esc(fetched.code)} ${this.esc(fetched.name || '')} · 基准日 ${this.esc(fetched.asof || '--')} · ${this.esc(PT.adjustLabel(fetched.price_adjust))} · ${this.esc(PT.formatHitMeta((fetched.items || []).length, invN))}`;
                const levelsData = (this.lastLevels && this.lastLevels.data) || {};
                const classic = levelsData.classic_levels || levelsData.classic || {};
                const confluence = classic.confluence_zones || levelsData.confluence_zones || null;
                PT.renderEmbedded(patternHost, bundle.pattern.items || fetched.items || [], meta, fetched.price_adjust, {
                    code: bundle.pattern.code || fetched.code || '',
                    name: bundle.pattern.name || fetched.name || '',
                    asof: fetched.asof || '',
                    confluenceZones: confluence,
                    classicLevels: classic,
                    invalidatedCount: invN,
                    tactical: fetched.tactical || null,
                    kdeLevels: {
                        nearest_resistance: levelsData.nearest_resistance,
                        nearest_support: levelsData.nearest_support,
                        resistance_levels: levelsData.resistance_levels,
                        support_levels: levelsData.support_levels,
                    },
                });
                this.setBlockOk('ssaPatternStatus', '');
                const st = document.getElementById('ssaPatternStatus');
                if (st) st.hidden = true;
            } else {
                patternHost.innerHTML = '';
                this.setBlockError('ssaPatternStatus', (bundle.pattern && bundle.pattern.error) || '形态识别失败');
            }
        }

        // 波段
        const swingBlock = document.getElementById('ssaSwingBlock');
        const swingHost = document.getElementById('ssaSwingHost');
        if (swingBlock && swingHost) {
            swingBlock.hidden = false;
            const MST = this._analysisTool('MarketStructureTool');
            if (bundle.swing && bundle.swing.fetched && MST && typeof MST.renderEmbedded === 'function') {
                const lvData = (this.lastLevels && this.lastLevels.data) || {};
                MST.renderEmbedded(swingHost, bundle.swing.fetched, {
                    keyLevels: {
                        nearest_support: lvData.nearest_support,
                        nearest_resistance: lvData.nearest_resistance,
                    },
                    market_type: this._inferObserveMarket((bundle.swing.fetched && bundle.swing.fetched.code) || (this.lastStock && this.lastStock.code)),
                });
                this.setBlockOk('ssaSwingStatus', '');
                const st = document.getElementById('ssaSwingStatus');
                if (st) st.hidden = true;
            } else {
                swingHost.innerHTML = '';
                this.setBlockError(
                    'ssaSwingStatus',
                    (bundle.swing && bundle.swing.error)
                        || (!MST ? '波段趋势模块未加载' : '波段趋势分析失败')
                );
            }
        }
        this.syncPaSectionVisibility();

        // 江恩
        const gannBlock = document.getElementById('ssaGannBlock');
        const gannHost = document.getElementById('ssaGannHost');
        if (gannBlock && gannHost) {
            gannBlock.hidden = false;
            const GT = this._analysisTool('GannTrendTool');
            if (bundle.gann && bundle.gann.fetched && GT && typeof GT.renderEmbedded === 'function') {
                GT.renderEmbedded(gannHost, bundle.gann.fetched);
                this.setBlockOk('ssaGannStatus', '');
                const st = document.getElementById('ssaGannStatus');
                if (st) st.hidden = true;
            } else {
                gannHost.innerHTML = '';
                this.setBlockError(
                    'ssaGannStatus',
                    (bundle.gann && bundle.gann.error)
                        || (!GT ? '江恩趋势模块未加载' : '江恩趋势分析失败')
                );
            }
        }

        // 综合策略
        const planBlock = document.getElementById('ssaTradePlanBlock');
        const planHost = document.getElementById('ssaTradePlanHost');
        if (planBlock && planHost) {
            planBlock.hidden = false;
            if (bundle.tradePlan && bundle.tradePlan.ok) {
                if (typeof StockTradePlan !== 'undefined' && typeof StockTradePlan.render === 'function') {
                    StockTradePlan.render(planHost, bundle.tradePlan);
                } else {
                    const summary = (bundle.tradePlan.plan && bundle.tradePlan.plan.short_term
                        && bundle.tradePlan.plan.short_term.summary) || '综合策略已生成';
                    planHost.innerHTML = `<p class="ssa-muted">${this.esc(summary)}</p>`;
                }
                this.setBlockOk('ssaTradePlanStatus', '');
                const st = document.getElementById('ssaTradePlanStatus');
                if (st) st.hidden = true;
            } else {
                planHost.innerHTML = '';
                this.setBlockError(
                    'ssaTradePlanStatus',
                    (bundle.tradePlan && bundle.tradePlan.error) || '综合交易策略合成失败'
                );
            }
        }

        const empty = document.getElementById('ssaEmpty');
        if (empty) empty.hidden = true;
        this.updateExportBtn();
        this.updateTradeObserveBtn();
        this.updateGannTradeObserveBtn();
    },

    async analyzeWatchlistBatch(stocks, options) {
        const opts = options || {};
        let list = (stocks || []).slice();
        if (!list.length) {
            CommonUtils.showToast('请勾选至少一只股票', 'warning');
            return;
        }

        const allowAllEl = document.getElementById('ssaAnalyzeAllSelected');
        const allowAll = !allowAllEl || !!allowAllEl.checked;
        const softLimit = this.WATCHLIST_BATCH_SOFT_LIMIT || 0;

        if (!allowAll && softLimit > 0 && list.length > softLimit) {
            CommonUtils.showToast(
                `未勾选「一次分析全部勾选」，本次仅分析前 ${softLimit} 只（已选 ${list.length} 只）`,
                'warning'
            );
            list = list.slice(0, softLimit);
        } else if (allowAll && list.length >= 40 && !opts.skipLargeConfirm) {
            const ok = window.confirm(
                `将一次分析全部 ${list.length} 只自选股，耗时可能较长，是否继续？`
            );
            if (!ok) return;
        }

        this.running = true;
        this._batchAnalyzing = true;
        this.hideCandidates();
        const btn = document.getElementById('ssaAnalyzeBtn');
        const rtBtn = document.getElementById('ssaRealtimeAnalyzeBtn');
        const empty = document.getElementById('ssaEmpty');
        const useRealtime = !!(options && options.useRealtime);
        if (btn) {
            btn.disabled = true;
            btn.textContent = '分析中…';
        }
        if (rtBtn) {
            rtBtn.disabled = true;
            rtBtn.textContent = '实时分析中…';
        }

        // 仅保留本次勾选的会话，避免旧 Tab 干扰
        const nextSessions = {};
        list.forEach(({ code, name }) => {
            const key = this._sessionKey(code);
            nextSessions[key] = {
                key,
                code,
                name: name || '',
                status: 'loading',
                state: null,
                dom: null,
                bundle: null,
                errorMessage: '',
            };
        });
        this.stockSessions = nextSessions;
        this.activeSessionKey = null;
        this._renderStockTabs();
        this.hideResultBlocks();
        if (empty) {
            empty.hidden = false;
            empty.textContent = useRealtime
                ? `准备实时分析 0/${list.length}（逐只进行，避免后端过载）…`
                : `准备分析 0/${list.length}（逐只进行，避免后端过载）…`;
        }

        const dateEl = document.getElementById('ssaTradeDate');
        const asof = (!useRealtime && dateEl && dateEl.value) ? dateEl.value : '';
        let doneCount = 0;
        let okCount = 0;
        let lastTabRenderAt = 0;
        const concurrency = Math.min(this.BATCH_CONCURRENCY || 1, list.length);
        const detailConcurrency = Math.max(1, this.BATCH_DETAIL_CONCURRENCY || 2);
        const timeoutSec = Math.round((this.BATCH_FETCH_TIMEOUT_MS || 90000) / 1000);

        this._batchRunToken = (this._batchRunToken || 0) + 1;
        const batchToken = this._batchRunToken;
        let firstShown = false;

        const updateProgress = (current) => {
            if (this._batchRunToken !== batchToken) return;
            const label = current
                ? `正在分析 ${current.code}${current.name ? ' ' + current.name : ''}（${doneCount}/${list.length}，超时 ${timeoutSec}s）…`
                : `正在分析 ${doneCount}/${list.length}…`;
            if (empty && !firstShown) {
                empty.hidden = false;
                empty.textContent = useRealtime
                    ? label.replace('正在分析', '正在实时分析')
                    : label;
            }
            if (btn) btn.textContent = `分析中 ${doneCount}/${list.length}`;
        };

        await this._mapPool(list, concurrency, async ({ code, name }) => {
            if (this._batchRunToken !== batchToken) return;
            const key = this._sessionKey(code);
            const session = this.stockSessions[key];
            updateProgress({ code, name });
            try {
                const bundle = await this._fetchAnalysisBundle(code, name, asof, {
                    useRealtime,
                    timeoutMs: this.BATCH_FETCH_TIMEOUT_MS,
                    detailConcurrency,
                });
                if (this._batchRunToken !== batchToken) return;
                if (session) {
                    session.bundle = bundle;
                    session.status = 'fetched';
                    session.code = (bundle.stock && bundle.stock.code) || code;
                    session.name = (bundle.stock && bundle.stock.name) || name || '';
                    session.errorMessage = '';
                }
                okCount += 1;
                // P2 渐进首屏：第一个成功返回的股票立刻渲染展示；后续结果绝不覆盖用户当前 Tab
                if (!firstShown && session && session.bundle) {
                    firstShown = true;
                    this.activeSessionKey = key;
                    this.hideResultBlocks();
                    this._applyAnalysisBundle(session.bundle);
                    this._persistSessionKey(key);
                    session.status = 'ready';
                    session.bundle = null;
                    if (empty) empty.hidden = true;
                    this._renderStockTabs();
                }
            } catch (e) {
                if (this._batchRunToken !== batchToken) return;
                if (session) {
                    session.status = 'error';
                    session.bundle = null;
                    session.errorMessage = e.message || '分析失败';
                }
            } finally {
                if (this._batchRunToken !== batchToken) return;
                doneCount += 1;
                updateProgress(null);
                const now = Date.now();
                if (doneCount === list.length || now - lastTabRenderAt > 400) {
                    lastTabRenderAt = now;
                    this._renderStockTabs();
                }
            }
        });

        if (this._batchRunToken !== batchToken) return;

        // 其余 fetched 会话保持后台就绪，切 Tab 时按需懒渲染，不再暴力重绘覆盖当前视图
        const keys = list.map(({ code }) => this._sessionKey(code)).filter(Boolean);
        this._batchAnalyzing = false;
        this.running = false;
        if (btn) {
            btn.disabled = false;
            btn.textContent = '分析';
        }
        if (rtBtn) {
            rtBtn.disabled = false;
            rtBtn.textContent = '实时分析';
        }

        if (!firstShown) {
            const firstOk = keys.find((k) => {
                const s = this.stockSessions[k];
                return s && (s.status === 'ready' || (s.status === 'fetched' && s.bundle));
            });
            if (firstOk) {
                this._switchStockTab(firstOk, { persistPrevious: false });
                if (empty) empty.hidden = true;
            } else if (empty) {
                empty.hidden = false;
                empty.textContent = '批量分析未成功，请重试';
            }
        } else {
            this._renderStockTabs();
        }

        CommonUtils.showToast(
            useRealtime
                ? `批量实时分析完成：${okCount}/${list.length}`
                : `批量分析完成：${okCount}/${list.length}`,
            okCount === list.length ? 'success' : 'warning'
        );
        this.updateExportBtn();
    },

    async _runAnalyzeCore(resolved, opts) {
        const options = opts || {};
        const useRealtime = !!options.useRealtime;
        let { query, firstToken } = resolved;
        const codeInput = document.getElementById('ssaStockCode');
        const empty = document.getElementById('ssaEmpty');
        const meta = document.getElementById('ssaMeta');
        const dateEl = document.getElementById('ssaTradeDate');
        const asof = (!useRealtime && dateEl && dateEl.value) ? dateEl.value : '';

        try {
            const bundle = await this._fetchAnalysisBundle(query, '', asof, { useRealtime });
            const stock = bundle.stock || {};
            if (stock.code && codeInput) {
                codeInput.value = stock.name ? (stock.code + ' ' + stock.name) : stock.code;
            }
            this._applyAnalysisBundle(bundle);

            if (!options.quietToast) {
                const data = bundle.strategyData || {};
                const rt = data.realtime || bundle.realtime;
                const px = rt && rt.current_price != null ? Number(rt.current_price).toFixed(2) : '';
                if (bundle.strategyError) {
                    CommonUtils.showToast(
                        '策略分析失败，已尝试计算阻力支撑、形态、波段与江恩',
                        'warning'
                    );
                } else if (useRealtime && px) {
                    CommonUtils.showToast(
                        data.any_hit
                            ? ('实时分析完成 · 现价 ' + px + ' · 命中 ' + (data.hit_count || 0) + ' 个策略')
                            : ('实时分析完成 · 现价 ' + px + ' · 四策略均未命中'),
                        data.any_hit ? 'success' : 'info'
                    );
                } else {
                    CommonUtils.showToast(
                        data.any_hit ? ('命中 ' + (data.hit_count || 0) + ' 个策略') : '四策略均未命中',
                        data.any_hit ? 'success' : 'info'
                    );
                }
            }
        } catch (e) {
            console.error(e);
            if (e && Array.isArray(e.candidates) && e.candidates.length) {
                this.renderCandidates(e.candidates, e.bundleMessage || e.message);
                CommonUtils.showToast(e.message || '请从候选中选择股票', 'warning');
                throw e;
            }
            const asofFallback = dateEl && dateEl.value ? dateEl.value : '';
            const looksLikeCode = /^\d{4,6}$/.test(
                (/^(sh|sz|bj|hk)/i.test(firstToken) ? firstToken.slice(2) : firstToken)
            ) || /^(sh|sz|bj|hk)\d{4,6}$/i.test(firstToken);
            // 后端 bundle 已含策略失败时的明细；整请求失败且像代码时再兜底一次
            if (looksLikeCode && !options._bundleFallbackTried) {
                try {
                    const fallbackBundle = await this._fetchAnalysisBundle(firstToken, '', asofFallback, {
                        useRealtime: false,
                    });
                    if (codeInput) {
                        const st = fallbackBundle.stock || { code: firstToken };
                        codeInput.value = st.name ? (st.code + ' ' + st.name) : (st.code || firstToken);
                    }
                    this._applyAnalysisBundle(fallbackBundle);
                    if (!options.quietToast) {
                        CommonUtils.showToast(
                            '分析部分失败，已展示可用的阻力支撑、形态、波段与江恩',
                            'warning'
                        );
                    }
                    return;
                } catch (e2) {
                    /* fall through */
                }
            }
            if (empty) {
                empty.hidden = false;
                empty.textContent = e.message || '分析失败';
            }
            if (!options.quietToast) {
                CommonUtils.showToast(e.message || '分析失败', 'error');
            }
            throw e;
        } finally {
            if (meta && this.lastStrategy) meta.hidden = false;
        }
    },
    async analyze(opts) {
        const options = opts || {};
        const useRealtime = !!options.useRealtime;
        if (this.running) return;
        if (!CommonUtils.checkLoginAndHandleExpiry()) return;

        if (!this.embeddedMode) {
            const selected = this.getSelectedBatchStocks();
            if (selected.length > 0) {
                return this.analyzeWatchlistBatch(selected, { useRealtime });
            }
        }

        const resolved = this._resolveAnalyzeQuery();
        if (!resolved) {
            if (this.embeddedMode) return;
            CommonUtils.showToast('请输入股票代码或名称，或勾选自选股 / 行业龙头 / 概念龙头', 'warning');
            const codeInput = document.getElementById('ssaStockCode');
            if (codeInput && codeInput.focus) codeInput.focus();
            return;
        }
        let { query, firstToken } = resolved;
        const codeInput = document.getElementById('ssaStockCode');
        const btn = document.getElementById('ssaAnalyzeBtn');
        const rtBtn = document.getElementById('ssaRealtimeAnalyzeBtn');
        const empty = document.getElementById('ssaEmpty');

        if (!this.embeddedMode) {
            const key = this._sessionKey(firstToken);
            this._ensureStockTab(key, firstToken, '');
            this._switchStockTab(key, { persistPrevious: true });
            const session = this.stockSessions[key];
            if (session) session.status = 'loading';
            this._renderStockTabs();
        }

        this.running = true;
        this.hideCandidates();
        this.hideResultBlocks();
        if (btn) {
            btn.disabled = true;
            btn.textContent = this.embeddedMode ? '刷新中…' : '分析中…';
        }
        if (rtBtn) {
            rtBtn.disabled = true;
            rtBtn.textContent = '实时分析中…';
        }
        if (empty) {
            empty.hidden = false;
            empty.textContent = useRealtime
                ? '正在拉取实时价并评估策略、阻力支撑与形态，请稍候…'
                : '正在评估策略、阻力支撑与形态，请稍候…';
        }
        const meta = document.getElementById('ssaMeta');
        if (meta) meta.hidden = true;

        try {
            await this._runAnalyzeCore(resolved, { useRealtime });
            if (!this.embeddedMode && this.activeSessionKey) {
                this._persistActiveSession();
                const session = this.stockSessions[this.activeSessionKey];
                if (session) {
                    session.status = 'ready';
                    session.errorMessage = '';
                }
                this._renderStockTabs();
            }
        } catch (e) {
            if (!this.embeddedMode && this.activeSessionKey) {
                const session = this.stockSessions[this.activeSessionKey];
                if (session) {
                    session.status = 'error';
                    session.errorMessage = e.message || '分析失败';
                }
                this._persistActiveSession();
                this._renderStockTabs();
            }
        } finally {
            this.running = false;
            if (btn) {
                btn.disabled = false;
                btn.textContent = this.embeddedMode ? '刷新' : '分析';
            }
            if (rtBtn) {
                rtBtn.disabled = false;
                rtBtn.textContent = '实时分析';
            }
            this.updateExportBtn();
            window.setTimeout(() => this.syncScrollFab(), 80);
        }
    },

    async loadRsRatingSection(code, asof) {
        const block = document.getElementById('ssaRsBlock');
        const host = document.getElementById('ssaRsHost');
        if (!block || !host) return;
        this.setBlockLoading('ssaRsBlock', 'ssaRsStatus', '正在加载相对强度…');
        try {
            const q = new URLSearchParams({ code: code || '' });
            if (asof) q.set('date', asof);
            const resp = await authFetch(
                `${this.API_BASE_URL}/api/analysis/rs-rating?${q}`
            );
            const payload = await resp.json().catch(() => ({}));
            if (payload.candidates && payload.candidates.length > 1) {
                throw new Error(payload.message || '股票代码不唯一，请使用精确代码');
            }
            if (!resp.ok || !payload.success) {
                throw new Error(payload.message || `相对强度加载失败 ${resp.status}`);
            }
            const data = payload.data || {};
            if (!data.code && code) data.code = code;
            this.renderRsRating(host, data, payload.reason, payload.message);
            this._syncRsTraceLink(data.code || code, data.name || '');
            this.lastRs = { ok: true, data, reason: payload.reason || null, error: null };
            this.setBlockOk('ssaRsStatus', '');
            const st = document.getElementById('ssaRsStatus');
            if (st) st.hidden = true;
        } catch (e) {
            console.warn('个股分析·相对强度失败', e);
            host.innerHTML = `<p class="ssa-rs-empty">${this.esc(e.message || '相对强度暂不可用')}</p>`;
            this._syncRsTraceLink(code, '');
            this.lastRs = { ok: false, data: null, error: e.message || '相对强度加载失败' };
            this.setBlockError('ssaRsStatus', e.message || '相对强度暂不可用（需日终预计算）');
        }
        this.updateExportBtn();
    },

    async loadFundFlowSection(code) {
        const block = document.getElementById('ssaFundFlowBlock');
        const host = document.getElementById('ssaFundFlowHost');
        if (!block || !host) return;
        this.setBlockLoading('ssaFundFlowBlock', 'ssaFundFlowStatus', '正在加载资金流向…');
        try {
            const q = new URLSearchParams({ code: code || '', days: '20' });
            const resp = await authFetch(
                `${this.API_BASE_URL}/api/stock_fund_flow/daily?${q}`
            );
            const payload = await resp.json().catch(() => ({}));
            if (!resp.ok || !payload.success) {
                throw new Error(payload.message || `资金流向加载失败 ${resp.status}`);
            }
            const data = payload.data || {};
            this.renderFundFlow(host, data);
            this.lastFundFlow = { ok: true, data, error: null };
            this.setBlockOk('ssaFundFlowStatus', '');
            const st = document.getElementById('ssaFundFlowStatus');
            if (st) st.hidden = true;
        } catch (e) {
            console.warn('个股分析·资金流向失败', e);
            host.innerHTML = `<p class="ssa-fund-flow-empty">${this.esc(e.message || '资金流向暂不可用')}</p>`;
            this._ensureMainFundFlowMount(host);
            this.lastFundFlow = { ok: false, data: null, error: e.message || '资金流向加载失败' };
            this.setBlockError('ssaFundFlowStatus', e.message || '资金流向暂无数据（需日终采集入库）');
        }
        await this.loadMainFundFlow(code);
        await this.loadMarginBlock(code);
        this.updateExportBtn();
    },

    disposeMarginChart() {
        if (this.marginChart) {
            try { this.marginChart.dispose(); } catch (e) { /* ignore */ }
            this.marginChart = null;
        }
    },

    _beginMarginLoad(ownerKey) {
        if (!this._marginToken) this._marginToken = {};
        if (!this._marginPending) this._marginPending = {};
        const token = (this._marginToken[ownerKey] || 0) + 1;
        this._marginToken[ownerKey] = token;
        this._marginPending[ownerKey] = true;
        return token;
    },

    _marginLoadCurrent(ownerKey, token) {
        return !!(this._marginToken && this._marginToken[ownerKey] === token);
    },

    /** 两融请求回来时写回对应股票，避免切 Tab 后画到当前页上。 */
    _commitMargin(ownerKey, token, pack) {
        if (!this._marginLoadCurrent(ownerKey, token)) return;
        if (this._marginPending) delete this._marginPending[ownerKey];
        const session = ownerKey && this.stockSessions && this.stockSessions[ownerKey];
        if (session) {
            if (!session.state) session.state = {};
            session.state.lastMargin = pack;
        }
        if (ownerKey && this.activeSessionKey && this.activeSessionKey !== ownerKey) return;
        this.lastMargin = pack;
        this._paintMarginPack(pack);
        this.updateExportBtn();
    },

    _paintMarginPack(pack) {
        const host = document.getElementById('ssaMarginHost');
        const block = document.getElementById('ssaMarginBlock');
        if (!host || !block) return;
        block.hidden = false;
        if (pack && pack.error && !pack.ok) {
            this.disposeMarginChart();
            host.innerHTML = `<p class="ssa-fund-flow-empty">${this.esc(pack.error)}</p>`;
            this.setBlockError('ssaMarginStatus', pack.error);
            return;
        }
        this.renderMarginBlock(host, (pack && pack.series) || [], (pack && pack.signal) || null);
        this.setBlockOk('ssaMarginStatus', '');
        const st = document.getElementById('ssaMarginStatus');
        if (st) st.hidden = true;
    },

    _rehydrateMarginBlock() {
        const host = document.getElementById('ssaMarginHost');
        const block = document.getElementById('ssaMarginBlock');
        if (!host || !block) return;
        const session = this.activeSessionKey && this.stockSessions
            ? this.stockSessions[this.activeSessionKey]
            : null;
        const code = (session && session.code) || (this.lastStock && this.lastStock.code) || '';
        const want = this._sessionKey(code);
        const pendingKey = want && this._marginToken ? want : '';
        if (want && this._marginPending && this._marginPending[want]) {
            this.disposeMarginChart();
            block.hidden = false;
            host.innerHTML = '<p class="ssa-fund-flow-hint">两融加载中…</p>';
            return;
        }
        const pack = this.lastMargin;
        const packCode = pack && this._sessionKey(pack.code);
        if (pack && packCode && want && packCode === want) {
            this._paintMarginPack(pack);
            return;
        }
        if (want) {
            void this.loadMarginBlock(code);
            return;
        }
        this.disposeMarginChart();
        host.innerHTML = '';
        block.hidden = true;
    },

    async loadMarginBlock(code) {
        const block = document.getElementById('ssaMarginBlock');
        const host = document.getElementById('ssaMarginHost');
        const codeNorm = String(code || '').trim();
        if (!block || !host || !codeNorm) return;
        const ownerKey = this.activeSessionKey || this._sessionKey(codeNorm);
        const token = this._beginMarginLoad(ownerKey);
        const showHere = !this.activeSessionKey || this.activeSessionKey === ownerKey;
        if (showHere) {
            block.hidden = false;
            this.disposeMarginChart();
            host.innerHTML = '<p class="ssa-fund-flow-hint">两融加载中…</p>';
        }
        if (typeof MarginUI === 'undefined') {
            this._commitMargin(ownerKey, token, {
                ok: false,
                code: codeNorm,
                series: [],
                signal: null,
                error: '两融组件未加载',
            });
            return;
        }
        try {
            const [seriesRes, signalRes] = await Promise.all([
                MarginUI.loadSeries(this.API_BASE_URL, codeNorm, 60),
                MarginUI.loadSignal(this.API_BASE_URL, codeNorm),
            ]);
            const seriesPayload = seriesRes.payload || {};
            const signalPayload = signalRes.payload || {};
            const rows = seriesPayload.success ? seriesPayload.data || [] : [];
            const signal = signalPayload.success ? signalPayload.data : null;
            this._commitMargin(ownerKey, token, {
                ok: !!(rows.length || (signal && signal.available)),
                code: codeNorm,
                series: rows,
                signal,
                error: rows.length || (signal && signal.available) ? null : (seriesPayload.message || '无两融数据'),
            });
        } catch (e) {
            console.warn('个股分析·两融失败', e);
            this._commitMargin(ownerKey, token, {
                ok: false,
                code: codeNorm,
                series: [],
                signal: null,
                error: e.message || '两融加载失败',
            });
        }
    },

    renderMarginBlock(host, series, signal) {
        if (!host) return;
        this.disposeMarginChart();
        const M = window.MarginUI;
        const cards = M ? M.signalCardsHtml(signal) : '';
        host.innerHTML = `
          <div class="ssa-margin-card">
            ${cards}
            <div class="ssa-margin-chart" id="ssaMarginChart"></div>
          </div>`;
        const chartDom = document.getElementById('ssaMarginChart');
        if (!chartDom || typeof echarts === 'undefined' || !M) return;
        if (!Array.isArray(series) || !series.length) {
            chartDom.innerHTML = '<p class="ssa-fund-flow-empty">暂无两融序列</p>';
            return;
        }
        this.marginChart = echarts.init(chartDom);
        this.marginChart.setOption(M.chartOption(series));
        setTimeout(() => {
            if (this.marginChart) {
                try { this.marginChart.resize(); } catch (e) { /* ignore */ }
            }
        }, 50);
    },

    disposeMainFlowChart() {
        if (this.mainFlowChart) {
            try { this.mainFlowChart.dispose(); } catch (e) { /* ignore */ }
            this.mainFlowChart = null;
        }
    },

    _ensureMainFundFlowMount(host) {
        if (!host) return null;
        let mount = host.querySelector('#ssaMainFlowMount');
        if (!mount) {
            mount = document.createElement('div');
            mount.id = 'ssaMainFlowMount';
            mount.className = 'ssa-main-flow';
            host.appendChild(mount);
        }
        return mount;
    },

    _fmtFundYi(v) {
        if (v == null || Number.isNaN(Number(v))) return '--';
        const yi = Number(v) / 1e8;
        const sign = yi > 0 ? '+' : '';
        return `${sign}${yi.toFixed(2)}亿`;
    },

    _clsFundYi(v) {
        if (v == null || Number.isNaN(Number(v))) return '';
        return Number(v) >= 0 ? 'is-up' : 'is-down';
    },

    async loadMainFundFlow(code) {
        const host = document.getElementById('ssaFundFlowHost');
        if (!host || !code) return;
        const mount = this._ensureMainFundFlowMount(host);
        if (!mount) return;
        mount.innerHTML = '<p class="ssa-fund-flow-hint">主力资金加载中…</p>';
        this.disposeMainFlowChart();
        try {
            const q = new URLSearchParams({ code: String(code).trim(), days: '10' });
            const resp = await authFetch(
                `${this.API_BASE_URL}/api/stock_fund_flow/em/daily?${q}`
            );
            const payload = await resp.json().catch(() => ({}));
            if (!resp.ok || !payload.success || !payload.data) {
                const msg = payload.message || '暂无主力分档数据';
                this.lastEmFundFlow = { ok: false, data: null, error: msg };
                this.renderMainFundFlowEmpty(mount, msg);
                return;
            }
            const data = payload.data || {};
            const series = Array.isArray(data.series) ? data.series : [];
            if (!series.length) {
                this.lastEmFundFlow = { ok: false, data: null, error: '暂无主力分档数据' };
                this.renderMainFundFlowEmpty(mount, '暂无主力分档数据');
                return;
            }
            this.lastEmFundFlow = { ok: true, data, error: null };
            this.renderMainFundFlow(mount, data);
        } catch (e) {
            console.warn('个股分析·主力资金流向失败', e);
            const msg = (e && e.message) || '主力资金加载失败';
            this.lastEmFundFlow = { ok: false, data: null, error: msg };
            this.renderMainFundFlowEmpty(mount, msg);
        }
    },

    renderMainFundFlowEmpty(mount, message) {
        if (!mount) return;
        this.disposeMainFlowChart();
        const msg = message || '暂无主力分档数据';
        mount.innerHTML = `
            <div class="ssa-main-flow-card">
              <div class="ssa-main-flow-head">
                <h5 class="ssa-main-flow-title">主力资金流向</h5>
                <button type="button" class="btn btn-secondary btn-sm" id="ssaMainFlowCollectBtn"
                  title="先 Tushare moneyflow 近 120 日，失败再东财">补采</button>
              </div>
              <p class="ssa-fund-flow-empty">${this.esc(msg)}</p>
              <p class="ssa-fund-flow-hint">点「补采」先走 Tushare moneyflow（近 120 日），失败再东财；也可在下方「主力入场」导入 CSV。日终主源为 Tushare；同花顺净额不能替代。</p>
            </div>`;
        if (this._mainForceCollecting) this._setMainForceCollectBusy(true);
    },

    renderMainFundFlow(mount, data) {
        if (!mount) return;
        this.disposeMainFlowChart();
        const series = Array.isArray(data && data.series) ? data.series : [];
        const latest = series.length ? series[series.length - 1] : null;
        let netSum = 0;
        let netSumOk = false;
        series.forEach((r) => {
            const v = r && r.main_net_inflow;
            if (v == null || Number.isNaN(Number(v))) return;
            netSum += Number(v);
            netSumOk = true;
        });
        const firstDate = series[0] && series[0].trade_date;
        const lastDate = latest && latest.trade_date;
        const srcLabel = this._formatMainFlowSourceLabel(data.series_source, series);
        mount.innerHTML = `
            <div class="ssa-main-flow-card">
              <div class="ssa-main-flow-head">
                <h5 class="ssa-main-flow-title">主力资金流向</h5>
                <button type="button" class="btn btn-secondary btn-sm" id="ssaMainFlowCollectBtn"
                  title="先 Tushare moneyflow 近 120 日，失败再东财；成功后刷新本区与主力入场">补采</button>
              </div>
              <div class="ssa-fund-flow-meta">
                <span>分档 · 近 ${this.esc(String(data.days_requested || series.length || 10))} 日</span>
                <span>来源 ${this.esc(srcLabel)}</span>
                <span>区间 ${this.esc(firstDate || '--')} ~ ${this.esc(lastDate || '--')}</span>
              </div>
              <div class="ssa-fund-flow-summary ssa-main-flow-summary">
                <div class="ssa-fund-flow-metric">
                  <span>最新主力净流入</span>
                  <strong class="${this._clsFundYi(latest && latest.main_net_inflow)}">${this._fmtFundYi(latest && latest.main_net_inflow)}</strong>
                </div>
                <div class="ssa-fund-flow-metric">
                  <span>最新超大单净流入</span>
                  <strong class="${this._clsFundYi(latest && latest.super_large_net_inflow)}">${this._fmtFundYi(latest && latest.super_large_net_inflow)}</strong>
                </div>
                <div class="ssa-fund-flow-metric">
                  <span>最新大单净流入</span>
                  <strong class="${this._clsFundYi(latest && latest.large_net_inflow)}">${this._fmtFundYi(latest && latest.large_net_inflow)}</strong>
                </div>
                <div class="ssa-fund-flow-metric" title="近 10 日主力净流入代数和">
                  <span>近 10 日主力合计</span>
                  <strong class="${netSumOk ? this._clsFundYi(netSum) : ''}">${netSumOk ? this._fmtFundYi(netSum) : '--'}</strong>
                </div>
              </div>
              <div class="ssa-main-flow-chart" id="ssaMainFlowChart" role="img" aria-label="近10日主力净流入"></div>
              <div class="ssa-main-flow-actions">
                <button type="button" class="btn btn-secondary btn-sm" id="ssaMainFlowExpandBtn">展开明细</button>
              </div>
              <div class="ssa-main-flow-detail" id="ssaMainFlowDetail" hidden></div>
              <p class="ssa-fund-flow-hint">${this.esc(data.disclaimer || '订单分档净流入（日终优先 Tushare moneyflow），非机构身份。')} 缺数可点「补采」；明细表点「展开明细」后渲染。</p>
            </div>`;
        this._paintMainFundFlowChart(series);
        if (this._mainForceCollecting) this._setMainForceCollectBusy(true);
    },

    _mainFlowSourceMap() {
        return {
            em: '东财',
            tushare: 'Tushare',
            tushare_l2: 'Tushare',
            tushare_dc: 'Tushare(DC)',
            manual: '手工',
            stock_fund_flow_em_daily: '分档日表',
        };
    },

    _formatMainFlowSourceLabel(seriesSource, series) {
        const map = this._mainFlowSourceMap();
        let raw = seriesSource ? String(seriesSource) : '';
        if (!raw || raw === 'stock_fund_flow_em_daily') {
            const fromRows = Array.isArray(series)
                ? [...new Set(series.map((r) => String((r && r.source) || '').trim()).filter(Boolean))]
                : [];
            raw = fromRows.length ? fromRows.sort().join('+') : 'stock_fund_flow_em_daily';
        }
        return raw
            .split('+')
            .map((s) => map[s.trim()] || s.trim())
            .filter(Boolean)
            .join(' + ') || '分档日表';
    },

    _paintMainFundFlowChart(series) {
        const chartDom = document.getElementById('ssaMainFlowChart');
        if (!chartDom) return;
        if (typeof echarts === 'undefined') {
            chartDom.innerHTML = '<p class="ssa-fund-flow-empty">图表库未加载，请刷新页面</p>';
            return;
        }
        this.disposeMainFlowChart();
        this.mainFlowChart = echarts.init(chartDom);
        const dates = series.map((r) => r.trade_date || '');
        const toYi = (v) => {
            if (v == null || Number.isNaN(Number(v))) return null;
            return Number((Number(v) / 1e8).toFixed(4));
        };
        const main = series.map((r) => toYi(r.main_net_inflow));
        const large = series.map((r) => toYi(r.large_net_inflow));
        this.mainFlowChart.setOption({
            backgroundColor: 'transparent',
            grid: { left: '11%', right: '4%', top: '18%', bottom: '16%' },
            legend: {
                data: ['主力净流入', '大单净流入'],
                top: 0,
                textStyle: { fontSize: 11, color: '#8b9aab' },
            },
            tooltip: (window.EchartsTheme
                ? window.EchartsTheme.opsTooltip({
                    formatter: window.EchartsTheme.opsAxisFormatter({
                        colorBySign: true,
                        formatValue: (n) => {
                            if (n == null || n === '' || Number.isNaN(Number(n))) return '--';
                            const num = Number(n);
                            return `${num > 0 ? '+' : ''}${num.toFixed(2)}亿`;
                        },
                    }),
                })
                : {
                    trigger: 'axis',
                    confine: true,
                    backgroundColor: 'rgba(22, 28, 36, 0.96)',
                    borderColor: 'rgba(217, 226, 236, 0.22)',
                    borderWidth: 1,
                    padding: [8, 10],
                    textStyle: { color: '#d9e2ec', fontSize: 12 },
                    extraCssText: 'border-radius:2px;box-shadow:0 8px 18px rgba(0,0,0,0.35);',
                }),
            xAxis: {
                type: 'category',
                data: dates,
                axisLabel: { fontSize: 10 },
            },
            yAxis: {
                type: 'value',
                name: '亿',
                nameTextStyle: { fontSize: 11 },
                splitLine: { lineStyle: { type: 'dashed', color: '#e5e7eb' } },
            },
            series: [
                {
                    name: '主力净流入',
                    type: 'bar',
                    data: main.map((v) => ({
                        value: v,
                        itemStyle: {
                            color: v == null ? '#94a3b8' : (v >= 0 ? '#dc2626' : '#16a34a'),
                        },
                    })),
                    barMaxWidth: 18,
                },
                {
                    name: '大单净流入',
                    type: 'line',
                    data: large,
                    itemStyle: { color: '#e6a23c' },
                    lineStyle: { width: 2 },
                },
            ],
        });
        setTimeout(() => {
            if (this.mainFlowChart) {
                try { this.mainFlowChart.resize(); } catch (e) { /* ignore */ }
            }
        }, 50);
    },

    _rehydrateMainFundFlowChart() {
        const chartDom = document.getElementById('ssaMainFlowChart');
        if (!chartDom) return;
        const data = this.lastEmFundFlow && this.lastEmFundFlow.ok ? this.lastEmFundFlow.data : null;
        const series = data && Array.isArray(data.series) ? data.series : [];
        if (!series.length) return;
        this._paintMainFundFlowChart(series);
    },

    buildMainFlowDetailTableHtml(series) {
        const rows = (Array.isArray(series) ? series : []).slice().reverse();
        const body = rows.length
            ? rows
                  .map(
                      (r) => `
              <tr>
                <td>${this.esc(r.trade_date || '--')}</td>
                <td class="${this._clsFundYi(r.main_net_inflow)}">${this._fmtFundYi(r.main_net_inflow)}</td>
                <td class="${this._clsFundYi(r.super_large_net_inflow)}">${this._fmtFundYi(r.super_large_net_inflow)}</td>
                <td class="${this._clsFundYi(r.large_net_inflow)}">${this._fmtFundYi(r.large_net_inflow)}</td>
                <td class="${this._clsFundYi(r.mid_net_inflow)}">${this._fmtFundYi(r.mid_net_inflow)}</td>
                <td class="${this._clsFundYi(r.small_net_inflow)}">${this._fmtFundYi(r.small_net_inflow)}</td>
              </tr>`
                  )
                  .join('')
            : '<tr><td colspan="6">暂无明细</td></tr>';
        return `
            <div class="ssa-fund-flow-table-wrap">
              <table class="ssa-fund-flow-table ssa-main-flow-table">
                <thead>
                  <tr>
                    <th>日期</th>
                    <th>主力净流入</th>
                    <th>超大单</th>
                    <th>大单</th>
                    <th>中单</th>
                    <th>小单</th>
                  </tr>
                </thead>
                <tbody>${body}</tbody>
              </table>
            </div>`;
    },

    toggleMainFlowDetail() {
        const detail = document.getElementById('ssaMainFlowDetail');
        const btn = document.getElementById('ssaMainFlowExpandBtn');
        if (!detail || !btn) return;
        if (detail.hidden) {
            if (!detail.dataset.rendered) {
                const series = (this.lastEmFundFlow && this.lastEmFundFlow.data
                    && this.lastEmFundFlow.data.series) || [];
                detail.innerHTML = this.buildMainFlowDetailTableHtml(series);
                detail.dataset.rendered = '1';
            }
            detail.hidden = false;
            btn.textContent = '收起明细';
        } else {
            detail.hidden = true;
            btn.textContent = '展开明细';
        }
    },

    renderFundFlow(host, data) {
        if (!host) return;
        this.disposeMainFlowChart();
        const series = Array.isArray(data && data.series) ? data.series : [];
        const analysis = (data && data.analysis) || {};
        const fmtYi = (v) => this._fmtFundYi(v);
        const clsYi = (v) => this._clsFundYi(v);
        const latest = series.length ? series[series.length - 1] : null;
        const recent = series.slice(-8).reverse();
        const rowsHtml = recent.length
            ? recent
                  .map(
                      (r) => `
              <tr>
                <td>${this.esc(r.trade_date || '--')}</td>
                <td class="${clsYi(r.inflow_amount)}">${fmtYi(r.inflow_amount)}</td>
                <td class="${clsYi(r.outflow_amount)}">${fmtYi(r.outflow_amount)}</td>
                <td class="${clsYi(r.net_amount)}">${fmtYi(r.net_amount)}</td>
              </tr>`
                  )
                  .join('')
            : `<tr><td colspan="4">暂无日资金流记录</td></tr>`;
        const market = data.market === 'HK' ? '港股' : 'A股';
        host.innerHTML = `
            <div class="ssa-fund-flow-card">
              <div class="ssa-fund-flow-meta">
                <span>${this.esc(market)} · 近 ${this.esc(String(analysis.days || series.length || 0))} 日</span>
                <span>来源 ${this.esc(data.series_source || '--')}</span>
                <span>区间 ${this.esc(analysis.first_date || '--')} ~ ${this.esc(analysis.last_date || '--')}</span>
              </div>
              <div class="ssa-fund-flow-summary">
                <div class="ssa-fund-flow-metric">
                  <span>最新流入</span>
                  <strong class="${clsYi(latest && latest.inflow_amount)}">${fmtYi(latest && latest.inflow_amount)}</strong>
                </div>
                <div class="ssa-fund-flow-metric">
                  <span>最新流出</span>
                  <strong class="${clsYi(latest && latest.outflow_amount)}">${fmtYi(latest && latest.outflow_amount)}</strong>
                </div>
                <div class="ssa-fund-flow-metric">
                  <span>最新净流入</span>
                  <strong class="${clsYi(latest && latest.net_amount)}">${fmtYi(latest && latest.net_amount)}</strong>
                </div>
                <div class="ssa-fund-flow-metric" title="区间内每日净流入代数和（正负相加）">
                  <span>区间净流入合计</span>
                  <strong class="${clsYi(analysis.net_sum)}">${fmtYi(analysis.net_sum)}</strong>
                </div>
              </div>
              <div class="ssa-fund-flow-table-wrap">
                <table class="ssa-fund-flow-table">
                  <thead>
                    <tr><th>日期</th><th>流入</th><th>流出</th><th>净流入</th></tr>
                  </thead>
                  <tbody>${rowsHtml}</tbody>
                </table>
              </div>
              <p class="ssa-fund-flow-hint">口径：同花顺/文件采集入库的流入、流出、净额（元）。「区间净流入合计」= 区间内每日净流入代数和（含正负）。详情页「资金流向」Tab 可查看近 20 日图表。</p>
            </div>
            <div class="ssa-main-flow" id="ssaMainFlowMount"></div>`;
    },

    renderMainForceEntry(host, data) {
        if (!host) return;
        const d = data || {};
        const w = d.latest_window || null;
        const sum = d.series_summary || {};
        const fmtYi = (v) => {
            if (v == null || Number.isNaN(Number(v))) return '--';
            const yi = Number(v) / 1e8;
            const sign = yi > 0 ? '+' : '';
            return `${sign}${yi.toFixed(2)}亿`;
        };
        const fmtPx = (v) => {
            if (v == null || !Number.isFinite(Number(v))) return '--';
            return Number(v).toFixed(2);
        };
        const fmtPct = (v) => {
            if (v == null || !Number.isFinite(Number(v))) return '--';
            const n = Number(v);
            const sign = n > 0 ? '+' : '';
            return `${sign}${n.toFixed(2)}%`;
        };
        const clsYi = (v) => {
            if (v == null || Number.isNaN(Number(v))) return '';
            return Number(v) >= 0 ? 'is-up' : 'is-down';
        };
        const verdict = d.verdict_label || d.verdict || '--';
        const srcLabel = this._formatMainFlowSourceLabel(d.series_source, null);
        const winHtml = w
            ? `<div class="ssa-fund-flow-summary">
                <div class="ssa-fund-flow-metric"><span>入场窗口</span><strong>${this.esc(w.start_date || '--')} ~ ${this.esc(w.end_date || '--')}</strong></div>
                <div class="ssa-fund-flow-metric"><span>窗口主力净额</span><strong class="${clsYi(w.main_net_sum)}">${fmtYi(w.main_net_sum)}</strong></div>
                <div class="ssa-fund-flow-metric"><span>成本重心</span><strong>${fmtPx(w.cost_center)}</strong></div>
                <div class="ssa-fund-flow-metric"><span>价位区间</span><strong>${fmtPx(w.price_low)} ~ ${fmtPx(w.price_high)}</strong></div>
                <div class="ssa-fund-flow-metric"><span>相对现价</span><strong class="${clsYi(w.vs_last_close_pct)}">${fmtPct(w.vs_last_close_pct)}</strong></div>
                <div class="ssa-fund-flow-metric"><span>VP POC</span><strong>${fmtPx(w.vp_poc)}</strong></div>
              </div>`
            : `<p class="ssa-fund-flow-empty">近 ${this.esc(String(d.lookback_days || 60))} 日未识别连续入场窗口</p>`;
        const sideBits = [];
        if (d.ths_net_aligned === true) sideBits.push('同花顺净额同向');
        if (d.ths_net_aligned === false) sideBits.push('同花顺净额背离');
        if (d.board_resonance === true) sideBits.push('板块主力同向');
        if (d.board_resonance === false) sideBits.push('板块主力背离');
        host.innerHTML = `
            <div class="ssa-fund-flow-card ssa-main-force-card">
              <div class="ssa-fund-flow-meta">
                <span>结论 <strong class="ssa-mfe-verdict">${this.esc(verdict)}</strong></span>
                <span>回看 ${this.esc(String(d.days_used || d.lookback_days || 0))} 日</span>
                <span>区间净额 ${fmtYi(sum.main_net_sum)}</span>
                <span>入场日 ${this.esc(String(sum.entry_days != null ? sum.entry_days : '--'))}</span>
                ${srcLabel ? `<span>来源 ${this.esc(srcLabel)}</span>` : ''}
              </div>
              ${winHtml}
              ${sideBits.length ? `<p class="ssa-fund-flow-meta">${this.esc(sideBits.join(' · '))}</p>` : ''}
              <p class="ssa-fund-flow-hint">${this.esc(d.disclaimer || '订单分档代理，非机构身份；价位为加权均价近似，非筹码分布')}</p>
            </div>`;
    },

    renderAuction(host, data) {
        if (!host) return;
        const d = data || {};
        const fmtPct = (v) => {
            if (v == null || !Number.isFinite(Number(v))) return '--';
            const n = Number(v);
            const sign = n > 0 ? '+' : '';
            return `${sign}${n.toFixed(2)}%`;
        };
        const fmtNum = (v, digits = 2) => {
            if (v == null || !Number.isFinite(Number(v))) return '--';
            return Number(v).toFixed(digits);
        };
        const fmtAmt = (v) => {
            if (v == null || !Number.isFinite(Number(v))) return '--';
            const n = Number(v);
            if (Math.abs(n) >= 1e8) return `${(n / 1e8).toFixed(2)}亿`;
            if (Math.abs(n) >= 1e4) return `${(n / 1e4).toFixed(2)}万`;
            return `${n.toFixed(0)}元`;
        };
        const fmtVol = (v) => {
            if (v == null || !Number.isFinite(Number(v))) return '--';
            const n = Number(v);
            const abs = Math.abs(n);
            if (abs >= 1e8) return `${(n / 1e8).toFixed(2)}亿手`;
            if (abs >= 1e4) return `${(n / 1e4).toFixed(2)}万手`;
            return `${n.toFixed(0)}手`;
        };
        const clsPct = (v) => {
            if (v == null || !Number.isFinite(Number(v))) return '';
            return Number(v) >= 0 ? 'is-up' : 'is-down';
        };
        const sourceLabel = d.source_mode === 'fuyao'
            ? '同花顺实时'
            : (d.source_mode === 'db' ? '本地入库' : (d.source || 'fuyao'));
        host.innerHTML = `
            <div class="ssa-auction-card">
              <div class="ssa-auction-meta">
                <span>交易日 ${this.esc(d.trade_date || '--')}</span>
                <span>阶段 ${this.esc(d.auction_phase || 'final')}</span>
                <span>状态 ${this.esc(d.data_status || '--')}</span>
                <span>来源 ${this.esc(sourceLabel)}</span>
              </div>
              <div class="ssa-auction-summary">
                <div class="ssa-auction-metric">
                  <span>竞价价格</span>
                  <strong>${fmtNum(d.auction_price)}</strong>
                </div>
                <div class="ssa-auction-metric">
                  <span>竞价涨幅</span>
                  <strong class="${clsPct(d.auction_pct)}">${fmtPct(d.auction_pct)}</strong>
                </div>
                <div class="ssa-auction-metric">
                  <span>竞价量</span>
                  <strong>${fmtVol(d.auction_volume)}</strong>
                </div>
                <div class="ssa-auction-metric">
                  <span>竞价额</span>
                  <strong>${fmtAmt(d.auction_amount)}</strong>
                </div>
                <div class="ssa-auction-metric">
                  <span>未匹配</span>
                  <strong>${fmtVol(d.auction_unmatched)}</strong>
                </div>
                <div class="ssa-auction-metric">
                  <span>竞价换手</span>
                  <strong>${fmtPct(d.auction_turnover_pct)}</strong>
                </div>
                <div class="ssa-auction-metric">
                  <span>昨量比</span>
                  <strong>${fmtPct(d.auction_yesterday_ratio_pct)}</strong>
                </div>
                <div class="ssa-auction-metric">
                  <span>竞价量比</span>
                  <strong>${fmtNum(d.auction_volume_ratio)}</strong>
                </div>
                <div class="ssa-auction-metric">
                  <span>前收</span>
                  <strong>${fmtNum(d.pre_close_price)}</strong>
                </div>
                <div class="ssa-auction-metric">
                  <span>开盘价</span>
                  <strong>${fmtNum(d.open_price)}</strong>
                </div>
                <div class="ssa-auction-metric">
                  <span>最新价</span>
                  <strong>${fmtNum(d.last_price)}</strong>
                </div>
                <div class="ssa-auction-metric">
                  <span>流通市值</span>
                  <strong>${fmtAmt(d.float_market_cap)}</strong>
                </div>
              </div>
              <p class="ssa-auction-hint">数据来自同花顺 Fuyao 集合竞价接口；成交量按手入库，展示为万手/亿手。可在行情中心「集合竞价」Tab 采集全市场数据。</p>
            </div>`;
    },

    renderRsRating(host, data, reason, message) {
        if (!host) return;
        const rating = data.rs_rating;
        const label = data.strength_label || '';
        const tone =
            rating == null
                ? 'neutral'
                : rating >= 70
                  ? 'strong'
                  : rating >= 50
                    ? 'mid'
                    : 'weak';
        const fmtPct = (v) => {
            if (v == null || Number.isNaN(Number(v))) return '--';
            return `${(Number(v) * 100).toFixed(2)}%`;
        };
        const ratingHtml =
            rating == null
                ? `<span class="ssa-rs-score ssa-rs-score--na">--</span>`
                : `<span class="ssa-rs-score ssa-rs-score--${tone}">${this.esc(String(rating))}</span>`;
        const covRaw = data.coverage_ratio;
        const covTxt =
            covRaw == null || Number.isNaN(Number(covRaw))
                ? null
                : `${(Number(covRaw) * 100).toFixed(1)}%`;
        const note =
            reason === 'rating_unpublished'
                ? (message
                    || (covTxt
                        ? `当日覆盖率 ${covTxt} 不足 90%，未发布 1–99 评级`
                        : '当日覆盖率不足，未发布 1–99 评级'))
                : '';
        const code = String(
            data.code
            || (this.lastStock && this.lastStock.code)
            || ''
        ).trim();
        const name = data.name || (this.lastStock && this.lastStock.name) || '';
        const traceHref = `stock_rs_trace.html?code=${encodeURIComponent(code)}`;
        const uniMeta = `宇宙 ${this.esc(String(data.universe_size ?? '--'))}`;
        const covMeta = covTxt ? ` · 覆盖率 ${this.esc(covTxt)}` : '';
        host.innerHTML = `
            <div class="ssa-rs-card">
              <div class="ssa-rs-main">
                ${ratingHtml}
                <div class="ssa-rs-meta">
                  <div class="ssa-rs-label">${this.esc(label || (rating == null ? '无评级' : ''))}</div>
                  <div class="ssa-rs-date">基准日 ${this.esc(data.trade_date || '--')} · ${uniMeta}${covMeta}</div>
                  ${note ? `<div class="ssa-rs-note">${this.esc(note)}</div>` : ''}
                  <div class="ssa-rs-actions">
                    <a class="ssa-rs-trace-link" href="${this.esc(traceHref)}" target="_blank" rel="noopener noreferrer">历史追溯</a>
                    <button type="button" class="ssa-rs-trace-toggle" id="ssaRsHistoryToggle" data-code="${this.esc(code)}">展开近期历史</button>
                  </div>
                </div>
              </div>
              <div class="ssa-rs-rocs">
                <div class="ssa-rs-roc"><span>近63日</span><strong>${fmtPct(data.roc_63)}</strong><em>权重40%</em></div>
                <div class="ssa-rs-roc"><span>近126日</span><strong>${fmtPct(data.roc_126)}</strong><em>权重20%</em></div>
                <div class="ssa-rs-roc"><span>近189日</span><strong>${fmtPct(data.roc_189)}</strong><em>权重20%</em></div>
                <div class="ssa-rs-roc"><span>近252日</span><strong>${fmtPct(data.roc_252)}</strong><em>权重20%</em></div>
              </div>
              <div class="ssa-rs-history" id="ssaRsHistoryPanel" hidden>
                <div class="ssa-rs-history-status" id="ssaRsHistoryStatus"></div>
                <div class="table-scroll">
                  <table class="ssa-rs-history-table" id="ssaRsHistoryTable">
                    <thead>
                      <tr><th>日期</th><th>RS</th><th>强弱</th><th>RS_Raw</th><th>近63日</th><th>近126日</th></tr>
                    </thead>
                    <tbody></tbody>
                  </table>
                </div>
              </div>
              <p class="ssa-rs-hint">IBD 风格截面百分位（前复权收盘）：RS 90 表示过去一年（偏近季）表现超过约 90% 的 A 股。非 RSI、非板块比价 Z。</p>
            </div>
        `;
        this._syncRsTraceLink(code, name);
        this._bindRsHistoryDelegation();
    },

    /** 委托绑定 RS「展开近期历史」，避免 innerHTML 重绘/会话恢复后监听丢失。 */
    _bindRsHistoryDelegation() {
        if (this._rsHistoryDelegated) return;
        this._rsHistoryDelegated = true;
        document.addEventListener('click', (e) => {
            const toggle = e.target && e.target.closest
                ? e.target.closest('.ssa-rs-trace-toggle')
                : null;
            if (!toggle) return;
            if (!toggle.closest('#ssaRsHost, .ssa-rs-host, .ssa-rs-card, .ssa-rs-actions')) return;
            e.preventDefault();
            const code = this._resolveRsHistoryCode(toggle);
            if (!code) {
                const root = toggle.closest('.ssa-rs-card') || document;
                const status = root.querySelector('#ssaRsHistoryStatus, .ssa-rs-history-status');
                const panel = root.querySelector('#ssaRsHistoryPanel, .ssa-rs-history');
                if (panel) panel.hidden = false;
                if (status) status.textContent = '无法确定股票代码';
                return;
            }
            void this.toggleRsHistoryInline(code, toggle);
        });
    },

    _resolveRsHistoryCode(toggle) {
        const fromBtn = toggle && toggle.getAttribute('data-code');
        if (fromBtn && String(fromBtn).trim()) return String(fromBtn).trim();
        if (this.lastRs && this.lastRs.data && this.lastRs.data.code) {
            return String(this.lastRs.data.code).trim();
        }
        if (this.lastStock && this.lastStock.code) {
            return String(this.lastStock.code).trim();
        }
        return this._levelsStockCode() || '';
    },

    _syncRsTraceLink(code, name) {
        const link = document.getElementById('ssaRsTraceLink');
        if (!link) return;
        const c = String(code || '').trim();
        if (!c) {
            link.hidden = true;
            return;
        }
        link.hidden = false;
        link.href = `stock_rs_trace.html?code=${encodeURIComponent(c)}`;
        link.title = name ? `${c} ${name} 历史追溯` : `${c} 历史追溯`;
    },

    async toggleRsHistoryInline(code, toggleBtn) {
        const root = (toggleBtn && toggleBtn.closest('.ssa-rs-card')) || document;
        const panel = root.querySelector('#ssaRsHistoryPanel')
            || document.getElementById('ssaRsHistoryPanel');
        const status = root.querySelector('#ssaRsHistoryStatus')
            || document.getElementById('ssaRsHistoryStatus');
        const table = root.querySelector('#ssaRsHistoryTable')
            || document.getElementById('ssaRsHistoryTable');
        if (!panel || !table) return;
        if (!panel.hidden) {
            panel.hidden = true;
            if (toggleBtn) toggleBtn.textContent = '展开近期历史';
            return;
        }
        panel.hidden = false;
        if (toggleBtn) toggleBtn.textContent = '收起近期历史';
        if (status) status.textContent = '加载中…';
        try {
            const q = new URLSearchParams({ code: code || '', limit: '30' });
            const resp = await authFetch(
                `${this.API_BASE_URL}/api/analysis/rs-rating/history?${q}`
            );
            const payload = await resp.json().catch(() => ({}));
            if (!resp.ok || !payload.success) {
                throw new Error(payload.message || `历史加载失败 ${resp.status}`);
            }
            const rows = Array.isArray(payload.data) ? payload.data : [];
            const tbody = table.querySelector('tbody');
            if (!tbody) return;
            if (!rows.length) {
                tbody.innerHTML = '';
                if (status) status.textContent = '暂无历史记录';
                return;
            }
            if (status) status.textContent = `近 ${rows.length} 条（新→旧）`;
            const fmtPct = (v) => {
                if (v == null || Number.isNaN(Number(v))) return '--';
                return `${(Number(v) * 100).toFixed(2)}%`;
            };
            tbody.innerHTML = rows
                .map((r) => {
                    const rating = r.rs_rating;
                    return `<tr>
                      <td>${this.esc(r.date || '--')}</td>
                      <td>${rating == null ? '--' : this.esc(String(rating))}</td>
                      <td>${this.esc(r.strength_label || '--')}</td>
                      <td>${r.rs_raw == null ? '--' : Number(r.rs_raw).toFixed(4)}</td>
                      <td>${fmtPct(r.roc_63)}</td>
                      <td>${fmtPct(r.roc_126)}</td>
                    </tr>`;
                })
                .join('');
        } catch (e) {
            if (status) status.textContent = e.message || '历史加载失败';
        }
    },

    async loadLevelsSection(code, opts) {
        const options = opts || {};
        const useRealtime = !!options.useRealtime;
        const block = document.getElementById('ssaLevelsBlock');
        const host = document.getElementById('ssaLevelsHost');
        if (!block || !host) return;
        this.setBlockLoading('ssaLevelsBlock', 'ssaLevelsStatus', useRealtime ? '正在按实时价计算阻力支撑位…' : '正在计算阻力支撑位…');
        try {
            if (typeof KdeLevelsTool === 'undefined' || typeof KdeLevelsTool.fetchLevels !== 'function') {
                throw new Error('阻力支撑模块未加载');
            }
            const adjust = useRealtime ? 'none' : 'qfq';
            const fetched = await KdeLevelsTool.fetchLevels(code, {
                adjust,
                factor_source: 'auto',
                max_levels: 8,
                use_realtime: useRealtime,
            });
            if (fetched.candidates && fetched.candidates.length > 1 && !fetched.data) {
                throw new Error(fetched.message || '股票代码不唯一，请使用精确代码');
            }
            if (!fetched.httpOk && !fetched.data) {
                throw new Error(fetched.message || '阻力支撑计算失败');
            }
            KdeLevelsTool.renderEmbedded(host, fetched.data || {}, fetched.ok, fetched.message, {
                code: code
                    || this._levelsStockCode()
                    || (fetched.data && (fetched.data.stock_code || fetched.data.code))
                    || '',
                adjust,
                factor_source: 'auto',
                max_levels: 8,
                onUpdated: (result) => {
                    this.lastLevels = {
                        ok: !!result.ok,
                        data: result.data || {},
                        error: result.ok ? null : (result.message || '阻力支撑计算失败'),
                    };
                    this.updateExportBtn();
                    this._persistActiveSession();
                },
            });
            this.lastLevels = {
                ok: !!fetched.ok,
                data: fetched.data || {},
                error: fetched.ok ? null : (fetched.message || null),
            };
            this.setBlockOk('ssaLevelsStatus', '');
            const st = document.getElementById('ssaLevelsStatus');
            if (st) st.hidden = true;
        } catch (e) {
            console.warn('个股分析·阻力支撑失败', e);
            host.innerHTML = '';
            this.lastLevels = { ok: false, data: null, error: e.message || '阻力支撑计算失败' };
            this.setBlockError('ssaLevelsStatus', e.message || '阻力支撑计算失败，可稍后在「技术工具」重试');
        }
        this.syncPaSectionVisibility();
        this.updateExportBtn();
        // 关键位就绪后刷新波段图上的近端 S/R 水平线
        if (this.lastSwing && this.lastSwing.ok && this.lastSwing.data) {
            const host = document.getElementById('ssaSwingHost');
            const MST = this._analysisTool('MarketStructureTool');
            if (host && MST && typeof MST.renderEmbedded === 'function') {
                const lvData = (this.lastLevels && this.lastLevels.data) || {};
                MST.renderEmbedded(host, this.lastSwing.data, {
                    keyLevels: {
                        nearest_support: lvData.nearest_support,
                        nearest_resistance: lvData.nearest_resistance,
                    },
                    market_type: this._inferObserveMarket((this.lastSwing && this.lastSwing.code) || (this.lastStock && this.lastStock.code)),
                });
            }
        }
    },

    async loadPatternSection(code, asof, opts) {
        const options = opts || {};
        const useRealtime = !!options.useRealtime;
        const block = document.getElementById('ssaPatternBlock');
        const host = document.getElementById('ssaPatternHost');
        if (!block || !host) return;
        this.setBlockLoading('ssaPatternBlock', 'ssaPatternStatus', useRealtime ? '正在按实时价识别形态…' : '正在识别形态…');
        try {
            if (typeof PatternTool === 'undefined' || typeof PatternTool.fetchSingle !== 'function') {
                throw new Error('形态识别模块未加载');
            }
            const fetched = await PatternTool.fetchSingle(code, {
                adjust: useRealtime ? 'none' : 'qfq',
                asof: useRealtime ? undefined : (asof || undefined),
                use_realtime: useRealtime,
            });
            const invN = fetched.invalidated_count || 0;
            const rtTag = useRealtime ? ' · 实时' : '';
            const meta = `个股 ${this.esc(fetched.code)} ${this.esc(fetched.name || '')} · 基准日 ${this.esc(fetched.asof || '--')} · ${this.esc(PatternTool.adjustLabel(fetched.price_adjust))} · ${this.esc(PatternTool.formatHitMeta(fetched.items.length, invN))}${rtTag}`;
            const levelsData = (this.lastLevels && this.lastLevels.data) || {};
            const classic = levelsData.classic_levels || levelsData.classic || {};
            const confluence =
                classic.confluence_zones || levelsData.confluence_zones || null;
            PatternTool.renderEmbedded(host, fetched.items, meta, fetched.price_adjust, {
                code: fetched.code || code,
                name: fetched.name || '',
                asof: fetched.asof || asof || '',
                confluenceZones: confluence,
                classicLevels: classic,
                invalidatedCount: invN,
                tactical: fetched.tactical || null,
                kdeLevels: {
                    nearest_resistance: levelsData.nearest_resistance,
                    nearest_support: levelsData.nearest_support,
                    resistance_levels: levelsData.resistance_levels,
                    support_levels: levelsData.support_levels,
                },
            });
            this.lastPattern = {
                ok: true,
                items: fetched.items || [],
                invalidated_count: invN,
                code: fetched.code,
                name: fetched.name || '',
                asof: fetched.asof || '',
                price_adjust: fetched.price_adjust,
                tactical: fetched.tactical || null,
                error: null,
            };
            this.setBlockOk('ssaPatternStatus', '');
            const st = document.getElementById('ssaPatternStatus');
            if (st) st.hidden = true;
        } catch (e) {
            console.warn('个股分析·形态识别失败', e);
            host.innerHTML = '';
            this.lastPattern = {
                ok: false,
                items: [],
                code,
                name: '',
                asof: asof || '',
                price_adjust: 'qfq',
                error: e.message || '形态识别失败',
            };
            this.setBlockError('ssaPatternStatus', e.message || '形态识别失败，可稍后在「技术工具」重试');
        }
        this.syncPaSectionVisibility();
        this.updateExportBtn();
        // 形态就绪后补一次波段对照（若波段已出）
        if (this.lastSwing && this.lastSwing.ok && this.lastSwing.data) {
            this._refreshSwingContrast();
        }
    },

    _patternShortBias() {
        const t = this.lastPattern && this.lastPattern.tactical;
        if (!t) return null;
        return t.short_bias || t.bias || null;
    },

    _refreshSwingContrast() {
        const host = document.getElementById('ssaSwingHost');
        if (!host || !this.lastSwing || !this.lastSwing.data) return;
        const MST = this._analysisTool('MarketStructureTool');
        if (!MST || typeof MST.fetchStructure !== 'function') return;
        const bias = this._patternShortBias();
        const ms = this.lastSwing.data.market_structure || this.lastSwing.data;
        if (!ms) return;
        // 后端未带对照时，用已加载形态 bias 再请求一次（轻量）会慢；此处仅前端提示占位已由 API pattern_contrast
        if (bias && !ms.pattern_contrast && this.lastSwing.code) {
            // 异步静默补对照
            void MST.fetchStructure(this.lastSwing.code, {
                adjust: 'qfq',
                asof: this.lastSwing.asof || undefined,
                pattern_short_bias: bias,
            })
                .then((data) => {
                    this.lastSwing = {
                        ok: true,
                        data,
                        code: data.code,
                        name: data.name || '',
                        asof: data.asof || '',
                        error: null,
                    };
                    MST.renderEmbedded(host, data);
                })
                .catch(() => {});
        }
    },

    async loadSwingSection(code, asof, opts) {
        const options = opts || {};
        const useRealtime = !!options.useRealtime;
        const block = document.getElementById('ssaSwingBlock');
        const host = document.getElementById('ssaSwingHost');
        if (!block || !host) return;
        this.setBlockLoading('ssaSwingBlock', 'ssaSwingStatus', useRealtime ? '正在按实时价分析波段与趋势…' : '正在分析波段与趋势…');
        try {
            const MST = this._analysisTool('MarketStructureTool');
            if (!MST || typeof MST.fetchStructure !== 'function') {
                throw new Error('波段趋势模块未加载');
            }
            // 稍候形态可能未完成；先拉结构，有 bias 再带上
            const bias = this._patternShortBias();
            const fetched = await MST.fetchStructure(code, {
                adjust: useRealtime ? 'none' : 'qfq',
                asof: useRealtime ? undefined : (asof || undefined),
                pattern_short_bias: bias || undefined,
                use_realtime: useRealtime,
            });
            const lvData = (this.lastLevels && this.lastLevels.data) || {};
            MST.renderEmbedded(host, fetched, {
                keyLevels: {
                    nearest_support: lvData.nearest_support,
                    nearest_resistance: lvData.nearest_resistance,
                },
                market_type: this._inferObserveMarket((fetched && fetched.code) || code || (this.lastStock && this.lastStock.code)),
            });
            this.lastSwing = {
                ok: !!(fetched.market_structure && fetched.market_structure.ok !== false),
                data: fetched,
                code: fetched.code || code,
                name: fetched.name || '',
                asof: fetched.asof || asof || '',
                error: null,
            };
            this.setBlockOk('ssaSwingStatus', '');
            const st = document.getElementById('ssaSwingStatus');
            if (st) st.hidden = true;
            // 若并行时形态尚无 bias，形态回调会 _refreshSwingContrast
        } catch (e) {
            console.warn('个股分析·波段趋势失败', e);
            host.innerHTML = '';
            this.lastSwing = {
                ok: false,
                data: null,
                code,
                name: '',
                asof: asof || '',
                error: e.message || '波段趋势分析失败',
            };
            this.setBlockError('ssaSwingStatus', e.message || '波段趋势分析失败，可稍后重试');
        }
        this.syncPaSectionVisibility();
        this.updateExportBtn();
    },

    async loadGannSection(code, asof, opts) {
        const options = opts || {};
        const useRealtime = !!options.useRealtime;
        const block = document.getElementById('ssaGannBlock');
        const host = document.getElementById('ssaGannHost');
        if (!block || !host) return;
        this.setBlockLoading('ssaGannBlock', 'ssaGannStatus', useRealtime ? '正在按实时价计算江恩趋势…' : '正在计算江恩趋势…');
        try {
            const GT = this._analysisTool('GannTrendTool');
            if (!GT || typeof GT.fetchGann !== 'function') {
                throw new Error('江恩趋势模块未加载');
            }
            const fetched = await GT.fetchGann(code, {
                adjust: useRealtime ? 'none' : 'qfq',
                asof: useRealtime ? undefined : (asof || undefined),
                use_realtime: useRealtime,
            });
            GT.renderEmbedded(host, fetched);
            const g = fetched.gann_trend || {};
            this.lastGann = {
                ok: !!g.ok,
                data: fetched,
                code: fetched.code || code,
                name: fetched.name || '',
                asof: fetched.asof || asof || '',
                error: null,
            };
            this.setBlockOk('ssaGannStatus', '');
            const st = document.getElementById('ssaGannStatus');
            if (st) st.hidden = true;
        } catch (e) {
            console.warn('个股分析·江恩趋势失败', e);
            host.innerHTML = '';
            this.lastGann = {
                ok: false,
                data: null,
                code,
                name: '',
                asof: asof || '',
                error: e.message || '江恩趋势分析失败',
            };
            this.setBlockError('ssaGannStatus', e.message || '江恩趋势分析失败，可稍后重试');
        }
        this.updateExportBtn();
        this.updateGannTradeObserveBtn();
    },

    async loadTradePlanSection(code, asof) {
        const block = document.getElementById('ssaTradePlanBlock');
        const host = document.getElementById('ssaTradePlanHost');
        if (!block || !host) return;
        this.setBlockLoading('ssaTradePlanBlock', 'ssaTradePlanStatus', '正在合成综合交易策略…');
        try {
            const snapshots = {};
            if (this.lastLevels && this.lastLevels.data) {
                snapshots.levels = { data: this.lastLevels.data };
            }
            if (this.lastPattern) {
                snapshots.pattern = {
                    tactical: this.lastPattern.tactical || null,
                    items: this.lastPattern.items || [],
                };
            }
            if (this.lastSwing) {
                snapshots.swing = { data: this.lastSwing.data || null };
            }
            if (this.lastGann) {
                snapshots.gann = { data: this.lastGann.data || null };
            }
            const body = { code, snapshots };
            if (asof) body.date = asof;
            const resp = await authFetch(`${this.API_BASE_URL}/api/analysis/stock-integrated-trade-plan`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body),
            });
            const payload = await resp.json().catch(() => ({}));
            if (!resp.ok || !payload.success) {
                throw new Error(payload.message || payload.detail || `合成失败 ${resp.status}`);
            }
            const data = payload.data || {};
            const plan = data.plan || {};
            this.lastTradePlan = {
                ok: true,
                plan,
                code: (data.stock && data.stock.code) || code,
                name: (data.stock && data.stock.name) || '',
                trade_date: data.trade_date || asof || '',
                error: null,
            };
            if (typeof StockTradePlan !== 'undefined' && typeof StockTradePlan.render === 'function') {
                StockTradePlan.render(host, this.lastTradePlan);
            } else {
                const summary = (plan.short_term && plan.short_term.summary) || '综合策略已生成';
                host.innerHTML = `<p class="ssa-muted">${this.esc(summary)}</p>`;
            }
            block.hidden = false;
            this.setBlockOk('ssaTradePlanStatus', '');
            const st = document.getElementById('ssaTradePlanStatus');
            if (st) st.hidden = true;
        } catch (e) {
            console.warn('个股分析·综合交易策略失败', e);
            host.innerHTML = '';
            this.lastTradePlan = {
                ok: false,
                plan: null,
                code,
                name: '',
                trade_date: asof || '',
                error: e.message || '综合交易策略合成失败',
            };
            block.hidden = false;
            this.setBlockError('ssaTradePlanStatus', e.message || '综合交易策略合成失败，可稍后重试');
        }
        this.updateExportBtn();
    },

    renderStrategyResult(data) {
        const empty = document.getElementById('ssaEmpty');
        const meta = document.getElementById('ssaMeta');
        const host = document.getElementById('ssaResults');
        const block = document.getElementById('ssaStrategyBlock');
        if (empty) empty.hidden = true;
        const stock = data.stock || {};
        this.lastStrategy = data;
        this.lastStrategyError = null;
        this.lastStock = stock;
        this.lastTradeDate = data.trade_date || null;
        const observeBtn = document.getElementById('ssaTradeObserveBtn');
        if (observeBtn) {
            observeBtn.classList.remove('is-added');
            delete observeBtn.dataset.observeCode;
            observeBtn.textContent = '交易观察';
        }
        this.resetGannTradeObserveBtn();
        if (meta) {
            meta.hidden = false;
            const rt = data.realtime || this.lastRealtime;
            const useRt = !!(data.use_realtime || this.lastUseRealtime);
            const px = rt && rt.current_price != null ? Number(rt.current_price) : null;
            const chg = rt && rt.change_percent != null ? Number(rt.change_percent) : null;
            const pxTxt = px != null && Number.isFinite(px) ? px.toFixed(2) : '';
            const chgTxt = chg != null && Number.isFinite(chg)
                ? `${chg >= 0 ? '+' : ''}${chg.toFixed(2)}%`
                : '';
            const modeTag = useRt
                ? `<span class="ssa-meta-tag ssa-meta-tag--live">实时分析</span>`
                : '';
            const priceTag = pxTxt
                ? `<span>现价 ${this.esc(pxTxt)}${chgTxt ? `（${this.esc(chgTxt)}）` : ''}</span>`
                : '';
            const dateLabel = useRt ? '实时日' : '基准日';
            const dateVal = useRt
                ? (data.realtime_trade_date || (rt && rt.trade_date) || data.trade_date || '--')
                : (data.trade_date || '--');
            meta.innerHTML = `
                <div class="ssa-meta-card">
                    <strong>${this.esc(stock.code || '')}</strong>
                    <span>${this.esc(stock.name || '')}</span>
                    ${modeTag}
                    ${priceTag}
                    <span>${dateLabel} ${this.esc(dateVal)}</span>
                    <span>命中 ${data.hit_count != null ? data.hit_count : 0}/4</span>
                    <span class="ssa-muted">${this.esc((rt && rt.update_time) || data.asof || '')}</span>
                </div>`;
        }
        if (!host) return;
        const order = ['urt', 'gms', 'csb', 'sbbr'];
        const byKey = {};
        (data.results || []).forEach((r) => {
            if (r && r.strategy) byKey[r.strategy] = r;
        });
        host.innerHTML = order.map((key) => {
            const r = byKey[key] || {
                strategy: key,
                name: key.toUpperCase(),
                hit: false,
                label: '--',
                score_display: '--',
                reason: '无结果',
            };
            const hitCls = r.hit ? 'ssa-card--hit' : 'ssa-card--miss';
            const badge = r.hit
                ? `<span class="ssa-badge ssa-badge--yes">${this.esc(r.label || '命中')}</span>`
                : '<span class="ssa-badge ssa-badge--no">未命中</span>';
            const err = r.error
                ? `<div class="ssa-error">${this.esc(r.error)}</div>`
                : '';
            const links = [];
            if (r.trace_url) {
                links.push(
                    `<a class="ssa-link" href="${this.escAttr(r.trace_url)}" target="_blank" rel="noopener">信号追溯</a>`
                );
            }
            if (r.screening_url) {
                links.push(
                    `<a class="ssa-link" href="${this.escAttr(r.screening_url)}" target="_blank" rel="noopener">选股页</a>`
                );
            }
            return `<article class="ssa-card ${hitCls}" data-strategy="${this.escAttr(key)}">
                <div class="ssa-card-head">
                    <h4>${this.esc(r.name || key.toUpperCase())}</h4>
                    ${badge}
                </div>
                <div class="ssa-card-score">${this.esc(r.score_display || '--')}</div>
                <p class="ssa-card-reason">${this.esc(r.reason || '')}</p>
                ${err}
                <div class="ssa-card-links">${links.join(' · ')}</div>
            </article>`;
        }).join('');
        if (block) block.hidden = false;
        this.updateExportBtn();
    },

    exportBasename() {
        const d = new Date();
        const y = d.getFullYear();
        const m = String(d.getMonth() + 1).padStart(2, '0');
        const day = String(d.getDate()).padStart(2, '0');
        const stock =
            (this.lastStrategy && this.lastStrategy.stock) ||
            this.lastStock ||
            (this.lastLevels && this.lastLevels.data) ||
            {};
        const code = String(
            stock.code || stock.stock_code || (this.lastPattern && this.lastPattern.code) || ''
        ).replace(/[^\w.-]/g, '');
        const codePart = code || 'unknown';
        const rawName = String(
            stock.name ||
                stock.stock_name ||
                (this.lastPattern && this.lastPattern.name) ||
                ''
        ).trim();
        // 去掉 Windows / 通用文件名非法字符，空白压成下划线
        const namePart = rawName
            .replace(/[\\/:*?"<>|]/g, '')
            .replace(/\s+/g, '_')
            .slice(0, 40);
        const mid = namePart ? `${codePart}_${namePart}` : codePart;
        return `个股分析_${mid}_${y}${m}${day}`;
    },

    pdfFilename() {
        return `${this.exportBasename()}.pdf`;
    },

    pngFilename() {
        return `${this.exportBasename()}.png`;
    },

    buildPdfHtml() {
        const filename = this.pdfFilename().replace(/\.pdf$/i, '');
        const stock =
            (this.lastStrategy && this.lastStrategy.stock) ||
            this.lastStock ||
            {};
        const meta = document.getElementById('ssaMeta');
        const strategyHost = document.getElementById('ssaResults');
        const levelsHost = document.getElementById('ssaLevelsHost');
        const levelsStatus = document.getElementById('ssaLevelsStatus');
        const patternHost = document.getElementById('ssaPatternHost');
        const patternStatus = document.getElementById('ssaPatternStatus');
        const swingHost = document.getElementById('ssaSwingHost');
        const swingStatus = document.getElementById('ssaSwingStatus');
        const gannHost = document.getElementById('ssaGannHost');
        const gannStatus = document.getElementById('ssaGannStatus');

        const cloneClean = (el) => {
            if (!el) return '';
            const clone = el.cloneNode(true);
            clone.querySelectorAll('.ssa-block-status.is-loading, a').forEach((node) => {
                if (node.tagName === 'A') {
                    const span = document.createElement('span');
                    span.textContent = node.textContent || '';
                    node.replaceWith(span);
                } else {
                    node.remove();
                }
            });
            return clone.innerHTML;
        };

        let strategyHtml = '';
        if (this.lastStrategyError && !this.lastStrategy) {
            strategyHtml = `<p class="ssa-pdf-err">${this.esc(this.lastStrategyError)}</p>`;
        } else if (strategyHost && strategyHost.innerHTML.trim()) {
            strategyHtml = cloneClean(strategyHost);
        } else {
            strategyHtml = '<p class="ssa-pdf-empty">暂无策略结果</p>';
        }

        let levelsHtml = '';
        if (this.lastLevels && this.lastLevels.error && !this.lastLevels.data) {
            levelsHtml = `<p class="ssa-pdf-err">${this.esc(this.lastLevels.error)}</p>`;
        } else if (levelsHost && levelsHost.innerHTML.trim()) {
            levelsHtml = cloneClean(levelsHost);
            if (levelsStatus && levelsStatus.classList.contains('is-error') && levelsStatus.textContent) {
                levelsHtml += `<p class="ssa-pdf-err">${this.esc(levelsStatus.textContent)}</p>`;
            }
        } else if (this.lastLevels && this.lastLevels.error) {
            levelsHtml = `<p class="ssa-pdf-err">${this.esc(this.lastLevels.error)}</p>`;
        } else {
            levelsHtml = '<p class="ssa-pdf-empty">暂无阻力支撑结果</p>';
        }

        let patternHtml = '';
        if (this.lastPattern && this.lastPattern.error && !(this.lastPattern.items || []).length) {
            patternHtml = `<p class="ssa-pdf-err">${this.esc(this.lastPattern.error)}</p>`;
        } else if (patternHost && patternHost.innerHTML.trim()) {
            patternHtml = cloneClean(patternHost);
            if (patternStatus && patternStatus.classList.contains('is-error') && patternStatus.textContent) {
                patternHtml += `<p class="ssa-pdf-err">${this.esc(patternStatus.textContent)}</p>`;
            }
        } else if (this.lastPattern && this.lastPattern.error) {
            patternHtml = `<p class="ssa-pdf-err">${this.esc(this.lastPattern.error)}</p>`;
        } else {
            patternHtml = '<p class="ssa-pdf-empty">暂无形态识别结果</p>';
        }

        let swingHtml = '';
        if (this.lastSwing && this.lastSwing.error && !this.lastSwing.data) {
            swingHtml = `<p class="ssa-pdf-err">${this.esc(this.lastSwing.error)}</p>`;
        } else if (swingHost && swingHost.innerHTML.trim()) {
            swingHtml = cloneClean(swingHost);
            if (swingStatus && swingStatus.classList.contains('is-error') && swingStatus.textContent) {
                swingHtml += `<p class="ssa-pdf-err">${this.esc(swingStatus.textContent)}</p>`;
            }
        } else if (this.lastSwing && this.lastSwing.error) {
            swingHtml = `<p class="ssa-pdf-err">${this.esc(this.lastSwing.error)}</p>`;
        } else {
            swingHtml = '<p class="ssa-pdf-empty">暂无波段趋势结果</p>';
        }

        let gannHtml = '';
        if (this.lastGann && this.lastGann.error && !this.lastGann.data) {
            gannHtml = `<p class="ssa-pdf-err">${this.esc(this.lastGann.error)}</p>`;
        } else if (gannHost && gannHost.innerHTML.trim()) {
            gannHtml = cloneClean(gannHost);
            if (gannStatus && gannStatus.classList.contains('is-error') && gannStatus.textContent) {
                gannHtml += `<p class="ssa-pdf-err">${this.esc(gannStatus.textContent)}</p>`;
            }
        } else if (this.lastGann && this.lastGann.error) {
            gannHtml = `<p class="ssa-pdf-err">${this.esc(this.lastGann.error)}</p>`;
        } else {
            gannHtml = '<p class="ssa-pdf-empty">暂无江恩趋势结果</p>';
        }

        const metaHtml = meta && !meta.hidden && meta.innerHTML.trim()
            ? meta.innerHTML
            : `<div>${this.esc(stock.code || '')} ${this.esc(stock.name || '')}</div>`;

        return `<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8"/>
<title>${this.esc(filename)}</title>
<style>
  @page { size: A4 portrait; margin: 12mm; }
  * { box-sizing: border-box; }
  body {
    font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans SC", sans-serif;
    color: #0f172a; font-size: 12px; line-height: 1.45; padding: 12px 16px; background: #fff;
    -webkit-print-color-adjust: exact; print-color-adjust: exact;
  }
  h1 { font-size: 18px; margin: 0 0 8px; }
  h2 { font-size: 14px; margin: 16px 0 8px; color: #1e40af; border-bottom: 1px solid #bfdbfe; padding-bottom: 4px; }
  .meta { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 8px 10px; margin-bottom: 10px; }
  .ssa-pdf-empty { color: #94a3b8; }
  .ssa-pdf-err { color: #b91c1c; }
  .print-hint {
    margin: 0 0 10px; padding: 8px 10px; background: #eff6ff; border: 1px solid #bfdbfe;
    border-radius: 6px; color: #1e3a8a; font-size: 12px;
  }
  .ssa-results { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
  .ssa-card { border: 1px solid #e2e8f0; border-radius: 6px; padding: 8px; page-break-inside: avoid; }
  .ssa-card--hit { border-color: #86efac; background: #f0fdf4; }
  .ssa-card--miss { background: #f8fafc; }
  .ssa-card-head { display: flex; justify-content: space-between; align-items: center; }
  .ssa-card-head h4 { margin: 0; font-size: 13px; }
  .ssa-badge { font-size: 11px; padding: 1px 6px; border-radius: 3px; }
  .ssa-badge--yes { background: #dcfce7; color: #166534; }
  .ssa-badge--no { background: #e2e8f0; color: #475569; }
  .ssa-card-score { font-weight: 600; margin: 4px 0; }
  .ssa-card-reason { margin: 0; color: #334155; }
  .ssa-card-links { display: none; }
  table { width: 100%; border-collapse: collapse; font-size: 11px; margin: 6px 0; }
  th, td { border: 1px solid #e2e8f0; padding: 4px 5px; text-align: left; vertical-align: top; }
  th { background: #f1f5f9; }
  .kde-levels-grid { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 8px; }
  .kde-levels-card { border: 1px solid #e2e8f0; border-radius: 6px; padding: 8px; page-break-inside: avoid; }
  .kde-levels-subtitle { margin: 12px 0 6px; font-size: 13px; color: #334155; }
  .pattern-expert-analysis { margin-top: 8px; padding: 8px; background: #f8fafc; border-radius: 6px; }
  .ms-zigzag-svg, .gann-fan-svg { max-width: 100%; }
  @media print {
    body { padding: 0; }
    .print-hint { display: none !important; }
  }
</style></head><body>
  <p class="print-hint">请在打印对话框中选择「另存为 PDF / Microsoft Print to PDF」。关闭本页不影响分析结果。</p>
  <h1>个股分析结果</h1>
  <div class="meta">${metaHtml}</div>
  <h2>策略分析</h2>
  ${strategyHtml}
  <h2>价格行为 · 波段与趋势</h2>
  ${swingHtml}
  <h2>价格行为 · 形态识别</h2>
  ${patternHtml}
  <h2>价格行为 · 阻力支撑位</h2>
  ${levelsHtml}
  <h2>江恩趋势预测</h2>
  ${gannHtml}
</body></html>`;
    },

    exportViaPrint(html, filename) {
        const w = window.open('', '_blank');
        if (!w) {
            if (window.CommonUtils) {
                CommonUtils.showToast('浏览器拦截了弹窗，请允许后重试，再点「导出 PDF」', 'warning');
            }
            return false;
        }
        w.document.open();
        w.document.write(html);
        w.document.close();
        w.document.title = filename.replace(/\.pdf$/i, '');
        const triggerPrint = () => {
            try {
                w.focus();
                w.print();
            } catch (e) {
                console.warn(e);
            }
        };
        if (w.document.fonts && w.document.fonts.ready) {
            w.document.fonts.ready.then(() => setTimeout(triggerPrint, 80)).catch(() => setTimeout(triggerPrint, 350));
        } else {
            setTimeout(triggerPrint, 350);
        }
        return true;
    },

    _beginExport(btn, busyText) {
        this.exporting = true;
        this.updateExportBtn();
        if (btn) {
            btn.disabled = true;
            btn.classList.add('ssa-exporting');
            btn.textContent = busyText || '导出中…';
        }
    },

    _endExport(btn, idleText) {
        this.exporting = false;
        if (btn) {
            btn.classList.remove('ssa-exporting');
            btn.textContent = idleText;
        }
        this.updateExportBtn();
    },

    async exportPdf() {
        if (!this.hasExportableResult()) {
            if (window.CommonUtils) CommonUtils.showToast('请先完成个股分析再导出', 'warning');
            return;
        }
        if (this.exporting) return;
        const btn = document.getElementById('ssaExportPdfBtn');
        const filename = this.pdfFilename();
        this._beginExport(btn, '导出中…');
        try {
            if (!window.StockAnalysisPdf || typeof StockAnalysisPdf.exportFromHost !== 'function') {
                throw new Error('PDF 导出模块未加载');
            }
            const saved = await StockAnalysisPdf.exportFromHost(this);
            if (window.CommonUtils) CommonUtils.showToast(`已导出 ${saved || filename}`, 'success');
        } catch (e) {
            console.warn('结构化 PDF 导出失败，回退打印', e);
            const html = this.buildPdfHtml();
            const ok = this.exportViaPrint(html, filename);
            const reason = (e && e.message) || String(e || '未知错误');
            if (window.CommonUtils) {
                if (ok) {
                    CommonUtils.showToast(`结构化导出失败（${reason}），已打开打印预览作兜底`, 'warning');
                } else {
                    CommonUtils.showToast(`导出失败：${reason}`, 'error');
                }
            }
        } finally {
            this._endExport(btn, '导出 PDF');
        }
    },

    async exportPng() {
        if (!this.hasExportableResult()) {
            if (window.CommonUtils) CommonUtils.showToast('请先完成个股分析再导出', 'warning');
            return;
        }
        if (this.exporting) return;
        const btn = document.getElementById('ssaExportPngBtn');
        const filename = this.pngFilename();
        this._beginExport(btn, '导出中…');
        try {
            if (!window.StockAnalysisPng || typeof StockAnalysisPng.exportFromHost !== 'function') {
                throw new Error('PNG 导出模块未加载');
            }
            const saved = await StockAnalysisPng.exportFromHost(this);
            if (window.CommonUtils) CommonUtils.showToast(`已导出 ${saved || filename}`, 'success');
        } catch (e) {
            console.warn('PNG 导出失败', e);
            const reason = (e && e.message) || String(e || '未知错误');
            if (window.CommonUtils) CommonUtils.showToast(`导出 PNG 失败：${reason}`, 'error');
        } finally {
            this._endExport(btn, '导出 PNG');
        }
    },

    esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    },

    escAttr(s) {
        return this.esc(s).replace(/'/g, '&#39;');
    },
};

window.StockMultiStrategy = StockMultiStrategy;
