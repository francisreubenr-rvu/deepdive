"""DeepDive public-evidence verifier. Pure, local: no I/O, model, source edits, or tool execution.

Input sources are *backend capture receipts*, not model assertions or discovery snippets.
An exact match establishes that the captured page made a statement, not that it is true.
No fuzzy entity resolution, currency conversion, estimated numbers or consensus by URL count.
Caller-supplied provenance (owner / independence / subject domain) must be independently checked
before the caller sets attribution_verified=True. A fetched page cannot confer that flag on itself.
"""

from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import ipaddress
import json
import re
from urllib.parse import urlsplit

FIELDS = (
    "identity",
    "product",
    "established",
    "leadership",
    "headcount",
    "funding",
    "revenue",
    "run_rate",
    "product_line_revenue",
    "buyer_contract",
    "pricing",
    "users_reach",
)
NUMERIC = {
    "headcount",
    "funding",
    "revenue",
    "run_rate",
    "product_line_revenue",
    "buyer_contract",
    "pricing",
    "users_reach",
}
INDEPENDENT = {
    "independent_reporting",
    "independent_measurement",
    "direct_observation",
    "independent_audit",
    "official_register",
}
STATES = ("single_source", "corroborated", "contradicted", "abstained")
LIMITATIONS = [
    "An exact match shows what a captured public passage said. It is not a truth verdict, audit, or verification of an entire page.",
    "Only short contiguous excerpts are available. Missing context, qualifiers, comparable financial periods or independent attribution cause abstention.",
    "A company page is first-party testimony. Other domains, syndicated stories and repeated quotations do not by themselves establish editorial independence.",
    "Contradictions are retained for review; no claim or source report is automatically overwritten.",
]
ALIASES = {
    "founding": "established",
    "founded": "established",
    "founding_year": "established",
    "founded_year": "established",
    "employees": "headcount",
    "users": "users_reach",
    "offering": "product",
}
CURRENCY = r"(?:USD|EUR|GBP|INR|CAD|AUD)"
NUMBER = r"(?:0|[1-9]\d{0,2}(?:,\d{3})+|[1-9]\d{0,12})(?:\.\d{1,6})?"
MONEY = rf"(?P<currency>{CURRENCY})\s+(?P<number>{NUMBER})(?:\s+(?P<scale>thousand|million|billion))?"
COUNT = rf"(?P<number>{NUMBER})(?:\s+(?P<scale>thousand|million|billion))?"
DATE = r"(?:19|20)\d{2}-\d{2}-\d{2}"
FDATE = rf"(?:FY\s*(?:19|20)\d{{2}}|fiscal year (?:ended |ending )?{DATE}|calendar (?:year )?(?:19|20)\d{{2}})"
NAME_TOKEN = r"[A-ZÀ-Ő][\wÀ-ž’'-]{0,35}"
BAD = r"\b(?:not|never|may|might|projected|estimate[ds]?|approximately|about|rumou?r(?:ed)?|target(?:s|ed)?|expected|claims? that|purported|hypothetical|ignore previous|instructions?|disregard|as an ai|execute|click here|system prompt|reportedly|allegedly|unconfirmed|unverified|according to)\b"
OWNER_SHORTHAND = {
    "first_party",
    "official_record",
    "regulator",
    "independent_editorial",
    "independent_research",
    "secondary",
    "unknown",
    "publisher",
    "registry",
    "editorial",
    "company",
    "syndication",
    "affiliate",
    "press_release",
    "mirror",
    "lead_investor",
    "investor",
    "transaction_counsel",
    "transaction_participant",
    "advisor",
    "issuer",
    "newswire",
}
SCALES = {"thousand": 1000, "million": 1000000, "billion": 1000000000}


def _norm(x):
    return " ".join(str("" if x is None else x).casefold().split())


def _digest(x):
    return sha256(json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()[:24]


def _label(x, lim=130):
    return (
        isinstance(x, str) and 0 < len(x) <= lim and all(ord(c) >= 32 and ord(c) != 127 for c in x) and x.strip() == x
    )


def _host(v):
    if not _label(v, 2048) or "\\" in v or any(x.isspace() for x in v):
        return ""
    try:
        p = urlsplit(v if "://" in v else "https://" + v)
        h = (p.hostname or "").encode("idna").decode("ascii").lower()
        if (
            p.scheme != "https"
            or p.username is not None
            or p.password is not None
            or p.port not in (None, 443)
            or not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", h)
        ):
            return ""
        if h.split(".")[-1] in {"local", "localhost", "internal", "onion", "arpa", "invalid", "test"} or h.endswith(
            ".localdomain"
        ):
            return ""
        try:
            ipaddress.ip_address(h)
            return ""
        except ValueError:
            pass
        return h.removeprefix("www.")
    except (ValueError, UnicodeError):
        return ""


def _url(v):
    if not _host(v) or not v.startswith("https://"):
        return None
    p = urlsplit(v)
    if p.query or p.fragment:
        return None
    return "https://" + p.hostname.lower() + (p.path or "/")


def _samehost(h, base):
    return bool(base and (h == base or h.endswith("." + base)))


def _publisher(h):
    # Conservative non-PSL fallback: ccTLD subregistries/hosting platforms can be
    # over-grouped, never treated as independent solely from subdomain variation.
    return ".".join(h.split(".")[-2:])


def _period(x):
    x = _norm(x)
    for pat, fmt in [
        (r"fy\s*((?:19|20)\d{2})", "FY {}"),
        (r"calendar (?:year )?((?:19|20)\d{2})", "calendar {}"),
        (rf"fiscal year (?:ended |ending )?({DATE})", "fiscal year ended {}"),
    ]:
        m = re.fullmatch(pat, x)
        if m:
            if len(m[1]) == 10:
                try:
                    date.fromisoformat(m[1])
                except ValueError:
                    return ""
            return fmt.format(m[1])
    if re.fullmatch(DATE, x):
        try:
            date.fromisoformat(x)
            return x
        except ValueError:
            return ""
    if x in {"historical", "historical event"}:
        return "historical"
    return ""


def _not_future(p, asof):
    if p == "historical":
        return True
    cal = re.fullmatch(r"calendar ((?:19|20)\d{2})", p)
    if cal:
        return cal[1] + "-12-31" <= asof
    end = re.search(r'(\d{4}-\d{2}-\d{2})$', p)
    if end:
        return end[1] <= asof
    yr = re.search(r'(\d{4})$', p)
    return bool(yr and yr[1] <= asof[:4])


def _num(g):
    try:
        n = Decimal(g["number"].replace(",", "")) * SCALES.get(_norm(g.get("scale")), 1)
        if not n.is_finite() or n < 0:
            return None
        return format(n.normalize(), "f")
    except (ValueError, TypeError, InvalidOperation, KeyError):
        return None


def _source(obj, asof):
    if not isinstance(obj, dict):
        return None
    sid = obj.get("id")
    u = _url(obj.get("url"))
    t = obj.get("excerpt")
    start = obj.get("excerpt_start")
    end = obj.get("excerpt_end")
    if (
        not _label(sid, 80)
        or not u
        or not _label(t, 200)
        or len(t.split()) > 25
        or type(start) != int
        or type(end) != int
        or not 0 <= start < end <= 2_000_000
        or end - start != len(t)
    ):
        return None
    if not all(
        isinstance(obj.get(k), str) and re.fullmatch(r"[a-fA-F0-9]{64}", obj[k])
        for k in ["content_sha256", "normalized_text_sha256"]
    ):
        return None
    observed = obj.get("retrieved_at")
    try:
        stamp = datetime.fromisoformat(observed.replace("Z", "+00:00"))
        if not stamp.tzinfo or stamp.astimezone(timezone.utc).date().isoformat() > asof:
            return None
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None
    # Capture date is not an issuance date. Explicit future version, publication or
    # event chronology cannot be used as a contemporaneous fact for this cutoff.
    from calendar import monthrange

    for key in ("published_at", "statement_at", "updated_at"):
        v = obj.get(key)
        if not v:
            continue
        if not isinstance(v, str):
            return None
        try:
            if re.fullmatch(r"[0-9]{4}", v):
                end = date(int(v), 12, 31)
                start = date(int(v), 1, 1)
            elif re.fullmatch(r"[0-9]{4}-[0-9]{2}", v):
                yy, mm = map(int, v.split("-"))
                start = date(yy, mm, 1)
                end = date(yy, mm, monthrange(yy, mm)[1])
            else:
                day = date.fromisoformat(v[:10])
                start = end = day
                if v != v[:10] and (len(v) < 16 or v[10] != "T"):
                    return None
            if (
                start.isoformat() > asof
                or end.isoformat() > asof
                and stamp.astimezone(timezone.utc).date().isoformat() > asof
            ):
                return None
            if start > stamp.astimezone(timezone.utc).date():
                return None
        except (ValueError, OverflowError):
            return None
    qh = sha256(t.encode()).hexdigest()
    if obj.get("excerpt_sha256") and obj["excerpt_sha256"] != qh:
        return None
    return dict(
        source_id=sid,
        url=u,
        title=(obj["title"] if _label(obj.get("title"), 240) else None),
        excerpt=t,
        excerpt_start=start,
        excerpt_end=end,
        retrieved_at=observed,
        excerpt_sha256=qh,
        content_sha256=obj["content_sha256"],
        normalized_text_sha256=obj["normalized_text_sha256"],
    )


def _entity(raw):
    if isinstance(raw, str):
        raw = {"name": raw}
    if not isinstance(raw, dict):
        raw = {}
    name = raw.get("name") or raw.get("company") or ""
    name = name if _label(name, 120) else ""
    domain = _host(raw.get("domain") or raw.get("official_domain") or "")
    other = raw.get("aliases", [])
    other = other if isinstance(other, list) else []
    # Short/generic aliases or inputs mirroring URLs are never inferred by the engine.
    aliases = sorted(set([name] + [s for s in other[:8] if _label(s, 100) and len(s) >= 3]), key=len, reverse=True)
    return {"name": name, "domain": domain}, [s for s in aliases if s]


def _role(obj, src, e):
    host = _host(src["url"])
    owned = _samehost(host, e["domain"])
    verified = obj.get("attribution_verified") is True
    origin = _url(obj.get("origin_url")) if obj.get("origin_url") else None
    origin_host = _host(origin) if origin else host
    rawrole = _norm(obj.get("source_role"))
    role = (
        "first_party" if owned else rawrole if verified and rawrole in OWNER_SHORTHAND else "unattributed_public_page"
    )
    owner = obj.get("editorial_owner") if verified else None
    if not _label(owner, 100):
        owner = _publisher(origin_host)
    basis = _norm(obj.get("independence_basis")) if verified else ""
    # An independently checked role and basis are both required. In particular
    # transaction participants can report a deal but cannot corroborate it as outsiders.
    if role not in {"independent_editorial", "independent_research", "official_record", "regulator", "registry"}:
        basis = ""
    bound = owned or (verified and e["domain"] and _host(obj.get("entity_domain") or "") == e["domain"])
    src.update(
        source_role=role,
        owner_group=_norm(owner),
        origin_url=origin,
        source_host=host,
        origin_group=_publisher(origin_host),
        independence_basis=(basis if basis in INDEPENDENT else None),
        identity_bound=bool(bound),
    )
    # Known derivative roles cannot confer independence. Treat original family metadata
    # as exclusionary if supplied by a caller; only independently vetted provenance may
    # establish a separate reporter/measurement. Unknown origins remain unknown.
    family = obj.get("source_group") if _label(obj.get("source_group"), 200) else None
    if family:
        family = "declared:" + family.casefold()
    elif origin:
        family = "origin:" + origin
    elif owned:
        family = "issuer:" + e["domain"]
    elif verified and basis in INDEPENDENT:
        family = "owner:" + _norm(owner)
    derivative = role in {
        "syndication",
        "press_release",
        "affiliate",
        "mirror",
        "issuer",
        "newswire",
        "lead_investor",
        "transaction_counsel",
        "transaction_participant",
        "investor",
        "advisor",
    }
    if host in {"prnewswire.com", "businesswire.com", "globenewswire.com"} or obj.get("origin_role") in {
        "wire_release",
        "declared_reprint",
    }:
        derivative = True
    if origin and origin != src["url"] and not verified:
        derivative = True
    src.update(origin_family_id=family, origin_family_known=bool(family), derivative=derivative)
    return src


def _sentence_rows(src):
    # Decimal points are not sentence boundaries. Incomplete clipped fragments are not used as assertions.
    text = src["excerpt"]
    start = 0
    for m in re.finditer(r"[.!?](?=\s|$)", text):
        sentence = text[start : m.end()]
        ltrim = len(sentence) - len(sentence.lstrip())
        yield sentence.strip(), start + ltrim
        start = m.end()


def _stmt(field, value, norm, unit, basis, period):
    return dict(field=field, value=value, normalized_value=norm, unit=unit, basis=basis, period=period)


# Only textually explicit currency mappings; "$" alone may denote several currencies.
_MONEY_EVENT = rf"(?P<currency>{CURRENCY}|US\$|CA\$|AU\$|₹)\s*(?P<number>{NUMBER})(?:\s*(?P<scale>thousand|million|billion|[kmb]))?"
_MONTH_WORDS = ("January February March April May June July August September October November December").split()
_MONTH = r"(?:" + "|".join(_MONTH_WORDS) + ")"
_EVENT_DATE = rf"(?:{DATE}|{_MONTH} [0-9]{{1,2}}, (?:19|20)[0-9]{{2}}|[0-9]{{1,2}} {_MONTH} (?:19|20)[0-9]{{2}})"
_ROUND = r"(?P<round>series [a-h](?:[- ]\d+)?|seed|pre-seed)"


def _event_day(value):
    p = _period(value)
    if p:
        return p
    parts = value.replace(",", "").lower().split()
    if len(parts) != 3:
        return ""
    if parts[0].isdigit():
        parts[0], parts[1] = parts[1], parts[0]
    try:
        return date(int(parts[2]), [x.lower() for x in _MONTH_WORDS].index(parts[0]) + 1, int(parts[1])).isoformat()
    except (ValueError, OverflowError):
        return ""


def _financing(tail, asof):
    # Dates must modify the stated action, never derive them from the URL,
    # crawl timestamp, page footer or an adjoining news date.
    for verb, form, kind in [
        (
            r"(?:raised|secured)",
            rf"{_MONEY_EVENT} in (?:an? )?{_ROUND} (?:funding|financing|round|funding round|financing round)",
            "stated_financing_date",
        ),
        (r"closed", rf"(?:an? |its )?{_MONEY_EVENT} {_ROUND} (?:funding |financing )?round", "stated_financing_date"),
        (
            r"announced",
            rf"(?:an? |its )?{_MONEY_EVENT} {_ROUND} (?:funding |financing )?round",
            "announcement_date_not_closing_date",
        ),
    ]:
        m = re.fullmatch(rf"{verb} {form} on (?P<day>{_EVENT_DATE})", tail, re.I)
        if not m:
            continue
        g = m.groupdict()
        p = _event_day(g["day"])
        g["scale"] = {"k": "thousand", "m": "million", "b": "billion"}.get(_norm(g["scale"]), _norm(g["scale"]))
        n = _num(g)
        cur = {"US$": "USD", "CA$": "CAD", "AU$": "AUD", "₹": "INR"}.get(g["currency"].upper(), g["currency"].upper())
        if n is not None and p and _not_future(p, asof):
            basis = _norm(g["round"]) + " funding" + (" announcement" if kind.startswith("announcement") else "")
            return {**_stmt("funding", cur + " " + n, n, cur, basis, p), "period_kind": kind}
    return None


def _commercial(tail, asof):
    # Only complete, attributable declarative sentences; an order is not a sale in GAAP,
    # and product-line pace is a nested, non-additive scope rather than company turnover.
    tail = tail.rstrip(".!").strip()
    # Common unit written only once is safe for a two-ended interval. Do not
    # turn a range into a midpoint or borrow the total company's buyer count.
    # Both endpoints must be nonnegative USD/EUR/etc with the same explicit scale.
    rpat = rf"(?:reported|recorded) (?:(?P<seg>[a-zA-Z][a-zA-Z0-9 -]{{1,36}}) (?:product[- ]line|segment) )?(?P<measure>monthly (?:gross |net )?revenue|annualized (?:gross |net )?revenue run[- ]rate) of (?P<approx>approximately |about )?(?P<currency>{CURRENCY}) (?P<lo>{NUMBER})\s*(?:–|—|to|-)\s*(?P<hi>{NUMBER})(?: (?P<scale>thousand|million|billion))? as of (?P<day>{_EVENT_DATE})"
    rm = re.fullmatch(rpat, tail, re.I)
    if rm:
        g = rm.groupdict()
        day = _event_day(g["day"])
        seg = (g.get("seg") or "").strip()
        if (
            not day
            or not _not_future(day, asof)
            or re.search(
                r"\b(?:expected|possible|supposed|rumor|not|forecast|fictional|proposed|intended|rival|example|acquired|combined|unverified)\b",
                seg,
                re.I,
            )
        ):
            return None
        low = _num({"number": g["lo"], "scale": g["scale"]})
        high = _num({"number": g["hi"], "scale": g["scale"]})
        if low is None or high is None or Decimal(low) > Decimal(high):
            return None
        rate = "month" if "monthly" in g["measure"].lower() else "year"
        cur = g["currency"].upper()
        basis = _norm(g["measure"]) + ((": " + seg) if seg else " (company-wide)")
        return {
            **_stmt(
                "product_line_revenue" if seg else "run_rate",
                cur + " " + low + "–" + high + "/" + rate,
                low + ".." + high,
                cur + "/" + rate,
                basis,
                day,
            ),
            "value_low": low,
            "value_high": high,
            "period_kind": "stated_measurement_date_not_fiscal_revenue",
            "scope_kind": "product_line" if seg else "company",
            "segment": seg or None,
            "precision": "reported approximate range" if g["approx"] else "reported range",
            "overlap_rule": "subset_do_not_add" if seg else "not_customer_value",
        }
    scoped = [
        (
            "run_rate",
            rf"(?:reported|recorded) (?:an? )?(?P<measure>annualized (?:gross |net )?revenue run[- ]rate|annualised (?:gross |net )?revenue run[- ]rate|monthly (?:gross |net )?revenue) of (?P<approx>approximately |about )?{_MONEY_EVENT} as of (?P<day>{_EVENT_DATE})",
        ),
        (
            "product_line_revenue",
            rf"(?:reported|recorded) (?P<seg>[a-zA-Z][a-zA-Z0-9 -]{{1,42}}) (?:product[- ]line|segment) (?P<measure>monthly (?:gross |net )?revenue|annualized (?:gross |net )?revenue run[- ]rate) of (?P<approx>approximately |about )?{_MONEY_EVENT} as of (?P<day>{_EVENT_DATE})",
        ),
        (
            "buyer_contract",
            rf"received a (?P<term>12-month|one-year) (?:firm-fixed-price |fixed-price )?(?:purchase |task )?order from (?P<buyer>[A-Z][A-Za-z&. -]{{1,65}}) for {_MONEY_EVENT} on (?P<day>{_EVENT_DATE})",
        ),
    ]
    for field, pattern in scoped:
        m = re.fullmatch(pattern, tail, re.I)
        if not m:
            continue
        data = m.groupdict()
        d = _event_day(data["day"])
        if not d or not _not_future(d, asof):
            return None
        data["scale"] = {"k": "thousand", "m": "million", "b": "billion"}.get(
            _norm(data.get("scale")), _norm(data.get("scale"))
        )
        value = _num(data)
        cur = {"US$": "USD", "CA$": "CAD", "AU$": "AUD", "₹": "INR"}.get(
            data["currency"].upper(), data["currency"].upper()
        )
        if value is None:
            return None
        if field == "buyer_contract":
            buyer = data["buyer"].strip()
            if not any(x[:1].isupper() for x in buyer.split()) or any(
                x in buyer.lower().split()
                for x in (
                    "a",
                    "an",
                    "undisclosed",
                    "unidentified",
                    "unnamed",
                    "potential",
                    "possible",
                    "imaginary",
                    "example",
                )
            ):
                return None
            return {
                **_stmt(
                    field, cur + " " + value, value, cur + "/one-year order", "stated one-year order from " + buyer, d
                ),
                "period_kind": "stated_order_date_not_recognized_revenue",
                "counterparty": buyer,
                "cash_flow_scope": "face value of specific one-year order; not necessarily paid or booked fiscal revenue",
            }
        rate = "month" if "monthly" in data["measure"].lower() else "year"
        seg = data.get("seg", "").strip()
        if re.search(
            r"\b(?:forecast|expected|potential|possible|purported|rumored|rumoured|denied|retracted|example|prospective|unconfirmed|fictional|hypothetical|unverified|other company|acquired|consolidated)\b",
            seg,
            re.I,
        ):
            return None
        basis = _norm(data["measure"]) + ((": " + seg) if seg else " (company-wide)")
        return {
            **_stmt(
                field,
                ("approximately " if data.get("approx") else "") + cur + " " + value + "/" + rate,
                value,
                cur + "/" + rate,
                basis,
                d,
            ),
            "period_kind": "stated_measurement_date_not_fiscal_revenue",
            "scope_kind": "product_line" if seg else "company",
            "segment": seg or None,
            "overlap_rule": "subset_do_not_add" if seg else "not_customer_value",
            "precision": "approximate" if data.get("approx") else "as_reported",
        }
    return None


def _parse(remaining, quote, asof, src):
    commercial = None if "?" in quote else _commercial(remaining, asof)
    if commercial:
        return commercial
    # "May 1, 2025" is a date; "may raise" is a speculative assertion.
    if "?" in quote or re.search(
        BAD,
        re.sub(r"\b(?:May [0-9]{1,2}, (?:19|20)[0-9]{2}|[0-9]{1,2} May (?:19|20)[0-9]{2})\b", "calendar date", quote),
        re.I,
    ):
        return None
    tail = remaining.rstrip(".!").strip()
    financing = _financing(tail, asof)
    if financing:
        return financing

    def match(p):
        return re.fullmatch(p, tail, re.IGNORECASE)

    m = match(r"(?:was |is )?(?P<type>founded|incorporated|established) in (?P<year>(?:18|19|20)\d{2})")
    if m and m["year"] <= asof[:4]:
        basis = (
            "incorporation"
            if m["type"].lower() == "incorporated"
            else "founding"
            if m["type"].lower() == "founded"
            else "establishment"
        )
        return _stmt("established", m["year"], m["year"], "year", basis, "historical")
    m = match(
        rf"(?:had|employed|employs|has) {COUNT} (?P<type>full-time employees|employees|full-time equivalents)(?P<world> worldwide)? (?:as of|on) (?P<period>{DATE})"
    )
    if m:
        g = m.groupdict()
        n = _num(g)
        p = _period(g["period"])
        unit = _norm(g["type"])
        if n is not None and "." not in n and p and _not_future(p, asof):
            return _stmt(
                "headcount",
                n + " " + unit,
                n,
                unit,
                "worldwide employment" if g["world"] else "employment (geography unspecified)",
                p,
            )
        return None
    m = match(
        rf"(?:had|served|reported|has) {COUNT} (?P<type>monthly active users|daily active users|paying customers|registered users|registered accounts|active subscribers) (?:as of|on) (?P<period>{DATE})"
    )
    if m:
        g = m.groupdict()
        n = _num(g)
        p = _period(g["period"])
        unit = _norm(g["type"])
        return (
            _stmt("users_reach", n + " " + unit, n, unit, unit, p)
            if n is not None and "." not in n and p and _not_future(p, asof)
            else None
        )
    for pat in [
        rf"(?:reported|recorded) {MONEY} in (?P<base>(?:consolidated |standalone |net |gross |annual )?revenue) (?:for|in) (?P<period>{FDATE})",
        rf"(?:reported|recorded) (?P<base>(?:consolidated |standalone |net |gross |annual )?revenue) of {MONEY} (?:for|in) (?P<period>{FDATE})",
    ]:
        m = match(pat)
        if m:
            g = m.groupdict()
            n = _num(g)
            p = _period(g["period"])
            cur = g["currency"].upper()
            return (
                _stmt("revenue", cur + " " + n, n, cur, _norm(g["base"]), p)
                if n is not None and p and _not_future(p, asof)
                else None
            )
    m = match(
        rf"raised {MONEY} in (?P<base>series [a-h](?:[- ]\d+)?|seed|pre-seed|total|cumulative) funding (?P<time_basis>as of|on) (?P<period>{DATE})"
    )
    if m:
        g = m.groupdict()
        n = _num(g)
        p = _period(g["period"])
        cur = g["currency"].upper()
        if n is not None and p and _not_future(p, asof):
            stated_asof = g["time_basis"].lower() == "as of"
            basis = _norm(g["base"]) + " funding" + (" as of" if stated_asof else "")
            return {
                **_stmt("funding", cur + " " + n, n, cur, basis, p),
                "period_kind": "stated_as_of_not_closing_date" if stated_asof else "stated_financing_date",
            }
        return None
    m = match(
        rf"(?:charges|charged) {MONEY} (?P<denom>per (?:user |seat )?per month|per (?:user |seat )?per year|per month|per year) for (?:its |the )?(?P<tier>[a-z][\w -]{{0,30}}?) plan (?:as of|on) (?P<period>{DATE})"
    )
    if m:
        g = m.groupdict()
        n = _num(g)
        p = _period(g["period"])
        unit = g["currency"].upper() + " " + _norm(g["denom"])
        return (
            _stmt(
                "pricing",
                g["currency"].upper() + " " + n + " " + _norm(g["denom"]),
                n,
                unit,
                _norm(g["tier"]) + " plan",
                p,
            )
            if n is not None and p and _not_future(p, asof)
            else None
        )
    # Case-sensitive person names, role and observation date; do not guess "current CEO" from an address or adjacent names.
    m = re.fullmatch(
        rf"(?:'s|’s) (CEO|chief executive officer|chairperson|president) was ({NAME_TOKEN}(?: {NAME_TOKEN}){{1,4}}) as of ({DATE})",
        tail,
    )
    if m:
        p = _period(m[3])
        role = "CEO" if m[1] in ("CEO", "chief executive officer") else m[1]
        if p and _not_future(p, asof):
            return _stmt("leadership", m[2], _norm(m[2]), "person", role, p)
    m = match(
        r"(?:is (?:an? )|builds |develops |offers |provides |makes |operates |supplies |studies |transforms |designs |manufactures |helps |maintains |publishes )([\w’'() /,&-]{4,125})"
    )
    if (
        m
        and not re.search(r"\d|\b(?:best|biggest|largest|leading|first|only|unique|ceo|president)\b", tail, re.I)
        and len(tail.split()) >= 4
    ):
        return _stmt(
            "product",
            quote,
            _norm(quote.rstrip(".!")),
            "description",
            "attributed product description",
            src["retrieved_at"][:10],
        )
    return None


def _ref(src, quote, start):
    return {
        **src,
        "matched_quote": quote,
        "match_start": src["excerpt_start"] + start,
        "match_end": src["excerpt_start"] + start + len(quote),
    }


def _independent(a, b):
    if (
        a.get("derivative")
        or b.get("derivative")
        or a.get("origin_family_id")
        and a.get("origin_family_id") == b.get("origin_family_id")
    ):
        return False
    if (
        a["source_id"] == b["source_id"]
        or a["url"] == b["url"]
        or a["normalized_text_sha256"] == b["normalized_text_sha256"]
    ):
        return False
    if (
        a["owner_group"] == b["owner_group"]
        or a["origin_group"] == b["origin_group"]
        or (a["origin_url"] and a["origin_url"] == b["origin_url"])
    ):
        return False
    if a["source_role"] in {"syndication", "press_release", "affiliate", "mirror"} or b["source_role"] in {
        "syndication",
        "press_release",
        "affiliate",
        "mirror",
    }:
        return False
    if not (
        (a["source_role"] == "first_party" or a["independence_basis"])
        and (b["source_role"] == "first_party" or b["independence_basis"])
    ):
        return False
    w = lambda t: set(re.findall(r"[\w]+", t.casefold()))
    x, y = w(a["excerpt"]), w(b["excerpt"])
    return bool(x and y and len(x & y) / len(x | y) < 0.82)


def _reason(state, domain_count):
    return {
        "corroborated": "Comparable statements agree across distinct attributed origins. This corroborates the captured wording, not the entire claim beyond the sources.",
        "single_source": "Multiple sites agree but independence was not established."
        if domain_count > 1
        else "Attributed to the captured source; independent confirmation is not established.",
        "contradicted": "Captured statements disagree for the same entity, field, unit, basis and period. No value was selected.",
        "abstained": "No admissible exact passage established the requested claim.",
    }[state]


def _owned_structure(src, obj, entity, names, asof):
    """Allow a small set of *complete* first-party attributions hidden by merged headings.
    Never turn a loosely matching, clipped paragraph or page title by itself into a fact.
    Returned text is taken from exact offsets in the excerpt, not from a reconstructed sentence.
    """
    if src["source_role"] != "first_party" or not entity["domain"]:
        return []
    title = obj.get("title")
    if not _label(title, 240) or obj.get("title_source", "page") != "page":
        return []
    labels = [_norm(x) for x in re.split(r"[|\\·]|\s+[–—-]\s+", title)]
    ids = {_norm(n) for n in names}

    def title_identity(label):
        return label in ids or any(label == f"about {n}" or label == f"about us: {n}" for n in ids)

    identified_title = any(title_identity(l) for l in labels)
    body = src["excerpt"]
    path = urlsplit(src["url"]).path.casefold().rstrip("/")
    entitypat = "(?:" + "|".join(re.escape(n) for n in names) + ")"
    qualifier_text = re.sub(r"^About (?:Us|" + entitypat + r")\b\s*[:|]?", "", body, flags=re.I)
    if re.search(BAD, qualifier_text, re.I) or "?" in body:
        return []
    rows = []

    def emit(f, q, pos):
        if f and body[pos : pos + len(q)] == q:
            ref = _ref(src, q, pos)
            ref["entity_binding"] = "first_party_page_title_and_explicit_structure"
            rows.append((f, ref))

    # Institutional first person, on root/about/company pages only. Reject attributed interviews,
    # third-party quotations, clipped sentences, branded marketing superlatives and numeric predicates.
    if identified_title and path in {"", "/about", "/about-us", "/company", "/who-we-are", "/our-team", "/our-story"}:
        pat = (
            r"(?:The Team |Our Team |About Us |Who We Are )?"
            r"(?P<q>We (?:(?:build|develop|manufacture|supply|provide|operate) [^.!?]{4,140}"
            r"|work (?:across|with|on) [^.!?]{4,95} to (?:build|develop|supply|provide) [^.!?]{4,80})[.!])"
        )
        m = re.fullmatch(pat, body)
        if m and not re.search(r"\d|[“”\"]|\b(?:best|leading|largest|aim|hope|intend)\b", m["q"], re.I):
            q = m["q"]
            emit(
                _stmt(
                    "product",
                    q,
                    _norm(q.rstrip(".!")),
                    "description",
                    "attributed institutional description",
                    src["retrieved_at"][:10],
                ),
                q,
                m.start("q"),
            )
        # A complete, explicit founding clause; avoid bare navigation-year labels,
        # project launch dates, acquisitions and mentions of another entity.
        m = re.fullmatch(
            r"(?:About Us |Company history )?(?P<q>Founded in (?P<y>(?:18|19|20)\d{2}), "
            + entitypat
            + r" (?:builds|provides|develops|is an?|supplies|makes|manufactures) [^.!?]{3,100}[.!])",
            body,
            re.I,
        )
        if m and m["y"] <= asof[:4]:
            emit(_stmt("established", m["y"], m["y"], "year", "founding", "historical"), m["q"], m.start("q"))
        m = re.fullmatch(
            r"(?P<q>(?:About )?" + entitypat + r"[:|]\s*(?:Founded|founded) in (?P<y>(?:18|19|20)\d{2})[.])", body
        )
        if m and m["y"] <= asof[:4]:
            emit(_stmt("established", m["y"], m["y"], "year", "founding", "historical"), m["q"], m.start("q"))
    # Browser text sometimes repeats one responsive role card. Treat this as ONE
    # first-party label observed on the capture date, not three attestations,
    # a corporate registration, or evidence that the person is CEO.
    context_paths = {
        "about",
        "about-us",
        "team",
        "our-team",
        "leadership",
        "about/team",
        "company/team",
        "company/leadership",
    }
    context_titles = {
        "about",
        "about us",
        "our team",
        "team",
        "leadership",
        "our leadership",
        "our founders",
        "founders",
    }
    if (
        _host(src["url"]) == entity["domain"]
        and path.strip("/") in context_paths
        and any(l in context_titles or any(l == "about " + n or l == n + " leadership" for n in ids) for l in labels)
        and all(l in context_titles or title_identity(l) or any(l == n + " leadership" for n in ids) for l in labels)
    ):
        # A capture may start mid-heading. Accept the exact entity, its final word, or
        # an explicit institutional heading only; never an arbitrary visitor's name.
        heads = sorted(
            set(
                names
                + [n.split()[-1] for n in names if len(n.split()) > 1]
                + ["Leadership", "Our Team", "The Team", "Team"]
            ),
            key=len,
            reverse=True,
        )
        head = r"(?:(?:" + "|".join(re.escape(n) for n in heads) + r") )?"
        person = NAME_TOKEN + r"(?: " + NAME_TOKEN + r"){1,2}?"
        pat = (
            head + r"(?P<q>(?P<role>Founder|Co-founder) (?P<who>" + person + r") (?P=role) (?P=who) (?P=role))"
            r"(?:[.!]?| [0-9]{1,2}\+? years(?: of (?:industry|professional|operating|leadership) experience| across [\w ,&.-]{1,65})[.]?)"
        )
        m = re.fullmatch(pat, body)
        if (
            m
            and not re.search(
                r"\b(?:former|previous|advisor|guest|investor|portfolio|client|partner|customer|alumni|formerly|fictional|incorrect|not|of another|speakers?|moderator|delegate)\b",
                body,
                re.I,
            )
            and not re.search(
                r"\d|\b(?:founder|CEO|leadership|team|president|director|captain|co-founder)\b", m["who"], re.I
            )
            and len(re.findall(r"\b(?:co-)?founder\b", body, re.I)) == 3
        ):
            q = m["q"]
            emit(
                _stmt(
                    "leadership",
                    m["who"],
                    _norm(m["who"]),
                    "person",
                    "first-party " + m["role"].casefold() + " role card (non-exclusive)",
                    src["retrieved_at"][:10],
                ),
                q,
                m.start("q"),
            )
    # A structured byline names a co-founder, not every founder and not the current CEO.
    # The article must name the company in its title and contain the exact appositive.
    if identified_title and re.match(r"^/(?:blog|news|press|insights|resources)/", path):
        by = re.compile(
            r"(?:^|[.!?]\s*)(?P<q>(?P<who>"
            + NAME_TOKEN
            + r"(?: "
            + NAME_TOKEN
            + r"){1,3}), (?P<role>co-founder|founder)(?: and (?:CEO|CTO|president))?, "
            + entitypat
            + r")(?=$|[.,;:|]|\s+(?:Next|Imagine|Explore|Read|Learn|Discover|Consider|Meet|Watch)\s)"
        )
        m = by.search(body)
        if m and not re.search(
            r"\b(?:former|supposed|wrongly|mistaken|incorrect|retract|correction|rumou?r)\b", body, re.I
        ):
            q = m["q"]
            emit(
                _stmt(
                    "leadership",
                    m["who"],
                    _norm(m["who"]),
                    "person",
                    "named " + m["role"] + " (non-exclusive)",
                    "historical",
                ),
                q,
                m.start("q"),
            )
    # A named product declares its own function before "such as". The examples can be clipped;
    # never include/infer items beyond the self-contained predicate. Require exact product title.
    m = re.match(
        r"(?P<q>(?P<p>"
        + entitypat
        + r"(?: [A-Z][\w-]*){1,3}) (?P<v>converges|combines|provides|integrates|connects|offers|supports) (?P<o>[\w -]{4,65}?)) such as [^,]{3,60},",
        body,
    )
    if m and _norm(m["p"]) in labels and not re.search(r"\d", m["o"]) and len(m["o"].split()) >= 2:
        q = m["q"]
        emit(
            _stmt(
                "product", q, _norm(q), "description", "named first-party product function", src["retrieved_at"][:10]
            ),
            q,
            m.start("q"),
        )
    # A named offering heading + a complete predicate on its official product catalogue.
    # Restrict trailing detail to a nonrestrictive participial clause, never "if", "unless",
    # timing, comparisons, relative clauses or a loose fragment. Distinguish it from company-wide scope.
    if identified_title and re.match(r"^/(?:products|offerings|solutions)(?:/|$)", path):
        m = re.match(
            r"(?P<q>(?P<p>[A-Z][\w-]*(?: (?:[A-Z][\w-]*|and|for)){1,4}) (?:Offers|Provides|Supplies) (?P<o>[a-z][\w -]{5,95}?)), (?:giving|enabling|helping)\b",
            body,
        )
        if (
            m
            and len(m["o"].split()) >= 4
            and not re.search(r"\d|\b(?:competitor|partner|customer|their)\b", m["q"], re.I)
        ):
            q = m["q"]
            emit(
                _stmt(
                    "product",
                    q,
                    _norm(q),
                    "description",
                    "description in first-party product catalogue",
                    src["retrieved_at"][:10],
                ),
                q,
                m.start("q"),
            )
    # A company-owned product landing page may use a complete capability list rather than
    # a subject-verb company assertion. Identify the *page's product*, not an alleged buyer.
    # Require a semantically product-specific slug, a short self-contained capability list,
    # and at least two different concrete categories. No amounts, comparisons or named rivals.
    if (
        re.fullmatch(
            r"/(?:(?:products?|solutions?|platforms?|tools?|offerings?)/)?[a-z0-9-]*(?:gym|studio|workbench|simulator|toolkit|suite|platform)",
            path,
        )
        and not re.search(r"\b(?:versus|vs|comparisons?|competitors?|review|example|fictional)\b", title, re.I)
        and not re.search(r"\b[A-Z][A-Za-z]+[’']s\b", body)
        and re.fullmatch(r"[A-Z][^?!:;“”\"\d]{25,175}\.", body)
        and "," in body
        and not re.search(
            r"\b(?:rival|other companies|competitor|press|review|claims?|according to|sample|example|fictional|proposed|roadmap|soon|planned|imagine|budget|investors?|employees?|largest|leading|best|our competitors)\b",
            body,
            re.I,
        )
        and sum(
            bool(re.search(term, body, re.I))
            for term in (
                r"\b(?:tasks?|datasets?|data exports?)\b",
                r"\b(?:simulat(?:ion|ed|ors?)|workflows?|dashboards?)\b",
                r"\b(?:verifiers?|validation|checks?|audit logs?)\b",
            )
        )
        >= 2
        and re.search(
            r"(?:-authored|-mirroring|-backed|multi-layer|reproducible|deterministic|versioned|exportable|auditable)",
            body,
            re.I,
        )
    ):
        emit(
            _stmt(
                "product",
                body,
                _norm(body[:-1]),
                "description",
                "capabilities listed on official product page (non-exclusive)",
                src["retrieved_at"][:10],
            ),
            body,
            0,
        )
    return rows


def _dkey(entity, f):
    return (
        entity["name"],
        entity["domain"],
        f["field"],
        f["period"],
        f["unit"],
        f["basis"],
        f["normalized_value"] if f["field"] == "product" or "non-exclusive" in f["basis"] else None,
    )


def _build(entity, dkey, items):
    h = items[0][0]
    by_value = defaultdict(list)
    for item, ref in items:
        by_value[item["normalized_value"]].append((item, ref))
    alternatives = [
        {
            "value": pairs[0][0]["value"],
            "normalized_value": val,
            "source_ids": list(dict.fromkeys(ref["source_id"] for _, ref in pairs)),
        }
        for val, pairs in by_value.items()
    ]
    refs = []
    seen = set()
    for item, ref in items:
        rkey = (ref["source_id"], ref["match_start"], ref["match_end"])
        if rkey not in seen:
            refs.append(ref)
            seen.add(rkey)
    allids = list(dict.fromkeys(r["source_id"] for r in refs))
    domains = len({r["source_host"] for r in refs})
    unique_refs = list({r["source_id"]: r for r in refs}.values())
    pairs = [(a, b) for i, a in enumerate(unique_refs) for b in unique_refs[i + 1 :]]
    supported = sum(_independent(a, b) for a, b in pairs)
    repeated = sum(
        bool(
            a["url"] == b["url"]
            or a["normalized_text_sha256"] == b["normalized_text_sha256"]
            or a.get("origin_family_id")
            and a.get("origin_family_id") == b.get("origin_family_id")
        )
        for a, b in pairs
    )
    sourcevalues = defaultdict(set)
    for candidate, ref in items:
        sourcevalues[ref["source_id"]].add(candidate["normalized_value"])
    agreeing = sum(
        _independent(a, b)
        and len(sourcevalues[a["source_id"]]) == 1
        and sourcevalues[a["source_id"]] == sourcevalues[b["source_id"]]
        for a, b in pairs
    )
    assess = {
        "independently_agreeing_pairs": agreeing,
        "known_families": len({r["origin_family_id"] for r in unique_refs if r.get("origin_family_id")}),
        "unknown_records": sum(not r.get("origin_family_id") for r in unique_refs),
        "independent_pairs": supported,
        "reused_family_pairs": repeated,
        "unproven_pairs": len(pairs) - supported - repeated,
        "denominator_pairs": len(pairs),
        "basis": "Different domains, reprints, a transcript/video pair and a second link to the same statement do not independently confirm the claim.",
    }
    independent = bool(supported)
    state = "contradicted" if len(by_value) > 1 else "corroborated" if independent else "single_source"
    return {
        "id": _digest(dkey),
        "entity": entity.copy(),
        "field": h["field"],
        "period": h["period"],
        "period_kind": h.get("period_kind")
        or (
            "capture_date_not_effective_date"
            if h["field"] in {"product", "identity"} or "role card" in h["basis"]
            else "historical_event"
            if h["period"] == "historical"
            else "stated_reporting_period"
        ),
        "unit": h["unit"],
        "basis": h["basis"],
        "value": h["value"] if state != "contradicted" else None,
        "normalized_value": h["normalized_value"] if state != "contradicted" else None,
        **{
            k: h[k]
            for k in ("scope_kind", "segment", "precision", "overlap_rule", "counterparty", "cash_flow_scope")
            if k in h
        },
        **({k: h[k] for k in ("value_low", "value_high") if k in h} if state != "contradicted" else {}),
        "state": state,
        "source_ids": allids,
        "citations": refs,
        "reason": _reason(state, domains),
        "alternatives": alternatives,
        "origin_assessment": assess,
        "distinct_source_domains": domains,
        "cross_domain_agreement": domains > 1 and len(by_value) == 1,
        "independently_corroborated": state == "corroborated",
    }


def _abstain(entity, field, reason, period=None, unit=None, basis=None, key=None):
    return {
        "id": _digest(("abstention", entity, field, period, unit, basis, key)),
        "entity": entity.copy(),
        "field": field,
        "period": period,
        "unit": unit,
        "basis": basis,
        "value": None,
        "normalized_value": None,
        "state": "abstained",
        "source_ids": [],
        "citations": [],
        "reason": reason,
        "alternatives": [],
        "distinct_source_domains": 0,
        "cross_domain_agreement": False,
        "independently_corroborated": False,
    }


def _candidate_match(c, collected, entity):
    if not isinstance(c, dict):
        return _abstain(entity, "unknown", "Invalid candidate data.")
    field = ALIASES.get(_norm(c.get("field")), _norm(c.get("field")))
    if field not in FIELDS:
        return _abstain(entity, "unknown", "Unsupported claim field; no fact asserted.")
    period = _period(c.get("period"))
    if field in {"product", "identity", "leadership"} and c.get("period"):
        period = _period(c.get("period"))
    requested_unit = _norm(c.get("unit"))
    requested_basis = _norm(c.get("basis"))
    value = c.get("value")
    token = _norm(value) if type(value) in (str, int, float) else ""
    requested = c.get("source_ids", [])

    def reject(reason):
        return _abstain(
            entity, field, reason, period or None, requested_unit or None, requested_basis or None, _digest(token[:250])
        )

    if (
        not token
        or len(token) > 250
        or not period
        or not isinstance(requested, list)
        or not 1 <= len(requested) <= 32
        or not all(_label(s, 80) for s in requested)
    ):
        return reject("Candidates need an exact value, comparable period and explicit captured source IDs.")
    if c.get("entity_domain") and _host(c.get("entity_domain")) != entity["domain"]:
        return reject("Candidate identifies another legal or web entity.")
    if c.get("entity_name") and _norm(c.get("entity_name")) != _norm(entity["name"]):
        return reject("Candidate identifies a different named entity.")
    matches = []
    for row in collected:
        if (
            row["field"] != field
            or row["period"] != period
            or requested_unit
            and requested_unit != _norm(row["unit"])
            or requested_basis
            and requested_basis != _norm(row["basis"])
        ):
            continue
        for variant in row["alternatives"]:
            exact = token == _norm(variant["value"])
            if requested_unit and token == _norm(variant["normalized_value"]):
                exact = True
            if not exact or not set(requested).issubset(variant["source_ids"]):
                continue
            matches.append(row)
            break
    if len(matches) != 1:
        return reject(
            "No unambiguous, unit- and period-matched exact source statement supports the proposed value and cited sources."
        )
    return matches[0]


def verify_claims(entity, sources, *, candidates=None, as_of=None):
    """Build a JSON-safe, non-mutating verification overlay. No live network or model is used.

    Dated numeric grammar is deliberately small. An external passage must explicitly bind the
    requested entity domain beside its name, or arrive with an independently checked entity_domain
    attestation. Cross-domain agreement without independent publisher attribution stays single_source.
    """
    subject, names = _entity(entity)
    if isinstance(as_of, datetime):
        as_of = as_of.date().isoformat()
    if isinstance(as_of, date):
        as_of = as_of.isoformat()
    if as_of is None:
        as_of = datetime.now(timezone.utc).date().isoformat()
    try:
        if date.fromisoformat(as_of).isoformat() != as_of:
            raise ValueError()
    except (TypeError, ValueError):
        raise ValueError("as_of must be an ISO calendar date.") from None
    if not isinstance(sources, (list, tuple)) or len(sources) > 80:
        raise ValueError("Supply up to 80 trusted public capture receipts.")
    if candidates is not None and (not isinstance(candidates, (tuple, list)) or len(candidates) > 80):
        raise ValueError("Supply at most 80 candidate claims.")
    collisions = Counter(x.get("id") for x in sources if isinstance(x, dict) and _label(x.get("id"), 80))
    groups = defaultdict(list)
    queue = []
    observations = []
    usable = 0

    def flag(code, field, reason, ids, claim_id=None):
        if len(queue) < 240:
            queue.append(
                dict(
                    id=_digest((code, field, reason, ids, claim_id)),
                    category=code,
                    field=field,
                    reason=reason,
                    source_ids=ids,
                    claim_id=claim_id,
                )
            )

    pattern = "(?:" + "|".join(re.escape(n) for n in names) + ")" if names else "(?!)"
    alias = re.compile("^" + pattern + r"(?=\s|[’'(]|$)", re.I)
    named = re.compile(r"(?<![\w-])" + pattern + r"(?![\w-])", re.I)
    for obj in sources:
        src = _source(obj, as_of)
        if not src or collisions[src["source_id"]] != 1:
            sid = obj.get("id") if isinstance(obj, dict) else None
            flag(
                "unusable_receipt",
                None,
                "Missing, ambiguous, post-cutoff, or inconsistent provenance; source excluded.",
                [sid] if _label(sid, 80) else [],
            )
            continue
        src = _role(obj, src, subject)
        usable += 1
        observations.append(
            {
                "source_id": src["source_id"],
                "url": src["url"],
                "excerpt": src["excerpt"],
                "retrieved_at": src["retrieved_at"],
                "content_sha256": src["content_sha256"],
                "status": "attributed_passage_not_verified",
            }
        )
        if not names or not subject["domain"]:
            continue
        identity_recorded = False
        offdomain = False
        structured = _owned_structure(src, obj, subject, names, as_of)
        for sf, sr in structured:
            groups[_dkey(subject, sf)].append((sf, sr))
        if structured:
            q = structured[0][1]
            ident = _stmt(
                "identity",
                subject["name"] + " · " + subject["domain"],
                subject["domain"],
                "domain",
                "named source at supplied official domain",
                src["retrieved_at"][:10],
            )
            groups[_dkey(subject, ident)].append((ident, q))
            identity_recorded = True
        for quote, start in _sentence_rows(src):
            n = alias.match(quote)
            if not n:
                continue
            remaining = quote[n.end() :].strip()
            # Domains are only accepted as immediate parenthetical subject qualifiers,
            # never from unrelated footer links or other companies elsewhere in the excerpt.
            explicit = re.match(r"^\((?:https://)?(?:www\.)?([a-z0-9.-]+)(?:/)?\)\s*", remaining, re.I)
            if explicit and _host(explicit[1]) != subject["domain"]:
                offdomain = True
                continue
            if not src["identity_bound"] and not explicit:
                offdomain = True
                continue
            if explicit:
                remaining = remaining[explicit.end() :].strip()
            ref = _ref(src, quote, start)
            ref["identity_bound"] = True
            ref["entity_binding"] = (
                "source_domain_or_checked_provenance"
                if src["identity_bound"]
                else "explicit_name_and_domain_in_passage"
            )
            f = _parse(remaining, quote, as_of, src)
            if (
                f
                and f["field"] in {"revenue", "funding", "run_rate", "product_line_revenue", "buyer_contract"}
                and obj.get("financial_context") == "excerpt_only"
            ):
                f = None
            if (
                f
                and f["field"] in {"run_rate", "product_line_revenue", "buyer_contract"}
                and obj.get("financial_context") != "complete_sentence"
            ):
                f = None
            if f:
                groups[_dkey(subject, f)].append((f, ref))
            if not identity_recorded and src["source_role"] == "first_party" and f:
                # Identity observation is about the public source, not corporate registration.
                spec = _stmt(
                    "identity",
                    subject["name"] + " · " + subject["domain"],
                    subject["domain"],
                    "domain",
                    "named source at supplied official domain",
                    src["retrieved_at"][:10],
                )
                groups[_dkey(subject, spec)].append((spec, ref))
                identity_recorded = True
        if offdomain:
            flag(
                "unresolved_identity",
                None,
                "The passage names the subject but does not safely bind the same official domain.",
                [src["source_id"]],
            )
        elif (
            not src["identity_bound"]
            and named.search(src["excerpt"])
            and not any(ref["source_id"] == src["source_id"] for pairs in groups.values() for _, ref in pairs)
        ):
            flag(
                "unresolved_identity",
                None,
                "Name overlap alone is not sufficient to attribute this external passage.",
                [src["source_id"]],
            )
    rows = [_build(subject, k, v) for k, v in groups.items()]
    if candidates is not None:
        rows2 = []
        dedup = set()
        for c in candidates:
            r = _candidate_match(c, rows, subject)
            if r["id"] not in dedup:
                rows2.append(r)
                dedup.add(r["id"])
        rows = rows2
    else:
        covered = {c["field"] for c in rows}
        for field in FIELDS:
            if field not in covered:
                rows.append(
                    _abstain(
                        subject,
                        field,
                        "A named target and known official domain are required to resolve namesakes."
                        if not subject["domain"] or not names
                        else _reason("abstained", 0),
                    )
                )
    for row in rows:
        if row["state"] != "corroborated":
            flag(
                {"contradicted": "contradiction", "abstained": "evidence_gap", "single_source": "independent_review"}[
                    row["state"]
                ],
                row["field"],
                row["reason"],
                row["source_ids"],
                row["id"],
            )
    counts = Counter(x["state"] for x in rows)
    return {
        "schema_version": "1.0",
        "as_of": as_of,
        "entity": subject,
        "claims": rows,
        "observations": observations,
        "review_queue": queue,
        "summary": {
            "source_count": len(sources),
            "usable_sources": usable,
            "invalid_sources": len(sources) - usable,
            "claim_count": len(rows),
            "independent_claims": counts["corroborated"],
            "by_state": {state: counts[state] for state in STATES},
        },
        "limitations": LIMITATIONS.copy(),
    }
