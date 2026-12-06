import {$, action, node, table} from './dom.js';

const states = {planned:'待执行', running:'执行中', done:'已完成', cancelled:'已撤回'};

function detail(mark) {
  const read = mark.read ? `${mark.read[0]}–${mark.read[1]}` : '未读';
  const label = mark.state === 'prior' ? `早先巡检 #${mark.inspection} 已读` : mark.state === 'fault' ? '坏段' : '';
  return `${mark.requested[0]}–${mark.requested[1]} → ${read}${label ? `（${label}）` : ''}`;
}

function solutionRows(solution) {
  const rows = solution.findings.map(mark => {
    const read = mark.read_to > mark.requested[0] ? `${mark.requested[0]}–${mark.read_to}` : '未读';
    const issue = mark.fault == null ? '—' : `坏段 ${mark.fault}，其后未读`;
    return [node('span', `${mark.requested[0]}–${mark.requested[1]}`, 'num'), read,
            node('span', issue, mark.fault == null ? null : 'warn')];
  });
  return rows;
}

export function inspections(workspace, preview, command) {
  const form = $('inspection');
  const reelSelect = form.elements.namedItem('reel');
  const driveSelect = form.elements.namedItem('drive');
  const previous = reelSelect.value;
  reelSelect.replaceChildren(...workspace.reels.map(reel => new Option(reel.id, reel.id)));
  if (workspace.reels.some(reel => reel.id === previous)) reelSelect.value = previous;
  driveSelect.replaceChildren(...workspace.drives.map(drive =>
      new Option(`${drive.id}${drive.reel ? ` · ${drive.reel}` : ''}`, drive.id)));
  form.elements.finish.min = workspace.tick + 1;
  if (form.elements.finish.value === '') form.elements.finish.value = workspace.tick + 12;
  const waiting = workspace.inspections.filter(row => row.state === 'planned').length;
  $('inspection-summary').textContent = `${waiting} 项待执行 · 必查先于覆盖`;
  const rows = workspace.inspections.map(row => {
    const solution = row.solution;
    const actions = node('div', null, 'inline-actions');
    if (row.state === 'planned') {
      actions.append(action('开始', () => command(`/inspections/${row.id}/start`, {})),
                     action('撤回', () => command(`/inspections/${row.id}/cancel`, {})));
    }
    if (row.evidence) {
      const proof = node('span', `${row.evidence.marks.map(mark => detail(mark)).join('；')}`, 'note');
      proof.title = '只把实际读到的坐标记为已查；坏段之后与未读缝隙保持未知。';
      actions.prepend(proof);
    }
    const req = `${solution.required_done.length}/${solution.required_total}`;
    return [node('span', `#${row.id} ${row.reel}`, 'num'), row.drive,
            `${solution.until} 刻`, node('span', states[row.state], `pill ${row.state}`),
            `${req} 必查 · ${solution.coverage_bytes} 字节 · 权重 ${solution.weighted_coverage}`,
            actions];
  });
  $('inspection-body').replaceChildren(table(['巡检','驱动','结束','状态','已证实','操作'], rows,
      '还没有巡检。填写卷、驱动、结束刻和区间后安排。'));
}

export function inspectionPlan(result) {
  const panel = $('inspection-plan');
  const solution = result.solution;
  const head = node('div', null, 'section-head');
  head.append(node('h3', `${result.reel} · ${result.drive} · ${solution.search.mode === 'exact' ? '穷举最优' : '有界方案'}`),
      node('span', `必查 ${solution.required_done.length}/${solution.required_total} · 加权覆盖 ${solution.weighted_coverage}`));
  const blocked = result.blocked.length ? `阻塞：${result.blocked.join('、')}` : '可分派';
  const summary = node('p', null, 'note');
  summary.textContent = `从带头 ${result.head} 出发，装卷后 ${result.begin} 刻开始，预计 ${solution.until} 刻结束；`
      + `寻道 ${solution.cost.seek} 刻、读带 ${solution.cost.read} 刻。${blocked}`
      + ` 搜索 ${solution.search.mode === 'exact' ? '穷举' : '有界'}，评估 ${solution.search.evaluated} 个子集。`;
  const routeText = ['ascending','descending'].map(key => {
    const route = solution.routes[key];
    const label = key === 'ascending' ? '升序扫读' : '倒序扫读';
    const pieces = route.pieces.map(p => `${p[0]}–${p[1]}`).join('、') || '无';
    return `${label}：${route.ticks} 刻内 ${pieces}`;
  }).join('；');
  const routes = node('p', null, 'note');
  routes.textContent = routeText;
  const steps = result.trajectory.steps.map(step => step.step === 'read'
      ? `读 ${step.start}–${step.end} @${step.tick}`
      : `定位 ${step.from}→${step.to} @${step.tick}`).join(' · ');
  const timeline = node('p', null, 'note');
  timeline.textContent = `轨迹：${steps}`;
  panel.replaceChildren(head, summary, routes, timeline, node('div', null, 'table-wrap'));
  const tableWrap = panel.lastChild;
  tableWrap.append(table(['申请区间','实际读到','坏段/未知'], solutionRows(solution), ''));
  const known = result.known.filter(row => row.done).length;
  tableWrap.append(node('p', `已核验必查 ${known}/${result.known.filter(row => row.required).length}；`
      + `可复算 ${solution.search.optimal ? '最优' : '有界方案，仅报告已证实部分'}。`, 'note'));
  panel.hidden = false;
}
