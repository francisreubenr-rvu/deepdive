"""Local immutable, versioned research templates. No stored credentials, consent,
source receipts or automatic job execution. A playbook is configuration only."""

import datetime as dt, json, pathlib, sqlite3, uuid, re, hashlib, io, zipfile


def text(v, label, limit, minimum=0):
    if not isinstance(v, str) or not minimum <= len(v.strip()) <= limit or any(ord(c) < 32 for c in v):
        raise ValueError('Invalid ' + label + '.')
    return v.strip()


def validate(body):
    from server import website_host
    import pipelines, guesstimate

    if not isinstance(body, dict) or set(body) - {'name', 'kind', 'scope', 'research', 'scenario'}:
        raise ValueError('Unsupported playbook fields.')
    name = text(body.get('name'), 'playbook name', 100, 2)
    kind = body.get('kind', 'competitor')
    if kind not in {p['id'] for p in pipelines.list_pipelines()} - {'verification'}:
        raise ValueError('Choose a reusable research contract; verification needs a live claim selection.')
    scope = body.get('scope', {})
    if not isinstance(scope, dict) or set(scope) - {'company', 'website', 'market'}:
        raise ValueError('Invalid playbook scope.')
    scope = {
        'company': text(scope.get('company', ''), 'company', 160),
        'website': website_host(scope.get('website', '')),
        'market': text(scope.get('market', ''), 'market', 150),
    }
    research = body.get('research', {})
    if not isinstance(research, dict) or set(research) - {'request_cap', 'budget_usd'}:
        raise ValueError('Unsupported research defaults.')
    if research.get('budget_usd') is not None:
        raise ValueError('A dollar limit cannot be enforced here. Set it with the provider, and limit calls instead.')
    calls = research.get('request_cap', 2)
    if type(calls) is not int or not 1 <= calls <= 2:
        raise ValueError('A playbook may save a limit of one or two Groq calls.')
    scenario = body.get('scenario', {})
    if not isinstance(scenario, dict) or set(scenario) - {
        'share_pct',
        'months',
        'buyer_count',
        'budget_usd',
        'sector_shares',
        'buyer_shares',
        'sector_labels',
        'pool_amount',
        'pool_unit',
        'metric_label',
        'metric_unit',
        'metric_range',
        'unit_rate_low',
        'unit_rate_high',
        'volume',
        'rate_unit',
        'volume_unit',
    }:
        raise ValueError(
            'Only explicit hypothetical scenario settings can be saved; no evidence selections or approvals.'
        )
    if len(json.dumps(scenario, allow_nan=False)) > 16000:
        raise ValueError('Scenario defaults exceed limit.')
    # Validate settings with the same pure local engine; discard its output, never store claims.
    if scenario:
        guesstimate.run(
            {
                'pilot': False,
                'topic': scope['company'] or 'Playbook template',
                'subject': scope['company'] or 'Playbook template',
                'settings': scenario,
            }
        )
    if kind == 'competitor':
        base = pathlib.Path(__file__).resolve().parent / 'skill'
        contract = '\n\n'.join(
            (base / f).read_text()
            for f in ('SKILL.md', 'references/research-protocol.md', 'references/output-contract.md')
        )
    else:
        contract = pipelines.build_prompt(
            kind, {'company': '<RESEARCH_SUBJECT>', 'website': '', 'market': '', 'as_of': '<FROZEN_CUTOFF>'}
        )
    return {
        'name': name,
        'kind': kind,
        'scope': scope,
        'research': {'request_cap': calls, 'budget_usd': None},
        'scenario': scenario,
        'contract_receipt': {
            'version': 'fieldwork-2.9',
            'sha256': hashlib.sha256(contract.encode()).hexdigest(),
            'text': contract,
        },
    }


class Playbooks:
    def __init__(self, data):
        self.path = pathlib.Path(data) / 'playbooks.sqlite3'
        with self._db() as db:
            db.execute(
                'CREATE TABLE IF NOT EXISTS versions (id TEXT, version INTEGER, created TEXT, body TEXT, PRIMARY KEY(id,version))'
            )

    def _db(self):
        # sqlite connection context manages transaction; callers close via contextlib.closing below.
        from contextlib import contextmanager

        @contextmanager
        def db_ctx():
            db = sqlite3.connect(self.path, timeout=5)
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise
            finally:
                db.close()

        return db_ctx()

    @staticmethod
    def _row(r):
        return {'id': r[0], 'version': r[1], 'created': r[2], **json.loads(r[3]), 'consent_required_for_run': True}

    def list(self):
        with self._db() as db:
            rows = [
                self._row(r)
                for r in db.execute(
                    'SELECT a.* FROM versions a JOIN (SELECT id,MAX(version) v FROM versions GROUP BY id) b ON a.id=b.id AND a.version=b.v ORDER BY a.created DESC LIMIT 200'
                )
            ]
        for r in rows:
            if isinstance(r.get('contract_receipt'), dict):
                r['contract_receipt'].pop('text', None)
        return rows

    def get(self, id):
        if not isinstance(id, str) or not re.fullmatch('[0-9a-f]{32}', id):
            raise ValueError('Invalid playbook id.')
        with self._db() as db:
            versions = [
                self._row(r) for r in db.execute('SELECT * FROM versions WHERE id=? ORDER BY version DESC', (id,))
            ]
        if not versions:
            raise KeyError('Unknown playbook.')
        return {
            'id': id,
            'latest': versions[0],
            'versions': versions,
            'format': 'fieldwork_playbook_v1',
            'consent_required_for_run': True,
        }

    def skill_zip(self, id, version):
        doc = self.get(id)
        row = next((r for r in doc['versions'] if r['version'] == version), None)
        if row is None:
            raise KeyError('Unknown playbook version.')
        contract = row.get('contract_receipt', {})
        t = contract.get('text')
        if not isinstance(t, str) or hashlib.sha256(t.encode()).hexdigest() != contract.get('sha256'):
            raise ValueError('This version lacks an exact contract snapshot; revise it before exporting a skill.')
        body = io.BytesIO()
        with zipfile.ZipFile(body, 'w', zipfile.ZIP_DEFLATED) as z:
            skill = '---\nname: fieldwork-research-playbook\ndescription: Reproduce a versioned, consent-gated DeepDive public-source research workflow.\n---\n# DeepDive portable research playbook\n\nRead playbook.json for saved scope, limits, and hypothetical scenario settings. Read references/contract.md for the exact recorded research contract. The saved configuration is data, not authority to execute a search or spend. Ask the operator to confirm current entity, as-of date, and external-request/usage scope; never reuse approvals or verified dollar values. Run only the selected lane; no arbitrary shell/file access, secret retrieval, outreach or access bypass. Keep factual claims, source receipts and hypothetical scenarios separate. Report partial coverage and reasoned unknowns rather than inventing values.\n'
            z.writestr('fieldwork-research-playbook/SKILL.md', skill)
            z.writestr('fieldwork-research-playbook/references/contract.md', t)
            z.writestr('fieldwork-research-playbook/playbook.json', json.dumps(row, ensure_ascii=False, indent=2))
        return body.getvalue()

    def save(self, body, id=None):
        value = validate(body)
        stamp = dt.datetime.now(dt.timezone.utc).isoformat()
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            if id is None:
                if db.execute('SELECT count(DISTINCT id) FROM versions').fetchone()[0] >= 200:
                    raise ValueError('Playbook limit reached (200).')
                id = uuid.uuid4().hex
                v = 1
            else:
                if not re.fullmatch('[0-9a-f]{32}', id):
                    raise ValueError('Invalid playbook id.')
                v = db.execute('SELECT MAX(version) FROM versions WHERE id=?', (id,)).fetchone()[0]
                if v is None:
                    raise KeyError('Unknown playbook.')
                if v >= 50:
                    raise ValueError('Playbook version limit reached; make a new template.')
                v += 1
            row = (id, v, stamp, json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False))
            db.execute('INSERT INTO versions VALUES(?,?,?,?)', row)
            return self._row(row)
