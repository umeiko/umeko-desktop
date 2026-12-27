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

from PySide6.QtCore import Property, QMetaObject, QObject, QPointF, Qt, QUrl, Slot
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow  # noqa: F401  (registers the window wrapper)
from PySide6.QtTest import QTest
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

    def load(self, item, tools, *, attachments=False):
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
    property string previewed: ""
    function previewChatImage(item) { previewed = item.path }
    CONTENT
}'''.replace('QML_DIRECTORY', QUrl.fromLocalFile(str(ROOT / 'app/qml')).toString())
        content = '''
    Umeko.UserMessageBody { objectName: "body"; x: 40; y: 32; width: 450; height: implicitHeight
        messageIndex: 3; attachments: backend.tools }
''' if attachments else '''
    Umeko.MediaContextMenu { id: menu; objectName: "menu"; item: backend.item; itemKey: "k" }
    Column { width: 450; Umeko.ToolHistory { objectName: "history"; width: parent.width; tools: backend.tools; expansionState: ({expanded:true, details:({})}) } }
'''
        source = source.replace('CONTENT', content)
        self.engine.loadData(source.encode('utf-8'))
        self.assertTrue(self.engine.rootObjects(), '\n'.join(warnings))
        self.window = self.engine.rootObjects()[0]
        self.menu = self.window.findChild(QObject, 'menu')
        self.app.processEvents()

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

    def test_attachment_menu_created_once_at_click_and_destroyed_with_chip(self):
        self.load({}, [dict(kind='file', name='example.txt', path='C:/example.txt'),
                       dict(kind='terminal', name='Terminal')], attachments=True)
        chip = self.item('userAttachment_3_0')
        terminal = self.item('userAttachment_3_1')
        action = 'attachChatbox_user_3_0'
        self.assertIsNone(chip.findChild(QObject, action))
        QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, chip.mapToScene(QPointF(8, 8)).toPoint())
        self.assertEqual(self.window.property('previewed'), 'C:/example.txt')
        self.assertIsNone(chip.findChild(QObject, action))
        QTest.mouseClick(self.window, Qt.RightButton, Qt.NoModifier, terminal.mapToScene(QPointF(8, 8)).toPoint())
        self.assertIsNone(terminal.findChild(QObject, 'attachChatbox_user_3_1'))
        menu = None
        for x in (6, 20):
            QTest.mouseClick(self.window, Qt.RightButton, Qt.NoModifier, chip.mapToScene(QPointF(x, 9)).toPoint())
            self.app.processEvents()
            actions = chip.findChildren(QObject, action)
            self.assertEqual(len(actions), 1)
            if menu is None:
                menu = actions[0].parent()
            self.assertIs(actions[0].parent(), menu)
            self.assertTrue(menu.property('opened'))
            self.assertAlmostEqual(menu.property('x'), x, delta=1)
            self.assertAlmostEqual(menu.property('y'), 9, delta=1)
            items = [a for a in menu.findChildren(QObject) if a.objectName().endswith('_user_3_0')]
            self.assertEqual(len(items), 7)
            self.assertEqual([a.property('text') for a in items if a.property('visible') and a.property('enabled')],
                             ['附加到聊天', '复制', '复制路径', '在文件管理器中打开'])
            if x == 6:
                QTest.keyClick(self.window, Qt.Key_Escape)
                self.app.processEvents()
                self.assertFalse(menu.property('visible'))
        destroyed = []
        menu.destroyed.connect(lambda: destroyed.append(True))
        self.item('body').setProperty('attachments', [])
        QTest.qWait(20)
        self.assertTrue(destroyed)
        self.assertEqual(self.warnings, [])

    def test_attachment_keyboard_menu_preserves_remote_actions(self):
        self.load({}, [dict(REMOTE_ITEM, name='main.py')], attachments=True)
        hit = self.item('openUserAttachment_3_0')
        self.assertTrue(hit.property('activeFocusOnTab'))
        for key, modifiers in [(Qt.Key_Menu, Qt.NoModifier), (Qt.Key_F10, Qt.ShiftModifier)]:
            hit.forceActiveFocus()
            QTest.keyClick(self.window, key, modifiers)
            self.app.processEvents()
            copy = self.item('copyChatbox_user_3_0')
            self.assertTrue(copy.isVisible())
            menu = copy.parent()
            self.assertFalse(menu.findChild(QObject, 'copyChatboxFile_user_3_0').property('visible'))
            self.assertEqual(self.item('revealChatbox_user_3_0').property('text'), '在文件树中定位')
            QTest.keyClick(self.window, Qt.Key_Down)
            QTest.keyClick(self.window, Qt.Key_Down)
            self.assertTrue(copy.property('highlighted'))
            QTest.keyClick(self.window, Qt.Key_Return)
            self.app.processEvents()
            self.assertFalse(menu.property('visible'))
        self.assertEqual(self.files.calls, [('copyPath', REMOTE_ITEM['serverPath'])] * 2)
        self.assertEqual(self.warnings, [])

    def test_web_attachment_uses_live_message_key_and_url(self):
        url = 'https://example.invalid/page'
        self.load({}, [dict(kind='web', name='Page', path=url, url=url)], attachments=True)
        hit = self.item('openUserAttachment_3_0')
        QTest.mouseClick(self.window, Qt.RightButton, Qt.NoModifier, hit.mapToScene(QPointF(8, 8)).toPoint())
        self.app.processEvents()
        self.item('body').setProperty('messageIndex', 4)
        copy = self.item('copyChatboxUrl_user_4_0')
        menu = copy.parent()
        self.assertEqual([a.property('text') for a in menu.findChildren(QObject)
                          if a.objectName().endswith('_user_4_0') and a.property('visible')],
                         ['打开', '复制网址', '附加到聊天'])
        QMetaObject.invokeMethod(copy, 'click')
        self.assertEqual(self.backend.copied, [url])
        self.assertEqual(self.warnings, [])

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
