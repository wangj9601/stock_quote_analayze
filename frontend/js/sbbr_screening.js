/**
 * 做小做底（SBBR）选股页交互：选股 / 观察 / 正式交易 / 储备箱
 */
(function () {
  function apiBase() {
    if (typeof window.API_BASE_URL === 'string' && window.API_BASE_URL) {
      return window.API_BASE_URL.replace(/\/+$/, '');
    }
    if (typeof Config !== 'undefined' && Config && typeof Config.getApiBaseUrl === 'function') {
      return String(Config.getApiBaseUrl() || '').replace(/\/+$/, '');
    }
    return '';
  }

  function apiUrl(path) {
    const p = path.startsWith('/') ? path : `/${path}`;
    return `${apiBase()}${p}`;
  }

  function authHeaders() {
    const token = localStorage.getItem('token') || localStorage.getItem('access_token') || '';
    const h = { 'Content-Type': 'application/json' };
    if (token) h.Authorization = `Bearer ${token}`;
    return h;
  }

  async function api(url, options) {
    const full = url.startsWith('http') ? url : apiUrl(url);
    const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
    const res = await fetchFn(full, {
      ...options,
      headers: { ...authHeaders(), ...(options && options.headers) },
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const msg = data.detail || data.message || res.statusText;
      throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
    }
    return data;
  }

  function showErr(msg) {
    const el = document.getElementById('sbbrError');
    if (!el) return;
    el.style.display = msg ? 'block' : 'none';
    el.textContent = msg || '';
  }

  function switchSub(name) {
    document.querySelectorAll('#sbbr-content [data-sbbr-sub]').forEach((b) => {
      b.classList.toggle('active', b.getAttribute('data-sbbr-sub') === name);
    });
    ['signals', 'observe', 'formal', 'reserve'].forEach((k) => {
      const panel = document.getElementById(`sbbr-sub-${k}`);
      if (panel) panel.style.display = k === name ? 'block' : 'none';
    });
  }

  function fmt(v, n) {
    if (v == null || v === '') return '-';
    const x = Number(v);
    return Number.isFinite(x) ? x.toFixed(n == null ? 2 : n) : String(v);
  }

  function canPerm(code) {
    return !(window.Permission && typeof window.Permission.has === 'function') || window.Permission.has(code);
  }

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function toast(msg, type) {
    if (window.CommonUtils && typeof CommonUtils.showToast === 'function') {
      CommonUtils.showToast(msg, type || 'info');
      return;
    }
    showErr(msg);
  }

  function ensureLoggedIn() {
    if (window.CommonUtils && typeof CommonUtils.checkLoginAndHandleExpiry === 'function') {
      return CommonUtils.checkLoginAndHandleExpiry();
    }
    toast('请先登录后再操作', 'warning');
    return false;
  }

  function stockLabel(code, name) {
    const nm = String(name || '').trim();
    const c = String(code || '').trim();
    return nm || c || '该股票';
  }

  const SBBR_RESULT_COLSPAN = 16;
  /** code -> observe id */
  const observeIdByCode = new Map();

  function normCode(code) {
    const s = String(code || '').trim();
    if (/^\d{1,6}$/.test(s)) return s.padStart(6, '0');
    return s;
  }

  async function loadObserveMap() {
    observeIdByCode.clear();
    try {
      const data = await api('/api/sbbr/trade-observe/list');
      (data.items || []).forEach((it) => {
        const c = normCode(it.code);
        if (c && it.id != null) observeIdByCode.set(c, it.id);
      });
    } catch (_) {
      // 未登录时忽略，按钮仍显示「观察」
    }
  }

  function setObserveButtonState(btn, { observed, observeId, code }) {
    if (!btn) return;
    const c = normCode(code || btn.getAttribute('data-code'));
    if (observed) {
      btn.textContent = '取消观察';
      btn.classList.remove('sbbr-add-observe', 'gms-op-btn--primary');
      btn.classList.add('sbbr-cancel-observe');
      btn.title = '移出交易观察';
      if (observeId != null) btn.setAttribute('data-id', String(observeId));
      else if (observeIdByCode.has(c)) btn.setAttribute('data-id', String(observeIdByCode.get(c)));
    } else {
      btn.textContent = '观察';
      btn.classList.remove('sbbr-cancel-observe');
      btn.classList.add('sbbr-add-observe', 'gms-op-btn--primary');
      btn.title = '加入交易观察';
      btn.removeAttribute('data-id');
    }
    btn.disabled = false;
  }

  function syncSignalObserveButtons() {
    document.querySelectorAll('#sbbrResultsBody .sbbr-cancel-observe, #sbbrResultsBody .sbbr-add-observe').forEach((btn) => {
      const c = normCode(btn.getAttribute('data-code'));
      const oid = observeIdByCode.get(c);
      setObserveButtonState(btn, { observed: oid != null, observeId: oid, code: c });
    });
  }

  function renderObserveButtonHtml(r) {
    const snap = encodeURIComponent(JSON.stringify(r));
    const nm = esc(r.name || '');
    const codeAttr = esc(r.code || '');
    const dateAttr = esc(r.date || '');
    const oid = observeIdByCode.get(normCode(r.code));
    if (oid != null) {
      return `<button type="button" class="gms-op-btn sbbr-cancel-observe" data-perm="channel.screening.tab.sbbr.btn.add_observe" data-code="${codeAttr}" data-name="${nm}" data-date="${dateAttr}" data-id="${oid}" data-snap="${snap}" title="移出交易观察">取消观察</button>`;
    }
    return `<button type="button" class="gms-op-btn gms-op-btn--primary sbbr-add-observe" data-perm="channel.screening.tab.sbbr.btn.add_observe" data-code="${codeAttr}" data-name="${nm}" data-date="${dateAttr}" data-snap="${snap}" title="加入交易观察">观察</button>`;
  }

  function setAllResultChecks(checked) {
    const body = document.getElementById('sbbrResultsBody');
    if (!body) return;
    body.querySelectorAll('.sbbr-row-cb').forEach((el) => {
      el.checked = !!checked;
    });
    const headerCb = document.getElementById('sbbrSelectAllCb');
    if (headerCb) {
      headerCb.checked = !!checked;
      headerCb.indeterminate = false;
    }
  }

  function syncHeaderSelectAll() {
    const body = document.getElementById('sbbrResultsBody');
    const headerCb = document.getElementById('sbbrSelectAllCb');
    if (!body || !headerCb) return;
    const boxes = body.querySelectorAll('.sbbr-row-cb');
    if (!boxes.length) {
      headerCb.checked = false;
      headerCb.indeterminate = false;
      return;
    }
    let checked = 0;
    boxes.forEach((el) => {
      if (el.checked) checked += 1;
    });
    headerCb.checked = checked === boxes.length;
    headerCb.indeterminate = checked > 0 && checked < boxes.length;
  }

  function collectCheckedResultStocks() {
    const body = document.getElementById('sbbrResultsBody');
    if (!body) return [];
    const stocks = [];
    const seen = new Set();
    body.querySelectorAll('.sbbr-row-cb:checked').forEach((el) => {
      const code = String(el.getAttribute('data-code') || el.value || '').trim();
      if (!code || seen.has(code)) return;
      seen.add(code);
      stocks.push({
        code,
        name: String(el.getAttribute('data-name') || '').trim(),
      });
    });
    return stocks;
  }

  function openBatchStockAnalysis() {
    const stocks = collectCheckedResultStocks();
    if (!stocks.length) {
      toast('请先勾选至少一只股票', 'warning');
      return;
    }
    if (window.StockTradeLink && typeof window.StockTradeLink.openBatchAnalysis === 'function') {
      window.StockTradeLink.openBatchAnalysis(stocks, { toastPrefix: '已打开个股分析' });
      return;
    }
    toast('个股分析组件未加载，请刷新页面后重试', 'error');
  }

  /** 代码列 → 个股详情「交易分析」Tab */
  function stockAnalysisHref(code, name) {
    if (window.StockTradeLink && typeof window.StockTradeLink.buildHref === 'function') {
      return window.StockTradeLink.buildHref(code, name, { tab: 'analysis' });
    }
    const q = new URLSearchParams({ tab: 'analysis' });
    const c = String(code || '').trim();
    const n = String(name || '').trim();
    if (c) q.set('code', c);
    if (n) q.set('name', n);
    return `stock.html?${q.toString()}`;
  }

  let lastSignalRows = [];

  function renderSignalRows(rows, emptyText) {
    const body = document.getElementById('sbbrResultsBody');
    if (!body) return;
    lastSignalRows = rows || [];
    document.getElementById('sbbrResultsCount').textContent = `共 ${lastSignalRows.length} 只`;
    if (!lastSignalRows.length) {
      body.innerHTML = `<tr><td colspan="${SBBR_RESULT_COLSPAN}" class="empty-state">${esc(emptyText || '无符合条件的结果')}</td></tr>`;
      setAllResultChecks(false);
      return;
    }
    body.innerHTML = lastSignalRows
      .map((r, index) => {
        const ops = [];
        ops.push(
          `<button type="button" class="gms-op-btn sbbr-score-detail-toggle" data-row="${index}" title="展开/收起策略明细">明细</button>`
        );
        if (canPerm('channel.screening.tab.sbbr.btn.add_observe')) {
          ops.push(renderObserveButtonHtml(r));
        }
        if (canPerm('channel.screening.tab.sbbr.btn.add_reserve')) {
          ops.push(
            `<button type="button" class="gms-op-btn sbbr-add-reserve" data-perm="channel.screening.tab.sbbr.btn.add_reserve" data-code="${esc(r.code)}" data-name="${esc(r.name || '')}" title="加入储备箱">储备</button>`
          );
        }
        const histHref = `stock_sbbr_trace.html?code=${encodeURIComponent(r.code || '')}&name=${encodeURIComponent(r.name || '')}`;
        ops.push(
          `<a href="${histHref}" class="gms-op-btn" target="_blank" rel="noopener noreferrer" title="该股历史信号按日回溯">历史</a>`
        );
        let detailHtml = '<div class="gms-score-detail-inner">明细组件未加载</div>';
        if (window.SbbrScoreDetail && typeof window.SbbrScoreDetail.buildHtml === 'function') {
          detailHtml = window.SbbrScoreDetail.buildHtml(r);
        }
        const roleHtml = roleTagsHtml(r);
        const sizeTag =
          r.size_ok === false
            ? '<span class="gms-role-tag" title="未通过做小（市值/流通股）过滤">未过做小</span>'
            : '';
        const analysisHref = stockAnalysisHref(r.code, r.name);
        const codeCell = r.code
          ? `<a class="stock-code gms-stock-code-link" href="${esc(analysisHref)}" target="_blank" rel="noopener noreferrer" title="打开个股分析">${esc(r.code)}</a>`
          : '';
        const industryName = r.industry_board_name || r.sector_name || '-';
        const nm = r.name || '';
        return `<tr data-sbbr-row="${index}">
            <td class="sbbr-col-check">
              <input type="checkbox" class="sbbr-row-cb" data-code="${esc(r.code || '')}" data-name="${esc(nm)}" value="${esc(r.code || '')}" title="勾选后可批量个股分析">
            </td>
            <td class="gms-col-code">${codeCell}</td>
            <td>${esc(nm)}${roleHtml ? ` ${roleHtml}` : ''}${sizeTag ? ` ${sizeTag}` : ''}</td>
            <td class="gms-col-industry" title="同花顺行业板块">${esc(industryName)}</td>
            <td>${fmt(r.total_mv)}</td>
            <td>${fmt(r.circ_shares_yi)}</td>
            <td>${r.bottom_mode || '-'}</td>
            <td>${r.entry_signal ? '是' : '否'}</td>
            <td>${fmt(r.close)}</td>
            <td>${fmt(r.box_support)}</td>
            <td>${fmt(r.box_resistance)}</td>
            <td>${fmt(r.nearest_support)}</td>
            <td>${fmt(r.nearest_resistance)}</td>
            <td>${fmt(r.defense_low)}</td>
            <td>${fmt(r.volume_ratio)}</td>
            <td class="gms-col-actions"><div class="action-links">${ops.join('')}</div></td>
          </tr>
          <tr class="gms-score-detail-row sbbr-score-detail-row" data-detail-for="${index}" style="display:none;">
            <td colspan="${SBBR_RESULT_COLSPAN}" class="gms-score-detail-cell">${detailHtml}</td>
          </tr>`;
      })
      .join('');
    const headerCb = document.getElementById('sbbrSelectAllCb');
    if (headerCb) {
      headerCb.checked = false;
      headerCb.indeterminate = false;
    }
  }

  function getScreeningApp() {
    if (typeof ScreeningPage !== 'undefined') return ScreeningPage;
    if (typeof window !== 'undefined') return window.ScreeningPage || null;
    return null;
  }

  function syncScopeUI() {
    const scope = document.getElementById('sbbrScope')?.value || 'market';
    const indWrap = document.getElementById('sbbrIndustryBoardWrap');
    const conWrap = document.getElementById('sbbrConceptBoardWrap');
    const stockGroup = document.getElementById('sbbrStockCodeGroup');
    const singleHint = document.getElementById('sbbrSingleSkipFilterHint');
    if (indWrap) indWrap.style.display = scope === 'industry_board' ? 'flex' : 'none';
    if (conWrap) conWrap.style.display = scope === 'concept_board' ? 'flex' : 'none';
    if (stockGroup) stockGroup.style.display = scope === 'single' ? 'flex' : 'none';
    if (singleHint) singleHint.style.display = scope === 'single' ? 'flex' : 'none';
    const app = getScreeningApp();
    if (app && typeof app.refreshBoardRolesPanelForOwner === 'function') {
      if (scope === 'industry_board' && typeof app.loadGmsIndustryBoardOptions === 'function') {
        void app.loadGmsIndustryBoardOptions().then(() => app.refreshBoardRolesPanelForOwner('sbbr'));
      } else if (scope === 'concept_board' && typeof app.loadGmsConceptBoardOptions === 'function') {
        void app.loadGmsConceptBoardOptions().then(() => app.refreshBoardRolesPanelForOwner('sbbr'));
      } else {
        app.refreshBoardRolesPanelForOwner('sbbr');
      }
    }
  }

  function preferredBoardCodeSource(kind, codes) {
    const app = getScreeningApp();
    if (app && typeof app._gmsPreferredBoardCodeSource === 'function') {
      return app._gmsPreferredBoardCodeSource(kind, codes);
    }
    return 'tonghuashun';
  }

  function roleTagsHtml(r) {
    const tags = Array.isArray(r?.role_tags) ? r.role_tags : [];
    if (!tags.length) return '';
    return tags
      .map((t) => {
        const label = t.label || t.id || '';
        const mid = String(t.id || '') === 'board_mid' || label === '中军';
        const cls = mid ? 'gms-role-tag gms-role-tag--mid' : 'gms-role-tag';
        const title = String(t.reason || '').replace(/"/g, '&quot;');
        return `<span class="${cls}" title="${title}">${label}</span>`;
      })
      .join('');
  }

  function selectedIndustryCodes() {
    const app = getScreeningApp();
    if (app && typeof app.getSbbrSelectedIndustryBoardCodes === 'function') {
      return app.getSbbrSelectedIndustryBoardCodes();
    }
    return Array.isArray(app?.sbbrSelectedIndustryBoardCodes)
      ? app.sbbrSelectedIndustryBoardCodes.filter(Boolean)
      : [];
  }

  function selectedConceptCodes() {
    const app = getScreeningApp();
    if (app && typeof app.getSbbrSelectedConceptBoardCodes === 'function') {
      return app.getSbbrSelectedConceptBoardCodes();
    }
    return Array.isArray(app?.sbbrSelectedConceptBoardCodes)
      ? app.sbbrSelectedConceptBoardCodes.filter(Boolean)
      : [];
  }

  const SBBR_CN_BOARD_SEG_LABELS = {
    MAIN: '主板',
    CYB: '创业板',
    SZ_SME: '中小板',
    KCB: '科创板',
    BJ: '北证',
  };

  function selectedBoardSegments() {
    const segs = [];
    document.querySelectorAll('input[name="sbbrCnBoardSegment"]:checked').forEach((el) => {
      const v = String(el.value || '').trim().toUpperCase();
      if (v && v !== 'ALL' && !segs.includes(v)) segs.push(v);
    });
    return segs;
  }

  async function refreshSignals() {
    const loading = document.getElementById('sbbrLoading');
    const body = document.getElementById('sbbrResultsBody');
    showErr('');
    if (loading) loading.style.display = 'flex';
    const loadingSpan = loading ? loading.querySelector('span') : null;
    const prevLoadingText = loadingSpan ? loadingSpan.textContent : '';
    try {
      await loadObserveMap();
      const scope = document.getElementById('sbbrScope').value || 'market';
      const date = document.getElementById('sbbrDate').value || '';
      const entryOnly = document.getElementById('sbbrEntryOnly').checked;
      const stockCode = (document.getElementById('sbbrStockCode')?.value || '').trim();
      const industryCodes = selectedIndustryCodes();
      const conceptCodes = selectedConceptCodes();
      const boardSegs = selectedBoardSegments();

      if (scope === 'industry_board' && !industryCodes.length) {
        throw new Error('请先选择行业板块（与 GMS/RPE 相同的选择面板）');
      }
      if (scope === 'concept_board' && !conceptCodes.length) {
        throw new Error('请先选择概念板块（与 GMS/RPE 相同的选择面板）');
      }
      if (scope === 'single' && !stockCode) {
        throw new Error('个股范围需要填写股票代码或名称');
      }

      // 全市场/自选/板块只读每日采集。个股没有已采集记录时，由接口按基准日单独计算一次。
      const isSingle = scope === 'single';
      const q = new URLSearchParams({
        scope,
        entry_only: String(entryOnly),
        require_bottom: isSingle ? 'false' : 'true',
        require_size: isSingle ? 'false' : 'true',
        trace_only: 'true',
        max_results:
          scope === 'industry_board' || scope === 'concept_board'
            ? '2000'
            : isSingle
              ? '10'
              : '200',
      });
      if (date) q.set('date', date);
      if (stockCode) q.set('stock_code', stockCode);
      if (!isSingle) {
        boardSegs.forEach((seg) => q.append('cn_board_segment', seg));
      }
      industryCodes.forEach((c) => q.append('industry_board_code', c));
      conceptCodes.forEach((c) => q.append('concept_board_code', c));
      if (scope === 'industry_board' && industryCodes.length) {
        q.set('board_code_source', preferredBoardCodeSource('industry', industryCodes));
      } else if (scope === 'concept_board' && conceptCodes.length) {
        q.set('board_code_source', preferredBoardCodeSource('concept', conceptCodes));
      }

      if (isSingle && loadingSpan) {
        loadingSpan.textContent = '查询已采集信号，若没有则单独计算一次…';
      }

      const data = await api(`/api/screening/sbbr-strategy?${q}`);
      const rows = data.data || [];
      const asof = data.asof_date || data.search_date || '-';
      const srcLabel =
        data.source === 'trace'
          ? '每日采集'
          : data.source === 'live_once'
            ? '单独计算'
            : data.source_label ||
              (data.source === 'live' ? '实时计算' : data.source || '');
      const metaParts = [
        `回溯基准日 ${asof}`,
        `数据来源 ${srcLabel}`,
        `config ${data.config_id || ''}`,
      ];
      if (data.requested_date && data.requested_date !== asof) {
        metaParts.splice(1, 0, `请求日 ${data.requested_date}→已对齐`);
      }
      if (data.data_max_date) {
        metaParts.push(`行情最新日 ${data.data_max_date}`);
      }
      if (data.stock_code) metaParts.push(`个股 ${data.stock_code}`);
      const segMeta =
        data.cn_board_segment_label ||
        data.cn_board_segment ||
        (Array.isArray(data.cn_board_segments) && data.cn_board_segments.length
          ? data.cn_board_segments.map((s) => SBBR_CN_BOARD_SEG_LABELS[s] || s).join('、')
          : '');
      if (segMeta) metaParts.push(`板型 ${segMeta}`);
      if (data.industry_board_codes && data.industry_board_codes.length) {
        metaParts.push(`行业 ${data.industry_board_codes.join(',')}`);
      }
      if (data.concept_board_codes && data.concept_board_codes.length) {
        metaParts.push(`概念 ${data.concept_board_codes.join(',')}`);
      }
      if (data.source === 'live_once') {
        showErr('');
        if (rows.length && data.message) toast(data.message, 'info');
      } else if (data.message && rows.length) {
        showErr(data.message);
      }
      document.getElementById('sbbrSearchMeta').textContent = metaParts.join(' · ');
      const hint = document.getElementById('sbbrDataDateHint');
      if (hint) {
        if (data.source === 'live_once') {
          hint.textContent = '（该股无已采集信号，本次为单独计算，未写入每日采集）';
        } else {
          const isLatest = !data.data_max_date || asof === data.data_max_date;
          hint.textContent = isLatest
            ? '（当前为最新行情日的已采集信号）'
            : `（历史回溯：显示 ${asof} 已采集信号）`;
        }
      }
      // 若服务端对齐了交易日，回写到日期框便于用户确认
      const dateEl = document.getElementById('sbbrDate');
      if (dateEl && asof && asof !== '-' && (!date || data.date_snapped)) {
        dateEl.value = asof;
      }
      renderSignalRows(rows, rows.length ? '' : data.message);
    } catch (e) {
      showErr(e.message || String(e));
      lastSignalRows = [];
      body.innerHTML = `<tr><td colspan="${SBBR_RESULT_COLSPAN}" class="empty-state">加载失败</td></tr>`;
    } finally {
      if (loadingSpan) loadingSpan.textContent = prevLoadingText || '筛选中...';
      if (loading) loading.style.display = 'none';
    }
  }

  async function refreshQfqLevels() {
    if (!lastSignalRows.length) {
      showErr('请先刷新筛选，再按前复权重算 KDE 支撑/阻力');
      return;
    }
    const btn = document.getElementById('sbbrQfqLevelsBtn');
    const loading = document.getElementById('sbbrLoading');
    const prevText = btn ? btn.textContent : '';
    const CHUNK = 8;
    showErr('');
    if (btn) {
      btn.disabled = true;
      btn.textContent = '前复权重算中…';
    }
    if (loading) {
      loading.style.display = 'flex';
      const span = loading.querySelector('span');
      if (span) span.textContent = '前复权支撑/阻力重算中…';
    }
    const codes = [
      ...new Set(
        lastSignalRows
          .map((r) => String(r.code || '').trim().replace(/^(SH|SZ)/i, ''))
          .filter(Boolean)
      ),
    ];
    const byCode = new Map();
    let okCount = 0;
    let failCount = 0;
    try {
      for (let i = 0; i < codes.length; i += CHUNK) {
        const chunk = codes.slice(i, i + CHUNK);
        if (loading) {
          const span = loading.querySelector('span');
          if (span) {
            span.textContent = `前复权支撑/阻力 ${Math.min(i + chunk.length, codes.length)}/${codes.length}…`;
          }
        }
        if (btn) {
          btn.textContent = `前复权 ${Math.min(i + chunk.length, codes.length)}/${codes.length}`;
        }
        const data = await api('/api/analysis/levels/batch', {
          method: 'POST',
          body: JSON.stringify({
            codes: chunk,
            adjust: 'qfq',
            max_levels: 8,
            refresh_factor: false,
            factor_source: 'auto',
          }),
        });
        (data.items || []).forEach((it) => {
          const c = String(it.code || '').trim();
          if (!c) return;
          byCode.set(c, it);
          if (it.success) okCount += 1;
          else failCount += 1;
        });
      }
      lastSignalRows.forEach((row) => {
        const c = String(row.code || '').trim().replace(/^(SH|SZ)/i, '');
        const it = byCode.get(c);
        if (!it || !it.success) return;
        row.nearest_support = it.nearest_support;
        row.nearest_resistance = it.nearest_resistance;
        row.support_levels = Array.isArray(it.support_levels) ? it.support_levels : [];
        row.resistance_levels = Array.isArray(it.resistance_levels) ? it.resistance_levels : [];
        row.price_adjust = it.price_adjust || 'qfq';
        row.kde_ok = true;
      });
      renderSignalRows(lastSignalRows);
      const meta = document.getElementById('sbbrSearchMeta');
      if (meta) {
        meta.textContent = `${meta.textContent || ''} · 前复权KDE 成功${okCount}/失败${failCount}`;
      }
    } catch (e) {
      showErr(e.message || String(e));
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = prevText || '按前复权计算';
      }
      if (loading) {
        loading.style.display = 'none';
        const span = loading.querySelector('span');
        if (span) span.textContent = '筛选中...';
      }
    }
  }

  async function refreshObserve() {
    const body = document.getElementById('sbbrObserveBody');
    try {
      const data = await api('/api/sbbr/trade-observe/list');
      const rows = data.items || [];
      if (!rows.length) {
        body.innerHTML = '<tr><td colspan="4" class="empty-state">暂无观察股</td></tr>';
        return;
      }
      body.innerHTML = rows
        .map(
          (r) => `<tr>
          <td>${r.code}</td><td>${r.name || ''}</td><td>${r.signal_date || '-'}</td>
          <td>
            <button type="button" class="refresh-btn sbbr-to-formal" data-id="${r.id}" data-code="${r.code}" data-name="${r.name || ''}">转正式</button>
            <button type="button" class="gms-btn-outline sbbr-del-observe" data-id="${r.id}">移除</button>
          </td>
        </tr>`
        )
        .join('');
    } catch (e) {
      body.innerHTML = `<tr><td colspan="4" class="empty-state">${e.message}</td></tr>`;
    }
  }

  async function refreshFormal() {
    const body = document.getElementById('sbbrFormalBody');
    try {
      const data = await api('/api/sbbr/formal-trades/list');
      const rows = data.items || [];
      if (!rows.length) {
        body.innerHTML = '<tr><td colspan="10" class="empty-state">暂无正式交易</td></tr>';
        return;
      }
      body.innerHTML = rows
        .map((r) => {
          const live = r.live_eval || {};
          const breach = live.defense_breach && live.defense_breach.breached ? '破位' : '';
          const flags = (live.exit_flags && live.exit_flags.flags) || [];
          const evalTxt = [breach, flags.join(',')].filter(Boolean).join(' / ') || '-';
          const sc = live.support_confirm || {};
          let confirmTxt = '-';
          if (sc && typeof sc === 'object' && ('confirmed' in sc || sc.reason)) {
            confirmTxt = sc.confirmed ? '是' : `否(${sc.reason || '-'})`;
          }
          return `<tr>
            <td>${r.code}</td><td>${r.name || ''}</td><td>${r.status}</td><td>${r.stage || ''}</td>
            <td>${fmt(r.entry_price)}</td><td>${fmt(r.allocated_pct, 0)}</td>
            <td>${fmt(r.defense_anchor_low)}</td><td>${confirmTxt}</td><td>${evalTxt}</td>
            <td>
              ${
                r.status === 'open'
                  ? `<button type="button" class="gms-btn-outline sbbr-add-stage" data-id="${r.id}" data-alloc="${r.allocated_pct || 50}">加仓30%</button>
                     <button type="button" class="gms-btn-outline sbbr-close-trade" data-id="${r.id}">平仓</button>`
                  : ''
              }
              <button type="button" class="gms-btn-outline sbbr-del-formal" data-id="${r.id}">删除</button>
            </td>
          </tr>`;
        })
        .join('');
    } catch (e) {
      body.innerHTML = `<tr><td colspan="10" class="empty-state">${e.message}</td></tr>`;
    }
  }

  async function refreshReserve() {
    const body = document.getElementById('sbbrReserveBody');
    try {
      const data = await api('/api/sbbr/reserve-box');
      const rows = data.items || [];
      if (!rows.length) {
        body.innerHTML = '<tr><td colspan="4" class="empty-state">储备箱为空</td></tr>';
        return;
      }
      body.innerHTML = rows
        .map(
          (r) => `<tr>
          <td>${r.stock_code}</td><td>${r.stock_name || ''}</td><td>${r.status}</td>
          <td><button type="button" class="gms-btn-outline sbbr-del-reserve" data-id="${r.id}">删除</button></td>
        </tr>`
        )
        .join('');
    } catch (e) {
      body.innerHTML = `<tr><td colspan="4" class="empty-state">${e.message}</td></tr>`;
    }
  }

  function bind() {
    const root = document.getElementById('sbbr-content');
    if (!root) return;

    syncScopeUI();
    document.getElementById('sbbrScope')?.addEventListener('change', () => syncScopeUI());

    root.querySelectorAll('[data-sbbr-sub]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const sub = btn.getAttribute('data-sbbr-sub');
        switchSub(sub);
        if (sub === 'observe') refreshObserve();
        if (sub === 'formal') refreshFormal();
        if (sub === 'reserve') refreshReserve();
      });
    });

    document.getElementById('sbbrRefreshBtn')?.addEventListener('click', () => refreshSignals());
    document.getElementById('sbbrStockCode')?.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter') return;
      const scope = document.getElementById('sbbrScope')?.value || 'market';
      if (scope !== 'single') return;
      e.preventDefault();
      refreshSignals();
    });
    document.getElementById('sbbrQfqLevelsBtn')?.addEventListener('click', () => refreshQfqLevels());
    document.getElementById('sbbrSelectAllBtn')?.addEventListener('click', () => setAllResultChecks(true));
    document.getElementById('sbbrClearSelectBtn')?.addEventListener('click', () => setAllResultChecks(false));
    document.getElementById('sbbrBatchTradeBtn')?.addEventListener('click', () => openBatchStockAnalysis());
    document.getElementById('sbbrSelectAllCb')?.addEventListener('change', (e) => {
      setAllResultChecks(!!e.target.checked);
    });
    document.getElementById('sbbrResultsBody')?.addEventListener('change', (e) => {
      if (e.target && e.target.classList && e.target.classList.contains('sbbr-row-cb')) {
        syncHeaderSelectAll();
      }
    });
    document.getElementById('sbbrObserveRefreshBtn')?.addEventListener('click', () => refreshObserve());
    document.getElementById('sbbrFormalRefreshBtn')?.addEventListener('click', () => refreshFormal());
    document.getElementById('sbbrReserveRefreshBtn')?.addEventListener('click', () => refreshReserve());
    document.getElementById('sbbrReserveAddBtn')?.addEventListener('click', async () => {
      const code = document.getElementById('sbbrReserveCode').value.trim();
      const name = document.getElementById('sbbrReserveName').value.trim();
      if (!code) return alert('请输入代码');
      try {
        await api('/api/sbbr/reserve-box', {
          method: 'POST',
          body: JSON.stringify({ stock_code: code, stock_name: name || null }),
        });
        refreshReserve();
      } catch (e) {
        alert(e.message);
      }
    });

    document.getElementById('sbbrResultsBody')?.addEventListener('click', async (e) => {
      const detailBtn = e.target.closest('.sbbr-score-detail-toggle');
      if (detailBtn) {
        e.preventDefault();
        const rowIndex = detailBtn.getAttribute('data-row');
        const tbody = document.getElementById('sbbrResultsBody');
        const detailRow = tbody?.querySelector(`tr.sbbr-score-detail-row[data-detail-for="${rowIndex}"]`);
        if (detailRow) {
          const show = detailRow.style.display === 'none' || !detailRow.style.display;
          detailRow.style.display = show ? 'table-row' : 'none';
          detailBtn.classList.toggle('active', show);
        }
        return;
      }
      const cancelObs = e.target.closest('.sbbr-cancel-observe');
      if (cancelObs) {
        if (!ensureLoggedIn()) return;
        const code = cancelObs.getAttribute('data-code');
        const name = cancelObs.getAttribute('data-name');
        const oid = cancelObs.getAttribute('data-id') || observeIdByCode.get(normCode(code));
        if (!oid) {
          toast('找不到观察记录，请刷新后重试', 'warning');
          return;
        }
        try {
          cancelObs.disabled = true;
          cancelObs.textContent = '取消中...';
          await api(`/api/sbbr/trade-observe/${oid}`, { method: 'DELETE' });
          observeIdByCode.delete(normCode(code));
          setObserveButtonState(cancelObs, { observed: false, code });
          toast(`已从交易观察中移除 ${stockLabel(code, name)}`, 'info');
        } catch (err) {
          toast(err.message || '取消观察失败', 'error');
          setObserveButtonState(cancelObs, { observed: true, observeId: oid, code });
        }
        return;
      }
      const obs = e.target.closest('.sbbr-add-observe');
      if (obs) {
        if (!ensureLoggedIn()) return;
        let snap = null;
        try {
          snap = JSON.parse(decodeURIComponent(obs.getAttribute('data-snap') || '%7B%7D'));
        } catch (_) {}
        const code = obs.getAttribute('data-code');
        const name = obs.getAttribute('data-name');
        try {
          obs.disabled = true;
          obs.textContent = '加入中...';
          const res = await api('/api/sbbr/trade-observe/add', {
            method: 'POST',
            body: JSON.stringify({
              code,
              name,
              signal_date: obs.getAttribute('data-date'),
              signal_snapshot: snap,
            }),
          });
          const oid = res.id;
          if (oid != null) observeIdByCode.set(normCode(code), oid);
          setObserveButtonState(obs, { observed: true, observeId: oid, code });
          toast(`已添加 ${stockLabel(code, name)} 到交易观察`, 'success');
        } catch (err) {
          toast(err.message || '加入交易观察失败', 'error');
          setObserveButtonState(obs, { observed: observeIdByCode.has(normCode(code)), code });
        }
        return;
      }
      const resv = e.target.closest('.sbbr-add-reserve');
      if (resv) {
        try {
          await api('/api/sbbr/reserve-box', {
            method: 'POST',
            body: JSON.stringify({
              stock_code: resv.getAttribute('data-code'),
              stock_name: resv.getAttribute('data-name'),
            }),
          });
          toast('已加入储备箱', 'success');
        } catch (err) {
          toast(err.message || '加入储备箱失败', 'error');
        }
      }
    });

    document.getElementById('sbbrObserveBody')?.addEventListener('click', async (e) => {
      const toFormal = e.target.closest('.sbbr-to-formal');
      if (toFormal) {
        const price = window.prompt('请输入入场价格');
        if (!price) return;
        try {
          await api(`/api/sbbr/formal-trades/from-observe/${toFormal.getAttribute('data-id')}`, {
            method: 'POST',
            body: JSON.stringify({ entry_price: Number(price), allocated_pct: 50 }),
          });
          alert('已转入正式交易（试探 50%）');
          switchSub('formal');
          refreshFormal();
        } catch (err) {
          alert(err.message);
        }
        return;
      }
      const del = e.target.closest('.sbbr-del-observe');
      if (del) {
        const oid = del.getAttribute('data-id');
        await api(`/api/sbbr/trade-observe/${oid}`, { method: 'DELETE' });
        await loadObserveMap();
        refreshObserve();
        syncSignalObserveButtons();
      }
    });

    document.getElementById('sbbrFormalBody')?.addEventListener('click', async (e) => {
      const add = e.target.closest('.sbbr-add-stage');
      if (add) {
        const cur = Number(add.getAttribute('data-alloc') || 50);
        const next = Math.min(80, cur + 30);
        await api(`/api/sbbr/formal-trades/${add.getAttribute('data-id')}`, {
          method: 'PATCH',
          body: JSON.stringify({ allocated_pct: next, stage: 'add' }),
        });
        refreshFormal();
        return;
      }
      const closeBtn = e.target.closest('.sbbr-close-trade');
      if (closeBtn) {
        const px = window.prompt('平仓价格');
        if (!px) return;
        await api(`/api/sbbr/formal-trades/${closeBtn.getAttribute('data-id')}`, {
          method: 'PATCH',
          body: JSON.stringify({ status: 'closed', exit_price: Number(px), exit_reason: 'manual' }),
        });
        refreshFormal();
        return;
      }
      const del = e.target.closest('.sbbr-del-formal');
      if (del) {
        if (!window.confirm('确定删除？')) return;
        await api(`/api/sbbr/formal-trades/${del.getAttribute('data-id')}`, { method: 'DELETE' });
        refreshFormal();
      }
    });

    document.getElementById('sbbrReserveBody')?.addEventListener('click', async (e) => {
      const del = e.target.closest('.sbbr-del-reserve');
      if (del) {
        await api(`/api/sbbr/reserve-box/${del.getAttribute('data-id')}`, { method: 'DELETE' });
        refreshReserve();
      }
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bind);
  } else {
    bind();
  }
})();
