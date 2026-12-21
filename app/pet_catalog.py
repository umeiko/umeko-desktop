"""Unified skin repository & catalog engine (pets v1/v2 + main characters).

Supports both the built-in official HTTPS raw repository and user-configured
custom/intranet Git or HTTPS skin repositories conforming to SKIN_REPO_SPEC.md.
Network, Git, and image validation work runs on host worker threads.
"""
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
from urllib.parse import urlsplit

from PySide6.QtGui import QImageReader

from .characters import BUILTINS as BUILTIN_CHARACTERS, read_character, unpack_character_zip
from .git_install import GitSource, fetch_skin_repo_files, parse_git_source, sanitize_git_url
from .pet_packs import BUILTIN_APPEARANCES, MAX_BYTES, import_pack

REPOSITORY = 'umeiko/umeko-desktop-pets'
BASE = f'https://raw.githubusercontent.com/{REPOSITORY}/main/'
LIMIT = 4 * 1024 * 1024
CHARACTER_MAX_BYTES = 96 * 1024 * 1024 + 131072

OFFICIAL_REPO_ID = 'official'
OFFICIAL_REPOSITORY = {
    'id': OFFICIAL_REPO_ID,
    'name': 'Umeko 官方皮肤仓库',
    'englishName': 'Umeko Official Skin Repository',
    'url': f'https://github.com/{REPOSITORY}.git',
    'displayUrl': f'https://github.com/{REPOSITORY}.git',
    'rawBase': BASE,
    'transport': 'https-raw',
    'builtin': True,
}

_ID_RE = re.compile(r'[a-z][a-z0-9-]{0,47}')
_PATH_PART_RE = re.compile(r'[\w-][\w.-]*', re.ASCII)


def _clean_text(value, limit, *, allow_empty=False):
    if not isinstance(value, str):
        raise ValueError('Invalid text')
    if not allow_empty and not value.strip():
        raise ValueError('Invalid text')
    if len(value) > limit or (value and (not value.isprintable() or '<' in value or '>' in value)):
        raise ValueError('Invalid text')
    return value


def _validate_catalog_path(path, prefix, suffix):
    if (not isinstance(path, str) or not path.startswith(prefix) or not path.endswith(suffix)
            or any(not _PATH_PART_RE.fullmatch(part) for part in path.split('/'))):
        raise ValueError('Invalid catalog path')
    return path


def _validate_tags(raw):
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > 24:
        raise ValueError('Invalid tags')
    tags = []
    for item in raw:
        text = _clean_text(item, 48).strip()
        if text not in tags:
            tags.append(text)
    return tags


def _validate_categories(raw):
    if not isinstance(raw, list):
        raise ValueError('Invalid catalog')
    categories = []
    seen = set()
    for category in raw:
        if not isinstance(category, dict):
            raise ValueError('Invalid category')
        key, name = category.get('id'), category.get('name')
        if (not isinstance(key, str) or not _ID_RE.fullmatch(key)
                or key in seen or not isinstance(name, str) or not name.strip()
                or len(name) > 80 or not name.isprintable() or '<' in name or '>' in name):
            raise ValueError('Invalid category')
        english = category.get('englishName', '')
        if english:
            _clean_text(english, 80)
        seen.add(key)
        item = {'id': key, 'name': name}
        if english:
            item['englishName'] = english
        categories.append(item)
    return categories


def _validate_collections(raw):
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError('Invalid collections')
    collections = []
    seen = set()
    for col in raw:
        if not isinstance(col, dict):
            raise ValueError('Invalid collection')
        key = col.get('id')
        name = col.get('name')
        cat = col.get('category', '')
        if (not isinstance(key, str) or not _ID_RE.fullmatch(key) or key in seen
                or not isinstance(name, str) or not name.strip()
                or len(name) > 80 or not name.isprintable() or '<' in name or '>' in name):
            raise ValueError('Invalid collection')
        if cat and (not isinstance(cat, str) or not _ID_RE.fullmatch(cat)):
            raise ValueError('Invalid collection')
        english = col.get('englishName', '')
        if english:
            _clean_text(english, 80)
        seen.add(key)
        item = {'id': key, 'category': cat, 'name': name}
        if english:
            item['englishName'] = english
        collections.append(item)
    return collections


def _validate_entry(row, *, kind, seen, builtins, max_bytes):
    if not isinstance(row, dict) or any(not isinstance(row.get(k), str) for k in
            ('id', 'sha256', 'preview', 'download', 'name', 'category', 'version')):
        raise ValueError('Invalid entry')
    identifier = row['id']
    if (not _ID_RE.fullmatch(identifier)
            or identifier in seen or identifier in builtins
            or not isinstance(row.get('description', ''), str)
            or not _ID_RE.fullmatch(row['category'])
            or len(row['name']) > 80 or len(row.get('description', '')) > 400
            or len(row['version']) > 32
            or not re.fullmatch('[0-9a-fA-F]{64}', row['sha256'])
            or type(row.get('bytes')) is not int or not 0 < row['bytes'] <= max_bytes):
        raise ValueError('Invalid pet' if kind == 'pet' else 'Invalid character')
    seen.add(identifier)
    _validate_catalog_path(row['preview'], 'preview/', '.png')
    _validate_catalog_path(row['download'], 'dist/', '.zip')
    english = row.get('englishName', '')
    if english:
        _clean_text(english, 120)
    collection = row.get('collection', '')
    if collection and (not isinstance(collection, str) or not _ID_RE.fullmatch(collection)):
        raise ValueError('Invalid collection')
    tags = _validate_tags(row.get('tags'))
    skin_format = row.get('skinFormat', '')
    if kind == 'pet':
        if skin_format not in ('', 'v1', 'v2'):
            raise ValueError('Invalid skinFormat')
        if not skin_format:
            skin_format = 'v2' if row.get('format') == 'live2d' else 'v1'
    else:
        skin_format = 'character'
    return {
        'id': identifier,
        'kind': kind,
        'name': row['name'],
        'englishName': english,
        'category': row['category'],
        'collection': collection,
        'skinFormat': skin_format,
        'format': row.get('format', 'live2d' if skin_format == 'v2' else ('character' if kind == 'character' else 'frames')),
        'tags': tags,
        'version': row['version'],
        'description': row.get('description', ''),
        'preview': row['preview'],
        'download': row['download'],
        'bytes': row['bytes'],
        'sha256': row['sha256'].lower(),
    }


def validate(data):
    """Validate catalog v1 or v2 JSON and return raw ``pets`` rows (backward compatible)."""
    if (not isinstance(data, dict) or data.get('format') != 'umeko-desktop-pets-catalog'
            or type(data.get('version')) is not int or data['version'] not in (1, 2)
            or not isinstance(data.get('categories'), list) or not isinstance(data.get('pets'), list)):
        raise ValueError('Invalid catalog')
    _validate_categories(data['categories'])
    _validate_collections(data.get('collections'))
    seen_pets = set()
    for row in data['pets']:
        _validate_entry(row, kind='pet', seen=seen_pets, builtins=BUILTIN_APPEARANCES, max_bytes=MAX_BYTES)
    main_chars = data.get('mainCharacters')
    if main_chars is not None:
        if not isinstance(main_chars, list):
            raise ValueError('Invalid catalog')
        seen_chars = set()
        for row in main_chars:
            _validate_entry(row, kind='character', seen=seen_chars,
                            builtins=BUILTIN_CHARACTERS, max_bytes=CHARACTER_MAX_BYTES)
    return data['pets']


def validate_v2(data):
    """Validate catalog v1/v2 and return normalized unified catalog metadata."""
    validate(data)
    categories = _validate_categories(data['categories'])
    collections = _validate_collections(data.get('collections'))
    seen_pets = set()
    pets = [_validate_entry(row, kind='pet', seen=seen_pets, builtins=BUILTIN_APPEARANCES, max_bytes=MAX_BYTES)
            for row in data['pets']]
    seen_chars = set()
    main_characters = [
        _validate_entry(row, kind='character', seen=seen_chars,
                        builtins=BUILTIN_CHARACTERS, max_bytes=CHARACTER_MAX_BYTES)
        for row in (data.get('mainCharacters') or [])
    ]
    if not categories:
        all_rows = [*pets, *main_characters]
        categories = [dict(id=k, name=k) for k in dict.fromkeys(row['category'] for row in all_rows)]
    repo_meta = {}
    raw_repo = data.get('repository')
    if isinstance(raw_repo, dict):
        name = raw_repo.get('name', '')
        if isinstance(name, str) and name.strip() and len(name) <= 80 and name.isprintable():
            repo_meta['name'] = name.strip()
        desc = raw_repo.get('description', '')
        if isinstance(desc, str) and len(desc) <= 300 and desc.isprintable():
            repo_meta['description'] = desc.strip()
    return {
        'version': data['version'],
        'repository': repo_meta,
        'categories': categories,
        'collections': collections,
        'pets': pets,
        'mainCharacters': main_characters,
    }


def parse_catalog(path):
    """Parse catalog.json returning legacy ``(rows, categories)`` tuple."""
    data = json.loads(path.read_bytes())
    rows = validate(data)
    categories = [{k: item[k] for k in ('id', 'name')} for item in data['categories']]
    if not categories:
        categories = [dict(id=k, name=k) for k in dict.fromkeys(row['category'] for row in rows)]
    return rows, categories


def parse_catalog_v2(path):
    """Parse catalog.json returning full normalized v2 dictionary."""
    data = json.loads(path.read_bytes())
    return validate_v2(data)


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


def normalize_repository_spec(url: str, name: str = '') -> dict:
    """Validate and normalize a custom skin repository URL (Git or HTTPS static root)."""
    if not isinstance(url, str) or not url.strip():
        raise ValueError('请输入皮肤仓库地址')
    raw = url.strip()
    if len(raw) > 2048 or any(ord(c) < 32 for c in raw):
        raise ValueError('皮肤仓库地址包含非法字符')
    clean_name = ''
    if isinstance(name, str) and name.strip():
        clean_name = name.strip()[:80]
        if '<' in clean_name or '>' in clean_name or not clean_name.isprintable():
            raise ValueError('仓库名称包含非法字符')

    # HTTPS static mirror (explicit trailing slash, not a .git repo URL)
    if raw.startswith('https://') and raw.endswith('/') and not raw.rstrip('/').endswith('.git') and '#' not in raw:
        parsed = urlsplit(raw)
        if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError('静态镜像地址仅支持不含凭据与查询参数的 https:// 目录地址')
        repo_id = 'repo-' + hashlib.sha256(raw.encode('utf-8')).hexdigest()[:12]
        return {
            'id': repo_id,
            'name': clean_name or parsed.hostname,
            'url': raw,
            'displayUrl': raw,
            'rawBase': raw,
            'transport': 'https-raw',
            'builtin': False,
        }

    # Standard Git skin repository (https://, ssh://, git@host:owner/repo.git, #branch[:subdir], /tree/)
    git_source = parse_git_source(raw)
    canonical = git_source.url + (f'#{git_source.ref}' if git_source.ref else '') + (
        f':{git_source.subdir}' if git_source.subdir else ''
    )
    repo_id = 'repo-' + hashlib.sha256(canonical.encode('utf-8')).hexdigest()[:12]
    inferred_name = clean_name
    if not inferred_name:
        tail = git_source.url.rstrip('/').rsplit('/', 1)[-1].rsplit(':', 1)[-1]
        inferred_name = tail[:-4] if tail.endswith('.git') else (tail or '自定义皮肤仓库')
    return {
        'id': repo_id,
        'name': inferred_name[:80],
        'url': git_source.url,
        'ref': git_source.ref,
        'subdir': git_source.subdir,
        'displayUrl': sanitize_git_url(git_source.url) + (
            f'#{git_source.ref}' if git_source.ref else ''
        ) + (f':{git_source.subdir}' if git_source.subdir else ''),
        'transport': 'git',
        'builtin': False,
    }


def fetch(root, path, destination, limit, cancel, timeout=180, *, base=BASE):
    from . import windows_job
    from .pi_runtime import node_executable
    from .update import update_environment
    from .update_proxy import system_proxy

    url = base + path
    env = update_environment()
    environment = {key: env.value(key) for key in env.keys()}
    environment['UMEKO_UPDATE_PROXY'] = system_proxy(url)
    check_cancel(cancel)
    payload = dict(url=url, destination=str(destination), limit=limit)
    if base != BASE:
        payload['base'] = base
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
                proc.stdin.write(json.dumps(payload).encode())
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
                        subprocess.run(
                            [str(Path(os.environ.get('SystemRoot', 'C:/Windows')) / 'System32' / 'taskkill.exe'),
                             '/PID', str(proc.pid), '/T', '/F'],
                            timeout=5, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                        )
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
        self.root = Path(root)
        self.profile = Path(profile)
        self.cache = self.profile / 'pet-catalog'
        self.repos_file = self.profile / 'skin-repositories.json'
        self.staging = Path(directory) / 'catalog-staging'
        self.packs = Path(directory) / 'appearances'
        self._repositories = [dict(OFFICIAL_REPOSITORY)]
        self._active_repo_id = OFFICIAL_REPO_ID
        self._load_repositories()
        self.sweep()

    def _load_repositories(self):
        self._repositories = [dict(OFFICIAL_REPOSITORY)]
        self._active_repo_id = OFFICIAL_REPO_ID
        if not self.repos_file.is_file():
            return
        try:
            raw = json.loads(self.repos_file.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        seen = {OFFICIAL_REPO_ID}
        for item in raw.get('repositories', []):
            if not isinstance(item, dict) or item.get('builtin'):
                continue
            try:
                url = item.get('url', '')
                if item.get('ref'):
                    url = f"{url}#{item['ref']}" + (f":{item['subdir']}" if item.get('subdir') else '')
                elif item.get('subdir'):
                    url = f"{url}#HEAD:{item['subdir']}"
                spec = normalize_repository_spec(url, item.get('name', ''))
            except ValueError:
                continue
            if spec['id'] in seen:
                continue
            seen.add(spec['id'])
            self._repositories.append(spec)
        active = raw.get('activeRepoId', OFFICIAL_REPO_ID)
        if active in seen:
            self._active_repo_id = active

    def _save_repositories(self):
        self.profile.mkdir(parents=True, exist_ok=True)
        payload = {
            'version': 1,
            'activeRepoId': self._active_repo_id,
            'repositories': [r for r in self._repositories if not r.get('builtin')],
        }
        with temporary_folder(self.profile) as tmp:
            temp_file = Path(tmp) / 'skin-repositories.json'
            temp_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            temp_file.replace(self.repos_file)

    def repositories(self):
        return [{**repo, 'active': repo['id'] == self._active_repo_id} for repo in self._repositories]

    def active_repository(self):
        for repo in self._repositories:
            if repo['id'] == self._active_repo_id:
                return dict(repo)
        return dict(OFFICIAL_REPOSITORY)

    def get_repository(self, repo_id=None):
        target = repo_id or self._active_repo_id
        for repo in self._repositories:
            if repo['id'] == target:
                return dict(repo)
        return dict(OFFICIAL_REPOSITORY)

    def select_repository(self, repo_id: str) -> dict:
        for repo in self._repositories:
            if repo['id'] == repo_id:
                self._active_repo_id = repo_id
                self._save_repositories()
                return dict(repo)
        raise ValueError('未找到指定的皮肤仓库')

    def remove_repository(self, repo_id: str) -> dict:
        if repo_id == OFFICIAL_REPO_ID:
            raise ValueError('不能删除官方默认皮肤仓库')
        remaining = [repo for repo in self._repositories if repo['id'] != repo_id]
        if len(remaining) == len(self._repositories):
            raise ValueError('未找到指定的皮肤仓库')
        self._repositories = remaining
        if self._active_repo_id == repo_id:
            self._active_repo_id = OFFICIAL_REPO_ID
        self._save_repositories()
        shutil.rmtree(self._repo_cache_dir(repo_id), ignore_errors=True)
        return self.active_repository()

    def _repo_cache_dir(self, repo_id: str) -> Path:
        if repo_id == OFFICIAL_REPO_ID:
            return self.cache
        return self.cache / 'repos' / repo_id

    def _git_source_for(self, repo: dict) -> GitSource:
        return GitSource(repo['url'], repo.get('ref', ''), repo.get('subdir', ''))

    def _fetch_from_repo(self, repo: dict, rel_path: str, destination: Path, limit: int, cancel,
                         timeout=180, progress=None, progress_detail=None):
        if repo.get('transport') == 'git':
            self.staging.mkdir(parents=True, exist_ok=True)
            _, fetched = fetch_skin_repo_files(
                self._git_source_for(repo),
                {rel_path: (destination, limit)},
                cancel=cancel,
                parent=self.staging,
                timeout=timeout,
                progress=progress,
                progress_detail=progress_detail,
            )
            if rel_path not in fetched or not destination.is_file():
                raise OSError('Download failed (ENOENT)')
            return
        base = repo.get('rawBase') or BASE
        if base == BASE:
            fetch(self.root, rel_path, destination, limit, cancel, timeout=timeout)
        else:
            fetch(self.root, rel_path, destination, limit, cancel, timeout=timeout, base=base)

    def add_repository(self, url: str, name: str, cancel, progress=None, progress_detail=None) -> tuple[dict, dict]:
        """Validate a custom skin repository by fetching & checking its catalog.json, then save & activate it."""
        spec = normalize_repository_spec(url, name)
        cache_dir = self._repo_cache_dir(spec['id'])
        cache_dir.mkdir(parents=True, exist_ok=True)
        with temporary_folder(cache_dir) as tmp:
            temp_catalog = Path(tmp) / 'catalog.json'
            self._fetch_from_repo(spec, 'catalog.json', temp_catalog, LIMIT, cancel, timeout=90,
                                  progress=progress, progress_detail=progress_detail)
            try:
                parsed = parse_catalog_v2(temp_catalog)
            except (OSError, ValueError) as exc:
                raise ValueError('该仓库不符合 Umeko 皮肤仓库规范（catalog.json 校验失败）') from exc
            if not name.strip() and parsed.get('repository', {}).get('name'):
                spec['name'] = parsed['repository']['name']
            temp_catalog.replace(cache_dir / 'catalog.json')

        existing_index = next((i for i, r in enumerate(self._repositories) if r['id'] == spec['id']), None)
        if existing_index is not None:
            self._repositories[existing_index] = spec
        else:
            self._repositories.append(spec)
        self._active_repo_id = spec['id']
        self._save_repositories()
        return dict(spec), parsed

    def sweep(self):
        shutil.rmtree(self.staging, ignore_errors=True)
        for folder in (self.cache, self.cache / 'previews'):
            for path in folder.glob('tmp-*'):
                shutil.rmtree(path, ignore_errors=True)
        repos_cache = self.cache / 'repos'
        if repos_cache.is_dir():
            for repo_dir in repos_cache.iterdir():
                for folder in (repo_dir, repo_dir / 'previews'):
                    for path in folder.glob('tmp-*'):
                        shutil.rmtree(path, ignore_errors=True)

    def refresh(self, cancel, progress=None, progress_detail=None):
        """Legacy v1-compatible refresh returning ``(rows, categories, offline)``."""
        repo = self.active_repository()
        cache_dir = self._repo_cache_dir(repo['id'])
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache = cache_dir / 'catalog.json'
        try:
            with temporary_folder(cache_dir) as tmp:
                path = Path(tmp) / cache.name
                self._fetch_from_repo(repo, cache.name, path, LIMIT, cancel,
                                      progress=progress, progress_detail=progress_detail)
                rows, categories = parse_catalog(path)
                path.replace(cache)
                return rows, categories, False
        except (OSError, ValueError):
            check_cancel(cancel)
            return (*parse_catalog(cache), True)

    def refresh_unified(self, cancel, repo_id=None, progress=None, progress_detail=None):
        """Refresh the active or specified repository and return ``(parsed_v2, offline, repo)``."""
        repo = self.get_repository(repo_id)
        cache_dir = self._repo_cache_dir(repo['id'])
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache = cache_dir / 'catalog.json'
        try:
            with temporary_folder(cache_dir) as tmp:
                path = Path(tmp) / cache.name
                self._fetch_from_repo(repo, cache.name, path, LIMIT, cancel,
                                      progress=progress, progress_detail=progress_detail)
                parsed = parse_catalog_v2(path)
                path.replace(cache)
                return parsed, False, repo
        except (OSError, ValueError):
            check_cancel(cancel)
            return parse_catalog_v2(cache), True, repo

    def _preview_cache_path(self, repo_id: str, row: dict) -> Path:
        folder = self._repo_cache_dir(repo_id) / 'previews'
        folder.mkdir(parents=True, exist_ok=True)
        kind = row.get('kind', 'pet')
        prefix = '' if kind == 'pet' else f'{kind}-'
        return folder / f"{prefix}{row['id']}-{row['sha256'][:16]}.png"

    def preview(self, row, cancel, repo_id=None, progress=None, progress_detail=None):
        repo = self.get_repository(repo_id)
        path = self._preview_cache_path(repo['id'], row)
        if not valid_png(path):
            with temporary_folder(path.parent) as tmp:
                image = Path(tmp) / 'preview.png'
                self._fetch_from_repo(repo, row['preview'], image, LIMIT, cancel,
                                      progress=progress, progress_detail=progress_detail)
                if not valid_png(image):
                    raise ValueError('Invalid preview')
                image.replace(path)
        return path.resolve().as_uri()

    def fetch_previews_batch(self, rows, cancel, repo_id=None, progress=None, progress_detail=None) -> dict[str, str]:
        """Batch-fetch missing previews for a Git skin repo in one sparse checkout."""
        repo = self.get_repository(repo_id)
        results: dict[str, str] = {}
        missing: list[tuple[dict, Path]] = []
        for row in rows:
            check_cancel(cancel)
            path = self._preview_cache_path(repo['id'], row)
            key = f"{row.get('kind', 'pet')}:{row['id']}"
            if valid_png(path):
                results[key] = path.resolve().as_uri()
            else:
                missing.append((row, path))
        if not missing:
            return results
        if repo.get('transport') != 'git':
            for row, _ in missing:
                check_cancel(cancel)
                with suppress(ValueError, OSError, RuntimeError):
                    results[f"{row.get('kind', 'pet')}:{row['id']}"] = self.preview(
                        row, cancel, repo['id'], progress=progress, progress_detail=progress_detail)
            return results

        self.staging.mkdir(parents=True, exist_ok=True)
        cache_dir = self._repo_cache_dir(repo['id']) / 'previews'
        cache_dir.mkdir(parents=True, exist_ok=True)
        with temporary_folder(cache_dir) as tmp:
            req_map = {}
            rel_to_entries: dict[str, list[tuple[dict, Path]]] = {}
            for row, target_path in missing:
                rel = row['preview']
                rel_to_entries.setdefault(rel, []).append((row, target_path))
                if rel not in req_map:
                    req_map[rel] = (Path(tmp) / f"{len(req_map)}.png", LIMIT)
            _, fetched = fetch_skin_repo_files(
                self._git_source_for(repo), req_map, cancel=cancel, parent=self.staging, timeout=180,
                progress=progress, progress_detail=progress_detail
            )
            for rel in fetched:
                temp_img = req_map[rel][0]
                if not valid_png(temp_img):
                    continue
                for row, target_path in rel_to_entries[rel]:
                    shutil.copyfile(temp_img, target_path)
                    results[f"{row.get('kind', 'pet')}:{row['id']}"] = target_path.resolve().as_uri()
        return results

    def _download_and_verify_zip(self, repo: dict, row: dict, dest: Path, cancel,
                                 progress=None, progress_detail=None):
        self._fetch_from_repo(repo, row['download'], dest, row['bytes'], cancel, timeout=600,
                              progress=progress, progress_detail=progress_detail)
        check_cancel(cancel)
        if dest.stat().st_size != row['bytes']:
            raise ValueError('Length mismatch')
        digest = hashlib.sha256()
        with dest.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                check_cancel(cancel)
                digest.update(block)
        if digest.hexdigest() != row['sha256'].lower():
            raise ValueError('Digest mismatch')

    def install(self, row, cancel, repo_id=None, progress=None, progress_detail=None):
        """Download, verify, and atomically install a desktop companion (pet) pack."""
        repo = self.get_repository(repo_id)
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
                self._download_and_verify_zip(repo, row, path, cancel, progress, progress_detail)
                # Keep the validated pack private until the catalog identity matches.
                unpacked = Path(tmp) / 'verified'
                stage = 'Import failed'
                verify_progress = progress_detail
                if verify_progress is None and progress is not None:
                    verify_progress = lambda text, percent: progress(text)
                value = import_pack(path, unpacked, progress=verify_progress, cancel=cancel)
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
            check_cancel(cancel)
            if isinstance(exc, ValueError) and str(exc) in _STAGES:
                raise
            if stage == 'Download failed' and safe_reason(exc).startswith(stage):
                raise OSError(safe_reason(exc)) from None
            raise OSError(stage) from None

    def stage_character(self, row, cancel, characters_dir: Path, repo_id=None,
                        progress=None, progress_detail=None) -> Path:
        """Download and fully validate a main character ZIP, returning a staged ZIP ready to commit."""
        repo = self.get_repository(repo_id)
        stage = 'Commit failed'
        staged_dir = None
        try:
            identifier = row['id']
            target = characters_dir / identifier
            if identifier in BUILTIN_CHARACTERS or target.exists() or target.is_symlink():
                raise ValueError('Already installed')
            stage = 'Download failed'
            self.staging.mkdir(parents=True, exist_ok=True)
            staged_dir = Path(tempfile.mkdtemp(prefix='tmp-char-', dir=self.staging))
            zip_path = staged_dir / f'{identifier}.zip'
            self._download_and_verify_zip(repo, row, zip_path, cancel, progress, progress_detail)
            stage = 'Import failed'
            extracted = staged_dir / 'verified'
            extracted.mkdir()
            manifest_path = unpack_character_zip(zip_path, extracted)
            item = read_character(manifest_path, check_images=True)
            stage = 'Manifest mismatch'
            if item['id'] != identifier or item['id'] in BUILTIN_CHARACTERS:
                raise ValueError('Manifest mismatch')
            check_cancel(cancel)
            return zip_path
        except InterruptedError:
            if staged_dir:
                shutil.rmtree(staged_dir, ignore_errors=True)
            raise
        except Exception as exc:
            if staged_dir:
                shutil.rmtree(staged_dir, ignore_errors=True)
            if isinstance(exc, ValueError) and str(exc) in _STAGES:
                raise
            if stage == 'Download failed' and safe_reason(exc).startswith(stage):
                raise OSError(safe_reason(exc)) from None
            raise OSError(stage) from None
