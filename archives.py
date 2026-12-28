"""One verified OpenWrt download per firmware and architecture, independent of the signed feed."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from publish import DESTINATION, SOURCE, assets, gh, verify


TAG = 'nightly'
BUNDLE = re.compile(r'YumeBox-openwrt-(?:24\.10|25\.12|SNAPSHOT)-[a-zA-Z0-9_-]+-v[\d.]+-\d{6}\.\d+\.tar\.gz')


def live_files():
    catalog = json.loads(gh('api', '-H', 'Accept: application/vnd.github.raw+json',
                            'repos/YumeYucca/Download/contents/catalogs/pre-release.json?ref=main'))
    return {row['name']: row['sha256'] for row in catalog['packages']['openwrt']}


def upload(files, run=None):
    remote = assets(TAG)
    if not files or not all(BUNDLE.fullmatch(n) for n in files):
        raise ValueError('Unexpected package request')
    verify(remote, {n: files[n] for n in remote.keys() & files.keys()})
    missing = files.keys() - remote.keys()
    if not missing:
        return
    if run:
        root = f'repos/{SOURCE}/actions/runs/{int(run)}'
        source = json.loads(gh('api', root))
        if (source['head_repository']['full_name'] != SOURCE or source['head_branch'] not in ('Moe', 'Dev', 'Yume')
                or source['path'] != '.github/workflows/ci-channel.yml' or source['event'] == 'pull_request'):
            raise ValueError('Unexpected source build')
        pages = json.loads(gh('api', '--paginate', '--slurp', root + '/artifacts?per_page=100'))
        artifacts = {a['name']: a for page in pages for a in page['artifacts'] if not a['expired']}
        verify(artifacts, {n: files[n] for n in missing})

    def copy(name):
        path = Path(tmp) / name
        if run:
            with path.open('wb') as output:
                subprocess.run(['gh', 'api', f"repos/{SOURCE}/actions/artifacts/{artifacts[name]['id']}/zip"],
                               stdout=output, check=True)
        else:
            subprocess.run(['curl', '-fsSL', '--retry', '5', '-o', path,
                            f'https://github.com/{SOURCE}/releases/download/pre-release/{name}'], check=True)
        with path.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != files[name]:
                raise ValueError(name)
        gh('release', 'upload', TAG, '--repo', DESTINATION, str(path))
        path.unlink()

    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(copy, sorted(missing)))
    verify(assets(TAG), files)
    print(f'Uploaded and verified {len(missing)} packages')


def retire(files):
    live = live_files()
    remote = assets(TAG)
    verify(remote, live)
    if live.keys() & files.keys() or not all(BUNDLE.fullmatch(name) for name in files):
        raise ValueError('Refusing to remove live or unrelated files')
    verify(remote, {n: files[n] for n in files.keys() & remote.keys()})
    for name in sorted(files.keys() & remote.keys()):
        gh('api', '--method', 'DELETE', f"repos/{DESTINATION}/releases/assets/{remote[name]['id']}")


if __name__ == '__main__':
    if os.environ['GITHUB_EVENT_NAME'] == 'workflow_dispatch':
        upload(live_files())
    else:
        request = json.loads(Path('archives.json').read_text())
        if 'retire' in request:
            retire(request['retire'])
        else:
            upload(request['files'], request['run'])
