"""Project configuration of a remote workspace, read from and written to the server.

A remote project's local working directory is a mirror folder. Its Skills,
instruction files, ``.pi/settings.json``, prompt templates and ``.pi/mcp.json``
live on the server; ``runtime/remote-project-resources.mjs`` reads them through
the desktop remote service. Every call here that reaches the server blocks, so
slots hand it to ``RemoteRequests`` (worker thread, request id, session key) and
the UI only applies the answer it is still waiting for.

Project MCP servers configured on the server are never started on this computer.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import PurePath

from PySide6.QtCore import QObject, Property, Signal, Slot

from . import remote_paths
from .remote_requests import RemoteRequests

EMPTY_MCP = '{\n  "mcpServers": {}\n}'


def _image_name(name) -> bool:
    """Same suffixes the chat treats as images (group_chat.IMAGE_SUFFIXES)."""
    from .group_chat import IMAGE_SUFFIXES
    return PurePath(str(name or '')).suffix.lower() in IMAGE_SUFFIXES


def remote_project(backend, record):
    """The remote project of ``record``, or ``None`` (also for hosts without remote support)."""
    config = getattr(backend, 'remoteProjectConfig', None)
    return config.remote_for(record) if config is not None and not getattr(record, 'cowork', '') else None


def same_mcp(text, data) -> bool:
    """The server file already holds ``data`` (same JSON value, whatever its layout)."""
    try:
        return json.loads(text) == data
    except ValueError:
        return False


class RemoteProjectConfig(QObject):
    changed = Signal()
    #: requestId, sessionKey, {ok, text, path, display, error}
    mcpLoaded = Signal(str, str, 'QVariantMap')
    #: requestId, sessionKey, {ok, display, error}
    mcpSaved = Signal(str, str, 'QVariantMap')
    # Same freshness as the slash menu's Skill list (slash_commands.SlashCommands.CACHE_SECONDS).
    CACHE_SECONDS = 30
    # The remote service call waits for the connection, then reads several files.
    TIMEOUT = 90.0

    def __init__(self, backend):
        super().__init__(backend)
        self.b = backend
        self._cache: dict[tuple[str, str], tuple[float, dict]] = {}
        self._inflight: dict[tuple[str, str], tuple[threading.Event, dict]] = {}
        self._lock = threading.Lock()
        self._requests = RemoteRequests(self)
        self._requests.finished.connect(self._finished)
        backend.viewChanged.connect(self._view_changed)

    # ----- server resources -------------------------------------------------
    def remote_for(self, record=None) -> dict | None:
        record = self.b._view if record is None else record
        workspace = getattr(record, 'workspace', '') if record is not None else ''
        return self.b._remote_project_for_workspace(workspace) if workspace else None

    @staticmethod
    def _key(remote):
        return (remote['environment'], remote['remotePath'])

    def cached(self, remote, *, fresh=True):
        with self._lock:
            value = self._cache.get(self._key(remote))
        if value and (not fresh or time.monotonic() - value[0] < self.CACHE_SECONDS):
            return value[1]
        return None

    def resources(self, remote, *, force=False) -> dict:
        """Server resources of ``remote``. Blocking: call from a worker thread only."""
        key = self._key(remote)
        with self._lock:
            value = self._cache.get(key)
            if not force and value and time.monotonic() - value[0] < self.CACHE_SECONDS:
                return value[1]
            # A read of the same project already running (for example the prefetch
            # started when the project was opened) is shared instead of repeated.
            waiting = self._inflight.get(key) if not force else None
            if waiting is None:
                waiting = (threading.Event(), {})
                if not force:
                    self._inflight[key] = waiting
                owner = True
            else:
                owner = False
        done, box = waiting
        if not owner:
            done.wait(self.TIMEOUT)
            if 'value' in box:
                return box['value']
            raise ValueError(box.get('error') or 'Could not read the server project')
        try:
            result = self.b._remote_service.call('projectResources', {
                'name': remote['environment'], 'remotePath': remote['remotePath'],
                'platform': remote.get('platform') or 'linux'}, timeout=self.TIMEOUT)
            if not result.get('ok'):
                raise ValueError(result.get('error') or 'Could not read the server project')
            value = {name: item for name, item in result.items() if name != 'ok'}
            with self._lock:
                self._cache[key] = (time.monotonic(), value)
            box['value'] = value
            return value
        except Exception as error:
            box['error'] = str(error)
            raise
        finally:
            with self._lock:
                if self._inflight.get(key) is waiting:
                    self._inflight.pop(key)
            done.set()

    def invalidate(self, remote):
        with self._lock:
            self._cache.pop(self._key(remote), None)

    @Slot()
    def _view_changed(self):
        self.changed.emit()

    def prefetch(self, record=None):
        """Read Skills and MCP configuration in the background when a remote project becomes active."""
        record = self.b._view if record is None else record
        remote = self.remote_for(record)
        if remote and self.cached(remote) is None and not self._requests.pending('prefetch', record.key):
            self._requests.submit('prefetch', record.key, lambda: {'ok': True, **self.resources(remote)})

    # ----- QML state ----------------------------------------------------------
    @Property(bool, notify=changed)
    def remote(self):
        return self.remote_for() is not None

    @Property(str, notify=changed)
    def label(self):
        remote = self.remote_for()
        return remote_paths.display(remote, remote['remotePath']) if remote else ''

    def mcp_path(self, remote) -> str:
        root = remote['remotePath']
        platform = remote.get('platform') or 'linux'
        return remote_paths.join(remote_paths.join(root, '.pi', platform), 'mcp.json', platform)

    def mcp_display(self, remote) -> str:
        return remote_paths.display(remote, self.mcp_path(remote))

    def cached_mcp_text(self, remote) -> str:
        value = self.cached(remote, fresh=False)
        return ((value or {}).get('mcp') or {}).get('text') or EMPTY_MCP

    # ----- 设置 → MCP → 当前项目 -------------------------------------------------
    @Slot(result=str)
    def loadMcp(self):
        """Read the server's ``.pi/mcp.json`` off the UI thread; returns the request id."""
        record = self.b._view
        remote = self.remote_for(record)
        if not remote:
            return ''
        display = self.mcp_display(remote)
        def read():
            text = (self.resources(remote, force=True).get('mcp') or {}).get('text')
            return {'ok': True, 'text': text if text is not None else EMPTY_MCP, 'display': display}
        return self._requests.submit('mcpLoad', record.key, read)

    def save_mcp(self, record, data) -> str:
        """Validate locally, then write the server file. Starts nothing on this computer."""
        remote = self.remote_for(record)
        text = json.dumps(data, ensure_ascii=False, indent=2) + '\n'
        display = self.mcp_display(remote)
        global_raw = self.b.readMcp('global')
        def save():
            wait_kernel = getattr(self.b, '_wait_for_startup_kernel_verification', None)
            if callable(wait_kernel):
                wait_kernel()
            from .pi_runtime import CREATE_NO_WINDOW, node_executable
            from .windows_job import run_managed
            # Pi's own check of the merged configuration; it parses, it does not connect.
            result = run_managed([node_executable(), str(self.b._release / 'bridge.mjs'), '--check-mcp'],
                input=json.dumps({'global': global_raw, 'project': text}), capture_output=True,
                text=True, encoding='utf-8', timeout=25, creationflags=CREATE_NO_WINDOW)
            checked = json.loads(result.stdout)
            if not checked.get('ok'):
                return {'ok': False, 'error': checked.get('error', 'Pi did not accept this MCP configuration')}
            saved = {'ok': True, 'display': display, 'workspace': record.workspace, 'text': text}
            current = (self.resources(remote, force=True).get('mcp') or {}).get('text')
            if current is not None and same_mcp(current, data):
                # Nothing changed: leave the server file (and its modification time) alone.
                return {**saved, 'text': current, 'unchanged': True}
            written = self.b._workspace_executor.execute({'workspace': record.workspace}, 'workspace.writeFile',
                                                         {'path': '.pi/mcp.json', 'content': text})
            if not written.get('ok'):
                return {'ok': False, 'error': written.get('error') or 'Could not write the server file'}
            self.remember_mcp(remote, text)
            return saved
        return self._requests.submit('mcpSave', record.key, save)

    def remember_mcp(self, remote, text):
        """Keep the text just written to the server as the cached project MCP file."""
        with self._lock:
            value = self._cache.get(self._key(remote))
            if value:
                self._cache[self._key(remote)] = (value[0], {**value[1], 'mcp': {**(value[1].get('mcp') or {}), 'text': text}})

    def apply_saved_mcp(self, workspace, text):
        """Show a saved server MCP file in every chat of that project without restarting Pi.

        Local project MCP saves retire the Pi process so it reconnects
        (controller._reload_mcp_scope). Server project entries never connect
        here, so the running Pi only needs the new list.
        """
        try:
            servers = sorted((json.loads(text or '{}') or {}).get('mcpServers') or {})
        except (ValueError, AttributeError):
            servers = []
        entries = [{'name': name, 'scope': 'project', 'state': 'remote', 'remote': True} for name in servers]
        records = list(self.b._pool.records.values())
        if all(record is not self.b._view for record in records):
            records.append(self.b._view)
        for record in records:
            if record.workspace != workspace or getattr(record, 'cowork', ''):
                continue
            # A remote session never loads the mirror's project MCP file, so every
            # project entry it shows is a server entry.
            record.resources['mcp'] = [row for row in record.resources.get('mcp', [])
                                       if row.get('scope') != 'project'] + [dict(row) for row in entries]
            if isinstance(text, str):
                self.b._pool.write(record, {'type': 'resources', 'remoteProjectMcp': text})
        self.b.chatChanged.emit()

    # ----- task records ----------------------------------------------------------
    @Slot(str, str, result=bool)
    def previewRecordedFile(self, path, title):
        """Preview a task-record file of a remote project from the server.

        Task records keep the server path of such files (task_records.versions_of).
        Returns False for any other path so the caller previews it as before.
        """
        store = getattr(self.b._task_records, 'store', None)
        if store is None or not path:
            return False
        from .task_records import REMOTE_VERSION
        try:
            with store.connection() as db:
                row = db.execute("SELECT version FROM files WHERE path = ? AND version LIKE ? LIMIT 1",
                                 (path, REMOTE_VERSION + '%')).fetchone()
            remote = json.loads(row['version'][len(REMOTE_VERSION):]) if row else None
        except (ValueError, OSError, Exception):
            return False
        if not remote or not remote.get('environment') or not remote.get('remotePath'):
            return False
        executor = self.b._workspace_executor
        self._requests.submit('recordPreview', self.b._view.key,
                              lambda: {**executor.preview_server_file(remote, path), 'title': title})
        return True

    @Slot(str, str, str, object)
    def _finished(self, kind, request_id, session_key, result):
        if kind == 'recordPreview':
            if result.get('ok') and result.get('truncated') and _image_name(result.get('serverPath') or result.get('name')):
                # The preview copy holds only the first MAX_PREVIEW_BYTES; the image viewer cannot show a cut image.
                self.b.toast.emit('The image is over 10 MiB and cannot be shown in the viewer' if self.b.language == 'en'
                                  else '图片超过 10 MiB，无法在查看器中预览')
            elif result.get('ok'):
                self.b.widgetDocumentRequested.emit(result['localPath'], result.get('title') or result.get('name', ''),
                                                    'file', 'task-records')
            else:
                self.b.toast.emit(str(result.get('error') or '')[:300])
            return
        if kind == 'mcpLoad':
            # A late answer for a chat that is no longer shown never reaches its panel.
            if session_key == self.b._view.key:
                self.mcpLoaded.emit(request_id, session_key, dict(result))
        elif kind == 'mcpSave':
            record = next((r for r in [self.b._view, *self.b._pool.records.values()] if r.key == session_key), None)
            if record is not None:
                record.operation = False
                if not record.busy and getattr(record, "pending_prompts", None):
                    self.b._schedule_pending_prompts(record)
                self.b.chatChanged.emit()
            self.mcpSaved.emit(request_id, session_key, dict(result))
            english = self.b.language == 'en'
            if result.get('ok') and result.get('unchanged'):
                self.b.toast.emit(('The server file already has this content: {}. It was not rewritten.'
                                   if english else '服务器上的文件内容相同，没有重写：{}').format(result.get('display', '')))
            elif result.get('ok'):
                self.b.toast.emit((
                    'Saved to the server: {}. MCP servers configured in a server project are not started on this computer.'
                    if english else '已保存到服务器：{}。服务器项目里配置的 MCP 服务器不会在这台电脑上启动。').format(result.get('display', '')))
                self.apply_saved_mcp(result['workspace'], result['text'])
            else:
                self.b.toast.emit(str(result.get('error', ''))[:300])

    def reconnect_refused(self, record, name) -> bool:
        """A server project MCP entry is shown for reference only; explain instead of connecting."""
        entry = next((row for row in record.resources.get('mcp', []) if row.get('name') == name), None)
        if not entry or not entry.get('remote'):
            return False
        english = self.b.language == 'en'
        self.b.toast.emit(
            'This MCP server is configured in the server project and is not started on this computer.'
            if english else '这个 MCP 服务器配置在服务器项目里，不会在这台电脑上启动，所以无法从这里连接。')
        return True

    def close(self):
        self._requests.close()
