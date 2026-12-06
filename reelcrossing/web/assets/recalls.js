import {$, action, node, table} from './dom.js';
import {api} from './net.js';

const labels = {queued:'待分派',running:'执行中',ready:'可下载',failed:'失败',released:'已释放',cancelled:'已撤回'};
const priority = {1:'紧急', 2:'常规',3:'低'};
const blocked = {drive_busy:'驱动正忙',reel_isolated:'卷已隔离',reel_claimed:'卷被其他驱动持有',staging_full:'暂存不足',clock_limit:'超出逻辑钟上限',successor_not_queued:'接替已不在队列'};
const pointLabel = {unloaded:'卸卷安全点', read:'读带安全点'};

function successorOptions(workspace, current) {
  const waiting = workspace.recalls.filter(row => row.state === 'queued' && row.id !== current);
  return [new Option('不安排接替', ''), ...waiting.map(row => new Option(`#${row.id} ${row.item}`, row.id))];
}

function withdrawForm(workspace, row, command) {
  const form = node('form', null, 'withdraw-form');
  const select = node('select');
  select.append(...successorOptions(workspace, row.id));
  const button = action('撤回', null);
  button.type = 'submit';
  form.append(select, button);
  form.addEventListener('submit', event => {
    event.preventDefault();
    const payload = select.value ? {successor: Number(select.value)} : {};
    command(`/recalls/${row.id}/cancel`, payload);
  });
  return form;
}

export function queue(workspace, preview, command) {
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
    if (row.state === 'running' && !row.withdrawal) actions.append(withdrawForm(workspace, row, command));
    if (row.withdrawal) {
      const w = row.withdrawal;
      actions.append(node('span', `${pointLabel[w.point]} · ${w.at_tick} 刻`, 'pill running'),
          action('撤销撤回', () => command(`${base}/reclaim`)));
    }
    if (row.state === 'ready') {
      const link = node('a', '下载');
      link.href = `${api}/runs/${workspace.id}${base}/bytes`;
      actions.append(link, action('释放暂存', () => command(`${base}/release`)));
    }
    const result = node('span', labels[row.state], `pill ${row.state}`);
    if (row.failure) result.title = row.failure.code === 'unreadable' ? `坏段起点 ${row.failure.offset}` : '目录摘要不匹配';
    return [node('span', `#${row.id} ${row.item}`, 'num'), priority[row.priority], row.deadline ?? '—', result, actions];
  });
  $('queue-body').replaceChildren(table(['对象','优先级','目标','状态','操作'], rows, '还没有取回请求。'));
}

export function candidatePanel(response, submit) {
  const panel = $('offers');
  const head = node('div', null, 'section-head');
  head.append(node('h3', `取回 #${response.recall} · ${response.reel} · ${response.bytes} 字节`),
      action('收起', () => {panel.hidden = true;}));
  const rows = response.candidates.map(row => {
    const {cost, until} = row.plan;
    const text = row.blocked.map(reason => blocked[reason]).join('、');
    const decision = text || (row.late ? '预计超过目标' : '可分派');
    return [row.drive, `${cost.unload} / ${cost.load} / ${cost.seek} / ${cost.read}`, until,
        node('span',decision,row.late || text ? 'warn' : null),
        text ? '—' : action('分派', () => submit(row.drive))];
  });
  panel.replaceChildren(head, node('div',null,'table-wrap'));
  panel.lastChild.append(table(['驱动','卸 / 装 / 定 / 读','完成','资格','操作'],rows,''));
  panel.hidden = false;
  head.querySelector('button').focus();
}
