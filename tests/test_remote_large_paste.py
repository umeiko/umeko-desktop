"""Large pasted text in a remote project (upstream f0b2ef02).

A paste of 2000 characters or 79 lines is saved as ``clipboard-*.txt`` on this
computer and attached like any other local file. In a remote project that file
must be uploaded to the server attachment folder like other local files, so the
model gets a server path, and nothing is written into the server project.
Covers the main composer (``Controller.pasteAttachments``) and the pane
composers (``Controller.pastePaneAttachments`` then ``SideChat.addAttachments``),
running the real controller and side chat code against a fake remote service.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_remote_attachments import LINUX, WINDOWS, Base, FakeController, wait_until  # noqa: E402

from PySide6.QtCore import QMimeData  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.controller import Controller  # noqa: E402
from app.message_attachments import attachment_prompt  # noqa: E402
from app.side_chat import SideChat, SideState  # noqa: E402

LARGE_TEXT = ''.join(f'line {index}: 远程项目粘贴\r\n' for index in range(120))


class PasteController(FakeController):
    """The fake remote controller with the real paste and attachment code of ``Controller``."""
    pasteAttachments = Controller.pasteAttachments
    pastePaneAttachments = Controller.pastePaneAttachments
    _paste_attachments = Controller._paste_attachments
    addAttachments = Controller.addAttachments
    _file_attachment = Controller._file_attachment

    def __init__(self, directory, remote):
        super().__init__(directory, remote)
        self._cowork = SimpleNamespace(image_paths_only=lambda record: False)
        self._desktop_plugins = None


def put_text(text):
    mime = QMimeData()
    mime.setText(text)
    QApplication.clipboard().setMimeData(mime)


class LargePasteTests(Base):
    def controller(self, remote=LINUX):
        controller = PasteController(self.folder, remote)
        self.addCleanup(lambda: getattr(controller, '_remote_attachment_service', None)
                        and controller._remote_attachment_service.close())
        self.addCleanup(lambda: QApplication.clipboard().clear())
        return controller

    def assert_uploaded(self, controller, items, remote):
        """One clipboard attachment, uploaded to the server attachment folder, never into the project."""
        self.assertTrue(wait_until(self.app, lambda: items and not items[0].get('uploading')))
        self.assertEqual(len(items), 1)
        item = items[0]
        server = item['path']
        uploads = [call for call in controller._remote_service.calls if call['op'] == 'upload']
        self.assertEqual(len(uploads), 1)
        local = Path(uploads[0]['localPath'])
        self.assertTrue(local.name.startswith('clipboard-') and local.suffix == '.txt', local)
        self.assertEqual(local.parent, controller.store.directory / 'attachments')
        self.assertEqual(item['localPath'], str(local))
        self.assertEqual((item['source'], item['serverPath'], item['name']), ('remote', server, local.name))
        home = '/home/umeko-dev' if remote is LINUX else 'D:\\home\\pc'
        separator = '/' if remote is LINUX else '\\'
        folder = separator.join([home, '.local', 'share', 'umeko', 'attachments', ''])
        self.assertTrue(server.startswith(folder) and server.endswith(separator + local.name), server)
        # The server has the pasted text byte for byte, with its line endings; nothing in the project.
        self.assertEqual(controller._remote_service.files, {server: LARGE_TEXT.encode('utf-8')})
        self.assertFalse(any(path.startswith(remote['remotePath']) for path in controller._remote_service.files))
        self.assertEqual(attachment_prompt('看看这个', items).splitlines()[-1], '- file: ' + server)
        return local

    def test_main_composer_paste_uploads_the_text_file(self):
        controller = self.controller()
        put_text(LARGE_TEXT)
        self.assertTrue(controller.pasteAttachments())
        items = controller._view.attachments
        self.assertTrue(items and items[0].get('uploading'), items)  # send waits for the upload
        local = self.assert_uploaded(controller, items, LINUX)
        self.assertTrue(local.is_file())  # the local copy stays, like any attached local file

    def test_windows_server_gets_the_text_file_in_its_attachment_folder(self):
        controller = self.controller(WINDOWS)
        put_text(LARGE_TEXT)
        self.assertTrue(controller.pasteAttachments())
        self.assert_uploaded(controller, controller._view.attachments, WINDOWS)

    def test_pane_composer_paste_uploads_through_the_side_chat(self):
        controller = self.controller()
        state = SideState()
        changed = []
        side = SimpleNamespace(controller=controller, available=lambda record: True,
                               _state=lambda record: state, changed=SimpleNamespace(emit=lambda: changed.append(1)))
        put_text(LARGE_TEXT)
        paste = controller.pastePaneAttachments()
        self.assertTrue(paste['handled'])
        self.assertEqual(len(paste['urls']), 1)
        # PaneChatComposer.filesRequested -> SidePane.acceptChatFiles -> side_chat.addAttachments
        self.assertTrue(SideChat.addAttachments(side, json.dumps(paste['urls'])))
        self.assertTrue(state.attachments[0].get('uploading'))
        self.assert_uploaded(controller, state.attachments, LINUX)
        self.assertEqual(controller._view.attachments, [])  # the main composer is untouched
        self.assertTrue(changed)

    def test_pane_composer_paste_uploads_through_the_subagent_pane(self):
        from app.subagents import Subagents
        controller = self.controller()
        record = controller._view
        pane = SimpleNamespace(controller=controller, owner=record, selected_id='subagent:1', _attachments={},
                               contextChanged=SimpleNamespace(emit=lambda: None))
        put_text(LARGE_TEXT)
        paste = controller.pastePaneAttachments()
        # PaneChatComposer.filesRequested -> SubagentPane.acceptChatFiles -> subagents.addAttachments
        self.assertTrue(Subagents.addAttachments(pane, json.dumps(paste['urls'])))
        items = pane._attachments[(record.key, 'subagent:1')]
        self.assertTrue(items[0].get('uploading'))
        self.assert_uploaded(controller, items, LINUX)

    def test_short_paste_stays_inline_and_local_projects_keep_the_local_file(self):
        controller = self.controller()
        put_text('short text')
        self.assertFalse(controller.pasteAttachments())
        self.assertEqual(controller._remote_service.calls, [])
        local = self.controller(remote=None)
        put_text(LARGE_TEXT)
        self.assertTrue(local.pasteAttachments())
        item = local._view.attachments[0]
        self.assertTrue(Path(item['path']).is_file() and 'uploading' not in item and 'source' not in item)
        self.assertEqual(local._remote_service.calls, [])


if __name__ == '__main__':
    unittest.main()
