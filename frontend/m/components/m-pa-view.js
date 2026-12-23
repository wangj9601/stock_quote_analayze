/**
 * 移动端公共价格行为组件（m-pa-view.js）
 * 消费指数 / 行业 / 概念 / 个股 analysis-bundle 的同一套价格行为字段。
 */
(function (win, doc) {
    'use strict';

    function fmt() {
        return win.MFormat || {
            escapeHtml: function (s) {
                return String(s == null ? '' : s)
                    .replace(/&/g, '&amp;')
                    .replace(/</g, '&lt;')
                    .replace(/>/g, '&gt;')
                    .replace(/"/g, '&quot;');
            },
            price: function (v, d) {
                var n = Number(v);
                if (!isFinite(n)) return '--';
                return n.toFixed(typeof d === 'number' ? d : 2);
            },
            pct: function (v) {
                var n = Number(v);
                if (!isFinite(n)) return '--';
                return (n > 0 ? '+' : '') + n.toFixed(2) + '%';
            },
            trendClass: function (v) {
                var n = Number(v);
                if (!isFinite(n) || n === 0) return 'm-flat';
                return n > 0 ? 'm-up' : 'm-down';
            }
        };
    }

    function esc(s) {
        return fmt().escapeHtml(s);
    }

    function foldItems(items, expanded, foldLimit) {
        var list = Array.isArray(items) ? items : [];
        var limit = foldLimit == null ? 5 : Number(foldLimit);
        if (!isFinite(limit) || limit < 1) limit = 5;
        if (expanded || list.length <= limit) return list.slice();
        return list.slice(0, limit);
    }

    function buildIndexBundleQuery(opts) {
        var o = opts || {};
        var q = new URLSearchParams();
        if (o.code) q.set('code', String(o.code));
        if (o.useRealtime) {
            q.set('use_realtime', 'true');
            return q;
        }
        q.set('use_realtime', 'false');
        if (o.date) q.set('date', String(o.date));
        return q;
    }

    function sectionError(section, fallback) {
        return (section && section.error) || fallback || '该分析暂不可用';
    }

    function okSection(section) {
        return !!(section && section.ok === true);
    }

    function payloadOf(section) {
        if (!section) return {};
        return section.payload || section.data || section;
    }

    var PATTERN_LABELS = {
        double_bottom: '双底',
        double_top: '双顶',
        head_shoulders_top: '头肩顶',
        head_shoulders_bottom: '头肩底',
        ascending_triangle: '上升三角',
        descending_triangle: '下降三角',
        symmetrical_triangle: '对称三角',
        rising_wedge: '上升楔形',
        falling_wedge: '下降楔形',
        bull_flag: '上升旗形',
        bear_flag: '下降旗形',
        cup_with_handle: '带柄茶杯',
        kangaroo_tail_bullish: '看涨袋鼠尾',
        kangaroo_tail_bearish: '看跌袋鼠尾',
        range_box: '箱体震荡'
    };

    function trendLabel(v, label) {
        if (label) return String(label);
        var s = String(v || '').toLowerCase();
        if (s === 'up' || s === 'bullish' || s === 'bull' || s === 'uptrend') return '上升趋势';
        if (s === 'down' || s === 'bearish' || s === 'bear' || s === 'downtrend') return '下降趋势';
        if (s === 'range' || s === 'sideways' || s === 'neutral' || s === 'transition') return '震荡';
        return v ? String(v) : '--';
    }

    function dirLabel(v) {
        var s = String(v || '').toLowerCase();
        if (s === 'bullish' || s === 'up' || s === 'long' || s === 'buy') return '看涨';
        if (s === 'bearish' || s === 'down' || s === 'short' || s === 'sell') return '看跌';
        return v ? String(v) : '';
    }

    function eventLabel(ev) {
        if (!ev) return '';
        var kind = String(ev.type || ev.event || ev.kind || ev.name || '').toUpperCase();
        if (kind.indexOf('CHOCH') >= 0) kind = 'CHOCH';
        else if (kind.indexOf('BOS') >= 0) kind = 'BOS';
        var dir = dirLabel(ev.direction || ev.bias || ev.side);
        var date = ev.bar_date || ev.date || ev.trade_date || ev.time || '';
        return [date, kind, dir, ev.event_key_label || ev.label || ev.summary || ''].filter(Boolean).join(' · ');
    }

    function zoneText(low, high) {
        var F = fmt();
        if (low != null && high != null) return F.price(low) + ' – ' + F.price(high);
        if (low != null) return F.price(low);
        if (high != null) return F.price(high);
        return '--';
    }

    function foldButton(key, total, expanded, limit) {
        if (total <= limit) return '';
        return '<button type="button" class="m-pa-fold-btn" data-m-pa-toggle="' + esc(key) + '">' +
            (expanded ? '收起' : '展开全部') + '</button>';
    }

    function listHtml(items, renderItem, emptyText) {
        if (!items.length) return '<div class="m-pa-empty">' + esc(emptyText || '暂无') + '</div>';
        return '<div class="m-pa-list">' + items.map(renderItem).join('') + '</div>';
    }

    function closesFrom(payload, fallbackCloses) {
        var bars = [];
        if (payload && Array.isArray(payload.bars)) bars = payload.bars;
        else if (payload && payload.market_structure && Array.isArray(payload.market_structure.bars)) {
            bars = payload.market_structure.bars;
        }
        if (!bars.length && Array.isArray(fallbackCloses)) bars = fallbackCloses;
        if (!bars.length && payload && payload.market_structure && Array.isArray(payload.market_structure.zigzag)) {
            bars = payload.market_structure.zigzag;
        }
        if (!bars.length && payload && Array.isArray(payload.zigzag)) bars = payload.zigzag;
        return bars.map(function (r) {
            var close = r.close != null ? Number(r.close) : (r.price != null ? Number(r.price) : (r.last_close != null ? Number(r.last_close) : null));
            return {
                date: r.date || r.trade_date || r.bar_date || '',
                open: r.open != null ? Number(r.open) : close,
                high: r.high != null ? Number(r.high) : close,
                low: r.low != null ? Number(r.low) : close,
                close: close
            };
        }).filter(function (r) { return r.close != null && isFinite(r.close); });
    }

    function eventMarks(smc, closes) {
        var events = (smc && smc.events) || [];
        var byDate = {};
        (closes || []).forEach(function (r, idx) { if (r.date) byDate[String(r.date).slice(0, 10)] = idx; });
        return events.map(function (ev) {
            var date = String(ev.bar_date || ev.date || ev.trade_date || '').slice(0, 10);
            var idx = byDate[date];
            if (idx == null) return null;
            var kind = String(ev.type || ev.event || ev.kind || '').toUpperCase();
            var bull = String(ev.direction || ev.bias || '').toLowerCase().indexOf('bull') >= 0
                || String(ev.direction || '').toLowerCase() === 'up';
            return {
                name: kind.indexOf('CHOCH') >= 0 ? 'CHOCH' : (kind.indexOf('BOS') >= 0 ? 'BOS' : (kind || '事件')),
                coord: [closes[idx].date, closes[idx].close],
                value: kind,
                itemStyle: { color: bull ? '#f23645' : '#089981' }
            };
        }).filter(Boolean).slice(-12);
    }

    function markAreas(smc) {
        var areas = [];
        (smc && smc.order_blocks || []).forEach(function (b) {
            if (b && (b.status == null || b.status === 'active') && b.low != null && b.high != null) {
                areas.push([{ yAxis: Number(b.low) }, { yAxis: Number(b.high) }]);
            }
        });
        (smc && smc.fvgs || []).forEach(function (f) {
            if (f && (f.status == null || f.status === 'open' || f.status === 'partial') && f.low != null && f.high != null) {
                areas.push([{ yAxis: Number(f.low) }, { yAxis: Number(f.high) }]);
            }
        });
        return areas;
    }

    function renderMarketView(mv) {
        if (!mv) return '';
        if (mv.ok !== true) {
            return '<section class="m-card m-pa-card"><div class="m-card-title">环境研判</div>' +
                '<div class="m-pa-error">' + esc(sectionError(mv, '研判不可用')) + '</div></section>';
        }
        var biasCls = mv.bias === 'bullish' ? 'm-pa-bias-bull' : (mv.bias === 'bearish' ? 'm-pa-bias-bear' : 'm-pa-bias-neu');
        var bullets = (mv.bullets || []).map(function (b) { return '<li>' + esc(b) + '</li>'; }).join('');
        return '<section class="m-card m-pa-card ' + biasCls + '">' +
            '<div class="m-card-header"><div class="m-card-title">环境研判</div>' +
            '<span class="m-badge m-pa-bias">' + esc(mv.bias_label || '中性') + '</span></div>' +
            '<p class="m-pa-summary">' + esc(mv.summary || '') + '</p>' +
            '<ul class="m-pa-bullets">' + (bullets || '<li>暂无结构要点</li>') + '</ul>' +
            '<p class="m-pa-note">环境对照结论，非买卖或仓位建议。</p></section>';
    }

    function renderBreadth(data, opt, expanded, limit) {
        var breadth = data.breadth;
        var leaders = data.leaders;
        var sector = opt.showSectorContrib ? data.sector_contrib : null;
        if (breadth == null && leaders == null && sector == null) return '';
        var F = fmt();
        var parts = [];
        if (!breadth || breadth.available !== true) {
            parts.push('<p class="m-pa-note">' + esc((breadth && breadth.reason) || '广度暂不可用') + '</p>');
        } else {
            var official = (breadth.official_up_count != null || breadth.official_down_count != null)
                ? '<div class="m-pa-stat"><span>行情上涨/下跌</span><strong>' +
                    (breadth.official_up_count != null ? esc(breadth.official_up_count) : '--') + ' / ' +
                    (breadth.official_down_count != null ? esc(breadth.official_down_count) : '--') + '</strong></div>'
                : '';
            parts.push(
                '<div class="m-pa-grid">' +
                    '<div class="m-pa-stat"><span>成分 / 有行情</span><strong>' + esc(breadth.member_count) + ' / ' + esc(breadth.quoted_count) + '</strong></div>' +
                    '<div class="m-pa-stat"><span>上涨</span><strong class="m-up">' + esc(breadth.up_count) + '</strong></div>' +
                    '<div class="m-pa-stat"><span>下跌</span><strong class="m-down">' + esc(breadth.down_count) + '</strong></div>' +
                    '<div class="m-pa-stat"><span>平盘</span><strong>' + esc(breadth.flat_count) + '</strong></div>' +
                    '<div class="m-pa-stat"><span>上涨占比</span><strong>' + (breadth.up_ratio != null && breadth.up_ratio !== '' && isFinite(Number(breadth.up_ratio)) ? (Number(breadth.up_ratio) * 100).toFixed(1) + '%' : '--') + '</strong></div>' +
                    '<div class="m-pa-stat"><span>涨跌中位数</span><strong>' + (breadth.median_change_percent != null ? F.pct(breadth.median_change_percent) : '--') + '</strong></div>' +
                    official +
                '</div>'
            );
        }

        function leaderBlock(title, key, list) {
            var vis = foldItems(list, !!expanded[key], limit);
            return '<div class="m-pa-sub"><div class="m-pa-sub-title">' + title + '</div>' +
                listHtml(vis, function (s) {
                    return '<a class="m-pa-row" href="/m/stock.html?code=' + encodeURIComponent(s.code || '') + '&name=' + encodeURIComponent(s.name || '') + '">' +
                        '<span>' + esc(s.name || s.code) + ' <em class="m-num">' + esc(s.code || '') + '</em></span>' +
                        '<span class="m-num ' + F.trendClass(s.change_percent) + '">' + F.pct(s.change_percent) + '</span></a>';
                }, '暂无') +
                foldButton(key, (list || []).length, !!expanded[key], limit) + '</div>';
        }

        if (leaders && leaders.available === true) {
            parts.push(leaderBlock('今日涨幅前列', 'gainers', leaders.gainers || []));
            parts.push(leaderBlock('今日跌幅前列', 'losers', leaders.losers || []));
        }

        if (sector) {
            parts.push('<p class="m-pa-note">' + esc(sector.disclaimer || '行业贡献按成分成交额加权近似，非官方指数权重，仅供对照。') + '</p>');
            if (sector.available !== true) {
                parts.push('<p class="m-pa-note">' + esc(sector.reason || '暂无可用的行业贡献数据') + '</p>');
            } else {
                var items = sector.items || [];
                var vis = foldItems(items, !!expanded.sector_contrib, limit);
                parts.push(listHtml(vis, function (it) {
                    return '<div class="m-pa-row"><span>' + esc(it.board_name || it.board_code) +
                        ' · ' + esc(it.member_count) + ' 家</span><span class="m-num">' +
                        (it.weighted_change_percent != null ? F.pct(it.weighted_change_percent) : '--') +
                        ' / ' + (it.approx_contribution != null && it.approx_contribution !== '' && isFinite(Number(it.approx_contribution)) ? Number(it.approx_contribution).toFixed(3) : '--') +
                        '</span></div>';
                }, '暂无'));
                parts.push(foldButton('sector_contrib', items.length, !!expanded.sector_contrib, limit));
            }
        }

        return '<section class="m-card m-pa-card"><div class="m-card-title">成分广度与贡献</div>' + parts.join('') + '</section>';
    }

    function renderSwing(data, opt, expanded, limit) {
        var sw = data.swing;
        if (!okSection(sw)) {
            return '<section class="m-card m-pa-card"><div class="m-card-title">波段与趋势</div>' +
                '<div class="m-pa-error">' + esc(sectionError(sw)) + '</div></section>';
        }
        var payload = payloadOf(sw);
        var ms = payload.market_structure || payload;
        var weekly = payload.weekly || {};
        var smc = (ms && ms.smc) || payload.smc || {};
        var F = fmt();
        var events = smc.events || [];
        var obs = (smc.order_blocks || []).filter(function (b) { return !b.status || b.status === 'active'; });
        if (!obs.length) obs = smc.order_blocks || [];
        var fvgs = smc.fvgs || [];
        var weeklyEvents = (weekly.smc && weekly.smc.events) || weekly.events || [];
        var chartId = 'mPaSwingChart';
        var html = '<section class="m-card m-pa-card"><div class="m-card-title">波段与趋势</div>' +
            '<div class="m-kv-list">' +
                '<div class="m-kv-item"><span class="m-kv-key">日线趋势</span><span class="m-kv-val">' + esc(trendLabel(ms.trend, ms.trend_label)) + '</span></div>' +
                '<div class="m-kv-item"><span class="m-kv-key">周线趋势</span><span class="m-kv-val">' + esc(trendLabel(weekly.trend, weekly.trend_label)) + '</span></div>' +
            '</div>' +
            (smc.summary ? '<p class="m-pa-summary">' + esc(smc.summary) + '</p>' : '') +
            '<div class="m-pa-chart" data-m-pa-chart="' + chartId + '"></div>';

        var visEvents = foldItems(events, !!expanded.smc_events, limit);
        html += '<div class="m-pa-sub"><div class="m-pa-sub-title">SMC 事件链</div>' +
            listHtml(visEvents, function (ev) { return '<div class="m-pa-row">' + esc(eventLabel(ev) || '事件') + '</div>'; }, '暂无') +
            foldButton('smc_events', events.length, !!expanded.smc_events, limit) + '</div>';

        var visOb = foldItems(obs, !!expanded.order_blocks, limit);
        html += '<div class="m-pa-sub"><div class="m-pa-sub-title">活跃 OB</div>' +
            listHtml(visOb, function (b) {
                return '<div class="m-pa-row"><span>' + esc(b.label || 'OB') + ' · ' + esc(dirLabel(b.direction)) +
                    '</span><span class="m-num">' + zoneText(b.low, b.high) + '</span></div>';
            }, '暂无') +
            foldButton('order_blocks', obs.length, !!expanded.order_blocks, limit) + '</div>';

        var visFvg = foldItems(fvgs, !!expanded.fvgs, limit);
        html += '<div class="m-pa-sub"><div class="m-pa-sub-title">FVG</div>' +
            listHtml(visFvg, function (f) {
                return '<div class="m-pa-row"><span>' + esc(f.label || 'FVG') + ' · ' + esc(dirLabel(f.direction)) +
                    '</span><span class="m-num">' + zoneText(f.low, f.high) + '</span></div>';
            }, '暂无') +
            foldButton('fvgs', fvgs.length, !!expanded.fvgs, limit) + '</div>';

        if (weeklyEvents.length) {
            var visW = foldItems(weeklyEvents, !!expanded.weekly_events, limit);
            html += '<div class="m-pa-sub"><div class="m-pa-sub-title">周线 SMC 事件</div>' +
                listHtml(visW, function (ev) { return '<div class="m-pa-row">' + esc(eventLabel(ev) || '事件') + '</div>'; }, '暂无') +
                foldButton('weekly_events', weeklyEvents.length, !!expanded.weekly_events, limit) + '</div>';
        }

        html += '</section>';
        html += '<!--chart:' + chartId + '-->';
        return html;
    }

    function renderPattern(data, expanded, limit) {
        var pt = data.pattern;
        if (!okSection(pt)) {
            return '<section class="m-card m-pa-card"><div class="m-card-title">形态识别</div>' +
                '<div class="m-pa-error">' + esc(sectionError(pt, '形态识别失败')) + '</div></section>';
        }
        var fetched = payloadOf(pt);
        var items = pt.items || fetched.items || [];
        var tactical = pt.tactical || fetched.tactical || {};
        var vis = foldItems(items, !!expanded.pattern, limit);
        var html = '<section class="m-card m-pa-card"><div class="m-card-title">形态识别</div>' +
            '<div class="m-kv-list">' +
                '<div class="m-kv-item"><span class="m-kv-key">命中 / 失效</span><span class="m-kv-val m-num">' +
                    items.length + ' / ' + esc(pt.invalidated_count || fetched.invalidated_count || 0) + '</span></div>' +
                '<div class="m-kv-item"><span class="m-kv-key">基准日</span><span class="m-kv-val">' +
                    esc(pt.asof || fetched.asof || '--') + '</span></div>' +
            '</div>';
        if (tactical && (tactical.rationale || tactical.summary || tactical.bias_label || tactical.bias)) {
            html += '<p class="m-pa-summary">' + esc(tactical.rationale || tactical.summary || tactical.bias_label || tactical.bias) + '</p>';
        }
        html += listHtml(vis, function (it) {
            var title = it.name || it.pattern || it.label || PATTERN_LABELS[it.pattern_type] || it.pattern_type || '形态';
            var kl = it.key_levels || {};
            var klBits = Object.keys(kl).slice(0, 3).map(function (k) {
                var v = kl[k];
                return k + ' ' + (typeof v === 'number' ? fmt().price(v) : v);
            }).join(' · ');
            return '<div class="m-pa-row"><span>' + esc(title) +
                (klBits ? '<div class="m-pa-note">' + esc(klBits) + '</div>' : '') +
                '</span><span>' + esc(it.bias_label || it.bias || it.status || '') + '</span></div>';
        }, '暂无') + foldButton('pattern', items.length, !!expanded.pattern, limit);
        html += '</section>';
        return html;
    }

    function priceOrNote(price, note) {
        var F = fmt();
        if (price != null && price !== '' && isFinite(Number(price))) return F.price(price);
        if (note) return String(note);
        return '--';
    }

    function kvRow(label, value, extraClass) {
        return '<div class="m-kv-item"><span class="m-kv-key">' + esc(label) + '</span>' +
            '<span class="m-kv-val m-num' + (extraClass ? ' ' + extraClass : '') + '">' + esc(value) + '</span></div>';
    }

    function levelPrice(x) {
        if (x && typeof x === 'object') return x.price != null ? x.price : x.level;
        return x;
    }

    function cmpDiffText(row) {
        var F = fmt();
        var r = row || {};
        if (r.diff == null) return r.note ? String(r.note) : '--';
        var sign = Number(r.diff) > 0 ? '+' : '';
        var pct = r.diff_pct != null ? '（' + Number(r.diff_pct).toFixed(2) + '%）' : '';
        return sign + F.price(r.diff) + pct;
    }

    function cmpAlignText(row) {
        var r = row || {};
        if (r.kde == null || r.vp == null) return r.note ? '语义' : '--';
        return r.aligned ? '是' : '否';
    }

    function renderClassicLevels(d) {
        var F = fmt();
        var classic = d.classic_levels || {};
        var fib = classic.fibonacci || null;
        var pivot = classic.pivot || null;
        var cam = classic.camarilla || null;
        var atrPiv = classic.atr_pivot || null;
        if (!classic || (classic.ok === false && !fib && !pivot && !cam)) {
            return '<div class="m-pa-sub"><div class="m-pa-sub-title">黄金分割 / Pivot / Camarilla</div>' +
                '<p class="m-pa-note">' + esc((classic && classic.reason) || '暂无经典价位') + '</p></div>';
        }
        var html = '';
        var fibDir = fib && fib.direction;
        var fibDirTxt = fibDir === 'up' ? '上升段回撤' : (fibDir === 'down' ? '下降段反弹' : '--');
        html += '<div class="m-pa-sub"><div class="m-pa-sub-title">黄金分割</div>' +
            '<div class="m-kv-list">' +
                kvRow('高点', F.price(fib && fib.swing_high) + (fib && fib.swing_high_date ? '（' + fib.swing_high_date + '）' : '')) +
                kvRow('低点', F.price(fib && fib.swing_low) + (fib && fib.swing_low_date ? '（' + fib.swing_low_date + '）' : '')) +
                kvRow('最近支撑', priceOrNote(classic.nearest_fib_support, classic.fib_support_note || (fib && fib.support_note))) +
                kvRow('最近压力', priceOrNote(classic.nearest_fib_resistance, classic.fib_resistance_note || (fib && fib.resistance_note))) +
                kvRow('方向', fibDirTxt) +
            '</div>';
        var fibRows = [];
        if (fib && Array.isArray(fib.retracements)) {
            fib.retracements.forEach(function (x) {
                fibRows.push({ label: String(x.ratio), price: x.price });
            });
        }
        if (fib && fib.nearest_extension) {
            fibRows.push({
                label: '扩展' + (fib.nearest_extension.ratio != null ? fib.nearest_extension.ratio : ''),
                price: fib.nearest_extension.price
            });
        }
        html += listHtml(fibRows, function (row) {
            return '<div class="m-pa-row"><span>' + esc(row.label) + '</span><span class="m-num">' + F.price(row.price) + '</span></div>';
        }, '暂无黄金分割价位') + '</div>';

        html += '<div class="m-pa-sub"><div class="m-pa-sub-title">经典 Pivot</div>' +
            '<div class="m-kv-list">' +
                kvRow('最近支撑', priceOrNote(classic.nearest_pivot_support, classic.pivot_support_note)) +
                kvRow('最近压力', priceOrNote(classic.nearest_pivot_resistance, classic.pivot_resistance_note)) +
            '</div>';
        var pivRows = [];
        if (pivot) {
            ['R3', 'R2', 'R1', 'P', 'S1', 'S2', 'S3'].forEach(function (k) {
                if (pivot[k] != null) pivRows.push({ label: k, price: pivot[k] });
            });
        }
        html += listHtml(pivRows, function (row) {
            return '<div class="m-pa-row"><span>' + esc(row.label) + '</span><span class="m-num">' + F.price(row.price) + '</span></div>';
        }, '暂无 Pivot') + '</div>';

        html += '<div class="m-pa-sub"><div class="m-pa-sub-title">Camarilla</div>' +
            '<p class="m-pa-note">波动率修正</p>' +
            '<div class="m-kv-list">' +
                kvRow('最近支撑', priceOrNote(
                    classic.nearest_cam_support != null ? classic.nearest_cam_support : (cam && cam.nearest_support),
                    classic.cam_support_note || (cam && cam.support_note)
                )) +
                kvRow('最近压力', priceOrNote(
                    classic.nearest_cam_resistance != null ? classic.nearest_cam_resistance : (cam && cam.nearest_resistance),
                    classic.cam_resistance_note || (cam && cam.resistance_note)
                )) +
            '</div>';
        var camRows = [];
        if (cam) {
            ['R4', 'R3', 'R2', 'R1', 'S1', 'S2', 'S3', 'S4'].forEach(function (k) {
                if (cam[k] != null) camRows.push({ label: k, price: cam[k] });
            });
        }
        html += listHtml(camRows, function (row) {
            return '<div class="m-pa-row"><span>' + esc(row.label) + '</span><span class="m-num">' + F.price(row.price) + '</span></div>';
        }, '暂无 Camarilla');
        if (atrPiv && atrPiv.atr != null) {
            html += '<p class="m-pa-note">ATR-Pivot：P=' + F.price(atrPiv.P) +
                ' ±1ATR R1/S1=' + F.price(atrPiv.R1) + '/' + F.price(atrPiv.S1) +
                ' ±2ATR R2/S2=' + F.price(atrPiv.R2) + '/' + F.price(atrPiv.S2) +
                '（ATR=' + F.price(atrPiv.atr) + '）</p>';
        }
        html += '</div>';
        return html;
    }

    function renderVolumeProfile(d) {
        var F = fmt();
        var vp = d.volume_profile || {};
        var vpCmp = d.vp_vs_kde || {};
        var usedLb = vp.bars_used != null ? vp.bars_used : vp.lookback;
        var ws = vp.window_start ? String(vp.window_start).slice(0, 10) : '';
        var we = vp.window_end ? String(vp.window_end).slice(0, 10) : '';
        var winText = ws && we ? (ws + '～' + we) : (ws ? ('自 ' + ws) : '--');
        var vaPct = vp.value_area_pct != null ? (Math.round(Number(vp.value_area_pct) * 100) + '%') : '--';
        var html = '<div class="m-pa-sub"><div class="m-pa-sub-title">Volume Profile（参考）</div>';
        if (!vp || vp.ok === false || (vp.poc == null && vp.val == null && vp.vah == null)) {
            html += '<p class="m-pa-note">' + esc((vp && vp.reason) || '暂无 Volume Profile') + '</p></div>';
        } else {
            html += '<div class="m-kv-list">' +
                kvRow('POC', F.price(vp.poc)) +
                kvRow('VAL', F.price(vp.val)) +
                kvRow('VAH', F.price(vp.vah)) +
                kvRow('最近支撑', priceOrNote(vp.nearest_support, vp.support_note)) +
                kvRow('最近压力', priceOrNote(vp.nearest_resistance, vp.resistance_note)) +
                kvRow('回看', (usedLb != null ? usedLb : '--') + ' 日 · ' + winText) +
                kvRow('价值区', vaPct) +
            '</div></div>';
        }

        var alignedNote =
            ((vpCmp.support && vpCmp.support.aligned) || (vpCmp.resistance && vpCmp.resistance.aligned))
                ? '存在 KDE↔VP 价位共振（相对偏差 ≤1.5%）；短线仍以 KDE 为主，VP 作辅助确认。'
                : '相对偏差 ≤1.5% 视为价位共振；短线仍以 KDE 为主，VP 作辅助对照。';
        html += '<div class="m-pa-sub"><div class="m-pa-sub-title">KDE ↔ VP</div>' +
            '<div class="m-levels-compare-wrap"><table class="m-levels-compare">' +
                '<thead><tr><th></th><th>KDE</th><th>VP</th><th>差</th><th>共振</th></tr></thead>' +
                '<tbody>' +
                    '<tr><td>支撑</td><td class="m-num">' + esc(F.price((vpCmp.support || {}).kde)) +
                        '</td><td class="m-num">' + esc(F.price((vpCmp.support || {}).vp)) +
                        '</td><td class="m-num">' + esc(cmpDiffText(vpCmp.support)) +
                        '</td><td>' + esc(cmpAlignText(vpCmp.support)) + '</td></tr>' +
                    '<tr><td>压力</td><td class="m-num">' + esc(F.price((vpCmp.resistance || {}).kde)) +
                        '</td><td class="m-num">' + esc(F.price((vpCmp.resistance || {}).vp)) +
                        '</td><td class="m-num">' + esc(cmpDiffText(vpCmp.resistance)) +
                        '</td><td>' + esc(cmpAlignText(vpCmp.resistance)) + '</td></tr>' +
                '</tbody></table></div>' +
            '<p class="m-pa-note">' + esc(alignedNote) + '</p></div>';
        return html;
    }

    function renderLevelsGann(data, expanded, limit) {
        var F = fmt();
        var html = '';
        var lv = data.levels;
        if (!okSection(lv)) {
            html += '<section class="m-card m-pa-card"><div class="m-card-title">关位定攻防</div>' +
                '<div class="m-pa-error">' + esc(sectionError(lv, '阻力支撑计算失败')) + '</div></section>';
        } else {
            var d = lv.data || (lv.payload && lv.payload.data) || {};
            var supports = d.support_levels || [];
            var resists = d.resistance_levels || [];
            var visS = foldItems(supports, !!expanded.supports, limit);
            var visR = foldItems(resists, !!expanded.resists, limit);
            var used = d.kde_lookback_used;
            var initLb = d.kde_lookback_initial;
            html += '<section class="m-card m-pa-card"><div class="m-card-title">阻力支撑位</div>' +
                '<div class="m-levels-hero">' +
                    '<div class="m-levels-card is-support"><span>近端支撑</span><strong class="m-num">' + F.price(d.nearest_support) + '</strong></div>' +
                    '<div class="m-levels-card is-price"><span>现价</span><strong class="m-num">' + F.price(d.current_price) + '</strong></div>' +
                    '<div class="m-levels-card is-resist"><span>近端阻力</span><strong class="m-num">' + F.price(d.nearest_resistance) + '</strong></div>' +
                '</div>' +
                '<div class="m-pa-sub"><div class="m-pa-sub-title">KDE 结构位</div>' +
                (used != null || initLb != null
                    ? '<p class="m-pa-note">回看 ' + esc(initLb != null ? initLb : '--') +
                        ' 日 · 实际 ' + esc(used != null ? used : '--') + ' 日' +
                        (d.kde_lookback_expanded ? ' · 已扩窗' : '') + '</p>'
                    : '') +
                '<div class="m-pa-sub-title">支撑</div>' +
                listHtml(visS, function (x, idx) {
                    var lab = (x && typeof x === 'object') ? (x.label || x.name || ('支撑' + (idx + 1))) : ('支撑' + (idx + 1));
                    return '<div class="m-pa-row"><span>' + esc(lab) + '</span><span class="m-num">' + F.price(levelPrice(x)) + '</span></div>';
                }, '暂无') + foldButton('supports', supports.length, !!expanded.supports, limit) +
                '<div class="m-pa-sub-title" style="margin-top:8px;">压力</div>' +
                listHtml(visR, function (x, idx) {
                    var lab = (x && typeof x === 'object') ? (x.label || x.name || ('压力' + (idx + 1))) : ('压力' + (idx + 1));
                    return '<div class="m-pa-row"><span>' + esc(lab) + '</span><span class="m-num">' + F.price(levelPrice(x)) + '</span></div>';
                }, '暂无') + foldButton('resists', resists.length, !!expanded.resists, limit) + '</div>' +
                renderVolumeProfile(d) +
                renderClassicLevels(d) +
                '</section>';
        }

        var gn = data.gann;
        if (!okSection(gn)) {
            html += '<section class="m-card m-pa-card"><div class="m-card-title">江恩趋势</div>' +
                '<div class="m-pa-error">' + esc(sectionError(gn, '江恩分析失败')) + '</div></section>';
        } else {
            var gp = payloadOf(gn);
            var gt = gp.gann_trend || gp;
            var verdict = gt.verdict || {};
            var angleBits = (gt.angles || []).slice(0, 5).map(function (ang) {
                var px = ang.price != null ? ang.price : ang.theoretical_price;
                return esc(ang.name || '角度') + (px != null ? ' ' + F.price(px) : '');
            }).join(' · ');
            html += '<section class="m-card m-pa-card"><div class="m-card-title">江恩趋势</div>' +
                '<div class="m-kv-list">' +
                    '<div class="m-kv-item"><span class="m-kv-key">江恩偏向</span><span class="m-kv-val">' +
                        esc(verdict.bias_label || dirLabel(verdict.bias) || verdict.bias || '--') + '</span></div>' +
                '</div>' +
                '<p class="m-pa-summary">' + esc(verdict.summary || gt.summary || '') + '</p>' +
                (gt.scale_note ? '<p class="m-pa-note">' + esc(gt.scale_note) + '</p>' : '') +
                (angleBits ? '<p class="m-pa-note">' + angleBits + '</p>' : '') +
                '</section>';
        }
        return html;
    }

    function mountChart(container, data, opt) {
        if (!container || !win.MChart || typeof win.MChart.create !== 'function') return;
        var host = null;
        try {
            host = container.querySelector && container.querySelector('[data-m-pa-chart]');
        } catch (_) { host = null; }
        if (!host) {
            try {
                var nodes = container.querySelectorAll ? container.querySelectorAll('[data-m-pa-chart]') : [];
                host = nodes && nodes[0];
            } catch (_) { host = null; }
        }
        if (!host) return;
        try {
            var payload = payloadOf(data.swing || {});
            var ms = payload.market_structure || payload;
            var smc = (ms && ms.smc) || {};
            var closes = closesFrom(payload, opt.fallbackCloses);
            if (!closes.length) return;
            var hasOhlc = closes.some(function (r) { return r.open != null && r.high != null && r.low != null && r.open !== r.close; });
            var marks = eventMarks(smc, closes);
            if (container._mPaChart && typeof container._mPaChart.dispose === 'function') {
                try { container._mPaChart.dispose(); } catch (_) {}
                container._mPaChart = null;
            }
            var ctrl = win.MChart.create(host, { height: 260, allowFullscreen: true });
            container._mPaChart = ctrl;
            var series = hasOhlc ? {
                type: 'candlestick',
                data: closes.map(function (r) { return [r.open, r.close, r.low, r.high]; }),
                itemStyle: { color: '#f23645', color0: '#089981', borderColor: '#f23645', borderColor0: '#089981' },
                markArea: {
                    silent: true,
                    itemStyle: { color: 'rgba(229, 179, 66, 0.12)' },
                    data: markAreas(smc)
                },
                markPoint: {
                    symbol: 'pin',
                    symbolSize: 36,
                    label: { fontSize: 9, color: '#fff' },
                    data: marks
                }
            } : {
                type: 'line',
                data: closes.map(function (r) { return r.close; }),
                showSymbol: false,
                lineStyle: { color: '#3b82f6', width: 1.5 },
                markArea: {
                    silent: true,
                    itemStyle: { color: 'rgba(229, 179, 66, 0.12)' },
                    data: markAreas(smc)
                },
                markPoint: {
                    symbol: 'pin',
                    symbolSize: 36,
                    label: { fontSize: 9, color: '#fff' },
                    data: marks
                }
            };
            ctrl.setOption({
                grid: { left: 48, right: 10, top: 16, bottom: 26 },
                tooltip: { trigger: 'axis', showContent: false },
                xAxis: { type: 'category', data: closes.map(function (r) { return r.date; }), axisLabel: { color: '#637083', fontSize: 10 } },
                yAxis: { scale: true, splitLine: { lineStyle: { color: 'rgba(255,255,255,0.06)' } }, axisLabel: { color: '#9aa5b5', fontSize: 10 } },
                series: [series]
            });
        } catch (_) {}
    }

    function bindFolds(container, data, opt) {
        if (!container || !container.querySelectorAll) return;
        var nodes = [];
        try { nodes = container.querySelectorAll('[data-m-pa-toggle]'); } catch (_) { nodes = []; }
        Array.prototype.forEach.call(nodes, function (btn) {
            if (!btn || !btn.addEventListener) return;
            btn.addEventListener('click', function () {
                var key = btn.getAttribute && btn.getAttribute('data-m-pa-toggle');
                if (!key) return;
                var state = container._mPaState || { expanded: {} };
                state.expanded[key] = !state.expanded[key];
                container._mPaState = state;
                render(container, data, opt);
            });
        });
    }

    function render(containerEl, bundleData, options) {
        if (!containerEl) return;
        var opt = options || {};
        var data = bundleData || {};
        var limit = opt.foldLimit == null ? 5 : Number(opt.foldLimit);
        if (!isFinite(limit) || limit < 1) limit = 5;
        var state = containerEl._mPaState || { expanded: {} };
        containerEl._mPaState = state;
        var expanded = state.expanded || {};
        var isStock = opt.assetType === 'stock';
        var html = '';
        if (!isStock && data.market_view) html += renderMarketView(data.market_view);
        if (!isStock && (data.breadth || data.leaders || (opt.showSectorContrib && data.sector_contrib))) {
            html += renderBreadth(data, opt, expanded, limit);
        }
        html += renderSwing(data, opt, expanded, limit);
        html += renderPattern(data, expanded, limit);
        html += renderLevelsGann(data, expanded, limit);
        if (containerEl._mPaChart && typeof containerEl._mPaChart.dispose === 'function') {
            try { containerEl._mPaChart.dispose(); } catch (_) {}
            containerEl._mPaChart = null;
        }
        containerEl.innerHTML = html;
        bindFolds(containerEl, data, opt);
        mountChart(containerEl, data, opt);
    }

    win.MPaView = {
        render: render,
        foldItems: foldItems,
        buildIndexBundleQuery: buildIndexBundleQuery
    };
})(typeof window !== 'undefined' ? window : globalThis, typeof document !== 'undefined' ? document : {});
