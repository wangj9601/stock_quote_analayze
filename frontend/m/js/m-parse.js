/**
 * 移动端接口契约解析（m/js/m-parse.js）
 * 把后端真实字段收成页面可直接渲染的列表和数值。
 */
(function (win) {
    'use strict';

    var QUADRANT_LABELS = {
        leading: '领先',
        weakening: '转弱',
        lagging: '落后',
        improving: '改善',
        neutral: '中性'
    };

    var RISK_LABELS = {
        low: '低',
        medium: '中',
        mid: '中',
        high: '高'
    };

    function pickList(res) {
        if (!res) return [];
        if (Array.isArray(res)) return res;
        if (Array.isArray(res.data)) return res.data;
        var d = res.data;
        if (d && typeof d === 'object') {
            if (Array.isArray(d.items)) return d.items;
            if (Array.isArray(d.rows)) return d.rows;
            if (Array.isArray(d.boards)) return d.boards;
            if (Array.isArray(d.results)) return d.results;
            if (d.checklist && Array.isArray(d.checklist.items)) return d.checklist.items;
        }
        if (Array.isArray(res.items)) return res.items;
        if (Array.isArray(res.results)) return res.results;
        if (Array.isArray(res.rows)) return res.rows;
        if (Array.isArray(res.signals)) return res.signals;
        if (res.checklist && Array.isArray(res.checklist.items)) return res.checklist.items;
        return [];
    }

    function firstDefined() {
        for (var i = 0; i < arguments.length; i++) {
            if (arguments[i] != null && arguments[i] !== '') return arguments[i];
        }
        return null;
    }

    function netInflow(row) {
        if (!row) return null;
        return firstDefined(row.main_net_inflow, row.net_amount, row.net_inflow, row.main_net, row.value);
    }

    function rankingType(key) {
        return key === 'turnover' ? 'turnover_rate' : key;
    }

    function unwrap(res) {
        if (res && res.data && typeof res.data === 'object' && !Array.isArray(res.data)) return res.data;
        return res || {};
    }

    function cashAmount(desk) {
        var d = unwrap(desk);
        if (d.cash != null && typeof d.cash !== 'object') return d.cash;
        var port = d.portfolio || {};
        if (port.cash && typeof port.cash === 'object' && port.cash.cash_amount != null) {
            return port.cash.cash_amount;
        }
        if (port.cash_amount != null) return port.cash_amount;
        return null;
    }

    function checklistItems(desk) {
        var d = unwrap(desk);
        if (Array.isArray(d.checklist)) return d.checklist;
        if (d.checklist && Array.isArray(d.checklist.items)) return d.checklist.items;
        return [];
    }

    function flattenIndicatorRow(row) {
        var flat = {};
        if (!row || typeof row !== 'object') return flat;
        Object.keys(row).forEach(function (k) {
            if (k === 'code' || k === 'market_type' || k === 'id') return;
            var v = row[k];
            if (v != null && typeof v === 'object' && !Array.isArray(v)) {
                Object.keys(v).forEach(function (sk) {
                    if (sk === 'code' || sk === 'market_type' || sk === 'id' || sk === 'date') return;
                    if (v[sk] != null && typeof v[sk] !== 'object') flat[sk] = v[sk];
                });
            } else if (v != null && typeof v !== 'object') {
                flat[k] = v;
            }
        });
        if (row.date) flat.date = row.date;
        if (row.trade_date) flat.trade_date = row.trade_date;
        return flat;
    }

    function boardLeader(b) {
        if (!b) return '';
        return b.leading_stock_name || b.leading_stock || b.top_stock || '';
    }

    function boardAmount(b) {
        if (!b) return null;
        return firstDefined(b.amount, b.turnover);
    }

    function quadrantLabel(q) {
        var key = String(q || '').trim().toLowerCase();
        return QUADRANT_LABELS[key] || (q || '');
    }

    function riskLabel(v) {
        var key = String(v || '').trim().toLowerCase();
        return RISK_LABELS[key] || (v || '--');
    }

    function multiStrategyRows(md) {
        if (!md) return [];
        if (md.summaries && typeof md.summaries === 'object' && !Array.isArray(md.summaries)) {
            return Object.keys(md.summaries).map(function (k) {
                var row = md.summaries[k] || {};
                return Object.assign({ strategy: k, name: row.name || k }, row);
            });
        }
        if (Array.isArray(md.results)) return md.results;
        if (Array.isArray(md.items)) return md.items;
        if (md.results && typeof md.results === 'object') {
            return Object.keys(md.results).map(function (k) {
                return Object.assign({ strategy: k, name: k }, md.results[k] || {});
            });
        }
        return [];
    }

    function localDate(d) {
        var x = (d && typeof d.getFullYear === 'function' && typeof d.getMonth === 'function' && typeof d.getDate === 'function')
            ? d
            : new Date();
        var m = x.getMonth() + 1;
        var day = x.getDate();
        return x.getFullYear() + '-' + (m < 10 ? '0' : '') + m + '-' + (day < 10 ? '0' : '') + day;
    }

    win.MParse = {
        pickList: pickList,
        netInflow: netInflow,
        rankingType: rankingType,
        cashAmount: cashAmount,
        checklistItems: checklistItems,
        flattenIndicatorRow: flattenIndicatorRow,
        boardLeader: boardLeader,
        boardAmount: boardAmount,
        quadrantLabel: quadrantLabel,
        riskLabel: riskLabel,
        multiStrategyRows: multiStrategyRows,
        localDate: localDate
    };
})(window);
