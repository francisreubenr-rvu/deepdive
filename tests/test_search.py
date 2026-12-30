"""Two rounds of searching, what the writer is given to read, and what it is told it can do."""

import json, os, pathlib, re, sys, tempfile, unittest
from unittest.mock import patch

BASE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / 'backend'))
import deepdive_engine as d
import factcheck
import passages
import pipelines
import providers
import server

# Stand-in keys, so that no real one from the shell is read.
KEYS = {name: '' for name in d.credentials.STORED} | {'GROQ_API_KEY': 'test-only-groq', 'TAVILY_API_KEY': 'test-only'}

WEATHER = ' '.join(f'Paragraph {i} describes the weather in town at some length.' for i in range(900))
PLAN = [f'Acme topic {i}' for i in range(8)]
AGAIN = '{"peers": ["Bolt Robotics", "Imaginary Rival"], "missing": ["revenue"], "queries": ["Bolt Robotics revenue"]}'

COMPETES = 'Acme competes with Bolt Robotics. Both companies build robots for warehouses.'


class Research:
    """One run with a scripted planner, search provider and web."""

    def __init__(
        self,
        again=AGAIN,
        plan=None,
        page=lambda url: COMPETES,
        fail=(),
        refuse=d.Capacity('limit'),
        planner=None,
        **job,
    ):
        self.asked, self.opened, self.groq = [], [], []
        self.seen = {}
        j = {
            'company': 'Acme',
            'website': 'acme.com',
            'market': '',
            'kind': 'competitor',
            'route': [{'provider': 'groq', 'model': 'openai/gpt-oss-120b'}],
            'call_cap': 12,
            'free_cap': 4,
            'search_cap': 8,
            'research_brief': '',
            'as_of': '2026-12-28',
            **job,
        }

        def stream(host, path, body, headers, seconds, cancel):
            prompt = body['messages'][1]['content']
            self.groq.append(prompt)
            if planner:
                raise planner
            text = again if len(self.groq) > 1 else json.dumps({'queries': plan or PLAN})
            if isinstance(text, Exception):
                raise text
            return {'choices': [{'message': {'content': text}, 'finish_reason': 'stop'}]}, None

        def search(host, path, body=None, *a, **k):
            q = body['query']
            self.asked.append(q)
            if len(self.asked) in fail:
                raise refuse
            name = q.lower().replace(' ', '-')
            return {
                'results': [{'url': f'https://{name}.com/{i}', 'title': q, 'content': 'Lead ' + q} for i in range(5)]
            }

        def fetch(url):
            self.opened.append(url)
            return page(url)

        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(os.environ, KEYS),
            patch.object(d, 'binary', lambda: None),
            patch.object(d, 'WINDOW', 0.05),
            patch.object(providers, 'http_chat', stream),
            patch.object(d, 'http_json', search),
            patch.object(d.monitoring, 'fetch_public_text', fetch),
        ):
            self.run = d.Run(j, lambda **kw: self.seen.update(kw), lambda: False, None, pathlib.Path(folder))
            self.error = None
            try:
                self.run.collect(self.run.plan())
            except d.EngineError as exc:
                self.error = exc


class Failures(unittest.TestCase):
    """A person who has never seen an HTTP status has to know what to do next."""

    def test_each_search_failure_names_its_own_cause(self):
        for refuse, words in (
            (providers.BadKey('x'), 'did not accept its key'),
            (providers.Unreachable('x'), 'internet connection'),
            (providers.Refused('api.tavily.com returned HTTP 432.'), 'allowance is used up'),
            (providers.RateLimited('x'), 'limiting searches'),
            (d.EngineError('x'), 'did not answer'),
        ):
            error = str(Research(fail=range(1, 9), refuse=refuse, website='').error)
            self.assertIn(words, error)
            self.assertIn('Tavily', error)

    def test_no_search_is_spent_when_no_provider_could_write_the_report(self):
        r = Research(planner=providers.BadKey('api.groq.com rejected authentication or access.'))
        self.assertEqual((str(r.error), r.asked), ('Groq rejected this key.', []))

    def test_a_passing_planning_failure_still_searches(self):
        r = Research(planner=d.EngineError('x'))
        self.assertIsNone(r.error)
        self.assertTrue(r.asked)


class TwoRounds(unittest.TestCase):
    def test_competitors_found_in_the_first_round_are_searched_in_the_second(self):
        r = Research()
        self.assertIsNone(r.error)
        self.assertEqual(r.asked[:5], PLAN[:4] + ['Bolt Robotics revenue'])
        self.assertIn('competes with Bolt Robotics', r.groq[1])
        self.assertEqual(r.run.peers, ['Bolt Robotics'], 'a name that is on no page is not carried forward')

    def test_both_plans_ask_for_more_than_news(self):
        first, second = Research().groq[:2]
        for prompt in (first, second):
            for wanted in ('interviews', 'videos or podcasts', 'Reddit', 'Hacker News'):
                self.assertIn(wanted, prompt)

    def test_a_competitors_home_page_is_opened_without_a_search(self):
        found = {'peers': ['Bolt Robotics'], 'sites': ['https://www.boltrobotics.com'], 'queries': ['Bolt revenue']}
        r = Research(again=json.dumps(found))
        self.assertIn('https://www.boltrobotics.com/', r.opened)
        self.assertEqual((len(r.asked), r.run.calls), (8, 2))

    def test_only_the_bare_site_of_a_named_competitor_is_accepted(self):
        names = ['Bolt Robotics', 'monday.com', 'Asana']
        for good in ('https://boltrobotics.com', 'https://monday.com/', 'https://www.asana.co.uk'):
            self.assertIsNotNone(d.peer_site(good, names), good)
        for bad in (
            'https://evil.com',
            'https://asana.evil.com',
            'https://secret.asana.com',
            'https://asana.com/secret',
            'https://asana.com/?q=secret',
            'http://asana.com',
            'https://127.0.0.1',
            'not an address',
            None,
            7,
        ):
            self.assertIsNone(d.peer_site(bad, names), bad)

    def test_the_approved_limits_hold(self):
        r = Research(again=json.dumps({'peers': [], 'queries': [f'Bolt fact {i}' for i in range(30)]}))
        self.assertEqual((len(r.asked), r.run.searches, r.run.calls), (8, 8, 2))
        self.assertEqual(len(r.opened), d.OPEN_LIMIT)

    def test_new_results_are_opened_before_leftovers(self):
        r = Research()
        self.assertEqual(r.opened[0], 'https://acme.com/', 'the official website is always read, and read first')
        self.assertTrue(all('acme-topic' in u for u in r.opened[1:12]))
        self.assertEqual(sum('bolt-robotics' in u for u in r.opened[12:17]), 5)

    def test_calls_are_kept_for_the_report(self):
        # A sectioned competitor report takes eight calls, so a second plan needs a cap of ten.
        for cap, calls in ((1, 1), (9, 1), (10, 2)):
            r = Research(call_cap=cap)
            self.assertEqual((r.run.calls, len(r.asked)), (calls, 8), cap)

    def test_a_small_search_allowance_is_spent_in_one_round(self):
        r = Research(search_cap=3)
        self.assertEqual((r.asked, r.run.calls), (PLAN[:3], 1))

    def test_the_first_plan_is_used_when_the_second_look_fails(self):
        for again in ('not json', '{"queries": "x"}', '{"queries": ["https://acme.com/x"]}', d.EngineError('down')):
            r = Research(again=again)
            self.assertEqual((r.error, r.asked), (None, PLAN), again)

    def test_no_second_look_after_the_search_provider_stops(self):
        r = Research(fail=(2,))
        self.assertEqual((len(r.asked), r.run.calls, r.error), (2, 1, None))
        self.assertIsInstance(Research(fail=(1,)).error, d.EngineError)

    def test_stopping_ends_the_second_look(self):
        self.assertIsInstance(Research(again=d.Stopped('Stopped.')).error, d.Stopped)

    def test_pages_that_were_never_opened_are_disclosed(self):
        r = Research(again=json.dumps({'queries': [f'Bolt fact {i}' for i in range(4)]}))
        unread = [x for x in r.seen['unread_pages'] if 'Not opened' in x['reason']]
        self.assertEqual(len(unread), d.RESULT_LIMIT - d.OPEN_LIMIT)
        self.assertNotIn('unopened', {x['access'] for x in r.run.sources.values()})


class Passages(unittest.TestCase):
    PAGE = 'Acme makes robots. ' + WEATHER[:30000] + ' Acme reported revenue of $12 million in 2025. ' + WEATHER[:9000]

    def test_a_fact_deep_in_a_long_page_reaches_the_writer(self):
        r = Research(page=lambda url: self.PAGE)
        packet = r.run.packet()
        opened = [y for y in packet if y['access'] == 'observed']
        self.assertEqual(len(opened), d.OPEN_LIMIT)
        for y in opened:
            self.assertIn('Acme makes robots.', y['text'])
            self.assertIn('revenue of $12 million in 2025', y['text'])

    def test_the_packet_stays_inside_its_size(self):
        for page in (self.PAGE, '“Größe” \\ " ' * 9000, '東京のロボット会社。' * 9000):
            packet = Research(page=lambda url: page).run.packet()
            self.assertLessEqual(len(json.dumps(packet, ensure_ascii=False).encode()), d.PACKET_BYTES)
            self.assertEqual(sum(y['access'] == 'observed' for y in packet), d.OPEN_LIMIT)

    def test_a_short_page_is_kept_whole(self):
        self.assertEqual(passages.select('Acme makes robots.', 500, []), 'Acme makes robots.')

    def test_passages_are_copied_and_the_cuts_are_marked(self):
        page = ' '.join(self.PAGE.split())
        out = passages.select(page, 3000, passages.SUBJECTS['competitor'])
        self.assertLessEqual(len(out.encode()), 3000)
        parts = [x for x in out.split('[...]') if x.strip()]
        self.assertGreater(len(parts), 1)
        for x in parts:
            self.assertIn(x.strip(), page)

    def test_every_subject_gets_a_turn(self):
        prices = ' '.join(f'Revenue in region {i} was ${i} million.' for i in range(400))
        page = WEATHER[:3000] + ' ' + prices + ' The company was founded in 2014. ' + WEATHER[:3000]
        self.assertIn('founded in 2014', passages.select(page, 3000, passages.SUBJECTS['competitor']))

    def test_the_persons_own_question_is_looked_for(self):
        page = self.PAGE + ' Its warehouse gripper handles glass. ' + WEATHER[:3000]
        topics = [passages.focus('How does the gripper compare?')]
        self.assertIn('warehouse gripper', passages.select(page, 3000, topics))
        self.assertIsNone(passages.focus('', None, 'the and of'))

    def test_a_quotation_is_checked_against_the_whole_page(self):
        r = Research(page=lambda url: self.PAGE, search_cap=1)
        seen = {}
        with patch.object(r.run, 'chat', lambda *a, **k: '{}'):
            r.run.models = []
            r.run.tpm['groq'] = 250_000
            r.run.synth('TASK', lambda doc, packet: seen.update(packet) or doc)
        page = seen['E001']
        self.assertTrue(factcheck.locate('Paragraph 200 describes the weather in town at some length.', page))
        self.assertIsNone(factcheck.locate('at some length. [...] Acme reported revenue of $12 million', page))


class Prompts(unittest.TestCase):
    def test_every_writer_is_told_who_the_reader_is(self):
        for kind in ('competitor', 'technical'):
            self.assertIn(d.sections.READER, d.sections.preamble('x', kind, {'company': 'Acme'}))

    """A writer with no tools is not told to use any."""

    ORDERS = re.compile(
        r'(?i)\b(?:use live web|search (?:for|by|official|the)|open (?:the|original|a page)|re-open|browse|delegat\w+|'
        r'sub-?agents?|python3|run the|write dossier|result directory|inspect (?:the|relevant|each|before)|'
        r'actually open|download(?:ed)? )'
    )
    JOB = {'company': 'Acme', 'website': 'acme.com', 'market': '', 'as_of': '2026-12-28'}
    CLAIMS = {'claims': [{'id': 'c1', 'entity': 'Acme', 'statement': '$12 million', 'field': 'revenue'}]}

    def prompts(self):
        yield 'competitor', server.prompt(self.JOB)
        for kind in ('verification', 'lead_magnets', 'market_sizing', 'technical'):
            yield kind, pipelines.build_prompt(kind, self.JOB, self.CLAIMS, packet=True)

    def test_no_prompt_asks_for_a_tool(self):
        for kind, prompt in self.prompts():
            with self.subTest(kind):
                self.assertEqual(self.ORDERS.findall(prompt), [])
                self.assertIn('no web access and no tools', prompt)

    def test_the_contract_is_still_complete(self):
        prompt = server.prompt(self.JOB)
        for name in ('commercial_observations', 'signature_concepts', 'lead_magnet_pipeline', 'quote', 'coverage_note'):
            self.assertIn(name, prompt)
        self.assertLess(len(prompt), 20000)

    def test_an_exported_playbook_still_tells_its_agent_to_look(self):
        self.assertIn('sources that you actually open', pipelines.build_prompt('technical', self.JOB))


if __name__ == '__main__':
    unittest.main(verbosity=2)
