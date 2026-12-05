"""Issue #267: quick launch must not silently fall back to the home directory.

When the configured default workspace cannot be created (here: a regular file
blocks the path), the quick launch entry stays on the start page: no instance is
created, no model request is sent, the draft is kept, and the user is asked to
pick another folder. After a valid folder is chosen, sending works normally.
"""
import json
import os
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

from app.storage import Store

ROOT = Path(__file__).resolve().parents[1]


class QuickLaunchDefaultFolderTests(unittest.TestCase):
    def _controller(self):
        from app.controller import Controller
        return Controller(ROOT)

    def test_unavailable_default_folder_keeps_start_page_then_recovers(self):
        with tempfile.TemporaryDirectory(prefix='umeko-launch-fallback-') as temp:
            home = Path(temp).resolve()
            data = home / 'profile'
            data.mkdir()
            # The acceptance setup: the default workspace path is a regular file,
            # so creating the directory fails.
            (data / 'workspace').write_text('blocked', encoding='utf-8')
            with unittest.mock.patch.dict(os.environ, {'UMEKO_DATA_DIR': str(data)}):
                store = Store()
                store.data['desktop']['coworkEnabled'] = True
                store.data['providers'] = [{'id': 'fixture', 'name': 'fixture', 'api': 'openai',
                                            'baseUrl': 'http://127.0.0.1:9/v1', 'key': '',
                                            'models': [{'upstream': 'fixture-model', 'alias': 'fixture-model',
                                                        'reasoning': False, 'input': ['text']}]}]
                store.data['selectedProvider'] = 'fixture'
                store.data['selectedModel'] = 'fixture-model'
                store.save()
                controller = self._controller()
                try:
                    backend = controller
                    cowork = controller.cowork
                    self.assertEqual(cowork.default_folder(), '')

                    toasts, sent = [], []
                    backend.toast.connect(toasts.append)
                    # Count model requests without any network: launch() ends with
                    # backend.send(text), so patch it and record the calls.
                    backend.send = lambda text: bool(sent.append(text)) or True

                    cowork.showOverview()
                    self.assertTrue(cowork.active)
                    deadline = time.monotonic() + 10
                    while (backend.kernelBusy or backend.sessionFiles.busy) and time.monotonic() < deadline:
                        time.sleep(0.05)

                    draft = cowork._empty_view
                    draft.draft, draft.attachments = '整理季度数据', [{'name': '销售明细.xlsx'}]

                    # First send with an unusable default folder: stays on the
                    # start page, keeps the input, asks for a folder.
                    self.assertFalse(cowork.launch('整理季度数据'))
                    self.assertEqual(sent, [])
                    self.assertEqual(cowork.profiles, {})
                    self.assertIs(backend._view, cowork._empty_view)
                    self.assertEqual(draft.draft, '整理季度数据')
                    self.assertEqual(len(draft.attachments), 1)
                    self.assertTrue(any('默认工作目录不可用' in t or 'default working folder is unavailable' in t
                                        for t in toasts), toasts)

                    # Choose a valid folder and send again: exactly one request,
                    # and the task runs in the chosen folder.
                    valid = home / 'work'
                    valid.mkdir()
                    cowork.selectLaunchFolder(str(valid))
                    self.assertTrue(cowork.launch('整理季度数据'))
                    self.assertEqual(sent, ['整理季度数据'])
                    self.assertEqual(backend._view.workspace, str(valid))
                    profiles = list(cowork.profiles.values())
                    self.assertEqual(len(profiles), 1)
                    self.assertEqual(profiles[0]['workspace'], str(valid))
                finally:
                    controller.close()

    def test_default_folder_creates_and_returns_the_directory(self):
        with tempfile.TemporaryDirectory(prefix='umeko-launch-default-') as temp:
            data = Path(temp).resolve() / 'profile'
            data.mkdir()
            with unittest.mock.patch.dict(os.environ, {'UMEKO_DATA_DIR': str(data)}):
                store = Store()
                store.data['desktop']['coworkEnabled'] = True
                store.save()
                controller = self._controller()
                try:
                    folder = controller.cowork.default_folder()
                    self.assertEqual(folder, str((data / 'workspace').resolve()))
                    self.assertTrue((data / 'workspace').is_dir())
                finally:
                    controller.close()


if __name__ == '__main__':
    unittest.main()
