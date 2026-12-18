/**
 * 移动端个股详情 / 分析频道：接口契约绑定冒烟
 * 运行：node test/test_m_stock_analysis_api_bind.js
 */
const fs = require('fs');
const path = require('path');

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

const root = path.join(__dirname, '..');
const stockJs = fs.readFileSync(path.join(root, 'frontend', 'm', 'js', 'stock.js'), 'utf8');
const analysisJs = fs.readFileSync(path.join(root, 'frontend', 'm', 'js', 'analysis.js'), 'utf8');
const stockHtml = fs.readFileSync(path.join(root, 'frontend', 'm', 'stock.html'), 'utf8');
const analysisHtml = fs.readFileSync(path.join(root, 'frontend', 'm', 'analysis.html'), 'utf8');

// 1. 资金流向：data 是对象，序列在 data.series；净额字段是 net_amount
assert(stockJs.includes('/api/stock_fund_flow/daily'), '个股详情应请求资金流向日接口');
assert(
  stockJs.includes('fData.series') || stockJs.includes('fRes.data.series') || stockJs.includes('data.series'),
  '资金流向应从 data.series 取序列，不能把 data 当数组'
);
assert(stockJs.includes('net_amount'), '资金流向应读取 net_amount');
assert(
  !/Array\.isArray\(\s*fRes\.data\s*\)\s*\?\s*fRes\.data\.slice/.test(stockJs),
  '资金流向不得再把 fRes.data 当数组切片'
);

// 2. 已自选状态：走真实列表接口，并按 code / stock_code 匹配
assert(
  stockJs.includes("'/api/watchlist'") || stockJs.includes('"/api/watchlist"') || stockJs.includes('/api/watchlist?'),
  '自选状态应请求 GET /api/watchlist'
);
assert(
  !stockJs.includes('/api/watchlist/codes'),
  '个股详情自选同步不应再依赖 /api/watchlist/codes'
);
assert(
  stockJs.includes('it.code') || stockJs.includes("it['code']") || stockJs.includes('it && (it.code'),
  '自选匹配应读取列表项 code 字段'
);

// 3. 板块轮动：lookback 足够预热，序列在 data.boards，象限在 points 末点
assert(analysisJs.includes('lookback=250'), '板块轮动 lookback 应为 250，保证双 SMA 预热');
assert(!analysisJs.includes('lookback=5'), '板块轮动不得再使用 lookback=5');
assert(
  analysisJs.includes('res.data.boards')
    || analysisJs.includes('payload.boards')
    || /data\.boards/.test(analysisJs),
  '板块轮动应读取 data.boards'
);
assert(analysisJs.includes('points'), '板块轮动应读取板块 points 轨迹');
assert(analysisJs.includes('rs_ratio'), '板块轮动应展示 rs_ratio');

// 4. 财务 Tab / 复盘关键指标：不得直接输出英文键
assert(stockJs.includes('净资产收益率') || stockJs.includes('市盈率'), '财务 Tab 应使用中文字段名');
assert(
  !/Object\.entries\(fin\)[\s\S]{0,200}esc\(kv\[0\]\)/.test(stockJs),
  '财务 Tab 不得直接输出英文键名'
);
assert(
  analysisJs.includes('labelOf(kv[0])') || analysisJs.includes('labelOf(kv[0]'),
  '复盘关键指标应通过 labelOf 映射中文'
);
assert(
  !/复盘关键指标[\s\S]{0,400}esc\(kv\[0\]\)/.test(analysisJs),
  '复盘关键指标不得直接输出英文键名'
);

// 5. RS 强度：使用后端真实分页参数
assert(analysisJs.includes('page_size='), 'RS 强度应传 page_size');
assert(analysisJs.includes('market='), 'RS 强度应传 market');
assert(
  !/\/api\/analysis\/rs-ratings\?limit=/.test(analysisJs),
  'RS 强度不得再用会被忽略的 limit 参数'
);

assert(/stock\.js\?v=/.test(stockHtml), 'stock.html 应带缓存版本');
assert(/analysis\.js\?v=/.test(analysisHtml), 'analysis.html 应带缓存版本');

console.log('test_m_stock_analysis_api_bind: ok');
