"""Shared Database daemon lifecycle and deletion-journal tests."""
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import Mock

from app.database import DatabaseRequestError, SharedDataDaemon, remove_deleted_homes


class SharedDaemonTests(unittest.TestCase):
    def test_invalid_keys_are_discarded_even_when_retry_budget_expires(self):
        with tempfile.TemporaryDirectory() as td:
            daemon = SharedDataDaemon(Path(td))
            self.addCleanup(daemon.close)
            daemon.PURGE_TIMEOUT = 0
            journal = daemon.home / 'pending-deletes.json'
            journal.write_text(json.dumps(['../bad', 'global', 'a' * 16, None]))
            daemon._drain_pending_journal()
            self.assertEqual(json.loads(journal.read_text()), ['a' * 16])

    def test_stale_revoke_does_not_touch_new_generation(self):
        with tempfile.TemporaryDirectory() as td:
            daemon = SharedDataDaemon(Path(td) / 'shared')
            self.addCleanup(daemon.close)
            key = 'a' * 12
            daemon.active_tokens[key] = (2, 'new', Path(td))
            daemon.request = Mock()
            daemon.revoke(key, 1)
            daemon.request.assert_not_called()

    def test_delete_journal_survives_daemon_failure(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            daemon = SharedDataDaemon(root / 'shared')
            self.addCleanup(daemon.close)
            daemon.purge = Mock(side_effect=RuntimeError('engine unavailable'))
            key = 'b' * 12
            remove_deleted_homes(root, {'session': key}, {'session'}, daemon)
            journal = daemon.home / 'pending-deletes.json'
            self.assertTrue(journal.exists())
            self.assertEqual(json.loads(journal.read_text()), [key])

    def test_delete_journal_does_not_wait_forever(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            daemon = SharedDataDaemon(root / 'shared')
            self.addCleanup(daemon.close)
            daemon.purge = Mock(side_effect=lambda key: threading.Event().wait(6))
            key = 'c' * 12
            remove_deleted_homes(root, {'session': key}, {'session'}, daemon)
            self.assertTrue((daemon.home / 'pending-deletes.json').exists())

    def test_register_sends_read_scopes_and_transient_headers(self):
        seen = {}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                seen['path'] = self.path
                seen['headers'] = {k.lower(): v for k, v in self.headers.items()}
                size = int(self.headers.get('Content-Length', '0'))
                seen['body'] = json.loads(self.rfile.read(size))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{}')

            def log_message(self, *_args):
                pass

        with HTTPServer(('127.0.0.1', 0), Handler) as server, tempfile.TemporaryDirectory() as td:
            daemon = SharedDataDaemon(Path(td) / 'shared')
            self.addCleanup(daemon.close)
            daemon.port = server.server_port
            daemon.admin = 'admin'
            thread = threading.Thread(target=server.handle_request, daemon=True)
            thread.start()
            daemon.register('session', ('generation', 'token', Path(td) / 'exports',
                                        [{'id': 'global', 'kind': 'global'}, {'id': 'abc123abc123', 'kind': 'project'}]),
                            headers={'X-Rubik-URL': 'encoded-url'})
            thread.join(2)
            self.assertEqual(seen['body']['read_scopes'], [
                {'id': 'global', 'kind': 'global'}, {'id': 'abc123abc123', 'kind': 'project'}])
            self.assertEqual(seen['headers']['x-rubik-url'], 'encoded-url')
            self.assertNotIn('headers', daemon.active_tokens['session'])

    def test_invalid_scope_pair_is_rejected_before_registration(self):
        for key, kind in [('abc', 'project'), ('global', 'project'), ('a' * 16, 'global')]:
            with self.assertRaises(ValueError):
                SharedDataDaemon._scopes([dict(id=key, kind=kind)])

    def test_request_preserves_structured_409(self):
        class Handler(BaseHTTPRequestHandler):
            def do_DELETE(self):
                self.send_response(409)
                self.send_header('Content-Type', 'application/json')
                body = b'{"error":"source_in_use","active_asks":1}'
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        with HTTPServer(('127.0.0.1', 0), Handler) as server, tempfile.TemporaryDirectory() as td:
            daemon = SharedDataDaemon(Path(td) / 'shared')
            self.addCleanup(daemon.close)
            daemon.port = server.server_port
            daemon.admin = 'admin'
            thread = threading.Thread(target=server.handle_request, daemon=True)
            thread.start()
            with self.assertRaises(DatabaseRequestError) as error:
                daemon.request('DELETE', '/admin/scopes/global/sources/s1')
            thread.join(2)
            self.assertEqual(error.exception.status, 409)
            self.assertEqual(error.exception.payload['error'], 'source_in_use')


if __name__ == '__main__':
    unittest.main()
