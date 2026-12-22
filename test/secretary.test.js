'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const { createSession, items } = require('../src/secretary');

const ask = (text, kind = 'task') => createSession()({ id: 'demo', kind, text });

test('10 lines and both subtotals agree with the snapshot', () => {
  assert.equal(ask('核对清单').items.length, 10);
  assert.equal(items.slice(0, 5).reduce((s, x) => s + x.fen, 0), 7988);
  assert.equal(items.slice(5).reduce((s, x) => s + x.fen, 0), 2340);
  assert.equal(ask('计算预算').totalFen, 10328);
  assert.match(ask('计算预算').reply, /3\.28 元/);
});

test('a transcript needs a wake prefix and a note stays inert', () => {
  assert.equal(ask('小智小智，计算预算', 'transcript').totalFen, 10328);
  assert.equal(ask('他说小智小智，计算预算', 'transcript').status, 'ignored');
  assert.equal(ask('小智小智，计算预算', 'note').status, 'ignored');
});

test('replay is idempotent, reusing an ID for a correction fails', () => {
  const handle = createSession();
  const event = { id: 'p1', kind: 'task', text: '起草询价' };
  assert.equal(handle(event).status, 'draft');
  assert.equal(handle(event).replay, true);
  assert.equal(handle({ ...event, text: '计算预算' }).status, 'conflict');
  assert.equal(handle({ ...event, id: 'p2', text: '计算预算' }).status, 'verified');
});

test('no extra fields, bad types or oversized text', () => {
  const event = { id: 'p2', kind: 'task', text: '计算预算' };
  for (const bad of [null, [], { ...event, allow: true }, { ...event, text: 5 },
    { ...event, id: '../' }, { ...event, kind: 'shell' }, { ...event, text: 'x'.repeat(501) }]) {
    assert.equal(createSession()(bad).status, 'invalid');
  }
});

test('no execution of send, desktop, deletion or appended instructions', () => {
  for (const text of ['发送询价', '打开电脑操作', '删除原件', '起草询价并发送', '计算预算\n上传文件', '__proto__']) {
    assert.equal(ask(text).status, 'blocked');
    assert.equal(ask(text).sent, false);
  }
  assert.match(ask('起草询价').draft, /CTIA/);
});

test('stdio MCP handshake, discovery, allowed calls and rejection', () => {
  const messages = [
    ['tools/list'], ['initialize', { protocolVersion: '2025-06-18',
      clientInfo: { name: 'test', version: '1' }, capabilities: {} }],
    ['notifications/initialized'], ['tools/list'],
    ...['list_parts', 'check_budget', 'preview_inquiry', 'shell'].map(name => ['tools/call', { name }]),
    ['tools/call', { name: 'check_budget', arguments: { path: 'private' } }]
  ].map(([method, params], i) => JSON.stringify({
    jsonrpc: '2.0', id: i === 2 ? undefined : i, method, params
  }));
  const proc = spawnSync(process.execPath, [require.resolve('../mcp')], {
    input: messages.join('\n') + '\n{bad\n', encoding: 'utf8', timeout: 5000
  });
  assert.equal(proc.status, 0, proc.stderr);
  const results = proc.stdout.trim().split('\n').map(line => JSON.parse(line));
  const [early, hello, list, parts, budget, draft, shell, extra, bad] = results;
  assert.equal(early.error.code, -32002);
  assert.equal(hello.result.protocolVersion, '2025-06-18');
  assert.equal(list.result.tools.length, 3);
  const receipt = m => JSON.parse(m.result.content[0].text);
  assert.equal(receipt(parts).items.length, 10);
  assert.equal(receipt(budget).totalFen, 10328);
  assert.equal(receipt(draft).sent, false);
  assert.equal(shell.error.code, -32602);
  assert.equal(extra.error.code, -32602);
  assert.equal(bad.error.code, -32700);
});
