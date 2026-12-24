/**
 * 全策略统一垃圾股排雷开关控件（覆盖 GMS / VSB / URT / RPE / CSB / SMC / CUPB / SEPA / SBBR / PVFRS 等）。
 *
 * 功能：
 * 1. 在 screening.html 顶部策略导航上方渲染统一开关（硬过滤+打标 / 仅风险打标 / 关闭）。
 * 2. 自动为所有发往选股接口的 GET fetch 请求注入 exclude_trash 与 trash_mode 查询参数。
 * 3. 读取响应中的 trash_filter_stats 并实时更新顶部统计徽章与被剔除明细弹窗。
 * 4. 暴露 window.TrashFilterControl 与 window.renderTrashRiskBadge(row)。
 */
(function () {
    'use strict';

    const STORAGE_KEY = 'stock_trash_filter_mode';
    const DEFAULT_MODE = 'hard';
    const VALID_MODES = new Set(['hard', 'shadow', 'off']);

    const EXCLUDED_PREFIXES = [
        '/api/screening/pvfrs-params',
        '/api/screening/canslim/config',
        '/api/screening/trash-filter',
        '/api/screening/test-pvfrs',
        '/api/screening/vsb-signals/recalculate',
    ];
    const EXTRA_PATHS = new Set([
        '/api/stock/smc-strategy/screen',
        '/api/stock/cupb/signals',
        '/api/stock/sepa/screen',
    ]);

    function getMode() {
        try {
            const saved = localStorage.getItem(STORAGE_KEY);
            if (saved && VALID_MODES.has(saved)) return saved;
        } catch (e) { /* ignore */ }
        return DEFAULT_MODE;
    }

    function setMode(mode) {
        const next = VALID_MODES.has(mode) ? mode : DEFAULT_MODE;
        try {
            localStorage.setItem(STORAGE_KEY, next);
        } catch (e) { /* ignore */ }
        updateToolbarState(next);
        window.dispatchEvent(new CustomEvent('trash-filter-changed', {
            detail: { mode: next, exclude_trash: next !== 'off' ? 1 : 0 },
        }));
    }

    function isTargetUrl(rawUrl) {
        try {
            const u = new URL(rawUrl, window.location.origin);
            const p = u.pathname.replace(/\/+$/, '');
            if (EXCLUDED_PREFIXES.some(ex => p === ex || p.startsWith(ex + '/'))) {
                return false;
            }
            if (p.startsWith('/api/screening/')) return true;
            return EXTRA_PATHS.has(p);
        } catch (e) {
            return false;
        }
    }

    function appendParams(rawUrl, mode) {
        try {
            const u = new URL(rawUrl, window.location.origin);
            if (!u.searchParams.has('trash_mode')) {
                u.searchParams.set('trash_mode', mode);
            }
            if (!u.searchParams.has('exclude_trash')) {
                u.searchParams.set('exclude_trash', mode === 'off' ? '0' : '1');
            }
            return u.toString();
        } catch (e) {
            return rawUrl;
        }
    }

    let lastStats = null;

    function renderStatsBadge(stats) {
        lastStats = stats || null;
        const el = document.getElementById('trashFilterStatsBadge');
        if (!el) return;
        if (!stats || stats.mode === 'off') {
            el.textContent = '已关闭排雷过滤';
            el.className = 'trash-filter-stats is-off';
            el.title = '当前不剔除也不打标垃圾股';
            return;
        }
        const blocked = Number(stats.blocked_count || 0);
        const warned = Number(stats.warned_count || 0);
        const total = Number(stats.input_count || 0);
        const modeText = stats.mode === 'hard' ? '已剔除' : '命中红线(未剔除)';
        el.textContent = `排雷统计：${modeText} ${blocked} / ${total} 只 · 预警 ${warned} 只`;
        el.className = blocked > 0 ? 'trash-filter-stats is-active' : 'trash-filter-stats';
        const samples = Array.isArray(stats.blocked_samples) ? stats.blocked_samples : [];
        if (samples.length) {
            el.title = samples
                .map(s => `${s.code} ${s.name || ''}: ${(s.reasons || []).join('；')}`)
                .join('\n');
        } else {
            el.title = '最近一次选股查询未触发硬过滤红线';
        }
    }

    function updateToolbarState(mode) {
        const btns = document.querySelectorAll('[data-trash-mode-btn]');
        btns.forEach(btn => {
            const active = btn.getAttribute('data-trash-mode-btn') === mode;
            btn.classList.toggle('is-active', active);
            btn.setAttribute('aria-pressed', active ? 'true' : 'false');
        });
        const hint = document.getElementById('trashFilterHint');
        if (hint) {
            if (mode === 'hard') {
                hint.textContent = '默认开启：硬剔除 ST/退市红线/连亏/高负债(>80%)/高商誉(>30%)，保留标的同步风险打标';
            } else if (mode === 'shadow') {
                hint.textContent = '仅风险打标：保留全部结果并附加 trash_risk_* 标签，不直接剔除';
            } else {
                hint.textContent = '已关闭：所有策略接口跳过垃圾股排雷过滤';
            }
        }
        if (mode === 'off') {
            renderStatsBadge({ mode: 'off' });
        }
    }

    function injectStyles() {
        if (document.getElementById('trash-filter-control-style')) return;
        const style = document.createElement('style');
        style.id = 'trash-filter-control-style';
        style.textContent = `
            .trash-filter-bar {
                display: flex;
                flex-wrap: wrap;
                align-items: center;
                gap: 10px 14px;
                margin: 10px 0 14px;
                padding: 10px 14px;
                border-radius: 10px;
                background: rgba(15, 23, 42, 0.04);
                border: 1px solid rgba(15, 23, 42, 0.10);
                font-size: 13px;
            }
            .trash-filter-bar__title {
                font-weight: 600;
                color: #1e293b;
                white-space: nowrap;
            }
            .trash-filter-seg {
                display: inline-flex;
                border-radius: 8px;
                overflow: hidden;
                border: 1px solid rgba(15, 23, 42, 0.18);
                background: #fff;
            }
            .trash-filter-seg button {
                border: 0;
                background: transparent;
                padding: 5px 11px;
                font-size: 12px;
                color: #475569;
                cursor: pointer;
                transition: background .15s, color .15s;
                white-space: nowrap;
            }
            .trash-filter-seg button + button {
                border-left: 1px solid rgba(15, 23, 42, 0.12);
            }
            .trash-filter-seg button.is-active {
                background: #0f766e;
                color: #fff;
                font-weight: 600;
            }
            .trash-filter-hint {
                color: #64748b;
                font-size: 12px;
            }
            .trash-filter-stats {
                margin-left: auto;
                padding: 3px 10px;
                border-radius: 999px;
                font-size: 12px;
                background: #e2e8f0;
                color: #334155;
                white-space: nowrap;
                cursor: help;
            }
            .trash-filter-stats.is-active {
                background: #fef3c7;
                color: #92400e;
                border: 1px solid #f59e0b;
            }
            .trash-filter-stats.is-off {
                background: #f1f5f9;
                color: #94a3b8;
            }
            .trash-risk-badge {
                display: inline-block;
                padding: 1px 6px;
                border-radius: 4px;
                font-size: 11px;
                line-height: 1.5;
                font-weight: 600;
                margin-left: 4px;
            }
            .trash-risk-badge--high { background: #fee2e2; color: #b91c1c; }
            .trash-risk-badge--medium { background: #fef3c7; color: #92400e; }
            .trash-risk-badge--low { background: #e0f2fe; color: #0369a1; }
        `;
        document.head.appendChild(style);
    }

    function mountToolbar() {
        if (document.getElementById('trashFilterToolbar')) return;
        const tabs = document.querySelector('.strategy-tabs');
        if (!tabs || !tabs.parentNode) return;
        injectStyles();

        const bar = document.createElement('div');
        bar.id = 'trashFilterToolbar';
        bar.className = 'trash-filter-bar';
        bar.innerHTML = `
            <span class="trash-filter-bar__title">🛡 垃圾股排雷</span>
            <div class="trash-filter-seg" role="group" aria-label="垃圾股排雷模式">
                <button type="button" data-trash-mode-btn="hard">硬过滤 + 打标</button>
                <button type="button" data-trash-mode-btn="shadow">仅风险打标</button>
                <button type="button" data-trash-mode-btn="off">关闭</button>
            </div>
            <span id="trashFilterHint" class="trash-filter-hint"></span>
            <span id="trashFilterStatsBadge" class="trash-filter-stats">排雷统计：等待查询</span>
        `;
        tabs.parentNode.insertBefore(bar, tabs);

        bar.querySelectorAll('[data-trash-mode-btn]').forEach(btn => {
            btn.addEventListener('click', () => {
                setMode(btn.getAttribute('data-trash-mode-btn'));
            });
        });

        updateToolbarState(getMode());
    }

    // 劫持 window.fetch：为所有选股策略 GET 请求自动附加排雷参数并捕获统计
    if (typeof window.fetch === 'function' && !window.__trashFilterFetchPatched) {
        const origFetch = window.fetch.bind(window);
        window.__trashFilterFetchPatched = true;
        window.fetch = function (input, init) {
            try {
                const method = ((init && init.method) || (input && input.method) || 'GET').toUpperCase();
                const rawUrl = typeof input === 'string' ? input : (input && input.url) || '';
                if (method === 'GET' && rawUrl && isTargetUrl(rawUrl)) {
                    const mode = getMode();
                    const patchedUrl = appendParams(rawUrl, mode);
                    const nextInput = typeof input === 'string' ? patchedUrl : new Request(patchedUrl, input);
                    return origFetch(nextInput, init).then(resp => {
                        try {
                            const ct = (resp.headers.get('content-type') || '').toLowerCase();
                            if (resp.ok && ct.includes('application/json')) {
                                resp.clone().json().then(data => {
                                    const st = data && (data.trash_filter_stats || (data.data && data.data.trash_filter_stats));
                                    if (st) renderStatsBadge(st);
                                }).catch(() => {});
                            }
                        } catch (e) { /* ignore */ }
                        return resp;
                    });
                }
            } catch (e) { /* ignore */ }
            return origFetch(input, init);
        };
    }

    window.renderTrashRiskBadge = function (row) {
        if (!row || !row.trash_risk_level || row.trash_risk_level === 'none') return '';
        const lv = row.trash_risk_level;
        const label = row.trash_risk_label || (lv === 'high' ? '高风险' : lv === 'medium' ? '中度风险' : '提示');
        const tip = Array.isArray(row.trash_risk_flags)
            ? row.trash_risk_flags.map(f => f.label).join('；').replace(/"/g, '&quot;')
            : '';
        return `<span class="trash-risk-badge trash-risk-badge--${lv}" title="${tip}">${label}</span>`;
    };

    window.TrashFilterControl = {
        getMode,
        setMode,
        getLastStats: () => lastStats,
        appendParams,
    };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', mountToolbar);
    } else {
        mountToolbar();
    }
})();
