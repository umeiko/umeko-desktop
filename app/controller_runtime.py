"""Route native Pi events to their owning session, independently of the view."""
from .pi_sessions import is_stopping
from .text_limits import clip_text
from .model_groups import GROUP_MODEL, GROUP_PROVIDER
from .pi_capabilities import merge_resources, from_legacy, without_remote_workspace_tools
import copy
import json
import logging
import os
import re
import sys
import time
import uuid
from pathlib import Path
from PySide6.QtCore import QProcess, QTimer

from .pi_runtime import node_executable
from .webview import configuration as webview_configuration
from .transcripts import tool_view, compaction_view, compaction_status, subagent_status, patch_files
from .message_attachments import attachment_prompt, split_attachments
from .chat_state import DraftSubmission, ScopeKey
from .draft_attachments import (prepare_attachments_for_send, remote_dispatch_ready,
                                restored_reference_unavailable, unavailable_attachment_message)
from .draft_coordinator import fits_draft, recovery_chunks
from .chat_state_store import RECOVERY_PREFIX
from .remote_attachments import service as remote_attachment_service, uploading as remote_attachments_uploading
from .database import SELECTORS as DATABASE_SELECTORS, TABLE_SUFFIXES, check_tables
from .database_knowledge import DOCUMENT_SUFFIXES
from .model_reasoning import reconcile_effort
from .task_recovery import is_batch_prompt, sanitize_queued_inputs
from .workbench import save_scope

log = logging.getLogger(__name__)
STOP_RECEIPT_DEADLINE_MS = 6500
FORCE_STOP_ESCALATION_GRACE_S = 1.0
STOP_TERMINAL = {'done': 'stopped', 'failed': 'stop_failed', 'timed_out': 'stop_timed_out'}
RECOVERABLE_ACTIONS = ('prompt', 'staged-continue', 'resume-model')

# These Pi commands can run without creating a chat turn. Keep the short label
# and its explanation together across cold starts and reused runtimes.
SESSION_ACTIVITY = {
    'inspect': ('正在检查工具', '正在检查当前会话可用的工具、技能和 MCP 服务。'),
    'reload': ('正在刷新资源', '正在重新加载当前会话的工具、技能和扩展。'),
    'mcp-command': ('正在重连 MCP', '正在重新连接 MCP 服务并更新工具列表。'),
    'warm': ('正在准备会话', '正在启动会话运行环境。'),
    'load': ('正在加载会话', '正在为组件加载会话数据。'),
    'open': ('正在切换会话', '正在读取所选会话的历史记录。'),
    'new': ('正在创建会话', '正在初始化新会话。'),
    'fork': ('正在创建分支', '正在从选定消息创建会话分支。'),
    'navigate': ('正在切换分支', '正在恢复所选分支的会话上下文。'),
    'side-open': ('正在打开侧聊', '正在为侧聊准备会话上下文。'),
    'subagent-open': ('正在连接子代理', '正在连接子代理会话并读取任务状态。'),
    'system-prompt': ('正在读取提示词', '正在获取当前会话的系统提示词。'),
    'plugin-session-acquire': ('正在准备组件会话', '正在为组件创建或恢复会话。'),
}


def _set_command_phase(record, *, loading=False):
    if loading:
        record.phase, record.tool_status = 'loading', '正在加载 Pi'
    elif record.action in ('prompt', 'compact', 'widget-notify', 'resume-model', 'staged-continue'):
        record.phase = 'running'
        record.tool_status = {'compact': '正在压缩上下文', 'staged-continue': '正在分阶段继续'}.get(record.action, '正在生成')
    else:
        record.phase = 'working'
        record.tool_status = SESSION_ACTIVITY.get(record.action, ('正在更新会话', ''))[0]


def _clear_network_activity(record):
    start = record.network_activity_start
    if start is not None:
        record.messages[start:] = [row for row in record.messages[start:]
                                   if not row.get('networkActivityTemporary')]
        record.network_activity_start = None
    return start


def _clear_async_compaction_notice(record):
    first = next((i for i, row in enumerate(record.messages)
                  if row.get('customType') == 'umeko-async-compaction'), None)
    if first is not None:
        record.messages[first:] = [row for row in record.messages[first:]
                                   if row.get('customType') != 'umeko-async-compaction']
    return first


def _inject_async_compaction_notice(record):
    if not record.async_compaction_running or not record.async_compaction_notice:
        return
    if any(row.get('customType') == 'umeko-async-compaction' for row in record.messages):
        return
    notice = copy.deepcopy(record.async_compaction_notice)
    anchor = (notice.get('asyncCompaction') or {}).get('anchorEntryId') or ''
    if anchor:
        position = next((i for i, row in enumerate(record.messages)
                         if row.get('entryId') == anchor), None)
        if position is not None:
            record.messages.insert(position + 1, notice)
            return
    record.messages.append(notice)


def _record_set(record, name):
    value = getattr(record, name, None)
    if value is None:
        value = set()
        try:
            setattr(record, name, value)
        except (AttributeError, TypeError):
            pass
    return value


def _record_list(record, name):
    value = getattr(record, name, None)
    if value is None:
        value = []
        try:
            setattr(record, name, value)
        except (AttributeError, TypeError):
            pass
    return value


def _record_dict(record, name):
    value = getattr(record, name, None)
    if value is None:
        value = {}
        try:
            setattr(record, name, value)
        except (AttributeError, TypeError):
            pass
    return value


class PiControllerMixin:
    def _is_recoverable_record(self, record):
        if record is None or getattr(record, 'history_only', False):
            return False
        if (getattr(record, 'global_agent', '') or getattr(record, 'cowork', '')
                or getattr(record, 'cowork_builder', '') or getattr(record, 'im_channel', '')
                or getattr(record, 'terminal_owned', False) or getattr(record, 'external_pi', False)):
            return False
        meta = self.store.data.get('sessionMeta', {}).get(getattr(record, 'id', ''), {})
        if meta.get('pluginSession') or meta.get('archived') or meta.get('runtime') == 'external-pi':
            return False
        return True

    @staticmethod
    def _dedupe_queued_items(sources):
        combined = []
        seen = set()
        for source in sources:
            for item in sanitize_queued_inputs(list(source)):
                key = (item['mode'], item['text'])
                if key not in seen:
                    seen.add(key)
                    combined.append(item)
        return combined

    @classmethod
    def _recovery_queued_snapshot(cls, record, extra=None):
        sources = (
            getattr(record, 'queue', None) or (),
            getattr(record, 'pending_prompts', None) or (),
            getattr(record, 'recovery_pending_queue', None) or (),
            (getattr(record, 'resume_inflight_queue', None) or {}).values(),
            getattr(record, 'resume_queued_inputs', None) or (),
            getattr(record, 'resume_followup_after_done', None) or (),
            (extra,) if extra is not None else (),
        )
        return cls._dedupe_queued_items(sources)

    def _recovery_record_snapshot(self, record):
        user_prompt = ''
        for message in reversed(record.messages):
            if message.get('role') == 'user' and isinstance(message.get('text'), str) and message['text'].strip():
                user_prompt = message['text']
                break
        return {
            'sessionId': record.id,
            'sessionKey': getattr(record, 'key', ''),
            'sessionFile': record.file,
            'workspace': record.workspace,
            'provider': record.provider,
            'model': record.model,
            'title': record.title,
            'userPrompt': user_prompt,
            'queuedInputs': self._recovery_queued_snapshot(record),
            'awaitingApproval': bool(record.approval),
            'toolRunning': bool(getattr(record, 'active_tool_ids', None)),
        }

    def _sync_recovery_queue(self, record, extra=None):
        recovery = getattr(self, '_task_recovery', None)
        if recovery is None or not self._is_recoverable_record(record):
            return
        snapshot = self._recovery_queued_snapshot(record, extra=extra)
        if getattr(record, '_recovery_queued_cache', None) == snapshot:
            return
        record._recovery_queued_cache = snapshot
        recovery.update_state(
            record.id,
            session_key=getattr(record, 'key', ''),
            queued_inputs=snapshot,
        )

    def _flush_resume_queued_inputs(self, record):
        queued = getattr(record, 'resume_queued_inputs', None)
        if not queued or record.phase != 'running' or record.cancelled:
            return
        inflight = _record_dict(record, 'resume_inflight_queue')
        after_done = _record_list(record, 'resume_followup_after_done')
        while queued and record.phase == 'running' and not record.cancelled:
            item = queued.pop(0)
            text = item.get('text', '') if isinstance(item, dict) else str(item)
            mode = item.get('mode', 'followUp') if isinstance(item, dict) else 'followUp'
            if not text.strip():
                continue
            msg_id = uuid.uuid4().hex
            inflight[msg_id] = {'text': text, 'mode': mode}
            ok = self._send(
                text,
                steering=False,
                native_steer=(mode == 'steering'),
                workflow_record=record,
                use_composer=False,
                _message_id=msg_id,
            )
            if not ok:
                inflight.pop(msg_id, None)
                after_done.append({'text': text, 'mode': mode})
        self._sync_recovery_queue(record)

    def _schedule_resume_followup(self, record):
        if self._closing or record.cancelled or record.failed or not getattr(record, 'resume_followup_after_done', None):
            return
        def dispatch():
            after_done = getattr(record, 'resume_followup_after_done', None)
            if self._closing or record.cancelled or record.failed or record.busy or not after_done:
                return
            if self._pool.records.get(getattr(record, 'key', None)) is not record:
                return
            item = None
            text = ''
            while after_done:
                candidate = after_done.pop(0)
                raw = candidate.get('text', '') if isinstance(candidate, dict) else str(candidate)
                if raw.strip():
                    item, text = candidate, raw
                    break
            if item is None:
                return
            queued = _record_list(record, 'resume_queued_inputs')
            if after_done:
                queued[:] = list(after_done) + list(queued)
                after_done.clear()
            if not self._send(text, workflow_record=record, use_composer=False):
                self._restore_queued(record, [item, *queued])
                queued.clear()
        QTimer.singleShot(0, self, dispatch)

    @staticmethod
    def _database_starter_target(record, text):
        target = getattr(record, 'staged_starter', None)
        if not target:
            return None, False
        question, source_id, scope = target
        matched = bool(question) and str(text).strip() == str(question).strip()
        return ({'sourceId': str(source_id), 'scope': str(scope)} if matched and source_id else None), True

    def _database_send_fields(self, record, text, attachments):
        ordinary = []
        indexed_documents = []
        usages = {}
        for item in attachments:
            if not isinstance(item, dict):
                continue
            path = item.get('path')
            usage = item.get('databaseUsage')
            if usage is None and Path(path or '').suffix.lower() in DOCUMENT_SUFFIXES:
                usage = 'ordinary'
            if path and usage == 'ordinary':
                try:
                    ordinary.append(str(Path(path).resolve()))
                except (OSError, RuntimeError, ValueError):
                    ordinary.append(str(path))
            if path and usage in ('turn_ref', 'library', 'existing'):
                try:
                    normalized = str(Path(path).resolve())
                except (OSError, RuntimeError, ValueError):
                    normalized = str(path)
                indexed_documents.append(item.get('name') or Path(normalized).name)
                usages[normalized] = usage
        target, had_target = self._database_starter_target(record, text)
        fields = {'databaseOrdinaryFiles': ordinary}
        if indexed_documents:
            fields['databaseIndexedDocuments'] = indexed_documents
        if usages:
            fields['databaseDocumentUsages'] = usages
        if target:
            fields['databaseTargetSource'] = target
        return fields, had_target

    @staticmethod
    def _consume_database_starter(record, had_target):
        if had_target:
            record.staged_starter = None

    def _turn_status(self, record):
        """Execution is live only in this process; terminal UI metadata survives reopening."""
        if record.busy and (
            (record.action in ('prompt', 'widget-notify', 'resume-model', 'staged-continue') and record.prompt_started is not None)
            or (record.action == 'compact' and record.cancelled)
        ):
            state = getattr(record, 'stop_state', '')
            status = {'state': 'stopping' if record.cancelled else 'running', 'stopStage': state}
            if record.prompt_started is not None:
                elapsed = max(0, time.monotonic() - record.prompt_started)
                status['elapsed'] = elapsed
                status['startedAt'] = (time.time() - elapsed) * 1000
            if not record.cancelled and getattr(record, 'preparing_tools', ()):
                status['toolArgsPreparing'] = True
            elif not record.cancelled:
                last_assistant = next((row for row in reversed(record.messages)
                    if row.get('role') == 'assistant' and row.get('customType') != 'umeko-compaction'), None)
                tools = last_assistant.get('tools', ()) if last_assistant else ()
                waiting_subagent = any(
                    tool.get('state') == 'running' and (
                        (tool.get('name') == 'subagent'
                         and isinstance(tool.get('subagent'), dict) and not tool['subagent'].get('isBackground'))
                        or (tool.get('name') == 'get_subagent_result'
                            and isinstance(tool.get('arguments'), dict) and tool['arguments'].get('wait') is True)
                    )
                    for tool in tools
                )
                other_running = any(
                    tool.get('state') == 'running' and not (
                        tool.get('name') == 'subagent'
                        or (tool.get('name') == 'get_subagent_result'
                            and isinstance(tool.get('arguments'), dict) and tool['arguments'].get('wait') is True)
                    )
                    for tool in tools
                )
                if waiting_subagent and not other_running:
                    status['waitingSubagent'] = True
            return status
        saved = self.store.data['sessionMeta'].get(record.id, {}).get('lastTurn')
        if saved:
            return dict(saved)
        # A historical assistant's normal stop is not a desktop task receipt.
        # Keep historical failures/stops useful without marking a visit done.
        message = next((row for row in reversed(record.messages) if row.get('role') in ('user', 'assistant')), {})
        reason = message.get('stopReason') if message.get('role') == 'assistant' else None
        state = 'failed' if message.get('error') or reason == 'error' else {'aborted': 'stopped', 'length': 'stopped'}.get(reason, '')
        return {'state': state}

    def _finish_turn(self, record, failed=False, *, cancelled=None, started=None):
        prompt_started = record.prompt_started if started is None else started
        if record.action not in ('prompt', 'widget-notify', 'resume-model', 'staged-continue') or prompt_started is None:
            return
        is_cancelled = record.cancelled if cancelled is None else cancelled
        stop_state = getattr(record, 'stop_state', '')
        state = stop_state if stop_state in STOP_TERMINAL.values() else 'stopped' if is_cancelled else 'failed' if failed or record.failed else 'finished'
        status = {'state': state,
            'elapsed': max(0, time.monotonic() - prompt_started)}
        if getattr(record, 'stop_detail', ''):
            status['detail'] = record.stop_detail
        plugins = getattr(self, '_desktop_plugins', None)
        pet = getattr(plugins, '_pet', None)
        helper = getattr(pet, 'assistant', None)
        if helper: helper.completed(record, status)
        if state == 'finished' and record.action in ('prompt', 'staged-continue', 'resume-model'):
            last = record.messages[-1] if record.messages else {}
            if last.get('stopReason') not in ('aborted', 'length'):
                desktop_sound = getattr(self, '_play_desktop_completion_sound', None)
                if desktop_sound:
                    desktop_sound()
        if record.id:
            finished_at = int(time.time() * 1000)
            meta = self.store.data['sessionMeta'].setdefault(record.id, {})
            meta['lastTurn'] = status
            meta['lastRunAt'] = finished_at
            run_times = getattr(self, '_session_run_times', None)
            if isinstance(run_times, dict):
                run_times[record.id] = (record.file or '', -1, -1, finished_at)
            sessions = getattr(self, '_sessions', ())
            row = next((s for s in sessions if isinstance(s, dict) and s.get('id') == record.id), None)
            if row is not None:
                row['lastRunAt'] = finished_at
            try:
                self.store.save()
            except OSError:
                log.warning("Failed to persist turn metadata for session %s", record.id, exc_info=True)

    def _queue_transcript_index(self, record, leaf=None, canonical=False, captured=None):
        if not record.file or self._closing:
            return
        captured = list(record.messages) if captured is None else captured
        record.index_request += 1
        if record.index_running:
            record.index_pending = (leaf, canonical, captured)
            return
        record.index_running = True
        file = record.file
        request = record.index_request
        focus = record.scroll_index if not record.follow_tail else -1
        anchor = record.scroll_entry if focus >= 0 else ''
        def build():
            snapshot = self.transcripts.open(file, leaf=leaf, cancelled=lambda: self._closing, focus=focus)
            entries = snapshot.covered_ids(message.get('entryId') for message in captured)
            covered = {id(message) for message in captured
                       if message.get('customType') != 'umeko-async-compaction'
                       and (canonical or message.get('entryId') in entries)}
            from .chat_model import ChatModel
            row = ChatModel.find_entry(snapshot, (), anchor) if anchor else -1
            return {'snapshot': snapshot, 'captured': covered, 'file': file, 'request': request,
                    'anchor': anchor, 'anchor_row': row}
        self._job('transcript:' + record.key, build)

    def _write_pi(self, payload, record=None):
        self._pool.write(record or self._view, payload)

    def _restart_pi(self):
        if getattr(self, '_slash_commands', None):
            self._slash_commands.invalidate()
        record = self._view
        provider = next((row for row in self.store.data["providers"] if row["id"] == record.provider), None)
        if not record.busy and provider and any(
                row["alias"] == record.model and row.get("hidden") is True for row in provider["models"]):
            record.provider = self.store.data["selectedProvider"]
            record.model = self.store.data["selectedModel"]
        for record in self._pool.records.values():
            if not record.busy:
                record.context_usage = {}
                self._reconcile_reasoning(record)
        deferred = self._pool.invalidate()
        self._repair_model_group_selection(self._view)
        self.contextUsageChanged.emit()
        return deferred

    def _skills_widget_changed(self,record=None):
        records=(record,) if record is not None else tuple(self._pool.records.values())
        for current in records:
            if current.global_agent:continue
            if self._pool.protected(current):
                current.stale=True
            else:
                current.context_usage={}
                self._pool.retire(current)
        self.contextUsageChanged.emit()
        self.changed.emit()

    def _remote_workspace_tools_changed(self):
        self._pool.invalidate()
        if not self.store.data['desktop']['remoteWorkspaceEnabled']:
            for record in self._pool.records.values():
                self._update_pi_resources(record, record.resources)
        self._desktop_plugins.sessionChanged.emit()

    def _merge_native_sessions(self, native):
        native = [
            row for row in (native if isinstance(native, list) else ())
            if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"]
            and row["id"] not in self._session_files.deleted and row["id"] not in self._session_files.pending
        ]
        existing = {session["id"]: session for session in self._sessions if isinstance(session, dict) and session.get("id")}
        known_projects = {
            os.path.normcase(project['path'])
            for project in self.store.data.get('projects', [])
            if isinstance(project, dict) and isinstance(project.get('path'), str) and project['path']
        }
        for session in native:
            session_id = session['id']
            previous = existing.get(session_id)
            previous_workspace = previous.get('workspace') if previous is not None else None
            workspace = session.get('workspace')
            if not isinstance(workspace, str) or '\0' in workspace:
                workspace = ''
                session = {**session, 'workspace': ''}
            if self._ungrouped_import(session_id, workspace, previous_workspace):
                session = {**session, 'workspace': ''}
            elif workspace:
                key = self._project_workspace_key(workspace)
                if key and key not in known_projects:
                    self._ensure_project(workspace)
                    known_projects.add(key)
            if previous is not None:
                changed_file = (
                    session.get('file') and (
                        previous.get('file') != session.get('file')
                        or previous.get('fileModifiedAt') != session.get('fileModifiedAt')
                    )
                )
                previous.update(session)
                if changed_file:
                    invalidate = getattr(self, '_invalidate_session_run_time', None)
                    if callable(invalidate):
                        invalidate(session_id, session['file'])
            else:
                row = dict(session)
                self._sessions.append(row)
                existing[session_id] = row

    def _ungrouped_import(self, session_id, workspace, previous_workspace):
        metadata = self.store.data['sessionMeta']
        if metadata.get(session_id, {}).get('ungroupedImport'):
            return True
        if previous_workspace != '' or not workspace:
            return False
        try:
            version = uuid.UUID(session_id).version
        except ValueError:
            return False
        # Legacy JSONL imports used UUIDv4 and a blank sidebar workspace with the
        # profile workspace as their execution directory. Native Pi IDs are UUIDv7.
        if version != 4 or self._project_workspace_key(workspace) != self._project_workspace_key(str(self.store.default_workspace)):
            return False
        metadata.setdefault(session_id, {})['ungroupedImport'] = True
        return True

    def _compaction_model(self, record):
        if not record.id or record.id.startswith("pending-"):
            return record.draft_compaction_model
        selection = self.store.data["sessionMeta"].get(record.id, {}).get("compactionModel")
        if isinstance(selection, dict) and all(isinstance(selection.get(k), str) and selection[k] for k in ("provider", "alias")):
            return {"provider": selection["provider"], "alias": selection["alias"]}
        return {}

    def _record_info(self, record, info):
        new_id = info.get("id")
        if (not isinstance(new_id, str) or not new_id or new_id.strip() != new_id
                or not new_id.isprintable()):
            return
        pool = getattr(self, "_pool", None)
        live_records = tuple(pool.records.values()) if pool is not None else ()
        fork_source_id = getattr(record, "fork_source_id", "")
        old_id = record.id
        if record.action == "fork" and new_id == fork_source_id:
            return
        if new_id != old_id:
            if any(r is not record and r.id == new_id for r in live_records):
                return
            # The native index can announce this very file before its state event.
            native = os.path.normcase(info.get("file") or "")
            if any(row.get("id") == new_id and
                   (not native or os.path.normcase(row.get("file") or "") != native)
                   for row in getattr(self, "_sessions", ())):
                return
            cache = getattr(self, "_draft_cache", None)
            if cache is not None and cache.has_session(new_id):
                return
        if record.global_agent:
            record.id = new_id
            record.file = info.get("file") or record.file
            return
        # Keep the draft scope captured by the controller before the runtime
        # announces its real UUID.  The store migration below is atomic and
        # therefore also covers text entered while the pending runtime starts.
        old_draft_scope = getattr(record, 'draft_scope', None)
        # An in-process switch away from a saved file must leave its row and
        # metadata in place. Only a draft (or the same file) is promoted.
        switched = bool(old_id and old_id != new_id and record.file
                        and os.path.normcase(record.file) != os.path.normcase(info.get("file") or ""))
        if switched:
            record.file = ""
        old_owned_by_other = switched or bool(
            old_id and (
                (fork_source_id and old_id == fork_source_id)
                or any(r is not record and r.id == old_id for r in live_records)
            )
        )
        # A draft uses ``pending-<record.key>`` until Pi emits its real UUID.
        # Move all session metadata first so Database's enablement and legacy
        # data_qa home id survive that promotion.
        old_metadata = {}
        if old_id and old_id != new_id and not old_owned_by_other:
            old_metadata = self.store.data["sessionMeta"].pop(old_id, {})
        record.id = new_id
        migrate_draft = getattr(self, '_migrate_draft', None)
        if (not old_owned_by_other and old_id != new_id and new_id
                and (not old_id or old_id.startswith('pending-')) and callable(migrate_draft)):
            try:
                migrate_draft(record, old_draft_scope)
            except (OSError, RuntimeError, TypeError, ValueError):
                # The in-memory draft remains authoritative if the profile is
                # temporarily read-only.  The next draft flush retries it.
                log.warning("Could not migrate composer draft")
        metadata = self.store.data["sessionMeta"].setdefault(record.id, {})
        if old_metadata:
            metadata.update(old_metadata)
        if switched:
            record.database_enabled = metadata.get("databaseEnabled")
            record.data_qa_id = metadata.get("dataQaId", "")
            record.workbench = self._workbenches.restore(metadata)
            record.workbench_starter = metadata.get('workbenchStarter', '')
        restore_settings = old_id != new_id and any(
            key in metadata for key in ("reasoningEffort", "extensionModes", "skillModes", "blockedTools", "piCapabilities")
        )
        save_scope(record, metadata)
        if restore_settings:
            effort = record.reasoning_effort
            self._apply_session_settings(record, metadata)
            if record is self._view and effort != record.reasoning_effort:
                self.reasoningChanged.emit()
        else:
            metadata["reasoningEffort"] = record.reasoning_effort
            metadata["extensionModes"] = record.extension_modes
            metadata["skillModes"] = record.skill_modes
            metadata["blockedTools"] = record.blocked_tools
            metadata["piCapabilities"] = record.pi_capabilities
        if record.database_enabled is not None:
            metadata["databaseEnabled"] = bool(record.database_enabled)
        if getattr(record, "data_qa_id", ""):
            metadata["dataQaId"] = record.data_qa_id
        if record.external_pi:
            metadata["runtime"] = "external-pi"
        if old_metadata and ("titleFallback" in old_metadata or "titleManual" in old_metadata):
            save_store = getattr(self.store, "save", None)
            if callable(save_store):
                try:
                    save_store()
                except OSError:
                    pass
        record.file = info.get("file") or record.file
        pending_title = getattr(record, "pending_manual_title", "")
        if pending_title:
            record.title = pending_title
        else:
            record.title = info.get("title") or record.title
        workspace = info.get('workspace')
        if not record.cowork and self._ungrouped_import(record.id, workspace, record.workspace):
            record.workspace = ''
        elif workspace:
            record.workspace = workspace
        if old_id and old_id != record.id and not old_owned_by_other:
            self._sessions = [session for session in self._sessions if session["id"] != old_id]
            metadata.pop("dangerousAllowed", None)
            invalidate = getattr(self, "_invalidate_session_run_time", None)
            if callable(invalidate):
                invalidate(old_id, drop_cached=True)
        if record.draft_compaction_model:
            metadata["compactionModel"] = record.draft_compaction_model
            record.draft_compaction_model = {}
            try:
                self.store.save()
            except (OSError, RuntimeError) as exc:
                self.toast.emit("压缩模型设置保存失败：" + str(exc))
        if record.file or record.action == "prompt":
            self._index_record(record)
            if record.extension_modes or record.skill_modes or record.blocked_tools: self.store.save()
        recovery = getattr(self, "_task_recovery", None)
        if recovery is not None and record.action != "fork" and not old_owned_by_other and self._is_recoverable_record(record):
            recovery.bind_session(
                old_id,
                record.id,
                session_key=getattr(record, 'key', ''),
                session_file=record.file,
                workspace=record.workspace,
                title=record.title,
                provider=record.provider,
                model=record.model,
            )

    def _database_event(self, record, event):
        """Route each Database bridge message to the Controller-owned manager."""
        self.database.handle_event(record, event)

    def _index_record(self, record):
        if record.global_agent or getattr(record, 'cowork_builder', ''): return
        row = next((s for s in self._sessions if s["id"] == record.id), None)
        values = {"id": record.id, "file": record.file, "workspace": record.workspace, "title": record.title,
            "model": record.model, "provider": record.provider}
        if record.cowork:
            values["cowork"] = record.cowork
        if record.external_pi:
            values["runtime"] = "external-pi"
        if row is None:
            self._sessions.insert(0, values)
        else:
            row.update(values)

    def _cancel_pi_warmup(self):
        self._pi_warmup.stop()

    def _warm_active_pi(self):
        record = self._view
        if record.process or record.file:
            self._pool.discard_standby()
        if (self._closing or self._kernel_busy
                or getattr(self, '_pending_kernel_candidate', None) is not None
                or record.process
                or self._pool.protected(record) or record.global_agent
                or record.id in self._session_files.pending
                or record.id in self._session_files.deleted):
            return
        meta = self.store.data['sessionMeta'].get(record.id, {})
        if meta.get('pluginSession') or self.desktopPlugins.checkpoint_locked(record.workspace):
            return
        if not record.file:
            if record.external_pi:
                self._pool.discard_standby()
                return
            bridge = self._release / "bridge.mjs"
            try:
                if bridge.is_file():
                    self._pool.warm_blank(node_executable(), bridge, self.store.data["agent"],
                                          self.store.directory,
                                          spool_events=bridge.with_name("desktop-output.mjs").is_file())
            except (OSError, RuntimeError):
                self._pool.discard_standby()
            return
        if self._pool.retiring:
            self._pi_warmup.start()
            return
        payload = self._pi_command_payload(record, 'warm')
        record.prewarming, record.speculative = True, True
        try:
            self._start_pi(record, payload)
        except (OSError, RuntimeError):
            # The next explicit command can still take the ordinary cold path.
            self._pool.retire(record)

    def _pi_command_payload(self, record, action, plugin_policy=None, **values):
        payload = {"type": action, "model": record.model or self.store.data["selectedModel"],
                   "reasoningEffort": record.reasoning_effort, **values}
        if action == 'prompt' and not plugin_policy and getattr(record, 'approval_notices', None):
            # The selection can change again while the session is idle.
            payload['restoredApprovals'] = [
                {'vision': self._auxiliary_vision()} if notice.get('vision') else notice
                for notice in record.approval_notices]
        # The registry owns the immutable settings snapshot.  Pi receives only
        # an opaque reference so a live settings edit cannot affect this task.
        if getattr(record, "generation_context_id", ""):
            payload["generationContextId"] = record.generation_context_id
        if plugin_policy and plugin_policy.get('isolatedContext'):
            payload.update(skillsEnabled=False, agent={**self.store.data['agent'], 'instructions': ''},
                           systemPromptEnabled=False, widgetPrompts=[])
        else:
            payload.update(systemPromptEnabled=self._desktop_plugins.system_prompt_enabled(record),
                           widgetPrompts=self._desktop_plugins.prompt_sources(record))
        return payload

    def _tracks_task_recovery(self, record, action, plugin_policy):
        return (getattr(self, "_task_recovery", None) is not None
                and action in RECOVERABLE_ACTIONS and not plugin_policy
                and self._is_recoverable_record(record))

    def _pi_start_failed(self, record, error, plugin_policy):
        record.phase, record.failed = "idle", True
        self._restore_unaccepted_submission(record)
        if record.action == "fork":
            record.fork_source_id = ""
        if self._tracks_task_recovery(record, record.action, plugin_policy):
            self._task_recovery.clear_session(getattr(record, 'id', ''), session_key=getattr(record, 'key', ''))
        self._finish_turn(record, failed=True)
        record.prompt_started = None
        record.prompt_started_at = 0
        pending_prompts = getattr(record, 'pending_prompts', None)
        if pending_prompts:
            leftover_pending = list(pending_prompts)
            pending_prompts.clear()
            record.prompt_after_stop = None
            self._restore_pending_prompts(record, leftover_pending)
        else:
            record.prompt_after_stop = None
        self.toast.emit(str(error))
        if record.messages and record.messages[-1].get("role") == "assistant" and not record.messages[-1]["text"] and record.messages[-1].get("customType") != "umeko-compaction":
            record.messages[-1].update(text=str(error), error=True)
        self.chatChanged.emit()

    def _hook_context(self, record):
        workspace = record.workspace or str(self.store.default_workspace)
        sources = self.user_hooks.sources(workspace)
        terminal = bool(getattr(record, 'terminal_owned', False))
        if terminal:
            sources = [row for row in sources if row['source'] in ('user', 'workspace')]
        return {'workspace': workspace, 'executable': str(self.user_hooks.executable), 'sources': sources,
                'terminal': terminal}

    def _refresh_user_hooks(self):
        for record in self._pool.records.values():
            if record.process and getattr(record, 'hooks_available', False):
                self._pool.write(record, {'type': 'user_hooks', 'userHooks': self._hook_context(record)})

    def _needs_analysis_database(self, record, action, plugin_policy):
        database = getattr(self, '_database', None)
        return (action == 'prompt' and not plugin_policy and getattr(record, 'cowork', '')
                and database and database.needs_analysis_setup(record))

    def _await_analysis_database(self, record, payload, plugin_policy):
        """Hold the original turn until Pi can register the native database tools."""
        if not self._needs_analysis_database(record, payload.get('type'), plugin_policy):
            return False
        database = self._database
        catalog = database.manager
        record.phase, record.tool_status = 'loading', '正在准备数据库组件…'
        item = (record, payload, plugin_policy)
        self._pending_pi_starts.append(item)
        timer = QTimer(catalog)
        timer.setSingleShot(True)

        def downloading(state):
            return state['active'] == 'data-qa' or 'data-qa' in state['queued']

        def check():
            index = next((i for i, entry in enumerate(self._pending_pi_starts) if entry is item), None)
            if index is None:
                timer.deleteLater()  # stopped or deleted while the shared download continued
                return
            state = catalog.downloads
            # An explicit opt-out releases this turn immediately. _start_pi reads
            # the live switch again, leaving the shared download alone for other chats.
            if record.database_enabled is False or (database.installed and database.enabled_for(record)):
                timer.deleteLater()
                self._pending_pi_starts.pop(index)
                self._resume_pi_start(*item)
                return
            if downloading(state) and database.needs_analysis_setup(record):
                # The transfer owns its retries and timeouts. A queued download may
                # be waiting for other models and should not expire independently.
                timer.start(500)
                return
            timer.deleteLater()
            # Restore the unsent text and attachments. Never silently run a file-only turn.
            self._stop(record)
            if set(state['paused']).intersection(DATABASE_SELECTORS):
                self.toast.emit('数据库组件下载已暂停，请在右侧继续下载后再发送。')
            else:
                reason = state['failed'].get('data-qa') or getattr(catalog, 'error', '')
                self.toast.emit(reason or '数据库组件尚未就绪，请检查右侧的安装状态后再发送。')

        state = catalog.downloads
        if not downloading(state) and not set(state['paused']).intersection(DATABASE_SELECTORS):
            catalog.perform('download', 'data-qa')
        # Let the optimistic prompt finish staging before a synchronous error can restore it.
        timer.timeout.connect(check)
        timer.start(0)
        return True

    def _await_initial_catalog(self, record, payload, plugin_policy):
        """Pi fixes its available tools at init. Let the first scan publish CUA first."""
        catalog = self.localCapabilities
        if (getattr(catalog, 'platform', None) != '' or not catalog.busy
                or getattr(self, '_catalog_wait_finished', False)
                or not self.store.data['desktop'].get('computerUseEnabled', True)
                or (getattr(record, "terminal_owned", False) and not record.acp_session)
                or plugin_policy):
            return False
        if payload.get('type') == 'warm':
            # A speculative worker would permanently omit the tool for this chat.
            record.prewarming = record.speculative = False
            return True

        record.phase = 'loading'
        record.tool_status = '正在检查本地能力…'
        item = (record, payload, plugin_policy)
        self._pending_pi_starts.append(item)
        timer = QTimer(catalog)
        timer.setSingleShot(True)

        def resume():
            if timer.isActive() and not catalog.platform and catalog.busy:
                return
            if not catalog.platform:
                # A broken scanner must not keep delaying unrelated conversations.
                self._catalog_wait_finished = True
            catalog.changed.disconnect(resume)
            timer.stop()
            timer.deleteLater()
            for index, pending in enumerate(self._pending_pi_starts):
                if pending is item:
                    self._pending_pi_starts.pop(index)
                    self._resume_pi_start(*item)
                    break

        catalog.changed.connect(resume)
        timer.timeout.connect(resume)
        timer.start(3000)
        return True

    def _start_pi(self, record, payload, plugin_policy=None):
        record.hooks_available = False
        # A quick return may send a command while the previous worker is
        # flushing the same native session. Reuse the cancellable startup queue.
        retiring = getattr(record, 'retiring_process', None)
        if retiring is not None and retiring.state() != QProcess.NotRunning:
            item = (record, payload, plugin_policy)
            self._pending_pi_starts.append(item)
            record.phase = 'loading'

            def resume():
                for index, pending in enumerate(self._pending_pi_starts):
                    if pending is item:
                        self._pending_pi_starts.pop(index)
                        self._resume_pi_start(*item)
                        break

            retiring.finished.connect(resume)
            return
        if record.external_pi:
            ext_bridge = self.root / "runtime/external-pi-bridge.mjs"
            if not ext_bridge.is_file():
                ext_bridge = self._release / "external-pi-bridge.mjs"
            if not ext_bridge.is_file():
                raise RuntimeError("外部 Pi 桥接脚本缺失")
            desktop = self.store.data.get("desktop", {})
            custom_path = desktop.get("externalPiPath", "")
            status = getattr(self, "_external_pi_status", None) or {}
            if not status.get("installed") or status.get("customPath", "") != custom_path:
                from .external_pi import detect_external_pi
                status = detect_external_pi(custom_path)
                self._external_pi_status = {**status, "checking": False}
                if hasattr(self, "externalPiChanged"):
                    self.externalPiChanged.emit()
            if not status.get("installed") or not status.get("path"):
                raise RuntimeError(status.get("error") or "未检测到本机外部 Pi，请先安装或在「设置 → 本地能力与环境」中配置路径")
            default_cwd = self.store.default_workspace
            default_cwd.mkdir(exist_ok=True)
            agent = self.store.data["agent"]
            payload.update(
                externalPiPath=status["path"],
                externalPiVersion=status.get("version", ""),
                externalProvider=payload.get("externalProvider") or record.provider,
                externalModel=payload.get("externalModel") or record.model,
                workspace=record.workspace or str(default_cwd),
                defaultCwd=str(default_cwd),
                sessionDir=str(self.store.directory / "pi/sessions"),
                sessionFile=record.file,
                permissionMode=agent.get("toolPermissionMode", "auto"),
                language=self.language,
                dataDir=str(self.store.directory),
            )
            if record.initial_title and not record.file:
                payload["initialSessionTitle"] = record.initial_title
            self._pool.start(record, node_executable(), ext_bridge, payload,
                             spool_events=ext_bridge.with_name("desktop-output.mjs").is_file())
            return
        if getattr(self, "_pending_kernel_candidate", None) is not None:
            if payload.get("type") == "warm":
                record.prewarming, record.speculative = False, False
                return
            self._begin_startup_kernel_verification()
            record.phase = "loading"
            record.tool_status = "正在验证 Pi 内核…"
            pending = getattr(self, "_pending_pi_starts", None)
            if pending is None:
                self._pending_pi_starts = pending = []
            pending[:] = [item for item in pending if item[0] is not record]
            pending.append((record, payload, plugin_policy))
            return
        ensure_lc = getattr(getattr(self, 'localCapabilities', None), 'ensureRefreshed', None)
        if callable(ensure_lc):
            ensure_lc()
            if self._await_initial_catalog(record, payload, plugin_policy):
                return
        if self._await_analysis_database(record, payload, plugin_policy):
            return
        bridge = self._release / "bridge.mjs"
        if not bridge.is_file():
            raise RuntimeError("Pi 内核未安装")
        default_cwd = self.store.default_workspace
        default_cwd.mkdir(exist_ok=True)
        agent = self.store.data["agent"]
        sandbox = getattr(self, 'windowsSandbox', None)
        from .generation import generation_config, multimodal_tools_config
        from .remote_environments import network_config
        from .compaction_policy import routes
        action = payload["type"]
        remote_engine_paths = getattr(self.localCapabilities, 'remote_engine_paths', None)
        payload.update(gateway=f"http://127.0.0.1:{self.private_server.port}/", token=self.private_token,
            compactionModel=None if plugin_policy or record.global_agent else self._compaction_model(record) or None,
            workspace=record.workspace, defaultCwd=str(default_cwd),
            agentDir=agent.get("agentDir") or str(Path.home() / ".pi/agent"),
            sessionDir=str(self.store.directory / "pi/sessions"), sessionFile=record.file,
            piCapabilities=from_legacy(record.pi_capabilities,record.blocked_tools), sessionExtensions={path: mode == "session" for path, mode in record.extension_modes.items()},
            sessionSkills=record.skill_modes,
            skillsEnabled=self._desktop_plugins.skills_enabled(record),
            blockedTools=record.blocked_tools,
            docsDir=str(self.store.directory / "agent-docs"),
            boundWidgetTools=self._desktop_plugins.widget_tools.runtime_tools(record),
            legacyHistory=record.history if not record.file else [], models=routes(self.gateway.models(include_hidden=True), self.store.data.get("providers", [])), agent=agent,
            auxiliaryVision=self._auxiliary_vision(),
            permissionMode=agent.get("toolPermissionMode", "auto"), language=self.language,
            windowsSandbox=sandbox.policy() if sandbox is not None else {"enabled": False},
            dangerousAllowed=action not in ("warm", "fork", "navigate", "new") and self._dangerous_allowed(record),
            dataDir=str(self.store.directory),
            systemPromptStateDir=str(self.store.directory / 'system-prompts'),
            generation=generation_config(self.store.data),
            multimodalTools=multimodal_tools_config(self.store.data),
            remoteNetwork=network_config(self.store),
            remoteWorkspaceEnabled=self.store.data['desktop']['remoteWorkspaceEnabled'],
            remoteExecAssets=remote_engine_paths() if callable(remote_engine_paths) else {},
            documentReader=[sys.executable, *([] if getattr(sys, 'frozen', False) else [str(self.root / 'main.py')]),
                            '--umeko-study-pdf'],
            computerUseEnabled=self.store.data['desktop'].get('computerUseEnabled', True),
            computerUseEntry=self.localCapabilities.paths('umeko-cua').get('entry', ''),
            localCapabilitiesRoot=getattr(self.localCapabilities, 'root', ''),
            mcpEnv={} if getattr(record, 'workbench', None) or (plugin_policy and plugin_policy.get('isolatedContext'))
            else self._mcp_environment(record.workspace),
            browserUseSession=self.store.data.get('sessionMeta', {}).get(record.id, {}).get('browserUseSession', ''),
            webview={**webview_configuration(self.store.data.get('desktop')),
                     'managedInstalled': bool(self.localCapabilities.paths('html-webview'))},
            loopReview=True)
        if database := getattr(self, '_database', None):
            payload.update(databaseEnabled=database.enabled_for(record),
                           databaseInstalled=database.installed,
                           databasePrivateRoot=str(database.private_root),
                           databaseSupportsMultisourceAsk=bool(getattr(database, 'supportsMultisourceAsk', False)))
        if self.store.data['ui'].get('visionSetupDeclined'):
            payload['auxiliaryVision']['setupDeclined'] = True
        if self._cowork.image_paths_only(record):
            visible_models = {(row['providerID'], row['id']) for row in self.gateway.models() if 'image' in row['input']}
            payload['auxiliaryVision']['ocrFallback'] = {
                'targets': [row for row in self.auxiliaryVisionModels
                            if (row['providerId'], row['model']) in visible_models],
            }
        remote_workspace = None if plugin_policy and plugin_policy.get('isolatedContext') else self._remote_project_for_workspace(record.workspace)
        if remote_workspace:
            Path(record.workspace).mkdir(parents=True, exist_ok=True)
            payload['remoteWorkspace'] = remote_workspace
        if ('--remote-environments-smoke' in sys.argv or '--remote-workdir-smoke' in sys.argv) and os.environ.get('QT_QPA_PLATFORM') == 'offscreen':
            ssh_command = os.environ.get('UMEKO_TEST_SSH_COMMAND')
            if ssh_command:
                payload['remoteTestSshCommand'] = json.loads(ssh_command)
        if getattr(record, 'im_channel', ''):
            payload['imChannel'] = True
        if record.provider == GROUP_PROVIDER or record.global_agent:
            group = self.gateway.model_group_descriptor()
            if group is None and record.provider == GROUP_PROVIDER:
                raise RuntimeError("模型组没有可用模型")
            if group is not None:
                payload["models"].append(group)
        if plugin_policy:
            if plugin_policy.get('isolatedContext'):
                payload.update(skillsEnabled=False, agent={**agent, 'instructions': ''},
                               systemPromptEnabled=False, widgetPrompts=[])
            payload.update(pluginSessionPolicy=plugin_policy,
                permissionMode=plugin_policy['mode'], dangerousAllowed=False,
                models=[model for model in payload['models'] if model['id'] == plugin_policy['model']])
        if record.global_agent:
            service=self._desktop_plugins.global_agents
            directory = service.root / "sessions" / record.global_agent
            if record.im_channel:
                directory = Path(record.workspace).parent / "sessions"
                payload["docsDir"] = str(directory.parent / "agent-docs")
            elif record.agent_task_id:
                directory = directory / record.agent_task_id
                # The bridge generates its handbook at startup. Concurrent
                # members on Windows must not replace the same output files.
                payload["docsDir"] = str(directory / "agent-docs")
            payload.update(globalCoordinator=True, mcpEnv={}, agentDir=str(service.root/"agent"), sessionDir=str(directory),
                **service.skill_config(record),
                petAssistantBinding=service.m._pet.assistant.binding_for(record),
                petSoulEnabled=bool(service.m._pet.assistant.soul_enabled and service.m._pet.assistant.owns(record)),
                reminderBinding=service.m.reminders.binding_for(record),
                agent={**agent,"safeMode":True,"instructions":service.prompt(record)})
        if getattr(record, 'workbench', None):
            self._workbenches.configure(record, payload, agent)
        elif record.cowork:
            payload.update(self._cowork.runtime_config(record, agent))
            if self._cowork.image_paths_only(record):
                payload['auxiliaryVision']['ocrFallback']['allowed'] = 'analyze_image' in payload['cowork']['allowedTools']
                payload['auxiliaryVision']['ocrFallback']['engines'] = [
                    selector for selector in ('quick-ocr', 'complex-ocr')
                    if 'ocr_image' in payload['cowork']['allowedTools'] and self._cowork.allows_ocr_assets(record, selector)]
        elif not (record.global_agent or getattr(record, "terminal_owned", False) or plugin_policy or agent.get('safeMode')):
            payload['webToolScope'] = self._cowork.webNetwork.coding_scope
            if getattr(record, 'workbench_starter', '') == 'office':
                payload['officeWorkbench'] = True
        if record.initial_title and not record.file:
            payload['initialSessionTitle'] = record.initial_title
        if getattr(record, "terminal_owned", False):
            # ACP must start from the selected desktop session to register browser_use.
            # The desktop still owns consent and every write confirmation.
            payload.update(acpBrowserVisible=bool(record.acp_session and record is self._view))
            payload.update(terminalOwned=True, acpSession=record.acp_session, mcpEnv={},
                           initialSessionId=record.id if not record.id.startswith("pending-") else "")
        if getattr(self, '_session_group', None):
            payload.update(self._session_group.runtime_config(record))
        if (hasattr(self, 'user_hooks') and not (remote_workspace or plugin_policy or record.global_agent
                or (getattr(record, 'terminal_owned', False) and not getattr(record, 'terminal_hooks', False))
                or record.task_attempt or record.prepared_task
                or payload.get('imChannel') or 'sessionGroup' in payload)):
            record.hooks_available = True
            payload['userHooks'] = self._hook_context(record)
        self._pool.start(record, node_executable(), bridge, payload,
                         spool_events=bridge.with_name("desktop-output.mjs").is_file())

    def _write_first_warm_command(self, record, payload):
        action = payload['type']
        self._pool.write(record, {"type": "dangerous_approval", "allowed":
            action not in ("fork", "navigate", "new") and self._dangerous_allowed(record)})
        self._pool.write(record, payload)

    def _command_pi(self, action, record=None, *, _auto_resume=False, **values):
        record = record or self._view
        if getattr(record, "history_only", False):
            return False
        if record.id in self._session_files.pending:
            self.toast.emit('会话数据正在删除，请稍后再试')
            return False
        if not record.global_agent:
            self._repair_model_group_selection(record)
        from .plugin_sessions import apply_session_policy
        if is_stopping(record):
            return False
        try:
            plugin_policy = apply_session_policy(self, record)
        except (OSError, ValueError) as error:
            self.toast.emit(str(error))
            return False
        plugins = getattr(self, 'desktopPlugins', None)
        locked = getattr(plugins, 'checkpoint_locked', None)
        if callable(locked) and locked(record.workspace):
            return False
        if record.busy or (record.approval and not record.approval.get("subagent")) or self._kernel_busy:
            return False
        if record.process and record.process.state() == QProcess.NotRunning:
            self._pool.retire(record)
        if record.process and self._needs_analysis_database(record, action, plugin_policy):
            # A speculative or inspected worker was initialized without the engine.
            record.stale = True
        if ((record.stale and not (record.ready and (record.background_jobs_active or record.subagents_active))) or
                (record.process and not (record.ready or record.prewarming))):
            if record.subagents_active and not (record.cancelled and not record.ready):
                return False
            self._pool.retire(record)
        self._reconcile_reasoning(record)
        passive = action == 'widget-notify' and values.get('notification', {}).get('wake') is False
        record.action = 'widget-record' if passive else action
        record.failed, record.cancelled = False, False
        record.preparing_tools = []
        if getattr(record, 'active_tool_ids', None):
            record.active_tool_ids.clear()
        if not passive and getattr(record, 'recovery_pending_queue', None):
            record.recovery_pending_queue.clear()
        if not passive and getattr(record, 'resume_inflight_queue', None):
            record.resume_inflight_queue.clear()
        if not passive:
            record.stop_token = record.stop_state = record.stop_detail = ''
            record.stop_requested_at = 0.0
        if action != "prompt":
            record.optimistic_composer_prompt = False
        record.pet_activity = 'thinking'
        record.prompt_started = time.monotonic() if record.action in ('prompt', 'widget-notify', 'resume-model', 'staged-continue') else None
        record.prompt_started_at = int(time.time() * 1000) if record.prompt_started is not None else 0
        _set_command_phase(record, loading=not record.ready)
        if getattr(self, '_reasoning_discovery', None):
            self._reasoning_discovery.update_activity()
        contexts = getattr(getattr(self, "gateway", None), "generation_contexts", None)
        if contexts is not None:
            # A command starts only after the previous turn has become idle.
            # Keep a fresh opaque id for every command, including commands
            # sent to an already-running Pi process.
            record.generation_context_id = contexts.create(
                record.key, self.store.data.get("multimodal") or {}
            )
        try:
            payload = self._pi_command_payload(record, action, plugin_policy=plugin_policy, **values)
            if passive:
                # A cold worker may be supplied by the warm pool. It still owes us done.
                payload['standaloneNotification'] = True
            if plugin_policy:
                payload.pop("quoteMem", None)
            if self._tracks_task_recovery(record, action, plugin_policy):
                queued_snapshot = self._recovery_queued_snapshot(record)
                record._recovery_tool_running = False
                record._recovery_queued_cache = queued_snapshot
                self._task_recovery.record_turn_started(
                    record.id,
                    session_key=getattr(record, 'key', ''),
                    session_file=record.file,
                    workspace=record.workspace,
                    provider=record.provider,
                    model=record.model,
                    title=record.title,
                    user_prompt='' if _auto_resume else str(values.get('text') or ''),
                    queued_inputs=queued_snapshot,
                    awaiting_approval=bool(record.approval),
                    tool_running=False,
                    preserve_prompt=_auto_resume,
                )
            if record.process and not record.external_pi:
                from .generation import generation_config, multimodal_tools_config
                payload.update(generation=generation_config(self.store.data),
                               multimodalTools=multimodal_tools_config(self.store.data))
            if record.process:
                if record.prewarming:
                    record.warm_command = payload
                    record.speculative = False
                elif record.speculative:
                    record.speculative = False
                    self._write_first_warm_command(record, payload)
                else:
                    self._pool.write(record, payload)
                self._pool.touch(record, dirty=False)
            else:
                self._start_pi(record, payload, plugin_policy)
            if payload.get('restoredApprovals'):
                record.approval_notices.clear()
        except (RuntimeError, OSError) as error:
            if contexts is not None:
                contexts.release(record.generation_context_id)
                record.generation_context_id = ""
            self._pi_start_failed(record, error, plugin_policy)
            return False
        self.chatChanged.emit()
        self.piCommandStarted.emit(record, action)
        return True

    def _stage_database_documents(self, record, text, steering, documents):
        database = self.database
        if record.busy or record.stop_token:
            self.toast.emit('请等待当前回答完成后，再发送包含参考文档的消息。')
            return False
        if not database.enabled_for(record):
            self.toast.emit(database.unavailableReason or '当前对话已关闭数据库，打开上方开关即可继续查数。')
            return False
        key = database._key(record, True)
        # Capture the destination on the GUI thread, including the case where
        # this is the very first message and the workspace has no session ID.
        workdir, workspace = database._knowledge_workspace(record)
        original_workspace = record.workspace
        snapshot = [dict(item) for item in record.attachments]
        batch = [dict(item) for item in documents]
        draft = record.draft
        generation = getattr(self, '_composer_generation', 0)
        record._database_upload_lock = True
        self.attachmentsChanged.emit()

        def done(uploaded, error):
            record._database_upload_lock = False
            if record is self._view:
                self.attachmentsChanged.emit()
            if error:
                self.toast.emit(str(error))
                return
            # A successful upload alone is not consent to send a different
            # draft or leave library entries behind after a cancelled turn.
            if (record is self._view and getattr(self, '_composer_generation', 0) == generation
                    and record.draft == draft and record.attachments == snapshot
                    and record.workspace == original_workspace and database._key(record) == key
                    and not record.busy and not record.stop_token and database.enabled_for(record)):
                fields, _ = self._database_send_fields(record, text, snapshot)
                if self._send(text, steering, _database_fields=fields, _database_documents_ready=True):
                    if any(item['databaseUsage'] == 'turn_ref' for item in batch):
                        record.database_turn_daemon = database.daemon
                    for item, (doc_id, _) in zip(batch, uploaded):
                        if item['databaseUsage'] == 'library':
                            database.remember_source('session', key, 'document', doc_id, item['path'])
                    database.refresh_session_sources(record)
                    return
            database._submit(lambda: database.rollback_documents(key, uploaded),
                             lambda *_: database.refresh_session_sources(record))

        database._submit(lambda: database.upload_documents_for_turn(
            key, batch, workdir=workdir, workspace=workspace), done)
        return True

    @staticmethod
    def _pending_prompt_to_legacy(entry):
        fields = entry.get('database_fields')
        if isinstance(fields, dict) and (
                fields.get('databaseOrdinaryFiles') or fields.get('databaseIndexedDocuments')
                or fields.get('databaseDocumentUsages') or fields.get('databaseTargetSource')):
            return (entry['text'], bool(entry.get('steering')), dict(fields))
        return (entry['text'], bool(entry.get('steering')))

    @classmethod
    def _sync_legacy_prompt_after_stop(cls, record):
        pending = getattr(record, 'pending_prompts', None)
        if getattr(record, 'stop_token', '') and pending:
            record.prompt_after_stop = cls._pending_prompt_to_legacy(pending[0])
        elif not pending:
            record.prompt_after_stop = None

    def _restore_pending_prompts(self, record, items):
        if not items:
            return
        legacy_items = []
        drafts = [record.draft] if record.draft else []
        for entry in items:
            saved_attachments = entry.get('attachments') or []
            if not saved_attachments and entry.get('database_fields') and entry.get('displayText') and entry.get('displayText') != entry.get('text', ''):
                legacy_items.append({'text': entry['displayText'], **entry['database_fields']})
                continue
            raw_text = entry.get('text', '')
            paths = {item.get('path') for item in record.attachments}
            additions = []
            for item in saved_attachments:
                path = item.get('path')
                if path and path in paths:
                    continue
                paths.add(path)
                restored = dict(item)
                restored.setdefault('id', uuid.uuid4().hex)
                additions.append(restored)
            combined = "\n\n".join([*drafts, raw_text]) if raw_text else "\n\n".join(drafts)
            merged = fits_draft(combined, record.attachments + additions)
            cache = getattr(self, '_draft_cache', None)
            if merged and cache is not None and record.draft_loaded and not record.draft_deleted and not record.cowork:
                scope = self._draft_scope(record)
                cache.flush()
                revision = cache.update(scope, text=combined, attachments=record.attachments + additions,
                                        immediate=True)
                cache.flush(wait=True)
                merged = bool(revision) and not cache.pending(scope)
            if not merged:
                cache = self._draft_cache
                recovered = True
                group = RECOVERY_PREFIX + uuid.uuid4().hex
                for index, part in enumerate(recovery_chunks(raw_text)):
                    scope = ScopeKey.for_workspace(self, record.workspace, f'{group}-{index}',
                                                   'external_pi' if record.external_pi else 'builtin')
                    files = saved_attachments if index == 0 else []
                    revision = cache.update(scope, text=part, attachments=files, recovery_save=True)
                    cache.flush(wait=True)
                    saved = cache.get(scope)
                    if (not revision or cache.pending(scope) or saved.get('text') != part
                            or len(saved.get('attachments', ())) != len(files)):
                        recovered = False
                if recovered:
                    self.toast.emit('草稿超限，未发送的消息和附件已另存到工作区草稿')
                else:
                    self.toast.emit('未能保存工作区草稿，请在退出前复制未发送的内容')
                continue
            if raw_text:
                drafts.append(raw_text)
            record.attachments.extend(additions)
        record.draft = "\n\n".join(drafts)
        if legacy_items:
            self._restore_queued(record, legacy_items)
        elif record is self._view:
            self.attachmentsChanged.emit()
            self.editorText.emit(record.draft)
        self._restore_composer_after_failed_send(record)

    def _flush_pending_prompts(self, record, *, allow_steering=True):
        pending = getattr(record, 'pending_prompts', None)
        if not pending or record.phase != 'running' or not record.ready or getattr(record, 'stop_token', '') or record.cancelled:
            return
        items = list(pending)
        pending.clear()
        record.prompt_after_stop = None
        failed = []
        steered_once = False
        for entry in items:
            use_steering = bool(allow_steering and not steered_once and entry.get('steering'))
            if use_steering:
                steered_once = True
            ok = self._send(
                entry['text'],
                steering=use_steering,
                native_steer=bool(entry.get('native_steer')),
                use_composer=False,
                _database_fields=entry.get('database_fields'),
                _database_documents_ready=True,
                _attachments=entry.get('attachments') or [],
                _target_record=record,
                _desktop_composer=bool(entry.get('desktop_composer')),
            )
            if not ok:
                failed.append(entry)
        if failed:
            self._restore_pending_prompts(record, failed)
        if record is self._view:
            self.chatChanged.emit()

    def _schedule_pending_prompts(self, record):
        if self._closing or not getattr(record, 'pending_prompts', None):
            return
        def dispatch():
            pending = getattr(record, 'pending_prompts', None)
            if self._closing or record.busy or getattr(record, 'stop_token', '') or not pending:
                return
            if record is not self._view and self._pool.records.get(getattr(record, 'key', None)) is not record:
                return
            entry = pending.pop(0)
            # Any remaining queued prompts must follow behind the freshly
            # dispatched first prompt instead of immediately aborting it.
            for later in pending:
                later['steering'] = False
                if not later.get('native_steer'):
                    later['mode'] = 'followUp'
            self._sync_legacy_prompt_after_stop(record)
            ok = self._send(
                entry['text'],
                steering=bool(entry.get('steering')),
                native_steer=bool(entry.get('native_steer')),
                use_composer=False,
                _database_fields=entry.get('database_fields'),
                _database_documents_ready=True,
                _attachments=entry.get('attachments') or [],
                _target_record=record,
                _desktop_composer=bool(entry.get('desktop_composer')),
            )
            if not ok:
                remaining = [entry, *pending]
                pending.clear()
                record.prompt_after_stop = None
                self._restore_pending_prompts(record, remaining)
                if record is self._view:
                    self.chatChanged.emit()
                return
            if pending and record.phase == 'running' and record.ready and not getattr(record, 'stop_token', ''):
                self._flush_pending_prompts(record, allow_steering=False)
            elif record is self._view:
                self.chatChanged.emit()
        QTimer.singleShot(0, self, dispatch)

    def _consume_composer_snapshot(self, record, submitted_text, submitted_attachments):
        """Consume only the composer revision that this send submitted."""
        if record is None:
            return False
        current_text = str(getattr(record, 'draft', '') or '')
        current_items = list(getattr(record, 'attachments', ()) or ())

        def identity(items):
            return [(str(item.get('id', '')),
                     str(item.get('path', item.get('url', ''))))
                    for item in items if isinstance(item, dict)]

        if identity(current_items) != identity(submitted_attachments):
            return False
        # Some internal callers provide the prompt text separately from the
        # editor text.  Their attachment turn is still consumed, while an
        # unrelated editor draft remains available to the user.
        if current_text.strip() == str(submitted_text or '').strip():
            record.draft = ''
        record._queued_edit = None
        record.attachments = []
        from .remote_attachments import cancel_removed
        cancel_removed(self)
        if record is getattr(self, '_view', None):
            self.attachmentsChanged.emit()
            self.editorText.emit(record.draft)
        save_draft = getattr(self, '_save_draft', None)
        if callable(save_draft):
            try:
                save_draft(record)
                cache = getattr(self, '_draft_cache', None)
                if cache is not None:
                    cache.flush()
            except (OSError, RuntimeError, TypeError, ValueError):
                log.warning("Could not persist consumed composer draft")
        return True

    def _restore_unaccepted_submission(self, record):
        pending = getattr(record, '_composer_submission', None)
        if not pending:
            return False
        record._composer_submission = None
        if record.draft_deleted or pending.scope != self._draft_scope(record):
            return False
        self._restore_pending_prompts(record, [{'text': pending.text, 'attachments': pending.attachments}])
        return True

    def _restore_composer_after_failed_send(self, record):
        save_draft = getattr(self, '_save_draft', None)
        if callable(save_draft):
            try:
                save_draft(record)
                cache = getattr(self, '_draft_cache', None)
                if cache is not None:
                    cache.flush()
            except (OSError, RuntimeError, TypeError, ValueError):
                log.warning("Could not persist rejected composer draft")

    def _send(self, text, steering=False, *, terminal_record=None, acp=False, workflow_record=None, hold=False, use_composer=True, native_steer=False, _database_fields=None, _database_documents_ready=False, _auto_resume=False, _message_id=None, _attachments=None, _target_record=None, _desktop_composer=False):
        targeted = terminal_record or workflow_record
        record = targeted or _target_record or self._view
        if targeted is None and _target_record is None and self._cowork.active and not self._cowork.activeRole:
            return False
        text = text.strip()
        use_composer = use_composer and targeted is None and _target_record is None
        if use_composer and is_batch_prompt(text):
            if record.busy or not any(row["id"] == "batch" for row in self.slashCommands.entries):
                self.toast.emit("请在空闲的本地项目会话中使用 /batch。 / Use /batch in an idle local project chat.")
                self._restore_composer_after_failed_send(record)
                return False
        attachments = list(_attachments) if _attachments is not None else (record.attachments if use_composer else [])
        submitted_text = text if use_composer else ''
        queued_edit = getattr(record, '_queued_edit', None) if use_composer else None
        consumed_text = submitted_text
        if (queued_edit and queued_edit.scope == self._draft_scope(record)
                and queued_edit.text == record.draft
                and queued_edit.revision == self._draft_cache.get(queued_edit.scope).get('revision')):
            consumed_text = queued_edit.text
        submitted_attachments = [dict(item) for item in attachments if isinstance(item, dict)] if use_composer else []
        # A local reference restored into a remote workspace needs a fresh
        # upload after restart.  Stage it before prompt construction and keep
        # the draft intact while the worker is in flight.
        if use_composer and any(restored_reference_unavailable(self, record, item) for item in submitted_attachments):
            self.toast.emit(unavailable_attachment_message(submitted_attachments))
            return False
        if use_composer and getattr(record, 'workspace', ''):
            try:
                remote = self._remote_project_for_workspace(record.workspace)
            except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
                remote = None
            if remote and any(isinstance(item, dict) and item.get('localFile') for item in attachments):
                remote_service = remote_attachment_service(self)
                remote_service.restore(record, lambda: record.attachments,
                                       lambda: self._attachment_upload_changed(record))
                if len(record.attachments) != len(submitted_attachments):
                    return False
                if remote_attachments_uploading(record.attachments):
                    self._last_send_error = "附件正在上传到服务器，上传完成后再发送"
                    self.toast.emit(self._last_send_error)
                    self._restore_composer_after_failed_send(record)
                    return False
                attachments = list(record.attachments)
                submitted_attachments = [dict(item) for item in attachments if isinstance(item, dict)]
        if use_composer and getattr(record, '_database_upload_lock', False) and not _database_documents_ready:
            self._restore_composer_after_failed_send(record)
            return False
        for item in attachments:
            if isinstance(item, dict) and item.get('databaseUsage') == 'existing':
                if not self.database.enabled_for(record) or not self.database.existing_document(item['path']):
                    self._last_send_error = "资料库中的文档已变更或不可用，请重新选择附件用途。"
                    self.toast.emit(self._last_send_error)
                    self._restore_composer_after_failed_send(record)
                    return False
        pending_documents = [item for item in attachments
                             if isinstance(item, dict)
                             and item.get('databaseUsage') in ('turn_ref', 'library')
                             and Path(item.get('path', '')).suffix.lower() in DOCUMENT_SUFFIXES]
        table_files = [item for item in attachments
                       if isinstance(item, dict)
                       and item.get('databaseUsage', 'database') == 'database'
                       and Path(item.get('path', '')).suffix.lower() in TABLE_SUFFIXES]
        if table_files:
            if self.database.enabled_for(record) or self._needs_analysis_database(record, 'prompt', None):
                _, errors = check_tables(self.database, record, table_files)
                if errors:
                    self._last_send_error = errors[0]
                    self.toast.emit(self._last_send_error)
                    self._restore_composer_after_failed_send(record)
                    return False
            else:
                # The switch can change after staging. Mark this turn, without rewriting the
                # user's draft if the send is rejected or the engine is re-enabled.
                paths = {item['path'] for item in table_files}
                attachments = [dict(item, databaseUsage='ordinary')
                               if isinstance(item, dict) and item.get('path') in paths else item
                               for item in attachments]
        self._last_send_error = ""
        if getattr(record, "history_only", False):
            self._last_send_error = "这段历史仅供查看。请新建会话继续聊天。"
            self.toast.emit(self._last_send_error)
            self._restore_composer_after_failed_send(record)
            return False
        if self._kernel_busy:
            self._last_send_error = "Pi 内核检查或更新正在进行；完成后即可再次发送消息。"
            self.toast.emit(self._last_send_error)
            self.changed.emit()
            self._restore_composer_after_failed_send(record)
            return False
        if not text and not attachments:
            self._restore_composer_after_failed_send(record)
            return False
        if any(item.get("uploading") for item in attachments):
            self._last_send_error = "附件正在上传到服务器，上传完成后再发送"
            self.toast.emit(self._last_send_error)
            self._restore_composer_after_failed_send(record)
            return False
        if not remote_dispatch_ready(self, record, attachments):
            self._last_send_error = unavailable_attachment_message(attachments)
            self.toast.emit(self._last_send_error)
            return False
        # The welcome composer can start the first chat without opening the picker.
        workspace = record.workspace
        if (sys.platform in ('win32', 'darwin') and use_composer and not self._cowork.active
                and not workspace and not record.id and not record.file and not record.busy
                and not self._sessions and not self.store.data['projects'] and not self.store.data['removedProjects']):
            workspace = self.defaultWorkspace()
            if not workspace:
                self._last_send_error = ("The default workspace is unavailable. Please choose a folder."
                                         if self.language == 'en' else "默认工作目录不可用，请选择工作目录后重试。")
                self.toast.emit(self._last_send_error)
                self._restore_composer_after_failed_send(record)
                return False
        locked = getattr(self.desktopPlugins, 'checkpoint_locked', None)
        if callable(locked) and locked(workspace):
            self._last_send_error = "该工作目录正在恢复代码检查点，完成后即可发送消息。"
            self.toast.emit(self._last_send_error)
            self.changed.emit()
            self._restore_composer_after_failed_send(record)
            return False
        # Stage reference documents only after every synchronous send guard has
        # passed. A rejected mixed attachment turn must not mutate the library.
        if pending_documents and not _database_documents_ready:
            return self._stage_database_documents(record, text, steering, pending_documents)
        if workspace != record.workspace:
            # Keep this draft's attachments and model selection when binding its first project.
            self._project_drafts.pop(record.workspace, None)
            record.workspace = workspace
            self._project_drafts[workspace] = record
            if record.process:
                record.stale = True
            self._activate(record)
        if record.busy and (record.phase != "running" or is_stopping(record)):
            if terminal_record is not None:
                return False
            if use_composer:
                pending_fields, had_starter_target = self._database_send_fields(record, text, attachments)
            elif _database_fields is not None:
                pending_fields = dict(_database_fields)
                had_starter_target = bool(pending_fields.get('databaseTargetSource'))
            else:
                pending_fields, had_starter_target = {'databaseOrdinaryFiles': []}, False
            has_db_fields = bool(
                pending_fields.get('databaseOrdinaryFiles')
                or pending_fields.get('databaseIndexedDocuments')
                or pending_fields.get('databaseDocumentUsages')
                or pending_fields.get('databaseTargetSource')
            )
            saved_attachments = [dict(item) for item in attachments]
            display_text = attachment_prompt(text, saved_attachments) if saved_attachments else text
            entry = {
                'id': 'pending:' + (_message_id or uuid.uuid4().hex),
                'text': text,
                'displayText': display_text,
                'attachments': saved_attachments,
                'steering': bool(steering),
                'native_steer': bool(native_steer),
                'mode': 'steering' if (steering or native_steer) else 'followUp',
                'deferred': True,
                'desktop_composer': bool((use_composer or _desktop_composer) and not _auto_resume and not record.task_attempt),
                'database_fields': dict(pending_fields) if has_db_fields else None,
            }
            _record_list(record, 'pending_prompts').append(entry)
            if getattr(record, 'stop_token', '') and record.prompt_after_stop is None:
                record.prompt_after_stop = self._pending_prompt_to_legacy(entry)
            self._consume_database_starter(record, had_starter_target)
            if use_composer:
                self._consume_composer_snapshot(record, consumed_text, submitted_attachments)
            if record is self._view:
                self.chatChanged.emit()
            return True
        desktop_takeover = terminal_record is None and getattr(record, "terminal_owned", False)
        if not record.busy:
            if terminal_record is None:
                record.active_hook_owner = None
                if getattr(record, "terminal_hooks", False):
                    record.terminal_hooks = False
                    record.hooks_available = False
                    record.stale = bool(record.process)
            if (not record.subagents_active and not record.background_jobs_active and
                    desktop_takeover and not record.terminal_clients):
                record.terminal_owned = False
                record.acp_session = False
                record.stale = bool(record.process)
            # Changing terminal protocols must rebuild the tool set before this turn.
            if terminal_record is not None and not record.subagents_active and not record.background_jobs_active:
                if not getattr(record, "terminal_owned", False) or record.acp_session != acp:
                    record.terminal_owned = True
                    record.acp_session = acp
                    record.stale = bool(record.process)
            self._apply_pending_selection(record)
        paths_only = self._cowork.image_paths_only(record)
        attachments, images, attachment_error = prepare_attachments_for_send(
            attachments, image_paths_only=paths_only)
        if attachment_error:
            self._last_send_error = attachment_error
            self.toast.emit(attachment_error)
            self._restore_composer_after_failed_send(record)
            return False
        self._repair_model_group_selection(record)
        if record.external_pi:
            provider, model = record.pending_selection or (record.provider, record.model)
            active_meta = next((m for m in record.external_models if m.get("provider") == provider and m.get("id") == model), None)
            vision_enabled = bool(images) and (not active_meta or "image" in (active_meta.get("input") or ["text", "image"]))
        elif targeted is not None:
            provider, model = record.pending_selection or (record.provider, record.model)
            vision_enabled = False
        elif record.provider == GROUP_PROVIDER:
            model, provider = record.model, record.provider
            vision_enabled = bool(images and "image" in (self.gateway.model_group_descriptor() or {}).get("input", ()))
        else:
            model, provider = self.store.data["selectedModel"], self.store.data["selectedProvider"]
            vision_enabled = bool(images and self.gateway.supports_vision(model, provider))
        if images and not vision_enabled:
            images = []
            # Keep image paths identifiable for analyze_image, never send pixels to text models.
            if record.external_pi or 'analyze_image' in record.blocked_tools:
                self.toast.emit("未启用视觉，降级为普通文件路径")
                attachments = [{**item, "kind": "file" if item["kind"] == "image" else item["kind"]} for item in attachments]
        user_text = text
        text = attachment_prompt(user_text, attachments)
        # Only a real desktop attachment can initiate automatic local processing.
        ocr_files = [item['path'] for item in attachments if item['kind'] == 'image' or
                     (item['kind'] == 'file' and Path(item['path']).suffix.lower() in
                      ('.png', '.jpg', '.jpeg', '.bmp', '.webp', '.tif', '.tiff', '.gif'))] if paths_only else []
        ocr_input = {'ocrFiles': ocr_files} if ocr_files else {}
        if use_composer:
            if _database_fields is None:
                database_input, had_starter_target = self._database_send_fields(record, user_text, attachments)
            else:
                database_input = dict(_database_fields)
                had_starter_target = bool(database_input.get('databaseTargetSource'))
        elif _database_fields is not None:
            database_input = dict(_database_fields)
            had_starter_target = bool(database_input.get('databaseTargetSource'))
        else:
            database_input, had_starter_target = {'databaseOrdinaryFiles': []}, False
        turn_input = {**ocr_input, **database_input}
        if terminal_record is not None and getattr(record, "active_hook_owner", None) is not None:
            turn_input["terminalHooks"] = True
        elif desktop_takeover:
            # Even after the last client detaches, this prompt must not run the old hooks.
            turn_input["disableHooks"] = True
        # Only interactive local desktop and ACP turns can request computer control.
        if not _auto_resume and not record.task_attempt:
            if use_composer or _desktop_composer:
                turn_input["desktopComposer"] = True
            elif terminal_record is not None and acp and record.acp_session:
                turn_input["acpPrompt"] = True
            if (use_composer or _desktop_composer or turn_input.get("acpPrompt")) and self.store.data["desktop"].get("computerUseAutoApprove") is True:
                turn_input["computerUseAutoApprove"] = True
        # A queued desktop message needs the same eligibility check and original
        # composer text as an idle prompt, before paths and tool hints are added.
        memory = getattr(self, "quoteMem", None)
        if (memory and targeted is None and (use_composer or _target_record is not None)
                and not record.task_attempt and not record.prepared_task and user_text
                and not user_text.startswith(("/", "!"))
                and not self.store.data.get("sessionMeta", {}).get(record.id, {}).get("pluginSession")):
            if client := memory.client(record):
                turn_input["quoteMem"] = {**client, "text": user_text}
        if record.phase == "running":
            if terminal_record is not None and record.action not in ("prompt", "agent-run", "widget-notify"):
                return False
            if record.task_attempt:
                self._task_records.input_files(record, attachments)
            effort = record.reasoning_effort
            if terminal_record is not None and record.pending_reasoning_effort is not None:
                effort = record.pending_reasoning_effort
            else:
                effort = reconcile_effort(effort, self._reasoning_levels(record))
            kind = "steer" if steering else "native-steer" if native_steer else "follow-up"
            message_id = _message_id or uuid.uuid4().hex
            self._write_pi({"type": ("terminal-steer" if steering else "terminal-follow-up") if terminal_record is not None else kind, "text": text, "images": images,
                "model": model, "reasoningEffort": effort, "messageId": message_id, "hold": hold, **turn_input}, record)
            if terminal_record is None and not hold:
                queue_mode = "steering" if (steering or native_steer) else "followUp"
                _record_dict(record, "inflight_sends")[message_id] = {"text": text, "mode": queue_mode}
                if _message_id is None:
                    _record_list(record, "recovery_pending_queue").append({"text": text, "mode": queue_mode})
                self._sync_recovery_queue(record)
            self._consume_database_starter(record, had_starter_target)
            if use_composer:
                self._consume_composer_snapshot(record, consumed_text, submitted_attachments)
            return True
        if record.prepared_task and not self._task_records.start(record, attachments):
            self._restore_composer_after_failed_send(record)
            return False
        if terminal_record is not None and not model:
            self._restore_composer_after_failed_send(record)
            return False
        record.model, record.provider = model, provider
        from .conversation_titles import eligible, title_input_for_turn
        meta_before = self.store.data['sessionMeta'].get(record.id) if record.id else None
        is_fresh_turn = not record.messages and not record.transcript and not record.history and not record.file
        auto_title_enabled = self.store.data.get('desktop', {}).get('autoTitleEnabled', True) is not False
        # Programmatic sends also use _send but have no matching user draft.
        composer_text_match = use_composer and record.draft.strip() == user_text
        title_text = title_input_for_turn(record, user_text) if composer_text_match else ''
        want_title = (
            auto_title_enabled
            and hasattr(self, "_titles")
            and composer_text_match
            and bool(title_text)
            and eligible(record, meta_before, allow_backfill=True)
        )
        track_fallback = (
            auto_title_enabled
            and use_composer
            and is_fresh_turn
            and eligible(record, meta_before, allow_backfill=False)
        )
        prev_id = record.id
        prev_title = record.title
        prev_messages_len = len(record.messages)
        prev_optimistic = record.optimistic_user
        if not record.id:
            record.id = "pending-" + record.key
            if getattr(record, 'workbench', None) or getattr(record, 'workbench_starter', ''):
                save_scope(record, self.store.data['sessionMeta'].setdefault(record.id, {}))
        if record.database_enabled is not None:
            self.store.data["sessionMeta"].setdefault(record.id, {})["databaseEnabled"] = bool(record.database_enabled)
        if getattr(record, "data_qa_id", ""):
            self.store.data["sessionMeta"].setdefault(record.id, {})["dataQaId"] = record.data_qa_id
        if not _auto_resume and not record.messages and not record.transcript and not record.initial_title:
            title = user_text or "、".join(item.get("name", "") for item in attachments)
            record.title = clip_text(" ".join((title or text).split()), 28).strip()
        if track_fallback:
            meta = self.store.data["sessionMeta"].setdefault(record.id, {})
            if not meta.get("titleManual") and not meta.get("titleAutoDone"):
                meta["titleFallback"] = record.title
                if not record.id.startswith("pending-"):
                    save_store = getattr(self.store, "save", None)
                    if callable(save_store):
                        try:
                            save_store()
                        except OSError:
                            pass
        prev_unread = self.store.data["sessionMeta"].setdefault(record.id, {}).get("unread")
        record.messages.extend([{"role": "user", "text": text, "error": False}, {"role": "assistant", "text": "", "error": False}])
        record.body_dirty = True
        record.optimistic_user = True
        record.optimistic_composer_prompt = bool(use_composer and not _auto_resume)
        self._index_record(record)
        self.store.data["sessionMeta"].setdefault(record.id, {})["unread"] = False
        tracking = {"trackTask": True} if record.task_attempt else {}
        if text.startswith("/") and (targeted is not None or "/" in text.split(maxsplit=1)[0][1:]):
            tracking["literalSlash"] = True
        if track_fallback or (is_fresh_turn and record.title):
            tracking["fallbackTitle"] = record.title
        if want_title:
            tracking["titleKey"] = record.key
        delivery = "sendNow" if steering else getattr(self, "runningInputDelivery", "afterTask")
        if terminal_record is None and delivery != "afterTask":
            # A background report run can start before the desktop sees it;
            # the bridge then delivers this prompt the way Enter would.
            tracking["runningDelivery"] = delivery
        if record.external_pi:
            tracking["externalProvider"] = provider
            tracking["externalModel"] = model
        # Only a new clarification result can extend the reference for another turn.
        record.database_clarification = ''
        submission = None
        if use_composer and not _auto_resume and getattr(self, '_draft_cache', None):
            scope = self._draft_scope(record)
            submission = DraftSubmission(
                scope, self._draft_cache.get(scope)['revision'], uuid.uuid4().hex,
                attachment_ids=tuple(item.get('id', '') for item in submitted_attachments),
                text=record.draft if record.draft.strip() == submitted_text else submitted_text,
                attachments=tuple(dict(a) for a in record.attachments), prompt=text,
            )
        if self._command_pi("prompt", record=record, text=text, images=images, _auto_resume=_auto_resume, **turn_input, **tracking):
            self._consume_database_starter(record, had_starter_target)
            if want_title:
                self._titles.start(record, title_text)
            if use_composer and self._consume_composer_snapshot(record, consumed_text, submitted_attachments):
                record._composer_submission = submission
            self._save_session()
            self.transcriptChanged.emit()
            return True
        # Roll back premature optimistic bubbles unless _pi_start_failed already
        # populated an error reply in place.
        start_failed_bubble = len(record.messages) > prev_messages_len and bool(record.messages[-1].get("error"))
        if not start_failed_bubble:
            del record.messages[prev_messages_len:]
            record.optimistic_user = prev_optimistic
            record.body_dirty = True
            if not prev_id:
                pending_id = record.id
                record.id = prev_id
                record.title = prev_title
                self._sessions[:] = [row for row in self._sessions if row.get("id") != pending_id]
                self.store.data["sessionMeta"].pop(pending_id, None)
            elif prev_unread is not None:
                self.store.data["sessionMeta"].setdefault(record.id, {})["unread"] = prev_unread
        else:
            record.optimistic_user = False
        if record.task_attempt:
            self._task_records.finish(record, "failed", "Pi 未能启动尝试")
        if record is self._view and not start_failed_bubble:
            if not self._last_send_error and not record.failed:
                if record.approval and not record.approval.get("subagent"):
                    self._last_send_error = "请先处理当前的确认请求后再发送消息。"
                else:
                    self._last_send_error = "当前会话暂时无法发送消息，请稍后再试。"
                self.toast.emit(self._last_send_error)
            self.chatChanged.emit()
            self.transcriptChanged.emit()
        if use_composer:
            self._restore_composer_after_failed_send(record)
        return False

    def _request_compaction(self, record=None, instructions=None):
        record = record or self._view
        if self._kernel_busy:
            self.toast.emit("请等待 Pi 内核操作结束 / Wait for the Pi runtime operation to finish")
            return False
        if not record.id:
            self.toast.emit("当前会话没有可压缩内容 / This conversation has no context to compact")
            return False
        if record.busy:
            return False
        if not self._command_pi("compact", record=record, customInstructions=instructions or None):
            return False
        return True

    def _restore_queued(self, record, texts, images=None, *, images_by_message=None):
        drafts = [record.draft] if record.draft else []
        parsed = []
        for raw in texts:
            if isinstance(raw, dict):
                value = raw.get('text', '')
                ordinary = raw.get('databaseOrdinaryFiles') or []
                usages = raw.get('databaseDocumentUsages') or {}
            else:
                value, ordinary, usages = raw, [], {}
            parsed.append((split_attachments(value), ordinary, usages))
        rows = [row[0] for row in parsed]
        # A legacy flat list is safe only if every image path has a payload.
        if images and len(images) != sum(item["kind"] == "image" for _, items in rows for item in items):
            images = None
        flat = iter(images or [])
        grouped = iter(images_by_message) if images_by_message is not None else None
        for (text, attachments), ordinary, usages in parsed:
            media = flat if grouped is None else iter(next(grouped, []))
            if text: drafts.append(text)
            ordinary_paths = set()
            for path in ordinary:
                try:
                    ordinary_paths.add(os.path.normcase(str(Path(path).resolve())))
                except (OSError, RuntimeError, ValueError):
                    ordinary_paths.add(os.path.normcase(str(path)))
            for item in attachments:
                # Images arrive in prompt order, so take one per image line even
                # when the line is skipped as a duplicate.
                image = next(media, None) if item["kind"] == "image" else None
                if len(record.attachments) >= 20: break
                if not any(existing["path"] == item["path"] for existing in record.attachments):
                    metadata = {}
                    try:
                        normalized = os.path.normcase(str(Path(item['path']).resolve()))
                    except (OSError, RuntimeError, ValueError):
                        normalized = os.path.normcase(str(item['path']))
                    if ordinary_paths and normalized in ordinary_paths:
                        metadata['databaseUsage'] = 'ordinary'
                    if isinstance(usages, dict):
                        for raw_path, usage in usages.items():
                            try:
                                candidate = os.path.normcase(str(Path(raw_path).resolve()))
                            except (OSError, RuntimeError, ValueError):
                                candidate = os.path.normcase(str(raw_path))
                            if candidate == normalized and usage in ('turn_ref', 'library', 'existing'):
                                metadata['databaseUsage'] = usage
                                if usage == 'existing':
                                    metadata['databaseSource'] = True
                                break
                    record.attachments.append({**item, **metadata, "id": uuid.uuid4().hex,
                        "kind": "image" if image else "file" if item["kind"] == "image" else item["kind"],
                        **({"data": image["data"], "mime": image["mimeType"]} if image else {})})
        record.draft = "\n\n".join(drafts)
        if record is self._view:
            self.attachmentsChanged.emit()
            self.editorText.emit(record.draft)

    def _publish_stream(self):
        if not self._closing:
            self._stream_projection = True
            try:
                self.chatChanged.emit()
            finally:
                self._stream_projection = False
            self.transcriptChanged.emit()

    def _update_pi_resources(self, record, resources):
        resources = merge_resources(record.resources, resources, record.pi_capabilities)
        if not self.store.data['desktop']['remoteWorkspaceEnabled']:
            resources = without_remote_workspace_tools(resources)
        if resources != record.resources:
            record.resources = resources
            record.body_dirty = True
            if record is self._view:
                self.agentResourcesChanged.emit()

    def _open_chatbox_previews(self, record, event, presentation=None):
        settings = self.store.data['desktop']
        if record.cowork or not settings['autoOpenSubmissions'] or event.get('name') != 'submit_to_chatbox' or event.get('state') != 'done':
            return
        from .document_preview import document_kind
        for item in event.get('media') or []:
            path, title = item.get('path', ''), item.get('title', '')
            if item.get('source') == 'remote':
                # A server file the runtime copied here: the preview pane shows
                # host:server path and opens the server file, not the cache copy.
                if not self._remote_chat_files().remember_copy(item):
                    continue  # no copy here (over the download limit): it opens from its card
            if item.get('kind') == 'web':
                url = item.get('url', path)
                if settings['webDisplay'] == 'external':
                    self.openWebPreview(url, title)
                elif self.webviewAvailable and item.get('presentation') == 'webview':
                    if presentation is None:
                        self.openWebPreview(url, title)
                    else:
                        presentation.previewRequested.emit({**item, 'url': url})
                continue
            kind = document_kind(path, item.get('kind', ''))
            if kind and Path(path).is_absolute() and not self.openExternalHtml(path):
                if presentation is None:
                    self.documentRequested.emit(path, title, kind)
                else:
                    presentation.previewRequested.emit({**item, 'kind': kind})

    def _trim_after_subagent_event(self, record):
        # Explicit invalidation must also work below the cache capacity.
        if not self._pool.protected(record):
            archived = self.store.data["sessionMeta"].get(record.id, {}).get("archived")
            if archived and record is not self._view:
                self._pool._clear_body(record)
            elif record.stale:
                self._pool.retire(record)
        self._pool.request_trim()

    def _replace_deferred_approval(self, record, request, side_turn):
        # A fresh request for the same action supersedes an old reminder,
        # including when the user denies or answers it before the new deadline.
        pending = getattr(record, 'deferred_approvals', None)
        if not pending:
            return
        key = 'visionSetup' if request.get('visionSetup') else 'approvalKey' if request.get('approvalKey') else 'reviewKey'
        if not request.get(key):
            return
        before = len(pending)
        pending[:] = [old for old in pending if old['sideTurn'] != side_turn or old.get(key) != request[key]]
        if len(pending) != before and record is self._view:
            self.approvalChanged.emit()

    def _defer_approval(self, record, request, side_turn=''):
        # Keep only reviewable requests in memory, independent of the live
        # dialog and crash recovery. A timeout never stores a permission rule.
        if not (request.get('visionSetup') or request.get('approvalKey') or request.get('reviewKey')):
            return
        item = {**request, 'deferred': True, 'sideTurn': side_turn}
        for field in ('expiresAt', 'rememberPrefix'):
            item.pop(field, None)
        self._replace_deferred_approval(record, request, side_turn)
        pending = record.deferred_approvals
        pending.append(item)
        del pending[:-12]
        if item.get('visionSetup') and self._auxiliary_vision()['model']:
            # Settings may have been saved while the expiry was in transit.
            self._restore_vision_approvals()
        elif record is self._view:
            self.approvalChanged.emit()

    def _restore_approval(self, record, item):
        if item.get('visionSetup'):
            payload = {'vision': self._auxiliary_vision()}
        elif item.get('reviewKey'):
            payload = {'reviewKey': item['reviewKey']}
        else:
            payload = {'approvalKey': item['approvalKey'], 'approvalTool': item['approvalTool']}
        command = {'type': 'approval_restored', **payload}
        if item['sideTurn']:
            self._side_chat._respond(record, item['sideTurn'], command)
        elif (record.busy and record.process and not record.cancelled and not record.stop_token
              and record.action in ('prompt', 'agent-run', 'resume-model', 'staged-continue', 'widget-notify')):
            self._write_pi(command, record)
        else:
            # Idle sessions get the notice at their next user prompt. Never
            # wake a completed turn or launch the old command on the user's behalf.
            record.approval_notices.append({'vision': True} if item.get('visionSetup') else payload)
            del record.approval_notices[:-12]

    def _restore_vision_approvals(self):
        notified = False
        for record in tuple(self._pool.records.values()):
            for item in list(record.deferred_approvals):
                if item.get('visionSetup'):
                    record.deferred_approvals.remove(item)
                    self._restore_approval(record, item)
                    notified = True
                    if record is self._view:
                        self.approvalChanged.emit()
        return notified

    def _clear_pi_approval(self, record):
        child_request = record.approval.get("subagent")
        record.approval = {}
        if child_request:
            if record is self._view:
                self._subagents.flush_progress()
            self._trim_after_subagent_event(record)
        recovery = getattr(self, "_task_recovery", None)
        if recovery is not None and self._is_recoverable_record(record):
            recovery.update_state(record.id, session_key=record.key, awaiting_approval=False)
        if record is self._view:
            self.approvalChanged.emit()

    def _settle_turn_inputs(self, record, kind, was_cancelled):
        pending_pre_echo = list(getattr(record, 'recovery_pending_queue', None) or ())
        if getattr(record, 'recovery_pending_queue', None):
            record.recovery_pending_queue.clear()
        if record.queue:
            queued_items, record.queue = record.queue, []
            try:
                self._restore_queued(record, queued_items)
            except OSError:
                log.warning("Failed to restore queued inputs on %s for session %s", kind, record.id, exc_info=True)
        recovery = getattr(self, '_task_recovery', None)
        if recovery is not None and record.action != 'fork':
            try:
                recovery.clear_session(getattr(record, 'id', ''), session_key=getattr(record, 'key', ''))
            except OSError:
                log.warning("Failed to clear task recovery on %s for session %s", kind, record.id, exc_info=True)
        if record.action == 'fork':
            record.fork_source_id = ''
        inflight_queue = getattr(record, 'resume_inflight_queue', None)
        queued_inputs = getattr(record, 'resume_queued_inputs', None)
        after_done = getattr(record, 'resume_followup_after_done', None)
        if kind == 'done' and not was_cancelled and not record.failed:
            if inflight_queue and (getattr(record, 'stale', False) or not getattr(record, 'process', None) or not getattr(record, 'ready', False)):
                _record_list(record, 'resume_followup_after_done').extend(inflight_queue.values())
                inflight_queue.clear()
                after_done = getattr(record, 'resume_followup_after_done', None)
            elif inflight_queue:
                stale_ids = tuple(inflight_queue.keys())
                def expire_unacked_inflight(rec=record, ids=stale_ids):
                    q = getattr(rec, 'resume_inflight_queue', None)
                    if not self._closing and not rec.busy and q:
                        for mid in ids:
                            q.pop(mid, None)
                QTimer.singleShot(500, self, expire_unacked_inflight)
            if queued_inputs:
                _record_list(record, 'resume_followup_after_done').extend(queued_inputs)
                queued_inputs.clear()
                after_done = getattr(record, 'resume_followup_after_done', None)
            if after_done:
                self._schedule_resume_followup(record)
        else:
            # On a live non-cancelled done (even when record.failed is True),
            # Node will either promote unacked in-flight follow-ups into a
            # fresh turn via agent_run or reject them via queue_rejected.
            keep_pending_for_bridge = (
                kind == 'done' and not record.cancelled
                and bool(getattr(record, 'inflight_sends', None))
                and record.process is not None and record.ready
            )
            leftover = self._dedupe_queued_items((
                inflight_queue.values() if inflight_queue else (),
                queued_inputs or (),
                after_done or (),
                () if keep_pending_for_bridge else pending_pre_echo,
            ))
            if queued_inputs:
                queued_inputs.clear()
            if after_done:
                after_done.clear()
            if inflight_queue:
                inflight_queue.clear()
            if leftover:
                try:
                    self._restore_queued(record, leftover)
                except OSError:
                    log.warning("Failed to restore leftover inputs on %s for session %s", kind, record.id, exc_info=True)
        inflight_sends = getattr(record, 'inflight_sends', None)
        if inflight_sends:
            if kind == 'exit' or record.cancelled or record.process is None or not record.ready:
                inflight_sends.clear()
            else:
                stale_send_ids = tuple(inflight_sends.keys())
                def expire_unacked_sends(rec=record, ids=stale_send_ids):
                    pending_sends = getattr(rec, 'inflight_sends', None)
                    if self._closing or not pending_sends:
                        return
                    changed = False
                    if not rec.busy:
                        for mid in ids:
                            if pending_sends.pop(mid, None) is not None:
                                changed = True
                    if changed and not rec.busy and not pending_sends:
                        self._finish_idle_pool_cleanup(rec, allow_unready_retire=True)
                QTimer.singleShot(1000, self, expire_unacked_sends)

    def _handle_pi_event(self, record, event):
        if self._closing:
            return
        kind, visible = event.get("type"), record is self._view
        if kind == 'done' and event.get('action') == 'background-job-results':
            # Only adopted report turns emit agent-run completion.
            return
        if kind in ('browser_granted', 'browser_request'):
            self._browser_sessions.handle(record, event)
            return
        if kind in ('browser_end', 'done', 'exit') and hasattr(self, '_browser_sessions'):
            self._browser_sessions.finish(record)
            if kind == 'browser_end':
                return
        if kind in ('ui_request', 'ui_request_cleared', 'side_approval_cleared', 'done', 'exit', 'side_done') and self._vision_setup.waiting:
            self._vision_setup.discard(record, event)
        if kind in ('ui_request_cleared', 'side_approval_cleared'):
            cleared = event['approval'] if kind == 'side_approval_cleared' else event
            if cleared.get('expired'):
                self._defer_approval(record, cleared['expired'], event['id'] if kind == 'side_approval_cleared' else '')
        if kind in ('side_done', 'exit') and getattr(record, 'deferred_approvals', None):
            record.deferred_approvals[:] = [item for item in record.deferred_approvals
                                            if not item['sideTurn'] or (kind != 'exit' and item['sideTurn'] != event['id'])]
            if visible:
                self.approvalChanged.emit()
        if kind in ('ui_request', 'side_approval'):
            request = event['approval'] if kind == 'side_approval' else event
            side_turn = event['id'] if kind == 'side_approval' else ''
            self._replace_deferred_approval(record, request, side_turn)
            if request.get('visionSetup') and request.get('desktopOnly'):
                self._vision_setup.request(record, request, side_turn)
                return
        if kind in ("database_activate", "database_rollback", "database_trace",
                    "database_set_enabled", "database_reset_transport"):
            self._database_event(record, event)
            return
        if kind == "quotemem_injected":
            self._quote_mem.record_injection(record, event)
            return
        if kind == "done" and hasattr(self, "_titles"):
            self._titles.discard_unstarted(record)
        if kind == "auto-title":
            self._titles.accept(record, event)
            return
        if kind == "rename":
            acked = event.get("title", "")
            if event.get("ok"):
                if getattr(record, "pending_manual_title", "") == acked:
                    record.pending_manual_title = ""
                    record.previous_manual_title = ""
                if acked and not getattr(record, "pending_manual_title", ""):
                    self._discard_inactive_conversation(record)
                    record.title = acked
                    if record.home_fallback or record.initial_title:
                        record.initial_title = record.title
                    self._index_record(record)
                    self._save_session()
                    self.chatChanged.emit()
            else:
                if getattr(record, "pending_manual_title", "") and (not acked or record.pending_manual_title == acked):
                    previous = getattr(record, "previous_manual_title", "")
                    record.pending_manual_title = ""
                    record.previous_manual_title = ""
                    if previous:
                        record.title = previous
                        if record.home_fallback or record.initial_title:
                            record.initial_title = previous
                        self._index_record(record)
                        self._save_session()
                        self.chatChanged.emit()
                if visible and event.get("error"):
                    self.toast.emit(str(event["error"]))
            return
        if (kind in ("error", "exit") or event.get("stopReason") == "error") and hasattr(self, "_titles"):
            self._titles.cancel(record)
        if kind == "tool_args_preparing":
            preparing = event.get('tools', [])
            if record.phase != "running" or record.cancelled:
                preparing = []
            if preparing != record.preparing_tools:
                record.preparing_tools = preparing
                if visible:
                    self._publish_stream()
            return
        if kind in ("assistant_start", "error", "done", "exit") or (
                kind == "network_retry" and event.get("active") is True):
            record.preparing_tools = []
        if kind == 'windows_sandbox_prepare':
            self.windowsSandbox.prepare_for_command()
            return
        if isinstance(kind, str) and kind.startswith('side_'):
            self._side_chat.handle(record, event)
            return
        if kind == 'remote_ssh_password':
            self._write_pi(self._remote_environments.ssh_password_reply(event), record)
            return
        if kind == 'remote_environment_state':
            self._remote_environments.observe(record.key, event)
            return
        if kind == 'background_jobs':
            was_active = record.background_jobs_active
            jobs = event["jobs"]
            changed = jobs != record.background_jobs
            record.background_jobs = jobs
            record.background_jobs_session = event.get("sessionId", "")
            record.background_job_reporting = event.get("reporting") is True
            if record.generation_children:
                record.update_generation_children(self.gateway.generation_contexts)
            if was_active != record.background_jobs_active:
                self._local_activity_changed()
            if visible and changed:
                self.backgroundJobsChanged.emit()
            if was_active and not record.background_jobs_active and record.process and not self._pool.protected(record):
                archived = self.store.data["sessionMeta"].get(record.id, {}).get("archived")
                if archived and not visible:
                    self._pool._clear_body(record)
                elif record.stale:
                    self._pool.retire(record)
                self._pool.trim()
            return
        if kind == 'background_job_stop_failed':
            if visible and event.get("sessionId") == record.background_jobs_session:
                self.toast.emit(event["message"])
            return
        if kind == 'exit':
            self._remote_environments.disconnect(record.key)
            if record.background_jobs_active:
                self._handle_pi_event(record, {"type": "background_jobs", "jobs": []})
        if kind == 'ready' and event.get('warm'):
            record.ready, record.prewarming = True, False
            command, record.warm_command = record.warm_command, None
            if command and not record.cancelled:
                _set_command_phase(record)
                try:
                    self._write_first_warm_command(record, command)
                except (RuntimeError, OSError) as error:
                    self._pi_start_failed(record, error, None)
                    return
                if record.phase == 'running' and getattr(record, 'pending_prompts', None):
                    self._flush_pending_prompts(record)
                if visible:
                    self.chatChanged.emit()
            self._subagents.process_ready(record)
            self._side_chat.process_ready(record)
            return
        if kind in ('warm_error', 'exit') and getattr(record, 'prewarming', False):
            command = record.warm_command
            pending_title = getattr(record, 'pending_manual_title', '')
            record.pending_manual_title = ''
            record.previous_manual_title = ''
            self._pool.retire(record)
            if pending_title and record.id and not record.id.startswith('pending-') and not command:
                self._session_action('rename', record.id, title=pending_title)
            if not command:
                return
            kind = 'exit'
        submission = getattr(record, '_composer_submission', None)
        if submission:
            if kind in ('error', 'exit'):
                self._restore_unaccepted_submission(record)
            elif kind == 'done' or (kind in ('user_start', 'prompt_queued')
                                    and event.get('text') == submission.prompt):
                record._composer_submission = None
        if kind == 'system_prompt':return  # The built-in page host owns this reply.
        if kind=='widget_delivery':return  # WidgetChannel observes the same pool event.
        if kind == 'bash_cleanup':
            log.info('Bash cleanup session=%s run=%s call=%s pid=%s ppid=%s reason=%s state=%s remaining=%s',
                     *(event.get(key) for key in ('sessionId', 'runId', 'toolCallId', 'pid', 'ppid', 'reason', 'state', 'remaining')))
            return
        if kind == 'stop_state':
            if not getattr(record, 'stop_token', ''):
                return
            state = event.get('state')
            if state == 'cleaning':
                record.stop_state = 'stopping'
                record.tool_status = '正在清理进程'
            elif state in STOP_TERMINAL:
                record.stop_state = STOP_TERMINAL[state]
                remaining = ', '.join(str(pid) for pid in event.get('remaining') or [])
                if remaining:
                    record.stop_detail = f'剩余进程 PID：{remaining}'
                elif event.get('unconfirmed'):
                    record.stop_detail = '未能确认剩余进程'
                if visible and record.stop_detail:
                    self.toast.emit(record.stop_detail)
            self.chatChanged.emit()
            return
        if getattr(record, "task_attempt", 0):
            self._task_records.observe(record, event)
        if kind == "task_delivery":
            return
        if kind == "dangerous_approval_cleared":
            self._clear_dangerous_approval(record.id)
            self.store.save()
            return
        if kind == "subagent_usage":
            self._subagents.handle(record, event)
            return
        if kind in ("subagents", "subagent_context", "subagent_event", "subagent_command", "subagent_queue", "subagent_queue_edited", "subagent_queue_returned"):
            was_active = record.subagents_active
            self._subagents.handle(record, event)
            if record.generation_children:
                record.update_generation_children(self.gateway.generation_contexts)
            if was_active != record.subagents_active:
                self._local_activity_changed()
            if record.provider == GROUP_PROVIDER and was_active != record.subagents_active:
                self._provider_plugins.packageActivityChanged.emit()
            self._trim_after_subagent_event(record)
            return
        if kind == 'hook_runs':
            if getattr(record, 'hooks_available', False):
                self.user_hooks.record(record.workspace or str(self.store.default_workspace), event['rows'])
            return
        if kind == 'umeko_request':
            widget_call = event.get('operation') == 'widgets.call'
            process = record.process if widget_call else None

            def respond(result):
                if widget_call and record.process is not process:
                    return
                self._write_pi({'type': 'umeko_response', 'id': event.get('id'), 'result': result}, record)

            request = {'operation': event.get('operation'), 'arguments': event.get('arguments', {})}
            if request['operation'] == 'widget_tools.call':
                result = self._desktop_plugins.widget_tools.call(record, request['arguments'], respond)
            elif request['operation'] == 'super_agent':
                try:
                    if record.cowork and not self._cowork.allows_desktop_control(record, 'super_agent'):
                        raise ValueError('This Cowork role has not enabled super_agent')
                    args = dict(request['arguments'])
                    action = args.pop('action', None)
                    if action == 'group_chat.reply':
                        raise ValueError('请使用 reply_to_groupchat 回复群聊')
                    result = {'ok': True, **self._desktop_plugins.global_agents.execute(action, args, record)}
                except (ValueError, TypeError, RuntimeError, OSError) as error:
                    result = {'ok': False, 'error': str(error)}
            elif (record.cowork and not self._cowork.allows_desktop_control(record)
                  and not (self._umeko_control.allows_ocr_asset_request(record, request)
                           or self._umeko_control.allows_runtime_lease_request(record, request))
                  and not (request['operation'] == 'generation.speechVoice'
                           and isinstance(request['arguments'], dict)
                           and request['arguments'].get('config') == {}
                           and set(request['arguments']) <= {'config', 'generationContextId'})):
                result = {"ok": False, "error": "This Cowork role has not enabled umeko_desktop"}
            elif record.cowork and request['operation'] == 'cowork.skills.import':
                result = self._cowork.import_agent_skill(record, request['arguments'], respond)
            else:
                result = self._umeko_control.execute(request, record, reply=respond)
            if result is not None:
                respond(result)
            return
        transcript = False
        dirty = max(0, len(record.messages) - 2)
        if kind == 'native_entry':
            record.search_leaf = event['entryId']
            for idx in range(len(record.messages) - 1, -1, -1):
                message = record.messages[idx]
                if message.get('role') == event.get('role') and message.get('timestamp') == event.get('timestamp'):
                    if message.get('entryId') != event['entryId']:
                        message['entryId'] = event['entryId']
                        record.body_dirty = True
                        previous = record.projection_dirty_from
                        record.projection_dirty_from = min(idx, previous) if previous is not None else idx
                        if visible:
                            update_model = getattr(self, '_update_chat_model', None)
                            if callable(update_model):
                                update_model()
                            self.transcriptChanged.emit()
                    break
            return
        elif kind == 'history_checkpoint':
            record.search_leaf = event.get('leafId', '')
            if record.file and (len(record.messages) > 256 or record.tail_characters > 1024 * 1024):
                self._queue_transcript_index(record, event.get('leafId'))
            return
        elif kind == "batch_result":
            record.messages.append({"role": "assistant", "text": event["text"] + "\n\n", "error": False})
            transcript = True
        elif kind == "background_job_receipt":
            row = event["row"]
            if any(message.get("entryId") == row["entryId"] for message in record.messages[-16:]):
                return
            record.messages.append(row)
            record.search_leaf = row["entryId"]
            transcript = True
        elif kind == "agent_run":
            # Pi started a turn by itself, e.g. for a background subagent report.
            # Show it like a sent prompt: Running, Stop, queued input, then Done.
            if record.phase == 'idle':
                record.action, record.failed, record.cancelled = 'prompt', False, False
                record.pet_activity = 'thinking'
                record.prompt_started = time.monotonic()
                record.prompt_started_at = int(time.time() * 1000)
                record.phase, record.tool_status = 'running', '正在生成'
                recovery = getattr(self, '_task_recovery', None)
                if recovery is not None and self._is_recoverable_record(record):
                    recovery.record_turn_started(
                        record.id,
                        session_key=getattr(record, 'key', ''),
                        session_file=record.file,
                        workspace=record.workspace,
                        provider=record.provider,
                        model=record.model,
                        title=record.title,
                        queued_inputs=self._recovery_queued_snapshot(record),
                        awaiting_approval=bool(record.approval),
                        tool_running=bool(getattr(record, 'active_tool_ids', None)),
                        preserve_prompt=True,
                    )
            if record.phase == 'running' and record.ready and getattr(record, 'pending_prompts', None):
                self._flush_pending_prompts(record)
        elif kind == "prompt_queued":
            # A desktop prompt crossed an autonomous agent_run on the wire and
            # was converted into a queued item by the bridge. Roll back the
            # premature optimistic user bubble (and empty assistant placeholder
            # if still untouched) so the real user_start renders in order later.
            if record.optimistic_user:
                queued_text = event.get("text", "")
                idx = next(
                    (i for i in range(len(record.messages) - 1, -1, -1)
                     if record.messages[i].get("role") == "user"
                     and not record.messages[i].get("entryId")
                     and (not queued_text or record.messages[i].get("text") == queued_text)),
                    None,
                )
                if idx is not None:
                    start = idx
                    end = idx + 1
                    is_empty_assistant = lambda row: (
                        row.get("role") == "assistant" and not row.get("entryId")
                        and not row.get("customType") and not row.get("text")
                        and not row.get("thinking") and not row.get("tools")
                    )
                    if end < len(record.messages) and is_empty_assistant(record.messages[end]):
                        end += 1
                    elif (start > 0 and is_empty_assistant(record.messages[start - 1])
                          and end < len(record.messages) and record.messages[end].get("role") == "assistant"):
                        # An earlier user_start inserted [user, empty assistant] before the
                        # optimistic bubble and deltas landed on the trailing assistant row.
                        start -= 1
                    del record.messages[start:end]
                    dirty = min(dirty, start)
                    transcript = True
                record.optimistic_user = False
        elif kind == "external_pi_info":
            if isinstance(event.get("models"), list):
                record.external_models = event["models"]
            if isinstance(event.get("thinkingLevels"), list) and event["thinkingLevels"]:
                record.external_thinking_levels = [str(v) for v in event["thinkingLevels"]]
            if event.get("version"):
                record.external_version = str(event["version"])
            active_model = event.get("activeModel")
            if isinstance(active_model, dict) and active_model.get("id") and not record.pending_selection:
                record.provider = str(active_model.get("provider") or record.provider)
                record.model = str(active_model.get("id") or record.model)
                if record.id:
                    self._index_record(record)
            if isinstance(event.get("thinkingLevel"), str) and event["thinkingLevel"]:
                record.reasoning_effort = event["thinkingLevel"]
            if visible:
                if hasattr(self, "externalPiChanged"):
                    self.externalPiChanged.emit()
                self.modelSelectionChanged.emit()
                self.reasoningDetectionChanged.emit()
                self.reasoningChanged.emit()
                self.chatChanged.emit()
            return
        elif kind == "ready":
            record.ready = True
            self._subagents.process_ready(record)
            # A late ready notification cannot start a command after its done event.
            if not record.cancelled and record.phase == 'loading':
                _set_command_phase(record)
            if event.get("session"):
                info = event["session"]
                if record.id.startswith("pending-") and record.action == "prompt":
                    info = {**info, "title": record.title}
                self._record_info(record, info)
            if record.phase == "running" and getattr(record, "pending_prompts", None):
                self._flush_pending_prompts(record)
        elif kind == "session":
            self._record_info(record, event["session"])
            if event.get("titleFile"):
                self._titles.bind(record, event["titleFile"])
        elif kind == "active_model":
            # Queued sends start at their own request boundary, after the old reply.
            desired = record.pending_selection or (record.provider, record.model)
            model = event["model"]
            provider = GROUP_PROVIDER if model == GROUP_MODEL else self.gateway.resolve(model)[0]["id"]
            record.provider, record.model = provider, model
            record.pending_selection = desired if desired != (record.provider, record.model) else None
            record.context_usage = {}
            if visible:
                self.contextUsageChanged.emit()
        elif kind in ("delta", "thinking_delta"):
            record.pet_activity = 'thinking' if kind == 'thinking_delta' else 'working'
            if not record.messages or (record.messages[-1]["role"] != "assistant" or record.messages[-1].get("customType") == "umeko-compaction"):
                record.messages.append({"role": "assistant", "text": "", "error": False})
            field = "thinking" if kind == "thinking_delta" else "text"
            if kind == "thinking_delta" and event.get("thinkingSummary"):
                record.messages[-1]["thinkingSummary"] = True
            record.messages[-1][field] = record.messages[-1].get(field, "") + event["text"]
            record.tail_characters += len(event['text'])
            transcript = True
        elif kind in ("scheduled_wake", "widget_message"):
            row = event.get("row", {})
            if isinstance(row.get("text"), str) and row["text"].strip():
                source = {"scheduledWake": True} if kind == "scheduled_wake" else {"origin": row.get("origin")}
                record.messages.append({"role": "user", "text": row["text"], **source,
                                        "timestamp": row.get("timestamp")})
                record.tail_characters += len(row["text"])
                transcript = True
        elif kind == "user_start":
            if (start := _clear_network_activity(record)) is not None:
                dirty, transcript = min(dirty, start), True
            text = event["text"]
            inflight_sends = getattr(record, "inflight_sends", None)
            if inflight_sends:
                for mid, item in list(inflight_sends.items()):
                    if item.get("text") == text:
                        inflight_sends.pop(mid, None)
                        break
            pending_echo = getattr(record, "recovery_pending_queue", None)
            if pending_echo:
                for idx, item in enumerate(pending_echo):
                    if isinstance(item, dict) and item.get("text") == text:
                        pending_echo.pop(idx)
                        break
            inflight_queue = getattr(record, "resume_inflight_queue", None)
            if inflight_queue:
                for inflight_id, inflight_item in list(inflight_queue.items()):
                    if inflight_item.get("text") == text:
                        inflight_queue.pop(inflight_id, None)
                        break
            matched_opt_idx = None
            if record.optimistic_user:
                opt_idx = next(
                    (i for i in range(len(record.messages) - 1, -1, -1)
                     if record.messages[i].get("role") == "user" and not record.messages[i].get("entryId")),
                    None,
                )
                if opt_idx is not None and record.messages[opt_idx].get("text") == text:
                    matched_opt_idx = opt_idx
                    record.optimistic_user = False
                    record.optimistic_composer_prompt = False
                elif opt_idx is not None:
                    user = {"role": "user", "text": text, "error": False}
                    if record.global_agent and isinstance(event.get("fromPet"), bool):
                        user["fromPet"] = event["fromPet"]
                    if event.get("timestamp"):
                        user["timestamp"] = event["timestamp"]
                    record.messages[opt_idx:opt_idx] = [user, {"role": "assistant", "text": "", "error": False}]
                    dirty = min(dirty, opt_idx)
                    transcript = True
                else:
                    record.optimistic_user = False
                    record.optimistic_composer_prompt = False
                    user = {"role": "user", "text": text, "error": False}
                    if record.global_agent and isinstance(event.get("fromPet"), bool):
                        user["fromPet"] = event["fromPet"]
                    record.messages.extend([user, {"role": "assistant", "text": "", "error": False}])
                    transcript = True
            else:
                user = {"role": "user", "text": text, "error": False}
                if record.global_agent and isinstance(event.get("fromPet"), bool):
                    user["fromPet"] = event["fromPet"]
                record.messages.extend([user, {"role": "assistant", "text": "", "error": False}])
                transcript = True
            if event.get("timestamp") and not record.optimistic_user:
                target_idx = matched_opt_idx
                if target_idx is None:
                    target_idx = next(
                        (i for i in range(len(record.messages) - 1, -1, -1) if record.messages[i].get("role") == "user"),
                        None,
                    )
                if target_idx is not None:
                    record.messages[target_idx]["timestamp"] = event["timestamp"]
                    transcript = True
            if getattr(record, "resume_queued_inputs", None) and record.phase == "running" and not record.cancelled:
                self._flush_resume_queued_inputs(record)
        elif kind == "assistant_start":
            if event.get("retry") and record.messages and (record.messages[-1]["role"] == "assistant" and record.messages[-1].get("customType") != "umeko-compaction") and not record.messages[-1].get("tools"):
                record.messages[-1] = {"role": "assistant", "text": "", "error": False}
                transcript = True
            if not record.messages or (record.messages[-1]["role"] != "assistant" or record.messages[-1].get("customType") == "umeko-compaction") or record.messages[-1]["text"] or record.messages[-1].get("thinking") or record.messages[-1].get("tools"):
                record.messages.append({"role": "assistant", "text": "", "error": False})
                transcript = True
            if record.messages and event.get("timestamp"):
                record.messages[-1]["timestamp"] = event["timestamp"]
                transcript = True
            if getattr(record, "resume_queued_inputs", None) and record.phase == "running" and not record.cancelled:
                self._flush_resume_queued_inputs(record)
            if getattr(record, "_recovery_tool_running", False) and not getattr(record, "active_tool_ids", None):
                record._recovery_tool_running = False
                recovery = getattr(self, "_task_recovery", None)
                if recovery is not None and self._is_recoverable_record(record):
                    recovery.update_state(record.id, session_key=getattr(record, "key", ""), tool_running=False)
        elif kind == "queue":
            record.queue = event.get("items", [{"text": text, "mode": "steering"} for text in event.get("steering", [])] + [{"text": text, "mode": "followUp"} for text in event.get("followUp", [])])
            if getattr(record, "recovery_pending_queue", None):
                record.recovery_pending_queue.clear()
            queued_ids = {item.get("id") for item in record.queue if isinstance(item, dict) and item.get("id")}
            queued_texts = {item.get("text") for item in record.queue if isinstance(item, dict) and item.get("text")}
            inflight_sends = getattr(record, "inflight_sends", None)
            if inflight_sends:
                for mid, item in list(inflight_sends.items()):
                    if mid in queued_ids or item.get("text") in queued_texts:
                        inflight_sends.pop(mid, None)
            inflight_queue = getattr(record, "resume_inflight_queue", None)
            if inflight_queue:
                for inflight_id in list(inflight_queue):
                    if inflight_id in queued_ids:
                        inflight_queue.pop(inflight_id, None)
            self._sync_recovery_queue(record)
        elif kind == "queue_edited":
            self._restore_queued(record, [event["text"]], event.get("images"))
        elif kind == "queue_rejected":
            rejected_id = event.get("messageId", "")
            inflight_sends = getattr(record, "inflight_sends", None)
            if inflight_sends:
                if rejected_id and rejected_id in inflight_sends:
                    inflight_sends.pop(rejected_id, None)
                elif event.get("text"):
                    for mid, item in list(inflight_sends.items()):
                        if item.get("text") == event.get("text"):
                            inflight_sends.pop(mid, None)
                            break
            inflight_queue = getattr(record, "resume_inflight_queue", None)
            inflight = inflight_queue.pop(rejected_id, None) if (rejected_id and inflight_queue) else None
            if inflight is not None and not record.cancelled and not record.failed:
                _record_list(record, "resume_followup_after_done").append(inflight)
                if record.phase == "idle":
                    self._schedule_resume_followup(record)
                return
            self._restore_queued(record, [event])
            if visible:
                self.toast.emit(event["message"])
            if not record.busy and not getattr(record, "inflight_sends", None):
                self._finish_idle_pool_cleanup(record, allow_unready_retire=True)
        elif kind == "queue_returned":
            self._restore_queued(record, [*event.get("steering", []), *event.get("followUp", [])],
                                 event.get("images"), images_by_message=event.get("imagesByMessage"))
        elif kind == "async_compaction":
            state = event.get("state", "")
            if state == "running":
                if (removed := _clear_async_compaction_notice(record)) is not None:
                    dirty = min(dirty, removed)
                record.async_compaction_running = True
                record.async_compaction_event_id = event.get("eventId", "")
                notice = {
                    "role": "notice",
                    "text": "",
                    "error": False,
                    "customType": "umeko-async-compaction",
                    "asyncCompaction": {
                        "eventId": record.async_compaction_event_id,
                        "state": "running",
                        "before": event.get("before"),
                        "threshold": event.get("threshold"),
                        "contextWindow": event.get("contextWindow"),
                        "anchorEntryId": event.get("anchorEntryId", ""),
                    },
                    "timestamp": event.get("timestamp", ""),
                }
                record.async_compaction_notice = notice
                record.messages.append(copy.deepcopy(notice))
                transcript = True
            else:
                if not record.async_compaction_event_id or event.get("eventId") in ("", None, record.async_compaction_event_id):
                    record.async_compaction_running = False
                    record.async_compaction_event_id = ""
                    record.async_compaction_notice = None
                    if (removed := _clear_async_compaction_notice(record)) is not None:
                        dirty, transcript = min(dirty, removed), True
        elif kind == "compaction_event":
            if event.get("mode") == "auto" and event.get("state") == "success":
                record.auto_compaction_serial += 1
            row = compaction_view({"type": "custom", "customType": "umeko-compaction",
                "data": event, "id": event.get("entryId"), "timestamp": event.get("timestamp")})
            if row:
                if event.get("async") is True:
                    if (removed := _clear_async_compaction_notice(record)) is not None:
                        dirty = min(dirty, removed)
                    record.async_compaction_running = False
                    record.async_compaction_event_id = ""
                    record.async_compaction_notice = None
                    record.messages.append(row)
                    transcript = True
                else:
                    found = next((i for i, message in enumerate(record.messages)
                        if message.get("compaction", {}).get("eventId") == event.get("eventId")), None)
                    if found is None:
                        record.messages.append(row)
                    else:
                        record.messages[found]["compaction"] = row["compaction"]
                        dirty = min(dirty, found)
                    record.compaction_running = event.get("state") == "running"
                    record.compaction_event_id = event.get("eventId", "") if record.compaction_running else ""
                    if not record.cancelled:
                        record.tool_status = "正在压缩上下文" if record.compaction_running else ""
                    transcript = True
        elif kind == "message" and event.get("role") == "assistant":
            if (start := _clear_network_activity(record)) is not None:
                dirty, transcript = min(dirty, start), True
            if event.get('error') or event.get('stopReason') == 'error': record.failed = True
            # Steering aborts one assistant response before continuing the turn.
            # Only an explicit desktop stop marks the whole turn cancelled.
            if record.messages and (record.messages[-1]["role"] == "assistant" and record.messages[-1].get("customType") != "umeko-compaction"):
                record.messages[-1].update(text=event.get("text") or event.get("error") or record.messages[-1]["text"], error=bool(event.get("error")), errorMessage=event.get("error") or "", stopReason=event.get("stopReason", ""))
                if event.get("timestamp"): record.messages[-1]["timestamp"] = event["timestamp"]
                if "thinking" in event:
                    record.messages[-1]["thinking"] = event["thinking"]
                    if event.get("thinkingSummary"):
                        record.messages[-1]["thinkingSummary"] = True
                transcript = True
        elif kind == "tool":
            tool_call_id = event.get("id") or event.get("toolCallId") or ""
            active_tools = _record_set(record, "active_tool_ids")
            if tool_call_id:
                if event.get("state") == "running":
                    active_tools.add(tool_call_id)
                elif event.get("state") in ("done", "error"):
                    active_tools.discard(tool_call_id)
            now_tool_running = bool(active_tools)
            if now_tool_running != getattr(record, "_recovery_tool_running", False):
                record._recovery_tool_running = now_tool_running
                recovery = getattr(self, "_task_recovery", None)
                if recovery is not None and self._is_recoverable_record(record):
                    recovery.update_state(record.id, session_key=getattr(record, "key", ""), tool_running=now_tool_running)
            if event.get("state") == "done" and event.get("name") in (
                    "mcp__umeko_database__add_data_file", "mcp__umeko_database__list_data",
                    "mcp__umeko_database__data_status"):
                if event["name"] == "mcp__umeko_database__add_data_file":
                    self.database.remember_table_import(record, event)
                self.database.refresh_session_sources(record)
            record.pet_activity = 'working'
            cleared_preparing = False
            if record.preparing_tools:
                matched_ids = {value for value in (event.get('id'), event.get('toolCallId')) if value}
                remaining = [tool for tool in record.preparing_tools if tool['id'] not in matched_ids]
                if len(remaining) == len(record.preparing_tools) and event.get('name'):
                    for idx, tool in enumerate(remaining):
                        if not tool.get('id') and tool.get('name') == event['name']:
                            remaining = remaining[:idx] + remaining[idx + 1:]
                            break
                if remaining != record.preparing_tools:
                    record.preparing_tools = remaining
                    cleared_preparing = True
            last_child_finished = False
            if isinstance(event.get("subagent"), dict):
                if not event["subagent"].get("resumeCall"):
                    was_active = getattr(record, "subagents_active", False)
                    self._subagents.merge(record, event["subagent"])
                    last_child_finished = was_active and not record.subagents_active
                previous = next((tool for message in record.messages for tool in message.get("tools", []) if tool["id"] == event["id"]), None)
                # Live progress belongs to the independent side pane. Keep the
                # main transcript card stable until its state changes.
                if previous and previous.get("state") == event["state"]:
                    if last_child_finished:
                        self._trim_after_subagent_event(record)
                    if cleared_preparing and visible:
                        self._publish_stream()
                    return
            if not record.cancelled:
                record.tool_status = event["name"] + (" · 运行中" if event["state"] == "running" else " · 失败" if event["state"] == "error" else " · 完成")
            found = next(((i, tool) for i in range(len(record.messages) - 1, -1, -1) for tool in record.messages[i].get("tools", []) if tool["id"] == event["id"]), None)
            tool = found[1] if found else None
            if found:
                dirty = found[0]
            if tool is None:
                if not record.messages or (record.messages[-1]["role"] != "assistant" or record.messages[-1].get("customType") == "umeko-compaction"):
                    record.messages.append({"role": "assistant", "text": "", "error": False})
                tool = tool_view(event["id"], event["name"], event.get("args", {}), record.workspace)
                record.messages[-1].setdefault("tools", []).append(tool)
            if isinstance(event.get("subagent"), dict):
                tool["subagent"] = dict(event["subagent"])
                if isinstance(event.get("args"), dict):
                    tool["arguments"] = dict(event["args"])
            tool["state"] = event["state"]
            if event['name'] in ('image_gen', 'voice_gen'):
                if event['state'] != 'running':
                    tool.pop('generationPending', None)
                elif event.get('generationPending') is True and not record.cancelled:
                    tool['generationPending'] = True
            if event['name'].startswith('mcp__') and isinstance(event.get('mcp'), dict):
                tool['mcp'] = event['mcp']
            if event['name'] == 'apply_patch' and event['state'] == 'done':
                tool['patchFiles'] = patch_files(event.get('patchFiles'))
            if isinstance(event.get('video'), dict):
                tool['video'] = dict(event['video'])
            if event['name'] == 'analyze_image' and isinstance(event.get('args'), dict):
                tool['arguments'] = dict(event['args'])
            if event.get("media"):
                tool["media"] = event["media"]
                if visible:
                    self._open_chatbox_previews(record, event)
            if event.get("result") is not None:
                tool["result"] = event["result"]
            if last_child_finished:
                self._trim_after_subagent_event(record)
            transcript = True
        elif kind == "network_retry":
            record.network_retry = event if event.get("active") and not record.cancelled else {}
            if visible:
                self.retryChanged.emit()
            start = record.network_activity_start
            retry_row = start is not None and start < len(record.messages) and record.messages[start].get('customType') == 'umeko-network-retry'
            if record.network_retry:
                if not retry_row:
                    if (cleared := _clear_network_activity(record)) is not None:
                        dirty = min(dirty, cleared)
                    start = record.network_activity_start = len(record.messages)
                    record.messages.append({'role': 'notice', 'text': '', 'error': False,
                                            'customType': 'umeko-network-retry', 'networkActivityTemporary': True})
                record.messages[start]['networkRetry'] = record.network_retry
                dirty, transcript = min(dirty, start), True
            elif retry_row:
                _clear_network_activity(record)
                dirty, transcript = min(dirty, start), True
            else:
                return
        elif kind == "gateway_continuation":
            if record.cancelled:
                return
            if (start := _clear_network_activity(record)) is not None:
                dirty = min(dirty, start)
            start = len(record.messages)
            if record.messages:
                last = record.messages[-1]
                if last.get('role') == 'assistant' and not last.get('tools') and (
                        (last.get('entryId') and last['entryId'] == event.get('targetId')) or
                        (last.get('timestamp') and last['timestamp'] == event.get('timestamp'))):
                    last['partialIncomplete'] = bool(last.get('text'))
                    last['networkActivityTemporary'] = True
                    start -= 1
            record.network_activity_start = start
            record.messages.append({'role': 'notice', 'text': '', 'error': False,
                                    'customType': 'umeko-gateway-continuation', 'networkActivityTemporary': True})
            dirty, transcript = min(dirty, start), True
        elif kind == "status":
            if not record.cancelled:
                record.tool_status = event["text"]
        elif kind == "notice":
            if visible and not (event.get("source") == "user_hook" and getattr(record, "terminal_owned", False)):
                self.toast.emit(event["message"])
        elif kind == "editor":
            record.draft = event["text"]
            if visible:
                self.editorText.emit(record.draft)
        elif kind == "ui_request_cleared":
            # Send-now, Ctrl+S and steering a queued item interrupt the turn
            # in Pi, which resolves the dialog shown here without an answer.
            if record.approval.get("id") == event.get("id"):
                self._clear_pi_approval(record)
        elif kind == "ui_request":
            host = getattr(getattr(self, '_desktop_plugins', None), '_host_services', None)
            if host and host._sessions is None and self.store.data['sessionMeta'].get(record.id, {}).get('pluginSession'):
                from .plugin_sessions import PluginSessions
                host._sessions = PluginSessions(host)
            service = getattr(host, '_sessions', None)
            if service and service.approval(record, event):
                return
            record.approval = event
            if visible and event.get("subagent"):
                self._subagents.flush_progress()
            recovery = getattr(self, "_task_recovery", None)
            if recovery is not None and self._is_recoverable_record(record):
                recovery.update_state(getattr(record, 'id', ''), session_key=getattr(record, 'key', ''), awaiting_approval=True)
            if visible:
                self.approvalChanged.emit()
            else:
                self.toast.emit(record.title + " · 等待你的确认")
        elif kind == "resources":
            self._update_pi_resources(record, event["resources"])
            return
        elif kind == "context_usage":
            record.context_usage = event.get("usage") or {}
            if visible:
                self.contextUsageChanged.emit()
            return
        elif kind == "error":
            record.failed = True
            message = event["message"]
            if record.action == "compact":
                marker = re.search(r'\[Umeko:[a-f0-9-]{36}\]', message)
                if marker:
                    from .provider_errors import diagnostic_notice
                    message = diagnostic_notice(message) + ' ' + marker[0]
                record.tool_status = ""
            elif record.messages and record.messages[-1].get('role') == 'assistant' and record.messages[-1].get("customType") != "umeko-compaction":
                record.messages[-1].update(text=record.messages[-1]['text'] or message, error=True, errorMessage=message)
                transcript = True
            if visible:
                self.toast.emit(message)
        elif kind == "state":
            record.search_leaf = event.get('leafId', '')
            self._record_info(record, event["session"])
            if event.get('indexedHistory'):
                # Keep the already visible live tail while its durable index is
                # prepared. The complete history never crosses into the UI.
                self._queue_transcript_index(record, event['indexedHistory'].get('leafId'), canonical=True)
            else:
                active = {record.compaction_event_id} if record.process and record.compaction_running else set()
                live = {identifier for identifier, row in record.subagents.items() if row.get("status") in ("queued", "running")} if record.process else set()
                record.messages = self._resolve_children(record, event["messages"], lambda message, counts: subagent_status(compaction_status(message, active), live, counts))
                _inject_async_compaction_notice(record)
                record.history, record.tree = [], event["tree"]
                record.live_revision += 1
                record.transcript, record.loaded = None, True
                # An indexed conversation can become non-paged after a Pi turn.
                # Keep the durable state observable without scanning streaming deltas.
                from .session_preview import SyncPreview
                record.sync_preview = SyncPreview.from_pi_state(record, event)
            if record.id and record.messages:
                from .session_timestamps import extract_messages_last_run_ms, normalize_epoch_ms
                msg_ts = extract_messages_last_run_ms(record.messages)
                if msg_ts > 0:
                    meta_entry = self.store.data["sessionMeta"].get(record.id)
                    if isinstance(meta_entry, dict) and msg_ts > normalize_epoch_ms(meta_entry.get("lastRunAt")):
                        meta_entry["lastRunAt"] = msg_ts
            if record.id and record.file:
                invalidate = getattr(self, "_invalidate_session_run_time", None)
                if callable(invalidate):
                    invalidate(record.id, record.file)
            self._update_pi_resources(record, event["resources"])
            self._subagents.sync(record)
            record.context_usage = event.get("contextUsage") or {}
            if visible:
                self.contextUsageChanged.emit()
            projects_before = len(self.store.data["projects"])
            if not record.global_agent and not record.cowork: self._merge_native_sessions(event.get("sessions", []))
            # A stale list captured by another process must not overwrite a live view.
            for live in self._pool.records.values():
                if live.id and (live.file or live.messages):
                    self._index_record(live)
            self.store.save()
            if record.cowork:
                self.store.save_sessions(self._sessions)
            else:
                self._save_session()
            if len(self.store.data["projects"]) != projects_before:
                self.changed.emit()
            transcript = True
        elif kind in ("done", "exit"):
            adopting = kind == "done" and event.get("adopting") is True
            if (start := _clear_network_activity(record)) is not None:
                dirty, transcript = min(dirty, start), True
            # Pi alone writes JSONL. Resolve an unfinished live transition here;
            # cold readers derive the same failure from its missing terminal entry.
            for index, row in enumerate(record.messages):
                resolved = compaction_status(row)
                if any(tool.get('generationPending') for tool in resolved.get('tools', ())):
                    resolved = {**resolved, 'tools': [
                        {**{key: value for key, value in tool.items() if key != 'generationPending'}, 'state': 'error'}
                        if tool.get('generationPending') else tool for tool in resolved['tools']
                    ]}
                if resolved is not row:
                    record.messages[index] = resolved
                    dirty = min(dirty, index)
                    transcript = True
            if record.compaction_running:
                record.failed = True
            record.compaction_running = False
            record.compaction_event_id = ""
            record.network_retry = {}
            if visible:
                self.retryChanged.emit()
            was_busy = record.busy
            was_cancelled = record.cancelled
            had_stop_token = bool(getattr(record, 'stop_token', ''))
            prompt_started = record.prompt_started
            user_stopped_exit = kind == 'exit' and event.get('stopped') is True
            if kind == 'exit' and had_stop_token and record.stop_state not in STOP_TERMINAL.values():
                record.stop_state = 'stop_failed'
                record.stop_detail = '未能确认剩余进程'
            long_running = prompt_started is not None and time.monotonic() - prompt_started > 180
            # Transition in-memory lifecycle state BEFORE any persistence or cleanup so
            # an OSError can never leave the record wedged in running/stopping.
            record.phase, record.tool_status = "idle", ""
            notify_finished = (was_busy and not record.global_agent and record.action in ("prompt", "staged-continue")
                               and not was_cancelled and record.id)
            record.prompt_started = None
            record.prompt_started_at = 0
            record.stop_token = ''
            record.stop_requested_at = 0.0
            record.optimistic_user = False
            record.optimistic_composer_prompt = False
            record.preparing_tools = []
            if getattr(record, 'active_tool_ids', None):
                record.active_tool_ids.clear()
            record._recovery_tool_running = False
            record._recovery_queued_cache = None
            if kind == 'exit' or not record.approval.get('subagent'):
                record.approval = {}
            if kind == 'exit' or was_cancelled or record.failed or had_stop_token:
                record.database_clarification = ''
            if kind == 'exit':
                record.ready = False
                record.prewarming = False
                record.warm_command = None
                record.pending_manual_title = ""
                record.previous_manual_title = ""
            if record.task_attempt:
                try:
                    self._task_records.end_turn(record, exited=kind == "exit")
                except OSError:
                    log.warning("Failed to finalize task record for session %s", record.id, exc_info=True)
            if notify_finished:
                # Save unread with the turn receipt unless this turn has no timer.
                self.store.data["sessionMeta"].setdefault(record.id, {})["unread"] = not (visible and self._chat_visible)
                if prompt_started is None:
                    try:
                        self.store.save()
                    except OSError:
                        log.warning("Failed to persist unread state for session %s", record.id, exc_info=True)
            self._finish_turn(record, failed=(kind == 'exit' and not user_stopped_exit),
                              cancelled=was_cancelled, started=prompt_started)
            contexts = getattr(getattr(self, "gateway", None), "generation_contexts", None)
            if contexts is not None:
                if kind == 'exit':
                    contexts.release_session(record.key)
                    record.generation_children.clear()
                    record.generation_context_id = ""
                elif not adopting:
                    record.update_generation_children(contexts, done=True)
            if getattr(record, 'database_turn_daemon', None) and not getattr(record, 'database_clarification', ''):
                try:
                    self.database.cleanup_documents(record)
                except OSError:
                    log.warning("Failed to clean up database documents for session %s", record.id, exc_info=True)
            if record.action != 'widget-record':
                self._settle_turn_inputs(record, kind, was_cancelled)
            legacy_pending, record.prompt_after_stop = getattr(record, 'prompt_after_stop', None), None
            pending_prompts = getattr(record, 'pending_prompts', None)
            if legacy_pending is not None and not pending_prompts:
                legacy_text, legacy_steering = legacy_pending[:2]
                legacy_fields = legacy_pending[2] if len(legacy_pending) > 2 and isinstance(legacy_pending[2], dict) else None
                _record_list(record, 'pending_prompts').append({
                    'id': 'pending:' + uuid.uuid4().hex,
                    'text': legacy_text,
                    'displayText': legacy_text,
                    'attachments': [],
                    'steering': bool(legacy_steering),
                    'native_steer': False,
                    'mode': 'steering' if legacy_steering else 'followUp',
                    'deferred': True,
                    'database_fields': dict(legacy_fields) if legacy_fields else None,
                })
                pending_prompts = record.pending_prompts
            if pending_prompts:
                if kind == 'exit' and not had_stop_token:
                    leftover_pending = list(pending_prompts)
                    pending_prompts.clear()
                    self._restore_pending_prompts(record, leftover_pending)
                elif not record.busy:
                    self._schedule_pending_prompts(record)
            self._apply_pending_selection(record)
            if kind == "done":
                self._subagents.process_ready(record)
                self._side_chat.process_ready(record)
            if kind == "exit":
                self._side_chat.process_exit(record)
                if (removed := _clear_async_compaction_notice(record)) is not None:
                    dirty, transcript = min(dirty, removed), True
                record.async_compaction_running = False
                record.async_compaction_event_id = ""
                record.async_compaction_notice = None
                for child in list(record.subagents.values()):
                    if child.get("status") in ("queued", "running"):
                        self._subagents.merge(record, {**child, "status": "stopped"})
                if was_busy and not user_stopped_exit:
                    record.failed = True
                    message = event.get("message") or "Pi 内核已退出，原生会话保存在本机"
                    if record.messages and record.messages[-1].get("role") == "assistant" and not record.messages[-1]["text"] and record.messages[-1].get("customType") != "umeko-compaction":
                        record.messages[-1].update(text=message, error=True)
                        transcript = True
                    if visible:
                        self.toast.emit(message)
            if notify_finished:
                self.taskFinished.emit(record.id, record.title, kind == 'done' and not record.failed, long_running)
            if visible:
                self.approvalChanged.emit()
            if not adopting:
                self._finish_idle_pool_cleanup(record, allow_unready_retire=(kind == "done"))
        else:
            return
        if transcript:
            record.body_dirty = True
            record.projection_dirty_from = min(dirty, record.projection_dirty_from) if record.projection_dirty_from is not None else dirty
        elif visible and kind in ('done', 'exit') and record.projection_dirty_from is None:
            # Status-only completion can reuse the projected prefix, just like streaming.
            record.projection_dirty_from = dirty
        if visible and kind in ("delta", "thinking_delta"):
            if not self._streaming_timer.isActive(): self._streaming_timer.start()
            return
        if visible:
            self._streaming_timer.stop()
        if visible or kind in ("ready", "session", "state", "done", "exit", "ui_request", "ui_request_cleared", "agent_run"):
            self.chatChanged.emit()
        if transcript and visible:
            self.transcriptChanged.emit()

    def _finish_idle_pool_cleanup(self, record, *, allow_unready_retire=False):
        if self._closing:
            return
        archived = self.store.data['sessionMeta'].get(record.id, {}).get('archived')
        if archived and record is not self._view and not self._pool.protected(record):
            self._pool._clear_body(record)
        elif (record.stale or (allow_unready_retire and not record.ready)) and not self._pool.protected(record):
            self._pool.retire(record)
            if record.mcp_reload_pending:
                record.mcp_reload_pending = False
                if record is self._view and record.model and not self._closing:
                    QTimer.singleShot(0, self, lambda: self.loadCapabilities() if self._view is record else None)
        self._pool.trim()
        if hasattr(self, '_browser_sessions'):
            self._browser_sessions.trim()

    def _cleanup_stop_queues_and_recovery(self, record, *, extra_restore=None):
        recovery = getattr(self, "_task_recovery", None)
        if recovery is not None:
            try:
                recovery.clear_session(getattr(record, "id", ""), session_key=getattr(record, "key", ""))
            except OSError:
                log.warning("Failed to clear task recovery while stopping session %s", record.id, exc_info=True)
        inflight_queue = getattr(record, "resume_inflight_queue", None)
        queued_inputs = getattr(record, "resume_queued_inputs", None)
        after_done = getattr(record, "resume_followup_after_done", None)
        pending_queue = getattr(record, "recovery_pending_queue", None)
        leftover = self._dedupe_queued_items((
            inflight_queue.values() if inflight_queue else (),
            queued_inputs or (),
            after_done or (),
            pending_queue or (),
        ))
        if queued_inputs:
            queued_inputs.clear()
        if after_done:
            after_done.clear()
        if inflight_queue:
            inflight_queue.clear()
        if pending_queue:
            pending_queue.clear()
        to_restore = [*(extra_restore or ()), *leftover]
        if to_restore:
            try:
                self._restore_queued(record, to_restore)
            except OSError:
                log.warning("Failed to restore queued inputs while stopping session %s", record.id, exc_info=True)

    def _rollback_unsent_optimistic_prompt(self, record):
        if not (getattr(record, "optimistic_user", False) and not record.ready
                and len(record.messages) >= 2
                and record.messages[-1].get("role") == "assistant"
                and not record.messages[-1].get("text")
                and not record.messages[-1].get("thinking")
                and not record.messages[-1].get("tools")
                and record.messages[-2].get("role") == "user"):
            record.optimistic_composer_prompt = False
            return None
        from_composer = bool(getattr(record, "optimistic_composer_prompt", False))
        unsent_prompt = record.messages[-2].get("text", "") if from_composer else None
        del record.messages[-2:]
        record.optimistic_user = False
        record.optimistic_composer_prompt = False
        record.body_dirty = True
        record.projection_dirty_from = len(record.messages)
        if record is self._view:
            self.transcriptChanged.emit()
        return unsent_prompt

    def _force_stop(self, record, token):
        if self._closing or not token or getattr(record, 'stop_token', '') != token:
            return
        if getattr(record, 'stop_state', '') not in STOP_TERMINAL.values():
            self._pool.event.emit(record, {'type': 'stop_state', 'state': 'timed_out', 'unconfirmed': True})
        self._pool.retire(record)
        self._pool.event.emit(record, {'type': 'exit', 'stopped': True})

    def _stop(self, record=None):
        record = record or self._view
        if record is self._view and not record.file and not record.process:
            self._cancel_pi_warmup()
            self._pool.discard_standby()
        if hasattr(self, '_browser_sessions'):
            self._browser_sessions.finish(record)
        pending = getattr(self, "_pending_pi_starts", None)
        waiting = bool(pending and any(item[0] is record for item in pending))
        # A second Stop click while already stopping escalates to force-stop once
        # past the accidental double-click window.
        if (not waiting and record.phase in ("running", "loading")
                and record.cancelled and getattr(record, "stop_token", "")):
            requested_at = getattr(record, "stop_requested_at", 0.0) or 0.0
            if requested_at <= 0.0 or (time.monotonic() - requested_at) >= FORCE_STOP_ESCALATION_GRACE_S:
                self._force_stop(record, record.stop_token)
            return
        if not (waiting or (record.phase in ("running", "loading") and not record.cancelled)):
            return
        if hasattr(self, "_titles"):
            self._titles.cancel(record)
        record.cancelled = True
        if hasattr(self, '_desktop_plugins'):
            self._desktop_plugins.bridge.discard_call_replies(record.key)
        record.preparing_tools = []
        if getattr(record, "active_tool_ids", None):
            record.active_tool_ids.clear()
        record._recovery_tool_running = False
        record._recovery_queued_cache = None

        pending_prompts = getattr(record, "pending_prompts", None)
        if pending_prompts:
            leftover_pending = list(pending_prompts)
            pending_prompts.clear()
            record.prompt_after_stop = None
            self._restore_pending_prompts(record, leftover_pending)

        if waiting or record.phase == "loading":
            if waiting:
                self._pending_pi_starts = [item for item in pending if item[0] is not record]
            record.warm_command = None
            record.stop_state = 'stopped'
            record.stop_token = ''
            record.stop_requested_at = 0.0
            record.tool_status = '正在停止'
            record.network_retry = {}
            self.retryChanged.emit()
            unsent_prompt = self._rollback_unsent_optimistic_prompt(record)
            if self._restore_unaccepted_submission(record):
                unsent_prompt = None
            self._cleanup_stop_queues_and_recovery(record, extra_restore=[unsent_prompt] if unsent_prompt else None)
            if not record.approval.get('subagent'):
                record.approval = {}
                self.approvalChanged.emit()
            if record.process:
                self._pool.retire(record)
            self._pool.event.emit(record, {'type': 'exit', 'stopped': True})
            return

        token = uuid.uuid4().hex
        record.stop_token = token
        record.stop_state = 'stop_requested'
        record.stop_requested_at = time.monotonic()
        record.tool_status = '正在停止'
        record.network_retry = {}
        self.retryChanged.emit()
        if (start := _clear_network_activity(record)) is not None:
            record.body_dirty = True
            previous = record.projection_dirty_from
            record.projection_dirty_from = min(start, previous) if previous is not None else start
            if record is self._view:
                self.transcriptChanged.emit()
        if not record.approval.get('subagent'):
            record.approval = {}
            self.approvalChanged.emit()
        self._pool.write(record, {"type": "abort"})
        QTimer.singleShot(STOP_RECEIPT_DEADLINE_MS, self, lambda tok=token, rec=record: self._force_stop(rec, tok))
        try:
            self._cleanup_stop_queues_and_recovery(record)
        finally:
            self.chatChanged.emit()
