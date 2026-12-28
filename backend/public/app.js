'use strict';
const $ = (s) => document.querySelector(s);
let token,
  current,
  timer,
  reportData,
  example = false,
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
  document.querySelectorAll('.nav').forEach((n) => n.classList.toggle('active', n.dataset.view === name));
  window.scrollTo(0, 0);
  if (name === 'history') historyList();
  if (name === 'new') {
    homeReports();
    if (typeof refreshChangeHome === 'function') refreshChangeHome();
  }
  if (name === 'method' && typeof workspaceLoad === 'function') workspaceLoad();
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
  if (!r.ok) throw Error(data.error || 'Request failed');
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
$('#sample').onclick = async () => {
  try {
    render(await api('/api/example'), null, true);
  } catch (e) {
    $('#form-message').textContent = e.message;
  }
};
let ddBrief = [];
function ddRenderBrief() {
  const root = $('#dd-messages');
  root.replaceChildren();
  ddBrief.forEach((m, i) => {
    const row = E('div', null, 'dd-bubble');
    row.append(
      E('p', m),
      buttonDd('Remove', () => {
        ddBrief.splice(i, 1);
        ddRenderBrief();
        $('#usage').checked = false;
      }),
    );
    root.append(row);
  });
  if (ddBrief.length) root.append(E('p', 'Added to the next research request.', 'meta'));
  $('#dd-char').textContent =
    ddBrief.join('\n').length +
    ($('#dd-message').value ? $('#dd-message').value.length + 1 : 0) +
    ' / 5,000 characters';
}
function buttonDd(t, fn) {
  const b = E('button', t, 'sample');
  b.type = 'button';
  b.onclick = fn;
  return b;
}
$('#dd-add').onclick = () => {
  const m = $('#dd-message').value.trim();
  if (!m) return;
  if ([...ddBrief, m].join('\n').length > 5000) {
    $('#form-message').textContent = 'Your combined brief must be under 5,000 characters.';
    return;
  }
  ddBrief.push(m);
  $('#dd-message').value = '';
  $('#usage').checked = false;
  ddRenderBrief();
};
$('#dd-message').oninput = () => {
  $('#usage').checked = false;
  ddRenderBrief();
};
['dd-grok', 'dd-search', 'dd-free', 'dd-fallback', 'company', 'website', 'market', 'pipeline'].forEach((id) =>
  $('#' + id).addEventListener('input', () => {
    $('#usage').checked = false;
  }),
);
$('#research').onsubmit = async (e) => {
  e.preventDefault();
  $('#form-message').textContent = '';
  const b = e.submitter;
  b.disabled = true;
  try {
    const brief = [...ddBrief, $('#dd-message').value.trim()].filter(Boolean).join('\n');
    if (brief.length > 5000) throw Error('Combined brief must be under 5,000 characters.');
    const j = await api('/api/runs', {
      kind: $('#pipeline').value,
      provider: 'deepdive',
      company: $('#company').value,
      website: $('#website').value,
      market: $('#market').value,
      research_brief: brief,
      consent: $('#usage').checked,
      grok_model: $('#dd-grok').value,
      grok_cap: Number($('#research-request-cap').value),
      search_cap: Number($('#dd-search').value),
      free_cap: Number($('#dd-free').value),
      allow_fallback: $('#dd-fallback').checked,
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
async function showJob(j) {
  if (current && current.id !== j.id) return;
  current = j;
  fwRunProgress(j);
  $('.working').dataset.state = j.state;
  $('#job-name').textContent = j.company;
  $('#job-stage').textContent = j.stage;
  $('#job-detail').textContent = j.detail || '';
  $('#job-model').textContent = j.model
    ? j.model +
      ' · ' +
      (j.effort === 'low' ? 'Light' : j.effort || 'Ultra') +
      ' · ' +
      (j.searches || 0) +
      ' search operations reported'
    : 'Preparing';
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
          else render(d, j.id, false);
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
function jobRow(j) {
  const btn = E('button', j.state === 'ready' ? 'View report' : 'View status', 'secondary');
  btn.onclick = () => openJob(j);
  const label =
    j.state === 'ready'
      ? j.report_status === 'partial'
        ? 'Partial evidence · Report ready'
        : 'Report ready'
      : j.stage;
  return append(
    E('div', null, 'list-row'),
    append(
      E('div'),
      E('h3', j.company),
      E(
        'p',
        label +
          ' · ' +
          (j.source === 'dot-research' ? 'Dot research · ' : '') +
          new Date(j.created).toLocaleDateString(),
      ),
    ),
    btn,
  );
}
async function homeReports() {
  const box = $('#home-reports'),
    bars = $('#library-bars');
  if (!box || !bars) return;
  try {
    const all = (await api('/api/runs')).filter((j) => j.state === 'ready' && (!j.kind || j.kind === 'competitor'));
    box.replaceChildren();
    bars.replaceChildren();
    $('#library-total').textContent = all.length;
    $('#library-desc').textContent = all.length === 1 ? 'Saved competitor dossier' : 'Saved competitor dossiers';
    for (const j of all.slice(0, 3)) box.append(jobRow(j));
    if (!all.length) {
      box.append(E('p', 'Completed reports will appear here.', 'meta'));
      bars.append(E('p', 'Start a research run to populate this chart.', 'meta'));
      return;
    }
    const recent = all.slice(0, 5);
    const results = await Promise.allSettled(recent.map((j) => api('/api/runs/' + j.id + '/dossier.json')));
    const counts = results.map((r, i) => ({
      job: recent[i],
      value: r.status === 'fulfilled' && Array.isArray(r.value.evidence) ? r.value.evidence.length : null,
    }));
    const max = Math.max(1, ...counts.map((x) => x.value || 0));
    for (const d of counts) {
      const row = E('button', null, 'library-bar');
      row.type = 'button';
      row.onclick = () => openJob(d.job);
      const tag = E('span', d.job.company, 'library-label');
      const graph = svg(186, 23, d.job.company + ': ' + (d.value ?? 'Unknown') + ' evidence records');
      graph.append(rect(0, 8, 172, 10, '#e5e9e4', 3));
      if (d.value !== null) isoBar(graph, 0, 8, (172 * d.value) / max, 10, ['#44765c', '#6d9c7d', '#315e45']);
      row.append(tag, graph, E('strong', d.value ?? '—'));
      bars.append(row);
    }
  } catch (e) {
    box.replaceChildren(E('p', 'Report library unavailable.', 'meta'));
    bars.replaceChildren(E('p', 'Could not load saved reports.', 'meta'));
    $('#library-desc').textContent = 'Report library unavailable';
  }
}
async function historyList() {
  const list = $('#history-list');
  list.replaceChildren();
  try {
    const jobs = await api('/api/runs'),
      input = $('#report-search');
    const draw = () => {
      list.replaceChildren();
      const q = input.value.trim().toLowerCase();
      const found = jobs.filter((j) => j.company.toLowerCase().includes(q));
      $('#report-count').textContent = found.length + ' matching runs';
      for (const j of found) list.append(jobRow(j));
      if (!found.length) list.append(E('p', 'No matching reports.', 'meta'));
    };
    input.oninput = draw;
    draw();
  } catch (e) {
    list.append(E('p', e.message));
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
    role: 'img',
    'aria-label': label,
    preserveAspectRatio: 'xMidYMid meet',
  });
}
function rect(x, y, w, h, fill, rx = 0) {
  return S('rect', { x, y, width: w, height: h, fill, rx });
}
function txt(x, y, t, fill = '#64665f', size = 12, anchor = 'start') {
  return S(
    'text',
    { x, y, fill, 'font-size': size, 'text-anchor': anchor, 'font-family': 'Arial, sans-serif' },
    String(t),
  );
}
function poly(points, fill, stroke = 'none', width = 1) {
  return S('polygon', {
    points: points.map((p) => p.join(',')).join(' '),
    fill,
    stroke,
    'stroke-width': width,
    'stroke-linejoin': 'round',
  });
}
// Length is the front face, scaled directly to measured counts. Extrusion is decorative and constant.
function isoBar(g, x, y, w, h, colors) {
  if (!Number.isFinite(w) || w <= 0) return;
  const dx = Math.min(5, Math.max(1, w * 0.3)),
    dy = Math.min(4, h * 0.45);
  g.append(
    rect(x, y, w, h, colors[0], 1.5),
    poly(
      [
        [x, y],
        [x + dx, y - dy],
        [x + w + dx, y - dy],
        [x + w, y],
      ],
      colors[1],
    ),
    poly(
      [
        [x + w, y],
        [x + w + dx, y - dy],
        [x + w + dx, y + h - dy],
        [x + w, y + h],
      ],
      colors[2],
    ),
  );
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
        196,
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
    const palette = {
      verified: ['#6b9d78', '#477452', '#87b48d'],
      estimated: ['#d2b26f', '#ae8c4d', '#e7cc8d'],
      unknown: ['#d8d9d2', '#bfc2ba', '#e9ebe4'],
    };
    cs.forEach((c, i) => {
      const n = coverCounts(c),
        x = ((i + 0.5) * (w - 20)) / cs.length + 10 - 15,
        stack = [
          ...Array(n.unknown).fill('unknown'),
          ...Array(n.estimated).fill('estimated'),
          ...Array(n.verified).fill('verified'),
        ];
      let y = 149;
      const dx = 12,
        dy = 6,
        bw = 27,
        bh = 13;
      for (const state of stack) {
        const [a, b, t] = palette[state];
        const mark = S('g');
        mark.append(
          poly(
            [
              [x, y - bh],
              [x + bw, y - bh],
              [x + bw, y],
              [x, y],
            ],
            a,
            '#ffffff55',
            0.7,
          ),
          poly(
            [
              [x + bw, y - bh],
              [x + bw + dx, y - bh - dy],
              [x + bw + dx, y - dy],
              [x + bw, y],
            ],
            b,
            '#ffffff55',
            0.7,
          ),
          poly(
            [
              [x, y - bh],
              [x + dx, y - bh - dy],
              [x + bw + dx, y - bh - dy],
              [x + bw, y - bh],
            ],
            t,
            '#ffffff55',
            0.7,
          ),
        );
        svgTitle(mark, c.name + ' — ' + (state === 'verified' ? verifiedLabel([c]) : stateName[state]) + ' fact');
        g.append(mark);
        y -= bh;
      }
      g.append(
        txt(x + bw / 2 + 4, 25, n.verified + n.estimated + '/8', '#343735', 13, 'middle'),
        txt(x + bw / 2 + 4, 170, String(i + 1), '#343735', 12, 'middle'),
      );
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
    f.append(E('p', 'No scored peer in this dossier.', 'viz-note'));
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
      216,
      peer.name + ' relevance: ' + keys.map((k) => k + ' ' + peer.fit[k] + ' out of 2').join(', '),
    );
    [0.25, 0.5, 0.75, 1].forEach((r) =>
      g.append(
        poly(
          keys.map((_, i) => vertex(i, r)),
          'none',
          '#d2d7d0',
          1,
        ),
      ),
    );
    keys.forEach((k, i) => {
      const p = vertex(i, 1);
      g.append(S('line', { x1: cx, y1: cy, x2: p[0], y2: p[1], stroke: '#a5afa5', 'stroke-width': 1 }));
      const q = vertex(i, 1.24);
      g.append(txt(q[0], q[1] + (i === 0 ? 0 : 13), labels[i], '#39463e', 13, 'middle'));
    });
    for (const p of peers) {
      if (p === peer) continue;
      g.append(
        poly(
          keys.map((k, i) => vertex(i, Number(p.fit[k] || 0) / 2)),
          '#859a8b22',
          '#9bad9e',
          1,
        ),
      );
    }
    const points = keys.map((k, i) => vertex(i, Number(peer.fit[k] || 0) / 2));
    g.append(poly(points, '#477b5c46', '#2b6548', 2.5));
    points.forEach((p, i) =>
      g.append(
        svgTitle(
          S('circle', { cx: p[0], cy: p[1], r: 4, fill: '#2b6548' }),
          labels[i] + ': ' + peer.fit[keys[i]] + '/2',
        ),
      ),
    );
    g.append(txt(cx, 203, '0–2 per dimension · selected peer in green', '#5d6a61', 11, 'middle'));
    chart.append(g);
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
  const all = E('option', 'All scoped peers');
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
    b2 = E('button', '3D weeks');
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
  const colors = ['#e0e1d8', '#c0d5b8', '#8eb491', '#5b906f', '#355f49'];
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
      const w = Math.max(290, weeks * 21 + 26),
        h = 184,
        g = svg(w, h, 'Publication day counts for ' + sel.selectedOptions[0].textContent + '. ' + sum + ' recorded.');
      for (let i = 0; i < days; i++) {
        const x = 14 + Math.floor(i / 7) * 21,
          y = 27 + (i % 7) * 19,
          value = n[i],
          mark = rect(x, y, 16, 16, colors[Math.min(4, value)], 4);
        g.append(svgTitle(mark, dates[i] + ': ' + value + ' captured items'));
      }
      for (let i = 0; i < weeks; i += Math.max(1, Math.ceil(weeks / 4))) {
        g.append(txt(14 + i * 21, 16, dates[i * 7].slice(5), '#666960', 10.5));
      }
      g.append(txt(14, 173, 'No captured item', '#62655c', 11));
      colors.forEach((c, i) => g.append(rect(w - 106 + i * 19, 161, 14, 14, c, 3)));
      chart.append(g);
    } else {
      const w = Math.max(338, weeks * 28 + 20),
        g = svg(
          w,
          172,
          'Captured weekly publications: ' + counts.map((v, i) => 'week ' + (i + 1) + ': ' + v).join(', '),
        ),
        max = Math.max(1, ...counts);
      counts.forEach((v, i) => {
        let x = 12 + i * 28,
          y = 129,
          bw = 16,
          dx = 8,
          dy = 5,
          h = v ? Math.max(7, (88 * v) / max) : 0;
        g.append(
          poly(
            [
              [x, y],
              [x + dx, y - dy],
              [x + bw + dx, y - dy],
              [x + bw, y],
            ],
            '#d4d7ce',
          ),
        );
        if (v) {
          const marks = S('g');
          marks.append(
            poly(
              [
                [x, y - h],
                [x + bw, y - h],
                [x + bw, y],
                [x, y],
              ],
              '#70a27c',
            ),
            poly(
              [
                [x + bw, y - h],
                [x + bw + dx, y - h - dy],
                [x + bw + dx, y - dy],
                [x + bw, y],
              ],
              '#43754e',
            ),
            poly(
              [
                [x, y - h],
                [x + dx, y - h - dy],
                [x + bw + dx, y - h - dy],
                [x + bw, y - h],
              ],
              '#a7cda3',
            ),
          );
          g.append(svgTitle(marks, 'Week beginning ' + dates[i * 7] + ': ' + v + ' captured'));
        }
        g.append(txt(x + bw / 2 + 3, y - h - 10, v, '#343735', 10.5, 'middle'));
        if (i % Math.max(1, Math.ceil(weeks / 4)) === 0) g.append(txt(x, 150, dates[i * 7].slice(5), '#64665f', 10));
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
    'Exact counts of the source ledger. Multiple records can reference the same company or material.',
  );
  const counts = {};
  d.evidence.forEach((e) => (counts[e.kind] = (counts[e.kind] || 0) + 1));
  const rows = Object.entries(counts).sort((a, b) => b[1] - a[1]),
    n = d.evidence.length || 1,
    max = Math.max(1, ...rows.map((x) => x[1]));
  const cols = ['#222522', '#4c5951', '#7c897d', '#a5aea0', '#c4ccbd'];
  const g = svg(
    360,
    Math.max(145, rows.length * 32 + 8),
    'Evidence counts: ' + rows.map((x) => x[0] + ' ' + x[1]).join(', '),
  );
  rows.forEach(([k, v], i) => {
    let y = i * 32 + 4;
    const name = k.replaceAll('_', ' ');
    g.append(txt(5, y + 15, name, '#343735', 12));
    const mark = S('g');
    isoBar(mark, 142, y + 4, (170 * v) / max, 16, [cols[i % cols.length], '#acb9ad', '#526455']);
    g.append(svgTitle(mark, name + ': ' + v), txt(351, y + 15, v, '#343735', 13, 'end'));
  });
  f.append(
    g,
    E('p', d.evidence.length + ' evidence records · not a count of unique websites or verified outcomes.', 'viz-note'),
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
    let g = svg(280, 32, p.name + ' ' + n + ' captured publications, ' + v + ' video listings');
    isoBar(g, 0, 5, (200 * n) / m, 9, ['#3d7355', '#80ab8b', '#29543e']);
    isoBar(g, 0, 19, (200 * v) / m, 9, ['#bba36a', '#e0c995', '#8f774a']);
    g.append(txt(270, 13, n, '#35413a', 12, 'end'), txt(270, 27, v, '#35413a', 12, 'end'));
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
function stages(d) {
  const group = E('div', null, 'keyword-group');
  for (const k of d.keywords) {
    group.append(append(E('div', null, 'keyword-pill'), E('span', k.stage), E('strong', k.term)));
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
    det.open = ['revenue', 'funding'].includes(field);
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
    for (const c of companies) {
      const tr = E('tr'),
        h = E('th', c.name),
        td = E('td'),
        stateTd = E('td');
      h.scope = 'row';
      const x = c.facts[field];
      if (x) {
        const val = x.state === 'unknown' ? x.reason : x.value;
        td.append(E('div', typeof val === 'string' ? val : JSON.stringify(val)));
        if (x.period) td.append(E('span', x.period, 'meta'));
        if (x.quote && x.state !== 'unknown') td.append(E('span', 'Quoted from the source: “' + x.quote + '”', 'meta'));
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
                ['Two or more hosts', 'One host', 'Unresolved or unlinked'][depth.group] +
                  ' · ' +
                  (depth.hosts.join(', ') || 'no linked website'),
                'meta fw-depth-inline',
              ),
            );
        }
      } else {
        td.append(E('span', 'Not recorded', 'meta'));
        stateTd.append(E('strong', 'Unknown', 'state-unknown'));
      }
      tr.append(h, td, stateTd);
      body.append(tr);
    }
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
function entry(title, body, sub, item) {
  return append(
    E('article', null, 'entry'),
    E('h3', title),
    E('p', body),
    sub ? E('p', sub, 'sub') : null,
    cites(item),
  );
}
function downloadExample() {
  if (window.webkit?.messageHandlers?.native) {
    window.webkit.messageHandlers.native.postMessage({ action: 'downloadExample' });
    return;
  }
  const a = E('a');
  a.href = URL.createObjectURL(new Blob([JSON.stringify(reportData, null, 2)], { type: 'application/json' }));
  a.download = 'mirra-pilot.json';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
function render(d, id, isExample) {
  reportData = d;
  example = isExample;
  const root = $('#report-body');
  root.replaceChildren();
  const s = d.scope,
    header = E('div', null, 'report-header');
  const nameLine = append(
    E('div', null, 'report-title-line'),
    E('h1', s.company),
    E('span', (isExample ? 'PILOT · ' : '') + d.status.toUpperCase(), 'badge ' + d.status),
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
        '-day window · Scope ' +
        s.scope_status +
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
  } else {
    const a = window.webkit?.messageHandlers?.native
      ? E('a', 'Export pilot JSON', 'secondary')
      : E('button', 'Export pilot JSON', 'secondary');
    if (a.tagName === 'A') a.href = '/api/example';
    else a.onclick = downloadExample;
    actions.append(a);
    const m = E('a', 'Export pilot Markdown', 'secondary');
    m.href = '/api/example.md';
    actions.append(m);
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
      revision: d.report_hash || d.revision || id || (isExample ? 'bundled example' : 'local report'),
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
  const sections = [
    ['reading-edition', 'Research brief'],
    ['source-depth', 'Evidence depth'],
    ['editorial-decisions', 'Editorial decisions'],
    ['overview', 'Overview'],
    ['comparison', 'Company comparison'],
    ['peers', 'Competitor audit'],
    ['keywords', 'Target keywords'],
    ['videos', 'Founder concepts'],
    ['themes', 'TOFU themes'],
    ['gaps', 'Review and gaps'],
    ['sources', 'Source ledger'],
  ];
  for (const [key, label] of sections) {
    const a = E('a', label);
    a.href = '#' + key;
    nav.append(a);
  }
  fwResearchEdition(d, body);
  if (id) {
    const chapter = body.querySelector('#source-depth');
    if (chapter) chapter.append(fwOriginPanel(id));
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
  overview.append(
    E(
      'p',
      'Use these charts to compare the evidence and sample, not company size or revenue. The full company narrative is in the research brief.',
      'meta',
    ),
  );
  const metrics = E('div', null, 'metrics');
  for (const [n, label] of [
    [d.peers.length, 'Competitors scoped'],
    [d.evidence.length, 'Evidence records'],
    ...(posts ? [[posts, 'Captured publications']] : []),
    ...(clips ? [[clips, 'Actual videos verified']] : []),
    [d.signature_concepts.length, 'Founder concepts'],
    [d.keywords.length, 'Target keywords'],
  ])
    metrics.append(append(E('div', null, 'metric'), E('strong', n), E('span', label)));
  overview.append(metrics);
  if (typeof reportTimeline === 'function') overview.append(reportTimeline(d));
  const viz = E('div', null, 'viz-grid');
  append(
    viz,
    coverageChart(d),
    fitChart(d),
    posts ? dateChart(d) : null,
    evidenceChart(d),
    posts + clips ? publicationBars(d) : null,
  );
  overview.append(viz);
  heading(body, 'Company comparison', 'comparison').append(factsTable([d.target, ...d.peers]));
  const peers = heading(body, 'Competitor audit', 'peers');
  for (const [pi, p] of [d.target, ...d.peers].entries()) {
    const det = E('details', null, 'peer');
    det.open = true;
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
    det.append(E('h4', 'Positioning terms'));
    for (const t of p.positioning_terms)
      det.append(append(E('p'), E('strong', t.term), E('span', ' · ' + t.type, 'meta'), cites(t)));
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
    if (p.coverage_note) det.append(E('p', p.coverage_note, 'meta'));
    peers.append(det);
  }
  const kw = heading(body, 'Target keywords', 'keywords');
  kw.append(stages(d));
  for (const x of d.keywords)
    kw.append(
      entry(
        x.term,
        x.buyer_reason,
        x.stage +
          ' · Search volume: ' +
          (typeof x.search_volume === 'string' ? x.search_volume : JSON.stringify(x.search_volume)),
        x,
      ),
    );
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
  const themes = heading(body, 'Awareness campaign themes', 'themes');
  const themeCards = E('div', null, 'content-columns');
  for (const x of d.tofu_themes)
    themeCards.append(entry(x.title, x.buyer_problem + ' — ' + x.repeatable_format, x.status + ' · CTA: ' + x.CTA, x));
  themes.append(themeCards);
  const gaps = heading(body, 'Review and gaps', 'gaps');
  for (const x of d.gaps) gaps.append(E('p', '• ' + x));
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
  const sources = heading(body, 'Source ledger', 'sources');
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
    $('#engine').value = 'deepdive';
    updateEngine();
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
    row('Grok calls', (j.grok_calls || 0) + ' / ' + j.grok_cap);
    row('Free worker attempts', (j.free_calls || 0) + ' / ' + j.free_cap);
    row('Tavily calls', (j.searches || 0) + ' / ' + j.search_cap);
    row('Routing history', (j.routes || []).map((r) => r.model + ' — ' + r.state).join(' · '));
    row('Cost', 'Grok/Tavily credits or charges; free OpenCode only');
  } else row('Cost', 'Local only');
  if (j.validation || j.validation_status) row('Validation', fwString(j.validation || j.validation_status));
}
$('#research-request-cap').addEventListener('change', () => {
  $('#usage').checked = false;
});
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
$('#pipeline').onchange = () => {
  $('#company-label').textContent =
    $('#pipeline').value === 'competitor' ? 'Company name' : 'Company, market or technical topic';
  $('#company').placeholder =
    $('#pipeline').value === 'technical' ? 'e.g. macOS on-device speech engines' : 'e.g. Mirra Health Care';
};

function updateEngine() {
  const ready = engineConfig?.providers?.[0]?.available;
  $('#engine-notice').textContent = ready
    ? 'Keys supplied. Free catalog and provider access are checked during research.'
    : 'Open Settings and paste your Grok and Tavily keys, then reopen DeepDive.';
}
$('#engine').onchange = () => {
  $('#usage').checked = false;
  updateEngine();
};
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
    const re = /\[([^\]\n]{1,180})\]/g;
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
    ['Two or more hosts', 'fw-forest'],
    ['One host', 'fw-clay'],
    ['Unresolved or unlinked', 'fw-unresolved'],
  ];
  const sec = heading(body, 'Where the evidence holds', 'source-depth');
  sec.classList.add('fw-edition');
  const f = E('figure', null, 'fw-plate'),
    cap = E('figcaption');
  cap.append(
    E('h3', 'Which facts have more than one source host?'),
    E(
      'p',
      'Six substantive fields per company. Each bar counts fields, not websites, confidence scores or company performance.',
    ),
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
  f.append(
    E(
      'p',
      'DeepDive counts distinct linked hostnames after removing “www.” A second host can repeat the first source. Multiple hosts do not establish independence. Unknown fields stay unresolved even if a source explains the gap.',
      'fw-footnote',
    ),
  );
  sec.append(f);
  const companion = E('details', null, 'fw-disclosure');
  companion.dataset.printDuplicateOf = 'comparison';
  companion.append(E('summary', 'Inspect the six fields behind each bar'));
  const detailRows = rows.flatMap((r) =>
    r.details.map((x) => {
      const links = E('span', x.hosts.join(', ') || 'No linked website');
      links.append(fwCitations(x.refs, index));
      return [r.name + ' · ' + x.label, fwName(x.f?.state || 'unknown'), labels[x.group][0], links];
    }),
  );
  companion.append(
    fwTable(
      ['Company / field', 'Saved state', 'Chart class', 'Linked hosts and receipts'],
      detailRows,
      'Field-by-field source depth',
    ),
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
        ' support linked from more than one hostname.'
      : 'No substantive target field has support linked from more than one hostname.',
    solo.length ? 'The single-host fields are ' + solo.map((r) => r.label.toLowerCase()).join(', ') + '.' : '',
    missing.length
      ? 'In this report, ' +
        missing.map((r) => r.label.toLowerCase()).join(', ') +
        ' ' +
        (missing.length === 1 ? 'is' : 'are') +
        ' unresolved or lack a usable source link.'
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
  const intro = E('div', null, 'fw-intro');
  const text = E('div');
  text.append(E('h3', s.company || target.name));
  fwPassage(
    text,
    target.overview || s.offer || 'No company overview was recorded.',
    target.evidence_ids,
    index,
    'fw-lede',
  );
  intro.append(text);
  const key = supported.filter((x) => x.group !== 2).length,
    measure = E('div', null, 'fw-pull');
  measure.append(
    E('strong', key + ' / ' + supported.length),
    E('span', 'substantive target fields with a value and a linked website'),
  );
  intro.append(measure);
  sec.append(intro);
  const context = fwGroup(sec, 'Who this research is for');
  fwNarr(
    context,
    'The dossier scopes ' +
      (s.offer || 'an offer that has not been specified') +
      '. Its intended buyer is ' +
      (s.buyer || 'not specified') +
      '; the market is ' +
      (s.geo || 'not specified') +
      '.' +
      (s.scope_status ? ' Scope status: ' + fwName(s.scope_status) + '.' : ''),
  );
  fwNarr(
    context,
    'Read this as a ' +
      fwName(d.status) +
      ' report' +
      (windowEnd ? ' as of ' + windowEnd : '') +
      '. It compares ' +
      peers.length +
      ' scoped peers and cites ' +
      index.size +
      ' ledger records. A company profile, an estimate, a captured publication and a campaign proposal answer different questions. The chapters below keep them separate.',
  );
  const core = fwGroup(sec, 'What you can say about the company');
  let shown = 0;
  for (const [field, label] of Object.entries(FW_SUBSTANTIVE)) {
    const fact = facts[field];
    if (!fwResolvedFact(fact)) continue;
    shown++;
    const line = E('p', null, 'fw-prose');
    line.append(E('strong', label + '. '), document.createTextNode(fwString(fact.value)));
    if (fact.period) line.append(document.createTextNode(' Period: ' + fact.period + '.'));
    if (fact.state === 'estimated')
      line.append(
        document.createTextNode(
          ' Estimate' +
            (fact.method ? ' using ' + fact.method : '') +
            (fact.confidence ? ' (' + fact.confidence + ' confidence)' : '') +
            '.',
        ),
      );
    line.append(fwCitations(fact.evidence_ids, index));
    core.append(line);
  }
  if (!shown)
    fwNarr(
      core,
      'No substantive target fact in this dossier has a recorded value. The company description is not a substitute for evidence about scale, age or financing.',
    );
  const unknowns = Object.entries(FW_SUBSTANTIVE).filter(([k]) => !fwResolvedFact(facts[k]));
  if (unknowns.length) {
    const limits = fwGroup(sec, 'What you should not claim');
    for (const [k, l] of unknowns) {
      const f = facts[k];
      fwNarr(limits, l + ': ' + (f?.reason || 'The saved dossier does not establish a value.'), f?.evidence_ids, index);
    }
  }
  fwSourceDepth(d, body, index);
  const decision = heading(body, 'From research to editorial decisions', 'editorial-decisions');
  decision.classList.add('fw-edition');
  decision.append(fwPositionMap(d, index));
  const peersSec = fwGroup(decision, 'What the peer sample can teach you');
  if (!peers.length)
    fwNarr(
      peersSec,
      'No comparator was scoped. Do not characterize a format or position as a competitor pattern until at least one comparable publisher has been inspected.',
    );
  for (const [pi, p] of peers.entries()) {
    const card = E('article', null, 'fw-peer-reading');
    card.append(E('h4', p.name));
    const complete = E('a', 'Full company profile and captured material');
    complete.href = '#company-audit-' + (pi + 1);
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
    if (!pubs.length && !videos.length)
      fwNarr(
        card,
        'No dated post or verified video listing appears in this saved sample. That is an audit limit, not proof of silence.',
      );
    else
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
          '. Their presence establishes availability, not reach, engagement or conversion.',
      );
    if (p.coverage_note) fwNarr(card, 'Coverage note: ' + p.coverage_note);
    peersSec.append(card);
  }
  const stages = fwGroup(decision, 'Turn intent into a content test');
  const keys = fwArr(d.keywords);
  for (const [stage, title, action] of [
    ['TOFU', 'Awareness', 'Use an educational format and test whether the audience recognizes the problem.'],
    [
      'MOFU',
      'Evaluation',
      'Prototype a practical resource; check actual resource availability before promising a download.',
    ],
    [
      'BOFU',
      'Decision',
      'Use a concrete buying question. Confirm the offer, commercial terms and any applicable release gate before publishing.',
    ],
  ]) {
    const matched = keys.filter((x) => String(x.stage).toUpperCase() === stage);
    const block = E('div', null, 'fw-funnel-row');
    block.append(E('h4', title + ' · ' + stage));
    if (matched.length) {
      for (const k of matched)
        fwNarr(block, '“' + k.term + '”' + (k.buyer_reason ? ': ' + k.buyer_reason : '.'), k.evidence_ids, index);
      fwNarr(block, 'Suggested test: ' + action);
    } else fwNarr(block, 'No ' + stage + ' term was recorded. Do not infer demand from the other stages.');
    stages.append(block);
  }
  const themes = fwArr(d.tofu_themes),
    concepts = fwArr(d.signature_concepts);
  const editor = fwGroup(decision, 'The first two creative decisions');
  if (themes.length) {
    const x = themes[0];
    fwNarr(
      editor,
      'Campaign candidate: “' +
        x.title +
        '.” The brief identifies ' +
        (x.buyer_problem || 'an unspecified buyer problem') +
        '. Its repeatable format is ' +
        (x.repeatable_format || 'not specified') +
        '. ' +
        (x.CTA ? 'Suggested call to action: ' + x.CTA + '. ' : '') +
        'The saved evidence label is ' +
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
        x.title +
        '.” ' +
        fwString(x.outline) +
        (x.audience ? ' Intended audience: ' + x.audience + '.' : '') +
        (x.proof_needed ? ' Before production: ' + x.proof_needed : ''),
      x.evidence_ids,
      index,
    );
  }
  if (!themes.length && !concepts.length)
    fwNarr(
      editor,
      'No campaign or founder-video concept was recorded. Start from a sourced buyer problem rather than inventing a signature format.',
    );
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
        (anchor.detail || 'No supporting detail was recorded.') +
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
function fwPositionMap(d, index) {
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
    E('h3', 'Where the cohort shares a vocabulary'),
    E(
      'p',
      'A dot marks a sourced positioning term recorded for that company. A dash means not captured, not that the company never uses the term.',
    ),
  );
  fig.append(cap);
  if (!terms.length) {
    fig.append(E('p', 'No source-linked positioning terms are available to compare.', 'fw-footnote'));
    return fig;
  }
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
      'No exact term recurs across the scoped profiles. This does not establish differentiation: two competitors can describe the same offer using different words.',
    );
  fig.append(
    E(
      'p',
      'Showing ' +
        rendered.length +
        ' of ' +
        terms.length +
        ' terms, ordered by the number of matched companies, then alphabetically. Matching ignores letter case and repeated spaces, not synonyms. The labels can be normalized by the researcher, so they are not necessarily verbatim website copy. Follow any mark to its receipt.',
      'fw-footnote',
    ),
  );
  return fig;
}

// Enrichment is a local read, never a prerequisite for opening the strict dossier.
function fwOriginPanel(runId) {
  const panel = E('aside', null, 'fw-origin-card');
  panel.setAttribute('aria-label', 'Source origin assessment');
  const h = E('h3', 'Source origins'),
    out = E('div');
  out.setAttribute('aria-live', 'polite');
  panel.append(h, out);
  async function refresh() {
    out.replaceChildren(
      E('p', 'Checking the saved source register for distinct documents and known origin families…', 'meta'),
    );
    try {
      const r = await api('/api/runs/' + encodeURIComponent(runId) + '/origin-metrics');
      const s = r.origin_summary;
      if (!s || typeof s !== 'object') throw Error('No origin summary was returned.');
      const m = E('dl', null, 'run-receipt');
      for (const [k, label] of [
        ['selected_records', 'Included source records'],
        ['canonical_documents', 'Canonical documents'],
        ['known_families', 'Known origin families'],
        ['unknown_origin_records', 'Records of uncertain origin'],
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
            : 'Claim-level independence was not assessed. Two hostnames or publications may repeat one original source. Unknown origin is not proof of independence.',
          'meta',
        ),
      );
      for (const msg of fwArr(s.limitations)) out.append(E('p', fwString(msg), 'meta'));
      panel.dataset.originState = 'ready';
    } catch (err) {
      panel.dataset.originState = 'unavailable';
      out.replaceChildren(
        E('p', 'Origin assessment unavailable. The saved report and its sources are still readable.', 'meta'),
        button('Retry source origins', refresh),
      );
    }
  }
  refresh();
  return panel;
}
function fwCalibrationPanel() {
  const section = group(
      'Held-out calibration',
      'A frozen evaluation of a specific cohort, not a performance guarantee or a calibration of frontier-lab contracts.',
    ),
    out = E('div'),
    load = button('View calibration readout', async () => {
      load.disabled = true;
      out.setAttribute('role', 'status');
      out.replaceChildren(hint('Reading the packaged, held-out benchmark summary…'));
      try {
        const d = await api('/api/calibration');
        if (!d || typeof d !== 'object') throw Error('Missing benchmark summary');
        const tag = E('p', 'Readiness: ' + fwName(d.readiness || 'not available'), 'badge'),
          desc = E('p', fwString(d.cohort) || 'The benchmark cohort is not documented.', 'meta');
        out.replaceChildren(tag, desc);
        const test = d.summary?.test,
          methods =
            test && typeof test === 'object'
              ? ['baseline', 'challenger'].filter((k) => test[k] && typeof test[k] === 'object')
              : [];
        const finite = (v) => typeof v === 'number' && Number.isFinite(v),
          nf = (v) =>
            finite(v) ? new Intl.NumberFormat('en-GB', { maximumFractionDigits: 1 }).format(v) : 'Not measured';
        if (!methods.length) {
          out.append(
            E(
              'p',
              'No verified held-out score is available. Test counts or passing software checks do not establish predictive accuracy.',
              'notice',
            ),
          );
        } else {
          const rows = methods.map((k) => {
            const m = test[k];
            const pct =
              finite(m.coverage) && m.coverage >= 0 && m.coverage <= 1 ? nf(100 * m.coverage) + '%' : 'Not measured';
            const issued = Number.isInteger(m.issued) && m.issued > 0;
            return [
              fwName(k),
              nf(m.n),
              nf(m.issued),
              nf(m.abstentions),
              issued && Number.isInteger(m.covered) && m.covered >= 0 && m.covered <= m.issued
                ? nf(m.covered) + ' / ' + nf(m.issued) + ' (' + pct + ')'
                : 'Not measured',
              issued && finite(m.median_absolute_percentage_error) && m.median_absolute_percentage_error >= 0
                ? nf(m.median_absolute_percentage_error) + '%'
                : 'Not measured',
              issued && finite(m.mean_absolute_error_gbp) && m.mean_absolute_error_gbp >= 0
                ? '£' + nf(m.mean_absolute_error_gbp)
                : 'Not measured',
              issued && finite(m.median_width_gbp) && m.median_width_gbp >= 0
                ? '£' + nf(m.median_width_gbp)
                : 'Not measured',
            ];
          });
          out.append(
            fwTable(
              [
                'Method',
                'Test N',
                'Issued',
                'Abstained',
                'Intervals covering actual / issued',
                'Median absolute percentage error',
                'Mean absolute error',
                'Median interval width',
              ],
              rows,
              'Test fold only · coverage is conditional on an issued interval',
            ),
          );
          out.append(
            E(
              'p',
              'Lower error does not imply narrower intervals or more complete coverage. This table reports only the supplied held-out cohort; it does not convert a conditional scenario into a buyer disclosure.',
              'meta',
            ),
          );
        }
        if (d.fold_counts && Object.keys(d.fold_counts).length)
          out.append(hint('Published fold sizes: ' + fwString(d.fold_counts)));
        for (const note of fwArr(d.limitations)) out.append(hint(fwString(note)));
        load.textContent = 'Refresh calibration readout';
      } catch (err) {
        out.replaceChildren(hint('Calibration readout unavailable. No accuracy estimate is inferred.'));
        load.textContent = 'Retry calibration readout';
      } finally {
        load.disabled = false;
      }
    });
  section.append(load, out);
  return section;
}
