"""Read-only graph index over explicit, stored director receipts. No requests or inference."""

from collections import defaultdict
import json, re
from urllib.parse import urlsplit


def norm(v):
    return ' '.join(str(v or '').strip().casefold().split())


def exact_entity(job):
    from monitoring import _url

    name = str(job.get('company') or job.get('target') or '').strip()
    try:
        host = urlsplit(_url(job.get('homepage') or '')).hostname
    except (ValueError, TypeError):
        return None
    if not name or not host:
        return None
    # No fuzzy name match or automatic parent/subsidiary merging.
    return name, host.lower()


def get_memory(store, query='', limit=80):
    if not isinstance(query, str) or len(query) > 200:
        raise ValueError('Search text must be under 200 characters.')
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Invalid result limit.')
    q = norm(query)
    entities = {}
    sources = {}
    claims = {}
    seen_refs = 0
    raw = store.list()
    if not isinstance(raw, list):
        raise ValueError('Unexpected director index.')
    truncated = len(raw) > 200
    for row in raw[:200]:
        if not isinstance(row, dict) or not isinstance(row.get('id'), str):
            continue
        try:
            job = store.get(row['id'])
        except (ValueError, KeyError):
            continue
        if not job or job.get('state') in ('queued', 'running'):
            continue
        identity = exact_entity(job)
        if identity is None:
            continue
        name, host = identity
        report = job.get('report') or job
        rev = report.get('revision', job.get('revision'))
        entity_key = (norm(name), host)
        eid = '|'.join(entity_key)
        e = entities.setdefault(
            entity_key,
            {'id': eid, 'name': name, 'domain': host, 'job_ids': [], 'source_versions': 0, 'claim_records': 0},
        )
        if job['id'] not in e['job_ids']:
            e['job_ids'].append(job['id'])
        for src in report.get('sources', []) or []:
            if not isinstance(src, dict):
                continue
            from monitoring import _url

            try:
                u = _url(src.get('url', ''))
            except ValueError:
                continue
            h = src.get('content_sha256')
            if not isinstance(h, str) or len(h) != 64 or any(c not in '0123456789abcdef' for c in h):
                continue
            key = (u, h)
            s = sources.setdefault(
                key,
                {
                    'url': u,
                    'content_sha256': h,
                    'job_ids': [],
                    'retrieved_at': src.get('retrieved_at'),
                    'entity_ids': [],
                },
            )
            if job['id'] not in s['job_ids']:
                s['job_ids'].append(job['id'])
                seen_refs += 1
            if eid not in s['entity_ids']:
                s['entity_ids'].append(eid)
                e['source_versions'] += 1
        for c in report.get('claims', []) or []:
            if not isinstance(c, dict) or not c.get('field'):
                continue
            field = norm(c.get('field'))
            period = norm(c.get('period'))
            unit = norm(c.get('unit'))
            basis = norm(c.get('basis'))
            kind = norm(c.get('period_kind'))
            # A missing period must not fuse assertions across runs.
            absolute = (
                bool(re.fullmatch(r'(?:\d{4}(?:-\d{2}(?:-\d{2})?)?|fy\s*\d{4}|q[1-4]\s+\d{4})', period))
                and kind != 'capture_date_not_effective_date'
            )
            group = (
                (eid, field, period, unit, basis)
                if absolute and basis
                else (eid, field, period or 'unscoped', unit, basis, job['id'])
            )
            cgroup = claims.setdefault(
                group,
                {
                    'entity_id': eid,
                    'company': name,
                    'domain': host,
                    'field': c.get('field'),
                    'period': c.get('period'),
                    'unit': c.get('unit'),
                    'basis': c.get('basis'),
                    'period_kind': c.get('period_kind'),
                    'job_ids': [],
                    'records': [],
                },
            )
            if job['id'] not in cgroup['job_ids']:
                cgroup['job_ids'].append(job['id'])
            cgroup['records'].append(
                {
                    'job_id': job['id'],
                    'revision': rev,
                    'value': c.get('value'),
                    'state': c.get('state', 'abstained'),
                    'source_ids': c.get('source_ids', []),
                    'basis': c.get('basis'),
                    'historical_source_ids': [
                        i
                        for i in c.get('source_ids', [])
                        if any(x.get('id') == i and x.get('current', True) is False for x in report.get('sources', []))
                    ],
                }
            )
            e['claim_records'] += 1

    def match(x):
        return not q or q in norm(json.dumps(x, ensure_ascii=False, sort_keys=True, default=str))

    er = [x for x in entities.values() if match(x)]
    cr = [x for x in claims.values() if match(x)]
    sr = [x for x in sources.values() if match(x)]
    return {
        'entities': er[:limit],
        'claims': cr[:limit],
        'sources': sr[:limit],
        'summary': {
            'entities': len(entities),
            'claim_groups': len(claims),
            'source_versions': len(sources),
            'source_receipt_links': seen_refs,
            'duplicate_source_receipts': max(0, seen_refs - len(sources)),
        },
        'limitations': [
            'An index of existing director receipts, not a certified knowledge graph. No inferred links or cross-company claim merging. Missing or relative period, missing basis and observation dates remain run-specific. Only latest stored job reports indexed; prior history stays in each job.'
        ]
        + (['Only newest 200 jobs inspected.'] if truncated else []),
    }
