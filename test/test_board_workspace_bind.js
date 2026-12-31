/**
 * 板块分析 × 龙头中军合并工作台（P0 + P1）前端绑定与纯函数校验
 * 运行：node test/test_board_workspace_bind.js
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert');

const root = path.join(__dirname, '..');
const read = (rel) => fs.readFileSync(path.join(root, rel), 'utf8');

// 1. 加载 BoardWorkspace 纯函数校验
const ctx = {
  window: {},
  document: {},
  localStorage: { getItem: () => null, setItem: () => {} },
  globalThis: {},
};
ctx.window = ctx;
ctx.globalThis = ctx;
vm.runInNewContext(read('frontend/js/board_workspace.js'), ctx);
const bw = ctx.window.BoardWorkspace;

assert.ok(bw, 'BoardWorkspace 应挂载到 window');
// Q2：双权默认聚焦龙头中军
assert.strictEqual(bw.resolveAllowedMode({ canLeader: true, canFull: true }), 'leader_mid');
assert.strictEqual(bw.resolveAllowedMode({ canLeader: true, canFull: true, preferred: 'full' }), 'full');
// 单边权限自动降级锁定
assert.strictEqual(bw.resolveAllowedMode({ canLeader: false, canFull: true, preferred: 'leader_mid' }), 'full');
assert.strictEqual(bw.resolveAllowedMode({ canLeader: true, canFull: false, preferred: 'full' }), 'leader_mid');

// 双模式缓存键：顺序无关、roleMode 隔离
const k1 = bw.buildCacheKey({
  mode: 'leader_mid',
  boardKind: 'industry',
  boardCodes: ['881155', '881157'],
  strategies: ['rpe', 'gms'],
  roleMode: 'today',
});
const k2 = bw.buildCacheKey({
  mode: 'leader_mid',
  boardKind: 'industry',
  boardCodes: ['881157', '881155'],
  strategies: ['gms', 'rpe'],
  roleMode: 'today',
});
const k3 = bw.buildCacheKey({
  mode: 'leader_mid',
  boardKind: 'industry',
  boardCodes: ['881157', '881155'],
  strategies: ['gms', 'rpe'],
  roleMode: 'recent_5d',
});
assert.strictEqual(k1, k2, '缓存键应对板块与策略顺序不敏感');
assert.notStrictEqual(k1, k3, '当日短线与近5日主线缓存键必须隔离');

// 2. HTML 结构、权限与按需懒加载契约断言
const html = read('frontend/analysis.html');
assert.ok(!html.includes('id="lmBoardPickerModal"'), '重复的 #lmBoardPickerModal 必须移除');
assert.ok(!html.includes('id="leader-mid"'), '独立的 #leader-mid 面板必须移除');
assert.ok(
  html.includes('data-tab="board-analysis" data-perm-any="channel.analyze.tab.board,channel.analyze.tab.leader_mid">板块分析</button>'),
  'Q1：顶层 Tab 应保持「板块分析」并配置 data-perm-any'
);
assert.ok(
  !html.includes('src="js/board_analysis.js') && !html.includes('src="js/board_analysis_pdf.js'),
  'Q4：非默认的全成分引擎与 PDF 模块应改为按需懒加载'
);
assert.ok(
  html.includes('src="js/board_workspace.js') && html.includes('src="js/leader_mid_analysis.js'),
  '默认壳层与聚焦龙头中军引擎应同步加载'
);

// 3. 路由兼容与按需懒加载脚本配置断言
const analysisJs = read('frontend/js/analysis.js');
assert.ok(analysisJs.includes("'board-full-engine'"), 'TAB_SCRIPTS 应注册 board-full-engine');
assert.ok(analysisJs.includes("tab === 'leader-mid'") && analysisJs.includes("tabId === 'leader-mid'"), '旧深链 leader-mid 应映射到 board-analysis');

// 4. 移动端板块分析卡片新增龙头中军直达按钮
const mJs = read('frontend/m/js/analysis.js');
assert.ok(mJs.includes('m-ana-leader') && mJs.includes("loadModule('leader-mid')"), '移动端板块分析卡片应支持直达龙头中军');

console.log('test_board_workspace_bind: ok');
