import {$, action, node, table} from './dom.js';
import {api} from './net.js';

const labels = {queued:'待分派',running:'执行中',ready:'可下载',failed:'失败',released:'已释放',cancelled:'已撤回'};
const priority = {1:'紧急', 2:'常规',3:'低'};
const blocked = {drive_busy:'驱动正忙',reel_isolated:'卷已隔离',reel_claimed:'卷被其他驱动持有',staging_full:'暂存不足',clock_limit:'超出逻辑钟上限'};
const leaseState = {active:'保留中',returned:'已归还',expired:'已到期'};
const promiseState = {pending:'待兑现',held:'已占位',consumed:'已转为预留',cancelled:'已撤回',failed:'已落空'};

function promiseLabel(promise) {
  const parts = [`承诺 ${promise.start}`, promiseState[promise.state], `${promise.bytes} B`];
  if (promise.claimed != null) parts.push(`兑现 ${promise.claimed}`);
  return node('span', parts.join(' · '), `pill ${promise.state === 'held' ? 'parked' : ''}`);
}

function holdActions(workspace, row, command) {
  const base = `/recalls/${row.id}`;
  const controls = node('div', null, 'inline-actions');
  const consumer = node('input');
  consumer.placeholder = '消费方';
  consumer.setAttribute('aria-label', '消费方编号');
  const expiry = node('input');
  expiry.type = 'number';
  expiry.min = workspace.tick + 1;
  expiry.placeholder = '到期刻';
  expiry.setAttribute('aria-label', '到期刻');
  const value = () => ({consumer: consumer.value.trim(), expires: Number(expiry.value) || null});
  controls.append(consumer, expiry,
      action('保留', () => command(`${base}/hold`, value())),
      action('续期', () => command(`${base}/renew`, value())),
      action('归还', () => command(`${base}/return-hold`, {consumer: consumer.value.trim()})));
  return controls;
}

function promiseControls(workspace, row, command, peek) {
  const base = `/recalls/${row.id}`;
  const start = node('input');
  start.type = 'number';
  start.min = workspace.tick;
  start.placeholder = '起始刻';
  start.setAttribute('aria-label', '承诺起始刻');
  const value = () => Number(start.value);
  return [start,
      action('看投影', () => peek(`${base}/promise?start=${value()}`, projectionOffer)),
      action('承诺', () => command(`${base}/promise`, {start: value(), retry: true}))];
}

export function queue(workspace, preview, command, peek, projectionOffer) {
  const form = $('queue');
  const itemSelect = form.elements.namedItem('item');
  const previous = itemSelect.value;
  const live = new Set(workspace.recalls.filter(row => ['queued','running','ready'].includes(row.state)).map(row => row.item));
  const available = workspace.items.filter(item => !live.has(item.id));
  itemSelect.replaceChildren(...available.map(item => new Option(`${item.id} · ${item.reel} · ${item.size} B`, item.id)));
  if (available.some(item => item.id === previous)) itemSelect.value = previous;
  form.querySelector('button').disabled = !available.length;
  form.elements.deadline.min = workspace.tick + 1;
  const waiting = workspace.recalls.filter(row => row.state === 'queued').length;
  $('queue-summary').textContent = `${waiting} 项待分派`;
  const rows = workspace.recalls.map(row => {
    const base = `/recalls/${row.id}`;
    const actions = node('div', null, 'inline-actions');
    if (row.state === 'queued') actions.append(action('候选', () => preview(row.id)), action('撤回', () => command(`${base}/cancel`)));
    if (row.state === 'ready') {
      const link = node('a', '下载');
      link.href = `${api}/runs/${workspace.id}${base}/bytes`;
      actions.append(link, action('释放暂存', () => command(`${base}/release`)));
    }
    const result = node('span', labels[row.state], `pill ${row.state}`);
    if (row.failure) result.title = row.failure.code === 'unreadable' ? `坏段起点 ${row.failure.offset}` : '目录摘要不匹配';
    const leases = (row.holds || []).map(lease => {
      const parts = [`${lease.consumer} ${leaseState[lease.state]} ${lease.expires}`];
      if (lease.ended != null) parts.push(`结束 ${lease.ended}`);
      return node('span', parts.join(' · '), `pill ${lease.state === 'active' ? 'parked' : ''}`);
    });
    const leaseCell = node('div', null, 'inline-actions');
    leaseCell.append(...(leases.length ? leases : [node('span', '—')]));
    const extras = [];
    if (row.state === 'ready') extras.push(holdActions(workspace, row, command));
    const promise = (workspace.commitments || []).find(entry => entry.recall === row.id);
    if (promise) extras.push(promiseLabel(promise));
    const promiseOpen = promise && ['pending','held'].includes(promise.state);
    if (row.state === 'queued' && !promiseOpen) extras.push(promiseControls(workspace, row, command, peek));
    return [node('span', `#${row.id} ${row.item}`, 'num'), priority[row.priority], row.deadline ?? '—', result,
        leaseCell, actions, node('div', null, 'inline-actions').append(...extras)];
  });
  $('queue-body').replaceChildren(table(['对象','优先级','目标','状态','保留','操作','保留与承诺'], rows, '还没有取回请求。'));
}
