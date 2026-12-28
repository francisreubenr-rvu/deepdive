"""Local, bounded research of public pages on user-approved HTTPS hosts.

One plan never uses credentials, a general search provider, an LLM or a browser.
Seeds are user designations, not proof of legal identity. Follow only actual HTML
links from policy-eligible public pages. A retrieved quotation is not a finding.
"""

from collections import deque
from contextlib import closing, suppress
from html.parser import HTMLParser
import hashlib
import http.client
import json
import re
import socket
import threading
import time
from urllib.parse import unquote, urljoin, urlsplit

import monitoring as net
import retrieval
import snapshots

MAX_PAGES, MAX_REQUESTS, MAX_BYTES, MAX_SECONDS = 4, 8, 2097152, 28
MAX_LEADS = 18
_DIRECTORS = threading.BoundedSemaphore(2)
_RESTRICTED = set(
    """accounts account login signin logout signout checkout cart billing unsubscribe admin dashboard
oauth authorize token session private password download downloads upload delete remove edit purchase payment
payments register signup invite internal api graphql redirect connect disconnect webhook callback wp-admin""".split()
)
_EXTENSION = re.compile(
    r"\.(?:zip|gz|tar|dmg|pkg|exe|msi|deb|pdf|docx?|xlsx?|pptx?|csv|xml|json|png|jpe?g|webp|svg|ico|css|js|mp[34]|mov|avi|woff2?)$",
    re.I,
)
_SECTIONS = {
    "identity": set(
        "about mission overview company organization history founded foundation team leadership founder founders".split()
    ),
    "product": set(
        "product products solutions service services platform features technology applications docs capabilities".split()
    ),
    "customers": set(
        "customers customer audience buyer buyers enterprise business industry industries use cases case studies testimonials".split()
    ),
    "traction": set(
        "revenue funding round series seed investment investors traction users growth results financial annual report".split()
    ),
    "commercial": set("price prices pricing plans compare fees offers subscriptions subscription cost".split()),
    "evidence": set(
        "research reports news newsroom press story resource resources blog studies impact science evidence publications".split()
    ),
}
_NOISE = set(
    "find identify describe review explain evidence proof current available public official website information question primary source page sources latest with company research publish publishes establish based assess target what when where which this that does true main core confirm look specific check summarise summarize about relevant".split()
)


class DiscoveryError(ValueError):
    pass


class _Stop(DiscoveryError):
    pass


def _opaque(path):
    # Long plain-English article slugs are public navigation, not opaque tokens.
    # Reject unbroken tokens (including UUID-like random path IDs), secret prefixes
    # and long encoded components. Query parameters remain forbidden independently.
    if re.search(r"(?i)(?:^|[/_-])(?:sk[-_]|gh[pousr]_|github_pat_|bearer[-_]|api[-_]?key[-_])", path):
        return True
    for part in path.split("/"):
        if not re.search(r"[A-Za-z0-9_-]{42,}", part):
            continue
        # A numeric newsroom article ID plus ordinary HTML extension is not a token.
        # Apply the *same* editorial-word test to the stem, not to arbitrary suffixes.
        stem = part[:-5] if re.fullmatch(r"[a-z0-9-]+-[0-9]{5,14}\.html", part) else part
        pieces = stem.split("-")
        editorial = (
            part == part.lower()
            and 3 <= len(pieces) <= 45
            and all(re.fullmatch(r"[a-z0-9]{1,24}", w) for w in pieces)
            and sum(1 for w in pieces if len(w) >= 2 and w.isalpha() and re.search("[aeiouy]", w)) >= 3
            and sum(c.isalpha() for c in part) / len(part) > 0.60
        )
        if not editorial:
            return True
    return False


def _url(raw):
    value = retrieval._strict_url(raw)
    path = unquote(urlsplit(value).path)
    # Never run URLs that resemble account actions/downloads even if they appear in public HTML.
    if (
        len(path) > 1000
        or "%" in path
        or any(ord(c) < 32 or c in "\\?" for c in path)
        or any(s in {".", ".."} for s in path.split("/"))
        or set(re.findall(r"[a-z0-9]+", path.lower())) & _RESTRICTED
        or _EXTENSION.search(path)
        or _opaque(path)
    ):
        raise DiscoveryError("Restricted or unsupported public page path.")
    return value


def _words(s):
    return set(re.findall(r"[^\W_]+", s.casefold()))


def _norm(ws):
    return {w[:-1] if len(w) > 4 and w.endswith("s") else w for w in ws}


def _public_label(value, maxchars):
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= maxchars
        or not value.strip()
        or any(ord(c) < 32 for c in value)
    ):
        raise DiscoveryError("Supply a short public company name and research question.")
    if re.search(
        r"(?i)(https?://|[^\s@]+@[^\s@]+\.[a-z]{2,}|\b(?:sk[-_]|gh[pousr]_|github_pat_|bearer\s+)|[A-Za-z0-9_=-]{40,})",
        value,
    ):
        raise DiscoveryError("Provide public names and topics only; put URLs in approved sources.")
    return " ".join(value.split())


def _int(value, cap):
    if type(value) is not int or not 1 <= value <= cap:
        raise DiscoveryError(f"Budget must be a whole number from 1 to {cap}.")
    return value


def make_discovery_plan(
    target,
    question,
    approved_urls,
    *,
    max_pages=MAX_PAGES,
    max_requests=MAX_REQUESTS,
    max_bytes=MAX_BYTES,
    timeout_seconds=MAX_SECONDS,
):
    target = _public_label(target, 100)
    question = _public_label(question, 500)
    if not isinstance(approved_urls, (tuple, list)) or not 1 <= len(approved_urls) <= 4:
        raise DiscoveryError("Approve between one and four specific public HTTPS seed pages.")
    urls = list(dict.fromkeys(_url(u) for u in approved_urls))
    hosts = sorted({urlsplit(u).hostname for u in urls})
    terms = _norm(_words(question))
    sections = [k for k, v in _SECTIONS.items() if terms & _norm(v)] or ["identity", "product"]
    budget = dict(
        max_pages=_int(max_pages, 4),
        max_requests=_int(max_requests, 8),
        max_bytes=_int(max_bytes, MAX_BYTES),
        timeout_seconds=_int(timeout_seconds, MAX_SECONDS),
    )
    plan = {
        "version": 1,
        "target": target,
        "question": question,
        "approved_urls": urls,
        "allowed_hosts": hosts,
        "budget": budget,
        "steps": [
            {"action": "read_selected_public_seeds", "urls": urls},
            {"action": "rank_observed_links_on_approved_hosts", "objectives": sections},
            {"action": "retain_bounded_exact_excerpts_or_abstain"},
        ],
        "objectives": sections,
        "consent_scope": "Read public seed pages and follow observed links on these exact hosts only. No credentials, paid search or model calls.",
    }
    plan["plan_id"] = hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return plan


def _validated(plan):
    if not isinstance(plan, dict):
        raise DiscoveryError("Invalid discovery plan.")
    try:
        fresh = make_discovery_plan(plan["target"], plan["question"], plan["approved_urls"], **plan["budget"])
    except (KeyError, TypeError, ValueError):
        raise DiscoveryError("Invalid discovery plan inputs.") from None
    if fresh != plan:
        raise DiscoveryError("The plan or approved scope changed; review it again.")
    return fresh


def _read(url, limit, deadline, mark_status, add_bytes, cancel):
    """Single direct request to a vetted numeric destination; zero redirects/proxy/cookies/keys."""
    host = urlsplit(_url(url)).hostname
    p = urlsplit(url)
    records = net._resolve(host, deadline)
    records.sort(key=lambda r: r[0] != socket.AF_INET)
    if cancel.is_set():
        raise _Stop("Cancelled.")
    with closing(net._PinnedHTTPS(host, records[0], deadline)) as conn:
        conn.connect()
        sock = conn.sock
        finished = threading.Event()

        def watch():
            while not finished.wait(min(0.1, max(0.001, deadline - time.monotonic()))):
                if cancel.is_set() or time.monotonic() >= deadline:
                    with suppress(OSError):
                        sock.shutdown(socket.SHUT_RDWR)
                    return

        stopper = threading.Thread(target=watch, daemon=True)
        stopper.start()
        try:
            if cancel.is_set() or time.monotonic() >= deadline:
                raise _Stop("Cancelled or network deadline reached.")
            conn.request(
                "GET",
                p.path or "/",
                headers={
                    "User-Agent": net.BOT + "/1.0",
                    "Accept": "text/html,text/plain,application/xhtml+xml",
                    "Accept-Encoding": "identity",
                    "Connection": "close",
                },
            )
            with conn.getresponse() as response:
                status, h = response.status, response.headers
                mark_status(status)
                if status != 200:
                    return status, h, b""
                if h.get("Content-Encoding", "identity").lower() != "identity" or h.get_content_type() not in {
                    "text/plain",
                    "text/html",
                    "application/xhtml+xml",
                }:
                    raise DiscoveryError("Unsupported content type or encoding.")
                n = h.get("Content-Length")
                if n is not None and (not n.isdecimal() or len(n) > 12 or int(n) > limit):
                    raise DiscoveryError("Public response exceeds remaining body-byte budget.")
                body = bytearray()
                # No extra byte is fetched past the cap, even for chunked/unknown lengths.
                while len(body) < limit:
                    if cancel.is_set():
                        raise _Stop("Cancelled.")
                    if time.monotonic() >= deadline:
                        raise _Stop("Network deadline reached.")
                    chunk = response.read1(min(16384, limit - len(body)))
                    if not chunk:
                        break
                    add_bytes(len(chunk))
                    body.extend(chunk)
                if (n is not None and int(n) != len(body)) or (n is None and len(body) == limit):
                    raise DiscoveryError("Truncated or unbounded public response; not used.")
                return status, h, bytes(body)
        finally:
            finished.set()


class _Anchors(HTMLParser):
    """Read only ordinary visible anchor labels, never URLs in scripts/forms or hidden nodes."""

    hidden_tags = {
        "head",
        "script",
        "style",
        "noscript",
        "template",
        "svg",
        "iframe",
        "canvas",
        "form",
        "textarea",
        "select",
        "button",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags = net.OpenTags()
        self.current = None
        self.items = []
        self.base = None
        self.nofollow = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "base" and self.base is None:
            self.base = a.get("href")
        if tag == "meta" and (a.get("name") or "").casefold() in {"robots", net.BOT.casefold(), "googlebot", "bingbot"}:
            if set(re.findall(r"[a-z]+", (a.get("content") or "").lower())) & {"nofollow", "none"}:
                self.nofollow = True
        self.tags.open(tag, tag in self.hidden_tags or "data-nosnippet" in a or net.hides(a))
        if self.tags.hiding:
            return
        if tag == "a":
            self.current = None
            if (
                len(self.items) < 400
                and "download" not in a
                and not set((a.get("rel") or "").lower().split()) & {"nofollow", "ugc", "sponsored"}
            ):
                self.current = [a.get("href"), [], (a.get("aria-label") or "")[:180]]

    def handle_data(self, s):
        if self.current is not None and not self.tags.hiding and len(self.current[1]) < 12:
            self.current[1].append(s[:180])

    def handle_endtag(self, tag):
        hidden = self.tags.hiding
        self.tags.close(tag)
        if hidden:
            return
        if tag == "a" and self.current is not None:
            href, parts, alt = self.current
            if isinstance(href, str) and len(href) <= 1200:
                self.items.append((href, retrieval._human(" ".join(parts) or alt, 140)))
            self.current = None


# First sentence from a structured director section outranks an appended broad
# research question. For a standalone compound brief, a history/team/product page
# may answer a different clause than the homepage.
_CLAUSE = re.compile(r"\s+(?:and|or)\s+(?=(?:who|when|what|how|where|which|why)\b)|[?;]+\s*", re.I)
_ROUTE = {
    "origin": {"about", "story", "history", "origin", "milestone", "company", "founding", "timeline", "background"},
    "leader": {"about", "founder", "people", "team", "leadership", "management", "company", "executive", "board"},
    "product": {
        "about",
        "platform",
        "product",
        "solution",
        "service",
        "overview",
        "application",
        "capability",
        "technology",
        "features",
    },
    "price": {"price", "pricing", "plan", "fees", "commercial", "marketplace"},
    "funding": {
        "investor",
        "funding",
        "investment",
        "financing",
        "news",
        "press",
        "release",
        "round",
        "raises",
        "raised",
        "partnership",
    },
    "revenue": {
        "account",
        "revenue",
        "result",
        "statement",
        "annual",
        "financial",
        "quarterly",
        "filing",
        "earnings",
        "report",
        "turnover",
    },
    "reach": {"customer", "user", "impact", "result", "report", "metric", "enterprise", "customer"},
    "pace": {"run", "rate", "annualized", "annualised", "monthly", "arr", "interview", "update", "gross", "revenue"},
    "segment": {"segment", "product", "vertical", "division", "results", "breakdown", "revenue"},
    "order": {"contract", "order", "award", "procurement", "buyer", "supplier", "signed", "tender", "commitment"},
    "headcount": {"team", "workforce", "employee", "people", "about", "report"},
    "identity": {"about", "company", "overview", "mission", "profile", "legal", "corporate"},
}


def _intent(q):
    q = q.casefold()
    if re.search(
        r"\b(?:who (?:co[- ]?)?founded|founders?|co[- ]?founders?|leadership|named leader|chief executive|ceo)\b", q
    ):
        return "leader"
    if re.search(r"\b(?:founded|founding|incorporat\w*|established|origins?|history|beg[ai]n|started)\b", q):
        return "origin"
    # Prefer the field actually requested, not a comparison mentioned after "not".
    main = re.split(r"(?:[,;]|\s+)(?:not|excluding|rather than|do not|instead of|as opposed to)\b", q, maxsplit=1)[0]
    if re.search(r"\b(?:product[- ]line|segment|vertical|division)\b.{0,35}\b(?:revenue|sales|pace)\b", main):
        return "segment"
    if re.search(r"\b(?:run[- ]rate|annualized|annualised|arr|monthly revenue)\b", main):
        return "pace"
    if re.search(
        r"\b(?:buyer[- ]side|signed (?:buyer |purchase )?(?:order|contract)|task order|contract(?:ual)? value|procurement|contract award)\b",
        main,
    ):
        return "order"
    if re.search(r"\b(?:revenue|turnover|earnings|sales)\b", main):
        return "revenue"
    if re.search(r"\b(?:funding|series [a-z]|rais(?:e|ed)|financ(?:ing|ial)|invest(?:or|ment)s?)\b", main):
        return "funding"
    if re.search(r"\b(?:prices?|pricing|fees?|charge|costs?)\b", q):
        return "price"
    if re.search(r"\b(?:headcount|workforce|employees?|team size)\b", q):
        return "headcount"
    if re.search(r"\b(?:user count|users|subscribers|reach|are counted|customer count)\b", q):
        return "reach"
    if re.search(r"\b(?:named organization|legal name|identity|official domain)\b", q):
        return "identity"
    return "product"


def _clauses(q):
    if re.match(r"^(?:Identify|Find|Look for|Check|Verify|Establish|Determine|Count)\b", q, re.I) and re.search(
        r"\.\s+\S", q
    ):
        return [(q.split(". ", 1)[0], True)]
    bits = [v.strip(" ?.!,") for v in _CLAUSE.split(q) if v.strip(" ?.!,")]
    return [(v, False) for v in bits[:4]] or [(q, False)]


def _focus(q, url="", title=""):
    clauses = _clauses(q)
    if len(clauses) == 1:
        return _intent(clauses[0][0]), clauses[0][0]
    pathwords = _norm(_words(unquote(urlsplit(url).path)))
    titlewords = _norm(_words(title))
    best = None
    for i, (cl, _) in enumerate(clauses):
        kind = _intent(cl)
        vocab = _ROUTE[kind]
        score = len(vocab & pathwords) * 5 + len(vocab & titlewords) * 2
        # An About page is shared territory. If a specific origins or leadership
        # clause is present, prefer it there rather than repeating the home pitch.
        if kind in ("origin", "leader") and pathwords & {
            "about",
            "story",
            "histor",
            "history",
            "company",
            "team",
            "leadership",
        }:
            score += 4
        rank = (score, -i)
        if best is None or rank > best[0]:
            best = (rank, kind, cl)
    return best[1], best[2]


_CUES = {
    "origin": r"\b(?:co[- ]founded|founded|founding|incorporated|established|started|began|launched|first released|first commit|created)\b",
    "leader": r"\b(?:co[- ]?founders?|founders?|founded by|chief executive officer|ceo|formed by|started by)\b",
    "product": r"\b(?:builds?|provides?|offer(?:s|ing)?|allows?|enables?|helps?|providing|helping|platform|software|tools?|administration|schedules?|develops?|delivers?|powers?|trains?|supports?|training|applications?|environments?|simulation|verifiers?|workflows?|capabilities)\b",
    "pace": r"\b(?:annualized|annualised|run[- ]rate|monthly revenue|gross monthly|revenue pace)\b",
    "segment": r"\b(?:product[- ]line|segment|vertical|division|line of business)\b",
    "order": r"\b(?:task order|contract award|procurement|awarded|buyer[- ]side|contracted|signed|purchase order)\b",
    "price": r"\b(?:fee|fees|price|pricing|commission|subscription|free|charged|costs?)\b|[$€£₹]|\d\s*%",
    "funding": r"\b(?:raised|raises|closed|secured|financing|funding|investment|seed|series [a-z])\b",
    "revenue": r"\b(?:revenue|turnover|net sales)\b",
    "headcount": r"\b(?:employees?|workforce|staff|people|team members)\b",
    "reach": r"\b(?:users?|subscribers?|customers?|members?|clients?)\b",
    "identity": r"\b(?:company|organization|corporation|incorporated|registered|known as|legal|headquartered|provider|foundation|software)\b",
}
_CUES = {k: re.compile(v, re.I) for k, v in _CUES.items()}
_YEAR = re.compile(r"\b(?:18|19|20)\d{2}\b")
_AMOUNT = re.compile(r"[$€£₹]|\b\d[\d,.]*\s*(?:percent|thousand|million|billion|crore|lakh)\b|\d\s*%", re.I)
_PERSON = re.compile(r"\b[A-Z][\w’'-]+\s+(?:[A-Z][\w’'-]+\s+)?[A-Z][\w’'-]+\b")
_EMPLOY = re.compile(
    r"(?:^|[\s/_.-])(?:jobs?|careers?|hiring|open[\s_-]+roles?|vacancies|recruitment)(?:[\s/_.-]|$)", re.I
)


class _Blocks(snapshots._Readable):
    # Structural paragraphs preserve actual sentence beginnings even when an earlier
    # HTML heading or sidebar ran into them in the normalized whole-page text.
    tags = {"p", "blockquote", "dd", "figcaption", "td", "li", "h1", "h2", "h3"}

    def __init__(self):
        super().__init__()
        self.open = []
        self.items = []
        self.anchor = 0
        self.linkchars = 0

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if self.hidden:
            return
        if tag == "a":
            self.anchor += 1
        if tag in self.tags and len(self.open) < 12:
            self.open.append((tag, len(self.parts), self.linkchars))

    def handle_data(self, text):
        super().handle_data(text)
        if not self.hidden and self.anchor:
            self.linkchars += len(text)

    def handle_endtag(self, tag):
        if not self.hidden:
            if tag == "a":
                self.anchor = max(0, self.anchor - 1)
            if self.open and self.open[-1][0] == tag:
                _, i, link = self.open.pop()
                if len(self.items) < 700 and len(self.parts) - i < 1400:
                    val = " ".join("".join(self.parts[i:]).split())
                    if 10 <= len(val) <= 3400 and self.linkchars - link < len(val) * 0.64:
                        self.items.append((tag, val))
        super().handle_endtag(tag)


class _OriginCues(HTMLParser):
    # These cues may merge repeated work or mark derivative evidence. They can never
    # authenticate authorship/ownership or grant page-fetch permission.
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.canon = []
        self.media = []
        self.links = []
        self.active = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if (
            tag == "link"
            and "canonical" in (a.get("rel") or "").lower().split()
            and a.get("href")
            and len(self.canon) < 6
        ):
            self.canon.append(a["href"])
        if tag in ("iframe", "video") and a.get("src") and len(self.media) < 6:
            self.media.append(a["src"])
        if tag == "a" and a.get("href"):
            self.active = [a["href"], ""]

    def handle_data(self, data):
        if self.active:
            self.active[1] = (self.active[1] + data)[:140]

    def handle_endtag(self, t):
        if t == "a" and self.active:
            if len(self.links) < 6 and re.search(
                r"view (?:the )?original (?:content|(?:press |news )?release|article)|read (?:the )?original (?:press release|news release)|originally published (?:on|at)",
                self.active[1],
                re.I,
            ):
                self.links.append(self.active[0])
            self.active = None


def _origin_cues(final_url, title, headers, raw):
    meta = {}
    host = (urlsplit(final_url).hostname or "").removeprefix("www.")
    if host in {"prnewswire.com", "businesswire.com", "globenewswire.com"}:
        meta["origin_role"] = "wire_release"
    if headers.get_content_type() not in {"text/html", "application/xhtml+xml"}:
        return meta
    x = _OriginCues()
    try:
        x.feed(raw.decode(headers.get_content_charset() or "utf-8", "strict"))
        x.close()
    except (UnicodeError, ValueError):
        return meta
    for alternatives in (x.links, x.canon):
        vals = set()
        for v in alternatives[:6]:
            try:
                u = _url(urljoin(final_url, v))
                if urlsplit(u).path not in ("", "/") and u != final_url:
                    vals.add(u)
            except ValueError:
                continue
        if len(vals) == 1:
            meta["origin_url"] = vals.pop()
            meta["origin_role"] = "declared_reprint" if alternatives is x.links else "declared_canonical"
            break
    if re.search(r"\b(?:transcript|podcast|interview|episode)\b", title or "", re.I):
        vids = set()
        for v in x.media[:6]:
            parsed = urlsplit(urljoin(final_url, v))
            if (
                parsed.hostname in ("www.youtube.com", "youtube.com", "www.youtube-nocookie.com")
                and parsed.scheme == "https"
            ):
                m = re.fullmatch(r"/embed/([a-zA-Z0-9_-]{11})/?", parsed.path)
                if m:
                    vids.add(m[1])
        if len(vids) == 1:
            meta["source_group"] = "youtube:" + vids.pop()
            meta["origin_role"] = "publisher_interview_video_family"
    return meta


def _section_quote(page, plan, headers, raw, source):
    intent, focus = _focus(plan["question"], page.final_url, page.title)
    # The canonical parser remains the only authority on visibility, restrictions,
    # content hashes, quote limits and exact offsets.
    cap = page.excerpt_limit_words
    width = page.excerpt_limit_chars
    specific = _norm(
        _words(focus)
        - _words(plan["target"])
        - _NOISE
        - retrieval._FRAME
        - {"does", "provide", "offer", "build", "does", "plans", "named", "only", "public", "explicitly", "attributed"}
    )
    target = _norm(_words(plan["target"]))
    cue = _CUES[intent]
    pool = {}

    def add(txt, tag, starts, ends):
        if txt and len(txt) <= width and len(txt.split()) <= cap:
            old = pool.get(txt)
            if old is None or (starts + ends) > (old[1] + old[2]):
                pool[txt] = (tag, starts, ends)

    add(source["excerpt"], "fallback", False, False)
    blocks = []
    if headers.get_content_type() in {"text/html", "application/xhtml+xml"}:
        b = _Blocks()
        b.feed(raw.decode(headers.get_content_charset() or "utf-8", "strict"))
        b.close()
        blocks = b.items
    # Also search normalized text for direct factual verbs when sites put all prose in divs.
    blocks += [
        ("flat", page.text[max(0, m.start() - 135) : min(len(page.text), m.end() + 195)])
        for _, m in zip(range(48), cue.finditer(page.text))
    ]
    whole_sentences = set()
    for tag, block in blocks:
        # Don't let a startup/corporate menu fragment win by simply listing nouns.
        if not cue.search(block) and not _norm(_words(block)) & specific:
            continue
        for match in list(re.finditer(r".+?(?:[.!?](?=\s|$)|$)", block, re.S))[:30]:
            sentence = match.group().strip()
            if tag != "flat" and sentence.endswith((".", "!", "?")):
                whole_sentences.add(sentence)
            words = sentence.split()
            if len(words) < 3:
                continue
            starts = {0}
            for j, w in enumerate(words):
                tok = retrieval._token(w)
                if cue.search(w) or tok in specific:
                    starts.update(max(0, j - off) for off in (0, 2, 4, 8, 12))
                if j and words[j - 1].endswith((",", ";", ":")):
                    starts.add(j)
            for i in sorted(starts):
                length = 0
                j = i
                while j < len(words) and j - i < cap and length + len(words[j]) + bool(j > i) <= width:
                    length += len(words[j]) + bool(j > i)
                    j += 1
                if j - i < 3:
                    continue
                val = " ".join(words[i:j]).strip(" ,;:")
                add(
                    val,
                    tag,
                    i == 0 and tag != "flat",
                    j == len(words) and (tag != "flat" or val.endswith((".", "!", "?"))),
                )
                if len(pool) >= 1800:
                    break
            if len(pool) >= 1800:
                break
        if len(pool) >= 1800:
            break
    best = None
    for text, (tag, starts, ends) in pool.items():
        words = _norm(_words(text))
        has = bool(cue.search(text))
        targeted = len(specific & words)
        # Content with no relevant predicate is context, even if it repeats many
        # question words. Do not derive a year from an article publication date.
        score = 14 * has + min(targeted, 4) * 3 + min(2, len(words & target)) * 1.2
        if intent == "origin" and has and _YEAR.search(text):
            score += 16
        if intent == "leader" and has and _PERSON.search(text):
            score += 14
        if (
            intent in ("price", "funding", "revenue", "pace", "segment", "order", "reach", "headcount")
            and has
            and (_AMOUNT.search(text) or re.search(r"\b\d[\d,]*(?:\.\d+)?\b", text))
        ):
            score += 12
        # A financially specific answer needs the right subject, predicate, units
        # and time, not a paragraph on valuations full of monetary figures.
        if intent in {"funding", "revenue", "pace", "segment", "order"}:
            if has:
                who = re.search(r"(?<![\w-])" + re.escape(plan["target"]) + r"(?![\w-])", text, re.I)
                if who:
                    score += 12 if who.start() == 0 else 6
                if _AMOUNT.search(text) or re.search(r"\b(?:USD|GBP|INR|EUR|CAD|AUD)\s+[0-9]", text):
                    score += 6
                if _YEAR.search(text):
                    score += 10
                if (
                    intent == "funding"
                    and re.search(r"\b(?:raised|closed|secured)\b", text, re.I)
                    and re.search(r"\b(?:funding|financing|round|seed|series [a-z])\b", text, re.I)
                ):
                    score += 14
                if intent == "revenue" and re.search(
                    r"\b(?:FY\s*\d{2,4}|fiscal year|financial year|calendar year|year ended)\b", text, re.I
                ):
                    score += 18
                if intent == "pace" and re.search(r"\b(?:monthly|annualized|annualised|run[- ]rate)\b", text, re.I):
                    score += 14
                if intent == "segment" and re.search(
                    r"\b(?:product[- ]line|segment|vertical)\b.{0,70}\b(?:revenue|sales)\b", text, re.I
                ):
                    score += 17
                if intent == "order" and re.search(
                    r"\b(?:task order|purchase order|awarded|contracted|signed)\b", text, re.I
                ):
                    score += 13
                if intent == "order" and re.search(r"\b(?:up to|ceiling|option|framework maximum)\b", text, re.I):
                    score -= 18
                if intent == "revenue" and re.search(
                    r"\b(?:annualized|annualised|run[- ]rate|ARR|valuation|forecast|projection|estimate|GMV)\b",
                    text,
                    re.I,
                ):
                    score -= 32
                if tag not in {"flat", "fallback"} and starts and ends:
                    score += 12
        if intent == "product":
            # Prefer the research-specific capabilities over unrelated implementation details.
            capability_terms = {
                "environment",
                "simulation",
                "verifier",
                "workflow",
                "capability",
                "task",
                "application",
                "evaluation",
            }
            score += min(18, 6 * len(words & specific & capability_terms))
            if len(words & capability_terms) >= 2:
                score += 5
            if has and re.match(
                re.escape(plan["target"]) + r"\s+(?:provides|develops|supplies|offers|builds|is an?)\b", text, re.I
            ):
                score += 13
            if re.search(
                r"\b(?:we|our|it|platform|software|tool)\b.{0,28}\b(?:provide|offer|help|support|build|enable|allow|deliver|connect|automat)\w*\b",
                text,
                re.I,
            ):
                score += 6
            if re.search(
                r"\b(?:is|are)\s+(?:an?\s+|the\s+)?[^.!?]{0,32}\b(?:platform|tool|service|software|company|language|solution|provider|product)\b",
                text,
                re.I,
            ):
                score += 6
        score += 5 * (tag in {"p", "blockquote", "dd", "td"}) + 3 * starts + 2 * ends
        score -= min(
            14,
            4
            * len(
                words
                & {
                    "login",
                    "signup",
                    "cookie",
                    "vacancy",
                    "newsletter",
                    "sitemap",
                    "menu",
                    "careers",
                    "jobs",
                    "navigation",
                }
            ),
        )
        if re.match(r"^(?:and|or|but|of|to|which|when|by)\b", text, re.I):
            score -= 4
        if len(text.split()) < 6:
            score -= 5
        if tag == "flat" and not text[:1].isupper():
            score -= 4
        if tag == "fallback":
            score += 0.25
        key = (score, -len(text), text)
        if best is None or key > best[0]:
            # A partial token at the edge of a flat match must never become a quote.
            pos = page.text.find(text)
            if pos < 0 or pos > 0 and page.text[pos - 1].isalnum() and text[0].isalnum():
                continue
            last = pos + len(text)
            if last < len(page.text) and page.text[last].isalnum() and text[-1].isalnum():
                continue
            best = (key, text)
    if best is not None:
        quote, first, last = snapshots.select_excerpt(page, best[1])
        source.update(excerpt=quote, excerpt_start=first, excerpt_end=last)
    # A window cut out of a long sentence can turn a condition or allegation into
    # an apparent direct statement. Preserve the text for review, not as financial proof.
    text = source["excerpt"]
    pos = source["excerpt_start"]
    boundary = pos == 0 or page.text[:pos].rstrip().endswith((".", "!", "?"))
    complete = text.endswith((".", "!")) and (boundary or text in whole_sentences and page.text.count(text) == 1)
    # A standalone quoted sentence can be introduced as a rumor, denial, or
    # correction. Its grammar does not establish that the publisher asserts it.
    # Never let a flat/fallback rendering of a blockquote restore its eligibility.
    if (
        intent in {"funding", "revenue", "pace", "segment", "order"}
        or _CUES["funding"].search(text)
        or _CUES["revenue"].search(text)
    ):
        quoted = any(tag == "blockquote" and text in block for tag, block in blocks)
        nearby = page.text[max(0, pos - 245) : min(len(page.text), pos + len(text) + 245)]
        challenged = bool(
            re.search(
                r"\b(?:rumou?rs?|false|den(?:y|ies|ied|ial)|retract(?:ed|ion)?|disput(?:e|ed|es)|correct(?:ion|ed)|alleg(?:ed|ation)|illustrative|hypothetical|fictional|simulated|demonstration only|example only|for demonstration|for illustration|never happened|not (?:raised|closed|secured|completed|true|accurate)|did not (?:raise|close|secure|complete)|never (?:raised|closed|secured))\b",
                nearby,
                re.I,
            )
        )
        if quoted or challenged:
            complete = False
    source.update(section_intent=intent, financial_context="complete_sentence" if complete else "excerpt_only")
    return source


def _leads(plan, url, headers, body):
    if headers.get_content_type() not in {"text/html", "application/xhtml+xml"}:
        return []
    if re.search(r"\b(?:nofollow|none)\b", ",".join(headers.get_all("X-Robots-Tag", [])), re.I):
        return []
    html = body.decode(headers.get_content_charset() or "utf-8", "strict")
    a = _Anchors()
    a.feed(html)
    a.close()
    if a.nofollow:
        return []
    base = url
    if a.base:
        try:
            base = _url(urljoin(url, a.base))
        except ValueError:
            return []
        if urlsplit(base).hostname != urlsplit(url).hostname:
            return []
    main, focus = _focus(plan["question"])
    terms = _norm(_words(focus) - _words(plan["target"]) - _NOISE - retrieval._FRAME)
    hiring = bool(_EMPLOY.search(focus))
    focus_route = _ROUTE[main]
    other_route = set().union(*(_ROUTE[_intent(c)] for c, _ in _clauses(plan["question"])))
    related = _norm(set().union(*(_SECTIONS[k] for k in plan["objectives"])))
    out = {}
    for href, title in a.items:
        if not href or href.startswith("#") or not title:
            continue
        try:
            dest = _url(urljoin(base, href))
        except ValueError:
            continue
        host = urlsplit(dest).hostname
        if host not in plan["allowed_hosts"] or dest == url:
            continue
        words = _norm(_words(title + " " + unquote(urlsplit(dest).path)))
        if words & {"legal", "privacy", "cookie", "term", "policy", "sitemap"} and not terms & words:
            continue
        if _EMPLOY.search(dest + " " + title) and not hiring:
            continue
        pathparts = urlsplit(dest).path.strip("/").split("/")
        routewords = _norm(_words(" ".join(pathparts)))
        score = (
            6 * len(words & terms)
            + 4 * len(words & focus_route)
            + 3 * len(routewords & focus_route)
            + 2 * len(words & other_route)
            + len(words & related)
        )
        if len(pathparts) <= 2 and routewords & other_route:
            score += 5
        if (
            words & {"press", "news", "webinar", "event", "blog", "award"}
            and main not in {"funding", "revenue", "reach"}
            and not words & terms
        ):
            score -= 7
        if (
            main == "product"
            and len(pathparts) <= 2
            and routewords & {"product", "platform", "solution", "overview", "about"}
        ):
            score += 4
        if score <= 0:
            continue
        item = {"url": dest, "title": title, "source_url": url, "score": score, "status": "observed_link_not_evidence"}
        if dest not in out or out[dest]["score"] < score:
            out[dest] = item
    return sorted(out.values(), key=lambda i: (-i["score"], i["url"]))[:MAX_LEADS]


def _supported(plan, excerpt):
    query = _norm(_words(plan["question"]) - _words(plan["target"]) - _NOISE - retrieval._FRAME)
    words = _norm(_words(excerpt))
    matches = sorted(words & query)
    if not query and _words(plan["target"]) & words:
        matches = sorted(_words(plan["target"]) & words)
    return matches


def run_discovery(plan, *, consent=False, cancel_event=None):
    if consent is not True:
        raise DiscoveryError("Approve this exact public-host research plan before running.")
    plan = _validated(plan)
    if not _DIRECTORS.acquire(blocking=False):
        raise DiscoveryError("Two public research passes are active.")
    try:
        return _run(plan, cancel_event or threading.Event())
    finally:
        _DIRECTORS.release()


def _run(plan, cancel):
    start = time.monotonic()
    budget = plan["budget"]
    deadline = start + budget["timeout_seconds"]
    out = {
        "plan_id": plan["plan_id"],
        "target": plan["target"],
        "question": plan["question"],
        "sources": [],
        "requests": [],
        "leads": [],
        "failures": [],
        "abstentions": [],
        "budget": dict(budget),
        "state": "abstained",
        "usage": {"requests": 0, "bytes": 0, "pages": 0, "model_calls": 0, "paid_calls": 0, "wall_ms": 0},
    }
    u = out["usage"]
    cache = {}
    acquired = set()
    queue = deque(plan["approved_urls"])
    ledger = {}
    hashes = set()
    finals = set()

    def check():
        if cancel.is_set():
            raise _Stop("Cancelled.")
        if time.monotonic() >= deadline:
            raise _Stop("Network deadline reached.")

    def take(url, kind):
        check()
        if urlsplit(url).hostname not in plan["allowed_hosts"]:
            raise DiscoveryError("Unapproved host; not contacted.")
        if u["requests"] >= budget["max_requests"]:
            raise _Stop("Request budget reached.")
        room = budget["max_bytes"] - u["bytes"]
        if room <= 0:
            raise _Stop("Body-byte budget reached.")
        row = {
            "kind": kind,
            "url": url,
            "status": None,
            "bytes": 0,
            "outcome": "attempted",
            "at": retrieval._utc(time.time()),
        }
        out["requests"].append(row)
        u["requests"] += 1

        def add(n):
            u["bytes"] += n
            row["bytes"] += n

        try:
            code, h, raw = _read(
                url,
                min(room, net.ROBOTS_LIMIT if kind == "robots" else net.BODY_LIMIT),
                deadline,
                lambda x: row.update(status=x),
                add,
                cancel,
            )
            row.update(status=code, outcome="received")
            check()
            return code, h, raw
        except (ValueError, OSError, http.client.HTTPException) as e:
            row["outcome"] = "failed"
            row["error"] = str(e) if isinstance(e, (DiscoveryError, net.MonitorError)) else "Public request failed."
            raise

    while queue and u["pages"] < budget["max_pages"]:
        seed = queue.popleft()
        if seed in acquired or seed in finals:
            continue
        acquired.add(seed)
        url = seed
        redirects = set()
        u["pages"] += 1
        try:
            check()
            for _ in range(4):
                if url in redirects:
                    raise DiscoveryError("Redirect loop.")
                redirects.add(url)
                p = urlsplit(url)
                if p.hostname not in plan["allowed_hosts"]:
                    raise DiscoveryError("Redirect to an unapproved host; not contacted.")
                if p.hostname not in cache:
                    code, h, raw = take("https://" + p.netloc + "/robots.txt", "robots")
                    if code == 200 and h.get_content_type() == "text/plain":
                        cache[p.hostname] = raw
                    elif code in (404, 410):
                        cache[p.hostname] = b""
                    else:
                        raise DiscoveryError("Could not confirm public robots policy.")
                if not net._robots_allows(cache[p.hostname], p.path):
                    raise DiscoveryError("Publisher disallows this path.")
                code, h, raw = take(url, "page")
                if code in (301, 302, 303, 307, 308):
                    loc = h.get("Location")
                    if not loc:
                        raise DiscoveryError("Invalid public redirect.")
                    url = _url(urljoin(url, loc))
                    continue
                if code != 200:
                    raise DiscoveryError("Public page unavailable (HTTP %d)." % code)
                page = snapshots._capture_response(seed, url, h, raw)
                check()
                source = retrieval._source(page, plan["question"], len(out["sources"]) + 1)
                source = _section_quote(page, plan, h, raw, source)
                source.update(_origin_cues(page.final_url, page.title, h, raw))
                source.update(
                    id="D" + hashlib.sha256((url + "\n" + source["content_sha256"]).encode()).hexdigest()[:16],
                    method="public HTTPS / visible excerpt",
                    matched_terms=_supported(plan, source["excerpt"]),
                )
                source["relevance"] = "keyword_overlap" if source["matched_terms"] else "context_only"
                if url in finals or page.normalized_text_sha256 in hashes:
                    raise DiscoveryError("Duplicate public text; no second evidence source.")
                finals.add(url)
                hashes.add(page.normalized_text_sha256)
                out["sources"].append(source)
                for link in _leads(plan, url, h, raw):
                    if link["url"] not in ledger or link["score"] > ledger[link["url"]]["score"]:
                        ledger[link["url"]] = link
                break
            else:
                raise DiscoveryError("Too many redirects; no evidence.")
        except _Stop as e:
            out["failures"].append({"url": seed, "error": str(e)})
            out["abstentions"].append(str(e))
            break
        except (ValueError, OSError, http.client.HTTPException, RecursionError) as e:
            message = (
                str(e)
                if isinstance(e, (DiscoveryError, net.MonitorError, snapshots.SnapshotError))
                else "Public page failed; no evidence inferred."
            )
            out["failures"].append({"url": seed, "error": message})
        # Preserve all explicitly selected seeds first, then the most relevant anchor globally.
        pending = [x for x in plan["approved_urls"] if x not in acquired and x not in finals]
        ranked = sorted(ledger.values(), key=lambda i: (-i["score"], i["url"]))
        queue = deque(
            dict.fromkeys(pending + [i["url"] for i in ranked if i["url"] not in acquired and i["url"] not in finals])
        )
    out["leads"] = [
        i
        for i in sorted(ledger.values(), key=lambda i: (-i["score"], i["url"]))
        if i["url"] not in acquired and i["url"] not in finals
    ][:MAX_LEADS]
    if cancel.is_set():
        out["state"] = "cancelled"
    elif out["sources"]:
        out["state"] = (
            "partial" if out["failures"] or not any(s["matched_terms"] for s in out["sources"]) else "completed"
        )
        if not any(s["matched_terms"] for s in out["sources"]):
            out["abstentions"].append(
                "The retained excerpts do not directly match the question. Treat them as context, not an answer."
            )
    else:
        out["abstentions"].append("No eligible public quotation was retrieved.")
    if queue and u["pages"] >= budget["max_pages"]:
        out["abstentions"].append("Page budget reached; unvisited links are leads only.")
    u["wall_ms"] = round((time.monotonic() - start) * 1000)
    return out
