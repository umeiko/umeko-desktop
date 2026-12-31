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

    def test_show_more_is_per_project_and_counts_only_its_visible_sessions(self):
        c = self.controller()
        a, b, remote = c.store.data["projects"]
        remote.update(environment="dev", remotePath="/work/remote")

        def sessions(project, count):
            return [dict(id=project["id"] + str(i), title=str(i), workspace=project["path"]) for i in range(count)]

        def visible():
            return [r["id"] for r in c.projectRows if r["kind"] == "session"]

        def more():
            return [r["ownerId"] for r in c.projectRows if r["kind"] == "projectMore"]

        loose = [dict(id=f"loose{i}", title=str(i)) for i in range(7)]
        c._sessions = loose + [dict(id="cowork", title="private", workspace=a["path"], cowork="office")]
        c.chatChanged.emit()
        self.assertEqual(more(), [])
        self.assertEqual(visible(), [s["id"] for s in loose])
        alpha, beta, gamma = sessions(a, 12), sessions(b, 5), sessions(remote, 6)
        c._sessions.extend(alpha + beta + gamma)
        c.chatChanged.emit()
        self.assertEqual(visible(), [s["id"] for s in alpha[:5] + beta + gamma[:5] + loose])
        self.assertEqual(more(), ["alpha", "gamma"])
        view = c._view
        with patch.object(c.store, "save") as save:
            c.showMoreProjectSessions("alpha")
            self.assertEqual(visible(), [s["id"] for s in alpha + beta + gamma[:5] + loose])
            self.assertEqual(more(), ["gamma"])
            c._sessions.append(dict(id="new", title="New", workspace=b["path"]))
            c.chatChanged.emit()
            self.assertEqual(more(), ["beta", "gamma"])
            c.showMoreProjectSessions("beta")
            c.toggleProject("alpha")
            self.assertEqual(visible(), [s["id"] for s in beta] + ["new"] + [s["id"] for s in gamma[:5] + loose])
            self.assertEqual(more(), ["gamma"])
            c.toggleProject("alpha")
            self.assertEqual(more(), ["alpha", "gamma"])
            self.assertIn("new", visible())
            self.assertIs(c._view, view)
            # Keep an explicit expansion across a catalog refresh, until
            # the user folds the project or removes it from the sidebar.
            new = c._sessions.pop()
            c.chatChanged.emit()
            self.assertNotIn("beta", more())
            c._sessions.append(new)
            c.chatChanged.emit()
            self.assertIn("new", visible())
            c.store.data["projects"].remove(b)
            c.chatChanged.emit()
            c.store.data["projects"].append(b)
            c.chatChanged.emit()
            self.assertIn("beta", more())
            self.assertNotIn("new", visible())
            save.assert_not_called()

    def test_auto_collapse_setting_updates_visible_projects_and_keeps_folder_state(self):
        c = self.controller()
        local, folded, remote = c.store.data["projects"]
        remote.update(environment="dev", remotePath="/work/remote")
        c._sessions = [dict(id=project["id"] + str(i), title=str(i), workspace=project["path"])
                       for project in (local, folded, remote) for i in range(7)]
        c._sessions.extend(dict(id=f"old{i}", title=str(i), workspace=local["path"]) for i in range(7))
        c.store.data["sessionMeta"].update({f"old{i}": {"archived": True} for i in range(7)})
        c._view.id = "alpha6"
        c.chatChanged.emit()
        c.toggleProject("beta")
        c.showMoreProjectSessions("alpha")

        def ids(kind):
            return [r["id"] for r in c.projectRows if r["kind"] == kind]

        self.assertEqual(ids("projectMore"), ["project-more:gamma"])
        self.assertTrue(c.saveDesktopSettings('{"autoCollapseProjectSessions":false}'))
        self.assertFalse(ids("projectMore"))
        self.assertFalse(any(r.get("hasMoreSessions") for r in c.projectRows))
        self.assertEqual(len(ids("session")), 14)
        self.assertNotIn("beta0", ids("session"))
        c.toggleArchived()
        self.assertEqual(len(ids("session")), 7)
        c.toggleArchived()
        c.toggleProject("gamma")
        c.toggleProject("gamma")
        self.assertEqual(len(ids("session")), 14)
        self.assertTrue(c.saveDesktopSettings('{"autoCollapseProjectSessions":true}'))
        self.assertEqual(ids("projectMore"), ["project-more:alpha", "project-more:gamma"])
        self.assertEqual(len(ids("session")), 10)
        self.assertIn("alpha6", ids("session"))
        self.assertNotIn("beta0", ids("session"))

    def test_picker_keeps_tree_compact_and_does_not_promote_viewed_history(self):
        c = self.controller()
        p = c.store.data["projects"][0]
        c._sessions = [dict(id=str(i), title="Task " + str(i), workspace=p["path"],
                            file=f"hidden-{i}.jsonl") for i in range(12)]
        meta = c.store.data["sessionMeta"]
        meta["0"] = {"pinned": True}
        meta["8"] = {"sidebarOrder": 1}
        c._view.id = "8"
        c.chatChanged.emit()
        rows = lambda: [r["id"] for r in c.projectRows if r["kind"] == "session"]
        self.assertEqual(rows(), list("01238"))
        picker = c.sidebarPicker
        with patch.object(c.store, "save") as save:
            picker.begin("alpha")
            self.assertEqual(picker.rowCount(), 12)
            self.assertEqual(picker.at(11)["id"], "8")
            self.assertEqual(picker.at(4)["id"], "4")
            self.assertNotIn("7", c._session_run_time_queue)
            picker.search("  TASK 1 ")
            self.assertEqual(picker.rowCount(), 3)
            c._sessions[1]["title"] = "Renamed"
            c.chatChanged.emit()
            self.assertEqual(picker.rowCount(), 2)
            self.assertEqual(picker.at(0)["id"], "10")
            self.assertFalse(picker.at(-1))
            picker.end()
            self.assertEqual(picker.rowCount(), 0)
            self.assertEqual(rows(), list("01238"))
            c._view.id = "0"
            c.chatChanged.emit()
            self.assertEqual(rows(), list("01234"))
            save.assert_not_called()

    def test_recent_picker_includes_collapsed_projects_but_excludes_archived_and_cowork(self):
        c = self.controller()
        a, b, g = c.store.data["projects"]
        g["archived"] = True
        c._sessions = [dict(id=str(i), title=str(i), workspace=a["path"],
                            lastRunAt=1760000000000 + i * 1000) for i in range(64)]
        c._sessions += [dict(id="hidden", title="Hidden", workspace=b["path"], lastRunAt=1760011110000),
                        dict(id="cw", title="CW", cowork="other", workspace=a["path"], lastRunAt=1760011119999),
                        dict(id="old", title="Old", workspace=g["path"], lastRunAt=1760011119999),
                        dict(id="loose", title="Loose", workspace="", lastRunAt=1760011110001)]
        c.store.data["sessionMeta"].update({"63": {"archived": True}, "1": {"pinned": True},
                                            "62": {"sidebarOrder": 9}})
        c.toggleProject("beta")
        picker = c.sidebarPicker
        picker.begin("")
        self.assertEqual(picker.rowCount(), 50)
        self.assertEqual([picker.at(i)["id"] for i in range(3)], ["loose", "hidden", "62"])
        picker.search("BETa")
        self.assertEqual(picker.rowCount(), 1)
        self.assertEqual(picker.at(0)["id"], "hidden")
        c.toggleArchived()
        self.assertEqual(picker.rowCount(), 0)
        picker.begin("alpha")
        self.assertEqual(picker.rowCount(), 1)
        self.assertEqual(picker.at(0)["id"], "63")
        picker.end()

    def test_reordering_the_preview_keeps_unranked_tail_and_respects_pin_groups(self):
        c = self.controller()
        project = c.store.data["projects"][0]
        c._sessions = [dict(id=s, title=s, workspace=project["path"]) for s in "abcdefgh"]
        meta = c.store.data["sessionMeta"]
        meta.update(h={"pinned": True}, b={"sidebarOrder": 2}, f={"sidebarOrder": 1})
        c.chatChanged.emit()

        def order():
            return "".join(r["id"] for r in c.projectRows if r["kind"] == "session")

        self.assertEqual(order(), "hacde")
        self.assertFalse(c.reorderProjectSession("alpha", "a", "h", False))
        self.assertFalse(c.reorderProjectSession("alpha", "g", "a", False))
        self.assertTrue(c.reorderProjectSession("alpha", "e", "a", False))
        self.assertEqual(order(), "heacd")
        self.assertNotIn("sidebarOrder", meta["h"])
        c.showMoreProjectSessions("alpha")
        self.assertEqual(order(), "heacdgfb")
        self.assertTrue(c.moveProject("beta", "alpha"))
        self.assertEqual(self.rows(c), ["Beta", "Alpha", "Gamma"])
        self.assertEqual(order(), "heacdgfb")

    def test_search_expands_only_the_matching_list_after_archive_filtering(self):
        c = self.controller()
        project = c.store.data["projects"][0]
        c._sessions = [dict(id=str(i), title=str(i), workspace=project["path"]) for i in range(12)]
        c.store.data["sessionMeta"].update({str(i): {"archived": True} for i in range(6, 12)})
        c.store.data["activeProject"] = project["id"]
        c._view.id = "11"
        c.chatChanged.emit()
        c.toggleProject("alpha")
        c.chatSearch.jumpReady.emit(-1, "")
        self.assertFalse(c.showArchived)
        self.assertTrue(c.projectRows[0]["collapsed"])
        c.chatSearch.jumpReady.emit(0, "entry")
        self.assertTrue(c.showArchived)
        self.assertEqual([r["id"] for r in c.projectRows if r["kind"] == "session" and r["selected"]], ["11"])
        c.toggleArchived()
        self.assertEqual([r["id"] for r in c.projectRows if r["kind"] == "session"], list("01234"))
        self.assertEqual(c.projectRows[6]["kind"], "projectMore")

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
