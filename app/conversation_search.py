"""Virtualized results from the shared, cancellable ripgrep worker."""
import json
import os
import uuid
import time
from pathlib import Path
from PySide6.QtCore import QAbstractListModel, QModelIndex, Qt, Property, Signal, Slot, QProcess, QProcessEnvironment, QTimer
from .pi_runtime import node_executable


class ConversationSearch(QAbstractListModel):
    IDLE_MS = 60_000
    CLOSED_IDLE_MS = 8_000
    changed = Signal()
    jumpReady = Signal(int, str)

    def __init__(self, controller):
        super().__init__(controller)
        self.controller = controller
        self._query = self._phase = self._error = ''
        self._busy = self._limit = False
        self._count = self._skipped = self._generation = 0
        self._groups, self._flat = [], []
        self._projects = {}
        self._worker, self._buffer = None, b''
        self._stopping = False
        self._pending = None
        self._retry = None
        self._retry_on_exit = False
        self._idle = QTimer(self)
        self._idle.setSingleShot(True)
        self._idle.setTimerType(Qt.PreciseTimer)
        self._idle.setInterval(self.IDLE_MS)
        self._idle.timeout.connect(self._reap)
        self._kill_timer = QTimer(self)
        self._kill_timer.setSingleShot(True)
        self._kill_timer.timeout.connect(self._kill_stopping_worker)
        self._pump = QTimer(self)
        self._pump.setSingleShot(True)
        self._pump.timeout.connect(self._drain)
        self._jump_token = -1000000
        self._jump = None
        controller.sessionPreview.ready.connect(self._prepared)

    query = Property(str, lambda self: self._query, notify=changed)
    phase = Property(str, lambda self: self._phase, notify=changed)
    error = Property(str, lambda self: self._error, notify=changed)
    busy = Property(bool, lambda self: self._busy, notify=changed)
    limitHit = Property(bool, lambda self: self._limit, notify=changed)
    count = Property(int, lambda self: self._count, notify=changed)
    skipped = Property(int, lambda self: self._skipped, notify=changed)
    conversationCount = Property(int, lambda self: len(self._groups), notify=changed)

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._flat)

    def roleNames(self):
        return {Qt.UserRole + 1: b'modelData'}

    def data(self, index, role=Qt.DisplayRole):
        return self.item(index.row()) if index.isValid() and role == Qt.UserRole + 1 else None

    @Slot(int, result='QVariantMap')
    def item(self, row):
        if not 0 <= row < len(self._flat):
            return {}
        group, hit = self._flat[row]
        value = self._groups[group]
        if hit >= 0:
            return {**value['hits'][hit], 'kind': 'match'}
        return {'kind': 'session', 'sessionId': value['id'], 'title': value['title'],
                'count': len(value['hits']), 'collapsed': value['collapsed'],
                **self._projects.get(value['id'], {})}

    def _rebuild(self):
        self.beginResetModel()
        self._flat = [(group, hit) for group, value in enumerate(self._groups)
                      for hit in [-1, *(range(len(value['hits'])) if not value['collapsed'] else ())]]
        self.endResetModel()

    @Slot(str)
    def toggle(self, session_id):
        for group in self._groups:
            if group['id'] == session_id:
                group['collapsed'] = not group['collapsed']
                self._rebuild()
                return

    @Slot()
    def collapseAll(self):
        expand = bool(self._groups) and all(group['collapsed'] for group in self._groups)
        for group in self._groups:
            group['collapsed'] = not expand
        self._rebuild()

    def _add(self, items):
        batches = {}
        for item in items:
            batches.setdefault(item['sessionId'], []).append(item)
        for session_id, hits in batches.items():
            group = next((i for i, value in enumerate(self._groups) if value['id'] == session_id), len(self._groups))
            if group == len(self._groups):
                title = hits[0]['title']
                group = next((i for i, value in enumerate(self._groups) if value['title'].casefold() > title.casefold()), len(self._groups))
                at = len(self._flat) if group == len(self._groups) else self._flat.index((group, -1))
                self.beginInsertRows(QModelIndex(), at, at)
                self._flat = [(g + (g >= group), h) for g, h in self._flat]
                self._groups.insert(group, {'id': session_id, 'title': title, 'hits': [], 'collapsed': False})
                self._flat.insert(at, (group, -1))
                self.endInsertRows()
            value = self._groups[group]
            header = self._flat.index((group, -1))
            start = len(value['hits'])
            if value['collapsed']:
                value['hits'].extend(hits)
            else:
                at = header + 1 + start
                self.beginInsertRows(QModelIndex(), at, at + len(hits) - 1)
                value['hits'].extend(hits)
                self._flat[at:at] = [(group, start + i) for i in range(len(hits))]
                self.endInsertRows()
            self.dataChanged.emit(self.index(header), self.index(header), [Qt.UserRole + 1])
            self._count += len(hits)

    def _write(self, job):
        worker = self._worker
        data = (json.dumps(job, ensure_ascii=False, separators=(',', ':')) + '\n').encode()
        try:
            if worker.write(data) == len(data):
                return
        except OSError:
            pass
        if worker is self._worker:
            self._pipe_failed()

    def _pipe_failed(self):
        self._retry_on_exit = True
        self._stopping = True
        self._worker.kill()

    def _submit(self, job, *, retry=False):
        self._idle.stop()
        if self._stopping:
            # EOF cannot be undone. Wait for the previous cache writer to exit.
            self._pending = job
            return
        # A reused child can already be dead before Qt delivers finished().
        # On a new child only a pipe failure warrants retrying, never a loop.
        self._retry_on_exit = self._worker is not None
        if self._start():
            self._retry = None if retry else job
            self._write(job)

    def observe_panel(self, window):
        def visibility_changed():
            # Changing an active QTimer interval restarts it. An inactive one
            # stays stopped until done/error, including cancellation's ACK.
            visible = window.property('searchVisible')
            self._idle.setInterval(self.IDLE_MS if visible else self.CLOSED_IDLE_MS)

        window.searchVisibleChanged.connect(visibility_changed)
        visibility_changed()

    def _reap(self):
        worker = self._worker
        if worker and not self._busy and not self._stopping:
            self._stopping = True
            # A stuck helper must not strand a query queued during shutdown.
            self._kill_timer.start(1000)
            worker.closeWriteChannel()

    def _kill_stopping_worker(self):
        if self._stopping and self._worker:
            self._worker.kill()

    def _start(self):
        if self._worker:
            return True
        try:
            program = node_executable()
        except RuntimeError as error:
            self._error, self._busy = str(error), False
            self.changed.emit()
            return False
        from .windows_job import manage_qprocess
        process = self._worker = manage_qprocess(QProcess(self))
        self._buffer = b''
        env = QProcessEnvironment.systemEnvironment()
        env.remove('NODE_OPTIONS'); env.remove('NODE_PATH')
        process.setProcessEnvironment(env)
        process.setProgram(program)
        process.setArguments([str(self.controller.root / 'runtime/conversation-search.mjs')])
        process.readyReadStandardOutput.connect(self._read)
        process.readyReadStandardError.connect(process.readAllStandardError)
        process.errorOccurred.connect(self._process_error)
        process.finished.connect(self._finished)
        process.start()
        return self._worker is process

    def _process_error(self, error):
        if error == QProcess.FailedToStart:  # No finished signal in this case.
            self._finished()
        elif error in (QProcess.ReadError, QProcess.WriteError) and self.sender() is self._worker:
            self._pipe_failed()

    def _finished(self):
        process = self.sender()
        if self._worker is not process:
            return
        self._idle.stop()
        self._kill_timer.stop()
        self._pump.stop()
        self._worker, self._buffer = None, b''
        self._stopping = False
        process.deleteLater()
        job = self._pending
        retry = self._retry if self._retry_on_exit else None
        self._pending = self._retry = None
        if job is not None:
            self._submit(job)
        elif retry is not None:
            self._submit(retry, retry=True)
        elif self._busy:
            self._busy, self._error = False, '本地搜索进程已退出，请重试'
            self.changed.emit()

    def _read(self):
        process = self.sender()
        if process is not self._worker or self._stopping:
            return
        self._buffer += bytes(process.readAllStandardOutput())
        if not self._pump.isActive(): self._pump.start(0)

    def _drain(self):
        until, batches = time.monotonic() + 0.006, 0
        while b'\n' in self._buffer and batches < 4 and time.monotonic() < until:
            batches += 1
            line, self._buffer = self._buffer.split(b'\n', 1)
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get('id') != self._generation:
                continue
            self._retry = None
            kind = event.get('type')
            if kind in ('done', 'error'):
                self._idle.start()
            if not self._busy:
                continue
            if kind == 'matches': self._add(event['items'])
            elif kind in ('preparing', 'searching'): self._phase = kind
            elif kind == 'source_error': self._skipped += 1
            elif kind == 'done':
                self._busy, self._phase = False, 'done'
                self._limit, self._skipped = bool(event.get('limitHit')), event.get('skipped', 0)
            elif kind == 'error': self._busy, self._phase, self._error = False, 'error', event.get('message', '')
            self.changed.emit()
        if b'\n' in self._buffer: self._pump.start(8)

    @Slot()
    def cancel(self):
        if self._busy:
            self._generation += 1
            self._pending = self._retry = None
            if self._worker and not self._stopping:
                # serve() drops cancelled output. An empty replacement aborts
                # the old job and replies done only after its files are released.
                self._write({'type': 'search', 'id': self._generation, 'query': ''})
        self._busy, self._phase = False, 'stopped'
        self.changed.emit()

    @Slot()
    def clear(self):
        self.cancel()
        self._query = self._error = self._phase = ''
        self._count = self._skipped = 0
        self._limit = False
        self.beginResetModel(); self._groups.clear(); self._flat.clear(); self._projects.clear(); self.endResetModel()
        self.changed.emit()

    @Slot(str, 'QVariantMap')
    def search(self, text, options):
        self.clear()
        self._query = text
        if not text.strip(): self.changed.emit(); return
        controller = self.controller
        # Global means all projects in the current mode. Cowork's launcher
        # supplies its own set of instances, including on the empty home view.
        scope = options.get('scope', 'global')
        cowork = controller.cowork.active
        instances = controller.cowork.profiles if cowork else None
        project_only = not cowork and scope == 'project'
        if project_only:
            current = controller._project_workspace_key(controller._view.workspace)
        show_projects = not cowork and scope == 'global'
        if show_projects:
            names = {os.path.normcase(p['path']): p.get('name') for p in controller.store.data['projects']
                     if isinstance(p, dict) and isinstance(p.get('path'), str)}
        include = [term.strip().casefold() for term in options.get('include', '').split(',') if term.strip()]
        exclude = [term.strip().casefold() for term in options.get('exclude', '').split(',') if term.strip()]
        sources = []
        projects = {}
        workspace_keys = {}
        for saved in controller._sessions:
            if scope == 'session' and saved['id'] != controller._view.id:
                continue
            if cowork:
                if saved.get('cowork') not in instances: continue
            elif saved.get('cowork'):
                continue
            workspace = saved.get('workspace') or ''
            if project_only:
                if workspace not in workspace_keys:
                    workspace_keys[workspace] = controller._project_workspace_key(workspace)
                if workspace_keys[workspace] != current:
                    continue
            title = saved['title'].casefold() if include or exclude else ''
            if include and not any(term in title for term in include) or any(term in title for term in exclude): continue
            session = dict(id=saved['id'], title=saved['title'], file=saved.get('file', ''), workspace=workspace)
            if show_projects:
                if workspace not in projects:
                    name = names.get(os.path.normcase(workspace)) or Path(workspace).name or workspace
                    projects[workspace] = {'projectName': name, 'workspace': workspace}
                self._projects[saved['id']] = projects[workspace]
            record = controller._pool.find(saved['id'])
            if record:
                session['leaf'] = record.search_leaf
                live = []
                for i, row in enumerate(record.messages):
                    if row.get('entryId') or not row.get('text'): continue
                    if '_searchId' not in row:
                        row['_searchId'] = 'live:' + record.key + ':' + uuid.uuid4().hex
                    live.append({'entryId': row['_searchId'], 'text': row['text'], 'role': row['role'], 'timestamp': row.get('timestamp'), 'sourceIndex': i})
                session['live'] = live
            sources.append(session)
        rg = controller.root / 'runtime/releases/coding-1.5.2/bin' / ('rg.exe' if os.name == 'nt' else 'rg')
        if not rg.is_file():
            self._busy, self._error = False, '未找到内置 ripgrep，请修复客户端安装'
            self.changed.emit(); return
        self._generation += 1
        self._busy, self._phase = True, 'preparing'
        self._submit({'type': 'search', 'id': self._generation, 'query': text, 'options': options,
                      'cache': str(controller.store.directory / 'cache/conversation-search-v1'),
                      'rg': str(rg), 'sessions': sources, 'maxResults': 20000})
        self.changed.emit()

    @Slot(int)
    def open(self, row):
        hit = self.item(row)
        if hit.get('kind') != 'match': return
        self._jump_token -= 1
        self._jump = None
        if hit.get('file') and not Path(hit['file']).is_file():
            self.controller.toast.emit('原消息已不可用，请刷新搜索'); self.jumpReady.emit(-1, ''); return
        self._jump = hit
        record = self.controller._pool.find(hit['sessionId'])
        if record and record.loaded and not (record.transcript and record.transcript.partial):
            self._finish_jump()
        else:
            self.controller.sessionPreview.prepare(hit['sessionId'], self._jump_token, recent=False)

    def _prepared(self, token, ok):
        if token != self._jump_token or not self._jump: return
        if ok and self.controller.sessionPreview.activate_read_only(token): self._finish_jump()
        else: self._jump = None; self.jumpReady.emit(-1, '')

    def _finish_jump(self):
        hit, self._jump = self._jump, None
        record = self.controller._pool.find(hit['sessionId'])
        if record is None:
            self.controller.toast.emit('原消息已不可用，请刷新搜索'); self.jumpReady.emit(-1, ''); return
        # A cold read-only preview already activated the destination.
        if self.controller._view is not record:
            self.controller._activate(record)
        target = self.controller._chat_model.row_for_entry(hit['entryId'])
        if target < 0: self.controller.toast.emit('原消息已不可用，请刷新搜索')
        else: self.controller._chat_model.requestRange(target, target)
        self.jumpReady.emit(target, hit['entryId'])

    def _reset_worker(self):
        self._idle.stop()
        self._kill_timer.stop()
        self._pump.stop()
        self._buffer = b''
        self._pending = self._retry = None
        self._busy = False

    def retire(self):
        """Stop a cache writer without waiting on the GUI thread."""
        self._reset_worker()
        worker = self._worker
        if worker:
            self._stopping = True
            worker.kill()
        return worker

    def close(self):
        self._reset_worker()
        if self._worker:
            worker, self._worker = self._worker, None
            worker.blockSignals(True)
            if not self._stopping:
                worker.closeWriteChannel()
            self._stopping = False
            if not worker.waitForFinished(1000): worker.kill(); worker.waitForFinished(1000)
            worker.deleteLater()
