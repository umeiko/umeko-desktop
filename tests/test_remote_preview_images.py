"""Images previewed from a remote project keep their server identity.

The file tree reads a server image into ``cache/remote-previews``; the window
then asks ``chatboxFileInfo`` about that cache file and opens it in the image
viewer. The viewer title and its menu must name the server file, and a copy
cut at the preview limit must never reach the viewer.
"""
from __future__ import annotations

import base64
import os
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QBuffer, QByteArray, QIODevice  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402

from app import remote_open, remote_previews  # noqa: E402
from app.controller import Controller  # noqa: E402
from app.workspace_executor import MAX_PREVIEW_BYTES  # noqa: E402
from test_remote_attachments import LINUX, WINDOWS, Base, FakeService, wait_until  # noqa: E402


def png_bytes(width=4, height=3) -> bytes:
    image = QImage(width, height, QImage.Format_RGB32)
    image.fill(0x3366cc)
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, 'PNG')
    buffer.close()
    return bytes(data)


class StatService(FakeService):
    def call(self, method, params, timeout=60.0):
        if params['op'] == 'stat':
            self.calls.append(dict(params, timeout=timeout))
            data = self.files.get(params['path'])
            if data is None:
                return {'ok': True, 'exists': False, 'path': params['path']}
            return {'ok': True, 'exists': True, 'path': params['path'], 'size': len(data), 'isFile': True}
        return super().call(method, params, timeout)


class Plugins:
    def __init__(self):
        self._session = {'token': 't1'}
        self.revealed = []

    def revealServerPath(self, path):
        self.revealed.append(path)
        return True


class ImageBase(Base):
    def setUp(self):
        super().setUp()
        self.c = self.controller()
        self.c._remote_service = StatService()
        self.c._desktop_plugins = Plugins()
        self.documents, self.opened = [], []
        self.c.widgetDocumentRequested.connect(lambda *values: self.documents.append(values))
        original = remote_open.QDesktopServices.openUrl
        remote_open.QDesktopServices.openUrl = staticmethod(lambda url: self.opened.append(url.toLocalFile()) or True)
        self.addCleanup(lambda: setattr(remote_open.QDesktopServices, 'openUrl', original))
        self.service = remote_open.service(self.c)
        self.addCleanup(self.service.close)

    def preview(self, server, data):
        self.c._remote_service.files[server] = data
        self.service.preview(LINUX, server, 'file-tree', 't1')
        self.assertTrue(wait_until(self.app, lambda: self.documents or self.opened or not self.service._jobs))


class ChatboxFileInfoTests(ImageBase):
    def test_previewed_server_image_reports_its_server_file(self):
        server = '/home/umeko-dev/proj/img/plot.png'
        self.preview(server, png_bytes())
        path = self.documents[0][0]
        info = Controller.chatboxFileInfo(None, path)
        self.assertEqual({key: info[key] for key in ('kind', 'preview', 'source', 'environment', 'host', 'platform',
                                                     'serverPath', 'display', 'copyPath', 'truncated')},
                         {'kind': 'image', 'preview': True, 'source': 'remote', 'environment': 'dev-linux',
                          'host': 'dev-linux', 'platform': 'linux', 'serverPath': server,
                          'display': 'dev-linux:' + server, 'copyPath': server, 'truncated': False})
        self.assertEqual(info['path'], path)  # the viewer still loads the local copy

    def test_windows_server_path_is_copied_with_backslashes(self):
        local = self.folder / 'copy.png'
        local.write_bytes(png_bytes())
        remote_previews.remember(local, WINDOWS, 'D:/work/proj/a.png', display='dev-win:D:/work/proj/a.png',
                                 truncated=False, size=local.stat().st_size)
        info = Controller.chatboxFileInfo(None, str(local))
        self.assertEqual((info['platform'], info['copyPath'], info['display']),
                         ('windows', 'D:\\work\\proj\\a.png', 'dev-win:D:/work/proj/a.png'))

    def test_cut_image_copy_is_not_previewable_and_says_why(self):
        local = self.folder / 'cut.png'
        local.write_bytes(png_bytes())
        remote_previews.remember(local, LINUX, '/home/umeko-dev/proj/huge.png', display='dev-linux:/home/umeko-dev/proj/huge.png',
                                 truncated=True, size=MAX_PREVIEW_BYTES + 1)
        info = Controller.chatboxFileInfo(None, str(local))
        self.assertEqual((info['kind'], info['preview'], info['previewNote'], info['serverPath']),
                         ('image', False, remote_previews.TRUNCATED_IMAGE_TEXT, '/home/umeko-dev/proj/huge.png'))
        self.assertEqual(MAX_PREVIEW_BYTES, 10 * 1024 * 1024)  # the message names this limit

    def test_local_files_are_unchanged(self):
        local = self.folder / 'local.png'
        local.write_bytes(png_bytes())
        info = Controller.chatboxFileInfo(None, str(local))
        self.assertEqual((info['kind'], info['preview']), ('image', True))
        self.assertNotIn('serverPath', info)
        self.assertNotIn('source', info)


class LargeImageTests(ImageBase):
    def test_image_over_the_preview_limit_is_downloaded_whole_not_sent_to_the_viewer(self):
        server = '/home/umeko-dev/proj/img/huge.png'
        data = png_bytes() + b'\0' * (MAX_PREVIEW_BYTES + 10)
        self.preview(server, data)
        self.assertTrue(wait_until(self.app, lambda: len(self.opened) == 1))
        self.assertEqual(self.documents, [])
        self.assertEqual(Path(self.opened[0]).read_bytes(), data)
        reads = [call for call in self.c._remote_service.calls if call['op'] == 'readFile']
        self.assertTrue(all(call.get('offset', 0) or call['maxBytes'] != MAX_PREVIEW_BYTES for call in reads), reads)
        self.assertIn(remote_open.COPY_NOTICE, self.c.toasts)

    def test_image_that_grew_after_the_size_check_is_still_not_sent_cut(self):
        server = '/home/umeko-dev/proj/img/growing.png'
        data = png_bytes() + b'\0' * (MAX_PREVIEW_BYTES + 10)
        self.c._remote_service = FakeService()  # no size known before the read: the cut read is detected instead
        self.c._remote_service.stat_size = False
        self.preview(server, data)
        self.assertTrue(wait_until(self.app, lambda: len(self.opened) == 1))
        self.assertEqual(self.documents, [])
        self.assertEqual(Path(self.opened[0]).read_bytes(), data)

    def test_small_image_and_large_text_keep_the_preview(self):
        self.preview('/home/umeko-dev/proj/a.png', png_bytes())
        self.assertEqual(len(self.documents), 1)
        self.documents.clear()
        self.preview('/home/umeko-dev/proj/big.md', b'# a\n' * (3 * 1024 * 1024))
        self.assertEqual(len(self.documents), 1)
        self.assertTrue(remote_previews.lookup(self.documents[0][0])['truncated'])
        self.assertEqual(self.opened, [])


class CopyMenuTests(ImageBase):
    """The chat image menu on a server copy acts on the server file."""

    def copy(self):
        server = '/home/umeko-dev/proj/img/plot.png'
        self.preview(server, png_bytes())
        return server, self.documents[0][0]

    def test_reveal_selects_the_server_file_in_the_file_tree(self):
        server, path = self.copy()
        Controller.openChatboxPath(self.c, path, True)
        self.assertEqual(self.c._desktop_plugins.revealed, [server])

    def test_open_downloads_the_whole_server_file(self):
        server, path = self.copy()
        Controller.openChatboxPath(self.c, path, False)
        self.assertTrue(wait_until(self.app, lambda: len(self.opened) == 1))
        self.assertNotEqual(os.path.normcase(self.opened[0]), os.path.normcase(path))
        self.assertIn(remote_open.COPY_NOTICE, self.c.toasts)

    def test_attach_uses_the_server_path_without_upload(self):
        server, path = self.copy()
        Controller.attachChatboxFile(self.c, path)
        self.assertEqual([(item['path'], item['source']) for item in self.c._view.attachments], [(server, 'remote')])
        self.assertEqual([call for call in self.c._remote_service.calls if call['op'] == 'upload'], [])


if __name__ == '__main__':
    import unittest
    unittest.main()
