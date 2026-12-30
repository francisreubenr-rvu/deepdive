"""Check in code that a report's facts are really on the pages it cites.

A model may only mark something as supported when it supplies a quotation. This module
confirms that the quotation is on the captured page and that the value adds nothing to it:
every number, name and content word has to be there. Anything that fails is withheld, with
the reason. The reason never repeats the unsupported value, so it cannot reach an export.

This compares text. It cannot tell whether the page itself is right, or whether a quotation
was read in the sense its author meant, so people still need to open the source.
"""

import datetime as dt
import re
import unicodedata
from decimal import Decimal
from urllib.parse import urlsplit

import gs_mapping

QUOTE_MIN, QUOTE_MAX = 8, 600
WITHHELD = "Withheld: "
URL_FIELDS = ("website", "linkedin")

# What the quotation has to talk about. A bare "12,000" on a page is not a headcount.
SUBJECT = {
    "revenue": r"revenues?|sales|turnover|arr|mrr|run[- ]rate|topline|top line",
    "funding": r"rais(?:e|es|ed|ing)|fund\w*|series|seed|invest\w*|rounds?|financ\w*|grants?|backed|capital|bootstrap\w*",
    "headcount": r"employ\w*|people|persons?|staff|team|headcount|workforce|workers?|fte|colleagues?",
    "established": r"found(?:ed|ing|er|ers)|establish\w*|incorporat\w*|since|start(?:ed|ing)?|launch\w*|began|begun|creat\w*|form(?:ed|ation)|est|born|inception|opened",
    "founder_bio": r"(?:co-?)?found\w*|ceo|chief|start(?:ed|ing)?|creat\w*|led",
    "users_reach": r"users?|customers?|clients?|members?|subscribers?|patients?|downloads?|visitors?|installs?|installations?|accounts?|merchants?|brands?|businesses|companies|people|learners?|students?|developers?|lives|organi[sz]ations?|teams|reach\w*|serv\w*",
}
ABOUT = {"users_reach": "users or customers", "founder_bio": "a founder", "established": "when it was founded"}
# Words that add no claim of their own.
GENERIC = set(
    """a an the of in on at by for from to and or with as is was were are be been has have had it its
their his her they who that which this than into about around approximately approx nearly roughly over under more
less up least between per total company firm business organization reported reports states stated says said according
page site website official year years amount value figure former formerly previously ex currently also both new""".split()
)
VAGUE = r"\b(?:dozens|hundreds|thousands|millions|billions|half|doubl(?:e|ed|ing)|tripl(?:e|ed|ing)|majority)\b"
CHALLENGED = re.compile(
    r"\b(?:rumou?r(?:s|ed)?|den(?:y|ies|ied|ial)|retract(?:ed|ion)|disput(?:e|ed|es)|alleg(?:ed|edly|ation)|"
    r"false(?:ly)?|untrue|inaccurate|incorrect(?:ly)?|hypothetical(?:ly)?|fictional|illustrative|"
    r"(?:did|does|has|have|had|was|were) not|(?:did|does|has|have|had|was|were)n't|"
    r"never (?:raised|closed|secured|employed|reached|had|been|happened)|projected|forecast(?:s|ed)?|target of|"
    r"(?:hop|aim|plann?|expect|seek|look)(?:e?s|ed|ing)? (?:to|for) (?:raise|reach|hit|hire|employ|generate|close|earn|grow))\b"
)

_CURRENCY = {
    "usd": "USD",
    "us$": "USD",
    "$": "USD",
    "eur": "EUR",
    "€": "EUR",
    "gbp": "GBP",
    "£": "GBP",
    "inr": "INR",
    "₹": "INR",
    "rs.": "INR",
    "rs": "INR",
    "jpy": "JPY",
    "¥": "JPY",
    "aud": "AUD",
    "a$": "AUD",
    "au$": "AUD",
    "cad": "CAD",
    "c$": "CAD",
    "ca$": "CAD",
    "sgd": "SGD",
    "s$": "SGD",
    "hkd": "HKD",
    "hk$": "HKD",
    "chf": "CHF",
    "cny": "CNY",
    "rmb": "CNY",
}
_CURRENCY_WORD = {"dollar": "USD", "euro": "EUR", "pound": "GBP", "rupee": "INR", "yen": "JPY"}
_SCALE = {
    "hundred": 100,
    "dozen": 12,
    "k": 10**3,
    "thousand": 10**3,
    "m": 10**6,
    "mm": 10**6,
    "mn": 10**6,
    "million": 10**6,
    "b": 10**9,
    "bn": 10**9,
    "billion": 10**9,
    "t": 10**12,
    "tn": 10**12,
    "trillion": 10**12,
    "lakh": 10**5,
    "crore": 10**7,
}
_UNITS = dict(zip("one two three four five six seven eight nine".split(), range(1, 10)))
_TEENS = dict(
    zip("ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(), range(10, 20))
)
_TENS = dict(zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), range(20, 100, 10)))
_SHORT = {
    "arr": "annual recurring revenue",
    "mrr": "monthly recurring revenue",
    "ceo": "chief executive officer",
    "cto": "chief technology officer",
}
_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_SCALE_WORDS = r"hundred|dozen|thousand|million|billion|trillion|mn|bn|tn|lakhs?|crores?"
_AMOUNT = re.compile(
    r"(?:(?<![\w$])(?P<cur>" + "|".join(re.escape(c) for c in sorted(_CURRENCY, key=len, reverse=True)) + r")\s?)?"
    r"(?<![\w.])(?<!\d,)(?P<n>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?!\d|[.,]\d)"
    r"(?:(?:\s|-)?(?P<scale>" + _SCALE_WORDS + r")\b|(?P<letter>mm|[kmbt])\b|(?:st|nd|rd|th|s)\b|(?=x\b)|(?![a-z]))\+?"
    r"(?:\s?(?P<post>%|percent\b|per cent\b|x\b|times\b|dollars?\b|euros?\b|pounds?\b|rupees?\b|yen\b|usd\b|eur\b|gbp\b|inr\b))?"
)
_MONTH_DAY = re.compile(r"\b(" + "|".join(_MONTHS) + r")[a-z]*\.?,?\s+\d|\d\s+(" + "|".join(_MONTHS) + r")[a-z]*\b")


def flat(text):
    """One comparable form: Unicode-normalized, straight quotes and dashes, single spaces, lower case."""
    text = unicodedata.normalize("NFKC", str(text or ""))
    text = re.sub(r"[\u2018\u2019\u201b\u2032]", "'", text)
    text = re.sub(r"[\u201c\u201d\u201f\u2033]", '"', text)
    text = re.sub(r"[\u2010-\u2015\u2212]", "-", text)
    return " ".join(re.sub(r"[\u200b-\u200d\u2060\ufeff\u00ad]", "", text).split()).casefold()


def _digits(text):
    """Write number words as digits so "twelve employees" and "12 employees" compare equal."""
    text = re.sub(
        r"\b(" + "|".join(_TENS) + r")[- ](" + "|".join(_UNITS) + r")\b",
        lambda m: str(_TENS[m[1]] + _UNITS[m[2]]),
        text,
    )
    text = re.sub(r"\b(?:a|one)(?=[ -](?:" + _SCALE_WORDS + r")\b)", "1", text)
    small = {**_UNITS, **_TEENS, **_TENS}
    small.pop("one")  # "one of the largest" is not a count
    return re.sub(r"\b(" + "|".join(small) + r")\b", lambda m: str(small[m[1]]), text)


def quantities(text):
    """Every number in the text as (unit, value). The unit is a currency code, "%", "x" or empty."""
    text = _digits(flat(text))
    text = re.sub(r"\b(fy|[qh](?=[1-4]\b))(?=\d)", r"\1 ", text)  # FY2025, Q3
    found = []
    for m in _AMOUNT.finditer(text):
        scale = (m["scale"] or m["letter"] or "").rstrip("s") or None
        post = m["post"] or ""
        unit = _CURRENCY.get(m["cur"] or "", "")
        if post in ("%", "percent", "per cent"):
            unit = "%"
        elif post in ("x", "times"):
            unit = "x"
        elif post and not unit:
            unit = _CURRENCY.get(post) or _CURRENCY_WORD.get(post.rstrip("s"), "")
        found.append([m.start(), m.end(), unit, Decimal(m["n"].replace(",", "")), scale])
    # "$10-15 million" and "between 10 and 15 million": both ends share the unit and the scale.
    for a, b in zip(found, found[1:]):
        if re.fullmatch(r"\s*(?:-|to|and)\s*", text[a[1] : b[0]]):
            if a[4] is None and b[4] and a[3] < 1000:
                a[4] = b[4]
            if not a[2] and b[2] == "%":
                a[2] = b[2]
            if a[2] and not b[2] and a[2] not in ("%", "x"):
                b[2] = a[2]
    out = {(unit, value * _SCALE.get(scale, 1)) for _, _, unit, value, scale in found}
    for m in _MONTH_DAY.finditer(text):  # lets "March 4, 2019" support 2019-03-04
        out.add(("", Decimal(_MONTHS.index(m[1] or m[2]) + 1)))
    # Labels that only count when they match exactly: 2.5.1, Series B.
    out |= {(m[0], Decimal(0)) for m in re.finditer(r"(?<![\w.])v?\d+(?:\.\d+){2,}|\bseries [a-k]\b", text)}
    return out


def _covered(wanted, available):
    """Numbers in wanted that available does not hold. A currency or percent sign may not be added."""
    return {
        (u, n)
        for u, n in wanted
        if not any(n == have and (u == unit or not u and unit not in ("%", "x")) for unit, have in available)
    }


def _stem(word):
    word = re.sub(r"'s$", "", word.strip(".'-&"))
    if len(word) > 4:
        if word.endswith("ies"):
            word = word[:-3] + "y"
        elif word.endswith(("ches", "shes", "sses", "xes")):
            word = word[:-2]
        elif word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        if word.endswith("ing") and len(word) > 6:
            word = word[:-3]
        elif word.endswith("ed") and len(word) > 5:
            word = word[:-2]
    return word[:-1] if len(word) > 3 and word.endswith("e") else word


def _words(text):
    """Content words of the text; numbers and their scale words are compared by quantities()."""
    text = _AMOUNT.sub(" ", _digits(flat(text)))
    for short, full in _SHORT.items():
        if re.search(r"\b(?:" + short + "|" + full + r")\b", text):
            text += " " + short + " " + full
    return {s for s in (_stem(w) for w in re.findall(r"[^\W\d_][^\W_]*(?:'[a-z]+)?", text)) if s}


def _related(statement, quote, name=""):
    """A real quotation about something else supports nothing, so the two must share a word or a figure."""
    return bool(
        (_words(statement) - _GENERIC - _words(name)) & _words(quote) or quantities(statement) & quantities(quote)
    )


_GENERIC = (
    {_stem(w) for w in GENERIC} | set(_CURRENCY_WORD) | {_stem(c) for c in _CURRENCY if c.isalpha()} | {"us", "percent"}
)


def _name(company):
    name = re.sub(
        r"[,\s]+(?:incorporated|inc|ltd|limited|llc|llp|plc|corporation|corp|pvt|private|gmbh|ag|sa|bv)\.?\s*$",
        "",
        flat(company),
    )
    return re.sub(r"[,\s]+(?:pvt|private)\.?\s*$", "", name).strip()


def _host(url):
    try:
        value = str(url or "").strip()
        return (urlsplit(value if "://" in value else "https://" + value).hostname or "").removeprefix("www.")
    except ValueError:
        return ""


def _mentions(name, text):
    return bool(name) and re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text) is not None


def about(company, domain, page):
    """Is this page about the company: its own site, or a page that names it."""
    host, own = _host(page["url"]), _host(domain)
    if own and (host == own or host.endswith("." + own)):
        return True
    return _mentions(_name(company), flat(page.get("title", "")) + " | " + flat(page["text"]))


def locate(quote, page):
    """Find a quotation on a captured page. Returns (folded quotation, the sentence around it) or None."""
    if not isinstance(quote, str):
        return None
    q = flat(quote).strip(' "\'')
    if not QUOTE_MIN <= len(q) <= QUOTE_MAX or len(q.split()) < 2:
        return None
    text = flat(page["text"])
    at = text.find(q)
    while at >= 0:
        end = at + len(q)
        inside = lambda i, j: 0 <= i and j < len(text) and text[i].isalnum() and text[j].isalnum()
        if not inside(at - 1, at) and not inside(end - 1, end):
            # Read the whole sentence, so a quotation cut short cannot change the figure or drop a denial.
            left = max((m.end() for m in re.finditer(r"[.!?]\s", text[max(0, at - 160) : at])), default=None)
            start = max(0, at - 160) + left if left is not None else max(0, at - 160)
            right = re.search(r"[.!?](?:\s|$)", text[max(at, end - 1) : end + 160])
            stop = max(at, end - 1) + right.start() if right else min(len(text), end + 160)
            return q, text[start : max(stop, end)]
        at = text.find(q, at + 1)
    return None


def _match(quote, pages):
    for page in pages:
        hit = locate(quote, page)
        if hit:
            return page, hit[0], hit[1]
    return None


def _named_runs(text):
    """Words in runs such as "Jane Doe" or "Index Ventures". The first word of a sentence may be ordinary."""
    for sentence in _sentences(text):
        for m in re.finditer(r"[A-Z][\w'’&.-]*(?:\s+[A-Z][\w'’&.-]*)+", sentence):
            tokens = m[0].split()
            yield from tokens[1:] if m.start() == 0 else tokens


def _sentences(text):
    return [s for line in str(text).split("\n") for s in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", line)]


def _unsupported(text, amounts, words, page_text=""):
    """Why a passage goes beyond its evidence, or None. Checks figures and proper names only."""
    if _covered(quantities(text), amounts) or any(v not in page_text for v in re.findall(VAGUE, flat(text))):
        return "it states a figure that the cited evidence does not."
    for token in _named_runs(text):
        for stem in _words(token) - _GENERIC:
            if len(stem) > 1 and stem not in words:
                return "it states a name that the cited evidence does not."
    return None


class _Evidence:
    """Figures and words available on a set of captured pages."""

    def __init__(self, pages, also=""):
        text = " \n ".join([p.get("title", "") + " . " + p["text"] for p in pages] + [str(also)])
        self.text, self.words = flat(text), _words(text)
        # A figure the page itself denies or only hopes for is not evidence for that figure.
        self.amounts = set().union(
            *(quantities(x) for x in re.split(r"(?<=[.!?])\s", self.text) if not CHALLENGED.search(x))
        )

    def why(self, text, names=()):
        extra = set().union(*(_words(n) for n in names)) if names else set()
        return _unsupported(text, self.amounts, self.words | extra, self.text)

    def prune(self, text, names=()):
        """Drop the sentences that state a figure or a name the evidence does not hold."""
        if not isinstance(text, str):
            return text, 0
        kept, dropped = [], 0
        for line in text.split("\n"):
            keep = []
            for sentence in _sentences(line):
                if sentence.strip() and self.why(sentence, names):
                    dropped += 1
                else:
                    keep.append(sentence)
            kept.append(" ".join(keep))
        return "\n".join(kept).strip(), dropped


def check_quote(quote, pages, subject=None):
    """The shared first step. Returns (reason, None) or (None, (page, quotation, sentence))."""
    if not isinstance(quote, str) or not quote.strip():
        return "no quotation was supplied.", None
    hit = _match(quote, pages)
    if not hit:
        return "the quotation is not on the cited page.", None
    if CHALLENGED.search(hit[2]):
        return "the page denies, disputes or only anticipates it.", None
    if subject and not re.search(r"(?<!\w)(?:" + SUBJECT[subject] + r")(?!\w)", hit[1]):
        return "the quotation does not describe " + ABOUT.get(subject, subject) + ".", None
    return None, hit


def check_fact(field, fact, company, domain, pages, others=()):
    """Why a verified or estimated company fact must be withheld, or None. pages are opened and cited."""
    relevant = [p for p in pages if about(company, domain, p)]
    if not relevant:
        return "no opened page that it cites names " + str(company) + "."
    value = str(fact.get("value") or "")
    subject = {_stem(w) for w in re.findall(r"\w+", flat(value)) if re.fullmatch(SUBJECT.get(field, ""), w)}
    if (
        not value.strip()
        or field in SUBJECT
        and not quantities(value)
        and not _words(value) - _GENERIC - _words(company) - subject
    ):
        return "no value was given."
    if field in URL_FIELDS:
        return _check_link(field, value, relevant)
    why, hit = check_quote(fact.get("quote"), relevant, field)
    if why:
        return why
    page, quote, sentence = hit
    mine = _name(company)
    if not _mentions(mine, quote) and any(_mentions(_name(o), quote) for o in others if _name(o) != mine):
        return "the quotation is about another company."
    if fact.get("state") == "estimated":
        inputs = quantities(quote) & quantities(sentence)
        stated = quantities(str(fact.get("method") or "") + " " + value)
        return (
            None
            if inputs and any(not _covered({i}, stated) for i in inputs)
            else "the estimate does not use a figure from its quotation."
        )
    amounts = quantities(quote) & quantities(sentence)
    if _covered(quantities(value), amounts):
        return "it states a figure that is not in the quotation."
    # The value has to reuse the page's own words, so "users" cannot become "paying customers".
    allowed = _words(quote) | _GENERIC | _words(company)
    if field == "headcount":
        allowed |= _words("employees staff people team workforce headcount")
    return "it states a name or detail that is not in the quotation." if _words(value) - allowed else None


def _check_link(field, value, pages):
    """A website is proved by opening it, a profile address by seeing it. No quotation needed."""
    host = _host(value)
    if not host or " " in value.strip():
        return "it is not a web address."
    if field == "linkedin" and host != "linkedin.com" and not host.endswith(".linkedin.com"):
        return "it is not a LinkedIn address."
    parts = urlsplit(value if "://" in value else "https://" + value)
    path = parts.path.rstrip("/").casefold()
    for page in pages:
        seen = urlsplit(page["url"])
        if _host(page["url"]) == host and (field == "website" or seen.path.rstrip("/").casefold() == path):
            return None
        if path and host + path in flat(page["text"]):
            return None
    return "that address was not opened or seen on an opened page."


def _period(row, key, pages, as_of):
    """A period is a claim too: its years must be on the page, or be the report's own date."""
    if isinstance(row.get(key), str) and _covered(quantities(row[key]), _Evidence(pages, as_of).amounts):
        return False
    return True


def _note(gaps, count, one, many):
    if count:
        gaps.append(one if count == 1 else str(count) + many)


def check_competitor(doc, packet, as_of):
    """Withhold unsupported statements from a competitor report. Returns the gaps to disclose."""
    gaps = []
    pages = lambda ids: [packet[i] for i in dict.fromkeys(ids or []) if isinstance(i, str) and i in packet]
    opened = lambda ids: [p for p in pages(ids) if p["access"] == "observed"]
    target = doc.get("target", {})

    # A peer that no search result or page mentions does not go in the report.
    peers, invented = [], []
    for peer in doc.get("peers", []):
        known = any(about(peer.get("name"), peer.get("official_domain"), p) for p in packet.values())
        (peers if known else invented).append(peer)
    if invented:
        doc["peers"] = peers
        handoff = doc.get("lead_magnet_pipeline", {}).get("handoff", {})
        gone = {p.get("name") for p in invented}
        handoff["peers"] = [p for p in handoff.get("peers", []) if p.get("name") not in gone]
        _note(
            gaps,
            len(invented),
            "1 proposed competitor was removed because no collected source names it.",
            " proposed competitors were removed because no collected source names them.",
        )

    companies = [target] + peers
    names = [c.get("name", "") for c in companies]
    withheld = pruned = 0
    for c in companies:
        cited = list(c.get("evidence_ids", []))
        for field, fact in c.get("facts", {}).items():
            fact.pop("check", None)  # only this module may record a check
            cited += fact.get("evidence_ids", [])
            if fact.get("state") not in ("verified", "estimated"):
                continue
            found = opened(fact.get("evidence_ids"))
            why = (
                check_fact(field, fact, c.get("name"), c.get("official_domain"), found, names)
                if field in SUBJECT or field in URL_FIELDS
                else "this field is not one DeepDive can check."
            )
            if why and field == "website":
                # The writer may cite another page here. Any opened page of that site proves the address.
                for i in packet:
                    page = opened([i])
                    if page and not check_fact(field, fact, c.get("name"), c.get("official_domain"), page, names):
                        fact["evidence_ids"], why = [i], None
                        cited.append(i)
                        break
            if why:
                c["facts"][field] = {"state": "unknown", "value": None, "reason": WITHHELD + why, "evidence_ids": []}
                withheld += 1
                continue
            fact["check"] = "address" if field in URL_FIELDS else "quotation"
            if not _period(fact, "period", found, as_of):
                fact["period"] = "Period not stated by the source"
        if isinstance(c.get("commercial_observations"), list):
            cited += [i for r in c["commercial_observations"] for i in r.get("source_ids", [])]
            kept = [
                r for r in c["commercial_observations"] if _commercial(r, c, opened(r.get("source_ids")), names, as_of)
            ]
            withheld += len(c["commercial_observations"]) - len(kept)
            ids = {r.get("id") for r in kept}
            for r in kept:
                if r.get("parent_observation_id") not in ids:
                    r.pop("parent_observation_id", None)
            c["commercial_observations"] = kept
        for term in c.get("positioning_terms", []):
            if (
                term.get("type") == "observed"
                and _words(term.get("term")) - _Evidence(opened(term.get("evidence_ids"))).words
            ):
                term["type"] = "normalized"  # the product's own label for wording that is an inference
        evidence = _Evidence(pages(cited), as_of)
        c["overview"], n = evidence.prune(c.get("overview"), names)
        c["overview"] = c["overview"] or "No overview statement could be matched to a collected source."
        pruned += n
        for key in ("social_posts", "actual_videos"):
            if isinstance(c.get(key), list):
                c[key] = [x for x in c[key] if _publication(x, _Evidence(opened(x.get("evidence_ids"))), names)]
    if isinstance(doc.get("scope"), dict):
        everything = _Evidence(packet.values(), as_of)
        doc["scope"]["offer"], n = everything.prune(doc["scope"].get("offer"), names)
        doc["scope"]["offer"] = doc["scope"]["offer"] or "Not established from the collected sources."
        pruned += n
    for k in doc.get("keywords", []):
        volume = k.get("search_volume")
        if isinstance(volume, dict) and _covered(
            quantities(volume.get("value")), _Evidence(opened(volume.get("evidence_ids"))).amounts
        ):
            k["search_volume"] = "unknown"
    _note(
        gaps,
        withheld,
        "1 claim was withheld because its cited page does not support it.",
        " claims were withheld because their cited pages do not support them.",
    )
    _note(
        gaps,
        pruned,
        "1 overview sentence was removed because it stated a figure or name that its sources do not hold.",
        " overview sentences were removed because they stated figures or names that their sources do not hold.",
    )
    return gaps


_UNIT = re.compile(r"(?:USD|EUR|CAD|AUD|GBP|INR|JPY)(?:/(?:month|year))?|labs|data_partners|environments|days|other")


def past_date(text, as_of):
    """Whether text is a real YYYY, YYYY-MM or YYYY-MM-DD that has ended by the report's date."""
    if not isinstance(text, str) or not re.fullmatch(r"\d{4}(?:-\d\d(?:-\d\d)?)?", text):
        return False
    try:
        dt.date.fromisoformat(text + "-01-01"[len(text) - 4 :])
    except ValueError:
        return False
    return text <= as_of if len(text) == 10 else text < as_of[: len(text)]


def _optional_details(row, as_of):
    """Drop optional details in a form the report does not accept. The statement and its quotation stay as they are."""
    for key in ("measure_at", "statement_at", "recorded_at"):
        if row.get(key) is not None and not past_date(row[key], as_of):
            row.pop(key)
    if "date_source_ids" in row:
        dates = row["date_source_ids"]
        dates = [i for i in dates if isinstance(i, str) and i] if isinstance(dates, list) else []
        row["date_source_ids"] = list(dict.fromkeys(dates))[:20]
        if not dates:
            row.pop("date_source_ids")
    period = row.get("period")
    if "period" in row and (
        not isinstance(period, str)
        or not period.strip()
        or re.fullmatch(r"\d{4}(?:-\d\d(?:-\d\d)?)?", period)
        and not past_date(period, as_of)
    ):
        row.pop("period")
    if "measurement_version" in row and not _UNIT.fullmatch(str(row.get("unit"))):
        for key in ("measurement_version", "scope_kind", "period_kind", "amount_low", "amount_high"):
            row.pop(key, None)
    if "unit" in row and not (isinstance(row["unit"], str) and row["unit"].strip()):
        row.pop("unit")
    # The writer may give an amount only in words. When a checked statement holds one amount, the charts can use it.
    if str(row.get("unit")).startswith("USD") and not {"amount_low", "amount_high", "measurement_version"} & set(row):
        text = str(row.get("text"))
        valued = _VALUED.findall(text)
        # "$750 million at a $20 billion valuation" is one amount raised and one valuation.
        if row.get("field") in ("funding", "valuation") and len(valued) == 1:
            text = valued[0] if row["field"] == "valuation" else text.replace(valued[0], "")
        found = gs_mapping.amounts(text)
        if len(found) == 1:
            row["amount_low"], row["amount_high"] = found[0]


_VALUED = re.compile(r"\bat an? [^.;,]{2,24}? valuation\b", re.I)
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_WRITTEN_DATE = re.compile(
    rf"\b(?:\d{{1,2}} {_MONTH}(?:,? \d{{4}})?|{_MONTH} (?:\d{{1,2}}(?:,? \d{{4}})?|\d{{4}}))\b", re.I
)


def _commercial(row, company, pages, names, as_of):
    relevant = [p for p in pages if about(company.get("name"), company.get("official_domain"), p)]
    why, hit = check_quote(row.get("quote"), relevant)
    if why:
        return False
    page, quote, sentence = hit
    mine = _name(company.get("name"))
    if not _mentions(mine, quote) and any(_mentions(_name(n), quote) for n in names if _name(n) != mine):
        return False
    held = quantities(quote) & quantities(sentence) | quantities(as_of)
    if _covered(quantities(row.get("text")), held):
        # Often only the day it was said is missing from the quotation. The source's own words then stand alone.
        if _covered(quantities(_WRITTEN_DATE.sub(" ", str(row.get("text")))), held):
            return False
        row["text"] = f"Reported about {company.get('name')}: \u201c{row['quote'].strip()}\u201d"
    if _Evidence(relevant, as_of).why(row.get("text", ""), names):
        return False
    for key in ("period", "measure_at", "statement_at", "recorded_at"):
        if not _period(row, key, relevant, as_of):
            row.pop(key)
            if key == "measure_at":
                row.pop("parent_observation_id", None)
    _optional_details(row, as_of)
    return True


def _publication(item, evidence, names):
    """A post or video keeps its place when its title and day are on the page it links."""
    title = item.get("title")
    if title is not None and flat(title) not in evidence.text:
        return False
    day = re.fullmatch(r"\d{4}-\d\d-(\d\d)", str(item.get("published_on") or ""))
    if day and ("", Decimal(day[1])) not in evidence.amounts:
        return False
    return not evidence.why(str(item.get("hook") or ""), names)


_ROW_TEXT = ("counterevidence", "version", "alternative", "condition", "procedure", "metric")


def check_specialist(kind, doc, packet, as_of, context=None):
    """Withhold unsupported rows from a specialist report. Returns the gaps to disclose."""
    claims = {c.get("id"): c for c in (context or {}).get("claims", [])}
    opened = lambda ids: [
        packet[i] for i in dict.fromkeys(ids or []) if i in packet and packet[i]["access"] == "observed"
    ]
    withheld = pruned = 0
    for section in doc.get("sections", []):
        rows = []
        for row in section.get("rows", []):
            pages = opened(row.get("source_ids"))
            claim = claims.get(row.get("claim_id"), {})
            if section.get("id") == "sizing" and row.get("state") == "estimated":
                why = _sizing(row, opened)
                if not why:
                    own = " ".join(str(v) for x in [row, *row.get("inputs", [])] for v in (x.get("low"), x.get("high")))
                    row["detail"], n = _Evidence(pages, own + " " + as_of).prune(row.get("detail"))
                    row["detail"] = row["detail"] or "See the inputs below."
                    pruned += n
            elif row.get("state") == "observed":
                why = _observed(row, pages, claim, as_of)
            elif row.get("state") == "estimated":
                why, _ = check_quote(row.get("quote"), pages)
            else:
                why = None
            if why:
                withheld += 1
                if section.get("id") == "observed_assets":
                    continue  # an asset that cannot be matched is not listed at all
                _withhold(section.get("id"), row, why)
            rows.append(row)
        section["rows"] = rows
    used = {i for s in doc.get("sections", []) for r in s["rows"] for i in r.get("source_ids", [])}
    doc["sources"] = [s for s in doc.get("sources", []) if s.get("id") in used]
    surviving = " ".join(
        str(r.get(k))
        for s in doc.get("sections", [])
        for r in s["rows"]
        if r.get("state") != "unknown"
        for k in ("label", "detail", "low", "high", "entity_checked")
    )
    doc["summary"], n = _Evidence(
        opened(packet), " ".join([surviving, as_of, *(str(c) for c in claims.values())])
    ).prune(doc.get("summary"))
    doc["summary"] = doc["summary"] or "No summary statement could be matched to a collected source."
    gaps = []
    _note(
        gaps,
        withheld,
        "1 finding was withheld because its cited page does not support it.",
        " findings were withheld because their cited pages do not support them.",
    )
    _note(
        gaps,
        pruned + n,
        "1 sentence was removed because it stated a figure or name that the sources do not hold.",
        " sentences were removed because they stated figures or names that the sources do not hold.",
    )
    return gaps


def _observed(row, pages, claim, as_of):
    why, hit = check_quote(row.get("quote"), pages)
    if why and not (why.startswith("the page denies") and row.get("verdict") in ("contradicted", "mixed")):
        return why
    page, quote, sentence = hit or _match(row["quote"], pages)
    amounts = quantities(quote) & quantities(sentence) | quantities(as_of)
    statement = str(claim.get("statement") or claim.get("value") or "")
    if row.get("verdict") in ("contradicted", "mixed"):
        amounts = amounts | quantities(statement)  # it has to restate the figure it disagrees with
    elif row.get("verdict") == "supported" and _covered(quantities(statement), amounts):
        return "the claim's figure is not in the quotation."
    entity = str(claim.get("entity") or "")
    if row.get("verdict") == "supported" and statement and not _related(statement, quote, entity):
        return "the quotation does not address the claim."
    if not _related(str(row.get("label")) + " " + str(row.get("detail")), quote, entity):
        return "the quotation does not address the finding."
    disputed = row.get("verdict") in ("contradicted", "mixed")
    evidence = _Evidence(pages, entity + " " + (statement if disputed else ""))
    if row.get("verdict") == "supported" and evidence.why(statement):
        return evidence.why(statement)
    for text in (row.get("label"), row.get("detail")):
        why = _unsupported(str(text or ""), amounts, evidence.words, evidence.text)
        if why:
            return why
    for key in _ROW_TEXT:
        why = isinstance(row.get(key), str) and evidence.why(row[key])
        if why:
            return why
    return None


def _sizing(row, opened):
    """Each multiplied input is presented as sourced, so its two bounds must be on a cited page."""
    for x in row.get("inputs", []):
        amounts = {n for _, n in _Evidence(opened(x.get("source_ids"))).amounts}
        for key in ("low", "high"):
            v = x.get(key)
            if type(v) not in (int, float):
                return "an input has no figure."
            n = Decimal(str(v))
            if n not in amounts and not (0 < n < 1 and n * 100 in amounts):  # 5% may be entered as 0.05
                return "an input is not on its cited page."
    return None


def _withhold(section, row, why):
    if quantities(row.get("label")):
        row["label"] = "Withheld finding"
    row.update(state="unknown", detail=WITHHELD + why)
    row.pop("quote", None)
    if section == "claim_checks":
        row.update(verdict="inconclusive", counterevidence="Not established from the cited pages.")
    if section == "architecture":
        row.update(basis="unknown", version="Not established")
    if section == "sizing":
        row.update(low=None, high=None, inputs=[])
