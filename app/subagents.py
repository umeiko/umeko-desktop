"""Session-scoped subagent roster and one independently streamed conversation."""
from __future__ import annotations

import copy
import threading
from concurrent.futures import ThreadPoolExecutor
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, Property, QTimer, Signal, Slot, Qt
from shiboken6 import isValid

from .chat_state import ScopeKey
from .text_limits import clip_text
from .chat_model import ChatModel
from .model_groups import GROUP_MODEL, composer_selection, select_route
from .conversation_state import ConversationState
from .subagent_roster import ENTRY_ROLE, ActiveSubagentRoster, SubagentRoster
from .transcripts import desktop_mcp, preview, tool_view


ACTIVE = {"queued", "running"}
AVATARS = ("lemon-yakishio", "chika-komari", "kaju-nukumizu", "yumeko-shikiya")
NAMES = ("烧盐柠檬", "小鞠知花", "温水佳树", "志喜屋梦子")


class Subagents(QObject):
    changed = Signal()
    activeCountChanged = Signal()
    firstActiveChanged = Signal()
    selectedChanged = Signal()
    modelSelectionChanged = Signal()
    rosterMembershipChanged = Signal(str)
    contextChanged = Signal()
    requested = Signal()
    messageSent = Signal(str)
    draftRestored = Signal(str)
    queueChanged = Signal()
    loaded = Signal(object)

    def __init__(self, controller):
        super().__init__(controller)
        self.controller = controller
        self.presentation = ConversationState(controller, self)
        self.model = self.presentation.model
        self.presentation.compact = self._compact
        self.presentation.submit = self.send
        self.presentation.attach = self.addAttachments
        self._full_history = False
        self._history_read = False
        self._pending_live, self._pending_events = [], []
        self.messages = []
        self.owner = None
        self.selected_id = ""
        self.loading = False
        self.error = ""
        self.truncated = False
        self._generation = 0
        self._pending = {}
        self._drafts = {}
        self._attachments = {}
        self._queues = {}
        self._retry = {}
        self._projection_cache = {}
        self._roster = SubagentRoster(self)
        self._roster.membershipChanged.connect(self.rosterMembershipChanged)
        self._active_roster = ActiveSubagentRoster(self._roster, self)
        self._roster_dirty = set()
        self._roster_needs_sync = True
        self._forgotten_view = None
        self._list_notification_pending = False
        self._character_names = tuple(controller.characterNames)
        self._published_selection = {}
        self._published_model_selection = composer_selection({}, "", "off")
        self._deferred = {}
        self._closed = False
        self._change_timer = QTimer(self)
        self._change_timer.setSingleShot(True)
        self._change_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._change_timer.setInterval(16)
        self._change_timer.timeout.connect(self._emit_changed)
        self._stream = QTimer(self)
        self._stream.setSingleShot(True)
        self._stream.setInterval(32)
        self._stream.timeout.connect(self._publish)
        self._save = QTimer(self)
        self._save.setSingleShot(True)
        self._save.setInterval(500)
        self._save.timeout.connect(controller.store.save)
        self._deadline = QTimer(self)
        self._deadline.setInterval(1000)
        self._deadline.timeout.connect(self._expire)
        self._deadline.start()
        self.loaded.connect(self._loaded)
        self._history_cache = self.presentation.file_cache
        self._file_reader = ThreadPoolExecutor(max_workers=1, thread_name_prefix="child-history")
        self._file_job = None
        controller.viewChanged.connect(self._view_changed)
        controller.changed.connect(self._characters_changed)
        self.selectedChanged.connect(self._refresh_presentation_state)
        self._update_roster()

    def _refresh_presentation_state(self):
        busy = self._published_selection.get("status") in ACTIVE or bool(self.presentation.status)
        if self.presentation.busy_value != busy:
            self.presentation.busy_value = busy
            self.presentation.chatChanged.emit()

    def _notify_changed(self, *, immediate=False):
        if self._closed or not isValid(self):
            return
        self._list_notification_pending = True
        if immediate:
            self._change_timer.stop()
            self._emit_changed()
        elif not self._change_timer.isActive():
            self._change_timer.start()

    def flush_progress(self):
        if self._closed or not isValid(self):
            return
        if self._stream.isActive():
            self._publish()
        if self._list_notification_pending:
            self._notify_changed(immediate=True)

    def _emit_changed(self):
        if self._closed or not isValid(self):
            return
        if self._list_notification_pending:
            self._list_notification_pending = False
            self._update_roster()
            selection = self.selected
            if self._published_selection != selection:
                self._published_selection = selection
                self.selectedChanged.emit()
            self._refresh_model_selection()
            self.changed.emit()
        else:
            self._refresh_model_selection()

    def _characters_changed(self):
        if self._closed:
            return
        names = tuple(self.controller.characterNames)
        if self._character_names != names:
            self._character_names = names
            self._projection_cache.clear()
            self._roster_needs_sync = True
            self._notify_changed()
        elif self.owner and not self._change_timer.isActive():
            self._change_timer.start()

    def _update_roster(self):
        record = self.controller._view
        if record.key == self._forgotten_view:
            self._roster_dirty.clear()
            self._roster_needs_sync = False
            return
        previous_count = self.activeCount
        previous_first = self.firstActive
        dirty, self._roster_dirty = self._roster_dirty, set()
        if self._roster_needs_sync:
            self._roster.sync(self._projection(record))
        elif any(identifier not in record.subagents or self._roster.entry(identifier) is None
                 for identifier in dirty):
            self._projection_cache.pop(record.key, None)
            self._roster.sync(self._projection(record))
        else:
            for identifier in dirty:
                entry = self._roster.entry(identifier)
                row = record.subagents[identifier]
                self._roster.update_entry(identifier, dict(row, name=entry.fields["name"],
                    avatar=entry.fields["avatar"], active=row.get("status") in ACTIVE))
        self._roster_needs_sync = False
        self._notify_active_changes(previous_count, previous_first)

    def _notify_active_changes(self, previous_count, previous_first):
        if previous_count != self.activeCount:
            self.activeCountChanged.emit()
        if previous_first is not self.firstActive:
            self.firstActiveChanged.emit()

    def _rows(self, record):
        if not record.subagents:
            saved = self.controller.store.data.get("sessionMeta", {}).get(record.id, {}).get("subagents", [])
            for row in saved:
                if isinstance(row, dict) and isinstance(row.get("id"), str):
                    row = dict(row)
                    if row.get("status") in ACTIVE:
                        row["status"] = "stopped"
                    record.subagents[row["id"]] = row
        return record.subagents

    def _projection(self, record):
        if record.key == self._forgotten_view:
            return {}
        rows = self._rows(record)
        cached = self._projection_cache.get(record.key)
        if cached and cached[0] == len(rows): return cached[1]
        def slot(row):
            value = row.get("avatarSlot", 0)
            return value if isinstance(value, int) and 0 <= value < 4 else 0
        totals = [sum(slot(row) == i for row in rows.values()) for i in range(4)]
        counts = [0,0,0,0]
        projected = {}
        for row in rows.values():
            index = slot(row); counts[index] += 1
            name = (row.get("profileName") or self._character_names[index]) + (f" · {counts[index]}" if totals[index] > 1 else "")
            projected[row["id"]] = dict(row, avatar=AVATARS[index], name=name, active=row.get("status") in ACTIVE)
        self._projection_cache[record.key] = (len(rows), projected)
        return projected

    @Property("QVariantList", notify=changed)
    def agents(self):
        return list(self._projection(self.controller._view).values())

    @Property("QVariantList", notify=changed)
    def activeAgents(self):
        return [row for row in self.agents if row["active"]]

    @Property(int, notify=activeCountChanged)
    def activeCount(self):
        return self._active_roster.rowCount()

    @Property(QObject, constant=True)
    def activeModel(self):
        return self._active_roster

    @Property(QObject, notify=firstActiveChanged)
    def firstActive(self):
        return self._active_roster.data(self._active_roster.index(0, 0), ENTRY_ROLE)

    @Slot(str, result=QObject)
    def rowForId(self, identifier):
        return self._roster.entry(identifier)

    @Property(QObject, constant=True)
    def conversation(self):
        return self.presentation

    def _compact(self):
        if self.owner:
            self._command(self.owner, {'action': 'compact', 'id': self.selected_id, 'requestId': uuid.uuid4().hex})

    @Property(QObject, notify=contextChanged)
    def messageModel(self):
        return self.model

    @Property(int, notify=contextChanged)
    def messageCount(self):
        return self.model.rowCount()

    @Slot(int, result="QVariantMap")
    def displayMessage(self, row):
        return self.model.message(row, synchronous=True)

    @Slot(str)
    def copyChatSelection(self, raw):
        import json
        from .chat_copy import selected_text
        selection = json.loads(raw)
        snapshot, overlay = self.model.snapshot, copy.deepcopy(self.model.rows)
        script = (self.controller.root / "app/qml/markdown.js").read_text(encoding="utf-8")
        self.controller._copy_chat(lambda: selected_text(script, snapshot, overlay, selection["anchor"], selection["cursor"], selection.get("expanded", {})))

    @Property("QVariantMap", notify=selectedChanged)
    def selected(self):
        if self.owner is self.controller._view and (entry := self._roster.entry(self.selected_id)):
            return entry.fields
        return self._projection(self.owner).get(self.selected_id, {}) if self.owner else {}

    @Property("QVariantMap", notify=modelSelectionChanged)
    def modelSelection(self):
        return self._published_model_selection

    def _refresh_model_selection(self):
        if self._closed or not self.owner:
            return
        row = self._published_selection
        alias = row.get("modelAlias", "")
        route = {}
        gateway = getattr(self.controller, "gateway", None)
        if alias and gateway is not None:
            try:
                route = select_route(gateway, alias, include_hidden=True)
            except ValueError:
                pass
        self._publish_model_selection(composer_selection(route, alias, row.get("modelEffort", "off")))

    def _publish_model_selection(self, selection):
        if self._published_model_selection != selection:
            self._published_model_selection = selection
            self.modelSelectionChanged.emit()

    @Slot(str, str)
    def selectModel(self, provider, alias):
        try:
            route = select_route(self.controller.gateway, alias)
        except ValueError:
            self.controller.toast.emit("请选择可用模型")
            return
        if route.get("providerID") == provider and alias != GROUP_MODEL:
            selection = composer_selection(route, alias, self.modelSelection["effort"])
            self._set_model(selection["alias"], selection["effort"])

    @Slot(str)
    def setReasoningEffort(self, effort):
        selection = self.modelSelection
        if selection["provider"] and not selection["group"] and effort in ("off", *selection["levels"]):
            self._set_model(selection["alias"], effort)

    def _set_model(self, alias, effort):
        if self.owner and self.selected_id:
            self._command(self.owner, {"action": "set-model", "id": self.selected_id, "model": alias,
                                       "effort": effort, "requestId": uuid.uuid4().hex})

    @Property("QVariantMap", notify=contextChanged)
    def context(self):
        key = (self.owner.key, self.selected_id) if self.owner else None
        snapshot = self._draft_snapshot(key)
        return {"loading": self.loading, "error": self.error, "truncated": self.truncated,
                "pending": any(item["key"] == key for item in self._pending.values()),
                "retry": self._retry,
                "draft": snapshot.get("text", self._drafts.get(key, "")),
                "attachments": copy.deepcopy(snapshot.get("attachments", self._attachments.get(key, []))),
                "cursorPosition": snapshot.get("cursorPosition", -1),
                "selectionStart": snapshot.get("selectionStart", -1),
                "selectionEnd": snapshot.get("selectionEnd", -1),
                "composerScrollY": snapshot.get("composerScrollY", 0.0),
                "scopeKey": self._scope(key).encode() if self._scope(key) else ""}

    def _scope(self, key=None):
        """Return the persistent child-composer scope for a roster entry."""
        if not key or not key[1]:
            return None
        owner = self.owner
        if owner is None or owner.key != key[0]:
            owner = getattr(getattr(self.controller, "_pool", None), "records", {}).get(key[0])
        if owner is None or getattr(owner, "draft_deleted", False):
            return None
        factory = getattr(self.controller, "_draft_scope", None)
        if factory is None:
            return None
        try:
            return factory(owner, kind="subagent", child=key[1])
        except (TypeError, ValueError):
            return None

    def _draft_snapshot(self, key=None):
        scope = self._scope(key)
        cache = getattr(self.controller, "_draft_cache", {})
        if scope is None:
            value = {}
        else:
            getter = getattr(cache, "get", None)
            try:
                value = getter(scope) if getter is not None else cache.get(scope, {})
            except (TypeError, ValueError, OSError):
                value = {}
        if not isinstance(value, dict):
            value = {}
        if key is not None:
            if self._drafts.get(key) is not None:
                value = {**value, "text": self._drafts.get(key, "")}
            if key in self._attachments:
                value = {**value, "attachments": copy.deepcopy(self._attachments[key])}
        return value

    def clear_drafts(self, record_key):
        for cache in (self._drafts, self._attachments):
            for key in list(cache):
                if key[0] == record_key:
                    del cache[key]

    def _hydrate_draft(self, key):
        if key in self._drafts and key in self._attachments:
            return
        value = self._draft_snapshot(key)
        if not value:
            return
        if isinstance(value.get("text"), str):
            self._drafts[key] = value["text"]
        if isinstance(value.get("attachments"), list):
            from .draft_attachments import report_removed, restore_attachments
            valid, missing = restore_attachments(value["attachments"])
            self._attachments[key] = valid
            if missing or any(item.get("unavailable") for item in valid):
                self._persist_draft(key, attachments=valid, immediate=True)
            if missing:
                report_removed(self.controller, missing)
            if not any(item.get("retryable") for item in self._attachments[key]):
                self._restore_remote_attachments(key, verify_local=True)

    def _restore_remote_attachments(self, key, *, verify_local=False):
        """Re-upload local references restored into a remote sub-agent composer."""
        items = self._attachments.get(key, [])
        if not items or not self.owner:
            return
        from .remote_attachments import service as remote_attachments

        def changed():
            self._persist_draft(key, attachments=copy.deepcopy(self._attachments.get(key, [])))
            self.contextChanged.emit()

        service = remote_attachments(self.controller)
        holder = lambda: self._attachments.get(key, [])
        if not service.restore(self.owner, holder, changed) and verify_local:
            service.verify_restored(holder, changed)

    def _persist_draft(self, key, **fields):
        scope = self._scope(key)
        if scope is None:
            return
        updater = getattr(self.controller, "_draft_update", None)
        if updater is None:
            coordinator = getattr(self.controller, "_draft_cache", None)
            updater = getattr(coordinator, "update", None)
        if updater is None:
            return
        try:
            updater(scope, **fields)
        except (TypeError, ValueError, OSError):
            return

    @Property("QVariantList", notify=queueChanged)
    def queuedMessages(self):
        from .message_attachments import split_attachments
        key = (self.owner.key, self.selected_id) if self.owner else None
        result = []
        for item in self._queues.get(key, []):
            text, attachments = split_attachments(item["text"])
            result.append({**item, "text": text, "attachments": attachments})
        return result

    @Slot(str)
    def copy(self, text):
        self.controller.copy(text)

    def _queue_command(self, action, identifier=None):
        if not self.owner: return False
        if identifier is not None and not any(row["id"] == identifier for row in self.queuedMessages): return False
        return self._command(self.owner, {"action": action, "id": self.selected_id, "queueId": identifier, "requestId": uuid.uuid4().hex})

    @Slot(str)
    def editQueued(self, identifier): self._queue_command("edit-queue", identifier)

    @Slot(str)
    def removeQueued(self, identifier): self._queue_command("delete-queue", identifier)

    @Slot(str)
    def steerQueued(self, identifier): self._queue_command("steer-queued", identifier)

    def merge(self, record, row):
        self._merge_rows(record, (row,))

    def _merge_rows(self, record, updates):
        if self._closed or not isValid(self):
            return
        rows = self._rows(record)
        changed = persist = immediate = flush_stream = False
        for row in updates:
            if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                continue
            identifier = row["id"]
            old = rows.get(identifier, {})
            current = {**old, **row}
            if row.get("status") in ACTIVE and "pendingQuestion" not in row:
                current.pop("pendingQuestion", None)
            if not isinstance(current.get("avatarSlot"), int):
                counts = [sum(r.get("avatarSlot") == i and r.get("status") in ACTIVE for r in rows.values()) for i in range(4)]
                current["avatarSlot"] = counts.index(min(counts)) if current.get("status") in ACTIVE else len(rows) % 4
            if old == current:
                continue
            rows[identifier] = current
            changed = True
            persist = persist or any(old.get(key) != current.get(key) for key in
                                     ("status", "outputFile", "avatarSlot", "modelAlias", "modelEffort"))
            question_changed = old.get("pendingQuestion") != current.get("pendingQuestion")
            immediate = immediate or not old or question_changed
            if record is self.owner and identifier == self.selected_id:
                flush_stream = question_changed or current.get("status") not in ACTIVE
            if record is self.controller._view:
                # Only membership and naming changes can affect other rows.
                if (not old or old.get("avatarSlot") != current["avatarSlot"]
                        or old.get("profileName") != current.get("profileName")):
                    self._roster_needs_sync = True
                else:
                    self._roster_dirty.add(identifier)
        if not changed:
            return
        self._projection_cache.pop(record.key, None)
        record.subagents_active = any(r.get("status") in ACTIVE for r in rows.values())
        if persist and record.id:
            # Persist compact pointers, not partial messages or large results.
            compact = [{k: v for k, v in r.items() if k not in ("result", "error", "activity")} for r in rows.values()]
            self.controller.store.data["sessionMeta"].setdefault(record.id, {})["subagents"] = compact
            self._save.start()
        if record is self.controller._view and record.key != self._forgotten_view:
            if flush_stream and self._stream.isActive():
                self._publish()
            self._notify_changed(immediate=persist or immediate)

    def sync(self, record):
        for message in record.messages:
            for tool in message.get("tools", []):
                if tool.get("subagent"):
                    live = record.subagents.get(tool["subagent"]["id"])
                    if not live:
                        self.merge(record, tool["subagent"])

    @Slot()
    def _view_changed(self):
        if self._closed:
            return
        self._forgotten_view = None
        self._roster_needs_sync = True
        self.closeView()
        self.sync(self.controller._view)
        self._notify_changed(immediate=True)

    @Slot(str)
    def open(self, agent_id):
        defer = getattr(self.controller, "_defer_composer_navigation", None)
        if defer and defer(lambda: self.open(agent_id)):
            return
        record = self.controller._view
        if self._closed or record.key == self._forgotten_view:
            return
        self.sync(record)
        if agent_id not in self._rows(record):
            self.controller.toast.emit("当前会话中没有这个子代理")
            return
        self.closeView()
        self.owner, self.selected_id = record, agent_id
        self._hydrate_draft((record.key, agent_id))
        self.presentation.switch_to(record.key + "/" + agent_id, ScopeKey.session(record, "subagent", agent_id))
        self.model = self.presentation.model
        row = record.subagents[agent_id]
        self.error, self.loading, self.truncated = "", not row.get("recoveredDraft"), False
        self._notify_changed(immediate=True)
        self.queueChanged.emit()
        self.contextChanged.emit()
        self.requested.emit()
        if row.get("recoveredDraft"):
            return
        if record.process:
            if not record.ready and row.get("outputFile"):
                self._load_file(row["outputFile"])
            self._command(record, {"action": "watch", "id": agent_id})
        elif row.get("outputFile"):
            self._load_file(row["outputFile"])
            self.presentation.available = bool(record.model)
        else:
            if not self._command(record, {"action": "watch", "id": agent_id}):
                self.loading, self.error = False, "暂时无法加载子代理上下文"
                self.contextChanged.emit()

    @Slot()
    def closeView(self):
        if self.owner and (cache := getattr(self.controller, "_draft_cache", None)):
            cache.flush()
        if self.owner:
            voice = getattr(self.controller, "voiceInput", None)
            if voice is not None:
                voice.cancelDestination("subagent")
            self._deferred[self.owner.key] = [command for command in self._deferred.get(self.owner.key, []) if command.get("action") != "watch"]
        if self.owner and self.owner.process:
            self.controller._write_pi({"type": "subagent-command", "action": "unwatch"}, self.owner)
        self._generation += 1
        self._stream.stop()
        self.owner, self.selected_id = None, ""
        if not self._closed:
            self._publish_model_selection(composer_selection({}, "", "off"))
        self._retry = {}
        self.presentation.switch_to("")
        self.model = self.presentation.model
        self._full_history = False
        self._history_read = False
        self._pending_live, self._pending_events = [], []
        self.queueChanged.emit()
        self._projection_cache.clear()
        self.messages = []
        self.model.set_snapshot(None)
        self.model.update([])
        self.loading = False
        self.error = ""
        self._notify_changed(immediate=True)
        self.contextChanged.emit()

    def forget(self, records):
        keys = {record.key for record in records}
        current_key = self.controller._view.key
        if current_key in keys:
            self._forgotten_view = current_key
            self._roster_dirty.clear()
            previous_count = self.activeCount
            previous_first = self.firstActive
            self._roster.sync({})
            self._notify_active_changes(previous_count, previous_first)
        if self.owner and self.owner.key in keys:
            self.closeView()  # Invalidates any in-flight child-history result.
        for cache in (self._drafts, self._attachments, self._queues):
            for key in list(cache):
                if key[0] in keys: cache.pop(key)
        from .remote_attachments import cancel_removed
        cancel_removed(self.controller)
        for key in keys:
            self._projection_cache.pop(key, None)
            self._deferred.pop(key, None)
        for identifier, value in list(self._pending.items()):
            if value['key'][0] in keys: self._pending.pop(identifier)
        # At most three detached child previews; drop plaintext on deletion.
        self._history_cache.clear()
        self.presentation.views.file_weights.clear()
        self._notify_changed(immediate=True)
        self.queueChanged.emit()

    def restore_forgotten_view(self, records):
        current_key = self.controller._view.key
        if self._forgotten_view == current_key and any(record.key == current_key for record in records):
            self._forgotten_view = None
            self._roster_needs_sync = True
            self._notify_changed(immediate=True)

    def has_pending_input(self, record):
        return any(item['key'][0] == record.key for item in self._pending.values())

    def _command(self, record, command):
        switching = record.busy and record.action in ("open", "new", "reload", "fork", "navigate", "subagent-open")
        if record.process and record.ready and not switching:
            self.controller._write_pi({"type": "subagent-command", **command}, record)
            return True
        if record.process:
            self._deferred.setdefault(record.key, []).append(command)
            return True
        if not record.busy:
            return self.controller._command_pi("subagent-open", record, command=command)
        return False

    def process_ready(self, record):
        if not record.ready or record.busy and record.action in ("open", "new", "reload", "fork", "navigate", "subagent-open"):
            return
        for command in self._deferred.pop(record.key, []):
            if command.get("action") == "watch" and (record is not self.owner or command.get("id") != self.selected_id):
                continue
            self.controller._write_pi({"type": "subagent-command", **command}, record)

    @Slot(str)
    def setDraft(self, text):
        if self.owner:
            key = (self.owner.key, self.selected_id)
            self._drafts[key] = text
            self._persist_draft(key, text=text)

    @Slot('QVariantMap')
    def setDraftSnapshot(self, snapshot):
        if not self.owner or not self.selected_id or not isinstance(snapshot, dict):
            return
        key = (self.owner.key, self.selected_id)
        scope_key = snapshot.get("scopeKey")
        expected_scope = self._scope(key)
        if scope_key and (expected_scope is None or scope_key != expected_scope.encode()):
            return
        text = snapshot.get("text", self._drafts.get(key, ""))
        attachments = snapshot.get("attachments")
        if isinstance(text, str):
            self._drafts[key] = text
        if isinstance(attachments, list):
            self._attachments[key] = copy.deepcopy(attachments)
            from .remote_attachments import cancel_removed
            cancel_removed(self.controller)
        self._persist_draft(key, **{name: snapshot[name] for name in
                                    ("text", "attachments", "cursorPosition", "selectionStart",
                                     "selectionEnd", "composerScrollY") if name in snapshot})
        self.contextChanged.emit()

    @Slot(str, result=bool)
    def addAttachments(self, raw):
        import json
        if not self.owner or not self.selected_id: return False
        key = (self.owner.key, self.selected_id)
        items = self._attachments.setdefault(key, [])
        accepted = False
        try:
            urls = json.loads(raw)
            if not isinstance(urls, list): return False
            for url in urls:
                if len(items) >= 20:
                    self.controller.toast.emit("一次最多添加 20 个附件"); break
                try:
                    item = self.controller._file_attachment(url, encode_image=False, include_web=True)
                    if item is None: continue
                    if not any(existing["path"] == item["path"] for existing in items): items.append(item)
                    accepted = True
                except (ValueError, OSError):
                    self.controller.toast.emit("无法读取附件")
        except (ValueError, TypeError):
            self.controller.toast.emit("无法读取附件")
        if accepted:
            from .remote_attachments import stage_pane_attachments
            stage_pane_attachments(self, self.owner, key, lambda: self._attachments.get(key, []),
                                   self.contextChanged.emit)
        else:
            self.contextChanged.emit()
        return accepted

    @Slot(str)
    def removeAttachment(self, identifier):
        if not self.owner: return
        key = (self.owner.key, self.selected_id)
        self._attachments[key] = [item for item in self._attachments.get(key, []) if item["id"] != identifier]
        from .remote_attachments import cancel_removed
        cancel_removed(self.controller)
        self._persist_draft(key, attachments=copy.deepcopy(self._attachments[key]))
        self.contextChanged.emit()

    @Slot(str, result=bool)
    def send(self, text):
        delivery = getattr(self.controller, "runningInputDelivery", "afterTask")
        if delivery == "sendNow":
            return self._send(text, interrupt=True)
        if delivery == "afterTools":
            return self._send(text, steering=True)
        return self._send(text)

    @Slot(str, result=bool)
    def steer(self, text):
        if not text.strip() and not self.context["attachments"]:
            return bool(self.queuedMessages) and self._queue_command("promote-queue")
        return self._send(text, interrupt=True)

    def _send(self, text, interrupt=False, steering=False):
        import time
        from .message_attachments import attachment_prompt
        text = text.strip()
        key = (self.owner.key, self.selected_id) if self.owner else None
        attachments = self._attachments.get(key, [])
        if (not self.owner or self.loading or (not text and not attachments) or self.context["pending"]
                or self.owner.subagents.get(self.selected_id, {}).get("recoveredDraft")):
            return False
        from .draft_attachments import remote_dispatch_ready, restored_reference_unavailable, unavailable_attachment_message
        from .remote_attachments import fingerprints_ready
        owner = self.owner
        if (not fingerprints_ready(self.controller, attachments, current=lambda: self._attachments.get(key, []),
                                   scope=lambda: self._scope(key))
                or self.owner is not owner or (owner.key, self.selected_id) != key):
            return False
        if any(restored_reference_unavailable(self.controller, self.owner, item) for item in attachments):
            self.controller.toast.emit(unavailable_attachment_message(attachments))
            return False
        if attachments:
            count = len(attachments)
            self._restore_remote_attachments(key)
            if len(attachments) != count:
                return False
        if any(item.get("uploading") for item in attachments):
            self.controller.toast.emit("附件正在上传到服务器，上传完成后再发送")
            return False
        if not remote_dispatch_ready(self.controller, self.owner, attachments):
            self.controller.toast.emit(unavailable_attachment_message(attachments))
            return False
        prompt = attachment_prompt(text, attachments)
        if len(prompt) > 65536:
            self.controller.toast.emit("请输入消息，长度不得超过 64K 字符"); return False
        row = self.owner.subagents.get(self.selected_id, {})
        if row.get("status") == "queued":
            self.controller.toast.emit("子代理正在排队，请在开始运行后发送指引")
            return False
        request = uuid.uuid4().hex
        self._pending[request] = {"key": key, "text": text, "attachmentIds": {item["id"] for item in attachments}, "time": time.monotonic()}
        self._drafts[(self.owner.key, self.selected_id)] = text
        self._persist_draft(key, text=text)
        self._pending[request]["revision"] = self._draft_snapshot(key).get("revision")
        if cache := getattr(self.controller, "_draft_cache", None):
            cache.flush()
        if not self._command(self.owner, {"action": "send", "id": self.selected_id, "text": prompt,
                "mode": "interrupt" if interrupt else "steering" if steering else "followUp", "messageId": request, "requestId": request}):
            self._pending.pop(request)
            self.controller.toast.emit("Pi 尚未就绪，请稍后重试")
            return False
        self.contextChanged.emit()
        return True

    @Slot()
    def stop(self):
        if self.owner:
            self._command(self.owner, {"action": "stop", "id": self.selected_id})

    def handle(self, record, event):
        if self._closed or not isValid(self):
            return
        kind = event.get("type")
        if kind == "subagents":
            self._merge_rows(record, event.get("agents", []))
        elif kind == "subagent_queue":
            self._queues[(record.key, event["id"])] = copy.deepcopy(event.get("items", []))
            self.queueChanged.emit()
        elif kind in ("subagent_queue_edited", "subagent_queue_returned"):
            items = [event["item"]] if kind == "subagent_queue_edited" else event.get("items", [])
            self._restore_queue(record, event["id"], items)
        elif kind == "subagent_command":
            pending = self._pending.pop(event.get("requestId"), None)
            if not event.get("ok"):
                self.controller.toast.emit(event.get("message") or "子代理操作失败")
                if event.get("action") == "watch" and record is self.owner:
                    self.loading, self.error = False, event.get("message") or "无法加载子代理"
            elif pending and not pending.get("returned"):
                current = self._draft_snapshot(pending["key"])
                if (self._drafts.get(pending["key"], "") == pending["text"]
                        and current.get("revision") == pending.get("revision")):
                    self._drafts[pending["key"]] = ""
                self._attachments[pending["key"]] = [item for item in self._attachments.get(pending["key"], []) if item["id"] not in pending["attachmentIds"]]
                self._persist_draft(pending["key"], text=self._drafts.get(pending["key"], ""),
                                    attachments=copy.deepcopy(self._attachments.get(pending["key"], [])))
                if cache := getattr(self.controller, "_draft_cache", None):
                    cache.flush()
                if self.owner and pending["key"] == (self.owner.key, self.selected_id):
                    self.messageSent.emit(self.selected_id)
            self.contextChanged.emit()
        elif record is self.owner and event.get("id") == self.selected_id:
            if kind == "subagent_usage":
                choice = event.get("selection") or {}
                row = self._rows(record).get(self.selected_id, {})
                alias, effort = choice.get("model"), choice.get("effort", "off")
                if alias and (alias, effort) != (row.get("modelAlias"), row.get("modelEffort")):
                    self.merge(record, {"id": self.selected_id, "modelAlias": alias, "modelEffort": effort})
                self.presentation.usage = event.get("usage", {})
                self.presentation.available = bool(event.get("compactAvailable"))
                self.presentation.busy_value = bool(event.get("busy") or self.presentation.status)
                self.presentation.chatChanged.emit()
                return
            if kind == "subagent_context":
                self._generation += 1
                self.error = ""
                self._retry = event.get("retry") or {}
                self.contextChanged.emit()
                self.presentation.usage = event.get("usage", {})
                self.presentation.available = bool(event.get("compactAvailable"))
                if event.get("file"):
                    self._pending_live, self._pending_events = copy.deepcopy(event.get("live", [])), []
                    self._load_file(event["file"], event.get("leafId") or None)
                else:
                    self.model.set_snapshot(None)
                    self.messages = copy.deepcopy(event.get("messages", []))
                    self.truncated, self.loading = bool(event.get("truncated")), False
                    self._publish()
            elif kind == "subagent_event":
                self._event(event["event"])

    def _restore_queue(self, record, identifier, items):
        from .message_attachments import split_attachments
        key = (record.key, identifier)
        texts = []
        attachments = self._attachments.setdefault(key, [])
        for item in items:
            text, files = split_attachments(item["text"])
            pending = self._pending.get(item.get("id"))
            already_in_editor = pending and pending["key"] == key and self._drafts.get(key, "") == pending["text"]
            if pending and pending["key"] == key: pending["returned"] = True
            if text and not already_in_editor: texts.append(text)
            for file in files:
                if not any(existing["path"] == file["path"] for existing in attachments):
                    attachments.append({**file, "id": uuid.uuid4().hex})
        self._drafts[key] = "\n\n".join(part for part in [self._drafts.get(key, ""), *texts] if part)
        self._persist_draft(key, text=self._drafts[key], attachments=attachments)
        self.contextChanged.emit()
        if self.owner is record and self.selected_id == identifier: self.draftRestored.emit(identifier)

    def _event(self, event):
        if event.get("type") == "network_retry":
            self._retry = event if event.get("active") else {}
            self.contextChanged.emit()
            return
        if self._history_read:
            self._pending_events.append(copy.deepcopy(event))
            return
        kind = event["type"]
        self.loading = False
        if kind == "compaction_event":
            from .transcripts import compaction_view
            row = compaction_view({'type':'custom','customType':'umeko-compaction','data':event,'id':event.get('entryId'),'timestamp':event.get('timestamp')})
            if row:
                found = next((message for message in self.messages if message.get('compaction',{}).get('eventId') == event.get('eventId')), None)
                if found is None: self.messages.append(row)
                else: found['compaction'] = row['compaction']
                self.presentation.status = "正在压缩上下文" if event.get('state') == 'running' else ""
                self._refresh_presentation_state()
            self._publish()
            return
        if kind == "user_start":
            message = {"role": "user", "text": clip_text(event.get("text", ""), 131072, tail=True), "timestamp": event.get("timestamp")}
            if self.messages and self.messages[-1].get("role") == "user" and event.get("timestamp") is not None and self.messages[-1].get("timestamp") == event["timestamp"]:
                self.messages[-1].update(message)
            else:
                self.messages.append(message)
        elif kind == "assistant_start":
            last = self.messages[-1] if self.messages else {}
            if event.get("retry") and last.get("role") == "assistant" and not last.get("tools"):
                last.update(text="", thinking="", timestamp=event.get("timestamp"))
            elif last.get("role") != "assistant" or last.get("text") or last.get("tools") or last.get("thinking"):
                self.messages.append({"role": "assistant", "text": "", "timestamp": event.get("timestamp")})
        elif kind in ("delta", "thinking_delta", "message", "tool"):
            if not self.messages or self.messages[-1].get("role") != "assistant":
                self.messages.append({"role": "assistant", "text": ""})
            message = self.messages[-1]
            if kind in ("delta", "thinking_delta"):
                key = "text" if kind == "delta" else "thinking"
                value = message.get(key, "") + event.get("text", "")
                if len(value) > 131072:
                    self.truncated = True
                message[key] = clip_text(value, 131072, tail=True)
            elif kind == "message":
                message.update({key: event[key] for key in ("text", "thinking", "error", "errorMessage", "stopReason", "timestamp") if key in event})
                for key in ("text", "thinking"):
                    if len(message.get(key, "")) > 131072:
                        message[key] = clip_text(message[key], 131072, tail=True)
                        self.truncated = True
            else:
                tools = message.setdefault("tools", [])
                tool = next((tool for tool in tools if tool["id"] == event["id"]), None)
                if tool is None:
                    tool = tool_view(event["id"], event["name"], event.get("args", {}), self.owner.workspace)
                    tools.append(tool)
                tool["state"] = event["state"]
                if event["name"].startswith("mcp__") and isinstance(event.get("mcp"), dict):
                    tool["mcp"] = desktop_mcp(event["mcp"])
                for key in ("result", "media"):
                    if event.get(key) is not None:
                        tool[key] = event[key]
                if event.get("media") and self.controller._chat_visible:
                    self.controller._open_chatbox_previews(self.owner, event, self.presentation)
                if len(tools) > 32:
                    del tools[:-32]
                    self.truncated = True
        if not self._full_history and len(self.messages) > 200:
            self.messages = self.messages[-200:]
            self.truncated = True
        if not self._stream.isActive():
            self._stream.start()

    def _publish(self):
        if self._closed or not isValid(self):
            return
        self._stream.stop()
        # A single very long live turn must not grow the native QML document
        # without bound. Full history is still readable from its native file.
        weight = 0
        for offset, message in enumerate(reversed(self.messages)):
            weight += len(message.get("text", "")) + len(message.get("thinking", ""))
            weight += sum(len(tool.get("result", "")) + 16384 for tool in message.get("tools", []))
            if not self._full_history and weight > 1024 * 1024 and offset:
                self.messages = self.messages[-offset:]
                self.truncated = True
                break
        self.presentation.update(self.messages)
        self.contextChanged.emit()

    def _load_file(self, file, leaf=None):
        self._generation += 1
        generation = self._generation
        self.loading = self._history_read = True
        self.contextChanged.emit()
        def read():
            result = {"generation": generation}
            try:
                if not Path(file).is_file():
                    raise OSError("子代理的会话文件已不存在")
                stat = Path(file).stat()
                signature = (str(file), stat.st_size, stat.st_mtime_ns, leaf)
                cached = self._history_cache.get(signature)
                if cached is not None:
                    result.update(cached)
                elif self.controller.transcripts.large(file):
                    result["snapshot"] = self.controller.transcripts.open(file, leaf=leaf, cancelled=lambda: generation != self._generation or self._closed)
                else:
                    result["messages"], _ = preview(file, leaf)
                result["signature"] = signature
            except Exception as error:
                result["error"] = str(error)
            if not self._closed and isValid(self):
                self.loaded.emit(result)
        if self._file_job is not None: self._file_job.cancel()
        self._file_job = self._file_reader.submit(read)

    @Slot(object)
    def _loaded(self, result):
        if self._closed or result["generation"] != self._generation:
            return
        self.loading = False
        self._full_history = True
        self.error = result.get("error", "")
        if 'signature' in result:
            self.presentation.views.remember_file(result['signature'], {
                k: result[k] for k in ('snapshot', 'messages') if k in result})
        self.model.set_snapshot(result.get("snapshot"))
        self.messages = copy.deepcopy(result.get("messages", []))
        for live in self._pending_live:
            if live.get('customType') == 'umeko-compaction':
                if result.get('snapshot'): continue  # indexed receipts preserve the live native state
                row = next((row for row in self.messages if row.get('compaction', {}).get('eventId') == live['compaction']['eventId']), None)
                if row is not None:
                    row['compaction'] = copy.deepcopy(live['compaction'])
                    continue
            self.messages.append(live)
        self._pending_live = []
        self._history_read = False
        events, self._pending_events = self._pending_events, []
        for event in events: self._event(event)
        self._publish()

    def _expire(self):
        import time
        expired = [key for key, item in self._pending.items() if time.monotonic() - item["time"] > 30]
        for key in expired:
            self._pending.pop(key)
        if expired:
            self.controller.toast.emit("子代理暂未确认收到消息，输入内容已保留")
            self.contextChanged.emit()

    def close(self):
        if self._closed or not isValid(self):
            return
        self._closed = True
        self._list_notification_pending = False
        self._change_timer.stop()
        self._file_reader.shutdown(wait=False, cancel_futures=True)
        self.closeView()
        self._deadline.stop()
        if self._save.isActive():
            self._save.stop()
            self.controller.store.save()
        self.presentation.close()
