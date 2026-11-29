/* eslint-disable no-console */
const fs = require('fs');
const path = require('path');

const guidePath = path.join(__dirname, '..', 'frontend', 'js', 'markets_chart_guides.js');
const code = fs.readFileSync(guidePath, 'utf8');
const sandbox = { window: {}, console };
Function('window', 'globalThis', 'console', `${code}\n;return window.MarketsChartGuides;`)(
  sandbox.window,
  sandbox.window,
  console
);
const G = sandbox.window.MarketsChartGuides;
if (!G) throw new Error('MarketsChartGuides missing');

const heat = G.summarizeHeatmap({
  payload: {
    trade_date: '2026-11-27',
    board_kind: 'industry',
    board_count: 3,
    boards: [
      { board_name: '半导体', change_percent: 14.9 },
      { board_name: '银行', change_percent: -1.0 },
      { board_name: '证券', change_percent: 5.0 },
    ],
  },
});
if (!heat.includes('半导体') || !heat.includes('下钻')) throw new Error(`heatmap bad: ${heat}`);

const drill = G.summarizeHeatmap({
  payload: { trade_date: '2026-11-27', board_kind: 'industry' },
  board: {
    board_name: '半导体',
    change_percent: 14.9,
    stocks: [{ change_percent: 3 }, { change_percent: -1 }, { change_percent: 2 }],
  },
});
if (!drill.includes('当前下钻') || !drill.includes('全市场')) throw new Error(`drill bad: ${drill}`);

const bubbles = G.summarizeFundBubbles({
  overlay: true,
  payload: {
    trade_date: '2026-11-27',
    board_kind: 'industry',
    board_count: 2,
    in_count: 1,
    out_count: 1,
    items: [
      { board_name: '半导体', main_net_yi: 200, change_percent: 10 },
      { board_name: '银行', main_net_yi: -5, change_percent: 1 },
    ],
    flow_rotation: { quadrant_counts: { leading: 1, improving: 0, weakening: 0, lagging: 1 } },
  },
});
if (!bubbles.includes('白边') || !bubbles.includes('领先')) throw new Error(`bubbles bad: ${bubbles}`);

const rot = G.summarizeRotation({
  payload: { benchmark_name: '沪深300', board_kind: 'industry' },
  dates: ['2026-11-26', '2026-11-27'],
  index: 1,
  visible: [
    {
      board: { board_name: '半导体' },
      slice: [{ quadrant: 'leading', rs_ratio: 105, rs_momentum: 110 }],
    },
    {
      board: { board_name: '银行' },
      slice: [{ quadrant: 'lagging', rs_ratio: 95, rs_momentum: 90 }],
    },
  ],
});
if (!rot.includes('领先') || !rot.includes('回放')) throw new Error(`rotation bad: ${rot}`);

console.log(JSON.stringify({ ok: true }));
