"""Local source and claim memory. No requests, model calls, or automatic verification."""

import hashlib
import json
import re
import sqlite3
from collections import defaultdict
from contextlib import contextmanager
from decimal import Decimal
from itertools import combinations
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKERS = {"fbclid", "gclid", "dclid", "msclkid", "mc_cid", "mc_eid"}
REVIEW = {"unreviewed", "confirmed", "needs_review", "disputed"}
STATES = {"unknown", "estimated", "verified"}


def dump(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def key(*parts):
    return hashlib.sha256(dump(parts).encode()).hexdigest()[:32]


def canonical_url(raw):
    if not isinstance(raw, str) or not raw.strip() or any(ord(c) < 32 for c in raw):
        raise ValueError("Invalid source URL")
    p = urlsplit(raw.strip())
    if p.scheme.lower() not in ("http", "https") or not p.hostname or p.username is not None or p.password is not None:
        raise ValueError("Source URL must be an http(s) URL without credentials")
    host = p.hostname.lower()
    if ":" in host:
        host = "[" + host + "]"
    if p.port is not None and (p.scheme.lower(), p.port) not in {("http", 80), ("https", 443)}:
        host += ":" + str(p.port)
    # Preserve ordered/repeated functional query parameters. Do not merge domains,
    # http/https or path case. Ignore ordinary fragment navigation, retain hash routes.
    params = [
        (k, v)
        for k, v in parse_qsl(p.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKERS
    ]
    fragment = p.fragment if p.fragment.startswith(("/", "!")) else ""
    return urlunsplit((p.scheme.lower(), host, p.path or "/", urlencode(params), fragment))


def _period(period):
    s = " ".join(str(period or "").upper().split())
    # No fuzzy comparison of 'current', retrieval windows, or unexplained fiscal periods.
    if re.fullmatch(
        r"(?:\d{4}(?:-\d{2}(?:-\d{2})?)?|FY\s*\d{4}(?:[-/]\d{2,4})?|FY ENDED \d{4}-\d{2}-\d{2}|Q[1-4]\s+\d{4})", s
    ):
        return s.replace("FY ", "FY")
    return None


def _measure(field, fact):
    """Only disjoint, like-for-like values qualify. Narrative values are never parsed."""
    if field not in {"established", "headcount", "revenue", "funding", "users_reach"} or fact["state"] == "unknown":
        return None
    rg = fact.get("range")
    if isinstance(rg, dict) and rg.get("unit") and all(type(rg.get(k)) in (float, int) for k in ("low", "high")):
        lo, hi = Decimal(str(rg["low"])), Decimal(str(rg["high"]))
        if lo.is_finite() and hi.is_finite() and lo <= hi:
            return (rg["unit"].strip().casefold(), lo, hi)
        return None
    v = str(fact.get("value") or "").strip().lower()
    num = r"(\d+(?:,\d{3})*(?:\.\d+)?)"
    if field == "established" and re.fullmatch(r"(?:18|19|20)\d{2}", v):
        return ("founding year", Decimal(v), Decimal(v))
    if field == "headcount":
        m = re.fullmatch(num + r"(?:\s+(employees|fte|people))?", v)
        if m:
            n = Decimal(m[1].replace(",", ""))
            return ((m[2] or "employees"), n, n)
    if field == "users_reach":
        m = re.fullmatch(
            num
            + r"\s+(monthly active users|daily active users|registered accounts|registered users|paying customers|subscribers)",
            v,
        )
        if m:
            n = Decimal(m[1].replace(",", ""))
            return (m[2], n, n)
    if field in {"revenue", "funding"}:
        # Require currency AND financial basis to avoid comparing ARR to revenue,
        # or a single round to all-time funding. Never convert between currencies.
        m = re.fullmatch(
            r"(usd|eur|gbp|inr)\s+"
            + num
            + r"(?:\s+(thousand|million|billion))?\s+(annual revenue|arr|total funding|round funding)",
            v,
        )
        if m:
            n = (
                Decimal(m[2].replace(",", ""))
                * {None: 1, "thousand": 1000, "million": 1000000, "billion": 1000000000}[m[3]]
            )
            return (m[1] + " " + m[4], n, n)
    return None


SCHEMA = """
CREATE TABLE IF NOT EXISTS report (id TEXT PRIMARY KEY, company TEXT NOT NULL, as_of TEXT NOT NULL, status TEXT NOT NULL, digest TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS entity (id TEXT PRIMARY KEY, name TEXT NOT NULL, domain TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS membership (run_id TEXT REFERENCES report(id), entity_id TEXT REFERENCES entity(id), PRIMARY KEY(run_id,entity_id));
CREATE TABLE IF NOT EXISTS source (id TEXT PRIMARY KEY,url TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS observation (oid TEXT PRIMARY KEY, source_id TEXT REFERENCES source(id), run_id TEXT REFERENCES report(id), local_id TEXT NOT NULL, original_url TEXT NOT NULL, kind TEXT NOT NULL, observed_on TEXT, retrieved_on TEXT, observation TEXT NOT NULL, active INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS obs_run ON observation(run_id,active);
CREATE INDEX IF NOT EXISTS obs_source ON observation(source_id);
CREATE TABLE IF NOT EXISTS claim (id TEXT PRIMARY KEY, run_id TEXT REFERENCES report(id), entity_id TEXT REFERENCES entity(id), field TEXT NOT NULL, state TEXT NOT NULL, value_json TEXT NOT NULL, period TEXT, reason TEXT, fact_json TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS claim_run ON claim(run_id);
CREATE INDEX IF NOT EXISTS claim_entity_field ON claim(entity_id,field);
CREATE TABLE IF NOT EXISTS link (claim_id TEXT REFERENCES claim(id) ON DELETE CASCADE, oid TEXT REFERENCES observation(oid), ordinal INTEGER NOT NULL, PRIMARY KEY(claim_id,oid));
CREATE TABLE IF NOT EXISTS review (claim_id TEXT PRIMARY KEY REFERENCES claim(id) ON DELETE CASCADE, status TEXT NOT NULL,note TEXT NOT NULL);
"""
CLAIMS = """SELECT c.*,e.name AS company FROM claim c JOIN entity e ON e.id=c.entity_id """
OBS = """SELECT o.*,s.id,s.url FROM observation o JOIN source s ON s.id=o.source_id """


class EvidenceStore:
    def __init__(self, data_dir):
        folder = Path(data_dir)
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / "evidence.sqlite3"
        with self._db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(str(self.path), timeout=12)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    def sync(self, runs_dir):
        tally = dict(imported=0, unchanged=0, skipped=0, errors=[])
        for folder in sorted(Path(runs_dir).glob("*")):
            if not folder.is_dir() or folder.is_symlink():
                continue
            j, p = folder / "job.json", folder / "dossier.json"
            try:
                if j.is_symlink() or p.is_symlink() or not j.is_file():
                    tally["skipped"] += 1
                    continue
                job = json.loads(j.read_bytes())
                # Other workflows also produce dossier.json but have a different evidence contract.
                if job.get("state") != "ready" or job.get("kind", "competitor") != "competitor":
                    tally["skipped"] += 1
                    continue
                raw = p.read_bytes()
                digest = hashlib.sha256(raw).hexdigest()
                with self._db() as db:
                    # Serialize fingerprint check + replacement across concurrent requests.
                    db.execute("BEGIN IMMEDIATE")
                    if not p.is_file():  # deleted since it was read
                        continue
                    old = db.execute("SELECT digest FROM report WHERE id=?", (folder.name,)).fetchone()
                    if old is not None and old["digest"] == digest:
                        tally["unchanged"] += 1
                        continue
                    self._import(db, folder.name, digest, json.loads(raw))
                tally["imported"] += 1
            except (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error) as exc:
                tally["errors"].append({"run_id": folder.name, "error": str(exc)})
        return tally

    def forget(self, run_id):
        """Drop what a deleted report put here: its claims, reviews and notes, and what only it cited."""
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM claim WHERE run_id=?", (run_id,))
            db.execute("DELETE FROM observation WHERE run_id=?", (run_id,))
            db.execute("DELETE FROM membership WHERE run_id=?", (run_id,))
            db.execute("DELETE FROM report WHERE id=?", (run_id,))
            db.execute("DELETE FROM entity WHERE id NOT IN (SELECT entity_id FROM membership)")
            db.execute("DELETE FROM source WHERE id NOT IN (SELECT source_id FROM observation)")

    def _import(self, db, rid, digest, dossier):
        s = dossier["scope"]
        if dossier["status"] not in {"complete", "partial"} or not s["company"]:
            raise ValueError("Unsupported report status or empty company")
        db.execute(
            "INSERT INTO report VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET company=excluded.company,as_of=excluded.as_of,status=excluded.status,digest=excluded.digest",
            (rid, s["company"], s["as_of"], dossier["status"], digest),
        )
        db.execute("DELETE FROM membership WHERE run_id=?", (rid,))
        db.execute("UPDATE observation SET active=0 WHERE run_id=?", (rid,))
        refs = {}
        for item in dossier["evidence"]:
            local = item["id"]
            if not isinstance(local, str) or not local or local in refs:
                raise ValueError("Duplicate or invalid evidence ID")
            url = canonical_url(item["url"])
            sid = key("source", url)
            oid = key("observation", rid, local, item)
            refs[local] = oid
            db.execute("INSERT OR IGNORE INTO source VALUES(?,?)", (sid, url))
            db.execute(
                "INSERT INTO observation VALUES(?,?,?,?,?,?,?,?,?,1) ON CONFLICT(oid) DO UPDATE SET active=1",
                (
                    oid,
                    sid,
                    rid,
                    local,
                    item["url"],
                    item["kind"],
                    item.get("observed_on"),
                    item.get("retrieved_on"),
                    item["observation"],
                ),
            )
        old_ids = {row[0] for row in db.execute("SELECT id FROM claim WHERE run_id=?", (rid,))}
        entities = set()
        for company in [dossier["target"]] + dossier["peers"]:
            name = company["name"].strip()
            raw_domain = company["official_domain"].strip()
            u = urlsplit(canonical_url(raw_domain if "://" in raw_domain else "https://" + raw_domain))
            domain = u.hostname
            if domain.startswith("www."):
                domain = domain[4:]
            # Both name + domain distinguish subsidiaries and similarly named unrelated entities;
            # ambiguous aliases are deliberately not merged.
            eid = key("entity", " ".join(name.casefold().split()), domain)
            if not name or eid in entities:
                raise ValueError("Duplicate or empty entity")
            entities.add(eid)
            db.execute("INSERT OR IGNORE INTO entity VALUES(?,?,?)", (eid, name, domain))
            db.execute("INSERT INTO membership VALUES(?,?)", (rid, eid))
            for field, fact in company["facts"].items():
                if fact["state"] not in STATES:
                    raise ValueError("Unknown fact state")
                local_ids = list(dict.fromkeys(fact.get("evidence_ids", [])))
                if any(i not in refs for i in local_ids):
                    raise ValueError("Unresolved evidence ID for " + field)
                if fact["state"] in {"verified", "estimated"} and not local_ids:
                    raise ValueError("Missing evidence for " + field)
                ordered = [refs[i] for i in local_ids]
                cid = key("claim", rid, eid, field, fact, ordered)
                old_ids.discard(cid)
                db.execute(
                    "INSERT OR IGNORE INTO claim VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        cid,
                        rid,
                        eid,
                        field,
                        fact["state"],
                        dump(fact.get("value")),
                        fact.get("period"),
                        fact.get("reason"),
                        dump(fact),
                    ),
                )
                db.executemany(
                    "INSERT OR IGNORE INTO link VALUES(?,?,?)", [(cid, oid, i) for i, oid in enumerate(ordered)]
                )
        db.executemany("DELETE FROM claim WHERE id=?", [(cid,) for cid in old_ids])

    @staticmethod
    def _obs(row):
        return {
            **{
                k: row[k]
                for k in (
                    "id",
                    "url",
                    "run_id",
                    "local_id",
                    "original_url",
                    "kind",
                    "observed_on",
                    "retrieved_on",
                    "observation",
                )
            },
            "snapshot_id": row["oid"],
            "snapshot_kind": "research_observation",
            "active": bool(row["active"]),
            "verbatim": False,
        }

    def _claim(self, db, row):
        cid = row["id"]
        sources = [
            self._obs(r)
            for r in db.execute(OBS + " JOIN link l ON l.oid=o.oid WHERE l.claim_id=? ORDER BY l.ordinal", (cid,))
        ]
        rev = db.execute("SELECT status,note FROM review WHERE claim_id=?", (cid,)).fetchone()
        fact = json.loads(row["fact_json"])
        return {
            **{k: row[k] for k in ("id", "run_id", "entity_id", "company", "field", "state", "period", "reason")},
            "value": fact.get("value"),
            "quote": fact.get("quote"),
            "check": fact.get("check"),
            "method": fact.get("method"),
            "range": fact.get("range"),
            "confidence": fact.get("confidence"),
            "evidence_ids": [x["local_id"] for x in sources],
            "sources": sources,
            "review": dict(rev) if rev else None,
        }

    @staticmethod
    def _companies(db):
        return [
            dict(r)
            for r in db.execute("""SELECT e.id,e.name,e.domain,
          (SELECT count(*) FROM membership m WHERE m.entity_id=e.id) report_count,
          (SELECT count(*) FROM claim c WHERE c.entity_id=e.id) claim_count
          FROM entity e WHERE EXISTS(SELECT 1 FROM membership m WHERE m.entity_id=e.id) ORDER BY e.name COLLATE NOCASE""")
        ]

    def list_companies(self):
        with self._db() as db:
            return self._companies(db)

    def _conflicts(self, db, rid=None):
        groups = defaultdict(list)
        sql = CLAIMS + "WHERE c.state!='unknown'"
        args = ()
        if rid is not None:
            sql += " AND c.entity_id IN (SELECT entity_id FROM membership WHERE run_id=?)"
            args = (rid,)
        for r in db.execute(sql, args):
            p = _period(r["period"])
            if p is None:
                continue
            measure = _measure(r["field"], json.loads(r["fact_json"]))
            if measure is not None:
                groups[(r["entity_id"], r["field"], p, measure[0])].append((r, measure[1], measure[2]))
        out = []
        for (eid, field, p, unit), vals in groups.items():
            for (a, alo, ahi), (b, blo, bhi) in combinations(vals, 2):
                if a["run_id"] == b["run_id"] or rid is not None and rid not in (a["run_id"], b["run_id"]):
                    continue
                if ahi >= blo and bhi >= alo:
                    continue
                out.append(
                    {
                        "entity_id": eid,
                        "company": a["company"],
                        "field": field,
                        "period": p,
                        "unit": unit,
                        "claims": [
                            {k: v for k, v in self._claim(db, r).items() if k not in {"sources"}} for r in (a, b)
                        ],
                        "status": "potential",
                    }
                )
        return out

    def report_evidence(self, run_id):
        with self._db() as db:
            r = db.execute("SELECT id AS run_id,company,as_of,status FROM report WHERE id=?", (run_id,)).fetchone()
            if not r:
                raise KeyError("Unknown report")
            return {
                **dict(r),
                "claims": [
                    self._claim(db, x) for x in db.execute(CLAIMS + "WHERE c.run_id=? ORDER BY c.rowid", (run_id,))
                ],
                "sources": [
                    self._obs(x)
                    for x in db.execute(OBS + " WHERE o.run_id=? AND o.active=1 ORDER BY o.rowid", (run_id,))
                ],
                "conflicts": self._conflicts(db, run_id),
            }

    def source_detail(self, source_id):
        with self._db() as db:
            r = db.execute("SELECT * FROM source WHERE id=?", (source_id,)).fetchone()
            if not r:
                raise KeyError("Unknown source")
            return {
                **dict(r),
                "observations": [
                    self._obs(x)
                    for x in db.execute(
                        OBS + " WHERE o.source_id=? ORDER BY o.retrieved_on DESC,o.rowid DESC", (source_id,)
                    )
                ],
                "claims": [
                    self._claim(db, x)
                    for x in db.execute(
                        CLAIMS
                        + "WHERE EXISTS (SELECT 1 FROM link l JOIN observation o ON l.oid=o.oid WHERE l.claim_id=c.id AND o.source_id=?) ORDER BY c.rowid",
                        (source_id,),
                    )
                ],
            }

    def review(self, claim_id, status, note=""):
        if not isinstance(status, str) or status not in REVIEW or not isinstance(note, str) or len(note) > 4000:
            raise ValueError("Unknown review status or invalid note (4000 characters maximum)")
        with self._db() as db:
            if not db.execute("SELECT 1 FROM claim WHERE id=?", (claim_id,)).fetchone():
                raise KeyError("Unknown claim")
            db.execute(
                "INSERT INTO review VALUES(?,?,?) ON CONFLICT(claim_id) DO UPDATE SET status=excluded.status,note=excluded.note",
                (claim_id, status, note),
            )
        return {"claim_id": claim_id, "status": status, "note": note}

    def search(self, query):
        text = str(query or "").strip().lower()
        if not text:
            return {"companies": [], "claims": [], "sources": []}
        if len(text) > 500:
            raise ValueError("Search is limited to 500 characters")
        with self._db() as db:
            companies = [x for x in self._companies(db) if text in (x["name"] + " " + x["domain"]).casefold()][:100]
            claims = [
                self._claim(db, x)
                for x in db.execute(
                    CLAIMS
                    + "WHERE instr(lower(e.name||' '||c.field||' '||c.value_json||' '||ifnull(c.reason,'')),?)>0 ORDER BY c.rowid LIMIT 100",
                    (text,),
                )
            ]
            sources = [
                dict(x)
                for x in db.execute(
                    """SELECT s.id,s.url,count(o.oid) AS observation_count
                FROM source s JOIN observation o ON o.source_id=s.id WHERE o.active=1 GROUP BY s.id
                HAVING max(instr(lower(s.url||' '||o.observation),?))>0 ORDER BY s.url LIMIT 100""",
                    (text,),
                )
            ]
            return {"companies": companies, "claims": claims, "sources": sources}

    def stats(self):
        with self._db() as db:
            return {
                "reports": db.execute("SELECT count(*) FROM report").fetchone()[0],
                "companies": len(self._companies(db)),
                "sources": db.execute("SELECT count(*) FROM source").fetchone()[0],
                "observations": db.execute("SELECT count(*) FROM observation").fetchone()[0],
                "claims": db.execute("SELECT count(*) FROM claim").fetchone()[0],
                "reviewed": db.execute("SELECT count(*) FROM review WHERE status!='unreviewed'").fetchone()[0],
                "potential_conflicts": len(self._conflicts(db)),
            }
