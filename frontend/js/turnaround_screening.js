/**
 * 困境反转（Turnaround）独立策略 — 前台选股页交互逻辑
 * 完全独立于其他策略脚本。
 */
(function () {
  let _inited = false;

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

  function esc(s) {
    return String(s == null ? '' : s)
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

  function showErr(msg) {
    const el = document.getElementById('turnaroundError');
    if (!el) return;
    el.style.display = msg ? 'block' : 'none';
    el.textContent = msg || '';
  }

  function setLoading(flag) {
    const el = document.getElementById('turnaroundLoading');
    if (el) el.style.display = flag ? 'block' : 'none';
  }

  function selectedBoards() {
    const out = [];
    document.querySelectorAll('input[name="turnaroundBoardSegment"]:checked').forEach((el) => {
      if (el.value) out.push(el.value);
    });
    return out;
  }

  function renderMeta(data) {
    const el = document.getElementById('turnaroundMetaBar');
    if (!el) return;
    const cov = data.risk_snapshot_coverage || {};
    const run = data.latest_run || null;
    const parts = [];
    parts.push(`来源：${data.source === 'cache' ? '预计算缓存' : '实时现算'}`);
    parts.push(`基准日：${data.asof_date || '暂无'}`);
    parts.push(`命中：${data.total != null ? data.total : (data.results || []).length} 只`);
    if (run && run.finished_at) {
      parts.push(`最近预计算：${run.trade_date}（${run.status}，入库 ${run.saved_count} 只，耗时 ${run.duration_sec}s）`);
    }
    if (cov.table_exists) {
      parts.push(`财务扩展快照：${cov.stock_count} 只（最新期 ${cov.latest_report_date || '无'}）`);
    } else {
      parts.push(`财务扩展快照：未建表/未采集（当前使用 stock_fina_indicator + 公告排雷）`);
    }
    el.textContent = parts.join('  |  ');
  }

  function renderRows(rows) {
    const tbody = document.getElementById('turnaroundTableBody');
    if (!tbody) return;
    if (!rows || !rows.length) {
      tbody.innerHTML = '<tr><td colspan="11" class="empty-state">暂无符合条件的困境反转标的（可尝试降低最低分、切换板型，或先点击「更新预计算」）</td></tr>';
      return;
    }
    tbody.innerHTML = rows.map((r) => {
      const m = r.metrics || {};
      const rp = r.risk_plan || {};
      const reasons = (r.reasons || []).slice(0, 4).join('；');
      const fullReasons = (r.reasons || []).concat((r.risk_notes || []).map((x) => `⚠ ${x}`)).join('；');
      const codeLink = `<a href="stock.html?code=${encodeURIComponent(r.code)}" target="_blank">${esc(r.code)}</a>`;
      const stopTxt = rp.stop_price != null ? `${fmt(rp.stop_price)} (${fmt(rp.risk_pct, 1)}%)` : '--';
      const boxTxt = `${fmt(m.drawdown_pct, 1)}% / ${fmt(m.box_amp_pct, 1)}%`;
      return `
        <tr>
          <td>${codeLink}</td>
          <td>${esc(r.name)}</td>
          <td>${esc(r.industry || '--')}</td>
          <td><strong>${esc(r.stage_label || r.stage)}</strong></td>
          <td><strong>${fmt(r.total_score, 1)}</strong></td>
          <td>${fmt(r.fundamental_score, 1)} / ${fmt(r.accum_score, 1)} / ${fmt(r.smc_score, 1)}</td>
          <td>${fmt(m.latest_close, 2)}</td>
          <td>${esc(boxTxt)}</td>
          <td>${esc(stopTxt)}</td>
          <td>${rp.rr_ratio != null ? fmt(rp.rr_ratio, 2) : '--'}</td>
          <td title="${esc(fullReasons)}" style="max-width:340px; white-space:normal; font-size:12px;">${esc(reasons || '--')}</td>
        </tr>
      `;
    }).join('');
  }

  async function loadScreen() {
    showErr('');
    setLoading(true);
    try {
      const dateVal = (document.getElementById('turnaroundDate') || {}).value || '';
      const stageVal = (document.getElementById('turnaroundStage') || {}).value || '';
      const minScoreVal = (document.getElementById('turnaroundMinScore') || {}).value || '45';
      const codesVal = (document.getElementById('turnaroundCodes') || {}).value || '';
      const traceOnly = !!((document.getElementById('turnaroundTraceOnly') || {}).checked);
      const boards = selectedBoards();

      const qs = new URLSearchParams();
      if (dateVal) qs.set('trade_date', dateVal);
      if (stageVal) qs.set('stage', stageVal);
      qs.set('min_score', minScoreVal);
      qs.set('cn_board_segments', boards.length ? boards.join(',') : 'ALL');
      if (codesVal.trim()) qs.set('stock_codes', codesVal.trim());
      qs.set('trace_only', traceOnly ? 'true' : 'false');
      qs.set('limit', '200');

      const data = await api(`/api/stock/turnaround/screen?${qs.toString()}`);
      renderMeta(data);
      renderRows(data.results || []);
    } catch (e) {
      showErr(`加载失败：${e.message || e}`);
    } finally {
      setLoading(false);
    }
  }

  async function triggerPrecompute() {
    showErr('');
    const btn = document.getElementById('turnaroundPrecomputeBtn');
    const boards = selectedBoards();
    const dateVal = (document.getElementById('turnaroundDate') || {}).value || null;
    const minScore = Number((document.getElementById('turnaroundMinScore') || {}).value || 40);
    if (btn) btn.disabled = true;
    try {
      const resp = await api('/api/stock/turnaround/precompute', {
        method: 'POST',
        body: JSON.stringify({
          asof_date: dateVal || null,
          boards: boards.length ? boards : ['MAIN'],
          min_score: Number.isFinite(minScore) ? Math.min(minScore, 45) : 40,
          max_results: 500,
        }),
      });
      const el = document.getElementById('turnaroundMetaBar');
      if (el) el.textContent = resp.message || '预计算任务已提交';
      if (resp.success) {
        setTimeout(() => loadScreen(), 5000);
      }
    } catch (e) {
      showErr(`触发预计算失败：${e.message || e}`);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function init() {
    const root = document.getElementById('turnaround-content');
    if (!root) return;
    if (_inited && root.dataset.turnaroundBound === '1') return;
    root.dataset.turnaroundBound = '1';
    _inited = true;

    const refreshBtn = document.getElementById('turnaroundRefreshBtn');
    const preBtn = document.getElementById('turnaroundPrecomputeBtn');
    if (refreshBtn) refreshBtn.addEventListener('click', loadScreen);
    if (preBtn) preBtn.addEventListener('click', triggerPrecompute);
    loadScreen();
  }

  window.TurnaroundScreening = { init, loadScreen, triggerPrecompute };
  if (document.readyState !== 'loading') {
    init();
  } else {
    document.addEventListener('DOMContentLoaded', init);
  }
})();
