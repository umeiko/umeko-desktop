"""Verify the trusted Mac's signed packages against the same build tested by CI."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

TEAM_REQUIREMENT = ('=anchor apple generic and certificate leaf[subject.OU] = "C44APAHF3X" '
                    'and certificate leaf[field.1.2.840.113635.100.6.1.13] exists')
APP_REQUIREMENT = TEAM_REQUIREMENT + ' and identifier "io.github.umeiko.umeko-desktop"'


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verify_metadata(report, ci):
    build = report['build']
    if (report['platform'] != ci['platform'] or report['archive'] != ci['archive']
            or report['diskImage']['name'] != ci['diskImage']['name']
            or any(build[key] != ci['build'][key] for key in ('commit', 'version', 'architecture'))
            or build['node']['version'] != ci['build']['node']['version'] or build['dirty'] is not False
            or any(report[key] != 'passed' for key in ('gui', 'pi', 'terminal'))):
        raise ValueError('Signed release does not match the verified platform build')


def verify_app(app, build):
    subprocess.run(['codesign', '--verify', '--deep', '--strict', app], check=True)
    subprocess.run(['codesign', '--verify', '-R', APP_REQUIREMENT, app], check=True)
    subprocess.run(['xcrun', 'stapler', 'validate', app], check=True)
    metadata = app / 'Contents/Frameworks/build-info.json'
    if json.loads(metadata.read_text(encoding='utf-8')) != build:
        raise ValueError('Signed app build information does not match the manifest')


def verify_packages(archive, image, report):
    if (digest(archive) != report['sha256'] or digest(image) != report['diskImage']['sha256']
            or image.stat().st_size != report['diskImage']['bytes']):
        raise ValueError('Signed package digest or size does not match its manifest')
    subprocess.run(['codesign', '--verify', '--strict', '-R', TEAM_REQUIREMENT, image], check=True)
    subprocess.run(['xcrun', 'stapler', 'validate', image], check=True)
    with tempfile.TemporaryDirectory(prefix='umeko-signed-') as tmp:
        root = Path(tmp).resolve()
        subprocess.run(['ditto', '-x', '-k', archive, root], check=True)
        verify_app(root / 'Umeko.app', report['build'])
        mount = root / 'image'
        mount.mkdir()
        subprocess.run(['hdiutil', 'attach', '-readonly', '-nobrowse', '-noautoopen',
                        '-mountpoint', mount, image], check=True)
        try:
            verify_app(mount / 'Umeko.app', report['build'])
        finally:
            subprocess.run(['hdiutil', 'detach', mount], check=True)


def use_signed_packages(repo, tag, ci, publish, releases):
    # For a same-version replacement, keep the public version untouched during validation.
    staged = next((r for r in releases if r['tag_name'] in (tag, 'signed-' + tag) and r['draft']
                   and r['target_commitish'] == ci['build']['commit']), None)
    if not staged:
        raise ValueError(f'Missing signed macOS draft for {tag} at the verified commit')
    paths = [publish / name for name in (f"Umeko-{tag}-{ci['platform']}.json", ci['archive'], ci['diskImage']['name'])]
    binary = ['--allow-escape-sequences'] if '--allow-escape-sequences' in subprocess.check_output(
        ['gh', 'api', '--help'], text=True) else []
    for path in paths:
        asset = next((a for a in staged['assets'] if a['name'] == path.name and a['state'] == 'uploaded'), None)
        if not asset:
            raise ValueError('Missing signed draft asset: ' + path.name)
        with path.open('wb') as stream:
            subprocess.run(['gh', 'api', *binary, '-H', 'Accept: application/octet-stream',
                            f"repos/{repo}/releases/assets/{asset['id']}"], stdout=stream, check=True)
        if asset['digest'] != 'sha256:' + digest(path):
            raise ValueError('Signed draft download failed verification: ' + path.name)
    metadata, archive, image = paths
    report = json.loads(metadata.read_text(encoding='utf-8'))
    verify_metadata(report, ci)
    verify_packages(archive, image, report)
    for path in (archive, image):
        path.with_name(path.name + '.sha256').write_text(digest(path) + '  ' + path.name + '\n', encoding='ascii')
    return archive.stat().st_size, image.stat().st_size
