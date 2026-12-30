"""Explicit isolated synthetic provider/truth fixtures. Never packaged."""

import sys, json
from pathlib import Path

sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
sys.argv = sys.argv[:1] + sys.argv[2:]
import deepdive_engine as d
import providers
import workbench as w
from datetime import date

today = date.today().isoformat()
calls = []


def report(brief):
    # This fixture describes an invented Example Research entity and public example domain, not actual research.
    e = {
        'id': 'E001',
        'url': 'https://example.com/',
        'kind': 'official_company',
        'retrieved_on': today,
        'observation': 'Synthetic evidence for Example Research.',
        'access': 'observed',
    }
    t = {
        'name': 'Example Research',
        'official_domain': 'https://example.com',
        'overview': 'Synthetic evidence for Example Research. No real company data.',
        'evidence_ids': ['E001'],
        'facts': {
            k: {'state': 'unknown', 'value': None, 'reason': 'Not in synthetic fixture', 'evidence_ids': []}
            for k in w.base.FIELDS
        },
        'positioning_terms': [],
        'commercial_observations': [],
    }
    if 'FORCE ONE REPAIR' in brief and 'REJECTED ANSWER' not in brief:
        t['facts'].pop('revenue')
    if 'INVENT FACTS' in brief:
        # Claims that the synthetic page does not make, cited to that page as if it did.
        t['overview'] += ' It earns $900 million a year.'
        for k, v in {
            'revenue': '$900 million',
            'headcount': '12,000 employees',
            'founder_bio': 'Jane Smith, former Example engineer',
        }.items():
            t['facts'][k] = {
                'state': 'verified',
                'value': v,
                'period': '2026',
                'evidence_ids': ['E001'],
                'quote': 'Example Research reported ' + v + '.',
            }
    doc = {
        'schema_version': '1.0',
        'status': 'partial',
        'scope': {
            'company': 'Example Research',
            'domain': 'https://example.com',
            'geo': 'Unspecified',
            'buyer': 'Unknown',
            'offer': 'Synthetic test',
            'scope_status': 'inferred',
            'as_of': today,
            'window_days': 90,
        },
        'evidence': [e],
        'target': t,
        'peers': [],
        'keywords': [],
        'signature_concepts': [],
        'tofu_themes': [],
        'gaps': ['Synthetic fixture; no real peers or observations.'],
        'timing': {'agent_minutes': None, 'supervisor_minutes': None, 'corrections': []},
        'lead_magnet_pipeline': {
            'status': 'deferred',
            'handoff': {'company': 'Example Research', 'buyer': 'Unknown', 'geo': 'Unspecified', 'peers': []},
        },
    }
    if 'FULL REPORT' in brief:
        # Everything a complete report needs, with no posts and no videos.
        import copy

        t['positioning_terms'] = [{'term': x, 'type': 'normalized', 'evidence_ids': ['E001']} for x in ('a', 'b', 'c')]
        for i, n in enumerate(('Alpha', 'Bravo', 'Cobalt', 'Delta', 'Ember')):
            name = n + ' Labs'
            peer = copy.deepcopy(t)
            peer.pop('commercial_observations')
            peer.update(
                name=name,
                official_domain='https://' + n.lower() + '.example.com',
                overview=name + ' is a synthetic peer.',
                fit={'buyer': 2, 'offering': 2, 'market': 1, 'evidence_ids': ['E001']},
            )
            doc['peers'].append(peer)
            doc['lead_magnet_pipeline']['handoff']['peers'].append(
                {'name': name, 'official_domain': peer['official_domain'], 'evidence_ids': ['E001']}
            )
        doc['keywords'] = [
            {
                'term': str(i),
                'buyer_reason': 'Synthetic',
                'stage': 'TOFU',
                'search_volume': 'unknown',
                'evidence_ids': ['E001'],
            }
            for i in range(5)
        ]
        doc['signature_concepts'] = [
            {
                'title': str(i),
                'outline': 'Outline',
                'audience': 'Buyer',
                'proof_needed': 'Verify',
                'status': 'proposed',
                'evidence_ids': ['E001'],
            }
            for i in range(10)
        ]
        doc['tofu_themes'] = [
            {
                'title': str(i),
                'buyer_problem': 'Need',
                'repeatable_format': 'Format',
                'CTA': 'Read',
                'status': 'hypothesis',
                'evidence_ids': ['E001'],
            }
            for i in range(5)
        ]
        doc.update(status='complete', gaps=[])
        doc['scope']['scope_status'] = 'confirmed'
    return doc


def response(value):
    return {
        'object': 'chat.completion',
        'choices': [
            {
                'index': 0,
                'message': {'role': 'assistant', 'content': json.dumps(value)},
                'finish_reason': 'stop',
            }
        ],
        'usage': {'prompt_tokens': 11, 'completion_tokens': 22, 'total_tokens': 33},
    }


def section(prompt):
    """The part of the synthetic report that one section prompt asks for."""
    name = prompt.split('\n', 1)[0].removeprefix('SECTION: ')
    doc = report(prompt)
    if name == 'scope and target':
        return {'scope': doc['scope'], 'target': doc['target']}
    if name == 'commercial observations':
        return {'commercial_observations': []}
    if name == 'peers':
        return {'peers': doc['peers']}
    if name == 'peer facts':
        return {'peers': [{'name': x['name'], 'facts': x['facts']} for x in doc['peers']]}
    if name == 'keywords and themes':
        return {k: doc[k] for k in ('keywords', 'tofu_themes')}
    assert name == 'video concepts', name
    return {'signature_concepts': doc['signature_concepts']}


def api(h, p, body=None, secret=None, timeout=45):
    calls.append((h, p))
    assert h in ('api.groq.com', 'api.deepseek.com', 'generativelanguage.googleapis.com', 'api.tavily.com')
    if h == 'api.deepseek.com' and body.get('tools'):
        assert body['tools'] == [{'type': 'deepseek_web_search'}]
        source = {'url': 'https://example.com/', 'title': 'Synthetic source', 'snippet': 'Synthetic lead.'}
        found = {'server_tool_calls': [{'calls': [{'sources': [source]}]}]}
        return {'choices': [{'message': {'content': 'done', **found}, 'finish_reason': 'stop'}]}
    if h != 'api.tavily.com':
        assert p in ('/openai/v1/chat/completions', '/chat/completions', '/v1beta/openai/chat/completions')
        t = body['messages'][-1]['content']
        assert not body.get('tools') and bool(body.get('stream')) == h.startswith('generativelanguage')
        if 'FORCE GROQ FAILURE' in t and not t.startswith('Plan searches'):
            raise d.EngineError('Synthetic timeout.')
        if t.startswith('Plan searches'):
            return response(
                {
                    'queries': ['Example Research official facts'],
                    'model_order': ['paid-model', 'first-free', 'second-free'],
                }
            )
        if t.startswith('Plan the second'):
            return response({'peers': ['Alpha Labs'], 'missing': [], 'queries': ['Alpha Labs revenue']})
        assert 'CUSTOM EMPHASIS' in t
        assert 'SOURCE PACKET' in t
        return response(section(t) if t.startswith('SECTION: ') else report(t))
    assert body['search_depth'] == 'basic' and body['include_answer'] is False
    return {
        'results': [
            {
                'url': 'https://example.com/',
                'title': 'Synthetic source',
                'content': 'Synthetic evidence for Example Research.',
            }
        ]
    }


d.http_json = api
providers.http_chat = lambda h, p, body, headers, seconds, cancel: (api(h, p, body), None)
providers.get_json = lambda h, p, headers, timeout=15: {'data': [{'id': 'openai/gpt-oss-120b'}, {'id': 'Bad Name'}]}
d.WINDOW = 0.2  # the per-minute limit, shortened so that sections do not wait
d.catalog = lambda: ['first-free', 'second-free']
d.binary = lambda: '/fixture/opencode'
d.monitoring.fetch_public_text = lambda u: (
    'Synthetic evidence for Example Research. Peers: Alpha Labs, Bravo Labs, Cobalt Labs, Delta Labs, Ember Labs.'
)


def worker(model, prompt, cancel, hook):
    assert 'CUSTOM EMPHASIS' in prompt
    if 'FORCE SHARED LIMIT' in prompt:
        raise d.GlobalCapacity('synthetic shared quota')
    if 'FORCE MODEL FAILURE' in prompt or model == 'first-free':
        raise d.Capacity('synthetic model limit')
    return json.dumps(report(prompt))


d.open_worker = worker
w.WATCH_SECONDS = 0.2
w.run_server()
