'use strict';
let wsTab = 'evidence',
  evidenceReport = null,
  evidenceSelection = new Set(),
  wsSerial = 0,
  pendingMonitorUrl = null;
const ws = $('#workspace-content');
function button(text, fn, cls = 'secondary') {
  const b = E('button', text, cls);
  b.type = 'button';
  b.onclick = fn;
  return b;
}
function hint(t) {
  return E('p', t, 'meta');
}
function notice(t) {
  return E('p', t, 'notice');
}
function callError(host, err) {
  const p = E('p', err.message || String(err), 'error-text');
  host.append(p);
  return p;
}
function labeled(label, el) {
  const box = E('label', label);
  box.append(el);
  return box;
}
function check(label) {
  const el = E('input');
  el.type = 'checkbox';
  const l = E('label', null, 'consent');
  l.append(el, E('span', label));
  return [l, el];
}
function group(title, desc) {
  const s = E('section', null, 'ws-section');
  s.append(E('h2', title));
  if (desc) s.append(hint(desc));
  return s;
}
// One tab is selected and it is the only one in the Tab order; arrow keys reach the others.
function markTab(tab) {
  wsTab = tab;
  document.querySelectorAll('[data-workspace]').forEach((b) => {
    const on = b.dataset.workspace === tab;
    b.setAttribute('aria-selected', String(on));
    b.tabIndex = on ? 0 : -1;
  });
}
function setTab(tab) {
  markTab(tab);
  workspaceLoad();
}
function openTab(tab) {
  markTab(tab);
  view('method');
}
document.querySelectorAll('[data-workspace]').forEach((b) => {
  b.onclick = () => setTab(b.dataset.workspace);
  b.addEventListener('keydown', (e) => {
    const tabs = [...document.querySelectorAll('[data-workspace]')].filter((t) => !t.hidden);
    const i = tabs.indexOf(b);
    const move =
      e.key === 'ArrowRight'
        ? (i + 1) % tabs.length
        : e.key === 'ArrowLeft'
          ? (i + tabs.length - 1) % tabs.length
          : e.key === 'Home'
            ? 0
            : e.key === 'End'
              ? tabs.length - 1
              : -1;
    if (move < 0) return;
    e.preventDefault();
    tabs[move].focus();
    setTab(tabs[move].dataset.workspace);
  });
});
function openEvidence(id) {
  evidenceReport = id;
  evidenceSelection.clear();
  openTab('evidence');
}
async function workspaceLoad() {
  const tabs = document.querySelector('.workspace-tabs'),
    active = tabs?.querySelector('[aria-selected=true]');
  if (tabs && active && tabs.scrollWidth > tabs.offsetWidth) {
    const a = active.getBoundingClientRect(),
      r = tabs.getBoundingClientRect();
    if (a.left < r.left) tabs.scrollLeft -= r.left - a.left + 8;
    else if (a.right > r.right) tabs.scrollLeft += a.right - r.right + 8;
  }
  const serial = ++wsSerial;
  ws.replaceChildren(
    E(
      'p',
      {
        evidence: 'Opening the local evidence index…',
        intelligence: 'Preparing the local intelligence workspace…',
        playbooks: 'Opening saved playbooks and scheduler status…',
        watch: 'Reading source-monitor history…',
      }[wsTab] || 'Opening the selected workspace…',
      'meta',
    ),
  );
  try {
    let node;
    if (wsTab === 'director') node = await directorPage();
    else if (wsTab === 'intelligence') node = intelligencePage();
    else if (wsTab === 'playbooks') node = await fwPlaybooksPage();
    else if (wsTab === 'evidence') node = await evidencePage(serial);
    else if (wsTab === 'watch') node = await watchPage(serial);
    else if (wsTab === 'strategy') node = await strategyPage();
    else if (wsTab === 'retrieve') node = await retrievalPage();
    else node = await providersPage();
    if (serial === wsSerial) ws.replaceChildren(node);
  } catch (e) {
    if (serial === wsSerial) ws.replaceChildren(notice('Workspace unavailable: ' + e.message));
  }
}
async function evidencePage(serial) {
  const [stats, jobs, companies] = await Promise.all([
    api('/api/evidence/stats'),
    api('/api/runs'),
    api('/api/evidence/companies'),
  ]);
  const root = E('div');
  const metrics = E('div', null, 'ws-metrics');
  for (const [key, t] of [
    ['reports', 'Reports'],
    ['companies', 'Companies'],
    ['sources', 'Unique source URLs'],
    ['observations', 'Observations'],
    ['claims', 'Fact claims'],
    ['reviewed', 'Human-reviewed'],
    ['potential_conflicts', 'Potential conflicts'],
  ])
    metrics.append(append(E('div', null, 'ws-metric'), E('strong', stats[key] ?? 'Unknown'), E('span', t)));
  root.append(metrics);
  const searchSection = group(
    'Search research memory',
    'Find a company, claim or source across all saved competitor dossiers.',
  );
  const search = E('input');
  search.placeholder = 'e.g. Arcfront revenue';
  search.setAttribute('aria-label', 'Search evidence vault');
  const results = E('div');
  let pending;
  search.oninput = () => {
    clearTimeout(pending);
    pending = setTimeout(async () => {
      results.replaceChildren();
      if (!search.value.trim()) return;
      try {
        const d = await api('/api/evidence/search?q=' + encodeURIComponent(search.value));
        if (!d.companies.length && !d.claims.length && !d.sources.length) results.append(hint('No matching evidence.'));
        for (const c of d.companies.slice(0, 20))
          results.append(
            append(
              E('div', null, 'ws-row'),
              append(
                E('div'),
                E('strong', c.name),
                hint(c.report_count + ' report appearances · ' + c.claim_count + ' claims'),
              ),
              safeLink(c.domain, 'Official website'),
            ),
          );
        for (const c of d.claims.slice(0, 40))
          results.append(
            append(
              E('div', null, 'ws-row'),
              append(
                E('div'),
                E('strong', c.company + ' · ' + c.field.replaceAll('_', ' ')),
                E('p', asText(c.value ?? c.reason ?? 'Unknown')),
              ),
              button('Inspect report', () => openEvidence(c.run_id)),
            ),
          );
        for (const s of d.sources.slice(0, 20))
          results.append(
            append(
              E('div', null, 'ws-row'),
              safeLink(s.url, s.url),
              button('Open evidence history', () => openSource(s.id, results)),
            ),
          );
      } catch (e) {
        callError(results, e);
      }
    }, 250);
  };
  searchSection.append(search, results);
  root.append(searchSection);
  const inspector = group(
    'Evidence inspector',
    'Original observations are research notes, not archived page quotations. Open the cited URL to inspect the primary material.',
  );
  const ready = jobs.filter((j) => j.state === 'ready' && (!j.kind || j.kind === 'competitor'));
  const select = E('select');
  select.setAttribute('aria-label', 'Select report to inspect');
  for (const j of ready) {
    const o = E('option', j.company);
    o.value = j.id;
    select.append(o);
  }
  if (!evidenceReport || !ready.some((j) => j.id === evidenceReport)) evidenceReport = ready[0]?.id || null;
  if (evidenceReport) select.value = evidenceReport;
  select.onchange = () => {
    evidenceReport = select.value;
    evidenceSelection.clear();
    workspaceLoad();
  };
  inspector.append(select);
  root.append(inspector);
  if (!evidenceReport) {
    inspector.append(hint('No competitor dossiers yet.'));
    return root;
  }
  const report = await api('/api/evidence/report/' + evidenceReport);
  if (serial !== wsSerial) return root;
  const conflicts = report.conflicts || [];
  if (conflicts.length) {
    const csec = group(
      'Potential contradictions',
      'Comparable entity, metric and period only. Review the original sources; these are not automatic corrections.',
    );
    for (const c of conflicts) {
      const q = E('details', null, 'ws-details');
      q.append(E('summary', c.company + ' · ' + c.field + ' · ' + c.period));
      for (const x of c.claims) q.append(E('p', asText(x.value)));
      csec.append(q);
    }
    inspector.append(csec);
  } else
    inspector.append(hint('No strict comparable numeric contradictions detected. This does not establish agreement.'));
  const tools = E('div', null, 'ws-toolrow'),
    filter = E('input');
  filter.placeholder = 'Filter these claims';
  filter.setAttribute('aria-label', 'Filter report claims');
  const chosen = E('span', evidenceSelection.size + ' of 5 selected', 'meta');
  tools.append(filter, chosen);
  const claims = E('div');
  const settings = await api('/api/providers');
  const consent = check(consentWords(settings, 12, 8) + ' The selected claims are checked this way.');
  const verify = button(
    'Verify selected claims',
    async () => {
      try {
        if (!consent[1].checked) throw Error('Confirm usage to proceed.');
        if (!evidenceSelection.size) throw Error('Select at least one claim.');
        const run = await api('/api/runs', {
          company: report.company,
          kind: 'verification',
          provider: 'deepdive',
          report_id: evidenceReport,
          claim_ids: [...evidenceSelection],
          consent: true,
        });
        openJob(run);
      } catch (e) {
        callError(inspector, e);
      }
    },
    'primary',
  );
  const verificationBar = append(E('div', null, 'ws-actions'), consent[0], verify);
  inspector.append(tools, verificationBar, claims);
  const draw = () => {
    claims.replaceChildren();
    const q = filter.value.toLowerCase().trim();
    for (const c of report.claims.filter(
      (c) => !q || [c.company, c.field, asText(c.value ?? c.reason)].join(' ').toLowerCase().includes(q),
    ))
      claims.append(claimCard(c, chosen, inspector));
  };
  filter.oninput = draw;
  draw();
  return root;
}
function asText(x) {
  return x === undefined || x === null ? 'Not recorded' : typeof x === 'string' ? x : JSON.stringify(x);
}
function claimCard(c, chosen, host) {
  const row = E('details', null, 'ws-details'),
    summary = E('summary', null, 'claim-summary');
  const status = E('span', factState(c).toLowerCase(), 'badge ' + (c.state === 'unknown' ? 'partial' : ''));
  summary.append(E('strong', c.company + ' · ' + c.field.replaceAll('_', ' ')), status);
  row.append(
    summary,
    E('p', asText(c.value ?? c.reason ?? 'Unknown')),
    hint(c.period || 'Period not established'),
    fwQuote(c) || '',
  );
  const [checkLabel, box] = check('Select for independent verification');
  box.checked = evidenceSelection.has(c.id);
  box.onchange = () => {
    if (box.checked) {
      if (evidenceSelection.size >= 5) {
        box.checked = false;
        return;
      }
      evidenceSelection.add(c.id);
    } else evidenceSelection.delete(c.id);
    chosen.textContent = evidenceSelection.size + ' of 5 selected';
  };
  row.append(checkLabel);
  if (!c.sources.length) row.append(hint('No source linked for this claim.'));
  for (const s of c.sources) {
    const card = E('div', null, 'ws-source');
    card.append(
      E('strong', s.local_id + ' · ' + s.kind),
      E('p', s.observation),
      hint('Research observation (not verbatim) · retrieved ' + s.retrieved_on),
      safeLink(s.original_url || s.url, 'Open original source'),
      button('Inspect shared source', () => openSource(s.id, host)),
      button('Monitor source', () => {
        pendingMonitorUrl = s.url;
        setTab('watch');
      }),
    );
    row.append(card);
  }
  const reviewSelect = E('select');
  reviewSelect.setAttribute('aria-label', 'Human review for ' + c.company + ' ' + c.field);
  for (const v of ['unreviewed', 'confirmed', 'needs_review', 'disputed']) {
    const o = E('option', v.replaceAll('_', ' '));
    o.value = v;
    reviewSelect.append(o);
  }
  reviewSelect.value = c.review?.status || 'unreviewed';
  const notes = E('textarea');
  notes.placeholder = 'Human review note (not sent to a model)';
  notes.value = c.review?.note || '';
  notes.maxLength = 1000;
  notes.setAttribute('aria-label', 'Review note');
  const save = button('Save review', async () => {
    try {
      await api('/api/evidence/review', { claim_id: c.id, status: reviewSelect.value, note: notes.value });
      save.textContent = 'Saved';
    } catch (e) {
      callError(row, e);
    }
  });
  row.append(labeled('Human review', reviewSelect), notes, save);
  return row;
}
async function openSource(id, host) {
  try {
    const d = await api('/api/evidence/source/' + id);
    const panel = group('Source history', 'Canonical source URL and attributed observations across reports.');
    panel.append(safeLink(d.url, d.url));
    for (const o of d.observations || [])
      panel.append(
        append(
          E('div', null, 'ws-source'),
          E('p', o.observation),
          hint(
            'Retrieved ' +
              o.retrieved_on +
              ' · ' +
              o.local_id +
              ' · ' +
              (o.active ? 'Current' : 'Historical') +
              ' · not a verbatim snapshot',
          ),
        ),
      );
    panel.append(snapshotPanel(id));
    panel.append(button('Close source history', () => panel.remove()));
    host.prepend(panel);
    panel.scrollIntoView({ block: 'start' });
  } catch (e) {
    callError(host, e);
  }
}

async function watchPage(serial) {
  const root = E('div'),
    section = group(
      'Monitor public sources',
      'Check HTTPS pages while DeepDive is open. Store a small normalized text excerpt and fingerprint, not a hidden crawl. No model calls; a changed page is a prompt for review, not an automatic claim correction.',
    );
  const url = E('input');
  url.id = 'monitor-url';
  url.type = 'url';
  url.placeholder = 'https://example.com/news';
  if (pendingMonitorUrl) {
    url.value = pendingMonitorUrl;
    pendingMonitorUrl = null;
  }
  const label = E('input');
  label.placeholder = 'Source name';
  const interval = E('input');
  interval.type = 'number';
  interval.min = '24';
  interval.value = '24';
  const [agreed, ok] = check('Enable recurring public-page checks while this app is running.');
  section.append(
    labeled('Public source URL', url),
    labeled('Label', label),
    labeled('Interval (hours, minimum 24)', interval),
    agreed,
    button(
      'Add monitor',
      async () => {
        try {
          await api('/api/monitors', {
            url: url.value,
            label: label.value,
            interval_hours: Number(interval.value),
            consent: ok.checked,
          });
          workspaceLoad();
        } catch (e) {
          callError(section, e);
        }
      },
      'primary',
    ),
  );
  root.append(section);
  const watches = await api('/api/monitors'),
    list = group(
      'Watched sources',
      'A baseline is collected on the first check; changes are reported separately from errors.',
    );
  list.append(button('Refresh status', workspaceLoad));
  if (!watches.length) list.append(hint('No monitoring enabled yet.'));
  for (const w of watches) {
    const item = E('article', null, 'ws-details');
    item.append(
      E('h3', w.label || w.url),
      safeLink(w.url, w.url),
      hint(
        w.state +
          ' · Last checked ' +
          (w.last_checked_at || 'Not yet') +
          ' · Next check ' +
          (w.next_due_at || 'Not scheduled'),
      ),
    );
    if (w.error) item.append(notice(w.error));
    if (w.change_summary) item.append(E('p', w.change_summary));
    if (w.last_delta) {
      const delta = E('details');
      delta.append(
        E('summary', 'Last meaningful change'),
        E('strong', 'Before'),
        E('p', w.last_delta.before || ''),
        E('strong', 'After'),
        E('p', w.last_delta.after || ''),
      );
      item.append(delta);
    }
    const ctrl = E('div', null, 'ws-actions'),
      checkBtn = button('Check now', async () => {
        checkBtn.disabled = true;
        checkBtn.textContent = 'Checking public page…';
        try {
          await api('/api/monitors/' + w.id + '/check', {});
          workspaceLoad();
        } catch (e) {
          callError(item, e);
          checkBtn.disabled = false;
          checkBtn.textContent = 'Retry check';
        }
      });
    ctrl.append(
      checkBtn,
      button('Remove monitor…', () => {
        if (item.querySelector('.remove-confirm')) return;
        const box = E('div', null, 'remove-confirm');
        box.append(
          notice('Removing this watch permanently clears its local change history.'),
          button('Keep monitor', () => box.remove()),
          button(
            'Remove watch and history',
            async () => {
              try {
                await api('/api/monitors/' + w.id + '/remove', {});
                changeOffset = 0;
                workspaceLoad();
              } catch (e) {
                callError(item, e);
              }
            },
            'secondary danger',
          ),
        );
        item.append(box);
      }),
    );
    item.append(ctrl);
    list.append(item);
  }
  root.append(list, await changeReportPanel());
  return root;
}
// Order, on or off, model and a free key test for each provider, plus the free-model switch.
// Each provider appears once, as one row, in the order a run tries them.
async function providerChoices() {
  const saved = await api('/api/providers');
  const s = group(
    'Your providers',
    'Any one key is enough. A run tries the providers that are in use, from the top. Keys are added in Settings and take effect when DeepDive is reopened.',
  );
  const list = E('ol', null, 'provider-list'),
    status = E('p', '', 'meta');
  status.setAttribute('role', 'status');
  const changed = () => {
    status.textContent = 'Not saved yet.';
  };
  const renumber = () =>
    rows.forEach((r, i) => {
      r.position.textContent = String(i + 1);
      r.up.disabled = i === 0;
      r.down.disabled = i === rows.length - 1;
    });
  const rows = saved.providers.map((p) => {
    const box = E('li', null, 'provider-row'),
      position = E('span', '', 'step-number'),
      on = check('Use'),
      model = E('input'),
      models = E('datalist'),
      result = E('p', '', 'test-result');
    on[1].checked = p.enabled;
    on[1].setAttribute('aria-label', 'Use ' + p.label);
    on[1].onchange = changed;
    model.value = p.model;
    model.placeholder = p.default_model;
    model.spellcheck = false;
    model.setAttribute('aria-label', p.label + ' model');
    model.oninput = changed;
    models.id = 'models-' + p.id;
    model.setAttribute('list', models.id);
    result.setAttribute('role', 'status');
    const move = (step, pressed) => {
      const i = rows.indexOf(row),
        to = i + step;
      if (to < 0 || to >= rows.length) return;
      rows.splice(i, 1);
      rows.splice(to, 0, row);
      list.replaceChildren(...rows.map((r) => r.box));
      renumber();
      // Keep the keyboard on the row that moved, even when it reaches an end.
      (pressed.disabled ? (step < 0 ? row.down : row.up) : pressed).focus();
      status.textContent = p.label + ' is now ' + (to + 1) + ' of ' + rows.length + '. Not saved yet.';
    };
    const up = button('Up', () => move(-1, up)),
      down = button('Down', () => move(1, down));
    up.setAttribute('aria-label', 'Move ' + p.label + ' up');
    down.setAttribute('aria-label', 'Move ' + p.label + ' down');
    const test = button('Test key', async () => {
      test.disabled = true;
      result.className = 'test-result';
      result.textContent = 'Testing without spending tokens…';
      try {
        const r = await api('/api/providers/test', { id: p.id });
        result.textContent = r.ok ? r.reason : r.reason + ' ' + TEST_NEXT;
        if (!r.ok) result.className = 'test-result error-text';
        models.replaceChildren(
          ...r.models.map((m) => {
            const o = E('option');
            o.value = m;
            return o;
          }),
        );
      } catch (e) {
        result.textContent = e.message;
        result.className = 'test-result error-text';
      } finally {
        test.disabled = false;
      }
    });
    test.setAttribute('aria-label', 'Test ' + p.label + ' key');
    const name = append(
      E('div', null, 'provider-name'),
      E('strong', p.label),
      E('span', p.key_present ? 'Key saved' : 'No key', p.key_present ? 'key-state' : 'key-state partial'),
      p.key_present ? null : safeLink(p.key_url, 'Get a key'),
    );
    box.append(
      position,
      name,
      model,
      models,
      on[0],
      append(E('div', null, 'provider-actions'), up, down, test),
      result,
    );
    const row = { id: p.id, box, position, up, down, on: on[1], model };
    return row;
  });
  list.append(...rows.map((r) => r.box));
  renumber();
  const free = check(
    'Also try free OpenCode models first. Some of them may keep what you type and use it to improve the model.',
  );
  free[1].checked = saved.use_free;
  free[1].onchange = changed;
  const save = button(
    'Save provider choices',
    async () => {
      try {
        await api('/api/providers', {
          providers: rows.map((r) => ({ id: r.id, enabled: r.on.checked, model: r.model.value.trim() })),
          use_free: free[1].checked,
        });
        $('#usage').checked = false;
        await loadRoute();
        status.textContent = 'Saved. No research started.';
      } catch (e) {
        status.textContent = 'Could not save: ' + e.message;
      }
    },
    'primary',
  );
  s.append(list, free[0], append(E('div', null, 'ws-actions'), save, status));
  return s;
}
async function providersPage() {
  const cfg = await api('/api/config');
  const root = E('div');
  const s = group('Also on this Mac');
  const list = E('ul', null, 'status-list');
  const status = (name, ok, state, guide, ...extra) =>
    list.append(
      append(
        E('li'),
        E('strong', name),
        E('span', state, ok ? 'key-state' : 'key-state partial'),
        E('p', guide, 'meta'),
        ...extra,
      ),
    );
  // Provider keys are listed once, above.
  for (const x of (cfg.dependencies || []).filter((x) => x.name === 'OpenCode v2' || x.name === 'Tavily key')) {
    const extra = [safeLink(x.url, x.name === 'Tavily key' ? 'Tavily key page' : 'OpenCode setup guide')];
    if (!x.available && x.command) extra.push(E('pre', x.command, 'synth-preview'));
    const tavily = x.name === 'Tavily key';
    status(
      tavily ? 'Tavily (optional)' : x.name,
      x.available,
      tavily ? (x.available ? 'Key saved' : 'No key') : x.available ? 'Detected' : 'Not detected',
      x.guide,
      ...extra,
    );
  }
  status('Python', true, 'Running', 'The research engine that serves this page.');
  s.append(list);
  if (window.webkit?.messageHandlers?.native) {
    const a = E('a', 'Open Settings', 'secondary');
    a.href = '/settings';
    s.append(a);
  }
  root.append(await providerChoices(), s);
  const methods = group(
    'Specialist pipelines',
    'The competitor skill, lead-magnet extraction, market sizing and technical research have separate prompts and structural validators.',
  );
  for (const p of cfg.pipelines || [])
    methods.append(
      append(
        E('div', null, 'ws-row'),
        append(E('div'), E('strong', p.label), E('p', p.description)),
        button(p.requires_claims ? 'Select claims' : 'Start research', () => {
          if (p.requires_claims) {
            setTab('evidence');
            return;
          }
          view('new');
          $('#usage').checked = false;
          setPipeline(p.id);
        }),
      ),
    );
  root.append(
    methods,
    notice(
      'Source-access limitations and unknown financial fields remain visible. Structural validation is not factual certification.',
    ),
  );
  return root;
}
function renderSpecial(d, j) {
  reportData = d;
  const root = $('#report-body');
  root.replaceChildren();
  const header = E('div', null, 'report-header');
  header.append(
    append(
      E('div', null, 'report-title-line'),
      E('h1', d.title || j.company),
      E('span', sentence(d.status || 'draft'), 'badge partial'),
    ),
    E('p', asText(d.scope), 'report-offer'),
    hint('Separate ' + j.kind.replaceAll('_', ' ') + ' report · ' + j.model + ' · ' + j.effort),
  );
  if (j.research_brief) header.append(E('h3', 'Requested research brief'), E('p', j.research_brief, 'dd-brief-print'));
  const actions = E('div', null, 'report-actions');
  actions.append(button('Print / Save PDF', nativePrint, 'primary'));
  for (const [name, label] of [
    ['dossier.json', 'Export JSON'],
    ['dossier.md', 'Export Markdown'],
  ]) {
    const a = E('a', label, 'secondary');
    a.href = '/api/runs/' + j.id + '/' + name;
    actions.append(a);
  }
  actions.append(presentationLink(j.id));
  actions.append(button('Back to workspace', () => view('method')));
  header.append(actions);
  root.append(header, E('p', d.summary || '', 'report-offer'));
  if (typeof gsMount === 'function') {
    const overlay = gsMount({
      topic: d.title || j.company || 'Research report',
      subject: j.company || d.title,
      ordinary: true,
      report: d,
      revision: d.report_hash || d.revision || j.id || 'local report',
    });
    overlay.classList.add('gs-report-context');
    root.append(overlay);
  }
  root.append(fwSpecialEdition(d));
  if (typeof reportTimeline === 'function') root.append(reportTimeline(d));
  const content = E('article', null, 'report-content specialist-report');
  for (const section of d.sections || []) {
    const block = E('section');
    block.append(E('h2', section.title));
    for (const r of section.rows || []) {
      const entry = E('article', null, 'entry');
      entry.append(
        E('h3', r.label),
        E('p', r.detail),
        hint([r.state, r.verdict, r.claim_id].filter(Boolean).join(' · ')),
      );
      for (const [k, v] of Object.entries(r))
        if (!['label', 'detail', 'state', 'source_ids', 'verdict', 'claim_id'].includes(k) && v !== null)
          entry.append(hint((k === 'quote' ? 'Quoted from the source' : k.replaceAll('_', ' ')) + ': ' + asText(v)));
      for (const sid of r.source_ids || []) {
        const a = E('a', sid, 'citation');
        a.href = '#special-source-' + sid;
        entry.append(a);
      }
      block.append(entry);
    }
    content.append(block);
  }
  const gap = E('section');
  gap.append(E('h2', 'Coverage gaps'));
  for (const g of d.gaps || []) gap.append(E('p', g));
  content.append(gap);
  const sources = E('section');
  sources.append(E('h2', 'Source ledger'));
  for (const x of d.sources || []) {
    const row = E('article', null, 'entry source');
    row.id = 'special-source-' + x.id;
    row.append(
      E('strong', x.id + ' · ' + x.title),
      E('p', x.observation),
      hint(
        'Accessed ' +
          x.accessed_on +
          ' · ' +
          x.kind +
          (x.current === false ? ' · historical revision, not current evidence' : ''),
      ),
      safeLink(x.url, x.url),
    );
    sources.append(row);
  }
  content.append(sources);
  root.append(content);
  view('report');
}

async function fwPlaybooksPage() {
  const root = E('section', null, 'fw-playbooks');
  const intro = group(
    'Playbooks',
    'Save a repeatable scope and its limits. Opening or saving a playbook never starts research, accepts an estimate or schedules a run.',
  );
  root.append(intro);
  const items = E('div'),
    editor = E('div'),
    status = E('p', '', 'meta');
  status.setAttribute('role', 'status');
  intro.append(items, editor, status);
  let seq = 0;
  const val = (v, def = '') => (v == null ? def : String(v));
  const rows = (r) =>
    Array.isArray(r) ? r : Array.isArray(r?.playbooks) ? r.playbooks : Array.isArray(r?.items) ? r.items : [];
  const latest = (p) => p?.latest || p?.current || p?.versions?.[p.versions.length - 1] || p || {};
  const config = (p) => p.config || p.definition || p.payload || p;
  function edit(source = null, prevId = null) {
    editor.replaceChildren();
    const d = config(source || {}),
      scope = d.scope || {},
      settings = d.scenario || {};
    const f = E('form', null, 'fw29-form'),
      heading = E('h3', prevId ? 'Revise playbook' : 'New playbook');
    f.append(heading);
    const mk = (lab, initial, placeholder, cap = 160) => {
      const input = intelInput('input', { type: 'text', maxlength: cap, placeholder });
      input.value = initial;
      input.setAttribute('aria-label', lab);
      return input;
    };
    const name = mk('Playbook name', val(d.name), 'e.g. Supplier research pilot', 80),
      company = mk('Playbook subject', val(scope.company), 'Company or research subject'),
      site = mk('Public website', val(scope.website), 'https://…', 500),
      market = mk('Market scope', val(scope.market), 'Buyer group and geography', 300);
    name.required = true;
    company.required = true;
    const kind = E('select');
    for (const [k, n] of [
      ['competitor', 'Competitor breakdown'],
      ['technical', 'Technical research'],
      ['market_sizing', 'Market sizing'],
      ['lead_magnets', 'Lead magnets'],
    ])
      kind.append(intelOpt(k, n));
    kind.value = d.kind || 'competitor';
    kind.setAttribute('aria-label', 'Playbook research type');
    const share = intelInput('input', {
      type: 'number',
      min: 0,
      max: 100,
      step: 'any',
      placeholder: 'No assumed share',
    });
    if (settings.share_pct != null) share.value = settings.share_pct;
    share.setAttribute('aria-label', 'Optional scenario share (%)');
    const fs = E('div', null, 'fw29-fields');
    fs.append(labeled('Name', name), labeled('Research type', kind), labeled('Subject', company));
    const more = intelFold(
      'Scope and saved assumptions',
      labeled('Public website', site),
      labeled('Market scope', market),
      labeled('Optional scenario share (%)', share),
      hint(
        'Any percentage is a reusable hypothetical input, not a verified share. Running still requires separate approval.',
      ),
    );
    const submit = E('button', prevId ? 'Save new version' : 'Save playbook', 'primary');
    submit.type = 'submit';
    const cancel = button('Cancel edit', () => editor.replaceChildren(), 'sample');
    f.append(fs, more, submit, cancel);
    f.onsubmit = async (ev) => {
      ev.preventDefault();
      if (!f.reportValidity()) return;
      submit.disabled = true;
      status.textContent = 'Saving this local version…';
      try {
        const payload = {
          name: name.value.trim(),
          kind: kind.value,
          scope: { company: company.value.trim(), website: site.value.trim(), market: market.value.trim() },
          research: {},
          scenario: { ...settings },
        };
        if (share.value === '') delete payload.scenario.share_pct;
        else payload.scenario.share_pct = +share.value;
        if (!payload.scope.website) delete payload.scope.website;
        if (!payload.scope.market) delete payload.scope.market;
        await api(prevId ? '/api/playbooks/' + encodeURIComponent(prevId) + '/revise' : '/api/playbooks', payload);
        editor.replaceChildren();
        status.textContent = 'Saved. No research started.';
        await load();
      } catch (e) {
        status.textContent = 'Could not save: ' + e.message;
      } finally {
        submit.disabled = false;
      }
    };
    editor.append(f);
    name.focus();
  }
  function displayVersion(doc, one, out) {
    const x = config(one),
      v = one.version ?? one.version_number ?? doc.version ?? 'not numbered';
    const d = group('Playbook details', 'Version ' + v + ' · local settings only.');
    const listed = E('dl', null, 'run-receipt');
    for (const [k, t] of [
      ['name', 'Name'],
      ['kind', 'Research type'],
      ['scope', 'Scope'],
      ['scenario', 'Scenario assumptions'],
    ])
      listed.append(append(E('div'), E('dt', t), E('dd', fwString(x[k]) || 'None supplied')));
    d.append(listed);
    const act = E('div', null, 'ws-actions');
    act.append(
      button('Use as research draft', () => {
        const form = $('#research');
        view('new');
        setPipeline(x.kind || 'competitor');
        $('#company').value = x.scope?.company || '';
        $('#website').value = x.scope?.website || '';
        $('#market').value = x.scope?.market || '';
        $('#usage').checked = false;
        window.fwScenarioPlaybookDraft = {
          name: x.name,
          version: v,
          subject: x.scope?.company || '',
          settings: { ...(x.scenario || {}) },
        };
        $('#form-message').textContent =
          'Playbook loaded as a draft. Inspect its limits and approve before starting. Saved scenario assumptions are available only for this exact subject and are not applied.';
        $('#company').focus();
      }),
    );
    act.append(button('Revise this playbook', () => edit(x, doc.id || doc.playbook_id)));
    const ex = button('Export playbook JSON', () => {
      const data = JSON.stringify(doc, null, 2);
      if (window.webkit?.messageHandlers?.native) {
        const ta = E('textarea');
        ta.readOnly = true;
        ta.value = data;
        ta.setAttribute('aria-label', 'Playbook JSON');
        out.append(ta);
        ta.focus();
        ta.select();
        return;
      }
      const uri = URL.createObjectURL(new Blob([data], { type: 'application/json' })),
        a = E('a');
      a.href = uri;
      a.download = 'DeepDive-playbook.json';
      a.click();
      setTimeout(() => URL.revokeObjectURL(uri), 1000);
    });
    act.append(ex);
    if (x.contract_receipt?.sha256) {
      d.append(
        hint('Contract snapshot ' + x.contract_receipt.sha256.slice(0, 12) + ' · versioned, no saved approval.'),
      );
      const link = E('a', 'Export reusable skill ZIP', 'secondary');
      link.href =
        '/api/playbooks/' + encodeURIComponent(doc.id || doc.playbook_id) + '/skill/' + encodeURIComponent(v) + '.zip';
      link.setAttribute('download', 'DeepDive-playbook-v' + v + '.zip');
      act.append(link);
    }
    d.append(act);
    out.replaceChildren(d);
  }
  async function load() {
    const ticket = ++seq;
    items.replaceChildren(hint('Reading playbooks on this Mac…'));
    try {
      const data = await api('/api/playbooks');
      if (ticket !== seq) return;
      items.replaceChildren();
      items.append(button('Create playbook', () => edit(), 'primary'));
      const list = rows(data);
      if (!list.length) {
        items.append(hint('No saved playbooks. Save a scope to reuse it without rerunning research.'));
        return;
      }
      for (const p of list) {
        const one = latest(p),
          cfg = config(one),
          id = p.id || p.playbook_id,
          entry = E('article', null, 'fw-playbook-entry'),
          detail = E('div');
        entry.append(
          E('strong', cfg.name || p.name || 'Saved playbook'),
          hint(
            (cfg.kind || p.kind || 'Research') +
              ' · ' +
              (p.version_count ?? p.version ?? one.version ?? 'Unknown') +
              ' version(s)',
          ),
          button('Inspect ' + (cfg.name || p.name || 'playbook'), async () => {
            detail.replaceChildren(hint('Opening saved versions…'));
            try {
              const doc = await api('/api/playbooks/' + encodeURIComponent(id));
              const vs = Array.isArray(doc.versions) ? doc.versions : [],
                selected = latest(doc);
              displayVersion({ ...doc, id }, selected, detail);
              if (vs.length > 1) {
                const vsel = E('select');
                vsel.setAttribute('aria-label', 'Saved playbook version');
                vs.forEach((v, i) =>
                  vsel.append(intelOpt(String(i), 'Version ' + (v.version ?? v.version_number ?? i + 1))),
                );
                vsel.value = String(
                  Math.max(
                    0,
                    vs.findIndex((v) => v.version === selected.version),
                  ),
                );
                const list = E('div');
                detail.prepend(append(list, labeled('Version history', vsel)));
                vsel.onchange = () => {
                  displayVersion({ ...doc, id }, vs[+vsel.value], detail);
                  detail.prepend(list);
                };
              }
            } catch (err) {
              detail.replaceChildren(hint(err.message));
            }
          }),
          detail,
        );
        items.append(entry);
      }
    } catch (err) {
      if (ticket === seq)
        items.replaceChildren(hint('Playbook library unavailable: ' + err.message), button('Retry playbooks', load));
    }
  }
  await load();
  const health = E('div');
  root.append(
    intelFold(
      'Background scheduler status',
      hint('Read-only health check. Installing or enabling background execution is a separate opt-in step.'),
      button('Check scheduler status', async () => {
        health.replaceChildren(hint('Checking local scheduler state…'));
        try {
          const v = await api('/api/scheduler/status');
          const dl = E('dl', null, 'run-receipt');
          for (const [k, label] of [
            ['state', 'State'],
            ['status', 'Status'],
            ['installed', 'Helper installed'],
            ['enabled', 'Enabled'],
            ['running', 'Running'],
            ['scheduler_active', 'Active'],
            ['last_checked', 'Last checked'],
            ['last_tick', 'Last tick'],
            ['background_allowed', 'Background dispatch'],
          ])
            if (v[k] != null) dl.append(append(E('div'), E('dt', label), E('dd', fwString(v[k]) || 'Not recorded')));
          health.replaceChildren(
            dl,
            E('p', v.note || v.activation || v.scope || 'Status only; no background setting was changed.', 'meta'),
          );
        } catch (e) {
          health.replaceChildren(hint('Status unavailable: ' + e.message));
        }
      }),
      health,
    ),
  );
  return root;
}
