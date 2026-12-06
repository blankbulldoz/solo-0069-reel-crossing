import {$, action, node, table} from './dom.js';
import {api} from './net.js';

const entryState = {blocked: '坏段阻断', pending: '待执行', ready: '可下载', failed: '校验失败'};
const batchState = {queued: '待分派', running: '执行中', ready: '可下载',
  failed: '全部失败', released: '已释放', cancelled: '已撤回'};
const infeasibleText = {read_budget: '读预算不足', media: '介质条件不满足'};

function strategyRows(response) {
  return response.strategies.map(row => {
    const {cost, until} = row.plan;
    const mark = row.feasible
      ? node('span', '可行', 'pill ready')
      : node('span', row.crosses_fault ? '跨坏段' : '超预算', 'pill failed');
    return [row.kind === 'split' ? '分窗' : '合窗', row.physical_read,
      `${cost.unload} / ${cost.load} / ${cost.seek} / ${cost.read}`, until, mark];
  });
}

function planPanel(workspace, batch, refresh, command) {
  const panel = $('range-offers');
  const head = node('div', null, 'section-head');
  head.append(node('h3', `批量 #${batch.id} · ${batch.reel} · 驱动 ${batch.drive} · 预算 ${batch.budget} B`),
      action('收起', () => {panel.hidden = true;}));
  panel.replaceChildren(head);
  refresh(batch.id).then(response => {
    const wrap = node('div', null, 'table-wrap');
    if (response.infeasible) {
      const reason = response.infeasible;
      const text = infeasibleText[reason.code] === '读预算不足'
        ? `读预算不足：至少需要 ${reason.required} 字节，预算 ${reason.budget} 字节`
        : '介质条件不满足：没有可核验的范围';
      wrap.append(node('p', text, 'warn'));
    } else {
      wrap.append(table(['读法', '物理读量', '卸/装/定/读', '完成刻', '可行性'],
          strategyRows(response), ''));
      const chosen = response.selected;
      wrap.append(node('p',
          `选定 ${chosen.kind === 'split' ? '分窗' : '合窗'}：物理读 ${chosen.physical_read} 字节，`
          + `预计 ${chosen.plan.until} 刻完成，暂存预留 ${response.staging_bytes} 字节`, 'lead'));
      wrap.append(action('按计划分派', () => command(
          `/range-batches/${batch.id}/assign`, {revision: response.revision})));
    }
    if (response.blocked.length) {
      wrap.append(node('p', response.blocked.map(row =>
          `#${row.seq} ${row.item}[${row.start},${row.end}) 跨坏段 ${row.failure.offset}`).join('；'), 'warn'));
    }
    panel.append(wrap);
    panel.hidden = false;
  });
}

export function rangeBatches(workspace, refresh, command) {
  const form = $('range-form');
  const itemSelect = form.elements.namedItem('item');
  const items = workspace.items;
  itemSelect.replaceChildren(...items.map(item => new Option(
      `${item.id} · ${item.reel} · ${item.size} B · ${item.blocks.length || 1} 块`, item.id)));
  const reelSelect = form.elements.namedItem('reel');
  reelSelect.replaceChildren(...workspace.reels.map(reel => new Option(reel.id, reel.id)));
  const driveSelect = form.elements.namedItem('drive');
  driveSelect.replaceChildren(...workspace.drives.map(drive => new Option(drive.id, drive.id)));

  const rows = workspace.range_batches.map(batch => {
    const base = `/range-batches/${batch.id}`;
    const actions = node('div', null, 'inline-actions');
    if (batch.state === 'queued') {
      actions.append(action('计划', () => planPanel(workspace, batch, refresh, command)),
          action('撤回', () => command(`${base}/cancel`)));
    }
    if (batch.state === 'ready' || batch.state === 'failed') {
      actions.append(action('释放暂存', () => command(`${base}/release`)));
    }
    for (const entry of batch.entries) {
      if (entry.state !== 'ready') continue;
      const link = node('a', `下载 #${entry.seq}`);
      link.href = `${api}/runs/${workspace.id}${base}/entries/${entry.seq}/bytes`;
      actions.append(link);
    }
    const entryText = batch.entries.map(entry =>
        `#${entry.seq} ${entry.item}[${entry.start},${entry.end}) ${entryState[entry.state]}`
        + (entry.download_bytes != null ? ` ${entry.download_bytes}B` : '')).join('；');
    return [node('span', `#${batch.id}`, 'num'), batch.reel, batch.drive, batch.budget,
      node('span', batchState[batch.state], `pill ${batch.state}`), node('span', entryText), actions];
  });
  $('range-body').replaceChildren(table(
      ['批次', '卷', '驱动', '读预算', '状态', '范围条目与下载字节', '操作'], rows, '还没有批量范围取回。'));
}
