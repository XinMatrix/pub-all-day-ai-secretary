'use strict';
// Minimal stdio server. No desktop, filesystem, network or free-form command tool.
const { createInterface } = require('node:readline');
const { createSession } = require('./src/secretary');
const { name, version } = require('./package.json');
const commands = new Map([
  ['list_parts', ['核对清单', '查看样机的十项计划物料、价格（分）和待验事项']],
  ['check_budget', ['计算预算', '按清单快照核算 100 元预算，不查实时价格']],
  ['preview_inquiry', ['起草询价', '预览耳机询价草稿，不能发送或保存']]
]);
const tools = Array.from(commands, ([name, [, description]]) => ({
  name, description, inputSchema: { type: 'object', properties: {}, additionalProperties: false },
  annotations: { readOnlyHint: true, openWorldHint: false }
}));
let state = 'new';
const send = obj => process.stdout.write(JSON.stringify({ jsonrpc: '2.0', ...obj }) + '\n');
const fail = (id, code, message) => send({ id, error: { code, message } });
const record = value => value !== null && typeof value === 'object' && !Array.isArray(value);

function receive(line) {
  let msg;
  try { msg = JSON.parse(line); }
  catch { return fail(null, -32700, 'Parse error'); }
  if (!record(msg) || msg.jsonrpc !== '2.0' || typeof msg.method !== 'string') {
    return fail(null, -32600, 'Invalid request');
  }
  const { id, method, params } = msg;
  if (id === undefined) {
    if (method === 'notifications/initialized' && state === 'starting') state = 'ready';
    return;
  }
  if (typeof id !== 'string' && !Number.isSafeInteger(id)) return fail(null, -32600, 'Invalid id');
  const ok = result => send({ id, result });
  if (method === 'ping') return ok({});
  if (method === 'initialize' && state === 'new') {
    if (typeof params?.protocolVersion !== 'string') return fail(id, -32602, 'Missing version');
    state = 'starting';
    return ok({ protocolVersion: '2025-06-18', capabilities: { tools: {} },
      serverInfo: { name, version } });
  }
  if (state !== 'ready') return fail(id, -32002, 'Server not initialized');
  if (method === 'tools/list') return ok({ tools });
  if (method !== 'tools/call') return fail(id, -32601, 'Method not found');
  const command = commands.get(params?.name);
  const args = params?.arguments === undefined ? {} : params.arguments;
  if (!command || !record(args) || Object.keys(args).length) {
    return fail(id, -32602, 'Unknown tool or unexpected arguments');
  }
  const receipt = createSession()({ id: params.name, kind: 'task', text: command[0] });
  return ok({ content: [{ type: 'text', text: JSON.stringify(receipt) }] });
}

createInterface({ input: process.stdin, crlfDelay: Infinity }).on('line', receive);
