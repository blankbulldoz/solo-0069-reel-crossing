import {$, action, node, table} from './dom.js';
import {request} from './net.js';

const labels = {queued: '待分派', running: '写入中', committed: '已提交', failed: '失败', aborted: '已中止'};
const blocked = {drive_busy: '驱动正忙', reel_isolated: '卷已隔离', reel_claimed: '卷被其他驱动持有', clock_limit: '超出逻辑钟上限'};
const failures = {
  tail_exhausted: '备选卷尾写不满', aborted: '人工中止', prefix_moved: '已写前缀被改动',
  media_verify: '介质复核失败', digest_mismatch: '整件摘要不符',
};

function failureText(failure) {
  if (!failure) return '';
  const base = failures[failure.code] ?? failure.code;
  if (failure.code === 'tail_exhausted') return `${base}：已写 ${failure.written}，还差 ${failure.shortfall} 字节`;
  if (failure.reel) return `${base} · 卷 ${failure.reel}`;
  return base;
}

export function writes(workspace, get, command) {
  const rows = workspace.writes;
  const active = rows.filter(row => ['queued', 'running'].includes(row['state']));
  $('write-summary').textContent = active.length ? `${active.length} 单活动 · ${rows.length} 单总计` : `${rows.length} 单已完结`;
  const body = rows.map(row => {
    const actions = node('div', null, 'inline-actions');
    if (['queued', 'running'].includes(row.state)) {
      actions.append(action('写入候选', () => preview(row.write, get, command)));
      actions.append(action('中止', () => command(`/writes/${row.write}/abort`)));
    }
    const status = node('span', labels[row.state],
      `pill ${row.state === 'committed' ? 'ready' : row.state === 'failed' || row.state === 'aborted' ? 'failed' : 'running'}`);
    if (row.failure) status.title = failureText(row.failure);
    const occupancy = `已写 ${row.written_bytes} · 待写 ${row.planned_bytes}` +
      (row.shortfall ? ` · 缺口 ${row.shortfall}` : '') +
      (row.held_reels.length ? ` · 占卷 ${row.held_reels.join('、')}` : '');
    return [node('span', `#${row.write} ${row.item}`, 'num'), `${row.size} B`, status, occupancy, actions];
  });
  $('write-body').replaceChildren(table(['写入单', '内容', '状态', '字节与占用', '操作'], body, '还没有顺序写入。'));
  if (!$('write-offers').dataset.keep) $('write-offers').hidden = true;
}

async function preview(id, get, command) {
  const panel = $('write-offers');
  const offer = await get(`/writes/${id}/offers`);
  const head = node('div', null, 'section-head');
  head.append(node('h3', `写入 #${id} · 片段 ${offer.part.ordinal} · ${offer.reel} · ${offer.bytes} 字节`),
    action('收起', () => { panel.hidden = true; panel.dataset.keep = ''; }));
  const rows = offer.candidates.map(row => {
    const {cost, until} = row.plan;
    const text = row.blocked.map(reason => blocked[reason]).join('、');
    return [row.drive, `${cost.unload} / ${cost.load} / ${cost.seek} / ${cost.write}`, until,
      node('span', text || '可分派', text ? 'warn' : null),
      text ? '—' : action('分派写入', () => command(`/writes/${id}/assign`, {drive: row.drive, revision: offer.revision}))];
  });
  panel.replaceChildren(head, node('div', null, 'table-wrap'));
  panel.lastChild.append(table(['驱动', '卸 / 装 / 定 / 写', '完成', '资格', '操作'], rows, ''));
  panel.dataset.keep = '1';
  panel.hidden = false;
}

export function bindForm(command) {
  $('write-form').addEventListener('submit', event => {
    event.preventDefault();
    const form = event.target.elements;
    const reelList = form.namedItem('reels').value.split(',').map(value => value.trim()).filter(Boolean);
    const digest = form.namedItem('sha256').value.trim() || null;
    const payload = {item: form.namedItem('item').value.trim(), content_hex: form.namedItem('content_hex').value.trim(),
                     sha256: digest, reels: reelList};
    command('/writes', payload, () => event.target.reset());
  });
}
