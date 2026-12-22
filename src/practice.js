'use strict';
const get = id => document.getElementById(id);
let handle = Secretary.createSession();
let sequence = 0;
for (const item of Secretary.items) {
  const row = document.createElement('li');
  const price = document.createElement('b');
  price.textContent = Secretary.money(item.fen);
  row.append(item.name, price);
  get('items').append(row);
}
for (const button of document.querySelectorAll('nav button')) {
  button.onclick = () => {
    const wake = get('kind').value === 'transcript' ? '小智小智，' : '';
    get('message').value = wake + button.textContent;
  };
}
get('run').onclick = () => {
  const event = { id: String(++sequence), kind: get('kind').value, text: get('message').value };
  const receipt = handle(event);
  const checks = receipt.items?.map(item => item.name + ' · ' + item.check);
  get('result').textContent = ['#' + sequence + '　' + receipt.reply, receipt.draft,
    checks?.join('\n')].filter(Boolean).join('\n\n');
};
get('reset').onclick = () => {
  get('kind').value = 'task';
  get('message').value = '计算预算';
  get('result').textContent = '练习已重置。';
  sequence = 0;
  handle = Secretary.createSession();
};
