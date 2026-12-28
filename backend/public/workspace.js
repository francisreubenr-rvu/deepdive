'use strict';
let wsTab = 'evidence',
  evidenceReport = null,
  evidenceSelection = new Set(),
  wsSerial = 0,
  selectedBatch = null,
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
function setTab(tab) {
  wsTab = tab;
  document
    .querySelectorAll('[data-workspace]')
    .forEach((b) => b.setAttribute('aria-selected', String(b.dataset.workspace === tab)));
  workspaceLoad();
}
document.querySelectorAll('[data-workspace]').forEach((b) => {
  b.onclick = () => setTab(b.dataset.workspace);
  b.addEventListener('keydown', (e) => {
    const tabs = [...document.querySelectorAll('[data-workspace]')];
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
  wsTab = 'evidence';
  document
    .querySelectorAll('[data-workspace]')
    .forEach((b) => b.setAttribute('aria-selected', String(b.dataset.workspace === 'evidence')));
  view('method');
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
        batch: 'Reading saved batches and dispatch receipts…',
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
    else if (wsTab === 'batch') node = await batchPage(serial);
    else if (wsTab === 'watch') node = await watchPage(serial);
    else if (wsTab === 'strategy') node = await strategyPage();
    else if (wsTab === 'retrieve') node = await retrievalPage();
    else if (wsTab === 'benchmark') {
      node = await benchmarkPage();
      node.prepend(fwCalibrationPanel());
    } else node = await providersPage();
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
    metrics.append(append(E('div', null, 'ws-metric'), E('strong', stats[key] ?? '—'), E('span', t)));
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
  const consent = check(
    'Approve up to 4 Grok calls (planning only unless fallback approved), 8 Tavily basic searches and 10 free worker attempts to check selected claims. The claims are sent to these providers, and some free OpenCode models may use them to improve their models.',
  );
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
  const synthPanel = E('div');
  const previewBtn = button('Preview optional DeepSeek synthesis', async () => {
    synthPanel.replaceChildren();
    try {
      const preview = await api('/api/evidence/synthesis-preview', {
        report_id: evidenceReport,
        claim_ids: [...evidenceSelection],
      });
      const section = group(
        'Approve exact public evidence',
        'OpenCode + DeepSeek Flash receives this text only. One paid request, no search, no human review notes, no automatic fallback.',
      );
      const text = E('pre', preview.text, 'synth-preview');
      const [agree, ok] = check('Approve this exact text for paid DeepSeek synthesis. This does not verify claims.');
      const go = button(
        'Synthesize with DeepSeek',
        async () => {
          try {
            const run = await api('/api/evidence/synthesize', {
              report_id: evidenceReport,
              claim_ids: [...evidenceSelection],
              digest: preview.digest,
              consent: ok.checked,
            });
            openJob(run);
          } catch (e) {
            callError(section, e);
          }
        },
        'primary',
      );
      const settings = E('details', null, 'ws-details');
      settings.append(
        E('summary', 'Fixed provider instructions and limits'),
        E('pre', preview.fixed_instructions, 'synth-preview'),
        hint(
          preview.model + ' · ' + preview.destination + ' · ' + preview.max_output_tokens + ' maximum output tokens',
        ),
      );
      section.append(text, settings, agree, go);
      synthPanel.append(section);
    } catch (e) {
      callError(synthPanel, e);
    }
  });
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
    c.quote ? hint('Quoted from the source: “' + c.quote + '”') : '',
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
async function batchPage(serial) {
  const root = E('div');
  root.append(
    fwBatchComposer((b) => {
      selectedBatch = b.id;
      workspaceLoad();
    }),
  );
  const list = await api('/api/batches');
  const saved = group(
    'Saved batches',
    'Paused and interrupted batches do not automatically launch new jobs after restart.',
  );
  for (const b of list) {
    saved.append(
      append(
        E('div', null, 'ws-row'),
        append(
          E('div'),
          E('strong', (b.pilot_mode ? 'Pilot · ' : '') + b.count + ' companies · ' + b.state),
          hint(
            'Jobs used ' +
              b.attempts_used +
              '/' +
              b.max_jobs +
              ' · dispatches ' +
              (b.dispatches_used ?? 'unknown') +
              '/' +
              (b.max_dispatches ?? 'unknown') +
              ' · ' +
              asText(b.counts),
          ),
        ),
        button('Open batch', () => {
          selectedBatch = b.id;
          workspaceLoad();
        }),
      ),
    );
  }
  if (!list.length) saved.append(hint('No batches yet.'));
  root.append(saved);
  if (selectedBatch && list.some((x) => x.id === selectedBatch)) {
    const d = await api('/api/batches/' + selectedBatch);
    const detail = group('Batch progress', d.state + ' · ' + d.attempts_used + '/' + d.max_jobs + ' accepted jobs');
    detail.append(
      hint(
        'Provider dispatches: ' +
          (d.dispatches_used ?? 'unknown') +
          '/' +
          (d.max_dispatches ?? 'unknown') +
          ' · remaining ' +
          (d.dispatches_remaining ?? 'unknown') +
          ' · per job ' +
          (d.request_cap ?? 'unknown') +
          '. Cost is not metered in dollars.',
      ),
    );
    const ctrl = E('div', null, 'ws-actions');
    for (const [label, action] of [
      ['Pause after active job', 'pause'],
      ['Resume', 'resume'],
      ['Cancel batch', 'cancel'],
    ])
      ctrl.append(
        button(label, async () => {
          try {
            await api('/api/batches/' + d.id + '/' + action, {});
            workspaceLoad();
          } catch (e) {
            callError(detail, e);
          }
        }),
      );
    ctrl.append(button('Refresh', workspaceLoad));
    detail.append(ctrl);
    for (const item of d.items) {
      const row = E('div', null, 'ws-row');
      row.append(append(E('div'), E('strong', item.company), hint(item.state + ' · ' + (item.detail || ''))));
      if (item.run_id)
        row.append(
          button('View run', async () => {
            try {
              openJob(await api('/api/runs/' + item.run_id));
            } catch (e) {
              callError(detail, e);
            }
          }),
        );
      if (['failed', 'interrupted', 'cancelled', 'clarification'].includes(item.state))
        row.append(
          button('Retry', async () => {
            try {
              await api('/api/batches/' + d.id + '/retry', { index: item.index });
              workspaceLoad();
            } catch (e) {
              callError(detail, e);
            }
          }),
        );
      if (d.pilot_mode) fwPilotReceipt(d, item, row);
      detail.append(row);
    }
    root.append(detail);
  }
  return root;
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
          button('Remove watch and history', async () => {
            try {
              await api('/api/monitors/' + w.id + '/remove', {});
              changeOffset = 0;
              workspaceLoad();
            } catch (e) {
              callError(item, e);
            }
          }),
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
async function providersPage() {
  const cfg = await api('/api/config');
  const root = E('div'),
    s = group(
      'DeepDive research engine',
      'Grok plans; Tavily collects; zero-price OpenCode workers synthesize. Grok fallback is approved per report.',
    );
  if (window.webkit?.messageHandlers?.native) {
    const a = E('a', 'Open native Settings', 'secondary');
    a.href = '/settings';
    s.append(a);
  }
  for (const x of cfg.dependencies || []) {
    const block = E('article', null, 'ws-details');
    block.append(
      E('h3', x.name),
      E('span', x.available ? 'Detected' : 'Not detected', 'badge ' + (x.available ? '' : 'partial')),
      E('p', x.guide),
      safeLink(x.url, 'Official setup guide'),
    );
    if (!x.available && x.command) block.append(E('pre', x.command, 'synth-preview'));
    s.append(block);
  }
  root.append(s);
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
          $('#engine').value = 'deepdive';
          $('#usage').checked = false;
          updateEngine();
          $('#pipeline').value = p.id;
          $('#pipeline').dispatchEvent(new Event('change'));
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
      E('span', String(d.status || 'draft').toUpperCase(), 'badge partial'),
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

function fwBatchComposer(onCreated) {
  const host = group(
      'Create a batch',
      'Use a short pilot to measure completion, evidence gaps and review effort before scaling. Only one research job may run at a time.',
    ),
    form = E('form');
  form.className = 'fw29-form';
  const src = E('textarea');
  src.rows = 6;
  src.maxLength = 200000;
  src.placeholder = 'One company per line, or CSV with company, website and market columns';
  src.required = true;
  src.setAttribute('aria-label', 'Company list or CSV');
  const file = E('input');
  file.type = 'file';
  file.accept = '.csv,.txt';
  const mode = E('select');
  mode.setAttribute('aria-label', 'Batch mode');
  mode.append(intelOpt('standard', 'Standard batch'), intelOpt('pilot', 'Pilot · 5–10 distinct companies'));
  const jobs = intelInput('input', { type: 'number', min: 1, max: 200, required: true, step: 1 }),
    cap = E('select'),
    total = intelInput('input', { type: 'number', min: 1, max: 400, required: true, step: 1 });
  jobs.value = '20';
  total.value = '40';
  cap.append(intelOpt('1', '1 · no repair'), intelOpt('2', '2 · at most one repair'));
  cap.value = '2';
  cap.setAttribute('aria-label', 'Dispatch ceiling per job');
  jobs.setAttribute('aria-label', 'Maximum accepted jobs (including explicit retries)');
  total.setAttribute('aria-label', 'Aggregate provider dispatch ceiling');
  const [backgroundLine, background] = check(
    'Allow this approved batch to dispatch within these ceilings while the separately enabled background helper runs. This does not enable or install the helper.',
  );
  const controls = E('div', null, 'fw29-fields');
  controls.append(
    labeled('Maximum accepted jobs (including explicit retries)', jobs),
    labeled('Dispatch ceiling per job', cap),
    labeled('Aggregate provider dispatch ceiling', total),
  );
  const note = E('p', null, 'meta'),
    [line, yes] = check(
      'I approve the named companies, maximum jobs and provider dispatches for this batch. Codex usage is unmetered in dollars.',
    );
  const go = E('button', 'Start batch', 'primary');
  go.type = 'submit';
  go.disabled = true;
  const msg = E('div');
  msg.setAttribute('aria-live', 'polite');
  let busy = false;
  function policy(reset = true) {
    if (reset) yes.checked = false;
    const k = Number(jobs.value) * Number(cap.value);
    total.max = String(Math.min(400, Math.max(1, k)));
    note.textContent =
      'At most ' +
      (jobs.value || '0') +
      ' accepted jobs and ' +
      (total.value || '0') +
      ' provider dispatches across the batch, including repairs. Cost: unmetered subscription. ' +
      (mode.value === 'pilot' ? 'Pilot requires 5–10 distinct companies.' : '');
    go.disabled = busy || !yes.checked || !src.value.trim() || !form.checkValidity();
  }
  mode.onchange = () => {
    if (mode.value === 'pilot') {
      jobs.value = '10';
      cap.value = '1';
      total.value = '10';
      jobs.max = '20';
    } else {
      jobs.max = '200';
      jobs.value = '20';
      cap.value = '2';
      total.value = '40';
    }
    policy();
  };
  jobs.oninput = () => policy();
  cap.onchange = () => {
    total.value = String(Math.min(+jobs.value * +cap.value, +total.value || 400));
    policy();
  };
  total.oninput = () => policy();
  background.onchange = () => policy();
  src.oninput = () => policy();
  yes.onchange = () => policy(false);
  file.onchange = async () => {
    if (file.files?.[0]) {
      if (file.files[0].size > 200000) {
        msg.textContent = 'File too large; use a CSV under 200 KB.';
        file.value = '';
        return;
      }
      src.value = await file.files[0].text();
      policy();
    }
  };
  form.append(
    labeled('Batch mode', mode),
    src,
    intelFold('Import list or edit dispatch ceilings', labeled('Or import a CSV', file), controls, backgroundLine),
    note,
    line,
    go,
    msg,
  );
  host.append(form);
  policy(false);
  form.onsubmit = async (ev) => {
    ev.preventDefault();
    if (busy || !yes.checked || !form.reportValidity()) return;
    busy = true;
    go.disabled = true;
    msg.textContent = 'Saving the approved batch and its ceilings…';
    try {
      const b = await api('/api/batches', {
        companies: src.value,
        max_jobs: +jobs.value,
        request_cap: +cap.value,
        max_dispatches: +total.value,
        pilot_mode: mode.value === 'pilot',
        background_allowed: background.checked,
        budget_usd: null,
        consent: true,
      });
      onCreated(b);
    } catch (e) {
      msg.setAttribute('role', 'alert');
      msg.textContent = e.message;
      yes.checked = false;
    } finally {
      busy = false;
      policy(false);
    }
  };
  return host;
}
function fwPilotReceipt(b, item, row) {
  const vals = (typeof item.metrics === 'object' && item.metrics) || {};
  const meter = E('dl', null, 'run-receipt');
  for (const [k, title] of [
    ['elapsed_seconds', 'Elapsed seconds'],
    ['searches', 'Reported searches'],
    ['validation', 'Validation'],
    ['operator_review_minutes', 'Operator review (min)'],
    ['abstention_reason', 'Reason for abstention'],
  ]) {
    const v = item[k] ?? vals[k];
    meter.append(append(E('div'), E('dt', title), E('dd', v == null || v === '' ? 'Not recorded' : fwString(v))));
  }
  const m = intelInput('input', {
    type: 'number',
    min: 0,
    max: 1440,
    step: '.1',
    placeholder: 'Actual minutes worked',
  });
  m.setAttribute('aria-label', 'Operator review minutes for ' + item.company);
  if (item.operator_review_minutes != null) m.value = item.operator_review_minutes;
  const out = E('p', '', 'meta');
  out.setAttribute('role', 'status');
  const save = button('Save review minutes', async () => {
    if (m.value === '' || !m.reportValidity()) {
      out.textContent = 'Enter a non-negative time in minutes.';
      return;
    }
    save.disabled = true;
    try {
      await api('/api/batches/' + encodeURIComponent(b.id) + '/review', {
        index: item.index,
        operator_review_minutes: +m.value,
      });
      out.textContent = 'Recorded locally.';
      const dd = meter.querySelectorAll('dd')[3];
      if (dd) dd.textContent = m.value;
    } catch (e) {
      out.textContent = e.message;
    } finally {
      save.disabled = false;
    }
  });
  const box = E('div');
  box.append(meter);
  if (item.state === 'ready') box.append(labeled('Operator review minutes', m), save, out);
  else box.append(hint('Review time can be recorded only after this report is ready.'));
  row.append(intelFold('Pilot metrics · ' + item.company, box));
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
      research = d.research || {},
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
    const kind = E('select'),
      cap = E('select');
    for (const [k, n] of [
      ['competitor', 'Competitor breakdown'],
      ['technical', 'Technical research'],
      ['market_sizing', 'Market sizing'],
      ['lead_magnets', 'Lead magnets'],
    ])
      kind.append(intelOpt(k, n));
    kind.value = d.kind || 'competitor';
    kind.setAttribute('aria-label', 'Playbook research type');
    cap.append(intelOpt('1', '1 · no repair'), intelOpt('2', '2 · at most one repair'));
    cap.value = String(research.request_cap || 1);
    cap.setAttribute('aria-label', 'Playbook dispatch ceiling');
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
      labeled('Playbook dispatch ceiling', cap),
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
          research: { request_cap: +cap.value },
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
      ['research', 'Limits'],
      ['scenario', 'Scenario assumptions'],
    ])
      listed.append(append(E('div'), E('dt', t), E('dd', fwString(x[k]) || 'None supplied')));
    d.append(listed);
    const act = E('div', null, 'ws-actions');
    act.append(
      button('Use as research draft', () => {
        const form = $('#research');
        view('new');
        $('#engine').value = 'deepdive';
        updateEngine();
        $('#pipeline').value = x.kind || 'competitor';
        $('#pipeline').dispatchEvent(new Event('change'));
        $('#company').value = x.scope?.company || '';
        $('#website').value = x.scope?.website || '';
        $('#market').value = x.scope?.market || '';
        $('#research-request-cap').value = String(x.research?.request_cap || 1);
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
