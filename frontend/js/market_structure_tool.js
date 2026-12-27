/**
 * 波段与趋势结构（Market Structure）展示工具
 * 与个股分析 / PDF 同口径；轻量 SVG ZigZag 折线 + SMC 价区（OB/FVG），非完整 K 线叠加。
 */
const MarketStructureTool = {
    API_BASE_URL: typeof API_BASE_URL !== 'undefined' ? API_BASE_URL : '',

    esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    },

    adjustLabel(pa) {
        if (!pa) return '不复权';
        if (typeof pa === 'string') return pa === 'qfq' ? '前复权' : '不复权';
        const mode = pa.mode || pa.adjust || 'none';
        return mode === 'qfq' ? '前复权' : '不复权';
    },

    trendClass(trend) {
        if (trend === 'uptrend') return 'ms-trend--up';
        if (trend === 'downtrend') return 'ms-trend--down';
        if (trend === 'transition') return 'ms-trend--trans';
        if (trend === 'range') return 'ms-trend--range';
        return 'ms-trend--na';
    },

    /**
     * 与管理端 SMC 结构事件表一致：看涨红、看跌绿、结构位移未确认橙。
     */
    smcEventToneClass(ev) {
        if (!ev) return 'ms-smc-badge--neu';
        const key = String(ev.event_key || ev.smc_event_key || '').toLowerCase();
        if (key === 'structure_shift_unconfirmed') return 'ms-smc-badge--warn';
        const dir = String(ev.direction || '').toLowerCase();
        if (dir === 'bullish' || key.includes('bullish')) return 'ms-smc-badge--bull';
        if (dir === 'bearish' || key.includes('bearish')) return 'ms-smc-badge--bear';
        const t = String(ev.type || ev.smc_type || '').toLowerCase();
        if (t === 'choch') return 'ms-smc-badge--choch';
        if (t === 'bos') return 'ms-smc-badge--bos';
        return 'ms-smc-badge--neu';
    },

    smcEventBadge(ev) {
        if (!ev) return '';
        const t = String(ev.type || '').toUpperCase();
        const key = String(ev.event_key || '');
        const dirZh =
            ev.direction === 'bullish' ? '看涨' : ev.direction === 'bearish' ? '看跌' : '';
        const cls = `ms-smc-badge ${this.smcEventToneClass(ev)}`;
        // 与管理端「CHOCH · 看涨」标题口径一致；无方向时回退 event_key 中文
        let label = '';
        if (t && dirZh) label = `${t} · ${dirZh}`;
        else if (key) label = this.smcSourceLabel(key) || key;
        else label = t || 'SMC';
        return `<span class="${cls}">${this.esc(label)}</span>`;
    },

    statusCls(status) {
        const s = String(status || '');
        if (s === 'active' || s === 'open') return 'ms-st--bull';
        if (s === 'partial') return 'ms-trend--trans';
        if (s === 'mitigated' || s === 'filled') return 'ms-muted';
        return '';
    },

    smcSourceLabel(key) {
        const map = {
            structure_shift_unconfirmed: '结构位移未确认',
            choch_bullish: '看涨性质转换',
            choch_bearish: '看跌性质转换',
            bos_bullish: '看涨结构延续',
            bos_bearish: '看跌结构延续',
            choch: '性质转换',
            bos: '结构延续',
        };
        const k = String(key || '').trim();
        if (!k) return '';
        return map[k] || k;
    },

    smcStatusLabel(status, relevance) {
        const map = {
            active: '活跃',
            open: '未回补',
            partial: '部分回补',
            filled: '已回补',
            mitigated: '已缓解',
        };
        const raw = String(status || '').trim();
        let label = map[raw] || raw || '--';
        if (String(relevance || '') === 'remote') label += '·远离现价';
        return label;
    },

    /**
     * 关键事件文案：仅 smc_type=choch 称 CHOCH；bos 称 BOS；其余为轻量破位（非 CHOCH）。
     */
    _formatBosEventHtml(bos) {
        if (!bos) {
            return '<div class="ms-bos ms-muted">关键事件：近期未有效越过确认摆动高/低</div>';
        }
        const smcType = String(bos.smc_type || '').toLowerCase();
        const smcKey = String(bos.smc_event_key || '');
        const dirZh =
            bos.direction === 'bullish' ? '看涨' : bos.direction === 'bearish' ? '看跌' : '';
        let title;
        let note = '';
        if (smcType === 'choch') {
            title = dirZh ? `CHOCH · ${dirZh}` : `CHOCH${smcKey ? ' · ' + this.smcSourceLabel(smcKey) : ''}`;
        } else if (smcType === 'bos') {
            title = dirZh ? `BOS · ${dirZh}` : `BOS${smcKey ? ' · ' + this.smcSourceLabel(smcKey) : ''}`;
            note = '（趋势延续破位，非 CHOCH）';
        } else {
            title = bos.label || bos.type || '轻量破位';
            note = '（轻量破位 ≠ CHOCH；完整性质转换见上方 SMC 徽章）';
        }
        const tone = this.smcEventToneClass({
            type: smcType,
            event_key: smcKey,
            direction: bos.direction,
            smc_type: smcType,
            smc_event_key: smcKey,
        });
        const titleHtml = `<span class="ms-smc-badge ${tone}">${this.esc(title)}</span>`;
        return (
            `<div class="ms-bos"><strong>关键事件：</strong>${titleHtml}${this.esc(note)}` +
            `（位 ${bos.level != null ? Number(bos.level).toFixed(2) : '--'}` +
            `${bos.level_date ? ` @ ${this.esc(bos.level_date)}` : ''}；` +
            `收盘 ${bos.close != null ? Number(bos.close).toFixed(2) : '--'}）</div>`
        );
    },

    async fetchStructure(code, opts) {
        const o = opts || {};
        const params = new URLSearchParams();
        params.set('adjust', o.adjust || 'qfq');
        params.set('factor_source', o.factor_source || 'auto');
        params.set('lookback', String(o.lookback || 180));
        params.set('max_points', String(o.max_points || 12));
        if (o.asof) params.set('asof', o.asof);
        if (o.pattern_short_bias) params.set('pattern_short_bias', o.pattern_short_bias);
        if (o.use_realtime) params.set('use_realtime', 'true');
        const url = `${this.API_BASE_URL}/api/analysis/market-structure/${encodeURIComponent(code)}?${params}`;
        const fetchFn = typeof authFetch === 'function' ? authFetch : fetch;
        const fetchOpts = { credentials: 'include' };
        if (o.signal) fetchOpts.signal = o.signal;
        const resp = await fetchFn(url, fetchOpts);
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) {
            const detail = data.detail;
            let msg = data.message || data.error || `HTTP ${resp.status}`;
            if (typeof detail === 'string') msg = detail;
            else if (detail && detail.message) msg = detail.message;
            throw new Error(msg);
        }
        return data;
    },

    /** 简单 ZigZag 折线 SVG（价-时间示意，非蜡烛图）；可选 OB/FVG 价区 */
    buildZigzagSvg(points, opts) {
        const o = opts || {};
        const showPrice = o.showPrice !== false;
        const pts = (Array.isArray(points) ? points : []).filter(
            (p) => p && p.price != null && Number.isFinite(Number(p.price))
        );
        if (pts.length < 2) return '';
        const w = 520;
        const h = showPrice ? 188 : 156;
        const padX = 28;
        const padY = showPrice ? 28 : 18;
        const zones = Array.isArray(o.zones) ? o.zones : [];
        const kl = o.keyLevels || {};
        const prices = pts.map((p) => Number(p.price));
        zones.forEach((z) => {
            if (z && z.low != null) prices.push(Number(z.low));
            if (z && z.high != null) prices.push(Number(z.high));
        });
        ['nearest_support', 'nearest_resistance'].forEach((k) => {
            const v = kl[k];
            if (v != null && Number.isFinite(Number(v))) prices.push(Number(v));
        });
        if (o.lastEvent && o.lastEvent.level != null) {
            prices.push(Number(o.lastEvent.level));
        }
        const minP = Math.min(...prices);
        const maxP = Math.max(...prices);
        const span = maxP - minP || 1;
        const n = pts.length;
        const yOf = (price) =>
            padY + (1 - (Number(price) - minP) / span) * (h - padY * 2);
        const xy = pts.map((p, i) => {
            const x = padX + (i / Math.max(1, n - 1)) * (w - padX * 2);
            const y = yOf(p.price);
            return { x, y, p };
        });
        // 摆动点关键水平线 + 可选 KDE 近端支撑/阻力
        let pivotLines = '';
        if (o.showPivotLevels !== false) {
            const seen = new Set();
            pts.forEach((p) => {
                const px = Number(p.price);
                if (!Number.isFinite(px)) return;
                const key = px.toFixed(2);
                if (seen.has(key)) return;
                seen.add(key);
                const y = yOf(px);
                const col = p.kind === 'high' ? '#86efac' : '#fca5a5';
                pivotLines +=
                    `<line x1="${padX}" y1="${y.toFixed(1)}" x2="${(w - padX).toFixed(1)}" y2="${y.toFixed(1)}" ` +
                    `stroke="${col}" stroke-width="0.6" stroke-dasharray="2 3" opacity="0.55"/>`;
            });
        }
        ['nearest_support', 'nearest_resistance'].forEach((k) => {
            const v = kl[k];
            if (v == null || !Number.isFinite(Number(v))) return;
            const y = yOf(Number(v));
            const col = k === 'nearest_support' ? '#15803d' : '#b91c1c';
            const lab = k === 'nearest_support' ? '近端支撑' : '近端阻力';
            pivotLines +=
                `<line x1="${padX}" y1="${y.toFixed(1)}" x2="${(w - padX).toFixed(1)}" y2="${y.toFixed(1)}" ` +
                `stroke="${col}" stroke-width="1" stroke-dasharray="5 3" opacity="0.75"/>` +
                `<text x="${(w - padX - 2).toFixed(1)}" y="${(y - 2).toFixed(1)}" text-anchor="end" ` +
                `font-size="8" fill="${col}">${this.esc(lab)} ${Number(v).toFixed(2)}</text>`;
        });

        const zoneRects = zones
            .filter((z) => z && z.low != null && z.high != null)
            .map((z) => {
                const lo = Number(z.low);
                const hi = Number(z.high);
                const y1 = yOf(hi);
                const y2 = yOf(lo);
                const top = Math.min(y1, y2);
                const height = Math.max(2, Math.abs(y2 - y1));
                const bull = z.direction === 'bullish';
                const faded = z.status === 'mitigated' || z.status === 'filled';
                const fill = bull
                    ? faded
                        ? 'rgba(22,163,74,0.08)'
                        : 'rgba(22,163,74,0.18)'
                    : faded
                      ? 'rgba(220,38,38,0.08)'
                      : 'rgba(220,38,38,0.18)';
                const stroke = bull ? '#16a34a' : '#dc2626';
                const label = this.esc(z.label || (z.kind === 'fvg' ? 'FVG' : 'OB'));
                return (
                    `<rect x="${padX}" y="${top.toFixed(1)}" width="${(w - padX * 2).toFixed(1)}" ` +
                    `height="${height.toFixed(1)}" fill="${fill}" stroke="${stroke}" ` +
                    `stroke-width="0.8" stroke-dasharray="${z.kind === 'fvg' ? '3 2' : '0'}" opacity="${faded ? 0.55 : 0.9}"/>` +
                    `<text x="${(padX + 4).toFixed(1)}" y="${(top + 10).toFixed(1)}" ` +
                    `font-size="8" fill="${stroke}">${label}</text>`
                );
            })
            .join('');
        const poly = xy.map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(' ');
        const lastEv = o.lastEvent;
        let eventMark = '';
        if (lastEv && lastEv.level != null && Number.isFinite(Number(lastEv.level))) {
            const ey = yOf(lastEv.level);
            const et = String(lastEv.type || '').toUpperCase();
            eventMark =
                `<line x1="${padX}" y1="${ey.toFixed(1)}" x2="${(w - padX).toFixed(1)}" y2="${ey.toFixed(1)}" ` +
                `stroke="#7c3aed" stroke-width="1" stroke-dasharray="4 3"/>` +
                `<text x="${(w - padX - 4).toFixed(1)}" y="${(ey - 3).toFixed(1)}" text-anchor="end" ` +
                `font-size="8" fill="#7c3aed">${this.esc(et)}</text>`;
        }
        const dots = xy
            .map((c) => {
                const st = String(c.p.structure || '—');
                const fill =
                    st === 'HH' || st === 'HL'
                        ? '#16a34a'
                        : st === 'LH' || st === 'LL'
                          ? '#dc2626'
                          : '#64748b';
                const kind = String(c.p.kind || '');
                const above = kind !== 'low';
                const px = Number(c.p.price);
                const pxTxt = Number.isFinite(px) ? px.toFixed(2) : '';
                const labelMain = this.esc(st);
                const labelPrice = showPrice && pxTxt ? this.esc(pxTxt) : '';
                if (!labelPrice) {
                    const ty = above ? c.y - 7 : c.y + 12;
                    return (
                        `<circle cx="${c.x.toFixed(1)}" cy="${c.y.toFixed(1)}" r="3.5" fill="${fill}"/>` +
                        `<text x="${c.x.toFixed(1)}" y="${ty.toFixed(1)}" text-anchor="middle" ` +
                        `font-size="9" fill="#334155">${labelMain}</text>`
                    );
                }
                const y1 = above ? c.y - 18 : c.y + 12;
                const y2 = above ? c.y - 7 : c.y + 23;
                return (
                    `<circle cx="${c.x.toFixed(1)}" cy="${c.y.toFixed(1)}" r="3.5" fill="${fill}"/>` +
                    `<text x="${c.x.toFixed(1)}" y="${y1.toFixed(1)}" text-anchor="middle" ` +
                    `font-size="9" font-weight="600" fill="${fill}">${labelMain}</text>` +
                    `<text x="${c.x.toFixed(1)}" y="${y2.toFixed(1)}" text-anchor="middle" ` +
                    `font-size="8" fill="#475569">${labelPrice}</text>`
                );
            })
            .join('');
        return (
            `<svg class="ms-zigzag-svg" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" role="img" ` +
            `aria-label="ZigZag 波段折线与 SMC 价区">` +
            pivotLines +
            zoneRects +
            eventMark +
            `<polyline fill="none" stroke="#94a3b8" stroke-width="1.5" points="${poly}"/>` +
            dots +
            `</svg>`
        );
    },

    _smcZonesForSvg(smc) {
        if (!smc || typeof smc !== 'object') return [];
        const zones = [];
        (smc.order_blocks || [])
            .filter((b) => b && b.relevance !== 'remote')
            .slice(0, 4)
            .forEach((b) => {
                zones.push({
                    kind: 'ob',
                    direction: b.direction,
                    low: b.low,
                    high: b.high,
                    status: b.status,
                    label: `OB·${b.direction === 'bullish' ? '多' : '空'}·${b.status || ''}`,
                });
            });
        (smc.fvgs || [])
            .filter(
                (f) =>
                    f &&
                    f.relevance !== 'remote' &&
                    (f.status === 'open' || f.status === 'partial')
            )
            .slice(0, 3)
            .forEach((f) => {
                zones.push({
                    kind: 'fvg',
                    direction: f.direction,
                    low: f.low,
                    high: f.high,
                    status: f.status,
                    label: `FVG·${f.direction === 'bullish' ? '多' : '空'}`,
                });
            });
        return zones;
    },

    _isInactiveSmcStatus(status) {
        const s = String(status || '');
        return s === 'mitigated' || s === 'filled';
    },

    _isRemoteSmcZone(z) {
        return z && String(z.relevance || '') === 'remote';
    },

    _formatMergedHint(z) {
        const n = z && (z.merged_count || z.member_count);
        if (!n || Number(n) <= 1) return '';
        return ` · 合并×${Number(n)}`;
    },

    /** 近端活跃直接展示；remote / mitigated / filled 默认折叠 */
    _renderSmcTable(title, headHtml, items, rowFn) {
        if (!items.length) return '';
        const nearActive = items.filter(
            (x) => !this._isInactiveSmcStatus(x && x.status) && !this._isRemoteSmcZone(x)
        );
        const remote = items.filter(
            (x) => this._isRemoteSmcZone(x) && !this._isInactiveSmcStatus(x && x.status)
        );
        const inactive = items.filter((x) => this._isInactiveSmcStatus(x && x.status));
        const tableOf = (rows) =>
            `<table class="ms-points-table ms-smc-table"><thead><tr>${headHtml}</tr></thead><tbody>` +
            rows.map(rowFn).join('') +
            '</tbody></table>';
        let html = `<div class="ms-subtitle">${title}</div>`;
        if (nearActive.length) {
            html += tableOf(nearActive);
        } else {
            html += '<p class="ms-muted ms-smc-empty">暂无近端活跃记录</p>';
        }
        if (remote.length) {
            html +=
                `<details class="ms-smc-inactive">` +
                `<summary>远离现价（历史残余）${remote.length} 条</summary>` +
                tableOf(remote) +
                `</details>`;
        }
        if (inactive.length) {
            html +=
                `<details class="ms-smc-inactive">` +
                `<summary>已失效（mitigated / filled）${inactive.length} 条</summary>` +
                tableOf(inactive) +
                `</details>`;
        }
        return html;
    },

    _renderBiasHtml(smc) {
        if (!smc || !smc.structure_bias) return '';
        const code = String(smc.structure_bias);
        const label = smc.structure_bias_label || code;
        const note =
            smc.structure_bias_note ||
            '结构偏向由 HH/HL 趋势映射，单次 CHOCH/BOS 不会立刻改写。';
        const basis = smc.structure_bias_basis === 'hh_hl_trend' ? 'HH/HL 趋势' : '';
        return (
            `<span class="ms-smc-bias" title="${this.esc(note)}">` +
            `结构偏向 <strong>${this.esc(label)}</strong>` +
            `<span class="ms-muted">（${this.esc(code)}${basis ? ' · ' + basis : ''}）</span>` +
            `</span>` +
            `<p class="ms-muted ms-smc-bias-note">${this.esc(note)}</p>`
        );
    },

    _paTone(value) {
        const v = String(value || '');
        if (v === 'yes' || v === 'choch' || v === 'held' || v === 'found') return 'yes';
        if (v === 'bos' || v === 'unconfirmed' || v === 'waiting') return 'wait';
        return 'no';
    },

    renderPriceAction(smc) {
        const pa = smc && smc.price_action;
        const answers = pa && pa.answers;
        if (!answers) return '';
        const order = ['imbalance_after_sweep', 'structure_shift', 'retest', 'next_liquidity'];
        const items = order
            .map((key) => answers[key])
            .filter((row) => row && row.text);
        if (!items.length) return '';
        const rows = items
            .map((row) => {
                const tone = this._paTone(row.value);
                return (
                    `<li class="ms-pa-item">` +
                    `<span class="ms-pa-q">${this.esc(row.asked)}</span>` +
                    `<span class="ms-pa-a ms-pa-a--${tone}">${this.esc(row.text)}</span>` +
                    `</li>`
                );
            })
            .join('');
        return (
            `<div class="ms-pa">` +
            `<div class="ms-subtitle">事件链</div>` +
            `<ol class="ms-pa-list">${rows}</ol>` +
            `</div>`
        );
    },

    renderSmcSection(smc, sectionOpts) {
        const withEventsPanel = !(sectionOpts && sectionOpts.includeEventsPanel === false);
        const eventsPanel = withEventsPanel
            ? `<div class="ms-smc-events-panel" data-ms-smc-events="1"></div>`
            : '';
        if (!smc || !smc.ok) {
            return (
                `<div class="ms-smc ms-muted">SMC：样本不足或暂无结构事件</div>` +
                eventsPanel
            );
        }
        const last = smc.last_event;
        const badge = this.smcEventBadge(last);
        const summary = smc.summary ? `<p class="ms-summary">${this.esc(smc.summary)}</p>` : '';
        const obTable = this._renderSmcTable(
            '订单块 OB',
            '<th>方向</th><th>区间</th><th>状态</th><th>来源</th><th>日期</th>',
            smc.order_blocks || [],
            (b) =>
                `<tr><td>${b.direction === 'bullish' ? '看涨' : '看跌'}</td>` +
                `<td>${b.low != null ? Number(b.low).toFixed(2) : '--'} – ` +
                `${b.high != null ? Number(b.high).toFixed(2) : '--'}` +
                `${this.esc(this._formatMergedHint(b))}</td>` +
                `<td class="${this.statusCls(b.status)}">${this.esc(this.smcStatusLabel(b.status, b.relevance))}</td>` +
                `<td>${this.esc(this.smcSourceLabel(b.source_event || b.event_type) || '--')}</td>` +
                `<td>${this.esc(b.bar_date || '--')}</td></tr>`
        );
        const fvgTable = this._renderSmcTable(
            '公允价值缺口 FVG',
            '<th>方向</th><th>区间</th><th>状态</th><th>形成</th>',
            smc.fvgs || [],
            (f) =>
                `<tr><td>${f.direction === 'bullish' ? '看涨' : '看跌'}</td>` +
                `<td>${f.low != null ? Number(f.low).toFixed(2) : '--'} – ` +
                `${f.high != null ? Number(f.high).toFixed(2) : '--'}` +
                `${this.esc(this._formatMergedHint(f))}</td>` +
                `<td class="${this.statusCls(f.status)}">${this.esc(this.smcStatusLabel(f.status, f.relevance))}</td>` +
                `<td>${this.esc(f.end_date || f.start_date || '--')}</td></tr>`
        );
        const bias = this._renderBiasHtml(smc);
        const priceAction = this.renderPriceAction(smc);
        return (
            `<div class="ms-smc">` +
            `<div class="ms-subtitle ms-smc-event-title">` +
            `SMC 结构（CHOCH / BOS · OB · FVG） ` +
            `<span class="ms-smc-event-badge-slot">${badge}</span>` +
            `<span class="ms-smc-event-source ms-muted" data-ms-event-source></span>` +
            `</div>` +
            bias +
            priceAction +
            summary +
            obTable +
            fvgTable +
            `</div>` +
            eventsPanel
        );
    },

    dbRowToEventBadge(row) {
        if (!row) return null;
        return {
            type: row.event_type,
            direction: row.direction,
            event_key: row.event_key,
            event_key_label: row.event_key_label,
            level: row.level,
            bar_date: row.trade_date || row.bar_date,
        };
    },

    resolveMarketType(opts, payload) {
        const o = opts || {};
        if (o.market_type) return String(o.market_type).toUpperCase();
        const asset = String(o.assetType || (payload && payload.asset_type) || '').toLowerCase();
        if (asset === 'index' || asset === 'cn_idx') return 'CN_IDX';
        if (asset === 'industry_index' || asset === 'cn_ind') return 'CN_IND';
        if (asset === 'concept_index' || asset === 'cn_con') return 'CN_CON';
        if (asset === 'hk') return 'HK';
        return 'CN';
    },

    async fetchSymbolSmcEvents({ code, market_type, asof, days, period }) {
        const base = this.API_BASE_URL || '';
        const qs = new URLSearchParams({
            code: String(code || ''),
            market_type: String(market_type || 'CN'),
            days: String(days || 60),
            period: String(period || 'daily'),
        });
        if (asof) qs.set('asof', String(asof).slice(0, 10));
        const url = `${base}/api/analysis/smc-events?${qs.toString()}`;
        const fetcher = typeof smartFetch === 'function' ? smartFetch : fetch;
        const res = await fetcher(url, { method: 'GET' });
        const body = await res.json().catch(() => ({}));
        if (!res.ok || !body.success) {
            throw new Error((body && (body.detail || body.message)) || `加载失败 HTTP ${res.status}`);
        }
        return body.data || {};
    },

    async recomputeSymbolSmcEvents(payload) {
        const base = this.API_BASE_URL || '';
        const url = `${base}/api/analysis/smc-events/recompute`;
        const fetcher = typeof smartFetch === 'function' ? smartFetch : fetch;
        const res = await fetcher(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload || {}),
        });
        const body = await res.json().catch(() => ({}));
        if (!res.ok || !body.success) {
            const detail = body && (body.detail || body.message);
            throw new Error(detail || `补算失败 HTTP ${res.status}`);
        }
        return body.data || {};
    },

    _formatNearestZone(count, direction, low, high) {
        const n = Number(count || 0);
        if (!n) return '<span class="ms-muted">--</span>';
        const dir = direction === 'bullish' ? '看涨' : direction === 'bearish' ? '看跌' : '';
        const hasRange = low != null && low !== '' && high != null && high !== '';
        const range = hasRange
            ? `${dir ? dir + ' ' : ''}[${Number(low).toFixed(2)}–${Number(high).toFixed(2)}]`
            : '';
        return `${n} 个${range ? ' ' + this.esc(range) : ''}`;
    },

    _renderSmcHistoryRows(history, emptyText) {
        const rows = Array.isArray(history) ? history : [];
        if (!rows.length) {
            return (
                '<p class="ms-muted ms-smc-empty">' +
                this.esc(emptyText || '暂无落库事件，可点下方补算') +
                '</p>'
            );
        }
        let html =
            '<table class="ms-points-table ms-smc-table ms-smc-history-table"><thead><tr>' +
            '<th>日期</th><th>事件</th><th>位价</th><th>超越%</th><th>趋势</th><th>偏向</th>' +
            '<th>活跃 OB</th><th>未补 FVG</th>' +
            '</tr></thead><tbody>';
        rows.forEach((row) => {
            const ev = this.dbRowToEventBadge(row);
            const badge = this.smcEventBadge(ev);
            const excess =
                row.excess_pct != null && row.excess_pct !== ''
                    ? Number(row.excess_pct).toFixed(2)
                    : '--';
            html +=
                `<tr>` +
                `<td>${this.esc(row.trade_date || '--')}</td>` +
                `<td>${badge}</td>` +
                `<td>${row.level != null ? Number(row.level).toFixed(2) : '--'}</td>` +
                `<td>${excess}</td>` +
                `<td>${this.esc(row.trend_label || row.trend || '--')}</td>` +
                `<td>${this.esc(row.structure_bias_label || row.structure_bias || '--')}</td>` +
                `<td>${this._formatNearestZone(row.active_ob_count, row.nearest_ob_direction, row.nearest_ob_low, row.nearest_ob_high)}</td>` +
                `<td>${this._formatNearestZone(row.open_fvg_count, row.nearest_fvg_direction, row.nearest_fvg_low, row.nearest_fvg_high)}</td>` +
                `</tr>`;
        });
        html += '</tbody></table>';
        return html;
    },

    applyAsofEventSource(host, { asofEvent, liveLastEvent }) {
        if (!host) return;
        const slot = host.querySelector('.ms-smc-event-badge-slot');
        const srcEl = host.querySelector('[data-ms-event-source]');
        if (asofEvent) {
            if (slot) slot.innerHTML = this.smcEventBadge(this.dbRowToEventBadge(asofEvent));
            if (srcEl) srcEl.textContent = ' · 事件来源：已落库';
        } else if (liveLastEvent) {
            if (srcEl) srcEl.textContent = ' · 事件来源：现算（未落库）';
        } else if (srcEl) {
            srcEl.textContent = ' · 事件来源：无（库无 / 现算无）';
        }
    },

    bindSmcStoredEvents(host, ctx) {
        if (!host || !ctx || !ctx.code) return;
        const panel = host.querySelector('[data-ms-smc-events]');
        if (!panel) return;
        const marketType = ctx.market_type || 'CN';
        const asof = ctx.asof || '';
        const liveLastEvent = ctx.liveLastEvent || null;
        const liveWeeklyLastEvent =
            ctx.liveWeeklyLastEvent ||
            (ctx.weeklySmc && ctx.weeklySmc.last_event) ||
            null;
        const normalizePeriod = (raw) => {
            const p = String(raw || 'daily').toLowerCase();
            if (p === 'weekly' || p === 'monthly') return p;
            return 'daily';
        };
        let period = normalizePeriod(ctx.period);
        const periodUnit = (prd) => (prd === 'weekly' ? '周' : prd === 'monthly' ? '月' : '日');
        const periodLabelZh = (prd) => (prd === 'weekly' ? '周线' : prd === 'monthly' ? '月线' : '日线');
        const daysFor = (prd) => {
            if (ctx.days != null) return ctx.days;
            if (prd === 'weekly') return 26;
            if (prd === 'monthly') return 24;
            return 60;
        };

        const renderToolbar = () => {
            const days = daysFor(period);
            const unit = periodUnit(period);
            const periodHost = panel.querySelector('[data-ms-smc-period-panel]');
            if (!periodHost) return;
            periodHost.innerHTML =
                `<div class="ms-smc-events-toolbar">` +
                `<div class="ms-subtitle">SMC 事件记录</div>` +
                `<div class="ms-smc-period-tabs">` +
                `<button type="button" class="ms-btn ${period === 'daily' ? 'ms-btn--primary' : ''}" data-ms-smc-period="daily">日线</button>` +
                `<button type="button" class="ms-btn ${period === 'weekly' ? 'ms-btn--primary' : ''}" data-ms-smc-period="weekly">周线</button>` +
                `</div>` +
                `<div class="ms-smc-events-actions">` +
                `<button type="button" class="ms-btn ms-btn--primary" data-ms-smc-recompute="days">补算近 ${days} ${unit}</button>` +
                `<button type="button" class="ms-btn" data-ms-smc-recompute="today">仅补当${unit}</button>` +
                `</div>` +
                `<p class="ms-muted ms-smc-events-status" data-ms-smc-status>加载中…</p>` +
                `</div>` +
                `<div class="ms-smc-events-history" data-ms-smc-history></div>`;
        };

        const ensureShell = () => {
            if (panel.querySelector('[data-ms-smc-period-panel]')) return;
            panel.innerHTML =
                `<div data-ms-smc-period-panel></div>` +
                `<div class="ms-smc-monthly-block">` +
                `<div class="ms-subtitle">月线 SMC 事件</div>` +
                `<p class="ms-muted ms-smc-events-status" data-ms-smc-monthly-status>加载中…</p>` +
                `<div data-ms-smc-monthly-history></div>` +
                `<div class="ms-smc-events-actions">` +
                `<button type="button" class="ms-btn ms-btn--primary" data-ms-smc-monthly-recompute="days">补算近 24 月</button>` +
                `<button type="button" class="ms-btn" data-ms-smc-monthly-recompute="today">仅补当月</button>` +
                `</div>` +
                `</div>`;
        };

        const bindActions = () => {
            panel.querySelectorAll('[data-ms-smc-period]').forEach((btn) => {
                btn.addEventListener('click', () => {
                    const next = normalizePeriod(btn.getAttribute('data-ms-smc-period') || 'daily');
                    if (next === period) return;
                    period = next;
                    renderToolbar();
                    bindActions();
                    load();
                });
            });
            panel.querySelectorAll('[data-ms-smc-recompute]').forEach((btn) => {
                btn.addEventListener('click', () => {
                    const mode = btn.getAttribute('data-ms-smc-recompute') || 'days';
                    runRecompute(mode);
                });
            });
        };

        const statusEl = () => panel.querySelector('[data-ms-smc-status]');
        const histEl = () => panel.querySelector('[data-ms-smc-history]');
        const setStatus = (msg) => {
            const el = statusEl();
            if (el) el.textContent = msg || '';
        };
        const activeLiveEvent = () =>
            period === 'weekly' ? liveWeeklyLastEvent : liveLastEvent;

        const load = async () => {
            const days = daysFor(period);
            setStatus(`加载${periodLabelZh(period)}落库事件…`);
            try {
                const data = await this.fetchSymbolSmcEvents({
                    code: ctx.code,
                    market_type: marketType,
                    asof,
                    days,
                    period,
                });
                this.applyAsofEventSource(host, {
                    asofEvent: data.asof_event,
                    liveLastEvent: activeLiveEvent(),
                });
                const he = histEl();
                if (he) he.innerHTML = this._renderSmcHistoryRows(data.history || []);
                const n = (data.history && data.history.length) || 0;
                setStatus(
                    data.asof_source === 'db'
                        ? `已落库 ${n} 条（含基准日事件）`
                        : `已落库 ${n} 条；基准日无库记录，事件徽章用现算`
                );
            } catch (e) {
                setStatus(`加载失败：${e && e.message ? e.message : e}`);
                const he = histEl();
                if (he) he.innerHTML = '';
                this.applyAsofEventSource(host, {
                    asofEvent: null,
                    liveLastEvent: activeLiveEvent(),
                });
            }
        };

        const loadMonthly = async () => {
            const monthlyDays = 24;
            const status = panel.querySelector('[data-ms-smc-monthly-status]');
            const hist = panel.querySelector('[data-ms-smc-monthly-history]');
            if (status) status.textContent = '加载月线落库事件…';
            try {
                const data = await this.fetchSymbolSmcEvents({
                    code: ctx.code,
                    market_type: marketType,
                    asof,
                    days: monthlyDays,
                    period: 'monthly',
                });
                const rows = data.history || [];
                if (hist) {
                    hist.innerHTML = this._renderSmcHistoryRows(
                        rows,
                        '暂无月线落库事件，可点下方补算'
                    );
                }
                if (status) {
                    status.textContent = rows.length
                        ? `月线已落库 ${rows.length} 条（月末交易日）`
                        : '月线尚无落库事件';
                }
            } catch (e) {
                if (status) status.textContent = `月线加载失败：${e && e.message ? e.message : e}`;
                if (hist) hist.innerHTML = '';
            }
        };

        const runMonthlyRecompute = async (mode) => {
            const monthlyDays = 24;
            const status = panel.querySelector('[data-ms-smc-monthly-status]');
            const btns = panel.querySelectorAll('[data-ms-smc-monthly-recompute]');
            btns.forEach((b) => {
                b.disabled = true;
            });
            if (status) {
                status.textContent = mode === 'today' ? '正在补算当月…' : '正在补算近 24 月…';
            }
            try {
                const out = await this.recomputeSymbolSmcEvents({
                    code: ctx.code,
                    market_type: marketType,
                    mode,
                    days: monthlyDays,
                    trade_date: asof || undefined,
                    period: 'monthly',
                });
                const saved = out.saved != null ? out.saved : '--';
                const hits = out.hit_count != null ? out.hit_count : '--';
                if (status) status.textContent = `月线补算完成：命中 ${hits}，写入 ${saved}。正在刷新…`;
                await loadMonthly();
            } catch (e) {
                if (status) status.textContent = `月线补算失败：${e && e.message ? e.message : e}`;
            } finally {
                btns.forEach((b) => {
                    b.disabled = false;
                });
            }
        };

        const runRecompute = async (mode) => {
            const days = daysFor(period);
            const unit = periodUnit(period);
            const btns = panel.querySelectorAll('[data-ms-smc-recompute], [data-ms-smc-period]');
            btns.forEach((b) => {
                b.disabled = true;
            });
            setStatus(mode === 'today' ? `正在补算当${unit}…` : `正在补算近 ${days} ${unit}…`);
            try {
                const out = await this.recomputeSymbolSmcEvents({
                    code: ctx.code,
                    market_type: marketType,
                    mode,
                    days,
                    trade_date: asof || undefined,
                    period,
                });
                const saved = out.saved != null ? out.saved : '--';
                const hits = out.hit_count != null ? out.hit_count : '--';
                setStatus(`补算完成：命中 ${hits}，写入 ${saved}。正在刷新…`);
                await load();
            } catch (e) {
                setStatus(`补算失败：${e && e.message ? e.message : e}`);
            } finally {
                btns.forEach((b) => {
                    b.disabled = false;
                });
            }
        };

        ensureShell();
        panel.querySelectorAll('[data-ms-smc-monthly-recompute]').forEach((btn) => {
            btn.addEventListener('click', () => {
                const mode = btn.getAttribute('data-ms-smc-monthly-recompute') || 'days';
                runMonthlyRecompute(mode);
            });
        });
        renderToolbar();
        bindActions();
        load();
        loadMonthly();
    },

    renderEmbedded(host, payload, opts) {
        if (!host) return;
        const o = opts || {};
        const ms = (payload && payload.market_structure) || payload || {};
        const code = (payload && payload.code) || o.code || '';
        const name = (payload && payload.name) || o.name || '';
        const asof = (payload && payload.asof) || ms.asof || '';
        const pa = (payload && payload.price_adjust) || o.price_adjust;
        const points = ms.points || ms.zigzag || [];
        const trend = ms.trend || 'insufficient';
        const trendLabel = ms.trend_label || trend;
        const bos = ms.last_bos_like;
        const contrast = ms.pattern_contrast || o.pattern_contrast || null;
        const summary = ms.summary || '';

        let table = '';
        if (points.length) {
            table =
                '<table class="ms-points-table"><thead><tr>' +
                '<th>日期</th><th>类型</th><th>价格</th><th>标注</th>' +
                '</tr></thead><tbody>';
            points.forEach((p) => {
                const kind = p.kind === 'high' ? '高点' : p.kind === 'low' ? '低点' : '--';
                const st = p.structure || '—';
                const stCls =
                    st === 'HH' || st === 'HL'
                        ? 'ms-st--bull'
                        : st === 'LH' || st === 'LL'
                          ? 'ms-st--bear'
                          : '';
                table +=
                    `<tr><td>${this.esc(p.date || '--')}</td>` +
                    `<td>${kind}</td>` +
                    `<td>${p.price != null ? Number(p.price).toFixed(2) : '--'}</td>` +
                    `<td class="${stCls}">${this.esc(st)}</td></tr>`;
            });
            table += '</tbody></table>';
        } else {
            table = '<p class="ms-empty">暂无摆动点</p>';
        }

        const bosHtml = this._formatBosEventHtml(bos);

        const contrastHtml = contrast
            ? `<div class="ms-contrast ms-contrast--elevated"><strong>形态对照：</strong>${this.esc(contrast)}</div>`
            : '';

        const weekly = (payload && payload.weekly) || o.weekly || null;
        const weeklyTrend = weekly && weekly.trend ? weekly.trend : null;
        const weeklyLabel = (weekly && weekly.trend_label) || weeklyTrend || '';
        const monthly = (payload && payload.monthly) || o.monthly || null;
        const monthlyTrend = monthly && monthly.trend ? monthly.trend : null;
        const monthlyLabel = (monthly && monthly.trend_label) || monthlyTrend || '';
        const caution =
            (payload && payload.counter_trend_note) ||
            (ms && ms.counter_trend_note) ||
            (weekly && weekly.counter_trend_note) ||
            o.counter_trend_note ||
            null;
        const dualTrendHtml =
            `<div class="ms-dual-trend">` +
            `<span class="ms-period-tag">日线</span>` +
            `<span class="ms-trend-badge ${this.trendClass(trend)}">${this.esc(trendLabel)}</span>` +
            (weeklyTrend
                ? `<span class="ms-period-tag">周线</span>` +
                  `<span class="ms-trend-badge ${this.trendClass(weeklyTrend)}">${this.esc(weeklyLabel)}</span>`
                : '<span class="ms-muted">周线：样本不足</span>') +
            (monthlyTrend
                ? `<span class="ms-period-tag">月线</span>` +
                  `<span class="ms-trend-badge ${this.trendClass(monthlyTrend)}">${this.esc(monthlyLabel)}</span>`
                : '') +
            `</div>`;
        const cautionHtml = caution
            ? `<div class="ms-caution ms-caution--elevated" role="alert">` +
              `<strong>日周冲突：</strong>${this.esc(caution)}` +
              ` <span class="ms-muted">（并列提示，不否决策略正式买点）</span></div>`
            : '';

        const smc = ms.smc || null;
        const keyLevels = o.keyLevels || null;
        const marketType = this.resolveMarketType(o, payload);
        const assetLabel =
            o.assetLabel ||
            (marketType === 'CN_IDX'
                ? '指数'
                : marketType === 'CN_IND'
                  ? '行业板块'
                  : marketType === 'CN_CON'
                    ? '概念板块'
                    : marketType === 'HK'
                      ? '港股'
                      : '个股');
        const svg = this.buildZigzagSvg(points, {
            zones: this._smcZonesForSvg(smc),
            lastEvent: smc && smc.last_event ? smc.last_event : null,
            showPivotLevels: true,
            keyLevels,
        });
        const smcHtml = this.renderSmcSection(smc);
        const analysis = ms.trend_analysis || null;
        let analysisHtml = '';
        if (analysis && (analysis.paragraphs || analysis.text)) {
            const paras = Array.isArray(analysis.paragraphs) && analysis.paragraphs.length
                ? analysis.paragraphs
                : String(analysis.text || '').split('\n').filter(Boolean);
            analysisHtml =
                '<div class="ms-analysis">' +
                '<div class="ms-subtitle">趋势分析说明</div>' +
                '<ul class="ms-analysis-list">' +
                paras.map((p) => `<li>${this.esc(p)}</li>`).join('') +
                '</ul></div>';
        }

        let weeklyBlock = '';
        if (weekly && weekly.ok) {
            const wPts = weekly.points || weekly.zigzag || [];
            const wSmc = weekly.smc || null;
            const wSvg = this.buildZigzagSvg(wPts, {
                zones: this._smcZonesForSvg(wSmc),
                lastEvent: wSmc && wSmc.last_event ? wSmc.last_event : null,
            });
            weeklyBlock =
                `<details class="ms-weekly-details" open>` +
                `<summary>周线摆动明细（${this.esc(weeklyLabel || weeklyTrend || '--')}）</summary>` +
                `<div class="ms-weekly-body">` +
                (weekly.summary ? `<p class="ms-summary">${this.esc(weekly.summary)}</p>` : '') +
                (weekly.pattern_contrast
                    ? `<div class="ms-contrast">${this.esc(weekly.pattern_contrast)}</div>`
                    : '') +
                (wSvg
                    ? `<div class="ms-zigzag-wrap">${wSvg}<p class="ms-muted ms-chart-hint">周线示意折线（含 SMC 价区，结构标注旁为对应价格）</p></div>`
                    : '') +
                this.renderSmcSection(wSmc, { includeEventsPanel: false }) +
                `</div></details>`;
        }

        let monthlyBlock = '';
        if (monthly && monthly.ok) {
            const mPts = monthly.points || monthly.zigzag || [];
            const mSmc = monthly.smc || null;
            const mSvg = this.buildZigzagSvg(mPts, {
                zones: this._smcZonesForSvg(mSmc),
                lastEvent: mSmc && mSmc.last_event ? mSmc.last_event : null,
            });
            const cmeText = monthly.closed_month_end
                ? ` · 已收盘月 ${monthly.closed_month_end}`
                : '';
            let hitHtml = '';
            const hit = monthly.bullish_zone_hit;
            if (hit && ((hit.obs && hit.obs.length) || (hit.fvgs && hit.fvgs.length))) {
                const parts = [];
                if (hit.obs && hit.obs.length) {
                    const topOb = hit.obs[0];
                    const statusTxt =
                        topOb.relation === 'inside'
                            ? `已进入（深度 ${Number(topOb.depth_pct || 0).toFixed(1)}%）`
                            : `距上沿 +${Number(topOb.dist_pct || 0).toFixed(2)}%`;
                    parts.push(
                        `看涨 OB [${Number(topOb.low).toFixed(2)}–${Number(topOb.high).toFixed(2)}] ${statusTxt}`
                    );
                }
                if (hit.fvgs && hit.fvgs.length) {
                    const topFvg = hit.fvgs[0];
                    const statusTxt =
                        topFvg.relation === 'inside'
                            ? `已进入（深度 ${Number(topFvg.depth_pct || 0).toFixed(1)}%）`
                            : `距上沿 +${Number(topFvg.dist_pct || 0).toFixed(2)}%`;
                    parts.push(
                        `看涨 FVG [${Number(topFvg.low).toFixed(2)}–${Number(topFvg.high).toFixed(2)}] ${statusTxt}`
                    );
                }
                const overlapTag = hit.overlap ? '（OB+FVG 区间重叠）' : '';
                hitHtml =
                    `<div class="ms-contrast ms-contrast--elevated">` +
                    `<strong>当前价区提示（现价 ${Number(hit.last_close).toFixed(2)}）${this.esc(overlapTag)}：</strong>` +
                    `${this.esc(parts.join('；'))}` +
                    `</div>`;
            }
            monthlyBlock =
                `<details class="ms-weekly-details" open>` +
                `<summary>月线摆动明细（${this.esc(monthlyLabel || monthlyTrend || '--')}${this.esc(cmeText)}）</summary>` +
                `<div class="ms-weekly-body">` +
                hitHtml +
                (monthly.summary ? `<p class="ms-summary">${this.esc(monthly.summary)}</p>` : '') +
                (monthly.pattern_contrast
                    ? `<div class="ms-contrast">${this.esc(monthly.pattern_contrast)}</div>`
                    : '') +
                (mSvg
                    ? `<div class="ms-zigzag-wrap">${mSvg}<p class="ms-muted ms-chart-hint">月线示意折线（基于已收盘月 K，含当前有效 OB/FVG 价区，与月线观察页同口径）</p></div>`
                    : '') +
                this.renderSmcSection(mSmc, { includeEventsPanel: false }) +
                `</div></details>`;
        }

        host.innerHTML =
            `<div class="ms-result-wrap">` +
            `<div class="ms-meta">${this.esc(assetLabel)} ${this.esc(code)} ${this.esc(name)} · 基准日 ${this.esc(asof || '--')}` +
            ` · ${this.esc(this.adjustLabel(pa))} · ZigZag 分形 · SMC</div>` +
            cautionHtml +
            dualTrendHtml +
            `<div class="ms-trend-row">` +
            `<span class="ms-summary">${this.esc(summary)}</span>` +
            `</div>` +
            contrastHtml +
            bosHtml +
            (svg
                ? `<div class="ms-zigzag-wrap">${svg}<p class="ms-muted ms-chart-hint">示意折线（摆动点连线 + OB/FVG 价区），非完整 K 线叠加</p></div>`
                : '') +
            smcHtml +
            analysisHtml +
            weeklyBlock +
            monthlyBlock +
            `<details class="ms-weekly-details ms-daily-points-details">` +
            `<summary>近端摆动点（HH/HL/LH/LL）·日线</summary>` +
            `<div class="ms-daily-points-body">${table}</div>` +
            `</details>` +
            `<p class="ms-disclaimer">规则模板，非投资建议；SMC 与形态短期三态并列，不互相覆盖；不入策略硬筛；周线逆势提示不否决 URT/GMS 正式买点。</p>` +
            `</div>`;

        if (o.skipSmcEventsHistory !== true && code) {
            const weeklyMs = (payload && payload.weekly) || o.weekly || weekly || null;
            const weeklySmc = weeklyMs && weeklyMs.smc ? weeklyMs.smc : null;
            this.bindSmcStoredEvents(host, {
                code,
                name,
                asof,
                market_type: marketType,
                days: o.smcEventDays || 60,
                liveLastEvent: smc && smc.last_event ? smc.last_event : null,
                liveWeeklyLastEvent: weeklySmc && weeklySmc.last_event ? weeklySmc.last_event : null,
                weeklySmc,
            });
        }
    },

    formatPlainText(ms, meta) {
        const m = ms || {};
        const lines = [];
        if (meta && (meta.code || meta.name)) {
            lines.push(`股票：${meta.code || ''} ${meta.name || ''}`.trim());
        }
        if (m.asof) lines.push(`基准日：${m.asof}`);
        lines.push(`日线趋势：${m.trend_label || m.trend || '--'}`);
        const weekly = (meta && meta.weekly) || m.weekly || null;
        if (weekly && (weekly.trend_label || weekly.trend)) {
            lines.push(`周线趋势：${weekly.trend_label || weekly.trend}`);
        }
        if (m.counter_trend_note || (meta && meta.counter_trend_note)) {
            lines.push(m.counter_trend_note || meta.counter_trend_note);
        }
        if (m.summary) lines.push(m.summary);
        const ta = m.trend_analysis;
        if (ta) {
            lines.push('【趋势分析说明】');
            const paras = Array.isArray(ta.paragraphs) && ta.paragraphs.length
                ? ta.paragraphs
                : String(ta.text || '').split('\n').filter(Boolean);
            paras.forEach((p) => lines.push(p));
        }
        if (m.pattern_contrast) lines.push(m.pattern_contrast);
        if (m.last_bos_like) {
            const b = m.last_bos_like;
            const st = String(b.smc_type || '').toLowerCase();
            let title = b.label || b.type;
            if (st === 'choch') title = `CHOCH${b.smc_event_key ? ' · ' + this.smcSourceLabel(b.smc_event_key) : ''}`;
            else if (st === 'bos') title = `BOS${b.smc_event_key ? ' · ' + this.smcSourceLabel(b.smc_event_key) : ''}（非 CHOCH）`;
            else title = `${title || '轻量破位'}（轻量破位 ≠ CHOCH）`;
            lines.push(
                `关键事件：${title} @ ${b.level != null ? b.level : '--'}（${b.level_date || ''}）`
            );
        }
        const smc = m.smc;
        if (smc && smc.ok) {
            lines.push('【SMC】');
            if (smc.structure_bias) {
                const lab = smc.structure_bias_label || smc.structure_bias;
                lines.push(`结构偏向：${lab}（${smc.structure_bias} · HH/HL 趋势）`);
                if (smc.structure_bias_note) lines.push(smc.structure_bias_note);
            }
            if (smc.summary) lines.push(smc.summary);
            const answers = smc.price_action && smc.price_action.answers;
            if (answers) {
                lines.push('【事件链】');
                ['imbalance_after_sweep', 'structure_shift', 'retest', 'next_liquidity'].forEach((key) => {
                    const row = answers[key];
                    if (row && row.asked && row.text) lines.push(`${row.asked}：${row.text}`);
                });
            }
            if (smc.last_event) {
                const e = smc.last_event;
                lines.push(
                    `最近事件：${e.type || ''} ${this.smcSourceLabel(e.event_key_label || e.event_key)} @ ${e.level != null ? e.level : '--'}（${e.bar_date || ''}）`
                );
            }
            (smc.order_blocks || []).forEach((b) => {
                const merge =
                    b.merged_count && Number(b.merged_count) > 1
                        ? ` 合并×${b.merged_count}`
                        : '';
                lines.push(
                    `  OB ${b.direction === 'bullish' ? '看涨' : '看跌'} [${b.low}–${b.high}] ${this.smcStatusLabel(b.status, b.relevance)}${merge} ${b.bar_date || ''}`
                );
            });
            (smc.fvgs || []).forEach((f) => {
                const merge =
                    f.merged_count && Number(f.merged_count) > 1
                        ? ` 合并×${f.merged_count}`
                        : '';
                lines.push(
                    `  FVG ${f.direction === 'bullish' ? '看涨' : '看跌'} [${f.low}–${f.high}] ${this.smcStatusLabel(f.status, f.relevance)}${merge} ${f.end_date || ''}`
                );
            });
        }
        const pts = m.points || [];
        if (pts.length) {
            lines.push('日线摆动点：');
            pts.forEach((p) => {
                lines.push(
                    `  ${p.date || '--'} ${p.kind === 'high' ? '高' : '低'} ${p.price != null ? p.price : '--'} ${p.structure || '—'}`
                );
            });
        }
        return lines.filter(Boolean).join('\n');
    },
};

if (typeof window !== 'undefined') {
    window.MarketStructureTool = MarketStructureTool;
}
