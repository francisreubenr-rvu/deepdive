"""Stage the pinned OpenCode CLI from its official release. Only --fetch downloads.

The binary keeps the publisher's own Developer ID signature. It is already hardened and timestamped,
and signing it again would drop the entitlements its JavaScript engine needs.
"""

from pathlib import Path
import argparse, hashlib, json, platform, shutil, zipfile
from bundle_runtime import download, verify

LOCK = json.loads(Path(__file__).with_name('opencode_lock.json').read_text())
LICENSE = Path(__file__).resolve().parent.parent / 'licenses/OpenCode-MIT.txt'


def description(arch, lock=LOCK):
    a = lock['architectures'][arch]
    return a, lock['source'].replace('/tag/', '/download/') + '/' + a['asset'], f"opencode-{lock['version']}-{arch}.zip"


def fetch(cache, arch, lock=LOCK):
    a, url, name = description(arch, lock)
    download(url, cache / name, a)


def unpack(cache, dst, arch, lock=LOCK):
    a, url, name = description(arch, lock)
    path = cache / name
    if not verify(path, a):
        raise SystemExit(
            'Bundled OpenCode missing or checksum failed. Run ./build_native.sh --fetch-runtime, then rebuild.'
        )
    if dst.exists():
        raise SystemExit('OpenCode destination must be absent (new staging directory required).')
    dst.mkdir(parents=True)
    target, h = dst / 'opencode', hashlib.sha256()
    with zipfile.ZipFile(path) as z:
        info = z.getinfo('opencode')
        if info.file_size != a['binary_size']:
            raise SystemExit('Unexpected OpenCode binary size in the verified archive.')
        with z.open(info) as inp, target.open('xb') as out:
            for block in iter(lambda: inp.read(1024 * 1024), b''):
                h.update(block)
                out.write(block)
    if h.hexdigest() != a['binary_sha256']:
        target.unlink()
        raise SystemExit('OpenCode binary does not match the locked SHA-256.')
    target.chmod(0o755)
    shutil.copyfile(LICENSE, dst / 'LICENSE')
    (dst / 'UPSTREAM.json').write_text(
        json.dumps(
            {
                'source': lock['source'],
                'url': url,
                'version': lock['version'],
                'archive_sha256': a['sha256'],
                'binary_sha256': a['binary_sha256'],
                'license': 'MIT',
                'publisher_team_id': lock['team_id'],
            },
            indent=2,
        )
        + '\n'
    )
    print('Verified and staged OpenCode', lock['version'], arch, 'with its license.')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--cache', type=Path, required=True)
    p.add_argument('--dest', type=Path)
    p.add_argument('--fetch', action='store_true')
    p.add_argument('--arch', default=platform.machine(), choices=LOCK['architectures'])
    args = p.parse_args()
    if args.fetch:
        fetch(args.cache, args.arch)
    if args.dest:
        unpack(args.cache, args.dest, args.arch)


if __name__ == '__main__':
    main()
