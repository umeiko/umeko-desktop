"""HTTP/1.1 connections owned by one gateway. No pipelining or body draining."""
from dataclasses import dataclass
import errno
import http.client
import io
import select
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import current_request_cancelled
from .network import RequestCancellation, check_cancelled, policy


@dataclass(frozen=True, repr=False)
class _Route:
    origin: tuple
    proxy: tuple
    tls: tuple
    headers: tuple


def _route(handler, req, headers, context):
    url = urllib.parse.urlsplit(req.full_url)
    origin = (url.scheme, url.hostname, url.port or (443 if url.scheme == 'https' else 80))
    # urllib has already applied system bypass rules or the explicit provider
    # proxy. Include both the configured route and the actual peer / CONNECT.
    proxies = tuple(tuple(sorted(h.proxies.items())) for h in handler.parent.handlers
                    if isinstance(h, urllib.request.ProxyHandler))
    proxy = ((policy.get() or {}).get('mode'), proxies, req.type, req.host,
             req.has_proxy(), req._tunnel_host)
    tls = (id(context), context, context.verify_mode, context.check_hostname,
           context.verify_flags) if context else ()
    # Custom provider credentials can have arbitrary header names. Body size
    # is per message and must not prevent reuse for different prompts.
    identity = tuple(sorted((k, v) for k, v in headers.items() if k != 'Content-Length'))
    return _Route(origin, proxy, tls, identity)


def _stale(sock):
    # No response data is expected between requests. A pending FIN, TLS
    # close_notify or unsolicited byte makes even a POST unsafe to start.
    if sock is None or sock.fileno() < 0:
        return True
    try:
        if isinstance(sock, ssl.SSLSocket) and sock.pending():
            return True
        readable, _, errors = select.select([sock], [], [sock], 0)
        return bool(readable or errors)
    except (OSError, ValueError):
        return True


class ConnectionPool:
    def __init__(self, *, per_host=4, limit=32, ttl=30):
        if per_host < 1 or limit < 1 or ttl <= 0:
            raise ValueError('Pool limits and idle lifetime must be positive')
        self._per_host, self._limit, self._ttl = per_host, limit, ttl
        self._idle = []
        self._condition = threading.Condition()
        self._reaper = None
        self._generation = 0
        self._contexts = {}

    def context(self, key, create):
        with self._condition:
            generation = self._generation
            cached = self._contexts.get(key)
            if cached and time.monotonic() < cached[0]:
                return cached[1]
        # Do certificate I/O outside the lock. Concurrent first callers use
        # the same winning context even if they both constructed one.
        context = create()
        with self._condition:
            if generation != self._generation:
                return context
            cached = self._contexts.get(key)
            if cached and time.monotonic() < cached[0]:
                return cached[1]
            if key not in self._contexts and len(self._contexts) >= self._limit:
                self._contexts.pop(next(iter(self._contexts)))
            self._contexts[key] = (time.monotonic() + self._ttl, context)
        return context

    def _expire(self):
        now = time.monotonic()
        while self._idle and self._idle[0][0] <= now:
            self._idle.pop(0)[2].close()

    def _reap(self):
        with self._condition:
            while self._idle:
                self._condition.wait(max(0, self._idle[0][0] - time.monotonic()))
                self._expire()
            self._reaper = None

    def take(self, route):
        with self._condition:
            self._expire()
            for index in reversed(range(len(self._idle))):
                if self._idle[index][1] == route:
                    return self._generation, self._idle.pop(index)[2]
            return self._generation, None

    def put(self, generation, route, conn):
        with self._condition:
            if generation != self._generation:
                conn.close()
                return
            self._expire()
            same = [i for i, (_, key, _) in enumerate(self._idle) if key.origin[1] == route.origin[1]]
            if len(same) >= self._per_host:
                self._idle.pop(same[0])[2].close()
            if len(self._idle) >= self._limit:
                self._idle.pop(0)[2].close()
            if self._reaper is None:
                worker = threading.Thread(target=self._reap, name='gateway-idle', daemon=True)
                worker.start()
                self._reaper = worker
            self._idle.append((time.monotonic() + self._ttl, route, conn))

    def close(self):
        # A private and a restartable public listener can share the gateway.
        # In-flight requests keep ownership but cannot refill a cleared pool.
        with self._condition:
            self._generation += 1
            self._contexts.clear()
            for _, _, conn in self._idle:
                conn.close()
            self._idle.clear()
            self._condition.notify_all()


def _reusable(raw):
    # HTTPResponse.will_close only looks at the first Connection field and
    # permits HTTP/1.0 keep-alive. Reject ambiguous message boundaries.
    if (raw.version != 11 or raw.will_close or not 200 <= raw.status < 300
            or raw.status == 204 or raw.headers.defects):
        return False
    for name in ('Connection', 'Proxy-Connection'):
        if any('close' in value.lower() for value in raw.headers.get_all(name, [])):
            return False
    lengths = raw.headers.get_all('Content-Length', [])
    transfers = raw.headers.get_all('Transfer-Encoding', [])
    if transfers:
        return (not lengths and len(transfers) == 1 and raw.chunked
                and raw.isclosed() and raw.chunk_left is None)
    return (len(lengths) == 1 and lengths[0].strip().isascii()
            and lengths[0].strip().isdigit() and raw.length == 0)


class _Response:
    def __init__(self, raw, conn, pool, route, generation, cancelled, handles):
        self._raw, self._conn, self._pool = raw, conn, pool
        self._route, self._generation = route, generation
        self._cancelled, self._handles = cancelled, handles

    def __getattr__(self, name):
        return getattr(self._raw, name)

    def __enter__(self):
        return self

    def __exit__(self, exc, *_):
        self.close(failed=exc is not None)

    def __iter__(self):
        return iter(self.readline, b'')

    def _read(self, method, *args, **kwargs):
        try:
            check_cancelled(self._cancelled)
            result = method(*args, **kwargs)
            check_cancelled(self._cancelled)
            return result
        except BaseException:
            self.close(failed=True)
            check_cancelled(self._cancelled)
            raise

    def read(self, *args, **kwargs):
        return self._read(self._raw.read, *args, **kwargs)

    def read1(self, *args, **kwargs):
        return self._read(self._raw.read1, *args, **kwargs)

    def readline(self, *args, **kwargs):
        return self._read(self._raw.readline, *args, **kwargs)

    def readinto(self, *args, **kwargs):
        return self._read(self._raw.readinto, *args, **kwargs)

    def readlines(self, *args, **kwargs):
        return self._read(self._raw.readlines, *args, **kwargs)

    def close(self, *, failed=False):
        conn, self._conn = self._conn, None
        if conn is None:
            return
        raw = self._raw
        # TracedResponse and urllib wrappers forward close(), not __exit__.
        # Conservatively discard during exception or generator unwinding,
        # even when a parser already buffered the entire body.
        failed = failed or sys.exc_info()[0] is not None
        # isclosed() alone also means premature EOF. Do not drain a stream
        # after [DONE]: a missing chunk terminator might block indefinitely.
        try:
            try:
                complete = self._pool and not failed and _reusable(raw)
                raw.close()
            finally:
                if self._handles:
                    self._cancelled.release(self._handles)
            if complete and not self._cancelled.is_set() and not _stale(conn.sock):
                self._pool.put(self._generation, self._route, conn)
                conn = None
        finally:
            if conn is not None:
                conn.close()

    def __del__(self):
        self.close(failed=True)


def _wait_ready(sock, deadline, cancelled, *, reading=False):
    # On Windows shutdown() on a duplicate socket need not wake select()
    # until the peer also closes. Bound the cancellation latency ourselves.
    while True:
        check_cancelled(cancelled)
        remaining = 0.05 if deadline is None else deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('timed out')
        if any(select.select([sock] if reading else [], [] if reading else [sock],
                             [sock], min(0.05, remaining))):
            return


class _CancellableReader(io.RawIOBase):
    """Keep makefile's lifetime semantics, including close-delimited bodies."""
    def __init__(self, source, cancelled):
        self._source = source
        self._sock = source._sock
        self._cancelled = cancelled

    def readable(self):
        return True

    def fileno(self):
        return self._source.fileno()

    def close(self):
        self._source.close()
        super().close()

    def readinto(self, buffer):
        sock = self._sock
        timeout = sock.gettimeout()
        deadline = None if timeout is None else time.monotonic() + timeout
        sock.setblocking(False)
        try:
            while True:
                check_cancelled(self._cancelled)
                try:
                    return sock.recv_into(buffer)
                except (BlockingIOError, ssl.SSLWantReadError):
                    _wait_ready(sock, deadline, self._cancelled, reading=True)
                except ssl.SSLWantWriteError:
                    _wait_ready(sock, deadline, self._cancelled)
        finally:
            sock.settimeout(timeout)


def _response_factory(cancelled):
    def response(*args, **kwargs):
        raw = http.client.HTTPResponse(*args, **kwargs)
        raw.fp = io.BufferedReader(_CancellableReader(raw.fp.detach(), cancelled))
        return raw
    return response


def _connect_tcp(address, timeout, source_address, cancelled):
    """Like socket.create_connection, but cancellation also covers a pending SYN."""
    if timeout is socket._GLOBAL_DEFAULT_TIMEOUT:
        timeout = socket.getdefaulttimeout()
    deadline = None if timeout is None else time.monotonic() + timeout
    last_error = OSError('getaddrinfo returned no addresses')
    for family, kind, proto, _, peer in socket.getaddrinfo(*address, type=socket.SOCK_STREAM):
        check_cancelled(cancelled)
        sock = socket.socket(family, kind, proto)
        try:
            if source_address:
                sock.bind(source_address)
            sock.setblocking(False)
            code = sock.connect_ex(peer)
            if code in (errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY, errno.EINTR):
                _wait_ready(sock, deadline, cancelled)
                code = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
            if code:
                raise OSError(code, 'TCP connection failed')
            sock.settimeout(timeout)
            return sock
        except OSError as error:
            sock.close()
            check_cancelled(cancelled)
            last_error = error
        except BaseException:
            sock.close()
            raise
    raise last_error


def _connect_https(conn, cancelled):
    # Same CONNECT and SNI selection as HTTPSConnection.connect, but keep
    # control of the handshake while the server is silent.
    http.client.HTTPConnection.connect(conn)
    timeout = conn.sock.gettimeout()
    deadline = None if timeout is None else time.monotonic() + timeout
    conn.sock = conn._context.wrap_socket(conn.sock, server_hostname=conn._tunnel_host or conn.host,
                                         do_handshake_on_connect=False)
    conn.sock.setblocking(False)
    while True:
        check_cancelled(cancelled)
        try:
            conn.sock.do_handshake()
            conn.sock.settimeout(timeout)
            return
        except ssl.SSLWantReadError:
            _wait_ready(conn.sock, deadline, cancelled, reading=True)
        except ssl.SSLWantWriteError:
            _wait_ready(conn.sock, deadline, cancelled)


def _connect(conn, timeout, limit, cancelled, handles):
    create = conn._create_connection

    def connect(address, timeout, source_address):
        check_cancelled(cancelled)
        sock = _connect_tcp(address, timeout, source_address, cancelled)
        try:
            handles.append(cancelled.track(sock))
        except BaseException:
            sock.close()
            raise
        return sock

    if isinstance(cancelled, RequestCancellation):
        conn._create_connection = connect
    if limit is not None:
        conn.timeout = min(limit, timeout) if isinstance(timeout, (int, float)) else limit
    try:
        if isinstance(cancelled, RequestCancellation) and isinstance(conn, http.client.HTTPSConnection):
            _connect_https(conn, cancelled)
        else:
            conn.connect()
    finally:
        conn._create_connection = create
        conn.timeout = timeout


def open_request(handler, http_class, req, pool, **kwargs):
    """Keep urllib's header precedence, proxy routing and error conventions."""
    if not req.host:
        raise urllib.error.URLError('no host given')
    cancelled = current_request_cancelled()
    check_cancelled(cancelled)
    headers = {k.title(): v for k, v in {**req.headers, **req.unredirected_hdrs}.items()}
    if not req._tunnel_host and not req.has_proxy():
        headers.pop('Proxy-Authorization', None)
        req.remove_header('Proxy-authorization')
    if req.type == 'https' and (not kwargs.get('context') or kwargs['context'].verify_mode == ssl.CERT_NONE):
        pool = None
    route = _route(handler, req, headers, kwargs.get('context')) if pool else None
    tunnel = {}
    if req._tunnel_host and 'Proxy-Authorization' in headers:
        auth = headers.pop('Proxy-Authorization')
        # http.client builds CONNECT separately from normal putheader().
        if not isinstance(auth, str) or '\r' in auth or '\n' in auth:
            raise urllib.error.URLError('无效的代理认证头')
        tunnel['Proxy-Authorization'] = auth
    if (not pool or 'close' in headers.get('Connection', '').lower()
            or 'Upgrade' in headers or req.get_method() in ('HEAD', 'CONNECT')):
        headers['Connection'] = 'close'
        pool = None
    generation, conn = pool.take(route) if pool else (0, None)
    method = req.get_method()
    for attempt in range(2):
        handles = []
        reused = conn is not None
        writing = waiting_headers = False
        try:
            if reused and _stale(conn.sock):
                conn.close()
                conn = None
                reused = False
            if conn is None:
                conn = http_class(req.host, timeout=req.timeout, **kwargs)
                if req._tunnel_host:
                    conn.set_tunnel(req._tunnel_host, headers=tunnel)
            if isinstance(cancelled, RequestCancellation):
                conn.response_class = _response_factory(cancelled)
            if not reused:
                _connect(conn, req.timeout, getattr(handler, '_connect_timeout', None), cancelled, handles)
            elif isinstance(cancelled, RequestCancellation):
                handles.append(cancelled.track(conn.sock))
            conn.timeout = req.timeout
            timeout = socket.getdefaulttimeout() if req.timeout is socket._GLOBAL_DEFAULT_TIMEOUT else req.timeout
            conn.sock.settimeout(timeout)
            check_cancelled(cancelled)
            writing = True
            conn.request(method, req.selector, req.data, headers, encode_chunked=req.has_header('Transfer-encoding'))
            sent = getattr(handler, 'request_sent', None)
            if sent:
                sent()
            waiting_headers = True
            raw = conn.getresponse()
            if isinstance(cancelled, RequestCancellation):
                del conn.response_class
            if cancelled.is_set():
                raw.close()
                check_cancelled(cancelled)
            if raw.status == 407 and req.has_proxy():
                # System credentials are injected after tracing starts, so
                # no part of a proxy auth challenge can be trusted for logs.
                raw.close()
                raise urllib.error.HTTPError(req.full_url, 407, 'Proxy authentication required',
                                             http.client.HTTPMessage(), None)
        except BaseException as error:
            if conn is not None:
                conn.close()
            if handles:
                cancelled.release(handles)
            check_cancelled(cancelled)
            # http.client includes the proxy's untrusted reason phrase in
            # tunnel errors. It can echo credentials into the request report.
            if req._tunnel_host and not writing:
                if isinstance(error, OSError) and str(error).startswith('Tunnel connection failed:'):
                    raise urllib.error.URLError('Proxy CONNECT failed') from None
                if isinstance(error, http.client.BadStatusLine):
                    raise urllib.error.URLError('Invalid proxy CONNECT response') from None
            # Once request() starts, even a failed sendall may have delivered
            # a POST. Only replay a bodyless, safe method after that point.
            safe = method in ('GET', 'HEAD', 'OPTIONS') and req.data is None
            if (reused and not attempt and (not writing or safe)
                    and isinstance(error, (http.client.BadStatusLine, ConnectionResetError, BrokenPipeError))):
                conn = None
                continue
            if isinstance(error, OSError) and not waiting_headers:
                raise urllib.error.URLError(error) from error
            raise
        raw.url, raw.msg = req.get_full_url(), raw.reason
        return _Response(raw, conn, pool, route, generation, cancelled, handles)
