import json
from types import SimpleNamespace
from unittest import TestCase

from app.desktop_preferences import validate_patch
from app.preferences import PreferencesMixin
from app.storage import DEFAULTS


class PolicyTests(TestCase):
    def test_settings_round_trip(self):
        from copy import deepcopy
        patch = {"agent": {"compaction": {"early": False, "targetWindow": 320000}}}
        self.assertEqual(validate_patch(patch), patch)
        stored = []
        host = PreferencesMixin()
        host.store = SimpleNamespace(data=deepcopy(DEFAULTS), save=lambda: stored.append(json.dumps(host.store.data)))
        host.desktopSettingsChanged = SimpleNamespace(emit=lambda: None)
        self.assertTrue(host.saveDesktopSettings(json.dumps(patch)))
        data = json.loads(stored[0])
        self.assertNotIn("agent", data["desktop"])
        self.assertFalse(data["agent"]["compaction"]["early"])
        self.assertEqual(data["agent"]["compaction"]["targetWindow"], 320000)
        self.assertTrue(data["agent"]["compaction"]["reusePrefix"])
        self.assertFalse(data["agent"]["compaction"]["clearOldResults"])
        for invalid in [{"targetWindow": True}, {"early": 1}, {"unknown": False}, {"targetWindow": 0}]:
            with self.assertRaises(ValueError):
                validate_patch({"agent":{"compaction":invalid}})

    def test_route(self):
        from app.compaction_policy import routes
        provider = dict(id="p", api="openai", key="omitted", cacheTtlSec=3600)
        row, = routes([{"id":"m", "providerID":"p"}], [provider])
        self.assertEqual(row["prefixCacheMode"], "automatic")
        self.assertEqual(row["providerApi"], "openai")
        self.assertEqual(row["cacheTtlSec"], 3600)
        self.assertNotIn("key", row)
        provider["api"]="anthropic"
        self.assertEqual(routes([row],[provider])[0]["prefixCacheMode"], "gateway")
        self.assertEqual(routes([row],[])[0]["prefixCacheMode"], "none")

    def test_desktop_command_and_settings_survive_reload(self):
        import tempfile
        import os
        from pathlib import Path
        from unittest.mock import patch
        from PySide6.QtCore import QCoreApplication
        from app.controller import Controller
        from app.storage import Store

        app = QCoreApplication.instance() or QCoreApplication([])
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"UMEKO_DATA_DIR":folder}):
            controller = Controller(Path(__file__).resolve().parents[1])
            try:
                def execute(operation, **args):
                    return controller._umeko_control.execute({"operation":operation,"arguments":args})
                response = execute("desktop.configure", config={"agent":{"compaction":{"early":False}}})
                self.assertTrue(response["ok"],response)
                policy = execute("settings.get")["config"]["agent"]["compaction"]
                self.assertFalse(policy["early"])
                self.assertTrue(policy["restoreWorkingState"])
                self.assertEqual(Store(Path(folder)).data["agent"]["compaction"],policy)
            finally:
                controller.close()

    def test_no_unresolved_product_copy(self):
        from pathlib import Path
        import os
        root = Path(__file__).resolve().parents[1]
        pending = []
        for top in ("app", "runtime"):
            for folder, dirs, files in os.walk(root / top):
                dirs[:] = [name for name in dirs if name not in ("node_modules", "releases", "__pycache__")]
                for name in files:
                    path = Path(folder) / name
                    if path.suffix in (".py", ".qml", ".js", ".mjs", ".json", ".ts", ".md") and (
                            "TODO-" + "TEXT") in path.read_text(encoding="utf-8"):
                        pending.append(str(path.relative_to(root)))
        self.assertEqual(pending, [])
