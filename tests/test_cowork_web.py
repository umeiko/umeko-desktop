"""Offline coverage for desktop, coding and already-running child web routes."""
from base64 import b64encode
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import runpy
import shutil
import socket
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QObject, Signal

from app.cowork_web import CoworkWeb, parse_proxy
from app.gateway import LocalServer

ROOT = Path(__file__).resolve().parents[1]
TLS = ROOT / 'tests/fixtures/cowork-tls'


class Desktop(QObject):
    jobDone = Signal(str, object)

    def __init__(self, path):
        super().__init__()
        self.b = self
        self.store = SimpleNamespace(directory=path, data={'desktop': {'coworkEnabled': True}})
        self.private_server = SimpleNamespace()


class Proxy(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def do_CONNECT(self):
        auth = self.headers.get('Proxy-Authorization')
        basic = 'Basic ' + b64encode(b'TEST\\agent:fake@password').decode()
        if self.headers.get('X-Umeko-Web-Tunnel') or self.headers.get('Authorization', '').startswith('Bearer'):
            return self.send_error(401)
        if auth == 'NTLM Zmlyc3Q=':
            self.challenged = True
            self.send_response(407)
            self.send_header('Proxy-Authenticate', 'NTLM Y2hhbGxlbmdl')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        if auth != basic and not (auth == 'NTLM bGFzdA==' and getattr(self, 'challenged', False)):
            self.send_response(407)
            self.send_header('Proxy-Authenticate', 'NTLM')
            self.send_header('Proxy-Authenticate', 'Basic realm="fixture"')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()
        self.close_connection = True
        with self.server.tls.wrap_socket(self.connection, server_side=True) as upstream:
            request = b''
            while b'\r\n\r\n' not in request:
                data = upstream.recv(4096)
                if not data:
                    return
                request += data
            if b'authorization:' in request.lower() or b'x-umeko-web-tunnel:' in request.lower():
                return
            if request.startswith(b'GET /notice ') or (
                    request.startswith(b'GET /legacy ') and upstream.version() != 'TLSv1.2'):
                upstream.sendall(b'HTTP/1.1 302 Found\r\nLocation: http://notice.invalid/proxycontrolwarn/httpwarning_1.html\r\nContent-Length: 0\r\n\r\n')
            else:
                body = b'Authorized news'
                if request.startswith(b'GET /protocol '):
                    body = upstream.version().encode()
                if request.startswith(b'GET /search?'):
                    body = b'<rss><channel><item><title>Robotics industry news</title><link>https://wiki.cowork.test/news</link></item></channel></rss>'
                upstream.sendall(b'HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nConnection: close\r\nContent-Length: '
                                 + str(len(body)).encode() + b'\r\n\r\n' + body)


class FakeSSPI:
    complete = False

    def step(self, token):
        if token is None:
            return b'first'
        if token != b'challenge':
            raise ValueError()
        self.complete = True
        return b'last'


class WebTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.enterContext(patch.dict(os.environ, UMEKO_DATA_DIR=str(self.root)))
        self.desktop = Desktop(self.root)
        self.enterContext(patch('app.cowork_web.protect', side_effect=lambda s, decrypt=False:
                                'fake@password' if decrypt else 'sealed'))

    def test_custom_proxy_and_secret_binding(self):
        web = CoworkWeb(self.desktop)
        self.assertEqual(parse_proxy(r'TEST\user:p%40ss@proxy.test:8080'), ('http://proxy.test:8080', 'TEST\\user', 'p@ss'))
        self.assertEqual(parse_proxy('user:pass@proxy.test'), ('http://proxy.test', 'user', 'pass'))
        self.assertTrue(web.save(json.dumps({'proxy': r'TEST\agent:fake%40password@proxy.test'})))
        self.assertNotIn('fake', web._tool_preferences_file.read_text())
        self.assertTrue(web.settings['hasPassword'])
        self.assertTrue(web.save(json.dumps({'proxy':'proxy.test', 'username':r'TEST\agent'})))
        self.assertTrue(web.settings['hasPassword'])
        self.assertTrue(web.save(json.dumps({'proxy':'other.test', 'username':r'TEST\agent'})))
        self.assertFalse(web.settings['hasPassword'])
        self.assertFalse(web.save(json.dumps({'proxy':'bad:fake@proxy.test/path'})))
        self.assertNotIn('fake', str(web.result))
        self.assertFalse(web.route({'scope':'invalid', 'toolPreferences':{}})['ok'])
        self.assertFalse(web.route({'scope':web.scope, 'toolPreferences':{'caFile':'test'}})['ok'])

    def test_shared_settings_and_legacy(self):
        self.desktop.store.data['coworkWebNetwork'] = {'mode':'custom', 'proxy':'http://old.test'}
        web = CoworkWeb(self.desktop)
        web._tool_preferences_file.write_text('{"search":"papers", "proxyDns":"proxy"}')
        self.assertEqual(web.settings['proxy'], 'http://old.test')
        self.assertEqual(web.settings['tlsVersion'], 'auto')
        self.assertFalse(web.save('{"tlsVersion":"1.0"}'))
        self.assertFalse(web.route({'scope':web.scope, 'toolPreferences':{'tlsVersion':'disabled'}})['ok'])
        self.assertTrue(web.save('{"tlsVersion":"1.2","proxyDns":true}'))
        self.assertTrue(web.settings['proxyDns'])
        self.assertTrue(web.route({'scope':web.scope, 'toolPreferences':{'mode':'direct', 'search':'web'}})['ok'])
        self.assertEqual(web.settings['mode'], 'direct')
        self.assertTrue(web.save('{"mode":"system","proxyDns":false}'))
        other = CoworkWeb(self.desktop)
        current = other.route({'scope':other.coding_scope, 'toolPreferences':{}})['toolPreferences']
        self.assertEqual(current['search'], 'web')
        self.assertFalse(current['effectiveProxyDns'])
        self.assertEqual(current['mode'], 'system')
        self.assertEqual(current['tlsVersion'], '1.2')
        probe = other.route({'scope':other.scope, 'url':'https://wiki.cowork.test',
                             'probeSettings':{'mode':'direct', 'tlsVersion':'auto'}})
        self.assertEqual(probe['tlsVersion'], 'auto')
        self.assertEqual(other.settings['tlsVersion'], '1.2')
        self.assertTrue(web.save('{"proxy":"changed.test"}'))
        self.assertFalse(other.route({'scope':other.scope, 'revision':current['revision'],
                                      'toolPreferences':{'proxyAuth':'basic'}})['ok'])
        self.assertEqual(web.settings['proxy'], 'http://changed.test')

    def test_briefing_script_negotiates_tls_and_rejects_access_notices(self):
        fetch = runpy.run_path(str(ROOT/'cowork-skills/morning-briefing/scripts/fetch_briefing.py'))['http_get']

        class News(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path == '/notice':
                    self.send_response(302)
                    self.send_header('Location', 'http://notice.invalid/proxycontrolwarn/blocked')
                else:
                    self.send_response(200)
                self.end_headers()
                self.wfile.write(self.connection.version().encode())

        server = ThreadingHTTPServer(('127.0.0.1', 0), News)
        self.addCleanup(server.server_close)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(TLS/'server.pem', TLS/'server-key.pem')
        server.socket = context.wrap_socket(server.socket, server_side=True)
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        addresses = socket.getaddrinfo('127.0.0.1', server.server_port, type=socket.SOCK_STREAM)
        self.enterContext(patch('socket.getaddrinfo', return_value=addresses))
        self.enterContext(patch.dict(os.environ, SSL_CERT_FILE=str(TLS/'ca.pem'), NO_PROXY='*', no_proxy='*'))
        base = f'https://wiki.cowork.test:{server.server_port}'
        for version, protocol in [('auto', b'TLSv1.3'), ('1.2', b'TLSv1.2')]:
            with patch.dict(os.environ, UMEKO_BRIEFING_TLS_VERSION=version):
                self.assertEqual(fetch(base + '/feed')[0], protocol)
                with self.assertRaisesRegex(ValueError, 'access notice'):
                    fetch(base + '/notice')

    @unittest.skipUnless(shutil.which('node') and (ROOT/'runtime/node_modules').exists(), 'requires Pi dependencies')
    def test_live_proxy(self):
        proxy = ThreadingHTTPServer(('127.0.0.1', 0), Proxy)
        self.addCleanup(proxy.server_close)
        proxy.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        # Use a test-only CA to serve both the news site and the search feed.
        # Hosts without openssl can still exercise the checked-in news fixture.
        ca = TLS/'ca.pem'
        openssl = shutil.which('openssl')
        if openssl:
            ca = self.root/'fixture.pem'
            key = self.root/'fixture-key.pem'
            subprocess.run([openssl, 'req', '-x509', '-nodes', '-newkey', 'rsa:2048', '-days', '1',
                            '-subj', '/CN=wiki.cowork.test', '-addext', 'subjectAltName=DNS:wiki.cowork.test,DNS:www.bing.com',
                            '-out', str(ca), '-keyout', str(key)], capture_output=True, check=True, timeout=15)
            proxy.tls.load_cert_chain(ca, key)
        else:
            proxy.tls.load_cert_chain(TLS/'server.pem', TLS/'server-key.pem')
        Thread(target=proxy.serve_forever, daemon=True).start()
        self.addCleanup(proxy.shutdown)
        endpoint = f'http://127.0.0.1:{proxy.server_port}'
        self.enterContext(patch('app.cowork_web.system_web_proxy', return_value=endpoint))
        self.enterContext(patch('app.web_proxy_auth._context', side_effect=lambda *_: FakeSSPI()))
        server = self.desktop.private_server = LocalServer(None, 0, 'test-token', private=True)
        self.addCleanup(server.close)
        web = CoworkWeb(self.desktop)
        self.assertTrue(web.save(json.dumps({'proxyDns':True, 'caFile':str(ca)})))
        options = dict(gateway=f'http://127.0.0.1:{server.port}/', scope=web.scope, coding=web.coding_scope,
                       token=server.token, endpoint=endpoint, search=bool(openssl))
        client = subprocess.run(['node', 'tests/fixtures/cowork-proxy-client.mjs'], input=json.dumps(options),
                                cwd=ROOT, capture_output=True, text=True, timeout=40)
        self.assertEqual(client.returncode, 0, client.stderr)
        self.assertEqual(web.settings['username'], r'TEST\agent')
        self.assertEqual(web.settings['proxy'], endpoint)
        self.assertTrue(web.settings['hasPassword'])
        self.assertNotIn('fake', web._tool_preferences_file.read_text())
        if sys.platform == 'win32':
            self.assertEqual(web.settings['proxyAuth'], 'ntlm')
