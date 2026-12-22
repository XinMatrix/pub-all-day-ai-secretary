'use strict';
const { createSession } = require('./src/secretary');
const handle = createSession();
const args = process.argv.slice(2);
const events = args.length ? [{ id: 'manual', kind: args[0], text: args.slice(1).join(' ') }] : [
  { id: 'a', kind: 'transcript', text: '回头记得计算预算' },
  { id: 'b', kind: 'task', text: '核对清单' },
  { id: 'c', kind: 'transcript', text: '小智小智，计算预算' },
  { id: 'c', kind: 'transcript', text: '小智小智，计算预算' },
  { id: 'd', kind: 'task', text: '起草询价' },
  { id: 'e', kind: 'task', text: '发送询价' }
];
for (const event of events) {
  const result = handle(event);
  console.log(JSON.stringify(result, null, 2));
  if (result.status === 'invalid') process.exitCode = 1;
}
