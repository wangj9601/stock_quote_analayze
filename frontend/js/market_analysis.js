/**
 * 分析频道 · 市场分析：个股/板块资金流向（排行/趋势/结构/列表）+ 板块斜率趋势 + 两融
 */
const MarketAnalysis = {
  API_BASE_URL: typeof API_BASE_URL !== 'undefined' ? API_BASE_URL : '',
  BOARD_CODE_SOURCE: 'tonghuashun',
  STOCK_SIDES: 80,
  WATERFALL_SIDES: 5,
  TAB_CACHE_TTL_MS: 120 * 1000,
  PREFS_STORAGE_KEY: 'ma_prefs_v1',
  TREND_DAYS_BY_PERIOD: { day: 20, week: 40, month: 60 },
  TOP_LINE_COLORS: ['#2563eb', '#d97706', '#7c3aed', '#0891b2', '#be185d'],
  /** 与 backend_core/board_metrics/sector_slope_store.py 严格一致 */
  SLOPE_STRONG_THRESHOLD_BY_WINDOW: {
    120: 0.0008,
    60: 0.001,
    20: 0.0012,
    10: 0.0015,
    5: 0.002,
  },
  SLOPE_R2_MIN_BY_WINDOW: {
    120: 0.25,
    60: 0.30,
    20: 0.35,
    10: 0.40,
    5: 0.50,
  },
  SLOPE_CHART_VISIBLE: 18,
  SLOPE_ENV_COLOR: {
    strong: '#dc2626',
    neutral: '#64748b',
    weak: '#16a34a',
    unknown: '#94a3b8',
  },
  GATE_SECTIONS: new Set(['maGateSection', 'maObserveCandSection']),

  activeSub: 'radar', // radar | gate
  views: { stock: 'rank', board: 'rank', slope: 'chart', margin: 'chart' },
  resonanceState: { kind: 'industry', period: 'week', window: 20 },
  cache: {
    stock: { items: [], meta: {}, trend: null },
    board: { items: [], meta: {}, trend: null, rankByKey: {} },
    slope: { items: [], meta: {}, raw: [], rawByKind: {} },
    margin: { items: [], meta: {}, summary: null },
    gate: { items: [], meta: {} },
    observeCand: { items: [], meta: {} },
    kpi: { stockAgg: null, marginSummary: null },
  },
  _lastLoadedAt: {
    stock: 0,
    board: 0,
    slope: 0,
    margin: 0,
    gate: 0,
    observeCand: 0,
    kpiStock: 0,
    kpiMargin: 0,
  },
  _reqSeq: {
    stock: 0,
    board: 0,
    slope: 0,
    margin: 0,
    gate: 0,
    observeCand: 0,
    resonance: 0,
    kpiStock: 0,
    kpiMargin: 0,
  },
  _controllers: {},
  charts: { stock: null, board: null, slope: null, margin: null, boardConstituents: null },
  loadedOnce: false,
  _eventsBound: false,
  _resizeBound: null,
  _boardClickBound: false,
  _stockClickBound: false,
  _marginClickBound: false,
  boardConstituents: { items: [], meta: {}, board: null, roleByCode: {}, limitByCode: {} },
  _constituentsToken: 0,

  /* ---------- 纯函数（方便独立单测断言） ---------- */

  slopeStrongThresholdForWindow(windowDays) {
    const w = Number(windowDays) || 60;
    if (this.SLOPE_STRONG_THRESHOLD_BY_WINDOW[w] != null) {
      return this.SLOPE_STRONG_THRESHOLD_BY_WINDOW[w];
    }
    if (w >= 60) return 0.001;
    if (w >= 20) return 0.0012;
    if (w >= 10) return 0.0015;
    return 0.002;
  },

  slopeR2MinForWindow(windowDays) {
    const w = Number(windowDays) || 60;
    if (this.SLOPE_R2_MIN_BY_WINDOW[w] != null) {
      return this.SLOPE_R2_MIN_BY_WINDOW[w];
    }
    if (w >= 60) return 0.30;
    if (w >= 20) return 0.35;
    if (w >= 10) return 0.40;
    return 0.50;
  },

  /**
   * 柱状图 Y 轴无 inverse，数组末尾显示在顶部，dataZoom 默认展示末尾 20 项。
   * 因此绘图必须统一升序排列（小 → 大），确保 Top1 位于图形最顶部。
   */
  sortMarginItemsForChart(items) {
    return [...(items || [])].sort((a, b) => {
      const av = a && a.value != null && Number.isFinite(Number(a.value)) ? Number(a.value) : Number.NEGATIVE_INFINITY;
      const bv = b && b.value != null && Number.isFinite(Number(b.value)) ? Number(b.value) : Number.NEGATIVE_INFINITY;
      return av - bv;
    });
  },

  /** 列表与导出统一降序（大 → 小），与图形顶部第一名严格一致。 */
  sortMarginItemsForTable(items) {
    return [...(items || [])].sort((a, b) => {
      const av = a && a.value != null && Number.isFinite(Number(a.value)) ? Number(a.value) : Number.NEGATIVE_INFINITY;
      const bv = b && b.value != null && Number.isFinite(Number(b.value)) ? Number(b.value) : Number.NEGATIVE_INFINITY;
      return bv - av;
    });
  },

  /* ---------- 权限与偏好 ---------- */

  hasPerm(code) {
    if (!code) return true;
    try {
      if (window.Permission && typeof window.Permission.hasPermission === 'function') {
        return !!window.Permission.hasPermission(code);
      }
      if (window.Permission && typeof window.Permission.has === 'function') {
        return !!window.Permission.has(code);
      }
    } catch (_) { /* ignore */ }
    return true;
  },

  applyButtonPermissions() {
    const canCompute = this.hasPerm('channel.analyze.tab.market.btn.gate_compute');
    const canAdopt = this.hasPerm('channel.analyze.tab.market.btn.observe_adopt');
    ['maGateComputeBtn', 'maObserveCandComputeBtn'].forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.hidden = !canCompute;
    });
    const adoptBtn = document.getElementById('maObserveCandAdoptBtn');
    if (adoptBtn) adoptBtn.hidden = !canAdopt;
  },

  loadPrefs() {
    try {
      const raw = localStorage.getItem(this.PREFS_STORAGE_KEY);
      if (!raw) return;
      const prefs = JSON.parse(raw);
      if (!prefs || typeof prefs !== 'object') return;
      const setRadio = (name, val) => {
        if (!val) return;
        const el = document.querySelector(`input[name="${name}"][value="${val}"]`);
        if (el) el.checked = true;
      };
      setRadio('maStockPeriod', prefs.stockPeriod);
      setRadio('maBoardKind', prefs.boardKind);
      setRadio('maBoardPeriod', prefs.boardPeriod);
      setRadio('maSlopeKind', prefs.slopeKind);
      setRadio('maMarginMetric', prefs.marginMetric);
      setRadio('maResKind', prefs.resKind);
      setRadio('maResPeriod', prefs.resPeriod);
      if (prefs.slopeWindow) {
        const sel = document.getElementById('maSlopeWindow');
        if (sel) sel.value = String(prefs.slopeWindow);
      }
      if (prefs.resWindow) {
        const sel = document.getElementById('maResWindow');
        if (sel) sel.value = String(prefs.resWindow);
        this.resonanceState.window = Number(prefs.resWindow) || 20;
      }
      if (prefs.resKind === 'industry' || prefs.resKind === 'concept') {
        this.resonanceState.kind = prefs.resKind;
      }
      if (['day', 'week', 'month'].includes(prefs.resPeriod)) {
        this.resonanceState.period = prefs.resPeriod;
      }
      if (prefs.activeSub === 'radar' || prefs.activeSub === 'gate') {
        this.activeSub = prefs.activeSub;
      }
    } catch (_) { /* ignore */ }
  },

  savePrefs() {
    try {
      const prefs = {
        activeSub: this.activeSub,
        stockPeriod: this.radioValue('maStockPeriod', 'day'),
        boardKind: this.radioValue('maBoardKind', 'industry'),
        boardPeriod: this.radioValue('maBoardPeriod', 'day'),
        slopeKind: this.radioValue('maSlopeKind', 'industry'),
        slopeWindow: this.currentSlopeWindow(),
        marginMetric: this.radioValue('maMarginMetric', 'rz_net'),
        resKind: this.resonanceState.kind,
        resPeriod: this.resonanceState.period,
        resWindow: this.resonanceState.window,
      };
      localStorage.setItem(this.PREFS_STORAGE_KEY, JSON.stringify(prefs));
    } catch (_) { /* ignore */ }
  },

  /* ---------- 竞态保护与缓存 ---------- */

  nextRequest(block) {
    if (this._controllers[block]) {
      try { this._controllers[block].abort(); } catch (_) { /* ignore */ }
    }
    const ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    this._controllers[block] = ctrl;
    this._reqSeq[block] = (this._reqSeq[block] || 0) + 1;
    return { seq: this._reqSeq[block], signal: ctrl ? ctrl.signal : undefined };
  },

  isCurrentReq(block, seq) {
    return this._reqSeq[block] === seq;
  },

  isAbortError(err) {
    return !!(err && (err.name === 'AbortError' || /aborted/i.test(String(err.message || ''))));
  },

  isFresh(block) {
    const ts = this._lastLoadedAt[block] || 0;
    return ts > 0 && (Date.now() - ts) < this.TAB_CACHE_TTL_MS;
  },

  markLoaded(block) {
    this._lastLoadedAt[block] = Date.now();
  },

  invalidate(blocks) {
    (blocks || []).forEach((b) => {
      this._lastLoadedAt[b] = 0;
    });
  },

  init() {
    this.loadPrefs();
    this.bindEvents();
    this.applyButtonPermissions();
    if (!this._resizeBound) {
      this._resizeBound = () => this.resizeCharts();
      window.addEventListener('resize', this._resizeBound);
    }
  },

  bindEvents() {
    if (this._eventsBound) return;
    this._eventsBound = true;

    document.querySelectorAll('.ma-subtab[data-ma-sub]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const sub = btn.getAttribute('data-ma-sub');
        if (sub) this.switchSub(sub, { loadIfStale: true });
      });
    });

    document.querySelectorAll('input[name="maStockPeriod"]').forEach((el) => {
      el.addEventListener('change', () => {
        this.savePrefs();
        this.invalidate(['stock']);
        this.loadStockFlow();
      });
    });
    document.querySelectorAll('input[name="maBoardKind"]').forEach((el) => {
      el.addEventListener('change', () => {
        this.savePrefs();
        this.invalidate(['board']);
        this.loadBoardFlow();
      });
    });
    document.querySelectorAll('input[name="maBoardPeriod"]').forEach((el) => {
      el.addEventListener('change', () => {
        this.savePrefs();
        this.invalidate(['board']);
        this.loadBoardFlow();
      });
    });
    document.querySelectorAll('input[name="maSlopeKind"]').forEach((el) => {
      el.addEventListener('change', () => {
        this.savePrefs();
        this.invalidate(['slope']);
        this.loadSlope();
      });
    });
    document.querySelectorAll('input[name="maMarginMetric"]').forEach((el) => {
      el.addEventListener('change', () => {
        this.savePrefs();
        this.invalidate(['margin']);
        this.loadMarginRank();
      });
    });
    document.querySelectorAll('input[name="maResKind"]').forEach((el) => {
      el.addEventListener('change', () => {
        this.resonanceState.kind = this.radioValue('maResKind', 'industry');
        this.savePrefs();
        if (this.views.board === 'resonance') this.loadAndRenderResonance();
      });
    });
    document.querySelectorAll('input[name="maResPeriod"]').forEach((el) => {
      el.addEventListener('change', () => {
        this.resonanceState.period = this.radioValue('maResPeriod', 'week');
        this.savePrefs();
        if (this.views.board === 'resonance') this.loadAndRenderResonance();
      });
    });
    const resWin = document.getElementById('maResWindow');
    if (resWin) {
      resWin.addEventListener('change', () => {
        this.resonanceState.window = Number(resWin.value) || 20;
        this.savePrefs();
        if (this.views.board === 'resonance') this.loadAndRenderResonance();
      });
    }
    document.querySelectorAll('input[name="maGateKind"]').forEach((el) => {
      el.addEventListener('change', () => {
        this.invalidate(['gate']);
        this.loadBoardGates();
      });
    });
    const gateShort = document.getElementById('maGateShortState');
    if (gateShort) gateShort.addEventListener('change', () => { this.invalidate(['gate']); this.loadBoardGates(); });
    const gateMid = document.getElementById('maGateMidlongState');
    if (gateMid) gateMid.addEventListener('change', () => { this.invalidate(['gate']); this.loadBoardGates(); });
    const gateObs = document.getElementById('maGateObserveOnly');
    if (gateObs) gateObs.addEventListener('change', () => { this.invalidate(['gate']); this.loadBoardGates(); });
    const obsAct = document.getElementById('maObserveCandAction');
    if (obsAct) obsAct.addEventListener('change', () => { this.invalidate(['observeCand']); this.loadObserveCandidates(); });
    const obsAdoptable = document.getElementById('maObserveCandAdoptableOnly');
    if (obsAdoptable) obsAdoptable.addEventListener('change', () => { this.invalidate(['observeCand']); this.loadObserveCandidates(); });
    const winSel = document.getElementById('maSlopeWindow');
    if (winSel) {
      winSel.addEventListener('change', () => {
        this.savePrefs();
        this.applySlopeWindowAndRender();
      });
    }

    document.querySelectorAll('.ma-view-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        const block = btn.getAttribute('data-ma-block');
        const view = btn.getAttribute('data-ma-view');
        if (!block || !view) return;
        this.setView(block, view);
      });
    });

    const map = [
      ['maStockRefreshBtn', () => { this.invalidate(['stock', 'kpiStock']); this.loadStockFlow(); this.loadKpiStockAgg(); }],
      ['maBoardRefreshBtn', () => {
        this.invalidate(['board']);
        if (this.views.board === 'resonance') this.loadAndRenderResonance({ force: true });
        else this.loadBoardFlow();
      }],
      ['maSlopeRefreshBtn', () => { this.invalidate(['slope']); this.loadSlope(); }],
      ['maMarginRefreshBtn', () => { this.invalidate(['margin', 'kpiMargin']); this.loadMarginRank(); this.loadKpiMarginSummary(); }],
      ['maGateRefreshBtn', () => { this.invalidate(['gate']); this.loadBoardGates(); }],
      ['maGateComputeBtn', () => this.triggerBoardGateCompute()],
      ['maObserveCandRefreshBtn', () => { this.invalidate(['observeCand']); this.loadObserveCandidates(); }],
      ['maObserveCandComputeBtn', () => this.triggerObserveCandCompute()],
      ['maObserveCandAdoptBtn', () => this.adoptObserveCandidates()],
      ['maStockExportBtn', () => this.exportBlock('stock')],
      ['maBoardExportBtn', () => this.exportBlock('board')],
      ['maSlopeExportBtn', () => this.exportBlock('slope')],
      ['maMarginExportBtn', () => this.exportBlock('margin')],
    ];
    map.forEach(([id, fn]) => {
      const el = document.getElementById(id);
      if (el) el.addEventListener('click', fn);
    });

    const tbody = document.getElementById('maBoardFlowTbody');
    if (tbody) {
      tbody.addEventListener('click', (ev) => {
        if (ev.target && ev.target.closest && ev.target.closest('a')) return;
        const tr = ev.target && ev.target.closest ? ev.target.closest('tr[data-board-code]') : null;
        if (!tr) return;
        const code = tr.getAttribute('data-board-code');
        const name = tr.getAttribute('data-board-name') || '';
        if (code) this.openBoardConstituents(code, name);
      });
    }

    const closeBtn = document.getElementById('maBoardConstituentsClose');
    if (closeBtn) closeBtn.addEventListener('click', () => this.closeBoardConstituents());
    const selectAllBtn = document.getElementById('maConstituentsSelectAll');
    if (selectAllBtn) {
      selectAllBtn.addEventListener('click', () => this.setConstituentsChecked(true));
    }
    const clearBtn = document.getElementById('maConstituentsClear');
    if (clearBtn) {
      clearBtn.addEventListener('click', () => this.setConstituentsChecked(false));
    }
    const headerCb = document.getElementById('maConstituentsSelectAllCb');
    if (headerCb) {
      headerCb.addEventListener('change', () => this.setConstituentsChecked(!!headerCb.checked));
    }
    const batchBtn = document.getElementById('maConstituentsBatchTrade');
    if (batchBtn) {
      batchBtn.addEventListener('click', () => this.openConstituentsBatchTrade());
    }
    const rpeBtn = document.getElementById('maConstituentsRpe');
    if (rpeBtn) {
      rpeBtn.addEventListener('click', () => this.goToRpeFromConstituents());
    }
    const baBtn = document.getElementById('maConstituentsBoardAnalysis');
    if (baBtn) {
      baBtn.addEventListener('click', () => this.goToBoardAnalysisFromConstituents());
    }
    const consTbody = document.getElementById('maBoardConstituentsTbody');
    if (consTbody) {
      consTbody.addEventListener('change', (ev) => {
        const t = ev.target;
        if (t && t.classList && t.classList.contains('ma-constituent-cb')) {
          this.syncConstituentsHeaderCheckbox();
        }
      });
    }
    const modal = document.getElementById('maBoardConstituentsModal');
    if (modal) {
      modal.addEventListener('click', (ev) => {
        if (ev.target === modal) this.closeBoardConstituents();
      });
    }
    document.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape') this.closeBoardConstituents();
    });
  },

  switchSub(sub, opts) {
    const next = sub === 'gate' ? 'gate' : 'radar';
    this.activeSub = next;
    document.querySelectorAll('.ma-subtab[data-ma-sub]').forEach((btn) => {
      const on = btn.getAttribute('data-ma-sub') === next;
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    const radarPanel = document.getElementById('maSubRadar');
    const gatePanel = document.getElementById('maSubGate');
    if (radarPanel) {
      radarPanel.hidden = next !== 'radar';
      radarPanel.classList.toggle('active', next === 'radar');
    }
    if (gatePanel) {
      gatePanel.hidden = next !== 'gate';
      gatePanel.classList.toggle('active', next === 'gate');
    }
    this.savePrefs();
    if (opts && opts.loadIfStale) {
      this.loadActiveSub({ force: false });
    }
    if (next === 'radar') {
      requestAnimationFrame(() => this.resizeCharts());
    }
  },

  loadActiveSub(opts) {
    const force = !!(opts && opts.force);
    if (this.activeSub === 'gate') {
      if (force || !this.isFresh('gate')) this.loadBoardGates();
      if (force || !this.isFresh('observeCand')) this.loadObserveCandidates();
      return;
    }
    if (force || !this.isFresh('stock')) this.loadStockFlow();
    if (force || !this.isFresh('board')) {
      if (this.views.board === 'resonance') this.loadAndRenderResonance({ force });
      else this.loadBoardFlow();
    }
    if (force || !this.isFresh('slope')) this.loadSlope();
    if (force || !this.isFresh('margin')) this.loadMarginRank();
    if (force || !this.isFresh('kpiStock')) this.loadKpiStockAgg();
    if (force || !this.isFresh('kpiMargin')) this.loadKpiMarginSummary();
    requestAnimationFrame(() => this.resizeCharts());
  },

  scrollToSection(sectionId) {
    if (!sectionId) return;
    const el = document.getElementById(sectionId);
    if (!el) return;
    window.setTimeout(() => {
      try {
        el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      } catch (_) {
        el.scrollIntoView();
      }
    }, 120);
  },

  load(opts) {
    const o = opts || {};
    this.loadedOnce = true;
    this.applyButtonPermissions();
    const hash = String(o.hash || '').replace(/^#/, '').trim();
    const subParam = String(o.sub || '').trim();
    let targetSub = this.activeSub || 'radar';
    if (subParam === 'gate' || subParam === 'radar') {
      targetSub = subParam;
    } else if (hash && this.GATE_SECTIONS.has(hash)) {
      targetSub = 'gate';
    } else if (hash && /^ma(Stock|Margin|Board|Slope)/.test(hash)) {
      targetSub = 'radar';
    }
    this.switchSub(targetSub, { loadIfStale: false });
    this.loadActiveSub({ force: false });
    if (hash && document.getElementById(hash)) {
      this.scrollToSection(hash);
    }
  },

  radioValue(name, fallback) {
    const el = document.querySelector(`input[name="${name}"]:checked`);
    return el ? el.value : fallback;
  },

  isChartView(view) {
    return (
      view === 'chart' ||
      view === 'rank' ||
      view === 'trend' ||
      view === 'structure' ||
      view === 'resonance'
    );
  },

  normalizeView(block, view) {
    const v = String(view || '').trim();
    if (block === 'stock') {
      if (v === 'chart') return 'rank';
      if (v === 'rank' || v === 'trend' || v === 'structure' || v === 'list') return v;
      return 'rank';
    }
    if (block === 'board') {
      if (v === 'chart') return 'rank';
      if (v === 'rank' || v === 'trend' || v === 'structure' || v === 'resonance' || v === 'list') return v;
      return 'rank';
    }
    return v === 'list' ? 'list' : 'chart';
  },

  setView(block, view) {
    const next = this.normalizeView(block, view);
    const prev = this.views[block];
    this.views[block] = next;
    document.querySelectorAll(`.ma-view-btn[data-ma-block="${block}"]`).forEach((btn) => {
      btn.classList.toggle('active', btn.getAttribute('data-ma-view') === this.views[block]);
    });
    const ids = {
      stock: { chart: 'maStockFlowChart', table: 'maStockFlowTableWrap' },
      board: { chart: 'maBoardFlowChart', table: 'maBoardFlowTableWrap' },
      slope: { chart: 'maSlopeChart', table: 'maSlopeTableWrap' },
      margin: { chart: 'maMarginChart', table: 'maMarginTableWrap' },
    };
    const pair = ids[block];
    if (!pair) return;
    const chartEl = document.getElementById(pair.chart);
    const tableEl = document.getElementById(pair.table);
    const isChart = this.isChartView(this.views[block]);
    if (chartEl) chartEl.hidden = !isChart;
    if (tableEl) tableEl.hidden = isChart;

    if (block === 'board') {
      const resBar = document.getElementById('maResonanceBar');
      if (resBar) resBar.hidden = next !== 'resonance';
      this.updateBoardFlowHint(next);
    }

    if (block === 'board' && next === 'resonance') {
      this.loadAndRenderResonance();
      return;
    }

    // 资金流向：切换视图时按需重载（趋势走序列接口，排行/结构/列表走排名接口）
    if ((block === 'stock' || block === 'board') && next !== prev) {
      if (block === 'stock') this.loadStockFlow();
      else this.loadBoardFlow();
      return;
    }

    if (isChart) {
      requestAnimationFrame(() => {
        this.renderChart(block);
        this.resizeCharts();
      });
    }
  },

  fetchJson(url, opts) {
    const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
    const fetchOpts = opts || {};
    return fetchFn(url, fetchOpts).then(async (resp) => {
      const text = await resp.text();
      let body = {};
      try {
        body = text ? JSON.parse(text) : {};
      } catch (_) {
        body = { success: false, message: text?.slice(0, 200) || `HTTP ${resp.status}` };
      }
      if (!resp.ok) {
        if (resp.status === 401) throw new Error('请先登录后再查看或操作');
        if (resp.status === 403) throw new Error(body.detail || body.message || '当前账号无此操作权限');
        throw new Error(body.message || body.detail || `请求失败(${resp.status})`);
      }
      return body;
    });
  },

  getChartPalette() {
    const dark = this.isOpsDarkTheme();
    return {
      dark,
      ink: dark ? '#d9e2ec' : '#374151',
      muted: dark ? '#8b9aab' : '#64748b',
      split: dark ? 'rgba(217,226,236,0.12)' : '#e5e7eb',
      zeroLine: dark ? 'rgba(217,226,236,0.34)' : 'rgba(55,65,81,0.38)',
      aggColor: dark ? '#c9a227' : '#4b5563',
      tooltipBg: dark ? 'rgba(22,28,36,0.96)' : 'rgba(255,255,255,0.96)',
      tooltipBorder: dark ? 'rgba(217,226,236,0.18)' : '#e5e7eb',
      totalBar: dark ? '#64748b' : '#374151',
      posBar: dark ? '#ef4444' : '#dc2626',
      negBar: dark ? '#22c55e' : '#16a34a',
      strongLine: dark ? '#f87171' : '#dc2626',
      zoomTrack: dark ? 'rgba(217,226,236,0.08)' : 'rgba(148,163,184,0.12)',
      zoomFiller: dark ? 'rgba(201,162,39,0.28)' : 'rgba(148,163,184,0.28)',
    };
  },

  toYi(yuan) {
    if (yuan == null || !Number.isFinite(Number(yuan))) return null;
    return Math.round((Number(yuan) / 1e8) * 100) / 100;
  },

  fmtYi(yuan) {
    const v = this.toYi(yuan);
    if (v == null) return '--';
    const sign = v > 0 ? '+' : '';
    return `${sign}${v.toFixed(2)}`;
  },

  fmtNum(v, digits) {
    if (v == null || !Number.isFinite(Number(v))) return '--';
    const n = Number(v);
    const sign = n > 0 ? '+' : '';
    return `${sign}${n.toFixed(digits)}`;
  },

  fmtSlope(v) {
    if (v == null || !Number.isFinite(Number(v))) return '--';
    const n = Number(v);
    const abs = Math.abs(n);
    const digits = abs >= 0.01 ? 4 : abs >= 0.001 ? 5 : 6;
    const sign = n > 0 ? '+' : '';
    return `${sign}${n.toFixed(digits)}`;
  },

  /**
   * ln(I_t) 日斜率 × 窗口 → 约合涨跌幅。
   * 例如 60 日斜率 0.0062 ≈ e^(0.0062×60)−1 ≈ +45%。
   */
  slopeWindowReturn(slope, windowDays) {
    if (slope == null || slope === '' || windowDays == null || windowDays === '') return null;
    const s = Number(slope);
    const w = Number(windowDays);
    if (!Number.isFinite(s) || !Number.isFinite(w) || w <= 0) return null;
    const r = Math.exp(s * w) - 1;
    return Number.isFinite(r) ? r : null;
  },

  fmtWindowPct(v) {
    if (v == null || !Number.isFinite(Number(v))) return '--';
    const pct = Number(v) * 100;
    const sign = pct > 0 ? '+' : '';
    const digits = Math.abs(pct) >= 10 ? 1 : 2;
    return `${sign}${pct.toFixed(digits)}%`;
  },

  slopeEnvKey(item) {
    const row = item || {};
    const env = String(row.board_env || '').trim().toLowerCase();
    if (env === 'strong' || env === 'weak' || env === 'neutral') return env;
    const label = String(row.board_env_label || '').trim();
    if (label === '走强') return 'strong';
    if (label === '走弱') return 'weak';
    if (label === '正常') return 'neutral';
    const s = Number(row.sector_slope);
    if (!Number.isFinite(s)) return 'unknown';
    if (s < 0) return 'weak';
    return 'neutral';
  },

  fmtRange(start, end) {
    if (start && end && start !== end) return `${start} ~ ${end}`;
    return end || start || '';
  },

  setStatus(id, text, isError) {
    const el = document.getElementById(id);
    if (!el) return;
    el.textContent = text || '';
    el.classList.toggle('ma-status--error', !!isError);
  },

  setMeta(id, text) {
    const el = document.getElementById(id);
    if (el) el.textContent = text || '';
  },

  escapeHtml(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  },

  colorClass(v) {
    if (v == null || !Number.isFinite(Number(v))) return '';
    if (Number(v) > 0) return 'ma-pos';
    if (Number(v) < 0) return 'ma-neg';
    return '';
  },

  ensureChart(block, el) {
    if (!el || typeof echarts === 'undefined') return null;
    if (this.charts[block]) return this.charts[block];
    this.charts[block] = echarts.init(el);
    return this.charts[block];
  },

  buildBarOption(names, values, xName, tooltipFormatter) {
    const pal = this.getChartPalette();
    const useZoom = names.length > 20;
    const windowSize = 20;
    const startPct = useZoom
      ? Math.max(0, ((names.length - windowSize) / names.length) * 100)
      : 0;
    return {
      backgroundColor: 'transparent',
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        backgroundColor: pal.tooltipBg,
        borderColor: pal.tooltipBorder,
        textStyle: { color: pal.ink, fontSize: 12 },
        formatter: tooltipFormatter,
      },
      grid: {
        left: 108,
        right: useZoom ? 36 : 28,
        top: 12,
        bottom: 28,
      },
      dataZoom: useZoom
        ? [
            {
              type: 'slider',
              yAxisIndex: 0,
              width: 14,
              right: 4,
              start: startPct,
              end: 100,
              brushSelect: false,
              backgroundColor: pal.zoomTrack,
              fillerColor: pal.zoomFiller,
              borderColor: pal.split,
              textStyle: { color: pal.muted },
            },
            { type: 'inside', yAxisIndex: 0, start: startPct, end: 100 },
          ]
        : [],
      xAxis: {
        type: 'value',
        name: xName,
        nameLocation: 'middle',
        nameGap: 22,
        nameTextStyle: { color: pal.muted, fontSize: 11 },
        axisLabel: { fontSize: 11, color: pal.muted },
        axisLine: { lineStyle: { color: pal.split } },
        splitLine: { lineStyle: { type: 'dashed', color: pal.split } },
      },
      yAxis: {
        type: 'category',
        data: names,
        axisLine: { lineStyle: { color: pal.split } },
        axisTick: { show: false },
        axisLabel: { fontSize: 11, width: 96, overflow: 'truncate', color: pal.ink },
      },
      series: [
        {
          type: 'bar',
          data: values.map((v) => ({
            value: v,
            itemStyle: {
              color: v >= 0 ? pal.posBar : pal.negBar,
              borderRadius: v >= 0 ? [0, 2, 2, 0] : [2, 0, 0, 2],
            },
          })),
          barMaxWidth: 8,
        },
      ],
    };
  },

  fmtYiSigned(v) {
    if (v == null || !Number.isFinite(Number(v))) return '--';
    const n = Number(v);
    const sign = n > 0 ? '+' : '';
    return `${sign}${n.toFixed(2)} 亿`;
  },

  isOpsDarkTheme() {
    return !!(document.body && document.body.classList.contains('ops-map'));
  },

  /**
   * 趋势图：TopN 用左轴，合计用右轴，避免合计量级把个股/板块线压扁。
   */
  buildTrendOption(dates, aggregateYi, topEntities, aggName) {
    const dark = this.isOpsDarkTheme();
    const ink = dark ? '#d9e2ec' : '#374151';
    const muted = dark ? '#8b9aab' : '#6b7280';
    const split = dark ? 'rgba(217,226,236,0.12)' : '#e5e7eb';
    const zeroLine = dark ? 'rgba(217,226,236,0.28)' : 'rgba(55,65,81,0.35)';
    const aggColor = dark ? '#c9a227' : '#4b5563';
    const tooltipBg = dark ? 'rgba(22,28,36,0.96)' : 'rgba(255,255,255,0.96)';
    const tooltipBorder = dark ? 'rgba(217,226,236,0.18)' : '#e5e7eb';
    const aggLabel = aggName || '合计';

    const series = [];
    (topEntities || []).forEach((ent, idx) => {
      const color = this.TOP_LINE_COLORS[idx % this.TOP_LINE_COLORS.length];
      series.push({
        name: ent.name,
        type: 'line',
        yAxisIndex: 0,
        data: ent.values,
        smooth: 0.25,
        showSymbol: false,
        connectNulls: false,
        lineStyle: { width: 2.2, color },
        itemStyle: { color },
        emphasis: { focus: 'series', lineStyle: { width: 3 } },
        z: 3,
      });
    });
    series.push({
      name: aggLabel,
      type: 'line',
      yAxisIndex: 1,
      data: aggregateYi,
      smooth: 0.2,
      showSymbol: false,
      connectNulls: false,
      lineStyle: { width: 1.6, color: aggColor, type: 'dashed' },
      itemStyle: { color: aggColor },
      areaStyle: {
        color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
          { offset: 0, color: dark ? 'rgba(201,162,39,0.16)' : 'rgba(75,85,99,0.12)' },
          { offset: 1, color: dark ? 'rgba(201,162,39,0.02)' : 'rgba(75,85,99,0.01)' },
        ]),
      },
      emphasis: { focus: 'series' },
      z: 1,
    });

    return {
      backgroundColor: 'transparent',
      color: this.TOP_LINE_COLORS,
      tooltip: {
        trigger: 'axis',
        backgroundColor: tooltipBg,
        borderColor: tooltipBorder,
        textStyle: { color: ink, fontSize: 12 },
        axisPointer: {
          type: 'cross',
          crossStyle: { color: muted },
          lineStyle: { color: muted, type: 'dashed' },
        },
        formatter: (params) => {
          const list = Array.isArray(params) ? params : [params];
          const head = (list[0] && list[0].axisValueLabel) || '';
          const lines = list.map((p) => {
            const v = p.value;
            const axisHint = p.seriesName === aggLabel ? '（右轴）' : '';
            return `${p.marker || ''}${p.seriesName || ''}${axisHint}：${this.fmtYiSigned(
              v == null ? null : Number(v)
            )}`;
          });
          return [head, ...lines].join('<br/>');
        },
      },
      legend: {
        type: 'scroll',
        top: 4,
        left: 8,
        right: 8,
        itemWidth: 14,
        itemHeight: 8,
        itemGap: 12,
        textStyle: { fontSize: 12, color: ink },
        pageIconColor: muted,
        pageTextStyle: { color: muted },
      },
      grid: { left: 56, right: 58, top: 44, bottom: 32, containLabel: false },
      xAxis: {
        type: 'category',
        data: dates,
        boundaryGap: false,
        axisLine: { lineStyle: { color: split } },
        axisTick: { show: false },
        axisLabel: {
          fontSize: 10,
          color: muted,
          hideOverlap: true,
          formatter: (v) => (v && String(v).length >= 10 ? String(v).slice(5) : v),
        },
        splitLine: { show: false },
      },
      yAxis: [
        {
          type: 'value',
          name: '标的(亿)',
          nameGap: 8,
          nameTextStyle: { fontSize: 11, color: muted },
          axisLabel: { fontSize: 11, color: muted },
          axisLine: { show: false },
          axisTick: { show: false },
          splitLine: { lineStyle: { type: 'dashed', color: split } },
          scale: true,
          markLine: undefined,
        },
        {
          type: 'value',
          name: '合计(亿)',
          nameGap: 8,
          nameTextStyle: { fontSize: 11, color: muted },
          axisLabel: { fontSize: 11, color: muted },
          axisLine: { show: false },
          axisTick: { show: false },
          splitLine: { show: false },
          scale: true,
        },
      ],
      series: series.map((s, i) => {
        // 左轴画零线，便于读正负
        if (i === 0) {
          return {
            ...s,
            markLine: {
              silent: true,
              symbol: 'none',
              label: { show: false },
              data: [{ yAxis: 0, lineStyle: { color: zeroLine, width: 1, type: 'solid' } }],
            },
          };
        }
        return s;
      }),
    };
  },

  buildWaterfallOption(steps, periodLabel) {
    const pal = this.getChartPalette();
    const names = steps.map((s) => s.name);
    const helpers = [];
    const display = [];
    let running = 0;
    steps.forEach((step, idx) => {
      const v = step.valueYi;
      const isTotal = idx === steps.length - 1;
      if (isTotal) {
        helpers.push(v >= 0 ? 0 : v);
        display.push({
          value: Math.abs(v),
          itemStyle: { color: pal.totalBar, borderRadius: [3, 3, 3, 3] },
        });
        return;
      }
      if (v >= 0) {
        helpers.push(running);
        display.push({
          value: v,
          itemStyle: { color: pal.posBar, borderRadius: [3, 3, 0, 0] },
        });
        running += v;
      } else {
        helpers.push(running + v);
        display.push({
          value: Math.abs(v),
          itemStyle: { color: pal.negBar, borderRadius: [0, 0, 3, 3] },
        });
        running += v;
      }
    });
    return {
      backgroundColor: 'transparent',
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        backgroundColor: pal.tooltipBg,
        borderColor: pal.tooltipBorder,
        textStyle: { color: pal.ink, fontSize: 12 },
        formatter: (params) => {
          const list = Array.isArray(params) ? params : [params];
          const p = list.find((x) => x && x.seriesName === '变动');
          const idx = Number(p && p.dataIndex);
          const step = Number.isFinite(idx) ? steps[idx] : undefined;
          if (!step) return '';
          return `${step.name}<br/>${periodLabel}：${this.fmtYiSigned(step.valueYi)}`;
        },
      },
      grid: { left: 48, right: 20, top: 16, bottom: 64 },
      xAxis: {
        type: 'category',
        data: names,
        axisLine: { lineStyle: { color: pal.split } },
        axisTick: { show: false },
        axisLabel: {
          fontSize: 10,
          color: pal.ink,
          interval: 0,
          rotate: names.length > 6 ? 28 : 0,
          width: 72,
          overflow: 'truncate',
        },
      },
      yAxis: {
        type: 'value',
        name: '净流入(亿)',
        nameTextStyle: { color: pal.muted, fontSize: 11 },
        axisLabel: { fontSize: 11, color: pal.muted },
        splitLine: { lineStyle: { type: 'dashed', color: pal.split } },
      },
      series: [
        {
          name: '辅助',
          type: 'bar',
          stack: 'wf',
          data: helpers,
          itemStyle: { borderColor: 'transparent', color: 'transparent' },
          emphasis: {
            itemStyle: { borderColor: 'transparent', color: 'transparent' },
          },
          barMaxWidth: 28,
        },
        {
          name: '变动',
          type: 'bar',
          stack: 'wf',
          data: display,
          barMaxWidth: 28,
          label: {
            show: true,
            position: 'top',
            fontSize: 10,
            color: pal.ink,
            formatter: (p) => {
              const idx = Number(p && p.dataIndex);
              const step = Number.isFinite(idx) ? steps[idx] : undefined;
              if (!step) return '';
              return this.fmtYiSigned(step.valueYi).replace(' 亿', '');
            },
          },
        },
      ],
    };
  },

  buildStructureSteps(items, valueKey, nameFn, sides) {
    const lim = sides || this.WATERFALL_SIDES;
    const sorted = [...(items || [])]
      .filter((x) => x[valueKey] != null && Number.isFinite(Number(x[valueKey])))
      .sort((a, b) => Number(b[valueKey]) - Number(a[valueKey]));
    const inflows = sorted.filter((x) => Number(x[valueKey]) > 0).slice(0, lim);
    const outflows = sorted
      .filter((x) => Number(x[valueKey]) < 0)
      .slice(-lim)
      .reverse();
    const steps = [];
    inflows.forEach((r) => {
      steps.push({ name: nameFn(r), valueYi: this.toYi(r[valueKey]) || 0 });
    });
    outflows.forEach((r) => {
      steps.push({ name: nameFn(r), valueYi: this.toYi(r[valueKey]) || 0 });
    });
    const total = steps.reduce((s, x) => s + x.valueYi, 0);
    steps.push({ name: '结构净额', valueYi: Math.round(total * 100) / 100 });
    return steps;
  },

  renderChart(block) {
    if (!this.isChartView(this.views[block])) return;
    if (typeof echarts === 'undefined') {
      const statusMap = {
        stock: 'maStockFlowStatus',
        board: 'maBoardFlowStatus',
        slope: 'maSlopeStatus',
        margin: 'maMarginStatus',
      };
      this.setStatus(
        statusMap[block] || 'maStockFlowStatus',
        '图表库未加载，请刷新页面或切换到列表查看',
        true
      );
      return;
    }
    if (block === 'stock') this.renderStockChart();
    else if (block === 'margin') this.renderMarginChart();
    else if (block === 'board') this.renderBoardChart();
    else if (block === 'slope') this.renderSlopeChart();
  },

  /* ---------- 顶部 KPI 摘要（各自独立标注截至日） ---------- */

  setKpi(valId, dateId, valText, dateText, cls) {
    const ve = document.getElementById(valId);
    const de = document.getElementById(dateId);
    if (ve) {
      ve.textContent = valText || '--';
      ve.classList.remove('ma-pos', 'ma-neg');
      if (cls) ve.classList.add(cls);
    }
    if (de) de.textContent = dateText || '--';
  },

  async loadKpiStockAgg() {
    const req = this.nextRequest('kpiStock');
    try {
      const q = new URLSearchParams({ period: 'day', top_n: '1' });
      const body = await this.fetchJson(
        `${this.API_BASE_URL}/api/stock_fund_flow/trend_series?${q.toString()}`,
        { signal: req.signal }
      );
      if (!this.isCurrentReq('kpiStock', req.seq)) return;
      if (!body.success) throw new Error(body.message || '加载失败');
      const data = body.data || {};
      const dates = Array.isArray(data.dates) ? data.dates : [];
      const arr = (data.aggregate && data.aggregate.net_amount) || [];
      let lastVal = null;
      let lastDate = '';
      for (let i = Math.min(dates.length, arr.length) - 1; i >= 0; i -= 1) {
        if (arr[i] != null && Number.isFinite(Number(arr[i]))) {
          lastVal = Number(arr[i]);
          lastDate = String(dates[i] || '');
          break;
        }
      }
      this.cache.kpi.stockAgg = { value: lastVal, date: lastDate };
      this.markLoaded('kpiStock');
      this.setKpi(
        'maKpiStockFlowVal',
        'maKpiStockFlowDate',
        lastVal == null ? '--' : `${this.fmtYi(lastVal)} 亿`,
        lastDate ? `截至 ${lastDate}` : '暂无数据',
        this.colorClass(lastVal)
      );
    } catch (e) {
      if (this.isAbortError(e) || !this.isCurrentReq('kpiStock', req.seq)) return;
      this.setKpi('maKpiStockFlowVal', 'maKpiStockFlowDate', '--', '暂不可用');
    }
  },

  async loadKpiMarginSummary() {
    const req = this.nextRequest('kpiMargin');
    try {
      if (typeof MarginUI === 'undefined' || typeof MarginUI.loadMarketSummary !== 'function') {
        throw new Error('MarginUI 未加载');
      }
      const res = await MarginUI.loadMarketSummary(this.API_BASE_URL, undefined, { signal: req.signal });
      if (!this.isCurrentReq('kpiMargin', req.seq)) return;
      const body = res.payload || {};
      if (!res.ok || !body.success || !body.data || !body.data.available) {
        this.setKpi('maKpiMarginVal', 'maKpiMarginDate', '--', '暂无披露数据');
        return;
      }
      const m = body.data;
      this.cache.kpi.marginSummary = m;
      this.markLoaded('kpiMargin');
      const balYi = m.rzye_sum != null && Number.isFinite(Number(m.rzye_sum))
        ? `${(Number(m.rzye_sum) / 1e8).toFixed(0)}亿`
        : '--';
      const netYi = m.rz_net_sum != null && Number.isFinite(Number(m.rz_net_sum))
        ? `${Number(m.rz_net_sum) >= 0 ? '+' : ''}${(Number(m.rz_net_sum) / 1e8).toFixed(0)}亿`
        : '--';
      this.setKpi(
        'maKpiMarginVal',
        'maKpiMarginDate',
        `${balYi} / ${netYi}`,
        `披露日 ${m.trade_date || '--'}`,
        this.colorClass(m.rz_net_sum)
      );
    } catch (e) {
      if (this.isAbortError(e) || !this.isCurrentReq('kpiMargin', req.seq)) return;
      this.setKpi('maKpiMarginVal', 'maKpiMarginDate', '--', '暂不可用');
    }
  },

  updateKpiBoardFlow(items, meta) {
    const m = meta || {};
    const kindLabel = m.kind === 'concept' ? '概念板' : '行业板';
    const labelEl = document.getElementById('maKpiBoardFlowLabel');
    if (labelEl) labelEl.textContent = `${kindLabel}主力净流入合计(${m.period_label || '日'})`;
    const valid = (items || []).filter(
      (r) => r.main_net_inflow != null && Number.isFinite(Number(r.main_net_inflow))
    );
    if (!valid.length) {
      this.setKpi('maKpiBoardFlowVal', 'maKpiBoardFlowDate', '--', '暂无数据');
      return;
    }
    const sum = valid.reduce((acc, r) => acc + Number(r.main_net_inflow), 0);
    const range = this.fmtRange(m.start_date, m.end_date);
    this.setKpi(
      'maKpiBoardFlowVal',
      'maKpiBoardFlowDate',
      `${this.fmtYi(sum)} 亿`,
      range ? `${range} · ${valid.length} 板` : `${valid.length} 板`,
      this.colorClass(sum)
    );
  },

  updateKpiIndustryStrongFromRaw(rawIndustry) {
    const items = this.normalizeSlopeItems(rawIndustry || [], 60);
    if (!items.length) {
      this.setKpi('maKpiIndustryStrongVal', 'maKpiIndustryStrongDate', '--', '暂无斜率数据');
      return;
    }
    const strongCount = items.filter((x) => this.slopeEnvKey(x) === 'strong').length;
    const pct = (strongCount / items.length) * 100;
    let asof = '';
    for (let i = items.length - 1; i >= 0; i -= 1) {
      if (items[i].slope_asof_date) {
        asof = items[i].slope_asof_date;
        break;
      }
    }
    this.setKpi(
      'maKpiIndustryStrongVal',
      'maKpiIndustryStrongDate',
      `${pct.toFixed(1)}% (${strongCount}/${items.length})`,
      asof ? `截至 ${asof}` : '行业 60 日窗',
      pct >= 50 ? 'ma-pos' : ''
    );
  },

  /* ---------- 两融排行 ---------- */

  marginMetricLabel(metric) {
    const map = {
      rz_net: '融资净买入',
      rzmre: '融资买入额',
      rzye: '融资余额',
      rzye_drop_5d: '近5日余额降幅',
      crowding: '拥挤度',
    };
    return map[metric] || metric;
  },

  fmtMarginValue(metric, value) {
    if (value == null || Number.isNaN(Number(value))) return '--';
    if (metric === 'rzye_drop_5d' || metric === 'crowding') {
      return `${(Number(value) * 100).toFixed(2)}%`;
    }
    return this.fmtYi(value);
  },

  async loadMarginRank() {
    const metric = this.radioValue('maMarginMetric', 'rz_net');
    const statusId = 'maMarginStatus';
    const req = this.nextRequest('margin');
    this.setStatus(statusId, '加载中…', false);
    try {
      if (typeof MarginUI === 'undefined') {
        throw new Error('两融组件未加载');
      }
      const res = await MarginUI.loadRank(this.API_BASE_URL, metric, {
        limit: 40,
        side: 'top',
        universe: 'ashare',
        signal: req.signal,
      });
      if (!this.isCurrentReq('margin', req.seq)) return;
      const body = res.payload || {};
      if (!res.ok || !body.success) throw new Error(body.message || '加载失败');
      const data = body.data || {};
      const items = this.sortMarginItemsForChart(Array.isArray(data.items) ? data.items : []);
      this.cache.margin = {
        ...this.cache.margin,
        items,
        meta: {
          metric,
          metric_label: this.marginMetricLabel(metric),
          trade_date: data.trade_date || null,
          universe: data.universe || 'ashare',
          disclaimer: data.disclaimer || '',
          note: data.note || '',
        },
      };
      this.markLoaded('margin');
      const parts = [
        this.marginMetricLabel(metric),
        data.universe === 'all' ? '全市场' : '仅 A 股',
        data.trade_date ? `披露日 ${data.trade_date}` : null,
        items.length ? `${items.length} 只` : null,
      ].filter(Boolean);
      this.setMeta('maMarginMeta', parts.join(' · '));
      const hint = document.getElementById('maMarginHint');
      if (hint) {
        const extra = metric === 'rzye_drop_5d'
          ? '正值表示近5个交易日融资余额下降。'
          : metric === 'crowding'
            ? '分母流通市值取最近可得行情日。'
            : '';
        const base =
          data.note ||
          data.disclaimer ||
          '交易所两融 T+1 披露；默认仅 A 股（不含 ETF/债券）；拥挤度/降幅为旁证，不能证明机构爆仓。';
        hint.textContent = `${base}${extra ? ' ' + extra : ''}`;
      }
      this.renderMarginTable();
      this.renderChart('margin');
      this.setStatus(statusId, items.length ? '' : '暂无两融排行（请先日采）', false);
    } catch (e) {
      if (this.isAbortError(e) || !this.isCurrentReq('margin', req.seq)) return;
      this.cache.margin = { items: [], meta: {} };
      this.renderMarginTable();
      this.setStatus(statusId, e.message || '加载失败', true);
      if (window.CommonUtils) CommonUtils.showToast(e.message || '两融排行加载失败', 'error');
    }
  },

  renderMarginChart() {
    const el = document.getElementById('maMarginChart');
    const chart = this.ensureChart('margin', el);
    if (!chart) return;
    const rawItems = this.cache.margin.items || [];
    const items = this.sortMarginItemsForChart(rawItems);
    const metric = (this.cache.margin.meta && this.cache.margin.meta.metric) || 'rz_net';
    const label = (this.cache.margin.meta && this.cache.margin.meta.metric_label) || '两融';
    if (!items.length) {
      chart.clear();
      return;
    }
    const names = items.map((r) => String(r.name || r.code || '--'));
    const values = items.map((r) => {
      const v = Number(r.value);
      if (!Number.isFinite(v)) return 0;
      if (metric === 'rzye_drop_5d' || metric === 'crowding') return Number((v * 100).toFixed(4));
      return this.toYi(v) || 0;
    });
    const unit =
      metric === 'rzye_drop_5d' || metric === 'crowding' ? `${label}(%)` : `${label}(亿)`;
    const option = this.buildBarOption(names, values, unit, (params) => {
      const list = Array.isArray(params) ? params : [params];
      const p = list[0] || {};
      const idx = Number(p.dataIndex);
      const row = Number.isFinite(idx) ? items[idx] : undefined;
      const v = Number(p.value);
      const sign = v > 0 ? '+' : '';
      const valTxt =
        metric === 'rzye_drop_5d' || metric === 'crowding'
          ? `${sign}${v.toFixed(2)}%`
          : `${sign}${v.toFixed(2)} 亿`;
      return [
        `${p.name || ''}${row?.code ? `（${row.code}）` : ''}`,
        `${label}：${valTxt}`,
        `融资余额：${this.fmtYi(row?.rzye)} 亿`,
        row?.rz_net != null ? `融资净买入：${this.fmtYi(row.rz_net)} 亿` : '',
        `<span style="color:#94a3b8">点击打开个股交易分析</span>`,
      ]
        .filter(Boolean)
        .join('<br/>');
    });
    chart.setOption(option, true);
    chart.resize();
    if (!this._marginClickBound) {
      this._marginClickBound = true;
      chart.on('click', (params) => {
        const idx = Number(params && params.dataIndex);
        const list = this.sortMarginItemsForChart(this.cache.margin.items || []);
        const row = Number.isFinite(idx) ? list[idx] : null;
        if (row && row.code) {
          const href = this.stockAnalysisHref(row.code, row.name || '');
          if (href) window.open(href, '_blank', 'noopener');
        }
      });
    }
  },

  renderMarginTable() {
    const tbody = document.getElementById('maMarginTbody');
    if (!tbody) return;
    const items = this.cache.margin.items || [];
    const metric = (this.cache.margin.meta && this.cache.margin.meta.metric) || 'rz_net';
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="ma-empty">暂无数据</td></tr>';
      return;
    }
    const rows = this.sortMarginItemsForTable(items);
    tbody.innerHTML = rows
      .map((r, i) => {
        const val = Number(r.value);
        const href = this.stockAnalysisHref(r.code || '', r.name || '');
        return `<tr>
          <td>${i + 1}</td>
          <td><a class="ma-code-link" href="${this.escapeHtml(href)}" target="_blank" rel="noopener">${this.escapeHtml(r.code || '--')}</a></td>
          <td>${this.escapeHtml(r.name || '--')}</td>
          <td class="ma-num ${this.colorClass(val)}">${this.escapeHtml(this.fmtMarginValue(metric, r.value))}</td>
          <td class="ma-num">${this.fmtYi(r.rzye)}</td>
          <td class="ma-num ${this.colorClass(r.rz_net)}">${this.fmtYi(r.rz_net)}</td>
        </tr>`;
      })
      .join('');
  },

  /* ---------- 个股资金流向 ---------- */

  async loadStockFlow() {
    const view = this.normalizeView('stock', this.views.stock);
    this.views.stock = view;
    if (view === 'trend') {
      await this.loadStockTrend();
      return;
    }
    const period = this.radioValue('maStockPeriod', 'day');
    const statusId = 'maStockFlowStatus';
    const req = this.nextRequest('stock');
    this.setStatus(statusId, '加载中…', false);
    try {
      const q = new URLSearchParams({
        period,
        sides: String(this.STOCK_SIDES),
      });
      const body = await this.fetchJson(
        `${this.API_BASE_URL}/api/stock_fund_flow/rank?${q.toString()}`,
        { signal: req.signal }
      );
      if (!this.isCurrentReq('stock', req.seq)) return;
      if (!body.success) throw new Error(body.message || '加载失败');
      const data = body.data || {};
      const items = Array.isArray(data.items) ? data.items : [];
      items.sort((a, b) => Number(a.net_amount || 0) - Number(b.net_amount || 0));
      this.cache.stock = {
        items,
        meta: {
          period: data.period || period,
          period_label: data.period_label || '日',
          start_date: data.start_date || null,
          end_date: data.end_date || null,
          sides: data.sides != null ? data.sides : this.STOCK_SIDES,
          total_universe: data.total_universe,
        },
        trend: this.cache.stock.trend || null,
      };
      this.markLoaded('stock');
      const range = this.fmtRange(data.start_date, data.end_date);
      const parts = [
        `${data.period_label || '日'}净流入`,
        range || null,
        items.length ? `${items.length} 只` : null,
        data.sides != null ? `两端各 ${data.sides}` : null,
      ].filter(Boolean);
      this.setMeta('maStockFlowMeta', parts.join(' · '));
      this.renderStockTable();
      this.renderChart('stock');
      this.setStatus(statusId, items.length ? '' : '暂无个股资金流（请先日采同花顺资金流向）', false);
    } catch (e) {
      if (this.isAbortError(e) || !this.isCurrentReq('stock', req.seq)) return;
      this.cache.stock = { items: [], meta: {}, trend: null };
      this.renderStockTable();
      this.setStatus(statusId, e.message || '加载失败', true);
      if (window.CommonUtils) CommonUtils.showToast(e.message || '个股资金流向加载失败', 'error');
    }
  },

  async loadStockTrend() {
    const period = this.radioValue('maStockPeriod', 'day');
    const statusId = 'maStockFlowStatus';
    const req = this.nextRequest('stock');
    this.setStatus(statusId, '加载中…', false);
    try {
      const q = new URLSearchParams({ period, top_n: '5' });
      const body = await this.fetchJson(
        `${this.API_BASE_URL}/api/stock_fund_flow/trend_series?${q.toString()}`,
        { signal: req.signal }
      );
      if (!this.isCurrentReq('stock', req.seq)) return;
      if (!body.success) throw new Error(body.message || '加载趋势失败');
      const data = body.data || {};
      const dates = Array.isArray(data.dates) ? data.dates : [];
      this.cache.stock.trend = data;
      this.cache.stock.meta = {
        ...(this.cache.stock.meta || {}),
        period: data.period || period,
        period_label: data.period_label || '日',
        start_date: data.start_date || null,
        end_date: data.end_date || null,
        trend_days: data.trend_days,
      };
      this.markLoaded('stock');
      const range = this.fmtRange(data.start_date, data.end_date);
      const trendDays =
        data.trend_days || this.TREND_DAYS_BY_PERIOD[period] || 20;
      const parts = [
        `近 ${trendDays} 交易日净流入`,
        range || null,
        (data.top_entities || []).length
          ? `Top${(data.top_entities || []).length}`
          : null,
      ].filter(Boolean);
      this.setMeta('maStockFlowMeta', parts.join(' · '));
      this.renderChart('stock');
      this.setStatus(
        statusId,
        dates.length ? '' : '暂无个股资金流趋势（请先日采同花顺资金流向）',
        false
      );
    } catch (e) {
      if (this.isAbortError(e) || !this.isCurrentReq('stock', req.seq)) return;
      this.cache.stock.trend = null;
      this.setStatus(statusId, e.message || '加载趋势失败', true);
      if (window.CommonUtils) CommonUtils.showToast(e.message || '个股资金流向趋势加载失败', 'error');
    }
  },

  renderStockChart() {
    const el = document.getElementById('maStockFlowChart');
    const chart = this.ensureChart('stock', el);
    if (!chart) return;
    const view = this.normalizeView('stock', this.views.stock);
    const label = (this.cache.stock.meta && this.cache.stock.meta.period_label) || '日';

    if (view === 'trend') {
      const trend = this.cache.stock.trend || {};
      const dates = trend.dates || [];
      if (!dates.length) {
        chart.clear();
        return;
      }
      const agg = ((trend.aggregate && trend.aggregate.net_amount) || []).map((v) =>
        this.toYi(v)
      );
      const tops = (trend.top_entities || []).map((ent) => ({
        name: String(ent.name || ent.code || '--'),
        values: (ent.net_amount || []).map((v) => this.toYi(v)),
      }));
      chart.setOption(this.buildTrendOption(dates, agg, tops, '全市场合计'), true);
      chart.resize();
      return;
    }

    if (view === 'structure') {
      const steps = this.buildStructureSteps(
        this.cache.stock.items || [],
        'net_amount',
        (r) => String(r.name || r.code || '--')
      );
      if (steps.length <= 1) {
        chart.clear();
        return;
      }
      chart.setOption(this.buildWaterfallOption(steps, label), true);
      chart.resize();
      return;
    }

    const items = this.cache.stock.items || [];
    if (!items.length) {
      chart.clear();
      return;
    }
    const names = items.map((r) => String(r.name || r.code || '--'));
    const values = items.map((r) => this.toYi(r.net_amount) || 0);
    const meta = items.map((r) => ({
      code: r.code,
      inflow: r.inflow_amount,
      outflow: r.outflow_amount,
      days: r.days_count,
    }));
    const option = this.buildBarOption(names, values, `${label}净流入(亿)`, (params) => {
      const list = Array.isArray(params) ? params : [params];
      const p = list[0] || {};
      const idx = Number(p.dataIndex);
      const m = Number.isFinite(idx) ? meta[idx] : undefined;
      const v = Number(p.value);
      const sign = v > 0 ? '+' : '';
      return [
        `${p.name || ''}${m?.code ? `（${m.code}）` : ''}`,
        `${label}净流入：${sign}${v.toFixed(2)} 亿`,
        `流入：${this.fmtYi(m?.inflow)} 亿`,
        `流出：${this.fmtYi(m?.outflow)} 亿`,
        m?.days != null ? `覆盖交易日：${m.days}` : '',
        `<span style="color:#94a3b8">点击打开个股交易分析</span>`,
      ]
        .filter(Boolean)
        .join('<br/>');
    });
    chart.setOption(option, true);
    chart.resize();
    if (!this._stockClickBound) {
      this._stockClickBound = true;
      chart.on('click', (params) => {
        if (this.normalizeView('stock', this.views.stock) !== 'rank') return;
        const idx = Number(params && params.dataIndex);
        const row = Number.isFinite(idx) ? (this.cache.stock.items || [])[idx] : null;
        if (row && row.code) {
          const href = this.stockAnalysisHref(row.code, row.name || '');
          if (href) window.open(href, '_blank', 'noopener');
        }
      });
    }
  },

  renderStockTable() {
    const tbody = document.getElementById('maStockFlowTbody');
    if (!tbody) return;
    const items = this.cache.stock.items || [];
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="7" class="ma-empty">暂无数据</td></tr>';
      return;
    }
    // 列表按净流入强→弱展示，便于阅读
    const rows = [...items].sort((a, b) => Number(b.net_amount || 0) - Number(a.net_amount || 0));
    tbody.innerHTML = rows
      .map((r, i) => {
        const net = Number(r.net_amount);
        const href = this.stockAnalysisHref(r.code || '', r.name || '');
        return `<tr>
          <td>${i + 1}</td>
          <td><a class="ma-code-link" href="${this.escapeHtml(href)}" target="_blank" rel="noopener">${this.escapeHtml(r.code || '--')}</a></td>
          <td>${this.escapeHtml(r.name || '--')}</td>
          <td class="ma-num ${this.colorClass(net)}">${this.fmtYi(r.net_amount)}</td>
          <td class="ma-num">${this.fmtYi(r.inflow_amount)}</td>
          <td class="ma-num">${this.fmtYi(r.outflow_amount)}</td>
          <td class="ma-num">${r.days_count != null ? r.days_count : '--'}</td>
        </tr>`;
      })
      .join('');
  },

  /* ---------- 板块资金流向 ---------- */

  async loadBoardFlow() {
    const view = this.normalizeView('board', this.views.board);
    this.views.board = view;
    if (view === 'trend') {
      await this.loadBoardTrend();
      return;
    }
    if (view === 'resonance') {
      await this.loadAndRenderResonance();
      return;
    }
    const kind = this.radioValue('maBoardKind', 'industry');
    const period = this.radioValue('maBoardPeriod', 'day');
    const statusId = 'maBoardFlowStatus';
    const req = this.nextRequest('board');
    this.setStatus(statusId, '加载中…', false);
    try {
      const q = new URLSearchParams({
        board_kind: kind,
        period,
        board_code_source: this.BOARD_CODE_SOURCE,
      });
      const body = await this.fetchJson(
        `${this.API_BASE_URL}/api/board_fund_flow/rank?${q.toString()}`,
        { signal: req.signal }
      );
      if (!this.isCurrentReq('board', req.seq)) return;
      if (!body.success) throw new Error(body.message || '加载失败');
      const data = body.data || {};
      const items = Array.isArray(data.items) ? data.items : [];
      items.sort(
        (a, b) => Number(a.main_net_inflow || 0) - Number(b.main_net_inflow || 0)
      );
      const meta = {
        kind,
        period: data.period || period,
        period_label: data.period_label || '日',
        start_date: data.start_date || null,
        end_date: data.end_date || null,
      };
      this.cache.board.rankByKey[`${kind}:${period}`] = { items, meta, ts: Date.now() };
      this.cache.board = {
        ...this.cache.board,
        items,
        meta,
      };
      this.markLoaded('board');
      this.updateKpiBoardFlow(items, meta);
      const kindLabel = kind === 'concept' ? '概念' : '行业';
      const range = this.fmtRange(data.start_date, data.end_date);
      const parts = [
        kindLabel,
        `${data.period_label || '日'}净流入`,
        range || null,
        items.length ? `${items.length} 个` : null,
      ].filter(Boolean);
      this.setMeta('maBoardFlowMeta', parts.join(' · '));
      this.updateBoardFlowHint(view);
      this.renderBoardTable();
      this.renderChart('board');
      this.setStatus(statusId, items.length ? '' : '暂无板块资金流（请先日采）', false);
    } catch (e) {
      if (this.isAbortError(e) || !this.isCurrentReq('board', req.seq)) return;
      this.cache.board = { ...this.cache.board, items: [], meta: {} };
      this.renderBoardTable();
      this.setStatus(statusId, e.message || '加载失败', true);
      if (window.CommonUtils) CommonUtils.showToast(e.message || '板块资金流向加载失败', 'error');
    }
  },

  async loadBoardTrend() {
    const kind = this.radioValue('maBoardKind', 'industry');
    const period = this.radioValue('maBoardPeriod', 'day');
    const statusId = 'maBoardFlowStatus';
    const req = this.nextRequest('board');
    this.setStatus(statusId, '加载中…', false);
    try {
      const q = new URLSearchParams({
        board_kind: kind,
        period,
        board_code_source: this.BOARD_CODE_SOURCE,
        top_n: '5',
      });
      const body = await this.fetchJson(
        `${this.API_BASE_URL}/api/board_fund_flow/trend_series?${q.toString()}`,
        { signal: req.signal }
      );
      if (!this.isCurrentReq('board', req.seq)) return;
      if (!body.success) throw new Error(body.message || '加载趋势失败');
      const data = body.data || {};
      const dates = Array.isArray(data.dates) ? data.dates : [];
      this.cache.board.trend = data;
      this.cache.board.meta = {
        ...(this.cache.board.meta || {}),
        kind,
        period: data.period || period,
        period_label: data.period_label || '日',
        start_date: data.start_date || null,
        end_date: data.end_date || null,
        trend_days: data.trend_days,
      };
      this.markLoaded('board');
      const kindLabel = kind === 'concept' ? '概念' : '行业';
      const range = this.fmtRange(data.start_date, data.end_date);
      const trendDays =
        data.trend_days || this.TREND_DAYS_BY_PERIOD[period] || 20;
      const parts = [
        kindLabel,
        `近 ${trendDays} 交易日净流入`,
        range || null,
        (data.top_entities || []).length
          ? `Top${(data.top_entities || []).length}`
          : null,
      ].filter(Boolean);
      this.setMeta('maBoardFlowMeta', parts.join(' · '));
      this.updateBoardFlowHint('trend');
      this.renderChart('board');
      this.setStatus(statusId, dates.length ? '' : '暂无板块资金流趋势（请先日采）', false);
    } catch (e) {
      if (this.isAbortError(e) || !this.isCurrentReq('board', req.seq)) return;
      this.cache.board.trend = null;
      this.setStatus(statusId, e.message || '加载趋势失败', true);
      if (window.CommonUtils) CommonUtils.showToast(e.message || '板块资金流向趋势加载失败', 'error');
    }
  },

  boardAnalysisHref(kind, code) {
    const q = new URLSearchParams({
      tab: 'board-analysis',
      board_kind: kind === 'concept' ? 'concept' : 'industry',
      board_codes: String(code || '').trim(),
      board_code_source: this.BOARD_CODE_SOURCE || 'tonghuashun',
    });
    return `analysis.html?${q.toString()}`;
  },

  async loadAndRenderResonance(opts) {
    const force = !!(opts && opts.force);
    const kind = this.resonanceState.kind === 'concept' ? 'concept' : 'industry';
    const period = ['day', 'week', 'month'].includes(this.resonanceState.period)
      ? this.resonanceState.period
      : 'week';
    const win = Number(this.resonanceState.window) || 20;
    const statusId = 'maBoardFlowStatus';
    const metaEl = document.getElementById('maResonanceMeta');
    const req = this.nextRequest('resonance');
    this.setStatus(statusId, '加载共振数据中…', false);
    try {
      const rankKey = `${kind}:${period}`;
      const cachedRank = this.cache.board.rankByKey && this.cache.board.rankByKey[rankKey];
      const rankFresh = cachedRank && (Date.now() - cachedRank.ts) < this.TAB_CACHE_TTL_MS;
      const slopeCached = this.cache.slope.rawByKind && this.cache.slope.rawByKind[kind];
      const slopeFresh = slopeCached && (Date.now() - slopeCached.ts) < this.TAB_CACHE_TTL_MS;

      const jobs = [];
      if (!force && rankFresh) {
        jobs.push(Promise.resolve({ reuse: true, payload: cachedRank }));
      } else {
        const q = new URLSearchParams({
          board_kind: kind,
          period,
          board_code_source: this.BOARD_CODE_SOURCE,
        });
        jobs.push(
          this.fetchJson(`${this.API_BASE_URL}/api/board_fund_flow/rank?${q.toString()}`, {
            signal: req.signal,
          })
        );
      }

      if (!force && slopeFresh) {
        jobs.push(Promise.resolve({ reuse: true, payload: slopeCached }));
      } else {
        const sp =
          kind === 'concept'
            ? '/api/market/concept_board/list'
            : '/api/market/industry_board/list';
        const sq = new URLSearchParams({ board_code_source: this.BOARD_CODE_SOURCE });
        jobs.push(
          this.fetchJson(`${this.API_BASE_URL}${sp}?${sq.toString()}`, {
            signal: req.signal,
          })
        );
      }

      const [flowRes, slopeRes] = await Promise.all(jobs);
      if (!this.isCurrentReq('resonance', req.seq)) return;

      let flowItems = [];
      let flowMeta = {};
      if (flowRes && flowRes.reuse) {
        flowItems = flowRes.payload.items || [];
        flowMeta = flowRes.payload.meta || {};
      } else if (flowRes && flowRes.success) {
        const d = flowRes.data || {};
        flowItems = Array.isArray(d.items) ? d.items : [];
        flowMeta = {
          kind,
          period: d.period || period,
          period_label: d.period_label || (period === 'month' ? '月' : period === 'week' ? '周' : '日'),
          start_date: d.start_date || null,
          end_date: d.end_date || null,
        };
        this.cache.board.rankByKey[rankKey] = { items: flowItems, meta: flowMeta, ts: Date.now() };
      } else {
        throw new Error((flowRes && flowRes.message) || '板块资金流加载失败');
      }

      let rawSlope = [];
      if (slopeRes && slopeRes.reuse) {
        rawSlope = slopeRes.payload.raw || [];
      } else if (slopeRes && slopeRes.success) {
        rawSlope = Array.isArray(slopeRes.data) ? slopeRes.data : [];
        this.cache.slope.rawByKind[kind] = { raw: rawSlope, ts: Date.now() };
        if (kind === 'industry') this.updateKpiIndustryStrongFromRaw(rawSlope);
      } else {
        throw new Error((slopeRes && slopeRes.message) || '板块斜率加载失败');
      }

      const normSlope = this.normalizeSlopeItems(rawSlope, win);
      const slopeMap = new Map();
      let slopeAsof = '';
      normSlope.forEach((s) => {
        if (!s.board_code) return;
        slopeMap.set(String(s.board_code), s);
        if (s.slope_asof_date && (!slopeAsof || s.slope_asof_date > slopeAsof)) {
          slopeAsof = s.slope_asof_date;
        }
      });

      const flowMap = new Map();
      flowItems.forEach((f) => {
        if (!f || !f.board_code) return;
        if (f.main_net_inflow == null || !Number.isFinite(Number(f.main_net_inflow))) return;
        flowMap.set(String(f.board_code), f);
      });

      const matched = [];
      let missSlope = 0;
      let missFlow = 0;
      flowMap.forEach((f, code) => {
        const s = slopeMap.get(code);
        if (!s) {
          missSlope += 1;
          return;
        }
        const ret = this.slopeWindowReturn(s.sector_slope, s.sector_slope_window || win);
        if (ret == null) {
          missSlope += 1;
          return;
        }
        matched.push({
          board_code: code,
          board_name: String(f.board_name || s.board_name || code),
          board_kind: kind,
          flowYi: this.toYi(f.main_net_inflow) || 0,
          main_net_inflow: Number(f.main_net_inflow),
          windowReturn: ret,
          sector_slope: s.sector_slope,
          slope_r2: s.slope_r2,
          board_env: this.slopeEnvKey(s),
          board_env_label: s.board_env_label || '',
          slope_asof_date: s.slope_asof_date || '',
        });
      });
      slopeMap.forEach((_, code) => {
        if (!flowMap.has(code)) missFlow += 1;
      });

      this._lastResonance = {
        kind,
        period,
        window: win,
        flowMeta,
        slopeAsof,
        matched,
        missSlope,
        missFlow,
      };
      this.markLoaded('board');

      const kindLabel = kind === 'concept' ? '概念' : '行业';
      const flowRange = this.fmtRange(flowMeta.start_date, flowMeta.end_date) || '—';
      const metaText = `${kindLabel} · 资金区间 ${flowRange} · 斜率截至 ${slopeAsof || '—'} · 匹配 ${matched.length} 板（缺斜率 ${missSlope} / 缺资金 ${missFlow}）`;
      if (metaEl) metaEl.textContent = metaText;
      this.setMeta('maBoardFlowMeta', `${kindLabel} · 资金 × ${win}日斜率共振`);
      this.renderResonanceChart();
      this.setStatus(
        statusId,
        matched.length ? '' : '暂无同时具备资金与斜率的匹配板块',
        false
      );
    } catch (e) {
      if (this.isAbortError(e) || !this.isCurrentReq('resonance', req.seq)) return;
      this._lastResonance = null;
      if (this.charts.board) this.charts.board.clear();
      if (metaEl) metaEl.textContent = '';
      this.setStatus(statusId, e.message || '共振加载失败', true);
    }
  },

  renderResonanceChart() {
    const el = document.getElementById('maBoardFlowChart');
    const chart = this.ensureChart('board', el);
    if (!chart) return;
    const data = this._lastResonance;
    if (!data || !data.matched || !data.matched.length) {
      chart.clear();
      return;
    }
    if (el) el.classList.add('ma-chart--clickable');
    const pal = this.getChartPalette();
    const win = data.window;
    const strongDaily = this.slopeStrongThresholdForWindow(win);
    const strongRet = this.slopeWindowReturn(strongDaily, win) || 0;
    const r2Min = this.slopeR2MinForWindow(win);
    const periodLabel = (data.flowMeta && data.flowMeta.period_label) || '周';

    const points = data.matched.map((p) => {
      const r2 = p.slope_r2;
      const hasR2 = r2 != null && Number.isFinite(Number(r2));
      const lowR2 = hasR2 && Number(r2) < r2Min;
      const env = p.board_env;
      const baseColor = this.SLOPE_ENV_COLOR[env] || this.SLOPE_ENV_COLOR.unknown;
      const size = hasR2 ? Math.max(9, Math.min(22, 8 + Number(r2) * 14)) : 10;
      return {
        name: p.board_name,
        value: [p.flowYi, p.windowReturn],
        raw: p,
        lowR2,
        symbolSize: size,
        itemStyle: lowR2
          ? {
              color: pal.dark ? 'rgba(15,23,42,0.4)' : 'rgba(255,255,255,0.65)',
              borderColor: baseColor,
              borderWidth: 2,
              borderType: 'dashed',
            }
          : {
              color: baseColor,
              opacity: p.flowYi > 0 && p.windowReturn >= strongRet ? 0.92 : 0.72,
              borderColor: pal.dark ? 'rgba(255,255,255,0.35)' : 'rgba(15,23,42,0.18)',
              borderWidth: 1,
            },
      };
    });

    const option = {
      backgroundColor: 'transparent',
      title: {
        text: `右上：资金+趋势共振 | 空心虚边：R² < ${r2Min.toFixed(2)}（低拟合脉冲） | 点击散点查看成分股`,
        left: 16,
        top: 2,
        textStyle: { fontSize: 11, fontWeight: 'normal', color: pal.muted },
      },
      tooltip: {
        trigger: 'item',
        backgroundColor: pal.tooltipBg,
        borderColor: pal.tooltipBorder,
        textStyle: { color: pal.ink, fontSize: 12 },
        formatter: (params) => {
          const d = params && params.data && params.data.raw;
          if (!d) return '';
          const r2Txt = d.slope_r2 != null && Number.isFinite(Number(d.slope_r2))
            ? `${Number(d.slope_r2).toFixed(3)}${Number(d.slope_r2) < r2Min ? '（低拟合）' : ''}`
            : '--';
          return [
            `<strong>${this.escapeHtml(d.board_name)}</strong>（${this.escapeHtml(d.board_code)}）`,
            `${periodLabel}主力净流入：${this.fmtYiSigned(d.flowYi)}`,
            `约合${win}日涨跌幅：${this.fmtWindowPct(d.windowReturn)}`,
            `日斜率：${this.fmtSlope(d.sector_slope)}（走强门槛 ${strongDaily}）`,
            `R²：${r2Txt}`,
            `环境：${this.escapeHtml(d.board_env_label || d.board_env || '--')}`,
            `<span style="color:#94a3b8">点击查看成分股，可一键去板块分析</span>`,
          ].join('<br/>');
        },
      },
      grid: { left: 60, right: 28, top: 34, bottom: 44 },
      xAxis: {
        type: 'value',
        name: `${periodLabel}主力净流入(亿)`,
        nameLocation: 'middle',
        nameGap: 26,
        nameTextStyle: { color: pal.muted, fontSize: 11 },
        axisLabel: { fontSize: 11, color: pal.muted },
        axisLine: { lineStyle: { color: pal.split } },
        splitLine: { lineStyle: { type: 'dashed', color: pal.split } },
      },
      yAxis: {
        type: 'value',
        name: `约合${win}日涨跌幅`,
        nameTextStyle: { color: pal.muted, fontSize: 11 },
        axisLabel: {
          fontSize: 11,
          color: pal.muted,
          formatter: (v) => {
            const pct = Number(v) * 100;
            if (!Number.isFinite(pct)) return '';
            return `${pct.toFixed(Math.abs(pct) >= 10 ? 0 : 1)}%`;
          },
        },
        axisLine: { lineStyle: { color: pal.split } },
        splitLine: { lineStyle: { type: 'dashed', color: pal.split } },
      },
      series: [
        {
          type: 'scatter',
          data: points,
          label: {
            show: true,
            position: 'top',
            fontSize: 10,
            color: pal.ink,
            formatter: (p) => {
              const d = p && p.data && p.data.raw;
              if (!d) return '';
              return d.flowYi > 0 && d.windowReturn >= strongRet ? d.board_name : '';
            },
          },
          markLine: {
            silent: true,
            symbol: 'none',
            data: [
              {
                xAxis: 0,
                lineStyle: { color: pal.zeroLine, type: 'solid', width: 1.2 },
                label: { show: false },
              },
              {
                yAxis: strongRet,
                lineStyle: { color: pal.strongLine, type: 'dashed', width: 1.4 },
                label: {
                  formatter: `走强门槛 ${this.fmtWindowPct(strongRet)}`,
                  color: pal.strongLine,
                  fontSize: 10,
                  position: 'insideEndTop',
                },
              },
            ],
          },
        },
      ],
    };
    chart.setOption(option, true);
    chart.resize();
  },

  updateBoardFlowHint(view) {
    const hint = document.getElementById('maBoardFlowHint');
    if (!hint) return;
    if (view === 'trend') {
      hint.textContent =
        '趋势：左轴看 Top5 板块波动，右轴看全板合计（虚线）；图例可开关系列；切回排行后可点击下钻成分股';
    } else if (view === 'structure') {
      hint.textContent = '结构：前5流入与前5流出瀑布拆解；列表行仍可点击查看成分股';
    } else if (view === 'resonance') {
      hint.textContent =
        '共振：独立切换行业/概念、资金周期与斜率窗口；X=主力净流入，Y=约合窗口涨跌幅，虚线=分窗走强门槛；空心虚边表示 R² 低于该窗下限';
    } else {
      hint.textContent =
        '排行/列表：点击图形或行可查看成分股资金流向；列表右侧可直接带板进入「板块分析」';
    }
  },

  renderBoardChart() {
    const el = document.getElementById('maBoardFlowChart');
    const chart = this.ensureChart('board', el);
    if (!chart) return;
    const view = this.normalizeView('board', this.views.board);
    const label = (this.cache.board.meta && this.cache.board.meta.period_label) || '日';

    if (view === 'trend') {
      if (el) el.classList.remove('ma-chart--clickable');
      const trend = this.cache.board.trend || {};
      const dates = trend.dates || [];
      if (!dates.length) {
        chart.clear();
        return;
      }
      const agg = ((trend.aggregate && trend.aggregate.main_net_inflow) || []).map((v) =>
        this.toYi(v)
      );
      const tops = (trend.top_entities || []).map((ent) => ({
        name: String(ent.board_name || ent.board_code || '--'),
        values: (ent.main_net_inflow || []).map((v) => this.toYi(v)),
      }));
      chart.setOption(this.buildTrendOption(dates, agg, tops, '全板合计'), true);
      chart.resize();
      return;
    }

    if (view === 'structure') {
      if (el) el.classList.remove('ma-chart--clickable');
      const steps = this.buildStructureSteps(
        this.cache.board.items || [],
        'main_net_inflow',
        (r) => String(r.board_name || r.board_code || '--')
      );
      if (steps.length <= 1) {
        chart.clear();
        return;
      }
      chart.setOption(this.buildWaterfallOption(steps, label), true);
      chart.resize();
      return;
    }

    if (view === 'resonance') {
      this.renderResonanceChart();
      if (!this._boardClickBound) {
        this._boardClickBound = true;
        chart.on('click', (params) => {
          const curView = this.normalizeView('board', this.views.board);
          if (curView === 'resonance') {
            const raw = params && params.data && params.data.raw;
            if (raw && raw.board_code) {
              this.openBoardConstituents(raw.board_code, raw.board_name || '', raw.board_kind);
            }
            return;
          }
          if (curView !== 'rank') return;
          const idx = Number(params && params.dataIndex);
          const row = Number.isFinite(idx) ? (this.cache.board.items || [])[idx] : null;
          if (row && row.board_code) {
            this.openBoardConstituents(row.board_code, row.board_name || '');
          }
        });
      }
      return;
    }

    const items = this.cache.board.items || [];
    if (!items.length) {
      chart.clear();
      return;
    }
    if (el) el.classList.add('ma-chart--clickable');
    const names = items.map((r) => String(r.board_name || r.board_code || '--'));
    const values = items.map((r) => this.toYi(r.main_net_inflow) || 0);
    const option = this.buildBarOption(names, values, `${label}净流入(亿)`, (params) => {
      const list = Array.isArray(params) ? params : [params];
      const p = list[0] || {};
      const v = Number(p.value);
      const sign = v > 0 ? '+' : '';
      return `${p.name || ''}<br/>${label}净流入：${sign}${v.toFixed(2)} 亿<br/><span style="color:#94a3b8">点击查看成分股资金流向</span>`;
    });
    chart.setOption(option, true);
    chart.resize();
    if (!this._boardClickBound) {
      this._boardClickBound = true;
      chart.on('click', (params) => {
        const curView = this.normalizeView('board', this.views.board);
        if (curView === 'resonance') {
          const raw = params && params.data && params.data.raw;
          if (raw && raw.board_code) {
            this.openBoardConstituents(raw.board_code, raw.board_name || '', raw.board_kind);
          }
          return;
        }
        if (curView !== 'rank') return;
        const idx = Number(params && params.dataIndex);
        const row = Number.isFinite(idx) ? (this.cache.board.items || [])[idx] : null;
        if (row && row.board_code) {
          this.openBoardConstituents(row.board_code, row.board_name || '');
        }
      });
    }
  },

  renderBoardTable() {
    const tbody = document.getElementById('maBoardFlowTbody');
    if (!tbody) return;
    const items = this.cache.board.items || [];
    const kind = (this.cache.board.meta && this.cache.board.meta.kind) || this.radioValue('maBoardKind', 'industry');
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="9" class="ma-empty">暂无数据</td></tr>';
      return;
    }
    const rows = [...items].sort(
      (a, b) => Number(b.main_net_inflow || 0) - Number(a.main_net_inflow || 0)
    );
    tbody.innerHTML = rows
      .map((r, i) => {
        const net = Number(r.main_net_inflow);
        const chg = r.change_percent;
        const baHref = this.boardAnalysisHref(kind, r.board_code || '');
        return `<tr class="ma-row-clickable" data-board-code="${this.escapeHtml(r.board_code || '')}" data-board-name="${this.escapeHtml(r.board_name || '')}" title="点击查看成分股资金流向">
          <td>${i + 1}</td>
          <td>${this.escapeHtml(r.board_code || '--')}</td>
          <td>${this.escapeHtml(r.board_name || '--')}</td>
          <td class="ma-num ${this.colorClass(net)}">${this.fmtYi(r.main_net_inflow)}</td>
          <td class="ma-num">${this.fmtYi(r.inflow_amount)}</td>
          <td class="ma-num">${this.fmtYi(r.outflow_amount)}</td>
          <td class="ma-num ${this.colorClass(chg)}">${chg == null || !Number.isFinite(Number(chg)) ? '--' : this.fmtNum(chg, 2)}</td>
          <td class="ma-num">${r.days_count != null ? r.days_count : '--'}</td>
          <td><a class="ma-board-go-link" href="${this.escapeHtml(baHref)}" title="跳转到板块分析并预选该板块">去板块分析</a></td>
        </tr>`;
      })
      .join('');
  },

  /* ---------- 板块成分股资金流向 ---------- */

  openBoardConstituents(boardCode, boardName, overrideKind) {
    const code = String(boardCode || '').trim();
    if (!code) return;
    const modal = document.getElementById('maBoardConstituentsModal');
    const title = document.getElementById('maBoardConstituentsTitle');
    if (title) {
      title.textContent = `${boardName || code} · 成分股资金流向`;
    }
    if (modal) {
      modal.style.display = 'flex';
      modal.setAttribute('aria-hidden', 'false');
    }
    this.loadBoardConstituents(code, boardName || '', overrideKind);
  },

  closeBoardConstituents() {
    const modal = document.getElementById('maBoardConstituentsModal');
    if (!modal || modal.style.display === 'none') return;
    modal.style.display = 'none';
    modal.setAttribute('aria-hidden', 'true');
  },

  async loadBoardConstituents(boardCode, boardName, overrideKind) {
    const kind = overrideKind === 'concept' || overrideKind === 'industry'
      ? overrideKind
      : this.radioValue('maBoardKind', 'industry');
    const period = overrideKind && this.views.board === 'resonance'
      ? this.resonanceState.period
      : this.radioValue('maBoardPeriod', 'day');
    const statusId = 'maBoardConstituentsStatus';
    const token = ++this._constituentsToken;
    this.boardConstituents = {
      items: [],
      meta: {},
      board: { code: boardCode, name: boardName, kind },
      roleByCode: {},
      limitByCode: {},
    };
    this.setStatus(statusId, '加载中…', false);
    this.setMeta('maBoardConstituentsMeta', '');
    const tbody = document.getElementById('maBoardConstituentsTbody');
    if (tbody) tbody.innerHTML = '<tr><td colspan="9" class="ma-empty">加载中…</td></tr>';
    this.loadBoardConstituentMarks(boardCode, boardName, kind, token);
    try {
      const q = new URLSearchParams({
        board_kind: kind,
        board_code: boardCode,
        period,
        board_code_source: this.BOARD_CODE_SOURCE,
      });
      const body = await this.fetchJson(
        `${this.API_BASE_URL}/api/board_fund_flow/constituents?${q.toString()}`
      );
      if (!body.success) throw new Error(body.message || '加载失败');
      const data = body.data || {};
      const items = Array.isArray(data.items) ? data.items : [];
      items.sort((a, b) => {
        const av = a.net_amount == null ? Number.POSITIVE_INFINITY : Number(a.net_amount);
        const bv = b.net_amount == null ? Number.POSITIVE_INFINITY : Number(b.net_amount);
        return av - bv;
      });
      const displayName = data.board_name || boardName || boardCode;
      this.boardConstituents = {
        items,
        meta: {
          period: data.period || period,
          period_label: data.period_label || '日',
          start_date: data.start_date || null,
          end_date: data.end_date || null,
          member_count: data.member_count,
          message: data.message || null,
        },
        board: {
          code: data.board_code || boardCode,
          name: displayName,
          kind,
        },
        roleByCode: (this.boardConstituents && this.boardConstituents.roleByCode) || {},
        limitByCode: (this.boardConstituents && this.boardConstituents.limitByCode) || {},
      };
      if (token !== this._constituentsToken) return;
      const title = document.getElementById('maBoardConstituentsTitle');
      if (title) title.textContent = `${displayName} · 成分股资金流向`;
      const kindLabel = kind === 'concept' ? '概念' : '行业';
      const range = this.fmtRange(data.start_date, data.end_date);
      const withFlow = items.filter((x) => x.net_amount != null).length;
      const parts = [
        kindLabel,
        `${data.period_label || '日'}净流入`,
        range || null,
        data.member_count != null ? `成分 ${data.member_count} 只` : null,
        withFlow ? `有资金流 ${withFlow} 只` : null,
        '同花顺',
      ].filter(Boolean);
      this.setMeta('maBoardConstituentsMeta', parts.join(' · '));
      this.renderBoardConstituentsTable();
      this.renderBoardConstituentsChart();
      const emptyMsg =
        data.message ||
        (items.length ? '' : '暂无成分股资金流（请先同步成分股并日采同花顺资金流向）');
      this.setStatus(statusId, emptyMsg, false);
    } catch (e) {
      if (token !== this._constituentsToken) return;
      this.boardConstituents = {
        items: [],
        meta: {},
        board: { code: boardCode, name: boardName, kind },
        roleByCode: (this.boardConstituents && this.boardConstituents.roleByCode) || {},
        limitByCode: (this.boardConstituents && this.boardConstituents.limitByCode) || {},
      };
      this.renderBoardConstituentsTable();
      if (this.charts.boardConstituents) this.charts.boardConstituents.clear();
      this.setStatus(statusId, e.message || '加载失败', true);
    }
  },

  renderBoardConstituentsChart() {
    const el = document.getElementById('maBoardConstituentsChart');
    const chart = this.ensureChart('boardConstituents', el);
    if (!chart) return;
    const items = (this.boardConstituents.items || []).filter((r) => r.net_amount != null);
    const label = this.boardConstituents.meta.period_label || '日';
    if (!items.length) {
      chart.clear();
      return;
    }
    const names = items.map((r) => String(r.name || r.code || '--'));
    const values = items.map((r) => this.toYi(r.net_amount) || 0);
    const meta = items.map((r) => ({
      code: r.code,
      inflow: r.inflow_amount,
      outflow: r.outflow_amount,
      days: r.days_count,
    }));
    const option = this.buildBarOption(names, values, `${label}净流入(亿)`, (params) => {
      const list = Array.isArray(params) ? params : [params];
      const p = list[0] || {};
      const idx = Number(p.dataIndex);
      const m = Number.isFinite(idx) ? meta[idx] : undefined;
      const v = Number(p.value);
      const sign = v > 0 ? '+' : '';
      return [
        `${p.name || ''}${m?.code ? `（${m.code}）` : ''}`,
        `${label}净流入：${sign}${v.toFixed(2)} 亿`,
        `流入：${this.fmtYi(m?.inflow)} 亿`,
        `流出：${this.fmtYi(m?.outflow)} 亿`,
        m?.days != null ? `覆盖交易日：${m.days}` : '',
      ]
        .filter(Boolean)
        .join('<br/>');
    });
    chart.setOption(option, true);
    chart.resize();
  },

  normStockCode(code) {
    const s = String(code || '').trim();
    if (/^\d+$/.test(s) && s.length < 6) return s.padStart(6, '0');
    return s;
  },

  async loadBoardConstituentMarks(boardCode, boardName, kind, token) {
    const prefix = kind === 'concept' ? 'concept_board' : 'industry_board';
    const baseQ = new URLSearchParams({
      board_code_source: this.BOARD_CODE_SOURCE || 'tonghuashun',
    });
    const name = String(boardName || '').trim();
    if (name) baseQ.set('board_name', name);
    const encoded = encodeURIComponent(boardCode);
    const rolesUrl = `${this.API_BASE_URL}/api/market/${prefix}/${encoded}/roles?${baseQ.toString()}`;
    const luQ = new URLSearchParams(baseQ);
    luQ.set('days', '60');
    luQ.set('wave_start_mode', 'board_start');
    const luUrl = `${this.API_BASE_URL}/api/market/${prefix}/${encoded}/limit_up_stocks?${luQ.toString()}`;
    const [rolesBody, luBody] = await Promise.all([
      this.fetchJson(rolesUrl).catch(() => null),
      this.fetchJson(luUrl).catch(() => null),
    ]);
    if (token !== this._constituentsToken) return;
    const roleByCode = {};
    const roles = (rolesBody && rolesBody.data) || {};
    (roles.leaders || []).forEach((s) => {
      const c = this.normStockCode(s.code || s.stock_code);
      if (c) roleByCode[c] = 'leader';
    });
    (roles.mids || []).forEach((s) => {
      const c = this.normStockCode(s.code || s.stock_code);
      if (c && !roleByCode[c]) roleByCode[c] = 'mid';
    });
    const limitByCode = {};
    const stocks = ((luBody && luBody.data && luBody.data.stocks) || []);
    stocks.forEach((s) => {
      const c = this.normStockCode(s.code);
      const n = Number(s.limit_up_count);
      if (!c || !Number.isFinite(n) || n <= 0) return;
      limitByCode[c] = {
        count: n,
        consecutive: Number(s.max_consecutive) || 0,
      };
    });
    if (!this.boardConstituents) this.boardConstituents = { items: [], meta: {}, board: null };
    this.boardConstituents.roleByCode = roleByCode;
    this.boardConstituents.limitByCode = limitByCode;
    if ((this.boardConstituents.items || []).length) {
      this.renderBoardConstituentsTable();
    }
  },

  constituentCodeMarks(code) {
    const key = this.normStockCode(code);
    const role = (this.boardConstituents.roleByCode || {})[key];
    const lu = (this.boardConstituents.limitByCode || {})[key];
    const bits = [];
    if (role === 'leader') {
      bits.push('<span class="ba-role-pill ba-role-pill--leader ba-role-pill--sm" title="板块龙头">龙头</span>');
    } else if (role === 'mid') {
      bits.push('<span class="ba-role-pill ba-role-pill--mid ba-role-pill--sm" title="板块中军">中军</span>');
    }
    if (lu && lu.count > 0) {
      const consec = lu.consecutive > 1 ? `，最高连板 ${lu.consecutive}` : '';
      bits.push(
        `<span class="ma-limit-badge" title="本轮起涨后涨停 ${lu.count} 次${consec}">${lu.count}板</span>`
      );
    }
    return bits.join('');
  },
  stockAnalysisHref(code, name) {
    const c = String(code || '').trim();
    if (!c) return '';
    if (window.StockTradeLink && typeof StockTradeLink.buildHref === 'function') {
      return StockTradeLink.buildHref(c, name, { tab: 'analysis' });
    }
    const q = new URLSearchParams({ code: c, tab: 'analysis' });
    const n = String(name || '').trim();
    if (n) q.set('name', n);
    return `stock.html?${q.toString()}`;
  },

  setConstituentsChecked(checked) {
    const tbody = document.getElementById('maBoardConstituentsTbody');
    if (tbody) {
      tbody.querySelectorAll('.ma-constituent-cb').forEach((el) => {
        el.checked = !!checked;
      });
    }
    this.syncConstituentsHeaderCheckbox();
  },

  syncConstituentsHeaderCheckbox() {
    const headerCb = document.getElementById('maConstituentsSelectAllCb');
    const tbody = document.getElementById('maBoardConstituentsTbody');
    if (!headerCb || !tbody) return;
    const boxes = tbody.querySelectorAll('.ma-constituent-cb');
    if (!boxes.length) {
      headerCb.checked = false;
      headerCb.indeterminate = false;
      return;
    }
    let n = 0;
    boxes.forEach((el) => {
      if (el.checked) n += 1;
    });
    headerCb.checked = n === boxes.length;
    headerCb.indeterminate = n > 0 && n < boxes.length;
  },

  collectCheckedConstituents() {
    const tbody = document.getElementById('maBoardConstituentsTbody');
    if (!tbody) return [];
    const stocks = [];
    const seen = new Set();
    tbody.querySelectorAll('.ma-constituent-cb:checked').forEach((el) => {
      const code = String(el.getAttribute('data-code') || el.value || '').trim();
      if (!code || seen.has(code)) return;
      seen.add(code);
      stocks.push({
        code,
        name: String(el.getAttribute('data-name') || '').trim(),
      });
    });
    return stocks;
  },

  openConstituentsBatchTrade() {
    const stocks = this.collectCheckedConstituents();
    if (!stocks.length) {
      if (window.CommonUtils && CommonUtils.showToast) {
        CommonUtils.showToast('请先勾选至少一只股票', 'warning');
      } else {
        window.alert('请先勾选至少一只股票');
      }
      return;
    }
    if (window.StockTradeLink && typeof StockTradeLink.openBatchAnalysis === 'function') {
      StockTradeLink.openBatchAnalysis(stocks, { toastPrefix: '已打开交易分析' });
      return;
    }
    if (window.CommonUtils && CommonUtils.showToast) {
      CommonUtils.showToast('交易分析组件未加载，请刷新页面后重试', 'error');
    }
  },

  goToBoardAnalysisFromConstituents() {
    const board = (this.boardConstituents && this.boardConstituents.board) || {};
    const kind = board.kind === 'concept' ? 'concept' : 'industry';
    const code = String(board.code || '').trim();
    if (!code) {
      if (window.CommonUtils && CommonUtils.showToast) {
        CommonUtils.showToast('缺少板块代码，无法跳转板块分析', 'warning');
      }
      return;
    }
    window.location.href = this.boardAnalysisHref(kind, code);
  },

  goToRpeFromConstituents() {
    const board = (this.boardConstituents && this.boardConstituents.board) || {};
    const kind = board.kind === 'concept' ? 'concept' : 'industry';
    const code = String(board.code || '').trim();
    if (!code) {
      if (window.CommonUtils && CommonUtils.showToast) {
        CommonUtils.showToast('缺少板块代码，无法进入比价选股', 'warning');
      }
      return;
    }
    const params = new URLSearchParams({
      board_kind: kind,
      board_code: code,
      board_code_source: this.BOARD_CODE_SOURCE || 'tonghuashun',
    });
    const name = String(board.name || '').trim();
    if (name) params.set('board_name', name);
    const url = `screening.html?${params.toString()}#rpe`;
    const win = window.open(url, '_blank');
    if (win) {
      try { win.opener = null; } catch (_) { /* ignore */ }
    } else if (window.CommonUtils && CommonUtils.showToast) {
      CommonUtils.showToast('无法打开新标签页，请检查浏览器弹窗拦截', 'warning');
    }
  },

  renderBoardConstituentsTable() {
    const tbody = document.getElementById('maBoardConstituentsTbody');
    if (!tbody) return;
    const items = this.boardConstituents.items || [];
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="9" class="ma-empty">暂无数据</td></tr>';
      this.syncConstituentsHeaderCheckbox();
      return;
    }
    const rows = [...items].sort((a, b) => {
      const av = a.net_amount == null ? Number.NEGATIVE_INFINITY : Number(a.net_amount);
      const bv = b.net_amount == null ? Number.NEGATIVE_INFINITY : Number(b.net_amount);
      return bv - av;
    });
    const checked = new Set(
      this.collectCheckedConstituents().map((s) => this.normStockCode(s.code))
    );
    tbody.innerHTML = rows
      .map((r, i) => {
        const net = r.net_amount == null ? null : Number(r.net_amount);
        const chg = r.change_percent;
        const code = String(r.code || '').trim();
        const name = String(r.name || '').trim();
        const href = this.stockAnalysisHref(code, name);
        const codeText = this.escapeHtml(code || '--');
        const marks = this.constituentCodeMarks(code);
        const codeCell = href
          ? `<a class="ma-code-link" href="${this.escapeHtml(href)}" target="_blank" rel="noopener" title="打开交易分析">${codeText}</a>`
          : codeText;
        const checkedAttr = checked.has(this.normStockCode(code)) ? ' checked' : '';
        return `<tr>
          <td class="ma-constituents-check">
            <input type="checkbox" class="ma-constituent-cb" data-code="${this.escapeHtml(code)}" data-name="${this.escapeHtml(name)}" value="${this.escapeHtml(code)}" title="勾选后可批量交易分析" aria-label="选择 ${this.escapeHtml(code)}"${checkedAttr}>
          </td>
          <td>${i + 1}</td>
          <td><span class="ma-code-marks">${codeCell}${marks}</span></td>
          <td>${this.escapeHtml(name || '--')}</td>
          <td class="ma-num ${this.colorClass(net)}">${this.fmtYi(r.net_amount)}</td>
          <td class="ma-num">${this.fmtYi(r.inflow_amount)}</td>
          <td class="ma-num">${this.fmtYi(r.outflow_amount)}</td>
          <td class="ma-num ${this.colorClass(chg)}">${chg == null || !Number.isFinite(Number(chg)) ? '--' : this.fmtNum(chg, 2)}</td>
          <td class="ma-num">${r.days_count != null ? r.days_count : '--'}</td>
        </tr>`;
      })
      .join('');
    this.syncConstituentsHeaderCheckbox();
  },

  /* ---------- 板块斜率 ---------- */

  slopeFieldForWindow(window) {
    const w = Number(window) || 60;
    if (w === 60) {
      return {
        slope: 'sector_slope',
        win: 'sector_slope_window',
        asof: 'slope_asof_date',
        source: 'slope_source',
        r2: 'slope_r2',
        env: 'board_env',
        envLabel: 'board_env_label',
        defaultWin: 60,
      };
    }
    if (w === 10) {
      return {
        slope: 'sector_slope_short',
        win: 'sector_slope_short_window',
        asof: 'slope_short_asof_date',
        source: 'slope_short_source',
        r2: 'slope_short_r2',
        env: 'board_env_short',
        envLabel: 'board_env_short_label',
        defaultWin: 10,
      };
    }
    const s = String(w);
    return {
      slope: `sector_slope_${s}`,
      win: `sector_slope_${s}_window`,
      asof: `slope_${s}_asof_date`,
      source: `slope_${s}_source`,
      r2: `slope_${s}_r2`,
      env: `board_env_${s}`,
      envLabel: `board_env_${s}_label`,
      defaultWin: w,
    };
  },

  normalizeSlopeItems(rawItems, window) {
    const f = this.slopeFieldForWindow(window);
    return (rawItems || [])
      .map((item) => {
        const slope = item[f.slope];
        const n = slope == null || slope === '' ? null : Number(slope);
        return {
          board_code: String(item.board_code || ''),
          board_name: String(item.board_name || item.board_code || '--'),
          sector_slope: Number.isFinite(n) ? n : null,
          sector_slope_window: Number(item[f.win]) || f.defaultWin,
          slope_asof_date: item[f.asof] != null ? String(item[f.asof]) : null,
          slope_source: item[f.source] != null ? String(item[f.source]) : null,
          slope_r2:
            item[f.r2] != null && Number.isFinite(Number(item[f.r2]))
              ? Number(item[f.r2])
              : null,
          board_env: item[f.env] != null ? String(item[f.env]) : null,
          board_env_label: item[f.envLabel] != null ? String(item[f.envLabel]) : null,
        };
      })
      .filter((x) => x.sector_slope != null)
      .sort((a, b) => Number(a.sector_slope) - Number(b.sector_slope));
  },

  currentSlopeWindow() {
    const sel = document.getElementById('maSlopeWindow');
    return sel ? Number(sel.value) || 60 : 60;
  },

  applySlopeWindowAndRender() {
    const window = this.currentSlopeWindow();
    const raw = this.cache.slope.raw || [];
    const items = this.normalizeSlopeItems(raw, window);
    const kind = this.cache.slope.meta.kind || this.radioValue('maSlopeKind', 'industry');
    let asof = '';
    for (let i = items.length - 1; i >= 0; i -= 1) {
      if (items[i].slope_asof_date) {
        asof = items[i].slope_asof_date;
        break;
      }
    }
    this.cache.slope.items = items;
    this.cache.slope.meta = {
      ...this.cache.slope.meta,
      kind,
      window,
      asof,
    };
    const kindLabel = kind === 'concept' ? '概念' : '行业';
    const parts = [
      kindLabel,
      `${window} 日斜率`,
      asof || null,
      items.length ? `${items.length} 个` : null,
    ].filter(Boolean);
    this.setMeta('maSlopeMeta', parts.join(' · '));
    this.renderSlopeTable();
    this.renderChart('slope');
    this.setStatus(
      'maSlopeStatus',
      items.length ? '' : '暂无板块斜率（请先在行情页刷新斜率入库）',
      false
    );
  },

  async loadSlope() {
    const kind = this.radioValue('maSlopeKind', 'industry');
    const statusId = 'maSlopeStatus';
    const req = this.nextRequest('slope');
    this.setStatus(statusId, '加载中…', false);
    try {
      const path =
        kind === 'concept'
          ? '/api/market/concept_board/list'
          : '/api/market/industry_board/list';
      const q = new URLSearchParams({ board_code_source: this.BOARD_CODE_SOURCE });
      const body = await this.fetchJson(`${this.API_BASE_URL}${path}?${q.toString()}`, {
        signal: req.signal,
      });
      if (!this.isCurrentReq('slope', req.seq)) return;
      if (!body.success) throw new Error(body.message || '加载失败');
      const raw = Array.isArray(body.data) ? body.data : [];
      this.cache.slope.raw = raw;
      this.cache.slope.rawByKind[kind] = { raw, ts: Date.now() };
      this.cache.slope.meta = { kind };
      this.markLoaded('slope');
      if (kind === 'industry') {
        this.updateKpiIndustryStrongFromRaw(raw);
      } else if (!this.cache.slope.rawByKind.industry) {
        this.loadKpiIndustryStrongFallback();
      }
      this.applySlopeWindowAndRender();
    } catch (e) {
      if (this.isAbortError(e) || !this.isCurrentReq('slope', req.seq)) return;
      this.cache.slope = { ...this.cache.slope, items: [], meta: {}, raw: [] };
      this.renderSlopeTable();
      this.setStatus(statusId, e.message || '加载失败', true);
      if (window.CommonUtils) CommonUtils.showToast(e.message || '板块斜率加载失败', 'error');
    }
  },

  async loadKpiIndustryStrongFallback() {
    try {
      const q = new URLSearchParams({ board_code_source: this.BOARD_CODE_SOURCE });
      const body = await this.fetchJson(
        `${this.API_BASE_URL}/api/market/industry_board/list?${q.toString()}`
      );
      if (!body.success) return;
      const raw = Array.isArray(body.data) ? body.data : [];
      this.cache.slope.rawByKind.industry = { raw, ts: Date.now() };
      this.updateKpiIndustryStrongFromRaw(raw);
    } catch (_) { /* ignore */ }
  },

  renderSlopeChart() {
    const el = document.getElementById('maSlopeChart');
    const chart = this.ensureChart('slope', el);
    if (!chart) return;
    const rawItems = this.cache.slope.items || [];
    const windowDays = this.cache.slope.meta.window || this.currentSlopeWindow();
    if (!rawItems.length) {
      chart.clear();
      return;
    }
    const pal = this.getChartPalette();
    const items = [...rawItems].sort(
      (a, b) => Number(b.sector_slope || 0) - Number(a.sector_slope || 0)
    );
    const names = items.map((r) => String(r.board_name || r.board_code || '--'));
    const returns = items.map((r) => this.slopeWindowReturn(r.sector_slope, r.sector_slope_window || windowDays));
    const strongDaily = this.slopeStrongThresholdForWindow(windowDays);
    const r2Min = this.slopeR2MinForWindow(windowDays);
    const strongRet = this.slopeWindowReturn(strongDaily, windowDays);
    const envKeys = items.map((r) => this.slopeEnvKey(r));
    let minV = 0;
    let maxV = strongRet != null ? strongRet : 0;
    returns.forEach((v) => {
      if (v == null) return;
      if (v < minV) minV = v;
      if (v > maxV) maxV = v;
    });
    const span = Math.max(maxV - minV, 0.02);
    const pad = span * 0.08;
    minV -= pad;
    maxV += pad;

    const visible = this.SLOPE_CHART_VISIBLE;
    const useZoom = names.length > visible;
    const endPct = useZoom ? (visible / names.length) * 100 : 100;
    const strongLabel = strongRet != null ? `走强 ${this.fmtWindowPct(strongRet)}` : '走强';

    const option = {
      backgroundColor: 'transparent',
      title: {
        text: `红走强 · 灰正常 · 绿走弱    虚线 = ${windowDays}日走强门槛（R² 下限 ${r2Min.toFixed(2)}）`,
        left: 108,
        top: 0,
        textStyle: { fontSize: 12, fontWeight: 'normal', color: pal.muted },
      },
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        backgroundColor: pal.tooltipBg,
        borderColor: pal.tooltipBorder,
        textStyle: { color: pal.ink, fontSize: 12 },
        formatter: (params) => {
          const list = Array.isArray(params) ? params : [params];
          const p = list[0] || {};
          const idx = Number(p.dataIndex);
          const row = Number.isFinite(idx) ? items[idx] : null;
          const win = row && row.sector_slope_window ? row.sector_slope_window : windowDays;
          const r2Num = row && row.slope_r2 != null && Number.isFinite(Number(row.slope_r2))
            ? Number(row.slope_r2)
            : null;
          const r2 = r2Num != null
            ? `${r2Num.toFixed(3)}${r2Num < r2Min ? '（低于下限）' : '（达标）'}`
            : '--';
          const env = (row && (row.board_env_label || row.board_env)) || '--';
          return [
            `${p.name || ''}`,
            `约合${win}日涨跌幅：${this.fmtWindowPct(p.value)}`,
            `斜率：${row ? this.fmtSlope(row.sector_slope) : '--'}`,
            `R²：${r2}`,
            `环境：${env}`,
            `走强门槛：${this.fmtWindowPct(strongRet)}（日斜率 ${strongDaily}）`,
          ].join('<br/>');
        },
      },
      grid: {
        left: 108,
        right: useZoom ? 48 : 28,
        top: 28,
        bottom: 36,
      },
      dataZoom: useZoom
        ? [
            {
              type: 'slider',
              yAxisIndex: 0,
              width: 14,
              right: 4,
              start: 0,
              end: endPct,
              brushSelect: false,
              backgroundColor: pal.zoomTrack,
              fillerColor: pal.zoomFiller,
              borderColor: pal.split,
              textStyle: { color: pal.muted },
            },
            { type: 'inside', yAxisIndex: 0, start: 0, end: endPct },
          ]
        : [],
      xAxis: {
        type: 'value',
        min: minV,
        max: maxV,
        name: `约合${windowDays}日涨跌幅`,
        nameLocation: 'middle',
        nameGap: 24,
        nameTextStyle: { color: pal.muted, fontSize: 11 },
        axisLabel: {
          fontSize: 11,
          color: pal.muted,
          formatter: (v) => {
            const pct = Number(v) * 100;
            if (!Number.isFinite(pct)) return '';
            const digits = Math.abs(pct) >= 10 ? 0 : 1;
            return `${pct.toFixed(digits)}%`;
          },
        },
        axisLine: { lineStyle: { color: pal.split } },
        splitLine: { lineStyle: { type: 'dashed', color: pal.split } },
      },
      yAxis: {
        type: 'category',
        inverse: true,
        data: names,
        axisLine: { lineStyle: { color: pal.split } },
        axisTick: { show: false },
        axisLabel: { fontSize: 11, width: 96, overflow: 'truncate', color: pal.ink },
      },
      series: [
        {
          type: 'bar',
          data: returns.map((v, i) => ({
            value: v,
            itemStyle: {
              color: this.SLOPE_ENV_COLOR[envKeys[i]] || this.SLOPE_ENV_COLOR.unknown,
              borderRadius: v != null && v < 0 ? [3, 0, 0, 3] : [0, 3, 3, 0],
            },
          })),
          barMaxWidth: 14,
          markLine: strongRet == null
            ? undefined
            : {
                symbol: 'none',
                silent: true,
                data: [
                  {
                    xAxis: strongRet,
                    label: {
                      formatter: strongLabel,
                      color: pal.strongLine,
                      fontSize: 11,
                      position: 'insideEndTop',
                    },
                    lineStyle: { color: pal.strongLine, type: 'dashed', width: 1.5 },
                  },
                ],
              },
        },
      ],
    };
    chart.setOption(option, true);
    chart.resize();
  },

  renderSlopeTable() {
    const tbody = document.getElementById('maSlopeTbody');
    if (!tbody) return;
    const items = this.cache.slope.items || [];
    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="9" class="ma-empty">暂无数据</td></tr>';
      return;
    }
    const rows = [...items].sort(
      (a, b) => Number(b.sector_slope || 0) - Number(a.sector_slope || 0)
    );
    tbody.innerHTML = rows
      .map((r, i) => {
        const slope = Number(r.sector_slope);
        return `<tr>
          <td>${i + 1}</td>
          <td>${this.escapeHtml(r.board_code || '--')}</td>
          <td>${this.escapeHtml(r.board_name || '--')}</td>
          <td class="ma-num ${this.colorClass(slope)}">${this.fmtSlope(slope)}</td>
          <td class="ma-num">${r.slope_r2 != null && Number.isFinite(Number(r.slope_r2)) ? Number(r.slope_r2).toFixed(3) : '--'}</td>
          <td>${this.escapeHtml(r.board_env_label || r.board_env || '--')}</td>
          <td class="ma-num">${r.sector_slope_window != null ? r.sector_slope_window : '--'}</td>
          <td>${this.escapeHtml(r.slope_asof_date || '--')}</td>
          <td>${this.escapeHtml(r.slope_source || '--')}</td>
        </tr>`;
      })
      .join('');
  },

  resizeCharts() {
    Object.values(this.charts).forEach((c) => {
      try {
        if (c) c.resize();
      } catch (_) {
        /* ignore */
      }
    });
  },

  /* ---------- 导出 ---------- */

  stamp() {
    const d = new Date();
    const p = (n) => String(n).padStart(2, '0');
    return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}_${p(d.getHours())}${p(d.getMinutes())}`;
  },

  async exportBlock(block) {
    const btnId =
      block === 'stock'
        ? 'maStockExportBtn'
        : block === 'board'
          ? 'maBoardExportBtn'
          : block === 'margin'
            ? 'maMarginExportBtn'
            : 'maSlopeExportBtn';
    const btn = document.getElementById(btnId);
    const prev = btn ? btn.textContent : '';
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
      let aoa;
      let sheetName;
      let filename;
      const stamp = this.stamp();
      if (block === 'margin') {
        const metric = (this.cache.margin.meta && this.cache.margin.meta.metric) || 'rz_net';
        const items = this.sortMarginItemsForTable(this.cache.margin.items || []);
        if (!items.length) throw new Error('暂无两融排行数据可导出');
        const m = this.cache.margin.meta || {};
        aoa = [
          ['两融排行'],
          ['指标', m.metric_label || metric, '披露日', m.trade_date || '', '宇宙', m.universe === 'all' ? '全市场' : 'A股'],
          [],
          ['排名', '代码', '名称', '指标值', '融资余额(亿)', '融资净买入(亿)'],
          ...items.map((r, i) => [
            i + 1,
            r.code || '',
            r.name || '',
            metric === 'rzye_drop_5d' || metric === 'crowding'
              ? r.value != null
                ? Number(r.value) * 100
                : ''
              : this.toYi(r.value),
            this.toYi(r.rzye),
            this.toYi(r.rz_net),
          ]),
        ];
        sheetName = '两融排行';
        filename = `两融排行_${m.metric_label || metric}_${stamp}.xlsx`;
      } else if (block === 'stock') {
        const items = [...(this.cache.stock.items || [])].sort(
          (a, b) => Number(b.net_amount || 0) - Number(a.net_amount || 0)
        );
        if (!items.length) throw new Error('暂无个股资金流向数据可导出');
        const m = this.cache.stock.meta || {};
        aoa = [
          ['个股资金流向'],
          [
            '周期',
            m.period_label || m.period || '',
            '区间',
            this.fmtRange(m.start_date, m.end_date),
          ],
          [],
          ['排名', '代码', '名称', '净流入(亿)', '流入(亿)', '流出(亿)', '覆盖交易日'],
          ...items.map((r, i) => [
            i + 1,
            r.code || '',
            r.name || '',
            this.toYi(r.net_amount),
            this.toYi(r.inflow_amount),
            this.toYi(r.outflow_amount),
            r.days_count != null ? r.days_count : '',
          ]),
        ];
        sheetName = '个股资金流向';
        filename = `个股资金流向_${m.period_label || m.period || '日'}_${stamp}.xlsx`;
      } else if (block === 'board') {
        const items = [...(this.cache.board.items || [])].sort(
          (a, b) => Number(b.main_net_inflow || 0) - Number(a.main_net_inflow || 0)
        );
        if (!items.length) throw new Error('暂无板块资金流向数据可导出');
        const m = this.cache.board.meta || {};
        const kindLabel = m.kind === 'concept' ? '概念' : '行业';
        aoa = [
          ['板块资金流向'],
          [
            '类型',
            kindLabel,
            '周期',
            m.period_label || m.period || '',
            '区间',
            this.fmtRange(m.start_date, m.end_date),
          ],
          [],
          [
            '排名',
            '代码',
            '名称',
            '主力净流入(亿)',
            '流入(亿)',
            '流出(亿)',
            '涨跌幅%',
            '覆盖交易日',
          ],
          ...items.map((r, i) => [
            i + 1,
            r.board_code || '',
            r.board_name || '',
            this.toYi(r.main_net_inflow),
            this.toYi(r.inflow_amount),
            this.toYi(r.outflow_amount),
            r.change_percent != null && Number.isFinite(Number(r.change_percent))
              ? Number(r.change_percent)
              : '',
            r.days_count != null ? r.days_count : '',
          ]),
        ];
        sheetName = '板块资金流向';
        filename = `板块资金流向_${kindLabel}_${m.period_label || m.period || '日'}_${stamp}.xlsx`;
      } else {
        const items = [...(this.cache.slope.items || [])].sort(
          (a, b) => Number(b.sector_slope || 0) - Number(a.sector_slope || 0)
        );
        if (!items.length) throw new Error('暂无板块斜率数据可导出');
        const m = this.cache.slope.meta || {};
        const win = m.window || 60;
        const kindLabel = m.kind === 'concept' ? '概念' : '行业';
        aoa = [
          ['板块斜率趋势'],
          ['类型', kindLabel, '窗口(日)', win, '截至', m.asof || '', '来源', this.BOARD_CODE_SOURCE],
          [],
          ['排名', '代码', '名称', '斜率', `约合${win}日涨跌幅(%)`, 'R²', '环境', '窗口', '截至日', '来源'],
          ...items.map((r, i) => {
            const ret = this.slopeWindowReturn(r.sector_slope, r.sector_slope_window || win);
            return [
              i + 1,
              r.board_code || '',
              r.board_name || '',
              r.sector_slope,
              ret != null ? Math.round(ret * 10000) / 100 : '',
              r.slope_r2,
              r.board_env_label || r.board_env || '',
              r.sector_slope_window,
              r.slope_asof_date || '',
              r.slope_source || '',
            ];
          }),
        ];
        sheetName = '板块斜率';
        filename = `板块斜率_${kindLabel}_${win}日_${stamp}.xlsx`;
      }

      const ws = XLSX.utils.aoa_to_sheet(aoa);
      const wb = XLSX.utils.book_new();
      XLSX.utils.book_append_sheet(wb, ws, sheetName);
      XLSX.writeFile(wb, filename);
      if (window.CommonUtils) CommonUtils.showToast('导出成功', 'success');
    } catch (e) {
      if (window.CommonUtils) CommonUtils.showToast(e.message || '导出失败', 'error');
      else console.error(e);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = prev || '导出 Excel';
      }
    }
  },

  async loadBoardGates() {
    const tbody = document.getElementById('maGateTbody');
    const meta = document.getElementById('maGateMeta');
    const status = document.getElementById('maGateStatus');
    const req = this.nextRequest('gate');
    if (tbody) tbody.innerHTML = '<tr><td colspan="8" class="ma-empty">加载中…</td></tr>';
    if (status) {
      status.className = 'ma-status';
      status.textContent = '';
    }
    try {
      if (!window.BoardGateUI) throw new Error('BoardGateUI 未加载');
      const kind = this.radioValue('maGateKind', 'industry');
      const shortState = (document.getElementById('maGateShortState') || {}).value || '';
      const midState = (document.getElementById('maGateMidlongState') || {}).value || '';
      const observeOnly = !!(document.getElementById('maGateObserveOnly') || {}).checked;
      const json = await BoardGateUI.fetchGateList(
        {
          board_kind: kind || undefined,
          board_code_source: this.BOARD_CODE_SOURCE || 'tonghuashun',
          short_state: shortState || undefined,
          midlong_state: midState || undefined,
          observe_only: observeOnly,
          limit: 200,
        },
        { signal: req.signal }
      );
      if (!this.isCurrentReq('gate', req.seq)) return;
      const items = json.data || [];
      this.cache.gate = { items, meta: { trade_date: json.trade_date, count: json.count } };
      this.markLoaded('gate');
      const shortAlloc = items.filter((r) => r.short_state === '可配').length;
      const midAlloc = items.filter((r) => r.midlong_state === '可配').length;
      if (meta) {
        meta.textContent = `截至 ${json.trade_date || '—'} · ${items.length} 条 · 短线可配 ${shortAlloc} · 中长线可配 ${midAlloc}`;
      }
      this.renderBoardGates(items);
    } catch (e) {
      if (this.isAbortError(e) || !this.isCurrentReq('gate', req.seq)) return;
      console.error(e);
      if (tbody) {
        tbody.innerHTML = `<tr><td colspan="8" class="ma-empty">${this.escapeHtml(e.message || '加载失败')}</td></tr>`;
      }
      if (status) {
        status.className = 'ma-status ma-status--error';
        status.textContent = e.message || '加载失败';
      }
    }
  },

  renderBoardGates(items) {
    const tbody = document.getElementById('maGateTbody');
    if (!tbody) return;
    const ui = window.BoardGateUI;
    if (!ui) return;
    if (!items || !items.length) {
      tbody.innerHTML =
        '<tr><td colspan="8" class="ma-empty">暂无闸门数据。请先跑日终「板块入场闸门」，或点上方「重算」。</td></tr>';
      return;
    }
    // 可配优先，便于扫读介入标的
    const rank = { 可配: 0, 观望: 1, 回避: 2 };
    const sorted = items.slice().sort((a, b) => {
      const sa = rank[a.short_state] != null ? rank[a.short_state] : 3;
      const sb = rank[b.short_state] != null ? rank[b.short_state] : 3;
      if (sa !== sb) return sa - sb;
      const ma = rank[a.midlong_state] != null ? rank[a.midlong_state] : 3;
      const mb = rank[b.midlong_state] != null ? rank[b.midlong_state] : 3;
      if (ma !== mb) return ma - mb;
      return String(a.board_code || '').localeCompare(String(b.board_code || ''));
    });

    tbody.innerHTML = sorted
      .map((r) => {
        const ev = ui.evidenceObj(r);
        const kind = r.board_kind === 'concept' ? '概念' : '行业';
        const code = this.escapeHtml(r.board_code || '');
        const name = this.escapeHtml(r.board_name || '');
        const rs = ev.board_rs != null ? ev.board_rs : '—';
        const trend = ev.board_trend_label || '—';
        const shadow = ui.shadowLabel(r.shadow_hard_filter_hint);
        const rowTone =
          r.short_state === '可配' || r.midlong_state === '可配'
            ? ' ma-gate-row--alloc'
            : r.short_state === '回避'
              ? ' ma-gate-row--avoid'
              : '';
        return `<tr class="ma-row-clickable${rowTone}" data-board-kind="${this.escapeHtml(r.board_kind || 'industry')}" data-board-code="${code}" data-board-name="${name}">
          <td class="ma-gate-col-name">
            <div class="ma-gate-name">${name}</div>
            <div class="ma-gate-sub"><span class="ma-gate-kind">${kind}</span><span class="ma-gate-code">${code}</span></div>
          </td>
          <td>${ui.stateChip(r.short_state)}</td>
          <td>${ui.midlongChip(r)}</td>
          <td>${ui.conflictChip(r.conflict_action)}</td>
          <td>${ui.stageChip(ev.fund_stage)}</td>
          <td class="ma-num">${this.escapeHtml(String(rs))}</td>
          <td class="ma-gate-trend">${this.escapeHtml(trend)}</td>
          <td class="ma-gate-shadow">${this.escapeHtml(shadow)}</td>
        </tr>`;
      })
      .join('');

    tbody.querySelectorAll('tr.ma-row-clickable').forEach((tr) => {
      tr.addEventListener('click', () => {
        const kind = tr.getAttribute('data-board-kind') || 'industry';
        const code = tr.getAttribute('data-board-code') || '';
        const name = tr.getAttribute('data-board-name') || '';
        if (!code) return;
        const q = new URLSearchParams({
          board_kind: kind,
          board_code: code,
          board_name: name,
          board_code_source: this.BOARD_CODE_SOURCE || 'tonghuashun',
        });
        window.open(`board_detail.html?${q.toString()}`, '_blank');
      });
    });
  },

  async triggerBoardGateCompute() {
    const btn = document.getElementById('maGateComputeBtn');
    const prev = btn ? btn.textContent : '';
    if (btn) {
      btn.disabled = true;
      btn.textContent = '重算中…';
    }
    try {
      const json = await this.fetchJson(`${this.API_BASE_URL}/api/board_gate/compute?sync=true`, {
        method: 'POST',
      });
      if (!json.success) {
        throw new Error((json && json.message) || '重算失败');
      }
      this.invalidate(['gate']);
      if (window.CommonUtils) CommonUtils.showToast('闸门已重算', 'success');
      await this.loadBoardGates();
    } catch (e) {
      if (window.CommonUtils) CommonUtils.showToast(e.message || '重算失败', 'error');
      else console.error(e);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = prev || '重算';
      }
    }
  },

  _observeActionLabel(act) {
    const m = {
      suggest_in: '建议纳入',
      suggest_out: '建议移出',
      in_pool: '已在池',
      watch: '关注中',
    };
    return m[act] || act || '—';
  },

  async loadObserveCandidates() {
    const tbody = document.getElementById('maObserveCandTbody');
    const meta = document.getElementById('maObserveCandMeta');
    const status = document.getElementById('maObserveCandStatus');
    const req = this.nextRequest('observeCand');
    if (tbody) tbody.innerHTML = '<tr><td colspan="8" class="ma-empty">加载中…</td></tr>';
    if (status) {
      status.className = 'ma-status';
      status.textContent = '';
    }
    try {
      const action = (document.getElementById('maObserveCandAction') || {}).value || '';
      const adoptableOnly = !!(document.getElementById('maObserveCandAdoptableOnly') || {}).checked;
      const q = new URLSearchParams({ limit: '100' });
      if (action) q.set('action', action);
      if (adoptableOnly) q.set('adoptable_only', 'true');
      const json = await this.fetchJson(
        `${this.API_BASE_URL}/api/board_observe/candidates?${q}`,
        { signal: req.signal }
      );
      if (!this.isCurrentReq('observeCand', req.seq)) return;
      if (!json.success) {
        throw new Error((json && json.message) || '加载失败');
      }
      let items = json.data || [];
      if (!action) {
        items = items.filter((r) =>
          ['suggest_in', 'suggest_out', 'in_pool'].includes(r.action)
        );
      }
      this.cache.observeCand = { items, meta: { trade_date: json.trade_date } };
      this.markLoaded('observeCand');
      const nIn = items.filter((r) => r.action === 'suggest_in').length;
      const nOut = items.filter((r) => r.action === 'suggest_out').length;
      const nAd = items.filter((r) => r.adoptable).length;
      if (meta) {
        meta.textContent = `截至 ${json.trade_date || '—'} · 纳入 ${nIn} · 移出 ${nOut} · 可采纳 ${nAd}`;
      }
      this.renderObserveCandidates(items);
    } catch (e) {
      if (this.isAbortError(e) || !this.isCurrentReq('observeCand', req.seq)) return;
      console.error(e);
      if (tbody) {
        tbody.innerHTML = `<tr><td colspan="8" class="ma-empty">${this.escapeHtml(e.message || '加载失败')}</td></tr>`;
      }
      if (status) {
        status.className = 'ma-status ma-status--error';
        status.textContent = e.message || '加载失败';
      }
    }
  },

  renderObserveCandidates(items) {
    const tbody = document.getElementById('maObserveCandTbody');
    if (!tbody) return;
    if (!items || !items.length) {
      tbody.innerHTML =
        '<tr><td colspan="8" class="ma-empty">暂无候选。点「重算」生成；首日纳入多为粘性未满。</td></tr>';
      return;
    }
    const canAdopt = this.hasPerm('channel.analyze.tab.market.btn.observe_adopt');
    const lockLabel = { follow: '跟随', include: '锁入', exclude: '锁出' };
    tbody.innerHTML = items
      .map((r) => {
        const code = this.escapeHtml(r.board_code || '');
        const name = this.escapeHtml(r.board_name || '');
        const act = this.escapeHtml(this._observeActionLabel(r.action));
        const lock = lockLabel[r.observe_lock] || r.observe_lock || '跟随';
        const adoptable = r.adoptable
          ? '<span class="bgate-chip bgate-alloc">是</span>'
          : '<span class="bgate-chip bgate-muted">否</span>';
        const adoptBtn = r.adoptable && canAdopt
          ? `<button type="button" class="btn btn-secondary btn-sm ma-obs-adopt-one" data-code="${code}" data-action="${this.escapeHtml(r.action || '')}">采纳</button>`
          : '—';
        return `<tr>
          <td><div class="ma-gate-name">${name}</div><div class="ma-gate-sub"><span class="ma-gate-code">${code}</span></div></td>
          <td>${act}</td>
          <td class="ma-num">${this.escapeHtml(String(r.score != null ? r.score : '—'))}</td>
          <td class="ma-num">${this.escapeHtml(String(r.sticky_count != null ? r.sticky_count : '—'))}</td>
          <td>${adoptable}</td>
          <td class="ma-num">${r.rank_in != null ? this.escapeHtml(String(r.rank_in)) : '—'}</td>
          <td>${this.escapeHtml(lock)}</td>
          <td>${adoptBtn}</td>
        </tr>`;
      })
      .join('');

    tbody.querySelectorAll('.ma-obs-adopt-one').forEach((btn) => {
      btn.addEventListener('click', async (ev) => {
        ev.preventDefault();
        const code = btn.getAttribute('data-code');
        const action = btn.getAttribute('data-action');
        if (!code) return;
        await this.adoptObserveCandidates({ boardCodes: [code], actions: action ? [action] : undefined, allowOverCap: true });
      });
    });
  },

  async triggerObserveCandCompute() {
    const btn = document.getElementById('maObserveCandComputeBtn');
    const prev = btn ? btn.textContent : '';
    if (btn) {
      btn.disabled = true;
      btn.textContent = '重算中…';
    }
    try {
      const json = await this.fetchJson(
        `${this.API_BASE_URL}/api/board_observe/compute?sync=true`,
        { method: 'POST' }
      );
      if (!json.success) {
        throw new Error((json && json.message) || '重算失败');
      }
      this.invalidate(['observeCand']);
      if (window.CommonUtils) CommonUtils.showToast('观察池候选已重算', 'success');
      await this.loadObserveCandidates();
    } catch (e) {
      if (window.CommonUtils) CommonUtils.showToast(e.message || '重算失败', 'error');
      else console.error(e);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = prev || '重算';
      }
    }
  },

  async adoptObserveCandidates(opts) {
    const o = opts || {};
    const btn = document.getElementById('maObserveCandAdoptBtn');
    const prev = btn ? btn.textContent : '';
    if (btn && !o.boardCodes) {
      btn.disabled = true;
      btn.textContent = '采纳中…';
    }
    try {
      const tradeDate =
        (this.cache.observeCand && this.cache.observeCand.meta && this.cache.observeCand.meta.trade_date) ||
        undefined;
      const body = {
        trade_date: tradeDate,
        board_codes: o.boardCodes || undefined,
        actions: o.actions || ['suggest_in', 'suggest_out'],
        allow_over_cap: !!o.allowOverCap,
      };
      const json = await this.fetchJson(`${this.API_BASE_URL}/api/board_observe/adopt`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      if (!json.success) {
        throw new Error((json && json.message) || '采纳失败');
      }
      const n = (json.adopted || []).length;
      const skip = (json.skipped || []).length;
      this.invalidate(['observeCand', 'gate']);
      if (window.CommonUtils) {
        CommonUtils.showToast(`已采纳 ${n} 条` + (skip ? `，跳过 ${skip}` : ''), 'success');
      }
      await this.loadObserveCandidates();
      await this.loadBoardGates();
    } catch (e) {
      if (window.CommonUtils) CommonUtils.showToast(e.message || '采纳失败', 'error');
      else console.error(e);
    } finally {
      if (btn && !o.boardCodes) {
        btn.disabled = false;
        btn.textContent = prev || '一键采纳';
      }
    }
  },
};

window.MarketAnalysis = MarketAnalysis;
