/**
 * 个股分析 · 综合交易策略展示
 */
const StockTradePlan = {
    esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    },

    fmtPrice(v) {
        if (v == null || v === '' || !Number.isFinite(Number(v))) return '--';
        return Number(v).toFixed(2);
    },

    zoneTxt(z, kind) {
        if (!z || typeof z !== 'object') return '--';
        const basis = String(z.basis || '');
        if (kind === 'stop' && z.price != null) {
            return this.fmtPrice(z.price);
        }
        if (kind === 'stop' && basis.includes('confluence') && z.price != null) {
            return this.fmtPrice(z.price);
        }
        const lo = z.low;
        const hi = z.high;
        const px = z.price;
        if (lo != null && hi != null) return `${this.fmtPrice(lo)} – ${this.fmtPrice(hi)}`;
        if (px != null) return this.fmtPrice(px);
        if (lo != null) return this.fmtPrice(lo);
        return '--';
    },

    stanceClass(kind, value) {
        const v = String(value || '').toLowerCase();
        if (kind === 'short') {
            if (v === 'buy') return 'ssa-plan-badge--buy';
            if (v === 'avoid' || v === 'sell') return 'ssa-plan-badge--avoid';
            return 'ssa-plan-badge--watch';
        }
        if (v === 'bull') return 'ssa-plan-badge--bull';
        if (v === 'bear') return 'ssa-plan-badge--bear';
        return 'ssa-plan-badge--neutral';
    },

    confClass(c) {
        const v = String(c || '').toLowerCase();
        if (v === 'high') return 'ssa-plan-badge--conf-high';
        if (v === 'low') return 'ssa-plan-badge--conf-low';
        return 'ssa-plan-badge--conf-mid';
    },

    severityLabel(sev) {
        const s = String(sev || '').toLowerCase();
        if (s === 'high') return '高风险';
        if (s === 'medium') return '中度风险';
        if (s === 'positive') return '偏正面';
        if (s === 'low') return '提示';
        return '提示';
    },

    completenessLabel(comp) {
        const c = String(comp || '').toLowerCase();
        if (c === 'full') return '完整';
        if (c === 'partial') return '部分缺失';
        if (c === 'error') return '查询降级';
        return '仅盘面/公告初筛';
    },

    missingItemLabel(key) {
        const map = {
            financial_risk_snapshot: '财报快照',
            annual_reports_3y: '近3年年报',
            audit_opinion: '审计意见',
            deducted_revenue: '扣非营收',
            total_mv: '总市值',
            pledge_ratio: '质押比例',
            industry: '行业',
        };
        return map[key] || String(key || '');
    },

    renderFlagList(flags) {
        const list = Array.isArray(flags) ? flags : [];
        if (!list.length) return '';
        return `<ul class="ssa-plan-risk-flags">${list.map((f) => {
            const item = (f && typeof f === 'object') ? f : { label: f };
            const label = item.label || '';
            if (!label) return '';
            const sev = String(item.severity || 'low').toLowerCase();
            const score = item.score != null && Number.isFinite(Number(item.score))
                ? `（+${Number(item.score)}分）`
                : '';
            return `<li><span class="ssa-plan-risk-sev ssa-plan-risk-sev--${this.esc(sev)}">${this.esc(this.severityLabel(sev))}</span> ${this.esc(label)}${this.esc(score)}</li>`;
        }).join('')}</ul>`;
    },

    renderFundamentalDetail(ff) {
        if (!ff || typeof ff !== 'object') return '';
        const flagsHtml = this.renderFlagList(ff.flags);
        const fina = ff.fina && typeof ff.fina === 'object' ? ff.fina : null;
        const finaParts = [];
        if (fina) {
            if (fina.end_date) finaParts.push(`报告期 ${fina.end_date}`);
            if (fina.roe != null) finaParts.push(`ROE ${Number(fina.roe).toFixed(1)}%`);
            if (fina.q_profit_yoy != null) finaParts.push(`单季净利同比 ${Number(fina.q_profit_yoy).toFixed(1)}%`);
            if (fina.q_sales_yoy != null) finaParts.push(`单季营收同比 ${Number(fina.q_sales_yoy).toFixed(1)}%`);
            if (fina.basic_eps_yoy != null) finaParts.push(`EPS同比 ${Number(fina.basic_eps_yoy).toFixed(1)}%`);
        }
        const emptyHint = flagsHtml
            ? ''
            : '<p class="ssa-plan-muted">未触发 ST/退市、业绩大幅下滑、ROE 异常或重大风险公告。</p>';
        return `<div class="ssa-plan-risk-block">` +
            `<div class="ssa-plan-risk-head"><strong>基本面排雷：</strong>${this.esc(ff.risk_label || ff.risk_level || '--')}</div>` +
            (finaParts.length ? `<p class="ssa-plan-risk-meta">${this.esc(finaParts.join(' · '))}</p>` : '') +
            (flagsHtml || emptyHint) +
            `</div>`;
    },

    renderTrashDetail(tf) {
        if (!tf || typeof tf !== 'object') return '';
        const cov = tf.trash_data_coverage && typeof tf.trash_data_coverage === 'object' ? tf.trash_data_coverage : {};
        const comp = tf.trash_data_completeness || cov.completeness || '';
        const score = tf.trash_risk_score != null ? tf.trash_risk_score : '--';
        const hard = tf.trash_hard_blocked ? ' · 命中硬过滤红线' : '';
        const meta = [];
        if (cov.board_label) meta.push(`板块 ${cov.board_label}`);
        if (cov.total_mv_yuan != null) meta.push(`总市值 ${(Number(cov.total_mv_yuan) / 1e8).toFixed(2)}亿`);
        if (cov.avg_amount_20d_yuan != null) meta.push(`20日均额 ${(Number(cov.avg_amount_20d_yuan) / 1e4).toFixed(0)}万`);
        const covTags = [
            `完整度 ${this.completenessLabel(comp)}`,
            cov.board_label ? `板块 ${cov.board_label}` : null,
            cov.total_mv_yuan != null ? `总市值 ${(Number(cov.total_mv_yuan) / 1e8).toFixed(2)}亿` : '总市值 缺',
            cov.avg_amount_20d_yuan != null ? `20日均额 ${(Number(cov.avg_amount_20d_yuan) / 1e4).toFixed(0)}万` : '20日均额 缺',
            cov.has_risk_snapshot ? `财报快照 有（${cov.annual_snapshot_years || 0}期年报）` : '财报快照 缺',
            cov.has_fina_indicator ? '财务指标 有' : '财务指标 缺',
            cov.has_notice_risk ? '公告风险 有' : '公告风险 无异常',
        ].filter(Boolean);
        const missing = Array.isArray(cov.missing_items) ? cov.missing_items.filter(Boolean) : [];
        const reasons = Array.isArray(tf.trash_block_reasons) ? tf.trash_block_reasons.filter(Boolean) : [];
        const flags = Array.isArray(tf.trash_risk_flags) ? tf.trash_risk_flags : [];
        const flagsHtml = this.renderFlagList(flags);
        const emptyHint = flagsHtml
            ? ''
            : `<p class="ssa-plan-muted">${this.completenessLabel(comp) === '完整'
                ? '未触发 ST / 退市红线 / 连续亏损 / 高负债 / 高商誉 / 负净资产 / 审计意见等风险项。'
                : '当前已覆盖维度未触发风险项，但部分财务或治理数据缺失，请谨慎核查。'}</p>`;
        return `<div class="ssa-plan-risk-block">` +
            `<div class="ssa-plan-risk-head"><strong>垃圾股排雷：</strong>${this.esc(tf.trash_risk_label || tf.trash_risk_level || '--')}` +
            ` · 风险分 ${this.esc(score)} / 100 · 数据完整度 ${this.esc(this.completenessLabel(comp))}${this.esc(hard)}</div>` +
            (meta.length ? `<p class="ssa-plan-risk-meta">${this.esc(meta.join(' · '))}</p>` : '') +
            (reasons.length ? `<p class="ssa-plan-risk-block-reason"><strong>硬过滤红线：</strong>${this.esc(reasons.join('；'))}</p>` : '') +
            `<p class="ssa-plan-risk-meta">触发的风险明细（${this.esc(flags.length)} 项）</p>` +
            (flagsHtml || emptyHint) +
            `<p class="ssa-plan-risk-meta">${this.esc(covTags.join(' · '))}</p>` +
            (missing.length ? `<p class="ssa-plan-muted">缺失项：${this.esc(missing.map((k) => this.missingItemLabel(k)).join('、'))}</p>` : '') +
            `</div>`;
    },

    render(host, pack) {
        if (!host) return;
        const plan = (pack && pack.plan) || pack;
        if (!plan || typeof plan !== 'object') {
            host.innerHTML = '<p class="ssa-muted">暂无综合交易策略</p>';
            return;
        }
        const st = plan.short_term || {};
        const mt = plan.medium_term || {};
        const kl = plan.key_levels || {};
        const conflicts = Array.isArray(plan.conflicts) ? plan.conflicts : [];
        const confMap = { high: '高', medium: '中', low: '低' };
        const isStructWatch =
            plan.stance_short === 'watch' &&
            st.entry_zone &&
            ['structure_watch', 'smc_ob_watch', 'smc_fvg_watch', 'gms_right_wait'].includes(
                String(st.entry_zone.basis || '')
            );
        const entryTh = isStructWatch ? '观察区' : '入场/承接';
        const stopTh =
            st.stop_zone &&
            (st.stop_zone.basis === 'structure_invalidation' ||
                st.stop_zone.basis === 'smc_ob_invalidation')
                ? '失效参考'
                : '止损参考';
        const tpTh =
            st.take_profit && st.take_profit.basis === 'structure_resistance'
                ? '压力观察'
                : '止盈参考';

        const shortTriggers = (st.triggers || [])
            .map((t) => `<li>${this.esc(t)}</li>`)
            .join('');
        const exitTriggers = (mt.exit_triggers || [])
            .map((t) => `<li>${this.esc(t)}</li>`)
            .join('');
        const conflictHtml = conflicts.length
            ? `<div class="ssa-plan-conflicts">${conflicts
                  .map((c) => `<div class="ssa-plan-conflict-item">${this.esc(c)}</div>`)
                  .join('')}</div>`
            : '';
        const smcNotes = Array.isArray(plan.smc_notes) ? plan.smc_notes : [];
        const smcHtml = smcNotes.length
            ? `<div class="ssa-plan-smc-notes"><div class="ssa-plan-smc-title">SMC 软增强</div>${smcNotes
                  .map((n) => `<div class="ssa-plan-smc-item">${this.esc(n)}</div>`)
                  .join('')}</div>`
            : '';

        const decisionLines = Array.isArray(plan.decision_lines) ? plan.decision_lines : [];
        const decisionHtml = decisionLines.length
            ? `<div class="ssa-plan-decision">${decisionLines
                  .map((line) => `<div>${this.esc(line)}</div>`)
                  .join('')}</div>`
            : '';

        const res = plan.resonance && typeof plan.resonance === 'object' ? plan.resonance : null;
        const resBadge = res && res.hit_count > 0
            ? `<span class="ssa-plan-badge ssa-plan-badge--neutral" title="四策略命中共振情况">${this.esc(res.level_label || `${res.hit_count}/${res.total || 4}`)}</span>`
            : '';
        const rrThresholdHint = plan.plan_rr_threshold != null
            ? `（当前门槛≥${Number(plan.plan_rr_threshold).toFixed(1)}）`
            : '';

        // P0/P1/P2 环境与排雷摘要（无数据时不渲染，保持兼容）
        const sc = plan.signal_checks && typeof plan.signal_checks === 'object' ? plan.signal_checks : {};
        const mc = plan.market_context && typeof plan.market_context === 'object' ? plan.market_context : {};
        const ff = plan.fundamental_flags && typeof plan.fundamental_flags === 'object' ? plan.fundamental_flags : null;
        const tf = plan.trash_filter && typeof plan.trash_filter === 'object' ? plan.trash_filter : null;
        const gateItems = [];
        if (sc.rs && sc.rs.ok) {
            gateItems.push(`<li><strong>RS 强度：</strong>${this.esc(sc.rs.rs_rating)}（${this.esc(sc.rs.label || sc.rs.status)}）</li>`);
        }
        if (sc.main_force_entry && sc.main_force_entry.ok) {
            gateItems.push(`<li><strong>主力入场：</strong>${this.esc(sc.main_force_entry.label || sc.main_force_entry.verdict)}</li>`);
        }
        if (sc.fund_flow && sc.fund_flow.ok) {
            const ffMap = { inflow: '持续净流入', outflow: '持续净流出', neutral: '中性' };
            gateItems.push(`<li><strong>20日资金流：</strong>${this.esc(ffMap[sc.fund_flow.status] || sc.fund_flow.status)}</li>`);
        }
        if (sc.auction && sc.auction.ok) {
            gateItems.push(`<li><strong>集合竞价：</strong>${Number(sc.auction.change_percent) >= 0 ? '+' : ''}${Number(sc.auction.change_percent).toFixed(2)}%</li>`);
        }
        if (mc.index && mc.index.ok) {
            gateItems.push(`<li><strong>大盘环境：</strong>${this.esc(mc.index.index_name || '大盘')} · ${this.esc(mc.index.regime_label || mc.index.regime)}</li>`);
        }
        if (mc.sector && mc.sector.ok) {
            gateItems.push(`<li><strong>行业板块：</strong>${this.esc(mc.sector.board_name || '板块')} · ${this.esc(mc.sector.strength_label || mc.sector.strength)}</li>`);
        }
        const trashDetailHtml = this.renderTrashDetail(tf);
        const fundDetailHtml = this.renderFundamentalDetail(ff);
        const odds = plan.odds_profile && typeof plan.odds_profile === 'object' ? plan.odds_profile : null;
        if (odds && odds.available) {
            const oParts = [];
            if (odds.win_rate_pct != null) oParts.push(`胜率 ${Number(odds.win_rate_pct).toFixed(1)}%`);
            else if (odds.win_rate != null) oParts.push(`胜率 ${(Number(odds.win_rate) * 100).toFixed(1)}%`);
            if (odds.profit_factor != null) oParts.push(`PF ${Number(odds.profit_factor).toFixed(2)}`);
            else if (odds.avg_rr != null) oParts.push(`盈亏比 ${Number(odds.avg_rr).toFixed(2)}`);
            if (odds.expected_return != null) oParts.push(`均值 ${Number(odds.expected_return).toFixed(2)}`);
            if (odds.sample_size != null) oParts.push(`样本 ${odds.sample_size} 笔`);
            if (oParts.length) {
                gateItems.push(`<li><strong>策略回测参考：</strong>${this.esc(oParts.join(' · '))}</li>`);
            }
        }
        const gateHtml = (gateItems.length || trashDetailHtml || fundDetailHtml)
            ? `<div class="ssa-plan-smc-notes"><div class="ssa-plan-smc-title">环境、资金与排雷校验</div>` +
              (gateItems.length ? `<ul class="ssa-plan-list">${gateItems.join('')}</ul>` : '') +
              trashDetailHtml +
              fundDetailHtml +
              `</div>`
            : '';

        const maParts = [];
        if (mt.ma60 != null) maParts.push(`MA60 ${this.fmtPrice(mt.ma60)}`);
        if (mt.ma120 != null) maParts.push(`MA120 ${this.fmtPrice(mt.ma120)}`);
        if (mt.ma200 != null) maParts.push(`MA200 ${this.fmtPrice(mt.ma200)}`);
        const maRow = maParts.length
            ? `<tr><th>均线定位</th><td colspan="2">${this.esc(maParts.join(' / '))}</td></tr>`
            : '';
        const sepa = mt.sepa_trend && mt.sepa_trend.available ? mt.sepa_trend : null;
        const mTrendParts = [];
        if (mt.monthly_trend_label && mt.monthly_trend_label !== '信息不足' && mt.monthly_trend_label !== '样本不足') {
            mTrendParts.push(`月线${mt.monthly_trend_label}`);
        }
        if (sepa) {
            mTrendParts.push(`SEPA ${sepa.ok_count}/8 ${sepa.ok ? '达标' : '未达标'}`);
        }
        const sepaRow = mTrendParts.length
            ? `<tr><th>中长期框架</th><td colspan="2">${this.esc(mTrendParts.join(' · '))}</td></tr>`
            : '';
        const gannNotes = [];
        if (mt.gann_note) gannNotes.push(`${mt.gann_note}（仅几何旁证）`);
        if (Array.isArray(mt.gann_time_windows) && mt.gann_time_windows.length) {
            gannNotes.push(...mt.gann_time_windows);
        }
        const gannNoteHtml = gannNotes.length
            ? `<p class="ssa-plan-muted">${this.esc(gannNotes.join('；'))}</p>`
            : '';

        host.innerHTML =
            `<div class="ssa-plan-wrap">` +
            decisionHtml +
            `<div class="ssa-plan-head">` +
            `<div class="ssa-plan-badges">` +
            `<span class="ssa-plan-badge ${this.stanceClass('short', plan.stance_short)}">短线：${this.esc(plan.stance_short_label || st.action_label || '--')}</span>` +
            `<span class="ssa-plan-badge ${this.stanceClass('medium', plan.stance_medium)}">中长线：${this.esc(plan.stance_medium_label || mt.bias_label || '--')}</span>` +
            `<span class="ssa-plan-badge ${this.confClass(plan.confidence)}">信心 ${this.esc(confMap[plan.confidence] || plan.confidence || '--')}</span>` +
            (plan.primary_strategy && plan.primary_strategy !== 'none'
                ? `<span class="ssa-plan-badge ssa-plan-badge--primary">主策略 ${this.esc(plan.primary_strategy_name || plan.primary_strategy)}</span>`
                : '') +
            resBadge +
            (plan.plan_rr != null
                ? `<span class="ssa-plan-badge ssa-plan-badge--rr" title="按入场中值、止损、止盈测算${this.esc(rrThresholdHint)}">盈亏比≈${this.fmtPrice(plan.plan_rr)}</span>`
                : plan.structure_rr != null
                    ? `<span class="ssa-plan-badge ssa-plan-badge--rr" title="策略结构盈亏比（现价相对最近支撑/阻力）">结构RR≈${this.fmtPrice(plan.structure_rr)}</span>`
                    : '') +
            `</div>` +
            (kl.support != null || kl.resistance != null || kl.close != null
                ? `<div class="ssa-plan-levels">关键位：支撑 ${this.fmtPrice(kl.support)} / 现价 ${this.fmtPrice(kl.close)} / 阻力 ${this.fmtPrice(kl.resistance)}</div>`
                : '') +
            `</div>` +
            `<div class="ssa-plan-grid">` +
            `<div class="ssa-plan-col">` +
            `<h5 class="ssa-plan-col-title">短线策略</h5>` +
            `<table class="ssa-plan-table"><tbody>` +
            `<tr><th>${entryTh}</th><td>${this.zoneTxt(st.entry_zone)}</td><td>${this.esc((st.entry_zone && st.entry_zone.label) || '--')}</td></tr>` +
            `<tr><th>${stopTh}</th><td>${this.zoneTxt(st.stop_zone, 'stop')}</td><td>${this.esc((st.stop_zone && st.stop_zone.label) || '--')}</td></tr>` +
            `<tr><th>${tpTh}</th><td>${this.zoneTxt(st.take_profit && st.take_profit.prices ? { price: (st.take_profit.prices || [])[0] } : st.take_profit)}</td><td>${this.esc((st.take_profit && st.take_profit.label) || '--')}</td></tr>` +
            `</tbody></table>` +
            (shortTriggers ? `<ul class="ssa-plan-list">${shortTriggers}</ul>` : '') +
            (st.summary ? `<p class="ssa-plan-summary">${this.esc(st.summary)}</p>` : '') +
            `</div>` +
            `<div class="ssa-plan-col">` +
            `<h5 class="ssa-plan-col-title">中长线策略</h5>` +
            `<table class="ssa-plan-table"><tbody>` +
            `<tr><th>趋势立场</th><td colspan="2">${this.esc(mt.bias_label || '--')}</td></tr>` +
            sepaRow +
            maRow +
            `<tr><th>回撤观察</th><td>${this.zoneTxt(mt.watch_zone)}</td><td>${this.esc((mt.watch_zone && mt.watch_zone.label) || (mt.ma20 != null ? `MA20≈${this.fmtPrice(mt.ma20)}` : '--'))}</td></tr>` +
            `</tbody></table>` +
            (mt.holding_plan ? `<p class="ssa-plan-summary">${this.esc(mt.holding_plan)}</p>` : '') +
            (exitTriggers ? `<ul class="ssa-plan-list ssa-plan-list--exit">${exitTriggers}</ul>` : '') +
            (mt.summary && mt.summary !== mt.holding_plan ? `<p class="ssa-plan-muted">${this.esc(mt.summary)}</p>` : '') +
            gannNoteHtml +
            `</div>` +
            `</div>` +
            gateHtml +
            smcHtml +
            conflictHtml +
            `<p class="ssa-plan-disclaimer">${this.esc(plan.disclaimer || '规则模板，非投资建议。')}</p>` +
            `</div>`;
    },
};

window.StockTradePlan = StockTradePlan;
