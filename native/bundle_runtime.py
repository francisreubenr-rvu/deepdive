"""Construct an offline, pinned, relocatable CPython distribution from a trusted release.
No accounts, system installation, personal Python tree, uploads, or local site-packages.
Only --fetch downloads; preparing, signing or running the app never downloads anything.
"""

from pathlib import Path, PurePosixPath
import argparse, hashlib, json, os, platform, shutil, stat, subprocess, sys, tarfile, tempfile
from urllib.parse import quote
from contextlib import contextmanager

lock = json.loads(Path(__file__).with_name('runtime_lock.json').read_text())


def description(arch):
    a = lock['architectures'][arch]
    version = lock['version']
    release = lock['release']
    asset = f"cpython-{version}+{release}-{a['target']}-pgo+lto-full.tar.zst"
    url = f"https://github.com/astral-sh/python-build-standalone/releases/download/{release}/{quote(asset)}"
    return a, url, f'cpython-{version}-{release}-{arch}.tar.zst'


def verify(path, a):
    if path.is_symlink() or not path.is_file() or path.stat().st_size != a['size']:
        return False
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest() == a['sha256']


def fetch(cache, arch):
    a, url, name = description(arch)
    download(url, cache / name, a)


def download(url, path, a):
    """Download one locked release file. Nothing that fails its size and SHA-256 check is kept."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if verify(path, a):
        print('Verified cached upstream release:', path.name)
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='download-', suffix='.tmp', delete=False) as f:
        tmp = Path(f.name)
    try:
        subprocess.run(
            [
                '/usr/bin/curl',
                '--fail',
                '--location',
                '--proto',
                '=https',
                '--proto-redir',
                '=https',
                '--silent',
                '--show-error',
                '--connect-timeout',
                '15',
                '--max-time',
                '300',
                '-o',
                str(tmp),
                url,
            ],
            check=True,
        )
        if not verify(tmp, a):
            raise SystemExit('Download does not match the locked upstream SHA-256/size. Not installed.')
        tmp.replace(path)
        print('Verified upstream release:', path.name)
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def stream(path):
    # Build-time only. Apple's libarchive with Zstandard support can unpack even if
    # build Python lacks compression.zstd; use a zstd executable otherwise.
    try:
        from compression import zstd
    except ImportError:
        zstd = None
    if zstd:
        with zstd.open(path, 'rb') as f:
            yield f
    else:
        exe = shutil.which('zstd')
        if not exe:
            raise SystemExit(
                'Build requires Python 3.14+ or zstd to unpack the locked archive. End users do not need either.'
            )
        child = subprocess.Popen([exe, '-dc', str(path)], stdout=subprocess.PIPE)
        try:
            yield child.stdout
        finally:
            child.stdout.close()
            code = child.wait()
            if code and code not in (-13, 141):
                raise RuntimeError('Cannot decompress verified archive')


def mapped(parts):
    if parts[:2] == ('python', 'licenses') and len(parts) == 3 and parts[2].startswith('LICENSE.'):
        return Path('notices', parts[2])
    if parts == ('python', 'install', 'bin', 'python3.12'):
        return Path('bin/python3')
    if parts == ('python', 'install', 'lib', 'libpython3.12.dylib'):
        return Path('lib/libpython3.12.dylib')
    if parts[:4] != ('python', 'install', 'lib', 'python3.12') or len(parts) < 5:
        return None
    rel = parts[4:]
    name = rel[-1]
    # Select only standard-library source, encodings, data and native extensions.
    # No tests, arbitrary tools, build configs, package manager or third-party packages.
    if any(
        x in ('test', 'tests', '__pycache__', 'site-packages', 'ensurepip', 'idlelib', 'tkinter', 'turtledemo', 'venv')
        or x.startswith('config-')
        for x in rel
    ):
        return None
    if name.startswith(('_tkinter.', '_test', '_ctypes_test.', 'xxlimited.', 'xxlimited_', 'xxsubtype.')):
        return None
    if not (name.endswith(('.py', '.so', '.pem', '.json', '.txt', '.pickle'))):
        return None
    return Path('lib', 'python3.12', *rel)


def unpack(cache, dst, arch):
    a, url, name = description(arch)
    path = cache / name
    if not verify(path, a):
        raise SystemExit(
            'Bundled runtime missing or checksum failed. Run ./build_native.sh --fetch-runtime, then rebuild.'
        )
    if dst.exists():
        raise SystemExit('Runtime destination must be absent (new staging directory required).')
    dst.mkdir(parents=True)
    meta = None
    files = 0
    with stream(path) as raw, tarfile.open(fileobj=raw, mode='r|') as tf:
        for member in tf:
            posix = PurePosixPath(member.name)
            parts = posix.parts
            if posix.is_absolute() or '..' in parts:
                raise SystemExit('Invalid archive path')
            if parts == ('python', 'PYTHON.json'):
                meta = json.load(tf.extractfile(member))
                continue
            dest = mapped(parts)
            if dest is None or member.isdir():
                continue
            if not member.isfile():
                raise SystemExit('Non-regular member in runtime manifest: ' + member.name)
            target = dst / dest
            target.parent.mkdir(exist_ok=True, parents=True)
            with tf.extractfile(member) as inp, target.open('xb') as out:
                shutil.copyfileobj(inp, out)
            target.chmod(0o755 if dest == Path('bin/python3') else 0o644)
            files += 1
    if not meta or meta['target_triple'] != a['target'] or meta['python_version'] != lock['version']:
        raise SystemExit('Unexpected target or version in upstream manifest')
    for required in [
        'bin/python3',
        'lib/libpython3.12.dylib',
        'lib/python3.12/os.py',
        'notices/LICENSE.cpython.txt',
        'notices/LICENSE.openssl-3.txt',
        'notices/LICENSE.sqlite.txt',
    ]:
        if not (dst / required).is_file():
            raise SystemExit('Missing runtime member: ' + required)
    (dst / 'notices' / 'UPSTREAM.json').write_text(
        json.dumps(
            {
                'source': lock['source'],
                'url': url,
                'archive_sha256': a['sha256'],
                'runtime': lock['version'],
                'target': a['target'],
                'licenses': meta['licenses'],
                'deployment_target': meta.get('apple_sdk_deployment_target'),
                'components': {
                    k: [dict((f, v.get(f)) for f in ('licenses', 'license_paths', 'license_public_domain')) for v in vs]
                    for k, vs in meta['build_info']['extensions'].items()
                },
            },
            indent=2,
        )
        + '\n'
    )
    print('Verified and staged', files, 'runtime files, upstream attribution and license notices.')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--cache', type=Path, required=True)
    p.add_argument('--dest', type=Path)
    p.add_argument('--fetch', action='store_true')
    p.add_argument('--arch', default=platform.machine(), choices=lock['architectures'])
    args = p.parse_args()
    if args.fetch:
        fetch(args.cache, args.arch)
    if args.dest:
        unpack(args.cache, args.dest, args.arch)


if __name__ == '__main__':
    main()
