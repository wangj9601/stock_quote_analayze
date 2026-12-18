/**
 * SMC 聪明钱结构策略 — 前台网站选股页交互逻辑（对标 csb_screening.js）
 */
(function () {
  let lastSignalRows = [];
  let observeCodeSet = new Set();
  let observeCodesLoaded = false;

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

  function toast(msg, type) {
    if (window.CommonUtils && typeof CommonUtils.showToast === 'function') {
      CommonUtils.showToast(msg, type || 'info');
      return;
    }
    if (type === 'error') console.error(msg);
  }

  function showErr(msg) {
    const el = document.getElementById('smcError');
    if (!el) return;
    el.style.display = msg ? 'block' : 'none';
    el.textContent = msg || '';
  }

  function fmt(v, n) {
    if (v == null || v === '') return '--';
    const x = Number(v);
    return Number.isFinite(x) ? x.toFixed(n == null ? 2 : n) : String(v);
  }

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function selectedCnSegments() {
    const out = [];
    document.querySelectorAll('input[name="smcCnBoardSegment"]:checked').forEach((el) => {
      if (el.value) out.push(el.value);
    });
    return out;
  }

  function updateScopeVisibility() {
    const scope = (document.getElementById('smcScope') || {}).value || 'market';
    const singleGrp = document.getElementById('smcStockCodeGroup');
    const indWrap = document.getElementById('smcIndustryBoardWrap');
    const conWrap = document.getElementById('smcConceptBoardWrap');
    const traceWrap = document.getElementById('smcTraceOnlyWrap');
    if (singleGrp) singleGrp.style.display = scope === 'single' ? '' : 'none';
    if (indWrap) indWrap.style.display = scope === 'industry_board' ? '' : 'none';
    if (conWrap) conWrap.style.display = scope === 'concept_board' ? '' : 'none';
    if (traceWrap) traceWrap.style.display = scope === 'market' ? '' : 'none';
  }

  function observeKey(code) {
    const c = String(code || '').trim().toUpperCase();
    return c ? `CN:${c}` : '';
  }

  function isObserved(code) {
    const key = observeKey(code);
    return key ? observeCodeSet.has(key) : false;
  }

  async function loadObserveCodes(force) {
    if (observeCodesLoaded && !force) return;
    try {
      const res = await api('/api/stock/trade-observe/codes?source=smc');
      const items = Array.isArray(res) ? res : (res && (res.codes || res.data || [])) || [];
      observeCodeSet = new Set(items.map((x) => String(x || '').trim().toUpperCase()).filter(Boolean));
      observeCodesLoaded = true;
    } catch (_) {
      // 未登录或接口不可用时静默跳过，允许后续重试
      observeCodesLoaded = false;
    }
  }

  async function resolveScopeCodes(scope) {
    if (scope === 'watchlist') {
      const res = await api('/api/watchlist');
      const list = (res && (res.data || res.items || res.watchlist || [])) || [];
      return list.map((x) => String(x.code || x.stock_code || '').trim()).filter(Boolean);
    }
    if (scope === 'industry_board' || scope === 'concept_board') {
      const sp = window.ScreeningPage;
      const boards =
        scope === 'industry_board'
          ? (sp && sp.smcSelectedIndustryBoardCodes) || []
          : (sp && sp.smcSelectedConceptBoardCodes) || [];
      if (!boards.length) {
        throw new Error('请先点击「选择板块」选择至少一个板块');
      }
      const kind = scope === 'industry_board' ? 'industry' : 'concept';
      const codes = new Set();
      for (const bcode of boards) {
        const r = await api(`/api/board/constituents?board_type=${kind}&board_code=${encodeURIComponent(bcode)}`);
        const rows = (r && (r.data || r.items || [])) || [];
        rows.forEach((x) => {
          const c = String(x.code || x.stock_code || '').trim();
          if (c) codes.add(c);
        });
      }
      return Array.from(codes);
    }
    return null;
  }

  function renderTable(items) {
    const tbody = document.getElementById('smcTableBody');
    if (!tbody) return;
    lastSignalRows = Array.isArray(items) ? items : [];
    if (!lastSignalRows.length) {
      tbody.innerHTML =
        '<tr><td colspan="13" style="text-align:center;color:#888;padding:24px;">暂无符合条件的 SMC 策略信号</td></tr>';
      return;
    }

    const html = lastSignalRows
      .map((row, idx) => {
        const code = esc(row.code);
        const name = esc(row.name || '--');
        const sigDate = esc(row.trade_date ? String(row.trade_date).slice(0, 10) : '--');
        const sigLabel = esc(row.signal_type_label || row.signal_type || '--');
        const grade = row.trade_grade === 'S' ? 'S·共振' : esc(row.trade_grade || '--');
        const zoneTxt =
          row.zone_low != null && row.zone_high != null
            ? `${esc(row.zone_kind || '')} [${fmt(row.zone_low)}–${fmt(row.zone_high)}]`
            : '--';
        const tags = [];
        const patternLabel =
          typeof window.smcRetestPatternLabel === 'function'
            ? window.smcRetestPatternLabel(row)
            : row.retest_pattern;
        if (patternLabel) tags.push(esc(patternLabel));
        if (row.idm_detected) tags.push('二次诱盘IDM');
        const slTxt =
          row.stop_loss != null
            ? `${fmt(row.stop_loss)}${row.risk_pct != null ? ` (${fmt(row.risk_pct, 1)}%)` : ''}`
            : '--';
        const tpTxt =
          row.tp1 != null || row.tp2 != null ? `${fmt(row.tp1)} / ${fmt(row.tp2)}` : '--';
        const rrTxt = row.rr_tp2 != null ? `${fmt(row.rr_tp2)}R` : '--';
        const detailHref = `stock.html?code=${encodeURIComponent(row.code)}&name=${encodeURIComponent(row.name || '')}`;
        const obsKey = `CN:${String(row.code || '').toUpperCase()}`;
        const isObs = observeCodeSet.has(obsKey);
        const detailHtml =
          typeof window.renderSmcScoreDetail === 'function' ? window.renderSmcScoreDetail(row) : '';

        return `
          <tr data-smc-row="${idx}">
            <td><a class="stock-code gms-stock-code-link" href="${detailHref}" target="_blank" rel="noopener noreferrer">${code}</a></td>
            <td>${name}</td>
            <td>${sigDate}</td>
            <td><span class="signal-badge ${row.entry_signal ? 'signal-buy' : 'signal-watch'}">${sigLabel}</span></td>
            <td><strong>${grade}</strong></td>
            <td><strong>${fmt(row.score, 1)}</strong></td>
            <td>${fmt(row.close)}</td>
            <td>${zoneTxt}</td>
            <td title="${esc(row.retest_pattern || '')}">${tags.length ? tags.join(' / ') : '--'}</td>
            <td>${slTxt}</td>
            <td>${tpTxt}</td>
            <td><strong>${rrTxt}</strong></td>
            <td>
              <a href="${esc(buildTraceHref(row.code, row.name))}" class="gms-op-btn" target="_blank" rel="noopener noreferrer" title="打开该股 SMC 历史信号按日追溯">历史</a>
              <button type="button" class="gms-op-btn gms-op-btn--primary smc-observe-add${isObs ? ' is-added' : ''}" data-row="${idx}" ${isObs ? 'disabled' : ''}>${isObs ? '已观察' : '观察'}</button>
              <button type="button" class="gms-op-btn smc-detail-toggle" data-row="${idx}">明细</button>
            </td>
          </tr>
          <tr class="gms-score-detail-row smc-score-detail-row" data-detail-for="${idx}" style="display:none;">
            <td colspan="13" class="gms-score-detail-cell">${detailHtml}</td>
          </tr>
        `;
      })
      .join('');
    tbody.innerHTML = html;
  }

  async function refreshSmcScreen() {
    const loadingEl = document.getElementById('smcLoading');
    const metaEl = document.getElementById('smcSearchMeta');
    const hintEl = document.getElementById('smcDataDateHint');
    showErr('');
    if (loadingEl) loadingEl.style.display = 'block';
    try {
      await loadObserveCodes();
      const scope = (document.getElementById('smcScope') || {}).value || 'market';
      const tradeDate = (document.getElementById('smcDate') || {}).value || '';
      const signalType = (document.getElementById('smcSignalType') || {}).value || '';
      const configId = (document.getElementById('smcConfigId') || {}).value || '';
      const stockCode = ((document.getElementById('smcStockCode') || {}).value || '').trim();
      const entryOnly = !!(document.getElementById('smcEntryOnly') || {}).checked;
      const strictQuality = !!(document.getElementById('smcStrictQuality') || {}).checked;
      const traceOnly = !!(document.getElementById('smcTraceOnly') || {}).checked;
      const segs = selectedCnSegments();

      const q = new URLSearchParams({
        scope,
        entry_only: entryOnly ? 'true' : 'false',
        strict_quality: strictQuality ? 'true' : 'false',
        trace_only: traceOnly ? 'true' : 'false',
      });
      if (tradeDate) q.set('trade_date', tradeDate);
      if (signalType) q.set('signal_type', signalType);
      if (configId) q.set('config_id', configId);
      if (scope === 'single') {
        if (!stockCode) throw new Error('请输入股票代码');
        q.set('stock_code', stockCode);
      } else if (scope === 'watchlist' || scope === 'industry_board' || scope === 'concept_board') {
        const codes = await resolveScopeCodes(scope);
        if (!codes || !codes.length) {
          renderTable([]);
          if (metaEl) metaEl.textContent = '所选范围内无标的';
          return;
        }
        q.set('stock_codes', codes.join(','));
      }
      if (segs.length) q.set('cn_board_segments', segs.join(','));

      const res = await api(`/api/stock/smc-strategy/screen?${q.toString()}`);
      renderTable(res.items || []);
      if (metaEl) {
        const verTxt = res.config_name
          ? `${res.config_name}${res.config_id != null ? ` (#${res.config_id})` : ''}`
          : (res.config_id != null ? `ID=${res.config_id}` : '--');
        metaEl.textContent = `共 ${res.total || 0} 条 · 版本：${verTxt} · 来源：${res.source === 'trace_cache' ? '预计算缓存' : '实时计算'}`;
      }
      if (hintEl) {
        hintEl.textContent = res.hint || (res.trade_date ? `基准日：${res.trade_date}` : '');
      }
    } catch (e) {
      showErr(e && e.message ? e.message : '加载 SMC 策略失败');
    } finally {
      if (loadingEl) loadingEl.style.display = 'none';
    }
  }

  function buildTraceHref(code, name) {
    const q = new URLSearchParams();
    const c = String(code || '').trim();
    const n = String(name || '').trim();
    const end = ((document.getElementById('smcDate') || {}).value || '').trim();
    const cfgRaw = ((document.getElementById('smcConfigId') || {}).value || '').trim();
    if (c) q.set('code', c);
    if (n) q.set('name', n);
    if (end) {
      q.set('end', end);
      const endDate = new Date(`${end}T00:00:00`);
      if (!Number.isNaN(endDate.getTime())) {
        const start = new Date(endDate.getTime() - 180 * 24 * 60 * 60 * 1000);
        const y = start.getFullYear();
        const m = String(start.getMonth() + 1).padStart(2, '0');
        const d = String(start.getDate()).padStart(2, '0');
        q.set('start', `${y}-${m}-${d}`);
      }
    }
    if (/^\d+$/.test(cfgRaw)) q.set('config_id', cfgRaw);
    const qs = q.toString();
    return `stock_smc_trace.html${qs ? `?${qs}` : ''}`;
  }

  function resolveSignalDate(row) {
    const raw = row && (row.signal_date || row.trade_date || row.date);
    if (!raw) return null;
    const s = String(raw).trim().slice(0, 10);
    return /^\d{4}-\d{2}-\d{2}$/.test(s) ? s : null;
  }

  function buildObserveSnapshot(row) {
    return {
      source: 'smc',
      signal_type: row.signal_type || null,
      signal_type_label: row.signal_type_label || null,
      trade_grade: row.trade_grade || null,
      score: row.score != null ? Number(row.score) : null,
      close: row.close != null ? Number(row.close) : null,
      zone_kind: row.zone_kind || null,
      zone_low: row.zone_low != null ? Number(row.zone_low) : null,
      zone_high: row.zone_high != null ? Number(row.zone_high) : null,
      retest_pattern: row.retest_pattern || null,
      idm_detected: !!row.idm_detected,
      stop_loss: row.stop_loss != null ? Number(row.stop_loss) : null,
      risk_pct: row.risk_pct != null ? Number(row.risk_pct) : null,
      tp1: row.tp1 != null ? Number(row.tp1) : null,
      tp2: row.tp2 != null ? Number(row.tp2) : null,
      rr_tp2: row.rr_tp2 != null ? Number(row.rr_tp2) : null,
      signal_date: resolveSignalDate(row),
    };
  }

  async function addToObserve(idx, btn) {
    const row = lastSignalRows[idx];
    if (!row || !row.code) {
      toast('未找到该行信号数据，请刷新筛选后重试', 'warning');
      return;
    }
    const user = (window.CommonUtils && CommonUtils.auth) ? CommonUtils.auth.getUserInfo() : null;
    if (!user || !user.id) {
      toast('请先登录后再加入交易观察', 'warning');
      window.location.href = 'login.html';
      return;
    }
    const code = String(row.code || '').trim();
    const key = observeKey(code);
    if (isObserved(code)) {
      toast('已在交易观察列表中', 'info');
      if (btn) {
        btn.disabled = true;
        btn.textContent = '已观察';
        btn.classList.add('is-added');
      }
      return;
    }
    try {
      if (btn) {
        btn.disabled = true;
        btn.textContent = '加入中...';
      }
      await api('/api/stock/trade-observe/add', {
        method: 'POST',
        body: JSON.stringify({
          code,
          market: 'CN',
          name: row.name || code,
          source: 'smc',
          signal_date: resolveSignalDate(row),
          snapshot: buildObserveSnapshot(row),
          extra: {
            source: 'smc',
            signal_type: row.signal_type || null,
            trade_grade: row.trade_grade || null,
          },
        }),
      });
      if (key) observeCodeSet.add(key);
      if (btn) {
        btn.disabled = true;
        btn.textContent = '已观察';
        btn.classList.add('is-added');
        btn.title = '已在交易观察列表（聪明钱结构）';
      }
      toast(`已加入交易观察：${row.code} ${row.name || ''}`, 'success');
    } catch (e) {
      toast(e && e.message ? e.message : '加入观察失败', 'error');
      await loadObserveCodes(true);
      const still = isObserved(code);
      if (btn) {
        if (still) {
          btn.disabled = true;
          btn.textContent = '已观察';
          btn.classList.add('is-added');
        } else {
          btn.disabled = false;
          btn.textContent = '观察';
          btn.classList.remove('is-added');
        }
      }
    }
  }

  function bindSmcScreeningEvents() {
    const root = document.getElementById('smc-content');
    if (!root || root.dataset.smcBound === '1') return;
    root.dataset.smcBound = '1';

    const scopeEl = document.getElementById('smcScope');
    if (scopeEl) scopeEl.addEventListener('change', updateScopeVisibility);
    updateScopeVisibility();

    const refreshBtn = document.getElementById('smcRefreshBtn');
    if (refreshBtn) refreshBtn.addEventListener('click', () => void refreshSmcScreen());

    const histBtn = document.getElementById('smcHistoryBtn');
    if (histBtn) {
      histBtn.addEventListener('click', () => {
        const code = ((document.getElementById('smcStockCode') || {}).value || '').trim();
        window.open(buildTraceHref(code, ''), '_blank', 'noopener');
      });
    }

    const tbody = document.getElementById('smcTableBody');
    if (tbody) {
      tbody.addEventListener('click', (e) => {
        const detailBtn = e.target.closest('.smc-detail-toggle');
        if (detailBtn) {
          const idx = detailBtn.getAttribute('data-row');
          const tr = tbody.querySelector(`tr.smc-score-detail-row[data-detail-for="${idx}"]`);
          if (tr) tr.style.display = tr.style.display === 'none' ? '' : 'none';
          return;
        }
        const obsBtn = e.target.closest('.smc-observe-add');
        if (obsBtn) {
          const idx = Number(obsBtn.getAttribute('data-row'));
          void addToObserve(idx, obsBtn);
          return;
        }
      });
    }
  }

  window.SmcScreening = {
    init: bindSmcScreeningEvents,
    refresh: refreshSmcScreen,
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bindSmcScreeningEvents);
  } else {
    bindSmcScreeningEvents();
  }
})();
