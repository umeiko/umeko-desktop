"""HTTP/1.1 connections owned by one gateway. No pipelining or body draining."""
from dataclasses import dataclass
import http.client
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


def _route(handler, req, headers, context):
    url = urllib.parse.urlsplit(req.full_url)
    origin = (url.scheme, url.hostname, url.port or (443 if url.scheme == 'https' else 80))
    # urllib has already applied system bypass rules or the explicit provider
    # proxy. Include both the configured route and the actual peer / CONNECT.
    proxies = tuple(tuple(sorted(h.proxies.items())) for h in handler.parent.handlers
                    if isinstance(h, urllib.request.ProxyHandler))
    proxy = ((policy.get() or {}).get('mode'), proxies, req.type, req.host,
             req._tunnel_host, headers.get('Proxy-Authorization'))
    tls = (context, context.verify_mode, context.check_hostname) if context else ()
    return _Route(origin, proxy, tls)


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
            return method(*args, **kwargs)
        except BaseException:
            self.close(failed=True)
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
        complete = raw.length == 0 or (raw.chunked and raw.isclosed() and raw.chunk_left is None)
        try:
            try:
                raw.close()
            finally:
                if self._handles:
                    self._cancelled.release(self._handles)
            if (self._pool and not failed and complete and not raw.will_close
                    and 200 <= raw.status < 300 and conn.sock is not None
                    and not self._cancelled.is_set()):
                self._pool.put(self._generation, self._route, conn)
                conn = None
        finally:
            if conn is not None:
                conn.close()

    def __del__(self):
        self.close(failed=True)


def _connect(conn, timeout, limit, cancelled, handles):
    create = conn._create_connection

    def connect(*args, **kwargs):
        check_cancelled(cancelled)
        sock = create(*args, **kwargs)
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
    route = _route(handler, req, headers, kwargs.get('context')) if pool else None
    tunnel = {}
    if req._tunnel_host and 'Proxy-Authorization' in headers:
        tunnel['Proxy-Authorization'] = headers.pop('Proxy-Authorization')
    if not pool or 'close' in headers.get('Connection', '').lower():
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
        except BaseException as error:
            if conn is not None:
                conn.close()
            if handles:
                cancelled.release(handles)
            check_cancelled(cancelled)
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
