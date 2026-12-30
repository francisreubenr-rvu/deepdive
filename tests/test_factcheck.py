"""A fact is only kept when its quotation is on the page it cites and says what the fact says."""

import copy, pathlib, sys, unittest

BASE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / 'backend'))
import deepdive_engine as d

DAY = '2026-12-28'
FIELDS = ['website', 'linkedin', 'founder_bio', 'established', 'headcount', 'users_reach', 'revenue', 'funding']
THIN = 'Acme makes warehouse robots. Contact us for a demo.'
RICH = (
    'Acme makes warehouse robots. Jane Doe founded Acme in March 2019. Acme now has 1,900 employees. '
    'The company raised $20 million in Series B funding led by Index Ventures. Revenue reached €4.5 million in FY2025. '
    'Acme denies reports that it raised $900 million. More than 300 customers use Acme robots. '
    'Rival raised $75 million in 2024.'
)


def packet(text=RICH, **more):
    rows = {'E1': {'id': 'E1', 'url': 'https://acme.com/about', 'title': 'Acme', 'text': text, 'access': 'observed'}}
    rows.update(more)
    return rows


def dossier(facts=None, **target):
    known = {k: {'state': 'unknown', 'value': None, 'reason': 'Not found', 'evidence_ids': []} for k in FIELDS}
    known.update(facts or {})
    return {
        'status': 'complete',
        'gaps': [],
        'peers': [],
        'keywords': [],
        'scope': {'company': 'Acme', 'offer': 'Warehouse robots'},
        'evidence': [
            {
                'id': 'E1',
                'url': 'https://acme.com/about',
                'kind': 'official_company',
                'observation': 'Acme makes warehouse robots.',
            }
        ],
        'target': {
            'name': 'Acme',
            'official_domain': 'https://acme.com',
            'overview': 'Acme makes warehouse robots.',
            'evidence_ids': ['E1'],
            'facts': known,
            'positioning_terms': [],
            'commercial_observations': [],
            **target,
        },
    }


def fact(value, quote=None, state='verified', **more):
    return {
        'state': state,
        'value': value,
        'period': '2026',
        'evidence_ids': ['E1'],
        **({'quote': quote} if quote else {}),
        **more,
    }


def bind(doc, pages=None):
    return d.bind_sources(copy.deepcopy(doc), pages or packet(), 'competitor', DAY)


class CompanyFacts(unittest.TestCase):
    def state(self, field, *args, pages=None, **kw):
        return bind(dossier({field: fact(*args, **kw)}), pages)['target']['facts'][field]

    def kept(self, *a, **k):
        f = self.state(*a, **k)
        self.assertNotEqual(f['state'], 'unknown', f)
        self.assertTrue(f['check'])

    def withheld(self, *a, **k):
        f = self.state(*a, **k)
        self.assertEqual((f['state'], f['value']), ('unknown', None), f)
        self.assertTrue(f['reason'].startswith('Withheld: '), f)

    def test_the_reported_case(self):
        """The review's example: four inventions citing a page that says none of it."""
        facts = {
            'revenue': fact('$900 million'),
            'headcount': fact('12,000 employees'),
            'funding': fact('$2 billion Series F'),
            'founder_bio': fact('Jane Smith, former Google engineer'),
        }
        for quote in (None, 'Acme makes warehouse robots.', 'Acme reported revenue of $900 million.'):
            doc = dossier({k: {**v, **({'quote': quote} if quote else {})} for k, v in facts.items()})
            out = bind(doc, packet(THIN))
            self.assertEqual({out['target']['facts'][k]['state'] for k in facts}, {'unknown'}, quote)
            self.assertEqual(out['status'], 'partial')
            self.assertIn('4 claims were withheld because their cited pages do not support them.', out['gaps'])
            for invented in ('900', '12,000', 'series f', 'smith', 'google'):
                self.assertNotIn(invented, str(out).lower())

    def test_supported_facts_survive(self):
        self.kept('headcount', '1,900 employees', 'Acme now has 1,900 employees.')
        self.kept('headcount', '1900', 'Acme now has 1,900 employees')
        self.kept(
            'funding',
            '$20M Series B led by Index Ventures',
            'raised $20 million in Series B funding led by Index Ventures',
        )
        self.kept('revenue', 'EUR 4.5 million', 'Revenue reached €4.5 million in FY2025.')
        self.kept('established', 'March 2019', 'Jane Doe founded Acme in March 2019.')
        self.kept('established', '2019-03', 'Jane Doe founded Acme in March 2019.')
        self.kept('founder_bio', 'Jane Doe founded Acme', 'Jane Doe founded Acme in March 2019.')
        self.kept('users_reach', 'More than 300 customers', 'More than 300 customers use Acme robots.')

    def test_typography_does_not_break_a_match(self):
        page = packet('Acme\u2019s team \u2014 now 1,900\u00a0employees \u2014 is \u201cgrowing\u201d.')
        self.kept('headcount', '1,900 employees', 'Acme\'s team - now 1,900 employees - is "growing"', pages=page)

    def test_a_number_must_be_in_the_quotation(self):
        self.withheld('headcount', '19,000 employees', 'Acme now has 1,900 employees.')
        self.withheld('revenue', '$4.5 million', 'Revenue reached €4.5 million in FY2025.')  # wrong currency
        self.withheld('funding', '$20 billion', 'raised $20 million in Series B funding')
        self.withheld('funding', '$20 million Series C', 'raised $20 million in Series B funding')

    def test_a_shortened_quotation_cannot_change_the_figure(self):
        self.withheld('headcount', '900 employees', '900 employees.')
        self.withheld('funding', '$20', 'The company raised $20')
        self.withheld('funding', '$900 million', 'it raised $900 million')  # the page denies it

    def test_a_name_or_word_must_be_in_the_quotation(self):
        self.withheld('founder_bio', 'John Smith founded Acme', 'Jane Doe founded Acme in March 2019.')
        self.withheld('users_reach', '300 paying hospitals', 'More than 300 customers use Acme robots.')

    def test_the_quotation_has_to_be_about_the_field(self):
        self.withheld('revenue', '$20 million', 'The company raised $20 million in Series B funding')
        self.withheld('headcount', '300', 'More than 300 customers use Acme robots.')

    def test_another_company(self):
        self.withheld(
            'funding',
            '$50 million',
            'Other raised $50 million',
            pages=packet(
                E1={
                    'id': 'E1',
                    'url': 'https://acme.com/about',
                    'title': 'Funding news',
                    'text': 'Other raised $50 million.',
                    'access': 'metadata',
                }
            ),
        )
        doc = dossier({'funding': fact('$75 million', 'Rival raised $75 million in 2024.')})
        doc['peers'] = [
            {
                **copy.deepcopy(dossier()['target']),
                'name': 'Rival',
                'official_domain': 'https://rival.com',
                'overview': 'Rival raised $75 million.',
            }
        ]
        self.assertEqual(bind(doc)['target']['facts']['funding']['state'], 'unknown')

    def test_a_fact_needs_a_value(self):
        for value in (None, '', 'Revenue', 'Annual revenue in the year'):
            self.withheld('revenue', value, 'Revenue reached €4.5 million in FY2025.')

    def test_addresses(self):
        self.kept('website', 'https://www.acme.com')
        self.withheld('website', 'https://acme-robots.io')
        self.withheld('linkedin', 'https://www.linkedin.com/company/acme')
        self.kept('linkedin', 'https://www.linkedin.com/company/acme', pages=packet('Acme. linkedin.com/company/acme'))

    def test_organizations_and_teams_count_as_reach(self):
        text = 'Acme now supports more than 15,000 organizations.'
        self.kept('users_reach', 'more than 15,000 organizations', text, pages=packet(text))

    def test_a_website_is_proved_by_any_opened_page_of_that_site(self):
        news = {'id': 'E2', 'url': 'https://news.example/acme', 'title': 'Acme', 'text': RICH, 'access': 'observed'}
        site = {'state': 'verified', 'value': 'https://acme.com', 'period': None, 'evidence_ids': ['E2']}
        out = bind(dossier({'website': site}), packet(E2=news))['target']['facts']['website']
        self.assertEqual((out['state'], out['evidence_ids']), ('verified', ['E1']))

    def test_estimates_use_a_quoted_input(self):
        est = dict(state='estimated', range={'low': 1, 'high': 2, 'unit': 'USD'}, confidence='low')
        self.kept(
            'revenue',
            '$190M to $380M',
            'Revenue reached €4.5 million in FY2025.',
            method='€4.5 million grown forward',
            **est,
        )
        self.withheld('revenue', '$190M to $380M', method='industry average', **est)
        self.withheld(
            'revenue', '$190M to $380M', 'Revenue reached €4.5 million in FY2025.', method='industry average', **est
        )

    def test_a_model_cannot_record_its_own_check(self):
        self.withheld('revenue', '$900 million', check='quotation')

    def test_an_unsupported_period_is_dropped(self):
        out = self.state('headcount', '1,900 employees', 'Acme now has 1,900 employees.', period='FY2011')
        self.assertEqual(out['period'], 'Period not stated by the source')


class RestOfTheReport(unittest.TestCase):
    def test_inventions_cannot_move_into_the_overview(self):
        out = bind(
            dossier(
                overview='Acme makes warehouse robots. It earns $900 million a year. John Smith runs it. It has 1,900 employees.'
            )
        )
        self.assertEqual(out['target']['overview'], 'Acme makes warehouse robots. It has 1,900 employees.')
        self.assertTrue(any('2 overview sentences' in g for g in out['gaps']), out['gaps'])

    def test_commercial_observations(self):
        row = {'id': 'C1', 'field': 'funding', 'source_ids': ['E1'], 'text': 'Acme raised $20 million.'}
        good = {**row, 'quote': 'The company raised $20 million in Series B funding'}
        rows = [good, {**row, 'id': 'C2'}, {**good, 'id': 'C3', 'text': 'Acme raised $20 million from 40 banks.'}]
        out = bind(dossier(commercial_observations=rows))
        self.assertEqual([r['id'] for r in out['target']['commercial_observations']], ['C1'])
        self.assertIn('raised $20 million', out['evidence'][0]['observation'])

    def test_a_date_missing_from_the_quotation_costs_the_wording_and_not_the_figure(self):
        quote = 'The company raised $20 million in Series B funding'
        row = {'id': 'C1', 'field': 'funding', 'source_ids': ['E1'], 'quote': quote}
        rows = [
            {**row, 'text': 'On November 20, 2031, Acme said it raised $20 million.'},
            {**row, 'id': 'C2', 'text': 'On November 20, 2031, Acme said it raised $21 million.'},
        ]
        kept = bind(dossier(commercial_observations=rows))['target']['commercial_observations']
        self.assertEqual([r['id'] for r in kept], ['C1'])
        self.assertIn(quote, kept[0]['text'])
        self.assertNotIn('2031', kept[0]['text'])

    def test_a_competitor_figure_is_checked_like_the_targets(self):
        good = {
            'id': 'C1',
            'field': 'funding',
            'source_ids': ['E1'],
            'text': 'Rival raised $75 million in 2024.',
            'quote': 'Rival raised $75 million in 2024.',
        }
        doc = dossier()
        peer = copy.deepcopy(doc['target'])
        off_page = {**good, 'id': 'C2', 'quote': 'Rival raised $75 million in its last round.'}
        peer.update(name='Rival', official_domain='https://rival.com', commercial_observations=[good, off_page])
        doc['peers'] = [peer]
        doc['lead_magnet_pipeline'] = {'handoff': {'peers': [{'name': 'Rival'}]}}
        out = bind(doc)
        self.assertEqual([r['id'] for r in out['peers'][0]['commercial_observations']], ['C1'])

    def test_a_badly_formed_optional_detail_does_not_cost_the_report(self):
        row = {
            'id': 'C1',
            'field': 'funding',
            'source_ids': ['E1'],
            'text': 'Acme raised $20 million.',
            'quote': 'The company raised $20 million in Series B funding',
        }
        bad = {'statement_at': 'Jun 2025', 'recorded_at': '2025-02-30', 'measurement_version': 1, 'unit': 'dollars'}
        out = bind(dossier(commercial_observations=[{**row, **bad}]))['target']['commercial_observations'][0]
        self.assertEqual(out['text'], row['text'])
        for key in ('statement_at', 'recorded_at', 'measurement_version'):
            self.assertNotIn(key, out)
        past = d.factcheck.past_date
        self.assertTrue(
            past('2025', '2026-07-14') and past('2026-06', '2026-07-14') and past('2026-07-14', '2026-07-14')
        )
        self.assertFalse(
            past('2026', '2026-07-14') or past('2026-07', '2026-07-14') or past('2026-07-15', '2026-07-14')
        )

    def test_one_stated_amount_is_kept_as_a_number_for_the_charts(self):
        for text, bounds in {
            'Rival crossed $500 million in annualized revenue.': (500_000_000, None),
            'Rival raised a round at a $20 billion valuation.': (20_000_000_000, 20_000_000_000),
            'Rival raised $100 million at a $4 billion valuation.': (None, None),
        }.items():
            row = {'text': text, 'unit': 'USD'}
            d.factcheck._optional_details(row, '2026-12-28')
            self.assertEqual((row.get('amount_low'), row.get('amount_high')), bounds)
        both = 'Rival raised over $750 million in Series D funding at a $20 billion valuation.'
        for field, bounds in {
            'funding': (750_000_000, None),
            'valuation': (20_000_000_000, 20_000_000_000),
            'revenue': (None, None),
        }.items():
            row = {'text': both, 'unit': 'USD', 'field': field}
            d.factcheck._optional_details(row, '2026-12-28')
            self.assertEqual((row.get('amount_low'), row.get('amount_high')), bounds)
        row = {'text': 'Rival has $5 million.', 'unit': 'labs'}
        d.factcheck._optional_details(row, '2026-12-28')
        self.assertNotIn('amount_low', row)

    def test_repeated_date_sources_are_merged(self):
        row = {'date_source_ids': ['E1', 'E1', 'E2', None]}
        d.factcheck._optional_details(row, '2026-12-28')
        self.assertEqual(row, {'date_source_ids': ['E1', 'E2']})
        row = {'date_source_ids': 'E1'}
        d.factcheck._optional_details(row, '2026-12-28')
        self.assertEqual(row, {})

    def test_a_badly_formed_source_date_is_left_out(self):
        doc = dossier()
        doc['evidence'][0].update(published_at='March 2026', observed_on='2026')
        row = bind(doc)['evidence'][0]
        self.assertNotIn('published_at', row)
        self.assertNotIn('observed_on', row)

    def test_a_wrong_source_note_is_disclosed_not_hidden(self):
        doc = dossier()
        doc['evidence'][0]['observation'] = 'Acme reported $900 million.'
        out = bind(doc)
        self.assertNotIn('$900 million.', out['evidence'][0]['observation'][:40])
        self.assertTrue(any('E1' in g and 'not on the captured pages' in g for g in out['gaps']), out['gaps'])

    def test_an_invented_competitor_is_removed(self):
        doc = dossier()
        doc['peers'] = [
            {**copy.deepcopy(dossier()['target']), 'name': 'Nonesuch', 'official_domain': 'https://nonesuch.com'}
        ]
        doc['lead_magnet_pipeline'] = {'handoff': {'peers': [{'name': 'Nonesuch'}]}}
        out = bind(doc)
        self.assertEqual((out['peers'], out['lead_magnet_pipeline']['handoff']['peers']), ([], []))


class SpecialistReports(unittest.TestCase):
    def report(self, kind, sections, text=RICH, context=None):
        doc = {
            'kind': kind,
            'title': 'T',
            'scope': 'S',
            'summary': 'Acme makes robots. It earns $900 million.',
            'status': 'complete',
            'gaps': [],
            'sources': [
                {
                    'id': 'E1',
                    'title': 'x',
                    'url': 'https://acme.com/about',
                    'accessed_on': DAY,
                    'observation': 'Acme makes warehouse robots.',
                    'kind': 'primary',
                }
            ],
            'sections': [{'id': k, 'title': k, 'rows': rows} for k, rows in sections.items()],
        }
        return d.bind_sources(doc, packet(text), kind, DAY, context)

    def row(self, detail, quote=None, **more):
        return {
            'label': 'Finding',
            'detail': detail,
            'state': 'observed',
            'source_ids': ['E1'],
            **({'quote': quote} if quote else {}),
            **more,
        }

    def test_observed_rows(self):
        from pipelines import validate_result

        extra = {'version': 'Not stated', 'basis': 'documentation'}
        rows = [
            self.row('Acme employs 1,900 people.', 'Acme now has 1,900 employees.', **extra),
            self.row('Acme earns $900 million.', 'Acme now has 1,900 employees.', **extra),
            self.row('Acme runs on 40 servers.', **extra),
        ]
        out = self.report('technical', {'architecture': rows, 'tradeoffs': [], 'validation': []})
        got = out['sections'][0]['rows']
        self.assertEqual([r['state'] for r in got], ['observed', 'unknown', 'unknown'])
        self.assertNotIn('$900', str(out))
        self.assertEqual(out['status'], 'partial')
        validate_result('technical', out)

    def test_a_claim_is_not_supported_by_an_unrelated_quotation(self):
        ctx = {'claims': [{'id': 'c1', 'entity': 'Acme', 'statement': '$900 million', 'field': 'revenue'}]}
        row = self.row(
            'The page supports the revenue claim.',
            'Acme makes warehouse robots.',
            claim_id='c1',
            entity_checked='Acme',
            period_checked='unspecified',
            verdict='supported',
            counterevidence='None found',
            counter_source_ids=[],
        )
        got = self.report('verification', {'claim_checks': [row]}, context=ctx)['sections'][0]['rows'][0]
        self.assertEqual((got['state'], got['verdict']), ('unknown', 'inconclusive'))

    def test_market_sizing_inputs_are_on_their_page(self):
        def tier(level, low, high):
            return {
                'label': level,
                'detail': 'Built from the input.',
                'state': 'estimated',
                'source_ids': ['E1'],
                'level': level,
                'unit': 'USD',
                'period': '2026',
                'geography': 'US',
                'low': low,
                'high': high,
                'inputs': [{'name': 'Customers', 'unit': 'n', 'low': low, 'high': high, 'source_ids': ['E1']}],
            }

        out = self.report('market_sizing', {'sizing': [tier('TAM', 300, 300), tier('SAM', 77, 88)], 'assumptions': []})
        self.assertEqual([r['state'] for r in out['sections'][0]['rows']], ['estimated', 'unknown'])
        self.assertEqual(out['sections'][0]['rows'][1]['inputs'], [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
