"""Build tooling that can be checked without a Mac: every mode has its script, and each script refuses bad input."""

import hashlib, os, pathlib, re, shutil, stat, subprocess, sys, tempfile, unittest, zipfile

BASE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / 'native'))
BUILD = (BASE / 'build_native.sh').read_text()


class BuildModes(unittest.TestCase):
    def test_every_script_the_build_calls_exists(self):
        called = set(re.findall(r'\$ROOT/((?:native|tests)/[\w./-]+)', BUILD))
        self.assertIn('native/notarization_check.sh', called)
        self.assertEqual([p for p in sorted(called) if not (BASE / p).is_file()], [])

    def test_shell_scripts_parse(self):
        for script in [BASE / 'build_native.sh', *(BASE / 'native').glob('*.sh')]:
            self.assertEqual(subprocess.run(['bash', '-n', str(script)], capture_output=True).returncode, 0, script)

    def test_the_smoke_fixture_reads_the_variable_the_app_sets(self):
        app = (BASE / 'native/App.swift').read_text()
        read = set(re.findall(r"os\.environ\['(\w+)'\]", BUILD))
        self.assertTrue(read)
        for name in read:
            self.assertIn('env["' + name + '"]=smokeDir', app)

    def test_the_smoke_test_only_uses_settings_that_exist(self):
        app = (BASE / 'native/App.swift').read_text()
        smoke = app.split('func smokeSettings()')[1].split('func fixtureClick(')[0]
        window = app.split('@objc func openSettings()')[1].split('@objc func saveSettings()')[0]
        for field in set(re.findall(r'=(prefs(?!Window)\w+)', smoke)):
            self.assertIn(field + '=', window, field + ' is never created by the Settings window')
        titles = re.search(r'addItems\(withTitles:\[(.*?)\]\)', window)[1].count('"') // 2
        self.assertTrue(all(int(i) < titles for i in re.findall(r'selectItem\(at:(\d+)\)', smoke)))
        self.assertNotIn('codex', smoke)

    def test_opencode_keeps_its_publisher_signature(self):
        self.assertNotRegex(BUILD, r'codesign --force[^\n]*OpenCode/opencode')
        self.assertRegex(BUILD, r'codesign --verify --strict -R=[^\n]*5NZ4Q7NXJ4[^\n]*OpenCode/opencode')
        self.assertNotIn('/opt/homebrew', BUILD)


class PinnedOpenCode(unittest.TestCase):
    def setUp(self):
        import bundle_opencode

        self.m = bundle_opencode
        self.dir = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.dir)
        self.lock = self.archive(b'binary')

    def archive(self, body):
        path = self.dir / 'cache' / 'opencode-9.9.9-arm64.zip'
        path.parent.mkdir(exist_ok=True)
        with zipfile.ZipFile(path, 'w') as z:
            z.writestr('opencode', body)
        raw = path.read_bytes()
        return {
            'source': 'https://github.com/x/y/releases/tag/v9.9.9',
            'version': '9.9.9',
            'team_id': 'T',
            'architectures': {
                'arm64': {
                    'asset': 'a.zip',
                    'size': len(raw),
                    'sha256': hashlib.sha256(raw).hexdigest(),
                    'binary_size': len(body),
                    'binary_sha256': hashlib.sha256(body).hexdigest(),
                }
            },
        }

    def test_a_verified_archive_is_staged_with_its_license(self):
        out = self.dir / 'out'
        self.m.unpack(self.dir / 'cache', out, 'arm64', self.lock)
        self.assertEqual((out / 'opencode').read_bytes(), b'binary')
        self.assertTrue((out / 'opencode').stat().st_mode & stat.S_IXUSR)
        self.assertIn('MIT License', (out / 'LICENSE').read_text())
        self.assertIn('releases/download/v9.9.9/a.zip', (out / 'UPSTREAM.json').read_text())

    def test_a_changed_archive_or_binary_is_refused(self):
        lock = self.lock
        self.archive(b'binarY')
        with self.assertRaisesRegex(SystemExit, 'checksum failed'):
            self.m.unpack(self.dir / 'cache', self.dir / 'one', 'arm64', lock)
        changed = self.archive(b'binarY')
        changed['architectures']['arm64']['binary_sha256'] = lock['architectures']['arm64']['binary_sha256']
        with self.assertRaisesRegex(SystemExit, 'locked SHA-256'):
            self.m.unpack(self.dir / 'cache', self.dir / 'two', 'arm64', changed)
        self.assertFalse((self.dir / 'two/opencode').exists())
        with self.assertRaisesRegex(SystemExit, 'missing or checksum'):
            self.m.unpack(self.dir / 'empty', self.dir / 'three', 'arm64', lock)


class PublicAudit(unittest.TestCase):
    def setUp(self):
        import distribution_asset_audit

        self.audit = distribution_asset_audit.audit
        self.root = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root)
        for part in ('backend', 'native', 'licenses'):
            shutil.copytree(BASE / part, self.root / part, ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copy(BASE / 'THIRD-PARTY-NOTICES.md', self.root)

    def test_the_repository_passes(self):
        self.assertEqual(self.audit(BASE), [])
        self.assertEqual(self.audit(self.root), [])

    def change(self, name, text):
        path = self.root / name
        path.write_text(path.read_text() + text)
        return ' '.join(self.audit(self.root))

    def test_it_finds_what_must_not_ship(self):
        secret = 'tvly-' + 'a1B2' * 8
        found = self.change('backend/server.py', '\nKEY="' + secret + '"\n')
        self.assertIn('credential', found)
        self.assertNotIn(secret, found)
        self.assertIn('personal folder', self.change('backend/evidence.py', '\n# /Users/' + 'someone/Desktop/x\n'))
        self.assertIn('email address', self.change('native/Icon.swift', '\n// someone@' + 'gmail.com\n'))

    def test_it_finds_an_incomplete_bundle(self):
        (self.root / 'backend/extra_module.py').write_text('X=1\n')
        self.assertIn(
            'extra_module.py, which is not in the bundle list',
            self.change('backend/server.py', '\nimport extra_module\n'),
        )
        (self.root / 'backend/factcheck.py').unlink()
        self.assertIn('Missing or linked bundle input: factcheck.py', self.audit(self.root))

    def test_it_finds_a_missing_license_or_lock(self):
        (self.root / 'licenses/OpenCode-MIT.txt').unlink()
        (self.root / 'native/runtime_lock.json').write_text('{}')
        found = ' '.join(self.audit(self.root))
        self.assertIn('OpenCode-MIT.txt is missing', found)
        self.assertIn('runtime_lock.json', found)


class NotarizationCheck(unittest.TestCase):
    """Runs the real script against stand-ins for Apple's tools."""

    GOOD = 'CodeDirectory v=20500 size=1 flags=0x10000(runtime) hashes=1\nAuthority=Developer ID Application: A (T)\nTimestamp=1 Jan 2027'

    def check(self, info=GOOD, stapled=False, entitlements=''):
        root = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, root)
        app, tools = root / 'A.app/Contents/MacOS', root / 'tools'
        app.mkdir(parents=True)
        tools.mkdir()
        (app / 'A').write_text('x')
        (root / 'A.dmg').write_text('x')
        log = root / 'log'

        def tool(name, body):
            (tools / name).write_text('#!/bin/bash\necho "' + name + ' $*" >> "' + str(log) + '"\n' + body + '\n')
            (tools / name).chmod(0o755)

        tool(
            'codesign',
            'case "$*" in *--entitlements*) echo \''
            + entitlements
            + '\';; *--verbose=4*) cat <<\'EOF\' >&2\n'
            + info
            + '\nEOF\n;; esac',
        )
        tool('file', 'echo Mach-O 64-bit executable arm64')
        tool('xcrun', 'exit ' + ('0' if stapled else '65'))
        tool('spctl', 'exit ' + ('0' if stapled else '3'))
        r = subprocess.run(
            ['bash', str(BASE / 'native/notarization_check.sh'), str(root / 'A.app'), str(root / 'A.dmg')],
            capture_output=True,
            text=True,
            env={**os.environ, 'PATH': str(tools) + ':' + os.environ['PATH']},
        )
        self.assertNotIn('notarytool', log.read_text())  # it only tells the person how to submit
        return r

    def test_outcomes(self):
        r = self.check()
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn('READY TO SUBMIT', r.stdout)
        self.assertEqual(self.check(stapled=True).returncode, 0)

    def test_a_local_signature_is_not_ready(self):
        for info, words in (
            (self.GOOD.replace('Developer ID Application', 'Apple Development'), 'Developer ID'),
            (self.GOOD.replace('Timestamp=', 'Signed Time='), 'timestamp'),
            (self.GOOD.replace('0x10000(runtime)', '0x0(none)'), 'hardened runtime'),
        ):
            r = self.check(info, stapled=True)
            self.assertEqual(r.returncode, 1)
            self.assertIn(words, r.stderr)
        self.assertEqual(self.check(entitlements='<key>com.apple.security.get-task-allow</key>').returncode, 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
