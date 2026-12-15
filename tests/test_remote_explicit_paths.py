"""Internal executor entries for explicit server paths outside the project."""
from __future__ import annotations

import base64
import os
import stat
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import workspace_executor
from app.widget_host import WORKSPACE_OPERATIONS
from app.workspace_executor import WorkspaceExecutor

LINUX = {'environment': 'dev-linux', 'host': 'dev-host', 'platform': 'linux', 'remotePath': '/home/umeko-dev/app'}
WINDOWS = {'environment': 'dev-win', 'host': 'win-host', 'platform': 'windows', 'remotePath': 'C:\\work\\app'}


class _Server:
    """Fake RemoteServiceClient serving readFile with offset/maxBytes like remote-environments.mjs."""

    def __init__(self, files, home='/home/umeko-dev'):
        self.files = files
        self.home = home
        self.calls = []

    def call(self, method, params=None, *, timeout=120.0):
        params = dict(params or {})
        self.calls.append(params)
        if params.get('op') == 'home':
            return {'ok': True, 'home': self.home}
        if params.get('op') == 'stat':
            data = self.files.get(params['path'])
            return {'ok': True, 'exists': data is not None, 'path': params['path'],
                    **({'isFile': True, 'size': len(data)} if data is not None else {})}
        if params.get('op') == 'readFile':
            data = self.files.get(params['path'])
            if data is None:
                return {'ok': False, 'error': 'No such file'}
            offset = int(params.get('offset') or 0)
            piece = data[offset:offset + int(params['maxBytes'])]
            return {'ok': True, 'dataBase64': base64.b64encode(piece).decode(), 'size': len(data),
                    'truncated': offset + len(piece) < len(data)}
        return {'ok': False, 'error': 'unexpected'}


class ExplicitPathTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        for path in Path(self.tmp.name).rglob('*'):
            if path.is_file():
                os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        self.tmp.cleanup()

    def executor(self, server):
        controller = SimpleNamespace(_remote_service=server, store=SimpleNamespace(directory=Path(self.tmp.name)))
        return WorkspaceExecutor(controller)

    def test_not_reachable_from_plugin_requests(self):
        for name in ('preview_server_file', 'download_server_file', 'attachments_dir', 'remote_home'):
            self.assertNotIn('workspace.' + name, WORKSPACE_OPERATIONS)
        self.assertTrue(all(not op.endswith(('ServerFile', 'attachmentsDir')) for op in WORKSPACE_OPERATIONS))

    def test_plugin_preview_still_refuses_outside_paths(self):
        server = _Server({'/etc/hosts': b'x'})
        result = None
        with self.assertRaises(ValueError):
            result = self.executor(server).execute({'remoteWorkspace': LINUX, 'workspace': 'unused'}, 'workspace.previewFile', {'path': '/etc/hosts'})
        self.assertIsNone(result)

    def test_preview_outside_project_with_display_and_source(self):
        server = _Server({'/home/umeko-dev/.local/share/umeko/attachments/s1/图 1.png': b'PNG'})
        result = self.executor(server).preview_server_file(LINUX, '/home/umeko-dev/.local/share/umeko/attachments/s1/图 1.png')
        self.assertTrue(result['ok'])
        self.assertEqual(Path(result['localPath']).read_bytes(), b'PNG')
        self.assertIn('remote-previews', result['localPath'])
        self.assertEqual(result['display'], 'dev-host:/home/umeko-dev/.local/share/umeko/attachments/s1/图 1.png')
        self.assertEqual((result['source'], result['environment'], result['serverPath']),
                         ('remote', 'dev-linux', '/home/umeko-dev/.local/share/umeko/attachments/s1/图 1.png'))
        self.assertFalse(result['truncated'])

    def test_preview_reports_truncation(self):
        server = _Server({'/var/log/big.log': b'a' * 100})
        result = self.executor(server).preview_server_file(LINUX, '/var/log/big.log', max_bytes=10)
        self.assertTrue(result['truncated'])
        self.assertEqual(result['size'], 100)
        self.assertEqual(len(Path(result['localPath']).read_bytes()), 10)

    def test_windows_server_path_is_used_as_server_path(self):
        server = _Server({'C:\\Users\\dev\\notes.txt': b'server copy'})
        result = self.executor(server).preview_server_file(WINDOWS, 'C:\\Users\\dev\\notes.txt')
        self.assertTrue(result['ok'])
        self.assertEqual(server.calls[-1]['path'], 'C:\\Users\\dev\\notes.txt')
        self.assertEqual(Path(result['localPath']).read_bytes(), b'server copy')

    def test_root_is_rejected(self):
        self.assertFalse(self.executor(_Server({})).preview_server_file(LINUX, '/')['ok'])
        self.assertFalse(self.executor(_Server({})).preview_server_file(WINDOWS, 'C:\\')['ok'])

    def test_download_whole_file_in_chunks_read_only(self):
        data = bytes(range(256)) * 50
        server = _Server({'/srv/report.docx': data})
        executor = self.executor(server)
        with unittest.mock.patch.object(workspace_executor, 'DOWNLOAD_CHUNK_BYTES', 4096):
            result = executor.download_server_file(LINUX, '/srv/report.docx')
            self.assertTrue(result['ok'], result)
            local = Path(result['localPath'])
            self.assertEqual(local.read_bytes(), data)
            self.assertFalse(os.access(local, os.W_OK))
            self.assertEqual([call.get('offset') for call in server.calls if call.get('op') == 'readFile'], [0, 4096, 8192, 12288])
            # A newer copy replaces the read-only one.
            server.files['/srv/report.docx'] = b'v2'
            again = executor.download_server_file(LINUX, '/srv/report.docx')
            self.assertEqual(Path(again['localPath']).read_bytes(), b'v2')
            # A preview of the same file never overwrites the whole copy.
            preview = executor.preview_server_file(LINUX, '/srv/report.docx')
            self.assertNotEqual(Path(preview['localPath']), Path(again['localPath']))
            self.assertEqual(Path(again['localPath']).parent.parent.name, 'open')

    def test_download_refuses_files_over_limit(self):
        server = _Server({'/srv/huge.bin': b'x' * 100})
        result = self.executor(server).download_server_file(LINUX, '/srv/huge.bin', max_total=50)
        self.assertFalse(result['ok'])
        self.assertTrue(result['tooLarge'])
        self.assertEqual((result['size'], result['limit']), (100, 50))
        self.assertNotIn('readFile', [call.get('op') for call in server.calls])

    def test_attachments_dir_and_home_cache(self):
        server = _Server({}, home='/home/umeko-dev/')
        executor = self.executor(server)
        self.assertEqual(executor.attachments_dir(LINUX, 'abc123'), '/home/umeko-dev/.local/share/umeko/attachments/abc123')
        self.assertEqual(executor.attachments_dir(LINUX, 'def456'), '/home/umeko-dev/.local/share/umeko/attachments/def456')
        self.assertEqual(sum(1 for call in server.calls if call.get('op') == 'home'), 1)
        win = _Server({}, home='C:\\Users\\dev')
        self.assertEqual(self.executor(win).attachments_dir(WINDOWS, 'abc123'), 'C:\\Users\\dev\\.local\\share\\umeko\\attachments\\abc123')
        with self.assertRaises(ValueError):
            executor.attachments_dir(LINUX, '../x')



if __name__ == '__main__':
    unittest.main()
