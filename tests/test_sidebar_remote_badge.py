"""Real offscreen app: remote project rows carry a link badge inside the folder
icon box, a hover tip and screen reader text with host and server path; local
rows are unchanged. The project menu offers the file tree and the remote copy
path. No SSH, Pi process or desktop input is used."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class SidebarRemoteBadgeTests(unittest.TestCase):
    def test_remote_project_rows_show_the_link_badge(self):
        for scale, style in (('1', 'color'), ('1.5', 'color'), ('1', 'line'), ('1.5', 'line')):
            with self.subTest(scale=scale, style=style), tempfile.TemporaryDirectory(prefix='umeko-remote-badge-') as directory:
                result = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--child', directory, scale, style], cwd=ROOT,
                    env=dict(os.environ, QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software', PYTHONUTF8='1',
                             UMEKO_LANGUAGE='zh', UMEKO_DATA_DIR=str(Path(directory) / 'profile'),
                             UMEKO_WEBVIEW_COMPONENT_DIR=str(Path(directory) / 'missing-components'),
                             PI_CODING_AGENT_DIR=str(Path(directory) / 'agent')),
                    capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=180,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
                self.assertEqual(result.returncode, 0, result.stdout[-4000:] + result.stderr[-4000:])
                summary = json.loads(result.stdout.strip().splitlines()[-1])
                self.check(summary, float(scale), style)

    def check(self, summary, scale, style):
        glyph_size = min(round((16 if style == 'line' else 18) * scale), 24)
        for key in ('linux', 'windows'):
            row = summary['rows'][key]
            badge, glyph = row['badge'], row['glyph']
            self.assertTrue(row['badgeVisible'], key)
            self.assertEqual(badge[2:], [round(glyph_size * 2 / 3)] * 2, key)
            # Inside the icon box: the title keeps the same x as a local row.
            self.assertGreaterEqual(badge[0], glyph[0])
            self.assertLessEqual(badge[0] + badge[2], glyph[0] + glyph[2])
            self.assertLessEqual(badge[1] + badge[3], glyph[1] + glyph[3])
            self.assertEqual(row['titleX'], summary['rows']['local']['titleX'])
            self.assertEqual(row['link'][2], badge[2] - 2, 'one pixel ring around the link')
        self.assertFalse(summary['rows']['local']['badgeVisible'])
        self.assertTrue(summary['remoteGroupHeaderVisible'])
        self.assertGreater(summary['rows']['linux']['y'], summary['remoteGroupHeaderY'])
        self.assertGreater(summary['remoteGroupHeaderY'], summary['rows']['local']['y'])
        self.assertEqual(summary['rows']['linux']['title'], 'app%2')
        self.assertEqual(summary['rows']['linux']['hostLabel'], 'devbox.example')
        self.assertEqual(summary['rows']['windows']['title'], 'proj')
        self.assertEqual(summary['rows']['windows']['hostLabel'], 'winbox')
        self.assertEqual(summary['rows']['linux']['sourceName'], 'sidebar-remote-folder')
        self.assertEqual(summary['rows']['local']['sourceName'], 'sidebar-folder')
        self.assertEqual(summary['rows']['linux']['description'], '远程项目：devbox.example:/home/dev/app%2')
        self.assertEqual(summary['rows']['windows']['description'], '远程项目：winbox:C:\\Users\\dev\\proj')
        self.assertEqual(summary['rows']['local']['description'], '')
        self.assertEqual(summary['tip'], '远程：devbox.example:/home/dev/app%2')
        self.assertEqual(summary['ringColors']['hover'], summary['theme']['hover'])
        self.assertEqual(summary['ringColors']['selected'], summary['theme']['surface'])
        self.assertEqual(summary['ringColors']['default'], summary['theme']['sidebar'])
        self.assertEqual(summary['menus']['linux'], ['在文件树中打开', '复制远程目录路径'])
        self.assertEqual(summary['menus']['local'], ['在资源管理器中打开'])
        self.assertEqual(summary['warnings'], [])


def run_child(base, scale):
    from PySide6.QtCore import Q_ARG, QMetaObject, QObject, QPoint, QPointF, Signal
    from PySide6.QtGui import QAccessible
    from PySide6.QtTest import QTest
    from app.storage import Store
    from main import create_application

    class QuietNotifications(QObject):
        activated = Signal(str)
        reminderActivated = Signal(str)

        def __init__(self, *args):
            super().__init__()

        def reminders_due(self, items):
            pass

        def task_finished(self, *args):
            pass

        def close(self):
            pass

    local = base / 'work' / 'local-app'
    local.mkdir(parents=True)
    mirrors = [base / 'profile' / 'remote-workspaces' / name for name in ('devbox/app-1a2b3c4d', 'winbox/proj-5e6f7a8b')]
    for mirror in mirrors:
        mirror.mkdir(parents=True)
    store = Store()
    store.data['ui'].update(iconStyle=sys.argv[4], fontScale=float(scale), providerWelcomeDismissed=True, sidebarWidth=260, language='zh')
    store.data['remoteEnvironments'] = [{'name': 'devbox', 'host': 'devbox.example', 'platform': 'linux'},
                                        {'name': 'winbox', 'host': 'winbox', 'platform': 'windows'}]
    store.data['projects'] = [
        {'id': 'local', 'name': 'local-app', 'path': str(local.resolve())},
        {'id': 'linux', 'name': 'devbox.example:/home/dev/app%2', 'path': str(mirrors[0].resolve()), 'environment': 'devbox',
         'remotePath': '/home/dev/app%2', 'remoteHost': 'devbox.example', 'remotePlatform': 'linux'},
        {'id': 'windows', 'name': 'winbox:C:\\Users\\dev\\proj', 'path': str(mirrors[1].resolve()), 'environment': 'winbox',
         'remotePath': 'C:\\Users\\dev\\proj', 'remoteHost': '', 'remotePlatform': 'windows'},
    ]
    store.save()
    with patch('app.controller.Controller.loadNativeIndex', lambda self: None), \
         patch('app.tray.TrayController.tray_available', lambda self: False), \
         patch('app.notifications.TaskNotifications', QuietNotifications), \
         patch('app.webview.configure'):
        app, engine, backend = create_application()
    window = engine.rootObjects()[0]
    window.resize(1200, 600)
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
    assert backend.iconStyle == sys.argv[4]
    ids = {row['name']: row['id'] for row in backend.store.data['projects']}
    assert backend.iconStyle == sys.argv[4]
    ids = {'local': ids['local-app'], 'linux': ids['devbox.example:/home/dev/app%2'], 'windows': ids['winbox:C:\\Users\\dev\\proj']}

    def items():
        todo = [window.contentItem()]
        while todo:
            item = todo.pop()
            yield item
            todo.extend(item.childItems())

    def find(name):
        return next((item for item in items() if item.objectName() == name and item.isVisible()), None) \
            or next((item for item in items() if item.objectName() == name), None)

    def wait(condition, detail, timeout=20):
        for _ in range(int(timeout / 0.025)):
            QTest.qWait(25)
            value = condition()
            if value:
                return value
        raise AssertionError((detail, warnings[-10:]))

    def rect(item):
        point = item.mapToScene(item.boundingRect().topLeft())
        return [round(point.x()), round(point.y()), round(item.width()), round(item.height())]

    def ring(key):
        badge = find('sidebarRemoteBadge_' + ids[key])
        return badge.property('ringColor').name()

    def park():
        QTest.mouseMove(window, QPoint(900, 400))

    wait(lambda: find('sidebarRow_' + ids['windows']), 'rows')
    park()
    QTest.qWait(300)
    summary = {'rows': {}, 'warnings': [], 'ringColors': {}, 'menus': {}}
    for key, identifier in ids.items():
        row = find('sidebarRow_' + identifier)
        glyph = find('sidebarGlyph_' + identifier)
        title = find('sidebarTitle_' + identifier)
        host_item = find('sidebarRemoteHost_' + identifier)
        badge = find('sidebarRemoteBadge_' + identifier)
        link = find('sidebarRemoteBadgeLink_' + identifier)
        interface = QAccessible.queryAccessibleInterface(row)
        summary['rows'][key] = {
            'y': rect(row)[1], 'title': title.property('text'),
            'hostLabel': host_item.property('text') if host_item and host_item.isVisible() else '',
            'sourceName': glyph.property('sourceName'),
            'glyph': rect(glyph), 'titleX': rect(title)[0],
            'badgeVisible': bool(badge and badge.isVisible()), 'badge': rect(badge) if badge else None,
            'link': rect(link) if link else None, 'description': interface.text(QAccessible.Description)}
    remote_header = find('sidebarRow_remote-projects')
    summary['remoteGroupHeaderVisible'] = bool(remote_header and remote_header.isVisible())
    summary['remoteGroupHeaderY'] = rect(remote_header)[1] if remote_header else -1
    summary['ringColors']['default'] = ring('linux')
    row = find('sidebarRow_' + ids['linux'])
    QTest.mouseMove(window, row.mapToScene(row.boundingRect().center()).toPoint())
    loader = wait(lambda: find('sidebarRowTip_' + ids['linux']).property('item'), 'hover tip')
    summary['tip'] = loader.property('text')
    summary['ringColors']['hover'] = ring('linux')
    park()
    backend.openProject(ids['linux'])
    window.setProperty('page', 'chat')
    QTest.qWait(700)
    summary['ringColors']['selected'] = ring('linux')
    # The default theme is white (app/storage.py); its colours from app/qml/theme.js.
    assert backend.store.data['theme'] == 'white'
    summary['theme'] = {'sidebar': '#f7f9fc', 'surface': '#ffffff', 'hover': '#edf3ff'}
    menus = find('sidebarMenus')
    menu = menus.findChild(QObject, 'projectContextMenu')
    for key in ('linux', 'local'):
        target = next(r for r in backend.projectRows if r['id'] == ids[key])
        QMetaObject.invokeMethod(menus, 'openFor', Q_ARG('QVariant', target), Q_ARG('QVariant', QPointF(40, 120)))
        wait(lambda: menu.property('opened'), 'project menu')
        QTest.qWait(300)
        labels = []
        todo, menu_items = [menu.property('contentItem')], []
        while todo:
            item = todo.pop()
            menu_items.append(item)
            todo.extend(item.childItems())
        for item in sorted(menu_items, key=lambda entry: entry.mapToScene(entry.boundingRect().topLeft()).y()):
            name = item.objectName()
            if name in ('contextRevealProject', 'contextCopyRemoteProjectPath') and item.isVisible() and item.height() > 0:
                labels.append(item.property('text'))
        summary['menus'][key] = labels
        QMetaObject.invokeMethod(menu, 'close')
        wait(lambda: not menu.property('visible'), 'menu closed')
    summary['warnings'] = [text for text in warnings if 'Main.qml' in text or 'SidebarMenus.qml' in text]
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    backend.close()
    os._exit(0)


if __name__ == '__main__':
    if len(sys.argv) > 2 and sys.argv[1] == '--child':
        os.chdir(ROOT)
        run_child(Path(sys.argv[2]).resolve(), sys.argv[3])
    else:
        unittest.main()
