"""Explicit public leads -> user-selected pages -> exact, one-shot evidence preview.

Directory/search results are leads, never evidence. Fetch only the page URLs a
person selects; don't crawl. The optional Brave index is separate from DeepSeek
and may charge per query. Only a later, explicitly approved synthesis can use
DeepSeek. Expiring local receipts hold bounded quotations, not downloaded pages.
"""

import contextlib
import hashlib
import hmac
import http.client
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import threading
import time
import unicodedata
from datetime import datetime, timezone
from urllib.parse import unquote, urlencode, urlsplit
import uuid

import monitoring
import providers
from snapshots import SnapshotError

MAX_URLS, MAX_RESULTS, TTL, MAX_RECEIPTS = 4, 5, 15 * 60, 64
SEARCH_ENDPOINTS = {
    "github": ("api.github.com", "/search/repositories"),
    "brave": ("api.search.brave.com", "/res/v1/web/search"),
    "tavily": ("api.tavily.com", "/search"),
}
SEARCH_LIMITS = {"github": (5, 30), "brave": (2, 10), "tavily": (2, 10)}
SEARCH_BYTES = 256 * 1024
KEY_NAME = "BRAVE_SEARCH_API_KEY"
TAVILY_KEY_NAME = "TAVILY_API_KEY"
PROCESS_SLOTS = threading.BoundedSemaphore(2)


class RetrievalError(ValueError):
    pass


def _valid_search_key(value):
    return isinstance(value, str) and bool(re.fullmatch(r'[\x21-\x7e]{1,512}', value))


def discovery_options():
    return [
        {
            "id": "github",
            "name": "GitHub public repositories",
            "scope": "software projects only, not a general web index",
            "available": True,
            "paid": False,
            "max_results": MAX_RESULTS,
            "limit_per_day": 30,
            "documentation": "https://docs.github.com/en/rest/search/search#search-repositories",
        },
        {
            "id": "brave",
            "name": "Brave Web Search",
            "scope": "general web; separate search subscription",
            "available": _valid_search_key(os.environ.get(KEY_NAME)),
            "paid": True,
            "max_results": MAX_RESULTS,
            "limit_per_day": 10,
            "documentation": "https://api-dashboard.search.brave.com/documentation/services/web-search",
        },
        {
            "id": "tavily",
            "name": "Tavily Search",
            "scope": "general web; one basic search credit per request",
            "available": _valid_search_key(os.environ.get(TAVILY_KEY_NAME)),
            "paid": True,
            "max_results": MAX_RESULTS,
            "limit_per_day": 10,
            "documentation": "https://docs.tavily.com/documentation/api-reference/endpoint/search",
        },
    ]


def _utc(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _human(value, limit):
    if not isinstance(value, str):
        return ""
    return " ".join("".join(c if not unicodedata.category(c).startswith("C") else " " for c in value).split())[:limit]


def _query(value, optional=False):
    if optional and value == "":
        return ""
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 140
        or _human(value, 141) != value.strip()
        or not value.strip()
    ):
        raise RetrievalError("Enter a short public topic or company name (up to 140 characters).")
    if re.search(
        r"(?i)(?:https?://|\b[^\s@]+@[^\s@]+\.[a-z]{2,}|\b(?:sk[-_]|tvly[-_]|gh[pousr]_|github_pat_|bearer\s+|api[_-]?key\s*[:=])|[A-Za-z0-9_=-]{40,})",
        value,
    ):
        raise RetrievalError("Use public search terms only. Do not enter addresses, links, credentials or identifiers.")
    return value.strip()


def _strict_url(value):
    if not isinstance(value, str) or "?" in value or "#" in value:
        raise RetrievalError("Use a public HTTPS page without query, fragment, or credentials.")
    try:
        return monitoring._url(value)
    except monitoring.MonitorError as e:
        raise RetrievalError(str(e)) from None


def _api(provider, query, *, normalize=None):
    """Fixed documented index endpoints. No agent, cookies, fallback or redirects."""
    host, path = SEARCH_ENDPOINTS[provider]
    extra = {}
    method = "GET"
    body = None
    if provider == "tavily":
        token = os.environ.get(TAVILY_KEY_NAME)
        if not _valid_search_key(token):
            raise RetrievalError("Tavily key is missing or invalid. No search was run.")
        extra = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
        method = "POST"
        params = {}
        body = json.dumps(
            {
                "query": query,
                "search_depth": "basic",
                "max_results": MAX_RESULTS,
                "topic": "general",
                "auto_parameters": False,
                "include_answer": False,
                "include_raw_content": False,
                "include_images": False,
                "include_usage": True,
            }
        ).encode("utf-8")
    elif provider == "github":
        params = {"q": query, "per_page": str(MAX_RESULTS)}
    else:
        token = os.environ.get(KEY_NAME)
        if not _valid_search_key(token):
            raise RetrievalError("Brave Search key is missing or invalid. No search or synthesis was run.")
        extra["X-Subscription-Token"] = token
        params = {"q": query, "count": str(MAX_RESULTS), "text_decorations": "false", "safesearch": "moderate"}
    suffix = path + ("?" + urlencode(params) if params else "")
    deadline = time.monotonic() + 12
    try:
        # Tavily is an authenticated first-party API, not crawling a public webpage.
        # Existing public-page retrieval independently checks robots and publisher controls.
        if provider != "tavily":
            status, h, robots = monitoring._read("https://" + host + "/robots.txt", monitoring.ROBOTS_LIMIT, deadline)
            if status == 200 and h.get_content_type() == "text/plain":
                if not monitoring._robots_allows(robots, path) or not monitoring._robots_allows(robots, suffix):
                    raise RetrievalError("This public index does not permit this automated lookup.")
            elif status not in (404, 410):
                raise RetrievalError("Could not confirm the index's access policy. No search was run.")
        records = monitoring._resolve(host, deadline)
        records.sort(key=lambda r: r[0] != socket.AF_INET)
        with contextlib.closing(monitoring._PinnedHTTPS(host, records[0], deadline)) as c:
            c.connect()
            sock = c.sock

            def expire():
                with contextlib.suppress(OSError):
                    sock.shutdown(socket.SHUT_RDWR)

            watchdog = threading.Timer(max(0.001, deadline - time.monotonic()), expire)
            watchdog.daemon = True
            watchdog.start()
            try:
                c.request(
                    method,
                    suffix,
                    **({"body": body} if body is not None else {}),
                    headers={
                        "User-Agent": monitoring.BOT + "/1.0",
                        "Accept": "application/json",
                        "Accept-Encoding": "identity",
                        "Connection": "close",
                        **extra,
                    },
                )
                with c.getresponse() as r:
                    if provider == "tavily" and r.status == 401:
                        raise RetrievalError(
                            "Tavily rejected the API key. Check Settings and relaunch; no fallback ran."
                        )
                    if provider == "tavily" and r.status in (402, 429, 432, 433, 434):
                        raise RetrievalError(
                            "Tavily search quota or rate limit reached. Check the Tavily dashboard; no fallback ran."
                        )
                    if r.status in (401, 402, 403, 429, 432, 433, 434):
                        raise RetrievalError(
                            "Index refused the request, requires a valid key, or is rate-limited. No fallback ran."
                        )
                    if r.status != 200:
                        raise RetrievalError("Index unavailable. No result was inferred.")
                    if (
                        r.headers.get_content_type() != "application/json"
                        or r.getheader("Content-Encoding", "identity").lower() != "identity"
                    ):
                        raise RetrievalError("Unsupported index response. No results were kept.")
                    n = r.getheader("Content-Length")
                    if n and (not n.isdecimal() or len(n) > 12 or int(n) > SEARCH_BYTES):
                        raise RetrievalError("Index response too large.")
                    raw = r.read(SEARCH_BYTES + 1)
                    if len(raw) > SEARCH_BYTES:
                        raise RetrievalError("Index response too large.")
                    doc = json.loads(raw)
            finally:
                watchdog.cancel()
    except RetrievalError:
        raise
    except (OSError, http.client.HTTPException, UnicodeError, ValueError, monitoring.MonitorError):
        raise RetrievalError("Public index could not be reached safely. No fallback ran.") from None
    if not isinstance(doc, dict):
        raise RetrievalError("Unexpected index response.")
    rows = (
        doc.get("results")
        if provider == "tavily"
        else doc.get("items")
        if provider == "github"
        else (doc.get("web") or {}).get("results", [])
        if isinstance(doc.get("web", {}), dict)
        else None
    )
    if not isinstance(rows, list):
        raise RetrievalError("Unexpected index result list.")
    out = []
    seen = set()
    for row in rows[:MAX_RESULTS]:
        if not isinstance(row, dict):
            continue
        if provider == "github" and (row.get("private") is not False or row.get("visibility", "public") != "public"):
            continue
        url = row.get("html_url" if provider == "github" else "url")
        try:
            url = (normalize or _strict_url)(url)
        except ValueError:
            continue
        if provider == "github" and (
            urlsplit(url).netloc != "github.com" or not re.fullmatch(r"/[\w.-]+/[\w.-]+", urlsplit(url).path)
        ):
            continue
        title = _human(row.get("full_name" if provider == "github" else "title"), 200)
        if not title or url in seen:
            continue
        seen.add(url)
        # Don't copy search snippets into evidence or durable receipts.
        out.append(
            {
                "title": title,
                "url": url,
                "description": "" if provider == "tavily" else _human(row.get("description"), 160),
                "status": "unverified_lead",
            }
        )
    return out


_CLAIM_SIGNALS = {
    "funding": (
        r"\b(?:rais(?:es|ed)|financing|fundraise|funding|series [a-h]|seed round|private placement)\b",
        r"\b(?:salary|pricing tiers|annual report)\b",
    ),
    "revenue": (
        r"\b(?:fiscal|consolidated|statutory|audited|financial statements?|annual accounts?|annual report|net sales|earnings|turnover)\b",
        r"\b(?:series [a-h]|seed round|raises|raised|fundraise|venture funding|run rate|annualized|annualised|valuation)\b",
    ),
    "run_rate": (
        r"\b(?:run rate|annualized|annualised|monthly revenue|gross run rate|interview|quarterly update)\b",
        r"\b(?:valuation|raises|funding round)\b",
    ),
    "product_line_revenue": (r"\b(?:segment|vertical|product line|divisional)\b", r"\b(?:valuation|funding round)\b"),
    "buyer_contract": (
        r"\b(?:task order|award notice|procurement|purchase agreement|signed contract|period of performance|contract award)\b",
        r"\b(?:series [a-h]|fundraise|recruitment)\b",
    ),
    "leadership": (r"\b(?:founder|leadership|about us|our team|executive)\b", "(?!)"),
    "product": (
        r"\b(?:products?|platform|services?|offerings?|solutions?|gym|toolkit|simulator|capabilities|verifiers?)\b",
        "(?!)",
    ),
}


def claim_lead_score(section, title, url):
    from director import SECTIONS, _SEARCH_INTENT

    text = ' '.join(re.findall(r'[a-z0-9]+', (str(title) + ' ' + urlsplit(url).path).casefold()))
    terms = set(re.findall('[a-z0-9]+', (_SEARCH_INTENT[section][0] + ' ' + SECTIONS[section][3]).casefold()))
    hits = sorted(set(text.split()) & terms)
    pos, neg = _CLAIM_SIGNALS.get(section, ("(?!)", "(?!)"))
    strong = bool(re.search(pos, text))
    wrong = bool(re.search(neg, text)) and not strong
    return {
        'score': len(hits) + 5 * int(strong) - 12 * int(wrong),
        'strong': strong,
        'conflicting': wrong,
        'matched': hits,
    }


def rank_claim_leads(hits, section, official_url=None):
    """Deterministic relevance only. Never promote a search hit to evidence."""
    from director import SECTIONS, _SEARCH_INTENT

    if not isinstance(section, str) or section not in SECTIONS:
        raise RetrievalError("Choose a valid research claim.")
    official = None
    if official_url:
        official = urlsplit(_strict_url(official_url)).hostname.removeprefix("www.")
    terms = set(re.findall(r"[a-z0-9]+", _SEARCH_INTENT[section][0].casefold()))
    ranked = []
    for i, hit in enumerate(hits):
        host = urlsplit(hit["url"]).hostname.removeprefix("www.")
        same = bool(official and (host == official or host.endswith("." + official)))
        words = set(re.findall(r"[a-z0-9]+", (hit["title"] + " " + urlsplit(hit["url"]).path).casefold()))
        signal = claim_lead_score(section, hit.get("title", ""), hit["url"])
        matches = signal["matched"]
        reasons = []
        if signal["strong"]:
            reasons.append("Direct claim-specific source cue")
        if signal["conflicting"]:
            reasons.append("Different commercial measure; not a substitute for this claim")
        if same:
            reasons.append("Matches your designated official domain")
        if matches:
            reasons.append("Claim terms: " + ", ".join(matches))
        if not reasons:
            reasons.append("General search match")
        ranked.append(
            (
                (signal["score"] + 2 * int(same and len(matches) >= 2), int(same and bool(matches)), len(matches), -i),
                {**hit, "rank_reason": "; ".join(reasons)},
            )
        )
    return [hit for _, hit in sorted(ranked, key=lambda row: row[0], reverse=True)]


def _capture(url):
    from snapshots import fetch_public_page

    return fetch_public_page(url)


# Generic question framing is not evidence of topical relevance. Keep financial,
# product and policy terms intact if the user actually asks about those subjects.
_FRAME = set(
    """a an the at of are be been being it its in is to for on by with and or this that these those what
who when where which why how does do did can would could should as from about give me us tell explain please only
provided public evidence source sources excerpt excerpts summarize summarise summary based information answer question
using use according show describe briefly""".split()
)
_KINDS = set(
    """language platform service software library framework tool system organization company business
manufacturer provider retailer nonprofit university product agency project technology network database marketplace
currency standard protocol format application application programming cooperative association method model""".split()
)
_NAV = set(
    """copyright privacy cookies sitemap signin login navigation newsletter menu discount shop download
documentation foundation conferences promotions pricing license licensing licence licensed""".split()
)


def _token(w):
    return re.sub(r"[^\w]+", "", w.casefold().replace("’", "'").removesuffix("'s"))


def _excerpt(page, query):
    """Rank contiguous quotes locally; return only what the snapshot's verifier allows."""
    from snapshots import select_excerpt

    terms = {t.casefold() for t in re.findall(r"[^\W_]+", query) if t.casefold() not in _FRAME}
    if not terms:
        return select_excerpt(page)
    words = page.text.split()
    tokens = [_token(w) for w in words]
    cap = min(25, int(page.excerpt_limit_words))
    charcap = min(200, int(page.excerpt_limit_chars))
    hits = [i for i, t in enumerate(tokens) if t in terms]
    if not hits or cap < 2:
        return select_excerpt(page)
    # Sample across the whole document rather than stopping after nav-heavy headers.
    if len(hits) > 192:
        hits = [hits[k * (len(hits) - 1) // 191] for k in range(192)]
    counts = {term: tokens.count(term) for term in terms}
    define = bool(re.search(r"\b(?:what|who)\s+(?:is|are)|\b(?:define|definition)\b", query, re.I))
    starts = set()
    for i in hits:
        # Consider a plausible beginning before the hit, including real sentence starts,
        # headings merged by HTML normalization, and the subject itself.
        starts.update(max(0, i - offset) for offset in (0, 1, 3, 5, 8))
        for j in range(max(0, i - cap + 1), i):
            if (
                j == 0
                or words[j - 1].endswith((".", "!", "?", ";", ":"))
                or tokens[j] in {"the", "we", "our", "it", "a", "an"}
                and words[j][:1].isupper()
            ):
                starts.add(j)
    best = None
    for start in sorted(starts):
        length = 0
        end = start
        while end < len(words) and end - start < cap and length + len(words[end]) + (end > start) <= charcap:
            length += len(words[end]) + (end > start)
            end += 1
            if words[end - 1].endswith((".", "!", "?", ";")) and end - start >= 5:
                break
        if end <= start:
            continue
        ends = [end]
        # A complete clause can state what the product is, even when a full
        # sentence is longer than the publisher's quote budget.
        ends += [
            j + 1
            for j in range(start + 7, end - 1)
            if words[j].endswith((",", ":", ";")) and tokens[j + 1] in {"and", "which", "but", "so", "or"}
        ]
        for stop in ends:
            span = tokens[start:stop]
            focus = set(span) & terms
            if not focus:
                continue
            score = sum(5 + min(4, 12 / counts[t]) for t in focus)
            if define:
                # Reward a definition *about the queried subject*, not a distant
                # category noun on the same page. No product-specific answers.
                for j, t in enumerate(span):
                    if t not in focus or words[start + j].casefold().replace("’", "'").endswith("'s"):
                        continue
                    after = span[j + 1 : j + 9]
                    if after and after[0] in {"is", "are", "means", "provides", "offers", "builds"}:
                        score += 2
                        if set(after[1:]) & _KINDS:
                            score += 12
                            break
                    organization_name = len(after) >= 2 and all(words[start + j + k][:1].isupper() for k in (1, 2))
                    if (
                        after
                        and not organization_name
                        and (
                            after[0] in _KINDS
                            or len(after) >= 2
                            and after[0]
                            in {
                                "programming",
                                "operating",
                                "open",
                                "software",
                                "research",
                                "healthcare",
                                "analytics",
                                "data",
                                "financial",
                                "online",
                            }
                            and after[1] in _KINDS
                        )
                    ):
                        score += 16
                        break
            ambig = set(span) & (_NAV - terms)
            score -= min(10, len(ambig) * 2)
            score -= min(9, 2.5 * (span.count("learn") + span.count("guide")))
            score += 2.5 if words[start][:1].isupper() else 0
            score += 2 if start == 0 or words[start - 1].endswith((".", "!", "?", ";", ":")) else 0
            score += 2.5 if words[stop - 1].endswith((".", "!", "?", ";")) else 1.5 if stop < end else 0
            finite = {
                "is",
                "are",
                "can",
                "provides",
                "offers",
                "helps",
                "has",
                "have",
                "was",
                "were",
                "documents",
                "builds",
                "makes",
                "sells",
                "serves",
                "develops",
                "connects",
                "supports",
                "enables",
                "operates",
            }
            if finite & set(span):
                score += 3.5 if define else 1.5
            elif define:
                score -= 4  # Don't start mid-clause at a bare category noun.
            if (
                span[0] in {"and", "or", "but", "the", "a", "an", "to", "of", "by", "for", "in", "as"}
                and not words[start][:1].isupper()
            ):
                score -= 3
            if len(span) < 5:
                score -= 4
            # Prefer fewer words if a shorter coherent quotation scores equally.
            score += min(len(span), 12) * 0.06
            if any(span[j : j + 2] == span[k : k + 2] for j in (0,) for k in range(2, min(12, len(span) - 1))):
                score -= 2  # repeated heading followed by the actual sentence
            if start and tokens[start - 1] in {"a", "an", "the", "of", "to", "by", "and", "or"}:
                score -= 5
            if (
                start
                and words[start - 1][:1].isupper()
                and words[start][:1].isupper()
                and span[0] not in {"the", "a", "an", "we", "our"}
            ):
                score -= 1.5
            rank = (round(score, 5), -len(span), -start)
            if best is None or rank > best[0]:
                best = (rank, start, stop)
    if best:
        quote = " ".join(words[best[1] : best[2]]).rstrip(",;:")
        if quote:
            return select_excerpt(page, quote)
    return select_excerpt(page)


def _source(page, query, i):
    quote, start, end = _excerpt(page, query)
    if not quote or quote != page.text[start:end]:
        raise RetrievalError("Could not retain a verified excerpt.")
    canonical = _strict_url(page.final_url)
    path = urlsplit(canonical)
    title = _human(getattr(page, "title", ""), 180)
    label = title or _human(path.hostname + (unquote(path.path) if path.path != "/" else ""), 180)
    return {
        "id": "R" + str(i),
        "title": label,
        "title_source": "page" if title else "URL label",
        "url": canonical,
        "requested_url": _strict_url(page.requested_url),
        "retrieved_at": page.retrieved_at,
        "content_sha256": page.content_sha256,
        "normalized_text_sha256": page.normalized_text_sha256,
        "excerpt": quote,
        "excerpt_start": start,
        "excerpt_end": end,
        "provenance": "excerpt retrieved from a public page; claims not independently verified",
    }


class RetrievalStore:
    def __init__(self, data_dir):
        root = Path(data_dir)
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "retrieval.sqlite3"
        with contextlib.closing(self._db()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS receipts (id TEXT PRIMARY KEY, expiry INTEGER NOT NULL, payload TEXT NOT NULL, sel TEXT, digest TEXT, consumed INTEGER NOT NULL DEFAULT 0)"
            )
            db.execute("CREATE TABLE IF NOT EXISTS lookup_budget (provider TEXT NOT NULL, at INTEGER NOT NULL)")
            self._prune(db)
        self.path.chmod(0o600)

    def _db(self):
        db = sqlite3.connect(self.path, timeout=4)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _prune(db):
        t = int(time.time())
        db.execute("DELETE FROM receipts WHERE expiry<=?", (t,))
        db.execute("DELETE FROM lookup_budget WHERE at<=?", (t - 86400,))

    def _reserve(self, kind, limits):
        t = int(time.time())
        minute, day = limits
        with contextlib.closing(self._db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._prune(db)
            count, recent = db.execute(
                "SELECT count(*),sum(at>?) FROM lookup_budget WHERE provider=?", (t - 60, kind)
            ).fetchone()
            if count >= day or (recent or 0) >= minute:
                raise RetrievalError("Local request budget reached. Try later; no request was sent.")
            db.execute("INSERT INTO lookup_budget VALUES (?,?)", (kind, t))

    def discover(self, query, *, consent=False, provider="github", section=None, official_url=None):
        if consent is not True:
            raise RetrievalError("Approve sending these public search terms to the selected index.")
        if not isinstance(provider, str) or provider not in SEARCH_ENDPOINTS:
            raise RetrievalError("Select an available public search index.")
        q = _query(query)
        if section is not None:
            rank_claim_leads([], section, official_url)  # validate prior to I/O
        if provider == "brave" and not _valid_search_key(os.environ.get(KEY_NAME)):
            raise RetrievalError("No valid Brave Search key supplied. No request was sent.")
        if provider == "tavily" and not _valid_search_key(os.environ.get(TAVILY_KEY_NAME)):
            raise RetrievalError("No valid Tavily key supplied. No request was sent.")
        if not PROCESS_SLOTS.acquire(blocking=False):
            raise RetrievalError("Public intake is busy; please try again.")
        try:
            self._reserve(provider, SEARCH_LIMITS[provider])
            hits = _api(provider, q)
            if section is not None:
                hits = rank_claim_leads(hits, section, official_url)
            return {
                "provider": provider,
                "query": q,
                "results": hits,
                "retrieved_at": _utc(time.time()),
                "search_requests": 1,
                "requests": 1,
                "evidence": False,
                "note": "Search leads only. No result pages were fetched and no model was called.",
            }
        finally:
            PROCESS_SLOTS.release()

    def collect(self, urls, *, consent=False, query="", cancel_event=None, on_capture=None):
        if consent is not True:
            raise RetrievalError("Approve fetching these specific public page URLs first.")
        if not isinstance(urls, list) or not 1 <= len(urls) <= MAX_URLS:
            raise RetrievalError("Select one to four public page URLs.")
        q = _query(query, optional=True)
        clean = [_strict_url(u) for u in urls]
        if len(set(clean)) != len(clean):
            raise RetrievalError("Select distinct public pages.")
        if not PROCESS_SLOTS.acquire(blocking=False):
            raise RetrievalError("Public intake is busy; please try again.")
        try:
            self._reserve("collection", (5, 40))
            seen = set()
            sources = []
            failures = []
            for i, url in enumerate(clean, 1):
                if cancel_event is not None and cancel_event.is_set():
                    raise RetrievalError("Retrieval cancelled.")
                try:
                    page = _capture(url)
                    source = _source(page, q, i)
                    if source["url"] in seen or source["normalized_text_sha256"] in seen:
                        raise RetrievalError("Duplicate final page or matching content omitted.")
                except (ValueError, OSError, http.client.HTTPException) as exc:
                    # Network libraries and untrusted page parsers may leak internals. Avoid arbitrary strings.
                    msg = (
                        str(exc)
                        if isinstance(exc, (RetrievalError, monitoring.MonitorError, SnapshotError))
                        else "Public page unavailable, restricted, or unsupported. No evidence saved."
                    )
                    failures.append({"url": url, "error": msg})
                    continue
                if cancel_event is not None and cancel_event.is_set():
                    raise RetrievalError("Retrieval cancelled.")
                if on_capture is not None:
                    on_capture(source, page)  # Trusted application callback, never web input.
                seen.update([source["url"], source["normalized_text_sha256"]])
                sources.append(source)
            exp = int(time.time()) + TTL
            rid = uuid.uuid4().hex
            payload = {"id": rid, "query": q, "sources": sources, "failures": failures, "expires_at": _utc(exp)}
            with contextlib.closing(self._db()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                self._prune(db)
                if db.execute("SELECT count(*) FROM receipts").fetchone()[0] >= MAX_RECEIPTS:
                    raise RetrievalError("Too many active previews; try after one expires.")
                db.execute(
                    "INSERT INTO receipts(id,expiry,payload) VALUES (?,?,?)",
                    (rid, exp, json.dumps(payload, ensure_ascii=False)),
                )
            return payload
        finally:
            PROCESS_SLOTS.release()

    def _load(self, db, rid, ids):
        if not isinstance(rid, str) or not re.fullmatch("[a-f0-9]{32}", rid):
            raise RetrievalError("Unknown preview.")
        if (
            not isinstance(ids, list)
            or not 1 <= len(ids) <= MAX_URLS
            or any(not isinstance(s, str) for s in ids)
            or len(set(ids)) != len(ids)
        ):
            raise RetrievalError("Select one or more distinct retrieved sources.")
        row = db.execute("SELECT * FROM receipts WHERE id=?", (rid,)).fetchone()
        if not row or row["expiry"] <= time.time():
            raise RetrievalError("This evidence preview expired. Fetch again.")
        if row["consumed"]:
            raise RetrievalError("This evidence approval was already used.")
        receipt = json.loads(row["payload"])
        question = receipt.get("query", "")
        indexed = {s["id"]: s for s in receipt["sources"]}
        if any(i not in indexed for i in ids):
            raise RetrievalError("Selection contains an unknown or failed source.")
        selected = [indexed[i] for i in ids]
        text = "\n\n".join(
            f"[{s['id']}] {s['title']}\nURL: {s['url']}\nRetrieved: {s['retrieved_at']}\nExcerpt: {s['excerpt']}"
            for s in selected
        )
        if question:
            text = (
                "Research question (from the user): "
                + question
                + "\nAnswer only from the public excerpts below; identify missing evidence.\n\n"
                + text
            )
        if len(text.encode()) > providers.MAX_INPUT:
            raise RetrievalError("Evidence exceeds the provider byte limit; choose fewer sources.")
        digest = hashlib.sha256(text.encode()).hexdigest()
        return row, {
            "id": rid,
            "query": question,
            "source_ids": ids,
            "sources": selected,
            "text": text,
            "sha256": digest,
            "bytes": len(text.encode()),
            "expires_at": _utc(row["expiry"]),
            "consumed": False,
            "destination": "https://api.deepseek.com/chat/completions",
            "model": providers.DEFAULT_MODEL,
            "fixed_instructions": providers.SYSTEM,
            "max_output_tokens": providers.MAX_TOKENS,
        }

    @staticmethod
    def _scope(preview):
        # Reject a pending approval if the destination/model/instructions changed during an app update.
        return json.dumps(
            [preview[k] for k in ("source_ids", "destination", "model", "fixed_instructions", "max_output_tokens")],
            separators=(",", ":"),
            ensure_ascii=False,
        )

    def preview(self, rid, source_ids):
        with contextlib.closing(self._db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._prune(db)
            _, p = self._load(db, rid, source_ids)
            db.execute("UPDATE receipts SET sel=?,digest=? WHERE id=?", (self._scope(p), p["sha256"], rid))
            return p

    def consume_with_receipt(self, rid, source_ids, sha256, *, consent=False):
        if consent is not True:
            raise RetrievalError("Approve this exact evidence preview before synthesis.")
        if not isinstance(sha256, str) or not re.fullmatch("[a-f0-9]{64}", sha256):
            raise RetrievalError("Missing valid preview fingerprint.")
        with contextlib.closing(self._db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row, p = self._load(db, rid, source_ids)
            if (
                row["sel"] != self._scope(p)
                or not hmac.compare_digest(row["digest"] or "", sha256)
                or not hmac.compare_digest(p["sha256"], sha256)
            ):
                raise RetrievalError("The selection or evidence changed. Review the exact preview again.")
            db.execute("UPDATE receipts SET consumed=1 WHERE id=?", (rid,))
            return {**p, "consumed": True}

    def consume(self, rid, source_ids, sha256, *, consent=False):
        return self.consume_with_receipt(rid, source_ids, sha256, consent=consent)["text"]
