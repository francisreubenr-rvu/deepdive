"""Offline change inbox. Source changes are not verdicts about related claims."""

import json
from contextlib import closing
from pathlib import Path
import sqlite3

from evidence import canonical_url
from fieldwork_slides import presentation_pptx, change_pptx  # noqa: F401, workbench reaches both through here


def install_archive(db):
    """Called during MonitorStore initialization. Event and snapshot share a commit."""
    db.execute("""CREATE TABLE IF NOT EXISTS monitor_changes (
        id TEXT PRIMARY KEY, monitor_id TEXT NOT NULL, url TEXT NOT NULL, label TEXT NOT NULL,
        from_at TEXT NOT NULL, to_at TEXT NOT NULL, before TEXT NOT NULL, after TEXT NOT NULL,
        summary TEXT NOT NULL, reviewed INTEGER NOT NULL DEFAULT 0, UNIQUE(monitor_id,to_at))""")
    db.execute("CREATE INDEX IF NOT EXISTS monitor_change_date ON monitor_changes(to_at DESC,id)")
    db.execute("""CREATE TRIGGER IF NOT EXISTS archive_monitor_change AFTER UPDATE ON monitors
        WHEN NEW.state='changed' AND NEW.changed_at IS NOT OLD.changed_at BEGIN
        INSERT OR IGNORE INTO monitor_changes(id,monitor_id,url,label,from_at,to_at,before,after,summary)
        VALUES(lower(hex(randomblob(16))),NEW.id,NEW.url,NEW.label,NEW.previous_success_at,NEW.changed_at,
               NEW.previous_excerpt,NEW.excerpt,NEW.change_summary); END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS purge_removed_monitor_changes AFTER DELETE ON monitors BEGIN
        DELETE FROM monitor_changes WHERE monitor_id=OLD.id; END""")
    # Upgrade 2.1: only its latest retained change can be recovered, not invented history.
    for mid, url, label, raw in db.execute("SELECT id,url,label,last_delta FROM monitors WHERE last_delta IS NOT NULL"):
        try:
            d = json.loads(raw)
            vals = [d[k] for k in ("from_at", "to_at", "before", "after", "summary")]
            if not all(isinstance(v, str) for v in vals):
                continue
        except (ValueError, KeyError, TypeError):
            continue
        db.execute(
            """INSERT OR IGNORE INTO monitor_changes(id,monitor_id,url,label,from_at,to_at,before,after,summary)
            VALUES(lower(hex(randomblob(16))),?,?,?,?,?,?,?,?)""",
            (mid, url, label, *vals),
        )


class ChangeReports:
    def __init__(self, data_dir):
        from monitoring import MonitorStore

        self.path = MonitorStore(data_dir).path

    @staticmethod
    def _links(rows, evidence):
        if evidence is None or not Path(evidence.path).is_file():
            return {}
        # Query public claim identifiers only; never read human review notes, input files or keys.
        known = {}
        uri = Path(evidence.path).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            for url in dict.fromkeys(row["url"] for row in rows):
                src = db.execute("SELECT id FROM source WHERE url=?", (canonical_url(url),)).fetchone()
                if not src:
                    continue
                claims = db.execute(
                    """SELECT DISTINCT c.id,c.run_id,e.name AS company,c.field,c.state
                    FROM observation o JOIN link l ON l.oid=o.oid JOIN claim c ON c.id=l.claim_id
                    JOIN entity e ON e.id=c.entity_id WHERE o.source_id=? AND o.active=1
                    ORDER BY c.run_id,c.field,c.id""",
                    (src["id"],),
                ).fetchall()
                known[url] = (src["id"], [dict(x) for x in claims])
        return known

    def digest(self, monitors=None, evidence=None, limit=50, offset=0):
        """Read-only; does not trigger a network check or acknowledge reports."""
        if type(limit) is not int or not 1 <= limit <= 200 or type(offset) is not int or offset < 0:
            raise ValueError("Invalid change report page.")
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            total, unreviewed = db.execute(
                "SELECT COUNT(*),COALESCE(SUM(1-reviewed),0) FROM monitor_changes"
            ).fetchone()
            rows = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM monitor_changes ORDER BY to_at DESC,id LIMIT ? OFFSET ?", (limit, offset)
                )
            ]
        links = self._links(rows, evidence)
        for r in rows:
            r["reviewed"] = bool(r["reviewed"])
            r["source_id"], r["claims"] = links.get(r["url"], (None, []))
        return dict(
            total=total,
            unreviewed=unreviewed,
            reports=rows,
            limit=limit,
            offset=offset,
            more=offset + len(rows) < total,
            monitors=len(monitors) if monitors is not None else None,
            note="These are changes to public page text, not verified changes to company facts. Related claims share the exact source URL. Removing a watch clears its local alerts.",
        )

    def acknowledge(self, cid):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            if not db.execute("UPDATE monitor_changes SET reviewed=1 WHERE id=?", (cid,)).rowcount:
                raise KeyError(cid)
        return {"id": cid, "reviewed": True}
