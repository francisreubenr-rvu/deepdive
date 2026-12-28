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
vm.runInContext(code + '\nglobalThis.t = { evidencePage, evidenceSelection };', context);
context.t.pageSerial = vm.runInContext('wsSerial', context);

async function verify(allow) {
  const root = await context.t.evidencePage(context.t.pageSerial);
  const box = (words) => {
    const label = root.all.find((x) => x.tag === 'label' && x.textContent.includes(words));
    assert.ok(label, 'There is a checkbox about: ' + words);
    return label.kids[0];
  };
  context.t.evidenceSelection.add('c1');
  const fallback = box('Allow Groq synthesis');
  assert.equal(fallback.checked, true, 'It starts the way the main form does');
  fallback.checked = allow;
  const button = root.all.find((x) => x.tag === 'button' && x.textContent === 'Verify selected claims');
  const before = sent.length;
  await button.onclick();
  assert.equal(sent.length, before, 'Nothing is sent before usage is approved');
  box('Approve up to 12 Groq calls').checked = true;
  await button.onclick();
  return sent.at(-1);
}

assert.equal((await verify(true)).allow_fallback, true);
const refused = await verify(false);
assert.equal(refused.allow_fallback, false);
assert.deepEqual([...refused.claim_ids], ['c1']);
console.log('PASS claim checks ask about the Groq fallback and send the answer');
process.exit(0);
