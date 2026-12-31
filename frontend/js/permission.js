/**
 * 前端权限引擎：频道 / 标签页 / 按钮三级控制
 */
const PermissionEngine = {
  permissions: new Set(),
  role: null,
  _initialized: false,

  async init() {
    try {
      const base = (typeof Config !== 'undefined' && Config.getApiBaseUrl) ? Config.getApiBaseUrl() : '';
      const resp = await smartFetch(base + '/api/auth/permissions');
      if (!resp.ok) {
        console.warn('[PermissionEngine] 获取权限失败', resp.status);
        return;
      }
      const data = await resp.json();
      this.setPermissions(data.permissions || [], data.role || null);
      this.applyToPage();
      this._initialized = true;
    } catch (err) {
      console.warn('[PermissionEngine] init 异常', err);
    }
  },

  setPermissions(codes, role) {
    this.permissions = new Set(codes || []);
    this.role = role;
    try {
      localStorage.setItem('userPermissions', JSON.stringify(codes || []));
      if (role) localStorage.setItem('userRole', JSON.stringify(role));
    } catch (_) { /* ignore */ }
  },

  loadFromCache() {
    try {
      const cached = localStorage.getItem('userPermissions');
      const roleCached = localStorage.getItem('userRole');
      if (cached) {
        this.permissions = new Set(JSON.parse(cached));
      }
      if (roleCached) {
        this.role = JSON.parse(roleCached);
      }
    } catch (_) { /* ignore */ }
  },

  has(code) {
    if (!code) return true;
    if (this.permissions.has(code)) return true;
    // 交易频道由原「分析 · 交易观察」权限兼容（提升频道后未重授角色时仍可进入）
    if (
      code === 'channel.trade' &&
      (this.permissions.has('channel.analyze.tab.trade_observe') ||
        this.permissions.has('channel.analyze'))
    ) {
      return true;
    }
    return false;
  },

  hasAny(codes) {
    const list = Array.isArray(codes)
      ? codes
      : String(codes || '')
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean);
    if (!list.length) return true;
    return list.some((c) => this.has(c));
  },

  hasElementPerm(el) {
    if (!el) return true;
    const anyAttr = el.getAttribute('data-perm-any');
    if (anyAttr) return this.hasAny(anyAttr);
    const code = el.getAttribute('data-perm');
    if (code) return this.has(code);
    return true;
  },

  applyToPage() {
    document.querySelectorAll('[data-perm], [data-perm-any]').forEach(el => {
      if (!this.hasElementPerm(el)) {
        el.style.display = 'none';
        el.setAttribute('aria-hidden', 'true');
      } else {
        if (el.style.display === 'none' && !el.dataset.permHiddenByOther) {
          el.style.removeProperty('display');
        }
        el.removeAttribute('aria-hidden');
      }
    });
    if (window.BoardWorkspace && typeof window.BoardWorkspace.onPermissionsApplied === 'function') {
      try {
        window.BoardWorkspace.onPermissionsApplied();
      } catch (e) {
        console.warn('[PermissionEngine] BoardWorkspace.onPermissionsApplied 异常', e);
      }
    }
    if (window.IndexWorkspace && typeof window.IndexWorkspace.onPermissionsApplied === 'function') {
      try {
        window.IndexWorkspace.onPermissionsApplied();
      } catch (e) {
        console.warn('[PermissionEngine] IndexWorkspace.onPermissionsApplied 异常', e);
      }
    }
    this.guardChannel();
    this.activateFirstAllowedTab();
    this.handleDeniedQuery();
  },

  guardChannel() {
    const channel = document.body && document.body.getAttribute('data-channel');
    if (!channel) return;
    const code = channel.startsWith('channel.') ? channel : 'channel.' + channel;
    if (!this.has(code)) {
      window.location.href = 'index.html?denied=1';
    }
  },

  activateFirstAllowedTab() {
    // URL 深链（含批量分析）优先，避免权限初始化把目标 Tab 抢走
    try {
      const params = new URLSearchParams(window.location.search || '');
      const batch = (params.get('batch') || '').trim();
      if (batch === 'selected' || batch === 'watchlist') return;
      const deepTabRaw = (params.get('tab') || '').trim();
      const deepTab =
        deepTabRaw === 'leader-mid'
          ? 'board-analysis'
          : deepTabRaw === 'industry-index-ai' || deepTabRaw === 'concept-index-ai'
            ? 'index-ai'
            : deepTabRaw;
      if (deepTab) {
        const deepBtn = document.querySelector(
          `.analysis-tab[data-tab="${deepTab}"], .strategy-tab[data-tab="${deepTab}"], .profile-tab[data-tab="${deepTab}"], .category-tab[data-tab="${deepTab}"]`
        );
        if (deepBtn && this.hasElementPerm(deepBtn)) {
          return;
        }
      }
    } catch (_) { /* ignore */ }

    // 用户已手动切到某分析 Tab 时，不要抢回第一个 Tab
    try {
      if (window.AnalysisPage && AnalysisPage.currentTab) {
        const curBtn = document.querySelector(`.analysis-tab[data-tab="${AnalysisPage.currentTab}"]`);
        const curPanel = document.getElementById(AnalysisPage.currentTab);
        if (
          curBtn &&
          curPanel &&
          curPanel.classList.contains('active') &&
          this.hasElementPerm(curBtn)
        ) {
          return;
        }
      }
    } catch (_) { /* ignore */ }

    const tabSelectors = [
      '.strategy-tab[data-perm], .strategy-tab[data-perm-any]',
      '.analysis-tab[data-perm], .analysis-tab[data-perm-any]',
      '.profile-tab[data-perm], .profile-tab[data-perm-any]',
      '.category-tab[data-perm], .category-tab[data-perm-any]'
    ];
    for (const selector of tabSelectors) {
      const tabs = Array.from(document.querySelectorAll(selector));
      if (!tabs.length) continue;
      const visible = tabs.filter(t => {
        if (t.hasAttribute('hidden') || t.getAttribute('aria-hidden') === 'true') return false;
        if (t.dataset.permHiddenByOther) return false;
        if (t.style && t.style.display === 'none') return false;
        return this.hasElementPerm(t);
      });
      if (!visible.length) continue;
      const active = tabs.find(t => t.classList.contains('active'));
      if (active && this.hasElementPerm(active)) continue;
      const first = visible[0];
      const strategy = first.getAttribute('data-strategy');
      if (strategy && window.ScreeningPage && typeof ScreeningPage.switchStrategy === 'function') {
        ScreeningPage.switchStrategy(strategy);
      } else {
        first.click();
      }
      break;
    }
  },

  handleDeniedQuery() {
    const params = new URLSearchParams(window.location.search);
    if (params.get('denied') === '1') {
      if (typeof CommonUtils !== 'undefined' && CommonUtils.showToast) {
        CommonUtils.showToast('您没有访问该页面的权限', 'warning');
      } else {
        console.warn('无权限访问该页面');
      }
      params.delete('denied');
      const qs = params.toString();
      const url = window.location.pathname + (qs ? '?' + qs : '') + window.location.hash;
      window.history.replaceState({}, '', url);
    }
  },

  decorateStrategyTabs() {
    if (!window.PERMISSION_TAB_MAP) return;
    Object.entries(window.PERMISSION_TAB_MAP).forEach(([strategy, perm]) => {
      // 同 strategy 可能有多个 Tab（历史重复节点），全部挂权限
      document.querySelectorAll(`.strategy-tab[data-strategy="${strategy}"]`).forEach((tab) => {
        tab.setAttribute('data-perm', perm);
      });
      const content = document.getElementById(`${strategy}-content`);
      if (content) content.setAttribute('data-perm', perm);
    });
    document.querySelectorAll('.refresh-btn[data-strategy]').forEach(btn => {
      const strategy = btn.getAttribute('data-strategy');
      const tabPerm = window.PERMISSION_TAB_MAP[strategy];
      if (!tabPerm) return;
      const suffix = tabPerm.replace('channel.screening.tab.', '');
      btn.setAttribute('data-perm', 'channel.screening.tab.' + suffix + '.btn.refresh');
    });
    // 导出按钮：exportBtn-<strategy> → ...btn.export
    document.querySelectorAll('[id^="exportBtn-"]').forEach(btn => {
      const strategy = btn.id.replace(/^exportBtn-/, '');
      const tabPerm = window.PERMISSION_TAB_MAP[strategy];
      if (!tabPerm) return;
      const suffix = tabPerm.replace('channel.screening.tab.', '');
      const exportPerm = 'channel.screening.tab.' + suffix + '.btn.export';
      // 仅当注册表存在该导出权限码时才挂载（部分策略未定义 export）
      const registry = window.PERMISSION_REGISTRY || [];
      if (registry.some(p => p.code === exportPerm)) {
        btn.setAttribute('data-perm', exportPerm);
      }
    });
    this.applyToPage();
  }
};

window.PermissionEngine = PermissionEngine;

document.addEventListener('DOMContentLoaded', () => {
  PermissionEngine.loadFromCache();
  PermissionEngine.init();
});
