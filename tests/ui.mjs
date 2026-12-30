// The claim-check form, run against a small stand-in for the page. No browser and no packages needed.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

class El {
  constructor(tag = 'div') {
    Object.assign(this, { tag, kids: [], attrs: {}, dataset: {}, style: { setProperty() {} }, value: '', text: '' });
    this.classList = { add() {}, remove() {}, toggle() {}, contains: () => false };
  }
  set textContent(v) {
    this.text = String(v ?? '');
    this.kids = [];
  }
  get textContent() {
    return this.text + this.kids.map((k) => (k instanceof El ? k.textContent : String(k))).join('');
  }
  append(...kids) {
    this.kids.push(...kids);
  }
  prepend(...kids) {
    this.kids.unshift(...kids);
  }
  replaceChildren(...kids) {
    this.kids = kids;
  }
  setAttribute(k, v) {
    this.attrs[k] = v;
  }
  removeAttribute() {}
  addEventListener() {}
  scrollIntoView() {}
  focus() {}
  remove() {}
  before() {}
  after() {}
  querySelector() {
    return new El();
  }
  querySelectorAll() {
    return [];
  }
  get all() {
    return [this, ...this.kids.flatMap((k) => (k instanceof El ? k.all : []))];
  }
}

const replies = {
  '/api/runs': [{ id: 'a'.repeat(32), company: 'Acme', kind: 'competitor', state: 'ready' }],
  '/api/evidence/stats': {},
  '/api/providers': {
    providers: [
      { id: 'deepseek', label: 'DeepSeek', enabled: true, key_present: true, search: true },
      { id: 'openai', label: 'OpenAI', enabled: false, key_present: true, search: true },
    ],
    use_free: false,
    tavily: false,
  },
};
const report = {
  company: 'Acme',
  conflicts: [],
  claims: [
    {
      id: 'c1',
      company: 'Acme',
      field: 'revenue',
      value: '$12 million',
      period: '2025',
      state: 'verified',
      sources: [],
    },
  ],
};
const sent = [];
const page = {};
const context = vm.createContext({
  document: {
    createElement: (tag) => new El(tag),
    createElementNS: (_, tag) => new El(tag),
    createTextNode: (t) => t,
    querySelector: (s) => (page[s] ??= new El()),
    querySelectorAll: () => [],
    addEventListener() {},
    body: new El('body'),
    documentElement: new El('html'),
  },
  window: { addEventListener() {}, matchMedia: () => ({ matches: false, addEventListener() {} }) },
  Node: El,
  console,
  URL,
  Blob,
  setTimeout() {},
  clearTimeout() {},
  setInterval() {},
  clearInterval() {},
  queueMicrotask,
  fetch: async (path, options = {}) => {
    if (options.method === 'POST' || options.body) {
      sent.push(JSON.parse(options.body));
      return { ok: true, json: async () => ({ id: 'b'.repeat(32), state: 'ready', kind: 'verification' }) };
    }
    return { ok: true, json: async () => (path.includes('/evidence/report/') ? report : (replies[path] ?? {})) };
  },
});
const folder = new URL('../backend/public/', import.meta.url);
const code = ['app.js', 'workspace.js', 'charts3d.js', 'guesstimate.js']
  .map((f) => fs.readFileSync(new URL(f, folder), 'utf8'))
  .join('\n');
vm.runInContext(
  code +
    '\nglobalThis.t = { evidencePage, evidenceSelection, progress: fwRunProgress, quote: fwQuote, plain: plainWords, facts: factsTable, setup: renderSetup, brief: fwResearchEdition, city: evidenceCity, money: reportedMoney, overlap: overlapBlocks, steps: sectionSteps, sizing: sizingBlocks, terrain: scenarioTerrain, glance: atAGlance, mount: gsMount };',
  context,
);
context.t.pageSerial = vm.runInContext('wsSerial', context);

async function verify() {
  const root = await context.t.evidencePage(context.t.pageSerial);
  const label = root.all.find((x) => x.tag === 'label' && x.textContent.includes('approve up to'));
  assert.ok(label, 'There is a consent checkbox');
  assert.match(label.textContent, /up to 12 AI calls and 8 web searches/);
  assert.match(label.textContent, /with DeepSeek\./, 'It names only the providers the run may use');
  assert.doesNotMatch(label.textContent, /OpenCode/, 'No free-model warning while free models are off');
  context.t.evidenceSelection.add('c1');
  const button = root.all.find((x) => x.tag === 'button' && x.textContent === 'Verify selected claims');
  const before = sent.length;
  await button.onclick();
  assert.equal(sent.length, before, 'Nothing is sent before usage is approved');
  label.kids[0].checked = true;
  await button.onclick();
  return sent.at(-1);
}

const request = await verify();
assert.deepEqual([...request.claim_ids], ['c1']);
assert.equal(request.consent, true);

// A run saved by the Groq-only version still shows its counts.
const old = { provider: 'deepdive', groq_calls: 3, groq_cap: 12, searches: 2, search_cap: 8, routes: [] };
context.t.progress(old);
const receipt = page['#job-receipt'].textContent;
assert.match(receipt, /AI calls3 \/ 12/);
// Only a quotation that code found on its page is highlighted.
const quoted = { state: 'verified', quote: 'Acme employs 12 people.' };
const marks = (fact) => context.t.quote(fact)?.all.filter((x) => x.tag === 'mark').length ?? 0;
assert.equal(marks({ ...quoted, check: 'quotation' }), 1);
assert.equal(marks(quoted), 0, 'A report saved without the check is not highlighted');
assert.equal(marks({ ...quoted, check: 'quotation', state: 'unknown' }), 0);

// A Python exception name is never the message.
assert.doesNotMatch(context.t.plain('Research validation or local engine error: KeyError'), /KeyError/);
assert.equal(context.t.plain('Last problem: ValueError: bad shape'), 'Last problem: bad shape');

// Companies with nothing found share one closing row, and every stated reason is still there.
const company = (name, fact) => ({ name, facts: { revenue: fact }, positioning_terms: [] });
const table = context.t.facts([
  company('Acme', { state: 'verified', value: '$12 million', evidence_ids: [] }),
  company('Bolt', { state: 'unknown', reason: 'Bolt publishes no figure.', evidence_ids: [] }),
  company('Core', { state: 'unknown', reason: 'Core is private.', evidence_ids: [] }),
]);
const field = (label) =>
  table.all.find((x) => x.tag === 'details' && x.kids.some((k) => k.tag === 'summary' && k.textContent === label));
const rows = field('Revenue').all.filter((x) => x.tag === 'tr');
assert.equal(rows.length, 3, 'Heading, the known company and one closing row');
assert.match(rows[2].textContent, /Bolt, Core/);
const why = rows[2].all.find((x) => x.tag === 'details');
assert.ok(!why.open, 'The reasons start closed');
assert.match(why.textContent, /Bolt publishes no figure\..*Core is private\./);
assert.equal(field('Revenue').open, true);
assert.equal(field('LinkedIn').open, false, 'A field nothing is known about stays closed');

// First run: a provider that works with one key is listed and preselected first.
const setup = (tavily) => {
  const provider = (id, search) => ({ id, label: id, search, key_url: 'https://example.com/' + id });
  context.t.setup({ providers: [provider('first', false), provider('second', true)], tavily });
  return page['#setup-sheet'];
};
const radios = (box) => box.all.filter((x) => x.name === 'setup-provider');
let box = setup(false);
assert.deepEqual(
  radios(box).map((x) => [x.value, x.checked]),
  [
    ['second', true],
    ['first', false],
  ],
);
assert.match(box.textContent, /Two keys/);
assert.doesNotMatch(box.textContent, /needs one AI provider key/);
// With Tavily saved every provider needs one more key, so the saved order stays.
box = setup(true);
assert.deepEqual(
  radios(box).map((x) => x.value),
  ['first', 'second'],
);
assert.doesNotMatch(box.textContent, /Two keys/);

// Saved phrases join with one stop, and a period is its own muted phrase.
const body = new El();
context.t.brief(
  {
    status: 'partial',
    scope: { company: 'Acme', offer: 'Robots.', buyer: 'plants', geo: 'global.' },
    evidence: [],
    peers: [],
    keywords: [],
    signature_concepts: [],
    tofu_themes: [{ title: 'Why.', buyer_problem: 'Teams stall.', repeatable_format: 'A teardown.', CTA: 'Try it.' }],
    target: {
      name: 'Acme',
      positioning_terms: [],
      facts: { headcount: { state: 'verified', value: '80 employees.', period: 'at Series C', evidence_ids: [] } },
    },
  },
  body,
);
assert.doesNotMatch(body.textContent, /\.\.|\.:/);
assert.match(body.textContent, /80 employees\. Period: at Series C/);
assert.ok(body.all.some((x) => x.className?.includes('fw-period') && x.textContent.trim() === 'Period: at Series C'));
assert.ok(
  body.textContent.indexOf('What you can say') < body.textContent.indexOf('Who this research is for'),
  'Checked facts come first',
);

// A saved PDF is one page for the report and one for each planning sheet. Every one carries the styles.
class Comment {
  constructor(text) {
    this.html = '<!--' + text + '-->';
  }
}
const html = (n) =>
  n instanceof Comment ? n.html : '<' + n.tag + '>' + n.text + n.kids.map(html).join('') + '</' + n.tag + '>';
class Page extends El {
  // As in a browser: children holds elements only, childNodes holds comments too.
  get children() {
    return this.kids.filter((k) => k instanceof El);
  }
  get childNodes() {
    return this.kids;
  }
  get outerHTML() {
    return html(this);
  }
  getElementsByTagName() {
    return [];
  }
  cloneNode() {
    return this;
  }
}
function paper() {
  const head = new Page('head'),
    body = new Page('body'),
    root = new Page('html');
  root.append(head, body);
  return {
    head,
    body,
    documentElement: root,
    createElement: (tag) => new Page(tag),
    createComment: (text) => new Comment(text),
    importNode: (n) => n,
    querySelectorAll: (s) => (s.endsWith('.gs-p-sheet') ? [new Page('section')] : []),
  };
}
const shown = Object.assign(new Page('section'), { id: 'report', querySelector: () => new Page('article') });
const app = { addEventListener() {}, dispatchEvent() {} };
vm.runInNewContext(fs.readFileSync(new URL('guesstimate-print.js', folder), 'utf8'), {
  window: app,
  document: {
    querySelector: () => shown,
    styleSheets: [{ cssRules: [{ cssText: '.kept{color:red}' }] }],
    implementation: { createHTMLDocument: paper },
    documentElement: new Page('html'),
  },
  Event,
  TextEncoder,
  MutationObserver: class {
    observe() {}
  },
});
const pages = app.DeepDiveGuesstimatePrint.nativeSnapshot(true);
assert.equal(pages.length, 2);
for (const p of pages) assert.match(p, /<style>\.kept\{color:red\}/, 'Each page of a saved PDF has the styles');

// Charts draw only what the report holds.
const under = (node, test) => node.all.filter((x) => x instanceof El && test(x));
const cls = (x) => x.attrs.class ?? x.className ?? '';
const wide = (chart) => under(chart, (x) => x.tag === 'svg' && cls(x) === 'c3-wide')[0];
// A block's height is the drop along the first edge of its left face, which is drawn first.
const height = (group) => {
  const points = group.kids[group.kids[0].tag === 'title' ? 1 : 0].attrs.points.split(' ');
  const y = (i) => Number(points[i].split(',')[1]);
  return Math.round((y(3) - y(0)) * 10) / 10;
};
const money = (...amounts) => ({
  target: {
    name: 'Acme',
    commercial_observations: amounts.map(([low, high]) => ({
      field: 'funding',
      unit: 'USD',
      amount_low: low,
      amount_high: high,
    })),
  },
  peers: [],
  evidence: [],
});
const bars = (chart) => under(wide(chart), (x) => x.tag === 'g' && 'data-low' in x.attrs);
const solid = (bar) => height(bar.kids.find((x) => x instanceof El && cls(x) === 'c3-deep'));
let chart = context.t.money(money([10, 10], [30, 30], [null, null]));
assert.equal(bars(chart).length, 2, 'A figure without an amount is not a bar');
assert.ok(Math.abs(solid(bars(chart)[1]) / solid(bars(chart)[0]) - 3) < 0.02, 'Heights follow the amounts');
assert.doesNotMatch(chart.textContent, /log scale/);
assert.match(context.t.money(money([1, 1], [1000, 1000])).textContent, /log scale/);
chart = context.t.money(money([null, 20], [40, null], [10, 20]));
assert.match(chart.textContent, /up to \$20.*at least \$40.*\$10 to \$20/);
assert.equal(under(bars(chart)[0], (x) => cls(x) === 'c3-deep').length, 0, 'An upper limit alone is all pale');
assert.equal(context.t.money(money([null, null])), null);
assert.equal(context.t.money({ target: { commercial_observations: [] }, peers: [] }), null);

const facts = (state) => ({ revenue: { state }, funding: { state: 'unknown' } });
assert.equal(context.t.city({ target: { name: 'Acme', facts: facts('unknown') }, peers: [], evidence: [] }), null);
chart = context.t.city({
  target: { name: 'Acme', facts: facts('verified') },
  peers: [{ name: 'Bolt', facts: facts('estimated') }],
  evidence: [{ id: 'E1' }],
});
const blocks = (tone) => under(wide(chart), (x) => x.tag === 'g' && cls(x) === tone);
assert.equal(blocks('c3-deep').length, 1);
assert.equal(blocks('c3-ochre').length, 1);
assert.equal(blocks('c3-empty').length, 14, 'Unknown facts are empty tiles');
assert.ok(blocks('c3-empty').every((x) => under(x, (p) => p.tag === 'polygon').length === 1));
assert.ok(height(blocks('c3-deep')[0]) > height(blocks('c3-ochre')[0]));

assert.equal(context.t.overlap({ target: { name: 'Acme' }, peers: [{ name: 'Bolt' }] }), null);
chart = context.t.overlap({ target: { name: 'Acme' }, peers: [{ name: 'Bolt', fit: { buyer: 2, offering: 1 } }] });
const scored = under(wide(chart), (x) => 'data-value' in x.attrs);
assert.deepEqual(
  scored.map((x) => x.attrs['data-value']),
  ['2', '1'].map(Number),
  'A missing score is not a bar',
);
assert.ok(Math.abs(height(scored[0]) / height(scored[1]) - 2) < 0.02);

assert.equal(context.t.steps({ sections: [{ title: 'Empty', rows: [] }] }), null);
chart = context.t.steps({
  sources: [{ id: 'S1' }],
  sections: [{ title: 'Claims', rows: Array.from({ length: 30 }, () => ({ state: 'observed', source_ids: ['S1'] })) }],
});
assert.equal(under(wide(chart), (x) => 'data-cube' in x.attrs).length, 24);
assert.match(chart.textContent, /30 rows.*First 24 cubes drawn/);

const size = (low, high) => ({
  sections: [{ rows: [{ label: 'All labs', level: 'TAM', unit: 'USD/year', low, high }] }],
});
assert.equal(context.t.sizing(size(null, null)), null);
assert.equal(bars(context.t.sizing(size(5, 9))).length, 1);
assert.equal(context.t.glance([null, null]), null);

const scenario = { unit: 'USD', scope_pool: 960000000, share_pct: 50, buyer_count: 4, months: 12 };
assert.equal(context.t.terrain({ scenario: { ...scenario, unit: 'planning units' } }), null);
assert.equal(context.t.terrain({ scenario: { ...scenario, scope_pool: null } }), null);
assert.match(context.t.terrain({ scenario }).textContent, /arithmetic, not a finding.*\$120M each a year/);
// Turning Guesstimate off takes the terrain with it.
context.gsSession = (panel) => panel.append(context.t.terrain({ scenario }));
const shell = context.t.mount({ autoOpen: true, subject: 'Acme' });
const terrains = () => under(shell, (x) => String(x.className).includes('c3-terrain')).length;
assert.equal(terrains(), 1);
const toggle = under(shell, (x) => x.tag === 'input')[0];
toggle.checked = false;
toggle.onchange();
assert.equal(terrains(), 0);

console.log(
  'PASS consent names the providers, old runs show, and first run, comparison, brief saved PDF and charts read right',
);
process.exit(0);
