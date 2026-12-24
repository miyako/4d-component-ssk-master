// Shows what .github/workflows/site.yml is doing, from GitHub's public API.
// No account or token is involved, so this page can only read.
const RUNS = 'https://api.github.com/repos/miyako/4d-component-ssk-master/actions/workflows/site.yml/runs?branch=main&per_page=5';
const POLL = 30_000; // GitHub allows 60 requests an hour without an account
const SEEN = 'ssk-master-downloaded';

const $ = (id) => document.getElementById(id);
const { base } = document.body.dataset;
const say = JSON.parse(document.body.dataset.text);
let version = document.body.dataset.version;
let timer;

const storage = {
  get() { try { return localStorage.getItem(SEEN); } catch { return null; } },
  set(value) { try { localStorage.setItem(SEEN, value); } catch { /* private window */ } },
};

const local = (iso, timeStyle = 'short') => new Date(iso).toLocaleString('ja-JP', { dateStyle: 'long', timeStyle });

function message(text, kind = '') {
  $('message').textContent = text;
  $('message').dataset.kind = kind;
}

async function getJson(url) {
  const response = await fetch(url, { cache: 'no-store' });
  if (!response.ok) throw Object.assign(new Error(url), { status: response.status });
  return response.json();
}

/** Load status.json and show it; true if it is newer than what the page showed. */
async function refresh() {
  const status = await getJson(`${base}data/status.json?t=${Date.now()}`);
  $('updated').dateTime = status.updated;
  $('updated').textContent = local(status.updated);
  $('size').textContent = `${(status.bundle.size / 1e6).toFixed(1)} MB`;
  $('download').href = `${base}data/${status.bundle.file}`;
  for (const f of status.files) {
    const cell = document.querySelector(`[data-file="${f.file}"]`);
    if (cell) cell.textContent = f.records.toLocaleString('en');
  }
  const changed = status.version !== version;
  version = status.version;
  return changed;
}

/** Which of the four steps is running: 0 look, 1 build, 2 test, 3 publish. */
export function stage(jobs) {
  const job = (name) => jobs.find((j) => j.name === name);
  const begun = (j) => j && j.status !== 'queued' && j.status !== 'waiting' && j.conclusion !== 'skipped';
  const done = (j) => j?.conclusion === 'success';
  if (begun(job('publish')) || begun(job('page')) || done(job('test'))) return 3;
  if (begun(job('test')) || done(job('prepare'))) return 2;
  const looked = job('prepare')?.steps?.find((s) => s.name === 'look for new files');
  return looked?.conclusion === 'success' ? 1 : 0;
}

function showSteps(current) {
  $('steps').hidden = current === null;
  [...$('steps').children].forEach((li, i) => {
    li.className = current === null || i > current ? '' : i < current ? 'done' : 'now';
    if (i === current) li.setAttribute('aria-current', 'step');
    else li.removeAttribute('aria-current');
  });
}

function idle(changed, checked, failed) {
  showSteps(null);
  const had = storage.get();
  if (changed) message(say.fresh, 'new');
  else if (failed) message(say.failed, 'note');
  else message(checked ? say.latestAt.replace('{time}', local(checked)) : say.latest, 'good');
  if (had && !changed) $('message').append(` ${had === version ? say.have : say.newer}`);
}

/** Look at the published data and at the workflow; keep following a run that is under way. */
async function check(followed = false) {
  clearTimeout(timer);
  let changed;
  try {
    changed = await refresh();
  } catch {
    // While following a run, one lost connection is no reason to stop.
    if (followed) timer = setTimeout(() => check(true), POLL);
    message(say.offline, 'note');
    return;
  }
  // When this page last asked, not when the workflow last ran (the message says that).
  // With seconds, so that a second click in the same minute shows too.
  $('checked').textContent = local(Date.now(), 'medium');
  try {
    const runs = (await getJson(RUNS)).workflow_runs;
    const good = runs.find((r) => r.conclusion === 'success');
    const active = runs.find((r) => r.status !== 'completed');
    if (active && !changed) {
      const now = stage((await getJson(active.jobs_url)).jobs);
      showSteps(now);
      message(now ? say.building : say.running, 'busy');
      timer = setTimeout(() => check(true), POLL);
      return;
    }
    const last = runs.find((r) => r.status === 'completed' && r.conclusion !== 'cancelled');
    idle(changed, good?.updated_at, last && last.conclusion !== 'success');
  } catch {
    showSteps(null);
    message(changed ? say.fresh : say.busy, changed ? 'new' : 'note');
    if (followed) timer = setTimeout(() => check(true), 4 * POLL);
  }
}

$('check').addEventListener('click', async () => {
  const button = $('check');
  if (button.getAttribute('aria-disabled') === 'true') return;
  button.setAttribute('aria-disabled', 'true');
  message(say.checking, 'busy');
  // Long enough to be seen, so that the answer is clearly an answer to the click.
  await Promise.all([check(), new Promise((r) => setTimeout(r, 700))]);
  button.removeAttribute('aria-disabled');
});

$('download').addEventListener('click', async (event) => {
  // The page may have been open for days: ask for the newest file name first.
  event.preventDefault();
  try { await refresh(); } catch { /* use the link as it is */ }
  const link = document.createElement('a');
  link.href = $('download').href;
  link.download = '';
  link.click();
  storage.set(version);
  if ($('steps').hidden) message(say.started, 'good');
});

$('updated').textContent = local($('updated').dateTime);
check();
