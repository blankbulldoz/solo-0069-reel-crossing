import {$} from './dom.js';
import {request} from './net.js';
import {drives, reels, staging} from './media.js';
import {candidatePanel, queue} from './recalls.js';
import {journal} from './journal.js';
import {inspections, inspectionPlan} from './inspection.js';

let workspace;
let busy = false;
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
  drives(view, command, refresh);
  reels(view, command);
  staging(view.staging);
  queue(view, preview, command);
  inspections(view, previewInspection, command);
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

function refresh() {
  return operate(async () => { draw(await request(current())); });
}

function inspectionInput() {
  const form = $('inspection').elements;
  let intervals;
  try {
    intervals = JSON.parse(form.namedItem('intervals').value);
  } catch {
    throw new Error('区间应为 JSON 数组，每项含 start、end、weight 与可选 required');
  }
  if (!Array.isArray(intervals)) throw new Error('区间应为 JSON 数组');
  if (!intervals.length) throw new Error('至少需要一个巡检区间');
  const required = form.namedItem('required').checked;
  return {reel:form.namedItem('reel').value, drive:form.namedItem('drive').value,
          finish:form.namedItem('finish').valueAsNumber,
          intervals:intervals.map(row => ({...row, required:row.required ?? required}))};
}

function previewInspection() {
  const report = message => {$('inspection-error').textContent = message ?? '';};
  return operate(async () => {
    report('');
    try { inspectionPlan((await request(current() + '/inspect_preview', inspectionInput())).result); }
    catch (error) { $('inspection-plan').hidden = true; throw error; }
  }, report);
}

$('inspection-preview').addEventListener('click', previewInspection);

function preview(id) {
  return operate(async () => {
    const base = `/recalls/${id}`;
    const offer = await request(current() + base + '/offers');
    candidatePanel(offer, drive => command(base + '/assign',{drive,revision:offer.revision}));
  });
}

function sample() {
  return operate(async () => {
    const sample = await request('/sample');
    const result = await request('/runs', sample);
    await refreshIndex(result.id);
    if (sample.inspections?.length) {
      const mode = $('inspection').elements.namedItem('finish');
      const spec = sample.inspections[Number(mode.dataset.budget ?? 0) % sample.inspections.length];
      $('inspection').elements.namedItem('reel').value = spec.reel;
      $('inspection').elements.namedItem('drive').value = spec.drive;
      $('inspection').elements.namedItem('finish').value = spec.finish;
      $('inspection').elements.namedItem('intervals').value = JSON.stringify(spec.intervals, null, 2);
    }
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
$('inspection').addEventListener('submit', event => {
  event.preventDefault();
  const report = message => {$('inspection-error').textContent = message ?? '';};
  operate(async () => {
    report('');
    try {
      const turn = await request(current() + '/inspect', inspectionInput());
      $('inspection-plan').hidden = true;
      draw(turn.workspace);
    } catch (error) { draw(await request(current())); throw error; }
  }, report);
});
$('queue').addEventListener('submit', event => {
  event.preventDefault();
  const form = event.target.elements;
  command('/queue', {item:form.namedItem('item').value,priority:Number(form.priority.value),deadline:form.deadline.valueAsNumber || null},
      () => { form.deadline.value = ''; });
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
