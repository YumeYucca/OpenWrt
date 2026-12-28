"""One-time import of the signed full, quick and retained Nightly snapshots."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess


def gh(*args):
    return subprocess.check_output(['gh', *args])


def catalog(ref):
    path = 'repos/YumeYucca/download/contents/catalogs/openwrt-nightly.json?ref=' + ref
    return json.loads(gh('api', '-H', 'Accept: application/vnd.github.raw+json', path))


def assets():
    path = f'repos/YumeYucca/YumeBox-OpenWrt/releases/{release_id}/assets?per_page=100'
    pages = json.loads(gh('api', '--paginate', '--slurp', path))
    return {a['name']: a['digest'] for page in pages for a in page}


def copy(name):
    path = Path(name)
    subprocess.run(['curl', '-fsSL', '--retry', '5', '--max-time', '180', '-o', name, base + name], check=True)
    with path.open('rb') as stream:
        if 'sha256:' + hashlib.file_digest(stream, 'sha256').hexdigest() != expected[name]:
            raise ValueError(name)
    gh('release', 'upload', 'pre-release', name)
    path.unlink()


base = 'https://github.com/YumeYucca/YumeBox/releases/download/pre-release/'
current = catalog('9a306cc000e8b379bc9a13313b1be5d0655c710e')
previous = catalog('2fc1155a4eaeafebe40f7bd1d0e79d51e171ee2c')
expected = {}
for group in [current, current['common'], previous['common']]:
    for asset in group['assets'].values():
        name = asset['href'].removeprefix(base)
        if '/' in name or not name[0].isalnum() or Path(name).exists():
            raise ValueError(name)
        expected[name] = 'sha256:' + asset['sha256']
if len(expected) != 205:
    raise ValueError('Unexpected snapshot size')
release_id = json.loads(gh('release', 'view', 'pre-release', '--json', 'databaseId'))['databaseId']
with ThreadPoolExecutor(max_workers=4) as pool:
    list(pool.map(copy, sorted(expected.keys() - assets().keys())))
if assets() != expected:
    raise ValueError('Incomplete or corrupt import')
print('Verified all 205 signed feed assets')
