"""Remote projects in the sidebar: picker default path, project menu actions and
the server folder check on open. No SSH, Pi process or window is started; the
folder check uses a fake workspace executor."""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QObject, Signal

from app import remote_projects
from app.controller import Controller

ROOT = Path(__file__).resolve().parents[1]
APP = QCoreApplication.instance() or QCoreApplication([])


def wait_until(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        APP.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


class FakeExecutor:
    def __init__(self, result, gate=None):
        self.result, self.gate, self.calls = result, gate, []

    def execute(self, session, operation, args):
        self.calls.append((session, operation, args, threading.current_thread().name))
        if self.gate is not None:
            self.gate.wait(5)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class SequenceExecutor:
    def __init__(self, results):
        self.results, self.calls = list(results), []

    def execute(self, session, operation, args):
        self.calls.append(operation)
        return self.results.pop(0) if len(self.results) > 1 else self.results[0]


class FakeEnvironments:
    def __init__(self, row):
        self.row = row

    def rows(self):
        return [self.row]


class FakeController(QObject):
    toast = Signal(str)
    toastWithdrawn = Signal(str)
    viewChanged = Signal()

    def __init__(self, executor, active='remote1'):
        super().__init__()
        self._workspace_executor = executor
        self.store = SimpleNamespace(data={'activeProject': active})
        self.toasts = []
        self.toast.connect(self.toasts.append)
        self.withdrawn = []
        self.toastWithdrawn.connect(self.withdrawn.append)

    def _remote_project_for_workspace(self, path):
        return {'environment': 'devbox', 'host': 'devbox.example', 'platform': 'linux', 'remotePath': '/srv/app'}


REMOTE = {'id': 'remote1', 'name': 'devbox:/srv/app', 'path': 'C:/mirror/app-1234',
          'environment': 'devbox', 'remotePath': '/srv/app', 'remoteHost': 'devbox.example', 'remotePlatform': 'linux'}


class FolderCheckTests(unittest.TestCase):
    def run_check(self, result, active='remote1'):
        controller = FakeController(FakeExecutor(result), active)
        serial = remote_projects.check_folder(controller, REMOTE)
        self.assertEqual(serial, 1)
        self.assertTrue(wait_until(lambda: not controller._remote_folder_check._latest))
        call = controller._workspace_executor.calls[0]
        self.assertEqual(call[1:3], ('workspace.stat', {'path': '.'}))
        self.assertEqual(call[0]['remoteWorkspace']['remotePath'], '/srv/app')
        self.assertNotEqual(call[3], threading.main_thread().name, 'the stat call ran on the UI thread')
        return controller.toasts

    def test_existing_folder_shows_nothing(self):
        self.assertEqual(self.run_check({'ok': True, 'exists': True, 'isDirectory': True}), [])

    def test_missing_folder_names_host_and_server_path(self):
        self.assertEqual(self.run_check({'ok': True, 'exists': False, 'path': '/srv/app'}),
                         ['服务器上的目录不存在：devbox.example:/srv/app'])

    def test_a_file_in_place_of_the_folder_counts_as_missing(self):
        self.assertEqual(self.run_check({'ok': True, 'exists': True, 'isDirectory': False}),
                         ['服务器上的目录不存在：devbox.example:/srv/app'])

    def test_waiting_for_the_connection_says_it_reconnects_without_an_action(self):
        with patch.object(remote_projects, 'CHECK_DEADLINE_S', 0):
            self.assertEqual(self.run_check({'ok': False, 'error': 'Remote request timed out'}),
                             ['服务器暂未连接，正在自动重连'])

    def test_a_timed_out_check_is_asked_again_until_the_server_answers(self):
        # The first connection uploads the remote executor and can outlast one
        # stat call; the answer that follows is the one shown.
        executor = SequenceExecutor([{'ok': False, 'error': 'Remote request timed out'}, {'ok': True, 'exists': False}])
        controller = FakeController(executor)
        with patch.object(remote_projects, 'RETRY_PAUSE_S', 0):
            remote_projects.check_folder(controller, REMOTE)
            self.assertTrue(wait_until(lambda: not controller._remote_folder_check._latest))
        self.assertEqual(len(executor.calls), 2)
        self.assertEqual(controller.toasts, ['服务器上的目录不存在：devbox.example:/srv/app'])

    def test_connecting_status_shows_at_once_and_follows_the_download(self):
        gate = threading.Event()
        controller = FakeController(FakeExecutor({'ok': True, 'exists': False}, gate))
        controller._remote_environments = FakeEnvironments({'name': 'devbox', 'state': 'connecting'})
        remote_projects.check_folder(controller, REMOTE)
        checker = controller._remote_folder_check
        self.assertEqual(controller.toasts, ['正在连接服务器：devbox.example'])
        self.assertTrue(checker._status.isActive())
        self.assertLess(checker._status.interval(), 4200, 'the status must be repeated before the toast clears')
        controller._remote_environments.row['download'] = {'asset': 'codex-exec-server.tar.gz', 'received': 2202009, 'total': 30198989}
        checker._show_status()
        self.assertEqual(controller.toasts[-1], '正在连接服务器：devbox.example，已下载远程组件 2.1 MB / 28.8 MB')
        gate.set()
        self.assertTrue(wait_until(lambda: not checker._latest))
        self.assertEqual(controller.toasts[-1], '服务器上的目录不存在：devbox.example:/srv/app')
        self.assertFalse(checker._status.isActive())

    def test_connecting_status_stops_when_another_project_opens(self):
        gate = threading.Event()
        controller = FakeController(FakeExecutor({'ok': True, 'exists': False}, gate))
        controller._remote_environments = FakeEnvironments({'name': 'devbox', 'state': 'reconnecting'})
        remote_projects.check_folder(controller, REMOTE)
        checker = controller._remote_folder_check
        self.assertEqual(controller.toasts, ['服务器暂未连接，正在自动重连'])
        controller.store.data['activeProject'] = 'local1'
        checker._show_status()
        self.assertFalse(checker._status.isActive())
        self.assertEqual(len(controller.toasts), 1)
        gate.set()
        self.assertTrue(wait_until(lambda: not checker._latest))

    def polling(self, controller, executor):
        """Starts a check whose stat keeps timing out, as against an offline server."""
        remote_projects.check_folder(controller, REMOTE)
        self.assertTrue(wait_until(lambda: len(executor.calls) >= 3))
        return controller._remote_folder_check

    def assert_polling_ends(self, executor):
        def settled():
            calls = len(executor.calls)
            time.sleep(0.1)
            return len(executor.calls) == calls
        self.assertTrue(wait_until(settled, timeout=2.0), 'the stat loop kept asking the server')

    def test_polling_an_offline_server_stops_when_another_project_opens(self):
        executor = SequenceExecutor([{'ok': False, 'error': 'Remote request timed out'}])
        controller = FakeController(executor)
        with patch.object(remote_projects, 'RETRY_PAUSE_S', 0.01):
            checker = self.polling(controller, executor)
            controller.store.data['activeProject'] = 'local1'
            self.assert_polling_ends(executor)
        self.assertEqual(controller.toasts, [])

    def test_close_stops_polling_and_the_connecting_status(self):
        executor = SequenceExecutor([{'ok': False, 'error': 'Remote request timed out'}])
        controller = FakeController(executor)
        controller._remote_environments = FakeEnvironments({'name': 'devbox', 'state': 'reconnecting'})
        with patch.object(remote_projects, 'RETRY_PAUSE_S', 0.01):
            checker = self.polling(controller, executor)
            self.assertTrue(checker._status.isActive())
            checker.close()
            self.assertFalse(checker._status.isActive())
            self.assert_polling_ends(executor)
        for _ in range(20):
            APP.processEvents()
        self.assertEqual(controller.toasts, ['服务器暂未连接，正在自动重连'])

    def test_application_quit_closes_the_check(self):
        executor = SequenceExecutor([{'ok': False, 'error': 'Remote request timed out'}])
        controller = FakeController(executor)
        with patch.object(remote_projects, 'RETRY_PAUSE_S', 0.01):
            checker = self.polling(controller, executor)
            APP.aboutToQuit.emit()
            self.assert_polling_ends(executor)

    def test_repeating_the_connecting_status_does_not_replace_another_message(self):
        gate = threading.Event()
        controller = FakeController(FakeExecutor({'ok': True, 'exists': True, 'isDirectory': True}, gate))
        controller._remote_environments = FakeEnvironments({'name': 'devbox', 'state': 'connecting'})
        checker = remote_projects.folder_check(controller)
        controller.toast.emit('已复制')
        remote_projects.check_folder(controller, REMOTE)
        self.assertEqual(controller.toasts, ['已复制', '正在连接服务器：devbox.example'], 'opening the project answers at once')
        controller.toasts.clear()
        controller.toast.emit('已复制')
        checker._show_status()
        self.assertEqual(controller.toasts, ['已复制'])
        # Once the other message has cleared (Main.qml toastTimer), the status returns.
        with patch.object(remote_projects, 'TOAST_VISIBLE_S', 0):
            checker._show_status()
        self.assertEqual(controller.toasts[-1], '正在连接服务器：devbox.example')
        gate.set()
        self.assertTrue(wait_until(lambda: not checker._latest))

    def test_switching_to_a_local_project_clears_the_connecting_status_at_once(self):
        gate = threading.Event()
        controller = FakeController(FakeExecutor({'ok': True, 'exists': True, 'isDirectory': True}, gate))
        controller._remote_environments = FakeEnvironments({'name': 'devbox', 'state': 'connecting'})
        remote_projects.check_folder(controller, REMOTE)
        checker = controller._remote_folder_check
        self.assertEqual(controller.toasts, ['正在连接服务器：devbox.example'])
        # Controller._activate updates activeProject, then emits viewChanged.
        controller.store.data['activeProject'] = 'local1'
        controller.viewChanged.emit()
        self.assertEqual(controller.withdrawn, ['正在连接服务器：devbox.example'])
        self.assertFalse(checker._status.isActive())
        checker._show_status()
        self.assertEqual(controller.withdrawn, ['正在连接服务器：devbox.example'], 'withdrawn once')
        self.assertEqual(controller.toasts, ['正在连接服务器：devbox.example'])
        gate.set()
        self.assertTrue(wait_until(lambda: not checker._latest))

    def test_switching_project_leaves_a_message_that_replaced_the_status(self):
        gate = threading.Event()
        controller = FakeController(FakeExecutor({'ok': True, 'exists': True, 'isDirectory': True}, gate))
        controller._remote_environments = FakeEnvironments({'name': 'devbox', 'state': 'connecting'})
        remote_projects.check_folder(controller, REMOTE)
        checker = controller._remote_folder_check
        controller.toast.emit('已复制到剪贴板')
        controller.store.data['activeProject'] = 'local1'
        controller.viewChanged.emit()
        self.assertEqual(controller.withdrawn, [])
        self.assertFalse(checker._status.isActive())
        gate.set()
        self.assertTrue(wait_until(lambda: not checker._latest))

    def test_opening_another_chat_in_the_same_project_keeps_the_status(self):
        gate = threading.Event()
        controller = FakeController(FakeExecutor({'ok': True, 'exists': True, 'isDirectory': True}, gate))
        controller._remote_environments = FakeEnvironments({'name': 'devbox', 'state': 'connecting'})
        remote_projects.check_folder(controller, REMOTE)
        checker = controller._remote_folder_check
        controller.viewChanged.emit()
        self.assertEqual(controller.withdrawn, [])
        self.assertTrue(checker._status.isActive())
        gate.set()
        self.assertTrue(wait_until(lambda: not checker._latest))

    def test_a_connected_server_shows_no_connecting_status(self):
        controller = FakeController(FakeExecutor({'ok': True, 'exists': True, 'isDirectory': True}))
        controller._remote_environments = FakeEnvironments({'name': 'devbox', 'state': 'connected'})
        remote_projects.check_folder(controller, REMOTE)
        self.assertTrue(wait_until(lambda: not controller._remote_folder_check._latest))
        self.assertEqual(controller.toasts, [])

    def test_a_connection_error_is_shown(self):
        self.assertEqual(self.run_check({'ok': False, 'error': 'Permission denied (publickey)'}),
                         ['无法连接服务器：Permission denied (publickey)'])
        self.assertEqual(self.run_check(RuntimeError('Remote service exited')),
                         ['无法连接服务器：Remote service exited'])

    def test_a_late_answer_for_a_project_no_longer_active_is_dropped(self):
        self.assertEqual(self.run_check({'ok': True, 'exists': False}, active='local1'), [])

    def test_only_the_latest_check_of_a_project_reports(self):
        gate = threading.Event()
        controller = FakeController(FakeExecutor({'ok': True, 'exists': False}, gate))
        first = remote_projects.check_folder(controller, REMOTE)
        second = remote_projects.check_folder(controller, REMOTE)
        self.assertEqual((first, second), (1, 2))
        gate.set()
        self.assertTrue(wait_until(lambda: len(controller._workspace_executor.calls) == 2 and not controller._remote_folder_check._latest))
        for _ in range(20):
            APP.processEvents()
        self.assertEqual(controller.toasts, ['服务器上的目录不存在：devbox.example:/srv/app'])

    def test_local_projects_are_not_checked(self):
        controller = FakeController(FakeExecutor({'ok': True}))
        self.assertEqual(remote_projects.check_folder(controller, {'id': 'local1', 'path': 'C:/work/app'}), 0)
        self.assertEqual(controller._workspace_executor.calls, [])


class RemoteProjectIdentityTests(unittest.TestCase):
    def test_remote_flag_and_label_follow_environment_and_server_path(self):
        self.assertTrue(remote_projects.is_remote_project(REMOTE))
        self.assertFalse(remote_projects.is_remote_project({'id': 'x', 'path': 'C:/a', 'remote': True}))
        self.assertFalse(remote_projects.is_remote_project({'id': 'x', 'path': 'C:/a', 'environment': 'devbox'}))
        self.assertEqual(remote_projects.remote_label(REMOTE), 'devbox.example:/srv/app')
        self.assertEqual(remote_projects.remote_label({**REMOTE, 'remoteHost': ''}), 'devbox:/srv/app')
        self.assertEqual(remote_projects.remote_label({**REMOTE, 'remotePath': 'C:\\Users\\dev\\proj%2'}),
                         'devbox.example:C:\\Users\\dev\\proj%2')


class ControllerRemoteProjectTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'UMEKO_DATA_DIR': self.temp.name})
        self.env.start()
        self.controller = Controller(ROOT)
        base = Path(self.temp.name)
        self.local = base / 'work' / 'local-app'
        self.local.mkdir(parents=True)
        self.mirror = base / 'remote-workspaces' / 'devbox' / 'app-1234abcd'
        self.mirror.mkdir(parents=True)
        self.controller.store.data['remoteEnvironments'] = [{'name': 'devbox', 'host': 'devbox.example', 'platform': 'linux'}]
        self.controller.store.data['projects'] = [
            {'id': 'local1', 'name': 'local-app', 'path': str(self.local.resolve())},
            {'id': 'remote1', 'name': 'devbox.example:/srv/app', 'path': str(self.mirror.resolve()),
             'environment': 'devbox', 'remotePath': '/srv/app', 'remoteHost': 'devbox.example', 'remotePlatform': 'linux'},
        ]

    def tearDown(self):
        self.controller.close()
        self.env.stop()
        self.temp.cleanup()

    def test_picker_and_new_conversation_never_default_to_the_remote_mirror(self):
        data = self.controller.store.data
        data['activeProject'] = 'remote1'
        default = str(self.controller.store.default_workspace)
        self.assertEqual(self.controller.projectPickerDefaultPath(), default)
        self.assertNotIn('remote-workspaces', self.controller.defaultWorkspace())
        data['activeProject'] = 'local1'
        self.assertEqual(self.controller.projectPickerDefaultPath(), str(self.local.resolve()))
        self.assertEqual(self.controller.defaultWorkspace(), str(self.local.resolve()))

    def test_copy_remote_folder_path_copies_host_and_server_path(self):
        copied = []
        with patch.object(self.controller, 'copy', copied.append):
            self.controller.copyRemoteProjectPath('remote1')
            self.controller.copyRemoteProjectPath('local1')
        self.assertEqual(copied, ['devbox.example:/srv/app'])

    def test_open_in_file_tree_switches_to_the_project_and_opens_the_plugin(self):
        pages, checks, opened = [], [], []
        with patch.object(self.controller._desktop_plugins, 'openPage', lambda page: pages.append(page) or True), \
             patch.object(remote_projects, 'check_folder', lambda controller, project: checks.append(project['id'])), \
             patch('app.controller.QDesktopServices.openUrl', opened.append):
            self.controller.revealProject('remote1')
        self.assertEqual(pages, ['file-tree'])
        self.assertEqual(self.controller.store.data['activeProject'], 'remote1')
        self.assertEqual(checks, ['remote1'])
        self.assertEqual(opened, [], 'a remote project must not open the system file manager')

    def test_open_in_file_tree_without_the_plugin_says_so(self):
        toasts = []
        self.controller.toast.connect(toasts.append)
        with patch.object(self.controller._desktop_plugins, 'openPage', lambda page: False), \
             patch.object(remote_projects, 'check_folder', lambda controller, project: 0):
            self.controller.revealProject('remote1')
        self.assertIn('请先启用文件树插件', toasts)

    def test_local_project_still_opens_the_system_file_manager(self):
        opened = []
        with patch('app.controller.QDesktopServices.openUrl', opened.append):
            self.controller.revealProject('local1')
        self.assertEqual(len(opened), 1)
        self.assertEqual(Path(opened[0].toLocalFile()), self.local.resolve())

    def test_opening_a_remote_project_starts_the_folder_check(self):
        checks = []
        with patch.object(remote_projects, 'check_folder', lambda controller, project: checks.append(project['id'])):
            self.assertTrue(self.controller.openProject('remote1'))
            self.assertTrue(self.controller.openProject('local1'))
        self.assertEqual(checks, ['remote1'])

    def test_opening_a_local_project_withdraws_the_connecting_status(self):
        gate = threading.Event()
        withdrawn, toasts = [], []
        self.controller.toastWithdrawn.connect(withdrawn.append)
        self.controller.toast.connect(toasts.append)
        self.controller._workspace_executor = FakeExecutor({'ok': True, 'exists': True, 'isDirectory': True}, gate)
        with patch.object(self.controller._remote_environments, 'rows', lambda: [{'name': 'devbox', 'state': 'connecting'}]):
            self.assertTrue(self.controller.openProject('remote1'))
            self.assertEqual(toasts, ['正在连接服务器：devbox.example'])
            self.assertTrue(self.controller.openProject('local1'))
        self.assertEqual(withdrawn, ['正在连接服务器：devbox.example'])
        gate.set()
        self.assertTrue(wait_until(lambda: not self.controller._remote_folder_check._latest))

    def test_sidebar_rows_carry_the_remote_fields_the_badge_uses(self):
        rows = {row['id']: row for row in self.controller.projectRows if row['kind'] == 'project'}
        remote = next(row for row in rows.values() if row.get('environment'))
        local = next(row for row in rows.values() if not row.get('environment'))
        self.assertEqual((remote['isRemote'], remote['remoteHost'], remote['remoteEnvironment'], remote['remotePath']),
                         (True, 'devbox.example', 'devbox', '/srv/app'))
        self.assertFalse(local['isRemote'])


if __name__ == '__main__':
    unittest.main()
