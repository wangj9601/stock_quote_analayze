/**
 * 指数结构分析三合一合并工作台（P0 + P1）前端绑定与纯函数校验
 * 运行：node test/test_index_workspace_bind.js
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert');

const root = path.join(__dirname, '..');
const read = (rel) => fs.readFileSync(path.join(root, rel), 'utf8');

// 1. 加载 IndexWorkspace 纯函数与常量校验
const wsCtx = {
  window: {},
  document: {},
  localStorage: { getItem: () => null, setItem: () => {} },
  globalThis: {},
};
wsCtx.window = wsCtx;
wsCtx.globalThis = wsCtx;
vm.runInNewContext(read('frontend/js/index_workspace.js'), wsCtx);
const iw = wsCtx.window.IndexWorkspace;

assert.ok(iw, 'IndexWorkspace 应挂载到 window');

// Q2：大盘宽基快选应扩充为 8 只（含上证50、中证500、中证1000、科创50）
assert.strictEqual(iw.QUICK_INDICES.length, 8, '大盘宽基快选应为 8 只');
const quickCodes = iw.QUICK_INDICES.map((x) => x.code);
['000001', '399001', '399006', '000300', '000016', '000905', '000852', '000688'].forEach((c) => {
  assert.ok(quickCodes.includes(c), `宽基快选缺少 ${c}`);
});

// 三维度独立权限与自动降级锁定
assert.strictEqual(iw.resolveAllowedKind({ canMarket: true, canIndustry: true, canConcept: true }), 'market');
assert.strictEqual(iw.resolveAllowedKind({ canMarket: true, canIndustry: true, canConcept: true, preferred: 'concept' }), 'concept');
assert.strictEqual(iw.resolveAllowedKind({ canMarket: false, canIndustry: true, canConcept: false, preferred: 'market' }), 'industry');
assert.strictEqual(iw.resolveAllowedKind({ canMarket: false, canIndustry: false, canConcept: true, preferred: 'industry' }), 'concept');
assert.strictEqual(iw.resolveAllowedKind({ canMarket: true, canIndustry: false, canConcept: true, preferred: 'industry' }), 'market');

// 行业/概念目录：走强优先 -> 正常 -> 走弱 -> 未知，同组按涨幅降序
const sorted = iw.sortBoardCatalog([
  { code: '881003', name: '走弱板', board_env: 'weak', change_percent: 3.5 },
  { code: '881001', name: '走强低涨', board_env: 'strong', change_percent: 1.2 },
  { code: '881004', name: '未知板', board_env: '', change_percent: 5.0 },
  { code: '881002', name: '走强高涨', board_env: 'strong', change_percent: 4.1 },
  { code: '881005', name: '正常板', board_env: 'neutral', change_percent: 0.8 },
]);
assert.deepStrictEqual(
  sorted.map((x) => x.code),
  ['881002', '881001', '881005', '881003', '881004'],
  '板块目录应按 走强>正常>走弱>未知 与涨幅降序排列'
);

// 2. 权限注册表补齐 6 项指数权限码
const regCtx = { window: {} };
vm.runInNewContext(read('frontend/js/permission-registry.js'), regCtx);
const regCodes = new Set((regCtx.window.PERMISSION_REGISTRY || []).map((r) => r.code));
[
  'channel.analyze.tab.index',
  'channel.analyze.tab.index.btn.analyze',
  'channel.analyze.tab.industry_index',
  'channel.analyze.tab.industry_index.btn.analyze',
  'channel.analyze.tab.concept_index',
  'channel.analyze.tab.concept_index.btn.analyze',
].forEach((code) => {
  assert.ok(regCodes.has(code), `permission-registry.js 缺少权限码 ${code}`);
});

// 3. BoardIndexCore 与独立详情页代理（IndustryIndexAnalysis / ConceptIndexAnalysis）兼容验证
const detailCtx = {
  window: {},
  document: {},
  globalThis: {},
};
detailCtx.window = detailCtx;
detailCtx.globalThis = detailCtx;
vm.runInNewContext(read('frontend/js/board_index_core.js'), detailCtx);
vm.runInNewContext(read('frontend/js/industry_index_analysis.js'), detailCtx);
vm.runInNewContext(read('frontend/js/concept_index_analysis.js'), detailCtx);

assert.ok(detailCtx.window.BoardIndexCore, 'BoardIndexCore 应挂载到 window');
assert.ok(detailCtx.window.IndustryIndexAnalysis, 'IndustryIndexAnalysis 应保持兼容导出');
assert.ok(detailCtx.window.ConceptIndexAnalysis, 'ConceptIndexAnalysis 应保持兼容导出');
assert.strictEqual(typeof detailCtx.window.IndustryIndexAnalysis.detailSectionHtml, 'function');
assert.strictEqual(typeof detailCtx.window.IndustryIndexAnalysis.mountDetail, 'function');
assert.strictEqual(typeof detailCtx.window.ConceptIndexAnalysis.detailSectionHtml, 'function');
assert.strictEqual(typeof detailCtx.window.ConceptIndexAnalysis.mountDetail, 'function');
assert.ok(detailCtx.window.IndustryIndexAnalysis.detailSectionHtml().includes('id="iiaExportRoot"'), '行业详情页应保留 iiaExportRoot');
assert.ok(detailCtx.window.ConceptIndexAnalysis.detailSectionHtml().includes('id="ciaExportRoot"'), '概念详情页应保留 ciaExportRoot');

// 4. 独立详情页脚本顺序断言（board_index_core.js 必须在行业/概念之前加载）
const boardDetailHtml = read('frontend/board_detail.html');
const posCore = boardDetailHtml.indexOf('js/board_index_core.js');
const posInd = boardDetailHtml.indexOf('js/industry_index_analysis.js');
const posCon = boardDetailHtml.indexOf('js/concept_index_analysis.js');
assert.ok(posCore > 0 && posInd > posCore && posCon > posCore, 'board_detail.html 应先加载 board_index_core.js 再加载行业/概念脚本');

// 5. PNG 导出解耦断言（不再使用 ssaExportRoot ID 临时互换 hack）
const pngJs = read('frontend/js/stock_analysis_png.js');
const idxAnalysisJs = read('frontend/js/index_analysis.js');
const coreJs = read('frontend/js/board_index_core.js');
assert.ok(pngJs.includes('pngRootId'), 'stock_analysis_png.js 应支持 host.pngRootId');
assert.ok(!idxAnalysisJs.includes('ssaExportRoot'), 'index_analysis.js 不应再使用 ssaExportRoot 临时改 ID');
assert.ok(!coreJs.includes('ssaExportRoot'), 'board_index_core.js 不应再使用 ssaExportRoot 临时改 ID');

// 6. 桌面 analysis.html 结构、Q1 名称、Q4 快捷入口与单套 DOM 断言
const analysisHtml = read('frontend/analysis.html');
assert.ok(!analysisHtml.includes('id="industry-index-ai"'), '独立的 #industry-index-ai 面板必须移除');
assert.ok(!analysisHtml.includes('id="concept-index-ai"'), '独立的 #concept-index-ai 面板必须移除');
assert.ok(
  analysisHtml.includes('data-tab="index-ai" data-perm-any="channel.analyze.tab.index,channel.analyze.tab.industry_index,channel.analyze.tab.concept_index">指数结构分析</button>'),
  'Q1：顶层 Tab 应命名为「指数结构分析」并配置三权限 data-perm-any'
);
assert.ok(analysisHtml.includes('id="idxExportRoot"'), '应存在单套 idxExportRoot 结果容器');
assert.ok(analysisHtml.includes('id="idxGoBoardAnalysisLink"'), 'Q4：应存在「去板块分析 →」快捷入口');
assert.ok(analysisHtml.includes('id="idxGoDetailLink"'), 'Q4：应存在「打开详情页 ↗」快捷入口');

// 7. 桌面 analysis.js 路由与深链兼容断言
const analysisJs = read('frontend/js/analysis.js');
assert.ok(analysisJs.includes('js/index_workspace.js'), 'TAB_SCRIPTS 的 index-ai 应加载 index_workspace.js');
assert.ok(
  !analysisJs.includes("'industry-index-ai': [") && !analysisJs.includes("'concept-index-ai': ["),
  'TAB_SCRIPTS 不应再保留重复的 industry-index-ai / concept-index-ai 独立脚本组'
);
assert.ok(
  analysisJs.includes("tab === 'industry-index-ai'") && analysisJs.includes("tab === 'concept-index-ai'"),
  '旧 URL ?tab=industry-index-ai / concept-index-ai 应兼容映射到 index-ai'
);
assert.ok(analysisJs.includes('redirectIndexDeepLink'), '带参深链跳转详情页能力应保留');

// 8. 移动端 Q3 收口断言
const mHtml = read('frontend/m/analysis.html');
const mJs = read('frontend/m/js/analysis.js');
assert.ok(!mHtml.includes('data-tab="industry-index"'), '移动端顶栏不应再独立展示行业指数 chip');
assert.ok(!mHtml.includes('data-tab="concept-index"'), '移动端顶栏不应再独立展示概念指数 chip');
assert.ok(
  mHtml.includes('data-tab="index-ai" data-perm-any="channel.analyze.tab.index,channel.analyze.tab.industry_index,channel.analyze.tab.concept_index"'),
  '移动端指数分析 chip 应配置三权限 data-perm-any'
);
assert.ok(mJs.includes('MOBILE_QUICK_INDICES') && mJs.includes("'000688'") && mJs.includes("'000852'"), '移动端宽基快选应同步扩充为 8 只');
assert.ok(mJs.includes('resolveMobileIndexKind'), '移动端指数分析应具备单边权限自动降级');

// 9. 「分析报告」无价值历史占位模块已彻底移除断言
assert.ok(!analysisHtml.includes('data-tab="reports"') && !analysisHtml.includes('id="reports"'), '桌面端应彻底移除分析报告 Tab 与面板');
assert.ok(!analysisJs.includes('loadReports') && !analysisJs.includes('weeklyQuotesBody'), '桌面端 analysis.js 应彻底移除分析报告死代码');
assert.ok(!mHtml.includes('data-tab="report"') && !mJs.includes('function loadReport'), '移动端应彻底移除分析报告入口与函数');
assert.ok(!regCodes.has('channel.analyze.tab.report') && !regCodes.has('channel.analyze.tab.report.btn.export'), '前端权限注册表应移除分析报告权限码');

console.log('test_index_workspace_bind: ok');
