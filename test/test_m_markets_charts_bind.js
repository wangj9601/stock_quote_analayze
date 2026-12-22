/**
 * 移动端行情专题：热力图 / 资金气泡 / 相对轮动图形绑定
 * 运行：node test/test_m_markets_charts_bind.js
 */
const fs = require('fs');
const path = require('path');

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

const root = path.join(__dirname, '..');
const html = fs.readFileSync(path.join(root, 'frontend', 'm', 'markets.html'), 'utf8');
const js = fs.readFileSync(path.join(root, 'frontend', 'm', 'js', 'markets.js'), 'utf8');

assert(html.includes('echarts.min.js'), '行情页应引入 ECharts');
assert(html.includes('m-chart.js'), '行情页应引入 m-chart.js');
assert(html.includes('js/markets.js?v=20261222d'), '行情脚本版本应升到 20261222d');
assert(js.includes("type: 'treemap'"), '热力图应使用 treemap 图形');
assert(js.includes("type: 'scatter'"), '资金气泡应使用 scatter 图形');
assert(js.includes('/api/market/heatmap'), '应请求热力图接口');
assert(js.includes('/api/market/fund-bubbles'), '应请求资金气泡接口');
assert(js.includes('/api/market/rotation'), '应请求相对轮动接口');
assert(js.includes('mMarketsChart'), '专题应有图表挂载点');
assert(js.includes('mRotationSlider'), '相对轮动应提供日期滑条');
assert(js.includes('rs_ratio') && js.includes('rs_momentum'), '相对轮动应使用相对强弱与相对动量');
assert(js.includes('main_net_yi') && js.includes('change_percent'), '资金气泡应使用涨跌幅与主力净流入');
assert(js.includes('data-skind'), '热力图/气泡/轮动应支持行业与概念切换');
assert(js.includes('disposeChart'), '切换专题时应释放旧图表');

console.log('test_m_markets_charts_bind: ok');
