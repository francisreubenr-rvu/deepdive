"""Calls to Grok and the repair of answers that fail the checks. A local server stands in for the provider."""

import http.client, http.server, json, pathlib, sys, tempfile, threading, time, unittest
from unittest.mock import patch

BASE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / 'backend'))
import deepdive_engine as d

ANSWER = {
    'status': 'completed',
    'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': '{"queries":[]}'}]}],
    'usage': {
        'input_tokens': 5,
        'output_tokens': 7,
        'total_tokens': 12,
        'output_tokens_details': {'reasoning_tokens': 4},
    },
}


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
                self.send_header('Content-Type', 'text/event-stream')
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
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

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


def event(kind, **more):
    return 'event: ' + kind + '\ndata: ' + json.dumps({'type': kind, **more}) + '\n\n'


def run(folder, **job):
    seen = {}
    j = {
        'grok_model': 'grok-4.7',
        'grok_cap': 4,
        'free_cap': 4,
        'search_cap': 2,
        'allow_fallback': True,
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


class GrokCalls(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_a_slow_answer_is_read_to_the_end(self):
        """Longer than the socket would sit silent before: progress events, a pause, then the answer."""
        with Provider(
            event('response.created'),
            ': ping\n\n',
            0.6,
            event('response.output_text.delta', delta='x'),
            0.6,
            event('response.completed', response=ANSWER),
        ) as p:
            r, _ = run(self.tmp.name)
            self.assertEqual(r.grok('Plan', 'planning', 1600), '{"queries":[]}')
        self.assertIs(p.bodies[0]['stream'], True)
        self.assertIs(p.bodies[0]['store'], False)
        self.assertEqual(r.usage, [{'input_tokens': 5, 'output_tokens': 7, 'total_tokens': 12, 'reasoning_tokens': 4}])

    def test_reasoning_is_limited_only_where_the_model_accepts_it(self):
        for model, purpose, effort in (
            ('grok-4.7', 'planning', {'effort': 'low'}),
            ('grok-4.7', 'fallback synthesis', {'effort': 'medium'}),
            ('grok-3-mini-x', 'planning', None),
        ):
            with Provider(event('response.completed', response=ANSWER)) as p:
                run(self.tmp.name, grok_model=model)[0].grok('x', purpose, 100)
            self.assertEqual(p.bodies[0].get('reasoning'), effort)

    def test_the_whole_call_has_a_deadline(self):
        with Provider(event('response.created'), 20) as p, patch.object(d, 'PLAN_SECONDS', 0.5):
            start = time.monotonic()
            with self.assertRaisesRegex(d.EngineError, 'did not finish.*not sent again'):
                run(self.tmp.name)[0].grok('x', 'planning', 100)
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(len(p.bodies), 1)

    def test_stop_ends_a_call_in_progress(self):
        with Provider(event('response.created'), 20):
            r, _ = run(self.tmp.name)
            began = time.monotonic()
            r.cancel = lambda: time.monotonic() - began > 0.4
            with self.assertRaises(d.Stopped):
                r.grok('x', 'planning', 100)
        self.assertLess(time.monotonic() - began, 5)

    def test_a_dropped_connection_is_reported_and_not_resent(self):
        with Provider(event('response.created'), event('response.output_text.delta', delta='x')) as p:
            with self.assertRaisesRegex(d.EngineError, 'ended before its answer was complete.*not sent again'):
                run(self.tmp.name)[0].grok('x', 'planning', 100)
        self.assertEqual(len(p.bodies), 1)

    def test_provider_outcomes(self):
        for step, kind, words in (
            (event('response.incomplete', response={'status': 'incomplete'}), d.Capacity, 'before finishing'),
            (event('response.failed', response={'status': 'failed'}), d.EngineError, 'could not complete'),
            (event('error', message='secret detail'), d.EngineError, 'reported an error'),
        ):
            with Provider(step), self.assertRaisesRegex(kind, words) as caught:
                run(self.tmp.name)[0].grok('x', 'planning', 100)
            self.assertNotIn('secret', str(caught.exception))
        for status, kind in ((429, d.Capacity), (402, d.GlobalCapacity), (401, d.EngineError), (500, d.EngineError)):
            with Provider('', status=status) as p, self.assertRaises(kind):
                run(self.tmp.name)[0].grok('x', 'planning', 100)
            self.assertEqual(len(p.bodies), 1)

    def test_a_connection_that_never_opens_sends_nothing(self):
        with patch.object(d.http.client.HTTPSConnection, 'connect', side_effect=OSError) as connect:
            with self.assertRaisesRegex(d.EngineError, 'Nothing was sent'):
                run(self.tmp.name)[0].grok('x', 'planning', 100)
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
            r.grok = lambda prompt, *a: prompts.append(prompt) or answer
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

    def synth(self, workers, grok=(), **job):
        prompts, calls = [], []

        def worker(model, prompt, cancel, hook):
            prompts.append(prompt)
            out = workers[len(prompts) - 1]
            if isinstance(out, Exception):
                raise out
            return out

        def answer(prompt, purpose, maximum):
            r.grok_calls += 1
            r.routes.append({'state': 'reserved'})
            calls.append(prompt)
            out = grok[len(calls) - 1]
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
            r.models, r.grok, self.run_ = ['a-free', 'b-free'], answer, r
            try:
                return r.synth('TASK', validate), prompts, calls
            except d.EngineError as exc:
                return exc, prompts, calls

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

    def test_grok_repairs_its_own_answer_once(self):
        out, _, calls = self.synth(['{}', '{}'], ['{"draft": 2}', '{"fixed": 1}'])
        self.assertEqual((out, len(calls)), ({'fixed': 1}, 2))
        self.assertIn('{"draft": 2}', calls[1])
        out, _, calls = self.synth(['{}', '{}'], ['{}', '{}'])
        self.assertEqual(len(calls), 2)
        self.assertIn('target.facts.revenue: missing field', str(out))

    def test_grok_is_not_called_again_after_a_failed_call(self):
        out, _, calls = self.synth(['{}', '{}'], [d.EngineError('timed out'), '{"fixed": 1}'])
        self.assertEqual((str(out), len(calls)), ('timed out', 1))

    def test_the_grok_allowance_still_holds(self):
        out, _, calls = self.synth(['{}', '{}'], ['{}', '{"fixed": 1}'], grok_cap=1)
        self.assertEqual(len(calls), 1)
        out, _, calls = self.synth(['{}', '{}'], ['{"fixed": 1}'], allow_fallback=False)
        self.assertEqual(calls, [])
        self.assertIn('not authorized', str(out))


if __name__ == '__main__':
    unittest.main(verbosity=2)
