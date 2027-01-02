/* 独立全屏 AI 投研工作台控制器 */
(function () {
    'use strict';

    const state = {
        conversationId: null,
        conversations: [],
        messages: [],
        streaming: false,
        abortController: null,
    };

    const els = {};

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

    function renderMarkdown(md) {
        if (!md) return '';
        let text = escapeHtml(md);
        const codeBlocks = [];
        text = text.replace(/```[\w-]*\n([\s\S]*?)```/g, (_, code) => {
            const idx = codeBlocks.length;
            codeBlocks.push(`<pre><code>${code}</code></pre>`);
            return `\u0000CB${idx}\u0000`;
        });
        text = text.replace(
            /(^\|.+\|\n\|[\s:|-]+\|\n(?:\|.+\|\n?)+)/gm,
            (tableBlock) => {
                const lines = tableBlock.trim().split('\n');
                if (lines.length < 2) return tableBlock;
                const parseRow = (line) =>
                    line.replace(/^\||\|$/g, '').split('|').map((c) => c.trim());
                const headers = parseRow(lines[0]);
                const bodyRows = lines.slice(2).map(parseRow);
                let html = '<table><thead><tr>' + headers.map((h) => `<th>${h}</th>`).join('') + '</tr></thead><tbody>';
                bodyRows.forEach((r) => {
                    html += '<tr>' + r.map((c) => `<td>${c}</td>`).join('') + '</tr>';
                });
                return html + '</tbody></table>';
            }
        );
        text = text
            .replace(/`([^`]+)`/g, '<code>$1</code>')
            .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
            .replace(
                /\[([^\]]+)\]\(((?:https?:\/\/|(?:stock|analysis|board_detail|screening|index_detail|indicator_details)[^)\s]*\.html)[^)\s]*)\)/g,
                '<a href="$2" target="_blank" rel="noopener">$1</a>'
            );

        const out = [];
        let inUl = false;
        let inOl = false;
        const closeLists = () => {
            if (inUl) { out.push('</ul>'); inUl = false; }
            if (inOl) { out.push('</ol>'); inOl = false; }
        };
        text.split('\n').forEach((line) => {
            const t = line.trim();
            if (!t) { closeLists(); return; }
            if (/^<table|<pre|\u0000CB/.test(t)) { closeLists(); out.push(t); return; }
            if (/^-{3,}$/.test(t)) { closeLists(); out.push('<hr>'); return; }
            const h = t.match(/^(#{1,4})\s+(.+)$/);
            if (h) { closeLists(); out.push(`<h${Math.min(4, Math.max(2, h[1].length))}>${h[2]}</h${Math.min(4, Math.max(2, h[1].length))}>`); return; }
            const bq = t.match(/^&gt;\s*(.*)$/);
            if (bq) { closeLists(); out.push(`<blockquote>${bq[1]}</blockquote>`); return; }
            const li = t.match(/^[-*]\s+(.+)$/);
            if (li) {
                if (inOl) { out.push('</ol>'); inOl = false; }
                if (!inUl) { out.push('<ul>'); inUl = true; }
                out.push(`<li>${li[1]}</li>`);
                return;
            }
            const ol = t.match(/^\d+\.\s+(.+)$/);
            if (ol) {
                if (inUl) { out.push('</ul>'); inUl = false; }
                if (!inOl) { out.push('<ol>'); inOl = true; }
                out.push(`<li>${ol[1]}</li>`);
                return;
            }
            closeLists();
            out.push(`<p>${t}</p>`);
        });
        closeLists();
        let html = out.join('');
        codeBlocks.forEach((blk, idx) => { html = html.replace(`\u0000CB${idx}\u0000`, blk); });
        return html;
    }

    function renderWelcome() {
        els.messages.innerHTML = `
            <div class="agent-welcome" style="max-width:760px;">
                <h4>冰枫堂 · 全屏 AI 投研工作台</h4>
                <div>支持长篇复盘草稿生成、多策略信号矩阵溯源、板块龙头中军对比、今日人工执行清单以及一键导出 Markdown。点击上方模板按钮即可开始，或直接在下方输入问题。</div>
            </div>
        `;
    }

    function renderCard(container, card) {
        if (!container || !card || typeof card !== 'object') return;
        const wrap = document.createElement('div');
        if (card.type === 'strategy_matrix' && card.data) {
            const rows = Array.isArray(card.data.rows) ? card.data.rows : [];
            const rowsHtml = rows.map((r) => {
                const hitCls = r.has_signal ? 'agent-matrix-hit' : 'agent-matrix-miss';
                const dt = r.date ? String(r.date).slice(0, 10) : '-';
                const link = r.trace_url
                    ? `<a class="agent-trace-link" href="${escapeHtml(r.trace_url)}" target="_blank" rel="noopener">追溯 →</a>`
                    : '-';
                return `<tr>
                    <td><strong>${escapeHtml(r.strategy)}</strong></td>
                    <td class="${hitCls}">${r.has_signal ? '● 有记录' : '○ 无'}</td>
                    <td>${escapeHtml(dt)}</td>
                    <td>${r.score != null ? escapeHtml(r.score) : '-'}</td>
                    <td>${r.status ? escapeHtml(r.status) : '-'}</td>
                    <td>${link}</td>
                </tr>`;
            }).join('');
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
                </div>`;
            container.appendChild(wrap);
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
                        ${confirmed ? '<span class="agent-confirm-result">✓ 已确认执行</span>' : '<button type="button" class="agent-confirm-btn">确认执行</button><button type="button" class="agent-cancel-btn">取消</button>'}
                    </div>
                </div>`;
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
                            headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${getToken()}` },
                            body: JSON.stringify({
                                action_type: card.action_type,
                                payload: card.payload || {},
                                conversation_id: state.conversationId || '',
                                card_id: card.card_id || '',
                            }),
                        });
                        const data = await resp.json();
                        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
                        actionsEl.innerHTML = `<span class="agent-confirm-result">✓ ${escapeHtml(data.message || '已完成')}</span>`;
                        badgeEl.textContent = '已执行';
                    } catch (err) {
                        okBtn.disabled = false;
                        okBtn.textContent = '重试确认';
                    }
                });
            }
            container.appendChild(wrap);
        }
    }

    function isNearBottom() {
        if (!els.messages) return true;
        return els.messages.scrollHeight - els.messages.scrollTop - els.messages.clientHeight <= 72;
    }

    function scrollBottom(force) {
        if (force || isNearBottom()) {
            els.messages.scrollTop = els.messages.scrollHeight;
        }
    }

    function appendUser(content) {
        const el = document.createElement('div');
        el.className = 'agent-msg is-user';
        el.innerHTML = `<div class="agent-bubble">${escapeHtml(content)}</div>`;
        els.messages.appendChild(el);
        scrollBottom();
    }

    function createAssistantEl() {
        const el = document.createElement('div');
        el.className = 'agent-msg is-assistant';
        el.innerHTML = `
            <div class="agent-tool-trace"></div>
            <details class="agent-reasoning" style="display:none;"><summary>思考中…</summary><div class="agent-reasoning-body"></div></details>
            <div class="agent-cards"></div>
            <div class="agent-bubble"><span style="color:#94a3b8;">思考中…</span></div>
            <div class="agent-msg-meta"><span class="agent-meta-info"></span></div>`;
        els.messages.appendChild(el);
        scrollBottom();
        return el;
    }

    function renderConvList() {
        const kw = (els.search.value || '').trim().toLowerCase();
        const filtered = state.conversations.filter((c) =>
            !kw || String(c.title || '').toLowerCase().includes(kw)
        );
        if (!filtered.length) {
            els.convList.innerHTML = '<div class="agent-ws-empty">暂无匹配会话</div>';
            return;
        }
        els.convList.innerHTML = filtered
            .map(
                (it) => `
                <div class="agent-history-item ${it.id === state.conversationId ? 'is-active' : ''}" data-id="${escapeHtml(it.id)}">
                    <span class="agent-history-title" title="${escapeHtml(it.title)}">${escapeHtml(it.title)}</span>
                    <button type="button" class="agent-history-del" data-del="${escapeHtml(it.id)}" title="删除">×</button>
                </div>`
            )
            .join('');
        els.convList.querySelectorAll('.agent-history-item').forEach((row) => {
            row.addEventListener('click', (e) => {
                if (e.target && e.target.dataset && e.target.dataset.del) return;
                openConversation(row.dataset.id);
            });
        });
        els.convList.querySelectorAll('.agent-history-del').forEach((btn) => {
            btn.addEventListener('click', async (e) => {
                e.stopPropagation();
                const id = btn.dataset.del;
                await fetch(`${getApiBase()}/api/agent/conversations/${id}`, {
                    method: 'DELETE',
                    headers: { Authorization: `Bearer ${getToken()}` },
                });
                if (state.conversationId === id) newConversation();
                await loadConversations();
            });
        });
    }

    async function loadConversations() {
        const token = getToken();
        if (!token) {
            els.convList.innerHTML = '<div class="agent-ws-empty">请先登录</div>';
            return;
        }
        const resp = await fetch(`${getApiBase()}/api/agent/conversations?limit=50`, {
            headers: { Authorization: `Bearer ${token}` },
        });
        if (!resp.ok) return;
        state.conversations = await resp.json();
        renderConvList();
    }

    async function openConversation(id) {
        const token = getToken();
        if (!token || !id) return;
        const resp = await fetch(`${getApiBase()}/api/agent/conversations/${id}/messages`, {
            headers: { Authorization: `Bearer ${token}` },
        });
        if (!resp.ok) return;
        const msgs = await resp.json();
        state.conversationId = id;
        state.messages = msgs;
        const found = state.conversations.find((c) => c.id === id);
        els.title.textContent = found ? found.title : '投研对话';
        els.messages.innerHTML = '';
        if (!msgs.length) {
            renderWelcome();
        } else {
            msgs.forEach((m) => {
                if (m.role === 'user') {
                    appendUser(m.content);
                } else {
                    const el = createAssistantEl();
                    if (Array.isArray(m.cards_json)) {
                        const ce = el.querySelector('.agent-cards');
                        m.cards_json.forEach((c) => renderCard(ce, c));
                    }
                    el.querySelector('.agent-bubble').innerHTML = renderMarkdown(m.content);
                    if (m.latency_ms) {
                        el.querySelector('.agent-meta-info').textContent = `${(m.latency_ms / 1000).toFixed(1)}s`;
                    }
                }
            });
        }
        renderConvList();
        scrollBottom();
    }

    function newConversation() {
        if (state.abortController) state.abortController.abort();
        state.streaming = false;
        state.conversationId = null;
        state.messages = [];
        els.title.textContent = '新投研对话';
        els.sendBtn.textContent = '发送';
        els.sendBtn.classList.remove('is-stop');
        renderWelcome();
        renderConvList();
    }

    async function sendMessage(preset) {
        const text = (preset != null ? preset : els.input.value || '').trim();
        if (!text || state.streaming) return;
        const token = getToken();
        if (!token) {
            appendUser(text);
            const el = createAssistantEl();
            el.querySelector('.agent-bubble').innerHTML = '<p>请先登录后再使用 AI 投研工作台。</p>';
            return;
        }
        const welcome = els.messages.querySelector('.agent-welcome');
        if (welcome) welcome.remove();
        if (preset == null) els.input.value = '';

        appendUser(text);
        scrollBottom(true);
        state.messages.push({ role: 'user', content: text });
        const msgEl = createAssistantEl();
        const traceEl = msgEl.querySelector('.agent-tool-trace');
        const reasoningEl = msgEl.querySelector('.agent-reasoning');
        const reasoningSummaryEl = reasoningEl ? reasoningEl.querySelector('summary') : null;
        const reasoningBodyEl = reasoningEl ? reasoningEl.querySelector('.agent-reasoning-body') : null;
        const cardsEl = msgEl.querySelector('.agent-cards');
        const bubbleEl = msgEl.querySelector('.agent-bubble');
        const metaEl = msgEl.querySelector('.agent-meta-info');

        let rawContent = '';
        let rawReasoning = '';
        let gotTerminalEvent = false;
        let renderRafId = null;
        const toolChips = {};
        const flushRender = () => {
            renderRafId = null;
            if (rawContent) {
                bubbleEl.innerHTML = renderMarkdown(rawContent);
                scrollBottom(false);
            }
        };
        const scheduleRender = () => {
            if (renderRafId !== null) return;
            renderRafId = window.requestAnimationFrame(flushRender);
        };
        let savedThinking = null;
        try {
            const v = localStorage.getItem('agent_thinking_mode');
            if (v === 'enabled' || v === 'disabled') savedThinking = v;
        } catch (_) {}
        const controller = new AbortController();
        state.abortController = controller;
        state.streaming = true;
        els.sendBtn.textContent = '停止';
        els.sendBtn.classList.add('is-stop');

        try {
            const resp = await fetch(`${getApiBase()}/api/agent/chat/stream`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    Accept: 'text/event-stream',
                    Authorization: `Bearer ${token}`,
                },
                body: JSON.stringify({
                    message: text,
                    conversation_id: state.conversationId,
                    page_context: { page: 'agent.html', adj_type: 'qfq' },
                    thinking_mode: savedThinking,
                }),
                signal: controller.signal,
            });
            if (!resp.ok) {
                bubbleEl.innerHTML = `<p style="color:#dc2626;">请求失败（HTTP ${resp.status}）</p>`;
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
                try { data = JSON.parse(dataStr); } catch (_) { return; }
                if (evName === 'meta') {
                    if (data.conversation_id) state.conversationId = data.conversation_id;
                    if (data.model) els.modelBadge.textContent = data.model;
                } else if (evName === 'reasoning') {
                    rawReasoning += data.content || '';
                    if (reasoningEl && reasoningSummaryEl && reasoningBodyEl) {
                        reasoningEl.style.display = 'block';
                        if (!rawContent) reasoningEl.open = true;
                        reasoningSummaryEl.textContent = `深度思考中（已生成 ${rawReasoning.length} 字）…`;
                        reasoningBodyEl.textContent = rawReasoning;
                        reasoningBodyEl.scrollTop = reasoningBodyEl.scrollHeight;
                    }
                    scrollBottom();
                } else if (evName === 'tool_start') {
                    const chipKey = data.call_id || `${data.tool}_${Object.keys(toolChips).length}`;
                    const chip = document.createElement('span');
                    chip.className = 'agent-tool-chip';
                    chip.textContent = `⏳ ${data.label || data.tool}`;
                    traceEl.appendChild(chip);
                    toolChips[chipKey] = chip;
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
                    scheduleRender();
                } else if (evName === 'done') {
                    gotTerminalEvent = true;
                    if (renderRafId !== null) {
                        window.cancelAnimationFrame(renderRafId);
                        flushRender();
                    }
                    if (reasoningEl && reasoningSummaryEl && rawReasoning) {
                        reasoningSummaryEl.textContent = `查看思考过程（${rawReasoning.length} 字）`;
                        reasoningEl.open = false;
                    }
                    state.messages.push({ role: 'assistant', content: rawContent });
                    const secs = data.latency_ms ? `${(data.latency_ms / 1000).toFixed(1)}s` : '';
                    const tok = data.prompt_tokens || data.completion_tokens
                        ? ` · ${data.prompt_tokens || 0}+${data.completion_tokens || 0} tokens` : '';
                    metaEl.textContent = `${secs}${tok}`;
                    loadConversations();
                } else if (evName === 'error') {
                    gotTerminalEvent = true;
                    if (renderRafId !== null) {
                        window.cancelAnimationFrame(renderRafId);
                        flushRender();
                    }
                    bubbleEl.innerHTML += `<p style="color:#dc2626;">${escapeHtml(data.message || '调用出错')}</p>`;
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
                if (reasoningEl && reasoningSummaryEl && rawReasoning) {
                    reasoningSummaryEl.textContent = `查看思考过程（${rawReasoning.length} 字）`;
                    reasoningEl.open = false;
                }
                const prefix = rawContent ? renderMarkdown(rawContent) : '';
                bubbleEl.innerHTML =
                    prefix + '<p style="color:#d97706;font-size:12px;">（连接意外中断，回答可能不完整，请重试）</p>';
            }
        } catch (err) {
            if (err && err.name === 'AbortError') {
                bubbleEl.innerHTML = renderMarkdown(rawContent) + '<p style="color:#64748b;font-size:12px;">（已停止生成）</p>';
            } else {
                bubbleEl.innerHTML = `<p style="color:#dc2626;">连接异常：${escapeHtml(err && err.message ? err.message : String(err))}</p>`;
            }
        } finally {
            state.streaming = false;
            state.abortController = null;
            els.sendBtn.textContent = '发送';
            els.sendBtn.classList.remove('is-stop');
        }
    }

    function exportMarkdown() {
        if (!state.messages.length) return;
        const lines = [`# ${els.title.textContent || 'AI 投研对话'}\n`];
        state.messages.forEach((m) => {
            lines.push(m.role === 'user' ? `## 提问\n\n${m.content}\n` : `## AI 助手\n\n${m.content}\n`);
        });
        const blob = new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `${(els.title.textContent || 'agent_session').replace(/[\\/:*?"<>|]/g, '_')}.md`;
        a.click();
        URL.revokeObjectURL(url);
    }

    async function init() {
        els.convList = document.getElementById('wsConvList');
        els.search = document.getElementById('wsSearchInput');
        els.newBtn = document.getElementById('wsNewBtn');
        els.title = document.getElementById('wsTitle');
        els.modelBadge = document.getElementById('wsModelBadge');
        els.exportBtn = document.getElementById('wsExportBtn');
        els.messages = document.getElementById('wsMessages');
        els.input = document.getElementById('wsInput');
        els.sendBtn = document.getElementById('wsSendBtn');

        els.newBtn.addEventListener('click', newConversation);
        els.search.addEventListener('input', renderConvList);
        els.exportBtn.addEventListener('click', exportMarkdown);
        els.sendBtn.addEventListener('click', () => {
            if (state.streaming && state.abortController) state.abortController.abort();
            else sendMessage();
        });
        els.input.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                sendMessage();
            }
        });
        document.querySelectorAll('#wsTemplates .agent-qp-btn').forEach((btn) => {
            btn.addEventListener('click', () => sendMessage(btn.dataset.prompt || btn.textContent));
        });

        renderWelcome();
        await loadConversations();

        const params = new URLSearchParams(window.location.search || '');
        const convId = params.get('conversation_id');
        if (convId) await openConversation(convId);

        const token = getToken();
        if (token) {
            try {
                const resp = await fetch(`${getApiBase()}/api/agent/status`, {
                    headers: { Authorization: `Bearer ${token}` },
                });
                if (resp.ok) {
                    const data = await resp.json();
                    if (data.model) els.modelBadge.textContent = data.model;
                }
            } catch (_) {}
        }
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
})();
