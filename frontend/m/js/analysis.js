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
        rotationKind: 'industry',
        rsMarket: 'CN',
        reviewDate: win.MParse.localDate()
    };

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
                var pa = Number(a.change_percent != null ? a.change_percent : a.pct_chg) || -999;
                var pb = Number(b.change_percent != null ? b.change_percent : b.pct_chg) || -999;
                return pb - pa;
            }).slice(0, 50);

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
                            '<button type="button" class="m-chip m-ana-signal" style="flex:1">策略信号</button>' +
                        '</div>';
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
            var res = await win.MApi.get('/api/analysis/board-signals?' + q.toString(), { skipRedirect: true });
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
                html += '<div class="m-kv-list">' + hits.slice(0, 30).map(function (h) {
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
                    return href
                        ? ('<a class="m-kv-item" href="' + href + '" style="flex-direction:column;align-items:stretch;gap:2px;">' + inner + '</a>')
                        : ('<div class="m-kv-item" style="flex-direction:column;align-items:stretch;gap:2px;">' + inner + '</div>');
                }).join('') + '</div>';
            }

            drawer.setContent(html);
        } catch (err) {
            drawer.setContent('<div class="m-state-desc" style="color:#f23645">' + esc(err.message || '分析失败') + '</div>');
        }
    }

    // 2. 领涨中军
    async function loadLeaderMid(box) {
        var sub = renderSubBar(
            '<button type="button" class="m-chip' + (subState.boardKind === 'industry' ? ' active' : '') + '" data-bk="industry">行业</button>' +
            '<button type="button" class="m-chip' + (subState.boardKind === 'concept' ? ' active' : '') + '" data-bk="concept">概念</button>'
        );
        sub.querySelectorAll('[data-bk]').forEach(function (b) {
            b.addEventListener('click', function () {
                subState.boardKind = b.dataset.bk;
                loadModule('leader-mid');
            });
        });
        win.MUI.renderSkeleton(box, 5, 'cards');
        try {
            var q = new URLSearchParams({
                board_kind: subState.boardKind || 'industry',
                board_code: 'all',
                limit: '60'
            });
            var res = await win.MApi.get('/api/analysis/leader-mid-signals?' + q.toString(), { skipRedirect: true });
            var payload = (res && res.data && !Array.isArray(res.data)) ? res.data : res;
            var list = win.MParse.pickList(payload && payload.items ? payload : res);
            if (!list.length) {
                win.MUI.renderEmpty(box, '暂无领涨中军信号');
                return;
            }
            box.innerHTML = '';
            win.MUI.createBatchList({
                container: box,
                items: list,
                batchSize: 30,
                renderItem: function (s) {
                    var code = s.code || s.stock_code || '';
                    var name = s.name || s.stock_name || code;
                    var pct = s.change_percent != null ? s.change_percent : s.pct_chg;
                    var card = doc.createElement('div');
                    card.className = 'm-card';
                    card.innerHTML =
                        '<a href="/m/stock.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name) + '" style="display:flex;justify-content:space-between;align-items:center;gap:8px;">' +
                            '<div style="min-width:0"><div style="font-size:15px;font-weight:700">' + esc(name) + ' <span class="m-num" style="font-size:12px;color:var(--m-text-muted)">' + esc(code) + '</span></div>' +
                            '<div style="display:flex;gap:6px;margin-top:4px;">' +
                                ((s.board_role_label || s.role) ? '<span class="m-badge m-pill-gold">' + esc(s.board_role_label || s.role) + '</span>' : '') +
                                ((s.board_labels || s.board_name) ? '<span class="m-badge m-pill-blue">' + esc(s.board_labels || s.board_name) + '</span>' : '') +
                            '</div></div>' +
                            '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(pct) + '">' + win.MFormat.pct(pct) + '</div>' +
                        '</a>';
                    return card;
                }
            });
        } catch (err) {
            win.MUI.renderError(box, err.message, function () { loadModule('leader-mid'); });
        }
    }

    // 3. 大盘与资金排行
    async function loadMarketAnalysis(box) {
        var sub = renderSubBar(
            '<button type="button" class="m-chip' + (subState.flowKind === 'board' ? ' active' : '') + '" data-fk="board">板块资金排行</button>' +
            '<button type="button" class="m-chip' + (subState.flowKind === 'stock' ? ' active' : '') + '" data-fk="stock">个股资金排行</button>'
        );
        sub.querySelectorAll('[data-fk]').forEach(function (b) {
            b.addEventListener('click', function () {
                subState.flowKind = b.dataset.fk;
                loadModule('market-analysis');
            });
        });

        win.MUI.renderSkeleton(box, 5, 'cards');
        try {
            var url = subState.flowKind === 'board'
                ? '/api/board_fund_flow/rank?board_kind=industry&period=day'
                : '/api/stock_fund_flow/rank?period=day&sides=50';
            var res = await win.MApi.get(url, { skipRedirect: true });
            var list = win.MParse.pickList(res);
            if (!list.length) {
                win.MUI.renderEmpty(box, '暂无资金排行数据');
                return;
            }
            list = list.slice().sort(function (a, b) {
                return Number(win.MParse.netInflow(b) || 0) - Number(win.MParse.netInflow(a) || 0);
            });
            box.innerHTML = '<div class="m-card" style="padding:0;overflow:hidden;">' + list.slice(0, 50).map(function (it) {
                var name = it.board_name || it.name || it.stock_name || '--';
                var code = it.board_code || it.code || it.stock_code || '';
                var net = win.MParse.netInflow(it);
                var pct = it.change_percent != null ? it.change_percent : it.pct_chg;
                var href = subState.flowKind === 'board'
                    ? ('/m/board_detail.html?code=' + encodeURIComponent(code || name) + '&name=' + encodeURIComponent(name))
                    : ('/m/stock.html?code=' + encodeURIComponent(code) + '&name=' + encodeURIComponent(name));
                return '<a class="m-quote-row" href="' + href + '">' +
                    '<div style="min-width:0"><div class="m-quote-name">' + esc(name) + '</div><div class="m-quote-code m-num">' + esc(code) + '</div></div>' +
                    '<div class="m-quote-mid"><div class="m-num ' + win.MFormat.trendClass(net) + '" style="font-size:13px;font-weight:700">' + win.MFormat.amount(net) + '</div><div class="m-quote-sub">主力净流入</div></div>' +
                    '<div class="m-pct-box m-num ' + win.MFormat.trendBgClass(pct) + '">' + win.MFormat.pct(pct) + '</div>' +
                '</a>';
            }).join('') + '</div>';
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

    // 5. 每日复盘
    async function loadDailyReview(box) {
        var sub = renderSubBar(
            '<input type="date" id="mReviewDateInput" class="m-input" style="min-height:34px;padding:4px 10px;width:auto;" value="' + esc(subState.reviewDate) + '">'
        );
        var inp = sub.querySelector('#mReviewDateInput');
        if (inp) {
            inp.addEventListener('change', function () {
                subState.reviewDate = inp.value;
                loadModule('market-review');
            });
        }

        win.MUI.renderSkeleton(box, 4, 'cards');
        try {
            var res = await win.MApi.get('/api/market_review/daily?trade_date=' + encodeURIComponent(subState.reviewDate), { skipRedirect: true });
            var d = (res && res.data) ? res.data : res;
            if (!d || typeof d !== 'object') {
                win.MUI.renderEmpty(box, '当日暂无复盘报告');
                return;
            }
            var summary = d.viewpoint_md || d.summary || d.conclusion || d.market_summary || '';
            var skipKeys = {
                summary: 1, conclusion: 1, market_summary: 1, viewpoint_md: 1, advice_md: 1,
                markdown: 1, id: 1
            };
            var preferKeys = [
                'trade_date', 'season', 'vol_trillion', 'vol_delta_yi', 'limit_up_count', 'cb_count',
                'height', 'prev_cb_return', 'lo_value', 'hi_value', 'sp_value',
                'lo_percentile', 'hi_percentile', 'sp_percentile', 'limit_source'
            ];
            var seen = {};
            var entries = [];
            preferKeys.forEach(function (k) {
                if (d[k] != null && d[k] !== '' && typeof d[k] !== 'object') {
                    entries.push([k, d[k]]);
                    seen[k] = true;
                }
            });
            Object.entries(d).forEach(function (kv) {
                if (seen[kv[0]] || skipKeys[kv[0]]) return;
                if (kv[1] == null || kv[1] === '' || typeof kv[1] === 'object') return;
                entries.push(kv);
            });
            entries = entries.slice(0, 16);
            box.innerHTML =
                (summary ? '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">复盘核心结论</div><div style="font-size:13px;line-height:1.65;white-space:pre-wrap;">' + esc(summary) + '</div></div>' : '') +
                '<div class="m-card"><div class="m-card-title" style="margin-bottom:8px;">复盘关键指标</div><div class="m-kv-list">' +
                entries.map(function (kv) {
                    var shown = typeof kv[1] === 'boolean' ? (kv[1] ? '是' : '否') : kv[1];
                    if (kv[0] === 'limit_source') {
                        shown = shown === 'em_zt_pool' ? '东方财富涨停池' : (shown === 'hist_proxy' ? '日终涨幅代理' : shown);
                    }
                    return '<div class="m-kv-item"><span class="m-kv-key">' + esc(labelOf(kv[0])) + '</span><span class="m-kv-val m-num">' + esc(shown) + '</span></div>';
                }).join('') + '</div></div>';
        } catch (err) {
            win.MUI.renderError(box, err.message, function () { loadModule('market-review'); });
        }
    }

    // 6. RS 强度评分
    async function loadRsRating(box) {
        var market = subState.rsMarket === 'HK' ? 'HK' : 'CN';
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
        win.MUI.renderSkeleton(box, 5, 'cards');
        try {
            var res = await win.MApi.get('/api/analysis/rs-ratings?market=' + encodeURIComponent(market) + '&page=1&page_size=60', { skipRedirect: true });
            var list = win.MParse.pickList(res);
            if (!list.length) {
                win.MUI.renderEmpty(box, '暂无 RS 强度数据');
                return;
            }
            box.innerHTML = '';
            win.MUI.createBatchList({
                container: box,
                items: list,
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
        } catch (err) {
            win.MUI.renderError(box, err.message, function () { loadModule('rs-rating'); });
        }
    }

    function loadModule(tab) {
        currentTab = tab;
        doc.querySelectorAll('#mAnaTabs [data-tab]').forEach(function (b) {
            b.classList.toggle('active', b.dataset.tab === tab);
        });
        var box = doc.getElementById('mAnaContainer');
        if (!box) return;
        if (tab === 'board-analysis') return loadBoardAnalysis(box);
        if (tab === 'leader-mid') return loadLeaderMid(box);
        if (tab === 'market-analysis') return loadMarketAnalysis(box);
        if (tab === 'rotation') return loadRotation(box);
        if (tab === 'market-review') return loadDailyReview(box);
        if (tab === 'rs-rating') return loadRsRating(box);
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
