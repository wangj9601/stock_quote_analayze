/**
 * 全策略统一垃圾股排雷开关控件（覆盖 GMS / VSB / URT / RPE / CSB / SMC / CUPB / SEPA / SBBR / PVFRS / Turnaround 等）。
 *
 * 功能：
 * 1. 在 screening.html 顶部策略导航上方渲染统一开关（硬过滤+打标 / 仅风险打标 / 关闭）。
 * 2. 自动为所有发往选股接口的 GET fetch 请求注入 exclude_trash 与 trash_mode 查询参数。
 * 3. 读取响应中的 trash_filter_stats 与每只股票的 trash_risk_* 字段，实时更新顶部统计徽章与明细弹窗。
 * 4. 自动在所有策略结果表格的每只股票旁渲染垃圾股排雷提示徽章（高危/预警/提示/排雷通过），点击可查看该股完整排雷明细。
 * 5. 暴露 window.TrashFilterControl 与 window.renderTrashRiskBadge(row)。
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
        '/api/stock/turnaround/screen',
    ]);

    const CODE_RE = /^(?:(?:SH|SZ|BJ|CN:))?(\d{6})(?:\.(?:SH|SZ|BJ))?$/i;

    /** @type {Map<string, any>} 按标准化股票代码缓存最近一次返回的排雷结果 */
    const riskByCode = new Map();
    /** @type {Array<any>} 最近一次查询返回的预警/提示标的列表 */
    let lastWarnedRows = [];
    let lastStats = null;
    let annotateTimer = null;
    let isAnnotating = false;

    function escHtml(val) {
        return String(val == null ? '' : val)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function normalizeCode(raw) {
        const s = String(raw == null ? '' : raw).trim().toUpperCase();
        if (!s) return '';
        const m = s.match(CODE_RE);
        return m ? m[1] : s;
    }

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
        if (next === 'off') {
            clearAllInjectedBadges();
        } else {
            scheduleAnnotate(30);
        }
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

    function extractRiskRecord(row) {
        if (!row || typeof row !== 'object' || !row.trash_risk_level) return null;
        const rawCode = row.code || row.stock_code || row.symbol || row.ts_code || '';
        const code = normalizeCode(rawCode);
        if (!code) return null;
        const cov = row.trash_data_coverage && typeof row.trash_data_coverage === 'object'
            ? row.trash_data_coverage
            : null;
        const completeness = String(
            row.trash_data_completeness || (cov && cov.completeness) || (cov && cov.has_risk_snapshot ? 'partial' : 'minimal')
        ).toLowerCase();
        return {
            code,
            name: String(row.name || row.stock_name || row.sec_name || '').trim(),
            trash_risk_level: String(row.trash_risk_level || 'none').toLowerCase(),
            trash_risk_label: String(row.trash_risk_label || '').trim(),
            trash_risk_score: Number(row.trash_risk_score || 0),
            trash_hard_blocked: Boolean(row.trash_hard_blocked),
            trash_block_reasons: Array.isArray(row.trash_block_reasons) ? row.trash_block_reasons : [],
            trash_risk_flags: Array.isArray(row.trash_risk_flags) ? row.trash_risk_flags : [],
            trash_data_completeness: completeness,
            trash_data_coverage: cov,
        };
    }

    function collectRiskRecordsFromPayload(payload) {
        const found = [];
        const visited = new Set();

        function walk(node, depth) {
            if (!node || typeof node !== 'object' || depth > 4 || visited.has(node)) return;
            visited.add(node);
            if (Array.isArray(node)) {
                for (let i = 0; i < node.length; i++) {
                    const item = node[i];
                    if (item && typeof item === 'object') {
                        const rec = extractRiskRecord(item);
                        if (rec) {
                            found.push(rec);
                        } else if (depth < 3) {
                            walk(item, depth + 1);
                        }
                    }
                }
                return;
            }
            const candidateKeys = ['data', 'results', 'items', 'signals', 'stocks', 'rows', 'list'];
            for (let i = 0; i < candidateKeys.length; i++) {
                const k = candidateKeys[i];
                if (node[k] && typeof node[k] === 'object') {
                    walk(node[k], depth + 1);
                }
            }
        }

        walk(payload, 0);
        if (!found.length) return;

        const warnedMap = new Map();
        for (let i = 0; i < found.length; i++) {
            const rec = found[i];
            riskByCode.set(rec.code, rec);
            if (rec.trash_risk_level !== 'none') {
                warnedMap.set(rec.code, rec);
            }
        }
        const severityOrder = { high: 0, medium: 1, low: 2, none: 3 };
        lastWarnedRows = Array.from(warnedMap.values()).sort((a, b) => {
            const oa = severityOrder[a.trash_risk_level] ?? 9;
            const ob = severityOrder[b.trash_risk_level] ?? 9;
            if (oa !== ob) return oa - ob;
            return (b.trash_risk_score || 0) - (a.trash_risk_score || 0);
        });
    }

    function buildBadgeMeta(row) {
        const lv = String((row && row.trash_risk_level) || 'none').toLowerCase();
        const score = Number((row && row.trash_risk_score) || 0);
        const hardBlocked = Boolean(row && row.trash_hard_blocked);
        const flags = Array.isArray(row && row.trash_risk_flags) ? row.trash_risk_flags : [];
        const blockReasons = Array.isArray(row && row.trash_block_reasons) ? row.trash_block_reasons : [];
        const cov = (row && row.trash_data_coverage && typeof row.trash_data_coverage === 'object')
            ? row.trash_data_coverage
            : {};
        const comp = String((row && row.trash_data_completeness) || cov.completeness || 'full').toLowerCase();
        const isIncomplete = comp !== 'full';

        let text = '✓ 排雷通过';
        let levelCls = 'none';
        if (lv === 'high') {
            text = hardBlocked ? '🚫 垃圾股红线' : '⚠ 高危排雷';
            levelCls = 'high';
        } else if (lv === 'medium') {
            text = '⚠ 排雷预警';
            levelCls = 'medium';
        } else if (lv === 'low') {
            text = 'ℹ 风险提示';
            levelCls = 'low';
        } else if (isIncomplete) {
            text = comp === 'error' ? '? 排雷降级' : '? 数据待补';
            levelCls = 'incomplete';
        }
        if (lv !== 'none' && isIncomplete) {
            text += ' · 数据不全';
        }

        const tipLines = [];
        const label = (row && row.trash_risk_label) || (
            lv === 'high' ? '高风险' : lv === 'medium' ? '中度风险' : lv === 'low' ? '低风险提示' : '无显著排雷信号'
        );
        const compLabel = comp === 'full' ? '完整' : comp === 'partial' ? '部分缺失' : comp === 'error' ? '查询降级' : '仅盘面/公告初筛';
        tipLines.push(`排雷评级：${label}${score > 0 ? `（风险分 ${score}）` : ''} · 数据完整度：${compLabel}`);
        if (cov.board_label) {
            const mvTxt = cov.total_mv_yuan != null ? ` · 总市值 ${(cov.total_mv_yuan / 1e8).toFixed(1)}亿` : '';
            const amtTxt = cov.avg_amount_20d_yuan != null ? ` · 20日均额 ${(cov.avg_amount_20d_yuan / 1e4).toFixed(0)}万` : '';
            tipLines.push(`板块：${cov.board_label}${mvTxt}${amtTxt}`);
        }
        if (blockReasons.length) {
            tipLines.push(`红线原因：${blockReasons.join('；')}`);
        }
        if (flags.length) {
            flags.slice(0, 6).forEach((f, idx) => {
                const fl = typeof f === 'string' ? f : (f && f.label) || '';
                if (fl) tipLines.push(`${idx + 1}. ${fl}`);
            });
            if (flags.length > 6) {
                tipLines.push(`… 共 ${flags.length} 项风险提示，点击查看全部`);
            }
        } else if (lv === 'none') {
            tipLines.push(isIncomplete
                ? '暂未触发已覆盖项风险，但财务快照/审计/市值等部分数据待补齐'
                : '未触发 ST/退市红线/连亏/高负债/高商誉/非标审计等垃圾股信号');
        }
        tipLines.push('点击查看该股排雷明细');

        const code = normalizeCode(row && (row.code || row.stock_code || row.symbol));
        const sig = `${code}|${levelCls}|${comp}|${score}|${flags.length}|${hardBlocked ? 1 : 0}`;
        return { text, levelCls, tip: tipLines.join('\n'), code, sig };
    }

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
        el.className = (blocked > 0 || warned > 0) ? 'trash-filter-stats is-active' : 'trash-filter-stats';
        const samples = Array.isArray(stats.blocked_samples) ? stats.blocked_samples : [];
        const lines = [];
        if (samples.length) {
            lines.push('【已剔除样本】');
            samples.forEach(s => {
                lines.push(`${s.code} ${s.name || ''}: ${(s.reasons || []).join('；')}`);
            });
        }
        if (warned > 0) {
            lines.push(`本次包含 ${warned} 只排雷预警标的`);
        }
        lines.push('点击查看完整排雷明细');
        el.title = lines.join('\n');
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
                hint.textContent = '默认开启：分板块硬剔除 ST/面值/市值/营收退市红线与高危财务雷，同步标注风险等级与数据完整度';
            } else if (mode === 'shadow') {
                hint.textContent = '仅风险打标：保留全部结果并在每只股票旁标注垃圾股风险等级，不直接剔除';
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
            body.ops-map .trash-filter-bar {
                background: rgba(15, 23, 42, 0.65);
                border: 1px solid rgba(148, 163, 184, 0.22);
            }
            .trash-filter-bar__title {
                font-weight: 600;
                color: #1e293b;
                white-space: nowrap;
            }
            body.ops-map .trash-filter-bar__title {
                color: #e2e8f0;
            }
            .trash-filter-seg {
                display: inline-flex;
                border-radius: 8px;
                overflow: hidden;
                border: 1px solid rgba(15, 23, 42, 0.18);
                background: #fff;
            }
            body.ops-map .trash-filter-seg {
                border-color: rgba(148, 163, 184, 0.28);
                background: rgba(15, 23, 42, 0.9);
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
            body.ops-map .trash-filter-seg button {
                color: #cbd5e1;
            }
            .trash-filter-seg button + button {
                border-left: 1px solid rgba(15, 23, 42, 0.12);
            }
            body.ops-map .trash-filter-seg button + button {
                border-left-color: rgba(148, 163, 184, 0.2);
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
            body.ops-map .trash-filter-hint {
                color: #94a3b8;
            }
            .trash-filter-stats {
                margin-left: auto;
                padding: 4px 11px;
                border-radius: 999px;
                font-size: 12px;
                background: #e2e8f0;
                color: #334155;
                white-space: nowrap;
                cursor: pointer;
                border: 1px solid transparent;
                transition: filter .15s, transform .1s;
            }
            .trash-filter-stats:hover {
                filter: brightness(1.06);
            }
            .trash-filter-stats.is-active {
                background: #fef3c7;
                color: #92400e;
                border-color: #f59e0b;
                font-weight: 600;
            }
            body.ops-map .trash-filter-stats {
                background: rgba(30, 41, 59, 0.92);
                color: #cbd5e1;
                border-color: rgba(148, 163, 184, 0.28);
            }
            body.ops-map .trash-filter-stats.is-active {
                background: rgba(245, 158, 11, 0.18);
                color: #fcd34d;
                border-color: rgba(245, 158, 11, 0.55);
            }
            .trash-filter-stats.is-off {
                background: #f1f5f9;
                color: #94a3b8;
                cursor: default;
            }
            body.ops-map .trash-filter-stats.is-off {
                background: rgba(30, 41, 59, 0.5);
                color: #64748b;
            }
            .trash-risk-wrap {
                display: inline-flex;
                align-items: center;
                vertical-align: middle;
                margin-left: 6px;
            }
            .trash-risk-badge {
                display: inline-flex;
                align-items: center;
                gap: 2px;
                padding: 1px 6px;
                border-radius: 4px;
                font-size: 11px;
                line-height: 1.5;
                font-weight: 600;
                border: 1px solid transparent;
                cursor: pointer;
                white-space: nowrap;
                vertical-align: middle;
                transition: filter .15s, transform .1s;
            }
            .trash-risk-badge:hover {
                filter: brightness(1.08);
            }
            .trash-risk-badge--high {
                background: #fee2e2;
                color: #b91c1c;
                border-color: rgba(220, 38, 38, 0.35);
            }
            .trash-risk-badge--medium {
                background: #fef3c7;
                color: #92400e;
                border-color: rgba(217, 119, 6, 0.35);
            }
            .trash-risk-badge--low {
                background: #e0f2fe;
                color: #0369a1;
                border-color: rgba(2, 132, 199, 0.3);
            }
            .trash-risk-badge--none {
                background: rgba(16, 185, 129, 0.12);
                color: #047857;
                border-color: rgba(16, 185, 129, 0.28);
                font-weight: 500;
            }
            .trash-risk-badge--incomplete {
                background: #f1f5f9;
                color: #475569;
                border-color: rgba(100, 116, 139, 0.35);
                font-weight: 500;
            }
            body.ops-map .trash-risk-badge--incomplete {
                background: rgba(148, 163, 184, 0.16);
                color: #cbd5e1;
                border-color: rgba(148, 163, 184, 0.38);
            }
            body.ops-map .trash-risk-badge--high {
                background: rgba(239, 68, 68, 0.20);
                color: #fca5a5;
                border-color: rgba(248, 113, 113, 0.55);
            }
            body.ops-map .trash-risk-badge--medium {
                background: rgba(245, 158, 11, 0.20);
                color: #fcd34d;
                border-color: rgba(251, 191, 36, 0.5);
            }
            body.ops-map .trash-risk-badge--low {
                background: rgba(56, 189, 248, 0.18);
                color: #7dd3fc;
                border-color: rgba(56, 189, 248, 0.45);
            }
            body.ops-map .trash-risk-badge--none {
                background: rgba(16, 185, 129, 0.14);
                color: #6ee7b7;
                border-color: rgba(52, 211, 153, 0.32);
            }
            .trash-modal-overlay {
                position: fixed;
                inset: 0;
                z-index: 9999;
                background: rgba(2, 6, 23, 0.72);
                backdrop-filter: blur(3px);
                display: flex;
                align-items: center;
                justify-content: center;
                padding: 16px;
            }
            .trash-modal-overlay[hidden] {
                display: none !important;
            }
            .trash-modal-card {
                width: min(680px, 100%);
                max-height: 82vh;
                display: flex;
                flex-direction: column;
                border-radius: 12px;
                background: #0f172a;
                color: #e2e8f0;
                border: 1px solid rgba(148, 163, 184, 0.28);
                box-shadow: 0 24px 60px rgba(0, 0, 0, 0.55);
                overflow: hidden;
            }
            .trash-modal-header {
                display: flex;
                align-items: center;
                justify-content: space-between;
                gap: 12px;
                padding: 14px 18px;
                border-bottom: 1px solid rgba(148, 163, 184, 0.18);
                background: rgba(30, 41, 59, 0.65);
            }
            .trash-modal-title {
                margin: 0;
                font-size: 15px;
                font-weight: 600;
                color: #f8fafc;
            }
            .trash-modal-close {
                border: 0;
                background: transparent;
                color: #94a3b8;
                font-size: 20px;
                line-height: 1;
                cursor: pointer;
                padding: 2px 6px;
                border-radius: 6px;
            }
            .trash-modal-close:hover {
                color: #f8fafc;
                background: rgba(148, 163, 184, 0.15);
            }
            .trash-modal-body {
                padding: 16px 18px;
                overflow-y: auto;
                font-size: 13px;
                line-height: 1.6;
            }
            .trash-modal-section {
                margin-bottom: 14px;
            }
            .trash-modal-section:last-child {
                margin-bottom: 0;
            }
            .trash-modal-section h4 {
                margin: 0 0 8px;
                font-size: 13px;
                color: #94a3b8;
                font-weight: 600;
            }
            .trash-modal-list {
                list-style: none;
                margin: 0;
                padding: 0;
                display: flex;
                flex-direction: column;
                gap: 8px;
            }
            .trash-modal-item {
                padding: 8px 10px;
                border-radius: 8px;
                background: rgba(30, 41, 59, 0.65);
                border: 1px solid rgba(148, 163, 184, 0.16);
            }
            .trash-modal-item__head {
                display: flex;
                align-items: center;
                flex-wrap: wrap;
                gap: 6px;
                margin-bottom: 4px;
            }
            .trash-modal-item__reasons {
                color: #cbd5e1;
                font-size: 12px;
            }
            .trash-modal-empty {
                color: #94a3b8;
                font-size: 12px;
                padding: 6px 0;
            }
            .trash-modal-kv {
                display: flex;
                flex-wrap: wrap;
                gap: 8px 14px;
                font-size: 12px;
                color: #94a3b8;
            }
        `;
        document.head.appendChild(style);
    }

    function ensureModal() {
        let overlay = document.getElementById('trashFilterDetailModal');
        if (overlay) return overlay;
        overlay = document.createElement('div');
        overlay.id = 'trashFilterDetailModal';
        overlay.className = 'trash-modal-overlay';
        overlay.hidden = true;
        overlay.innerHTML = `
            <div class="trash-modal-card" role="dialog" aria-modal="true" aria-labelledby="trashModalTitle">
                <div class="trash-modal-header">
                    <h3 id="trashModalTitle" class="trash-modal-title">垃圾股排雷明细</h3>
                    <button type="button" class="trash-modal-close" data-trash-modal-close aria-label="关闭">×</button>
                </div>
                <div id="trashModalBody" class="trash-modal-body"></div>
            </div>
        `;
        document.body.appendChild(overlay);
        overlay.addEventListener('click', (e) => {
            if (e.target === overlay || e.target.closest('[data-trash-modal-close]')) {
                overlay.hidden = true;
            }
        });
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && !overlay.hidden) {
                overlay.hidden = true;
            }
        });
        return overlay;
    }

    function openModal(title, bodyHtml) {
        const overlay = ensureModal();
        const titleEl = overlay.querySelector('#trashModalTitle');
        const bodyEl = overlay.querySelector('#trashModalBody');
        if (titleEl) titleEl.textContent = title;
        if (bodyEl) bodyEl.innerHTML = bodyHtml;
        overlay.hidden = false;
    }

    function openStockRiskModal(code) {
        const rec = riskByCode.get(normalizeCode(code));
        if (!rec) return;
        const meta = buildBadgeMeta(rec);
        const cov = rec.trash_data_coverage || {};
        const comp = String(rec.trash_data_completeness || cov.completeness || 'minimal').toLowerCase();
        const compLabel = comp === 'full' ? '完整' : comp === 'partial' ? '部分缺失' : comp === 'error' ? '查询降级' : '仅盘面/公告初筛';
        const covTags = [
            `完整度:${compLabel}`,
            cov.board_label ? `板块:${cov.board_label}` : null,
            cov.total_mv_yuan != null ? `总市值:${(cov.total_mv_yuan / 1e8).toFixed(2)}亿` : '总市值:缺',
            cov.avg_amount_20d_yuan != null ? `20日均额:${(cov.avg_amount_20d_yuan / 1e4).toFixed(0)}万` : '20日均额:缺',
            cov.has_risk_snapshot ? `财报快照:有(${cov.annual_snapshot_years || 0}期年报)` : '财报快照:缺',
            cov.has_fina_indicator ? '财务指标:有' : '财务指标:缺',
            cov.has_notice_risk ? '公告风险:有' : '公告风险:无异常',
        ].filter(Boolean);
        const missingList = Array.isArray(cov.missing_items) && cov.missing_items.length
            ? `<div class="trash-modal-empty">缺失项：${escHtml(cov.missing_items.join('、'))}</div>`
            : '';

        const flagsHtml = rec.trash_risk_flags.length
            ? `<ul class="trash-modal-list">${rec.trash_risk_flags.map(f => {
                const sev = String((f && f.severity) || 'low').toLowerCase();
                const sevText = sev === 'high' ? '高风险' : sev === 'medium' ? '中度风险' : '提示';
                const fl = typeof f === 'string' ? f : (f && f.label) || '';
                const fscore = f && f.score != null ? ` (+${f.score}分)` : '';
                return `<li class="trash-modal-item">
                    <div class="trash-modal-item__head">
                        <span class="trash-risk-badge trash-risk-badge--${escHtml(sev)}">${sevText}</span>
                        <span>${escHtml(fl)}${escHtml(fscore)}</span>
                    </div>
                </li>`;
            }).join('')}</ul>`
            : `<div class="trash-modal-empty">${comp === 'full'
                ? '未触发任何垃圾股排雷风险项（ST / 退市红线 / 连续亏损 / 高负债 / 高商誉 / 负净资产 / 审计意见等均正常）。'
                : '当前已覆盖维度未触发风险项，但部分财务/治理数据缺失，请谨慎核查。'}</div>`;

        const blockHtml = rec.trash_block_reasons.length
            ? `<div class="trash-modal-section">
                <h4>硬过滤红线原因</h4>
                <div class="trash-modal-item">${escHtml(rec.trash_block_reasons.join('；'))}</div>
            </div>`
            : '';

        const bodyHtml = `
            <div class="trash-modal-section">
                <div class="trash-modal-item__head">
                    <span class="trash-risk-badge trash-risk-badge--${escHtml(meta.levelCls)}">${escHtml(meta.text)}</span>
                    <strong>${escHtml(rec.trash_risk_label || '')}</strong>
                    <span style="color:#94a3b8;">风险分：${escHtml(rec.trash_risk_score)} / 100</span>
                </div>
            </div>
            ${blockHtml}
            <div class="trash-modal-section">
                <h4>触发的风险明细（${rec.trash_risk_flags.length} 项）</h4>
                ${flagsHtml}
            </div>
            <div class="trash-modal-section">
                <h4>排雷数据覆盖情况</h4>
                <div class="trash-modal-kv">${covTags.map(t => `<span>${escHtml(t)}</span>`).join('')}</div>
                ${missingList}
            </div>
        `;
        openModal(`${rec.code} ${rec.name || ''} · 垃圾股排雷提示`, bodyHtml);
    }

    function openStatsModal() {
        if (!lastStats || lastStats.mode === 'off') return;
        const samples = Array.isArray(lastStats.blocked_samples) ? lastStats.blocked_samples : [];
        const blockedHtml = samples.length
            ? `<ul class="trash-modal-list">${samples.map(s => `
                <li class="trash-modal-item">
                    <div class="trash-modal-item__head">
                        <a href="stock.html?code=${encodeURIComponent(s.code || '')}&name=${encodeURIComponent(s.name || '')}" target="_blank" rel="noopener noreferrer" style="color:#60a5fa;font-weight:600;">${escHtml(s.code)}</a>
                        <strong>${escHtml(s.name || '')}</strong>
                        <span class="trash-risk-badge trash-risk-badge--high">已剔除</span>
                    </div>
                    <div class="trash-modal-item__reasons">${escHtml((s.reasons || []).join('；'))}</div>
                </li>
            `).join('')}</ul>`
            : `<div class="trash-modal-empty">本次查询无触发硬过滤红线而被剔除的标的。</div>`;

        const warnedHtml = lastWarnedRows.length
            ? `<ul class="trash-modal-list">${lastWarnedRows.map(rec => {
                const meta = buildBadgeMeta(rec);
                const flagSummary = rec.trash_risk_flags
                    .map(f => (typeof f === 'string' ? f : (f && f.label) || ''))
                    .filter(Boolean)
                    .join('；');
                return `<li class="trash-modal-item">
                    <div class="trash-modal-item__head">
                        <a href="stock.html?code=${encodeURIComponent(rec.code)}&name=${encodeURIComponent(rec.name || '')}" target="_blank" rel="noopener noreferrer" style="color:#60a5fa;font-weight:600;">${escHtml(rec.code)}</a>
                        <strong>${escHtml(rec.name || '')}</strong>
                        <span class="trash-risk-badge trash-risk-badge--${escHtml(meta.levelCls)}">${escHtml(meta.text)}</span>
                        <span style="color:#94a3b8;font-size:12px;">风险分 ${escHtml(rec.trash_risk_score)}</span>
                    </div>
                    <div class="trash-modal-item__reasons">${escHtml(flagSummary || rec.trash_risk_label || '--')}</div>
                </li>`;
            }).join('')}</ul>`
            : `<div class="trash-modal-empty">当前筛选结果中暂无排雷预警标的。</div>`;

        const bodyHtml = `
            <div class="trash-modal-section">
                <div class="trash-modal-kv">
                    <span>扫描标的：${escHtml(lastStats.input_count || 0)} 只</span>
                    <span>已剔除：${escHtml(lastStats.blocked_count || 0)} 只</span>
                    <span>预警标的：${escHtml(lastStats.warned_count || 0)} 只</span>
                    <span>模式：${lastStats.mode === 'hard' ? '硬过滤 + 打标' : '仅风险打标'}</span>
                </div>
            </div>
            <div class="trash-modal-section">
                <h4>已剔除标的（${samples.length}）</h4>
                ${blockedHtml}
            </div>
            <div class="trash-modal-section">
                <h4>保留标的中的排雷预警/提示（${lastWarnedRows.length}）</h4>
                ${warnedHtml}
            </div>
        `;
        openModal('本次选股排雷统计明细', bodyHtml);
    }

    function clearAllInjectedBadges() {
        document.querySelectorAll('.trash-risk-wrap[data-trash-injected="1"]').forEach(el => el.remove());
    }

    function findCodeAndTargetCell(tr) {
        if (!tr || !tr.cells || tr.cells.length < 2) return null;
        if (
            tr.classList.contains('gms-score-detail-row') ||
            tr.classList.contains('sepa-detail-row') ||
            tr.classList.contains('cupb-detail-row')
        ) {
            return null;
        }
        if (tr.cells.length === 1 && tr.cells[0].colSpan > 1) return null;

        let code = '';
        let codeCellIdx = -1;

        // 优先检查行内指向个股详情页的链接（stock.html?code=...）
        const stockLinks = tr.querySelectorAll('a[href*="stock.html"]');
        for (let i = 0; i < stockLinks.length; i++) {
            const a = stockLinks[i];
            const href = a.getAttribute('href') || '';
            const m = href.match(/[?&]code=([^&]+)/i);
            const candidate = m ? normalizeCode(decodeURIComponent(m[1])) : normalizeCode(a.textContent);
            if (candidate && riskByCode.has(candidate)) {
                const td = a.closest('td');
                if (td && td.parentNode === tr) {
                    const idx = Array.prototype.indexOf.call(tr.cells, td);
                    // 避免把末尾“操作”列里的“详情”按钮误判为代码列
                    if (idx >= 0 && idx < Math.min(tr.cells.length - 1, 4)) {
                        code = candidate;
                        codeCellIdx = idx;
                        break;
                    }
                }
            }
        }

        // 回退：在前 4 个单元格里找纯 6 位股票代码
        if (!code) {
            const limit = Math.min(tr.cells.length, 4);
            for (let i = 0; i < limit; i++) {
                const text = (tr.cells[i].textContent || '').trim();
                const m = text.match(CODE_RE);
                if (m && riskByCode.has(m[1])) {
                    code = m[1];
                    codeCellIdx = i;
                    break;
                }
            }
        }

        // 最后回退：检查 tr 的 data-code 属性
        if (!code) {
            const attrCode = normalizeCode(tr.getAttribute('data-code'));
            if (attrCode && riskByCode.has(attrCode)) {
                code = attrCode;
                codeCellIdx = tr.cells.length > 2 ? 1 : 0;
            }
        }

        if (!code || codeCellIdx < 0) return null;

        // 目标插入位置：紧邻代码列的下一列（股票名称列），若不存在则放在代码列
        const targetCell = tr.cells[codeCellIdx + 1] || tr.cells[codeCellIdx];
        return { code, targetCell };
    }

    function annotateAllTables() {
        if (isAnnotating) return;
        if (getMode() === 'off') {
            clearAllInjectedBadges();
            return;
        }
        if (!riskByCode.size) return;

        isAnnotating = true;
        try {
            const root = document.querySelector('main.screening-container') || document.body;
            if (!root) return;
            const rows = root.querySelectorAll('table tbody tr');
            for (let i = 0; i < rows.length; i++) {
                const tr = rows[i];
                const hit = findCodeAndTargetCell(tr);
                if (!hit) continue;
                const rec = riskByCode.get(hit.code);
                if (!rec) continue;
                const meta = buildBadgeMeta(rec);

                const existing = hit.targetCell.querySelector('.trash-risk-wrap[data-trash-injected="1"]');
                if (existing && existing.getAttribute('data-trash-sig') === meta.sig) {
                    continue;
                }
                if (existing) existing.remove();

                // 若该行已有策略脚本自行渲染的徽章，避免重复
                if (hit.targetCell.querySelector('.trash-risk-badge')) {
                    continue;
                }

                const wrap = document.createElement('span');
                wrap.className = 'trash-risk-wrap';
                wrap.setAttribute('data-trash-injected', '1');
                wrap.setAttribute('data-trash-sig', meta.sig);
                wrap.innerHTML = `<button type="button" class="trash-risk-badge trash-risk-badge--${escHtml(meta.levelCls)}" data-trash-code="${escHtml(meta.code)}" title="${escHtml(meta.tip)}">${escHtml(meta.text)}</button>`;
                hit.targetCell.appendChild(wrap);
            }
        } finally {
            isAnnotating = false;
        }
    }

    function scheduleAnnotate(delayMs) {
        if (annotateTimer) clearTimeout(annotateTimer);
        annotateTimer = setTimeout(() => {
            annotateTimer = null;
            annotateAllTables();
        }, typeof delayMs === 'number' ? delayMs : 50);
    }

    function startDomObserver() {
        if (window.__trashFilterObserverStarted) return;
        const root = document.querySelector('main.screening-container') || document.body;
        if (!root || typeof MutationObserver !== 'function') return;
        window.__trashFilterObserverStarted = true;
        const observer = new MutationObserver((mutations) => {
            if (isAnnotating || !riskByCode.size || getMode() === 'off') return;
            for (let i = 0; i < mutations.length; i++) {
                const m = mutations[i];
                if (m.addedNodes && m.addedNodes.length) {
                    scheduleAnnotate(50);
                    return;
                }
            }
        });
        observer.observe(root, { childList: true, subtree: true });
    }

    function bindGlobalClicks() {
        if (window.__trashFilterClicksBound) return;
        window.__trashFilterClicksBound = true;
        document.addEventListener('click', (e) => {
            const badge = e.target && e.target.closest ? e.target.closest('.trash-risk-badge[data-trash-code]') : null;
            if (badge) {
                e.preventDefault();
                e.stopPropagation();
                openStockRiskModal(badge.getAttribute('data-trash-code'));
                return;
            }
            const statsBadge = e.target && e.target.closest ? e.target.closest('#trashFilterStatsBadge') : null;
            if (statsBadge && lastStats && lastStats.mode !== 'off') {
                e.preventDefault();
                openStatsModal();
            }
        });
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
            <span id="trashFilterStatsBadge" class="trash-filter-stats" role="button" tabindex="0">排雷统计：等待查询</span>
        `;
        tabs.parentNode.insertBefore(bar, tabs);

        bar.querySelectorAll('[data-trash-mode-btn]').forEach(btn => {
            btn.addEventListener('click', () => {
                setMode(btn.getAttribute('data-trash-mode-btn'));
            });
        });

        updateToolbarState(getMode());
        bindGlobalClicks();
        startDomObserver();
    }

    // 劫持 window.fetch：为所有选股策略 GET 请求自动附加排雷参数、捕获统计与逐股排雷结果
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
                                    collectRiskRecordsFromPayload(data);
                                    scheduleAnnotate(40);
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
        if (!row || !row.trash_risk_level) return '';
        const rec = extractRiskRecord(row);
        if (rec) riskByCode.set(rec.code, rec);
        const meta = buildBadgeMeta(rec || row);
        return `<span class="trash-risk-wrap"><button type="button" class="trash-risk-badge trash-risk-badge--${escHtml(meta.levelCls)}" data-trash-code="${escHtml(meta.code)}" title="${escHtml(meta.tip)}">${escHtml(meta.text)}</button></span>`;
    };

    window.TrashFilterControl = {
        getMode,
        setMode,
        getLastStats: () => lastStats,
        getRiskByCode: (code) => riskByCode.get(normalizeCode(code)) || null,
        annotateAllTables,
        openStockRiskModal,
        openStatsModal,
        appendParams,
    };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', mountToolbar);
    } else {
        mountToolbar();
    }
})();
