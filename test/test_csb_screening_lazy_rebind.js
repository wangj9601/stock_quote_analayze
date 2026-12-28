/**
 * 选股页通道突破：策略面板按需挂载后，切走再切回「刷新筛选」必须仍能触发。
 * 运行：node test/test_csb_screening_lazy_rebind.js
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

const screeningJs = read('frontend/js/screening.js');
const csbJs = read('frontend/js/csb_screening.js');
const screeningHtml = read('frontend/screening.html');

const mountFn = screeningJs.match(/async _mountStrategyPanel\(strategy\) \{[\s\S]*?\n    \},/);
assert(mountFn, '应能定位 _mountStrategyPanel');
const mountSrc = mountFn[0];

assert(
  /querySelector\(\s*['"]\.strategy-content['"]\s*\)/.test(mountSrc),
  '挂载新策略时应先确认宿主里是否已有策略面板，避免无条件清空'
);
assert(
  !/host\.textContent\s*=\s*['"]{2}\s*;/.test(mountSrc) ||
    /if\s*\(\s*!host\.querySelector\(\s*['"]\.strategy-content['"]\s*\)\s*\)/.test(mountSrc),
  '切换策略时不得无条件 host.textContent=""，否则会拆掉已绑定的通道突破面板'
);

assert(
  /window\.CsbScreening\s*=\s*\{[\s\S]*init\s*:/.test(csbJs),
  'csb_screening.js 应暴露 CsbScreening.init，供面板重挂后重新绑定'
);
assert(
  /dataset\.csbBound/.test(csbJs),
  'CSB 绑定应按面板节点去重，重挂后的新面板仍能重新绑定'
);
assert(
  /strategy === ['"]csb['"][\s\S]{0,180}CsbScreening\.init/.test(screeningJs),
  '切回通道突破时应调用 CsbScreening.init，避免刷新筛选无响应'
);
assert(
  /js\/screening\.js\?v=20261228-csb-rebind/.test(screeningHtml),
  '选股页 screening.js 缓存版本应更新，确保修复生效'
);
assert(
  /js\/csb_screening\.js\?v=20261228-csb-rebind/.test(screeningJs),
  '通道突破脚本缓存版本应更新'
);

console.log('test_csb_screening_lazy_rebind: ok');
