"""Windows proxy authentication for the desktop's private web transport."""

from base64 import b64decode, b64encode
from collections import OrderedDict
from http.client import HTTPException, HTTPResponse
from ipaddress import ip_address
import re
import secrets
from select import select
import socket
import ssl
from threading import Lock
from time import monotonic
from urllib.parse import unquote, urlsplit


class ProxyFailure(Exception):
    def __init__(self, status, schemes=()):
        self.status = status
        self.schemes = schemes


class AuthenticationError(Exception):
    """Local SSPI failure, distinct from a 407 reported by the proxy."""


def _context(proxy, method):
    import sspilib
    username = unquote(proxy.username or '') or None
    password = unquote(proxy.password or '') if username else None
    domain = None
    if username and '\\' in username:
        domain, username = username.split('\\', 1)
    cred = sspilib.UserCredential(username, password, domain, protocol=method)
    return sspilib.ClientSecurityContext(cred, 'HTTP/' + proxy.hostname)


def _authenticate(connection, proxy, method, authority):
    # Start proactively. Some enterprise gateways return 200 to an anonymous
    # CONNECT and only show a notice inside the tunnel, with no 407 challenge.
    token = None
    context = None
    for _ in range(4):
        try:
            if context is None:
                context = _context(proxy, method)
            outgoing = context.step(token)
        except (OSError, ImportError):
            # Native SSPI errors can contain account details.
            raise AuthenticationError() from None
        if not outgoing:
            raise AuthenticationError()
        auth = b64encode(outgoing).decode('ascii')
        connection.sendall((f'CONNECT {authority} HTTP/1.1\r\nHost: {authority}\r\n'
                            f'Proxy-Authorization: {method} {auth}\r\n'
                            'Proxy-Connection: Keep-Alive\r\n\r\n').encode('ascii'))
        with HTTPResponse(connection) as response:
            response.begin()
            if response.status == 200:
                return
            if response.status != 407:
                raise ProxyFailure(response.status)
            challenges = ','.join(response.headers.get_all('Proxy-Authenticate', []))
            schemes = {name.lower(): data for name, data in re.findall(
                r'(?:^|,)\s*(NTLM|Negotiate|Basic|Digest)\b(?:[ \t]+([A-Za-z0-9+/=]+))?', challenges, re.I)}
            challenge = schemes.get(method.lower())
            if not challenge or context.complete or response.will_close or len(response.read(65537)) > 65536:
                raise ProxyFailure(407, list(schemes))
            token = b64decode(challenge, validate=True)
    raise ProxyFailure(407, [method])


def _relay(client, upstream):
    client.settimeout(30)
    upstream.settimeout(30)
    while True:
        ready = ([upstream] if isinstance(upstream, ssl.SSLSocket) and upstream.pending()
                 else select([client, upstream], [], [], 60)[0])
        if not ready:
            return
        for source in ready:
            chunk = source.recv(65536)
            if not chunk:
                return
            (upstream if source is client else client).sendall(chunk)


class WindowsProxyTunnels:
    """Single-use CONNECT grants. Only the host ever handles SSPI challenges."""

    def __init__(self):
        self._tickets = OrderedDict()
        self._lock = Lock()

    def issue(self, target, proxy, auth, ca_file, tls_version='auto'):
        key = secrets.token_urlsafe(32)
        with self._lock:
            now = monotonic()
            while self._tickets and (len(self._tickets) >= 128 or next(iter(self._tickets.values()))[0] < now):
                self._tickets.popitem(last=False)
            self._tickets[key] = (now + 15, target, urlsplit(proxy), auth, ca_file, tls_version)
        return key

    def serve(self, handler):
        key = handler.headers.get('X-Umeko-Web-Tunnel', '')
        with self._lock:
            ticket = self._tickets.pop(key, None)
        if not ticket or ticket[0] < monotonic():
            return handler.send_error(403)
        _, target, proxy, auth, ca_file, tls_version = ticket
        method = {'ntlm': 'NTLM', 'negotiate': 'Negotiate'}[auth]
        # The bridge uses either the original host or a locally checked IP.
        # The proxy itself comes exclusively from the saved or probed route.
        try:
            host, port = handler.path.rsplit(':', 1)
            if port != str(target.port or (443 if target.scheme == 'https' else 80)):
                raise ValueError()
            if host.lower() != target.hostname:
                ip_address(host.strip('[]'))
            if not re.fullmatch(r'[A-Za-z0-9._:\[\]-]+', host):
                raise ValueError()
        except ValueError:
            return handler.send_error(403)
        try:
            with socket.create_connection((proxy.hostname, proxy.port or (443 if proxy.scheme == 'https' else 80)),
                                          timeout=7) as raw:
                if proxy.scheme == 'https':
                    context = ssl.create_default_context()
                    if tls_version == '1.2':
                        context.minimum_version = context.maximum_version = ssl.TLSVersion.TLSv1_2
                    if ca_file:
                        context.load_verify_locations(cafile=ca_file)
                    upstream = context.wrap_socket(raw, server_hostname=proxy.hostname)
                else:
                    upstream = raw
                with upstream:
                    _authenticate(upstream, proxy, method, handler.path)
                    handler.send_response(200, 'Connection Established')
                    handler.end_headers()
                    try:
                        _relay(handler.connection, upstream)
                    except OSError:
                        pass
                    return
        except AuthenticationError:
            handler.send_response(502)
            handler.send_header('X-Umeko-Proxy-Error', 'SSPI')
            handler.end_headers()
        except ProxyFailure as error:
            handler.send_response(error.status)
            for scheme in error.schemes:
                handler.send_header('Proxy-Authenticate', scheme)
            handler.end_headers()
        except ssl.SSLError:
            handler.send_error(526)
        except (OSError, HTTPException, ValueError):
            handler.send_error(502)
