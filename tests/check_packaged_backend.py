import re, sys, tempfile, subprocess, urllib.request, json
from pathlib import Path

res = Path(sys.argv[1])
runtime = res / 'Runtime/bin/python3'
backend = res / 'backend'
with tempfile.TemporaryDirectory(prefix='deepdive-package-test-') as root:
    env = {
        'HOME': root,
        'PATH': '/usr/bin:/bin',
        'DEEPDIVE_DATA_DIR': root + '/data',
        'SSL_CERT_FILE': '/etc/ssl/cert.pem',
    }
    p = subprocess.Popen(
        [str(runtime), '-B', '-u', str(backend / 'workbench.py'), '--port', '0', '--no-scheduler'],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        line = p.stdout.readline()
        assert line.startswith('FIELDWORK_READY '), line
        url = 'http://127.0.0.1:' + line.split()[1]

        def get(path):
            return urllib.request.urlopen(url + path, timeout=5).read()

        c = json.loads(get('/api/config'))
        assert c['default_provider'] == 'deepdive' and not c['providers'][0]['available'], c
        assert json.loads(get('/api/runs')) == []
        assert b'DeepDive' in get('/')
        for script in re.findall(r'src="(/[\w-]+\.js)"', get('/').decode()):
            assert get(script), script
        assert json.loads(get('/api/runner/preflight'))['status'] == 'keys_required'
        assert not (backend / 'runs').exists()
        assert b'id="run-panel"' in get('/')
        print('PASS signed backend: independent storage, blank keys, no previous reports, DeepDive engine only.')
    finally:
        p.terminate()
        p.wait(timeout=10)
