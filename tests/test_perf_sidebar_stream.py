"""Streaming must preserve both sidebar bindings without sorting unchanged rows."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ.setdefault("UMEKO_PET_TEST_MUTE", "1")

from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QSignalSpy
import shiboken6

from app.controller import Controller
from tests.test_preview_channel import isolated_test_module, qt_application


class SidebarStreamTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_application()

    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"UMEKO_DATA_DIR": home}))
        c = self.c = Controller(ROOT)
        self.addCleanup(c.close)
        self.project = c._ensure_project(home, reopen=True)
        c._sessions = [dict(id=sid, title=sid, workspace=home) for sid in ("a", "b")]
        self.meta = c.store.data["sessionMeta"]
        self.meta["b"] = {"lastTurn": {"state": "finished", "elapsed": 7}}
        view = c._view
        view.id, view.workspace, view.phase = "a", home, "running"
        view.messages = [{"role": "assistant", "text": "start"}]
        view.prompt_started_at = 1766650000000
        c._pool.touch(view, current=True)
        c.chatChanged.emit()

    def sessions(self):
        return [row for row in self.c.projectRows if row["kind"] == "session"]

    def test_text_only_skips_projection_but_still_publishes_chat(self):
        c = self.c
        rows = c.projectRows
        chat, sidebar = QSignalSpy(c.chatChanged), QSignalSpy(c.sidebarChanged)
        with patch.object(c, "_project_rows", wraps=c._project_rows) as build:
            for text in (" one", " two", " three"):
                c._handle_pi_event(c._view, {"type": "delta", "text": text})
                c._streaming_timer.stop()
                c._publish_stream()
            build.assert_not_called()
            self.assertIs(c.projectRows, rows)
            self.assertEqual((chat.count(), sidebar.count()), (3, 0))
            self.assertEqual(c.messageModel.message(0)["text"], "start one two three")
            c.chatChanged.emit()
            build.assert_called_once()

    def test_background_flags_and_activity_change_during_stream(self):
        c = self.c
        other = c._new_view()
        other.id, other.phase = "b", "running"
        c._pool.touch(other)
        c._publish_stream()
        self.assertTrue(self.sessions()[1]["running"])
        other.phase = "idle"
        self.meta["b"]["unread"] = True
        c._publish_stream()
        row = self.sessions()[1]
        self.assertFalse(row["running"])
        self.assertTrue(row["unread"])
        self.assertEqual(row["outcome"], "finished")
        self.meta["b"]["lastTurn"]["elapsed"] = 12
        c._publish_stream()
        self.assertEqual(self.sessions()[1]["lastElapsed"], 12)
        c._management_jobs.add("b")
        c._publish_stream()
        self.assertTrue(self.sessions()[1]["busy"])

    def test_hidden_history_does_not_queue_scans_or_interrupt_refresh(self):
        c = self.c
        c.toggleProject(self.project["id"])
        self.meta["b"]["lastTurn"] = None
        c._sessions[1].update(history=[{"role": "user"}], file="hidden.jsonl")
        self.project["name"] = "Collapsed"
        c._refresh_sidebar()
        c._publish_stream()
        self.assertEqual(c.projectRows[0]["title"], "Collapsed")
        self.assertNotIn("b", c._session_run_time_queue)
        c._sessions[1]["history"][0]["timestamp"] = 1766650000000
        c.toggleProject(self.project["id"])
        self.assertEqual(self.sessions()[1]["lastRunAt"], 1766650000000)
        c._sessions[1]["history"][0]["timestamp"] += 5000
        c._publish_stream()
        self.assertEqual([row["id"] for row in self.sessions()], ["b", "a"])
        self.assertEqual(self.sessions()[0]["lastRunAt"], 1766650005000)

    def test_background_prompt_moves_once_without_disturbing_active_chat(self):
        c = self.c
        c._view.draft = "unfinished follow-up"
        other = c._new_view()
        other.id, other.phase, other.action = "b", "loading", "prompt"
        other.workspace = self.project["path"]
        other.prompt_started, other.prompt_started_at = 100.0, 1766650005000
        c._pool.touch(other)
        c._publish_stream()
        self.assertEqual([row["id"] for row in self.sessions()], ["b", "a"])
        other.phase = "running"
        c._publish_stream()
        with patch.object(c, "_project_rows", wraps=c._project_rows) as build:
            for text in ("one", "two", "three"):
                other.messages.append({"role": "assistant", "text": text})
                c._publish_stream()
            build.assert_not_called()
        with patch("app.controller_runtime.time.time", return_value=1766650012.0):
            c._handle_pi_event(other, {"type": "done"})
        self.assertEqual([(row["id"], row["selected"]) for row in self.sessions()], [("b", False), ("a", True)])
        self.assertEqual(self.sessions()[0]["lastRunAt"], 1766650012000)
        self.assertEqual(c._view.draft, "unfinished follow-up")
        self.assertEqual(c.messageModel.message(0)["text"], "start")

    def test_stream_indexes_records_once_and_tracks_removal(self):
        c = self.c
        other = c._new_view()
        other.id, other.phase = "b", "running"
        c._pool.touch(other)
        with patch.object(c._pool, "find", wraps=c._pool.find) as find:
            c._refresh_sidebar()
            self.assertTrue(self.sessions()[1]["running"])
            with patch.object(c, "_project_rows", wraps=c._project_rows) as build:
                c._publish_stream()
                build.assert_not_called()
            c._pool.records.pop(other.key)
            c._publish_stream()
            self.assertFalse(self.sessions()[1]["running"])
            find.assert_not_called()
        c._sessions = [dict(c._sessions[0], title="Reloaded")]
        c._publish_stream()
        self.assertEqual([row["title"] for row in self.sessions()], ["Reloaded"])
        c.close()
        self.assertIsNone(c._sidebar_inputs)

    def test_show_more_reveals_live_status_without_rescanning_hidden_history(self):
        c = self.c
        c._sessions.extend(dict(id=sid, title=sid, workspace=self.project["path"]) for sid in "cdef")
        c._sessions[-1].update(history=[{"role": "user"}], file="hidden.jsonl")
        other = c._new_view()
        other.id, other.phase = "f", "running"
        c._pool.touch(other)
        c._publish_stream()
        self.assertEqual([r["id"] for r in self.sessions()], list("abcde"))
        self.assertNotIn("f", c._session_run_time_queue)
        resets = QSignalSpy(c.projectModel.modelReset)
        c.showMoreProjectSessions(self.project["id"])
        self.assertEqual([r["id"] for r in self.sessions()], list("abcdef"))
        self.assertTrue(self.sessions()[-1]["running"])
        with patch.object(c, "_project_rows", wraps=c._project_rows) as build:
            c._publish_stream()
            build.assert_not_called()
        other.phase = "idle"
        self.meta["f"] = {"unread": True}
        c._publish_stream()
        self.assertFalse(self.sessions()[-1]["running"])
        self.assertTrue(self.sessions()[-1]["unread"])
        self.assertEqual(resets.count(), 0)

    def test_remote_group_and_terminal_status_during_stream(self):
        c = self.c
        remote = c._ensure_project(str(Path(c._view.workspace) / "remote"), reopen=True)
        remote.update(environment="dev", remotePath="/work/demo", remotePlatform="linux")
        c._sessions[1]["workspace"] = remote["path"]
        c._publish_stream()
        self.assertEqual(c.projectRows[-2]["displayTitle"], "demo")
        self.assertEqual(self.sessions()[1]["projectId"], remote["id"])
        remote["remotePath"] = "/work/renamed"
        self.meta["b"]["lastTurn"].update(state="failed", elapsed=11)
        c._publish_stream()
        self.assertEqual(c.projectRows[-2]["displayTitle"], "renamed")
        self.assertEqual(self.sessions()[1]["outcome"], "failed")
        c.store.data["projects"].remove(remote)
        c.store.data["removedProjects"].append(remote["id"])
        c._publish_stream()
        self.assertEqual([row["id"] for row in self.sessions()], ["a"])

    def test_order_selection_and_visibility_invalidate_cached_rows(self):
        c = self.c
        self.meta["a"] = {"sidebarOrder": 1}
        c._publish_stream()
        self.assertEqual([r["id"] for r in self.sessions()], ["b", "a"])
        self.assertTrue(c.reorderProjectSession(self.project["id"], "a", "b", False))
        self.assertEqual([r["id"] for r in self.sessions()], ["a", "b"])
        c._view.id = "b"
        c._publish_stream()
        self.assertEqual([r["selected"] for r in self.sessions()], [False, True])
        c.toggleProject(self.project["id"])
        c._publish_stream()
        self.assertEqual(self.sessions(), [])
        c.toggleProject(self.project["id"])
        self.meta["a"]["archived"] = True
        c._publish_stream()
        self.assertEqual([r["id"] for r in self.sessions()], ["b"])
        c.toggleArchived()
        self.assertEqual([r["id"] for r in self.sessions()], ["a"])

    def test_cold_stream_and_timestamp_backfill(self):
        c = self.c
        c._view.phase = "idle"
        c.chatChanged.emit()
        self.assertIsNone(c._sidebar_inputs)
        c._view.phase = "running"
        path = str(Path(c._view.workspace) / "b.jsonl")
        c._sessions[1]["file"] = path
        c._session_run_times["b"] = (path, 1, 1, 0)
        with patch.object(c, "_project_rows", wraps=c._project_rows) as build:
            c._publish_stream()
            c._publish_stream()
            build.assert_called_once()
            timestamp = 1766650000000
            c._session_run_times["b"] = (path, 2, 2, timestamp)
            c._publish_stream()
            self.assertEqual(self.sessions()[1]["lastRunAt"], timestamp)
            self.assertEqual(build.call_count, 2)

    def test_cowork_keeps_its_own_refresh_and_invalidates_project_snapshot(self):
        c = self.c
        c._view.cowork = "office"
        with patch.object(c.cowork, "refresh_rows", wraps=c.cowork.refresh_rows) as refresh:
            c._publish_stream()
            refresh.assert_called_once()
        c._view.cowork = ""
        with patch.object(c, "_project_rows", wraps=c._project_rows) as build:
            c._publish_stream()
            build.assert_called_once()

    def test_offscreen_qml_tracks_pin_title_and_approval_without_reset(self):
        c = self.c
        resets = QSignalSpy(c.projectModel.modelReset)
        engine = QQmlApplicationEngine()
        self.addCleanup(shiboken6.delete, engine)
        engine.rootContext().setContextProperty("backend", c)
        engine.loadData(b"""
            import QtQuick
            Column {
                readonly property string selected: backend.projectRows.find(r => r.selected && r.kind === "session").id
                Repeater {
                    model: backend.projectModel
                    delegate: Text {
                        required property var row
                        text: row.kind === "session"
                            ? row.title + (row.pinned ? "*" : "") + (row.waiting ? "?" : "") : ""
                    }
                }
            }
        """)
        root = engine.rootObjects()[0]
        self.assertIsInstance(root, QQuickItem)

        def titles():
            return [item.property("text") for item in root.childItems() if item.property("text")]

        with patch.object(c, "_project_rows", wraps=c._project_rows) as build:
            c._publish_stream()
            build.assert_not_called()
            self.meta["b"]["pinned"] = True
            c._publish_stream()
            self.assertEqual(titles(), ["b*", "a"])
            c._sessions[1]["title"] = "Renamed"
            c._publish_stream()
            self.assertEqual(titles(), ["Renamed*", "a"])
            c._view.approval = {"id": "ask"}
            c._publish_stream()
            self.assertEqual(titles(), ["Renamed*", "a?"])
            self.assertEqual(root.property("selected"), "a")
            c.togglePinned("session", "b")
            self.assertEqual(titles(), ["a?", "Renamed"])
            self.assertEqual(build.call_count, 4)
            self.assertEqual(resets.count(), 0)


def load_tests(loader, tests, pattern):
    if __name__ == "__main__":
        return tests

    class Isolated(unittest.TestCase):
        def runTest(self):
            isolated_test_module(self, Path(__file__))

    return unittest.TestSuite([Isolated()])


if __name__ == "__main__":
    unittest.main(verbosity=2)
