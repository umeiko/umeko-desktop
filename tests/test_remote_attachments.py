"""Chat attachments, opening server files and preview titles in remote projects.

The server is a fake remote service; uploads, writes and downloads are recorded.
"""
from __future__ import annotations

import os
import stat
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')

from PySide6.QtCore import QObject, Signal  # noqa: E402
from unittest.mock import Mock, patch  # noqa: E402

from app import remote_attachments, remote_open, remote_previews  # noqa: E402
from app.desktop_plugins import DesktopPlugins  # noqa: E402
from app.workspace_executor import MAX_DOWNLOAD_BYTES, WorkspaceExecutor, preview_limit  # noqa: E402

LINUX = {'environment': 'dev-linux', 'host': 'dev-linux', 'platform': 'linux', 'remotePath': '/home/umeko-dev/proj'}
WINDOWS = {'environment': 'dev-win', 'host': 'dev-win', 'platform': 'windows', 'remotePath': 'D:\\work\\proj'}
HOMES = {'dev-linux': '/home/umeko-dev', 'dev-win': 'D:\\home\\pc'}


class FakeService:
    def __init__(self):
        self.calls = []
        self.fail = {}
        self.gate = threading.Event()
        self.gate.set()
        self.files = {}
        self.stat_size = True  # False: the server's stat gives no size

    def call(self, method, params, timeout=60.0):
        self.calls.append(dict(params, timeout=timeout))
        op = params['op']
        if op == 'home':
            return {'ok': True, 'home': HOMES[params['name']]}
        self.gate.wait(5)
        if op in self.fail:
            return {'ok': False, 'error': self.fail[op]}
        if op == 'stat':  # the shared base stats a file before downloading it whole
            data = self.files.get(params['path'])
            if data is None:
                return {'ok': True, 'exists': False, 'path': params['path']}
            return {'ok': True, 'exists': True, 'isFile': True, 'path': params['path'],
                    **({'size': len(data)} if self.stat_size else {})}
        if op == 'upload':
            self.files[params['path']] = params['verifiedData']
            return {'ok': True, 'path': params['path'], 'bytes': len(self.files[params['path']])}
        if op == 'writeFile':
            self.files[params['path']] = params['content'].encode('utf-8')
            return {'ok': True, 'path': params['path']}
        if op == 'remove':
            self.files.pop(params['path'], None)
            return {'ok': True}
        if op == 'readFile':
            data = self.files.get(params['path'], b'')
            offset = int(params.get('offset', 0))
            piece = data[offset:offset + int(params['maxBytes'])]
            import base64
            return {'ok': True, 'dataBase64': base64.b64encode(piece).decode(), 'size': len(data),
                    'truncated': offset + len(piece) < len(data)}
        return {'ok': False, 'error': 'unexpected ' + op}


class FakeController(QObject):
    toast = Signal(str)
    attachmentsChanged = Signal()
    widgetDocumentRequested = Signal(str, str, str, str)

    def __init__(self, directory, remote):
        super().__init__()
        self.store = SimpleNamespace(directory=Path(directory))
        self.remote = remote
        self._remote_service = FakeService()
        self._workspace_executor = WorkspaceExecutor(self)
        self._view = self.record()
        self.toasts, self.changes = [], 0
        self.toast.connect(self.toasts.append)
        self.attachmentsChanged.connect(self._changed)

    def _changed(self):
        self.changes += 1

    def record(self, key='key-1'):
        return SimpleNamespace(key=key, id='', workspace=str(self.store.directory / 'mirror'), attachments=[], busy=False, phase='idle')

    def _remote_project_for_workspace(self, workspace):
        return dict(self.remote) if self.remote and workspace else None


def wait_until(app, condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_preview_channel import qt_application
        cls.app = qt_application()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)

    def controller(self, remote=LINUX):
        controller = FakeController(self.folder, remote)
        self.addCleanup(lambda: getattr(controller, '_remote_attachment_service', None) and controller._remote_attachment_service.close())
        return controller

    def local_file(self, name, data=b'hello'):
        path = self.folder / 'local' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def add(self, controller, record, *paths, kind='file'):
        for path in paths:
            record.attachments.append({'id': 'id-' + Path(path).name, 'name': Path(path).name, 'path': str(path),
                                       'kind': kind, 'localFile': True})
        service = remote_attachments.service(controller)
        service.stage(record, lambda: record.attachments, lambda: record is controller._view and controller.attachmentsChanged.emit())
        return service


class _DraftCache:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get(self, scope):
        return dict(self.values.get(scope, {}))

    def update(self, scope, **fields):
        self.values.setdefault(scope, {}).update(fields)

    def flush(self):
        return None


class _PaneController(FakeController):
    viewChanged = Signal()
    changed = Signal()

    def __init__(self, directory, remote, draft_values):
        super().__init__(directory, remote)
        self._view.file = str(Path(directory) / 'session.jsonl')
        Path(self._view.file).write_text('{}\n')
        self._view.global_agent = False
        self._view.history_only = False
        self._view.action = ''
        self._view.process = object()
        self._view.ready = True
        self._view.busy = False
        self._view.subagents = {'child': {'id': 'child', 'status': 'running'}}
        self._pool = SimpleNamespace(records={self._view.key: self._view}, trim=Mock())
        self._draft_cache = _DraftCache(draft_values)
        self._draft_scope = lambda record, kind='main', child=None: (
            f'{kind}:{record.key}' + (f':{child}' if child else ''))
        self.store.data = {}
        self.store.save = Mock()
        self.language = 'en'
        self._chat_visible = True
        self._closing = False
        self._write_pi = Mock()
        self._command_pi = Mock(return_value=True)
        self.characterNames = ['Assistant']
        self.remoteEnvironments = []

    def copy(self, text):
        return None


def verified_metadata(path):
    import hashlib
    stat = path.stat()
    return dict(size=stat.st_size, mtimeNs=str(stat.st_mtime_ns),
                sha256=hashlib.sha256(path.read_bytes()).hexdigest())


class LocalFileUploadTests(Base):
    def test_remote_dispatch_requires_matching_environment_and_path_type(self):
        from app.draft_attachments import remote_dispatch_ready

        controller = self.controller()
        ref = dict(id='file', kind='file', source='remote', environment=LINUX['environment'],
                   path='/srv/note.txt', platform='linux')
        self.assertTrue(remote_dispatch_ready(controller, controller._view, [ref]))
        for bad in (dict(ref, environment='other'), dict(ref, platform='windows', path=r'C:\tmp\note.txt'),
                    dict(ref, path=r'C:\tmp\note.txt'), dict(ref, source='local')):
            self.assertFalse(remote_dispatch_ready(controller, controller._view, [bad]))

    def test_remote_panes_block_conflicting_local_reference(self):
        from app.side_chat import SideChat
        from app.subagents import Subagents

        controller = _PaneController(self.folder, LINUX, {})
        record = controller._view
        side = SideChat(controller)
        child = Subagents(controller)
        self.addCleanup(child.close)
        child.owner, child.selected_id = record, 'child'
        bad = dict(id='file', kind='file', name='local.txt', path=r'C:\tmp\local.txt',
                   source='remote', localFile=True, environment=LINUX['environment'], platform='linux')
        side._state(record).attachments = [dict(bad)]
        child._attachments[record.key, 'child'] = [dict(bad)]
        with self.subTest('side'):
            self.assertFalse(side._ask(record, 'question', send_attachments=True))
        with self.subTest('child'):
            self.assertFalse(child._send('question'))
        controller._write_pi.assert_not_called()

    def test_changed_remote_retry_panes(self):
        from app.draft_attachments import capture_attachment_metadata
        from app.side_chat import SideChat
        from app.subagents import Subagents
        for child in (False, True):
            with self.subTest(child=child):
                local = self.local_file('changed.txt', b'original')
                ref = capture_attachment_metadata(dict(id='file', name=local.name, path=str(local),
                    localFile=True, source='local', kind='file', retryable=True, uploadError='offline'))
                scope = 'subagent:key-1:child' if child else 'side:key-1'
                controller = _PaneController(self.folder, LINUX, {scope: {'text': 'keep', 'attachments': [ref]}})
                service = remote_attachments.service(controller)
                self.addCleanup(service.close)
                record = controller._view
                notices = []
                controller.toast.connect(notices.append)
                local.write_bytes(b'new contents')
                if child:
                    # Same length as the original. Only the timestamp differs.
                    local.write_bytes(b'modified')
                    os.utime(local, ns=(int(ref['mtimeNs']), int(ref['mtimeNs']) + 2_000_000_000))
                if child:
                    pane = Subagents(controller)
                    self.addCleanup(pane.close)
                    pane.owner, pane.selected_id = record, 'child'
                    key = (record.key, 'child')
                    pane._hydrate_draft(key)
                    self.assertFalse(pane._send('keep'))
                    items = pane._attachments[key]
                else:
                    pane = SideChat(controller)
                    state = pane._state(record)
                    self.assertFalse(pane._ask(record, 'keep', send_attachments=True))
                    items = state.attachments
                self.assertFalse(service._uploads)
                self.assertFalse(controller._remote_service.files)
                self.assertEqual(items[0]['uploadError'], '附件文件已发生变化，请重新选择后再发送。')
                self.assertEqual(notices[-1], items[0]['uploadError'])

    def test_failed_background_reupload_is_retryable_on_reopen(self):
        from app.side_chat import SideChat
        from app.subagents import Subagents
        from app.chat_state import ScopeKey
        from app.chat_state_store import ChatStateRepository
        from app.draft_coordinator import DraftCoordinator

        local = self.local_file('retry.txt')
        for subagent in (False, True):
            with self.subTest(subagent=subagent):
                scope = ScopeKey('subagent', 'key-1', 'child') if subagent else ScopeKey('side', 'key-1')
                ref = dict(id='file', name=local.name, path=str(local), kind='file',
                           localFile=True, source='local', **verified_metadata(local))
                controller = _PaneController(self.folder, LINUX, {})
                controller._draft_scope = lambda record, kind='session', child='': ScopeKey(kind, record.key, child or '')
                repository = ChatStateRepository(self.folder)
                self.addCleanup(repository.close)
                cache = controller._draft_cache = DraftCoordinator(repository)
                self.addCleanup(cache.close)
                cache.update(scope, attachments=[ref])
                service = remote_attachments.service(controller)
                self.addCleanup(service.close)
                record = controller._view
                backend = controller._remote_service
                backend.gate.clear()
                backend.fail['upload'] = 'offline'
                if subagent:
                    pane = Subagents(controller)
                    self.addCleanup(pane.close)
                    pane.owner, pane.selected_id = record, 'child'
                    pane._hydrate_draft((record.key, 'child'))
                else:
                    pane = SideChat(controller)
                    pane._state(record)
                self.assertTrue(service._uploads)
                controller._view = controller.record('other')
                backend.gate.set()
                self.assertTrue(wait_until(self.app, lambda: not service._uploads))
                controller._view = record
                cache.flush(wait=True)
                reopened = ChatStateRepository(self.folder)
                self.addCleanup(reopened.close)
                saved = reopened.get_draft(scope)
                self.assertEqual(len(saved['attachments']), 1)
                item = saved['attachments'][0]
                self.assertEqual(item['path'], str(local))
                self.assertTrue(item['retryable'])
                if subagent:
                    pane._attachments.clear()
                    pane._hydrate_draft((record.key, 'child'))
                else:
                    pane.states.clear()
                visible = pane.context['attachments'] if subagent else pane._state(record).attachments
                self.assertIn('offline', visible[0]['uploadError'])
                backend.fail.clear()
                self.assertFalse(pane._send('retry') if subagent else
                                 pane._ask(record, 'retry', send_attachments=True))
                self.assertTrue(wait_until(self.app, lambda: not service._uploads))
                cache.flush(wait=True)
                cached = cache.get(scope)['attachments']
                self.assertEqual(cached[0]['source'], 'remote')
                self.assertNotIn('uploadError', cached[0])

    def test_restored_local_upload_is_reuploaded_after_restart(self):
        controller = self.controller()
        record = controller._view
        local = self.local_file('restored.txt', b'restored')
        # This is the durable shape left by a remote upload interrupted by a
        # restart.  ``uploading`` is intentionally absent from persisted data.
        record.attachments.append({'id': 'restored', 'name': local.name,
                                   'path': str(local), 'localPath': str(local),
                                   'kind': 'file', 'localFile': True,
                                   'source': 'local', **verified_metadata(local)})
        controller._remote_service.gate.clear()
        service = remote_attachments.service(controller)
        self.assertTrue(service.restore(record, lambda: record.attachments, lambda: None))
        self.assertTrue(record.attachments[0]['uploading'])
        controller._remote_service.gate.set()
        self.assertTrue(wait_until(self.app, lambda: not remote_attachments.uploading(record.attachments)))
        self.assertEqual(controller._remote_service.files[record.attachments[0]['path']], b'restored')

    def test_side_restart_blocks_dispatch_until_attachment_reupload_finishes(self):
        from app.side_chat import SideChat

        local = self.local_file('side-restored.txt', b'side')
        scope = 'side:key-1'
        values = {scope: {'text': 'side draft', 'attachments': [
            {'id': 'side-file', 'name': local.name, 'path': str(local),
             'localPath': str(local), 'kind': 'file', 'localFile': True,
             'source': 'local', **verified_metadata(local)}]}}
        controller = _PaneController(self.folder, LINUX, values)
        controller._remote_service.gate.clear()
        pane = SideChat(controller)
        self.addCleanup(pane.deleteLater)
        state = pane._state(controller._view)
        self.assertTrue(state.attachments[0]['uploading'])
        self.assertFalse(pane._ask(controller._view, 'question', send_attachments=True))
        self.assertFalse(any(call.args[0].get('type') == 'side_question'
                             for call in controller._write_pi.call_args_list))
        controller._remote_service.gate.set()
        self.assertTrue(wait_until(self.app, lambda: not remote_attachments.uploading(state.attachments)))
        self.assertTrue(pane._ask(controller._view, 'question', send_attachments=True))
        sent = next(call.args[0] for call in controller._write_pi.call_args_list
                    if call.args[0].get('type') == 'side_question')
        self.assertIn('/home/umeko-dev/.local/share/umeko/attachments/', sent['question'])
        self.assertNotIn(str(local), sent['question'])

    def test_subagent_restart_blocks_dispatch_until_attachment_reupload_finishes(self):
        from app.subagents import Subagents

        local = self.local_file('child-restored.txt', b'child')
        scope = 'subagent:key-1:child'
        values = {scope: {'text': 'child draft', 'attachments': [
            {'id': 'child-file', 'name': local.name, 'path': str(local),
             'localPath': str(local), 'kind': 'file', 'localFile': True,
             'source': 'local', **verified_metadata(local)}]}}
        controller = _PaneController(self.folder, LINUX, values)
        controller._remote_service.gate.clear()
        pane = Subagents(controller)
        self.addCleanup(pane.close)
        pane.owner = controller._view
        pane.selected_id = 'child'
        key = (controller._view.key, 'child')
        pane._hydrate_draft(key)
        self.assertTrue(pane._attachments[key][0]['uploading'])
        self.assertFalse(pane._send('question'))
        self.assertFalse(any(call.args[0].get('action') == 'send'
                             for call in controller._write_pi.call_args_list))
        controller._remote_service.gate.set()
        self.assertTrue(wait_until(self.app, lambda: not remote_attachments.uploading(pane._attachments[key])))
        self.assertTrue(pane._send('question'))
        sent = next(call.args[0] for call in controller._write_pi.call_args_list
                    if call.args[0].get('action') == 'send')
        self.assertIn('/home/umeko-dev/.local/share/umeko/attachments/', sent['text'])
        self.assertNotIn(str(local), sent['text'])

    def test_remove_during_local_send(self):
        from PySide6.QtCore import QTimer
        from app.side_chat import SideChat
        from app.subagents import Subagents

        for child in (False, True):
            with self.subTest(child=child):
                controller = _PaneController(self.folder, None, {})
                record = controller._view
                service = remote_attachments.service(controller)
                self.addCleanup(service.close)
                local = self.local_file('large.bin', b'x' * remote_attachments.UPLOAD_LIMIT_BYTES)
                controller._file_attachment = Mock(return_value=dict(
                    id='file', kind='file', path=str(local), name=local.name, localFile=True))
                if child:
                    pane = Subagents(controller)
                    self.addCleanup(pane.close)
                    pane.owner, pane.selected_id = record, 'child'
                else:
                    pane = SideChat(controller)
                self.assertTrue(pane.addAttachments('["file"]'))
                QTimer.singleShot(0, lambda: pane.removeAttachment('file'))
                self.assertFalse(pane._send('keep') if child else pane._ask(record, 'keep', send_attachments=True))
                self.assertFalse(pane._attachments[(record.key, 'child')] if child else pane._state(record).attachments)
                controller._write_pi.assert_not_called()

    def test_same_size_replacement_blocks_pane_dispatch(self):
        from app.side_chat import SideChat
        from app.subagents import Subagents
        for child in (False, True):
            with self.subTest(child=child):
                local = self.local_file('pending.txt', b'original')
                stamp = local.stat().st_mtime_ns
                scope = 'subagent:key-1:child' if child else 'side:key-1'
                ref = dict(id='file', name=local.name, path=str(local), localFile=True,
                           source='local', kind='file', **verified_metadata(local))
                controller = _PaneController(self.folder, LINUX, {scope: {'text': 'keep', 'attachments': [ref]}})
                service = remote_attachments.service(controller)
                self.addCleanup(service.close)
                record = controller._view
                with patch.object(service._requests, 'submit', return_value='pending') as submit:
                    if child:
                        pane = Subagents(controller)
                        self.addCleanup(pane.close)
                        pane.owner, pane.selected_id = record, 'child'
                        pane._hydrate_draft((record.key, 'child'))
                        items = pane._attachments[(record.key, 'child')]
                    else:
                        pane = SideChat(controller)
                        items = pane._state(record).attachments
                kind, key, worker = submit.call_args.args
                local.write_bytes(b'modified')
                os.utime(local, ns=(stamp, stamp))
                service._finished(kind, 'pending', key, worker())
                self.assertFalse(controller._remote_service.files)
                self.assertFalse(any(call['op'] == 'upload' for call in controller._remote_service.calls))
                self.assertEqual(items[0]['uploadError'], remote_attachments.FILE_CHANGED_TEXT)
                self.assertFalse(pane._send('keep') if child else pane._ask(record, 'keep', send_attachments=True))
                controller._write_pi.assert_not_called()

    def test_same_size_replacement_blocks_main_upload(self):
        controller = self.controller()
        record = controller._view
        local = self.local_file('pending.bin', b'a' * (1024 * 1024))
        stamp = local.stat().st_mtime_ns
        service = remote_attachments.service(controller)
        with patch.object(service._requests, 'submit', return_value='pending') as submit:
            self.add(controller, record, local)
        kind, key, worker = submit.call_args.args
        local.write_bytes(b'b' * (1024 * 1024))
        os.utime(local, ns=(stamp, stamp))
        service._finished(kind, 'pending', key, worker())
        self.assertEqual(record.attachments[0]['uploadError'], remote_attachments.FILE_CHANGED_TEXT)
        self.assertFalse(controller._remote_service.files)
        self.assertFalse(any(call['op'] == 'upload' for call in controller._remote_service.calls))

    def test_change_between_staging_and_worker_blocks_upload(self):
        controller = self.controller()
        record = controller._view
        local = self.local_file('pending.txt')
        service = remote_attachments.service(controller)
        with patch.object(service._requests, 'submit', return_value='pending') as submit:
            self.add(controller, record, local)
        kind, key, worker = submit.call_args.args
        local.write_bytes(b'changed after staging')
        service._finished(kind, 'pending', key, worker())
        self.assertFalse(controller._remote_service.files)
        self.assertFalse(any(call['op'] == 'upload' for call in controller._remote_service.calls))
        item, = record.attachments
        self.assertTrue(item['unavailable'])
        self.assertFalse(item.get('uploading'))
        self.assertEqual(item['uploadError'], remote_attachments.FILE_CHANGED_TEXT)

    def test_verified_upload_rpc_reads_private_snapshot(self):
        from app.remote_service import RemoteServiceClient
        controller = self.controller()
        client = RemoteServiceClient(controller)
        local = self.local_file('original.txt', b'changed')
        paths = []

        def transfer(method, params, *, timeout):
            self.assertNotIn('verifiedData', params)
            snapshot = Path(params['localPath'])
            self.assertNotEqual(snapshot, local)
            self.assertEqual(snapshot.read_bytes(), b'original')
            paths.append(snapshot)
            return {'ok': True}

        with patch.object(client, '_call', side_effect=transfer):
            client.call('workspaceOp', dict(op='upload', localPath=str(local), verifiedData=b'original'))
        self.assertFalse(paths[0].exists())

    def test_local_file_becomes_a_server_path_after_upload(self):
        controller = self.controller()
        record = controller._view
        local = self.local_file('设计 说明.md', b'\x00\x01binary')
        controller._remote_service.gate.clear()
        self.add(controller, record, local)
        item = record.attachments[0]
        self.assertTrue(item['uploading'])
        self.assertEqual(item['path'], str(local))
        self.assertTrue(remote_attachments.uploading(record.attachments))
        controller._remote_service.gate.set()
        self.assertTrue(wait_until(self.app, lambda: not item.get('uploading')))
        server = item['path']
        self.assertRegex(server, r'^/home/umeko-dev/\.local/share/umeko/attachments/key-1/[0-9a-f]{12}/设计 说明\.md$')
        self.assertEqual(controller._remote_service.files[server], b'\x00\x01binary')
        self.assertEqual({key: item[key] for key in ('source', 'environment', 'host', 'serverPath', 'localPath')},
                         {'source': 'remote', 'environment': 'dev-linux', 'host': 'dev-linux', 'serverPath': server, 'localPath': str(local)})
        self.assertNotIn('localFile', item)
        upload = next(call for call in controller._remote_service.calls if call['op'] == 'upload')
        self.assertEqual((upload['localPath'], upload['cwd']), (str(local), '/home/umeko-dev/proj'))
        self.assertFalse(remote_attachments.uploading(record.attachments))

    def test_windows_server_folder_uses_backslashes_and_session_id(self):
        controller = self.controller(WINDOWS)
        record = controller._view
        record.id = 'session-42'
        local = self.local_file('a.txt')
        self.add(controller, record, local)
        self.assertTrue(wait_until(self.app, lambda: not record.attachments[0].get('uploading')))
        self.assertRegex(record.attachments[0]['path'], r'^D:\\home\\pc\\\.local\\share\\umeko\\attachments\\session-42\\[0-9a-f]{12}\\a\.txt$')

    def test_two_files_with_the_same_name_do_not_overwrite_each_other(self):
        controller = self.controller()
        record = controller._view
        first, second = self.local_file('a.txt', b'1'), self.folder / 'other' / 'a.txt'
        second.parent.mkdir()
        second.write_bytes(b'2')
        record.attachments.append({'id': 'one', 'name': 'a.txt', 'path': str(first), 'kind': 'file', 'localFile': True})
        record.attachments.append({'id': 'two', 'name': 'a.txt', 'path': str(second), 'kind': 'file', 'localFile': True})
        remote_attachments.service(controller).stage(record, lambda: record.attachments, lambda: None)
        self.assertTrue(wait_until(self.app, lambda: not remote_attachments.uploading(record.attachments)))
        paths = [item['path'] for item in record.attachments]
        self.assertEqual(len(set(paths)), 2)
        self.assertEqual(sorted(controller._remote_service.files[path] for path in paths), [b'1', b'2'])

    def test_failed_upload_removes_the_entry_and_says_why(self):
        controller = self.controller()
        controller._remote_service.fail['upload'] = 'Transfer SHA-256 mismatch'
        record = controller._view
        self.add(controller, record, self.local_file('a.txt'))
        self.assertTrue(wait_until(self.app, lambda: not record.attachments))
        self.assertIn('附件上传到服务器失败：Transfer SHA-256 mismatch', controller.toasts)

    def test_late_result_for_a_removed_entry_or_another_session_changes_nothing(self):
        controller = self.controller()
        record = controller._view
        controller._remote_service.gate.clear()
        self.add(controller, record, self.local_file('a.txt'))
        record.attachments = []  # removed by the user before the upload finished
        other = controller.record('key-2')
        controller._view = other
        changes = controller.changes
        controller._remote_service.gate.set()
        self.assertTrue(wait_until(self.app, lambda: not remote_attachments.service(controller)._uploads))
        self.assertEqual((record.attachments, other.attachments, controller.toasts), ([], [], []))
        self.assertEqual(controller.changes, changes)

    def test_upload_limit_is_20_mib(self):
        controller = self.controller()
        record = controller._view
        limit = 20 * 1024 * 1024
        self.assertEqual(remote_attachments.UPLOAD_LIMIT_BYTES, limit)
        self.add(controller, record, self.local_file('over.log', b'x' * (limit + 1)))
        self.assertEqual(record.attachments, [])
        self.assertEqual(controller.toasts, ['附件超过 20 MiB，无法上传到服务器'])
        self.add(controller, record, self.local_file('exact.log', b'y' * limit))
        self.assertTrue(wait_until(self.app, lambda: not remote_attachments.uploading(record.attachments), 30.0))
        self.assertEqual(len(record.attachments), 1)
        self.assertEqual(len(controller._remote_service.files[record.attachments[0]['path']]), limit)
        self.assertEqual(controller.toasts, ['附件超过 20 MiB，无法上传到服务器'])

    def test_over_the_limit_folders_and_duplicates_are_refused_with_a_message(self):
        controller = self.controller()
        record = controller._view
        big = self.local_file('big.log', b'x' * 10)
        folder = self.folder / 'local' / 'folder'
        folder.mkdir()
        old_limit = remote_attachments.UPLOAD_LIMIT_BYTES
        remote_attachments.UPLOAD_LIMIT_BYTES = 5
        try:
            self.add(controller, record, big)
        finally:
            remote_attachments.UPLOAD_LIMIT_BYTES = old_limit
        self.add(controller, record, folder, kind='folder')
        self.assertEqual(record.attachments, [])
        self.assertEqual(controller.toasts, [remote_attachments.UPLOAD_LIMIT_TEXT, '远程项目暂不能附加本机文件夹'])
        local = self.local_file('a.txt')
        self.add(controller, record, local)
        record.attachments.append({'id': 'again', 'name': 'a.txt', 'path': str(local), 'kind': 'file', 'localFile': True})
        remote_attachments.service(controller).stage(record, lambda: record.attachments, lambda: None)
        self.assertEqual([item['id'] for item in record.attachments], ['id-a.txt'])
        self.assertTrue(wait_until(self.app, lambda: not remote_attachments.uploading(record.attachments)))

    def test_server_entries_restored_entries_and_local_projects_are_left_alone(self):
        controller = self.controller()
        record = controller._view
        restored = {'id': 'r', 'name': 'a.py', 'path': '/home/umeko-dev/proj/a.py', 'kind': 'file'}
        web = {'id': 'w', 'name': 'example.com', 'path': 'https://example.com', 'kind': 'web'}
        record.attachments.extend([restored, web])
        remote_attachments.service(controller).stage(record, lambda: record.attachments, lambda: None)
        self.assertEqual(record.attachments, [restored, web])
        local = self.controller(remote=None)
        item = {'id': 'l', 'name': 'a.txt', 'path': str(self.local_file('a.txt')), 'kind': 'file', 'localFile': True}
        local._view.attachments.append(item)
        remote_attachments.service(local).stage(local._view, lambda: local._view.attachments, lambda: None)
        self.assertEqual(local._view.attachments, [dict(item)])
        self.assertEqual(local._remote_service.calls, [])


class ServerFileAttachTests(Base):
    def test_project_file_is_attached_by_server_path_without_transfer(self):
        controller = self.controller(WINDOWS)
        service = remote_attachments.service(controller)
        self.assertTrue(service.attach_server_file(controller._view, 'docs/设计 说明.md'))
        self.assertTrue(service.attach_server_file(controller._view, 'docs\\设计 说明.md'))  # same file once
        item, = controller._view.attachments
        self.assertEqual({key: item[key] for key in ('name', 'path', 'kind', 'source', 'serverPath', 'environment')},
                         {'name': '设计 说明.md', 'path': 'D:\\work\\proj\\docs\\设计 说明.md', 'kind': 'file',
                          'source': 'remote', 'serverPath': 'D:\\work\\proj\\docs\\设计 说明.md', 'environment': 'dev-win'})
        self.assertEqual(controller._remote_service.calls, [])
        self.assertEqual(controller.changes, 1)

    def test_outside_paths_the_root_and_a_loading_session_are_refused(self):
        controller = self.controller()
        service = remote_attachments.service(controller)
        for relative in ('../other.py', '/etc/passwd', '.', ''):
            self.assertFalse(service.attach_server_file(controller._view, relative), relative)
        controller._view.busy, controller._view.phase = True, 'starting'
        self.assertFalse(service.attach_server_file(controller._view, 'a.py'))
        self.assertEqual(controller._view.attachments, [])


class SelectionTests(Base):
    def test_remote_selection_is_written_to_the_server_folder_not_the_project(self):
        controller = self.controller()
        record = controller._view
        record.id = 'session-1'
        write = remote_attachments.service(controller).selection_writer(record.workspace, record)
        item = write('第一段 selected\ntext')
        self.assertRegex(item['path'], r'^/home/umeko-dev/\.local/share/umeko/attachments/session-1/[0-9a-f]{12}/第一段 selected text\.md$')
        self.assertFalse(item['path'].startswith('/home/umeko-dev/proj'))
        self.assertEqual(controller._remote_service.files[item['path']].decode('utf-8'), '第一段 selected\ntext')
        self.assertEqual((item['source'], item['kind']), ('remote', 'file'))
        self.assertFalse((Path(record.workspace) / '.umeko').exists())

    def test_local_project_keeps_the_project_folder(self):
        controller = self.controller(remote=None)
        workspace = self.folder / 'project'
        workspace.mkdir()
        write = remote_attachments.service(controller).selection_writer(str(workspace), controller._view)
        item = write('local text')
        self.assertEqual(Path(item['path']).parent, workspace.resolve() / '.umeko')

    def test_discarding_a_server_entry_never_deletes_a_local_file_with_that_path(self):
        controller = self.controller(WINDOWS)
        local_twin = self.local_file('twin.md')
        item = {'path': str(local_twin), 'source': 'remote', 'environment': 'dev-win', 'platform': 'windows'}
        remote_attachments.service(controller).discard(item)
        self.assertTrue(local_twin.exists())
        self.assertEqual([call['op'] for call in controller._remote_service.calls], ['remove'])
        local = self.local_file('local.md')
        remote_attachments.service(controller).discard({'path': str(local)})
        self.assertFalse(local.exists())


class RemoteOpenTests(Base):
    def test_full_copy_is_read_only_replaced_and_announced_every_time(self):
        controller = self.controller()
        server = '/home/umeko-dev/proj/docs/report.docx'
        controller._remote_service.files[server] = b'a' * (9 * 1024 * 1024)  # more than one 8 MiB chunk
        opened = []
        import app.remote_open as module
        original = module.QDesktopServices.openUrl
        module.QDesktopServices.openUrl = staticmethod(lambda url: opened.append(url.toLocalFile()) or True)
        self.addCleanup(lambda: setattr(module.QDesktopServices, 'openUrl', original))
        service = remote_open.service(controller)
        self.addCleanup(service.close)
        service.open(LINUX, server)
        self.assertTrue(wait_until(self.app, lambda: len(opened) == 1))
        copy = Path(opened[0])
        self.assertEqual(copy.read_bytes(), controller._remote_service.files[server])
        self.assertFalse(os.stat(copy).st_mode & stat.S_IWRITE)
        controller._remote_service.files[server] = b'newer'
        service.open(LINUX, server)
        self.assertTrue(wait_until(self.app, lambda: len(opened) == 2))
        self.assertEqual(Path(opened[1]).read_bytes(), b'newer')
        self.assertEqual(controller.toasts.count(remote_open.COPY_NOTICE), 2)
        self.assertEqual(controller.toasts.count(remote_open.DOWNLOADING_TEXT), 2)
        os.chmod(copy, stat.S_IWRITE | stat.S_IREAD)

    def test_too_large_or_failed_download_is_not_opened(self):
        controller = self.controller()
        opened = []
        import app.remote_open as module
        original = module.QDesktopServices.openUrl
        module.QDesktopServices.openUrl = staticmethod(lambda url: opened.append(url) or True)
        self.addCleanup(lambda: setattr(module.QDesktopServices, 'openUrl', original))
        executor = controller._workspace_executor
        executor.download_server_file = lambda remote, path: {'ok': False, 'tooLarge': True, 'size': 600 << 20}
        service = remote_open.service(controller)
        self.addCleanup(service.close)
        service.open(LINUX, '/home/umeko-dev/proj/big.iso')
        self.assertTrue(wait_until(self.app, lambda: remote_open.TOO_LARGE_TEXT in controller.toasts))
        executor.download_server_file = lambda remote, path: {'ok': False, 'error': 'gone'}
        service.open(LINUX, '/home/umeko-dev/proj/gone.txt')
        self.assertTrue(wait_until(self.app, lambda: '无法下载服务器文件：gone' in controller.toasts))
        self.assertEqual(opened, [])
        self.assertEqual(MAX_DOWNLOAD_BYTES, 512 * 1024 * 1024)  # the message names this limit

    def test_download_and_read_notices_last_as_long_as_their_transfer(self):
        controller = self.controller()
        changes = []
        controller._desktop_plugins = SimpleNamespace(_session={'token': 't1'},
                                                      serverNoticesChanged=SimpleNamespace(emit=lambda: changes.append(1)))
        import app.remote_open as module
        original = module.QDesktopServices.openUrl
        module.QDesktopServices.openUrl = staticmethod(lambda url: True)
        self.addCleanup(lambda: setattr(module.QDesktopServices, 'openUrl', original))
        server = '/home/umeko-dev/proj/docs/report.docx'
        controller._remote_service.files[server] = b'report'
        gate = controller._remote_service.gate
        gate.clear()
        service = remote_open.service(controller)
        self.addCleanup(service.close)
        service.open(LINUX, server)
        service.open(LINUX, server)  # a second click supersedes the first; its answer never arrives
        service.preview(LINUX, '/home/umeko-dev/proj/a.log', 'file-tree', 't1')
        self.assertEqual(service.notices(), sorted([remote_open.DOWNLOADING_TEXT, remote_open.READING_TEXT]))
        self.assertEqual(len(service._running), 2)
        gate.set()
        self.assertTrue(wait_until(self.app, lambda: not service.notices()))
        self.assertEqual(service._running, {})
        self.assertGreaterEqual(len(changes), 3)


class PreviewSourceTests(Base):
    def test_preview_copies_remember_their_server_file(self):
        controller = self.controller()
        server = '/home/umeko-dev/proj/logs/big.log'
        controller._remote_service.files[server] = b'x' * (10 * 1024 * 1024 + 5)
        result = controller._workspace_executor.execute({'workspace': 'C:/mirror', 'remoteWorkspace': LINUX},
                                                        'workspace.previewFile', {'path': 'logs/big.log'})
        info = remote_previews.lookup(result['localPath'])
        self.assertEqual((info['display'], info['serverPath'], info['truncated']), ('dev-linux:' + server, server, True))
        self.assertIsNone(remote_previews.lookup(str(self.folder / 'local.txt')))

    def test_preview_size_follows_what_the_preview_pane_reads(self):
        from app.document_preview import READ_LIMIT
        for name in ('big-15mib.log', 'table.csv', 'notes.txt'):
            self.assertEqual(preview_limit(name), READ_LIMIT, name)
        for name in ('main.py', 'README.md', 'page.html', 'icon.svg', 'large-12mib.pdf', 'sheet.xlsx', 'photo.png', 'data.bin'):
            self.assertEqual(preview_limit(name), 10 * 1024 * 1024, name)
        self.assertEqual([remote_previews.size_text(value) for value in (262144, 10 << 20, 1536 * 1024, 100)],
                         ['256 KiB', '10 MiB', '1.5 MiB', '0.1 KiB'])


class RemotePreviewTests(Base):
    """File-tree preview of a server file: read by the host, outside the plugin call."""

    def setUp(self):
        super().setUp()
        self.controller_ = self.controller()
        self.controller_._desktop_plugins = SimpleNamespace(_session={'token': 't1'})
        self.documents = []
        self.controller_.widgetDocumentRequested.connect(lambda *values: self.documents.append(values))
        self.service = remote_open.service(self.controller_)
        self.addCleanup(self.service.close)

    def reads(self):
        return [call for call in self.controller_._remote_service.calls if call['op'] == 'readFile']

    def test_large_log_preview_reads_only_what_the_pane_shows(self):
        server = '/home/umeko-dev/proj/logs/big-15mib.log'
        self.controller_._remote_service.files[server] = b'line\n' * (3 * 1024 * 1024)  # 15 MiB
        self.service.preview(LINUX, server, 'file-tree', 't1')
        self.assertTrue(wait_until(self.app, lambda: len(self.documents) == 1))
        path, name, kind, plugin = self.documents[0]
        self.assertEqual((name, kind, plugin), ('big-15mib.log', 'file', 'file-tree'))
        self.assertEqual(Path(path).stat().st_size, 256 * 1024)
        self.assertEqual([call['maxBytes'] for call in self.reads()], [256 * 1024])
        self.assertGreaterEqual(self.reads()[0]['timeout'], 60.0)
        info = remote_previews.lookup(path)
        self.assertEqual((info['truncated'], info['shown'], info['display']), (True, '256 KiB', 'dev-linux:' + server))
        self.assertIn(remote_open.READING_TEXT, self.controller_.toasts)

    def test_the_shown_preview_copy_is_held_until_another_preview_replaces_it(self):
        from app import remote_cache
        first, second = '/home/umeko-dev/proj/a.log', '/home/umeko-dev/proj/b.log'
        self.controller_._remote_service.files.update({first: b'a', second: b'b'})
        self.service.preview(LINUX, first, 'file-tree', 't1')
        self.assertTrue(wait_until(self.app, lambda: len(self.documents) == 1))
        shown = self.documents[0][0]
        self.assertTrue(remote_cache.in_use(shown))
        self.service.preview(LINUX, second, 'file-tree', 't1')
        self.assertTrue(wait_until(self.app, lambda: len(self.documents) == 2))
        self.assertFalse(remote_cache.in_use(shown))
        self.assertTrue(remote_cache.in_use(self.documents[1][0]))
        remote_cache.release(self.documents[1][0])

    def test_whole_file_previews_may_wait_longer_than_one_minute(self):
        server = '/home/umeko-dev/proj/docs/big.md'
        self.controller_._remote_service.files[server] = b'# a\n' * (3 * 1024 * 1024)  # 12 MiB
        self.service.preview(LINUX, server, 'file-tree', 't1')
        self.assertTrue(wait_until(self.app, lambda: len(self.documents) == 1))
        self.assertEqual([(call['maxBytes'], call['timeout']) for call in self.reads()], [(10 * 1024 * 1024, 60.0 + 10.0 * 11)])
        self.assertEqual(remote_previews.lookup(self.documents[0][0])['shown'], '10 MiB')

    def test_result_after_a_session_switch_or_a_failure_opens_nothing(self):
        server = '/home/umeko-dev/proj/a.log'
        self.controller_._remote_service.files[server] = b'abc'
        gate = self.controller_._remote_service.gate
        gate.clear()
        self.service.preview(LINUX, server, 'file-tree', 't1')
        self.controller_._desktop_plugins._session = {'token': 't2'}
        gate.set()
        self.assertTrue(wait_until(self.app, lambda: not self.service._jobs))
        self.controller_._desktop_plugins._session = {'token': 't1'}
        self.controller_._remote_service.fail['readFile'] = 'No such file'
        self.service.preview(LINUX, server, 'file-tree', 't1')
        self.assertTrue(wait_until(self.app, lambda: '无法下载服务器文件：No such file' in self.controller_.toasts))
        self.assertEqual(self.documents, [])


class _HostFake:
    """The attributes ``DesktopPlugins.host_event`` uses for these events."""

    def __init__(self, session, controller):
        self._session = session
        self.b = controller
        self.entries = {'file-tree': {'permissions': ['workspace.read', 'workspace.write', 'session.write']}}
        self.opened = []
        controller.openChatboxPath = lambda path, reveal: self.opened.append((path, reveal))

    def application(self, identifier):
        return False

    def _open_remote(self, args, preview=''):
        return DesktopPlugins._open_remote(self, args, preview=preview)


class HostEventTests(Base):
    def setUp(self):
        super().setUp()
        self.controller_ = self.controller()
        self.requests = []
        self.controller_._remote_open_service = SimpleNamespace(open=lambda remote, path, mode: self.requests.append((path, mode)))
        self.mirror = self.folder / 'mirror'
        (self.mirror / 'src').mkdir(parents=True)
        (self.mirror / 'src' / 'main.py').write_text('stale mirror copy')
        self.fake = _HostFake({'token': 't', 'workspace': str(self.mirror), 'remoteWorkspace': LINUX}, self.controller_)

    def event(self, kind, **arguments):
        DesktopPlugins.host_event(self.fake, 'file-tree', {'event': kind, 'arguments': arguments})

    def test_remote_attach_and_open_use_server_paths(self):
        self.event('session.attach', relative='src/main.py')
        self.assertEqual(self.controller_._view.attachments[0]['path'], '/home/umeko-dev/proj/src/main.py')
        self.event('remote.open', relative='docs/a.docx', mode='default')
        self.event('remote.open', relative='docs/a.docx', mode='openWith')
        self.event('remote.open', relative='../../etc/passwd', mode='default')
        self.assertEqual(self.requests, [('/home/umeko-dev/proj/docs/a.docx', 'default'), ('/home/umeko-dev/proj/docs/a.docx', 'openWith')])

    def test_remote_preview_event_runs_on_the_host_for_the_current_session_only(self):
        previews = []
        self.controller_._remote_open_service.preview = lambda remote, path, plugin, token: previews.append((path, plugin, token))
        self.event('remote.preview', relative='logs/big-15mib.log', session={'token': 't'})
        self.event('remote.preview', relative='logs/big-15mib.log', session={'token': 'other'})
        self.event('remote.preview', relative='../outside.log', session={'token': 't'})
        self.assertEqual(previews, [('/home/umeko-dev/proj/logs/big-15mib.log', 'file-tree', 't')])

    def test_remote_session_never_opens_or_reveals_the_local_mirror(self):
        target = str(self.mirror / 'src' / 'main.py')
        self.event('file.open', path=target)
        self.event('file.reveal', path=target)
        self.event('file.openWith', path=target)
        self.event('files.copy', paths=[target])
        self.assertEqual(self.fake.opened, [])

    def test_local_session_still_opens_project_files(self):
        self.fake._session = {'token': 't', 'workspace': str(self.mirror)}
        target = str(self.mirror / 'src' / 'main.py')
        self.event('file.open', path=target)
        self.assertEqual(self.fake.opened, [(str(Path(target).resolve()), False)])

    def test_terminal_attachment_is_never_uploaded_and_never_blocks_sending(self):
        """v0.9.5 terminal chips name a terminal of this window, not a file: no upload in a remote project."""
        view = self.controller_._view
        self.fake.entries['terminal'] = {'builtin': True, 'permissions': ['session.write']}
        self.fake.inputRequested = SimpleNamespace(emit=lambda: None)
        session = {'token': view.key, 'workspace': view.workspace}
        DesktopPlugins.host_event(self.fake, 'terminal', {'event': 'session.attach', 'arguments': {
            'kind': 'terminal', 'session': session, 'terminalId': 'terminal-ID-aabbccddeeff',
            'name': 'dev-linux', 'initialFolder': 'proj'}})
        self.assertEqual(len(view.attachments), 1)
        terminal = view.attachments[0]
        self.assertEqual({key: terminal[key] for key in ('kind', 'path', 'name', 'initialFolder')},
                         {'kind': 'terminal', 'path': 'terminal-ID-aabbccddeeff', 'name': 'dev-linux', 'initialFolder': 'proj'})
        # A local file added next to it is uploaded; the terminal chip is left as it is.
        local = self.local_file('notes.txt', b'notes')
        self.add(self.controller_, view, local)
        self.assertNotIn('uploading', terminal)
        self.assertTrue(wait_until(self.app, lambda: not remote_attachments.uploading(view.attachments)))
        uploads = [call for call in self.controller_._remote_service.calls if call['op'] == 'upload']
        self.assertEqual([call['localPath'] for call in uploads], [str(local)])
        self.assertEqual(terminal['path'], 'terminal-ID-aabbccddeeff')
        self.assertFalse({'source', 'localPath', 'serverPath', 'uploading'} & set(terminal))
        from app.message_attachments import attachment_prompt
        lines = attachment_prompt('', view.attachments).splitlines()
        self.assertEqual(lines[-2], '- terminal: {"widget": "terminal", "terminalId": "terminal-ID-aabbccddeeff", '
                                    '"name": "dev-linux", "initialFolder": "proj"}')
        self.assertTrue(lines[-1].startswith('- file: /home/umeko-dev/.local/share/umeko/attachments/'))
        # A terminal chip alone never makes the composer wait for an upload.
        view.attachments.remove(view.attachments[-1])
        self.add(self.controller_, view)
        self.assertFalse(remote_attachments.uploading(view.attachments))
        self.assertEqual(len([call for call in self.controller_._remote_service.calls if call['op'] == 'upload']), 1)

    def test_open_preview_file_downloads_a_registered_copy_and_opens_local_files_directly(self):
        remote_previews.remember(self.folder / 'cache.txt', LINUX, '/home/umeko-dev/proj/a.txt',
                                 display='dev-linux:/home/umeko-dev/proj/a.txt', truncated=True, size=11 << 20)
        self.assertEqual(DesktopPlugins.remotePreview(self.fake, str(self.folder / 'cache.txt')),
                         {'display': 'dev-linux:/home/umeko-dev/proj/a.txt', 'serverPath': '/home/umeko-dev/proj/a.txt',
                          'truncated': True, 'size': 11 << 20, 'shown': '0 KiB'})
        DesktopPlugins.openPreviewFile(self.fake, str(self.folder / 'cache.txt'))
        DesktopPlugins.openPreviewFile(self.fake, str(self.folder / 'plain.txt'))
        self.assertEqual(self.requests, [('/home/umeko-dev/proj/a.txt', 'default')])
        self.assertEqual(self.fake.opened, [(str(self.folder / 'plain.txt'), False)])
        self.assertEqual(DesktopPlugins.remotePreview(self.fake, str(self.folder / 'plain.txt')), {})


if __name__ == '__main__':
    unittest.main()
