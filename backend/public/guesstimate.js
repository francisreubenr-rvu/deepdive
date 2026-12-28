/* DeepDive 2.7 • Optional local overlay. No storage, upstream calls or writes to strict dossiers. */
'use strict';
const GS_SECTORS = {
  healthcare: 'Healthcare',
  legal: 'Legal',
  engineering: 'Engineering / CAD / CAM',
  edtech: 'Edtech',
  other: 'Other',
  unattributed: 'Unattributed',
};
const GS_COMPANIES = { arcfront: 'Arcfront', mercor: 'Mercor', micro1: 'micro1' };
const gsArr = (v) => (Array.isArray(v) ? v : []);
const gsStr = (v, f = '') => (typeof v === 'string' || typeof v === 'number' ? String(v) : f);
const gsHuman = (k) => gsStr(k).replaceAll('_', ' ');
const gsInfo = (v) =>
  Array.isArray(v)
    ? v.map(gsInfo).filter(Boolean).join(' · ')
    : v && typeof v === 'object'
      ? Object.entries(v)
          .map(([k, n]) => gsHuman(k) + ': ' + gsInfo(n))
          .join(' · ')
      : gsStr(v);
const gsNumber = (v) =>
  !(typeof v === 'number' || (typeof v === 'string' && v.trim() !== ''))
    ? null
    : Number.isFinite(Number(v))
      ? Number(v)
      : null;
const gsFmt = (v, unit) => {
  const x = gsNumber(v);
  if (x === null) return 'Not identified';
  const n = new Intl.NumberFormat('en-US', {
    maximumFractionDigits: 2,
    notation: Math.abs(x) >= 1e6 ? 'compact' : 'standard',
  }).format(x);
  return unit === 'USD'
    ? '$' + n
    : unit === 'USD/month'
      ? '$' + n + '/month'
      : unit === 'USD/year'
        ? '$' + n + '/year'
        : n + ' ' + gsHuman(unit || 'planning units');
};
const gsBounds = (v, unit) => {
  if (!Array.isArray(v) || v.length < 2) return 'Not identified';
  const [a, b] = v.map(gsNumber);
  if (a === null && b === null) return 'Not identified';
  if (a === null) return 'At most ' + gsFmt(b, unit);
  if (b === null) return 'At least ' + gsFmt(a, unit);
  return a === b ? gsFmt(a, unit) : gsFmt(a, unit) + ' to ' + gsFmt(b, unit);
};
const gsText = (s, t, cl) => E(s, t, cl),
  gsBox = (cl) => E('div', null, cl);
const gsLabel = (t, i) => {
  i.setAttribute('aria-label', t);
  const x = E('label', t, 'gs-label');
  x.append(i);
  return x;
};
const gsInput = (value = '', opts = {}) => {
  const i = E('input');
  for (const [k, v] of Object.entries(opts)) i.setAttribute(k, String(v));
  i.value = value;
  return i;
};
const gsNum = (value = '', min = 0, max = 1e12, step = 'any', ph = '') =>
  gsInput(value, { type: 'number', min, max, step, placeholder: ph });
const gsBtn = (label, act, cls = 'secondary') => {
  const b = E('button', label, cls);
  b.type = 'button';
  b.onclick = act;
  return b;
};
const gsDetails = (label, ...kids) => {
  const d = E('details', null, 'gs-fold');
  d.append(E('summary', label), ...kids);
  return d;
};
const gsSafe = (url) => {
  try {
    const u = new URL(url);
    return u.protocol === 'https:' && !u.username && !u.password ? u.href : null;
  } catch {
    return null;
  }
};
const gsSection = (head, note = '') => {
  const s = E('section', null, 'gs-section');
  s.append(E('h3', head));
  if (note) s.append(E('p', note, 'gs-note'));
  return s;
};
const gsLive = (node, msg, bad = false) => {
  node.setAttribute('role', bad ? 'alert' : 'status');
  node.replaceChildren(E('p', msg, bad ? 'gs-error' : 'gs-feedback'));
};
const gsPick = (v, f) => (typeof v === 'string' && v.trim() ? v.trim().replace(/\s+/g, ' ').slice(0, 400) : f);

/* Local-only source adapter. Project only report-visible evidence and claims, not arbitrary
   dossier contents, private comments, user notes, account tokens, history or prior estimates. */
function gsProject(d, format, revision, topic, subject) {
  const cut = (x, n) => (typeof x === 'string' ? x.trim().slice(0, n) : ''),
    id = (x) => (typeof x === 'string' && /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$/.test(x) ? x : ''),
    date = (x) => (typeof x === 'string' && /^\d{4}(?:-\d{2}(?:-\d{2}(?:T[^ ]+)?)?)?$/.test(x) ? x.slice(0, 40) : null);
  const note = [],
    records = [],
    entities = [],
    claims = [],
    srcSeen = new Map(),
    duplicate = new Set(),
    entSeen = new Set(),
    cSeen = new Set();
  const addEnt = (key, label) => {
    if (!id(key) || !cut(label, 150) || entSeen.has(key) || entities.length >= 100) return;
    entSeen.add(key);
    entities.push({ id: key, name: cut(label, 150) });
  };
  const headline = cut(d?.scope?.company || d?.target?.name || subject, 150) || cut(topic, 150);
  const raw =
    format === 'intelligence' ? gsArr(d?.sources) : Array.isArray(d?.evidence) ? d.evidence : gsArr(d?.sources);
  let bytes = 0,
    skip = 0;
  for (const source of raw) {
    if (
      !source ||
      typeof source !== 'object' ||
      source.private === true ||
      ['private', 'restricted', 'denied'].includes(source.access)
    ) {
      skip++;
      continue;
    }
    const k = id(source.id),
      baseUrl = gsSafe(source.url),
      located = gsSafe(source.citation_url),
      url =
        baseUrl &&
        located &&
        located.split('#')[0] === baseUrl.split('#')[0] &&
        /^page=\d{1,5}$/.test(new URL(located).hash.slice(1))
          ? located
          : baseUrl;
    if (!k || !url || source.current === false) {
      skip++;
      continue;
    }
    const legacyCaptured = !!(
      source.current === true &&
      source.content_sha256 &&
      source.retrieved_at &&
      source.observation
    );
    const original = ['observed', 'lead', 'metadata'].includes(source.access)
      ? source.access
      : legacyCaptured
        ? 'observed'
        : 'metadata';
    const observation = cut(source.observation || source.excerpt, 3500);
    const r = {
      id: k,
      url,
      title: cut(source.title || source.url, 400),
      publisher: cut(source.publisher, 200),
      observation,
      access: original === 'observed' && !observation ? 'metadata' : original,
      source_class: cut(source.source_class || source.kind || 'Report record', 110),
      published_at: date(source.published_at),
      observed_at: date(source.observed_at || source.retrieved_at || source.accessed_on || source.retrieved_on),
    };
    if (['x', 'reddit', 'web', 'youtube'].includes(source.channel)) r.channel = source.channel;
    for (const key of ['source_group', 'retrieval_note', 'locator', 'recorded_at', 'statement_at'])
      if (typeof source[key] === 'string' && source[key])
        r[key] = cut(source[key], key === 'locator' ? 500 : key === 'source_group' ? 180 : 900);
    if (Array.isArray(source.date_source_ids))
      r.date_source_ids = source.date_source_ids.map(id).filter(Boolean).slice(0, 40);
    const fingerprint = JSON.stringify(r);
    if (srcSeen.has(k)) {
      if (srcSeen.get(k) !== fingerprint) duplicate.add(k);
      skip++;
      continue;
    }
    srcSeen.set(k, fingerprint);
    const len = new TextEncoder().encode(fingerprint).length;
    if (records.length === 200 || len + bytes > 240000) {
      skip++;
      continue;
    }
    bytes += len;
    records.push(r);
  }
  const kept = records.filter((r) => !duplicate.has(r.id)),
    refs = new Set(kept.map((r) => r.id));
  function addClaim(c) {
    if (!c || typeof c !== 'object' || !id(c.id) || cSeen.has(c.id) || claims.length >= 400) return;
    cSeen.add(c.id);
    const sources = gsArr(c.source_ids);
    if (!sources.length || sources.some((i) => !refs.has(i))) return;
    const row = {
      id: c.id,
      entity_id: entSeen.has(c.entity_id) ? c.entity_id : null,
      field: cut(c.field, 150),
      status: cut(c.status, 100),
      text: cut(c.text, 2000),
      scope: cut(c.scope, 640),
      source_ids: [...new Set(sources)].slice(0, 40),
      as_of: date(c.as_of),
    };
    if (!row.field || !row.text || !row.status) return;
    for (const key of [
      'period',
      'unit',
      'relationship_type',
      'counterparty',
      'source_role',
      'metric',
      'statement_at',
      'period_kind',
      'scope_kind',
      'locator',
      'source_group',
      'parent_observation_id',
    ])
      if (typeof c[key] === 'string' && c[key]) row[key] = cut(c[key], 160);
    if (Array.isArray(c.date_source_ids)) row.date_source_ids = c.date_source_ids.map(id).filter(Boolean).slice(0, 40);
    if (c.limitations) {
      row.limitations = (Array.isArray(c.limitations) ? c.limitations : [c.limitations])
        .filter((x) => typeof x === 'string')
        .slice(0, 6)
        .map((x) => cut(x, 400));
    }
    const len = new TextEncoder().encode(JSON.stringify(row)).length;
    if (len + bytes > 440000) {
      skip++;
      return;
    }
    bytes += len;
    claims.push(row);
  }
  if (format === 'intelligence') {
    for (const e of gsArr(d?.entities)) if (e) addEnt(e.id, e.name);
    for (const c of gsArr(d?.claims)) addClaim(c);
  } else if (d?.target && typeof d.target === 'object') {
    for (const [ei, ent] of [d.target, ...gsArr(d.peers)].entries()) {
      const entid = 'report-entity-' + ei;
      addEnt(entid, ent?.name || headline);
      if (ei === 0)
        for (const item of gsArr(ent?.commercial_observations))
          if (item && typeof item === 'object')
            addClaim({ ...item, id: 'commercial-' + ei + '-' + String(item.id || ''), entity_id: entid });
      for (const [idx, [field, f]] of Object.entries(ent?.facts || {}).entries()) {
        if (!f || typeof f !== 'object') continue;
        addClaim({
          id: 'fact-' + ei + '-' + idx,
          entity_id: entid,
          field,
          status: f.state || 'unknown',
          text: typeof f.value === 'number' ? String(f.value) : f.value,
          scope: ent.name || headline,
          source_ids: f.evidence_ids,
          as_of: d?.scope?.as_of,
          period: f.period,
          unit: f.unit,
          limitations: f.reason,
        });
      }
    }
  } else {
    addEnt('report-subject', headline);
    for (const [si, sec] of gsArr(d?.sections).entries()) {
      if (!sec || sec.id === 'research-receipt') continue;
      for (const [ri, r] of gsArr(sec.rows).entries())
        addClaim({
          id: 'section-' + si + '-' + ri,
          entity_id: r?.subject === headline ? 'report-subject' : null,
          field: r?.label,
          status: r?.state || 'unknown',
          text: r?.detail,
          scope: cut(sec.title, 400),
          source_ids: r?.source_ids,
          as_of: d?.as_of,
          period: r?.period,
          unit: r?.unit,
        });
    }
  }
  if (skip || duplicate.size)
    note.push(
      skip +
        duplicate.size +
        ' malformed, stale, repeated or over-budget source/claim rows were omitted locally. A missing source cannot establish a value.',
    );
  if (format === 'ordinary' && kept.some((r) => r.access === 'metadata'))
    note.push(
      'Legacy records without explicit full-page observation status are marked metadata. Their source links remain inspectable; they are not elevated to verified observations.',
    );
  return {
    records: kept,
    report_context: {
      format,
      subject: headline,
      revision: cut(
        String(d?.report_hash || d?.revision || revision || d?.as_of || d?.scope?.as_of || 'unversioned snapshot'),
        160,
      ),
      as_of: date(d?.as_of || d?.scope?.as_of),
      entities,
      claims,
    },
    warnings: note,
  };
}

function gsCommercialContext(report) {
  const sourceById = new Map(gsArr(report?.evidence).map((r) => [r.id, r]));
  const observations = gsArr(report?.target?.commercial_observations);
  if (!observations.length) return null;
  const host = gsSection(
    'Reported commercial context',
    'Not fiscal revenue or buyer ACV. The dates, scopes and attribution below are those supplied by the source or report author; they are not independently authenticated by this display.',
  );
  host.classList.add('gs-strict-commercial');
  for (const item of observations) {
    if (!item || typeof item.text !== 'string') continue;
    const body = gsBox('gs-record'),
      label =
        (item.id ? item.id + ' · ' : '') +
        gsHuman(item.field || 'Commercial reference') +
        ' · ' +
        gsStr(item.period || item.as_of, 'Period not established');
    body.append(
      E('p', item.text),
      E('p', [item.status && gsHuman(item.status), item.scope, item.unit].filter(Boolean).join(' · '), 'gs-note'),
    );
    const evidence = gsBox('gs-cites');
    for (const id of [...new Set([...gsArr(item.source_ids), ...gsArr(item.date_source_ids)])]) {
      const rec = sourceById.get(id),
        url = gsSafe(rec?.citation_url || rec?.url);
      if (url) evidence.append(safeLink(url, id + ' · ' + (rec.publisher || new URL(url).hostname)));
      else evidence.append(E('span', 'Missing source ' + id, 'gs-note'));
    }
    const dates = [
      item.statement_at && 'Statement ' + item.statement_at,
      item.recorded_at && 'Recorded ' + item.recorded_at,
      item.locator && 'Locator: ' + item.locator,
      item.parent_observation_id && 'Related parent ' + item.parent_observation_id,
    ].filter(Boolean);
    if (dates.length) body.append(E('p', dates.join(' · '), 'gs-note'));
    body.append(evidence);
    host.append(gsDetails(label, body));
  }
  return host;
}
async function gsCalc(payload, signal) {
  const send = async () => {
    const pre = await fetch('/api/config', { signal });
    if (!pre.ok) throw Error('Local session unavailable.');
    const csrf = (await pre.json()).csrf;
    if (typeof csrf !== 'string' || !csrf) throw Error('Local session is incomplete.');
    return fetch('/api/guesstimate/run', {
      method: 'POST',
      signal,
      headers: { 'Content-Type': 'application/json', 'X-Research-Token': csrf },
      body: JSON.stringify(payload),
    });
  };
  let r = await send(),
    v = await r.json();
  if (r.status === 403 && v?.code === 'stale_token') {
    r = await send();
    v = await r.json();
  }
  if (!r.ok) throw Error(gsStr(v?.error, 'Local calculation failed.'));
  return v;
}
function gsAssertResult(r, req) {
  if (
    !r ||
    !r.scenario ||
    !r.strict ||
    !r.allocation ||
    !Array.isArray(r.allocation.cells) ||
    !Array.isArray(r.records)
  )
    throw Error('Incomplete local result. No scenario was applied.');
  if (req.pilot ? r.company_id !== req.company_id : r.subject !== req.subject || r.topic !== req.topic)
    throw Error('The returned result belongs to a different subject. No scenario was applied.');
  const s = r.scenario;
  if (
    !gsStr(s.unit) ||
    gsNumber(s.scope_pool ?? s.company_pool) === null ||
    gsNumber(s.lab_pool) === null ||
    gsNumber(s.share_pct) !== gsNumber(req.settings.share_pct) ||
    gsNumber(s.months) !== gsNumber(req.settings.months)
  )
    throw Error('Returned amounts or assumptions do not match this request.');
  if (req.mapping_selection && r.mapping?.context_digest !== req.mapping_selection.context_digest)
    throw Error('Source revision changed; review the candidates again.');
  return r;
}

function gsReviewEvidence(mapping, result, projection, selected, apply, skip, selectionDirty) {
  const place = gsSection(
    'Review source-linked candidates',
    'DeepDive compared this report’s cited observations with the selected subject. A preview below is a possible planning input, not a saved estimate, verified buyer fee, or permission to use it.',
  );
  const src = new Map(gsArr(result.records).map((r) => [r.id, r])),
    all = gsArr(mapping?.candidates),
    warn = [...gsArr(projection?.warnings), ...gsArr(mapping?.warnings)].filter(Boolean);
  place.classList.add('gs-mapping-review');
  const contexts = projection?.report_context || {},
    facts = gsArr(contexts.claims);
  place.append(
    E(
      'p',
      gsArr(projection?.records).length +
        ' cited source records · ' +
        facts.length +
        ' linked report statements · ' +
        (mapping?.status ? gsHuman(mapping.status) : 'no eligible mapping') +
        '.',
      'gs-note',
    ),
  );
  if (!mapping) {
    place.append(
      E(
        'p',
        'Source mapping is not available for this result; existing report evidence was not converted to a monetary assumption.',
        'gs-feedback',
      ),
    );
    return place;
  }
  const recommended = mapping.recommendation || {},
    applied = mapping.applied || {},
    options = { scale: [], cohort: [] };
  if (!all.length)
    place.append(
      E(
        'p',
        'No compatible numeric candidate was found for this subject and scope. A custom budget or 100 planning units below is explicitly hypothetical.',
        'gs-feedback',
      ),
    );
  const reasons = gsBox('gs-mapping-gaps'),
    candidates = gsBox('gs-mapping-candidates');
  for (const c of all) {
    if (!c || !c.id) continue;
    const both = gsNumber(c.low) !== null && gsNumber(c.high) !== null;
    const eligible = c.eligibility === 'reviewable' && (gsNumber(c.low) !== null || gsNumber(c.high) !== null);
    const canScale =
      ['scale', 'product_line'].includes(c.kind) && eligible && c.preview && typeof c.preview === 'object';
    const canCohort = c.kind === 'cohort' && eligible && both;
    if (canScale) options.scale.push(c);
    if (canCohort) options.cohort.push(c);
    const card = gsBox('gs-mapped-card'),
      title = E('h4', c.label || gsHuman(c.metric) || 'Unidentified candidate'),
      status = gsStr(c.confidence_label || c.eligibility, 'Unverified');
    card.append(
      title,
      E('p', status + ' · ' + (c.kind === 'product_line' ? 'Product-line only' : gsHuman(c.kind)), 'gs-note'),
    );
    if (c.low != null || c.high != null)
      card.append(E('strong', gsBounds([c.low, c.high], c.unit || 'source units'), 'gs-mapped-amount'));
    card.append(
      E('p', gsInfo(c.period) || 'Source period not established', 'gs-note'),
      E('p', gsInfo(c.scope) || 'Subject scope not established', 'gs-note'),
    );
    const sources = gsBox('gs-cites');
    for (const i of gsArr(c.source_ids)) {
      const r = src.get(i),
        u = gsSafe(r?.url);
      if (u) sources.append(safeLink(u, i + ' · ' + (r?.publisher || new URL(u).hostname)));
      else sources.append(E('span', 'Source ' + i + ' requires review.', 'gs-note'));
    }
    card.append(sources);
    const timing = [
      c.statement_at && 'Statement: ' + c.statement_at,
      c.recorded_at && 'Recorded: ' + c.recorded_at,
      c.published_at && 'Published: ' + c.published_at,
      c.locator && 'Locator: ' + c.locator,
      c.parent_observation_id && 'Related parent: ' + c.parent_observation_id,
    ].filter(Boolean);
    if (timing.length) card.append(E('p', timing.join(' · '), 'gs-note'));
    if (c.reason || c.method) card.append(E('p', gsInfo(c.reason || c.method), 'gs-note'));
    if (c.excerpt)
      card.append(
        gsDetails(
          'Inspect matching source passage',
          E('p', gsStr(c.excerpt), 'gs-note'),
          E('p', 'Claim IDs: ' + gsArr(c.claim_ids).join(', '), 'gs-note'),
        ),
      );
    if (canScale) {
      const prev = c.preview,
        range = prev.scope_pool_range || prev.company_pool_range || prev.pool_range || prev.range;
      const label =
        c.kind === 'product_line' ? 'Product-line scenario (never add to company pool)' : 'Company-scale scenario';
      const stat = gsBounds(range, prev.unit || 'USD');
      if (stat !== 'Not identified')
        card.append(E('p', label + ' if held for ' + (prev.months || 12) + ' months: ' + stat + '.', 'gs-feedback'));
      if (gsArr(prev.sensitivity).length) {
        const rows = gsBox('gs-mapping-cases');
        for (const r of prev.sensitivity) {
          const v = r.range || r.lab_pool_range || [r.low, r.high];
          rows.append(E('p', gsStr(r.share_pct) + '% sensitivity: ' + gsBounds(v, prev.unit || 'USD'), 'gs-note'));
        }
        card.append(gsDetails('Inspect source-based sensitivity', rows));
      }
    } else if (c.kind === 'cohort')
      card.append(
        E('p', 'A historical, unnamed count does not identify any client or a closed revenue distribution.', 'gs-note'),
      );
    if (canScale || canCohort) candidates.append(card);
    else reasons.append(card);
  }
  if (candidates.childElementCount) place.append(candidates);
  if (reasons.childElementCount)
    place.append(gsDetails('Context or withheld candidates (' + reasons.childElementCount + ')', reasons));
  if (gsArr(mapping.excluded).length) {
    const excluded = E('ul');
    for (const r of mapping.excluded.slice(0, 50))
      excluded.append(E('li', [r.claim_id, r.reason].filter(Boolean).join(': ')));
    place.append(gsDetails('Why other evidence was not used (' + mapping.excluded.length + ')', excluded));
  }
  if (warn.length) {
    const list = E('ul');
    for (const w of warn) list.append(E('li', gsInfo(w)));
    place.append(gsDetails('Mapping limitations', list));
  }
  if (!options.scale.length && !options.cohort.length) return place;
  const choices = gsBox('gs-fields'),
    s = E('select'),
    co = E('select'),
    end = E('select'),
    notes = E('p', 'Source facts stay unchanged.', 'gs-note');
  s.append(intelOpt('', 'Do not use a scale'));
  for (const item of options.scale)
    s.append(
      intelOpt(
        item.id,
        (item.label || item.id) + (item.kind === 'product_line' ? ' · product line' : ' · company scale'),
      ),
    );
  co.append(intelOpt('', 'Do not assume a complete buyer cohort'));
  for (const item of options.cohort) co.append(intelOpt(item.id, item.label || item.id));
  const knownSc =
    options.scale.find((c) => c.id === applied.scale_id) || options.scale.find((c) => c.id === recommended.scale_id);
  if (knownSc) s.value = knownSc.id;
  if (applied.cohort_id) co.value = applied.cohort_id;
  end.append(
    intelOpt('', 'Select a reported endpoint'),
    intelOpt('low', 'Lower endpoint'),
    intelOpt('high', 'Upper endpoint'),
  );
  if (selected?.range_basis) end.value = selected.range_basis;
  const rangeLabel = gsLabel('Range input for scenario', end);
  choices.append(gsLabel('Scale candidate to use', s), rangeLabel, gsLabel('Cohort candidate to use', co));
  place.append(choices);
  const simple = options.scale.filter(
    (c) =>
      c.kind === 'scale' &&
      c.eligibility === 'reviewable' &&
      gsNumber(c.low) !== null &&
      gsNumber(c.low) === gsNumber(c.high) &&
      c.id === recommended.scale_id,
  );
  let quick = null;
  if (
    simple.length === 1 &&
    options.scale.filter((c) => c.kind === 'scale').length === 1 &&
    !all.some((c) => c.eligibility === 'conflict') &&
    !applied.scale_id &&
    !applied.cohort_id
  ) {
    const c = simple[0];
    const q = gsBox('gs-quick');
    q.append(
      E('strong', 'Use the reported company scale only'),
      E(
        'p',
        c.label +
          ' · ' +
          gsBounds([c.low, c.high], c.unit) +
          ' · ' +
          c.period +
          '. No product amount, buyer count or cross-period alignment is included. Clicking confirms that you reviewed this scope as a planning assumption, not a factual contract.',
        'gs-note',
      ),
    );
    quick = gsBtn(
      'Use reviewed company scale',
      () => apply({ context_digest: mapping.context_digest, acknowledge_scope: true, scale_id: c.id }),
      'primary',
    );
    q.append(quick);
    place.insertBefore(q, choices);
  }
  const [line, ok] = check('I reviewed the source, date, unit and scope. Apply this only as a planning assumption.');
  const [aligned, agree] = check(
    'Assume the selected cohort covers the same scope and period as this scenario. This is not independently established.',
  );
  const go = gsBtn(
    'Apply reviewed candidates',
    () => {
      if (go.disabled) return;
      const pick = { context_digest: mapping.context_digest, acknowledge_scope: true };
      if (s.value) pick.scale_id = s.value;
      if (co.value) {
        pick.cohort_id = co.value;
        pick.align_periods = agree.checked;
      }
      if (!rangeLabel.hidden && end.value) pick.range_basis = end.value;
      apply(pick);
    },
    'primary',
  );
  const no = gsBtn('Keep unanchored planning view', () => skip());
  const acts = gsBox('gs-review-actions');
  acts.append(go, no);
  place.append(line, aligned, notes, acts);
  function sync(reset) {
    const x = options.scale.find((c) => c.id === s.value);
    const range = x && gsNumber(x.low) !== gsNumber(x.high);
    rangeLabel.hidden = !range;
    end.options[1].disabled = Boolean(x && gsNumber(x.low) === null);
    end.options[2].disabled = Boolean(x && gsNumber(x.high) === null);
    if (end.selectedOptions[0]?.disabled) end.value = '';
    if (x?.kind === 'product_line') {
      co.value = '';
      co.disabled = true;
    } else co.disabled = false;
    aligned.hidden = !co.value;
    agree.disabled = !co.value;
    if (reset) {
      ok.checked = false;
      agree.checked = false;
      selectionDirty();
    }
    if (quick) go.className = 'secondary';
    go.disabled = !ok.checked || (!s.value && !co.value) || (co.value && !agree.checked) || (range && !end.value);
    notes.textContent =
      (applied.scale_id || applied.cohort_id
        ? 'A reviewed assumption is applied to the current scenario.'
        : 'No source assumption has been applied.') +
      ' The report’s original factual calculation remains unchanged.' +
      (x?.kind === 'product_line' ? ' A company-wide buyer cohort cannot be assigned to a product-line pool.' : '');
  }
  s.onchange = () => {
    end.value = '';
    sync(true);
  };
  co.onchange = () => sync(true);
  end.onchange = () => sync(true);
  ok.onchange = () => {
    selectionDirty();
    sync(false);
  };
  agree.onchange = () => {
    selectionDirty();
    sync(false);
  };
  sync(false);
  return place;
}

let gsViewCount = 0;
function gsMount({
  pilot = false,
  topic = '',
  subject = '',
  autoOpen = false,
  ordinary = false,
  report = null,
  revision = '',
} = {}) {
  const scope = gsPick(topic, gsPick(subject, 'Current report')),
    name = gsPick(subject, scope),
    shell = E('section', null, 'gs-shell');
  shell.setAttribute('aria-label', 'Guesstimate overlay');
  const head = gsBox('gs-togglehead'),
    text = gsBox(),
    toggle = E('input');
  toggle.type = 'checkbox';
  toggle.setAttribute('role', 'switch');
  toggle.setAttribute('aria-label', 'Guesstimate mode');
  const group = gsLabel('Guesstimate mode', toggle);
  group.className = 'gs-switch';
  text.append(E('p', 'Model what the evidence leaves open. The original report stays unchanged.', 'gs-note'));
  head.append(group, text);
  shell.append(head);
  const panel = gsBox('gs-panel');
  panel.hidden = true;
  panel.id = 'gs-panel-' + ++gsViewCount;
  toggle.setAttribute('aria-controls', panel.id);
  toggle.setAttribute('aria-expanded', 'false');
  shell.append(panel);
  let epoch = 0,
    dispose = null;
  const close = () => {
    epoch++;
    dispose?.();
    dispose = null;
    panel.hidden = true;
    panel.replaceChildren();
    shell.classList.remove('gs-on');
    window.DeepDiveGuesstimatePrint?.set(shell, { phase: 'off', subject: name, topic: scope });
  };
  toggle.onchange = () => {
    toggle.setAttribute('aria-expanded', String(toggle.checked));
    if (!toggle.checked) {
      close();
      return;
    }
    const session = ++epoch;
    panel.hidden = false;
    shell.classList.add('gs-on');
    dispose = gsSession(
      panel,
      { pilot, scope, name, ordinary, report, revision },
      () => toggle.checked && session === epoch && shell.isConnected && !shell.closest('.view')?.hidden,
    );
  };
  if (autoOpen) {
    toggle.checked = true;
    toggle.onchange();
  }
  return shell;
}
function gsSession(panel, ctx, alive) {
  const { pilot, scope, name, ordinary } = ctx;
  const projection = !pilot
    ? gsProject(ctx.report || {}, ordinary ? 'ordinary' : 'intelligence', ctx.revision, scope, name)
    : null;
  const choices = projection?.report_context?.entities || [];
  let subjectName =
    choices.length === 1
      ? choices[0].name
      : choices.length > 1
        ? choices.find((e) => e.name === projection?.report_context.subject)?.name || ''
        : projection?.report_context.subject || name;
  panel.replaceChildren();
  const title = E('h2', pilot ? 'Contract scenarios' : 'Planning scenarios'),
    intro = E(
      'p',
      ordinary
        ? 'Build a separate planning scenario for ' +
            name +
            '. Review the report’s cited public evidence before applying a company or product-line input. No source claim or prior estimate is rewritten.'
        : 'Separate reported business scale from the annual amounts a customer actually committed. Shaded ranges below describe assumptions, not a forecast.',
      'gs-deck',
    );
  panel.append(title, intro);
  const mast = gsBox('gs-mast'),
    company = E('select');
  if (pilot) {
    for (const [k, n] of Object.entries(GS_COMPANIES)) company.append(intelOpt(k, n));
    mast.append(gsLabel('Company', company));
  } else
    mast.append(
      E('strong', name),
      E('p', 'Custom topic · starts in normalized planning units unless a USD budget is supplied.', 'gs-note'),
    );
  panel.append(mast);
  const subjectChoice = E('select');
  if (!pilot && choices.length > 1) {
    subjectChoice.append(intelOpt('', 'Choose one dossier subject'));
    const labels = [...new Set(choices.map((e) => e.name))];
    for (const l of labels) subjectChoice.append(intelOpt(l, l));
    subjectChoice.value = subjectName;
    mast.append(gsLabel('Report subject for source mapping', subjectChoice));
  }
  const form = E('form', null, 'gs-form'),
    summary = gsBox('gs-summary'),
    charts = gsBox('gs-charts'),
    msg = gsBox('gs-msg'),
    exportBox = gsBox('gs-export');
  msg.setAttribute('aria-live', 'polite');
  msg.setAttribute('aria-atomic', 'true');
  const mappingBox = gsBox('gs-mapping');
  panel.append(mappingBox, summary, form, msg, charts, exportBox);
  let rev = 0,
    current = null,
    request = null,
    editor = null,
    slotCount = 0,
    snapshot = null;
  let edits = false,
    controller = null,
    selected = null,
    reviewed = false;
  const shell = panel.closest('.gs-shell');
  const setPrint = (phase, more = {}) =>
    window.DeepDiveGuesstimatePrint?.set(shell, {
      phase,
      subject: pilot ? GS_COMPANIES[company.value] || 'Arcfront' : subjectName,
      topic: scope,
      asOf: projection?.report_context.as_of ?? (pilot ? '2026-12-28' : null),
      ...more,
    });
  function stop() {
    controller?.abort();
    controller = null;
  }
  function cancel() {
    stop();
    rev++;
    edits = true;
    request = null;
    current = null;
    summary.replaceChildren();
    charts.replaceChildren();
    mappingBox.replaceChildren();
    exportBox.replaceChildren();
    gsLive(msg, 'Calculation cancelled. The original report was not changed.');
    msg.append(gsBtn('Retry scenario', run));
    editor.recalc.disabled = false;
    setPrint('invalid', { reason: 'Calculation cancelled before a matching scenario was ready.' });
  }

  function stateValid(id) {
    return id === rev && alive();
  }
  function invalidate() {
    stop();
    rev++;
    edits = true;
    current = null;
    request = null;
    mappingBox.replaceChildren();
    summary.replaceChildren();
    charts.replaceChildren();
    exportBox.replaceChildren();
    setPrint('dirty', { reason: 'Assumptions changed; recalculate.' });
    gsLive(msg, 'Assumptions changed. Recalculate to see and export a matching scenario.');
    editor?.recalc.removeAttribute('disabled');
  }
  function num(i, { required = false, integer = false, min = 0, max = 1e12 } = {}) {
    if (i.value === '') {
      if (required) throw Error((i.getAttribute('aria-label') || 'Value') + ' is required.');
      return undefined;
    }
    const n = Number(i.value);
    if (!Number.isFinite(n) || n < min || n > max || (integer && !Number.isInteger(n)))
      throw Error((i.getAttribute('aria-label') || 'Value') + ' is outside its allowed range.');
    return n;
  }
  function getSettings() {
    const e = editor,
      s = {
        share_pct: num(e.share, { required: true, max: 100 }),
        months: num(e.months, { required: true, min: 1, max: 12, integer: true }),
        task_volume: num(e.vol, { required: true, min: 1, max: 1000000, integer: true }),
      };
    const b = num(e.budget, { max: 1e12 });
    if (b !== undefined) s.budget_usd = b;
    const bc = num(e.buyers, { integer: true, max: 12, min: 1 });
    if (bc !== undefined) s.buyer_count = bc;
    else if (pilot && e.align && !e.alignWrap.hidden && e.align.checked) s.align_periods = true;
    const pct = (map, label) => {
      const o = {};
      for (const [key, i] of Object.entries(map)) {
        const v = num(i, { max: 100 });
        if (v !== undefined) o[key] = v;
      }
      const sum = Object.values(o).reduce((a, v) => a + v, 0);
      if (sum > 100.0000001) throw Error(label + ' shares add to more than 100%. Remove overlap or lower a share.');
      return o;
    };
    const a = pct(e.sectors, 'Sector'),
      r = pct(e.slotInputs, 'Buyer');
    if (Object.keys(a).length) s.sector_shares = a;
    if (Object.keys(r).length) s.buyer_shares = r;
    if (e.comp.value) s.comparable_id = e.comp.value;
    if (!pilot) {
      const aliases = {};
      for (const [k, i] of Object.entries(e.aliases)) if (i.value.trim()) aliases[k] = i.value.trim();
      if (Object.keys(aliases).length) s.sector_labels = aliases;
      const fields = [e.metricLabel.value.trim(), e.metricUnit.value.trim(), e.low.value, e.high.value];
      if (fields.some(Boolean)) {
        if (!fields.every(Boolean))
          throw Error('Enter the metric name, unit and both endpoints, or clear all four fields.');
        const lo = num(e.low, { required: true, min: -1e12 }),
          hi = num(e.high, { required: true, min: -1e12 });
        if (lo > hi) throw Error('Metric lower bound exceeds the upper bound.');
        s.metric_label = fields[0];
        s.metric_unit = fields[1];
        s.metric_range = [lo, hi];
      }
      const us = [
        e.rateLow.value,
        e.rateHigh.value,
        e.volume.value,
        e.rateUnit.value.trim(),
        e.volumeUnit.value.trim(),
      ];
      if (us.some(Boolean)) {
        if (!us.every(Boolean)) throw Error('Enter both rate endpoints, a volume, and matching units.');
        if (us[3].split('/').length !== 2 || us[3].split('/')[1].trim() !== us[4])
          throw Error('Use a rate such as USD/task and the matching volume unit task.');
        s.unit_rate_low = num(e.rateLow, { required: true });
        s.unit_rate_high = num(e.rateHigh, { required: true });
        if (s.unit_rate_high < s.unit_rate_low) throw Error('Unit price upper bound is below the lower bound.');
        s.volume = num(e.volume, { required: true });
        s.rate_unit = us[3];
        s.volume_unit = us[4];
      }
    }
    return s;
  }
  function setSlots(n) {
    const e = editor,
      prev = Object.fromEntries(Object.entries(e.slotInputs).map(([k, i]) => [k, i.value]));
    e.slotInputs = {};
    e.slots.replaceChildren();
    if (!Number.isInteger(n) || n < 1 || n > 12) {
      e.slots.append(
        E(
          'p',
          'No named or numbered buyer is inferred. Enter a hypothetical buyer count to model anonymous slots.',
          'gs-note',
        ),
      );
      return;
    }
    for (let i = 1; i <= n; i++) {
      const name = 'Lab slot ' + i,
        control = gsNum(prev[name] || '', 0, 100, 'any', 'Not allocated');
      e.slotInputs[name] = control;
      e.slots.append(gsLabel(name + ' share (%)', control));
    }
  }
  function prepare() {
    rev++;
    edits = false;
    current = null;
    request = null;
    snapshot = null;
    slotCount = 0;
    stop();
    selected = null;
    reviewed = false;
    mappingBox.replaceChildren();
    setPrint('dirty', { reason: 'Changed topic or company.' });
    summary.replaceChildren();
    form.replaceChildren();
    charts.replaceChildren();
    exportBox.replaceChildren();
    msg.replaceChildren();
    const e = {
      share: gsNum('50', 0, 100),
      budget: gsNum('', 0, 1e12, 'any', pilot ? 'Use source pace, if available' : 'Use 100 planning units'),
      months: gsNum('12', 1, 12, 1),
      buyers: gsNum('', 1, 12, 1, 'No assumed count'),
      vol: gsNum('1', 1, 1000000, 1),
      comp: E('select'),
      slots: gsBox('gs-fields'),
      slotInputs: {},
      sectors: {},
      aliases: {},
    };
    editor = e;
    const fit = gsBox('gs-fields');
    fit.append(
      gsLabel(pilot ? 'Illustrative lab share (%)' : 'Target-group share (%)', e.share),
      gsLabel('Custom budget (USD)', e.budget),
      gsLabel('Period (months)', e.months),
      gsLabel('Anonymous buyer count', e.buyers),
    );
    const [alignWrap, align] = check(
      'For this scenario only, assume the reported anonymous cohort covers the same period and exhausts the selected lab pool.',
    );
    e.alignWrap = alignWrap;
    e.align = align;
    alignWrap.hidden = true;
    const alignNote = E('p', '', 'gs-note');
    e.alignNote = alignNote;
    const cohortReview = gsBox('gs-cohort-review');
    cohortReview.append(alignNote, alignWrap);
    const sect = gsBox('gs-fields');
    for (const [k, n] of Object.entries(GS_SECTORS)) {
      if (k === 'unattributed') continue;
      const v = gsNum('', 0, 100, 'any', 'Unspecified');
      e.sectors[k] = v;
      sect.append(gsLabel(n + ' share (%)', v));
    }
    const boxes = [
      E(
        'p',
        'Percentages are assumptions, not evidence. Unassigned shares remain in a read-only unattributed bucket. Never enter the same activity into two sectors.',
        'gs-note',
      ),
      sect,
    ];
    if (!pilot) {
      const labels = gsBox('gs-fields');
      for (const [k, n] of Object.entries(GS_SECTORS)) {
        const i = gsInput('', { type: 'text', maxlength: 40, placeholder: n });
        e.aliases[k] = i;
        labels.append(gsLabel(n + ' display name', i));
      }
      boxes.push(gsDetails('Rename categories for this topic', labels));
    }
    const sectFold = gsDetails('Allocate the scenario by sector', ...boxes),
      buyerFold = gsDetails(
        'Allocate anonymous buyer shares',
        E(
          'p',
          'Do not enter client names. These slots are hypothetical and do not establish a relationship.',
          'gs-note',
        ),
        e.slots,
      );
    e.comp.append(intelOpt('', 'Use available comparable'));
    const cfit = gsBox('gs-fields');
    cfit.append(gsLabel('Comparable deal volume', e.vol), gsLabel('Comparable rate reference', e.comp));
    const adv = gsDetails(
      'Inspect or edit scenario assumptions',
      fit,
      cohortReview,
      sectFold,
      buyerFold,
      gsDetails('Edit unit-rate comparables', cfit),
    );
    if (!pilot) {
      const custom = gsBox('gs-fields');
      e.metricLabel = gsInput('', { maxlength: 70, placeholder: 'e.g. Annual inspected sites' });
      e.metricUnit = gsInput('', { maxlength: 30, placeholder: 'e.g. sites/year' });
      e.low = gsNum('', -1e12, 1e12);
      e.high = gsNum('', -1e12, 1e12);
      custom.append(
        gsLabel('Custom metric name', e.metricLabel),
        gsLabel('Custom metric unit', e.metricUnit),
        gsLabel('Custom metric lower bound', e.low),
        gsLabel('Custom metric upper bound', e.high),
      );
      adv.append(
        gsDetails(
          'Model another numeric field',
          E('p', 'A user-entered range in its own units, never converted to a dollar claim.', 'gs-note'),
          custom,
        ),
      );
      const uv = gsBox('gs-fields');
      e.rateLow = gsNum();
      e.rateHigh = gsNum();
      e.volume = gsNum();
      e.rateUnit = gsInput('', { maxlength: 30, placeholder: 'e.g. USD/task' });
      e.volumeUnit = gsInput('', { maxlength: 30, placeholder: 'e.g. task' });
      uv.append(
        gsLabel('Unit rate lower', e.rateLow),
        gsLabel('Unit rate upper', e.rateHigh),
        gsLabel('Conditional volume', e.volume),
        gsLabel('Rate unit', e.rateUnit),
        gsLabel('Volume unit', e.volumeUnit),
      );
      adv.append(gsDetails('Model a price times a volume', uv));
    }
    const recalc = E('button', 'Recalculate scenario', 'primary');
    recalc.type = 'submit';
    e.recalc = recalc;
    adv.append(recalc);
    form.append(adv);
    setSlots(0);
    const pb = window.fwScenarioPlaybookDraft,
      nowSubject = pilot ? GS_COMPANIES[company.value] : subjectName;
    if (
      pb?.subject &&
      pb.subject.trim().toLowerCase() === nowSubject.trim().toLowerCase() &&
      Object.keys(pb.settings || {}).length
    ) {
      const load = gsBtn('Load playbook scenario draft', () => {
        const q = pb.settings || {};
        for (const [field, key] of [
          ['share', 'share_pct'],
          ['budget', 'budget_usd'],
          ['months', 'months'],
          ['buyers', 'buyer_count'],
          ['vol', 'task_volume'],
          ['metricLabel', 'metric_label'],
          ['metricUnit', 'metric_unit'],
          ['rateLow', 'unit_rate_low'],
          ['rateHigh', 'unit_rate_high'],
          ['volume', 'volume'],
          ['rateUnit', 'rate_unit'],
          ['volumeUnit', 'volume_unit'],
        ])
          if (e[field] && q[key] != null) e[field].value = String(q[key]);
        if (Array.isArray(q.metric_range) && e.low && e.high) {
          e.low.value = q.metric_range[0] ?? '';
          e.high.value = q.metric_range[1] ?? '';
        }
        for (const [k, v] of Object.entries(q.sector_shares || {})) if (e.sectors[k]) e.sectors[k].value = v;
        for (const [k, v] of Object.entries(q.sector_labels || {})) if (e.aliases[k]) e.aliases[k].value = String(v);
        setSlots(+e.buyers.value || 0);
        for (const [k, v] of Object.entries(q.buyer_shares || {})) if (e.slotInputs[k]) e.slotInputs[k].value = v;
        e.align.checked = false;
        selected = null;
        reviewed = false;
        adv.open = true;
        invalidate();
        gsLive(
          msg,
          'Loaded ' +
            pb.name +
            ' version ' +
            pb.version +
            ' as editable assumptions. Review and recalculate; no source approval or buyer identity was restored.',
        );
      });
      form.prepend(
        gsDetails(
          'Matching playbook available: ' + pb.name,
          E('p', 'These saved assumptions are not evidence and have not been applied.', 'gs-note'),
          load,
        ),
      );
    }

    form.oninput = (ev) => {
      if (ev.target === e.months || ev.target === e.budget) {
        e.align.checked = false;
        if (!pilot && ev.target === e.months && selected) {
          selected = null;
          reviewed = false;
        }
      }
      if (ev.target === e.buyers) {
        if (e.buyers.value !== '') {
          e.align.checked = false;
          e.align.disabled = true;
        } else e.align.disabled = false;
        setSlots(e.buyers.value === '' ? slotCount : Number(e.buyers.value));
        if (!pilot && selected?.cohort_id) {
          selected = null;
          reviewed = false;
        }
      }
      if (ev.target === e.budget && selected?.scale_id) {
        selected = null;
        reviewed = false;
      }
      invalidate();
    };
    form.onchange = (ev) => {
      if (ev.target.tagName === 'SELECT') invalidate();
    };
    form.onsubmit = (ev) => {
      ev.preventDefault();
      run();
    };
    if (ctx.pilot)
      company.onchange = () => {
        prepare();
        run();
      };
    if (!pilot && choices.length > 1)
      subjectChoice.onchange = () => {
        subjectName = subjectChoice.value;
        prepare();
        run();
      };
  }
  async function run() {
    stop();
    if (!pilot && !subjectName) {
      gsLive(
        msg,
        'Choose the report subject to preview its source-linked evidence. No mixed-company pool was calculated.',
      );
      setPrint('dirty', { reason: 'Choose one subject before calculating.' });
      return;
    }
    let s;
    try {
      s = getSettings();
    } catch (err) {
      rev++;
      current = null;
      request = null;
      summary.replaceChildren();
      charts.replaceChildren();
      mappingBox.replaceChildren();
      exportBox.replaceChildren();
      setPrint('invalid', { reason: err.message });
      gsLive(msg, err.message, true);
      return;
    }
    const call = ++rev;
    const b = pilot
      ? { pilot: true, company_id: company.value, settings: s }
      : {
          pilot: false,
          topic: scope,
          subject: subjectName.slice(0, 200),
          settings: s,
          records: projection.records,
          report_context: { ...projection.report_context, subject: subjectName.slice(0, 200) },
          ...(selected ? { mapping_selection: selected } : {}),
        };
    controller = new AbortController();
    const signal = controller.signal;
    setPrint('pending', { request: b, generation: call });
    editor.recalc.disabled = true;
    mappingBox.replaceChildren();
    summary.replaceChildren();
    gsLive(msg, 'Recomputing compatible bounds and checking the selected assumptions…');
    charts.replaceChildren();
    exportBox.replaceChildren();
    current = null;
    request = null;
    msg.append(gsBtn('Cancel calculation', cancel));
    try {
      const result = await gsCalc(b, signal);
      if (!stateValid(call)) return;
      gsAssertResult(result, b);
      current = result;
      request = b;
      edits = false;
      msg.replaceChildren();
      snapshot = result;
      const e = editor;
      const historical = result.scenario?.reported_cohort || result.reported_cohort || null;
      const cohortKnown = pilot && (!!historical || gsArr(result.scenario?.buyer_count_sources).length > 0);
      e.alignWrap.hidden = !cohortKnown;
      e.align.disabled = !!e.buyers.value.trim();
      e.alignNote.textContent = cohortKnown
        ? 'Historical reference: ' +
          (historical?.value != null ? historical.value + ' unnamed labs. ' : '') +
          (historical?.qualification ||
            gsInfo(result.scenario?.buyer_count_basis) ||
            'A dated cohort is not automatically the denominator for a different-period revenue scale.')
        : '';
      slotCount = Number(result.scenario?.buyer_count) || 0;
      if (e.buyers.value === '')
        e.buyers.placeholder = slotCount ? 'Reported reference: ' + slotCount : 'No asserted client count';
      setSlots(Number(e.buyers.value) || slotCount);
      const compVal = e.comp.value;
      e.comp.replaceChildren(intelOpt('', 'Use available comparable'));
      for (const item of gsArr(result.comparables)) {
        if (item.id && item.can_scale !== false) e.comp.append(intelOpt(item.id, item.label || item.id));
      }
      if ([...e.comp.options].some((o) => o.value === compVal)) e.comp.value = compVal;
      let mustReview = false;
      if (!pilot) {
        const review = gsReviewEvidence(
          result.mapping,
          result,
          projection,
          selected,
          (pick) => {
            selected = pick;
            reviewed = true;
            editor.budget.value = '';
            if (pick.cohort_id) editor.buyers.value = '';
            invalidate();
            run();
          },
          () => {
            selected = null;
            reviewed = true;
            invalidate();
            run();
          },
          () => {
            stop();
            rev++;
            reviewed = false;
            edits = true;
            current = null;
            request = null;
            summary.replaceChildren();
            charts.replaceChildren();
            exportBox.replaceChildren();
            setPrint('dirty', { reason: 'Candidate selection changed and is not applied.' });
            gsLive(msg, 'Candidate selection changed. Apply the reviewed choice before printing or exporting.');
          },
        );
        mappingBox.replaceChildren(review);
        mustReview = !!review.querySelector('.gs-review-actions') && !reviewed;
      }
      renderGSResult(
        result,
        b,
        summary,
        charts,
        (opts) => {
          e.share.value = String(opts);
          invalidate();
          run();
        },
        (mix) => {
          for (const [key, input] of Object.entries(e.sectors))
            input.value = Object.hasOwn(mix, key) ? String(mix[key]) : '';
          invalidate();
          run();
        },
      );
      if (mustReview) {
        exportBox.replaceChildren(
          E(
            'p',
            'Review and apply a candidate, or explicitly keep the unanchored scenario, before exporting this overlay.',
            'gs-note',
          ),
        );
        setPrint('dirty', { reason: 'Source-linked candidates have not been reviewed for this scenario.' });
        return;
      }
      setPrint('ready', { generation: call, request: b, result });
      const ex = gsBtn('Export scenario JSON', () => {
        if (!current || !request || edits || !stateValid(call)) return;
        const receipt = {
          format: 'fieldwork_guesstimate_scenario_v1',
          hypothetical: true,
          scope: ctx.scope,
          strict_report_mutated: false,
          request,
          result: current,
        };
        gsExport(receipt, exportBox);
      });
      exportBox.append(
        ex,
        E(
          'p',
          'Exports this overlay and its assumptions only. Use the report’s Export JSON for factual evidence.',
          'gs-note',
        ),
      );
    } catch (err) {
      if (stateValid(call)) {
        current = null;
        request = null;
        setPrint('error', { reason: gsStr(err.message, 'Local calculation failed.') });
        summary.replaceChildren();
        mappingBox.replaceChildren();
        gsLive(
          msg,
          'Scenario unavailable: ' +
            err.message +
            ' You can revise the assumptions and retry. Strict evidence is unchanged.',
          true,
        );
        const retry = gsBtn('Retry scenario', run);
        msg.append(retry);
        if (selected)
          msg.append(
            gsBtn('Discard selection and rescan evidence', () => {
              selected = null;
              reviewed = false;
              run();
            }),
          );
      }
    } finally {
      if (stateValid(call)) {
        editor.recalc.disabled = false;
        controller = null;
      }
    }
  }
  prepare();
  run();
  return () => {
    stop();
    rev++;
    current = null;
    request = null;
  };
}
function gsExport(receipt, box) {
  const data = JSON.stringify(receipt, null, 2);
  if (window.webkit?.messageHandlers?.native) {
    const ta = E('textarea');
    ta.readOnly = true;
    ta.rows = 6;
    ta.value = data;
    ta.setAttribute('aria-label', 'Exported scenario JSON');
    const f = gsDetails('Scenario JSON · select all and copy', ta);
    f.open = true;
    box.append(f);
    ta.focus();
    ta.select();
    return;
  }
  const url = URL.createObjectURL(new Blob([data], { type: 'application/json' }));
  const a = E('a');
  a.href = url;
  a.download = 'DeepDive-guesstimate-scenario.json';
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function renderGSResult(result, request, summary, charts, setPreset, setSectorMix) {
  const sc = result.scenario || {},
    al = result.allocation || {},
    strict = result.strict || {},
    anchor = result.anchor || {},
    unit = sc.unit || 'planning units';
  const isUSD = unit === 'USD';
  const records = gsArr(result.records),
    refs = new Map(records.map((r, i) => [r.id || r.source_id || i, r]));
  const recordsBlock = (ids, label = 'View source') => {
    const div = gsBox('gs-cites');
    for (const id of gsArr(ids)) {
      const rec = refs.get(id),
        u = gsSafe(rec?.url);
      if (u) {
        const link = safeLink(u, label + ' ' + id + ' · ' + (rec?.publisher || new URL(u).hostname));
        link.title = rec?.title || u;
        div.append(link);
      } else div.append(E('span', 'Source ' + id + ' · see evidence register', 'gs-note'));
    }
    return div;
  };
  const actual = strict.annual_buyer_acv_usd;
  summary.replaceChildren();
  const top = gsBox('gs-result-head');
  const f = gsBox('gs-fact'),
    v = gsBox('gs-whatif');
  f.append(
    E('h3', 'Annual buyer commitment'),
    E(
      'strong',
      Array.isArray(actual) ? gsBounds(actual, 'USD') : actual != null ? gsFmt(actual, 'USD') : 'Not identified',
      'gs-stat',
    ),
    E('p', gsStr(strict.reason, 'No scoped, dated buyer-side commitment is established.'), 'gs-note'),
  );
  v.append(
    E('h3', request.pilot ? 'Illustrative lab allocation' : 'Illustrative group allocation'),
    E('strong', gsFmt(sc.lab_pool, unit), 'gs-stat'),
    E(
      'p',
      'Planning scenario only · ' +
        gsStr(sc.share_pct ?? request.settings.share_pct) +
        '% of ' +
        gsFmt(sc.scope_pool ?? sc.company_pool, unit) +
        (sc.scope_kind === 'product_line' ? ' product-line pool' : ' scoped pool') +
        ' over ' +
        gsStr(sc.months ?? request.settings.months) +
        ' months. Not a contract estimate.',
      'gs-note',
    ),
  );
  top.append(f, v);
  summary.append(top);
  const scale = gsSection(
    'Scale anchor',
    'A reported pace is contextual evidence, not a named buyer’s realized annual contract value. Product-line and company-wide references are alternative scopes, never additive.',
  );
  scale.classList.add('gs-anchor');
  const fields = [];
  if (anchor.label) fields.push(gsStr(anchor.label));
  if (anchor.metric) fields.push(gsHuman(anchor.metric));
  const amount = gsNumber(anchor.original_amount ?? anchor.amount);
  if (amount !== null)
    fields.push(
      new Intl.NumberFormat('en-US', {
        notation: Math.abs(amount) >= 1e6 ? 'compact' : 'standard',
        maximumFractionDigits: 2,
      }).format(amount) +
        ' ' +
        gsStr(anchor.original_unit || anchor.unit, 'reported units'),
    );
  if (anchor.period) fields.push(gsInfo(anchor.period));
  const dated = anchor.statement_at || anchor.observed_at || anchor.as_of || anchor.date || anchor.published_at;
  if (dated) fields.push(gsInfo(dated));
  scale.append(
    E(
      'p',
      fields.join(' · ') ||
        'No admissible vendor pace for this topic. The model uses your explicit budget or a normalized 100-unit frame.',
    ),
  );
  if (anchor.reported_at) scale.append(E('p', 'Published / reported ' + gsInfo(anchor.reported_at), 'gs-note'));
  if (anchor.limitations || anchor.qualification)
    scale.append(E('p', gsInfo(anchor.limitations || anchor.qualification), 'gs-note'));
  if (anchor.source_ids) scale.append(recordsBlock(anchor.source_ids, 'Inspect scale source'));
  summary.append(scale);
  charts.replaceChildren();
  const sens = gsSection(
      'How sensitive is the result?',
      'Select a share to recalculate. These are separate what-if cases; their totals must not be added.',
    ),
    sensRows = gsArr(sc.sensitivity);
  const bars = gsBox('gs-bars');
  const max = Math.max(1, ...sensRows.map((row) => gsNumber(row.lab_pool) || 0));
  for (const row of sensRows) {
    const share = gsNumber(row.share_pct),
      cash = gsNumber(row.lab_pool);
    if (share === null || cash === null) continue;
    const btn = gsBtn('', () => setPreset(share), 'gs-bar');
    btn.setAttribute('aria-pressed', String(share === gsNumber(sc.share_pct)));
    btn.setAttribute('aria-label', 'Use ' + share + '% scenario');
    const ns = 'http://www.w3.org/2000/svg',
      svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('viewBox', '0 0 100 8');
    svg.setAttribute('preserveAspectRatio', 'none');
    svg.setAttribute('aria-hidden', 'true');
    for (const [w, cls] of [
      [100, 'gs-track'],
      [(100 * cash) / max, 'gs-fill'],
    ]) {
      const r = document.createElementNS(ns, 'rect');
      r.setAttribute('width', String(Math.min(100, Math.max(0, w))));
      r.setAttribute('height', '8');
      r.setAttribute('rx', '4');
      r.setAttribute('class', cls);
      svg.append(r);
    }
    btn.append(E('span', share + '%'), svg, E('strong', gsFmt(cash, unit)));
    bars.append(btn);
  }
  if (!bars.children.length)
    bars.append(E('p', 'No numeric sensitivity cases were returned. Review the basis above.', 'gs-note'));
  sens.append(bars);
  const explanation = gsDetails(
    'What is assumed?',
    E('p', gsInfo(sc.basis) || 'User-defined planning scenario.'),
    E('p', gsInfo(sc.assumptions) || 'No additional assumptions recorded.', 'gs-note'),
  );
  sens.append(explanation);
  charts.append(sens);
  const rank = gsSection(
      'Anonymous buyer bounds',
      'A conditional range is not a probability interval or a named-client ranking. Never add separate maxima.',
    ),
    rankInfo = gsBox('gs-rank');
  const n = gsNumber(sc.buyer_count);
  const rankBasis = sc.buyer_count_basis ?? sc.rank_basis ?? sc.rank_note ?? null;
  const stats = [
    [n === null ? 'Buyer count not established' : n + ' anonymous buyer slots', 'Not an assignment to named clients.'],
    [gsFmt(sc.average_if_n, unit), 'Equal split only if the stated cohort is adopted.'],
    [gsBounds([sc.largest_low, sc.largest_high], unit), 'Possible largest anonymous share of the selected pool.'],
  ];
  for (const [val, desc] of stats) {
    const st = gsBox('gs-small-stat');
    st.append(E('strong', val), E('p', desc, 'gs-note'));
    rankInfo.append(st);
  }
  rank.append(rankInfo);
  if (rankBasis) rank.append(E('p', gsInfo(rankBasis), 'gs-note'));
  if (sc.buyer_count_sources?.length) rank.append(recordsBlock(sc.buyer_count_sources, 'Inspect cohort source'));
  if (!n && request.pilot && (sc.reported_cohort || result.reported_cohort || sc.buyer_count_sources?.length)) {
    const historical = sc.reported_cohort || result.reported_cohort;
    if (historical) {
      rank.append(
        E(
          'p',
          'Historical report: ' +
            gsStr(historical.value) +
            ' unnamed labs · ' +
            gsStr(historical.reported_at, 'source period not established') +
            '. ' +
            gsInfo(historical.qualification),
          'gs-note',
        ),
        recordsBlock(historical.source_ids, 'Inspect historical cohort source'),
      );
    }
    rank.append(
      gsBtn('Review historical cohort assumption', () => {
        const box = rank.closest('.gs-panel');
        const f = box?.querySelector('.gs-form details'),
          cb = box?.querySelector('.gs-cohort-review input');
        if (f) f.open = true;
        if (cb) cb.focus();
      }),
    );
  }
  if (!n)
    rank.append(
      E(
        'p',
        'No defensible closed buyer population. Enter a hypothetical count to explore normalized rank bounds; there is no inferred client list.',
        'gs-feedback',
      ),
    );
  const rows = gsArr(al.rows),
    cols = gsArr(al.columns),
    cells = gsArr(al.cells);
  if (rows.length || cols.length) {
    const fig = gsBox('gs-scroll'),
      table = E('table', null, 'gs-table'),
      thead = E('thead'),
      hr = E('tr'),
      heads = [
        ['', 'Anonymous buyer'],
        ['', 'Total'],
        ...cols.map((c) => [c.sector, c.label || GS_SECTORS[c.sector] || gsHuman(c.sector)]),
      ];
    for (const [, v] of heads) {
      const h = E('th', v);
      h.scope = 'col';
      hr.append(h);
    }
    thead.append(hr);
    table.append(thead);
    const body = E('tbody');
    for (const r of rows) {
      const tr = E('tr'),
        h = E('th', r.label || r.buyer || 'Unattributed buyer');
      h.scope = 'row';
      tr.append(h, E('td', gsBounds(r.bounds, unit)));
      for (const col of cols) {
        const value = cells.find((c) => c.buyer === r.buyer && c.sector === col.sector);
        const td = E('td'),
          out = gsBounds(value?.bounds, unit);
        const detail = gsDetails(
          out,
          E(
            'p',
            (value?.reason ||
              value?.note ||
              'Projected feasible cell range subject to this scenario’s row and sector constraints. Allocation is not observed spending.') +
              ' Limits shown independently.',
            'gs-note',
          ),
        );
        td.append(detail);
        tr.append(td);
      }
      body.append(tr);
    }
    if (cols.length) {
      const tr = E('tr'),
        h = E('th', 'Sector totals');
      h.scope = 'row';
      tr.append(h, E('td', gsFmt(sc.lab_pool, unit)));
      for (const c of cols) tr.append(E('td', gsBounds(c.bounds, unit)));
      body.append(tr);
    }
    table.append(body);
    fig.tabIndex = 0;
    fig.setAttribute('aria-label', 'Buyer by sector scenario matrix: scroll horizontally or open a cell');
    fig.append(table);
    rank.append(
      gsDetails(
        'Explore buyer × sector ranges',
        fig,
        E('p', gsInfo(al.warning) || 'Row and column projections need not occur at the same time.', 'gs-note'),
      ),
    );
  }
  charts.append(rank);
  if (n && gsNumber(sc.lab_pool) !== null) {
    const rankPanel = gsBox('gs-rank-intervals');
    for (let k = 1; k <= n; k++) {
      const lo = k === 1 ? Number(sc.lab_pool) / n : 0,
        hi = Number(sc.lab_pool) / k;
      rankPanel.append(
        E(
          'p',
          'Rank ' +
            k +
            ': ' +
            gsBounds([lo, hi], unit) +
            ' · ' +
            (k === 1 ? (100 / n).toFixed(1) : '0') +
            '–' +
            (100 / k).toFixed(1) +
            '% of the hypothetical closed cohort.',
        ),
      );
    }
    rank.append(
      gsDetails(
        'Inspect all anonymous rank envelopes',
        E(
          'p',
          'These broad order-only envelopes precede any narrower buyer-share assumptions. For rank k the ceiling is pool ÷ k; only the largest has a positive floor (pool ÷ N). A zero floor is not an observed zero. The envelopes overlap and are not additive.',
          'gs-note',
        ),
        rankPanel,
      ),
    );
  }
  const breakdown = gsSection(
    'Sector allocation',
    'Only explicitly allocated shares become sector amounts. Unassigned or overlapping scope stays unattributed.',
  );
  const sa = gsArr(al.sector_assignments);
  if (sa.length) {
    const t = E('table', null, 'gs-table');
    const hd = E('thead'),
      thr = E('tr');
    for (const x of ['Sector', 'Assumed share', 'Scenario allocation']) {
      const th = E('th', x);
      th.scope = 'col';
      thr.append(th);
    }
    hd.append(thr);
    t.append(hd);
    const tb = E('tbody');
    for (const row of sa) {
      const tr = E('tr'),
        th = E('th', row.label || GS_SECTORS[row.sector] || gsHuman(row.sector));
      th.scope = 'row';
      tr.append(
        th,
        E(
          'td',
          row.status === 'no_named_share_assumed'
            ? 'Unspecified'
            : row.share_pct == null
              ? 'Unspecified'
              : row.share_pct + '%',
        ),
        E('td', row.status === 'no_named_share_assumed' ? 'Not allocated' : gsFmt(row.amount, unit)),
      );
      tb.append(tr);
    }
    t.append(tb);
    breakdown.append(t);
  } else
    breakdown.append(E('p', 'No sector allocation supplied. This is not evidence of zero sector activity.', 'gs-note'));
  charts.append(breakdown);
  const equal = gsSection(
    'Illustrative sector ranges',
    'Alternative only. Sector presence does not establish a revenue mix. This comparison gives equal weight to the eligible categories plus an unattributed bucket, and varies the share of the company pool between 25% and 75%. It does not alter the factual assessment or applied allocation.',
  );
  const secEvidence = gsArr(result.sectors),
    pl = Object.keys(GS_SECTORS).filter((x) => x !== 'unattributed');
  const eligible = request.pilot
    ? [
        ...new Set(
          secEvidence
            .filter((e) => ['offering', 'public_benchmark', 'documented'].includes(e.status))
            .map((e) => (e.id === 'engineering_cad_cam' ? 'engineering' : e.id))
            .filter((k) => pl.includes(k)),
        ),
      ]
    : pl;
  const keys = [...eligible, 'unattributed'],
    sliceBps = Math.floor(10000 / keys.length),
    left = 10000 - sliceBps * keys.length,
    template = Object.fromEntries(keys.map((k, i) => [k, (sliceBps + (i < left ? 1 : 0)) / 100]));
  const sr = gsArr(sc.sensitivity),
    low = gsNumber(sr.find((x) => Number(x.share_pct) === 25)?.lab_pool),
    high = gsNumber(sr.find((x) => Number(x.share_pct) === 75)?.lab_pool);
  const tt = E('table', null, 'gs-table'),
    eh = E('thead'),
    er = E('tr');
  for (const label of ['Illustrative bucket', 'Assumed mix', '25–75% pool scenarios']) {
    const th = E('th', label);
    th.scope = 'col';
    er.append(th);
  }
  eh.append(er);
  tt.append(eh);
  const eb = E('tbody');
  for (const key of keys) {
    const er = E('tr'),
      th = E('th', sc.labels?.[key] || GS_SECTORS[key]);
    th.scope = 'row';
    er.append(
      th,
      E('td', template[key] + '%'),
      E(
        'td',
        low === null || high === null
          ? 'No numeric base supplied'
          : gsBounds([(low * template[key]) / 100, (high * template[key]) / 100], unit),
      ),
    );
    eb.append(er);
  }
  tt.append(eb);
  equal.append(
    tt,
    E(
      'p',
      request.pilot
        ? 'Only documented offerings or public benchmarks are included; recruiting, input sourcing and undemonstrated categories receive no assumed share here. Nothing in the source establishes these weights.'
        : 'These are planning categories, not observed sectors. Rename or redistribute them for your topic.',
      'gs-note',
    ),
  );
  if (keys.length > 1) equal.append(gsBtn('Apply illustrative sector mix', () => setSectorMix(template)));
  charts.insertBefore(equal, breakdown);
  const rels = gsArr(result.relationships),
    sex = gsArr(result.sectors);
  if (rels.length || sex.length) {
    const observed = gsSection(
      'What is known about buyers and sectors',
      'These records describe what the sources establish. A benchmark, data supply partnership or evaluation role is not a disclosed recurring buyer fee.',
    );
    for (const [label, items] of [
      ['Counterparty evidence', rels],
      ['Sector evidence', sex],
    ]) {
      if (!items.length) continue;
      const ls = gsBox('gs-source-list');
      for (const x of items) {
        const line = gsBox('gs-record');
        line.append(
          E('strong', x.counterparty || x.name || x.label || x.id || 'Unidentified'),
          E('p', gsHuman(x.status) + ' · ' + (x.as_of_period || 'See dated source')),
        );
        if (x.scope || x.summary) line.append(E('p', gsInfo(x.scope || x.summary)));
        line.append(
          E(
            'p',
            gsInfo(x.missing_reason || x.gap || x.limitations) || 'No matched buyer-side monetary evidence.',
            'gs-note',
          ),
        );
        if (x.limitations && x.missing_reason) line.append(E('p', gsInfo(x.limitations), 'gs-note'));
        line.append(recordsBlock(x.source_ids));
        ls.append(line);
      }
      observed.append(gsDetails(label + ' (' + items.length + ')', ls));
    }
    charts.append(observed);
  }
  const comp = gsArr(result.comparables);
  if (comp.length) {
    const high = gsSection(
      'Comparable deal scenarios',
      'An observed reference for a market is not a disclosed vendor deal. The amount below depends on the chosen volume, unit and rights.',
    );
    for (const c of comp) {
      const b = gsBox('gs-comparable');
      b.append(E('strong', c.label || c.id));
      if (c.can_scale && c.selected) {
        b.append(
          E('p', gsBounds([c.scenario_low, c.scenario_high], 'USD') + ' · illustrative scenario'),
          E(
            'p',
            'Input reference: ' +
              gsBounds([c.low, c.high], 'USD') +
              ' / ' +
              gsHuman(c.unit) +
              ' × ' +
              (c.volume ?? 'unspecified') +
              ' volume.',
            'gs-note',
          ),
        );
      } else
        b.append(E('p', 'Reference only · ' + (c.reason || c.period || 'Not applied to this estimate.'), 'gs-note'));
      b.append(
        E('p', c.caveat || c.limitations || 'Do not annualize a deal of unknown term.', 'gs-note'),
        recordsBlock(c.source_ids),
      );
      if (c.selected && c.can_scale) high.append(b);
      else high.append(gsDetails(c.label || c.id, b));
    }
    charts.append(high);
  }
  if (!request.pilot && (result.generic_field || result.unit_model)) {
    const custom = gsSection(
      'Custom model outputs',
      'These readouts keep their own units. They do not become buyer contract evidence.',
    );
    for (const obj of [result.generic_field, result.unit_model].filter(Boolean)) {
      const val = obj.range || obj.bounds || [obj.low, obj.high];
      custom.append(
        E('strong', obj.label || 'Unit price × volume'),
        E('p', gsBounds(val, obj.result_unit || obj.unit || 'stated units')),
        E('p', gsInfo(obj.reason || obj.caveat || obj.formula) || 'Conditional user-entered model.', 'gs-note'),
      );
    }
    charts.append(custom);
  }
  const trail = gsSection(
    'Evidence and limits',
    'These are provenance records, not an endorsement of each claim. A team post or social lead does not prove payment.',
  );
  const gaps = gsArr(result.gaps);
  if (gaps.length) {
    const ul = E('ul');
    for (const v of gaps) ul.append(E('li', gsInfo(v)));
    trail.append(gsDetails('Why values are unconfirmed (' + gaps.length + ')', ul));
  }
  for (const r of records) {
    const url = gsSafe(r.url),
      line = gsBox('gs-record');
    line.append(
      E('strong', r.title || r.id || 'Source'),
      E(
        'p',
        [r.id, r.publisher, r.observed_at || r.published_at || r.as_of, r.access].filter(Boolean).join(' · '),
        'gs-note',
      ),
    );
    if (r.observation || r.excerpt) line.append(E('p', r.observation || r.excerpt));
    if (url) line.append(safeLink(url, 'Open original · ' + new URL(url).hostname));
    trail.append(gsDetails(r.id + ' · ' + (r.title || 'Inspect source'), line));
  }
  if (!records.length && !gaps.length)
    trail.append(
      E(
        'p',
        'No scope-matched source for this generic scenario. Sources and claims remain in the strict report.',
        'gs-note',
      ),
    );
  charts.append(trail);
}
