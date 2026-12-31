/**
 * 分析频道 · 板块优先多策略工作台（板块多选，交互对齐龙头中军）
 */
const BoardAnalysis = {
  API_BASE_URL: typeof API_BASE_URL !== 'undefined' ? API_BASE_URL : '',
  /** 板块分析「GMS 命中」最低总分（与后端 BOARD_GMS_HIT_MIN_SCORE 对齐） */
  GMS_HIT_MIN_SCORE: 70,
  boardKind: 'industry',
  industryCatalog: [],
  conceptCatalog: [],
  /** @type {string[]} */
  selectedBoardCodes: [],
  lastResult: null,
  running: false,
  catalogsLoaded: false,
  _pickerDraft: new Set(),
  _pickerStrongOnly: false,
  _analysisAbortController: null,
  _analysisSeq: 0,
  _elapsedTimer: null,
  lastElapsedMs: null,
  _searchDebounceTimer: null,
  _sortedCatalogCache: { industry: null, concept: null },
  _activeResultTab: 'resonance',
  _resultFilter: {
    mode: 'all', // all | multi | roles
    gateAllocOnly: false,
    search: '',
    sortKey: 'default', // default | hit_count | last_close | score | nearest_support_dist_pct
    sortDir: 'desc',
  },
  _resultsEventsBound: false,
  _resultSelectedCodes: new Set(),
  _rolesCollapsed: false,
  _popoverEl: null,
  _initialized: false,

  ws() {
    return typeof BoardWorkspace !== 'undefined' ? BoardWorkspace : null;
  },

  syncFromWorkspace() {
    const w = this.ws();
    if (!w) return;
    this.boardKind = w.boardKind;
    this.industryCatalog = w.industryCatalog;
    this.conceptCatalog = w.conceptCatalog;
    this.selectedBoardCodes = w.selectedBoardCodes.slice();
    this.catalogsLoaded = w.catalogsLoaded;
  },

  runBtnEl() {
    return document.getElementById('bwRunBtn') || document.getElementById('baRunBtn');
  },

  tradeBtnEl() {
    return document.getElementById('bwTradeAnalysisBtn') || document.getElementById('baTradeAnalysisBtn');
  },

  summaryEl() {
    return document.getElementById('bwRoleSelectSummary') || document.getElementById('baRoleSelectSummary');
  },

  exportPdfBtnEl() {
    return document.getElementById('bwExportPdfBtn') || document.getElementById('baExportPdfBtn');
  },

  exportExcelBtnEl() {
    return document.getElementById('bwExportExcelBtn') || document.getElementById('baExportExcelBtn');
  },

  loadStrategyPrefs() {
    try {
      const raw = localStorage.getItem('ba_strategies_v1');
      if (raw) {
        const arr = JSON.parse(raw);
        if (Array.isArray(arr) && arr.length) {
          const set = new Set(arr.map((x) => String(x).toLowerCase()));
          document.querySelectorAll('input[name="baStrategy"]').forEach((cb) => {
            cb.checked = set.has(String(cb.value || '').toLowerCase());
          });
        }
      }
      const gateOnly = localStorage.getItem('ba_gate_alloc_only_v1');
      if (gateOnly === '1') this._resultFilter.gateAllocOnly = true;
    } catch (e) { /* ignore */ }
  },

  saveStrategyPrefs() {
    try {
      const list = this.selectedStrategies();
      if (list.length) localStorage.setItem('ba_strategies_v1', JSON.stringify(list));
    } catch (e) { /* ignore */ }
  },

  saveGateAllocPref(on) {
    try {
      localStorage.setItem('ba_gate_alloc_only_v1', on ? '1' : '0');
    } catch (e) { /* ignore */ }
  },

  closePopover() {
    if (this._popoverEl) {
      this._popoverEl.remove();
      this._popoverEl = null;
    }
  },

  closeActionMenus() {
    document.querySelectorAll('#baResults .lm-action-menu').forEach((m) => {
      m.hidden = true;
    });
  },

  setRolesCollapsed(collapsed) {
    this._rolesCollapsed = !!collapsed;
    const w = this.ws();
    if (w && typeof w.setRolesCollapsed === 'function') {
      if (!this.lastResult || !this.lastResult.strategies) {
        w.setRolesCollapsed(false, '');
        return;
      }
      const board = this.lastResult.board || {};
      const boardN = board.board_count != null ? board.board_count : this.selectedBoardCodes.length;
      const rolesCount = (board.roles_items || []).reduce(
        (s, it) => s + (it.leaders || []).length + (it.mids || []).length,
        0
      );
      w.setRolesCollapsed(
        this._rolesCollapsed,
        `已加载 <b>${boardN}</b> 个板块短线角色（龙头/中军 <b>${rolesCount}</b> 条；下方策略结果表可直接勾选做交易分析）`
      );
      return;
    }
    const host = document.getElementById('baRolesHost');
    const bar = document.getElementById('baRolesCollapseBar');
    if (!host || !bar) return;
    if (!this.lastResult || !this.lastResult.strategies) {
      bar.hidden = true;
      if (this.selectedBoardCodes.length) host.style.display = 'block';
      return;
    }
    const board = this.lastResult.board || {};
    const boardN = board.board_count != null ? board.board_count : this.selectedBoardCodes.length;
    const rolesCount = (board.roles_items || []).reduce(
      (s, it) => s + (it.leaders || []).length + (it.mids || []).length,
      0
    );
    bar.hidden = false;
    host.style.display = this._rolesCollapsed ? 'none' : 'block';
    bar.innerHTML =
      `<span>已加载 <b>${boardN}</b> 个板块短线角色（龙头/中军 <b>${rolesCount}</b> 条；下方策略结果表可直接勾选做交易分析）</span>` +
      `<button type="button" class="btn btn-secondary btn-sm" id="baToggleRolesBtn">${this._rolesCollapsed ? '展开短线角色视图' : '收起短线角色视图'}</button>`;
    const btn = document.getElementById('baToggleRolesBtn');
    if (btn) btn.addEventListener('click', () => this.setRolesCollapsed(!this._rolesCollapsed));
  },

  abortRunningAnalysis() {
    this._analysisSeq += 1;
    if (this._analysisAbortController) {
      try {
        this._analysisAbortController.abort();
      } catch (e) { /* ignore */ }
      this._analysisAbortController = null;
    }
    this.stopElapsedTimer();
    this.running = false;
    const btn = this.runBtnEl();
    if (btn && (!this.ws() || this.ws().mode === 'full')) {
      btn.disabled = false;
      btn.textContent = '开始分析';
    }
  },

  formatElapsed(ms) {
    const n = Number(ms);
    if (!Number.isFinite(n) || n < 0) return '--';
    if (n < 1000) return `${Math.round(n)} ms`;
    const sec = n / 1000;
    if (sec < 60) return `${sec.toFixed(1)} 秒`;
    return `${Math.floor(sec / 60)} 分 ${(sec % 60).toFixed(1)} 秒`;
  },

  stopElapsedTimer() {
    if (this._elapsedTimer) {
      clearInterval(this._elapsedTimer);
      this._elapsedTimer = null;
    }
  },

  startElapsedTimer(host, boardCount) {
    this.stopElapsedTimer();
    const started = performance.now();
    const base =
      boardCount > 1
        ? `正在汇总 ${boardCount} 个板块全成分策略信号，耗时可能较长`
        : '正在计算板块全成分策略信号';
    const paint = () => {
      const elapsed = performance.now() - started;
      if (host) {
        host.innerHTML =
          `<p class="ba-empty">${this.esc(base)}…` +
          ` <span class="lm-elapsed">已用时 ${this.esc(this.formatElapsed(elapsed))}</span></p>`;
      }
      const btn = this.runBtnEl();
      if (btn && this.running && (!this.ws() || this.ws().mode === 'full')) {
        btn.textContent = `分析中… ${this.formatElapsed(elapsed)}`;
      }
    };
    paint();
    this._elapsedTimer = setInterval(paint, 500);
    return started;
  },

  init() {
    if (this._initialized) return;
    this._initialized = true;
    this.loadStrategyPrefs();
    if (this.ws()) {
      this.syncFromWorkspace();
      document.addEventListener('click', (e) => {
        if (!e.target.closest('#baResults .lm-action-menu-wrap')) {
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
      return;
    }
    this.bindEvents();
    this.loadCatalogs();
  },

  strongHelper() {
    return typeof BoardPickerStrong !== 'undefined' ? BoardPickerStrong : null;
  },

  includeNeutralSelected() {
    return !!document.getElementById('baIncludeNeutral')?.checked;
  },

  selectOpts() {
    return { includeNeutral: this.includeNeutralSelected() };
  },

  /**
   * 是否已明确判定为左侧或右侧买点（与后端 _gms_is_left_or_right_buy 对齐）。
   */
  isGmsLeftOrRightBuy(row) {
    if (!row) return false;
    if (row.left_buy_signal || row.right_buy_signal) return true;
    const bt = String(row.buy_type || '');
    return bt === '左侧' || bt === '右侧';
  },

  /**
   * 前端兜底：板块分析 GMS 命中须总分 ≥ GMS_HIT_MIN_SCORE 且明确左/右买点，并同步 total。
   * 不影响 URT/SBBR/RPE。
   */
  applyGmsHitScoreFloor(payload) {
    const strategies = payload && payload.strategies;
    if (!strategies || !strategies.gms) return payload;
    const thr = Number(this.GMS_HIT_MIN_SCORE) || 70;
    const block = strategies.gms;
    const items = Array.isArray(block.items) ? block.items : [];
    const kept = items.filter((row) => {
      if (!this.isGmsLeftOrRightBuy(row)) return false;
      const sc = this.asFloat(row && row.score_total);
      const sc2 = sc != null ? sc : this.asFloat(row && row.total_score);
      return sc2 != null && sc2 >= thr;
    });
    block.items = kept;
    block.total = kept.length;
    return payload;
  },

  bindEvents() {
    document.querySelectorAll('input[name="baBoardKind"]').forEach((el) => {
      el.addEventListener('change', () => {
        this.abortRunningAnalysis();
        this.boardKind = el.value === 'concept' ? 'concept' : 'industry';
        this.selectedBoardCodes = [];
        this._pickerStrongOnly = false;
        const strongOnly = document.getElementById('baBoardPickerStrongOnly');
        if (strongOnly) strongOnly.checked = false;
        this.updateBoardSummary();
        this.clearMeta();
      });
    });
    document.querySelectorAll('input[name="baStrategy"]').forEach((cb) => {
      cb.addEventListener('change', () => this.saveStrategyPrefs());
    });
    document.addEventListener('click', (e) => {
      if (!e.target.closest('#baResults .lm-action-menu-wrap')) {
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

    const pickBtn = document.getElementById('baBoardPickBtn');
    if (pickBtn) {
      pickBtn.addEventListener('click', () => this.openBoardPicker());
    }
    const strongBtn = document.getElementById('baSelectStrongBtn');
    if (strongBtn) {
      strongBtn.addEventListener('click', () => this.selectStrongBoards());
    }
    const includeNeutral = document.getElementById('baIncludeNeutral');
    if (includeNeutral) {
      includeNeutral.addEventListener('change', () => {
        if (this._pickerStrongOnly) this.renderBoardPickerList();
      });
    }
    const runBtn = document.getElementById('baRunBtn');
    if (runBtn) {
      runBtn.addEventListener('click', () => this.runAnalysis());
    }
    const exportBtn = document.getElementById('baExportPdfBtn');
    if (exportBtn) {
      exportBtn.addEventListener('click', () => this.exportPdf());
    }
    const exportExcelBtn = document.getElementById('baExportExcelBtn');
    if (exportExcelBtn) {
      exportExcelBtn.addEventListener('click', () => this.exportExcel());
    }
    const selectAllRolesBtn = document.getElementById('baSelectAllRolesBtn');
    if (selectAllRolesBtn) {
      selectAllRolesBtn.addEventListener('click', () => this.selectAllRoles(true));
    }
    const clearRolesBtn = document.getElementById('baClearRolesBtn');
    if (clearRolesBtn) {
      clearRolesBtn.addEventListener('click', () => this.selectAllRoles(false));
    }
    const tradeBtn = document.getElementById('baTradeAnalysisBtn');
    if (tradeBtn) {
      tradeBtn.addEventListener('click', () => this.openTradeAnalysis());
    }

    const overlay = document.getElementById('baBoardPickerModal');
    ['baBoardPickerClose', 'baBoardPickerCancel'].forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.addEventListener('click', () => this.hideBoardPicker());
    });
    if (overlay) {
      overlay.addEventListener('click', (e) => {
        if (e.target === overlay) this.hideBoardPicker();
      });
    }
    const searchEl = document.getElementById('baBoardPickerSearch');
    if (searchEl) {
      searchEl.addEventListener('input', () => {
        if (this._searchDebounceTimer) clearTimeout(this._searchDebounceTimer);
        this._searchDebounceTimer = setTimeout(() => {
          this._searchDebounceTimer = null;
          this.renderBoardPickerList();
        }, 150);
      });
    }
    const strongOnly = document.getElementById('baBoardPickerStrongOnly');
    if (strongOnly) {
      strongOnly.addEventListener('change', () => {
        this._pickerStrongOnly = !!strongOnly.checked;
        this.renderBoardPickerList();
      });
    }
    const selAll = document.getElementById('baBoardPickerSelectAll');
    if (selAll) {
      selAll.addEventListener('click', () => this.pickerSelectAllVisible());
    }
    const selStrong = document.getElementById('baBoardPickerSelectStrong');
    if (selStrong) {
      selStrong.addEventListener('click', () => this.pickerSelectStrongVisible());
    }
    const clearBtn = document.getElementById('baBoardPickerClear');
    if (clearBtn) {
      clearBtn.addEventListener('click', () => this.pickerClearVisible());
    }
    const confirmBtn = document.getElementById('baBoardPickerConfirm');
    if (confirmBtn) {
      confirmBtn.addEventListener('click', () => this.confirmBoardPicker());
    }
    const listEl = document.getElementById('baBoardPickerList');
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
      this.applyUrlDeepLinkIfAny();
    } catch (e) {
      console.error(e);
      if (window.CommonUtils) CommonUtils.showToast('加载板块列表失败', 'error');
    }
  },

  applyUrlDeepLinkIfAny() {
    if (this._urlDeepLinkApplied) return;
    try {
      const params = new URLSearchParams(window.location.search || '');
      const rawCodes = (params.get('board_codes') || params.get('board_code') || '').trim();
      if (!rawCodes) return;
      this._urlDeepLinkApplied = true;
      const reqKind = (params.get('board_kind') || 'industry').trim().toLowerCase() === 'concept'
        ? 'concept'
        : 'industry';
      if (this.boardKind !== reqKind) {
        this.boardKind = reqKind;
        const radio = document.querySelector(`input[name="baBoardKind"][value="${reqKind}"]`);
        if (radio) radio.checked = true;
      }
      const catalogCodes = new Set(this.catalog().map((x) => String(x.board_code || '').trim()));
      const requested = rawCodes
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean);
      const valid = [];
      const invalid = [];
      const seen = new Set();
      requested.forEach((c) => {
        if (seen.has(c)) return;
        seen.add(c);
        if (catalogCodes.has(c)) valid.push(c);
        else invalid.push(c);
      });
      if (invalid.length && window.CommonUtils) {
        const kindTxt = reqKind === 'concept' ? '概念' : '行业';
        CommonUtils.showToast(
          `以下板块代码不在${kindTxt}目录中，已忽略：${invalid.slice(0, 5).join('、')}${invalid.length > 5 ? ' 等' : ''}`,
          'warning'
        );
      }
      if (valid.length) {
        // 仅预选，不自动开跑四策略，等待用户确认后点击「开始板块分析」
        this.applySelectedBoardCodes(valid);
        if (window.CommonUtils) {
          CommonUtils.showToast(`已预选 ${valid.length} 个板块，确认策略后点击「开始板块分析」`, 'info');
        }
      }
    } catch (e) {
      console.warn('BoardAnalysis applyUrlDeepLinkIfAny error:', e);
    }
  },

  catalog() {
    return this.boardKind === 'concept' ? this.conceptCatalog : this.industryCatalog;
  },

  boardByCode(code) {
    return this.catalog().find((x) => String(x.board_code) === String(code));
  },

  updateBoardSummary() {
    const el = document.getElementById('baBoardSummary');
    if (!el) return;
    const codes = this.selectedBoardCodes || [];
    if (!codes.length) {
      el.textContent = '未选择板块，点击「选择板块」';
      return;
    }
    if (codes.length === 1) {
      const b = this.boardByCode(codes[0]);
      const name = b ? b.board_name || codes[0] : codes[0];
      el.textContent = `已选 1 个：${name}（${codes[0]}）`;
      return;
    }
    const names = codes.slice(0, 3).map((c) => {
      const b = this.boardByCode(c);
      return b ? b.board_name || c : c;
    });
    const more = codes.length > 3 ? ` 等 ${codes.length} 个` : '';
    el.textContent = `已选 ${codes.length} 个：${names.join('、')}${more}`;
  },

  openBoardPicker() {
    if (!this.catalogsLoaded) {
      this.loadCatalogs().then(() => this.openBoardPicker());
      return;
    }
    this._pickerDraft = new Set(this.selectedBoardCodes || []);
    const titleEl = document.getElementById('baBoardPickerTitle');
    if (titleEl) {
      titleEl.textContent =
        this.boardKind === 'concept' ? '选择概念板块（可多选）' : '选择行业板块（可多选）';
    }
    const searchEl = document.getElementById('baBoardPickerSearch');
    if (searchEl) searchEl.value = '';
    const strongOnly = document.getElementById('baBoardPickerStrongOnly');
    if (strongOnly) {
      strongOnly.checked = !!this._pickerStrongOnly;
    }
    this.renderBoardPickerList();
    const overlay = document.getElementById('baBoardPickerModal');
    if (overlay) {
      overlay.style.display = 'flex';
      overlay.setAttribute('aria-hidden', 'false');
    }
  },

  hideBoardPicker() {
    const overlay = document.getElementById('baBoardPickerModal');
    if (overlay) {
      overlay.style.display = 'none';
      overlay.setAttribute('aria-hidden', 'true');
    }
  },

  updateBoardPickerCount(total, filtered, hasFilter) {
    const countEl = document.getElementById('baBoardPickerCount');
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
    const q = (document.getElementById('baBoardPickerSearch')?.value || '').trim().toLowerCase();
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
    const listEl = document.getElementById('baBoardPickerList');
    if (!listEl) return;
    const helper = this.strongHelper();
    const all = this.catalog().slice();
    const total = all.length;
    const list = this.visiblePickerBoards();
    const hasFilter =
      !!((document.getElementById('baBoardPickerSearch')?.value || '').trim()) ||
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
    const listEl = document.getElementById('baBoardPickerList');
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
    const listEl = document.getElementById('baBoardPickerList');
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
    const listEl = document.getElementById('baBoardPickerList');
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
        panelId: 'baRolesHost',
        boardType: this.boardKind,
        boardCodeSource: 'tonghuashun',
        visible: true,
        variant: 'shortline',
        showGmsWatchlistActions: true,
        gmsWatchlistPerm: 'channel.analyze.tab.board.btn.gms_watchlist',
        selectableRoles: true,
        selectSummaryId: this.ws() ? 'bwRoleSelectSummary' : 'baRoleSelectSummary',
        tradeBtnId: this.ws() ? 'bwTradeAnalysisBtn' : 'baTradeAnalysisBtn',
      },
      extra || {}
    );
  },

  currentTabFilteredRows() {
    if (!this.lastResult || !this.lastResult.strategies) return [];
    const boardFallback = this.defaultBoardLabel(this.lastResult);
    const isRes = this._activeResultTab === 'resonance';
    const raw = isRes
      ? this.buildResonanceRows(this.lastResult)
      : (this.lastResult.strategies[this._activeResultTab]?.items || []);
    return this.filterAndSortRows(raw, isRes, this._activeResultTab, boardFallback);
  },

  hasAnalysisResult() {
    return !!(this.lastResult && this.lastResult.strategies);
  },

  hasResultData() {
    return this.hasAnalysisResult();
  },

  setVisibleResultsChecked(checked) {
    this.selectAllRoles(!!checked);
  },

  updateResultSelectSummary() {
    if (!this.hasAnalysisResult()) return;
    const rows = this.currentTabFilteredRows();
    const total = rows.length;
    const selected = this._resultSelectedCodes.size;
    const el = this.summaryEl();
    if (el) {
      el.textContent = total
        ? `已选命中股 ${selected} / 当前页 ${total}`
        : selected
          ? `已选命中股 ${selected}`
          : '当前页暂无可选股';
    }
    const btn = this.tradeBtnEl();
    if (btn) btn.disabled = selected === 0;
  },

  selectAllRoles(checked) {
    if (this.hasAnalysisResult()) {
      const rows = this.currentTabFilteredRows();
      if (checked) {
        rows.forEach((r) => {
          const c = String(r.code || r.stock_code || '').trim();
          if (c) this._resultSelectedCodes.add(c);
        });
      } else {
        this._resultSelectedCodes.clear();
      }
      this.renderResults(this.lastResult);
      this.updateResultSelectSummary();
      if (window.CommonUtils) {
        CommonUtils.showToast(
          checked ? `已勾选当前页 ${this._resultSelectedCodes.size} 只股票` : '已清空勾选',
          'info'
        );
      }
      return;
    }
    if (!window.BoardRolesPanel || typeof BoardRolesPanel.setAllSelected !== 'function') return;
    BoardRolesPanel.setAllSelected('baRolesHost', !!checked);
    if (window.CommonUtils) {
      const n =
        typeof BoardRolesPanel.getSelectedStocks === 'function'
          ? BoardRolesPanel.getSelectedStocks('baRolesHost').length
          : 0;
      CommonUtils.showToast(checked ? `已全选 ${n} 只龙头/中军` : '已清空勾选', 'info');
    }
  },

  openTradeAnalysis() {
    let stocks = [];
    if (this.hasAnalysisResult() && this._resultSelectedCodes.size > 0) {
      const byCode = new Map();
      this.buildResonanceRows(this.lastResult).forEach((r) => {
        byCode.set(String(r.code || '').trim(), { code: r.code, name: r.name || '' });
      });
      this._resultSelectedCodes.forEach((c) => {
        const hit = byCode.get(c);
        stocks.push(hit || { code: c, name: '' });
      });
    } else if (window.BoardRolesPanel && typeof BoardRolesPanel.getSelectedStocks === 'function') {
      stocks = BoardRolesPanel.getSelectedStocks('baRolesHost');
    }
    if (window.StockTradeLink && typeof StockTradeLink.openBatchAnalysis === 'function') {
      StockTradeLink.openBatchAnalysis(stocks, { toastPrefix: '已打开交易分析' });
      return;
    }
    if (window.CommonUtils) CommonUtils.showToast('交易分析跳转模块未加载', 'error');
  },

  applySelectedBoardCodes(codes) {
    this.abortRunningAnalysis();
    this.closePopover();
    this.closeActionMenus();
    this._resultSelectedCodes.clear();
    this.selectedBoardCodes = Array.isArray(codes) ? codes.slice() : [];
    this.lastResult = null;
    this.setRolesCollapsed(false);
    this.updateBoardSummary();
    this.clearMeta();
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
    const meta = document.getElementById('baBoardMeta');
    if (meta) meta.innerHTML = '';
    if (window.BoardRolesPanel) {
      BoardRolesPanel.refresh(
        this.rolesPanelOpts({
          boardCodes: [],
          visible: false,
        })
      );
    }
    const results = document.getElementById('baResults');
    if (results) {
      results.innerHTML = '<p class="ba-empty">选择板块并勾选策略后点击「开始分析」</p>';
    }
  },

  selectedStrategies() {
    return [...document.querySelectorAll('input[name="baStrategy"]:checked')].map((x) => x.value);
  },

  estimateSelectedMemberCount(codes) {
    let sum = 0;
    (codes || []).forEach((c) => {
      const b = this.boardByCode(c);
      const n = b ? Number(b.stock_count != null ? b.stock_count : b.member_count) : 0;
      if (Number.isFinite(n) && n > 0) sum += n;
    });
    return sum;
  },

  renderGuardCard(host, opts) {
    if (!host) return;
    const o = opts || {};
    const w = this.ws();
    const canLm = !!(w && typeof w.canUseLeaderMid === 'function' && w.canUseLeaderMid());
    const toneCls = o.isError ? ' bw-guard-card--error' : '';
    const continueBtn = o.allowContinue
      ? '<button type="button" class="btn btn-secondary" id="bwGuardContinueFullBtn">仍继续全成分分析</button>'
      : '';
    const switchBtn = canLm
      ? '<button type="button" class="btn btn-primary" id="bwGuardSwitchLmBtn">保留当前已选板块，改用「聚焦龙头中军」查询</button>'
      : '';
    host.innerHTML =
      `<div class="bw-guard-card${toneCls}">` +
      `<div><strong>${this.esc(o.title || '成分规模提示')}</strong></div>` +
      `<div>${this.esc(o.message || '')}</div>` +
      `<div class="bw-guard-actions">${switchBtn}${continueBtn}</div>` +
      `</div>`;
    const sw = host.querySelector('#bwGuardSwitchLmBtn');
    if (sw && w) {
      sw.addEventListener('click', () => w.switchToLeaderMidAndRun());
    }
    const cont = host.querySelector('#bwGuardContinueFullBtn');
    if (cont) {
      cont.addEventListener('click', () => this.runAnalysis({ bypassSoftGuard: true }));
    }
  },

  async runAnalysis(opts) {
    const o = opts || {};
    this.syncFromWorkspace();
    const codes = this.selectedBoardCodes || [];
    if (!codes.length) {
      if (window.CommonUtils) CommonUtils.showToast('请先选择板块', 'warning');
      return;
    }
    if (codes.length > 200) {
      if (window.CommonUtils) {
        CommonUtils.showToast(`单次最多分析 200 个板块，当前已选 ${codes.length} 个，请缩小范围`, 'warning');
      }
      return;
    }
    const strategies = this.selectedStrategies();
    if (!strategies.length) {
      if (window.CommonUtils) CommonUtils.showToast('请至少勾选一个策略', 'warning');
      return;
    }
    const results = document.getElementById('baResults');
    const estMembers = this.estimateSelectedMemberCount(codes);
    if (!o.bypassSoftGuard && estMembers > 1000) {
      if (this.ws() && results) {
        this.renderGuardCard(results, {
          title: `已选 ${codes.length} 个板块，累计成分约 ${estMembers} 只（去重上限 3000 只）`,
          message:
            '全成分四策略耗时可能较长；推荐保留当前已选板块直接切换「聚焦龙头中军」快速锁定核心标的，或点击继续全成分扫描。',
          allowContinue: true,
          isError: false,
        });
        return;
      }
      const ok = window.confirm(
        `所选 ${codes.length} 个板块累计成分约 ${estMembers} 只（去重上限 3000 只），全成分四策略耗时可能较长。\n` +
          '建议缩小板块范围，或改用「龙头中军」模块聚焦核心标的。\n\n确定继续全成分分析吗？'
      );
      if (!ok) return;
    }

    this.abortRunningAnalysis();
    const seq = this._analysisSeq;
    const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    this._analysisAbortController = controller;
    const btn = this.runBtnEl();
    this.running = true;
    this.lastElapsedMs = null;
    if (btn) {
      btn.disabled = true;
      btn.textContent = '分析中…';
    }
    const startedAt = this.startElapsedTimer(results, codes.length);

    try {
      const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
      const first = this.boardByCode(codes[0]) || {};
      const payload = {
        board_kind: this.boardKind,
        board_code_source: first.board_code_source || 'tonghuashun',
        strategies,
        include_gates: true,
      };
      if (codes.length === 1) {
        payload.board_code = codes[0];
        payload.board_name = first.board_name || '';
      } else {
        payload.board_codes = codes;
      }
      const res = await fetchFn(`${this.API_BASE_URL}/api/analysis/board-signals`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
        ...(controller ? { signal: controller.signal } : {}),
      });
      if (seq !== this._analysisSeq) return;
      const data = await res.json().catch(() => ({}));
      if (seq !== this._analysisSeq) return;
      if (!res.ok || !data.success) {
        const msg = data.message || data.detail || `分析失败 ${res.status}`;
        const err = new Error(msg);
        err.httpStatus = res.status;
        throw err;
      }
      this.lastElapsedMs = performance.now() - startedAt;
      this.lastResult = this.applyGmsHitScoreFloor(data.data || {});
      const board = this.lastResult.board || {};
      this.renderMeta(board);
      const roleCodes =
        Array.isArray(board.selected_board_codes) && board.selected_board_codes.length
          ? board.selected_board_codes
          : codes;
      if (window.BoardRolesPanel) {
        const hasRolesItems = Array.isArray(board.roles_items) && board.roles_items.length > 0;
        BoardRolesPanel.refresh(
          this.rolesPanelOpts({
            boardCodes: roleCodes,
            boardCodeSource: first.board_code_source || 'tonghuashun',
            items: hasRolesItems ? board.roles_items : undefined,
            data: !hasRolesItems && !board.multi_boards ? board : undefined,
          })
        );
      }
      this._activeResultTab = 'resonance';
      this._resultSelectedCodes.clear();
      this.renderResults(this.lastResult);
      this.setRolesCollapsed(true);
      this.updateResultSelectSummary();
      if (this.ws()) this.ws().markModeResultValid('full');
      if (window.CommonUtils) {
        CommonUtils.showToast(`板块分析完成（耗时 ${this.formatElapsed(this.lastElapsedMs)}）`, 'success');
      }
    } catch (e) {
      if (e && e.name === 'AbortError') return;
      if (seq !== this._analysisSeq) return;
      console.error(e);
      this.lastElapsedMs = performance.now() - startedAt;
      const errMsg = e.message || '分析失败';
      const isLimitGuard = e.httpStatus === 400 && /3000|上限|成分|龙头中军/.test(errMsg);
      if (results && isLimitGuard && this.ws()) {
        this.renderGuardCard(results, {
          title: '触发全成分扫描上限保护',
          message: errMsg,
          allowContinue: false,
          isError: true,
        });
      } else if (results) {
        results.innerHTML =
          `<p class="ba-empty ba-error">${this.esc(errMsg)}` +
          ` <span class="lm-elapsed">耗时 ${this.esc(this.formatElapsed(this.lastElapsedMs))}</span></p>`;
      }
      if (window.CommonUtils) CommonUtils.showToast(errMsg, 'error');
    } finally {
      if (seq === this._analysisSeq) {
        this._analysisAbortController = null;
        this.stopElapsedTimer();
        this.running = false;
        if (btn && (!this.ws() || this.ws().mode === 'full')) {
          btn.disabled = false;
          btn.textContent = '开始分析';
        }
      }
    }
  },

  renderMeta(board) {
    const meta = document.getElementById('baBoardMeta');
    if (!meta) return;
    const multi = !!board.multi_boards;
    const slope = board.sector_slope != null ? Number(board.sector_slope).toFixed(4) : '--';
    const env = board.board_env_label || '--';
    const memberN =
      board.stock_count != null ? board.stock_count : this.lastResult?.member_count ?? '--';
    if (multi) {
      const n = board.board_count != null ? board.board_count : (board.selected_board_codes || []).length;
      const gates = board.gates_by_code && typeof board.gates_by_code === 'object' ? board.gates_by_code : {};
      const selCodes = Array.isArray(board.selected_board_codes) ? board.selected_board_codes : [];
      let cntAlloc = 0;
      let cntWatch = 0;
      let cntAvoid = 0;
      let cntNone = 0;
      selCodes.forEach((c) => {
        const g = gates[c];
        const st = g && g.short_state;
        if (st === '可配') cntAlloc += 1;
        else if (st === '观望') cntWatch += 1;
        else if (st === '回避') cntAvoid += 1;
        else cntNone += 1;
      });
      const gateSummary =
        cntAlloc + cntWatch + cntAvoid > 0
          ? `<span class="ba-gate-inline">闸门：可配 <b>${cntAlloc}</b> / 观望 <b>${cntWatch}</b> / 回避 <b>${cntAvoid}</b>${cntNone ? ` / 未评估 ${cntNone}` : ''}</span>`
          : `<span class="ba-gate-inline bgate-muted">闸门：当日未评估</span>`;
      meta.innerHTML = `
        <div class="ba-meta-card">
          <strong>${this.esc(board.board_name || `已选 ${n} 个板块`)}</strong>
          <span>板块 ${n}</span>
          <span>成分并集 ${memberN}</span>
          ${gateSummary}
        </div>`;
      return;
    }
    const box = board.range_box && typeof board.range_box === 'object' ? board.range_box : null;
    const boxLo = this.fmtPrice2(board.box_support ?? (box && box.box_low));
    const boxHi = this.fmtPrice2(board.box_resistance ?? (box && box.box_high));
    const boxHtml =
      boxLo !== '--' || boxHi !== '--'
        ? `<span class="ba-box-levels" title="板块指数形态箱体震荡：下沿支撑 / 上沿压力">箱体支撑 ${boxLo} / 压力 ${boxHi}</span>`
        : '';
    meta.innerHTML = `
      <div class="ba-meta-card">
        <strong>${this.esc(board.board_name || '')}</strong>
        <span class="ba-muted">${this.esc(board.board_code || '')}</span>
        <span>斜率 ${slope}</span>
        <span class="ba-env">${this.esc(env)}</span>
        <span>成分 ${memberN}</span>
        ${boxHtml}
        <span id="baBoardGateInline" class="ba-gate-inline bgate-muted">闸门加载中…</span>
      </div>`;
    this.loadBoardGateMeta(board);
  },

  async loadBoardGateMeta(board) {
    const host = document.getElementById('baBoardGateInline');
    if (!host || !board || !board.board_code) return;
    try {
      if (!window.BoardGateUI) {
        await this._ensureBoardGateUi();
      }
      if (!window.BoardGateUI) throw new Error('BoardGateUI 未加载');
      const kind = (board.board_kind || this.boardKind || 'industry') === 'concept' ? 'concept' : 'industry';
      const gatesMap = board.gates_by_code && typeof board.gates_by_code === 'object' ? board.gates_by_code : null;
      let row = gatesMap ? gatesMap[board.board_code] || null : null;
      if (!row && (!gatesMap || Object.keys(gatesMap).length === 0)) {
        const src = board.board_code_source || 'tonghuashun';
        row = await BoardGateUI.fetchGateDaily(board.board_code, kind, src);
      }
      host.className = 'ba-gate-inline';
      host.innerHTML = BoardGateUI.metaInlineHtml(
        row ? { ...row, board_kind: kind } : null
      );
    } catch (e) {
      host.className = 'ba-gate-inline bgate-muted';
      host.textContent = '闸门 --';
      console.debug('board gate meta', e);
    }
  },

  _ensureBoardGateUi() {
    if (window.BoardGateUI) return Promise.resolve();
    if (this._boardGateUiPromise) return this._boardGateUiPromise;
    this._boardGateUiPromise = new Promise((resolve, reject) => {
      const el = document.createElement('script');
      el.src = 'js/board_gate_ui.js?v=20261113-bgate1';
      el.onload = () => resolve();
      el.onerror = () => reject(new Error('加载 board_gate_ui.js 失败'));
      document.body.appendChild(el);
    });
    return this._boardGateUiPromise;
  },

  defaultBoardLabel(payload) {
    const board = (payload && payload.board) || (this.lastResult && this.lastResult.board) || {};
    return board.board_name || board.board_code || '';
  },

  boardLabelForRow(row, fallback) {
    const fromRow = row && (row.board_labels || row.board_name);
    if (fromRow) return String(fromRow);
    if (Array.isArray(row && row.boards) && row.boards.length) {
      return row.boards
        .map((b) => b.board_name || b.board_code || '')
        .filter(Boolean)
        .join('、');
    }
    return fallback || '--';
  },

  roleRankForTags(tags) {
    const list = Array.isArray(tags) ? tags : [];
    let rank = 2;
    for (const t of list) {
      const id = String(typeof t === 'string' ? t : t.id || '').toLowerCase();
      const label = String(typeof t === 'string' ? t : t.label || '');
      if (id === 'board_leader' || id === 'leader' || label === '龙头') return 0;
      if (id === 'board_mid' || id === 'mid' || label === '中军') rank = Math.min(rank, 1);
    }
    return rank;
  },

  /**
   * 聚合「多策略共振总览」（必须在 applyGmsHitScoreFloor 之后调用）。
   * - 仅统计本次勾选且正式命中的策略；SBBR watch_items（筑底关注）不计入 hit_count。
   * - 排序严格遵循：hit_count DESC → 龙头优先 → 中军优先 → 代码 ASC（不做跨策略分数比较）。
   */
  buildResonanceRows(payload) {
    const strategies = (payload && payload.strategies) || {};
    const order = ['gms', 'urt', 'sbbr', 'rpe'];
    const map = new Map();
    for (const key of order) {
      const block = strategies[key];
      if (!block || !Array.isArray(block.items)) continue;
      for (const row of block.items) {
        const code = String(row.code || row.stock_code || '').trim();
        if (!code) continue;
        let rec = map.get(code);
        if (!rec) {
          rec = {
            code,
            name: row.name || row.stock_name || '',
            boards: row.boards,
            board_labels: row.board_labels,
            board_name: row.board_name,
            last_close: row.last_close ?? row.close ?? row.trade_advice?.reference_levels?.last_close ?? row.latest_price,
            role_tags: Array.isArray(row.role_tags) ? row.role_tags : [],
            hit_strategies: [],
            hit_count: 0,
            advices: [],
            primary_row: row,
            primary_strategy: key,
          };
          map.set(code, rec);
        } else {
          if (!rec.name && (row.name || row.stock_name)) rec.name = row.name || row.stock_name;
          if (this.roleRankForTags(row.role_tags) < this.roleRankForTags(rec.role_tags)) {
            rec.role_tags = row.role_tags;
          }
        }
        const hitLbl = this.hitLabel(key, row);
        const scoreTxt = this.scoreDisplay(key, row);
        const adv = row.trade_advice || {};
        const buyTxt = adv.buy_zone?.label || adv.summary?.split('；')[0] || '';
        rec.hit_strategies.push({
          strategy: key,
          hit: hitLbl,
          score: scoreTxt,
          action: adv.action || 'watch',
          buy: buyTxt,
          row,
        });
        rec.hit_count = rec.hit_strategies.length;
        if (buyTxt) rec.advices.push(`${key.toUpperCase()}: ${buyTxt}`);
      }
    }
    const list = Array.from(map.values());
    list.sort((a, b) => {
      if (b.hit_count !== a.hit_count) return b.hit_count - a.hit_count;
      const ra = this.roleRankForTags(a.role_tags);
      const rb = this.roleRankForTags(b.role_tags);
      if (ra !== rb) return ra - rb;
      return String(a.code || '').localeCompare(String(b.code || ''));
    });
    return list;
  },

  hasAnyGateData(payload) {
    const gates = (payload && payload.board && payload.board.gates_by_code) || null;
    if (!gates || typeof gates !== 'object') return false;
    return Object.values(gates).some((g) => g && g.short_state);
  },

  rowBoardCodes(row, payload) {
    const list = Array.isArray(row && row.boards) ? row.boards : [];
    const codes = list.map((b) => String(b.board_code || '').trim()).filter(Boolean);
    if (codes.length) return codes;
    const single = payload && payload.board && !payload.board.multi_boards
      ? String(payload.board.board_code || '').trim()
      : '';
    return single ? [single] : [];
  },

  isRowGateAlloc(row, payload) {
    const gates = (payload && payload.board && payload.board.gates_by_code) || {};
    const codes = this.rowBoardCodes(row, payload);
    return codes.some((c) => gates[c] && gates[c].short_state === '可配');
  },

  gateMiniBadgesHtml(row, payload) {
    const gates = (payload && payload.board && payload.board.gates_by_code) || {};
    const codes = this.rowBoardCodes(row, payload);
    if (!codes.length) return '';
    const seen = new Set();
    const badges = [];
    for (const c of codes) {
      const g = gates[c];
      const st = g && g.short_state;
      if (!st || seen.has(st)) continue;
      seen.add(st);
      const cls =
        st === '可配'
          ? 'ba-gate-mini ba-gate-mini--alloc'
          : st === '回避'
            ? 'ba-gate-mini ba-gate-mini--avoid'
            : 'ba-gate-mini ba-gate-mini--watch';
      const title =
        g.board_kind === 'concept'
          ? `短线闸门：${st}（概念板中长线 —）`
          : `短线闸门：${st}${g.midlong_state ? ` · 中长线：${g.midlong_state}` : ''}`;
      badges.push(`<span class="${cls}" title="${this.escAttr(title)}">${this.esc(st)}</span>`);
      if (badges.length >= 2) break;
    }
    return badges.join('');
  },

  levelCellHtml(row, kind, withDetailBtn, strategyKey) {
    const isSup = kind === 'support';
    const val = isSup ? row.nearest_support_val : row.nearest_resistance_val;
    const src = isSup ? row.nearest_support_src : row.nearest_resistance_src;
    const dist = isSup ? row.nearest_support_dist_pct : row.nearest_resistance_dist_pct;
    const detailBtn = withDetailBtn
      ? `<button type="button" class="lm-lv-detail-btn" data-code="${this.escAttr(row.code || row.stock_code || '')}" data-strategy="${this.escAttr(strategyKey || '')}" title="查看完整参考价与箱体详情（Esc 关闭）">详情</button>`
      : '';
    if (val == null || val === '' || !Number.isFinite(Number(val))) {
      return `<td class="ba-num lm-lv-cell"><span class="ba-muted">--</span>${detailBtn}</td>`;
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
    return `<td class="ba-num lm-lv-cell"><span class="lm-lv-main"><b>${valTxt}</b>${distHtml}${srcHtml}${detailBtn}</span></td>`;
  },

  showLevelPopover(anchorEl, row) {
    this.closePopover();
    const adv = (row && row.trade_advice) || {};
    const ref = (adv.reference_levels && typeof adv.reference_levels === 'object') ? adv.reference_levels : {};
    const st = (row && row.structure && typeof row.structure === 'object') ? row.structure : {};
    const pSrc =
      row.price_source === 'daily_close'
        ? '日K收盘'
        : row.price_source === 'realtime_price'
          ? '实时价'
          : '未知';
    const pVal = row.price_for_distance ?? row.last_close ?? ref.last_close;
    const pTxt = pVal != null && Number.isFinite(Number(pVal)) ? `${Number(pVal).toFixed(2)}（${pSrc}）` : '--';
    const line = (k, v) =>
      `<div class="lm-popover-row"><span class="lm-popover-k">${this.esc(k)}</span><span>${this.esc(v)}</span></div>`;
    const rows = [
      line('空间基准价', pTxt),
      line(
        'KDE 支撑/阻力',
        `${this.fmtPrice2(adv.kde_support ?? row.nearest_support ?? st.nearest_support)} / ${this.fmtPrice2(adv.kde_resistance ?? row.nearest_resistance ?? st.nearest_resistance)}`
      ),
      line(
        '个股箱体 支/压',
        `${this.fmtPrice2(row.box_support ?? adv.box_support ?? st.box_support)} / ${this.fmtPrice2(row.box_resistance ?? adv.box_resistance ?? st.box_resistance)}`
      ),
      line('Fib 最近', `${this.fmtPrice2(ref.nearest_fib_support)} / ${this.fmtPrice2(ref.nearest_fib_resistance)}`),
    ];
    const fib = ref.fibonacci || {};
    if (fib.swing_high != null || fib.swing_low != null) {
      rows.push(
        line(
          'Fib 锚点',
          `高${this.fmtPrice2(fib.swing_high)}${fib.swing_high_date ? `(${fib.swing_high_date})` : ''} / 低${this.fmtPrice2(fib.swing_low)}${fib.swing_low_date ? `(${fib.swing_low_date})` : ''}`
        )
      );
    }
    const cam = ref.camarilla || {};
    rows.push(
      line(
        'Camarilla',
        `${this.fmtPrice2(ref.nearest_cam_support ?? cam.nearest_support)} / ${this.fmtPrice2(ref.nearest_cam_resistance ?? cam.nearest_resistance)}`
      )
    );
    const vp = ref.volume_profile || {};
    if (vp.ok) {
      rows.push(
        line('VP (POC/VAL/VAH)', `${this.fmtPrice2(vp.poc)} / ${this.fmtPrice2(vp.val)} / ${this.fmtPrice2(vp.vah)}`)
      );
    }
    const conf = ref.confluence_zones || {};
    if (conf.ok) {
      rows.push(
        line(
          '共振中心 支/压',
          `${this.fmtPrice2(conf.nearest_support_zone && conf.nearest_support_zone.center)} / ${this.fmtPrice2(conf.nearest_resistance_zone && conf.nearest_resistance_zone.center)}`
        )
      );
    }
    if (adv.summary) {
      rows.push(line('建议摘要', String(adv.summary)));
    }
    const pop = document.createElement('div');
    pop.className = 'lm-popover';
    pop.setAttribute('role', 'dialog');
    pop.innerHTML =
      `<div class="lm-popover-head"><span>${this.esc(row.code || row.stock_code || '')} ${this.esc(row.name || row.stock_name || '')} · 价位详情</span>` +
      `<button type="button" class="lm-popover-close" aria-label="关闭">&times;</button></div>` +
      rows.join('');
    document.body.appendChild(pop);
    this._popoverEl = pop;
    pop.querySelector('.lm-popover-close')?.addEventListener('click', () => this.closePopover());
    const rect = anchorEl.getBoundingClientRect();
    const popRect = pop.getBoundingClientRect();
    const left = Math.min(Math.max(12, rect.left - popRect.width + rect.width), window.innerWidth - popRect.width - 12);
    let top = rect.bottom + 6;
    if (top + popRect.height > window.innerHeight - 12) top = Math.max(12, rect.top - popRect.height - 6);
    pop.style.left = `${left}px`;
    pop.style.top = `${top}px`;
  },

  async addRowToGmsWatchlist(row) {
    if (!window.BoardRolesPanel || typeof BoardRolesPanel.addToGmsStrategyWatchlist !== 'function') {
      if (window.CommonUtils) CommonUtils.showToast('观察股模块未加载', 'error');
      return;
    }
    try {
      const boards = Array.isArray(row.boards) && row.boards[0] ? row.boards[0] : {};
      const data = await BoardRolesPanel.addToGmsStrategyWatchlist(
        [{ code: row.code || row.stock_code, name: row.name || row.stock_name || '', market: 'CN' }],
        { board_code: boards.board_code || '', board_name: boards.board_name || '' }
      );
      if (!data) return;
      if (window.CommonUtils) {
        if (data.added > 0) CommonUtils.showToast(`${row.code || row.stock_code} 已加入 GMS 策略观察股`, 'success');
        else if (data.skipped > 0) CommonUtils.showToast(`${row.code || row.stock_code} 已在 GMS 策略观察股中`, 'info');
        else CommonUtils.showToast(data.message || '加入失败', 'warning');
      }
    } catch (e) {
      if (window.CommonUtils) CommonUtils.showToast((e && e.message) || '加入 GMS 观察股失败', 'error');
    }
  },

  async addRowToWatchlist(row) {
    const code = row.code || row.stock_code || '';
    const name = row.name || row.stock_name || code;
    const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
    try {
      const res = await fetchFn(`${this.API_BASE_URL}/api/watchlist`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ stock_code: code, stock_name: name, group_name: 'default' }),
      });
      const json = await res.json().catch(() => ({}));
      if (!res.ok || json.success === false) {
        const msg = json.detail || json.message || `HTTP ${res.status}`;
        if (/已存在|重复/.test(String(msg))) {
          if (window.CommonUtils) CommonUtils.showToast(`${code} 已在自选股中`, 'info');
          return;
        }
        throw new Error(msg);
      }
      if (window.CommonUtils) CommonUtils.showToast(`${code} 已加入自选股`, 'success');
    } catch (e) {
      if (window.CommonUtils) CommonUtils.showToast((e && e.message) || '加入自选股失败', 'error');
    }
  },

  actionMenuHtml(code, strategyKey, hitStrategiesLabel) {
    const obsLabel = hitStrategiesLabel ? `交易观察 (${hitStrategiesLabel})` : '交易观察';
    return `<div class="lm-action-menu-wrap">
      <button type="button" class="btn btn-secondary btn-sm lm-action-menu-toggle">加入…</button>
      <div class="lm-action-menu" hidden>
        <button type="button" class="lm-action-menu-item" data-action="observe" data-strategy="${this.escAttr(strategyKey || '')}" data-code="${this.escAttr(code)}" data-perm="channel.analyze.tab.board.btn.observe">${this.esc(obsLabel)}</button>
        <button type="button" class="lm-action-menu-item" data-action="gms_wl" data-strategy="${this.escAttr(strategyKey || '')}" data-code="${this.escAttr(code)}" data-perm="channel.analyze.tab.board.btn.gms_watchlist">GMS 策略观察股</button>
        <button type="button" class="lm-action-menu-item" data-action="watchlist" data-strategy="${this.escAttr(strategyKey || '')}" data-code="${this.escAttr(code)}">自选股</button>
      </div>
    </div>`;
  },

  bindResultsEvents(host) {
    if (!host || this._resultsEventsBound) return;
    this._resultsEventsBound = true;
    host.addEventListener('change', (e) => {
      const allChk = e.target.closest('#baTableSelectAll');
      if (allChk) {
        const rows = this.currentTabFilteredRows();
        rows.forEach((r) => {
          const c = String(r.code || r.stock_code || '').trim();
          if (!c) return;
          if (allChk.checked) this._resultSelectedCodes.add(c);
          else this._resultSelectedCodes.delete(c);
        });
        host.querySelectorAll('.ba-row-chk').forEach((cb) => {
          cb.checked = this._resultSelectedCodes.has(String(cb.value || '').trim());
        });
        this.updateResultSelectSummary();
        return;
      }
      const rowChk = e.target.closest('.ba-row-chk');
      if (rowChk) {
        const c = String(rowChk.value || '').trim();
        if (c) {
          if (rowChk.checked) this._resultSelectedCodes.add(c);
          else this._resultSelectedCodes.delete(c);
        }
        const allEl = host.querySelector('#baTableSelectAll');
        if (allEl) {
          const boxes = [...host.querySelectorAll('.ba-row-chk')];
          allEl.checked = boxes.length > 0 && boxes.every((cb) => cb.checked);
        }
        this.updateResultSelectSummary();
      }
    });
    host.addEventListener('click', (e) => {
      const tabBtn = e.target.closest('[data-ba-result-tab]');
      if (tabBtn) {
        this._activeResultTab = tabBtn.getAttribute('data-ba-result-tab') || 'resonance';
        this._resultFilter.sortKey = 'default';
        this._resultFilter.sortDir = 'desc';
        this.closePopover();
        this.closeActionMenus();
        this.renderResults(this.lastResult);
        this.updateResultSelectSummary();
        return;
      }
      const gateChip = e.target.closest('[data-ba-gate-alloc]');
      if (gateChip) {
        if (gateChip.disabled) return;
        this._resultFilter.gateAllocOnly = !this._resultFilter.gateAllocOnly;
        this.saveGateAllocPref(this._resultFilter.gateAllocOnly);
        this.renderResults(this.lastResult);
        this.updateResultSelectSummary();
        return;
      }
      const modeBtn = e.target.closest('[data-ba-filter-mode]');
      if (modeBtn) {
        this._resultFilter.mode = modeBtn.getAttribute('data-ba-filter-mode') || 'all';
        this.renderResults(this.lastResult);
        this.updateResultSelectSummary();
        return;
      }
      const sortTh = e.target.closest('[data-ba-sort-key]');
      if (sortTh) {
        const key = sortTh.getAttribute('data-ba-sort-key') || 'default';
        if (this._resultFilter.sortKey === key) {
          if (this._resultFilter.sortDir === 'desc') this._resultFilter.sortDir = 'asc';
          else {
            this._resultFilter.sortKey = 'default';
            this._resultFilter.sortDir = 'desc';
          }
        } else {
          this._resultFilter.sortKey = key;
          this._resultFilter.sortDir = 'desc';
        }
        this.renderResults(this.lastResult);
        return;
      }
      const detailBtn = e.target.closest('.lm-lv-detail-btn');
      if (detailBtn) {
        e.preventDefault();
        e.stopPropagation();
        const code = detailBtn.getAttribute('data-code') || '';
        const stKey = detailBtn.getAttribute('data-strategy') || '';
        const row = this.findRow(stKey, code) || (this.buildResonanceRows(this.lastResult).find((r) => r.code === code) || {}).primary_row;
        if (row) this.showLevelPopover(detailBtn, row);
        return;
      }
      const menuToggle = e.target.closest('.lm-action-menu-toggle');
      if (menuToggle) {
        e.preventDefault();
        e.stopPropagation();
        const menu = menuToggle.closest('.lm-action-menu-wrap')?.querySelector('.lm-action-menu');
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
        const stKey = menuItem.getAttribute('data-strategy') || '';
        const code = menuItem.getAttribute('data-code') || '';
        this.closeActionMenus();
        if (this._activeResultTab === 'resonance' && action === 'observe') {
          const rec = this.buildResonanceRows(this.lastResult).find((r) => r.code === code);
          if (rec) {
            const targets = rec.hit_strategies.map((h) => h.strategy);
            Promise.all(targets.map((s) => this.addObserve(s, rec.code, rec.name, null, true))).then(() => {
              if (window.CommonUtils) {
                CommonUtils.showToast(`${rec.code} 已加入交易观察（${targets.map((s) => s.toUpperCase()).join('/')}）`, 'success');
              }
            });
          }
          return;
        }
        const row = this.findRow(stKey, code) || (this.buildResonanceRows(this.lastResult).find((r) => r.code === code) || {}).primary_row;
        if (!row) return;
        if (action === 'observe') this.addObserve(stKey, code, row.name || row.stock_name || '', null);
        else if (action === 'gms_wl') this.addRowToGmsWatchlist(row);
        else if (action === 'watchlist') this.addRowToWatchlist(row);
        return;
      }
      const obsBtn = e.target.closest('[data-observe]');
      if (obsBtn) {
        const strategy = obsBtn.getAttribute('data-strategy');
        const code = obsBtn.getAttribute('data-code');
        const name = obsBtn.getAttribute('data-name') || '';
        this.addObserve(strategy, code, name, obsBtn);
      }
    });
    host.addEventListener('input', (e) => {
      const searchEl = e.target.closest('#baResultSearch');
      if (!searchEl) return;
      this._resultFilter.search = String(searchEl.value || '').trim().toLowerCase();
      this.renderResults(this.lastResult);
      this.updateResultSelectSummary();
      const nextInput = host.querySelector('#baResultSearch');
      if (nextInput) {
        nextInput.focus();
        const len = nextInput.value.length;
        nextInput.setSelectionRange(len, len);
      }
    });
  },

  filterAndSortRows(rows, isResonance, strategy, boardFallback) {
    const f = this._resultFilter;
    const gateAvailable = this.hasAnyGateData(this.lastResult);
    let list = (rows || []).filter((row) => {
      if (f.mode === 'multi' && Number(row.hit_count || 0) < 2) return false;
      if (f.mode === 'roles' && this.roleRankForTags(row.role_tags) >= 2) return false;
      if (f.gateAllocOnly && gateAvailable && !this.isRowGateAlloc(row, this.lastResult)) return false;
      if (f.search) {
        const bn = this.boardLabelForRow(row, boardFallback);
        const hay = `${row.code || row.stock_code || ''} ${row.name || row.stock_name || ''} ${bn}`.toLowerCase();
        if (!hay.includes(f.search)) return false;
      }
      return true;
    });

    const cmpNum = (a, b, dir) => {
      const na = this.asFloat(a);
      const nb = this.asFloat(b);
      if (na == null && nb == null) return 0;
      if (na == null) return 1;
      if (nb == null) return -1;
      return dir === 'asc' ? na - nb : nb - na;
    };

    if (f.sortKey !== 'default') {
      list = list.slice().sort((a, b) => {
        if (f.sortKey === 'hit_count' && isResonance) {
          const d = cmpNum(a.hit_count, b.hit_count, f.sortDir);
          if (d !== 0) return d;
        } else if (f.sortKey === 'last_close') {
          const d = cmpNum(a.last_close, b.last_close, f.sortDir);
          if (d !== 0) return d;
        } else if (f.sortKey === 'score' && !isResonance) {
          const d = cmpNum(this.pickScore(strategy, a), this.pickScore(strategy, b), f.sortDir);
          if (d !== 0) return d;
        } else if (f.sortKey === 'nearest_support_dist_pct') {
          const va = isResonance ? a.primary_row?.nearest_support_dist_pct : a.nearest_support_dist_pct;
          const vb = isResonance ? b.primary_row?.nearest_support_dist_pct : b.nearest_support_dist_pct;
          const d = cmpNum(va, vb, f.sortDir);
          if (d !== 0) return d;
        }
        return String(a.code || a.stock_code || '').localeCompare(String(b.code || b.stock_code || ''));
      });
    }
    return list;
  },

  renderResonanceTable(items, boardFallback) {
    if (!items.length) {
      return '<p class="ba-empty">当前筛选条件下暂无命中标的</p>';
    }
    const f = this._resultFilter;
    const arrow = (k) =>
      `<span class="lm-sort-arrow">${f.sortKey === k ? (f.sortDir === 'asc' ? '▲' : '▼') : '⇅'}</span>`;
    const rows = items
      .map((rec) => {
        const code = rec.code || '';
        const name = rec.name || '';
        const checked = this._resultSelectedCodes.has(String(code)) ? ' checked' : '';
        const boardName = this.boardLabelForRow(rec, boardFallback);
        const gateMini = this.gateMiniBadgesHtml(rec, this.lastResult);
        const pr = rec.primary_row || {};
        const lastClose = this.fmtPrice2(rec.last_close);
        const roles = this.renderRoleTags(rec.role_tags);
        const badges = rec.hit_strategies
          .map((h) => {
            const sc = h.score && h.score !== '--' ? ` · ${h.score}` : '';
            return `<span class="ba-hit ba-hit--${this.escAttr(h.action)}">${this.esc(h.strategy.toUpperCase())} ${this.esc(h.hit)}${this.esc(sc)}</span>`;
          })
          .join(' ');
        const adviceHtml = rec.advices.length
          ? rec.advices.slice(0, 2).map((s) => `<div>${this.esc(s)}</div>`).join('')
          : '--';
        const analysisHref = (window.StockTradeLink && window.StockTradeLink.buildHref)
          ? window.StockTradeLink.buildHref(code, name, { tab: 'analysis' })
          : `stock.html?tab=analysis&code=${encodeURIComponent(code)}${name ? `&name=${encodeURIComponent(name)}` : ''}`;
        const rowCls = rec.hit_count >= 2 ? 'lm-row--hit lm-row--multi-hit' : '';
        const hitStratsLbl = rec.hit_strategies.map((h) => h.strategy.toUpperCase()).join('/');
        return `<tr class="${rowCls}">
          <td class="lm-td-chk"><input type="checkbox" class="ba-row-chk" value="${this.escAttr(code)}"${checked}></td>
          <td><a class="ba-stock-code-link" href="${this.escAttr(analysisHref)}" target="_blank" rel="noopener noreferrer" title="打开个股分析">${this.esc(code)}</a><div class="ba-muted">${this.esc(name)}</div></td>
          <td class="ba-boards" title="${this.escAttr(boardName)}">${this.esc(boardName || '--')}${gateMini}</td>
          <td class="ba-num">${lastClose}</td>
          <td class="ba-role-cell">${roles}</td>
          <td class="ba-num"><b>${rec.hit_count}</b></td>
          <td class="ba-resonance-badges">${badges}</td>
          <td class="ba-advice-compact">${adviceHtml}</td>
          ${this.levelCellHtml(pr, 'support', false, rec.primary_strategy)}
          ${this.levelCellHtml(pr, 'resistance', true, rec.primary_strategy)}
          <td>${this.actionMenuHtml(code, rec.primary_strategy, hitStratsLbl)}</td>
        </tr>`;
      })
      .join('');
    const allChecked = items.length > 0 && items.every((r) => this._resultSelectedCodes.has(String(r.code || '')));
    return `<div class="ba-table-wrap"><table class="ba-table">
      <thead><tr>
        <th class="lm-th-chk"><input type="checkbox" id="baTableSelectAll"${allChecked ? ' checked' : ''} title="全选当前列表"></th>
        <th>股票</th><th>板块名</th>
        <th class="lm-sortable-th${f.sortKey === 'last_close' ? ' lm-sorted' : ''}" data-ba-sort-key="last_close">收盘 ${arrow('last_close')}</th>
        <th>角色</th>
        <th class="lm-sortable-th${f.sortKey === 'hit_count' ? ' lm-sorted' : ''}" data-ba-sort-key="hit_count">命中数 ${arrow('hit_count')}</th>
        <th>命中策略与得分</th><th>分策略买点摘要</th>
        <th class="lm-sortable-th${f.sortKey === 'nearest_support_dist_pct' ? ' lm-sorted' : ''}" data-ba-sort-key="nearest_support_dist_pct">最近支撑 ${arrow('nearest_support_dist_pct')}</th>
        <th>最近压力</th><th>操作</th>
      </tr></thead>
      <tbody>${rows}</tbody>
    </table></div>`;
  },

  renderResults(payload) {
    const host = document.getElementById('baResults');
    if (!host || !payload) return;
    this.bindResultsEvents(host);
    const strategies = payload.strategies || {};
    const errors = payload.errors || {};
    const boardFallback = this.defaultBoardLabel(payload);
    const order = ['gms', 'urt', 'sbbr', 'rpe'];
    const labels = {
      gms: 'GMS',
      urt: 'URT',
      sbbr: 'SBBR',
      rpe: 'RPE',
    };
    const availableStrats = order.filter((k) => !!strategies[k]);
    const resonanceAll = this.buildResonanceRows(payload);
    const multiHitCnt = resonanceAll.filter((r) => r.hit_count >= 2).length;

    // 默认落到共振总览；若共振为空则落到第一个有结果的策略页
    if (this._activeResultTab === 'resonance' && !resonanceAll.length) {
      const firstNonEmpty = availableStrats.find(
        (k) => (strategies[k].items || []).length || (strategies[k].watch_items || []).length
      );
      if (firstNonEmpty) this._activeResultTab = firstNonEmpty;
    } else if (this._activeResultTab !== 'resonance' && !strategies[this._activeResultTab]) {
      this._activeResultTab = resonanceAll.length ? 'resonance' : (availableStrats[0] || 'resonance');
    }

    const errKeys = Object.keys(errors);
    const errHtml = errKeys.length
      ? `<div class="lm-errors">${errKeys.map((k) => `<div>${this.esc(k.toUpperCase())}: ${this.esc(errors[k])}</div>`).join('')}</div>`
      : '';

    const tabsHtml =
      `<div class="ba-result-tabs" role="tablist">` +
      `<button type="button" class="ba-result-tab${this._activeResultTab === 'resonance' ? ' active' : ''}" data-ba-result-tab="resonance">` +
      `共振总览 <span class="lm-filter-cnt">${resonanceAll.length}${multiHitCnt ? ` · 共振${multiHitCnt}` : ''}</span></button>` +
      availableStrats
        .map((k) => {
          const blk = strategies[k];
          const active = this._activeResultTab === k ? ' active' : '';
          return `<button type="button" class="ba-result-tab${active}" data-ba-result-tab="${k}">${labels[k]} <span class="lm-filter-cnt">${blk.total || 0}</span></button>`;
        })
        .join('') +
      `</div>`;

    const isRes = this._activeResultTab === 'resonance';
    const curBlock = !isRes ? strategies[this._activeResultTab] : null;
    const rawItems = isRes ? resonanceAll : (curBlock && curBlock.items) || [];
    const shownItems = this.filterAndSortRows(rawItems, isRes, this._activeResultTab, boardFallback);

    const f = this._resultFilter;
    const gateAvailable = this.hasAnyGateData(payload);
    const chip = (mode, label) =>
      `<button type="button" class="lm-filter-chip${f.mode === mode ? ' active' : ''}" data-ba-filter-mode="${mode}">${label}</button>`;
    const gateChip = `<button type="button" class="lm-filter-chip${f.gateAllocOnly && gateAvailable ? ' active' : ''}" data-ba-gate-alloc="1"${gateAvailable ? '' : ' disabled title="当日闸门未评估"'}>仅可配板${gateAvailable ? '' : '(未评估)'}</button>`;
    const filterBar = `<div class="lm-filter-bar">
      <div class="lm-filter-chips">
        ${chip('all', `全部(${rawItems.length})`)}
        ${isRes ? chip('multi', `共振≥2(${multiHitCnt})`) : ''}
        ${chip('roles', '仅龙头/中军')}
        ${gateChip}
      </div>
      <div class="lm-filter-right">
        <input type="search" id="baResultSearch" class="lm-filter-search" placeholder="筛选代码 / 名称 / 板块…" value="${this.escAttr(f.search)}">
        <span class="lm-filter-summary">显示 ${shownItems.length} / ${rawItems.length} 只</span>
      </div>
    </div>`;

    let bodyHtml = '';
    if (isRes) {
      bodyHtml = this.renderResonanceTable(shownItems, boardFallback);
    } else if (curBlock) {
      bodyHtml =
        this.renderTable(this._activeResultTab, shownItems, false, boardFallback) +
        (this._activeResultTab === 'sbbr' && (curBlock.watch_items || []).length
          ? `<details class="ba-watch"><summary>筑底关注 ${curBlock.watch_total || 0}（不计入共振命中数）</summary>${this.renderTable(this._activeResultTab, curBlock.watch_items || [], true, boardFallback)}</details>`
          : '');
    } else {
      bodyHtml = '<p class="ba-empty">无策略结果</p>';
    }

    host.innerHTML = errHtml + tabsHtml + filterBar + bodyHtml;
  },

  renderTable(strategy, items, watchOnly, boardFallback) {
    if (!items.length) {
      return '<p class="ba-empty">暂无命中</p>';
    }
    const rows = items
      .map((row) => {
        const code = row.code || row.stock_code || '';
        const name = row.name || row.stock_name || '';
        const checked = this._resultSelectedCodes.has(String(code)) ? ' checked' : '';
        const advice = row.trade_advice || {};
        const ref = advice.reference_levels || {};
        const roles = this.renderRoleTags(row.role_tags);
        const hit = this.hitLabel(strategy, row);
        const scoreDisp = this.scoreDisplay(strategy, row);
        const scoreTip = this.scoreHoverTip(strategy, row, hit);
        const lastClose = this.fmtPrice2(
          row.price_for_distance ?? row.last_close ?? row.close ?? ref.last_close ?? row.latest_price
        );
        const buy = advice.buy_zone?.label || advice.summary?.split('；')[0] || '--';
        const sell =
          advice.stop_zone?.label ||
          (advice.sell_triggers || []).map((x) => x.label).join('；') ||
          '--';
        const action = advice.action || 'watch';
        const boardName = this.boardLabelForRow(row, boardFallback);
        const gateMini = this.gateMiniBadgesHtml(row, this.lastResult);
        const scoreHint =
          scoreDisp && scoreDisp !== '--'
            ? `<span class="ba-hit-score">${this.esc(scoreDisp)}</span>`
            : '';
        const analysisHref = (window.StockTradeLink && window.StockTradeLink.buildHref)
          ? window.StockTradeLink.buildHref(code, name, { tab: 'analysis' })
          : `stock.html?tab=analysis&code=${encodeURIComponent(code)}${name ? `&name=${encodeURIComponent(name)}` : ''}`;
        return `<tr title="${this.escAttr(scoreTip)}">
          <td class="lm-td-chk"><input type="checkbox" class="ba-row-chk" value="${this.escAttr(code)}"${checked}></td>
          <td><a class="ba-stock-code-link" href="${this.escAttr(analysisHref)}" target="_blank" rel="noopener noreferrer" title="打开个股分析">${this.esc(code)}</a><div class="ba-muted">${this.esc(name)}</div></td>
          <td class="ba-boards" title="${this.escAttr(boardName)}">${this.esc(boardName || '--')}${gateMini}</td>
          <td class="ba-num">${lastClose}</td>
          <td class="ba-role-cell">${roles}</td>
          <td>
            <span class="ba-hit-wrap" title="${this.escAttr(scoreTip)}">
              <span class="ba-hit ba-hit--${this.escAttr(action)}">${this.esc(hit)}</span>
              ${scoreHint}
            </span>
          </td>
          <td class="ba-advice-compact"><div>${this.esc(buy)}</div><div class="ba-advice-sell">防: ${this.esc(sell)}</div></td>
          ${this.levelCellHtml(row, 'support', false, strategy)}
          ${this.levelCellHtml(row, 'resistance', true, strategy)}
          <td>${this.actionMenuHtml(code, strategy, watchOnly ? '筑底' : '')}</td>
        </tr>`;
      })
      .join('');
    const f = this._resultFilter;
    const arrow = (k) =>
      `<span class="lm-sort-arrow">${f.sortKey === k ? (f.sortDir === 'asc' ? '▲' : '▼') : '⇅'}</span>`;
    const allChecked = items.length > 0 && items.every((r) => this._resultSelectedCodes.has(String(r.code || r.stock_code || '')));
    return `<div class="ba-table-wrap"><table class="ba-table">
      <thead><tr>
        <th class="lm-th-chk"><input type="checkbox" id="baTableSelectAll"${allChecked ? ' checked' : ''} title="全选当前列表"></th>
        <th>股票</th><th>板块名</th>
        <th class="lm-sortable-th${f.sortKey === 'last_close' ? ' lm-sorted' : ''}" data-ba-sort-key="last_close">收盘 ${arrow('last_close')}</th>
        <th>角色</th>
        <th class="lm-sortable-th${f.sortKey === 'score' ? ' lm-sorted' : ''}" data-ba-sort-key="score">命中/得分 ${arrow('score')}</th>
        <th>买卖建议</th>
        <th class="lm-sortable-th${f.sortKey === 'nearest_support_dist_pct' ? ' lm-sorted' : ''}" data-ba-sort-key="nearest_support_dist_pct">最近支撑 ${arrow('nearest_support_dist_pct')}</th>
        <th>最近压力</th><th>操作</th>
      </tr></thead>
      <tbody>${rows}</tbody>
    </table></div>`;
  },

  fmtPrice2(v) {
    if (v == null || v === '' || isNaN(Number(v))) return '--';
    return Number(v).toFixed(2);
  },

  /** 表格「角色」列：龙头红底 / 中军橙边，对齐短线角色标签 */
  renderRoleTags(tags) {
    const list = Array.isArray(tags) ? tags : [];
    if (!list.length) return '<span class="ba-muted">--</span>';
    return list
      .map((t) => {
        const id = typeof t === 'string' ? t : t.id || t.label || '';
        const label = typeof t === 'string' ? t : t.label || t.id || '';
        const sid = String(id).toLowerCase();
        const text = String(label || id);
        let cls = 'ba-role-pill ba-role-pill--sm';
        if (sid === 'board_leader' || sid === 'leader' || text === '龙头') cls += ' ba-role-pill--leader';
        else if (sid === 'mid' || sid === 'board_mid' || text === '中军') cls += ' ba-role-pill--mid';
        else cls += ' ba-role-pill--other';
        return `<span class="${cls}">${this.esc(text)}</span>`;
      })
      .join(' ');
  },

  refHoverTip(ref, summary) {
    const lines = [];
    if (summary) lines.push(String(summary));
    const fib = ref && ref.fibonacci;
    if (fib) {
      const method = fib.anchor_method === 'zigzag_fractal' ? 'ZigZag' : fib.anchor_method || '';
      if (fib.swing_high != null || fib.swing_low != null) {
        const hi = `${this.fmtPrice2(fib.swing_high)}${fib.swing_high_date ? `（${fib.swing_high_date}）` : ''}`;
        const lo = `${this.fmtPrice2(fib.swing_low)}${fib.swing_low_date ? `（${fib.swing_low_date}）` : ''}`;
        lines.push(`Fib锚点${method ? `(${method})` : ''}: 高点 ${hi} / 低点 ${lo}`);
      }
      if (fib.depth_pct != null) {
        lines.push(`ZigZag深度: ${(Number(fib.depth_pct) * 100).toFixed(1)}%`);
      }
      if (fib.bar_span != null || fib.min_swing_bars != null) {
        lines.push(
          `ZigZag波段跨度: ${fib.bar_span != null ? fib.bar_span : '--'} 根` +
            (fib.min_swing_bars != null ? `（下限 ${fib.min_swing_bars}）` : '') +
            (fib.skipped_short_leg ? '；已跳过过短腿' : '')
        );
      }
      if (Array.isArray(fib.retracements) && fib.retracements.length) {
        const parts = fib.retracements.map(
          (x) => `${x.ratio}=${this.fmtPrice2(x.price)}`
        );
        lines.push('Fib回撤: ' + parts.join(', '));
      }
      if (Array.isArray(fib.extensions) && fib.extensions.length) {
        lines.push(
          'Fib扩展: ' + fib.extensions.map((x) => `${x.ratio}=${this.fmtPrice2(x.price)}`).join(', ')
        );
      }
    }
    const cam = ref && ref.camarilla;
    if (cam) {
      lines.push(
        `Camarilla: R4=${this.fmtPrice2(cam.R4)} R3=${this.fmtPrice2(cam.R3)} R2=${this.fmtPrice2(cam.R2)} R1=${this.fmtPrice2(cam.R1)}` +
          ` S1=${this.fmtPrice2(cam.S1)} S2=${this.fmtPrice2(cam.S2)} S3=${this.fmtPrice2(cam.S3)} S4=${this.fmtPrice2(cam.S4)}`
      );
    }
    const p = ref && ref.pivot;
    if (p && p.P != null) {
      lines.push(
        `经典Pivot: P=${this.fmtPrice2(p.P)} R1=${this.fmtPrice2(p.R1)} R2=${this.fmtPrice2(p.R2)} R3=${this.fmtPrice2(p.R3)} S1=${this.fmtPrice2(p.S1)} S2=${this.fmtPrice2(p.S2)} S3=${this.fmtPrice2(p.S3)}`
      );
    }
    const ap = ref && ref.atr_pivot;
    if (ap && ap.atr != null) {
      lines.push(
        `ATR带: ATR=${this.fmtPrice2(ap.atr)} R1=${this.fmtPrice2(ap.R1)} S1=${this.fmtPrice2(ap.S1)} R2=${this.fmtPrice2(ap.R2)} S2=${this.fmtPrice2(ap.S2)}`
      );
    }
    const vp = ref && ref.volume_profile;
    if (vp && vp.ok) {
      lines.push(
        `VP: POC=${this.fmtPrice2(vp.poc)} VAL=${this.fmtPrice2(vp.val)} VAH=${this.fmtPrice2(vp.vah)}` +
          ` 最近支撑=${this.fmtPrice2(ref.nearest_vp_support ?? vp.nearest_support)}` +
          ` 最近压力=${this.fmtPrice2(ref.nearest_vp_resistance ?? vp.nearest_resistance)}` +
          (vp.lookback != null ? `（回看${vp.lookback}日）` : '')
      );
    }
    const conf = ref && ref.confluence_zones;
    if (conf && conf.ok) {
      const fmtZ = (z) =>
        z
          ? `${this.fmtPrice2(z.center)}[${this.fmtPrice2(z.low)}–${this.fmtPrice2(z.high)}]·${(z.sources || []).join('+')}`
          : '--';
      lines.push(
        `共振带: 支撑 ${fmtZ(conf.nearest_support_zone)} / 压力 ${fmtZ(conf.nearest_resistance_zone)}`
      );
    }
    return lines.join('\n') || '暂无参考价';
  },

  hitLabel(strategy, row) {
    if (strategy === 'gms') {
      return row.buy_type || (row.left_buy_signal ? '左侧' : row.right_buy_signal ? '右侧' : 'GMS');
    }
    if (strategy === 'urt') return row.buy_signal ? '买点' : '--';
    if (strategy === 'sbbr') {
      if (row.entry_signal) return '入场';
      if (row.bottom_matched) return '筑底';
      return 'SBBR';
    }
    if (strategy === 'rpe') {
      const raw = String(row.signal_type || '').trim();
      const t = raw.toLowerCase();
      const isLead = raw.includes('领涨') || t === 'lead' || t === 'leading' || t === 'rpe_lead';
      const isCatch =
        raw.includes('补涨') || t === 'catch_up' || t === 'catchup' || t === 'rpe_catch_up';
      if (isLead) return '领涨观察';
      if (isCatch) return row.watch_only && !row.entry_signal ? '补涨观察' : '补涨';
      if (row.watch_only) {
        const z = this.asFloat(row.z_score ?? row.zscore ?? row.relative_z);
        if (z != null && z < 0) return '补涨观察';
        return '领涨观察';
      }
      if (row.entry_signal) return '补涨';
      return raw || 'RPE';
    }
    return strategy;
  },

  asFloat(v) {
    if (v == null || v === '') return null;
    const n = Number(v);
    return Number.isFinite(n) ? n : null;
  },

  pickScore(strategy, row) {
    if (!row) return null;
    if (strategy === 'gms') return this.asFloat(row.score_total);
    if (strategy === 'urt') {
      for (const k of ['score_total', 'total_score', 'score']) {
        const sc = this.asFloat(row[k]);
        if (sc != null) return sc;
      }
      return null;
    }
    if (strategy === 'sbbr') return this.asFloat(row.volume_ratio);
    if (strategy === 'rpe') {
      for (const k of ['z_score', 'zscore', 'score', 'relative_z']) {
        const sc = this.asFloat(row[k]);
        if (sc != null) return sc;
      }
      return null;
    }
    return null;
  },

  scoreDisplay(strategy, row) {
    const score = this.pickScore(strategy, row);
    if (strategy === 'gms') return score != null ? `总分 ${score.toFixed(1)}` : '--';
    if (strategy === 'urt') return score != null ? `得分 ${score.toFixed(1)}` : '--';
    if (strategy === 'sbbr') {
      const tags = [];
      if (row) {
        if (row.size_ok) tags.push('做小✓');
        else if (row.size_ok === false) tags.push('做小✗');
        if (row.bottom_matched) tags.push('筑底✓');
        if (row.entry_signal) tags.push('入场✓');
        if (score != null) tags.push(`量比 ${score.toFixed(2)}`);
      }
      return tags.length ? tags.join(' · ') : '--';
    }
    if (strategy === 'rpe') {
      if (score != null) return `Z=${score.toFixed(2)}`;
      if (row && row.signal_type) return String(row.signal_type);
      return '--';
    }
    return score != null ? String(score) : '--';
  },

  scoreHoverTip(strategy, row, hitLabel) {
    const lines = [];
    if (hitLabel) lines.push(`命中：${hitLabel}`);
    const score = this.pickScore(strategy, row);
    if (strategy === 'gms') {
      if (score != null) lines.push(`GMS 总分：${score.toFixed(1)}`);
      const acc = this.asFloat(row && row.score_accumulation);
      const mom = this.asFloat(row && row.score_momentum);
      if (acc != null) lines.push(`蓄势分：${acc.toFixed(1)}`);
      if (mom != null) lines.push(`动量分：${mom.toFixed(1)}`);
      const strength = row && row.signal_strength;
      if (strength != null && strength !== '') lines.push(`信号强度：${strength}`);
    } else if (strategy === 'urt') {
      if (score != null) lines.push(`URT 得分：${score.toFixed(1)}`);
    } else if (strategy === 'sbbr') {
      lines.push(this.scoreDisplay('sbbr', row));
    } else if (strategy === 'rpe') {
      lines.push(this.scoreDisplay('rpe', row));
    }
    if (lines.length <= 1 && score == null) lines.push('暂无得分字段');
    return lines.filter(Boolean).join('\n');
  },

  pdfFilename() {
    const d = new Date();
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, '0');
    const day = String(d.getDate()).padStart(2, '0');
    return `板块分析_${y}${m}${day}.pdf`;
  },

  roleTextForPdf(row) {
    const tags = Array.isArray(row.role_tags) ? row.role_tags : [];
    if (!tags.length) return '--';
    return tags
      .map((t) => (typeof t === 'string' ? t : t.label || t.id || ''))
      .filter(Boolean)
      .join('/');
  },

  buildPdfStrategyTable(strategy, items, boardFallback) {
    if (!items.length) return '<p class="ba-pdf-empty">暂无命中</p>';
    const rows = items
      .map((row) => {
        const code = row.code || row.stock_code || '';
        const name = row.name || row.stock_name || '';
        const boardName = this.boardLabelForRow(row, boardFallback);
        const hit = this.hitLabel(strategy, row);
        const score = this.scoreDisplay(strategy, row);
        const lastClose = this.fmtPrice2(
          row.last_close ?? row.close ?? row.trade_advice?.reference_levels?.last_close ?? row.latest_price
        );
        const roles = this.roleTextForPdf(row);
        const advice = row.trade_advice || {};
        const buy = advice.buy_zone?.label || advice.summary?.split('；')[0] || '--';
        const sell =
          advice.stop_zone?.label ||
          (advice.sell_triggers || []).map((x) => x.label).join('；') ||
          '--';
        return `<tr>
          <td>${this.esc(code)}<br/><span class="m">${this.esc(name)}</span></td>
          <td>${this.esc(boardName || '--')}</td>
          <td>${this.esc(hit)}</td>
          <td>${this.esc(score)}</td>
          <td>${lastClose}</td>
          <td>${this.esc(roles)}</td>
          <td>${this.esc(buy)}</td>
          <td>${this.esc(sell)}</td>
        </tr>`;
      })
      .join('');
    return `<table>
      <thead><tr>
        <th>股票</th><th>板块名</th><th>命中</th><th>得分</th><th>最新收盘</th><th>角色</th><th>买点建议</th><th>卖点/防守</th>
      </tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
  },

  buildPdfHtml() {
    const payload = this.lastResult || {};
    const board = payload.board || {};
    const boardFallback = this.defaultBoardLabel(payload);
    const kindLabel = this.boardKind === 'concept' ? '概念板块' : '行业板块';
    const strategies = payload.strategies || {};
    const errors = payload.errors || {};
    const order = ['gms', 'urt', 'sbbr', 'rpe'];
    const labels = { gms: 'GMS', urt: 'URT', sbbr: 'SBBR', rpe: 'RPE' };
    const metaParts = [];
    metaParts.push(`类型：${kindLabel}`);
    if (board.multi_boards) {
      const n = board.board_count != null ? board.board_count : (board.selected_board_codes || []).length;
      metaParts.push(`已选板块：${n}`);
    } else {
      metaParts.push(`板块：${board.board_name || board.board_code || '--'}`);
      if (board.board_code) metaParts.push(`代码：${board.board_code}`);
    }
    const memberN =
      board.stock_count != null ? board.stock_count : payload.member_count != null ? payload.member_count : '--';
    metaParts.push(`成分池：${memberN}`);
    if (board.board_env_label) metaParts.push(`环境：${board.board_env_label}`);
    if (payload.asof) metaParts.push(`分析时间：${payload.asof}`);

    const selectedNames = (this.selectedBoardCodes || [])
      .map((c) => {
        const b = this.boardByCode(c);
        return b ? `${b.board_name || c}（${c}）` : c;
      })
      .join('、');

    const rolesHost = document.getElementById('baRolesHost');
    let rolesHtml = '';
    if (rolesHost && rolesHost.innerHTML.trim()) {
      // 纯文本友好：去掉链接，保留文字
      const clone = rolesHost.cloneNode(true);
      clone.querySelectorAll('a').forEach((a) => {
        const span = document.createElement('span');
        span.textContent = a.textContent || '';
        a.replaceWith(span);
      });
      rolesHtml = clone.innerHTML;
    } else {
      rolesHtml = '<p class="ba-pdf-empty">暂无短线角色</p>';
    }

    const resonanceList = this.buildResonanceRows(payload);
    let resonanceHtml = '';
    if (resonanceList.length) {
      const rRows = resonanceList
        .map((rec) => {
          const bName = this.boardLabelForRow(rec, boardFallback);
          const tags = rec.hit_strategies
            .map((h) => `${h.strategy.toUpperCase()} ${h.hit}${h.score && h.score !== '--' ? `(${h.score})` : ''}`)
            .join('；');
          return `<tr>
            <td>${this.esc(rec.code)}<br/><span class="m">${this.esc(rec.name)}</span></td>
            <td>${this.esc(bName || '--')}</td>
            <td>${this.fmtPrice2(rec.last_close)}</td>
            <td>${this.esc(this.roleTextForPdf(rec))}</td>
            <td><b>${rec.hit_count}</b></td>
            <td>${this.esc(tags)}</td>
            <td>${this.esc(rec.advices.slice(0, 2).join('；') || '--')}</td>
          </tr>`;
        })
        .join('');
      resonanceHtml = `<section class="sec">
        <h2>多策略共振汇总（${resonanceList.length} 只；SBBR 筑底关注不计入命中数）</h2>
        <table>
          <thead><tr><th>股票</th><th>板块名</th><th>最新收盘</th><th>角色</th><th>命中数</th><th>命中策略与得分</th><th>分策略买点摘要</th></tr></thead>
          <tbody>${rRows}</tbody>
        </table>
      </section>`;
    }

    let strategyHtml = '';
    for (const key of order) {
      if (!strategies[key]) continue;
      const block = strategies[key];
      const err = errors[key];
      strategyHtml += `<section class="sec">
        <h2>${labels[key]} 策略命中（${block.total || 0}）
          ${err ? `<span class="err">（${this.esc(err)}）</span>` : ''}
        </h2>
        ${this.buildPdfStrategyTable(key, block.items || [], boardFallback)}
        ${
          key === 'sbbr' && (block.watch_items || []).length
            ? `<h3>筑底关注（${block.watch_total || 0}）</h3>${this.buildPdfStrategyTable(key, block.watch_items || [], boardFallback)}`
            : ''
        }
      </section>`;
    }
    if (!strategyHtml) strategyHtml = '<p class="ba-pdf-empty">无策略结果</p>';

    const title = this.pdfFilename().replace(/\.pdf$/i, '');
    return `<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8"/>
<title>${this.esc(title)}</title>
<style>
  @page { size: A4 landscape; margin: 10mm; }
  * { box-sizing: border-box; }
  html, body { margin: 0; padding: 0; }
  body {
    font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans SC", sans-serif;
    color: #0f172a;
    font-size: 11px;
    line-height: 1.45;
    padding: 12px 16px;
    background: #fff;
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
  }
  h1 { font-size: 18px; margin: 0 0 8px; }
  h2 { font-size: 13px; margin: 14px 0 6px; color: #1e40af; border-bottom: 1px solid #bfdbfe; padding-bottom: 4px; }
  h3 { font-size: 12px; margin: 10px 0 6px; color: #475569; }
  .meta { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 8px 10px; margin-bottom: 10px; line-height: 1.55; }
  .meta div { margin: 2px 0; }
  .roles { border: 1px solid #e5e7eb; border-radius: 6px; padding: 8px 10px; margin-bottom: 10px; }
  .roles .ba-short-roles { margin-bottom: 6px; }
  .roles .ba-role-pill { display: inline-block; margin: 2px 4px 2px 0; padding: 1px 6px; border: 1px solid #ddd; border-radius: 3px; }
  .roles .ba-short-roles-board { font-weight: 700; }
  table { width: 100%; border-collapse: collapse; margin-bottom: 8px; table-layout: fixed; font-size: 10px; }
  th, td { border: 1px solid #e2e8f0; padding: 4px 5px; text-align: left; vertical-align: top; word-wrap: break-word; overflow-wrap: anywhere; }
  th { background: #f1f5f9; font-weight: 600; }
  .m { color: #64748b; font-size: 10px; }
  .err { color: #b91c1c; font-weight: normal; }
  .ba-pdf-empty { color: #94a3b8; }
  .sec { page-break-inside: avoid; }
  .print-hint {
    margin: 0 0 10px;
    padding: 8px 10px;
    background: #eff6ff;
    border: 1px solid #bfdbfe;
    border-radius: 6px;
    color: #1e3a8a;
    font-size: 12px;
  }
  @media print {
    body { padding: 0; }
    .print-hint { display: none !important; }
    .sec { page-break-inside: auto; }
    tr { page-break-inside: avoid; }
    thead { display: table-header-group; }
  }
</style></head><body>
  <p class="print-hint">请在打印对话框中选择「另存为 PDF / Microsoft Print to PDF」，纸张建议横向 A4。关闭本页不影响分析结果。</p>
  <h1>板块分析结果</h1>
  <div class="meta">
    ${metaParts.map((p) => `<div>${this.esc(p)}</div>`).join('')}
    ${selectedNames ? `<div>所选：${this.esc(selectedNames)}</div>` : ''}
  </div>
  <h2>各板短线角色</h2>
  <div class="roles">${rolesHtml}</div>
  ${resonanceHtml}
  ${strategyHtml}
</body></html>`;
  },

  /**
   * 兜底：新窗口打开完整 HTML，走系统打印 →「另存为 PDF」。
   * 仅在结构化 jsPDF 导出失败时使用。
   */
  exportViaPrint(html, filename) {
    const w = window.open('', '_blank');
    if (!w) {
      if (window.CommonUtils) {
        CommonUtils.showToast('浏览器拦截了弹窗，请允许后重试，再点「导出 PDF」', 'warning');
      }
      return false;
    }
    w.document.open();
    w.document.write(html);
    w.document.close();
    w.document.title = filename.replace(/\.pdf$/i, '');
    // 等样式与字体就绪后再调打印，减少空白首页
    const triggerPrint = () => {
      try {
        w.focus();
        w.print();
      } catch (e) {
        console.warn(e);
      }
    };
    if (w.document.fonts && w.document.fonts.ready) {
      w.document.fonts.ready.then(() => setTimeout(triggerPrint, 80)).catch(() => setTimeout(triggerPrint, 350));
    } else {
      setTimeout(triggerPrint, 350);
    }
    return true;
  },

  async exportPdf() {
    if (!this.lastResult || !this.lastResult.strategies) {
      if (window.CommonUtils) CommonUtils.showToast('请先完成板块分析再导出', 'warning');
      return;
    }
    const btn = this.exportPdfBtnEl();
    const filename = this.pdfFilename();
    if (btn) {
      btn.disabled = true;
      btn.classList.add('ba-exporting');
      btn.textContent = '导出中…';
    }
    try {
      if (!window.BoardAnalysisPdf || typeof BoardAnalysisPdf.exportFromHost !== 'function') {
        throw new Error('PDF 导出模块未加载');
      }
      const saved = await BoardAnalysisPdf.exportFromHost(this);
      if (window.CommonUtils) CommonUtils.showToast(`已导出 ${saved || filename}`, 'success');
    } catch (e) {
      console.warn('结构化 PDF 导出失败，回退打印', e);
      const html = this.buildPdfHtml();
      const ok = this.exportViaPrint(html, filename);
      const reason = (e && e.message) || String(e || '未知错误');
      if (window.CommonUtils) {
        if (ok) {
          CommonUtils.showToast(`结构化导出失败（${reason}），已打开打印预览作兜底`, 'warning');
        } else {
          CommonUtils.showToast(`导出失败：${reason}`, 'error');
        }
      }
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.classList.remove('ba-exporting');
        btn.textContent = '导出 PDF';
      }
    }
  },

  excelFilename() {
    const d = new Date();
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, '0');
    const day = String(d.getDate()).padStart(2, '0');
    const hh = String(d.getHours()).padStart(2, '0');
    const mm = String(d.getMinutes()).padStart(2, '0');
    const kindTag = this.boardKind === 'concept' ? '概念' : '行业';
    return `板块分析_${kindTag}_${y}-${m}-${day}_${hh}${mm}.xlsx`;
  },

  excelNum(v) {
    if (v == null || v === '' || isNaN(Number(v))) return '';
    return Math.round(Number(v) * 100) / 100;
  },

  excelCode(code) {
    return '\u2060' + String(code || '');
  },

  setSheetCols(ws, widths) {
    ws['!cols'] = widths.map((w) => ({ wch: w }));
  },

  freezeHeader(ws) {
    ws['!views'] = [{ state: 'frozen', ySplit: 1, topLeftCell: 'A2', activePane: 'bottomLeft', workbookViewId: 0 }];
  },

  flattenExportRow(strategy, row, listType, boardFallback) {
    const code = row.code || row.stock_code || '';
    const name = row.name || row.stock_name || '';
    const advice = row.trade_advice || {};
    const ref = advice.reference_levels || {};
    const st = row.structure && typeof row.structure === 'object' ? row.structure : {};
    const vp = ref.volume_profile && typeof ref.volume_profile === 'object' ? ref.volume_profile : {};
    const conf = ref.confluence_zones && typeof ref.confluence_zones === 'object' ? ref.confluence_zones : {};
    const boards = Array.isArray(row.boards) ? row.boards : [];
    const score = this.pickScore(strategy, row);
    const labels = { gms: 'GMS', urt: 'URT', sbbr: 'SBBR', rpe: 'RPE' };
    return {
      strategy,
      strategyLabel: labels[strategy] || String(strategy).toUpperCase(),
      listType,
      code,
      name,
      board_name: this.boardLabelForRow(row, boardFallback),
      boards,
      last_close: this.excelNum(
        row.last_close ?? row.close ?? ref.last_close ?? row.latest_price
      ),
      roles: this.roleTextForPdf(row),
      hit: this.hitLabel(strategy, row),
      score_text: this.scoreDisplay(strategy, row),
      score: score != null ? Math.round(score * 100) / 100 : '',
      buy: advice.buy_zone?.label || (advice.summary || '').split('；')[0] || '',
      sell:
        advice.stop_zone?.label ||
        (advice.sell_triggers || []).map((x) => x.label).join('；') ||
        '',
      kde_s: this.excelNum(advice.kde_support ?? row.nearest_support ?? st.nearest_support),
      kde_r: this.excelNum(advice.kde_resistance ?? row.nearest_resistance ?? st.nearest_resistance),
      box_s: this.excelNum(row.box_support ?? advice.box_support ?? st.box_support),
      box_r: this.excelNum(row.box_resistance ?? advice.box_resistance ?? st.box_resistance),
      near_s: this.excelNum(row.nearest_support_val),
      near_s_src: row.nearest_support_src || '',
      near_s_dist: this.excelNum(row.nearest_support_dist_pct),
      near_r: this.excelNum(row.nearest_resistance_val),
      near_r_src: row.nearest_resistance_src || '',
      near_r_dist: this.excelNum(row.nearest_resistance_dist_pct),
      fib_s: this.excelNum(ref.nearest_fib_support),
      fib_r: this.excelNum(ref.nearest_fib_resistance),
      cam_s: this.excelNum(ref.nearest_cam_support ?? ref.camarilla?.nearest_support),
      cam_r: this.excelNum(ref.nearest_cam_resistance ?? ref.camarilla?.nearest_resistance),
      vp_s: this.excelNum(ref.nearest_vp_support ?? vp.nearest_support ?? vp.val),
      vp_r: this.excelNum(ref.nearest_vp_resistance ?? vp.nearest_resistance ?? vp.vah),
      conf_s: this.excelNum(ref.nearest_confluence_support ?? conf.nearest_support_zone?.center),
      conf_r: this.excelNum(ref.nearest_confluence_resistance ?? conf.nearest_resistance_zone?.center),
      summary: advice.summary || '',
    };
  },

  collectExcelRows(payload) {
    const strategies = (payload && payload.strategies) || {};
    const boardFallback = this.defaultBoardLabel(payload);
    const order = ['gms', 'urt', 'sbbr', 'rpe'];
    const rows = [];
    for (const key of order) {
      if (!strategies[key]) continue;
      const block = strategies[key];
      (block.items || []).forEach((row) => {
        rows.push(this.flattenExportRow(key, row, '命中', boardFallback));
      });
      if (key === 'sbbr') {
        (block.watch_items || []).forEach((row) => {
          rows.push(this.flattenExportRow(key, row, '筑底关注', boardFallback));
        });
      }
    }
    return rows;
  },

  excelDetailHeaders() {
    return [
      '序号',
      '策略',
      '名单类型',
      '股票代码',
      '股票名称',
      '板块名',
      '最新收盘',
      '角色',
      '命中',
      '得分说明',
      '得分数',
      '买点建议',
      '卖点/防守',
      'KDE结构支撑',
      'KDE结构阻力',
      '箱体支撑',
      '箱体压力',
      '最近支撑',
      '支撑来源',
      '距支撑(%)',
      '最近压力',
      '压力来源',
      '距压力(%)',
      'Fib支撑',
      'Fib阻力',
      'Cam支撑',
      'Cam阻力',
      'VP支撑',
      'VP阻力',
      '共振支撑',
      '共振阻力',
      '建议摘要',
    ];
  },

  excelDetailWidths() {
    return [6, 8, 10, 12, 12, 22, 10, 10, 10, 18, 10, 22, 22, 12, 12, 10, 10, 10, 9, 10, 10, 9, 10, 10, 10, 10, 10, 10, 10, 10, 10, 36];
  },

  excelRowToAoa(r, idx) {
    return [
      idx + 1,
      r.strategyLabel,
      r.listType,
      this.excelCode(r.code),
      r.name || '',
      r.board_name || '',
      r.last_close,
      r.roles && r.roles !== '--' ? r.roles : '',
      r.hit && r.hit !== '--' ? r.hit : '',
      r.score_text && r.score_text !== '--' ? r.score_text : '',
      r.score,
      r.buy || '',
      r.sell || '',
      r.kde_s,
      r.kde_r,
      r.box_s,
      r.box_r,
      r.near_s,
      r.near_s_src,
      r.near_s_dist,
      r.near_r,
      r.near_r_src,
      r.near_r_dist,
      r.fib_s,
      r.fib_r,
      r.cam_s,
      r.cam_r,
      r.vp_s,
      r.vp_r,
      r.conf_s,
      r.conf_r,
      r.summary || '',
    ];
  },

  buildExcelBoardSummary(rows) {
    const map = new Map();
    const ensure = (code, name) => {
      const key = String(code || name || '').trim() || '--';
      if (!map.has(key)) {
        map.set(key, {
          board_code: code || '',
          board_name: name || code || '',
          gms: 0,
          urt: 0,
          sbbr: 0,
          sbbr_watch: 0,
          rpe: 0,
        });
      }
      return map.get(key);
    };
    (this.selectedBoardCodes || []).forEach((c) => {
      const b = this.boardByCode(c);
      ensure(c, b ? b.board_name || c : c);
    });
    rows.forEach((r) => {
      const boards = Array.isArray(r.boards) && r.boards.length
        ? r.boards
        : [{ board_name: r.board_name, board_code: '' }];
      boards.forEach((b) => {
        const rec = ensure(b.board_code || '', b.board_name || b.board_code || r.board_name || '');
        if (r.listType === '筑底关注') rec.sbbr_watch += 1;
        else if (r.strategy === 'gms') rec.gms += 1;
        else if (r.strategy === 'urt') rec.urt += 1;
        else if (r.strategy === 'sbbr') rec.sbbr += 1;
        else if (r.strategy === 'rpe') rec.rpe += 1;
      });
    });
    return [...map.values()].sort((a, b) =>
      String(a.board_name || '').localeCompare(String(b.board_name || ''), 'zh')
    );
  },

  async exportExcel() {
    if (!this.lastResult || !this.lastResult.strategies) {
      if (window.CommonUtils) CommonUtils.showToast('请先完成板块分析再导出', 'warning');
      return;
    }
    const btn = this.exportExcelBtnEl();
    const prevText = btn ? btn.textContent : '';
    if (btn) {
      btn.disabled = true;
      btn.classList.add('ba-exporting');
      btn.textContent = '导出中…';
    }
    try {
      if (typeof window.ensureSheetJsLoaded === 'function') {
        await window.ensureSheetJsLoaded();
      }
      if (typeof XLSX === 'undefined') {
        throw new Error('Excel 组件未加载，请刷新页面后重试');
      }

      const payload = this.lastResult;
      const board = payload.board || {};
      const rows = this.collectExcelRows(payload);
      const kindLabel = this.boardKind === 'concept' ? '概念板块' : '行业板块';
      const today = new Date();
      const dateStr = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`;
      const timeStr = `${String(today.getHours()).padStart(2, '0')}:${String(today.getMinutes()).padStart(2, '0')}`;
      const selectedNames = (this.selectedBoardCodes || [])
        .map((c) => {
          const b = this.boardByCode(c);
          return b ? `${b.board_name || c}（${c}）` : c;
        })
        .join('、');
      const memberN =
        board.stock_count != null
          ? board.stock_count
          : payload.member_count != null
            ? payload.member_count
            : '';
      const strategyCounts = ['gms', 'urt', 'sbbr', 'rpe']
        .filter((k) => payload.strategies && payload.strategies[k])
        .map((k) => {
          const block = payload.strategies[k];
          const n = (block.items || []).length;
          const w = k === 'sbbr' ? (block.watch_items || []).length : 0;
          return w ? `${k.toUpperCase()} ${n}（筑底关注 ${w}）` : `${k.toUpperCase()} ${n}`;
        })
        .join('；');

      const overview = [
        ['板块分析结果'],
        [],
        ['导出时间', `${dateStr} ${timeStr}`],
        ['板块类型', kindLabel],
        ['已选板块', selectedNames || board.board_name || ''],
        ['板块数', board.board_count != null ? board.board_count : (this.selectedBoardCodes || []).length],
        ['成分池', memberN],
        ['板环境', board.board_env_label || ''],
        ['分析时间', payload.asof || ''],
        ['明细行数', rows.length],
        ['各策略命中', strategyCounts],
        [],
        ['说明', '「明细」含已勾选策略的命中股；SBBR 筑底关注单独标注。价格与结构位与页面表格同口径，便于筛选排序。'],
      ];
      const wsOverview = XLSX.utils.aoa_to_sheet(overview);
      this.setSheetCols(wsOverview, [16, 72]);

      const detailAoa = [this.excelDetailHeaders()];
      rows.forEach((r, idx) => detailAoa.push(this.excelRowToAoa(r, idx)));
      const wsDetail = XLSX.utils.aoa_to_sheet(detailAoa);
      this.freezeHeader(wsDetail);
      this.setSheetCols(wsDetail, this.excelDetailWidths());

      const boards = this.buildExcelBoardSummary(rows);
      const sumAoa = [
        ['序号', '板块名称', '板块代码', 'GMS命中', 'URT命中', 'SBBR命中', 'SBBR筑底关注', 'RPE命中', '合计'],
      ];
      let totG = 0;
      let totU = 0;
      let totS = 0;
      let totW = 0;
      let totR = 0;
      boards.forEach((b, idx) => {
        const hitSum = (b.gms || 0) + (b.urt || 0) + (b.sbbr || 0) + (b.rpe || 0);
        totG += b.gms || 0;
        totU += b.urt || 0;
        totS += b.sbbr || 0;
        totW += b.sbbr_watch || 0;
        totR += b.rpe || 0;
        sumAoa.push([
          idx + 1,
          b.board_name || '',
          b.board_code || '',
          b.gms || 0,
          b.urt || 0,
          b.sbbr || 0,
          b.sbbr_watch || 0,
          b.rpe || 0,
          hitSum,
        ]);
      });
      sumAoa.push(['合计', '', '', totG, totU, totS, totW, totR, totG + totU + totS + totR]);
      const wsSum = XLSX.utils.aoa_to_sheet(sumAoa);
      this.freezeHeader(wsSum);
      this.setSheetCols(wsSum, [6, 20, 14, 10, 10, 10, 14, 10, 8]);

      const legend = [
        ['字段名', '说明'],
        ['策略', 'GMS / URT / SBBR / RPE，与页面勾选及命中分区一致'],
        ['名单类型', '命中=策略信号；筑底关注=SBBR 尚未入场的筑底观察'],
        ['股票代码', 'A 股代码（文本格式，保留前导零）'],
        ['板块名', '成分所属板块；多板并集时可能为多个名称'],
        ['最新收盘 / 结构位 / 参考价', '与页面表格同口径；空表示当时无有效数值'],
        ['角色', '短线龙头/中军等标签'],
        ['命中 / 得分说明 / 得分数', '命中标签与页面一致；得分数便于排序（GMS/URT 为分，SBBR 为量比，RPE 为 Z）'],
        ['买点建议 / 卖点/防守', '以策略与 KDE/箱体为主'],
        ['Fib / Cam / VP / 共振', '参考价，不作为主买卖依据'],
        ['板块汇总合计', '同一股票若同属多板，会在各板分别计数'],
      ];
      const wsLegend = XLSX.utils.aoa_to_sheet(legend);
      this.freezeHeader(wsLegend);
      this.setSheetCols(wsLegend, [22, 64]);

      const resonanceRows = this.buildResonanceRows(payload);
      const resAoa = [
        ['序号', '股票代码', '股票名称', '板块名', '最新收盘', '角色', '命中数', '命中策略与得分', '最近支撑', '支撑来源', '距支撑(%)', '最近压力', '压力来源', '距压力(%)', '分策略买点摘要'],
      ];
      resonanceRows.forEach((rec, idx) => {
        const pr = rec.primary_row || {};
        const stratTxt = rec.hit_strategies
          .map((h) => `${h.strategy.toUpperCase()} ${h.hit}${h.score && h.score !== '--' ? `(${h.score})` : ''}`)
          .join('；');
        resAoa.push([
          idx + 1,
          this.excelCode(rec.code),
          rec.name || '',
          this.boardLabelForRow(rec, this.defaultBoardLabel(payload)),
          this.excelNum(rec.last_close),
          this.roleTextForPdf(rec),
          rec.hit_count,
          stratTxt,
          this.excelNum(pr.nearest_support_val),
          pr.nearest_support_src || '',
          this.excelNum(pr.nearest_support_dist_pct),
          this.excelNum(pr.nearest_resistance_val),
          pr.nearest_resistance_src || '',
          this.excelNum(pr.nearest_resistance_dist_pct),
          rec.advices.slice(0, 2).join('；'),
        ]);
      });
      const wsRes = XLSX.utils.aoa_to_sheet(resAoa);
      this.freezeHeader(wsRes);
      this.setSheetCols(wsRes, [6, 12, 12, 22, 10, 10, 8, 34, 10, 9, 10, 10, 9, 10, 36]);

      const wb = XLSX.utils.book_new();
      XLSX.utils.book_append_sheet(wb, wsOverview, '概览');
      XLSX.utils.book_append_sheet(wb, wsRes, '共振总览');
      XLSX.utils.book_append_sheet(wb, wsDetail, '明细');
      XLSX.utils.book_append_sheet(wb, wsSum, '板块汇总');
      XLSX.utils.book_append_sheet(wb, wsLegend, '字段说明');

      const filename = this.excelFilename();
      XLSX.writeFile(wb, filename);
      if (window.CommonUtils) {
        CommonUtils.showToast(`已导出 ${rows.length} 条明细（${filename}）`, 'success');
      }
    } catch (e) {
      console.error(e);
      if (window.CommonUtils) CommonUtils.showToast((e && e.message) || '导出失败', 'error');
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.classList.remove('ba-exporting');
        btn.textContent = prevText || '导出 Excel';
      }
    }
  },

  async addObserve(strategy, code, name, btn, silent) {
    if (!code) return;
    const items = this.findRow(strategy, code);
    const snap = items ? { ...items, trade_advice: items.trade_advice } : {};
    const advice = snap.trade_advice || {};
    try {
      const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
      const res = await fetchFn(`${this.API_BASE_URL}/api/analysis/board-signals/observe`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          strategy,
          code,
          name,
          market: 'CN',
          signal_date: snap.search_date || snap.signal_date || snap.date || null,
          note: advice.summary || '',
          snapshot: snap,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.success === false) {
        throw new Error(data.message || data.detail || `加入失败 ${res.status}`);
      }
      if (btn) {
        btn.disabled = true;
        btn.textContent = data.duplicated ? '已观察' : '已加入';
      }
      if (!silent && window.CommonUtils) {
        CommonUtils.showToast(data.duplicated ? '已在观察池中' : '已加入交易观察', 'success');
      }
    } catch (e) {
      if (!silent && window.CommonUtils) CommonUtils.showToast(e.message || '加入观察失败', 'error');
    }
  },

  findRow(strategy, code) {
    const block = (this.lastResult && this.lastResult.strategies && this.lastResult.strategies[strategy]) || {};
    const all = [...(block.items || []), ...(block.watch_items || [])];
    return all.find((r) => String(r.code || r.stock_code) === String(code));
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

window.BoardAnalysis = BoardAnalysis;
