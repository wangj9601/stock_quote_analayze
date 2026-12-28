/**
 * 个股详情综合交易策略：排雷信息应对齐选股页明细，而不是只显示一条摘要。
 * 运行：node test/test_stock_trade_plan_trash_detail.js
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

const root = path.join(__dirname, '..');
const planJs = fs.readFileSync(path.join(root, 'frontend', 'js', 'stock_trade_plan.js'), 'utf8');
const pdfJs = fs.readFileSync(path.join(root, 'frontend', 'js', 'stock_analysis_pdf.js'), 'utf8');
const panelJs = fs.readFileSync(path.join(root, 'frontend', 'js', 'stock_analysis_panel.js'), 'utf8');
const analysisJs = fs.readFileSync(path.join(root, 'frontend', 'js', 'analysis.js'), 'utf8');

assert(!/slice\(\s*0\s*,\s*3\s*\)/.test(planJs), '综合交易策略不得再把基本面排雷截成最多 3 条');
assert(planJs.includes('trash_filter'), '综合交易策略应读取统一垃圾股排雷明细');
assert(planJs.includes('风险分'), '排雷明细应展示风险分');
assert(planJs.includes('数据完整度') || planJs.includes('完整度'), '排雷明细应展示数据完整度');
assert(pdfJs.includes('trash_filter') || !/slice\(\s*0\s*,\s*3\s*\)/.test(pdfJs), 'PDF 排雷摘要应同步展开明细');
assert(/PANEL_ASSET_V = '20261228-trash-detail'/.test(panelJs), '个股详情交易分析脚本版本应更新');
assert(analysisJs.includes('js/stock_trade_plan.js?v=20261228-trash-detail'), '分析页交易策略脚本版本应更新');

const sandbox = { window: {}, console };
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(planJs, sandbox);
const StockTradePlan = sandbox.StockTradePlan || sandbox.window.StockTradePlan;
assert(StockTradePlan && typeof StockTradePlan.render === 'function', '应导出 StockTradePlan.render');

const host = { innerHTML: '' };
StockTradePlan.render(host, {
  plan: {
    short_term: {},
    medium_term: {},
    fundamental_flags: {
      risk_level: 'medium',
      risk_label: '中度关注',
      flags: [
        { severity: 'medium', label: 'ROE 为负（-2.2%）' },
        { severity: 'medium', label: '单季营收下滑（-21.0%）' },
        { severity: 'high', label: '重大风险公告（立案）：关于收到立案告知书' },
        { severity: 'positive', label: 'ROE 较高（16.0%）' },
      ],
      fina: { end_date: '20250930', roe: -2.2, q_profit_yoy: -12.5, q_sales_yoy: -21.0 },
    },
    trash_filter: {
      trash_risk_level: 'medium',
      trash_risk_label: '中度风险',
      trash_risk_score: 35,
      trash_hard_blocked: false,
      trash_block_reasons: [],
      trash_risk_flags: [
        { severity: 'medium', label: '连续两年亏损', score: 25 },
        { severity: 'low', label: 'ROE 为负（-2.2%）', score: 10 },
      ],
      trash_data_completeness: 'partial',
      trash_data_coverage: {
        board_label: '创业板',
        completeness: 'partial',
        has_risk_snapshot: true,
        annual_snapshot_years: 2,
        has_fina_indicator: true,
        has_notice_risk: false,
        total_mv_yuan: 4.5e9,
        avg_amount_20d_yuan: 1.2e7,
        missing_items: ['audit_opinion'],
      },
    },
  },
});

const html = host.innerHTML;
assert(html.includes('重大风险公告（立案）'), '基本面排雷应列出全部风险项，含第 4 条之外的公告风险');
assert(html.includes('ROE 较高（16.0%）'), '基本面排雷应保留正面标签');
assert(html.includes('20250930') || html.includes('报告期'), '应展示财务快照报告期');
assert(html.includes('连续两年亏损'), '应展示选股页同口径的垃圾股排雷明细');
assert(html.includes('风险分') && html.includes('35'), '应展示垃圾股排雷风险分');
assert(html.includes('创业板'), '应展示板块覆盖信息');
assert(html.includes('财务指标 有'), '应展示选股页同口径的财务指标覆盖');
assert(html.includes('财报快照 有'), '应展示财报快照覆盖');
assert(html.includes('触发的风险明细（2 项）'), '应列出全部垃圾股风险明细条数');
assert(html.includes('audit_opinion') || html.includes('审计'), '缺失项应可读展示');
assert(html.includes('单季营收下滑（-21.0%）'), '基本面排雷不得截断后续风险项');

console.log('test_stock_trade_plan_trash_detail: ok');
