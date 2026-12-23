/**
 * 移动端 K 线指标：优先用接口字段，缺失时按收盘价/高低价补算。
 */
(function (win) {
    'use strict';

    function num(v) {
        if (v == null || v === '') return null;
        var n = Number(v);
        return isFinite(n) ? n : null;
    }

    function sma(values, period) {
        var out = [];
        var sum = 0;
        var q = [];
        for (var i = 0; i < values.length; i++) {
            var v = num(values[i]);
            q.push(v);
            if (v != null) sum += v;
            if (q.length > period) {
                var old = q.shift();
                if (old != null) sum -= old;
            }
            if (q.length < period || q.some(function (x) { return x == null; })) out.push(null);
            else out.push(sum / period);
        }
        return out;
    }

    function ema(values, period) {
        var out = new Array(values.length);
        var k = 2 / (period + 1);
        var prev = null;
        var seed = [];
        for (var i = 0; i < values.length; i++) {
            var v = num(values[i]);
            if (v == null) {
                out[i] = null;
                continue;
            }
            if (prev == null) {
                seed.push(v);
                if (seed.length < period) {
                    out[i] = null;
                    continue;
                }
                prev = seed.reduce(function (a, b) { return a + b; }, 0) / period;
                out[i] = prev;
                continue;
            }
            prev = v * k + prev * (1 - k);
            out[i] = prev;
        }
        return out;
    }

    function boll(closes, period, mult) {
        var mid = sma(closes, period);
        var upper = [];
        var lower = [];
        for (var i = 0; i < closes.length; i++) {
            if (mid[i] == null) {
                upper.push(null);
                lower.push(null);
                continue;
            }
            var slice = closes.slice(i - period + 1, i + 1).map(num);
            if (slice.some(function (x) { return x == null; })) {
                upper.push(null);
                lower.push(null);
                continue;
            }
            var mean = mid[i];
            var variance = slice.reduce(function (a, b) { return a + Math.pow(b - mean, 2); }, 0) / period;
            var sd = Math.sqrt(variance);
            upper.push(mean + mult * sd);
            lower.push(mean - mult * sd);
        }
        return { mid: mid, upper: upper, lower: lower };
    }

    function macd(closes) {
        var ema12 = ema(closes, 12);
        var ema26 = ema(closes, 26);
        var dif = closes.map(function (_, i) {
            return ema12[i] != null && ema26[i] != null ? ema12[i] - ema26[i] : null;
        });
        var dea = ema(dif.map(function (v) { return v == null ? null : v; }), 9);
        var hist = dif.map(function (v, i) {
            return v != null && dea[i] != null ? (v - dea[i]) * 2 : null;
        });
        return { dif: dif, dea: dea, macd: hist, ema12: ema12, ema26: ema26 };
    }

    function kdj(rows) {
        var kArr = [];
        var dArr = [];
        var jArr = [];
        var prevK = 50;
        var prevD = 50;
        for (var i = 0; i < rows.length; i++) {
            if (i < 8) {
                kArr.push(null);
                dArr.push(null);
                jArr.push(null);
                continue;
            }
            var hh = -Infinity;
            var ll = Infinity;
            for (var j = i - 8; j <= i; j++) {
                var rj = rows[j];
                if (!rj) continue;
                var h = num(rj.high);
                var l = num(rj.low);
                if (h != null && h > hh) hh = h;
                if (l != null && l < ll) ll = l;
            }
            var c = rows[i] ? num(rows[i].close) : null;
            var rsv = (c == null || !isFinite(hh) || !isFinite(ll) || hh === ll) ? 50 : ((c - ll) / (hh - ll)) * 100;
            var k = (2 / 3) * prevK + (1 / 3) * rsv;
            var d = (2 / 3) * prevD + (1 / 3) * k;
            prevK = k;
            prevD = d;
            kArr.push(k);
            dArr.push(d);
            jArr.push(3 * k - 2 * d);
        }
        return { k: kArr, d: dArr, j: jArr };
    }

    function rsi(closes, period) {
        var out = new Array(closes.length).fill(null);
        if (closes.length <= period) return out;
        var gain = 0;
        var loss = 0;
        var validCount = 0;
        var prev = num(closes[0]);
        var idx = 1;
        for (; idx < closes.length && validCount < period; idx++) {
            var cur = num(closes[idx]);
            if (cur == null) continue;
            if (prev == null) { prev = cur; continue; }
            var diff = cur - prev;
            if (diff >= 0) gain += diff;
            else loss -= diff;
            prev = cur;
            validCount++;
        }
        if (validCount < period) return out;
        gain /= period;
        loss /= period;
        var startIdx = idx - 1;
        out[startIdx] = loss === 0 ? 100 : (100 - 100 / (1 + gain / loss));
        for (var j = startIdx + 1; j < closes.length; j++) {
            var cj = num(closes[j]);
            if (cj == null) continue;
            var dlt = cj - prev;
            prev = cj;
            var g = dlt > 0 ? dlt : 0;
            var l = dlt < 0 ? -dlt : 0;
            gain = (gain * (period - 1) + g) / period;
            loss = (loss * (period - 1) + l) / period;
            out[j] = loss === 0 ? 100 : (100 - 100 / (1 + gain / loss));
        }
        return out;
    }

    function pickSeries(rows, key, fallback) {
        var fb = Array.isArray(fallback) ? fallback : [];
        return rows.map(function (r, i) {
            var api = num(r[key]);
            return api != null ? api : (fb[i] != null ? fb[i] : null);
        });
    }

    function enrich(rows) {
        var list = Array.isArray(rows) ? rows : [];
        var closes = list.map(function (r) { return r ? num(r.close) : null; });
        var vols = list.map(function (r) { return r ? num(r.volume) : null; });
        var ma = {
            ma5: pickSeries(list, 'ma5', sma(closes, 5)),
            ma10: pickSeries(list, 'ma10', sma(closes, 10)),
            ma20: pickSeries(list, 'ma20', sma(closes, 20)),
            ma30: pickSeries(list, 'ma30', sma(closes, 30)),
            ma60: pickSeries(list, 'ma60', sma(closes, 60))
        };
        var macdPack = macd(closes);
        var bollPack = boll(closes, 20, 2);
        var kdjPack = kdj(list);
        return {
            ma5: ma.ma5,
            ma10: ma.ma10,
            ma20: ma.ma20,
            ma30: ma.ma30,
            ma60: ma.ma60,
            ema12: pickSeries(list, 'ema12', macdPack.ema12),
            ema26: pickSeries(list, 'ema26', macdPack.ema26),
            boll_mid: pickSeries(list, 'boll_mid', pickSeries(list, 'mid', bollPack.mid)),
            boll_upper: pickSeries(list, 'boll_upper', pickSeries(list, 'upper', bollPack.upper)),
            boll_lower: pickSeries(list, 'boll_lower', pickSeries(list, 'lower', bollPack.lower)),
            dif: pickSeries(list, 'dif', macdPack.dif),
            dea: pickSeries(list, 'dea', macdPack.dea),
            macd: pickSeries(list, 'macd', macdPack.macd),
            k: pickSeries(list, 'k', kdjPack.k),
            d: pickSeries(list, 'd', kdjPack.d),
            j: pickSeries(list, 'j', kdjPack.j),
            rsi6: pickSeries(list, 'rsi6', rsi(closes, 6)),
            rsi12: pickSeries(list, 'rsi12', rsi(closes, 12)),
            rsi24: pickSeries(list, 'rsi24', rsi(closes, 24)),
            mavol5: pickSeries(list, 'mavol5', sma(vols, 5)),
            mavol10: pickSeries(list, 'mavol10', sma(vols, 10)),
            mavol20: pickSeries(list, 'mavol20', sma(vols, 20))
        };
    }

    win.MKlineInd = {
        sma: sma,
        ema: ema,
        boll: boll,
        macd: macd,
        kdj: kdj,
        rsi: rsi,
        enrich: enrich
    };
})(window);
