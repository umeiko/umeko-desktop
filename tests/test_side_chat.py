import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QGuiApplication

from app.pi_sessions import PiSessionPool, SessionState
from app.side_chat import HISTORY_LIMIT, SideChat, side_chat_file, side_command
from app.transcript_index import TranscriptRepository


class Host(QObject):
    viewChanged = Signal()
    toast = Signal(str)
    editorText = Signal(str)

    def __init__(self, directory):
        super().__init__()
        self.directory = Path(directory)
        self._view = self.record("main")
        self._pool = SimpleNamespace(records={self._view.key: self._view}, trim=Mock())
        self.transcripts = TranscriptRepository(self.directory / "index")
        self.language = "zh"
        self.sessionBackend = "pi"
        self._chat_visible = True
        self._closing = False
        self._write_pi = Mock()
        self._command_pi = Mock(return_value=True)

    def record(self, name, **values):
        file = self.directory / f"2026-12-01_{name}.jsonl"
        file.write_text("{}\n")
        return SessionState(id=name, file=str(file), ready=True, process=object(), **values)


class SideChatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.host = Host(self.directory.name)
        self.side = SideChat(self.host)

    def tearDown(self):
        self.side.close()
        self.directory.cleanup()

    def sent(self, kind="side_question"):
        return [call.args[0] for call in self.host._write_pi.call_args_list if call.args[0]["type"] == kind]

    def answer(self, record, identifier, text="answer", **values):
        self.side.handle(record, {"type": "side_delta", "id": identifier, "text": text})
        self.side.handle(record, {"type": "side_done", "id": identifier, "state": "done", "text": text, **values})

    def test_commands_and_file_names(self):
        self.assertEqual(side_command("/btw what is this?"), "what is this?")
        self.assertEqual(side_command("  /btw\nmulti\nline"), "multi\nline")
        self.assertIsNone(side_command("/side hello"))
        self.assertEqual(side_command("/btw"), "")
        self.assertIsNone(side_command("/btwx hello"))
        self.assertIsNone(side_command("/compact"))
        path = side_chat_file(Path("sessions") / "2026_abc.jsonl")
        self.assertEqual(path.name, "2026_abc.side-chat.json")
        self.assertFalse(path.name.endswith(".jsonl"), "Pi would list the file as a session")

    def test_question_sends_history_and_queues_while_one_runs(self):
        record = self.host._view
        self.assertTrue(self.side.ask_from_main("/btw first?"))
        first = self.sent()[-1]
        self.assertEqual((first["question"], first["history"]), ("first?", []))
        self.assertTrue(record.side_running)
        self.assertTrue(self.side.ask("second?"))
        self.assertEqual(len(self.sent()), 1, "a second question was sent while one was running")
        self.answer(record, first["id"], "first answer")
        second = self.sent()[-1]
        self.assertEqual(second["question"], "second?")
        self.assertEqual(second["history"], [{"question": "first?", "answer": "first answer"}])

    def test_history_is_limited(self):
        record = self.host._view
        for index in range(HISTORY_LIMIT + 3):
            self.side.ask(f"q{index}")
            self.answer(record, self.sent()[-1]["id"], f"a{index}")
        self.side.ask("last")
        history = self.sent()[-1]["history"]
        self.assertEqual(len(history), HISTORY_LIMIT)
        self.assertEqual(history[-1]["question"], f"q{HISTORY_LIMIT + 2}")

    def test_saved_next_to_session_and_running_question_becomes_interrupted(self):
        record = self.host._view
        self.side.ask("persist me")
        identifier = self.sent()[-1]["id"]
        self.answer(record, identifier, "saved answer", tools=["bash"], usage={"input": 10, "output": 2, "cacheRead": 8, "cacheWrite": 0})
        self.side.ask("left running")
        path = side_chat_file(record.file)
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual([item["state"] for item in saved["items"]], ["done", "running"])
        restarted = SideChat(self.host)
        try:
            restarted.open()
            rows = restarted.presentation.model.rows
            self.assertEqual([row["role"] for row in rows], ["user", "assistant", "user", "assistant"])
            self.assertIn("这次没有执行该操作：bash", rows[1]["text"])
            self.assertTrue(rows[3]["error"])
            self.assertEqual(rows[3]["text"], "应用重启时这次旁问还没有完成。")
        finally:
            restarted.close()
        main = Path(record.file).read_text(encoding="utf-8")
        self.assertNotIn("persist me", main, "side content entered the session file")

    def test_unread_when_pane_hidden_or_other_session(self):
        record = self.host._view
        self.side.open()
        self.side.ask("visible")
        self.answer(record, self.sent()[-1]["id"])
        self.assertFalse(self.side.state["unread"])
        self.side.ask("hidden")
        identifier = self.sent()[-1]["id"]
        self.side.closeView()
        self.answer(record, identifier)
        self.assertTrue(self.side.state["unread"])
        self.side.open()
        self.assertFalse(self.side.state["unread"])

    def test_switching_sessions_keeps_history_separate_and_the_question_running(self):
        first = self.host._view
        self.side.open()
        self.side.ask("in first")
        identifier = self.sent()[-1]["id"]
        second = self.host.record("second")
        self.host._pool.records[second.key] = second
        self.host._view = second
        self.host.viewChanged.emit()
        self.assertEqual(self.sent("side_cancel"), [], "switching sessions cancelled the question")
        self.side.open()
        self.assertEqual(self.side.presentation.model.rows, [])
        self.answer(first, identifier)
        self.host._view = first
        self.assertTrue(self.side.state["unread"])

    def test_clear_cancels_and_deletes_file(self):
        record = self.host._view
        self.side.ask("to clear")
        identifier = self.sent()[-1]["id"]
        path = side_chat_file(record.file)
        self.assertTrue(path.exists())
        self.side.handle(record, {"type": "side_approval", "id": identifier,
                                  "approval": {"id": "notice", "method": "confirm"}})
        self.assertEqual(self.side.pendingApproval["id"], "notice")
        self.side.clear()
        self.assertEqual(self.side.pendingApproval, {})
        self.assertEqual(self.sent("side_cancel")[-1]["ids"], [identifier])
        self.assertFalse(path.exists())
        self.assertFalse(record.side_running)

    def test_nested_side_question_is_refused(self):
        toasts = []
        self.host.toast.connect(toasts.append)
        self.assertFalse(self.side.ask("/btw nested"))
        self.assertEqual(self.sent(), [])
        self.assertEqual(toasts[-1], "旁问里不能再开旁问，请直接输入问题")

    def test_insert_to_main_input_is_a_draft(self):
        record = self.host._view
        record.draft = "my draft"
        drafts = []
        self.host.editorText.connect(drafts.append)
        self.side.open()
        self.side.ask("what?")
        self.answer(record, self.sent()[-1]["id"], "this.")
        self.side.insertToMain(1)
        self.assertEqual(drafts[-1], "my draft\n\n旁问：what?\n回答：this.")
        self.host._command_pi.assert_not_called()

    def test_missing_process_starts_pi_without_a_turn(self):
        record = self.host._view
        record.process, record.ready = None, False
        self.side.ask("cold start")
        self.host._command_pi.assert_called_once_with("side-open", record)
        self.assertEqual(self.sent(), [])
        record.process, record.ready = object(), True
        self.side.process_ready(record)
        self.assertEqual(self.sent()[-1]["question"], "cold start")

    def test_process_exit_marks_running_question_interrupted(self):
        record = self.host._view
        self.side.ask("exit")
        self.side.process_exit(record)
        self.assertFalse(record.side_running)
        self.assertEqual(self.side._state(record).items[-1]["state"], "interrupted")
        self.assertEqual(self.side.state["last"], "interrupted")

    def test_pool_keeps_a_process_with_a_running_side_question(self):
        record = SessionState(id="idle", file="x.jsonl")
        self.assertFalse(PiSessionPool.protected(record))
        record.side_running = True
        self.assertTrue(PiSessionPool.protected(record))
        self.assertFalse(PiSessionPool.protected(record, side=False))

    def test_global_agent_has_no_side_chat(self):
        self.host._view.global_agent = "coordinator"
        self.assertFalse(self.side.state["available"])
        self.assertFalse(self.side.ask_from_main("/btw hi"))


if __name__ == "__main__":
    unittest.main()
