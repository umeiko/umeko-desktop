"""Remote project helpers for the sidebar: project identity, copy path, and
the server folder check that runs when a remote project is opened.

The folder check never blocks the UI thread: the workspace executor call runs
in a worker thread and its result returns through a queued Qt signal.
"""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Signal

STAT_TIMEOUT_ERROR = 'Remote request timed out'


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
        self._finished.connect(self._apply)

    def start(self, project) -> int:
        if not is_remote_project(project):
            return 0
        controller = self._controller
        remote = controller._remote_project_for_workspace(project['path'])
        executor = getattr(controller, '_workspace_executor', None)
        if not remote or executor is None:
            return 0
        self._serial += 1
        serial = self._serial
        project_id = project['id']
        self._latest[project_id] = serial
        session = {'remoteWorkspace': remote, 'workspace': project['path']}

        def run():
            try:
                result = executor.execute(session, 'workspace.stat', {'path': '.'})
            except Exception as error:  # a failed call is reported, never raised in the worker
                result = {'ok': False, 'error': str(error)}
            self._finished.emit(serial, project_id, {'remote': remote, 'result': result})

        threading.Thread(target=run, daemon=True, name='umeko-remote-folder-check').start()
        return serial

    def _apply(self, serial, project_id, payload):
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
