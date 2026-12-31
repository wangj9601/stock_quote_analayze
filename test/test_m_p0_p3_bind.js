/**
 * 移动端 P0-P3 闭环与补齐绑定
 * 运行：node test/test_m_p0_p3_bind.js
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

const analysisJs = read('frontend/m/js/analysis.js');
const analysisHtml = read('frontend/m/analysis.html');
const tradeJs = read('frontend/m/js/trade.js');
const tradeHtml = read('frontend/m/trade.html');
const stockJs = read('frontend/m/js/stock.js');
const screeningJs = read('frontend/m/js/screening.js');
const screeningHtml = read('frontend/m/screening.html');
const watchlistJs = read('frontend/m/js/watchlist.js');
const watchlistHtml = read('frontend/m/watchlist.html');
const marketsJs = read('frontend/m/js/markets.js');
const marketsHtml = read('frontend/m/markets.html');
const indexJs = read('frontend/m/js/index.js');
const indexDetailJs = read('frontend/m/js/index_detail.js');
const indexDetailHtml = read('frontend/m/index_detail.html');
const boardJs = read('frontend/m/js/board_detail.js');
const newsJs = read('frontend/m/js/news.js');
const paView = read('frontend/m/components/m-pa-view.js');
const drawer = read('frontend/js/agent_drawer.js');
const router = read('frontend/js/viewport-router.js');
const pagesCss = read('frontend/m/css/m-pages.css');
const shellCss = read('frontend/m/css/m-shell.css');
const watchlistApi = read('backend_api/watchlist_manage.py');

// P0 复盘
assert(analysisJs.includes('/api/market_review/smc-trade-grade'), '日复盘应拉取交易级 SMC');
assert(analysisJs.includes('/api/stock/trade-observe/add'), '复盘应能加入交易观察');
assert(analysisJs.includes('加入观察'), '复盘启动/SMC 应有加入观察按钮');
assert(analysisJs.includes('/api/stock/trade-observe/codes'), '复盘应读取已观察代码避免重复加入');

// P0 推荐
assert(tradeJs.includes('/api/recommend/brief'), '策略推荐应请求 brief');
assert(tradeJs.includes('horizon=weekly') || tradeJs.includes("'weekly'") || tradeJs.includes('"weekly"'), '策略推荐应支持周频');
assert(tradeJs.includes('monthly'), '策略推荐应支持月频');
assert(tradeJs.includes('/api/recommend/asof-dates'), '策略推荐应加载截至日');
assert(tradeJs.includes('/api/recommend/structure-ideas'), '策略推荐应支持结构资金');
assert(tradeJs.includes('/api/recommend/add-observe'), '策略推荐应能加入观察');
assert(!/esc\(brief\.summary\)/.test(tradeJs), '推荐摘要不得直接转义对象');

// P0 交易台
assert(tradeJs.includes('/checklist/items/') && tradeJs.includes('/confirm'), '交易计划应能确认');
assert(tradeJs.includes('/ordered'), '交易计划应能标记已下单');
assert(tradeJs.includes('/fill'), '交易计划应能回填成交');
assert(tradeJs.includes('checklist/refresh'), '交易计划应能刷新清单');
assert(tradeJs.includes("formal-trade/from-observe"), '观察池应能转正式');
assert(tradeJs.includes("trade-observe/") && tradeJs.includes('MApi.del'), '观察池应能移除');

// P0 资讯剩余
assert(stockJs.includes('data-news-filter') || stockJs.includes('newsFilter'), '个股资讯应能按新闻/公告/研报筛选');
assert(stockJs.includes('pdf_redirect') || stockJs.includes('打开原文'), '个股资讯应能打开公告/研报原文');
assert(stockJs.includes('news_limit=50'), '个股资讯新闻条数应对齐桌面 50');

// P1 助手全屏
assert(fs.existsSync(path.join(root, 'frontend', 'm', 'agent.html')), '应提供移动端 AI 全屏页');
assert(drawer.includes('/m/agent.html'), '移动端助手全屏应进入 /m/agent.html');
assert(!/onMobile \? '\/agent\.html'/.test(drawer), '移动端全屏不得再打开桌面 agent.html');
assert(router.includes("'agent.html'"), '分流白名单应包含 agent.html');

// P1 观察闭环
assert(screeningJs.includes('/api/stock/trade-observe/add'), '选股结果应能加入观察');
assert(analysisJs.includes('board-signals/observe') || analysisJs.includes('/api/stock/trade-observe/add'), '板块/分析应能加入观察');

// P1 经典策略
['cyb-midline-strategy', 'parking-apron-strategy', 'backtrace-ma250-strategy', 'high-tight-flag-strategy', 'one-yang-three-lines', 'canslim'].forEach(function (p) {
  assert(screeningJs.includes(p), '选股应接入 ' + p);
});
assert(screeningHtml.includes('data-strategy="canslim"') && screeningHtml.includes('创业板中线'), '选股页应露出经典策略胶囊');

// P1 分析入口（三合一指数分析：顶层 index-ai + 二级大盘/行业/概念子栏）
assert(analysisHtml.includes('data-tab="stock-ai"') && analysisHtml.includes('data-tab="index-ai"'), '分析频道应有个股/指数入口');
assert(analysisHtml.includes('channel.analyze.tab.industry_index') && analysisHtml.includes('channel.analyze.tab.concept_index'), '指数入口应覆盖行业/概念权限');
assert(analysisJs.includes('data-ik="industry"') && analysisJs.includes('data-ik="concept"'), '指数分析二级子栏应包含行业/概念切换');
assert(analysisHtml.includes('technical') && !analysisHtml.includes('data-tab="report"'), '分析频道应保留技术工具并已移除无价值的分析报告');
assert(analysisJs.includes('/api/analysis/levels/'), '技术工具应请求关位接口');

// P1 自选分组
assert(watchlistHtml.includes('mWlManageBtn') || watchlistJs.includes('管理分组'), '自选应能管理分组');
assert(watchlistJs.includes('/api/watchlist/groups') && watchlistJs.includes('MApi.del'), '自选应能新建/删除分组');
assert(watchlistJs.includes('/api/watchlist/import') && watchlistJs.includes('/api/watchlist/export'), '自选应能导入导出');
assert(watchlistApi.includes('groups/{group_id}') && (watchlistApi.includes('rename_watchlist_group') || watchlistApi.indexOf('@router.put("/groups/{group_id}")') >= 0), '后端应提供分组重命名');

// P1 行情热门/统计
assert(marketsJs.includes('hot') && (marketsJs.includes('热门关注') || marketsHtml.includes('热门关注')), '行情页应有热门关注');
assert(marketsJs.includes('stats') && (marketsJs.includes('市场统计') || marketsHtml.includes('市场统计')), '行情页应有市场统计');
assert(!/Math\.random\(/.test(marketsJs), '热门/统计不得使用随机数冒充行情');

// P2 列表
assert(/page_size/.test(boardJs) && boardJs.includes('加载更多'), '板块成分应能继续加载');
assert(!/slice\(0,\s*50\)/.test(analysisJs), '分析板块/资金列表不应再截成 50 条');
assert(analysisJs.includes('page_size') && analysisJs.includes('加载更多'), 'RS 应能加载更多');
assert(newsJs.includes('page:') || newsJs.includes('page +') || newsJs.includes('page++') || newsJs.includes('加载更多'), '资讯列表应能翻页');
assert(marketsJs.includes('auction') && marketsJs.includes('加载更多'), '集合竞价应能加载更多');

// P2 指数 K 线
assert(indexDetailHtml.includes('data-period') && indexDetailHtml.includes('data-main-ind'), '指数详情应有周期和均线切换');
assert(indexDetailJs.includes('MKlineInd') && indexDetailJs.includes('weekly'), '指数详情应能画周/月K并叠加均线');

// P2 评分页
['gms', 'csb', 'sbbr', 'rpe', 'smc'].forEach(function (k) {
  assert(fs.existsSync(path.join(root, 'frontend', 'm', 'stock_' + k + '_score_detail.html')), '应提供 ' + k + ' 评分详情页');
  assert(router.includes("'stock_" + k + "_score_detail.html'"), '分流白名单应包含 ' + k + ' 评分页');
  assert(stockJs.includes('stock_' + k + '_score_detail.html'), '个股追溯入口应包含 ' + k + ' 评分明细');
});

// P2 图表
assert(paView.includes('dispose') && paView.includes('_mPaChart'), '价格行为折叠重绘前应释放旧图表');
assert(/main_net_inflow[\s\S]{0,220}089981/.test(stockJs), '主力净流入柱应按正负着色');

// P2 触控
assert(/\.m-chip\s*\{[\s\S]{0,180}(min-height:\s*44px|height:\s*44px)/.test(shellCss), '芯片热区应达到 44px');
assert(/\.m-segment-btn\s*\{[\s\S]{0,120}(min-height:\s*44px|height:\s*44px)/.test(pagesCss), '分段按钮热区应达到 44px');

// P3
assert(indexJs.includes('idx.volume') && (indexJs.includes('timestamp') || indexJs.includes('update_time')), '首页指数卡应展示成交量和更新时间');
assert(shellCss.includes('prefers-reduced-motion'), '移动端样式应尊重减少动态效果');
assert(!/setInterval\(/.test(indexJs + watchlistJs + marketsJs + stockJs), '看盘页应保持手动刷新，不恢复已关闭的定时刷新');

const htmlFiles = fs.readdirSync(path.join(root, 'frontend', 'm')).filter(function (n) { return n.endsWith('.html'); });
htmlFiles.forEach(function (name) {
  const html = read('frontend/m/' + name);
  if (html.includes('?v=')) {
    assert(html.includes('20261223b') || html.includes('20261223c') || html.includes('20261223d') || html.includes('20261223e'), name + ' 静态资源版本应统一到 20261223b/c/d/e');
  }
});

console.log('test_m_p0_p3_bind: ok');
