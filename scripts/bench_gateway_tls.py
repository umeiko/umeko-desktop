"""Run with Python from either checkout. Only contacts a synthetic loopback upstream."""
import ctypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import ssl
import statistics
import sys
import tempfile
import threading
import time
from types import SimpleNamespace

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT))
from app.gateway import Gateway
from umeko_provider_sdk import request_scope
from umeko_provider_sdk.network import RequestCancellation

FIXTURE = ROOT / 'tests/fixtures/update-tls'
BODY = (b'data: {"choices":[{"index":0,"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\n'
        b'data: [DONE]\n\n')


def handles():
    if os.name == 'nt':
        count = ctypes.c_ulong()
        if ctypes.windll.kernel32.GetProcessHandleCount(ctypes.c_void_p(-1), ctypes.byref(count)):
            return count.value
    elif Path('/proc/self/fd').exists():
        return len(os.listdir('/proc/self/fd'))


class Upstream(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    disable_nagle_algorithm = True

    def handle(self):
        with self.server.changed:
            self.server.clients += 1
        super().handle()

    def do_POST(self):
        self.rfile.read(int(self.headers['Content-Length']))
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Content-Length', str(len(BODY)))
        self.end_headers()
        self.wfile.write(BODY)

    def log_message(self, *_):
        pass


class Server(ThreadingHTTPServer):
    clients = 0
    changed = threading.Condition()

    def shutdown_request(self, request):
        super().shutdown_request(request)
        with self.changed:
            self.clients -= 1
            self.changed.notify_all()

    def sample(self, expected):
        with self.changed:
            if not self.changed.wait_for(lambda: self.clients == expected, timeout=65):
                raise RuntimeError(f'Expected {expected} open clients, saw {self.clients}')
            return dict(open_upstream_connections=self.clients, process_handles=handles())


def main(count=8):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(FIXTURE / 'server.pem', FIXTURE / 'server-key.pem')
    with tempfile.TemporaryDirectory() as temp, Server(('127.0.0.1', 0), Upstream) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        provider = dict(id='fixture', name='loopback', api='openai', key='',
                        proxy={'mode': 'direct', 'caFile': str(FIXTURE / 'ca.pem')},
                        baseUrl=f'https://127.0.0.1:{server.server_port}/v1',
                        models=[dict(alias='test', upstream='test')])
        gateway = Gateway(SimpleNamespace(directory=Path(temp), data={'providers': [provider]}), None)
        pooled = hasattr(gateway, '_pool')
        try:
            before = server.sample(0)
            times = []
            start = time.perf_counter()
            for _ in range(count):
                tick = time.perf_counter()
                with request_scope(RequestCancellation()) as cancelled:
                    events = list(gateway.events('test', [dict(role='user', content='local')]))
                    if not any('ok' in str(event) for event in events) or cancelled._sockets:
                        raise AssertionError('Invalid response or leaked cancellation socket')
                times.append((time.perf_counter() - tick) * 1000)
            total = (time.perf_counter() - start) * 1000
            completed = server.sample(int(pooled))
            idle = time.monotonic()
            expired = server.sample(0)
            print(json.dumps(dict(requests=count, handshakes=context.session_stats()['accept_good'],
                                  total_ms=total, median_ms=statistics.median(times), times_ms=times,
                                  before=before, completed=completed, expired=expired,
                                  idle_wait_s=time.monotonic() - idle), indent=2))
        finally:
            if pooled:
                gateway.close()
            server.shutdown()
            thread.join()


if __name__ == '__main__':
    main()
