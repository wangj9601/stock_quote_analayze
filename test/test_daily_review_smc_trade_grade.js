/**
 * 复盘页交易级 SMC：做空行必须全部展示，不能被首页分页或做多列表淹没。
 * 运行：node test/test_daily_review_smc_trade_grade.js
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

function makeEl(id) {
  return {
    id,
    value: '',
    checked: false,
    innerHTML: '',
    textContent: '',
    dataset: {},
    classList: { add() {}, remove() {}, toggle() { return false; } },
    addEventListener() {},
    setAttribute() {},
    removeAttribute() {},
    querySelectorAll() { return []; },
  };
}

function longRow(i) {
  const n = String(i).padStart(2, '0');
  return {
    code: `L${n}`,
    name: `做多股${n}`,
    direction: 'bullish',
    trade_side: 'long',
    trade_side_label: '做多观察',
    trade_grade: 'B',
    event_key: 'choch_bullish',
    event_key_label: '看涨性质转换',
    excess_pct: 10 - i * 0.1,
    trade_zone_label: '同向未补 FVG',
    trade_zone_low: 4.12,
    trade_zone_high: 4.28,
    trade_hint: '做多观察',
  };
}

function shortRow(code, name, excess) {
  return {
    code,
    name,
    direction: 'bearish',
    trade_side: 'short',
    trade_side_label: '做空/回避观察',
    trade_grade: 'A',
    event_key: 'choch_bearish',
    event_key_label: '看跌性质转换',
    excess_pct: excess,
    trade_zone_label: '同向活跃订单块',
    trade_zone_low: 10.1,
    trade_zone_high: 10.4,
    trade_hint: '做空/回避观察',
  };
}

// 对齐 2026-12-17 生产口径：57 条、多 48 / 空 9；按超幅混排后首页 50 条会丢掉后 3 只做空。
const SHORTS = [
  shortRow('688820', '盛合晶微', -3.229),
  shortRow('002321', '华英农业', -2.976),
  shortRow('688227', '品高股份', -2.563),
  shortRow('603261', '立航科技', -2.473),
  shortRow('002226', '江南化工', -2.281),
  shortRow('688256', '寒武纪', -2.142),
  shortRow('600809', '山西汾酒', -1.393),
  shortRow('605507', '国邦医药', -1.296),
  shortRow('601963', '重庆银行', -0.859),
];
const ALL = [];
for (let i = 0; i < 18; i += 1) ALL.push(longRow(i + 1));
ALL.push(SHORTS[0], longRow(19), SHORTS[1]);
for (let i = 19; i < 24; i += 1) ALL.push(longRow(i + 1));
ALL.push(SHORTS[2]);
for (let i = 24; i < 27; i += 1) ALL.push(longRow(i + 1));
ALL.push(SHORTS[3]);
for (let i = 27; i < 31; i += 1) ALL.push(longRow(i + 1));
ALL.push(SHORTS[4]);
for (let i = 31; i < 34; i += 1) ALL.push(longRow(i + 1));
ALL.push(SHORTS[5]);
for (let i = 34; i < 44; i += 1) ALL.push(longRow(i + 1));
ALL.push(SHORTS[6], longRow(45), SHORTS[7], longRow(46), longRow(47), SHORTS[8], longRow(48));
assert(ALL.length === 57, '夹具应为 57 条');
assert(ALL.filter((r) => r.trade_side === 'short').length === 9, '夹具应含 9 只做空');

function jsonResponse(body) {
  return {
    ok: true,
    status: 200,
    json: async () => body,
  };
}

async function main() {
  const els = {
    drTradeDate: makeEl('drTradeDate'),
    drSmcIncludeBos: makeEl('drSmcIncludeBos'),
    drSmcTradeGradeSummary: makeEl('drSmcTradeGradeSummary'),
    drSmcTradeGradeBody: makeEl('drSmcTradeGradeBody'),
  };
  els.drTradeDate.value = '2026-12-17';

  const requested = [];
  const sandbox = {
    console,
    URLSearchParams,
    window: {},
    document: {
      getElementById(id) { return els[id] || null; },
      querySelector() { return null; },
      querySelectorAll() { return []; },
    },
    fetch: async (url) => {
      const u = String(url);
      requested.push(u);
      if (u.includes('/api/stock/trade-observe/codes')) {
        return jsonResponse([]);
      }
      if (u.includes('/api/market_review/smc-trade-grade')) {
        const q = new URL(u, 'http://local.test').searchParams;
        const page = Number(q.get('page') || '1');
        const pageSize = Number(q.get('page_size') || '50');
        const start = (page - 1) * pageSize;
        const items = ALL.slice(start, start + pageSize);
        return jsonResponse({
          success: true,
          data: {
            items,
            total: ALL.length,
            page,
            page_size: pageSize,
            summary: { total: 57, bullish: 48, bearish: 9 },
          },
        });
      }
      throw new Error('unexpected fetch ' + u);
    },
  };
  sandbox.window = sandbox;
  sandbox.global = sandbox;
  sandbox.authFetch = sandbox.fetch;

  const src = fs.readFileSync(
    path.join(__dirname, '..', 'frontend', 'js', 'daily_review.js'),
    'utf8'
  );
  vm.runInNewContext(src, sandbox, { filename: 'daily_review.js' });
  assert(sandbox.DailyReviewPage, 'DailyReviewPage 应挂到全局');

  await sandbox.DailyReviewPage.loadSmcTradeGrade();

  const html = els.drSmcTradeGradeBody.innerHTML || '';
  const summary = els.drSmcTradeGradeSummary.textContent || '';
  assert(summary.includes('空 9'), '摘要应保留做空计数，实际: ' + summary);

  for (const row of SHORTS) {
    assert(
      html.includes(row.name) && html.includes(row.code),
      `做空股票应出现在表格中: ${row.name} ${row.code}`
    );
  }
  assert(html.includes('做空/回避观察'), '表格应显示做空方向文案');

  const shortHead = html.indexOf('做空/回避观察');
  const longHead = html.indexOf('做多观察');
  assert(shortHead >= 0, '应单独给出做空/回避观察分组，避免被做多列表淹没');
  assert(longHead >= 0, '做多分组仍应展示');
  const firstShort = html.indexOf('盛合晶微');
  const firstLong = html.indexOf('做多股01');
  assert(
    firstShort >= 0 && firstLong >= 0 && firstShort < firstLong,
    '做空分组应排在做多之前，打开列表即可看到做空'
  );

  const smcCalls = requested.filter((u) => u.includes('/api/market_review/smc-trade-grade'));
  assert(smcCalls.length >= 1, '应请求交易级 SMC 接口');
  const loaded = smcCalls.reduce((n, u) => {
    const q = new URL(u, 'http://local.test').searchParams;
    return n + Number(q.get('page_size') || '50');
  }, 0);
  assert(
    loaded >= 57 || smcCalls.length >= 2,
    '应拉全 57 条，不能只取首页 50 条'
  );

  console.log('test_daily_review_smc_trade_grade: ok');
}

main().catch((err) => {
  console.error(err && err.stack ? err.stack : err);
  process.exit(1);
});
