'use strict';
// Local research controller. No external network, jobs, credits, or refreshes begin on page load.
// All text, claim values and source material go through DOM textContent, never HTML interpolation.
let dirSelected = null,
  dirRenderGeneration = 0,
  dirPoll = null;
const dirTitles = {
  identity: 'Identity',
  product: 'Product',
  established: 'Established',
  leadership: 'Leadership',
  funding: 'Funding',
  revenue: 'Revenue',
  pricing: 'Pricing',
  customers: 'Customer reach',
  headcount: 'Headcount',
};
const dirArr = (x) => (Array.isArray(x) ? x : []);
const dirText = (v, f = 'Not recorded') =>
  v == null || v === '' ? f : typeof v === 'object' ? JSON.stringify(v) : String(v);
const dirHuman = (x) =>
  String(x ?? 'unknown')
    .replace(/[_-]+/g, ' ')
    .replace(/^./, (s) => s.toUpperCase());
const dirNum = (n) => (Number.isFinite(n) ? String(n) : 'Not measured');
const dirBytes = (n) => (Number.isFinite(n) ? n.toLocaleString() + ' bytes' : 'Not measured');
const dirBase = '/api/director';
const dirEndpoint = (id) => dirBase + '/jobs/' + encodeURIComponent(String(id));
function dirLabel(text, control) {
  return labeled(text, control);
}
function dirInput(tag, attrs = {}) {
  const x = E(tag);
  for (const [k, v] of Object.entries(attrs)) x.setAttribute(k, String(v));
  return x;
}
function dirAction(t, fn, cls = 'secondary') {
  return button(t, fn, cls);
}
function dirBox() {
  return E('div', null, 'dir-stack');
}
function dirMetrics(pairs) {
  const d = E('dl', null, 'dir-metrics');
  for (const [k, v] of pairs) {
    d.append(append(E('div'), E('dt', k), E('dd', dirText(v))));
  }
  return d;
}
function dirSource(s) {
  const row = E('div', null, 'dir-source');
  const header = E('div', null, 'dir-source-head');
  header.append(E('strong', dirText(s.title, s.url || s.id || 'Source')));
  if (s.id) header.append(E('code', s.id));
  if (s.current === false) header.append(E('span', 'Historical revision', 'dir-badge'));
  row.append(header);
  if (s.url) row.append(safeLink(s.url, s.url));
  if (s.excerpt) row.append(E('blockquote', s.excerpt));
  const meta = [
    s.accessed_at || s.retrieved_at || s.accessed_on,
    s.quality_label || s.source_tier,
    s.published_at,
  ].filter(Boolean);
  if (meta.length) row.append(hint(meta.join(' · ')));
  if (s.content_sha256) row.append(hint('Content SHA-256: ' + s.content_sha256));
  return row;
}
function dirDetails(label, element) {
  const d = E('details', null, 'ws-details');
  d.append(E('summary', label), element);
  return d;
}
function dirMsg(host, txt, bad = false) {
  host.replaceChildren(E('p', txt, bad ? 'error-text' : 'meta'));
  host.setAttribute('role', bad ? 'alert' : 'status');
}
function dirShowError(host, e) {
  dirMsg(host, dirText(e?.message, 'Unexpected local error.'), true);
}
function dirLinkList(values) {
  const ul = E('ul', null, 'dir-link-list');
  for (const v of values) {
    const u = typeof v === 'string' ? v : v?.url;
    if (u) ul.append(append(E('li'), safeLink(u, u)));
  }
  return ul;
}
function dirCheckList(items, legend) {
  const f = E('fieldset', null, 'dir-options');
  f.append(E('legend', legend));
  const inputs = [];
  for (const it of items) {
    const [l, c] = check(it.label);
    c.value = it.id;
    if (it.checked) c.checked = true;
    inputs.push(c);
    f.append(l);
  }
  return [f, () => inputs.filter((x) => x.checked).map((x) => x.value)];
}
function dirActions() {
  return E('div', null, 'ws-actions dir-actions');
}
function dirCancelPoll() {
  if (dirPoll) {
    clearTimeout(dirPoll);
    dirPoll = null;
  }
}
function dirAlive(root) {
  return wsTab === 'director' && !document.querySelector('#method').hidden && root.isConnected;
}
function dirRunRef(result) {
  const job = result?.job || result;
  if (job && job.id) return job;
  throw Error('The server did not return a saved report or investigation ID.');
}
function dirCreateForm(select) {
  const box = group(
    'Plan an investigation',
    'Choose the question and the public sites DeepDive may request. A plan is local. You approve the exact limits before it runs.',
  );
  const f = E('form', null, 'dir-form');
  const target = dirInput('input', {
      required: true,
      maxlength: 160,
      placeholder: 'e.g. Mirra Health Care',
      autocomplete: 'off',
    }),
    q = dirInput('textarea', {
      required: true,
      maxlength: 350,
      rows: 2,
      placeholder: 'Which facts can primary sources independently support?',
    }),
    urls = dirInput('textarea', {
      required: true,
      rows: 3,
      maxlength: 4000,
      placeholder: 'https://company.example/about',
    });
  urls.spellcheck = false;
  f.append(
    dirLabel('Research subject', target),
    dirLabel('Question to answer', q),
    dirLabel('Approved public HTTPS URLs', urls),
    hint(
      'One URL per line, up to four. Put the official site first. Only these hosts may be visited. Never include private, signed, or account links.',
    ),
  );
  const knownBox = dirBox(),
    knownQ = dirInput('input', {
      type: 'search',
      maxlength: 160,
      autocomplete: 'off',
      placeholder: 'Company name or domain',
    }),
    knownOut = dirBox();
  let knownRev = 0;
  const find = dirAction('Look up saved companies', async () => {
    const lookup = ++knownRev;
    find.disabled = true;
    dirMsg(knownOut, 'Searching the local evidence vault…');
    try {
      const d = await api(dirBase + '/known?q=' + encodeURIComponent(knownQ.value.trim()));
      if (lookup !== knownRev) return;
      knownOut.replaceChildren();
      if (d.note) knownOut.append(hint(d.note));
      if (!dirArr(d.companies).length)
        knownOut.append(hint('No saved matches. Enter the company and its official HTTPS homepage above.'));
      for (const ent of dirArr(d.companies)) {
        if (!ent.homepage || !ent.name) continue;
        const row = E('div', null, 'ws-row');
        row.append(
          append(
            E('div'),
            E('strong', ent.name),
            hint(dirText(ent.domain) + ' · ' + dirNum(ent.report_count) + ' saved reports'),
          ),
          dirAction('Use ' + ent.name, () => {
            target.value = ent.name;
            urls.value = ent.homepage;
            invalidateDrafts();
            invalidate();
            knownOut.replaceChildren(
              hint('Company and first URL filled. Review these fields and enter your question before previewing.'),
            );
            const leads = dirArr(ent.source_leads).slice(0, 6),
              note = E('div');
            if (leads.length) {
              const older = dirBox();
              older.append(
                hint(
                  'Previously cited pages are suggestions, not current facts. Add only the pages or publishers this investigation may read.',
                ),
              );
              for (const candidate of leads) {
                let u;
                try {
                  u = new URL(candidate.url);
                  if (u.protocol !== 'https:' || u.username || u.password) continue;
                } catch {
                  continue;
                }
                const item = E('article', null, 'dir-record'),
                  seed = dirAction('Add this seed URL', () => {
                    const seeds = urls.value
                      .split(/\n/)
                      .map((x) => x.trim())
                      .filter(Boolean);
                    if (seeds.includes(u.href)) {
                      dirMsg(note, 'This URL is already in your scope.');
                      return;
                    }
                    if (seeds.length >= 4) {
                      dirMsg(note, 'The four-URL limit is reached. Remove a URL from scope first.', true);
                      return;
                    }
                    seeds.push(u.href);
                    urls.value = seeds.join('\n');
                    invalidate();
                    dirMsg(note, 'Added to draft scope only. Nothing was fetched.');
                    seed.disabled = true;
                  });
                item.append(E('strong', dirHuman(candidate.field || 'Evidence')), safeLink(u.href, u.href), seed);
                older.append(item);
              }
              knownOut.append(dirDetails('Suggested seed URLs from prior evidence', older), note);
            }
            q.focus();
          }),
        );
        knownOut.append(row);
      }
    } catch (e) {
      dirShowError(knownOut, e);
    } finally {
      find.disabled = false;
    }
  });
  knownQ.onkeydown = (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      find.click();
    }
  };
  knownBox.append(dirLabel('Company name or public domain', knownQ), find, knownOut);
  f.append(dirDetails('Find a previously researched company', knownBox));
  const finder = dirBox(),
    query = dirInput('input', {
      type: 'search',
      maxlength: 200,
      placeholder: 'e.g. a company, topic and year',
      autocomplete: 'off',
    }),
    index = E('select'),
    searchOut = dirBox(),
    help = E('div'),
    [consentLine, consentSearch] = check(
      'Send only these search terms once to the selected provider. Brave or Tavily may use my separate search allowance.',
    );
  let indexes = null,
    loading = false,
    searchRevision = 0,
    selectedClaim = null,
    draftRevision = 0;
  const searchDrafts = dirBox(),
    claimLabel = E('p', null, 'meta');
  const discover = dirAction('Search selected index once', async () => {
    if (!consentSearch.checked || !query.value.trim() || !index.value || loading) return;
    loading = true;
    const gen = ++searchRevision,
      terms = query.value.trim(),
      provider = index.value;
    consentSearch.checked = false;
    discover.disabled = true;
    searchOut.replaceChildren(hint('Requesting leads from the selected provider…'));
    try {
      const payload = { query: terms, provider, consent: true };
      if (selectedClaim) {
        payload.section = selectedClaim;
        const first = urls.value
          .split(/\n/)
          .map((x) => x.trim())
          .find(Boolean);
        if (first) payload.official_url = first;
      }
      const found = await api('/api/retrieval/discover', payload);
      if (gen !== searchRevision || !finder.isConnected) return;
      searchOut.replaceChildren(
        hint('Search leads only. No result page has been fetched and no model has been called.'),
      );
      const results = dirArr(found.results);
      if (!results.length)
        searchOut.append(hint('No results. Try a more specific search or enter approved URLs manually.'));
      for (const r of results) {
        let u;
        try {
          u = new URL(r.url);
          if (u.protocol !== 'https:' || u.username || u.password) continue;
        } catch {
          continue;
        }
        const row = E('article', null, 'dir-record'),
          note = E('div'),
          add = dirAction('Add URL to draft scope', () => {
            const seeds = urls.value
              .split(/\n/)
              .map((x) => x.trim())
              .filter(Boolean);
            if (seeds.includes(u.href)) {
              dirMsg(note, 'This URL is already selected.');
              return;
            }
            if (seeds.length >= 4) {
              dirMsg(note, 'The scope already has four URLs. Remove one before adding another.', true);
              return;
            }
            urls.value = [...seeds, u.href].join('\n');
            invalidate();
            add.disabled = true;
            dirMsg(note, 'Added to draft only. Review the exact scope before starting.');
          });
        row.append(E('strong', dirText(r.title, u.hostname)), hint('Unverified lead · ' + u.hostname));
        if (r.rank_reason) row.append(hint(r.rank_reason + ' · relevance only'));
        if (r.description) row.append(E('p', r.description));
        row.append(safeLink(u.href, u.href), add, note);
        searchOut.append(row);
      }
    } catch (e) {
      if (gen === searchRevision) dirShowError(searchOut, e);
    } finally {
      loading = false;
      syncSearch();
    }
  });
  function syncSearch() {
    discover.disabled =
      loading ||
      !consentSearch.checked ||
      !query.value.trim() ||
      !index.value ||
      !indexes?.some((p) => p.id === index.value && p.available);
  }
  function clearSearch() {
    searchRevision++;
    consentSearch.checked = false;
    searchOut.replaceChildren();
    syncSearch();
  }
  consentSearch.onchange = syncSearch;
  index.onchange = clearSearch;
  query.oninput = () => {
    selectedClaim = null;
    claimLabel.textContent = '';
    clearSearch();
  };
  query.onkeydown = (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      if (!discover.disabled) discover.click();
    }
  };
  const draftQueries = dirAction('Draft claim-specific searches', async () => {
    const rev = ++draftRevision;
    searchDrafts.replaceChildren(hint('Preparing local search drafts…'));
    draftQueries.disabled = true;
    try {
      const selection = sections(),
        data = await api(dirBase + '/search-plan', {
          target: target.value.trim(),
          question: q.value.trim(),
          sections: selection,
        });
      if (rev !== draftRevision || !finder.isConnected) return;
      searchDrafts.replaceChildren(hint(data.note));
      for (const d of dirArr(data.drafts)) {
        const card = E('article', null, 'dir-record');
        card.append(
          E('strong', d.label),
          E('p', d.query),
          hint(d.evidence_required),
          dirAction('Use ' + d.label + ' query', () => {
            selectedClaim = d.section;
            query.value = d.query;
            claimLabel.textContent = 'Selected claim: ' + d.label + '. Review the exact terms and approve one search.';
            clearSearch();
            query.focus();
          }),
        );
        searchDrafts.append(card);
      }
    } catch (e) {
      if (rev === draftRevision) dirShowError(searchDrafts, e);
    } finally {
      draftQueries.disabled = false;
    }
  });
  function invalidateDrafts() {
    draftRevision++;
    searchDrafts.replaceChildren();
    if (selectedClaim) query.value = '';
    selectedClaim = null;
    claimLabel.textContent = '';
    clearSearch();
  }
  target.addEventListener('input', invalidateDrafts);
  q.addEventListener('input', invalidateDrafts);
  const discoverPanel = dirDetails('Find public leads (optional)', finder);
  finder.append(
    hint(
      'GitHub searches software repositories only. General web discovery requires a Brave or Tavily key in Settings. You can always paste public URLs without a search provider.',
    ),
    draftQueries,
    searchDrafts,
    dirLabel('Public search terms', query),
    claimLabel,
    dirLabel('Search provider', index),
    help,
    consentLine,
    discover,
    searchOut,
  );
  discover.disabled = true;
  discoverPanel.ontoggle = async () => {
    if (!discoverPanel.open || indexes || loading) return;
    loading = true;
    try {
      const cfg = await api('/api/config');
      indexes = dirArr(cfg.discovery);
      for (const opt of indexes) {
        const o = E('option', opt.name + ' · ' + opt.scope + (opt.available ? '' : ' (not configured)'));
        o.value = opt.id;
        o.disabled = !opt.available;
        index.append(o);
      }
      const first = indexes.find((x) => x.id === 'tavily' && x.available) || indexes.find((x) => x.available);
      if (first) index.value = first.id;
      else help.append(hint('No provider is configured. Enter URLs manually.'));
    } catch (e) {
      dirShowError(help, e);
    } finally {
      loading = false;
      syncSearch();
    }
  };
  f.append(discoverPanel);
  const limits = E('div', null, 'dir-limits'),
    pages = dirInput('input', { type: 'number', min: 1, max: 20, step: 1, value: 4, required: true }),
    requests = dirInput('input', { type: 'number', min: 2, max: 60, step: 1, value: 8, required: true });
  limits.append(dirLabel('Page-attempt limit', pages), dirLabel('HTTP request limit', requests));
  f.append(limits);
  const [checks, sections] = dirCheckList(
    Object.entries(dirTitles).map(([id, label]) => ({ id, label })),
    'Investigate only these topics',
  );
  f.append(
    dirDetails(
      'Narrow the topics (optional)',
      append(dirBox(), hint('Leave all unchecked to let the question determine the topics.'), checks),
    ),
  );
  checks.addEventListener('change', invalidateDrafts);
  const submit = E('button', 'Preview research plan', 'primary');
  submit.type = 'submit';
  const msg = E('div'),
    preview = E('div', null, 'dir-preview');
  f.append(submit, msg);
  box.append(f, preview);
  let revision = 0;
  const invalidate = () => {
    revision++;
    preview.replaceChildren();
    msg.replaceChildren();
  };
  f.addEventListener('input', invalidate);
  f.onsubmit = async (ev) => {
    ev.preventDefault();
    if (!f.reportValidity()) return;
    const uq = [
      ...new Set(
        urls.value
          .split(/\n/)
          .map((s) => s.trim())
          .filter(Boolean),
      ),
    ];
    if (!uq.length || uq.length > 4) {
      dirMsg(msg, 'Enter one to four public URLs, one per line.', true);
      return;
    }
    try {
      for (const text of uq) {
        const u = new URL(text);
        if (u.protocol !== 'https:' || u.username || u.password || !u.hostname)
          throw Error('Only public HTTPS links without embedded credentials are eligible.');
      }
    } catch (e) {
      dirMsg(msg, 'Use full public HTTPS URLs without embedded credentials.', true);
      return;
    }
    const chosen = sections();
    const request = {
      target: target.value.trim(),
      question: q.value.trim(),
      approved_urls: uq,
      max_pages: Number(pages.value),
      max_requests: Number(requests.value),
    };
    if (chosen.length) request.sections = chosen;
    const rev = ++revision;
    submit.disabled = true;
    preview.replaceChildren();
    dirMsg(msg, 'Preparing the local plan…');
    try {
      const result = await api(dirBase + '/plan', request);
      if (revision !== rev) return;
      msg.replaceChildren();
      const plan = result.plan || result;
      if (!plan?.digest || !plan.plan_id) throw Error('Incomplete plan receipt. No run started.');
      const c = group(
        'Review the exact scope',
        'Nothing has been fetched. Editing any field invalidates this preview.',
      );
      c.classList.add('dir-approval');
      c.append(
        E('h3', dirText(plan.target)),
        E('p', dirText(plan.question)),
        dirMetrics([
          ['Page attempts', plan.max_pages],
          ['HTTP requests', plan.max_requests],
          ['Total byte ceiling', dirBytes(plan.max_bytes)],
          ['Per-page byte cap', dirBytes(plan.per_page_byte_cap)],
          ['Paid calls', plan.paid_calls ?? 0],
        ]),
        E('h4', 'Allowed hosts'),
        E('p', dirArr(plan.allowed_hosts).join(', ') || 'None'),
        dirLinkList(dirArr(plan.approved_urls)),
      );
      const topics = E('ul');
      for (const s of dirArr(plan.sections))
        topics.append(E('li', dirText(s.label || s.id) + (s.objective ? ': ' + s.objective : '')));
      c.append(E('h4', 'Investigation topics'), topics);
      const receipt = E('p', null, 'meta dir-wrap');
      receipt.append(
        document.createTextNode(
          'Plan ' +
            plan.plan_id +
            ' · expires ' +
            dirText(
              typeof plan.expires_at === 'number' ? new Date(plan.expires_at * 1000).toLocaleString() : plan.expires_at,
            ) +
            ' · ',
        ),
        E('code', plan.digest),
      );
      c.append(dirDetails('Plan receipt', receipt));
      const [lbl, yes] = check('I approve these public hosts and this exact request budget.');
      const go = dirAction(
          'Approve and start investigation',
          async () => {
            if (!yes.checked || rev !== revision) return;
            go.disabled = true;
            yes.disabled = true;
            try {
              const job = dirRunRef(await api(dirBase + '/start', { plan, consent: true }));
              revision++;
              await select(job.id);
            } catch (e) {
              dirShowError(actionError, e);
              yes.checked = false;
              yes.disabled = true;
              go.disabled = true;
              actionError.append(
                hint(
                  'Check saved investigations before preparing a new plan. This approval will not replay automatically.',
                ),
              );
            }
          },
          'primary',
        ),
        actionError = E('div');
      go.disabled = true;
      yes.onchange = () => (go.disabled = !yes.checked);
      c.append(lbl, go, actionError);
      preview.replaceChildren(c);
      c.scrollIntoView({ block: 'nearest' });
    } catch (e) {
      if (revision === rev) dirShowError(msg, e);
    } finally {
      submit.disabled = false;
    }
  };
  return box;
}
function dirReportFigure(job) {
  const sections = dirArr(job.sections),
    src = dirArr(job.sources).filter((s) => s.current !== false);
  if (!sections.length) return E('div');
  const body = group(
    'Evidence at a glance',
    'Coverage is the status of selected topics, not an accuracy score. Every supported claim remains tied to the original captured excerpt.',
  );
  const figure = E('figure', null, 'dir-record'),
    svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 520 72');
  svg.setAttribute('width', '100%');
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', 'Evidence status by research topic');
  const categories = [
    ['corroborated', 'Independently corroborated', '#245b47'],
    ['attributed', 'Attributed, not independent', '#7fa785'],
    ['conflicted', 'Conflicting', '#ae593a'],
    ['unresolved', 'Unresolved or pending', '#dccbb9'],
  ];
  let at = 0;
  const counts = categories.map(([id, label, color]) => ({
    id,
    label,
    color,
    count: sections.filter((s) =>
      id === 'unresolved' ? !categories.slice(0, 3).some((c) => c[0] === s.state) : s.state === id,
    ).length,
  }));
  for (const c of counts) {
    const width = (500 * c.count) / sections.length;
    if (!width) continue;
    const r = document.createElementNS(svg.namespaceURI, 'rect');
    r.setAttribute('x', 10 + at);
    r.setAttribute('y', '11');
    r.setAttribute('width', width);
    r.setAttribute('height', '42');
    r.setAttribute('fill', c.color);
    svg.append(r);
    at += width;
  }
  figure.append(
    svg,
    E('figcaption', counts.map((c) => c.label + ': ' + c.count).join(' · ') + ' / ' + sections.length + ' topics'),
  );
  body.append(
    figure,
    dirMetrics([
      ['Current source receipts', src.length],
      [
        'Distinct source hosts',
        new Set(
          src
            .map((s) => {
              try {
                return new URL(s.url).hostname;
              } catch {
                return '';
              }
            })
            .filter(Boolean),
        ).size,
      ],
      ['Topics examined', sections.length],
      ['Contradictions', counts[2].count],
    ]),
  );
  const timeline = E('ol', null, 'dir-track');
  for (const sc of sections) {
    const item = E('li'),
      claims = dirArr(job.claims).filter((c) => dirArr(sc.claim_ids).includes(c.id));
    item.append(
      E('h4', dirText(sc.label, sc.id)),
      hint('What was checked: ' + dirText(sc.objective)),
      E('p', dirText(sc.detail, 'Not yet assessed.')),
    );
    for (const c of claims) {
      item.append(
        E(
          'p',
          c.state === 'abstained'
            ? 'Conclusion withheld: ' + dirText(c.reason, 'No admissible evidence.')
            : dirText(c.value, 'No supported value') + ' · ' + dirHuman(c.state) + (c.period ? ' · ' + c.period : ''),
        ),
      );
      if (c.basis) item.append(hint('Basis: ' + c.basis));
      const refs = src.filter((x) => dirArr(c.source_ids).includes(x.id));
      for (const ref of refs) item.append(safeLink(ref.url, dirText(ref.title, ref.url)));
    }
    const linked = new Set(claims.flatMap((c) => dirArr(c.source_ids)));
    for (const ref of src.filter((x) => dirArr(x.section_ids).includes(sc.id) && !linked.has(x.id))) {
      item.append(
        E('h5', 'Captured passage; claim not established'),
        E('blockquote', dirText(ref.excerpt)),
        hint('Exact retrieved wording retained for review. Not a verified fact.'),
        safeLink(ref.url, dirText(ref.title, ref.url)),
      );
    }
    timeline.append(item);
  }
  body.append(E('h3', 'Claim-by-claim reading notes'), timeline);
  if (src.length) {
    const seq = E('ol', null, 'dir-track');
    for (const s of [...src].sort((a, b) => String(a.retrieved_at || '').localeCompare(String(b.retrieved_at || '')))) {
      const row = E('li');
      row.append(E('strong', dirText(s.retrieved_at, 'Capture date not recorded')), E('p', dirText(s.title, s.url)));
      if (s.url) row.append(safeLink(s.url, 'Open captured source'));
      seq.append(row);
    }
    body.append(E('h3', 'Evidence collection timeline'), seq);
  }
  return body;
}
function dirReview(job) {
  const wrap = dirBox(),
    sections = dirArr(job.sections);
  if (sections.length) {
    const list = E('ol', null, 'dir-track');
    for (const s of sections) {
      const li = E('li');
      li.append(
        append(
          E('div', null, 'dir-statusline'),
          E('strong', dirText(s.label, s.id)),
          E('span', dirHuman(s.state), 'dir-badge'),
        ),
      );
      if (s.detail || s.objective) li.append(E('p', s.detail || s.objective));
      li.append(
        hint(
          'Attempts: ' +
            dirNum(s.attempts) +
            ' · Claim IDs: ' +
            (dirArr(s.claim_ids).join(', ') || 'none') +
            ' · Source IDs: ' +
            (dirArr(s.source_ids).join(', ') || 'none'),
        ),
      );
      list.append(li);
    }
    wrap.append(list);
  }
  const claims = dirArr(job.claims);
  if (claims.length) {
    const body = dirBox();
    for (const c of claims) {
      const it = E('article', null, 'dir-record');
      it.append(
        E('strong', dirText(c.field || c.label || c.id)),
        E('p', dirText(c.value ?? c.text ?? c.summary)),
        hint([dirHuman(c.state || c.status), c.period, dirArr(c.source_ids).join(', ')].filter(Boolean).join(' · ')),
      );
      if (c.reason) it.append(hint(c.reason));
      for (const ref of dirArr(c.citations)) {
        if (!ref.matched_quote) continue;
        const citation = dirBox();
        citation.append(
          E('blockquote', ref.matched_quote),
          hint(
            'Source ' +
              dirText(ref.source_id || ref.id) +
              ' · text offsets ' +
              dirText(ref.match_start) +
              '–' +
              dirText(ref.match_end),
          ),
        );
        if (ref.url) citation.append(safeLink(ref.url, ref.url));
        it.append(dirDetails('Inspect matched quote', citation));
      }
      body.append(it);
    }
    wrap.append(dirDetails('Claims (' + claims.length + ')', body));
  }
  const review = dirArr(job.review_queue);
  if (review.length) {
    const body = dirBox();
    for (const r of review) {
      const it = E('article', null, 'dir-record');
      if (typeof r === 'string') it.append(E('p', r));
      else {
        it.append(
          E('strong', dirText(r.label || r.field || r.section || r.section_id || r.claim_id, 'Review item')),
          E('p', dirText(r.reason || r.detail || r.message || r.issue || r.state, 'Requires review')),
        );
        if (r.claim_id || r.source_ids)
          it.append(hint([r.claim_id, dirArr(r.source_ids).join(', ')].filter(Boolean).join(' · ')));
      }
      body.append(it);
    }
    wrap.append(dirDetails('Needs human review (' + review.length + ')', body));
  }
  const sources = dirArr(job.sources);
  if (sources.length) {
    const b = dirBox();
    for (const s of sources) b.append(dirSource(s));
    wrap.append(dirDetails('Collected public sources (' + sources.length + ')', b));
  }
  const reqs = dirArr(job.request_log);
  if (reqs.length) {
    const rows = reqs.map((r) => [
      r.section || '—',
      r.kind || '—',
      r.url || '—',
      r.outcome || '—',
      r.status ?? '—',
      r.bytes == null ? 'Not measured' : dirBytes(r.bytes),
    ]);
    wrap.append(
      dirDetails(
        'HTTP request receipts (' + reqs.length + ')',
        dirTable(
          ['Topic', 'Type', 'Destination', 'Result', 'Status', 'Bytes observed'],
          rows,
          'Observed public requests',
        ),
      ),
    );
  }
  const hist = dirArr(job.history);
  if (hist.length) {
    const b = E('ol', null, 'dir-track');
    for (const h of hist) {
      const it = E('li');
      if (typeof h === 'string') it.append(E('p', h));
      else {
        it.append(
          E('strong', dirHuman(h.event || h.action || h.state || h.kind)),
          E('p', dirText(h.detail || h.message || h.note, '')),
          hint(h.at || h.time || h.timestamp || ''),
        );
      }
      b.append(it);
    }
    wrap.append(dirDetails('Run history (' + hist.length + ')', b));
  }
  return wrap;
}
function dirActionsFor(job, load) {
  const frame = dirBox(),
    actions = dirActions(),
    extra = dirBox(),
    msg = E('div'),
    end = dirEndpoint(job.id),
    state = job.state,
    active = ['queued', 'running'].includes(state),
    terminal = ['completed', 'partial', 'failed', 'cancelled'].includes(state);
  let busy = false;
  const allSections = dirArr(job.sections);
  async function post(path, payload) {
    if (busy) return;
    busy = true;
    frame.querySelectorAll('button').forEach((b) => (b.disabled = true));
    try {
      const response = await api(end + '/' + path, payload);
      if (path === 'save' || path === 'synthesize') {
        await openJob(dirRunRef(response));
        return;
      }
      await load(job.id);
    } catch (e) {
      dirShowError(msg, e);
      msg.append(dirAction('Reload this investigation', () => load(job.id)));
    } finally {
      busy = false;
    }
  }
  if (active) actions.append(dirAction('Pause after current work', () => post('pause', {})));
  if (active || state === 'paused')
    actions.append(
      dirAction('Cancel investigation', () => {
        const p = group(
          'Cancel this investigation?',
          'A request already sent may finish. Collected work stays in the local receipt.',
        );
        p.append(
          dirAction('Confirm cancellation', () => post('cancel', {})),
          dirAction('Keep investigation', () => extra.replaceChildren()),
        );
        extra.replaceChildren(p);
      }),
    );
  async function choose(kind) {
    const isRetry = kind === 'retry',
      isRefresh = kind === 'refresh';
    let plan = null,
      scope = isRetry ? allSections.filter((s) => s.state !== 'corroborated') : allSections;
    if (isRefresh) {
      extra.replaceChildren(hint('Comparing the stored report revision locally…'));
      try {
        plan = await api(end + '/refresh-plan');
        if (!plan.fingerprint || !plan.prior_hash || plan.prior_revision == null)
          throw Error('No revision-bound refresh proposal is available. No request has been sent.');
        scope = dirArr(plan.sections);
      } catch (e) {
        dirShowError(extra, e);
        return;
      }
    }
    const c = group(
      isRetry ? 'Retry selected topics' : isRefresh ? 'Refresh selected topics' : 'Resume this investigation',
      isRefresh
        ? 'Only explicitly selected topics will be requested again. Historical observations stay in the receipt.'
        : 'Review which work may resume before approving additional network activity.',
    );
    c.classList.add('dir-approval');
    c.append(
      hint('Approved hosts: ' + dirArr(job.allowed_hosts).join(', ')),
      dirMetrics([
        ['Remaining HTTP budget', job.budget?.remaining],
        ['Paid model calls', 0],
      ]),
    );
    if (plan) {
      c.append(
        hint('Stored revision ' + plan.prior_revision + ' · ' + plan.prior_hash),
        hint('Proposal fingerprint: ' + plan.fingerprint),
      );
      if (!scope.length) {
        c.append(notice('No affected topics in this revision. Nothing to refresh.'));
        extra.replaceChildren(c);
        return;
      }
      const reasons = dirBox();
      for (const s of scope) {
        const item = E('article', null, 'dir-record');
        item.append(
          E('strong', s.label),
          E(
            'p',
            dirArr(s.reason_labels || s.reasons)
              .map(String)
              .join(' '),
          ),
          hint(
            'Affected claim IDs: ' +
              (dirArr(s.claim_ids).join(', ') || 'none') +
              ' · Source IDs: ' +
              (dirArr(s.source_ids).join(', ') || 'none'),
          ),
        );
        reasons.append(item);
      }
      c.append(dirDetails('Why these topics were selected', reasons));
    }
    let getSel = () => [];
    if (kind !== 'resume') {
      const [opts, sel] = dirCheckList(
        scope.map((s) => ({ id: s.id, label: dirText(s.label, s.id) })),
        isRetry ? 'Unresolved topics' : 'Topics to recheck',
      );
      c.append(opts);
      getSel = sel;
    }
    const add = dirInput('input', { type: 'number', min: 0, max: 60, value: 0, step: 1 });
    let getUrls = () => [];
    if (kind !== 'resume') {
      c.append(
        dirLabel('Additional HTTP requests explicitly authorized', add),
        hint('Each two extra requests also authorizes one additional page attempt, within lifetime caps.'),
      );
      const sources = dirArr(job.sources).filter((s) => s.current !== false && s.url);
      if (sources.length) {
        const [u, sel] = dirCheckList(
          sources.map((s) => ({ id: s.url, label: s.url })),
          'Restrict to selected current source URLs',
        );
        getUrls = sel;
        c.append(
          dirDetails(
            'Narrow to specific known pages (optional)',
            append(
              dirBox(),
              hint('Otherwise the next preview shows which stored pages or originally approved hosts are eligible.'),
              u,
            ),
          ),
        );
      }
    }
    const out = dirBox(),
      prepare = dirAction('Preview exact ' + kind + ' scope', preview, 'primary');
    let version = 0;
    function invalidate() {
      version++;
      out.replaceChildren();
    }
    c.oninput = (e) => {
      if (!out.contains(e.target)) invalidate();
    };
    c.onchange = (e) => {
      if (!out.contains(e.target)) invalidate();
    };
    async function preview() {
      const ids = getSel(),
        urls = getUrls();
      if (kind !== 'resume' && (!ids.length || !add.reportValidity())) {
        dirMsg(out, 'Choose at least one listed topic and a valid additional budget.', true);
        return;
      }
      const v = ++version;
      prepare.disabled = true;
      dirMsg(out, 'Preparing a local, single-use action receipt…');
      const base =
        kind === 'resume'
          ? { action: kind }
          : {
              action: kind,
              sections: ids,
              extra_requests: Number(add.value),
              ...(urls.length ? { source_urls: urls } : {}),
            };
      try {
        const p = await api(end + '/action-plan', base);
        if (v !== version || !c.isConnected) return;
        if (
          p.action !== kind ||
          p.job_id !== job.id ||
          !p.action_id ||
          !p.fingerprint ||
          !Array.isArray(p.sections) ||
          !Array.isArray(p.source_urls)
        )
          throw Error('Incomplete action receipt. Nothing was sent.');
        const d = group(
          'Confirm this exact ' + kind,
          'Nothing has been fetched. This approval applies once to this revision, scope and budget.',
        );
        d.classList.add('dir-approval');
        d.append(
          dirMetrics([
            ['Authorized additional HTTP requests', p.extra_requests],
            ['Total HTTP cap after approval', p.max_requests_after],
            ['Page-attempt cap after approval', p.max_pages_after],
            [
              'Total byte ceiling after approval',
              dirBytes(
                p.max_bytes_after ??
                  (Number.isFinite(job.per_page_byte_cap) && Number.isFinite(p.max_pages_after)
                    ? job.per_page_byte_cap * p.max_pages_after
                    : undefined),
              ),
            ],
            ['Remaining before approval', p.remaining_before],
            ['Paid calls', p.paid_calls],
          ]),
          hint('Topics: ' + p.sections.map((x) => dirTitles[x] || x).join(', ')),
          hint('Allowed hosts: ' + dirArr(p.allowed_hosts).join(', ')),
          hint('URL scope: ' + dirHuman(p.url_scope)),
          dirLinkList(p.source_urls.length ? p.source_urls : dirArr(p.approved_urls)),
          dirDetails(
            'Action receipt',
            append(
              dirBox(),
              hint('Revision ' + p.revision + ' · pass ' + p.pass_number + ' · expires ' + dirText(p.expires_at)),
              hint('Report digest: ' + dirText(p.report_hash)),
              hint('Budget digest: ' + dirText(p.budget_hash)),
              hint('Action fingerprint: ' + p.fingerprint),
            ),
          ),
        );
        const [lab, ok] = check('I authorize this exact action and network budget.');
        const run = dirAction(
          kind === 'retry'
            ? 'Approve targeted retry'
            : kind === 'refresh'
              ? 'Approve selective refresh'
              : 'Approve and resume',
          () => {
            if (!ok.checked || v !== version) return;
            version++;
            ok.disabled = true;
            run.disabled = true;
            post(
              kind,
              kind === 'resume'
                ? { consent: true, fingerprint: p.fingerprint }
                : {
                    sections: p.sections,
                    extra_requests: p.extra_requests,
                    source_urls: p.source_urls,
                    consent: true,
                    fingerprint: p.fingerprint,
                  },
            );
          },
          'primary',
        );
        run.disabled = true;
        ok.onchange = () => (run.disabled = !ok.checked);
        d.append(lab, run);
        out.replaceChildren(d);
      } catch (e) {
        if (v === version) dirShowError(out, e);
      } finally {
        prepare.disabled = false;
      }
    }
    c.append(prepare, out);
    extra.replaceChildren(c);
  }
  if (state === 'paused') actions.append(dirAction('Review resume', () => choose('resume')));
  if (
    ['paused', 'partial', 'completed', 'failed'].includes(state) &&
    allSections.some((s) => s.state !== 'corroborated')
  )
    actions.append(dirAction('Review targeted retry', () => choose('retry')));
  if (['completed', 'partial'].includes(state)) {
    actions.append(
      dirAction('Review selective refresh', () => choose('refresh')),
      dirAction('Save report to library', () => post('save', {}), 'primary'),
    );
  }
  frame.append(actions, extra, msg);
  return frame;
}
function dirHumanReviews(job) {
  const root = dirBox(),
    panel = dirDetails('Your review of these claims', root);
  panel.classList.add('private-review-notes');
  let started = false,
    seq = 0;
  const end = dirEndpoint(job.id) + '/reviews';
  const statusNames = {
    confirmed_by_user: 'Confirmed by you',
    disputed: 'Disputed by you',
    needs_review: 'Needs review',
  };
  function addEvents(host, events) {
    for (const e of dirArr(events)) {
      const row = E('article', null, 'dir-record');
      row.append(
        append(
          E('div', null, 'dir-statusline'),
          E('strong', statusNames[e.status] || dirHuman(e.status)),
          E('span', e.stale ? 'Older revision' : 'Current revision', 'dir-badge'),
        ),
        hint(
          dirText(e.field) +
            ' · claim ' +
            dirText(e.claim_id) +
            ' · revision ' +
            dirText(e.revision) +
            ' · ' +
            dirText(e.created_at),
        ),
      );
      if (e.note) row.append(E('p', e.note));
      host.append(row);
    }
  }
  async function refresh() {
    const own = ++seq;
    root.replaceChildren(hint('Loading local human reviews…'));
    try {
      const out = await api(end);
      if (own !== seq || !panel.isConnected) return;
      root.replaceChildren(
        hint(
          'These are your judgments, not machine findings or independent corroboration. Notes stay local and are not included in exports or sent for synthesis.',
        ),
        dirMetrics([
          ['Current reviewed claims', out.reviewed_current],
          ['Older revision entries', out.stale_count],
        ]),
      );
      const current = dirBox();
      addEvents(current, out.current);
      if (!dirArr(out.current).length) current.append(hint('No human judgments recorded for the current revision.'));
      root.append(dirDetails('Current judgments', current));
      const events = dirBox(),
        history = dirBox();
      addEvents(history, out.history);
      events.append(history);
      if (!dirArr(out.history).length) history.append(hint('No earlier entries.'));
      if (out.has_more && out.next_before != null) {
        let cursor = out.next_before;
        const more = dirAction('Read earlier review history', async () => {
          more.disabled = true;
          try {
            const older = await api(end + '?before=' + encodeURIComponent(cursor));
            if (own !== seq) return;
            addEvents(history, older.history);
            cursor = older.next_before;
            if (!older.has_more || cursor == null) more.remove();
            else more.disabled = false;
          } catch (e) {
            events.append(hint(e.message));
            more.disabled = false;
          }
        });
        events.append(more);
      }
      root.append(dirDetails('Review history, including older revisions', events));
      if (!job.report_hash || !dirArr(job.claims).length) {
        root.append(hint('A saved report revision and a recorded claim are required to add a human review.'));
        return;
      }
      if (out.report_hash !== job.report_hash || out.revision !== job.revision) {
        root.append(notice('The report changed. Reopen the saved investigation before adding a new review.'));
        return;
      }
      const form = E('form', null, 'dir-form'),
        claims = E('select'),
        states = E('select'),
        note = dirInput('textarea', {
          maxlength: 1200,
          rows: 3,
          placeholder: 'What did you personally check? (optional)',
        }),
        msg = E('div');
      claims.append(E('option', 'Choose a claim'));
      claims.options[0].value = '';
      states.append(E('option', 'Choose your judgment'));
      states.options[0].value = '';
      for (const c of dirArr(job.claims)) {
        const opt = E('option', dirText(c.field) + ' · ' + dirText(c.value, 'Unknown') + ' · ' + dirHuman(c.state));
        opt.value = c.id;
        claims.append(opt);
      }
      for (const [key, label] of Object.entries(statusNames)) {
        const opt = E('option', label);
        opt.value = key;
        states.append(opt);
      }
      const [l, consent] = check('Save my judgment against this claim and this exact report revision.');
      const save = E('button', 'Save human review', 'primary');
      save.type = 'submit';
      save.disabled = true;
      const scope = E('div');
      function sync(ev) {
        if (ev && ev.target !== consent) consent.checked = false;
        save.disabled = !consent.checked || !claims.value || !states.value;
        const c = dirArr(job.claims).find((x) => x.id === claims.value);
        scope.replaceChildren();
        if (c) {
          scope.append(
            E('p', dirText(c.value, 'Not established')),
            hint(
              'Machine evidence: ' + dirHuman(c.state) + ' · sources: ' + (dirArr(c.source_ids).join(', ') || 'none'),
            ),
          );
        }
      }
      form.oninput = sync;
      form.onchange = sync;
      form.append(
        dirLabel('Claim to review', claims),
        scope,
        dirLabel('Your judgment', states),
        dirLabel('Private review note', note),
        hint(
          'Up to 1,200 characters. The receipt binds to revision ' +
            job.revision +
            '; editing the selection or note requires confirmation again.',
        ),
        l,
        save,
        msg,
      );
      form.onsubmit = async (ev) => {
        ev.preventDefault();
        if (!consent.checked || !claims.value || !states.value) return;
        save.disabled = true;
        consent.checked = false;
        try {
          await api(end, {
            claim_id: claims.value,
            revision: job.revision,
            report_hash: job.report_hash,
            status: states.value,
            note: note.value.trim(),
            consent: true,
          });
          await refresh();
          root.prepend(hint('Human review saved on this Mac. Machine evidence status is unchanged.'));
        } catch (e) {
          dirShowError(msg, e);
          msg.append(hint('Reload this investigation if its revision changed. No automatic retry.'));
        }
      };
      root.append(form);
    } catch (e) {
      dirShowError(root, e);
      root.append(dirAction('Reload local review history', refresh));
    }
  }
  panel.ontoggle = () => {
    if (panel.open && !started) {
      started = true;
      refresh();
    }
  };
  return panel;
}
function dirJobPanel(job, load) {
  const box = group(dirText(job.target || job.company, 'Investigation'), dirText(job.question, ''));
  box.classList.add('dir-job');
  box.append(
    append(
      E('div', null, 'dir-statusline'),
      E('span', dirHuman(job.state), 'dir-badge'),
      E('span', job.detail || '', 'meta'),
    ),
  );
  const b = job.budget || {};
  box.append(
    dirMetrics([
      ['Public sources', dirArr(job.sources).filter((x) => x.current !== false).length],
      ['Needs human review', dirArr(job.review_queue).length],
      ['Pages attempted', dirNum(b.pages_attempted) + ' / ' + dirNum(b.max_pages)],
      ['HTTP requests observed', dirNum(b.requests_observed) + ' / ' + dirNum(b.max_requests)],
    ]),
  );
  const detail = dirBox();
  detail.append(
    dirMetrics([
      ['Remaining HTTP requests', dirNum(b.remaining)],
      ['Unconfirmed HTTP requests', dirNum(b.requests_unconfirmed)],
      ['Model calls', dirNum(b.model_calls)],
      ['Metered cost', b.metered_cost_usd == null ? 'Not metered' : '$' + b.metered_cost_usd],
    ]),
    dirMetrics([
      ['Bytes observed', dirBytes(job.usage?.observed_bytes)],
      ['Unconfirmed bytes', dirBytes(b.bytes_unconfirmed)],
      ['Total byte ceiling', dirBytes(b.max_bytes)],
    ]),
  );
  detail.append(
    hint('Investigation ID: ' + job.id),
    hint('Revision: ' + dirText(job.revision) + ' · Reserved requests: ' + dirNum(b.reserved)),
    hint('Allowed hosts: ' + dirArr(job.allowed_hosts).join(', ')),
    dirLinkList(dirArr(job.approved_urls)),
  );
  if (job.report_hash) detail.append(hint('Report digest: ' + job.report_hash));
  if (job.usage?.wall_seconds != null) detail.append(hint('Wall time: ' + job.usage.wall_seconds + ' seconds.'));
  box.append(
    dirDetails('Scope, budget and receipt', detail),
    dirActionsFor(job, load),
    dirReportFigure(job),
    dirReview(job),
    dirHumanReviews(job),
  );
  return box;
}
async function directorPage() {
  dirCancelPoll();
  const gen = ++dirRenderGeneration,
    root = E('div', null, 'director-space'),
    index = dirBox(),
    detail = dirBox(),
    work = dirBox(),
    err = E('div');
  const head = group(
    'Research Director',
    'Investigate a question on approved public sites, inspect the evidence behind each claim, and decide what needs another pass.',
  );
  const toolbar = dirActions();
  head.append(toolbar);
  root.append(head, err, work, detail, index);
  let activeJob = null,
    signature = '',
    rendered = null;
  async function list() {
    const r = await api(dirBase + '/jobs');
    const rows = dirArr(r.jobs || r.items || r);
    const box = group(
      'Saved investigations',
      rows.length
        ? 'Open a local receipt or check ongoing progress.'
        : 'No investigations yet. Create a plan to begin.',
    );
    for (const j of rows) {
      const name = j.target || j.company || j.id;
      const row = E('div', null, 'ws-row');
      row.append(
        append(E('div'), E('strong', name), hint(j.question || j.detail || j.id)),
        E('span', dirHuman(j.state), 'dir-badge'),
        dirAction('Open ' + name, () => load(j.id)),
      );
      box.append(row);
    }
    if (gen === dirRenderGeneration) index.replaceChildren(box);
    return rows;
  }
  function stop() {
    dirCancelPoll();
    activeJob = null;
    signature = '';
    rendered = null;
  }
  async function load(id, background = false) {
    if (!background) {
      stop();
      activeJob = id;
      dirSelected = id;
      work.replaceChildren();
      detail.replaceChildren(hint('Loading investigation…'));
      err.replaceChildren();
    }
    if (!activeJob) activeJob = id;
    try {
      const j = await api(dirEndpoint(id));
      if (gen !== dirRenderGeneration || activeJob !== id) return;
      const next = JSON.stringify([
        j.revision,
        j.state,
        j.budget,
        j.sections,
        j.review_queue,
        j.history?.length,
        j.report_hash,
      ]);
      if (!background || signature !== next) {
        const open = [...detail.querySelectorAll('details[open]>summary')].map((s) => s.textContent);
        const focus = detail.contains(document.activeElement) ? document.activeElement.textContent : null;
        rendered = dirJobPanel(j, load);
        detail.replaceChildren(rendered);
        for (const d of detail.querySelectorAll('details'))
          if (open.includes(d.firstElementChild?.textContent)) d.open = true;
        if (focus) {
          const el = [...detail.querySelectorAll('button,summary')].find((x) => x.textContent === focus);
          el?.focus({ preventScroll: true });
        }
        signature = next;
      }
      if (!background) {
        await list();
        if (detail.isConnected) detail.scrollIntoView({ block: 'nearest' });
      } else if (!['queued', 'running'].includes(j.state)) await list();
      if (['queued', 'running'].includes(j.state) && gen === dirRenderGeneration) {
        dirCancelPoll();
        dirPoll = setTimeout(() => {
          if (dirAlive(root) && activeJob === id) load(id, true);
        }, 1600);
      }
    } catch (e) {
      if (activeJob === id) dirShowError(err, e);
    }
  }
  function startNew() {
    stop();
    dirSelected = null;
    detail.replaceChildren();
    err.replaceChildren();
    work.replaceChildren(dirCreateForm(load));
    work.querySelector('input')?.focus({ preventScroll: true });
  }
  toolbar.append(
    dirAction('Search research memory', async () => {
      stop();
      dirSelected = null;
      work.replaceChildren();
      detail.replaceChildren(dirMemory(load));
    }),
    dirAction('New investigation', startNew, 'primary'),
    dirAction('Refresh saved list', () => list().catch((e) => dirShowError(err, e))),
  );
  try {
    await list();
    if (dirSelected) {
      await load(dirSelected);
    } else work.append(dirCreateForm(load));
  } catch (e) {
    dirShowError(err, e);
    work.append(dirCreateForm(load));
  }
  return root;
}
function dirTable(headings, rows, label) {
  const box = E('div', null, 'dir-table-wrap');
  box.tabIndex = 0;
  box.setAttribute('role', 'region');
  box.setAttribute('aria-label', label);
  const t = E('table', null, 'dir-table'),
    th = E('thead'),
    lead = E('tr'),
    body = E('tbody');
  for (const h of headings) {
    const cell = E('th', h);
    cell.scope = 'col';
    lead.append(cell);
  }
  th.append(lead);
  t.append(th, body);
  for (const values of rows) {
    const r = E('tr');
    values.forEach((v, i) => {
      const c = E(i === 0 ? 'th' : 'td', dirText(v));
      if (i === 0) c.scope = 'row';
      r.append(c);
    });
    body.append(r);
  }
  box.append(t);
  return box;
}
function dirBenchmark(d) {
  const b = group(
    'Director benchmark',
    d.study ||
      'Recorded retrieval comparison. This measures the public evidence retrieved, not the accuracy of an entire report.',
  );
  const phases = d.phases || {},
    A = phases.baseline,
    B = phases.director,
    a = A?.summary || {},
    z = B?.summary || {};
  const fmt = (v, pct = false) => (v == null ? 'Not measured' : pct ? Math.round(100 * v) + '%' : String(v));
  b.append(hint('Study status: ' + dirHuman(d.status) + '. Missing phases are not counted as zero.'));
  const rows = [
    ['Companies', 'companies'],
    ['Reference checks', 'checks'],
    ['Candidate matches', 'candidate_matches'],
    ['Unknown / abstained', 'unknown'],
    ['Exact source matches', 'exact_source_matches'],
    ['Evidence coverage', 'evidence_coverage', true],
    ['Exact source coverage', 'exact_source_coverage', true],
    ['Reference availability', 'reference_availability', true],
  ].map(([label, key, pct]) => [label, fmt(a[key], pct), fmt(z[key], pct)]);
  rows.push(
    ['HTTP requests', fmt(a.usage?.requests), fmt(z.usage?.requests)],
    ['Paid model calls', fmt(a.usage?.paid_calls), fmt(z.usage?.paid_calls)],
    [
      'Elapsed time',
      A?.wall_ms != null ? (A.wall_ms / 1000).toFixed(1) + ' s' : 'Not measured',
      B?.wall_ms != null ? (B.wall_ms / 1000).toFixed(1) + ' s' : 'Not measured',
    ],
    [
      'Provider cost',
      a.metered_cost_usd == null ? 'Not metered' : '$' + a.metered_cost_usd,
      z.metered_cost_usd == null ? 'Not metered' : '$' + z.metered_cost_usd,
    ],
  );
  b.append(dirTable(['Measure', 'Baseline', 'Director'], rows, 'Compare benchmark phases'));
  if (d.comparison?.interpretation) b.append(hint(d.comparison.interpretation));
  if (dirArr(d.companies).length) b.append(hint('Cases: ' + d.companies.join(', ')));
  for (const [label, phase] of [
    ['Baseline', A],
    ['Director', B],
  ])
    if (phase) {
      const p = dirBox();
      p.append(hint('Recorded ' + dirText(phase.started_utc) + ' to ' + dirText(phase.ended_utc)));
      for (const c of dirArr(phase.cases)) {
        const x = E('article', null, 'dir-record');
        x.append(
          E('strong', c.company || c.name || c.id),
          E('p', c.question),
          hint(
            dirArr(c.sources).length +
              ' sources · ' +
              dirArr(c.checks).length +
              ' reference checks · ' +
              dirArr(c.failures).length +
              ' fetch failures',
          ),
        );
        p.append(x);
      }
      b.append(dirDetails(label + ' case receipts', p));
    }
  const re = d.targeted_retest;
  if (re) {
    const x = dirBox(),
      be = re.before || {},
      af = re.after || {};
    x.append(
      E('p', re.scope),
      dirTable(
        ['Measure', 'Before', 'Retest'],
        [
          ['Candidate matches', be.candidate_matches, af.candidate_matches],
          ['Unknown / abstained', be.unknown, af.unknown],
          ['Exact source matches', be.exact_source_matches, af.exact_source_matches],
          ['Observed HTTP requests', be.usage?.requests, af.usage?.requests],
        ],
        'Four-case targeted retest',
      ),
    );
    for (const one of dirArr(re.run?.cases))
      x.append(hint((one.company || one.id) + ': ' + dirArr(one.sources).length + ' saved sources.'));
    b.append(dirDetails('Four-case targeted retest', x));
  }
  const final = d.final_run;
  if (final) {
    const x = dirBox(),
      v = final.summary || {},
      t = (row) =>
        Object.entries(row || {})
          .map(([k, n]) => dirHuman(k) + ': ' + n)
          .join(' · ') || 'Not measured';
    x.append(
      E('p', final.scope),
      dirMetrics([
        ['Candidate excerpt matches', dirNum(v.candidate_matches) + ' / ' + dirNum(v.checks)],
        ['Exact reference URL matches', v.exact_source_matches],
        ['Unknown / abstained', v.unknown],
        ['HTTP requests observed', v.usage?.requests],
      ]),
      hint('Job outcomes: ' + t(final.job_states)),
      hint('Investigation topics: ' + t(final.section_states)),
      hint('Claim states: ' + t(final.claim_states)),
      E(
        'p',
        'A candidate excerpt match is not independent corroboration. Check the frozen-receipt verification below for single-source attribution and corroboration counts.',
      ),
    );
    const lines = dirArr(final.run?.cases).map((c) => [
      c.company || c.id,
      dirHuman(c.director_state?.state),
      t(c.director_state?.section_states),
      dirArr(c.sources).length,
      c.usage?.requests,
    ]);
    if (lines.length)
      x.append(
        dirTable(
          ['Company', 'Outcome', 'Topic states', 'Sources', 'HTTP'],
          lines,
          'Ten-company complete Director receipts',
        ),
      );
    b.append(dirDetails('Final ten-company Director run', x));
  }
  const v = d.offline_verification;
  if (v) {
    const x = dirBox();
    x.append(
      E('p', v.interpretation),
      dirTable(
        ['Cohort', 'Reference matches', 'Single source', 'Corroborated', 'Contradicted'],
        Object.entries(v.phases || {}).map(([k, o]) => [
          dirHuman(k),
          o.gold_candidate_matches,
          o.single_source,
          o.corroborated,
          o.contradicted,
        ]),
        'Frozen-receipt verification by cohort',
      ),
      hint(
        'Offline reanalysis · additional requests: ' +
          dirNum(v.additional_network_requests) +
          ' · paid calls: ' +
          dirNum(v.paid_calls),
      ),
    );
    b.append(dirDetails('What the evidence actually verifies', x));
  }
  if (d.limitations) b.append(E('p', Array.isArray(d.limitations) ? d.limitations.join(' ') : d.limitations));
  return b;
}
function dirMemory(load) {
  const b = group(
    'Research memory',
    'Find observations in saved Director investigations. Matching entity, domain, field and period can group records; it does not certify that a claim is true.',
  );
  const form = E('form', null, 'dir-form'),
    q = dirInput('input', {
      type: 'search',
      maxlength: 180,
      placeholder: 'Company, claim field or source',
      autocomplete: 'off',
    }),
    go = E('button', 'Search saved observations', 'primary');
  go.type = 'submit';
  form.append(dirLabel('Search local memory', q), go);
  const results = dirBox();
  b.append(form, results);
  let version = 0;
  form.onsubmit = async (event) => {
    event.preventDefault();
    const v = ++version;
    go.disabled = true;
    dirMsg(results, 'Searching saved observations…');
    try {
      const m = await api(dirBase + '/memory?q=' + encodeURIComponent(q.value.trim()));
      if (v !== version) return;
      results.replaceChildren();
      const ent = dirArr(m.entities),
        cl = dirArr(m.claims),
        src = dirArr(m.sources);
      results.append(
        dirMetrics([
          ['Entity groups', ent.length],
          ['Claim groups', cl.length],
          ['Source groups', src.length],
        ]),
      );
      function records(name, items) {
        if (!items.length) return;
        const p = dirBox();
        for (const it of items) {
          const row = E('article', null, 'dir-record'),
            label =
              it.name ||
              it.field ||
              it.title ||
              it.url ||
              it.company ||
              it.target ||
              it.entity ||
              it.label ||
              it.domain ||
              it.id;
          row.append(
            E('strong', dirText(label)),
            hint([it.domain, it.field, it.period, it.state].filter(Boolean).join(' · ')),
          );
          if (it.value !== undefined) row.append(E('p', dirText(it.value)));
          if (it.url) row.append(safeLink(it.url, it.url));
          if (it.content_sha256) row.append(hint('Content SHA-256: ' + it.content_sha256));
          if (it.retrieved_at) row.append(hint('Retrieved: ' + dirText(it.retrieved_at)));
          for (const v of dirArr(it.records || it.values || it.observations || it.revisions).slice(0, 12)) {
            if (typeof v === 'object' && v) {
              const text = [v.value, v.state, v.content_sha256 || v.sha256]
                .filter((x) => x != null)
                .map((x) => dirText(x))
                .join(' · ');
              if (text) row.append(hint(text));
            } else row.append(hint(dirText(v)));
          }
          const ids = dirArr(it.job_ids || it.investigation_ids || it.run_ids);
          for (const id of ids.slice(0, 8))
            if (typeof id === 'string' && /^[a-f0-9]{32}$/.test(id))
              row.append(dirAction('Open investigation ' + id.slice(0, 8), () => load(id)));
          p.append(row);
        }
        results.append(dirDetails(name + ' (' + items.length + ')', p));
      }
      records('Entities', ent);
      records('Claims', cl);
      records('Sources', src);
      if (!ent.length && !cl.length && !src.length) results.append(hint('No saved observations matched this search.'));
      if (m.limitations) results.append(hint(Array.isArray(m.limitations) ? m.limitations.join(' ') : m.limitations));
    } catch (e) {
      if (version === v) dirShowError(results, e);
    } finally {
      go.disabled = false;
    }
  };
  return b;
}
const dirEntry = document.querySelector('#open-director');
if (dirEntry)
  dirEntry.addEventListener('click', () => {
    wsTab = 'director';
    document
      .querySelectorAll('[data-workspace]')
      .forEach((b) => b.setAttribute('aria-selected', String(b.dataset.workspace === 'director')));
    view('method');
  });
