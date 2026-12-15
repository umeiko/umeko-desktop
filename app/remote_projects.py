"""Remote project helpers for the sidebar: project identity, copy path, and
the server folder check that runs when a remote project is opened.

The folder check never blocks the UI thread: the workspace executor call runs
in a worker thread and its result returns through a queued Qt signal.
"""
from __future__ import annotations

import threading
import time

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal

STAT_TIMEOUT_ERROR = 'Remote request timed out'
# A first connection uploads and starts the remote executor before the stat can
# run (measured 30-50 s for a 78 MB executor), longer than one workspaceOp call
# waits (WorkspaceExecutor: 30 s). A timed-out stat is asked again until the
# transport's own outage limit (remote-transport.mjs outageTimeoutMs, 10 min).
CHECK_DEADLINE_S = 10 * 60
# The toast clears after 4.2 s (Main.qml toastTimer); repeating the connecting
# status sooner keeps it on screen until the check has an answer.
STATUS_REPEAT_MS = 3000
# How long another message stays on screen (Main.qml toastTimer: 4200 ms). The
# repeated connecting status waits this long after another message so it does
# not replace it.
TOAST_VISIBLE_S = 4.2
RETRY_PAUSE_S = 1.0


def is_remote_project(project) -> bool:
    """A project is remote when it names both a saved environment and a server path."""
    return isinstance(project, dict) and bool(project.get('environment') and project.get('remotePath'))


def remote_label(project) -> str:
    """``host:remotePath`` as shown in the sidebar and copied by the project menu."""
    if not is_remote_project(project):
        return ''
    return f"{project.get('remoteHost') or project['environment']}:{project['remotePath']}"


class RemoteFolderCheck(QObject):
    """Checks with ``workspace.stat`` that a remote project's folder exists."""

    _finished = Signal(int, str, 'QVariant')

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self._controller = controller
        self._serial = 0
        self._latest: dict[str, int] = {}
        self._waiting = None  # (project_id, serial, environment, host) while not connected
        self._status = QTimer(self)
        self._status.setInterval(STATUS_REPEAT_MS)
        self._status.timeout.connect(self._show_status)
        self._finished.connect(self._apply)
        self._closed = False
        self._emitting = False
        self._other_toast_at = None
        self._shown = ''  # the connecting status, while it is the latest message
        controller.toast.connect(self._saw_toast)
        # Opening another project clears the connecting status at once instead
        # of leaving it until toastTimer (4.2 s) ends; viewChanged follows the
        # activeProject update in Controller._activate.
        controller.viewChanged.connect(self._view_changed)
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.close)

    def close(self):
        """Stops every running check and the connecting status (app shutdown)."""
        self._closed = True
        self._latest.clear()
        self._stop_status()

    def _current(self, project_id, serial) -> bool:
        # Read from the worker thread too: the loop ends as soon as the app
        # closes, another check of the project starts, or another project is
        # opened, instead of polling an offline server until the deadline.
        return (not self._closed and self._latest.get(project_id) == serial
                and self._controller.store.data.get('activeProject') == project_id)

    def _saw_toast(self, message):
        if not self._emitting:
            self._other_toast_at = time.monotonic()
            self._shown = ''

    def _view_changed(self):
        waiting = self._waiting
        if waiting and self._controller.store.data.get('activeProject') != waiting[0]:
            self._stop_status()
            self._withdraw()

    def _withdraw(self):
        # Only the connecting status is taken back, and only while no other
        # message has replaced it; Main.qml also clears the toast only when it
        # still shows this text, so a message such as 已复制到剪贴板 stays.
        message, self._shown = self._shown, ''
        if message:
            self._controller.toastWithdrawn.emit(message)

    def start(self, project) -> int:
        if not is_remote_project(project):
            return 0
        controller = self._controller
        remote = controller._remote_project_for_workspace(project['path'])
        executor = getattr(controller, '_workspace_executor', None)
        if self._closed or not remote or executor is None:
            return 0
        self._serial += 1
        serial = self._serial
        project_id = project['id']
        self._latest[project_id] = serial
        session = {'remoteWorkspace': remote, 'workspace': project['path']}

        deadline = time.monotonic() + CHECK_DEADLINE_S

        def run():
            while True:
                try:
                    result = executor.execute(session, 'workspace.stat', {'path': '.'})
                except Exception as error:  # a failed call is reported, never raised in the worker
                    result = {'ok': False, 'error': str(error)}
                timed_out = not result.get('ok') and str(result.get('error') or '').strip() == STAT_TIMEOUT_ERROR
                if not timed_out or time.monotonic() >= deadline or not self._current(project_id, serial):
                    break
                time.sleep(RETRY_PAUSE_S)
            self._finished.emit(serial, project_id, {'remote': remote, 'result': result})

        threading.Thread(target=run, daemon=True, name='umeko-remote-folder-check').start()
        state = connection_state(controller, remote.get('environment', '')).get('state')
        if state and state != 'connected':
            # Opening the project does not wait; say right away that the
            # server is being connected, before the check has an answer.
            self._waiting = (project_id, serial, remote.get('environment', ''), remote.get('host') or remote.get('environment', ''))
            self._show_status(first=True)
            self._status.start()
        return serial

    def _show_status(self, first=False):
        waiting = self._waiting
        controller = self._controller
        if not waiting or self._latest.get(waiting[0]) != waiting[1]:
            self._stop_status()
            return
        if controller.store.data.get('activeProject') != waiting[0]:
            self._stop_status()
            self._withdraw()
            return
        # The first status answers the user's click on the project; a repeat
        # leaves another message on screen until that message clears.
        other = self._other_toast_at
        if not first and other is not None and time.monotonic() - other < TOAST_VISIBLE_S:
            return
        message = connecting_message(waiting[3], connection_state(controller, waiting[2]))
        if message:
            self._emitting = True
            try:
                controller.toast.emit(message)
            finally:
                self._emitting = False
            self._shown = message

    def _stop_status(self):
        self._waiting = None
        self._status.stop()

    def _apply(self, serial, project_id, payload):
        if self._waiting and self._waiting[:2] == (project_id, serial):
            self._stop_status()
        if self._latest.get(project_id) != serial:
            return
        self._latest.pop(project_id, None)
        controller = self._controller
        # A late answer belongs to the project that asked; if another project
        # is active now, the message would describe something not on screen.
        if controller.store.data.get('activeProject') != project_id:
            return
        message = folder_check_message(payload.get('remote') or {}, payload.get('result') or {})
        if message:
            controller.toast.emit(message)


def connection_state(controller, environment: str) -> dict:
    registry = getattr(controller, '_remote_environments', None)
    if registry is None or not environment:
        return {}
    return next((row for row in registry.rows() if row.get('name') == environment), {})


def connecting_message(host: str, row: dict) -> str:
    """Status shown while an opened remote project waits for its server."""
    state = row.get('state')
    if state == 'connected':
        return ''
    if state == 'reconnecting':
        return '服务器暂未连接，正在自动重连'
    download = row.get('download') if state == 'connecting' else None
    if isinstance(download, dict) and download.get('asset'):
        # Same unit as the client update download (AboutPage.qml bytes(): / 1048576, "MB").
        received = f"{max(0, int(download.get('received') or 0)) / 1048576:.1f} MB"
        total = int(download.get('total') or 0)
        progress = received + (f" / {total / 1048576:.1f} MB" if total > 0 else '')
        return f'正在连接服务器：{host}，已下载远程组件 {progress}'
    return f'正在连接服务器：{host}'


def folder_check_message(remote: dict, result: dict) -> str:
    label = f"{remote.get('host') or remote.get('environment', '')}:{remote.get('remotePath', '')}"
    if result.get('ok'):
        if result.get('exists') is False or result.get('isDirectory') is False:
            return '服务器上的目录不存在：' + label
        return ''
    error = str(result.get('error') or '').strip()
    if not error or error == STAT_TIMEOUT_ERROR:
        # The transport keeps reconnecting in the background (remote-transport
        # _connect); the request only stopped waiting for it.
        return '服务器暂未连接，正在自动重连'
    return '无法连接服务器：' + error


def folder_check(controller) -> RemoteFolderCheck:
    checker = getattr(controller, '_remote_folder_check', None)
    if checker is None:
        checker = RemoteFolderCheck(controller, controller)
        controller._remote_folder_check = checker
    return checker


def check_folder(controller, project) -> int:
    return folder_check(controller).start(project)


def reveal_in_file_tree(controller, project) -> bool:
    """Show a remote project in the file tree plugin, switching to it first."""
    current = controller._view.workspace or controller.store.data.get('workspace', '')
    try:
        same = bool(current) and controller._project_workspace_key(current) == controller._project_workspace_key(project['path'])
    except OSError:
        same = False
    if not same and not controller.openProject(project['id']):
        controller.toast.emit('工作目录不存在')
        return False
    if not controller._desktop_plugins.openPage('file-tree'):
        controller.toast.emit('请先启用文件树插件')
        return False
    return True
