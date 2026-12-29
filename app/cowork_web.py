"""Shared network settings for Coding, Cowork, subagents and connection tests."""
from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
from collections import OrderedDict
from threading import Lock
from time import monotonic
from urllib.parse import quote, unquote, urlsplit
from urllib.request import getproxies_environment, proxy_bypass_environment

from PySide6.QtCore import QLockFile, QObject, Property, QUrl, Signal, Slot
from PySide6.QtNetwork import QNetworkProxy, QNetworkProxyFactory, QNetworkProxyQuery

from umeko_provider_sdk.network import validate_ca_file

from .pi_runtime import CREATE_NO_WINDOW, node_environment, node_executable
from .platform_support import shared_app_directory
from .storage import protect
from .web_proxy_auth import WindowsProxyTunnels

_DEFAULTS = {'mode': 'system', 'proxy': '', 'caFile': '', 'username': '', 'credential': '', 'proxyAuth': 'auto'}
_PROXY_SCHEMES = {'http', 'https', 'socks5', 'socks5h'}
WINDOWS_AUTH = ('ntlm', 'negotiate')
_NETWORK_KEYS = {'mode', 'proxy', 'username', 'password', 'clearPassword', 'proxyAuth', 'tlsVersion'}
_TLS_VERSIONS = ('auto', '1.2')
_PDF_ROUTES = {'proxy-ip', 'proxy-dns', 'direct'}
_TOOL_PREFERENCES = {'proxyDns': ('desktop', 'proxy', 'local'), 'search': ('auto', 'web', 'papers')}


def _endpoint(value, schemes):
    if not isinstance(value, str) or len(value) > 2048 or any(ord(char) < 33 for char in value):
        raise ValueError('请输入有效的地址 / Enter a valid URL')
    parsed = urlsplit(value)
    hostname = parsed.hostname
    if parsed.scheme not in schemes or not hostname or parsed.username is not None or parsed.password is not None:
        raise ValueError('地址必须包含协议和主机名 / A scheme and hostname are required')
    port = parsed.port
    if port == 0 or parsed.path not in ('', '/') or parsed.query or parsed.fragment:
        raise ValueError('请输入协议、主机和端口 / Supply a scheme, hostname and port')
    address = f'[{hostname}]' if ':' in hostname else hostname.encode('idna').decode()
    if not re.fullmatch(r'[a-zA-Z0-9._:\[\]-]+', address):
        raise ValueError('代理地址无效 / Invalid proxy address')
    default = {'http': 80, 'https': 443, 'socks5': 1080, 'socks5h': 1080}[parsed.scheme]
    return f'{parsed.scheme}://{address}' + (f':{port}' if port and port != default else '')


def parse_proxy(value):
    """Accept a bare host or userinfo and separate secrets before storage."""
    if not isinstance(value, str) or len(value) > 2048 or any(ord(c) < 32 for c in value):
        raise ValueError('代理地址无效 / Invalid proxy address')
    raw = value.strip()
    if '://' not in raw:
        raw = 'http://' + raw
    try:
        parsed = urlsplit(raw)
        endpoint = _endpoint(parsed.scheme + '://' + parsed.netloc.rsplit('@', 1)[-1], _PROXY_SCHEMES)
        if parsed.path not in ('', '/') or parsed.query or parsed.fragment:
            raise ValueError()
        username = unquote(parsed.username or '', errors='strict')
        password = unquote(parsed.password or '', errors='strict')
        if parsed.username is not None and not username:
            raise ValueError()
        return endpoint, username, password
    except (ValueError, UnicodeError):
        raise ValueError('代理地址无效，特殊字符请使用 URL 编码 / Invalid proxy address. URL-encode special characters') from None


def _target(value):
    if not isinstance(value, str) or len(value) > 8192 or any(ord(char) < 32 for char in value):
        raise ValueError('Invalid request URL')
    parsed = urlsplit(value)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username is not None or parsed.port == 0:
        raise ValueError('Invalid request URL')
    return parsed


def _proxy_address(scheme, host, port, username='', password=''):
    if not host or not isinstance(port, int) or not 0 < port <= 65535:
        raise ValueError('Invalid system proxy address')
    host = f'[{host}]' if ':' in host and not host.startswith('[') else host
    url = _endpoint(f'{scheme}://{host}:{port}', _PROXY_SCHEMES)
    return _add_credentials(url, username, password)


def _add_credentials(url, username, password):
    if not username:
        return url
    scheme, address = url.split('://', 1)
    return f'{scheme}://{quote(username, safe="")}:{quote(password, safe="")}@{address}'


def system_web_proxy(url):
    target = _target(url)
    env = getproxies_environment()
    if proxy_bypass_environment(target.netloc, env) or proxy_bypass_environment(target.hostname, env):
        return ''
    address = env.get(target.scheme) or env.get('all')
    if address:
        return _add_credentials(*parse_proxy(address))
    if sys.platform == 'darwin':
        from .cowork_macos_proxy import macos_web_proxy
        route = macos_web_proxy(url)
        return _proxy_address(*route) if route else ''
    for proxy in QNetworkProxyFactory.systemProxyForQuery(QNetworkProxyQuery(QUrl(url))):
        kind = proxy.type()
        if kind == QNetworkProxy.NoProxy:
            return ''
        if kind in (QNetworkProxy.HttpProxy, QNetworkProxy.Socks5Proxy):
            return _proxy_address('socks5' if kind == QNetworkProxy.Socks5Proxy else 'http',
                                  proxy.hostName(), proxy.port(), proxy.user(), proxy.password())
    raise ValueError('No supported system proxy route')


class CoworkWeb(QObject):
    changed = Signal()
    preferencesChanged = Signal()

    def __init__(self, cowork):
        super().__init__(cowork)
        self.b = cowork.b
        # The general Pi gateway token cannot request Cowork proxy credentials.
        self.scope = secrets.token_urlsafe(32)
        self.coding_scope = secrets.token_urlsafe(32)
        self._probe = None
        self._probe_result = {}
        self._legacy = self._preferences(self.b.store.data.get('coworkWebNetwork', {}))
        self._secrets = {}
        self._secret_lock = Lock()
        self._tunnels = WindowsProxyTunnels()
        self._pdf_routes = OrderedDict()
        self._pdf_routes_lock = Lock()
        root = self.b.store.directory if os.environ.get('UMEKO_DATA_DIR') else shared_app_directory()
        self._tool_preferences_file = root.resolve() / 'cowork-web-tools.json'
        self.b.private_server.cowork_web_tunnel = self._tunnels.serve
        self.b.jobDone.connect(self._finished)
        self.b.private_server.cowork_web_route = self.route

    @staticmethod
    def _preferences(raw):
        if not isinstance(raw, dict):
            raw = {}
        return {key: raw[key] if isinstance(raw.get(key), str) else default for key, default in _DEFAULTS.items()} | {
            'proxyDns': raw.get('proxyDns') is True,
            'tlsVersion': raw.get('tlsVersion') if raw.get('tlsVersion') in _TLS_VERSIONS else 'auto',
        }

    @Property('QVariantMap', notify=preferencesChanged)
    def settings(self):
        saved, tools = self._read()
        return {key: value for key, value in saved.items() if key != 'credential'} | {
            'hasPassword': bool(saved['credential']), 'windowsAuth': sys.platform == 'win32',
            'search': tools['search'], 'proxyDns': self._effective_dns(saved, tools),
        }

    @Slot(str, result='QVariantMap')
    def splitProxy(self, raw):
        try:
            proxy, username, password = parse_proxy(raw)
            return {'proxy': proxy, 'username': username, 'password': password}
        except ValueError:
            return {}

    @Property(bool, notify=changed)
    def testing(self):
        return self._probe is not None

    @Property('QVariantMap', notify=changed)
    def result(self):
        return self._probe_result

    @staticmethod
    def _effective_dns(value, tools):
        return value['proxyDns'] if tools['proxyDns'] == 'desktop' else tools['proxyDns'] == 'proxy'

    def _draft(self, raw, saved):
        if not isinstance(raw, dict):
            raise ValueError('Invalid proxy settings')
        mode = raw.get('mode', 'custom' if 'proxy' in raw else saved['mode'])
        if mode not in ('system', 'custom', 'direct'):
            raise ValueError('请选择代理模式 / Select a proxy mode')
        auth = raw.get('proxyAuth', saved['proxyAuth'] if mode == saved['mode'] else 'auto')
        if auth not in ('auto', 'basic', *WINDOWS_AUTH) or auth in WINDOWS_AUTH and sys.platform != 'win32':
            raise ValueError('请选择可用的代理认证方式 / Unsupported proxy authentication method')
        proxy = username = password = ''
        if mode == 'custom':
            proxy, embedded, secret = parse_proxy(raw.get('proxy', saved['proxy']))
            same = proxy == saved['proxy']
            username = embedded or raw.get('username', saved['username'] if same else '')
            password = secret if embedded else raw.get('password', '')
            if not same and 'proxyAuth' not in raw:
                auth = 'auto'
            if not isinstance(username, str) or not isinstance(password, str) or len(username) > 255 or len(password) > 1024:
                raise ValueError('代理凭据无效 / Invalid proxy credentials')
            username = username.strip()
            if ':' in username or any(ord(c) < 32 for c in username + password) or not username and password:
                raise ValueError('请检查代理用户名和密码 / Check the proxy username and password')
            if auth in WINDOWS_AUTH and not proxy.startswith(('http://', 'https://')):
                raise ValueError('Windows 认证仅适用于 HTTP(S) 代理 / Windows authentication requires HTTP(S)')
        elif raw.get('username') or raw.get('password') or raw.get('proxy'):
            raise ValueError('指定账号请使用手动代理 / Use a manual proxy for explicit credentials')
        if mode == 'direct':
            auth = 'auto'
        tls_version = raw.get('tlsVersion', saved['tlsVersion'])
        if tls_version not in _TLS_VERSIONS:
            raise ValueError('请选择可用的 TLS 版本 / Unsupported TLS version')
        ca_file = validate_ca_file(raw['caFile']) if 'caFile' in raw else saved['caFile']
        keep = (proxy and username and proxy == saved['proxy'] and username == saved['username']
                and raw.get('clearPassword') is not True)
        return {'mode': mode, 'proxy': proxy, 'caFile': ca_file, 'username': username,
                'credential': saved['credential'] if keep else '', 'proxyAuth': auth, 'tlsVersion': tls_version,
                'proxyDns': raw.get('proxyDns', saved['proxyDns']) is True}, password

    def _read(self):
        defaults = {key: choices[0] for key, choices in _TOOL_PREFERENCES.items()}
        path = self._tool_preferences_file
        try:
            if path.resolve() != path or path.stat().st_size > 64 * 1024:
                raise ValueError('Invalid web settings file')
            data = json.loads(path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            data = {}
        if not isinstance(data, dict):
            raise ValueError('Invalid web settings file')
        defaults.update({key: value for key, value in data.items()
                         if key in _TOOL_PREFERENCES and value in _TOOL_PREFERENCES[key]})
        return self._preferences(data.get('network', self._legacy)), defaults

    @staticmethod
    def _check_revision(saved, tools, expected=None):
        # Scoped to this desktop process. A concurrent UI edit invalidates an
        # agent's probe so credentials cannot be rebound to another endpoint.
        current = str(hash(tuple(sorted(saved.items())) + tuple(sorted(tools.items()))))
        if expected is not None and expected != current:
            raise ValueError('Web settings changed during testing')
        return current

    def _store(self, changes, *, desktop=False, revision=None, migrate=None):
        path = self._tool_preferences_file
        path.parent.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(path.with_suffix('.lock')))
        if not lock.tryLock(200):
            raise ValueError('联网设置正在使用，请稍后重试 / Web settings are busy')
        try:
            previous, tools = self._read()
            self._check_revision(previous, tools, revision)
            if migrate:
                old, password = migrate
                if previous['credential'] != old:
                    return
                value, next_tools = dict(previous, credential=''), tools
            elif desktop:
                value, password = self._draft(changes, previous)
                next_tools = {'proxyDns': 'desktop', 'search': changes.get('search', tools['search'])}
            else:
                value, password = self._draft({k: v for k, v in changes.items() if k in _NETWORK_KEYS}, previous)
                next_tools = {**tools, **{k: v for k, v in changes.items() if k in _TOOL_PREFERENCES}}
            if any(v not in _TOOL_PREFERENCES[k] for k, v in next_tools.items()):
                raise ValueError('Invalid web tool preferences')
            if password:
                with self._secret_lock:
                    credential = value['credential']
                    if not credential or self._secrets.get(credential) != password:
                        credential = protect(password)
                        self._secrets = {credential: password}
                    value['credential'] = credential
            if value != previous or tools != next_tools:
                temporary = path.with_suffix('.tmp')
                if path.resolve() != path or temporary.resolve() != temporary:
                    raise ValueError('The web settings file is redirected')
                temporary.write_text(json.dumps({**next_tools, 'network': value}), encoding='utf-8')
                temporary.replace(path)
                if not value['credential']:
                    with self._secret_lock:
                        self._secrets.clear()
                self.preferencesChanged.emit()
            return self._public(value, next_tools)
        finally:
            lock.unlock()

    @Slot(str, result=bool)
    def save(self, raw):
        try:
            self._store(json.loads(raw), desktop=True)
        except (ValueError, TypeError, AttributeError, OSError, RuntimeError) as error:
            self._probe_result = {'ok': False, 'stage': 'settings', 'message': str(error)[:250]}
            self.changed.emit()
            return False
        self._probe_result = {}
        self.changed.emit()
        return True

    def _pdf_route_preference(self, body, target, proxy, ca_file):
        # Bound hints by origin and the current route settings. The cache is shared
        # by Study Buddy sessions for the lifetime of this desktop process.
        now = monotonic()
        key = str(hash((target.scheme, target.hostname, target.port, proxy, ca_file)))
        kind = body.get('pdfRoute')
        with self._pdf_routes_lock:
            if isinstance(kind, str) and kind in _PDF_ROUTES and body.get('pdfRouteKey') == key:
                self._pdf_routes[key] = kind, now + 900
                self._pdf_routes.move_to_end(key)
                if len(self._pdf_routes) > 96:
                    self._pdf_routes.popitem(last=False)
            saved = self._pdf_routes.get(key)
            if saved and saved[1] <= now:
                del self._pdf_routes[key]
                saved = None
            if saved:
                self._pdf_routes.move_to_end(key)
        return {'pdfRouteKey': key, 'preferredPdfRoute': saved[0] if saved else ''}

    def _public(self, value, tools):
        return {**tools, 'mode': value['mode'], 'proxy': value['proxy'], 'proxyAuth': value['proxyAuth'],
                'tlsVersion': value['tlsVersion'],
                'hasProxyCredentials': bool(value['username']), 'windowsAuth': sys.platform == 'win32',
                'effectiveProxyDns': self._effective_dns(value, tools), 'revision': self._check_revision(value, tools)}

    def route(self, body):
        if not isinstance(body, dict) or not isinstance(body.get('scope'), str):
            return {'ok': False, 'code': 'ROUTE_SCOPE', 'message': 'Invalid Cowork network scope'}
        token = body['scope']
        probe = self._probe
        try:
            if probe and token == probe[0]:
                value, password = probe[1:3]
            elif token == self.coding_scope or (token == self.scope and self.b.store.data['desktop'].get('coworkEnabled')):
                saved, tools = self._read()
                if 'toolPreferences' in body:
                    changes = body['toolPreferences']
                    if not isinstance(changes, dict) or changes.keys() - _NETWORK_KEYS - _TOOL_PREFERENCES.keys():
                        raise ValueError()
                    public = self._store(changes, revision=body.get('revision')) if changes else self._public(saved, tools)
                    return {'ok': True, 'toolPreferences': public}
                draft = body.get('probeSettings', {})
                if not isinstance(draft, dict) or draft.keys() - _NETWORK_KEYS:
                    raise ValueError()
                self._check_revision(saved, tools, body.get('revision'))
                value, password = self._draft(draft, saved) if draft else (saved, '')
                value['proxyDns'] = self._effective_dns(value, tools)
            else:
                return {'ok': False, 'code': 'ROUTE_SCOPE', 'message': 'Cowork network scope is unavailable'}
            url = body.get('url')
            target = _target(url)
            mode, auth = value['mode'], value['proxyAuth']
            route = ''
            if mode == 'system':
                route = system_web_proxy(url)
            elif mode == 'custom':
                credential = value['credential']
                if credential and not password:
                    migrate = False
                    with self._secret_lock:
                        if credential not in self._secrets:
                            migrate = sys.platform == 'darwin' and credential.startswith('keyring:')
                            self._secrets = {credential: protect(credential, True)}
                        password = self._secrets[credential]
                    if migrate and password:
                        # Recheck the old reference under the settings lock.
                        try:
                            self._store({}, migrate=(credential, password))
                        except (OSError, ValueError, RuntimeError):
                            pass  # Keep using the original until next launch.
                route = _add_credentials(value['proxy'], value['username'], password)
            result = {'ok': True, 'proxy': route, 'caFile': value['caFile'], 'mode': mode, 'proxyAuth': auth,
                      'tlsVersion': value['tlsVersion'],
                      'hasProxyCredentials': bool(route and urlsplit(route).username),
                      'proxyDns': mode != 'direct' and value['proxyDns']}
            if route and auth in WINDOWS_AUTH:
                if sys.platform != 'win32' or urlsplit(route).scheme not in ('http', 'https'):
                    raise ValueError()
                result['proxy'] = parse_proxy(route)[0]
                result['tunnelKey'] = self._tunnels.issue(target, route, auth, value['caFile'], value['tlsVersion'])
            elif mode == 'system' and route and token == self.scope and 'pdfRoute' in body:
                result.update(self._pdf_route_preference(body, target, route, value['caFile']))
            return result
        except (ValueError, TypeError, OSError, RuntimeError):
            # Proxy URLs and credentials may be embedded in native errors.
            return {'ok': False, 'code': 'PROXY_CONFIG', 'message': 'Unable to resolve the configured proxy. Check the system proxy, PAC and credentials.'}

    @Slot(str, str)
    def test(self, raw, url):
        if self._probe:
            return
        try:
            _target(url)
            saved, tools = self._read()
            value, password = (self._draft(json.loads(raw), saved) if raw else
                               ({**saved, 'proxyDns': self._effective_dns(saved, tools)}, ''))
        except (TypeError, ValueError, OSError, AttributeError) as error:
            self._probe_result = {'ok': False, 'stage': 'settings', 'message': str(error)[:250]}
            self.changed.emit()
            return
        scope = secrets.token_urlsafe(32)
        self._probe = (scope, value, password)
        self._probe_result = {}
        self.changed.emit()
        executable = self.b._release / 'bridge.mjs'
        address = f'http://127.0.0.1:{self.b.private_server.port}/'
        token = self.b.private_token

        def work():
            wait_kernel = getattr(self.b, '_wait_for_startup_kernel_verification', None)
            if callable(wait_kernel):
                wait_kernel()
            current_executable = getattr(self.b, '_release', executable.parent) / 'bridge.mjs'
            from .windows_job import run_managed
            result = run_managed([node_executable(), str(current_executable), '--cowork-web-test'],
                input=json.dumps(dict(url=url, gateway=address, token=token, scope=scope)),
                capture_output=True, text=True, encoding='utf-8', env=node_environment(),
                timeout=20, creationflags=CREATE_NO_WINDOW)
            try:
                response = json.loads(result.stdout)
                return response
            except ValueError:
                raise RuntimeError('连接测试未能运行 / Could not run the connection test') from None

        self.b._job('cowork-web:' + scope, work)

    def _finished(self, name, result):
        if not self._probe or name != 'cowork-web:' + self._probe[0]:
            return
        self._probe = None
        self._probe_result = result['value'] if result['ok'] else {
            'ok': False, 'stage': 'settings', 'message': '连接测试未能运行 / Could not run the connection test',
        }
        self.changed.emit()
