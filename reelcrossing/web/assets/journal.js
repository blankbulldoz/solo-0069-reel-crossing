import {$, node, table} from './dom.js';

const events = {intake:'导入卷库',queued:'进入队列',dispatched:'分派读带',ready:'发布暂存',failed:'读带失败',released:'释放暂存',cancelled:'撤回取回',clock:'推进逻辑钟',ejecting:'开始卸卷',ejected:'卸卷完成',isolated:'隔离卷',available:'卷归架',hold_created:'新增保留',hold_renewed:'续期保留',hold_returned:'归还保留',hold_expired:'保留到期',promised:'暂存承诺',promise_held:'承诺兑现',promise_consumed:'承诺转为预留',promise_cancelled:'撤回承诺',promise_moved:'延后承诺',promise_failed:'承诺落空'};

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
  if (d.consumer) parts.push(`消费方 ${d.consumer}`);
  if (d.expires != null) parts.push(`到期 ${d.expires}`);
  if (d.previous != null && row.kind === 'hold_renewed') parts.push(`原到期 ${d.previous}`);
  if (d.previous != null && row.kind === 'promise_moved') parts.push(`原起始 ${d.previous}`);
  if (d.start != null) parts.push(`起始 ${d.start}`);
  if (d.free != null && row.kind === 'promised') parts.push(`承诺时余量 ${d.free}`);
  if (d.reason) parts.push(d.reason === 'holds_expired' ? '保留全部到期' : '保留全部归还');
  if (d.until != null) parts.push(`${d.until} 刻结束`);
  if (d.issue) parts.push(d.issue.code === 'unreadable' ? `遇坏段 ${d.issue.offset}` : '目录摘要不匹配');
  if (d.late) parts.push('超过目标');
  return parts.join(' · ');
}

export function journal(rows) {
  $('journal').replaceChildren(table(['刻','动作','依据'], rows.map(row =>
    [node('span',row.tick,'num'), events[row.kind], detail(row)]), '还没有操作记录。'));
}
