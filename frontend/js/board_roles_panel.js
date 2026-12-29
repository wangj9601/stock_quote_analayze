/**
 * 选股页：行业/概念板龙头与中军摘要面板（GMS/URT/SBBR/RPE 共用）
 * 分析频道可开启 showGmsWatchlistActions：单只/本板全部加入 GMS 策略观察股
 */
(function (global) {
  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function apiBase() {
    if (typeof global.API_BASE_URL === 'string' && global.API_BASE_URL) {
      return global.API_BASE_URL.replace(/\/+$/, '');
    }
    if (typeof Config !== 'undefined' && Config && typeof Config.getApiBaseUrl === 'function') {
      return String(Config.getApiBaseUrl() || '').replace(/\/+$/, '');
    }
    return '';
  }

  /** 龙头/中军标签 → 个股详情「交易分析」Tab */
  function stockAnalysisHref(code, name) {
    if (global.StockTradeLink && typeof global.StockTradeLink.buildHref === 'function') {
      return global.StockTradeLink.buildHref(code, name, { tab: 'analysis' });
    }
    const q = new URLSearchParams({ tab: 'analysis' });
    const c = String(code || '').trim();
    const n = String(name || '').trim();
    if (c) q.set('code', c);
    if (n) q.set('name', n);
    return `stock.html?${q.toString()}`;
  }

  function stockChip(s) {
    const code = esc(s.code || s.stock_code || '');
    const name = esc(s.name || s.stock_name || '');
    const chg = s.change_percent != null && Number.isFinite(Number(s.change_percent))
      ? Number(s.change_percent).toFixed(2) + '%'
      : '--';
    const title = esc(s.role_reason || '');
    const rawCode = s.code || s.stock_code || '';
    const rawName = s.name || s.stock_name || '';
    const href = stockAnalysisHref(rawCode, rawName);
    return `<a class="gms-board-role-chip" href="${href}" target="_blank" rel="noopener noreferrer" title="${title}">${code} ${name} <span class="gms-board-role-chg">${chg}</span></a>`;
  }

  /** 分析频道等：对齐后台成分页「短线角色」红/橙标签 */
  function formatPct(v) {
    if (v == null || !Number.isFinite(Number(v))) return '';
    const n = Number(v);
    const sign = n > 0 ? '+' : '';
    return `${sign}${n.toFixed(2)}%`;
  }

  function shortlinePill(kind, s, opts) {
    const rawCode = s.code || s.stock_code || '';
    const rawName = s.name || s.stock_name || '';
    const label = kind === 'leader' ? '龙头' : '中军';
    const cls =
      kind === 'leader' ? 'ba-role-pill ba-role-pill--leader' : 'ba-role-pill ba-role-pill--mid';
    const pct = formatPct(s.change_percent);
    let pctHtml = '';
    if (pct) {
      const n = Number(s.change_percent);
      const pctCls = n > 0 ? 'ba-role-pct ba-role-pct--up' : n < 0 ? 'ba-role-pct ba-role-pct--down' : 'ba-role-pct';
      pctHtml = ` <span class="${pctCls}">${esc(pct)}</span>`;
    }
    const title = esc(s.role_reason || label);
    const href = stockAnalysisHref(rawCode, rawName);
    let show;
    if (rawCode && rawName) {
      show = `<span class="ba-role-code">${esc(rawCode)}</span> <span class="ba-role-name">${esc(rawName)}</span>`;
    } else {
      show = `<span class="ba-role-name">${esc(rawName || rawCode || '--')}</span>`;
    }
    const pill = `<a class="${cls}" href="${href}" target="_blank" rel="noopener noreferrer" title="${title}"><span class="ba-role-kind">${label}</span> ${show}${pctHtml}</a>`;
    const selectable = !!(opts && opts.selectableRoles && rawCode);
    const selectHtml = selectable
      ? `<label class="ba-role-select-wrap" title="勾选后可批量交易分析">
          <input type="checkbox" class="ba-role-select" data-code="${esc(rawCode)}"
            data-name="${esc(rawName)}" data-role="${esc(kind)}" value="${esc(rawCode)}">
        </label>`
      : '';
    if ((!opts || !opts.showGmsWatchlistActions) && !selectable) return pill;
    const perm = esc(opts.gmsWatchlistPerm || 'channel.analyze.tab.board.btn.gms_watchlist');
    const wlBtn =
      opts && opts.showGmsWatchlistActions && rawCode
        ? `<button type="button" class="btn btn-secondary btn-sm ba-gms-wl-add"
            data-code="${esc(rawCode)}" data-name="${esc(rawName)}" data-role="${esc(kind)}"
            data-perm="${perm}" title="加入 GMS 策略观察股">+观察股</button>`
        : '';
    return `<span class="ba-role-item${selectable ? ' ba-role-item--selectable' : ''}">
      ${selectHtml}
      ${pill}
      ${wlBtn}
    </span>`;
  }

  function renderShortlineRoles(data, opts) {
    const leaders = normalizeRoleList(data, 'leaders', 'leader');
    const mids = normalizeRoleList(data, 'mids', 'mid');
    const pills = [
      ...leaders.map((s) => shortlinePill('leader', s, opts)),
      ...mids.map((s) => shortlinePill('mid', s, opts)),
    ];
    const body = pills.length
      ? `<div class="ba-short-roles-body">${pills.join('')}</div>`
      : '<div class="ba-short-roles-body"><span class="ba-muted">暂无</span></div>';
    const boardName = String(data.board_name || data.board_code || '').trim();
    const boardCode = String(data.board_code || '').trim();
    const boardLabel = boardName
      ? `<span class="ba-short-roles-board" title="${esc(boardCode)}">${esc(boardName)}</span>`
      : '';
    const head = `<div class="ba-short-roles-head">
      <span class="ba-short-roles-label">短线角色</span>
      ${boardLabel || ''}
    </div>`;
    let actions = '';
    if (opts && opts.showGmsWatchlistActions && pills.length) {
      const perm = esc(opts.gmsWatchlistPerm || 'channel.analyze.tab.board.btn.gms_watchlist');
      actions += `<button type="button" class="btn btn-secondary btn-sm ba-gms-wl-add-all"
        data-perm="${perm}"
        data-board-code="${esc(boardCode)}" data-board-name="${esc(boardName)}"
        title="将本板块龙头与中军全部加入 GMS 策略观察股">龙头+中军全部加入</button>`;
    }
    if (opts && opts.selectableRoles && pills.length) {
      actions += `<button type="button" class="btn btn-secondary btn-sm ba-role-select-board"
        data-board-code="${esc(boardCode)}" title="勾选本板块全部龙头与中军">全选本板</button>`;
    }
    const actionsHtml = actions
      ? `<div class="ba-short-roles-actions">${actions}</div>`
      : '';
    return `<div class="ba-short-roles" data-board-code="${esc(boardCode)}" data-board-name="${esc(boardName)}">
      ${head}
      ${body}
      ${actionsHtml}
    </div>`;
  }

  /** 优先 leaders/mids 全量数组，兼容旧 leader/mid 单对象；不做条数截断。 */
  function normalizeRoleList(data, listKey, singularKey) {
    if (Array.isArray(data[listKey])) return data[listKey];
    const nested = data.roles && Array.isArray(data.roles[listKey]) ? data.roles[listKey] : null;
    if (nested) return nested;
    const one = data[singularKey];
    if (one && (one.code || one.name)) return [one];
    const nestedOne = data.roles && data.roles[singularKey];
    if (nestedOne && (nestedOne.code || nestedOne.name)) return [nestedOne];
    return [];
  }

  function renderBoardBlock(data) {
    const leaders = normalizeRoleList(data, 'leaders', 'leader');
    const mids = normalizeRoleList(data, 'mids', 'mid');
    const name = esc(data.board_name || data.board_code || '');
    const est = data.board_change_percent_est != null && Number.isFinite(Number(data.board_change_percent_est))
      ? Number(data.board_change_percent_est).toFixed(2) + '%'
      : '--';
    const leaderHtml = leaders.length
      ? leaders.map(stockChip).join('')
      : '<span class="gms-muted">暂无</span>';
    const midHtml = mids.length
      ? mids.map(stockChip).join('')
      : '<span class="gms-muted">暂无</span>';
    return `<div class="gms-board-roles-block">
      <div class="gms-board-roles-title">${name} <span class="gms-muted">板强度估 ${est}</span></div>
      <div class="gms-board-roles-line"><span class="gms-role-tag">龙头</span> ${leaderHtml}</div>
      <div class="gms-board-roles-line"><span class="gms-role-tag gms-role-tag--mid">中军</span> ${midHtml}</div>
    </div>`;
  }

  const _panelControllers = new Map();
  const _panelSeqs = new Map();

  function abortPanelRequest(panelId) {
    const prev = _panelControllers.get(panelId);
    if (prev) {
      try {
        prev.abort();
      } catch (e) { /* ignore */ }
      _panelControllers.delete(panelId);
    }
  }

  function nextPanelRequest(panelId) {
    abortPanelRequest(panelId);
    const seq = (_panelSeqs.get(panelId) || 0) + 1;
    _panelSeqs.set(panelId, seq);
    const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    if (controller) _panelControllers.set(panelId, controller);
    return { seq, signal: controller ? controller.signal : undefined };
  }

  function isCurrentPanelRequest(panelId, seq) {
    return _panelSeqs.get(panelId) === seq;
  }

  async function fetchBoardRoles(boardType, boardCode, boardCodeSource, signal) {
    const kind =
      boardType === 'concept'
        ? 'concept_board'
        : boardType === 'index'
          ? 'index_board'
          : 'industry_board';
    const q = new URLSearchParams();
    if (boardCodeSource) q.set('board_code_source', boardCodeSource);
    const url = `${apiBase()}/api/market/${kind}/${encodeURIComponent(boardCode)}/roles?${q}`;
    const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
    const res = await fetchFn(url, signal ? { signal } : undefined);
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.success) {
      throw new Error(data.message || data.detail || `加载角色失败 ${res.status}`);
    }
    return data.data || {};
  }

  async function fetchBoardRolesBatch(boardType, boardCodes, boardCodeSource, signal) {
    const kind = boardType === 'concept' ? 'concept_board' : 'industry_board';
    const url = `${apiBase()}/api/market/${kind}/roles/batch`;
    const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
    const res = await fetchFn(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        board_codes: boardCodes,
        board_code_source: boardCodeSource || 'tonghuashun',
      }),
      ...(signal ? { signal } : {}),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.success) {
      throw new Error(data.message || data.detail || `批量加载角色失败 ${res.status}`);
    }
    return data.data || { items: [], missing_codes: [] };
  }

  function toast(msg, type) {
    if (typeof global.CommonUtils !== 'undefined' && CommonUtils.showToast) {
      CommonUtils.showToast(msg, type || 'info');
    }
  }

  async function addToGmsStrategyWatchlist(stocks, meta) {
    const list = (stocks || [])
      .map((s) => ({
        code: String(s.code || s.stock_code || '').trim(),
        name: s.name || s.stock_name || '',
        market: s.market || 'CN',
        role: s.role || null,
      }))
      .filter((s) => s.code);
    if (!list.length) {
      toast('没有可加入的龙头/中军', 'warning');
      return null;
    }
    const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
    const CHUNK = 50;
    let totalAdded = 0;
    let totalSkipped = 0;
    let totalFailed = 0;
    let lastMsg = '';
    for (let i = 0; i < list.length; i += CHUNK) {
      const chunk = list.slice(i, i + CHUNK);
      const res = await fetchFn(`${apiBase()}/api/analysis/gms-strategy-watchlist/add`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          stocks: chunk,
          board_code: (meta && meta.board_code) || '',
          board_name: (meta && meta.board_name) || '',
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.success === false) {
        const detail = data.detail || data.message || `加入失败 ${res.status}`;
        throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
      }
      totalAdded += Number(data.added || 0);
      totalSkipped += Number(data.skipped || 0);
      totalFailed += Number(data.failed || 0);
      if (data.message) lastMsg = data.message;
    }
    return {
      success: true,
      added: totalAdded,
      skipped: totalSkipped,
      failed: totalFailed,
      message: lastMsg,
    };
  }

  function summarizeAddResult(data) {
    if (!data) return;
    const added = data.added || 0;
    const skipped = data.skipped || 0;
    const failed = data.failed || 0;
    if (failed > 0 && added === 0 && skipped === 0) {
      toast(data.message || '加入失败', 'error');
      return;
    }
    if (added > 0 && skipped === 0 && failed === 0) {
      toast(added === 1 ? '已加入 GMS 策略观察股' : `已加入 ${added} 只 GMS 策略观察股`, 'success');
      return;
    }
    const parts = [];
    if (added) parts.push(`新增 ${added}`);
    if (skipped) parts.push(`跳过 ${skipped}`);
    if (failed) parts.push(`失败 ${failed}`);
    toast(parts.join('，') || data.message || '完成', failed ? 'warning' : 'success');
  }

  /** 读取面板内已勾选的龙头/中军（按代码去重） */
  function getSelectedStocks(panelId) {
    const panel = document.getElementById(panelId);
    if (!panel) return [];
    const map = new Map();
    panel.querySelectorAll('.ba-role-select:checked').forEach((el) => {
      const code = String(el.getAttribute('data-code') || el.value || '').trim();
      if (!code || map.has(code)) return;
      map.set(code, {
        code,
        name: String(el.getAttribute('data-name') || '').trim(),
        role: String(el.getAttribute('data-role') || '').trim(),
      });
    });
    return Array.from(map.values());
  }

  function setAllSelected(panelId, checked, scopeEl) {
    const panel = document.getElementById(panelId);
    if (!panel) return;
    const root = scopeEl || panel;
    root.querySelectorAll('.ba-role-select').forEach((el) => {
      el.checked = !!checked;
    });
    updateSelectSummary(panelId);
  }

  function updateSelectSummary(panelId) {
    const panel = document.getElementById(panelId);
    if (!panel) return;
    const n = getSelectedStocks(panelId).length;
    const total = panel.querySelectorAll('.ba-role-select').length;
    const summaryId = panel.getAttribute('data-select-summary-id');
    if (summaryId) {
      const el = document.getElementById(summaryId);
      if (el) {
        el.textContent = total
          ? `已选龙头/中军 ${n} / ${total}`
          : '暂无可选龙头/中军';
      }
    }
    const tradeBtnId = panel.getAttribute('data-trade-btn-id');
    if (tradeBtnId) {
      const btn = document.getElementById(tradeBtnId);
      // 无可选龙头/中军时禁用；有可选但未勾选时仍可点，点击时再提示
      if (btn) btn.disabled = total === 0;
    }
  }

  function bindSelectableRoles(panel) {
    if (!panel || panel._baRoleSelectBound) return;
    panel._baRoleSelectBound = true;
    panel.addEventListener('change', (e) => {
      if (!e.target || !e.target.classList || !e.target.classList.contains('ba-role-select')) return;
      updateSelectSummary(panel.id);
    });
    panel.addEventListener('click', (e) => {
      const selBoard = e.target.closest('.ba-role-select-board');
      if (!selBoard) return;
      e.preventDefault();
      e.stopPropagation();
      const row = selBoard.closest('.ba-short-roles');
      if (!row) return;
      const boxes = [...row.querySelectorAll('.ba-role-select')];
      const allOn = boxes.length > 0 && boxes.every((cb) => cb.checked);
      boxes.forEach((cb) => {
        cb.checked = !allOn;
      });
      updateSelectSummary(panel.id);
    });
  }

  function bindGmsWatchlistActions(panel) {
    if (!panel || panel._baGmsWlBound) return;
    panel._baGmsWlBound = true;
    panel.addEventListener('click', async (e) => {
      const addAll = e.target.closest('.ba-gms-wl-add-all');
      const addOne = e.target.closest('.ba-gms-wl-add');
      if (!addAll && !addOne) return;
      e.preventDefault();
      e.stopPropagation();
      const btn = addAll || addOne;
      if (btn.disabled) return;
      const row = btn.closest('.ba-short-roles');
      const boardCode = (btn.getAttribute('data-board-code') || (row && row.getAttribute('data-board-code')) || '').trim();
      const boardName = (btn.getAttribute('data-board-name') || (row && row.getAttribute('data-board-name')) || '').trim();
      let stocks = [];
      if (addAll) {
        const scope = row || panel;
        stocks = [...scope.querySelectorAll('.ba-gms-wl-add')].map((el) => ({
          code: el.getAttribute('data-code') || '',
          name: el.getAttribute('data-name') || '',
          role: el.getAttribute('data-role') || '',
          market: 'CN',
        }));
      } else {
        stocks = [
          {
            code: btn.getAttribute('data-code') || '',
            name: btn.getAttribute('data-name') || '',
            role: btn.getAttribute('data-role') || '',
            market: 'CN',
          },
        ];
      }
      const prev = btn.textContent;
      btn.disabled = true;
      btn.textContent = '加入中…';
      try {
        const data = await addToGmsStrategyWatchlist(stocks, {
          board_code: boardCode,
          board_name: boardName,
        });
        summarizeAddResult(data);
        if (addOne && data && data.added > 0) {
          btn.textContent = '已加入';
          return;
        }
        if (addOne && data && data.skipped > 0 && data.added === 0) {
          btn.textContent = '已在池中';
          return;
        }
        btn.textContent = prev;
        btn.disabled = false;
      } catch (err) {
        toast((err && err.message) || '加入 GMS 策略观察股失败', 'error');
        btn.textContent = prev;
        btn.disabled = false;
      }
    });
  }

  /**
   * @param {object} opts
   * @param {string} opts.panelId - 容器元素 id
   * @param {string} opts.boardType - industry | concept
   * @param {string[]} opts.boardCodes
   * @param {string} [opts.boardCodeSource]
   * @param {boolean} [opts.visible]
   * @param {'default'|'shortline'} [opts.variant]
   * @param {object} [opts.data] - 已有 roles 数据时跳过请求（单板）
   * @param {boolean} [opts.showGmsWatchlistActions]
   * @param {string} [opts.gmsWatchlistPerm]
   * @param {boolean} [opts.selectableRoles] - 龙头/中军可多选（交易分析）
   * @param {string} [opts.selectSummaryId] - 已选数量文案元素 id
   * @param {string} [opts.tradeBtnId] - 交易分析按钮 id（无可选时禁用）
   */
  async function refreshBoardRolesPanel(opts) {
    const panel = document.getElementById(opts.panelId);
    if (!panel) return;
    const variant = opts.variant === 'shortline' ? 'shortline' : 'default';
    const actionOpts = {
      showGmsWatchlistActions: !!opts.showGmsWatchlistActions,
      gmsWatchlistPerm: opts.gmsWatchlistPerm || 'channel.analyze.tab.board.btn.gms_watchlist',
      selectableRoles: !!opts.selectableRoles,
    };
    if (opts.selectSummaryId) panel.setAttribute('data-select-summary-id', opts.selectSummaryId);
    if (opts.tradeBtnId) panel.setAttribute('data-trade-btn-id', opts.tradeBtnId);
    const codes = (opts.boardCodes || []).map((c) => String(c || '').trim()).filter(Boolean);
    const visible =
      opts.visible !== false &&
      (codes.length > 0 || opts.data || (Array.isArray(opts.items) && opts.items.length > 0));
    panel.style.display = visible ? 'block' : 'none';
    if (!visible) {
      abortPanelRequest(opts.panelId);
      _panelSeqs.set(opts.panelId, (_panelSeqs.get(opts.panelId) || 0) + 1);
      panel.innerHTML = '';
      panel._lastRolesPayloads = [];
      panel._lastRolesMeta = null;
      updateSelectSummary(opts.panelId);
      return;
    }
    if (Array.isArray(opts.items) && opts.items.length > 0) {
      abortPanelRequest(opts.panelId);
      _panelSeqs.set(opts.panelId, (_panelSeqs.get(opts.panelId) || 0) + 1);
      const list = opts.items.map((item) => {
        const d = Object.assign({}, item);
        if (!d.board_code) d.board_code = d.requested_board_code || '';
        if (!d.board_name) d.board_name = d.board_code;
        return d;
      });
      panel._lastRolesPayloads = list;
      panel._lastRolesMeta = {
        boardType: opts.boardType,
        boardCodeSource: opts.boardCodeSource || 'tonghuashun',
        fetchedAt: new Date().toISOString(),
      };
      const parts = list.map((d) =>
        variant === 'shortline' ? renderShortlineRoles(d, actionOpts) : renderBoardBlock(d)
      );
      const body = parts.join('') || '<div class="gms-muted">暂无龙头/中军数据</div>';
      panel.innerHTML = list.length > 8 ? `<div class="board-roles-scroll">${body}</div>` : body;
      if (actionOpts.showGmsWatchlistActions) {
        bindGmsWatchlistActions(panel);
        if (typeof PermissionEngine !== 'undefined' && PermissionEngine.applyToPage) {
          PermissionEngine.applyToPage();
        }
      }
      if (actionOpts.selectableRoles) {
        bindSelectableRoles(panel);
        updateSelectSummary(opts.panelId);
      }
      return;
    }
    if (opts.data && typeof opts.data === 'object') {
      abortPanelRequest(opts.panelId);
      _panelSeqs.set(opts.panelId, (_panelSeqs.get(opts.panelId) || 0) + 1);
      const data = Object.assign({}, opts.data);
      if (!data.board_name && !data.board_code && codes[0]) data.board_code = codes[0];
      panel._lastRolesPayloads = [data];
      panel._lastRolesMeta = {
        boardType: opts.boardType,
        boardCodeSource: opts.boardCodeSource || 'tonghuashun',
        fetchedAt: new Date().toISOString(),
      };
      panel.innerHTML =
        variant === 'shortline' ? renderShortlineRoles(data, actionOpts) : renderBoardBlock(data);
      if (actionOpts.showGmsWatchlistActions) {
        bindGmsWatchlistActions(panel);
        if (typeof PermissionEngine !== 'undefined' && PermissionEngine.applyToPage) {
          PermissionEngine.applyToPage();
        }
      }
      if (actionOpts.selectableRoles) {
        bindSelectableRoles(panel);
        updateSelectSummary(opts.panelId);
      }
      return;
    }
    const { seq, signal } = nextPanelRequest(opts.panelId);
    panel.innerHTML =
      variant === 'shortline'
        ? '<div class="ba-short-roles"><span class="ba-muted">加载短线角色…</span></div>'
        : '<div class="gms-board-roles-loading">加载龙头/中军…</div>';
    const source = opts.boardCodeSource || 'tonghuashun';
    // 与已选对齐展示；超大选中量时截断并提示，避免一次请求过多
    const MAX_BOARD_ROLES = 200;
    const displayCodes = codes.slice(0, MAX_BOARD_ROLES);
    const parts = [];
    const fetched = [];
    const useBatch =
      displayCodes.length > 1 &&
      (opts.boardType === 'industry' || opts.boardType === 'concept');

    if (useBatch) {
      try {
        const batchData = await fetchBoardRolesBatch(
          opts.boardType,
          displayCodes,
          source,
          signal
        );
        if (!isCurrentPanelRequest(opts.panelId, seq)) return;
        const items = Array.isArray(batchData.items) ? batchData.items : [];
        const missing = Array.isArray(batchData.missing_codes) ? batchData.missing_codes : [];
        for (const item of items) {
          const data = Object.assign({}, item);
          if (!data.board_code) data.board_code = data.requested_board_code || '';
          if (!data.board_name) data.board_name = data.board_code;
          fetched.push(data);
          parts.push(
            variant === 'shortline' ? renderShortlineRoles(data, actionOpts) : renderBoardBlock(data)
          );
        }
        for (const mc of missing) {
          parts.push(
            variant === 'shortline'
              ? `<div class="ba-short-roles"><span class="ba-short-roles-board">${esc(mc)}</span><span class="ba-muted"> 未找到板块或成分</span></div>`
              : `<div class="gms-board-roles-block"><div class="gms-board-roles-title">${esc(mc)}</div>` +
                  `<div class="gms-muted">未找到板块或成分</div></div>`
          );
        }
      } catch (e) {
        if (e && e.name === 'AbortError') return;
        if (!isCurrentPanelRequest(opts.panelId, seq)) return;
        parts.push(
          variant === 'shortline'
            ? `<div class="ba-short-roles"><span class="ba-muted">${esc(e.message || String(e))}</span></div>`
            : `<div class="gms-board-roles-block"><div class="gms-muted">${esc(e.message || String(e))}</div></div>`
        );
      }
    } else {
      for (const code of displayCodes) {
        if (!isCurrentPanelRequest(opts.panelId, seq)) return;
        try {
          const data = await fetchBoardRoles(opts.boardType, code, source, signal);
          if (!isCurrentPanelRequest(opts.panelId, seq)) return;
          if (!data.board_code) data.board_code = code;
          if (!data.board_name) data.board_name = code;
          fetched.push(data);
          parts.push(
            variant === 'shortline' ? renderShortlineRoles(data, actionOpts) : renderBoardBlock(data)
          );
        } catch (e) {
          if (e && e.name === 'AbortError') return;
          if (!isCurrentPanelRequest(opts.panelId, seq)) return;
          parts.push(
            variant === 'shortline'
              ? `<div class="ba-short-roles"><span class="ba-short-roles-board">${esc(code)}</span><span class="ba-muted"> ${esc(e.message || String(e))}</span></div>`
              : `<div class="gms-board-roles-block"><div class="gms-board-roles-title">${esc(code)}</div>` +
                  `<div class="gms-muted">${esc(e.message || String(e))}</div></div>`
          );
        }
      }
    }
    if (!isCurrentPanelRequest(opts.panelId, seq)) return;
    panel._lastRolesPayloads = fetched;
    panel._lastRolesMeta = {
      boardType: opts.boardType,
      boardCodeSource: source,
      fetchedAt: new Date().toISOString(),
    };
    if (codes.length > MAX_BOARD_ROLES) {
      parts.push(
        `<div class="gms-muted">已选 ${codes.length} 个板块，仅展示前 ${MAX_BOARD_ROLES} 个的龙头/中军</div>`
      );
    }
    const body = parts.join('') || '<div class="gms-muted">暂无龙头/中军数据</div>';
    panel.innerHTML =
      displayCodes.length > 8
        ? `<div class="board-roles-scroll">${body}</div>`
        : body;
    if (actionOpts.showGmsWatchlistActions) {
      bindGmsWatchlistActions(panel);
      if (typeof PermissionEngine !== 'undefined' && PermissionEngine.applyToPage) {
        PermissionEngine.applyToPage();
      }
    }
    if (actionOpts.selectableRoles) {
      bindSelectableRoles(panel);
      updateSelectSummary(opts.panelId);
    }
  }

  global.BoardRolesPanel = {
    refresh: refreshBoardRolesPanel,
    fetchBoardRoles,
    fetchBoardRolesBatch,
    abortPanelRequest,
    renderShortlineRoles,
    addToGmsStrategyWatchlist,
    getSelectedStocks,
    setAllSelected,
    updateSelectSummary,
    getLastRolesPayloads(panelId) {
      const panel = document.getElementById(panelId || 'lmRolesHost');
      if (!panel) return { payloads: [], meta: null };
      return {
        payloads: Array.isArray(panel._lastRolesPayloads) ? panel._lastRolesPayloads : [],
        meta: panel._lastRolesMeta || null,
      };
    },
  };
})(typeof window !== 'undefined' ? window : globalThis);
