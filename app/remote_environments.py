"""Saved SSH environment names and transient connection state for the desktop."""
import re
from pathlib import Path
from ipaddress import AddressValueError, IPv4Address


_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}')
_USER = r'[A-Za-z0-9_][A-Za-z0-9._-]{0,63}'
_HOST = re.compile(r'(?:' + _USER + r'@)?[A-Za-z0-9][A-Za-z0-9._-]{0,252}(?::(?P<port>[1-9][0-9]{0,4}))?')
_STATES = {'disconnected', 'connecting', 'connected', 'reconnecting', 'error'}


def valid_ssh_target(host):
    match = _HOST.fullmatch(host)
    return bool(match and (not match['port'] or int(match['port']) <= 65535))


def _is_ipv4(value):
    try:
        IPv4Address(value)
    except AddressValueError:
        return False
    return True


def ssh_address_error(address):
    """Return a translatable error template for manual entry; %1 denotes the bare IP."""
    user, separator, ip = address.partition('@')
    if not separator and _is_ipv4(address):
        return '缺少用户名。如果你用 alice 登录，请填写 alice@%1。'
    if not separator or '@' in ip:
        return '请按「用户名@IP 地址」填写，例如 alice@192.168.1.10。'
    if not user:
        return '请在 @ 前填写远程机器的登录用户名。'
    if len(user) > 64:
        return '用户名不能超过 64 个字符。'
    if not re.fullmatch(_USER, user):
        return '用户名只能包含英文字母、数字、下划线、点和短横线，且不能以点或短横线开头。'
    if '.' in ip and ':' in ip:
        return '请把端口号单独填在「端口」栏。'
    if not _is_ipv4(ip):
        return '请在 @ 后填写有效的 IPv4 地址，例如 192.168.1.10。'
    return ''


def network_config(store):
    proxy = store.data.get('remoteNetworkProxy')
    return {'enabled': store.data.get('remoteNetworkEnabled') is not False,
            'proxy': proxy if isinstance(proxy, str) else ''}


class RemoteEnvironments:
    def __init__(self, store, changed):
        self.store = store
        self.changed = changed
        self.connections = {}
        # Only the authentication choice survives a desktop restart.
        self._passwords = {}

    def configured(self):
        saved = self.store.data.get('remoteEnvironments')
        if not isinstance(saved, list):
            return []
        result = []
        for item in saved:
            if not (isinstance(item, dict)
                    and all(isinstance(item.get(key), str) for key in ('name', 'host', 'platform'))
                    and _NAME.fullmatch(item['name']) and valid_ssh_target(item['host'])
                    and item['platform'] in ('linux', 'windows')):
                continue
            entry = {key: item[key] for key in ('name', 'host', 'platform')}
            identity_file = item.get('identityFile')
            if item.get('authMode') == 'password':
                entry['authMode'] = 'password'
            elif isinstance(identity_file, str) and identity_file.strip():
                entry['identityFile'] = identity_file.strip()
            if item.get('localAccess') == 'directory' and isinstance(item.get('localDirectory'), str) and Path(item['localDirectory']).is_absolute():
                entry.update(localAccess='directory', localDirectory=item['localDirectory'])
            elif item.get('localAccess', 'ask') != 'ask':
                entry['localAccess'] = 'deny'
            result.append(entry)
        return result

    def rows(self):
        rows = []
        for item in self.configured():
            identity = (item['name'], item['host'], item['platform'])
            states = list(self.connections.get(identity, {}).values())
            status = next((status for state in ('connected', 'reconnecting', 'connecting', 'error', 'disconnected')
                           for status in reversed(states) if status['state'] == state), {'state': 'disconnected'})
            base = dict(item)
            if item.get('authMode') == 'password':
                base['passwordRequired'] = identity not in self._passwords
            rows.append(base | status)
        return rows

    def ssh_password_reply(self, event):
        """Private SSH transport reply. Never expose this through desktop tools or rows()."""
        identity = tuple(event.get(key) for key in ('name', 'host', 'platform'))
        password = self._passwords.get(identity) if all(isinstance(k, str) for k in identity) else None
        return {'type': 'remote_ssh_password_reply', 'id': event.get('id'), 'password': password or ''}

    def add(self, name, host, platform, identity_file='', *, password=None):
        if not _NAME.fullmatch(name):
            raise ValueError('Use a unique environment name made of letters, numbers, dots, dashes or underscores.')
        if not valid_ssh_target(host):
            raise ValueError('Enter an OpenSSH host alias or [user@]host with an optional port (1–65535).')
        if platform not in ('linux', 'windows'):
            raise ValueError('platform must be linux or windows')
        clean_identity = str(identity_file or '').strip()
        environments = self.configured()
        existing = next((item for item in environments if item['name'] == name), None)
        item = {'name': name, 'host': host, 'platform': platform}
        if existing:
            item.update({key: existing[key] for key in ('localAccess', 'localDirectory') if key in existing})
        if password is not None:
            if not password or clean_identity:
                raise ValueError('请输入 SSH 登录密码')
            item['authMode'] = 'password'
        elif clean_identity:
            item['identityFile'] = clean_identity
        if existing and any(existing[key] != item[key] for key in ('name', 'host', 'platform')):
            raise ValueError('This environment name already exists.')
        if existing and not (clean_identity or password):
            return next(row for row in self.rows() if row['name'] == name)
        if existing != item:
            self.store.data['remoteEnvironments'] = (
                [item if row['name'] == name else row for row in environments] if existing else [*environments, item])
            self.store.save()
        identity = (name, host, platform)
        if password:
            self._passwords[identity] = password
        else:
            self._passwords.pop(identity, None)
        if existing != item:
            self.connections.pop(identity, None)
        if existing != item or password:
            self.changed()
        return next(row for row in self.rows() if row['name'] == name)

    def set_local_access(self, name, host, mode, directory=''):
        """Only the desktop settings UI can change a host's local grants."""
        environments = self.configured()
        row = next((item for item in environments if item['name'] == name and item['host'] == host), None)
        if not row or mode not in ('ask', 'deny', 'directory'):
            raise ValueError('Invalid remote environment or local access mode')
        row.pop('localDirectory', None)
        row.pop('localAccess', None)
        if mode == 'directory':
            path = Path(directory)
            if not path.is_absolute() or not path.is_dir():
                raise ValueError('请选择有效的本机目录')
            row['localDirectory'] = str(path.resolve(strict=True))
        if mode != 'ask':
            row['localAccess'] = mode
        self.store.data['remoteEnvironments'] = environments
        self.store.save()
        self.changed()

    def remove(self, name):
        environments = self.configured()
        item = next((item for item in environments if item['name'] == name), None)
        if not item:
            raise ValueError('Unknown remote environment: ' + name)
        self.store.data['remoteEnvironments'] = [item for item in environments if item['name'] != name]
        self.store.save()
        self.connections.pop((item['name'], item['host'], item['platform']), None)
        self._passwords.pop((item['name'], item['host'], item['platform']), None)
        self.changed()

    def observe(self, source, event):
        identity = tuple(event.get(key) for key in ('name', 'host', 'platform'))
        state = event.get('state')
        if state not in _STATES:
            return
        if not any(identity == (row['name'], row['host'], row['platform']) for row in self.configured()):
            return
        states = self.connections.setdefault(identity, {})
        status = {'state': state}
        for key in ('sshClient', 'message', 'sshError'):
            if isinstance(event.get(key), str) and event[key]:
                status[key] = event[key]
        for key in ('attempt', 'retryAfterMs', 'nextRetryAt', 'outageStartedAt', 'outageNoticeAt'):
            if isinstance(event.get(key), (int, float)) and not isinstance(event[key], bool) and event[key] > 0:
                status[key] = event[key]
        for key in ('recovered', 'resumed'):
            if isinstance(event.get(key), bool):
                status[key] = event[key]
        download = event.get('download')
        if state in ('connecting', 'reconnecting') and isinstance(download, dict) and isinstance(download.get('asset'), str):
            status['download'] = {key: download[key] for key in ('asset', 'cacheDir') if isinstance(download.get(key), str)} | {
                key: int(download[key]) for key in ('received', 'total')
                if isinstance(download.get(key), (int, float)) and not isinstance(download[key], bool) and download[key] >= 0}
            if download.get('discarded') is True:
                status['download']['discarded'] = True
        progress = event.get('progress')
        if state in ('connecting', 'reconnecting') and isinstance(progress, dict) and isinstance(progress.get('phase'), str):
            prog = {'phase': progress['phase']}
            for key in ('percent', 'sent', 'total'):
                val = progress.get(key)
                if isinstance(val, (int, float)) and not isinstance(val, bool) and val >= 0:
                    prog[key] = int(val)
            status['progress'] = prog
        missing_engine = event.get('missingEngine')
        if state == 'error' and isinstance(missing_engine, dict) and isinstance(missing_engine.get('assetId'), str):
            status['missingEngine'] = {
                key: missing_engine[key] for key in ('assetId', 'targetPlatform', 'label', 'asset')
                if isinstance(missing_engine.get(key), str)
            } | ({'bytes': int(missing_engine['bytes'])}
                 if isinstance(missing_engine.get('bytes'), (int, float)) and not isinstance(missing_engine.get('bytes'), bool)
                 else {})
        network = event.get('networkStatus')
        if state == 'connected' and isinstance(network, dict) and network.get('network') in ('local', 'remote'):
            status['networkStatus'] = {key: network[key] for key in ('network', 'message', 'outbound', 'outboundLabel')
                                       if isinstance(network.get(key), str)}
            if type(network.get('port')) is int and 0 < network['port'] <= 65535:
                status['networkStatus']['port'] = network['port']
        if states.get(source) != status:
            states.pop(source, None)
            states[source] = status
            self.changed()

    def disconnect(self, source):
        changed = False
        for states in self.connections.values():
            if source in states:
                del states[source]
                changed = True
        if changed:
            self.changed()
