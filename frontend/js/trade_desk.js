/**
 * 交易决策工作台（分析页 · 交易观察 · 决策工作台）
 * 不做自动下单；清单/预检/回填/提醒。
 */
const TradeDeskWorkbench = {
    API_BASE_URL: typeof API_BASE_URL !== 'undefined' ? API_BASE_URL : '',
    data: null,
    checklistCache: null,
    viewFilter: 'reinforce',

    apiBase() {
        if (window.UnifiedTradeObserve && typeof UnifiedTradeObserve.apiBase === 'function') {
            return UnifiedTradeObserve.apiBase();
        }
        return this.API_BASE_URL || '';
    },

    init() {
        const bind = (id, fn) => {
            const el = document.getElementById(id);
            if (el && !el.dataset.tdBound) {
                el.dataset.tdBound = '1';
                el.addEventListener('click', fn);
            }
        };
        bind('tdRefreshBtn', () => this.refreshChecklist(true));
        bind('tdExportBtn', () => this.exportMd());
        bind('tdAlertsBtn', () => this.runAlerts());
        bind('tdPrintBtn', () => this.printView());
        bind('tdCashSaveBtn', () => this.saveCash());
        bind('tdSettingsSaveBtn', () => this.saveSettings());
        const body = document.getElementById('tdItemBody');
        if (body && !body.dataset.tdBound) {
            body.dataset.tdBound = '1';
            body.addEventListener('click', (e) => this.onItemClick(e));
        }
        const vf = document.getElementById('tdViewFilters');
        if (vf && !vf.dataset.tdBound) {
            vf.dataset.tdBound = '1';
            vf.addEventListener('click', (e) => {
                const btn = e.target.closest('.td-view-f');
                if (!btn) return;
                this.viewFilter = btn.getAttribute('data-view') || 'all';
                vf.querySelectorAll('.td-view-f').forEach((b) => {
                    b.classList.toggle('btn-primary', b === btn);
                    b.classList.toggle('btn-secondary', b !== btn);
                });
                if (this.checklistCache) this.renderChecklist(this.checklistCache);
            });
        }
        const dateEl = document.getElementById('tdTradeDate');
        if (dateEl && !dateEl.value) {
            const d = new Date();
            d.setDate(d.getDate() - 1);
            dateEl.value = this.iso(d);
        }
    },

    iso(d) {
        const p = (n) => String(n).padStart(2, '0');
        return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
    },

    tradeDate() {
        const el = document.getElementById('tdTradeDate');
        return (el && el.value) || '';
    },

    setStatus(msg) {
        const el = document.getElementById('tdStatus');
        if (el) el.textContent = msg || '';
    },

    toast(msg, type) {
        if (window.CommonUtils && CommonUtils.showToast) CommonUtils.showToast(msg, type || 'info');
        else this.setStatus(msg);
    },

    async fetchJson(path, opts) {
        const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
        const resp = await fetchFn(`${this.apiBase()}${path}`, opts);
        const payload = await resp.json().catch(() => ({}));
        if (!resp.ok || payload.success === false) {
            throw new Error(payload.detail || payload.message || `请求失败 ${resp.status}`);
        }
        return payload;
    },

    async refresh() {
        this.init();
        this.setStatus('加载工作台…');
        try {
            const q = this.tradeDate() ? `?trade_date=${encodeURIComponent(this.tradeDate())}` : '';
            const res = await this.fetchJson(`/api/stock/trade-desk/workbench${q}`);
            this.data = res.data || {};
            this.renderPortfolio(this.data.portfolio);
            this.renderSettings((this.data.portfolio && this.data.portfolio.settings) || {});
            this.renderHardRules(this.data.hard_rules_catalog || []);
            if (this.data.checklist) this.renderChecklist(this.data.checklist);
            else {
                const body = document.getElementById('tdItemBody');
                if (body) body.innerHTML = '<tr><td colspan="9" class="empty-state">尚无清单，请点「生成/刷新清单」</td></tr>';
            }
            await this.loadAudit();
            this.setStatus(`已加载 ${this.data.trade_date || ''}（不自动下单）`);
        } catch (e) {
            this.setStatus(e.message || '加载失败');
            this.toast(e.message || '加载失败', 'error');
        }
    },

    renderPortfolio(port) {
        if (!port) return;
        const sum = document.getElementById('tdPortfolioSum');
        if (sum) {
            sum.textContent =
                `权益 ${this.fmt(port.equity)} · 现金 ${this.fmt(port.cash && port.cash.cash_amount)} · ` +
                `持仓 ${port.position_count || 0} · 持仓市值 ${this.fmt(port.positions_market_value)}`;
        }
        const cashEl = document.getElementById('tdCashInput');
        if (cashEl && port.cash) cashEl.value = port.cash.cash_amount != null ? port.cash.cash_amount : '';
        const body = document.getElementById('tdPosBody');
        if (!body) return;
        const rows = port.positions || [];
        body.innerHTML = rows.length
            ? rows
                  .map(
                      (p) => `<tr>
                <td>${this.esc(p.code)}</td><td>${this.esc(p.name || '')}</td>
                <td>${p.position_lots ?? '—'}</td>
                <td>${this.fmt(p.market_value)}</td>
                <td>${this.fmt(p.unrealized_pnl)}</td>
                <td>${this.esc(p.industry_name || '未知')}</td>
              </tr>`
                  )
                  .join('')
            : '<tr><td colspan="6" class="empty-state">暂无正式持仓</td></tr>';
    },

    renderSettings(s) {
        const set = (id, v) => {
            const el = document.getElementById(id);
            if (el && v != null) el.value = v;
        };
        set('tdMaxPosPct', Math.round(Number(s.max_position_pct || 0.2) * 100));
        set('tdMaxOpen', s.max_open_positions || 10);
        set('tdMaxIndPct', Math.round(Number(s.max_industry_pct || 0.35) * 100));
        set('tdLossPct', Math.round(Number(s.daily_loss_alert_pct || 0.03) * 100));
        const grades = (s.filter_smc_grades || ['A']).join(',');
        const gEl = document.getElementById('tdFilterGrades');
        if (gEl) {
            const opt = ['A', 'A,B', 'A,B,C'].includes(grades) ? grades : 'A';
            gEl.value = opt;
        }
        const sides = (s.filter_smc_sides || ['long']).join(',');
        const sEl = document.getElementById('tdFilterSides');
        if (sEl) sEl.value = sides.includes('short') ? 'long,short' : 'long';
        set('tdFilterMax', s.filter_smc_max != null ? s.filter_smc_max : 12);
        const chk = (id, on) => {
            const el = document.getElementById(id);
            if (el) el.checked = !!on;
        };
        chk('tdFilterReinforce', s.filter_require_reinforce !== false);
        chk('tdFilterOrphanObs', !!s.filter_include_orphan_observe);
        chk('tdFilterOrphanSt', !!s.filter_include_orphan_startup);
    },

    renderHardRules(items) {
        const el = document.getElementById('tdHardRules');
        if (!el) return;
        el.innerHTML = (items || []).map((r) => `<li>${this.esc(r.text || r)}</li>`).join('');
    },

    async loadAudit() {
        try {
            const res = await this.fetchJson('/api/stock/trade-desk/audit?limit=15');
            const el = document.getElementById('tdAudit');
            if (!el) return;
            const items = (res.data && res.data.items) || [];
            el.innerHTML = items.length
                ? items
                      .map(
                          (a) =>
                              `<li>${this.esc(a.created_at || '')} · ${this.esc(a.action)}` +
                              `${a.entity_id ? ' #' + a.entity_id : ''}</li>`
                      )
                      .join('')
                : '<li>暂无</li>';
        } catch (_) {
            /* ignore */
        }
    },

    matchViewFilter(it) {
        const f = this.viewFilter || 'all';
        const sources = it.sources || [];
        const isHold = it.item_kind === 'hold_review' || sources.indexOf('position_hold') >= 0;
        const reinforced =
            it.reinforced === true ||
            (sources.indexOf('smc_trade_grade') >= 0 &&
                (sources.some((s) => String(s).indexOf('observe:') === 0) ||
                    sources.indexOf('review_startup') >= 0));
        if (f === 'all') return true;
        if (f === 'reinforce') return reinforced || isHold;
        if (f === 'grade_a') return String(it.trade_grade || '').toUpperCase() === 'A' || isHold;
        if (f === 'precheck_ok') return !!(it.precheck && it.precheck.ok) || isHold;
        if (f === 'candidate') return it.status === 'candidate';
        if (f === 'no_hold') return !isHold;
        return true;
    },

    renderChecklist(cl) {
        this.checklistCache = cl || null;
        const body = document.getElementById('tdItemBody');
        if (!body) return;
        const all = (cl && cl.items) || [];
        const items = all.filter((it) => this.matchViewFilter(it));
        const countEl = document.getElementById('tdFilterCount');
        if (countEl) {
            const sum = (cl && cl.summary) || {};
            const tip =
                sum.filters && sum.filters.require_reinforce
                    ? ' · 生成已要求共振'
                    : '';
            countEl.textContent = `显示 ${items.length} / 共 ${all.length}${tip}`;
        }
        if (!all.length) {
            body.innerHTML = '<tr><td colspan="9" class="empty-state">清单为空</td></tr>';
            return;
        }
        if (!items.length) {
            body.innerHTML =
                '<tr><td colspan="9" class="empty-state">当前筛选无匹配项，可切换「全部」或放宽生成筛选后刷新</td></tr>';
            return;
        }
        body.innerHTML = items
            .map((it) => {
                const zone =
                    it.zone_low != null
                        ? `${this.esc(it.zone_label || '')}[${this.fmt(it.zone_low)}-${this.fmt(it.zone_high)}]`
                        : '—';
                const pre = it.precheck || {};
                const preTxt = pre.ok ? '通过' : '建议否决';
                const preTitle = (pre.reasons || []).join('；');
                const sources = (it.sources || []).join(',');
                const rf = it.reinforced
                    ? ' ·共振'
                    : sources.indexOf('smc_trade_grade') >= 0 &&
                        (sources.indexOf('review_startup') >= 0 ||
                            (it.sources || []).some((s) => String(s).indexOf('observe:') === 0))
                      ? ' ·共振'
                      : '';
                return `<tr data-id="${it.id}">
                  <td><a href="stock.html?code=${encodeURIComponent(it.code)}" target="_blank" rel="noopener">${this.esc(it.code)}</a></td>
                  <td>${this.esc(it.name || '')}</td>
                  <td>${this.esc(it.side || '')}</td>
                  <td>${this.esc(it.trade_grade || '—')}</td>
                  <td title="${this.esc(it.trade_hint || '')}">${zone}</td>
                  <td title="${this.esc(preTitle)}">${preTxt}</td>
                  <td>${this.esc(it.status)}</td>
                  <td title="${this.esc(sources)}">${this.esc(sources)}${rf}</td>
                  <td>
                    <button type="button" class="btn btn-secondary td-act" data-act="confirm" data-id="${it.id}">确认</button>
                    <button type="button" class="btn btn-secondary td-act" data-act="ordered" data-id="${it.id}">已下单</button>
                    <button type="button" class="btn btn-secondary td-act" data-act="fill" data-id="${it.id}">回填</button>
                  </td>
                </tr>`;
            })
            .join('');
    },

    async refreshChecklist(force) {
        this.setStatus('生成清单…');
        try {
            const q = this.tradeDate() ? `?trade_date=${encodeURIComponent(this.tradeDate())}` : '';
            const res = await this.fetchJson(`/api/stock/trade-desk/checklist/refresh${q}`, {
                method: 'POST',
            });
            this.renderChecklist(res.data || {});
            await this.refresh();
            this.toast('清单已刷新', 'success');
        } catch (e) {
            this.toast(e.message || '刷新失败', 'error');
        }
    },

    async saveCash() {
        const el = document.getElementById('tdCashInput');
        const v = el ? Number(el.value) : NaN;
        if (Number.isNaN(v) || v < 0) {
            this.toast('请输入有效现金', 'error');
            return;
        }
        try {
            await this.fetchJson('/api/stock/trade-desk/cash', {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ cash_amount: v }),
            });
            this.toast('现金已保存', 'success');
            this.refresh();
        } catch (e) {
            this.toast(e.message || '保存失败', 'error');
        }
    },

    async saveSettings() {
        const num = (id) => {
            const el = document.getElementById(id);
            return el ? Number(el.value) : NaN;
        };
        const val = (id) => {
            const el = document.getElementById(id);
            return el ? el.value : '';
        };
        const checked = (id) => {
            const el = document.getElementById(id);
            return !!(el && el.checked);
        };
        const body = {
            max_position_pct: num('tdMaxPosPct') / 100,
            max_open_positions: num('tdMaxOpen'),
            max_industry_pct: num('tdMaxIndPct') / 100,
            daily_loss_alert_pct: num('tdLossPct') / 100,
            filter_smc_grades: String(val('tdFilterGrades') || 'A')
                .split(',')
                .map((x) => x.trim())
                .filter(Boolean),
            filter_smc_sides: String(val('tdFilterSides') || 'long')
                .split(',')
                .map((x) => x.trim())
                .filter(Boolean),
            filter_smc_max: num('tdFilterMax') || 12,
            filter_require_reinforce: checked('tdFilterReinforce'),
            filter_include_orphan_observe: checked('tdFilterOrphanObs'),
            filter_include_orphan_startup: checked('tdFilterOrphanSt'),
        };
        try {
            await this.fetchJson('/api/stock/trade-desk/settings', {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body),
            });
            this.toast('设置已保存；请点「生成/刷新清单」使筛选生效', 'success');
        } catch (e) {
            this.toast(e.message || '保存失败', 'error');
        }
    },

    async onItemClick(e) {
        const btn = e.target.closest('.td-act');
        if (!btn) return;
        const id = Number(btn.getAttribute('data-id'));
        const act = btn.getAttribute('data-act');
        if (!id || !act) return;
        try {
            if (act === 'confirm') {
                const note = window.prompt('确认备注（预检未通过时必填）', '') || '';
                await this.fetchJson(`/api/stock/trade-desk/checklist/items/${id}/confirm`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ note, force: false }),
                });
                this.toast('已确认', 'success');
            } else if (act === 'ordered') {
                await this.fetchJson(`/api/stock/trade-desk/checklist/items/${id}/ordered`, {
                    method: 'POST',
                });
                this.toast('已标记人工下单', 'success');
            } else if (act === 'fill') {
                const price = Number(window.prompt('成交价', '') || '');
                const lots = Number(window.prompt('成交手数', '0') || '0');
                if (!price || price <= 0) {
                    this.toast('请输入成交价', 'error');
                    return;
                }
                await this.fetchJson(`/api/stock/trade-desk/checklist/items/${id}/fill`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ fill_price: price, fill_lots: lots }),
                });
                this.toast('已回填', 'success');
            }
            // 勿 refresh 重建清单（会清空确认状态），只重载工作台
            await this.reloadChecklist();
            await this.loadAudit();
        } catch (err) {
            this.toast(err.message || '操作失败', 'error');
        }
    },

    async reloadChecklist() {
        const q = this.tradeDate() ? `?trade_date=${encodeURIComponent(this.tradeDate())}` : '';
        const res = await this.fetchJson(`/api/stock/trade-desk/checklist${q}`);
        if (res.data) this.renderChecklist(res.data);
    },

    async exportMd() {
        try {
            const q = this.tradeDate() ? `?trade_date=${encodeURIComponent(this.tradeDate())}` : '';
            const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
            const resp = await fetchFn(`${this.apiBase()}/api/stock/trade-desk/checklist/export.md${q}`);
            if (!resp.ok) throw new Error(`导出失败 ${resp.status}`);
            const text = await resp.text();
            const blob = new Blob([text], { type: 'text/markdown;charset=utf-8' });
            const a = document.createElement('a');
            a.href = URL.createObjectURL(blob);
            a.download = `trade_desk_${this.tradeDate() || 'latest'}.md`;
            a.click();
            URL.revokeObjectURL(a.href);
        } catch (e) {
            this.toast(e.message || '导出失败', 'error');
        }
    },

    async runAlerts() {
        try {
            const q = this.tradeDate()
                ? `?trade_date=${encodeURIComponent(this.tradeDate())}&push=false`
                : '?push=false';
            const res = await this.fetchJson(`/api/stock/trade-desk/alerts/run${q}`, { method: 'POST' });
            const box = document.getElementById('tdAlertsBox');
            const alerts = (res.data && res.data.alerts) || [];
            if (box) {
                box.hidden = false;
                box.innerHTML = alerts.length
                    ? `<strong>提醒 ${alerts.length} 条</strong><ul>${alerts
                          .map((a) => `<li>[${this.esc(a.level)}] ${this.esc(a.text)}</li>`)
                          .join('')}</ul>`
                    : '暂无提醒';
            }
            this.toast(`提醒 ${alerts.length} 条`, 'success');
        } catch (e) {
            this.toast(e.message || '提醒失败', 'error');
        }
    },

    printView() {
        const area = document.getElementById('tdPrintArea');
        if (!area) return;
        const w = window.open('', '_blank');
        if (!w) {
            this.toast('请允许弹窗以打印', 'error');
            return;
        }
        w.document.write(
            `<html><head><title>交易决策清单</title>
            <style>body{font-family:sans-serif;padding:16px} table{border-collapse:collapse;width:100%}
            th,td{border:1px solid #ccc;padding:6px;font-size:12px} h1{font-size:18px}</style></head><body>`
        );
        w.document.write(`<h1>交易决策清单 ${this.esc(this.tradeDate())}</h1>`);
        w.document.write('<p>系统不自动下单。请在券商端人工执行。</p>');
        w.document.write(area.innerHTML);
        w.document.write('</body></html>');
        w.document.close();
        w.focus();
        w.print();
    },

    fmt(v) {
        if (v == null || v === '') return '—';
        const n = Number(v);
        if (Number.isNaN(n)) return String(v);
        return n.toFixed(2);
    },

    esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    },
};

if (typeof window !== 'undefined') {
    window.TradeDeskWorkbench = TradeDeskWorkbench;
    document.addEventListener('DOMContentLoaded', () => {
        try {
            TradeDeskWorkbench.init();
        } catch (_) {
            /* ignore */
        }
    });
}
