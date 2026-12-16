/**
 * SMC 聪明钱结构策略 — 单股历史追溯页（对标 stock_csb_trace.js）
 */
(function () {
  const apiBase = (typeof Config !== 'undefined' && Config.getApiBaseUrl)
    ? (Config.getApiBaseUrl() || '').replace(/\/+$/, '')
    : '';

  function escapeHtml(s) {
    if (s == null) return '';
    return String(s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function fmt(v, n) {
    if (v == null || v === '') return '--';
    const x = Number(v);
    return Number.isFinite(x) ? x.toFixed(n == null ? 2 : n) : String(v);
  }

  function setRegion(el, shown, display) {
    if (!el) return;
    if (shown) {
      el.hidden = false;
      if (display) el.style.display = display;
    } else {
      el.hidden = true;
      el.style.display = '';
    }
  }

  function yn(v, yesClass) {
    if (v === true) return `<span class="${yesClass || 'buy-yes'}">是</span>`;
    if (v === false) return '否';
    return '--';
  }

  function signalTypeLabel(t) {
    const s = String(t || '').trim();
    const map = {
      SMC_RETEST_CONFIRM: '回踩确认买点',
      SMC_IDM_REVERSAL: '二次诱盘反转',
      SMC_BOS_PULLBACK: '趋势延续回踩',
      SMC_SETUP: '结构观察(SETUP)',
    };
    return map[s] || s || '--';
  }

  function authHeaders() {
    const token = localStorage.getItem('token') || localStorage.getItem('access_token') || '';
    const h = { 'Content-Type': 'application/json' };
    if (token) h.Authorization = `Bearer ${token}`;
    return h;
  }

  class StockSmcTracePage {
    constructor() {
      const params = new URLSearchParams(window.location.search);
      this.code = (params.get('code') || '').trim();
      this.name = decodeURIComponent(params.get('name') || '');
      this.configId = params.get('config_id') ? Number(params.get('config_id')) : null;
      this.configOptions = [];
      this.allData = [];
      this.currentPage = 1;
      this.pageSize = 30;
      this.totalPages = 0;
      this.busy = false;

      this.showName(this.name);
      const codeEl = document.getElementById('stockCode');
      if (codeEl && this.code) codeEl.value = this.code;
      this.setDefaultDates();
      const startEl = document.getElementById('startDate');
      const endEl = document.getElementById('endDate');
      if (startEl && params.get('start')) startEl.value = params.get('start');
      if (endEl && params.get('end')) endEl.value = params.get('end');
      const entryOnlyEl = document.getElementById('entryOnly');
      if (entryOnlyEl && params.get('entry_only') === 'true') entryOnlyEl.checked = true;

      document.getElementById('smcTraceForm')?.addEventListener('submit', (e) => {
        e.preventDefault();
        if (this.busy) return;
        void this.fetchData(false);
      });
      document.getElementById('forceComputeBtn')?.addEventListener('click', () => {
        if (this.busy) return;
        void this.forceCompute();
      });
      document.getElementById('configSelect')?.addEventListener('change', () => {
        if (this.busy) return;
        this.configId = Number(document.getElementById('configSelect').value) || null;
        if ((document.getElementById('stockCode')?.value || '').trim()) {
          void this.fetchData(false);
        }
      });
      document.getElementById('firstPage')?.addEventListener('click', () => this.goToPage(1));
      document.getElementById('prevPage')?.addEventListener('click', () => this.goToPage(this.currentPage - 1));
      document.getElementById('nextPage')?.addEventListener('click', () => this.goToPage(this.currentPage + 1));
      document.getElementById('lastPage')?.addEventListener('click', () => this.goToPage(this.totalPages));

      const tbody = document.querySelector('#traceTable tbody');
      if (tbody) {
        tbody.addEventListener('click', (e) => {
          const recomputeBtn = e.target.closest('.smc-recompute-day');
          if (recomputeBtn) {
            e.preventDefault();
            if (this.busy) return;
            const day = (recomputeBtn.getAttribute('data-date') || '').trim();
            if (day) void this.forceComputeSingleDay(day);
            return;
          }
          const detailBtn = e.target.closest('.smc-score-detail-toggle');
          if (!detailBtn) return;
          e.preventDefault();
          const rowIndex = detailBtn.getAttribute('data-row');
          const detailRow = tbody.querySelector(`tr.smc-score-detail-row[data-detail-for="${rowIndex}"]`);
          if (!detailRow) return;
          const show = detailRow.style.display === 'none' || !detailRow.style.display;
          detailRow.style.display = show ? 'table-row' : 'none';
          detailBtn.classList.toggle('active', show);
        });
      }

      this.updatePagination();
      void this.loadConfigs().then(() => {
        if (this.code) void this.fetchData(false);
      });
    }

    showName(name) {
      const text = String(name || '').trim();
      this.name = text;
      const display = document.getElementById('stockDisplay');
      if (display) display.textContent = text || '--';
    }

    setDefaultDates() {
      const today = new Date();
      const defaultStart = new Date(today.getTime() - 180 * 24 * 60 * 60 * 1000);
      const startEl = document.getElementById('startDate');
      const endEl = document.getElementById('endDate');
      if (startEl) startEl.value = this.formatDate(defaultStart);
      if (endEl) endEl.value = this.formatDate(today);
    }

    formatDate(d) {
      const y = d.getFullYear();
      const m = String(d.getMonth() + 1).padStart(2, '0');
      const day = String(d.getDate()).padStart(2, '0');
      return `${y}-${m}-${day}`;
    }

    setBusy(running, msg) {
      this.busy = !!running;
      const forceBtn = document.getElementById('forceComputeBtn');
      const searchBtn = document.getElementById('searchBtn');
      const sel = document.getElementById('configSelect');
      if (forceBtn) {
        forceBtn.disabled = this.busy;
        forceBtn.textContent = this.busy ? '计算中…' : '强制重新计算';
      }
      if (searchBtn) searchBtn.disabled = this.busy;
      if (sel) sel.disabled = this.busy;
      ['startDate', 'endDate', 'entryOnly', 'stockCode'].forEach((id) => {
        const el = document.getElementById(id);
        if (el) el.disabled = this.busy;
      });
      const prog = document.getElementById('forceComputeProgress');
      if (prog) {
        if (msg) {
          prog.textContent = msg;
          setRegion(prog, true);
        } else {
          setRegion(prog, false);
        }
      }
      if (!this.busy) this.updatePagination();
    }

    renderConfigOptions(configs, selectedId) {
      const sel = document.getElementById('configSelect');
      if (!sel || !Array.isArray(configs)) return;
      this.configOptions = configs;
      const cur = selectedId != null ? Number(selectedId) : this.configId;
      sel.innerHTML = configs
        .map((c) => {
          const label = `${c.name || `版本${c.id}`}${c.is_default ? ' (默认)' : ''}`;
          const selected = cur != null ? Number(c.id) === cur : !!c.is_default;
          return `<option value="${escapeHtml(c.id)}"${selected ? ' selected' : ''}>${escapeHtml(label)}</option>`;
        })
        .join('');
      if (sel.value) this.configId = Number(sel.value) || null;
    }

    async loadConfigs() {
      try {
        const res = await fetch(`${apiBase}/api/stock/smc-strategy/configs`, { headers: authHeaders() });
        const json = await res.json().catch(() => ({}));
        if (res.ok && Array.isArray(json.data)) {
          this.renderConfigOptions(json.data, this.configId);
        }
      } catch (_) {
        // 忽略配置拉取失败，查询时会自动回退默认版本
      }
    }

    async fetchData(forceRecompute) {
      const code = (document.getElementById('stockCode')?.value || '').trim();
      const startDate = (document.getElementById('startDate')?.value || '').trim();
      const endDate = (document.getElementById('endDate')?.value || '').trim();
      const entryOnly = !!document.getElementById('entryOnly')?.checked;
      const metaEl = document.getElementById('metaMsg');
      const loadingEl = document.getElementById('loadingMsg');
      const emptyEl = document.getElementById('emptyMsg');

      if (!code) {
        if (metaEl) metaEl.textContent = '请输入 6 位股票代码';
        return;
      }
      this.code = code;

      setRegion(loadingEl, true);
      setRegion(emptyEl, false);
      this.setBusy(true, forceRecompute ? `正在覆盖重算 ${code}（${startDate || '--'} ~ ${endDate || '--'}）…` : '');

      try {
        const q = new URLSearchParams();
        if (this.configId) q.set('config_id', String(this.configId));
        if (startDate) q.set('start_date', startDate);
        if (endDate) q.set('end_date', endDate);
        if (entryOnly) q.set('entry_only', 'true');
        if (forceRecompute) q.set('force_recompute', 'true');

        const url = `${apiBase}/api/stock/smc-strategy/history/${encodeURIComponent(code)}?${q.toString()}`;
        const res = await fetch(url, { headers: authHeaders() });
        const data = await res.json().catch(() => ({}));
        if (!res.ok || data.success === false) {
          throw new Error(data.detail || data.message || `请求失败 (${res.status})`);
        }

        if (Array.isArray(data.configs) && data.configs.length) {
          this.renderConfigOptions(data.configs, data.config_id);
        }
        if (data.name) this.showName(data.name);

        this.allData = Array.isArray(data.items) ? data.items : [];
        this.currentPage = 1;
        this.totalPages = Math.max(1, Math.ceil(this.allData.length / this.pageSize));
        this.renderPage();

        const parts = [
          `版本：${data.config_name || `ID=${data.config_id || '--'}`}`,
          `区间：${data.start_date || startDate || '--'} ~ ${data.end_date || endDate || '--'}（${data.total_trading_days ?? '--'} 交易日）`,
          `命中 ${this.allData.length} 条`,
        ];
        if (data.cached_days != null || data.computed_days != null) {
          parts.push(`缓存 ${data.cached_days ?? 0} 日 / 补算 ${data.computed_days ?? 0} 日`);
        }
        if (data.warning) parts.push(`提示：${data.warning}`);
        if (metaEl) metaEl.textContent = parts.join(' · ');

        setRegion(emptyEl, this.allData.length === 0);
      } catch (err) {
        if (metaEl) metaEl.textContent = `查询失败：${err.message || err}`;
        this.allData = [];
        this.renderPage();
        setRegion(emptyEl, true);
      } finally {
        setRegion(loadingEl, false);
        this.setBusy(false, '');
      }
    }

    async forceCompute() {
      const code = (document.getElementById('stockCode')?.value || '').trim();
      const startDate = (document.getElementById('startDate')?.value || '').trim();
      const endDate = (document.getElementById('endDate')?.value || '').trim();
      if (!code) {
        alert('请先输入股票代码');
        return;
      }
      const ok = window.confirm(
        `将强制重新计算 ${code} 在 ${startDate || '起始日'} ~ ${endDate || '结束日'} 区间的全部 SMC 信号并覆盖预计算缓存，是否继续？`
      );
      if (!ok) return;
      await this.fetchData(true);
    }

    async forceComputeSingleDay(day) {
      const code = (document.getElementById('stockCode')?.value || '').trim();
      if (!code || !day) return;
      const ok = window.confirm(`仅重新计算 ${code} 在 ${day} 这一天的 SMC 信号并覆盖缓存，是否继续？`);
      if (!ok) return;

      this.setBusy(true, `正在单日重算 ${code} @ ${day}…`);
      try {
        const q = new URLSearchParams({
          start_date: day,
          end_date: day,
          force_recompute: 'true',
        });
        if (this.configId) q.set('config_id', String(this.configId));
        const url = `${apiBase}/api/stock/smc-strategy/history/${encodeURIComponent(code)}?${q.toString()}`;
        const res = await fetch(url, { headers: authHeaders() });
        const data = await res.json().catch(() => ({}));
        if (!res.ok || data.success === false) {
          throw new Error(data.detail || data.message || `请求失败 (${res.status})`);
        }
      } catch (err) {
        alert(`单日重算失败：${err.message || err}`);
      } finally {
        this.setBusy(false, '');
      }
      await this.fetchData(false);
    }

    goToPage(p) {
      if (this.totalPages <= 0) return;
      this.currentPage = Math.max(1, Math.min(this.totalPages, p));
      this.renderPage();
    }

    updatePagination() {
      const total = this.allData.length;
      this.totalPages = total ? Math.ceil(total / this.pageSize) : 0;
      const info = document.getElementById('pageInfo');
      if (info) {
        info.textContent = total
          ? `第 ${this.currentPage} / ${this.totalPages} 页（共 ${total} 条）`
          : '第 0 / 0 页';
      }
      const first = document.getElementById('firstPage');
      const prev = document.getElementById('prevPage');
      const next = document.getElementById('nextPage');
      const last = document.getElementById('lastPage');
      if (first) first.disabled = this.currentPage <= 1 || total === 0;
      if (prev) prev.disabled = this.currentPage <= 1 || total === 0;
      if (next) next.disabled = this.currentPage >= this.totalPages || total === 0;
      if (last) last.disabled = this.currentPage >= this.totalPages || total === 0;
    }

    renderPage() {
      const tbody = document.querySelector('#traceTable tbody');
      if (!tbody) return;
      if (!this.allData.length) {
        tbody.innerHTML = '';
        this.updatePagination();
        return;
      }
      const start = (this.currentPage - 1) * this.pageSize;
      const slice = this.allData.slice(start, start + this.pageSize);
      const html = [];

      slice.forEach((r, idx) => {
        const rowKey = `${start + idx}`;
        const td = escapeHtml(String(r.trade_date || '').slice(0, 10));
        const stLabel = escapeHtml(r.signal_type_label || signalTypeLabel(r.signal_type));
        const grade = escapeHtml(r.trade_grade || 'B');
        const zone = r.zone_low != null && r.zone_high != null
          ? `${escapeHtml(r.zone_kind || r.zone_type || '')} [${fmt(r.zone_low)}–${fmt(r.zone_high)}]`
          : '--';
        const confirmTags = [];
        const patternLabel =
          typeof window.smcRetestPatternLabel === 'function'
            ? window.smcRetestPatternLabel(r)
            : r.retest_pattern;
        if (patternLabel) confirmTags.push(patternLabel);
        if (r.idm_detected) confirmTags.push('二次诱盘IDM');
        const confirmStr = confirmTags.length ? escapeHtml(confirmTags.join(' / ')) : '--';
        const slStr = r.stop_loss != null
          ? `${fmt(r.stop_loss)}${r.risk_pct != null ? ` (${fmt(r.risk_pct, 1)}%)` : ''}`
          : '--';
        const tpStr = r.tp1 != null || r.tp2 != null
          ? `${fmt(r.tp1)} / ${fmt(r.tp2)}`
          : '--';
        const rrStr = r.rr_tp2 != null ? `${fmt(r.rr_tp2, 2)}R` : '--';
        const srcText = r.source === 'computed' ? '实时补算' : '预计算';
        const detailHtml = (window.SmcScoreDetail && typeof window.SmcScoreDetail.render === 'function')
          ? window.SmcScoreDetail.render(r)
          : (typeof window.renderSmcScoreDetail === 'function' ? window.renderSmcScoreDetail(r) : '<div class="gms-detail-empty">暂无明细</div>');

        html.push(`
          <tr>
            <td>${td}</td>
            <td><strong>${stLabel}</strong></td>
            <td>${grade}${r.sweep_resonance ? ' · 共振' : ''}</td>
            <td>${yn(!!r.entry_signal)}</td>
            <td>${fmt(r.score, 1)}</td>
            <td>${fmt(r.close != null ? r.close : r.close_price)}</td>
            <td>${zone}</td>
            <td title="${escapeHtml(r.retest_pattern || '')}">${confirmStr}</td>
            <td>${slStr}</td>
            <td>${tpStr}</td>
            <td>${rrStr}</td>
            <td>${srcText}</td>
            <td>
              <button type="button" class="gms-op-btn smc-recompute-day" data-date="${td}" title="单日重算该交易日">重算</button>
              <button type="button" class="gms-op-btn smc-score-detail-toggle" data-row="${rowKey}">明细</button>
            </td>
          </tr>
          <tr class="smc-score-detail-row" data-detail-for="${rowKey}" style="display:none;">
            <td colspan="13">${detailHtml}</td>
          </tr>
        `);
      });

      tbody.innerHTML = html.join('');
      this.updatePagination();
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => new StockSmcTracePage());
  } else {
    new StockSmcTracePage();
  }
})();
