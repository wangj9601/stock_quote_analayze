/* 内置 AI 投研助手 - 全局右侧抽屉控制器 */
(function () {
    'use strict';

    if (window.BuiltinAgent) return;

    const CONV_STORAGE_KEY = 'agent_active_conv_id';
    const THINKING_STORAGE_KEY = 'agent_thinking_mode';

    function loadThinkingPref() {
        try {
            const v = localStorage.getItem(THINKING_STORAGE_KEY);
            if (v === 'disabled' || v === 'enabled') return v;
        } catch (_) {}
        return 'enabled';
    }

    const state = {
        initialized: false,
        open: false,
        streaming: false,
        conversationId: null,
        restoredFromSession: false,
        model: 'deepseek-flash',
        thinkingMode: loadThinkingPref(),
        ignoreContext: false,
        historyOpen: false,
        abortController: null,
        els: {},
    };

    function persistConversationId(convId) {
        state.conversationId = convId || null;
        try {
            if (convId) sessionStorage.setItem(CONV_STORAGE_KEY, convId);
            else sessionStorage.removeItem(CONV_STORAGE_KEY);
        } catch (_) {}
    }

    function getApiBase() {
        if (typeof window.API_BASE_URL !== 'undefined' && window.API_BASE_URL) {
            return String(window.API_BASE_URL).replace(/\/+$/, '');
        }
        return '';
    }

    function getToken() {
        return localStorage.getItem('access_token') || '';
    }

    function escapeHtml(str) {
        return String(str == null ? '' : str)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    // 轻量安全的 Markdown 渲染（支持标题、粗体、行内代码、代码块、表格、列表、链接）
    function renderMarkdown(md) {
        if (!md) return '';
        let text = escapeHtml(md);

        // 代码块占位
        const codeBlocks = [];
        text = text.replace(/```[\w-]*\n([\s\S]*?)```/g, (_, code) => {
            const idx = codeBlocks.length;
            codeBlocks.push(`<pre><code>${code}</code></pre>`);
            return `\u0000CB${idx}\u0000`;
        });

        // 表格
        text = text.replace(
            /(^\|.+\|\n\|[\s:|-]+\|\n(?:\|.+\|\n?)+)/gm,
            (tableBlock) => {
                const lines = tableBlock.trim().split('\n');
                if (lines.length < 2) return tableBlock;
                const parseRow = (line) =>
                    line
                        .replace(/^\||\|$/g, '')
                        .split('|')
                        .map((c) => c.trim());
                const headers = parseRow(lines[0]);
                const bodyRows = lines.slice(2).map(parseRow);
                let html = '<table><thead><tr>';
                headers.forEach((h) => {
                    html += `<th>${h}</th>`;
                });
                html += '</tr></thead><tbody>';
                bodyRows.forEach((r) => {
                    html += '<tr>';
                    r.forEach((c) => {
                        html += `<td>${c}</td>`;
                    });
                    html += '</tr>';
                });
                html += '</tbody></table>';
                return html;
            }
        );

        // 行内格式（放宽站内安全相对链接白名单）
        text = text
            .replace(/`([^`]+)`/g, '<code>$1</code>')
            .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
            .replace(
                /\[([^\]]+)\]\(((?:https?:\/\/|(?:stock|analysis|board_detail|screening|index_detail|indicator_details)[^)\s]*\.html)[^)\s]*)\)/g,
                '<a href="$2" target="_blank" rel="noopener">$1</a>'
            );

        // 逐行处理标题、引用与列表
        const lines = text.split('\n');
        const out = [];
        let inUl = false;
        let inOl = false;
        const closeLists = () => {
            if (inUl) {
                out.push('</ul>');
                inUl = false;
            }
            if (inOl) {
                out.push('</ol>');
                inOl = false;
            }
        };

        for (const line of lines) {
            const trimmed = line.trim();
            if (!trimmed) {
                closeLists();
                continue;
            }
            if (/^<table|<pre|\u0000CB/.test(trimmed)) {
                closeLists();
                out.push(trimmed);
                continue;
            }
            if (/^-{3,}$/.test(trimmed)) {
                closeLists();
                out.push('<hr>');
                continue;
            }
            const hMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
            if (hMatch) {
                closeLists();
                const lvl = Math.min(4, Math.max(2, hMatch[1].length));
                out.push(`<h${lvl}>${hMatch[2]}</h${lvl}>`);
                continue;
            }
            const bqMatch = trimmed.match(/^&gt;\s*(.*)$/);
            if (bqMatch) {
                closeLists();
                out.push(`<blockquote>${bqMatch[1]}</blockquote>`);
                continue;
            }
            const liMatch = trimmed.match(/^[-*]\s+(.+)$/);
            if (liMatch) {
                if (inOl) {
                    out.push('</ol>');
                    inOl = false;
                }
                if (!inUl) {
                    out.push('<ul>');
                    inUl = true;
                }
                out.push(`<li>${liMatch[1]}</li>`);
                continue;
            }
            const olMatch = trimmed.match(/^\d+\.\s+(.+)$/);
            if (olMatch) {
                if (inUl) {
                    out.push('</ul>');
                    inUl = false;
                }
                if (!inOl) {
                    out.push('<ol>');
                    inOl = true;
                }
                out.push(`<li>${olMatch[1]}</li>`);
                continue;
            }
            closeLists();
            out.push(`<p>${trimmed}</p>`);
        }
        closeLists();

        let html = out.join('');
        codeBlocks.forEach((blk, idx) => {
            html = html.replace(`\u0000CB${idx}\u0000`, blk);
        });
        return html;
    }

    function detectPageContext() {
        const path = (window.location.pathname || '').split('/').pop() || 'index.html';
        const params = new URLSearchParams(window.location.search || '');
        const stockCode = params.get('code') || params.get('stock_code') || null;
        const boardCode = params.get('board_code') || null;
        const reviewDate = params.get('trade_date') || params.get('date') || null;

        let overlayStrategy = null;
        const activeChip = document.querySelector('#opsOverlayBar .ops-overlay-chip.is-on');
        if (activeChip) {
            overlayStrategy = activeChip.getAttribute('data-strategy') || null;
        }

        let strategyTab = null;
        if (path === 'screening.html') {
            const activeTab = document.querySelector('.tab-btn.active, .strategy-tab.active');
            if (activeTab) {
                strategyTab = (activeTab.textContent || '').trim().slice(0, 24) || null;
            }
        }

        let stockName = null;
        if (stockCode) {
            const nameEl = document.getElementById('stockName') || document.querySelector('.stock-name');
            if (nameEl) {
                stockName = (nameEl.textContent || '').trim().slice(0, 24) || null;
            }
        }

        return {
            page: path,
            stock_code: stockCode,
            stock_name: stockName,
            board_code: boardCode,
            strategy_tab: strategyTab,
            review_date: reviewDate,
            overlay_strategy: overlayStrategy,
            adj_type: 'qfq',
        };
    }

    function getQuickPrompts(ctx) {
        if (ctx && ctx.stock_code) {
            return [
                `对 ${ctx.stock_code} 做多策略共振与冲突诊断`,
                `查询 ${ctx.stock_code} 支撑位阻力位（前复权）`,
                `查看 ${ctx.stock_code} 最近 SMC 结构事件`,
            ];
        }
        if (ctx && ctx.page === 'analysis.html') {
            return [
                '基于最新每日复盘快照生成观点与盘面分析草稿',
                '生成今日人工执行与风控检查清单',
                '查询概念板块龙头与中军命中矩阵',
            ];
        }
        if (ctx && ctx.page === 'screening.html') {
            return [
                '查询 GMS 最新信号列表并总结特征',
                '查询概念板块龙头与中军命中矩阵',
                '解释 SBBR（做小做底）策略口径',
            ];
        }
        return [
            '生成今日人工执行与风控检查清单',
            '查询最新每日复盘摘要与情绪周期',
            '查询概念板块龙头与中军命中',
        ];
    }

    function formatContextLabel(ctx) {
        const parts = [];
        if (ctx.stock_code) {
            parts.push(`${ctx.stock_code}${ctx.stock_name ? ' ' + ctx.stock_name : ''}`);
        } else if (ctx.page) {
            parts.push(ctx.page);
        }
        if (ctx.strategy_tab) parts.push(`Tab: ${ctx.strategy_tab}`);
        if (ctx.overlay_strategy) parts.push(`叠层 ${ctx.overlay_strategy}`);
        if (ctx.adj_type === 'qfq') parts.push('前复权');
        return parts.join(' · ');
    }

    function buildDom() {
        const backdrop = document.createElement('div');
        backdrop.className = 'agent-backdrop';
        backdrop.id = 'agentBackdrop';

        const drawer = document.createElement('aside');
        drawer.className = 'agent-drawer';
        drawer.id = 'agentDrawer';
        drawer.setAttribute('aria-label', '冰枫堂 AI 投研助手');
        drawer.innerHTML = `
            <div class="agent-header">
                <div class="agent-title-wrap">
                    <div class="agent-title">
                        AI 投研助手
                        <span class="agent-model-badge" id="agentModelBadge">deepseek-flash</span>
                    </div>
                    <div class="agent-subtitle">冰枫堂内部投研与策略复盘副驾驶（不含自动下单）</div>
                </div>
                <div class="agent-header-actions">
                    <button type="button" class="agent-icon-btn" id="agentFullscreenBtn" title="在全屏工作台打开">全屏 ↗</button>
                    <button type="button" class="agent-icon-btn" id="agentHistoryBtn" title="历史会话">历史</button>
                    <button type="button" class="agent-icon-btn" id="agentNewBtn" title="新建对话">新对话</button>
                    <button type="button" class="agent-icon-btn" id="agentCloseBtn" title="关闭 (Alt+A)">✕</button>
                </div>
            </div>
            <div class="agent-history-panel" id="agentHistoryPanel"></div>
            <div class="agent-messages" id="agentMessages"></div>
            <div class="agent-footer">
                <div class="agent-ctx-bar" id="agentCtxBar"></div>
                <div class="agent-quick-prompts" id="agentQuickPrompts"></div>
                <div class="agent-input-wrap">
                    <textarea id="agentInput" class="agent-textarea" rows="3" placeholder="输入问题，例如：诊断 000001 多策略信号、生成今日复盘观点草稿…"></textarea>
                    <div class="agent-input-bar">
                        <div style="display:flex;align-items:center;gap:8px;min-width:0;">
                            <button type="button" id="agentModeToggle" class="agent-mode-toggle is-think" title="点击切换深度思考 / 极速响应模式">深度思考</button>
                            <span class="agent-input-hint">Enter 发送 · Shift+Enter 换行</span>
                        </div>
                        <button type="button" id="agentSendBtn" class="agent-send-btn">发送</button>
                    </div>
                </div>
                <div class="agent-disclaimer">所有数值均由后端工具实时读取；仅供内部投研参考，不构成投资建议。</div>
            </div>
        `;

        document.body.appendChild(backdrop);
        document.body.appendChild(drawer);

        state.els = {
            backdrop,
            drawer,
            modelBadge: drawer.querySelector('#agentModelBadge'),
            fullscreenBtn: drawer.querySelector('#agentFullscreenBtn'),
            historyBtn: drawer.querySelector('#agentHistoryBtn'),
            newBtn: drawer.querySelector('#agentNewBtn'),
            closeBtn: drawer.querySelector('#agentCloseBtn'),
            historyPanel: drawer.querySelector('#agentHistoryPanel'),
            messages: drawer.querySelector('#agentMessages'),
            ctxBar: drawer.querySelector('#agentCtxBar'),
            quickPrompts: drawer.querySelector('#agentQuickPrompts'),
            input: drawer.querySelector('#agentInput'),
            modeToggle: drawer.querySelector('#agentModeToggle'),
            sendBtn: drawer.querySelector('#agentSendBtn'),
        };

        const syncModeToggleUi = () => {
            if (!state.els.modeToggle) return;
            const fast = state.thinkingMode === 'disabled';
            state.els.modeToggle.textContent = fast ? '⚡ 极速模式' : '🧠 深度思考';
            state.els.modeToggle.classList.toggle('is-fast', fast);
            state.els.modeToggle.classList.toggle('is-think', !fast);
        };
        syncModeToggleUi();
        if (state.els.modeToggle) {
            state.els.modeToggle.addEventListener('click', () => {
                state.thinkingMode = state.thinkingMode === 'disabled' ? 'enabled' : 'disabled';
                try {
                    localStorage.setItem(THINKING_STORAGE_KEY, state.thinkingMode);
                } catch (_) {}
                syncModeToggleUi();
            });
        }

        backdrop.addEventListener('click', closeDrawer);
        state.els.fullscreenBtn.addEventListener('click', () => {
            const onMobile = (window.location.pathname || '').indexOf('/m/') === 0;
            const base = onMobile ? '/m/agent.html' : 'agent.html';
            const url = state.conversationId
                ? `${base}?conversation_id=${encodeURIComponent(state.conversationId)}`
                : base;
            if (onMobile) window.location.href = url;
            else window.open(url, '_blank', 'noopener');
        });
        state.els.closeBtn.addEventListener('click', closeDrawer);
        state.els.newBtn.addEventListener('click', startNewConversation);
        state.els.historyBtn.addEventListener('click', toggleHistory);
        state.els.sendBtn.addEventListener('click', () => {
            if (state.streaming) {
                stopStreaming();
            } else {
                sendMessage();
            }
        });

        state.els.input.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                if (!state.streaming) sendMessage();
            }
        });
        state.els.input.addEventListener('input', () => {
            state.els.input.style.height = 'auto';
            state.els.input.style.height = Math.min(180, Math.max(76, state.els.input.scrollHeight)) + 'px';
        });

        document.addEventListener('keydown', (e) => {
            if (e.altKey && (e.key === 'a' || e.key === 'A')) {
                e.preventDefault();
                if (state.open) closeDrawer();
                else openDrawer();
            } else if (e.key === 'Escape' && state.open) {
                closeDrawer();
            }
        });
    }

    function renderWelcome() {
        state.els.messages.innerHTML = `
            <div class="agent-welcome">
                <h4>欢迎使用内置 AI 投研助手</h4>
                <div>我已连接本系统行情、多策略信号（GMS/URT/SBBR/CSB/SMC/CUPB/VSB）、支撑阻力、每日复盘快照及内部策略文档：</div>
                <ul style="margin:6px 0 0 18px;padding:0;">
                    <li>个股多策略共振与冲突诊断</li>
                    <li>每日复盘观点草稿与五项硬门槛核查</li>
                    <li>跨策略最新信号查询与口径解释</li>
                </ul>
            </div>
        `;
    }

    function refreshContextUi() {
        const ctx = detectPageContext();
        const qps = getQuickPrompts(ctx);

        if (!state.ignoreContext) {
            const label = formatContextLabel(ctx);
            state.els.ctxBar.innerHTML = `
                <span class="agent-ctx-chip" title="自动携带当前页面上下文">
                    上下文：${escapeHtml(label)}
                    <button type="button" class="agent-ctx-close" id="agentCtxClose" title="本次不携带上下文">×</button>
                </span>
            `;
            const closeBtn = state.els.ctxBar.querySelector('#agentCtxClose');
            if (closeBtn) {
                closeBtn.addEventListener('click', () => {
                    state.ignoreContext = true;
                    refreshContextUi();
                });
            }
        } else {
            state.els.ctxBar.innerHTML = '';
        }

        state.els.quickPrompts.innerHTML = qps
            .map((q) => `<button type="button" class="agent-qp-btn">${escapeHtml(q)}</button>`)
            .join('');
        state.els.quickPrompts.querySelectorAll('.agent-qp-btn').forEach((btn) => {
            btn.addEventListener('click', () => {
                if (state.streaming) return;
                state.els.input.value = btn.textContent || '';
                sendMessage();
            });
        });
    }

    function appendUserMessage(content) {
        const el = document.createElement('div');
        el.className = 'agent-msg is-user';
        el.innerHTML = `<div class="agent-bubble">${escapeHtml(content)}</div>`;
        state.els.messages.appendChild(el);
        scrollToBottom();
    }

    function createAssistantMessageEl(messageId) {
        const el = document.createElement('div');
        el.className = 'agent-msg is-assistant';
        if (messageId) el.dataset.messageId = String(messageId);
        el.innerHTML = `
            <div class="agent-tool-trace"></div>
            <details class="agent-reasoning" style="display:none;"><summary>思考中…</summary><div class="agent-reasoning-body"></div></details>
            <div class="agent-cards"></div>
            <div class="agent-bubble"><span style="color:#94a3b8;">思考中…</span></div>
            <div class="agent-msg-meta">
                <span class="agent-meta-info"></span>
                <div class="agent-feedback-btns" style="display:none;">
                    <button type="button" class="agent-fb-btn" data-fb="1" title="有帮助">👍</button>
                    <button type="button" class="agent-fb-btn" data-fb="-1" title="需改进">👎</button>
                </div>
            </div>
        `;
        state.els.messages.appendChild(el);
        scrollToBottom();
        return el;
    }

    function renderCard(cardsContainer, card) {
        if (!cardsContainer || !card || typeof card !== 'object') return;
        const wrap = document.createElement('div');

        if (card.type === 'strategy_matrix' && card.data) {
            const rows = Array.isArray(card.data.rows) ? card.data.rows : [];
            const rowsHtml = rows
                .map((r) => {
                    const hitCls = r.has_signal ? 'agent-matrix-hit' : 'agent-matrix-miss';
                    const hitTxt = r.has_signal ? '● 有记录' : '○ 无';
                    const dt = r.date ? String(r.date).slice(0, 10) : '-';
                    const sc = r.score != null ? escapeHtml(r.score) : '-';
                    const st = r.status ? escapeHtml(r.status) : '-';
                    const link = r.trace_url
                        ? `<a class="agent-trace-link" href="${escapeHtml(r.trace_url)}" target="_blank" rel="noopener">追溯 →</a>`
                        : '-';
                    return `<tr>
                        <td><strong>${escapeHtml(r.strategy)}</strong></td>
                        <td class="${hitCls}">${hitTxt}</td>
                        <td>${escapeHtml(dt)}</td>
                        <td>${sc}</td>
                        <td>${st}</td>
                        <td>${link}</td>
                    </tr>`;
                })
                .join('');
            wrap.className = 'agent-card';
            wrap.innerHTML = `
                <div class="agent-card-header">
                    <span>${escapeHtml(card.title || '多策略信号矩阵')}</span>
                    <span class="agent-card-badge">${Number(card.data.hit_count || 0)} / ${Number(card.data.total_checked || rows.length)} 命中</span>
                </div>
                <div style="overflow-x:auto;">
                    <table class="agent-matrix-table">
                        <thead><tr><th>策略</th><th>状态</th><th>日期</th><th>评分</th><th>阶段</th><th>详情</th></tr></thead>
                        <tbody>${rowsHtml}</tbody>
                    </table>
                </div>
            `;
            cardsContainer.appendChild(wrap);
        } else if (card.type === 'action_confirm') {
            wrap.className = 'agent-card agent-confirm-card';
            const confirmed = card.status === 'confirmed';
            wrap.innerHTML = `
                <div class="agent-card-header">
                    <span>${escapeHtml(card.title || '待确认操作')}</span>
                    <span class="agent-card-badge">${confirmed ? '已执行' : '需确认'}</span>
                </div>
                <div class="agent-confirm-body">
                    <div>${escapeHtml(card.description || '')}</div>
                    ${card.reason ? `<div class="agent-confirm-reason">理由：${escapeHtml(card.reason)}</div>` : ''}
                    <div class="agent-confirm-actions">
                        ${
                            confirmed
                                ? '<span class="agent-confirm-result">✓ 已确认执行</span>'
                                : '<button type="button" class="agent-confirm-btn">确认执行</button><button type="button" class="agent-cancel-btn">取消</button>'
                        }
                    </div>
                </div>
            `;
            if (!confirmed) {
                const okBtn = wrap.querySelector('.agent-confirm-btn');
                const cancelBtn = wrap.querySelector('.agent-cancel-btn');
                const actionsEl = wrap.querySelector('.agent-confirm-actions');
                const badgeEl = wrap.querySelector('.agent-card-badge');

                cancelBtn.addEventListener('click', () => {
                    actionsEl.innerHTML = '<span style="font-size:12px;color:#64748b;">已取消</span>';
                    badgeEl.textContent = '已取消';
                });

                okBtn.addEventListener('click', async () => {
                    okBtn.disabled = true;
                    okBtn.textContent = '执行中…';
                    try {
                        const resp = await fetch(`${getApiBase()}/api/agent/actions/confirm`, {
                            method: 'POST',
                            headers: {
                                'Content-Type': 'application/json',
                                Authorization: `Bearer ${getToken()}`,
                            },
                            body: JSON.stringify({
                                action_type: card.action_type,
                                payload: card.payload || {},
                                conversation_id: state.conversationId || '',
                                card_id: card.card_id || '',
                            }),
                        });
                        const data = await resp.json();
                        if (!resp.ok) {
                            throw new Error(data.detail || `HTTP ${resp.status}`);
                        }
                        actionsEl.innerHTML = `<span class="agent-confirm-result">✓ ${escapeHtml(data.message || '操作已完成')}</span>`;
                        badgeEl.textContent = '已执行';
                    } catch (err) {
                        okBtn.disabled = false;
                        okBtn.textContent = '重试确认';
                        const errEl = document.createElement('span');
                        errEl.style.cssText = 'font-size:12px;color:#dc2626;';
                        errEl.textContent = err && err.message ? err.message : '执行失败';
                        actionsEl.appendChild(errEl);
                    }
                });
            }
            cardsContainer.appendChild(wrap);
        }
        scrollToBottom();
    }

    function bindFeedback(msgEl, messageId, currentFeedback) {
        const wrap = msgEl.querySelector('.agent-feedback-btns');
        if (!wrap || !messageId) return;
        wrap.style.display = 'flex';
        wrap.querySelectorAll('.agent-fb-btn').forEach((btn) => {
            const val = Number(btn.dataset.fb);
            if (currentFeedback === val) btn.classList.add('is-active');
            btn.onclick = async () => {
                try {
                    const resp = await fetch(`${getApiBase()}/api/agent/messages/${messageId}/feedback`, {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            Authorization: `Bearer ${getToken()}`,
                        },
                        body: JSON.stringify({ feedback: val }),
                    });
                    if (resp.ok) {
                        wrap.querySelectorAll('.agent-fb-btn').forEach((b) => b.classList.remove('is-active'));
                        btn.classList.add('is-active');
                    }
                } catch (_) {
                    // 忽略反馈网络错误
                }
            };
        });
    }

    function isNearBottom() {
        const el = state.els.messages;
        if (!el) return true;
        return el.scrollHeight - el.scrollTop - el.clientHeight <= 72;
    }

    function scrollToBottom(force) {
        if (force || isNearBottom()) {
            state.els.messages.scrollTop = state.els.messages.scrollHeight;
        }
    }

    function attachCopyButton(metaEl, getText) {
        if (!metaEl || metaEl.querySelector('.agent-copy-btn')) return;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'agent-mini-btn agent-copy-btn';
        btn.textContent = '复制';
        btn.addEventListener('click', async () => {
            const text = getText();
            if (!text) return;
            try {
                await navigator.clipboard.writeText(text);
                btn.textContent = '已复制';
                setTimeout(() => {
                    btn.textContent = '复制';
                }, 1500);
            } catch (_) {
                btn.textContent = '复制失败';
                setTimeout(() => {
                    btn.textContent = '复制';
                }, 1500);
            }
        });
        metaEl.appendChild(btn);
    }

    function attachRetryButton(bubbleEl, retryText) {
        if (!bubbleEl || !retryText || bubbleEl.querySelector('.agent-retry-btn')) return;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'agent-mini-btn agent-retry-btn';
        btn.textContent = '↻ 重试';
        btn.addEventListener('click', () => {
            if (state.streaming) return;
            state.els.input.value = retryText;
            sendMessage();
        });
        bubbleEl.appendChild(btn);
    }

    function setStreaming(flag) {
        state.streaming = flag;
        state.els.sendBtn.textContent = flag ? '停止' : '发送';
        state.els.sendBtn.classList.toggle('is-stop', flag);
    }

    function stopStreaming() {
        if (state.abortController) {
            state.abortController.abort();
            state.abortController = null;
        }
        setStreaming(false);
    }

    async function fetchStatus() {
        const token = getToken();
        if (!token) return;
        try {
            const resp = await fetch(`${getApiBase()}/api/agent/status`, {
                headers: { Authorization: `Bearer ${token}` },
            });
            if (resp.ok) {
                const data = await resp.json();
                if (data.model) {
                    state.model = data.model;
                    state.els.modelBadge.textContent = data.model;
                }
            }
        } catch (_) {
            // 静默
        }
    }

    async function toggleHistory() {
        state.historyOpen = !state.historyOpen;
        state.els.historyPanel.classList.toggle('is-open', state.historyOpen);
        if (state.historyOpen) {
            await loadConversations();
        }
    }

    async function loadConversations() {
        const token = getToken();
        if (!token) {
            state.els.historyPanel.innerHTML = '<div style="font-size:12px;color:#64748b;">请先登录后查看历史会话</div>';
            return;
        }
        state.els.historyPanel.innerHTML = '<div style="font-size:12px;color:#64748b;">加载中…</div>';
        try {
            const resp = await fetch(`${getApiBase()}/api/agent/conversations`, {
                headers: { Authorization: `Bearer ${token}` },
            });
            if (!resp.ok) {
                state.els.historyPanel.innerHTML = '<div style="font-size:12px;color:#dc2626;">加载历史失败</div>';
                return;
            }
            const items = await resp.json();
            if (!items.length) {
                state.els.historyPanel.innerHTML = '<div style="font-size:12px;color:#64748b;">暂无历史会话</div>';
                return;
            }
            state.els.historyPanel.innerHTML = items
                .map(
                    (it) => `
                    <div class="agent-history-item ${it.id === state.conversationId ? 'is-active' : ''}" data-id="${escapeHtml(it.id)}">
                        <span class="agent-history-title" title="${escapeHtml(it.title)}">${escapeHtml(it.title)}</span>
                        <button type="button" class="agent-history-del" data-del="${escapeHtml(it.id)}" title="删除">×</button>
                    </div>
                `
                )
                .join('');
            state.els.historyPanel.querySelectorAll('.agent-history-item').forEach((row) => {
                row.addEventListener('click', (e) => {
                    if (e.target && e.target.dataset && e.target.dataset.del) return;
                    loadConversationMessages(row.dataset.id);
                    state.historyOpen = false;
                    state.els.historyPanel.classList.remove('is-open');
                });
            });
            state.els.historyPanel.querySelectorAll('.agent-history-del').forEach((btn) => {
                btn.addEventListener('click', async (e) => {
                    e.stopPropagation();
                    const id = btn.dataset.del;
                    await fetch(`${getApiBase()}/api/agent/conversations/${id}`, {
                        method: 'DELETE',
                        headers: { Authorization: `Bearer ${token}` },
                    });
                    if (state.conversationId === id) startNewConversation();
                    await loadConversations();
                });
            });
        } catch (_) {
            state.els.historyPanel.innerHTML = '<div style="font-size:12px;color:#dc2626;">网络错误</div>';
        }
    }

    async function loadConversationMessages(convId) {
        const token = getToken();
        if (!token || !convId) return;
        if (state.streaming) stopStreaming();
        try {
            const resp = await fetch(`${getApiBase()}/api/agent/conversations/${convId}/messages`, {
                headers: { Authorization: `Bearer ${token}` },
            });
            if (!resp.ok) return;
            const msgs = await resp.json();
            persistConversationId(convId);
            state.els.messages.innerHTML = '';
            if (!msgs.length) {
                renderWelcome();
                return;
            }
            msgs.forEach((m) => {
                if (m.role === 'user') {
                    appendUserMessage(m.content);
                } else {
                    const el = createAssistantMessageEl(m.id);
                    const cardsEl = el.querySelector('.agent-cards');
                    if (Array.isArray(m.cards_json)) {
                        m.cards_json.forEach((c) => renderCard(cardsEl, c));
                    }
                    el.querySelector('.agent-bubble').innerHTML = renderMarkdown(m.content);
                    const meta = el.querySelector('.agent-meta-info');
                    if (meta && m.latency_ms) {
                        meta.textContent = `${(m.latency_ms / 1000).toFixed(1)}s`;
                    }
                    bindFeedback(el, m.id, m.feedback);
                }
            });
            scrollToBottom(true);
        } catch (_) {
            // 忽略
        }
    }

    function startNewConversation() {
        stopStreaming();
        persistConversationId(null);
        state.ignoreContext = false;
        refreshContextUi();
        renderWelcome();
    }

    async function sendMessage() {
        if (state.streaming) return;
        const text = (state.els.input.value || '').trim();
        if (!text) return;

        const token = getToken();
        if (!token) {
            appendUserMessage(text);
            const el = createAssistantMessageEl(null);
            el.querySelector('.agent-bubble').innerHTML = '<p>请先登录后再使用内置 AI 投研助手。</p>';
            return;
        }

        const welcome = state.els.messages.querySelector('.agent-welcome');
        if (welcome) welcome.remove();

        state.els.input.value = '';
        state.els.input.style.height = 'auto';
        appendUserMessage(text);
        scrollToBottom(true);

        const msgEl = createAssistantMessageEl(null);
        const traceEl = msgEl.querySelector('.agent-tool-trace');
        const reasoningEl = msgEl.querySelector('.agent-reasoning');
        const reasoningSummaryEl = reasoningEl ? reasoningEl.querySelector('summary') : null;
        const reasoningBodyEl = reasoningEl ? reasoningEl.querySelector('.agent-reasoning-body') : null;
        const cardsEl = msgEl.querySelector('.agent-cards');
        const bubbleEl = msgEl.querySelector('.agent-bubble');
        const metaEl = msgEl.querySelector('.agent-meta-info');

        let rawContent = '';
        let rawReasoning = '';
        let activeMessageId = null;
        let gotTerminalEvent = false;
        let renderRafId = null;
        const toolChips = {};

        const flushBubbleRender = () => {
            renderRafId = null;
            if (rawContent) {
                bubbleEl.innerHTML = renderMarkdown(rawContent);
                scrollToBottom(false);
            }
        };
        const scheduleBubbleRender = () => {
            if (renderRafId !== null) return;
            renderRafId = window.requestAnimationFrame(flushBubbleRender);
        };

        const controller = new AbortController();
        state.abortController = controller;
        setStreaming(true);

        try {
            const payload = {
                message: text,
                conversation_id: state.conversationId,
                page_context: state.ignoreContext ? null : detectPageContext(),
                thinking_mode: state.thinkingMode,
            };
            const resp = await fetch(`${getApiBase()}/api/agent/chat/stream`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    Accept: 'text/event-stream',
                    Authorization: `Bearer ${token}`,
                },
                body: JSON.stringify(payload),
                signal: controller.signal,
            });

            if (!resp.ok) {
                const errText = await resp.text();
                bubbleEl.innerHTML = `<p style="color:#dc2626;">请求失败（HTTP ${resp.status}）：${escapeHtml(errText.slice(0, 240))}</p>`;
                attachRetryButton(bubbleEl, text);
                return;
            }

            const reader = resp.body.getReader();
            const decoder = new TextDecoder('utf-8');
            let buffer = '';

            const handleBlock = (block) => {
                let evName = 'message';
                let dataStr = '';
                block.split('\n').forEach((line) => {
                    if (line.startsWith('event:')) evName = line.slice(6).trim();
                    else if (line.startsWith('data:')) dataStr += line.slice(5).trim();
                });
                if (!dataStr) return;
                let data;
                try {
                    data = JSON.parse(dataStr);
                } catch (_) {
                    return;
                }

                if (evName === 'meta') {
                    if (data.conversation_id) persistConversationId(data.conversation_id);
                    if (data.message_id) activeMessageId = data.message_id;
                    if (data.model) state.els.modelBadge.textContent = data.model;
                } else if (evName === 'reasoning') {
                    rawReasoning += data.content || '';
                    if (reasoningEl && reasoningSummaryEl && reasoningBodyEl) {
                        reasoningEl.style.display = 'block';
                        if (!rawContent) reasoningEl.open = true;
                        reasoningSummaryEl.textContent = `深度思考中（已生成 ${rawReasoning.length} 字）…`;
                        reasoningBodyEl.textContent = rawReasoning;
                        reasoningBodyEl.scrollTop = reasoningBodyEl.scrollHeight;
                    }
                    scrollToBottom(false);
                } else if (evName === 'tool_start') {
                    const chipKey = data.call_id || `${data.tool}_${Object.keys(toolChips).length}`;
                    const chip = document.createElement('span');
                    chip.className = 'agent-tool-chip';
                    chip.textContent = `⏳ ${data.label || data.tool}`;
                    traceEl.appendChild(chip);
                    toolChips[chipKey] = chip;
                    scrollToBottom(false);
                } else if (evName === 'tool_end') {
                    const chipKey = data.call_id || data.tool;
                    const chip = toolChips[chipKey];
                    if (chip) {
                        const ok = data.status === 'ok';
                        chip.classList.add(ok ? 'is-ok' : 'is-error');
                        chip.textContent = `${ok ? '✓' : '✕'} ${data.label || data.tool} (${data.duration_ms || 0}ms)`;
                    }
                    if (!rawContent) {
                        bubbleEl.innerHTML = '<span style="color:#94a3b8;">正在整理工具结果并生成回答…</span>';
                    }
                } else if (evName === 'card') {
                    renderCard(cardsEl, data);
                } else if (evName === 'delta') {
                    if (!rawContent && reasoningEl && reasoningSummaryEl && rawReasoning) {
                        reasoningSummaryEl.textContent = `查看思考过程（${rawReasoning.length} 字）`;
                        reasoningEl.open = false;
                    }
                    rawContent += data.content || '';
                    scheduleBubbleRender();
                } else if (evName === 'done') {
                    gotTerminalEvent = true;
                    if (renderRafId !== null) {
                        window.cancelAnimationFrame(renderRafId);
                        flushBubbleRender();
                    }
                    if (reasoningEl && reasoningSummaryEl && rawReasoning) {
                        reasoningSummaryEl.textContent = `查看思考过程（${rawReasoning.length} 字）`;
                        reasoningEl.open = false;
                    }
                    if (!rawContent) {
                        bubbleEl.innerHTML = '<p style="color:#64748b;">已完成。</p>';
                    }
                    const secs = data.latency_ms ? `${(data.latency_ms / 1000).toFixed(1)}s` : '';
                    const tok =
                        data.prompt_tokens || data.completion_tokens
                            ? ` · ${data.prompt_tokens || 0}+${data.completion_tokens || 0} tokens`
                            : '';
                    metaEl.textContent = `${secs}${tok}`;
                    if (rawContent) attachCopyButton(metaEl, () => rawContent);
                    bindFeedback(msgEl, activeMessageId || data.message_id, null);
                } else if (evName === 'error') {
                    gotTerminalEvent = true;
                    if (renderRafId !== null) {
                        window.cancelAnimationFrame(renderRafId);
                        flushBubbleRender();
                    }
                    bubbleEl.innerHTML += `<p style="color:#dc2626;">${escapeHtml(data.message || '调用出错')}</p>`;
                    attachRetryButton(bubbleEl, text);
                }
            };

            while (true) {
                const { value, done } = await reader.read();
                if (done) break;
                buffer += decoder.decode(value, { stream: true });
                let idx;
                while ((idx = buffer.indexOf('\n\n')) !== -1) {
                    const block = buffer.slice(0, idx);
                    buffer = buffer.slice(idx + 2);
                    handleBlock(block);
                }
            }
            if (buffer.trim()) handleBlock(buffer);
            if (!gotTerminalEvent) {
                if (renderRafId !== null) {
                    window.cancelAnimationFrame(renderRafId);
                    renderRafId = null;
                }
                if (reasoningEl && reasoningSummaryEl && rawReasoning) {
                    reasoningSummaryEl.textContent = `查看思考过程（${rawReasoning.length} 字）`;
                    reasoningEl.open = false;
                }
                const prefix = rawContent ? renderMarkdown(rawContent) : '';
                bubbleEl.innerHTML =
                    prefix + '<p style="color:#d97706;font-size:12px;">（连接意外中断，回答可能不完整，请重试）</p>';
                attachRetryButton(bubbleEl, text);
            }
        } catch (err) {
            if (renderRafId !== null) {
                window.cancelAnimationFrame(renderRafId);
                renderRafId = null;
            }
            if (err && err.name === 'AbortError') {
                bubbleEl.innerHTML = renderMarkdown(rawContent) + '<p style="color:#64748b;font-size:12px;">（已停止生成）</p>';
            } else {
                bubbleEl.innerHTML = `<p style="color:#dc2626;">连接异常：${escapeHtml(err && err.message ? err.message : String(err))}</p>`;
                attachRetryButton(bubbleEl, text);
            }
        } finally {
            state.abortController = null;
            setStreaming(false);
        }
    }

    function openDrawer() {
        if (!state.initialized) init();
        state.open = true;
        refreshContextUi();
        if (!state.restoredFromSession && !state.conversationId) {
            state.restoredFromSession = true;
            try {
                const savedId = sessionStorage.getItem(CONV_STORAGE_KEY);
                if (savedId && getToken()) {
                    loadConversationMessages(savedId);
                }
            } catch (_) {}
        }
        state.els.backdrop.classList.add('is-open');
        state.els.drawer.classList.add('is-open');
        setTimeout(() => state.els.input.focus(), 180);
    }

    function closeDrawer() {
        state.open = false;
        if (state.els.backdrop) state.els.backdrop.classList.remove('is-open');
        if (state.els.drawer) state.els.drawer.classList.remove('is-open');
    }

    function bindTriggers() {
        document.querySelectorAll('#agentTriggerBtn, #bn-agent').forEach((btn) => {
            if (btn.dataset.agentBound === '1') return;
            btn.dataset.agentBound = '1';
            btn.addEventListener('click', (e) => {
                e.preventDefault();
                if (state.open) closeDrawer();
                else openDrawer();
            });
        });
    }

    function init() {
        if (!state.initialized) {
            buildDom();
            renderWelcome();
            state.initialized = true;
            fetchStatus();
        }
        bindTriggers();
    }

    window.BuiltinAgent = {
        init,
        open: openDrawer,
        close: closeDrawer,
        bindTriggers,
    };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
