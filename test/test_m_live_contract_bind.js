/**
 * 移动端联调契约：结构资金空清单、推荐报价、资讯超时
 * 运行：node test/test_m_live_contract_bind.js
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

const tradeJs = read('frontend/m/js/trade.js');
const stockJs = read('frontend/m/js/stock.js');

assert(
  tradeJs.includes("err.status === 404") || tradeJs.includes('err.status===404'),
  '结构资金 404 应走空态，不得当成加载失败'
);
assert(
  tradeJs.includes('该日暂无结构资金清单'),
  '结构资金空清单应提示该日暂无结构资金清单'
);
assert(
  tradeJs.includes('brief.ideas') || tradeJs.includes('data.ideas') || tradeJs.includes('.ideas'),
  '结构资金应按桌面契约读取 ideas'
);
assert(
  tradeJs.includes('idea.items') || tradeJs.includes('idea && idea.items') || /ideas[\s\S]{0,180}items/.test(tradeJs),
  '结构资金应展开 idea.items'
);
assert(
  tradeJs.includes('month_not_closed') && tradeJs.includes('week_not_closed'),
  '结构资金月末/周末未收盘应展示 withheld 说明'
);
assert(
  tradeJs.includes('quote.close') || tradeJs.includes('it.quote'),
  '策略推荐卡片应读取 quote.close'
);
assert(
  tradeJs.includes('quote.pct_chg') || tradeJs.includes('.pct_chg'),
  '策略推荐卡片应读取 quote.pct_chg'
);
assert(
  /news_combined[\s\S]{0,220}timeoutMs:\s*90000/.test(stockJs),
  '个股综合资讯请求超时应放到 90 秒'
);

console.log('test_m_live_contract_bind: ok');
