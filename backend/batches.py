"""Durable, consent-bounded research batches. Callbacks across the worker boundary must
only return None or raise BusyError when they are certain that no job was created.
A crash in the reservation/receipt window is NEVER automatically replayed.
"""

import contextlib
import json
from budgeting import policy, init_dispatches
import datetime as dt
import fcntl
import os
import pathlib
import sqlite3
import unicodedata
import uuid
from urllib.parse import urlsplit


class BusyError(Exception):
    """The worker definitely did not accept this job."""


ACTIVE = ('starting', 'queued', 'running')
RETRYABLE = ('failed', 'clarification', 'interrupted')
STATES = ('pending',) + ACTIVE + ('ready', 'failed', 'cancelled', 'clarification', 'interrupted')


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def field(value, label, maximum, minimum=0):
    if not isinstance(value, str) or any(unicodedata.category(c) in ('Cc', 'Cf') for c in value):
        raise ValueError(f'Invalid {label}')
    value = ' '.join(value.strip().split())
    if not minimum <= len(value) <= maximum:
        raise ValueError(f'Invalid {label} length')
    return value


def normalize(value):
    if not isinstance(value, dict):
        raise ValueError('Each company must be an object')
    company = field(value.get('company'), 'company', 160, 2)
    market = field(value.get('market', ''), 'market', 150)
    site = field(value.get('website', ''), 'website', 250)
    if site:
        # Research identity is a public host, not a private path, port or URL query token.
        from server import website_host

        site = website_host(site)
        key = (site,)
    else:
        key = ()
    return (company, site, market), (company.casefold(), key, market.casefold())


class BatchQueue:
    def __init__(self, data_dir):
        self.path = pathlib.Path(data_dir)
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.dbfile = self.path / 'batches.sqlite3'
        self.lockfile = self.path / 'batch-scheduler.lock'
        with self._db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS batch(
              id TEXT PRIMARY KEY, created TEXT NOT NULL, updated TEXT NOT NULL,
              mode TEXT NOT NULL DEFAULT 'active', consent INTEGER NOT NULL CHECK(consent=1),
              budget INTEGER NOT NULL CHECK(budget BETWEEN 1 AND 200), spent INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS item(
              batch TEXT NOT NULL REFERENCES batch(id), ix INTEGER NOT NULL,
              company TEXT NOT NULL,website TEXT NOT NULL,market TEXT NOT NULL,state TEXT NOT NULL,
              run_id TEXT,attempts INTEGER NOT NULL DEFAULT 0,detail TEXT NOT NULL DEFAULT '',
              report_status TEXT,updated TEXT NOT NULL, PRIMARY KEY(batch,ix));
            CREATE UNIQUE INDEX IF NOT EXISTS one_worker ON item((1))
              WHERE state IN ('starting','queued','running');
            """)
            # Additive migrations preserve existing queue/receipts. Historical dispatch counts
            # were unmetered; conservatively reserve up to two per prior job attempt.
            cols = {r[1] for r in db.execute('PRAGMA table_info(batch)')}
            for name, decl in [
                ('pilot_mode', 'INTEGER NOT NULL DEFAULT 0'),
                ('request_cap', 'INTEGER NOT NULL DEFAULT 2'),
                ('max_dispatches', 'INTEGER NOT NULL DEFAULT 400'),
                ('dispatches_spent', 'INTEGER NOT NULL DEFAULT 0'),
                ('background_allowed', 'INTEGER NOT NULL DEFAULT 0'),
            ]:
                if name not in cols:
                    db.execute(f'ALTER TABLE batch ADD COLUMN {name} {decl}')
            if 'max_dispatches' not in cols:
                db.execute('UPDATE batch SET max_dispatches=budget*2,dispatches_spent=spent*2')
            cols = {r[1] for r in db.execute('PRAGMA table_info(item)')}
            if 'metrics_json' not in cols:
                db.execute("ALTER TABLE item ADD COLUMN metrics_json TEXT NOT NULL DEFAULT '{}' ")
            if 'operator_review_minutes' not in cols:
                db.execute('ALTER TABLE item ADD COLUMN operator_review_minutes REAL')
            init_dispatches(db)

    @contextlib.contextmanager
    def _db(self):
        db = sqlite3.connect(self.dbfile, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _info(self, db, bid, full):
        b = db.execute('SELECT * FROM batch WHERE id=?', (bid,)).fetchone()
        if b is None:
            raise KeyError('Unknown batch')
        counts = dict.fromkeys(STATES, 0)
        counts.update(
            dict(db.execute('SELECT state,count(*) FROM item WHERE batch=? GROUP BY state', (bid,)).fetchall())
        )
        active = sum(counts[s] for s in ACTIVE)
        if b['mode'] == 'cancelled':
            state = 'cancelling' if active else 'cancelled'
        elif not (active or counts['pending']):
            state = (
                'completed'
                if counts['ready'] == sum(counts.values())
                and not db.execute(
                    "SELECT 1 FROM item WHERE batch=? AND state='ready' AND lower(report_status)='partial' LIMIT 1",
                    (bid,),
                ).fetchone()
                else 'partial'
            )
        elif b['mode'] == 'paused':
            state = 'paused'
        elif active:
            state = 'running'
        elif b['spent'] >= b['budget'] or b['dispatches_spent'] >= b['max_dispatches']:
            state = 'paused'
        else:
            state = 'queued'
        detail = {
            'completed': 'All reports ready.',
            'cancelled': 'Remaining work cancelled. Existing reports retained.',
            'cancelling': 'No new work; waiting for the active run to stop.',
            'partial': 'Review partial reports and any unresolved items.',
            'queued': 'Waiting for the research worker.',
            'running': 'One research job is active.',
            'paused': 'No new jobs will start.',
        }[state]
        result = dict(
            id=bid,
            created=b['created'],
            updated=b['updated'],
            state=state,
            consent=bool(b['consent']),
            max_jobs=b['budget'],
            attempts_used=b['spent'],
            remaining=b['budget'] - b['spent'],
            count=sum(counts.values()),
            counts=counts,
            detail=detail,
            pilot_mode=bool(b['pilot_mode']),
            request_cap=b['request_cap'],
            max_dispatches=b['max_dispatches'],
            dispatches_used=b['dispatches_spent'],
            dispatches_remaining=max(0, b['max_dispatches'] - b['dispatches_spent']),
            cost_status='unmetered_subscription',
            background_allowed=bool(b['background_allowed']),
        )
        if full:
            result['items'] = [
                dict(row)
                for row in db.execute(
                    'SELECT ix AS "index",company,website,market,state,run_id,attempts,detail,report_status,updated,metrics_json,operator_review_minutes FROM item WHERE batch=? ORDER BY ix',
                    (bid,),
                )
            ]
            for i in result['items']:
                metrics = json.loads(i.pop('metrics_json'))
                i.update(
                    {
                        k: metrics.get(k)
                        for k in ('elapsed_seconds', 'searches', 'validation', 'abstention_reason', 'dispatches_used')
                    }
                )
                i['cost_status'] = 'unmetered_subscription'
        return result

    def create(
        self,
        companies,
        consent,
        max_jobs,
        *,
        pilot_mode=False,
        request_cap=2,
        max_dispatches=None,
        budget_usd=None,
        background_allowed=False,
    ):
        if consent is not True:
            raise ValueError('Explicit consent is required for a new research batch')
        if type(max_jobs) is not int or not 1 <= max_jobs <= 200:
            raise ValueError('Budget must be 1 to 200 jobs')
        if not isinstance(companies, list) or not 1 <= len(companies) <= 200:
            raise ValueError('Use 1 to 200 input rows')
        distinct = {}
        for value in companies:
            row, key = normalize(value)
            distinct.setdefault(key, row)
        if len(distinct) > max_jobs:
            raise ValueError('Job cap is below the number of distinct companies')
        if type(pilot_mode) is not bool or type(background_allowed) is not bool:
            raise ValueError('Pilot and background flags must be boolean.')
        if pilot_mode and (not 5 <= len(distinct) <= 10 or max_jobs > 20):
            raise ValueError(
                'Pilot batch requires 5–10 distinct companies and at most 20 authorized jobs including retries.'
            )
        p = policy({'request_cap': request_cap, 'budget_usd': budget_usd})
        cap = max_jobs * p['request_cap'] if max_dispatches is None else max_dispatches
        if type(cap) is not int or not len(distinct) <= cap <= min(400, max_jobs * p['request_cap']):
            raise ValueError(
                'Aggregate provider dispatch cap must cover all distinct companies and cannot exceed job cap × per-job request cap.'
            )
        ts = now()
        bid = uuid.uuid4().hex
        with self._db() as db:
            db.execute(
                'INSERT INTO batch(id,created,updated,consent,budget,pilot_mode,request_cap,max_dispatches,background_allowed) VALUES(?,?,?,1,?,?,?,?,?)',
                (bid, ts, ts, max_jobs, int(pilot_mode), p['request_cap'], cap, int(background_allowed)),
            )
            db.executemany(
                "INSERT INTO item(batch,ix,company,website,market,state,updated) VALUES(?,?,?,?,?,'pending',?)",
                [(bid, i, *row, ts) for i, row in enumerate(distinct.values())],
            )
            return self._info(db, bid, True)

    def list(self):
        with self._db() as db:
            return [self._info(db, b['id'], False) for b in db.execute('SELECT id FROM batch ORDER BY created DESC,id')]

    def get(self, bid):
        with self._db() as db:
            return self._info(db, bid, True)

    def recover(self):
        """Call once at application startup before starting the scheduler. Inspecting
        a queue from a second process is inert; only explicit startup pauses it.
        Previously accepted runs are still polled, but no additional work starts
        until the user explicitly resumes. Return number of batches paused."""
        fd = os.open(self.lockfile, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            with self._db() as db:
                ts = now()
                n = db.execute(
                    """UPDATE batch SET mode='paused',updated=? WHERE mode='active'
                         AND EXISTS (SELECT 1 FROM item WHERE batch=id AND state IN ('pending','starting','queued','running'))""",
                    (ts,),
                ).rowcount
                db.execute(
                    """UPDATE item SET state='interrupted', detail='Interrupted before receipt was saved. Check existing runs before retrying.',updated=?
                            WHERE state='starting'""",
                    (ts,),
                )
                return n
        finally:
            os.close(fd)

    def _mode(self, bid, mode):
        with self._db() as db:
            info = self._info(db, bid, True)
            if info['state'] in ('cancelled', 'cancelling') and mode != 'cancelled':
                raise ValueError('Cancelled batches cannot be reopened')
            if mode == 'active' and info['state'] not in ('paused', 'running', 'queued'):
                raise ValueError('Batch cannot resume')
            ts = now()
            if mode == 'cancelled':
                db.execute(
                    "UPDATE item SET state='cancelled', detail='Cancelled before launch', updated=? WHERE batch=? AND state='pending'",
                    (ts, bid),
                )
            db.execute('UPDATE batch SET mode=?,updated=? WHERE id=?', (mode, ts, bid))
            return self._info(db, bid, True)

    def pause(self, bid):
        return self._mode(bid, 'paused')

    def resume(self, bid):
        return self._mode(bid, 'active')

    def cancel(self, bid):
        return self._mode(bid, 'cancelled')

    def retry(self, bid, index):
        with self._db() as db:
            info = self._info(db, bid, True)
            if type(index) is not int or not 0 <= index < len(info['items']):
                raise ValueError('Invalid item index')
            if info['state'] in ('cancelled', 'cancelling'):
                raise ValueError('Cannot retry a cancelled batch')
            i = info['items'][index]
            if i['state'] not in RETRYABLE:
                raise ValueError('Only failed, interrupted or clarification items can be retried')
            if min(info['remaining'], info['dispatches_remaining']) <= sum(
                1 for r in info['items'] if r['state'] == 'pending'
            ):
                raise ValueError('No spare authorized attempts; create a new consented batch')
            ts = now()
            db.execute(
                "UPDATE item SET state='pending',run_id=NULL,report_status=NULL,detail='Explicit retry requested',updated=? WHERE batch=? AND ix=?",
                (ts, bid, index),
            )
            db.execute('UPDATE batch SET updated=? WHERE id=?', (ts, bid))
            return self._info(db, bid, True)

    def review(self, bid, index, minutes):
        import math

        if (
            type(index) is not int
            or type(minutes) not in (int, float)
            or not math.isfinite(minutes)
            or not 0 <= minutes <= 1440
        ):
            raise ValueError('Review minutes must be from 0 to 1,440.')
        with self._db() as db:
            if (
                db.execute(
                    "UPDATE item SET operator_review_minutes=? WHERE batch=? AND ix=? AND state='ready'",
                    (minutes, bid, index),
                ).rowcount
                != 1
            ):
                raise ValueError('Select a ready report to record actual operator review minutes.')
            return self._info(db, bid, True)

    def _change(self, bid, ix, state, detail='', report=None, run=None, refund=False, metrics=None):
        ts = now()
        with self._db() as db:
            if refund and db.execute('SELECT mode FROM batch WHERE id=?', (bid,)).fetchone()[0] == 'cancelled':
                state = 'cancelled'
                detail = 'Cancelled before launch'
            db.execute(
                'UPDATE item SET state=?,detail=?,report_status=?,run_id=coalesce(?,run_id),attempts=attempts-?,updated=? WHERE batch=? AND ix=?',
                (state, str(detail or '')[:800], report, run, int(refund), ts, bid, ix),
            )
            db.execute('UPDATE batch SET spent=spent-?,updated=? WHERE id=?', (int(refund), ts, bid))
            if metrics is not None:
                db.execute('UPDATE item SET metrics_json=? WHERE batch=? AND ix=?', (json.dumps(metrics), bid, ix))

    def tick(self, start_callback, status_callback, cancel_callback=None, *, background=False):
        """Do at most one worker action. Active receipt checks precede a fresh launch;
        cancelled batches with no stop callback drain their current run. Temporary
        status errors keep the slot occupied. KeyError/FileNotFoundError explicitly
        indicate a missing receipt, and are recorded as interrupted, never replayed."""
        fd = os.open(self.lockfile, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            with self._db() as db:
                item = db.execute(
                    "SELECT i.*,b.mode,b.request_cap FROM item i JOIN batch b ON i.batch=b.id WHERE state IN ('starting','queued','running') LIMIT 1"
                ).fetchone()
                if item is None:
                    item = db.execute(
                        """SELECT i.*,b.mode,b.request_cap FROM item i JOIN batch b ON i.batch=b.id
                        WHERE b.mode='active' AND b.consent=1 AND b.spent<b.budget AND b.dispatches_spent<b.max_dispatches AND i.state='pending' AND (?=0 OR b.background_allowed=1)
                        ORDER BY b.created,b.id,i.ix LIMIT 1""",
                        (int(background),),
                    ).fetchone()
                    if item is None:
                        return
                    ts = now()
                    bid = item['batch']
                    ix = item['ix']
                    db.execute(
                        "UPDATE item SET state='starting',attempts=attempts+1,updated=? WHERE batch=? AND ix=?",
                        (ts, bid, ix),
                    )
                    db.execute('UPDATE batch SET spent=spent+1,updated=? WHERE id=?', (ts, bid))
            bid = item['batch']
            ix = item['ix']
            if item['state'] == 'starting':
                self._change(
                    bid, ix, 'interrupted', 'Interrupted before receipt was saved. Check existing runs before retrying.'
                )
                return
            if item['state'] in ('queued', 'running'):
                run = item['run_id']
                if item['mode'] == 'cancelled' and cancel_callback:
                    try:
                        cancel_callback(run)
                    except Exception:
                        pass  # Poll authoritative worker before claiming cancellation.
                try:
                    result = status_callback(run)
                except (KeyError, FileNotFoundError):
                    self._change(bid, ix, 'interrupted', 'Previous run could not be located; not restarted.')
                    return
                except Exception:
                    return
                if not isinstance(result, dict) or result.get('state') not in (
                    'queued',
                    'running',
                    'ready',
                    'failed',
                    'cancelled',
                    'clarification',
                    'interrupted',
                ):
                    return
                report = result.get('report_status')
                metrics = {
                    'elapsed_seconds': result.get('elapsed'),
                    'searches': result.get('searches'),
                    'validation': result.get('validation'),
                    'dispatches_used': result.get('dispatches_used'),
                    'abstention_reason': result.get('detail')
                    if result.get('state') in ('clarification', 'failed', 'interrupted')
                    else (
                        'Partial report: inspect evidence gaps' if result.get('report_status') == 'partial' else None
                    ),
                }
                self._change(
                    bid,
                    ix,
                    result['state'],
                    result.get('detail', ''),
                    str(report)[:80] if report else None,
                    metrics=metrics,
                )
                return
            payload = {k: item[k] for k in ('company', 'website', 'market')}
            payload.update(batch_id=bid, index=ix, consent=True, request_cap=item['request_cap'])
            try:
                result = start_callback(payload)
                if result is None:
                    raise BusyError()
                run = result.get('id') if isinstance(result, dict) else result
                if not isinstance(run, str) or not 0 < len(run) <= 256:
                    raise ValueError('Invalid worker receipt')
            except BusyError:
                self._change(bid, ix, 'pending', 'Worker busy; no job launched.', refund=True)
                return
            except Exception:
                self._change(bid, ix, 'interrupted', 'No valid worker receipt. Check existing runs before retrying.')
                return
            self._change(bid, ix, 'queued', 'Accepted by research worker.', run=run)
        finally:
            os.close(fd)
