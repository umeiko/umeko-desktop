"""Official pet catalog. Network and image work runs on host workers."""
from contextlib import contextmanager, suppress
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PySide6.QtGui import QImageReader

from .pet_packs import BUILTIN_APPEARANCES, MAX_BYTES, import_pack

REPOSITORY = 'umeiko/umeko-desktop-pets'
BASE = f'https://raw.githubusercontent.com/{REPOSITORY}/main/'
LIMIT = 4 * 1024 * 1024


def validate(data):
    if (not isinstance(data, dict) or data.get('format') != 'umeko-desktop-pets-catalog'
            or type(data.get('version')) is not int or data['version'] != 1
            or not isinstance(data.get('categories'), list) or not isinstance(data.get('pets'), list)):
        raise ValueError('Invalid catalog')
    categories = {}
    for category in data['categories']:
        if not isinstance(category, dict):
            raise ValueError('Invalid category')
        key, name = category.get('id'), category.get('name')
        if (not isinstance(key, str) or not re.fullmatch('[a-z][a-z0-9-]{0,47}', key)
                or key in categories or not isinstance(name, str) or not name.strip()
                or len(name) > 80 or not name.isprintable() or '<' in name or '>' in name):
            raise ValueError('Invalid category')
        categories[key] = name
    seen = set()
    for row in data['pets']:
        if not isinstance(row, dict) or any(not isinstance(row.get(k), str) for k in
                ('id', 'sha256', 'preview', 'download', 'name', 'category', 'version')):
            raise ValueError('Invalid entry')
        identifier = row['id']
        if (not re.fullmatch('[a-z][a-z0-9-]{0,47}', identifier)
                or identifier in seen or identifier in BUILTIN_APPEARANCES
                or not isinstance(row.get('description', ''), str)
                or not re.fullmatch('[a-z][a-z0-9-]{0,47}', row['category'])
                or len(row['name']) > 80 or len(row.get('description', '')) > 400
                or len(row['version']) > 32
                or not re.fullmatch('[0-9a-fA-F]{64}', row['sha256'])
                or type(row.get('bytes')) is not int or not 0 < row['bytes'] <= MAX_BYTES):
            raise ValueError('Invalid pet')
        seen.add(identifier)
        for key, prefix, suffix in [('preview', 'preview/', '.png'), ('download', 'dist/', '.zip')]:
            path = row[key]
            if (not path.startswith(prefix) or not path.endswith(suffix)
                    or any(not re.fullmatch(r'[\w-][\w.-]*', part, re.ASCII) for part in path.split('/'))):
                raise ValueError('Invalid catalog path')
    return data['pets']


def parse_catalog(path):
    data = json.loads(path.read_bytes())
    rows = validate(data)
    categories = [{k: item[k] for k in ('id', 'name')} for item in data['categories']]
    if not categories:
        categories = [dict(id=k, name=k) for k in dict.fromkeys(row['category'] for row in rows)]
    return rows, categories


@contextmanager
def temporary_folder(parent):
    temp = tempfile.TemporaryDirectory(dir=parent, prefix='tmp-', ignore_cleanup_errors=True)
    try:
        yield temp.name
    finally:
        for delay in (0, 0.05, 0.1):
            if delay:
                time.sleep(delay)
            try:
                shutil.rmtree(temp.name)
                break
            except FileNotFoundError:
                break
            except OSError:
                continue
        with suppress(OSError):
            temp.cleanup()


def check_cancel(event):
    if event.is_set():
        raise InterruptedError()


# Only retain the helper's public vocabulary, never arbitrary subprocess output.
_DETAIL = re.compile(
    r'(?:ECONNRESET|ETIMEDOUT|EPIPE|EAI_AGAIN|EINCOMPLETE|ERR_STREAM_PREMATURE_CLOSE|'
    r'ECONNABORTED|PROXY|ENOTFOUND|ECONNREFUSED|EACCES|EPERM|ENOSPC|EEXIST|ENOENT|'
    r'SELF_SIGNED_CERT_IN_CHAIN|DEPTH_ZERO_SELF_SIGNED_CERT|UNABLE_TO_GET_ISSUER_CERT_LOCALLY|'
    r'UNABLE_TO_VERIFY_LEAF_SIGNATURE|CERT_HAS_EXPIRED|CERT_NOT_YET_VALID|ERR_TLS_CERT_ALTNAME_INVALID|'
    r'CERT_REVOKED|HTTP [1-5][0-9]{2}|Invalid origin|Invalid path|Invalid limit|Redirect blocked|'
    r'Size limit exceeded|Unexpected response|Download failed)\b')
_STAGES = ('Download failed', 'Length mismatch', 'Digest mismatch', 'Manifest mismatch',
           'Already installed', 'Import failed', 'Commit failed')


def safe_reason(exc):
    message = str(exc)
    if message == 'Download failed (ETIMEDOUT)':
        return message
    if re.fullmatch(r'Download failed \(rc=-?[0-9]{1,10}(?:: ' + _DETAIL.pattern + r')?\)', message):
        return message
    for stage in _STAGES:
        if message.startswith(stage):
            return stage
    detail = _DETAIL.match(message)
    return detail[0] if detail else 'Unknown error'


def fetch(root, path, destination, limit, cancel, timeout=180):
    from . import windows_job
    from .pi_runtime import node_executable
    from .update import update_environment
    from .update_proxy import system_proxy

    url = BASE + path
    env = update_environment()
    environment = {key: env.value(key) for key in env.keys()}
    environment['UMEKO_UPDATE_PROXY'] = system_proxy(url)
    check_cancel(cancel)
    with tempfile.TemporaryFile() as err_stream, subprocess.Popen(
            [node_executable(), str(root / 'runtime/pet-catalog.mjs')],
            env=environment, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=err_stream, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as proc:
        job = None
        try:
            windows_job.assign_subprocess(proc)
            if sys.platform == 'win32':
                try:
                    job = windows_job.create_kill_on_close_job()
                    windows_job.expect(windows_job.assign_job(job, int(proc._handle)))
                except OSError:
                    if job:
                        windows_job.close_handle(job)
                    job = None
            with proc.stdin:
                proc.stdin.write(json.dumps(dict(url=url, destination=str(destination), limit=limit)).encode())
            deadline = time.monotonic() + timeout
            while proc.poll() is None:
                if cancel.wait(0.1):
                    raise InterruptedError()
                if time.monotonic() >= deadline:
                    raise TimeoutError('Download failed (ETIMEDOUT)')
            if proc.returncode:
                err_stream.seek(0)
                detail = _DETAIL.match(err_stream.read(256).decode('utf8', 'replace').strip())
                reason = f': {detail[0]}' if detail else ''
                raise OSError(f'Download failed (rc={proc.returncode}{reason})')
        finally:
            if job:
                windows_job.close_handle(job)
            if proc.poll() is None:
                if sys.platform == 'win32' and job is None:
                    with suppress(OSError, subprocess.TimeoutExpired):
                        subprocess.run([str(Path(os.environ.get('SystemRoot', 'C:/Windows')) / 'System32' / 'taskkill.exe'), '/PID', str(proc.pid), '/T', '/F'], timeout=5,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                proc.kill()


def valid_png(path):
    if not path.is_file() or path.stat().st_size > LIMIT:
        return False
    reader = QImageReader(str(path))
    reader.setDecideFormatFromContent(True)
    size = reader.size()
    return (bytes(reader.format()) == b'png' and 1 <= size.width() <= 2048
            and 1 <= size.height() <= 2048 and not reader.read().isNull())


class Catalog:
    def __init__(self, root, profile, directory):
        self.root = root
        self.cache = profile / 'pet-catalog'
        self.staging = directory / 'catalog-staging'
        self.packs = directory / 'appearances'
        self.sweep()

    def sweep(self):
        shutil.rmtree(self.staging, ignore_errors=True)
        for folder in (self.cache, self.cache / 'previews'):
            for path in folder.glob('tmp-*'):
                shutil.rmtree(path, ignore_errors=True)

    def refresh(self, cancel):
        self.cache.mkdir(parents=True, exist_ok=True)
        cache = self.cache / 'catalog.json'
        try:
            with temporary_folder(self.cache) as tmp:
                path = Path(tmp) / cache.name
                fetch(self.root, cache.name, path, LIMIT, cancel)
                rows, categories = parse_catalog(path)
                path.replace(cache)
                return rows, categories, False
        except (OSError, ValueError):
            check_cancel(cancel)
            return (*parse_catalog(cache), True)

    def preview(self, row, cancel):
        folder = self.cache / 'previews'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (row['id'] + '-' + row['sha256'][:16] + '.png')
        if not valid_png(path):
            with temporary_folder(folder) as tmp:
                image = Path(tmp) / 'preview.png'
                fetch(self.root, row['preview'], image, LIMIT, cancel)
                if not valid_png(image):
                    raise ValueError('Invalid preview')
                image.replace(path)
        return path.resolve().as_uri()

    def install(self, row, cancel):
        stage = 'Commit failed'
        try:
            identifier = row['id']
            target = self.packs / identifier
            if identifier in BUILTIN_APPEARANCES or target.exists() or target.is_symlink():
                raise ValueError('Already installed')

            def verify(value):
                if value['id'] != identifier or value.get('packVersion', row['version']) != row['version']:
                    raise ValueError('Manifest mismatch')
                check_cancel(cancel)

            stage = 'Download failed'
            self.staging.mkdir(parents=True, exist_ok=True)
            with temporary_folder(self.staging) as tmp:
                path = Path(tmp) / 'pet.zip'
                fetch(self.root, row['download'], path, row['bytes'], cancel, timeout=600)
                check_cancel(cancel)
                if path.stat().st_size != row['bytes']:
                    raise ValueError('Length mismatch')
                digest = hashlib.sha256()
                with path.open('rb') as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b''):
                        check_cancel(cancel)
                        digest.update(block)
                if digest.hexdigest() != row['sha256'].lower():
                    raise ValueError('Digest mismatch')
                # Keep the validated pack private until the catalog identity matches.
                unpacked = Path(tmp) / 'verified'
                stage = 'Import failed'
                value = import_pack(path, unpacked)
                stage = 'Manifest mismatch'
                verify(value)
                stage = 'Commit failed'
                self.packs.mkdir(parents=True, exist_ok=True)
                for delay in (0, 0.05, 0.15, 0.3):
                    if delay:
                        cancel.wait(delay)
                    check_cancel(cancel)
                    if target.exists() or target.is_symlink():
                        raise ValueError('Already installed')
                    try:
                        (unpacked / identifier).rename(target)
                        return value
                    except PermissionError:
                        if delay == 0.3:
                            raise
        except InterruptedError:
            raise
        except Exception as exc:
            if isinstance(exc, ValueError) and str(exc) in _STAGES:
                raise
            if stage == 'Download failed' and safe_reason(exc).startswith(stage):
                raise OSError(safe_reason(exc)) from None
            raise OSError(stage) from None
