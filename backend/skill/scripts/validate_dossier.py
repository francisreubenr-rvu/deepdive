import json, sys, math, re, copy
from datetime import date, timedelta
from calendar import monthrange
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse
from pathlib import Path

FACTS = ('website', 'linkedin', 'founder_bio', 'established', 'headcount', 'users_reach', 'revenue', 'funding')
NUMERIC = set(FACTS[-4:])


def validate(doc):
    errors = []

    def err(msg):
        errors.append(msg)

    def require(v, msg):
        if not v:
            err(msg)

    def obj(x):
        return x if isinstance(x, dict) else {}

    def arr(x):
        return x if isinstance(x, list) else []

    def txt(x):
        return isinstance(x, str) and bool(x.strip())

    def validdate(x):
        try:
            return date.fromisoformat(x) if isinstance(x, str) else None
        except ValueError:
            return None

    def date_range(x):
        if not isinstance(x, str):
            return None
        if re.fullmatch(r'\d{4}', x):
            try:
                return date(int(x), 1, 1), date(int(x), 12, 31)
            except ValueError:
                return None
        if re.fullmatch(r'\d{4}-\d{2}', x):
            try:
                y, m = map(int, x.split('-'))
                return date(y, m, 1), date(y, m, monthrange(y, m)[1])
            except ValueError:
                return None
        d = validdate(x)
        return (d, d) if d else None

    def money_mentions(t):
        # A conservative numeric cross-check for attributed currency text, not signature validation.
        # Accept familiar compact/expanded forms and do not equate distinct currency codes.
        if not isinstance(t, str):
            return set()
        curr = r"(?:USD\s*|US\$\s*|\$\s*|EUR\s*|€\s*|GBP\s*|£\s*|INR\s*|₹\s*|AUD\s*|CAD\s*|JPY\s*|¥\s*)"
        n = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
        mag = r"(?:billion|million|thousand|crore|lakh|bn|mn|[bmk])"
        pat = (
            r"(?<![\w$])(?P<currency>"
            + curr
            + r")(?P<a>"
            + n
            + r")\s*(?P<sa>"
            + mag
            + r")?(?![\w])(?:\s*(?:–|—|-|\bto\b)\s*(?P<c2>"
            + curr
            + r")?(?P<b>"
            + n
            + r")\s*(?P<sb>"
            + mag
            + r")?(?![\w]))?"
        )
        units = {'$': 'USD', 'US$': 'USD', '€': 'EUR', '£': 'GBP', '₹': 'INR', '¥': 'JPY'}
        scales = {
            '': 1,
            'k': 1000,
            'thousand': 1000,
            'm': 1000000,
            'mn': 1000000,
            'million': 1000000,
            'b': 1000000000,
            'bn': 1000000000,
            'billion': 1000000000,
            'crore': 10000000,
            'lakh': 100000,
        }
        out = set()
        for m in re.finditer(pat, t, re.I):
            cur = m['currency'].strip().upper()
            sa = (m['sa'] or m['sb'] or '').lower()
            sb = (m['sb'] or m['sa'] or '').lower()
            if m['c2'] and units.get(m['c2'].strip().upper(), m['c2'].strip().upper()) != units.get(cur, cur):
                # Do not normalize a cross-currency range; fail conservatively via unmatched sentinel.
                out.add(('MIXED', Decimal(0)))
                continue
            try:
                out.add((units.get(cur, cur), Decimal(m['a'].replace(',', '')) * scales[sa]))
                if m['b']:
                    out.add((units.get(cur, cur), Decimal(m['b'].replace(',', '')) * scales[sb]))
            except (InvalidOperation, KeyError):
                continue
        return out

    def precision_date(x, tag, cutoff):
        if x is None:
            return
        span = date_range(x)
        require(span is not None and (not cutoff or span[1] <= cutoff), tag + ': invalid or post-cutoff calendar date')

    def dated_source_ids(x, tag):
        if x is None:
            return
        require(
            isinstance(x, list)
            and 1 <= len(x) <= 20
            and all(isinstance(v, str) and bool(v) for v in x)
            and len(set(v for v in x if isinstance(v, str))) == len(x),
            tag + ': date_source_ids must be distinct references',
        )

    def url(x):
        if not txt(x):
            return False
        try:
            p = urlparse(x)
            return p.scheme in ('https', 'http') and bool(p.hostname) and not p.username and not p.password
        except ValueError:
            return False

    def num(x):
        return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)

    require(doc.get('schema_version') == '1.0', 'schema_version must be 1.0')
    complete = doc.get('status') == 'complete'
    require(doc.get('status') in ('complete', 'partial'), 'status must be complete or partial')
    if not complete:
        require(any(txt(x) for x in arr(doc.get('gaps'))), 'partial report requires substantive gaps')
    scope = obj(doc.get('scope'))
    scope_fields = ('company', 'domain', 'geo', 'buyer', 'offer')
    for k in scope_fields:
        require(txt(scope.get(k)), f'scope.{k} required')
    require(url(scope.get('domain')), 'scope.domain must be a URL')
    require(scope.get('scope_status') in ('confirmed', 'inferred'), 'scope_status invalid')
    if complete:
        require(scope.get('scope_status') == 'confirmed', 'inferred scope needs partial status')
    asof = validdate(scope.get('as_of'))
    days = scope.get('window_days')
    require(asof is not None, 'scope.as_of invalid')
    require(isinstance(days, int) and not isinstance(days, bool) and 1 <= days <= 365, 'window_days must be 1..365')
    start = asof - timedelta(days=days - 1) if asof and isinstance(days, int) and 1 <= days <= 365 else None
    evidence = {}
    counted_social = set()
    cohort_post_urls = set()
    for i, e0 in enumerate(arr(doc.get('evidence'))):
        e = obj(e0)
        tag = f'evidence[{i}]'
        eid = e.get('id')
        require(txt(eid) and eid not in evidence, tag + ': unique ID required')
        require(url(e.get('url')), tag + ': public URL required')
        require(
            e.get('kind') in ('official_company', 'official_record', 'public_post', 'public_video', 'secondary'),
            tag + ': kind invalid',
        )
        dt = validdate(e.get('retrieved_on'))
        require(dt is not None, tag + ': retrieved_on required')
        if asof and dt:
            require(dt <= asof, tag + ': source retrieval after as_of')
        if e.get('observed_on') is not None:
            od = validdate(e.get('observed_on'))
            require(od is not None and (not asof or od <= asof), tag + ': observation date invalid')
        require(txt(e.get('observation')), tag + ': observation required')
        if 'access' in e:
            require(e['access'] in ('observed', 'metadata', 'lead'), tag + ': invalid access label')
        if e.get('published_at') is not None:
            pub = date_range(e['published_at'])
            require(
                pub is not None and (not asof or pub[1] <= asof),
                tag + ': publication after cutoff or invalid precision',
            )
        if e.get('observed_at') is not None:
            ob = validdate(e['observed_at'])
            require(ob is not None and (not asof or ob <= asof), tag + ': observation date invalid')
        for field in ('recorded_at', 'statement_at'):
            if field in e:
                precision_date(e[field], tag + '.' + field, asof)
        if (
            e.get('recorded_at')
            and e.get('published_at')
            and date_range(e['recorded_at'])
            and date_range(e['published_at'])
        ):
            require(
                date_range(e['recorded_at'])[0] <= date_range(e['published_at'])[1],
                tag + ': recording occurs after publication',
            )
        for field in ('source_group', 'locator'):
            if e.get(field) is not None:
                require(txt(e[field]) and len(e[field]) <= 300, tag + ': invalid ' + field)
        if 'publisher' in e:
            require(txt(e['publisher']) and len(e['publisher']) <= 200, tag + ': publisher invalid')
        if txt(eid):
            evidence[eid] = e

    def refs(x, tag, required=True, kind=None, matching_url=None):
        ids = arr(obj(x).get('evidence_ids'))
        if required:
            require(len(ids) > 0, tag + ': missing evidence IDs')
        for eid in ids:
            require(isinstance(eid, str) and eid in evidence, tag + ': unknown evidence ID ' + str(eid))
        matches = [evidence[e] for e in ids if isinstance(e, str) and e in evidence]
        if kind:
            require(
                any(e.get('kind') == kind and (matching_url is None or e.get('url') == matching_url) for e in matches),
                tag + f': requires matching {kind} evidence',
            )

    # Separate source-attributed commercial context; never promotes unknown fiscal revenue or ACV.
    # Optional for backwards compatibility with saved dossiers; new workers are instructed to emit it.
    def commercial(c, name, limit):
        if 'commercial_observations' in c:
            co = c['commercial_observations']
            require(
                isinstance(co, list) and len(co) <= limit,
                f'{name}.commercial_observations: expected at most {limit} rows',
            )
            seen_co = set()
            for i, row in enumerate(arr(co)):
                r = obj(row)
                tag = f'{name}.commercial_observations[{i}]'
                rid = r.get('id')
                require(
                    txt(rid) and bool(re.fullmatch(r'[A-Za-z0-9_-]{1,80}', rid)) and rid not in seen_co,
                    tag + ': invalid or duplicate id',
                )
                if txt(rid):
                    seen_co.add(rid)
                require(
                    r.get('field')
                    in (
                        'revenue',
                        'revenue_run_rate',
                        'product_revenue',
                        'customer_count',
                        'relationship',
                        'funding',
                        'valuation',
                        'contract_value',
                    ),
                    tag + ': unsupported commercial measure',
                )
                require(
                    r.get('status') in ('company_reported', 'source_observation'),
                    tag + ': only attributed observations are allowed; never verified ACV',
                )
                require(txt(r.get('text')) and len(r['text']) <= 2000, tag + ': missing or too long observation')
                require(txt(r.get('scope')) and len(r['scope']) <= 640, tag + ': missing scope')
                d = validdate(r.get('as_of'))
                require(d is not None and (not asof or d <= asof), tag + ': invalid claim cutoff')
                for field in ('period', 'unit'):
                    if field in r:
                        require(txt(r[field]) and len(r[field]) <= 160, tag + ': invalid ' + field)
                if isinstance(r.get('period'), str) and re.fullmatch(r'\d{4}(?:-\d{2}(?:-\d{2})?)?', r['period']):
                    dr = date_range(r['period'])
                    require(
                        dr is not None and (not asof or dr[1] <= asof),
                        tag + ': commercial period after cutoff or invalid',
                    )
                for field in ('statement_at', 'recorded_at', 'measure_at'):
                    if field in r:
                        precision_date(r[field], tag + '.' + field, asof)
                for field in ('source_group', 'locator'):
                    if r.get(field) is not None:
                        require(txt(r[field]) and len(r[field]) <= 300, tag + ': invalid ' + field)
                if 'date_source_ids' in r:
                    dri = r['date_source_ids']
                    dated_source_ids(dri, tag)
                    if isinstance(dri, list):
                        require(
                            all(
                                isinstance(x, str)
                                and x in evidence
                                and evidence[x].get('access') in ('observed', 'metadata')
                                for x in dri
                            ),
                            tag + ': date receipts must be observed or explicitly metadata-only',
                        )
                if 'measurement_version' in r:
                    require(
                        type(r['measurement_version']) is int and r['measurement_version'] == 1,
                        tag + ': unsupported measurement_version',
                    )
                    sk = r.get('scope_kind')
                    pk = r.get('period_kind')
                    unit = r.get('unit')
                    require(
                        sk in ('company', 'product_line', 'cohort', 'supplier', 'contract', 'financing', 'context'),
                        tag + ': invalid scope_kind',
                    )
                    require(
                        pk
                        in (
                            'monthly_snapshot',
                            'annualized_pace',
                            'fiscal_year',
                            'point_in_time',
                            'term_total',
                            'historical_month',
                            'unknown',
                        ),
                        tag + ': invalid period_kind',
                    )
                    require(
                        isinstance(unit, str)
                        and (
                            bool(re.fullmatch(r'(?:USD|EUR|CAD|AUD|GBP|INR|JPY)(?:/(?:month|year))?', unit))
                            or unit in ('labs', 'data_partners', 'environments', 'days', 'other')
                        ),
                        tag + ': use an explicit canonical unit; never assume an exchange rate',
                    )
                    if pk in ('monthly_snapshot', 'historical_month'):
                        require(
                            isinstance(unit, str) and unit.endswith('/month'),
                            tag + ': monthly measure needs a monthly unit',
                        )
                    if pk == 'annualized_pace':
                        require(
                            isinstance(unit, str) and unit.endswith('/year'),
                            tag + ': annualized pace needs a yearly unit',
                        )
                    if r.get('field') == 'product_revenue':
                        require(sk == 'product_line', tag + ': product revenue cannot be a company total')
                    if r.get('field') in ('funding', 'valuation'):
                        require(sk in ('financing', 'context'), tag + ': financing is not sales')
                    if r.get('recorded_at') or r.get('statement_at'):
                        require(bool(r.get('date_source_ids')), tag + ': cite timing support separately')
                    if (
                        r.get('measure_at')
                        and r.get('statement_at')
                        and date_range(r['measure_at'])
                        and date_range(r['statement_at'])
                        and pk in ('monthly_snapshot', 'annualized_pace', 'historical_month')
                    ):
                        require(
                            date_range(r['measure_at'])[0] <= date_range(r['statement_at'])[1],
                            tag + ': observed rate cannot belong to a business period later than the statement',
                        )
                    if (
                        r.get('recorded_at')
                        and r.get('statement_at')
                        and date_range(r['recorded_at'])
                        and date_range(r['statement_at'])
                    ):
                        rec, st = date_range(r['recorded_at']), date_range(r['statement_at'])
                        require(
                            rec[0] <= st[1] and st[0] <= rec[1],
                            tag + ': the date of an interview utterance and its recording contradict one another',
                        )
                    if 'amount_low' in r or 'amount_high' in r:
                        l, h = r.get('amount_low'), r.get('amount_high')
                        require(
                            'amount_low' in r
                            and 'amount_high' in r
                            and (l is not None or h is not None)
                            and all(v is None or num(v) and v >= 0 for v in (l, h))
                            and (l is None or h is None or num(l) and num(h) and l <= h),
                            tag + ': invalid or reversed numeric bounds',
                        )
                        if txt(unit) and unit[:3] in ('USD', 'EUR', 'CAD', 'AUD', 'GBP', 'INR', 'JPY'):
                            numbers = money_mentions(r.get('text'))
                            require(
                                all(v is None or num(v) and (unit[:3], Decimal(str(v))) in numbers for v in (l, h)),
                                tag + ': numeric bounds must match the source-attributed monetary statement',
                            )
                ids = r.get('source_ids')
                require(
                    isinstance(ids, list)
                    and 1 <= len(ids) <= 40
                    and all(isinstance(x, str) and x in evidence for x in ids),
                    tag + ': cited observation required',
                )
                if isinstance(ids, list) and all(isinstance(x, str) for x in ids):
                    require(len(set(ids)) == len(ids), tag + ': duplicate source IDs')
                    observed = [evidence[x] for x in ids if x in evidence and evidence[x].get('access') == 'observed']
                    require(bool(observed), tag + ': at least one explicitly inspected observation required')
                    if r.get('field') in (
                        'revenue',
                        'revenue_run_rate',
                        'product_revenue',
                        'funding',
                        'valuation',
                        'contract_value',
                    ):
                        values = money_mentions(r.get('text'))
                        supported = set().union(*(money_mentions(x.get('observation')) for x in observed))
                        require(
                            not any(cur == 'MIXED' for cur, _ in values) and values <= supported,
                            tag
                            + ': stated monetary amounts must occur in inspected receipts with matching currency and scale',
                        )

        if isinstance(c.get('commercial_observations'), list):
            rr = {
                x.get('id'): x
                for x in c['commercial_observations']
                if isinstance(x, dict) and isinstance(x.get('id'), str)
            }
            for cid, x in rr.items():
                parent = x.get('parent_observation_id')
                if parent is None:
                    continue
                good = isinstance(parent, str) and parent in rr and parent != cid
                require(
                    good
                    and x.get('scope_kind') == 'product_line'
                    and rr[parent].get('scope_kind') == 'company'
                    and rr[parent].get('unit') == x.get('unit'),
                    'commercial '
                    + cid
                    + ': parent must be a separate matching-unit company observation, never another product',
                )
                if good:
                    # Same publisher is not proof of matching economic periods.
                    require(
                        bool(x.get('measure_at'))
                        and x.get('measure_at') == rr[parent].get('measure_at')
                        and x.get('period_kind') == rr[parent].get('period_kind'),
                        'commercial ' + cid + ': parent and child need compatible, documented economic periods',
                    )

    def company(c0, tag, peer=False):
        c = obj(c0)
        require(txt(c.get('name')), tag + ': name required')
        require(url(c.get('official_domain')), tag + ': official domain invalid')
        require(txt(c.get('overview')), tag + ': overview required')
        refs(c, tag)
        facts = obj(c.get('facts'))
        for k in FACTS:
            f = obj(facts.get(k))
            key = f'{tag}.{k}'
            state = f.get('state')
            require(state in ('verified', 'estimated', 'unknown'), key + ': invalid fact state')
            if state == 'unknown':
                require(f.get('value') is None and txt(f.get('reason')), key + ': unknown needs null value and reason')
                refs(f, key, False)
            elif state in ('estimated', 'verified'):
                require(txt(f.get('value')) and txt(f.get('period')), key + ': value and period required')
                refs(f, key)
                if state == 'estimated':
                    require(k in NUMERIC, key + ': estimate restricted to numeric fields')
                    r = obj(f.get('range'))
                    lo, hi = r.get('low'), r.get('high')
                    require(
                        num(lo) and num(hi) and 0 <= lo <= hi and txt(r.get('unit')), key + ': invalid numeric range'
                    )
                    require(
                        txt(f.get('method')) and f.get('confidence') in ('low', 'medium', 'high'),
                        key + ': method/confidence required',
                    )
        terms = arr(c.get('positioning_terms'))
        require(len(terms) <= 5, tag + ': at most five positioning terms')
        if complete:
            require(len(terms) >= 3, tag + ': complete requires >=3 positioning terms')
        for i, t0 in enumerate(terms):
            t = obj(t0)
            require(
                txt(t.get('term')) and t.get('type') in ('observed', 'normalized'),
                tag + ': positioning term missing/type invalid',
            )
            refs(t, tag + f'.term[{i}]')
        if peer:
            commercial(c, tag, 4)
            fit = obj(c.get('fit'))
            for field in ('buyer', 'offering', 'market'):
                v = fit.get(field)
                require(isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 2, tag + f'.fit.{field} invalid')
            require(
                isinstance(fit.get('buyer'), int)
                and fit.get('buyer') >= 1
                and isinstance(fit.get('offering'), int)
                and fit.get('offering') >= 1,
                tag + ': not a direct peer',
            )
            refs(fit, tag + '.fit')
            posts = arr(c.get('social_posts'))
            videos = arr(c.get('actual_videos'))
            require(len(posts) <= 5, tag + ': >5 social posts')
            # Posts and videos are optional: most live behind a sign-in, so a report is complete without them.
            if c.get('coverage_note') is not None:
                require(txt(c['coverage_note']), tag + ': coverage note must be text')
            require(len(videos) <= 3, tag + ': >3 observed videos')
            seen = set()
            last = None
            for i, p0 in enumerate(posts):
                p = obj(p0)
                key = tag + f'.post[{i}]'
                u = p.get('url')
                dt = validdate(p.get('published_on'))
                require(url(u) and u not in seen, key + ': invalid/duplicate post URL')
                if url(u):
                    seen.add(u)
                    require(u not in cohort_post_urls, key + ': repeated post across peer cohort')
                    cohort_post_urls.add(u)
                require(dt and (not start or start <= dt <= asof), key + ': post outside window')
                if last and dt:
                    require(dt <= last, key + ': posts must be newest first')
                last = dt or last
                for field in ('platform', 'format', 'hook', 'audience', 'cta'):
                    require(txt(p.get(field)), key + ': missing ' + field)
                refs(p, key, kind='public_post', matching_url=u)
                if dt and start and start <= dt <= asof:
                    counted_social.update(
                        e
                        for e in arr(p.get('evidence_ids'))
                        if isinstance(e, str)
                        and e in evidence
                        and evidence[e].get('kind') == 'public_post'
                        and evidence[e].get('url') == u
                    )
            seen = set()
            for i, v0 in enumerate(videos):
                v = obj(v0)
                key = tag + f'.video[{i}]'
                u = v.get('url')
                require(
                    url(u) and u not in seen and txt(v.get('title')) and txt(v.get('topic')),
                    key + ': missing/duplicate video fields',
                )
                if url(u):
                    seen.add(u)
                require(v.get('access') in ('metadata', 'viewed'), key + ': invalid video access')
                require(v.get('format_confirmed') == 'video', key + ': source must explicitly identify video')
                require(
                    v.get('speaker_role') in ('founder', 'leadership', 'customer', 'expert', 'team', 'unknown'),
                    key + ': speaker role invalid',
                )
                if v.get('published_on') is not None:
                    d = validdate(v.get('published_on'))
                    require(bool(d) and (not asof or d <= asof), key + ': invalid video date')
                refs(v, key, kind='public_video', matching_url=u)

    target = obj(doc.get('target'))
    company(target, 'target')
    commercial(target, 'target', 24)
    peers = arr(doc.get('peers'))
    require(len(peers) <= 5, 'at most five selected peers')
    if complete:
        require(len(peers) == 5, 'complete report requires five peers')
    names = {str(target.get('name', '')).casefold()}
    domains = {str(target.get('official_domain', '')).rstrip('/').casefold()}
    for i, p0 in enumerate(peers):
        p = obj(p0)
        n = str(p.get('name', '')).casefold()
        domain = str(p.get('official_domain', '')).rstrip('/').casefold()
        require(n not in names and domain not in domains, 'duplicate target/company/domain in peer cohort')
        names.add(n)
        domains.add(domain)
        company(p, f'peer[{i}]', True)

    def listcheck(key, max_count, min_count, required_fields):
        rows = arr(doc.get(key))
        require(len(rows) <= max_count, key + ': exceeds maximum')
        if complete:
            require(len(rows) >= min_count, key + ': complete count not met')
        unique = set()
        for i, row0 in enumerate(rows):
            r = obj(row0)
            tag = f'{key}[{i}]'
            for f in required_fields:
                require(txt(r.get(f)), tag + ': missing ' + f)
            label = str(r.get(required_fields[0], '')).casefold()
            require(label not in unique, tag + ': duplicated label')
            unique.add(label)
            refs(r, tag)
            if key == 'keywords':
                require(r.get('stage') in ('TOFU', 'MOFU', 'BOFU'), tag + ': missing stage')
                vol = r.get('search_volume')
                if vol != 'unknown':
                    require(
                        isinstance(vol, dict)
                        and num(vol.get('value'))
                        and vol.get('value') >= 0
                        and txt(vol.get('method'))
                        and txt(vol.get('period'))
                        and txt(vol.get('geo')),
                        tag + ': measured volume needs value, method, period and geography',
                    )
                    refs(vol, tag + '.search_volume')
            else:
                require(r.get('status') in ('proposed', 'hypothesis'), tag + ': status invalid')
                if key == 'tofu_themes' and r.get('status') == 'proposed':
                    refs(r, tag, kind='public_post')
                    require(
                        any(isinstance(e, str) and e in counted_social for e in arr(r.get('evidence_ids'))),
                        tag + ': proposed theme requires counted in-window social post',
                    )
                if key == 'signature_concepts':
                    require('script' not in r, tag + ': scripts out of scope')

    listcheck('keywords', 5, 5, ('term', 'buyer_reason'))
    listcheck('signature_concepts', 12, 10, ('title', 'outline', 'audience', 'proof_needed'))
    listcheck('tofu_themes', 5, 5, ('title', 'buyer_problem', 'repeatable_format', 'CTA'))
    timing = obj(doc.get('timing'))
    for field in ('agent_minutes', 'supervisor_minutes'):
        require(timing.get(field) is None or (num(timing.get(field)) and timing[field] >= 0), 'invalid timing ' + field)
    require(isinstance(timing.get('corrections'), list), 'timing.corrections list required')
    lm = obj(doc.get('lead_magnet_pipeline'))
    handoff = obj(lm.get('handoff'))
    require(
        lm.get('status') == 'deferred' and set(lm) == {'status', 'handoff'},
        'lead magnet pipeline must be deferred only',
    )
    require(
        set(handoff) == {'company', 'buyer', 'geo', 'peers'},
        'lead magnet handoff may not contain extracted assets/recommendations',
    )
    for field in ('company', 'buyer', 'geo'):
        require(handoff.get(field) == scope.get(field), 'handoff ' + field + ' must match scope')
    hp = arr(handoff.get('peers'))
    require(len(hp) == len(peers), 'handoff peer cohort size must match')
    actual = {(obj(p).get('name'), obj(p).get('official_domain')) for p in peers}
    for h0 in hp:
        h = obj(h0)
        require(
            set(h) == {'name', 'official_domain', 'evidence_ids'}, 'handoff peer must have only identity/domain/IDs'
        )
        require((h.get('name'), h.get('official_domain')) in actual, 'handoff peer not selected')
        refs(h, 'handoff.peer')
    for k in (
        'lead_magnets',
        'magnet_recommendations',
        'lead_magnet_assets',
        'resources',
        'calendar',
        'bofu_campaigns',
    ):
        require(k not in doc, 'deferred/downstream field not permitted: ' + k)
    return errors


def selftest():
    e = {
        'id': 'E1',
        'url': 'https://example.test/company',
        'kind': 'official_company',
        'retrieved_on': '2026-01-01',
        'observed_on': None,
        'observation': 'Synthetic exhibit, not live evidence.',
    }
    target = {
        'name': 'Example target',
        'official_domain': 'https://example.test',
        'overview': 'Synthetic fixture',
        'evidence_ids': ['E1'],
        'facts': {
            k: {'state': 'unknown', 'value': None, 'reason': 'Not in fixture', 'evidence_ids': []} for k in FACTS
        },
        'positioning_terms': [],
    }
    d = {
        'schema_version': '1.0',
        'status': 'partial',
        'scope': {
            'company': 'Example target',
            'domain': 'https://example.test',
            'geo': 'Example',
            'buyer': 'Example buyers',
            'offer': 'Example offer',
            'scope_status': 'inferred',
            'as_of': '2026-01-01',
            'window_days': 90,
        },
        'evidence': [e],
        'target': target,
        'peers': [],
        'keywords': [],
        'signature_concepts': [],
        'tofu_themes': [],
        'gaps': ['Synthetic missing peers'],
        'timing': {'agent_minutes': None, 'supervisor_minutes': None, 'corrections': []},
        'lead_magnet_pipeline': {
            'status': 'deferred',
            'handoff': {'company': 'Example target', 'buyer': 'Example buyers', 'geo': 'Example', 'peers': []},
        },
    }
    assert not validate(d), validate(d)
    tests = [
        ('premature complete', lambda x: x.update(status='complete')),
        ('fake citation', lambda x: x['target'].update(evidence_ids=['FAKE'])),
        (
            'invented estimate',
            lambda x: x['target']['facts'].update(
                revenue={'state': 'estimated', 'value': '$9M', 'period': '2025', 'evidence_ids': ['E1']}
            ),
        ),
        ('unknown as fact', lambda x: x['target']['facts']['funding'].update(value='10M')),
        ('scope leak', lambda x: x.update(lead_magnets=['Do not collect'])),
        ('pipeline started', lambda x: x['lead_magnet_pipeline'].update(status='active')),
        (
            'script instead of concept',
            lambda x: x.update(
                signature_concepts=[
                    {
                        'title': 'Test',
                        'outline': 'Concept',
                        'audience': 'B2B',
                        'proof_needed': 'Proof',
                        'evidence_ids': ['E1'],
                        'status': 'proposed',
                        'script': 'invented',
                    }
                ]
            ),
        ),
        (
            'fake video evidence',
            lambda x: x.update(
                tofu_themes=[
                    {
                        'title': 'Theme',
                        'buyer_problem': 'Problem',
                        'repeatable_format': 'Format',
                        'CTA': 'Learn',
                        'status': 'proposed',
                        'evidence_ids': ['E1'],
                    }
                ]
            ),
        ),
    ]
    for name, mutate in tests:
        x = copy.deepcopy(d)
        mutate(x)
        assert validate(x), name
    # Archived posts do not qualify a proposed theme.
    archive = copy.deepcopy(d)
    archive['evidence'].append(
        {
            'id': 'E2',
            'url': 'https://example.test/old-post',
            'kind': 'public_post',
            'retrieved_on': '2026-01-01',
            'observed_on': '2024-01-01',
            'observation': 'Historical post',
        }
    )
    archive['tofu_themes'] = [
        {
            'title': 'Old hook',
            'buyer_problem': 'Need',
            'repeatable_format': 'Carousel',
            'CTA': 'Read',
            'status': 'proposed',
            'evidence_ids': ['E2'],
        }
    ]
    assert validate(archive)
    archive['tofu_themes'][0]['status'] = 'hypothesis'
    assert not validate(archive), validate(archive)
    full = copy.deepcopy(d)
    full['status'] = 'complete'
    full['scope']['scope_status'] = 'confirmed'
    full['gaps'] = []

    def term(n):
        return {'term': n, 'type': 'normalized', 'evidence_ids': ['E1']}

    full['target']['positioning_terms'] = [term('a'), term('b'), term('c')]
    for i in range(5):
        peer = copy.deepcopy(target)
        domain = f'https://peer{i}.example.test'
        peer['name'] = f'Peer {i}'
        peer['official_domain'] = domain
        peer['fit'] = {'buyer': 2, 'offering': 2, 'market': 1, 'evidence_ids': ['E1']}
        peer['positioning_terms'] = [term('a'), term('b'), term('c')]
        peer['social_posts'] = []
        peer['actual_videos'] = []
        peer['coverage_note'] = 'No verified video for this peer.'
        for j in range(5):
            pid = f'P{i}{j}'
            u = f'{domain}/post/{j}'
            dt = (date(2026, 1, 1) - timedelta(days=j)).isoformat()
            full['evidence'].append(
                {
                    'id': pid,
                    'url': u,
                    'kind': 'public_post',
                    'retrieved_on': '2026-01-01',
                    'observed_on': dt,
                    'observation': 'Synthetic original post',
                }
            )
            peer['social_posts'].append(
                {
                    'url': u,
                    'published_on': dt,
                    'platform': 'Example',
                    'format': 'Text',
                    'hook': 'Question',
                    'audience': 'Buyer',
                    'cta': 'Read',
                    'engagement': None,
                    'evidence_ids': [pid],
                }
            )
        if i == 0:
            u = domain + '/video/1'
            full['evidence'].append(
                {
                    'id': 'V1',
                    'url': u,
                    'kind': 'public_video',
                    'retrieved_on': '2026-01-01',
                    'observed_on': '2025-12-01',
                    'observation': 'Official synthetic video listing',
                }
            )
            peer['actual_videos'] = [
                {
                    'url': u,
                    'title': 'Example video',
                    'published_on': '2025-12-01',
                    'speaker': None,
                    'speaker_role': 'unknown',
                    'format_confirmed': 'video',
                    'topic': 'Topic',
                    'access': 'metadata',
                    'evidence_ids': ['V1'],
                }
            ]
        full['peers'].append(peer)
        full['lead_magnet_pipeline']['handoff']['peers'].append(
            {'name': peer['name'], 'official_domain': domain, 'evidence_ids': ['E1']}
        )
    full['keywords'] = [
        {
            'term': str(i),
            'buyer_reason': 'Synthetic',
            'stage': 'TOFU',
            'search_volume': 'unknown',
            'evidence_ids': ['E1'],
        }
        for i in range(5)
    ]
    full['signature_concepts'] = [
        {
            'title': str(i),
            'outline': 'Two-line synthetic outline',
            'audience': 'Buyer',
            'proof_needed': 'Verify',
            'status': 'proposed',
            'evidence_ids': ['E1'],
        }
        for i in range(12)
    ]
    full['tofu_themes'] = [
        {
            'title': str(i),
            'buyer_problem': 'Need',
            'repeatable_format': 'Format',
            'CTA': 'Read',
            'status': 'proposed',
            'evidence_ids': [f'P{i}0'],
        }
        for i in range(5)
    ]
    assert not validate(full), validate(full)
    bare = copy.deepcopy(full)
    for peer in bare['peers']:
        for key in ('social_posts', 'actual_videos', 'coverage_note'):
            peer.pop(key)
    assert validate(bare)  # a proposed theme still has to cite a counted post
    for theme in bare['tofu_themes']:
        theme.update(status='hypothesis', evidence_ids=['E1'])
    assert not validate(bare), validate(bare)
    old = copy.deepcopy(full)
    old['peers'][0]['social_posts'][0]['published_on'] = '2024-01-01'
    assert validate(old)
    podcast = copy.deepcopy(full)
    podcast['peers'][0]['actual_videos'][0]['format_confirmed'] = 'podcast'
    assert validate(podcast)
    same = copy.deepcopy(full)
    same['peers'][1]['social_posts'][0] = copy.deepcopy(same['peers'][0]['social_posts'][0])
    assert validate(same)
    print(
        'PASS: 2 valid complete + 2 valid partial fixtures; ' + str(len(tests) + 5) + ' adversarial fixtures rejected'
    )


if __name__ == '__main__':
    if len(sys.argv) == 2 and sys.argv[1] == '--self-test':
        selftest()
        sys.exit(0)
    if len(sys.argv) != 2:
        print('Usage: validate_dossier.py dossier.json | --self-test', file=sys.stderr)
        sys.exit(2)
    try:
        doc = json.loads(Path(sys.argv[1]).read_text())
        assert isinstance(doc, dict)
        errors = validate(doc)
    except (OSError, ValueError, AssertionError, TypeError, AttributeError) as e:
        print('Invalid dossier:', str(e), file=sys.stderr)
        sys.exit(2)
    if errors:
        for x in errors:
            print('FAIL:', x)
        sys.exit(1)
    print('PASS: structural checks; evidence accuracy still requires source review. Status:', doc['status'])
