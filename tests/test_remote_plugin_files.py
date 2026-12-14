"""File tree, version control and change review on remote projects.

Plugin scripts run with a fake context (no host process); the QML pages load
offscreen with a fake plugin bridge. Local projects keep their entries.
"""
from __future__ import annotations

import importlib
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'plugin-runtime'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
os.environ['QT_QUICK_CONTROLS_STYLE'] = 'Basic'

from umeko_plugin_sdk import PluginError  # noqa: E402

LINUX = {'environment': 'dev-linux', 'host': 'dev-linux', 'platform': 'linux', 'remotePath': '/home/umeko-dev/proj'}
WINDOWS = {'environment': 'dev-win', 'host': 'dev-win', 'platform': 'windows', 'remotePath': 'D:\\work\\proj'}


def load_plugin(name):
    """Import ``umeko-plugins/<name>/scripts/plugin.py`` as its own package (relative imports work)."""
    package = 'remote_test_' + name.replace('-', '_')
    if package not in sys.modules:
        module = types.ModuleType(package)
        module.__path__ = [str(ROOT / 'umeko-plugins' / name / 'scripts')]
        sys.modules[package] = module
    return importlib.import_module(package + '.plugin')


class FakeContext:
    def __init__(self, remote=None, workspace='', permissions=None, state_dir=None):
        self.session = {'token': 'token-1', 'id': 'session-1', 'workspace': workspace,
                        **({'remoteWorkspace': dict(remote)} if remote else {})}
        self.request_session = {}
        self.permissions = permissions or ['workspace.read', 'workspace.write', 'session.write', 'git.read', 'git.write', 'process.execute']
        self.config = {}
        self.events, self.published, self.notices, self.previews = [], [], [], []
        self.state_dir = Path(state_dir or tempfile.mkdtemp(prefix='umeko-plugin-state-'))
        self.cancelled = types.SimpleNamespace(is_set=lambda: False)

    @property
    def remote_workspace(self):
        raw = (self.request_session or self.session).get('remoteWorkspace')
        return dict(raw) if raw else None

    @property
    def is_remote(self):
        return self.remote_workspace is not None

    def require(self, permission):
        if permission not in self.permissions:
            raise PluginError('Plugin permission is required: ' + permission)

    def capture_session(self):
        source = self.request_session or self.session
        return {key: source.get(key, '') for key in ('token', 'id', 'workspace')}

    def emit(self, value):
        self.events.append(value)

    def publish(self, topic, data, *, session=None):
        self.published.append((topic, data))

    def notify(self, message):
        self.notices.append(message)

    def workspace_preview_file(self, path, **_):
        self.previews.append(path)
        return {'localPath': str(Path(tempfile.gettempdir()) / 'preview.txt')}

    def workspace_stat(self, path, **_):
        return {'exists': True}


class FileTreeScriptTests(unittest.TestCase):
    def plugin(self, remote):
        context = FakeContext(remote, workspace=tempfile.gettempdir())
        return load_plugin('file-tree').create_plugin(context), context

    def test_attach_sends_the_project_path_without_downloading(self):
        plugin, context = self.plugin(LINUX)
        self.assertEqual(plugin.handle('attach', {'path': 'docs/设计 说明.md'}), {'attached': True})
        self.assertEqual(context.previews, [])
        self.assertEqual(context.events, [{'event': 'session.attach', 'arguments': {
            'relative': 'docs/设计 说明.md', 'session': {'token': 'token-1', 'id': 'session-1', 'workspace': tempfile.gettempdir()}}}])

    def test_open_default_and_open_with_ask_the_host_for_a_full_copy(self):
        plugin, context = self.plugin(WINDOWS)
        plugin.handle('openDefault', {'path': 'docs/report.docx'})
        plugin.handle('openWith', {'path': 'docs/report.docx'})
        self.assertEqual(context.previews, [])
        self.assertEqual([(event['event'], event['arguments']['relative'], event['arguments']['mode']) for event in context.events],
                         [('remote.open', 'docs/report.docx', 'default'), ('remote.open', 'docs/report.docx', 'openWith')])

    def test_preview_returns_at_once_and_leaves_the_read_to_the_host(self):
        # A read inside the plugin call ends with the 20 s plugin timeout on a
        # slow connection; the host reads in the background instead.
        plugin, context = self.plugin(LINUX)
        self.assertEqual(plugin.handle('preview', {'path': 'logs/big 15mib.log'}), {'opened': True})
        self.assertEqual(context.previews, [])
        self.assertEqual(context.events, [{'event': 'remote.preview', 'arguments': {
            'relative': 'logs/big 15mib.log', 'session': context.capture_session()}}])

    def test_reveal_selects_in_the_tree_and_copy_path_uses_server_separators(self):
        plugin, context = self.plugin(WINDOWS)
        plugin.handle('reveal', {'path': 'src/main.py'})
        self.assertEqual(context.published, [('file.select', {'path': 'src/main.py'})])
        self.assertEqual(context.notices, [])
        self.assertEqual(plugin.handle('copyPath', {'path': 'src/main.py'}), {'path': 'D:\\work\\proj\\src\\main.py'})
        linux, _ = self.plugin(LINUX)
        self.assertEqual(linux.handle('copyPath', {'path': 'src/main.py'}), {'path': '/home/umeko-dev/proj/src/main.py'})

    def test_paths_outside_the_project_are_refused(self):
        plugin, context = self.plugin(LINUX)
        for path in ('../x', '/etc/passwd'):
            with self.assertRaises(PluginError):
                plugin.handle('attach', {'path': path})
        self.assertEqual(context.events, [])


class GitViewerScriptTests(unittest.TestCase):
    def plugin(self, remote):
        context = FakeContext(remote, workspace=tempfile.gettempdir())
        return load_plugin('git-viewer').create_plugin(context), context

    def test_remote_attach_and_reveal_in_file_tree(self):
        plugin, context = self.plugin(LINUX)
        plugin.handle('attach', {'path': 'README.md'})
        plugin.handle('explorer', {'path': 'src/main.py'})
        self.assertEqual(context.previews, [])
        self.assertEqual([(event['event'], event['arguments']) for event in context.events], [
            ('session.attach', {'relative': 'README.md', 'session': context.capture_session()}),
            ('explorer.reveal', {'path': 'src/main.py', 'session': context.capture_session()}),
        ])
        self.assertEqual(context.published, [])

    def test_windows_remote_path_uses_one_separator(self):
        plugin, context = self.plugin(WINDOWS)
        plugin.handle('reveal', {'path': 'docs/README.md'})
        self.assertEqual(context.notices, ['远程文件：D:\\work\\proj\\docs\\README.md'])


class ChangeReviewScriptTests(unittest.TestCase):
    def plugin(self, remote):
        context = FakeContext(remote, workspace=tempfile.gettempdir())
        plugin = load_plugin('change-review').create_plugin(context)
        entries = {'entries': [{'path': 'src/main.py'}, {'path': 'README.md'}], 'loopId': ''}
        plugin.key = lambda: ('token-1', tempfile.gettempdir())
        plugin.selected = lambda arguments, key: entries
        return plugin, context

    def test_remote_attach_and_reveal_never_use_the_local_mirror(self):
        plugin, context = self.plugin(LINUX)
        plugin.handle('attach', {'path': 'src/main.py'})
        plugin.handle('reveal', {'path': 'README.md'})
        plugin.handle('explorer', {'path': 'src/main.py'})
        self.assertEqual([(event['event'], event['arguments']) for event in context.events], [
            ('session.attach', {'relative': 'src/main.py', 'session': context.capture_session()}),
            ('explorer.reveal', {'path': 'README.md', 'session': context.capture_session()}),
            ('explorer.reveal', {'path': 'src/main.py', 'session': context.capture_session()}),
        ])

    def test_only_changed_files_are_accepted(self):
        plugin, context = self.plugin(LINUX)
        with self.assertRaises(PluginError):
            plugin.handle('attach', {'path': 'other.py'})
        self.assertEqual(context.events, [])


class PluginPageTests(unittest.TestCase):
    """The real QML pages with a fake bridge."""

    @classmethod
    def setUpClass(cls):
        from test_preview_channel import qt_application
        cls.app = qt_application()

    def page(self, source, remote, extra=''):
        from PySide6.QtCore import QUrl
        from PySide6.QtQml import QQmlApplicationEngine
        import shiboken6
        engine = QQmlApplicationEngine()
        warnings = []
        engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))
        session = ('{token:"token-1", workspace:"C:/mirror/proj", remoteWorkspace:%s}' % (
            '{environment:"%(environment)s", host:"%(host)s", platform:"%(platform)s", remotePath:"%(remotePath)s"}'
            % {key: value.replace('\\', '\\\\') for key, value in remote.items()}) if remote else '{token:"token-1", workspace:"C:/mirror/proj"}')
        qml = '''
import QtQuick
import QtQuick.Controls
ApplicationWindow {
    id: win
    width: 600; height: 500; visible: true
    property var page: null
    property var copied: []
    QtObject {
        id: bridge
        property var session: (%s)
        property var colors: ({bg:"#fff",surface:"#fff",ink:"#000",muted:"#666",line:"#ccc",hover:"#eee",accent:"#08f",accentBg:"#def",danger:"#c00",dark:false})
        property real scale: 1
        property string language: "zh"
        property var config: ({})
        property string revealPath: ""
        property bool active: true
        signal response(string request, var value)
        signal event(string topic, var data)
        signal configSaved(string request, var value)
        function call(method, args) { return "request-" + method }
        function saveConfig(value) { return "" }
        function copyText(text) { win.copied = win.copied.concat([text]) }
    }
    Component.onCompleted: {
        const component = Qt.createComponent("%s")
        if (component.status !== Component.Ready) console.warn(component.errorString())
        page = component.createObject(win.contentItem, Object.assign({sdk: bridge}, %s))
    }
}
''' % (session, QUrl.fromLocalFile(str(ROOT / source)).toString(), extra or '{}')
        engine.loadData(qml.encode('utf-8'), QUrl.fromLocalFile(str(ROOT / 'tests' / 'RemotePluginHarness.qml')))
        roots = engine.rootObjects()
        self.assertTrue(roots, '\n'.join(warnings))
        window = roots[0]
        self.app.processEvents()
        page = window.property('page')
        self.assertIsNotNone(page, '\n'.join(warnings))

        def close():
            window.close()
            shiboken6.delete(engine)
        self.addCleanup(close)
        return window, page, warnings

    def open_menu(self, menu):
        from PySide6.QtCore import QMetaObject
        QMetaObject.invokeMethod(menu, 'open')
        for _ in range(3):
            self.app.processEvents()
        self.assertTrue(menu.property('opened') or menu.property('visible'))

    def child(self, page, name):
        from PySide6.QtCore import QObject
        found = page.findChild(QObject, name)
        self.assertIsNotNone(found, name)
        return found

    def test_file_tree_menu_hides_local_only_entries_for_remote_projects(self):
        from PySide6.QtCore import QMetaObject, Q_ARG, Q_RETURN_ARG
        for remote in (None, LINUX, WINDOWS):
            with self.subTest(remote=remote and remote['environment']):
                _, page, warnings = self.page('umeko-plugins/file-tree/qml/Main.qml', remote)
                self.open_menu(self.child(page, 'fileManagerContextMenu'))
                for name in ('fileManagerReveal', 'fileManagerCut', 'fileManagerCopy'):
                    self.assertEqual(self.child(page, name).property('visible'), remote is None, name)
                for name in ('fileManagerCopyPath', 'fileManagerCopyRelativePath', 'fileManagerPreview'):
                    self.assertTrue(self.child(page, name).property('visible'), name)
                relative = QMetaObject.invokeMethod(page, 'relativePath', Q_RETURN_ARG('QVariant'), Q_ARG('QVariant', 'src/a b/主.py'))
                self.assertEqual(relative, 'src\\a b\\主.py' if remote is WINDOWS else 'src/a b/主.py')
                expected_tip = {None: 'C:/mirror/proj', id(LINUX): 'dev-linux:/home/umeko-dev/proj', id(WINDOWS): 'dev-win:D:\\work\\proj'}
                self.assertEqual(page.property('rootTooltip'), expected_tip[id(remote) if remote else None])
                self.assertEqual([line for line in warnings if 'file-tree' in line], [])

    def test_file_tree_root_tooltip_appears_on_mouse_hover(self):
        # The header MouseArea needs hoverEnabled: without it containsMouse is
        # only true while a button is pressed, so hovering showed no tooltip.
        import time
        from PySide6.QtCore import QObject, QPoint, QPointF
        from PySide6.QtQuick import QQuickItem
        from PySide6.QtTest import QTest
        for remote, expected in ((LINUX, 'dev-linux:/home/umeko-dev/proj'), (WINDOWS, 'dev-win:D:\\work\\proj'), (None, 'C:/mirror/proj')):
            with self.subTest(remote=remote and remote['environment']):
                window, page, _ = self.page('umeko-plugins/file-tree/qml/Main.qml', remote)
                header = page.findChild(QQuickItem, 'fileTreeRootHeader')
                self.assertIsNotNone(header)
                self.assertTrue(header.property('hoverEnabled'))
                point = header.mapToScene(QPointF(header.width() / 2, header.height() / 2)).toPoint()
                QTest.mouseMove(window, QPoint(point.x() - 1, point.y()))
                QTest.mouseMove(window, point)
                deadline = time.monotonic() + 3
                tips = []
                while time.monotonic() < deadline and not tips:
                    self.app.processEvents()
                    tips = [item for item in window.findChildren(QObject)
                            if 'ToolTip' in item.metaObject().className() and item.property('visible')]
                    time.sleep(0.02)
                self.assertTrue(header.property('containsMouse'))
                self.assertEqual([tip.property('text') for tip in tips], [expected])
                QTest.mouseMove(window, QPoint(2, window.height() - 2))
                for _ in range(5):
                    self.app.processEvents()

    def test_version_control_menu_hides_reveal_for_remote_items_only(self):
        for remote in (None, LINUX):
            with self.subTest(remote=bool(remote)):
                _, menu, _ = self.page('umeko-plugins/git-viewer/qml/FileContextMenu.qml', remote)
                self.open_menu(menu)
                self.assertEqual(self.child(menu, 'gitContextReveal').property('visible'), remote is None)
                self.assertTrue(self.child(menu, 'gitContextExplorer').property('visible'))
                self.assertTrue(self.child(menu, 'gitContextAttach').property('visible'))


if __name__ == '__main__':
    unittest.main()
