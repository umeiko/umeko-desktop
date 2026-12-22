"""The Python server path rule gives the same answers as runtime/remote-paths.mjs.

runtime/test-remote-path-cases.mjs runs the same table against the JS module.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import remote_paths

CASES = json.loads((ROOT / 'tests' / 'fixtures' / 'remote-path-cases.json').read_text(encoding='utf-8'))['cases']

FUNCTIONS = {
    'isWindows': remote_paths.is_windows_remote_path,
    'normalize': remote_paths.normalize,
    'join': remote_paths.join,
    'joinRel': remote_paths.join_rel,
    'dirname': remote_paths.dirname,
    'baseName': remote_paths.base_name,
    'relPathUnder': remote_paths.rel_path_under,
}


def _run(case):
    if case['fn'] == 'resolve':
        opts = case.get('opts') or {}
        return remote_paths.resolve(case['args'][0], case['args'][1], mirror_dir=opts.get('mirrorDir', ''),
                                    platform=opts.get('platform', 'linux'), home_dir=opts.get('homeDir', ''))
    return FUNCTIONS[case['fn']](*case['args'])


class SharedCaseTests(unittest.TestCase):
    def test_table_matches_js_rule(self):
        self.assertGreaterEqual(len(CASES), 60)
        for case in CASES:
            with self.subTest(fn=case['fn'], args=case['args'], opts=case.get('opts')):
                if case.get('error'):
                    with self.assertRaises(ValueError):
                        _run(case)
                else:
                    self.assertEqual(_run(case), case['expect'])


class HelperTests(unittest.TestCase):
    def test_resolve_in_workspace_keeps_literal_names(self):
        self.assertEqual(remote_paths.resolve_in_workspace('/home/u/app', '@notes.md'), '/home/u/app/@notes.md')
        self.assertEqual(remote_paths.resolve_in_workspace('/home/u/app', '~'), '/home/u/app/~')
        self.assertEqual(remote_paths.resolve_in_workspace('/home/u/app', ''), '/home/u/app')
        self.assertEqual(remote_paths.resolve_in_workspace('/home/u/app', '/etc/hosts'), '/etc/hosts')
        self.assertEqual(remote_paths.resolve_in_workspace('C:\\work\\app', 'src/a.py', 'windows'), 'C:\\work\\app\\src\\a.py')
        self.assertEqual(remote_paths.resolve_in_workspace('C:\\work\\app', '/C:/work/app/b', 'windows'), 'C:\\work\\app\\b')
        with self.assertRaises(ValueError):
            remote_paths.resolve_in_workspace('C:\\work\\app', 'C:x', 'windows')

    def test_within(self):
        self.assertTrue(remote_paths.within('/home/u/app', '/home/u/app/x'))
        self.assertTrue(remote_paths.within('/home/u/app', '/home/u/app'))
        self.assertFalse(remote_paths.within('/home/u/app', '/home/u/application'))
        self.assertTrue(remote_paths.within('C:\\Work', 'c:\\work\\a'))

    def test_server_path_for_maps_mirror_and_outside_paths(self):
        mirror = 'C:\\data\\remote-workspaces\\dev-win\\app-9f8e7d6c'
        remote = {'environment': 'dev-win', 'host': 'win-host', 'platform': 'windows', 'remotePath': 'C:\\work\\app'}
        self.assertEqual(remote_paths.server_path_for(remote, mirror + '\\src\\a.py', mirror_dir=mirror), 'C:\\work\\app\\src\\a.py')
        # A Windows server path that is not under the mirror stays a server path.
        self.assertEqual(remote_paths.server_path_for(remote, 'C:\\Users\\dev\\notes.txt', mirror_dir=mirror), 'C:\\Users\\dev\\notes.txt')

    def test_display_and_source_fields(self):
        remote = {'environment': 'dev-linux', 'host': 'dev-host', 'platform': 'linux', 'remotePath': '/home/u/app'}
        self.assertEqual(remote_paths.display(remote, '/home/u/app/a.py'), 'dev-host:/home/u/app/a.py')
        self.assertEqual(remote_paths.display(None, 'C:\\a.py'), 'C:\\a.py')
        self.assertEqual(remote_paths.source_fields(remote, '/home/u/app/a.py'), {
            'source': 'remote', 'environment': 'dev-linux', 'host': 'dev-host', 'platform': 'linux', 'serverPath': '/home/u/app/a.py'})
        self.assertEqual(remote_paths.source_fields(None, 'C:\\a.py'), {'source': 'local', 'path': 'C:\\a.py'})
        # Same string, explicit source decides.
        win = {'environment': 'dev-win', 'host': 'win-host', 'platform': 'windows', 'remotePath': 'C:\\work'}
        self.assertEqual(remote_paths.source_fields(win, 'C:\\a.py')['source'], 'remote')

    def test_native_separators(self):
        self.assertEqual(remote_paths.native_separators('C:/work/a b/x.py', 'windows'), 'C:\\work\\a b\\x.py')
        self.assertEqual(remote_paths.native_separators('/home\\u', 'linux'), '/home/u')


if __name__ == '__main__':
    unittest.main()
