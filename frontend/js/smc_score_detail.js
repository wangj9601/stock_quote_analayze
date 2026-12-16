/**
 * SMC 聪明钱结构策略 — 得分明细渲染器
 */
(function () {
  function fmt(v, n) {
    if (v == null || v === '') return '--';
    const x = Number(v);
    return Number.isFinite(x) ? x.toFixed(n == null ? 2 : n) : String(v);
  }

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  const RETEST_PATTERN_ZH = {
    pin_bar_bull: '看涨长下影（Pin Bar）',
    pin_bar_bear: '看跌长上影（Pin Bar）',
    engulfing_bull: '看涨吞没',
    engulfing_bear: '看跌吞没',
    shrink_hold_bull: '缩量止跌阳线',
    shrink_hold_bear: '缩量滞涨阴线',
  };

  function retestPatternLabel(rowOrPattern) {
    if (rowOrPattern && typeof rowOrPattern === 'object') {
      const existing = rowOrPattern.retest_pattern_label;
      if (existing) return String(existing);
      return retestPatternLabel(rowOrPattern.retest_pattern);
    }
    const key = String(rowOrPattern || '').trim();
    if (!key) return '';
    return RETEST_PATTERN_ZH[key] || key;
  }

  function renderSmcScoreDetail(row) {
    const det = (row && row.detail) || {};
    const sb = det.score_breakdown || {};
    const factors = sb.factors || {};
    const plan = det.trade_plan || {};
    const idm = det.idm_hint || {};
    const sweep = det.sweep || {};
    const patternText = retestPatternLabel(row) || '--';

    return `
      <div class="gms-score-detail-box">
        <div class="gms-score-detail-grid">
          <div><strong>1. 结构与流动性共振（0-30）：</strong>${fmt(sb.structure_liquidity, 1)} 分
            <span class="muted">（扫单共振: ${factors.sweep_resonance ? '是' : '否'} · post_sweep_idm: ${factors.post_sweep_idm ? '是' : '否'} · 周线看跌: ${factors.weekly_bear ? '是' : '否'}）</span>
          </div>
          <div><strong>2. 位移与价区质量（0-25）：</strong>${fmt(sb.displacement_zone, 1)} 分
            <span class="muted">（价区: ${esc(factors.zone_kind || row.zone_kind || '--')} · 有效位移: ${factors.has_displacement ? '是' : '否'}）</span>
          </div>
          <div><strong>3. 回踩与日线确认（0-25）：</strong>${fmt(sb.retest_confirmation, 1)} 分
            <span class="muted">（回踩守住: ${factors.retest_held ? '是' : '否'} · 确认形态: ${esc(patternText)} · 缩量: ${factors.shrink_volume ? '是' : '否'}）</span>
          </div>
          <div><strong>4. 盈亏比与止损空间（0-20）：</strong>${fmt(sb.rr_risk, 1)} 分
            <span class="muted">（止损SL: ${fmt(row.stop_loss)} · 风险: ${fmt(row.risk_pct)}% · TP1: ${fmt(row.tp1)} · TP2: ${fmt(row.tp2)} · R:R=${fmt(row.rr_tp2)}）</span>
          </div>
        </div>
        ${sweep.bar_date ? `<div class="muted" style="margin-top:6px;">前置扫单：${esc(sweep.bar_date)} 刺破 ${esc(sweep.pool_kind || '')} ${fmt(sweep.pool_price)}（针尖 ${fmt(sweep.wick)}）</div>` : ''}
        ${idm.detected ? `<div class="muted" style="margin-top:4px;">二次诱盘 IDM：${esc(idm.mode_label || idm.mode)}（反弹点 ${esc(idm.pivot_date || '')} ${fmt(idm.pivot_price)}）</div>` : ''}
        ${plan.note ? `<div class="muted" style="margin-top:4px;">${esc(plan.note)}</div>` : ''}
      </div>
    `;
  }

  window.renderSmcScoreDetail = renderSmcScoreDetail;
  window.smcRetestPatternLabel = retestPatternLabel;
  window.SmcScoreDetail = { render: renderSmcScoreDetail, retestPatternLabel };
})();
