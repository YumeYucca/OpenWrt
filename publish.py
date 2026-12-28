"""Publish only the signed files requested by the YumeBox Nightly workflow."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile


SOURCE = 'YumeYucca/YumeBox'
DESTINATION = 'YumeYucca/YumeBox-OpenWrt'
TAG = 'pre-release'


def gh(*args):
    return subprocess.check_output(['gh', *args])


def assets(tag=TAG):
    path = f'repos/{DESTINATION}/releases/tags/{tag}'
    release = json.loads(gh('api', path))
    if release['tag_name'] != tag or release['draft'] or (tag in ('nightly', TAG) and not release['prerelease']):
        raise ValueError('Unexpected feed release')
    path = f"repos/{DESTINATION}/releases/{release['id']}/assets?per_page=100"
    pages = json.loads(gh('api', '--paginate', '--slurp', path))
    return {a['name']: a for page in pages for a in page}


def verify(remote, expected):
    for name, sha in expected.items():
        if remote.get(name, {}).get('digest') != 'sha256:' + sha:
            raise ValueError(f'Missing or corrupt feed asset: {name}')


def stage(request, folder, missing):
    artifact_id = int(request['artifact'])
    path = f'repos/{SOURCE}/actions/artifacts/{artifact_id}'
    artifact = json.loads(gh('api', path))
    run = artifact['workflow_run']
    if (artifact['name'] != 'openwrt-feed' or artifact['expired'] or run['head_branch'] != 'Moe'
            or run['head_repository_id'] != run['repository_id'] or run['id'] != int(request['run'])):
        raise ValueError('Unexpected source artifact')
    archive = folder / 'signed.zip'
    with archive.open('wb') as output:
        subprocess.run(['gh', 'api', path + '/zip'], stdout=output, check=True)
    with archive.open('rb') as raw:
        if 'sha256:' + hashlib.file_digest(raw, 'sha256').hexdigest() != artifact['digest']:
            raise ValueError('Signed artifact digest mismatch')
    with zipfile.ZipFile(archive) as bundle:
        for name in sorted(missing):
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+-]{0,199}', name):
                raise ValueError(name)
            data = bundle.read(request['sources'][name])
            if hashlib.sha256(data).hexdigest() != request['files'][name]:
                raise ValueError(name)
            (folder / name).write_bytes(data)


def publish(request):
    expected = request['files']
    remote = assets()
    missing = expected.keys() - remote.keys()
    verify(remote, {name: expected[name] for name in expected.keys() - missing})
    if missing:
        with tempfile.TemporaryDirectory() as temp:
            stage(request, Path(temp), missing)
            gh('release', 'upload', TAG, '--repo', DESTINATION, *(str(Path(temp) / name) for name in sorted(missing)))
        remote = assets()
    verify(remote, expected)
    # Retire only the snapshot already superseded before this request, never the live catalog.
    retired = request['retire']
    if retired:
        catalog = json.loads(gh('api', '-H', 'Accept: application/vnd.github.raw+json',
                                'repos/YumeYucca/Download/contents/catalogs/openwrt-nightly.json?ref=main'))
        protected = set(expected)
        for group in (catalog, catalog.get('common', {})):
            protected.update(a['href'].rsplit('/', 1)[1] for a in group.get('assets', {}).values())
        for name in sorted((set(retired) & remote.keys()) - protected):
            gh('api', '--method', 'DELETE', f"repos/{DESTINATION}/releases/assets/{remote[name]['id']}")
    print(f'Verified {len(expected)} signed files, uploaded {len(missing)}')


if __name__ == '__main__':
    request = json.loads(Path('nightly.json').read_text())
    if request.get('verify_only'):
        catalog = json.loads(gh('api', '-H', 'Accept: application/vnd.github.raw+json',
                                'repos/YumeYucca/Download/contents/catalogs/openwrt-nightly.json?ref=main'))
        expected = {a['href'].rsplit('/', 1)[1]: a['sha256'] for group in (catalog, catalog.get('common', {}))
                    for a in group.get('assets', {}).values()}
        verify(assets(), expected)
    else:
        publish(request)
