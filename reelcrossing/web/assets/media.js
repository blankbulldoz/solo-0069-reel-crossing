import {$, action, node} from './dom.js';

const driveState = {empty:'空闲', parked:'已挂卷', occupied:'执行中'};

export function drives(workspace, command) {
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
    if (reel && drive.until == null) meta.append(action('卸卷', () => command(`/drives/${drive.id}/eject`)));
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
    const state = isolated ? '已隔离' : holder ? `驱动 ${holder.id}` : '在架';
    header.append(node('strong', reel.id), node('span', state, `pill ${isolated ? 'isolated' : ''}`));
    const rail = node('div', null, 'reel-rail');
    const items = workspace.items.filter(item => item.reel === reel.id);
    const partCount = workspace.items.reduce((sum, item) =>
      sum + item.parts.filter(part => part.reel === reel.id).length, 0);
    rail.setAttribute('aria-label', `${reel.id}，${partCount} 段对象，${reel.faults.length} 段坏区，${reel.held.length} 段写入预约`);
    rail.setAttribute('role', 'img');
    rail.append(mark(reel.recorded, reel.capacity, reel.capacity, '未写卷尾', 'blank'));
    for (const item of workspace.items) {
      for (const part of item.parts.filter(part => part.reel === reel.id)) {
        rail.append(mark(part.start, part.start + part.size, reel.capacity,
          item.parts.length > 1 ? `${item.id} 片段 ${part.ordinal + 1}` : item.id));
      }
    }
    for (const span of reel.held) {
      rail.append(mark(span.start, span.start + span.size, reel.capacity,
        `写入 #${span.write} 预约 · ${span.item}`, 'held'));
    }
    for (const [start,end] of reel.faults) rail.append(mark(start,end,reel.capacity,'坏段','fault'));
    const bottom = node('div', null, 'drive-meta');
    bottom.append(node('span', `${reel.recorded} / ${reel.capacity} 字节 · 卷尾可用 ${reel.free_tail}`));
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
