/**
 * 移动端指数 / 板块 / 个股详情页：分析接口与挂载点绑定
 * 运行：node test/test_m_detail_analysis_bind.js
 */
const fs = require('fs');
const path = require('path');

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

const root = path.join(__dirname, '..');
const idxHtml = fs.readFileSync(path.join(root, 'frontend', 'm', 'index_detail.html'), 'utf8');
const idxJs = fs.readFileSync(path.join(root, 'frontend', 'm', 'js', 'index_detail.js'), 'utf8');

assert(idxHtml.includes('id="mIdxPaBox"'), '指数页应有价格行为挂载点');
assert(idxHtml.includes('m-pa-view.js'), '指数页应引入 m-pa-view.js');
assert(idxHtml.includes('id="mIdxTradeDate"'), '指数页应有基准日选择');
assert(idxHtml.includes('id="mIdxRefreshBtn"'), '指数页应有刷新');
assert(idxHtml.includes('id="mIdxRealtimeBtn"'), '指数页应有实时分析');
assert(idxJs.includes('/api/analysis/index-analysis-bundle'), '指数页应请求 index-analysis-bundle');
assert(idxJs.includes('MPaView.render'), '指数页应挂载 MPaView');
assert(idxJs.includes("assetType: 'index'") || idxJs.includes('assetType:"index"'), '指数页 assetType 应为 index');
assert(idxJs.includes('showSectorContrib: true') || idxJs.includes('showSectorContrib:true'), '指数页应展示行业贡献');
assert(idxJs.includes('无指数分析权限或未登录'), '指数页应处理分析权限失败');

const boardHtml = fs.readFileSync(path.join(root, 'frontend', 'm', 'board_detail.html'), 'utf8');
const boardJs = fs.readFileSync(path.join(root, 'frontend', 'm', 'js', 'board_detail.js'), 'utf8');

assert(boardHtml.includes('echarts.min.js'), '板块页应引入 ECharts');
assert(boardHtml.includes('m-chart.js'), '板块页应引入 m-chart.js');
assert(boardHtml.includes('m-pa-view.js'), '板块页应引入 m-pa-view.js');
assert(boardHtml.includes('id="mBoardSlopeChart"'), '板块页应有斜率图挂载点');
assert(boardHtml.includes('id="mBoardFlowChart"'), '板块页应有资金柱状图挂载点');
assert(boardHtml.includes('id="mBoardPaBox"'), '板块页应有价格行为挂载点');
assert(boardJs.includes('/detail?'), '板块页应请求 detail');
assert(boardJs.includes('include_roles=true') || boardJs.includes("include_roles', 'true'") || boardJs.includes('include_roles: true'), '板块 detail 应带 include_roles');
assert(boardJs.includes('/sector_slope_series'), '板块页应请求斜率序列');
assert(boardJs.includes('/api/board_fund_flow/daily'), '板块页应请求板块资金流');
assert(boardJs.includes('days=20') || boardJs.includes("days: '20'") || boardJs.includes('days: 20'), '板块资金流应取近 20 日');
assert(boardJs.includes('/api/board_gate/daily'), '板块页应请求门控');
assert(boardJs.includes('industry-index-analysis-bundle'), '行业板块应请求行业指数 bundle');
assert(boardJs.includes('concept-index-analysis-bundle'), '概念板块应请求概念指数 bundle');
assert(boardJs.includes("kind === 'concept'") || boardJs.includes('kind === "concept"'), '板块页应按 kind 分流');

const stockHtml = fs.readFileSync(path.join(root, 'frontend', 'm', 'stock.html'), 'utf8');
const stockJs = fs.readFileSync(path.join(root, 'frontend', 'm', 'js', 'stock.js'), 'utf8');

assert(stockHtml.includes('m-pa-view.js'), '个股页应引入 m-pa-view.js');
assert(stockJs.includes('/api/analysis/stock-analysis-bundle'), '诊断 Tab 应请求 stock-analysis-bundle');
assert(/stock-analysis-bundle[\s\S]{0,220}timeoutMs:\s*90000/.test(stockJs), '个股分析 bundle 超时应放宽到 90s，对齐桌面');
assert(idxJs.includes('timeoutMs: 90000') || /index-analysis-bundle[\s\S]{0,180}timeoutMs:\s*90000/.test(idxJs), '指数分析 bundle 超时应放宽到 90s');
assert(/industry-index-analysis-bundle[\s\S]{0,220}timeoutMs:\s*90000/.test(boardJs) || boardJs.includes('timeoutMs: 90000'), '板块分析 bundle 超时应放宽到 90s');
assert(stockJs.includes('/api/stock/news/news_combined'), '资讯 Tab 应请求个股综合资讯');
assert(stockJs.includes('announcement_limit') && stockJs.includes('research_limit'), '资讯 Tab 应同时请求公告与研报');
assert(/deepReq|deepSeq|loadSeq/.test(stockJs), '深度 Tab 应丢弃过期请求，避免资讯 404 覆盖策略诊断');
assert(stockJs.includes('/api/analysis/stock-integrated-trade-plan'), '交易计划失败时应回退综合计划接口');
assert(stockJs.includes('trade_plan'), '诊断 Tab 应读取 trade_plan');
assert(stockJs.includes("'rpe'") && stockJs.includes("'sbbr'") && stockJs.includes("'gms'") && stockJs.includes("'urt'"), '四策略顺序应为 RPE/SBBR/GMS/URT');
assert(stockJs.includes('stock_rpe_trace.html') && stockJs.includes('stock_rs_trace.html'), '应保留策略与 RS 追溯入口');
assert(stockJs.includes('roc_63') && stockJs.includes('roc_252'), 'RS 应展示 63/252 日分项');
assert(stockJs.includes("assetType: 'stock'") || stockJs.includes('assetType:"stock"'), '个股 PA 的 assetType 应为 stock');
assert(!/tab === 'diag'[\s\S]*multi-strategy-check/.test(stockJs), '诊断 Tab 主路径不再依赖 multi-strategy-check');

assert(stockJs.includes('/api/stock_fund_flow/em/daily'), '资金 Tab 应能请求东财分档日序列');
assert(stockJs.includes('/api/stock_fund_flow/main_force_entry'), '资金 Tab 应能请求主力入场');
assert(stockJs.includes('/api/stock_fund_flow/daily'), '资金 Tab 应继续请求个股资金日序列');
assert(stockJs.includes('/margin/signal') && stockJs.includes('/margin'), '资金 Tab 应请求两融与信号');
assert(stockJs.includes('main_net_inflow') && stockJs.includes('super_large_net_inflow') && stockJs.includes('large_net_inflow'), '主力资金流向应读取主力/超大单/大单字段');
assert(stockJs.includes('mStockMainForceChart') && stockJs.includes('mStockFlowChart') && stockJs.includes('mStockMarginChart'), '资金 Tab 应有三类图挂载点');
assert(stockJs.includes('mStockAuctionBox') && stockJs.includes('mStockMainForceBox') && stockJs.includes('mStockMarginBox'), '诊断 Tab 应挂载集合竞价、主力资金流向与两融');
assert(stockJs.includes('/api/market/auction/stock/'), '诊断 Tab 应能请求个股集合竞价');
assert(stockJs.includes('主力资金流向'), '主力资金区块标题应为「主力资金流向」');
assert(stockJs.includes('主力入场判定一期仅支持 A 股') || stockJs.includes('仅支持 A 股'), '港股主力资金应显示仅支持 A 股说明');
assert(stockJs.includes('net_amount'), '个股资金净额仍优先 net_amount');
assert(/stock-integrated-trade-plan[\s\S]{0,180}skipRedirect/.test(stockJs), '交易计划回退请求应 skipRedirect，避免 401 整页跳走');
assert(!/\/margin['"][\s\S]{0,80}catch\(function \(\) \{ return null; \}\)/.test(stockJs), '两融失败应进入错误重试，而不是吞成空数据');
assert(boardJs.includes('无板块分析权限或未登录') || boardJs.includes('无指数分析权限或未登录'), '板块价格行为权限失败应有明确文案');

assert(idxHtml.includes('20261223b') && boardHtml.includes('20261223b') && stockHtml.includes('20261223b'), '三页静态资源版本应统一到 20261223b');
assert(stockHtml.includes('m-pa-view.js?v=20261223b') && stockHtml.includes('js/stock.js?v=20261223c'), '个股页关位脚本保持 20261223b，资讯脚本应升到 20261223c');
assert(idxHtml.includes('m-pa-view.js?v=20261223b') && boardHtml.includes('m-pa-view.js?v=20261223b'), '指数/板块页关位脚本应升到 20261223b');
assert(idxHtml.includes('js/index_detail.js?v=20261223b'), '指数详情脚本版本应升到 20261223b');
assert(boardHtml.includes('js/board_detail.js?v=20261223b'), '板块详情脚本版本应升到 20261223b');
assert(stockHtml.includes('m-pages.css?v=20261223b') && idxHtml.includes('m-pages.css?v=20261223b') && boardHtml.includes('m-pages.css?v=20261223b'), '详情页样式应升到 20261223b 以展示关位对照表');
assert(!idxHtml.includes('PaAnalysisView') && !boardHtml.includes('margin_ui.js'), '移动端不得直接引入桌面分析视图或 margin_ui.js');

console.log('test_m_detail_analysis_bind: ok');
