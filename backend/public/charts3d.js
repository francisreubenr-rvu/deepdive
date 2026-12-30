// Isometric charts drawn in SVG from the report's own records, so they stay sharp on paper. A missing value is
// an empty tile or no chart. Only the Guesstimate terrain at the end shows arithmetic instead of a record.
const ISO = 0.866;
const iso = (x, y, z = 0) => [(x - y) * ISO, (x + y) / 2 - z];
const c3Num = (v) => typeof v === 'number' && Number.isFinite(v) && v >= 0;
const c3Short = (text, max) => {
  const t = String(text ?? '');
  return t.length > max ? t.slice(0, max - 1).trimEnd() + '…' : t;
};
const c3Money = (v) =>
  '$' + new Intl.NumberFormat('en-US', { notation: 'compact', maximumSignificantDigits: 3 }).format(v);

// A drawing that sizes itself to what was put on it, so text is never scaled below its stylesheet size.
function c3Canvas() {
  const g = S('g'),
    box = [Infinity, Infinity, -Infinity, -Infinity];
  const see = (x, y) => {
    box[0] = Math.min(box[0], x);
    box[1] = Math.min(box[1], y);
    box[2] = Math.max(box[2], x);
    box[3] = Math.max(box[3], y);
  };
  const points = (list) => list.map((p) => p.map((v) => +v.toFixed(2)).join(',')).join(' ');
  return {
    g,
    see,
    poly(list, attrs, parent = g) {
      list.forEach((p) => see(...p));
      const n = S('polygon', { points: points(list), ...(typeof attrs === 'string' ? { class: attrs } : attrs) });
      parent.append(n);
      return n;
    },
    line(a, b, cls, parent = g) {
      see(...a);
      see(...b);
      parent.append(S('line', { x1: a[0], y1: a[1], x2: b[0], y2: b[1], class: cls }));
    },
    // angle turns the text about its anchor, to run along an isometric edge.
    text(x, y, value, { cls = 'c3-label', anchor = 'start', angle = 0, parent = g } = {}) {
      const size = cls === 'c3-big' ? 34 : 13,
        width = String(value).length * size * (cls === 'c3-label' ? 0.54 : 0.6),
        from = anchor === 'end' ? -width : anchor === 'middle' ? -width / 2 : 0,
        a = (angle * Math.PI) / 180;
      for (const dx of [from, from + width])
        for (const dy of [-size * 0.8, size * 0.25])
          see(x + dx * Math.cos(a) - dy * Math.sin(a), y + dx * Math.sin(a) + dy * Math.cos(a));
      const attrs = { x, y, 'text-anchor': anchor, class: cls };
      if (angle) attrs.transform = 'rotate(' + angle + ' ' + x.toFixed(2) + ' ' + y.toFixed(2) + ')';
      parent.append(S('text', attrs, String(value)));
    },
    done(label) {
      const x = Math.floor(box[0] - 6),
        y = Math.floor(box[1] - 6),
        w = Math.ceil(box[2] + 6) - x,
        h = Math.ceil(box[3] + 6) - y;
      const out = svg(w, h, label);
      out.setAttribute('viewBox', [x, y, w, h].join(' '));
      out.append(S('title', {}, label), g);
      return out;
    },
  };
}

// Top, left and right faces of a block standing on the ground square x..x+w, y..y+d.
function c3Prism(c, { x = 0, y = 0, w, d = w, h, base = 0, at = [0, 0], tone, label, parent = c.g }) {
  const P = (px, py, z) => {
    const p = iso(px, py, z);
    return [p[0] + at[0], p[1] + at[1]];
  };
  const top = base + h,
    g = S('g', { class: 'c3-' + tone });
  if (label) svgTitle(g, label);
  parent.append(g);
  if (h > 0) {
    c.poly([P(x, y + d, top), P(x + w, y + d, top), P(x + w, y + d, base), P(x, y + d, base)], 'left', g);
    c.poly([P(x + w, y + d, top), P(x + w, y, top), P(x + w, y, base), P(x + w, y + d, base)], 'right', g);
  }
  c.poly([P(x, y, top), P(x + w, y, top), P(x + w, y + d, top), P(x, y + d, top)], 'top', g);
  return g;
}

// One drawing for a reading column and one for a phone. The stylesheet shows one; paper gets the wide one.
function c3Figure(title, sub, draw, { big, legendItems, head, rows, caption, note }) {
  const f = E('figure', null, 'viz-card c3'),
    plot = E('div', null, 'viz-chart c3-plot');
  for (const narrow of [false, true]) {
    const drawn = draw(narrow);
    drawn.setAttribute('class', narrow ? 'c3-narrow' : 'c3-wide');
    plot.append(drawn);
  }
  // Kept in one box because WebKit's printing can leave a heading on the page before its chart.
  const whole = append(E('div', null, 'c3-whole'), E('h3', title), E('p', sub, 'viz-sub'));
  if (legendItems) whole.append(legend(legendItems));
  if (big) whole.append(big);
  whole.append(plot);
  f.append(whole);
  if (note) f.append(E('p', note, 'viz-note'));
  const values = E('details', null, 'fw-disclosure c3-values');
  values.append(E('summary', 'Values'), fwTable(head, rows, caption));
  f.append(values);
  return f;
}

function atAGlance(figures) {
  const shown = figures.filter(Boolean);
  if (!shown.length) return null;
  const s = E('section', null, 'c3-glance');
  s.id = 'at-a-glance';
  s.append(E('h2', 'At a glance'), ...shown);
  return s;
}

const C3_FACTS = {
  website: 'Website',
  linkedin: 'LinkedIn',
  founder_bio: 'Founders',
  established: 'Founded',
  headcount: 'Headcount',
  users_reach: 'Users',
  revenue: 'Revenue',
  funding: 'Funding',
};

// One row of blocks per company, one column per fact: the target is the row at the back.
function evidenceCity(d) {
  const cs = [d.target, ...fwArr(d.peers)];
  const counts = cs.map(coverCounts),
    matched = counts.reduce((a, n) => a + n.verified, 0);
  if (!counts.some((n) => n.verified + n.estimated)) return null;
  const word = verifiedLabel(cs).toLowerCase(),
    stats = [
      [matched, 'facts ' + word, 'out of ' + cs.length * fields.length],
      [fwArr(d.evidence).length, 'sources listed'],
      [cs.length, cs.length === 1 ? 'company' : 'companies compared'],
    ];
  const label =
    'Evidence by company and fact. ' +
    cs
      .map((c, i) => c.name + ': ' + counts[i].verified + ' ' + word + ', ' + counts[i].estimated + ' estimated')
      .join('; ');
  const draw = (narrow) => {
    const c = c3Canvas(),
      t = Math.max(16, Math.min(narrow ? 22 : 38, (narrow ? 182 : 440) / ((fields.length + cs.length) * ISO))),
      across = fields.length * t,
      down = cs.length * t;
    for (const tall of [false, true])
      for (let sum = 0; sum <= fields.length + cs.length - 2; sum++)
        cs.forEach((company, row) => {
          const col = sum - row,
            fact = fields[col];
          if (!fact) return;
          const state = company.facts[fact]?.state || 'unknown',
            known = state === 'verified' || state === 'estimated',
            name = company.name + ', ' + C3_FACTS[fact] + ': ' + factState(company.facts[fact]);
          if (!tall)
            c3Prism(c, {
              x: col * t + 1.5,
              y: row * t + 1.5,
              w: t - 3,
              h: 0,
              tone: known ? 'ground' : 'empty',
              label: known ? null : name,
            });
          else if (known)
            c3Prism(c, {
              x: col * t + t * 0.14,
              y: row * t + t * 0.14,
              w: t * 0.72,
              h: t * (state === 'verified' ? 1.2 : 0.55),
              tone: state === 'verified' ? 'deep' : 'ochre',
              label: name,
            });
        });
    fields.forEach((fact, col) => {
      const p = iso(col * t + t * 0.55, down + 6);
      c.text(p[0], p[1] + 6, C3_FACTS[fact], { anchor: 'end', angle: -30 });
    });
    cs.forEach((company, row) => {
      const p = iso(across + 6, row * t + t * 0.5),
        n = counts[row].verified + counts[row].estimated;
      c.text(p[0], p[1] + 6, c3Short(company.name, narrow ? 11 : 16) + (narrow ? ' ' : ' · ') + n + '/8', {
        cls: row ? 'c3-label' : 'c3-strong',
        angle: 30,
      });
    });
    if (!narrow) {
      // The corner an isometric grid leaves empty, above the back row, carries the big numbers.
      const right = iso(across, 0)[0] + 130;
      const callout = (x, y, [value, ...lines]) => {
        c.text(x, y, value, { cls: 'c3-big', anchor: 'end' });
        lines.forEach((line, i) => c.text(x, y + 19 + i * 17, line, { anchor: 'end' }));
      };
      callout(right, -52, stats[0]);
      callout(right - 190, -52, stats[2]);
      callout(right, 28, stats[1]);
    }
    return c.done(label);
  };
  // On a narrow page the big numbers stand above the drawing instead of in its corners.
  const big = E('div', null, 'c3-stats');
  for (const [value, ...lines] of stats) big.append(append(E('p'), E('strong', value), E('span', lines.join(', '))));
  const names = cs.map((company) => company.name);
  return c3Figure('What is known about each company', 'A tall block is a fact found in a source.', draw, {
    big,
    legendItems: [
      [verifiedLabel(cs) + ' (tall)', 'c3-k-deep'],
      ['Estimated (half height)', 'c3-k-ochre'],
      ['Unknown (empty tile)', 'c3-k-empty'],
    ],
    head: ['Fact', ...names],
    rows: fields.map((fact) => [C3_FACTS[fact], ...cs.map((company) => factState(company.facts[fact]))]),
    caption: 'Evidence state of each fact',
  });
}

// Blocks for amounts given as a low end, a high end or both. A lighter top piece is the rest of a range.
function c3Ranges(c, narrow, rows) {
  const per = narrow ? 2 : 4,
    colWidth = narrow ? 168 : 154,
    side = narrow ? 36 : 44,
    tallest = narrow ? 130 : 160;
  let top = 0;
  for (const { items, scale } of rows)
    for (let start = 0; start < items.length; start += per) {
      const row = items.slice(start, start + per),
        heights = row.map((x) => [x.low, x.high].map((v) => (v == null ? null : scale(v) * tallest))),
        up = Math.max(...heights.map(([lo, hi]) => Math.max(lo || 0, hi || 0))),
        floor = top + up + 52;
      row.forEach((item, i) => {
        const at = [i * colWidth + colWidth / 2, floor],
          [lo, hi] = heights[i],
          block = S('g', { 'data-low': item.low ?? '', 'data-high': item.high ?? '' });
        // The unit is named over the first block that uses it, and again when a new line starts.
        if (!i || row[i - 1].unitName !== item.unitName)
          c.text(at[0], top + 13, item.unitName, { cls: 'c3-strong', anchor: 'middle' });
        svgTitle(block, item.title);
        c.g.append(block);
        c3Prism(c, { x: -7, y: -7, w: side + 14, h: 0, at, tone: 'ground', parent: block });
        if (lo != null) c3Prism(c, { w: side, h: lo, at, tone: 'deep', parent: block });
        if (hi != null && (lo == null || hi > lo))
          c3Prism(c, { w: side, h: hi - (lo || 0), base: lo || 0, at, tone: 'cap', parent: block });
        c.text(at[0], floor - Math.max(lo || 0, hi || 0) - 8, item.value, { anchor: 'middle' });
        item.lines.forEach((line, n) =>
          c.text(at[0], floor + side + 26 + n * 17, c3Short(line, narrow ? 23 : 21), {
            cls: n ? 'c3-label' : 'c3-strong',
            anchor: 'middle',
          }),
        );
      });
      top = floor + side + 26 + Math.max(...row.map((x) => x.lines.length)) * 17 + 14;
    }
}
// Height in proportion to the amount, or by powers of ten when the amounts are too far apart to see.
function c3Scale(items) {
  const values = items.flatMap((x) => [x.low, x.high]).filter((v) => v > 0),
    max = Math.max(...values),
    min = Math.min(...values),
    log = max / min > 50,
    floor = min / 10;
  return {
    log,
    of: (v) => (v > 0 ? (log ? Math.log10(v / floor) / Math.log10(max / floor) : v / max) : 0),
  };
}
const C3_LOG =
  'Heights use a log scale: each equal step up means ten times more, so a block twice as tall is far more.';
function c3Span(low, high, say) {
  if (low == null) return 'up to ' + say(high);
  if (high == null) return 'at least ' + say(low);
  return low === high ? say(low) : say(low) + ' to ' + say(high);
}

const c3Per = (unit) => unit.replace(/^USD\/?/, '').replaceAll('_', ' ');
const c3UnitName = (unit) =>
  /^USD\b/.test(unit) ? 'US dollars' + (c3Per(unit) ? ' per ' + c3Per(unit) : '') : 'Counted in ' + unit;
function reportedMoney(d) {
  const found = [d.target, ...fwArr(d.peers)].flatMap((company) =>
    fwArr(company.commercial_observations)
      .filter((o) => /^USD\b/.test(o?.unit || '') && (c3Num(o.amount_low) || c3Num(o.amount_high)))
      .map((o) => {
        const low = c3Num(o.amount_low) ? o.amount_low : null,
          high = c3Num(o.amount_high) ? o.amount_high : null,
          per = c3Per(o.unit),
          measure = sentence(o.field || 'figure'),
          period = o.period && o.period !== 'unknown' ? String(o.period) : 'Period not stated',
          status = sentence(o.status || 'status not stated');
        const exact = c3Span(low, high, (v) => '$' + v.toLocaleString('en-US'));
        return {
          o,
          low,
          high,
          unit: o.unit,
          unitName: c3UnitName(o.unit),
          company: company.name,
          measure,
          period,
          status,
          exact: exact + (per ? ' per ' + per : ''),
          value: c3Span(low, high, c3Money),
          lines: [company.name, measure, period, status],
          title: [company.name, measure, exact + (per ? ' per ' + per : ''), period, status].join(', '),
        };
      }),
  );
  if (!found.length) return null;
  const scale = c3Scale(found),
    units = [...new Set(found.map((x) => x.unit))],
    items = units.flatMap((unit) => found.filter((x) => x.unit === unit));
  const draw = (narrow) => {
    const c = c3Canvas();
    c3Ranges(c, narrow, [{ items, scale: scale.of }]);
    return c.done('Money figures as reported by the source. ' + found.map((x) => x.title).join('; '));
  };
  return c3Figure(
    'Money figures, as reported by the source',
    'They measure different things, so none are added together. They are not checked revenue or contract values.',
    draw,
    {
      head: ['Company', 'Figure', 'Amount', 'Period', 'Status', 'Sources'],
      rows: found.map((x) => [
        x.company,
        x.measure,
        x.exact,
        x.period,
        x.status,
        cites({ evidence_ids: x.o.source_ids }),
      ]),
      caption: 'Money figures as reported',
      note: [
        scale.log && C3_LOG,
        found.some((x) => x.low == null || (x.high != null && x.high > x.low)) &&
          'A pale block is the part of a range that the source leaves open.',
      ]
        .filter(Boolean)
        .join(' '),
    },
  );
}

const C3_FIT = { buyer: 'Buyer', offering: 'Offering', market: 'Market' };
function overlapBlocks(d) {
  const keys = Object.keys(C3_FIT),
    peers = fwArr(d.peers).filter((p) => p.fit && keys.some((k) => c3Num(p.fit[k])));
  if (!peers.length) return null;
  const score = (p, k) => (c3Num(p.fit[k]) ? p.fit[k] : null),
    say = (p, k) => (score(p, k) === null ? 'not scored' : score(p, k) + ' of 2');
  const label =
    'Overlap with ' +
    d.target.name +
    ', scored 0 to 2. ' +
    peers.map((p) => p.name + ': ' + keys.map((k) => k + ' ' + say(p, k)).join(', ')).join('; ');
  const draw = (narrow) => {
    const c = c3Canvas(),
      t = narrow ? 34 : 54,
      numbers = S('g'),
      across = keys.length * t,
      down = peers.length * t;
    for (let sum = 0; sum <= keys.length + peers.length - 2; sum++)
      peers.forEach((p, row) => {
        const col = sum - row,
          k = keys[col];
        if (!k) return;
        const v = score(p, k),
          h = ((v || 0) / 2) * t * 1.1,
          name = p.name + ', ' + C3_FIT[k] + ': ' + say(p, k);
        c3Prism(c, { x: col * t + 1.5, y: row * t + 1.5, w: t - 3, h: 0, tone: v === null ? 'empty' : 'ground' });
        const block = c3Prism(c, {
          x: col * t + t * 0.1,
          y: row * t + t * 0.1,
          w: t * 0.8,
          h,
          tone: v === null ? 'empty' : v >= 2 ? 'deep' : v > 0 ? 'sea' : 'ground',
          label: name,
        });
        if (v === null) return;
        block.setAttribute('data-value', v);
        const p2 = iso(col * t + t * 0.5, row * t + t * 0.5, h);
        c.text(p2[0], p2[1] + 4.5, v, { cls: 'c3-onface', anchor: 'middle', parent: numbers });
      });
    // Numbers go on last so that no block in front can hide one.
    c.g.append(numbers);
    keys.forEach((k, col) => {
      const p = iso(col * t + t * 0.55, down + 6);
      c.text(p[0], p[1] + 6, C3_FIT[k], { anchor: 'end', angle: -30 });
    });
    peers.forEach((p, row) => {
      const at = iso(across + 8, row * t + t * 0.5);
      c.text(at[0], at[1] + 6, c3Short(p.name, narrow ? 13 : 20), { angle: 30 });
    });
    return c.done(label);
  };
  return c3Figure(
    'Where competitors overlap',
    'Buyer, offering and market, each scored 0 to 2 by the researcher. Not market share.',
    draw,
    {
      legendItems: [
        ['2, close overlap (tall)', 'c3-k-deep'],
        ['1, partial (half height)', 'c3-k-sea'],
        ['0, none (flat)', 'c3-k-ground'],
      ],
      head: ['Company', ...Object.values(C3_FIT), 'Sources'],
      rows: peers.map((p) => [p.name, ...keys.map((k) => say(p, k)), cites(p.fit)]),
      caption: 'Overlap scores out of 2',
    },
  );
}

const C3_ROW = [
  { key: 'seen', tone: 'deep', tall: 0.9, name: 'Observed, with a source' },
  { key: 'other', tone: 'ochre', tall: 0.45, name: 'Estimate or idea, with a source' },
  { key: 'none', tone: 'empty', tall: 0, name: 'No linked source' },
];
const C3_CUBES = 24;
function c3Wrap(text, max) {
  const lines = [''];
  for (const word of String(text).split(/\s+/)) {
    const next = (lines.at(-1) + ' ' + word).trim();
    if (next.length > max && lines.at(-1)) lines.push(word);
    else lines[lines.length - 1] = next;
  }
  return lines.length > 2 ? [lines[0], c3Short(lines.slice(1).join(' '), max)] : lines;
}
// Stepped platforms, one per section of a specialist report, one cube per row.
function sectionSteps(d) {
  const sources = new Set(fwArr(d.sources).map((x) => x.id)),
    observed = ['observed', 'verified', 'supported'];
  const kind = (r) => (!fwArr(r.source_ids).some((id) => sources.has(id)) ? 2 : observed.includes(r.state) ? 0 : 1);
  const present = fwArr(d.sections)
    .map((s) => {
      const kinds = fwArr(s.rows)
        .map(kind)
        .sort((a, b) => a - b);
      return { title: s.title, kinds, counts: C3_ROW.map((_, i) => kinds.filter((k) => k === i).length) };
    })
    .filter((s) => s.kinds.length);
  if (!present.length) return null;
  const rowsSay = (n) => n + (n === 1 ? ' row' : ' rows');
  const label =
    'Rows in each section. ' +
    present.map((s) => s.title + ': ' + rowsSay(s.kinds.length) + ', ' + s.counts[0] + ' observed').join('; ');
  const draw = (narrow) => {
    const c = c3Canvas(),
      t = narrow ? 20 : 25,
      width = 640,
      path = S('g');
    c.g.append(path);
    let top = 0,
      last = null;
    present.forEach((s, i) => {
      const shown = Math.min(C3_CUBES, s.kinds.length),
        across = 6,
        deep = Math.max(2, Math.ceil(shown / across)),
        left = !narrow && i % 2 === 1,
        lines = [
          ...c3Wrap(s.title, narrow ? 36 : 30).map((text) => ({ text, cls: 'c3-strong' })),
          { text: rowsSay(s.kinds.length) + ', ' + s.counts[0] + ' observed with a source', cls: 'c3-label' },
          shown < s.kinds.length && { text: 'First ' + shown + ' cubes drawn', cls: 'c3-label' },
        ].filter(Boolean),
        words = lines.length * 17;
      const at = narrow
          ? [deep * t * ISO, top + words + 26]
          : [left ? width - across * t * ISO : deep * t * ISO, top + 30],
        P = (x, y, z) => {
          const p = iso(x, y, z);
          return [p[0] + at[0], p[1] + at[1]];
        };
      const centre = P((across * t) / 2, (deep * t) / 2, -10);
      // The ribbon carries the eye from one platform down to the next.
      if (last)
        path.append(
          S('path', {
            d:
              'M' +
              last.join(' ') +
              ' C' +
              [last[0], centre[1], centre[0], last[1], centre[0], centre[1]].map((v) => v.toFixed(1)).join(' '),
            class: 'c3-ribbon',
            'stroke-width': t * 2,
          }),
        );
      last = centre;
      c3Prism(c, { x: -6, y: -6, w: across * t + 12, d: deep * t + 12, h: 10, base: -10, at, tone: 'sand' });
      const cubes = s.kinds.slice(0, shown).map((k, n) => ({ k, col: n % across, row: Math.floor(n / across) }));
      cubes
        .sort((a, b) => a.col + a.row - (b.col + b.row))
        .forEach(({ k, col, row }) => {
          const block = c3Prism(c, {
            x: col * t + t * 0.14,
            y: row * t + t * 0.14,
            w: t * 0.72,
            h: t * C3_ROW[k].tall,
            at,
            tone: C3_ROW[k].tone,
            label: s.title + ': ' + C3_ROW[k].name,
          });
          block.setAttribute('data-cube', C3_ROW[k].key);
        });
      const anchor = left ? 'end' : 'start',
        textX = narrow ? 0 : left ? width - 300 : 300,
        textY = narrow ? top + 13 : at[1] + 8;
      lines.forEach((line, n) => c.text(textX, textY + n * 17, line.text, { cls: line.cls, anchor }));
      if (!narrow) {
        const from = left ? P(-6, deep * t + 6, 0) : P(across * t + 6, -6, 0),
          elbow = [textX + (left ? 12 : -12), textY - 4];
        c.line(from, [(from[0] + elbow[0]) / 2, elbow[1]], 'c3-leader');
        c.line([(from[0] + elbow[0]) / 2, elbow[1]], elbow, 'c3-leader');
        c.g.append(S('circle', { cx: from[0], cy: from[1], r: 3, class: 'c3-dot' }));
      } else {
        // Down the left side, clear of the cubes.
        const corner = P(-6, deep * t + 6, 0);
        c.line([corner[0], top + words + 4], corner, 'c3-leader');
        c.g.append(S('circle', { cx: corner[0], cy: corner[1], r: 3, class: 'c3-dot' }));
      }
      const depth = ((across + deep) * t) / 2;
      top += narrow ? words + depth + 70 : Math.max(depth * 0.82, words + 30) + 14;
    });
    return c.done(label);
  };
  const table = present.map((s) => [s.title, ...s.counts, s.kinds.length]);
  return c3Figure('What each section rests on', 'One cube for each row of the report.', draw, {
    legendItems: [
      [C3_ROW[0].name + ' (tall)', 'c3-k-deep'],
      [C3_ROW[1].name + ' (half height)', 'c3-k-ochre'],
      [C3_ROW[2].name + ' (flat)', 'c3-k-empty'],
    ],
    head: ['Section', 'Observed and linked', 'Other and linked', 'Not linked', 'Total'],
    rows: table,
    caption: 'Rows in each section by evidence',
  });
}

function sizingBlocks(d) {
  const rows = fwArr(d.sections)
    .flatMap((s) => fwArr(s.rows))
    .filter((r) => c3Num(r.low) && c3Num(r.high) && r.unit);
  if (!rows.length) return null;
  const amount = (v, unit) =>
    /^USD\b/.test(unit)
      ? c3Money(v)
      : new Intl.NumberFormat('en-US', { notation: 'compact', maximumSignificantDigits: 3 }).format(v);
  const units = [...new Set(rows.map((r) => r.unit.trim().toLowerCase()))];
  const groups = units.map((key) => {
    const items = rows
      .filter((r) => r.unit.trim().toLowerCase() === key)
      .map((r) => {
        const name = r.level || r.label,
          value = c3Span(r.low, r.high, (v) => amount(v, r.unit));
        return {
          r,
          low: r.low,
          high: r.high,
          unitName: c3UnitName(r.unit),
          value,
          lines: [name, r.period, r.geography, sentence(r.state || '')].filter(Boolean),
          title: [name, r.label, value + ' ' + r.unit, r.period, r.geography].filter(Boolean).join(', '),
        };
      });
    const scale = c3Scale(items);
    return { items, scale: scale.of, log: scale.log };
  });
  const all = groups.flatMap((g) => g.items);
  const draw = (narrow) => {
    const c = c3Canvas();
    c3Ranges(c, narrow, groups);
    return c.done('Market size ranges. ' + all.map((x) => x.title).join('; '));
  };
  return c3Figure(
    'Market size ranges',
    'The solid block is the low end and the pale piece above it reaches the high end.',
    draw,
    {
      head: ['Level', 'What it counts', 'Low', 'High', 'Unit', 'Period', 'Geography', 'State'],
      rows: all.map(({ r }) => [
        r.level || '',
        r.label,
        r.low.toLocaleString('en-US'),
        r.high.toLocaleString('en-US'),
        r.unit,
        r.period || 'Not stated',
        r.geography || 'Not stated',
        sentence(r.state || 'unknown'),
      ]),
      caption: 'Market size ranges',
      note: [
        groups.length > 1 && 'Each unit has its own scale, so heights cannot be compared across units.',
        groups.some((g) => g.log) && C3_LOG,
      ]
        .filter(Boolean)
        .join(' '),
    },
  );
}

// Guesstimate only: the current budget, split by every share and buyer count. The one truly continuous surface.
const C3_HEAT = ['#f4dfae', '#edc56a', '#dda23a', '#d4853b', '#c9683f', '#a3341f'];
function c3Shade(hex, factor) {
  const n = parseInt(hex.slice(1), 16);
  return 'rgb(' + [n >> 16, (n >> 8) & 255, n & 255].map((v) => Math.min(255, Math.round(v * factor))).join(',') + ')';
}
function scenarioTerrain(result) {
  const sc = result?.scenario || {},
    budget = sc.scope_pool ?? sc.company_pool;
  if (sc.unit !== 'USD' || !c3Num(budget) || !budget) return null;
  const share = c3Num(sc.share_pct) ? sc.share_pct : null,
    n = Number.isInteger(sc.buyer_count) && sc.buyer_count > 0 ? sc.buyer_count : null,
    most = Math.max(8, n || 0),
    least = Math.min(25, share ?? 25),
    each = (buyers, pct) => (budget * pct) / 100 / buyers,
    span = !sc.months || sc.months === 12 ? 'a year' : 'over ' + sc.months + (sc.months === 1 ? ' month' : ' months');
  const levels = [];
  for (let base = 10 ** Math.floor(Math.log10(budget / 20)); base < budget; base *= 10)
    for (const step of [1, 2, 5]) if (step * base >= budget / 20 && step * base < budget) levels.push(step * base);
  const here = n && share !== null ? 'Now: ' + share + '% share, ' + n + (n === 1 ? ' buyer' : ' buyers') : null;
  const label =
    'Estimate by arithmetic of the amount per buyer ' +
    span +
    ', from a budget of ' +
    c3Money(budget) +
    ', for 1 to ' +
    most +
    ' buyers and a ' +
    least +
    ' to 100% share.' +
    (here ? ' ' + here + ', ' + c3Money(each(n, share)) + ' each.' : '');
  const draw = (narrow) => {
    const c = c3Canvas(),
      long = narrow ? 122 : 330,
      wide = narrow ? 90 : 230,
      high = narrow ? 150 : 200;
    // Buyers run down to the right and the full budget sits at the back, so the ground falls towards the reader.
    const ux = (buyers) => ((buyers - 1) / (most - 1)) * long,
      vy = (pct) => ((100 - pct) / (100 - least)) * wide,
      P = (buyers, pct, value = each(buyers, pct)) => iso(ux(buyers), vy(pct), (value / budget) * high);
    const buyerSteps = Array.from({ length: (most - 1) * 2 + 1 }, (_, i) => 1 + i / 2),
      shareSteps = Array.from({ length: 16 }, (_, i) => 100 - ((100 - least) * i) / 15),
      facets = [];
    for (let i = 0; i + 1 < buyerSteps.length; i++)
      for (let j = 0; j + 1 < shareSteps.length; j++) {
        const [a, b, s, t] = [buyerSteps[i], buyerSteps[i + 1], shareSteps[j], shareSteps[j + 1]];
        facets.push(
          [
            [a, s],
            [b, s],
            [a, t],
          ],
          [
            [b, s],
            [b, t],
            [a, t],
          ],
        );
      }
    const depth = (f) => f.reduce((sum, [b, s]) => sum + ux(b) + vy(s), 0);
    for (const f of facets.sort((a, b) => depth(a) - depth(b))) {
      const values = f.map(([b, s]) => each(b, s)),
        // Both halves of a cell take one colour from its corners, or the slope reads as a saw edge.
        [b0, b1] = [Math.min(...f.map((p) => p[0])), Math.max(...f.map((p) => p[0]))],
        [s0, s1] = [Math.min(...f.map((p) => p[1])), Math.max(...f.map((p) => p[1]))],
        mean = (each(b0, s0) + each(b0, s1) + each(b1, s0) + each(b1, s1)) / 4,
        heat = C3_HEAT[Math.min(5, Math.floor(Math.sqrt(mean / budget) * 6))],
        // Steeper ground catches less light, which is what reads as relief.
        tilt = (each(b0, s1) - each(b1, s1)) / budget,
        fill = c3Shade(heat, (f[0][1] === f[1][1] ? 1.03 : 0.98) - Math.min(0.14, tilt));
      c.poly(
        f.map(([b, s]) => P(b, s)),
        { fill, stroke: fill, 'stroke-width': 0.7 },
      );
      for (const level of levels) {
        const cross = [];
        for (let k = 0; k < 3; k++) {
          const u = values[k],
            v = values[(k + 1) % 3];
          if (u < level !== v < level) {
            const p = f[k],
              q = f[(k + 1) % 3],
              at = (level - u) / (v - u);
            cross.push(P(p[0] + (q[0] - p[0]) * at, p[1] + (q[1] - p[1]) * at, level));
          }
        }
        if (cross.length === 2) c.line(cross[0], cross[1], 'c3-contour');
      }
    }
    // The two cut faces towards the reader, with the same contour heights carried round them.
    const wall = (path, fill) => {
      c.poly([...path.map(([b, s]) => P(b, s)), ...[...path].reverse().map(([b, s]) => P(b, s, 0))], { fill });
      for (const level of levels)
        for (let i = 0; i + 1 < path.length; i++)
          if (each(...path[i]) >= level && each(...path[i + 1]) >= level)
            c.line(P(...path[i], level), P(...path[i + 1], level), 'c3-contour');
    };
    wall(
      buyerSteps.map((b) => [b, least]),
      '#b9822c',
    );
    wall(
      [...shareSteps].reverse().map((s) => [most, s]),
      '#94591f',
    );
    // Height scale at the left corner.
    const foot = P(1, least, 0);
    c.line(foot, [foot[0], foot[1] - high], 'c3-leader');
    let lastY = foot[1];
    c.text(foot[0] - 8, foot[1] + 4, '$0', { anchor: 'end' });
    for (const value of [...levels, budget]) {
      const y = foot[1] - (value / budget) * high;
      if (lastY - y < 16) continue;
      lastY = y;
      c.line([foot[0] - 4, y], [foot[0], y], 'c3-leader');
      c.text(foot[0] - 8, y + 4, c3Money(value), { anchor: 'end' });
    }
    for (let b = 1; b <= most; b++) {
      if (narrow && b % 2 === 0) continue;
      const p = P(b, least, 0);
      c.text(p[0] - 4, p[1] + 17, b, { anchor: 'end' });
    }
    const axisU = P(1 + (most - 1) / 2, least, 0);
    c.text(axisU[0] - 26, axisU[1] + 40, 'Number of buyers', { cls: 'c3-strong', anchor: 'middle', angle: 30 });
    for (const pct of [25, 50, 75, 100]) {
      if (pct < least) continue;
      const p = P(most, pct, 0);
      c.text(p[0] + 7, p[1] + 15, pct + '%');
    }
    const axisV = P(most, (least + 100) / 2, 0);
    c.text(axisV[0] + 38, axisV[1] + 42, narrow ? 'Share of budget' : 'Share of the budget', {
      cls: 'c3-strong',
      anchor: 'middle',
      angle: -30,
    });
    if (here) {
      // The pin leans to the right, where the ground is low and the label has room.
      const p = P(n, share),
        tip = [Math.max(p[0] + 24, long * (narrow ? 0.12 : 0.3)), Math.min(p[1] - 56, -high * 0.66)];
      c.line(p, tip, 'c3-pin');
      c.g.append(S('circle', { cx: p[0], cy: p[1], r: 5, class: 'c3-dot' }));
      c.text(tip[0] + 6, tip[1] - 20, narrow ? here.replace(' share', '') : here, { cls: 'c3-onface' });
      c.text(tip[0] + 6, tip[1] - 3, c3Money(each(n, share)) + ' each ' + span, { cls: 'c3-onface' });
    }
    return c.done(label);
  };
  const shares = [...new Set([25, 50, 75, 100, ...(share === null ? [] : [share])])].sort((a, b) => a - b);
  const out = c3Figure(
    'Estimate: what each buyer would pay ' + span,
    'This is arithmetic, not a finding: the ' +
      c3Money(budget) +
      ' budget times the share, divided by the number of buyers.',
    draw,
    {
      head: ['Buyers', ...shares.map((s) => s + '% share')],
      rows: Array.from({ length: most }, (_, i) => [
        String(i + 1),
        ...shares.map((s) => '$' + Math.round(each(i + 1, s)).toLocaleString('en-US')),
      ]),
      caption: 'Estimated amount per buyer',
      note:
        (levels.length ? 'Pale lines mark ' + levels.map(c3Money).join(', ') + ' per buyer. ' : '') +
        (here ? '' : 'Set a number of buyers to mark your own case.'),
    },
  );
  out.className += ' c3-terrain';
  return out;
}
