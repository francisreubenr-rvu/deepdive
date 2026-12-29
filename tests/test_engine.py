"""Calls to a provider and the repair of answers that fail the checks. A local server stands in for the provider."""

import http.client, http.server, json, os, pathlib, sys, tempfile, threading, time, unittest
from unittest.mock import patch

BASE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / 'backend'))
import credentials
import deepdive_engine as d
import providers

# No real key from the shell may reach a test. These stand in while this module's tests run.
ENV = patch.dict(os.environ)


def setUpModule():
    ENV.start()
    for name in credentials.STORED:
        os.environ.pop(name, None)
    os.environ.update(GROQ_API_KEY='test-only-groq', DEEPSEEK_API_KEY='test-only-deepseek')
    os.environ.update(TAVILY_API_KEY='test-only-tavily')


def tearDownModule():
    ENV.stop()


def completion(content='{"queries":[]}', finish='stop', **more):
    return json.dumps(
        {
            'object': 'chat.completion',
            'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': content}, 'finish_reason': finish}],
            'usage': {'prompt_tokens': 5, 'completion_tokens': 7, 'total_tokens': 12},
            **more,
        }
    )


ANSWER = completion()


class Provider:
    """Answers POST requests with a script: a list of chunks to send and pauses to take."""

    def __init__(self, *script, status=200):
        outer = self
        self.bodies = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                outer.bodies.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                try:
                    for step in script:
                        if isinstance(step, (int, float)):
                            time.sleep(step)
                        else:
                            self.wfile.write(step.encode())
                            self.wfile.flush()
                except OSError:
                    pass

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def __enter__(self):
        port = self.server.server_port
        self.patch = patch.object(
            d.http.client,
            'HTTPSConnection',
            lambda host, timeout=None: http.client.HTTPConnection('127.0.0.1', port, timeout=timeout),
        )
        self.patch.start()
        return self

    def __exit__(self, *a):
        self.patch.stop()
        self.server.shutdown()
        self.server.server_close()


GROQ = [{'provider': 'groq', 'model': 'openai/gpt-oss-120b'}]


def run(folder, model='openai/gpt-oss-120b', **job):
    seen = {}
    j = {
        'route': [{'provider': 'groq', 'model': model}],
        'call_cap': 4,
        'free_cap': 4,
        'search_cap': 2,
        'research_brief': '',
        'as_of': '2026-12-28',
        **job,
    }
    r = d.Run(j, lambda **kw: seen.update(kw), lambda: False, lambda p: None, pathlib.Path(folder))
    r.sources = {
        'E001': {
            'id': 'E001',
            'url': 'https://acme.com/',
            'title': 'Acme',
            'access': 'observed',
            'retrieved_on': '2026-12-28',
            'text': 'Acme',
        }
    }
    return r, seen


def ask(r, prompt='x', purpose='planning', maximum=100):
    return r.chat('groq', prompt, purpose, maximum, 'low' if 'planning' in purpose else 'medium')


class GroqCalls(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_the_request_and_the_answer_follow_the_chat_completions_shape(self):
        with Provider(0.6, ANSWER) as p:
            r, _ = run(self.tmp.name)
            self.assertEqual(ask(r, 'Plan', maximum=1600), '{"queries":[]}')
        body = p.bodies[0]
        self.assertEqual(body['messages'][0]['role'], 'system')
        self.assertEqual(body['messages'][1], {'role': 'user', 'content': 'Plan'})
        self.assertNotIn('stream', body)
        self.assertEqual(r.usage, [{'provider': 'Groq', 'input_tokens': 5, 'output_tokens': 7, 'total_tokens': 12}])

    def test_reasoning_is_limited_only_where_the_model_accepts_it(self):
        for model, purpose, effort, room in (
            ('openai/gpt-oss-120b', 'planning', 'low', 100 + d.REASONING_ROOM),
            ('openai/gpt-oss-20b', 'fallback synthesis', 'medium', 100 + d.REASONING_ROOM),
            ('llama-3.3-70b-versatile', 'planning', None, 100),
        ):
            with Provider(ANSWER) as p:
                ask(run(self.tmp.name, model=model)[0], purpose=purpose)
            self.assertEqual(p.bodies[0].get('reasoning_effort'), effort)
            self.assertEqual(p.bodies[0]['max_completion_tokens'], room)
            self.assertEqual(p.bodies[0].get('include_reasoning'), False if effort else None)

    def test_model_ids_keep_their_provider_prefix(self):
        self.assertEqual(providers.model_id('openai/gpt-oss-120b'), 'openai/gpt-oss-120b')
        for bad in ('whisper-large-v3', 'a b', 'OPENAI/x', '', 5):
            with self.assertRaises(ValueError):
                providers.model_id(bad)

    def test_the_whole_call_has_a_deadline(self):
        with Provider(20) as p, patch.object(d, 'PLAN_SECONDS', 0.5):
            start = time.monotonic()
            with self.assertRaisesRegex(d.EngineError, 'did not finish.*not sent again'):
                ask(run(self.tmp.name)[0])
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(len(p.bodies), 1)

    def test_stop_ends_a_call_in_progress(self):
        with Provider(20):
            r, _ = run(self.tmp.name)
            began = time.monotonic()
            r.cancel = lambda: time.monotonic() - began > 0.4
            with self.assertRaises(d.Stopped):
                ask(r)
        self.assertLess(time.monotonic() - began, 5)

    def test_a_dropped_connection_is_reported_and_not_resent(self):
        with Provider(ANSWER[:40]) as p:
            with self.assertRaisesRegex(d.EngineError, 'ended before its answer was complete.*not sent again'):
                ask(run(self.tmp.name)[0])
        self.assertEqual(len(p.bodies), 1)

    def test_provider_outcomes(self):
        for step, kind, words in (
            (completion(finish='length'), d.Capacity, 'before finishing'),
            (completion(finish='tool_calls'), d.EngineError, 'could not complete'),
            (json.dumps({'choices': []}), d.EngineError, 'could not complete'),
            (completion(content=''), d.EngineError, 'returned no text'),
            (completion(content=None), d.EngineError, 'returned no text'),
        ):
            with Provider(step), self.assertRaisesRegex(kind, words):
                ask(run(self.tmp.name)[0])
        error = json.dumps({'error': {'message': 'secret detail', 'type': 'invalid_request_error'}})
        for status, kind in (
            (429, d.Capacity),
            (402, d.GlobalCapacity),
            (401, d.EngineError),
            (400, d.EngineError),
            (500, d.EngineError),
        ):
            with Provider(error, status=status) as p, self.assertRaises(kind) as caught:
                ask(run(self.tmp.name)[0])
            self.assertNotIn('secret', str(caught.exception))
            self.assertEqual(len(p.bodies), 1)

    def test_a_connection_that_never_opens_sends_nothing(self):
        with patch.object(d.http.client.HTTPSConnection, 'connect', side_effect=OSError) as connect:
            with self.assertRaisesRegex(d.EngineError, 'Nothing was sent'):
                ask(run(self.tmp.name)[0])
        self.assertEqual(connect.call_count, 2)


class ClaimChecks(unittest.TestCase):
    CLAIM = {'entity': 'Acme', 'field': 'run_rate', 'period': '2025', 'statement': '$12 million annualised'}

    def plan(self, answer):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(d, 'binary', lambda: None),
        ):
            r, _ = run(folder, company='Acme', kind='verification')
            r.claims, prompts = [self.CLAIM], []
            r.chat = lambda pid, prompt, *a, **k: prompts.append(prompt) or answer
            return r.plan(), prompts[0]

    def test_the_planner_is_told_which_claims_to_look_for(self):
        queries, prompt = self.plan('{"queries": ["Acme annual report 2025"]}')
        self.assertIn('$12 million annualised', prompt)
        self.assertEqual(queries[:2], ['Acme annual report 2025', 'Acme run rate 2025 $12 million annualised'])

    def test_claims_are_searched_even_when_planning_fails(self):
        self.assertEqual(self.plan('not json')[0][0], 'Acme run rate 2025 $12 million annualised')

    def test_a_long_claim_becomes_a_short_search(self):
        q = d.claim_query({**self.CLAIM, 'statement': 'word ' * 90 + 'see https://acme.com/x or a@acme.com'})
        self.assertLessEqual(len(q), 160)
        self.assertTrue(d.query_ok(q))


class Repairs(unittest.TestCase):
    """A rejected answer goes to the next attempt together with what was wrong with it."""

    def synth(self, workers, groq=(), **job):
        prompts, calls = [], []

        def worker(model, prompt, cancel, hook):
            prompts.append(prompt)
            out = workers[len(prompts) - 1]
            if isinstance(out, Exception):
                raise out
            return out

        def answer(pid, prompt, purpose, maximum, effort, section=False):
            r.calls += 1
            r.routes.append({'state': 'reserved'})
            calls.append(prompt)
            out = groq[len(calls) - 1]
            if isinstance(out, Exception):
                raise out
            return out

        def validate(doc, packet):
            if 'fixed' not in doc:
                raise ValueError('target.facts.revenue: missing field')
            return doc

        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(d, 'open_worker', worker),
            patch.dict(d.DEADLINES, clear=True),
            patch.object(d, 'GLOBAL_DEADLINE', 0),
        ):
            r, _ = run(folder, **job)
            if r.route:
                r.tpm['groq'] = 250_000  # room for the whole report in one request
            r.models, r.chat, self.run_ = ['a-free', 'b-free'], answer, r
            try:
                return r.synth('TASK', validate), prompts, calls
            except d.EngineError as exc:
                return exc, prompts, calls

    def test_a_whole_report_that_is_cut_short_is_written_in_sections(self):
        with patch.object(d.Run, 'sectioned', lambda run_, validate, chain: ('sections', chain)):
            out, _, calls = self.synth([d.EngineError('x')] * 2, [d.CutShort('stopped before finishing')])
        self.assertEqual((out, len(calls)), (('sections', ['groq']), 1))

    def test_the_next_free_model_sees_the_answer_and_the_error(self):
        out, prompts, _ = self.synth(['{"draft": "keep me"}', '{"fixed": 1}'])
        self.assertEqual(out, {'fixed': 1})
        self.assertNotIn('REJECTED', prompts[0])
        self.assertIn('target.facts.revenue: missing field', prompts[1])
        self.assertIn('{"draft": "keep me"}', prompts[1])
        self.assertEqual(self.run_.routes[0]['reason'], 'target.facts.revenue: missing field')

    def test_text_that_is_not_json_is_also_returned(self):
        _, prompts, _ = self.synth(['Here is your report: {', '{"fixed": 1}'])
        self.assertIn('Here is your report: {', prompts[1])
        self.assertIn('valid JSON', prompts[1])

    def test_a_worker_that_never_answered_leaves_no_repair_note(self):
        _, prompts, _ = self.synth([d.Capacity('limited'), '{"fixed": 1}'])
        self.assertNotIn('REJECTED', prompts[1])

    def test_a_long_answer_is_cut_and_marked(self):
        _, prompts, _ = self.synth([json.dumps({'draft': 'x' * 90000}), '{"fixed": 1}'])
        self.assertIn('REJECTED ANSWER (cut short here)', prompts[1])
        self.assertLess(len(prompts[1]), 70000)

    def test_groq_repairs_its_own_answer_once(self):
        out, _, calls = self.synth(['{}', '{}'], ['{"draft": 2}', '{"fixed": 1}'])
        self.assertEqual((out, len(calls)), ({'fixed': 1}, 2))
        self.assertIn('{"draft": 2}', calls[1])
        out, _, calls = self.synth(['{}', '{}'], ['{}', '{}'])
        self.assertEqual(len(calls), 2)
        self.assertIn('target.facts.revenue: missing field', str(out))

    def test_groq_is_not_called_again_after_a_failed_call(self):
        out, _, calls = self.synth(['{}', '{}'], [d.EngineError('timed out'), '{"fixed": 1}'])
        self.assertEqual((str(out), len(calls)), ('timed out', 1))

    def test_the_groq_allowance_still_holds(self):
        out, _, calls = self.synth(['{}', '{}'], ['{}', '{"fixed": 1}'], call_cap=1)
        self.assertEqual(len(calls), 1)
        out, _, calls = self.synth(['{}', '{}'], ['{"fixed": 1}'], route=[], use_free=True)
        self.assertEqual(calls, [])
        self.assertIn('No AI provider is available', str(out))


SLUGS = ('acme', 'alpha-labs', 'bravo-labs', 'cobalt-labs', 'delta-labs', 'ember-labs')
PEERS = ('Alpha Labs', 'Bravo Labs', 'Cobalt Labs', 'Delta Labs', 'Ember Labs')
URLS = [f'https://{slug}.com/{i}' for i in range(6) for slug in SLUGS]
FILLER = 80  # paragraphs on a page; the full report test uses large ones


def company_of(url):
    return url.split('//')[1].split('.com')[0].replace('-', ' ').title()


def page(url):
    """A large page: what the report needs at the top, then plenty that it does not."""
    name = company_of(url)
    return (
        f'{name} builds warehouse robots. {name} was founded in 2015. '
        'Acme competes with Alpha Labs, Bravo Labs, Cobalt Labs, Delta Labs and Ember Labs. '
        + ' '.join(f'Paragraph {i} describes the weather in town at some length.' for i in range(FILLER))
    )


def shown(prompt):
    return json.loads(prompt.split('\nSOURCE PACKET: ')[1]) if '\nSOURCE PACKET: ' in prompt else []


def ids(prompt, name=''):
    opened = [y for y in shown(prompt) if y['access'] == 'observed']
    found = [y['id'] for y in opened if company_of(y['url']) == name]
    return found[:1] or [y['id'] for y in opened][:1]


def founded(name, prompt):
    facts = {
        k: {'state': 'unknown', 'value': None, 'reason': 'No source shows it.', 'evidence_ids': []}
        for k in d.sections.FACTS
    }
    facts['established'] = {
        'state': 'verified',
        'value': '2015',
        'period': 'Since founding',
        'evidence_ids': ids(prompt, name),
        'quote': f'{name} was founded in 2015.',
    }
    return facts


def terms(prompt, name):
    return [
        {'term': t, 'type': 'normalized', 'evidence_ids': ids(prompt, name)} for t in ('robots', 'depots', 'picking')
    ]


def answer(prompt):
    """What a writer that follows the instructions returns for each request."""
    if prompt.startswith('Plan searches'):
        return {'queries': [f'Acme topic {i}' for i in range(8)]}
    if prompt.startswith('Plan the second'):
        return {'peers': list(PEERS), 'queries': ['Alpha Labs revenue']}
    name = prompt.split('\n', 1)[0].removeprefix('SECTION: ')
    if name == 'scope and target':
        return {
            'scope': {
                'company': 'Acme',
                'domain': 'https://acme.com',
                'geo': 'Unspecified',
                'buyer': 'Depot operators',
                'offer': 'Warehouse robots',
                'scope_status': 'confirmed',
            },
            'target': {
                'name': 'Acme',
                'official_domain': 'https://acme.com',
                'overview': 'Acme builds warehouse robots.',
                'evidence_ids': ids(prompt, 'Acme'),
                'facts': founded('Acme', prompt),
                'positioning_terms': terms(prompt, 'Acme'),
            },
        }
    if name == 'commercial observations':
        return {'commercial_observations': []}
    if name == 'peers':
        return {
            'peers': [
                {
                    'name': n,
                    'official_domain': 'https://' + n.lower().replace(' ', '-') + '.com',
                    'overview': n + ' builds warehouse robots.',
                    'evidence_ids': ids(prompt, n),
                    'fit': {'buyer': 2, 'offering': 2, 'market': 1, 'evidence_ids': ids(prompt, n)},
                    'positioning_terms': terms(prompt, n),
                }
                for n in PEERS
            ]
        }
    if name == 'peer facts':
        asked = json.loads(prompt.split('names copied exactly: ')[1].split(']')[0] + ']')
        return {'peers': [{'name': n, 'facts': founded(n, prompt)} for n in asked]}
    cite = {'evidence_ids': ids(prompt, 'Acme')}
    if name == 'keywords and themes':
        return {
            'keywords': [{'term': f'term {i}', 'buyer_reason': 'Need', 'stage': 'TOFU', **cite} for i in range(5)],
            'tofu_themes': [
                {'title': f'theme {i}', 'buyer_problem': 'Need', 'repeatable_format': 'Talk', 'CTA': 'Read', **cite}
                for i in range(5)
            ],
        }
    if name == 'video concepts':
        return {
            'signature_concepts': [
                {
                    'title': f'concept {i}',
                    'outline': 'Outline',
                    'audience': 'Buyer',
                    'proof_needed': 'Proof',
                    'status': 'proposed',
                    **cite,
                }
                for i in range(10)
            ]
        }
    if name == 'summary':
        return {'title': 'Acme', 'scope': 'Acme', 'summary': 'Acme builds warehouse robots.'}
    acme = ids(prompt, 'Acme')
    row = {
        'label': 'Robots',
        'detail': 'Acme builds warehouse robots.',
        'state': 'observed',
        'source_ids': acme,
        'quote': 'Acme builds warehouse robots.',
    }
    guess = {'label': 'Trial', 'detail': 'Try the robots in a depot.', 'state': 'hypothesis', 'source_ids': []}
    if name == 'claim_checks':
        claims = json.loads(prompt.split('no other: ')[1].split('\nIndividual')[0])
        rows = [
            {
                **row,
                'detail': 'Acme was founded in 2015.',
                'quote': 'Acme was founded in 2015.',
                'claim_id': c['id'],
                'entity_checked': c['entity'],
                'period_checked': c['period'],
                'verdict': 'supported',
                'counterevidence': 'None was found.',
                'counter_source_ids': [],
            }
            for c in claims
        ]
    elif name == 'architecture':
        rows = [{**row, 'version': 'current', 'basis': 'documentation'}]
    elif name == 'tradeoffs':
        rows = [{**guess, 'alternative': 'Conveyors', 'condition': 'When aisles are fixed.'}]
    else:
        rows = [{**guess, 'procedure': 'Run a trial.', 'metric': 'Picks'}]
    return {'rows': rows, 'primary_source_ids': acme}


class Limited:
    """A Groq stand-in that enforces a per-minute token limit, with the minute shortened to a window.

    fault(section, attempt) may return 429, 413, "drop" or the text to answer with instead."""

    def __init__(self, limit=8000, fault=lambda section, attempt: None, window=0.2, header=True):
        outer = self
        self.limit, self.window = limit, window
        self.calls, self.statuses, self.models, spent, seen = [], [], [], [], {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def send(self, status, data=b'', **headers):
                outer.statuses.append(status)
                self.send_response(status)
                if header:
                    if outer.models[-1].startswith('openai/'):
                        self.send_header('x-ratelimit-limit-tokens', str(outer.limit))
                for k, v in headers.items():
                    self.send_header(k.replace('_', '-'), v)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                prompt = body['messages'][-1]['content']
                # Only Groq states a limit here. DeepSeek, which names its field max_tokens, has none.
                groq = 'max_completion_tokens' in body
                maximum = body['max_completion_tokens' if groq else 'max_tokens']
                estimate = d.tokens(''.join(m['content'] for m in body['messages'])) + maximum
                outer.models.append(body['model'])
                first = prompt.split('\n', 1)[0]
                section = first.removeprefix('SECTION: ') if first.startswith('SECTION: ') else 'report'
                section = 'planning' if first.startswith('Plan ') else section
                seen[section] = seen.get(section, 0) + 1
                outer.calls.append((section, estimate, prompt))
                said = fault(section, seen[section])
                if not groq:
                    reply = said if isinstance(said, str) else json.dumps(answer(prompt))
                    return self.send(200, completion(reply, usage={'total_tokens': estimate}).encode())
                if said == 'drop':
                    self.close_connection = True
                    return
                now = time.monotonic()
                spent[:] = [x for x in spent if now - x[0] < outer.window]
                if said == 413 or estimate > outer.limit:
                    return self.send(413, b'secret detail')
                if said == 429 or sum(n for _, n in spent) + estimate > outer.limit:
                    return self.send(429, b'secret detail', retry_after=str(outer.window))
                spent.append((now, estimate))
                reply = said if isinstance(said, str) else json.dumps(answer(prompt))
                self.send(200, completion(reply, usage={'total_tokens': estimate}).encode())

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def __enter__(self):
        port = self.server.server_port
        self.patches = [
            patch.object(
                d.http.client,
                'HTTPSConnection',
                lambda host, timeout=None: http.client.HTTPConnection('127.0.0.1', port, timeout=timeout),
            ),
            patch.object(d, 'WINDOW', self.window),
        ]
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *a):
        for p in self.patches:
            p.stop()
        self.server.shutdown()
        self.server.server_close()

    def sections(self):
        return [name for name, _, _ in self.calls if name != 'planning']


def research(server, kind='competitor', claims=(), **more):
    """A whole run through the app's own worker and report checks, with search and web stood in for."""
    with tempfile.TemporaryDirectory() as root:
        with patch.dict(os.environ, {'DEEPDIVE_DATA_DIR': root}):
            import workbench as w
        folder = pathlib.Path(root) / ('a' * 32)
        folder.mkdir()
        job = {
            'id': folder.name,
            'company': 'Acme',
            'website': 'acme.com',
            'market': '',
            'kind': kind,
            'as_of': '2026-12-28',
            'state': 'queued',
            'route': GROQ,
            'call_cap': 12,
            'free_cap': 1,
            'search_cap': 8,
            'research_brief': '',
            **more,
        }
        (folder / 'job.json').write_text(json.dumps(job))
        if claims:
            (folder / 'context.json').write_text(json.dumps({'claims': list(claims)}))
        asked = []

        def search(host, path, body=None, *a, **k):
            n = len(asked) * 5
            asked.append(body['query'])
            return {
                'results': [
                    {'url': u, 'title': company_of(u), 'content': company_of(u) + ' builds warehouse robots.'}
                    for u in (URLS * 2)[n : n + 5]
                ]
            }

        with (
            patch.object(w, 'RUNS', pathlib.Path(root)),
            patch.object(w.base, 'RUNS', pathlib.Path(root)),
            patch.object(d, 'binary', lambda: None),
            patch.object(d, 'http_json', search),
            patch.object(d.monitoring, 'fetch_public_text', page),
        ):
            w.deepdive_worker(job['id'])
            done = json.loads((folder / 'job.json').read_text())
            report = folder / 'dossier.json'
            done['report'] = json.loads(report.read_text()) if done['state'] == 'ready' else None
        return done


class Sections(unittest.TestCase):
    """The fallback writer under a per-minute limit, through the app's worker and checks."""

    def assert_fits(self, server):
        self.assertEqual([s for s in server.statuses if s != 200], [])
        for name, estimate, _ in server.calls:
            self.assertLessEqual(estimate, server.limit * d.FIT, name)

    def test_a_competitor_report_is_written_in_sections(self):
        with Limited() as s, patch.dict(globals(), {'FILLER': 600}):
            done = research(s)
        self.assertEqual(done['state'], 'ready', done)
        r = done['report']
        self.assertEqual((r['status'], r['gaps']), ('complete', []))
        self.assertEqual(
            s.sections(),
            ['scope and target', 'commercial observations', 'peers']
            + ['peer facts'] * 3
            + ['keywords and themes', 'video concepts'],
        )
        self.assert_fits(s)
        for c in [r['target'], *r['peers']]:
            self.assertEqual(c['facts']['established']['state'], 'verified', c['name'])
        self.assertEqual({e['kind'] for e in r['evidence']}, {'official_company'})
        self.assertLessEqual({e['url'] for e in r['evidence']}, {'https://acme.com/', *URLS})
        self.assertEqual(done['ai_calls'], 10)
        self.assertEqual(len(done['unread_pages']), 12)  # 36 kept, 24 opened

    def test_one_bad_figure_does_not_cost_the_report(self):
        import workbench as w

        doc = {
            'status': 'complete',
            'gaps': [],
            'target': {
                'commercial_observations': [{'id': 'a'}, {'id': 'b', 'parent_observation_id': 'a'}, {'id': 'c'}]
            },
        }
        figure = 'FAIL: target.commercial_observations[0]: invalid period_kind'
        self.assertFalse(w.drop_failing_figures(doc, figure + '\nFAIL: scope.offer missing'))
        self.assertFalse(w.drop_failing_figures(doc, 'Traceback'))
        self.assertEqual(len(doc['target']['commercial_observations']), 3)
        self.assertTrue(w.drop_failing_figures(doc, figure))
        self.assertEqual(doc['target']['commercial_observations'], [{'id': 'b'}, {'id': 'c'}])
        self.assertEqual((doc['status'], len(doc['gaps'])), ('partial', 1))

    def test_one_bad_competitor_figure_does_not_cost_the_report(self):
        import workbench as w

        figure = 'FAIL: peer[1].commercial_observations[0]: invalid period_kind'
        peers = [{}, {'commercial_observations': [{'id': 'a'}, {'id': 'b', 'parent_observation_id': 'a'}]}]
        doc = {'status': 'complete', 'gaps': [], 'target': {}, 'peers': peers}
        self.assertTrue(w.drop_failing_figures(doc, figure))
        self.assertEqual(peers[1]['commercial_observations'], [{'id': 'b'}])
        self.assertEqual((doc['status'], len(doc['gaps'])), ('partial', 1))
        peers[1]['commercial_observations'] = [{'id': str(i)} for i in range(6)]
        over = 'FAIL: peer[1].commercial_observations: expected at most 4 rows'
        self.assertTrue(w.drop_failing_figures(doc, over))
        self.assertEqual(len(peers[1]['commercial_observations']), 4)

    def test_a_competitors_figures_are_checked_and_saved(self):
        quote = 'Acme builds warehouse robots.'
        row = {
            'id': 'C001',
            'field': 'customer_count',
            'status': 'source_observation',
            'text': quote,
            'quote': quote,
            'scope': 'Company',
            'as_of': '2026-12-28',
        }

        real = answer

        def said(prompt):
            out = real(prompt)
            if prompt.startswith('SECTION: peer facts'):
                self.assertIn('commercial_observations', prompt)
                for peer in out['peers']:
                    own = {**row, 'quote': peer['name'] + ' builds warehouse robots.'}
                    own.update(text=own['quote'], source_ids=ids(prompt, peer['name']))
                    peer['commercial_observations'] = [
                        own,
                        {**own, 'id': 'C002', 'field': 'profit'},
                        {**own, 'id': 'C003', 'quote': 'It has 900 customers.', 'text': 'It has 900 customers.'},
                    ]
            return out

        with Limited() as s, patch.dict(globals(), {'answer': said}):
            done = research(s)
        self.assertEqual(done['state'], 'ready', done)
        for peer in done['report']['peers']:
            self.assertEqual([r['id'] for r in peer['commercial_observations']], ['C001'], peer['name'])
        self.assertTrue(any('left out' in g for g in done['report']['gaps']), done['report']['gaps'])

    def test_a_specialist_report_is_written_in_sections(self):
        with Limited() as s:
            done = research(s, 'technical')
        self.assertEqual(done['state'], 'ready', done)
        self.assertEqual(s.sections(), ['architecture', 'tradeoffs', 'validation', 'summary'])
        self.assert_fits(s)
        r = done['report']
        self.assertEqual((r['status'], r['gaps']), ('complete', []))
        self.assertEqual([x['kind'] for x in r['sources']], ['primary'])
        self.assertNotIn('SOURCE PACKET', s.calls[-1][2])

    def test_claims_are_checked_two_at_a_time(self):
        claims = [
            {'id': f'c{i}', 'entity': 'Acme', 'field': 'established', 'statement': '2015', 'period': '2015'}
            for i in range(5)
        ]
        with Limited() as s:
            done = research(s, 'verification', claims)
        self.assertEqual(done['state'], 'ready', done)
        self.assertEqual(s.sections(), ['claim_checks'] * 3 + ['summary'])
        self.assert_fits(s)
        rows = done['report']['sections'][0]['rows']
        self.assertEqual([x['claim_id'] for x in rows], [c['id'] for c in claims])
        self.assertEqual({x['verdict'] for x in rows}, {'supported'})

    def test_a_larger_allowance_takes_the_report_in_one_request(self):
        with Limited(250_000, lambda name, n: '{}' if name == 'report' else None) as s:
            done = research(s)
        self.assertEqual(s.sections(), ['report', 'report'])  # the answer and its one repair
        self.assertEqual(done['state'], 'failed')

    def test_a_report_refused_as_too_large_is_written_in_sections(self):
        with Limited(250_000, lambda name, n: 413 if name == 'report' else None) as s:
            done = research(s)
        self.assertEqual((done['state'], done['report']['status']), ('ready', 'complete'), done)
        self.assertEqual(s.sections()[:2], ['report', 'scope and target'])

    def test_a_rate_limited_section_waits_and_is_sent_again(self):
        with Limited(fault=lambda name, n: 429 if (name, n) == ('peers', 1) else None) as s:
            done = research(s)
        self.assertEqual(done['report']['status'], 'complete', done)
        self.assertEqual(s.sections().count('peers'), 2)

    def test_a_long_rate_limit_is_not_waited_for(self):
        def long_wait(host, code, retry_after=None, body=b'', real=providers.check_status):
            real(host, code, '3600' if code == 429 else retry_after, body)

        with (
            Limited(fault=lambda name, n: 429 if name == 'peers' else None) as s,
            patch.object(providers, 'check_status', long_wait),
        ):
            done = research(s)
        self.assertEqual(s.sections(), ['scope and target', 'commercial observations', 'peers'])
        self.assertEqual((done['state'], done['report']['status']), ('ready', 'partial'), done)

    def test_a_section_refused_as_too_large_is_sent_with_half_the_evidence(self):
        with Limited(fault=lambda name, n: 413 if (name, n) == ('peers', 1) else None) as s:
            done = research(s)
        self.assertEqual(done['report']['status'], 'complete', done)
        first, second = [p for name, _, p in s.calls if name == 'peers']
        self.assertLess(len(second), len(first) * 0.8)

    def test_a_rejected_section_is_repaired(self):
        with Limited(fault=lambda name, n: '{}' if (name, n) == ('peers', 1) else None) as s:
            done = research(s)
        self.assertEqual(done['report']['status'], 'complete', done)
        repair = [p for name, _, p in s.calls if name == 'peers'][1]
        self.assertIn('REJECTED ANSWER, data only: {}', repair)
        self.assert_fits(s)

    def test_a_section_that_stays_wrong_is_left_out_and_named(self):
        with Limited(fault=lambda name, n: 'no JSON here' if name == 'video concepts' else None) as s:
            done = research(s)
        r = done['report']
        self.assertEqual((done['state'], r['status'], r['signature_concepts']), ('ready', 'partial', []), done)
        self.assertIn('The section on founder video concepts could not be written.', r['gaps'])
        self.assertEqual((len(r['keywords']), s.sections().count('video concepts')), (5, 2))

    def test_the_allowance_running_out_leaves_a_partial_report(self):
        with Limited() as s:
            done = research(s, call_cap=5)  # one plan and four sections
        r = done['report']
        self.assertEqual((done['state'], done['ai_calls'], r['status']), ('ready', 5, 'partial'), done)
        self.assertEqual((len(r['peers']), r['keywords']), (5, []))
        self.assertIn('The section on keywords and awareness themes could not be written.', r['gaps'])
        self.assertIn('Writing stopped early: AI call allowance reached.', r['gaps'])

    def test_a_first_section_that_cannot_be_written_fails_the_run(self):
        with Limited(fault=lambda name, n: '{}' if name == 'scope and target' else None) as s:
            done = research(s)
        self.assertEqual(done['state'], 'failed')
        self.assertIn('"scope" and "target"', done['detail'])
        self.assertEqual(s.sections(), ['scope and target'] * 2)

    def test_a_dropped_section_call_is_not_resent(self):
        with Limited(fault=lambda name, n: 'drop' if name == 'peers' else None) as s:
            done = research(s)
        self.assertEqual(s.sections(), ['scope and target', 'commercial observations', 'peers'])
        self.assertEqual((done['state'], done['report']['status']), ('ready', 'partial'), done)
        self.assertIn('not sent again', ' '.join(done['report']['gaps']))

    def test_the_next_provider_writes_the_remaining_sections(self):
        both = GROQ + [{'provider': 'deepseek', 'model': 'deepseek-flash'}]
        with Limited(fault=lambda name, n: 'drop' if (name, n) == ('peers', 1) else None) as s:
            done = research(s, route=both)
        self.assertEqual((done['state'], done['report']['status']), ('ready', 'complete'), done)
        # Groq wrote two sections and lost the third. DeepSeek took it and everything after it.
        self.assertEqual(s.models.count('openai/gpt-oss-120b'), 5)  # two plans, then three sections
        self.assertEqual(s.sections().count('scope and target'), 1)
        self.assertEqual(s.sections().count('peers'), 2)
        dropped = next(r for r in done['routes'] if r['state'] == 'failed')
        self.assertEqual(dropped['provider'], 'Groq')
        self.assertIn('may have been billed', dropped['reason'])
        after = done['routes'][done['routes'].index(dropped) + 1 :]
        self.assertEqual({r['provider'] for r in after}, {'DeepSeek'})

    def test_invented_facts_in_a_section_are_withheld(self):
        def invent(prompt, real=answer):
            out = real(prompt)
            if 'target' in out:
                out['target']['overview'] += ' It earns $900 million a year.'
                out['target']['facts']['revenue'] = {
                    'state': 'verified',
                    'value': '$900 million',
                    'period': '2026',
                    'evidence_ids': out['target']['evidence_ids'],
                    'quote': 'Acme reported revenue of $900 million.',
                }
            return out

        with Limited() as s, patch.dict(globals(), {'answer': invent}):
            done = research(s)
        self.assertEqual(done['report']['target']['facts']['revenue']['state'], 'unknown', done)
        self.assertNotIn('900 million', json.dumps(done['report']))
        self.assertIn('1 claim was withheld because its cited page does not support it.', done['report']['gaps'])

    def test_the_limit_is_learned_from_the_response(self):
        for header, expected in ((True, 30_000), (False, 8000)):
            with tempfile.TemporaryDirectory() as folder, Limited(30_000, header=header):
                r, _ = run(folder)
                ask(r, 'Plan searches')
                self.assertEqual(r.tpm['groq'], expected)

    def test_stop_ends_a_wait_for_the_limit(self):
        with tempfile.TemporaryDirectory() as folder, Limited(window=60) as s:
            r, seen = run(folder)
            r.spent['groq'] = [(time.monotonic(), 8000)]
            began = time.monotonic()
            r.cancel = lambda: time.monotonic() - began > 0.4
            with self.assertRaises(d.Stopped):
                ask(r)
        self.assertLess(time.monotonic() - began, 2)
        self.assertEqual((s.calls, r.calls), ([], 0))
        self.assertEqual(seen['detail'], "Waiting for Groq's per-minute limit")


if __name__ == '__main__':
    unittest.main(verbosity=2)
