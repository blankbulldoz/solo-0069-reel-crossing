import {$, node, table} from './dom.js';

const moveLabel = {unload: '卸卷回架', load: '从架装卷'};
const statusLabel = {waiting: '排队等待', running: '臂动作中', done: '已完成'};
const reasonLabel = {
  arm_busy: '等待机械臂空闲',
  drive_occupied: '驱动仍挂旧卷',
  reel_held: '目标卷仍被其他驱动持有',
  reel_isolated: '目标卷已隔离',
  reel_not_mounted: '挂卷记录不一致',
};

export function armPanel(workspace) {
  const arm = workspace.arm;
  const panel = $('arm-panel');
  if (!arm || arm.mode !== 'shared_arm') {
    panel.hidden = true;
    return;
  }
  panel.hidden = false;
  const active = arm.active;
  $('arm-summary').textContent = active
    ? `臂忙：seq${active.plan.seq} ${moveLabel[active.plan.move]} ${active.plan.drive} ↔ ${active.plan.reel}（刻 ${active.plan.begin}→${active.plan.until}）`
    : '机械臂空闲（各驱动读带仍可并行）';
  $('arm-policy').textContent =
    `调度策略 ${arm.policy}：每次决策只在当前可行的臂动作中，按（最早目标刻、优先级、seq）确定；` +
    '臂动作按半开区间串行、互不重叠，装卷只在目标卷实际回架且目标驱动腾空后启动；读带阶段不占臂。';
  const activeBox = $('arm-active');
  activeBox.replaceChildren();
  if (active) {
    const p = active.plan;
    const bar = node('div', 'arm-bar');
    const span = node('span', `${moveLabel[p.move]} · ${p.drive} ↔ ${p.reel} · ${p.duration} 刻`, 'arm-bar-fill');
    bar.append(span);
    activeBox.append(bar);
  }
  const rows = arm.moves.map(move => {
    const interval = move.start_tick == null ? '—' : `[${move.start_tick}, ${move.until})`;
    const reasons = move.status === 'waiting'
      ? move.reasons.map(reason => reasonLabel[reason] || reason).join('；')
      : '—';
    const owners = move.recalls.length ? move.recalls.map(id => `#${id}`).join(',') : '手动卸卷';
    const pill = node('span', statusLabel[move.status],
      `pill ${move.status === 'running' ? 'occupied' : move.status === 'done' ? 'parked' : 'running'}`);
    return [`seq${move.seq}`, moveLabel[move.kind], `${move.drive} ↔ ${move.reel}`, owners, pill, interval, reasons];
  });
  $('arm-queue').replaceChildren(
    table(['动作', '类型', '驱动 ↔ 卷', '依赖意图', '状态', '臂区间', '等待理由'], rows, '尚无机械臂动作。'));
}
