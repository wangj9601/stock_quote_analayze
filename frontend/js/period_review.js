// 每周 / 每月复盘
function createPeriodReview(kind, prefix) {
    const nxt = kind === 'month' ? '下月' : '下周';
    const panelId = kind === 'month' ? 'monthly-review' : 'weekly-review';
    return {
        API_BASE_URL: typeof API_BASE_URL !== 'undefined' ? API_BASE_URL : '',
        kind,
        prefix,
        data: null,
        _loadedAnchor: null,
        _seq: 0,
        _stockStartupObserved: new Set(),
        _stockStartupRowsByCode: Object.create(null),

        init() {
            const dateEl = document.getElementById(prefix + 'TradeDate');
            if (dateEl && !dateEl.value) {
                const d = new Date();
                d.setDate(d.getDate() - 1);
                dateEl.value = localDate(d);
            }
            this._bind('LoadBtn', () => this.load());
            this._bind('ComputeBtn', () => this.compute());
            this._bind('SaveBtn', () => this.save());
            this._bind('ExportPdfBtn', () => this.exportPdf());
            this._bind('ExportMdBtn', () => this.exportMd());
            this._bind('PrevBtn', () => this.shift(-1));
            this._bind('NextBtn', () => this.shift(1));
            const dEl = document.getElementById(prefix + 'TradeDate');
            if (dEl && !dEl.dataset.boundChange) {
                dEl.dataset.boundChange = '1';
                dEl.addEventListener('change', () => this.onDateChange());
            }
            // 仅首次进入自动加载，切换子 Tab 不再覆盖未保存的编辑内容
            if (!this._initedOnce) {
                this._initedOnce = true;
                const RC = window.ReviewCommon;
                const ud = RC && RC.readUrlDate(panelId);
                if (ud && dateEl) dateEl.value = ud;
                this.load({ force: true });
            }
        },

        _isDirty() {
            const dot = document.getElementById(this.prefix + 'DirtyDot');
            return !!(dot && !dot.hidden);
        },

        _setDirty(on) {
            const dot = document.getElementById(this.prefix + 'DirtyDot');
            if (dot) dot.hidden = !on;
        },

        _confirmDiscard() {
            if (!this._isDirty()) return true;
            return window.confirm('有未保存的观点/建议修改，继续将丢弃这些修改，是否继续？');
        },

        shift(delta) {
            const el = document.getElementById(this.prefix + 'TradeDate');
            if (!el || !window.ReviewCommon) return;
            const prev = el.value;
            el.value = window.ReviewCommon.shiftDate(el.value || localDate(new Date()), this.kind, delta);
            if (el.value !== prev) this.onDateChange();
        },

        onDateChange() {
            const el = document.getElementById(this.prefix + 'TradeDate');
            if (!this._confirmDiscard()) {
                if (el && this._loadedAnchor) el.value = this._loadedAnchor;
                return;
            }
            this.load({ force: true });
        },

        _anchorInLoadedPeriod() {
            const a = this.anchor();
            const d = this.data || {};
            if (d.start_date && d.end_date) {
                return a >= String(d.start_date).slice(0, 10) && a <= String(d.end_date).slice(0, 10);
            }
            return this._loadedAnchor === a;
        },

        async exportMd() {
            this.setStatus('正在生成 Markdown…', 'busy');
            const unlock = this.lockToolbar('ExportMdBtn', '导出中…');
            try {
                const name = await window.ReviewCommon.downloadExport(
                    `${this.API_BASE_URL}/api/market_review/period/export.md?${this.query()}`,
                    `period_review_${this.anchor()}.md`
                );
                this.setStatus(`已下载 ${name}`, 'ok');
            } catch (e) {
                this.setStatus(e.message || 'Markdown 导出失败', 'error');
            } finally {
                unlock();
            }
        },

        _bind(suffix, fn) {
            const el = document.getElementById(this.prefix + suffix);
            if (el && !el.dataset.bound) {
                el.dataset.bound = '1';
                el.addEventListener('click', fn);
            }
        },

        anchor() {
            const el = document.getElementById(this.prefix + 'TradeDate');
            return (el && el.value) || '';
        },

        setStatus(text, tone) {
            const el = document.getElementById(this.prefix + 'Status');
            if (!el) return;
            el.textContent = text || '';
            el.classList.remove('is-busy', 'is-ok', 'is-error');
            if (tone) el.classList.add(`is-${tone}`);
        },

        lockToolbar(suffix, busyText) {
            const bar = document.querySelector(`#${panelId} .dr-toolbar`);
            const btns = bar ? Array.from(bar.querySelectorAll('button')) : [];
            const active = document.getElementById(this.prefix + suffix);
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

        query() {
            return `type=${encodeURIComponent(this.kind)}&date=${encodeURIComponent(this.anchor())}`;
        },

        async load(opts) {
            if (!(opts && opts.force) && !this._confirmDiscard()) return;
            const seq = ++this._seq;
            const anchor = this.anchor();
            this.setStatus('加载中…', 'busy');
            const unlock = this.lockToolbar('LoadBtn', '加载中…');
            try {
                const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
                const resp = await fetchFn(`${this.API_BASE_URL}/api/market_review/period?${this.query()}`);
                const payload = await resp.json().catch(() => ({}));
                if (seq !== this._seq) return;
                if (!resp.ok || !payload.success) {
                    this.data = null;
                    this.render(null);
                    const noSnap = resp.status === 404;
                    this.setStatus(noSnap ? '该区间暂无复盘快照，可点击「重算」汇总已有日复盘' : (payload.message || `加载失败（${resp.status}）`), noSnap ? '' : 'error');
                    return;
                }
                this.data = payload.data || {};
                await this.render(this.data);
                if (seq !== this._seq) return;
                this._loadedAnchor = anchor;
                this.setStatus(`已加载 ${this.data.period_key || anchor}`, 'ok');
                if (window.ReviewCommon) window.ReviewCommon.syncUrl(panelId, anchor);
            } catch (e) {
                if (seq !== this._seq) return;
                this.setStatus(e.message || '加载失败，请检查网络或后端服务', 'error');
            } finally {
                unlock();
            }
        },

        async compute() {
            if (!this._confirmDiscard()) return;
            const seq = ++this._seq;
            const anchor = this.anchor();
            this.setStatus('正在汇总已有日复盘…', 'busy');
            const unlock = this.lockToolbar('ComputeBtn', '重算中…');
            try {
                const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
                const resp = await fetchFn(`${this.API_BASE_URL}/api/market_review/period?${this.query()}`, { method: 'POST' });
                const payload = await resp.json().catch(() => ({}));
                if (!resp.ok || !payload.success) throw new Error(payload.message || '重算失败');
                if (seq !== this._seq) return;
                this.data = payload.data || {};
                await this.render(this.data);
                if (seq !== this._seq) return;
                this._loadedAnchor = anchor;
                this.setStatus(`已重算 ${this.data.period_key || ''}`, 'ok');
            } catch (e) {
                if (seq !== this._seq) return;
                this.setStatus(e.message || '重算失败', 'error');
            } finally {
                unlock();
            }
        },

        async save() {
            const viewpoint = document.getElementById(this.prefix + 'Viewpoint');
            const advice = document.getElementById(this.prefix + 'Advice');
            if (!this.data || !viewpoint || !advice) {
                this.setStatus('该区间暂无复盘快照，请先「加载」或「重算」再保存', 'error');
                return;
            }
            if (!this._anchorInLoadedPeriod()) {
                this.setStatus(`日期已改为 ${this.anchor()}，当前显示的是 ${this.data.period_key || this._loadedAnchor}，请先「加载」再保存`, 'error');
                return;
            }
            this.setStatus('保存中…', 'busy');
            const unlock = this.lockToolbar('SaveBtn', '保存中…');
            try {
                const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
                const resp = await fetchFn(`${this.API_BASE_URL}/api/market_review/period?${this.query()}`, {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        viewpoint_md: viewpoint ? viewpoint.value : '',
                        advice_md: advice ? advice.value : '',
                    }),
                });
                const payload = await resp.json().catch(() => ({}));
                if (!resp.ok || !payload.success) throw new Error(payload.message || '保存失败');
                const saved = payload.data || {};
                this.data = this.data || {};
                this.data.viewpoint_md = saved.viewpoint_md != null ? saved.viewpoint_md : (viewpoint ? viewpoint.value : '');
                this.data.advice_md = saved.advice_md != null ? saved.advice_md : (advice ? advice.value : '');
                this._setDirty(false);
            const tplBtn = document.getElementById(this.prefix + 'ApplyTemplateBtn');
            if (tplBtn && !tplBtn.dataset.bound) {
                tplBtn.dataset.bound = '1';
                tplBtn.addEventListener('click', () => this.applyTemplate());
            }
                this.setStatus(`${(this.data && this.data.period_key) || ''} 观点/建议已保存`.trim(), 'ok');
            } catch (e) {
                this.setStatus(e.message || '保存失败', 'error');
            } finally {
                unlock();
            }
        },

        async exportPdf() {
            this.setStatus('正在生成 PDF…', 'busy');
            const unlock = this.lockToolbar('ExportPdfBtn', '导出中…');
            try {
                const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
                const resp = await fetchFn(
                    `${this.API_BASE_URL}/api/market_review/period/export.pdf?${this.query()}`
                );
                const ct = (resp.headers.get('Content-Type') || '').toLowerCase();
                if (!resp.ok || ct.includes('application/json')) {
                    const payload = await resp.json().catch(() => ({}));
                    throw new Error(payload.message || '导出失败');
                }
                const blob = await resp.blob();
                const filename = this._downloadName(resp, `period_review_${this.anchor()}.pdf`);
                this._saveBlob(blob, filename);
                this.setStatus(`已下载 ${filename}`, 'ok');
            } catch (e) {
                this.setStatus(e.message || '导出失败', 'error');
            } finally {
                unlock();
            }
        },

        _downloadName(resp, fallback) {
            const cd = resp.headers.get('Content-Disposition') || '';
            const star = /filename\*=UTF-8''([^;]+)/i.exec(cd);
            if (star) {
                try { return decodeURIComponent(star[1]); } catch (e) { return star[1]; }
            }
            const plain = /filename="?([^";]+)"?/i.exec(cd);
            return plain ? plain[1] : fallback;
        },

        _saveBlob(blob, filename) {
            const a = document.createElement('a');
            a.href = URL.createObjectURL(blob);
            a.download = filename;
            a.click();
            URL.revokeObjectURL(a.href);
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
                console.warn('[period_review] load market_review observe codes failed', e);
            }
        },

        stockStartupObserveBtn(row) {
            const code = String((row && row.code) || '').trim();
            const name = String((row && (row.name || row.code)) || '').trim();
            if (!code) return '—';
            if (this._stockStartupObserved.has(code)) {
                return '<button type="button" class="btn btn-secondary btn-sm is-added" disabled>已加入</button>';
            }
            const label = this.kind === 'month' ? '每月复盘启动' : '每周复盘启动';
            return `<button type="button" class="btn btn-secondary btn-sm" data-pr-observe
                data-code="${esc(code)}" data-name="${esc(name)}"
                title="加入交易观察（来源：${esc(label)}）">加入观察</button>`;
        },

        bindStockStartupObserve(root) {
            if (!root) return;
            root.querySelectorAll('[data-pr-observe]').forEach((btn) => {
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
            const signalDate = (this.data && this.data.end_date) || this._loadedAnchor || this.anchor() || null;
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
                            period_type: this.kind,
                            period_key: (this.data && this.data.period_key) || null,
                            code: c,
                            name: name || row.name || c,
                            trade_date: signalDate,
                            signal_date: signalDate,
                            stance: row.last_stance || null,
                            reason: row.last_reason || null,
                            board_name: row.board_name || null,
                            board_signal: row.last_signal_label || null,
                            startup_days: row.startup_days != null ? row.startup_days : null,
                            watch_days: row.watch_days != null ? row.watch_days : null,
                            hollow_days: row.hollow_days != null ? row.hollow_days : null,
                            persistent: !!row.persistent,
                            note: row.last_reason || null,
                        },
                    }),
                });
                const payload = await res.json().catch(() => ({}));
                if (!res.ok) {
                    const msg = payload.detail || payload.message || `加入失败(${res.status})`;
                    throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
                }
                this._stockStartupObserved.add(c);
                if (btn) {
                    btn.removeAttribute('data-pr-observe');
                    btn.removeAttribute('aria-busy');
                    btn.classList.add('is-added');
                    btn.disabled = true;
                    btn.textContent = '已加入';
                }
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

        bindPickObserve(root) {
            if (!root || root.dataset.pickBound) return;
            root.dataset.pickBound = '1';
            root.addEventListener('click', (e) => {
                const btn = e.target && e.target.closest ? e.target.closest('[data-review-observe-btn]') : null;
                if (!btn || !root.contains(btn)) return;
                const code = btn.getAttribute('data-code') || '';
                const row = this._picksRowsByCode[code] || {};
                const signalDate = (this.data && this.data.end_date) || this._loadedAnchor || this.anchor() || null;
                window.ReviewCommon.addObserve({
                    code,
                    name: btn.getAttribute('data-name') || code,
                    btn,
                    signalDate,
                    snapshot: {
                        from: 'period_picks',
                        bucket: btn.getAttribute('data-bucket') || '',
                        period_type: this.kind,
                        period_key: (this.data && this.data.period_key) || null,
                        stance: row.stance || null,
                        reason: row.reason || null,
                        trigger: row.trigger || null,
                        concept: row.concept || null,
                        note: row.trigger || row.reason || null,
                    },
                }).then((ok) => { if (ok) this._stockStartupObserved.add(code); });
            });
        },

        async loadPlanVerify() {
            const sumEl = document.getElementById(`${this.prefix}VerifySummary`);
            const bodyEl = document.getElementById(`${this.prefix}VerifyBody`);
            if (!bodyEl) return;
            try {
                const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
                const resp = await fetchFn(
                    `${this.API_BASE_URL}/api/market_review/plan_verify/period?${this.query()}`
                );
                const payload = await resp.json().catch(() => ({}));
                if (!resp.ok || !payload.success) {
                    throw new Error(payload.message || `加载失败 (${resp.status})`);
                }
                const pack = payload.data || {};
                const s = pack.summary || {};
                const byBucket = s.by_bucket || [];
                const bySeason = pack.by_season || [];
                const prev = pack.prev_period_plan;
                if (!byBucket.length && !(prev && prev.items && prev.items.length)) {
                    if (sumEl) sumEl.textContent = pack.note || '本区间暂无可汇总的日预案验证数据。';
                    bodyEl.innerHTML = '<p class="dr-empty">暂无</p>';
                    return;
                }
                if (sumEl) {
                    sumEl.textContent = `${pack.start_date || ''} ~ ${pack.end_date || ''} 共验证 ${s.total || 0} 条日预案 · 总体命中率 ${s.hit_rate != null ? s.hit_rate.toFixed(1) + '%' : '—'} · 避坑率 ${s.avoid_rate != null ? s.avoid_rate.toFixed(1) + '%' : '—'}（初始宽松口径）。`;
                }
                const fmtPct = (v) => (v == null ? '—' : `${Number(v) > 0 ? '+' : ''}${Number(v).toFixed(2)}%`);
                const bucketHtml = byBucket.length
                    ? `<h3 class="dr-subhead">本期日预案按分组汇总</h3>` + table(
                        ['分组', '样本', '命中/未中', '命中率', 'T+1均值%', 'T+1超额%', 'T+3均值%', 'T+5均值%'],
                        byBucket.map((b) => [
                            esc(b.label || b.bucket),
                            String(b.count || 0),
                            `${b.hits || 0}/${b.misses || 0}`,
                            b.hit_rate != null ? `${b.hit_rate.toFixed(1)}%` : '—',
                            tone(b.avg_ret_1, fmtPct(b.avg_ret_1)),
                            tone(b.avg_excess_1, fmtPct(b.avg_excess_1)),
                            tone(b.avg_ret_3, fmtPct(b.avg_ret_3)),
                            tone(b.avg_ret_5, fmtPct(b.avg_ret_5)),
                        ])
                    )
                    : '';
                const seasonHtml = bySeason.length
                    ? `<h3 class="dr-subhead">按情绪阶段归因</h3>` + table(
                        ['情绪季节', '口径', '样本', '命中率', 'T+1均值%', 'T+5均值%'],
                        bySeason.map((r) => [
                            esc(r.season || '未知'),
                            r.scope === 'track' ? '可跟踪' : '全部',
                            String(r.count || 0),
                            r.hit_rate != null ? `${r.hit_rate.toFixed(1)}%` : '—',
                            tone(r.avg_ret_1, fmtPct(r.avg_ret_1)),
                            tone(r.avg_ret_5, fmtPct(r.avg_ret_5)),
                        ])
                    )
                    : '';
                const badge = (o) => {
                    const m = { hit: ['dr-badge--hit', '命中'], miss: ['dr-badge--miss', '未命中'], neutral: ['dr-badge--neutral', '中性'], pending: ['dr-badge--pending', '待验证'] };
                    const p = m[o] || m.neutral;
                    return `<span class="dr-badge ${p[0]}">${p[1]}</span>`;
                };
                const prevHtml = prev && prev.items && prev.items.length
                    ? `<h3 class="dr-subhead">上期计划验证（${esc(prev.period_key || prev.plan_date)}）</h3>` + table(
                        ['个股', '分组', 'T+1%', 'T+3%', 'T+5%', '判定', '说明'],
                        prev.items.map((r) => [
                            stockLink(r),
                            esc(r.bucket_label || r.bucket),
                            tone(r.ret_1_pct, fmtPct(r.ret_1_pct)),
                            tone(r.ret_3_pct, fmtPct(r.ret_3_pct)),
                            tone(r.ret_5_pct, fmtPct(r.ret_5_pct)),
                            badge(r.outcome),
                            esc(r.outcome_note || ''),
                        ])
                    )
                    : '';
                const chartHtml = (window.echarts && byBucket.length)
                    ? `<div class="dr-chart-card" style="margin-top:0.65rem;"><div class="dr-chart-title">各分组 T+1 / T+5 平均收益%</div><div class="dr-chart-box" id="${this.prefix}VerifyChart"></div></div>`
                    : '';
                bodyEl.innerHTML = bucketHtml + chartHtml + seasonHtml + prevHtml;
                if (window.echarts && byBucket.length) {
                    const el = document.getElementById(`${this.prefix}VerifyChart`);
                    if (el) {
                        const c = window.echarts.init(el);
                        c.setOption({
                            grid: { left: 44, right: 20, top: 28, bottom: 26 },
                            tooltip: { trigger: 'axis' },
                            legend: { top: 0, textStyle: { fontSize: 11 } },
                            xAxis: { type: 'category', data: byBucket.map((b) => b.label || b.bucket) },
                            yAxis: { type: 'value', axisLabel: { formatter: '{value}%' } },
                            series: [
                                { name: 'T+1均值', type: 'bar', data: byBucket.map((b) => b.avg_ret_1), barMaxWidth: 22 },
                                { name: 'T+5均值', type: 'bar', data: byBucket.map((b) => b.avg_ret_5), barMaxWidth: 22 },
                            ],
                        });
                        this._charts = (this._charts || []).concat([c]);
                    }
                }
            } catch (e) {
                if (sumEl) sumEl.textContent = (e && e.message) || '预案验证加载失败';
                bodyEl.innerHTML = '<p class="dr-empty">加载失败</p>';
            }
        },

        applyTemplate() {
            const vpEl = document.getElementById(this.prefix + 'Viewpoint');
            const adEl = document.getElementById(this.prefix + 'Advice');
            if (!vpEl || !adEl || !this.data) return;
            if ((vpEl.value.trim() || adEl.value.trim()) && !window.confirm('编辑器已有内容，套用模板将覆盖当前文本（未保存），是否继续？')) {
                return;
            }
            const d = this.data;
            const b = d.breadth || {};
            const ml = (d.mainlines || []).slice(0, 3).map((r) => `${r.board_name}(${r.hit_days || 0}日)`).join('、') || '暂无持续主线';
            vpEl.value = [
                `### 1. 区间总览（${d.period_key || ''}）`,
                `- 日均成交：${fmt(d.vol_avg)} 万亿（上期 ${fmt(d.prev_vol_avg)} 万亿）；日均上涨占比 ${pctRatio(b.avg_up_ratio)}；区间合成 TRIN ${fmt(b.period_trin)}。`,
                `- 情绪路径：${(d.seasons || []).join(' → ') || '—'}（切换 ${d.season_switches || 0} 次，期末 ${d.end_season || '—'}）。`,
                '',
                '### 2. 主线持续性',
                `- 持续靠前：${ml}。`,
                '',
                '### 3. 策略与预案复盘',
                '- 结合上方「预案验证与策略归因」调整下一周期选股权重。',
            ].join('\n');
            adEl.value = [
                `### 1. ${nxt}仓位上限`,
                '- 建议上限：【待填写】%，随情绪周期动态增减。',
                '',
                `### 2. ${nxt}主攻方向与触发`,
                '- 重点跟踪主线核心回踩企稳机会，不追高潮分歧。',
                '',
                '### 3. 风险控制',
                '- 关注成交额萎缩及高拥挤板块退潮风险。',
            ].join('\n');
            this._setDirty(true);
        },

        chartsHtml(data) {
            if (!window.echarts) return '';
            const hasPath = (data.path || []).length > 1;
            const hasBreadth = ((data.breadth || {}).series || []).length > 1;
            const hasFgi = ((data.fgi || {}).series || []).length > 1;
            if (!hasPath && !hasBreadth && !hasFgi) return '';
            const card = (suffix, title, on) => (on
                ? `<div class="dr-chart-card"><div class="dr-chart-title">${title}</div><div class="dr-chart-box" id="${this.prefix}Chart${suffix}"></div></div>`
                : '');
            return `<section class="dr-section"><h3>区间走势图</h3><div class="dr-chart-grid">
                ${card('Path', '成交额(万亿) / 连板高度', hasPath)}
                ${card('Breadth', '上涨占比 / 阿姆士 TRIN', hasBreadth)}
                ${card('Fgi', '恐惧贪婪指数', hasFgi)}
            </div></section>`;
        },

        renderCharts(data) {
            (this._charts || []).forEach((c) => { try { c.dispose(); } catch (_) { /* ignore */ } });
            this._charts = [];
            if (!window.echarts) return;
            const make = (suffix, option) => {
                const el = document.getElementById(`${this.prefix}Chart${suffix}`);
                if (!el) return;
                const chart = window.echarts.init(el);
                chart.setOption(option);
                this._charts.push(chart);
            };
            const base = { grid: { left: 42, right: 42, top: 28, bottom: 24 }, tooltip: { trigger: 'axis' }, legend: { top: 0, textStyle: { fontSize: 11 } } };
            const num = (v) => (v == null || v === '' || !Number.isFinite(Number(v)) ? null : Number(v));
            const path = data.path || [];
            if (path.length > 1) {
                make('Path', Object.assign({}, base, {
                    xAxis: { type: 'category', data: path.map((r) => String(r.trade_date || '').slice(5)) },
                    yAxis: [{ type: 'value', scale: true }, { type: 'value', minInterval: 1 }],
                    series: [
                        { name: '成交额', type: 'line', smooth: true, data: path.map((r) => num(r.vol_trillion)) },
                        { name: '高度', type: 'bar', yAxisIndex: 1, data: path.map((r) => num(r.height)), barMaxWidth: 14 },
                    ],
                }));
            }
            const bs = (data.breadth || {}).series || [];
            if (bs.length > 1) {
                make('Breadth', Object.assign({}, base, {
                    xAxis: { type: 'category', data: bs.map((r) => String(r.trade_date || '').slice(5)) },
                    yAxis: [{ type: 'value', min: 0, max: 100, axisLabel: { formatter: '{value}%' } }, { type: 'value', scale: true }],
                    series: [
                        { name: '上涨占比%', type: 'line', smooth: true, data: bs.map((r) => (num(r.up_ratio) == null ? null : +(num(r.up_ratio) * 100).toFixed(1))) },
                        { name: 'TRIN', type: 'line', yAxisIndex: 1, smooth: true, markLine: { silent: true, symbol: 'none', data: [{ yAxis: 1 }] }, data: bs.map((r) => num(r.trin)) },
                    ],
                }));
            }
            const fs = (data.fgi || {}).series || [];
            if (fs.length > 1) {
                make('Fgi', Object.assign({}, base, {
                    xAxis: { type: 'category', data: fs.map((r) => String(r.trade_date || '').slice(5)) },
                    yAxis: { type: 'value', min: 0, max: 100 },
                    series: [{
                        name: '指数', type: 'line', smooth: true, data: fs.map((r) => num(r.score)),
                        markLine: { silent: true, symbol: 'none', data: [{ yAxis: 25 }, { yAxis: 75 }] },
                    }],
                }));
            }
            if (!this._resizeBound) {
                this._resizeBound = true;
                window.addEventListener('resize', () => (this._charts || []).forEach((c) => { try { c.resize(); } catch (_) { /* ignore */ } }));
            }
        },

        async render(data) {
            const root = document.getElementById(this.prefix + 'Body');
            if (!root) return;
            if (!data) {
                this._loadedAnchor = null;
                this._stockStartupRowsByCode = Object.create(null);
                root.innerHTML = '<section class="dr-section"><p class="dr-empty">暂无该区间快照。可点击「重算」汇总区间内已有的日复盘。</p></section>';
                if (window.AnalysisPage && typeof window.AnalysisPage.syncReviewScrollFabSoon === 'function') {
                    window.AnalysisPage.syncReviewScrollFabSoon(80);
                }
                return;
            }
            const stockRows = ((data.stock_startup || {}).rows) || [];
            const byCode = Object.create(null);
            stockRows.forEach((r) => {
                const code = String((r && r.code) || '').trim();
                if (code) byCode[code] = r;
            });
            this._stockStartupRowsByCode = byCode;
            if (stockRows.length) {
                await this.refreshStockStartupObserved();
            } else {
                this._stockStartupObserved = new Set();
            }
            const picks = data.picks || {};
            const RC = window.ReviewCommon;
            const pickBtn = (r, bucket) => (RC ? RC.observeBtnHtml(r, bucket, `加入交易观察（来源：${this.kind === 'month' ? '每月' : '每周'}复盘${nxt}个股）`) : '—');
            const pickMap = Object.create(null);
            [].concat(picks.no_chase || [], picks.track || [], picks.sideline || [], picks.avoid || []).forEach((r) => {
                const c = String((r && r.code) || '').trim();
                if (c && !pickMap[c]) pickMap[c] = r;
            });
            this._picksRowsByCode = pickMap;
            const observeBtn = (r) => this.stockStartupObserveBtn(r);
            root.innerHTML = `
                ${kpiSection(data)}
                ${this.chartsHtml(data)}
                <section class="dr-section" id="${this.prefix}VerifySection" data-collapsible>
                    <h3>预案验证与策略归因</h3>
                    <p class="dr-summary" id="${this.prefix}VerifySummary">正在汇总区间预案验证数据（初始宽松口径）…</p>
                    <div id="${this.prefix}VerifyBody"></div>
                </section>
                <section class="dr-section"><h3>大盘</h3>
                    <p class="dr-summary">${esc(data.note || '')}</p>
                    <p class="dr-summary">日均成交 ${fmt(data.vol_avg)} 万亿，上一期日均 ${fmt(data.prev_vol_avg)} 万亿。</p>
                    ${table(['指数', '期初收盘', '期末收盘', '区间涨跌%'], (data.indexes || []).map(r => [
                        esc(r.name), fmt(r.start_close), fmt(r.end_close), tone(r.period_pct, fmt(r.period_pct))
                    ]))}
                </section>
                <section class="dr-section"><h3>宽广度 / 阿姆士</h3>
                    ${breadthSection(data.breadth)}
                </section>
                <section class="dr-section"><h3>恐惧贪婪指数</h3>
                    ${fgiSection(data.fgi)}
                </section>
                <section class="dr-section"><h3>板块拥挤度</h3>
                    ${crowdingSection(data.crowding)}
                </section>
                <section class="dr-section"><h3>趋势路径</h3>
                    <p class="dr-summary">高度 ${esc(deltaText(data.delta && data.delta.height, '板', 0))}；连板 ${esc(deltaText(data.delta && data.delta.cb_count, '家', 0))}</p>
                    ${table(['日期', '高度', '连板', '季节', '成交(万亿)', '盘面'], (data.path || []).map(r => [
                        esc(r.trade_date), intText(r.height), intText(r.cb_count), esc(r.season), fmt(r.vol_trillion), esc(r.tape_label)
                    ]))}
                </section>
                <section class="dr-section"><h3>硬门槛达标天数</h3>
                    ${table(['门槛', '标准', '达标天数'], (data.gates || []).map(r => [
                        esc(r.name), esc(r.standard), `${r.passed_days || 0}/${r.total_days || 0}`
                    ]))}
                </section>
                <section class="dr-section"><h3>主线持续性</h3>
                    ${table(['概念', '上榜天数', '期末定性', '持续'], (data.mainlines || []).map(r => [
                        boardCell(r, r.board_type || 'concept'), String(r.hit_days || 0), esc(r.tier_label), r.persistent ? '是' : '否'
                    ]))}
                    <p class="dr-summary">${esc((data.industry_confirm || {}).summary || '')}</p>
                </section>
                ${startupPeriodSection(data.startup, data.stock_startup, observeBtn)}
                <section class="dr-section"><h3>情绪路径</h3>
                    <p class="dr-summary">${esc((data.seasons || []).join(' → ') || '—')}。切换 ${data.season_switches || 0} 次，期末 ${esc(data.end_season || '—')}。</p>
                    <p class="dr-summary">Lo ${esc(deltaText(data.curve && data.curve.lo))}；Hi ${esc(deltaText(data.curve && data.curve.hi))}；Sp ${esc(deltaText(data.curve && data.curve.sp))}</p>
                </section>
                <section class="dr-section"><h3>${nxt}个股</h3>
                    <p class="dr-summary">${esc(picks.disclaimer || '')}</p>
                    <p class="dr-summary">${esc(picks.note || '')}</p>
                    <h3 class="dr-subhead">不追</h3>
                    ${table(['个股', '连板', '封单(亿)', '立场', '区间涨跌%', '操作'], (picks.no_chase || []).map(r => [
                        stockLink(r), intText(r.board_count), fmt(r.seal_yi), esc(r.stance), tone(r.period_pct, fmt(r.period_pct)), pickBtn(r, 'no_chase')
                    ]))}
                    <h3 class="dr-subhead">可跟踪</h3>
                    ${table(['个股', '概念', '行业', '立场', '区间涨跌%', '形态', '触发', '操作'], (picks.track || []).map(r => [
                        stockLink(r), esc(r.concept || '—'), industryText(r.industry), esc(r.stance), tone(r.period_pct, fmt(r.period_pct)), esc(r.pattern), esc(r.trigger), pickBtn(r, 'track')
                    ]))}
                    <h3 class="dr-subhead">支线只观察</h3>
                    ${table(['个股', '行业', '区间涨跌%', '立场', '操作'], (picks.sideline || []).map(r => [
                        stockLink(r), industryText(r.industry), tone(r.period_pct, fmt(r.period_pct)), esc(r.stance || '只观察'), pickBtn(r, 'sideline')
                    ]))}
                    <h3 class="dr-subhead">回避</h3>
                    ${table(['个股', '原因', '立场'], (picks.avoid || []).map(r => [stockLink(r), esc(r.reason), '回避']))}
                </section>
                <section class="dr-section dr-editors">
                    <div class="dr-editors-head">
                        <h3>观点与盘面分析 / 操作建议</h3>
                        <button type="button" class="btn btn-secondary btn-sm" id="${this.prefix}ApplyTemplateBtn" title="根据当前区间数据一键填入结构化复盘模板">一键套用模板</button>
                    </div>
                    <div><h3 class="dr-subhead">观点与盘面分析</h3>
                        <textarea id="${this.prefix}Viewpoint" rows="6">${esc(data.viewpoint_md || '')}</textarea>
                    </div>
                    <div><h3 class="dr-subhead">操作建议</h3>
                        <textarea id="${this.prefix}Advice" rows="6">${esc(data.advice_md || '')}</textarea>
                    </div>
                </section>`;
            this.bindStockStartupObserve(root);
            this.bindPickObserve(root);
            this.renderCharts(data);
            this.loadPlanVerify();
            root.querySelectorAll(':scope > .dr-section').forEach((s) => s.setAttribute('data-collapsible', ''));
            if (window.ReviewCommon) window.ReviewCommon.bindSectionCollapsers(root);
            ['Viewpoint', 'Advice'].forEach((suffix) => {
                const ta = document.getElementById(this.prefix + suffix);
                if (ta) ta.addEventListener('input', () => this._setDirty(true));
            });
            this._setDirty(false);
            const tplBtn = document.getElementById(this.prefix + 'ApplyTemplateBtn');
            if (tplBtn && !tplBtn.dataset.bound) {
                tplBtn.dataset.bound = '1';
                tplBtn.addEventListener('click', () => this.applyTemplate());
            }
            if (window.AnalysisPage && typeof window.AnalysisPage.syncReviewScrollFabSoon === 'function') {
                window.AnalysisPage.syncReviewScrollFabSoon(80);
            }
        },
    };
}

function boardCell(r, kind) {
    if (r && r.board_code && window.ReviewCommon) return window.ReviewCommon.boardLinkHtml(kind, r);
    return esc((r && (r.board_name || r.board_code)) || '');
}

function kpiSection(data) {
    const b = data.breadth || {};
    const f = data.fgi || {};
    const vol = Number(data.vol_avg);
    const prev = Number(data.prev_vol_avg);
    let volDelta = '';
    if (Number.isFinite(vol) && Number.isFinite(prev) && prev > 0) {
        const pct = ((vol - prev) / prev) * 100;
        volDelta = `<em>较上期 ${pct > 0 ? '+' : ''}${pct.toFixed(1)}%</em>`;
    }
    const cards = [
        ['日均成交(万亿)', `${fmt(data.vol_avg)}${volDelta}`],
        ['日均上涨占比', pctRatio(b.avg_up_ratio)],
        ['区间合成 TRIN', fmt(b.period_trin)],
        ['恐贪日均', f.available ? fmt(f.avg_score, 1) : '—'],
        ['高度变化', esc(deltaText(data.delta && data.delta.height, '板', 0))],
        ['连板变化', esc(deltaText(data.delta && data.delta.cb_count, '家', 0))],
        ['期末季节', esc(data.end_season || '—')],
        ['季节切换', `${data.season_switches || 0} 次`],
    ];
    return `<div class="dr-metrics">${cards.map(([k, v]) => `<div class="dr-metric"><span>${k}</span><strong>${v}</strong></div>`).join('')}</div>`;
}

function isStartupStance(stance) {
    return String(stance || '').trim() === '启动';
}

function stanceCell(stance) {
    const text = esc(stance || '—');
    if (!isStartupStance(stance)) return text;
    return `<span class="dr-stance-startup">${text}</span>`;
}

function startupPeriodSection(startup, stockStartup, observeBtn) {
    const board = startup || {};
    const stockPack = stockStartup || {};
    const industry = (board.industry && board.industry.rows) || [];
    const concept = (board.concept && board.concept.rows) || [];
    const stocks = stockPack.rows || [];
    const boardTable = (rows) => {
        const list = rows.length ? rows : [{}];
        const cells = list.map((r) => rows.length ? [
            esc(r.board_name),
            String(r.startup_days || 0),
            String(r.watch_days || 0),
            String(r.hollow_days || 0),
            stanceCell(r.last_stance),
            esc(r.last_signal_label || '—'),
            r.persistent ? '是' : '否',
        ] : ['暂无', '—', '—', '—', '—', '—', '—']);
        const rowCls = list.map((r) => (rows.length && isStartupStance(r.last_stance) ? 'dr-row-startup' : ''));
        return table(
            ['板块', '启动天数', '观察天数', '不确认', '期末判断', '信号', '持续改善'],
            cells,
            rowCls
        );
    };
    const stockList = stocks.length ? stocks : [{}];
    const stockCells = stockList.map((r) => stocks.length ? [
        stockLink(r),
        String(r.startup_days || 0),
        String(r.watch_days || 0),
        String(r.hollow_days || 0),
        stanceCell(r.last_stance),
        industryText(r.board_name),
        esc(r.last_signal_label || '—'),
        r.persistent ? '是' : '否',
        typeof observeBtn === 'function' ? observeBtn(r) : '—',
    ] : ['暂无', '—', '—', '—', '—', '—', '—', '—', '—']);
    const stockRowCls = stockList.map((r) => (stocks.length && isStartupStance(r.last_stance) ? 'dr-row-startup' : ''));
    return `
        <section class="dr-section"><h3>启动观察（区间）</h3>
            <p class="dr-summary">低迷后拐头：汇总每日启动/观察/不确认天数。周持续：启动≥2 或启动+观察≥3；月持续：启动≥3 或启动+观察占比≥30%。全面走强与主升确认不在日名单中。</p>
            <p class="dr-summary">${esc(board.summary || '暂无板块启动观察汇总。重算本区间前，请先确保日复盘含启动观察。')}</p>
            ${board.gap_note ? `<p class="dr-summary">${esc(board.gap_note)}</p>` : ''}
            <h3 class="dr-subhead">行业</h3>
            ${boardTable(industry)}
            <h3 class="dr-subhead">概念</h3>
            ${boardTable(concept)}
        </section>
        <section class="dr-section"><h3>启动观察（个股·区间）</h3>
            <p class="dr-summary">启动须 SMC 结构确认；涨停/连板不计入启动。区间汇总不等于买卖点。</p>
            <p class="dr-summary">${esc(stockPack.summary || '暂无个股启动观察汇总。')}</p>
            ${stockPack.disclaimer ? `<p class="dr-summary">${esc(stockPack.disclaimer)}</p>` : ''}
            ${table(
                ['个股', '启动天数', '观察天数', '不确认', '期末判断', '行业', '板信号', '持续改善', '操作'],
                stockCells,
                stockRowCls
            )}
        </section>
    `;
}

function fgiSection(fgi) {
    const f = fgi || {};
    if (!f.available) {
        return `<p class="dr-summary">${esc(f.note || '区间内暂无恐惧贪婪指数。请先重算日复盘，再重算本区间。')}</p>`;
    }
    const series = f.series || [];
    const start = f.start || {};
    const end = f.end || {};
    return `
        <p class="dr-summary">日均 ${fmt(f.avg_score)}（${fmt(f.min_score)}–${fmt(f.max_score)}）；极恐 ${f.extreme_fear_days || 0} 天、恐慌 ${f.fear_days || 0} 天、中性 ${f.neutral_days || 0} 天、贪婪 ${f.greed_days || 0} 天、极贪 ${f.extreme_greed_days || 0} 天。</p>
        <p class="dr-summary">期初 ${esc(start.trade_date || '—')} ${fmt(start.score)}（${esc(start.label || '—')}）→ 期末 ${esc(end.trade_date || '—')} ${fmt(end.score)}（${esc(end.label || '—')}）。</p>
        ${f.disclaimer ? `<p class="dr-summary">${esc(f.disclaimer)}</p>` : ''}
        ${table(['日期', '指数', '档位'], series.map((r) => [
            esc(r.trade_date), fmt(r.score), esc(r.label || '—')
        ]))}
    `;
}

function crowdingSection(crowding) {
    const c = crowding || {};
    if (!c.available) {
        return `<p class="dr-summary">${esc(c.note || '区间内暂无板块拥挤度。请先重算日复盘，再重算本区间。')}</p>`;
    }
    return `
        <p class="dr-summary">高拥挤交易日 ${c.high_crowding_days || 0}/${c.covered_days || 0}（阈值 ≥${c.threshold != null ? c.threshold : 80}）。</p>
        ${c.disclaimer ? `<p class="dr-summary">${esc(c.disclaimer)}</p>` : ''}
        ${table(['板块', '高拥挤天数', '上榜天数', '日均拥挤度', '期末拥挤度'], (c.boards || []).map((r) => [
            esc(r.board_name || r.board_code), String(r.high_days || 0), String(r.appear_days || 0), fmt(r.avg_crowding), fmt(r.last_crowding)
        ]))}
    `;
}

function breadthSection(breadth) {
    const b = breadth || {};
    const series = b.series || [];
    if (!series.length) {
        return '<p class="dr-summary">区间内暂无宽广度 / 阿姆士数据。请先完成日复盘，再重算本区间。</p>';
    }
    const start = b.start || {};
    const end = b.end || {};
    const gap = b.gap_note ? `<p class="dr-summary">${esc(b.gap_note)}</p>` : '';
    return `
        ${gap}
        <p class="dr-summary">日均上涨占比 ${pctRatio(b.avg_up_ratio)}，普涨 ${b.broad_up_days || 0} 天、分歧 ${b.mixed_days || 0} 天、普跌 ${b.broad_down_days || 0} 天。日均跌停 ${fmt(b.avg_limit_down)} 家。</p>
        <p class="dr-summary">日均涨额占比 ${pctRatio(b.avg_up_amount_ratio)}，日均额价差 ${spreadPp(b.avg_amount_spread)} 个百分点。指数型反弹 ${b.index_rebound_days || 0} 天。</p>
        <p class="dr-summary">阿姆士(TRIN，成交额口径) 日均 ${fmt(b.avg_trin)}${perCapitaText(b.avg_trin)}，小于1共 ${b.trin_lt1_days || 0} 天，大于1共 ${b.trin_gt1_days || 0} 天，等于1共 ${b.trin_eq1_days || 0} 天。区间合成 TRIN ${fmt(b.period_trin)}。</p>
        <p class="dr-summary">期初 ${esc(start.trade_date || '—')} 上涨占比 ${pctRatio(start.up_ratio)}、TRIN ${fmt(start.trin)} → 期末 ${esc(end.trade_date || '—')} 上涨占比 ${pctRatio(end.up_ratio)}、TRIN ${fmt(end.trin)}。</p>
        <p class="dr-summary">成交额口径。上涨股人均成交额约为下跌股的 1/TRIN 倍，不单独当成多空。区间合成 TRIN 按各日涨跌家数与成交额加总。额价差按每日先算再平均。上涨家数不少于下跌家数的 1.5 倍记普涨，反之为普跌，其余为分歧。</p>
        ${table(['日期', '上涨', '下跌', '上涨占比', '涨额占比', '额价差', 'TRIN', '结构'], series.map(r => [
            esc(r.trade_date), intText(r.up_count), intText(r.down_count), pctRatio(r.up_ratio), pctRatio(r.up_amount_ratio), spreadPp(r.amount_spread), fmt(r.trin), esc(r.breadth_label || '—')
        ]))}
    `;
}

function pctRatio(v) {
    if (v == null || v === '') return '—';
    const n = Number(v);
    if (!Number.isFinite(n)) return '—';
    return `${(n * 100).toFixed(1)}%`;
}

function spreadPp(v) {
    if (v == null || v === '') return '—';
    const n = Number(v);
    if (!Number.isFinite(n)) return '—';
    const pp = n * 100;
    const text = pp.toFixed(1);
    return pp > 0 ? `+${text}` : text;
}

function perCapitaText(trin) {
    const n = Number(trin);
    if (!Number.isFinite(n) || n <= 0) return '';
    return `，上涨股人均成交额约为下跌股的 ${(1 / n).toFixed(1)} 倍`;
}

function industryText(v) {
    const s = String(v == null ? '' : v).trim();
    if (!s || ['nan', 'none', 'null', '-', '--', 'nat'].indexOf(s.toLowerCase()) >= 0) return '—';
    return esc(s);
}

function esc(v) {
    return String(v == null ? '' : v)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}

function fmt(v) {
    if (v == null || v === '') return '—';
    const n = Number(v);
    if (!Number.isFinite(n)) return esc(v);
    return n.toFixed(2);
}

function intText(v) {
    if (v == null || v === '') return '—';
    const n = Number(v);
    if (!Number.isFinite(n)) return esc(v);
    return String(Math.round(n));
}

function tone(v, text) {
    const n = Number(v);
    if (!Number.isFinite(n) || n === 0) return text;
    return `<span class="${n > 0 ? 'dr-up' : 'dr-down'}">${text}</span>`;
}

function deltaText(pair, unit, digits) {
    if (!pair) return '—';
    const a = pair.from;
    const b = pair.to;
    if (a == null && b == null) return '—';
    const dgs = digits == null ? 2 : digits;
    const show = (v) => {
        if (v == null || v === '') return '—';
        const n = Number(v);
        if (!Number.isFinite(n)) return String(v);
        return dgs === 0 ? String(Math.round(n)) : n.toFixed(dgs);
    };
    if (a == null || b == null) return `${show(a)} → ${show(b)}`;
    const diff = Number(b) - Number(a);
    const sign = diff > 0 ? '+' : '';
    return `${show(a)} → ${show(b)}（${sign}${show(diff)}${unit || ''}）`;
}

function localDate(d) {
    const p = (n) => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

function stockLink(row) {
    const code = row.code || '';
    const name = row.name || code || '—';
    if (!code) return `<span class="dr-stock">${esc(name)}</span>`;
    const href = `stock.html?code=${encodeURIComponent(code)}&name=${encodeURIComponent(name)}`;
    return `<span class="dr-stock"><a class="dr-stock-link" href="${esc(href)}" target="_blank" rel="noopener noreferrer">${esc(name)}</a><span class="dr-code">${esc(code)}</span></span>`;
}

const NUM_HEADERS = ['期初收盘', '期末收盘', '区间涨跌%', '高度', '连板', '成交(万亿)', '达标天数', '上榜天数', '封单(亿)', '上涨', '下跌', '上涨占比', '涨额占比', '额价差', 'TRIN', '启动天数', '观察天数', '不确认', '高拥挤天数', '日均拥挤度', '期末拥挤度', '指数'];

function table(headers, rows, rowClasses) {
    const numAt = headers.map((h) => NUM_HEADERS.indexOf(h) >= 0);
    const cls = (i) => {
        if (headers[i] === '操作') return ' class="dr-op-cell"';
        if (numAt[i]) return ' class="num"';
        return '';
    };
    const th = headers.map((h, i) => `<th${cls(i)}>${esc(h)}</th>`).join('');
    const body = rows.length
        ? rows.map((r, idx) => {
            const rowCls = rowClasses && rowClasses[idx] ? ` class="${esc(rowClasses[idx])}"` : '';
            return `<tr${rowCls}>${r.map((c, i) => `<td${cls(i)}>${c}</td>`).join('')}</tr>`;
        }).join('')
        : `<tr><td colspan="${headers.length}" class="dr-empty-cell">暂无</td></tr>`;
    return `<div class="dr-table-wrap"><table class="dr-table"><thead><tr>${th}</tr></thead><tbody>${body}</tbody></table></div>`;
}

window.PeriodReviewWeek = createPeriodReview('week', 'wr');
window.PeriodReviewMonth = createPeriodReview('month', 'mr');
