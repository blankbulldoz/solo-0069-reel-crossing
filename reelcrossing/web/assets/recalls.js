import {$, action, node, table} from './dom.js';
import {api} from './net.js';

const labels = {queued:'待分派',running:'执行中',ready:'可下载',failed:'失败',released:'已释放',cancelled:'已撤回'};
const priority = {1:'紧急', 2:'常规',3:'低'};
const blocked = {drive_busy:'驱动正忙',reel_isolated:'卷已隔离',reel_claimed:'卷被其他驱动持有',staging_full:'暂存不足',clock_limit:'超出逻辑钟上限'};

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
  const armMode = response.arm?.mode === 'shared_arm';
  const rows = response.candidates.map(row => {
    const {cost, until} = row.plan;
    const reasonText = row.blocked.map(reason => blocked[reason] || reason).join('、');
    const canSubmit = armMode ? Boolean(row.arm_routable) : row.blocked.length === 0;
    let decision;
    let warn = false;
    if (armMode && row.blocked.length && row.arm_routable) {
      const route = (row.arm_route || [])
        .map(move => `${move.drive}${move.move === 'unload' ? '卸' : '装'}${move.reel}`).join(' → ');
      decision = `${reasonText}；共享臂路线：${route}，可分派后排程`;
    } else if (reasonText) {
      decision = reasonText;
      warn = true;
    } else {
      decision = row.late ? '预计超过目标' : '可分派';
      warn = Boolean(row.late);
    }
    const decisionCell = node('span', decision, warn ? 'warn' : null);
    if (armMode && row.arm_route && row.arm_route.length) {
      decisionCell.title = row.arm_route.map(move => `${move.move} ${move.drive} ${move.reel}`).join('; ');
    }
    const operation = canSubmit
      ? action(armMode && row.blocked.length ? '臂程分派' : '分派', () => submit(row.drive))
      : '—';
    return [row.drive, `${cost.unload} / ${cost.load} / ${cost.seek} / ${cost.read}`, until,
        decisionCell, operation];
  });
  panel.replaceChildren(head, node('div',null,'table-wrap'));
  panel.lastChild.append(table(['驱动','卸 / 装 / 定 / 读','完成','资格','操作'],rows,''));
  panel.hidden = false;
  head.querySelector('button').focus();
}
