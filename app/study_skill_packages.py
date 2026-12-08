"""Install release-pinned tools in the Study Buddy skill library."""

import hashlib
import platform
import shutil
import stat
import sys
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener
from zipfile import ZipFile

from PySide6.QtCore import QLockFile

from umeko_provider_sdk.network import tls_context

HYPERFRAMES_URL = ('https://github.com/umeiko/umeko-desktop/releases/download/skills/'
                   'StuddyBuddy-hyperframes.zip')
HYPERFRAMES_SHA256 = 'e5ce94925906993c8ba62d8ea6b1485900ea58c334c4d9c604469347084a993b'
HYPERFRAMES_FOLDERS = ('hyperframes', 'hyperframes-cli', 'hyperframes-registry')
HYPERFRAMES_VERSION = '0.10.17'
MAX_ARCHIVE = 40 * 1024 * 1024
MAX_EXPANDED = 96 * 1024 * 1024


class ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if (url.scheme != 'https' or url.username or url.password or url.port
                or url.hostname not in {'github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com'}):
            raise ValueError('The skill download left the release storage')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def installed_hyperframes(library):
    install = library / ('hyperframes-' + HYPERFRAMES_VERSION)
    skills = [install / name / 'SKILL.md' for name in HYPERFRAMES_FOLDERS]
    launcher = install / 'hyperframes/scripts/plugin-cli.mjs'
    if not all(path.is_file() and path.resolve() == path for path in [*skills, launcher]):
        return {}
    return {'installed': True, 'version': HYPERFRAMES_VERSION, 'launcher': str(launcher),
            'skills': [str(path) for path in skills], 'cacheDir': str(library / 'runtime-cache')}


def download_hyperframes(archive, route):
    if not route.get('ok'):
        raise ValueError('Could not resolve the Study Buddy proxy for the skill release')
    proxy = route.get('proxy', '')
    if proxy and urlsplit(proxy).scheme not in ('http', 'https'):
        raise ValueError('Download the skill release using a direct connection or an HTTP(S) proxy')
    context = tls_context({'caFile': route.get('caFile')})
    opener = build_opener(ProxyHandler({'https': proxy} if proxy else {}), HTTPSHandler(context=context), ReleaseRedirect())
    request = Request(HYPERFRAMES_URL, headers={'User-Agent': 'Umeko-Study/1.0', 'Accept': 'application/octet-stream'})
    digest = hashlib.sha256()
    size = 0
    deadline = monotonic() + 180
    with opener.open(request, timeout=18) as response, archive.open('xb') as saved:
        while block := response.read(128 * 1024):
            size += len(block)
            if size > MAX_ARCHIVE or monotonic() > deadline:
                raise ValueError('Skill download exceeded its size or time limit')
            digest.update(block)
            saved.write(block)
    if digest.hexdigest() != HYPERFRAMES_SHA256:
        raise ValueError('Skill ZIP SHA-256 does not match the approved release')


def unpack_hyperframes(archive, directory):
    with ZipFile(archive) as package:
        found = set()
        entries = package.infolist()
        if len(entries) > 600 or sum(entry.file_size for entry in entries) > MAX_EXPANDED:
            raise ValueError('Skill ZIP exceeds its unpacked size limit')
        for entry in entries:
            name = PurePosixPath(entry.filename)
            if (not name.parts or name.parts[0] not in HYPERFRAMES_FOLDERS or name.is_absolute()
                    or any(part in ('.', '..') or part.rstrip(' .') != part for part in name.parts)
                    or any(char in entry.filename for char in '\\:\0')
                    or stat.S_ISLNK(entry.external_attr >> 16)):
                raise ValueError('Unsupported path in skill ZIP')
            destination = directory.joinpath(*name.parts)
            lower = name.as_posix().casefold()
            if lower in found:
                raise ValueError('Duplicate path in skill ZIP')
            found.add(lower)
            if entry.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                with package.open(entry) as source, destination.open('xb') as output:
                    shutil.copyfileobj(source, output)
    if not installed_hyperframes(directory.parent):
        raise ValueError('Incomplete HyperFrames skill package')


def hyperframes_supported():
    return sys.platform == 'win32' and platform.machine().lower() in ('amd64', 'x86_64')


def ensure_hyperframes(library, resolve_route):
    installed = installed_hyperframes(library)
    if installed:
        return installed
    if not hyperframes_supported():
        raise ValueError('The current HyperFrames release provides Windows x64 only')
    if library.resolve() != library:
        raise ValueError('Study Buddy skill storage cannot be redirected')
    library.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(library / '.install.lock'))
    lock.setStaleLockTime(0)
    if not lock.tryLock(1500):
        raise ValueError('Another Study Buddy is installing this skill')
    try:
        if not installed_hyperframes(library):
            with TemporaryDirectory(prefix='.install-', dir=library) as temporary:
                staging = Path(temporary)
                archive = staging / 'skills.zip'
                download_hyperframes(archive, resolve_route(HYPERFRAMES_URL))
                folder = staging / ('hyperframes-' + HYPERFRAMES_VERSION)
                folder.mkdir()
                unpack_hyperframes(archive, folder)
                folder.rename(library / folder.name)
        return installed_hyperframes(library)
    finally:
        lock.unlock()
