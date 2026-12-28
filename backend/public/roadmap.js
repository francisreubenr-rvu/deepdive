'use strict';
// New tools remain read-only until their individual, explicit action is requested.
function presentationLink(id) {
  const a = E('a', 'Export presentation (.pptx)', 'secondary');
  a.href = '/api/runs/' + id + '/presentation.pptx';
  return a;
}
function strategyCard(d) {
  const card = group(d.title, d.summary);
  card.append(E('span', d.status, 'badge ' + d.status));
  if (d.kind === 'strategy') card.append(reportTimeline(d));
  for (const s of d.sections || []) {
    const block = E('details', null, 'ws-details');
    block.append(E('summary', s.title));
    for (const r of s.rows || []) {
      const row = append(E('article', null, 'entry'), E('h3', r.label), E('p', r.detail), hint(r.state));
      for (const [key, val] of Object.entries(r)) {
        if (!['label', 'detail', 'state', 'source_ids'].includes(key) && val != null && val !== '') {
          if (key.endsWith('_url')) row.append(safeLink(val, key.replaceAll('_', ' ')));
          else row.append(hint(key.replaceAll('_', ' ') + ': ' + asText(val)));
        }
      }
      for (const id of r.source_ids || []) {
        const src = d.sources.find((x) => x.id === id);
        if (src) row.append(safeLink(src.url, id + ' · ' + src.title));
      }
      block.append(row);
    }
    card.append(block);
  }
  for (const g of d.gaps || []) card.append(hint(g));
  return card;
}
async function strategyPage() {
  const host = E('div'),
    pilot = await api('/api/strategy/pilot'),
    head = group(
      'Combine evidence into a strategy',
      'Two independent pipelines. A collects real assets. B compares competitors. The combined output is a proposed strategy, not an invented performance report.',
    );
  const save = button(
    'Save Mirra pilot reports',
    async () => {
      save.disabled = true;
      try {
        const r = await api('/api/strategy/save-pilot', {});
        const msg = notice('Both reports saved without changing the originals.');
        msg.append(
          button('View unified strategy', () => openJob(r.strategy)),
          button('View five lead magnets', () => openJob(r.magnets)),
        );
        head.append(msg);
      } catch (e) {
        callError(head, e);
      } finally {
        save.disabled = false;
      }
    },
    'primary',
  );
  head.append(save);
  host.append(head, strategyCard(pilot.magnets), strategyCard(pilot.strategy));
  const select = group(
    'Combine your own reports',
    'Choose saved results for the same company. Existing reports remain unchanged; no model call.',
  );
  const jobs = await api('/api/runs');
  const a = E('select'),
    b = E('select');
  for (const [el, kind] of [
    [a, 'competitor'],
    [b, 'lead_magnets'],
  ]) {
    const ph = E('option', 'Select a ready report');
    ph.value = '';
    el.append(ph);
    for (const j of jobs.filter((x) => x.state === 'ready' && (x.kind || 'competitor') === kind)) {
      const o = E('option', j.company + ' · ' + j.report_status);
      o.value = j.id;
      el.append(o);
    }
  }
  select.append(
    labeled('Pipeline B · competitor dossier', a),
    labeled('Pipeline A · lead magnets', b),
    button(
      'Build unified strategy',
      async () => {
        try {
          openJob(await api('/api/strategy/combine', { competitor_id: a.value, magnets_id: b.value }));
        } catch (e) {
          callError(select, e);
        }
      },
      'primary',
    ),
  );
  host.append(select);
  return host;
}
function snapshotPanel(id) {
  const host = group(
    'Versioned source captures',
    'Fetch only this cited, public HTTPS page. Captures are small exact excerpts, not a full copy. Never treats source text as an instruction.',
  );
  const history = E('div');
  const tc = E('textarea');
  tc.rows = 2;
  tc.maxLength = 200;
  tc.placeholder = 'Optional exact words to locate';
  tc.setAttribute('aria-label', 'Optional exact excerpt');
  const [agree, ok] = check('Allow a public-page request for this source.');
  const refresh = async () => {
    try {
      const rows = await api('/api/snapshots/source/' + id);
      history.replaceChildren();
      if (!rows.length) history.append(hint('No independently captured source excerpts yet.'));
      for (const r of rows) {
        const c = group('Version ' + r.version, r.retrieved_at + ' · ' + r.provenance);
        c.append(
          E('blockquote', r.excerpt || 'No excerpt'),
          safeLink(r.final_url || r.url, 'Captured source'),
          hint('SHA-256 ' + r.content_sha256),
        );
        if (r.screenshot_available) {
          const img = E('img');
          img.src = '/api/snapshots/' + r.id + '/image';
          img.alt = 'User-supplied source crop, not independently verified';
          img.className = 'source-crop';
          c.append(img, hint(r.screenshot_provenance || 'User-supplied crop'));
        } else if (r.screenshot_permitted) {
          const f = E('input');
          f.type = 'file';
          f.accept = 'image/png';
          const [rights, rightsCheck] = check('I have permission to reproduce this small crop.');
          const [pub, pubCheck] = check(
            'This crop contains only public source content, no personal or confidential content.',
          );
          c.append(
            labeled('Optional narrow PNG crop ≤1100 × 440, 350 KB', f),
            rights,
            pub,
            button('Attach permitted crop', async () => {
              try {
                const file = f.files[0];
                if (!file || file.size > 350000) throw Error('Choose a PNG under 350 KB.');
                if (!rightsCheck.checked || !pubCheck.checked) throw Error('Confirm both permissions.');
                const arr = new Uint8Array(await file.arrayBuffer());
                let binary = '';
                for (let i = 0; i < arr.length; i++) binary += String.fromCharCode(arr[i]);
                await api('/api/snapshots/screenshot', {
                  snapshot_id: r.id,
                  png: btoa(binary),
                  rights_confirmed: true,
                  public_source_confirmed: true,
                });
                await refresh();
              } catch (e) {
                callError(c, e);
              }
            }),
          );
        }
        history.append(c);
      }
    } catch (e) {
      history.replaceChildren(notice(e.message));
    }
  };
  const capture = button(
    'Capture source excerpt',
    async () => {
      capture.disabled = true;
      try {
        if (!ok.checked) throw Error('Confirm the public request.');
        await api('/api/snapshots/capture', { source_id: id, excerpt: tc.value, consent: true });
        await refresh();
      } catch (e) {
        callError(host, e);
      } finally {
        capture.disabled = false;
      }
    },
    'primary',
  );
  host.append(tc, agree, capture, history);
  refresh();
  return host;
}
async function retrievalPage() {
  const root = E('div'),
    heading = group(
      'Research public sources',
      'Find public links and inspect original excerpts. For an AI report, use Research and add the desired focus to the brief.',
    );
  const cfg = await api('/api/config'),
    query = E('input'),
    provider = E('select'),
    results = E('div'),
    urls = E('textarea');
  query.placeholder = 'Public search terms';
  query.maxLength = 140;
  urls.rows = 4;
  urls.placeholder = 'https://example.com/about';
  for (const d of cfg.discovery || []) {
    if (d.id === 'brave') continue;
    const o = E('option', d.name);
    o.value = d.id;
    o.disabled = !d.available;
    provider.append(o);
  }
  const [agree, ok] = check('Approve this public search. Tavily may consume a credit.');
  const collectResult = E('div');
  heading.append(
    query,
    provider,
    agree,
    button('Search', async () => {
      results.replaceChildren();
      try {
        if (!ok.checked) throw Error('Approve search first.');
        const d = await api('/api/retrieval/discover', { query: query.value, provider: provider.value, consent: true });
        for (const r of d.results || []) {
          const card = group(r.title, r.description);
          card.append(
            safeLink(r.url, 'Open lead'),
            button('Add source', () => {
              urls.value += (urls.value ? '\n' : '') + r.url;
            }),
          );
          results.append(card);
        }
      } catch (e) {
        callError(results, e);
      }
    }),
    results,
  );
  const source = group('Inspect original pages', 'Up to four public HTTPS pages. No model calls.');
  const [confirm, yes] = check('Approve fetching these public pages.');
  source.append(
    urls,
    confirm,
    button('Retrieve originals', async () => {
      collectResult.replaceChildren();
      try {
        if (!yes.checked) throw Error('Approve retrieval first.');
        const d = await api('/api/retrieval/collect', {
          urls: urls.value
            .split('\n')
            .map((x) => x.trim())
            .filter(Boolean),
          query: query.value,
          consent: true,
        });
        for (const x of d.sources || []) {
          const card = group(x.title || x.url, x.retrieved_at);
          card.append(safeLink(x.url, 'Open original'), E('blockquote', x.excerpt));
          collectResult.append(card);
        }
        for (const x of d.failures || []) collectResult.append(notice(x.error || x.reason || 'Unavailable'));
      } catch (e) {
        callError(collectResult, e);
      }
    }),
    collectResult,
  );
  root.append(heading, source);
  return root;
}
let changeOffset = 0;
async function changeReportPanel() {
  const d = await api('/api/change-reports?offset=' + changeOffset),
    root = group('Change reports', d.note || 'Changes are prompts to review source-linked claims, not corrections.');
  root.append(E('strong', d.unreviewed + ' unreviewed / ' + d.total + ' changes'));
  const a = E('a', 'Export change presentation', 'secondary');
  a.href = '/api/change-reports/presentation.pptx';
  if (d.reports.length)
    root.append(
      timelineCard(
        'Change chronology',
        'Verified observation times, not inferred changes in company facts.',
        [...d.reports]
          .reverse()
          .map((x) => ({
            date: x.to_at?.slice(0, 10) || 'Date unrecorded',
            title: x.label || x.url,
            detail: x.summary,
            links: [{ url: x.url, label: 'Source' }],
          })),
      ),
    );
  if (d.reports.length && changeOffset === 0) {
    a.textContent = 'Export latest change presentation';
    root.append(a);
  }
  for (const x of d.reports || []) {
    const s = group(x.label || x.url, [x.from_at, x.to_at].join(' → '));
    s.append(
      E('span', x.reviewed ? 'Acknowledged' : 'Needs review', 'badge ' + (x.reviewed ? '' : 'partial')),
      safeLink(x.url, 'Open source'),
      E('p', x.summary),
      E('strong', 'Before'),
      E('p', x.before || '—'),
      E('strong', 'After'),
      E('p', x.after || '—'),
    );
    for (const c of x.claims || [])
      s.append(
        append(
          E('div', null, 'ws-row'),
          E('span', c.company + ' · ' + c.field + ' · ' + c.state),
          button('Inspect claim report', () => openEvidence(c.run_id)),
        ),
      );
    if (!x.reviewed)
      s.append(
        button('Acknowledge change', async () => {
          try {
            await api('/api/change-reports/' + x.id + '/review', {});
            workspaceLoad();
          } catch (e) {
            callError(s, e);
          }
        }),
      );
    root.append(s);
  }
  if (d.total) {
    root.append(
      hint(
        'Showing ' +
          (d.offset + 1) +
          '–' +
          (d.offset + d.reports.length) +
          ' of ' +
          d.total +
          ' changes. Export contains the latest 50.',
      ),
    );
    const pager = E('div', null, 'ws-actions');
    if (d.offset > 0)
      pager.append(
        button('Newer changes', () => {
          changeOffset = Math.max(0, d.offset - 50);
          workspaceLoad();
        }),
      );
    if (d.more)
      pager.append(
        button('Older changes', () => {
          changeOffset = d.offset + 50;
          workspaceLoad();
        }),
      );
    root.append(pager);
  } else changeOffset = 0;
  return root;
}
async function benchmarkPage() {
  const host = E('div'),
    d = await api('/api/benchmarks'),
    intro = group(
      'Research quality benchmarks',
      'Ten distinct company cases; observed measurements and unknowns stay separate. No fabricated costs or timings.',
    );
  const summary = d.summary || {},
    num = (v) => (v === null || v === undefined ? 'Not measured' : String(v)),
    pct = (v) => (v === null || v === undefined ? 'Not measured' : (100 * v).toFixed(1) + '%');
  const metrics = E('div', null, 'ws-metrics');
  for (const [k, t] of [
    ['companies', 'Companies'],
    ['checks', 'Gold checks'],
    ['matched', 'Matched'],
    ['abstained', 'Abstained'],
    ['needs_review', 'Needs review'],
  ])
    metrics.append(append(E('div', null, 'ws-metric'), E('strong', num(summary[k])), E('span', t)));
  intro.append(
    metrics,
    hint(
      'Accuracy of answered checks: ' +
        pct(summary.accuracy_of_answered) +
        ' · citation coverage: ' +
        pct(summary.evidence_coverage) +
        ' · checked fact coverage: ' +
        pct(summary.checked_fact_coverage),
    ),
    hint(
      'Measured timing cases: ' + num(summary.wall_time_cases) + ' · measured cost cases: ' + num(summary.cost_cases),
    ),
  );
  const rows = d.cases || [],
    max = Math.max(1, ...rows.map((r) => r.checks || 0)),
    chart = group(
      'Checked facts by company',
      'Extruded bars show counts, not estimates of market performance. Larger totals reflect more evaluated facts.',
    );
  for (const r of rows) {
    const g = svg(275, 29, r.company + ': ' + num(r.matched) + ' matched of ' + num(r.checks) + ' checks');
    g.append(rect(0, 7, 194, 14, '#e5e9e4', 3));
    if (r.checks) isoBar(g, 0, 7, (194 * r.checks) / max, 14, ['#bbd4c2', '#d9e8dd', '#8cae96']);
    if (r.matched) isoBar(g, 0, 7, (194 * r.matched) / max, 14, ['#44765c', '#6d9c7d', '#315e45']);
    g.append(txt(270, 19, num(r.matched) + ' / ' + num(r.checks), '#35413a', 12, 'end'));
    chart.append(append(E('div', null, 'sample-count-row'), E('strong', r.company), g));
  }
  host.append(intro, chart);
  const inspect = group(
    'Case receipts',
    'Accuracy is evaluated against the cited gold checks. An abstention is not a factual error, but reduces coverage.',
  );
  for (const r of rows) {
    const block = E('details', null, 'ws-details');
    block.append(
      E('summary', r.company + ' · ' + r.kind),
      E('p', 'Accuracy of answered: ' + pct(r.accuracy_of_answered) + ' · coverage: ' + pct(r.checked_fact_coverage)),
      hint(
        'Distinct source URLs: ' +
          num(r.distinct_source_urls) +
          ' · research wall seconds: ' +
          num(r.research_wall_seconds) +
          ' · agent minutes: ' +
          num(r.reported_agent_minutes) +
          ' · fetch seconds: ' +
          num(r.fetch_seconds) +
          ' · metered USD: ' +
          num(r.metered_cost_usd),
      ),
    );
    for (const c of r.details || []) {
      const line = E('article', null, 'entry');
      for (const [key, v] of Object.entries(c)) {
        if (v === null) continue;
        if (typeof v === 'string' && /^https:\/\//.test(v)) line.append(safeLink(v, key.replaceAll('_', ' ')));
        else if (Array.isArray(v) && v.every((q) => typeof q === 'string' && /^https:\/\//.test(q))) {
          for (const u of v) line.append(safeLink(u, 'Source'));
        } else line.append(E('p', key.replaceAll('_', ' ') + ': ' + asText(v)));
      }
      block.append(line);
    }
    inspect.append(block);
  }
  host.append(inspect);
  const limits = group('What this does not establish');
  for (const note of d.limitations || []) limits.append(E('p', typeof note === 'string' ? note : asText(note)));
  if ((d.comparisons || []).length) {
    limits.append(E('h3', 'Comparisons'));
    for (const c of d.comparisons) limits.append(E('p', asText(c)));
  }
  host.append(limits);
  return host;
}

async function refreshChangeHome() {
  const node = $('#change-home');
  if (!node) return;
  try {
    const d = await api('/api/change-reports');
    node.replaceChildren();
    if (d.unreviewed) {
      const box = notice(d.unreviewed + ' source changes need review. No claim has been revised automatically.');
      box.append(
        button('Review changes', () => {
          changeOffset = 0;
          setTab('watch');
          view('method');
        }),
      );
      node.append(box);
    }
  } catch (e) {
    node.replaceChildren(hint('Change inbox unavailable.'));
  }
}
refreshChangeHome();

// Editorial chronological narratives. Every plotted date is an observed date or a labeled planned week.
function timelineCard(title, desc, events) {
  const card = E('section', null, 'timeline-card');
  card.append(E('h2', title), E('p', desc, 'meta'));
  if (!events.length) {
    card.append(notice('No dated events or observations were recorded.'));
    return card;
  }
  const list = E('ol', null, 'timeline-list');
  for (const [i, x] of events.entries()) {
    const row = E('li', null, 'timeline-node timeline-tone-' + (i % 4)),
      mark = E('span', null, 'timeline-symbol');
    mark.setAttribute('aria-hidden', 'true');
    for (let j = 0; j < 3; j++) mark.append(E('i'));
    const inner = E('div', null, 'timeline-info');
    inner.append(E('span', x.date, 'timeline-date'), E('h3', x.title), E('p', x.detail || ''));
    for (const l of x.links || []) {
      if (l.url) inner.append(safeLink(l.url, l.label || 'Source'));
    }
    row.append(mark, inner);
    list.append(row);
  }
  card.append(list);
  return card;
}
function reportTimeline(d) {
  if (d.kind === 'strategy') {
    const weeks = d.sections?.find((x) => x.id === 'calendar')?.rows || [];
    return timelineCard(
      '12-week campaign journey',
      'Planned sequence, not historical campaign activity. Release gates stay in force.',
      weeks.map((x) => ({
        date: 'Week ' + x.week,
        title: x.label.replace(/^Week *[0-9]+: */, '').trim(),
        detail: x.detail,
        links: (x.source_ids || []).map((id) => {
          const src = d.sources.find((s) => s.id === id);
          return { url: src?.url, label: id };
        }),
      })),
    );
  }
  if (d.scope && typeof d.scope === 'object' && Array.isArray(d.peers)) {
    const source = (id) => d.evidence.find((x) => x.id === id);
    const events = [];
    const established = d.target?.facts?.established;
    if (established && established.state !== 'unknown') {
      const val = String(established.value ?? ''),
        years = [...new Set(val.match(/\b(?:18|19|20)\d{2}\b/g) || [])];
      if (years.length === 1)
        events.push({
          date: years[0],
          title: d.target.name + ' · establishment',
          detail: val + ' · ' + established.state + ' evidence state',
          links: (established.evidence_ids || []).map((id) => ({ url: source(id)?.url, label: id })),
        });
    }
    for (const p of d.peers) {
      for (const x of p.social_posts || []) {
        if (!/^\d{4}-\d{2}-\d{2}$/.test(x.published_on || '')) continue;
        events.push({
          date: x.published_on,
          title: p.name + ' · ' + x.platform,
          detail: x.hook,
          links: [{ url: x.url, label: 'Captured publication' }],
        });
      }
    }
    events.sort((a, b) => a.date.localeCompare(b.date));
    if (!events.length) {
      const es = d.evidence || [],
        dates = [...new Set(es.map((x) => x.retrieved_on).filter(Boolean))].sort();
      return timelineCard(
        'Evidence acquisition timeline',
        'No company milestone date was verified. These are source access dates, not event dates.',
        dates.map((date) => {
          const ss = es.filter((x) => x.retrieved_on === date);
          return {
            date,
            title: ss.length + ' evidence records accessed',
            detail: 'See full source ledger.',
            links: ss.slice(0, 3).map((x) => ({ url: x.url, label: x.id })),
          };
        }),
      );
    }
    const selected = events.length > 9 ? [...events.slice(0, 1), ...events.slice(-8)] : events;
    return timelineCard(
      'Company & market chronology',
      'Recorded establishment (if available) and selected dated peer publications. Not a complete company history.' +
        (events.length > 9 ? ' Showing 9 of ' + events.length + ' dated entries; full publication records below.' : ''),
      selected,
    );
  }
  const sources = d.sources || [];
  const days = [
    ...new Set(sources.map((s) => s.accessed_on).filter((t) => /^\d{4}-\d{2}-\d{2}$/.test(t || ''))),
  ].sort();
  return timelineCard(
    'Evidence acquisition timeline',
    'Source access dates, not dates the underlying events occurred. No timing has been inferred.',
    days.map((date) => {
      const ss = sources.filter((s) => s.accessed_on === date);
      return {
        date,
        title: ss.length + ' source ' + (ss.length === 1 ? 'record' : 'records') + ' accessed',
        detail:
          ss
            .map((s) => s.title)
            .slice(0, 3)
            .join(' · ') + (ss.length > 3 ? ' · See full source ledger' : ''),
        links: ss.slice(0, 3).map((s) => ({ url: s.url, label: s.id })),
      };
    }),
  );
}
