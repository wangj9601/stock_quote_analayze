/**
 * 分析频道 · 指数结构分析统一工作台（大盘宽基 / 行业指数 / 概念指数 三合一）
 * - 单套 idx* 结果区，复用 PaAnalysisView 与 BoardFlowFocus
 * - 三维度独立权限隔离与单边自动锁定、独立内存结果缓存秒切、AbortController + 计时反馈
 * - 8 只核心宽基快选、行业/概念走强优先排序、分析后一键「去板块分析 →」与「打开详情页 ↗」
 */
(function (global) {
    const QUICK_INDICES = [
        { code: '000001', name: '上证指数' },
        { code: '399001', name: '深证成指' },
        { code: '399006', name: '创业板指' },
        { code: '000300', name: '沪深300' },
        { code: '000016', name: '上证50' },
        { code: '000905', name: '中证500' },
        { code: '000852', name: '中证1000' },
        { code: '000688', name: '科创50' },
    ];

    const KIND_META = {
        market: {
            kind: 'market',
            label: '大盘宽基',
            title: '指数分析',
            permTab: 'channel.analyze.tab.index',
            permBtn: 'channel.analyze.tab.index.btn.analyze',
            bundleEndpoint: '/api/analysis/index-analysis-bundle',
            codeParam: 'code',
            assetType: 'index',
            patternMetaLabel: '指数',
            showSectorContrib: true,
            showFlow: false,
            desc: '针对上证、深成、创业板、沪深300、中证500/1000、科创50 等宽基指数，一次给出<strong>环境研判</strong>、<strong>成分广度与行业贡献（近似）</strong>与<strong>价格行为</strong>（波段 → 形态 → 关位 → 江恩）。实时分析叠加最新指数现价重算当日 K。',
            realtimeTitle: '叠加最新指数现价后重算当日 K',
            emptyText: '点选上方常用宽基指数，或输入 6 位代码后点击「分析」',
            marketViewTitle: '指数环境研判',
            breadthTitle: '成分广度与行业贡献（近似）',
            flowHint: '',
            paHint: '阅读顺序：波段定方向 → 形态看短线结构 → 关位定攻防；指数日线、不复权；实时分析会叠加现价重算当日 K。',
            emptyBreadthText: '',
        },
        industry: {
            kind: 'industry',
            label: '行业指数',
            title: '行业指数分析',
            permTab: 'channel.analyze.tab.industry_index',
            permBtn: 'channel.analyze.tab.industry_index.btn.analyze',
            catalogEndpoint: '/api/market/industry_board/list',
            bundleEndpoint: '/api/analysis/industry-index-analysis-bundle',
            codeParam: 'board_code',
            assetType: 'industry_index',
            patternMetaLabel: '行业指数',
            showSectorContrib: false,
            showFlow: true,
            desc: '针对同花顺行业板块指数，一次给出<strong>行业环境研判</strong>、<strong>资金与相对轮动</strong>与<strong>价格行为</strong>（波段 → 形态 → 关位 → 江恩）。实时分析只刷新现价和广度锚点，不改写当日 K（行业实时行情没有开高低）。',
            realtimeTitle: '刷新现价与广度，不改写当日 K',
            emptyText: '从下方行业列表点选板块后点击「分析」',
            marketViewTitle: '行业环境研判',
            breadthTitle: '成分广度与领涨领跌',
            flowHint: '只描述当前板块。资金看当日主力净流入在同行业里的名次，轮动看相对沪深300的象限和近 15 日轨迹。',
            paHint: '阅读顺序：波段定方向 → 形态看短线结构 → 关位定攻防。行业指数日线、不复权；实时分析不改写当日 K。',
            emptyBreadthText: '库内暂无该行业成分，广度从略；价格行为仍可用。',
        },
        concept: {
            kind: 'concept',
            label: '概念指数',
            title: '概念指数分析',
            permTab: 'channel.analyze.tab.concept_index',
            permBtn: 'channel.analyze.tab.concept_index.btn.analyze',
            catalogEndpoint: '/api/market/concept_board/list',
            bundleEndpoint: '/api/analysis/concept-index-analysis-bundle',
            codeParam: 'board_code',
            assetType: 'concept_index',
            patternMetaLabel: '概念指数',
            showSectorContrib: false,
            showFlow: true,
            desc: '针对同花顺概念板块指数，一次给出<strong>概念环境研判</strong>、<strong>资金与相对轮动</strong>与<strong>价格行为</strong>（波段 → 形态 → 关位 → 江恩）。概念板块没有实时指数行情，点位用最后一根已收盘日 K，分析不改写当日 K。',
            realtimeTitle: '刷新成分涨跌；概念无实时指数点位，不改写当日 K',
            emptyText: '从下方概念列表点选板块后点击「分析」',
            marketViewTitle: '概念环境研判',
            breadthTitle: '成分广度与领涨领跌',
            flowHint: '只描述当前板块。资金看当日主力净流入在同概念里的名次，轮动看相对沪深300的象限和近 15 日轨迹。',
            paHint: '阅读顺序：波段定方向 → 形态看短线结构 → 关位定攻防。概念指数日线、不复权；概念板块没有实时指数行情，分析不改写当日 K。',
            emptyBreadthText: '库内暂无该概念成分，广度从略；价格行为仍可用。',
        },
    };

    const IndexWorkspace = {
        API_BASE_URL: (typeof API_BASE_URL !== 'undefined' ? API_BASE_URL : ''),
        PREFS_KEY: 'idx_ws_prefs_v1',
        QUICK_INDICES,
        KIND_META,
        pngRootId: 'idxExportRoot',

        kind: 'market', // 'market' | 'industry' | 'concept'
        lastBundle: null,
        lastCode: '',
        lastName: '',
        _initialized: false,
        _listOpen: false,
        _searchTimer: null,
        _elapsedTimer: null,
        _reqSeq: 0,
        _abortController: null,
        _catalogs: { industry: null, concept: null },
        stateByKind: {
            market: { code: '000001', name: '上证指数', date: '', bundle: null, useRealtime: false },
            industry: { code: '', name: '', date: '', bundle: null, useRealtime: false },
            concept: { code: '', name: '', date: '', bundle: null, useRealtime: false },
        },

        /* ---------- 纯函数（供单测断言） ---------- */

        resolveAllowedKind(opts) {
            const o = opts || {};
            const avail = [];
            if (o.canMarket !== false) avail.push('market');
            if (o.canIndustry !== false) avail.push('industry');
            if (o.canConcept !== false) avail.push('concept');
            if (!avail.length) return 'market';
            const pref = String(o.preferred || '').trim().toLowerCase();
            if (avail.includes(pref)) return pref;
            return avail[0];
        },

        sortBoardCatalog(list) {
            const rankEnv = (r) => {
                const env = String((r && r.board_env) || '').toLowerCase();
                const lbl = String((r && r.board_env_label) || '');
                if (env === 'strong' || lbl === '走强') return 0;
                if (env === 'neutral' || lbl === '正常') return 1;
                if (env === 'weak' || lbl === '走弱') return 2;
                return 3;
            };
            return (list || []).slice().sort((a, b) => {
                const ea = rankEnv(a);
                const eb = rankEnv(b);
                if (ea !== eb) return ea - eb;
                const ca = a && a.change_percent != null && Number.isFinite(Number(a.change_percent))
                    ? Number(a.change_percent)
                    : -999;
                const cb = b && b.change_percent != null && Number.isFinite(Number(b.change_percent))
                    ? Number(b.change_percent)
                    : -999;
                if (cb !== ca) return cb - ca;
                return String((a && a.code) || '').localeCompare(String((b && b.code) || ''));
            });
        },

        /* ---------- 权限辅助 ---------- */

        hasPerm(code) {
            if (!code) return true;
            try {
                if (global.PermissionEngine && typeof PermissionEngine.has === 'function') {
                    if (PermissionEngine._initialized || (PermissionEngine.permissions && PermissionEngine.permissions.size > 0)) {
                        return !!PermissionEngine.has(code);
                    }
                }
            } catch (_) { /* ignore */ }
            return true;
        },

        canUseKind(k) {
            const m = KIND_META[k];
            return m ? this.hasPerm(m.permTab) : false;
        },

        canAnalyzeCurrentKind() {
            const m = KIND_META[this.kind] || KIND_META.market;
            return this.hasPerm(m.permBtn);
        },

        /* ---------- 初始化与偏好 ---------- */

        loadPrefs() {
            try {
                const raw = localStorage.getItem(this.PREFS_KEY);
                if (!raw) return {};
                const p = JSON.parse(raw);
                if (!p || typeof p !== 'object') return {};
                if (p.marketCode) this.stateByKind.market.code = String(p.marketCode);
                if (p.industryCode) {
                    this.stateByKind.industry.code = String(p.industryCode);
                    this.stateByKind.industry.name = String(p.industryName || '');
                }
                if (p.conceptCode) {
                    this.stateByKind.concept.code = String(p.conceptCode);
                    this.stateByKind.concept.name = String(p.conceptName || '');
                }
                return p;
            } catch (_) {
                return {};
            }
        },

        savePrefs() {
            try {
                localStorage.setItem(
                    this.PREFS_KEY,
                    JSON.stringify({
                        kind: this.kind,
                        marketCode: this.stateByKind.market.code || '',
                        industryCode: this.stateByKind.industry.code || '',
                        industryName: this.stateByKind.industry.name || '',
                        conceptCode: this.stateByKind.concept.code || '',
                        conceptName: this.stateByKind.concept.name || '',
                    })
                );
            } catch (_) { /* ignore */ }
        },

        init(opts) {
            const o = opts || {};
            if (this._initialized) {
                if (o.kind) this.switchKind(o.kind, { silent: true });
                return;
            }
            this._initialized = true;
            const prefs = this.loadPrefs();
            this.bindEvents();
            let preferred = o.kind || '';
            if (!preferred) {
                try {
                    const params = new URLSearchParams(global.location.search || '');
                    const tab = (params.get('tab') || '').trim();
                    const kp = (params.get('kind') || '').trim().toLowerCase();
                    if (tab === 'industry-index-ai' || kp === 'industry') preferred = 'industry';
                    else if (tab === 'concept-index-ai' || kp === 'concept') preferred = 'concept';
                    else if (kp === 'market' || kp === 'index') preferred = 'market';
                } catch (_) { /* ignore */ }
            }
            const resolved = this.resolveAllowedKind({
                canMarket: this.canUseKind('market'),
                canIndustry: this.canUseKind('industry'),
                canConcept: this.canUseKind('concept'),
                preferred: preferred || prefs.kind || 'market',
            });
            this.switchKind(resolved, { savePref: false, silent: true });
        },

        onPermissionsApplied() {
            if (!this._initialized) return;
            const resolved = this.resolveAllowedKind({
                canMarket: this.canUseKind('market'),
                canIndustry: this.canUseKind('industry'),
                canConcept: this.canUseKind('concept'),
                preferred: this.kind,
            });
            if (resolved !== this.kind) {
                this.switchKind(resolved, { savePref: false, silent: true });
            } else {
                this.syncActionButtons();
            }
        },

        /* ---------- 维度切换与缓存回显 ---------- */

        abortRunning() {
            this._reqSeq += 1;
            if (this._abortController) {
                try { this._abortController.abort(); } catch (_) { /* ignore */ }
                this._abortController = null;
            }
            this.stopElapsedTimer();
            this._setBusy(false);
        },

        switchKind(targetKind, opts) {
            const o = opts || {};
            const wanted = KIND_META[targetKind] ? targetKind : 'market';
            const next = this.resolveAllowedKind({
                canMarket: this.canUseKind('market'),
                canIndustry: this.canUseKind('industry'),
                canConcept: this.canUseKind('concept'),
                preferred: wanted,
            });
            if (next !== wanted && !o.silent && typeof CommonUtils !== 'undefined') {
                CommonUtils.showToast('当前账号无该指数维度权限', 'warning');
            }

            if (this.kind !== next) {
                // 保存当前日期输入到原维度状态并中止在途请求
                const dateEl = document.getElementById('idxTradeDate');
                if (dateEl && this.stateByKind[this.kind]) {
                    this.stateByKind[this.kind].date = dateEl.value || '';
                }
                this.abortRunning();
            }

            this.kind = next;
            if (o.savePref !== false) this.savePrefs();

            // 更新维度分段按钮高亮
            document.querySelectorAll('.iw-kind-btn[data-iw-kind]').forEach((btn) => {
                const on = btn.getAttribute('data-iw-kind') === next;
                btn.classList.toggle('active', on);
                btn.setAttribute('aria-pressed', on ? 'true' : 'false');
            });

            const meta = KIND_META[next];
            const descEl = document.getElementById('idxWorkbenchDesc');
            if (descEl) descEl.innerHTML = meta.desc;

            const isMarket = next === 'market';
            const quickRow = document.getElementById('idxQuickRow');
            const marketField = document.getElementById('idxMarketField');
            const boardField = document.getElementById('idxBoardField');
            if (quickRow) quickRow.hidden = !isMarket;
            if (marketField) marketField.hidden = !isMarket;
            if (boardField) boardField.hidden = isMarket;

            const boardLabel = document.getElementById('idxBoardLabel');
            if (boardLabel) boardLabel.textContent = next === 'concept' ? '概念板块' : '行业板块';

            const rtBtn = document.getElementById('idxRealtimeAnalyzeBtn');
            if (rtBtn) rtBtn.title = meta.realtimeTitle;

            const mvTitle = document.getElementById('idxMarketViewTitle');
            if (mvTitle) mvTitle.textContent = meta.marketViewTitle;
            const brTitle = document.getElementById('idxBreadthTitle');
            if (brTitle) brTitle.textContent = meta.breadthTitle;
            const flowHint = document.getElementById('idxFlowHint');
            if (flowHint) flowHint.textContent = meta.flowHint;
            const paHint = document.getElementById('idxPaHint');
            if (paHint) paHint.textContent = meta.paHint;

            // 回填当前维度的输入值
            const st = this.stateByKind[next];
            const dateEl = document.getElementById('idxTradeDate');
            if (dateEl) dateEl.value = st.date || '';

            if (isMarket) {
                const codeEl = document.getElementById('idxMarketCode');
                if (codeEl) codeEl.value = st.code || '000001';
            } else {
                const qEl = document.getElementById('idxBoardQuery');
                if (qEl) qEl.value = st.name || st.code || '';
                this._closeList();
                this._syncChosen();
                this.loadBoardCatalog(next);
            }

            this.syncActionButtons();

            // 命中当前维度内存缓存则秒切回显，否则展示空态提示
            if (st.bundle) {
                this.lastBundle = st.bundle;
                this.lastCode = (st.bundle.index && st.bundle.index.code) || st.code;
                this.lastName = (st.bundle.index && st.bundle.index.name) || st.name;
                this.renderBundle(next, st.bundle);
                this._enableExport(true);
                this.syncQuickLinks();
            } else {
                this.lastBundle = null;
                this.lastCode = '';
                this.lastName = '';
                this.showEmptyState(meta.emptyText);
                this._enableExport(false);
                this.syncQuickLinks();
            }
        },

        syncActionButtons() {
            const canRun = this.canAnalyzeCurrentKind();
            ['idxAnalyzeBtn', 'idxRealtimeAnalyzeBtn', 'idxExportPdfBtn', 'idxExportPngBtn'].forEach((id) => {
                const el = document.getElementById(id);
                if (el) el.hidden = !canRun;
            });
        },

        showEmptyState(msg) {
            const empty = document.getElementById('idxEmpty');
            const root = document.getElementById('idxExportRoot');
            if (empty) {
                empty.hidden = false;
                empty.textContent = msg || KIND_META[this.kind].emptyText;
            }
            if (root) root.hidden = true;
        },

        /* ---------- 目录加载与搜索（走强优先 + 涨跌幅排序） ---------- */

        async loadBoardCatalog(kind) {
            if (kind !== 'industry' && kind !== 'concept') return;
            const pick = document.getElementById('idxBoardPick');
            if (Array.isArray(this._catalogs[kind]) && this._catalogs[kind].length) {
                this._syncChosen();
                return;
            }
            if (pick) pick.innerHTML = `<p class="iia-board-pick__status">加载${kind === 'concept' ? '概念' : '行业'}列表中…</p>`;
            try {
                const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
                const resp = await fetchFn(
                    `${this.API_BASE_URL}${KIND_META[kind].catalogEndpoint}?board_code_source=tonghuashun`
                );
                const payload = await resp.json().catch(() => ({}));
                const list = Array.isArray(payload.data) ? payload.data : [];
                const mapped = list
                    .map((item) => ({
                        code: String(item.board_code || '').trim(),
                        name: String(item.board_name || '').trim(),
                        board_env: item.board_env || '',
                        board_env_label: item.board_env_label || '',
                        change_percent: item.change_percent,
                    }))
                    .filter((item) => item.code);
                this._catalogs[kind] = this.sortBoardCatalog(mapped);
                if (this.kind === kind) {
                    this._syncChosen();
                    if (this._listOpen) {
                        this._filterCatalog((document.getElementById('idxBoardQuery') || {}).value || '');
                    }
                }
            } catch (e) {
                console.error('[IndexWorkspace] loadBoardCatalog', e);
                if (pick && this.kind === kind) {
                    pick.innerHTML = '<p class="iia-board-pick__status">板块列表加载失败</p>';
                }
            }
        },

        _openList() {
            this._listOpen = true;
            const pick = document.getElementById('idxBoardPick');
            const qEl = document.getElementById('idxBoardQuery');
            if (pick) {
                pick.hidden = false;
                pick.classList.add('is-open');
            }
            if (qEl) qEl.setAttribute('aria-expanded', 'true');
        },

        _closeList() {
            this._listOpen = false;
            const pick = document.getElementById('idxBoardPick');
            const qEl = document.getElementById('idxBoardQuery');
            if (pick) {
                pick.hidden = true;
                pick.classList.remove('is-open');
            }
            if (qEl) qEl.setAttribute('aria-expanded', 'false');
        },

        _currentCatalog() {
            return (this.kind === 'industry' || this.kind === 'concept')
                ? (this._catalogs[this.kind] || [])
                : [];
        },

        _syncChosen() {
            const el = document.getElementById('idxBoardChosen');
            if (!el) return;
            const st = this.stateByKind[this.kind];
            if (!st || !st.code) {
                el.hidden = true;
                el.textContent = '';
                return;
            }
            const found = this._currentCatalog().find((r) => r.code === st.code);
            const name = (found && found.name) || st.name || st.code;
            st.name = name;
            el.hidden = false;
            el.textContent = `已选 ${name} ${st.code}`;
        },

        _chooseBoard(code) {
            const row = this._currentCatalog().find((r) => r.code === code);
            if (!row) return;
            const st = this.stateByKind[this.kind];
            st.code = row.code;
            st.name = row.name || row.code;
            const qEl = document.getElementById('idxBoardQuery');
            if (qEl) qEl.value = st.name;
            this._syncChosen();
            this._closeList();
            this.savePrefs();
        },

        _filterCatalog(raw) {
            const pick = document.getElementById('idxBoardPick');
            if (!pick) return;
            const list = this._currentCatalog();
            if (!list.length) {
                pick.innerHTML = '<p class="iia-board-pick__status">加载列表中或暂无数据…</p>';
                return;
            }
            const q = String(raw || '').trim().toLowerCase();
            const rows = list
                .filter((row) => !q || row.name.toLowerCase().includes(q) || row.code.toLowerCase().includes(q))
                .slice(0, 80);
            const st = this.stateByKind[this.kind];
            const exact = q
                ? list.find((row) => row.code.toLowerCase() === q || row.name.toLowerCase() === q)
                : null;
            if (exact) {
                st.code = exact.code;
                st.name = exact.name || exact.code;
            } else if (st.code) {
                const nm = String(st.name || '').toLowerCase();
                const cd = String(st.code || '').toLowerCase();
                if (q && q !== nm && q !== cd) {
                    st.code = '';
                    st.name = '';
                }
            }
            this._syncChosen();
            if (!rows.length) {
                pick.innerHTML = '<p class="iia-board-pick__status">无匹配板块</p>';
                return;
            }
            pick.innerHTML = rows
                .map((row) => {
                    const selected = row.code === st.code ? ' is-selected' : '';
                    const envCls =
                        row.board_env === 'strong' || row.board_env_label === '走强'
                            ? ' iw-env--strong'
                            : row.board_env === 'weak' || row.board_env_label === '走弱'
                              ? ' iw-env--weak'
                              : '';
                    const envTag = row.board_env_label
                        ? `<span class="iw-env-tag${envCls}">${this._esc(row.board_env_label)}</span>`
                        : '';
                    const pct =
                        row.change_percent != null && Number.isFinite(Number(row.change_percent))
                            ? `<span class="iw-pick-pct ${Number(row.change_percent) >= 0 ? 'positive' : 'negative'}">${Number(row.change_percent) > 0 ? '+' : ''}${Number(row.change_percent).toFixed(2)}%</span>`
                            : '';
                    return `<button type="button" class="iia-board-pick__item iw-pick-item${selected}" role="option" data-code="${this._esc(row.code)}" aria-selected="${selected ? 'true' : 'false'}">` +
                        `<span class="iw-pick-main">${this._esc(row.name || row.code)} <small>${this._esc(row.code)}</small></span>` +
                        `<span class="iw-pick-right">${envTag}${pct}</span>` +
                        `</button>`;
                })
                .join('');
        },

        /* ---------- 执行分析与渲染 ---------- */

        startElapsedTimer(label) {
            this.stopElapsedTimer();
            const started = performance.now();
            const paint = () => {
                const sec = ((performance.now() - started) / 1000).toFixed(1);
                const status = document.getElementById('idxAnalyzeStatus');
                if (status) {
                    status.hidden = false;
                    status.textContent = `正在分析 ${label}… 已用时 ${sec} 秒`;
                }
            };
            paint();
            this._elapsedTimer = setInterval(paint, 500);
        },

        stopElapsedTimer() {
            if (this._elapsedTimer) {
                clearInterval(this._elapsedTimer);
                this._elapsedTimer = null;
            }
        },

        async runCurrent(useRealtime) {
            const k = this.kind;
            const meta = KIND_META[k];
            if (!meta) return;
            const st = this.stateByKind[k];
            let code = '';
            let label = '';
            if (k === 'market') {
                const codeEl = document.getElementById('idxMarketCode');
                code = ((codeEl && codeEl.value) || '').trim();
                if (!code) {
                    if (typeof CommonUtils !== 'undefined') CommonUtils.showToast('请先选择常用宽基，或输入 6 位指数代码', 'warning');
                    return;
                }
                st.code = code;
                const q = QUICK_INDICES.find((x) => x.code === code);
                label = (q && q.name) || code;
            } else {
                code = String(st.code || '').trim();
                if (!code) {
                    if (typeof CommonUtils !== 'undefined') CommonUtils.showToast(`请先从列表点选${k === 'concept' ? '概念' : '行业'}板块`, 'warning');
                    return;
                }
                label = st.name || code;
            }

            const dateEl = document.getElementById('idxTradeDate');
            const date = dateEl && dateEl.value ? dateEl.value : '';
            st.date = date;
            this.savePrefs();

            this.abortRunning();
            const seq = this._reqSeq;
            const ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
            this._abortController = ctrl;
            this._setBusy(true);
            this.startElapsedTimer(label);

            try {
                const q = new URLSearchParams();
                q.set(meta.codeParam, code);
                if (date && !useRealtime) q.set('date', String(date).slice(0, 10));
                if (useRealtime) q.set('use_realtime', 'true');
                const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
                const resp = await fetchFn(
                    `${this.API_BASE_URL}${meta.bundleEndpoint}?${q.toString()}`,
                    ctrl ? { signal: ctrl.signal } : undefined
                );
                if (seq !== this._reqSeq) return;
                const payload = await resp.json().catch(() => ({}));
                if (seq !== this._reqSeq) return;
                if (!resp.ok || !payload.success) {
                    throw new Error(payload.message || payload.detail || `分析失败 ${resp.status}`);
                }
                const data = payload.data || {};
                st.bundle = data;
                st.useRealtime = !!useRealtime;
                st.code = (data.index && data.index.code) || code;
                st.name = (data.index && data.index.name) || label;
                this.lastBundle = data;
                this.lastCode = st.code;
                this.lastName = st.name;
                this.renderBundle(k, data);
                this._enableExport(true);
                this.syncQuickLinks();
                this.savePrefs();
                if (typeof CommonUtils !== 'undefined') {
                    CommonUtils.showToast(`${this.lastName || this.lastCode} 分析完成`, 'success');
                }
            } catch (e) {
                if (e && e.name === 'AbortError') return;
                if (seq !== this._reqSeq) return;
                console.error('[IndexWorkspace]', e);
                if (typeof CommonUtils !== 'undefined') {
                    CommonUtils.showToast(e.message || '分析失败，请稍后重试', 'error');
                }
                this._enableExport(false);
            } finally {
                if (seq === this._reqSeq) {
                    this._abortController = null;
                    this.stopElapsedTimer();
                    this._setBusy(false);
                }
            }
        },

        renderBundle(kind, data) {
            const meta = KIND_META[kind] || KIND_META.market;
            if (!global.PaAnalysisView) {
                console.error('[IndexWorkspace] PaAnalysisView 未加载');
                return;
            }
            PaAnalysisView.render(data, {
                prefix: 'idx',
                showSectorContrib: meta.showSectorContrib,
                assetType: meta.assetType,
                patternMetaLabel: meta.patternMetaLabel,
                emptyBreadthText: meta.emptyBreadthText || undefined,
            });
            const flowBlock = document.getElementById('idxFlowBlock');
            if (meta.showFlow && global.BoardFlowFocus) {
                BoardFlowFocus.render(data, 'idx');
            } else if (flowBlock) {
                flowBlock.hidden = true;
            }
        },

        /* ---------- Q4：快捷联动（去板块分析 / 打开详情页） ---------- */

        syncQuickLinks() {
            const bar = document.getElementById('idxQuickLinks');
            const toBoardBtn = document.getElementById('idxGoBoardAnalysisLink');
            const toDetailBtn = document.getElementById('idxGoDetailLink');
            if (!bar) return;
            const has = this.hasExportableResult();
            bar.hidden = !has;
            if (!has) return;
            const code = String(this.lastCode || '').trim();
            const name = String(this.lastName || '').trim();
            if (this.kind === 'market') {
                if (toBoardBtn) toBoardBtn.hidden = true;
                if (toDetailBtn) {
                    toDetailBtn.hidden = false;
                    toDetailBtn.href = `index_detail.html?index=${encodeURIComponent(code)}`;
                    toDetailBtn.textContent = '打开指数详情 ↗';
                }
            } else {
                const bk = this.kind === 'concept' ? 'concept' : 'industry';
                if (toBoardBtn) {
                    toBoardBtn.hidden = false;
                    const bq = new URLSearchParams({
                        tab: 'board-analysis',
                        mode: 'leader_mid',
                        board_kind: bk,
                        board_codes: code,
                        board_code_source: 'tonghuashun',
                    });
                    toBoardBtn.href = `analysis.html?${bq.toString()}`;
                }
                if (toDetailBtn) {
                    toDetailBtn.hidden = false;
                    const dq = new URLSearchParams({
                        board_kind: bk,
                        board_code: code,
                        board_name: name,
                        board_code_source: 'tonghuashun',
                    });
                    toDetailBtn.href = `board_detail.html?${dq.toString()}`;
                    toDetailBtn.textContent = '打开板块详情 ↗';
                }
            }
        },

        /* ---------- PDF / PNG 导出（遵循 IndexAnalysisPdf 宿主契约） ---------- */

        hasExportableResult() {
            return !!(this.lastBundle && this.lastCode);
        },

        pngFilename() {
            const meta = KIND_META[this.kind] || KIND_META.market;
            const d = (this.lastBundle && this.lastBundle.trade_date) || '';
            return `${meta.title}_${this.lastCode || 'index'}_${d || 'latest'}.png`;
        },

        pdfFilename() {
            const meta = KIND_META[this.kind] || KIND_META.market;
            const d = (this.lastBundle && this.lastBundle.trade_date) || '';
            return `${meta.title}_${this.lastCode || 'index'}_${d || 'latest'}.pdf`;
        },

        async exportPng() {
            if (!this.hasExportableResult()) {
                if (typeof CommonUtils !== 'undefined') CommonUtils.showToast('请先完成分析再导出', 'warning');
                return;
            }
            if (typeof StockAnalysisPng === 'undefined' || typeof StockAnalysisPng.exportFromHost !== 'function') {
                if (typeof CommonUtils !== 'undefined') CommonUtils.showToast('PNG 导出组件未加载', 'error');
                return;
            }
            try {
                const name = await StockAnalysisPng.exportFromHost(this);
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

        _setBusy(busy) {
            const a = document.getElementById('idxAnalyzeBtn');
            const r = document.getElementById('idxRealtimeAnalyzeBtn');
            if (a) {
                a.disabled = !!busy;
                a.textContent = busy ? '分析中…' : '分析';
            }
            if (r) {
                r.disabled = !!busy;
                r.textContent = busy ? '分析中…' : '实时分析';
            }
            const status = document.getElementById('idxAnalyzeStatus');
            if (status && !busy) {
                status.hidden = true;
                status.textContent = '';
            }
        },

        _enableExport(on) {
            ['idxExportPdfBtn', 'idxExportPngBtn'].forEach((id) => {
                const btn = document.getElementById(id);
                if (btn) btn.disabled = !on;
            });
        },

        /* ---------- 事件绑定 ---------- */

        bindEvents() {
            // 维度分段开关
            document.querySelectorAll('.iw-kind-btn[data-iw-kind]').forEach((btn) => {
                btn.addEventListener('click', () => {
                    const k = btn.getAttribute('data-iw-kind');
                    if (k) this.switchKind(k, { savePref: true });
                });
            });

            // 8 只核心宽基快选
            const quick = document.getElementById('idxQuickIndices');
            if (quick && !quick.dataset.bound) {
                quick.dataset.bound = '1';
                quick.innerHTML = QUICK_INDICES.map(
                    (x) =>
                        `<button type="button" class="btn btn-secondary btn-sm isa-quick-btn" data-code="${x.code}" title="${x.code}">${x.name}</button>`
                ).join('');
                quick.addEventListener('click', (e) => {
                    const btn = e.target && e.target.closest ? e.target.closest('.isa-quick-btn') : null;
                    if (!btn) return;
                    const code = btn.getAttribute('data-code') || '';
                    const input = document.getElementById('idxMarketCode');
                    if (input) input.value = code;
                    this.stateByKind.market.code = code;
                    this.savePrefs();
                });
            }

            // 板块搜索下拉
            const qEl = document.getElementById('idxBoardQuery');
            if (qEl && !qEl.dataset.bound) {
                qEl.dataset.bound = '1';
                qEl.addEventListener('focus', () => {
                    this._openList();
                    this._filterCatalog(qEl.value);
                });
                qEl.addEventListener('input', () => {
                    this._openList();
                    clearTimeout(this._searchTimer);
                    this._searchTimer = setTimeout(() => this._filterCatalog(qEl.value), 120);
                });
                qEl.addEventListener('keydown', (ev) => {
                    if (ev.key === 'Escape') {
                        this._closeList();
                        return;
                    }
                    if (ev.key === 'Enter') {
                        ev.preventDefault();
                        const first = document.querySelector('#idxBoardPick .iia-board-pick__item');
                        if (first) this._chooseBoard(first.getAttribute('data-code') || '');
                    }
                });
                document.addEventListener('click', (ev) => {
                    const field = document.getElementById('idxBoardField');
                    if (field && !field.contains(ev.target)) this._closeList();
                });
            }

            const pick = document.getElementById('idxBoardPick');
            if (pick && !pick.dataset.bound) {
                pick.dataset.bound = '1';
                pick.addEventListener('mousedown', (ev) => ev.preventDefault());
                pick.addEventListener('click', (ev) => {
                    const btn = ev.target && ev.target.closest ? ev.target.closest('.iia-board-pick__item') : null;
                    if (btn) this._chooseBoard(btn.getAttribute('data-code') || '');
                });
            }

            document.getElementById('idxAnalyzeBtn')?.addEventListener('click', () => this.runCurrent(false));
            document.getElementById('idxRealtimeAnalyzeBtn')?.addEventListener('click', () => this.runCurrent(true));
            document.getElementById('idxExportPdfBtn')?.addEventListener('click', () => this.exportPdf());
            document.getElementById('idxExportPngBtn')?.addEventListener('click', () => this.exportPng());
        },

        _esc(s) {
            return String(s == null ? '' : s)
                .replace(/&/g, '&amp;')
                .replace(/</g, '&lt;')
                .replace(/>/g, '&gt;')
                .replace(/"/g, '&quot;');
        },
    };

    global.IndexWorkspace = IndexWorkspace;
})(typeof window !== 'undefined' ? window : globalThis);
