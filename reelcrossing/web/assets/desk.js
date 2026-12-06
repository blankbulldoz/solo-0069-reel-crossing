import {$} from './dom.js';
import {request} from './net.js';
import {drives, reels, staging} from './media.js';
import {candidatePanel, queue} from './recalls.js';
import {rangeBatches} from './ranges.js';
import {journal} from './journal.js';

let workspace;
let busy = false;
const pendingRanges = [];
const dialog = $('import-dialog');

function report(message) {
  $('message').textContent = message;
  $('message').hidden = !message;
}

async function operate(work, failure = report) {
  if (busy) return;
  busy = true;
  failure('');
  try { await work(); }
  catch (error) { failure(error.message); }
  finally { busy = false; }
}

const current = () => `/runs/${workspace.id}`;

function draw(view) {
  workspace = view;
  $('workbench').hidden = !view;
  $('empty').hidden = Boolean(view);
  if (!view) return;
  $('runs').value = view.id;
  $('run-title').textContent = view.title;
  $('tick').textContent = view.tick;
  $('offers').hidden = true;
  drives(view, command);
  reels(view, command);
  staging(view.staging);
  queue(view, preview, command);
  rangeBatches(view, (batch) => request(current() + `/range-batches/${batch}/plan`), command);
  journal(view.journal);
}

async function refreshIndex(id) {
  const rows = await request('/runs');
  $('runs').replaceChildren(new Option('选择演练', ''), ...rows.map(row => new Option(row.title, row.id)));
  const chosen = id ?? rows[0]?.id;
  draw(chosen ? await request(`/runs/${chosen}`) : null);
}

function command(path, data = {}, after) {
  return operate(async () => {
    try {
      const response = await request(current() + path, data);
      draw(response.workspace);
      after?.();
    } catch (error) {
      draw(await request(current()));
      throw error;
    }
  });
}

function preview(id) {
  return operate(async () => {
    const base = `/recalls/${id}`;
    const offer = await request(current() + base + '/offers');
    candidatePanel(offer, drive => command(base + '/assign',{drive,revision:offer.revision}));
  });
}

function sample() {
  return operate(async () => {
    const result = await request('/runs', await request('/sample'));
    await refreshIndex(result.id);
  });
}

$('runs').addEventListener('change', event => operate(async () => {
  draw(event.target.value ? await request(`/runs/${event.target.value}`) : null);
}));
$('sample').addEventListener('click', sample);
$('start-sample').addEventListener('click', sample);
$('next').addEventListener('click', () => command('/tick'));
$('advance').addEventListener('submit', event => {
  event.preventDefault();
  command('/tick', {ticks:event.target.elements.ticks.valueAsNumber});
});
$('queue').addEventListener('submit', event => {
  event.preventDefault();
  const form = event.target.elements;
  command('/queue', {item:form.namedItem('item').value,priority:Number(form.priority.value),deadline:form.deadline.valueAsNumber || null},
      () => { form.deadline.value = ''; });
});
const rangeHelp = () => {
  $('range-help').textContent = pendingRanges.length
      ? `已登记 ${pendingRanges.length} 个范围：`
        + pendingRanges.map(row => `${row.item}[${row.start},${row.end})`).join('，')
      : '一批固定同一卷与一台驱动；先登记多个范围，再创建批次并在下表预览分窗/合窗计划。';
};
$('range-add').addEventListener('click', () => operate(() => {
  const form = $('range-form').elements;
  const start = form.start.valueAsNumber, end = form.end.valueAsNumber;
  if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end <= start) {
    throw new Error('范围应为对象内合法的半开坐标，且起点小于终点');
  }
  pendingRanges.push({item: form.namedItem('item').value, start, end});
  rangeHelp();
}));
$('range-form').addEventListener('submit', event => {
  event.preventDefault();
  if (!pendingRanges.length) { report('请先登记至少一个范围'); return; }
  const form = event.target.elements;
  const payload = {reel: form.namedItem('reel').value, drive: form.namedItem('drive').value,
    read_budget: Number(form.read_budget.value), ranges: pendingRanges.splice(0)};
  command('/ranges', payload, rangeHelp);
});
const importError = message => {$('import-error').textContent = message;};
$('import').addEventListener('click', () => {importError(''); dialog.showModal();});
$('close-import').addEventListener('click', () => dialog.close());
$('fill').addEventListener('click', () => operate(async () => {
  $('manifest').value = JSON.stringify(await request('/sample'),null,2);
}, importError));
$('import-form').addEventListener('submit', event => {
  event.preventDefault();
  operate(async () => {
    let input;
    try { input = JSON.parse($('manifest').value); }
    catch { throw new Error('请检查清单中的 JSON 格式'); }
    const created = await request('/runs', input);
    await refreshIndex(created.id);
    dialog.close();
  }, importError);
});
operate(() => refreshIndex());
