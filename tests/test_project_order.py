"""Sidebar project ordering rules behind drag and drop."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.controller import Controller
from app.storage import Store

ROOT = Path(__file__).resolve().parents[1]


class ProjectOrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtCore import QCoreApplication
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        bundles = patch("app.provider_plugins.BundledProviders.sync", return_value=[])
        bundles.start()
        self.addCleanup(bundles.stop)

    @staticmethod
    def stored(controller):
        return [project["name"] for project in controller.store.data["projects"]]

    @staticmethod
    def rows(controller):
        return [row["name"] for row in controller.projectRows if row["kind"] == "project"]

    @staticmethod
    def identifier(controller, name):
        return next(project["id"] for project in controller.store.data["projects"] if project["name"] == name)

    def controller(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        with patch.dict(os.environ, {"UMEKO_DATA_DIR": temporary.name}):
            controller = Controller(ROOT)
        self.addCleanup(controller.close)
        projects = []
        for name in ("Alpha", "Beta", "Gamma"):
            folder = Path(temporary.name) / "workspaces" / name.lower()
            folder.mkdir(parents=True, exist_ok=True)
            projects.append({"id": name.lower(), "name": name, "path": str(folder.resolve())})
        controller.store.data["projects"] = projects
        controller.store.save()
        self.assertEqual(self.stored(controller), ["Alpha", "Beta", "Gamma"])
        return controller

    def test_session_order_is_local_to_the_project_and_pin_group(self):
        controller = self.controller()
        alpha, beta = controller.store.data["projects"][:2]

        def session(identifier, project):
            return {"id": identifier, "title": identifier, "workspace": project["path"]}

        controller._sessions = [session(identifier, alpha) for identifier in ("a", "b", "c", "pinned")]
        controller._sessions.append(session("other", beta))
        controller.store.data["sessionMeta"]["pinned"] = {"pinned": True}
        controller.chatChanged.emit()

        def visible():
            return [row["id"] for row in controller.projectRows
                    if row["kind"] == "session" and row["projectId"] == alpha["id"]]

        with patch.object(controller.store, "save", wraps=controller.store.save) as save:
            for target in ("other", "pinned", "a", "missing", alpha["id"]):
                self.assertFalse(controller.reorderProjectSession(alpha["id"], "a", target, True))
            self.assertFalse(controller.reorderProjectSession(alpha["id"], "a", "b", False))
            save.assert_not_called()
            self.assertTrue(controller.reorderProjectSession(alpha["id"], "a", "c", True))
            save.assert_called_once()
        self.assertEqual(visible(), ["pinned", "b", "c", "a"])
        controller._sessions.insert(0, session("new", alpha))
        controller.chatChanged.emit()
        self.assertEqual(visible(), ["pinned", "new", "b", "c", "a"])

    def test_recent_activity_uses_raw_times_and_keeps_equal_times_stable(self):
        controller = self.controller()
        alpha = controller.store.data["projects"][0]
        controller._sessions = [dict(id=sid, title=sid, workspace=alpha["path"])
                                for sid in ("unknown", "older", "newer", "tie", "pinned")]
        meta = controller.store.data["sessionMeta"]
        meta["pinned"] = {"pinned": True}
        meta["older"] = {"lastRunAt": 1766650000000}
        meta["newer"] = {"lastRunAt": 1766650000001}
        meta["tie"] = {"lastTurn": {"finishedAt": 1766650000001}}

        def visible():
            controller.chatChanged.emit()
            return [row["id"] for row in controller.projectRows if row["kind"] == "session"]

        expected = ["pinned", "newer", "tie", "older", "unknown"]
        self.assertEqual(visible(), expected)
        controller._view.id = "older"
        controller._view.draft = "still editing"
        controller._sessions[1]["title"] = "renamed"
        self.assertEqual(visible(), expected)
        meta["older"]["lastRunAt"] += 3000
        self.assertEqual(visible(), ["pinned", "older", "newer", "tie", "unknown"])
        self.assertEqual(self.rows(controller), ["Alpha", "Beta", "Gamma"])

    def test_return_to_recent_keeps_pinned_order_and_other_projects(self):
        c = self.controller()
        alpha, beta = c.store.data["projects"][:2]
        c._sessions = [dict(id=sid, title=sid, workspace=alpha["path"]) for sid in ("a", "b", "p", "q", "archived")]
        c._sessions.append(dict(id="other", title="other", workspace=beta["path"]))
        meta = c.store.data["sessionMeta"]
        meta.update(p={"pinned": True}, q={"pinned": True}, other={"sidebarOrder": 2},
                    archived={"sidebarOrder": 3, "archived": True}, a={"lastRunAt": 1766650000000})
        c.chatChanged.emit()

        def visible():
            return [row["id"] for row in c.projectRows if row["kind"] == "session" and row["projectId"] == "alpha"]

        self.assertTrue(c.reorderProjectSession("alpha", "q", "p", False))
        self.assertFalse(c.projectRows[0]["manualSessionOrder"])
        self.assertTrue(c.reorderProjectSession("alpha", "b", "a", False))
        meta["a"]["lastRunAt"] += 3000
        c.chatChanged.emit()
        self.assertTrue(c.projectRows[0]["manualSessionOrder"])
        self.assertEqual(visible(), ["q", "p", "b", "a"])
        self.assertTrue(c.sortProjectByRecent("alpha"))
        self.assertEqual(visible(), ["q", "p", "a", "b"])
        self.assertFalse(c.projectRows[0]["manualSessionOrder"])
        self.assertFalse(c.sortProjectByRecent("alpha"))
        self.assertEqual([meta[s]["sidebarOrder"] for s in ("q", "p", "other", "archived")], [0, 1, 2, 3])
        c.togglePinned("session", "q")
        self.assertFalse(c.projectRows[0]["manualSessionOrder"])
        self.assertEqual(visible(), ["p", "a", "b", "q"])
        saved = Store(c.store.directory).data["sessionMeta"]
        for sid in ("a", "b", "q"):
            self.assertNotIn("sidebarOrder", saved.get(sid, {}))
        self.assertEqual([saved[s]["sidebarOrder"] for s in ("p", "other", "archived")], [1, 2, 3])

    def test_drop_before_target_moves_folder_and_persists(self):
        controller = self.controller()
        with patch.object(controller.store, "save", wraps=controller.store.save) as save:
            self.assertTrue(controller.moveProject(self.identifier(controller, "Gamma"),
                                                   self.identifier(controller, "Alpha")))
            self.assertEqual(save.call_count, 1)
        self.assertEqual(self.stored(controller), ["Gamma", "Alpha", "Beta"])
        self.assertEqual(self.rows(controller), ["Gamma", "Alpha", "Beta"])
        self.assertEqual([p["name"] for p in Store(controller.store.directory).data["projects"]],
                         ["Gamma", "Alpha", "Beta"])

    def test_empty_before_id_appends_to_the_end(self):
        controller = self.controller()
        self.assertTrue(controller.moveProject(self.identifier(controller, "Alpha"), ""))
        self.assertEqual(self.stored(controller), ["Beta", "Gamma", "Alpha"])
        self.assertEqual(self.rows(controller), ["Beta", "Gamma", "Alpha"])

    def test_no_op_and_unknown_targets_do_not_write(self):
        controller = self.controller()
        alpha, beta = self.identifier(controller, "Alpha"), self.identifier(controller, "Beta")
        with patch.object(controller.store, "save", wraps=controller.store.save) as save:
            self.assertFalse(controller.moveProject(alpha, alpha))
            self.assertFalse(controller.moveProject(alpha, "missing"))
            self.assertFalse(controller.moveProject("missing", beta))
            # Alpha already sits before Beta.
            self.assertFalse(controller.moveProject(alpha, beta))
            self.assertEqual(save.call_count, 0)
        self.assertEqual(self.stored(controller), ["Alpha", "Beta", "Gamma"])

    def test_pinned_folders_keep_their_own_group(self):
        controller = self.controller()
        beta = self.identifier(controller, "Beta")
        controller.togglePinned("project", beta)
        self.assertEqual(self.rows(controller), ["Beta", "Alpha", "Gamma"])
        with patch.object(controller.store, "save", wraps=controller.store.save) as save:
            # Pinned Beta cannot receive an unpinned folder above it.
            self.assertFalse(controller.moveProject(self.identifier(controller, "Alpha"), beta))
            self.assertEqual(save.call_count, 0)
        self.assertTrue(controller.moveProject(self.identifier(controller, "Gamma"),
                                               self.identifier(controller, "Alpha")))
        self.assertEqual(self.stored(controller), ["Gamma", "Alpha", "Beta"])
        self.assertEqual(self.rows(controller), ["Beta", "Gamma", "Alpha"])


if __name__ == "__main__":
    unittest.main()
