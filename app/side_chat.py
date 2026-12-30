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

from .chat_state import ScopeKey
from .conversation_state import ConversationState
from .message_attachments import attachment_prompt
from .model_groups import GROUP_PROVIDER
from .model_reasoning import reasoning_levels, reconcile_effort
from .transcripts import patch_files, tool_view

HISTORY_LIMIT = 20  # Number of completed turns to restore in the isolated Pi session.
ACTIVE = ("queued", "running")


def side_chat_file(session_file):
    """Pi lists only *.jsonl files, so this file never shows as a session."""
    if not session_file:
        return None
    path = Path(session_file)
    return path.with_name(path.stem + ".side-chat.json")


def side_command(text):
    """Return the question of a /btw command, or None."""
    parts = text.strip().split(maxsplit=1)
    if parts and parts[0] == "/btw":
        return parts[1] if len(parts) == 2 else ""
    return None


class SideState:
    def __init__(self):
        self.items = []
        self.loaded = False
        self.unread = False
        self.draft_read_failed = False
        self.draft = ""
        self.attachments = []
        self.totals = {}
        self.retry = {}
        self.file = None
        self.model = {}
        self.usage = {}
        self.approval = {}
        self.cursorPosition = -1
        self.selectionStart = -1
        self.selectionEnd = -1
        self.composerScrollY = 0.0


class SideChat(QObject):
    changed = Signal()
    requested = Signal()
    focusRequested = Signal()

    def __init__(self, controller):
        super().__init__(controller)
        self.controller = controller
        self.presentation = ConversationState(controller, self)
        self.presentation.submit = self.ask
        self.presentation.attach = self.addAttachments
        self.states = {}
        self.viewing = None  # Record key shown in the pane, or None.
        self._closed = False
        self._stream = QTimer(self)
        self._stream.setSingleShot(True)
        self._stream.setInterval(32)
        self._stream.timeout.connect(self._publish)
        controller.viewChanged.connect(self._view_changed)

    def _scope(self, record):
        factory = getattr(self.controller, "_draft_scope", None)
        if factory is None or record is None:
            return None
        try:
            return factory(record, kind="side")
        except (TypeError, ValueError):
            return None

    def clear_draft(self, key):
        state = self.states.get(key)
        if state is not None:
            state.draft, state.attachments = "", []
            state.draft_read_failed = False
            state.cursorPosition = state.selectionStart = state.selectionEnd = -1
            state.composerScrollY = 0.0

    def _hydrate_draft(self, record, state):
        scope = self._scope(record)
        cache = getattr(self.controller, "_draft_cache", {})
        if scope is None:
            value = {}
        else:
            getter = getattr(cache, "get", None)
            try:
                value = getter(scope) if getter is not None else cache.get(scope, {})
            except (TypeError, ValueError, OSError):
                value = {"loadFailed": True}
        state.draft_read_failed = isinstance(value, dict) and bool(value.get("loadFailed"))
        if state.draft_read_failed or not isinstance(value, dict):
            return
        if isinstance(value.get("text"), str):
            state.draft = value["text"]
        if isinstance(value.get("attachments"), list):
            from .draft_attachments import report_removed, restore_attachments
            valid, missing = restore_attachments(value["attachments"])
            state.attachments = valid
            if missing or any(item.get("unavailable") for item in valid):
                self._persist_draft(record, attachments=valid, immediate=True)
            if missing:
                report_removed(self.controller, missing)
            if not any(item.get("retryable") for item in state.attachments):
                self._restore_remote_attachments(record, state, verify_local=True)
        for name in ("cursorPosition", "selectionStart", "selectionEnd", "composerScrollY"):
            if name in value:
                setattr(state, name, value[name])

    def _restore_remote_attachments(self, record, state, *, verify_local=False):
        """Re-upload local references restored into a remote side composer."""
        if not state.attachments:
            return
        from .remote_attachments import service as remote_attachments

        def changed():
            if not getattr(record, "draft_deleted", False):
                self._persist_draft(record, attachments=list(state.attachments))
                self.changed.emit()

        service = remote_attachments(self.controller)
        holder = lambda: state.attachments
        if not service.restore(record, holder, changed) and verify_local:
            service.verify_restored(holder, changed)

    def _persist_draft(self, record, **fields):
        scope = self._scope(record)
        updater = getattr(self.controller, "_draft_update", None)
        if updater is None:
            updater = getattr(getattr(self.controller, "_draft_cache", None), "update", None)
        state = self.states.get(record.key)
        if state and state.draft_read_failed:
            return False
        if scope is None or updater is None:
            return True
        try:
            if updater(scope, acknowledge_unchanged=True, **fields) != 0:
                return True
        except (TypeError, ValueError, OSError):
            pass
        if state:
            state.draft_read_failed = True
            self.changed.emit()
        return False

    # ----- state -----------------------------------------------------------------
    def _state(self, record):
        state = self.states.get(record.key)
        if state is None:
            state = self.states[record.key] = SideState()
            self._hydrate_draft(record, state)
        target = side_chat_file(record.file)
        if not state.loaded and target is not None:
            state.loaded, state.file = True, target
            items, model = self._read(target)
            state.items = items + state.items
            state.model = state.model or model
        elif state.file is None and target is not None:
            state.file = target
            self._save(state)
        return state

    @staticmethod
    def _read(path):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return [], {}
        items = [item for item in data.get("items", []) if isinstance(item, dict) and isinstance(item.get("id"), str)] if isinstance(data, dict) else []
        for item in items:
            if item.get("state") in ACTIVE:
                item["state"] = "interrupted"
        model = data.get("model") if isinstance(data, dict) else None
        return items, model if isinstance(model, dict) else {}

    def _save(self, state):
        if state.file is None:
            return
        try:
            if not state.items and not state.model:
                state.file.unlink(missing_ok=True)
                return
            temporary = state.file.with_name(state.file.name + ".tmp")
            temporary.write_text(json.dumps({"version": 1, "items": state.items, "model": state.model}, ensure_ascii=False), encoding="utf-8")
            temporary.replace(state.file)
        except OSError as error:
            self.controller.toast.emit("旁问记录保存失败：" + str(error)[:160])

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
                "loadFailed": state.draft_read_failed,
                "unread": state.unread, "count": len(state.items), "draft": state.draft,
                "attachments": list(state.attachments),
                "cursorPosition": state.cursorPosition, "selectionStart": state.selectionStart,
                "selectionEnd": state.selectionEnd, "composerScrollY": state.composerScrollY,
                "scopeKey": self._scope(record).encode() if self._scope(record) else "",
                "retry": dict(state.retry), "totals": dict(state.totals),
                "last": state.items[-1].get("state", "") if state.items else "",
                "model": self._model(record, state),
                "mainStatus": "approval" if record.approval else "running" if record.busy else "idle"}

    def _model(self, record, state):
        configured = getattr(getattr(self.controller, "store", None), "data", {})
        choice = state.model
        row = self._model_row(choice.get("provider"), choice.get("alias"))
        if row is None:
            choice = {"provider": getattr(record, "provider", "") or configured.get("selectedProvider", ""),
                      "alias": getattr(record, "model", "") or configured.get("selectedModel", ""),
                      "effort": getattr(record, "reasoning_effort", "off")}
            row = self._model_row(choice["provider"], choice["alias"])
        levels = reasoning_levels(row) if row else []
        return {**choice, "group": choice["provider"] == GROUP_PROVIDER, "overridden": bool(state.model), "levels": levels, "format": (row or {}).get("reasoningFormat", "openai"),
                "effort": reconcile_effort(choice.get("effort", "off"), levels)}

    def _model_row(self, provider, alias):
        config = getattr(getattr(self.controller, "store", None), "data", {})
        return next((model for row in config.get("providers", []) if row["id"] == provider
                     for model in row["models"] if model["alias"] == alias), None)

    @Slot(str, str)
    def selectModel(self, provider, alias):
        if self._model_row(provider, alias) is None:
            return
        record = self.controller._view
        state = self._state(record)
        state.model = {"provider": provider, "alias": alias, "effort": self._model(record, state)["effort"]}
        state.usage = {}
        self._save(state)
        self.changed.emit()

    @Slot()
    def inheritModel(self):
        state = self._state(self.controller._view)
        state.model = {}
        state.usage = {}
        self._save(state)
        self.changed.emit()

    @Slot(str)
    def setReasoningEffort(self, effort):
        record = self.controller._view
        state = self._state(record)
        model = self._model(record, state)
        if effort in ("off", *model["levels"]):
            state.model = {"provider": model["provider"], "alias": model["alias"], "effort": effort}
            self._save(state)
            self.changed.emit()

    @Property("QVariantMap", notify=changed)
    def contextUsage(self):
        state = self.states.get(self.controller._view.key)
        return state.usage if state else {}

    @Property("QVariantMap", notify=changed)
    def pendingApproval(self):
        state = self.states.get(self.controller._view.key)
        return dict(state.approval) if state else {}

    @Property("QVariantList", notify=changed)
    def queuedMessages(self):
        state = self.states.get(self.controller._view.key)
        return [{"id": item["id"], "text": item["question"], "attachments": item.get("attachments", [])}
                for item in state.items if item["state"] == "queued"] if state else []

    @Slot(str)
    def copy(self, text):
        self.controller.copy(text)

    @staticmethod
    def _queued(state, identifier=None):
        return next((item for item in state.items if item["state"] == "queued"
                     and (identifier is None or item["id"] == identifier)), None)

    def _restore_queued(self, state, items):
        draft = "\n\n".join(filter(None, [state.draft, *(item["question"] for item in items)]))
        attachments = list(state.attachments)
        paths = {item["path"] for item in attachments}
        for item in items:
            for attachment in item.get("attachments", []):
                if attachment["path"] not in paths:
                    attachments.append(attachment)
                    paths.add(attachment["path"])
        if not self._persist_draft(self.controller._view, text=draft, attachments=attachments):
            return False
        state.draft, state.attachments = draft, attachments
        self.focusRequested.emit()
        return True

    @Slot(str)
    def editQueued(self, identifier):
        record = self.controller._view
        state = self._state(record)
        if item := self._queued(state, identifier):
            if not self._restore_queued(state, [item]):
                return
            state.items.remove(item)
            self._save(state)
            self._publish_for(record)

    @Slot(str)
    def removeQueued(self, identifier):
        record = self.controller._view
        state = self._state(record)
        if item := self._queued(state, identifier):
            state.items.remove(item)
            self._save(state)
            self._publish_for(record)

    @Slot(str)
    def steerQueued(self, identifier):
        self._promote(self.controller._view, identifier)

    def _promote(self, record, identifier=None):
        if not self.available(record):
            return False
        state = self._state(record)
        item = self._queued(state, identifier)
        if item is None:
            return False
        state.items.remove(item)
        first = self._queued(state)
        state.items.insert(state.items.index(first) if first else len(state.items), item)
        running = next((row for row in state.items if row["state"] == "running"), None)
        if running and not running.get("interrupting"):
            running["interrupting"] = True
            self.controller._write_pi({"type": "side_cancel", "ids": [running["id"]]}, record)
        self._save(state)
        self._dispatch(record)
        self._publish_for(record)
        return True

    def _respond(self, record, turn_id, response):
        self.controller._write_pi({"type": "side_response", "id": turn_id, "response": response}, record)

    @Slot(bool)
    def respondApproval(self, allowed):
        self.respondPiDialog(allowed if self.pendingApproval.get("method") == "confirm" else None)

    @Slot(str)
    def respondPiDialog(self, value):
        record = self.controller._view
        state = self.states.get(record.key)
        if not state or not state.approval:
            return
        approval, state.approval = state.approval, {}
        self._respond(record, approval["turnId"], {"type": "ui_response", "id": approval["id"], "value": value})
        self.changed.emit()

    def available(self, record):
        manager = getattr(self.controller, "_desktop_plugins", None)
        return (not record.global_agent and not getattr(record, "history_only", False)
                and (manager is None or manager.enabled("side-chat") and manager.session_enabled("side-chat")))

    # ----- pane ---------------------------------------------------------------
    @Slot()
    def open(self):
        record = self.controller._view
        if not self.available(record):
            self.controller.toast.emit("当前会话无法打开侧边聊天")
            return
        previous = self.states.get(record.key)
        state = self._state(record)
        if previous and state.draft_read_failed:
            self._hydrate_draft(record, state)
        state.unread = False
        self.viewing = record.key
        self.presentation.switch_to(record.key + "/side", ScopeKey.session(record, "side"))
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
        if cache := getattr(self.controller, "_draft_cache", None):
            cache.flush()
        voice_input = getattr(self.controller, "voiceInput", None)
        if voice_input is not None:
            voice_input.cancelDestination("side")
        self.viewing = None
        self._stream.stop()
        self.presentation.switch_to("")
        self.changed.emit()

    def _view_changed(self):
        self.closeView()
        self.changed.emit()

    @Slot(str)
    def setDraft(self, text):
        record = self.controller._view
        state = self._state(record)
        if self._persist_draft(record, text=text):
            state.draft = text

    @Slot('QVariantMap')
    def setDraftSnapshot(self, snapshot):
        if not isinstance(snapshot, dict):
            return
        record = self.controller._view
        state = self._state(record)
        scope_key = snapshot.get("scopeKey")
        expected_scope = self._scope(record)
        if scope_key and (expected_scope is None or scope_key != expected_scope.encode()):
            return
        fields = ("text", "attachments", "cursorPosition", "selectionStart", "selectionEnd", "composerScrollY")
        if not self._persist_draft(record, **{name: snapshot[name] for name in fields if name in snapshot}):
            return
        if isinstance(snapshot.get("text"), str):
            state.draft = snapshot["text"]
        if isinstance(snapshot.get("attachments"), list):
            state.attachments = list(snapshot["attachments"])
            from .remote_attachments import cancel_removed
            cancel_removed(self.controller)
        for name in ("cursorPosition", "selectionStart", "selectionEnd", "composerScrollY"):
            if name in snapshot:
                setattr(state, name, snapshot[name])
        self.changed.emit()

    @Slot(str, result=bool)
    def addAttachments(self, raw):
        record = self.controller._view
        if not self.available(record):
            return False
        try:
            urls = json.loads(raw)
        except ValueError:
            self.controller.toast.emit("无法读取附件")
            return False
        if not isinstance(urls, list):
            return False

        state = self._state(record)
        if state.draft_read_failed:
            return False
        items = list(state.attachments)
        accepted = False
        for url in urls:
            if not isinstance(url, str):
                continue
            try:
                item = self.controller._file_attachment(url, encode_image=False, include_web=True)
            except (ValueError, OSError):
                self.controller.toast.emit("无法读取附件")
                continue
            if item is None:
                continue
            if not any(existing["path"] == item["path"] for existing in items):
                if len(items) >= 20:
                    self.controller.toast.emit("一次最多添加 20 个附件")
                    break
                items.append(item)
            accepted = True
        if accepted:
            from .remote_attachments import stage_pane_attachments
            persist = getattr(self, "_persist_draft", None)
            if persist is not None and not persist(record, attachments=items):
                return False
            state.attachments = items
            stage_pane_attachments(self, record, record, lambda: state.attachments, self.changed.emit,
                                   already_saved=True)
        return accepted

    @Slot(str)
    def removeAttachment(self, identifier):
        record = self.controller._view
        state = self._state(record)
        remaining = [item for item in state.attachments if item["id"] != identifier]
        if not self._persist_draft(record, attachments=remaining):
            return
        state.attachments = remaining
        from .remote_attachments import cancel_removed
        cancel_removed(self.controller)
        self.changed.emit()

    def stage_selection(self, item):
        """Add an exported selection to the current side draft."""
        record = self.controller._view
        if not self.available(record):
            return False
        state = self._state(record)
        attachments = list(state.attachments)
        if len(attachments) >= 20:
            self.controller.toast.emit("一次最多添加 20 个附件")
            return False
        attachments.append({**item, "id": uuid.uuid4().hex})
        if not self._persist_draft(record, attachments=attachments):
            return False
        state.attachments = attachments
        if self.viewing == record.key:
            self.changed.emit()
            self.focusRequested.emit()
        else:
            self.open()
        return True

    # ----- questions -----------------------------------------------------------
    @Slot(str, result=bool)
    def ask(self, text):
        # Each side question runs in a one-shot worker with no steering
        # channel, so "after the current tool round" queues like "after task".
        return self._submit(text, priority=getattr(self.controller, "runningInputDelivery", "afterTask") == "sendNow")

    @Slot(str, result=bool)
    def steer(self, text):
        return self._submit(text, priority=True)

    def _submit(self, text, *, priority=False):
        question = text.strip()
        if side_command(question) is not None:
            self.controller.toast.emit("旁问里不能再开旁问，请直接输入问题")
            return False
        record = self.controller._view
        if self._state(record).draft_read_failed:
            return False
        if priority and not question and not self._state(record).attachments:
            return self._promote(record)
        return self._ask(record, question, send_attachments=True, priority=priority)

    def ask_from_main(self, text):
        """`/btw <question>` from the main input: open the pane and send it."""
        question = side_command(text)
        if question is None:
            return False
        record = self.controller._view
        if not self.available(record):
            self.controller.toast.emit("当前会话无法打开侧边聊天")
            return False
        self.open()
        if question:
            return self._ask(record, question)
        return True

    def _ask(self, record, question, *, send_attachments=False, priority=False):
        if not self.available(record):
            return False
        state = self._state(record)
        attachments = state.attachments if send_attachments else []
        if not question and not attachments:
            return False
        # Hydration normally starts this job.  Calling it here also covers a
        # draft opened before the remote workspace connection was available.
        from .draft_attachments import remote_dispatch_ready, restored_reference_unavailable, unavailable_attachment_message
        from .remote_attachments import fingerprints_ready
        if not fingerprints_ready(self.controller, attachments, current=lambda: self._state(record).attachments,
                                  scope=lambda: self._scope(record)) or self.controller._view is not record:
            return False
        if any(restored_reference_unavailable(self.controller, record, item) for item in attachments):
            self.controller.toast.emit(unavailable_attachment_message(attachments))
            return False
        if attachments:
            count = len(attachments)
            self._restore_remote_attachments(record, state)
            if len(attachments) != count:
                return False
        if any(item.get("uploading") for item in attachments):
            self.controller.toast.emit("附件正在上传到服务器，上传完成后再发送")
            return False
        if not remote_dispatch_ready(self.controller, record, attachments):
            self.controller.toast.emit(unavailable_attachment_message(attachments))
            return False
        item = {"id": uuid.uuid4().hex, "question": question, "answer": "", "state": "queued",
                "timestamp": int(time.time() * 1000)}
        if attachments:
            item["attachments"] = attachments
            state.attachments = []
        selection = self._model(record, state)
        if selection["alias"]:
            item["model"] = selection["alias"]
            item["reasoningEffort"] = selection["effort"]
        state.items.append(item)
        if send_attachments:
            state.draft = ""
            self._persist_draft(record, text="", attachments=list(state.attachments))
            if cache := getattr(self.controller, "_draft_cache", None):
                cache.flush()
        if priority:
            return self._promote(record, item["id"])
        self._save(state)
        self._dispatch(record)
        self._publish_for(record)
        return True

    @staticmethod
    def _history_turn(item):
        answer = item.get("answer", "")
        if item.get("redirected"):
            tools = [tool for row in item.get("rows", []) for tool in row.get("tools", [])]
            receipts = [f'{tool["name"]} ({tool["state"]}): {tool.get("result", "")[:1000]}' for tool in tools[-6:]]
            answer = "\n\n".join(filter(None, [
                "[This side reply was interrupted by a priority message. The text below is incomplete. "
                "Keep completed tool results and do not repeat those actions solely because the reply was interrupted.]",
                answer[-8192:], "\n".join(receipts),
            ]))
        return {"question": attachment_prompt(item["question"], item.get("attachments", [])), "answer": answer}

    def _dispatch(self, record):
        state = self._state(record)
        if any(item.get("state") == "running" for item in state.items):
            return
        item = next((item for item in state.items if item.get("state") == "queued"), None)
        if item is None:
            return
        switching = record.busy and record.action in ("open", "new", "reload", "fork", "navigate", "subagent-open", "side-open")
        if record.process and record.ready and not switching:
            from .draft_attachments import remote_dispatch_ready
            if not remote_dispatch_ready(self.controller, record, item.get("attachments")):
                self._fail(record, item, "草稿附件不可用，请移除或重新添加")
                return
            previous = [row for row in state.items if (row.get("state") == "done" and row.get("answer")) or row.get("redirected")]
            history = [self._history_turn(row) for row in previous[-HISTORY_LIMIT:]]
            item["state"] = "running"
            record.side_running = True
            requested_model = item.get("model", "")
            gateway = getattr(self.controller, "gateway", None)
            model_info = next((row for row in gateway.models(include_hidden=True) if row["id"] == requested_model), None) if gateway else None
            question = attachment_prompt(item["question"], item.get("attachments", []))
            self.controller._write_pi({"type": "side_question", "id": item["id"], "question": question,
                                       "history": history, "model": requested_model, "modelInfo": model_info,
                                       "reasoningEffort": item.get("reasoningEffort")}, record)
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
        changed = bool(state.approval)
        state.approval = {}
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
        queued = [item for item in state.items if item["state"] == "queued"]
        if queued and self._restore_queued(state, queued):
            state.items = [item for item in state.items if item["state"] != "queued"]
        running = [item for item in state.items if item["state"] == "running"]
        ids = [item["id"] for item in running]
        for item in running:
            item.pop("interrupting", None)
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
        self.presentation.invalidate(record.key + "/side", ScopeKey.session(record, "side"))
        state.items, state.unread, state.retry = [], False, {}
        state.approval, state.usage = {}, {}
        record.side_running = False
        self._save(state)
        self._publish_for(record)

    def forget(self, records, files=()):
        """Session deletion: cancel running questions and delete their files."""
        for record in records:
            state = self.states.pop(record.key, None)
            if state:
                state.attachments = []
                from .remote_attachments import cancel_removed
                cancel_removed(self.controller)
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
        self.controller.toast.emit("已放入主输入框，未发送")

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
        elif kind == "side_approval_cleared":
            if state.approval.get("id") == event["approval"].get("id"):
                state.approval = {}
                self.changed.emit()
        elif kind == "side_approval":
            state.approval = {**event["approval"], "turnId": item["id"]}
            self.changed.emit()
        elif kind == "side_host_request":
            request = event["request"]
            def respond(result):
                self._respond(record, item["id"], {"type": "umeko_response", "id": request["id"], "result": result})
            result = self.controller._umeko_control.execute(
                {"operation": request.get("operation"), "arguments": request.get("arguments", {})}, record, reply=respond)
            if result is not None:
                respond(result)
        elif kind == "side_sandbox_prepare":
            self.controller.windowsSandbox.prepare_for_command()
            self._respond(record, item["id"], {"type": "windows_sandbox", "policy": self.controller.windowsSandbox.policy()})
        elif kind == "side_context_usage":
            state.usage = event.get("usage") or {}
        elif kind == "side_retry":
            state.retry = {**event, "active": True} if event.get("active", True) else {}
        elif kind == "side_done":
            result = event.get("state", "error")
            if item.pop("interrupting", None) and result == "cancelled":
                item["redirected"] = True
            if result == "done":
                item["answer"] = event.get("text") or item.get("answer", "")
                if event.get("tools") and not item.get("rows"):
                    item["tools"] = list(event["tools"])
                if event.get("usage"):
                    item["usage"] = event["usage"]
            elif result == "error":
                item["error"] = event.get("error") or "error"
            item["state"] = result if result in ("done", "error", "cancelled") else "error"
            state.retry = {}
            state.approval = {}
            self._save(state)
            self._dispatch(record)
            self._finished(record, state)
            return
        elif kind == "side_delta" and not item.get("rows"):
            # Older bridges send deltas before sending any message metadata.
            item["answer"] = item.get("answer", "") + event.get("text", "")
            state.retry = {}
        else:
            rows = item.setdefault("rows", [])
            if not rows or kind == "side_assistant_start" and (not event.get("retry") or rows[-1].get("tools")):
                rows.append({"role": "assistant", "text": "", "timestamp": event.get("timestamp") or item["timestamp"]})
            row = rows[-1]
            if kind == "side_assistant_start" and event.get("retry") and not row.get("tools"):
                row.update(text="", thinking="")
            if kind == "side_delta":
                row["text"] += event.get("text", "")
                state.retry = {}
            elif kind == "side_thinking":
                row["thinking"] = row.get("thinking", "") + event.get("text", "")
            elif kind == "side_message":
                row.update(text=event.get("text", row["text"]), thinking=event.get("thinking") or "",
                           stopReason=event.get("stopReason") or "")
            elif kind == "side_tool":
                self._update_tool(rows, event["tool"], record.workspace)
                if event["tool"].get("media") and record.key == self.viewing and self.controller._chat_visible:
                    self.controller._open_chatbox_previews(record, event["tool"], self.presentation)
            item["answer"] = "\n\n".join(message["text"] for message in rows if message.get("text"))
        if record.key == self.viewing and not self._stream.isActive():
            self._stream.start()

    @staticmethod
    def _update_tool(rows, event, workspace):
        tools = rows[-1].setdefault("tools", [])
        tool = next((tool for row in reversed(rows) for tool in row.get("tools", []) if tool["id"] == event["id"]), None)
        if tool is None:
            tool = tool_view(event["id"], event["name"], event.get("args") or {}, workspace)
            tools.append(tool)
        tool["state"] = event["state"]
        for key in ("result", "media", "video", "generationPending", "subagent"):
            if event.get(key) is not None:
                tool[key] = event[key]
        if event["state"] != "running":
            tool.pop("generationPending", None)
        if event.get("patchFiles"):
            tool["patchFiles"] = patch_files(event["patchFiles"])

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
                if item["state"] == "queued":
                    continue
                rows.append({"role": "user", "text": item["question"], "entryId": item["id"],
                             "timestamp": item.get("timestamp"),
                             "attachments": item.get("attachments", [])})
                if item.get("rows"):
                    rows.extend(dict(row, entryId=f"{item['id']}/{i}") for i, row in enumerate(item["rows"]))
                    if error := self._error_text(item, english):
                        rows.append({"role": "assistant", "text": "", "error": True, "errorMessage": error,
                                     "timestamp": item.get("timestamp")})
                    continue
                answer = item.get("answer", "")
                if item.get("tools"):
                    note = ("This action was not run: " if english else "这次没有执行该操作：") + ", ".join(item["tools"])
                    answer = (answer.rstrip() + "\n\n" if answer.strip() else "") + "*" + note + "*"
                row = {"role": "assistant", "text": answer, "entryId": item["id"] + "/0",
                       "timestamp": item.get("timestamp"),
                       "stopReason": "stop" if item.get("state") == "done" else ""}
                error = self._error_text(item, english)
                if error:
                    # Chat rows mark failures with error=True and show the text.
                    row.update(error=True, errorMessage=error)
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
