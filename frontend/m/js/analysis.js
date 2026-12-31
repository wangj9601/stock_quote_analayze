/**
 * 移动端轻量级分析工作台（m/js/analysis.js）
 * 按 Tab 懒加载对应模块接口，避免桌面端 192KB 一次性渲染卡顿
 */
(function (win, doc) {
    'use strict';

    var esc = function (s) { return win.MFormat.escapeHtml(s); };
    var currentTab = 'board-analysis';
    var subState = {
        boardKind: 'industry',
        flowKind: 'board',
        flowBoardKind: 'industry',
        flowPeriod: 'day',
        flowView: 'rank',
        rotationKind: 'industry',
        rsMarket: 'CN',
        reviewKind: 'day',
        reviewDate: win.MParse.localDate(),
        reviewDateSynced: false,
        rsPage: 1,
        rsItems: [],
        rsTotal: 0,
        techCode: '',
        leaderBoardCode: '',
        leaderBoardName: '',
        indexKind: 'market'
    };
    var reviewObserved = {};
    var flowChartCtrl = null;

    function disposeFlowChart() {
        if (flowChartCtrl) {
            try { flowChartCtrl.dispose(); } catch (_) {}
            flowChartCtrl = null;
        }
    }

    function toYi(v) {
        var n = Number(v);
        return isFinite(n) ? n / 1e8 : null;
    }

    function chip(active, attr, value, label) {
        return '<button type="button" class="m-chip' + (active ? ' active' : '') + '" ' + attr + '="' + value + '">' + label + '</button>';
    }

    var EXTRA_LABELS = {
        code: '股票代码', stock_code: '股票代码', name: '股票名称', stock_name: '股票名称',
        board_code: '板块代码', board_name: '板块名称', trade_date: '交易日期', date: '日期',
        change_percent: '涨跌幅(%)', pct_chg: '涨跌幅(%)', score: '评分', total_score: '综合评分',
        signal: '信号', role: '角色', reason: '原因', net_inflow: '净流入', amount: '成交额',
        report_date: '报告期', pe: '市盈率', pb: '市净率', roe: '净资产收益率(%)', roa: '资产收益率(%)',
        revenue: '营业收入', profit: '净利润', eps: '每股收益', bps: '每股净资产',
        vol_trillion: '成交额(万亿)', vol_delta_yi: '成交额变化(亿)', above_2t: '成交额是否过2万亿',
        limit_up_count: '涨停家数', cb_count: '连板家数', height: '连板高度',
        prev_cb_return: '昨日连板今日均涨幅(%)', lo_value: '低位涨跌幅(%)', hi_value: '高位涨跌幅(%)',
        sp_value: '高低位差(%)', lo_percentile: '低位百分位', hi_percentile: '高位百分位',
        sp_percentile: '高低差百分位', season: '情绪周期', limit_source: '涨停数据来源',
        sh_gap_to_high20: '上证距20日高点', created_at: '创建时间', updated_at: '更新时间',
        computed_at: '计算时间',
        viewpoint_override: '观点已人工修订', advice_override: '建议已人工修订',
        rs_ratio: 'RS-Ratio', rs_momentum: 'RS-Momentum', quadrant: '轮动象限'
    };

    var QUADRANT_LABELS = {
        leading: '领先', weakening: '转弱', lagging: '落后', improving: '改善', neutral: '中性'
    };

    function labelOf(k) {
        if (EXTRA_LABELS[k]) return EXTRA_LABELS[k];
        if (win.MTraceShell && typeof win.MTraceShell.formatKey === 'function') {
            return win.MTraceShell.formatKey(k);
        }
        return k;
    }

    function formatDrawerVal(v) {
        if (win.MTraceShell && typeof win.MTraceShell.formatVal === 'function') {
            return win.MTraceShell.formatVal(v);
        }
        if (typeof v === 'boolean') return v ? '是' : '否';
        if (typeof v === 'number' && isFinite(v)) {
            return Number.isInteger(v) ? String(v) : Number(v).toFixed(2);
        }
        return String(v);
    }

    function openItemDrawer(title, raw) {
        var entries = Object.entries(raw || {}).filter(function (kv) {
            return kv[1] != null && typeof kv[1] !== 'object';
        }).slice(0, 20);
        win.MDrawer.open({
            title: title || '详细数据',
            content: '<div class="m-kv-list">' + entries.map(function (kv) {
                return '<div class="m-kv-item"><span class="m-kv-key">' + esc(labelOf(kv[0])) + '</span><span class="m-kv-val m-num">' + esc(formatDrawerVal(kv[1])) + '</span></div>';
            }).join('') + '</div>'
        });
    }

    function renderSubBar(html) {
        var el = doc.getElementById('mAnaSubBar');
        if (el) el.innerHTML = html || '';
        return el;
    }

    // 1. 板块信号分析：先列行情板，再按 board_code 调 board-signals（接口必填板代码）
    async function loadBoardAnalysis(box) {
        var sub = renderSubBar(
            '<button type="button" class="m-chip' + (subState.boardKind === 'industry' ? ' active' : '') + '" data-bk="industry">行业板块</button>' +
            '<button type="button" class="m-chip' + (subState.boardKind === 'concept' ? ' active' : '') + '" data-bk="concept">概念板块</button>'
        );
        sub.querySelectorAll('[data-bk]').forEach(function (b) {
            b.addEventListener('click', function () {
                subState.boardKind = b.dataset.bk;
                loadModule('board-analysis');
            });
        });

        win.MUI.renderSkeleton(box, 5, 'cards');
        try {
            var listUrl = subState.boardKind === 'concept'
                ? '/api/market/concept_board/list?board_code_source=tonghuashun'
                : '/api/market/industry_board/list?board_code_source=tonghuashun';
            var res = await win.MApi.get(listUrl, { skipRedirect: true });
            var list = win.MParse.pickList(res);
            if (!list.length) {
                win.MUI.renderEmpty(box, '暂无板块行情列表');
                return;
            }
            list = list.slice().sort(function (a, b) {
                var rawPa = a.change_percent != null ? a.change_percent : a.pct_chg;
                var rawPb = b.change_percent != null ? b.change_percent : b.pct_chg;
                var pa = (rawPa !== null && rawPa !== '' && isFinite(Number(rawPa))) ? Number(rawPa) : -999;
                var pb = (rawPb !== null && rawPb !== '' && isFinite(Number(rawPb))) ? Number(rawPb) : -999;
                return pb - pa;
            });

            box.innerHTML = '';
            win.MUI.createBatchList({
                container: box,
                items: list,
                batchSize: 30,
                renderItem: function (b) {
                    var name = b.board_name || b.name || b.board_code || '--';
                    var code = b.board_code || b.code || '';
                    var pct = b.change_percent != null ? b.change_percent : b.pct_chg;
                    var card = doc.createElement('div');
                    card.className = 'm-card';
                    card.innerHTML =
                        '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">' +
                            '<div style="min-width:0"><div style="font-size:15px;font-weight:700" class="m-ellipsis">' + esc(name) + '</div>' +
                            '<div style="font-size:11px;color:var(--m-text-muted);margin-top:4px;" class="m-num">' + esc(code || '--') +
                            (b.leading_stock_name ? (' · 领涨 ' + esc(b.leading_stock_name)) : '') + '</div></div>' +
                            '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(pct) + '">' + win.MFormat.pct(pct) + '</div>' +
                        '</div>' +
                        '<div style="display:flex;gap:8px;margin-top:10px;">' +
                            '<a class="m-chip" style="flex:1" href="/m/board_detail.html?code=' + encodeURIComponent(code) +
                                '&name=' + encodeURIComponent(name) + '&kind=' + encodeURIComponent(subState.boardKind) +
                                '&board_code_source=tonghuashun">板块详情</a>' +
                            '<button type="button" class="m-chip m-ana-leader" style="flex:1">龙头中军</button>' +
                            '<button type="button" class="m-chip m-ana-signal" style="flex:1">策略信号</button>' +
                        '</div>';
                    card.querySelector('.m-ana-leader').addEventListener('click', function () {
                        if (!code) {
                            if (win.MUI && win.MUI.toast) win.MUI.toast('缺少板块代码');
                            return;
                        }
                        subState.leaderBoardCode = code;
                        subState.leaderBoardName = name;
                        loadModule('leader-mid');
                    });
                    card.querySelector('.m-ana-signal').addEventListener('click', function () {
                        openBoardSignalsDrawer(name, code, subState.boardKind);
                    });
                    return card;
                }
            });
        } catch (err) {
            win.MUI.renderError(box, err.message, function () { loadModule('board-analysis'); });
        }
    }

    async function openBoardSignalsDrawer(boardName, boardCode, boardKind) {
        if (!boardCode) {
            if (win.MUI && win.MUI.toast) win.MUI.toast('缺少板块代码');
            return;
        }
        var drawer = win.MDrawer.open({
            title: (boardName || boardCode) + ' · 策略信号',
            content: '<div class="m-state-desc">正在计算板块策略信号…</div>'
        });
        try {
            var q = new URLSearchParams({
                board_kind: boardKind || 'industry',
                board_code: boardCode,
                board_name: boardName || '',
                board_code_source: 'tonghuashun',
                strategies: 'gms,urt,sbbr,rpe'
            });
            var res = await win.MApi.get('/api/analysis/board-signals?' + q.toString(), { skipRedirect: true, timeoutMs: 90000 });
            var data = (res && res.data) ? res.data : res;
            var board = (data && data.board) ? data.board : {};
            var hits = [];
            if (Array.isArray(data && data.hits)) hits = data.hits;
            else if (Array.isArray(data && data.stocks)) hits = data.stocks;
            else if (Array.isArray(data && data.items)) hits = data.items;
            else if (data && data.strategies && typeof data.strategies === 'object') {
                Object.keys(data.strategies).forEach(function (k) {
                    var bucket = data.strategies[k] || {};
                    var items = Array.isArray(bucket.items) ? bucket.items : [];
                    if (!items.length) {
                        hits.push({
                            strategy: k,
                            label: String(k).toUpperCase(),
                            score_display: '命中 ' + (bucket.total != null ? bucket.total : 0),
                            reason: '策略命中合计'
                        });
                        return;
                    }
                    items.slice(0, 12).forEach(function (it) {
                        hits.push(Object.assign({ strategy: k }, it || {}));
                    });
                });
            }

            var html = '<div class="m-kv-list" style="margin-bottom:10px;">' +
                '<div class="m-kv-item"><span class="m-kv-key">板块</span><span class="m-kv-val">' + esc(board.board_name || boardName) + '</span></div>' +
                '<div class="m-kv-item"><span class="m-kv-key">代码</span><span class="m-kv-val m-num">' + esc(board.board_code || boardCode) + '</span></div>' +
                '<div class="m-kv-item"><span class="m-kv-key">成分数</span><span class="m-kv-val m-num">' +
                    esc(board.constituent_count != null ? board.constituent_count : (board.total != null ? board.total : '--')) +
                '</span></div></div>';

            if (!hits.length) {
                html += '<div class="m-state-desc">该板暂无策略命中明细，可进板块详情查看成分股</div>';
            } else {
                html += '<div class="m-kv-list">' + hits.map(function (h) {
                    var code = h.code || h.stock_code || h.strategy || '';
                    var name = h.name || h.stock_name || h.label || h.strategy || code;
                    var score = h.score_display || h.score || h.total_score;
                    var signal = h.signal || h.buy_type || h.reason || '';
                    var href = (h.code || h.stock_code)
                        ? ('/m/stock.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name))
                        : '';
                    var inner =
                        '<div style="display:flex;justify-content:space-between;gap:8px;"><div style="font-weight:700">' + esc(name) +
                        (code && code !== name ? (' <span class="m-num" style="font-size:11px;color:var(--m-text-muted)">' + esc(code) + '</span>') : '') +
                        '</div>' + (score != null && score !== '' ? ('<span class="m-badge m-pill-gold m-num">' + esc(score) + '</span>') : '') + '</div>' +
                        (signal ? ('<div style="font-size:12px;color:var(--m-text-muted);margin-top:4px;line-height:1.45;">' + esc(signal) + '</div>') : '');
                    var obsBtn = (h.code || h.stock_code)
                        ? '<button type="button" class="m-chip" data-board-obs="' + esc(code) + '" data-board-name="' + esc(name) + '" data-board-st="' + esc(h.strategy || 'stock_analysis') + '" style="margin-top:8px;align-self:flex-start;">加入观察</button>'
                        : '';
                    return href
                        ? ('<div class="m-kv-item" style="flex-direction:column;align-items:stretch;gap:2px;"><a href="' + href + '" style="color:inherit;text-decoration:none;display:block;">' + inner + '</a>' + obsBtn + '</div>')
                        : ('<div class="m-kv-item" style="flex-direction:column;align-items:stretch;gap:2px;">' + inner + obsBtn + '</div>');
                }).join('') + '</div>';
            }

            drawer.setContent(html);
            drawer.bodyEl.querySelectorAll('[data-board-obs]').forEach(function (btn) {
                btn.addEventListener('click', async function (e) {
                    e.preventDefault();
                    e.stopPropagation();
                    btn.disabled = true;
                    try {
                        await win.MApi.post('/api/analysis/board-signals/observe', {
                            strategy: btn.getAttribute('data-board-st') || 'stock_analysis',
                            code: btn.getAttribute('data-board-obs'),
                            name: btn.getAttribute('data-board-name'),
                            market: 'CN'
                        });
                        btn.textContent = '已加入';
                        win.MUI.toast('已加入交易观察', 'success');
                    } catch (err) {
                        btn.disabled = false;
                        win.MUI.toast(err.message || '加入观察失败', 'error');
                    }
                });
            });
        } catch (err) {
            drawer.setContent('<div class="m-state-desc" style="color:var(--m-up)">' + esc(err.message || '分析失败') + '</div>');
        }
    }

    function leaderMidErrorMessage(err) {
        var raw = (err && (err.message || err.name)) || '';
        if ((err && err.name === 'AbortError') || /aborted/i.test(String(raw))) {
            return '领涨中军计算超时，请稍后重试';
        }
        return raw || '加载失败';
    }

    function formatMobileLevelChip(label, val, dist, isSup) {
        if (val == null || !Number.isFinite(Number(val))) return '';
        var txt = label + ' ' + Number(val).toFixed(2);
        var style = 'font-size:11px;color:var(--m-text-muted);';
        if (dist != null && Number.isFinite(Number(dist))) {
            var d = Number(dist);
            txt += ' (' + (d > 0 ? '+' : '') + d.toFixed(1) + '%)';
            if (Math.abs(d) <= 3) {
                style = 'font-size:11px;font-weight:600;color:' + (isSup ? 'var(--m-down)' : 'var(--m-gold, #c9a227)') + ';';
            }
        }
        return '<span class="m-num" style="' + style + '">' + esc(txt) + '</span>';
    }

    function renderLeaderMidItems(box, list, boardName, metaInfo) {
        var hitOnly = !!subState.leaderHitOnly;
        var hitCountAll = list.filter(function (x) { return !!x.any_hit; }).length;
        var shown = hitOnly ? list.filter(function (x) { return !!x.any_hit; }) : list;
        var modeLabel = (metaInfo && metaInfo.role_mode === 'recent_5d') ? '近5日主线' : '当日短线';
        box.innerHTML =
            '<div class="m-card">' +
                '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">' +
                    '<div class="m-card-title">' + esc(boardName || '所选板块') + ' · 龙头中军</div>' +
                    '<span class="m-badge m-pill-blue">' + esc(modeLabel) + '</span>' +
                '</div>' +
                '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:8px;">' +
                    '<div class="m-state-desc">共 ' + list.length + ' 只 · 策略命中 ' + hitCountAll + ' 只</div>' +
                    '<div style="display:flex;gap:6px;">' +
                        '<button type="button" class="m-chip' + (!hitOnly ? ' active' : '') + '" data-lm-hit-filter="0">全部</button>' +
                        '<button type="button" class="m-chip' + (hitOnly ? ' active' : '') + '" data-lm-hit-filter="1">仅命中(' + hitCountAll + ')</button>' +
                    '</div>' +
                '</div>' +
            '</div>';
        box.querySelectorAll('[data-lm-hit-filter]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                subState.leaderHitOnly = btn.getAttribute('data-lm-hit-filter') === '1';
                renderLeaderMidItems(box, list, boardName, metaInfo);
            });
        });
        if (!shown.length) {
            var emptyDiv = doc.createElement('div');
            emptyDiv.className = 'm-card';
            emptyDiv.innerHTML = '<div class="m-state-desc">当前筛选下暂无命中标的，可切换「全部」查看</div>';
            box.appendChild(emptyDiv);
            return;
        }
        var listBox = doc.createElement('div');
        box.appendChild(listBox);
        win.MUI.createBatchList({
            container: listBox,
            items: shown,
            batchSize: 30,
            renderItem: function (s) {
                var code = s.code || s.stock_code || '';
                var name = s.name || s.stock_name || code;
                var pct = s.change_percent != null ? s.change_percent : s.pct_chg;
                var hits = (s.hits && typeof s.hits === 'object') ? s.hits : {};
                var hitBadges = ['gms', 'urt', 'sbbr', 'rpe'].map(function (st) {
                    var c = hits[st];
                    if (!c || !c.hit) return '';
                    var lbl = c.label && c.label !== '命中' ? (st.toUpperCase() + ' ' + c.label) : st.toUpperCase();
                    return '<span class="m-badge" style="background:rgba(194,59,59,0.16);color:var(--m-up);border:1px solid rgba(194,59,59,0.35);">' + esc(lbl) + '</span>';
                }).filter(Boolean).join('');
                var supHtml = formatMobileLevelChip('支', s.nearest_support_val != null ? s.nearest_support_val : s.kde_support, s.nearest_support_dist_pct, true);
                var resHtml = formatMobileLevelChip('压', s.nearest_resistance_val != null ? s.nearest_resistance_val : s.kde_resistance, s.nearest_resistance_dist_pct, false);
                var lvLine = (supHtml || resHtml)
                    ? '<div style="display:flex;flex-wrap:wrap;gap:10px;margin-top:6px;">' + supHtml + resHtml + '</div>'
                    : '';
                var appearTxt = (s.appear_days && s.window_days) ? (' ' + s.appear_days + '/' + s.window_days + '日') : '';
                var card = doc.createElement('div');
                card.className = 'm-card';
                card.innerHTML =
                    '<a href="/m/stock.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name) + '" style="display:block;">' +
                        '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">' +
                            '<div style="min-width:0"><div style="font-size:15px;font-weight:700">' + esc(name) + ' <span class="m-num" style="font-size:12px;color:var(--m-text-muted)">' + esc(code) + '</span></div>' +
                            '<div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:4px;">' +
                                ((s.board_role_label || s.role) ? '<span class="m-badge m-pill-gold">' + esc((s.board_role_label || s.role) + appearTxt) + '</span>' : '') +
                                ((s.board_labels || s.board_name) ? '<span class="m-badge m-pill-blue">' + esc(s.board_labels || s.board_name) + '</span>' : '') +
                                hitBadges +
                            '</div></div>' +
                            '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(pct) + '">' + win.MFormat.pct(pct) + '</div>' +
                        '</div>' +
                        lvLine +
                    '</a>';
                return card;
            }
        });
    }

    // 2. 领涨中军：对齐桌面，先选板块再查单板，避免 board_code=all 扫完全市场后被 30s 中止
    async function loadLeaderMid(box) {
        var selectedCode = subState.leaderBoardCode || '';
        var selectedName = subState.leaderBoardName || selectedCode;
        var roleMode = subState.leaderRoleMode === 'recent_5d' ? 'recent_5d' : 'today';
        var subHtml =
            '<button type="button" class="m-chip' + (subState.boardKind === 'industry' ? ' active' : '') + '" data-bk="industry">行业</button>' +
            '<button type="button" class="m-chip' + (subState.boardKind === 'concept' ? ' active' : '') + '" data-bk="concept">概念</button>' +
            (selectedCode ? '<button type="button" class="m-chip' + (roleMode === 'today' ? ' active' : '') + '" data-lm-mode="today">当日</button>' : '') +
            (selectedCode ? '<button type="button" class="m-chip' + (roleMode === 'recent_5d' ? ' active' : '') + '" data-lm-mode="recent_5d">近5日</button>' : '') +
            (selectedCode ? '<button type="button" class="m-chip" data-lm-back="1">返回板块</button>' : '');
        var sub = renderSubBar(subHtml);
        sub.querySelectorAll('[data-bk]').forEach(function (b) {
            b.addEventListener('click', function () {
                subState.boardKind = b.dataset.bk;
                subState.leaderBoardCode = '';
                subState.leaderBoardName = '';
                loadModule('leader-mid');
            });
        });
        sub.querySelectorAll('[data-lm-mode]').forEach(function (b) {
            b.addEventListener('click', function () {
                subState.leaderRoleMode = b.getAttribute('data-lm-mode') === 'recent_5d' ? 'recent_5d' : 'today';
                loadModule('leader-mid');
            });
        });
        var backBtn = sub.querySelector('[data-lm-back]');
        if (backBtn) {
            backBtn.addEventListener('click', function () {
                subState.leaderBoardCode = '';
                subState.leaderBoardName = '';
                loadModule('leader-mid');
            });
        }

        if (!selectedCode) {
            win.MUI.renderSkeleton(box, 5, 'cards');
            try {
                var listUrl = subState.boardKind === 'concept'
                    ? '/api/market/concept_board/list?board_code_source=tonghuashun'
                    : '/api/market/industry_board/list?board_code_source=tonghuashun';
                var boardRes = await win.MApi.get(listUrl, { skipRedirect: true });
                var boards = win.MParse.pickList(boardRes);
                if (!boards.length) {
                    win.MUI.renderEmpty(box, '暂无板块行情列表', '请先选择板块后再查看领涨中军');
                    return;
                }
                boards = boards.slice().sort(function (a, b) {
                    var pa = Number(a.change_percent != null ? a.change_percent : a.pct_chg) || -999;
                    var pb = Number(b.change_percent != null ? b.change_percent : b.pct_chg) || -999;
                    return pb - pa;
                });
                box.innerHTML = '<div class="m-card"><div class="m-state-desc">点选板块查看该板龙头与中军。单板计算可能需要几十秒。</div></div>';
                var boardBox = doc.createElement('div');
                box.appendChild(boardBox);
                win.MUI.createBatchList({
                    container: boardBox,
                    items: boards,
                    batchSize: 30,
                    renderItem: function (b) {
                        var name = b.board_name || b.name || b.board_code || '--';
                        var code = b.board_code || b.code || '';
                        var pct = b.change_percent != null ? b.change_percent : b.pct_chg;
                        var card = doc.createElement('button');
                        card.type = 'button';
                        card.className = 'm-card';
                        card.style.cssText = 'width:100%;text-align:left;border:0;background:inherit;color:inherit;';
                        card.innerHTML =
                            '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">' +
                                '<div style="min-width:0"><div style="font-size:15px;font-weight:700" class="m-ellipsis">' + esc(name) + '</div>' +
                                '<div style="font-size:11px;color:var(--m-text-muted);margin-top:4px;" class="m-num">' + esc(code || '--') +
                                (b.leading_stock_name ? (' · 领涨 ' + esc(b.leading_stock_name)) : '') + '</div></div>' +
                                '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(pct) + '">' + win.MFormat.pct(pct) + '</div>' +
                            '</div>';
                        card.addEventListener('click', function () {
                            if (!code) {
                                if (win.MUI && win.MUI.toast) win.MUI.toast('缺少板块代码');
                                return;
                            }
                            subState.leaderBoardCode = code;
                            subState.leaderBoardName = name;
                            loadModule('leader-mid');
                        });
                        return card;
                    }
                });
            } catch (err) {
                win.MUI.renderError(box, leaderMidErrorMessage(err), function () { loadModule('leader-mid'); });
            }
            return;
        }

        win.MUI.renderSkeleton(box, 5, 'cards');
        try {
            var q = new URLSearchParams({
                board_kind: subState.boardKind || 'industry',
                board_code: selectedCode,
                board_name: selectedName || '',
                board_code_source: 'tonghuashun',
                role_mode: roleMode
            });
            var res = await win.MApi.get('/api/analysis/leader-mid-signals?' + q.toString(), { skipRedirect: true, timeoutMs: 90000 });
            var payload = (res && res.data && !Array.isArray(res.data)) ? res.data : res;
            var list = win.MParse.pickList(payload && payload.items ? payload : res);
            if (!list.length) {
                win.MUI.renderEmpty(box, '该板暂无领涨中军信号', selectedName || selectedCode);
                return;
            }
            renderLeaderMidItems(box, list, selectedName, payload && payload.board ? payload.board : { role_mode: roleMode });
        } catch (err) {
            win.MUI.renderError(box, leaderMidErrorMessage(err), function () { loadModule('leader-mid'); });
        }
    }

    function renderRankChart(list) {
        var box = doc.getElementById('mAnaFlowChart');
        if (!box || !win.MChart) return;
        disposeFlowChart();
        flowChartCtrl = win.MChart.create(box, { height: 240, defaultReadout: '主力净流入，单位亿元' });
        var top = list.slice(0, 12);
        var names = top.map(function (it) { return it.board_name || it.name || it.stock_name || it.board_code || it.code || '--'; });
        var values = top.map(function (it) {
            var yi = toYi(win.MParse.netInflow(it));
            return {
                value: yi,
                itemStyle: { color: yi == null ? 'rgba(140,152,169,0.5)' : (yi >= 0 ? 'rgba(242,54,69,0.75)' : 'rgba(8,153,129,0.75)') }
            };
        });
        flowChartCtrl.setOption({
            grid: { left: 72, right: 12, top: 12, bottom: 28 },
            tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' }, showContent: false },
            xAxis: { type: 'value', axisLabel: { color: '#9aa5b5', fontSize: 10 }, splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } } },
            yAxis: { type: 'category', data: names.slice().reverse(), axisLabel: { color: '#d9e2ec', fontSize: 10, width: 64, overflow: 'truncate' } },
            series: [{ type: 'bar', data: values.slice().reverse(), barWidth: 12 }]
        });
        flowChartCtrl.setReadout('净流入前 ' + top.length + ' · 单位亿元');
    }

    function renderTrendChart(trend, isBoard) {
        var box = doc.getElementById('mAnaFlowChart');
        if (!box || !win.MChart) return;
        disposeFlowChart();
        flowChartCtrl = win.MChart.create(box, { height: 240, defaultReadout: '按住图表查看净流入' });
        var dates = (trend && trend.dates) || [];
        var agg = trend && trend.aggregate ? trend.aggregate : {};
        var aggSeries = isBoard ? (agg.main_net_inflow || []) : (agg.net_amount || []);
        var series = [{
            name: '合计净流入',
            type: 'line',
            showSymbol: false,
            data: aggSeries.map(toYi),
            lineStyle: { width: 2, color: '#e5b342' }
        }];
        ((trend && trend.top_entities) || []).slice(0, 3).forEach(function (ent, idx) {
            var colors = ['#3b82f6', '#a855f7', '#22d3ee'];
            var raw = isBoard ? (ent.main_net_inflow || []) : (ent.net_amount || []);
            series.push({
                name: ent.board_name || ent.name || ent.board_code || ent.code || ('Top' + (idx + 1)),
                type: 'line',
                showSymbol: false,
                data: raw.map(toYi),
                lineStyle: { width: 1.2, color: colors[idx] }
            });
        });
        flowChartCtrl.setOption({
            grid: { left: 42, right: 10, top: 28, bottom: 28 },
            legend: { top: 0, textStyle: { color: '#9aa5b5', fontSize: 10 } },
            tooltip: { trigger: 'axis', showContent: false },
            xAxis: { type: 'category', data: dates, axisLabel: { color: '#637083', fontSize: 10 } },
            yAxis: { scale: true, axisLabel: { color: '#9aa5b5', fontSize: 10 }, splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } } },
            series: series
        });
        var last = aggSeries.length ? toYi(aggSeries[aggSeries.length - 1]) : null;
        flowChartCtrl.setReadout((trend.start_date || '') + ' 至 ' + (trend.end_date || '') + ' · 最新合计 ' + (last != null ? last.toFixed(2) : '--') + ' 亿');
    }

    // 3. 大盘与资金排行
    async function loadMarketAnalysis(box) {
        var isBoard = subState.flowKind !== 'stock';
        var sub = renderSubBar(
            chip(isBoard, 'data-fk', 'board', '板块资金') +
            chip(!isBoard, 'data-fk', 'stock', '个股资金') +
            (isBoard ? chip(subState.flowBoardKind !== 'concept', 'data-fbk', 'industry', '行业') + chip(subState.flowBoardKind === 'concept', 'data-fbk', 'concept', '概念') : '') +
            chip(subState.flowPeriod === 'day', 'data-fp', 'day', '日') +
            chip(subState.flowPeriod === 'week', 'data-fp', 'week', '周') +
            chip(subState.flowPeriod === 'month', 'data-fp', 'month', '月') +
            chip(subState.flowView !== 'trend', 'data-fv', 'rank', '排行') +
            chip(subState.flowView === 'trend', 'data-fv', 'trend', '趋势')
        );
        sub.querySelectorAll('[data-fk],[data-fbk],[data-fp],[data-fv]').forEach(function (b) {
            b.addEventListener('click', function () {
                if (b.dataset.fk) subState.flowKind = b.dataset.fk;
                if (b.dataset.fbk) subState.flowBoardKind = b.dataset.fbk;
                if (b.dataset.fp) subState.flowPeriod = b.dataset.fp;
                if (b.dataset.fv) subState.flowView = b.dataset.fv;
                loadModule('market-analysis');
            });
        });

        win.MUI.renderSkeleton(box, 5, 'cards');
        try {
            var period = subState.flowPeriod || 'day';
            if (subState.flowView === 'trend') {
                var trendUrl = isBoard
                    ? '/api/board_fund_flow/trend_series?board_kind=' + encodeURIComponent(subState.flowBoardKind || 'industry') +
                        '&period=' + encodeURIComponent(period) + '&board_code_source=tonghuashun&top_n=5'
                    : '/api/stock_fund_flow/trend_series?period=' + encodeURIComponent(period) + '&top_n=5';
                var trendRes = await win.MApi.get(trendUrl, { skipRedirect: true });
                var trend = (trendRes && trendRes.data) ? trendRes.data : trendRes;
                if (!trend || !Array.isArray(trend.dates) || !trend.dates.length) {
                    win.MUI.renderEmpty(box, '暂无资金趋势数据');
                    return;
                }
                box.innerHTML = '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">' +
                    (isBoard ? '板块' : '个股') + '资金趋势</div><div id="mAnaFlowChart"></div></div>';
                renderTrendChart(trend, isBoard);
                return;
            }

            var url = isBoard
                ? '/api/board_fund_flow/rank?board_kind=' + encodeURIComponent(subState.flowBoardKind || 'industry') +
                    '&period=' + encodeURIComponent(period) + '&board_code_source=tonghuashun'
                : '/api/stock_fund_flow/rank?period=' + encodeURIComponent(period) + '&sides=50';
            var res = await win.MApi.get(url, { skipRedirect: true });
            var list = win.MParse.pickList(res);
            if (!list.length) {
                win.MUI.renderEmpty(box, '暂无资金排行数据');
                return;
            }
            list = list.slice().sort(function (a, b) {
                return Number(win.MParse.netInflow(b) || 0) - Number(win.MParse.netInflow(a) || 0);
            });
            box.innerHTML = '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">净流入排行</div><div id="mAnaFlowChart"></div></div>' +
                '<div class="m-card" id="mAnaFlowList" style="padding:0;overflow:hidden;"></div>';
            win.MUI.createBatchList({
                container: box.querySelector('#mAnaFlowList'),
                items: list,
                batchSize: 30,
                renderItem: function (it) {
                var name = it.board_name || it.name || it.stock_name || '--';
                var code = it.board_code || it.code || it.stock_code || '';
                var net = win.MParse.netInflow(it);
                var pct = it.change_percent != null ? it.change_percent : it.pct_chg;
                var href = isBoard
                    ? ('/m/board_detail.html?code=' + encodeURIComponent(code || name) + '&name=' + encodeURIComponent(name) +
                        '&kind=' + encodeURIComponent(subState.flowBoardKind || 'industry') + '&board_code_source=tonghuashun')
                    : ('/m/stock.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name));
                var a = doc.createElement('a');
                a.className = 'm-quote-row';
                a.href = href;
                a.innerHTML =
                    '<div style="min-width:0"><div class="m-quote-name">' + esc(name) + '</div><div class="m-quote-code m-num">' + esc(code) +
                    (it.inflow_amount != null ? (' · 流入 ' + win.MFormat.amount(it.inflow_amount)) : '') + '</div></div>' +
                    '<div class="m-quote-mid"><div class="m-num ' + win.MFormat.trendClass(net) + '" style="font-size:13px;font-weight:700">' + win.MFormat.amount(net) + '</div><div class="m-quote-sub">主力净流入</div></div>' +
                    '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(pct) + '">' + win.MFormat.pct(pct) + '</div>';
                return a;
                }
            });
            renderRankChart(list);
        } catch (err) {
            win.MUI.renderError(box, err.message, function () { loadModule('market-analysis'); });
        }
    }

    // 4. 板块轮动
    async function loadRotation(box) {
        var kind = subState.rotationKind === 'concept' ? 'concept' : 'industry';
        var sub = renderSubBar(
            '<button type="button" class="m-chip' + (kind === 'industry' ? ' active' : '') + '" data-rk="industry">行业板块</button>' +
            '<button type="button" class="m-chip' + (kind === 'concept' ? ' active' : '') + '" data-rk="concept">概念板块</button>'
        );
        sub.querySelectorAll('[data-rk]').forEach(function (b) {
            b.addEventListener('click', function () {
                subState.rotationKind = b.dataset.rk;
                loadModule('rotation');
            });
        });
        win.MUI.renderSkeleton(box, 4, 'cards');
        try {
            var res = await win.MApi.get('/api/market/rotation?window=10&lookback=250&board_kind=' + encodeURIComponent(kind), { skipRedirect: true });
            var payload = (res && res.data && !Array.isArray(res.data)) ? res.data : (res || {});
            var list = Array.isArray(payload.boards) ? payload.boards.slice()
                : ((res && Array.isArray(res.data)) ? res.data : (Array.isArray(res && res.boards) ? res.boards : []));
            if (!list.length) {
                win.MUI.renderEmpty(box, '暂无板块轮动数据', payload.note || '');
                return;
            }
            list.sort(function (a, b) {
                var pa = rotationLastPoint(a);
                var pb = rotationLastPoint(b);
                var ra = Number(pa.rs_ratio);
                var rb = Number(pb.rs_ratio);
                if (!isFinite(ra)) ra = -999;
                if (!isFinite(rb)) rb = -999;
                return rb - ra;
            });
            box.innerHTML = list.slice(0, 40).map(function (b) {
                var name = b.board_name || b.name || '--';
                var code = b.board_code || b.code || name;
                var tip = rotationLastPoint(b);
                var quadKey = tip.quadrant || b.quadrant || b.stage || b.status || '';
                var stage = QUADRANT_LABELS[quadKey] || quadKey;
                var rs = tip.rs_ratio != null ? tip.rs_ratio : b.rs_ratio;
                var mom = tip.rs_momentum != null ? tip.rs_momentum : b.rs_momentum;
                var href = '/m/board_detail.html?code=' + encodeURIComponent(code) +
                    '&name=' + encodeURIComponent(name) + '&kind=' + encodeURIComponent(kind) +
                    '&board_code_source=tonghuashun';
                return '<a class="m-card" href="' + href + '" style="display:flex;justify-content:space-between;align-items:center;gap:10px;">' +
                    '<div style="min-width:0"><div style="font-weight:700" class="m-ellipsis">' + esc(name) + '</div>' +
                    (stage ? '<span class="m-badge m-pill-gold" style="margin-top:4px;">' + esc(stage) + '</span>' : '') +
                    (mom != null ? '<div style="font-size:11px;color:var(--m-text-muted);margin-top:4px;" class="m-num">动量 ' + win.MFormat.price(mom, 2) + '</div>' : '') +
                    '</div>' +
                    '<div class="m-num" style="font-size:16px;font-weight:700;text-align:right;">' +
                        (rs != null ? win.MFormat.price(rs, 2) : '--') +
                        '<div style="font-size:11px;color:var(--m-text-muted);font-weight:500;">RS-Ratio</div>' +
                    '</div>' +
                '</a>';
            }).join('');
        } catch (err) {
            win.MUI.renderError(box, err.message, function () { loadModule('rotation'); });
        }
    }

    function rotationLastPoint(board) {
        if (board && Array.isArray(board.points) && board.points.length) {
            return board.points[board.points.length - 1] || {};
        }
        return board || {};
    }

    function fmtNum(v, digits) {
        if (v == null || v === '') return '';
        if (typeof v === 'boolean') return v ? '是' : '否';
        var n = Number(v);
        if (!isFinite(n)) return String(v);
        if (Number.isInteger(n) && digits == null) return String(n);
        return n.toFixed(digits == null ? 2 : digits);
    }

    function kvRows(pairs) {
        return '<div class="m-kv-list">' + pairs.filter(function (p) { return p[1] != null && p[1] !== ''; }).map(function (p) {
            var val = p[1];
            if (typeof val === 'number' || (typeof val === 'string' && val !== '' && isFinite(Number(val)) && String(val).indexOf('/') === -1)) {
                val = fmtNum(val);
            } else if (typeof val === 'boolean') {
                val = val ? '是' : '否';
            }
            return '<div class="m-kv-item"><span class="m-kv-key">' + esc(p[0]) + '</span><span class="m-kv-val m-num">' + esc(val) + '</span></div>';
        }).join('') + '</div>';
    }

    function textCard(title, text) {
        if (!text) return '';
        return '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">' + esc(title) + '</div><div style="font-size:13px;line-height:1.65;white-space:pre-wrap;">' + esc(text) + '</div></div>';
    }

    function editCard(viewpoint, advice, hint) {
        return '<div class="m-card" id="mReviewEditCard"><div class="m-card-title" style="margin-bottom:8px;">观点与操作建议</div>' +
            '<label style="font-size:12px;color:var(--m-text-muted)">观点与盘面分析</label>' +
            '<textarea id="mReviewVp" class="m-textarea" rows="5" style="margin:4px 0 10px;line-height:1.6;" placeholder="' + esc(hint || '可编辑后保存') + '">' + esc(viewpoint) + '</textarea>' +
            '<label style="font-size:12px;color:var(--m-text-muted)">操作建议</label>' +
            '<textarea id="mReviewAdv" class="m-textarea" rows="4" style="margin:4px 0 10px;line-height:1.6;" placeholder="可编辑后保存">' + esc(advice) + '</textarea>' +
            '<button type="button" class="m-btn m-btn-block" id="mReviewSaveBtn">保存观点/建议</button></div>';
    }

    function bindReviewSave(box) {
        var btn = box.querySelector('#mReviewSaveBtn');
        if (!btn) return;
        btn.addEventListener('click', async function () {
            var vp = box.querySelector('#mReviewVp');
            var ad = box.querySelector('#mReviewAdv');
            var url = subState.reviewKind === 'day'
                ? '/api/market_review/daily?trade_date=' + encodeURIComponent(subState.reviewDate)
                : '/api/market_review/period?type=' + encodeURIComponent(subState.reviewKind) + '&date=' + encodeURIComponent(subState.reviewDate);
            btn.disabled = true;
            try {
                await win.MApi.put(url, { viewpoint_md: vp ? vp.value : '', advice_md: ad ? ad.value : '' });
                win.MUI.toast('已保存', 'success');
            } catch (err) {
                win.MUI.toast(err.message || '保存失败', 'error');
            } finally {
                btn.disabled = false;
            }
        });
    }

    function renderDailyExtras(rules, env) {
        var html = '';
        var idx = Array.isArray(env.indexes) ? env.indexes : [];
        if (idx.length) {
            html += '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">指数表现</div>' + kvRows(idx.map(function (r) {
                var pct = r.pct_chg != null ? ((Number(r.pct_chg) > 0 ? '+' : '') + fmtNum(r.pct_chg) + '%') : '';
                return [r.name || r.ts_code || '指数', fmtNum(r.close) + (pct ? (' · ' + pct) : '') + (r.amount_yi != null ? (' · ' + fmtNum(r.amount_yi, 0) + '亿') : '')];
            })) + '</div>';
        }
        var fgi = env.fgi || {};
        var crowding = (rules.sector && rules.sector.crowding) || {};
        var cRows = Array.isArray(crowding.rows) ? crowding.rows.slice(0, 8) : [];
        var ladder = (rules.sector && rules.sector.ladder) || null;
        var hs = (rules.sector && rules.sector.height_stock) || {};
        var ml = (rules.sector && rules.sector.market_leader) || {};
        var pairs = [];
        if (fgi.score != null) pairs.push(['恐惧贪婪指数', fmtNum(fgi.score, 1) + (fgi.label ? (' · ' + fgi.label) : '')]);
        if (ladder) pairs.push(['连板梯队', '2板 ' + (ladder.b2 || 0) + ' / 3板 ' + (ladder.b3 || 0) + ' / 4板+ ' + (ladder.b4plus || 0)]);
        if (hs.name) pairs.push(['最高板', hs.name + ' ' + (hs.board_count != null ? hs.board_count + '板' : '')]);
        if (ml.name) pairs.push(['市场总龙头', ml.name + (ml.board_count != null ? (' ' + ml.board_count + '板') : '')]);
        if (pairs.length) html += '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">情绪与龙头</div>' + kvRows(pairs) + '</div>';
        if (crowding.available && cRows.length) {
            html += '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">板块拥挤度（高拥挤 ' + (crowding.high_count || 0) + ' 个）</div>' + kvRows(cRows.map(function (r) {
                return [(r.board_name || r.board_code || '板块') + (r.high_crowding ? ' ⚠' : ''), fmtNum(r.crowding, 1) + (r.change_percent != null ? (' · ' + fmtNum(r.change_percent) + '%') : '')];
            })) + '</div>';
        }
        return html;
    }

    function renderDailyReview(d) {
        var rules = d.rules_json || {};
        var env = rules.market_env || {};
        var breadth = env.breadth || {};
        var tape = rules.tape || {};
        var gates = d.hard_gates || {};
        var mainline = d.mainline_json || {};
        var html = '';
        html += editCard(d.viewpoint_md || '', d.advice_md || '', rules.summary || '');
        html += '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">盘面与广度</div>' + kvRows([
            ['交易日', d.trade_date],
            ['季节', d.season],
            ['盘面', tape.label],
            ['成交额(万亿)', d.vol_trillion],
            ['涨停 / 跌停', (d.limit_up_count != null ? d.limit_up_count : '--') + ' / ' + (breadth.limit_down_count != null ? breadth.limit_down_count : '--')],
            ['上涨 / 下跌 / 平盘', (breadth.up_count != null ? breadth.up_count : '--') + ' / ' + (breadth.down_count != null ? breadth.down_count : '--') + ' / ' + (breadth.flat_count != null ? breadth.flat_count : '--')],
            ['上涨占比', breadth.up_ratio != null ? (Number(breadth.up_ratio) * 100).toFixed(1) + '%' : ''],
            ['阿姆士 TRIN', breadth.trin],
            ['连板 / 高度', (d.cb_count != null ? d.cb_count : '--') + ' / ' + (d.height != null ? d.height : '--')],
            ['昨连板收益%', d.prev_cb_return],
            ['Lo / Hi / Sp', [d.lo_value, d.hi_value, d.sp_value].map(function (v) { return v != null ? fmtNum(v) : '--'; }).join(' / ')]
        ]) + '</div>';
        var gateItems = Array.isArray(gates.items) ? gates.items : [];
        html += '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">硬门槛 ' + esc(gates.rate || ((gates.passed != null && gates.total != null) ? (gates.passed + '/' + gates.total) : '')) + '</div>';
        html += gateItems.length ? kvRows(gateItems.map(function (g) {
            var gateVal = g.value;
            if (typeof gateVal === 'boolean') gateVal = gateVal ? '是' : '否';
            else if (gateVal != null && isFinite(Number(gateVal))) gateVal = fmtNum(gateVal);
            return [(g.name || g.id || '门槛') + (g.standard ? (' · ' + g.standard) : ''), (g.passed ? '达标' : '未达标') + (gateVal != null && gateVal !== '' ? (' · ' + gateVal) : '')];
        })) : '<div class="m-state-desc">暂无硬门槛明细</div>';
        html += '</div>';
        var rows = Array.isArray(mainline.rows) ? mainline.rows.slice(0, 8) : [];
        html += '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">主线</div>' +
            (mainline.summary ? '<p class="m-pa-note">' + esc(mainline.summary) + '</p>' : '') +
            (rows.length ? kvRows(rows.map(function (r) {
                return [r.board_name || r.board_code || '主线', (r.tier_label || '') + (r.today_status ? (' · ' + r.today_status) : '') + (r.hits_10d != null ? (' · 近10日 ' + r.hits_10d) : '')];
            })) : '<div class="m-state-desc">暂无主线明细</div>') + '</div>';
        var startup = mainline.startup;
        var stockStartup = mainline.stock_startup;
        html += '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">启动观察</div>';
        if (!startup && !stockStartup) {
            html += '<div class="m-state-desc">这份复盘还没有启动观察，重算当日复盘后显示。</div>';
        } else {
            if (startup && startup.summary) html += '<p class="m-pa-note">' + esc(startup.summary) + '</p>';
            var srows = (startup && Array.isArray(startup.rows) ? startup.rows : []).slice(0, 8);
            if (srows.length) html += kvRows(srows.map(function (r) {
                return [r.board_name || r.board_code || '板块', (r.stance || '') + (r.signal_label ? (' · ' + r.signal_label) : '')];
            }));
            if (stockStartup && stockStartup.summary) html += '<p class="m-pa-note">' + esc(stockStartup.summary) + '</p>';
            var strows = (stockStartup && Array.isArray(stockStartup.rows) ? stockStartup.rows : []).slice(0, 8);
            if (strows.length) html += strows.map(function (r) {
                return reviewStockRowHtml(r, (r.stance || '') + (r.signal_label ? (' · ' + r.signal_label) : ''));
            }).join('');
        }
        html += '</div>';
        html += renderDailyExtras(rules, env);
        html += '<details class="m-card" id="mReviewVerifyBox" open><summary class="m-card-title">昨日预案验证</summary><div class="m-state-desc">加载中…</div></details>';
        html += '<details class="m-card" id="mReviewExtrasBox"><summary class="m-card-title">封板晋级与龙虎榜</summary><div class="m-state-desc">加载中…</div></details>';
        html += '<details class="m-card" id="mReviewJournalBox"><summary class="m-card-title">个人交易复盘</summary><div class="m-state-desc">加载中…</div></details>';
        html += '<details class="m-card" id="mReviewEventsBox"><summary class="m-card-title">事件日历与外部变量</summary><div class="m-state-desc">加载中…</div></details>';
        html += renderPicksCard(rules.picks, '明日个股');
        html += '<div class="m-card" id="mReviewSmcBox"><div class="m-card-title" style="margin-bottom:8px;">交易级 SMC</div><div class="m-state-desc">加载中…</div></div>';
        return html;
    }

    function renderPeriodReview(d) {
        var html = '';
        html += editCard(d.viewpoint_md || '', d.advice_md || '', d.note || '');
        html += '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">区间指标</div>' + kvRows([
            ['区间', d.period_key || ''],
            ['日均成交(万亿)', d.vol_avg],
            ['上期日均(万亿)', d.prev_vol_avg],
            ['期末季节', d.end_season],
            ['季节切换', d.season_switches],
            ['季节路径', Array.isArray(d.seasons) ? d.seasons.join(' → ') : '']
        ]) + '</div>';
        var breadth = d.breadth || {};
        var startB = breadth.start || {};
        var endB = breadth.end || {};
        html += '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">区间广度</div>' + kvRows([
            ['日均上涨占比', breadth.avg_up_ratio != null ? (Number(breadth.avg_up_ratio) * 100).toFixed(1) + '%' : ''],
            ['普涨 / 分歧 / 普跌', (breadth.broad_up_days != null ? breadth.broad_up_days : '--') + ' / ' + (breadth.mixed_days != null ? breadth.mixed_days : '--') + ' / ' + (breadth.broad_down_days != null ? breadth.broad_down_days : '--')],
            ['日均 TRIN', breadth.avg_trin],
            ['区间合成 TRIN', breadth.period_trin],
            ['期初上涨占比', startB.up_ratio != null ? (Number(startB.up_ratio) * 100).toFixed(1) + '%' : ''],
            ['期末上涨占比', endB.up_ratio != null ? (Number(endB.up_ratio) * 100).toFixed(1) + '%' : ''],
            ['说明', breadth.gap_note || d.note || '']
        ]) + '</div>';
        var gates = Array.isArray(d.gates) ? d.gates.slice(0, 8) : [];
        if (gates.length) {
            html += '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">硬门槛达标天数</div>' +
                kvRows(gates.map(function (g) {
                    return [g.name || g.id || '门槛', (g.passed_days != null ? g.passed_days : 0) + '/' + (g.total_days != null ? g.total_days : '--')];
                })) + '</div>';
        }
        var lines = Array.isArray(d.mainlines) ? d.mainlines.slice(0, 8) : [];
        html += '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">区间主线</div>' +
            (lines.length ? kvRows(lines.map(function (r) {
                var days = r.hit_days != null ? r.hit_days : r.days;
                return [r.board_name || r.name || r.board_code || '主线', (days != null ? ('上榜 ' + days + ' 日') : '') + (r.tier_label || r.end_label ? (' · ' + (r.tier_label || r.end_label)) : '') + (r.persistent ? ' · 持续' : '')];
            })) : '<div class="m-state-desc">暂无区间主线</div>') + '</div>';
        var startup = d.startup;
        var stockStartup = d.stock_startup;
        if (startup || stockStartup) {
            html += '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">启动观察</div>';
            if (startup && startup.summary) html += '<p class="m-pa-note">' + esc(startup.summary) + '</p>';
            var pStartRows = [];
            if (startup) {
                if (Array.isArray(startup.rows)) pStartRows = startup.rows;
                else {
                    pStartRows = [].concat(
                        (startup.industry && startup.industry.rows) || [],
                        (startup.concept && startup.concept.rows) || []
                    );
                }
            }
            var srows = pStartRows.slice(0, 8);
            if (srows.length) html += kvRows(srows.map(function (r) {
                return [r.board_name || r.board_code || '板块', (r.startup_days != null ? ('启动 ' + r.startup_days + ' 日') : (r.stance || '')) + (r.signal_label ? (' · ' + r.signal_label) : '')];
            }));
            if (stockStartup && stockStartup.summary) html += '<p class="m-pa-note">' + esc(stockStartup.summary) + '</p>';
            var strows = (stockStartup && Array.isArray(stockStartup.rows) ? stockStartup.rows : []).slice(0, 8);
            if (strows.length) html += strows.map(function (r) {
                return reviewStockRowHtml(r, (r.startup_days != null ? ('启动 ' + r.startup_days + ' 日') : (r.stance || '')));
            }).join('');
            html += '</div>';
        }
        html += '<details class="m-card" id="mReviewPeriodVerifyBox" open><summary class="m-card-title">预案命中汇总</summary><div class="m-state-desc">加载中…</div></details>';
        html += renderPicksCard(d.picks, subState.reviewKind === 'month' ? '下月个股' : '下周个股');
        return html;
    }

    var reviewPickRows = {};

    function renderPicksCard(picks, title) {
        if (!picks) return '';
        var groups = [
            ['不追', picks.no_chase, function (r) { return [r.stance, r.board_count != null ? (r.board_count + '板') : '', r.trigger].filter(Boolean).join(' · '); }],
            ['可跟踪', picks.track, function (r) { return [r.stance, r.concept, r.trigger || r.pattern].filter(Boolean).join(' · '); }],
            ['支线只观察', picks.sideline, function (r) { return [r.stance || '只观察', r.industry].filter(Boolean).join(' · '); }],
            ['回避', picks.avoid, function (r) { return r.reason || '回避'; }]
        ];
        var html = '';
        groups.forEach(function (g) {
            var rows = Array.isArray(g[1]) ? g[1].slice(0, 10) : [];
            if (!rows.length) return;
            html += '<details class="m-card"><summary class="m-card-title">' + esc(title) + ' · ' + g[0] + '（' + rows.length + '）</summary>' +
                rows.map(function (r) {
                    var c = String((r && r.code) || '').trim();
                    if (c) reviewPickRows[c] = r;
                    return reviewStockRowHtml(r, g[2](r));
                }).join('') + '</details>';
        });
        if (picks.disclaimer) html += '<div class="m-state-desc">' + esc(picks.disclaimer) + '</div>';
        return html;
    }

    function reviewRowsMap(list) {
        var m = {};
        (Array.isArray(list) ? list : []).forEach(function (r) {
            var c = String((r && (r.code || r.stock_code)) || '').trim();
            if (c) m[c] = r;
        });
        return m;
    }

    function reviewStockRowHtml(r, extra) {
        var code = String((r && (r.code || r.stock_code)) || '').trim();
        var name = String((r && (r.name || r.stock_name || r.code)) || '个股');
        var added = code && reviewObserved[code];
        return '<div class="m-kv-item" style="flex-direction:column;align-items:stretch;gap:6px;">' +
            '<div style="display:flex;justify-content:space-between;gap:8px;">' +
                '<a href="/m/stock.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name) + '" style="color:inherit;text-decoration:none;font-weight:700;">' +
                    esc(name) + ' <span class="m-num" style="font-size:11px;color:var(--m-text-muted)">' + esc(code) + '</span></a>' +
                '<span class="m-kv-val">' + esc(extra || '') + '</span>' +
            '</div>' +
            (code ? (added
                ? '<button type="button" class="m-chip" disabled>已加入</button>'
                : '<button type="button" class="m-chip active" data-review-obs="' + esc(code) + '" data-review-name="' + esc(name) + '">加入观察</button>') : '') +
        '</div>';
    }

    async function loadReviewObserved() {
        reviewObserved = {};
        try {
            var res = await win.MApi.get('/api/stock/trade-observe/codes?source=market_review', { skipRedirect: true });
            var list = Array.isArray(res) ? res : win.MParse.pickList(res);
            list.forEach(function (item) {
                var raw = String(item || '');
                var code = raw.indexOf(':') >= 0 ? raw.split(':').pop() : raw;
                if (code) reviewObserved[code] = true;
            });
        } catch (_) {}
    }

    function bindReviewObserve(box, rowsByCode, fromSmc) {
        if (!box) return;
        box.querySelectorAll('[data-review-obs]').forEach(function (btn) {
            btn.addEventListener('click', async function () {
                var code = btn.getAttribute('data-review-obs') || '';
                var name = btn.getAttribute('data-review-name') || code;
                var row = (rowsByCode && rowsByCode[code]) || reviewPickRows[code] || {};
                btn.disabled = true;
                try {
                    await win.MApi.post('/api/stock/trade-observe/add', {
                        source: 'market_review',
                        code: code,
                        market: 'CN',
                        name: name,
                        signal_date: subState.reviewDate,
                        snapshot: {
                            source: 'market_review',
                            from: fromSmc ? 'smc_trade_grade' : 'startup',
                            code: code,
                            name: name,
                            trade_date: subState.reviewDate,
                            stance: row.stance || row.last_stance || null,
                            trade_grade: row.trade_grade || null,
                            trade_hint: row.trade_hint || null
                        }
                    });
                    reviewObserved[code] = true;
                    box.querySelectorAll('[data-review-obs]').forEach(function (b) {
                        if (b.getAttribute('data-review-obs') === code) {
                            b.disabled = true;
                            b.textContent = '已加入';
                            b.classList.remove('active');
                        }
                    });
                    win.MUI.toast('已加入交易观察', 'success');
                } catch (err) {
                    btn.disabled = false;
                    win.MUI.toast(err.message || '加入观察失败', 'error');
                }
            });
        });
    }

    function uniqueReviewVerifyItems(items) {
        var rank = { no_chase: 0, avoid: 1, track: 2, zhab_breakout: 3, zhab_setup: 4, sideline: 5 };
        var best = {};
        var order = [];
        (items || []).forEach(function (r) {
            var c = String((r && r.code) || '').trim();
            if (!c) return;
            var prev = best[c];
            if (!prev) {
                best[c] = r;
                order.push(c);
                return;
            }
            var rp = rank[r.bucket] == null ? 99 : rank[r.bucket];
            var pp = rank[prev.bucket] == null ? 99 : rank[prev.bucket];
            if (rp < pp) best[c] = r;
        });
        return order.map(function (c) { return best[c]; });
    }

    async function loadReviewVerifyDaily(box, tradeDate) {
        var host = box.querySelector('#mReviewVerifyBox');
        if (!host) return;
        try {
            var res = await win.MApi.get('/api/market_review/plan_verify/daily?trade_date=' + encodeURIComponent(tradeDate), { skipRedirect: true });
            var pack = (res && res.data) ? res.data : {};
            var s = pack.summary || {};
            var items = uniqueReviewVerifyItems(Array.isArray(pack.items) ? pack.items : []);
            if (!pack.plan_date || !items.length) {
                host.innerHTML = '<summary class="m-card-title">昨日预案验证</summary><div class="m-state-desc">' + esc(pack.note || '暂无验证数据') + '</div>';
                return;
            }
            var fmtP = function (v) { return v == null ? '—' : ((Number(v) > 0 ? '+' : '') + fmtNum(v) + '%'); };
            var labelMap = { hit: '命中', miss: '未命中', neutral: '中性', pending: '待验证' };
            var html = '<summary class="m-card-title">昨日预案验证 · 命中率 ' + (s.hit_rate != null ? (s.hit_rate + '%') : '—') + '</summary>';
            html += kvRows([
                ['计划日', pack.plan_date],
                ['样本 / 命中 / 未中', (s.total || 0) + ' / ' + (s.hits || 0) + ' / ' + (s.misses || 0)],
                ['可跟踪 T+1 均值', fmtP(s.track_avg_ret_1)],
                ['避坑命中率', s.avoid_rate != null ? (s.avoid_rate + '%') : '']
            ]);
            html += kvRows(items.slice(0, 12).map(function (r) {
                return [
                    (r.name || r.code) + ' · ' + (r.bucket_label || r.bucket),
                    (labelMap[r.outcome] || '中性') + ' · T+1 ' + fmtP(r.ret_1_pct) + (r.ret_3_pct != null ? (' / T+3 ' + fmtP(r.ret_3_pct)) : '') + (r.ret_5_pct != null ? (' / T+5 ' + fmtP(r.ret_5_pct)) : '')
                ];
            }));
            host.innerHTML = html;
        } catch (err) {
            host.innerHTML = '<summary class="m-card-title">昨日预案验证</summary><div class="m-state-desc">' + esc(err.message || '加载失败') + '</div>';
        }
    }

    async function loadReviewVerifyPeriod(box, kind, anchorDate) {
        var host = box.querySelector('#mReviewPeriodVerifyBox');
        if (!host) return;
        try {
            var res = await win.MApi.get('/api/market_review/plan_verify/period?type=' + encodeURIComponent(kind) + '&date=' + encodeURIComponent(anchorDate), { skipRedirect: true });
            var pack = (res && res.data) ? res.data : {};
            var s = pack.summary || {};
            var buckets = Array.isArray(s.by_bucket) ? s.by_bucket : [];
            if (!buckets.length) {
                host.innerHTML = '<summary class="m-card-title">预案命中汇总</summary><div class="m-state-desc">' + esc(pack.note || '暂无汇总数据') + '</div>';
                return;
            }
            var fmtP = function (v) { return v == null ? '—' : ((Number(v) > 0 ? '+' : '') + fmtNum(v) + '%'); };
            var html = '<summary class="m-card-title">预案命中汇总 · ' + (s.hit_rate != null ? (s.hit_rate + '%') : '—') + '</summary>';
            html += kvRows(buckets.map(function (b) {
                return [
                    (b.label || b.bucket) + '（' + (b.count || 0) + '）',
                    (b.hit_rate != null ? (b.hit_rate + '%') : '—') + ' · T+1 ' + fmtP(b.avg_ret_1) + ' · T+5 ' + fmtP(b.avg_ret_5)
                ];
            }));
            host.innerHTML = html;
        } catch (err) {
            host.innerHTML = '<summary class="m-card-title">预案命中汇总</summary><div class="m-state-desc">' + esc(err.message || '加载失败') + '</div>';
        }
    }

    async function loadReviewExtrasMobile(box, tradeDate) {
        var host = box.querySelector('#mReviewExtrasBox');
        if (!host) return;
        try {
            var res = await win.MApi.get('/api/market_review/extras/daily?trade_date=' + encodeURIComponent(tradeDate), { skipRedirect: true });
            var pack = (res && res.data) ? res.data : {};
            var p = pack.promo || {};
            var l = pack.lhb || {};
            var pairs = [];
            if (p.available) {
                pairs.push(['涨停 / 零炸板', (p.zt_count || 0) + ' / ' + (p.solid_count || 0)]);
                pairs.push(['封板稳固率', p.solid_rate != null ? (p.solid_rate + '%') : '']);
                pairs.push(['总炸板次数', p.total_breaks != null ? p.total_breaks : '']);
                pairs.push(['整体晋级率', p.overall_promo_rate != null ? (p.overall_promo_rate + '%') : '']);
                (p.tiers || []).forEach(function (t) {
                    pairs.push([t.label, (t.promoted || 0) + '/' + (t.base || 0) + (t.rate != null ? (' (' + t.rate + '%)') : '')]);
                });
            }
            if (l.available) {
                pairs.push(['龙虎榜家数', l.stock_count]);
                if (l.org_net_yi != null) pairs.push(['机构净额(亿)', l.org_net_yi]);
                if (l.hot_money_net_yi != null) pairs.push(['游资净额(亿)', l.hot_money_net_yi]);
            }
            host.innerHTML = '<summary class="m-card-title">封板晋级与龙虎榜' + (p.solid_rate != null ? (' · 稳固 ' + p.solid_rate + '%') : '') + '</summary>' +
                (pairs.length ? kvRows(pairs) : '<div class="m-state-desc">当日暂无涨停池或龙虎榜数据</div>');
        } catch (err) {
            host.innerHTML = '<summary class="m-card-title">封板晋级与龙虎榜</summary><div class="m-state-desc">' + esc(err.message || '加载失败') + '</div>';
        }
    }

    async function loadReviewJournalMobile(box, tradeDate) {
        var host = box.querySelector('#mReviewJournalBox');
        if (!host) return;
        try {
            var res = await win.MApi.get('/api/market_review/journal/daily?trade_date=' + encodeURIComponent(tradeDate), { skipRedirect: true });
            var pack = (res && res.data) ? res.data : {};
            var j = pack.journal || {};
            var st = pack.stats_recent || {};
            var pairs = [];
            if (j.position_pct != null) pairs.push(['收盘仓位', j.position_pct + '%']);
            if (j.mood_score != null) pairs.push(['心态评分', j.mood_score + ' / 5']);
            if (Array.isArray(j.discipline) && j.discipline.length) pairs.push(['纪律执行', j.discipline.join('、')]);
            if (Array.isArray(j.error_tags) && j.error_tags.length) pairs.push(['错误归因', j.error_tags.join('、')]);
            if (j.reflection_md) pairs.push(['反思', j.reflection_md]);
            if (st.closed_count) pairs.push(['近期已平仓', st.closed_count + ' 笔 · 胜率 ' + (st.win_rate != null ? (st.win_rate + '%') : '—')]);
            host.innerHTML = '<summary class="m-card-title">个人交易复盘' + (j.position_pct != null ? (' · 仓位 ' + j.position_pct + '%') : '') + '</summary>' +
                (pairs.length ? kvRows(pairs) : '<div class="m-state-desc">暂无个人复盘记录（可在 PC 端填写）</div>');
        } catch (err) {
            host.innerHTML = '<summary class="m-card-title">个人交易复盘</summary><div class="m-state-desc">' + esc(err.message || '加载失败') + '</div>';
        }
    }

    async function loadReviewEventsMobile(box, tradeDate) {
        var host = box.querySelector('#mReviewEventsBox');
        if (!host) return;
        try {
            var res = await win.MApi.get('/api/market_review/events/daily?trade_date=' + encodeURIComponent(tradeDate) + '&horizon_days=7', { skipRedirect: true });
            var pack = (res && res.data) ? res.data : {};
            var rs = pack.restricted || {};
            var ipo = pack.ipo || {};
            var ext = pack.external || {};
            var pairs = [];
            pairs.push(['未来7日解禁', (rs.total_count || 0) + ' 家 · ' + fmtNum(rs.total_value_yi) + ' 亿']);
            pairs.push(['未来7日新股', (ipo.count || 0) + ' 只']);
            (ext.fx || []).filter(function (x) { return x.symbol === 'USD/CNY' || x.symbol === 'EUR/CNY' || x.symbol === 'HKD/CNY'; }).forEach(function (x) {
                pairs.push([x.symbol, fmtNum(x.price, 4)]);
            });
            (ext.hk_indexes || []).slice(0, 4).forEach(function (x) {
                pairs.push([x.name || x.code, fmtNum(x.close) + (x.change_percent != null ? (' · ' + (Number(x.change_percent) > 0 ? '+' : '') + fmtNum(x.change_percent) + '%') : '')]);
            });
            host.innerHTML = '<summary class="m-card-title">事件日历与外部变量</summary>' + kvRows(pairs);
        } catch (err) {
            host.innerHTML = '<summary class="m-card-title">事件日历与外部变量</summary><div class="m-state-desc">' + esc(err.message || '加载失败') + '</div>';
        }
    }

    async function loadReviewSmc(box, tradeDate) {
        var smcBox = box.querySelector('#mReviewSmcBox');
        if (!smcBox) return;
        try {
            var q = new URLSearchParams({
                trade_date: tradeDate,
                exclude_st: 'true',
                market_type: 'CN',
                period: 'daily',
                page: '1',
                page_size: '80'
            });
            var res = await win.MApi.get('/api/market_review/smc-trade-grade?' + q.toString(), { skipRedirect: true });
            var pack = (res && res.data) ? res.data : res;
            var items = (pack && Array.isArray(pack.items)) ? pack.items : win.MParse.pickList(res);
            if (!items.length) {
                smcBox.innerHTML = '<div class="m-card-title" style="margin-bottom:8px;">交易级 SMC</div><div class="m-state-desc">当日无交易级事件</div>';
                return;
            }
            var byCode = {};
            items.forEach(function (r) {
                var code = String((r && r.code) || '').trim();
                if (code) byCode[code] = r;
            });
            smcBox.innerHTML = '<div class="m-card-title" style="margin-bottom:8px;">交易级 SMC · ' + items.length + ' 条</div>' +
                items.map(function (r) {
                    var extra = [r.trade_grade, r.trade_side_label || r.trade_side, r.event_key_label || r.event_key].filter(Boolean).join(' · ');
                    return reviewStockRowHtml(r, extra);
                }).join('');
            bindReviewObserve(smcBox, byCode, true);
        } catch (err) {
            smcBox.innerHTML = '<div class="m-card-title" style="margin-bottom:8px;">交易级 SMC</div><div class="m-state-desc">' + esc(err.message || '加载失败') + '</div>';
        }
    }

    // 5. 每日 / 周 / 月复盘
    async function loadDailyReview(box) {
        var sub = renderSubBar(
            chip(subState.reviewKind === 'day', 'data-rknd', 'day', '日复盘') +
            chip(subState.reviewKind === 'week', 'data-rknd', 'week', '周复盘') +
            chip(subState.reviewKind === 'month', 'data-rknd', 'month', '月复盘') +
            '<input type="date" id="mReviewDateInput" class="m-date-input" value="' + esc(subState.reviewDate) + '">'
        );
        sub.querySelectorAll('[data-rknd]').forEach(function (b) {
            b.addEventListener('click', function () {
                subState.reviewKind = b.dataset.rknd;
                loadModule('market-review');
            });
        });
        var inp = sub.querySelector('#mReviewDateInput');
        if (inp) {
            inp.addEventListener('change', function () {
                subState.reviewDate = inp.value;
                loadModule('market-review');
            });
        }

        win.MUI.renderSkeleton(box, 4, 'cards');
        var prefetchedDaily = null;
        try {
            if (!subState.reviewDateSynced) {
                try {
                    var latestRes = prefetchedDaily = await win.MApi.get('/api/market_review/daily?trade_date=' + encodeURIComponent(subState.reviewDate), { skipRedirect: true });
                    var resolved = (latestRes && (latestRes.resolved_trade_date || (latestRes.data && latestRes.data.trade_date))) || '';
                    if (resolved) subState.reviewDate = String(resolved).slice(0, 10);
                    if (inp && subState.reviewDate) inp.value = subState.reviewDate;
                } catch (_) {}
                subState.reviewDateSynced = true;
            }
            if (subState.reviewKind === 'week' || subState.reviewKind === 'month') {
                var pres = await win.MApi.get(
                    '/api/market_review/period?type=' + encodeURIComponent(subState.reviewKind) +
                    '&date=' + encodeURIComponent(subState.reviewDate),
                    { skipRedirect: true }
                );
                var pd = (pres && pres.data) ? pres.data : pres;
                if (!pd || typeof pd !== 'object') {
                    win.MUI.renderEmpty(box, '该区间暂无复盘报告');
                    return;
                }
                await loadReviewObserved();
                box.innerHTML = renderPeriodReview(pd);
                bindReviewObserve(box, reviewRowsMap(pd.stock_startup && pd.stock_startup.rows), false);
                bindReviewSave(box);
                await loadReviewVerifyPeriod(box, subState.reviewKind, subState.reviewDate);
                return;
            }
            var res = prefetchedDaily || await win.MApi.get('/api/market_review/daily?trade_date=' + encodeURIComponent(subState.reviewDate), { skipRedirect: true });
            var d = (res && res.data) ? res.data : res;
            if (!d || typeof d !== 'object') {
                win.MUI.renderEmpty(box, '当日暂无复盘报告');
                return;
            }
            var resolvedDay = (res && res.resolved_trade_date) || d.trade_date || subState.reviewDate;
            if (resolvedDay) {
                subState.reviewDate = String(resolvedDay).slice(0, 10);
                if (inp) inp.value = subState.reviewDate;
            }
            var fallbackNote = (res && res.fallback_used)
                ? '<div class="m-card"><div class="m-state-desc">所选日期暂无快照，已显示 ' + esc(subState.reviewDate) + ' 的复盘。</div></div>'
                : '';
            await loadReviewObserved();
            box.innerHTML = fallbackNote + renderDailyReview(d);
            bindReviewObserve(box, reviewRowsMap(d.mainline_json && d.mainline_json.stock_startup && d.mainline_json.stock_startup.rows), false);
            bindReviewSave(box);
            await Promise.all([
                loadReviewVerifyDaily(box, subState.reviewDate),
                loadReviewExtrasMobile(box, subState.reviewDate),
                loadReviewJournalMobile(box, subState.reviewDate),
                loadReviewEventsMobile(box, subState.reviewDate),
                loadReviewSmc(box, subState.reviewDate)
            ]);
        } catch (err) {
            if (err && err.status === 404) {
                win.MUI.renderEmpty(box, subState.reviewKind === 'day' ? '当日暂无复盘报告' : '该区间暂无复盘快照', err.message || '');
                return;
            }
            win.MUI.renderError(box, err.message, function () { loadModule('market-review'); });
        }
    }

    // 6. RS 强度评分
    function renderRsList(box, market) {
        box.innerHTML = '<div id="mRsList"></div>';
        var listBox = box.querySelector('#mRsList');
        win.MUI.createBatchList({
            container: listBox,
            items: subState.rsItems,
            batchSize: 30,
            renderItem: function (s) {
                var code = s.code || s.stock_code || '';
                var name = s.name || s.stock_name || code;
                var rs = s.rs_rating != null ? s.rs_rating : s.score;
                var href = '/m/stock_rs_trace.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name) +
                    (market === 'HK' ? '&market=hk' : '');
                var card = doc.createElement('a');
                card.className = 'm-quote-row';
                card.href = href;
                card.innerHTML =
                    '<div style="min-width:0"><div class="m-quote-name">' + esc(name) + '</div><div class="m-quote-code m-num">' + esc(code) + '</div></div>' +
                    '<div class="m-quote-mid"><div class="m-quote-price m-num">' +
                    (s.rs_raw != null ? win.MFormat.price(s.rs_raw, 2) : (s.close != null ? win.MFormat.price(s.close) : win.MFormat.price(s.price))) +
                    '</div>' +
                    (s.strength_label ? ('<div class="m-quote-sub">' + esc(s.strength_label) + '</div>') : '<div class="m-quote-sub">原始强度</div>') + '</div>' +
                    '<div class="m-pct-box m-num m-pill-gold">RS ' + win.MFormat.price(rs, 0) + '</div>';
                return card;
            }
        });
        if (subState.rsItems.length < subState.rsTotal) {
            var more = doc.createElement('button');
            more.type = 'button';
            more.className = 'm-btn m-btn-ghost m-btn-block';
            more.textContent = '加载更多 (' + subState.rsItems.length + '/' + subState.rsTotal + ')';
            more.addEventListener('click', function () {
                subState.rsPage += 1;
                loadRsRating(box, true);
            });
            box.appendChild(more);
        }
    }

    async function loadRsRating(box, append) {
        var market = subState.rsMarket === 'HK' ? 'HK' : 'CN';
        if (!append) {
            subState.rsPage = 1;
            subState.rsItems = [];
            subState.rsTotal = 0;
        }
        var sub = renderSubBar(
            '<button type="button" class="m-chip' + (market === 'CN' ? ' active' : '') + '" data-rm="CN">A股</button>' +
            '<button type="button" class="m-chip' + (market === 'HK' ? ' active' : '') + '" data-rm="HK">港股</button>'
        );
        sub.querySelectorAll('[data-rm]').forEach(function (b) {
            b.addEventListener('click', function () {
                subState.rsMarket = b.dataset.rm;
                loadModule('rs-rating');
            });
        });
        if (!append) win.MUI.renderSkeleton(box, 5, 'cards');
        try {
            var pageSize = 60;
            var res = await win.MApi.get('/api/analysis/rs-ratings?market=' + encodeURIComponent(market) + '&page=' + subState.rsPage + '&page_size=' + pageSize, { skipRedirect: true });
            var list = win.MParse.pickList(res);
            subState.rsTotal = (res && (res.total || (res.data && res.data.total))) || (append ? subState.rsItems.length + list.length : list.length);
            if (!append && !list.length) {
                win.MUI.renderEmpty(box, '暂无 RS 强度数据');
                return;
            }
            subState.rsItems = append ? subState.rsItems.concat(list) : list;
            if (list.length >= pageSize && subState.rsTotal <= subState.rsItems.length) {
                subState.rsTotal = subState.rsItems.length + 1;
            }
            renderRsList(box, market);
        } catch (err) {
            win.MUI.renderError(box, err.message, function () { loadModule('rs-rating'); });
        }
    }

    async function loadStockAi(box) {
        renderSubBar('');
        box.innerHTML =
            '<div class="m-card">' +
                '<div class="m-card-title" style="margin-bottom:8px;">个股分析</div>' +
                '<div class="m-field"><label class="m-label">股票代码或名称</label>' +
                '<input class="m-input" id="mAnaStockQuery" placeholder="如 600519"></div>' +
                '<button type="button" class="m-btn m-btn-gold m-btn-block" id="mAnaStockGo">打开个股分析</button>' +
            '</div><div id="mAnaStockHits"></div>';
        var go = async function () {
            var q = (doc.getElementById('mAnaStockQuery').value || '').trim();
            if (!q) return;
            if (/^\d{5,6}$/.test(q)) {
                win.location.href = '/m/stock.html?code=' + encodeURIComponent(q);
                return;
            }
            try {
                var data = await win.MApi.get('/api/stock/list?query=' + encodeURIComponent(q) + '&limit=15', { skipRedirect: true });
                var list = (data && Array.isArray(data.data)) ? data.data : win.MParse.pickList(data);
                var hits = doc.getElementById('mAnaStockHits');
                if (!list.length) {
                    win.MUI.renderEmpty(hits, '未找到匹配股票');
                    return;
                }
                hits.innerHTML = list.map(function (s) {
                    return '<a class="m-quote-row" href="/m/stock.html?code=' + encodeURIComponent(s.code) + '&name=' + encodeURIComponent(s.name || s.code) + '">' +
                        '<div><div class="m-quote-name">' + esc(s.name || s.code) + '</div><div class="m-quote-code m-num">' + esc(s.code) + '</div></div></a>';
                }).join('');
            } catch (err) {
                win.MUI.toast(err.message, 'error');
            }
        };
        doc.getElementById('mAnaStockGo').addEventListener('click', go);
    }

    var MOBILE_QUICK_INDICES = [
        { code: '000001', name: '上证' },
        { code: '399001', name: '深成' },
        { code: '399006', name: '创业板' },
        { code: '000300', name: '沪深300' },
        { code: '000016', name: '上证50' },
        { code: '000905', name: '中证500' },
        { code: '000852', name: '中证1000' },
        { code: '000688', name: '科创50' }
    ];

    function renderIndexSubBar(activeKind) {
        var sub = renderSubBar(
            '<button type="button" class="m-chip' + (activeKind === 'market' ? ' active' : '') + '" data-ik="market" data-perm="channel.analyze.tab.index">大盘宽基</button>' +
            '<button type="button" class="m-chip' + (activeKind === 'industry' ? ' active' : '') + '" data-ik="industry" data-perm="channel.analyze.tab.industry_index">行业指数</button>' +
            '<button type="button" class="m-chip' + (activeKind === 'concept' ? ' active' : '') + '" data-ik="concept" data-perm="channel.analyze.tab.concept_index">概念指数</button>'
        );
        sub.querySelectorAll('[data-ik]').forEach(function (b) {
            b.addEventListener('click', function () {
                subState.indexKind = b.getAttribute('data-ik') || 'market';
                loadModule('index-ai');
            });
        });
        if (win.PermissionEngine && typeof win.PermissionEngine.applyToPage === 'function') {
            try { win.PermissionEngine.applyToPage(); } catch (_) {}
        }
    }

    function resolveMobileIndexKind(preferred) {
        var order = [
            { kind: 'market', perm: 'channel.analyze.tab.index' },
            { kind: 'industry', perm: 'channel.analyze.tab.industry_index' },
            { kind: 'concept', perm: 'channel.analyze.tab.concept_index' }
        ];
        var pe = win.PermissionEngine;
        var hasPerm = function (code) {
            if (!pe || typeof pe.has !== 'function') return true;
            if (!pe._initialized && (!pe.permissions || !pe.permissions.size)) return true;
            return !!pe.has(code);
        };
        var allowed = order.filter(function (o) { return hasPerm(o.perm); });
        if (!allowed.length) return preferred || 'market';
        var hit = allowed.find(function (o) { return o.kind === preferred; });
        return hit ? hit.kind : allowed[0].kind;
    }

    async function loadIndexAi(box) {
        var rawKind = subState.indexKind === 'industry' || subState.indexKind === 'concept' ? subState.indexKind : 'market';
        var kind = resolveMobileIndexKind(rawKind);
        subState.indexKind = kind;
        renderIndexSubBar(kind);
        if (kind === 'industry' || kind === 'concept') {
            return loadBoardIndexAi(box, kind, true);
        }
        var quickHtml = MOBILE_QUICK_INDICES.map(function (it) {
            return '<button type="button" class="m-chip" data-idx-code="' + it.code + '">' + esc(it.name) + '</button>';
        }).join('');
        box.innerHTML =
            '<div class="m-card">' +
                '<div class="m-card-title" style="margin-bottom:8px;">大盘宽基指数</div>' +
                '<div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px;" id="mAnaQuickIdx">' + quickHtml + '</div>' +
                '<div class="m-field"><label class="m-label">指数代码</label>' +
                '<input class="m-input" id="mAnaIndexQuery" placeholder="如 000001、000300" value="000001"></div>' +
                '<button type="button" class="m-btn m-btn-gold m-btn-block" id="mAnaIndexGo">打开指数分析</button>' +
            '</div>';
        box.querySelectorAll('#mAnaQuickIdx [data-idx-code]').forEach(function (btn) {
            btn.addEventListener('click', function () {
                var c = btn.getAttribute('data-idx-code') || '000001';
                var inp = doc.getElementById('mAnaIndexQuery');
                if (inp) inp.value = c;
                win.location.href = '/m/index_detail.html?code=' + encodeURIComponent(c);
            });
        });
        doc.getElementById('mAnaIndexGo').addEventListener('click', function () {
            var q = (doc.getElementById('mAnaIndexQuery').value || '000001').trim();
            win.location.href = '/m/index_detail.html?code=' + encodeURIComponent(q);
        });
    }

    async function loadBoardIndexAi(box, kind, keepSubBar) {
        if (!keepSubBar) renderIndexSubBar(kind);
        win.MUI.renderSkeleton(box, 5, 'cards');
        try {
            var listUrl = kind === 'concept'
                ? '/api/market/concept_board/list?board_code_source=tonghuashun'
                : '/api/market/industry_board/list?board_code_source=tonghuashun';
            var res = await win.MApi.get(listUrl, { skipRedirect: true });
            var list = win.MParse.pickList(res);
            if (!list.length) {
                win.MUI.renderEmpty(box, '暂无板块列表');
                return;
            }
            box.innerHTML = '';
            win.MUI.createBatchList({
                container: box,
                items: list,
                batchSize: 30,
                renderItem: function (b) {
                    var name = b.board_name || b.name || b.board_code || '--';
                    var code = b.board_code || b.code || '';
                    var pct = b.change_percent != null ? b.change_percent : b.pct_chg;
                    var a = doc.createElement('a');
                    a.className = 'm-quote-row';
                    a.href = '/m/board_detail.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name) +
                        '&kind=' + encodeURIComponent(kind) + '&board_code_source=tonghuashun';
                    a.innerHTML =
                        '<div style="min-width:0"><div class="m-quote-name">' + esc(name) + '</div><div class="m-quote-code m-num">' + esc(code) + '</div></div>' +
                        '<div class="m-quote-mid"></div>' +
                        '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(pct) + '">' + win.MFormat.pct(pct) + '</div>';
                    return a;
                }
            });
        } catch (err) {
            win.MUI.renderError(box, err.message, function () { loadModule(kind === 'concept' ? 'concept-index' : 'industry-index'); });
        }
    }

    async function loadTechnical(box) {
        renderSubBar('');
        box.innerHTML =
            '<div class="m-card">' +
                '<div class="m-card-title" style="margin-bottom:8px;">技术工具 · 阻力支撑</div>' +
                '<div class="m-field"><label class="m-label">股票代码</label>' +
                '<input class="m-input" id="mAnaTechCode" placeholder="如 600519" value="' + esc(subState.techCode) + '"></div>' +
                '<button type="button" class="m-btn m-btn-gold m-btn-block" id="mAnaTechGo">计算关位</button>' +
            '</div><div id="mAnaTechResult"></div>';
        doc.getElementById('mAnaTechGo').addEventListener('click', async function () {
            var code = (doc.getElementById('mAnaTechCode').value || '').trim();
            var out = doc.getElementById('mAnaTechResult');
            if (!code) return;
            subState.techCode = code;
            win.MUI.renderSkeleton(out, 4, 'lines');
            try {
                var res = await win.MApi.get('/api/analysis/levels/' + encodeURIComponent(code), { skipRedirect: true, timeoutMs: 60000 });
                if (res && res.success === false) {
                    win.MUI.renderError(out, res.message || '关位计算失败');
                    return;
                }
                var data = (res && res.data) ? res.data : res;
                var supports = Array.isArray(data.support_levels) ? data.support_levels : [];
                var resists = Array.isArray(data.resistance_levels) ? data.resistance_levels : [];
                var vp = data.volume_profile || {};
                function lvPrice(x) {
                    if (x == null) return '--';
                    if (typeof x === 'object') return win.MFormat.price(x.price != null ? x.price : x.level);
                    return win.MFormat.price(x);
                }
                if (data.nearest_support == null && data.nearest_resistance == null && !supports.length && !resists.length) {
                    win.MUI.renderEmpty(out, '暂无关位结果');
                    return;
                }
                out.innerHTML =
                    '<div class="m-card">' +
                        '<div class="m-card-title" style="margin-bottom:8px;">阻力支撑 · ' + esc(code) + '</div>' +
                        '<div class="m-kv-list">' +
                            '<div class="m-kv-item"><span class="m-kv-key">现价</span><span class="m-kv-val m-num">' + win.MFormat.price(data.current_price) + '</span></div>' +
                            '<div class="m-kv-item"><span class="m-kv-key">近端支撑</span><span class="m-kv-val m-num">' + win.MFormat.price(data.nearest_support) + '</span></div>' +
                            '<div class="m-kv-item"><span class="m-kv-key">近端阻力</span><span class="m-kv-val m-num">' + win.MFormat.price(data.nearest_resistance) + '</span></div>' +
                            (vp.poc != null ? '<div class="m-kv-item"><span class="m-kv-key">VP POC</span><span class="m-kv-val m-num">' + win.MFormat.price(vp.poc) + '</span></div>' : '') +
                            (vp.vah != null ? '<div class="m-kv-item"><span class="m-kv-key">VP VAH</span><span class="m-kv-val m-num">' + win.MFormat.price(vp.vah) + '</span></div>' : '') +
                            (vp.val != null ? '<div class="m-kv-item"><span class="m-kv-key">VP VAL</span><span class="m-kv-val m-num">' + win.MFormat.price(vp.val) + '</span></div>' : '') +
                        '</div>' +
                        (supports.length ? '<div class="m-pa-sub-title" style="margin-top:10px;">支撑</div>' + supports.slice(0, 8).map(function (x, i) {
                            return '<div class="m-kv-item"><span class="m-kv-key">支撑' + (i + 1) + '</span><span class="m-kv-val m-num">' + lvPrice(x) + '</span></div>';
                        }).join('') : '') +
                        (resists.length ? '<div class="m-pa-sub-title" style="margin-top:10px;">阻力</div>' + resists.slice(0, 8).map(function (x, i) {
                            return '<div class="m-kv-item"><span class="m-kv-key">阻力' + (i + 1) + '</span><span class="m-kv-val m-num">' + lvPrice(x) + '</span></div>';
                        }).join('') : '') +
                        '<a class="m-btn m-btn-ghost m-btn-block" style="margin-top:10px;" href="/m/stock.html?code=' + encodeURIComponent(code) + '">打开个股详情</a>' +
                    '</div>';
            } catch (err) {
                win.MUI.renderError(out, err.message);
            }
        });
    }

    var TAB_ALIASES = {
        'industry-index-ai': 'index-ai',
        'concept-index-ai': 'index-ai',
        'industry-index': 'index-ai',
        'concept-index': 'index-ai',
        'technical-tools': 'technical'
    };

    function loadModule(tab) {
        if (tab === 'industry-index' || tab === 'industry-index-ai') {
            subState.indexKind = 'industry';
        } else if (tab === 'concept-index' || tab === 'concept-index-ai') {
            subState.indexKind = 'concept';
        }
        tab = TAB_ALIASES[tab] || tab;
        currentTab = tab;
        var activeBtn = null;
        doc.querySelectorAll('#mAnaTabs [data-tab]').forEach(function (b) {
            var isAct = b.dataset.tab === tab;
            b.classList.toggle('active', isAct);
            if (isAct) activeBtn = b;
        });
        if (activeBtn && typeof activeBtn.scrollIntoView === 'function') {
            try { activeBtn.scrollIntoView({ inline: 'center', behavior: 'smooth', block: 'nearest' }); } catch (_) {}
        }
        var box = doc.getElementById('mAnaContainer');
        if (!box) return;
        if (tab !== 'market-analysis') disposeFlowChart();
        if (tab === 'board-analysis') return loadBoardAnalysis(box);
        if (tab === 'stock-ai') return loadStockAi(box);
        if (tab === 'index-ai') return loadIndexAi(box);
        if (tab === 'industry-index') return loadBoardIndexAi(box, 'industry');
        if (tab === 'concept-index') return loadBoardIndexAi(box, 'concept');
        if (tab === 'leader-mid') return loadLeaderMid(box);
        if (tab === 'market-analysis') return loadMarketAnalysis(box);
        if (tab === 'rotation') return loadRotation(box);
        if (tab === 'market-review') return loadDailyReview(box);
        if (tab === 'rs-rating') return loadRsRating(box);
        if (tab === 'technical') return loadTechnical(box);
        return loadBoardAnalysis(box);
    }

    doc.addEventListener('DOMContentLoaded', function () {
        var params = new URLSearchParams(win.location.search || '');
        var ch = params.get('channel');
        var tab = params.get('tab');
        // 兼容桌面深链 ?channel=trade&tab=trade-observe / recommend
        if (ch === 'trade' || tab === 'trade-observe' || tab === 'recommend') {
            var targetTab = tab === 'recommend' ? 'recommend' : 'observe';
            win.location.replace('/m/trade.html?tab=' + targetTab);
            return;
        }

        win.MShell.mountPrimary({ activeTab: 'more', title: '分析' });

        doc.querySelectorAll('#mAnaTabs [data-tab]').forEach(function (btn) {
            btn.addEventListener('click', function () { loadModule(btn.dataset.tab); });
        });

        loadModule(tab || 'board-analysis');
    });
})(window, document);
