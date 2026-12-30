import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QCoreApplication, QObject

from app.global_agents import GlobalAgents
from app.pi_sessions import PiSessionPool, SessionState


class DraftCache:
    def __init__(self):
        self.values = {}
        self.flush_count = 0

    def get(self, scope):
        return dict(self.values.get(scope.encode(), {}))

    def update(self, scope, **fields):
        value = dict(self.values.get(scope.encode(), {}))
        value.update(fields)
        value['revision'] = int(value.get('revision', 0)) + 1
        self.values[scope.encode()] = value
        return value['revision']

    def flush(self):
        self.flush_count += 1

    def delete_scope(self, scope):
        self.values.pop(scope.encode(), None)


class Backend(QObject):
    def __init__(self, directory):
        super().__init__()
        self.store = SimpleNamespace(directory=Path(directory), data={'selectedModel': 'test'})
        self.characterPacks = [{'id': 'komari', 'portrait': '', 'name': 'komari'}]
        self.characterStyle = {'id': 'komari'}
        self.gateway = SimpleNamespace(models=lambda **_: [{'id': 'test'}])
        self._sessions = []
        self._draft_cache = DraftCache()
        self._view = SessionState(workspace='/work/one')
        self._pool = PiSessionPool(self)
        self._pool.touch(self._view)
        self._command_pi = lambda *args, **kwargs: True


class Manager(QObject):
    def __init__(self, backend):
        super().__init__()
        self.b = backend
        self._pet = None
        self.bridge = SimpleNamespace(notify=lambda *_: None)


class GlobalAgentDraftTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.backend = Backend(self.temp.name)
        self.manager = Manager(self.backend)
        self.agents = GlobalAgents(self.manager)
        self.agents.start()
        self.identifier = self.agents.handle('create', {'name': 'assistant'})['id']
        self.record = self.agents.ensure(self.identifier)

    def tearDown(self):
        self.agents.close()
        self.temp.cleanup()

    def test_snapshot_is_scoped_and_does_not_store_image_bytes(self):
        path = Path(self.temp.name) / 'image.png'
        path.write_bytes(b'file')
        self.assertTrue(self.agents.save_draft(self.identifier, {
            'text': 'keep this',
            'attachments': [{'id': 'one', 'kind': 'image', 'path': str(path),
                             'url': str(path), 'data': 'base64-content'}],
            'cursorPosition': 4, 'selectionStart': 4, 'selectionEnd': 1,
            'composerScrollY': 13.5,
        }))
        snapshot = self.agents.draft_snapshot(self.identifier)
        self.assertEqual(snapshot['text'], 'keep this')
        self.assertEqual(snapshot['cursorPosition'], 4)
        self.assertEqual(snapshot['selectionStart'], 4)
        self.assertEqual(snapshot['selectionEnd'], 1)
        self.assertEqual(snapshot['composerScrollY'], 13.5)
        self.assertEqual(snapshot['attachments'][0]['path'], str(path))
        self.assertNotIn('data', snapshot['attachments'][0])

    def test_missing_attachment_is_pruned_without_losing_text(self):
        self.agents.save_draft(self.identifier, {
            'text': 'still here',
            'attachments': [{'kind': 'image', 'path': str(Path(self.temp.name) / 'gone.png')}],
        })
        snapshot = self.agents.draft_snapshot(self.identifier)
        self.assertEqual(snapshot['text'], 'still here')
        self.assertEqual(snapshot['attachments'], [])

    def test_accepted_send_consumes_editor_snapshot(self):
        self.agents.save_draft(self.identifier, {'text': 'sent', 'attachments': []})
        self.agents.handle('send', {'id': self.identifier, 'text': 'sent'})
        self.assertEqual(self.agents.draft_snapshot(self.identifier)['text'], '')

    def test_stopping_queue_does_not_consume_retyped_text(self):
        self.record.stop_token = 'stopping'
        self.agents.save_draft(self.identifier, {'text': 'repeat'})
        revision = self.agents.draft_snapshot(self.identifier)['revision']
        self.agents.save_draft(self.identifier, {'text': ''})
        self.agents.save_draft(self.identifier, {'text': 'repeat'})
        result = self.agents.handle('send', dict(id=self.identifier, text='repeat', draftRevision=revision))
        self.assertEqual(result['status'], 'queued')
        self.record.stop_token = ''
        self.agents.tick()
        self.assertEqual(self.record.messages[-2]['text'], 'repeat')
        self.assertEqual(self.agents.draft_snapshot(self.identifier)['text'], 'repeat')

    def test_failed_send_keeps_editor_snapshot(self):
        self.agents.save_draft(self.identifier, {'text': 'retry me', 'attachments': []})
        self.backend._command_pi = lambda *args, **kwargs: False
        with self.assertRaises(ValueError):
            self.agents.handle('send', {'id': self.identifier, 'text': 'retry me'})
        self.assertEqual(self.agents.draft_snapshot(self.identifier)['text'], 'retry me')

    def test_delete_removes_editor_scope_and_flush_is_forwarded(self):
        self.agents.save_draft(self.identifier, {'text': 'remove me'})
        self.assertTrue(self.agents.flush_drafts())
        self.assertEqual(self.backend._draft_cache.flush_count, 1)
        self.agents.handle('delete', {'id': self.identifier})
        self.assertEqual(self.agents.draft_snapshot(self.identifier)['text'], '')


if __name__ == '__main__':
    unittest.main()
