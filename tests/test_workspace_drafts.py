import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QSignalSpy

from app.controller import Controller

ROOT = Path(__file__).resolve().parents[1]


class WorkspaceDraftTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name).resolve()
        self.enterContext(patch.dict(os.environ, {'UMEKO_DATA_DIR': str(self.path / 'profile')}))
        self.enterContext(patch('app.provider_plugins.BundledProviders.sync', return_value=[]))
        self.controller = Controller(ROOT)
        self.addCleanup(lambda: self.controller.close())
        self.project = self.controller._ensure_project(str(self.path))
        self.assertTrue(self.controller.openProject(self.project['id']))

    def test_external_picker_single_activation(self):
        c = self.controller
        c.store.data['desktop']['externalPiEnabled'] = True
        c.setDraft('builtin')
        changes = QSignalSpy(c.viewChanged)
        with patch.object(c, '_command_pi'):
            self.assertTrue(c.newExternalPiSessionIn(str(self.path)))
            self.assertEqual(changes.count(), 1)
            self.assertTrue(c.activeExternalPi)
            c.setDraft('external')
            c.newSession()
            self.assertFalse(c.activeExternalPi)
            self.assertFalse(c._view.draft)
            self.assertTrue(c.openProject(self.project['id']))
            self.assertEqual(c._view.draft, 'builtin')
            self.assertTrue(c.openWorkspaceConversation(self.path.as_uri(), 'external_pi', False))
            self.assertEqual(c._view.draft, 'external')
            self.assertEqual(c.selectLocalProjectDirectory(str(self.path), False, True, 'external_pi'), 'selected')
            self.assertTrue(c.activeExternalPi)
            self.assertEqual(changes.count(), 5)
        picker = (ROOT / 'app/qml/WorkspacePicker.qml').read_text(encoding='utf8')
        finish = picker.split('function finishSelection()', 1)[1].split('}', 1)[0]
        self.assertNotIn('backend.', finish)

    def test_side_only_slot_survives_new_session_and_restart(self):
        c = self.controller
        original = c._view
        scope = c._draft_scope(original, 'side')
        c.sideChat.setDraftSnapshot({'scopeKey': scope.encode(), 'text': 'only-child-marker'})
        c.newSession()
        self.assertIsNot(c._view, original)
        c.close()
        self.controller = c = Controller(ROOT)
        rows = c.workspaceDrafts(str(self.path))
        self.assertEqual(len(rows), 1)
        self.assertTrue(c.openDraft(str(self.path), rows[0]['id'], rows[0]['runtime']))
        c.sideChat.open()
        self.assertTrue(c.sideChat.state['open'])
        self.assertEqual(c.sideChat.state['draft'], 'only-child-marker')
        self.assertEqual(c._view.draft, '')

    def test_blank_slot_and_history(self):
        c = self.controller
        first = c._view
        c.newSession()
        self.assertIs(c._view, first)
        c.setDraft('one')
        c.newSession()
        c.setDraft('two')
        self.assertTrue(c.openProject(self.project['id'], True))
        blank = c._view
        self.assertEqual(blank.draft, '')
        c.newSession()
        self.assertIs(c._view, blank)
        rows = c.workspaceDrafts(str(self.path))
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertTrue(c.openDraft(str(self.path), row['id'], row['runtime']))
            self.assertIn(c._view.draft, ('one', 'two'))
            self.assertEqual(row['title'], c._view.draft)
        self.assertLessEqual(sum(r.workspace == str(self.path) for r in c._pool.records.values()), 3)

    def test_image_restored_from_disk_and_prepared_for_actual_prompt(self):
        import json
        from PySide6.QtGui import QImage
        from PySide6.QtTest import QTest
        from PySide6.QtCore import Qt

        image = QImage(20, 20, QImage.Format_RGB32)
        image.fill(Qt.red)
        path = self.path / 'graphic.png'
        self.assertTrue(image.save(str(path)))
        c = self.controller
        self.assertTrue(c.addAttachments(json.dumps([path.as_uri()])))
        c.setDraft('image prompt')
        c.close()
        self.controller = c = Controller(ROOT)
        self.assertTrue(c.setWorkspace(str(self.path)))
        self.assertNotIn('data', c._view.attachments[0])
        with patch.object(c, '_command_pi', return_value=True) as command, \
                patch.object(c.gateway, 'supports_vision', return_value=True):
            self.assertTrue(c.send('image prompt'))
            for _ in range(100):
                if any(call.args[0] == 'prompt' for call in command.call_args_list):
                    break
                QTest.qWait(10)
            prompt = next(call for call in command.call_args_list if call.args[0] == 'prompt')
            self.assertTrue(prompt.kwargs['images'][0]['data'].startswith('iVBOR'))
            self.assertFalse(c._view.attachments)

    def test_restart_text_selection_and_attachments(self):
        c = self.controller
        file = self.path / 'note.txt'
        file.write_text('sample', encoding='utf8')
        import json
        self.assertTrue(c.addAttachments(json.dumps([QUrl.fromLocalFile(str(f)).toString()
                                                     for f in [file, self.path]])))
        old = c.composerSnapshot()
        with patch.object(c.store, 'save') as save:
            c.updateComposer(old['scopeKey'], old['generation'], '甲🙂乙𠮷', 1, 6, 24.5)
            save.assert_not_called()
        c.newSession()
        c.updateComposer(old['scopeKey'], old['generation'], 'late', 0, 0, 0)
        self.assertEqual(c._view.draft, '')
        c.close()
        self.controller = c = Controller(ROOT)
        self.assertTrue(c.setWorkspace(str(self.path)))
        restored = c.composerSnapshot()
        self.assertEqual([restored[k] for k in ('text', 'cursor', 'anchor', 'scrollY')],
                         ['甲🙂乙𠮷', 1, 6, 24.5])
        self.assertEqual([a['kind'] for a in c.attachments], ['file', 'folder'])
        self.assertNotIn('甲🙂乙𠮷', (c.store.directory / 'settings.json').read_text(encoding='utf8'))
