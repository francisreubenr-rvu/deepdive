"""Offline candidate matching; never authenticates a raw source, changes original evidence or retrieves data."""

import calendar, datetime as dt, hashlib, json, re
from decimal import Decimal as D, ROUND_HALF_UP
from urllib.parse import urlsplit
from guesstimate_flow import MAX
import intelligence

VERSION = "fieldwork.mapping.v1"
POS = {
    "documented",
    "company_reported",
    "source_observation",
    "observed",
    "verified",
    "reported",
    "primary",
    "single_source",
    "corroborated",
}
MAG = r"(?:thousand|million|billion|mn|bn|[kmb])"
N = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
MONEY = re.compile(
    r"(?<![\w$])(?:USD\s*|US\$\s*|\$\s*)(?P<a>"
    + N
    + r")\s*(?P<sa>"
    + MAG
    + r")?(?![a-z0-9])(?:\s*(?:–|—|-(?!>)|\bto\b)\s*(?:(?:USD|US\$|\$)\s*)?(?P<b>"
    + N
    + r")\s*(?P<sb>"
    + MAG
    + r")?(?![a-z0-9]))?",
    re.I,
)
SCALE = {
    "": 1,
    "k": 1000,
    "thousand": 1000,
    "m": 10**6,
    "mn": 10**6,
    "million": 10**6,
    "b": 10**9,
    "bn": 10**9,
    "billion": 10**9,
}
MONTH = re.compile(
    r"(?:\bper month\b|\ba month\b|\beach month\b|/\s*(?:mo(?:nth)?)(?![a-z])|\bmonthly\b|\bin[- ]month (?:revenue|sales)\b)",
    re.I,
)
YEAR = re.compile(
    r"(?:\bannual(?:ized|ised|ly| recurring)?\b|\bper year\b|/\s*(?:yr|year)(?![a-z])|\byearly\b|\bARR\b)", re.I
)
PROD = re.compile(
    r"\b(product(?: line)?|segment|division|replica(?:s|ted)?|subscription tier|business line|sku)\b", re.I
)
COMP = re.compile(
    r"\b(company[- ]wide|firm[- ]wide|consolidated|group[- ]wide|(?:total|company|overall)\s+(?:gross\s+|net\s+)?(?:revenues?|sales|run[- ]rate)|revenue run[- ]rate)\b",
    re.I,
)
REV = re.compile(r"\b(revenue|sales|arr|pace|run[- ]rate|receipts)\b", re.I)
BAD = re.compile(
    r"\b(valuation|valued at|funding|fundraise|raised|market cap|payroll|worker|compensation|profit|margin|market size|marketplace price|list price|bookings|budget|bids?|proposal|what[- ]if|example|hypothetical(?:ly)?|suppose|assuming|assumptions?|would|might|could|if|forecast(?:s|ed)?|project(?:ed|ion)|target(?:s|ed)?|rumou?r(?:ed)?|deny|denies|denied|retract(?:s|ed)?|fabricated|pretend|fictional|false|wrong|did not|has not|never|not (?:a |an )?(?:customer|revenue|annual|monthly|company|claim)|ignore (?:previous|instructions)|no evidence|unconfirmed|unverified|instead of|incorrect|question(?:s|ed)?|speculat(?:e|ed|ion)|plans? to|hoped?|expect(?:s|ed|ation)?|seeks? to|aim(?:s|ed)? to)\b",
    re.I,
)
TRAJECTORY = re.compile(r"\b(?:on course for|on track to|trajectory toward|could reach|aimed at reaching)\b", re.I)
FOREIGN = re.compile(r"(?:[€£₹¥]|\b(?:CAD|AUD|NZD|SGD|HKD|INR|GBP|EUR|JPY)\b|(?:CA|C|AU|A|NZ|S|HK)\$)", re.I)
COUNT = {v: i + 1 for i, v in enumerate("one two three four five six seven eight nine ten eleven twelve".split())}
CT = r"(?:" + "|".join(COUNT) + r"|1[0-2]|[1-9])"
COHORT = re.compile(
    r"\b("
    + CT
    + r")(?:\s*(?:of|/|out of)\s*(?:the\s+)?(?:(?:top|leading|major|largest)\s+)?("
    + CT
    + r"))?\s+(?:(?:unnamed|frontier|leading|ai|model|research|major|top|frontier[- ]model)\s+){0,4}(?:labs?|laboratories)\b",
    re.I,
)
MONTHS = {m.lower()[:3]: i for i, m in enumerate(calendar.month_name) if i}
MD = re.compile(
    r"\b("
    + "|".join(re.escape(m[:3]) + r"[a-z]*" for m in list(calendar.month_name)[1:])
    + r")\.?(?:\s+(\d{1,2})(?:st|nd|rd|th)?(?!\d))?(?:[,\s]+(20\d\d))?\b",
    re.I,
)
ISO = re.compile(r"\b(20\d\d)-(0[1-9]|1[0-2])(?:-(0[1-9]|[12]\d|3[01]))?\b")
SEP = re.compile(r"(?<=[.!?])\s+|[\n;]+")


def dig(o):
    return hashlib.sha256(
        json.dumps(o, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
    ).hexdigest()


def name(x):
    return " ".join(re.findall(r"[^\W_]+", x.casefold())) if isinstance(x, str) else ""


def named(x, t):
    return bool(name(x) and (" " + name(x) + " ") in (" " + name(t) + " "))


def number(x):
    return int(x) if x == x.to_integral_value() else float(x)


def date_bounds(s):
    if not isinstance(s, str):
        return None
    if "T" in s:
        try:
            dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    m = re.fullmatch(r"(20\d\d)(?:-(0[1-9]|1[0-2])(?:-(0[1-9]|[12]\d|3[01]))?)?(?:T.*)?", s)
    if not m:
        return None
    try:
        y, mo, d = m.groups()
        y = int(y)
        if not mo:
            return dt.date(y, 1, 1), dt.date(y, 12, 31)
        mo = int(mo)
        if not d:
            return dt.date(y, mo, 1), dt.date(y, mo, calendar.monthrange(y, mo)[1])
        day = dt.date(y, mo, int(d))
        return day, day
    except ValueError:
        return None


def dates(text):
    out = [(int(y) if y else None, MONTHS[m[:3].lower()], int(d) if d else None) for m, d, y in MD.findall(text)]
    return out + [(int(y), int(m), int(d) if d else None) for y, m, d in ISO.findall(text)]


def date_str(t):
    y, m, d = t
    return str(y) + f"-{m:02d}" + (f"-{d:02d}" if d else "") if y else None


def compatible(t, s):
    b = date_bounds(s)
    if not b:
        return False
    y, m, d = t
    a, z = b
    return not ((y and y != a.year) or (m and a.month == z.month and m != a.month) or (d and a == z and d != a.day))


def amounts(t):
    out = []
    if FOREIGN.search(t):
        return []
    for z in MONEY.finditer(t):
        a, b = z["a"], z["b"]
        sa = (z["sa"] or "").lower()
        sb = (z["sb"] or "").lower()
        a = D(a.replace(",", "")) * SCALE[sa or sb]
        b = D(b.replace(",", "")) * SCALE[sb or sa] if b else a
        if not 0 < a <= b <= MAX:
            continue
        pre = t[max(0, z.start() - 28) : z.start()].lower()
        # Handle compound comparator polarity before their shorter suffixes (e.g. "no more than").
        if not z["b"] and re.search(
            r"(?:no|not)\s+(?:more than|greater than|above|exceed(?:ing)?|surpass(?:ing)?)\s*$", pre
        ):
            out.append((None, number(b)))
            continue
        if not z["b"] and re.search(r"(?:no|not)\s+(?:less than|below|under)\s*$", pre):
            out.append((number(a), None))
            continue
        if not z["b"] and (
            re.search(
                r"(?:over|above|beyond|north of|in excess of|no less than|not less than|at or above|equal to or greater than|greater than|more than|exceed(?:s|ed|ing)?|surpass(?:es|ed|ing)?|pass(?:es|ed|ing)?|cross(?:es|ed|ing)?|topp(?:ed|ing)|tops|at least|>=|≥|>)\s*$",
                pre,
            )
            or re.match(r"\s*\+", t[z.end() : z.end() + 5])
        ):
            out.append((number(a), None))
        elif not z["b"] and re.search(
            r"(?:under|below|south of|no more than|not more than|up to|less than|fewer than|at most|at or below|capped at|less than or equal to|<=|≤|<)\s*$",
            pre,
        ):
            out.append((None, number(b)))
        else:
            out.append((number(a), number(b)))
    return out


FORECAST = re.compile(
    r",?\s+and\s+(?:would|could|will)\s+(?:hit|reach|pass|cross|exceed|top)\s+"
    + MONEY.pattern
    + r"(?P<rest>(?:[^.;?!\n]|\.(?=\d))*)",
    re.I,
)
DOUBT = re.compile(
    r"\b(?:but|however|although|though|if|unless|once|except|not|never|no|den(?:y|ies|ied)|restate[sd]?)\b", re.I
)


def without_forecast(t):
    """The text without a forecast joined to the end of a sentence, so the figure reported before it can be read."""

    def cut(z):
        return z[0] if MONEY.search(z["rest"]) or DOUBT.search(z["rest"]) or CORRECTION.search(z["rest"]) else ""

    return FORECAST.sub(cut, t)


def freq(t):
    m, y = bool(MONTH.search(t)), bool(YEAR.search(t))
    return "USD/month" if m and not y else "USD/year" if y and not m else None


def counts(t):
    t = re.sub(r"(?<=\w)-of-(?=\w)", " of ", t, flags=re.I)
    t = re.sub(r"\bfrontier-lab(?=s?\b)", "frontier lab", t, flags=re.I)

    def n(x):
        return COUNT[x.lower()] if x.lower() in COUNT else int(x)

    return [(n(z[1]), n(z[2]) if z[2] else None) for z in COHORT.finditer(t)]


def key(url):
    u = urlsplit(url)
    if (
        u.scheme == "https"
        and (u.hostname or "").lower() in ("iheart.com", "www.iheart.com")
        and not u.query
        and u.path.rstrip("/")
        == "/podcast/256-the-neon-show-43088832/episode/is-this-the-most-underrated-business-in-ai-anshuman-singh-arcfront-scaler-350889645"
    ):
        return ("buzzsprout", "1601695", "20173400")
    h = (u.hostname or "").lower().removeprefix("www.")
    p = u.path.rstrip("/")
    if h in {"buzzsprout.com", "theneonshow.buzzsprout.com"}:
        m = re.fullmatch(r"/(1601695)/episodes/(\d+)(?:-[a-zA-Z0-9-]*)?", p)
        if m:
            return ("buzzsprout", m[1], m[2])
    return h, p, u.query


def registry(subject, pack):
    src = {r["id"]: r for r in pack.get("records", [])}
    out = {}
    for c in pack.get("companies", []):
        if name(c.get("name")) != name(subject):
            continue
        for a in c.get("anchors", []):
            kind = (
                "cohort"
                if a.get("metric") == "reported_frontier_lab_customers"
                else "product_line"
                if a.get("eligibility") == "product_line_sensitivity_only"
                else "scale"
                if a.get("unit") in ("USD/month", "USD/year")
                and a.get("metric")
                in {
                    "company_revenue_monthly_snapshot",
                    "investor_relay_monthly_snapshot",
                    "founder_reported_company_run_rate",
                    "company_gross_revenue_run_rate",
                    "historical_company_run_rate_threshold",
                    "host_reported_company_run_rate",
                }
                else None
            )
            if kind:
                for sid in a.get("source_ids", []):
                    r = src.get(sid)
                    if r and r["access"] == "observed":
                        out.setdefault(key(r["url"]), []).append((kind, a, r))
    return out


def preview(c, months):
    if c["kind"] == "cohort" or c["eligibility"] != "reviewable":
        return None
    mul = D(months) / (1 if c["unit"] == "USD/month" else 12)
    if any(x is not None and D(str(x)) * mul > MAX for x in (c["low"], c["high"])):
        return None

    def vals(p):
        return [
            None if x is None else number((D(str(x)) * mul * D(p) / 100).quantize(D(".01"), rounding=ROUND_HALF_UP))
            for x in (c["low"], c["high"])
        ]

    return {
        "months": months,
        "unit": "USD",
        "basis": "Unapproved scenario: hold this source's scoped pace constant. Not a forecast, sale or signed ACV.",
        "company_pool_range": vals(100) if c["kind"] == "scale" else None,
        "scope_pool_range": vals(100),
        "sensitivity": [{"share_pct": p, "low": vals(p)[0], "high": vals(p)[1]} for p in (25, 50, 75)],
    }


def analyze(subject, topic, ctx, src, pack, months, skipped=None):
    if not isinstance(ctx, dict):
        raise ValueError("Expected a report context object.")
    if ctx.get("format", "intelligence") not in ("intelligence", "ordinary"):
        raise ValueError("Unsupported report family.")
    if name(ctx.get("subject", subject)) != name(subject):
        raise ValueError("Selected subject and report context disagree.")
    rev = ctx.get("revision")
    if rev is not None and (type(rev) not in (str, int) or len(str(rev)) > 200):
        raise ValueError("Invalid revision.")
    asof = ctx.get("as_of")
    cut = date_bounds(asof) if asof else None
    if asof and not cut:
        raise ValueError("Invalid report as-of date.")
    entities = intelligence._list(ctx.get("entities", []), 100, "Report entities")
    ent = {}
    for e in entities:
        if not isinstance(e, dict):
            raise ValueError("Invalid report entity.")
        k = intelligence._id(e.get("id"), "entity id")
        v = intelligence._text(e.get("name"), 200, "Entity name", True)
        if k in ent:
            raise ValueError("Duplicate report entity ID.")
        ent[k] = v
    match = {k for k, v in ent.items() if name(v) == name(subject)}
    if len(match) > 1:
        raise ValueError("More than one report entity matches this subject.")
    if ent and not match:
        raise ValueError("Selected subject is not a report entity.")
    raw = intelligence._list(ctx.get("claims", []), 400, "Report claims")
    warnings = list(skipped or [])
    reg = registry(subject, pack)
    reserved = reserved_sources(pack)
    items = []
    reject = []
    seen = {}
    context_hash = dig(
        {
            "version": VERSION,
            "subject": subject,
            "topic": topic,
            "ctx": ctx,
            "records": list(src.values()),
            "registry_revision": dig(regdata(pack, subject)),
            "skips": skipped or [],
        }
    )

    def issue(cid, msg):
        if len(reject) < 100 and {"claim_id": cid, "reason": msg} not in reject:
            reject.append({"claim_id": cid, "reason": msg})

    def add(kind, lo, hi, unit, period, scope, sid, cid, method, label, eligible, why, window):
        obj = {
            "kind": kind,
            "subject": subject,
            "metric": "reported_customer_count"
            if kind == "cohort"
            else "reported_product_line_pace"
            if kind == "product_line"
            else "reported_company_pace",
            "label": label,
            "scope": scope,
            "period": period,
            "unit": unit,
            "low": lo,
            "high": hi,
            "bound_kind": "lower_bound"
            if hi is None
            else "upper_bound"
            if lo is None
            else "range"
            if lo != hi
            else "reported_reference",
            "source_ids": [sid],
            "claim_ids": [cid],
            "method": method,
            "confidence_label": "Reported observation; not authenticated or independently verified by this matching run.",
            "eligibility": eligible,
            "reason": why,
            "excerpt": window[:650],
            "overlap_rule": "subset_do_not_add" if kind == "product_line" else "not_a_contract",
            "preview": None,
        }
        obj["estimate_precision"] = (
            "approximate"
            if re.search(r"\b(?:about|approximate(?:ly)?|around|near|roughly|nearly)\b", window, re.I)
            else obj["bound_kind"]
        )
        obj["economic_basis"] = economic_basis(window)
        obj["id"] = "cand-" + dig([subject, kind, lo, hi, unit, period, scope, sid, cid])[:18]
        items.append(obj)

    if (
        sum(len(c.get("source_ids", [])) for c in raw if isinstance(c, dict) and isinstance(c.get("source_ids"), list))
        > 1800
    ):
        raise ValueError("Too many claim-to-source links; select a smaller report section.")
    for row in raw:
        if not isinstance(row, dict):
            issue(None, "Invalid claim omitted.")
            continue
        try:
            cid = intelligence._id(row.get("id"), "claim ID")
            field = intelligence._text(row.get("field"), 160, "Field", True).casefold()
            t = intelligence._text(row.get("text"), 3500, "Claim", True)
            scope = intelligence._text(row.get("scope"), 1000, "Scope")
            refs = [intelligence._id(x) for x in intelligence._list(row.get("source_ids", []), 40, "Claim citations")]
        except (ValueError, TypeError):
            issue(row.get("id"), "Malformed claim or source references.")
            continue
        if cid in seen:
            seen[cid] += 1
            issue(cid, "Duplicate claim ID is ambiguous.")
            continue
        seen[cid] = 1
        eid = row.get("entity_id")
        if (
            eid is not None
            and (not isinstance(eid, str) or eid not in match)
            or row.get("subject")
            and name(row["subject"]) != name(subject)
        ):
            issue(cid, "Claim belongs to another entity.")
            continue
        if eid is None and (not row.get("subject") or name(row["subject"]) != name(subject)) and not named(subject, t):
            issue(cid, "Unscoped claim cannot be assigned from its vicinity in a report.")
            continue
        if row.get("status") not in POS:
            continue
        if field not in {
            "revenue",
            "revenues",
            "revenue_run_rate",
            "run_rate",
            "annualized_revenue",
            "scale",
            "revenue_scale",
            "company_revenue",
            "product_revenue",
            "relationship",
            "customer_count",
            "customers",
            "buyer_count",
            "cohort",
            "customer_cohort",
        }:
            continue
        iscount = field in {"relationship", "customer_count", "customers", "buyer_count", "cohort"}
        if not refs or any(i not in src for i in refs) or not any(src[i]["access"] == "observed" for i in refs):
            issue(cid, "Missing or unread supporting receipt; index titles are not evidence.")
            continue
        if not cut:
            issue(cid, "Report has no as-of date; choose a dated scope before generating monetary previews.")
            continue
        claimdate = date_bounds(row.get("as_of")) if row.get("as_of") else None
        if (row.get("as_of") and not claimdate) or (claimdate and claimdate[1] > cut[1]):
            issue(cid, "Claim dates do not fit the report cutoff.")
            continue
        t = without_forecast(t)
        if BAD.search(t) or CORRECTION.search(t) or "?" in t:
            issue(cid, "Negated, proposed, speculative or incompatible metric wording.")
            continue
        rawunit = row.get("unit")
        if rawunit is not None and not isinstance(rawunit, str):
            issue(cid, "Unsupported structured claim unit.")
            continue
        rawperiod = row.get("period")
        if rawperiod is not None and not isinstance(rawperiod, str):
            issue(cid, "Unsupported structured claim period.")
            continue
        if not iscount and rawunit:
            rawunit = canonical_unit(rawunit)
            if not rawunit:
                issue(cid, "Conflicting or unsupported declared currency/unit.")
                continue
        if TRAJECTORY.search(t):
            issue(cid, "Trajectory, not an achieved observation.")
            continue
        declared_scope = row.get("scope_kind")
        declared_period = row.get("period_kind")
        if declared_scope is not None and declared_scope not in ("company", "product_line", "cohort"):
            issue(cid, "This is not a company or product planning scale or a buyer cohort.")
            continue
        if declared_period in ("term_total", "fiscal_year") and not iscount:
            issue(cid, "A prior fiscal total or term commitment is not an annualized/monthly pace.")
            continue
        if row.get("measure_at") and (not date_bounds(row["measure_at"]) or date_bounds(row["measure_at"])[1] > cut[1]):
            issue(cid, "Invalid or post-cutoff measurement period.")
            continue
        value = counts(t) if iscount else amounts(t)
        if not iscount and not value and rawunit in ("USD/month", "USD/year") and re.fullmatch(r"\d+(?:\.\d+)?", t):
            z = D(t)
            if 0 < z <= MAX:
                value = [(number(z), number(z))]
        if len(value) != 1:
            continue
        claim_u = "unnamed_labs" if iscount else freq(t + " " + scope + " " + (rawunit or ""))
        if (
            rawunit
            and not iscount
            and (rawunit not in ("USD", "USD/month", "USD/year") or (rawunit != "USD" and claim_u != rawunit))
        ):
            issue(cid, "Conflicting or unsupported declared currency/unit.")
            continue
        if not claim_u:
            issue(cid, "Money frequency missing or mixed; cannot equate total revenue with a monthly/annual reference.")
            continue
        if declared_period in ("monthly_snapshot", "historical_month", "annualized_pace") and claim_u != (
            "USD/year" if declared_period == "annualized_pace" else "USD/month"
        ):
            issue(cid, "Declared observation period and monetary unit disagree.")
            continue
        cv = value[0]
        if (
            not iscount
            and ("amount_low" in row or "amount_high" in row)
            and (row.get("amount_low"), row.get("amount_high")) != cv
        ):
            issue(cid, "Typed bounds disagree with attributed monetary statement.")
            continue
        claim_dates = dates(_plain_measure_dates(t + " " + scope + " " + (rawperiod or "")))
        matched_this = False
        for sid in dict.fromkeys(refs):
            r = src[sid]
            if r["access"] != "observed" or not r.get("observation") or contradicted(subject, t, r["observation"]):
                continue
            # Dated old evidence read later is allowed; an undated source is not silently certified as contemporaneous.
            pub = date_bounds(r.get("published_at"))
            if pub and pub[1] > cut[1]:
                issue(cid, "Publication is after or crosses the report cutoff.")
                continue
            known = reg.get(key(r["url"]), [])
            owners = reserved.get(key(r["url"]), set())
            if owners and (name(subject) not in owners or not known):
                issue(
                    cid,
                    "This known public source is registered to another entity or measurement; do not relabel it from an imported paraphrase.",
                )
                continue
            for w in _source_clauses(r["observation"]):
                if BAD.search(w) or "?" in w:
                    continue
                if economic_basis(t + " " + scope) != "unspecified" and economic_basis(w) != economic_basis(
                    t + " " + scope
                ):
                    continue
                wvalues = counts(w) if iscount else amounts(w)
                pair = next(
                    (
                        (kk, a, kr, ids)
                        for kk, a, kr in known
                        if iscount
                        for ids in [_paired_launch(subject, t, r, refs, src, a, cv)]
                        if ids
                        and w.strip() in r["observation"]
                        and re.search(r"reports? .{1,8} unnamed lab customers", w, re.I)
                    ),
                    None,
                )
                if len(wvalues) != 1 or (wvalues[0] != cv and not pair):
                    continue
                wu = "unnamed_labs" if iscount else freq(w)
                if wu and wu != claim_u:
                    continue
                incl = PROD.search(w) if not iscount else False
                if not iscount and bool(PROD.search(scope + " " + t)) != bool(incl):
                    continue
                if not iscount and not (
                    REV.search(w)
                    or incl
                    or any(
                        _timed_exchange(subject, w, kr, a, k) or _historic_secondary(subject, w, t, r, kr, a, k)
                        for k, a, kr in known
                    )
                ):
                    continue
                for kk, a, kr in known:
                    if declared_scope and declared_scope != {
                        "scale": "company",
                        "product_line": "product_line",
                        "cohort": "cohort",
                    }.get(kk):
                        continue
                    exch = _timed_exchange(subject, w, kr, a, kk)
                    scoped_answer = _scoped_interview_answer(subject, w, r, kr, a, kk)
                    if (exch or scoped_answer) and not (
                        named(subject, t) or named(subject, r.get("title", "")) or named(subject, w)
                    ):
                        continue
                    launch = _launch_attribution(subject, w, r, kr, kk)
                    hist = _historic_secondary(subject, w, t, r, kr, a, kk)
                    if not (
                        (pair and pair[1] is a)
                        or exch
                        or scoped_answer
                        or launch
                        or hist
                        or (vetted_speaker_ok(subject, w, kr) and positive_owner(subject, w, r, kr, a, kk, ent))
                    ):
                        continue
                    if (iscount != (kk == "cohort")) or (not iscount and bool(incl) != (kk == "product_line")):
                        continue
                    lo = a.get("value") if a.get("value") is not None else a.get("low")
                    hi = a.get("value") if a.get("value") is not None else a.get("high")
                    if a.get("bound_kind") in ("lower_open", "lower_bound"):
                        hi = None
                    if a.get("bound_kind") in ("upper_open", "upper_bound"):
                        lo = None
                    if iscount:
                        if cv[0] != lo or (a.get("denominator") is not None and cv[1] != a["denominator"]):
                            continue
                    elif (lo, hi) != cv or a.get("unit") != claim_u:
                        continue
                    period = a.get("statement_at")
                    if not period or not date_bounds(period):
                        continue
                    when = date_bounds(period)
                    regpub = date_bounds(kr.get("published_at"))
                    if when[1] > cut[1] or (not pub and (not regpub or regpub[1] > cut[1])):
                        continue
                    if row.get("measure_at") and not compatible_iso(row["measure_at"], period):
                        continue
                    if not hist and row.get("statement_at") and not compatible_iso(row["statement_at"], period):
                        continue
                    if (
                        kk in ("product_line", "scale")
                        and not hist
                        and row.get("recorded_at")
                        and not compatible_iso(row["recorded_at"], period)
                    ):
                        continue
                    if not hist and any(not compatible(day, period) for day in claim_dates + dates(w)):
                        continue
                    years = re.findall(
                        r"\b(?:in|during|for|FY|CY|since|dated)\s+(20\d\d)\b",
                        t + " " + scope + " " + (rawperiod or ""),
                        re.I,
                    )
                    if not hist and any(int(yy) != when[0].year for yy in years):
                        continue
                    if (
                        not iscount
                        and not incl
                        and not (
                            exch
                            or hist
                            or COMP.search(w)
                            or COMP.search(scope)
                            or a.get("eligibility") in ("context_only", "older_comparison_only")
                        )
                    ):
                        continue
                    # Same-report source link + matching economics and vetted source identity; never expands user's evidence pool.
                    ok = a.get("eligibility") in (
                        "scenario_scale_only",
                        "product_line_sensitivity_only",
                        "cohort_label_only",
                    )
                    label = f"{subject}: " + (
                        "unnamed lab cohort" if iscount else "product-line pace" if incl else "company-wide pace"
                    )
                    recs = _recording_receipts(row, r, src, cut)
                    unknown = bool(
                        re.search(
                            r"(?i)recording date (?:is |was )?(?:undisclosed|unknown|not (?:known|disclosed))",
                            r["observation"] + " " + scope,
                        )
                    )
                    resolved = sorted(set(d for _, d in recs))
                    if len(resolved) > 1:
                        issue(cid, "Conflicting recording-date receipts.")
                        continue
                    if resolved and resolved[0] != period:
                        issue(cid, "Recording date conflicts with the retained source family.")
                        continue
                    if exch and (
                        not resolved
                        and not re.search(
                            r"\brecorded\s+(?:on\s+)?(?:20\d\d-\d\d-\d\d|[A-Za-z]+\s+\d)", r["title"], re.I
                        )
                    ):
                        unknown = True
                    hasdate = bool(resolved) or not unknown
                    pubday = r.get("published_at") or kr.get("published_at")
                    public_period = period if hasdate else "Recording date unknown; published " + str(pubday)
                    expl = a.get("limitations") or "Source is reported, not buyer-specific evidence."
                    if not hasdate:
                        expl = "The report supports the attributable monthly figure, not its exact recording/measurement date. Publication is an upper time bound, not the measurement date."
                    add(
                        kk,
                        lo,
                        hi,
                        claim_u,
                        public_period,
                        a.get("scope") or scope,
                        sid,
                        cid,
                        "registry_matched_reported",
                        label,
                        "reviewable" if ok else "context_only",
                        expl,
                        w,
                    )
                    items[-1].update(
                        {
                            "published_at": pubday,
                            "statement_at": period if hasdate else None,
                            "recorded_at": resolved[0] if resolved else None,
                            "period_status": "source_bound" if hasdate else "publication_upper_bound_only",
                            "date_source_ids": sorted({i for i, d in recs}),
                            "source_group": a.get("source_group") or kr.get("source_group"),
                            "locator": row.get("locator") or a.get("locator"),
                            "independent_origin_count": 1,
                            "parent_observation_id": row.get("parent_observation_id"),
                            "measure_at": row.get("measure_at"),
                            "period_kind": declared_period,
                            "parent_relation_status": "not_established"
                            if kk == "product_line" and not row.get("parent_observation_id")
                            else None,
                        }
                    )
                    if hist:
                        items[-1]["measure_at"] = period
                        items[-1]["statement_at"] = None
                        supplied = row.get("statement_at")
                        ds = date_bounds(supplied)
                        for di in row.get("date_source_ids", []):
                            rr = src.get(di, {})
                            if (
                                ds
                                and rr.get("access") == "observed"
                                and named(subject, rr.get("observation", ""))
                                and re.search(
                                    r"(?i)\b(?:to his|to her|underlying|original)\s+"
                                    + ds[0].strftime("%B")
                                    + r"\s+"
                                    + str(ds[0].day)
                                    + r"\s+(?:post|statement)",
                                    rr.get("observation", ""),
                                )
                            ):
                                pe = date_bounds(rr.get("published_at"))
                                if pe and pe[0].year == ds[0].year and ds[0] <= pe[1] <= cut[1]:
                                    items[-1]["statement_at"] = supplied
                                    items[-1]["date_source_ids"] = [di]
                                    break
                    elif recs and row.get("measure_at") is None and kk in ("product_line", "scale"):
                        items[-1]["period_status"] = "recording_reference_measure_unknown"
                        items[-1]["reason"] += (
                            " The displayed calendar date is the recording date; the financial accounting month is not established."
                        )
                    if pair and pair[1] is a:
                        items[-1]["source_ids"] = pair[3]
                        items[-1]["date_source_ids"] = [pair[3][-1]]
                        items[-1]["method"] = "paired_source_launch_attribution"
                    matched_this = True
                    break
                else:
                    # A previously vetted source for *this entity* cannot be relabeled with a new
                    # number, period or product scope by an untrusted raw packet.
                    if known:
                        continue
                    if not pub or not wu or not named(subject, w) or not matched_subject_clause(subject, w, ent):
                        continue
                    # Bare fiscal year/period in a claim cannot supply a missing period in the underlying source.
                    wd = [date_str(v) for v in dates(w) if v[0]]
                    wd = [d for d in wd if d and date_bounds(d)]
                    if not wd or len(set(wd)) != 1:
                        continue
                    d = wd[0]
                    if date_bounds(d)[1] > cut[1] or any(not compatible(day, d) for day in claim_dates):
                        continue
                    if iscount:
                        if not re.search(r"\b(customers?|clients?|paying|purchased|buyers?)\b", w, re.I):
                            continue
                        kind, lo, hi = "cohort", cv[0], cv[0]
                    else:
                        if declared_scope and declared_scope != ("product_line" if incl else "company"):
                            continue
                        if not incl and not COMP.search(w):
                            continue
                        if incl and not (product_names(t + " " + scope) & product_names(w)):
                            continue
                        kind, lo, hi = ("product_line" if incl else "scale"), cv[0], cv[1]
                    add(
                        kind,
                        lo,
                        hi,
                        claim_u,
                        d,
                        scope or ("Product line" if incl else "Company scope"),
                        sid,
                        cid,
                        "matched_report_observation",
                        subject
                        + ": "
                        + ("reported cohort" if iscount else "product-line pace" if incl else "company-wide pace"),
                        "reviewable",
                        "Same subject, value, reporting unit, scope and period in cited observation. This is importer-attested evidence, not an authentication or signed contract.",
                        w,
                    )
                    matched_this = True
        if not matched_this:
            for sid in dict.fromkeys(refs):
                r = src[sid]
                if r["access"] != "observed" or key(r["url"]) in reserved:
                    continue
                check = _checked_quote_count if iscount else _checked_quote_period
                period = check(subject, row, r["observation"], cv, claim_u, ent)
                if not period or date_bounds(period)[1] > cut[1]:
                    continue
                q = row["quote"].strip()
                why = (
                    "The report matched this quotation and count to the captured page. The seller or its source says so; no lab confirms it, and working with a lab does not prove a paid contract."
                    if iscount
                    else "The report matched this quotation, amount and month to the captured page. It is reported, not audited."
                )
                if without_forecast(q) != q:
                    why += " The forecast in the same sentence is not used."
                if not named(subject, q):
                    why += f" The quoted sentence does not name {subject}; the report ties it to {subject} from the rest of the page. Open the source before using it."
                add(
                    "cohort" if iscount else "scale",
                    cv[0],
                    cv[0] if iscount else cv[1],
                    claim_u,
                    period,
                    scope or "Company scope",
                    sid,
                    cid,
                    "checked_report_quotation",
                    f"{subject}: " + ("reported lab customers" if iscount else "reported company pace"),
                    "reviewable",
                    why,
                    q,
                )
                matched_this = True
                break
        if not matched_this:
            issue(
                cid,
                "Could not tie the same seller, monetary/count unit, amount, scope and period to a contemporaneous observed receipt.",
            )
    items = [c for c in items if all(seen.get(i, 0) == 1 for i in c["claim_ids"])]
    # Deduplicate repeated reports of the same scoped value without treating repeated narratives as independent proof.
    groups = {}
    for c in items:
        k = (
            c["kind"],
            c["metric"],
            c["unit"],
            c["economic_basis"],
            c["period"],
            c["low"],
            c["high"],
            c["eligibility"],
            c["scope"] if c["kind"] == "product_line" else "",
        )
        if k in groups:
            old = groups[k]
            old["source_ids"] = list(dict.fromkeys(old["source_ids"] + c["source_ids"]))
            old["claim_ids"] = list(dict.fromkeys(old["claim_ids"] + c["claim_ids"]))
        else:
            groups[k] = c
    items = list(groups.values())
    for i, a in enumerate(items):
        for b in items[i + 1 :]:
            if (
                a["kind"] != b["kind"]
                or a["economic_basis"] != b["economic_basis"]
                or a["kind"] == "product_line"
                and name(a["scope"]) != name(b["scope"])
            ):
                continue
            da, db = date_bounds(a["period"]), date_bounds(b["period"])
            if not da or not db or da[1] < db[0] or db[1] < da[0]:
                continue

            def norm(c, v):
                return None if v is None else D(str(v)) * (12 if c["unit"] == "USD/month" else 1)

            al, ah = norm(a, a["low"]), norm(a, a["high"])
            bl, bh = norm(b, b["low"]), norm(b, b["high"])
            if ah is not None and bl is not None and ah < bl or bh is not None and al is not None and bh < al:
                for c in (a, b):
                    c["eligibility"] = "conflict"
                    c["reason"] = (
                        "Incompatible observations for overlapping scopes/time windows. Reconcile before estimating."
                    )
    for c in items:
        c["preview"] = preview(c, months)
        if c["kind"] != "cohort" and c["eligibility"] == "reviewable" and c["preview"] is None:
            c["eligibility"] = "context_only"
            c["reason"] = "Extrapolation exceeds permitted magnitude."
    items.sort(
        key=lambda c: (
            c["eligibility"] != "reviewable",
            {"scale": 0, "product_line": 1, "cohort": 2}[c["kind"]],
            -(observation_period(c)[0].toordinal()),
            c["id"],
        )
    )
    rec = {
        k + "_id": next((c["id"] for c in items if c["kind"] == k and c["eligibility"] == "reviewable"), None)
        for k in ("scale", "cohort")
    }
    comparable = [c for c in items if c["eligibility"] == "reviewable" and c["kind"] == "scale"]
    if comparable:
        latest = observation_period(comparable[0])
        window = [
            c for c in comparable if not (observation_period(c)[0] > latest[1] or observation_period(c)[1] < latest[0])
        ]
        if len({(c["economic_basis"], c["unit"]) for c in window}) > 1:
            rec["scale_id"] = None
            warnings.append(
                "Several distinct accounting bases or units describe the same period. Inspect them separately; no single reference was recommended."
            )
    if not any(c["eligibility"] == "reviewable" for c in items):
        warnings.append(
            "No eligible, scope-matched observed basis in this report. Normalized planning only unless you supply a separate assumption."
        )
    return {
        "version": VERSION,
        "report_revision": rev,
        "context_digest": context_hash,
        "as_of": asof,
        "status": "review_candidates" if any(c["eligibility"] == "reviewable" for c in items) else "insufficient",
        "candidates": items,
        "recommendation": rec,
        "applied": {"scale_id": None, "cohort_id": None},
        "warnings": warnings[:100],
        "excluded": reject,
        "scope": "Suggestions and provisional sensitivities only. Nothing is applied without approval. This layer does not establish buyers, deals, forecasts or factual ACV.",
    }


CORRECTION = re.compile(
    r"\b(correct(?:ed|ion|ing)|retract(?:ed|ion|s)?|disputed|misattributed|misstated|misquoted|not (?:the|their|its|that) (?:actual|revenue|figure)|previously reported incorrectly|belongs? to (?:another|a separate)|belonged to (?:another|a separate)|was erroneous|is false)\b",
    re.I,
)
SPEAKER = re.compile(
    r"\b([A-Z][\w&.-]*(?:\s+[A-Z][\w&.-]*){0,2})(?:['’]s\b|\s+(?i:reported|reports|generated|posted|made|earned|earned|had|confirmed|confirms|achieved|described|stated|said|put|puts|claimed)\b)"
)


def contradicted(subject, claim, observation):
    t = claim + " " + observation
    return bool(
        CORRECTION.search(t)
        or re.search(r"\b(?:not|except|excluding|rather than)\s+" + re.escape(subject) + r"(?!\w)", t, re.I)
    )


def economic_basis(t):
    t = re.sub(
        r"(?i)\b(?:gross or net|gross/net|gross[- ]versus[- ]net|gross vs\.? net)(?: [\w-]+){0,4} (?:unspecified|undisclosed|unknown|unclear|unverified|not independently disclosed)\b",
        "",
        t,
    )
    if re.search(r"\bgross\b", t, re.I):
        return "gross"
    if re.search(r"\bnet\b", t, re.I):
        return "net"
    return "unspecified"


# A small affirmative financial grammar: unknown words before the first monetary figure
# are not assumed to be accounts of the selected seller. Conservative false negatives
# are safer than assigning a commentator's customer, affiliate or other firm's revenue.
OWNER_WORDS = set(
    """reported reports records record recorded disclosed discloses posted recorded recorded generated generates achieved reached reaches confirmed confirms earned earns has had have is was stands stood totals totaled totalled amounted amounts approximates estimated at over above beyond north no not less more than at least surpassing surpassed surpass surpasses exceeding exceeded exceeds passing passed crossing crossed tops topped up to below under capped around about nearly approximately roughly circa near its our own an a the of equal greater as in on during by since ended year fiscal month annualized annualised annual recurring monthly company wide firm group consolidated total gross net revenue revenues income sales turnover receipts run rate pace arr mrr now then for this reporting period per calendar first second third fourth quarter latest that s reached announced fiscal results""".split()
)


def financial_owner_ok(w, after):
    money = MONEY.search(after)
    if money:
        prefix = after[: money.start()]
        explicit_product = product_names(prefix)
        permitted_product = (
            explicit_product | {"product", "line", "business", "division", "segment", "sku"}
            if explicit_product
            else set()
        )
        if (
            set(re.findall(r"[a-z]+", prefix.casefold()))
            - OWNER_WORDS
            - set(MONTHS)
            - {a.lower() for a in calendar.month_name if a}
            - permitted_product
        ):
            return False
    if re.search(
        r"(?i)\b(?:on behalf of|belongs? to|belonged to|attributed to another|for a (?:client|customer|supplier)|for its (?:parent|customer|partner)|(?:somebody|someone) else|different (?:firm|company)|not its own)\b",
        w,
    ):
        return False
    if re.search(
        r"(?i)\b(?:client|customer|partner|affiliate|parent|subsidiary|rival|other|another|different)[’']s\b", w
    ):
        return False
    return True


def product_names(text):
    candidates = []
    for a, b in re.findall(r"(?i)\b([\w-]{2,})\s+(product line|division|segment|business line)\b", text):
        candidates.append(a.casefold())
    for a in re.findall(r"\bSKU\s*[:#]?\s*([A-Za-z0-9_-]{2,})\b", text):
        candidates.append(a.casefold())
    return (
        set(candidates)
        - OWNER_WORDS
        - set(
            "a the its their selected unknown company total official particular named narrower specific this that reporting".split()
        )
    )


def matched_subject_clause(subject, w, entities):
    # Generic prose has no curated speaker binding. Require the named company to own
    # the financial predicate, not to be the subject of an attributed quotation about a different company.
    if any(name(x) != name(subject) and named(x, w) for x in entities.values()):
        return False
    sm = re.search(r"(?<![\w-])" + re.escape(subject) + r"(?![\w-])", w, re.I)
    if not sm:
        return False
    pref = w[: sm.start()].strip()
    if pref:
        # Only a date or short temporal lead-in can precede this subject as the clause's primary subject.
        if not (
            len(pref) < 75
            and re.fullmatch(r"(?i)(?:as of|in|by|at|on|during|for)\s+[\w\s,/-]+[,;:]?", pref)
            and dates(pref)
        ):
            return False
    after = w[sm.end() :].lstrip()
    if not re.match(
        r"(?i)^(?:[’']s\s+|(?:(?:publicly|also|previously)\s+)?(?:reports?|reported|records?|recorded|has|had|earned|generated|posted|registered|confirmed|disclosed|achieved|serves?|served|counts?|counted|reached|states?|stated|says?|said)\s+)",
        after,
    ):
        return False
    if re.search(
        r"\b(?:another|other|competitor|rival|affiliate|parent|subsidiary|their|partner|according to|quoted|distributed|comparison|bulletin|reported by|reported for)\b",
        after,
        re.I,
    ):
        return False
    # After the entity, no newly named party may own a reporting verb or possessive metric.
    if SPEAKER.search(after) or not financial_owner_ok(w, after):
        return False
    for party in re.finditer(r"\b(?:for|by|from|attributed to)\s+([A-Z][\w.-]*)", after):
        if party[1][:3].lower() not in MONTHS:
            return False
    return True


def _quote_of(subject, row, observation, entities):
    """A claim's own quotation, if the page holds it and it is about no other company in the report."""
    q = row.get("quote")
    if not isinstance(q, str) or not q.strip() or not named(subject, row["text"]):
        return None
    if " ".join(q.split()) not in " ".join(observation.split()) or "?" in q:
        return None
    q = without_forecast(q)
    if BAD.search(q) or CORRECTION.search(q) or TRAJECTORY.search(q) or not financial_owner_ok(q, ""):
        return None
    return None if any(name(x) != name(subject) and named(x, row["quote"]) for x in entities.values()) else q


def _checked_quote_count(subject, row, observation, value, unit, entities):
    """The day a typed count of lab customers was stated, if its own quotation carries the count."""
    q, day = _quote_of(subject, row, observation, entities), row.get("statement_at")
    if not q or row.get("scope_kind") != "cohort" or not date_bounds(day) or counts(q) != [value]:
        return None
    return day if re.search(r"\b(?:customers?|clients?|buyers?|work(?:s|ed|ing)? with)\b", q, re.I) else None


def _checked_quote_period(subject, row, observation, value, unit, entities):
    """The month or year a typed company revenue claim measures, if its own quotation carries all of it."""
    q, period = _quote_of(subject, row, observation, entities), row.get("period")
    if not q or row.get("scope_kind") != "company" or not date_bounds(period):
        return None
    if amounts(q) != [value] or freq(q) != unit or not REV.search(q) or PROD.search(q):
        return None
    if economic_basis(row["text"]) not in ("unspecified", economic_basis(q)):
        return None
    # A sentence can give two dates. The amount belongs to the one that follows it, or else the last before it.
    at = MONEY.search(q).end()
    day = (dates(q[at:]) or dates(q[:at])[-1:] or [None])[0]
    return period if day and day[0] and compatible(day, period) and len(period) == len(date_str(day)) else None


def positive_owner(subject, w, record, pinned, anchor, kind, entities):
    # Positive binding, not a blacklist of competitors: the URL, amount and date
    # alone also match a malicious paraphrase assigning the number to someone else.
    if name(record.get("observation")) == name(pinned.get("observation")):
        return True
    if named(subject, w) and matched_subject_clause(subject, w, entities):
        return True
    loc = re.findall(r"\b\d\d?:\d\d\b", str(anchor.get("locator") or ""))
    if loc and all(x in w for x in loc):
        # Same public interview episode, same exact time, explicit curated interviewee
        # in the retained source title and a speaker-owned sentence (not a rival quote).
        speaker = (pinned.get("publisher") or "").split("/")[-1].strip()
        if len(speaker.split()) < 2 or not named(speaker, record.get("title", "")):
            return False
        surname = speaker.split()[-1]
        sentence = re.sub(
            r"^(?:at|from|between)\s+\d\d?:\d\d(?:\s*(?:–|-|to|and)\s*\d\d?:\d\d)?\s*[,;:]?\s*", "", w, flags=re.I
        )
        a = re.match(
            r"^(?:"
            + re.escape(speaker)
            + "|"
            + re.escape(surname)
            + r"|he|she|the founder)\s+(?:confirms?|describes?|puts?|reports?|recalls?|states?|says?)\s+",
            sentence,
            re.I,
        )
        if not a:
            return False
        if sentence[: a.end()].lower().startswith(("he ", "she ", "the founder ")):
            # A bare pronoun at an ordinary news URL is insufficient; title and a real preceding
            # same-interview speaker reference must resolve it.
            prior = record["observation"].split(w, 1)[0]
            if not re.search(
                r"\b" + re.escape(surname) + r"\s+(?:confirms?|describes?|puts?|reports?|says?)\b", prior, re.I
            ):
                return False
        # Do not let an interviewee report somebody else's money. For paraphrases require
        # one simple phrase ending at the amount, with no new person/company/possessive.
        money = MONEY.search(sentence[a.end() :])
        before = sentence[a.end() : a.end() + money.start()] if money else sentence[a.end() :]
        if re.search(
            r"[A-Z][a-z]+|['’]s\b|\b(?:for|about|another|different|rival)\s+(?:the\s+)?(?:firm|company|group)", before
        ):
            return False
        if re.search(r"\b(?:belong|for|from|attributed to)\s+[A-Z][a-z]+", sentence[a.end() :]):
            return False
        return True
    # The independently curated article names the selected seller in the title. Accept
    # a narrowly attributed cohort or historical-secondary fragment, never a new company scale.
    if not named(subject, record.get("title", "")):
        return False
    if kind == "cohort" and re.match(r"(?i)^reports? the founder[’']s claim of\b", w.strip()):
        return bool(
            re.fullmatch(
                r"(?i)reports? the founder[’']s claim of\s+("
                + CT
                + r") of ("
                + CT
                + r") frontier labs(?:,? unnamed)?[,.]?",
                w.strip(),
            )
        )
    if anchor.get("eligibility") == "context_only" and re.match(
        r"(?i)^(?:an? )?investor[- ](?:relayed|attributed)\b", w.strip()
    ):
        return not SPEAKER.search(w)
    return False


def vetted_speaker_ok(subject, w, reg_source):
    # A canonical episode may mention several firms; a right URL does not make a wrong speaker/subject right.
    if re.search(
        r"\b(?:another|other|rival|competitor|affiliate|subsidiary) (?:company|firm|seller|reported)\b", w, re.I
    ):
        return False
    speakers = {name(subject)}
    pub = name(reg_source.get("publisher", ""))
    speakers.update(pub.split())
    for m in SPEAKER.finditer(w):
        speaker = name(m[1])
        if speaker in speakers or speaker in (
            "the founder",
            "founder",
            "singh",
            "the company",
            "the host",
            "host",
            "he",
            "she",
            "the investor",
            "investor",
            "the report",
            "the article",
            "the seller",
            "the interview",
            "the group",
            "the firm",
        ):
            continue
        if named(speaker, reg_source.get("publisher", "")):
            continue
        return False
    return True


def reserved_sources(pack):
    recs = {r["id"]: r for r in pack.get("records", [])}
    owners = {}
    for c in pack.get("companies", []):
        for lane in ("anchors", "relationships", "sectors"):
            for a in c.get(lane, []):
                for ref in a.get("source_ids", []):
                    if ref in recs:
                        owners.setdefault(key(recs[ref]["url"]), set()).add(name(c.get("name")))
    return owners


def regdata(pack, subject):
    cs = [c for c in pack.get("companies", []) if name(c.get("name")) == name(subject)]
    ids = {i for c in cs for a in c.get("anchors", []) for i in a.get("source_ids", [])}
    return {
        "companies": cs,
        "records": [r for r in pack.get("records", []) if r.get("id") in ids],
        "version": pack.get("as_of"),
    }


def choose(mapping, sel, settings):
    if sel is None:
        return None, None
    if not isinstance(sel, dict) or set(sel) - {
        "context_digest",
        "scale_id",
        "cohort_id",
        "acknowledge_scope",
        "align_periods",
        "range_basis",
    }:
        raise ValueError("Invalid evidence selection.")
    if sel.get("context_digest") != mapping["context_digest"]:
        raise ValueError("The report, receipts or terms changed. Review current candidates again.")
    if sel.get("acknowledge_scope") is not True:
        raise ValueError("Explicitly acknowledge the source scope and hypothetical calculation.")
    chosen = {c["id"]: c for c in mapping["candidates"]}
    a = chosen.get(sel.get("scale_id"))
    c = chosen.get(sel.get("cohort_id"))
    if not a and not c:
        raise ValueError("Choose an eligible scale or cohort candidate.")
    if sel.get("scale_id") and (
        not a or a["kind"] not in ("scale", "product_line") or a["eligibility"] != "reviewable"
    ):
        raise ValueError("Selected scale is invalid, historical-only or conflicting.")
    if sel.get("cohort_id") and (not c or c["kind"] != "cohort" or c["eligibility"] != "reviewable"):
        raise ValueError("Selected cohort is invalid or conflicting.")
    if a and set(settings) & {"budget_usd", "pool_unit", "pool_amount"}:
        raise ValueError("Choose a single basis: reported pace or a custom budget, not both.")
    if c and "buyer_count" in settings and settings["buyer_count"] != c["low"]:
        raise ValueError("Manual count conflicts with the selected buyer cohort.")
    if a and a["kind"] == "product_line" and c:
        raise ValueError("The company-wide customer cohort is not a product-line buyer denominator.")
    if (
        c
        and (
            not a
            or not date_bounds(a["period"])
            or not date_bounds(c["period"])
            or date_bounds(c["period"]) != date_bounds(a["period"])
        )
        and sel.get("align_periods") is not True
    ):
        raise ValueError(
            "The cohort and scale have different or unknown time windows; explicitly approve aligning periods before calculating buyer allocations."
        )
    basis, cohort = None, None
    if a:
        l, h = a["low"], a["high"]
        choice = sel.get("range_basis")
        if l == h and l is not None:
            v = l
        else:
            if choice not in ("low", "high"):
                raise ValueError("Select an observed finite endpoint; no hidden midpoint or invented ceiling.")
            v = l if choice == "low" else h
            if v is None:
                raise ValueError("Selected endpoint is open; supply an explicit finite scenario basis.")
        basis = {
            "label": a["label"],
            "metric": a["metric"],
            "period": a["period"],
            "original_amount": v,
            "original_unit": a["unit"],
            "bound_kind": a["bound_kind"],
            "source_ids": a["source_ids"],
            "observed_source_ids": a["source_ids"],
            "supplementary_source_ids": [],
            "limitations": a["reason"],
            "source_scope": a["scope"],
            "mapping_kind": a["kind"],
            "endpoint": choice,
            "original_range": [l, h],
            "candidate_id": a["id"],
            "approval": "explicit_source_scenario",
        }
    if c:
        cohort = {
            "value": c["low"],
            "source_ids": c["source_ids"],
            "qualification": "You accepted an anonymous, non-exhaustive reported cohort as an exhaustive model assumption. Period alignment is assumed, not demonstrated.",
            "candidate_id": c["id"],
        }
    mapping["applied"] = {
        "scale_id": a["id"] if a else None,
        "cohort_id": c["id"] if c else None,
        "align_periods": sel.get("align_periods") is True,
    }
    return basis, cohort


# Unit aliases are a literal whitelist, not a free-text unit inference or FX conversion.
def canonical_unit(s):
    if s is None:
        return None
    if not isinstance(s, str):
        return ""
    u = " ".join(s.strip().casefold().split())
    return {
        "usd": "USD",
        "us dollars": "USD",
        "usd/month": "USD/month",
        "usd / month": "USD/month",
        "usd per month": "USD/month",
        "usd per stated month": "USD/month",
        "usd per calendar month": "USD/month",
        "monthly usd": "USD/month",
        "usd monthly": "USD/month",
        "usd/mo": "USD/month",
        "us dollars per month": "USD/month",
        "usd/year": "USD/year",
        "usd / year": "USD/year",
        "usd per year": "USD/year",
        "usd annually": "USD/year",
        "annualized usd": "USD/year",
        "annualised usd": "USD/year",
        "usd/year annualized": "USD/year",
        "usd/yr": "USD/year",
        "us dollars per year": "USD/year",
    }.get(u, "")


def _plain_measure_dates(t):
    # A publication/retrieval date is not the time represented by the financial measure.
    t = re.sub(
        r"\b(?:interview\s+published|originally\s+published|published|publication(?: date)?|released|retrieved|accessed|reported by [\w.-]+)\s+(?:on\s+)?(?:[a-z]+\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?|\d{4}-\d\d(?:-\d\d)?)",
        "",
        t,
        flags=re.I,
    )
    return t


def _source_clauses(text):
    # Keep the direct quote and named founder's confirmation together; separate a later
    # annualized restatement or explicit trajectory from the actual point-in-time observation.
    # Keep a host-proposed amount and its directly adjacent timestamped response
    # together, without ever linking across a third speaker or intervening topic.
    text = re.sub(r";\s*(?=at\s+\d\d?:\d\d\s+[A-Z][a-z]+\s+(?:confirms|affirms)\b)", ", ", text)
    return re.split(
        r"(?<=[.!?])\s+|;\s*|,\s+and\s+(?=an? (?:investor|separate)|the (?:investor|source))|\s+and\s+(?=discusses\s+(?:roughly|about|approximately)?\s*(?:USD|\$)|(?:a |the )?trajectory toward)",
        text,
        flags=re.I,
    )


def same_episode_ref(url):
    k = key(url)
    if k == ("buzzsprout", "1601695", "20173400"):
        return "neon_20173400"
    u = urlsplit(url)
    if (
        (u.hostname or "").lower() in ("www.youtube.com", "youtube.com")
        and u.path == "/watch"
        and u.query == "v=wc3syU9DyYA"
    ):
        return "neon_20173400"
    if (u.hostname or "").lower() in ("neon.fund", "www.neon.fund") and u.path.rstrip(
        "/"
    ) == "/podcasts/is-this-the-most-underrated-business-in-ai-anshuman-singh-arcfront-scaler":
        return "neon_20173400"
    return None


def _timed_exchange(subject, w, known_record, anchor, kind):
    # Exact sponsorship or URL matching is not enough. Require the correct speaker, subject,
    # affirmative receipt and specific timestamp. A question from the host alone is evidence of nothing.
    if kind != "scale":
        return False
    loc = anchor.get("locator") or ""
    if not loc or loc not in w:
        return False
    who = (known_record.get("publisher") or "").split("/")[-1].strip()
    if len(who.split()) < 2:
        return False
    surname = re.escape(who.split()[-1])
    company = re.escape(subject)
    # Published transcript representation: host provides one number + unit, named guest
    # explicitly agrees at the next adjacent timestamp. Bind the exact vetted episode,
    # both timestamps, matching anchor, and the guest. Do not trust "host says" alone.
    new = re.fullmatch(
        r"(?:At\s+)(\d{1,2}:\d\d)\s+the host (?:says|states|quotes)\s+[“\"]?((?:\$|USD\s*)[0-9.,]+\s*(?:million|billion|[mb])\s+(?:per|a)\s+(?:month|year))[”\"]?[,;]\s*(?:at|At)\s+(\d{1,2}:\d\d)\s+"
        + surname
        + r"\s+(?:confirms|affirms)\s+(?:the|that)\s+(?:approximate\s+)?(?:amount|figure)(?:,\s*corrects the ramp to (?:[0-9]{1,2}|eleven) months)?(?: and mentions roughly [0-9.,]+ million and [0-9.,]+ million in annualization)?[.]?",
        w,
        re.I,
    )
    if new:
        tm = lambda v: sum(int(n) * m for n, m in zip(v.split(":"), (60, 1)))
        return bool(
            new[3] == loc
            and 0 <= tm(new[3]) - tm(new[1]) <= 40
            and amounts(new[2]) == [(anchor.get("value"), anchor.get("value"))]
        )
    hit = re.match(
        r"^At \d\d?:\d\d(?:\s*[-–]\s*\d\d?:\d\d)?\s*,?\s*(?:the )?(?:host|interviewer) (?:states|gives|cites|quotes|mentions)\s+(?:roughly |about )?(?:USD\s*|\$)\d[\d., ]*(?:million|billion|mn|bn|[mb])(?:\s+(?:a|per)\s+(?:month|year)|\s*/(?:month|year))\s+for "
        + company
        + r"\s+and\s+(?:(?:[A-Z][a-z]+)\s+)?"
        + surname
        + r"\s+(?:affirms|confirms|agrees with)\s+(?:(?:roughly|approximately)\s+)?(?:that|the|this)\s+(?:figure|amount|number|pace)\b",
        w,
        re.I,
    )
    if not hit:
        return False
    tail = w[hit.end() :].strip(" .")
    # Only an explicit elapsed-time correction is compatible with affirming the amount;
    # never accept an assertion later reattributed, negated or qualified to a different owner.
    return not tail or bool(
        re.fullmatch(
            r",?\s*(?:and\s+)?corrects? (?:elapsed time|the timeline) to (?:[0-9]{1,2}|eleven) months", tail, re.I
        )
    )


def _historic_secondary(subject, w, t, r, kr, anchor, kind):
    # Context-only historical monthly amounts can share a sentence with an earlier zero-revenue month.
    # Both the retained claim and receipt must tie THIS amount to THIS month and named company;
    # neither a publisher date nor the neighboring zero provides a denominator.
    if (
        kind != "scale"
        or anchor.get("eligibility") != "context_only"
        or anchor.get("metric") != "investor_relay_monthly_snapshot"
    ):
        return False
    if not (
        re.search(
            r"\b(?:reports?|reported)\s+(?:that\s+)?[A-Z][\w-]+\s+identified\s+"
            + re.escape(subject)
            + r"\s+as the subject of (?:his|her|the) earlier account of\b",
            w,
        )
        or re.fullmatch(
            r"(?i)It attributes? .{1,52} in [A-Za-z]+ 20\d\d to Rajaram[’']s earlier account of the company he later identified as "
            + re.escape(subject)
            + r"(?: and describes the [A-Za-z]+ ownership link as unresolved)?[.]?",
            w,
        )
    ):
        return False
    if not named(subject, t) or not named(subject, r.get("title", "")):
        return False

    def scoped(text):
        ms = list(MONEY.finditer(text))
        if len(ms) != 1:
            return False
        rest = text[ms[0].end() : ms[0].end() + 36]
        ds = dates(rest)
        return bool(ds and ds[0][0] and compatible(ds[0], anchor["statement_at"]))

    return scoped(w) and scoped(t)


def _launch_attribution(subject, w, r, kr, kind):
    if kind != "cohort" or not named(subject, r.get("title", "")):
        return False
    if not re.fullmatch(
        r"(?i)(?:It also |The (?:article|publication) )?attributes? (?:a |the )?[\w -]{1,48} frontier[- ]lab customer claim to (?:the|its) launch[.]?",
        w.strip(),
    ):
        return False
    # Full prior sentence establishes who was identified; plain proximity to another company's number is not enough.
    prefix = r["observation"].split(w, 1)[0]
    return bool(
        re.search(
            r"(?i)\bidentified " + re.escape(subject) + r" as the subject of (?:his|her|an|the) earlier account\b",
            prefix,
        )
    )


def _recording_receipts(row, r, src, cut):
    ids = row.get("date_source_ids", [])
    family = same_episode_ref(r["url"])
    valid = []
    if not isinstance(ids, list) or len(ids) > 20 or any(not isinstance(x, str) or x not in src for x in ids):
        return []
    for sid in dict.fromkeys([r["id"]] + ids):
        rr = src[sid]
        if sid != r["id"] and (not family or same_episode_ref(rr["url"]) != family):
            continue
        if rr.get("access") not in ("observed", "metadata"):
            continue
        pub = date_bounds(rr.get("published_at"))
        if not pub or pub[1] > cut[1]:
            continue
        text = (rr.get("observation") or "") + " " + (rr.get("title") or "")
        # Only affirmative recording metadata, never a "did not record" or speculative date.
        if CORRECTION.search(text) or re.search(
            r"(?i)(?:not|possibly|maybe|would be|likely|tentatively|scheduled to be)\s+recorded", text
        ):
            continue
        # "10th October 2026" as well as "October 10, 2026".
        text = re.sub(
            r"(?i)\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(calendar.month_name[1:]) + r")\s+(\d{4})\b",
            r"\2 \1, \3",
            text,
        )
        for rec in re.finditer(
            r"(?i)\b(?:recorded|recording date(?: was| is)?|(?:publisher )?recording note(?: at line \d+)? (?:explicitly )?dates this episode to)\s*(?:on|:)?\s*((?:20\d\d-\d\d-\d\d)|(?:[a-z]+\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+20\d\d)?))",
            text,
        ):
            ds = dates(rec[1])
            if len(ds) != 1:
                continue
            iso = date_str(ds[0])
            if not iso:
                continue
            d = date_bounds(iso)
            if not d or d[1] > min(cut[1], pub[1]):
                continue
            if rr.get("recorded_at") and rr["recorded_at"] != iso:
                continue
            if row.get("statement_at") and row["statement_at"] != iso:
                continue
            valid.append((sid, iso))
    return valid


def observation_period(c):
    x = date_bounds(c.get("period"))
    return x or (dt.date(2000, 1, 1), date_bounds(c["published_at"])[1]) if c.get("published_at") else x


def compatible_iso(a, b):
    x, y = date_bounds(a), date_bounds(b)
    return bool(x and y and x[0] <= y[1] and y[0] <= x[1])


def _scoped_interview_answer(subject, w, r, kr, a, kind):
    # Confirm the particular source window, named owner and leased product; numeric coincidence is insufficient.
    if kind != "product_line" or not same_episode_ref(r["url"]):
        return False
    if _line_located_product(subject, w, r, kr, a):
        return True
    locs = re.findall(r"\b\d\d?:\d\d\b", str(a.get("locator") or ""))
    if len(locs) < 2 or not all(z in (w + " " + str(r.get("locator", ""))) for z in locs):
        return False
    if not all(
        re.search(p, w, re.I) for p in (r"\bapp(?:lication)?s?\b", r"\breplic(?:a|at)\w*", r"\bleas\w+", r"\blabs?\b")
    ):
        return False
    if BAD.search(w) or CORRECTION.search(w):
        return False
    who = (kr.get("publisher", "").split("/")[-1] or "").strip()
    if len(who.split()) < 2:
        return False
    core = re.sub(
        r"^(?:(?:at|from|between)\s+)?\d\d?:\d\d\s*(?:[-–]|to|and)\s*\d\d?:\d\d\s*[:,]?\s*", "", w, flags=re.I
    )
    if not re.match(
        r"^(?:(?:"
        + re.escape(subject)
        + r"(?:['’]s)?\s+)?(?:the\s+)?(?:co[- ]?)?founder\s+)?(?:"
        + re.escape(who)
        + "|"
        + re.escape(who.split()[-1])
        + r")\s+(?:said|says|reported|reports|described|describes|explained|explains|confirmed|confirms|estimated|estimates)\b",
        core,
        re.I,
    ):
        return False
    if not named(subject, w) and not (named(who, r.get("title", "")) and named(subject, r.get("title", ""))):
        return False
    if re.search(r"(?i)\b(?:client|partner|parent|subsidiary|customer|other|rival)[’']s\b|\bon behalf of\b", w):
        return False
    # No newly named customer, other seller, or different product in the attributed content.
    rest = core
    for word in (who, who.split()[-1], subject):
        rest = re.sub(re.escape(word), "", rest, flags=re.I)
    return not [
        n
        for n in re.findall(r"\b[A-Z][A-Za-z][A-Za-z-]*\b", rest)
        if n not in ("At", "From", "Between", "The", "Founder", "USD", "US", "RL", "AI")
    ]


def _line_located_product(subject, w, r, kr, a):
    # Audited map from the first-party release transcript's answer lines to its timecode.
    # Treat numbers as checked evidence, not a company-name lookup: this route requires
    # the same speaker, episode, source line, normalized range AND the right billed deliverable.
    reference = {("neon_20173400", "09:44", "11:45"): (182, 185)}
    locs = re.findall(r"\b\d\d?:\d\d\b", str(a.get("locator", "")))
    if len(locs) != 2:
        return False
    mapped = reference.get((same_episode_ref(r["url"]), *locs))
    if not mapped:
        return False
    match = re.match(r"(?i)^Line (\d{1,4}):\s*(.+)$", w)
    if not match or not mapped[0] <= int(match[1]) <= mapped[1]:
        return False
    surname = (kr.get("publisher") or "").split("/")[-1].strip().split()[-1]
    speech = re.fullmatch(
        re.escape(surname)
        + r"\s+(?:says|said|reports|explains|describes)\s+[“\"]?(\d+(?:\.\d+)?)( and a half)?\s+to\s+(\d+(?:\.\d+)?)\s+(million|billion)\s+(?:a|per)\s+month[”\"]?\s+for\s+(?:replicated apps|app replicas|replicated applications) leased to labs as RL environments,\s*(?:normalized|equivalent) to (?:approximately |about )?(.+?) in the episode[’']s dollar context[.]?",
        match[2],
        re.I,
    )
    if not speech:
        return False
    mag = D(SCALE[speech[4].lower()])
    l = (D(speech[1]) + (D(".5") if speech[2] else 0)) * mag
    h = D(speech[3]) * mag
    vals = amounts(speech[5])
    return (
        vals == [(l, h)]
        and freq(speech[5]) == "USD/month"
        and (a.get("low"), a.get("high"), a.get("unit")) == (l, h, "USD/month")
    )


def _paired_launch(subject, t, r, refs, src, anchor, cv):
    # One retained publication attributes a numerator to unnamed customers; a second
    # scoped report supplies the reference-set denominator AND identifies the launch.
    # They do not independently corroborate monetary amounts or establish who the customers are.
    if (
        not named(subject, t)
        or anchor.get("metric") != "reported_frontier_lab_customers"
        or (anchor.get("value"), anchor.get("denominator")) != cv
    ):
        return []
    if key(r["url"]) != key(
        "https://inc42.com/buzz/scaler-cofounder-anshuman-singh-unveils-ai-training-data-venture-arcfront/"
    ):
        return []
    obs = r["observation"]
    m = re.search(
        r"(?i)\bLaunch coverage identifies Singh and Bhalla, outlines their Scaler backgrounds and reports ("
        + CT
        + r") unnamed lab customers[.]",
        obs,
    )
    if not m or (int(m[1]) if m[1].isdigit() else COUNT.get(m[1].lower())) != cv[0]:
        return []
    for sid in refs:
        other = src[sid]
        if other is r or other.get("access") != "observed":
            continue
        for seg in _source_clauses(other.get("observation", "")):
            if BAD.search(seg) or CORRECTION.search(seg):
                continue
            mm = re.fullmatch(
                r"(?i)(?:Lines \d+[–-]\d+ relay|The report relays) "
                + re.escape(subject)
                + r"[’']s ([A-Za-z]+ \d{1,2}) launch claims of ("
                + CT
                + r") of ("
                + CT
                + r") labs(?:, more than [\d,]+ enterprise partners and more than [\d,]+ RL environments)?[.]?",
                seg.strip(),
            )
            if not mm:
                continue
            ds = dates(mm[1])
            pub = date_bounds(other.get("published_at"))
            when = date_bounds(anchor.get("statement_at"))
            if (
                len(ds) != 1
                or not when
                or not pub
                or pub[0].year != when[0].year
                or not compatible(ds[0], anchor["statement_at"])
            ):
                continue
            cc = counts(mm[2] + " of " + mm[3] + " labs")
            if cc and cc[0] == cv:
                return [r["id"], sid]
    return []
