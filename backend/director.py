"""Durable, read-only public research director. No model, subscriptions, or external writes.
A preview is an exact, short-lived single-use receipt. All network access is through
the scoped discovery adapter; its aggregate budget is reserved BEFORE crossing I/O.
"""

import contextlib
import copy
from datetime import datetime, timezone
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import unicodedata
from urllib.parse import urlsplit
import uuid

SECTIONS = {
    'identity': (
        'Identity',
        'Identify the named organization at its official domain.',
        'identity',
        'identity official legal name company corporate about organization',
    ),
    'product': (
        'Product and buyer',
        'Identify named products, capabilities, workflows, applications, concrete tasks and target buyers.',
        'product',
        'product products offerings features solutions services customers buyer platform overview',
    ),
    'established': (
        'Origins',
        'Find a dated founding or incorporation claim, distinguishing the two.',
        'established',
        'founding founded incorporated established origins history story company',
    ),
    'leadership': (
        'Leadership',
        'Find an explicitly named and attributed founder or leader.',
        'leadership',
        'founder founders leadership team chief executive ceo company people about',
    ),
    'funding': (
        'Financing',
        'Look for explicitly dated funding rounds, not valuations or sales.',
        'funding',
        'funding fundraise round financing raised series investment capital investors press newsroom',
    ),
    'revenue': (
        'Revenue',
        'Look for recognized revenue, reporting period and currency; do not equate run rate or valuation.',
        'revenue',
        'revenue sales financial financials earnings income annual investor filing reports results',
    ),
    'run_rate': (
        'Revenue pace',
        'Find a dated source-attributed company-wide monthly revenue or annualized run rate; never substitute recognized sales.',
        'run_rate',
        'run rate annualized annualised arr monthly pace interview founder quarterly update',
    ),
    'product_line_revenue': (
        'Product-line revenue',
        'Find a dated product or segment revenue figure with its product boundary, currency and period.',
        'product_line_revenue',
        'product line segment vertical reporting breakdown revenue replicas license',
    ),
    'buyer_contract': (
        'Buyer contract',
        'Find a dated buyer-side signed order, named counterparty, scope, duration and amount; distinguish IDIQ ceilings, options, listing prices and financing.',
        'buyer_contract',
        'contract buyer order award procurement purchase agreement signed obligation contract term',
    ),
    'pricing': (
        'Pricing',
        'Find public pricing, applicable currency, billing interval and plan.',
        'pricing',
        'price prices pricing fee fees plans cost subscription commission',
    ),
    'customers': (
        'Customers and reach',
        'Check whose customers or users are counted and in which period.',
        'users_reach',
        'customer customers reach users subscribers members case study stories organizations',
    ),
    'headcount': (
        'Team size',
        'Look for a dated employee count and a clearly defined population.',
        'headcount',
        'headcount employees workforce staff people careers numbers team size',
    ),
}
MAX_REQUESTS_TOTAL = 120
MAX_PAGES_TOTAL = 40
PER_PAGE_BYTE_CAP = (768 + 128) * 1024
LEGACY_PAGE_BYTES = 524288
TERMINAL = ('completed', 'partial', 'cancelled', 'failed')
ACTIVE = ('queued', 'running')


class DirectorError(ValueError):
    pass


def guard(ok, msg):
    if not ok:
        raise DirectorError(msg)


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def pack(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':'))


def digest(x):
    return hashlib.sha256(pack(x).encode()).hexdigest()


def clean(s, n, label):
    guard(
        isinstance(s, str) and 1 <= len(s.strip()) <= n and not any(unicodedata.category(c).startswith('C') for c in s),
        f'Invalid {label}.',
    )
    return ' '.join(s.strip().split())


def integer(x, lo, hi, label):
    guard(type(x) is int and lo <= x <= hi, f'{label} must be between {lo} and {hi}.')
    return x


def url(s):
    from director_discovery import _url

    if not isinstance(s, str) or '?' in s or '#' in s:
        raise DirectorError('Use public HTTPS page URLs without query strings or fragments.')
    try:
        return _url(s)
    except ValueError as e:
        raise DirectorError(str(e)) from None


def host(s):
    return urlsplit(s).hostname


def words(s):
    return set(re.findall(r'[a-z0-9]+', s.casefold()))


def section_options():
    return [{'id': i, 'label': v[0], 'objective': v[1]} for i, v in SECTIONS.items()]


# Claim-specific public search drafts. These are local suggestions, never outbound requests.
_SEARCH_INTENT = {
    'identity': (
        'official company about legal name',
        'Official organization or legal registry, not a directory name match.',
    ),
    'product': (
        'product documentation platform use cases',
        'Product documentation and actual capabilities, not marketing adjectives.',
    ),
    'established': (
        'founded founding date company incorporation registry',
        'Separate reported business founding from legal incorporation.',
    ),
    'leadership': (
        'founder leadership team official company',
        'Explicit role attribution with a date or current primary page.',
    ),
    'funding': (
        'funding round announcement lead investor financing',
        'Completed round, amount, currency, date and named company; no valuation.',
    ),
    'revenue': (
        'annual report fiscal year recognized revenue financial statements',
        'Period-specific recognized revenue, not run rate or financing.',
    ),
    'run_rate': (
        'founder interview reported annualized run rate monthly revenue as of',
        'A dated original speaker/company statement with frequency and gross/net scope, not an annual account.',
    ),
    'product_line_revenue': (
        'segment product line revenue monthly annual financial disclosure',
        'Named product/segment, owner, period and currency. A subset is not additive to company-wide pace.',
    ),
    'buyer_contract': (
        'buyer procurement task order contract award firm fixed price term amount',
        'Buyer-side dated order with payee, deliverable, duration and amount; label a ceiling, option or supplier payout separately.',
    ),
    'pricing': ('official pricing plans billing subscription', 'Comparable plan, currency, interval and scope.'),
    'customers': (
        'customer count case studies active users reporting period',
        'Defined population, date and measurement basis.',
    ),
    'headcount': (
        'employee count headcount workforce reporting period',
        'Dated count, distinguishing employees from contractors and network members.',
    ),
}
# Local-only alternatives. No query is issued by constructing, sorting, or previewing these.
_TARGETED_SEARCH = {
    'funding': [
        (
            'issuer',
            'announces closed financing round amount date',
            'Issuer announcement, stage, explicit currency and date.',
        ),
        (
            'confirming_record',
            'securities filing financing issuance subscription amount date',
            'Independent filing or original reporting; reprints, investors and transaction counsel are not independent proof.',
        ),
    ],
    'revenue': [
        (
            'recognized',
            'audited financial statements fiscal year revenue consolidated turnover',
            'Period, scope, currency and whether gross/net.',
        ),
        (
            'independent_record',
            'annual accounts audited recognized revenue statutory filing',
            'Independent audit/registry with matched fiscal-year scope; do not substitute run rate.',
        ),
    ],
    'run_rate': [
        (
            'reported_pace',
            'founder CEO interview monthly revenue annualized run rate',
            'Locate dated testimony and original transcript.',
        ),
        (
            'subsequent_revision',
            'revenue run rate correction update as of annualized',
            'A distinct time vintage or correction, never an additive figure.',
        ),
    ],
    'product_line_revenue': [
        (
            'segment',
            'segment results revenue breakdown product line disclosure',
            'An exact scoped segment with period.',
        ),
        (
            'parent',
            'parent company total revenue segment eliminations period',
            'Reconcile nested/overlapping revenue; do not sum child and parent.',
        ),
    ],
    'buyer_contract': [
        (
            'buyer_side',
            'procurement task order award notice named supplier period value',
            'An actual order rather than a competitive vehicle ceiling.',
        ),
        (
            'contract_scope',
            'executed contract statement of work fixed minimum term renewal',
            'Separate supplier input spend, optional extensions, TCV, booked commitment and billed revenue.',
        ),
    ],
}


def _draft_query(target, terms, years):
    from retrieval import _query

    x = ' '.join((target, terms, *years))
    return _query(x if len(x) <= 140 else x[:140].rsplit(' ', 1)[0])


def _claim_topic_ids(question):
    q = question.casefold()
    terms = words(q)
    ids = [i for i, v in SECTIONS.items() if i != 'identity' and terms & words(v[3])]
    # A word like “revenue”, “line” or “monthly” alone should not open every commercial lens.
    strong = {
        'run_rate': r'run[- ]rate|annual[iz][se]d|annualized|annualised|\barr\b|monthly (?:gross |net )?(?:revenue|sales|pace)',
        'product_line_revenue': r'(?:product[- ]line|segment|vertical)\s+(?:level\s+)?(?:revenue|pace|sales)|revenue\s+(?:by|from)\s+(?:product|segment|vertical)',
        'buyer_contract': r'\b(?:contract(?:ed|s)?|task order|procurement|buyer[- ]side|purchase agreement|signed order|award notice|contract size|annual contract value)\b',
    }
    return [i for i in ids if i not in strong or re.search(strong[i], q)]


def claim_search_plan(target, question='', sections=None):
    from retrieval import _query

    target = _query(clean(target, 100, 'company'))
    question = clean(question, 350, 'public research question') if question else ''
    from director_discovery import _public_label

    if question:
        _public_label(question, 350)
    if sections is not None and sections != []:
        ids = section_ids(sections)
    else:
        terms = words(question)
        ids = _claim_topic_ids(question)
        if not ids:
            ids = ['identity', 'product', 'leadership', 'funding', 'revenue']
    # An explicit four-digit year helps select relevant sources without inventing an answer.
    years = list(dict.fromkeys(re.findall(r'\b(?:19|20)\d{2}\b', question)))[:2]
    drafts = []
    for sec in ids:
        terms, need = _SEARCH_INTENT[sec]
        base = target + ' ' + terms
        if years:
            base += ' ' + ' '.join(years)
        # Long company names should never cut a word or produce a credential-like token.
        if len(base) > 140:
            base = base[:140].rsplit(' ', 1)[0]
        drafts.append(
            {
                'section': sec,
                'label': SECTIONS[sec][0],
                'query': _query(base),
                'evidence_required': need,
                'priorities': [
                    {
                        'intent': key,
                        'query': _draft_query(target, copy, years),
                        'evidence_required': evidence,
                        'negative_control': 'Never treat a snippet, reprint, different firm or unmatched metric as proof.',
                    }
                    for key, copy, evidence in _TARGETED_SEARCH.get(sec, [])
                ],
            }
        )
    return {
        'target': target,
        'drafts': drafts,
        'search_requests': 0,
        'note': 'Local query drafts only. Choose one claim, review the exact public terms and approve each search separately.',
    }


def section_ids(s):
    guard(
        isinstance(s, list) and 1 <= len(s) <= len(SECTIONS) and all(isinstance(i, str) and i in SECTIONS for i in s),
        'Choose valid research sections.',
    )
    return list(dict.fromkeys(s))


def plan_research(company, homepage, question, *, sections=None, approved_urls=None, max_requests=None, max_pages=4):
    from director_discovery import _public_label

    target = _public_label(clean(company, 100, 'company'), 100)
    q = _public_label(clean(question, 350, 'public research question'), 350)
    guard(
        not re.search(
            r'(?i)(?:https?://|[\w.+-]+@[\w.-]+|\b(?:sk[-_]|gh[pousr]_|bearer |api[_-]?key\s*[:=]))', q + ' ' + target
        ),
        'Use public company terms, not URLs, credentials or private contact details.',
    )
    urls = list(dict.fromkeys([url(homepage)] + [url(s) for s in approved_urls or []]))
    guard(1 <= len(urls) <= 4, 'Select at most four public seed URLs. First must identify the official company site.')
    max_pages = integer(max_pages, 1, 20, 'Page budget')
    max_requests = integer(2 * max_pages if max_requests is None else max_requests, 2, 60, 'HTTP request budget')
    if sections is None or sections == []:
        tokens = words(q)
        priority = _claim_topic_ids(q)
        ids = ['identity'] + (priority or ['product'])
    else:
        ids = section_ids(sections)
    return {
        'target': target,
        'company': target,
        'question': q,
        'homepage': urls[0],
        'approved_urls': urls,
        'allowed_hosts': list(dict.fromkeys(host(u) for u in urls)),
        'max_pages': max_pages,
        'max_requests': max_requests,
        'per_page_byte_cap': PER_PAGE_BYTE_CAP,
        'max_bytes': PER_PAGE_BYTE_CAP * max_pages,
        'sections': [o for i in ids for o in section_options() if o['id'] == i],
        'claim_discovery': claim_search_plan(target, q, ids),
        'paid_calls': 0,
        'model_calls': 0,
        'scope_note': 'Read only the listed HTTPS hosts. Follow relevant links from them within the request and page limits. No model, outreach, private sources, or third-party search.',
    }


def _default_step(target, objective, urls, primary, cap, cancel, byte_cap=PER_PAGE_BYTE_CAP):
    from director_discovery import make_discovery_plan, run_discovery

    plan = make_discovery_plan(
        target, objective, urls, max_pages=1, max_requests=cap, max_bytes=byte_cap, timeout_seconds=15
    )
    return run_discovery(plan, consent=True, cancel_event=cancel)


def _default_verify(entity, sources):
    from director_verify import verify_claims

    return verify_claims(entity, sources, as_of=datetime.now(timezone.utc).date().isoformat())


def _log(j, event, detail, **more):
    j['history'].append(dict(at=stamp(), event=event, detail=detail, **more))
    j['history'] = j['history'][-160:]


def _remain(j):
    b = j['budget']
    b['remaining'] = max(0, b['max_requests'] - b['requests_observed'] - b['requests_unconfirmed'] - b['reserved'])
    b['max_bytes'] = j.get('per_page_byte_cap', LEGACY_PAGE_BYTES) * b['max_pages']
    b.setdefault('bytes_reserved', 0)
    b.setdefault('bytes_unconfirmed', 0)
    b['bytes_observed'] = j['usage'].get('observed_bytes', 0)
    b['bytes_remaining'] = max(0, b['max_bytes'] - b['bytes_reserved'] - b['bytes_observed'] - b['bytes_unconfirmed'])


def _public(j):
    x = {k: copy.deepcopy(v) for k, v in j.items() if not k.startswith('_')}
    x['usage']['research_wall_seconds'] = x['usage']['wall_seconds']
    return x


def _report(j):
    ss = [
        {
            k: v
            for k, v in s.items()
            if k
            in ('id', 'label', 'objective', 'state', 'detail', 'claim_ids', 'source_ids', 'context_only_source_ids')
        }
        for s in j['sections']
    ]
    content = {
        'target': j['target'],
        'company': j['target'],
        'homepage': j['homepage'],
        'question': j['question'],
        'sections': ss,
        'sources': j['sources'],
        'claims': j['claims'],
        'review_queue': j['review_queue'],
    }
    h = digest(content)
    if j.get('report_hash') != h:
        j['revision'] = j.get('revision', 0) + 1
        j['report_hash'] = h
        j['report'] = {**copy.deepcopy(content), 'id': j['id'], 'revision': j['revision'], 'hash': h, 'report_hash': h}


def _remaining_ids(j):
    return [i for i in j['_focus'] if next(s for s in j['sections'] if s['id'] == i)['state'] != 'corroborated']


class _Cancel:
    def __init__(self, db, jid, token):
        self.db = db
        self.id = jid
        self.token = token

    def is_set(self):
        with self.db._tx(False) as con:
            j = self.db._load(con, self.id)
        return j['state'] not in ACTIVE or (j.get('_lease') or {}).get('token') != self.token


class DirectorStore:
    def __init__(self, data_dir, *, collector=None, verifier=None):
        self.path = Path(data_dir)
        self.path.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.database = self.path / 'research-director.sqlite3'
        self.lockfile = self.path / 'research-director-worker.lock'
        self.collector = collector or _default_step
        self.verifier = verifier or _default_verify
        with self._tx() as con:
            con.execute('CREATE TABLE IF NOT EXISTS receipt (id TEXT PRIMARY KEY,exp REAL NOT NULL,body TEXT NOT NULL)')
            con.execute(
                'CREATE TABLE IF NOT EXISTS director_action (fingerprint TEXT PRIMARY KEY,jid TEXT NOT NULL,exp REAL NOT NULL,body TEXT NOT NULL)'
            )
            con.execute(
                'CREATE TABLE IF NOT EXISTS research_job (id TEXT PRIMARY KEY,state TEXT NOT NULL,busy INTEGER NOT NULL,created TEXT NOT NULL,body TEXT NOT NULL)'
            )
            con.execute('CREATE UNIQUE INDEX IF NOT EXISTS single_active_director ON research_job(busy) WHERE busy=1')

    @contextlib.contextmanager
    def _tx(self, write=True):
        db = sqlite3.connect(self.database, timeout=8, isolation_level=None)
        try:
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _load(self, con, jid):
        r = con.execute('SELECT body FROM research_job WHERE id=?', (jid,)).fetchone()
        if not r:
            raise KeyError('Unknown director job')
        return json.loads(r[0])

    def _save(self, con, j):
        _remain(j)
        j['updated'] = stamp()
        j['_generation'] = j.get('_generation', 0) + 1
        j['usage']['elapsed_since_approval_seconds'] = max(
            0, round(time.time() - j.get('_approved_at_epoch', datetime.fromisoformat(j['created']).timestamp()), 3)
        )
        occupied = int(j['state'] in ACTIVE or bool(j.get('_lease')))
        con.execute(
            'INSERT INTO research_job VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state,busy=excluded.busy,body=excluded.body',
            (j['id'], j['state'], occupied, j['created'], pack(j)),
        )

    def busy(self):
        with self._tx(False) as con:
            return bool(con.execute('SELECT 1 FROM research_job WHERE busy=1').fetchone())

    active = busy

    def _available(self, con, jid=None):
        guard(
            not con.execute('SELECT 1 FROM research_job WHERE busy=1 AND id!=?', (jid or '',)).fetchone(),
            'Another Director job is active. Pause it or wait for the in-flight page to finish.',
        )

    def plan(self, target, question, approved_urls, *, max_pages=4, max_requests=None, sections=None):
        guard(
            isinstance(approved_urls, list) and 1 <= len(approved_urls) <= 4,
            'Supply one to four public URLs; official company homepage first.',
        )
        p = plan_research(
            target,
            approved_urls[0],
            question,
            sections=sections,
            approved_urls=approved_urls,
            max_pages=max_pages,
            max_requests=max_requests,
        )
        exp = time.time() + 900
        p.update(
            plan_id=uuid.uuid4().hex, expires_at=datetime.fromtimestamp(exp, timezone.utc).isoformat(timespec='seconds')
        )
        p['digest'] = digest(p)
        with self._tx() as con:
            con.execute('DELETE FROM receipt WHERE exp<?', (time.time(),))
            con.execute('DELETE FROM receipt WHERE id IN(SELECT id FROM receipt ORDER BY exp DESC LIMIT -1 OFFSET 96)')
            con.execute('INSERT INTO receipt VALUES(?,?,?)', (p['plan_id'], exp, pack(p)))
        return p

    def start(self, plan, consent=False):
        guard(consent is True, 'Approve the exact public plan before running it.')
        guard(isinstance(plan, dict) and isinstance(plan.get('plan_id'), str), 'Missing plan receipt.')
        with self._tx() as con:
            row = con.execute('SELECT exp,body FROM receipt WHERE id=?', (plan['plan_id'],)).fetchone()
            guard(
                row and row[0] > time.time() and hmac.compare_digest(row[1].encode(), pack(plan).encode()),
                'The plan has changed, expired or already been used. Create a new preview.',
            )
            self._available(con)
            p = json.loads(row[1])
            sections = [
                dict(s, state='pending', detail='Not yet inspected.', attempts=0, claim_ids=[], source_ids=[])
                for s in p['sections']
            ]
            j = {
                **p,
                'id': uuid.uuid4().hex,
                'created': stamp(),
                'updated': stamp(),
                'state': 'queued',
                'detail': 'Approved plan is queued for public sources.',
                'budget': dict(
                    max_pages=p['max_pages'],
                    max_requests=p['max_requests'],
                    pages_attempted=0,
                    requests_observed=0,
                    requests_unconfirmed=0,
                    reserved=0,
                    remaining=p['max_requests'],
                    paid_calls=0,
                    model_calls=0,
                    metered_cost_usd=None,
                ),
                'usage': dict(
                    wall_seconds=0.0,
                    collection_wall_seconds=0.0,
                    elapsed_since_approval_seconds=0.0,
                    wall_time_incomplete=False,
                    observed_bytes=0,
                    metered_cost_usd=None,
                ),
                'sections': sections,
                'section_ids': [s['id'] for s in sections],
                'claims': [],
                'sources': [],
                'review_queue': [],
                'verification': {},
                'history': [],
                'revisions': [],
                '_focus': [s['id'] for s in sections],
                '_frontier': [{'url': u, 'title': 'Approved seed', 'source_url': None} for u in p['approved_urls']],
                '_visited': [],
                '_lease': None,
                '_pass': 1,
                '_approved_at_epoch': time.time(),
                'request_log': [],
            }
            _log(j, 'started', 'Started the approved scope; nothing has been fetched yet.')
            _report(j)
            self._save(con, j)
            con.execute('DELETE FROM receipt WHERE id=?', (p['plan_id'],))
            return _public(j)

    def create(
        self,
        company,
        homepage,
        question,
        *,
        sections=None,
        approved_urls=None,
        max_requests=None,
        max_pages=4,
        consent=False,
    ):
        guard(consent is True, 'Approval required.')
        urls = list(dict.fromkeys([homepage] + (approved_urls or [])))
        return self.start(
            self.plan(company, question, urls, sections=sections, max_requests=max_requests, max_pages=max_pages),
            consent,
        )

    def get(self, jid):
        with self._tx(False) as con:
            return _public(self._load(con, jid))

    def list(self):
        with self._tx(False) as con:
            return [
                {
                    k: j[k]
                    for k in (
                        'id',
                        'target',
                        'company',
                        'question',
                        'state',
                        'detail',
                        'created',
                        'updated',
                        'revision',
                        'report_hash',
                        'budget',
                        'usage',
                    )
                }
                for r in con.execute('SELECT body FROM research_job ORDER BY created DESC,rowid DESC')
                for j in [json.loads(r[0])]
            ]

    def pause(self, jid):
        with self._tx() as con:
            j = self._load(con, jid)
            if j['state'] == 'paused':
                return _public(j)
            guard(j['state'] in ACTIVE, 'Only active research can be paused.')
            j.update(
                state='paused', detail='Paused. An in-flight public request may finish; no new request is authorized.'
            )
            _log(j, 'paused', j['detail'])
            self._save(con, j)
            return _public(j)

    def cancel(self, jid):
        with self._tx() as con:
            j = self._load(con, jid)
            if j['state'] == 'cancelled':
                return _public(j)
            guard(j['state'] in ACTIVE + ('paused',), 'This pass is already finished.')
            j.update(state='cancelled', detail='Stopped by you; previous reviewed evidence remains accessible.')
            _log(j, 'cancelled', j['detail'])
            self._save(con, j)
            return _public(j)

    def resume(self, jid, consent=False, *, fingerprint=None):
        guard(consent is True, 'Resuming public requests requires explicit consent.')
        with self._tx() as con:
            j = self._load(con, jid)
            self._available(con, jid)
            guard(j['state'] == 'paused' and not j['_lease'], 'Wait until paused work has settled before resuming.')
            guard(
                j['budget']['remaining'] >= 2 and j['budget']['pages_attempted'] < j['budget']['max_pages'],
                'The prior budget is exhausted; approve a bounded retry.',
            )
            self._consume(con, j, 'resume', None, 0, None, fingerprint)
            j.update(state='queued', detail='Explicitly resumed within the original scope.')
            _log(j, 'resumed', j['detail'])
            self._save(con, j)
            return _public(j)

    def recover(self):
        fd = os.open(self.lockfile, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 0  # Never disturb a live worker.
            with self._tx() as con:
                rows = list(con.execute('SELECT body FROM research_job WHERE busy=1'))
                for row in rows:
                    j = json.loads(row[0])
                    b = j['budget']
                    if j['_lease']:
                        b['requests_unconfirmed'] += b['reserved']
                        b['bytes_unconfirmed'] = b.get('bytes_unconfirmed', 0) + b.get(
                            'bytes_reserved', LEGACY_PAGE_BYTES
                        )
                        b['bytes_reserved'] = 0
                        b['reserved'] = 0
                        j['_lease'] = None
                        j['usage']['wall_time_incomplete'] = True
                    if j['state'] in ACTIVE:
                        j['state'] = 'paused'
                    j['detail'] = (
                        'Recovered checkpoint. Unconfirmed in-flight allowance counts against budget; no automatic replay.'
                    )
                    _log(j, 'recovered', j['detail'])
                    self._save(con, j)
                return len(rows)
        finally:
            os.close(fd)

    def shutdown(self):
        with self._tx() as con:
            for row in list(con.execute("SELECT body FROM research_job WHERE state IN ('queued','running')")):
                j = json.loads(row[0])
                j.update(state='paused', detail='App closed; explicit resume required.')
                _log(j, 'shutdown', j['detail'])
                self._save(con, j)

    def _diff(self, j):
        from director_refresh import build_refresh_plan

        return build_refresh_plan(
            j['report'], [s for s in j['sources'] if s.get('current', True)], prior_run_id=j['id']
        )

    def refresh_plan(self, jid):
        return self._diff(self.get(jid))

    def _scope(self, j, action, sections, extra_requests, source_urls):
        guard(action in ('resume', 'retry', 'refresh'), 'Unknown action.')
        guard(not j['_lease'], 'Wait for the in-flight page to settle before planning another pass.')
        extra = integer(extra_requests, 0, 60, 'Additional HTTP requests')
        b = j['budget']
        unresolved = [s['id'] for s in j['sections'] if s['state'] != 'corroborated']
        urls = []
        diff_hash = None
        if action == 'resume':
            guard(
                j['state'] == 'paused' and extra == 0 and not source_urls and not sections,
                'Resume cannot alter the existing scope or budget.',
            )
            guard(b['remaining'] >= 2 and b['pages_attempted'] < b['max_pages'], 'The previous budget is exhausted.')
            ids = list(j['_focus'])
            mode = 'continue_current_pass'
        else:
            guard(
                j['state'] in ('paused', 'partial', 'completed', 'failed'), 'Finish or pause the previous pass first.'
            )
            if action == 'retry':
                ids = section_ids(unresolved if sections is None else sections)
                guard(set(ids) <= set(unresolved), 'Only unresolved sections may be retried.')
                known = {s['url'] for s in j['sources'] if s.get('current', True)}
            else:
                from director_refresh import approve_refresh

                guard(sections, 'Select affected sections before reviewing their refresh budget.')
                diff = self._diff(j)
                selection = approve_refresh(diff, diff['fingerprint'], consent=True, section_ids=section_ids(sections))
                wanted = set(selection['source_ids'])
                ids = selection['section_ids']
                diff_hash = diff['fingerprint']
                known = {
                    s['url']
                    for s in j['sources']
                    if s.get('current', True) and (s['id'] in wanted or set(ids) & set(s.get('section_ids', [])))
                }
                if not source_urls:
                    urls = sorted(known)
            if source_urls:
                guard(isinstance(source_urls, list) and len(source_urls) <= 40, 'Choose specific known sources.')
                urls = sorted(set(url(u) for u in source_urls))
                guard(set(urls) <= known, 'Choose only existing eligible sources from this report.')
            mode = 'exact_source_urls' if urls else 'original_approved_hosts'
            guard(b['max_requests'] + extra <= MAX_REQUESTS_TOTAL, 'Lifetime HTTP cap exceeded.')
            guard(
                b['remaining'] + extra >= 2
                and b['pages_attempted'] < min(MAX_PAGES_TOTAL, b['max_pages'] + extra // 2),
                'The prior budget is exhausted. Approve at least two additional HTTP requests per new page.',
            )
        return dict(
            job_id=j['id'],
            action=action,
            revision=j['revision'],
            report_hash=j['report_hash'],
            generation=j.get('_generation', 0),
            pass_number=j['_pass'],
            budget_hash=digest(b),
            state=j['state'],
            sections=list(ids),
            source_urls=urls,
            approved_urls=j['approved_urls'],
            allowed_hosts=j['allowed_hosts'],
            url_scope=mode,
            extra_requests=extra,
            remaining_before=b['remaining'],
            max_requests_before=b['max_requests'],
            max_requests_after=b['max_requests'] + extra,
            max_pages_after=min(MAX_PAGES_TOTAL, b['max_pages'] + extra // 2),
            max_bytes_before=b.get('max_bytes', j.get('per_page_byte_cap', LEGACY_PAGE_BYTES) * b['max_pages']),
            max_bytes_after=j.get('per_page_byte_cap', LEGACY_PAGE_BYTES)
            * min(MAX_PAGES_TOTAL, b['max_pages'] + extra // 2),
            public_only=True,
            paid_calls=0,
            refresh_diff_hash=diff_hash,
        )

    def action_plan(self, jid, action, *, sections=None, extra_requests=0, source_urls=None):
        """Local, single-use, 15-minute review of exact next operation. No I/O beyond SQLite."""
        with self._tx() as con:
            j = self._load(con, jid)
            scope = self._scope(j, action, sections, extra_requests, source_urls)
            exp = time.time() + 900
            receipt = dict(
                scope,
                action_id=uuid.uuid4().hex,
                expires_at=datetime.fromtimestamp(exp, timezone.utc).isoformat(timespec='seconds'),
            )
            receipt['fingerprint'] = digest(receipt)
            con.execute('DELETE FROM director_action WHERE exp<=?', (time.time(),))
            con.execute(
                'DELETE FROM director_action WHERE fingerprint IN(SELECT fingerprint FROM director_action ORDER BY exp DESC LIMIT -1 OFFSET 96)'
            )
            con.execute(
                'INSERT INTO director_action VALUES(?,?,?,?)', (receipt['fingerprint'], jid, exp, pack(receipt))
            )
            return receipt

    def _consume(self, con, j, action, ids, extra, source_urls, fingerprint):
        guard(
            isinstance(fingerprint, str) and re.fullmatch('[a-f0-9]{64}', fingerprint),
            'Preview and approve the exact action first.',
        )
        row = con.execute(
            'SELECT exp,body FROM director_action WHERE jid=? AND fingerprint=?', (j['id'], fingerprint)
        ).fetchone()
        guard(
            row and row[0] > time.time(),
            'The action receipt expired, was consumed or belongs to a different job. Review again.',
        )
        receipt = json.loads(row[1])
        scope = self._scope(j, action, ids, extra, source_urls)
        expected = {k: v for k, v in receipt.items() if k not in ('action_id', 'fingerprint', 'expires_at')}
        guard(
            hmac.compare_digest(pack(scope).encode(), pack(expected).encode()),
            'The selected scope, job generation or budget changed; review a fresh action.',
        )
        # Same transaction as state change. Invalidate all previews for this generation,
        # even two legitimately opened panels for the same revision. Roll back on failure.
        con.execute('DELETE FROM director_action WHERE jid=?', (j['id'],))
        return scope

    def retry(
        self,
        jid,
        sections=None,
        extra_requests=0,
        consent=False,
        *,
        fingerprint=None,
        source_urls=None,
        expected_revision=None,
        expected_hash=None,
    ):
        return self._repeat(
            jid,
            sections,
            extra_requests,
            consent,
            False,
            fingerprint=fingerprint,
            source_urls=source_urls,
            expected_revision=expected_revision,
            expected_hash=expected_hash,
        )

    def refresh(
        self,
        jid,
        consent=False,
        sections=None,
        extra_requests=0,
        *,
        fingerprint=None,
        expected_revision=None,
        expected_hash=None,
        source_urls=None,
    ):
        return self._repeat(
            jid,
            sections,
            extra_requests,
            consent,
            True,
            fingerprint=fingerprint,
            source_urls=source_urls,
            expected_revision=expected_revision,
            expected_hash=expected_hash,
        )

    def _repeat(
        self,
        jid,
        ids,
        extra,
        consent,
        refresh,
        *,
        fingerprint,
        expected_revision=None,
        expected_hash=None,
        source_urls=None,
    ):
        guard(consent is True, 'Approve the selected sections and any extra public request budget.')
        with self._tx() as con:
            j = self._load(con, jid)
            self._available(con, jid)
            guard(
                expected_revision is None or expected_revision == j['revision'],
                'Report revision changed; review the refresh plan again.',
            )
            guard(
                expected_hash is None or expected_hash == j['report_hash'],
                'Report hash changed; review the refresh plan again.',
            )
            scope = self._consume(con, j, 'refresh' if refresh else 'retry', ids, extra, source_urls, fingerprint)
            ids = scope['sections']
            b = j['budget']
            pages = scope['max_pages_after']
            if scope['source_urls']:
                j['_frontier'] = [
                    {'url': u, 'title': 'Approved exact source', 'source_url': u} for u in scope['source_urls']
                ]
                j['_exact_only'] = True
            else:
                j['_exact_only'] = False
            j['revisions'].append(
                {
                    'revision': j['revision'],
                    'hash': j['report_hash'],
                    'at': stamp(),
                    'sections': copy.deepcopy([s for s in j['sections'] if s['id'] in ids]),
                    'claims': copy.deepcopy(
                        [c for c in j['claims'] if c.get('field', c.get('field_id')) in {SECTIONS[i][2] for i in ids}]
                    ),
                }
            )
            j['revisions'] = j['revisions'][-20:]
            j['_focus'] = ids
            j['_force'] = ids[:] if refresh else []
            j['_pass'] += 1
            j['_visited'] = []
            b['max_requests'] += extra
            b['max_pages'] = pages
            j.update(
                state='queued',
                detail='Refreshing selected evidence.' if refresh else 'Retrying only unresolved selected sections.',
            )
            _log(j, 'refresh' if refresh else 'retry', j['detail'], sections=ids, extra_requests=extra)
            self._save(con, j)
            return _public(j)

    def _pending(self, j):
        pending = set(_remaining_ids(j)) | set(j.get('_force', []))
        return [i for i in j['_focus'] if i in pending]

    def _choose(self, j):
        pending = self._pending(j)
        if not pending:
            return None
        frontier = [u for u in j['_frontier'] if u['url'] not in j['_visited']]
        if not frontier:
            return None
        from retrieval import claim_lead_score

        def ranked(sec, u):
            row = next(s for s in j['sections'] if s['id'] == sec)
            rel = claim_lead_score(sec, u.get('title', ''), u['url'])
            second = 1 if row['state'] == 'attributed' and host(u['url']) != host(j['homepage']) else 0
            tokens = words(j['target']) - {'ai', 'inc', 'llc', 'ltd', 'limited', 'group', 'company', 'the'}
            pathwords = words((u.get('title') or '') + ' ' + urlsplit(u['url']).path)
            specific = bool(tokens & pathwords)
            path = urlsplit(u['url']).path.lower().strip('/')
            directory = path in {
                'news',
                'blog',
                'articles',
                'press',
                'events',
                'funding-rounds',
                'funding',
                'newsroom',
                'topics',
                'category',
                'tags',
            } or any(x in '/' + path + '/' for x in ('/tag/', '/tags/', '/category/', '/categories/'))
            return (
                int(not rel['conflicting']),
                int(rel['strong']),
                int(not directory),
                int(row['state'] not in ('attributed', 'corroborated')),
                -row['attempts'],
                int(specific),
                rel['score'] + second,
                int(u['source_url'] is None),
                -j['_frontier'].index(u),
                -pending.index(sec),
            )

        choices = [(sec, u) for sec in pending for u in frontier]
        # Never spend a recognised financing article on fiscal revenue merely to equalize attempts.
        choices = [
            (sec, u) for sec, u in choices if not claim_lead_score(sec, u.get('title', ''), u['url'])['conflicting']
        ]
        return max(choices, key=lambda pair: ranked(*pair)) if choices else None

    def _settle(self, j):
        if j['state'] not in ACTIVE:
            return
        chosen = self._choose(j)
        if (
            chosen is not None
            and j['budget']['remaining'] >= 2
            and j['budget']['pages_attempted'] < j['budget']['max_pages']
        ):
            return
        for s in j['sections']:
            if s['id'] in j['_focus'] and s['state'] in ('pending', 'investigating'):
                s.update(state='unresolved', detail='No eligible source established this section.')
        all_done = all(s['state'] == 'corroborated' for s in j['sections']) and not j.get('_force')
        if all_done:
            why = 'Every requested section has a corroborated claim; inspect exact excerpts and remaining caveats.'
        elif not chosen:
            why = 'No further eligible links in the approved scope. Unresolved or single-source findings remain marked.'
        else:
            why = 'Approved HTTP or page budget reached. Partial and conflicted findings remain visible.'
        j.update(state='completed' if all_done else 'partial', detail=why)
        _log(j, 'pass_finished', why)
        _report(j)

    def _normalize_source(self, raw, j, selected):
        if not isinstance(raw, dict):
            return None
        try:
            u = url(raw.get('url'))
            requested = url(raw.get('requested_url') or selected)
        except ValueError:
            return None
        if host(u) not in j['allowed_hosts'] or requested != selected:
            return None
        text = raw.get('excerpt')
        a = raw.get('excerpt_start')
        b = raw.get('excerpt_end')
        if (
            not isinstance(text, str)
            or not 1 <= len(text) <= 200
            or len(text.split()) > 25
            or type(a) != int
            or type(b) != int
            or not 0 <= a < b <= 2_000_000
            or b - a != len(text)
        ):
            return None
        if not all(
            isinstance(raw.get(k), str) and re.fullmatch(r'[a-fA-F0-9]{64}', raw[k])
            for k in ('content_sha256', 'normalized_text_sha256')
        ):
            return None
        try:
            got = datetime.fromisoformat(raw['retrieved_at'].replace('Z', '+00:00'))
            assert got.tzinfo
        except (ValueError, AttributeError, TypeError, KeyError, AssertionError):
            return None
        x = {
            k: raw[k]
            for k in (
                'excerpt',
                'excerpt_start',
                'excerpt_end',
                'content_sha256',
                'normalized_text_sha256',
                'retrieved_at',
            )
        }
        x.update(
            url=u,
            requested_url=requested,
            label=str(raw.get('title') or host(u))[:220],
            title=str(raw.get('title') or host(u))[:220],
            excerpt_sha256=hashlib.sha256(text.encode()).hexdigest(),
            method='captured_public_excerpt',
            section_ids=[],
            current=True,
            relevance=raw.get('relevance')
            if raw.get('relevance') in ('context_only', 'keyword_overlap')
            else 'not_measured',
            matched_terms=[str(t)[:40] for t in (raw.get('matched_terms') or [])[:30]],
        )
        if raw.get('financial_context') in ('complete_sentence', 'excerpt_only'):
            x['financial_context'] = raw['financial_context']
        # Preserve only grouping cues generated from a public capture. Importantly,
        # a page cannot set attribution_verified, independence_basis or attest authorship.
        if raw.get('origin_role') in (
            'wire_release',
            'declared_reprint',
            'declared_canonical',
            'publisher_interview_video_family',
        ):
            x['origin_role'] = raw['origin_role']
        if isinstance(raw.get('source_group'), str) and re.fullmatch(r'youtube:[A-Za-z0-9_-]{11}', raw['source_group']):
            x['source_group'] = raw['source_group']
        if raw.get('origin_url'):
            try:
                x['origin_url'] = url(raw['origin_url'])
            except ValueError:
                pass
        existing = [s for s in j['sources'] if s.get('url') == u and s.get('current', True)]
        # Never accumulate a second quote from the same version of a published page.
        # Earliest retained receipt wins even if marketing HTML changes but visible text does not,
        # or if a historical version reappears. Don't credit discarded words as evidence.
        same = next(
            (s for s in j['sources'] if s['url'] == u and s['normalized_text_sha256'] == x['normalized_text_sha256']),
            None,
        )
        for other in existing:
            if other is not same:
                other['current'] = False
        if same:
            same['current'] = True
            same['last_checked_at'] = x['retrieved_at']
            if same['excerpt_sha256'] != x['excerpt_sha256'] or same['excerpt_start'] != a:
                _log(
                    j,
                    'excerpt_limit',
                    'Retained the original excerpt for this unchanged page version; additional wording was not saved.',
                    url=u,
                    source_id=same['id'],
                )
            return same
        x['id'] = 'DS%03d' % (len(j['sources']) + 1)
        j['sources'].append(x)
        return x

    def _assign(self, j, result):
        if not isinstance(result, dict) or not isinstance(result.get('claims'), list):
            raise DirectorError('Verifier receipt unavailable.')
        allowed = {s['id'] for s in j['sources'] if s.get('current', True)}
        claims = []
        seen = set()
        for obj in result['claims'][:200]:
            if not isinstance(obj, dict) or obj.get('state') not in (
                'single_source',
                'corroborated',
                'contradicted',
                'abstained',
            ):
                continue
            c = copy.deepcopy(obj)
            refs = c.get('source_ids') or []
            if not isinstance(refs, list) or any(not isinstance(s, str) or s not in allowed for s in refs):
                continue
            if c['state'] != 'abstained' and not refs:
                continue
            cid = (
                c.get('id') or c.get('claim_id') or 'C' + digest((c.get('field'), c.get('value'), c.get('period')))[:16]
            )
            if not isinstance(cid, str) or cid in seen:
                continue
            c['id'] = cid
            c['source_ids'] = refs
            claims.append(c)
            seen.add(cid)
        # A targeted refresh must not silently edit conclusions in the other sections.
        focus = set(j['_focus'])
        fields = {SECTIONS[s][2] for s in focus}
        preserved = [c for c in j['claims'] if c.get('field') not in fields]
        j['claims'] = preserved + [c for c in claims if c.get('field') in fields]
        review = result.get('review_queue', [])
        prev = [r for r in j.get('review_queue', []) if r.get('field') and r.get('field') not in fields]
        current = [
            copy.deepcopy(r) for r in review if isinstance(r, dict) and (not r.get('field') or r.get('field') in fields)
        ]
        j['review_queue'] = (prev + current)[:240]
        if not j['review_queue']:
            j['review_queue'] = [
                {
                    'field': c['field'],
                    'reason': c.get('reason', c['state']),
                    'source_ids': c['source_ids'],
                    'claim_id': c['id'],
                    'category': c['state'],
                }
                for c in j['claims']
                if c.get('state') != 'corroborated'
            ]
        j['verification'] = {
            **{k: copy.deepcopy(v) for k, v in result.items() if k in ('summary', 'limitations')},
            'claims': copy.deepcopy(j['claims']),
            'review_queue': copy.deepcopy(j['review_queue']),
        }
        stats = j['verification'].get('summary') or {}
        stats = dict(stats)
        stats['by_state'] = {
            state: sum(c['state'] == state for c in j['claims'])
            for state in ('single_source', 'corroborated', 'contradicted', 'abstained')
        }
        stats['independent_claims'] = stats['by_state']['corroborated']
        j['verification']['summary'] = stats
        for s in j['sections']:
            if s['id'] not in focus:
                continue
            group = [c for c in j['claims'] if c.get('field') == SECTIONS[s['id']][2]]
            states = {c['state'] for c in group}
            if 'contradicted' in states:
                state = 'conflicted'
                detail = 'Sources or comparable figures disagree; resolve before relying on this.'
            elif 'corroborated' in states and not ('single_source' in states or 'abstained' in states):
                state = 'corroborated'
                detail = 'The captured evidence supports a corroborated finding.'
            elif 'single_source' in states or 'corroborated' in states:
                state = 'attributed'
                detail = 'An attributed finding is available; unresolved evidence still needs review.'
            else:
                state = 'unresolved'
                detail = 'The checked excerpts do not establish this section.'
            refs = list(dict.fromkeys(r for c in group for r in c.get('source_ids', [])))
            context_ids = [
                v['id']
                for v in j['sources']
                if v.get('current', True) and s['id'] in v.get('section_ids', []) and v['id'] not in refs
            ]
            if state == 'unresolved' and context_ids:
                detail = 'Relevant captured material exists, but it does not yet establish the requested field, measurement basis, period or identity.'
            s.update(
                state=state,
                detail=detail,
                claim_ids=[c['id'] for c in group],
                source_ids=refs,
                context_only_source_ids=context_ids,
            )

    def tick(self):
        """Advance once through ONE scoped public page, outside SQLite locks. Returns
        updated public job or None when idle/busy. No model or paid fallback."""
        fd = os.open(self.lockfile, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return None
            with self._tx() as con:
                row = con.execute("SELECT body FROM research_job WHERE busy=1 LIMIT 1").fetchone()
                if not row:
                    return None
                j = json.loads(row[0])
                if j['_lease']:
                    # We hold the worker flock: prior process died before its receipt.
                    b = j['budget']
                    b['requests_unconfirmed'] += b['reserved']
                    b['bytes_unconfirmed'] = b.get('bytes_unconfirmed', 0) + b.get('bytes_reserved', LEGACY_PAGE_BYTES)
                    b['bytes_reserved'] = 0
                    b['reserved'] = 0
                    j['_lease'] = None
                    if j['state'] in ACTIVE:
                        j['state'] = 'paused'
                    j['usage']['wall_time_incomplete'] = True
                    j['detail'] = 'Previous request receipt missing. Budget reserved; explicit resume required.'
                    _log(j, 'interrupted', j['detail'])
                    self._save(con, j)
                    return _public(j)
                if j['state'] not in ACTIVE:
                    return None
                self._settle(j)
                if j['state'] not in ACTIVE:
                    self._save(con, j)
                    return _public(j)
                section, candidate = self._choose(j)
                u = candidate['url']
                b = j['budget']
                cap = min(4, b['remaining'])
                token = uuid.uuid4().hex
                j['_lease'] = {'token': token, 'url': u, 'section': section, 'cap': cap}
                j['_visited'].append(u)
                b['pages_attempted'] += 1
                b['reserved'] = cap
                byte_cap = j.get('per_page_byte_cap', LEGACY_PAGE_BYTES)
                b['bytes_reserved'] = byte_cap
                j['state'] = 'running'
                sec = next(s for s in j['sections'] if s['id'] == section)
                sec['attempts'] += 1
                j['detail'] = 'Reading ' + u + ' for ' + sec['label'] + '.'
                _log(j, 'page_reserved', j['detail'], section=section, url=u, max_http=cap, max_body_bytes=byte_cap)
                self._save(con, j)
            timer = time.monotonic()
            cancel = _Cancel(self, j['id'], token)
            raw = None
            error = None
            try:
                # The first approved seed is the page actually scheduled. Remaining exact-host
                # seeds authorize observed cross-host links without spending any extra page.
                others = []
                allowed_host = {host(u)}
                for seed in j['approved_urls']:
                    h = host(seed)
                    if h not in allowed_host:
                        others.append(seed)
                        allowed_host.add(h)
                if not cancel.is_set():
                    objective = (SECTIONS[section][1] + ' ' + j['question'])[:500]
                    args = (j['target'], objective, [u] + others, u, cap, cancel)
                    raw = (
                        self.collector(*args, byte_cap=byte_cap)
                        if self.collector is _default_step
                        else self.collector(*args)
                    )
                else:
                    raw = {
                        'state': 'cancelled',
                        'usage': {'requests': 0, 'bytes': 0, 'paid_calls': 0, 'model_calls': 0},
                        'sources': [],
                    }
                guard(isinstance(raw, dict), 'Invalid collection receipt.')
                usage = raw.get('usage') or {}
                n = usage.get('requests')
                guard(
                    type(n) is int
                    and 0 <= n <= cap
                    and usage.get('paid_calls', 0) == 0
                    and usage.get('model_calls', 0) == 0,
                    'Invalid usage receipt. Reserved limit retained.',
                )
            except Exception as ex:
                error = 'No trustworthy usage receipt for this attempt. Check the job before resuming.'
                raw = None
            elapsed = round(time.monotonic() - timer, 4)
            with self._tx() as con:
                fresh = self._load(con, j['id'])
                if (fresh.get('_lease') or {}).get('token') != token:
                    return _public(fresh)
                j = fresh
                b = j['budget']
                j['_lease'] = None
                b['reserved'] = 0
                b['bytes_reserved'] = 0
                j['usage']['collection_wall_seconds'] = round(j['usage'].get('collection_wall_seconds', 0) + elapsed, 4)
                j['usage']['wall_seconds'] = round(j['usage']['wall_seconds'] + elapsed, 4)
                if raw is None:
                    b['requests_unconfirmed'] += cap
                    b['bytes_unconfirmed'] = b.get('bytes_unconfirmed', 0) + byte_cap
                    if j['state'] in ACTIVE:
                        j['state'] = 'paused'
                    j['detail'] = error
                    _log(j, 'receipt_unknown', error, url=u, unconfirmed_allowance=cap)
                    self._save(con, j)
                    return _public(j)
                b['requests_observed'] += n
                _remain(j)
                bytes_receipt = usage.get('bytes')
                if type(bytes_receipt) is int and 0 <= bytes_receipt <= byte_cap:
                    j['usage']['observed_bytes'] = j['usage'].get('observed_bytes', 0) + bytes_receipt
                else:
                    b['bytes_unconfirmed'] = b.get('bytes_unconfirmed', 0) + byte_cap
                for row in (raw.get('requests') or [])[:n]:
                    if not isinstance(row, dict):
                        continue
                    try:
                        dest = url(row.get('url'))
                    except ValueError:
                        continue
                    if host(dest) not in j['allowed_hosts']:
                        continue
                    j.setdefault('request_log', []).append(
                        dict(
                            section=section,
                            pass_number=j['_pass'],
                            url=dest,
                            kind=str(row.get('kind', ''))[:25],
                            outcome=str(row.get('outcome', ''))[:80],
                            status=row.get('status') if type(row.get('status')) is int else None,
                            bytes=row.get('bytes') if type(row.get('bytes')) is int else None,
                            at=str(row.get('at') or stamp())[:42],
                        )
                    )
                verify_timer = time.monotonic()
                _log(
                    j,
                    'page_receipt',
                    'Recorded actual collector usage.',
                    section=section,
                    url=u,
                    requests=n,
                    seconds=elapsed,
                    collector_state=str(raw.get('state', 'unknown'))[:40],
                    failures=[str(f)[:250] for f in (raw.get('failures') or [])[:4]],
                )
                if j['state'] == 'cancelled':
                    self._save(con, j)
                    return _public(j)
                newly = []
                for source in (raw.get('sources') or [])[:3]:
                    if isinstance(source, dict):
                        s = self._normalize_source(source, j, u)
                        if s is not None:
                            if section not in s['section_ids']:
                                s['section_ids'].append(section)
                            newly.append(s['id'])
                # Only trust links actually parsed by collector on an approved origin.
                if not j.get('_exact_only'):
                    known = {l['url'] for l in j['_frontier']}
                    for link in (raw.get('leads') or [])[:18]:
                        if not isinstance(link, dict):
                            continue
                        try:
                            dest = url(link.get('url'))
                            src = url(link.get('source_url'))
                        except ValueError:
                            continue
                        if (
                            host(dest) in j['allowed_hosts']
                            and (src == u or src in [s['url'] for s in j['sources'] if s['id'] in newly])
                            and dest not in known
                            and len(known) < 100
                        ):
                            j['_frontier'].append(
                                {'url': dest, 'title': str(link.get('title', ''))[:180], 'source_url': src}
                            )
                            known.add(dest)
                if newly and section in j.get('_force', []):
                    j['_force'].remove(section)
                try:
                    verification = self.verifier(
                        {'name': j['target'], 'domain': host(j['homepage'])},
                        [s for s in j['sources'] if s.get('current', True)],
                    )
                    self._assign(j, verification)
                except Exception:
                    j['detail'] = 'Public excerpts were retained; local verification could not finish.'
                    if j['state'] in ACTIVE:
                        j['state'] = 'paused'
                    _log(j, 'verification_issue', j['detail'])
                _report(j)
                self._settle(j)
                j['usage']['wall_seconds'] = round(j['usage']['wall_seconds'] + time.monotonic() - verify_timer, 4)
                self._save(con, j)
                return _public(j)
        finally:
            os.close(fd)
