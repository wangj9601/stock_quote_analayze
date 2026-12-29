/**
 * 首页指数行情：接口失败或空响应时不得展示模拟点位。
 * 运行：node test/test_home_index_quotes.js
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

function createEl(init) {
  const el = {
    textContent: init && init.textContent ? init.textContent : '',
    innerHTML: '',
    className: '',
    dataset: {},
    children: [],
    querySelector(sel) {
      return (this._map && this._map[sel]) || null;
    },
    querySelectorAll() {
      return [];
    },
  };
  return el;
}

function createCard(code) {
  const valueEl = createEl({ textContent: '0.00' });
  const changeEl = createEl({ textContent: '加载中...' });
  const volumeEl = createEl({ textContent: '成交量: 加载中...' });
  const timeEl = createEl({ textContent: '更新时间: 加载中...' });
  const card = createEl();
  card.dataset.indexCode = code;
  card._map = {
    '.index-value': valueEl,
    '.index-change': changeEl,
    '.index-volume': volumeEl,
    '.index-time': timeEl,
  };
  card.valueEl = valueEl;
  card.changeEl = changeEl;
  card.volumeEl = volumeEl;
  card.timeEl = timeEl;
  return card;
}

function buildDom() {
  const cards = {
    '000001': createCard('000001'),
    '399001': createCard('399001'),
    '399006': createCard('399006'),
    '000300': createCard('000300'),
  };
  const aStock = createEl();
  aStock.querySelector = function (sel) {
    const m = /data-index-code="([^"]+)"/.exec(sel);
    return m ? cards[m[1]] : null;
  };
  aStock.querySelectorAll = function (sel) {
    return sel === '.index-card' ? Object.keys(cards).map(function (k) { return cards[k]; }) : [];
  };
  const elements = {
    'a-stock-content': aStock,
    'hk-stock-content': createEl(),
  };
  return {
    cards,
    document: {
      addEventListener() {},
      getElementById(id) {
        return elements[id] || null;
      },
      querySelector() {
        return null;
      },
      querySelectorAll() {
        return [];
      },
    },
  };
}

function loadHome(fetchImpl) {
  const dom = buildDom();
  const sandbox = {
    console,
    Date,
    Number,
    String,
    isNaN,
    parseFloat,
    setTimeout,
    clearTimeout,
    document: dom.document,
    window: {},
    API_BASE_URL: '',
    authFetch: fetchImpl,
  };
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  const src = fs.readFileSync(path.join(__dirname, '..', 'frontend', 'js', 'home.js'), 'utf8');
  vm.runInContext(src, sandbox);
  return { sandbox, cards: dom.cards };
}

async function testEmptyBodyDoesNotShowMock() {
  const { sandbox, cards } = loadHome(async function () {
    return {
      ok: true,
      status: 200,
      statusText: 'OK',
      async json() {
        throw new SyntaxError('Unexpected end of JSON input');
      },
      async text() {
        return '';
      },
    };
  });
  await sandbox.loadMarketIndices();
  const shown = cards['000001'].valueEl.textContent;
  assert(shown !== '3234.56', '空响应不得展示模拟上证点位 3234.56，实际=' + shown);
  assert(shown === '--', '失败时应显示 -- 而不是假行情，实际=' + shown);
}

async function testRealPayloadRendersClose() {
  const payload = {
    success: true,
    data: [
      { code: '000001', name: '上证指数', current: 3553.6697, change: -4.067, change_percent: -0.114, volume: 380010460, timestamp: '2026-12-28 17:11:16' },
      { code: '399001', name: '深证成指', current: '10274.878', change: '-35.175', change_percent: '-0.341', volume: 45609940000, timestamp: '2026-12-28 17:11:16' },
      { code: '399006', name: '创业板指', current: 2194.403, change: 5.069, change_percent: 0.232, volume: 12614425000, timestamp: '2026-12-28 17:11:16' },
      { code: '000300', name: '沪深300', current: 3899.9587, change: -2.883, change_percent: -0.074, volume: 140972780, timestamp: '2026-12-28 17:11:16' },
    ],
  };
  const { sandbox, cards } = loadHome(async function () {
    return {
      ok: true,
      status: 200,
      statusText: 'OK',
      async json() {
        return payload;
      },
      async text() {
        return JSON.stringify(payload);
      },
    };
  });
  await sandbox.loadMarketIndices();
  assert(cards['000001'].valueEl.textContent === '3553.67', '上证应显示真实收盘 3553.67，实际=' + cards['000001'].valueEl.textContent);
  assert(cards['399001'].valueEl.textContent === '10274.88', '深证成指应兼容字符串数值，实际=' + cards['399001'].valueEl.textContent);
  assert(cards['000300'].valueEl.textContent === '3899.96', '沪深300应显示 3899.96，实际=' + cards['000300'].valueEl.textContent);
}

(async function () {
  await testEmptyBodyDoesNotShowMock();
  await testRealPayloadRendersClose();
  console.log('test_home_index_quotes.js PASS');
})().catch(function (err) {
  console.error(err && err.stack ? err.stack : err);
  process.exit(1);
});
