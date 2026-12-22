'use strict';
// Check page wiring with fake elements, without a browser or OS input.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

test('practice page fills examples, displays receipts and resets', () => {
  const read = file => fs.readFileSync(path.join(__dirname, '..', file), 'utf8');
  const html = read('practice.html');
  const element = () => ({ children: [], append(...nodes) { this.children.push(...nodes); } });
  const ui = Object.fromEntries([...html.matchAll(/ id="(\w+)"/g)].map(m => [m[1], element()]));
  const buttons = [...html.matchAll(/<button>([^<]+)<\/button>/g)].map(m => ({ textContent: m[1] }));
  const context = vm.createContext({ document: {
    getElementById: id => ui[id], createElement: element,
    querySelectorAll: selector => selector === 'nav button' ? buttons : []
  } });
  for (const name of ['src/secretary.js', 'src/practice.js']) {
    assert.ok(html.includes('src="' + name + '"'));
    vm.runInContext(read(name), context);
  }
  assert.equal(ui.items.children.length, 10);
  const run = (kind, label) => {
    ui.kind.value = kind;
    buttons.find(button => button.textContent === label).onclick();
    ui.run.onclick();
    return ui.result.textContent;
  };
  assert.match(run('note', '计算预算'), /未执行/);
  assert.match(run('transcript', '计算预算'), /103\.28.*3\.28/);
  assert.match(run('task', '起草询价'), /未发送.*\s+.*CTIA/);
  assert.match(run('task', '发送询价'), /未执行/);
  ui.reset.onclick();
  assert.equal(ui.message.value, '计算预算');
  assert.match(run('task', '核对清单'), /^#1.*10 项/);
});
