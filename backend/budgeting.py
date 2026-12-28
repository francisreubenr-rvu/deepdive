"""Persist conservative provider-dispatch reservations before launching a CLI.
A dispatch is not a web-search operation or a dollar charge. Codex subscription
dollars are unobservable here; finite USD limits fail closed, never a fake cap.
No reservation is refunded after an uncertain provider handoff.
"""

import datetime as dt, json, pathlib, re, sqlite3


class ReserveError(ValueError):
    pass


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-f0-9]{32}', value):
        raise ReserveError('Invalid research job receipt.')
    return value


def policy(body):
    n = body.get('request_cap', 2)
    if type(n) is not int or not 1 <= n <= 2:
        raise ValueError('Provider dispatch cap must be one or two (including repair).')
    if body.get('budget_usd') is not None:
        raise ValueError(
            'A finite USD cap cannot be enforced for the Codex subscription. No request was sent. Use a dispatch cap or a metered provider with an enforceable reservation.'
        )
    return {'request_cap': n, 'budget_usd': None, 'cost_status': 'unmetered_subscription'}


def init_dispatches(db):
    db.execute("""CREATE TABLE IF NOT EXISTS provider_dispatch(
      job_id TEXT NOT NULL, seq INTEGER NOT NULL, batch_id TEXT,
      reserved_at TEXT NOT NULL, PRIMARY KEY(job_id,seq))""")


def reserve_dispatch(data_dir, job_id):
    """Read the local job receipt; reserve atomically against both job and batch.
    The job is created by the trusted runner, not copied from an HTTP caller.
    """
    jid = _id(job_id)
    root = pathlib.Path(data_dir)
    try:
        j = json.loads((root / 'runs' / jid / 'job.json').read_text())
    except (OSError, ValueError):
        raise ReserveError('Research budget receipt unavailable.') from None
    if j.get('id') != jid or j.get('state') not in ('queued', 'running'):
        raise ReserveError('Research no longer active.')
    try:
        cap = policy(j)['request_cap']
    except ValueError as e:
        raise ReserveError(str(e)) from None
    batch = _id(j.get('batch_id')) if j.get('from_batch') is True else None
    db = sqlite3.connect(root / 'batches.sqlite3', timeout=5, isolation_level=None)
    try:
        db.execute('BEGIN IMMEDIATE')
        init_dispatches(db)
        count = db.execute('SELECT count(*) FROM provider_dispatch WHERE job_id=?', (jid,)).fetchone()[0]
        if count >= cap:
            raise ReserveError('Per-job provider dispatch cap reached. No additional request was sent.')
        if batch:
            r = db.execute(
                'SELECT mode,max_dispatches,dispatches_spent,consent,request_cap FROM batch WHERE id=?', (batch,)
            ).fetchone()
            if not r or r[3] != 1 or r[0] != 'active':
                raise ReserveError('Batch is paused, cancelled or unapproved. No additional request was sent.')
            if cap != r[4]:
                raise ReserveError('Batch policy no longer matches job receipt.')
            if r[2] >= r[1]:
                raise ReserveError('Aggregate batch dispatch cap reached. No additional request was sent.')
            db.execute('UPDATE batch SET dispatches_spent=dispatches_spent+1 WHERE id=?', (batch,))
        db.execute(
            'INSERT INTO provider_dispatch VALUES(?,?,?,?)',
            (jid, count + 1, batch, dt.datetime.now(dt.timezone.utc).isoformat()),
        )
        db.commit()
        return {'dispatches_used': count + 1, 'request_cap': cap, 'cost_status': 'unmetered_subscription'}
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()
