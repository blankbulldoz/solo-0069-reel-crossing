import {$, action, node, table} from './dom.js';
import {request} from './net.js';

const verdictText = {
  feasible: '共同可行', infeasible: '不可行', undecided: '预算内未判定',
};
const verdictClass = {feasible: 'feasible', infeasible: 'infeasible', undecided: 'undecided'};
const reasonText = {
  drive_busy: '驱动正忙', reel_isolated: '卷已隔离', reel_claimed: '同卷被另一驱动占用',
  staging_full: '暂存被占满', deadline_miss: '晚于目标刻', beyond_observe: '超出观察结束刻',
  clock_limit: '超出逻辑钟上限', no_slot: '观察窗内找不到空档',
};

let current = null;

export function openTrial(workspace, offer) {
  current = {workspace, offer};
  $('trial-title').textContent = `短窗试排 · 候选 #${offer.recall}（${offer.reel} · ${offer.bytes} 字节）`;
  const form = $('trial-form');
  form.elements.observe.value = workspace.tick + 10;
  form.elements.budget.value = '';
  renderProtect(workspace, offer);
  renderReleases(workspace);
  renderEjects(workspace);
  $('trial-result').replaceChildren();
  $('trial').hidden = false;
  $('trial').scrollIntoView({block: 'nearest'});
}

function renderProtect(workspace, offer) {
  const box = $('trial-protect');
  box.replaceChildren(...workspace.recalls
      .filter(row => row.state === 'queued' && row.id !== offer.recall)
      .map(row => {
        const label = node('label', null, 'check-item');
        const input = document.createElement('input');
        input.type = 'checkbox';
        input.name = 'protect';
        input.value = row.id;
        if (row.deadline != null) input.checked = true;
        label.append(input, `#${row.id} ${row.item}${row.deadline != null ? ` · 目标 ${row.deadline}` : ''}`);
        return label;
      }));
}

function renderReleases(workspace) {
  const list = $('trial-releases');
  list.replaceChildren();
  const eligible = workspace.recalls.filter(row => ['ready', 'running'].includes(row.state));
  if (!eligible.length) {
    list.append(node('p', '当前没有可下载或在途副本；试排窗口内新发布的副本也可在此引用。', 'none'));
  }
  eligible.forEach(row => addReleaseRow(workspace, row));
}

function addReleaseRow(workspace, recall) {
  const list = $('trial-releases');
  const row = node('div', null, 'release-row');
  const select = document.createElement('select');
  select.name = 'release_recall';
  const eligible = workspace.recalls.filter(item => ['ready', 'running'].includes(item.state));
  if (!eligible.length) return;
  select.append(...eligible.map(item => new Option(
      `#${item.id} ${item.item} · ${item.state === 'ready' ? '可下载' : '在途'}`, item.id)));
  if (recall) select.value = String(recall.id);
  const tick = document.createElement('input');
  tick.name = 'release_tick';
  tick.type = 'number';
  tick.min = 1;
  tick.max = 1000000000000;
  tick.value = workspace.tick;
  tick.setAttribute('aria-label', '释放时刻');
  row.append(select, node('span', '于'), tick, node('span', '刻释放'),
      action('删除', () => row.remove()));
  list.append(row);
}

function renderEjects(workspace) {
  const list = $('trial-ejects');
  list.replaceChildren();
  const busy = workspace.drives.filter(drive => drive.until != null || drive.reel);
  busy.forEach(drive => addEjectRow(workspace, drive.id));
}

function addEjectRow(workspace, driveId) {
  const list = $('trial-ejects');
  const row = node('div', null, 'release-row');
  const select = document.createElement('select');
  select.name = 'eject_drive';
  const mounted = workspace.drives.filter(drive => drive.until != null || drive.reel);
  if (!mounted.length) return;
  select.append(...mounted.map(drive => new Option(
      `${drive.id} · ${drive.target || drive.reel || '在途'}`, drive.id)));
  if (driveId) select.value = String(driveId);
  const tick = document.createElement('input');
  tick.name = 'eject_tick';
  tick.type = 'number';
  tick.min = 1;
  tick.max = 1000000000000;
  tick.value = workspace.tick;
  tick.setAttribute('aria-label', '卸卷时刻');
  row.append(select, node('span', '于'), tick, node('span', '刻卸卷'),
      action('删除', () => row.remove()));
  list.append(row);
}

export function bindTrial(workspaceOf, submitTrial) {
  $('trial-close').addEventListener('click', () => { $('trial').hidden = true; });
  $('trial-add-release').addEventListener('click', () => {
    if (current) addReleaseRow(current.workspace);
  });
  $('trial-add-eject').addEventListener('click', () => {
    if (current) addEjectRow(current.workspace);
  });
  $('trial-form').addEventListener('submit', event => {
    event.preventDefault();
    if (!current) return;
    const form = event.target.elements;
    const protect = [...(form.protect ? (form.protect.length ? form.protect : [form.protect]) : [])]
        .filter(input => input.checked).map(input => Number(input.value));
    const releases = [...$('trial-releases').querySelectorAll('.release-row')].map(row => ({
      recall: Number(row.querySelector('select').value),
      tick: row.querySelector('input[name="release_tick"]').valueAsNumber,
    }));
    const ejects = [...$('trial-ejects').querySelectorAll('.release-row')].map(row => ({
      drive: row.querySelector('select').value,
      tick: row.querySelector('input[name="eject_tick"]').valueAsNumber,
    }));
    const budget = form.budget.valueAsNumber;
    submitTrial(current.offer, {
      protect, observe: form.observe.valueAsNumber, releases, ejects,
      ...(Number.isFinite(budget) ? {budget} : {}),
    });
  });
}

export function renderTrial(response, stale) {
  const panel = $('trial-result');
  panel.replaceChildren();
  if (stale) {
    const banner = node('p', '候选预览已过时：以下结果已按当前状态重新核对，revision 见下。', 'warn-banner');
    panel.append(banner);
  }
  const head = node('div', null, 'verdict-head');
  head.append(node('strong', `结论：${verdictText[response.verdict]}`, `verdict ${verdictClass[response.verdict]}`),
      node('span', `驱动 ${response.drive} · 观察窗至 ${response.observe} 刻 · revision ${response.revision}`));
  panel.append(head);
  panel.append(node('p', summary(response), 'verdict-note'));
  const tabs = node('div', null, 'trial-tabs');
  tabs.append(tabButton('现在提交候选', response.with_commit),
              tabButton('不提交（基线）', response.without_commit));
  panel.append(tabs);
  const body = node('div', null, 'trial-body');
  panel.append(body);
  const draw = showCommit => {
    [...tabs.children].forEach((button, index) => {
      button.classList.toggle('active', (index === 0) === showCommit);
    });
    body.replaceChildren(resultView(showCommit ? response.with_commit : response.without_commit));
  };
  [...tabs.children].forEach((button, index) => {
    button.addEventListener('click', () => draw(index === 0));
  });
  draw(true);
}

function tabButton(label, result) {
  const button = node('button', `${label}：${verdictText[result.verdict]}`, `tiny tab ${verdictClass[result.verdict]}`);
  button.type = 'button';
  return button;
}

function summary(response) {
  const budget = response.budget;
  const part = `预算 ${budget.given}，已用节点 提交 ${budget.used.with_commit} / 基线 ${budget.used.without_commit}`;
  if (response.verdict === 'undecided') return part + '；试排花完预算仍看不清，值班员仍可按现有方式人工分派。';
  if (response.verdict === 'feasible') return part + '；受保护取回存在共同可行的完成计划。';
  return part + '；不存在共同可行计划，下列条目给出可复核的冲突依据。';
}

function resultView(result) {
  const wrap = node('div');
  if (result.schedule) {
    wrap.append(node('h4', '可复核安排'));
    wrap.append(table(['序','取回','对象','卷','驱动','开始','完成','目标','卸/装/定/读'],
        result.schedule.map(step => [
          step.step, step.recall ?? '在途', step.item ?? '—', step.reel, step.drive, step.begin, step.until,
          step.deadline ?? '—', step.cost ? Object.values(step.cost).join(' / ') : '—',
        ]), ''));
  }
  if (result.conflicts.length) {
    wrap.append(node('h4', '冲突依据'));
    wrap.append(table(['取回','对象','卷','目标','单做最早','冲突理由'],
        result.conflicts.map(row => [
          row.recall, row.item, row.reel, row.deadline ?? '—', row.solo_until ?? row.earliest_until ?? '—',
          row.reasons.map(reason => reasonText[reason.code] || reason.code).join('、'),
        ]), ''));
  }
  if (result.exhausted) wrap.append(node('p', '预算耗尽，结论为未判定。', 'warn-banner'));
  return wrap;
}
