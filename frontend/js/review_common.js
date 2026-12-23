// 复盘模块共享工具（每日 / 每周 / 每月复盘共用）
(function (win) {
    'use strict';

    const apiBase = () => (typeof API_BASE_URL !== 'undefined' ? API_BASE_URL : '');
    const getFetch = () => (typeof authFetch === 'function' ? authFetch : fetch);

    // 观察列表缓存（同一次页面加载/并发请求复用，避免日复盘启动观察与 SMC 重复请求）
    let _observedCodes = new Set();
    let _observedPromise = null;
    let _observedFetchedAt = 0;
    const OBSERVED_TTL_MS = 3000;

    function esc(v) {
        return String(v == null ? '' : v)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function fmt(v, digits) {
        if (v == null || v === '') return '—';
        const n = Number(v);
        if (!Number.isFinite(n)) return esc(v);
        if (digits === 0) return String(Math.round(n));
        return n.toFixed(digits == null ? 2 : digits);
    }

    function intText(v) {
        return fmt(v, 0);
    }

    function signed(v, digits) {
        const n = Number(v);
        let cls = 'dr-flat';
        if (v != null && v !== '' && Number.isFinite(n)) {
            if (n > 0) cls = 'dr-up';
            else if (n < 0) cls = 'dr-down';
        }
        return `<span class="${cls}">${fmt(v, digits)}</span>`;
    }

    function tone(v, text) {
        const n = Number(v);
        if (!Number.isFinite(n) || n === 0) return text;
        return `<span class="${n > 0 ? 'dr-up' : 'dr-down'}">${text}</span>`;
    }

    function pctRatio(v) {
        if (v == null || v === '') return '—';
        const n = Number(v);
        if (!Number.isFinite(n)) return '—';
        return `${(n * 100).toFixed(1)}%`;
    }

    function spreadPp(v) {
        if (v == null || v === '') return '—';
        const n = Number(v);
        if (!Number.isFinite(n)) return '—';
        const pp = n * 100;
        const text = pp.toFixed(1);
        return pp > 0 ? `+${text}` : text;
    }

    function perCapita(trin) {
        const n = Number(trin);
        if (!Number.isFinite(n) || n <= 0) return '';
        return (1 / n).toFixed(1);
    }

    function yiValue(row) {
        if (!row) return null;
        if (row.net_inflow_yi != null && row.net_inflow_yi !== '') return row.net_inflow_yi;
        if (row.net_inflow == null || row.net_inflow === '') return null;
        const n = Number(row.net_inflow);
        return Number.isNaN(n) ? null : n / 1e8;
    }

    function fmtYi(row) {
        const v = yiValue(row);
        if (v == null || v === '') return '—';
        const n = Number(v);
        return Number.isFinite(n) ? n.toFixed(1) : '—';
    }

    function cleanText(v) {
        const s = String(v == null ? '' : v).trim();
        if (!s || ['nan', 'none', 'null', '-', '--', 'nat'].indexOf(s.toLowerCase()) >= 0) return '—';
        return esc(s);
    }

    function localDate(d) {
        const dt = d instanceof Date ? d : new Date();
        const p = (n) => String(n).padStart(2, '0');
        return `${dt.getFullYear()}-${p(dt.getMonth() + 1)}-${p(dt.getDate())}`;
    }

    function parseLocalDate(str) {
        const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(str || '').trim());
        if (!m) return null;
        return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
    }

    function shiftDate(dateStr, kind, delta) {
        const base = parseLocalDate(dateStr) || new Date();
        if (kind === 'week') {
            base.setDate(base.getDate() + delta * 7);
        } else if (kind === 'month') {
            const day = base.getDate();
            base.setDate(1);
            base.setMonth(base.getMonth() + delta);
            const maxDay = new Date(base.getFullYear(), base.getMonth() + 1, 0).getDate();
            base.setDate(Math.min(day, maxDay));
        } else {
            // 日复盘：按自然日增减并跳过周末
            base.setDate(base.getDate() + delta);
            if (delta < 0) {
                while (base.getDay() === 0 || base.getDay() === 6) {
                    base.setDate(base.getDate() - 1);
                }
            } else if (delta > 0) {
                while (base.getDay() === 0 || base.getDay() === 6) {
                    base.setDate(base.getDate() + 1);
                }
            }
        }
        return localDate(base);
    }

    function stockLink(row) {
        const code = String((row && (row.code || row.stock_code)) || '').trim();
        const name = String((row && (row.name || row.stock_name || row.code || row.stock_code)) || '—').trim();
        if (!code) return `<span class="dr-stock">${esc(name)}</span>`;
        const href = `stock.html?code=${encodeURIComponent(code)}&name=${encodeURIComponent(name)}`;
        return `<span class="dr-stock"><a class="dr-stock-link" href="${esc(href)}" target="_blank" rel="noopener noreferrer">${esc(name)}</a><span class="dr-code">${esc(code)}</span></span>`;
    }

    function boardDetailHref(kind, code, name) {
        const q = new URLSearchParams({
            board_kind: kind === 'concept' ? 'concept' : 'industry',
            board_code: String(code || '').trim(),
            board_code_source: 'tonghuashun',
        });
        const n = String(name || '').trim();
        if (n) q.set('board_name', n);
        return `board_detail.html?${q.toString()}`;
    }

    function boardLinkHtml(kind, row) {
        const code = String((row && row.board_code) || '').trim();
        const name = String((row && (row.board_name || row.board_code)) || '').trim() || '—';
        if (!code) return esc(name);
        const href = boardDetailHref(kind, code, name);
        return `<a class="dr-board-link" href="${esc(href)}" target="_blank" rel="noopener noreferrer" title="打开板块详情">${esc(name)}</a>`;
    }

    function isStartupStance(stance) {
        return String(stance || '').trim() === '启动';
    }

    function stanceCellHtml(stance) {
        const text = esc(stance || '—');
        if (!isStartupStance(stance)) return text;
        return `<span class="dr-stance-startup">${text}</span>`;
    }

    function downloadName(resp, fallback) {
        const cd = resp.headers.get('Content-Disposition') || '';
        const mStar = /filename\*=UTF-8''([^;]+)/i.exec(cd);
        if (mStar) {
            try { return decodeURIComponent(mStar[1]); } catch (_) { return mStar[1]; }
        }
        const m = /filename="?([^";]+)"?/i.exec(cd);
        return m ? m[1] : fallback;
    }

    function saveBlob(blob, filename) {
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    }

    async function downloadExport(url, fallbackName) {
        const fetchFn = getFetch();
        const resp = await fetchFn(url);
        const ct = (resp.headers.get('Content-Type') || '').toLowerCase();
        if (!resp.ok || ct.includes('application/json')) {
            const payload = await resp.json().catch(() => ({}));
            throw new Error(payload.message || `导出失败 (${resp.status})`);
        }
        const blob = await resp.blob();
        const filename = downloadName(resp, fallbackName);
        saveBlob(blob, filename);
        return filename;
    }

    async function refreshObservedCodes(force) {
        const now = Date.now();
        if (!force && _observedPromise) return _observedPromise;
        if (!force && _observedFetchedAt && (now - _observedFetchedAt) < OBSERVED_TTL_MS) {
            return _observedCodes;
        }
        _observedPromise = (async () => {
            const next = new Set();
            try {
                const fetchFn = getFetch();
                const res = await fetchFn(`${apiBase()}/api/stock/trade-observe/codes?source=market_review`);
                if (res.ok) {
                    const list = await res.json().catch(() => []);
                    if (Array.isArray(list)) {
                        list.forEach((item) => {
                            const raw = String(item || '');
                            const code = raw.includes(':') ? raw.split(':').pop() : raw;
                            if (code) next.add(code);
                        });
                    }
                    _observedCodes = next;
                    _observedFetchedAt = Date.now();
                }
            } catch (e) {
                console.warn('[review_common] load market_review observe codes failed', e);
            } finally {
                _observedPromise = null;
            }
            return _observedCodes;
        })();
        return _observedPromise;
    }

    function isObserved(code) {
        return _observedCodes.has(String(code || '').trim());
    }

    function markObserved(code) {
        const c = String(code || '').trim();
        if (!c) return;
        _observedCodes.add(c);
        document.querySelectorAll('[data-review-observe-btn]').forEach((btn) => {
            if ((btn.getAttribute('data-code') || '') !== c) return;
            btn.removeAttribute('data-review-observe-btn');
            btn.removeAttribute('aria-busy');
            btn.classList.add('is-added');
            btn.disabled = true;
            btn.textContent = '已加入';
        });
    }

    function observeBtnHtml(row, bucket, title) {
        const code = String((row && (row.code || row.stock_code)) || '').trim();
        const name = String((row && (row.name || row.stock_name || row.code || row.stock_code)) || '').trim();
        if (!code) return '—';
        if (isObserved(code)) {
            return '<button type="button" class="btn btn-secondary btn-sm is-added" disabled>已加入</button>';
        }
        return `<button type="button" class="btn btn-secondary btn-sm" data-review-observe-btn
            data-code="${esc(code)}" data-name="${esc(name)}" data-bucket="${esc(bucket || '')}"
            title="${esc(title || '加入交易观察（来源：市场复盘）')}">加入观察</button>`;
    }

    async function addObserve(opts) {
        const code = String((opts && opts.code) || '').trim();
        if (!code) return false;
        const name = String((opts && opts.name) || code).trim();
        const btn = opts && opts.btn;
        const prevText = btn ? btn.textContent : '';
        if (btn) {
            btn.disabled = true;
            btn.setAttribute('aria-busy', 'true');
            btn.textContent = '加入中…';
        }
        try {
            const fetchFn = getFetch();
            const res = await fetchFn(`${apiBase()}/api/stock/trade-observe/add`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    source: 'market_review',
                    code,
                    market: 'CN',
                    name,
                    signal_date: (opts && opts.signalDate) || null,
                    snapshot: Object.assign(
                        {
                            source: 'market_review',
                            code,
                            name,
                            trade_date: (opts && opts.signalDate) || null,
                            signal_date: (opts && opts.signalDate) || null,
                        },
                        (opts && opts.snapshot) || {}
                    ),
                }),
            });
            const payload = await res.json().catch(() => ({}));
            if (!res.ok) {
                const msg = payload.detail || payload.message || `加入失败(${res.status})`;
                throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
            }
            markObserved(code);
            if (win.CommonUtils) {
                win.CommonUtils.showToast(`已将 ${name} 加入交易观察`, 'success');
            }
            return true;
        } catch (e) {
            if (btn) {
                btn.disabled = false;
                btn.removeAttribute('aria-busy');
                btn.textContent = prevText || '加入观察';
            }
            if (win.CommonUtils) {
                win.CommonUtils.showToast((e && e.message) || '加入观察失败', 'error');
            }
            return false;
        }
    }

    function syncUrl(subTab, dateStr) {
        try {
            const cur = new URLSearchParams(win.location.search || '');
            const batch = (cur.get('batch') || '').trim();
            if (batch === 'selected' || batch === 'watchlist') return;
            const url = new URL(win.location.href);
            if (subTab) url.searchParams.set('tab', subTab);
            if (dateStr) url.searchParams.set('date', dateStr);
            else url.searchParams.delete('date');
            win.history.replaceState({}, '', url.pathname + url.search + url.hash);
        } catch (_) { /* ignore */ }
    }

    function readUrlDate(tabName) {
        try {
            const p = new URLSearchParams(win.location.search || '');
            if (tabName && (p.get('tab') || '') !== tabName) return '';
            const d = (p.get('date') || '').trim();
            return /^\d{4}-\d{2}-\d{2}$/.test(d) ? d : '';
        } catch (_) {
            return '';
        }
    }

    function bindToc(container) {
        if (!container || container.dataset.tocBound) return;
        container.dataset.tocBound = '1';
        container.addEventListener('click', (e) => {
            const link = e.target && e.target.closest ? e.target.closest('[data-toc-target]') : null;
            if (!link || !container.contains(link)) return;
            e.preventDefault();
            const id = link.getAttribute('data-toc-target');
            const target = id ? document.getElementById(id) : null;
            if (!target) return;
            target.classList.remove('is-collapsed');
            const btn = target.querySelector('.dr-collapse-btn');
            if (btn) {
                btn.setAttribute('aria-expanded', 'true');
                btn.textContent = '收起';
            }
            target.scrollIntoView({ behavior: 'smooth', block: 'start' });
        });
    }

    function bindSectionCollapsers(root) {
        if (!root) return;
        root.querySelectorAll('.dr-section[data-collapsible]').forEach((sec) => {
            const h3 = sec.querySelector(':scope > h3');
            if (!h3 || h3.querySelector('.dr-collapse-btn')) return;
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.className = 'dr-collapse-btn';
            const collapsed = sec.classList.contains('is-collapsed');
            btn.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
            btn.textContent = collapsed ? '展开' : '收起';
            btn.addEventListener('click', () => {
                const next = sec.classList.toggle('is-collapsed');
                btn.setAttribute('aria-expanded', next ? 'false' : 'true');
                btn.textContent = next ? '展开' : '收起';
                if (win.AnalysisPage && typeof win.AnalysisPage.syncReviewScrollFabSoon === 'function') {
                    win.AnalysisPage.syncReviewScrollFabSoon(80);
                }
            });
            h3.appendChild(btn);
        });
    }

    win.ReviewCommon = {
        apiBase,
        getFetch,
        esc,
        fmt,
        intText,
        signed,
        tone,
        pctRatio,
        spreadPp,
        perCapita,
        yiValue,
        fmtYi,
        cleanText,
        localDate,
        parseLocalDate,
        shiftDate,
        stockLink,
        boardDetailHref,
        boardLinkHtml,
        isStartupStance,
        stanceCellHtml,
        downloadName,
        saveBlob,
        downloadExport,
        refreshObservedCodes,
        isObserved,
        markObserved,
        observeBtnHtml,
        addObserve,
        syncUrl,
        readUrlDate,
        bindToc,
        bindSectionCollapsers,
    };
})(window);
