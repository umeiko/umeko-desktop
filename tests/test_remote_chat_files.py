"""Tool cards and chat cards of remote sessions use the server file."""
from __future__ import annotations

import base64
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from app import remote_chat_files, transcripts
from app.chatbox import media_view
from app.remote_chat_files import RemoteChatFiles
from app.workspace_executor import WorkspaceExecutor

LINUX = {'environment': 'dev-linux', 'host': 'dev-host', 'platform': 'linux', 'remotePath': '/home/umeko-dev/app'}
WINDOWS = {'environment': 'dev-win', 'host': 'win-host', 'platform': 'windows', 'remotePath': 'C:\\work\\app'}


class _Server:
    def __init__(self, files, dirs=(), home='/home/umeko-dev'):
        self.files, self.dirs, self.home, self.calls = files, set(dirs), home, []

    def call(self, method, params=None, *, timeout=120.0):
        params = dict(params or {})
        self.calls.append(params)
        self.timeouts = [*getattr(self, 'timeouts', []), timeout]
        op, path = params.get('op'), params.get('path')
        if op == 'home':
            return {'ok': True, 'home': self.home}
        if op == 'stat':
            if path in self.dirs:
                return {'ok': True, 'exists': True, 'path': path, 'isDirectory': True, 'isFile': False}
            if path in self.files:
                return {'ok': True, 'exists': True, 'path': path, 'isDirectory': False, 'isFile': True, 'size': len(self.files[path])}
            return {'ok': True, 'exists': False, 'path': path}
        if op == 'readFile':
            data = self.files[path]
            offset = int(params.get('offset') or 0)
            piece = data[offset:offset + int(params['maxBytes'])]
            return {'ok': True, 'dataBase64': base64.b64encode(piece).decode(), 'size': len(data), 'truncated': offset + len(piece) < len(data)}
        return {'ok': False, 'error': 'unexpected ' + str(op)}


class _Parent(__import__('PySide6.QtCore', fromlist=['QObject']).QObject):
    """QObject parent that forwards controller attributes for the constructor."""

    def __init__(self, controller):
        super().__init__()
        self._controller = controller

    def __getattr__(self, name):
        return getattr(self.__dict__.get('_controller'), name)


class _Signal:
    def __init__(self):
        self.items = []

    def emit(self, *args):
        self.items.append(args[0] if len(args) == 1 else args)


class ToolViewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mirror = str(Path(self.tmp.name) / 'remote-workspaces' / 'dev-linux' / 'app-1a2b3c4d')
        self.win_mirror = str(Path(self.tmp.name) / 'remote-workspaces' / 'dev-win' / 'app-9f8e7d6c')
        Path(self.mirror).mkdir(parents=True)
        Path(self.win_mirror).mkdir(parents=True)
        remotes = {self.mirror: {**LINUX, 'home': '/home/umeko-dev'}, self.win_mirror: WINDOWS}
        transcripts.set_remote_lookup(lambda cwd: remotes.get(cwd))
        self.addCleanup(transcripts.set_remote_lookup, None)
        self.addCleanup(self.tmp.cleanup)

    def test_desktop_tool_paths_never_resolve_to_the_remote_mirror(self):
        path = str(Path(self.mirror).parent / 'desktop.txt')
        for raw, expected in ((path, path), ('desktop.txt', '')):
            row = transcripts.tool_view('1', 'local_files', {'action':'read', 'path':raw}, self.mirror)
            self.assertEqual(row['source'], 'local')
            self.assertEqual(row['path'], expected)
            self.assertNotIn('serverPath', row)

    def test_linux_tool_paths_become_server_paths(self):
        relative = transcripts.tool_view('1', 'read', {'path': 'src/中文 目录/main.py'}, self.mirror)
        self.assertEqual(relative['path'], '/home/umeko-dev/app/src/中文 目录/main.py')
        self.assertEqual(relative['display'], 'dev-host:/home/umeko-dev/app/src/中文 目录/main.py')
        self.assertEqual((relative['source'], relative['environment'], relative['serverPath']),
                         ('remote', 'dev-linux', '/home/umeko-dev/app/src/中文 目录/main.py'))
        outside = transcripts.tool_view('2', 'read', {'path': '/etc/hosts'}, self.mirror)
        self.assertEqual(outside['path'], '/etc/hosts')
        home = transcripts.tool_view('3', 'read', {'path': '~/notes.txt'}, self.mirror)
        self.assertEqual(home['path'], '/home/umeko-dev/notes.txt')
        mirror = transcripts.tool_view('4', 'ls', {'path': self.mirror}, self.mirror)
        self.assertEqual(mirror['path'], '/home/umeko-dev/app')
        self.assertEqual(mirror['display'].split('/')[-1], 'app')  # summary shows the server folder name

    def test_windows_server_path_is_not_resolved_locally(self):
        row = transcripts.tool_view('1', 'read', {'file_path': 'C:\\work\\app\\README.md'}, self.win_mirror)
        self.assertEqual(row['path'], 'C:\\work\\app\\README.md')
        self.assertEqual(row['source'], 'remote')
        mirrored = transcripts.tool_view('2', 'read', {'path': self.win_mirror + '\\src\\a.py'}, self.win_mirror)
        self.assertEqual(mirrored['path'], 'C:\\work\\app\\src\\a.py')

    def test_local_sessions_unchanged(self):
        local = Path(self.tmp.name) / 'local'
        local.mkdir()
        row = transcripts.tool_view('1', 'read', {'path': 'a.py'}, str(local))
        self.assertEqual(row['path'], str((local / 'a.py').resolve()))
        self.assertNotIn('source', row)

    def test_history_replay_uses_session_header_cwd(self):
        session = Path(self.tmp.name) / 's.jsonl'
        session.write_text('\n'.join([
            '{"type":"session","id":"s","cwd":' + __import__('json').dumps(self.mirror) + '}',
            '{"type":"message","id":"a","parentId":null,"message":{"role":"assistant","content":[{"type":"toolCall","id":"t1","name":"read","arguments":{"path":"README.md"}}]}}',
        ]), encoding='utf-8')
        messages, _ = transcripts.preview(session)
        tools = [tool for message in messages for tool in message.get('tools', [])]
        self.assertEqual(tools[0]['path'], '/home/umeko-dev/app/README.md')
        self.assertEqual(tools[0]['display'], 'dev-host:/home/umeko-dev/app/README.md')

    def test_index_written_by_schema_11_is_rebuilt_with_server_paths(self):
        # Upstream f0b2ef02 already moved the index to schema 11 without these
        # fields; an index stamped 11 must be rebuilt so old remote chats show
        # server paths after the update.
        import json
        from app.transcript_index import TranscriptRepository, connect
        session = Path(self.tmp.name) / 'old.jsonl'
        session.write_text('\n'.join([
            json.dumps({'type': 'session', 'id': 'old', 'cwd': self.mirror}),
            '{"type":"message","id":"u","parentId":null,"message":{"role":"user","content":"look"}}',
            '{"type":"message","id":"a","parentId":"u","message":{"role":"assistant","content":[{"type":"toolCall","id":"t1","name":"read","arguments":{"path":"README.md"}}]}}',
        ]) + '\n', encoding='utf-8')
        repo = TranscriptRepository(Path(self.tmp.name) / 'index')
        transcripts.set_remote_lookup(None)  # the version before: rows without server fields
        old = repo.open(session)
        old_text = json.dumps([old.row(i) for i in range(old.count)], ensure_ascii=False)
        self.assertNotIn('/home/umeko-dev/app/README.md', old_text)
        with connect(old.database) as db:
            db.execute("UPDATE meta SET value='11' WHERE key='schema'")
        transcripts.set_remote_lookup(lambda cwd: {**LINUX, 'home': '/home/umeko-dev'} if cwd == self.mirror else None)
        self.assertFalse(TranscriptRepository(Path(self.tmp.name) / 'index').current(session))
        rebuilt = TranscriptRepository(Path(self.tmp.name) / 'index').open(session)
        text = json.dumps([rebuilt.row(i) for i in range(rebuilt.count)], ensure_ascii=False)
        self.assertIn('"serverPath": "/home/umeko-dev/app/README.md"', text)
        self.assertIn('dev-host:/home/umeko-dev/app/README.md', text)

    def test_media_view_keeps_source_fields(self):
        cache = Path(self.tmp.name) / 'cache' / 'logo.png'
        cache.parent.mkdir(parents=True)
        cache.write_bytes(b'x')
        rows = media_view([{'path': str(cache), 'kind': 'file', 'source': 'remote', 'environment': 'dev-linux', 'host': 'dev-host',
                            'platform': 'linux', 'serverPath': '/home/umeko-dev/app/assets/logo.png'}])
        self.assertEqual(rows[0]['serverPath'], '/home/umeko-dev/app/assets/logo.png')
        self.assertEqual(rows[0]['display'], 'dev-host:/home/umeko-dev/app/assets/logo.png')
        self.assertNotIn('serverPath', media_view([{'path': str(cache), 'kind': 'file'}])[0])


class RemoteChatFilesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._cleanup)
        self.mirror = str(Path(self.tmp.name) / 'mirror')
        Path(self.mirror).mkdir()
        self.remote = dict(LINUX)
        self.server = _Server({'/home/umeko-dev/app/src/main.py': b'print("server")\n', '/var/log/app.log': b'127.0.0.1 x\n',
                               '/home/umeko-dev/app/doc.docx': b'PK..'}, dirs={'/home/umeko-dev/app/src'})
        self.toasts, self.reveals, self.copied = _Signal(), [], []
        self.view = SimpleNamespace(key='s1', workspace=self.mirror, busy=False, phase='idle', attachments=[])
        self.controller = SimpleNamespace(
            _view=self.view, _closing=False, toast=self.toasts, attachmentsChanged=_Signal(),
            store=SimpleNamespace(directory=Path(self.tmp.name) / 'data'), _remote_service=self.server,
            _remote_project_for_workspace=lambda ws: self.remote if ws == self.mirror else None,
            _desktop_plugins=SimpleNamespace(revealServerPath=self.reveals.append),
            copy=self.copied.append,
        )
        self.controller._workspace_executor = WorkspaceExecutor(self.controller)
        # The constructor needs a QObject parent; this one forwards to the fake controller.
        self.parent_object = _Parent(self.controller)
        self.files = RemoteChatFiles(self.parent_object)
        self.files.c = self.controller
        self.opened = []
        self.files.opened.connect(lambda rid, info: self.opened.append((rid, info)))

    def _cleanup(self):
        transcripts.set_remote_lookup(None)
        for path in Path(self.tmp.name).rglob('*'):
            if path.is_file():
                os.chmod(path, 0o666)
        self.tmp.cleanup()

    def settle(self, until=lambda: False, ms=2000):
        loop = QEventLoop()
        timer = QTimer(); timer.setSingleShot(True); timer.timeout.connect(loop.quit); timer.start(ms)
        poll = QTimer(); poll.timeout.connect(lambda: loop.quit() if until() else None); poll.start(5)
        loop.exec(); poll.stop(); timer.stop()

    def tool_item(self, path):
        return {'kind': 'file', 'path': path, 'source': 'remote', 'environment': 'dev-linux', 'host': 'dev-host',
                'platform': 'linux', 'serverPath': path}

    def test_describe(self):
        info = self.files.describe_item(self.tool_item('/home/umeko-dev/app/src/main.py'))
        self.assertEqual(info['display'], 'dev-host:/home/umeko-dev/app/src/main.py')
        self.assertEqual(info['copyPath'], '/home/umeko-dev/app/src/main.py')
        old_row = self.files.describe_item({'kind': 'file', 'path': 'C:\\x\\mirror\\README.md', 'toolPath': True, 'rawPath': 'README.md'})
        self.assertEqual(old_row['serverPath'], '/home/umeko-dev/app/README.md')
        self.assertEqual(self.files.describe_item({'kind': 'file', 'path': 'C:\\a.png'}), {})
        self.assertEqual(self.files.describe_item({'kind': 'file', 'path': 'x', 'source': 'local'}), {})
        self.view.workspace = str(Path(self.tmp.name))  # a local session
        self.assertEqual(self.files.describe_item({'kind': 'file', 'path': 'a.py', 'toolPath': True, 'rawPath': 'a.py'}), {})

    def test_windows_copy_path_uses_backslashes(self):
        info = self.files.describe_item({'kind': 'file', 'path': 'C:/work/app/src/a.py', 'source': 'remote', 'environment': 'dev-win',
                                         'host': 'win-host', 'platform': 'windows', 'serverPath': 'C:/work/app/src/a.py'})
        self.assertEqual(info['copyPath'], 'C:\\work\\app\\src\\a.py')
        self.files.copyPath({'kind': 'file', 'source': 'remote', 'environment': 'dev-win', 'host': 'win-host',
                             'platform': 'windows', 'serverPath': 'C:\\work\\app\\src\\a.py'})
        self.assertEqual(self.copied, ['C:\\work\\app\\src\\a.py'])

    def test_preview_outside_project_opens_server_copy(self):
        request = self.files.open(self.tool_item('/var/log/app.log'), 'preview')
        self.assertTrue(self.files.loading)
        self.settle(lambda: self.opened)
        rid, info = self.opened[0]
        self.assertEqual(rid, request)
        self.assertEqual(info['kind'], 'text')
        self.assertEqual(Path(info['path']).read_bytes(), b'127.0.0.1 x\n')
        self.assertEqual(info['display'], 'dev-host:/var/log/app.log')
        self.assertFalse(info['truncated'])
        self.assertFalse(self.files.loading)

    def test_video_preview_fetches_a_complete_server_copy(self):
        target = '/home/umeko-dev/app/早报 #1.MP4'
        data = b'video body' * 3000
        self.server.files[target] = data
        with mock.patch.object(WorkspaceExecutor, 'preview_server_file', side_effect=AssertionError('partial read')):
            request = self.files.open(self.tool_item(target), 'preview')
            self.settle(lambda: self.opened)
        rid, item = self.opened[0]
        self.assertEqual(rid, request)
        self.assertEqual(item['kind'], 'video')
        self.assertEqual(item['serverPath'], target)
        self.assertEqual(Path(item['path']).read_bytes(), data)
        self.assertEqual(item['serverBytes'], len(data))
        self.assertFalse(item['truncated'])
        self.assertTrue(self.files.useCopy(item))
        self.assertFalse(self.files.useCopy({**item, 'serverBytes': len(data) + 1}))
        self.assertFalse(self.files.useCopy({**item, 'truncated': True}))

    def test_preview_uses_shared_limit_and_timeout(self):
        from app import workspace_executor
        big_log = b'line\n' * 200000  # about 1 MiB, more than the text pane reads
        self.server.files['/var/log/big.log'] = big_log
        self.files.open(self.tool_item('/var/log/big.log'), 'preview')
        self.settle(lambda: self.opened)
        read = [(call, timeout) for call, timeout in zip(self.server.calls, self.server.timeouts) if call.get('op') == 'readFile']
        limit = workspace_executor.preview_limit('big.log')
        self.assertEqual([(call['maxBytes'], timeout) for call, timeout in read],
                         [(limit, workspace_executor.transfer_timeout(limit))])
        self.assertTrue(self.opened[0][1]['truncated'])
        self.assertEqual(len(Path(self.opened[0][1]['path']).read_bytes()), limit)

    def test_draft_preview_never_launches_an_unsupported_file(self):
        with mock.patch.object(WorkspaceExecutor, 'download_server_file') as download:
            self.files.open(self.tool_item('/home/umeko-dev/app/doc.docx'), 'draft')
            self.settle(lambda: '暂不支持预览此附件' in self.toasts.items)
            self.assertIn('暂不支持预览此附件', self.toasts.items)
            download.assert_not_called()
        self.files.open(self.tool_item('/var/log/app.log'), 'draft')
        self.settle(lambda: self.opened)
        self.assertEqual(self.opened[0][1]['serverPath'], '/var/log/app.log')

    def test_too_large_notice_uses_mib(self):
        self.server.files['/home/umeko-dev/app/huge.iso'] = b'x'
        with mock.patch.object(WorkspaceExecutor, 'download_server_file',
                               return_value={'ok': False, 'tooLarge': True, 'error': 'too large'}):
            self.files.open(self.tool_item('/home/umeko-dev/app/huge.iso'), 'preview')
            self.settle(lambda: any('512' in text for text in self.toasts.items))
        self.assertIn('文件超过 512 MiB，无法完整下载', self.toasts.items)

    def test_answer_for_other_session_is_dropped(self):
        self.files.open(self.tool_item('/home/umeko-dev/app/src/main.py'), 'preview')
        self.view.key = 's2'
        self.settle(lambda: False, ms=300)
        self.assertEqual(self.opened, [])

    def test_missing_folder_and_external(self):
        self.files.open(self.tool_item('/home/umeko-dev/app/gone.py'), 'preview')
        self.settle(lambda: '服务器上没有这个文件' in self.toasts.items)
        self.assertIn('服务器上没有这个文件', self.toasts.items)
        self.files.open(self.tool_item('/home/umeko-dev/app/src'), 'preview')
        self.settle(lambda: self.reveals)
        self.assertEqual(self.reveals, ['/home/umeko-dev/app/src'])
        with mock.patch.object(remote_chat_files.QDesktopServices, 'openUrl', return_value=True) as opener:
            self.files.open(self.tool_item('/home/umeko-dev/app/doc.docx'), 'preview')
            self.settle(lambda: opener.called)
            local = Path(opener.call_args.args[0].toLocalFile())
            self.assertEqual(local.read_bytes(), b'PK..')
            self.assertFalse(os.access(local, os.W_OK))
        self.assertIn(remote_chat_files.COPY_NOTICE, self.toasts.items)

    def test_windows_remote_opens_server_file_not_same_named_local_file(self):
        local = Path(self.tmp.name) / 'work' / 'app' / 'README.md'
        local.parent.mkdir(parents=True)
        local.write_text('LOCAL', encoding='utf-8')
        # The server path must be a Windows path. On a Windows desktop it is the
        # very path of the local decoy file; elsewhere a POSIX temp path is not a
        # Windows server path, so use a drive path the decoy cannot be.
        server_path = str(local) if os.name == 'nt' else 'C:\\work\\app\\README.md'
        self.remote = dict(WINDOWS)
        self.server.files[server_path] = b'SERVER'
        item = {'kind': 'file', 'path': server_path, 'source': 'remote', 'environment': 'dev-win', 'host': 'win-host',
                'platform': 'windows', 'serverPath': server_path}
        self.files.open(item, 'preview')
        self.settle(lambda: self.opened)
        self.assertTrue(self.opened, self.toasts.items)
        info = self.opened[0][1]
        self.assertEqual(Path(info['path']).read_bytes(), b'SERVER')
        self.assertNotEqual(Path(info['path']), local)
        self.assertEqual(local.read_text(encoding='utf-8'), 'LOCAL')
        self.assertEqual({call['path'] for call in self.server.calls if call.get('op') in ('stat', 'readFile')}, {server_path})
        self.assertEqual(info['display'], 'win-host:' + server_path)

    def test_executor_registers_transcript_lookup(self):
        transcripts.set_remote_lookup(None)
        WorkspaceExecutor(self.controller)
        row = transcripts.tool_view('1', 'read', {'path': 'src/main.py'}, self.mirror)
        self.assertEqual((row['path'], row['source']), ('/home/umeko-dev/app/src/main.py', 'remote'))

    def test_controller_creates_remote_files_on_first_use(self):
        from app.controller import Controller
        owner = _Parent(self.controller)
        first = Controller._remote_chat_files(owner)
        self.assertIsInstance(first, RemoteChatFiles)
        self.assertIs(Controller._remote_chat_files(owner), first)
        self.assertIs(first.parent(), owner)

    def test_attach_and_reveal_use_server_path(self):
        self.assertTrue(self.files.attach(self.tool_item('/home/umeko-dev/app/src/main.py')))
        self.assertTrue(self.files.attach(self.tool_item('/home/umeko-dev/app/src/main.py')))
        self.assertEqual(len(self.view.attachments), 1)
        row = self.view.attachments[0]
        self.assertEqual((row['path'], row['kind'], row['source'], row['environment']),
                         ('/home/umeko-dev/app/src/main.py', 'file', 'remote', 'dev-linux'))
        self.assertEqual(self.server.calls, [])  # attaching downloads nothing
        self.files.reveal(self.tool_item('/home/umeko-dev/app/src/main.py'))
        self.assertEqual(self.reveals, ['/home/umeko-dev/app/src/main.py'])
        self.assertFalse(self.files.attach({'kind': 'file', 'path': 'C:\\local.txt'}))


    def delivered(self, name, data, server_bytes=True):
        """A delivered item as chatbox.mjs writes it: the cache copy plus the server identity."""
        server = '/home/umeko-dev/app/docs/' + name
        copy = self.controller.store.directory / 'cache' / 'remote-previews' / '0123456789abcdef' / name
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(data)
        item = {'path': str(copy), 'kind': 'markdown', 'title': name, 'bytes': len(data), 'source': 'remote',
                'environment': 'dev-linux', 'host': 'dev-host', 'platform': 'linux', 'serverPath': server,
                'display': 'dev-host:' + server}
        if server_bytes:
            item['serverBytes'] = len(data)
        return copy, item

    def test_delivered_copy_is_registered_with_server_identity(self):
        from app import remote_previews
        copy, item = self.delivered('设计 说明.md', b'# doc')
        self.assertTrue(self.files.remember_copy(item))
        info = remote_previews.lookup(copy)
        self.assertEqual((info['display'], info['serverPath'], info['truncated']),
                         ('dev-host:/home/umeko-dev/app/docs/设计 说明.md', '/home/umeko-dev/app/docs/设计 说明.md', False))
        self.assertEqual(info['remote']['environment'], 'dev-linux')
        # Only copies inside the preview cache, never a local file that only claims to be remote.
        outside = Path(self.tmp.name) / 'elsewhere.md'
        outside.write_bytes(b'x')
        self.assertFalse(self.files.remember_copy({**item, 'path': str(outside)}))
        self.assertIsNone(remote_previews.lookup(outside))
        self.assertFalse(self.files.remember_copy({**item, 'source': 'local'}))

    def test_use_copy_needs_server_bytes_and_an_existing_copy(self):
        copy, item = self.delivered('a.md', b'# a')
        self.assertTrue(self.files.useCopy(item))
        _, old_row = self.delivered('b.md', b'# b', server_bytes=False)  # written before serverBytes existed
        self.assertFalse(self.files.useCopy(old_row))
        copy.unlink()  # cleaned up from the cache since
        self.assertFalse(self.files.useCopy(item))
        self.assertEqual(self.server.calls, [])

    def test_use_copy_keeps_a_cut_preview_entry(self):
        from app import remote_previews
        copy, item = self.delivered('big.md', b'# start')
        remote_previews.remember(copy, LINUX, item['serverPath'], display=item['display'], truncated=True, size=10_000_000)
        self.assertTrue(self.files.useCopy({**item, 'serverBytes': 10_000_000}))
        self.assertTrue(remote_previews.lookup(copy)['truncated'])

    def test_media_rows_keep_server_bytes(self):
        copy, item = self.delivered('pic.png', b'png bytes')
        row = media_view([{**item, 'kind': 'image'}])[0]
        self.assertEqual(row['serverBytes'], len(b'png bytes'))
        _, legacy = self.delivered('old.png', b'png', server_bytes=False)
        self.assertNotIn('serverBytes', media_view([{**legacy, 'kind': 'image'}])[0])


if __name__ == '__main__':
    unittest.main()
