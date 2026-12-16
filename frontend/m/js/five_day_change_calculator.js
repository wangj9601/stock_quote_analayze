/**
 * 移动端五日涨跌计算器（m/js/five_day_change_calculator.js）
 */
(function (win, doc) {
    'use strict';

    var STEPS = [-20, -10, -5, -3, 3, 5, 10, 15, 20, 30];

    function recalc() {
        var base = parseFloat(doc.getElementById('mBasePrice').value);
        var curr = parseFloat(doc.getElementById('mCurrPrice').value);
        var pctEl = doc.getElementById('mCalcPct');
        var diffEl = doc.getElementById('mCalcDiffPrice');
        var hintEl = doc.getElementById('mCalcHint');
        var ladder = doc.getElementById('mCalcLadder');

        if (isFinite(base) && base > 0 && isFinite(curr) && curr > 0) {
            var diff = curr - base;
            var pct = (diff / base) * 100;
            var cls = win.MFormat.trendClass(pct);
            pctEl.textContent = win.MFormat.pct(pct);
            pctEl.className = 'm-score-big m-num ' + cls;
            diffEl.textContent = '涨跌额：' + win.MFormat.signed(diff) + ' 元';
            hintEl.textContent = pct >= 20 ? '提示：已达 20% 关注区间' : '实时计算结果';
        } else {
            pctEl.textContent = '--';
            pctEl.className = 'm-score-big m-num m-flat';
            diffEl.textContent = '涨跌额：--';
            hintEl.textContent = '输入价格实时测算';
        }

        if (isFinite(base) && base > 0) {
            ladder.innerHTML = STEPS.map(function (p) {
                var target = base * (1 + p / 100);
                var cls = win.MFormat.trendClass(p);
                return '<div class="m-index-card" style="padding:10px;">' +
                    '<div class="m-num ' + cls + '" style="font-size:12px;font-weight:600">' + (p > 0 ? '+' : '') + p + '%</div>' +
                    '<div class="m-num" style="font-size:16px;font-weight:700">' + target.toFixed(2) + '</div>' +
                '</div>';
            }).join('');
        } else {
            ladder.innerHTML = '<div style="grid-column:1/-1;font-size:12px;color:var(--m-text-muted);text-align:center;padding:12px;">输入基准收盘价后自动生成目标价阶梯</div>';
        }
    }

    doc.addEventListener('DOMContentLoaded', function () {
        win.MShell.mountSecondary({ title: '五日涨跌计算器', subtitle: '快捷测算工具', showSearch: false });
        doc.getElementById('mBasePrice').addEventListener('input', recalc);
        doc.getElementById('mCurrPrice').addEventListener('input', recalc);
        recalc();
    });
})(window, document);
