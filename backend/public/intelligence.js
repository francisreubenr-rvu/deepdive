/* DeepDive Intelligence. All labels arrive as text; this view never renders source HTML. */
'use strict';
const intelChannels = { x: 'X / Twitter', reddit: 'Reddit', web: 'Web & news', youtube: 'YouTube' };
const intelLabels = {
  documented: 'Documented',
  company_reported: 'Company-reported',
  inferred: 'Inference',
  unknown: 'Unknown',
  source_observation: 'Source observation',
  observed: 'Observed',
  metadata: 'Metadata',
  lead: 'Lead only',
  artifact: 'RL work',
  relationship: 'Buyer / relationship',
  outcome: 'Outcome',
  contract_value: 'Contract value',
  inference: 'Inference',
};
const intelArray = (x) => (Array.isArray(x) ? x : []);
const intelTxt = (v, f = '') => (typeof v === 'string' || typeof v === 'number' ? String(v) : f);
const intelHuman = (v) => intelLabels[v] || intelChannels[v] || intelTxt(v, 'Unknown').replaceAll('_', ' ');
const intelPretty = (x) =>
  typeof x === 'string'
    ? x
    : Array.isArray(x)
      ? x.map(intelPretty).join(' · ')
      : x && typeof x === 'object'
        ? Object.entries(x)
            .filter(([, v]) => v != null && v !== '')
            .map(([k, v]) => intelHuman(k) + ': ' + intelPretty(v))
            .join(' · ')
        : String(x ?? '');
const intelAction = (t, fn, cls = 'secondary') => button(t, fn, cls);
const intelRow = () => E('div', null, 'intel-actions');
const intelSection = (title, desc) => {
  const e = E('section', null, 'intel-section');
  e.append(E('h3', title));
  if (desc) e.append(E('p', desc, 'intel-muted'));
  return e;
};
const intelFold = (label, ...nodes) => {
  const d = E('details', null, 'intel-fold');
  d.append(E('summary', label), ...nodes);
  return d;
};
const intelInput = (tag, attrs = {}) => {
  const n = E(tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v));
  return n;
};
const intelLabel = (t, n) => {
  n.setAttribute('aria-label', t);
  return append(E('label', t, 'intel-label'), n);
};
const intelOpt = (val, title) => {
  const o = E('option', title);
  o.value = val;
  return o;
};
const intelSafeUrl = (url) => {
  try {
    const u = new URL(url);
    return u.protocol === 'https:' && !u.username && !u.password ? u.href : '';
  } catch {
    return '';
  }
};
const intelStatus = (node, msg, bad = false) => {
  node.replaceChildren(E('p', msg, bad ? 'intel-error' : 'intel-notice'));
  node.setAttribute('role', bad ? 'alert' : 'status');
};
const intelReady = (p) =>
  p &&
  typeof p.topic === 'string' &&
  Array.isArray(p.sources) &&
  Array.isArray(p.coverage) &&
  p.budget &&
  typeof p.budget === 'object';
let intelLast = null,
  intelOrigin = '',
  intelExportData = null;
function intelligencePage() {
  const root = E('div', null, 'intel'),
    top = E('div', null, 'intel-top'),
    heading = E('h2', 'Visual intelligence'),
    intro = E(
      'p',
      'Explore the findings behind a research question. Select a chart to inspect the claims and public sources behind it.',
      'intel-deck',
    );
  top.append(heading, intro);
  root.append(top);
  const controls = E('div', null, 'intel-control'),
    body = E('div'),
    status = E('div');
  root.append(controls, status, body);
  status.setAttribute('aria-live', 'polite');
  let revision = 0;
  const alive = () => root.isConnected && wsTab === 'intelligence' && !document.querySelector('#method').hidden;
  function front() {
    ++revision;
    controls.replaceChildren();
    body.replaceChildren();
    status.replaceChildren();
    const c = E('div', null, 'intel-start'),
      prompt = E('div'),
      s = E('div', null, 'intel-starter');
    prompt.append(
      E('h3', 'Start visual research'),
      E('p', 'Build an intelligence view from your own public evidence.', 'intel-muted'),
    );
    s.append(prompt);
    c.append(s);
    const own = intelAction('Start a new research topic', start);
    own.className = 'sample';
    c.append(own);
    controls.append(c);
  }
  function start() {
    ++revision;
    status.replaceChildren();
    body.replaceChildren();
    controls.replaceChildren();
    const f = E('form', null, 'intel-form');
    const subject = intelInput('input', {
        required: true,
        maxlength: '160',
        placeholder: 'e.g. How are cities adapting to extreme heat?',
      }),
      config = E('div', null, 'intel-options');
    const inpNum = (v, min, max) => {
      const n = intelInput('input', { type: 'number', min, max, required: true, step: 1 });
      n.value = v;
      return n;
    };
    const per = {};
    for (const [key, label] of Object.entries(intelChannels)) {
      per[key] = inpNum('10', 0, 50);
      config.append(intelLabel(label + ' source limit', per[key]));
    }
    const total = inpNum('20', 1, 100),
      tokens = inpNum('8000', 256, 64000);
    config.append(intelLabel('Total source limit', total), intelLabel('Evidence token ceiling', tokens));
    const preview = E('button', 'Preview research scope', 'primary');
    preview.type = 'submit';
    const step = E('div'),
      msg = E('div');
    let scopeId = 0;
    const invalidate = () => {
      ++scopeId;
      step.replaceChildren();
      msg.replaceChildren();
      preview.disabled = false;
    };
    f.addEventListener('input', invalidate);
    f.append(
      E('h3', 'Start with a question'),
      intelLabel('Research topic', subject),
      intelFold('Source and token limits', config),
      E('p', 'Preview is local. You choose whether to search an index or fetch specific public pages.', 'intel-muted'),
      preview,
    );
    f.onsubmit = async (ev) => {
      ev.preventDefault();
      if (!f.reportValidity() || !subject.value.trim()) return;
      const req = ++scopeId;
      preview.disabled = true;
      step.replaceChildren();
      intelStatus(msg, 'Checking the selected source and token limits…');
      const topic = subject.value.trim(),
        limits = {
          per_source: Object.fromEntries(Object.entries(per).map(([key, n]) => [key, n.valueAsNumber])),
          total: total.valueAsNumber,
          token_budget: tokens.valueAsNumber,
        };
      try {
        const plan = await api('/api/intelligence/plan', { topic, limits });
        if (!alive() || req !== scopeId || !f.isConnected) return;
        msg.replaceChildren();
        const stage = intelBuild(plan, topic, limits, () => alive() && req === scopeId && f.isConnected, show);
        step.replaceChildren(stage);
        stage.focus();
      } catch (e) {
        if (alive() && req === scopeId) {
          intelStatus(msg, e.message, true);
          preview.disabled = false;
        }
      }
    };
    const back = intelAction(
      intelLast ? 'Back to dashboard' : 'Back to intelligence',
      () => (intelLast ? show(intelLast, intelOrigin) : front()),
      'sample',
    );
    controls.append(back, f, msg, step);
    subject.focus();
  }
  function show(p, origin, autoEstimate = false) {
    if (!intelReady(p)) throw Error('This is not a DeepDive intelligence result. No dashboard data was replaced.');
    ++revision;
    intelLast = p;
    intelOrigin = origin || 'Local result';
    intelExportData = p;
    status.replaceChildren();
    controls.replaceChildren();
    const tools = intelRow(),
      next = intelAction('New topic', start),
      out = intelAction('Print / Save PDF', () => nativePrint());
    const json = intelAction('Export JSON', () => {
      const buf = JSON.stringify(p, null, 2);
      if (window.webkit?.messageHandlers?.native) {
        const t = intelInput('textarea', { readonly: true, rows: 7, 'aria-label': 'Portable intelligence JSON' });
        t.value = buf;
        const pane = intelFold(
          'Portable JSON · select all and copy',
          E('p', 'Copy this JSON to reuse the source set and findings.', 'intel-muted'),
          t,
        );
        pane.open = true;
        status.replaceChildren(pane);
        t.focus();
        t.select();
        return;
      }
      const url = URL.createObjectURL(new Blob([buf], { type: 'application/json' }));
      const a = document.createElement('a');
      a.href = url;
      a.download = 'DeepDive-intelligence.json';
      document.body.append(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
    tools.append(next, out, json);
    controls.append(tools);
    body.replaceChildren();
    if (typeof gsMount === 'function')
      body.append(
        gsMount({
          pilot: intelOrigin === 'Bundled research pilot',
          topic: p.topic,
          subject: p.topic,
          autoOpen: autoEstimate,
          report: p,
          revision: p.report_hash || p.as_of || 'local intelligence snapshot',
        }),
      );
    body.append(intelReport(p, intelOrigin));
    heading.focus({ preventScroll: true });
  }
  heading.tabIndex = -1;
  if (intelLast) show(intelLast, intelOrigin);
  else front();
  return root;
}
function intelBuild(plan, topic, limits, alive, show) {
  const panel = E('section', null, 'intel-section intel-build');
  panel.tabIndex = -1;
  panel.setAttribute('aria-label', 'Reviewed research scope');
  const tray = E('div', null, 'intel-staged'),
    actions = intelRow(),
    msg = E('div');
  panel.append(
    E('h3', 'Prepare your source set'),
    E(
      'p',
      'Scope: ' +
        topic +
        ' · up to ' +
        limits.total +
        ' sources · ' +
        limits.token_budget.toLocaleString() +
        ' evidence tokens. These are ceilings, not coverage targets.',
      'intel-muted',
    ),
  );
  let records = [],
    entities = [],
    claims = [],
    discovery = [],
    asOf = null,
    limitations = [],
    takeaways = [],
    pricingMethod = null,
    busy = false;
  const draw = () => {
    tray.replaceChildren(
      E('strong', records.length + ' source ' + (records.length === 1 ? 'record' : 'records') + ' staged'),
      E('span', 'Inspect the staged sources before building. A search lead is not a read page.', 'intel-muted'),
    );
    if (!records.length) return;
    const list = E('div');
    for (const r of records) {
      const item = E('article', null, 'intel-stage-item'),
        link = intelSafeUrl(r.url);
      item.append(
        E('strong', r.title || r.url),
        E('p', intelHuman(r.channel) + ' · ' + intelHuman(r.access || 'lead'), 'intel-muted'),
      );
      if (link) {
        item.append(safeLink(link, 'Open original: ' + new URL(link).hostname));
        if (r.access !== 'observed') {
          const pick = intelAction(
            'Add URL to fetch list',
            () => {
              const lines = urls.value.split(/\s+/).filter(Boolean);
              if (!lines.includes(link) && lines.length >= 4) {
                intelStatus(collectMsg, 'Up to four pages per collection. Remove a URL before adding another.', true);
              } else {
                if (!lines.includes(link)) urls.value = [...lines, link].join('\n');
                fetchOK.checked = false;
                syncRead();
                intelStatus(collectMsg, 'URL staged for review. No page was fetched.');
              }
              const fold = collect.closest('details');
              if (fold) fold.open = true;
              urls.focus();
            },
            'sample',
          );
          item.append(pick);
        }
      }
      list.append(item);
    }
    tray.append(intelFold('Inspect staged records (' + records.length + ')', list));
  };
  const limitRec = 400;
  const add = (r) => {
    if (records.length + r.length > limitRec) throw Error('Stage at most ' + limitRec + ' records in one request.');
    records.push(...r);
    draw();
  };
  const imported = E('input');
  imported.type = 'file';
  imported.accept = '.json,application/json';
  const raw = intelInput('textarea', {
    rows: 4,
    maxlength: 300000,
    'aria-label': 'Source pack JSON',
    placeholder: 'Paste a source pack with records, or a previously exported intelligence result.',
  });
  const importMsg = E('div');
  function parsePack(text) {
    let p;
    try {
      p = JSON.parse(text);
    } catch {
      throw Error('This is not valid JSON. Nothing was imported.');
    }
    const rs = Array.isArray(p) ? p : p?.records || p?.sources;
    if (!Array.isArray(rs) || rs.length > limitRec)
      throw Error('Expected a records array with at most ' + limitRec + ' public source records.');
    if (p.topic && p.topic.trim() !== topic)
      throw Error('The source pack topic does not match this scope. Enter its exact topic and preview again.');
    if (!rs.every((r) => r && typeof r === 'object' && intelSafeUrl(r.url) && Object.hasOwn(intelChannels, r.channel)))
      throw Error('Every source needs a public HTTPS URL and a supported channel.');
    if (!Array.isArray(p) && ['claims', 'entities'].some((k) => p[k] !== undefined && !Array.isArray(p[k])))
      throw Error('Claims and entities must be arrays.');
    if (records.length && ((p.claims || []).length || claims.length))
      throw Error('Import a claim-bearing pack into a fresh scope to keep its source IDs unambiguous.');
    add(rs);
    if (!Array.isArray(p)) {
      if (p.as_of) asOf = p.as_of;
      limitations.push(...intelArray(p.limitations));
      takeaways.push(...intelArray(p.takeaways));
      if (p.pricing_method) pricingMethod = p.pricing_method;
      const prev = intelArray(p.discovery).length
        ? intelArray(p.discovery)
        : intelArray(p.coverage).filter((x) => intelArray(x.limitations).length);
      discovery.push(
        ...prev.map((x) => ({
          channel: x.channel,
          provider: x.provider || 'previous scope',
          status: x.status || 'previous scope',
          limitations: intelArray(x.limitations),
        })),
      );
    }
    entities.push(...intelArray(p.entities));
    claims.push(...intelArray(p.claims));
    intelStatus(importMsg, 'Imported ' + rs.length + ' records locally. No URLs were fetched.');
    raw.value = '';
  }
  imported.onchange = async () => {
    const file = imported.files?.[0];
    if (!file) return;
    try {
      if (file.size > 750000) throw Error('File exceeds 750 KB. Trim the file before importing.');
      const txt = await file.text();
      if (alive()) parsePack(txt);
    } catch (e) {
      intelStatus(importMsg, e.message, true);
    } finally {
      imported.value = '';
    }
  };
  const addJson = intelAction('Import pasted JSON', () => {
    try {
      parsePack(raw.value);
    } catch (e) {
      intelStatus(importMsg, e.message, true);
    }
  });
  panel.append(
    intelFold('Import an existing source pack', intelLabel('Local JSON file', imported), raw, addJson, importMsg),
  );
  const manual = E('div'),
    disc = E('div', null, 'intel-stack'),
    ch = E('select'),
    pr = E('select'),
    advice = E('p', null, 'intel-muted'),
    discMsg = E('div'),
    [searchLine, searchOK] = check(
      'Send this topic and channel to the selected public search index once. A configured paid index may use my search allowance.',
    );
  const channels = intelArray(plan.channels);
  for (const channel of channels) ch.append(intelOpt(channel.channel, channel.label || intelHuman(channel.channel)));
  const search = intelAction('Search selected index', async () => {
    if (!searchOK.checked || busy) return;
    const channel = ch.value,
      provider = pr.value,
      limit = limits.per_source[channel];
    if (!limit) return;
    busy = true;
    searchOK.checked = false;
    sync();
    intelStatus(discMsg, 'Searching ' + intelHuman(channel) + ' through the selected index…');
    try {
      const r = await api('/api/intelligence/discover', { topic, channel, provider, consent: true, limit });
      if (!alive()) return;
      const rows = intelArray(r.records);
      add(rows);
      discovery.push({ channel, provider, status: r.status, limitations: intelArray(r.limitations) });
      intelStatus(
        discMsg,
        rows.length + ' search leads returned. ' + intelArray(r.limitations).map(intelPretty).join(' '),
      );
    } catch (e) {
      if (alive()) intelStatus(discMsg, e.message, true);
    } finally {
      busy = false;
      sync();
    }
  });
  function fillProv() {
    pr.replaceChildren();
    const row = channels.find((o) => o.channel === ch.value);
    for (const o of intelArray(row?.options)) {
      const op = intelOpt(o.id, o.label + (o.available ? '' : ' · unavailable'));
      op.disabled = !o.available;
      pr.append(op);
    }
    const first = Array.from(pr.options).find((o) => !o.disabled);
    if (first) pr.value = first.value;
    searchOK.checked = false;
    sync();
  }
  function sync() {
    const row = channels.find((o) => o.channel === ch.value),
      a = intelArray(row?.options).find((o) => o.id === pr.value);
    advice.textContent =
      (a?.available
        ? a.scope
        : 'No configured index for this channel. You can import observations or collect specific public URLs instead.') +
      (a?.available ? ' Query: ' + (a.id.startsWith('public_') ? topic : row?.query || topic) : '');
    manual.replaceChildren();
    if (row && !a?.available && intelSafeUrl(row.search_url)) {
      manual.append(safeLink(row.search_url, 'Open ' + intelHuman(row.channel) + ' search in your browser'));
      manual.append(
        E(
          'p',
          'This opens an external search for the displayed topic. No results are imported automatically.',
          'intel-muted',
        ),
      );
    }
    search.disabled = busy || !searchOK.checked || !a?.available || !limits.per_source[ch.value];
  }
  ch.onchange = fillProv;
  pr.onchange = () => {
    searchOK.checked = false;
    sync();
  };
  searchOK.onchange = sync;
  fillProv();
  disc.append(
    intelLabel('Source channel', ch),
    intelLabel('Public index', pr),
    advice,
    manual,
    searchLine,
    search,
    discMsg,
  );
  panel.append(intelFold('Discover public leads', disc));
  const collect = E('div', null, 'intel-stack'),
    urls = intelInput('textarea', {
      rows: 3,
      maxlength: 5000,
      placeholder: 'One public HTTPS URL per line, up to four',
    }),
    [fetchLine, fetchOK] = check('Fetch exactly these public URLs and the required access checks once.'),
    collectMsg = E('div');
  const collectMode = E('select');
  collectMode.setAttribute('aria-label', 'Collection method');
  for (const [k, n] of [
    ['page', 'Read public page excerpt'],
    ['youtube_metadata', 'YouTube publisher metadata only'],
    ['authorized_transcript', 'Attach my authorized transcript locally'],
    ['authorized_post_excerpt', 'Attach my authorized X or Reddit excerpt locally'],
  ])
    collectMode.append(intelOpt(k, n));
  const rightsUI = E('div', null, 'intel-stack'),
    rightsType = E('select');
  for (const [k, n] of [
    ['', 'Choose rights basis'],
    ['own', 'I own this material'],
    ['permission', 'I have the rights holder’s permission'],
    ['public_publisher', 'Publisher-authorized public excerpt'],
    ['licensed', 'My license permits this use'],
  ])
    rightsType.append(intelOpt(k, n));
  const titleIn = intelInput('input', { maxlength: 300 }),
    pubIn = intelInput('input', { maxlength: 180 }),
    bodyIn = intelInput('textarea', { rows: 4, maxlength: 1400 }),
    begin = intelInput('input', { type: 'number', min: 0, max: 172800, step: 1 }),
    end = intelInput('input', { type: 'number', min: 1, max: 172800, step: 1 }),
    orig = intelInput('input', { type: 'url', maxlength: 1000, placeholder: 'Optional canonical original URL' });
  const [rightsLine, rightsOk] = check('I confirm I may use this supplied excerpt.');
  rightsUI.hidden = true;
  function makeInputs() {
    rightsUI.replaceChildren();
    const transcript = collectMode.value === 'authorized_transcript';
    rightsUI.append(
      intelLabel(transcript ? 'Transcript rights basis' : 'Post use rights basis', rightsType),
      intelLabel(transcript ? 'Video title' : 'Post or thread title', titleIn),
      intelLabel(transcript ? 'Video publisher' : 'Author or publisher', pubIn),
      intelLabel(transcript ? 'Authorized transcript excerpt' : 'Authorized post excerpt', bodyIn),
    );
    if (transcript)
      rightsUI.append(intelLabel('Excerpt start (seconds)', begin), intelLabel('Excerpt end (seconds)', end));
    else rightsUI.append(intelLabel('Original publication URL (optional)', orig));
    rightsUI.append(rightsLine);
  }
  const local = (m) => m === 'authorized_transcript' || m === 'authorized_post_excerpt';
  function validRights(m) {
    if (!local(m)) return true;
    if (!rightsType.value || !rightsOk.checked || !titleIn.value.trim() || !pubIn.value.trim() || !bodyIn.value.trim())
      return false;
    if (m === 'authorized_post_excerpt') return !orig.value || !!intelSafeUrl(orig.value);
    return (
      begin.value !== '' &&
      end.value !== '' &&
      begin.checkValidity() &&
      end.checkValidity() &&
      +end.value > +begin.value &&
      +end.value - +begin.value <= 600
    );
  }
  const read = intelAction('Fetch selected public pages', async () => {
    if (busy || !fetchOK.checked) return;
    const method = collectMode.value,
      list = urls.value.split(/\s+/).filter(Boolean);
    if (
      list.length < 1 ||
      list.length > 4 ||
      list.some((u) => !intelSafeUrl(u)) ||
      (method !== 'page' && list.length !== 1)
    ) {
      intelStatus(
        collectMsg,
        'Use a single canonical HTTPS source for this method, or up to four public page URLs for ordinary collection.',
        true,
      );
      return;
    }
    if (!validRights(method)) {
      intelStatus(
        collectMsg,
        'Enter the required excerpt details and confirm your rights. Transcript excerpts cover at most ten minutes.',
        true,
      );
      return;
    }
    const req = { topic, urls: list, consent: true };
    if (method !== 'page') req.mode = method;
    if (local(method)) {
      Object.assign(req, { rights_confirmed: true, title: titleIn.value.trim(), publisher: pubIn.value.trim() });
      if (method === 'authorized_transcript')
        Object.assign(req, {
          transcript_rights: rightsType.value,
          transcript_excerpt: bodyIn.value.trim(),
          start_seconds: +begin.value,
          end_seconds: +end.value,
        });
      else {
        Object.assign(req, { excerpt_rights: rightsType.value, post_excerpt: bodyIn.value.trim() });
        if (orig.value.trim()) req.origin_url = orig.value.trim();
      }
      rightsOk.checked = false;
    }
    busy = true;
    fetchOK.checked = false;
    collectMode.disabled = true;
    urls.readOnly = true;
    syncRead();
    intelStatus(
      collectMsg,
      local(method)
        ? 'Validating your supplied excerpt locally…'
        : 'Checking access and collecting permitted material…',
    );
    try {
      const r = await api('/api/intelligence/collect', req);
      if (!alive()) return;
      add(intelArray(r.records));
      const bad = intelArray(r.failures).map(intelPretty);
      intelStatus(
        collectMsg,
        intelArray(r.records).length +
          (local(method) ? ' authorized excerpts added locally. No remote request. ' : ' source records added. ') +
          (bad.length ? 'Not collected: ' + bad.join('; ') : 'No failed source reported.'),
      );
    } catch (e) {
      if (alive()) intelStatus(collectMsg, e.message, true);
    } finally {
      busy = false;
      collectMode.disabled = false;
      urls.readOnly = false;
      syncRead();
    }
  });
  function syncRead() {
    const m = collectMode.value;
    read.disabled = busy || !fetchOK.checked || !urls.value.trim() || !validRights(m);
    read.textContent =
      m === 'authorized_transcript'
        ? 'Add authorized transcript excerpt'
        : m === 'authorized_post_excerpt'
          ? 'Add authorized post excerpt'
          : m === 'youtube_metadata'
            ? 'Fetch video metadata'
            : 'Fetch selected public pages';
  }
  urls.oninput = () => {
    fetchOK.checked = false;
    rightsOk.checked = false;
    syncRead();
  };
  fetchOK.onchange = syncRead;
  collectMode.onchange = () => {
    const m = collectMode.value;
    rightsUI.hidden = !local(m);
    rightsOk.checked = false;
    fetchOK.checked = false;
    rightsType.value = '';
    titleIn.value = pubIn.value = bodyIn.value = begin.value = end.value = orig.value = '';
    if (local(m)) makeInputs();
    fetchLine.querySelector('span').textContent =
      m === 'authorized_transcript'
        ? 'Add this authorized excerpt locally. No video URL will be fetched.'
        : m === 'authorized_post_excerpt'
          ? 'Add this authorized post excerpt locally. No platform will be contacted.'
          : m === 'youtube_metadata'
            ? 'Request publisher metadata for this video URL once. No transcript will be fetched.'
            : 'Fetch exactly these public URLs and the required access checks once.';
    syncRead();
  };
  rightsUI.oninput = (ev) => {
    if (ev.target !== rightsOk) rightsOk.checked = false;
    fetchOK.checked = false;
    syncRead();
  };
  rightsOk.onchange = () => {
    fetchOK.checked = false;
    syncRead();
  };
  collect.append(
    intelLabel('Collection method', collectMode),
    intelLabel('Approved public page URLs', urls),
    rightsUI,
    fetchLine,
    read,
    collectMsg,
  );
  panel.append(intelFold('Read specific public pages', collect));
  syncRead();
  const [estimateLine, estimateOK] = check(
    'Open optional Guesstimate mode after building. Factual results stay unchanged.',
  );
  const run = intelAction(
    'Build intelligence dashboard',
    async () => {
      if (busy) return;
      busy = true;
      run.disabled = true;
      intelStatus(msg, 'Ranking source records, applying your limits and tracing claims to retained evidence…');
      try {
        const p = await api('/api/intelligence/run', {
          topic,
          limits,
          records,
          claims,
          entities,
          discovery,
          limitations,
          as_of: asOf,
          takeaways,
          ...(pricingMethod ? { pricing_method: pricingMethod } : {}),
        });
        if (alive()) show(p, 'Local research run', estimateOK.checked);
      } catch (e) {
        if (alive()) intelStatus(msg, e.message, true);
      } finally {
        busy = false;
        run.disabled = false;
      }
    },
    'primary',
  );
  draw();
  actions.append(run);
  panel.append(tray, estimateLine, actions, msg);
  return panel;
}
function intelReport(pack, origin) {
  const frame = E('article', null, 'intel-report'),
    sources = intelArray(pack.sources),
    byId = new Map(sources.map((s) => [s.id, s])),
    entities = intelArray(pack.entities),
    names = new Map(entities.map((e) => [e.id, e.name || e.id])),
    claims = intelArray(pack.claims);
  const keyEntity = (c) => c.entity_id || c.entity || '',
    keyField = (c) => c.field || 'finding',
    claimTxt = (c) =>
      intelTxt(c.text) ||
      intelTxt(c.finding) ||
      intelTxt(c.statement) ||
      intelTxt(c.summary) ||
      'No statement supplied.';
  const evidenceIds = (c) => intelArray(c.source_ids).filter((id) => byId.has(id)),
    statusOf = (c) => (c.status === 'unknown' || !evidenceIds(c).length ? 'unknown' : c.status || 'unknown');
  const badge = (value) =>
    E(
      'span',
      intelHuman(value),
      'intel-badge intel-' +
        (['documented', 'company_reported', 'inferred', 'unknown', 'observed', 'metadata', 'lead'].includes(value)
          ? value
          : 'neutral'),
    );
  const isPilot = origin === 'Bundled research pilot';
  const title = E('h2', isPilot ? 'The RL supplier landscape' : pack.topic, 'intel-report-title');
  frame.append(title);
  if (isPilot) frame.append(E('p', pack.topic, 'intel-deck'));
  const date = pack.as_of || pack.generated_at || pack.observed_at,
    period = typeof date === 'string' ? ' · ' + date.slice(0, 10) : '';
  frame.append(
    E(
      'p',
      origin +
        period +
        ' · ' +
        sources.length +
        ' selected source' +
        (sources.length === 1 ? '' : 's') +
        ' · ' +
        (pack.budget.paid_calls === 0 ? 'No paid model calls' : 'Local intelligence output'),
      'intel-muted',
    ),
  );
  if (!sources.length && !claims.length) {
    const none = intelSection(
      'No usable evidence yet',
      'This scope has no selected source records. No conclusion or contract estimate can be drawn. Start a new topic and import observations or explicitly search a public index.',
    );
    frame.append(none);
  }
  function inspectionLink(id) {
    const b = intelAction(
      'Inspect ' + id,
      () => {
        selection = '';
        activeSource = id;
        updateRegister();
        const d = sourceNodes.get(id);
        if (d) {
          d.open = true;
          focusAt(d.querySelector('summary'));
        }
      },
      'intel-citation',
    );
    b.title = byId.get(id)?.title || 'Open evidence record';
    return b;
  }
  const brief = pack.brief || {},
    finds = intelArray(pack.takeaways).filter((k) => k.text && evidenceIds(k).length);
  const reported = (
    finds.length ? finds : intelArray(brief.highlights).filter((k) => k.text && evidenceIds(k).length)
  ).slice(0, 3);
  if (!reported.length) {
    const one = claims.find((c) => ['documented', 'company_reported', 'source_observation'].includes(statusOf(c)));
    if (one) reported.push(one);
  }
  const unresolved = claims.find((c) => statusOf(c) === 'unknown');
  const overview = E('div', null, 'intel-overview');
  frame.append(overview);
  if (reported.length || unresolved) {
    const lens = E('section', null, 'intel-reading'),
      h = E('h3', 'What the evidence supports');
    lens.append(h);
    const more = [];
    for (const c of reported) {
      const bit = E('div', null, 'intel-reading-part');
      bit.append(badge(c.status || 'source_observation'), E('p', claimTxt(c)));
      const links = intelRow();
      for (const id of evidenceIds(c)) links.append(inspectionLink(id));
      bit.append(links);
      if (c === reported[0]) lens.append(bit);
      else more.push(bit);
    }
    if (more.length) lens.append(intelFold('More takeaways (' + more.length + ')', ...more));
    if (unresolved) {
      const bit = E('div', null, 'intel-reading-part');
      bit.append(E('strong', 'Open question'), E('p', claimTxt(unresolved)));
      lens.append(bit);
    }
    overview.append(lens);
  }
  if (brief.summary) frame.append(E('p', brief.summary, 'intel-muted'));
  const coverage = intelArray(pack.coverage),
    coverageSec = intelSection(
      'Source coverage',
      'Selected records by channel. Select a row to inspect the evidence. A gap here does not mean the topic has no public coverage.',
    );
  const bars = E('div', null, 'intel-bars');
  bars.setAttribute('role', 'group');
  bars.setAttribute('aria-label', 'Filter evidence by source channel');
  const totalN = Math.max(1, ...Object.keys(intelChannels).map((k) => sources.filter((s) => s.channel === k).length));
  let selection = '',
    filterEntity = '',
    filterField = '',
    filterState = '',
    activeSource = '';
  const buttonRefs = new Map();
  for (const [ch, label] of Object.entries(intelChannels)) {
    const count = sources.filter((s) => s.channel === ch).length,
      cap = coverage.find((x) => x.channel === ch);
    const b = intelAction(
      '',
      () => {
        selection = selection === ch ? '' : ch;
        activeSource = '';
        updateRegister();
        if (!printMode) focusAt(sourceHead);
      },
      'intel-bar',
    );
    b.setAttribute(
      'aria-label',
      label + ': ' + count + ' selected source' + (count === 1 ? '' : 's') + '. Filter source register.',
    );
    b.setAttribute('aria-pressed', 'false');
    const g = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    g.setAttribute('viewBox', '0 0 120 8');
    g.setAttribute('preserveAspectRatio', 'none');
    g.setAttribute('aria-hidden', 'true');
    const observed = sources.filter((s) => s.channel === ch && s.access === 'observed').length;
    for (const [w, cl] of [
      [120, 'intel-track'],
      [(120 * count) / totalN, 'intel-leads'],
      [(120 * observed) / totalN, 'intel-ink'],
    ]) {
      const r = document.createElementNS(g.namespaceURI, 'rect');
      r.setAttribute('width', w);
      r.setAttribute('height', 8);
      r.setAttribute('rx', 4);
      r.setAttribute('class', cl);
      g.append(r);
    }
    b.append(E('span', label), g, E('strong', count));
    if (cap)
      b.title = [cap.status, intelArray(cap.limitations).map(intelPretty).join('; ')].filter(Boolean).join(' · ');
    bars.append(b);
    buttonRefs.set(ch, b);
  }
  const byChannel = E('div', null, 'intel-coverage-table'),
    tab = E('table', null, 'intel-table'),
    thd = E('thead'),
    hdr = E('tr');
  for (const val of [
    'Channel',
    'Status',
    'Selected / requested cap',
    'Observed',
    'Metadata',
    'Leads',
    'Known origin families',
  ]) {
    const t = E('th', val);
    t.scope = 'col';
    hdr.append(t);
  }
  thd.append(hdr);
  tab.append(thd);
  const tb = E('tbody');
  for (const row of coverage) {
    const tr = E('tr'),
      th = E('th', intelHuman(row.channel));
    th.scope = 'row';
    const rows = sources.filter((r) => r.channel === row.channel);
    const count = (kind) => rows.filter((r) => r.access === kind).length;
    tr.append(
      th,
      ...[
        intelHuman(row.status),
        String(row.selected ?? rows.length) + ' / ' + String(row.requested ?? 'Not supplied'),
        row.observed ?? count('observed'),
        row.metadata_only ?? count('metadata'),
        row.lead_only ?? count('lead'),
        row.distinct_known_origins ?? 'Not classified',
      ].map((v) => E('td', v)),
    );
    tb.append(tr);
  }
  tab.append(tb);
  byChannel.append(tab);
  byChannel.tabIndex = 0;
  byChannel.setAttribute('role', 'region');
  byChannel.setAttribute('aria-label', 'Exact channel coverage and access status');
  const sourceSummary = pack.origin_summary,
    originDetail = E('div');
  if (sourceSummary) {
    const summaryRows = E('dl', null, 'intel-receipt');
    for (const [k, label] of [
      ['observed_records', 'Observed records'],
      ['canonical_documents', 'Canonical documents'],
      ['known_families', 'Known origin families'],
      ['known_observed_families', 'Known families with observed material'],
      ['unknown_observed_records', 'Observed records with unknown origin'],
      ['unknown_origin_records', 'Unclassified origins'],
      ['independently_verified_pairs', 'Independently verified pairs'],
    ]) {
      const v = sourceSummary[k];
      summaryRows.append(
        append(
          E('div'),
          E('dt', label),
          E('dd', Number.isInteger(v) ? v : Array.isArray(v) ? v.length : 'Not verified'),
        ),
      );
    }
    originDetail.append(summaryRows);
    for (const m of intelArray(sourceSummary.limitations)) originDetail.append(E('p', intelPretty(m), 'intel-muted'));
  } else
    originDetail.append(
      E(
        'p',
        'No origin analysis is attached to this report. Multiple hosts or URLs may repeat one underlying source.',
        'intel-muted',
      ),
    );
  const originPanel = intelFold('Inspect channel coverage and source independence', byChannel, originDetail);
  coverageSec.append(
    bars,
    E(
      'p',
      'Dark: observed material. Light: metadata or leads only. Bar length compares the retained counts, not platform activity.',
      'intel-muted',
    ),
  );
  const budget = pack.budget || {},
    rec = E('dl', null, 'intel-receipt');
  const stat = (k, v) => {
    rec.append(append(E('div'), E('dt', k), E('dd', v)));
  };
  stat('Selected sources', sources.length + ' / ' + (budget.max_sources ?? 'Not recorded'));
  stat(
    'Evidence token upper bound',
    (budget.token_upper_bound ?? 'Not recorded') + ' / ' + (budget.token_budget ?? 'Not recorded'),
  );
  stat('Paid model calls', String(budget.paid_calls ?? 'Not recorded'));
  const gaps = [
    ...new Set(
      [
        ...intelArray(pack.gaps).map(intelPretty),
        ...coverage.flatMap((x) => intelArray(x.limitations).map((v) => intelHuman(x.channel) + ': ' + intelPretty(v))),
      ].filter(Boolean),
    ),
  ];
  const notes = E('div');
  if (gaps.length) {
    const ul = E('ul');
    gaps.forEach((x) => ul.append(E('li', x)));
    notes.append(ul);
  } else
    notes.append(E('p', 'No additional access limitations were recorded. This is not an assurance of full coverage.'));
  coverageSec.append(originPanel);
  coverageSec.append(
    intelFold(
      'Limits and access gaps (' + gaps.length + ')',
      rec,
      E(
        'p',
        budget.counting_method || 'This ceiling applies to evidence context, not total billed model usage.',
        'intel-muted',
      ),
      E(
        'p',
        pack.methodology || 'A ranked selection from this source pool is not a platform-wide top list.',
        'intel-muted',
      ),
      notes,
    ),
  );
  overview.append(coverageSec);
  let printMode = false,
    showAllClaims = false;
  function focusAt(n) {
    n.focus({ preventScroll: true });
    n.scrollIntoView({ block: 'start', behavior: 'instant' });
  }
  const matrix = E('section', null, 'intel-section');
  if (entities.length && claims.length) {
    matrix.append(
      E('h3', 'Compare the evidence'),
      E(
        'p',
        'Select a cell to see the supporting statements. Counts are statements, not market share or company size.',
        'intel-muted',
      ),
    );
    const fields = [...new Set(claims.filter((c) => keyEntity(c)).map(keyField))],
      table = E('table', null, 'intel-table'),
      the = E('thead'),
      tr = E('tr');
    const nameTH = E('th', 'Subject');
    nameTH.scope = 'col';
    tr.append(nameTH);
    for (const val of fields) {
      const h = E('th', intelHuman(val));
      h.scope = 'col';
      tr.append(h);
    }
    the.append(tr);
    table.append(the);
    const tbody = E('tbody');
    for (const ent of entities) {
      const row = E('tr'),
        th = E('th', ent.name || ent.id);
      th.scope = 'row';
      row.append(th);
      for (const field of fields) {
        const matches = claims.filter((c) => keyEntity(c) === ent.id && keyField(c) === field);
        const td = E('td');
        if (matches.length) {
          const onlyUnknown = matches.every((c) => statusOf(c) === 'unknown');
          const cell = intelAction(
            onlyUnknown ? 'Unknown' : String(matches.length) + ' ' + (matches.length === 1 ? 'finding' : 'findings'),
            () => {
              filterEntity = ent.id;
              filterField = field;
              filterState = '';
              updateClaims();
              focusAt(claimHead);
            },
            'intel-cell' + (onlyUnknown ? ' intel-cell-unknown' : ''),
          );
          cell.setAttribute(
            'aria-label',
            (ent.name || ent.id) +
              ', ' +
              intelHuman(field) +
              ': ' +
              (onlyUnknown ? 'Unknown' : String(matches.length) + ' findings'),
          );
          td.append(cell);
        } else td.append(E('span', 'Not assessed', 'intel-muted'));
        row.append(td);
      }
      tbody.append(row);
    }
    table.append(tbody);
    const sw = E('div', null, 'intel-table-scroll');
    sw.tabIndex = 0;
    sw.setAttribute('aria-label', 'Comparison table; scroll horizontally for additional fields');
    sw.append(table);
    matrix.append(sw);
    frame.append(matrix);
  }
  if (pack.pricing_method && typeof pack.pricing_method === 'object') {
    const m = pack.pricing_method,
      method = intelSection(
        'Commercial evidence',
        'An unpublished contract value is unknown, not zero. Public list prices, supplier budgets and employee rates are different measures.',
      );
    if (m.measured_target) method.append(E('p', 'Measured target: ' + intelTxt(m.measured_target)));
    if (m.rule) method.append(E('p', intelTxt(m.rule), 'intel-muted'));
    const example = m.illustration,
      re = example && Array.isArray(example.source_ids) ? example.source_ids.filter((id) => byId.has(id)) : [];
    if (example && re.length) {
      const ix = E('div');
      ix.append(
        E('strong', intelTxt(example.label, 'Hypothetical scenario, not a contract estimate')),
        E('p', intelTxt(example.formula)),
        E('p', intelPretty(example.assumptions), 'intel-muted'),
        E('p', intelTxt(example.meaning), 'intel-notice'),
      );
      for (const id of re) ix.append(inspectionLink(id));
      method.append(intelFold('Inspect illustrative list-price arithmetic', ix));
    }
    if (m.exclusions?.length)
      method.append(intelFold('What is excluded from contract value', E('p', intelPretty(m.exclusions))));
    frame.append(method);
  }
  const claimSec = intelSection(
      'Findings',
      'Read each statement alongside its evidence status. A published claim is not independent verification.',
    ),
    claimHead = claimSec.querySelector('h3'),
    fil = E('div', null, 'intel-filter'),
    entitySelect = E('select'),
    statusSelect = E('select'),
    claimList = E('div'),
    claimState = E('p', null, 'intel-muted');
  claimHead.tabIndex = -1;
  entitySelect.append(intelOpt('', 'All subjects'));
  for (const ent of entities) entitySelect.append(intelOpt(ent.id, ent.name || ent.id));
  statusSelect.append(intelOpt('', 'All evidence states'));
  for (const state of [...new Set(claims.map(statusOf))]) statusSelect.append(intelOpt(state, intelHuman(state)));
  const clear = intelAction(
    'Reset findings',
    () => {
      filterEntity = filterField = filterState = '';
      updateClaims();
    },
    'sample',
  );
  entitySelect.onchange = () => {
    filterEntity = entitySelect.value;
    filterField = '';
    updateClaims();
  };
  statusSelect.onchange = () => {
    filterState = statusSelect.value;
    updateClaims();
  };
  fil.append(intelLabel('Filter subject', entitySelect), intelLabel('Evidence status', statusSelect), clear);
  claimSec.append(fil, claimState, claimList);
  if (claims.length) frame.append(claimSec);
  function updateClaims() {
    entitySelect.value = filterEntity;
    statusSelect.value = filterState;
    clear.hidden = !(filterEntity || filterField || filterState);
    const listed = claims.filter(
      (c) =>
        (!filterEntity || keyEntity(c) === filterEntity) &&
        (!filterField || keyField(c) === filterField) &&
        (!filterState || statusOf(c) === filterState),
    );
    const displayed = showAllClaims || printMode ? listed : listed.slice(0, 6);
    claimState.textContent =
      displayed.length + ' of ' + claims.length + ' statements' + (filterField ? ' · ' + intelHuman(filterField) : '');
    claimList.replaceChildren();
    if (!listed.length)
      claimList.append(E('p', 'No statements match this selection. Reset findings to see all.', 'intel-notice'));
    for (const c of displayed) {
      const line = E('article', null, 'intel-finding'),
        head = E('div', null, 'intel-line');
      head.append(
        E('strong', (names.get(keyEntity(c)) || keyEntity(c) || 'Research finding') + ' · ' + intelHuman(keyField(c))),
        badge(statusOf(c)),
      );
      line.append(head, E('p', claimTxt(c)));
      const detail = [c.scope, c.limitations, c.as_of]
        .filter((x) => x && intelPretty(x))
        .map(intelPretty)
        .join(' · ');
      if (detail) line.append(E('p', detail, 'intel-muted'));
      const ids = evidenceIds(c);
      if (ids.length) {
        const cite = intelRow();
        cite.setAttribute('aria-label', 'Evidence for this statement');
        for (const id of ids) {
          const s = byId.get(id);
          const bt = intelAction(
            'Inspect ' + id,
            () => {
              selection = '';
              activeSource = id;
              updateRegister();
              const target = sourceNodes.get(id);
              if (target) {
                target.open = true;
                focusAt(target.querySelector('summary'));
              }
            },
            'intel-citation',
          );
          bt.title = s.title || s.url;
          cite.append(bt);
        }
        line.append(cite);
      } else if (statusOf(c) !== 'unknown')
        line.append(E('p', 'No retained source is linked to this statement.', 'intel-notice'));
      claimList.append(line);
    }
    if (displayed.length < listed.length)
      claimList.append(
        intelAction('Show all ' + listed.length + ' matching findings', () => {
          showAllClaims = true;
          updateClaims();
        }),
      );
  }
  const sourceSec = intelSection(
      'Source register',
      'Open a record for the observation, provenance and original public page. Search metadata or a URL alone is not evidence of a buyer or contract.',
    ),
    sourceHead = sourceSec.querySelector('h3');
  sourceHead.tabIndex = -1;
  const regActions = intelRow(),
    regCount = E('p', null, 'intel-muted'),
    regClear = intelAction(
      'Show all sources',
      () => {
        activeSource = selection = '';
        updateRegister();
      },
      'sample',
    ),
    regList = E('div'),
    sourceNodes = new Map();
  regActions.append(regCount, regClear);
  sourceSec.append(regActions, regList);
  frame.append(sourceSec);
  function updateRegister() {
    for (const [ch, b] of buttonRefs) b.setAttribute('aria-pressed', String(selection === ch));
    regList.replaceChildren();
    sourceNodes.clear();
    const selected = sources.filter(
      (s) => (!selection || s.channel === selection) && (!activeSource || s.id === activeSource),
    );
    regCount.textContent =
      selected.length + ' of ' + sources.length + ' source records' + (selection ? ' · ' + intelHuman(selection) : '');
    regClear.hidden = !(selection || activeSource);
    for (const s of selected) {
      const d = E('details', null, 'intel-source'),
        sm = E('summary'),
        caption = E('span', s.title || s.url);
      sm.append(caption, badge(s.access));
      d.append(sm);
      const meta = [
        s.id,
        intelHuman(s.channel),
        s.publisher,
        s.published_at ? 'Published ' + s.published_at : null,
        s.observed_at ? 'Observed ' + s.observed_at : null,
      ].filter(Boolean);
      d.append(E('p', meta.join(' · '), 'intel-muted'));
      if (s.observation) d.append(E('p', intelTxt(s.observation), 'intel-observation'));
      if (s.provenance) d.append(E('p', intelTxt(s.provenance), 'intel-muted'));
      if (s.access === 'lead' || s.access === 'metadata')
        d.append(E('p', 'Discovery context only. Do not treat this as a verified full-text claim.', 'intel-muted'));
      if (s.origin_family) {
        const f = s.origin_family;
        d.append(
          E(
            'p',
            'Origin: ' +
              (f.id || 'not classified') +
              ' · ' +
              intelHuman(f.independence || 'not_established') +
              (f.basis ? ' · ' + intelPretty(f.basis) : ''),
            'intel-muted',
          ),
        );
      }
      if (s.source_class) d.append(E('p', 'Source class: ' + s.source_class, 'intel-muted'));
      if (s.rank_reason) d.append(E('p', 'Rank basis: ' + intelPretty(s.rank_reason), 'intel-muted'));
      if (s.recorded_at || s.statement_at || s.updated_at)
        d.append(
          E(
            'p',
            [
              s.recorded_at && 'Recorded ' + s.recorded_at,
              s.statement_at && 'Statement ' + s.statement_at,
              s.updated_at && 'Updated ' + s.updated_at,
            ]
              .filter(Boolean)
              .join(' · '),
            'intel-muted',
          ),
        );
      if (s.chronology) d.append(E('p', intelTxt(s.chronology), 'intel-muted'));
      if (s.locator) d.append(E('p', 'Locator: ' + intelTxt(s.locator), 'intel-muted'));
      const href = intelSafeUrl(s.citation_url || s.url);
      if (href) d.append(safeLink(href, 'Open original: ' + new URL(href).hostname));
      regList.append(d);
      sourceNodes.set(s.id, d);
    }
    if (!selected.length) {
      const cov = coverage.find((r) => r.channel === selection);
      regList.append(
        E(
          'p',
          cov
            ? intelArray(cov.limitations).map(intelPretty).join(' ') || 'No retained source in this channel.'
            : 'No matching source records.',
          'intel-notice',
        ),
      );
    }
  }
  updateClaims();
  updateRegister();
  // A printed report is the complete evidence trail, not just the currently selected drilldown.
  const restore = () => {
    if (!printMode) return;
    printMode = false;
    for (const d of folds) d.open = false;
    [selection, filterEntity, filterField, filterState, activeSource] = snapshot;
    updateClaims();
    updateRegister();
  };
  let snapshot = [],
    folds = [];
  const before = () => {
    if (!frame.isConnected || wsTab !== 'intelligence' || $('#method').hidden || printMode) return;
    printMode = true;
    snapshot = [selection, filterEntity, filterField, filterState, activeSource];
    selection = filterEntity = filterField = filterState = activeSource = '';
    updateClaims();
    updateRegister();
    for (const n of sourceNodes.values()) n.open = true;
    folds = [...frame.querySelectorAll('.intel-fold:not([open])')];
    for (const d of folds) d.open = true;
  };
  if (window._intelPrintBefore) window.removeEventListener('beforeprint', window._intelPrintBefore);
  if (window._intelPrintAfter) window.removeEventListener('afterprint', window._intelPrintAfter);
  window._intelPrintBefore = before;
  window._intelPrintAfter = restore;
  window.addEventListener('beforeprint', before);
  window.addEventListener('afterprint', restore);
  return frame;
}
document.querySelector('#open-intelligence')?.addEventListener('click', () => {
  wsTab = 'intelligence';
  document
    .querySelectorAll('[data-workspace]')
    .forEach((b) => b.setAttribute('aria-selected', String(b.dataset.workspace === 'intelligence')));
  view('method');
});
