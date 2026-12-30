/**
 * 分析频道 · 个股相对强度分析（A股 / 港股 RS Rating 排行 + 批量个股分析）
 */
(function (global) {
  'use strict';

  const TRACE_PAGE = 'stock_rs_trace.html';

  function apiBase() {
    // 与 rpe_screening / common.js 对齐：优先 Config，其次脚本全局 API_BASE_URL
    if (typeof global.Config !== 'undefined' && Config && typeof Config.getApiBaseUrl === 'function') {
      const b = String(Config.getApiBaseUrl() || '').replace(/\/+$/, '');
      if (b) return b;
    }
    if (typeof global.API_BASE_URL === 'string' && global.API_BASE_URL) {
      return global.API_BASE_URL.replace(/\/+$/, '');
    }
    try {
      // common.js 顶层 const 不挂 window，但同页脚本可见
      if (typeof API_BASE_URL === 'string' && API_BASE_URL) {
        return String(API_BASE_URL).replace(/\/+$/, '');
      }
    } catch (e) { /* ignore */ }
    // 本地静态站（非 80/443/5000）兜底直连后端
    try {
      const host = global.location && global.location.hostname;
      const port = String((global.location && global.location.port) || '');
      const protocol = (global.location && global.location.protocol) || 'http:';
      if (
        (host === 'localhost' || host === '127.0.0.1') &&
        port &&
        port !== '80' &&
        port !== '443' &&
        port !== '5000'
      ) {
        return `${protocol}//${host}:5000`;
      }
    } catch (e2) { /* ignore */ }
    return '';
  }

  function apiUrl(path) {
    const p = path.startsWith('/') ? path : `/${path}`;
    return `${apiBase()}${p}`;
  }

  const state = {
    market: 'CN',
    page: 1,
    pageSize: 50,
    total: 0,
    asof: null,
    rows: [],
    sectorSummary: [],
    conceptSummary: [],
    selected: new Map(), // code -> { code, name, market }
    preset: '',
    sortBy: 'rs_rating',
    sortDir: 'desc',
    industry: '',
    conceptCode: '',
    conceptName: '',
    viewMode: 'pro', // 'pro' | 'classic'
    resonanceTab: 'concept', // 'concept' | 'industry'
    loaded: false,
    loading: false,
    binding: false,
    watchlistBusy: false,
  };

  function toast(msg, type) {
    if (global.CommonUtils && CommonUtils.showToast) {
      CommonUtils.showToast(msg, type || 'info');
      return;
    }
    console.log(`[rsa] ${msg}`);
  }

  function authFetch(url, opts) {
    if (typeof global.authFetch === 'function') {
      return global.authFetch(url, opts || {});
    }
    if (typeof global.Auth !== 'undefined' && Auth.fetch) {
      return Auth.fetch(url, opts || {});
    }
    return fetch(url, opts || {});
  }

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function fmtRoc(v) {
    if (v == null || v === '' || Number.isNaN(Number(v))) return '--';
    const n = Number(v) * 100;
    const sign = n > 0 ? '+' : '';
    return `${sign}${n.toFixed(1)}%`;
  }

  function rocClass(v) {
    if (v == null || v === '' || Number.isNaN(Number(v))) return '';
    const n = Number(v);
    if (n > 0) return 'rsa-up';
    if (n < 0) return 'rsa-down';
    return '';
  }

  function fmtRaw(v) {
    if (v == null || v === '' || Number.isNaN(Number(v))) return '--';
    return Number(v).toFixed(4);
  }

  function rsToneClass(rating) {
    const n = Number(rating);
    if (!Number.isFinite(n)) return '';
    if (n >= 90) return 'rsa-tone-strong';
    if (n >= 70) return 'rsa-tone-good';
    if (n >= 50) return 'rsa-tone-mid';
    return 'rsa-tone-weak';
  }

  function currentMarket() {
    const el = document.querySelector('input[name="rsaMarket"]:checked');
    return el && el.value === 'HK' ? 'HK' : 'CN';
  }

  function isProView() {
    return currentMarket() === 'CN' && state.viewMode === 'pro';
  }

  function currentColSpan() {
    return isProView() ? 9 : 13;
  }

  function fmtDeltaBadge(v, titlePrefix) {
    if (v == null || v === '' || Number.isNaN(Number(v))) return '';
    const n = Number(v);
    if (n === 0) return '<span class="rsa-delta rsa-delta--flat" title="10日无变化">0</span>';
    const cls = n > 0 ? 'rsa-delta--up' : 'rsa-delta--down';
    const arrow = n > 0 ? '↑' : '↓';
    const title = `${titlePrefix || '10日变化'} ${n > 0 ? '+' : ''}${n}`;
    return `<span class="rsa-delta ${cls}" title="${esc(title)}">${arrow}${Math.abs(n)}</span>`;
  }

  function fmtRpsBadge(v, label) {
    if (v == null || v === '' || Number.isNaN(Number(v))) {
      return `<span class="rsa-rps-chip rsa-rps-chip--na" title="${esc(label)}">--</span>`;
    }
    const n = Number(v);
    let cls = 'rsa-rps-chip--mid';
    if (n >= 90) cls = 'rsa-rps-chip--hot';
    else if (n >= 85) cls = 'rsa-rps-chip--strong';
    else if (n < 50) cls = 'rsa-rps-chip--weak';
    return `<span class="rsa-rps-chip ${cls}" title="${esc(label)}: ${n}">${n}</span>`;
  }

  function fmtAmountYi(yi) {
    if (yi == null || yi === '' || Number.isNaN(Number(yi))) return '--';
    return `${Number(yi).toFixed(2)}亿`;
  }

  function fmtPct(v) {
    if (v == null || v === '' || Number.isNaN(Number(v))) return '--';
    const n = Number(v) * 100;
    const sign = n > 0 ? '+' : '';
    return `${sign}${n.toFixed(1)}%`;
  }

  function biasClass(v) {
    if (v == null || v === '' || Number.isNaN(Number(v))) return '';
    const n = Number(v);
    if (n > 0.15) return 'rsa-bias-high';
    if (n >= -0.03 && n <= 0.05) return 'rsa-bias-buy';
    return '';
  }

  function syncBoardWrap() {
    const isCn = currentMarket() === 'CN';
    const wrap = document.getElementById('rsaBoardWrap');
    if (wrap) wrap.style.display = isCn ? '' : 'none';
    const cnTools = document.getElementById('rsaCnToolsWrap');
    if (cnTools) cnTools.style.display = isCn ? '' : 'none';
    const resBar = document.getElementById('rsaResonanceBar');
    if (resBar) resBar.hidden = !isCn || (!state.conceptSummary.length && !state.sectorSummary.length);
  }

  function syncActiveScopeTag() {
    const el = document.getElementById('rsaActiveScopeTag');
    if (!el) return;
    if (currentMarket() !== 'CN' || (!state.industry && !state.conceptCode)) {
      el.hidden = true;
      el.innerHTML = '';
      return;
    }
    const label = state.conceptCode
      ? `概念：${state.conceptName || state.conceptCode}`
      : `行业：${state.industry}`;
    el.hidden = false;
    el.innerHTML = `<span>${esc(label)}</span><button type="button" class="rsa-scope-clear" title="清除板块过滤" aria-label="清除板块过滤">×</button>`;
  }

  function selectedBoardSegments() {
    if (currentMarket() !== 'CN') return [];
    return Array.from(document.querySelectorAll('input[name="rsaCnBoard"]:checked'))
      .map((c) => String(c.value || '').trim().toUpperCase())
      .filter(Boolean);
  }

  function updateBatchBtn() {
    const btn = document.getElementById('rsaBatchAnalyzeBtn');
    const wlBtn = document.getElementById('rsaBatchWatchlistBtn');
    const meta = document.getElementById('rsaMeta');
    const n = state.selected.size;
    if (btn) btn.disabled = n === 0;
    if (wlBtn) wlBtn.disabled = n === 0 || !!state.watchlistBusy;
    if (meta && state.loaded) {
      const base = state.asof
        ? `基准日 ${state.asof} · 共 ${state.total} 只 · 第 ${state.page} 页`
        : `共 ${state.total} 只`;
      meta.textContent = n > 0 ? `${base} · 已选 ${n}` : base;
    }
  }

  function buildQueryFixed() {
    const params = new URLSearchParams();
    const mkt = currentMarket();
    params.set('market', mkt);
    params.set('page', String(state.page));
    params.set('page_size', String(state.pageSize));
    const kw = document.getElementById('rsaKeyword');
    if (kw && kw.value.trim()) params.set('keyword', kw.value.trim());
    const dateEl = document.getElementById('rsaDate');
    if (dateEl && dateEl.value) params.set('date', dateEl.value);
    const minEl = document.getElementById('rsaMinRating');
    if (minEl && minEl.value) params.set('min_rating', minEl.value);
    selectedBoardSegments().forEach((s) => params.append('cn_board_segments', s));
    if (mkt === 'CN') {
      if (state.sortBy) params.set('sort_by', state.sortBy);
      if (state.sortDir) params.set('sort_dir', state.sortDir);
      if (state.preset) params.set('preset', state.preset);
      const minAmt = document.getElementById('rsaMinAmount');
      if (minAmt && minAmt.value) params.set('min_amount', minAmt.value);
      const maxBiasCb = document.getElementById('rsaMaxBiasCb');
      if (maxBiasCb && maxBiasCb.checked) params.set('max_bias_20', '0.15');
      const shortCb = document.getElementById('rsaShortHistCb');
      if (shortCb && shortCb.checked) params.set('include_short_history', 'true');
      if (state.industry) params.set('industry', state.industry);
      if (state.conceptCode) params.set('concept_code', state.conceptCode);
    }
    return params;
  }

  function renderSortTh(label, sortKey, extraCls, title) {
    const isCn = currentMarket() === 'CN';
    const cls = [extraCls || '', isCn ? 'rsa-sortable' : ''].filter(Boolean).join(' ');
    if (!isCn) {
      return `<th class="${esc(cls)}"${title ? ` title="${esc(title)}"` : ''}>${esc(label)}</th>`;
    }
    const active = state.sortBy === sortKey;
    const arrow = active ? (state.sortDir === 'asc' ? ' ▲' : ' ▼') : '';
    return `<th class="${esc(cls)}${active ? ' is-sorted' : ''}" data-sort="${esc(sortKey)}"${title ? ` title="${esc(title)}"` : ''}>${esc(label)}<span class="rsa-sort-ind">${arrow}</span></th>`;
  }

  function renderTableHead() {
    const head = document.getElementById('rsaTableHead');
    if (!head) return;
    if (isProView()) {
      head.innerHTML = `<tr>
        <th class="rsa-col-check"><input type="checkbox" id="rsaSelectAllCb" title="全选/取消全选本页" aria-label="全选本页"></th>
        ${renderSortTh('综合RS', 'rs_rating', 'rsa-num', 'IBD综合RS Rating（附10日变化）')}
        <th class="rsa-rps-th">
          <span class="rsa-rps-hlink${state.sortBy === 'rps_20' ? ' is-sorted' : ''}" data-sort="rps_20" title="按RPS20排序">RPS20</span> /
          <span class="rsa-rps-hlink${state.sortBy === 'rps_50' ? ' is-sorted' : ''}" data-sort="rps_50" title="按RPS50排序">50</span> /
          <span class="rsa-rps-hlink${state.sortBy === 'rps_120' ? ' is-sorted' : ''}" data-sort="rps_120" title="按RPS120排序">120</span>
        </th>
        <th>代码</th>
        <th>名称 / 行业</th>
        ${renderSortTh('20日均额', 'avg_amount_20', 'rsa-num', '近20个有效交易日日均成交额（亿元）')}
        ${renderSortTh('乖离 / 回撤', 'bias_20', 'rsa-num', '20日均线乖离率 / 距近250日高点回撤')}
        <th>基准日</th>
        <th class="rsa-col-ops">操作</th>
      </tr>`;
    } else {
      head.innerHTML = `<tr>
        <th class="rsa-col-check"><input type="checkbox" id="rsaSelectAllCb" title="全选/取消全选本页" aria-label="全选本页"></th>
        ${renderSortTh('RS', 'rs_rating', 'rsa-num')}
        <th>强弱</th>
        <th>代码</th>
        <th>名称</th>
        <th>基准日</th>
        ${renderSortTh('近63日', 'roc_63', 'rsa-num')}
        ${renderSortTh('近126日', 'roc_126', 'rsa-num')}
        ${renderSortTh('近189日', 'roc_189', 'rsa-num')}
        ${renderSortTh('近252日', 'roc_252', 'rsa-num')}
        <th class="rsa-num">RS_Raw</th>
        <th class="rsa-num" title="参与排名的股票总数">样本数</th>
        <th class="rsa-col-ops">操作</th>
      </tr>`;
    }
  }

  function renderResonanceBar() {
    const bar = document.getElementById('rsaResonanceBar');
    const chips = document.getElementById('rsaResonanceChips');
    if (!bar || !chips) return;
    if (currentMarket() !== 'CN' || (!state.conceptSummary.length && !state.sectorSummary.length)) {
      bar.hidden = true;
      chips.innerHTML = '';
      return;
    }
    bar.hidden = false;
    if (state.resonanceTab === 'industry') {
      if (!state.sectorSummary.length) {
        chips.innerHTML = '<span class="rsa-res-empty">暂无行业共振数据</span>';
        return;
      }
      chips.innerHTML = state.sectorSummary
        .map((s) => {
          const active = state.industry === s.name;
          const pct = Math.round((Number(s.ratio) || 0) * 100);
          return `<button type="button" class="rsa-res-chip${active ? ' is-active' : ''}" data-res-kind="industry" data-res-val="${esc(s.name)}">${esc(s.name)} <b>${esc(s.count)}</b><span class="rsa-res-pct">(${pct}%)</span></button>`;
        })
        .join('');
    } else {
      if (!state.conceptSummary.length) {
        chips.innerHTML = '<span class="rsa-res-empty">暂无概念共振数据</span>';
        return;
      }
      chips.innerHTML = state.conceptSummary
        .map((c) => {
          const active = state.conceptCode === c.board_code;
          const pct = Math.round((Number(c.hit_ratio) || 0) * 100);
          return `<button type="button" class="rsa-res-chip${active ? ' is-active' : ''}" data-res-kind="concept" data-res-val="${esc(c.board_code)}" data-res-name="${esc(c.board_name)}">${esc(c.board_name)} <b>${esc(c.hit_count)}/${esc(c.total_count)}</b><span class="rsa-res-pct">(${pct}%)</span></button>`;
        })
        .join('');
    }
  }

  function renderRows(rows) {
    renderTableHead();
    const body = document.getElementById('rsaResultsBody');
    if (!body) return;
    const colspan = currentColSpan();
    if (!rows || !rows.length) {
      body.innerHTML = `<tr><td colspan="${colspan}" class="empty-state">当前条件下无数据</td></tr>`;
      return;
    }
    const mkt = currentMarket();
    const pro = isProView();
    body.innerHTML = rows
      .map((r) => {
        const code = String(r.code || '').trim();
        const name = r.name || '';
        const checked = state.selected.has(code) ? ' checked' : '';
        const rating = r.rs_rating == null ? '--' : String(r.rs_rating);
        const tone = rsToneClass(r.rs_rating);
        const detailHref =
          mkt === 'HK'
            ? `stock.html?code=${encodeURIComponent(code)}&market=HK`
            : `stock.html?code=${encodeURIComponent(code)}`;
        const traceHref = `${TRACE_PAGE}?code=${encodeURIComponent(code)}&name=${encodeURIComponent(name)}`;
        const label = esc(name || code);
        const opsTd = `<td class="rsa-col-ops">
            <div class="rsa-ops">
              <button type="button" class="rsa-op rsa-op--primary rsa-analyze-one" data-code="${esc(code)}" data-name="${esc(name)}" title="新标签打开个股分析" aria-label="分析 ${label}">分析</button>
              <a class="rsa-op" href="${esc(traceHref)}" target="_blank" rel="noopener" title="RS 信号追溯" aria-label="追溯 ${label}">追溯</a>
              <button type="button" class="rsa-op rsa-watchlist-one" data-code="${esc(code)}" data-name="${esc(name)}" data-perm="channel.watchlist.tab.default.btn.add" title="加入自选股" aria-label="${label} 加入自选">自选</button>
            </div>
          </td>`;

        if (pro) {
          const rsDelta = fmtDeltaBadge(r.rs_delta_10, '综合RS 10日变化');
          const rps20Delta = fmtDeltaBadge(r.rps20_delta_10, 'RPS20 10日变化');
          const ind = r.industry ? `<span class="rsa-ind-tag">${esc(r.industry)}</span>` : '';
          const bCls = biasClass(r.bias_20);
          const biasStr = fmtPct(r.bias_20);
          const ddStr = fmtPct(r.drawdown_250);
          return `<tr data-code="${esc(code)}">
            <td class="rsa-col-check"><input type="checkbox" class="rsa-row-cb" data-code="${esc(code)}" data-name="${esc(name)}" aria-label="勾选 ${label}"${checked}></td>
            <td class="rsa-num rsa-rating ${tone}">${esc(rating)}${rsDelta}</td>
            <td class="rsa-rps-cell">
              <div class="rsa-rps-matrix">
                ${fmtRpsBadge(r.rps_20, 'RPS20')}${fmtRpsBadge(r.rps_50, 'RPS50')}${fmtRpsBadge(r.rps_120, 'RPS120')}${rps20Delta}
              </div>
            </td>
            <td><a class="ba-stock-code-link" href="${esc(detailHref)}" target="_blank" rel="noopener">${esc(code)}</a></td>
            <td><div class="rsa-name-cell"><span>${esc(name || '--')}</span>${ind}</div></td>
            <td class="rsa-num">${esc(fmtAmountYi(r.avg_amount_20_yi))}</td>
            <td class="rsa-num">
              <span class="rsa-bias-val ${bCls}" title="相对20日均线乖离率">${esc(biasStr)}</span>
              <span class="rsa-dd-val" title="相对近250日收盘高点回撤"> / ${esc(ddStr)}</span>
            </td>
            <td class="rsa-date">${esc((r.date || '').slice(0, 10) || '--')}</td>
            ${opsTd}
          </tr>`;
        }

        const rocTd = (v) => `<td class="rsa-num ${rocClass(v)}">${esc(fmtRoc(v))}</td>`;
        return `<tr data-code="${esc(code)}">
          <td class="rsa-col-check"><input type="checkbox" class="rsa-row-cb" data-code="${esc(code)}" data-name="${esc(name)}" aria-label="勾选 ${label}"${checked}></td>
          <td class="rsa-num rsa-rating ${tone}">${esc(rating)}</td>
          <td>${esc(r.strength_label || '--')}</td>
          <td><a class="ba-stock-code-link" href="${esc(detailHref)}" target="_blank" rel="noopener">${esc(code)}</a></td>
          <td>${esc(name || '--')}</td>
          <td class="rsa-date">${esc((r.date || '').slice(0, 10) || '--')}</td>
          ${rocTd(r.roc_63)}
          ${rocTd(r.roc_126)}
          ${rocTd(r.roc_189)}
          ${rocTd(r.roc_252)}
          <td class="rsa-num">${esc(fmtRaw(r.rs_raw))}</td>
          <td class="rsa-num">${r.universe_size != null ? esc(r.universe_size) : '--'}</td>
          ${opsTd}
        </tr>`;
      })
      .join('');
  }

  function renderPager() {
    const pager = document.getElementById('rsaPager');
    const info = document.getElementById('rsaPageInfo');
    const prev = document.getElementById('rsaPrevBtn');
    const next = document.getElementById('rsaNextBtn');
    if (!pager) return;
    const pages = Math.max(1, Math.ceil(state.total / state.pageSize) || 1);
    pager.hidden = !state.loaded;
    if (info) info.textContent = `第 ${state.page} / ${pages} 页（共 ${state.total} 只）`;
    if (prev) prev.disabled = state.page <= 1;
    if (next) next.disabled = state.page >= pages;
  }

  function setQueryBusy(on) {
    const btn = document.getElementById('rsaQueryBtn');
    if (!btn) return;
    if (on) btn.setAttribute('aria-busy', 'true');
    else btn.removeAttribute('aria-busy');
  }

  async function load(opts) {
    if (state.loading) return;
    const options = opts || {};
    if (options.resetPage) state.page = 1;
    state.market = currentMarket();
    syncBoardWrap();
    const body = document.getElementById('rsaResultsBody');
    const colspan = currentColSpan();
    if (body) {
      body.innerHTML = `<tr><td colspan="${colspan}" class="empty-state">加载中…</td></tr>`;
    }
    const qs = buildQueryFixed().toString();
    const url = `${apiUrl('/api/analysis/rs-ratings')}?${qs}`;
    state.loading = true;
    setQueryBusy(true);
    try {
      const resp = await authFetch(url);
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok || data.success === false) {
        const msg = data.message || data.detail || `加载失败 ${resp.status}`;
        if (body) {
          body.innerHTML = `<tr><td colspan="${colspan}" class="empty-state">${esc(msg)}</td></tr>`;
        }
        toast(msg, 'error');
        state.loaded = false;
        renderPager();
        updateBatchBtn();
        return;
      }
      state.rows = Array.isArray(data.data) ? data.data : [];
      state.total = Number(data.total) || 0;
      state.page = Number(data.page) || state.page;
      state.pageSize = Number(data.page_size) || state.pageSize;
      state.asof = data.asof || null;
      state.sectorSummary = Array.isArray(data.sector_summary) ? data.sector_summary : [];
      state.conceptSummary = Array.isArray(data.concept_summary) ? data.concept_summary : [];
      state.loaded = true;
      renderResonanceBar();
      syncActiveScopeTag();
      renderRows(state.rows);
      renderPager();
      updateBatchBtn();
      const allCb = document.getElementById('rsaSelectAllCb');
      if (allCb) allCb.checked = false;
    } catch (e) {
      const msg = (e && e.message) || '网络错误';
      if (body) {
        body.innerHTML = `<tr><td colspan="${colspan}" class="empty-state">${esc(msg)}</td></tr>`;
      }
      toast(msg, 'error');
    } finally {
      state.loading = false;
      setQueryBusy(false);
    }
  }

  function setRowSelected(code, name, on) {
    const c = String(code || '').trim();
    if (!c) return;
    if (on) {
      state.selected.set(c, { code: c, name: name || '', market: currentMarket() });
    } else {
      state.selected.delete(c);
    }
    updateBatchBtn();
  }

  function selectPage(on) {
    state.rows.forEach((r) => {
      const code = String(r.code || '').trim();
      if (!code) return;
      setRowSelected(code, r.name || '', on);
    });
    document.querySelectorAll('#rsaResultsBody .rsa-row-cb').forEach((cb) => {
      cb.checked = !!on;
    });
    const allCb = document.getElementById('rsaSelectAllCb');
    if (allCb) allCb.checked = !!on;
  }

  function clearSelection() {
    state.selected.clear();
    document.querySelectorAll('#rsaResultsBody .rsa-row-cb').forEach((cb) => {
      cb.checked = false;
    });
    const allCb = document.getElementById('rsaSelectAllCb');
    if (allCb) allCb.checked = false;
    updateBatchBtn();
  }

  function openBatchAnalyze() {
    const list = Array.from(state.selected.values()).map((s) => ({
      code: s.code,
      name: s.name || '',
      market: s.market || currentMarket(),
    }));
    if (!list.length) {
      toast('请先勾选至少一只股票', 'warning');
      return;
    }
    if (global.StockTradeLink && typeof StockTradeLink.openBatchAnalysis === 'function') {
      StockTradeLink.openBatchAnalysis(list, { toastPrefix: '已打开个股分析' });
      return;
    }
    toast('批量分析模块未加载', 'error');
  }

  function openOneAnalyze(code, name) {
    const list = [{ code, name: name || '', market: currentMarket() }];
    if (global.StockTradeLink && typeof StockTradeLink.openBatchAnalysis === 'function') {
      StockTradeLink.openBatchAnalysis(list, { toastPrefix: '已打开个股分析', confirmLarge: false });
      return;
    }
    toast('分析模块未加载', 'error');
  }

  function currentUserId() {
    try {
      if (global.CommonUtils && CommonUtils.auth && typeof CommonUtils.auth.getUserInfo === 'function') {
        const u = CommonUtils.auth.getUserInfo();
        return u && u.id != null ? u.id : null;
      }
    } catch (e) { /* ignore */ }
    return null;
  }

  function ensureLogin() {
    if (global.CommonUtils && typeof CommonUtils.checkLoginAndHandleExpiry === 'function') {
      return !!CommonUtils.checkLoginAndHandleExpiry();
    }
    const uid = currentUserId();
    if (!uid) {
      toast('请先登录后再操作自选股', 'warning');
      return false;
    }
    return true;
  }

  /**
   * @returns {'ok'|'exists'|'fail'}
   */
  async function postAddWatchlist(code, name) {
    const uid = currentUserId();
    const res = await authFetch(apiUrl('/api/watchlist'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        user_id: uid,
        stock_code: code,
        stock_name: name || code,
        group_name: 'default',
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (res.ok && data.success) {
      // 加入自选仅写库，不再调用第三方接口拉取历史行情/指标
      return 'ok';
    }
    const msg = String(data.message || '');
    if (res.status === 400 && (msg.includes('已在自选') || msg.includes('已存在'))) {
      return 'exists';
    }
    throw new Error(msg || `添加失败 ${res.status}`);
  }

  async function addOneWatchlist(code, name, btnEl) {
    const c = String(code || '').trim();
    if (!c) {
      toast('股票代码无效', 'warning');
      return;
    }
    if (!ensureLogin()) return;
    if (btnEl) {
      btnEl.disabled = true;
      btnEl.textContent = '…';
    }
    try {
      const st = await postAddWatchlist(c, name || c);
      if (st === 'ok') {
        toast(`已添加 ${name || c} 到自选股`, 'success');
        if (btnEl) {
          btnEl.textContent = '已自选';
          btnEl.classList.add('is-added');
          btnEl.disabled = true;
        }
      } else if (st === 'exists') {
        toast(`${name || c} 已在自选股中`, 'info');
        if (btnEl) {
          btnEl.textContent = '已自选';
          btnEl.classList.add('is-added');
          btnEl.disabled = true;
        }
      }
    } catch (e) {
      toast((e && e.message) || '加入自选失败', 'error');
      if (btnEl) {
        btnEl.textContent = '自选';
        btnEl.disabled = false;
      }
    }
  }

  async function batchAddWatchlist() {
    if (!ensureLogin()) return;
    const list = Array.from(state.selected.values());
    if (!list.length) {
      toast('请先勾选至少一只股票', 'warning');
      return;
    }
    if (list.length >= 40) {
      const ok = global.confirm(
        `将把 ${list.length} 只股票加入自选股，数量较多，是否继续？`
      );
      if (!ok) return;
    }
    if (state.watchlistBusy) return;
    state.watchlistBusy = true;
    updateBatchBtn();
    const wlBtn = document.getElementById('rsaBatchWatchlistBtn');
    if (wlBtn) wlBtn.textContent = '加入中…';

    let okN = 0;
    let existN = 0;
    let failN = 0;
    try {
      for (const s of list) {
        try {
          const st = await postAddWatchlist(s.code, s.name || s.code);
          if (st === 'ok') okN += 1;
          else if (st === 'exists') existN += 1;
          else failN += 1;
        } catch (e) {
          failN += 1;
        }
      }
      const parts = [`成功 ${okN}`];
      if (existN) parts.push(`已存在 ${existN}`);
      if (failN) parts.push(`失败 ${failN}`);
      toast(`加入自选完成：${parts.join('，')}`, failN && !okN ? 'error' : 'success');
      // 刷新本页行按钮状态
      document.querySelectorAll('#rsaResultsBody .rsa-watchlist-one').forEach((btn) => {
        const code = btn.getAttribute('data-code');
        if (code && state.selected.has(code)) {
          btn.textContent = '已自选';
          btn.classList.add('is-added');
          btn.disabled = true;
        }
      });
    } finally {
      state.watchlistBusy = false;
      if (wlBtn) wlBtn.textContent = '加入自选';
      updateBatchBtn();
    }
  }

  function bindEvents() {
    if (state.binding) return;
    state.binding = true;

    document.querySelectorAll('input[name="rsaMarket"]').forEach((radio) => {
      radio.addEventListener('change', () => {
        clearSelection();
        state.industry = '';
        state.conceptCode = '';
        state.conceptName = '';
        syncBoardWrap();
        syncActiveScopeTag();
        void load({ resetPage: true });
      });
    });

    document.getElementById('rsaCnToolsWrap')?.addEventListener('click', (e) => {
      const pill = e.target.closest('.rsa-preset-pill');
      if (pill) {
        state.preset = pill.getAttribute('data-preset') || '';
        document.querySelectorAll('.rsa-preset-pill').forEach((p) => {
          p.classList.toggle('is-active', p === pill);
        });
        void load({ resetPage: true });
        return;
      }
      const vbtn = e.target.closest('.rsa-view-btn');
      if (vbtn) {
        const mode = vbtn.getAttribute('data-view') === 'classic' ? 'classic' : 'pro';
        if (state.viewMode !== mode) {
          state.viewMode = mode;
          document.querySelectorAll('.rsa-view-btn').forEach((b) => {
            b.classList.toggle('is-active', b === vbtn);
          });
          renderRows(state.rows);
        }
      }
    });

    document.getElementById('rsaMinAmount')?.addEventListener('change', () => {
      void load({ resetPage: true });
    });
    document.getElementById('rsaMaxBiasCb')?.addEventListener('change', () => {
      void load({ resetPage: true });
    });
    document.getElementById('rsaShortHistCb')?.addEventListener('change', () => {
      void load({ resetPage: true });
    });

    document.getElementById('rsaResonanceBar')?.addEventListener('click', (e) => {
      const tab = e.target.closest('.rsa-res-tab');
      if (tab) {
        state.resonanceTab = tab.getAttribute('data-res-tab') === 'industry' ? 'industry' : 'concept';
        document.querySelectorAll('.rsa-res-tab').forEach((t) => {
          t.classList.toggle('is-active', t === tab);
        });
        renderResonanceBar();
        return;
      }
      const chip = e.target.closest('.rsa-res-chip');
      if (chip) {
        const kind = chip.getAttribute('data-res-kind');
        const val = chip.getAttribute('data-res-val') || '';
        if (kind === 'industry') {
          state.conceptCode = '';
          state.conceptName = '';
          state.industry = state.industry === val ? '' : val;
        } else {
          state.industry = '';
          if (state.conceptCode === val) {
            state.conceptCode = '';
            state.conceptName = '';
          } else {
            state.conceptCode = val;
            state.conceptName = chip.getAttribute('data-res-name') || val;
          }
        }
        syncActiveScopeTag();
        void load({ resetPage: true });
      }
    });

    document.getElementById('rsaActiveScopeTag')?.addEventListener('click', (e) => {
      if (!e.target.closest('.rsa-scope-clear')) return;
      state.industry = '';
      state.conceptCode = '';
      state.conceptName = '';
      syncActiveScopeTag();
      void load({ resetPage: true });
    });

    document.getElementById('rsaTableHead')?.addEventListener('click', (e) => {
      if (currentMarket() !== 'CN') return;
      const target = e.target.closest('[data-sort]');
      if (!target) return;
      const key = target.getAttribute('data-sort');
      if (!key) return;
      if (state.sortBy === key) {
        state.sortDir = state.sortDir === 'desc' ? 'asc' : 'desc';
      } else {
        state.sortBy = key;
        state.sortDir = 'desc';
      }
      void load({ resetPage: true });
    });

    document.getElementById('rsaTableHead')?.addEventListener('change', (e) => {
      if (e.target && e.target.id === 'rsaSelectAllCb') {
        selectPage(!!e.target.checked);
      }
    });

    document.getElementById('rsaQueryBtn')?.addEventListener('click', () => {
      void load({ resetPage: true });
    });
    document.getElementById('rsaKeyword')?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        void load({ resetPage: true });
      }
    });
    document.getElementById('rsaSelectPageBtn')?.addEventListener('click', () => selectPage(true));
    document.getElementById('rsaClearSelectBtn')?.addEventListener('click', () => clearSelection());
    document.getElementById('rsaBatchAnalyzeBtn')?.addEventListener('click', () => openBatchAnalyze());
    document.getElementById('rsaBatchWatchlistBtn')?.addEventListener('click', () => {
      void batchAddWatchlist();
    });
    document.getElementById('rsaSelectAllCb')?.addEventListener('change', (e) => {
      selectPage(!!e.target.checked);
    });
    document.getElementById('rsaPrevBtn')?.addEventListener('click', () => {
      if (state.page > 1) {
        state.page -= 1;
        void load();
      }
    });
    document.getElementById('rsaNextBtn')?.addEventListener('click', () => {
      const pages = Math.max(1, Math.ceil(state.total / state.pageSize) || 1);
      if (state.page < pages) {
        state.page += 1;
        void load();
      }
    });
    document.getElementById('rsaPageSize')?.addEventListener('change', (e) => {
      const n = parseInt(e.target.value, 10);
      if (!Number.isNaN(n) && n > 0) {
        state.pageSize = n;
        void load({ resetPage: true });
      }
    });

    document.getElementById('rsaResultsBody')?.addEventListener('change', (e) => {
      const cb = e.target.closest('.rsa-row-cb');
      if (!cb) return;
      setRowSelected(cb.getAttribute('data-code'), cb.getAttribute('data-name'), cb.checked);
    });
    document.getElementById('rsaResultsBody')?.addEventListener('click', (e) => {
      const btn = e.target.closest('.rsa-analyze-one');
      if (btn) {
        e.preventDefault();
        openOneAnalyze(btn.getAttribute('data-code'), btn.getAttribute('data-name'));
        return;
      }
      const wl = e.target.closest('.rsa-watchlist-one');
      if (wl) {
        e.preventDefault();
        void addOneWatchlist(wl.getAttribute('data-code'), wl.getAttribute('data-name'), wl);
      }
    });
  }

  function init() {
    bindEvents();
    syncBoardWrap();
    if (!state.loaded) {
      void load({ resetPage: true });
    }
  }

  function reload() {
    bindEvents();
    syncBoardWrap();
    void load({ resetPage: false });
  }

  global.RsRatingAnalysis = { init, reload, load };
})(typeof window !== 'undefined' ? window : globalThis);
