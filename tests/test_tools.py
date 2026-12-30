"""The tools around a report: Guesstimate, exports, playbooks, evidence search and Intelligence."""

import ast, io, json, pathlib, re, sys, tempfile, unittest, urllib.error, urllib.request, zipfile

BASE = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(BASE / 'backend'), str(BASE / 'native'), str(BASE / 'tests')]
from test_deepdive import Server  # noqa: E402

SOURCE = {
    'id': 'E1',
    'url': 'https://acme.com/news',
    'title': 'Acme news',
    'access': 'observed',
    'channel': 'web',
    'observation': 'Acme reported revenue of $12 million in 2025.',
    'observed_at': '2026-12-01',
}
RELAYED = (
    'In the earlier post, he said the then-unnamed data company had no revenue in November 2025 '
    'and generated $80 million in monthly revenue in September 2026.'
)


class Tools(Server):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.report = cls('run_job').run_job('CUSTOM EMPHASIS: FULL REPORT')

    def get(self, path):
        with urllib.request.urlopen(self.url + path, timeout=8) as r:
            return r.read()

    def refused(self, path, body):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.api(path, body)
        return json.load(caught.exception)['error']

    def test_everything_the_interface_opens_is_there(self):
        """Screens that asked for files no build ever included used to fail when opened."""
        code = ''.join(p.read_text() for p in (BASE / 'backend/public').glob('*.js'))
        paths = set(re.findall(r"'(/api/[\w./-]*\w)'", code)) - {'/api/director'}
        posts = {'/api/evidence/review', '/api/strategy/combine', '/api/guesstimate/run', '/api/snapshots/capture'}
        posts |= {'/api/snapshots/screenshot', '/api/change-reports/presentation.pptx', '/api/providers/test'}
        posts |= {p for p in paths if p.startswith(('/api/intelligence/', '/api/retrieval/'))}
        self.assertGreater(len(paths - posts), 8)
        for path in sorted(paths - posts):
            with self.subTest(path):
                self.assertTrue(self.get(path))
        import bundle_resources

        scripts = re.findall(r'src="/([\w-]+[.]js)"', (BASE / 'backend/public/index.html').read_text())
        self.assertIn('charts3d.js', scripts)
        for name in scripts:
            with self.subTest(name):
                self.assertTrue(self.get('/' + name))
                self.assertIn('public/' + name, bundle_resources.PATHS)

    def test_the_artwork_is_served_and_bundled_and_nothing_else_is(self):
        import bundle_resources
        import server

        for name in server.ART:
            with urllib.request.urlopen(f'{self.url}/art/{name}.webp', timeout=8) as r:
                self.assertEqual((r.headers['Content-Type'], r.read()[8:12]), ('image/webp', b'WEBP'))
            self.assertIn(f'public/art/{name}.webp', bundle_resources.PATHS)
        public = BASE / 'backend/public'
        used = set(re.findall(r'/art/([a-z]+)\.webp', (public / 'style.css').read_text()))
        self.assertEqual(used - set(server.ART), set())
        self.assertEqual({p.stem for p in (public / 'art').glob('*.webp')}, set(server.ART))
        for path in ('/art/nothing.webp', '/art/../style.css', '/art/%2e%2e/server.py', '/art/hero.png'):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.get(path)
            self.assertEqual(caught.exception.code, 404, path)

    def test_guesstimate_opens_on_a_saved_report(self):
        body = {'topic': 'Acme', 'subject': 'Acme', 'settings': {'share_pct': 25}, 'records': [SOURCE]}
        body['report_context'] = {'schema_version': 1, 'subject': 'Acme'}
        r = self.api('/api/guesstimate/run', body)
        self.assertEqual((r['scenario']['unit'], r['scenario']['lab_pool']), ('planning units', 25))
        self.assertEqual([x['id'] for x in r['records']], ['E1'])

    def relayed(self, quote=RELAYED, **claim):
        """The one-click scale Guesstimate offers for a checked revenue statement, and why others were refused."""
        row = {'id': 'commercial-0-C1', 'entity_id': 'report-entity-0', 'field': 'revenue', 'source_ids': ['E1']}
        row |= {'status': 'source_observation', 'scope': 'Acme company-wide revenue', 'as_of': '2026-12-28'}
        row |= {'text': 'An investor claimed that Acme generated $80 million in monthly revenue in September 2026.'}
        row |= {'period': '2026-09', 'period_kind': 'historical_month', 'scope_kind': 'company', 'unit': 'USD/month'}
        entities = [{'id': 'report-entity-0', 'name': 'Acme'}, {'id': 'report-entity-1', 'name': 'Globex'}]
        context = {'format': 'ordinary', 'subject': 'Acme', 'as_of': '2026-12-28', 'entities': entities}
        context['claims'] = [{**row, 'quote': quote, **claim}]
        source = {**SOURCE, 'published_at': None, 'observation': 'Acme sells data. … ' + (quote or RELAYED)}
        body = {'topic': 'Acme', 'subject': 'Acme', 'settings': {}, 'records': [source], 'report_context': context}
        return body, self.api('/api/guesstimate/run', body)['mapping']

    def test_guesstimate_offers_a_checked_revenue_figure_whose_sentence_does_not_name_the_company(self):
        body, mapping = self.relayed()
        self.assertEqual(len(mapping['candidates']), 1, mapping['excluded'])
        found = mapping['candidates'][0]
        self.assertEqual(
            (found['low'], found['high'], found['unit'], found['period'], found['eligibility']),
            (80_000_000, 80_000_000, 'USD/month', '2026-09', 'reviewable'),
        )
        self.assertIn('does not name Acme', found['reason'])
        self.assertEqual(found['preview']['company_pool_range'], [960_000_000, 960_000_000])
        # It is offered, never applied until the reader accepts it.
        self.assertIsNone(mapping['applied']['scale_id'])
        body['mapping_selection'] = {'context_digest': mapping['context_digest'], 'acknowledge_scope': True}
        body['mapping_selection']['scale_id'] = mapping['recommendation']['scale_id']
        used = self.api('/api/guesstimate/run', body)
        self.assertEqual(used['mapping']['applied']['scale_id'], found['id'])

    def test_guesstimate_refuses_a_revenue_figure_the_quotation_does_not_carry(self):
        refused = {
            'no quotation': {'quote': None},
            'not on the page': {'quote': RELAYED, 'swap': 'Acme sells data.'},
            'another amount': {'quote': RELAYED.replace('$80', '$90')},
            'the date of the other figure': {'period': '2025-11'},
            'no month given': {'period': 'unknown'},
            'no frequency': {'quote': RELAYED.replace('monthly ', '')},
            'another company': {'quote': RELAYED.replace('the then-unnamed data company', 'Globex')},
            'a customer of it': {'quote': RELAYED.replace('the then-unnamed data company', "a customer's business")},
            'a forecast': {'quote': RELAYED.replace('generated', 'was on track to reach')},
            'a denial': {'quote': RELAYED.replace('generated', 'never generated')},
            'a product': {'scope_kind': 'product_line'},
        }
        for why, change in refused.items():
            with self.subTest(why):
                page = change.pop('swap', None)
                body, mapping = self.relayed(**change)
                if page:
                    body['records'][0]['observation'] = page
                    mapping = self.api('/api/guesstimate/run', body)['mapping']
                self.assertEqual(mapping['candidates'], [])

    def test_guesstimate_reads_a_reported_month_beside_a_forecast_and_drops_the_forecast(self):
        """A live report's only revenue was one sentence: a booked month, then a forecast of the yearly pace."""
        quote = (
            'In that post , he wrote that the company had no revenue in November 2025, booked $80 million of '
            '“in month revenue” in September 2026 and would hit $1 billion annualized within 11 months of starting.'
        )

        def offered(q, **change):
            return self.relayed(quote=q, text=f'Reported about Acme: “{q}”', **change)[1]['candidates']

        found = offered(quote)
        self.assertEqual(
            [(c['low'], c['high'], c['unit'], c['period'], c['eligibility']) for c in found],
            [(80_000_000, 80_000_000, 'USD/month', '2026-09', 'reviewable')],
        )
        self.assertIn('forecast in the same sentence is not used', found[0]['reason'])
        tail = ' and would hit $1 billion annualized within 11 months of starting'
        refused = {
            'the forecast amount': quote.replace('booked $80 million', 'booked data'),
            'a forecast month': quote.replace('booked', 'could book'),
            'a condition': quote.replace(tail, tail + ' if funding closed'),
            'a later figure': quote.replace(tail, tail + ', from $70 million in August 2026'),
            'a doubt about the month': quote.replace(tail, ' and would restate that figure'),
            'a denial in the forecast': quote.replace(tail, tail + ' but that was never booked'),
            'bookings': quote.replace('“in month revenue”', 'bookings'),
        }
        for why, q in refused.items():
            with self.subTest(why):
                self.assertNotEqual(q, quote)
                self.assertEqual(offered(q), [])
        self.assertEqual(offered(quote, unit='USD/year', period_kind='annualized_pace'), [])

    def test_guesstimate_offers_a_reported_lab_count_and_splits_the_revenue_by_it(self):
        quote = (
            'Acme has come out of stealth with a bold claim: four of the five frontier AI labs became its customers.'
        )
        count = {'field': 'customer_count', 'status': 'company_reported', 'scope': 'Acme lab customers', 'quote': quote}
        count |= {'text': 'Acme claimed that four of the five frontier AI labs became its customers.', 'unit': 'labs'}
        count |= {'scope_kind': 'cohort', 'period': 'to 2026-11', 'period_kind': 'point_in_time'}
        body, _ = self.relayed()
        first = body['report_context']['claims'][0]
        body['records'][0]['observation'] += ' … ' + quote

        def offered(**change):
            row = {**first, **count, 'id': 'commercial-0-C2', 'statement_at': '2026-11-20', **change}
            body['report_context']['claims'] = [first, row]
            return self.api('/api/guesstimate/run', body)['mapping']

        mapping = offered()
        found = [c for c in mapping['candidates'] if c['kind'] == 'cohort']
        self.assertEqual([(c['low'], c['period'], c['eligibility']) for c in found], [(4, '2026-11-20', 'reviewable')])
        pick = {'context_digest': mapping['context_digest'], 'acknowledge_scope': True, 'align_periods': True}
        pick |= mapping['recommendation']
        scenario = self.api('/api/guesstimate/run', {**body, 'mapping_selection': pick})['scenario']
        each = {r['share_pct']: r['average_if_n'] for r in scenario['sensitivity']}
        self.assertEqual(each, {25: 60_000_000, 50: 120_000_000, 75: 180_000_000, 100: 240_000_000})
        works = 'Acme says four of five frontier AI labs already work with it.'
        met = works.replace('already work with', 'have met')
        body['records'][0]['observation'] += f' … {works} … {met}'
        kept = offered(quote=works, text='Acme states that four of five frontier AI labs already work with it.')
        found = [c for c in kept['candidates'] if c['kind'] == 'cohort']
        self.assertEqual([c['low'] for c in found], [4])
        self.assertIn('does not prove a paid contract', found[0]['reason'])
        refused = {
            'only talks': {'quote': met},
            'another count': {'text': count['text'].replace('four', 'three')},
            'not on the page': {'quote': quote.replace('bold', 'big')},
            'no date': {'statement_at': None},
            'after the report': {'statement_at': '2027-01-01'},
            'suppliers': {'scope_kind': 'supplier'},
        }
        for why, change in refused.items():
            with self.subTest(why):
                self.assertEqual([c for c in offered(**change)['candidates'] if c['kind'] == 'cohort'], [])

    def test_guesstimate_uses_a_competitors_own_figure_and_never_the_targets(self):
        quote = 'Globex generated $40 million in monthly revenue in September 2026.'
        body, _ = self.relayed()
        context = body['report_context']
        row = {**context['claims'][0], 'id': 'commercial-1-C1', 'entity_id': 'report-entity-1', 'quote': quote}
        context['claims'].append({**row, 'text': quote, 'scope': 'Globex company-wide revenue'})
        body['records'][0]['observation'] += ' \u2026 ' + quote
        for subject, amount in (('Acme', 80_000_000), ('Globex', 40_000_000)):
            with self.subTest(subject):
                body['subject'] = context['subject'] = subject
                found = self.api('/api/guesstimate/run', body)['mapping']['candidates']
                self.assertEqual([c['low'] for c in found], [amount])

    def test_a_report_exports_in_every_format(self):
        run = '/api/runs/' + self.report['id']
        self.assertIn('Example Research', self.get(run + '/dossier.md').decode())
        self.assertEqual(json.loads(self.get(run + '/dossier.json'))['status'], 'complete')
        deck = zipfile.ZipFile(io.BytesIO(self.get(run + '/presentation.pptx')))
        self.assertIsNone(deck.testzip())
        slides = [n for n in deck.namelist() if re.fullmatch(r'ppt/slides/slide\d+\.xml', n)]
        self.assertGreater(len(slides), 3)
        self.assertIn('Example Research', ''.join(deck.read(n).decode() for n in slides))

    def test_two_reports_combine_into_a_strategy(self):
        import strategy

        # The strategy step refuses reserved domains such as example.com, so the fixture borrows another.
        saved = self.get('/api/runs/' + self.report['id'] + '/dossier.json').decode()
        competitor = json.loads(saved.replace('example.com', 'acme.com'))
        magnets = {
            'kind': 'lead_magnets',
            'title': 'Lead magnets',
            'status': 'partial',
            'scope': 'Subject: Example Research | Website: acme.com',
            'summary': 'Synthetic lead magnets.',
            'gaps': ['Nothing was observed.'],
            'sources': [],
            'sections': [{'id': i, 'title': i, 'rows': []} for i in ('observed_assets', 'opportunities')],
        }
        plan = strategy.combine(
            competitor, magnets, magnets_company='Example Research', magnets_domain='https://acme.com'
        )
        strategy.validate_strategy(plan)
        self.assertIn('Example Research', strategy.render_markdown(plan))

    def test_the_evidence_vault_finds_a_company(self):
        found = self.api('/api/evidence/search?q=Cobalt')
        self.assertEqual([c['name'] for c in found['companies']], ['Cobalt Labs'])

    def test_a_playbook_is_saved_revised_and_exported(self):
        body = {'name': 'Suppliers', 'kind': 'technical', 'scope': {'company': 'Acme'}, 'research': {'request_cap': 1}}
        one = self.api('/api/playbooks', body)
        two = self.api('/api/playbooks/' + one['id'] + '/revise', {**body, 'name': 'Suppliers 2'})
        self.assertEqual((one['version'], two['version'], two['research']['request_cap']), (1, 2, 1))
        skill = zipfile.ZipFile(io.BytesIO(self.get(f'/api/playbooks/{one["id"]}/skill/2.zip')))
        self.assertEqual(len(skill.namelist()), 3)
        self.assertIn('one or two AI calls', self.refused('/api/playbooks', {**body, 'research': {'request_cap': 3}}))
        self.assertIn('dollar limit', self.refused('/api/playbooks', {**body, 'research': {'budget_usd': 5}}))

    def test_intelligence_builds_a_dashboard_from_reviewed_records(self):
        plan = self.api('/api/intelligence/plan', {'topic': 'Acme robotics'})
        offered = {o['id'] for c in plan['channels'] for o in c['options']}
        self.assertEqual(offered, {'public_hn', 'public_news', 'tavily'})
        pack = self.api('/api/intelligence/run', {'topic': 'Acme', 'as_of': '2026-12-28', 'records': [SOURCE]})
        self.assertEqual([s['url'] for s in pack['sources']], [SOURCE['url']])

    def test_only_search_providers_with_a_key_field_are_offered(self):
        self.assertEqual([d['id'] for d in self.api('/api/config')['discovery']], ['github', 'tavily'])


class HiddenDirector(Server):
    def test_no_new_investigation_can_start_and_saved_ones_are_readable(self):
        self.assertIs(self.api('/api/config')['director'], False)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.api('/api/director/start', {'plan': {}, 'consent': True})
        self.assertIn('switched off', json.load(caught.exception)['error'])
        self.assertEqual(self.api('/api/director/jobs'), [])

    def test_the_page_starts_without_its_buttons(self):
        page = (BASE / 'backend/public/index.html').read_text()
        for button in re.findall(r'<button[^>]*(?:open-director|data-workspace="director")[^>]*>', page):
            self.assertIn(' hidden>', button)


class Shipped(unittest.TestCase):
    def test_every_backend_module_is_used(self):
        backend, seen, todo = BASE / 'backend', set(), ['workbench']
        while todo:
            name = todo.pop()
            if name in seen or not (backend / (name + '.py')).is_file():
                continue
            seen.add(name)
            for node in ast.walk(ast.parse((backend / (name + '.py')).read_text())):
                if isinstance(node, ast.Import):
                    todo += [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    todo.append(node.module or '')
        self.assertEqual({p.stem for p in backend.glob('*.py')} - seen, set())
        for gone in ('batches', 'benchmarks', 'calibration', 'director_benchmark'):
            self.assertNotIn(gone, seen)

    def test_no_name_from_earlier_research_is_shipped(self):
        for path in [
            *(BASE / 'backend').rglob('*.py'),
            *(p for p in (BASE / 'backend/public').iterdir() if p.is_file()),
        ]:
            self.assertIsNone(re.search(r'(?i)\b(?:mirra|deccan|mercor)\b', path.read_text()), path.name)

    def test_a_background_policy_saved_by_an_older_build_still_works(self):
        import background

        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder)
            old = {'enabled': True, 'paused': False, 'monitors': True, 'batches': True}
            (path / 'background-policy.json').write_text(json.dumps(old))
            self.assertEqual(background.config(path), {'enabled': True, 'paused': False, 'monitors': True})


if __name__ == '__main__':
    unittest.main(verbosity=2)
