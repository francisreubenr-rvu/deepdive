"""Offline DeepDive report benchmark; never runs a model, paid request, or network fetch."""

import argparse
import json
from pathlib import Path
import re
import unicodedata
from urllib.parse import urlsplit, urlunsplit
from collections import Counter

DATA = Path(__file__).resolve().with_name('benchmark_data')
LIMITS = [
    'Seven archived competitive dossiers and three new two-page hosted-web mini-cases are different workloads; this is not a ten-run live end-to-end or randomized provider comparison.',
    'Four deliberately transparent, retrospective checks per company do not measure whole-report accuracy, competitor quality or factuality of untested claims. Gold and candidate pages may overlap. Results must not be extrapolated to 200 jobs.',
    'A lexical match is agreement with the dated reference rubric, not proof that a source entails the claim. Unmatched asserted text needs human review; it is not automatically false. For website checks host equality is exact, except for the explicit www alias.',
    'Evidence coverage counts requested checks with a supporting URL attached to an asserted answer. A separate exact-source measurement counts gold URLs explicitly cited; a different legitimate source can also support a fact.',
    'Source counts are unique public URLs, not editorial independence. Single-source and two-page baselines compare only the three new companies. Historical model settings are provenance, not a controlled speed or quality experiment.',
    'Wall seconds come only from a historical job receipt. Agent minutes are separate, when reported. New hosted page call latency is not research runtime. Missing billing evidence is null, never free; no monetary efficiency ranking or scaled estimate is available.',
]


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def norm(s):
    text = unicodedata.normalize('NFKD', str(s or '')).casefold()
    return ' '.join(re.findall(r'[a-z0-9]+', ''.join(c for c in text if not unicodedata.combining(c))))


def host(url):
    try:
        u = urlsplit(str(url))
        if u.scheme not in ('http', 'https') or not u.hostname or u.username or u.password:
            return ''
        return u.hostname.lower().removeprefix('www.')
    except ValueError:
        return ''


def canonical(url):
    if not host(url):
        return ''
    p = urlsplit(url)
    return urlunsplit(('', host(url), p.path.rstrip('/'), p.query, ''))


def ratio(n, d):
    return round(n / d, 4) if d else None


def fact(text, urls, state='asserted'):
    return {'value': text, 'urls': list(dict.fromkeys(u for u in urls if canonical(u))), 'state': state}


def compact_dossier(data, job=None):
    """Extract target-only fields. All provenance is public URLs; discard notes/local IDs and private runtime logs."""
    j = job or {}
    t = data['target']
    fs = t['facts']
    ev = {e['id']: e.get('url', '') for e in data.get('evidence', []) if isinstance(e, dict) and e.get('id')}

    def urls(obj):
        return [ev[i] for i in obj.get('evidence_ids', []) if i in ev]

    facts = {}
    for k in ('website', 'founder_bio', 'established', 'funding', 'pricing'):
        obj = fs.get(k) or {}
        # A reason for abstention can mention a tempting estimate: never score it as an answer.
        val = obj.get('value')
        state = obj.get('state')
        facts[k] = fact(val, urls(obj), state or 'not_reported')
    # Do not count a keyword in an unrelated peer or a reference never used by the target.
    parts = [fact(t.get('overview'), urls(t))]
    parts.extend(fact(x.get('term'), urls(x)) for x in t.get('positioning_terms', []) if x.get('term'))
    facts['product'] = {
        'parts': parts,
        'value': ' '.join(p['value'] for p in parts if isinstance(p['value'], str)),
        'urls': list(dict.fromkeys(u for p in parts for u in p['urls'])),
        'state': 'asserted',
    }
    return {
        'company': t['name'],
        'kind': 'archived_dossier',
        'trace': {
            'engine': j.get('model'),
            'research_wall_seconds': j.get('elapsed'),
            'reported_agent_minutes': data.get('timing', {}).get('agent_minutes'),
            'metered_cost_usd': None,
            'fetch_seconds': None,
        },
        'facts': facts,
        'page_urls': sorted({url for url in ev.values() if canonical(url)}),
        'dossier_status': data.get('status'),
    }


STEMS = {
    'incorporat',
    'administ',
    'fil',
    'monitor',
    'detect',
    'evaluat',
    'eval',
    'grader',
    'session',
    'expert',
    'booking',
    'environment',
    'meeting',
}


def phrase_in(text, phrase):
    """Token-delimited matches: a $130B answer must not pass a $30B check."""
    words = norm(phrase).split()
    if not words:
        return False
    pat = r'(?<![a-z0-9])' + ' '.join(re.escape(w) + (r'[a-z]*' if w in STEMS else '') for w in words) + r'(?![a-z0-9])'
    for match in re.finditer(pat, text):
        before = text[max(0, match.start() - 45) : match.start()]
        if re.search(r'\b(?:not|never|neither|no|instead of|rather than) (?:an? |the )?$', before):
            continue
        after = text[match.end() : match.end() + 40]
        if re.match(r' (?:is|was|were|has|did) (?:not|never) (?:co )?(?:found|offer|develop|provide|raise)', after):
            continue
        return True
    return False


def check_one(check, answer):
    a = answer or {}
    raw = a.get('value')
    s = norm(raw)
    status = 'abstained'
    overlap = []
    cited = set(canonical(u) for u in a.get('urls', []) if canonical(u))
    if s and a.get('state') not in ('unknown', 'not_reported', 'not_observed', 'unavailable'):
        if check.get('domains'):
            yes = host(raw) in check['domains']
        else:
            yes = all(any(phrase_in(s, phrase) for phrase in alternatives) for alternatives in check['groups'])
        status = 'matched' if yes else 'needs_review'
        overlap = sorted(cited & {canonical(u) for u in check['sources']})
    return {
        'key': check['key'],
        'expected': check['expected'],
        'actual': raw,
        'verdict': status,
        'cited': status != 'abstained' and bool(cited),
        'exact_reference_cited': bool(overlap),
        'cited_urls': a.get('urls', []),
        'reference_urls': check['sources'],
    }


def aggregate(details):
    c = Counter(d['verdict'] for d in details)
    n = len(details)
    ans = n - c['abstained']
    cited = sum(d['cited'] for d in details)
    exact = sum(d['exact_reference_cited'] for d in details)
    return {
        'checks': n,
        'matched': c['matched'],
        'answered': ans,
        'abstained': c['abstained'],
        'needs_review': c['needs_review'],
        'accuracy_of_answered': ratio(c['matched'], ans),
        'checked_fact_coverage': ratio(c['matched'], n),
        'evidence_coverage': ratio(cited, n),
        'cited_checks': cited,
        'exact_source_coverage': ratio(exact, n),
        'exact_source_checks': exact,
    }


def score_case(case, cand):
    facts = cand.get('facts', {})
    d = [check_one(check, facts.get(check['field'])) for check in case['checks']]
    trace = cand.get('trace', {})
    return {
        'id': case['id'],
        'company': case['name'],
        'kind': cand['kind'],
        **aggregate(d),
        'distinct_source_urls': len({canonical(u) for u in cand['page_urls'] if canonical(u)}),
        'distinct_source_hosts': len({host(u) for u in cand['page_urls'] if host(u)}),
        **{
            k: trace.get(k)
            for k in ('research_wall_seconds', 'reported_agent_minutes', 'fetch_seconds', 'metered_cost_usd', 'engine')
        },
        'details': d,
        'archive_status': cand.get('dossier_status'),
    }


def benchmark_report(data_dir=None, overrides=None):
    data_dir = Path(data_dir or DATA)
    gold = read(data_dir / 'gold.json')
    archived = read(data_dir / 'archived-cases.json')
    hosted = read(data_dir / 'hosted-cases.json')
    cases = []
    comparisons = []
    for g in gold['cases']:
        i = g['id']
        candidate = archived.get(i, hosted.get(i))
        if overrides is not None and (Path(overrides) / (i + '.json')).is_file():
            raw = read(Path(overrides) / (i + '.json'))
            if 'target' in raw:
                candidate = compact_dossier(raw)
            else:
                candidate = raw
            # Wrong company output is evaluated rather than silently swapped; do not trust metadata as evidence.
        if candidate is None:
            raise ValueError('Missing candidate: ' + i)
        result = score_case(g, candidate)
        cases.append(result)
        if i in hosted and overrides is None:
            richer = hosted[i]
            first = richer['source_pages'][0]
            home = dict(
                richer,
                kind='hosted_homepage_only',
                page_urls=[first['url']],
                trace=dict(richer['trace'], fetch_seconds=first['request_seconds']),
                facts={k: v for k, v in richer['facts'].items() if first['url'] in v['urls']},
            )
            one = score_case(g, home)
            comparisons.append(
                {
                    'id': i,
                    'company': g['name'],
                    'comparison': 'homepage versus homepage plus company history',
                    'homepage': {
                        k: one[k] for k in ('checks', 'matched', 'abstained', 'evidence_coverage', 'fetch_seconds')
                    },
                    'two_page': {
                        k: result[k] for k in ('checks', 'matched', 'abstained', 'evidence_coverage', 'fetch_seconds')
                    },
                }
            )
    if overrides is None and archived.get('_spotta_alternate'):
        g = next(c for c in gold['cases'] if c['id'] == 'spotta')
        alt = score_case(g, archived['_spotta_alternate'])
        orig = next(c for c in cases if c['id'] == 'spotta')
        keys = (
            'engine',
            'checks',
            'matched',
            'abstained',
            'exact_source_coverage',
            'research_wall_seconds',
            'reported_agent_minutes',
            'metered_cost_usd',
        )
        comparisons.append(
            {
                'id': 'spotta-archive',
                'company': g['name'],
                'comparison': 'two existing Spotta dossiers; not controlled trials',
                'original': {k: orig[k] for k in keys},
                'alternate': {k: alt[k] for k in keys},
            }
        )
    detail = [d for c in cases for d in c['details']]
    summary = {
        'companies': len(cases),
        **aggregate(detail),
        'wall_time_cases': sum(c['research_wall_seconds'] is not None for c in cases),
        'agent_minute_cases': sum(c['reported_agent_minutes'] is not None for c in cases),
        'fetch_latency_cases': sum(c['fetch_seconds'] is not None for c in cases),
        'cost_cases': sum(c['metered_cost_usd'] is not None for c in cases),
    }
    return {
        'edition': gold['edition'],
        'summary': summary,
        'cases': cases,
        'comparisons': comparisons,
        'limitations': LIMITS,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-dir', type=Path, default=DATA)
    p.add_argument(
        '--candidate-dir',
        type=Path,
        help='Optional <case-id>.json candidate overrides: a full target dossier or compact record',
    )
    p.add_argument('--output', type=Path, help='Write JSON instead of stdout')
    p.add_argument('--summary', action='store_true')
    args = p.parse_args()
    report = benchmark_report(args.data_dir, args.candidate_dir)
    out = json.dumps(report['summary'] if args.summary else report, indent=2, ensure_ascii=False) + '\n'
    if args.output:
        args.output.write_text(out, encoding='utf-8')
    else:
        print(out, end='')


if __name__ == '__main__':
    main()
