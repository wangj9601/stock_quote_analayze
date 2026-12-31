/**
 * 分析频道 · 龙头中军 × 四策略命中矩阵（板块多选，交互对齐 RPE）
 */
const LeaderMidAnalysis = {
  API_BASE_URL: typeof API_BASE_URL !== 'undefined' ? API_BASE_URL : '',
  boardKind: 'industry',
  industryCatalog: [],
  conceptCatalog: [],
  /** @type {string[]} */
  selectedBoardCodes: [],
  lastResult: null,
  lastElapsedMs: null,
  running: false,
  catalogsLoaded: false,
  _elapsedTimer: null,
  _pickerDraft: new Set(),
  _pickerStrongOnly: false,
  _queryAbortController: null,
  _querySeq: 0,
  _searchDebounceTimer: null,
  _sortedCatalogCache: { industry: null, concept: null },
  _tableFilter: {
    mode: 'all', // all | hit | multi | leader | mid
    strategy: '', // '' | gms | urt | sbbr | rpe
    gateAllocOnly: false,
    search: '',
    sortKey: 'default', // default | change_percent | hit_count | board_role_score
    sortDir: 'desc',
  },
  _resultsEventsBound: false,
  _tableSelectedCodes: new Set(),
  _rolesCollapsed: false,
  _popoverEl: null,

  ws() {
    return typeof BoardWorkspace !== 'undefined' ? BoardWorkspace : null;
  },

  activeKind() {
    const w = this.ws();
    return w ? w.boardKind : this.boardKind;
  },

  activeCodes() {
    const w = this.ws();
    return w ? w.selectedBoardCodes : this.selectedBoardCodes;
  },

  activeCatalog() {
    const w = this.ws();
    return w ? w.catalog() : (this.boardKind === 'concept' ? this.conceptCatalog : this.industryCatalog);
  },

  runBtnEl() {
    return document.getElementById('bwRunBtn') || document.getElementById('lmRunBtn');
  },

  tradeBtnEl() {
    return document.getElementById('bwTradeAnalysisBtn') || document.getElementById('lmTradeAnalysisBtn');
  },

  summaryEl() {
    return document.getElementById('bwRoleSelectSummary') || document.getElementById('lmRoleSelectSummary');
  },

  init() {
    this.loadFilterPrefs();
    if (!this.ws()) {
      this.loadStrategyPrefs();
    }
    this.bindEvents();
  },

  loadStrategyPrefs() {
    try {
      const raw = localStorage.getItem('lm_strategies_v1');
      if (!raw) return;
      const arr = JSON.parse(raw);
      if (!Array.isArray(arr) || !arr.length) return;
      const set = new Set(arr.map((x) => String(x).toLowerCase()));
      document.querySelectorAll('input[name="lmStrategy"]').forEach((cb) => {
        cb.checked = set.has(String(cb.value || '').toLowerCase());
      });
    } catch (e) { /* ignore */ }
  },

  saveStrategyPrefs() {
    try {
      const list = this.selectedStrategies();
      if (list.length) localStorage.setItem('lm_strategies_v1', JSON.stringify(list));
    } catch (e) { /* ignore */ }
  },

  selectedStrategies() {
    const w = this.ws();
    if (w && typeof w.selectedStrategies === 'function') return w.selectedStrategies();
    const cbs = [...document.querySelectorAll('input[name="lmStrategy"]:checked')];
    const vals = cbs.map((cb) => String(cb.value || '').trim().toLowerCase()).filter(Boolean);
    return vals;
  },

  selectedRoleMode() {
    const w = this.ws();
    if (w && typeof w.selectedRoleMode === 'function') return w.selectedRoleMode();
    const checked = document.querySelector('input[name="lmRoleMode"]:checked');
    return checked && checked.value === 'recent_5d' ? 'recent_5d' : 'today';
  },

  setRolesCollapsed(collapsed) {
    this._rolesCollapsed = !!collapsed;
    const hasResult = !!(this.lastResult && Array.isArray(this.lastResult.items) && this.lastResult.items.length);
    const w = this.ws();
    if (w && typeof w.setRolesCollapsed === 'function') {
      if (!hasResult) {
        w.setRolesCollapsed(false, '');
        return;
      }
      const boardN = (this.lastResult.board && this.lastResult.board.board_count) || this.activeCodes().length || 0;
      const uniqN = this.lastResult.role_count != null ? this.lastResult.role_count : this.lastResult.items.length;
      w.setRolesCollapsed(
        this._rolesCollapsed,
        `已按所选 <b>${boardN}</b> 个板块汇总去重 <b>${uniqN}</b> 只龙头/中军（下方表格可直接勾选做交易分析）`
      );
      return;
    }
    const host = document.getElementById('lmRolesHost');
    const bar = document.getElementById('lmRolesCollapseBar');
    if (!host || !bar) return;
    if (!hasResult) {
      bar.hidden = true;
      if (this.selectedBoardCodes.length) host.style.display = 'block';
      return;
    }
    const boardN = (this.lastResult.board && this.lastResult.board.board_count) || this.selectedBoardCodes.length || 0;
    const uniqN = this.lastResult.role_count != null ? this.lastResult.role_count : this.lastResult.items.length;
    bar.hidden = false;
    host.style.display = this._rolesCollapsed ? 'none' : 'block';
    bar.innerHTML =
      `<span>已按所选 <b>${boardN}</b> 个板块汇总去重 <b>${uniqN}</b> 只龙头/中军（下方表格可直接勾选做交易分析）</span>` +
      `<button type="button" class="btn btn-secondary btn-sm" id="lmToggleRolesBtn">${this._rolesCollapsed ? '展开按板角色视图' : '收起按板角色视图'}</button>`;
    const btn = document.getElementById('lmToggleRolesBtn');
    if (btn) {
      btn.addEventListener('click', () => this.setRolesCollapsed(!this._rolesCollapsed));
    }
  },

  closePopover() {
    if (this._popoverEl) {
      this._popoverEl.remove();
      this._popoverEl = null;
    }
  },

  closeActionMenus() {
    document.querySelectorAll('.lm-action-menu').forEach((m) => {
      m.hidden = true;
    });
  },

  loadFilterPrefs() {
    try {
      const saved = localStorage.getItem('lm_filter_hit_only_v1');
      if (saved === '1') this._tableFilter.mode = 'hit';
      const gateOnly = localStorage.getItem('lm_gate_alloc_only_v1');
      if (gateOnly === '1') this._tableFilter.gateAllocOnly = true;
    } catch (e) { /* ignore */ }
  },

  saveFilterHitPref(isHitOnly) {
    try {
      localStorage.setItem('lm_filter_hit_only_v1', isHitOnly ? '1' : '0');
    } catch (e) { /* ignore */ }
  },

  saveGateAllocPref(on) {
    try {
      localStorage.setItem('lm_gate_alloc_only_v1', on ? '1' : '0');
    } catch (e) { /* ignore */ }
  },

  abortRunningQuery() {
    this._querySeq += 1;
    if (this._queryAbortController) {
      try {
        this._queryAbortController.abort();
      } catch (e) { /* ignore */ }
      this._queryAbortController = null;
    }
    this.stopElapsedTimer();
    this.running = false;
    const btn = this.runBtnEl();
    if (btn && (!this.ws() || this.ws().mode === 'leader_mid')) {
      btn.disabled = false;
      btn.textContent = '查询命中';
    }
  },

  strongHelper() {
    return typeof BoardPickerStrong !== 'undefined' ? BoardPickerStrong : null;
  },

  includeNeutralSelected() {
    return !!document.getElementById('lmIncludeNeutral')?.checked;
  },

  selectOpts() {
    return { includeNeutral: this.includeNeutralSelected() };
  },

  ensureCatalogs() {
    if (!this.catalogsLoaded) {
      this.loadCatalogs();
    } else {
      this.updateBoardSummary();
    }
  },

  bindEvents() {
    document.querySelectorAll('.lm-subtab').forEach((btn) => {
      btn.addEventListener('click', () => {
        const kind = btn.getAttribute('data-lm-kind') === 'concept' ? 'concept' : 'industry';
        this.boardKind = kind;
        document.querySelectorAll('.lm-subtab').forEach((b) => {
          b.classList.toggle('active', b === btn);
        });
        this.abortRunningQuery();
        this.selectedBoardCodes = [];
        this.lastResult = null;
        this._pickerStrongOnly = false;
        const strongOnly = document.getElementById('lmBoardPickerStrongOnly');
        if (strongOnly) strongOnly.checked = false;
        this.clearMeta();
        this.updateBoardSummary();
        const host = document.getElementById('lmResults');
        if (host) {
          host.innerHTML = '<p class="lm-empty">选择板块后点击「查询命中」</p>';
        }
      });
    });

    document.querySelectorAll('input[name="lmStrategy"]').forEach((cb) => {
      cb.addEventListener('change', () => this.saveStrategyPrefs());
    });
    document.addEventListener('click', (e) => {
      if (!e.target.closest('.lm-action-menu-wrap')) {
        this.closeActionMenus();
      }
      if (this._popoverEl && !e.target.closest('.lm-popover') && !e.target.closest('.lm-lv-detail-btn')) {
        this.closePopover();
      }
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        this.closePopover();
        this.closeActionMenus();
      }
    });

    const pickBtn = document.getElementById('lmBoardPickBtn');
    if (pickBtn) {
      pickBtn.addEventListener('click', () => this.openBoardPicker());
    }
    const strongBtn = document.getElementById('lmSelectStrongBtn');
    if (strongBtn) {
      strongBtn.addEventListener('click', () => this.selectStrongBoards());
    }
    const includeNeutral = document.getElementById('lmIncludeNeutral');
    if (includeNeutral) {
      includeNeutral.addEventListener('change', () => {
        if (this._pickerStrongOnly) this.renderBoardPickerList();
      });
    }
    const runBtn = document.getElementById('lmRunBtn');
    if (runBtn) {
      runBtn.addEventListener('click', () => this.runQuery());
    }
    const exportBtn = document.getElementById('lmExportExcelBtn');
    if (exportBtn) {
      exportBtn.addEventListener('click', () => this.exportExcel());
    }
    const selectAllRolesBtn = document.getElementById('lmSelectAllRolesBtn');
    if (selectAllRolesBtn) {
      selectAllRolesBtn.addEventListener('click', () => this.selectAllRoles(true));
    }
    const clearRolesBtn = document.getElementById('lmClearRolesBtn');
    if (clearRolesBtn) {
      clearRolesBtn.addEventListener('click', () => this.selectAllRoles(false));
    }
    const tradeBtn = document.getElementById('lmTradeAnalysisBtn');
    if (tradeBtn) {
      tradeBtn.addEventListener('click', () => this.openTradeAnalysis());
    }

    const overlay = document.getElementById('lmBoardPickerModal');
    ['lmBoardPickerClose', 'lmBoardPickerCancel'].forEach((id) => {
      const el = document.getElementById(id);
      if (el) {
        el.addEventListener('click', () => this.hideBoardPicker());
      }
    });
    if (overlay) {
      overlay.addEventListener('click', (e) => {
        if (e.target === overlay) this.hideBoardPicker();
      });
    }
    const searchEl = document.getElementById('lmBoardPickerSearch');
    if (searchEl) {
      searchEl.addEventListener('input', () => {
        if (this._searchDebounceTimer) clearTimeout(this._searchDebounceTimer);
        this._searchDebounceTimer = setTimeout(() => {
          this._searchDebounceTimer = null;
          this.renderBoardPickerList();
        }, 150);
      });
    }
    const strongOnly = document.getElementById('lmBoardPickerStrongOnly');
    if (strongOnly) {
      strongOnly.addEventListener('change', () => {
        this._pickerStrongOnly = !!strongOnly.checked;
        this.renderBoardPickerList();
      });
    }
    const selAll = document.getElementById('lmBoardPickerSelectAll');
    if (selAll) {
      selAll.addEventListener('click', () => this.pickerSelectAllVisible());
    }
    const selStrong = document.getElementById('lmBoardPickerSelectStrong');
    if (selStrong) {
      selStrong.addEventListener('click', () => this.pickerSelectStrongVisible());
    }
    const clearBtn = document.getElementById('lmBoardPickerClear');
    if (clearBtn) {
      clearBtn.addEventListener('click', () => this.pickerClearVisible());
    }
    const confirmBtn = document.getElementById('lmBoardPickerConfirm');
    if (confirmBtn) {
      confirmBtn.addEventListener('click', () => this.confirmBoardPicker());
    }
    const listEl = document.getElementById('lmBoardPickerList');
    if (listEl) {
      listEl.addEventListener('change', (e) => {
        const t = e.target;
        if (!t || t.type !== 'checkbox') return;
        const code = String(t.value || '').trim();
        if (!code) return;
        if (t.checked) this._pickerDraft.add(code);
        else this._pickerDraft.delete(code);
      });
    }
  },

  async loadCatalogs() {
    const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
    try {
      const [indRes, conRes] = await Promise.all([
        fetchFn(`${this.API_BASE_URL}/api/market/industry_board/list?board_code_source=tonghuashun`),
        fetchFn(`${this.API_BASE_URL}/api/market/concept_board/list?board_code_source=tonghuashun`),
      ]);
      const ind = await indRes.json().catch(() => ({}));
      const con = await conRes.json().catch(() => ({}));
      this.industryCatalog = Array.isArray(ind.data) ? ind.data : [];
      this.conceptCatalog = Array.isArray(con.data) ? con.data : [];
      this._sortedCatalogCache = { industry: null, concept: null };
      this.catalogsLoaded = true;
      this.updateBoardSummary();
    } catch (e) {
      console.error(e);
      if (window.CommonUtils) CommonUtils.showToast('加载板块列表失败', 'error');
    }
  },

  catalog() {
    return this.boardKind === 'concept' ? this.conceptCatalog : this.industryCatalog;
  },

  boardByCode(code) {
    return this.catalog().find((x) => String(x.board_code) === String(code));
  },

  updateBoardSummary() {
    const el = document.getElementById('lmBoardSummary');
    if (!el) return;
    const codes = this.selectedBoardCodes || [];
    if (!codes.length) {
      el.textContent = '未选择板块，点击「选择板块」';
      return;
    }
    const visible = codes.slice(0, 4);
    const chips = visible
      .map((c) => {
        const b = this.boardByCode(c);
        const name = b ? b.board_name || c : c;
        return `<span class="lm-board-chip" title="${this.escAttr(c)}"><span class="lm-board-chip-name">${this.esc(name)}</span><span class="lm-board-chip-code">${this.esc(c)}</span></span>`;
      })
      .join('');
    const more =
      codes.length > visible.length
        ? `<span class="lm-board-chip-more">+${codes.length - visible.length}</span>`
        : '';
    const count = `<span class="lm-board-chip-count">已选 ${codes.length}</span>`;
    el.innerHTML = `<span class="lm-board-chip-row">${chips}${more}</span>${count}`;
  },

  openBoardPicker() {
    if (!this.catalogsLoaded) {
      this.loadCatalogs().then(() => this.openBoardPicker());
      return;
    }
    this._pickerDraft = new Set(this.selectedBoardCodes || []);
    const titleEl = document.getElementById('lmBoardPickerTitle');
    if (titleEl) {
      titleEl.textContent =
        this.boardKind === 'concept' ? '选择概念板块（可多选）' : '选择行业板块（可多选）';
    }
    const searchEl = document.getElementById('lmBoardPickerSearch');
    if (searchEl) searchEl.value = '';
    const strongOnly = document.getElementById('lmBoardPickerStrongOnly');
    if (strongOnly) {
      strongOnly.checked = !!this._pickerStrongOnly;
    }
    this.renderBoardPickerList();
    const overlay = document.getElementById('lmBoardPickerModal');
    if (overlay) {
      overlay.style.display = 'flex';
      overlay.setAttribute('aria-hidden', 'false');
    }
  },

  hideBoardPicker() {
    const overlay = document.getElementById('lmBoardPickerModal');
    if (overlay) {
      overlay.style.display = 'none';
      overlay.setAttribute('aria-hidden', 'true');
    }
  },

  updateBoardPickerCount(total, filtered, hasFilter) {
    const countEl = document.getElementById('lmBoardPickerCount');
    if (!countEl) return;
    countEl.textContent = hasFilter
      ? `当前 ${filtered} / 共 ${total}`
      : `共 ${total} 个可选`;
  },

  sortedCatalog() {
    const kind = this.boardKind === 'concept' ? 'concept' : 'industry';
    if (Array.isArray(this._sortedCatalogCache[kind])) {
      return this._sortedCatalogCache[kind];
    }
    const helper = this.strongHelper();
    let list = this.catalog().slice();
    if (helper) {
      list = helper.sortByStrongThenSlope(list);
    } else {
      list.sort((a, b) =>
        String(a.board_name || '').localeCompare(String(b.board_name || ''), 'zh')
      );
    }
    this._sortedCatalogCache[kind] = list;
    return list;
  },

  visiblePickerBoards() {
    const q = (document.getElementById('lmBoardPickerSearch')?.value || '').trim().toLowerCase();
    const helper = this.strongHelper();
    let list = this.sortedCatalog();
    if (this._pickerStrongOnly && helper) {
      list = helper.filterSelectable(list, this.selectOpts());
    }
    if (q) {
      list = list.filter((b) => {
        const name = String(b.board_name || '').toLowerCase();
        const code = String(b.board_code || '').toLowerCase();
        return name.includes(q) || code.includes(q);
      });
    }
    return list;
  },

  renderBoardPickerList() {
    const listEl = document.getElementById('lmBoardPickerList');
    if (!listEl) return;
    const helper = this.strongHelper();
    const all = this.catalog().slice();
    const total = all.length;
    const list = this.visiblePickerBoards();
    const hasFilter =
      !!((document.getElementById('lmBoardPickerSearch')?.value || '').trim()) ||
      !!this._pickerStrongOnly;
    this.updateBoardPickerCount(total, list.length, hasFilter);
    if (!list.length) {
      listEl.innerHTML = '<div class="lm-board-picker-empty">无匹配板块</div>';
      return;
    }
    const draft = this._pickerDraft;
    listEl.innerHTML = list
      .map((b) => {
        const code = String(b.board_code || '').trim();
        const name = String(b.board_name || code).trim();
        const n = b.stock_count != null ? b.stock_count : b.member_count;
        const countTxt = n != null ? `${n}只` : '';
        const checked = draft.has(code) ? ' checked' : '';
        const envLabel = helper ? helper.formatEnvLabel(b) : '--';
        const envClass = helper ? helper.envChipClass(b) : 'unknown';
        const slopeTxt = helper ? helper.formatSlope(b) : '--';
        const title = countTxt
          ? `${name} · ${countTxt} · ${code} · ${envLabel} · 斜率${slopeTxt}`
          : `${name} · ${code} · ${envLabel} · 斜率${slopeTxt}`;
        return `<label class="lm-board-picker-item" title="${this.escAttr(title)}">
          <input type="checkbox" value="${this.escAttr(code)}"${checked}>
          <span class="lm-board-picker-item-text">
            <span class="lm-board-picker-name-row">
              <span class="lm-board-picker-name">${this.esc(name)}</span>
              <span class="ba-env-chip ${this.escAttr(envClass)}">${this.esc(envLabel)}</span>
            </span>
            <span class="lm-board-picker-meta">
              <span class="lm-board-picker-code">${this.esc(code)}${countTxt ? ` · ${this.esc(countTxt)}` : ''}</span>
              <span class="lm-board-picker-slope">斜率 ${this.esc(slopeTxt)}</span>
            </span>
          </span>
        </label>`;
      })
      .join('');
  },

  pickerSelectAllVisible() {
    const listEl = document.getElementById('lmBoardPickerList');
    if (!listEl) return;
    listEl.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
      cb.checked = true;
      const code = String(cb.value || '').trim();
      if (code) this._pickerDraft.add(code);
    });
  },

  pickerSelectStrongVisible() {
    const helper = this.strongHelper();
    if (!helper) return;
    const opts = this.selectOpts();
    const byCode = new Map(
      this.visiblePickerBoards().map((b) => [String(b.board_code || '').trim(), b])
    );
    const listEl = document.getElementById('lmBoardPickerList');
    if (!listEl) return;
    listEl.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
      const code = String(cb.value || '').trim();
      const row = byCode.get(code);
      if (row && helper.isSelectableBoard(row, opts)) {
        cb.checked = true;
        this._pickerDraft.add(code);
      }
    });
  },

  pickerClearVisible() {
    const listEl = document.getElementById('lmBoardPickerList');
    if (!listEl) return;
    listEl.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
      cb.checked = false;
      const code = String(cb.value || '').trim();
      if (code) this._pickerDraft.delete(code);
    });
  },

  /** 短线角色面板：可多选龙头/中军并跳转交易分析 */
  rolesPanelOpts(extra) {
    return Object.assign(
      {
        panelId: 'lmRolesHost',
        boardType: this.boardKind,
        boardCodeSource: 'tonghuashun',
        visible: true,
        variant: 'shortline',
        showGmsWatchlistActions: true,
        gmsWatchlistPerm: 'channel.analyze.tab.leader_mid.btn.gms_watchlist',
        selectableRoles: true,
        selectSummaryId: 'lmRoleSelectSummary',
        tradeBtnId: 'lmTradeAnalysisBtn',
      },
      extra || {}
    );
  },

  hasTableResult() {
    return !!(this.lastResult && Array.isArray(this.lastResult.items) && this.lastResult.items.length);
  },

  updateTableSelectSummary() {
    if (!this.hasTableResult()) return;
    const total = this.lastResult.items.length;
    const selected = this._tableSelectedCodes.size;
    const el = this.summaryEl();
    if (el) {
      el.textContent = total ? `已选龙头/中军 ${selected} / ${total}` : '暂无可选龙头/中军';
    }
    const btn = this.tradeBtnEl();
    if (btn) btn.disabled = selected === 0;
  },

  setVisibleTableChecked(checked) {
    this.selectAllRoles(!!checked);
  },

  selectAllRoles(checked) {
    if (this.hasTableResult()) {
      const items = this.getFilteredAndSortedItems(this.lastResult.items);
      if (checked) {
        items.forEach((r) => {
          if (r.code) this._tableSelectedCodes.add(String(r.code));
        });
      } else {
        this._tableSelectedCodes.clear();
      }
      this.refreshTableBodyOnly();
      this.updateTableSelectSummary();
      if (window.CommonUtils) {
        CommonUtils.showToast(
          checked ? `已勾选当前列表 ${this._tableSelectedCodes.size} 只龙头/中军` : '已清空勾选',
          'info'
        );
      }
      return;
    }
    if (!window.BoardRolesPanel || typeof BoardRolesPanel.setAllSelected !== 'function') return;
    BoardRolesPanel.setAllSelected('lmRolesHost', !!checked);
    if (window.CommonUtils) {
      const n =
        typeof BoardRolesPanel.getSelectedStocks === 'function'
          ? BoardRolesPanel.getSelectedStocks('lmRolesHost').length
          : 0;
      CommonUtils.showToast(checked ? `已全选 ${n} 只龙头/中军` : '已清空勾选', 'info');
    }
  },

  openTradeAnalysis() {
    let stocks = [];
    if (this.hasTableResult() && this._tableSelectedCodes.size > 0) {
      const byCode = new Map(
        this.lastResult.items.map((r) => [String(r.code || ''), r])
      );
      this._tableSelectedCodes.forEach((c) => {
        const r = byCode.get(c);
        if (r) {
          stocks.push({
            code: String(r.code || ''),
            name: String(r.name || ''),
            role: String(r.board_role || ''),
          });
        }
      });
    } else if (window.BoardRolesPanel && typeof BoardRolesPanel.getSelectedStocks === 'function') {
      stocks = BoardRolesPanel.getSelectedStocks(this.ws() ? 'baRolesHost' : 'lmRolesHost');
    }
    if (window.StockTradeLink && typeof StockTradeLink.openBatchAnalysis === 'function') {
      StockTradeLink.openBatchAnalysis(stocks, { toastPrefix: '已打开交易分析' });
      return;
    }
    if (window.CommonUtils) CommonUtils.showToast('交易分析跳转模块未加载', 'error');
  },

  applySelectedBoardCodes(codes) {
    this.abortRunningQuery();
    this.closePopover();
    this.closeActionMenus();
    this._tableSelectedCodes.clear();
    this.selectedBoardCodes = Array.isArray(codes) ? codes.slice() : [];
    this.lastResult = null;
    this.setRolesCollapsed(false);
    this.updateBoardSummary();
    this.clearMeta();
    const host = document.getElementById('lmResults');
    if (host) {
      host.innerHTML = this.selectedBoardCodes.length
        ? '<p class="lm-empty">角色已按所选板块加载；点击「查询命中」对照已选策略</p>'
        : '<p class="lm-empty">选择板块后点击「查询命中」</p>';
    }
    if (this.selectedBoardCodes.length && window.BoardRolesPanel) {
      BoardRolesPanel.refresh(
        this.rolesPanelOpts({
          boardCodes: this.selectedBoardCodes,
        })
      );
    }
  },

  async selectStrongBoards() {
    if (!this.catalogsLoaded) {
      await this.loadCatalogs();
    }
    const helper = this.strongHelper();
    if (!helper) {
      if (window.CommonUtils) CommonUtils.showToast('走强选板模块未加载', 'error');
      return;
    }
    const opts = this.selectOpts();
    const codes = helper.selectableCodes(this.catalog(), opts);
    const label = helper.selectLabel(opts);
    if (!codes.length) {
      if (window.CommonUtils) {
        CommonUtils.showToast(
          `当前暂无${label}板块（需行情页已刷新斜率）`,
          'warning'
        );
      }
      return;
    }
    this.applySelectedBoardCodes(codes);
    if (window.CommonUtils) {
      CommonUtils.showToast(`已选中 ${codes.length} 个${label}板块`, 'success');
    }
  },

  confirmBoardPicker() {
    this.applySelectedBoardCodes(Array.from(this._pickerDraft));
    this.hideBoardPicker();
  },

  clearMeta() {
    const meta = document.getElementById('lmBoardMeta');
    if (meta) meta.innerHTML = '';
    if (window.BoardRolesPanel) {
      BoardRolesPanel.refresh(
        this.rolesPanelOpts({
          boardCodes: [],
          visible: false,
        })
      );
    }
  },

  formatElapsed(ms) {
    const n = Number(ms);
    if (!Number.isFinite(n) || n < 0) return '--';
    if (n < 1000) return `${Math.round(n)} ms`;
    const sec = n / 1000;
    if (sec < 60) return `${sec.toFixed(1)} 秒`;
    const m = Math.floor(sec / 60);
    const s = (sec % 60).toFixed(1);
    return `${m} 分 ${s} 秒`;
  },

  stopElapsedTimer() {
    if (this._elapsedTimer) {
      clearInterval(this._elapsedTimer);
      this._elapsedTimer = null;
    }
  },

  startElapsedTimer(host, multiHint) {
    this.stopElapsedTimer();
    const started = performance.now();
    const base = multiHint
      ? '正在汇总所选板块龙头中军并查询命中，耗时可能较长'
      : '正在查询龙头中军策略命中';
    const paint = () => {
      const elapsed = performance.now() - started;
      if (host) {
        host.innerHTML =
          `<p class="lm-empty">${this.esc(base)}…` +
          ` <span class="lm-elapsed">已用时 ${this.esc(this.formatElapsed(elapsed))}</span></p>`;
      }
      const btn = this.runBtnEl();
      if (btn && this.running && (!this.ws() || this.ws().mode === 'leader_mid')) {
        btn.textContent = `查询中… ${this.formatElapsed(elapsed)}`;
      }
    };
    paint();
    this._elapsedTimer = setInterval(paint, 500);
    return started;
  },

  async runQuery() {
    const codes = this.activeCodes();
    const kind = this.activeKind();
    if (!codes.length) {
      if (window.CommonUtils) CommonUtils.showToast('请先选择板块', 'warning');
      return;
    }
    const strategies = this.selectedStrategies();
    if (!strategies.length) {
      if (window.CommonUtils) CommonUtils.showToast('请至少勾选一个策略', 'warning');
      return;
    }
    this.abortRunningQuery();
    this.closePopover();
    this.closeActionMenus();
    const seq = this._querySeq;
    const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    this._queryAbortController = controller;
    this.running = true;
    this.lastElapsedMs = null;
    const btn = this.runBtnEl();
    if (btn) {
      btn.disabled = true;
      btn.textContent = '查询中…';
    }
    const host = document.getElementById('lmResults');
    const multiHint = codes.length > 1;
    const startedAt = this.startElapsedTimer(host, multiHint);

    const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
    const payload = {
      board_kind: kind,
      board_code_source: 'tonghuashun',
      strategies,
      include_levels: true,
      role_mode: this.selectedRoleMode(),
    };
    if (codes.length === 1) {
      payload.board_code = codes[0];
      const b = this.activeCatalog().find((x) => String(x.board_code) === String(codes[0]));
      if (b && b.board_name) payload.board_name = b.board_name;
    } else {
      payload.board_codes = codes;
    }
    try {
      const res = await fetchFn(
        `${this.API_BASE_URL}/api/analysis/leader-mid-signals`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
          ...(controller ? { signal: controller.signal } : {}),
        }
      );
      if (seq !== this._querySeq) return;
      const json = await res.json().catch(() => ({}));
      if (seq !== this._querySeq) return;
      if (!res.ok || !json.success) {
        throw new Error(json.message || json.detail || `请求失败(${res.status})`);
      }
      this.lastElapsedMs = performance.now() - startedAt;
      this.lastResult = json.data || {};
      this._tableSelectedCodes.clear();
      this.renderMeta(this.lastResult);
      this.renderTable(this.lastResult);
      this.setRolesCollapsed(true);
      this.updateTableSelectSummary();
      if (this.ws()) this.ws().markModeResultValid('leader_mid');
    } catch (e) {
      if (e && e.name === 'AbortError') return;
      if (seq !== this._querySeq) return;
      console.error(e);
      this.lastElapsedMs = performance.now() - startedAt;
      if (host) {
        host.innerHTML =
          `<p class="lm-empty lm-error">${this.esc(e.message || '查询失败')}` +
          ` <span class="lm-elapsed">耗时 ${this.esc(this.formatElapsed(this.lastElapsedMs))}</span></p>`;
      }
      if (window.CommonUtils) CommonUtils.showToast(e.message || '查询失败', 'error');
    } finally {
      if (seq === this._querySeq) {
        this._queryAbortController = null;
        this.stopElapsedTimer();
        this.running = false;
        if (btn && (!this.ws() || this.ws().mode === 'leader_mid')) {
          btn.disabled = false;
          btn.textContent = '查询命中';
        }
      }
    }
  },

  gatesMap(data) {
    const d = data || this.lastResult || {};
    const b = d.board || {};
    return b.gates_by_code && typeof b.gates_by_code === 'object' ? b.gates_by_code : {};
  },

  hasAnyValidGates(data) {
    const gm = this.gatesMap(data);
    return Object.values(gm).some((g) => g && g.short_state);
  },

  rowHasAllocBoardGate(row, data) {
    const gm = this.gatesMap(data);
    const boards = Array.isArray(row && row.boards) ? row.boards : [];
    for (const b of boards) {
      const code = String((b && b.board_code) || '').trim();
      const g = code ? gm[code] : null;
      if (g && g.short_state === '可配') return true;
    }
    return false;
  },

  gateSummaryChipHtml(board) {
    const gm = board && board.gates_by_code && typeof board.gates_by_code === 'object'
      ? board.gates_by_code
      : {};
    const multi = !!(board && (board.multi_boards || board.all_boards));
    if (!multi && board && board.board_code) {
      const row = gm[board.board_code] || null;
      if (window.BoardGateUI && typeof BoardGateUI.metaInlineHtml === 'function') {
        return `<span class="lm-meta-chip">${BoardGateUI.metaInlineHtml(
          row ? { ...row, board_kind: board.board_kind || 'industry' } : null
        )}</span>`;
      }
      return `<span class="lm-meta-chip">闸门 ${row && row.short_state ? this.esc(row.short_state) : '未评估'}</span>`;
    }
    const sel = Array.isArray(board && board.selected_board_codes) ? board.selected_board_codes : Object.keys(gm);
    let alloc = 0;
    let watch = 0;
    let avoid = 0;
    let none = 0;
    sel.forEach((c) => {
      const st = gm[c] && gm[c].short_state;
      if (st === '可配') alloc += 1;
      else if (st === '观望') watch += 1;
      else if (st === '回避') avoid += 1;
      else none += 1;
    });
    if (alloc + watch + avoid === 0) {
      return '<span class="lm-meta-chip lm-meta-chip--muted">闸门：当日未评估</span>';
    }
    return `<span class="lm-meta-chip">闸门：可配 <b>${alloc}</b> / 观望 <b>${watch}</b> / 回避 <b>${avoid}</b>${none ? ` / 未评估 ${none}` : ''}</span>`;
  },

  renderMeta(data) {
    const meta = document.getElementById('lmBoardMeta');
    if (!meta) return;
    const board = data.board || {};
    const kindLabel = board.board_kind === 'concept' ? '概念' : '行业';
    const multi = !!board.multi_boards || !!board.all_boards;
    const chg = board.board_change_percent_est;
    const chgNum = chg == null || chg === '' ? null : Number(chg);
    const chgText =
      chgNum == null || !Number.isFinite(chgNum)
        ? '--'
        : `${chgNum > 0 ? '+' : ''}${chgNum.toFixed(2)}%`;
    const chgCls =
      chgNum == null || !Number.isFinite(chgNum)
        ? ''
        : chgNum > 0
          ? 'lm-up'
          : chgNum < 0
            ? 'lm-down'
            : '';
    const boardScope = multi
      ? `${kindLabel} · ${board.board_count != null ? board.board_count : '--'} 板`
      : `${kindLabel} ${board.board_code || ''}`.trim();
    const elapsedText =
      this.lastElapsedMs != null
        ? `<span class="lm-meta-chip lm-elapsed">耗时 ${this.esc(this.formatElapsed(this.lastElapsedMs))}</span>`
        : '';
    const chgChip = multi
      ? ''
      : `<span class="lm-meta-chip">板涨跌估 <b class="${chgCls}">${this.esc(chgText)}</b></span>`;
    const winDates = Array.isArray(board.window_dates) ? board.window_dates : [];
    const modeChip =
      board.role_mode === 'recent_5d'
        ? `<span class="lm-meta-chip">近5日主线${winDates.length ? ` <b>${this.esc(winDates[0])}~${this.esc(winDates[winDates.length - 1])}</b>` : ''}</span>`
        : '';
    const gateChip = this.gateSummaryChipHtml(board);
    meta.innerHTML = `
      <div class="lm-meta-line">
        <strong class="lm-meta-board">${this.esc(board.board_name || '--')}</strong>
        <span class="lm-meta-chip lm-meta-chip--muted">${this.esc(boardScope)}</span>
        ${modeChip}
        ${chgChip}
        ${gateChip}
        <span class="lm-meta-chip">龙头 <b>${data.leader_count != null ? data.leader_count : 0}</b> / 中军 <b>${data.mid_count != null ? data.mid_count : 0}</b></span>
        <span class="lm-meta-chip">去重 <b>${data.role_count != null ? data.role_count : 0}</b> 只</span>
        ${elapsedText}
        <span class="lm-meta-chip lm-meta-chip--muted">${this.esc(data.asof || '')}</span>
      </div>`;
  },

  activeStrategies(data) {
    const allowed = ['gms', 'urt', 'sbbr', 'rpe'];
    const raw = data && Array.isArray(data.strategies) ? data.strategies : null;
    if (!raw || !raw.length) return allowed;
    const norm = raw.map((x) => String(x || '').trim().toLowerCase()).filter((x) => allowed.includes(x));
    return norm.length ? norm : allowed;
  },

  rowByCode(code) {
    const c = String(code || '').trim();
    if (!c || !this.lastResult || !Array.isArray(this.lastResult.items)) return null;
    return this.lastResult.items.find((r) => String(r.code || '').trim() === c) || null;
  },

  bindResultsEvents(host) {
    if (!host || this._resultsEventsBound) return;
    this._resultsEventsBound = true;
    host.addEventListener('change', (e) => {
      const allChk = e.target.closest('#lmTableSelectAll');
      if (allChk) {
        const items = this.hasTableResult() ? this.getFilteredAndSortedItems(this.lastResult.items) : [];
        items.forEach((r) => {
          const c = String(r.code || '').trim();
          if (!c) return;
          if (allChk.checked) this._tableSelectedCodes.add(c);
          else this._tableSelectedCodes.delete(c);
        });
        host.querySelectorAll('.lm-row-chk').forEach((cb) => {
          cb.checked = this._tableSelectedCodes.has(String(cb.value || '').trim());
        });
        this.updateTableSelectSummary();
        return;
      }
      const rowChk = e.target.closest('.lm-row-chk');
      if (rowChk) {
        const c = String(rowChk.value || '').trim();
        if (c) {
          if (rowChk.checked) this._tableSelectedCodes.add(c);
          else this._tableSelectedCodes.delete(c);
        }
        this.syncSelectAllCheckbox(host);
        this.updateTableSelectSummary();
      }
    });
    host.addEventListener('click', (e) => {
      const detailBtn = e.target.closest('.lm-lv-detail-btn');
      if (detailBtn) {
        e.preventDefault();
        e.stopPropagation();
        const row = this.rowByCode(detailBtn.getAttribute('data-code'));
        if (row) this.showLevelPopover(detailBtn, row);
        return;
      }
      const menuToggle = e.target.closest('.lm-action-menu-toggle');
      if (menuToggle) {
        e.preventDefault();
        e.stopPropagation();
        const wrap = menuToggle.closest('.lm-action-menu-wrap');
        const menu = wrap && wrap.querySelector('.lm-action-menu');
        if (!menu) return;
        const willOpen = menu.hidden;
        this.closeActionMenus();
        menu.hidden = !willOpen;
        return;
      }
      const menuItem = e.target.closest('.lm-action-menu-item');
      if (menuItem) {
        e.preventDefault();
        e.stopPropagation();
        const action = menuItem.getAttribute('data-action');
        const row = this.rowByCode(menuItem.getAttribute('data-code'));
        this.closeActionMenus();
        if (!row) return;
        if (action === 'gms_wl') this.addRowToGmsWatchlist(row, menuItem);
        else if (action === 'observe') this.addRowToTradeObserve(row);
        else if (action === 'watchlist') this.addRowToWatchlist(row);
        return;
      }
      const modeBtn = e.target.closest('[data-lm-filter-mode]');
      if (modeBtn) {
        const mode = modeBtn.getAttribute('data-lm-filter-mode') || 'all';
        this._tableFilter.mode = mode;
        if (mode === 'hit' || mode === 'all') {
          this.saveFilterHitPref(mode === 'hit');
        }
        this.refreshTableBodyOnly();
        return;
      }
      const gateChip = e.target.closest('[data-lm-gate-alloc]');
      if (gateChip) {
        if (gateChip.disabled) return;
        this._tableFilter.gateAllocOnly = !this._tableFilter.gateAllocOnly;
        this.saveGateAllocPref(this._tableFilter.gateAllocOnly);
        this.refreshTableBodyOnly();
        return;
      }
      const stratBtn = e.target.closest('[data-lm-filter-strategy]');
      if (stratBtn) {
        const st = stratBtn.getAttribute('data-lm-filter-strategy') || '';
        this._tableFilter.strategy = this._tableFilter.strategy === st ? '' : st;
        this.refreshTableBodyOnly();
        return;
      }
      const sortTh = e.target.closest('[data-lm-sort-key]');
      if (sortTh) {
        const key = sortTh.getAttribute('data-lm-sort-key') || 'default';
        if (this._tableFilter.sortKey === key) {
          if (this._tableFilter.sortDir === 'desc') {
            this._tableFilter.sortDir = 'asc';
          } else {
            this._tableFilter.sortKey = 'default';
            this._tableFilter.sortDir = 'desc';
          }
        } else {
          this._tableFilter.sortKey = key;
          this._tableFilter.sortDir = key === 'nearest_support_dist_pct' ? 'desc' : 'desc';
        }
        this.refreshTableBodyOnly();
      }
    });
    host.addEventListener('input', (e) => {
      const searchInput = e.target.closest('#lmTableSearch');
      if (!searchInput) return;
      this._tableFilter.search = String(searchInput.value || '').trim().toLowerCase();
      this.refreshTableBodyOnly();
    });
  },

  syncSelectAllCheckbox(host) {
    const allChk = (host || document).querySelector('#lmTableSelectAll');
    if (!allChk) return;
    const boxes = [...(host || document).querySelectorAll('.lm-row-chk')];
    allChk.checked = boxes.length > 0 && boxes.every((cb) => cb.checked);
  },

  getFilteredAndSortedItems(items) {
    const f = this._tableFilter;
    const hasGates = this.hasAnyValidGates(this.lastResult);
    let list = (items || []).filter((row) => {
      const hitCount = Number(row.hit_count || 0);
      const role = String(row.board_role || '').toLowerCase();
      if (f.mode === 'hit' && !row.any_hit) return false;
      if (f.mode === 'multi' && hitCount < 2) return false;
      if (f.mode === 'leader' && role !== 'leader') return false;
      if (f.mode === 'mid' && role !== 'mid') return false;
      if (f.gateAllocOnly && hasGates && !this.rowHasAllocBoardGate(row, this.lastResult)) {
        return false;
      }
      if (f.strategy) {
        const cell = row.hits && row.hits[f.strategy];
        if (!cell || !cell.hit) return false;
      }
      if (f.search) {
        const hay = `${row.code || ''} ${row.name || ''} ${row.board_labels || ''}`.toLowerCase();
        if (!hay.includes(f.search)) return false;
      }
      return true;
    });

    const numVal = (v) => {
      if (v == null || v === '') return null;
      const n = Number(v);
      return Number.isFinite(n) ? n : null;
    };
    const cmpNum = (a, b, dir) => {
      const na = numVal(a);
      const nb = numVal(b);
      if (na == null && nb == null) return 0;
      if (na == null) return 1;
      if (nb == null) return -1;
      return dir === 'asc' ? na - nb : nb - na;
    };

    list = list.slice().sort((a, b) => {
      if (f.sortKey === 'change_percent') {
        const d = cmpNum(a.change_percent, b.change_percent, f.sortDir);
        if (d !== 0) return d;
      } else if (f.sortKey === 'hit_count') {
        const d = cmpNum(a.hit_count, b.hit_count, f.sortDir);
        if (d !== 0) return d;
      } else if (f.sortKey === 'board_role_score') {
        const d = cmpNum(a.board_role_score, b.board_role_score, f.sortDir);
        if (d !== 0) return d;
      } else if (f.sortKey === 'nearest_support_dist_pct') {
        const d = cmpNum(a.nearest_support_dist_pct, b.nearest_support_dist_pct, f.sortDir);
        if (d !== 0) return d;
      } else if (f.sortKey === 'nearest_resistance_dist_pct') {
        const d = cmpNum(a.nearest_resistance_dist_pct, b.nearest_resistance_dist_pct, f.sortDir);
        if (d !== 0) return d;
      }
      // 默认排序：命中数降序 → 龙头优先 → 角色分降序 → 代码升序（命中置顶）
      const hc = Number(b.hit_count || 0) - Number(a.hit_count || 0);
      if (hc !== 0) return hc;
      const ra = String(a.board_role || '').toLowerCase() === 'leader' ? 0 : 1;
      const rb = String(b.board_role || '').toLowerCase() === 'leader' ? 0 : 1;
      if (ra !== rb) return ra - rb;
      const sc = cmpNum(a.board_role_score, b.board_role_score, 'desc');
      if (sc !== 0) return sc;
      return String(a.code || '').localeCompare(String(b.code || ''));
    });
    return list;
  },

  levelCellHtml(row, kind, withDetailBtn) {
    const isSup = kind === 'support';
    const val = isSup ? row.nearest_support_val : row.nearest_resistance_val;
    const src = isSup ? row.nearest_support_src : row.nearest_resistance_src;
    const dist = isSup ? row.nearest_support_dist_pct : row.nearest_resistance_dist_pct;
    const detailBtn = withDetailBtn
      ? `<button type="button" class="lm-lv-detail-btn" data-code="${this.escAttr(row.code || '')}" title="查看完整参考价详情（支持键盘 Esc 关闭）">详情</button>`
      : '';
    if (val == null || val === '' || !Number.isFinite(Number(val))) {
      return `<td class="lm-num lm-lv-cell"><span class="lm-muted">--</span>${detailBtn}</td>`;
    }
    const valTxt = Number(val).toFixed(2);
    let distHtml = '';
    if (dist != null && dist !== '' && Number.isFinite(Number(dist))) {
      const d = Number(dist);
      const sign = d > 0 ? '+' : '';
      const nearCls =
        Math.abs(d) <= 3
          ? isSup
            ? ' lm-lv-dist--near-sup'
            : ' lm-lv-dist--near-res'
          : '';
      const nearTag = Math.abs(d) <= 3 ? (isSup ? ' 近支' : ' 临压') : '';
      distHtml = `<span class="lm-lv-dist${nearCls}">(${sign}${d.toFixed(1)}%${nearTag})</span>`;
    }
    const srcCls = src === '共振' ? 'lm-lv-src lm-lv-src--conf' : 'lm-lv-src';
    const srcHtml = src ? `<span class="${srcCls}">${this.esc(src)}</span>` : '';
    return `<td class="lm-num lm-lv-cell"><span class="lm-lv-main"><b>${valTxt}</b>${distHtml}${srcHtml}${detailBtn}</span></td>`;
  },

  showLevelPopover(anchorEl, row) {
    this.closePopover();
    const ref = row.reference_levels && typeof row.reference_levels === 'object' ? row.reference_levels : {};
    const pSrc =
      row.price_source === 'daily_close'
        ? '日K收盘'
        : row.price_source === 'realtime_price'
          ? '实时价'
          : '未知';
    const pTxt =
      row.price_for_distance != null && Number.isFinite(Number(row.price_for_distance))
        ? `${Number(row.price_for_distance).toFixed(2)}（${pSrc}）`
        : '--';
    const fib = ref.fibonacci || {};
    const vp = ref.volume_profile || {};
    const cam = ref.camarilla || {};
    const conf = ref.confluence_zones || {};
    const ap = ref.atr_pivot || {};
    const line = (k, v) =>
      `<div class="lm-popover-row"><span class="lm-popover-k">${this.esc(k)}</span><span>${this.esc(v)}</span></div>`;
    const rows = [
      line('空间基准价', pTxt),
      line('KDE 支撑/压力', `${this.fmtPrice2(row.kde_support)} / ${this.fmtPrice2(row.kde_resistance)}`),
      line('Fib 最近', `${this.fmtPrice2(ref.nearest_fib_support)} / ${this.fmtPrice2(ref.nearest_fib_resistance)}`),
    ];
    if (fib.swing_high != null || fib.swing_low != null) {
      rows.push(
        line(
          'Fib 锚点',
          `高${this.fmtPrice2(fib.swing_high)}${fib.swing_high_date ? `(${fib.swing_high_date})` : ''} / 低${this.fmtPrice2(fib.swing_low)}${fib.swing_low_date ? `(${fib.swing_low_date})` : ''}`
        )
      );
    }
    rows.push(
      line(
        'Camarilla',
        `${this.fmtPrice2(ref.nearest_cam_support ?? cam.nearest_support)} / ${this.fmtPrice2(ref.nearest_cam_resistance ?? cam.nearest_resistance)}`
      )
    );
    if (vp.ok) {
      rows.push(
        line('VP (POC/VAL/VAH)', `${this.fmtPrice2(vp.poc)} / ${this.fmtPrice2(vp.val)} / ${this.fmtPrice2(vp.vah)}`)
      );
    }
    if (conf.ok) {
      rows.push(
        line(
          '共振中心 支/压',
          `${this.fmtPrice2(conf.nearest_support_zone && conf.nearest_support_zone.center)} / ${this.fmtPrice2(conf.nearest_resistance_zone && conf.nearest_resistance_zone.center)}`
        )
      );
    }
    if (ap.atr != null) {
      rows.push(line('ATR 带 (S1/R1)', `ATR=${this.fmtPrice2(ap.atr)} · ${this.fmtPrice2(ap.S1)} / ${this.fmtPrice2(ap.R1)}`));
    }

    const pop = document.createElement('div');
    pop.className = 'lm-popover';
    pop.setAttribute('role', 'dialog');
    pop.innerHTML =
      `<div class="lm-popover-head"><span>${this.esc(row.code)} ${this.esc(row.name || '')} · 参考价详情</span>` +
      `<button type="button" class="lm-popover-close" aria-label="关闭">&times;</button></div>` +
      rows.join('');
    document.body.appendChild(pop);
    this._popoverEl = pop;
    pop.querySelector('.lm-popover-close')?.addEventListener('click', () => this.closePopover());

    const rect = anchorEl.getBoundingClientRect();
    const popRect = pop.getBoundingClientRect();
    const left = Math.min(Math.max(12, rect.left - popRect.width + rect.width), window.innerWidth - popRect.width - 12);
    let top = rect.bottom + 6;
    if (top + popRect.height > window.innerHeight - 12) {
      top = Math.max(12, rect.top - popRect.height - 6);
    }
    pop.style.left = `${left}px`;
    pop.style.top = `${top}px`;
  },

  async addRowToGmsWatchlist(row) {
    if (!window.BoardRolesPanel || typeof BoardRolesPanel.addToGmsStrategyWatchlist !== 'function') {
      this.toast('观察股模块未加载', 'error');
      return;
    }
    try {
      const boards = Array.isArray(row.boards) && row.boards[0] ? row.boards[0] : {};
      const data = await BoardRolesPanel.addToGmsStrategyWatchlist(
        [{ code: row.code, name: row.name, market: 'CN', role: row.board_role }],
        { board_code: boards.board_code || '', board_name: boards.board_name || '' }
      );
      if (!data) return;
      if (data.added > 0) this.toast(`${row.code} 已加入 GMS 策略观察股`, 'success');
      else if (data.skipped > 0) this.toast(`${row.code} 已在 GMS 策略观察股中`, 'info');
      else this.toast(data.message || '加入失败', 'warning');
    } catch (e) {
      this.toast((e && e.message) || '加入 GMS 策略观察股失败', 'error');
    }
  },

  async addRowToTradeObserve(row) {
    const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
    const hits = row.hits || {};
    const hitStrats = ['gms', 'urt', 'sbbr', 'rpe'].filter((s) => hits[s] && hits[s].hit);
    const targets = hitStrats.length ? hitStrats : ['gms'];
    const okList = [];
    const failList = [];
    for (const st of targets) {
      try {
        const res = await fetchFn(`${this.API_BASE_URL}/api/analysis/board-signals/observe`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            strategy: st,
            code: row.code,
            name: row.name || '',
            market: 'CN',
            note: `龙头中军（${row.board_role_label || row.board_role || ''}）${row.board_labels ? ` · ${row.board_labels}` : ''}`,
            snapshot: {
              board_labels: row.board_labels || '',
              board_role: row.board_role || '',
              board_role_score: row.board_role_score,
              change_percent: row.change_percent,
              nearest_support_val: row.nearest_support_val,
              nearest_resistance_val: row.nearest_resistance_val,
            },
          }),
        });
        const json = await res.json().catch(() => ({}));
        if (!res.ok || json.success === false) {
          throw new Error(json.detail || json.message || `HTTP ${res.status}`);
        }
        okList.push(st.toUpperCase());
      } catch (e) {
        failList.push(`${st.toUpperCase()}: ${(e && e.message) || '失败'}`);
      }
    }
    if (okList.length && !failList.length) {
      this.toast(`${row.code} 已加入交易观察（${okList.join('/')}）`, 'success');
    } else if (okList.length) {
      this.toast(`部分成功：已加入 ${okList.join('/')}；失败 ${failList.join('；')}`, 'warning');
    } else {
      this.toast(`加入交易观察失败：${failList.join('；')}`, 'error');
    }
  },

  async addRowToWatchlist(row) {
    const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
    try {
      const res = await fetchFn(`${this.API_BASE_URL}/api/watchlist`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          stock_code: row.code,
          stock_name: row.name || row.code,
          group_name: 'default',
        }),
      });
      const json = await res.json().catch(() => ({}));
      if (!res.ok || json.success === false) {
        const msg = json.detail || json.message || `HTTP ${res.status}`;
        if (/已存在|重复/.test(String(msg))) {
          this.toast(`${row.code} 已在自选股中`, 'info');
          return;
        }
        throw new Error(msg);
      }
      this.toast(`${row.code} 已加入自选股`, 'success');
    } catch (e) {
      this.toast((e && e.message) || '加入自选股失败', 'error');
    }
  },

  buildTableRowsHtml(items, multi, strats) {
    const stList = Array.isArray(strats) && strats.length ? strats : this.activeStrategies(this.lastResult);
    if (!items.length) {
      const cols = 8 + (multi ? 1 : 0) + stList.length;
      return `<tr><td colspan="${cols}" class="lm-empty">当前筛选条件下无匹配股票</td></tr>`;
    }
    return items
      .map((row) => {
        const code = row.code || '';
        const name = row.name || '';
        const checked = this._tableSelectedCodes.has(String(code)) ? ' checked' : '';
        const role = row.board_role_label || row.board_role || '--';
        const roleCls =
          String(row.board_role).toLowerCase() === 'leader'
            ? 'lm-role lm-role--leader'
            : 'lm-role lm-role--mid';
        const roleScore =
          row.board_role_score != null && Number.isFinite(Number(row.board_role_score))
            ? Number(row.board_role_score).toFixed(1)
            : '';
        const appearBadge =
          row.appear_days != null && row.window_days
            ? `<span class="lm-role-score">${Number(row.appear_days)}/${Number(row.window_days)}日</span>`
            : roleScore
              ? `<span class="lm-role-score">${roleScore}</span>`
              : '';
        const roleTitle = row.role_reason || (roleScore ? `综合分 ${roleScore}` : role);
        const chg = row.change_percent;
        const chgText =
          chg == null || chg === ''
            ? '--'
            : `${Number(chg) > 0 ? '+' : ''}${Number(chg).toFixed(2)}%`;
        const chgCls =
          chg == null ? '' : Number(chg) > 0 ? 'lm-up' : Number(chg) < 0 ? 'lm-down' : '';
        const hits = row.hits || {};
        const priceVal = row.price_for_distance ?? row.last_close ?? row.reference_levels?.last_close;
        const priceTxt = this.fmtPrice2(priceVal);
        const priceSrcTip =
          row.price_source === 'daily_close'
            ? '基准：日K收盘价'
            : row.price_source === 'realtime_price'
              ? '基准：实时价'
              : '';
        let gateBadges = '';
        if (multi && window.BoardGateUI && typeof BoardGateUI.stateChip === 'function') {
          const gm = this.gatesMap(this.lastResult);
          const bs = Array.isArray(row.boards) ? row.boards : [];
          const chips = [];
          bs.forEach((b) => {
            const g = gm[String((b && b.board_code) || '').trim()];
            if (g && g.short_state) chips.push(BoardGateUI.stateChip(g.short_state));
          });
          if (chips.length) gateBadges = `<div class="ba-gate-inline">${chips.slice(0, 2).join(' ')}</div>`;
        }
        const boardCell = multi
          ? `<td class="lm-boards" title="${this.escAttr(row.board_labels || '')}"><div>${this.esc(row.board_labels || '--')}</div>${gateBadges}</td>`
          : '';
        const analysisHref = (window.StockTradeLink && window.StockTradeLink.buildHref)
          ? window.StockTradeLink.buildHref(code, name, { tab: 'analysis' })
          : `stock.html?tab=analysis&code=${encodeURIComponent(code)}${name ? `&name=${encodeURIComponent(name)}` : ''}`;
        const hitN = row.hit_count != null ? Number(row.hit_count) : 0;
        const rowCls = hitN >= 2 ? 'lm-row--hit lm-row--multi-hit' : row.any_hit ? 'lm-row--hit' : '';
        const stratCells = stList.map((st) => this.hitCell(hits[st])).join('');
        const actionCell = `<td><div class="lm-action-menu-wrap">
          <button type="button" class="btn btn-secondary btn-sm lm-action-menu-toggle">加入…</button>
          <div class="lm-action-menu" hidden>
            <button type="button" class="lm-action-menu-item" data-action="gms_wl" data-code="${this.escAttr(code)}">GMS 策略观察股</button>
            <button type="button" class="lm-action-menu-item" data-action="observe" data-code="${this.escAttr(code)}">统一交易观察</button>
            <button type="button" class="lm-action-menu-item" data-action="watchlist" data-code="${this.escAttr(code)}">自选股</button>
          </div>
        </div></td>`;
        return `<tr class="${rowCls}">
          <td class="lm-td-chk"><input type="checkbox" class="lm-row-chk" value="${this.escAttr(code)}"${checked}></td>
          <td><a class="ba-stock-code-link" href="${this.escAttr(analysisHref)}" target="_blank" rel="noopener noreferrer" title="打开个股分析">${this.esc(code)}</a>
            <div class="lm-muted">${this.esc(name)}</div></td>
          ${boardCell}
          <td><span class="${roleCls}" title="${this.escAttr(roleTitle)}">${this.esc(role)}${appearBadge}</span></td>
          <td class="lm-num" title="${this.escAttr(priceSrcTip)}">${priceTxt}</td>
          <td class="lm-num ${chgCls}">${this.esc(chgText)}</td>
          ${this.levelCellHtml(row, 'support', false)}
          ${this.levelCellHtml(row, 'resistance', true)}
          ${stratCells}
          <td class="lm-num">${hitN}</td>
          ${actionCell}
        </tr>`;
      })
      .join('');
  },

  refreshTableBodyOnly() {
    const data = this.lastResult;
    const host = document.getElementById('lmResults');
    if (!data || !host) return;
    const items = Array.isArray(data.items) ? data.items : [];
    const multi = !!(data.board && (data.board.multi_boards || data.board.all_boards));
    const strats = this.activeStrategies(data);
    const filtered = this.getFilteredAndSortedItems(items);
    const tbody = host.querySelector('#lmTableBody');
    if (tbody) {
      tbody.innerHTML = this.buildTableRowsHtml(filtered, multi, strats);
    }
    this.syncSelectAllCheckbox(host);
    const countEl = host.querySelector('#lmFilterResultCount');
    if (countEl) {
      countEl.textContent = `显示 ${filtered.length} / ${items.length} 只`;
    }
    const f = this._tableFilter;
    host.querySelectorAll('[data-lm-filter-mode]').forEach((el) => {
      el.classList.toggle('active', el.getAttribute('data-lm-filter-mode') === f.mode);
    });
    host.querySelectorAll('[data-lm-filter-strategy]').forEach((el) => {
      el.classList.toggle('active', el.getAttribute('data-lm-filter-strategy') === f.strategy);
    });
    const gateBtn = host.querySelector('[data-lm-gate-alloc]');
    if (gateBtn) {
      gateBtn.classList.toggle('active', !!f.gateAllocOnly && !gateBtn.disabled);
    }
    host.querySelectorAll('[data-lm-sort-key]').forEach((th) => {
      const k = th.getAttribute('data-lm-sort-key');
      const arrow = th.querySelector('.lm-sort-arrow');
      if (arrow) {
        arrow.textContent = f.sortKey === k ? (f.sortDir === 'asc' ? '▲' : '▼') : '⇅';
      }
      th.classList.toggle('lm-sorted', f.sortKey === k);
    });
  },

  renderTable(data) {
    const host = document.getElementById('lmResults');
    if (!host) return;
    this.bindResultsEvents(host);
    const items = Array.isArray(data.items) ? data.items : [];
    const multi = !!(data.board && (data.board.multi_boards || data.board.all_boards));
    const strats = this.activeStrategies(data);
    if (this._tableFilter.strategy && !strats.includes(this._tableFilter.strategy)) {
      this._tableFilter.strategy = '';
    }
    const errors = data.errors || {};
    const errKeys = Object.keys(errors);
    let errHtml = '';
    if (errKeys.length) {
      errHtml =
        '<div class="lm-errors">' +
        errKeys
          .map((k) => `<div>${this.esc(k.toUpperCase())}: ${this.esc(errors[k])}</div>`)
          .join('') +
        '</div>';
    }
    if (!items.length) {
      host.innerHTML =
        errHtml + '<p class="lm-empty">所选板块暂无龙头/中军标签，或角色识别为空</p>';
      return;
    }

    const totalN = items.length;
    const hitN = items.filter((r) => !!r.any_hit).length;
    const multiHitN = items.filter((r) => Number(r.hit_count || 0) >= 2).length;
    const leaderN = items.filter((r) => String(r.board_role || '').toLowerCase() === 'leader').length;
    const midN = totalN - leaderN;
    const f = this._tableFilter;
    const filtered = this.getFilteredAndSortedItems(items);
    const rows = this.buildTableRowsHtml(filtered, multi, strats);

    const chip = (mode, label, n) =>
      `<button type="button" class="lm-filter-chip${f.mode === mode ? ' active' : ''}" data-lm-filter-mode="${mode}">${label}<span class="lm-filter-cnt">${n}</span></button>`;
    const stratChip = (st) => {
      const n = items.filter((r) => r.hits && r.hits[st] && r.hits[st].hit).length;
      return `<button type="button" class="lm-filter-chip lm-filter-chip--strat${f.strategy === st ? ' active' : ''}" data-lm-filter-strategy="${st}">${st.toUpperCase()}<span class="lm-filter-cnt">${n}</span></button>`;
    };
    const hasGates = this.hasAnyValidGates(data);
    const allocN = hasGates ? items.filter((r) => this.rowHasAllocBoardGate(r, data)).length : 0;
    const gateFilterChip = hasGates
      ? `<button type="button" class="lm-filter-chip${f.gateAllocOnly ? ' active' : ''}" data-lm-gate-alloc="1" title="仅保留所属任一已选板短线闸门为「可配」的股票">仅可配板<span class="lm-filter-cnt">${allocN}</span></button>`
      : `<button type="button" class="lm-filter-chip" data-lm-gate-alloc="1" disabled title="当日板级闸门未评估">仅可配板(未评估)</button>`;
    const filterBar = `<div class="lm-filter-bar">
      <div class="lm-filter-chips">
        ${chip('all', '全部', totalN)}
        ${chip('hit', '仅看命中', hitN)}
        ${chip('multi', '共振≥2', multiHitN)}
        ${chip('leader', '仅龙头', leaderN)}
        ${chip('mid', '仅中军', midN)}
        ${gateFilterChip}
        <span class="lm-filter-sep"></span>
        ${strats.map((st) => stratChip(st)).join('')}
      </div>
      <div class="lm-filter-right">
        <input type="search" id="lmTableSearch" class="lm-filter-search" placeholder="筛选代码 / 名称 / 板块…" value="${this.escAttr(f.search)}">
        <span id="lmFilterResultCount" class="lm-filter-summary">显示 ${filtered.length} / ${totalN} 只</span>
      </div>
    </div>`;

    const sortArrow = (k) =>
      `<span class="lm-sort-arrow">${f.sortKey === k ? (f.sortDir === 'asc' ? '▲' : '▼') : '⇅'}</span>`;
    const boardTh = multi ? '<th>所属板块</th>' : '';
    const stratThs = strats.map((st) => `<th class="lm-th-mark">${st.toUpperCase()}</th>`).join('');
    host.innerHTML =
      errHtml +
      filterBar +
      `<div class="lm-table-wrap"><table class="lm-table">
      <thead><tr>
        <th class="lm-th-chk"><input type="checkbox" id="lmTableSelectAll" title="全选当前列表"></th>
        <th>股票</th>${boardTh}
        <th class="lm-sortable-th${f.sortKey === 'board_role_score' ? ' lm-sorted' : ''}" data-lm-sort-key="board_role_score" title="点击按角色综合分排序">角色 ${sortArrow('board_role_score')}</th>
        <th class="lm-th-num">参考价</th>
        <th class="lm-th-num lm-sortable-th${f.sortKey === 'change_percent' ? ' lm-sorted' : ''}" data-lm-sort-key="change_percent" title="点击按涨跌幅排序">涨跌幅 ${sortArrow('change_percent')}</th>
        <th class="lm-th-num lm-sortable-th${f.sortKey === 'nearest_support_dist_pct' ? ' lm-sorted' : ''}" data-lm-sort-key="nearest_support_dist_pct" title="优先共振支撑，否则 KDE 支撑；点击按距支撑空间%排序">最近支撑 ${sortArrow('nearest_support_dist_pct')}</th>
        <th class="lm-th-num lm-sortable-th${f.sortKey === 'nearest_resistance_dist_pct' ? ' lm-sorted' : ''}" data-lm-sort-key="nearest_resistance_dist_pct" title="优先共振压力，否则 KDE 压力；点击按距压力空间%排序">最近压力 ${sortArrow('nearest_resistance_dist_pct')}</th>
        ${stratThs}
        <th class="lm-th-num lm-sortable-th${f.sortKey === 'hit_count' ? ' lm-sorted' : ''}" data-lm-sort-key="hit_count" title="点击按命中策略数排序">命中 ${sortArrow('hit_count')}</th>
        <th>操作</th>
      </tr></thead>
      <tbody id="lmTableBody">${rows}</tbody>
    </table></div>`;
    this.syncSelectAllCheckbox(host);
  },

  fmtPrice2(v) {
    if (v == null || v === '' || isNaN(Number(v))) return '--';
    return Number(v).toFixed(2);
  },

  refLevelsCell(ref) {
    const fibS = this.fmtPrice2(ref.nearest_fib_support);
    const fibR = this.fmtPrice2(ref.nearest_fib_resistance);
    const camS = this.fmtPrice2(
      ref.nearest_cam_support ?? ref.camarilla?.nearest_support
    );
    const camR = this.fmtPrice2(
      ref.nearest_cam_resistance ?? ref.camarilla?.nearest_resistance
    );
    const vp = ref.volume_profile && typeof ref.volume_profile === 'object' ? ref.volume_profile : {};
    const vpS = this.fmtPrice2(ref.nearest_vp_support ?? vp.nearest_support ?? vp.val);
    const vpR = this.fmtPrice2(ref.nearest_vp_resistance ?? vp.nearest_resistance ?? vp.vah);
    const conf = ref.confluence_zones && typeof ref.confluence_zones === 'object' ? ref.confluence_zones : {};
    const confS = this.fmtPrice2(
      ref.nearest_confluence_support ?? conf.nearest_support_zone?.center
    );
    const confR = this.fmtPrice2(
      ref.nearest_confluence_resistance ?? conf.nearest_resistance_zone?.center
    );
    const row = (k, s, r) =>
      `<div class="lm-ref-row"><span class="lm-ref-k">${k}</span><span class="lm-ref-v"><span class="lm-ref-s">${s}</span><span class="lm-ref-sep">/</span><span class="lm-ref-r">${r}</span></span></div>`;
    return `<div class="lm-ref-grid" aria-label="参考价 Fib/Cam/VP/合">${row('Fib', fibS, fibR)}${row('Cam', camS, camR)}${row('VP', vpS, vpR)}${row('合', confS, confR)}</div>`;
  },

  refHoverTip(ref, row) {
    const lines = [];
    if (row && row.last_close != null) {
      lines.push(`收盘价: ${this.fmtPrice2(row.last_close)}`);
    }
    if (row && (row.kde_support != null || row.kde_resistance != null)) {
      lines.push(
        `KDE: 支撑=${this.fmtPrice2(row.kde_support)} / 压力=${this.fmtPrice2(row.kde_resistance)}`
      );
    }
    const fib = ref && ref.fibonacci;
    if (fib && (fib.swing_high != null || fib.swing_low != null)) {
      const hi = `${this.fmtPrice2(fib.swing_high)}${fib.swing_high_date ? `（${fib.swing_high_date}）` : ''}`;
      const lo = `${this.fmtPrice2(fib.swing_low)}${fib.swing_low_date ? `（${fib.swing_low_date}）` : ''}`;
      lines.push(`Fib锚点: 高 ${hi} / 低 ${lo}`);
    }
    if (ref) {
      lines.push(
        `Fib最近: ${this.fmtPrice2(ref.nearest_fib_support)} / ${this.fmtPrice2(ref.nearest_fib_resistance)}`
      );
      lines.push(
        `Cam最近: ${this.fmtPrice2(ref.nearest_cam_support ?? ref.camarilla?.nearest_support)} / ${this.fmtPrice2(ref.nearest_cam_resistance ?? ref.camarilla?.nearest_resistance)}`
      );
      const vp = ref.volume_profile || {};
      if (vp.ok) {
        lines.push(
          `VP: POC=${this.fmtPrice2(vp.poc)} VAL=${this.fmtPrice2(vp.val)} VAH=${this.fmtPrice2(vp.vah)}`
        );
      }
      const conf = ref.confluence_zones || {};
      if (conf.ok) {
        const zs = conf.nearest_support_zone;
        const zr = conf.nearest_resistance_zone;
        lines.push(
          `共振: 支撑=${this.fmtPrice2(zs && zs.center)} / 压力=${this.fmtPrice2(zr && zr.center)}`
        );
      }
      const ap = ref.atr_pivot || {};
      if (ap.atr != null) {
        lines.push(`ATR带: ATR=${this.fmtPrice2(ap.atr)} R1=${this.fmtPrice2(ap.R1)} S1=${this.fmtPrice2(ap.S1)}`);
      }
    }
    return lines.join('\n') || '暂无参考价';
  },

  hitCell(cell) {
    const c = cell && typeof cell === 'object' ? cell : {};
    if (c.hit) {
      const label = String(c.label || '命中').trim() || '命中';
      const isPlain = label === '命中';
      const inner = isPlain
        ? `<span class="lm-hit-main">命中</span>`
        : `<span class="lm-hit-main">命中</span><span class="lm-hit-note">${this.esc(label)}</span>`;
      return `<td class="lm-hit-cell"><span class="lm-hit lm-hit--yes" title="${this.escAttr(label)}">${inner}</span></td>`;
    }
    return '<td class="lm-hit-cell"><span class="lm-hit lm-hit--no">--</span></td>';
  },

  /** ---------- Excel 导出（业界扁平明细 + 板块汇总 + 字段说明） ---------- */

  toast(msg, type) {
    if (window.CommonUtils) CommonUtils.showToast(msg, type || 'info');
    else if (type === 'error' || type === 'warning') alert(msg);
  },

  fmtPctNum(v) {
    if (v == null || v === '' || !Number.isFinite(Number(v))) return '';
    return Math.round(Number(v) * 100) / 100;
  },

  fmtPctText(v) {
    if (v == null || v === '' || !Number.isFinite(Number(v))) return '';
    const n = Number(v);
    const sign = n > 0 ? '+' : '';
    return `${sign}${n.toFixed(2)}%`;
  },

  hitLabel(cell) {
    const c = cell && typeof cell === 'object' ? cell : {};
    if (c.hit) return c.label || '命中';
    return '';
  },

  /** 从角色面板缓存构建明细行 */
  buildRowsFromRolesPanel() {
    if (!window.BoardRolesPanel || typeof BoardRolesPanel.getLastRolesPayloads !== 'function') {
      return { rows: [], boards: [], kindLabel: this.boardKind === 'concept' ? '概念' : '行业' };
    }
    const hostId = this.ws() ? 'baRolesHost' : 'lmRolesHost';
    const { payloads } = BoardRolesPanel.getLastRolesPayloads(hostId);
    const kindLabel = this.activeKind() === 'concept' ? '概念' : '行业';
    const rows = [];
    const boards = [];
    (payloads || []).forEach((data) => {
      const boardCode = String(data.board_code || '').trim();
      const boardName = String(data.board_name || boardCode).trim();
      const boardChg = data.board_change_percent_est;
      const leaders = Array.isArray(data.leaders)
        ? data.leaders
        : data.leader
          ? [data.leader]
          : [];
      const mids = Array.isArray(data.mids) ? data.mids : data.mid ? [data.mid] : [];
      boards.push({
        board_code: boardCode,
        board_name: boardName,
        board_change_percent_est: boardChg,
        leader_count: leaders.length,
        mid_count: mids.length,
        stock_count: leaders.length + mids.length,
      });
      const pushStock = (s, role, roleLabel) => {
        const code = String(s.code || s.stock_code || '').trim();
        if (!code) return;
        rows.push({
          board_kind: kindLabel,
          board_code: boardCode,
          board_name: boardName,
          board_change_percent_est: boardChg,
          board_role: role,
          board_role_label: roleLabel,
          code,
          name: s.name || s.stock_name || '',
          change_percent: s.change_percent,
          role_reason: s.role_reason || '',
          board_role_score: s.role_score != null ? s.role_score : s.board_role_score,
          any_hit: false,
          hit_count: '',
          hits: {},
        });
      };
      leaders.forEach((s) => pushStock(s, 'leader', '龙头'));
      mids.forEach((s) => pushStock(s, 'mid', '中军'));
    });
    return { rows, boards, kindLabel };
  },

  /** 从「查询命中」结果构建明细行（含策略命中，按规范单板聚合汇总） */
  buildRowsFromHitResult() {
    const data = this.lastResult;
    if (!data || !Array.isArray(data.items) || !data.items.length) {
      return null;
    }
    const board = data.board || {};
    const kindLabel = board.board_kind === 'concept' ? '概念' : '行业';
    const multi = !!(board.multi_boards || board.all_boards);
    const estMap =
      board.board_change_percent_est_map && typeof board.board_change_percent_est_map === 'object'
        ? board.board_change_percent_est_map
        : {};
    const rows = data.items.map((row) => {
      const hits = row.hits || {};
      const rBoards = Array.isArray(row.boards) ? row.boards : [];
      const bCodes = rBoards.map((x) => String(x.board_code || '').trim()).filter(Boolean);
      return {
        board_kind: kindLabel,
        board_code: multi
          ? bCodes.join('、')
          : String(board.board_code || row.board_code || '').trim(),
        board_name: multi
          ? String(row.board_labels || row.board_name || '').trim()
          : String(board.board_name || row.board_name || '').trim(),
        board_count: rBoards.length || 1,
        board_change_percent_est: multi
          ? (bCodes.length === 1 ? estMap[bCodes[0]] : null)
          : board.board_change_percent_est,
        board_role: row.board_role,
        board_role_label: row.board_role_label || row.board_role || '',
        code: String(row.code || '').trim(),
        name: row.name || '',
        change_percent: row.change_percent,
        price_for_distance: row.price_for_distance ?? row.last_close,
        price_source: row.price_source || '',
        last_close: row.last_close,
        kde_support: row.kde_support,
        kde_resistance: row.kde_resistance,
        nearest_support_val: row.nearest_support_val,
        nearest_support_src: row.nearest_support_src || '',
        nearest_support_dist_pct: row.nearest_support_dist_pct,
        nearest_resistance_val: row.nearest_resistance_val,
        nearest_resistance_src: row.nearest_resistance_src || '',
        nearest_resistance_dist_pct: row.nearest_resistance_dist_pct,
        role_reason: row.role_reason || '',
        board_role_score: row.board_role_score,
        any_hit: !!row.any_hit,
        hit_count: row.hit_count != null ? row.hit_count : 0,
        hits,
        asof: data.asof || '',
      };
    });

    // 按规范单板聚合汇总（修复多板拼接键失真）
    const boardMap = new Map();
    data.items.forEach((row) => {
      const rBoards = Array.isArray(row.boards) && row.boards.length
        ? row.boards
        : [
            {
              board_code: String(board.board_code || '').trim(),
              board_name: String(board.board_name || board.board_code || '').trim(),
              board_role: row.board_role,
            },
          ];
      rBoards.forEach((rb) => {
        const bc = String(rb.board_code || '').trim();
        const bn = String(rb.board_name || bc).trim();
        const key = bc || bn;
        if (!boardMap.has(key)) {
          const est =
            estMap[bc] != null
              ? estMap[bc]
              : !multi
                ? board.board_change_percent_est
                : null;
          boardMap.set(key, {
            board_code: bc,
            board_name: bn,
            board_change_percent_est: est,
            leader_count: 0,
            mid_count: 0,
            stock_count: 0,
            hit_stock_count: 0,
          });
        }
        const agg = boardMap.get(key);
        agg.stock_count += 1;
        const role = String(rb.board_role || row.board_role || '').toLowerCase();
        if (role === 'leader') agg.leader_count += 1;
        else agg.mid_count += 1;
        if (row.any_hit) agg.hit_stock_count += 1;
      });
    });

    return {
      rows,
      boards: Array.from(boardMap.values()),
      kindLabel,
      withHits: true,
      asof: data.asof || '',
      meta: {
        leader_count: data.leader_count,
        mid_count: data.mid_count,
        role_count: data.role_count,
        board_name: board.board_name,
        board_count: board.board_count,
      },
    };
  },

  sortExportRows(rows) {
    return rows.slice().sort((a, b) => {
      const bn = String(a.board_name || '').localeCompare(String(b.board_name || ''), 'zh');
      if (bn !== 0) return bn;
      const ra = String(a.board_role).toLowerCase() === 'leader' ? 0 : 1;
      const rb = String(b.board_role).toLowerCase() === 'leader' ? 0 : 1;
      if (ra !== rb) return ra - rb;
      const ca = Number(a.change_percent);
      const cb = Number(b.change_percent);
      const na = Number.isFinite(ca) ? ca : -Infinity;
      const nb = Number.isFinite(cb) ? cb : -Infinity;
      if (nb !== na) return nb - na;
      return String(a.code || '').localeCompare(String(b.code || ''));
    });
  },

  setSheetCols(ws, widths) {
    ws['!cols'] = widths.map((w) => ({ wch: w }));
  },

  freezeHeader(ws) {
    ws['!views'] = [{ state: 'frozen', ySplit: 1, topLeftCell: 'A2', activePane: 'bottomLeft', workbookViewId: 0 }];
  },

  async exportExcel() {
    let pack = this.buildRowsFromHitResult();
    let source = 'hit';
    if (!pack || !pack.rows.length) {
      pack = this.buildRowsFromRolesPanel();
      source = 'roles';
    }
    if (!pack.rows.length) {
      this.toast('暂无可导出的龙头/中军，请先选择板块加载角色，或点击「查询命中」', 'warning');
      return;
    }

    const btn = document.getElementById('bwExportExcelBtn') || document.getElementById('lmExportExcelBtn');
    const prevText = btn ? btn.textContent : '';
    if (btn) {
      btn.disabled = true;
      btn.textContent = '导出中…';
    }

    try {
      if (typeof window.ensureSheetJsLoaded === 'function') {
        await window.ensureSheetJsLoaded();
      }
      if (typeof XLSX === 'undefined') {
        throw new Error('Excel 组件未加载，请刷新页面后重试');
      }

      const rows = this.sortExportRows(pack.rows);
      const withHits = !!pack.withHits;
      const kindLabel = pack.kindLabel || (this.activeKind() === 'concept' ? '概念' : '行业');
      const today = new Date();
      const dateStr = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`;
      const timeStr = `${String(today.getHours()).padStart(2, '0')}${String(today.getMinutes()).padStart(2, '0')}`;

      const leaderN = rows.filter((r) => String(r.board_role).toLowerCase() === 'leader').length;
      const midN = rows.length - leaderN;
      const boardN = pack.boards.length;

      // ---- Sheet1: 概览 ----
      const overview = [
        ['龙头中军导出报告'],
        [],
        ['导出时间', `${dateStr} ${String(today.getHours()).padStart(2, '0')}:${String(today.getMinutes()).padStart(2, '0')}`],
        ['板块类型', kindLabel === '概念' ? '概念板块' : '行业板块'],
        ['数据来源', source === 'hit' ? '查询命中结果（含策略命中）' : '短线角色面板（龙头/中军）'],
        ['基准日', pack.asof || ''],
        ['板块数', boardN],
        ['股票数（去重前明细行）', rows.length],
        ['其中龙头', leaderN],
        ['其中中军', midN],
        [],
        ['说明', '「明细」按板块→角色（龙头优先）→涨跌幅降序排列；「板块汇总」按板块汇总龙头/中军数量。'],
      ];
      const wsOverview = XLSX.utils.aoa_to_sheet(overview);
      this.setSheetCols(wsOverview, [18, 48]);

      // ---- Sheet2: 明细 ----
      const round2 = (v) =>
        v != null && v !== '' && Number.isFinite(Number(v))
          ? Math.round(Number(v) * 100) / 100
          : '';
      const detailHeaders = withHits
        ? [
            '序号',
            '板块类型',
            '板块名称',
            '板块代码',
            '所属板块数',
            '角色',
            '角色综合分',
            '股票代码',
            '股票名称',
            '涨跌幅(%)',
            '参考价格',
            '最近支撑',
            '支撑来源',
            '距支撑(%)',
            '最近压力',
            '压力来源',
            '距压力(%)',
            'GMS',
            'URT',
            'SBBR',
            'RPE',
            '命中数',
            '角色说明',
          ]
        : [
            '序号',
            '板块类型',
            '板块名称',
            '板块代码',
            '角色',
            '股票代码',
            '股票名称',
            '涨跌幅(%)',
            '板涨跌估(%)',
            '角色说明',
          ];
      const detailAoa = [detailHeaders];
      rows.forEach((r, idx) => {
        const codeCell = '\u2060' + String(r.code || '');
        if (withHits) {
          const hits = r.hits || {};
          detailAoa.push([
            idx + 1,
            r.board_kind || kindLabel,
            r.board_name || '',
            r.board_code || '',
            r.board_count || 1,
            r.board_role_label || (String(r.board_role).toLowerCase() === 'leader' ? '龙头' : '中军'),
            round2(r.board_role_score),
            codeCell,
            r.name || '',
            this.fmtPctNum(r.change_percent),
            round2(r.price_for_distance ?? r.last_close),
            round2(r.nearest_support_val ?? r.kde_support),
            r.nearest_support_src || '',
            this.fmtPctNum(r.nearest_support_dist_pct),
            round2(r.nearest_resistance_val ?? r.kde_resistance),
            r.nearest_resistance_src || '',
            this.fmtPctNum(r.nearest_resistance_dist_pct),
            this.hitLabel(hits.gms),
            this.hitLabel(hits.urt),
            this.hitLabel(hits.sbbr),
            this.hitLabel(hits.rpe),
            r.hit_count !== '' && r.hit_count != null ? r.hit_count : 0,
            r.role_reason || '',
          ]);
        } else {
          detailAoa.push([
            idx + 1,
            r.board_kind || kindLabel,
            r.board_name || '',
            r.board_code || '',
            r.board_role_label || (String(r.board_role).toLowerCase() === 'leader' ? '龙头' : '中军'),
            codeCell,
            r.name || '',
            this.fmtPctNum(r.change_percent),
            this.fmtPctNum(r.board_change_percent_est),
            r.role_reason || '',
          ]);
        }
      });
      const wsDetail = XLSX.utils.aoa_to_sheet(detailAoa);
      this.freezeHeader(wsDetail);
      this.setSheetCols(
        wsDetail,
        withHits
          ? [6, 10, 18, 12, 10, 8, 10, 12, 12, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 8, 28]
          : [6, 10, 18, 12, 8, 12, 12, 10, 12, 28]
      );

      // ---- Sheet3: 板块汇总 ----
      const sumHeaders = withHits
        ? ['序号', '板块名称', '板块代码', '龙头数', '中军数', '合计', '命中策略股数', '板涨跌估(%)']
        : ['序号', '板块名称', '板块代码', '龙头数', '中军数', '合计', '板涨跌估(%)'];
      const sumAoa = [sumHeaders];
      const boardsSorted = (pack.boards || []).slice().sort((a, b) =>
        String(a.board_name || '').localeCompare(String(b.board_name || ''), 'zh')
      );
      boardsSorted.forEach((b, idx) => {
        if (withHits) {
          sumAoa.push([
            idx + 1,
            b.board_name || '',
            b.board_code || '',
            b.leader_count || 0,
            b.mid_count || 0,
            b.stock_count || 0,
            b.hit_stock_count || 0,
            this.fmtPctNum(b.board_change_percent_est),
          ]);
        } else {
          sumAoa.push([
            idx + 1,
            b.board_name || '',
            b.board_code || '',
            b.leader_count || 0,
            b.mid_count || 0,
            b.stock_count || 0,
            this.fmtPctNum(b.board_change_percent_est),
          ]);
        }
      });
      // 合计行
      const totL = boardsSorted.reduce((s, b) => s + (b.leader_count || 0), 0);
      const totM = boardsSorted.reduce((s, b) => s + (b.mid_count || 0), 0);
      const totH = boardsSorted.reduce((s, b) => s + (b.hit_stock_count || 0), 0);
      if (withHits) {
        sumAoa.push(['合计', '', '', totL, totM, totL + totM, totH, '']);
      } else {
        sumAoa.push(['合计', '', '', totL, totM, totL + totM, '']);
      }
      const wsSum = XLSX.utils.aoa_to_sheet(sumAoa);
      this.freezeHeader(wsSum);
      this.setSheetCols(wsSum, withHits ? [6, 20, 14, 8, 8, 8, 12, 12] : [6, 20, 14, 8, 8, 8, 12]);

      // ---- Sheet4: 字段说明 ----
      const legend = [
        ['字段名', '说明'],
        ['板块类型', '行业板块或概念板块'],
        ['板块名称 / 板块代码', '同花顺口径板块标识'],
        ['角色', '龙头=板块短线领涨核心；中军=板块核心跟涨力量'],
        ['股票代码', 'A 股六位代码（文本格式，保留前导零）'],
        ['涨跌幅(%)', '相对前收盘涨跌幅，数值列便于筛选排序'],
        ['板涨跌估(%)', '板块强度估算（成分涨跌加权近似）'],
        ['收盘价 / KDE支撑 / KDE压力', '仅「查询命中」导出时提供；结构位与分析页同口径'],
        ['最近支撑/压力与距(%)', '优先取共振中心，无则取 KDE；分母统一为参考价格（日K收盘优先，无则实时价）'],
        ['板块汇总口径', '多板查询命中时按规范单板逐一聚合，不再使用拼接板块名'],
        ['GMS / URT / SBBR / RPE', '仅「查询命中」导出时提供；空=未命中，有文案=命中标签'],
        ['命中数', '上述四策略命中个数合计'],
        ['角色说明', '角色识别原因摘要（若有）'],
        ['排列规则', '明细按：板块名称 → 角色（龙头优先）→ 涨跌幅降序 → 代码'],
      ];
      const wsLegend = XLSX.utils.aoa_to_sheet(legend);
      this.freezeHeader(wsLegend);
      this.setSheetCols(wsLegend, [22, 56]);

      const wb = XLSX.utils.book_new();
      XLSX.utils.book_append_sheet(wb, wsOverview, '概览');
      XLSX.utils.book_append_sheet(wb, wsDetail, '明细');
      XLSX.utils.book_append_sheet(wb, wsSum, '板块汇总');
      XLSX.utils.book_append_sheet(wb, wsLegend, '字段说明');

      const kindTag = kindLabel === '概念' ? '概念' : '行业';
      const filename = `龙头中军_${kindTag}_${dateStr}_${timeStr}.xlsx`;
      XLSX.writeFile(wb, filename);
      this.toast(
        `已导出 ${rows.length} 条明细 / ${boardN} 个板块（${source === 'hit' ? '含策略命中' : '角色列表'}）`,
        'success'
      );
    } catch (e) {
      console.error(e);
      this.toast((e && e.message) || '导出失败', 'error');
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = prevText || '导出 Excel';
      }
    }
  },

  esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  },

  escAttr(s) {
    return this.esc(s).replace(/'/g, '&#39;');
  },
};

window.LeaderMidAnalysis = LeaderMidAnalysis;
