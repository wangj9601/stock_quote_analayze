/**
 * 移动端内容显示：接口契约解析
 * 运行：node test/test_m_mobile_display_parse.js
 *
 * 这些断言对应真实接口形状。解析失败时页面会空白、字段变成 -- 或提交 422。
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

const root = path.join(__dirname, '..');
const parsePath = path.join(root, 'frontend', 'm', 'js', 'm-parse.js');
assert(fs.existsSync(parsePath), '应提供 frontend/m/js/m-parse.js 统一解析移动端接口');

const sandbox = { window: {}, console };
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(parsePath, 'utf8'), sandbox);
const P = sandbox.MParse;
assert(P, 'm-parse.js 应挂载 window.MParse');

// 1. 资讯列表 data.items
const news = P.pickList({
  success: true,
  data: { items: [{ id: 1, title: '央行开展逆回购' }], total: 1 }
});
assert(news.length === 1 && news[0].title === '央行开展逆回购', '资讯列表应从 data.items 取出');

// 2. 资金排行 data.items，净额字段
const boardRank = P.pickList({
  success: true,
  data: { items: [{ board_name: '证券', main_net_inflow: 5508000000 }] }
});
assert(boardRank.length === 1, '板块资金排行应从 data.items 取出');
assert(P.netInflow(boardRank[0]) === 5508000000, '板块资金应读取 main_net_inflow');
assert(P.netInflow({ net_amount: -1200 }) === -1200, '个股资金应读取 net_amount');

// 3. 换手率榜参数
assert(P.rankingType('turnover') === 'turnover_rate', '换手率榜应映射为 turnover_rate');
assert(P.rankingType('rise') === 'rise', '涨幅榜 ranking_type 应保持 rise');

// 4. 交易台现金与清单
const desk = {
  success: true,
  data: {
    portfolio: { cash: { cash_amount: 128000.5 } },
    checklist: { items: [{ code: '600519', name: '贵州茅台', trade_hint: '回踩买入' }] }
  }
};
assert(P.cashAmount(desk) === 128000.5, '现金应读取 portfolio.cash.cash_amount');
const plans = P.checklistItems(desk);
assert(plans.length === 1 && plans[0].code === '600519', '计划清单应读取 checklist.items');

// 5. 指标历史嵌套对象
const flat = P.flattenIndicatorRow({
  date: '2026-12-16',
  market_type: 'CN',
  ma: { ma5: 1401.2, ma10: 1390.5 },
  macd: { dif: 1.2, dea: 0.8, macd: 0.4 }
});
assert(flat.ma5 === 1401.2, '均线页应展开 ma.ma5');
assert(flat.dif === 1.2, 'MACD 页应展开 macd.dif');
assert(flat.market_type == null, '展开后不应把 market_type 当成指标值');

// 6. 板块领涨与成交额
assert(P.boardLeader({ leading_stock_name: '中信证券' }) === '中信证券', '板块领涨应读取 leading_stock_name');
assert(P.boardAmount({ amount: 123456789 }) === 123456789, '板块成交额应读取 amount');

// 7. 轮动象限中文
assert(P.quadrantLabel('leading') === '领先', '轮动象限 leading 应显示领先');
assert(P.quadrantLabel('weakening') === '转弱', '轮动象限 weakening 应显示转弱');

// 8. SEPA data.rows / CUPB data.items
assert(P.pickList({ data: { rows: [{ code: '000001' }] } }).length === 1, 'SEPA 应从 data.rows 取出');
assert(P.pickList({ data: { items: [{ code: '000002' }] } }).length === 1, 'CUPB 应从 data.items 取出');

// 9. 多策略 summaries
const strat = P.multiStrategyRows({
  strategies: ['gms', 'urt'],
  summaries: {
    gms: { strategy: 'gms', name: 'GMS', hit: true, score: 82.5 },
    urt: { strategy: 'urt', name: 'URT', hit: false, score: 41 }
  }
});
assert(strat.length === 2 && strat[0].hit === true && strat[1].strategy === 'urt', '多策略应读取 summaries 而不是 strategies 字符串数组');

// 10. 自选分组接口直接返回数组
const groups = P.pickList([{ group_name: '核心持仓' }, { group_name: '观察' }]);
assert(groups.length === 2 && groups[0].group_name === '核心持仓', '自选分组应接受原始数组');

// 11. 本地日期，避免 UTC 切日
const local = P.localDate(new Date(2026, 11, 18, 1, 0, 0));
assert(local === '2026-12-18', '默认日期应使用本地日历日');

// 12. 风险等级中文
assert(P.riskLabel('low') === '低', '风险等级 low 应显示为低');
assert(P.riskLabel('high') === '高', '风险等级 high 应显示为高');

function read(rel) {
  return fs.readFileSync(path.join(root, rel), 'utf8');
}

const newsJs = read('frontend/m/js/news.js');
const analysisJs = read('frontend/m/js/analysis.js');
const marketsJs = read('frontend/m/js/markets.js');
const tradeJs = read('frontend/m/js/trade.js');
const screeningJs = read('frontend/m/js/screening.js');
const indicatorDataJs = read('frontend/m/js/indicator_data.js');
const indicatorDetailsJs = read('frontend/m/js/indicator_details.js');
const stockJs = read('frontend/m/js/stock.js');
const loginJs = read('frontend/m/js/login.js');
const watchlistJs = read('frontend/m/js/watchlist.js');

assert(newsJs.includes('MParse.pickList') && newsJs.includes('category_id'), '资讯页应解析 data.items 并传 category_id');
assert(analysisJs.includes('board_kind=') && analysisJs.includes('MParse.pickList'), '大盘资金应传 board_kind 并解析排行列表');
assert(analysisJs.includes('/api/market/concept_board/list'), '分析页概念板块应走带指标的 list 接口');
assert(analysisJs.includes('board_role_label') && analysisJs.includes('board_labels'), '领涨中军应读取角色和板块标签');
assert(marketsJs.includes('MParse.rankingType') && marketsJs.includes('MParse.boardLeader'), '行情页换手率与板块领涨字段应对齐接口');
assert(marketsJs.includes('MParse.netInflow') && marketsJs.includes('MParse.quadrantLabel'), '资金气泡净流入和轮动中文象限应对齐');
assert(tradeJs.includes('MParse.cashAmount') && tradeJs.includes('MParse.checklistItems'), '交易台应读取现金与计划清单');
assert(tradeJs.includes("source: 'stock_analysis'") && tradeJs.includes('code:'), '新增计划应提交 code 与合法 source');
assert(tradeJs.includes('entry_price') && tradeJs.includes('pnl_percent'), '正式持仓应读取 entry_price 与 pnl_percent');
assert(screeningJs.includes('MParse.pickList') && screeningJs.includes('limit:'), '选股页应解析 rows/items，CUPB 应传 limit');
assert(indicatorDataJs.includes('MParse.flattenIndicatorRow'), '指标历史应展开嵌套均线对象');
assert(indicatorDetailsJs.includes('/api/admin/indicators/history'), '指标明细应走无需管理员的 history 接口');
assert(stockJs.includes('MParse.multiStrategyRows') && stockJs.includes('indicator_data.html'), '个股诊断应读取 summaries，并提供指标入口');
assert(loginJs.includes('/api/stock/stock_basic_info_all'), '登录预加载应请求真实股票基本信息接口');
assert(watchlistJs.includes('MParse.pickList'), '自选分组应解析原始数组');

[
  'frontend/m/news.html',
  'frontend/m/markets.html',
  'frontend/m/analysis.html',
  'frontend/m/trade.html',
  'frontend/m/screening.html',
  'frontend/m/stock.html',
  'frontend/m/indicator_data.html',
  'frontend/m/indicator_details.html',
  'frontend/m/login.html',
  'frontend/m/watchlist.html'
].forEach(function (html) {
  assert(read(html).includes('js/m-parse.js'), html + ' 应引入 m-parse.js');
});

console.log('test_m_mobile_display_parse: ok');
