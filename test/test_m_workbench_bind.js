/**
 * 移动端工作台深度：大盘资金图、复盘章节、选股关键筛选、交易观察来源
 * 运行：node test/test_m_workbench_bind.js
 */
const fs = require('fs');
const path = require('path');

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

const root = path.join(__dirname, '..');
function read(rel) {
  return fs.readFileSync(path.join(root, rel), 'utf8');
}

const analysisHtml = read('frontend/m/analysis.html');
const analysisJs = read('frontend/m/js/analysis.js');
const screeningHtml = read('frontend/m/screening.html');
const screeningJs = read('frontend/m/js/screening.js');
const tradeHtml = read('frontend/m/trade.html');
const tradeJs = read('frontend/m/js/trade.js');

assert(analysisHtml.includes('components/m-chart.js?v=20261222a'), '分析页应引入图表组件');
assert(analysisHtml.includes('js/analysis.js?v=20261222f'), '分析脚本版本应升到 20261222f');
assert(analysisJs.includes('/api/board_fund_flow/rank'), '大盘资金应请求板块排行');
assert(analysisJs.includes('/api/board_fund_flow/trend_series'), '大盘资金应请求板块趋势');
assert(analysisJs.includes('/api/stock_fund_flow/rank'), '大盘资金应请求个股排行');
assert(analysisJs.includes('/api/stock_fund_flow/trend_series'), '大盘资金应请求个股趋势');
assert(analysisJs.includes("flowView: 'rank'") && analysisJs.includes("data-fv"), '大盘资金应能切换排行/趋势');
assert(analysisJs.includes('mAnaFlowChart') && analysisJs.includes('MChart.create'), '大盘资金应绘制图表');
assert(analysisJs.includes('/api/market_review/period?type='), '复盘应支持周/月区间接口');
assert(analysisJs.includes('renderDailyReview') && analysisJs.includes('硬门槛') && analysisJs.includes('启动观察'), '日复盘应展示章节');
assert(analysisJs.includes('avg_up_ratio') && analysisJs.includes('hit_days'), '周/月复盘应对齐区间广度与主线字段');

assert(screeningHtml.includes('js/screening.js?v=20261222e'), '选股脚本版本应升到 20261222e');
assert(screeningJs.includes("industry_board_code") && screeningJs.includes("concept_board_code"), '选股应支持行业/概念板块范围');
assert(screeningJs.includes("buy_type_filter") && screeningJs.includes("timeframe"), 'GMS 应支持买点和日/周线');
assert(screeningJs.includes("signal_type") && screeningJs.includes('CSB_PROBE'), 'CSB 应支持信号类型');
assert(screeningJs.includes('SMC_BOS_PULLBACK') && screeningJs.includes('/api/stock/smc-strategy/screen'), 'SMC 应支持信号类型并展开板块成分');
assert(screeningJs.includes('/api/market/industry_board/catalog'), '板块范围应加载行业目录');
assert(screeningJs.includes("q.set('status', f.signalType)"), 'CUPB/SEPA 应支持形态状态');

assert(tradeHtml.includes('js/trade.js?v=20261222f'), '交易脚本版本应升到 20261222f');
assert(tradeJs.includes('请先登录后查看交易观察'), '未登录时应提示先登录，并保留来源筛选条');
assert(tradeJs.includes("trade-observe/list?page=1&page_size=200"), '交易观察应请求观察列表');
assert(tradeJs.includes("&source=") && tradeJs.includes("mObserveSourceBar"), '交易观察应支持来源筛选');
assert(tradeJs.includes("market_review") && tradeJs.includes("复盘启动"), '交易观察来源应包含复盘启动');

console.log('test_m_workbench_bind: ok');
