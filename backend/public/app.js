'use strict';
const $ = (s) => document.querySelector(s);
let token,
  current,
  timer,
  reportData,
  engineConfig = null;
// This interface is intentionally light-only.
document.documentElement.dataset.theme = 'light';
const E = (tag, text, cls) => {
  const e = document.createElement(tag);
  if (text != null) e.textContent = String(text);
  if (cls) e.className = cls;
  return e;
};
function append(parent, ...children) {
  for (const child of children) if (child) parent.append(child);
  return parent;
}
function safeLink(url, label) {
  try {
    const u = new URL(url);
    if (!['https:', 'http:'].includes(u.protocol)) throw Error();
    const a = E('a', label || url);
    a.href = u.href;
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
    return a;
  } catch {
    return E('span', label || 'Invalid link');
  }
}
function view(name) {
  document.querySelectorAll('.view').forEach((v) => (v.hidden = v.id !== name));
  document.querySelectorAll('.nav').forEach((n) => {
    n.classList.toggle('active', n.dataset.view === name);
    n.dataset.view === name ? n.setAttribute('aria-current', 'page') : n.removeAttribute('aria-current');
  });
  window.scrollTo(0, 0);
  if (name === 'history') historyList();
  if (name === 'new') {
    homeReports();
    loadRoute();
    if (typeof refreshChangeHome === 'function') refreshChangeHome();
  }
  if (name === 'method' && typeof workspaceLoad === 'function') workspaceLoad();
}
// A Python exception name is never the message: say what happened in words.
function plainWords(text) {
  const t = String(text || '');
  if (/(local engine error|Local operation failed|Local storage unavailable): \w+$/.test(t))
    return 'DeepDive hit an internal error and could not finish this step.';
  return t.replace(/\bKeyError: /g, 'a missing field ').replace(/\b[A-Z]\w*(Error|Exception): /g, '');
}
async function api(path, body) {
  const req = async () =>
    fetch(
      path,
      body === undefined
        ? {}
        : {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-Research-Token': token },
            body: JSON.stringify(body),
          },
    );
  if (body !== undefined) {
    token = (await api('/api/config')).csrf;
  }
  let r = await req(),
    data = await r.json();
  if (body !== undefined && r.status === 403 && data.code === 'stale_token') {
    token = (await api('/api/config')).csrf;
    r = await req();
    data = await r.json();
  }
  if (!r.ok) throw Error(plainWords(data.error || 'Request failed'));
  return data;
}
document.addEventListener('click', (e) => {
  const b = e.target.closest('[data-view]');
  if (b) view(b.dataset.view);
});
$('.brand').onclick = (e) => {
  e.preventDefault();
  view('new');
};
function pipelineValue() {
  return document.querySelector('input[name="kind"]:checked')?.value || 'competitor';
}
function setPipeline(kind) {
  const radio = document.querySelector('input[name="kind"][value="' + kind + '"]');
  if (radio) radio.checked = true;
  showPipeline();
}
function showPipeline() {
  const kind = pipelineValue();
  $('#company-label').textContent = kind === 'competitor' ? 'Company' : 'Company, market or technical topic';
  $('#company').placeholder = kind === 'technical' ? 'e.g. macOS on-device speech engines' : 'e.g. Arcfront';
}
function buttonDd(t, fn) {
  const b = E('button', t, 'sample');
  b.type = 'button';
  b.onclick = fn;
  return b;
}
$('#dd-message').oninput = () => {
  $('#usage').checked = false;
  $('#dd-char').textContent = $('#dd-message').value.length.toLocaleString('en-US') + ' / 5,000 characters';
};
$('#pipeline').onchange = () => {
  $('#usage').checked = false;
  showPipeline();
};
['dd-search', 'dd-free', 'company', 'website', 'market', 'source-urls', 'research-request-cap'].forEach((id) =>
  $('#' + id).addEventListener('input', () => {
    $('#usage').checked = false;
  }),
);
['dd-search', 'research-request-cap', 'dd-free'].forEach((id) => $('#' + id).addEventListener('input', showRoute));

let providerSettings = null;
// The providers a run would use, in order, named as the person knows them.
function routeNames(s) {
  return (s?.providers || []).filter((p) => p.enabled && p.key_present).map((p) => p.label);
}
function searchName(s) {
  if (s?.tavily) return 'Tavily';
  return (s?.providers || []).find((p) => p.enabled && p.key_present && p.search)?.label;
}
function consentWords(s, calls, searches) {
  const names = routeNames(s);
  const search = searchName(s);
  const shared = [...names, ...(s?.tavily ? ['Tavily'] : [])];
  return (
    'I approve up to ' +
    calls +
    ' AI calls and ' +
    searches +
    ' web searches, and sharing my public research brief and public source excerpts with ' +
    (shared.join(', ') || 'no paid provider') +
    (s?.use_free ? ' and free OpenCode models, some of which may use it to improve their models' : '') +
    '.' +
    (search ? '' : ' No web search is available, so only the official website and the pages I list are read.')
  );
}
function providerStep(position, name, model) {
  return append(E('li'), E('span', position, 'step-number'), E('strong', name), model ? E('code', model) : null);
}
function showRoute() {
  const s = providerSettings;
  if (!s) return;
  const ready = routeNames(s).length > 0 || !!s.use_free;
  $('#run-panel').hidden = !ready;
  $('#setup-sheet').hidden = ready;
  // A disabled submit button also stops the Return key from submitting the form.
  $('#research-submit').disabled = !ready;
  $('#data-use').hidden = !s.use_free;
  if (!ready) return renderSetup(s);
  const steps = [
    ...(s.use_free ? [['Free OpenCode models', 'writing only']] : []),
    ...s.providers.filter((p) => p.enabled && p.key_present).map((p) => [p.label, p.model]),
  ];
  const list = E('ol', null, 'route-list');
  steps.forEach(([name, model], i) => list.append(providerStep(i + 1, name, model)));
  const facts = E('dl', null, 'run-facts');
  const fact = (k, v) => facts.append(append(E('div'), E('dt', k), E('dd', v)));
  fact('Web search', searchName(s) || 'None');
  fact(
    'Limits',
    'Up to ' +
      $('#research-request-cap').value +
      ' AI calls, ' +
      $('#dd-search').value +
      ' searches' +
      (s.use_free ? ', ' + $('#dd-free').value + ' free attempts' : ''),
  );
  $('#run-route').replaceChildren(
    list,
    facts,
    buttonDd('Change providers or order', () => openTab('providers')),
  );
  $('#consent-text').textContent = consentWords(s, $('#research-request-cap').value, $('#dd-search').value);
}
const TEST_NEXT =
  'Check the key on the provider’s page, save it again in Settings, then quit and reopen DeepDive and test once more.';
// The engine's other reasons carry their own next step. A rejected key is the one that needs ours.
const testWords = (r) => (!r.ok && /rejected this key/.test(r.reason) ? r.reason + ' ' + TEST_NEXT : r.reason);
// First run: no provider can be used yet, so the run sheet gives the steps to get one.
function renderSetup(s) {
  const box = $('#setup-sheet');
  // Providers that need only their own key are listed, and preselected, first.
  const oneKey = (p) => !!(p.search || s.tavily);
  const providers = [...s.providers].sort((a, b) => oneKey(b) - oneKey(a));
  const chosen = box.querySelector('input:checked')?.value || providers[0]?.id;
  box.replaceChildren(E('h2', 'Set up a provider'), E('p', 'DeepDive needs an AI provider key before it can run.'));
  if (s.providers.some((p) => p.key_present))
    box.append(
      append(
        E('p', 'A key is saved, but that provider is switched off. ', 'notice'),
        buttonDd('Turn it on in Providers', () => openTab('providers')),
      ),
    );
  const steps = E('ol', null, 'setup-steps');
  const step = (title, ...nodes) => {
    const li = append(E('li'), E('h3', title), ...nodes);
    steps.append(li);
  };
  const choices = E('fieldset', null, 'setup-choices');
  choices.append(E('legend', 'Provider'));
  for (const p of providers) {
    const radio = E('input');
    radio.type = 'radio';
    radio.name = 'setup-provider';
    radio.value = p.id;
    radio.checked = p.id === chosen;
    const label = append(
      E('label'),
      radio,
      append(
        E('span'),
        E('strong', p.label),
        E(
          'span',
          p.search
            ? 'One key. Can search the web itself.'
            : s.tavily
              ? 'One key. Your saved Tavily key does the web search.'
              : 'Two keys to search the web: this one and a Tavily key.',
          'meta',
        ),
      ),
    );
    const page = safeLink(p.key_url, 'Get a key');
    page.setAttribute('aria-label', 'Get a key from ' + p.label);
    choices.append(append(E('div'), label, page));
  }
  step('Choose a provider and get a key', choices);
  const native = !!window.webkit?.messageHandlers?.native;
  const settings = E('a', 'Open Settings', 'primary');
  settings.href = '/settings';
  step(
    'Save the key in Settings',
    E(
      'p',
      (native ? '' : 'Open Settings from the DeepDive menu. ') +
        'Keys are typed only in that window, never on this page. A Tavily key, when saved, does the web search.',
    ),
    native ? settings : null,
    s.tavily ? null : safeLink('https://app.tavily.com/', 'Get a Tavily key'),
  );
  step(
    'Reopen DeepDive',
    E('p', 'A saved key is read when DeepDive starts. Settings has a Reopen DeepDive now button.'),
  );
  const result = E('p', '', 'test-result');
  result.setAttribute('role', 'status');
  const test = E('button', 'Test key', 'secondary');
  test.type = 'button';
  test.onclick = async () => {
    const id = box.querySelector('input:checked')?.value;
    test.disabled = true;
    result.textContent = 'Testing without spending tokens…';
    try {
      const r = await api('/api/providers/test', { id });
      result.textContent = testWords(r);
      result.className = 'test-result ' + (r.ok ? '' : 'error-text');
      if (r.ok) await loadRoute();
    } catch (e) {
      result.textContent = e.message;
      result.className = 'test-result error-text';
    } finally {
      test.disabled = false;
    }
  };
  step('Test it', test, result);
  box.append(steps);
}
async function loadRoute() {
  providerSettings = await api('/api/providers');
  showRoute();
}
$('#research').onsubmit = async (e) => {
  e.preventDefault();
  $('#form-message').textContent = '';
  const b = $('#research-submit');
  if (b.disabled) return;
  b.disabled = true;
  try {
    const brief = $('#dd-message').value.trim();
    if (brief.length > 5000) throw Error('The brief must be 5,000 characters or fewer.');
    const j = await api('/api/runs', {
      kind: pipelineValue(),
      provider: 'deepdive',
      company: $('#company').value,
      website: $('#website').value,
      market: $('#market').value,
      research_brief: brief,
      consent: $('#usage').checked,
      call_cap: Number($('#research-request-cap').value),
      search_cap: Number($('#dd-search').value),
      free_cap: Number($('#dd-free').value),
      source_urls: $('#source-urls')
        .value.split('\n')
        .map((x) => x.trim())
        .filter(Boolean),
    });
    openJob(j);
  } catch (e) {
    $('#form-message').textContent = e.message;
  } finally {
    b.disabled = false;
  }
};
$('#retry').onclick = () => view('new');
$('#cancel').onclick = async () => {
  if (current)
    try {
      showJob(await api('/api/runs/' + current.id + '/cancel', {}));
    } catch (e) {
      $('#job-detail').textContent = e.message;
    }
};
function openJob(j) {
  current = j;
  view('progress');
  clearInterval(timer);
  showJob(j);
  if (!['queued', 'running'].includes(j.state)) return;
  timer = setInterval(async () => {
    try {
      showJob(await api('/api/runs/' + j.id));
    } catch (e) {
      $('#job-detail').textContent = e.message;
      clearInterval(timer);
    }
  }, 1800);
}
function nextStep(j) {
  if (j.state === 'clarification')
    return 'Add the official website or the market under “Website, market, pages”, then run again.';
  if (j.state === 'cancelled') return 'Nothing more will be sent. Start another run when you are ready.';
  if (j.state === 'interrupted') return 'Start the run again. DeepDive never restarts one by itself.';
  if (j.state !== 'failed') return '';
  return /key|credit|rate limit|allowance|provider|Settings/i.test(j.detail || '')
    ? 'Test your provider in Workspace, Providers, then start the run again.'
    : 'Start the run again. If it stops the same way, test your provider in Workspace, Providers.';
}
async function showJob(j) {
  if (current && current.id !== j.id) return;
  current = j;
  fwRunProgress(j);
  $('.working').dataset.state = j.state;
  $('#job-name').textContent = j.company;
  $('#job-stage').textContent = j.stage;
  $('#job-detail').textContent = plainWords(j.detail);
  const next = nextStep(j);
  $('#job-next').textContent = next;
  $('#job-next').hidden = !next;
  const routes = Array.isArray(j.routes) ? j.routes : [];
  const last = routes[routes.length - 1];
  $('#job-model').textContent = [last?.provider, j.model, j.effort === 'low' ? 'Light' : j.effort]
    .filter(Boolean)
    .join(' · ');
  const log = $('#job-log');
  log.replaceChildren(
    ...routes.slice(-6).map((r) => E('li', [r.provider, r.model, r.purpose, r.state].filter(Boolean).join(' · '))),
  );
  $('#job-log-title').hidden = !routes.length;
  const live = ['queued', 'running'].includes(j.state);
  $('#cancel').hidden = !live;
  $('#retry').hidden = live;
  if (!live) {
    clearInterval(timer);
    if (j.state === 'ready') {
      try {
        {
          const d = await api('/api/runs/' + j.id + '/dossier.json');
          if (j.kind && j.kind !== 'competitor' && typeof renderSpecial === 'function') renderSpecial(d, j);
          else render(d, j.id);
          unreadPages(j);
        }
      } catch (e) {
        $('#job-detail').textContent = e.message;
      }
    }
  }
}
// Pages a run found but could not read, with the reason, so a thin report can be explained.
function unreadPages(j) {
  const rows = Array.isArray(j.unread_pages) ? j.unread_pages : [];
  if (!rows.length) return;
  const box = E('details', null, 'ws-details');
  box.id = 'unread-pages';
  box.append(
    E('summary', rows.length + (rows.length === 1 ? ' search result was' : ' search results were') + ' not read'),
    E(
      'p',
      'These pages were not opened, so no fact is matched to them. Their search summaries were leads only.',
      'meta',
    ),
  );
  for (const r of rows)
    box.append(
      append(
        E('p'),
        /^https:/.test(r.url) ? safeLink(r.url, (r.id ? r.id + ' · ' : '') + r.url) : E('span', r.url),
        E('span', ' · ' + r.reason, 'meta'),
      ),
    );
  $('#report-body').append(box);
}
const KIND_NAMES = {
  competitor: 'Company',
  lead_magnets: 'Lead magnets',
  market_sizing: 'Market size',
  technical: 'Technical',
  verification: 'Claim check',
  strategy: 'Strategy',
};
const STATE_NAMES = {
  queued: 'Queued',
  running: 'Running',
  failed: 'Stopped by a failure',
  cancelled: 'Stopped by you',
  clarification: 'Needs more detail',
  interrupted: 'Interrupted',
};
// Asks in the row itself: the app's web view may not show a browser dialog.
function deletable(row, j, removed) {
  const open = row.querySelector('button');
  const del = E('button', 'Delete', 'sample row-delete');
  del.type = 'button';
  del.setAttribute('aria-label', 'Delete the ' + (j.state === 'ready' ? 'report' : 'run') + ' on ' + j.company);
  const ask = E('div', null, 'row-confirm');
  ask.setAttribute('role', 'group');
  ask.hidden = true;
  const question = E(
    'p',
    'Delete the ' + (j.state === 'ready' ? 'report' : 'run') + ' on ' + j.company + '? This cannot be undone.',
  );
  question.id = 'confirm-' + j.id;
  ask.setAttribute('aria-labelledby', question.id);
  const yes = E('button', j.state === 'ready' ? 'Delete report' : 'Delete run', 'secondary danger'),
    keep = E('button', 'Keep', 'secondary'),
    error = E('p', null, 'error-text');
  yes.type = keep.type = 'button';
  error.setAttribute('role', 'alert');
  append(ask, question, yes, keep, error);
  const show = (asking) => {
    ask.hidden = !asking;
    open.hidden = del.hidden = asking;
    error.textContent = '';
    (asking ? keep : del).focus();
  };
  del.onclick = () => show(true);
  keep.onclick = () => show(false);
  ask.onkeydown = (e) => {
    if (e.key === 'Escape') show(false);
  };
  yes.onclick = async () => {
    yes.disabled = true;
    try {
      await api('/api/runs/' + j.id + '/remove', {});
      if (current?.id === j.id) current = null;
      removed();
    } catch (e) {
      error.textContent = e.message;
      yes.disabled = false;
    }
  };
  append(row, del, ask);
  return row;
}
function jobRow(j) {
  const ready = j.state === 'ready';
  const btn = E('button', ready ? 'View report' : 'View status', 'secondary');
  btn.type = 'button';
  btn.onclick = () => openJob(j);
  const partial = ready && j.report_status === 'partial';
  const state = ready ? (partial ? 'Partial evidence' : 'Ready') : STATE_NAMES[j.state] || j.stage;
  const kind = (KIND_NAMES[j.kind || 'competitor'] || j.kind) + (j.source === 'dot-research' ? ', Dot research' : '');
  return append(
    E('li', null, 'list-row'),
    E('strong', j.company),
    E('span', kind, 'row-kind'),
    E('span', new Date(j.created).toLocaleDateString(), 'row-date'),
    E('span', state, 'row-state ' + (ready && !partial ? '' : 'partial')),
    btn,
  );
}
async function homeReports() {
  const box = $('#home-reports');
  if (!box) return;
  try {
    const all = (await api('/api/runs')).filter((j) => j.state === 'ready');
    box.replaceChildren(...all.slice(0, 4).map(jobRow));
    $('#recent').hidden = !all.length;
  } catch (e) {
    box.replaceChildren(E('li', 'Saved reports could not be read. Quit and reopen DeepDive.', 'error-text'));
    $('#recent').hidden = false;
  }
}
async function historyList() {
  const list = $('#history-list');
  list.replaceChildren();
  try {
    let jobs = await api('/api/runs');
    const input = $('#report-search');
    const draw = () => {
      list.replaceChildren();
      const q = input.value.trim().toLowerCase();
      const found = jobs.filter((j) => j.company.toLowerCase().includes(q));
      $('#report-count').textContent = found.length + (found.length === 1 ? ' run' : ' runs');
      if (found.length) {
        const rows = E('ul', null, 'report-list');
        rows.append(
          ...found.map((j, i) => {
            const row = jobRow(j);
            if (['queued', 'running'].includes(j.state)) return row;
            return deletable(row, j, () => {
              jobs = jobs.filter((x) => x !== j);
              draw();
              // Focus stays where the row was.
              const next = list.querySelectorAll('.list-row')[i] || list.querySelector('.list-row:last-child');
              (next?.querySelector('button') || input).focus();
            });
          }),
        );
        list.append(rows);
      } else
        list.append(
          E(
            'p',
            jobs.length
              ? 'No report matches that search. Clear it to see every run.'
              : 'No reports yet. Start your first one from Research.',
            'empty',
          ),
        );
    };
    input.oninput = draw;
    draw();
  } catch (e) {
    list.append(E('p', e.message + ' Quit and reopen DeepDive, then try again.', 'error-text'));
  }
}
function fwSourceLocator(r) {
  if (!r) return '';
  const loc = r.locator || r.page_locator || '';
  if (loc && typeof loc === 'string') return loc;
  try {
    const pg = new URL(r.citation_url || r.url).hash.match(/^#page=(\d{1,5})$/);
    return pg ? 'p. ' + pg[1] : '';
  } catch {
    return '';
  }
}
function fwRef(id, r, prefix = 'source-') {
  const at = fwSourceLocator(r),
    a = E('a', String(id) + (at && at.length <= 24 ? ' · ' + at : ''), 'citation');
  a.href = '#' + prefix + id;
  a.title = [r?.title || r?.publisher || id, at].filter(Boolean).join(' · ');
  a.setAttribute('aria-label', 'Read source ' + id + (at ? ' at ' + at : ''));
  return a;
}
// Only a quotation that code found on the cited page is highlighted. Reports without that record are not.
function fwQuote(fact) {
  if (!fact?.quote || fact.state === 'unknown') return null;
  const checked = fact.check === 'quotation';
  const box = E('span', null, 'quote');
  box.append(
    E('span', checked ? 'Found on the cited page' : 'Quoted from the source, not checked', 'quote-label'),
    E(checked ? 'mark' : 'span', '“' + fact.quote + '”'),
  );
  return box;
}
function fwOriginal(fact) {
  const id = (fact.evidence_ids || [])[0];
  const source = (reportData?.evidence || []).find((r) => r.id === id);
  return source ? safeLink(source.citation_url || source.url, 'Open the source page') : null;
}
// A year founded is its own period: do not print it twice.
function hasPeriod(fact) {
  return !!fact.period && !String(fact.value).includes(fact.period);
}
function sentence(text) {
  const t = String(text || '').replaceAll('_', ' ');
  return t.charAt(0).toUpperCase() + t.slice(1).toLowerCase();
}
function cites(item) {
  const box = E('span');
  const index = new Map((reportData?.evidence || []).map((r) => [r.id, r]));
  for (const id of item.evidence_ids || []) box.append(fwRef(id, index.get(id)));
  return box;
}
function heading(parent, title, id) {
  const s = E('section');
  s.id = id;
  s.append(E('h2', title));
  parent.append(s);
  return s;
}
const fields = ['website', 'linkedin', 'founder_bio', 'established', 'headcount', 'users_reach', 'revenue', 'funding'];
// Data visualisations derive from the dossier only; no estimated financial graph.
const NS = 'http://www.w3.org/2000/svg';
function S(tag, attrs = {}, text) {
  const n = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v));
  if (text != null) n.textContent = text;
  return n;
}
function svg(w, h, label) {
  return S('svg', {
    viewBox: '0 0 ' + w + ' ' + h,
    width: w,
    height: h,
    role: 'img',
    'aria-label': label,
    preserveAspectRatio: 'xMidYMid meet',
  });
}
// Colour comes from the stylesheet, where each class also differs by outline so charts read without it.
function rect(x, y, width, height, cls) {
  return S('rect', { x, y, width, height, class: cls });
}
function txt(x, y, t, anchor = 'start') {
  return S('text', { x, y, 'font-size': 13, 'text-anchor': anchor, class: 'chart-text' }, String(t));
}
function poly(points, cls) {
  return S('polygon', { points: points.map((p) => p.join(',')).join(' '), class: cls });
}
// Length is scaled directly to measured counts.
function chartBar(g, x, y, w, h, cls) {
  if (!Number.isFinite(w) || w <= 0) return;
  g.append(rect(x, y, w, h, cls));
}
function svgTitle(mark, label) {
  mark.append(S('title', {}, label));
  return mark;
}
function figure(title, sub, cls = '') {
  const f = E('figure', null, 'viz-card ' + cls);
  f.append(E('h3', title), E('p', sub, 'viz-sub'));
  return f;
}
const stateName = { verified: 'Matched to source', estimated: 'Estimate', unknown: 'Unknown' };
// Reports saved before quotations were compared with the captured page never had that check.
function factState(f) {
  return f?.state === 'verified' && !f.check ? 'Cited, not checked' : stateName[f?.state] || f?.state || 'Unknown';
}
function verifiedLabel(cs) {
  return cs.some((c) => fields.some((k) => c.facts[k]?.state === 'verified' && !c.facts[k].check))
    ? 'Cited, not checked'
    : 'Matched to source';
}
function coverCounts(c) {
  const states = fields.map((f) => c.facts[f]?.state || 'unknown');
  return {
    verified: states.filter((s) => s === 'verified').length,
    estimated: states.filter((s) => s === 'estimated').length,
    unknown: states.filter((s) => s === 'unknown').length,
  };
}
function legend(items) {
  const row = E('div', null, 'chart-legend');
  for (const [label, cls] of items)
    row.append(append(E('span', null, 'legend-item'), E('span', null, 'swatch ' + cls), E('span', label)));
  return row;
}
function coverageChart(d) {
  const cs = [d.target, ...d.peers],
    f = figure('Company facts, mapped', 'Eight facts per company, coloured by evidence state. Not financial amounts.');
  const chart = E('div', null, 'viz-chart'),
    toggle = E('div', null, 'viz-toggle'),
    b1 = E('button', 'Dots'),
    b2 = E('button', 'Stacks');
  toggle.setAttribute('role', 'group');
  toggle.setAttribute('aria-label', 'Fact coverage presentation');
  toggle.append(b1, b2);
  f.append(
    toggle,
    chart,
    legend([
      [verifiedLabel(cs), 'verified'],
      ['Estimated', 'estimated'],
      ['Unknown', 'unknown'],
    ]),
  );
  function dots() {
    chart.replaceChildren();
    const rows = E('div', null, 'dot-chart');
    for (const c of cs) {
      const counts = coverCounts(c);
      const track = E('div', null, 'dot-track');
      track.setAttribute(
        'aria-label',
        c.name +
          ': ' +
          counts.verified +
          ' ' +
          verifiedLabel([c]).toLowerCase() +
          ', ' +
          counts.estimated +
          ' estimates, ' +
          counts.unknown +
          ' unknown facts',
      );
      for (const field of fields) {
        const state = c.facts[field]?.state || 'unknown';
        const mark = E('span', null, 'dot-cell ' + state);
        mark.title = field.replaceAll('_', ' ') + ': ' + factState(c.facts[field]);
        track.append(mark);
      }
      rows.append(
        append(
          E('div', null, 'dot-row'),
          E('strong', c.name),
          track,
          E('span', counts.verified + counts.estimated + '/8', 'dot-value'),
        ),
      );
    }
    chart.append(rows);
  }
  function stacks() {
    chart.replaceChildren();
    const w = Math.max(330, cs.length * 62 + 20),
      g = svg(
        w,
        182,
        'Stacked evidence fields, ' +
          cs
            .map((c) => {
              const n = coverCounts(c);
              return (
                c.name +
                ' ' +
                n.verified +
                ' ' +
                verifiedLabel([c]).toLowerCase() +
                ', ' +
                n.estimated +
                ' estimated, ' +
                n.unknown +
                ' unknown'
              );
            })
            .join('; '),
      );
    const fill = { verified: 'mark-solid', estimated: 'mark-part', unknown: 'mark-open' };
    cs.forEach((c, i) => {
      const n = coverCounts(c),
        x = ((i + 0.5) * (w - 20)) / cs.length + 10 - 15,
        stack = [
          ...Array(n.unknown).fill('unknown'),
          ...Array(n.estimated).fill('estimated'),
          ...Array(n.verified).fill('verified'),
        ];
      let y = 149;
      for (const state of stack) {
        const mark = rect(x, y - 13, 30, 11, fill[state]);
        svgTitle(mark, c.name + ': ' + (state === 'verified' ? verifiedLabel([c]) : stateName[state]) + ' fact');
        g.append(mark);
        y -= 14;
      }
      g.append(txt(x + 15, 25, n.verified + n.estimated + '/8', 'middle'), txt(x + 15, 172, String(i + 1), 'middle'));
    });
    chart.append(g);
    const names = E('div', null, 'chart-legend');
    cs.forEach((c, i) => names.append(E('span', i + 1 + '. ' + c.name)));
    chart.append(names);
  }
  const show = (mode) => {
    b1.setAttribute('aria-pressed', String(mode === 'dots'));
    b2.setAttribute('aria-pressed', String(mode === 'stacks'));
    mode === 'dots' ? dots() : stacks();
  };
  b1.onclick = () => show('dots');
  b2.onclick = () => show('stacks');
  show('stacks');
  f.append(
    E(
      'p',
      'Height is fixed at eight fact positions; coloured layers are the cited or estimated items. An unknown is not zero.',
      'viz-note',
    ),
  );
  return f;
}
function fitChart(d) {
  const peers = d.peers.filter((p) => p.fit),
    f = figure('Competitive overlap', 'Buyer, offering and market relevance (0–2). Not market share.');
  if (!peers.length) {
    f.append(E('p', 'No competitor has an overlap score.', 'viz-note'));
    return f;
  }
  const sel = E('select');
  sel.setAttribute('aria-label', 'Select competitor for overlap chart');
  peers.forEach((p, i) => {
    const o = E('option', p.name);
    o.value = i;
    sel.append(o);
  });
  const chart = E('div', null, 'viz-chart');
  f.append(sel, chart);
  const keys = ['buyer', 'offering', 'market'],
    labels = ['Buyer', 'Offering', 'Market'],
    cx = 170,
    cy = 110,
    R = 79;
  const vertex = (i, r) => [cx + Math.sin((i * 2 * Math.PI) / 3) * R * r, cy - Math.cos((i * 2 * Math.PI) / 3) * R * r];
  const render = () => {
    const peer = peers[Number(sel.value) || 0];
    chart.replaceChildren();
    const g = svg(
      340,
      196,
      peer.name + ' relevance: ' + keys.map((k) => k + ' ' + peer.fit[k] + ' out of 2').join(', '),
    );
    [0.25, 0.5, 0.75, 1].forEach((r) =>
      g.append(
        poly(
          keys.map((_, i) => vertex(i, r)),
          'chart-grid',
        ),
      ),
    );
    keys.forEach((k, i) => {
      const p = vertex(i, 1);
      g.append(S('line', { x1: cx, y1: cy, x2: p[0], y2: p[1], class: 'chart-grid' }));
      const q = vertex(i, 1.24);
      g.append(txt(q[0], q[1] + (i === 0 ? 0 : 13), labels[i], 'middle'));
    });
    for (const p of peers) {
      if (p === peer) continue;
      g.append(
        poly(
          keys.map((k, i) => vertex(i, Number(p.fit[k] || 0) / 2)),
          'chart-other',
        ),
      );
    }
    const points = keys.map((k, i) => vertex(i, Number(peer.fit[k] || 0) / 2));
    g.append(poly(points, 'chart-pick'));
    points.forEach((p, i) =>
      g.append(
        svgTitle(
          S('circle', { cx: p[0], cy: p[1], r: 4, class: 'mark-solid' }),
          labels[i] + ': ' + peer.fit[keys[i]] + '/2',
        ),
      ),
    );
    chart.append(
      g,
      E('p', '0–2 per dimension. The selected peer is the solid outline, others are dashed.', 'viz-note'),
    );
    const read = E('div', null, 'fit-readout');
    keys.forEach((k, i) => read.append(append(E('div'), E('strong', peer.fit[k] + '/2'), E('span', labels[i]))));
    chart.append(read, cites(peer.fit));
  };
  sel.onchange = render;
  render();
  return f;
}
function dateChart(d) {
  const f = figure(
    '90-day publication landscape',
    'Dated publications only, including editorial alternatives. Empty cells mean no item captured, not no activity.',
    'full',
  );
  const sel = E('select');
  sel.setAttribute('aria-label', 'Filter captured publications by peer');
  const all = E('option', 'All competitors');
  all.value = 'all';
  sel.append(all);
  d.peers.forEach((p, i) => {
    const o = E('option', p.name);
    o.value = i;
    sel.append(o);
  });
  const controls = E('div', null, 'heat-controls'),
    lab = E('label', 'Company');
  lab.append(sel);
  const group = E('div', null, 'viz-toggle'),
    b1 = E('button', 'Calendar'),
    b2 = E('button', 'Weeks');
  group.setAttribute('role', 'group');
  group.setAttribute('aria-label', 'Publication timeline presentation');
  group.append(b1, b2);
  controls.append(lab, group);
  f.append(controls);
  const chart = E('div', null, 'viz-chart'),
    tot = E('div', null, 'heat-total');
  f.append(tot, chart, E('p', 'Calendar shading: 0, 1, 2, 3 or 4+ captured publications on a day.', 'viz-note'));
  const end = new Date(d.scope.as_of + 'T00:00:00Z'),
    days = Math.max(1, Math.min(366, Number(d.scope.window_days) || 90)),
    start = new Date(end.getTime() - (days - 1) * 86400000),
    dates = Array.from({ length: days }, (_, i) => new Date(start.getTime() + i * 86400000).toISOString().slice(0, 10)),
    weeks = Math.ceil(days / 7);
  const datesMap = new Map(dates.map((a, i) => [a, i]));
  let mode = '3d';
  function data() {
    const selected = sel.value === 'all' ? d.peers : [d.peers[Number(sel.value)]].filter(Boolean),
      n = Array(days).fill(0);
    for (const p of selected)
      for (const x of p.social_posts || []) {
        const idx = datesMap.get(x.published_on);
        if (idx !== undefined) n[idx]++;
      }
    return n;
  }
  function render() {
    const n = data(),
      sum = n.reduce((a, b) => a + b, 0),
      counts = Array.from({ length: weeks }, (_, i) => n.slice(i * 7, i * 7 + 7).reduce((a, b) => a + b, 0));
    tot.replaceChildren(E('strong', sum), E('span', 'captured publications · ' + dates[0] + ' to ' + dates.at(-1)));
    b1.setAttribute('aria-pressed', String(mode === 'calendar'));
    b2.setAttribute('aria-pressed', String(mode === '3d'));
    chart.replaceChildren();
    if (mode === 'calendar') {
      const w = Math.max(290, weeks * 21 + 44),
        h = 184,
        g = svg(w, h, 'Publication day counts for ' + sel.selectedOptions[0].textContent + '. ' + sum + ' recorded.');
      for (let i = 0; i < days; i++) {
        const x = 14 + Math.floor(i / 7) * 21,
          y = 27 + (i % 7) * 19,
          value = n[i],
          mark = rect(x, y, 16, 16, 'level-' + Math.min(4, value));
        g.append(svgTitle(mark, dates[i] + ': ' + value + ' captured items'));
      }
      for (let i = 0; i < weeks; i += Math.max(1, Math.ceil(weeks / 4))) {
        g.append(txt(14 + i * 21, 16, dates[i * 7].slice(5)));
      }
      g.append(txt(14, 178, 'None to 4 or more'));
      for (let i = 0; i < 5; i++) g.append(rect(w - 106 + i * 19, 164, 14, 14, 'level-' + i));
      chart.append(g);
    } else {
      const step = Math.max(28, 300 / weeks),
        w = Math.max(338, weeks * step + 20),
        g = svg(
          w,
          172,
          'Captured weekly publications: ' + counts.map((v, i) => 'week ' + (i + 1) + ': ' + v).join(', '),
        ),
        max = Math.max(1, ...counts);
      counts.forEach((v, i) => {
        const x = 12 + i * step,
          y = 129,
          h = v ? Math.max(7, (88 * v) / max) : 0;
        g.append(S('line', { x1: x, y1: y, x2: x + 20, y2: y, class: 'chart-grid' }));
        if (v)
          g.append(
            svgTitle(rect(x, y - h, 20, h, 'mark-solid'), 'Week beginning ' + dates[i * 7] + ': ' + v + ' captured'),
          );
        g.append(txt(x + 10, y - h - 6, v, 'middle'));
        if (i % Math.max(1, Math.ceil(weeks / 4)) === 0) g.append(txt(x, 152, dates[i * 7].slice(5)));
      });
      chart.append(g);
    }
    const values = E('details');
    values.append(E('summary', 'Weekly values'));
    const row = E('div', null, 'chart-legend');
    counts.forEach((v, i) => row.append(E('span', dates[i * 7].slice(5) + ': ' + v)));
    values.append(row);
    chart.append(values);
  }
  b1.onclick = () => {
    mode = 'calendar';
    render();
  };
  b2.onclick = () => {
    mode = '3d';
    render();
  };
  sel.onchange = render;
  render();
  return f;
}
function evidenceChart(d) {
  const f = figure(
    'Evidence by source type',
    'Exact counts of the sources. Several records can cover the same company or material.',
  );
  const counts = {};
  d.evidence.forEach((e) => (counts[e.kind] = (counts[e.kind] || 0) + 1));
  const rows = Object.entries(counts).sort((a, b) => b[1] - a[1]),
    n = d.evidence.length || 1,
    max = Math.max(1, ...rows.map((x) => x[1]));
  const g = svg(340, rows.length * 32 + 8, 'Evidence counts: ' + rows.map((x) => x[0] + ' ' + x[1]).join(', '));
  rows.forEach(([k, v], i) => {
    let y = i * 32 + 4;
    const name = k.replaceAll('_', ' ');
    g.append(txt(2, y + 17, name));
    const mark = S('g');
    chartBar(mark, 160, y + 5, (140 * v) / max, 16, 'mark-solid');
    g.append(svgTitle(mark, name + ': ' + v), txt(336, y + 17, v, 'end'));
  });
  f.append(
    g,
    E('p', d.evidence.length + ' source records · not a count of unique websites or verified outcomes.', 'viz-note'),
  );
  return f;
}
function publicationBars(d) {
  const f = figure(
    'Peer content coverage',
    'Captured publications and verified video listings; no engagement or performance inference.',
  );
  const m = Math.max(1, ...d.peers.flatMap((p) => [p.social_posts?.length || 0, p.actual_videos?.length || 0]));
  const row = E('div', null, 'sample-counts');
  for (const p of d.peers) {
    const n = p.social_posts?.length || 0,
      v = p.actual_videos?.length || 0;
    let g = svg(280, 34, p.name + ' ' + n + ' captured publications, ' + v + ' video listings');
    chartBar(g, 1, 3, (230 * n) / m, 11, 'mark-solid');
    chartBar(g, 1, 19, (230 * v) / m, 11, 'mark-part');
    g.append(txt(276, 13, n, 'end'), txt(276, 30, v, 'end'));
    row.append(append(E('div', null, 'sample-count-row'), E('strong', p.name), g));
  }
  f.append(
    row,
    legend([
      ['Captured publications', 'publications'],
      ['Video listings', 'video-listing'],
    ]),
  );
  return f;
}
const STAGES = { TOFU: 'Awareness', MOFU: 'Evaluation', BOFU: 'Decision' };
const stageName = (s) => STAGES[String(s).toUpperCase()] || s;
function stages(d) {
  const group = E('div', null, 'keyword-group');
  for (const k of d.keywords) {
    group.append(append(E('div', null, 'keyword-pill'), E('span', stageName(k.stage)), E('strong', k.term)));
  }
  return group;
}
function factsTable(companies) {
  const wrapper = E('div', null, 'fact-comparison'),
    ctrl = E('div', null, 'fact-controls'),
    toggle = E('button', 'Expand all fields', 'secondary');
  ctrl.append(
    E(
      'p',
      'Compare a single field across companies. Text wraps automatically; every source and qualifier remains visible.',
    ),
    toggle,
  );
  wrapper.append(ctrl);
  const labels = {
    website: 'Official website',
    linkedin: 'LinkedIn',
    founder_bio: 'Founder and background',
    established: 'Established',
    headcount: 'Headcount',
    users_reach: 'Users and reach',
    revenue: 'Revenue',
    funding: 'Funding',
  };
  const tables = [];
  for (const field of fields) {
    const det = E('details', null, 'fact-field');
    const found = companies.filter((c) => c.facts[field] && c.facts[field].state !== 'unknown'),
      missing = companies.filter((c) => !found.includes(c));
    // A field nobody has anything for stays closed.
    det.open =
      found.length > 0 &&
      (['revenue', 'funding'].includes(field) || found.some((c) => c.facts[field].check === 'quotation'));
    tables.push(det);
    det.append(E('summary', labels[field]));
    const wrap = E('div', null, 'tablewrap'),
      table = E('table', null, 'fact-table'),
      head = E('thead'),
      hr = E('tr'),
      body = E('tbody');
    for (const label of ['Company', 'Value, scope and evidence', 'Evidence state']) {
      const h = E('th', label);
      h.scope = 'col';
      hr.append(h);
    }
    head.append(hr);
    table.append(head);
    for (const c of found) {
      const tr = E('tr'),
        h = E('th', c.name),
        td = E('td'),
        stateTd = E('td');
      h.scope = 'row';
      const x = c.facts[field];
      td.append(E('div', typeof x.value === 'string' ? x.value : JSON.stringify(x.value)));
      if (hasPeriod(x)) td.append(E('span', x.period, 'meta'));
      const quote = fwQuote(x);
      if (quote) td.append(quote, fwOriginal(x));
      if (x.method) td.append(E('span', x.method + ' (' + x.confidence + ')', 'meta'));
      td.append(cites(x));
      stateTd.append(E('strong', factState(x), 'state-' + x.state));
      if (Object.hasOwn(FW_SUBSTANTIVE, field)) {
        const ix = new Map((reportData?.evidence || []).map((s) => [s.id, s]));
        const depth = fwDepth(c, ix).find((v) => v.field === field);
        if (depth)
          stateTd.append(
            E(
              'p',
              ['Two or more websites', 'One website', 'Not established or no link'][depth.group] +
                ' · ' +
                (depth.hosts.join(', ') || 'no linked website'),
              'meta fw-depth-inline',
            ),
          );
      }
      tr.append(h, td, stateTd);
      body.append(tr);
    }
    if (missing.length) body.append(nothingRow(field, missing));
    table.append(body);
    wrap.append(table);
    det.append(wrap);
    wrapper.append(det);
  }
  toggle.onclick = () => {
    const open = tables.some((x) => !x.open);
    tables.forEach((x) => (x.open = open));
    toggle.textContent = open ? 'Collapse all fields' : 'Expand all fields';
  };
  return wrapper;
}
// One closing row for the companies with nothing established. Each stated reason stays one click away.
function nothingRow(field, companies) {
  const why = E('details');
  why.append(E('summary', 'Reason for each'));
  for (const c of companies) {
    const x = c.facts[field];
    why.append(
      append(
        E('p'),
        E('strong', c.name + '. '),
        E('span', plainTerms(x?.reason || 'Not recorded')),
        x?.period ? E('span', ' ' + x.period, 'meta') : null,
        x ? cites(x) : null,
      ),
    );
  }
  const td = append(E('td'), E('div', companies.map((c) => c.name).join(', ')), why);
  td.colSpan = 2;
  const th = E('th', 'Nothing established');
  th.scope = 'row';
  return append(E('tr'), th, td);
}
// Reasons saved by the engine can carry a field's internal name.
const plainTerms = (text) => String(text).replace(/\busers reach\b/g, 'users and reach');
// A coverage note that several companies share is said once, with their names.
function sharedNotes(companies) {
  const names = new Map();
  for (const c of companies)
    if (c.coverage_note) names.set(c.coverage_note, [...(names.get(c.coverage_note) || []), c.name]);
  const out = new Map();
  for (const [note, who] of names) if (who.length > 1) out.set(note, who.join(', ') + ': ' + note);
  return {
    has: (note) => out.has(note),
    [Symbol.iterator]: () => out.values(),
  };
}
function entry(title, body, sub, item) {
  return append(
    E('article', null, 'entry'),
    E('h3', title),
    E('p', body),
    sub ? E('p', sub, 'sub') : null,
    cites(item),
  );
}

function render(d, id) {
  reportData = d;
  const root = $('#report-body');
  root.replaceChildren();
  const s = d.scope,
    header = E('div', null, 'report-header');
  const nameLine = append(
    E('div', null, 'report-title-line'),
    E('h1', s.company),
    E('span', sentence(d.status), 'badge ' + d.status),
  );
  header.append(nameLine, E('p', s.offer, 'report-offer'));
  const scopeGrid = E('dl', null, 'scope-grid');
  for (const [label, value] of [
    ['Market', s.geo],
    ['Buyer', s.buyer],
  ])
    scopeGrid.append(append(E('div'), E('dt', label), E('dd', value)));
  header.append(
    scopeGrid,
    E(
      'p',
      'As of ' +
        s.as_of +
        ' · ' +
        s.window_days +
        '-day window' +
        (s.scope_status === 'inferred' ? ' · Market and buyer inferred' : ' · Scope ' + s.scope_status) +
        (id && current?.id === id && current?.source === 'dot-research' ? ' · Dot research' : ''),
      'meta',
    ),
  );
  if (id && current?.id === id && current.research_brief)
    header.append(E('h3', 'Requested research brief'), E('p', current.research_brief, 'dd-brief-print'));
  const actions = E('div', null, 'report-actions');
  const print = E('button', 'Print / Save PDF', 'primary');
  print.onclick = () => nativePrint();
  actions.append(print);
  if (id) {
    for (const [f, t] of [
      ['dossier.json', 'Export JSON'],
      ['dossier.md', 'Export Markdown'],
    ]) {
      const a = E('a', t, 'secondary');
      a.href = '/api/runs/' + id + '/' + f;
      actions.append(a);
    }
  }
  if (id && typeof openEvidence === 'function') {
    const inspect = E('button', 'Inspect evidence', 'secondary');
    inspect.onclick = () => openEvidence(id);
    actions.append(inspect);
  }
  if (id && typeof presentationLink === 'function') actions.append(presentationLink(id));
  const another = E('button', 'New research', 'secondary');
  another.onclick = () => view('new');
  actions.append(another);
  header.append(actions);
  root.append(header);
  if (typeof gsMount === 'function') {
    const overlay = gsMount({
      topic: s.company + ' competitor research',
      subject: s.company,
      ordinary: true,
      report: d,
      revision: d.report_hash || d.revision || id || 'local report',
    });
    overlay.classList.add('gs-report-context');
    root.append(overlay);
  }
  if (d.status === 'partial')
    root.append(
      E('p', 'Partial evidence. Unavailable facts and other gaps are listed under Review and gaps.', 'notice'),
    );
  const layout = E('div', null, 'report-layout'),
    nav = E('aside', null, 'report-nav'),
    body = E('div', null, 'report-content');
  layout.append(nav, body);
  root.append(layout);
  const videoIdeas = d.signature_concepts.length > 0,
    campaignIdeas = d.tofu_themes.length > 0;
  const sections = [
    ['reading-edition', 'Research brief'],
    ['source-depth', 'Evidence depth'],
    ['editorial-decisions', 'Editorial decisions'],
    ['overview', 'Overview'],
    ['comparison', 'Company comparison'],
    ['peers', 'Competitor audit'],
    ...(d.keywords.length ? [['keywords', 'Target keywords']] : []),
    ...(videoIdeas ? [['videos', 'Founder concepts']] : []),
    ...(campaignIdeas ? [['themes', 'Awareness themes']] : []),
    ['gaps', 'Review and gaps'],
    ['sources', 'Sources'],
  ];
  for (const [key, label] of sections) {
    const a = E('a', label);
    a.href = '#' + key;
    nav.append(a);
  }
  fwResearchEdition(d, body);
  if (id) {
    const method = body.querySelector('.fw-method');
    if (method) method.append(fwOriginPanel(id));
  }
  if (typeof gsCommercialContext === 'function') {
    const commercial = gsCommercialContext(d);
    if (commercial) {
      commercial.id = 'commercial-context';
      body.querySelector('#reading-edition').after(commercial);
      const ref = E('a', 'Reported commercial context');
      ref.href = '#commercial-context';
      nav.firstChild.after(ref);
    }
  }
  const posts = d.peers.reduce((a, p) => a + (p.social_posts?.length || 0), 0),
    clips = d.peers.reduce((a, p) => a + (p.actual_videos?.length || 0), 0); // optional sections: shown only when captured
  const overview = heading(body, 'Overview', 'overview');
  overview.append(E('p', 'These charts compare the evidence, not company size or revenue.', 'meta'));
  if (typeof reportTimeline === 'function') overview.append(reportTimeline(d));
  const viz = E('div', null, 'viz-grid');
  append(viz, fitChart(d), posts ? dateChart(d) : null, evidenceChart(d), posts + clips ? publicationBars(d) : null);
  overview.append(viz);
  // These repeat the evidence bars above, so they start closed.
  const metrics = E('div', null, 'metrics');
  for (const [n, label] of [
    [d.peers.length, 'Competitors compared'],
    [d.evidence.length, 'Source records'],
    [posts, 'Captured publications'],
    [clips, 'Actual videos verified'],
    [d.signature_concepts.length, 'Founder concepts'],
    [d.keywords.length, 'Target keywords'],
  ])
    if (n) metrics.append(append(E('div', null, 'metric'), E('strong', n), E('span', label)));
  const counted = E('details', null, 'fw-disclosure');
  counted.append(E('summary', 'Counts and fact map'), metrics, coverageChart(d));
  overview.append(counted);
  heading(body, 'Company comparison', 'comparison').append(factsTable([d.target, ...d.peers]));
  const peers = heading(body, 'Competitor audit', 'peers');
  const shared = sharedNotes([d.target, ...d.peers]);
  for (const note of shared) peers.append(E('p', note, 'meta'));
  for (const [pi, p] of [d.target, ...d.peers].entries()) {
    const det = E('details', null, 'peer');
    det.id = 'company-audit-' + pi;
    det.append(E('summary', p.name));
    if (pi === 0) {
      const link = E('a', 'Read the company overview and its evidence');
      link.href = '#reading-edition';
      det.append(link);
    } else {
      fwPassage(det, p.overview, p.evidence_ids, new Map(d.evidence.map((s) => [s.id, s])));
    }
    if (p.fit)
      det.append(
        E(
          'p',
          'Relevance: buyer ' + p.fit.buyer + '/2 · offering ' + p.fit.offering + '/2 · market ' + p.fit.market + '/2',
          'meta',
        ),
        cites(p.fit),
      );
    if (p.positioning_terms.length) det.append(E('h4', 'Positioning terms'));
    for (const t of p.positioning_terms)
      det.append(append(E('p'), E('strong', t.term), E('span', ' · ' + t.type, 'meta'), cites(t)));
    // The target's figures have their own section above.
    if (pi && p.commercial_observations?.length) {
      det.append(
        E('h4', 'Reported commercial context'),
        E('p', 'As reported by the source. Not fiscal revenue or contract value.', 'meta'),
      );
      for (const x of p.commercial_observations) {
        const measure = String(x.field || 'figure').replaceAll('_', ' ');
        det.append(
          entry(
            measure.charAt(0).toUpperCase() + measure.slice(1),
            x.text,
            [String(x.status || '').replaceAll('_', ' '), x.scope, x.as_of && 'As of ' + x.as_of]
              .filter(Boolean)
              .join(' · '),
            { evidence_ids: x.source_ids },
          ),
        );
      }
    }
    if (p.social_posts?.length) {
      det.append(E('h4', 'Captured publications'));
      for (const x of p.social_posts) {
        const el = entry(
          x.published_on + ' · ' + x.platform,
          x.hook,
          x.format +
            ' · Audience: ' +
            x.audience +
            ' · CTA: ' +
            x.cta +
            ' · Engagement: ' +
            (x.engagement ? JSON.stringify(x.engagement) : 'not visible'),
          x,
        );
        el.append(safeLink(x.url, 'Open original post'));
        det.append(el);
      }
    }
    if (p.actual_videos?.length) {
      det.append(E('h4', 'Actual signature videos'));
      for (const x of p.actual_videos) {
        const el = entry(
          x.title,
          x.topic,
          (x.speaker || 'Speaker unknown') +
            ' · ' +
            x.speaker_role +
            ' · ' +
            (x.published_on || 'Date unknown') +
            ' · ' +
            x.access,
          x,
        );
        el.append(safeLink(x.url, 'Open official video'));
        det.append(el);
      }
    }
    if (p.coverage_note && !shared.has(p.coverage_note)) det.append(E('p', p.coverage_note, 'meta'));
    peers.append(det);
  }
  if (d.keywords.length) {
    const kw = heading(body, 'Target keywords', 'keywords');
    kw.append(stages(d));
    for (const x of d.keywords)
      kw.append(
        entry(
          x.term,
          x.buyer_reason,
          stageName(x.stage) +
            ' · Search volume: ' +
            (typeof x.search_volume === 'string' ? x.search_volume : JSON.stringify(x.search_volume)),
          x,
        ),
      );
  }
  if (videoIdeas) {
    const videos = heading(body, 'Founder signature concepts', 'videos');
    videos.append(
      E('p', 'Proposed talking topics, not scripts or existing videos. Verify proof before publication.', 'meta'),
    );
    const conceptCards = E('div', null, 'content-columns');
    for (const x of d.signature_concepts)
      conceptCards.append(
        entry(x.title, x.outline, x.status + ' · Audience: ' + x.audience + ' · Proof needed: ' + x.proof_needed, x),
      );
    videos.append(conceptCards);
  }
  if (campaignIdeas) {
    const themes = heading(body, 'Awareness campaign themes', 'themes');
    const themeCards = E('div', null, 'content-columns');
    for (const x of d.tofu_themes)
      themeCards.append(
        entry(x.title, fwStop(x.buyer_problem) + ' ' + x.repeatable_format, x.status + ' · CTA: ' + x.CTA, x),
      );
    themes.append(themeCards);
  }
  const gaps = heading(body, 'Review and gaps', 'gaps');
  for (const x of d.gaps) gaps.append(E('p', '• ' + x));
  const noTerms = [d.target, ...d.peers].filter((c) => !c.positioning_terms.length).map((c) => c.name),
    noStages = Object.keys(STAGES).filter((k) => !d.keywords.some((x) => String(x.stage).toUpperCase() === k));
  for (const line of [
    !videoIdeas && 'No founder video concept was recorded.',
    !campaignIdeas && 'No awareness campaign theme was recorded.',
    noTerms.length && 'No positioning terms were recorded for ' + noTerms.join(', ') + '.',
    noStages.length &&
      'No keyword was recorded for ' +
        noStages.map(stageName).join(' or ') +
        '. Do not infer demand from the other stages.',
  ])
    if (line) gaps.append(E('p', '• ' + line));
  gaps.append(
    E('h3', 'Timing and corrections'),
    E(
      'p',
      'Agent minutes: ' +
        (d.timing.agent_minutes ?? 'Not recorded') +
        ' · Supervisor minutes: ' +
        (d.timing.supervisor_minutes ?? 'Not recorded'),
    ),
  );
  for (const x of d.timing.corrections || []) gaps.append(E('p', String(x)));
  gaps.append(E('p', 'Lead-magnet collection deferred. Handoff included in JSON export.', 'notice'));
  const sources = heading(body, 'Sources', 'sources');
  for (const x of d.evidence) {
    const n = E('div', null, 'entry source');
    n.id = 'source-' + x.id;
    const loc = fwSourceLocator(x);
    append(
      n,
      E('strong', x.id + ' · ' + x.kind + ' · retrieved ' + (x.retrieved_on || x.observed_at || 'date not recorded')),
      E('p', x.observation),
    );
    const dates = [
      x.recorded_at && 'Recorded ' + x.recorded_at,
      x.statement_at && 'Statement ' + x.statement_at,
      x.published_at && 'Published ' + x.published_at,
      loc && 'Locator: ' + loc,
    ].filter(Boolean);
    if (dates.length) n.append(E('p', dates.join(' · '), 'meta'));
    n.append(safeLink(x.citation_url || x.url, x.citation_url || x.url));
    sources.append(n);
  }
  view('report');
}
(async () => {
  try {
    engineConfig = await api('/api/config');
    token = engineConfig.csrf;
    document
      .querySelectorAll('#open-director, [data-workspace="director"]')
      .forEach((b) => (b.hidden = !engineConfig.director));
    await loadRoute();
    const jobs = await api('/api/runs');
    const active = jobs.find((j) => ['queued', 'running'].includes(j.state));
    if (active) openJob(active);
    else homeReports();
  } catch (e) {
    $('#form-message').textContent = 'Cannot connect to local research server: ' + e.message;
  }
})();

function fwRunProgress(j) {
  const root = $('#job-receipt');
  if (!root) return;
  root.replaceChildren();
  const row = (k, v) => root.append(append(E('div'), E('dt', k), E('dd', v)));
  const num = (x) => typeof x === 'number' && Number.isFinite(x) && x >= 0;
  let elapsed = j.elapsed_seconds;
  if (!num(elapsed) && ['running', 'queued'].includes(j.state) && Date.parse(j.created))
    elapsed = Math.max(0, (Date.now() - Date.parse(j.created)) / 1000);
  if (num(elapsed)) row('Elapsed', Math.floor(elapsed / 60) + 'm ' + Math.floor(elapsed % 60) + 's');
  if (num(j.searches)) row('Reported searches', String(j.searches));
  if (j.request_cap) row('Dispatch ceiling', String(j.request_cap));
  if (num(j.dispatches_used)) row('Dispatches used', String(j.dispatches_used));
  if (j.provider === 'deepdive') {
    // Runs saved by the Groq-only versions kept these counts under other names.
    row('AI calls', (j.ai_calls ?? j.groq_calls ?? 0) + ' / ' + (j.call_cap ?? j.groq_cap));
    row('Free worker attempts', (j.free_calls || 0) + ' / ' + j.free_cap);
    row('Web searches', (j.searches || 0) + ' / ' + j.search_cap);
    row('Cost', 'Your providers may consume credits or charge for these calls');
  } else row('Cost', 'Local only');
  if (j.validation || j.validation_status) row('Validation', fwString(j.validation || j.validation_status));
}
$('#check-runner').onclick = async (e) => {
  const btn = e.currentTarget,
    box = $('#runner-status');
  btn.disabled = true;
  box.replaceChildren(E('p', 'Checking the local runner and its known authentication state…', 'meta'));
  try {
    const d = await api('/api/runner/preflight');
    const dl = E('dl', null, 'run-receipt');
    for (const [k, v] of [
      ['Runner', d.status],
      ['CLI', d.cli?.present ? d.cli?.version || 'Present' : 'Not detected'],
      ['Authentication', d.auth?.state],
      ['Rate-limit signal', d.rate_limit?.state],
      ['Model', d.model],
      ['Effort', d.effort],
    ])
      dl.append(append(E('div'), E('dt', k), E('dd', fwString(v) || 'Not confirmed')));
    box.replaceChildren(
      dl,
      E(
        'p',
        'Local diagnostic only. A prior success does not guarantee capacity, remaining quota or permission for a new run.',
        'meta',
      ),
    );
    if (d.rate_limit?.observed_at)
      box.append(E('p', 'Rate-limit evidence observed ' + d.rate_limit.observed_at, 'meta'));
    if (d.notes?.length) box.append(E('p', d.notes.map(fwString).join(' · '), 'meta'));
  } catch (err) {
    box.replaceChildren(E('p', 'Status unavailable: ' + err.message, 'error-text'));
  } finally {
    btn.disabled = false;
  }
};
let priorOpen = [];
window.addEventListener('beforeprint', () => {
  priorOpen = [...document.querySelectorAll('#report details')].filter((x) => !x.open);
  priorOpen.forEach((x) => (x.open = true));
});
window.addEventListener('afterprint', () => {
  priorOpen.forEach((x) => (x.open = false));
  priorOpen = [];
});

function nativePrint() {
  if (window.webkit?.messageHandlers?.native) {
    window.webkit.messageHandlers.native.postMessage({ action: 'print' });
    return;
  }
  window.print();
}
if (window.webkit?.messageHandlers?.native) $('#settings-link').hidden = false;

// The reading edition is a local projection of the saved dossier, not a second research run.
const FW_SUBSTANTIVE = {
  founder_bio: 'Leadership',
  established: 'Establishment',
  headcount: 'Headcount',
  users_reach: 'Users and reach',
  revenue: 'Revenue',
  funding: 'Funding',
};
const fwArr = (x) => (Array.isArray(x) ? x : []);
const fwString = (x) =>
  x == null
    ? ''
    : typeof x === 'object'
      ? Array.isArray(x)
        ? x.map(fwString).filter(Boolean).join('; ')
        : Object.entries(x)
            .map(([k, v]) => k.replaceAll('_', ' ') + ': ' + fwString(v))
            .join('; ')
      : String(x);
// Ends a saved phrase with one stop, so joined sentences never read "..".
const fwStop = (text) => {
  const t = fwString(text).trim();
  return !t || /[.!?…]["”’)]?$/.test(t) ? t : t + '.';
};
const fwName = (n) => String(n || 'Not recorded').replaceAll('_', ' ');
function fwCitations(ids, index, prefix = 'source-') {
  const out = E('span', null, 'fw-refs');
  for (const id of new Set(fwArr(ids))) {
    if (index.has(id)) out.append(fwRef(id, index.get(id), prefix));
  }
  return out;
}
function fwPassage(parent, text, refs, index, cls = 'fw-prose') {
  const seen = new Set();
  for (const para of String(text || '')
    .split(/\n\s*\n/)
    .filter(Boolean)) {
    const p = E('p', null, cls);
    let at = 0;
    const re = /[[(]([^\])\n]{1,180})[\])]/g;
    for (const m of para.matchAll(re)) {
      const ids = m[1].split(/[;,]\s*/).map((x) => x.trim());
      if (!ids.length || !ids.every((id) => index.has(id))) continue;
      p.append(document.createTextNode(para.slice(at, m.index)), fwCitations(ids, index));
      ids.forEach((i) => seen.add(i));
      at = m.index + m[0].length;
    }
    p.append(document.createTextNode(para.slice(at)));
    parent.append(p);
  }
  const remaining = fwArr(refs).filter((i) => !seen.has(i) && index.has(i));
  if (remaining.length) parent.append(fwCitations(remaining, index));
}
function fwNarr(parent, text, refs, index, prefix) {
  if (!text) return;
  const p = E('p', text, 'fw-prose');
  if (refs) p.append(fwCitations(refs, index, prefix));
  parent.append(p);
}
function fwGroup(parent, title) {
  const box = E('div', null, 'fw-chapter');
  box.append(E('h3', title));
  parent.append(box);
  return box;
}
function fwTable(head, rows, caption) {
  const t = E('table', null, 'fw-data');
  t.append(E('caption', caption));
  const hr = E('tr'),
    thd = E('thead'),
    body = E('tbody');
  for (const name of head) {
    const h = E('th', name);
    h.scope = 'col';
    hr.append(h);
  }
  thd.append(hr);
  t.append(thd);
  for (const cells of rows) {
    const r = E('tr');
    cells.forEach((v, i) => {
      const c = E(i ? 'td' : 'th');
      if (!i) c.scope = 'row';
      if (v instanceof Node) c.append(v);
      else c.textContent = String(v);
      r.append(c);
    });
    body.append(r);
  }
  t.append(body);
  const w = E('div', null, 'fw-table-wrap');
  w.setAttribute('tabindex', '0');
  w.setAttribute('role', 'region');
  w.setAttribute('aria-label', caption);
  w.append(t);
  return w;
}
function fwResolvedFact(fact) {
  return (
    !!fact && ['verified', 'estimated'].includes(fact.state) && fact.value != null && fwString(fact.value).trim() !== ''
  );
}
function fwScopeDate(v) {
  return /^\d{4}-\d{2}-\d{2}$/.test(v || '') ? v : null;
}
function fwHost(raw) {
  try {
    const u = new URL(raw);
    if (!['https:', 'http:'].includes(u.protocol)) return null;
    return u.hostname.toLowerCase().replace(/^www\./, '') || null;
  } catch {
    return null;
  }
}
function fwDepth(c, index) {
  return Object.entries(FW_SUBSTANTIVE).map(([field, label]) => {
    const f = c.facts?.[field],
      refs = fwArr(f?.evidence_ids).filter((x) => index.has(x)),
      hosts = [...new Set(refs.map((r) => fwHost(index.get(r)?.url)).filter(Boolean))];
    // A referenced source may explain why a fact is unknown. It does not make it known.
    const group = !fwResolvedFact(f) || !hosts.length ? 2 : hosts.length === 1 ? 1 : 0;
    return { field, label, f, refs, hosts, group };
  });
}
function fwLegend(title, entries) {
  const group = E('div', null, 'fw-key');
  group.setAttribute('aria-label', title);
  entries.forEach(([name, cls]) => {
    const k = E('span');
    k.append(E('i', null, 'fw-dot ' + cls), document.createTextNode(name));
    group.append(k);
  });
  return group;
}
function fwStrip(name, counts, labels) {
  const row = E('div', null, 'fw-strip-row'),
    chart = E('div', null, 'fw-strip');
  const total = counts.reduce((a, b) => a + b, 0);
  chart.setAttribute('role', 'img');
  chart.setAttribute('aria-label', name + ': ' + counts.map((n, i) => n + ' ' + labels[i][0]).join(', '));
  counts.forEach((n, i) => {
    if (!n) return;
    const seg = E('span', String(n), labels[i][1]);
    seg.style.flexGrow = n;
    chart.append(seg);
  });
  if (!total) chart.append(E('span', 'No rows', 'fw-empty'));
  row.append(E('strong', name), chart);
  return row;
}
function fwSourceDepth(d, body, index) {
  const companies = [d.target, ...fwArr(d.peers)],
    rows = companies.map((c) => ({ name: c.name, details: fwDepth(c, index) }));
  const labels = [
    ['Two or more websites', 'fw-forest'],
    ['One website', 'fw-clay'],
    ['Not established or no link', 'fw-unresolved'],
  ];
  const sec = heading(body, 'Where the evidence holds', 'source-depth');
  sec.classList.add('fw-edition');
  const f = E('figure', null, 'fw-plate'),
    cap = E('figcaption');
  cap.append(
    E('h3', 'Which facts come from more than one website?'),
    E('p', 'Six facts per company. Each bar counts facts, not websites, confidence scores or company performance.'),
  );
  f.append(cap, fwLegend('Source-depth categories', labels));
  for (const row of rows)
    f.append(
      fwStrip(
        row.name,
        labels.map((_, i) => row.details.filter((r) => r.group === i).length),
        labels,
      ),
    );
  const method = E('details', null, 'fw-disclosure fw-method');
  method.append(
    E('summary', 'How this was counted'),
    E(
      'p',
      'DeepDive counts the different websites linked to a fact, ignoring “www.” A second website can repeat the first, so two are not proof of independence. An unknown fact stays unknown even when a source explains the gap.',
      'fw-footnote',
    ),
  );
  sec.append(f);
  const companion = E('details', null, 'fw-disclosure');
  companion.dataset.printDuplicateOf = 'comparison';
  companion.append(E('summary', 'Inspect the six facts behind each bar'));
  const detailRows = rows.flatMap((r) =>
    r.details.map((x) => {
      const links = E('span', x.hosts.join(', ') || 'No linked website');
      links.append(fwCitations(x.refs, index));
      return [r.name + ' · ' + x.label, fwName(x.f?.state || 'unknown'), labels[x.group][0], links];
    }),
  );
  companion.append(
    fwTable(['Company and fact', 'Saved state', 'Websites', 'Links'], detailRows, 'Websites behind each fact'),
  );
  sec.append(companion);
  const target = rows[0],
    high = target.details.filter((r) => r.group === 0),
    solo = target.details.filter((r) => r.group === 1),
    missing = target.details.filter((r) => r.group === 2);
  const para = [
    high.length
      ? high.map((r) => r.label).join(', ') +
        ' ' +
        (high.length === 1 ? 'has' : 'have') +
        ' support linked from more than one website.'
      : 'No fact about ' + target.name + ' is linked to more than one website.',
    solo.length ? 'Linked to one website: ' + solo.map((r) => r.label.toLowerCase()).join(', ') + '.' : '',
    missing.length
      ? 'Not established or without a usable link: ' + missing.map((r) => r.label.toLowerCase()).join(', ') + '.'
      : '',
  ]
    .filter(Boolean)
    .join(' ');
  fwNarr(
    sec,
    para,
    [...high, ...solo].flatMap((r) => r.refs),
    index,
  );
  sec.append(method);
  return method;
}
function fwResearchEdition(d, body) {
  const index = new Map(fwArr(d.evidence).map((x) => [x.id, x])),
    sec = heading(body, 'Research brief', 'reading-edition');
  sec.classList.add('fw-edition');
  const s = d.scope || {},
    target = d.target,
    peers = fwArr(d.peers),
    facts = target.facts || {},
    supported = fwDepth(target, index),
    windowEnd = fwScopeDate(s.as_of);
  const key = supported.filter((x) => x.group !== 2).length;
  sec.append(E('p', key + ' of ' + supported.length + ' company facts have a value and a linked source.', 'meta'));
  const core = fwGroup(sec, 'What you can say about the company');
  let shown = 0;
  for (const [field, label] of Object.entries(FW_SUBSTANTIVE)) {
    const fact = facts[field];
    if (!fwResolvedFact(fact)) continue;
    shown++;
    const line = E('p', null, 'fw-prose');
    line.append(E('strong', label + '. '), document.createTextNode(fwStop(fact.value)));
    if (fact.state === 'estimated')
      line.append(
        document.createTextNode(
          ' Estimate' +
            (fact.method ? ' using ' + fact.method : '') +
            (fact.confidence ? ' (' + fact.confidence + ' confidence)' : '') +
            '.',
        ),
      );
    if (hasPeriod(fact)) line.append(E('span', ' Period: ' + fact.period, 'meta fw-period'));
    line.append(fwCitations(fact.evidence_ids, index));
    core.append(line);
    const quote = fact.check === 'quotation' ? fwQuote(fact) : null;
    if (quote) core.append(append(E('p', null, 'fw-prose'), quote, fwOriginal(fact)));
  }
  if (!shown)
    fwNarr(
      core,
      'No fact about the company has a recorded value. The company description is not a substitute for evidence about scale, age or financing.',
    );
  const unknowns = Object.entries(FW_SUBSTANTIVE).filter(([k]) => !fwResolvedFact(facts[k]));
  if (unknowns.length) {
    const limits = fwGroup(sec, 'What you should not claim');
    for (const [k, l] of unknowns) {
      const f = facts[k];
      fwNarr(
        limits,
        l + ': ' + plainTerms(f?.reason || 'This report does not establish a value.'),
        f?.evidence_ids,
        index,
      );
    }
  }
  sec.append(E('h3', s.company || target.name));
  fwPassage(
    sec,
    target.overview || s.offer || 'No company overview was recorded.',
    target.evidence_ids,
    index,
    'fw-lede',
  );
  const context = fwGroup(sec, 'Who this research is for');
  fwNarr(
    context,
    'The offer studied is ' +
      fwStop(s.offer || 'not specified') +
      ' The intended buyer is ' +
      (s.buyer || 'not specified') +
      ' and the market is ' +
      fwStop(s.geo || 'not specified') +
      (s.scope_status === 'inferred' ? ' DeepDive inferred this scope.' : ''),
  );
  fwNarr(
    context,
    'Read this as a ' +
      fwName(d.status) +
      ' report' +
      (windowEnd ? ' as of ' + windowEnd : '') +
      '. It compares ' +
      peers.length +
      ' competitors and cites ' +
      index.size +
      ' sources. A company profile, an estimate, a captured publication and a campaign proposal answer different questions. The chapters below keep them separate.',
  );
  const method = fwSourceDepth(d, body, index);
  const decision = heading(body, 'From research to editorial decisions', 'editorial-decisions');
  decision.classList.add('fw-edition');
  const map = fwPositionMap(d, index, method);
  if (map) decision.append(map);
  const peersSec = fwGroup(decision, 'What the peer sample can teach you');
  if (!peers.length)
    fwNarr(
      peersSec,
      'No comparator was scoped. Do not characterize a format or position as a competitor pattern until at least one comparable publisher has been inspected.',
    );
  const shared = sharedNotes(peers);
  if (peers.length)
    fwNarr(
      peersSec,
      'A company with no dated post or video below had none in this saved sample: an audit limit, not proof of silence. A listed item shows that it exists, not its reach, engagement or conversion.',
    );
  for (const note of shared) fwNarr(peersSec, 'Coverage note, ' + note);
  for (const [pi, p] of peers.entries()) {
    const card = E('article', null, 'fw-peer-reading');
    card.append(E('h4', p.name));
    const complete = E('a', 'Full company profile and captured material');
    complete.href = '#company-audit-' + (pi + 1);
    complete.onclick = () => ($('#company-audit-' + (pi + 1)).open = true);
    card.append(complete);
    const pos = fwArr(p.positioning_terms).filter((x) => x.term);
    if (pos.length)
      fwNarr(
        card,
        'Positioning language in the record: ' +
          pos
            .slice(0, 3)
            .map((x) => '“' + x.term + '”')
            .join(', ') +
          '.',
        pos.slice(0, 3).flatMap((x) => fwArr(x.evidence_ids)),
        index,
      );
    const pubs = fwArr(p.social_posts)
      .slice()
      .filter((x) => fwScopeDate(x.published_on))
      .sort((a, b) => b.published_on.localeCompare(a.published_on));
    const videos = fwArr(p.actual_videos);
    if (pubs.length) {
      const selected = pubs[0],
        line = E('p', null, 'fw-prose');
      line.append(
        document.createTextNode(
          'The latest dated item in the saved sample is ' +
            selected.published_on +
            (selected.platform ? ' on ' + selected.platform : '') +
            '. ' +
            (selected.hook || '') +
            ' ',
        ),
        safeLink(selected.url, 'Read the captured item'),
        fwCitations(selected.evidence_ids, index),
      );
      card.append(line);
    }
    if (pubs.length || videos.length)
      fwNarr(
        card,
        'Sample: ' +
          pubs.length +
          ' dated publication' +
          (pubs.length === 1 ? '' : 's') +
          ' and ' +
          videos.length +
          ' video listing' +
          (videos.length === 1 ? '' : 's') +
          '.',
      );
    if (p.coverage_note && !shared.has(p.coverage_note)) fwNarr(card, 'Coverage note: ' + p.coverage_note);
    peersSec.append(card);
  }
  const keys = fwArr(d.keywords);
  const tests = {
    TOFU: 'Use an educational format and test whether the audience recognizes the problem.',
    MOFU: 'Prototype a practical resource; check actual resource availability before promising a download.',
    BOFU: 'Use a concrete buying question. Confirm the offer, commercial terms and any applicable release gate before publishing.',
  };
  const funnel = Object.entries(tests)
    .map(([stage, action]) => ({ stage, action, matched: keys.filter((x) => String(x.stage).toUpperCase() === stage) }))
    .filter((x) => x.matched.length);
  if (funnel.length) {
    const group = fwGroup(decision, 'Turn intent into a content test');
    for (const { stage, action, matched } of funnel) {
      const block = E('div', null, 'fw-funnel-row');
      block.append(E('h4', stageName(stage) + ' (' + stage + ')'));
      for (const k of matched)
        fwNarr(block, '“' + k.term + '”' + (k.buyer_reason ? ': ' + k.buyer_reason : '.'), k.evidence_ids, index);
      fwNarr(block, 'Suggested test: ' + action);
      group.append(block);
    }
  }
  const themes = fwArr(d.tofu_themes),
    concepts = fwArr(d.signature_concepts);
  if (!themes.length && !concepts.length) return;
  const editor = fwGroup(decision, 'The first two creative decisions');
  if (themes.length) {
    const x = themes[0];
    fwNarr(
      editor,
      'Campaign candidate: “' +
        fwStop(x.title) +
        '” Buyer problem: ' +
        fwStop(x.buyer_problem || 'not specified') +
        ' Repeatable format: ' +
        fwStop(x.repeatable_format || 'not specified') +
        (x.CTA ? ' Suggested call to action: ' + fwStop(x.CTA) : '') +
        ' Evidence label: ' +
        fwName(x.status) +
        ', not proof of performance.',
      x.evidence_ids,
      index,
    );
  }
  if (concepts.length) {
    const x = concepts[0];
    fwNarr(
      editor,
      'Founder video candidate: “' +
        fwStop(x.title) +
        '” ' +
        fwStop(x.outline) +
        (x.audience ? ' Intended audience: ' + fwStop(x.audience) : '') +
        (x.proof_needed ? ' Before production: ' + x.proof_needed : ''),
      x.evidence_ids,
      index,
    );
  }
}
function fwSpecialEdition(d) {
  const sections = fwArr(d.sections),
    sources = new Map(fwArr(d.sources).map((x) => [x.id, x])),
    root = E('section', null, 'fw-edition fw-special');
  root.append(E('h2', 'Research brief'));
  const present = sections.map((s) => ({ s, rows: fwArr(s.rows) })).filter((x) => x.rows.length),
    all = present.flatMap((x) => x.rows);
  const cited = (r) => fwArr(r.source_ids).some((id) => sources.has(id));
  const observed = (r) => ['observed', 'verified', 'supported'].includes(r.state),
    labels = [
      ['Observed with a linked record', 'fw-forest'],
      ['Other state with a linked record', 'fw-clay'],
      ['No linked record', 'fw-unresolved'],
    ];
  fwNarr(
    root,
    all.length +
      ' report rows across ' +
      present.length +
      ' nonempty sections; ' +
      all.filter(cited).length +
      ' link to at least one of ' +
      sources.size +
      ' saved source records. Row states are the researcher’s labels: a reference can explain an estimate or a hypothesis without establishing it as fact.',
  );
  if (!present.length) {
    fwNarr(
      root,
      'There are no structured findings to compare. Read the summary and any recorded limitations before drawing a conclusion.',
    );
    return root;
  }
  const fig = E('figure', null, 'fw-plate'),
    cap = E('figcaption');
  cap.append(
    E('h3', 'What each section rests on'),
    E(
      'p',
      'Each section is scaled to its own row total. Labels show exact counts; chart lengths compare proportions, not section size.',
    ),
  );
  fig.append(cap, fwLegend('Row evidence categories', labels));
  const t = [];
  for (const { s, rows } of present) {
    const counts = [
      rows.filter((r) => cited(r) && observed(r)).length,
      rows.filter((r) => cited(r) && !observed(r)).length,
      rows.filter((r) => !cited(r)).length,
    ];
    fig.append(fwStrip(s.title, counts, labels));
    t.push([s.title, ...counts, rows.length]);
  }
  const det = E('details', null, 'fw-disclosure');
  det.append(
    E('summary', 'View exact numbers'),
    fwTable(
      ['Section', 'Observed + linked', 'Other + linked', 'Unlinked', 'Total'],
      t,
      'Section-level evidence counts',
    ),
  );
  fig.append(det);
  root.append(fig);
  const reading = fwGroup(root, 'How to use the findings');
  for (const { s, rows } of present) {
    const head = E('h4', s.title);
    reading.append(head);
    const anchor = rows.find((r) => cited(r) && observed(r)) || rows.find(cited) || rows[0];
    fwNarr(
      reading,
      (anchor.label || 'Selected finding') +
        ': ' +
        fwStop(anchor.detail || 'No supporting detail was recorded.') +
        ' Saved status: ' +
        fwName(anchor.state) +
        '.',
      anchor.source_ids,
      sources,
      'special-source-',
    );
    const others = rows.filter((r) => r !== anchor);
    if (others.length)
      fwNarr(
        reading,
        'Also examine ' +
          others
            .slice(0, 3)
            .map((r) => '“' + r.label + '”')
            .join(', ') +
          (others.length > 3 ? ' and ' + (others.length - 3) + ' further rows' : '') +
          ' in the full section below.',
      );
    if (anchor.proof_needed || anchor.procedure || anchor.test)
      fwNarr(reading, 'Next check: ' + (anchor.proof_needed || anchor.procedure || anchor.test));
  }
  const gaps = fwArr(d.gaps);
  if (gaps.length) {
    const limits = fwGroup(root, 'What could change the conclusion');
    for (const g of gaps) fwNarr(limits, fwString(g));
  }
  return root;
}

// An empirical content figure: exact normalized terms recorded for specific companies.
// Absence is always absence from this sample, never absence from a company’s vocabulary.
function fwPositionMap(d, index, method) {
  const companies = [d.target, ...fwArr(d.peers)],
    all = new Map(),
    norm = (t) =>
      String(t || '')
        .normalize('NFKC')
        .trim()
        .toLowerCase()
        .replace(/\s+/g, ' ');
  companies.forEach((c, ci) => {
    fwArr(c.positioning_terms).forEach((x) => {
      const key = norm(x.term),
        refs = fwArr(x.evidence_ids).filter((id) => index.has(id));
      if (!key || !refs.length) return;
      if (!all.has(key)) all.set(key, { label: x.term, companies: new Map() });
      const r = all.get(key);
      const ids = r.companies.get(ci) || new Set();
      for (const id of refs) ids.add(id);
      r.companies.set(ci, ids);
    });
  });
  const terms = [...all.values()].sort(
    (a, b) => b.companies.size - a.companies.size || String(a.label).localeCompare(String(b.label), 'en'),
  );
  const fig = E('figure', null, 'fw-plate fw-position-plate'),
    cap = E('figcaption');
  cap.append(
    E('h3', 'Words the companies share'),
    E(
      'p',
      'A dot marks a sourced positioning term recorded for that company. A dash means not captured, not that the company never uses the term.',
    ),
  );
  fig.append(cap);
  // With nothing to compare the figure is left out; Review and gaps names the missing terms.
  if (!terms.length) return null;
  const key = E('ol', null, 'fw-cohort-key');
  companies.forEach((c) => key.append(E('li', c.name)));
  fig.append(key);
  const rendered = terms.slice(0, 8);
  const data = rendered.map((x) => [
    x.label,
    ...companies.map((c, i) => {
      const ids = x.companies.get(i);
      if (!ids) {
        const miss = E('span', '–', 'fw-no-term');
        miss.setAttribute('aria-label', c.name + ': no captured match');
        return miss;
      }
      const id = [...ids][0];
      const a = E('a', i ? '●' : '◆', 'fw-matrix-dot ' + (i ? '' : 'fw-matrix-target'));
      a.href = '#source-' + id;
      a.title = a.ariaLabel = c.name + ' · ' + x.label + ' · ' + [...ids].join(', ');
      return a;
    }),
  ]);
  fig.append(
    fwTable(['Recorded term', ...companies.map((_, i) => String(i + 1))], data, 'Documented terms by company'),
  );
  const overlap = terms.filter((x) => x.companies.size >= 2),
    peak = overlap[0];
  if (peak) {
    const hits = [...peak.companies.keys()];
    fwNarr(
      fig,
      'Among ' +
        terms.length +
        ' distinct sourced terms, ' +
        overlap.length +
        ' recur across at least two profiles. “' +
        peak.label +
        '” appears in ' +
        hits.map((i) => companies[i].name).join(', ') +
        '. Use that overlap to compare the underlying offers; it does not show which wording attracts more buyers.',
      [...peak.companies.values()].flatMap((v) => [...v]),
      index,
    );
  } else
    fwNarr(
      fig,
      'No term appears for two companies. This does not show they differ: two companies can describe the same offer in different words.',
    );
  if (rendered.length < terms.length)
    fig.append(
      E(
        'p',
        'Showing ' + rendered.length + ' of ' + terms.length + ' terms. Competitor audit lists each company’s terms.',
        'fw-footnote',
      ),
    );
  method.append(
    E(
      'p',
      'Shared words are ordered by the number of companies, then alphabetically. Matching ignores letter case and repeated spaces, not synonyms. The researcher can reword a term, so it may not be the website’s own wording. Each mark links to its source.',
      'fw-footnote',
    ),
  );
  return fig;
}

// Enrichment is a local read, never a prerequisite for opening the strict dossier.
function fwOriginPanel(runId) {
  const panel = E('aside', null, 'fw-origin-card');
  panel.setAttribute('aria-label', 'Where the sources come from');
  const h = E('h3', 'Where the sources come from'),
    out = E('div');
  out.setAttribute('aria-live', 'polite');
  panel.append(h, out);
  async function refresh() {
    out.replaceChildren(E('p', 'Checking the saved sources for different pages and known originals…', 'meta'));
    try {
      const r = await api('/api/runs/' + encodeURIComponent(runId) + '/origin-metrics');
      const s = r.origin_summary;
      if (!s || typeof s !== 'object') throw Error('No origin summary was returned.');
      const m = E('dl', null, 'run-receipt');
      for (const [k, label] of [
        ['selected_records', 'Included source records'],
        ['canonical_documents', 'Different pages'],
        ['known_families', 'Known original sources'],
        ['unknown_origin_records', 'Records whose original is unknown'],
      ]) {
        const v = s[k];
        m.append(append(E('div'), E('dt', label), E('dd', Number.isInteger(v) ? v : 'Not classified')));
      }
      out.replaceChildren(
        m,
        E(
          'p',
          s.independence_assessed === true && Number.isInteger(s.independently_verified_pairs)
            ? s.independently_verified_pairs + ' independently verified evidence pairs within this assessment.'
            : 'DeepDive did not check whether these sources are independent of each other. Two websites may repeat one original, and an unknown original is not proof of independence.',
          'meta',
        ),
      );
      for (const msg of fwArr(s.limitations)) out.append(E('p', fwString(msg), 'meta'));
      panel.dataset.originState = 'ready';
    } catch (err) {
      panel.dataset.originState = 'unavailable';
      out.replaceChildren(
        E('p', 'This could not be checked. The saved report and its sources are still readable.', 'meta'),
        button('Check again', refresh),
      );
    }
  }
  refresh();
  return panel;
}
