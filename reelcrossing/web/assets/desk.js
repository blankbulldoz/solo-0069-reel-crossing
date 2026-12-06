import {$} from './dom.js';
import {request} from './net.js';
import {drives, reels, staging} from './media.js';
import {candidatePanel, queue} from './recalls.js';
import {bindTrial, openTrial, renderTrial} from './whatif.js';
import {journal} from './journal.js';

let workspace;
let busy = false;
let lastOffer = null;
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
  $('trial').hidden = true;
  drives(view, command);
  reels(view, command);
  staging(view.staging);
  queue(view, preview, command);
  journal(view.journal);
  bindTrial(view, submitTrial);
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
    lastOffer = offer;
    candidatePanel(offer, drive => command(base + '/assign',{drive,revision:offer.revision}),
        () => openTrial(workspace, offer));
  });
}

async function submitTrial(offer, payload) {
  await operate(async () => {
    const path = `/recalls/${offer.recall}/trial`;
    const response = await request(current() + path, payload);
    renderTrial(response, response.revision !== offer.revision);
    lastOffer = await request(current() + `/recalls/${offer.recall}/offers`);
  });
}

function sample() {
  return operate(async () => {
    const result = await request('/runs', await request('/sample'));
    await refreshIndex(result.id);
  });
}

function trialSample() {
  return operate(async () => {
    const result = await request('/runs', await request('/sample/trial'));
    await refreshIndex(result.id);
  });
}

$('runs').addEventListener('change', event => operate(async () => {
  draw(event.target.value ? await request(`/runs/${event.target.value}`) : null);
}));
$('sample').addEventListener('click', sample);
$('trial-sample').addEventListener('click', trialSample);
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
