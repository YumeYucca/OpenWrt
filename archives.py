"""Publish firmware archives separately from the signed package-manager feeds."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from publish import DESTINATION, SOURCE, assets, gh, stage, verify


TAG = 'nightly'
BUNDLE = re.compile(r'YumeBox-openwrt-(?:24\.10|25\.12|SNAPSHOT)-[a-zA-Z0-9_-]+-v[\d.]+-\d{6}\.\d+\.tar\.gz')


def live_files():
    catalog = json.loads(gh('api', '-H', 'Accept: application/vnd.github.raw+json',
                            'repos/YumeYucca/Download/contents/catalogs/pre-release.json?ref=main'))
    return {row['name']: row['sha256'] for row in catalog['packages']['openwrt']}


def source_artifacts(run, stable):
    root = f'repos/{SOURCE}/actions/runs/{int(run)}'
    source = json.loads(gh('api', root))
    workflow = 'release' if stable else 'ci-channel'
    branches = ('Moe',) if stable else ('Moe', 'Dev', 'Yume')
    if (source['head_repository']['full_name'] != SOURCE or source['head_branch'] not in branches
            or source['path'] != f'.github/workflows/{workflow}.yml'
            or source['event'] not in ('workflow_dispatch', 'push', 'schedule')):
        raise ValueError('Unexpected source build')
    pages = json.loads(gh('api', '--paginate', '--slurp', root + '/artifacts?per_page=100'))
    return {a['name']: a for page in pages for a in page['artifacts'] if not a['expired']}


def download(folder, files, artifacts):
    verify(artifacts, files)

    def copy(name):
        path = folder / name
        with path.open('wb') as output:
            subprocess.run(['gh', 'api', f"repos/{SOURCE}/actions/artifacts/{artifacts[name]['id']}/zip"],
                           stdout=output, check=True, timeout=300)
        with path.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != files[name]:
                raise ValueError(name)
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(copy, sorted(files)))


def publish_group(tag, files, prepare):
    stable = tag != TAG
    if stable:
        releases = json.loads(gh('api', '--paginate', '--slurp', f'repos/{DESTINATION}/releases?per_page=100'))
        release = next((r for page in releases for r in page if r['tag_name'] == tag), None)
        if not release:
            gh('release', 'create', tag, '--draft', '--target', os.environ['GITHUB_SHA'],
               '--title', f'YumeBox OpenWrt {tag}', '--notes', f'OpenWrt packages for YumeBox {tag}.')
        release_id = json.loads(gh('release', 'view', tag, '--json', 'databaseId'))['databaseId']
        def inventory():
            return json.loads(gh('api', f'repos/{DESTINATION}/releases/{release_id}'))
        release = inventory()
        remote = {a['name']: a for a in release['assets']}
        if not release['draft'] or remote.keys() - files.keys():
            if remote.keys() != files.keys() or release['draft']:
                raise ValueError('Unexpected stable inventory')
            verify(remote, files)
            return
    else:
        remote = assets(tag)
    verify(remote, {n: files[n] for n in files.keys() & remote.keys()})
    missing = {n: files[n] for n in files.keys() - remote.keys()}
    if missing:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            prepare(folder, missing)
            gh('release', 'upload', tag, '--repo', DESTINATION, *(str(folder / n) for n in sorted(missing)))
    if stable:
        staged = {a['name']: a for a in inventory()['assets']}
        if staged.keys() != files.keys():
            raise ValueError('Unexpected stable draft')
        verify(staged, files)
        feed = tag.startswith('feed-')
        gh('release', 'edit', tag, '--draft=false', '--latest=false' if feed else '--latest',
           '--prerelease' if feed else '--prerelease=false')
    verify(assets(tag), files)
    print(f'Verified {len(files)} {tag} files, uploaded {len(missing)}')


def publish(request):
    tag = request.get('tag', TAG)
    stable = tag != TAG
    if stable and not re.fullmatch(r'v\d+\.\d+\.\d+', tag):
        raise ValueError('Invalid release tag')
    pattern = re.compile(r'YumeBox-openwrt-[\w.-]+-' + re.escape(tag) + r'\.tar\.gz') if stable else BUNDLE
    files = request['files']
    if not files or not all(pattern.fullmatch(name) for name in files):
        raise ValueError('Unexpected package request')
    artifacts = source_artifacts(request['run'], stable)
    if stable and request.get('feed'):
        feed = request['feed']
        signed = dict(artifact=artifacts['openwrt-feed']['id'], run=request['run'], files=feed,
                      sources={n: n for n in feed})
        publish_group('feed-' + tag, feed, lambda folder, missing: stage(signed, folder, missing))
    publish_group(tag, files, lambda folder, missing: download(folder, missing, artifacts))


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
    request = (json.loads(Path('archives.json').read_text())
               if os.environ['GITHUB_EVENT_NAME'] == 'push' else {'verify_only': True})
    if request.get('verify_only'):
        verify(assets(TAG), live_files())
    elif 'retire' in request:
        retire(request['retire'])
    else:
        publish(request)
