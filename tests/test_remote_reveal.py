"""The file-tree reveal channel accepts server paths in remote sessions."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from app.desktop_plugins import DesktopPlugins


class _Fake:
    """Just the attributes ``_reveal_in_file_tree`` and ``host_event`` use."""

    def __init__(self, session, *, tree_enabled=True):
        self.closed = False
        self._session = session
        self._selection = ''
        self.selections = []
        self.toasts = []
        self.opened = []
        self.tree_enabled = tree_enabled
        self.entries = {'git-viewer': {'permissions': ['workspace.read']}, 'no-read': {'permissions': []}}
        self.b = SimpleNamespace(toast=SimpleNamespace(emit=self.toasts.append))
        self.pageChanged = SimpleNamespace(emit=lambda: self.selections.append(self._selection))

    def synchronize(self):
        pass

    def openPage(self, identifier):
        self.opened.append(identifier)
        return self.tree_enabled

    def application(self, identifier):
        return False

    def _reveal_in_file_tree(self, raw):
        return DesktopPlugins._reveal_in_file_tree(self, raw)


def reveal(fake, path):
    return DesktopPlugins._reveal_in_file_tree(fake, path)


class RevealTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mirror = Path(self.tmp.name) / 'remote-workspaces' / 'dev-linux' / 'app-1a2b3c4d'
        self.mirror.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def linux(self):
        return _Fake({'workspace': str(self.mirror), 'remoteWorkspace': {
            'environment': 'dev-linux', 'host': 'dev-host', 'platform': 'linux', 'remotePath': '/home/umeko-dev/app'}})

    def test_server_absolute_path_selects_relative_item(self):
        fake = self.linux()
        self.assertTrue(reveal(fake, '/home/umeko-dev/app/src/中文 目录/main.py'))
        self.assertEqual(fake.opened, ['file-tree'])
        self.assertEqual(fake.selections, ['src/中文 目录/main.py'])

    def test_relative_and_mirror_paths_map_to_the_same_item(self):
        fake = self.linux()
        self.assertTrue(reveal(fake, 'src/main.py'))
        self.assertTrue(reveal(fake, str(self.mirror / 'docs' / 'a.md')))
        self.assertEqual(fake.selections, ['src/main.py', 'docs/a.md'])

    def test_same_item_twice_is_cleared_first(self):
        fake = self.linux()
        reveal(fake, 'src/main.py')
        reveal(fake, '/home/umeko-dev/app/src/main.py')
        self.assertEqual(fake.selections, ['src/main.py', '', 'src/main.py'])

    def test_outside_project_shows_server_path(self):
        fake = self.linux()
        self.assertFalse(reveal(fake, '/etc/hosts'))
        self.assertEqual(fake.opened, [])
        self.assertEqual(fake.toasts, ['该文件不在当前远程项目中：dev-host:/etc/hosts'])

    def test_windows_remote_path_is_case_insensitive(self):
        fake = _Fake({'workspace': str(self.mirror), 'remoteWorkspace': {
            'environment': 'dev-win', 'host': 'win-host', 'platform': 'windows', 'remotePath': 'C:\\work\\app'}})
        self.assertTrue(reveal(fake, 'c:\\work\\app\\src\\a b.py'))
        self.assertTrue(reveal(fake, '/C:/work/app/README.md'))
        self.assertEqual(fake.selections, ['src/a b.py', 'README.md'])

    def test_local_session_keeps_project_rule(self):
        local = Path(self.tmp.name) / 'local'
        (local / 'src').mkdir(parents=True)
        fake = _Fake({'workspace': str(local)})
        self.assertTrue(reveal(fake, str(local / 'src' / 'x.py')))
        self.assertFalse(reveal(fake, str(Path(self.tmp.name) / 'elsewhere.txt')))
        self.assertEqual(fake.selections, ['src/x.py'])

    def test_disabled_file_tree_reports(self):
        fake = self.linux(); fake.tree_enabled = False
        self.assertFalse(reveal(fake, 'src/main.py'))
        self.assertEqual(fake.toasts, ['请先启用文件树插件'])

    def test_plugin_event_uses_the_same_channel(self):
        fake = self.linux()
        DesktopPlugins.host_event(fake, 'git-viewer', {'event': 'explorer.reveal', 'arguments': {'path': '/home/umeko-dev/app/a.txt'}})
        DesktopPlugins.host_event(fake, 'no-read', {'event': 'explorer.reveal', 'arguments': {'path': '/home/umeko-dev/app/b.txt'}})
        self.assertEqual(fake.selections, ['a.txt'])


if __name__ == '__main__':
    unittest.main()
