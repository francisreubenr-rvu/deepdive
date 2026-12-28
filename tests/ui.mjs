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
const code = ['app.js', 'workspace.js'].map((f) => fs.readFileSync(new URL(f, folder), 'utf8')).join('\n');
vm.runInContext(
  code +
    '\nglobalThis.t = { evidencePage, evidenceSelection, progress: fwRunProgress, quote: fwQuote, plain: plainWords };',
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

console.log('PASS claim checks name the providers in the consent, and old runs still show');
process.exit(0);
