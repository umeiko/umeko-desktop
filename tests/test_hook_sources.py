from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.hook_sources import plugin_sources


class FakeWidgets:
    def __init__(self, root, entries):
        self.root = root
        self.entries = entries

    def path(self, identifier):
        return self.root / identifier


class HookSourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def add_hooks(self, folder):
        path = self.root / folder / "hooks"
        path.mkdir(parents=True)
        (path / "hooks.json").write_text('{"version":1,"hooks":[]}', encoding="utf-8")
        return path.parent

    def test_discovers_versioned_widget_and_pi_sources(self):
        widget = self.add_hooks("widget-a")
        pi = self.add_hooks("pi-a")
        backend = SimpleNamespace(
            _desktop_plugins=FakeWidgets(self.root, {"widget-a": {"version": "2.4.0"}}),
            piManagement=SimpleNamespace(extensions=[{"id": "pi-a", "version": "1.5.2", "path": str(pi)}]),
        )
        rows = list(plugin_sources(backend, self.root))
        self.assertEqual([row[0] for row in rows], ["widget:widget-a@2.4.0", "pi:pi-a@1.5.2"])
        self.assertEqual(rows[0][1], widget / "hooks/hooks.json")
        self.assertEqual(rows[1][1], pi / "hooks/hooks.json")

    def test_missing_and_duplicate_paths_are_skipped(self):
        widget = self.add_hooks("widget-a")
        backend = SimpleNamespace(
            desktopPlugins=FakeWidgets(self.root, {
                "widget-a": {"version": "1"},
                "missing": {"version": "1"},
            }),
            piManagement=SimpleNamespace(extensions=[
                {"id": "same", "version": "1", "path": str(widget)},
            ]),
        )
        rows = list(plugin_sources(backend, self.root))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "widget:widget-a@1")

    def test_workspace_is_not_leaked_into_source_identity(self):
        self.add_hooks("widget-a")
        backend = SimpleNamespace(_desktop_plugins=FakeWidgets(self.root, {"widget-a": {}}))
        rows = list(plugin_sources(backend, self.root / "another-workspace"))
        self.assertEqual(rows[0][0], "widget:widget-a@unknown")

    def test_malformed_extension_metadata_cannot_break_other_sources(self):
        path = self.add_hooks("valid")
        backend = SimpleNamespace(piManagement=SimpleNamespace(extensions=[
            {"id":"invalid", "info":"invalid", "path":{}},
            {"id":"relative", "path":"."},
            {"id":"valid", "info":True, "path":str(path)},
        ]))
        self.assertEqual(list(plugin_sources(backend, self.root)), [("pi:valid@unknown", path / "hooks/hooks.json")])


if __name__ == "__main__":
    unittest.main()
