"""Loopback HTTP/1.1 tests. The CONNECT fixture terminates TLS locally."""
from concurrent.futures import ThreadPoolExecutor
import base64
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import select
import ssl
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import urllib.request

from app.gateway import Gateway, LocalServer
from umeko_provider_sdk import request_scope
from umeko_provider_sdk._connection_pool import ConnectionPool
from umeko_provider_sdk.network import (
    RequestCancellation, SplitTimeoutHTTPHandler, SplitTimeoutHTTPSHandler,
    TracedResponse, network_scope, proxy_handler, set_response_timeout, tls_context,
)

FIXTURE = Path(__file__).parent / 'fixtures/update-tls'
DIRECT = {'mode': 'direct', 'caFile': str(FIXTURE / 'ca.pem')}


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    disable_nagle_algorithm = True

    def log_message(self, *_):
        pass

    def do_CONNECT(self):
        self.server.tunnels.append((self.path, self.headers.get('Proxy-Authorization')))
        self.send_response_only(200)
        self.end_headers()
        self.close_connection = True
        with self.server.context.wrap_socket(self.connection, server_side=True) as tls:
            Handler(tls, self.client_address, self.server)

    def do_GET(self):
        self.rfile.read(int(self.headers.get('Content-Length', 0)))
        calls = self.server.calls
        calls.append((self.client_address[1], self.path, self.headers.get('Proxy-Authorization')))
        if self.path == '/v1/chat/completions':
            if len(calls) == 1:
                self.send_response(200)
                data = b'{"choices":[{"message":{"content":"ok"},"finish_reason":"stop"}]}'
            else:
                self.send_response(403)
                data = self.headers['Authorization'].encode()
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path == '/drop' or (self.path == '/once' and len(calls) == 2):
            self.close_connection = True
            return
        if self.path == '/bad' and len(calls) == 2:
            self.wfile.write(b'bad status\r\n')
            self.close_connection = True
            return
        if self.path == '/parallel':
            self.server.barrier.wait(5)
        self.send_response(200)
        if self.path == '/chunked':
            self.send_header('Transfer-Encoding', 'chunked')
            self.end_headers()
            self.wfile.write(b'2\r\nok\r\n0\r\n\r\n')
            return
        if self.path == '/sse':
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Content-Length', '100')
            self.end_headers()
            self.wfile.write(b'data: first\n\n')
            self.connection.settimeout(4)
            try:
                self.connection.recv(1)
            except OSError:
                pass
            self.close_connection = True
            return
        if self.path == '/close':
            self.send_header('Connection', 'close')
        self.send_header('Content-Length', '10' if self.path == '/short' else '2')
        self.end_headers()
        self.wfile.write(b'ok')
        if self.path in ('/stale', '/short'):
            self.close_connection = True

    do_POST = do_GET


class PoolTests(unittest.TestCase):
    def setUp(self):
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(FIXTURE / 'server.pem', FIXTURE / 'server-key.pem')
        self.pool = ConnectionPool()
        self.server = self.start()
        self.addCleanup(self.pool.close)

    def start(self, tls=False):
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.calls, server.tunnels, server.context = [], [], self.context
        if tls:
            server.socket = self.context.wrap_socket(server.socket, server_side=True)
        server.url = f'{"https" if tls else "http"}://127.0.0.1:{server.server_port}'
        worker = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        return server

    def open(self, path='/', *, server=None, settings=DIRECT, context=None, timeout=3, data=None, headers=None):
        with network_scope(settings, pool=self.pool):
            opener = urllib.request.build_opener(
                proxy_handler(), SplitTimeoutHTTPHandler(),
                SplitTimeoutHTTPSHandler(context=context or tls_context(pool=self.pool)))
            request = urllib.request.Request((server or self.server).url + path, data=data, headers=headers or {})
            return opener.open(request, timeout=timeout)

    def get(self, *args, **kwargs):
        with self.open(*args, **kwargs) as response:
            self.assertEqual(response.read(), b'ok')

    def test_tls_reuse_does_not_retain_cancellation_or_timeouts(self):
        server = self.start(tls=True)
        for i in range(8):
            with request_scope(RequestCancellation()) as cancel:
                with self.open(server=server, data=b'post', timeout=3+i) as response:
                    self.assertEqual(response.fp.raw._sock.gettimeout(), 3+i)
                    self.assertTrue(set_response_timeout(response, 0.5))
                    self.assertEqual(response.read(), b'ok')
                    self.assertFalse(self.pool._idle)
                self.assertFalse(cancel._sockets)
                cancel.set()
        self.assertEqual(self.context.session_stats()['accept_good'], 1)

    def test_clean_chunked_body_and_explicit_close(self):
        self.get('/chunked')
        self.get('/close')
        self.get(headers={'Connection': 'close'})
        self.get()
        self.assertEqual(len({row[0] for row in self.server.calls}), 3)

    def test_idle_fin_before_post_uses_fresh_connection(self):
        self.get('/stale')
        sock = self.pool._idle[0][2].sock
        self.assertTrue(select.select([sock], [], [], 2)[0])
        self.get(data=b'send once')
        self.assertEqual([row[1] for row in self.server.calls], ['/stale', '/'])

    def test_reset_before_status_retries_safe_request_once(self):
        for path in ('/once', '/bad', '/drop'):
            with self.subTest(path=path):
                self.server.calls.clear()
                self.get()
                if path == '/drop':
                    with self.assertRaises(http.client.RemoteDisconnected):
                        self.get(path)
                else:
                    self.get(path)
                first, stale, fresh = self.server.calls
                self.assertEqual(first[0], stale[0])
                self.assertNotEqual(stale[0], fresh[0])

    def test_post_processed_without_response_is_never_replayed(self):
        self.get()
        with self.assertRaises(http.client.RemoteDisconnected):
            self.get('/drop', data=b'charged')
        self.assertEqual(len(self.server.calls), 2)
        self.assertFalse(self.pool._idle)

    def test_cancel_reused_tls_stream_and_abort_or_timeout(self):
        server = self.start(tls=True)
        for mode in ('cancel', 'abort', 'timeout'):
            with self.subTest(mode=mode), request_scope(RequestCancellation()) as cancel:
                self.get(server=server)
                with self.open('/sse', server=server) as response:
                    self.assertEqual(response.read(13), b'data: first\n\n')
                    if mode == 'cancel':
                        cancel.set()
                    elif mode == 'timeout':
                        set_response_timeout(response, 0.05)
                        with self.assertRaises(TimeoutError):
                            response.read(1)
                self.assertFalse(cancel._sockets)
                self.assertFalse(self.pool._idle)
        self.assertEqual(self.context.session_stats()['accept_good'], 3)

    def test_partial_truncated_and_failed_consumers_discard(self):
        with self.open() as response:
            self.assertEqual(response.read(1), b'o')
        with self.open('/short') as response:
            self.assertEqual(response.read(5), b'ok')
            self.assertEqual(response.read(5), b'')
        record = {'response': {'body': ''}}
        with self.assertRaises(ValueError), TracedResponse(self.open(), record) as response:
            response.read()
            raise ValueError('parser rejected stream')
        self.assertFalse(self.pool._idle)
        self.assertEqual(len({row[0] for row in self.server.calls}), 3)

    def test_context_identity_verify_mode_and_ca_rotation(self):
        server = self.start(tls=True)
        context = ssl.create_default_context(cafile=DIRECT['caFile'])
        self.get(server=server, context=context)
        self.get(server=server, context=ssl.create_default_context(cafile=DIRECT['caFile']))
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        self.get(server=server, context=context)
        with tempfile.TemporaryDirectory() as temp:
            ca = Path(temp) / 'custom.pem'
            ca.write_bytes(Path(DIRECT['caFile']).read_bytes())
            settings = dict(DIRECT, caFile=str(ca))
            self.get(server=server, settings=settings)
            with ca.open('ab') as f:
                f.write(b'\n')
            self.get(server=server, settings=settings)
            ca.write_text('invalid', encoding='ascii')
            with self.assertRaisesRegex(ValueError, 'PEM'):
                self.get(server=server, settings=settings)
        self.assertEqual(self.context.session_stats()['accept_good'], 5)

    def test_proxy_connect_isolation_and_no_proxy_auth_at_origin(self):
        target = self.start(tls=True)
        other = self.start()
        self.get(server=target)
        for proxy in (self.server, other):
            settings = dict(DIRECT, mode='custom', url=proxy.url)
            for token in ('alpha', 'alpha', 'beta'):
                self.get(server=target, settings=settings, headers={'Proxy-Authorization': 'Basic ' + token})
            self.assertEqual([auth for _, auth in proxy.tunnels], ['Basic alpha', 'Basic beta'])
            self.assertEqual([auth for _, _, auth in proxy.calls], [None, None, None])
        self.assertEqual(len(target.calls), 1)
        self.assertNotIn('alpha', repr(self.pool._idle))

    def test_system_http_and_https_proxies_and_bypass_are_separate(self):
        other = self.start()
        target = self.start(tls=True)
        settings = dict(DIRECT, mode='system')
        with patch.dict(os.environ, {'http_proxy': other.url, 'https_proxy': other.url, 'no_proxy': ''}):
            self.get(settings=settings)
            self.get(server=target, settings=settings)
            os.environ['no_proxy'] = '127.0.0.1'
            self.get(settings=settings)
            self.get(server=target, settings=settings)
        self.assertEqual(len(other.tunnels), 1)
        self.assertEqual(len(other.calls), 2)
        self.assertEqual(len(self.server.calls), 1)
        self.assertEqual(len(target.calls), 1)

    def test_reused_connect_does_not_leak_credentials_in_error_report(self):
        credentials = 'test-user:synthetic-proxy-password'
        proxy = self.server.url.replace('://', '://' + credentials + '@')
        provider = dict(id='fixture', name='fixture', api='openai', key='synthetic-model-key',
                        baseUrl=self.start(tls=True).url + '/v1', proxy=dict(DIRECT, mode='system'),
                        models=[dict(alias='test', upstream='test')])
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'https_proxy': proxy, 'no_proxy': ''}):
            gateway = Gateway(SimpleNamespace(directory=Path(temp), data={'providers': [provider]}), None)
            self.addCleanup(gateway.close)
            messages = [dict(role='user', content='test')]
            self.assertEqual(gateway.complete('test', messages).text, 'ok')
            with self.assertRaises(ValueError) as error:
                gateway.complete('test', messages)
            report, = (Path(temp) / 'request-errors').glob('*.json')
            diagnostic = report.read_text(encoding='utf-8') + str(error.exception)
            auth = base64.b64encode(credentials.encode()).decode()
            self.assertEqual([a for _, a in self.server.tunnels], ['Basic ' + auth])
            for secret in (provider['key'], 'synthetic-proxy-password', auth):
                self.assertNotIn(secret, diagnostic)
            self.assertFalse(gateway._pool._idle)

    def test_concurrent_leases_bounds_and_shutdown(self):
        self.server.barrier = threading.Barrier(6)
        with ThreadPoolExecutor(max_workers=6) as workers:
            list(workers.map(self.get, ['/parallel'] * 6))
        self.assertEqual(len(set(row[0] for row in self.server.calls)), 6)
        self.assertEqual(len(self.pool._idle), 4)
        with self.open() as late, tempfile.TemporaryDirectory() as directory:
            gateway = Gateway(SimpleNamespace(directory=Path(directory), data={}), None)
            gateway._pool = self.pool
            sockets = [conn.sock for _, _, conn in self.pool._idle]
            LocalServer(gateway, 0, private=True).close()
            self.assertTrue(all(sock.fileno() == -1 for sock in sockets))
            self.assertEqual(late.read(), b'ok')
        self.assertFalse(self.pool._idle)

    def test_global_bound_evicts_oldest_across_origins(self):
        pool = ConnectionPool(limit=1)
        self.addCleanup(pool.close)
        self.pool = pool
        self.get()
        older = pool._idle[0][2].sock
        self.get(server=self.start())
        self.assertEqual(older.fileno(), -1)
        self.assertEqual(len(pool._idle), 1)

    def test_idle_expiry_without_another_request(self):
        self.pool._ttl = 0.1
        self.get()
        reaper = self.pool._reaper
        reaper.join(3)
        self.assertFalse(reaper.is_alive())
        self.assertFalse(self.pool._idle)
