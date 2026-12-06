import {$, node, table} from './dom.js';

const events = {intake:'导入卷库',queued:'进入队列',dispatched:'分派读带',ready:'发布暂存',failed:'读带失败',released:'释放暂存',cancelled:'撤回取回',clock:'推进逻辑钟',ejecting:'开始卸卷',ejected:'卸卷完成',isolated:'隔离卷',available:'卷归架',
  range_queued:'批量范围入队',range_dispatched:'分派范围读带',range_ready:'范围发布暂存',range_failed:'范围读带失败',range_released:'释放范围暂存',range_cancelled:'撤回范围批次'};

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
  if (d.strategy) parts.push(d.strategy === 'split' ? '分窗' : '合窗');
  if (d.physical_read != null) parts.push(`物理读 ${d.physical_read} 字节`);
  if (d.head != null) parts.push(`带头 ${d.head}`);
  if (d.until != null) parts.push(`${d.until} 刻结束`);
  if (d.issue) parts.push(d.issue.code === 'unreadable' ? `遇坏段 ${d.issue.offset}` : '目录摘要不匹配');
  if (d.late) parts.push('超过目标');
  if (d.blocked != null) parts.push(`坏段阻断 ${d.blocked} 项`);
  if (d.ready != null) parts.push(`可下载 ${d.ready} 项`);
  if (d.budget != null) parts.push(`读预算 ${d.budget}`);
  return parts.join(' · ');
}

export function journal(rows) {
  $('journal').replaceChildren(table(['刻','动作','依据'], rows.map(row =>
    [node('span',row.tick,'num'), events[row.kind], detail(row)]), '还没有操作记录。'));
}
