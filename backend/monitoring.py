"""DeepDive opt-in public-source monitors. Never execute page contents or revise report claims."""

import hashlib
import http.client
import ipaddress
import json
import math
import re
import socket
import sqlite3
import ssl
import threading
import time
import unicodedata
import uuid
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, unquote_plus, urljoin, urlsplit, urlunsplit

BOT = "DeepDiveMonitor"
# Company home pages of 1 to 2 MB are common.
BODY_LIMIT, ROBOTS_LIMIT = 3 * 1024 * 1024, 128 * 1024
PUBLIC_FIELDS = (
    "id url label interval_hours state last_checked_at last_success_at next_due_at "
    "changed_at previous_success_at excerpt previous_excerpt change_summary error"
).split()


class MonitorError(ValueError):
    """Only safe, static user-facing messages go here."""


def _public(address):
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_link_local or ip.is_loopback:
        return False
    if ip.version == 6:
        # Reject transition/address-translation ranges, including well-known NAT64 prefixes.
        return not (
            ip.ipv4_mapped
            or ip.sixtofour
            or ip.teredo
            or ip in ipaddress.ip_network("64:ff9b::/96")
            or ip in ipaddress.ip_network("64:ff9b:1::/48")
        )
    # Also force conservative handling on Python versions with older IANA snapshots.
    return not any(
        ip in ipaddress.ip_network(net) for net in ("192.0.0.0/24", "192.88.99.0/24", "198.18.0.0/15", "100.64.0.0/10")
    )


# Query parameters that only record where a click came from. They are dropped.
_TRACKING = re.compile(
    r"(?i)utm_.*|(?:fb|g|d|y|tt|tw|msclk)clid|msclkid|gbraid|wbraid|igshid|igsh|mc_[ce]id|_hs(?:enc|mi)|"
    r"srsltid|li_fat_id|ref_src|vero_id|mkt_tok|_ga|_gl"
)
# Parameters that can carry access to an account or perform an action. Such a link is never opened.
_PRIVATE = re.compile(
    r"(?i).*(?:token|secret|passw|signature|session|credential|jwt|api[-_]?key|unsubscribe|logout|"
    r"add[-_]?to[-_]?cart).*|x-(?:amz|goog)-.*|(?:key|sig|auth|sid|code|otp|pwd|hash|nonce|invite|e?mail|action|do|cmd)"
)


def _query(raw):
    """The page's own parameters, unchanged and in order, without click trackers."""
    kept = []
    for part in raw.split("&"):
        name, _, value = part.partition("=")
        name, value = unquote_plus(name), unquote_plus(value)
        if not part or _TRACKING.fullmatch(name):
            continue
        if _PRIVATE.fullmatch(name) or re.search(r"[A-Za-z0-9+=]{32,}|[^\s@]+@[^\s@]+\.[a-z]", value):
            raise MonitorError(
                "This link carries what looks like a private key or account detail, so it is not opened."
            )
        kept.append(quote(part, safe="/:@-._~!$'()*+,;=%?"))
    if len(kept) > 12 or sum(map(len, kept)) > 600:
        raise MonitorError("This link has too many parameters to be a stable public page.")
    return "&".join(kept)


def page_url(raw):
    """A page address that may depend on its query, such as /watch?v=... or /news?id=12."""
    return _url(raw, query=True)


def _url(raw, query=False):
    if (
        not isinstance(raw, str)
        or not raw
        or len(raw) > 2048
        or any(ord(c) <= 32 or ord(c) == 127 for c in raw)
        or "\\" in raw
    ):
        raise MonitorError("Enter a canonical public HTTPS page URL.")
    try:
        p = urlsplit(raw)
        host = (p.hostname or "").encode("idna").decode("ascii").lower().rstrip(".")
        port = p.port
    except (UnicodeError, ValueError):
        raise MonitorError("Invalid HTTPS page URL.") from None
    if (
        p.scheme != "https"
        or not host
        or p.username is not None
        or p.password is not None
        or port not in (None, 443)
        or "%" in host
        or p.query
        and not query
    ):
        raise MonitorError("Use a public HTTPS URL without credentials, query parameters or a custom port.")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip:
        if not _public(host):
            raise MonitorError("Private and special network addresses are not monitored.")
        authority = "[" + host + "]" if ip.version == 6 else host
    else:
        parts = host.split(".")
        if (
            len(parts) < 2
            or len(host) > 253
            or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", s) for s in parts)
            or parts[-1] in {"local", "localhost", "internal", "test", "onion", "arpa", "invalid"}
            or re.fullmatch(r"[\d.]+", host)
        ):
            raise MonitorError("Use a public site hostname.")
        authority = host
    return urlunsplit(("https", authority, quote(p.path or "/", safe="/:@-._~!$&'()*+,;=%"), _query(p.query), ""))


_DNS_SLOTS = threading.BoundedSemaphore(3)


def _resolve(host, deadline):
    # getaddrinfo may outlast a socket timeout. Bound both waiting time and outstanding DNS jobs.
    if not _DNS_SLOTS.acquire(blocking=False):
        raise MonitorError("DNS is busy; try again later.")
    done, result = threading.Event(), []

    def lookup():
        try:
            result.extend(socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP))
        except OSError:
            pass
        finally:
            _DNS_SLOTS.release()
            done.set()

    threading.Thread(target=lookup, daemon=True).start()
    if not done.wait(max(0, min(4, deadline - time.monotonic()))) or not result:
        raise MonitorError("Public hostname lookup failed or timed out.")
    if any(family not in (socket.AF_INET, socket.AF_INET6) or not _public(addr[0]) for family, _, _, _, addr in result):
        raise MonitorError("The hostname resolves to a private or special address.")
    return result


def _remaining(deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise MonitorError("The source took too long to respond.")
    return min(5, left)


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, record, deadline):
        super().__init__(host, port=443, timeout=_remaining(deadline), context=ssl.create_default_context())
        self.record, self.deadline = record, deadline

    def connect(self):
        family, kind, proto, _, endpoint = self.record
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(_remaining(self.deadline))
            sock.connect(endpoint)  # already validated numeric address, never resolve twice
            sock.settimeout(_remaining(self.deadline))
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise


def _target(p):
    return (p.path or "/") + ("?" + p.query if p.query else "")


def _read(url, limit, deadline):
    """Single pinned request; no automatic redirects, proxy, sessions, cookies or credentials."""
    p = urlsplit(page_url(url))
    records = _resolve(p.hostname, deadline)
    records.sort(key=lambda r: r[0] != socket.AF_INET)
    with closing(_PinnedHTTPS(p.hostname, records[0], deadline)) as conn:
        conn.connect()
        sock = conn.sock

        # Hard wall-clock deadline also ends slow-drip status lines/headers/body reads.
        def expire():
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        timer = threading.Timer(max(0.001, deadline - time.monotonic()), expire)
        timer.daemon = True
        timer.start()
        try:
            conn.request(
                "GET",
                _target(p),
                headers={
                    "User-Agent": BOT + "/1.0",
                    "Accept": "text/html,text/plain,application/xhtml+xml",
                    "Accept-Encoding": "identity",
                    "Connection": "close",
                },
            )
            with conn.getresponse() as response:
                headers, code = response.headers, response.status
                if code != 200:
                    return code, headers, b""
                if headers.get("Content-Encoding", "identity").lower() != "identity":
                    raise MonitorError("Compressed responses are not supported by this monitor.")
                if headers.get_content_type() not in ("text/html", "text/plain", "application/xhtml+xml"):
                    raise MonitorError("Only public HTML or plain-text pages are supported.")
                length = headers.get("Content-Length")
                if length is not None and (not length.isdecimal() or len(length) > 12 or int(length) > limit):
                    raise MonitorError("The page is larger than DeepDive opens (3 MB).")
                body = response.read(limit + 1)
                if len(body) > limit:
                    raise MonitorError("The page is larger than DeepDive opens (3 MB).")
                return code, headers, body
        finally:
            timer.cancel()


def _matches(rule, path):
    # Robots wildcard matching, without compiling untrusted regular expressions.
    anchored = rule.endswith("$")
    if anchored:
        rule = rule[:-1]
    parts = rule.split("*")
    if len(parts) == 1:
        return path == rule if anchored else path.startswith(rule)
    if not path.startswith(parts[0]):
        return False
    pos = len(parts[0])
    for part in parts[1:-1]:
        at = path.find(part, pos)
        if at < 0:
            return False
        pos = at + len(part)
    tail = parts[-1]
    return (len(path) - len(tail) >= pos and path.endswith(tail)) if anchored else tail in path[pos:]


def _robots_policy(body, path):
    """(allowed, seconds to leave between visits). path includes the query string."""
    agents, rules, groups = [], [], []
    for raw in body.decode("utf-8-sig", "replace").splitlines() + ["User-agent: __end__"]:
        field, sep, value = raw.split("#", 1)[0].partition(":")
        if not sep:
            continue
        field, value = field.strip().lower(), value.strip()
        if field == "user-agent":
            if rules:
                groups.append((agents, rules))
                agents, rules = [], []
            agents.append(value.lower())
        elif agents and field in ("disallow", "allow", "crawl-delay", "request-rate"):
            rules.append((field, value))
    allowed, delay = True, 0.0
    for group, directives in groups:
        if not any(agent and (agent == "*" or agent in BOT.lower()) for agent in group):
            continue
        # Conservative: if a matching group disallows a path, skip even when a narrower allow exists.
        for key, value in directives:
            if key in ("crawl-delay", "request-rate"):
                delay = max(delay, _pause(key, value))
            if key == "disallow" and value and (_matches(value, path) or _matches(unquote(value), unquote(path))):
                allowed = False
    return allowed, delay


def _pause(key, value):
    """Seconds between visits for "Crawl-delay: 5" or "Request-rate: 1/10m". Unreadable limits are infinite."""
    if value in ("", "0"):
        return 0.0
    m = re.match(
        r"(\d{1,6}(?:\.\d{1,6})?)\s*$" if key == "crawl-delay" else r"(\d{1,6})/(\d{1,6})([smh]?)(?:\s|$)", value
    )
    if not m:
        return math.inf
    if key == "crawl-delay":
        return float(m[1])
    return int(m[2]) * {"": 1, "s": 1, "m": 60, "h": 3600}[m[3]] / int(m[1]) if int(m[1]) else math.inf


def _robots_allows(body, path):
    """For callers that do not wait between visits: a requested delay counts as a refusal."""
    allowed, delay = _robots_policy(body, path)
    return allowed and not delay


MAX_PAUSE = 10
_NEXT_VISIT, _VISIT_LOCK = {}, threading.Lock()


def _await_turn(host, delay):
    """Honour the site's requested gap since DeepDive last read a page there. Returns the seconds waited."""
    with _VISIT_LOCK:
        now = time.monotonic()
        for h in [h for h, at in _NEXT_VISIT.items() if at <= now]:
            del _NEXT_VISIT[h]
        wait = _NEXT_VISIT.get(host, now) - now
        if delay == math.inf or wait > MAX_PAUSE:
            raise MonitorError("This site asks for longer pauses between visits than this check can wait.")
        if delay:
            _NEXT_VISIT[host] = now + wait + delay
    if wait > 0:
        time.sleep(wait)
    return wait


def _robots_file(host, deadline):
    """The site's rules. A 200 that is really a web page holds no rules, so it blocks nothing."""
    url = "https://" + host + "/robots.txt"
    for _ in range(4):
        code, headers, raw = _read(url, ROBOTS_LIMIT, deadline)
        if code == 200:
            return raw
        if code in (404, 410):
            return b""
        if code not in (301, 302, 303, 307, 308) or not headers.get("Location"):
            break
        url = page_url(urljoin(url, headers.get("Location")))
    raise MonitorError("Cannot confirm this site's monitoring policy.")


def fetch_public(url, clean=page_url):
    """Read one public page with every guard applied. Returns (final address, headers, body)."""
    deadline, seen, robots = time.monotonic() + 14, set(), {}
    url = clean(url)
    for _ in range(4):
        if url in seen:
            raise MonitorError("Source redirect loop.")
        seen.add(url)
        p = urlsplit(url)
        if p.netloc not in robots:
            robots[p.netloc] = _robots_file(p.netloc, deadline)
        allowed, delay = _robots_policy(robots[p.netloc], _target(p))
        if not allowed:
            raise MonitorError("This site's robots policy does not allow reading this page.")
        deadline += _await_turn(p.netloc, delay)
        code, headers, raw = _read(url, BODY_LIMIT, deadline)
        if code in (301, 302, 303, 307, 308):
            location = headers.get("Location")
            if not location:
                raise MonitorError("The source returned an invalid redirect.")
            url = clean(urljoin(url, location))
            continue
        if code != 200:
            raise MonitorError("Source unavailable (HTTP %d). No new evidence." % code)
        return url, headers, raw
    raise MonitorError("Too many source redirects.")


class OpenTags:
    """Which elements are open while reading a page, and whether one of them hides its text.

    HTML leaves many end tags out, and pages contain stray ones. Closing follows the browser
    rules closely enough that one unclosed <li> in a menu cannot hide the rest of the page,
    and one stray </div> cannot reveal text inside a hidden block.
    """

    void = set("area base br col embed hr img input link meta param source track wbr".split())
    _cells = {"td", "th"}
    _rows = _cells | {"tr"}
    _table = _rows | {"tbody", "thead", "tfoot", "caption", "colgroup"}
    _block = (
        set(
            """address article aside blockquote body button center dd details dialog dir div dl dt fieldset figcaption
        figure footer form frameset h1 h2 h3 h4 h5 h6 head header hgroup html iframe li main menu nav noscript object ol
        optgroup option p pre script search section select style summary svg table template textarea title ul canvas""".split()
        )
        | _table
    )
    _ends_p = _block - _table - set(
        "body button head html iframe noscript object optgroup option script select style svg canvas template textarea title".split()
    ) | {"hr"}
    _in_head = set("base basefont bgsound link meta title noscript noframes style script template head html".split())
    _walls = {"table", "template", "td", "th", "caption", "object"}
    # A new one of these ends an open one on the left, up to the nearest element on the right.
    _siblings = {
        "li": ({"li"}, {"ul", "ol", "menu", "dir"}),
        "dd": ({"dd", "dt"}, {"dl"}),
        "dt": ({"dd", "dt"}, {"dl"}),
        "option": ({"option"}, {"select", "optgroup"}),
        "optgroup": ({"option", "optgroup"}, {"select"}),
        "td": (_cells, {"tr"}),
        "th": (_cells, {"tr"}),
        "tr": (_rows | {"caption", "colgroup"}, {"table"}),
        **dict.fromkeys(("tbody", "thead", "tfoot", "caption", "colgroup"), (_table, {"table"})),
    }
    LIMIT = 256  # as in browsers, deeper elements are kept but not nested further

    def __init__(self):
        self.stack, self.count, self.hiding = [], Counter(), 0

    def _cut(self, at):
        for tag, hides in self.stack[at:]:
            self.count[tag] -= 1
            self.hiding -= hides
        del self.stack[at:]

    def _end(self, tags, walls):
        """Close the outermost open element named in tags without crossing a wall."""
        if not any(self.count[t] for t in tags):
            return
        found = None
        for i in range(len(self.stack) - 1, -1, -1):
            tag = self.stack[i][0]
            if tag in tags:
                found = i
            elif tag in walls:
                break
        if found is not None:
            self._cut(found)

    def open(self, tag, hides):
        if self.stack and self.stack[-1][0] == "head" and tag not in self._in_head:
            self._cut(len(self.stack) - 1)
        if tag == "main":  # <main> cannot sit inside these, so one that is still open was never closed
            self._end({"nav", "header", "footer"}, self._walls)
        if tag in self._ends_p:
            self._end({"p"}, self._walls | {"button"})
        if tag in self._siblings:
            tags, wall = self._siblings[tag]
            self._end(tags, wall | {"table", "template"})
        if tag in self.void:
            return
        if len(self.stack) >= self.LIMIT:
            hides = hides or self.stack[-1][1]
            self._cut(len(self.stack) - 1)
        self.stack.append((tag, bool(hides)))
        self.count[tag] += 1
        self.hiding += bool(hides)

    def close(self, tag):
        if not self.count[tag] or tag in ("body", "html"):
            return
        walls = (
            {"table", "template"}
            if tag in self._table | {"table"}
            else self._walls | {"ul", "ol"}
            if tag == "li"
            else self._walls
            if tag in self._block
            else self._block
        )
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                return self._cut(i)
            if self.stack[i][0] in walls:
                return


def hides(attrs):
    """The author marked this element as not shown."""
    style = re.sub(r"\s+", "", (attrs.get("style") or "").lower())
    return (
        "hidden" in attrs
        or (attrs.get("aria-hidden") or "").lower() == "true"
        or "display:none" in style
        or "visibility:hidden" in style
    )


class _Visible(HTMLParser):
    skip = {
        "head",
        "script",
        "style",
        "svg",
        "canvas",
        "iframe",
        "noscript",
        "template",
        "nav",
        "header",
        "footer",
        "select",
        "textarea",
    }
    void = OpenTags.void

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags = OpenTags()
        self.parts = []
        self.password = False

    @property
    def hidden(self):
        return self.tags.hiding > 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "input" and (a.get("type") or "").lower() == "password":
            self.password = True
        self.tags.open(tag, tag in self.skip or hides(a))

    def handle_endtag(self, tag):
        self.tags.close(tag)

    def handle_data(self, text):
        if not self.hidden:
            self.parts.append(text)


def fetch_public_text(url):
    _, headers, raw = fetch_public(url)
    try:
        data = raw.decode(headers.get_content_charset() or "utf-8", "replace")
    except LookupError:
        raise MonitorError("The page uses an unsupported encoding.") from None
    if headers.get_content_type() == "text/plain":
        return data
    parser = _Visible()
    parser.feed(data)
    parser.close()
    if parser.password:
        raise MonitorError("Login forms are not monitored.")
    return " ".join(parser.parts)


def _now():
    return datetime.now(timezone.utc)


def _stamp(dt):
    return dt.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _snapshot(text):
    if not isinstance(text, str) or len(text) > BODY_LIMIT:
        raise MonitorError("Unsupported source text.")
    clean = " ".join(unicodedata.normalize("NFKC", text).split())
    if not clean:
        raise MonitorError("No readable public text was found.")
    size = len(clean)
    # Keep at most 480 characters, sampled near beginning, middle and end.
    sample = clean if size <= 480 else " … ".join((clean[:154], clean[size // 2 - 77 : size // 2 + 77], clean[-154:]))
    return hashlib.sha256(clean.encode("utf-8")).hexdigest(), len(clean.split()), sample


class MonitorStore:
    def __init__(self, data_dir):
        directory = Path(data_dir)
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / "monitoring.sqlite3"
        with closing(self._db()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS monitors (
              id TEXT PRIMARY KEY,url TEXT UNIQUE NOT NULL,label TEXT NOT NULL,interval_hours INTEGER NOT NULL,
              state TEXT NOT NULL,last_checked_at TEXT,last_success_at TEXT,next_due_at TEXT NOT NULL,
              changed_at TEXT,previous_success_at TEXT,excerpt TEXT NOT NULL DEFAULT '',
              previous_excerpt TEXT NOT NULL DEFAULT '',change_summary TEXT NOT NULL DEFAULT '',
              error TEXT, fingerprint TEXT,words INTEGER,lease TEXT,lease_until TEXT,last_delta TEXT)""")
            from change_reports import install_archive

            install_archive(db)

    def _db(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _view(row):
        return {
            **{k: row[k] for k in PUBLIC_FIELDS},
            "enabled": True,
            "last_delta": json.loads(row["last_delta"]) if row["last_delta"] else None,
        }

    def list(self):
        with closing(self._db()) as db:
            return [self._view(row) for row in db.execute("SELECT * FROM monitors ORDER BY rowid")]

    def add(self, url, interval_hours=24, label=""):
        url = page_url(url)
        if type(interval_hours) is not int or not (24 <= interval_hours <= 8760):
            raise ValueError("Check interval must be a whole number between 24 and 8760 hours.")
        if not isinstance(label, str) or len(label) > 160:
            raise ValueError("Use a label of at most 160 characters.")
        mid = uuid.uuid4().hex
        with closing(self._db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT count(*) FROM monitors").fetchone()[0] >= 100:
                raise ValueError("At most 100 sources can be monitored.")
            try:
                db.execute(
                    "INSERT INTO monitors(id,url,label,interval_hours,state,next_due_at) VALUES(?,?,?,?,?,?)",
                    (mid, url, label.strip(), interval_hours, "pending", _stamp(_now())),
                )
            except sqlite3.IntegrityError:
                raise ValueError("This page is already monitored.") from None
            return self._view(db.execute("SELECT * FROM monitors WHERE id=?", (mid,)).fetchone())

    def remove(self, mid):
        with closing(self._db()) as db, db:
            if not db.execute("DELETE FROM monitors WHERE id=?", (mid,)).rowcount:
                raise KeyError(mid)
        return {"id": mid, "removed": True}

    def check(self, mid, fetcher=None):
        return self._check(mid, fetcher, due_only=False)

    def _check(self, mid, fetcher, due_only):
        before = _now()
        lease = uuid.uuid4().hex
        with closing(self._db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM monitors WHERE id=?", (mid,)).fetchone()
            if row is None:
                raise KeyError(mid)
            if due_only and row["next_due_at"] > _stamp(before):
                return None
            if row["lease_until"] and row["lease_until"] > _stamp(before):
                if due_only:
                    return None
                raise ValueError("A check is already running for this source.")
            db.execute(
                "UPDATE monitors SET lease=?,lease_until=? WHERE id=?",
                (lease, _stamp(before + timedelta(seconds=90)), mid),
            )
        try:
            fetched = (fetcher or fetch_public_text)(row["url"])
            digest, count, excerpt = _snapshot(fetched)
            error = None
        except Exception as exc:
            error = (
                str(exc)
                if isinstance(exc, MonitorError)
                else "Public source check failed. Previous evidence is unchanged."
            )
        after = _now()
        at = _stamp(after)
        fields = dict(
            lease=None,
            lease_until=None,
            last_checked_at=at,
            next_due_at=_stamp(after + timedelta(hours=row["interval_hours"])),
            error=error,
        )
        if error:
            fields.update(state="error", change_summary="Could not check this source; no change was recorded.")
        else:
            fields.update(last_success_at=at, excerpt=excerpt, words=count, fingerprint=digest)
            if row["fingerprint"] is None:
                fields.update(state="baseline", change_summary="First snapshot saved. No change has been observed yet.")
            elif row["fingerprint"] == digest:
                fields.update(state="unchanged", change_summary="Readable page text is unchanged.")
            else:
                summary = "Readable text changed (%d → %d words). " % (row["words"], count)
                summary += (
                    "Compare the before and after excerpts."
                    if excerpt != row["excerpt"]
                    else "The edit is outside the retained excerpts."
                )
                delta = dict(
                    from_at=row["last_success_at"], to_at=at, before=row["excerpt"], after=excerpt, summary=summary
                )
                fields.update(
                    state="changed",
                    changed_at=at,
                    previous_success_at=row["last_success_at"],
                    previous_excerpt=row["excerpt"],
                    change_summary=summary,
                    last_delta=json.dumps(delta),
                )
        with closing(self._db()) as db, db:
            changed = db.execute(
                "UPDATE monitors SET " + ",".join(k + "=?" for k in fields) + " WHERE id=? AND lease=?",
                (*fields.values(), mid, lease),
            ).rowcount
            if not changed:
                raise KeyError(mid)
            return self._view(db.execute("SELECT * FROM monitors WHERE id=?", (mid,)).fetchone())

    def tick_due(self, max_checks=2, fetcher=None):
        if type(max_checks) is not int or not 0 <= max_checks <= 10:
            raise ValueError("Check at most ten due sources in one pass.")
        now = _stamp(_now())
        with closing(self._db()) as db:
            ids = [
                r[0]
                for r in db.execute(
                    "SELECT id FROM monitors WHERE next_due_at<=? AND "
                    "(lease_until IS NULL OR lease_until<=?) ORDER BY next_due_at,id LIMIT ?",
                    (now, now, max_checks),
                )
            ]
        results = []
        for mid in ids:
            try:
                updated = self._check(mid, fetcher, due_only=True)
            except KeyError:
                continue
            if updated:
                results.append(updated)
        return results
