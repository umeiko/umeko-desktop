"""Context menus and tool rows of remote items act on the server path (offscreen QML)."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')

from PySide6.QtCore import Property, QMetaObject, QObject, QUrl, Slot
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow  # noqa: F401  (registers the window wrapper)
from PySide6.QtWidgets import QApplication

REMOTE_ITEM = {'kind': 'file', 'path': 'C:\\data\\cache\\remote-previews\\0123456789abcdef\\main.py', 'source': 'remote',
               'environment': 'dev-win', 'host': 'win-host', 'platform': 'windows', 'serverPath': 'C:\\work\\app\\src\\main.py',
               'display': 'win-host:C:\\work\\app\\src\\main.py'}


class FakeRemoteFiles(QObject):
    def __init__(self):
        super().__init__()
        self.calls = []

    @Slot('QVariantMap', result='QVariantMap')
    def describe(self, item):
        if item.get('source') == 'remote':
            return {'serverPath': item['serverPath'], 'display': item['display'], 'copyPath': item['serverPath']}
        if item.get('toolPath'):
            return {'serverPath': '/home/umeko-dev/app/' + item.get('rawPath', ''), 'display': 'dev-host:/home/umeko-dev/app/' + item.get('rawPath', '')}
        return {}

    @Slot('QVariantMap', result=bool)
    def attach(self, item):
        self.calls.append(('attach', item.get('serverPath')))
        return True

    @Slot('QVariantMap', result=str)
    def copyPath(self, item):
        self.calls.append(('copyPath', item.get('serverPath')))
        return item.get('serverPath', '')

    @Slot('QVariantMap', result=bool)
    def reveal(self, item):
        self.calls.append(('reveal', item.get('serverPath')))
        return True


class FakeBackend(QObject):
    """Only what MediaContextMenu, ToolHistory and Theme read from the controller."""

    def __init__(self, item, tools, files):
        super().__init__()
        self._values = {'language': 'zh', 'fontScale': 1.0, 'themeStyle': {'base': 'light', 'colors': {}},
                        'config': {'theme': 'light'}, 'item': item, 'tools': tools}
        self._files = files
        self.copied, self.revealed = [], []

    language = Property(str, lambda self: self._values['language'], constant=True)
    fontScale = Property(float, lambda self: self._values['fontScale'], constant=True)
    themeStyle = Property('QVariantMap', lambda self: self._values['themeStyle'], constant=True)
    config = Property('QVariantMap', lambda self: self._values['config'], constant=True)
    item = Property('QVariantMap', lambda self: self._values['item'], constant=True)
    tools = Property('QVariantList', lambda self: self._values['tools'], constant=True)
    remoteFiles = Property(QObject, lambda self: self._files, constant=True)

    @Slot(str)
    def copy(self, value):
        self.copied.append(value)

    @Slot(str, bool)
    def openChatboxPath(self, path, reveal):
        self.revealed.append(path)


class RemoteMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        from app.syntax_highlight import register_text_types
        register_text_types()

    def load(self, item, tools):
        self.files = FakeRemoteFiles()
        self.backend = FakeBackend(item, tools, self.files)
        self.engine = QQmlApplicationEngine()
        warnings = []
        self.engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))
        self.warnings = warnings
        self.engine.rootContext().setContextProperty('backend', self.backend)
        source = '''import QtQuick
import QtQuick.Controls
import "QML_DIRECTORY" as Umeko
ApplicationWindow {
    width: 500; height: 300; visible: true
    Umeko.MediaContextMenu { id: menu; objectName: "menu"; item: backend.item; itemKey: "k" }
    Column { width: 450; Umeko.ToolHistory { objectName: "history"; width: parent.width; tools: backend.tools; expansionState: ({expanded:true, details:({})}) } }
}'''.replace('QML_DIRECTORY', QUrl.fromLocalFile(str(ROOT / 'app/qml')).toString())
        self.engine.loadData(source.encode('utf-8'))
        self.assertTrue(self.engine.rootObjects(), '\n'.join(warnings))
        self.window = self.engine.rootObjects()[0]
        self.menu = self.window.findChild(QObject, 'menu')

    def item(self, name):
        def walk(node):
            if node.objectName() == name:
                return node
            for child in node.childItems():
                found = walk(child)
                if found is not None:
                    return found
            return None
        return walk(self.window.contentItem())

    def open_menu(self):
        QMetaObject.invokeMethod(self.menu, 'open')
        self.app.processEvents()

    def action(self, name):
        found = self.menu.findChild(QObject, name + '_k')
        self.assertIsNotNone(found, name)
        return found

    def test_remote_item_menu(self):
        self.load(REMOTE_ITEM, [])
        self.open_menu()
        self.assertTrue(self.action('copyChatbox').property('visible'))
        self.assertFalse(self.action('copyChatboxFile').property('visible'))
        self.assertEqual(self.action('revealChatbox').property('text'), '在文件树中定位')
        QMetaObject.invokeMethod(self.action('copyChatbox'), 'click')
        QMetaObject.invokeMethod(self.action('revealChatbox'), 'click')
        QMetaObject.invokeMethod(self.action('attachChatbox'), 'click')
        self.assertEqual(self.files.calls, [('copyPath', 'C:\\work\\app\\src\\main.py'), ('reveal', 'C:\\work\\app\\src\\main.py'),
                                            ('attach', 'C:\\work\\app\\src\\main.py')])
        self.assertEqual((self.backend.copied, self.backend.revealed), ([], []))

    def test_local_item_menu_unchanged(self):
        self.load({'kind': 'file', 'path': 'C:\\proj\\a.py'}, [])
        self.open_menu()
        self.assertTrue(self.action('copyChatboxFile').property('visible'))
        self.assertEqual(self.action('revealChatbox').property('text'), '在文件管理器中打开')
        QMetaObject.invokeMethod(self.action('copyChatbox'), 'click')
        QMetaObject.invokeMethod(self.action('revealChatbox'), 'click')
        self.assertEqual((self.backend.copied, self.backend.revealed, self.files.calls), (['C:\\proj\\a.py'], ['C:\\proj\\a.py'], []))

    def test_tool_row_label_uses_server_folder_name(self):
        tools = [
            {'id': 't1', 'name': 'ls', 'state': 'done', 'arguments': {'path': '.'}, 'path': '/home/umeko-dev/proj',
             'source': 'remote', 'environment': 'dev-linux', 'host': 'dev-host', 'platform': 'linux',
             'serverPath': '/home/umeko-dev/proj', 'display': 'dev-host:/home/umeko-dev/proj', 'result': ''},
            {'id': 't2', 'name': 'read', 'state': 'done', 'arguments': {'path': 'README.md'},
             'path': 'C:\\data\\remote-workspaces\\dev-linux\\proj-521234d2\\README.md', 'result': ''},
        ]
        self.load({}, tools)
        first = self.item('toolPath_t1')
        second = self.item('toolPath_t2')
        self.assertEqual(first.property('text'), 'proj')
        # An older row without source fields is mapped through the desktop.
        self.assertEqual(second.property('text'), 'README.md')


if __name__ == '__main__':
    unittest.main()
