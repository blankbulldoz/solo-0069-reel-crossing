import {$, action, node} from './dom.js';

const driveState = {empty:'空闲', parked:'已挂卷', occupied:'执行中'};

export function drives(workspace, command, inspect) {
  const busy = workspace.drives.filter(row => row.until != null).length;
  $('drive-summary').textContent = `${busy} / ${workspace.drives.length} 台执行中`;
  $('next').disabled = busy === 0;
  $('drives').replaceChildren(...workspace.drives.map(drive => {
    const card = node('article', null, 'drive-card');
    const head = node('header');
    head.append(node('strong', drive.id), node('span', driveState[drive.state], `pill ${drive.state}`));
    const reel = workspace.reels.find(row => row.id === drive.reel);
    const rail = node('div', null, 'drive-rail');
    if (reel) {
      const cursor = node('i');
      cursor.style.left = `${100 * drive.head / reel.capacity}%`;
      rail.append(cursor);
    }
    const meta = node('div', null, 'drive-meta');
    const location = reel ? `${reel.id} · 带头 ${drive.head}` : '空仓';
    meta.append(node('span', drive.until == null ? location : `${location} · ${drive.until} 刻结束`));
    if (drive.target) meta.lastChild.append(document.createElement('br'), `目标 ${drive.target}`);
    const waiting = workspace.inspection_owners?.drives?.[drive.id];
    if (waiting) {
      const note = node('span', `巡检 #${waiting.inspection} 等待 · 目标卷 ${waiting.reel}`,
          `pill ${waiting.inspection ? 'running' : ''}`);
      note.title = '巡检等待期间驱动不接取回；目标卷已归该巡检，其他驱动也不能同时挂载。';
      meta.lastChild.append(document.createElement('br'), note);
    }
    if (drive.until == null) {
      if (reel) meta.append(action('卸卷', () => command(`/drives/${drive.id}/eject`)));
      if (waiting) meta.append(action('开始巡检', () => command(`/inspections/${waiting.inspection}/start`, {},
          () => inspect?.())));
    }
    card.append(head, rail, meta);
    return card;
  }));
}

function mark(start, end, capacity, name, cls) {
  const bar = node('span', null, cls);
  bar.style.left = `${100 * start / capacity}%`;
  bar.style.width = `${100 * (end - start) / capacity}%`;
  bar.title = `${name} [${start}, ${end})`;
  return bar;
}

export function reels(workspace, command) {
  $('reels').replaceChildren(...workspace.reels.map(reel => {
    const card = node('article', null, 'reel-card');
    const header = node('header');
    const holder = workspace.drives.find(d => d.reel === reel.id || d.target === reel.id);
    const isolated = reel.stock === 'isolated';
    const inspection = workspace.inspection_owners?.reels?.[reel.id];
    const state = isolated ? '已隔离' : holder ? `驱动 ${holder.id}` : inspection ? `巡检 #${inspection.inspection}` : '在架';
    header.append(node('strong', reel.id), node('span', state, `pill ${isolated ? 'isolated' : ''}`));
    const rail = node('div', null, 'reel-rail');
    const items = workspace.items.filter(item => item.reel === reel.id);
    rail.setAttribute('aria-label', `${reel.id}，${items.length} 个对象，${reel.faults.length} 段坏区`);
    rail.setAttribute('role', 'img');
    rail.append(mark(reel.recorded, reel.capacity, reel.capacity, '未写卷尾', 'blank'));
    for (const item of items) rail.append(mark(item.start, item.start + item.size, reel.capacity, item.id));
    for (const [start,end] of reel.faults) rail.append(mark(start,end,reel.capacity,'坏段','fault'));
    const bottom = node('div', null, 'drive-meta');
    bottom.append(node('span', `${reel.recorded} / ${reel.capacity} 字节`));
    const gate = workspace.inspection_gates?.[reel.id];
    if (inspection) {
      const note = node('span', `巡检归驱动 ${inspection.drive} · 卷仍未知`, 'pill running');
      note.title = '卷在巡检等待期间就已归该巡检，隔离和取回都要等它完成或撤回。';
      bottom.append(note);
    }
    if (gate) bottom.append(node('span', `必查未核实 ${gate}`, 'pill failed'));
    if (!holder) bottom.append(action(isolated ? '归架' : '隔离', () => command(`/reels/${reel.id}/${isolated ? 'return' : 'isolate'}`)));
    card.append(header, rail, bottom);
    return card;
  }));
}

export function staging(area) {
  $('capacity').textContent = `总计 ${area.capacity} 字节`;
  $('ready-bar').style.width = `${100 * area.ready / area.capacity}%`;
  $('held-bar').style.width = `${100 * area.reserved / area.capacity}%`;
  const segments = [['可下载',area.ready],['已预留',area.reserved],['可用',area.free]];
  $('capacity-graph').setAttribute('aria-label', segments.map(([x,y]) => `${x} ${y} 字节`).join('，'));
  $('capacity-totals').replaceChildren(...segments.map(([label,size]) => {
    const part = node('div');
    part.append(node('dt',label), node('dd',size));
    return part;
  }));
}
