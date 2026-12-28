"""Opt-in launchd helper for an idle local workspace.
No server, no provider secrets, no automatic installation, no background work
without a separately enabled policy. GUI and helper share the instance lock.
"""

import argparse, fcntl, json, os, pathlib, plistlib, signal, subprocess, sys, time

LABEL = 'in.francisreuben.deepdive.background'


def data_dir():
    return pathlib.Path.home() / 'Library/Application Support/DeepDive'


def config(path):
    try:
        v = json.loads((path / 'background-policy.json').read_text())
        if set(v) != {'enabled', 'paused', 'monitors', 'batches'} or not all(type(x) is bool for x in v.values()):
            raise ValueError
        return v
    except (OSError, ValueError, TypeError):
        return dict(enabled=False, paused=True, monitors=False, batches=False)


def save(path, value):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path / 'background-policy.tmp'
    tmp.write_text(json.dumps(value, sort_keys=True))
    os.chmod(tmp, 0o600)
    tmp.replace(path / 'background-policy.json')


def status(path):
    c = config(path)
    try:
        receipt = json.loads((path / 'background-status.json').read_text())
    except (ValueError, OSError):
        receipt = {}
    return {
        **c,
        'last_tick': receipt,
        'activation': 'Explicit launchd helper; never installed by the application or enabled by default. Background batch also needs separate batch-level consent.',
    }


def receipt(path, state, detail=''):
    import datetime

    tmp = path / 'background-status.tmp'
    tmp.write_text(
        json.dumps({'at': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'state': state, 'detail': detail})
    )
    tmp.replace(path / 'background-status.json')


def plist(app, home):
    root = pathlib.Path(app).resolve()
    exe = root / 'Contents/Resources/Runtime/bin/python3'
    runner = root / 'Contents/Resources/backend/background.py'
    if not exe.is_file() or not runner.is_file():
        raise ValueError('Choose an installed DeepDive application containing its helper.')
    data = pathlib.Path(home) / 'Library/Application Support/DeepDive'
    result = {
        'Label': LABEL,
        'ProgramArguments': [str(exe), '-I', '-B', str(runner), '--tick'],
        'StartInterval': 60,
        'RunAtLoad': False,
        'KeepAlive': False,
        'ProcessType': 'Background',
        'WorkingDirectory': str(runner.parent),
        'EnvironmentVariables': {
            'HOME': str(home),
            'PATH': '/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin',
            'PYTHONNOUSERSITE': '1',
            'PYTHONDONTWRITEBYTECODE': '1',
        },
        'StandardOutPath': str(data / 'background.log'),
        'StandardErrorPath': str(data / 'background-error.log'),
    }
    # -I suppresses script directory from import paths; main explicitly inserts its own bundled directory.
    return result


def tick(path, *, factory=None):
    c = config(path)
    if not c['enabled'] or c['paused']:
        return 'disabled'
    path.mkdir(parents=True, exist_ok=True)
    lock = open(path / 'instance.lock', 'a+b')
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 'workspace_busy'
        # Helper starts no HTTP server; import only after acquiring shared process lock.
        os.environ['DEEPDIVE_DATA_DIR'] = str(path)
        if factory is None:
            import workbench as w
        else:
            w = factory()
        # An abandoned process is never silently replayed.
        stale = [j for j in w.jobs() if j.get('state') in ('queued', 'running')]
        if stale:
            for j in stale:
                w.base.mutate(
                    j['id'],
                    state='failed',
                    stage='Interrupted',
                    detail='Previous worker exited; not restarted automatically.',
                )
            w.BATCHES.recover()
            receipt(path, 'interrupted', 'Stale work paused; inspect and resume explicitly.')
            return 'interrupted'

        def terminate(sig, frame):
            for jid in list(w.base.ACTIVE):
                try:
                    w.cancel_run(jid)
                except Exception:
                    pass
            raise SystemExit(0)

        if factory is None:
            signal.signal(signal.SIGTERM, terminate)
            signal.signal(signal.SIGINT, terminate)

        def allowed(lane):
            live = config(path)
            return live['enabled'] and not live['paused'] and live[lane]

        if allowed('monitors'):
            w.MONITORS.tick_due(max_checks=2)
            w.change_digest()
        if allowed('batches'):
            # A background tick launches at most one authorized job (and may poll it).
            accepted = []

            def start(item):
                if not allowed('batches'):
                    return None  # definitely not dispatched; queue may refund reservation
                j = w.batch_start(item)
                if j:
                    accepted.append(j)
                return j

            w.BATCHES.tick(start, w.base.job, w.cancel_run, background=True)
            if accepted:
                jid = accepted[0]
                receipt(path, 'researching', 'One explicitly opted-in batch job active; GUI workspace remains locked.')
                while w.base.job(jid)['state'] in ('queued', 'running'):
                    time.sleep(2)
                w.BATCHES.tick(lambda _: None, w.base.job, w.cancel_run, background=True)
        receipt(path, 'completed', 'One bounded helper tick completed.')
        return 'completed'
    finally:
        lock.close()


def main():
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    a = argparse.ArgumentParser(description='Explicit DeepDive background helper; no auto-install.')
    g = a.add_mutually_exclusive_group(required=True)
    for flag in ('status', 'tick', 'enable', 'disable', 'pause', 'resume'):
        g.add_argument('--' + flag, action='store_true')
    a.add_argument('--app', default='/Applications/DeepDive.app')
    a.add_argument('--monitors', action='store_true')
    a.add_argument('--batches', action='store_true')
    args = a.parse_args()
    path = data_dir()
    c = config(path)
    home = pathlib.Path.home()
    agent = home / 'Library/LaunchAgents' / f'{LABEL}.plist'
    domain = f'gui/{os.getuid()}'
    if args.status:
        print(json.dumps(status(path), indent=2))
        return
    if args.tick:
        print(tick(path))
        return
    if args.enable:
        if not args.monitors and not args.batches:
            raise SystemExit('Select --monitors and/or --batches explicitly. No helper installed.')
        doc = plist(args.app, home)
        path.mkdir(parents=True, exist_ok=True)
        agent.parent.mkdir(parents=True, exist_ok=True)
        if agent.exists():
            old = plistlib.loads(agent.read_bytes())
            if old.get('Label') != LABEL or old != doc:
                raise SystemExit('Existing helper differs; disable existing helper explicitly before replacing.')
        else:
            with agent.open('xb') as f:
                plistlib.dump(doc, f)
        save(path, dict(enabled=True, paused=False, monitors=args.monitors, batches=args.batches))
        try:
            p = subprocess.run(['launchctl', 'bootstrap', domain, str(agent)], capture_output=True, timeout=15)
            if p.returncode:
                q = subprocess.run(['launchctl', 'print', domain + '/' + LABEL], capture_output=True, timeout=10)
                if q.returncode:
                    raise RuntimeError('launchd did not accept helper.')
        except Exception:
            save(path, dict(enabled=False, paused=True, monitors=False, batches=False))
            raise
    elif args.disable:
        save(path, dict(enabled=False, paused=True, monitors=False, batches=False))
        p = subprocess.run(['launchctl', 'bootout', domain + '/' + LABEL], capture_output=True, timeout=15)
        if (
            p.returncode
            and subprocess.run(['launchctl', 'print', domain + '/' + LABEL], capture_output=True, timeout=10).returncode
            == 0
        ):
            raise SystemExit('Helper still active; no new ticks authorized. Retry disable.')
        if agent.exists() and plistlib.loads(agent.read_bytes()).get('Label') == LABEL:
            agent.unlink()
    elif args.pause:
        save(path, {**c, 'paused': True})
    elif args.resume:
        if not c['enabled']:
            raise SystemExit('Helper disabled. Use explicit --enable first.')
        save(path, {**c, 'paused': False})
    print(json.dumps(status(path), indent=2))


if __name__ == '__main__':
    main()
