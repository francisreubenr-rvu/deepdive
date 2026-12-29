import os, sys, tempfile, pathlib, unittest, json, subprocess, time, urllib.request, urllib.error
from unittest.mock import patch

BASE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / 'backend'))
import deepdive_engine as d
import director
import director_discovery
import retrieval


class Policy(unittest.TestCase):
    def test_price(self):
        model = {
            'id': 'a-free',
            'owned_by': 'opencode',
            'type': 'chat',
            'cost': {'text': {'input': {'price': 0, 'cache': {'read': 0}}, 'output': {'price': 0}}},
        }
        self.assertTrue(d.zero_price(model))
        import copy

        for mutate in (
            lambda m: m['cost']['text']['output'].update(price=0.1),
            lambda m: m['cost']['text']['input']['cache'].update(read=0.01),
            lambda m: m.update(id='paid'),
            lambda m: m.pop('cost'),
            lambda m: m.update(owned_by='opencode-go'),
            lambda m: m['cost'].update(multipliers=[2]),
            lambda m: m['cost']['text']['input'].update(price=False),
        ):
            x = copy.deepcopy(model)
            mutate(x)
            self.assertFalse(d.zero_price(x))

    def test_shared_limit(self):
        raw = json.dumps(
            {'type': 'error', 'error': {'type': 'provider.free-limit', 'status': 429, 'retryAfterMs': 3939000}}
        )
        with self.assertRaises(d.GlobalCapacity) as x:
            d.cli_result(raw)
        self.assertEqual(x.exception.retry_seconds, 3939)

    def test_model_limit(self):
        with self.assertRaises(d.Capacity):
            d.cli_result(json.dumps({'type': 'error', 'error': {'message': 'Model overloaded', 'status': 429}}))

    def test_tool_denial(self):
        with self.assertRaises(d.EngineError):
            d.cli_result(json.dumps({'type': 'tool_use', 'part': {}}))

    def test_source_binding(self):
        with self.assertRaises(ValueError):
            d.bind_sources({'evidence': [{'id': 'E9', 'url': 'https://example.com'}]}, {}, 'competitor', '2026-12-28')

    def test_key_protection(self):
        # Invented, in the shape of real ones. Built here so that no scanner takes them for live keys.
        run = 'a1B2c3D4e5F6g7H8i9J0k1L2'
        keys = ['tvly-dev-' + run, 'gsk_' + run * 3, 'sk-' + run, 'sk-proj-' + run + '_' + run, 'ghp_' + run]
        keys += ['Bearer ' + run, 'api_key=hunter2pass', 'API key: ' + run, run + run]
        paths = [
            d.safe_scope,
            retrieval._query,
            lambda v: director_discovery._public_label(v, 350),
            lambda v: director.plan_research('Acme', 'https://acme.com', v),
        ]
        for key in keys:
            self.assertFalse(d.query_ok('Acme ' + key), key)
            for check in paths:
                with self.subTest(key), self.assertRaises(ValueError):
                    check('Acme ' + key)

    def test_the_apps_own_keys_are_refused_in_any_shape(self):
        with patch.dict(os.environ, {'TAVILY_API_KEY': 'short-word'}), self.assertRaises(ValueError):
            d.safe_scope('Compare Acme short-word')

    def test_names_that_look_like_key_prefixes_are_accepted(self):
        names = ['SK-II', 'SK-Hynix', 'SK-On', 'sk-learn', 'Bearer Security', 'Bearer Brand Holdings', 'GSK-Vaccines']
        names += ['API key: pricing', 'sk-hynix-hbm4-memory-roadmap-for-2027-and-beyond-analysis']
        for name in names:
            with self.subTest(name):
                self.assertEqual(d.safe_scope(name), name)
                self.assertTrue(d.query_ok(name + ' revenue'))
                self.assertEqual(retrieval._query(name), name)
                self.assertEqual(director_discovery._public_label(name, 100), name)
                self.assertTrue(director.plan_research(name, 'https://acme.com', 'What is its revenue?'))
        self.assertTrue(director_discovery._url('https://www.sk-ii.com/products/sk-ii/essence'))

    def test_caps(self):
        self.assertEqual(d.limits({})['call_cap'], 12)
        for cap in (1, 20):
            self.assertEqual(d.limits({'call_cap': cap})['call_cap'], cap)
        for k, v in [('call_cap', 0), ('call_cap', 21), ('search_cap', 17), ('free_cap', True)]:
            with self.assertRaises(ValueError):
                d.limits({k: v})


class Server(unittest.TestCase):
    flags = ['--no-scheduler']
    keys = {'TAVILY_API_KEY': 'test-only-tavily', 'GROQ_API_KEY': 'test-only-groq'}
    use_free = True

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = cls.tmp.name
        env = {
            'HOME': root,
            'PATH': '/usr/bin:/bin',
            'DEEPDIVE_DATA_DIR': root + '/data',
            'SSL_CERT_FILE': '/etc/ssl/cert.pem',
            **cls.keys,
        }
        cls.p = subprocess.Popen(
            [
                sys.executable,
                '-B',
                '-u',
                str(BASE / 'tests/fixture_server.py'),
                str(BASE / 'backend'),
                '--port',
                '0',
                *cls.flags,
            ],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        line = cls.p.stdout.readline()
        assert line.startswith('FIELDWORK_READY '), line
        cls.url = 'http://127.0.0.1:' + line.split()[1]
        if cls.use_free:
            cls().api('/api/providers', {'providers': [], 'use_free': True})

    @classmethod
    def tearDownClass(cls):
        cls.p.terminate()
        cls.p.wait(timeout=10)
        cls.tmp.cleanup()

    def api(self, path, body=None):
        headers = {}
        if body is not None:
            headers = {
                'Content-Type': 'application/json',
                'Origin': self.url,
                'X-Research-Token': self.api('/api/config')['csrf'],
            }
        with urllib.request.urlopen(
            urllib.request.Request(
                self.url + path, data=None if body is None else json.dumps(body).encode(), headers=headers
            ),
            timeout=8,
        ) as r:
            return json.load(r)

    def run_job(self, brief, cap=12, **more):
        j = self.api(
            '/api/runs',
            {
                'company': 'Example Research',
                'website': 'example.com',
                'kind': 'competitor',
                'provider': 'deepdive',
                'research_brief': brief,
                'consent': True,
                'search_cap': 1,
                'free_cap': 10,
                'call_cap': cap,
                **more,
            },
        )
        for _ in range(240):
            j = self.api('/api/runs/' + j['id'])
            if j['state'] not in ('queued', 'running'):
                return j
            time.sleep(0.05)
        self.fail('job timeout')


class Integration(Server):
    def test_01_switch(self):
        j = self.run_job('CUSTOM EMPHASIS: synthetic request')
        self.assertEqual(j['state'], 'ready', j)
        self.assertEqual(j['ai_calls'], 1)
        self.assertEqual(j['free_calls'], 2)
        self.assertEqual([x['state'] for x in j['routes']], ['completed', 'limited', 'completed'])
        r = self.api('/api/runs/' + j['id'] + '/dossier.json')
        self.assertEqual(r['scope']['company'], 'Example Research')
        self.assertEqual(r['target']['facts']['revenue']['state'], 'unknown')

    def test_02_fallback(self):
        j = self.run_job('CUSTOM EMPHASIS: FORCE MODEL FAILURE')
        self.assertEqual(j['state'], 'ready', j)
        # One plan, then the five sections that a report with no peers has.
        self.assertEqual(j['ai_calls'], 6)
        self.assertEqual(j['routes'][-1]['provider'], 'Groq')

    def test_03_a_provider_turned_off_is_not_called(self):
        off = [{'id': 'groq', 'enabled': False}]
        self.api('/api/providers', {'providers': off, 'use_free': True})
        try:
            j = self.run_job('CUSTOM EMPHASIS: FORCE MODEL FAILURE')
        finally:
            self.api('/api/providers', {'providers': [{'id': 'groq', 'enabled': True}], 'use_free': True})
        self.assertEqual((j['state'], j['ai_calls'], j['route']), ('failed', 0, []), j)
        self.assertIn('No AI provider is available', j['detail'])

    def test_04_cap(self):
        j = self.run_job('CUSTOM EMPHASIS: FORCE MODEL FAILURE', 1)
        self.assertEqual(j['state'], 'failed', j)
        self.assertEqual(j['ai_calls'], 1)

    def test_06_invented_facts_are_not_reported(self):
        j = self.run_job('CUSTOM EMPHASIS: INVENT FACTS')
        self.assertEqual(j['state'], 'ready', j)
        r = self.api('/api/runs/' + j['id'] + '/dossier.json')
        self.assertEqual(
            [r['target']['facts'][k]['state'] for k in ('revenue', 'headcount', 'founder_bio')], ['unknown'] * 3
        )
        self.assertIn('3 claims were withheld because their cited pages do not support them.', r['gaps'])
        with urllib.request.urlopen(self.url + '/api/runs/' + j['id'] + '/dossier.md', timeout=8) as f:
            text = f.read().decode()
        for invented in ('900 million', '12,000', 'Jane Smith'):
            self.assertNotIn(invented, json.dumps(r))
            self.assertNotIn(invented, text)

    def test_04b_a_failed_groq_call_is_not_sent_again(self):
        j = self.run_job('CUSTOM EMPHASIS: FORCE MODEL FAILURE, FORCE GROQ FAILURE')
        self.assertEqual((j['state'], j['ai_calls']), ('failed', 2), j)  # one plan, one section

    def test_04c_a_rejected_answer_is_repaired_with_the_reason(self):
        j = self.run_job('CUSTOM EMPHASIS: FORCE ONE REPAIR')
        self.assertEqual(j['state'], 'ready', j)
        rejected = [r for r in j['routes'] if r['state'] == 'failed checks']
        self.assertEqual(len(rejected), 1)
        self.assertIn('revenue', rejected[0]['reason'])

    def test_05_block_legacy(self):
        for body in [
            {'company': 'X', 'provider': 'codex', 'consent': True},
            {'company': 'X', 'provider': 'opencode-deepseek', 'consent': True},
        ]:
            with self.assertRaises(urllib.error.HTTPError):
                self.api('/api/runs', body)
        with self.assertRaises(urllib.error.HTTPError):
            self.api('/api/evidence/synthesize', {})

    def test_08_a_report_is_complete_without_posts_or_videos(self):
        j = self.run_job('CUSTOM EMPHASIS: FULL REPORT')
        self.assertEqual((j['state'], j.get('report_status')), ('ready', 'complete'), j)
        r = self.api('/api/runs/' + j['id'] + '/dossier.json')
        self.assertEqual((len(r['peers']), r['gaps']), (5, []))
        self.assertEqual([p['social_posts'] + p['actual_videos'] for p in r['peers']], [[]] * 5)

    def test_10_a_stopped_run_is_deleted_with_what_it_left(self):
        j = self.run_job('CUSTOM EMPHASIS: synthetic request to delete')
        run = self.tmp.name + '/data/runs/' + j['id']
        before = self.api('/api/evidence/stats')['reports']
        self.assertEqual(self.api('/api/evidence/report/' + j['id'])['run_id'], j['id'])
        self.assertEqual(self.api('/api/runs/' + j['id'] + '/remove', {}), {'id': j['id'], 'deleted': True})
        self.assertFalse(os.path.exists(run))
        self.assertNotIn(j['id'], [x['id'] for x in self.api('/api/runs')])
        self.assertEqual(self.api('/api/evidence/stats')['reports'], before - 1)
        with self.assertRaises(urllib.error.HTTPError) as gone:
            self.api('/api/runs/' + j['id'] + '/remove', {})
        self.assertEqual(gone.exception.code, 404)

    def test_11_a_delete_is_refused(self):
        runs = pathlib.Path(self.tmp.name, 'data/runs')
        outside = pathlib.Path(self.tmp.name, 'outside')
        outside.mkdir()
        (outside / 'job.json').write_text('{"state": "ready"}')
        (runs / ('b' * 32)).symlink_to(outside)
        live = runs / ('c' * 32)
        live.mkdir()
        try:
            refused = [('b' * 32, 400), ('nothex', 404), ('..%2F..%2Foutside', 404), ('d' * 32, 404)]
            for state in ('queued', 'running'):
                (live / 'job.json').write_text(json.dumps({'id': live.name, 'state': state}))
                refused.append((live.name, 400))
                for id, code in refused:
                    with self.subTest(id=id, state=state), self.assertRaises(urllib.error.HTTPError) as no:
                        self.api('/api/runs/' + id + '/remove', {})
                    self.assertEqual(no.exception.code, code)
                refused = []
            self.assertTrue((outside / 'job.json').exists())
            self.assertTrue((live / 'job.json').exists())
        finally:
            (runs / ('b' * 32)).unlink()
            (live / 'job.json').unlink()
            live.rmdir()

    def test_09_the_data_use_warning_is_above_the_consent(self):
        with urllib.request.urlopen(self.url + '/', timeout=8) as f:
            page = f.read().decode()
        self.assertIn('may keep what you type here and use it to improve the model', page)
        self.assertIn('id="data-use" hidden', page)  # shown by the page only when free models are on
        self.assertLess(page.index('id="data-use"'), page.index('id="usage"'))


class Scheduler(Server):
    """The same server, started the way the app starts it."""

    flags = []

    def test_07_monitors_are_checked_on_their_own(self):
        added = self.api('/api/monitors', {'url': 'https://example.com/', 'consent': True})
        self.assertEqual((added['state'], added['last_checked_at']), ('pending', None))
        for _ in range(100):
            row = next(m for m in self.api('/api/monitors') if m['id'] == added['id'])
            if row['last_checked_at']:
                break
            time.sleep(0.05)
        self.assertEqual((row['state'], row['error']), ('baseline', None))


class ParentWatch(unittest.TestCase):
    def test_engine_exits_when_the_app_dies(self):
        parent_src = (
            'import subprocess, sys, time\n'
            'p = subprocess.Popen(sys.argv[1:], stdout=subprocess.PIPE, text=True)\n'
            'line = p.stdout.readline()\n'
            'print(p.pid, line.strip(), flush=True)\n'
            'time.sleep(60)\n'
        )
        with tempfile.TemporaryDirectory() as root:
            env = dict(
                os.environ,
                HOME=root,
                DEEPDIVE_DATA_DIR=root + '/data',
                DEEPDIVE_EXIT_WITH_PARENT='1',
            )
            parent = subprocess.Popen(
                [
                    sys.executable,
                    '-B',
                    '-c',
                    parent_src,
                    sys.executable,
                    '-B',
                    '-u',
                    str(BASE / 'tests/fixture_server.py'),
                    str(BASE / 'backend'),
                    '--port',
                    '0',
                    '--no-scheduler',
                ],
                env=env,
                stdout=subprocess.PIPE,
                text=True,
            )
            try:
                pid, ready = parent.stdout.readline().split(maxsplit=1)
                self.assertTrue(ready.startswith('FIELDWORK_READY '), ready)
                pid = int(pid)
                parent.kill()
                parent.wait(timeout=10)
                deadline = time.time() + 6
                while time.time() < deadline:
                    try:
                        os.kill(pid, 0)
                    except ProcessLookupError:
                        return
                    time.sleep(0.1)
                os.kill(pid, 9)
                self.fail('engine kept running after its parent died')
            finally:
                parent.kill()


if __name__ == '__main__':
    unittest.main(verbosity=2)
