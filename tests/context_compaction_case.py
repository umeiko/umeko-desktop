"""Circle click -> anchored action -> real embedded Pi with a local provider."""
import copy
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ.setdefault("UMEKO_LANGUAGE", "zh")

from PySide6.QtCore import Qt, QUrl, QObject, QProcess, QMetaObject
from PySide6.QtGui import QFontDatabase
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from app.controller import Controller
from app.integration import Completion
from app.syntax_highlight import register_text_types
from app.transcript_index import PAGE_ROWS, TranscriptRepository


class FixtureProvider:
    ready = True

    def __init__(self):
        self.calls = []
        self.block_next = False
        self.block_summary = False
        self.fail_summary = False
        self.entered = threading.Event()
        self.release = threading.Event()

    def complete(self, model, messages, tools, max_tokens):
        self.calls.append({"messages": copy.deepcopy(messages), "tools": bool(tools),
                           "model": model, "tool_count": len(tools or ())})
        if (tools and self.block_next) or (not tools and self.block_summary):
            self.block_next = self.block_summary = False
            self.entered.set()
            # The test owns this request's lifetime. Expiring independently of
            # QML readiness can turn a running-row assertion into a failure row.
            # tearDown also releases it when an assertion fails.
            self.release.wait()
        if not tools and self.fail_summary:
            raise ValueError("测试压缩失败：请稍后重试")
        return Completion("本轮已收到。" if tools else "## 当前任务\n保留测试任务及重要决定。", input_tokens=600, output_tokens=20)

    def describe_calls_since(self, count):
        result = []
        for call in self.calls[count:]:
            contents = [str(row.get("content", "")) for row in call["messages"]]
            pet = any("Widget update from" in body and "(desktop-pet)" in body for body in contents)
            result.append({"model": call["model"], "tool_count": call["tool_count"],
                           "roles": [row.get("role") for row in call["messages"]],
                           "kind": "desktop-pet" if pet else "chat" if call["tools"] else "summary/other"})
        return result


def items(window):
    stack = [window.contentItem()]
    while stack:
        item = stack.pop()
        yield item
        stack.extend(item.childItems())


class ContextCompactionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if not QFontDatabase.families() and os.name == "nt":
            QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts/msyh.ttc"))
        register_text_types()
        # Test launchers can inject a hidden-child preload without weakening
        # production's deliberate NODE_OPTIONS filtering.
        preload = os.environ.get("UMEKO_TEST_NODE_PRELOAD")
        if preload:
            from app import pi_runtime
            original = pi_runtime.node_environment
            def hidden_environment(values=None):
                return {**original(values), "NODE_OPTIONS": "--require=" + json.dumps(preload)}
            cls.node_patch = patch.object(pi_runtime, "node_environment", hidden_environment)
            cls.node_patch.start()
            from app import pi_sessions
            class HiddenChildProcess(QProcess):
                def setProcessEnvironment(self, environment):
                    environment.insert("NODE_OPTIONS", "--require=" + json.dumps(preload))
                    super().setProcessEnvironment(environment)
            cls.pool_patch = patch.object(pi_sessions, "QProcess", HiddenChildProcess)
            cls.pool_patch.start()

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "node_patch"):
            cls.node_patch.stop()
            cls.pool_patch.stop()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="umeko-context-ui-")
        self.path = Path(self.temp.name)
        self.env = patch.dict(os.environ, {"UMEKO_DATA_DIR": str(self.path / "data")})
        self.env.start()
        agent, workspace = self.path / "agent", self.path / "workspace"
        agent.mkdir(); workspace.mkdir()
        (agent / "settings.json").write_text(json.dumps({"compaction": {"keepRecentTokens": 50, "reserveTokens": 100}}), encoding="utf-8")
        # Keep the recorded requests scoped to this conversation, not a timed pet wake.
        plugins = self.path / "data" / "desktop-plugins"
        plugins.mkdir(parents=True)
        (plugins / "settings.json").write_text(
            json.dumps({"config": {"desktop-pet": {"visible": False}}}), encoding="utf-8")
        self.backend = Controller(ROOT)
        self.backend.store.data['desktop']['composerSuggestions'] = False
        self.model_resets = []
        self.backend.messageModel.modelReset.connect(lambda: self.model_resets.append(self.backend._view.key))
        self.adapter = FixtureProvider()
        self.backend.adapter = self.backend.gateway.adapter = self.adapter
        self.backend.store.data.update(selectedProvider="fixture", selectedModel="Fixture", providers=[{
            "id": "fixture", "name": "Local fixture", "api": "internal", "baseUrl": "", "key": "",
            "models": [{"upstream": "fixture-model", "alias": "Fixture", "contextWindow": 128000}]}])
        self.backend.store.data["agent"].update(agentDir=str(agent), autoCompaction=False)
        self.backend.setWorkspace(QUrl.fromLocalFile(str(workspace)).toString())
        self.backend._view.model, self.backend._view.provider = "Fixture", "fixture"
        self.events, self.notices = [], []
        self.backend._pool.event.connect(lambda _record, event: self.events.append(copy.deepcopy(event)))
        self.backend.toast.connect(self.notices.append)
        self.engine = QQmlApplicationEngine()
        self.engine.rootContext().setContextProperty("backend", self.backend)
        self.engine.load(QUrl.fromLocalFile(str(ROOT / "app/qml/Main.qml")))
        self.assertTrue(self.engine.rootObjects(), "QML failed to load")
        # This offscreen fixture has no continuous render-loop budget for the
        # window's asynchronous incubation controller. Build QML delegates
        # synchronously; Pi, provider requests and model updates remain real
        # and asynchronous. Their state, rather than frame timing, is tested.
        self.engine.setIncubationController(None)
        self.window = self.engine.rootObjects()[0]
        self.window.setProperty("page", "chat")
        self.window.setWidth(1300); self.window.setHeight(1000)
        self.backend.changed.emit()
        QTest.qWait(60)

    def tearDown(self):
        self.adapter.release.set()
        self.backend.close()
        self.window.close()
        import shiboken6
        shiboken6.delete(self.engine)
        self.env.stop()
        self.temp.cleanup()

    def wait_for(self, predicate, timeout=20):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            QTest.qWait(20)
        self.assertTrue(predicate(), {"events": [{key: event[key] for key in ("type", "action", "message", "state") if key in event} for event in self.events[-8:]], "notices": self.notices})

    def find(self, name):
        return next((item for item in items(self.window) if item.objectName() == name), None)

    def click(self, name):
        self.wait_for(lambda: self.find(name) is not None and self.find(name).isVisible())
        self.window.grabWindow()  # Finish virtual-list polish before mapping the input target.
        item = self.find(name)
        point = item.mapToScene(item.boundingRect().center()).toPoint()
        self.assertTrue(self.window.contentItem().contains(point), (name, point))
        QTest.mouseMove(self.window, point)
        # QTest's QWindow mouseMove processes queued events. Cold history can
        # hydrate and move this delegate then, so map the current target after
        # those events and the resulting layout polish, just before the click.
        self.window.grabWindow()
        item = self.find(name)
        self.assertIsNotNone(item, name)
        point = item.mapToScene(item.boundingRect().center()).toPoint()
        self.assertTrue(self.window.contentItem().contains(point), (name, point))
        QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(30)
        return item

    def enter(self, text):
        prompt = self.find("promptInput")
        prompt.setProperty("text", text); prompt.forceActiveFocus()
        QTest.keyClick(self.window, Qt.Key_Return)
        QTest.qWait(20)

    def send_and_wait(self, text):
        count = len([event for event in self.events if event.get("type") == "done"])
        self.enter(text)
        self.wait_for(lambda: len([e for e in self.events if e.get("type") == "done"]) > count and not self.backend.busy)

    def seed(self):
        for index in range(3):
            self.send_and_wait(f"任务材料 {index}：" + "fixture information " * 180)

    def open_popup(self):
        popup = self.window.findChild(QObject, "compactContextPopup")
        if popup is not None and popup.property("visible") and not popup.property("desiredOpen"):
            self.wait_for(lambda: not popup.property("visible"))
        self.click("contextUsageMouse")
        # Content becomes opaque before the PID geometry settles; the action can
        # still be clipped then, so a real mouse click may dismiss the popup.
        self.wait_for(lambda: (popup := self.window.findChild(QObject, "compactContextPopup")) is not None
                      and popup.property("visible") and popup.property("desiredOpen")
                      and popup.property("contentOpacity") > 0.98 and not popup.property("animating"))

    def wait_popup_closed(self):
        self.wait_for(lambda: (popup := self.window.findChild(QObject, "compactContextPopup")) is None
                      or not popup.property("visible"))

    def close_popup(self):
        self.click("contextUsageMouse")
        self.wait_popup_closed()

    def event_row(self):
        return next((item for item in items(self.window)
                     if item.objectName().startswith("compactionEvent_") and item.isVisible()), None)

    def click_event_toggle(self, index):
        # A result changes the row height and schedules tail restoration. A
        # cached delegate being visible does not mean its header is in the
        # clipped viewport. Use the real history-navigation hook first.
        from PySide6.QtCore import Q_ARG
        conversation = self.find("conversation")
        self.assertTrue(QMetaObject.invokeMethod(conversation, "jumpToMessage", Q_ARG("QVariant", int(index))))
        self.wait_for(lambda: not conversation.property("restoring")
                      and self.backend.messageModel.isReady(int(index))
                      and (toggle := self.find("compactionEventToggle_" + index)) is not None
                      and toggle.isVisible()
                      and conversation.contains(toggle.mapToItem(conversation, toggle.boundingRect().center())))
        toggle = self.find("compactionEventToggle_" + index)
        point = toggle.mapToItem(conversation, toggle.boundingRect().center())
        self.assertTrue(conversation.contains(point), (index, point, conversation.height()))
        toggle = self.click("compactionEventToggle_" + index)
        row = toggle.parentItem().parentItem()
        self.assertEqual(row.objectName(), "compactionEvent_" + index)
        return row

    def begin_compaction(self):
        self.adapter.release.clear(); self.adapter.entered.clear(); self.adapter.block_summary = True
        self.open_popup()
        self.assertTrue(self.find("compactContextAction").isEnabled())
        self.click("compactContextAction")
        self.wait_popup_closed()
        self.wait_for(self.adapter.entered.is_set)
        self.wait_for(lambda: self.event_row() is not None and self.event_row().property("eventState") == "running")
        row = self.event_row()
        self.assertTrue(self.backend.compacting)
        self.compaction_record = self.backend._view
        self.compaction_session = (self.compaction_record.id, self.compaction_record.file)
        self.compaction_event_id = self.compaction_record.compaction_event_id
        self.compaction_reset_count = len(self.model_resets)
        name = row.objectName()
        index = name.rsplit("_", 1)[1]
        self.click_event_toggle(index)
        self.wait_for(lambda: row.property("expanded"))
        self.assertTrue(self.find("compactionEventDetails_" + index).isVisible())
        return row, name, index

    def assert_local_style(self, index):
        for prefix in ("assistantAvatar_", "messageBubble_", "messageActions_", "replyEndMascot_"):
            item = self.find(prefix + index)
            self.assertIsNotNone(item, prefix)
            self.assertFalse(item.isVisible(), prefix)

    def assert_finished(self, state, row, name, index):
        self.adapter.release.set()
        self.wait_for(lambda: not self.backend.busy and row.property("eventState") == state)
        self.assertIs(self.find(name), row, "Terminal result must update the original QML row")
        self.assertEqual(len(self.model_resets), self.compaction_reset_count,
                         "Finishing compaction must not reset the conversation model")
        record = row.property("record")
        if hasattr(record, "toVariant"):
            record = record.toVariant()
        self.assertEqual(record["eventId"], self.compaction_event_id)
        self.assertIs(self.backend._view, self.compaction_record, "Compaction must keep the current conversation")
        self.assertEqual((self.backend._view.id, self.backend._view.file), self.compaction_session)
        self.assertTrue(row.property("expanded"), "Updating a result must preserve disclosure state")
        self.assertEqual(len([item for item in items(self.window) if item.objectName().startswith("compactionEvent_") and item.isVisible()]), 1)
        self.assert_local_style(index)
        entries = [json.loads(line) for line in Path(self.backend._view.file).read_text(encoding="utf-8").splitlines()]
        events = [entry for entry in entries if entry.get("customType") == "umeko-compaction"]
        self.assertEqual([entry["data"]["state"] for entry in events], ["running", state])
        self.assertEqual(events[0]["data"]["eventId"], events[-1]["data"]["eventId"])
        self.assertEqual(events[-1]["data"]["eventId"], self.compaction_event_id)
        self.assertEqual(events[-1]["data"]["version"], 2)
        self.assertNotIn("umeko-compaction", json.dumps([call["messages"] for call in self.adapter.calls], ensure_ascii=False))
        return events[-1]["data"]

    def test_circle_compacts_in_place_and_busy_action_is_disabled(self):
        self.seed()
        calls = len(self.adapter.calls)
        self.enter("/compact ordinary composer message")
        self.assertEqual(len(self.adapter.calls), calls, "Unrecognized slash input stays in the composer")
        self.assertEqual(self.find('promptInput').property('text'), '/compact ordinary composer message')
        self.adapter.block_next = True
        self.enter("继续当前任务")
        self.wait_for(self.adapter.entered.is_set)
        self.open_popup()
        self.assertFalse(self.find("compactContextAction").isEnabled())
        self.backend.compactSession()
        self.assertFalse(any(not call["tools"] for call in self.adapter.calls))
        self.adapter.release.set()
        self.wait_for(lambda: not self.backend.busy)
        self.close_popup()
        row, name, index = self.begin_compaction()
        self.open_popup()
        self.assertFalse(self.find("compactContextAction").isEnabled())
        self.close_popup()
        details = self.assert_finished("success", row, name, index)
        self.assertIn("保留测试任务", details["summary"])
        self.assertIsInstance(details["before"], (int, float))
        self.assertTrue(details["afterEstimated"])
        self.click_event_toggle(index)
        self.wait_for(lambda: not row.property("expanded"))
        repository = TranscriptRepository(self.path / "cold-cache")
        self.backend._view.transcript = repository.open(Path(self.backend._view.file))
        self.backend._view.messages = []
        self.backend.chatChanged.emit()
        # Cold rows can exist in the cache before the asynchronous viewport
        # restoration has positioned them. Scroll as a user would before clicking.
        conversation = self.find("conversation")
        self.assertTrue(QMetaObject.invokeMethod(conversation, "jumpToLatest"))
        self.wait_for(lambda: not conversation.property("restoring")
                      and self.backend.messageModel.isReady(int(index))
                      and self.event_row() is not None and self.event_row().property("eventState") == "success")
        self.assertFalse(self.event_row().property("expanded"))
        cold_index = self.event_row().objectName().rsplit("_", 1)[1]
        cold_row = self.click_event_toggle(cold_index)
        self.wait_for(lambda: self.find("compactionEvent_" + cold_index) is cold_row
                      and cold_row.property("expanded"))
        self.assertIn("保留测试任务", self.find("compactionEventDetails_" + cold_index).property("text"))

    def test_failure_updates_the_running_row(self):
        self.seed()
        self.adapter.fail_summary = True
        row, name, index = self.begin_compaction()
        details = self.assert_finished("failure", row, name, index)
        self.assertTrue(details["error"])
        self.assertFalse(details["summary"])
        self.assertNotIn("Traceback", self.find("compactionEventDetails_" + index).property("text"))

    def test_process_interruption_finishes_live_and_cold_history(self):
        self.seed()
        self.begin_compaction()
        record = self.backend._view
        file = Path(record.file)
        entries = lambda: [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()]
        before = entries()
        start = next(entry for entry in before if entry.get("customType") == "umeko-compaction")
        event_id = start["data"]["eventId"]
        model_entries = [entry for entry in before if entry.get("type") == "message"]
        calls = len(self.adapter.calls)
        # Move the live event into the same SQLite/paged path used by long chats.
        self.backend._queue_transcript_index(record, canonical=True)
        self.wait_for(lambda: not record.index_running and record.transcript is not None)
        self.wait_for(lambda: self.event_row() is not None and self.event_row().property("eventState") == "running")
        self.assertTrue(self.backend.busy)
        self.assertTrue(self.backend.compacting)
        record.process.kill()
        self.wait_for(lambda: record.process is None and not self.backend.busy and not self.backend.compacting)
        self.wait_for(lambda: self.event_row() is not None and self.event_row().property("eventState") == "failure")

        self.adapter.release.set()
        self.assertEqual([entry for entry in entries() if entry.get("type") == "message"], model_entries)
        self.assertEqual(len(self.adapter.calls), calls, self.adapter.describe_calls_since(calls))
        self.assertNotIn(event_id, json.dumps([call["messages"] for call in self.adapter.calls]))
        self.assertEqual([entry["data"]["state"] for entry in entries()
                          if entry.get("customType") == "umeko-compaction"], ["running"])
        # Reopen both a new index and the existing SQLite index, not just a live copy.
        for directory in (self.path / "cold-interrupted", self.backend.transcripts.directory):
            repository = TranscriptRepository(directory)
            snapshot = repository.open(file)
            rows = [value for page in range((snapshot.count + PAGE_ROWS - 1) // PAGE_ROWS)
                    for value in snapshot.page(page).values()]
            row = next(value for value in rows if value.get("compaction", {}).get("eventId") == event_id)
            self.assertEqual(row["entryId"], start["id"])
            self.assertEqual(row["compaction"]["state"], "failure")
            self.assertIn("interrupted", row["compaction"]["error"].lower())
        record.transcript, record.messages = snapshot, []
        self.backend.chatChanged.emit()
        self.wait_for(lambda: self.event_row() is not None and self.event_row().property("eventState") == "failure")

    def test_process_interruption_finishes_live_tail(self):
        self.seed()
        row, name, index = self.begin_compaction()
        record = self.backend._view
        file = Path(record.file)
        before = file.read_text(encoding="utf-8")
        record.process.kill()
        self.wait_for(lambda: record.process is None and not self.backend.busy and not self.backend.compacting)
        self.wait_for(lambda: row.property("eventState") == "failure")
        self.assertIs(self.find(name), row)
        self.assert_local_style(index)
        self.assertEqual(record.messages[-1]["text"], "")
        self.assertIn("interrupted", record.messages[-1]["compaction"]["error"].lower())
        self.assertEqual(file.read_text(encoding="utf-8"), before)


if __name__ == "__main__":
    if "--mutation" in sys.argv:
        sys.argv.remove("--mutation")
        from app.controller_runtime import PiControllerMixin
        original = PiControllerMixin._request_compaction
        with patch.object(PiControllerMixin, "_request_compaction", lambda self: False):
            result = unittest.main(exit=False).result
        print("MUTATION_RESTORED=" + str(PiControllerMixin._request_compaction is original))
        sys.exit(0 if result.wasSuccessful() else 1)
    unittest.main()
