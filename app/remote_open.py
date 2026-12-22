"""Open a server file with a program on this computer.

Same approach as dsh-linked-workspace's "open with the system default app" for
remote files: download the whole file first, then open the local copy. The
copy is read-only and the user is told, every time, that edits stay local.
A truncated preview copy is never handed to a system program.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, QUrl
from PySide6.QtGui import QDesktopServices

from . import remote_previews
from .remote_requests import RemoteRequests

COPY_NOTICE = '这是服务器文件的副本，在这里的修改不会写回服务器'
DOWNLOADING_TEXT = '正在从服务器下载完整文件…'
READING_TEXT = '正在读取服务器文件…'
TOO_LARGE_TEXT = '文件超过 512 MiB，无法完整下载，未打开'
FAILED_TEXT = '无法下载服务器文件：'
OPEN_FAILED_TEXT = '无法打开，请检查文件关联'


class RemoteOpen(QObject):
    def __init__(self, controller):
        super().__init__(controller)
        self.b = controller
        self._requests = RemoteRequests(self)
        self._requests.finished.connect(self._finished)
        # request id -> 'default' / 'openWith', or ('preview', plugin id)
        self._jobs: dict[str, object] = {}
        # (kind, key) -> (request id, notice). A newer request of the same kind
        # and key supersedes the older one, whose answer never arrives.
        self._running: dict[tuple[str, str], tuple[str, str]] = {}
        # The preview pane shows one file: hold its copy so the cache cleanup
        # (remote_cache, least recently used first) never deletes it while shown.
        self._shown = ''

    def notices(self) -> list[str]:
        """Progress notices of the transfers still running (download or preview read).

        The window keeps such a notice on screen until its transfer ends,
        like B1's chat file reads; a 12 MiB file takes over a minute on a slow
        link, far longer than the toast interval.
        """
        return sorted({notice for _, notice in self._running.values()})

    def _track(self, kind: str, key: str, request: str, notice: str) -> None:
        self._running[(kind, key)] = (request, notice)
        self._notices_changed()

    def _untrack(self, request: str) -> None:
        for slot, (running, _) in list(self._running.items()):
            if running == request:
                del self._running[slot]
                self._notices_changed()

    def _notices_changed(self) -> None:
        plugins = getattr(self.b, '_desktop_plugins', None)
        if plugins is not None and hasattr(plugins, 'serverNoticesChanged'):
            plugins.serverNoticesChanged.emit()

    def open(self, remote: dict, server_path: str, mode: str = 'default') -> str:
        """Download ``server_path`` on a worker thread, then open the copy. Returns the request id."""
        executor = self.b._workspace_executor
        snapshot = dict(remote)
        self.b.toast.emit(DOWNLOADING_TEXT)
        # One request per server file: a second click on the same file replaces the first.
        kind = 'remote-open:' + snapshot['environment'] + ':' + server_path
        request = self._requests.submit(kind, snapshot['environment'], lambda: executor.download_server_file(snapshot, server_path))
        self._jobs[request] = 'openWith' if mode == 'openWith' else 'default'
        self._track(kind, snapshot['environment'], request, DOWNLOADING_TEXT)
        return request

    def preview(self, remote: dict, server_path: str, plugin: str, session_token: str) -> str:
        """Copy the part of ``server_path`` the preview pane shows, then open it there.

        Runs on a worker thread like :meth:`open`, so it is not bound to the
        plugin operation timeout. Text, logs and code fetch only what the pane
        reads of a local file (``workspace_executor.preview_limit``). A newer
        preview in the same session replaces an older one; a result that
        arrives after the user switched sessions is dropped.
        """
        executor = self.b._workspace_executor
        snapshot = dict(remote)
        self.b.toast.emit(READING_TEXT)
        request = self._requests.submit('remote-preview', session_token,
                                        lambda: _preview_or_whole_image(executor, snapshot, server_path))
        self._jobs[request] = ('preview', plugin)
        self._track('remote-preview', session_token, request, READING_TEXT)
        return request

    def _finished(self, kind, request_id, session_key, result):
        self._untrack(request_id)
        mode = self._jobs.pop(request_id, None)
        if mode is None:
            return
        if isinstance(mode, tuple):
            plugins = getattr(self.b, '_desktop_plugins', None)
            if plugins is None or plugins._session.get('token', '') != session_key:
                return  # the user moved to another session
            if result.get('ok') and result.get('action') != 'external':
                path = Path(result['localPath'])
                self._hold(str(path))
                self.b.widgetDocumentRequested.emit(str(path), path.name, 'file', mode[1])
                return
            # A large image was downloaded whole: open it like "open", below.
        if not result.get('ok'):
            self.b.toast.emit(TOO_LARGE_TEXT if result.get('tooLarge') else FAILED_TEXT + str(result.get('error') or '')[:240])
            return
        path = Path(result['localPath'])
        self.b.toast.emit(COPY_NOTICE)
        if mode == 'openWith':
            from .plugin_file_actions import open_with
            open_with(path)
        elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.b.toast.emit(OPEN_FAILED_TEXT)

    def _hold(self, path: str) -> None:
        from . import remote_cache
        remote_cache.mark_in_use(path)
        if self._shown:
            remote_cache.release(self._shown)
        self._shown = path

    def close(self):
        self._requests.close()


def _preview_or_whole_image(executor, remote: dict, server_path: str) -> dict:
    """Preview read; an image over the preview limit is downloaded whole instead (worker thread).

    The image viewer cannot show a cut image. Chat images of server files do
    the same: up to the preview limit they open in the viewer, larger ones are
    downloaded whole and opened with the system program.
    """
    from .workspace_executor import MAX_PREVIEW_BYTES
    image = remote_previews.is_image_name(server_path)
    if image:
        stat = executor.execute({'remoteWorkspace': remote}, 'workspace.stat', {'path': server_path})
        if stat.get('ok') and int(stat.get('size') or 0) > MAX_PREVIEW_BYTES:
            return _whole_file(executor, remote, server_path)
    result = executor.preview_server_file(remote, server_path)
    if image and result.get('ok') and result.get('truncated'):
        return _whole_file(executor, remote, server_path)  # grew after the size check, or no size known
    return result


def _whole_file(executor, remote: dict, server_path: str) -> dict:
    result = executor.download_server_file(remote, server_path)
    if result.get('ok'):
        result['action'] = 'external'
    return result


def act_on_copy(controller, local_path, action: str) -> bool:
    """Run a chat file action on the server file behind a preview copy.

    ``action`` is ``open`` (download the whole file, open it with the system
    program), ``reveal`` (select it in the file tree) or ``attach`` (attach
    it by server path). Returns False when ``local_path`` is not a preview
    copy, so the caller handles the local file as before.
    """
    info = remote_previews.lookup(local_path)
    if not info:
        return False
    server = info['serverPath']
    if action == 'reveal':
        controller._desktop_plugins.revealServerPath(server)
    elif action == 'attach':
        from . import remote_paths
        from .remote_attachments import service as attachments
        record = controller._view
        current = attachments(controller).remote_for(getattr(record, 'workspace', ''))
        relative = None
        if current and current.get('environment') == info['remote'].get('environment'):
            relative = remote_paths.rel_path_under(current['remotePath'], server)
        if not relative or not attachments(controller).attach_server_file(record, relative):
            controller.toast.emit('无法附加该服务器文件')
    else:
        service(controller).open(info['remote'], server, 'default')
    return True


def service(controller) -> RemoteOpen:
    current = getattr(controller, '_remote_open_service', None)
    if current is None:
        current = RemoteOpen(controller)
        controller._remote_open_service = current
    return current
