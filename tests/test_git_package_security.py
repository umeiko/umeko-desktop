"""Regression coverage for staged Git plugin package integrity checks."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'plugin-runtime'))
from umeko_plugin_sdk import PluginError
from umeko_plugin_sdk import packages


class GitPackageSecurityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='umeko-package-security-')
        self.base = Path(self.temp.name).resolve()
        self.source = self.base / 'source'
        shutil.copytree(ROOT / 'umeko-plugins' / 'file-tree', self.source)

    def tearDown(self):
        self.temp.cleanup()

    def test_preview_digest_covers_non_manifest_bytes_and_rejects_tamper(self):
        preview = packages.inspect_directory(self.source)
        self.assertRegex(preview['digest'], r'^[0-9a-f]{64}$')
        readme = self.source / 'README.md'
        readme.write_text(readme.read_text(encoding='utf-8') + '\ntampered\n', encoding='utf-8')
        with self.assertRaisesRegex(PluginError, '确认前发生变化'):
            packages.install_directory(
                self.source,
                self.base / 'packages',
                expected={'id': preview['id'], 'version': preview['version'],
                          'name': preview['name'], 'description': preview['description'],
                          'permissions': preview['permissions'], 'digest': preview['digest']},
            )
        self.assertFalse((self.base / 'packages' / preview['id']).exists())

    def test_case_insensitive_relative_collisions_are_rejected(self):
        # NTFS cannot create both spellings physically.  Feed the walker the
        # equivalent directory entry list to exercise the collision guard.
        entries = ['manifest.json', 'MANIFEST.json']
        with patch.object(packages.os, 'walk', return_value=[(str(self.source), [], entries)]):
            with self.assertRaisesRegex(PluginError, '大小写冲突'):
                packages._check_directory_limits(self.source)

    def test_reparse_point_guard_applies_to_descendants(self):
        target = self.source / 'nested'
        target.mkdir()
        (target / 'entry.txt').write_text('x', encoding='utf-8')
        with patch.object(Path, 'is_junction', lambda p: p == target, create=True):
            with self.assertRaisesRegex(PluginError, '目录联接'):
                packages._check_directory_limits(self.source)

    def test_copy_time_substitution_rejected(self):
        preview = packages.inspect_directory(self.source)
        copy = shutil.copytree

        def substitute(src, dst, *args, **kwargs):
            result = copy(src, dst, *args, **kwargs)
            if Path(dst).name == 'package':
                (Path(dst) / 'README.md').write_text('changed')
            return result

        with patch.object(shutil, 'copytree', substitute):
            with self.assertRaisesRegex(PluginError, '确认前发生变化'):
                packages.install_directory(self.source, self.base / 'packages', expected=preview)

    def test_install_retries_transient_lock(self):
        rename = Path.rename
        calls = []

        def locked(src, dst):
            calls.append(src)
            if len(calls) == 1:
                error = PermissionError()
                error.winerror = 32
                raise error
            return rename(src, dst)

        with patch.object(Path, 'rename', locked):
            packages.install_directory(self.source, self.base / 'packages')
        self.assertEqual(len(calls), 2)

    def test_install_refuses_redirected_destination(self):
        dest = self.base / 'packages'
        dest.mkdir()
        with patch.object(Path, 'is_junction', lambda p: p == dest, create=True):
            with self.assertRaisesRegex(PluginError, '目录联接'):
                packages.install_directory(self.source, dest)


if __name__ == '__main__':
    unittest.main()
