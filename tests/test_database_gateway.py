"""Loopback-only scoped grant integration tests."""
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from app.gateway import Gateway, LocalServer
from app.model_groups import GROUP_MODEL


class DatabaseGateway(unittest.TestCase):
    def test_revoke_interrupts_silent_upstream_and_preserves_other_session(self):
        entered, closed = threading.Event(), threading.Event()
        class Provider(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                self.connection.settimeout(5)
                entered.set()
                try:
                    if not self.connection.recv(1):
                        closed.set()
                except ConnectionError:
                    closed.set()

        with HTTPServer(('127.0.0.1',0),Provider) as upstream, tempfile.TemporaryDirectory() as td:
            provider = dict(id='selected',api='openai',name='fixture',key='',
                            baseUrl=f'http://127.0.0.1:{upstream.server_port}/v1',
                            models=[dict(alias='same',upstream='one')])
            store = NS(directory=Path(td),data={'providers':[dict(provider,id='other',baseUrl='http://127.0.0.1:1/v1'),provider]})
            server = LocalServer(Gateway(store,None),0,'fixture',private=True)
            worker = threading.Thread(target=upstream.handle_request,daemon=True)
            if not hasattr(server, 'data_grants'):
                server.close()
                self.fail('No scoped grants')
            worker.start()
            grants = server.data_grants
            token = grants.issue('first','selected','same')
            group = grants.issue('second','group',GROUP_MODEL)
            conn = http.client.HTTPConnection('127.0.0.1',server.port,timeout=4)
            headers={'Authorization':'Bearer '+token}
            try:
                for path in ['/v1/models','/chat/completions','/umeko/study-tools','/v1/embeddings']:
                    conn.request('POST',path,'{}',headers)
                    response=conn.getresponse()
                    self.assertEqual(response.status,401)
                    response.read()
                    conn.close()
                body={'model':'invalid','_umeko_provider':'other','messages':[{'role':'user','content':'fixture'}]}
                conn.request('POST','/v1/chat/completions',json.dumps(body),headers)
                self.assertTrue(entered.wait(4))
                grants.revoke('first')
                self.assertTrue(closed.wait(3))
                self.assertIsNone(grants.resolve(token))
                self.assertEqual(grants.resolve(group)[2],GROUP_MODEL)
                with patch('app.gateway.time.monotonic',return_value=float('inf')):
                    self.assertIsNone(grants.resolve(group))
            finally:
                conn.close()
                server.close()
                worker.join(6)
            self.assertIsNone(grants.resolve(group))
