"""Bring your own key: what each provider is sent, how an answer is read, what a failure does to the route,
searching with or without Tavily, and the settings behind it. Local servers stand in for every provider."""

import contextlib, http.client, http.server, json, os, pathlib, sys, tempfile, threading, time, unittest, urllib.error, urllib.request
from unittest.mock import patch

BASE = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(BASE / 'backend'), str(BASE / 'tests')]
import credentials
import deepdive_engine as d
import providers
import sections
from test_deepdive import Server
from test_engine import Provider, answer, page

IDS = list(providers.PROVIDERS)
MODELS = {p: providers.PROVIDERS[p]['model'] for p in IDS}
ENVS = {providers.PROVIDERS[p]['env']: p for p in IDS}


@contextlib.contextmanager
def keys(*pids, **more):
    """Stand-in keys for these providers only, so that no real one from the shell is read."""
    with patch.dict(os.environ):
        for name in credentials.STORED:
            os.environ.pop(name, None)
        os.environ.update({providers.PROVIDERS[p]['env']: 'test-only-' + p for p in pids}, **more)
        yield


def route(*pids):
    return [{'provider': p, 'model': MODELS[p]} for p in pids]


def said(pid, text, finish=True):
    """A successful answer in that provider's shape."""
    if pid == 'anthropic':
        return {
            'content': [{'type': 'thinking', 'thinking': ''}, {'type': 'text', 'text': text}],
            'stop_reason': 'end_turn' if finish else 'max_tokens',
            'usage': {'input_tokens': 5, 'output_tokens': 7},
        }
    return {
        'choices': [{'message': {'content': text}, 'finish_reason': 'stop' if finish else 'length'}],
        'usage': {'prompt_tokens': 5, 'completion_tokens': 7, 'total_tokens': 12},
    }


def searched(pid, sources):
    """A search answer in that provider's shape. The model's own words name a page that no search returned."""
    prose = 'Acme is great, see https://invented.example.com/'
    if pid == 'deepseek':
        rows = [{'type': 'url', 'url': u, 'title': 'T', 'snippet': 'S'} for u in sources]
        message = {
            'content': prose,
            'server_tool_calls': [{'calls': [{'type': 'deepseek_web_search', 'sources': rows}]}],
        }
        return {'choices': [{'message': message, 'finish_reason': 'stop'}]}
    if pid == 'openrouter':
        cites = [{'type': 'url_citation', 'url_citation': {'url': u, 'title': 'T', 'content': 'S'}} for u in sources]
        return {'choices': [{'message': {'content': prose, 'annotations': cites}, 'finish_reason': 'stop'}]}
    if pid == 'openai':
        action = {'type': 'search', 'sources': [{'type': 'url', 'url': u} for u in sources]}
        cites = [{'type': 'url_citation', 'url': sources[0], 'title': 'T'}]
        return {
            'output': [
                {'type': 'web_search_call', 'action': action},
                {'type': 'message', 'content': [{'type': 'output_text', 'text': prose, 'annotations': cites}]},
            ]
        }
    rows = [{'type': 'web_search_result', 'url': u, 'title': 'T', 'encrypted_content': 'x'} for u in sources]
    cite = {'type': 'web_search_result_location', 'url': sources[0], 'title': 'T', 'cited_text': 'S'}
    return {
        'content': [
            {'type': 'web_search_tool_result', 'content': rows},
            {'type': 'text', 'text': prose, 'citations': [cite]},
        ],
        'stop_reason': 'end_turn',
        'usage': {'input_tokens': 5, 'output_tokens': 7, 'server_tool_use': {'web_search_requests': 1}},
    }


class Fake:
    """Stands in for every provider host at once. reply(host, path, body) returns (status, object, headers),
    or None to drop the connection."""

    def __init__(self, reply):
        outer = self
        self.seen = []  # (host, path, headers, body)

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def answer_request(self):
                length = int(self.headers.get('Content-Length', 0))
                body = json.loads(self.rfile.read(length)) if length else None
                host = self.headers['X-Host']
                outer.seen.append((host, self.path, dict(self.headers), body))
                out = reply(host, self.path, body)
                if out is None:
                    self.close_connection = True
                    return
                status, value, extra = out
                data = json.dumps(value).encode()
                if status == 200 and body and body.get('stream'):
                    data = streamed(value)
                self.send_response(status)
                for k, v in extra.items():
                    self.send_header(k, v)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = answer_request

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def __enter__(self):
        port = self.server.server_port

        class Local(http.client.HTTPConnection):
            def __init__(self, host, timeout=None):
                super().__init__('127.0.0.1', port, timeout=timeout)
                self.real = host

            def request(self, method, url, body=None, headers={}):
                super().request(method, url, body, headers | {'X-Host': self.real})

        self.patch = patch.object(http.client, 'HTTPSConnection', Local)
        self.patch.start()
        return self

    def __exit__(self, *a):
        self.patch.stop()
        self.server.shutdown()
        self.server.server_close()


def streamed(whole):
    """A whole Chat Completions answer as the events of a stream, with its text in two parts."""
    choice = whole['choices'][0]
    text = choice['message']['content']
    parts = [{'choices': [{'delta': {'content': t}}]} for t in (text[:3], text[3:])]
    parts.append({'choices': [{'delta': {}, 'finish_reason': choice['finish_reason']}], 'usage': whole.get('usage')})
    return ''.join('data: ' + json.dumps(x) + '\n\n' for x in parts).encode() + b'data: [DONE]\n\n'


def pid_of(host):
    return next(p for p in IDS if providers.PROVIDERS[p]['host'] == host)


def ok(host, path, body):
    return 200, said(pid_of(host), '{"queries":[]}'), {}


def run(folder, *pids, **job):
    seen = {}
    j = {
        'route': route(*pids),
        'call_cap': 12,
        'free_cap': 1,
        'search_cap': 4,
        'research_brief': '',
        'as_of': '2026-12-28',
        **job,
    }
    return d.Run(j, lambda **kw: seen.update(kw), lambda: False, None, pathlib.Path(folder)), seen


class Requests(unittest.TestCase):
    def send(self, pid, model=None, effort='low'):
        with keys(pid), Fake(ok) as fake:
            out = providers.send(pid, model or MODELS[pid], 'SYS', 'ASK', 900, effort, 5, lambda: False)
        return out, fake.seen[0]

    def test_each_provider_gets_its_own_shape_and_answers_alike(self):
        expected = {
            'groq': ('api.groq.com', '/openai/v1/chat/completions', 'max_completion_tokens', 'reasoning_effort'),
            'deepseek': ('api.deepseek.com', '/chat/completions', 'max_tokens', 'reasoning_effort'),
            'openai': ('api.openai.com', '/v1/chat/completions', 'max_completion_tokens', 'reasoning_effort'),
            'anthropic': ('api.anthropic.com', '/v1/messages', 'max_tokens', 'output_config'),
            'gemini': (
                'generativelanguage.googleapis.com',
                '/v1beta/openai/chat/completions',
                'max_tokens',
                'reasoning_effort',
            ),
            'openrouter': ('openrouter.ai', '/api/v1/chat/completions', 'max_tokens', None),
        }
        for pid, (host, path, limit, effort) in expected.items():
            with self.subTest(pid):
                out, (got_host, got_path, headers, body) = self.send(pid)
                self.assertEqual((got_host, got_path, body[limit]), (host, path, 900))
                self.assertEqual(body['model'], MODELS[pid])
                self.assertEqual(body.get('stream'), True if pid == 'gemini' else None)
                if effort:
                    self.assertEqual(body[effort], {'effort': 'low'} if pid == 'anthropic' else 'low')
                else:
                    self.assertNotIn('reasoning', body)  # openrouter/auto picks its own
                if pid == 'anthropic':
                    self.assertEqual(headers['x-api-key'], 'test-only-anthropic')
                    self.assertEqual(headers['anthropic-version'], '2026-10-21')
                    self.assertNotIn('Authorization', headers)
                    self.assertEqual((body['system'], body['messages']), ('SYS', [{'role': 'user', 'content': 'ASK'}]))
                else:
                    self.assertEqual(headers['Authorization'], 'Bearer test-only-' + pid)
                    self.assertEqual([m['role'] for m in body['messages']], ['system', 'user'])
                self.assertEqual((out['text'], out['finish']), ('{"queries":[]}', 'stop'))
                self.assertEqual(out['usage'], {'input_tokens': 5, 'output_tokens': 7, 'total_tokens': 12})

    def test_a_custom_model_gets_no_effort_setting(self):
        for pid in IDS:
            body = self.send(pid, 'some-custom-model')[1][3]
            self.assertFalse({'reasoning', 'reasoning_effort', 'include_reasoning', 'output_config'} & set(body), pid)

    def test_deepseek_has_no_medium(self):
        self.assertEqual(self.send('deepseek', effort='medium')[1][3]['reasoning_effort'], 'high')

    def test_an_answer_that_ran_out_of_room_is_marked(self):
        for pid in IDS:
            with keys(pid), Fake(lambda *a: (200, said(pid, 'x', finish=False), {})):
                out = providers.send(pid, MODELS[pid], 'S', 'P', 10, 'low', 5, lambda: False)
            self.assertEqual(out['finish'], 'length', pid)


class Failures(unittest.TestCase):
    """What one provider's failure does to the run's route."""

    def walk(self, first, status, headers={}):
        def reply(host, path, body):
            if host != providers.PROVIDERS[first]['host']:
                return ok(host, path, body)
            return None if status == 'drop' else (status, {'error': {'message': 'secret detail'}}, headers)

        second = 'openai' if first != 'openai' else 'groq'
        with tempfile.TemporaryDirectory() as folder, keys(first, second), Fake(reply) as fake:
            r = run(folder, first, second)[0]
            r.walk(lambda pid: 'x', 'planning', 100)
        self.assertEqual([pid_of(x[0]) for x in fake.seen], [first, second], 'asked once each, never again')
        self.assertNotIn('secret', json.dumps(r.routes))
        self.assertEqual(r.routes[1]['state'], 'completed')
        return r.skipped == {first}, 'may have been billed' in r.routes[0]['reason']

    def test_each_kind_of_failure_and_where_it_leads(self):
        # (status, headers): (skipped for the rest of the run, may have been billed)
        cases = [
            (401, {}, True, False),
            (403, {}, True, False),
            (402, {}, True, False),
            (404, {}, True, False),
            (413, {}, False, False),
            (400, {}, False, False),
            (503, {}, False, False),
            (529, {}, False, False),
            (429, {'retry-after': '2'}, False, False),
            (429, {'retry-after': '3600'}, True, False),
            (429, {'retry-after': 'Fri, 01 Jan 2100 00:00:00 GMT'}, True, False),
            (500, {}, False, True),
            (502, {}, False, True),
            ('drop', {}, False, True),
        ]
        for status, headers, lasting, billed in cases:
            with self.subTest(status=status, headers=headers):
                self.assertEqual(self.walk('deepseek', status, headers), (lasting, billed))

    def test_an_anthropic_limit_without_a_wait_is_a_spend_cap(self):
        self.assertEqual(self.walk('anthropic', 429), (True, False))
        self.assertEqual(self.walk('groq', 429), (False, False))

    def test_a_provider_that_cannot_be_reached_hands_over(self):
        real = http.client.HTTPConnection.connect

        def connect(conn):
            if conn.real == 'api.deepseek.com':
                raise OSError
            real(conn)

        with tempfile.TemporaryDirectory() as folder, keys('deepseek', 'openai'), Fake(ok) as fake:
            with patch.object(http.client.HTTPSConnection, 'connect', connect, create=True):
                r = run(folder, 'deepseek', 'openai')[0]
                r.walk(lambda pid: 'x', 'planning', 100)
        self.assertEqual([x[0] for x in fake.seen], ['api.openai.com'])
        self.assertIn('Nothing was sent', r.routes[0]['reason'])

    def test_a_refused_provider_is_not_asked_again(self):
        def reply(host, path, body):
            return (401, {}, {}) if host == 'api.deepseek.com' else ok(host, path, body)

        with tempfile.TemporaryDirectory() as folder, keys('deepseek', 'openai'), Fake(reply) as fake:
            r = run(folder, 'deepseek', 'openai')[0]
            r.walk(lambda pid: 'x', 'planning', 100)
            r.walk(lambda pid: 'x', 'planning', 100)
        self.assertEqual([pid_of(x[0]) for x in fake.seen], ['deepseek', 'openai', 'openai'])

    def write(self, replies):
        """One report written by two providers, each answer taken from the list for its host."""

        def reply(host, path, body):
            out = replies[pid_of(host)].pop(0)
            return out if isinstance(out, tuple) or out is None else (200, said(pid_of(host), out), {})

        def validate(doc, packet):
            if 'fixed' not in doc:
                raise ValueError('not fixed')
            return doc

        with tempfile.TemporaryDirectory() as folder, keys('deepseek', 'openai'), Fake(reply) as fake:
            r = run(folder, 'deepseek', 'openai')[0]
            out = r.synth('TASK', validate)
            self.assertEqual((r.folder / 'draft.txt').read_text(), '{"fixed": 1}')
        return out, [pid_of(x[0]) for x in fake.seen], r

    def test_a_rejected_answer_gets_one_repair_then_the_next_provider(self):
        out, asked, _ = self.write({'deepseek': ['{}', '{}'], 'openai': ['{"fixed": 1}']})
        self.assertEqual((out, asked), ({'fixed': 1}, ['deepseek', 'deepseek', 'openai']))

    def test_a_possibly_billed_report_call_moves_on_without_a_resend(self):
        for failure in (None, (500, {}, {})):
            out, asked, r = self.write({'deepseek': [failure], 'openai': ['{"fixed": 1}']})
            self.assertEqual((out, asked), ({'fixed': 1}, ['deepseek', 'openai']))
            self.assertIn('may have been billed', r.routes[0]['reason'])

    def test_a_short_rate_limit_is_waited_for_only_by_the_last_provider(self):
        limit = (429, {}, {'retry-after': '0.05'})
        out, asked, _ = self.write({'deepseek': [limit], 'openai': [limit, '{"fixed": 1}']})
        self.assertEqual((out, asked), ({'fixed': 1}, ['deepseek', 'openai', 'openai']))

    def test_an_overloaded_provider_is_asked_again_only_when_it_is_the_last(self):
        busy = (503, {}, {})
        with patch.object(d, 'OVERLOAD_WAITS', (0.01, 0.01)):
            out, asked, _ = self.write({'deepseek': [busy], 'openai': [busy, busy, '{"fixed": 1}']})
            self.assertEqual((out, asked), ({'fixed': 1}, ['deepseek', 'openai', 'openai', 'openai']))
            with self.assertRaisesRegex(d.EngineError, 'overloaded'):
                self.write({'deepseek': [busy], 'openai': [busy] * 3})

    def silent(self, *pids, **job):
        """Gemini says nothing to its first request. Returns the run, who was asked, and its error."""
        asked = []

        def reply(host, path, body):
            asked.append(pid_of(host))
            if asked == ['gemini'] or job.get('always') and asked[-1] == 'gemini':
                time.sleep(1)
                return None
            return 200, said(pid_of(host), '{"fixed": 1}'), {}

        error = None
        with tempfile.TemporaryDirectory() as folder, keys(*pids), patch.object(providers, 'QUIET_SECONDS', 0.3):
            with Fake(reply):
                r = run(folder, *pids, **job)[0]
                try:
                    r.synth('TASK', lambda doc, packet: doc)
                except d.EngineError as exc:
                    error = str(exc)
        return r, asked, error

    def test_a_request_that_goes_silent_is_asked_once_more_within_the_approved_calls(self):
        r, asked, error = self.silent('gemini')
        self.assertEqual((asked, error, r.calls), (['gemini', 'gemini'], None, 2))
        self.assertEqual([x['state'] for x in r.routes], ['failed', 'completed'])
        self.assertIn('sent nothing', r.routes[0]['reason'])
        # Another provider takes over instead, and neither a second silence nor a spent allowance is asked again.
        self.assertEqual(self.silent('gemini', 'openai')[1], ['gemini', 'openai'])
        for job, calls in (({'always': True}, 2), ({'call_cap': 1}, 1)):
            r, asked, error = self.silent('gemini', **job)
            self.assertEqual(asked, ['gemini'] * calls)
            self.assertIn('sent nothing', error)

    def test_a_stream_that_keeps_talking_outlasts_the_quiet_limit_and_a_broken_one_is_not_resent(self):
        word = 'data: {"choices":[{"delta":{"content":"a"}}]}\n\n'
        end = 'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":1}}\n\n'
        send = lambda: providers.send('gemini', MODELS['gemini'], 'S', 'P', 900, 'low', 5, lambda: False)
        with keys('gemini'), patch.object(providers, 'QUIET_SECONDS', 0.6):
            with Provider(*[word, 0.3] * 4, end):
                out = send()
            self.assertEqual((out['text'], out['finish'], out['usage']), ('aaaa', 'stop', {'input_tokens': 1}))
            for script, words in (((word, 3), 'sent nothing.*not sent again'), ((word,), 'ended before')):
                with Provider(*script), self.assertRaisesRegex(d.EngineError, words) as caught:
                    send()
                self.assertNotIsInstance(caught.exception, providers.Silent)

    def test_pacing_is_kept_for_each_provider(self):
        with tempfile.TemporaryDirectory() as folder, keys('groq', 'deepseek'), patch.object(d, 'WINDOW', 0.4):
            with Fake(ok):
                r, seen = run(folder, 'groq', 'deepseek')
                self.assertEqual(r.tpm, {'groq': 8000, 'deepseek': None})
                r.spent['groq'] = [(time.monotonic(), 8000)]
                began = time.monotonic()
                r.chat('deepseek', 'x', 'planning', 100, 'low')
                self.assertLess(time.monotonic() - began, 0.3)
                r.chat('groq', 'x', 'planning', 100, 'low')
                self.assertGreaterEqual(time.monotonic() - began, 0.3)
                self.assertEqual(seen['detail'][:6], 'Groq p')

    def test_a_limit_stated_by_one_provider_is_not_applied_to_another(self):
        def reply(host, path, body):
            return 200, said(pid_of(host), 'x'), {'x-ratelimit-limit-tokens': '90000'}

        with tempfile.TemporaryDirectory() as folder, keys('openai', 'deepseek'), Fake(reply):
            r = run(folder, 'openai', 'deepseek')[0]
            r.chat('openai', 'x', 'planning', 100, 'low')
        self.assertEqual(r.tpm, {'openai': 90000, 'deepseek': None})


def whole(prompt, job):
    """A whole report, assembled the way the sections would have been, from the pages the prompt shows."""
    writer = sections.writer(job)
    # A repair note follows the packet, so read the first JSON value after its heading.
    packet = json.JSONDecoder().raw_decode(prompt.split('\nSOURCE PACKET: ')[1])[0]
    for step in writer.steps([]):
        text = step.prompt + '\nSOURCE PACKET: ' + json.dumps(packet)
        doc = writer.merge(step, answer(text))
        writer.accept(step, doc, doc)
    return writer.build(writer.doc, [], {y['id']: y for y in packet})


class Runs(unittest.TestCase):
    """A whole run through the app's own worker, with one provider's key and nothing else."""

    URLS = [f'https://acme.com/{i}' for i in range(3)]

    def research(self, pid, website='acme.com', readable=True, **more):
        with tempfile.TemporaryDirectory() as root:
            with patch.dict(os.environ, {'DEEPDIVE_DATA_DIR': root}):
                import workbench as w
            folder = pathlib.Path(root) / ('b' * 32)
            folder.mkdir()
            job = {
                'id': folder.name,
                'company': 'Acme',
                'website': website,
                'market': '',
                'kind': 'technical',
                'as_of': '2026-12-28',
                'state': 'queued',
                'route': route(pid),
                'call_cap': 12,
                'free_cap': 1,
                'search_cap': 8,
                'research_brief': '',
                **more,
            }
            (folder / 'job.json').write_text(json.dumps(job))

            def reply(host, path, body):
                if body.get('tools'):
                    return 200, searched(pid, self.URLS), {}
                prompt = body.get('input') or body['messages'][-1]['content']
                if prompt.startswith('SECTION: '):
                    out = answer(prompt)
                elif prompt.startswith('Plan '):
                    out = {'queries': ['Acme robots']}
                else:
                    out = whole(prompt, job)
                return 200, said(pid, json.dumps(out)), {}

            def fetch(url):
                if not readable:
                    raise d.monitoring.MonitorError('blocked')
                return page('https://acme.com/')

            with (
                keys(pid),
                Fake(reply) as fake,
                patch.object(w, 'RUNS', pathlib.Path(root)),
                patch.object(w.base, 'RUNS', pathlib.Path(root)),
                patch.object(d, 'binary', lambda: None),
                patch.object(d, 'WINDOW', 0.05),
                patch.object(d.monitoring, 'fetch_public_text', fetch),
            ):
                w.deepdive_worker(job['id'])
            done = json.loads((folder / 'job.json').read_text())
            report = folder / 'dossier.json'
            done['report'] = json.loads(report.read_text()) if done['state'] == 'ready' else None
            receipts = folder / 'source-receipts.json'
            done['receipts'] = json.loads(receipts.read_text()) if receipts.exists() else []
        return done, fake.seen

    def test_any_one_key_writes_a_report(self):
        for pid in IDS:
            with self.subTest(pid):
                done, seen = self.research(pid)
                self.assertEqual(done['state'], 'ready', done)
                self.assertEqual({x[0] for x in seen}, {providers.PROVIDERS[pid]['host']})
                gaps = done['report']['gaps']
                self.assertEqual(d.NO_SEARCH in gaps, not providers.PROVIDERS[pid]['search'], gaps)
                if not providers.PROVIDERS[pid]['search']:
                    self.assertEqual((done['searches'], done['report']['status']), (0, 'partial'))
                    self.assertEqual([x['url'] for x in done['receipts']], ['https://acme.com/'])

    def test_a_providers_search_is_read_and_its_pages_are_opened(self):
        for pid in ('deepseek', 'openrouter', 'openai', 'anthropic'):
            with self.subTest(pid):
                done, seen = self.research(pid, website='')
                tools = [x for x in seen if x[3].get('tools')]
                kind = tools[0][3]['tools'][0]['type']
                self.assertIn('web_search', kind)
                # One request for each round, carrying all of its queries.
                self.assertIn(len(tools), (1, 2))
                self.assertEqual(sum(r['purpose'] == 'web search' for r in done['routes']), len(tools))
                self.assertEqual([r['state'] for r in done['routes']], ['completed'] * len(done['routes']))
                self.assertEqual(tools[0][1], '/v1/responses' if pid == 'openai' else providers.PROVIDERS[pid]['chat'])
                self.assertEqual([x['url'] for x in done['receipts']], self.URLS)
                self.assertEqual({x['access'] for x in done['receipts']}, {'observed'})
                self.assertNotIn('invented', json.dumps(done['receipts']))
                self.assertGreaterEqual(done['searches'], 1)
                self.assertLessEqual(done['searches'], 8)

    def test_search_results_that_cannot_be_opened_are_leads_only(self):
        done, _ = self.research('deepseek', website='', readable=False)
        self.assertEqual({x['access'] for x in done['receipts']}, {'metadata'})
        # The written rows cite those leads as if they had read them, so the report is refused.
        self.assertEqual(done['state'], 'failed', done)

    def test_given_addresses_stand_in_for_search(self):
        done, _ = self.research('groq', website='', source_urls=['https://acme.com/about'])
        self.assertEqual(done['state'], 'ready', done)
        self.assertEqual([x['url'] for x in done['receipts']], ['https://acme.com/about'])
        done, seen = self.research('groq', website='', readable=False, source_urls=['https://acme.com/about'])
        self.assertEqual((done['state'], len(seen)), ('failed', 0), done)
        self.assertIn('none of the given addresses could be read', done['detail'])


class Settings(unittest.TestCase):
    def test_choices_are_saved_and_read_back(self):
        with tempfile.TemporaryDirectory() as folder, keys('openai', 'groq'):
            self.assertEqual(providers.load_settings(folder), providers.defaults())
            self.assertEqual(
                [r['provider'] for r in providers.route(providers.load_settings(folder))], ['groq', 'openai']
            )
            rows = [{'id': 'openai', 'enabled': True, 'model': 'gpt-x'}, {'id': 'groq', 'enabled': False}]
            providers.save_settings(folder, {'providers': rows, 'use_free': True})
            s = providers.load_settings(folder)
            self.assertEqual(s['order'][:2], ['openai', 'groq'])
            self.assertEqual(providers.route(s), [{'provider': 'openai', 'model': 'gpt-x'}])
            self.assertIs(s['use_free'], True)
            for bad in (
                {'providers': [{'id': 'evil', 'enabled': True}], 'use_free': False},
                {'providers': [{'id': 'groq', 'enabled': True, 'host': 'evil.com'}], 'use_free': False},
                {'providers': [{'id': 'groq', 'enabled': True, 'model': 'a b'}], 'use_free': False},
                {'providers': [{'id': 'groq', 'enabled': 'yes'}], 'use_free': False},
                {'providers': [], 'use_free': 1},
            ):
                with self.assertRaises(ValueError):
                    providers.save_settings(folder, bad)
            (pathlib.Path(folder) / 'providers.json').write_text('{broken')
            self.assertEqual(providers.load_settings(folder), providers.defaults())

    def test_a_key_is_tested_without_spending_tokens(self):
        def reply(host, path, body):
            self.assertIsNone(body)
            return 200, {'data': [{'id': 'models/model-a'}, {'id': 'Not A Model'}]}, {}

        for pid in IDS:
            with self.subTest(pid), keys(pid), Fake(reply) as fake:
                out = providers.check_key(pid)
            self.assertEqual((out['ok'], out['models']), (True, ['model-a']))
            paths = [x[1] for x in fake.seen]
            expected = [providers.PROVIDERS[pid]['models']]
            # OpenRouter lists models without a key, so the key itself is checked first.
            self.assertEqual(paths, (['/api/v1/key'] if pid == 'openrouter' else []) + expected)

    def test_a_bad_key_is_explained_in_plain_words(self):
        for status, words in ((401, 'rejected'), (400, 'refused'), (402, 'no credit'), (500, 'could not be reached')):
            with keys('groq'), Fake(lambda *a: (status, {'error': 'secret detail'}, {})):
                out = providers.check_key('groq')
            self.assertFalse(out['ok'])
            self.assertIn(words, out['reason'])
            self.assertNotIn('secret', json.dumps(out))
        with keys(), Fake(ok) as fake:
            self.assertIn('No key', providers.check_key('groq')['reason'])
        self.assertEqual(fake.seen, [])


class Google(unittest.TestCase):
    """Google says why it refused a key. We answer in our own words, and repeat neither its words nor the key."""

    CASES = (
        (400, 'Please pass a valid API key', '', 'not valid'),
        (400, 'Invalid Auth key.', '', 'not valid'),
        (400, 'x', 'API_KEY_INVALID', 'not valid'),
        (401, 'x', '', 'can take a minute'),
        (402, 'x', '', 'prepaid credit'),
        (403, 'x', 'API_KEY_ANDROID_APP_BLOCKED', 'Android app'),
        (403, 'x', 'API_KEY_SERVICE_BLOCKED', 'other services'),
        (403, 'x', 'API_KEY_HTTP_REFERRER_BLOCKED', 'website'),
        (403, 'x', 'SERVICE_DISABLED', 'API is off'),
        (403, 'FREE_TIER_VERIFICATION_REQUIRED', '', 'Verify a phone'),
        (403, 'Your API key was reported as leaked.', '', 'leaked'),
        (403, 'This API method requires billing to be enabled.', '', 'billing problem'),
        (403, 'Your project has been denied access.', '', 'another project'),
        (403, 'x', '', 'AIza key'),
    )

    def fail(self, status, message, reason, listed=False):
        error = {'code': status, 'message': message + ' PROVIDER-TEXT test-only-gemini', 'status': 'X'}
        if reason:
            error['details'] = [{'reason': reason}]
        value = [{'error': error}] if listed else {'error': error}
        return lambda *a: (status, value, {})

    def test_each_cause_gets_its_own_sentence(self):
        for listed in (False, True):
            for status, message, reason, words in self.CASES:
                with self.subTest(words, listed=listed), keys('gemini'):
                    with Fake(self.fail(status, message, reason, listed)):
                        out = providers.check_key('gemini')
                        with self.assertRaises(providers.Refused) as caught:
                            providers.send('gemini', MODELS['gemini'], 'SYS', 'ASK', 900, 'low', 5, lambda: False)
                    self.assertIs(type(caught.exception), providers.NoCredit if status == 402 else providers.BadKey)
                    self.assertTrue(caught.exception.lasting)
                    self.assertEqual(out['reason'], str(caught.exception))
                    self.assertIn(words, out['reason'])
                    for leak in ('PROVIDER-TEXT', 'test-only-gemini'):
                        self.assertNotIn(leak, json.dumps(out))

    def test_an_ordinary_bad_request_is_not_called_a_bad_key(self):
        with keys('gemini'), Fake(self.fail(400, 'Unknown field.', '')):
            with self.assertRaises(providers.Refused) as caught:
                providers.send('gemini', MODELS['gemini'], 'SYS', 'ASK', 900, 'low', 5, lambda: False)
        self.assertIs(type(caught.exception), providers.Refused)

    def test_an_unreadable_explanation_still_refuses_the_key(self):
        for value in ('<html>', [], {'error': 'text'}, {'error': {'details': 5}}):
            with self.subTest(str(value)), keys('gemini'), Fake(lambda *a: (403, value, {})):
                self.assertIn('Google refused access', providers.check_key('gemini')['reason'])

    def test_no_other_providers_words_are_read(self):
        with keys('groq'), Fake(self.fail(400, 'Please pass a valid API key', 'API_KEY_INVALID')):
            self.assertIn('refused the request', providers.check_key('groq')['reason'])


class WriteRoom(unittest.TestCase):
    def test_a_whole_report_leaves_each_provider_room_to_reason(self):
        for pid, p in providers.PROVIDERS.items():
            total = d.SYNTH_TOKENS + p['write_room']
            self.assertLessEqual(total, p['max_output'] or total, pid)
        # DeepSeek reasoned through a 24,000 token ceiling in a real run and returned nothing usable.
        self.assertEqual(d.SYNTH_TOKENS + providers.PROVIDERS['deepseek']['write_room'], 64000)

    def test_reasoning_tokens_are_recorded(self):
        raw = {'prompt_tokens': 5, 'completion_tokens': 9, 'completion_tokens_details': {'reasoning_tokens': 7}}
        self.assertEqual(providers._usage(raw, 'prompt_tokens', 'completion_tokens')['reasoning_tokens'], 7)


class Credentials(unittest.TestCase):
    def test_every_providers_key_shape_is_refused(self):
        run_ = 'a1B2c3D4e5F6g7H8i9J0k1L2'
        for text in (
            'sk-ant-api03-ab1-cd2_ef3-gh4_ij5-kl6',
            'sk-or-v1-0123456789abcdef0123456789abcdef',
            'AIza' + 'Sy' + run_ + 'Zz9Yy8',
            'sk-proj-' + run_,
            'AQ.' + run_,
        ):
            with self.subTest(text[:6]):
                self.assertTrue(credentials.found('Acme ' + text))

    def test_the_apps_own_keys_are_refused_in_any_shape(self):
        for name in ENVS:
            with keys(), patch.dict(os.environ, {name: 'short-word'}):
                self.assertTrue(credentials.found('Compare Acme short-word'), name)

    def test_names_are_still_accepted(self):
        for name in (
            'SK-II',
            'SK-Or Holdings',
            'sk-ant-colony-optimisation-research-methods',
            'Aizawa Group',
            'AQ. The',
        ):
            self.assertFalse(credentials.found(name), name)


class ProviderServer(Server):
    use_free = False

    def refused(self, path, body):
        try:
            self.api(path, body)
        except urllib.error.HTTPError as exc:
            return exc.code, json.load(exc)['error']
        self.fail('accepted')


class DeepSeekOnly(ProviderServer):
    keys = {'DEEPSEEK_API_KEY': 'test-only-deepseek'}

    def test_a_report_without_tavily_uses_the_providers_search(self):
        j = self.run_job('CUSTOM EMPHASIS: synthetic request')
        self.assertEqual(j['state'], 'ready', j)
        self.assertEqual(j['route'], [{'provider': 'deepseek', 'model': 'deepseek-flash'}])
        self.assertEqual([r['purpose'] for r in j['routes']], ['planning', 'web search', 'synthesis'])
        self.assertEqual((j['ai_calls'], j['searches'], j['free_calls']), (3, 1, 0))
        report = self.api('/api/runs/' + j['id'] + '/dossier.json')
        self.assertNotIn(d.NO_SEARCH, report['gaps'])

    def test_settings_never_return_a_key(self):
        rows = [{'id': 'deepseek', 'enabled': True, 'model': 'deepseek-v4-pro'}]
        saved = self.api('/api/providers', {'providers': rows, 'use_free': False})
        try:
            read = self.api('/api/providers')
            self.assertEqual(saved, read)
            row = read['providers'][0]
            self.assertEqual((row['id'], row['model'], row['key_present']), ('deepseek', 'deepseek-v4-pro', True))
            self.assertEqual(sum(p['key_present'] for p in read['providers']), 1)
            tested = self.api('/api/providers/test', {'id': 'deepseek'})
            self.assertEqual((tested['ok'], tested['models']), (True, ['openai/gpt-oss-120b']))
            for out in (read, tested, self.api('/api/config'), self.api('/api/runner/preflight')):
                self.assertNotIn('test-only', json.dumps(out))
        finally:
            rows[0]['model'] = 'deepseek-flash'
            self.api('/api/providers', {'providers': rows, 'use_free': False})
        self.assertEqual(self.refused('/api/providers/test', {'id': 'https://evil.com'})[0], 400)
        request = urllib.request.Request(self.url + '/api/providers', data=b'{}', headers={'Origin': self.url})
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(caught.exception.code, 403)

    def test_a_run_saved_by_the_groq_version_still_opens(self):
        folder = pathlib.Path(self.tmp.name) / 'data/runs' / ('c' * 32)
        folder.mkdir(parents=True)
        old = {
            'id': folder.name,
            'company': 'Old Co',
            'created': '2026-01-01T00:00:00+00:00',
            'state': 'failed',
            'provider': 'deepdive',
            'groq_model': 'openai/gpt-oss-120b',
            'groq_cap': 12,
            'groq_calls': 3,
            'allow_fallback': True,
        }
        (folder / 'job.json').write_text(json.dumps(old))
        self.assertEqual(self.api('/api/runs/' + folder.name)['groq_calls'], 3)
        self.assertIn(folder.name, [j['id'] for j in self.api('/api/runs')])


class NoSearch(ProviderServer):
    keys = {'GEMINI_API_KEY': 'test-only-gemini'}
    BODY = {'company': 'Example Research', 'kind': 'competitor', 'consent': True}

    def test_a_run_with_nothing_to_read_is_refused_in_a_clear_sentence(self):
        code, words = self.refused('/api/runs', self.BODY)
        self.assertEqual((code, words), (400, d.NEEDS_SEARCH))
        for bad in (['http://example.com/'], ['https://127.0.0.1/'], ['https://example.com/'] * 11, 'x'):
            self.assertEqual(self.refused('/api/runs', {**self.BODY, 'source_urls': bad})[0], 400, bad)

    def test_the_official_website_is_enough_and_the_gap_is_stated(self):
        j = self.run_job('CUSTOM EMPHASIS: synthetic request')
        self.assertEqual(j['state'], 'ready', j)
        report = self.api('/api/runs/' + j['id'] + '/dossier.json')
        self.assertEqual((report['status'], report['gaps'][0]), ('partial', d.NO_SEARCH))


class NoKey(ProviderServer):
    keys = {'TAVILY_API_KEY': 'test-only-tavily'}

    def test_a_run_needs_a_provider_or_free_models(self):
        code, words = self.refused('/api/runs', NoSearch.BODY)
        self.assertEqual(code, 400)
        self.assertIn('Add an AI provider key', words)
        self.assertEqual(self.api('/api/runner/preflight')['status'], 'keys_required')


if __name__ == '__main__':
    unittest.main(verbosity=2)
