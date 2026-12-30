/* Print-only DeepDive sidecar. No fetch, storage, mutation of report records, or UI providers. */
(() => {
  'use strict';
  const states = new Map();
  const text = (v) => (v == null ? '' : typeof v === 'string' || typeof v === 'number' ? String(v) : '');
  const list = (v) => (Array.isArray(v) ? v : []);
  const el = (tag, value = '', cl = '') => {
    const n = document.createElement(tag);
    if (cl) n.className = cl;
    if (value !== null && value !== '') n.textContent = String(value);
    return n;
  };
  const numeric = (v) => typeof v === 'number' && Number.isFinite(v);
  const format = (v) =>
    numeric(v) ? new Intl.NumberFormat('en-US', { maximumFractionDigits: 8 }).format(v) : 'Not specified';
  const amount = (v, u) =>
    numeric(v) ? (u === 'USD' ? '$' + format(v) : format(v) + (u ? ' ' + text(u) : '')) : 'Not identified';
  const bounds = (r, u) =>
    !Array.isArray(r) || r.length !== 2 || !r.some(numeric)
      ? 'Not identified'
      : r[0] == null
        ? 'At most ' + amount(r[1], u)
        : r[1] == null
          ? 'At least ' + amount(r[0], u)
          : r[0] === r[1]
            ? amount(r[0], u)
            : amount(r[0], u) + ' to ' + amount(r[1], u);
  const when = () => new Date().toISOString().replace('T', ' ').slice(0, 19) + ' UTC';
  const stable = (x) =>
    JSON.stringify(x, (_, o) =>
      o && typeof o === 'object' && !Array.isArray(o)
        ? Object.fromEntries(
            Object.keys(o)
              .sort()
              .map((k) => [k, o[k]]),
          )
        : o,
    );
  function validUrl(x) {
    try {
      const u = new URL(x);
      return u.protocol === 'https:' && !u.username && !u.password ? u.href : null;
    } catch {
      return null;
    }
  }
  function group(root, heading) {
    const s = el('section', '', 'gs-p-section');
    s.append(el('h3', heading));
    root.append(s);
    return s;
  }
  function table(parent, head, rows) {
    if (!rows.length) return;
    const t = el('table'),
      h = el('thead'),
      hr = el('tr');
    for (const x of head) {
      const a = el('th', x);
      a.scope = 'col';
      hr.append(a);
    }
    h.append(hr);
    t.append(h);
    const b = el('tbody');
    for (const row of rows) {
      const tr = el('tr');
      row.forEach((v, i) => {
        const td = el(i === 0 ? 'th' : 'td', v);
        if (i === 0) td.scope = 'row';
        tr.append(td);
      });
      b.append(tr);
    }
    t.append(b);
    parent.append(t);
  }
  function bullets(parent, items) {
    if (!items.length) return;
    const ul = el('ul');
    for (const z of items) if (text(z).trim()) ul.append(el('li', z));
    if (ul.childElementCount) parent.append(ul);
  }
  function para(parent, z, cl) {
    if (text(z).trim()) parent.append(el('p', z, cl || ''));
  }
  function sheet(root, subject) {
    const s = el('div', '', 'gs-p-sheet');
    s.append(el('div', 'DeepDive  /  Hypothetical planning scenario', 'gs-p-ident'), el('h2', subject));
    root.append(s);
    return s;
  }
  function caution(root, subject, reason) {
    const page = sheet(root, 'Scenario unavailable for this print');
    para(page, text(subject));
    para(page, text(reason) || 'The requested scenario has not been calculated for the current inputs.');
    para(
      page,
      'No prior figures are included. Return to the report, recalculate the scenario, and print again. The strict evidence remains separate.',
      'gs-p-fence',
    );
  }
  function keyMatches(req, res) {
    if (!req || !res?.scenario || !res?.strict) return false;
    return !res.company_id && req.subject === res.subject && req.topic === res.topic;
  }
  function build(root, d, stamp) {
    const r = d.result,
      q = d.request,
      s = r.scenario || {},
      a = r.anchor || {},
      alloc = r.allocation || {},
      strict = r.strict,
      unit = s.unit || 'unspecified units',
      refs = new Set();
    function cite(ids) {
      const arr = list(ids).filter((x) => typeof x === 'string');
      arr.forEach((x) => refs.add(x));
      return arr.length ? ' [' + arr.join(', ') + ']' : '';
    }
    const pg = sheet(root, text(r.subject) || d.subject || 'Current report');
    para(
      pg,
      'Assumption appendix · calculated ' +
        stamp +
        (d.asOf ? ' · report as of ' + text(d.asOf) : ' · report as-of date not supplied'),
      'gs-p-time',
    );
    para(
      pg,
      'This appendix models a possible outcome. It is not a signed commitment, payment receipt, prediction or revision to the strict report.',
      'gs-p-fence',
    );
    const strictC = group(pg, 'Evidence boundary');
    const acv = strict.annual_buyer_acv_usd;
    para(
      strictC,
      'Annual buyer commitment: ' +
        (Array.isArray(acv) ? bounds(acv, 'USD') : amount(acv, 'USD')) +
        '. ' +
        text(strict.reason) +
        cite(list(strict.accepted).flatMap((x) => list(x.source_ids))),
    );
    if (a.original_amount != null) {
      para(
        strictC,
        (s.basis_code === 'user_budget' ? 'Context only (not the applied budget): ' : 'Scale reference: ') +
          amount(a.original_amount, a.original_unit) +
          ' · ' +
          text(a.label) +
          cite(a.source_ids) +
          '.',
      );
      para(strictC, 'Reference period: ' + text(a.period) + '. ' + text(a.limitations));
    }
    const mapped = list(r.mapping?.candidates),
      applied = r.mapping?.applied || {},
      selectedScale = mapped.find((c) => c.id === applied.scale_id),
      selectedCohort = mapped.find((c) => c.id === applied.cohort_id),
      historical = s.reported_cohort || {};
    if (selectedScale || a.mapping_kind) {
      const original = a.original_range || [selectedScale?.low, selectedScale?.high],
        reportedUnit = a.original_unit || selectedScale?.unit;
      if (selectedScale?.recorded_at)
        para(
          strictC,
          'Recording date: ' +
            text(selectedScale.recorded_at) +
            cite(selectedScale.date_source_ids) +
            '. ' +
            (selectedScale.measure_at
              ? 'Measured period reference: ' + text(selectedScale.measure_at) + '.'
              : 'The exact underlying accounting month is not established.') +
            (selectedScale.published_at ? ' Published ' + text(selectedScale.published_at) + '.' : ''),
        );
      if (selectedScale?.locator) para(strictC, 'Source locator: ' + text(selectedScale.locator) + '.');

      if (original.length === 2 && original.every(numeric) && original[0] !== original[1])
        para(
          strictC,
          'Reported input range: ' +
            bounds(original, reportedUnit) +
            '. Selected endpoint: ' +
            text(a.endpoint || q.mapping_selection?.endpoint || 'reviewed value') +
            '. This choice is conditional, not a revised observation.',
        );
      if (a.source_scope || selectedScale?.scope)
        para(
          strictC,
          'Source scope: ' +
            text(a.source_scope || selectedScale.scope).replace(/[.]+$/, '') +
            '.' +
            (s.scope_kind === 'product_line' ? ' Product-line only: not additive to the company total.' : ''),
        );
    }
    const cp = selectedCohort?.period || historical.reported_at,
      cRefs = selectedCohort?.source_ids || historical.source_ids;
    if (cp) {
      const cv = selectedCohort?.low ?? historical.value;
      para(
        strictC,
        'Historical buyer group reference: ' +
          (cv != null ? format(cv) + ' unnamed counterparties; ' : '') +
          'statement period ' +
          text(cp) +
          cite(cRefs) +
          '. ' +
          (s.buyer_count == null
            ? 'Not applied as a same-period buyer denominator.'
            : 'Source period is distinct from the scale period; the input is not a record of payments.'),
      );
    }
    const g = group(pg, 'Applied assumptions');
    para(g, s.basis);
    para(
      g,
      'Planning period: ' +
        format(s.months) +
        ' months · Unit: ' +
        unit +
        ' · Target share: ' +
        format(s.share_pct) +
        '%.',
    );
    if (s.buyer_count != null)
      para(
        g,
        'Anonymous buyer group: ' +
          format(s.buyer_count) +
          ' · ' +
          text(s.buyer_count_basis) +
          cite(s.buyer_count_sources) +
          '. No named customer split is established.',
      );
    bullets(g, list(s.assumptions));
    if (q.mapping_selection?.align_periods === true || q.settings?.align_periods === true)
      para(
        g,
        'Explicit timing assumption: the operator aligned the buyer group and monetary reference despite different source periods. That alignment is not an observed historical fact.',
      );
    const totals = group(pg, 'Scenario amounts');
    if (s.scope_kind === 'product_line')
      para(
        totals,
        'Product-line scope only. This is a subset, not the company total; do not add it to company-wide scale.',
      );
    table(
      totals,
      ['Quantity', 'Conditional amount'],
      [
        [
          s.scope_kind === 'product_line' ? 'Product-line planning pool' : 'Planning pool',
          amount(s.scope_pool ?? s.company_pool, unit),
        ],
        ['Target segment', amount(s.lab_pool, unit)],
        ...(s.buyer_count == null
          ? []
          : [
              ['Mean, if this buyer group exhausts the segment', amount(s.average_if_n, unit)],
              ['Largest anonymous buyer range', bounds([s.largest_low, s.largest_high], unit)],
            ]),
      ],
    );
    const customs = [r.generic_field, r.unit_model].filter((x) => Array.isArray(x?.range));
    if (customs.length) {
      const c = group(pg, 'Custom field and unit calculations');
      for (const m of customs) {
        para(
          c,
          (text(m.label) || 'User-entered case') +
            ': ' +
            bounds(m.range, m.result_unit || m.unit) +
            cite(m.source_ids) +
            '.',
          'gs-p-result',
        );
        if (m.volume != null)
          para(
            c,
            'Calculation: ' +
              bounds([m.rate_low, m.rate_high], m.result_unit || '') +
              ' per ' +
              text(m.volume_unit) +
              ' × ' +
              format(m.volume) +
              ' ' +
              text(m.volume_unit) +
              '.',
          );
        para(c, m.reason);
      }
    }
    const land = typeof scenarioTerrain === 'function' ? scenarioTerrain(r) : null;
    if (land) {
      const page = el('div', '', 'gs-p-sheet');
      page.append(el('div', 'DeepDive  /  Hypothetical planning scenario', 'gs-p-ident'), land);
      root.append(page);
    }
    const p2 = el('div', '', 'gs-p-sheet');
    p2.append(
      el('div', 'DeepDive  /  Hypothetical planning scenario', 'gs-p-ident'),
      el('h2', 'Sensitivity and allocation'),
    );
    root.append(p2);
    para(
      p2,
      text(r.subject) +
        ' · ' +
        unit +
        ' · ' +
        format(s.months) +
        '-month planning period. Each row below is an alternative, not an observed outcome.',
      'gs-p-time',
    );
    const sens = group(p2, 'Change only the assumed target share');
    table(
      sens,
      ['Share assumption', 'Target segment', 'Largest anonymous buyer'],
      list(s.sensitivity).map((x) => [
        format(x.share_pct) + '%',
        amount(x.lab_pool, unit),
        bounds([x.largest_low, x.largest_high], unit),
      ]),
    );
    const al = group(p2, 'Allocation of the selected scenario');
    para(
      al,
      'Only explicitly assigned shares are attributed. An unspecified amount is not evidence of zero activity. Unallocated is counted once.',
    );
    table(
      al,
      ['Accounting bucket', 'Share', 'Scenario amount'],
      list(alloc.sector_assignments).map((x) => [
        text(x.label) || text(x.sector),
        x.status === 'no_named_share_assumed'
          ? 'Not assigned'
          : numeric(x.share_pct)
            ? format(x.share_pct) + '%'
            : 'Not specified',
        x.status === 'no_named_share_assumed' ? 'Not assigned' : amount(x.amount, unit),
      ]),
    );
    para(al, 'Unattributed sector residual: ' + amount(alloc.unattributed, unit) + '. ' + text(alloc.warning));
    const bs = Object.entries(q.settings?.buyer_shares || {});
    if (bs.length) {
      table(
        al,
        ['Hypothetical buyer slot', 'Entered share'],
        bs.map(([k, v]) => [k, format(v) + '%']),
      );
      para(al, 'Unassigned buyer residual: ' + amount(alloc.unassigned_buyer, unit) + '.');
    }
    const comps = list(r.comparables).filter((x) => x.selected && x.can_scale);
    for (const c of comps) {
      const e = group(p2, text(c.label) || 'Procurement comparable');
      para(
        e,
        bounds([c.low, c.high], 'USD') +
          ' per ' +
          text(c.unit) +
          ' × ' +
          format(c.volume) +
          ' → ' +
          bounds([c.scenario_low, c.scenario_high], 'USD') +
          cite(c.source_ids) +
          '.',
      );
      para(e, c.caveat || c.limitations || c.reason);
    }
    const csrc = [r.generic_field, r.unit_model].flatMap((x) => list(x?.source_ids));
    cite(csrc);
    const reg = new Map(list(r.records).map((x) => [x.id, x]));
    if (refs.size) {
      const sp = el('div', '', 'gs-p-sheet');
      sp.append(
        el('div', 'DeepDive  /  Hypothetical planning scenario', 'gs-p-ident'),
        el('h2', 'Sources behind this scenario'),
      );
      root.append(sp);
      para(
        sp,
        text(r.subject) +
          ' · Document dates and access labels apply to these sources, not to assumed commercial values. A linked source does not validate a hypothetical allocation.',
        'gs-p-time',
      );
      for (const id of refs) {
        const a = reg.get(id),
          n = el('section', '', 'gs-p-citation');
        n.append(el('h3', '[' + id + '] ' + (text(a?.title) || 'Source outside this selection')));
        if (a) {
          para(
            n,
            [
              text(a.publisher),
              a.access ? 'Access: ' + text(a.access) : '',
              a.published_at ? 'Published: ' + text(a.published_at) : '',
              a.observed_at ? 'Observed: ' + text(a.observed_at) : '',
              a.locator ? text(a.locator) : '',
            ]
              .filter(Boolean)
              .join(' · '),
            'gs-p-time',
          );
          const href = validUrl(a.url);
          if (href) {
            const link = el('a', href);
            link.href = href;
            n.append(link);
          }
        }
        sp.append(n);
      }
    } else {
      para(
        p2,
        'No external receipt was linked to the selected planning assumptions. Do not treat the scenario as sourced actuals.',
        'gs-p-fence',
      );
    }
  }
  function place(shell, st) {
    if (!shell.isConnected) return;
    const host = shell.closest('#report-body') || shell.parentElement;
    if (host && st.node !== host.lastElementChild) host.append(st.node);
  }
  function set(shell, d) {
    if (!shell || !d || !shell.matches?.('.gs-shell')) return;
    let st = states.get(shell);
    const ph = d.phase;
    if (ph === 'off') {
      if (st) st.node.remove();
      states.delete(shell);
      return;
    }
    if (!st) {
      st = { node: el('article', '', 'gs-print-document'), generation: null, key: null };
      st.node.setAttribute('aria-label', 'Planning scenario print appendix');
      states.set(shell, st);
    }
    // Drop old data at the very start of a new calculation, invalidation or failed result.
    if (
      ph === 'ready' &&
      (!Number.isSafeInteger(d.generation) ||
        d.generation !== st.generation ||
        !st.key ||
        st.key !== stable(d.request) ||
        !keyMatches(d.request, d.result))
    ) {
      // An older response must never replace a newer matching appendix, nor revive an invalidated one.
      if (!st.node.childElementCount) caution(st.node, d.subject, 'No matching completed calculation.');
      place(shell, st);
      return;
    }
    st.node.replaceChildren();
    st.node.dataset.phase = ph;
    if (ph === 'ready') {
      build(st.node, d, when());
    } else {
      st.generation = ph === 'pending' && Number.isSafeInteger(d.generation) ? d.generation : null;
      st.key = ph === 'pending' && d.request ? stable(d.request) : null;
      const messages = {
        pending: 'The selected scenario is still calculating.',
        dirty: 'The assumptions have changed since the last calculation.',
        invalid: 'The inputs are invalid or incomplete.',
        error: 'The scenario calculation did not complete.',
      };
      caution(st.node, d.subject || d.topic, typeof d.reason === 'string' ? d.reason : messages[ph]);
    }
    place(shell, st);
    queueMicrotask(() => {
      if (states.get(shell) === st) place(shell, st);
    });
  }
  function audit() {
    for (const [shell, st] of states) {
      if (!shell.isConnected) {
        st.node.remove();
        states.delete(shell);
        continue;
      }
      if (!shell.querySelector('input[role="switch"]')?.checked) {
        st.node.remove();
        states.delete(shell);
        continue;
      }
      place(shell, st);
    }
  }
  function nativeSnapshot(split = false) {
    audit();
    const v = document.querySelector('.view:not([hidden])');
    if (!v) throw Error('Open a report before saving a PDF.');
    const d = document.implementation.createHTMLDocument('DeepDive report'),
      main = d.createElement('main'),
      section = d.createElement('section');
    section.id = v.id;
    main.append(section);
    d.body.append(main);
    // This is a static copy of the displayed report, not a copy of the whole app or app state.
    window.dispatchEvent(new Event('beforeprint'));
    try {
      if (v.id === 'report' && v.querySelector('#report-body'))
        section.append(d.importNode(v.querySelector('#report-body'), true));
      else if (v.id === 'method' && v.querySelector('.intel-report')) {
        const holder = d.createElement('div');
        holder.className = 'intel';
        section.append(holder);
        holder.append(d.importNode(v.querySelector('.intel-report'), true));
        const appendices = [...v.querySelectorAll('.gs-print-document')];
        for (const a of appendices) holder.append(d.importNode(a, true));
      } else throw Error('Open a report or an intelligence dashboard before saving.');
    } finally {
      window.dispatchEvent(new Event('afterprint'));
    }
    if (d.body.getElementsByTagName('*').length > 25000)
      throw Error('The report exceeds the native PDF element limit.');
    for (const n of d.body.querySelectorAll(
      'script,style,link,meta,iframe,frame,object,embed,canvas,form,input,textarea,select,button:not(.intel-citation),video,audio,source,img,svg foreignObject,.private-review-notes,.report-nav,.report-actions,.intel-control,.intel-top,.intel-filter,.gs-shell,.workspace-tabs,[hidden]',
    ))
      n.remove();
    for (const n of d.body.querySelectorAll('*')) {
      if (n.tagName === 'BUTTON' && n.classList.contains('intel-citation')) {
        const b = d.createElement('span');
        b.className = 'fw-native-citation';
        b.textContent = n.textContent;
        n.replaceWith(b);
        continue;
      }
      for (const a of [...n.attributes]) {
        const k = a.name.toLowerCase();
        if (
          k.startsWith('on') ||
          k === 'src' ||
          k === 'srcset' ||
          k === 'formaction' ||
          k === 'action' ||
          (k === 'style' && /url\s*\(/i.test(a.value)) ||
          (k.endsWith('href') && !(n.tagName === 'A' && (/^#[a-z0-9_-]+$/i.test(a.value) || validUrl(a.value))))
        )
          n.removeAttribute(a.name);
      }
    }
    for (const f of d.body.querySelectorAll('details')) f.open = true;
    const css = [];
    for (const ss of document.styleSheets) {
      try {
        for (const rule of ss.cssRules) css.push(rule.cssText);
      } catch {
        /* do not import cross-origin CSS */
      }
    }
    // The page's policy blocks a style element made here, so the styles go into the saved text, not the document.
    const styles =
      css.join('\n') +
      '\n@media print {.fw-native-citation{font:8pt monospace;display:inline;padding:1pt 3pt;margin-right:3pt;border:1px solid #d3c8b0}.gs-print-document{display:block!important} html,body{height:auto!important;min-height:0!important} main{display:block!important}}';
    d.head.append(d.createComment('styles'));
    const csp = d.createElement('meta');
    csp.httpEquiv = 'Content-Security-Policy';
    csp.content =
      "default-src 'none'; script-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src 'none'; connect-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'";
    d.head.prepend(csp);
    const serialize = (doc, css = styles) =>
      '<!doctype html>' + doc.documentElement.outerHTML.replace('<!--styles-->', () => '<style>' + css + '</style>');
    if (!split) {
      const output = serialize(d);
      if (new TextEncoder().encode(output).byteLength > 2400000)
        throw Error('Report exceeds the safe PDF snapshot limit.');
      return output;
    }
    const sheets = [...d.querySelectorAll('.gs-print-document .gs-p-sheet')].map((n) => n.cloneNode(true));
    d.querySelectorAll('.gs-print-document').forEach((n) => n.remove());
    const parts = [serialize(d)];
    for (const sh of sheets) {
      const fresh = document.implementation.createHTMLDocument('DeepDive planning appendix');
      fresh.head.replaceChildren(...[...d.head.childNodes].map((n) => fresh.importNode(n, true)));
      const extra =
        '@media print{.gs-print-document{break-before:auto!important;page-break-before:auto!important;display:block!important}.gs-p-ident{break-after:avoid;page-break-after:avoid}}';
      const main = fresh.createElement('main'),
        area = fresh.createElement('article');
      area.className = 'gs-print-document';
      area.append(fresh.importNode(sh, true));
      main.append(area);
      fresh.body.append(main);
      parts.push(serialize(fresh, styles + '\n' + extra));
    }
    if (parts.length > 6 || parts.reduce((n, x) => n + new TextEncoder().encode(x).byteLength, 0) > 2400000)
      throw Error('Report exceeds the safe PDF snapshot limit.');
    return parts;
  }
  window.DeepDiveGuesstimatePrint = Object.freeze({ set, nativeSnapshot });
  window.addEventListener('beforeprint', audit);
  new MutationObserver(() => {
    for (const [shell, st] of states) {
      if (!shell.isConnected) {
        st.node.remove();
        states.delete(shell);
      }
    }
  }).observe(document.documentElement, { subtree: true, childList: true });
})();
