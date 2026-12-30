"""Check what a public build would ship, before anything is built. Reads files only."""

from pathlib import Path
import argparse, ast, json, re, subprocess, sys
import bundle_resources

SECRETS = re.compile(
    r"\b(?:sk|tvly|rk)-[A-Za-z0-9_-]{20,}|\bgsk_[A-Za-z0-9]{20,}|\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{40,}|\bAKIA[A-Z0-9]{16}\b|"
    r"\bAIza[A-Za-z0-9_-]{30,}|\bAQ\.[A-Za-z0-9_-]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY-----"
)
HOMES = re.compile(r"/(?:Users|home)/[A-Za-z0-9._-]+/")
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@(?!example\.)[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b")
LOCAL_DATA = re.compile(
    r"(?:^|/)(?:build|runs|node_modules|\.env[^/]*)(?:/|$)|\.(?:dmg|app|pkg|zip|sqlite3?|p12|key|pem|log)$|(?:^|/)(?:job|dossier|source-receipts)\.json$"
)


def audit(root):
    """Returns a list of problems. Empty means the sources are fit for a public build."""
    problems, backend = [], root / 'backend'
    try:
        files = bundle_resources.bundled(backend)
    except SystemExit as exc:
        return [str(exc)]
    names = {n for n, _ in files}

    for name, path in files:
        if name.endswith('.webp'):
            continue
        text = path.read_text(encoding='utf-8')
        if name.endswith('.py'):
            for node in ast.walk(ast.parse(text, name)):
                imported = (
                    [a.name for a in node.names]
                    if isinstance(node, ast.Import)
                    else [node.module or '']
                    if isinstance(node, ast.ImportFrom)
                    else []
                )
                for module in imported:
                    module = module.split('.')[0] + '.py'
                    if (backend / module).is_file() and module not in names:
                        problems.append(f'{name} imports {module}, which is not in the bundle list.')
        if name == 'public/index.html':
            for asset in re.findall(r'(?:src|href)="/([\w./-]+\.(?:js|css))"', text):
                if 'public/' + asset not in names:
                    problems.append(f'index.html loads {asset}, which is not in the bundle list.')

    shipped = files + [
        (str(p.relative_to(root)), p)
        for p in sorted((root / 'native').iterdir()) + sorted((root / 'licenses').iterdir())
        if p.is_file()
    ]
    for name, path in shipped:
        if name.endswith('.webp'):  # compressed pixels, not text
            continue
        text = path.read_text(encoding='utf-8', errors='replace')
        for what, pattern in (
            ('something shaped like a credential', SECRETS),
            ('a personal folder path', HOMES),
            ('an email address', EMAIL),
        ):
            m = pattern.search(text)
            if m:  # report the place, never the value
                problems.append(f'{name}:{text.count(chr(10), 0, m.start()) + 1} contains {what}.')

    for lock, fields in (
        ('runtime_lock.json', ('size', 'sha256')),
        ('opencode_lock.json', ('size', 'sha256', 'binary_size', 'binary_sha256')),
    ):
        try:
            data = json.loads((root / 'native' / lock).read_text())
            for arch in ('arm64', 'x86_64'):
                entry = data['architectures'][arch]
                if not all(
                    re.fullmatch(r'[0-9a-f]{64}', entry[f]) if 'sha256' in f else type(entry[f]) is int and entry[f] > 0
                    for f in fields
                ):
                    problems.append(f'{lock} has an incomplete {arch} entry.')
            if data['version'] not in (root / 'THIRD-PARTY-NOTICES.md').read_text():
                problems.append(f'THIRD-PARTY-NOTICES.md does not name the version in {lock}.')
        except (OSError, ValueError, KeyError, TypeError):
            problems.append(f'{lock} or THIRD-PARTY-NOTICES.md is missing or unreadable.')
    if not (root / 'licenses/OpenCode-MIT.txt').is_file():
        problems.append('licenses/OpenCode-MIT.txt is missing.')

    if (root / '.git').exists():
        tracked = subprocess.run(
            ['git', '-C', str(root), 'ls-files', '-z'], capture_output=True, text=True, check=True
        ).stdout.split('\0')
        problems += [
            f'{name} is local data or a build output, but it is tracked in the repository.'
            for name in tracked
            if LOCAL_DATA.search(name)
        ]
    return problems


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--mode', choices=['public'], required=True)
    problems = audit(p.parse_args().source.resolve(strict=True))
    if problems:
        sys.exit('Not fit for a public build:\n' + '\n'.join('- ' + x for x in problems))
    print(
        'PASS public asset audit: bundle list complete, locks and licenses present, no credentials, personal paths or local data.'
    )


if __name__ == '__main__':
    main()
