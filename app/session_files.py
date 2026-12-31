"""User-visible session lifecycle; all transcript filesystem work is off-thread."""
import json
import os
import stat
import subprocess
import time
from pathlib import Path

from PySide6.QtCore import QObject, Property, QProcess, QTimer, QUrl, Signal, Slot
import shiboken6

from .pi_runtime import node_executable, CREATE_NO_WINDOW
from .legacy_history import is_history_only
from .filesystem_paths import filesystem_path


class SessionFiles(QObject):
    changed = Signal()
    failureChanged = Signal()

    def __init__(self, backend):
        super().__init__(backend)
        self.b = backend
        self.pending = set()
        self.deleted = set()
        self._busy = False
        self._failure = {}
        self._job = None
        self._native_files = {}
        self._native_pending = None
        self._native_timer = QTimer(self)
        self._native_timer.setInterval(5000)
        self._native_timer.timeout.connect(self._refresh_native_index)

    @Property(bool, notify=changed)
    def busy(self): return self._busy

    @Property('QVariantMap', notify=failureChanged)
    def failure(self): return self._failure

    @Slot()
    def dismissFailure(self):
        self._failure = {}
        self.failureChanged.emit()

    def fail(self, title, errors):
        self._failure = {'title': title, 'details': '\n\n'.join(
            (str(row.get('name', '')) + '\n' + str(row.get('error', '操作失败'))).strip()
            for row in errors[:20])}
        self.failureChanged.emit()

    def load_native_index(self):
        self._native_timer.start()
        self._refresh_native_index(full=True)

    @staticmethod
    def _row_version(row):
        return row.get('file'), row.get('workspace'), row.get('title'), row.get('fileModifiedAt')

    def _refresh_native_index(self, full=False):
        b = self.b
        if b._closing:
            self._native_timer.stop()
            return
        if self._native_pending is not None:
            return
        rows = {row['id']: self._row_version(row) for row in b._sessions}
        self._native_pending = rows, full
        known = {os.path.normcase(file) for file, *_ in rows.values() if file}
        active = {os.path.normcase(record.file) for record in b._pool.records.values() if record.process and record.file} & known
        directory = b.store.directory / 'pi/sessions'
        previous = self._native_files
        b._job('index', lambda: self._read_native_index(directory, previous, active))

    def _read_native_index(self, directory, previous, active):
        current, changed = {}, []
        try:
            entries = os.scandir(filesystem_path(directory))
        except FileNotFoundError:
            return current, []
        with entries:
            for entry in entries:
                if not entry.name.endswith('.jsonl'):
                    continue
                try:
                    info = entry.stat()
                except OSError:
                    continue
                if not stat.S_ISREG(info.st_mode):
                    continue
                version = (info.st_mtime_ns, info.st_size, info.st_ino)
                if os.path.normcase(directory / entry.name) in active:
                    # Keep only the version actually indexed. A write during
                    # the live session must still be read after retirement.
                    if previous.get(entry.name) == version:
                        current[entry.name] = version
                    continue
                current[entry.name] = version
                if previous.get(entry.name) != version:
                    changed.append(entry.name)
        if not changed:
            return current, []
        self.b._wait_for_startup_kernel_verification()
        if self.b._closing:
            return {}, []
        from .windows_job import run_managed
        result = run_managed([node_executable(), str(self.b.root / 'runtime/session-files.mjs'), '--list-sessions', str(directory)],
            input=json.dumps(changed), capture_output=True, text=True, encoding='utf-8', timeout=25, creationflags=CREATE_NO_WINDOW)
        if result.returncode:
            raise RuntimeError('原生会话索引暂时无法读取')
        output = json.loads(result.stdout)
        for name in output.get('retry', ()):
            current.pop(name, None)
        return current, output['sessions']

    def complete_native_index(self, result):
        request, self._native_pending = self._native_pending, None
        if not result['ok'] or request is None:
            return False
        before, full = request
        self._native_files, rows = result['value']
        b = self.b
        active = {record.id for record in b._pool.records.values() if record.process}
        pending = self.pending | b._management_jobs
        current = {row['id']: self._row_version(row) for row in b._sessions}
        for row in rows:
            if row['id'] in pending or row['id'] in active:
                self._native_files.pop(Path(row['file']).name, None)
        # A background read can finish after a rename, deletion or live state update.
        changed = [row for row in rows if row['id'] not in pending and row['id'] not in self.deleted and row['id'] not in active
                   and before.get(row['id']) == current.get(row['id'])
                   and (full or current.get(row['id']) != self._row_version(row))]
        if not changed:
            return False
        b._merge_native_sessions(changed)
        b.store.save()
        b._save_session()
        return True

    def _workspace(self, value):
        return self.b._project_workspace_key(value) if value else ''

    def _sessions(self, project):
        key = self._workspace(project['path'])
        return [dict(row) for row in self.b._sessions if not row.get('cowork') and self._workspace(row.get('workspace')) == key]

    @Slot(str, result='QVariantMap')
    def projectSummary(self, identifier):
        project = next((p for p in self.b.store.data['projects'] if p['id'] == identifier), None)
        if not project: return {}
        key = self._workspace(project['path'])
        running = any(self.b._pool.protected(record) for record in self.b._pool.records.values()
                      if self._workspace(record.workspace) == key)
        return {'count': len(self._sessions(project)), 'busy': running or self.busy}

    def _execute(self, payload):
        from .windows_job import run_managed
        result = run_managed([node_executable(), str(self.b.root/'runtime/session-files.mjs')],
            input=json.dumps(payload), capture_output=True, text=True, encoding='utf-8',
            timeout=180, creationflags=CREATE_NO_WINDOW)
        value = json.loads(result.stdout)
        if result.returncode or not value.get('ok'): raise RuntimeError(value.get('error', '会话文件操作失败'))
        return value

    def _database_workspace_changed(self, identifier, workspace, *, operation='move'):
        """Rebind Database project scope after a session filesystem move."""
        b = self.b
        database = getattr(b, 'database', None)
        if database is not None:
            database.workspace_changed(identifier, workspace)

    def _start(self, payload, context):
        self._busy = True
        self._job = (payload, context)
        self.changed.emit()
        self.b._job('session-files', lambda: self._execute(payload))

    @Slot(str, str)
    def importFiles(self, raw, project_id=''):
        if self.busy:
            self.b.toast.emit('请等待当前会话文件操作完成'); return
        project = next((p for p in self.b.store.data['projects'] if p['id'] == project_id), None)
        if project_id and project is None: return
        sources = []
        try:
            for value in json.loads(raw):
                url = QUrl(value)
                if not url.isLocalFile(): raise ValueError('仅支持本地 JSONL 会话文件')
                sources.append(url.toLocalFile())
            if not 1 <= len(sources) <= 20: raise ValueError('每次可导入 1–20 个会话文件')
        except (ValueError, TypeError) as error:
            self.fail('无法导入会话', [{'error': str(error)}]); return
        workspace = project['path'] if project else ''
        self._start({'operation': 'import', 'sources': sources,
            'profile': str(self.b.store.directory),
            'sessionDir': str(self.b.store.directory/'pi/sessions'),
            'cwd': workspace or str(self.b.store.default_workspace)}, {'workspace': workspace, 'project': project_id})

    @Slot(str, str, str)
    @Slot(str, str, str, str, bool)
    def transfer(self, identifier, project_id, operation, anchor='', after=False):
        b = self.b
        if operation not in ('move', 'clone') or self.busy:
            return
        session = next((row for row in b._sessions if row['id'] == identifier), None)
        project = next((row for row in b.store.data['projects'] if row['id'] == project_id), None)
        if not session or not project or session.get('cowork') or session.get('backend', 'pi') not in ('pi', '') or not session.get('file'):
            return
        source_workspace, target_workspace = session.get('workspace'), project['path']
        if self._workspace(source_workspace) == self._workspace(target_workspace):
            return
        record = b._pool.find(identifier)
        if identifier in b._management_jobs or record and (b._pool.protected(record) or getattr(record, "terminal_owned", False)):
            b.toast.emit('请等待会话结束后再移动或克隆')
            return
        context = {'project': project_id, 'session': dict(session)}
        if anchor:
            # Capture the user's drop order before the asynchronous transfer refreshes the catalog.
            siblings = tuple(b._project_session_ids.get(project_id, ()))
            if anchor not in siblings or b.showArchived or identifier in siblings:
                b.toast.emit('目标会话已变更，请重新拖动')
                return
            context.update(siblings=siblings, anchor=anchor, after=after)
        self._busy = True
        self.pending = {identifier}
        payload = {'operation': operation, 'profile': str(b.store.directory),
                   'session': {'id': identifier, 'file': session['file']}, 'cwd': target_workspace}
        self._job = (payload, context)
        self.changed.emit()
        b.chatChanged.emit()
        if operation == 'move':
            b._session_preview.cancel()
        processes = []
        if operation == 'move' and record and record.process:
            processes.append(record.process)
            b._pool.retire(record)
        self._after_processes_exit(processes, lambda: self._execute(payload),
                                   '会话进程尚未退出，未移动会话')

    def _complete_transfer(self, operation, context, value):
        b = self.b
        source = context['session']
        identifier = source['id']
        updated = {**source, **value['session']}
        project = next((row for row in b.store.data['projects'] if row['id'] == context['project']), None)
        metadata = b.store.data['sessionMeta']
        if operation == 'clone':
            copied = {key: item for key, item in metadata.get(identifier, {}).items()
                      if key in ('reasoningEffort', 'extensionModes', 'skillModes', 'blockedTools',
                                 'databaseEnabled')}
            if project and project.get('archived'):
                copied['archived'] = True
            metadata[updated['id']] = copied
            b._sessions.insert(0, updated)
        else:
            meta = metadata.setdefault(identifier, {})
            meta.pop('ungroupedImport', None)
            if project and project.get('archived'):
                meta['archived'] = True
            else:
                meta.pop('archived', None)
            row = next(row for row in b._sessions if row['id'] == identifier)
            self._apply_move(row, updated, context['project'])
            meta.pop('sidebarOrder', None)
        if project and context.get('anchor'):
            from .sidebar_model import insert_session
            insert_session(metadata, context['siblings'], updated['id'], context['anchor'], context['after'])
        if project:
            b._collapsed_projects.discard(project['id'])
        b.store.save()
        b.store.save_sessions(b._sessions)
        b.sessionGroup.refreshMembers()
        b.toast.emit('会话已克隆' if operation == 'clone' else '会话已移动')

    def _apply_move(self, row, updated, project_id):
        b = self.b
        b._clear_dangerous_approval(row['id'])
        invalidate = getattr(b, '_invalidate_session_run_time', None)
        row.update(updated)
        if callable(invalidate) and row.get('file'):
            invalidate(row['id'], row['file'])
        record = b._pool.find(row['id'])
        if record:
            record.workspace = updated['workspace']
            if record is b._view:
                b.store.data.update(workspace=record.workspace, activeProject=project_id)
        self._database_workspace_changed(row['id'], updated['workspace'], operation='move')

    @Slot(str, str)
    def moveProjectSessions(self, project_id, destination):
        if self.busy:
            return
        b = self.b
        projects = b.store.data['projects']
        source = next((p for p in projects if p['id'] == project_id), None)
        url = QUrl(destination)
        if not source or source.get('remotePath') or not url.isLocalFile():
            return
        try:
            path = Path(url.toLocalFile()).resolve(strict=True)
            cwd = str(path)
            if not path.is_dir() or self._workspace(cwd) == self._workspace(source['path']):
                raise ValueError('请选择另一个已有的本机目录')
            if any(p.get('remotePath') and self._workspace(p['path']) == self._workspace(cwd) for p in projects):
                raise ValueError('请选择本机项目目录')
        except (OSError, RuntimeError, ValueError) as error:
            self.fail('无法迁移项目会话', [{'error': str(error)}])
            return

        sessions = self._sessions(source)
        identifiers = {row['id'] for row in sessions}
        if not identifiers:
            return
        records = [r for r in b._pool.records.values() if r.id in identifiers]
        if identifiers & b._management_jobs or any(b._pool.protected(r) or getattr(r, "terminal_owned", False) for r in records):
            b.toast.emit('请等待会话任务结束后再迁移')
            return
        self._busy = True
        self.pending = identifiers
        self._job = ({'operation': 'move-project'}, {'cwd': cwd, 'archived': source.get('archived', False)})
        b._session_preview.cancel()
        processes = [r.process for r in records if r.process]
        for record in records:
            b._pool.retire(record)
        self.changed.emit()
        b.chatChanged.emit()

        def work():
            moved, errors = [], []
            for session in sessions:
                try:
                    if session.get('file') and session.get('backend', 'pi') in ('pi', ''):
                        payload = {'operation': 'move', 'profile': str(b.store.directory),
                                   'session': {'id': session['id'], 'file': session['file']}, 'cwd': cwd}
                        moved.append(self._execute(payload)['session'])
                    else:
                        # Legacy transcripts and stored snapshots have no Pi header to rewrite.
                        if not path.is_dir():
                            raise OSError('目标工作目录不存在')
                        moved.append({'id': session['id'], 'workspace': cwd})
                except Exception as error:
                    errors.append({'name': session.get('title') or session['id'], 'error': str(error)})
            return {'sessions': moved, 'errors': errors}

        self._after_processes_exit(processes, work, '会话进程尚未退出，未迁移会话')

    def _complete_project_move(self, context, value):
        b = self.b
        moved = {session['id']: session for session in value['sessions']}
        if moved:
            target = b._ensure_project(context['cwd'], reopen=True)
            metadata = b.store.data['sessionMeta']
            for row in b._sessions:
                if row['id'] in moved:
                    meta = metadata.setdefault(row['id'], {})
                    meta.pop('ungroupedImport', None)
                    if context['archived'] or target.get('archived'):
                        meta['archived'] = True
                    self._apply_move(row, moved[row['id']], target['id'])
            b._collapsed_projects.discard(target['id'])
            b.store.save()
            b.store.save_sessions(b._sessions)
            b.sessionGroup.refreshMembers()
        if value['errors']:
            self.fail('部分会话未能迁移' if moved else '无法迁移项目会话', value['errors'])
        else:
            b.toast.emit('项目会话已迁移')

    def _after_processes_exit(self, processes, work, failure, before_start=None):
        started = time.monotonic()

        def drained():
            alive = [process for process in processes
                     if shiboken6.isValid(process) and process.state() != QProcess.NotRunning]
            if alive and time.monotonic() - started < 15:
                QTimer.singleShot(30, drained)
            elif alive:
                self.complete({'ok': False, 'value': failure})
            else:
                if before_start:
                    before_start()
                self.b._job('session-files', work)

        drained()

    @Slot(str)
    def deleteSession(self, identifier):
        self.delete_session(identifier)

    def delete_session(self, identifier, finished=None, *, replace_current=None):
        session = next((dict(s) for s in self.b._sessions if s['id'] == identifier), None)
        if session is None and finished is not None:
            record = self.b._pool.find(identifier)
            if record is not None and getattr(record, "terminal_owned", False):
                session = {'id': identifier, 'file': record.file}
        if session is not None:
            self._delete([session], '', finished=finished, replace_current=replace_current)
        elif finished is not None:
            finished(None)

    @Slot(str)
    def deleteProject(self, identifier, *, clear_only=False):
        project = next((p for p in self.b.store.data['projects'] if p['id'] == identifier), None)
        if project:
            self._delete(self._sessions(project), identifier, clear_only=clear_only)

    @Slot(str)
    def clearProjectSessions(self, identifier):
        self.deleteProject(identifier, clear_only=True)

    @Slot(str, result='QVariantMap')
    def coworkSummary(self, identifier):
        ids = {session['id'] for session in self.b._sessions if session.get('cowork') == identifier}
        running = any(self.b._pool.protected(record) for record in self.b._pool.records.values() if record.cowork == identifier)
        return {'count': len(ids), 'busy': self.busy or running or bool(ids & self.b._management_jobs)}

    @Slot(str)
    def deleteCoworker(self, identifier):
        if identifier in self.b.cowork.profiles:
            sessions = [dict(row) for row in self.b._sessions if row.get('cowork') == identifier]
            self._delete(sessions, '', identifier)

    def _delete(self, sessions, project_id, cowork_id='', *, finished=None, replace_current=None, clear_only=False):
        reject = finished if finished is not None else self.b.toast.emit
        if self.busy:
            reject('请等待当前会话文件操作完成'); return
        b = self.b
        ids = {s['id'] for s in sessions}
        project = next((p for p in b.store.data['projects'] if p['id'] == project_id), None)
        key = self._workspace(project['path']) if project else None
        records = [r for r in b._pool.records.values() if r.id in ids or
                   (cowork_id and r.cowork == cowork_id and not getattr(r, 'cowork_builder', '')) or
                   key is not None and not r.cowork and self._workspace(r.workspace) == key]
        # The shared builder belongs to the role. Keep its history and draft when an instance is removed.
        if cowork_id and any(getattr(r, 'cowork_builder', '') and r.cowork == cowork_id and b._pool.protected(r)
                             for r in b._pool.records.values()):
            reject('此实例或搭建会话仍有任务运行，请先停止任务'); return
        if any(b._pool.protected(r, side=False) for r in records) or ids & b._management_jobs:
            reject('此会话或项目仍有任务运行，请先停止任务'); return
        self._busy = True
        self.pending = ids | {record.id for record in records}
        self.changed.emit()
        processes = [r.process for r in records if r.process]
        # Close search/index writers before purging their plaintext projections.
        b._session_preview.cancel()
        b._chat_search.clear()
        search = b._chat_search.retire()
        if search: processes.append(search)
        b._subagents.forget(records)
        b._side_chat.forget(records)
        for record in records:
            b._titles.cancel(record)
            b._pool.retire(record)
        payload = {'operation': 'delete', 'profile': str(b.store.directory), 'sessions': sessions}
        if cowork_id:
            payload['cowork'] = cowork_id
            payload['profile'] = str(b.cowork.root.parent)
        if project:
            payload['workspace'] = project['path']
            default_workspace = str(b.store.default_workspace)
            if key == self._workspace(default_workspace):
                excluded = {sid for sid, meta in b.store.data['sessionMeta'].items() if meta.get('ungroupedImport')}
                excluded.update(row['id'] for row in b._sessions
                                if b._ungrouped_import(row['id'], default_workspace, row.get('workspace')))
                payload['excludedSessionIds'] = sorted(excluded)
        self._job = (payload, {'project': project_id, 'cowork': cowork_id, 'clear_only': clear_only,
                               'records': records, 'finished': finished, 'replace_current': replace_current})
        def work():
            from .side_chat import side_chat_file
            database = getattr(b, 'database', None)
            database_keys = {
                session.get('id'): b.store.data.get('sessionMeta', {}).get(session.get('id'), {}).get('dataQaId', '')
                for session in sessions
            }
            for session in sessions:
                if session.get('file') and not is_history_only(session):
                    side_chat_file(session['file']).unlink(missing_ok=True)
            result = self._execute(payload)
            # Runtime cleanup covers Pi-owned files. Keep the per-session trace
            # sidecar in the same lifecycle even when deleting an old project
            # or a session whose transcript was already missing.
            deleted_ids = {row.get('id') for row in result.get('deleted', []) if isinstance(row, dict)}
            for session in sessions:
                if session.get('id') not in deleted_ids:
                    continue
                file_name = session.get('file')
                if file_name:
                    try:
                        transcript = Path(file_name)
                        if transcript.name:
                            transcript.with_name(transcript.stem + '.database-traces.json').unlink(missing_ok=True)
                    except (OSError, ValueError):
                        pass
                purge_session = getattr(database, 'purge_session', None) if database is not None else None
                if purge_session is not None:
                    purge_session(session.get('id'), database_keys.get(session.get('id'), ''))
            if (b.store.directory/'tasks.sqlite3').is_file():
                from .task_records import TaskStore
                TaskStore(b.store.directory/'tasks.sqlite3').erase_sessions({row['id'] for row in result['deleted']})
            return result

        def start_after_exit():
            if search and shiboken6.isValid(search):
                search.deleteLater()

        self._after_processes_exit(processes, work, '会话进程尚未退出，未删除会话数据', start_after_exit)

    def complete(self, result):
        if not self._job: return
        payload, context = self._job
        b = self.b
        operation = payload['operation']
        finished = context.get('finished')
        if operation == 'purge-index':
            value = context['result']
            if not result['ok']:
                value['errors'].append({'error': str(result['value'])})
            self._finish_delete(context, value)
            return
        if operation != 'delete' or not result['ok']:
            self._end_job()
        if not result['ok']:
            title = {'move': '无法移动会话', 'clone': '无法克隆会话', 'move-project': '无法迁移项目会话',
                     'import': '无法导入会话', 'delete': '会话未能完全删除'}[operation]
            if operation == 'delete':
                b._subagents.restore_forgotten_view(context['records'])
            self.fail(title, [{'error': str(result['value'])}])
            b.chatChanged.emit()
            if finished is not None:
                finished(str(result['value']) or 'Session deletion failed')
            return
        value = result['value']
        if operation in ('move', 'clone'):
            self._complete_transfer(operation, context, value)
            b.changed.emit()
            b.chatChanged.emit()
            return
        if operation == 'move-project':
            self._complete_project_move(context, value)
            b.changed.emit()
            b.chatChanged.emit()
            return
        if operation == 'import':
            for session in value['sessions']:
                session['workspace'] = context['workspace']
                b._sessions.insert(0, session)
                project = next((p for p in b.store.data['projects'] if p['id'] == context['project']), None)
                if project and project.get('archived'):
                    b.store.data['sessionMeta'][session['id']] = {'archived': True}
                if not context['project']:
                    b.store.data['sessionMeta'].setdefault(session['id'], {})['ungroupedImport'] = True
            if value['sessions']:
                b.store.save()
                b.store.save_sessions(b._sessions)
                b.toast.emit('会话导入成功')
        else:
            ids = {row['id'] for row in value['deleted']}
            clear_current = b._view.id in ids or bool(context['project'] and not value['errors'] and b.store.data['activeProject'] == context['project'])
            self.deleted.update(ids)
            draft_cache = getattr(b, "_draft_cache", None)
            if draft_cache is not None:
                for identifier in ids:
                    draft_cache.delete_owner(identifier)
            b.quoteMem.clear_injections(ids)
            if getattr(b, '_task_recovery', None) is not None:
                b._task_recovery.clear_sessions(ids)
            b._desktop_plugins.global_agents.forget_sessions(ids, [record.key for record in context['records']])
            b._sessions = [row for row in b._sessions if row['id'] not in ids]
            if getattr(b, '_session_group', None):
                b._session_group.remove_deleted(ids)
            for identifier in ids:
                b.store.data['sessionMeta'].pop(identifier, None)
                invalidate = getattr(b, '_invalidate_session_run_time', None)
                if callable(invalidate):
                    invalidate(identifier, drop_cached=True)
            for record in context['records']:
                if record.id in ids or not value['errors'] and (not record.id or context['cowork']):
                    record.draft_deleted = True
                    if draft_cache is not None and not record.id and record.draft_scope:
                        draft_cache.delete_scope(record.draft_scope)
                    b._conversation_views.discard(record.key)
                    b._pool._clear_body(record)
                    record.messages, record.history, record.tree = [], [], []
                    record.attachments, record.queue, record.subagents = [], [], {}
                    from .remote_attachments import cancel_removed
                    cancel_removed(b)
                    record.draft, record.transcript = '', None
                    record.loaded, record.body_bytes = False, 0
                    b.browserSessions.release(record.key)
                    b._pool.records.pop(record.key, None)
                    for workspace, draft in list(b._project_drafts.items()):
                        if draft is record: b._project_drafts.pop(workspace, None)
            project_id = context['project']
            if project_id and not context['clear_only'] and not value['errors']:
                b.store.data['projects'] = [p for p in b.store.data['projects'] if p['id'] != project_id]
                if project_id not in b.store.data['removedProjects']: b.store.data['removedProjects'].append(project_id)
            cowork = context['cowork']
            if cowork and not value['errors']:
                try:
                    b.cowork.remove_instance(cowork)
                except OSError as error:
                    value['errors'].append({'error': str(error)})
            if clear_current and (not cowork or value['errors']):
                if b._view.id in ids: b._view.id = ''
                if project_id: b.store.data.update(activeProject='', workspace='')
                (context.get('replace_current') or b._clear_current)()
            elif value['errors']:
                b._subagents.restore_forgotten_view(record for record in context['records'] if record.id not in ids)
            b.store.save()
            b.store.save_sessions(b._sessions)
            b._task_records.changed.emit()
            # The navigator and live delegates can still read SQLite until the
            # old model is detached. Only purge successful deletions, off-thread.
            files = [s['file'] for s in payload['sessions']
                     if s['id'] in ids and s.get('file') and not is_history_only(s)]
            if files:
                def purge():
                    for file in files:
                        b.transcripts.discard(file)
                self._job = ({'operation': 'purge-index'}, {**context, 'result': value})
                b._job('session-files', purge)
            else:
                self._finish_delete(context, value)
            return
        if value['errors']:
            self.fail('无法导入会话', value['errors'])
        b.changed.emit()
        b.chatChanged.emit()

    def _end_job(self):
        self._job = None
        self._busy = False
        self.pending.clear()
        self.changed.emit()

    def _finish_delete(self, context, value):
        self._end_job()
        b = self.b
        finished = context.get('finished')
        if value['errors']:
            self.fail('会话未能完全删除', value['errors'])
        elif context['clear_only']:
            b.toast.emit('项目会话已清空')
        else:
            b.toast.emit('Coworker 实例及会话已删除' if context['cowork'] else '项目及会话数据已删除' if context['project'] else '会话及数据已删除')
        b.changed.emit()
        b.chatChanged.emit()
        if finished is not None:
            finished((value['errors'][0].get('error') or 'Session deletion failed') if value['errors'] else None)
