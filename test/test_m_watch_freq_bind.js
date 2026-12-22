/**
 * 移动端高频看盘：K线指标、所属板块、竞价/龙虎日期、板块行情头
 * 运行：node test/test_m_watch_freq_bind.js
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

const root = path.join(__dirname, '..');
function read(rel) {
  return fs.readFileSync(path.join(root, rel), 'utf8');
}

const stockHtml = read('frontend/m/stock.html');
const stockJs = read('frontend/m/js/stock.js');
const boardHtml = read('frontend/m/board_detail.html');
const boardJs = read('frontend/m/js/board_detail.js');
const marketsHtml = read('frontend/m/markets.html');
const marketsJs = read('frontend/m/js/markets.js');
const indPath = path.join(root, 'frontend', 'm', 'js', 'm-kline-ind.js');

assert(fs.existsSync(indPath), '应提供 frontend/m/js/m-kline-ind.js');
assert(stockHtml.includes('m-kline-ind.js?v=20261222d'), '个股页应引入指标脚本');
assert(stockHtml.includes('data-period="quarterly"') && stockHtml.includes('data-period="annual"'), '个股页应有季K/年K');
assert(stockHtml.includes('data-main-ind="boll"') && stockHtml.includes('data-sub-ind="macd"'), '个股页应有主图/副图指标切换');
assert(stockHtml.includes('id="mStockBoards"') && stockHtml.includes('id="mQPrev"'), '个股页应有所属板块和昨收');
assert(stockHtml.includes('js/stock.js?v=20261222d'), '个股脚本版本应升到 20261222d');
assert(stockJs.includes("indicator=macd,kdj,rsi,boll"), 'K线应请求 MACD/KDJ/RSI/BOLL');
assert(stockJs.includes('/industry_boards'), '个股页应请求所属行业概念');
assert(stockJs.includes('mStockAuctionDate') && stockJs.includes('auction/stock/'), '个股竞价应支持改日期');
assert(stockJs.includes('/api/market/auction/list?page=1&page_size=1'), '个股竞价无日期时应回落到最近竞价日');
assert(stockJs.includes('m-date-filter-row') && marketsJs.includes('m-date-filter-row'), '日期筛选应使用独立样式，避免覆盖筛选页两列布局');
assert(stockJs.includes('MKlineInd.enrich'), 'K线应走指标补算');

assert(boardHtml.includes('js/board_detail.js?v=20261222d'), '板块脚本版本应升到 20261222d');
assert(boardJs.includes('latest_price') && boardJs.includes('up_count') && boardJs.includes('down_count'), '板块行情头应展示指数点位和涨跌家数');
assert(boardJs.includes('成交额') && boardJs.includes('turnover_rate'), '板块行情头应展示成交额和换手率');

assert(marketsHtml.includes('js/markets.js?v=20261222d'), '行情脚本版本应升到 20261222d');
assert(marketsJs.includes('mDragonDate') && marketsJs.includes('board_type='), '龙虎榜应支持日期和机构/游资筛选');
assert(marketsJs.includes('mAuctionDate') && marketsJs.includes('stage='), '集合竞价应支持日期和阶段筛选');

const sandbox = { window: {} };
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(indPath, 'utf8'), sandbox);
const Ind = sandbox.window.MKlineInd;
assert(Ind && typeof Ind.enrich === 'function', '应导出 enrich');

const rows = [];
for (let i = 0; i < 40; i++) {
  const close = 10 + i * 0.1;
  rows.push({ date: '2026-01-' + String((i % 28) + 1).padStart(2, '0'), open: close - 0.05, high: close + 0.08, low: close - 0.08, close: close, volume: 1000 + i * 10 });
}
const pack = Ind.enrich(rows);
assert(pack.ma5[3] == null && pack.ma5[4] != null, 'MA5 应从第 5 根开始有值');
assert(pack.ma5[39] > pack.ma5[20], '上升序列的 MA5 应抬升');
assert(pack.dif[39] != null && pack.dea[39] != null, 'MACD 应能补算');
assert(pack.k[39] != null && pack.rsi6[39] != null, 'KDJ/RSI 应能补算');
assert(pack.boll_upper[39] > pack.boll_mid[39] && pack.boll_mid[39] > pack.boll_lower[39], '布林上轨应高于中轨和下轨');
assert(pack.mavol5[10] != null, 'MAVOL 应能补算');

const apiRows = rows.map(function (r, i) { return Object.assign({}, r, { ma5: 99 + i }); });
assert(Ind.enrich(apiRows).ma5[10] === 109, '接口已有均线时应优先用接口值');
const partialRows = rows.map(function (r, i) { return i < 30 ? Object.assign({}, r, { ma5: 88 }) : Object.assign({}, r); });
const partial = Ind.enrich(partialRows);
assert(partial.ma5[10] === 88, '接口有值的交易日应继续用接口均线');
assert(partial.ma5[39] != null && partial.ma5[39] !== 88, '接口缺近期均线时应按收盘价补算');

console.log('test_m_watch_freq_bind: ok');
