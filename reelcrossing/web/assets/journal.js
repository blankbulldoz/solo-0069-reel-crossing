import {$, node, table} from './dom.js';

const events = {
  intake: '导入卷库', queued: '进入队列', dispatched: '分派读带', ready: '发布暂存',
  failed: '读带失败', released: '释放暂存', cancelled: '撤回取回', clock: '推进逻辑钟',
  ejecting: '开始卸卷', ejected: '卸卷完成', isolated: '隔离卷', available: '卷归架',
  write_submitted: '提交顺序写入', write_dispatched: '分派写带', write_segment: '片段落带',
  write_committed: '写入对象入目录', write_failed: '写入失败', write_aborted: '中止写入',
  write_duplicate_skipped: '重复恢复跳过',
};

function detail(row) {
  const d = row.detail;
  if (row.kind === 'intake') return `${d.reels} 个卷 · ${d.drives} 台驱动 · ${d.items} 个对象`;
  if (row.kind === 'clock') return `从 ${d.previous} 刻推进，完成 ${d.settled} 项`;
  const parts = [];
  if (d.recall) parts.push(`取回 #${d.recall}`);
  if (d.write) parts.push(`写入 #${d.write}`);
  if (d.item) parts.push(d.item);
  if (d.reel) parts.push(d.reel);
  if (d.reels) parts.push(`卷 ${d.reels.join('、')}`);
  if (d.drive) parts.push(d.drive);
  if (d.plan) parts.push(`预计 ${d.plan.until} 刻结束`);
  if (d.head != null) parts.push(`带头 ${d.head}`);
  if (d.until != null) parts.push(`${d.until} 刻结束`);
  if (d.bytes != null) parts.push(`${d.bytes} 字节`);
  if (d.shortfall) parts.push(`缺口 ${d.shortfall}`);
  if (d.ordinal != null) parts.push(`片段 ${d.ordinal + 1}`);
  if (d.size != null && row.kind === 'write_segment') parts.push(`写入 ${d.size} 字节 @${d.start}`);
  if (d.issue) {
    if (d.issue.code === 'unreadable') parts.push(`遇坏段 ${d.issue.offset}`);
    else if (d.issue.code === 'tail_exhausted') parts.push(`卷尾写不满，还差 ${d.issue.shortfall}`);
    else if (d.issue.code === 'aborted') parts.push(`人工中止，已留 ${d.issue.written_bytes} 字节`);
    else parts.push(d.issue.code);
  }
  if (d.late) parts.push('超过目标');
  return parts.join(' · ');
}

export function journal(rows) {
  $('journal').replaceChildren(table(['刻', '动作', '依据'], rows.map(row =>
    [node('span', row.tick, 'num'), events[row.kind] ?? row.kind, detail(row)]), '还没有操作记录。'));
}
