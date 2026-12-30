// 每日复盘工作台
const DailyReviewPage = {
    API_BASE_URL: typeof API_BASE_URL !== 'undefined' ? API_BASE_URL : '',
    _loaded: false,
    _loadedDate: null,
    _seq: 0,
    data: null,
    /** @type {Set<string>} 已加入交易观察（source=market_review）的代码 */
    _stockStartupObserved: new Set(),
    _stockStartupRowsByCode: Object.create(null),
    _smcTradeGradeRowsByCode: Object.create(null),
    _picksRowsByCode: Object.create(null),
    _smcSeq: 0,
    _verifySeq: 0,
    _extrasSeq: 0,
    _journalSeq: 0,
    _eventsSeq: 0,
    _lastExtras: null,
    _lastVerify: null,
    _smcItems: [],
    _smcMeta: null,
    _smcPage: 1,
    _smcPageSize: 50,
    _initedOnce: false,

    init() {
        const dateEl = document.getElementById('drTradeDate');
        if (dateEl && !dateEl.value) {
            const d = new Date();
            // 默认昨天（日终复盘）
            d.setDate(d.getDate() - 1);
            dateEl.value = this.localDate(d);
        }
        const loadBtn = document.getElementById('drLoadBtn');
        const computeBtn = document.getElementById('drComputeBtn');
        const saveBtn = document.getElementById('drSaveBtn');
        const exportPdfBtn = document.getElementById('drExportPdfBtn');
        if (loadBtn && !loadBtn.dataset.bound) {
            loadBtn.dataset.bound = '1';
            loadBtn.addEventListener('click', () => this.load());
        }
        if (computeBtn && !computeBtn.dataset.bound) {
            computeBtn.dataset.bound = '1';
            computeBtn.addEventListener('click', () => this.compute());
        }
        if (saveBtn && !saveBtn.dataset.bound) {
            saveBtn.dataset.bound = '1';
            saveBtn.addEventListener('click', () => this.save());
        }
        if (exportPdfBtn && !exportPdfBtn.dataset.bound) {
            exportPdfBtn.dataset.bound = '1';
            exportPdfBtn.addEventListener('click', () => this.exportPdf());
        }
        const RC = window.ReviewCommon;
        const bind = (id, evt, fn) => {
            const el = document.getElementById(id);
            const key = 'bound_' + evt;
            if (el && !el.dataset[key]) {
                el.dataset[key] = '1';
                el.addEventListener(evt, fn);
            }
        };
        bind('drSmcIncludeBos', 'change', () => this.loadSmcTradeGrade());
        bind('drVerifyRecomputeBtn', 'click', () => this.recomputePlanVerify(false));
        bind('drVerifyBackfillBtn', 'click', () => this.recomputePlanVerify(true));
        bind('drJournalSaveBtn', 'click', () => this.saveJournal());
        bind('drApplyTemplateBtn', 'click', () => this.applyTemplate());
        bind('drEventsCollectBtn', 'click', () => this.collectEvents(false));
        bind('drEventsFuturesBtn', 'click', () => this.collectEvents(true));
        bind('drExportMdBtn', 'click', () => this.exportMd());
        bind('drPrevDayBtn', 'click', () => this.shiftDay(-1));
        bind('drNextDayBtn', 'click', () => this.shiftDay(1));
        bind('drTradeDate', 'change', () => this.onDateChange());
        bind('drViewpoint', 'input', () => this._setDirty(true));
        bind('drAdvice', 'input', () => this._setDirty(true));
        const resetSmc = () => { this._smcPage = 1; this.renderSmcTable(); };
        bind('drSmcSideFilter', 'change', resetSmc);
        bind('drSmcGradeFilter', 'change', resetSmc);
        bind('drSmcSearchInput', 'input', () => {
            clearTimeout(this._smcSearchTimer);
            this._smcSearchTimer = setTimeout(resetSmc, 200);
        });
        const panel = document.getElementById('daily-review');
        if (panel && !panel.dataset.obsBound) {
            panel.dataset.obsBound = '1';
            panel.addEventListener('click', (e) => {
                const btn = e.target && e.target.closest ? e.target.closest('[data-review-observe-btn]') : null;
                if (btn && panel.contains(btn)) this.addPickObserve(btn);
            });
        }
        if (RC) {
            RC.bindToc(document.getElementById('drToc'));
            RC.bindSectionCollapsers(panel);
        }
        // 仅首次进入自动加载，切换子 Tab 不再覆盖未保存的编辑内容
        if (!this._initedOnce) {
            this._initedOnce = true;
            const ud = RC && RC.readUrlDate('daily-review');
            if (ud && dateEl) dateEl.value = ud;
            this.load({ force: true });
        }
    },

    _isDirty() {
        const dot = document.getElementById('drDirtyDot');
        return !!(dot && !dot.hidden);
    },

    _setDirty(on) {
        const dot = document.getElementById('drDirtyDot');
        if (dot) dot.hidden = !on;
    },

    _confirmDiscard() {
        if (!this._isDirty()) return true;
        return window.confirm('有未保存的观点/建议修改，继续将丢弃这些修改，是否继续？');
    },

    _collectZt() {
        const el = document.getElementById('drCollectZt');
        return el && !el.checked ? 'false' : 'true';
    },

    shiftDay(delta) {
        const el = document.getElementById('drTradeDate');
        if (!el || !window.ReviewCommon) return;
        const base = el.value || this.localDate(new Date());
        const prev = el.value;
        el.value = window.ReviewCommon.shiftDate(base, 'day', delta);
        if (el.value !== prev) this.onDateChange();
    },

    onDateChange() {
        const el = document.getElementById('drTradeDate');
        if (!this._confirmDiscard()) {
            if (el && this._loadedDate) el.value = this._loadedDate;
            return;
        }
        this.load({ force: true });
    },

    async exportMd() {
        const d = this.tradeDate();
        this.setStatus('正在生成 Markdown…', 'busy');
        const unlock = this.lockToolbar('drExportMdBtn', '导出中…');
        try {
            const target = this._loadedDate || d;
            const name = await window.ReviewCommon.downloadExport(
                `${this.API_BASE_URL}/api/market_review/export.md?trade_date=${encodeURIComponent(target)}`,
                `daily_review_${target}.md`
            );
            this.setStatus(`已下载 ${name}`, 'ok');
        } catch (e) {
            this.setStatus(e.message || 'Markdown 导出失败', 'error');
        } finally {
            unlock();
        }
    },

    _markObservedButtons() {
        const RC = window.ReviewCommon;
        if (!RC) return;
        document.querySelectorAll('#daily-review [data-review-observe-btn]').forEach((b) => {
            const c = b.getAttribute('data-code') || '';
            if (RC.isObserved(c)) RC.markObserved(c);
        });
    },

    addPickObserve(btn) {
        const RC = window.ReviewCommon;
        if (!RC) return;
        const code = btn.getAttribute('data-code') || '';
        const name = btn.getAttribute('data-name') || code;
        const bucket = btn.getAttribute('data-bucket') || '';
        const row = this._picksRowsByCode[code] || {};
        RC.addObserve({
            code,
            name,
            btn,
            signalDate: this._loadedDate || this.tradeDate() || null,
            snapshot: {
                from: 'picks',
                bucket,
                stance: row.stance || null,
                reason: row.reason || null,
                trigger: row.trigger || null,
                concept: row.concept || null,
                pattern: row.pattern || null,
                note: row.trigger || row.reason || null,
            },
        }).then((ok) => { if (ok) this._stockStartupObserved.add(code); });
    },

    renderSmcTable() {
        const summary = document.getElementById('drSmcTradeGradeSummary');
        const body = document.getElementById('drSmcTradeGradeBody');
        const pager = document.getElementById('drSmcPager');
        if (!body) return;
        const all = this._smcItems || [];
        const meta = this._smcMeta;
        if (!all.length) {
            if (pager) pager.hidden = true;
            return;
        }
        const sideSel = (document.getElementById('drSmcSideFilter') || {}).value || 'all';
        const gradeSel = (document.getElementById('drSmcGradeFilter') || {}).value || 'all';
        const kw = String((document.getElementById('drSmcSearchInput') || {}).value || '').trim().toLowerCase();
        const list = all.filter((r) => {
            if (sideSel !== 'all' && this.smcTradeGradeSide(r) !== sideSel) return false;
            if (gradeSel !== 'all' && String(r.trade_grade || '').toUpperCase() !== gradeSel) return false;
            if (kw) {
                const hay = [r.code, r.name, r.event_key_label, r.event_key, r.trade_hint].join(' ').toLowerCase();
                if (hay.indexOf(kw) < 0) return false;
            }
            return true;
        });
        const size = this._smcPageSize;
        const pages = Math.max(1, Math.ceil(list.length / size));
        if (this._smcPage > pages) this._smcPage = pages;
        if (this._smcPage < 1) this._smcPage = 1;
        const start = (this._smcPage - 1) * size;
        const slice = list.slice(start, start + size);
        if (summary && meta) {
            let txt = `共 ${meta.total} 条 · 多 ${meta.bull} / 空 ${meta.bear}${meta.includeBos ? '（含 BOS C）' : '（仅 CHOCH A/B）'}`;
            if (list.length !== all.length) txt += ` · 筛选后 ${list.length} 条`;
            summary.textContent = txt;
        }
        body.innerHTML = slice.length
            ? this.smcTradeGradeTableHtml(slice)
            : '<tr><td colspan="8" class="dr-empty-cell">无匹配结果</td></tr>';
        this.bindSmcTradeGradeObserve(body);
        if (pager) {
            if (list.length <= size) {
                pager.hidden = true;
                pager.innerHTML = '';
            } else {
                pager.hidden = false;
                pager.innerHTML = `<span>第 ${this._smcPage} / ${pages} 页 · 每页 ${size} 条</span>
                    <span class="dr-pager-actions">
                        <button type="button" class="btn btn-secondary btn-sm" data-smc-page="prev" ${this._smcPage <= 1 ? 'disabled' : ''}>上一页</button>
                        <button type="button" class="btn btn-secondary btn-sm" data-smc-page="next" ${this._smcPage >= pages ? 'disabled' : ''}>下一页</button>
                    </span>`;
                pager.querySelectorAll('[data-smc-page]').forEach((b) => {
                    b.addEventListener('click', () => {
                        this._smcPage += b.getAttribute('data-smc-page') === 'next' ? 1 : -1;
                        this.renderSmcTable();
                    });
                });
            }
        }
        this._notifyScrollFab();
    },

    tradeDate() {
        const el = document.getElementById('drTradeDate');
        return (el && el.value) || '';
    },

    localDate(d) {
        const p = (n) => String(n).padStart(2, '0');
        return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
    },

    // 请求期间锁定工具栏，防止重复提交；返回解锁函数
    lockToolbar(activeBtnId, busyText) {
        const bar = document.querySelector('#daily-review .dr-toolbar');
        const btns = bar ? Array.from(bar.querySelectorAll('button')) : [];
        const active = document.getElementById(activeBtnId);
        const idle = active ? active.textContent : '';
        btns.forEach((b) => { b.disabled = true; });
        if (active) {
            active.setAttribute('aria-busy', 'true');
            if (busyText) active.textContent = busyText;
        }
        return () => {
            btns.forEach((b) => { b.disabled = false; });
            if (active) {
                active.removeAttribute('aria-busy');
                active.textContent = idle;
            }
        };
    },

    async load(opts) {
        if (!(opts && opts.force) && !this._confirmDiscard()) return;
        const d = this.tradeDate();
        const seq = ++this._seq;
        this.setStatus('加载中…', 'busy');
        const unlock = this.lockToolbar('drLoadBtn', '加载中…');
        try {
            const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
            const resp = await fetchFn(
                `${this.API_BASE_URL}/api/market_review/daily?trade_date=${encodeURIComponent(d)}`
            );
            const payload = await resp.json().catch(() => ({}));
            if (seq !== this._seq) return;
            if (!resp.ok || !payload.success) {
                this.data = null;
                this.renderEmpty();
                const noSnap = resp.status === 404;
                this.setStatus(noSnap ? `${d} 暂无复盘快照，可点击「重算」生成` : (payload.message || `加载失败（${resp.status}）`), noSnap ? '' : 'error');
                return;
            }
            this.data = payload.data || {};
            const resolved = String(payload.resolved_trade_date || d).slice(0, 10);
            this._loadedDate = resolved;
            if (resolved && resolved !== d) {
                const dateEl = document.getElementById('drTradeDate');
                if (dateEl) dateEl.value = resolved;
            }
            this.render(this.data);
            if (payload.fallback_used) {
                this.setStatus(`${d} 暂无快照，已显示最近交易日 ${resolved}（口径 ${this.data.limit_source || '--'}）`, 'ok');
            } else {
                this.setStatus(`已加载 ${resolved}（口径 ${this.data.limit_source || '--'}）`, 'ok');
            }
            if (window.ReviewCommon) window.ReviewCommon.syncUrl('daily-review', resolved);
            this._loaded = true;
        } catch (e) {
            if (seq !== this._seq) return;
            console.warn('[daily-review] load failed', e);
            this.setStatus(e.message || '加载失败，请检查网络或后端服务', 'error');
        } finally {
            unlock();
        }
    },

    async compute() {
        if (!this._confirmDiscard()) return;
        const d = this.tradeDate();
        const seq = ++this._seq;
        this.setStatus('正在重算（可能需数十秒）…', 'busy');
        const unlock = this.lockToolbar('drComputeBtn', '重算中…');
        try {
            const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
            const resp = await fetchFn(
                `${this.API_BASE_URL}/api/market_review/compute?trade_date=${encodeURIComponent(d)}&collect_zt=${this._collectZt()}&export_md=false&sync=true`,
                { method: 'POST' }
            );
            const payload = await resp.json().catch(() => ({}));
            if (!resp.ok || !payload.success) {
                throw new Error(payload.message || `重算失败 ${resp.status}`);
            }
            if (seq !== this._seq) return;
            this.data = payload.data || {};
            this._loadedDate = d;
            this.render(this.data);
            this.setStatus(`重算完成 ${d} · ${this.data.limit_source || ''} · 季节 ${this.data.season || ''}`, 'ok');
        } catch (e) {
            if (seq !== this._seq) return;
            console.warn('[daily-review] compute failed', e);
            this.setStatus(e.message || '重算失败', 'error');
        } finally {
            unlock();
        }
    },

    async save() {
        const d = this.tradeDate();
        if (!this.data || this._loadedDate !== d) {
            this.setStatus(this._loadedDate
                ? `交易日已改为 ${d}，当前显示的是 ${this._loadedDate}，请先「加载」再保存`
                : `${d} 暂无复盘快照，请先「加载」或「重算」再保存`, 'error');
            return;
        }
        const viewpoint = (document.getElementById('drViewpoint') || {}).value || '';
        const advice = (document.getElementById('drAdvice') || {}).value || '';
        this.setStatus('保存中…', 'busy');
        const unlock = this.lockToolbar('drSaveBtn', '保存中…');
        try {
            const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
            const resp = await fetchFn(
                `${this.API_BASE_URL}/api/market_review/daily?trade_date=${encodeURIComponent(d)}`,
                {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ viewpoint_md: viewpoint, advice_md: advice }),
                }
            );
            const payload = await resp.json().catch(() => ({}));
            if (!resp.ok || !payload.success) {
                throw new Error(payload.message || '保存失败');
            }
            const saved = payload.data || {};
            this.data = this.data || {};
            this.data.viewpoint_md = saved.viewpoint_md != null ? saved.viewpoint_md : viewpoint;
            this.data.advice_md = saved.advice_md != null ? saved.advice_md : advice;
            this._setDirty(false);
            this.setStatus(`${d} 观点/建议已保存`, 'ok');
        } catch (e) {
            this.setStatus(e.message || '保存失败', 'error');
        } finally {
            unlock();
        }
    },

    async exportPdf() {
        const d = this.tradeDate();
        this.setStatus('正在生成 PDF…', 'busy');
        const unlock = this.lockToolbar('drExportPdfBtn', '导出中…');
        try {
            const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
            const resp = await fetchFn(
                `${this.API_BASE_URL}/api/market_review/export.pdf?trade_date=${encodeURIComponent(d)}`
            );
            const ct = (resp.headers.get('Content-Type') || '').toLowerCase();
            if (!resp.ok || ct.includes('application/json')) {
                const payload = await resp.json().catch(() => ({}));
                throw new Error(payload.message || `PDF 导出失败 ${resp.status}`);
            }
            const blob = await resp.blob();
            const filename = this._downloadName(resp, `daily_review_${d}.pdf`);
            this._saveBlob(blob, filename);
            this.setStatus(`已下载 ${filename}`, 'ok');
        } catch (e) {
            this.setStatus(e.message || 'PDF 导出失败', 'error');
        } finally {
            unlock();
        }
    },

    _downloadName(resp, fallback) {
        const cd = resp.headers.get('Content-Disposition') || '';
        const mStar = /filename\*=UTF-8''([^;]+)/i.exec(cd);
        const m = /filename=\"?([^\";]+)\"?/i.exec(cd);
        if (mStar) {
            try {
                return decodeURIComponent(mStar[1]);
            } catch (_) {
                return mStar[1];
            }
        }
        if (m) return m[1];
        return fallback;
    },

    _saveBlob(blob, filename) {
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = filename;
        a.click();
        URL.revokeObjectURL(a.href);
    },

    setStatus(msg, tone) {
        const el = document.getElementById('drStatus');
        if (!el) return;
        el.textContent = msg || '';
        el.classList.remove('is-busy', 'is-ok', 'is-error');
        if (tone) el.classList.add(`is-${tone}`);
    },

    renderEmpty() {
        this._loadedDate = null;
        const metrics = document.getElementById('drMetrics');
        if (metrics) metrics.innerHTML = '<p class="dr-empty">暂无数据</p>';
        this.fillBody('drGatesBody', 5, []);
        this.fillBody('drMainlineBody', 5, []);
        this.fillBody('drIndustryConfirmBody', 4, []);
        const rateEl = document.getElementById('drGatesRate');
        if (rateEl) rateEl.textContent = '';
        ['drTrendSummary', 'drMainlineSummary'].forEach((id) => {
            const el = document.getElementById(id);
            if (el) el.textContent = '';
        });
        ['drViewpoint', 'drAdvice'].forEach((id) => {
            const el = document.getElementById(id);
            if (el) el.value = '';
        });
        const indSum = document.getElementById('drIndustryConfirmSummary');
        if (indSum) indSum.textContent = '';
        this.fillBody('drIndexBody', 6, []);
        this.fillBody('drBreadthSeriesBody', 7, []);
        this.fillBody('drFgiBody', 2, []);
        this.fillBody('drCrowdingBody', 7, []);
        this.renderBreadthSpark([]);
        const breadthHint = document.getElementById('drBreadthHint');
        if (breadthHint) breadthHint.textContent = '宽广度 / 阿姆士：暂无数据';
        const fgiWrap = document.getElementById('drFgiTableWrap');
        if (fgiWrap) fgiWrap.hidden = true;
        this.fillCollapsibleSectorBody('drLeadersBody', [], 'up');
        this.fillCollapsibleSectorBody('drLaggardsBody', [], 'down');
        this.fillBody('drCapitalInBody', 2, []);
        this.fillBody('drCapitalOutBody', 2, []);
        this.fillBody('drSealBody', 4, []);
        this.fillBody('drFlowBody', 2, []);
        this.fillBody('drMainFlowBody', 2, []);
        this.fillBody('drNoChaseBody', 8, []);
        this.fillBody('drTrackBody', 13, []);
        this.fillBody('drSidelineBody', 5, []);
        this.fillBody('drAvoidBody', 3, []);
        this.fillBody('drZhabBody', 10, []);
        this.fillBody('drSmcTradeGradeBody', 8, []);
        this.fillBody('drVerifyBody', 11, []);
        const vm = document.getElementById('drVerifyMetrics');
        if (vm) vm.innerHTML = '';
        const vs = document.getElementById('drVerifySummary');
        if (vs) vs.textContent = '暂无昨日预案验证数据。';
        this._smcItems = [];
        this._smcMeta = null;
        const smcPager = document.getElementById('drSmcPager');
        if (smcPager) smcPager.hidden = true;
        this._setDirty(false);
        const smcSum = document.getElementById('drSmcTradeGradeSummary');
        if (smcSum) smcSum.textContent = '';
        ['drEnvSummary', 'drMarginSummary', 'drFgiSummary', 'drCrowdingSummary', 'drMainSide', 'drRotation', 'drLadder', 'drMarketLeader', 'drCurveNote'].forEach((id) => {
            const el = document.getElementById(id);
            if (el) el.textContent = '';
        });
        ['drSentimentFacts', 'drSentimentWatch'].forEach((id) => {
            const el = document.getElementById(id);
            if (el) el.innerHTML = '';
        });
        this._notifyScrollFab();
    },

    _notifyScrollFab() {
        if (window.AnalysisPage && typeof window.AnalysisPage.syncReviewScrollFabSoon === 'function') {
            window.AnalysisPage.syncReviewScrollFabSoon(80);
        }
    },

    fmt(v, digits) {
        if (v == null || v === '') return '--';
        const n = Number(v);
        if (Number.isNaN(n)) return String(v);
        if (digits === 0) return String(Math.round(n));
        return n.toFixed(digits == null ? 2 : digits);
    },

    fmtYi(row) {
        if (row && row.net_inflow_yi != null && row.net_inflow_yi !== '') {
            const n = Number(row.net_inflow_yi);
            return Number.isNaN(n) ? '--' : n.toFixed(1);
        }
        if (!row || row.net_inflow == null || row.net_inflow === '') return '--';
        const n = Number(row.net_inflow);
        if (Number.isNaN(n)) return '--';
        return (n / 1e8).toFixed(1);
    },

    breadthText(data) {
        const b = data && data.rules_json && data.rules_json.market_env && data.rules_json.market_env.breadth;
        if (!b || b.up_count == null) return '--';
        return `${b.up_count}/${b.down_count == null ? '--' : b.down_count}`;
    },

    pctRatio(v) {
        if (v == null || v === '') return '--';
        const n = Number(v);
        if (!Number.isFinite(n)) return '--';
        return `${this.fmt(n * 100, 1)}%`;
    },

    spreadPp(v) {
        if (v == null || v === '') return '--';
        const n = Number(v);
        if (!Number.isFinite(n)) return '--';
        const pp = n * 100;
        const text = pp.toFixed(1);
        return pp > 0 ? `+${text}` : text;
    },

    perCapita(trin) {
        const n = Number(trin);
        if (!Number.isFinite(n) || n <= 0) return '';
        return (1 / n).toFixed(1);
    },

    breadthClause(breadth) {
        const b = breadth || {};
        if (b.up_ratio == null && b.trin == null && b.up_amount_ratio == null) return '';
        const bits = [`上涨占比 ${this.pctRatio(b.up_ratio)}`];
        if (b.up_amount_ratio != null) bits.push(`涨额占比 ${this.pctRatio(b.up_amount_ratio)}`);
        if (b.amount_spread != null) bits.push(`额价差 ${this.spreadPp(b.amount_spread)} 个百分点`);
        let line = `市场宽广度：${bits.join('；')}。`;
        if (b.trin != null) {
            line += `阿姆士(TRIN，成交额口径) ${this.fmt(b.trin)}`;
            const mult = this.perCapita(b.trin);
            if (mult) line += `，上涨股人均成交额约为下跌股的 ${mult} 倍`;
            line += '。';
        }
        if (b.index_rebound) line += '量集中在少数上涨股。';
        else if (b.amount_aligned) line += '上涨家数与成交额同向。';
        return line;
    },

    renderBreadthSpark(series) {
        const svg = document.getElementById('drBreadthSpark');
        if (!svg) return;
        const pts = (series || []).filter((p) => p && (p.trin != null || p.up_ratio != null));
        if (pts.length < 2) {
            svg.innerHTML = '';
            return;
        }
        const w = 320;
        const h = 56;
        const pad = 4;
        const trins = pts.map((p) => Number(p.trin)).filter((x) => Number.isFinite(x));
        const ratios = pts.map((p) => Number(p.up_ratio)).filter((x) => Number.isFinite(x));
        const tMin = trins.length ? Math.min(...trins, 0.5) : 0.5;
        const tMax = trins.length ? Math.max(...trins, 1.5) : 1.5;
        const rMin = 0;
        const rMax = 1;
        const xAt = (i) => pad + (i * (w - pad * 2)) / Math.max(pts.length - 1, 1);
        const yTrin = (v) => {
            const n = Number(v);
            if (!Number.isFinite(n) || tMax === tMin) return h / 2;
            return pad + (1 - (n - tMin) / (tMax - tMin)) * (h - pad * 2);
        };
        const yRatio = (v) => {
            const n = Number(v);
            if (!Number.isFinite(n)) return h / 2;
            return pad + (1 - (n - rMin) / (rMax - rMin)) * (h - pad * 2);
        };
        const trinPath = pts
            .map((p, i) => `${i === 0 ? 'M' : 'L'}${xAt(i).toFixed(1)},${yTrin(p.trin).toFixed(1)}`)
            .join(' ');
        const ratioPath = pts
            .map((p, i) => `${i === 0 ? 'M' : 'L'}${xAt(i).toFixed(1)},${yRatio(p.up_ratio).toFixed(1)}`)
            .join(' ');
        const y1 = yTrin(1).toFixed(1);
        svg.innerHTML = `
            <line class="dr-spark-base" x1="${pad}" y1="${y1}" x2="${w - pad}" y2="${y1}"></line>
            <path class="dr-spark-ratio" d="${ratioPath}"></path>
            <path class="dr-spark-trin" d="${trinPath}"></path>
        `;
    },

    curveHint(data, key) {
        const zones = (data.rules_json && data.rules_json.curve_zones) || {};
        const note = data.percentile_note || zones.percentile_note || '';
        if (note === '样本不足') return '样本不足 / 阈值未校准';
        return zones[key] || '';
    },

    /** 领涨/领跌默认展示条数，其余折叠 */
    SECTOR_LIST_VISIBLE: 10,
    /** 未来限售解禁默认展示条数，其余折叠 */
    RESTRICTED_LIST_VISIBLE: 15,

    fillBody(id, cols, htmlRows) {
        const el = document.getElementById(id);
        if (!el) return;
        el.classList.remove('is-expanded');
        el.innerHTML = htmlRows && htmlRows.length
            ? htmlRows.join('')
            : `<tr><td colspan="${cols}" class="dr-empty-cell">暂无</td></tr>`;
    },

    _clearSectorFoldBtn(tbodyId) {
        const host = document.querySelector(`[data-dr-fold-for="${tbodyId}"]`);
        if (host) host.remove();
    },

    /**
     * 领涨/领跌：缺省显示涨跌幅前 N，其余行折叠，按钮展开/收起。
     * @param {'up'|'down'} kind
     */
    fillCollapsibleSectorBody(tbodyId, rows, kind) {
        const el = document.getElementById(tbodyId);
        if (!el) return;
        this._clearSectorFoldBtn(tbodyId);
        el.classList.remove('is-expanded');
        const list = Array.isArray(rows) ? rows : [];
        const limit = this.SECTOR_LIST_VISIBLE;
        const kindLabel = kind === 'down' ? '下跌' : '上涨';
        if (!list.length) {
            el.innerHTML = '<tr><td colspan="4" class="dr-empty-cell">暂无</td></tr>';
            return;
        }
        const head = list.slice(0, limit);
        const rest = list.slice(limit);
        const rowHtml = (r, extra) => `<tr${extra ? ' class="dr-sector-extra"' : ''}>
                <td>${this.boardLinkHtml('industry', r)}</td>
                <td class="num">${this.signed(r.change_percent)}</td>
                <td class="num">${this.signed(this.yiValue(r), 1)}</td>
                <td class="num">${this.breadthPair(r)}</td>
            </tr>`;
        el.innerHTML =
            head.map((r) => rowHtml(r, false)).join('') +
            rest.map((r) => rowHtml(r, true)).join('');
        if (!rest.length) return;
        const wrap = el.closest('.dr-table-wrap');
        if (!wrap || !wrap.parentElement) return;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'dr-sector-fold-btn';
        btn.dataset.drFoldFor = tbodyId;
        btn.setAttribute('aria-expanded', 'false');
        const collapsedLabel = `展开其余 ${rest.length} 个${kindLabel}行业`;
        btn.textContent = collapsedLabel;
        btn.addEventListener('click', () => {
            const open = el.classList.toggle('is-expanded');
            btn.textContent = open ? '收起' : collapsedLabel;
            btn.setAttribute('aria-expanded', open ? 'true' : 'false');
        });
        wrap.insertAdjacentElement('afterend', btn);
    },

    breadthPair(row) {
        if (!row || (row.up_count == null && row.down_count == null)) return '--';
        return `${row.up_count == null ? '--' : row.up_count}/${row.down_count == null ? '--' : row.down_count}`;
    },

    sectorRows(rows) {
        return (rows || []).map(
            (r) => `<tr>
                <td>${this.boardLinkHtml('industry', r)}</td>
                <td class="num">${this.signed(r.change_percent)}</td>
                <td class="num">${this.signed(this.yiValue(r), 1)}</td>
                <td class="num">${this.breadthPair(r)}</td>
            </tr>`
        );
    },

    flowRows(rows) {
        return (rows || []).map(
            (r) => `<tr>
                <td>${this.boardLinkHtml('industry', r)}</td>
                <td class="num">${this.signed(this.yiValue(r), 1)}</td>
            </tr>`
        );
    },

    yiValue(row) {
        if (!row) return null;
        if (row.net_inflow_yi != null && row.net_inflow_yi !== '') return row.net_inflow_yi;
        if (row.net_inflow == null || row.net_inflow === '') return null;
        const n = Number(row.net_inflow);
        return Number.isNaN(n) ? null : n / 1e8;
    },

    signed(v, digits) {
        const n = Number(v);
        let cls = 'dr-flat';
        if (v != null && v !== '' && !Number.isNaN(n)) {
            if (n > 0) cls = 'dr-up';
            else if (n < 0) cls = 'dr-down';
        }
        return `<span class="${cls}">${this.fmt(v, digits)}</span>`;
    },

    stockCell(row) {
        const name = (row && (row.name || row.code)) || '--';
        const code = String((row && row.code) || '').trim();
        const nameHtml = this.escapeHtml(name);
        if (!code) return `<span class="dr-stock">${nameHtml}</span>`;
        const href = `stock.html?code=${encodeURIComponent(code)}&name=${encodeURIComponent(name)}`;
        return `<span class="dr-stock"><a class="dr-stock-link" href="${this.escapeHtml(href)}" target="_blank" rel="noopener noreferrer">${nameHtml}</a><span class="dr-code">${this.escapeHtml(code)}</span></span>`;
    },

    escapeHtml(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    },

    boardDetailHref(kind, code, name) {
        const q = new URLSearchParams({
            board_kind: kind === 'concept' ? 'concept' : 'industry',
            board_code: String(code || '').trim(),
            board_code_source: 'tonghuashun',
        });
        const n = String(name || '').trim();
        if (n) q.set('board_name', n);
        return `board_detail.html?${q.toString()}`;
    },

    isStartupStance(stance) {
        return String(stance || '').trim() === '启动';
    },

    stanceCellHtml(stance) {
        const text = this.escapeHtml(stance || '—');
        if (!this.isStartupStance(stance)) return text;
        return `<span class="dr-stance-startup">${text}</span>`;
    },

    startupRowsHtml(rows) {
        if (!rows.length) {
            return '<tr><td colspan="6" class="dr-empty-cell">暂无</td></tr>';
        }
        return rows
            .map(
                (r) => `<tr class="${this.isStartupStance(r.stance) ? 'dr-row-startup' : ''}">
                    <td>${this.boardLinkHtml(r.board_kind || r.board_type || 'industry', r)}</td>
                    <td>${this.stanceCellHtml(r.stance)}</td>
                    <td>${this.escapeHtml(r.signal_label || '')}</td>
                    <td class="num">${this.signed(r.change_percent)}</td>
                    <td class="num">${this.signed(this.yiValue(r), 1)}</td>
                    <td>${this.escapeHtml(r.slope_note || '')}</td>
                </tr>`
            )
            .join('');
    },

    renderStartup(startup) {
        const summary = document.getElementById('drStartupSummary');
        const industry = document.getElementById('drStartupIndustryBody');
        const concept = document.getElementById('drStartupConceptBody');
        if (!industry && !concept) return;
        if (!startup) {
            if (summary) summary.textContent = '这份复盘还没有板块启动观察，重算当日复盘后显示。';
            if (industry) industry.innerHTML = '<tr><td colspan="6" class="dr-empty-cell">暂无</td></tr>';
            if (concept) concept.innerHTML = '<tr><td colspan="6" class="dr-empty-cell">暂无</td></tr>';
            return;
        }
        const rows = startup.rows || [];
        if (summary) summary.textContent = startup.summary || '';
        if (industry) {
            industry.innerHTML = this.startupRowsHtml(rows.filter((r) => (r.board_kind || r.board_type) === 'industry'));
        }
        if (concept) {
            concept.innerHTML = this.startupRowsHtml(rows.filter((r) => (r.board_kind || r.board_type) === 'concept'));
        }
    },

    gmsSideZh(side) {
        if (side === 'left') return '左';
        if (side === 'right') return '右';
        return '—';
    },

    async refreshStockStartupObserved() {
        if (window.ReviewCommon) {
            this._stockStartupObserved = await window.ReviewCommon.refreshObservedCodes();
            return;
        }
        this._stockStartupObserved = new Set();
        try {
            const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
            const res = await fetchFn(
                `${this.API_BASE_URL}/api/stock/trade-observe/codes?source=market_review`
            );
            if (!res.ok) return;
            const list = await res.json().catch(() => []);
            if (!Array.isArray(list)) return;
            list.forEach((item) => {
                const raw = String(item || '');
                const code = raw.includes(':') ? raw.split(':').pop() : raw;
                if (code) this._stockStartupObserved.add(code);
            });
        } catch (e) {
            console.warn('[daily_review] load market_review observe codes failed', e);
        }
    },

    stockStartupObserveBtn(row) {
        const code = String((row && row.code) || '').trim();
        const name = String((row && (row.name || row.code)) || '').trim();
        if (!code) return '—';
        if (this._stockStartupObserved.has(code)) {
            return '<button type="button" class="btn btn-secondary btn-sm is-added" disabled>已加入</button>';
        }
        return `<button type="button" class="btn btn-secondary btn-sm" data-dr-observe
            data-code="${this.escapeHtml(code)}" data-name="${this.escapeHtml(name)}"
            title="加入交易观察（来源：每日复盘启动）">加入观察</button>`;
    },

    bindStockStartupObserve(body) {
        if (!body) return;
        body.querySelectorAll('[data-dr-observe]').forEach((btn) => {
            btn.addEventListener('click', () => {
                const code = btn.getAttribute('data-code') || '';
                const name = btn.getAttribute('data-name') || '';
                this.addStockStartupObserve(code, name, btn);
            });
        });
    },

    async addStockStartupObserve(code, name, btn) {
        const c = String(code || '').trim();
        if (!c) return;
        const row = this._stockStartupRowsByCode[c] || {};
        const signalDate = this._loadedDate || this.tradeDate() || null;
        const prevText = btn ? btn.textContent : '';
        if (btn) {
            btn.disabled = true;
            btn.setAttribute('aria-busy', 'true');
            btn.textContent = '加入中…';
        }
        try {
            const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
            const res = await fetchFn(`${this.API_BASE_URL}/api/stock/trade-observe/add`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    source: 'market_review',
                    code: c,
                    market: 'CN',
                    name: name || row.name || c,
                    signal_date: signalDate,
                    snapshot: {
                        source: 'market_review',
                        code: c,
                        name: name || row.name || c,
                        trade_date: signalDate,
                        signal_date: signalDate,
                        stance: row.stance || null,
                        reason: row.reason || null,
                        board_code: row.board_code || null,
                        board_name: row.board_name || null,
                        board_signal: row.board_signal || null,
                        structure_label: row.structure_label || null,
                        gms_side: row.gms_side || null,
                        rs_rating: row.rs_rating != null ? row.rs_rating : null,
                        volume_ratio: row.volume_ratio != null ? row.volume_ratio : null,
                        note: row.note || null,
                    },
                }),
            });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) {
                const msg = data.detail || data.message || `加入失败(${res.status})`;
                throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
            }
            this._stockStartupObserved.add(c);
            if (btn) {
                btn.removeAttribute('data-dr-observe');
                btn.removeAttribute('aria-busy');
                btn.classList.add('is-added');
                btn.disabled = true;
                btn.textContent = '已加入';
            }
            this.markMarketReviewObserveAdded(c);
            if (window.CommonUtils) {
                CommonUtils.showToast(`已将 ${name || c} 加入交易观察`, 'success');
            }
        } catch (e) {
            if (btn) {
                btn.disabled = false;
                btn.removeAttribute('aria-busy');
                btn.textContent = prevText || '加入观察';
            }
            if (window.CommonUtils) {
                CommonUtils.showToast((e && e.message) || '加入观察失败', 'error');
            }
        }
    },

    /** 将同代码的复盘「加入观察」按钮统一标为已加入（SMC / 启动观察互相同步） */
    markMarketReviewObserveAdded(code) {
        const c = String(code || '').trim();
        if (!c) return;
        const mark = (sel, attr) => {
            document.querySelectorAll(sel).forEach((b) => {
                if ((b.getAttribute('data-code') || '') !== c) return;
                b.removeAttribute(attr);
                b.removeAttribute('aria-busy');
                b.classList.add('is-added');
                b.disabled = true;
                b.textContent = '已加入';
            });
        };
        mark('[data-dr-observe]', 'data-dr-observe');
        if (window.ReviewCommon) window.ReviewCommon.markObserved(c);
        mark('[data-dr-smc-observe]', 'data-dr-smc-observe');
    },

    smcTradeGradeObserveBtn(row) {
        const code = String((row && row.code) || '').trim();
        const name = String((row && (row.name || row.code)) || '').trim();
        if (!code) return '—';
        if (this._stockStartupObserved.has(code)) {
            return '<button type="button" class="btn btn-secondary btn-sm is-added" disabled>已加入</button>';
        }
        return `<button type="button" class="btn btn-secondary btn-sm" data-dr-smc-observe
            data-code="${this.escapeHtml(code)}" data-name="${this.escapeHtml(name)}"
            title="加入交易观察（来源：交易级 SMC）">加入观察</button>`;
    },

    bindSmcTradeGradeObserve(body) {
        if (!body) return;
        body.querySelectorAll('[data-dr-smc-observe]').forEach((btn) => {
            btn.addEventListener('click', () => {
                const code = btn.getAttribute('data-code') || '';
                const name = btn.getAttribute('data-name') || '';
                this.addSmcTradeGradeObserve(code, name, btn);
            });
        });
    },

    async addSmcTradeGradeObserve(code, name, btn) {
        const c = String(code || '').trim();
        if (!c) return;
        const row = this._smcTradeGradeRowsByCode[c] || {};
        const signalDate = this._loadedDate || this.tradeDate() || null;
        const prevText = btn ? btn.textContent : '';
        if (btn) {
            btn.disabled = true;
            btn.setAttribute('aria-busy', 'true');
            btn.textContent = '加入中…';
        }
        try {
            const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
            const res = await fetchFn(`${this.API_BASE_URL}/api/stock/trade-observe/add`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    source: 'market_review',
                    code: c,
                    market: 'CN',
                    name: name || row.name || c,
                    signal_date: signalDate,
                    snapshot: {
                        source: 'market_review',
                        from: 'smc_trade_grade',
                        code: c,
                        name: name || row.name || c,
                        trade_date: signalDate,
                        signal_date: signalDate,
                        trade_grade: row.trade_grade || null,
                        trade_side: row.trade_side || null,
                        trade_side_label: row.trade_side_label || null,
                        event_key: row.event_key || null,
                        event_key_label: row.event_key_label || null,
                        excess_pct: row.excess_pct != null ? row.excess_pct : null,
                        trade_zone_kind: row.trade_zone_kind || null,
                        trade_zone_label: row.trade_zone_label || null,
                        trade_zone_low: row.trade_zone_low != null ? row.trade_zone_low : null,
                        trade_zone_high: row.trade_zone_high != null ? row.trade_zone_high : null,
                        trade_hint: row.trade_hint || null,
                        note: row.trade_hint || null,
                    },
                }),
            });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) {
                const msg = data.detail || data.message || `加入失败(${res.status})`;
                throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
            }
            this._stockStartupObserved.add(c);
            this.markMarketReviewObserveAdded(c);
            if (window.CommonUtils) {
                CommonUtils.showToast(`已将 ${name || c} 加入交易观察`, 'success');
            }
        } catch (e) {
            if (btn) {
                btn.disabled = false;
                btn.removeAttribute('aria-busy');
                btn.textContent = prevText || '加入观察';
            }
            if (window.CommonUtils) {
                CommonUtils.showToast((e && e.message) || '加入观察失败', 'error');
            }
        }
    },

    smcTradeGradeSide(row) {
        const side = String((row && row.trade_side) || '').trim().toLowerCase();
        if (side === 'short' || side === 'long') return side;
        return String((row && row.direction) || '').trim().toLowerCase() === 'bearish' ? 'short' : 'long';
    },

    smcTradeGradeRowHtml(r) {
        const zone =
            r.trade_zone_low != null
                ? `${this.escapeHtml(r.trade_zone_label || r.trade_zone_kind || '')} [${this.fmt(r.trade_zone_low)}–${this.fmt(r.trade_zone_high)}]`
                : '--';
        const side = this.smcTradeGradeSide(r);
        return `<tr class="${side === 'short' ? 'dr-smc-side-short' : 'dr-smc-side-long'}">
                        <td>${this.stockCell(r)}</td>
                        <td>${this.escapeHtml(r.trade_grade || '--')}</td>
                        <td>${this.escapeHtml(r.trade_side_label || r.trade_side || '--')}</td>
                        <td>${this.escapeHtml(r.event_key_label || r.event_key || '--')}</td>
                        <td class="num">${this.signed(r.excess_pct)}</td>
                        <td>${zone}</td>
                        <td>${this.escapeHtml(r.trade_hint || '')}</td>
                        <td class="dr-op-cell">${this.smcTradeGradeObserveBtn(r)}</td>
                    </tr>`;
    },

    smcTradeGradeTableHtml(items) {
        const shorts = [];
        const longs = [];
        (items || []).forEach((r) => {
            if (this.smcTradeGradeSide(r) === 'short') shorts.push(r);
            else longs.push(r);
        });
        const section = (title, rows) => {
            if (!rows.length) return '';
            return (
                `<tr class="dr-smc-side-head"><td colspan="8">${this.escapeHtml(title)} ${rows.length}</td></tr>` +
                rows.map((r) => this.smcTradeGradeRowHtml(r)).join('')
            );
        };
        // 做空条数通常更少，单独成组并放在前面，避免被做多超幅榜淹没。
        return section('做空/回避观察', shorts) + section('做多观察', longs);
    },

    async fetchSmcTradeGradeAll(tradeDate, includeBos) {
        const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
        const pageSize = 200;
        let page = 1;
        let items = [];
        let pack = {};
        while (page <= 20) {
            const q = new URLSearchParams({
                trade_date: tradeDate,
                exclude_st: 'true',
                market_type: 'CN',
                period: 'daily',
                page: String(page),
                page_size: String(pageSize),
            });
            if (includeBos) q.set('include_bos_continuation', 'true');
            const resp = await fetchFn(
                `${this.API_BASE_URL}/api/market_review/smc-trade-grade?${q}`
            );
            const payload = await resp.json().catch(() => ({}));
            if (!resp.ok || !payload.success) {
                const err = new Error(payload.message || '交易级 SMC 加载失败');
                err.payload = payload;
                throw err;
            }
            pack = payload.data || {};
            const chunk = pack.items || [];
            items = items.concat(chunk);
            const total = Number(pack.total || 0);
            if (!chunk.length || items.length >= total) break;
            page += 1;
        }
        return { pack, items };
    },

    async loadSmcTradeGrade() {
        const summary = document.getElementById('drSmcTradeGradeSummary');
        const body = document.getElementById('drSmcTradeGradeBody');
        if (!body) return;
        const d = this.tradeDate();
        if (!d) {
            if (summary) summary.textContent = '';
            body.innerHTML = '<tr><td colspan="8" class="dr-empty-cell">暂无</td></tr>';
            this._smcTradeGradeRowsByCode = Object.create(null);
            return;
        }
        const smcSeq = ++this._smcSeq;
        if (summary) summary.textContent = '加载交易级 SMC…';
        body.innerHTML = '<tr><td colspan="8" class="dr-empty-cell">加载中…</td></tr>';
        const bosEl = document.getElementById('drSmcIncludeBos');
        const includeBos = !!(bosEl && bosEl.checked);
        try {
            const loaded = await this.fetchSmcTradeGradeAll(d, includeBos);
            if (smcSeq !== this._smcSeq) return;
            const pack = loaded.pack || {};
            const items = loaded.items || [];
            const total = pack.total || items.length || 0;
            const bull = (pack.summary && pack.summary.bullish) || 0;
            const bear = (pack.summary && pack.summary.bearish) || 0;
            this._smcMeta = { total, bull, bear, includeBos };
            this._smcItems = items;
            if (!items.length) {
                if (summary) summary.textContent = '当日无交易级事件（默认 A/B）。';
                body.innerHTML = '<tr><td colspan="8" class="dr-empty-cell">暂无</td></tr>';
                this._smcTradeGradeRowsByCode = Object.create(null);
                const pg = document.getElementById('drSmcPager');
                if (pg) pg.hidden = true;
                return;
            }
            await this.refreshStockStartupObserved();
            if (smcSeq !== this._smcSeq) return;
            const byCode = Object.create(null);
            items.forEach((r) => {
                const code = String((r && r.code) || '').trim();
                if (code) byCode[code] = r;
            });
            this._smcTradeGradeRowsByCode = byCode;
            this._smcPage = 1;
            this.renderSmcTable();
        } catch (e) {
            if (smcSeq !== this._smcSeq) return;
            console.warn('[daily_review] loadSmcTradeGrade failed', e);
            if (summary) summary.textContent = (e && e.message) || '交易级 SMC 加载失败';
            body.innerHTML = '<tr><td colspan="8" class="dr-empty-cell">加载失败</td></tr>';
            this._smcTradeGradeRowsByCode = Object.create(null);
        }
    },

    _verifyBadgeHtml(outcome) {
        const map = {
            hit: ['dr-badge--hit', '命中'],
            miss: ['dr-badge--miss', '未命中'],
            neutral: ['dr-badge--neutral', '中性'],
            pending: ['dr-badge--pending', '待验证'],
        };
        const pair = map[outcome] || map.neutral;
        return `<span class="dr-badge ${pair[0]}">${pair[1]}</span>`;
    },

    uniqueVerifyItems(items) {
        const rank = { no_chase: 0, avoid: 1, track: 2, zhab_breakout: 3, zhab_setup: 4, sideline: 5 };
        const best = Object.create(null);
        const order = [];
        (items || []).forEach((r) => {
            const c = String((r && r.code) || '').trim();
            if (!c) return;
            const prev = best[c];
            if (!prev) {
                best[c] = r;
                order.push(c);
                return;
            }
            const rp = rank[r.bucket] == null ? 99 : rank[r.bucket];
            const pp = rank[prev.bucket] == null ? 99 : rank[prev.bucket];
            if (rp < pp) best[c] = r;
        });
        return order.map((c) => best[c]);
    },

    async loadPlanVerify() {
        const summary = document.getElementById('drVerifySummary');
        const metrics = document.getElementById('drVerifyMetrics');
        const body = document.getElementById('drVerifyBody');
        if (!body) return;
        const d = this._loadedDate || this.tradeDate();
        if (!d) {
            body.innerHTML = '<tr><td colspan="11" class="dr-empty-cell">暂无</td></tr>';
            return;
        }
        const seq = ++this._verifySeq;
        if (summary) summary.textContent = '正在加载昨日预案验证…';
        try {
            const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
            const resp = await fetchFn(
                `${this.API_BASE_URL}/api/market_review/plan_verify/daily?trade_date=${encodeURIComponent(d)}`
            );
            const payload = await resp.json().catch(() => ({}));
            if (seq !== this._verifySeq) return;
            if (!resp.ok || !payload.success) {
                throw new Error(payload.message || `加载失败 (${resp.status})`);
            }
            const pack = payload.data || {};
            this._lastVerify = pack;
            const s = pack.summary || {};
            const items = this.uniqueVerifyItems(pack.items || []);
            if (!pack.plan_date || !items.length) {
                if (summary) summary.textContent = pack.note || '暂无上一交易日的预案验证记录。';
                if (metrics) metrics.innerHTML = '';
                body.innerHTML = '<tr><td colspan="11" class="dr-empty-cell">暂无</td></tr>';
                return;
            }
            if (summary) {
                summary.textContent = `计划日 ${pack.plan_date}（情绪：${pack.season || '—'}）→ 评估日 ${pack.trade_date} · 默认展示 T+1 并附带 T+3 / T+5（初始宽松口径）。`;
            }
            if (metrics) {
                metrics.innerHTML = `
                    <div class="dr-metric"><span>验证样本</span><strong>${s.total || 0}</strong></div>
                    <div class="dr-metric"><span>总体命中率</span><strong>${s.hit_rate != null ? s.hit_rate.toFixed(1) + '%' : '—'}</strong><em>命中 ${s.hits || 0} / 未中 ${s.misses || 0}</em></div>
                    <div class="dr-metric"><span>可跟踪 T+1 均值</span><strong>${s.track_avg_ret_1 != null ? (s.track_avg_ret_1 > 0 ? '+' : '') + s.track_avg_ret_1.toFixed(2) + '%' : '—'}</strong></div>
                    <div class="dr-metric"><span>可跟踪超额均值</span><strong>${s.track_avg_excess_1 != null ? (s.track_avg_excess_1 > 0 ? '+' : '') + s.track_avg_excess_1.toFixed(2) + '%' : '—'}</strong></div>
                    <div class="dr-metric"><span>避坑命中率</span><strong>${s.avoid_rate != null ? s.avoid_rate.toFixed(1) + '%' : '—'}</strong><em>不追 / 回避</em></div>
                `;
            }
            body.innerHTML = items.map((r) => `<tr>
                <td>${this.stockCell(r)}</td>
                <td>${this.escapeHtml(r.bucket_label || r.bucket || '—')}</td>
                <td>${this.escapeHtml(r.stance || '—')}</td>
                <td class="num">${this.fmt(r.p_sup)}</td>
                <td class="num">${this.fmt(r.p_res)}</td>
                <td class="num">${this.signed(r.ret_1_pct)}</td>
                <td class="num">${this.signed(r.excess_1_pct)}</td>
                <td class="num">${this.signed(r.ret_3_pct)}</td>
                <td class="num">${this.signed(r.ret_5_pct)}</td>
                <td>${this._verifyBadgeHtml(r.outcome)}</td>
                <td>${this.escapeHtml(r.outcome_note || '')}</td>
            </tr>`).join('');
            this._notifyScrollFab();
        } catch (e) {
            if (seq !== this._verifySeq) return;
            if (summary) summary.textContent = (e && e.message) || '预案验证加载失败';
            body.innerHTML = '<tr><td colspan="11" class="dr-empty-cell">加载失败</td></tr>';
        }
    },

    async recomputePlanVerify(backfill30) {
        const btnId = backfill30 ? 'drVerifyBackfillBtn' : 'drVerifyRecomputeBtn';
        const btn = document.getElementById(btnId);
        const summary = document.getElementById('drVerifySummary');
        const prevTxt = btn ? btn.textContent : '';
        if (btn) {
            btn.disabled = true;
            btn.textContent = backfill30 ? '回补中…' : '重算中…';
        }
        try {
            const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
            const d = this._loadedDate || this.tradeDate();
            const q = backfill30
                ? 'days=30'
                : `plan_date=${encodeURIComponent(d)}`;
            const resp = await fetchFn(`${this.API_BASE_URL}/api/market_review/plan_verify/recompute?${q}`, { method: 'POST' });
            const payload = await resp.json().catch(() => ({}));
            if (!resp.ok || !payload.success) {
                throw new Error(payload.message || '重算失败');
            }
            if (backfill30 && window.CommonUtils) {
                const info = payload.data || {};
                CommonUtils.showToast(`已回补 ${info.days_processed || 0} 日（${info.daily_items || 0} 条日预案）`, 'success');
            } else if (summary) {
                summary.textContent = '重算完成，正在刷新…';
            }
            await this.loadPlanVerify();
        } catch (e) {
            if (window.CommonUtils) CommonUtils.showToast((e && e.message) || '重算失败', 'error');
            else if (summary) summary.textContent = (e && e.message) || '重算失败';
        } finally {
            if (btn) {
                btn.disabled = false;
                btn.textContent = prevTxt;
            }
        }
    },

    async loadExtras() {
        const sum = document.getElementById('drPromoSummary');
        const metrics = document.getElementById('drPromoMetrics');
        const tierBody = document.getElementById('drPromoTierBody');
        if (!tierBody) return;
        const d = this._loadedDate || this.tradeDate();
        if (!d) return;
        const seq = ++this._extrasSeq;
        try {
            const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
            const resp = await fetchFn(`${this.API_BASE_URL}/api/market_review/extras/daily?trade_date=${encodeURIComponent(d)}`);
            const payload = await resp.json().catch(() => ({}));
            if (seq !== this._extrasSeq) return;
            if (!resp.ok || !payload.success) throw new Error(payload.message || `加载失败 (${resp.status})`);
            const data = payload.data || {};
            this._lastExtras = data;
            const p = data.promo || {};
            const l = data.lhb || {};
            if (sum) {
                const bits = [];
                if (p.available) bits.push(`涨停 ${p.zt_count} 家，封板稳固率 ${p.solid_rate != null ? p.solid_rate + '%' : '—'}（零炸板 ${p.solid_count} 家，总炸板 ${p.total_breaks} 次）`);
                if (p.overall_promo_rate != null) bits.push(`整体晋级率 ${p.overall_promo_rate}%（对照 ${p.prev_date || '上日'}）`);
                if (l.available) bits.push(`龙虎榜 ${l.stock_count} 只${l.org_net_yi != null ? `，机构净额 ${l.org_net_yi > 0 ? '+' : ''}${l.org_net_yi} 亿` : ''}${l.hot_money_net_yi != null ? `，游资净额 ${l.hot_money_net_yi > 0 ? '+' : ''}${l.hot_money_net_yi} 亿` : ''}`);
                sum.textContent = bits.length ? bits.join('；') + '。' : '当日暂无涨停池或龙虎榜快照数据。';
            }
            if (metrics) {
                metrics.innerHTML = `
                    <div class="dr-metric"><span>封板稳固率</span><strong>${p.solid_rate != null ? p.solid_rate.toFixed(1) + '%' : '—'}</strong><em>零炸板 ${p.solid_count || 0}/${p.zt_count || 0}</em></div>
                    <div class="dr-metric"><span>总炸板次数</span><strong>${p.available ? (p.total_breaks || 0) : '—'}</strong><em>开板 ${p.broken_once_count || 0} 家</em></div>
                    <div class="dr-metric"><span>整体晋级率</span><strong>${p.overall_promo_rate != null ? p.overall_promo_rate.toFixed(1) + '%' : '—'}</strong></div>
                    <div class="dr-metric"><span>龙虎榜机构净额</span><strong>${l.org_net_yi != null ? (l.org_net_yi > 0 ? '+' : '') + l.org_net_yi.toFixed(2) + '亿' : '—'}</strong></div>
                    <div class="dr-metric"><span>龙虎榜游资净额</span><strong>${l.hot_money_net_yi != null ? (l.hot_money_net_yi > 0 ? '+' : '') + l.hot_money_net_yi.toFixed(2) + '亿' : '—'}</strong></div>
                `;
            }
            this.fillBody('drPromoTierBody', 3, (p.tiers || []).map((t) => `<tr>
                <td>${this.escapeHtml(t.label)}</td>
                <td class="num">${t.promoted}/${t.base}</td>
                <td class="num">${t.rate != null ? t.rate.toFixed(1) + '%' : '—'}</td>
            </tr>`));
            this.fillBody('drLhbSeatBody', 3, (l.top_seats || []).map((r) => `<tr>
                <td>${this.escapeHtml(r.seat_name || '—')}</td>
                <td class="num">${this.fmt(r.buy_yi)}</td>
                <td class="num">${this.signed(r.net_yi)}</td>
            </tr>`));
            const lhbRow = (r) => `<tr>
                <td>${this.stockCell(r)}</td>
                <td class="num">${this.signed(r.change_percent)}</td>
                <td class="num">${this.signed(r.net_yi)}</td>
                <td class="num">${this.signed(r.org_net_yi)}</td>
            </tr>`;
            this.fillBody('drLhbBuyBody', 4, (l.top_buy || []).map(lhbRow));
            this.fillBody('drLhbSellBody', 4, (l.top_sell || []).map(lhbRow));
        } catch (e) {
            if (seq !== this._extrasSeq) return;
            if (sum) sum.textContent = (e && e.message) || '封板晋级与龙虎榜加载失败';
            this.fillBody('drPromoTierBody', 3, ['<tr><td colspan="3" class="dr-empty-cell">加载失败</td></tr>']);
            this.fillBody('drLhbSeatBody', 3, ['<tr><td colspan="3" class="dr-empty-cell">加载失败</td></tr>']);
            this.fillBody('drLhbBuyBody', 4, ['<tr><td colspan="4" class="dr-empty-cell">加载失败</td></tr>']);
            this.fillBody('drLhbSellBody', 4, ['<tr><td colspan="4" class="dr-empty-cell">加载失败</td></tr>']);
        }
    },

    async loadJournal() {
        const statsEl = document.getElementById('drJournalStats');
        const tbody = document.getElementById('drJournalTradesBody');
        if (!tbody) return;
        const d = this._loadedDate || this.tradeDate();
        if (!d) return;
        const seq = ++this._journalSeq;
        try {
            const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
            const resp = await fetchFn(`${this.API_BASE_URL}/api/market_review/journal/daily?trade_date=${encodeURIComponent(d)}`);
            const payload = await resp.json().catch(() => ({}));
            if (seq !== this._journalSeq) return;
            if (!resp.ok || !payload.success) throw new Error(payload.message || `加载失败 (${resp.status})`);
            const data = payload.data || {};
            const j = data.journal || {};
            const st = data.stats_recent || {};
            const posEl = document.getElementById('drJournalPos');
            const moodEl = document.getElementById('drJournalMood');
            const refEl = document.getElementById('drJournalReflection');
            if (posEl) posEl.value = j.position_pct != null ? j.position_pct : '';
            if (moodEl) moodEl.value = j.mood_score != null ? String(j.mood_score) : '';
            if (refEl) refEl.value = j.reflection_md || '';
            const discSet = new Set(j.discipline || []);
            document.querySelectorAll('input[name="drDiscipline"]').forEach((c) => { c.checked = discSet.has(c.value); });
            const errSet = new Set(j.error_tags || []);
            document.querySelectorAll('input[name="drErrorTag"]').forEach((c) => { c.checked = errSet.has(c.value); });
            if (statsEl) {
                statsEl.textContent = st.closed_count
                    ? `近 ${st.closed_count} 笔已平仓：胜率 ${st.win_rate != null ? st.win_rate + '%' : '—'} · 累计盈亏 ${st.total_pnl != null ? (st.total_pnl > 0 ? '+' : '') + st.total_pnl.toFixed(2) : '—'} · 均值 ${st.avg_pnl_pct != null ? (st.avg_pnl_pct > 0 ? '+' : '') + st.avg_pnl_pct + '%' : '—'}`
                    : '记录当日仓位、情绪自评、纪律执行与错误归因；暂无已平仓 formal_trades 统计。';
            }
            this.fillBody('drJournalTradesBody', 7, (data.trades_today || []).map((r) => `<tr>
                <td>${this.stockCell(r)}</td>
                <td>${this.escapeHtml(r.source || '—')}</td>
                <td>${this.escapeHtml(r.status || '—')}</td>
                <td class="num">${this.fmt(r.entry_price)}</td>
                <td class="num">${this.fmt(r.exit_price)}</td>
                <td class="num">${this.signed(r.pnl_amount)}</td>
                <td class="num">${this.signed(r.pnl_percent)}</td>
            </tr>`));
        } catch (e) {
            if (seq !== this._journalSeq) return;
            if (statsEl) statsEl.textContent = (e && e.message) || '个人复盘日志加载失败';
            this.fillBody('drJournalTradesBody', 7, ['<tr><td colspan="7" class="dr-empty-cell">加载失败</td></tr>']);
        }
    },

    async saveJournal() {
        const d = this._loadedDate || this.tradeDate();
        const stEl = document.getElementById('drJournalStatus');
        const btn = document.getElementById('drJournalSaveBtn');
        if (!d) return;
        const posRaw = (document.getElementById('drJournalPos') || {}).value;
        const moodRaw = (document.getElementById('drJournalMood') || {}).value;
        const discipline = Array.from(document.querySelectorAll('input[name="drDiscipline"]:checked')).map((c) => c.value);
        const error_tags = Array.from(document.querySelectorAll('input[name="drErrorTag"]:checked')).map((c) => c.value);
        const reflection_md = (document.getElementById('drJournalReflection') || {}).value || '';
        if (btn) btn.disabled = true;
        if (stEl) { stEl.textContent = '保存中…'; stEl.className = 'dr-status is-busy'; }
        try {
            const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
            const resp = await fetchFn(`${this.API_BASE_URL}/api/market_review/journal/daily?trade_date=${encodeURIComponent(d)}`, {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    position_pct: posRaw !== '' ? Number(posRaw) : null,
                    mood_score: moodRaw !== '' ? Number(moodRaw) : null,
                    discipline,
                    error_tags,
                    reflection_md,
                }),
            });
            const payload = await resp.json().catch(() => ({}));
            if (!resp.ok || !payload.success) throw new Error(payload.message || '保存失败');
            if (stEl) { stEl.textContent = '已保存'; stEl.className = 'dr-status is-ok'; }
            if (window.CommonUtils) CommonUtils.showToast(`${d} 个人复盘已保存`, 'success');
        } catch (e) {
            if (stEl) { stEl.textContent = (e && e.message) || '保存失败'; stEl.className = 'dr-status is-error'; }
        } finally {
            if (btn) btn.disabled = false;
        }
    },

    /** 未来 7 日限售解禁：默认按市值降序展示前 N 条，其余折叠，按钮原地展开/收起。 */
    fillCollapsibleRestrictedBody(rows, totalCount) {
        const tbodyId = 'drEvtRestrictedBody';
        const el = document.getElementById(tbodyId);
        const titleEl = document.getElementById('drEvtRestrictedTitle');
        if (!el) return;
        this._clearSectorFoldBtn(tbodyId);
        el.classList.remove('is-expanded');
        const list = Array.isArray(rows) ? rows : [];
        const total = Number(totalCount) || list.length;
        if (titleEl) {
            if (!total) {
                titleEl.textContent = '未来 7 日限售解禁';
            } else if (total > list.length) {
                titleEl.textContent = `未来 7 日限售解禁（共 ${total} 家，已加载前 ${list.length} 家）`;
            } else {
                titleEl.textContent = `未来 7 日限售解禁（共 ${total} 家）`;
            }
        }
        if (!list.length) {
            el.innerHTML = '<tr><td colspan="4" class="dr-empty-cell">暂无</td></tr>';
            return;
        }
        const limit = this.RESTRICTED_LIST_VISIBLE || 15;
        const head = list.slice(0, limit);
        const rest = list.slice(limit);
        const rowHtml = (r, extra) => `<tr${extra ? ' class="dr-sector-extra"' : ''}>
                <td>${this.escapeHtml(r.release_date || '—')}</td>
                <td>${this.stockCell(r)}</td>
                <td class="num">${this.fmt(r.value_yi)}</td>
                <td class="num">${this.fmt(r.float_ratio_pct)}</td>
            </tr>`;
        el.innerHTML =
            head.map((r) => rowHtml(r, false)).join('') +
            rest.map((r) => rowHtml(r, true)).join('');
        if (!rest.length) return;
        const wrap = el.closest('.dr-table-wrap');
        if (!wrap || !wrap.parentElement) return;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'dr-sector-fold-btn';
        btn.dataset.drFoldFor = tbodyId;
        btn.setAttribute('aria-expanded', 'false');
        const collapsedLabel = `展开其余 ${rest.length} 家解禁股`;
        btn.textContent = collapsedLabel;
        btn.addEventListener('click', () => {
            const open = el.classList.toggle('is-expanded');
            btn.textContent = open ? `收起（仅看前 ${limit} 家）` : collapsedLabel;
            btn.setAttribute('aria-expanded', open ? 'true' : 'false');
            this._notifyScrollFab();
        });
        wrap.insertAdjacentElement('afterend', btn);
    },

    async loadEvents() {
        const sumEl = document.getElementById('drEventsSummary');
        const resBody = document.getElementById('drEvtRestrictedBody');
        if (!resBody) return;
        const d = this._loadedDate || this.tradeDate();
        if (!d) return;
        const seq = ++this._eventsSeq;
        try {
            const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
            const resp = await fetchFn(`${this.API_BASE_URL}/api/market_review/events/daily?trade_date=${encodeURIComponent(d)}&horizon_days=7`);
            const payload = await resp.json().catch(() => ({}));
            if (seq !== this._eventsSeq) return;
            if (!resp.ok || !payload.success) throw new Error(payload.message || `加载失败 (${resp.status})`);
            const data = payload.data || {};
            const rs = data.restricted || {};
            const ipo = data.ipo || {};
            const ext = data.external || {};
            if (sumEl) {
                sumEl.textContent = `未来 7 日（${data.trade_date || d} ~ ${data.end_date || ''}）：限售解禁 ${rs.total_count || 0} 家（合计 ${this.fmt(rs.total_value_yi)} 亿），新股事件 ${ipo.count || 0} 只；外盘快照日 ${ext.snapshot_date || '暂无'}。`;
            }
            const fxKey = ['USD/CNY', 'EUR/CNY', 'GBP/CNY', 'EUR/USD', 'USD/JPY', 'AUD/USD', 'HKD/CNY'];
            const fxAll = ext.fx || [];
            const fxShow = fxAll.filter((x) => fxKey.indexOf(x.symbol) >= 0);
            this.fillBody('drExtFxBody', 2, (fxShow.length ? fxShow : fxAll.slice(0, 8)).map((r) => `<tr>
                <td>${this.escapeHtml(r.symbol || r.name || '—')}</td>
                <td class="num">${this.fmt(r.price, 4)}</td>
            </tr>`));
            this.fillBody('drExtHkBody', 3, (ext.hk_indexes || []).map((r) => `<tr>
                <td>${this.escapeHtml(r.name || r.code || '—')}</td>
                <td class="num">${this.fmt(r.close)}</td>
                <td class="num">${this.signed(r.change_percent)}</td>
            </tr>`));
            const fWrap = document.getElementById('drExtFuturesWrap');
            const fRows = ext.futures || [];
            if (fWrap) fWrap.hidden = !fRows.length;
            this.fillBody('drExtFuturesBody', 4, fRows.map((r) => `<tr>
                <td>${this.escapeHtml(r.name || '—')}</td>
                <td>${this.escapeHtml(r.symbol || '—')}</td>
                <td class="num">${this.fmt(r.price)}</td>
                <td class="num">${this.signed(r.change_pct)}</td>
            </tr>`));
            this.fillCollapsibleRestrictedBody(rs.rows || [], rs.total_count);
            this.fillBody('drEvtIpoBody', 4, (ipo.rows || []).map((r) => `<tr>
                <td>${this.stockCell(r)}</td>
                <td>${this.escapeHtml(r.apply_date || '—')}</td>
                <td>${this.escapeHtml(r.listing_date || '—')}</td>
                <td class="num">${this.fmt(r.issue_price)}</td>
            </tr>`));
        } catch (e) {
            if (seq !== this._eventsSeq) return;
            if (sumEl) sumEl.textContent = (e && e.message) || '事件与外部变量加载失败';
            this.fillBody('drExtFxBody', 2, ['<tr><td colspan="2" class="dr-empty-cell">加载失败</td></tr>']);
            this.fillBody('drExtHkBody', 3, ['<tr><td colspan="3" class="dr-empty-cell">加载失败</td></tr>']);
            this.fillBody('drExtFuturesBody', 4, ['<tr><td colspan="4" class="dr-empty-cell">加载失败</td></tr>']);
            this._clearSectorFoldBtn('drEvtRestrictedBody');
            this.fillBody('drEvtRestrictedBody', 4, ['<tr><td colspan="4" class="dr-empty-cell">加载失败</td></tr>']);
            this.fillBody('drEvtIpoBody', 4, ['<tr><td colspan="4" class="dr-empty-cell">加载失败</td></tr>']);
        }
    },

    async collectEvents(includeFutures) {
        const btn = document.getElementById(includeFutures ? 'drEventsFuturesBtn' : 'drEventsCollectBtn');
        const prevTxt = btn ? btn.textContent : '';
        if (btn) {
            btn.disabled = true;
            btn.textContent = includeFutures ? '启动中…' : '采集中…';
        }
        try {
            const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
            const d = this._loadedDate || this.tradeDate();
            const resp = await fetchFn(
                `${this.API_BASE_URL}/api/market_review/events/collect?trade_date=${encodeURIComponent(d)}&include_futures=${includeFutures ? 'true' : 'false'}`,
                { method: 'POST' }
            );
            const payload = await resp.json().catch(() => ({}));
            if (!resp.ok || !payload.success) throw new Error(payload.message || '采集失败');
            if (window.CommonUtils) {
                CommonUtils.showToast(
                    includeFutures ? '已后台启动全球期货采集，约 1-2 分钟后刷新' : '事件日历与外汇采集完成',
                    'success'
                );
            }
            if (!includeFutures) await this.loadEvents();
        } catch (e) {
            if (window.CommonUtils) CommonUtils.showToast((e && e.message) || '采集失败', 'error');
        } finally {
            if (btn) {
                btn.disabled = false;
                btn.textContent = prevTxt;
            }
        }
    },

    applyTemplate() {
        const vpEl = document.getElementById('drViewpoint');
        const adEl = document.getElementById('drAdvice');
        if (!vpEl || !adEl) return;
        if ((vpEl.value.trim() || adEl.value.trim()) && !window.confirm('编辑器已有内容，套用模板将覆盖当前文本（未保存），是否继续？')) {
            return;
        }
        const d = this.data || {};
        const rules = d.rules_json || {};
        const env = rules.market_env || {};
        const breadth = env.breadth || {};
        const main = ((d.mainline_json || {}).sector || {}).main || {};
        const p = (this._lastExtras || {}).promo || {};
        const vs = (this._lastVerify || {}).summary || {};
        const pos = (document.getElementById('drJournalPos') || {}).value || '未填';
        const disc = Array.from(document.querySelectorAll('input[name="drDiscipline"]:checked')).map((c) => c.value);
        const vp = [
            `### 1. 市场环境（${this._loadedDate || this.tradeDate()}）`,
            `- 成交额：${this.fmt(d.vol_trillion)} 万亿；涨跌家数：${breadth.up_count ?? '--'}/${breadth.down_count ?? '--'}；涨停 ${d.limit_up_count ?? '--'} / 跌停 ${breadth.limit_down_count ?? '--'}。`,
            `- 情绪季节：${d.season || '--'}；连板高度 ${d.height ?? '--'} 板；硬门槛 ${(d.hard_gates && d.hard_gates.rate) || '--'}。`,
            p.available ? `- 封板稳固率：${p.solid_rate != null ? p.solid_rate + '%' : '--'}；整体晋级率：${p.overall_promo_rate != null ? p.overall_promo_rate + '%' : '--'}。` : '',
            '',
            '### 2. 主线与资金',
            main.board_name ? `- 主线：${main.board_name}（涨跌 ${this.fmt(main.change_percent)}%，净流入 ${this.fmt(this.yiValue(main), 1)} 亿）。` : '- 主线：暂无明确主线，注意轮动。',
            '',
            '### 3. 昨日预案验证',
            vs.total ? `- 样本 ${vs.total} 条，命中率 ${vs.hit_rate != null ? vs.hit_rate + '%' : '--'}，可跟踪 T+1 均值 ${vs.track_avg_ret_1 != null ? vs.track_avg_ret_1 + '%' : '--'}。` : '- 昨日预案验证待补充。',
        ].filter(Boolean).join('\n');
        const ad = [
            '### 1. 仓位基调',
            `- 当前收盘仓位：${pos}%；次日建议仓位上限：【待填写】%。`,
            '',
            '### 2. 次日预案（触发条件）',
            '- 进攻条件：放量且主线核心回踩不破支撑时低吸。',
            '- 防守条件：跌破关键支撑或情绪转弱时减仓/空仓。',
            '',
            '### 3. 纪律与风险',
            `- 今日已执行纪律：${disc.length ? disc.join('、') : '待勾选'}。`,
            '- 不做清单：不追高位加速板，不逆势扛单。',
        ].join('\n');
        vpEl.value = vp;
        adEl.value = ad;
        this._setDirty(true);
    },

    async renderStockStartup(stockStartup) {
        const summary = document.getElementById('drStockStartupSummary');
        const disclaimer = document.getElementById('drStockStartupDisclaimer');
        const body = document.getElementById('drStockStartupBody');
        if (!body) return;
        if (!stockStartup) {
            if (summary) summary.textContent = '这份复盘还没有个股启动观察，重算当日复盘后显示。';
            if (disclaimer) disclaimer.textContent = '';
            body.innerHTML = '<tr><td colspan="12" class="dr-empty-cell">暂无</td></tr>';
            this._stockStartupRowsByCode = Object.create(null);
            return;
        }
        if (summary) summary.textContent = stockStartup.summary || '';
        if (disclaimer) disclaimer.textContent = stockStartup.disclaimer || '';
        const rows = stockStartup.rows || [];
        if (!rows.length) {
            body.innerHTML = '<tr><td colspan="12" class="dr-empty-cell">暂无</td></tr>';
            this._stockStartupRowsByCode = Object.create(null);
            return;
        }
        await this.refreshStockStartupObserved();
        const byCode = Object.create(null);
        rows.forEach((r) => {
            const code = String((r && r.code) || '').trim();
            if (code) byCode[code] = r;
        });
        this._stockStartupRowsByCode = byCode;
        body.innerHTML = rows
            .map(
                (r) => `<tr class="${this.isStartupStance(r.stance) ? 'dr-row-startup' : ''}">
                    <td>${this.stockCell(r)}</td>
                    <td>${this.stanceCellHtml(r.stance)}</td>
                    <td>${this.escapeHtml(r.reason || '')}</td>
                    <td>${r.board_code ? this.boardLinkHtml('industry', r) : this.escapeHtml(r.board_name || '—')}</td>
                    <td>${this.escapeHtml(r.board_signal || '—')}</td>
                    <td>${this.escapeHtml(r.structure_label || '—')}</td>
                    <td>${this.escapeHtml(this.gmsSideZh(r.gms_side))}</td>
                    <td class="num">${this.fmt(r.rs_rating, 0)}</td>
                    <td class="num">${this.fmt(r.volume_ratio)}</td>
                    <td class="num">${this.signed(this.yiValue(r), 1)}</td>
                    <td>${this.escapeHtml(r.note || '')}</td>
                    <td class="dr-op-cell">${this.stockStartupObserveBtn(r)}</td>
                </tr>`
            )
            .join('');
        this.bindStockStartupObserve(body);
    },

    boardLinkHtml(kind, row) {
        const code = String((row && row.board_code) || '').trim();
        const name = String((row && (row.board_name || row.board_code)) || '').trim() || '--';
        if (!code) return this.escapeHtml(name);
        const href = this.boardDetailHref(kind, code, name);
        return `<a class="dr-board-link" href="${this.escapeHtml(href)}" target="_blank" rel="noopener noreferrer" title="打开板块详情">${this.escapeHtml(name)}</a>`;
    },

    renderPicks(picks) {
        const disclaimer = document.getElementById('drPicksDisclaimer');
        const note = document.getElementById('drPicksNote');
        if (!picks) {
            if (disclaimer) disclaimer.textContent = '重算后生成明日个股。规则合成参考，非投资建议。';
            if (note) note.textContent = '';
            this.fillBody('drNoChaseBody', 8, []);
            this.fillBody('drTrackBody', 13, []);
            this.fillBody('drSidelineBody', 5, []);
            this.fillBody('drAvoidBody', 3, []);
            this.fillBody('drZhabBody', 10, []);
            return;
        }
        const pickMap = Object.create(null);
        []
            .concat(picks.no_chase || [], picks.track || [], picks.sideline || [], picks.avoid || [])
            .concat((picks.zhab && picks.zhab.breakout) || [], (picks.zhab && picks.zhab.setup) || [])
            .forEach((r) => {
                const c = String((r && r.code) || '').trim();
                if (c && !pickMap[c]) pickMap[c] = r;
            });
        this._picksRowsByCode = pickMap;
        const RCp = window.ReviewCommon;
        const obsBtn = (r, bucket) => (RCp ? RCp.observeBtnHtml(r, bucket, '加入交易观察（来源：每日复盘明日个股）') : '—');
        if (disclaimer) disclaimer.textContent = picks.disclaimer || '规则合成参考，非投资建议。';
        if (note) note.textContent = picks.note || '';
        this.fillBody(
            'drNoChaseBody',
            8,
            (picks.no_chase || []).map(
                (r) => `<tr>
                    <td>${this.stockCell(r)}</td>
                    <td class="num">${r.board_count == null ? '--' : this.escapeHtml(r.board_count)}</td>
                    <td class="num">${this.fmt(r.seal_yi)}</td>
                    <td class="num">${r.break_count == null ? '--' : this.escapeHtml(r.break_count)}</td>
                    <td>${this.escapeHtml(r.limit_band || '--')}</td>
                    <td>${this.escapeHtml(r.stance || '--')}</td>
                    <td>${this.escapeHtml(r.trigger || '--')}</td>
                    <td class="dr-op-cell">${obsBtn(r, 'no_chase')}</td>
                </tr>`
            )
        );
        this.fillBody(
            'drTrackBody',
            13,
            (picks.track || []).map((r) => {
                let stance = r.stance || '--';
                if (r.brief_stance) stance += `（简报${r.brief_stance}）`;
                return `<tr>
                    <td>${this.stockCell(r)}</td>
                    <td>${this.escapeHtml(r.concept || '--')}</td>
                    <td>${this.escapeHtml((r.strategies || []).join('、') || '--')}</td>
                    <td>${this.escapeHtml(stance)}</td>
                    <td class="num">${this.fmt(r.p_sup)}</td>
                    <td class="num">${this.fmt(r.p_res)}</td>
                    <td>${this.escapeHtml(r.trigger || '--')}</td>
                    <td>${this.escapeHtml(r.pattern || '--')}</td>
                    <td>${this.escapeHtml(r.macd || '--')}</td>
                    <td class="num">${this.fmt(r.rsi)}</td>
                    <td>${this.escapeHtml(r.kdj || '--')}</td>
                    <td>${this.escapeHtml(r.trend || '--')}</td>
                    <td class="dr-op-cell">${obsBtn(r, 'track')}</td>
                </tr>`;
            })
        );
        this.fillBody(
            'drSidelineBody',
            5,
            (picks.sideline || []).map(
                (r) => `<tr>
                    <td>${this.stockCell(r)}</td>
                    <td>${this.escapeHtml(r.industry || '--')}</td>
                    <td class="num">${this.signed(r.change_percent)}</td>
                    <td>${this.escapeHtml(r.stance || '只观察')}</td>
                    <td class="dr-op-cell">${obsBtn(r, 'sideline')}</td>
                </tr>`
            )
        );
        this.fillBody(
            'drAvoidBody',
            3,
            (picks.avoid || []).map(
                (r) => `<tr>
                    <td>${this.stockCell(r)}</td>
                    <td>${this.escapeHtml(r.reason || '--')}</td>
                    <td>回避</td>
                </tr>`
            )
        );
        const zhab = picks.zhab && typeof picks.zhab === 'object' ? picks.zhab : {};
        const occupied = new Set();
        []
            .concat(picks.no_chase || [], picks.track || [], picks.sideline || [], picks.avoid || [])
            .forEach((r) => {
                const c = String((r && r.code) || '').trim();
                if (c) occupied.add(c);
            });
        const zhabSeen = new Set();
        const zhabRows = [].concat(zhab.breakout || [], zhab.setup || []).filter((r) => {
            const c = String((r && r.code) || '').trim();
            if (!c || occupied.has(c) || zhabSeen.has(c)) return false;
            zhabSeen.add(c);
            return true;
        });
        this.fillBody(
            'drZhabBody',
            10,
            zhabRows.map((r) => {
                const stage = r.signal_type === 'breakout' ? '突破确认' : '蓄势观察';
                return `<tr>
                    <td>${this.stockCell(r)}</td>
                    <td>${this.escapeHtml(stage)}</td>
                    <td>${this.escapeHtml(r.zt_date || '--')}</td>
                    <td class="num">${r.consol_days == null ? '--' : this.escapeHtml(r.consol_days)}</td>
                    <td class="num">${this.fmt(r.box_low != null ? r.box_low : r.zt_mid)}</td>
                    <td class="num">${this.fmt(r.box_high)}</td>
                    <td>${this.escapeHtml(r.stance || '--')}</td>
                    <td>${this.escapeHtml(r.trigger || '--')}</td>
                    <td class="num">${this.fmt(r.score)}</td>
                    <td class="dr-op-cell">${obsBtn(r, 'zhab')}</td>
                </tr>`;
            })
        );
    },

    render(data) {
        if (!data) return this.renderEmpty();
        const metrics = document.getElementById('drMetrics');
        const rules = data.rules_json || {};
        const env = rules.market_env || {};
        const breadth = env.breadth || {};
        const zones = rules.curve_zones || {};
        if (metrics) {
            const loHint = this.curveHint(data, 'lo');
            const hiHint = this.curveHint(data, 'hi');
            const spHint = this.curveHint(data, 'sp');
            const delta = env.vol_delta_yi;
            let deltaTxt = '--';
            if (delta != null && delta !== '') {
                const n = Number(delta);
                deltaTxt = `${n > 0 ? '+' : ''}${this.fmt(n, 0)}`;
            }
            const perCapita = this.perCapita(breadth.trin);
            metrics.innerHTML = `
              <div class="dr-metric"><span>Vol(万亿)</span><strong>${this.fmt(data.vol_trillion)}</strong></div>
              <div class="dr-metric"><span>较昨日(亿)</span><strong>${deltaTxt}</strong></div>
              <div class="dr-metric"><span>涨停</span><strong>${this.fmt(data.limit_up_count, 0)}</strong></div>
              <div class="dr-metric"><span>跌停</span><strong>${breadth.limit_down_count == null ? '--' : breadth.limit_down_count}</strong></div>
              <div class="dr-metric"><span>平盘</span><strong>${breadth.flat_count == null ? '--' : breadth.flat_count}</strong></div>
              <div class="dr-metric"><span>上涨/下跌</span><strong>${this.breadthText(data)}</strong></div>
              <div class="dr-metric"><span>上涨占比</span><strong>${this.pctRatio(breadth.up_ratio)}</strong></div>
              <div class="dr-metric"><span>涨额占比</span><strong>${this.pctRatio(breadth.up_amount_ratio)}</strong></div>
              <div class="dr-metric"><span>额价差</span><strong>${this.spreadPp(breadth.amount_spread)}</strong></div>
              <div class="dr-metric"><span>阿姆士TRIN</span><strong>${this.fmt(breadth.trin)}</strong>${perCapita ? `<em>人均${this.escapeHtml(perCapita)}倍</em>` : ''}</div>
              <div class="dr-metric"><span>CB连板</span><strong>${this.fmt(data.cb_count, 0)}</strong></div>
              <div class="dr-metric"><span>高度H</span><strong>${this.fmt(data.height, 0)}</strong></div>
              <div class="dr-metric"><span>昨连板收益%</span><strong>${this.fmt(data.prev_cb_return)}</strong></div>
              <div class="dr-metric"><span>Lo</span><strong>${this.fmt(data.lo_value)}</strong>${loHint ? `<em>${this.escapeHtml(loHint)}</em>` : ''}</div>
              <div class="dr-metric"><span>Hi</span><strong>${this.fmt(data.hi_value)}</strong>${hiHint ? `<em>${this.escapeHtml(hiHint)}</em>` : ''}</div>
              <div class="dr-metric"><span>Sp</span><strong>${this.fmt(data.sp_value)}</strong>${spHint ? `<em>${this.escapeHtml(spHint)}</em>` : ''}</div>
              <div class="dr-metric"><span>季节</span><strong>${data.season || '--'}</strong></div>
              <div class="dr-metric"><span>盘面</span><strong>${this.escapeHtml((rules.tape && rules.tape.label) || '--')}</strong></div>
              <div class="dr-metric"><span>恐贪</span><strong>${env.fgi && env.fgi.score != null ? this.fmt(env.fgi.score, 1) : '--'}</strong>${env.fgi && env.fgi.label ? `<em>${this.escapeHtml(env.fgi.label)}</em>` : ''}</div>
              <div class="dr-metric"><span>口径</span><strong>${data.limit_source || '--'}</strong></div>
            `;
        }

        const envSum = document.getElementById('drEnvSummary');
        if (envSum) {
            let line = `成交额 ${this.fmt(env.vol_trillion != null ? env.vol_trillion : data.vol_trillion)} 万亿`;
            if (env.vol_delta_yi != null && env.vol_delta_yi !== '') {
                const n = Number(env.vol_delta_yi);
                const verb = n > 0 ? '放量' : n < 0 ? '缩量' : '变化';
                line += `，较昨日${verb} ${this.fmt(Math.abs(n), 0)} 亿`;
            }
            if (env.above_2t) line += '，站上 2 万亿';
            line += `。上涨 ${breadth.up_count == null ? '--' : breadth.up_count} 家，下跌 ${breadth.down_count == null ? '--' : breadth.down_count} 家，平盘 ${breadth.flat_count == null ? '--' : breadth.flat_count} 家；涨停 ${data.limit_up_count == null ? '--' : data.limit_up_count}，跌停 ${breadth.limit_down_count == null ? '--' : breadth.limit_down_count}。`;
            const clause = this.breadthClause(breadth);
            if (clause) line += ` ${clause}`;
            envSum.textContent = line;
        }
        const marginSum = document.getElementById('drMarginSummary');
        if (marginSum) {
            const m = env.margin || {};
            if (m.available) {
                const yi = (v) => {
                    if (v == null || Number.isNaN(Number(v))) return '--';
                    return (Number(v) / 1e8).toFixed(0);
                };
                let ml = `两融（披露日 ${m.trade_date || '--'}）：融资余额 ${yi(m.rzye_sum)} 亿`;
                if (m.rzye_delta != null) {
                    const dlt = Number(m.rzye_delta) / 1e8;
                    ml += `，较上日 ${dlt > 0 ? '+' : ''}${dlt.toFixed(0)} 亿`;
                }
                if (m.rz_net_sum != null) {
                    const net = Number(m.rz_net_sum) / 1e8;
                    ml += `；融资净买入合计 ${net > 0 ? '+' : ''}${net.toFixed(0)} 亿`;
                }
                ml += `（${m.stock_count || '--'} 只）。`;
                const repay = (m.top_repay || [])
                    .slice(0, 5)
                    .map((r) => r.name || r.code)
                    .filter(Boolean);
                if (repay.length) ml += ` 净偿还靠前：${repay.join('、')}。`;
                ml += m.disclaimer
                    ? ` ${m.disclaimer}`
                    : ' 旁证不能证明机构爆仓。';
                marginSum.textContent = ml;
                const link = document.createElement('a');
                link.className = 'dr-inline-link';
                link.href = 'analysis.html?tab=market-analysis#maMarginSection';
                link.textContent = ' 查看两融排行明细 →';
                marginSum.appendChild(link);
                marginSum.hidden = false;
            } else {
                marginSum.textContent = m.error
                    ? `两融：${m.error}`
                    : '两融：暂无披露数据（T+1，可重算后刷新）。';
                const link = document.createElement('a');
                link.className = 'dr-inline-link';
                link.href = 'analysis.html?tab=market-analysis#maMarginSection';
                link.textContent = ' 查看两融排行 →';
                marginSum.appendChild(link);
                marginSum.hidden = false;
            }
        }
        const fgi = env.fgi || {};
        const fgiSum = document.getElementById('drFgiSummary');
        const fgiWrap = document.getElementById('drFgiTableWrap');
        const fgiNames = {
            momentum: '动量(上证涨跌)',
            breadth: '宽度(上涨占比)',
            volume: '量能',
            leverage: '杠杆(两融)',
            limit_ratio: '涨跌停结构',
            trin_inv: '阿姆士(反向)',
            dual_curve: '双曲线',
            prev_cb: '昨连板溢价',
        };
        if (fgiSum) {
            if (fgi.available && fgi.score != null) {
                let fl = `恐惧贪婪指数 ${this.fmt(fgi.score, 1)}（${fgi.label || '—'}），有效分项 ${fgi.component_count != null ? fgi.component_count : '—'}，历史 ${fgi.hist_days != null ? fgi.hist_days : '—'} 日。`;
                if (fgi.note) fl += ` ${fgi.note}`;
                if (fgi.disclaimer) fl += ` ${fgi.disclaimer}`;
                fgiSum.textContent = fl;
            } else {
                fgiSum.textContent = fgi.error
                    ? `恐惧贪婪：${fgi.error}`
                    : (fgi.note || '恐惧贪婪：样本不足或暂无读数（重算日复盘后生成）。');
            }
        }
        if (fgiWrap) {
            const comps = fgi.components || {};
            const rows = Object.keys(fgiNames)
                .filter((k) => comps[k] != null)
                .map(
                    (k) => `<tr><td>${this.escapeHtml(fgiNames[k])}</td><td class="num">${this.fmt(comps[k], 1)}</td></tr>`
                );
            fgiWrap.hidden = !rows.length;
            this.fillBody('drFgiBody', 2, rows);
        }
        const series = env.breadth_series || [];
        const seriesN = env.breadth_series_days || series.length || 10;
        const hint = document.getElementById('drBreadthHint');
        if (hint) {
            hint.textContent = series.length
                ? `近 ${seriesN} 日宽广度 / 阿姆士（实线 TRIN，虚线上涨占比；TRIN 基准线=1，成交额口径）`
                : '宽广度 / 阿姆士：暂无近 N 日序列（可「重算」生成）';
        }
        this.renderBreadthSpark(series);
        this.fillBody(
            'drBreadthSeriesBody',
            7,
            series.map(
                (pt) => `<tr>
                    <td>${this.escapeHtml(pt.trade_date || '--')}</td>
                    <td class="num">${pt.up_count == null ? '--' : this.escapeHtml(pt.up_count)}</td>
                    <td class="num">${pt.down_count == null ? '--' : this.escapeHtml(pt.down_count)}</td>
                    <td class="num">${this.pctRatio(pt.up_ratio)}</td>
                    <td class="num">${this.pctRatio(pt.up_amount_ratio)}</td>
                    <td class="num">${this.spreadPp(pt.amount_spread)}</td>
                    <td class="num">${this.fmt(pt.trin)}</td>
                </tr>`
            )
        );
        const indexes = env.indexes || [];
        this.fillBody(
            'drIndexBody',
            6,
            indexes.map(
                (idx) => `<tr>
                    <td>${this.escapeHtml(idx.name || idx.ts_code || '--')}</td>
                    <td class="num">${this.fmt(idx.close)}</td>
                    <td class="num">${this.signed(idx.pct_chg)}</td>
                    <td class="num">${this.fmt(idx.amount_yi, 0)}</td>
                    <td class="num">${this.fmt(idx.gap_to_high20, 0)}</td>
                    <td>${this.escapeHtml(idx.note || '--')}</td>
                </tr>`
            )
        );

        const gates = (data.hard_gates && data.hard_gates.items) || [];
        const gBody = document.getElementById('drGatesBody');
        if (gBody) {
            gBody.innerHTML = gates.length
                ? gates
                      .map(
                          (g) => `<tr>
                    <td>${this.escapeHtml(g.id)}</td><td>${this.escapeHtml(g.name || '')}</td><td>${this.escapeHtml(g.standard || '')}</td>
                    <td class="num">${this.fmt(g.value)}</td>
                    <td class="${g.passed ? 'is-ok' : 'is-bad'}">${g.passed ? '达标' : '不达标'}</td>
                  </tr>`
                      )
                      .join('')
                : '<tr><td colspan="5" class="dr-empty-cell">暂无</td></tr>';
        }
        const rateEl = document.getElementById('drGatesRate');
        if (rateEl) rateEl.textContent = (data.hard_gates && data.hard_gates.rate) || '--';

        const rows = (data.mainline_json && data.mainline_json.rows) || [];
        const mBody = document.getElementById('drMainlineBody');
        if (mBody) {
            mBody.innerHTML = rows.length
                ? rows
                      .map(
                          (r) => `<tr>
                    <td>${this.boardLinkHtml(r.board_type || 'concept', r)}</td>
                    <td class="num">${this.escapeHtml(r.hits_10d)}</td>
                    <td>${this.escapeHtml(r.tier_label || '')}</td>
                    <td>${this.escapeHtml(r.today_status || '')}</td>
                    <td>${this.escapeHtml(r.echelon || '')}</td>
                  </tr>`
                      )
                      .join('')
                : '<tr><td colspan="5" class="dr-empty-cell">暂无</td></tr>';
        }
        const mSum = document.getElementById('drMainlineSummary');
        if (mSum) mSum.textContent = (data.mainline_json && data.mainline_json.summary) || '';

        const ind = (data.mainline_json && data.mainline_json.industry_confirm) || {};
        const iBody = document.getElementById('drIndustryConfirmBody');
        if (iBody) {
            const iRows = ind.rows || [];
            iBody.innerHTML = iRows.length
                ? iRows
                      .map(
                          (r) => `<tr>
                    <td>${this.boardLinkHtml('industry', r)}</td>
                    <td>${this.escapeHtml(r.reason_text || '')}</td>
                    <td class="num">${this.signed(r.change_percent)}</td>
                    <td class="num">${this.signed(this.yiValue(r), 1)}</td>
                  </tr>`
                      )
                      .join('')
                : '<tr><td colspan="4" class="dr-empty-cell">暂无</td></tr>';
        }
        const iSum = document.getElementById('drIndustryConfirmSummary');
        if (iSum) iSum.textContent = ind.summary || '';
        this.renderStartup(data.mainline_json && data.mainline_json.startup);
        this.renderStockStartup(data.mainline_json && data.mainline_json.stock_startup);
        this.loadSmcTradeGrade();
        this.loadPlanVerify();
        this.loadExtras();
        this.loadJournal();
        this.loadEvents();

        const sector = (data.mainline_json && data.mainline_json.sector) || {};
        const main = sector.main || {};
        const sides = (sector.sidelines || []).map((s) => s && s.board_name).filter(Boolean);
        const mainSide = document.getElementById('drMainSide');
        if (mainSide) {
            if (main.board_name) {
                const side = sides.length ? `支线：${this.escapeHtml(sides.join('、'))}。` : '';
                let crowd = '';
                if (main.crowding != null) {
                    crowd = `，拥挤度 ${this.fmt(main.crowding, 1)}`;
                    if (main.high_crowding) crowd += '（高）';
                }
                mainSide.innerHTML = `当日主线：${this.escapeHtml(main.board_name)}，涨跌幅 ${this.signed(main.change_percent)}%，净流入 ${this.signed(this.yiValue(main), 1)} 亿${crowd}。${side}`;
            } else {
                mainSide.textContent = '当日主线不明确。';
            }
        }
        const crowding = sector.crowding || {};
        const crowdSum = document.getElementById('drCrowdingSummary');
        if (crowdSum) {
            if (crowding.available) {
                let cl = `高拥挤（≥${crowding.threshold != null ? crowding.threshold : 80}）行业 ${crowding.high_count != null ? crowding.high_count : 0} 个 / 覆盖 ${crowding.board_count != null ? crowding.board_count : 0} 个。`;
                if (crowding.disclaimer) cl += ` ${crowding.disclaimer}`;
                crowdSum.textContent = cl;
            } else {
                crowdSum.textContent = crowding.error
                    ? `板块拥挤度：${crowding.error}`
                    : (crowding.note || '板块拥挤度：暂无数据（需行业资金流；重算日复盘后生成）。');
            }
        }
        this.fillBody(
            'drCrowdingBody',
            7,
            (crowding.rows || []).map((r) => {
                const name = r.board_code
                    ? this.boardLinkHtml('industry', r)
                    : this.escapeHtml(r.board_name || '--');
                const flag = r.high_crowding ? ' ⚠' : '';
                return `<tr>
                    <td>${name}${flag}</td>
                    <td class="num">${this.fmt(r.crowding, 1)}</td>
                    <td class="num">${this.fmt(r.amount_share_pct)}</td>
                    <td class="num">${this.fmt(r.amount_share_percentile, 1)}</td>
                    <td class="num">${this.fmt(r.rel_volume_percentile, 1)}</td>
                    <td class="num">${this.signed(r.change_percent)}</td>
                    <td class="num">${this.signed(r.main_net_inflow_yi, 1)}</td>
                </tr>`;
            })
        );
        this.fillCollapsibleSectorBody('drLeadersBody', sector.leaders, 'up');
        this.fillCollapsibleSectorBody('drLaggardsBody', sector.laggards, 'down');
        const rot = sector.rotation || {};
        const rotEl = document.getElementById('drRotation');
        if (rotEl) {
            const dropped = rot.dropped || [];
            const fresh = rot.new_inflow || [];
            const bits = [];
            if (dropped.length) bits.push('昨日上榜今日跌出：' + dropped.join('、') + '。');
            if (fresh.length) {
                bits.push(
                    '今日新进且净流入居前：' +
                        fresh.map((r) => `${r.board_name}（${this.fmtYi(r)}亿）`).join('、') +
                        '。'
                );
            }
            rotEl.textContent = bits.join('') || '暂无轮动对照。';
        }
        this.fillBody('drCapitalInBody', 2, this.flowRows(sector.capital_in));
        this.fillBody('drCapitalOutBody', 2, this.flowRows(sector.capital_out));
        const ladderEl = document.getElementById('drLadder');
        if (ladderEl) {
            const ladder = sector.ladder;
            if (!ladder) {
                ladderEl.textContent = '暂无连板梯队。';
            } else {
                const hs = sector.height_stock || {};
                const hot = hs.name
                    ? `<span class="dr-chip dr-chip--hot">最高板 ${this.stockCell(hs)} ${hs.board_count}板</span>`
                    : '';
                ladderEl.innerHTML = `
                    <span class="dr-chip">2板 <b>${ladder.b2 || 0}</b></span>
                    <span class="dr-chip">3板 <b>${ladder.b3 || 0}</b></span>
                    <span class="dr-chip">4板及以上 <b>${ladder.b4plus || 0}</b></span>
                    ${hot}`;
            }
        }
        const mlEl = document.getElementById('drMarketLeader');
        if (mlEl) {
            const ml = sector.market_leader;
            const cf = sector.capital_focus;
            const bits = [];
            if (ml && ml.name) {
                const same = ml.same_as_capital_focus ? '，兼资金焦点' : '';
                const reason = (ml.reasons || []).join('；') || '--';
                bits.push(
                    `市场总龙头：${this.stockCell(ml)} ${ml.board_count == null ? '' : ml.board_count + '板'}${same}。理由：${this.escapeHtml(reason)}。`
                );
                const alts = ml.alternates || [];
                if (alts.length) {
                    bits.push(
                        '备选：' +
                            alts
                                .map(
                                    (a) =>
                                        `${this.stockCell(a)}（${a.board_count == null ? '--' : a.board_count}板）`
                                )
                                .join('、') +
                            '。'
                    );
                }
            } else {
                bits.push('市场总龙头：当日无涨停，暂不定总龙头。');
            }
            if (cf && cf.name && !(ml && ml.same_as_capital_focus)) {
                const yi =
                    cf.net_inflow_yi == null ? '--' : this.fmt(cf.net_inflow_yi);
                const zt = cf.is_limit_up ? '（当日涨停）' : '（未涨停）';
                bits.push(`资金焦点：${this.stockCell(cf)}，净流入 ${yi} 亿${zt}。`);
            }
            mlEl.innerHTML = bits.join(' ');
        }
        this.fillBody(
            'drSealBody',
            4,
            (sector.seal_leaders || []).map(
                (r) => `<tr>
                    <td>${this.stockCell(r)}</td>
                    <td class="num">${this.signed(r.change_percent)}</td>
                    <td class="num">${r.seal_yi == null ? '--' : this.fmt(r.seal_yi)}</td>
                    <td class="num">${r.board_count == null ? '--' : r.board_count}</td>
                </tr>`
            )
        );
        this.fillBody(
            'drFlowBody',
            2,
            (sector.flow_top || []).map(
                (r) => `<tr><td>${this.stockCell(r)}</td><td class="num">${this.signed(r.net_inflow_yi)}</td></tr>`
            )
        );
        this.fillBody(
            'drMainFlowBody',
            2,
            (sector.main_flow_top || []).map(
                (r) => `<tr><td>${this.stockCell(r)}</td><td class="num">${this.signed(r.net_inflow_yi)}</td></tr>`
            )
        );

        const sentiment = rules.sentiment || {};
        const curveEl = document.getElementById('drCurveNote');
        if (curveEl) {
            const note = data.percentile_note || zones.percentile_note || '';
            const summaryTxt = zones.summary || (note === '样本不足' ? '阈值未校准' : '');
            curveEl.textContent = summaryTxt
                ? `Lo/Hi/Spread 区间：${summaryTxt}${note ? '（' + note + '）' : ''}`
                : '';
        }
        const factsEl = document.getElementById('drSentimentFacts');
        if (factsEl) {
            const facts = sentiment.facts || [];
            factsEl.innerHTML = facts.length
                ? facts.map((t) => `<li>${this.escapeHtml(t)}</li>`).join('')
                : '<li>暂无</li>';
        }
        const watchEl = document.getElementById('drSentimentWatch');
        if (watchEl) {
            const watch = sentiment.watch || [];
            watchEl.innerHTML = watch.length
                ? watch.map((t) => `<li>${this.escapeHtml(t)}</li>`).join('')
                : '<li>暂无</li>';
        }
        this.renderPicks(rules.picks);

        const summary = document.getElementById('drTrendSummary');
        if (summary) summary.textContent = rules.summary || '';
        const vp = document.getElementById('drViewpoint');
        if (vp) vp.value = data.viewpoint_md || '';
        const ad = document.getElementById('drAdvice');
        if (ad) ad.value = data.advice_md || '';
        this._setDirty(false);
        if (window.ReviewCommon) {
            window.ReviewCommon.refreshObservedCodes().then(() => this._markObservedButtons());
        }
        this._notifyScrollFab();
    },
};

window.DailyReviewPage = DailyReviewPage;
