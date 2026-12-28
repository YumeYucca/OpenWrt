"""Publish only the signed stable package-manager feed from the main release run."""
import json
import os
from pathlib import Path
import re
import tempfile

from publish import DESTINATION, SOURCE, assets, gh, stage, verify


def publish(request):
    tag, files = request['tag'], request['files']
    if not re.fullmatch(r'feed-v\d+\.\d+\.\d+', tag) or 'feed.json' not in files or any(
            name.endswith('.tar.gz') or name.startswith('YumeBox-') for name in files):
        raise ValueError('Expected only signed OpenWrt feed assets')
    run = int(request['run'])
    root = f'repos/{SOURCE}/actions/runs/{run}'
    source = json.loads(gh('api', root))
    if (source['head_repository']['full_name'] != SOURCE or source['head_branch'] != 'Moe'
            or source['path'] != '.github/workflows/release.yml' or source['event'] != 'workflow_dispatch'):
        raise ValueError('Unexpected stable release source')
    result = json.loads(gh('api', root + '/artifacts?name=openwrt-feed&per_page=100'))
    artifact, = [a for a in result['artifacts'] if a['name'] == 'openwrt-feed' and not a['expired']]
    signed = dict(artifact=artifact['id'], run=run, files=files, sources={n: n for n in files})
    releases = json.loads(gh('api', '--paginate', '--slurp', f'repos/{DESTINATION}/releases?per_page=100'))
    release = next((r for page in releases for r in page if r['tag_name'] == tag), None)
    if not release:
        gh('release', 'create', tag, '--draft', '--prerelease', '--target', os.environ['GITHUB_SHA'],
           '--title', f'YumeBox OpenWrt {tag}', '--notes', 'Signed opkg and apk repository files.')
    release_id = json.loads(gh('release', 'view', tag, '--json', 'databaseId'))['databaseId']
    path = f'repos/{DESTINATION}/releases/{release_id}'
    release = json.loads(gh('api', path))
    remote = {a['name']: a for a in release['assets']}
    if remote.keys() - files.keys() or release['tag_name'] != tag:
        raise ValueError('Unexpected feed inventory')
    verify(remote, {n: files[n] for n in remote})
    if release['draft']:
        missing = files.keys() - remote.keys()
        if missing:
            with tempfile.TemporaryDirectory() as tmp:
                stage(signed, Path(tmp), missing)
                gh('release', 'upload', tag, '--repo', DESTINATION, *(str(Path(tmp) / n) for n in sorted(missing)))
        staged = {a['name']: a for a in json.loads(gh('api', path))['assets']}
        if staged.keys() != files.keys():
            raise ValueError('Unexpected stable draft')
        verify(staged, files)
        gh('release', 'edit', tag, '--draft=false', '--latest=false', '--prerelease')
    verify(assets(tag), files)


if __name__ == '__main__':
    request = json.loads(Path('stable.json').read_text())
    if request.get('verify_only'):
        latest = json.loads(gh('api', f'repos/{SOURCE}/releases/latest'))
        print('Current YumeBox release:', latest['tag_name'])
    else:
        publish(request)
