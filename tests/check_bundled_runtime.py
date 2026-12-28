"""Run with packaged CPython -I -B in an empty environment. It must not import host libraries."""

import ctypes, hashlib, http.client, io, json, os, platform, socket, sqlite3, ssl, subprocess, sys, time, urllib.request, zipfile
from pathlib import Path

here = Path(sys.executable).resolve()
root = here.parent.parent.resolve()
assert sys.version.split()[0] == '3.12.16' and Path(sys.base_prefix).resolve() == root, (
    sys.version,
    sys.base_prefix,
    here,
)
assert all(Path(entry).resolve().is_relative_to(root) for entry in sys.path), sys.path
assert os.getenv('HOME') and os.getenv('PATH') == '/usr/bin:/bin'
conn = sqlite3.connect(':memory:')
conn.execute('CREATE VIRTUAL TABLE search USING fts5(body)')
conn.execute('INSERT INTO search VALUES (?)', ('fieldwork test',))
assert conn.execute("SELECT count(*) FROM search WHERE search MATCH 'fieldwork'").fetchone()[0] == 1
conn.close()
assert ssl.create_default_context().cert_store_stats()['x509_ca'] > 0, 'No system trust anchors; HTTPS would fail'
with zipfile.ZipFile(io.BytesIO(), 'w', compression=zipfile.ZIP_DEFLATED) as z:
    z.writestr('test.txt', 'verified')
assert subprocess.check_output(
    [sys.executable, '-I', '-B', '-c', 'import sys;print(sys.base_prefix)'], text=True
).strip() == str(root)
images = ctypes.CDLL(None)
images._dyld_image_count.restype = ctypes.c_uint32
images._dyld_get_image_name.argtypes = [ctypes.c_uint32]
images._dyld_get_image_name.restype = ctypes.c_char_p
for i in range(images._dyld_image_count()):
    n = (images._dyld_get_image_name(i) or b'').decode()
    assert n.startswith(('/System/Library/', '/usr/lib/', str(root) + '/', '/System/Volumes/Preboot/Cryptexes/OS/')), (
        n,
        root,
    )
for m in list(sys.modules.values()):
    f = getattr(m, '__file__', None)
    if f and m is not sys.modules[__name__]:
        assert Path(f).resolve().is_relative_to(root), (f, root)
print(
    f'PASS bundled CPython {platform.python_version()} {platform.machine()}: relocated stdlib, system trust store, SQLite FTS5, ZIP, nested process, no host dylibs or packages.'
)
