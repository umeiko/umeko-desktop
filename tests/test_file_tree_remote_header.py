"""The file tree page of a remote project names the server folder while the
first listing is still on its way, never the local mirror folder."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
COLORS = {key: '#808080' for key in ('accent', 'accentBg', 'bg', 'danger', 'dark', 'hover', 'ink', 'line', 'muted', 'surface')}
WINDOWS_REMOTE = {'workspace': r'C:\data\remote-workspaces\build-win\umeko-desktop-1a2b3c4d',
                  'remoteWorkspace': {'environment': 'build-win', 'host': 'build-win', 'platform': 'windows',
                                      'remotePath': r'C:\Users\dev\umeko-desktop'}}
LINUX_REMOTE = {'workspace': '/data/remote-workspaces/build-linux/umeko-desktop-5e6f7a8b',
                'remoteWorkspace': {'environment': 'build-linux', 'host': 'build-linux', 'platform': 'linux',
                                    'remotePath': '/home/dev/umeko-desktop/'}}
LOCAL = {'workspace': r'C:\work\my-project'}


def render():
    """Load the real file tree page with a fake plugin SDK; print what it shows
    before and after the first listing answers."""
    from PySide6.QtCore import QObject, QUrl, Property, Signal, Slot
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlComponent, QQmlEngine

    class FakeSdk(QObject):
        response = Signal(str, 'QVariant')
        configSaved = Signal(str, 'QVariant')
        configChanged = Signal()
        revealPathChanged = Signal()
        event = Signal(str, 'QVariant')
        changed = Signal()

        def __init__(self, session):
            super().__init__()
            self._session = session
            self.calls = []

        @Property('QVariantMap', notify=changed)
        def session(self): return self._session

        @Property('QVariantMap', constant=True)
        def config(self): return {}

        @Property('QVariantMap', constant=True)
        def colors(self): return COLORS

        @Property(float, constant=True)
        def scale(self): return 1.0

        @Property(str, constant=True)
        def language(self): return 'zh-CN'

        @Property(str, notify=revealPathChanged)
        def revealPath(self): return ''

        @Property(bool, constant=True)
        def active(self): return True

        @Slot(str, 'QVariant', result=str)
        def call(self, method, args):
            self.calls.append(method)
            return f'token-{len(self.calls)}'

        @Slot(str)
        def copyText(self, text): pass

        @Slot('QVariant', result=str)
        def saveConfig(self, value): return ''

    app = QGuiApplication([])
    engine = QQmlEngine()
    keep = []

    def shown(item):
        app.processEvents()
        return [node.property('text') for node in item.findChildren(QObject)
                if node.metaObject().className().startswith('QQuickText') and node.property('visible')]

    output = {}
    for name, session, root in (('windows', WINDOWS_REMOTE, 'build-win:umeko-desktop'),
                                ('linux', LINUX_REMOTE, 'build-linux:umeko-desktop'),
                                ('local', LOCAL, 'my-project')):
        sdk = FakeSdk(session)
        component = QQmlComponent(engine, QUrl.fromLocalFile(str(ROOT / 'umeko-plugins/file-tree/qml/Main.qml')))
        item = component.createWithInitialProperties({'sdk': sdk, 'width': 320, 'height': 480})
        if item is None:
            raise RuntimeError(component.errorString())
        keep += [sdk, component, item]
        before = shown(item)
        sdk.response.emit('token-1', {'ok': True, 'result': {'path': '.', 'entries': [], 'root': root}})
        output[name] = {'calls': list(sdk.calls), 'before': before, 'after': shown(item)}
    print(json.dumps(output, ensure_ascii=False))


class FileTreeRemoteHeaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The suite also contains QCoreApplication-only tests; the QML page
        # needs a GUI application, so it runs in its own process.
        with tempfile.TemporaryDirectory() as temp:
            env = dict(os.environ, QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software',
                       UMEKO_DATA_DIR=str(Path(temp) / 'profile'), PYTHONUTF8='1', PYTHONFAULTHANDLER='1')
            result = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--render'],
                                    cwd=ROOT, env=env, capture_output=True, text=True, encoding='utf-8', timeout=60,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        assert result.returncode == 0, result.stdout + result.stderr
        cls.pages = json.loads(result.stdout.strip().splitlines()[-1])

    def test_remote_header_shows_server_folder_before_listing(self):
        page = self.pages['windows']
        self.assertEqual(page['calls'], ['list'])
        self.assertIn('BUILD-WIN:UMEKO-DESKTOP', page['before'])
        self.assertFalse(any('1A2B3C4D' in text for text in page['before']), page['before'])
        self.assertIn('正在加载…', page['before'])
        self.assertNotIn('当前目录为空', page['before'])

    def test_linux_remote_header_before_and_after_listing(self):
        page = self.pages['linux']
        self.assertIn('BUILD-LINUX:UMEKO-DESKTOP', page['before'])
        self.assertIn('BUILD-LINUX:UMEKO-DESKTOP', page['after'])
        self.assertIn('当前目录为空', page['after'])
        self.assertNotIn('正在加载…', page['after'])

    def test_local_header_keeps_folder_name(self):
        self.assertIn('MY-PROJECT', self.pages['local']['before'])
        self.assertIn('MY-PROJECT', self.pages['local']['after'])


if __name__ == '__main__':
    if '--render' in sys.argv:
        sys.path.insert(0, str(ROOT))
        render()
    else:
        unittest.main()
