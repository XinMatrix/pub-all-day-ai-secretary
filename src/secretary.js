// The local practice page and Node tools share one price list and one router.
(function (root) {
  'use strict';

  // Snapshot in fen, one order unit per line. No live shopping or stock data.
  const items = [
    ['ESP32-S3-N16R8 主板', 2982, '核对 Flash 和 PSRAM'],
    ['Mind WM8960 音频板', 4059, '核对插针和跳帽'],
    ['3.5 mm 双耳耳机', 608, '确认线麦和插头线序'],
    ['耳机线夹（2 个）', 152, '核对数量'],
    ['母对母杜邦线（40P）', 187, '核对长度与间距'],
    ['103450 单节电池（标称 2000 mAh）', 979, '核对规格和保护信息'],
    ['PH2.0-2P 对插线', 93, '待核实极性'],
    ['Type-C 可调充电保护板', 130, '待核实充电参数'],
    ['TPS61023 升压板', 988, '待测低压带载和温升'],
    ['SS-12F15 开关（10 个）', 150, '核对型号和数量']
  ].map(([name, fen, check]) => Object.freeze({ name, fen, check }));
  Object.freeze(items);

  const money = fen => (fen / 100).toFixed(2);
  const total = items.reduce((sum, item) => sum + item.fen, 0);
  const actions = new Map([
    ['核对清单', () => ({
      status: 'verified', reply: '清单共 ' + items.length + ' 项，尚未核对实物。', items
    })],
    ['计算预算', () => ({
      status: 'verified', totalFen: total, budgetFen: 10000,
      reply: '清单合计 ' + money(total) + ' 元，' +
        (total > 10000 ? '超出预算 ' : '预算剩余 ') + money(Math.abs(total - 10000)) + ' 元。'
    })],
    ['起草询价', () => ({
      status: 'draft', reply: '已生成草稿，仅供预览，未发送。',
      draft: '您好，请问这款 3.5 mm 双耳耳机有线控麦克风吗？插头是 CTIA 还是 OMTP？麦克风离耳塞有多远？'
    })],
    ['打开电脑操作', () => ({
      status: 'blocked', reply: '真实桌面未启用。可在本地练习页手动试填。'
    })]
  ]);

  // Exact matches keep untrusted transcripts and extra instructions inert.
  function createSession() {
    const seen = new Map();
    return function handle(event) {
      if (!event || typeof event !== 'object' || Array.isArray(event) ||
          Object.keys(event).sort().join('|') !== 'id|kind|text' ||
          !['task', 'transcript', 'note'].includes(event.kind) ||
          typeof event.id !== 'string' || !/^[a-zA-Z0-9_-]{1,64}$/.test(event.id) ||
          typeof event.text !== 'string' || !event.text.trim() || event.text.length > 500) {
        return { status: 'invalid', reply: '消息格式有误。' };
      }
      const { id, kind, text } = event;
      const old = seen.get(id);
      if (old) {
        if (old.kind !== kind || old.text !== text) {
          return { id, status: 'conflict', reply: '编号已使用，改口需换新编号。' };
        }
        return { ...old.receipt, replay: true };
      }
      let command = text.trim();
      if (kind === 'note') command = '';
      if (kind === 'transcript') {
        const wake = /^小智小智[，,\s]+(.+)$/u.exec(command);
        command = wake ? wake[1] : '';
      }
      const action = actions.get(command);
      const result = !command ? { status: 'ignored', reply: '普通片段，未执行任务。' }
        : action ? action() : { status: 'blocked', reply: '演练范围外，未执行。' };
      const receipt = Object.freeze({ id, mode: 'offline', sent: false, ...result });
      seen.set(id, { kind, text, receipt });
      return receipt;
    };
  }

  const api = Object.freeze({ createSession, items, money });
  if (typeof module !== 'undefined') module.exports = api;
  else root.Secretary = api;
})(globalThis);
