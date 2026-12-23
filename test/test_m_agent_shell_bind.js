/**
 * 移动端壳层 AI 助手入口绑定
 * 运行：node test/test_m_agent_shell_bind.js
 */
const fs = require('fs');
const path = require('path');

function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}

const root = path.join(__dirname, '..');
const shell = fs.readFileSync(path.join(root, 'frontend', 'm', 'components', 'm-shell.js'), 'utf8');
const css = fs.readFileSync(path.join(root, 'frontend', 'm', 'css', 'm-agent.css'), 'utf8');
const drawer = fs.readFileSync(path.join(root, 'frontend', 'js', 'agent_drawer.js'), 'utf8');
const marketsHtml = fs.readFileSync(path.join(root, 'frontend', 'm', 'markets.html'), 'utf8');
const stockHtml = fs.readFileSync(path.join(root, 'frontend', 'm', 'stock.html'), 'utf8');
const indexHtml = fs.readFileSync(path.join(root, 'frontend', 'm', 'index.html'), 'utf8');

assert(shell.includes("label: 'AI助手'"), '更多宫格应有 AI助手');
assert(shell.includes("action: 'agent'"), 'AI助手入口应走 agent 动作');
assert(shell.includes('m-agent-trigger'), '顶栏应渲染 AI 助手按钮');
assert(shell.includes('agent_drawer.js'), '壳层应动态加载桌面 AI 抽屉脚本');
assert(shell.includes('css/m-agent.css'), '壳层应加载移动端 AI 样式');
assert(shell.includes('BuiltinAgent'), '打开助手时应调用 BuiltinAgent');
assert(css.includes('100vw') && css.includes('100dvh'), '移动端助手抽屉应全屏');
assert(drawer.includes("indexOf('/m/')") && drawer.includes('/m/agent.html'), '移动端全屏应打开 /m/agent.html');
assert(!drawer.includes('view=desktop'), '移动端全屏不得再打开桌面 view=desktop');
assert(marketsHtml.includes('m-shell.js?v=20261223b'), '行情页壳层版本应升到 20261223b');
assert(stockHtml.includes('m-shell.js?v=20261223b'), '个股页壳层版本应升到 20261223b');
assert(indexHtml.includes('m-shell.js?v=20261223b'), '首页壳层版本应升到 20261223b');
assert(!indexHtml.startsWith('\uFEFF'), '首页 HTML 不应带 BOM');

console.log('test_m_agent_shell_bind: ok');
