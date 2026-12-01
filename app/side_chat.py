"""Side questions (/btw): asked beside the main task, kept out of its history.

One side history per session, saved next to the session file. Answers come
from the session's own Pi process through the bridge's side channel; see
runtime/side-chat.mjs. Cancelling follows opencode v2.4.3
(packages/gui-plugins/src/btw/machine.ts): a running question is cancelled
only when its history is cleared or its session is deleted; switching
sessions or hiding the pane keeps it running and marks the answer unread; a
question left unanswered by a restart shows as interrupted.
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, Property, QTimer, Signal, Slot

from .conversation_state import ConversationState

HISTORY_LIMIT = 20  # Matches runtime/side-chat.mjs SIDE_HISTORY_LIMIT.
ACTIVE = ("queued", "running")
COMMANDS = ("/btw", "/side")


def side_chat_file(session_file):
    """Pi lists only *.jsonl files, so this file never shows as a session."""
    if not session_file:
        return None
    path = Path(session_file)
    return path.with_name(path.stem + ".side-chat.json")


def side_command(text):
    """Return the question of a /btw or /side command, or None."""
    stripped = text.strip()
    for command in COMMANDS:
        if stripped == command or stripped.startswith(command + " ") or stripped.startswith(command + "\n"):
            return stripped[len(command):].strip()
    return None


class SideState:
    def __init__(self):
        self.items = []
        self.loaded = False
        self.unread = False
        self.draft = ""
        self.totals = {}
        self.retry = {}
        self.file = None


class SideChat(QObject):
    changed = Signal()
    requested = Signal()
    focusRequested = Signal()

    def __init__(self, controller):
        super().__init__(controller)
        self.controller = controller
        self.presentation = ConversationState(controller, self)
        self.presentation.submit = self.ask
        self.states = {}
        self.viewing = None  # Record key shown in the pane, or None.
        self._closed = False
        self._stream = QTimer(self)
        self._stream.setSingleShot(True)
        self._stream.setInterval(32)
        self._stream.timeout.connect(self._publish)
        controller.viewChanged.connect(self._view_changed)

    # ----- state -----------------------------------------------------------------
    def _state(self, record):
        state = self.states.get(record.key)
        if state is None:
            state = self.states[record.key] = SideState()
        target = side_chat_file(record.file)
        if not state.loaded and target is not None:
            state.loaded, state.file = True, target
            state.items = self._read(target) + state.items
        elif state.file is None and target is not None:
            state.file = target
            self._save(state)
        return state

    @staticmethod
    def _read(path):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        items = [item for item in data.get("items", []) if isinstance(item, dict) and isinstance(item.get("id"), str)] if isinstance(data, dict) else []
        for item in items:
            if item.get("state") in ACTIVE:
                item["state"] = "interrupted"
        return items

    def _save(self, state):
        if state.file is None:
            return
        try:
            if not state.items:
                state.file.unlink(missing_ok=True)
                return
            temporary = state.file.with_name(state.file.name + ".tmp")
            temporary.write_text(json.dumps({"version": 1, "items": state.items}, ensure_ascii=False), encoding="utf-8")
            temporary.replace(state.file)
        except OSError as error:
            self.controller.toast.emit("旁问记录保存失败 / Could not save side questions: " + str(error)[:160])

    def _record(self, key):
        return next((record for record in self.controller._pool.records.values() if record.key == key), None) \
            or (self.controller._view if self.controller._view.key == key else None)

    @staticmethod
    def _running(state):
        return any(item.get("state") in ACTIVE for item in state.items)

    # ----- properties ----------------------------------------------------------
    @Property(QObject, constant=True)
    def conversation(self):
        return self.presentation

    @Property("QVariantMap", notify=changed)
    def state(self):
        record = self.controller._view
        state = self.states.get(record.key) or SideState()
        running = next((item for item in state.items if item.get("state") == "running"), None)
        return {"available": self.available(record), "open": self.viewing == record.key,
                "running": running is not None, "queued": sum(item.get("state") == "queued" for item in state.items),
                "unread": state.unread, "count": len(state.items), "draft": state.draft,
                "retry": dict(state.retry), "totals": dict(state.totals),
                "mainStatus": "approval" if record.approval else "running" if record.busy else "idle"}

    def available(self, record):
        # Global agents, the desktop pet and group chat have no parent session.
        return not record.global_agent and getattr(self.controller, "sessionBackend", "pi") != "dsh"

    # ----- pane ---------------------------------------------------------------
    @Slot()
    def open(self):
        record = self.controller._view
        if not self.available(record):
            self.controller.toast.emit("全局智能体不支持旁问 / Side questions are not available here")
            return
        state = self._state(record)
        state.unread = False
        self.viewing = record.key
        self.presentation.switch_to(record.key + "/side")
        self._publish()
        self.requested.emit()
        self.focusRequested.emit()
        self._request_totals(record)

    @Slot()
    def toggle(self):
        if self.viewing == self.controller._view.key:
            self.closeView()
            self.changed.emit()
        else:
            self.open()

    @Slot()
    def closeView(self):
        """Hiding the pane does not cancel a running question (opencode)."""
        if self.viewing is None:
            return
        self.viewing = None
        self._stream.stop()
        self.presentation.switch_to("")
        self.changed.emit()

    def _view_changed(self):
        self.closeView()
        self.changed.emit()

    @Slot(str)
    def setDraft(self, text):
        self._state(self.controller._view).draft = text

    @Slot(str)
    def quote(self, text):
        """Open the pane with selected conversation text quoted in its input."""
        text = text.strip()
        if not text:
            return
        state = self._state(self.controller._view)
        quoted = "\n".join("> " + line for line in text.splitlines())
        state.draft = quoted + "\n\n" + state.draft if state.draft else quoted + "\n\n"
        self.open()

    # ----- questions -----------------------------------------------------------
    @Slot(str, result=bool)
    def ask(self, text):
        question = text.strip()
        if side_command(question) is not None:
            self.controller.toast.emit("旁问里不能再开旁问，请直接输入问题 / A side question cannot start another one; type the question directly")
            return False
        return self._ask(self.controller._view, question)

    def ask_from_main(self, text):
        """`/btw <question>` from the main input: open the pane and send it."""
        question = side_command(text)
        if question is None:
            return False
        record = self.controller._view
        if not self.available(record):
            self.controller.toast.emit("全局智能体不支持旁问 / Side questions are not available here")
            return False
        self.open()
        if question:
            return self._ask(record, question)
        return True

    def _ask(self, record, question):
        if not question or not self.available(record):
            return False
        if len(question) > 65536:
            self.controller.toast.emit("请输入问题，长度不得超过 64K 字符 / Questions are limited to 64K characters")
            return False
        state = self._state(record)
        item = {"id": uuid.uuid4().hex, "question": question, "answer": "", "state": "queued",
                "timestamp": int(time.time() * 1000)}
        state.items.append(item)
        state.draft = ""
        self._save(state)
        self._dispatch(record)
        self._publish_for(record)
        return True

    def _dispatch(self, record):
        state = self._state(record)
        if any(item.get("state") == "running" for item in state.items):
            return
        item = next((item for item in state.items if item.get("state") == "queued"), None)
        if item is None:
            return
        switching = record.busy and record.action in ("open", "new", "reload", "fork", "navigate", "subagent-open", "side-open")
        if record.process and record.ready and not switching:
            history = [{"question": row["question"], "answer": row["answer"]} for row in state.items
                       if row.get("state") == "done" and row.get("answer") and row is not item][-HISTORY_LIMIT:]
            item["state"] = "running"
            record.side_running = True
            self.controller._write_pi({"type": "side_question", "id": item["id"], "question": item["question"],
                                       "history": history}, record)
            self._save(state)
        elif not record.process and not record.busy:
            # No Pi process for this session yet: start one without a turn.
            if not self.controller._command_pi("side-open", record):
                self._fail(record, item, "Pi 尚未就绪，请稍后重试")

    def process_ready(self, record):
        if record.key in self.states:
            self._dispatch(record)

    def process_exit(self, record):
        state = self.states.get(record.key)
        record.side_running = False
        if not state:
            return
        changed = False
        for item in state.items:
            if item.get("state") == "running":
                item["state"], changed = "interrupted", True
        if changed:
            self._save(state)
            self._finished(record, state)

    def _fail(self, record, item, message):
        item.update(state="error", error=message)
        state = self._state(record)
        self._save(state)
        self._finished(record, state)

    @Slot()
    def cancel(self):
        record = self.controller._view
        state = self.states.get(record.key)
        if not state:
            return
        ids = [item["id"] for item in state.items if item.get("state") in ACTIVE]
        for item in state.items:
            if item.get("state") == "queued":
                item["state"] = "cancelled"
        if record.process and ids:
            self.controller._write_pi({"type": "side_cancel", "ids": ids}, record)
        self._save(state)
        self._publish_for(record)

    @Slot()
    def clear(self):
        """Clear this session's side history; a running question is cancelled."""
        record = self.controller._view
        state = self._state(record)
        ids = [item["id"] for item in state.items if item.get("state") in ACTIVE]
        if record.process and ids:
            self.controller._write_pi({"type": "side_cancel", "ids": ids}, record)
        state.items, state.unread, state.retry = [], False, {}
        record.side_running = False
        self._save(state)
        self._publish_for(record)

    def forget(self, records, files=()):
        """Session deletion: cancel running questions and delete their files."""
        for record in records:
            state = self.states.pop(record.key, None)
            if state and record.process:
                ids = [item["id"] for item in state.items if item.get("state") in ACTIVE]
                if ids:
                    self.controller._write_pi({"type": "side_cancel", "ids": ids}, record)
            record.side_running = False
            if self.viewing == record.key:
                self.closeView()
        self.changed.emit()

    @Slot(int)
    def insertToMain(self, row):
        """Put a question and its answer into the main input as a draft; never send it."""
        state = self.states.get(self.viewing or "")
        index = row // 2
        if not state or index >= len(state.items):
            return
        item = state.items[index]
        if not item.get("answer"):
            return
        english = self.controller.language == "en"
        block = ("Side question: " if english else "旁问：") + item["question"] + "\n" + \
                ("Answer: " if english else "回答：") + item["answer"]
        view = self.controller._view
        view.draft = (view.draft.rstrip() + "\n\n" + block) if view.draft.strip() else block
        self.controller.editorText.emit(view.draft)
        self.controller.toast.emit("已放入主输入框，未发送 / Added to the main input; not sent")

    # ----- bridge events ---------------------------------------------------------
    def handle(self, record, event):
        kind = event.get("type")
        if kind == "side_usage_totals":
            state = self._state(record)
            state.totals = {"session": event.get("session") or {}, "side": event.get("side") or {}}
            if record.key == self.viewing:
                self.changed.emit()
            return
        state = self._state(record)
        item = next((row for row in state.items if row["id"] == event.get("id")), None)
        if item is None:
            return
        if kind == "side_start":
            state.retry = {}
        elif kind == "side_delta":
            item["answer"] = item.get("answer", "") + event.get("text", "")
            state.retry = {}
        elif kind == "side_retry":
            item["answer"] = ""
            state.retry = {"attempt": event.get("attempt"), "maxAttempts": event.get("maxAttempts")}
        elif kind == "side_done":
            result = event.get("state", "error")
            if result == "done":
                item["answer"] = event.get("text") or item.get("answer", "")
                if event.get("tools"):
                    item["tools"] = list(event["tools"])
                if event.get("usage"):
                    item["usage"] = event["usage"]
            elif result == "error":
                item["error"] = "timeout" if event.get("error") == "timeout" else event.get("error") or "error"
            item["state"] = result if result in ("done", "error", "cancelled") else "error"
            state.retry = {}
            self._save(state)
            self._finished(record, state)
            self._dispatch(record)
            return
        if record.key == self.viewing and not self._stream.isActive():
            self._stream.start()

    def _finished(self, record, state):
        record.side_running = self._running(state)
        if self.viewing != record.key or not self.controller._chat_visible:
            state.unread = True
        self._publish_for(record)
        self._request_totals(record)
        # A finished question may release an idle process the pool kept for it.
        if not record.side_running:
            self.controller._pool.trim()

    def _request_totals(self, record):
        if record.process and record.ready:
            self.controller._write_pi({"type": "side_totals"}, record)

    # ----- presentation -----------------------------------------------------------
    def _publish_for(self, record):
        if record.key == self.viewing:
            self._publish()
        else:
            self.changed.emit()

    def _publish(self):
        record = self._record(self.viewing) if self.viewing else None
        state = self.states.get(self.viewing) if self.viewing else None
        rows = []
        if state:
            english = self.controller.language == "en"
            for item in state.items:
                rows.append({"role": "user", "text": item["question"], "timestamp": item.get("timestamp")})
                answer = item.get("answer", "")
                if item.get("tools"):
                    note = ("This action was not run: " if english else "这次没有执行该操作：") + ", ".join(item["tools"])
                    answer = (answer.rstrip() + "\n\n" if answer.strip() else "") + "*" + note + "*"
                row = {"role": "assistant", "text": answer, "timestamp": item.get("timestamp"),
                       "stopReason": "stop" if item.get("state") == "done" else ""}
                error = self._error_text(item, english)
                if error:
                    # Chat rows mark failures with error=True and show the text.
                    row.update(text=(answer.rstrip() + "\n\n" + error) if answer.strip() else error, error=True)
                if item.get("state") == "queued":
                    row["text"] = "Waiting for the previous side question…" if english else "等上一条旁问回答完再发送…"
                rows.append(row)
        self.presentation.busy_value = bool(state and self._running(state))
        self.presentation.status = ""
        self.presentation.update(rows)
        if record is not None and state is not None:
            state.unread = False if self.controller._chat_visible else state.unread
        self.changed.emit()

    @staticmethod
    def _error_text(item, english):
        result = item.get("state")
        if result == "interrupted":
            return "The app restarted before this side question finished." if english else "应用重启时这次旁问还没有完成。"
        if result == "cancelled":
            return "Side question cancelled." if english else "旁问已取消。"
        if result == "error":
            if item.get("error") == "timeout":
                return "No answer within 5 minutes." if english else "5 分钟内没有完成回答。"
            return item.get("error") or ("Side question failed." if english else "旁问失败。")
        return ""

    def close(self):
        self._closed = True
        self._stream.stop()
        for key, state in self.states.items():
            for item in state.items:
                if item.get("state") in ACTIVE:
                    item["state"] = "interrupted"
            if state.items:
                self._save(state)
        self.presentation.close()
