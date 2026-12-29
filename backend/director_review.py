"""Append-only local human review overlay; no network, model input, exports or fact mutation.

Only callers explicitly displaying local reviews should call list/record. Never place these
notes inside a Director job, report, browser request to a third party or provider prompt.
The Director and review stores use a single SQLite transaction for the revision check and
insert; no source job is written. The supplied job object is not an authority for claim IDs.
"""

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import json
import re
import sqlite3
import unicodedata
import uuid

STATUSES = ("confirmed_by_user", "disputed", "needs_review")
NOTE_CHARS = 1200
NOTE_BYTES = 4096
NOTICE = "Human reviews are local annotations for one report version. They do not change the source evidence, automated claim state, or independent corroboration."
_SCHEMA = """
CREATE TABLE IF NOT EXISTS review_event(
 sequence INTEGER PRIMARY KEY AUTOINCREMENT,id TEXT NOT NULL UNIQUE,job_id TEXT NOT NULL,claim_id TEXT NOT NULL,
 revision INTEGER NOT NULL CHECK(revision>0),report_hash TEXT NOT NULL,status TEXT NOT NULL CHECK(status IN ('confirmed_by_user','disputed','needs_review')),
 note TEXT NOT NULL,created_at TEXT NOT NULL,field TEXT NOT NULL,claim_state TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS review_job_history ON review_event(job_id,sequence DESC);
CREATE INDEX IF NOT EXISTS review_claim_version ON review_event(job_id,revision,report_hash,claim_id,sequence DESC);
CREATE TRIGGER IF NOT EXISTS cannot_edit_human_review BEFORE UPDATE ON review_event BEGIN SELECT RAISE(ABORT,'Human review events are immutable'); END;
CREATE TRIGGER IF NOT EXISTS cannot_delete_human_review BEFORE DELETE ON review_event BEGIN SELECT RAISE(ABORT,'Human review events are immutable'); END;
"""


class StaleReviewError(ValueError):
    pass


def _note(v):
    if not isinstance(v, str):
        raise ValueError("Human review note must be plain text.")
    v = v.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(v) > NOTE_CHARS or any(unicodedata.category(c).startswith("C") and c not in "\n\t" for c in v):
        raise ValueError("Use a local note of at most 1,200 characters without hidden controls.")
    if len(v.encode("utf-8")) > NOTE_BYTES:
        raise ValueError("Human review notes are limited to 4,096 UTF-8 bytes.")
    return v


def _jid(job):
    value = job.get("id") if isinstance(job, dict) else job
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{32}", value):
        raise KeyError("Unknown director job.")
    return value


def _binding(rev, digest):
    if (
        type(rev) != int
        or not 1 <= rev < 2**63
        or not isinstance(digest, str)
        or not re.fullmatch(r"[a-f0-9]{64}", digest)
    ):
        raise ValueError("Provide the displayed report revision and exact report hash.")


def _claim_id(c):
    return isinstance(c, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", c) is not None


def _entry(row, authority):
    result = dict(row)
    result["claim_still_present"] = result["claim_id"] in authority["claims"]
    result["stale"] = (
        result["revision"] != authority["revision"]
        or result["report_hash"] != authority["report_hash"]
        or not result["claim_still_present"]
    )
    return result


class ReviewStore:
    def __init__(self, data_dir):
        root = Path(data_dir).expanduser().resolve()
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = root / "director-human-reviews.sqlite3"
        self.director = root / "research-director.sqlite3"
        with closing(sqlite3.connect(str(self.path), timeout=8)) as db:
            db.executescript(_SCHEMA)
        self.path.chmod(0o600)

    def _db(self, write=False):
        # Never create a missing Director DB or accept an arbitrary database path from a request.
        if not self.director.is_file():
            raise KeyError("No persisted director job is available.")
        db = sqlite3.connect(
            self.director.as_uri() + ("?mode=rw" if write else "?mode=ro"), uri=True, timeout=8, isolation_level=None
        )
        db.row_factory = sqlite3.Row
        try:
            db.execute("ATTACH DATABASE ? AS overlay", (self.path.as_uri() + ("?mode=rw" if write else "?mode=ro"),))
            if write:

                def auth(action, _a, _b, dbname, _trigger):
                    if dbname == "main" and action in (
                        sqlite3.SQLITE_INSERT,
                        sqlite3.SQLITE_UPDATE,
                        sqlite3.SQLITE_DELETE,
                    ):
                        return sqlite3.SQLITE_DENY
                    return sqlite3.SQLITE_OK

                db.set_authorizer(auth)
            # A RESERVED lock prevents concurrent Director revision commits while inserting a review.
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            return db
        except Exception:
            db.close()
            raise

    @staticmethod
    def _authority(db, jid):
        rec = db.execute("SELECT body FROM main.research_job WHERE id=?", (jid,)).fetchone()
        if rec is None:
            raise KeyError("Unknown director job.")
        data = json.loads(rec[0])
        rev = data.get("revision")
        d = data.get("report_hash")
        _binding(rev, d)
        if data.get("id") != jid or not isinstance(data.get("claims"), list):
            raise ValueError("Director report identity is unresolved.")
        cls = {}
        for c in data["claims"]:
            if not isinstance(c, dict) or not _claim_id(c.get("id")) or c["id"] in cls:
                raise ValueError("Director claim identity is ambiguous.")
            cls[c["id"]] = c
        return {"revision": rev, "report_hash": d, "claims": cls}

    def list(self, job, *, before=None, limit=100):
        jid = _jid(job)
        if type(limit) != int or not 1 <= limit <= 200:
            raise ValueError("Request 1–200 history events per page.")
        if before is not None and (type(before) != int or not 1 <= before < 2**63):
            raise ValueError("Invalid history cursor.")
        with closing(self._db()) as db, db:
            a = self._authority(db, jid)
            v = (jid, a["revision"], a["report_hash"])
            rows = db.execute(
                """SELECT * FROM overlay.review_event WHERE sequence IN(
                  SELECT max(sequence) FROM overlay.review_event WHERE job_id=? AND revision=? AND report_hash=? GROUP BY claim_id)
                  ORDER BY sequence DESC""",
                v,
            ).fetchall()
            current = [e for e in (_entry(r, a) for r in rows) if not e["stale"]]
            items = db.execute(
                "SELECT * FROM overlay.review_event WHERE job_id=? AND sequence<? ORDER BY sequence DESC LIMIT ?",
                (jid, before or 2**63 - 1, limit + 1),
            ).fetchall()
            total = db.execute("SELECT count(*) FROM overlay.review_event WHERE job_id=?", (jid,)).fetchone()[0]
            current_count = sum(
                row[1]
                for row in db.execute(
                    "SELECT claim_id,count(*) FROM overlay.review_event WHERE job_id=? AND revision=? AND report_hash=? GROUP BY claim_id",
                    v,
                )
                if row[0] in a["claims"]
            )
            more = len(items) > limit
            hist = [_entry(r, a) for r in items[:limit]]
            return {
                "job_id": jid,
                "revision": v[1],
                "report_hash": v[2],
                "current": current,
                "history": hist,
                "stale_count": total - current_count,
                "reviewed_current": len(current),
                "total_history": total,
                "has_more": more,
                "next_before": hist[-1]["sequence"] if more else None,
                "note": NOTICE,
            }

    def record(self, job, claim_id, revision, report_hash, status, note="", consent=False):
        if consent is not True:
            raise ValueError("Use Save human review to append this local note.")
        jid = _jid(job)
        _binding(revision, report_hash)
        if not _claim_id(claim_id):
            raise KeyError("Unknown claim.")
        if not isinstance(status, str) or status not in STATUSES:
            raise ValueError("Invalid human review status.")
        note = _note(note)
        with closing(self._db(write=True)) as db, db:
            a = self._authority(db, jid)
            if a["revision"] != revision or a["report_hash"] != report_hash:
                raise StaleReviewError("This report has changed. Refresh and review the current claim before saving.")
            c = a["claims"].get(claim_id)
            if c is None:
                raise KeyError("Claim does not belong to this report revision.")
            previous = db.execute(
                "SELECT * FROM overlay.review_event WHERE job_id=? AND claim_id=? AND revision=? AND report_hash=? ORDER BY sequence DESC LIMIT 1",
                (jid, claim_id, revision, report_hash),
            ).fetchone()
            if previous is not None and previous["status"] == status and previous["note"] == note:
                return {**_entry(previous, a), "deduplicated": True}
            uid = uuid.uuid4().hex
            stamp = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
            db.execute(
                """INSERT INTO overlay.review_event(id,job_id,claim_id,revision,report_hash,status,note,created_at,field,claim_state)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (
                    uid,
                    jid,
                    claim_id,
                    revision,
                    report_hash,
                    status,
                    note,
                    stamp,
                    str(c.get("field", "unknown"))[:100],
                    str(c.get("state", "unknown"))[:32],
                ),
            )
            row = db.execute("SELECT * FROM overlay.review_event WHERE id=?", (uid,)).fetchone()
            return {**_entry(row, a), "deduplicated": False}
