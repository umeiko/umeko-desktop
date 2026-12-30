"""Restart coverage for a subagent-only workspace draft."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication

from app.controller import Controller


ROOT = Path(__file__).resolve().parents[1]


class SubagentWorkspaceDraftRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_subagent_only_draft_is_recoverable_after_restart(self):
        with tempfile.TemporaryDirectory(prefix="umeko-draft-recovery-") as folder, patch.dict(os.environ, {
                "UMEKO_DATA_DIR": folder, "PI_OFFLINE": "1", "UMEKO_PET_TEST_MUTE": "1"}), \
                patch("app.provider_plugins.BundledProviders.sync", return_value=[]):
            controller = Controller(ROOT)
            try:
                project = controller._ensure_project(folder)
                self.assertTrue(controller.openProject(project["id"]))
                record = controller._view
                scope = controller._draft_scope(record, kind="subagent", child="recovered-child")
                path = Path(folder) / "note.txt"
                path.write_text("note", encoding="utf8")
                record.subagents["recovered-child"] = dict(id="recovered-child", status="completed")
                with patch.object(controller.subagents, "_command", return_value=True):
                    controller.subagents.open("recovered-child")
                controller.subagents.setDraftSnapshot({
                    "scopeKey": scope.encode(), "text": "only-child",
                    "attachments": [dict(id="note", kind="file", path=str(path))],
                })
                controller.newSession()
            finally:
                controller.close()

            restarted = Controller(ROOT)
            try:
                project = restarted._ensure_project(folder)
                self.assertTrue(restarted.openProject(project["id"]))
                rows = restarted.workspaceDrafts(folder)
                self.assertEqual(len(rows), 1)
                self.assertTrue(restarted.openDraft(folder, rows[0]["id"], rows[0]["runtime"]))
                self.assertEqual(restarted.subagents.selected["id"], "recovered-child")
                self.assertEqual(restarted.subagents.context["draft"], "only-child")
                self.assertFalse(restarted.subagents.context["loading"])
                self.assertEqual(restarted.subagents.context["attachments"][0]["path"], str(path))
                row = next(item for item in restarted.subagents.agents
                           if item["id"] == "recovered-child")
                self.assertTrue(row["recoveredDraft"])
                restarted.subagents.setDraftSnapshot({"scopeKey": scope.encode(), "text": "edited"})
                self.assertEqual(restarted._draft_cache.get(scope)["text"], "edited")
            finally:
                restarted.close()


if __name__ == "__main__":
    unittest.main()
