"""Manifest and runtime window entry boundaries."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'plugin-runtime'))

from app.widget_windows import has_window, window_entry
from umeko_plugin_sdk import PluginError
from umeko_plugin_sdk.packages import validate


class WidgetWindowEntryTests(unittest.TestCase):
    def setUp(self):
        outer = tempfile.TemporaryDirectory()
        self.addCleanup(outer.cleanup)
        self.path = Path(outer.name).resolve() / 'demo'
        shutil.copytree(ROOT / 'plugin-runtime/examples/standalone-window', self.path)
        self.manifest = self.path / 'manifest.json'
        self.value = json.loads(self.manifest.read_text(encoding='utf-8'))

    def write(self, **changes):
        value = dict(self.value)
        for key, item in changes.items():
            if item is None:
                value.pop(key, None)
            else:
                value[key] = item
        self.manifest.write_text(json.dumps(value),encoding='utf-8')

    def test_opt_in_and_backward_compatibility(self):
        self.assertTrue(has_window(validate(self.path)[0]))
        self.write(window=None, permissions=[])
        self.assertFalse(has_window(validate(self.path)[0]))

    def test_reject_partial_scope_and_same_surface(self):
        for changes in ({'window': None}, {'permissions': []}, {'lifecycle': 'session'},
                        {'page':None}, {'window':'qml/Main.qml'}, {'settingsPage':'qml/Window.qml'}):
            with self.subTest(changes=changes):
                self.write(**changes)
                self.assertRaises(PluginError, validate, self.path)

    def test_reject_package_escape_and_non_qml_path(self):
        for entry in ('../escape.qml', '/escape.qml', 'C:/escape.qml', 'file:///escape.qml',
                      'qml/../escape.qml', 'qml/./Window.qml', 'qml/Window.qml/',
                      'qml/Window.qml?x', 'qml/absent.qml', 'README.md', 'qml\\Window.qml'):
            with self.subTest(entry=entry):
                self.write(window=entry)
                self.assertRaises(PluginError, validate, self.path)
                with self.assertRaises((OSError, ValueError)):
                    window_entry(self.path, entry)

    def test_runtime_rechecks_file_and_symlinks(self):
        verified = window_entry(self.path, self.value['window'])
        verified.unlink()
        with self.assertRaises(OSError):
            window_entry(self.path, self.value['window'])
        outside = self.path.parent / 'outside.qml'
        outside.write_text('outside',encoding='utf-8')
        try:
            verified.symlink_to(outside)
        except OSError as error:
            self.skipTest(str(error))
        with self.assertRaises((OSError,ValueError)):
            window_entry(self.path, self.value['window'])
        self.assertRaises(PluginError, validate, self.path)
