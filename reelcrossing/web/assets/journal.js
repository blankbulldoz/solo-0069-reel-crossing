import {$, node, table} from './dom.js';

const events = {intake:'导入卷库',queued:'进入队列',dispatched:'分派读带',ready:'发布暂存',failed:'读带失败',released:'释放暂存',cancelled:'撤回取回',clock:'推进逻辑钟',ejecting:'开始卸卷',ejected:'卸卷完成',isolated:'隔离卷',available:'卷归架',arm_start:'机械臂动作开始',arm_unloaded:'机械臂卸卷完成',arm_loaded:'机械臂装卷完成',tape_start:'读带阶段开始'};

function detail(row) {
  const d = row.detail;
  if (row.kind === 'intake') return `${d.reels} 个卷 · ${d.drives} 台驱动 · ${d.items} 个对象${d.shared_arm ? ' · 共享机械臂' : ''}`;
  if (row.kind === 'clock') return `从 ${d.previous} 刻推进，完成 ${d.settled} 项`;
  if (row.kind === 'arm_start') {
    const choice = (d.feasible || []).map(seq => `seq${seq}`).join('/');
    return `seq${d.seq} ${d.move === 'unload' ? '卸卷回架' : '从架装卷'} · ${d.drive} · ${d.reel} · ${d.duration}刻，${d.until}刻完成；当时可行 ${choice}`;
  }
  if (row.kind === 'arm_unloaded' || row.kind === 'arm_loaded') {
    return `seq${d.seq} · ${d.drive} · ${d.reel} · ${row.kind === 'arm_unloaded' ? '已回架' : '已装入驱动'}`;
  }
  if (row.kind === 'tape_start') {
    return `#${d.recall} · ${d.drive} · ${d.reel} · 定位+读取至 ${d.until} 刻（终点带头 ${d.end}），不占机械臂`;
  }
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
  return parts.join(' · ');
}

export function journal(rows) {
  $('journal').replaceChildren(table(['刻','动作','依据'], rows.map(row =>
    [node('span',row.tick,'num'), events[row.kind], detail(row)]), '还没有操作记录。'));
}
