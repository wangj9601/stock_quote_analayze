/**
 * 分析频道 · 统一板块分析工作台共享壳层（双模式：聚焦龙头中军 / 全成分全景）
 * - 单套行业/概念目录、唯一选板弹窗 #baBoardPickerModal、共享短线角色条 #baRolesHost
 * - 默认激活「聚焦龙头中军」；「全成分全景」引擎（board_analysis.js + board_analysis_pdf.js）按需懒加载
 * - 双模式内存缓存、权限隔离与单边自动降级、URL 深链预选、护栏一键原地切模式
 */
const BoardWorkspace = {
  API_BASE_URL: typeof API_BASE_URL !== 'undefined' ? API_BASE_URL : '',
  MODE_STORAGE_KEY: 'bw_mode_v1',
  STRAT_STORAGE_KEY: 'ba_strategies_v1',
  MAX_BOARDS: 200,

  mode: 'leader_mid', // 'leader_mid' | 'full'
  boardKind: 'industry', // 'industry' | 'concept'
  roleMode: 'today', // 'today' | 'recent_5d'
  industryCatalog: [],
  conceptCatalog: [],
  /** @type {string[]} */
  selectedBoardCodes: [],
  catalogsLoaded: false,
  _catalogsPromise: null,
  _pickerDraft: new Set(),
  _pickerStrongOnly: false,
  _searchDebounceTimer: null,
  _sortedCatalogCache: { industry: null, concept: null },
  _urlDeepLinkApplied: false,
  _initialized: false,
  _fullEngineLoading: false,

  /** 双模式内存结果缓存，切换模式且参数未变时直接秒切 */
  modeCache: {
    leader_mid: { key: '', hasData: false },
    full: { key: '', hasData: false },
  },

  /* ---------- 纯函数（便于单元测试断言） ---------- */

  buildCacheKey(opts) {
    const o = opts || {};
    const kind = o.boardKind === 'concept' ? 'concept' : 'industry';
    const codes = Array.isArray(o.boardCodes)
      ? Array.from(new Set(o.boardCodes.map((c) => String(c || '').trim()).filter(Boolean))).sort()
      : [];
    const strats = Array.isArray(o.strategies)
      ? Array.from(new Set(o.strategies.map((s) => String(s || '').trim().toLowerCase()).filter(Boolean))).sort()
      : [];
    const rMode = o.mode === 'leader_mid' ? (o.roleMode === 'recent_5d' ? 'recent_5d' : 'today') : '';
    return `${kind}|${codes.join(',')}|${strats.join(',')}|${rMode}`;
  },

  resolveAllowedMode(opts) {
    const o = opts || {};
    const canLeader = o.canLeader !== false;
    const canFull = o.canFull !== false;
    const preferred = o.preferred === 'full' ? 'full' : o.preferred === 'leader_mid' ? 'leader_mid' : '';
    if (canLeader && !canFull) return 'leader_mid';
    if (!canLeader && canFull) return 'full';
    if (!canLeader && !canFull) return 'leader_mid';
    if (preferred === 'full' || preferred === 'leader_mid') return preferred;
    return 'leader_mid';
  },

  /* ---------- 权限辅助 ---------- */

  hasPerm(code) {
    if (!code) return true;
    try {
      if (window.PermissionEngine && typeof PermissionEngine.has === 'function') {
        if (PermissionEngine._initialized || (PermissionEngine.permissions && PermissionEngine.permissions.size > 0)) {
          return !!PermissionEngine.has(code);
        }
      }
    } catch (_) { /* ignore */ }
    return true;
  },

  canUseLeaderMid() {
    return this.hasPerm('channel.analyze.tab.leader_mid');
  },

  canUseFull() {
    return this.hasPerm('channel.analyze.tab.board');
  },

  canRunCurrentMode() {
    return this.mode === 'full'
      ? this.hasPerm('channel.analyze.tab.board.btn.run')
      : this.hasPerm('channel.analyze.tab.leader_mid.btn.run');
  },

  /* ---------- 偏好与当前状态 ---------- */

  currentCacheKey(targetMode) {
    return this.buildCacheKey({
      mode: targetMode || this.mode,
      boardKind: this.boardKind,
      boardCodes: this.selectedBoardCodes,
      strategies: this.selectedStrategies(),
      roleMode: this.roleMode,
    });
  },

  markModeResultValid(mode) {
    const m = mode === 'full' ? 'full' : 'leader_mid';
    this.modeCache[m] = { key: this.currentCacheKey(m), hasData: true };
  },

  isModeResultValid(mode) {
    const m = mode === 'full' ? 'full' : 'leader_mid';
    const entry = this.modeCache[m];
    return !!(entry && entry.hasData && entry.key === this.currentCacheKey(m));
  },

  invalidateModeCache(modes) {
    const list = modes || ['leader_mid', 'full'];
    list.forEach((m) => {
      if (this.modeCache[m]) this.modeCache[m] = { key: '', hasData: false };
    });
  },

  loadPrefs() {
    try {
      const rawStrats = localStorage.getItem(this.STRAT_STORAGE_KEY) || localStorage.getItem('lm_strategies_v1');
      if (rawStrats) {
        const arr = JSON.parse(rawStrats);
        if (Array.isArray(arr) && arr.length) {
          const set = new Set(arr.map((x) => String(x).toLowerCase()));
          document.querySelectorAll('input[name="baStrategy"]').forEach((cb) => {
            cb.checked = set.has(String(cb.value || '').toLowerCase());
          });
        }
      }
    } catch (_) { /* ignore */ }
    let savedMode = '';
    try {
      const m = localStorage.getItem(this.MODE_STORAGE_KEY);
      if (m === 'full' || m === 'leader_mid') savedMode = m;
    } catch (_) { /* ignore */ }
    return { savedMode };
  },

  saveStrategyPrefs() {
    try {
      const list = this.selectedStrategies();
      if (list.length) {
        localStorage.setItem(this.STRAT_STORAGE_KEY, JSON.stringify(list));
      }
    } catch (_) { /* ignore */ }
  },

  saveModePref(mode) {
    try {
      if (mode === 'full' || mode === 'leader_mid') {
        localStorage.setItem(this.MODE_STORAGE_KEY, mode);
      }
    } catch (_) { /* ignore */ }
  },

  selectedStrategies() {
    return [...document.querySelectorAll('input[name="baStrategy"]:checked')]
      .map((cb) => String(cb.value || '').trim().toLowerCase())
      .filter(Boolean);
  },

  selectedRoleMode() {
    const checked = document.querySelector('input[name="bwRoleMode"]:checked');
    return checked && checked.value === 'recent_5d' ? 'recent_5d' : 'today';
  },

  includeNeutralSelected() {
    return !!document.getElementById('baIncludeNeutral')?.checked;
  },

  selectOpts() {
    return { includeNeutral: this.includeNeutralSelected() };
  },

  strongHelper() {
    return typeof BoardPickerStrong !== 'undefined' ? BoardPickerStrong : null;
  },

  catalog() {
    return this.boardKind === 'concept' ? this.conceptCatalog : this.industryCatalog;
  },

  boardByCode(code) {
    return this.catalog().find((x) => String(x.board_code) === String(code));
  },

  estimateSelectedMemberCount(codes) {
    let total = 0;
    (codes || []).forEach((c) => {
      const b = this.boardByCode(c);
      const n = b && b.stock_count != null ? Number(b.stock_count) : 0;
      if (Number.isFinite(n) && n > 0) total += n;
    });
    return total;
  },

  /* ---------- 初始化与深链 ---------- */

  resolveInitialMode(savedMode) {
    let urlPreferred = '';
    try {
      const params = new URLSearchParams(window.location.search || '');
      const tab = (params.get('tab') || '').trim();
      const modeParam = (params.get('mode') || '').trim().toLowerCase();
      if (tab === 'leader-mid' || modeParam === 'leader_mid' || modeParam === 'leader-mid') {
        urlPreferred = 'leader_mid';
      } else if (modeParam === 'full' || modeParam === 'board') {
        urlPreferred = 'full';
      }
    } catch (_) { /* ignore */ }
    return this.resolveAllowedMode({
      canLeader: this.canUseLeaderMid(),
      canFull: this.canUseFull(),
      preferred: urlPreferred || savedMode || 'leader_mid',
    });
  },

  init(opts) {
    if (this._initialized) {
      if (opts && opts.mode) {
        this.switchMode(opts.mode, { silent: true });
      }
      return;
    }
    this._initialized = true;
    const { savedMode } = this.loadPrefs();
    this.bindEvents();
    if (window.LeaderMidAnalysis && typeof LeaderMidAnalysis.init === 'function') {
      LeaderMidAnalysis.init();
    }
    const initialMode = (opts && opts.mode)
      ? this.resolveAllowedMode({
          canLeader: this.canUseLeaderMid(),
          canFull: this.canUseFull(),
          preferred: opts.mode,
        })
      : this.resolveInitialMode(savedMode);
    this.switchMode(initialMode, { savePref: false, silent: true });
    this.loadCatalogs();
  },

  onPermissionsApplied() {
    if (!this._initialized) return;
    const resolved = this.resolveAllowedMode({
      canLeader: this.canUseLeaderMid(),
      canFull: this.canUseFull(),
      preferred: this.mode,
    });
    if (resolved !== this.mode) {
      this.switchMode(resolved, { savePref: false, silent: true });
    } else {
      this.syncToolbarForMode();
    }
  },

  async ensureFullEngine() {
    if (window.BoardAnalysis) return true;
    if (this._fullEngineLoading) {
      await new Promise((r) => setTimeout(r, 120));
      return !!window.BoardAnalysis;
    }
    this._fullEngineLoading = true;
    try {
      if (window.AnalysisPage && typeof AnalysisPage.ensureTabScripts === 'function') {
        await AnalysisPage.ensureTabScripts('board-full-engine');
      }
      if (window.BoardAnalysis && typeof BoardAnalysis.init === 'function') {
        BoardAnalysis.init();
      }
      return !!window.BoardAnalysis;
    } catch (e) {
      console.error('加载全成分分析引擎失败', e);
      if (window.CommonUtils) CommonUtils.showToast('加载全成分分析引擎失败，请刷新重试', 'error');
      return false;
    } finally {
      this._fullEngineLoading = false;
    }
  },

  async switchMode(targetMode, opts) {
    const o = opts || {};
    const wanted = targetMode === 'full' ? 'full' : 'leader_mid';
    const next = this.resolveAllowedMode({
      canLeader: this.canUseLeaderMid(),
      canFull: this.canUseFull(),
      preferred: wanted,
    });
    if (next !== wanted && !o.silent && window.CommonUtils) {
      CommonUtils.showToast('当前账号无该扫描模式权限', 'warning');
    }

    // 切离当前模式前，中止在途请求，避免后台旧响应干扰
    if (this.mode !== next) {
      if (this.mode === 'leader_mid' && window.LeaderMidAnalysis) {
        LeaderMidAnalysis.abortRunningQuery();
        LeaderMidAnalysis.closePopover();
        LeaderMidAnalysis.closeActionMenus();
      }
      if (this.mode === 'full' && window.BoardAnalysis) {
        BoardAnalysis.abortRunningAnalysis();
        BoardAnalysis.closePopover();
        BoardAnalysis.closeActionMenus();
      }
    }

    this.mode = next;
    if (o.savePref !== false) this.saveModePref(next);

    // 更新模式分段按钮高亮
    document.querySelectorAll('.bw-mode-btn[data-bw-mode]').forEach((btn) => {
      const active = btn.getAttribute('data-bw-mode') === next;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
    });

    const lmPane = document.getElementById('bwLeaderMidPane');
    const fullPane = document.getElementById('bwFullPane');
    if (lmPane) lmPane.hidden = next !== 'leader_mid';
    if (fullPane) fullPane.hidden = next !== 'full';

    this.syncToolbarForMode();
    this.syncRoleModeNotice();

    if (next === 'full') {
      const fullResults = document.getElementById('baResults');
      if (!window.BoardAnalysis && fullResults) {
        fullResults.innerHTML = '<p class="ba-empty">正在按需加载全成分分析引擎…</p>';
      }
      const ok = await this.ensureFullEngine();
      if (!ok) return false;
      if (this.isModeResultValid('full') && window.BoardAnalysis && BoardAnalysis.lastResult) {
        BoardAnalysis.setRolesCollapsed(true);
        BoardAnalysis.updateResultSelectSummary();
      } else {
        this.resetFullPaneHint();
        this.setRolesCollapsed(false);
        this.updateRoleSelectSummaryFromPanel();
      }
    } else {
      if (this.isModeResultValid('leader_mid') && window.LeaderMidAnalysis && LeaderMidAnalysis.lastResult) {
        LeaderMidAnalysis.setRolesCollapsed(true);
        LeaderMidAnalysis.updateTableSelectSummary();
      } else {
        this.resetLeaderMidPaneHint();
        this.setRolesCollapsed(false);
        this.updateRoleSelectSummaryFromPanel();
      }
    }

    this.updateDescription();
    return true;
  },

  syncToolbarForMode() {
    const isFull = this.mode === 'full';
    const roleModeGrp = document.getElementById('bwRoleModeGroup');
    if (roleModeGrp) roleModeGrp.hidden = isFull;

    const runBtn = document.getElementById('bwRunBtn');
    if (runBtn) {
      const canRun = this.canRunCurrentMode();
      runBtn.hidden = !canRun;
      if (!this.isCurrentEngineRunning()) {
        runBtn.textContent = isFull ? '开始分析' : '查询命中';
      }
    }

    const tradeBtn = document.getElementById('bwTradeAnalysisBtn');
    if (tradeBtn) {
      tradeBtn.hidden = !this.canRunCurrentMode();
    }

    const pdfBtn = document.getElementById('bwExportPdfBtn');
    if (pdfBtn) {
      const canExportFull = this.canUseFull() && this.hasPerm('channel.analyze.tab.board.btn.run');
      pdfBtn.hidden = !canExportFull;
      pdfBtn.disabled = !isFull;
      pdfBtn.title = isFull
        ? '导出全成分板块分析报告为 PDF'
        : 'PDF 汇报仅「全成分全景」模式可用';
    }

    const excelBtn = document.getElementById('bwExportExcelBtn');
    if (excelBtn) {
      excelBtn.hidden = !this.canRunCurrentMode();
      excelBtn.title = isFull
        ? '导出当前全成分板块分析结果为 Excel'
        : '导出当前龙头/中军明细与板块汇总为 Excel';
    }
  },

  isCurrentEngineRunning() {
    if (this.mode === 'full') return !!(window.BoardAnalysis && BoardAnalysis.running);
    return !!(window.LeaderMidAnalysis && LeaderMidAnalysis.running);
  },

  updateDescription() {
    const el = document.getElementById('bwModeDesc');
    if (!el) return;
    if (this.mode === 'full') {
      el.innerHTML =
        '<strong>全成分全景</strong>：对所选板块全部成分股并集跑 GMS / URT / SBBR / RPE 四策略，挖掘二线补涨与筑底潜伏，附买卖建议、板级闸门与 PDF/Excel 汇报。';
    } else {
      el.innerHTML =
        '<strong>聚焦龙头中军</strong>：仅对所选板块的龙头与中军核心子集对照四策略命中矩阵（不跑全成分、响应快，保留 0 命中核心龙头）；支持「当日短线 / 近5日主线」口径与板级闸门过滤。';
    }
  },

  syncRoleModeNotice() {
    const el = document.getElementById('bwRoleModeNotice');
    if (!el) return;
    const show =
      this.mode === 'leader_mid' &&
      this.roleMode === 'recent_5d' &&
      this.selectedBoardCodes.length > 0;
    el.hidden = !show;
  },

  resetLeaderMidPaneHint() {
    const meta = document.getElementById('lmBoardMeta');
    const host = document.getElementById('lmResults');
    if (meta) meta.innerHTML = '';
    if (host) {
      host.innerHTML = this.selectedBoardCodes.length
        ? '<p class="lm-empty">已选定板块，点击「查询命中」获取龙头/中军四策略命中矩阵</p>'
        : '<p class="lm-empty">选择板块后点击「查询命中」</p>';
    }
  },

  resetFullPaneHint() {
    const meta = document.getElementById('baBoardMeta');
    const host = document.getElementById('baResults');
    if (meta) meta.innerHTML = '';
    if (host) {
      host.innerHTML = this.selectedBoardCodes.length
        ? '<p class="ba-empty">已选定板块，点击「开始分析」执行全成分四策略扫描</p>'
        : '<p class="ba-empty">选择板块并勾选策略后点击「开始分析」</p>';
    }
  },

  /* ---------- 目录与深链 ---------- */

  async loadCatalogs() {
    if (this.catalogsLoaded) return;
    if (this._catalogsPromise) return this._catalogsPromise;
    const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
    this._catalogsPromise = (async () => {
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
      } finally {
        this._catalogsPromise = null;
      }
    })();
    return this._catalogsPromise;
  },

  applyUrlDeepLinkIfAny() {
    if (this._urlDeepLinkApplied) return;
    try {
      const params = new URLSearchParams(window.location.search || '');
      const rawCodes = (params.get('board_codes') || params.get('board_code') || '').trim();
      if (!rawCodes) return;
      this._urlDeepLinkApplied = true;
      const reqKind =
        (params.get('board_kind') || 'industry').trim().toLowerCase() === 'concept'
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
        this.applySelectedBoardCodes(valid);
        if (window.CommonUtils) {
          const actionTxt = this.mode === 'full' ? '开始分析' : '查询命中';
          CommonUtils.showToast(`已预选 ${valid.length} 个板块，确认策略后点击「${actionTxt}」`, 'info');
        }
      }
    } catch (e) {
      console.warn('BoardWorkspace applyUrlDeepLinkIfAny error:', e);
    }
  },

  /* ---------- 选板与角色条共用 ---------- */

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

  rolesPanelOpts(extra) {
    const perm =
      this.mode === 'full'
        ? 'channel.analyze.tab.board.btn.gms_watchlist'
        : 'channel.analyze.tab.leader_mid.btn.gms_watchlist';
    return Object.assign(
      {
        panelId: 'baRolesHost',
        boardType: this.boardKind,
        boardCodeSource: 'tonghuashun',
        visible: true,
        variant: 'shortline',
        showGmsWatchlistActions: true,
        gmsWatchlistPerm: perm,
        selectableRoles: true,
        selectSummaryId: 'bwRoleSelectSummary',
        tradeBtnId: 'bwTradeAnalysisBtn',
      },
      extra || {}
    );
  },

  updateRoleSelectSummaryFromPanel() {
    const stocks =
      window.BoardRolesPanel && typeof BoardRolesPanel.getSelectedStocks === 'function'
        ? BoardRolesPanel.getSelectedStocks('baRolesHost')
        : [];
    const summary = document.getElementById('bwRoleSelectSummary');
    const tradeBtn = document.getElementById('bwTradeAnalysisBtn');
    const host = document.getElementById('baRolesHost');
    const totalN = host ? host.querySelectorAll('input[type="checkbox"]').length : 0;
    const selN = stocks.length;
    if (summary) {
      summary.textContent = totalN ? `已选龙头/中军 ${selN} / ${totalN}` : '暂无可选龙头/中军';
    }
    if (tradeBtn) tradeBtn.disabled = selN === 0;
  },

  setRolesCollapsed(collapsed, summaryHtml) {
    const host = document.getElementById('baRolesHost');
    const bar = document.getElementById('baRolesCollapseBar');
    if (!host || !bar) return;
    if (!summaryHtml) {
      bar.hidden = true;
      host.style.display = this.selectedBoardCodes.length ? 'block' : 'none';
      return;
    }
    bar.hidden = false;
    host.style.display = collapsed ? 'none' : 'block';
    bar.innerHTML =
      `<span>${summaryHtml}</span>` +
      `<button type="button" class="btn btn-secondary btn-sm" id="baToggleRolesBtn">${collapsed ? '展开短线角色视图' : '收起短线角色视图'}</button>`;
    const btn = document.getElementById('baToggleRolesBtn');
    if (btn) {
      btn.addEventListener('click', () => this.setRolesCollapsed(!collapsed, summaryHtml));
    }
  },

  applySelectedBoardCodes(codes) {
    if (window.LeaderMidAnalysis) {
      LeaderMidAnalysis.abortRunningQuery();
      LeaderMidAnalysis.closePopover();
      LeaderMidAnalysis.closeActionMenus();
      LeaderMidAnalysis.lastResult = null;
      LeaderMidAnalysis._tableSelectedCodes.clear();
    }
    if (window.BoardAnalysis) {
      BoardAnalysis.abortRunningAnalysis();
      BoardAnalysis.closePopover();
      BoardAnalysis.closeActionMenus();
      BoardAnalysis.lastResult = null;
      BoardAnalysis._resultSelectedCodes.clear();
    }
    this.invalidateModeCache(['leader_mid', 'full']);
    this.selectedBoardCodes = Array.isArray(codes) ? codes.slice() : [];
    this.updateBoardSummary();
    this.setRolesCollapsed(false);
    this.syncRoleModeNotice();
    this.resetLeaderMidPaneHint();
    this.resetFullPaneHint();
    if (this.selectedBoardCodes.length && window.BoardRolesPanel) {
      BoardRolesPanel.refresh(
        this.rolesPanelOpts({ boardCodes: this.selectedBoardCodes })
      );
    } else if (window.BoardRolesPanel) {
      BoardRolesPanel.refresh(
        this.rolesPanelOpts({ visible: false, boardCodes: [] })
      );
      this.updateRoleSelectSummaryFromPanel();
    }
  },

  async selectStrongBoards() {
    if (!this.catalogsLoaded) await this.loadCatalogs();
    const helper = this.strongHelper();
    if (!helper) {
      if (window.CommonUtils) CommonUtils.showToast('走强选板模块未加载', 'error');
      return;
    }
    let codes = helper.selectableCodes(this.catalog(), this.selectOpts());
    if (!codes.length) {
      if (window.CommonUtils) {
        CommonUtils.showToast(
          this.includeNeutralSelected()
            ? '当前分类下暂无走强或正常板块'
            : '当前分类下暂无走强板块（可勾选「含正常」扩大范围）',
          'warning'
        );
      }
      return;
    }
    if (codes.length > this.MAX_BOARDS) {
      codes = codes.slice(0, this.MAX_BOARDS);
      if (window.CommonUtils) {
        CommonUtils.showToast(`单次最多选 ${this.MAX_BOARDS} 个板块，已截取前 ${this.MAX_BOARDS} 个`, 'warning');
      }
    }
    this.applySelectedBoardCodes(codes);
  },

  /* ---------- 唯一选板弹窗 #baBoardPickerModal ---------- */

  sortedCatalogForPicker() {
    const kind = this.boardKind === 'concept' ? 'concept' : 'industry';
    if (this._sortedCatalogCache[kind]) return this._sortedCatalogCache[kind];
    const helper = this.strongHelper();
    const raw = this.catalog();
    const sorted = helper && typeof helper.sortByStrongThenSlope === 'function'
      ? helper.sortByStrongThenSlope(raw)
      : raw.slice();
    this._sortedCatalogCache[kind] = sorted;
    return sorted;
  },

  filteredCatalogForPicker(keyword) {
    const kw = String(keyword || '').trim().toLowerCase();
    const helper = this.strongHelper();
    const opts = this.selectOpts();
    return this.sortedCatalogForPicker().filter((b) => {
      if (this._pickerStrongOnly && helper && typeof helper.isSelectableBoard === 'function' && !helper.isSelectableBoard(b, opts)) return false;
      if (!kw) return true;
      const name = String(b.board_name || '').toLowerCase();
      const code = String(b.board_code || '').toLowerCase();
      return name.includes(kw) || code.includes(kw);
    });
  },

  openBoardPicker() {
    if (!this.catalogsLoaded) {
      this.loadCatalogs().then(() => this.openBoardPicker());
      return;
    }
    this._pickerDraft = new Set(this.selectedBoardCodes);
    const modal = document.getElementById('baBoardPickerModal');
    const title = document.getElementById('baBoardPickerTitle');
    const search = document.getElementById('baBoardPickerSearch');
    const strongChk = document.getElementById('baBoardPickerStrongOnly');
    if (title) title.textContent = this.boardKind === 'concept' ? '选择概念板块（可多选）' : '选择行业板块（可多选）';
    if (search) search.value = '';
    if (strongChk) strongChk.checked = this._pickerStrongOnly;
    this.renderBoardPickerList('');
    if (modal) {
      modal.style.display = 'flex';
      modal.setAttribute('aria-hidden', 'false');
    }
    if (search) search.focus();
  },

  closeBoardPicker() {
    const modal = document.getElementById('baBoardPickerModal');
    if (modal) {
      modal.style.display = 'none';
      modal.setAttribute('aria-hidden', 'true');
    }
  },

  renderBoardPickerList(keyword) {
    const host = document.getElementById('baBoardPickerList');
    const countEl = document.getElementById('baBoardPickerCount');
    if (!host) return;
    const list = this.filteredCatalogForPicker(keyword);
    const helper = this.strongHelper();
    if (countEl) {
      countEl.textContent = `共 ${list.length} 个可选 · 已勾 ${this._pickerDraft.size} 个`;
    }
    if (!list.length) {
      host.innerHTML = '<div class="lm-board-picker-empty">无匹配板块</div>';
      return;
    }
    host.innerHTML = list
      .map((b) => {
        const code = String(b.board_code || '').trim();
        const name = String(b.board_name || code).trim();
        const n = b.stock_count != null ? b.stock_count : b.member_count;
        const countTxt = n != null ? `${Number(n)}只` : '';
        const checked = this._pickerDraft.has(code) ? ' checked' : '';
        const envLabel = helper ? helper.formatEnvLabel(b) : '--';
        const envClass = helper ? helper.envChipClass(b) : 'unknown';
        const slopeTxt = helper ? helper.formatSlope(b) : '--';
        const title = countTxt
          ? `${name} · ${countTxt} · ${code} · ${envLabel} · 斜率${slopeTxt}`
          : `${name} · ${code} · ${envLabel} · 斜率${slopeTxt}`;
        return `<label class="lm-board-picker-item" title="${this.escAttr(title)}">
          <input type="checkbox" class="ba-picker-cb" value="${this.escAttr(code)}"${checked}>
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

  /* ---------- 护栏一键原地降级 ---------- */

  async switchToLeaderMidAndRun() {
    if (!this.canUseLeaderMid()) {
      if (window.CommonUtils) CommonUtils.showToast('当前账号无龙头中军模式权限，请缩小板块范围', 'warning');
      return;
    }
    await this.switchMode('leader_mid', { savePref: true });
    if (window.LeaderMidAnalysis && typeof LeaderMidAnalysis.runQuery === 'function') {
      LeaderMidAnalysis.runQuery();
    }
  },

  /* ---------- 统一主操作路由 ---------- */

  async runCurrentMode() {
    if (!this.selectedBoardCodes.length) {
      if (window.CommonUtils) CommonUtils.showToast('请先选择板块', 'warning');
      return;
    }
    if (this.mode === 'full') {
      const ok = await this.ensureFullEngine();
      if (ok && window.BoardAnalysis) BoardAnalysis.runAnalysis();
    } else if (window.LeaderMidAnalysis) {
      LeaderMidAnalysis.runQuery();
    }
  },

  selectAllCurrent() {
    if (this.mode === 'full' && window.BoardAnalysis && BoardAnalysis.hasResultData()) {
      BoardAnalysis.setVisibleResultsChecked(true);
      return;
    }
    if (this.mode === 'leader_mid' && window.LeaderMidAnalysis && LeaderMidAnalysis.hasTableResult()) {
      LeaderMidAnalysis.setVisibleTableChecked(true);
      return;
    }
    if (window.BoardRolesPanel && typeof BoardRolesPanel.setAllSelected === 'function') {
      BoardRolesPanel.setAllSelected('baRolesHost', true);
      this.updateRoleSelectSummaryFromPanel();
    }
  },

  clearSelectionCurrent() {
    if (this.mode === 'full' && window.BoardAnalysis && BoardAnalysis.hasResultData()) {
      BoardAnalysis.setVisibleResultsChecked(false);
      return;
    }
    if (this.mode === 'leader_mid' && window.LeaderMidAnalysis && LeaderMidAnalysis.hasTableResult()) {
      LeaderMidAnalysis.setVisibleTableChecked(false);
      return;
    }
    if (window.BoardRolesPanel && typeof BoardRolesPanel.setAllSelected === 'function') {
      BoardRolesPanel.setAllSelected('baRolesHost', false);
      this.updateRoleSelectSummaryFromPanel();
    }
  },

  openTradeAnalysisCurrent() {
    if (this.mode === 'full' && window.BoardAnalysis && BoardAnalysis.hasResultData()) {
      BoardAnalysis.openTradeAnalysis();
      return;
    }
    if (this.mode === 'leader_mid' && window.LeaderMidAnalysis && LeaderMidAnalysis.hasTableResult()) {
      LeaderMidAnalysis.openTradeAnalysis();
      return;
    }
    const stocks =
      window.BoardRolesPanel && typeof BoardRolesPanel.getSelectedStocks === 'function'
        ? BoardRolesPanel.getSelectedStocks('baRolesHost')
        : [];
    if (!stocks.length) {
      if (window.CommonUtils) CommonUtils.showToast('请先勾选至少一只股票', 'warning');
      return;
    }
    if (window.StockTradeLink && typeof StockTradeLink.openBatchAnalysis === 'function') {
      StockTradeLink.openBatchAnalysis(stocks, { toastPrefix: '已打开交易分析' });
    }
  },

  async exportExcelCurrent() {
    if (this.mode === 'full') {
      const ok = await this.ensureFullEngine();
      if (ok && window.BoardAnalysis) BoardAnalysis.exportExcel();
    } else if (window.LeaderMidAnalysis) {
      LeaderMidAnalysis.exportExcel();
    }
  },

  async exportPdfCurrent() {
    if (this.mode !== 'full') {
      if (window.CommonUtils) CommonUtils.showToast('PDF 汇报仅「全成分全景」模式可用', 'info');
      return;
    }
    const ok = await this.ensureFullEngine();
    if (ok && window.BoardAnalysis) BoardAnalysis.exportPdf();
  },

  /* ---------- 事件绑定 ---------- */

  bindEvents() {
    // 行业 / 概念切换
    document.querySelectorAll('input[name="baBoardKind"]').forEach((el) => {
      el.addEventListener('change', () => {
        if (!el.checked) return;
        this.boardKind = el.value === 'concept' ? 'concept' : 'industry';
        this._pickerStrongOnly = false;
        const strongChk = document.getElementById('baBoardPickerStrongOnly');
        if (strongChk) strongChk.checked = false;
        this.applySelectedBoardCodes([]);
      });
    });

    // 扫描模式分段切换
    document.querySelectorAll('.bw-mode-btn[data-bw-mode]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const m = btn.getAttribute('data-bw-mode');
        if (m) this.switchMode(m, { savePref: true });
      });
    });

    // 角色口径（当日短线 / 近5日主线）
    document.querySelectorAll('input[name="bwRoleMode"]').forEach((el) => {
      el.addEventListener('change', () => {
        if (!el.checked) return;
        this.roleMode = el.value === 'recent_5d' ? 'recent_5d' : 'today';
        this.invalidateModeCache(['leader_mid']);
        this.syncRoleModeNotice();
      });
    });

    // 策略勾选
    document.querySelectorAll('input[name="baStrategy"]').forEach((cb) => {
      cb.addEventListener('change', () => {
        this.saveStrategyPrefs();
        this.invalidateModeCache(['leader_mid', 'full']);
      });
    });

    // 选板与主工具条按钮
    document.getElementById('baBoardPickBtn')?.addEventListener('click', () => this.openBoardPicker());
    document.getElementById('baSelectStrongBtn')?.addEventListener('click', () => this.selectStrongBoards());
    document.getElementById('bwRunBtn')?.addEventListener('click', () => this.runCurrentMode());
    document.getElementById('bwSelectAllBtn')?.addEventListener('click', () => this.selectAllCurrent());
    document.getElementById('bwClearBtn')?.addEventListener('click', () => this.clearSelectionCurrent());
    document.getElementById('bwTradeAnalysisBtn')?.addEventListener('click', () => this.openTradeAnalysisCurrent());
    document.getElementById('bwExportExcelBtn')?.addEventListener('click', () => this.exportExcelCurrent());
    document.getElementById('bwExportPdfBtn')?.addEventListener('click', () => this.exportPdfCurrent());

    // 唯一选板弹窗事件
    document.getElementById('baBoardPickerClose')?.addEventListener('click', () => this.closeBoardPicker());
    document.getElementById('baBoardPickerCancel')?.addEventListener('click', () => this.closeBoardPicker());
    document.getElementById('baBoardPickerModal')?.addEventListener('click', (e) => {
      if (e.target && e.target.id === 'baBoardPickerModal') this.closeBoardPicker();
    });
    document.getElementById('baBoardPickerSearch')?.addEventListener('input', (e) => {
      const kw = e.target.value;
      clearTimeout(this._searchDebounceTimer);
      this._searchDebounceTimer = setTimeout(() => this.renderBoardPickerList(kw), 150);
    });
    document.getElementById('baBoardPickerStrongOnly')?.addEventListener('change', (e) => {
      this._pickerStrongOnly = !!e.target.checked;
      const kw = document.getElementById('baBoardPickerSearch')?.value || '';
      this.renderBoardPickerList(kw);
    });
    document.getElementById('baBoardPickerList')?.addEventListener('change', (e) => {
      const cb = e.target.closest('.ba-picker-cb');
      if (!cb) return;
      const code = String(cb.value || '').trim();
      if (!code) return;
      if (cb.checked) {
        if (this._pickerDraft.size >= this.MAX_BOARDS) {
          cb.checked = false;
          if (window.CommonUtils) CommonUtils.showToast(`单次最多选择 ${this.MAX_BOARDS} 个板块`, 'warning');
          return;
        }
        this._pickerDraft.add(code);
      } else {
        this._pickerDraft.delete(code);
      }
      const countEl = document.getElementById('baBoardPickerCount');
      const visibleN = document.querySelectorAll('#baBoardPickerList .ba-picker-cb').length;
      if (countEl) countEl.textContent = `共 ${visibleN} 个可选 · 已勾 ${this._pickerDraft.size} 个`;
    });
    document.getElementById('baBoardPickerSelectAll')?.addEventListener('click', () => {
      const kw = document.getElementById('baBoardPickerSearch')?.value || '';
      const list = this.filteredCatalogForPicker(kw);
      for (const b of list) {
        if (this._pickerDraft.size >= this.MAX_BOARDS) {
          if (window.CommonUtils) CommonUtils.showToast(`单次最多选择 ${this.MAX_BOARDS} 个板块`, 'warning');
          break;
        }
        this._pickerDraft.add(String(b.board_code || ''));
      }
      this.renderBoardPickerList(kw);
    });
    document.getElementById('baBoardPickerSelectStrong')?.addEventListener('click', () => {
      const kw = document.getElementById('baBoardPickerSearch')?.value || '';
      const helper = this.strongHelper();
      const opts = this.selectOpts();
      const list = this.filteredCatalogForPicker(kw);
      for (const b of list) {
        if (helper && typeof helper.isSelectableBoard === 'function' && !helper.isSelectableBoard(b, opts)) continue;
        if (this._pickerDraft.size >= this.MAX_BOARDS) break;
        this._pickerDraft.add(String(b.board_code || ''));
      }
      this.renderBoardPickerList(kw);
    });
    document.getElementById('baBoardPickerClear')?.addEventListener('click', () => {
      this._pickerDraft.clear();
      const kw = document.getElementById('baBoardPickerSearch')?.value || '';
      this.renderBoardPickerList(kw);
    });
    document.getElementById('baBoardPickerConfirm')?.addEventListener('click', () => {
      const picked = Array.from(this._pickerDraft);
      this.closeBoardPicker();
      this.applySelectedBoardCodes(picked);
    });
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

window.BoardWorkspace = BoardWorkspace;
