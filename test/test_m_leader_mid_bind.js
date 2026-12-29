/**
 * 移动端领涨中军：禁止默认扫描全部板块，单板请求放宽超时
 * 运行：node test/test_m_leader_mid_bind.js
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
const apiJs = read('frontend/m/js/m-api.js');

const loadFn = analysisJs.match(/async function loadLeaderMid[\s\S]*?\n    async function /);
assert(loadFn, '应能定位 loadLeaderMid');
const leaderSrc = loadFn[0];

assert(!/board_code:\s*'all'/.test(leaderSrc) && !/board_code:\s*"all"/.test(leaderSrc), '领涨中军不得默认 board_code=all，否则会扫完全部板块并在 30s 被中止');
assert(leaderSrc.includes("/api/market/industry_board/list") && leaderSrc.includes("/api/market/concept_board/list"), '领涨中军应先列出板块供选择');
assert(/leader-mid-signals[\s\S]{0,260}timeoutMs:\s*90000/.test(leaderSrc), '领涨中军单板请求超时应放宽到 90s');
assert(leaderSrc.includes('board_code_source') || leaderSrc.includes("board_code_source: 'tonghuashun'"), '领涨中军单板查询应带 tonghuashun 来源');
assert(leaderSrc.includes('请先选择板块') || leaderSrc.includes('点选板块'), '未选板块时应提示先选板块');
assert(analysisJs.includes('board_role_label') && analysisJs.includes('board_labels'), '领涨中军结果仍应展示角色和板块标签');
assert(/计算超时/.test(analysisJs) && /请求超时/.test(apiJs), '超时中止应转成可读提示，避免直接显示 Fetch is aborted');
assert(/js\/analysis\.js\?v=202612\d+/.test(analysisHtml), '分析脚本应带有效缓存版本号');
assert(analysisJs.includes('recent_5d') && analysisJs.includes('nearest_support_val'), '移动端领涨中军应支持近5日口径与支撑压力展示');
assert(/function loadLeaderMid|async function loadLeaderMid/.test(analysisJs), '应保留领涨中军加载函数');

console.log('test_m_leader_mid_bind: ok');
