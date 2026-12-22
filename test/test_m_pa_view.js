/**
 * 移动端公共价格行为组件：夹具渲染、折叠、子块失败
 * 运行：node test/test_m_pa_view.js
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

const root = path.join(__dirname, '..');
const viewPath = path.join(root, 'frontend', 'm', 'components', 'm-pa-view.js');
assert(fs.existsSync(viewPath), '应提供 frontend/m/components/m-pa-view.js');

function makeHost() {
  const host = {
    _html: '',
    _handlers: {},
    get innerHTML() { return this._html; },
    set innerHTML(v) { this._html = String(v == null ? '' : v); },
    querySelectorAll(sel) {
      const html = this._html;
      if (sel === '[data-m-pa-toggle]') {
        const nodes = [];
        const re = /data-m-pa-toggle="([^"]+)"/g;
        let m;
        while ((m = re.exec(html))) {
          const key = m[1];
          nodes.push({
            getAttribute: function (name) {
              return name === 'data-m-pa-toggle' ? key : null;
            },
            addEventListener: (ev, fn) => {
              if (ev === 'click') host._handlers[key] = fn;
            }
          });
        }
        return nodes;
      }
      if (sel === '[data-m-pa-chart]') {
        const nodes = [];
        const re = /data-m-pa-chart="([^"]+)"/g;
        let m;
        while ((m = re.exec(html))) {
          nodes.push({ id: m[1], getAttribute: function () { return m[1]; } });
        }
        return nodes;
      }
      return [];
    },
    querySelector() { return null; },
    clickToggle(key) {
      const fn = this._handlers[key];
      assert(typeof fn === 'function', '应能为折叠键绑定点击：' + key);
      fn();
    }
  };
  return host;
}

const sandbox = {
  window: {},
  document: {
    createElement: function () { return makeHost(); },
    getElementById: function () { return null; }
  },
  URLSearchParams,
  console
};
sandbox.window = sandbox;
sandbox.window.MFormat = {
  escapeHtml: function (s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  },
  pct: function (v) { return String(v); },
  price: function (v) { return v == null ? '--' : String(v); },
  amount: function (v) { return String(v); },
  trendClass: function () { return ''; }
};
sandbox.window.__chartOptions = [];
sandbox.window.MChart = {
  create: function () {
    return {
      setOption: function (opt) { sandbox.window.__chartOptions.push(opt); },
      setReadout: function () {},
      dispose: function () {}
    };
  }
};

vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(viewPath, 'utf8'), sandbox);
const MPaView = sandbox.window.MPaView || sandbox.MPaView;
assert(MPaView, 'm-pa-view.js 应挂载 window.MPaView');

assert(MPaView.foldItems([1, 2, 3, 4, 5, 6, 7], false, 5).length === 5, '折叠默认只露 5 条');
assert(MPaView.foldItems([1, 2, 3, 4, 5, 6, 7], true, 5).length === 7, '展开后应返回完整列表');

const bundle = {
  market_view: { ok: true, bias: 'bullish', bias_label: '偏多', summary: '结构偏多', bullets: ['日线结构偏多'] },
  breadth: { available: true, member_count: 300, quoted_count: 298, up_count: 180, down_count: 110, flat_count: 8, up_ratio: 0.6, median_change_percent: 0.4 },
  leaders: { available: true, gainers: [{ code: '000001', name: '平安银行', change_percent: 2.1 }], losers: [] },
  sector_contrib: { available: true, disclaimer: '行业贡献按成分成交额加权近似，非官方指数权重，仅供对照。', items: Array.from({ length: 7 }, (_, i) => ({ board_name: '行业' + i, member_count: 3, weighted_change_percent: 1, approx_contribution: 0.1 })) },
  swing: { ok: true, payload: { market_structure: { trend: 'uptrend', trend_label: '上升趋势', zigzag: [{ date: '2026-12-16', price: 10.1 }, { date: '2026-12-17', price: 10.4 }], smc: { summary: '看涨', order_blocks: Array.from({ length: 6 }, (_, i) => ({ direction: 'bullish', low: 10, high: 11, status: 'active', label: 'OB' + i })), fvgs: [], events: [{ bar_date: '2026-12-17', type: 'BOS', direction: 'bullish' }] } }, weekly: { trend: 'uptrend', trend_label: '上升趋势' } } },
  pattern: { ok: false, error: '形态识别失败' },
  levels: { ok: true, data: { nearest_support: 10.2, nearest_resistance: 12.4, support_levels: [10.2, 9.8], resistance_levels: [12.4, 13.1] } },
  gann: { ok: true, payload: { gann_trend: { verdict: { bias: 'bullish', summary: '江恩偏多' }, scale_note: '1x1 几何参考', angles: [{ name: '1x1', price: 11.2 }] } } }
};

const host = makeHost();
MPaView.render(host, bundle, { assetType: 'index', showSectorContrib: true, foldLimit: 5 });
const html = host.innerHTML;
assert(html.includes('偏多'), '应渲染环境研判偏多');
assert(html.includes('环境对照结论，非买卖或仓位建议'), '应保留环境研判免责声明');
assert(html.includes('非官方指数权重'), '应保留行业贡献免责声明');
assert(html.includes('行业0') && html.includes('行业4'), '默认应展示前 5 条行业贡献');
assert(!html.includes('行业5'), '默认不应露出第 6 条行业贡献');
assert(!html.includes('OB5'), '默认 OB 列表不应露出第 6 条');
assert(html.includes('形态识别失败'), '形态失败应只替换该子块');
assert(html.includes('阻力支撑位'), '关位区块标题应为阻力支撑位');
assert(html.includes('近端支撑') || html.includes('10.2'), '形态失败后关位仍应展示');
assert(html.includes('9.8'), '支撑列表应能渲染数值型 support_levels');
assert(html.includes('13.1'), '阻力列表应能渲染数值型 resistance_levels');
assert(html.includes('上升趋势'), '日线趋势应展示中文 trend_label，而不是 uptrend');
assert(!html.includes('>uptrend<') && !/>\s*uptrend\s*</.test(html), '趋势主文案不应直接露出英文键 uptrend');
assert(html.includes('2026-12-17') && html.includes('BOS'), 'SMC 事件应展示 bar_date');
assert(html.includes('1x1 几何参考') || html.includes('1x1'), '江恩区应给出关键角度或 scale 说明');
assert(sandbox.window.__chartOptions.length > 0, '无 bars 时应能用 zigzag 或回退收盘序列画波段图');
const swingOpt = sandbox.window.__chartOptions[0] || {};
const swingSeries = (swingOpt.series && swingOpt.series[0]) || {};
assert(swingSeries.markPoint && Array.isArray(swingSeries.markPoint.data) && swingSeries.markPoint.data.length > 0, 'SMC 图应标注 BOS/CHOCH 事件');
assert(String((swingSeries.markPoint.data[0] && swingSeries.markPoint.data[0].name) || '').indexOf('BOS') >= 0, '事件标记应显示 BOS');

host.clickToggle('sector_contrib');
assert(host.innerHTML.includes('行业5') && host.innerHTML.includes('行业6'), '展开行业贡献后应显示全部');
host.clickToggle('order_blocks');
assert(host.innerHTML.includes('OB5'), '展开 OB 后应显示第 6 条');

const q0 = MPaView.buildIndexBundleQuery({ code: '000001' });
assert(!q0.has('date'), '未选基准日时不应传 date');
assert(q0.get('use_realtime') === 'false', '默认 use_realtime 应为 false');

const q1 = MPaView.buildIndexBundleQuery({ code: '000001', date: '2026-12-17' });
assert(q1.get('date') === '2026-12-17', '选了基准日应传 date');
assert(q1.get('use_realtime') === 'false', '选了基准日应强制 use_realtime=false');

const q2 = MPaView.buildIndexBundleQuery({ code: '000001', useRealtime: true, date: '2026-12-17' });
assert(q2.get('use_realtime') === 'true', '实时分析应传 use_realtime=true');
assert(!q2.has('date'), '实时分析不应传历史 date');

const patternHost = makeHost();
MPaView.render(patternHost, {
  pattern: {
    ok: true,
    items: [{ pattern_type: 'double_bottom', status: 'confirmed', key_levels: { neckline: 12.3 } }],
    tactical: { bias_label: '偏多', rationale: '双底确认后短线偏多' },
    asof: '2026-12-17',
    invalidated_count: 0
  },
  swing: { ok: false, error: '波段分析失败' },
  levels: { ok: false, error: '关位失败' },
  gann: { ok: false, error: '江恩失败' }
}, { assetType: 'stock', showSectorContrib: false, foldLimit: 5 });
assert(patternHost.innerHTML.includes('双底'), '形态列表应把 pattern_type 译成中文名');
assert(patternHost.innerHTML.includes('12.3'), '形态列表应展示关键价位');
assert(patternHost.innerHTML.includes('双底确认后短线偏多'), '形态结论应读取 tactical.rationale');

sandbox.window.__chartOptions = [];
const ohlcHost = makeHost();
MPaView.render(ohlcHost, bundle, {
  assetType: 'stock',
  showSectorContrib: false,
  foldLimit: 5,
  fallbackCloses: [
    { date: '2026-12-16', open: 10.0, high: 10.3, low: 9.9, close: 10.1 },
    { date: '2026-12-17', open: 10.1, high: 10.5, low: 10.0, close: 10.4 }
  ]
});
const ohlcSeries = ((sandbox.window.__chartOptions[0] || {}).series || [])[0] || {};
assert(ohlcSeries.type === 'candlestick', '有 OHLC 回退序列时应绘制 K 线');
assert(ohlcSeries.markPoint && ohlcSeries.markPoint.data && ohlcSeries.markPoint.data.length > 0, 'K 线应叠加 SMC 事件标记');

console.log('test_m_pa_view: ok');
