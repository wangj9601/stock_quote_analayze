/**
 * 移动端策略追溯壳层：分数字段、信号、收盘价、嵌套因子
 * 运行：node test/test_m_trace_shell.js
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

const root = path.join(__dirname, '..');
const shellPath = path.join(root, 'frontend', 'm', 'components', 'm-trace-shell.js');
assert(fs.existsSync(shellPath), '应提供 frontend/m/components/m-trace-shell.js');

const sandbox = {
  window: {},
  document: {
    getElementById: function () { return null; },
    createElement: function () { return { style: {}, addEventListener: function () {} }; }
  },
  URLSearchParams: URLSearchParams
};
sandbox.window = sandbox;
sandbox.window.MFormat = {
  escapeHtml: function (s) { return String(s == null ? '' : s); },
  price: function (v, d) { return Number(v).toFixed(typeof d === 'number' ? d : 2); }
};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(shellPath, 'utf8'), sandbox);
const T = sandbox.window.MTraceShell;
assert(T && typeof T.pickScore === 'function', '应导出 pickScore');

assert(T.pickScore({ score_total: 50 }) === 50, 'GMS 应读取 score_total');
assert(T.pickScore({ sbbr_score: 71.2 }) === 71.2, 'SBBR 应读取 sbbr_score');
assert(T.pickScore({ rs_rating: 96 }) === 96, 'RS 应读取 rs_rating');
assert(T.pickScore({ score: 0 }) === 0, '评分为 0 仍应展示');
assert(T.pickScore({ volume_score: 2, signal_strength: 0.5 }) == null, '量能分和 0-1 强度不应冒充综合分');

assert(T.pickSignal({ buy_type: '右侧', right_buy_signal: true }) === '右侧', 'GMS 应优先展示买点类型');
assert(T.pickSignal({ signal_type_label: '结构观察(等待回踩)' }).indexOf('结构观察') === 0, 'SMC 应读取 signal_type_label');
assert(T.pickSignal({ signal_type: 'catch_up', entry_signal: true }) === '入场' || T.pickSignal({ signal_type: 'catch_up' }) === '补涨', 'RPE 应识别入场或补涨');
assert(T.pickSignal({ signal_type: 'catch_up' }) === '补涨', 'RPE catch_up 应显示补涨');
assert(T.pickSignal({ entry_signal: true, close: 11.6 }) === '入场', 'SBBR 入场应显示入场');
assert(T.pickSignal({ status: 'confirmed', grade: 'C' }) === '已确认 · C', 'CUPB 应展示确认状态和评级');
assert(T.pickSignal({
  signal_strength_level: '强',
  buy_signal: '三阶段：侦测日放量+MA5上穿MA20 → 回调段守关键位且缩量 → 触发日突破侦测日收盘且缩量 — 参考买点'
}) === '强 · 买点', 'VSB 长买点文案应收成强度和买点');

assert(T.pickClose({ last_close: 43.53 }) === 43.53, 'CUPB 应读取 last_close');
assert(T.pickClose({ breakout_close: 10.55 }) === 10.55, 'VSB 应读取 breakout_close');
assert(T.pickClose({ close: 12.22 }) === 12.22, '常规追溯应读取 close');
assert(T.pickDate({ signal_date: '2026-05-12' }) === '2026-05-12', 'VSB 应读取 signal_date');
assert(T.pickDate({ trade_date: '2026-11-20T00:00:00' }) === '2026-11-20', '日期应截到日');

const smcRows = T.extractRows({ success: true, items: [{ trade_date: '2026-11-20', score: 20 }] });
assert(smcRows.length === 1 && smcRows[0].score === 20, 'SMC 应从顶层 items 取序列');
const cupbRows = T.extractRows({ success: true, data: { items: [{ date: '2026-11-20', last_close: 43.53 }] } });
assert(cupbRows.length === 1 && cupbRows[0].last_close === 43.53, 'CUPB 应从 data.items 取序列');
const rpeRows = T.extractRows({ code: '000001', items: [{ date: '2026-10-28', close: 11.31 }] });
assert(rpeRows.length === 1, 'RPE 应从顶层 items 取序列');

assert(T.isDetailPayload({ success: true, score: 57.06, score_detail: { a: 1 }, buy_logic: {} }), 'URT 评分详情应识别为单对象明细');
assert(!T.isDetailPayload({ success: true, data: [], total: 0, code: '000001' }), '空列表信封不应当成评分明细');
assert(!T.isDetailPayload({ success: true, data: { items: [], total: 0 } }), 'CUPB 空历史不应当成评分明细');

const nested = T.flattenFactorEntries({
  score_total: 50,
  score_detail: { structure: { nearest_support: 11.2 } },
  support_levels: [11.2, 11.5],
  _from_cache: true
});
const nestedKeys = nested.map(function (kv) { return kv[0]; });
assert(nestedKeys.indexOf('score_total') >= 0, '抽屉应保留综合分');
assert(nestedKeys.indexOf('score_detail.structure.nearest_support') >= 0, '抽屉应展开嵌套得分明细');
assert(nestedKeys.indexOf('support_levels') >= 0, '抽屉应保留支撑位数组');
assert(nestedKeys.indexOf('_from_cache') < 0, '抽屉应跳过内部缓存标记');
assert(T.formatVal(true) === '是' && T.formatVal(false) === '否', '布尔值应显示是否');
assert(T.formatVal([11.2, 11.5]) === '11.20、11.50', '数值数组应顿号拼接');
assert(T.formatKey('buy_logic.steps[0].name') === 'steps[0] · 名称', '嵌套 name 不应显示成股票名称');
assert(T.formatKey('score_total') === '综合评分', '顶层综合分字段应保持中文标签');

const newest = T.sortRowsByDate([{ date: '2026-09-01' }, { date: '2026-11-13' }], true);
assert(newest[0].date === '2026-11-13', '列表应按日期新到旧');
const ranged = T.filterRowsByRange(
  [{ date: '2026-05-12' }, { date: '2026-11-13' }],
  { start: '2026-09-23', end: '2026-12-22' }
);
assert(ranged.length === 1 && ranged[0].date === '2026-11-13', '应按回溯区间过滤');

const range = T.calcDateRange(90);
assert(/^\d{4}-\d{2}-\d{2}$/.test(range.start) && /^\d{4}-\d{2}-\d{2}$/.test(range.end), '回溯区间应使用本地日期');
assert(range.start <= range.end, '开始日不应晚于结束日');

function read(rel) {
  return fs.readFileSync(path.join(root, rel), 'utf8');
}

const rpeHtml = read('frontend/m/stock_rpe_trace.html');
assert(rpeHtml.includes('limit='), 'RPE 追溯应按接口传 limit');
assert(!rpeHtml.includes('start_date='), 'RPE 接口不接收 start_date，页面不应再传');
assert(read('frontend/m/stock_rs_trace.html').includes('limit='), 'RS 追溯应按回溯天数传 limit');

const urtDetailHtml = read('frontend/m/stock_urt_score_detail.html');
assert(urtDetailHtml.includes("p.get('date')") && urtDetailHtml.includes("p.get('config_id')"), 'URT 评分详情应转发 date 与 config_id');

const vsbHtml = read('frontend/m/stock_vsb_trace.html');
assert(vsbHtml.includes('defaultDays: 365'), 'VSB 默认回溯应覆盖更早的信号日');

[
  'frontend/m/stock_gms_trace.html',
  'frontend/m/stock_urt_trace.html',
  'frontend/m/stock_csb_trace.html',
  'frontend/m/stock_sbbr_trace.html',
  'frontend/m/stock_rpe_trace.html',
  'frontend/m/stock_rs_trace.html',
  'frontend/m/stock_smc_trace.html',
  'frontend/m/stock_cupb_trace.html',
  'frontend/m/stock_vsb_trace.html',
  'frontend/m/stock_urt_score_detail.html',
  'frontend/m/analysis.html',
  'frontend/m/screening.html'
].forEach(function (html) {
  assert(read(html).includes('m-trace-shell.js?v=20261222b'), html + ' 应升级追溯脚本版本');
});

const shellSrc = read('frontend/m/components/m-trace-shell.js');
assert(shellSrc.includes('/api/stock/kline_hist'), '缺收盘价时应回补日 K');
assert(shellSrc.includes('score_total'), '壳层应识别 GMS 综合分字段');

console.log('test_m_trace_shell: ok');
