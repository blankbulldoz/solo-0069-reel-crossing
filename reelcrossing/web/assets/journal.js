import {$, node, table} from './dom.js';

const events = {intake:'导入卷库',queued:'进入队列',dispatched:'分派读带',ready:'发布暂存',failed:'读带失败',released:'释放暂存',cancelled:'撤回取回',clock:'推进逻辑钟',ejecting:'开始卸卷',ejected:'卸卷完成',isolated:'隔离卷',available:'卷归架',inspection_planned:'安排巡检',inspection_started:'开始巡检',inspection_done:'巡检完成',inspection_cancelled:'撤回巡检'};

function detail(row) {
  const d = row.detail;
  if (row.kind === 'intake') return `${d.reels} 个卷 · ${d.drives} 台驱动 · ${d.items} 个对象`;
  if (row.kind === 'clock') return `从 ${d.previous} 刻推进，完成 ${d.settled} 项`;
  const parts = [];
  if (d.recall) parts.push(`#${d.recall}`);
  if (d.item) parts.push(d.item);
  if (d.reel) parts.push(d.reel);
  if (d.drive) parts.push(d.drive);
  if (d.plan) parts.push(`预计 ${d.plan.until} 刻结束`);
  if (d.head != null) parts.push(`带头 ${d.head}`);
  if (d.until != null) parts.push(`${d.until} 刻结束`);
  if (d.issue) parts.push(d.issue.code === 'unreadable' ? `遇坏段 ${d.issue.offset}` : '目录摘要不匹配');
  if (d.late) parts.push('超过目标');
  if (d.solution) parts.push(`预算内 ${d.solution.until} 刻 · 必查 ${d.solution.required_done.length} 段`);
  if (d.required_done) parts.push(`必查 ${d.required_done.length} 段`);
  return parts.join(' · ');
}

export function journal(rows) {
  $('journal').replaceChildren(table(['刻','动作','依据'], rows.map(row =>
    [node('span',row.tick,'num'), events[row.kind], detail(row)]), '还没有操作记录。'));
}
