"""Bounded exact excerpts from public sources; no arbitrary URL capture in SnapshotStore.

The page object is transient and must never be serialized to disk, logs, or responses.
Excerpts are exact slices of decoded text after normalizing HTML whitespace. They are
not verbatim HTML or claims verified by DeepDive. Uploaded images are attributed,
owner-permitted crops, not independently captured or verified screenshots.
"""

from contextlib import closing
from dataclasses import dataclass, field
import datetime as dt
import hashlib
import re
import sqlite3
import struct
import threading
import time
import uuid
import zlib
from pathlib import Path
from urllib.parse import urlsplit

from monitoring import fetch_public, page_url, _Visible, MonitorError

MAX_WORDS, MAX_CHARS = 25, 200
MAX_PNG = 350_000
MAX_WIDTH, MAX_HEIGHT = 1100, 440
RETENTION_DAYS, PER_SOURCE, MAX_SNAPSHOTS = 180, 12, 1000
MAX_IMAGE_BYTES = 24 * 1024 * 1024
_NETWORK = threading.BoundedSemaphore(2)
_TRUSTED_RECEIPT = object()


class SnapshotError(ValueError):
    """Safe user-facing capture errors."""


def sha(data):
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class CapturePage:
    requested_url: str
    final_url: str
    retrieved_at: str
    content_sha256: str
    normalized_text_sha256: str
    text: str = field(repr=False)
    excerpt_limit_words: int
    excerpt_limit_chars: int
    screenshot_permitted: bool
    title: str
    _receipt: object = field(repr=False, compare=False)


class _Readable(_Visible):
    """Skip explicitly hidden/non-excerptable content; distinguish blocks from inline text."""

    blocks = set(
        (
            "address article aside blockquote caption dd div dl dt fieldset figcaption figure "
            "h1 h2 h3 h4 h5 h6 hr li main ol p pre section table td th tr ul br"
        ).split()
    )

    def __init__(self):
        super().__init__()
        self.policy = []
        self.excluded = False
        self._in_title = False
        self.title_parts = []

    def handle_starttag(self, tag, attrs):
        at = dict(attrs)
        if tag == "title":
            self._in_title = True
        if tag == "meta" and (at.get("name") or "").lower() in {"robots", "googlebot", "fieldworkmonitor", "bingbot"}:
            self.policy.append(at.get("content") or "")
        if "data-nosnippet" in at:
            self.excluded = True
            attrs = list(attrs) + [("hidden", "hidden")]
        if not self.hidden and (tag in self.blocks or tag in self.skip or "data-nosnippet" in at):
            self.parts.append(" ")
        super().handle_starttag(tag, attrs)

    def handle_data(self, text):
        if self._in_title and len(self.title_parts) < 50:
            self.title_parts.append(text[:300])
        super().handle_data(text)

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        super().handle_endtag(tag)
        if not self.hidden and (tag in self.blocks or tag in self.skip):
            self.parts.append(" ")


def _normalized(value):
    return " ".join(value.split())


def _capture_url(url):
    # Hash routes identify different Javascript content not captured by a public HTTP reader.
    if isinstance(url, str) and urlsplit(url).fragment.startswith(("!", "/")):
        raise SnapshotError("This source uses a client-side route; no reliable public text capture.")
    return page_url(url)


def _policy(directives):
    text = ",".join(directives).lower()
    if re.search(r"(?<![a-z-])(?:noarchive|nosnippet|noindex|none|noai|no-ai)(?![a-z-])", text):
        raise SnapshotError("Publisher directives do not permit this evidence snapshot.")
    cap = MAX_CHARS
    for m in re.finditer(r"max-snippet\s*:\s*([^,;\s]+)", text):
        n = m[1]
        if n == "-1":
            continue
        if not n.isdecimal() or len(n) > 6:
            raise SnapshotError("Unsupported publisher excerpt limit.")
        cap = min(cap, int(n))
    if cap < 8:
        raise SnapshotError("The publisher disables usable excerpts.")
    return cap, not bool(re.search(r"\b(?:noimageindex|noimageai)\b", text))


def fetch_public_page(url):
    """Read public HTTPS/robots via monitor's pinned transport. Never read cookies or local data."""
    if not _NETWORK.acquire(blocking=False):
        raise SnapshotError("Two source reads are active. Try again after they finish.")
    try:
        return _fetch(url)
    finally:
        _NETWORK.release()


def _fetch(url):
    requested = _capture_url(url)
    try:
        final, h, raw = fetch_public(requested, _capture_url)
    except SnapshotError:
        raise
    except MonitorError as exc:
        raise SnapshotError(str(exc)) from None
    return _capture_response(requested, final, h, raw)


def _capture_response(requested, url, h, raw):
    """Normalize an already pinned, policy-checked public 200 response (trusted callers only)."""
    if re.search(r"\b(?:no-store|private)\b", ",".join(h.get_all("Cache-Control", [])), re.I) or h.get(
        "WWW-Authenticate"
    ):
        raise SnapshotError("The source is private or disallows storage.")
    try:
        body = raw.decode(h.get_content_charset() or "utf-8", "strict")
    except (LookupError, UnicodeError):
        raise SnapshotError("No reliable text decoding; no snapshot saved.") from None
    policy = h.get_all("X-Robots-Tag", [])
    title = ""
    if h.get_content_type() in ("text/html", "application/xhtml+xml"):
        if re.search(r'["\']isAccessibleForFree["\']\s*:\s*["\']?false\b', body, re.I):
            raise SnapshotError("This page indicates restricted content.")
        reader = _Readable()
        reader.feed(body)
        reader.close()
        if reader.password:
            raise SnapshotError("Sign-in pages are not eligible for source capture.")
        title = _normalized("".join(reader.title_parts))[:240]
        policy = policy + reader.policy
        text = _normalized("".join(reader.parts))
        explicitly_omitted = reader.excluded
    elif h.get_content_type() == "text/plain":
        text = _normalized(body)
        explicitly_omitted = False
    else:
        raise SnapshotError("Only public HTML and plain text are supported.")
    limit, images = _policy(policy)
    words = len(text.split())
    if words < 12:
        raise SnapshotError("Not enough public text to keep a short excerpt without copying the page.")
    stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    return CapturePage(
        requested,
        url,
        stamp,
        sha(raw),
        sha(text.encode()),
        text,
        min(MAX_WORDS, words // 4),
        min(limit, max(0, len(text) // 4)),
        images and not explicitly_omitted,
        title,
        _TRUSTED_RECEIPT,
    )


def select_excerpt(page, excerpt=None):
    """Return exact normalized text plus half-open character offsets, or reject."""
    if not isinstance(page, CapturePage) or page._receipt is not _TRUSTED_RECEIPT:
        raise SnapshotError("A trusted public retrieval is required.")
    if excerpt is None or excerpt == "":
        phrase = " ".join(page.text.split()[: page.excerpt_limit_words])
        while len(phrase) > page.excerpt_limit_chars and " " in phrase:
            phrase = phrase.rsplit(" ", 1)[0]
    elif isinstance(excerpt, str):
        if len(excerpt) > 1000:
            raise SnapshotError("The requested excerpt is too long.")
        phrase = _normalized(excerpt)
    else:
        raise SnapshotError("Excerpt must be plain text.")
    if not phrase or len(phrase) > page.excerpt_limit_chars or len(phrase.split()) > page.excerpt_limit_words:
        raise SnapshotError(
            "Choose a shorter excerpt (up to 25 words and 200 characters, or the publisher's lower limit)."
        )
    pos = page.text.find(phrase)
    if pos < 0:
        raise SnapshotError("Exact excerpt was not found in the public page text.")
    return phrase, pos, pos + len(phrase)


def _png_crop(data):
    """Decode only bounded static 8-bit PNG scanlines; strip all ancillary metadata."""
    if not isinstance(data, (bytes, bytearray)) or not 34 <= len(data) <= MAX_PNG or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise SnapshotError("Supply one cropped PNG of at most 350,000 bytes.")

    def fail():
        raise SnapshotError("Use a valid, non-animated, non-interlaced 8-bit PNG crop.")

    pos = 8
    chunks = 0
    head = pal = alpha = None
    comp = bytearray()
    done = False
    while pos + 12 <= len(data):
        n = struct.unpack(">I", data[pos : pos + 4])[0]
        kind = data[pos + 4 : pos + 8]
        chunk = bytes(data[pos + 8 : pos + 8 + n])
        if pos + 12 + n > len(data) or n > MAX_PNG:
            fail()
        crc = struct.unpack(">I", data[pos + 8 + n : pos + 12 + n])[0]
        if zlib.crc32(kind + chunk) & 0xFFFFFFFF != crc:
            fail()
        pos += 12 + n
        chunks += 1
        if chunks > 2000 or (chunks == 1 and kind != b"IHDR"):
            fail()
        if kind == b"IHDR":
            if head or n != 13:
                fail()
            head = chunk
            w, h, bits, color, compression, flt, interlace = struct.unpack(">IIBBBBB", chunk)
            if not 1 <= w <= MAX_WIDTH or not 1 <= h <= MAX_HEIGHT:
                raise SnapshotError("Crop the image to the relevant public evidence (at most 1100 × 440 pixels).")
            if bits != 8 or color not in {0, 2, 3, 4, 6} or compression or flt or interlace:
                fail()
        elif kind == b"IDAT":
            comp.extend(chunk)
        elif kind == b"PLTE":
            if pal or n < 3 or n > 768 or n % 3 or comp:
                fail()
            pal = chunk
        elif kind == b"tRNS":
            if alpha or comp or not n or n > 256:
                fail()
            alpha = chunk
        elif kind == b"IEND":
            if n or pos != len(data):
                fail()
            done = True
            break
        elif kind in {b"acTL", b"fcTL", b"fdAT"} or not (kind[0] & 32):
            fail()
    if not done or not head or not comp or color == 3 and not pal:
        fail()
    if color in {0, 4} and pal is not None:
        fail()
    if alpha is not None and not (
        (color == 0 and len(alpha) == 2)
        or (color == 2 and len(alpha) == 6)
        or (color == 3 and len(alpha) <= len(pal) // 3)
    ):
        fail()
    pitch = 1 + w * {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color]
    expected = pitch * h
    try:
        inflater = zlib.decompressobj()
        raw = inflater.decompress(bytes(comp), expected + 1)
    except zlib.error:
        fail()
    if len(raw) != expected or not inflater.eof or inflater.unused_data or any(x > 4 for x in raw[::pitch]):
        fail()

    def pack(k, v):
        return struct.pack(">I", len(v)) + k + v + struct.pack(">I", zlib.crc32(k + v) & 0xFFFFFFFF)

    clean = b"\x89PNG\r\n\x1a\n" + pack(b"IHDR", head)
    if pal is not None:
        clean += pack(b"PLTE", pal)
    if alpha is not None:
        clean += pack(b"tRNS", alpha)
    clean += pack(b"IDAT", zlib.compress(raw)) + pack(b"IEND", b"")
    if len(clean) > MAX_PNG:
        raise SnapshotError("The cropped image exceeds the storage limit after metadata removal.")
    return clean, w, h


_SCHEMA = """
CREATE TABLE IF NOT EXISTS sn_sequence (source_id TEXT PRIMARY KEY, last_version INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sn_snapshot (
 id TEXT PRIMARY KEY, source_id TEXT NOT NULL, url TEXT NOT NULL, final_url TEXT NOT NULL, version INTEGER NOT NULL,
 retrieved_at TEXT NOT NULL, captured_epoch INTEGER NOT NULL, content_sha256 TEXT NOT NULL, normalized_text_sha256 TEXT NOT NULL,
 excerpt TEXT NOT NULL, excerpt_sha256 TEXT NOT NULL, excerpt_start INTEGER NOT NULL, excerpt_end INTEGER NOT NULL,
 selection TEXT NOT NULL, image_allowed INTEGER NOT NULL, UNIQUE(source_id,version));
CREATE INDEX IF NOT EXISTS sn_source ON sn_snapshot(source_id,version DESC);
CREATE INDEX IF NOT EXISTS sn_age ON sn_snapshot(captured_epoch);
CREATE TABLE IF NOT EXISTS sn_crop(snapshot_id TEXT PRIMARY KEY REFERENCES sn_snapshot(id) ON DELETE CASCADE, attached_at TEXT NOT NULL,
 sha256 TEXT NOT NULL,width INTEGER NOT NULL,height INTEGER NOT NULL,image BLOB NOT NULL);
"""
_FIELDS = """s.id,s.source_id,s.url,s.final_url,s.version,s.retrieved_at,s.content_sha256,s.normalized_text_sha256,
 s.excerpt,s.excerpt_sha256,s.excerpt_start,s.excerpt_end,s.selection,s.image_allowed,
 c.sha256 AS screenshot_sha256,c.width,c.height,c.attached_at AS screenshot_attached_at"""
_VIEW = "SELECT " + _FIELDS + " FROM sn_snapshot s LEFT JOIN sn_crop c ON c.snapshot_id=s.id "


class SnapshotStore:
    def __init__(self, data_dir, evidence):
        self.evidence = evidence
        folder = Path(data_dir)
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / "source-snapshots.sqlite3"
        with closing(self._db()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(_SCHEMA)
            with db:
                self._purge(db)

    def _db(self):
        db = sqlite3.connect(str(self.path), timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA secure_delete=ON")
        return db

    def _source(self, source_id):
        if not isinstance(source_id, str) or not re.fullmatch(r"[a-f0-9]{32}", source_id):
            raise KeyError("Select a source already in the evidence library.")
        return _capture_url(self.evidence.source_detail(source_id)["url"])

    @staticmethod
    def _purge(db):
        db.execute("DELETE FROM sn_snapshot WHERE captured_epoch<?", (int(time.time()) - RETENTION_DAYS * 86400,))
        db.execute(
            "DELETE FROM sn_snapshot WHERE id IN (SELECT id FROM sn_snapshot ORDER BY captured_epoch DESC,rowid DESC LIMIT -1 OFFSET ?)",
            (MAX_SNAPSHOTS,),
        )

    @staticmethod
    def _view(r):
        if r is None:
            raise KeyError("Snapshot not found or outside retention.")
        x = dict(r)
        x["screenshot_permitted"] = bool(x.pop("image_allowed"))
        x.update(
            provenance="public_page_exact_normalized_text",
            verbatim=True,
            offset_basis="Unicode characters in whitespace-normalized, decoded public text; end exclusive",
            screenshot_available=bool(x["screenshot_sha256"]),
            screenshot_provenance="user_supplied_permitted_crop_unverified" if x["screenshot_sha256"] else None,
            retention_days=RETENTION_DAYS,
        )
        return x

    def capture(self, source_id, excerpt=None, consent=False):
        if consent is not True:
            raise SnapshotError("Confirm a public page read before saving an excerpt.")
        url = self._source(source_id)
        return self.record_retrieved(source_id, fetch_public_page(url), excerpt)

    def record_retrieved(self, source_id, page, excerpt=None):
        """Only internal use: successfully retrieved, transient page from this process."""
        url = self._source(source_id)
        phrase, start, end = select_excerpt(page, excerpt)
        if page.requested_url != url:
            raise SnapshotError("The retrieved page does not belong to this ledger source.")
        with closing(self._db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._purge(db)
            # Prevent reconstructing a page through repeated, different excerpt selections,
            # even if transport-only HTML changed or the same visible page reappears.
            previous = db.execute(
                _VIEW
                + "WHERE s.source_id=? AND s.final_url=? AND s.normalized_text_sha256=? ORDER BY s.version DESC LIMIT 1",
                (source_id, page.final_url, page.normalized_text_sha256),
            ).fetchone()
            # A publisher may tighten the snippet or image limit without changing the
            # visible article. Never report an old, less restricted version as a new capture.
            selection = "user_exact" if excerpt else "first_visible_words"
            if previous is not None:
                old = previous["excerpt"]
                old_allowed = len(old) <= page.excerpt_limit_chars and len(old.split()) <= page.excerpt_limit_words
                if old_allowed:
                    if excerpt and phrase != old:
                        raise SnapshotError(
                            "This page version already has a retained excerpt. Additional excerpts are not archived."
                        )
                    phrase, start, end, selection = (
                        previous[k] for k in ("excerpt", "excerpt_start", "excerpt_end", "selection")
                    )
                else:
                    if excerpt:
                        if phrase not in old:
                            raise SnapshotError("A shorter excerpt must come from the original retained passage.")
                    else:
                        phrase = " ".join(old.split()[: page.excerpt_limit_words])
                        while len(phrase) > page.excerpt_limit_chars and " " in phrase:
                            phrase = phrase.rsplit(" ", 1)[0]
                    phrase, start, end = select_excerpt(page, phrase)
                    selection = "publisher_limited"
            latest = db.execute(_VIEW + "WHERE s.source_id=? ORDER BY s.version DESC LIMIT 1", (source_id,)).fetchone()
            if (
                latest is not None
                and latest["final_url"] == page.final_url
                and latest["normalized_text_sha256"] == page.normalized_text_sha256
                and latest["excerpt"] == phrase
                and bool(latest["image_allowed"]) == page.screenshot_permitted
            ):
                return {**self._view(latest), "deduplicated": True}
            db.execute(
                "INSERT INTO sn_sequence VALUES(?,1) ON CONFLICT(source_id) DO UPDATE SET last_version=last_version+1",
                (source_id,),
            )
            v = db.execute("SELECT last_version FROM sn_sequence WHERE source_id=?", (source_id,)).fetchone()[0]
            sid = uuid.uuid4().hex
            db.execute(
                "INSERT INTO sn_snapshot VALUES(" + ",".join("?" * 15) + ")",
                (
                    sid,
                    source_id,
                    url,
                    page.final_url,
                    v,
                    page.retrieved_at,
                    int(time.time()),
                    page.content_sha256,
                    page.normalized_text_sha256,
                    phrase,
                    sha(phrase.encode()),
                    start,
                    end,
                    selection,
                    int(page.screenshot_permitted),
                ),
            )
            db.execute(
                "DELETE FROM sn_snapshot WHERE id IN (SELECT id FROM sn_snapshot WHERE source_id=? ORDER BY version DESC LIMIT -1 OFFSET ?)",
                (source_id, PER_SOURCE),
            )
            self._purge(db)
            return {**self._view(db.execute(_VIEW + "WHERE s.id=?", (sid,)).fetchone()), "deduplicated": False}

    def history(self, source_id):
        # Metadata still accessible for historical sources whose URLs cannot be retrieved.
        self.evidence.source_detail(source_id)
        with closing(self._db()) as db, db:
            self._purge(db)
            return [
                self._view(r) for r in db.execute(_VIEW + "WHERE s.source_id=? ORDER BY s.version DESC", (source_id,))
            ]

    def detail(self, snapshot_id):
        with closing(self._db()) as db, db:
            self._purge(db)
            return self._view(db.execute(_VIEW + "WHERE s.id=?", (snapshot_id,)).fetchone())

    def attach_screenshot(self, snapshot_id, png_bytes, rights_confirmed=False, public_source_confirmed=False):
        if rights_confirmed is not True or public_source_confirmed is not True:
            raise SnapshotError(
                "Confirm rights to reproduce this crop and that it shows only the public source, with no private content."
            )
        clean, w, h = _png_crop(png_bytes)
        digest = sha(clean)
        with closing(self._db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._purge(db)
            row = self._view(db.execute(_VIEW + "WHERE s.id=?", (snapshot_id,)).fetchone())
            if not row["screenshot_permitted"]:
                raise SnapshotError("The publisher restricts capture of images or page regions.")
            if row["screenshot_available"]:
                if row["screenshot_sha256"] == digest:
                    return row
                raise SnapshotError("Snapshots are immutable; an existing crop cannot be replaced.")
            used = db.execute("SELECT coalesce(sum(length(image)),0) FROM sn_crop").fetchone()[0]
            if used + len(clean) > MAX_IMAGE_BYTES:
                raise SnapshotError("The local crop budget is full.")
            stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
            db.execute("INSERT INTO sn_crop VALUES(?,?,?,?,?,?)", (snapshot_id, stamp, digest, w, h, clean))
            return self._view(db.execute(_VIEW + "WHERE s.id=?", (snapshot_id,)).fetchone())

    def screenshot(self, snapshot_id):
        with closing(self._db()) as db, db:
            self._purge(db)
            r = db.execute("SELECT image FROM sn_crop WHERE snapshot_id=?", (snapshot_id,)).fetchone()
            if r is None:
                raise KeyError("No permitted crop is stored.")
            return bytes(r["image"])
