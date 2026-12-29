"""End-to-end UI smoke test for experimental async auto-compaction:
ring popup switcher -> adaptive threshold trigger -> ring breathing + gray running tag ->
non-blocking concurrent conversation -> bottom splice + gray completed tag -> cold reopen.
"""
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

from PySide6.QtCore import Qt, QUrl, QObject, QProcess, QPoint
from PySide6.QtGui import QFontDatabase
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.controller import Controller
from app.integration import Completion
from app.storage import Store
from app.syntax_highlight import register_text_types
from app.transcript_index import TranscriptRepository


class AsyncCompactionFixtureProvider:
    ready = True

    def __init__(self):
        self.calls = []
        self.block_summary = True
        self.summary_entered = threading.Event()
        self.summary_release = threading.Event()
        self.input_tokens = 2800  # Exceeds 62% of 4000-token context window (2480), below sync threshold (3600)

    def complete(self, model, messages, tools, max_tokens):
        self.calls.append({"model": model, "messages": copy.deepcopy(messages), "tools": bool(tools)})
        if not tools:
            if self.block_summary:
                self.summary_entered.set()
                self.summary_release.wait()
            return Completion("## 后台压缩摘要\n保留早期任务与关键上下文。", input_tokens=900, output_tokens=40)
        return Completion("收到，正常继续对话。", input_tokens=self.input_tokens, output_tokens=30)


def items(window):
    stack = [window.contentItem()]
    while stack:
        item = stack.pop()
        yield item
        stack.extend(item.childItems())


class AsyncCompactionUiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if not QFontDatabase.families() and os.name == "nt":
            QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts/msyh.ttc"))
        register_text_types()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="umeko-async-ui-")
        self.path = Path(self.temp.name)
        self.env = patch.dict(os.environ, {"UMEKO_DATA_DIR": str(self.path / "data")})
        self.env.start()
        # A timed pet greeting would share the adapter and race the final chat request.
        plugins = self.path / "data/desktop-plugins/settings.json"
        plugins.parent.mkdir(parents=True)
        plugins.write_text(json.dumps({"enabled": {"desktop-pet": False}}), encoding="utf-8")
        agent, workspace = self.path / "agent", self.path / "workspace"
        agent.mkdir()
        workspace.mkdir()
        (agent / "settings.json").write_text(
            json.dumps({"compaction": {"keepRecentTokens": 200, "reserveTokens": 400}}),
            encoding="utf-8",
        )
        self.backend = Controller(ROOT)
        self.adapter = AsyncCompactionFixtureProvider()
        self.backend.adapter = self.backend.gateway.adapter = self.adapter
        self.backend.store.data.update(
            selectedProvider="fixture",
            selectedModel="Fixture4K",
            providers=[{
                "id": "fixture",
                "name": "Local fixture",
                "api": "internal",
                "baseUrl": "",
                "key": "",
                "models": [{"upstream": "fixture-4k", "alias": "Fixture4K", "contextWindow": 4000}],
            }, {
                "id": "summary", "name": "Summaries", "api": "internal", "baseUrl": "", "key": "",
                "models": [{"upstream": "summary-32k", "alias": "Summary32K", "contextWindow": 32000}],
            }],
        )
        # Only compaction should issue a tool-free model call in this fixture.
        self.backend.store.data["desktop"]["composerSuggestions"] = False
        self.backend.store.data["desktop"]["autoTitleEnabled"] = False
        self.backend.store.data["agent"].update(
            agentDir=str(agent),
            autoCompaction=True,
            asyncAutoCompaction=False,
        )
        self.backend.setWorkspace(QUrl.fromLocalFile(str(workspace)).toString())
        self.backend._view.model, self.backend._view.provider = "Fixture4K", "fixture"
        self.events = []
        self.backend._pool.event.connect(lambda _record, event: self.events.append(copy.deepcopy(event)))
        self.engine = QQmlApplicationEngine()
        self.engine.rootContext().setContextProperty("backend", self.backend)
        self.engine.load(QUrl.fromLocalFile(str(ROOT / "app/qml/Main.qml")))
        self.assertTrue(self.engine.rootObjects(), "QML failed to load")
        self.engine.setIncubationController(None)
        self.window = self.engine.rootObjects()[0]
        self.window.setProperty("page", "chat")
        self.window.setWidth(1300)
        self.window.setHeight(1000)
        self.backend.changed.emit()
        QTest.qWait(60)

    def tearDown(self):
        self.adapter.summary_release.set()
        self.backend.close()
        self.window.close()
        import shiboken6
        shiboken6.delete(self.engine)
        self.env.stop()
        self.temp.cleanup()

    def wait_for(self, predicate, timeout=25):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            QTest.qWait(20)
        self.assertTrue(predicate(), {"events": self.events[-10:]})

    def find(self, name):
        return next((item for item in items(self.window) if item.objectName() == name), None)

    def click(self, name):
        self.wait_for(lambda: self.find(name) is not None and self.find(name).isVisible())
        self.window.grabWindow()
        item = self.find(name)
        point = item.mapToScene(item.boundingRect().center()).toPoint()
        QTest.mouseMove(self.window, point)
        self.window.grabWindow()
        item = self.find(name)
        point = item.mapToScene(item.boundingRect().center()).toPoint()
        QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(30)
        return item

    def open_popup(self):
        self.click("contextUsageMouse")
        self.wait_for(
            lambda: (popup := self.window.findChild(QObject, "compactContextPopup")) is not None
            and popup.property("visible")
            and popup.property("desiredOpen")
            and popup.property("contentOpacity") > 0.98
            and not popup.property("animating")
        )

    def send_and_wait(self, text):
        done_count = len([e for e in self.events if e.get("type") == "done"])
        prompt = self.find("promptInput")
        prompt.setProperty("text", text)
        prompt.forceActiveFocus()
        QTest.keyClick(self.window, Qt.Key_Return)
        self.wait_for(lambda: len([e for e in self.events if e.get("type") == "done"]) > done_count and not self.backend.busy)

    def open_picker(self):
        popup = self.window.findChild(QObject, "compactContextPopup")
        self.click("chooseCompactionModel")
        self.wait_for(lambda: popup.property("choosingModel") and not popup.property("animating"))
        self.assertTrue(popup.property("desiredOpen"))
        self.assertFalse(self.window.findChild(QObject, "modelPopup").property("desiredOpen"))
        self.assertTrue(self.find("followChatCompactionModel").isVisible())
        self.assertFalse(self.find("chooseCompactionModel").isVisible())
        self.assertFalse(self.find("reasoningControls").isVisible())
        self.assertTrue(self.find("modelSearch").hasActiveFocus())
        return popup

    def choose_compaction_model(self, option, expected):
        self.open_popup()
        self.assertEqual(self.find("compactionModelValue").property("text"), expected)
        popup = self.open_picker()
        self.click(option)
        self.wait_for(lambda: not popup.property("desiredOpen"))

    def test_context_menu_outside_steps_back_and_ring_closes_both_levels(self):
        def outside():
            QTest.mouseClick(self.window, Qt.LeftButton, Qt.NoModifier, QPoint(self.window.width() - 80, 200))
            QTest.qWait(30)

        self.open_popup()
        popup = self.open_picker()
        self.click("modelSearch")
        self.assertTrue(popup.property("choosingModel"))
        outside()
        self.assertTrue(popup.property("desiredOpen"))
        self.assertFalse(popup.property("choosingModel"))
        self.assertTrue(self.find("chooseCompactionModel").isVisible())
        outside()
        self.assertFalse(popup.property("desiredOpen"))

        self.open_popup()
        self.click("contextUsageMouse")
        self.assertFalse(popup.property("desiredOpen"))
        self.open_popup()
        self.open_picker()
        self.click("contextUsageMouse")
        self.assertFalse(popup.property("desiredOpen"))
        self.open_popup()
        self.assertFalse(popup.property("choosingModel"))
        self.open_picker()
        QTest.keyClick(self.window, Qt.Key_Escape)
        self.wait_for(lambda: not popup.property("choosingModel") and not popup.property("animating"), 3)
        self.assertTrue(popup.property("desiredOpen"))
        self.click("chooseCompactionModel")
        self.click("contextUsageMouse")
        self.wait_for(lambda: not popup.property("visible"), 3)
        self.assertFalse(self.window.findChild(QObject, "modelPopup").property("visible"))
        self.assertFalse(self.backend.compactionModel["alias"])

    def test_compaction_picker_persists_only_for_this_session_and_can_follow_again(self):
        self.choose_compaction_model("modelOption_summary_Summary32K", "跟随主会话")
        selection = {"provider": "summary", "alias": "Summary32K"}
        self.assertEqual(self.backend.compactionModel["alias"], "Summary32K")
        self.assertEqual(self.backend.modelSelection, {"provider": "fixture", "model": "Fixture4K"})
        self.adapter.input_tokens = 1200
        self.send_and_wait("保持本次对话的压缩模型选择")
        original = self.backend.activeSession
        self.assertEqual(Store(self.backend.store.directory).data["sessionMeta"][original]["compactionModel"], selection)
        self.backend.newSession()
        self.assertFalse(self.backend.compactionModel["alias"])
        self.backend.openSession(original)
        self.wait_for(lambda: self.backend.compactionModel["alias"] == "Summary32K")
        self.choose_compaction_model("followChatCompactionModel", "Summary32K")
        self.assertNotIn("compactionModel", Store(self.backend.store.directory).data["sessionMeta"][original])
        self.assertFalse(self.backend.compactionModel["alias"])
        self.assertEqual(self.backend.modelSelection["model"], "Fixture4K")
        self.click("modelSelector")
        popup = self.window.findChild(QObject, "modelPopup")
        self.wait_for(lambda: popup.property("desiredOpen") and not popup.property("animating"))
        self.assertTrue(self.find("reasoningControls").isVisible())
        self.assertFalse(self.find("followChatCompactionModel").isVisible())
        self.click("modelOption_summary_Summary32K")
        self.assertEqual(self.backend.modelSelection["model"], "Summary32K")
        self.assertFalse(self.backend.compactionModel["alias"])

    def test_ring_switcher_breathing_non_blocking_chat_and_bottom_splice(self):
        # 1. Open context ring popup and enable experimental async auto-compaction switcher
        self.open_popup()
        toggle = self.find("asyncAutoCompactionToggle")
        badge = self.find("asyncAutoCompactionBadge")
        self.assertIsNotNone(toggle)
        self.assertIsNotNone(badge)
        self.assertTrue(badge.isVisible())
        self.assertFalse(toggle.property("checked"))
        self.click("asyncAutoCompactionToggle")
        self.wait_for(lambda: self.backend.store.data["agent"]["asyncAutoCompaction"] is True)
        self.assertTrue(toggle.property("checked"))
        self.click("contextUsageMouse")

        # 2. Send enough conversation to cross the 4k-window adaptive async threshold (~2480 tokens)
        self.adapter.input_tokens = 1200
        self.send_and_wait("早期背景材料 1：" + "context details " * 45)
        self.send_and_wait("早期背景材料 2：" + "context details " * 45)
        self.assertTrue(self.backend.setCompactionModel("summary", "Summary32K"))
        self.adapter.input_tokens = 2800
        self.send_and_wait("早期背景材料 3：" + "context details " * 45)

        # 3. Background async compaction starts automatically without blocking!
        self.wait_for(self.adapter.summary_entered.is_set)
        self.assertEqual(next(c for c in self.adapter.calls if not c["tools"])["model"], "summary-32k")
        self.assertEqual(next(c for c in self.adapter.calls if c["tools"])["model"], "fixture-4k")
        self.wait_for(lambda: self.backend.asyncCompacting)
        self.assertFalse(self.backend.busy)
        self.assertFalse(self.backend.compacting)

        # Verify ring breathing animation is active
        breath = self.window.findChild(QObject, "contextUsageBreathAnimation")
        halo = self.find("contextUsageBreathHalo")
        self.assertIsNotNone(breath)
        self.assertTrue(breath.property("running"))
        self.assertTrue(halo.isVisible())

        # Verify muted gray tag "正在后台压缩中" appears in chat area
        self.wait_for(lambda: any(item.objectName().startswith("asyncCompactionTag_") and item.isVisible() for item in items(self.window)))
        tag_text = next(item for item in items(self.window) if item.objectName().startswith("asyncCompactionTagText_") and item.isVisible())
        self.assertEqual(tag_text.property("text"), "正在后台压缩中")

        # 4. Continue conversing WHILE background compaction is still running!
        self.send_and_wait("并发新消息：后台压缩期间我继续提问")
        self.assertTrue(self.backend.asyncCompacting)

        # 5. Let background compaction finish -> splices latest context at bottom & shows "已完成压缩"
        self.adapter.summary_release.set()
        self.wait_for(lambda: not self.backend.asyncCompacting)
        self.assertFalse(breath.property("running"))
        self.assertFalse(any(item.objectName().startswith("asyncCompactionTag_") and item.isVisible() for item in items(self.window)))
        self.wait_for(
            lambda: any(
                item.objectName().startswith("compactionEventHeading_")
                and item.isVisible()
                and item.property("text") == "已完成压缩"
                for item in items(self.window)
            )
        )

        # 6. Next prompt must see BOTH the compaction summary AND the concurrent message spliced at the bottom!
        self.adapter.input_tokens = 700
        self.adapter.block_summary = False
        self.send_and_wait("压缩后的下一轮提问")
        last_chat_call = next(call for call in reversed(self.adapter.calls) if call["tools"])
        serialized = json.dumps(last_chat_call["messages"], ensure_ascii=False)
        self.assertIn("后台压缩摘要", serialized)
        self.assertIn("并发新消息：后台压缩期间我继续提问", serialized)
        self.assertIn("压缩后的下一轮提问", serialized)
        self.assertNotIn("umeko-compaction", serialized)

        # 7. Cold reopen from disk preserves "已完成压缩" cleanly
        snapshot = TranscriptRepository(self.path / "cold-cache").open(Path(self.backend._view.file))
        rows = [snapshot.row(i) for i in range(snapshot.count)]
        async_done_rows = [
            row for row in rows
            if row.get("customType") == "umeko-compaction" and row.get("compaction", {}).get("async") is True
        ]
        self.assertEqual(len(async_done_rows), 1)
        self.assertEqual(async_done_rows[0]["compaction"]["state"], "success")


if __name__ == "__main__":
    unittest.main()
