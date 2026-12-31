/**
 * 行业 / 概念板块指数分析共享核心工厂（供 board_detail.html 独立详情页与薄代理复用）
 * 统一目录搜索、AbortController + _reqSeq 竞态保护、加载耗时反馈、PaAnalysisView/BoardFlowFocus 渲染与 PDF/PNG 导出。
 */
(function (global) {
    const SCRIPT_DEPS = [
        'js/kde_levels_tool.js',
        'js/pattern_tool.js',
        'js/market_structure_tool.js?v=20261213-smc-zone',
        'js/gann_trend_tool.js',
        'js/board_analysis_pdf.js',
        'js/index_analysis_pdf.js?v=20261119-flow',
        'js/vendor/html2canvas.min.js',
        'js/stock_analysis_png.js?v=20261231-idx-merge',
        'js/pa_analysis_view.js?v=20261116-iia',
        'js/board_flow_focus.js?v=20261119-flow2',
    ];

    function loadScript(src) {
        const path = src.split('?')[0];
        if (document.querySelector(`script[src="${src}"], script[src^="${path}?"]`)) {
            return Promise.resolve();
        }
        return new Promise((resolve, reject) => {
            const el = document.createElement('script');
            el.src = src;
            el.onload = () => resolve();
            el.onerror = () => reject(new Error('加载失败: ' + src));
            document.body.appendChild(el);
        });
    }

    function createBoardIndexController(cfg) {
        const p = cfg.prefix; // 'iia' | 'cia'
        const isConcept = cfg.kind === 'concept';
        const kindLabel = isConcept ? '概念' : '行业';
        const titleLabel = isConcept ? '概念指数分析' : '行业指数分析';
        const realtimeTitle = isConcept
            ? '刷新成分涨跌；概念无实时指数点位，不改写当日K'
            : '刷新现价与广度，不改写当日K';
        const paHint = isConcept
            ? '概念指数日线、不复权；概念板块没有实时指数行情，分析不改写当日 K。'
            : '行业指数日线、不复权；实时分析不改写当日 K。';

        function resultSectionsHtml() {
            return `
                <div id="${p}Empty" class="ssa-empty">点击「分析」查看该${kindLabel}指数的环境与价格行为</div>
                <div id="${p}ExportRoot" class="ssa-export-root" hidden>
                    <div class="ssa-meta" id="${p}Meta" hidden></div>
                    <section class="ssa-block" id="${p}MarketViewBlock" hidden>
                        <h4 class="ssa-block-title">${kindLabel}环境研判</h4>
                        <div class="ssa-block-status" id="${p}MarketViewStatus"></div>
                        <div id="${p}MarketViewHost"></div>
                    </section>
                    <section class="ssa-block" id="${p}BreadthBlock" hidden>
                        <h4 class="ssa-block-title">成分广度与领涨领跌</h4>
                        <div id="${p}BreadthHost"></div>
                    </section>
                    <section class="ssa-block" id="${p}FlowBlock" hidden>
                        <h4 class="ssa-block-title">资金与相对轮动</h4>
                        <p class="ssa-flow-hint">只描述当前板块。资金看当日主力净流入在同${kindLabel}里的名次，轮动看相对沪深300的象限和近 15 日轨迹。</p>
                        <div id="${p}FlowHost"></div>
                    </section>
                    <section class="ssa-pa-section" id="${p}PaSection" hidden>
                        <div class="ssa-pa-section__head">
                            <h4 class="ssa-pa-section__title">价格行为</h4>
                            <p class="ssa-pa-section__hint">${paHint}</p>
                        </div>
                        <section class="ssa-block ssa-block--collapsible" id="${p}SwingBlock" hidden>
                            <details class="ssa-details" open>
                                <summary class="ssa-block-title">1. 波段与趋势（含 SMC）</summary>
                                <div class="ssa-block-status" id="${p}SwingStatus"></div>
                                <div class="ssa-swing-host" id="${p}SwingHost"></div>
                            </details>
                        </section>
                        <section class="ssa-block ssa-block--collapsible" id="${p}PatternBlock" hidden>
                            <details class="ssa-details" open>
                                <summary class="ssa-block-title">2. 形态识别</summary>
                                <div class="ssa-block-status" id="${p}PatternStatus"></div>
                                <div class="ssa-pattern-host" id="${p}PatternHost"></div>
                            </details>
                        </section>
                        <section class="ssa-block" id="${p}LevelsBlock" hidden>
                            <h4 class="ssa-block-title">3. 阻力支撑位</h4>
                            <div class="ssa-block-status" id="${p}LevelsStatus"></div>
                            <div class="ssa-levels-host" id="${p}LevelsHost"></div>
                        </section>
                    </section>
                    <section class="ssa-block ssa-block--collapsible" id="${p}GannBlock" hidden>
                        <details class="ssa-details">
                            <summary class="ssa-block-title">江恩趋势预测</summary>
                            <div class="ssa-block-status" id="${p}GannStatus"></div>
                            <div class="ssa-gann-host" id="${p}GannHost"></div>
                        </details>
                    </section>
                </div>`;
        }

        return {
            API_BASE_URL: (typeof API_BASE_URL !== 'undefined' ? API_BASE_URL : ''),
            pngRootId: `${p}ExportRoot`,
            lastBundle: null,
            lastCode: '',
            lastName: '',
            _bound: false,
            _catalog: null,
            _pickedCode: '',
            _listOpen: false,
            _detailCode: '',
            _reqSeq: 0,
            _abortController: null,

            async ensureScripts() {
                for (const src of SCRIPT_DEPS) {
                    await loadScript(src);
                }
            },

            init() {
                if (this._bound) return;
                if (!document.getElementById(`${p}AnalyzeBtn`) && !document.getElementById(`${p}BoardQuery`)) return;
                this._bound = true;
                this._bindWorkbench();
                this.loadCatalog();
            },

            abortRunning() {
                this._reqSeq += 1;
                if (this._abortController) {
                    try { this._abortController.abort(); } catch (_) { /* ignore */ }
                    this._abortController = null;
                }
                this._setBusy(false);
            },

            _bindWorkbench() {
                const analyzeBtn = document.getElementById(`${p}AnalyzeBtn`);
                if (analyzeBtn && !analyzeBtn.dataset.bound) {
                    analyzeBtn.dataset.bound = '1';
                    analyzeBtn.addEventListener('click', () => this.runFromWorkbench(false));
                }
                const rtBtn = document.getElementById(`${p}RealtimeAnalyzeBtn`);
                if (rtBtn && !rtBtn.dataset.bound) {
                    rtBtn.dataset.bound = '1';
                    rtBtn.addEventListener('click', () => this.runFromWorkbench(true));
                }
                const pngBtn = document.getElementById(`${p}ExportPngBtn`);
                if (pngBtn && !pngBtn.dataset.bound) {
                    pngBtn.dataset.bound = '1';
                    pngBtn.addEventListener('click', () => this.exportPng());
                }
                const pdfBtn = document.getElementById(`${p}ExportPdfBtn`);
                if (pdfBtn && !pdfBtn.dataset.bound) {
                    pdfBtn.dataset.bound = '1';
                    pdfBtn.addEventListener('click', () => this.exportPdf());
                }
                const query = document.getElementById(`${p}BoardQuery`);
                if (query && !query.dataset.bound) {
                    query.dataset.bound = '1';
                    query.addEventListener('focus', () => {
                        this._openList();
                        this._filterCatalog(query.value);
                    });
                    query.addEventListener('input', () => {
                        this._openList();
                        this._filterCatalog(query.value);
                    });
                    query.addEventListener('keydown', (event) => this._onQueryKey(event));
                    document.addEventListener('click', (event) => {
                        const field = query.closest('.iia-board-field');
                        if (field && !field.contains(event.target)) this._closeList();
                    });
                }
            },

            async loadCatalog() {
                const pick = document.getElementById(`${p}BoardPick`);
                if (!pick) return;
                if (Array.isArray(this._catalog) && this._catalog.length) {
                    this._filterCatalog((document.getElementById(`${p}BoardQuery`) || {}).value || '');
                    return;
                }
                pick.innerHTML = `<p class="iia-board-pick__status">加载${kindLabel}列表中…</p>`;
                try {
                    const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
                    const resp = await fetchFn(
                        `${this.API_BASE_URL}${cfg.catalogEndpoint}?board_code_source=tonghuashun`
                    );
                    const payload = await resp.json().catch(() => ({}));
                    const list = Array.isArray(payload.data) ? payload.data : [];
                    this._catalog = list
                        .map((item) => ({
                            code: String(item.board_code || '').trim(),
                            name: String(item.board_name || '').trim(),
                        }))
                        .filter((item) => item.code);
                    if (!this._catalog.length) {
                        pick.innerHTML = `<p class="iia-board-pick__status">暂无${kindLabel}板块</p>`;
                        return;
                    }
                    this._filterCatalog((document.getElementById(`${p}BoardQuery`) || {}).value || '');
                } catch (e) {
                    console.error(`[${cfg.name}] loadCatalog`, e);
                    pick.innerHTML = `<p class="iia-board-pick__status">${kindLabel}列表加载失败</p>`;
                }
            },

            _openList() {
                this._listOpen = true;
                const pick = document.getElementById(`${p}BoardPick`);
                const query = document.getElementById(`${p}BoardQuery`);
                if (pick) {
                    pick.hidden = false;
                    pick.classList.add('is-open');
                }
                if (query) query.setAttribute('aria-expanded', 'true');
            },

            _closeList() {
                this._listOpen = false;
                const pick = document.getElementById(`${p}BoardPick`);
                const query = document.getElementById(`${p}BoardQuery`);
                if (pick) {
                    pick.hidden = true;
                    pick.classList.remove('is-open');
                }
                if (query) query.setAttribute('aria-expanded', 'false');
            },

            _pickedRow() {
                if (!this._pickedCode || !Array.isArray(this._catalog)) return null;
                return this._catalog.find((row) => row.code === this._pickedCode) || null;
            },

            _showChosen(text, isError) {
                const el = document.getElementById(`${p}BoardChosen`);
                if (!el) return;
                if (!text) {
                    el.hidden = true;
                    el.textContent = '';
                    el.classList.remove('is-error');
                    return;
                }
                el.hidden = false;
                el.textContent = text;
                el.classList.toggle('is-error', !!isError);
            },

            _syncChosen() {
                const row = this._pickedRow();
                if (!row) {
                    this._showChosen('');
                    return;
                }
                this._showChosen(`已选 ${row.name || row.code} ${row.code}`);
            },

            _choose(code) {
                const row = (this._catalog || []).find((item) => item.code === code);
                if (!row) return;
                this._pickedCode = row.code;
                const query = document.getElementById(`${p}BoardQuery`);
                if (query) query.value = row.name || row.code;
                this._syncChosen();
                this._closeList();
            },

            _onQueryKey(event) {
                if (event.key === 'Escape') {
                    this._closeList();
                    return;
                }
                if (event.key !== 'Enter') return;
                event.preventDefault();
                const pick = document.getElementById(`${p}BoardPick`);
                const first = pick && pick.querySelector('.iia-board-pick__item');
                if (first) this._choose(first.getAttribute('data-code') || '');
            },

            _filterCatalog(raw) {
                const pick = document.getElementById(`${p}BoardPick`);
                if (!pick || !Array.isArray(this._catalog)) return;
                const q = String(raw || '').trim().toLowerCase();
                const rows = this._catalog
                    .filter((row) => {
                        if (!q) return true;
                        return row.name.toLowerCase().indexOf(q) >= 0 || row.code.toLowerCase().indexOf(q) >= 0;
                    })
                    .slice(0, 80);
                const exact = q
                    ? this._catalog.find((row) => row.code.toLowerCase() === q || row.name.toLowerCase() === q)
                    : null;
                if (exact) this._pickedCode = exact.code;
                else if (this._pickedCode) {
                    const current = this._pickedRow();
                    const name = current ? String(current.name || '').toLowerCase() : '';
                    const code = current ? String(current.code || '').toLowerCase() : '';
                    if (q !== name && q !== code) this._pickedCode = '';
                }
                this._syncChosen();
                const query = document.getElementById(`${p}BoardQuery`);
                if (this._listOpen) {
                    pick.hidden = false;
                    pick.classList.add('is-open');
                    if (query) query.setAttribute('aria-expanded', 'true');
                }
                if (!rows.length) {
                    pick.innerHTML = `<p class="iia-board-pick__status">无匹配${kindLabel}</p>`;
                    return;
                }
                pick.innerHTML = rows
                    .map((row) => {
                        const selected = row.code === this._pickedCode ? ' is-selected' : '';
                        const label = `${row.name || row.code} ${row.code}`;
                        return `<button type="button" class="iia-board-pick__item${selected}" role="option" data-code="${this._esc(row.code)}" aria-selected="${selected ? 'true' : 'false'}">${this._esc(label)}</button>`;
                    })
                    .join('');
                if (!pick.dataset.bound) {
                    pick.dataset.bound = '1';
                    pick.addEventListener('mousedown', (event) => event.preventDefault());
                    pick.addEventListener('click', (event) => {
                        const btn = event.target && event.target.closest
                            ? event.target.closest('.iia-board-pick__item')
                            : null;
                        if (!btn) return;
                        this._choose(btn.getAttribute('data-code') || '');
                    });
                }
            },

            selectedCode() {
                if (this._detailCode) return this._detailCode;
                return String(this._pickedCode || '').trim();
            },

            async runFromWorkbench(useRealtime) {
                const code = this.selectedCode();
                if (!code) {
                    if (typeof CommonUtils !== 'undefined' && CommonUtils.showToast) {
                        CommonUtils.showToast(`请先从列表点选${kindLabel}板块`, 'warning');
                    }
                    return;
                }
                const dateEl = document.getElementById(`${p}TradeDate`);
                const date = dateEl && dateEl.value ? dateEl.value : '';
                await this.run({ code, date, useRealtime });
            },

            async run(opts) {
                const options = opts || {};
                const code = String(options.code || '').trim();
                if (!code) return;
                this.abortRunning();
                const seq = this._reqSeq;
                const ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
                this._abortController = ctrl;
                const picked = this._pickedRow();
                const busyName = (picked && (picked.name || picked.code)) || this.lastName || code;
                this._closeList();
                this._setBusy(true, busyName);
                try {
                    await this.ensureScripts();
                    if (seq !== this._reqSeq) return;
                    const data = await this.fetchBundle(code, {
                        ...options,
                        signal: ctrl ? ctrl.signal : undefined,
                    });
                    if (seq !== this._reqSeq) return;
                    this.lastBundle = data;
                    this.lastCode = (data.index && data.index.code) || code;
                    this.lastName = (data.index && data.index.name) || '';
                    this.render(data);
                    this._enableExport(true);
                    if (typeof CommonUtils !== 'undefined' && CommonUtils.showToast) {
                        CommonUtils.showToast(`${this.lastName || this.lastCode} 分析完成`, 'success');
                    }
                } catch (e) {
                    if (e && e.name === 'AbortError') return;
                    if (seq !== this._reqSeq) return;
                    console.error(`[${cfg.name}]`, e);
                    if (typeof CommonUtils !== 'undefined' && CommonUtils.showToast) {
                        CommonUtils.showToast(e.message || '分析失败，请稍后重试', 'error');
                    }
                    this._enableExport(false);
                } finally {
                    if (seq === this._reqSeq) {
                        this._abortController = null;
                        this._setBusy(false);
                    }
                }
            },

            async fetchBundle(code, opts) {
                const options = opts || {};
                const q = new URLSearchParams({ board_code: code });
                if (options.date && !options.useRealtime) q.set('date', String(options.date).slice(0, 10));
                if (options.useRealtime) q.set('use_realtime', 'true');
                const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
                const fetchOpts = options.signal ? { signal: options.signal } : undefined;
                const resp = await fetchFn(
                    `${this.API_BASE_URL}${cfg.bundleEndpoint}?${q.toString()}`,
                    fetchOpts
                );
                const payload = await resp.json().catch(() => ({}));
                if (!resp.ok || !payload.success) {
                    throw new Error(payload.message || payload.detail || `分析失败 ${resp.status}`);
                }
                return payload.data || {};
            },

            render(data) {
                if (!global.PaAnalysisView) return;
                PaAnalysisView.render(data, {
                    prefix: p,
                    showSectorContrib: false,
                    assetType: cfg.assetType,
                    patternMetaLabel: `${kindLabel}指数`,
                    emptyBreadthText: `库内暂无该${kindLabel}成分，广度从略；价格行为仍可用。`,
                });
                if (global.BoardFlowFocus) BoardFlowFocus.render(data, p);
            },

            detailSectionHtml() {
                return `
                <div class="sector-detail-section" id="${p}DetailSection">
                    <div class="sector-detail-section-head">
                        <h3>${titleLabel}</h3>
                        <div class="sector-detail-actions">
                            <button type="button" class="btn btn-primary" id="${p}AnalyzeBtn">分析</button>
                            <button type="button" class="btn btn-secondary" id="${p}RealtimeAnalyzeBtn" title="${realtimeTitle}">实时分析</button>
                            <button type="button" class="btn btn-secondary" id="${p}ExportPdfBtn" disabled>导出 PDF</button>
                            <button type="button" class="btn btn-secondary" id="${p}ExportPngBtn" disabled>导出 PNG</button>
                        </div>
                    </div>
                    ${resultSectionsHtml()}
                </div>`;
            },

            mountDetail(opts) {
                const options = opts || {};
                this._detailCode = String(options.code || '').trim();
                this._bound = false;
                this._bindWorkbench();
                this._bound = true;
                if (options.auto && this._detailCode) {
                    const dateEl = document.getElementById(`${p}TradeDate`);
                    this.run({
                        code: this._detailCode,
                        date: dateEl && dateEl.value ? dateEl.value : '',
                        useRealtime: false,
                    });
                }
            },

            hasExportableResult() {
                return !!(this.lastBundle && this.lastCode);
            },

            pngFilename() {
                const d = (this.lastBundle && this.lastBundle.trade_date) || '';
                return `${titleLabel}_${this.lastCode || 'board'}_${d || 'latest'}.png`;
            },

            pdfFilename() {
                const d = (this.lastBundle && this.lastBundle.trade_date) || '';
                return `${titleLabel}_${this.lastCode || 'board'}_${d || 'latest'}.pdf`;
            },

            async exportPng() {
                if (!this.hasExportableResult()) {
                    if (typeof CommonUtils !== 'undefined') CommonUtils.showToast('请先完成分析再导出', 'warning');
                    return;
                }
                await this.ensureScripts();
                if (typeof StockAnalysisPng === 'undefined' || typeof StockAnalysisPng.exportFromHost !== 'function') {
                    if (typeof CommonUtils !== 'undefined') CommonUtils.showToast('PNG 导出组件未加载', 'error');
                    return;
                }
                try {
                    const name = await StockAnalysisPng.exportFromHost({
                        pngRootId: `${p}ExportRoot`,
                        hasExportableResult: () => this.hasExportableResult(),
                        pngFilename: () => this.pngFilename(),
                    });
                    if (typeof CommonUtils !== 'undefined') CommonUtils.showToast(`已导出 ${name}`, 'success');
                } catch (e) {
                    console.error(e);
                    if (typeof CommonUtils !== 'undefined') CommonUtils.showToast(e.message || 'PNG 导出失败', 'error');
                }
            },

            async exportPdf() {
                if (!this.hasExportableResult()) {
                    if (typeof CommonUtils !== 'undefined') CommonUtils.showToast('请先完成分析再导出', 'warning');
                    return;
                }
                await this.ensureScripts();
                if (typeof IndexAnalysisPdf === 'undefined' || typeof IndexAnalysisPdf.exportFromHost !== 'function') {
                    if (typeof CommonUtils !== 'undefined') CommonUtils.showToast('PDF 导出组件未加载，请刷新页面', 'error');
                    return;
                }
                try {
                    const name = await IndexAnalysisPdf.exportFromHost(this);
                    if (typeof CommonUtils !== 'undefined') CommonUtils.showToast(`已导出 ${name}`, 'success');
                } catch (e) {
                    console.error(e);
                    if (typeof CommonUtils !== 'undefined') CommonUtils.showToast(e.message || 'PDF 导出失败', 'error');
                }
            },

            _setBusy(busy, name) {
                const analyze = document.getElementById(`${p}AnalyzeBtn`);
                const realtime = document.getElementById(`${p}RealtimeAnalyzeBtn`);
                if (analyze) {
                    analyze.disabled = !!busy;
                    analyze.textContent = busy ? '分析中…' : '分析';
                }
                if (realtime) {
                    realtime.disabled = !!busy;
                    realtime.textContent = busy ? '分析中…' : '实时分析';
                }
                const status = document.getElementById(`${p}AnalyzeStatus`);
                if (status) {
                    status.hidden = !busy;
                    status.textContent = busy ? `正在分析${name ? ' ' + name : ''}…` : '';
                }
            },

            _enableExport(on) {
                [`${p}ExportPngBtn`, `${p}ExportPdfBtn`].forEach((id) => {
                    const btn = document.getElementById(id);
                    if (btn) btn.disabled = !on;
                });
            },

            _esc(s) {
                return String(s == null ? '' : s)
                    .replace(/&/g, '&amp;')
                    .replace(/</g, '&lt;')
                    .replace(/>/g, '&gt;')
                    .replace(/"/g, '&quot;');
            },
        };
    }

    global.BoardIndexCore = {
        createBoardIndexController,
        SCRIPT_DEPS,
    };
})(typeof window !== 'undefined' ? window : globalThis);
