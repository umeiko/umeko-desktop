"""Official public Widget catalog, custom Git widget sources, and inert download preparation.

Only runtime/widget-market.mjs performs official HTTPS network I/O, and
app.git_install performs data-only Git fetching for custom Git sources.
A fetcher used by local tests accepts (url, headers={}, destination=None) and
returns status/headers/body.
"""
from __future__ import annotations

import copy
import hashlib
import ipaddress
import json
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from .builtin_widgets import WITHHELD_BUILTIN_WIDGETS
from .git_install import (
    GitInstallError,
    GitSource,
    _is_link_or_junction,
    cleanup as cleanup_git_tree,
    clone_git_source,
    parse_git_source,
    sanitize_git_url,
)

REPOSITORY = 'umeiko/umeko-desktop-widgets'
RELEASES = 'https://api.github.com/repos/' + REPOSITORY + '/releases?per_page=100&page=1'
OFFICIAL_SOURCE_ID = 'official'
OFFICIAL_SOURCE = {
    'id': OFFICIAL_SOURCE_ID,
    'name': 'umeko-desktop-widgets',
    'englishName': 'umeko-desktop-widgets',
    'url': 'https://github.com/' + REPOSITORY,
    'displayUrl': 'https://github.com/' + REPOSITORY,
    'transport': 'github-official',
    'builtin': True,
}
CACHE_SECONDS = 600
MAX_BYTES = 128 * 1024 * 1024
MAX_CUSTOM_SOURCES = 16
_VERSION = r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-((?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)(?:\.(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*))*))?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?'
_ASSET = re.compile(r'([a-z0-9][a-z0-9-]{0,63})-(' + _VERSION + r')\.zip', re.ASCII)
_BLOCKED_HOSTS = frozenset({
    'localhost', 'localhost.localdomain', 'ip6-localhost', 'ip6-loopback',
    'metadata.google.internal', 'metadata.goog', 'metadata.internal', 'instance-data',
})
# CGNAT / Alibaba Cloud & shared metadata address space (incl. 100.100.100.200).
# RFC1918 intranet Git servers remain allowed consistent with app.git_install,
# while loopback, link-local, unspecified, multicast, reserved, and metadata ranges are strictly blocked.
_CGNAT_METADATA_NET = ipaddress.ip_network('100.64.0.0/10')


def semver_key(value):
    """SemVer precedence; build metadata does not affect version ordering."""
    match = re.fullmatch(_VERSION, value, re.ASCII) if isinstance(value, str) else None
    if not match:
        return None
    major, minor, patch, pre = match.groups()
    parts = tuple((0, int(part)) if part.isdigit() else (1, part) for part in pre.split('.')) if pre else ()
    return int(major), int(minor), int(patch), 0 if pre else 1, parts


def is_newer(candidate, installed):
    left, right = semver_key(candidate), semver_key(installed)
    return left is not None and (right is None or left > right)


class MarketError(ValueError):
    def __init__(self, message, code='network', headers=None):
        super().__init__(message)
        self.code, self.headers = code, headers or {}


def _extract_git_host(url: str) -> str:
    if url.startswith('git@[') and ']:' in url:
        return url[5:].split(']:', 1)[0].rstrip('.').lower()
    if url.startswith('git@') and ':' in url:
        host_part = url[4:].split(':', 1)[0]
        return host_part.strip('[]').rstrip('.').lower()
    parsed = urlsplit(url)
    return (parsed.hostname or '').strip('[]').rstrip('.').lower()


def _validate_market_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.ipv4_mapped is not None:
            _validate_market_ip(ip_obj.ipv4_mapped)
        if ip_obj.sixtofour is not None:
            _validate_market_ip(ip_obj.sixtofour)
        if ip_obj.teredo is not None:
            _validate_market_ip(ip_obj.teredo[0])
            _validate_market_ip(ip_obj.teredo[1])
    if (ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_unspecified
            or ip_obj.is_multicast or ip_obj.is_reserved
            or (isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _CGNAT_METADATA_NET)):
        raise MarketError('不允许使用本机、链路本地、保留或元数据 IP 作为自定义 Widget 仓库', 'source')


def _validate_market_host(host: str) -> None:
    if (not host or '%' in host or any(ch.isspace() for ch in host)
            or host in _BLOCKED_HOSTS or host.endswith('.localhost') or host.endswith('.localdomain')):
        raise MarketError('不允许使用本机或元数据地址作为自定义 Widget 仓库', 'source')
    if re.fullmatch(r'(?:0x[0-9a-f]+|[0-9]+)', host):
        raise MarketError('不允许使用非常规数字 IP 作为自定义 Widget 仓库', 'source')
    # Reject shorthand, hex, or leading-zero dotted IPv4 forms such as 0177.0.0.1, 08.0.0.1, or 127.1
    dotted = host.split('.')
    if len(dotted) <= 4 and all(re.fullmatch(r'(?:0x[0-9a-f]+|[0-9]+)', seg) for seg in dotted):
        if len(dotted) != 4 or any(seg.startswith('0x') or re.fullmatch(r'0[0-9]+', seg) for seg in dotted):
            raise MarketError('不允许使用非常规 IP 格式作为自定义 Widget 仓库', 'source')
        try:
            ip_obj = ipaddress.ip_address(host)
        except ValueError:
            raise MarketError('不允许使用非常规 IP 格式作为自定义 Widget 仓库', 'source') from None
    else:
        try:
            ip_obj = ipaddress.ip_address(host)
        except ValueError:
            ip_obj = None
    if ip_obj is not None:
        _validate_market_ip(ip_obj)


def _resolve_and_validate_market_host(host: str, resolver=None) -> None:
    """Validate both syntactic host and all DNS-resolved IP addresses before cloning."""
    _validate_market_host(host)
    try:
        ipaddress.ip_address(host)
        return
    except ValueError:
        pass
    lookup = resolver or socket.getaddrinfo
    try:
        infos = lookup(host, None)
    except OSError as error:
        raise MarketError('无法解析自定义 Widget 仓库域名', 'network') from error
    if not infos:
        raise MarketError('无法解析自定义 Widget 仓库域名', 'network')
    for info in infos:
        sockaddr = info[4]
        if not sockaddr or not isinstance(sockaddr[0], str):
            continue
        raw_ip = sockaddr[0].split('%', 1)[0]
        try:
            ip_obj = ipaddress.ip_address(raw_ip)
        except ValueError as error:
            raise MarketError('自定义 Widget 仓库域名解析出无效 IP 地址', 'source') from error
        _validate_market_ip(ip_obj)


def _format_selector_suffix(ref: str, subdir: str) -> str:
    if ref and subdir:
        return f'#{ref}:{subdir}'
    if ref:
        return f'#{ref}'
    if subdir:
        return f'#:{subdir}'
    return ''


def normalize_market_source(url: str, name: str = '') -> dict:
    """Validate and normalize a custom Git Widget repository source."""
    if not isinstance(url, str) or not url.strip():
        raise MarketError('请输入自定义 Git Widget 仓库地址', 'source')
    raw = url.strip()
    clean_name = ''
    if isinstance(name, str) and name.strip():
        clean_name = name.strip()[:80]
        if '<' in clean_name or '>' in clean_name or not clean_name.isprintable():
            raise MarketError('仓库名称包含非法字符', 'source')
    try:
        parsed = parse_git_source(raw)
    except ValueError as error:
        raise MarketError(str(error), 'source') from error
    if not parsed.url.startswith('git@'):
        split = urlsplit(parsed.url)
        if split.username is not None or split.password is not None:
            raise MarketError('自定义 Widget 仓库地址不能包含内嵌账号或密码，请使用系统凭据或 SSH 密钥', 'source')
    host = _extract_git_host(parsed.url)
    _validate_market_host(host)
    suffix = _format_selector_suffix(parsed.ref, parsed.subdir)
    canonical = parsed.url + suffix
    source_id = 'repo-' + hashlib.sha256(canonical.encode('utf-8')).hexdigest()[:12]
    inferred_name = clean_name
    if not inferred_name:
        tail = parsed.url.rstrip('/').rsplit('/', 1)[-1].rsplit(':', 1)[-1]
        inferred_name = tail[:-4] if tail.endswith('.git') else (tail or '自定义 Widget 仓库')
    display_url = sanitize_git_url(parsed.url) + suffix
    return {
        'id': source_id,
        'name': inferred_name[:80],
        'url': parsed.url,
        'ref': parsed.ref,
        'subdir': parsed.subdir,
        'displayUrl': display_url,
        'transport': 'git',
        'builtin': False,
    }


def _official_url(url):
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or parsed.username or parsed.password or parsed.port or parsed.fragment:
        raise MarketError('Widget 市场地址无效', 'source')
    query = parse_qs(parsed.query)
    if parsed.hostname == 'api.github.com' and parsed.path == '/repos/' + REPOSITORY + '/releases':
        if set(query) == {'per_page', 'page'} and query['per_page'] == ['100'] and len(query['page']) == 1 and re.fullmatch('[1-9][0-9]*', query['page'][0]):
            return url
    elif parsed.hostname == 'raw.githubusercontent.com' and not parsed.query:
        if re.fullmatch('/' + REPOSITORY + r'/[^/]+/widgets/[a-z0-9][a-z0-9-]{0,63}/manifest\.json', parsed.path):
            return url
    elif parsed.hostname == 'github.com' and not parsed.query:
        if re.fullmatch('/' + REPOSITORY + r'/releases/download/[^/]+/[^/]+\.zip', parsed.path):
            return url
    raise MarketError('只允许从官方 Widget 仓库获取内容', 'source')


def _ensure_sdk(root: Path):
    sdk = str(root / 'plugin-runtime')
    if sdk not in sys.path:
        sys.path.insert(0, sdk)


class MarketCatalog:
    def __init__(self, profile, root=None, fetcher=None, git_fetcher=None, resolver=None):
        self.root = Path(root) if root is not None else Path(__file__).resolve().parents[1]
        self.directory = Path(profile) / 'widget-market'
        self.cache_file = self.directory / 'catalog.json'
        self.sources_file = self.directory / 'sources.json'
        self.fetcher = fetcher or self._fetch
        self.git_fetcher = git_fetcher
        self.resolver = resolver
        self._owned = {}
        self._sources = [dict(OFFICIAL_SOURCE)]
        self._cache = {'checkedAt': 0, 'rows': [], 'responses': {}, 'customSources': {}}
        try:
            value = json.loads(self.cache_file.read_text(encoding='utf-8'))
            if isinstance(value, dict) and isinstance(value.get('rows'), list) and isinstance(value.get('responses'), dict):
                value.setdefault('customSources', {})
                self._cache = value
        except (OSError, ValueError):
            pass
        self._load_sources()

    def _builtin_widget_ids(self) -> set[str]:
        ids = set(WITHHELD_BUILTIN_WIDGETS)
        builtin_root = self.root / 'umeko-plugins'
        if builtin_root.is_dir():
            for child in builtin_root.iterdir():
                if child.is_dir():
                    ids.add(child.name)
        return ids

    def _load_sources(self):
        self._sources = [dict(OFFICIAL_SOURCE)]
        if not self.sources_file.is_file():
            return
        try:
            raw = json.loads(self.sources_file.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        seen = {OFFICIAL_SOURCE_ID}
        for item in raw.get('sources', []):
            if not isinstance(item, dict) or item.get('builtin'):
                continue
            try:
                url = item.get('url', '')
                if item.get('ref'):
                    url = f"{url}#{item['ref']}" + (f":{item['subdir']}" if item.get('subdir') else '')
                elif item.get('subdir'):
                    url = f"{url}#:{item['subdir']}"
                spec = normalize_market_source(url, item.get('name', ''))
            except MarketError:
                continue
            if spec['id'] in seen:
                continue
            seen.add(spec['id'])
            self._sources.append(spec)

    def _save_sources(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        payload = {
            'version': 1,
            'sources': [source for source in self._sources if not source.get('builtin')],
        }
        temporary = self.sources_file.with_suffix('.tmp')
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        temporary.replace(self.sources_file)

    @staticmethod
    def public_source(source: dict) -> dict:
        """Project source metadata for IPC without exposing raw internal URL fields."""
        return {k: v for k, v in source.items() if k != 'url'}

    def sources(self) -> list[dict]:
        custom_cache = self._cache.get('customSources', {})
        rows = []
        for source in self._sources:
            public = self.public_source(source)
            if source['id'] == OFFICIAL_SOURCE_ID:
                count = len(self._cache.get('rows', []))
                rows.append({**public, 'count': count})
            else:
                cached = custom_cache.get(source['id'], {})
                rows.append({
                    **public,
                    'count': len(cached.get('rows', [])),
                    'commit': cached.get('commit', ''),
                    'warning': cached.get('warning', ''),
                })
        return rows

    def get_source(self, source_id: str) -> dict | None:
        for source in self._sources:
            if source['id'] == source_id:
                return dict(source)
        return None

    def _clone_source(self, source: dict, parent: Path):
        host = _extract_git_host(source['url'])
        if self.resolver is not None or self.git_fetcher is None:
            _resolve_and_validate_market_host(host, resolver=self.resolver)
        else:
            _validate_market_host(host)
        git_source = GitSource(source['url'], source.get('ref', ''), source.get('subdir', ''))
        if self.git_fetcher is not None:
            return self.git_fetcher(git_source, parent=parent)
        return clone_git_source(git_source, parent=parent, follow_redirects=False)

    def _discover_git_widgets(self, target_dir: Path, source: dict, commit: str) -> tuple[list[dict], str]:
        _ensure_sdk(self.root)
        from umeko_plugin_sdk.packages import validate as validate_package
        builtins = self._builtin_widget_ids()
        repo_name = ''
        catalog_json = target_dir / 'catalog.json'
        if catalog_json.is_file() and not _is_link_or_junction(catalog_json) and catalog_json.stat().st_size <= 65536:
            try:
                meta = json.loads(catalog_json.read_text(encoding='utf-8-sig'))
                if isinstance(meta, dict) and isinstance(meta.get('repository'), dict):
                    candidate = meta['repository'].get('name', '')
                    if isinstance(candidate, str) and candidate.strip() and len(candidate) <= 80 and candidate.isprintable() and '<' not in candidate and '>' not in candidate:
                        repo_name = candidate.strip()
            except (OSError, ValueError):
                pass
        candidates: list[tuple[str, Path]] = []
        if (target_dir / 'manifest.json').is_file() and not _is_link_or_junction(target_dir / 'manifest.json'):
            candidates.append(('', target_dir))
        elif (target_dir / 'widgets').is_dir() and not _is_link_or_junction(target_dir / 'widgets'):
            for child in sorted((target_dir / 'widgets').iterdir(), key=lambda p: p.name):
                if child.is_dir() and not child.name.startswith('.') and not _is_link_or_junction(child):
                    if (child / 'manifest.json').is_file():
                        candidates.append(('widgets/' + child.name, child))
        else:
            for child in sorted(target_dir.iterdir(), key=lambda p: p.name):
                if child.is_dir() and not child.name.startswith('.') and not _is_link_or_junction(child):
                    if (child / 'manifest.json').is_file():
                        candidates.append((child.name, child))
        discovered = []
        seen_ids = set()
        for rel_subdir, folder in candidates:
            try:
                manifest, _, _ = validate_package(folder, ignore_junk=True)
            except Exception:
                continue
            identifier = manifest['id']
            if identifier in builtins or identifier in seen_ids:
                continue
            seen_ids.add(identifier)
            row = {
                'id': identifier,
                'version': manifest['version'],
                'name': manifest.get('name', identifier),
                'description': manifest.get('description', ''),
                'summary': manifest.get('summary', ''),
                'lifecycle': manifest.get('lifecycle', 'session'),
                'icon': manifest.get('icon', 'puzzle'),
                'readme': manifest.get('readme', 'README.md'),
                'permissions': list(manifest.get('permissions', [])),
                'publishedAt': '',
                'digest': 'git:' + str(commit or ''),
                'commit': str(commit or ''),
                'subdir': rel_subdir,
                'sourceId': source['id'],
                'sourceName': source['name'],
                'sourceUrl': source['displayUrl'],
                'sourceKind': 'git',
            }
            discovered.append(row)
        discovered.sort(key=lambda item: item['id'])
        return discovered, repo_name

    def _refresh_git_source(self, source: dict, *, force: bool = False) -> dict:
        now = time.time()
        custom_cache = self._cache.setdefault('customSources', {})
        previous = custom_cache.get(source['id'])
        if not force and previous and previous.get('attemptedAt', previous.get('checkedAt', 0)) > now - CACHE_SECONDS:
            return previous
        parent = self.directory / 'tmp'
        parent.mkdir(parents=True, exist_ok=True)
        temp_root = Path(tempfile.mkdtemp(prefix='git-source-', dir=parent))
        staging = None
        try:
            staging, target, commit, _ = self._clone_source(source, temp_root)
            target_path = Path(target).resolve()
            if not target_path.is_dir() or _is_link_or_junction(target_path):
                raise MarketError('自定义 Git 仓库目录无效', 'source')
            rows, repo_name = self._discover_git_widgets(target_path, source, commit)
            entry = {
                'checkedAt': time.time(),
                'attemptedAt': now,
                'commit': str(commit or ''),
                'rows': rows,
                'repoName': repo_name,
                'warning': '' if rows else '该仓库未发现有效的自定义 Widget',
                'warningCode': '' if rows else 'empty',
            }
            custom_cache[source['id']] = entry
            return entry
        except (MarketError, GitInstallError, ValueError, OSError) as error:
            message = str(error)[:400] or '无法获取自定义 Git 仓库'
            fallback = {
                'checkedAt': previous.get('checkedAt', 0) if previous else 0,
                'attemptedAt': now,
                'commit': previous.get('commit', '') if previous else '',
                'rows': copy.deepcopy(previous.get('rows', [])) if previous else [],
                'warning': f"{source['name']}：{message}",
                'warningCode': getattr(error, 'code', 'network'),
            }
            custom_cache[source['id']] = fallback
            if previous is None:
                raise MarketError(message, getattr(error, 'code', 'network')) from error
            return fallback
        finally:
            if staging:
                cleanup_git_tree(staging)
            cleanup_git_tree(temp_root)

    def add_source(self, url: str, name: str = '') -> tuple[dict, list[dict]]:
        """Validate, fetch, and persist a custom Git Widget repository source."""
        custom_count = sum(1 for item in self._sources if not item.get('builtin'))
        spec = normalize_market_source(url, name)
        existing_index = next((i for i, item in enumerate(self._sources) if item['id'] == spec['id']), None)
        if existing_index is None and custom_count >= MAX_CUSTOM_SOURCES:
            raise MarketError(f'最多可添加 {MAX_CUSTOM_SOURCES} 个自定义 Widget 仓库', 'source')
        result = self._refresh_git_source(spec, force=True)
        rows = result.get('rows', [])
        if not rows:
            self._cache.get('customSources', {}).pop(spec['id'], None)
            raise MarketError('该 Git 仓库中未找到有效的自定义 Widget（需包含 manifest.json 或 widgets/<id>/manifest.json）', 'source')
        if not (isinstance(name, str) and name.strip()) and result.get('repoName'):
            spec['name'] = result['repoName']
            for row in rows:
                row['sourceName'] = spec['name']
        if existing_index is not None:
            self._sources[existing_index] = spec
        else:
            self._sources.append(spec)
        self._save_sources()
        try:
            self._save_cache()
        except OSError:
            pass
        return dict(spec), copy.deepcopy(rows)

    def remove_source(self, source_id: str) -> list[dict]:
        if source_id == OFFICIAL_SOURCE_ID:
            raise MarketError('不能删除官方默认 Widget 仓库', 'source')
        remaining = [item for item in self._sources if item['id'] != source_id]
        if len(remaining) == len(self._sources):
            raise MarketError('未找到指定的 Widget 仓库', 'missing')
        self._sources = remaining
        self._cache.get('customSources', {}).pop(source_id, None)
        self._save_sources()
        try:
            self._save_cache()
        except OSError:
            pass
        return self.sources()

    def _fetch(self, url, headers=None, destination=None):
        from .pi_runtime import CREATE_NO_WINDOW, node_executable
        from .update import update_environment
        from .update_proxy import system_proxy
        env = update_environment()
        environment = {key: env.value(key) for key in env.keys()}
        # Empty explicit proxy preserves the host resolver's NO_PROXY decision.
        environment['UMEKO_UPDATE_PROXY'] = system_proxy(url)
        from .windows_job import run_managed
        result = run_managed(
            [node_executable(), str(self.root / 'runtime/widget-market.mjs')],
            input=json.dumps({'url': url, 'headers': headers or {}, 'destination': str(destination) if destination else None}),
            env=environment, capture_output=True, text=True, encoding='utf-8', timeout=180,
            creationflags=CREATE_NO_WINDOW,
        )
        try:
            value = json.loads(result.stdout)
        except ValueError:
            raise MarketError('Widget 市场网络进程未返回有效信息') from None
        if result.returncode or value.get('error'):
            raise MarketError(value.get('error') or 'Widget 市场连接失败')
        return value

    def _request(self, url, responses, destination=None):
        _official_url(url)
        previous = responses.get(url, {}) if destination is None else {}
        headers = {'If-None-Match': previous['etag']} if previous.get('etag') else {}
        result = self.fetcher(url, headers=headers, destination=destination)
        status = result.get('status', 0)
        received = {str(key).lower(): str(value) for key, value in (result.get('headers') or {}).items()}
        if status in (403, 429):
            raise MarketError('GitHub 请求受限，请稍后刷新。', 'rate-limit', received)
        if status == 304:
            if 'body' not in previous:
                raise MarketError('GitHub 缓存响应缺少本地内容', 'response')
            merged = {**previous.get('headers', {}), **received}
            responses[url] = {**previous, 'headers': merged, 'etag': merged.get('etag', previous.get('etag', ''))}
            return previous['body'], merged
        if status != 200:
            raise MarketError('GitHub 暂时无法提供 Widget 信息（HTTP ' + str(status) + '）', 'response', received)
        if destination is not None:
            if not destination.exists() and result.get('body') is not None:
                body = result['body']
                destination.write_bytes(body.encode() if isinstance(body, str) else body)
            return None, received
        body = result.get('body', '')
        if isinstance(body, bytes):
            body = body.decode('utf-8-sig')
        if not isinstance(body, str) or len(body.encode('utf-8')) > (65536 if 'raw.githubusercontent.com' in url else 4 * 1024 * 1024):
            raise MarketError('Widget 市场信息过大或无效', 'response')
        responses[url] = {'etag': received.get('etag', ''), 'body': body, 'headers': received}
        return body, received

    def _combined_rows(self, source_id: str | None = None) -> list[dict]:
        rows = []
        if source_id is None or source_id == OFFICIAL_SOURCE_ID:
            for item in self._cache.get('rows', []):
                rows.append({
                    'sourceId': OFFICIAL_SOURCE_ID,
                    'sourceName': OFFICIAL_SOURCE['name'],
                    'sourceUrl': OFFICIAL_SOURCE['displayUrl'],
                    'sourceKind': 'official',
                    **copy.deepcopy(item),
                })
        custom_cache = self._cache.get('customSources', {})
        for source in self._sources:
            if source.get('builtin'):
                continue
            if source_id is not None and source['id'] != source_id:
                continue
            cached = custom_cache.get(source['id'], {})
            for item in cached.get('rows', []):
                rows.append({
                    'sourceId': source['id'],
                    'sourceName': source['name'],
                    'sourceUrl': source['displayUrl'],
                    'sourceKind': 'git',
                    **copy.deepcopy(item),
                })
        return rows

    def _result(self, warning=None, code=None, source_id=None, **extra):
        warning = self._cache.get('warning', '') if warning is None else warning
        code = self._cache.get('warningCode', '') if code is None else code
        return {
            'rows': self._combined_rows(source_id),
            'sources': self.sources(),
            'warning': warning,
            'warningCode': code,
            'checkedAt': self._cache.get('checkedAt', 0),
            'attemptedAt': self._cache.get('attemptedAt', 0),
            'rateLimit': self._cache.get('rateLimit', {}),
            **extra,
        }

    def _save_cache(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        temporary = self.cache_file.with_suffix('.tmp')
        temporary.write_text(json.dumps(self._cache, ensure_ascii=False), encoding='utf-8')
        temporary.replace(self.cache_file)

    def _fallback(self, warning, code, rate=None, source_id=None):
        self._cache.update(warning=warning, warningCode=code, rateLimit=rate or {})
        try:
            self._save_cache()
        except OSError:
            pass
        return self._result(cached=True, source_id=source_id)

    def refresh(self, force=False, source_id=None):
        if source_id is not None and source_id != '' and self.get_source(source_id) is None:
            raise MarketError('未找到指定的 Widget 仓库', 'missing')
        target_source = source_id or None
        custom_sources = [s for s in self._sources if not s.get('builtin') and (target_source is None or s['id'] == target_source)]

        official_warning = self._cache.get('warning', '')
        official_code = self._cache.get('warningCode', '')
        official_cached = True
        if target_source is None or target_source == OFFICIAL_SOURCE_ID:
            now = time.time()
            if force or self._cache.get('attemptedAt', self._cache.get('checkedAt', 0)) <= now - CACHE_SECONDS:
                self._cache['attemptedAt'] = now
                responses = copy.deepcopy(self._cache['responses'])
                try:
                    releases, visited, url = [], set(), RELEASES
                    while url:
                        if url in visited or len(visited) >= 100:
                            raise MarketError('GitHub 分页信息无效', 'response')
                        visited.add(url)
                        body, headers = self._request(url, responses)
                        page = json.loads(body)
                        if not isinstance(page, list):
                            raise MarketError('GitHub 发布列表无效', 'response')
                        releases.extend(page)
                        url = ''
                        for link in headers.get('link', '').split(','):
                            match = re.search(r'<([^>]+)>;\s*rel="next"', link)
                            if match:
                                url = _official_url(match[1])
                    selected = {}
                    for release in releases:
                        if not isinstance(release, dict) or release.get('draft') or release.get('prerelease'):
                            continue
                        tag = release.get('tag_name')
                        if not isinstance(tag, str) or not tag or len(tag) > 512:
                            continue
                        for asset in release.get('assets', []):
                            if not isinstance(asset, dict):
                                continue
                            match = _ASSET.fullmatch(asset.get('name', ''))
                            if not match:
                                continue
                            identifier, version = match.group(1, 2)
                            size = asset.get('size')
                            if type(size) is not int or not 0 < size <= MAX_BYTES:
                                continue
                            expected = 'https://github.com/' + REPOSITORY + '/releases/download/' + quote(tag, safe='') + '/' + quote(asset['name'], safe='')
                            actual = asset.get('browser_download_url')
                            if not isinstance(actual, str):
                                continue
                            try:
                                _official_url(actual)
                            except (MarketError, ValueError):
                                continue
                            if unquote(urlsplit(actual).path) != unquote(urlsplit(expected).path):
                                continue
                            row = {
                                'id': identifier, 'version': version, 'name': identifier, 'description': '',
                                'icon': 'puzzle', 'readme': 'README.md',
                                'publishedAt': str(release.get('published_at') or ''), 'digest': asset.get('digest') or '',
                                'size': size, 'url': actual, 'tag': tag, 'assetName': asset['name'],
                                'sourceId': OFFICIAL_SOURCE_ID, 'sourceName': OFFICIAL_SOURCE['name'],
                                'sourceUrl': OFFICIAL_SOURCE['displayUrl'], 'sourceKind': 'official',
                            }
                            previous = selected.get(identifier)
                            # Filename version is authoritative; unrelated release tags may collide.
                            if previous is None or (semver_key(version), row['publishedAt'], version) > (semver_key(previous['version']), previous['publishedAt'], previous['version']):
                                selected[identifier] = row
                    warning, warning_code = '', ''
                    for row in selected.values():
                        metadata = 'https://raw.githubusercontent.com/' + REPOSITORY + '/' + quote(row['tag'], safe='') + '/widgets/' + row['id'] + '/manifest.json'
                        try:
                            body, _ = self._request(metadata, responses)
                            manifest = json.loads(body)
                            if not isinstance(manifest, dict) or manifest.get('id') != row['id'] or manifest.get('version') != row['version']:
                                raise MarketError('Widget 展示清单与发布包名称不一致', 'metadata')
                            for key in ('name', 'description', 'summary', 'lifecycle', 'readme'):
                                if isinstance(manifest.get(key), str):
                                    row[key] = manifest[key][:8000]
                            icon = manifest.get('icon')
                            if isinstance(icon, str):
                                row['icon'] = icon[:8000]
                            elif isinstance(icon, dict) and isinstance(icon.get('path'), str):
                                row['icon'] = {'path': icon['path'][:8000]}
                            if isinstance(manifest.get('permissions'), list):
                                row['permissions'] = [item for item in manifest['permissions'] if isinstance(item, str)]
                        except MarketError as error:
                            if error.code == 'rate-limit':
                                raise
                            warning, warning_code = '部分 Widget 简介暂时无法读取，安装前会检查完整插件包。', 'metadata'
                        except (OSError, ValueError, TypeError):
                            warning, warning_code = '部分 Widget 简介暂时无法读取，安装前会检查完整插件包。', 'metadata'
                    self._cache.update({
                        'checkedAt': time.time(), 'attemptedAt': now,
                        'rows': sorted(selected.values(), key=lambda row: row['id']),
                        'responses': responses,
                        'warning': warning, 'warningCode': warning_code, 'rateLimit': {},
                    })
                    self._save_cache()
                    official_warning, official_code, official_cached = warning, warning_code, False
                except MarketError as error:
                    rate = {key: error.headers[key] for key in ('x-ratelimit-remaining', 'x-ratelimit-reset', 'retry-after') if key in error.headers}
                    self._cache.update(warning=str(error), warningCode=error.code, rateLimit=rate)
                    try:
                        self._save_cache()
                    except OSError:
                        pass
                    official_warning, official_code, official_cached = str(error), error.code, True
                except (OSError, ValueError, TypeError, subprocess.SubprocessError):
                    self._cache.update(warning='Widget 市场暂时无法连接，已保留上次列表。', warningCode='network', rateLimit={})
                    try:
                        self._save_cache()
                    except OSError:
                        pass
                    official_warning, official_code, official_cached = 'Widget 市场暂时无法连接，已保留上次列表。', 'network', True

        custom_warnings = []
        custom_updated = False
        for source in custom_sources:
            try:
                entry = self._refresh_git_source(source, force=force)
                custom_updated = True
                if entry.get('warning'):
                    custom_warnings.append(entry['warning'])
            except MarketError as error:
                custom_warnings.append(f"{source['name']}：{error}")
        if custom_updated:
            try:
                self._save_cache()
            except OSError:
                pass

        warning = official_warning if target_source != None and target_source == OFFICIAL_SOURCE_ID else (
            official_warning or (custom_warnings[0] if custom_warnings else '')
        )
        code = official_code if official_warning else ('custom-source' if custom_warnings else '')
        if target_source is not None and target_source != OFFICIAL_SOURCE_ID:
            warning = custom_warnings[0] if custom_warnings else ''
            code = 'custom-source' if custom_warnings else ''
        return self._result(warning, code, source_id=target_source, cached=official_cached and not custom_updated)

    def _find_row(self, identifier: str, source_id: str | None = None) -> dict | None:
        rows = self._combined_rows(source_id)
        return next((row for row in rows if row.get('id') == identifier), None)

    def prepare(self, identifier, source_id=None):
        if identifier in self._builtin_widget_ids():
            raise MarketError('不能覆盖内置官方插件', 'source')
        row = self._find_row(identifier, source_id)
        if row is None:
            raise MarketError('Widget 不在当前列表中，请先刷新。', 'missing')
        if row.get('sourceKind') == 'git':
            return self._prepare_git(row)
        _official_url(row['url'])
        parent = self.directory / 'tmp'
        parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix='download-', dir=parent))
        archive = temporary / 'package.zip'
        try:
            self._request(row['url'], {}, destination=archive)
            if archive.is_symlink() or not archive.is_file() or not 0 < archive.stat().st_size <= MAX_BYTES:
                raise MarketError('Widget 下载包大小无效', 'archive')
            digest = row.get('digest')
            verified = False
            if digest:
                if not isinstance(digest, str) or not re.fullmatch(r'sha256:[0-9a-fA-F]{64}', digest):
                    raise MarketError('发布资源的 SHA-256 信息无效', 'digest')
                value = hashlib.sha256()
                with archive.open('rb') as source:
                    for chunk in iter(lambda: source.read(65536), b''):
                        value.update(chunk)
                if value.hexdigest() != digest[7:].lower():
                    raise MarketError('Widget 下载包的 SHA-256 不匹配，已拒绝安装。', 'digest')
                verified = True
            # Reuse the installer's exact path, size, manifest and file rules.
            _ensure_sdk(self.root)
            from umeko_plugin_sdk.packages import inspect_archive
            manifest = inspect_archive(archive, temporary_root=temporary)
            if manifest['id'] != row['id'] or manifest['version'] != row['version']:
                raise MarketError('ZIP 清单的 ID 或版本与发布资源名称不一致。', 'identity')
            result = {
                'path': str(archive), 'manifest': manifest, 'digestVerified': verified,
                'sourceId': OFFICIAL_SOURCE_ID, 'sourceName': OFFICIAL_SOURCE['name'],
                'sourceUrl': OFFICIAL_SOURCE['displayUrl'], 'sourceKind': 'official',
            }
            self._owned[str(archive)] = temporary
            return result
        except BaseException:
            shutil.rmtree(temporary, ignore_errors=True)
            raise

    def _prepare_git(self, row: dict) -> dict:
        source = self.get_source(row.get('sourceId', ''))
        if source is None:
            raise MarketError('自定义 Widget 仓库已移除，请重新刷新列表。', 'missing')
        parent = self.directory / 'tmp'
        parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(tempfile.mkdtemp(prefix='download-', dir=parent))
        clone_parent = temporary / 'clone'
        clone_parent.mkdir()
        archive = temporary / 'package.zip'
        staging = None
        try:
            staging, target, commit, display_url = self._clone_source(source, clone_parent)
            repo_root = Path(target).resolve()
            subdir = row.get('subdir', '') or ''
            widget_dir = (repo_root / subdir).resolve() if subdir else repo_root
            if not widget_dir.is_relative_to(repo_root) or not widget_dir.is_dir() or _is_link_or_junction(widget_dir):
                raise MarketError('自定义 Git 仓库中的 Widget 目录无效。', 'source')
            _ensure_sdk(self.root)
            from umeko_plugin_sdk.packages import export_package, inspect_archive
            export_package(widget_dir, archive)
            manifest = inspect_archive(archive, temporary_root=temporary)
            if manifest['id'] != row['id'] or manifest['id'] in self._builtin_widget_ids():
                raise MarketError('Git 仓库中 Widget 清单 ID 不匹配或指向内置插件。', 'identity')
            if staging:
                cleanup_git_tree(staging)
            cleanup_git_tree(clone_parent)
            result = {
                'path': str(archive),
                'manifest': manifest,
                'digestVerified': bool(commit),
                'commit': str(commit or ''),
                'sourceId': source['id'],
                'sourceName': source['name'],
                'sourceUrl': str(display_url or source['displayUrl']),
                'sourceKind': 'git',
            }
            self._owned[str(archive)] = temporary
            return result
        except BaseException:
            if staging:
                cleanup_git_tree(staging)
            shutil.rmtree(temporary, ignore_errors=True)
            raise

    def cleanup(self, prepared):
        archive = str(prepared.get('path', '')) if isinstance(prepared, dict) else ''
        temporary = self._owned.pop(archive, None)
        if temporary is not None:
            shutil.rmtree(temporary, ignore_errors=True)
