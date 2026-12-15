"""A remote project's configuration comes from the server, off the UI thread.

Covers the slash menu Skill list, 设置 → MCP → 当前项目 (real McpPanel.qml on
the real controller), and task-record file checks and previews. The server is a
fake remote service; nothing here opens a window or a network connection.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
os.environ.setdefault('QSG_RHI_BACKEND', 'software')

from tests.test_preview_channel import isolated_test_module, qt_application
from PySide6.QtCore import QObject, QEventLoop, QTimer, QUrl, Signal
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem, QQuickWindow  # noqa: F401  Register visual-parent wrappers.
import shiboken6

REMOTE = {'environment': 'devbox', 'host': 'devbox', 'platform': 'linux', 'remotePath': '/srv/app'}
SERVER_MCP = '{\n  "mcpServers": {\n    "server-tools": {"command": "node", "args": ["tools.mjs"]}\n  }\n}\n'
SERVER_SKILL = {'name': 'deploy-notes', 'description': 'Server deploy notes',
                'filePath': '/srv/app/.pi/skills/deploy-notes/SKILL.md',
                'baseDir': '/srv/app/.pi/skills/deploy-notes', 'disableModelInvocation': False}


def wait_until(predicate, timeout_ms=5000):
    loop = QEventLoop()
    timer = QTimer(); timer.setSingleShot(True); timer.timeout.connect(loop.quit); timer.start(timeout_ms)
    poll = QTimer(); poll.timeout.connect(lambda: loop.quit() if predicate() else None); poll.start(5)
    if not predicate():
        loop.exec()
    poll.stop(); timer.stop()
    return predicate()


# ----- slash menu -------------------------------------------------------------
class _Plugins(QObject):
    changed = Signal()
    sessionPlugins = []

    def skills_enabled(self, record):
        return True


class _Config:
    def __init__(self):
        self.reads = []

    def remote_for(self, record):
        return dict(REMOTE) if record.workspace == 'mirror' else None

    def resources(self, remote, force=False):
        self.reads.append((threading.current_thread() is threading.main_thread(), dict(remote)))
        return {'skills': [SERVER_SKILL]}


class _SlashBackend(QObject):
    viewChanged = Signal()
    jobDone = Signal(str, object)
    appearanceChanged = Signal()
    attachmentsChanged = Signal()
    toast = Signal(str)

    def __init__(self):
        super().__init__()
        self._closing = False
        self.language = 'zh'
        self._release = Path('.')
        self._view = SimpleNamespace(key='remote-chat', workspace='mirror', skill_modes={}, known_skills={},
                                     cowork='', attachments=[])
        self.store = SimpleNamespace(data={'agent': {}})
        self.desktopPlugins = _Plugins(self)
        self.piManagement = SimpleNamespace(_context=lambda: (self._release, '.', '.', {}))
        self.remoteProjectConfig = _Config()
        self.jobs = []

    def _job(self, name, work):
        self.jobs.append((name, work))


class SlashMenuRemoteSkillTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = qt_application()

    def setUp(self):
        from app.slash_commands import SlashCommands
        self.b = _SlashBackend()
        self.commands = SlashCommands(self.b)

    def run_job(self):
        name, work = self.b.jobs[-1]
        box = {}
        worker = threading.Thread(target=lambda: box.update(value=work()))
        with patch('app.slash_commands.skill_command', side_effect=lambda *a, **k: {'ok': True, 'skills': [
                {'id': 'server', 'name': SERVER_SKILL['name'], 'path': SERVER_SKILL['filePath'], 'attached': True,
                 'description': SERVER_SKILL['description'], 'scope': 'project', 'remote': True,
                 'seen': k.get('remoteProject')}]}) as command:
            worker.start(); worker.join(5)
        return name, box['value'], command

    def test_remote_skill_list_reads_the_server_on_the_worker_and_keeps_the_session_key(self):
        self.commands.refresh()
        self.assertEqual(len(self.b.jobs), 1)
        # Nothing reached the server while the slot ran on the UI thread.
        self.assertEqual(self.b.remoteProjectConfig.reads, [])
        name, value, command = self.run_job()
        self.assertEqual(self.b.remoteProjectConfig.reads, [(False, REMOTE)])
        self.assertEqual(command.call_args.kwargs['remoteProject'], {'skills': [SERVER_SKILL]})
        self.commands.finished(name, {'ok': True, 'value': value})
        rows = [row for row in self.commands.entries if row['group'] == '技能']
        self.assertEqual([(row['title'], row['path'], row['scope'], row['remote']) for row in rows],
                         [('deploy-notes', SERVER_SKILL['filePath'], '项目', True)])

    def test_a_late_answer_for_another_chat_is_dropped(self):
        self.commands.refresh()
        name, value, _ = self.run_job()
        self.b._view = SimpleNamespace(key='other-chat', workspace='mirror', skill_modes={}, known_skills={},
                                       cowork='', attachments=[])
        self.commands.finished(name, {'ok': True, 'value': value})
        self.assertFalse(any(row['group'] == '技能' for row in self.commands.entries))
        self.assertEqual(len(self.b.jobs), 2, 'the new chat asks again with its own key')

    def test_the_menu_reports_loading_until_the_list_arrives(self):
        self.assertFalse(self.commands.loading)
        self.commands.refresh()
        self.assertTrue(self.commands.loading)
        name, value, _ = self.run_job()
        self.commands.finished(name, {'ok': True, 'value': value})
        self.assertFalse(self.commands.loading)

    def test_opening_a_remote_project_prepares_the_list_before_the_menu_opens(self):
        prefetched = []
        self.b.remoteProjectConfig.prefetch = lambda record: prefetched.append(record.key)
        self.b._remote_project_for_workspace = lambda workspace: dict(REMOTE) if workspace == 'mirror' else None
        self.b.viewChanged.emit()
        self.assertEqual(prefetched, ['remote-chat'])
        self.assertEqual([name for name, _ in self.b.jobs], ['slash-skills'])
        self.assertTrue(self.commands.loading)
        # A local project does neither.
        self.b._view = SimpleNamespace(key='local-chat', workspace='local', skill_modes={}, known_skills={},
                                       cowork='', attachments=[])
        name, value, _ = self.run_job()
        self.commands.finished(name, {'ok': True, 'value': value})
        self.b.viewChanged.emit()
        self.assertEqual(prefetched, ['remote-chat'])

    def test_prompt_templates_are_not_menu_rows_or_sent_as_messages(self):
        # The desktop menu lists commands, Widgets and Skills only, for local and remote
        # projects alike; a typed "/name" goes to execute(), which never sends it to Pi.
        self.commands.refresh()
        name, value, _ = self.run_job()
        self.commands.finished(name, {'ok': True, 'value': value})
        self.assertEqual({row['group'] for row in self.commands.entries}, {'命令', '技能'})
        self.b.busy = self.b.kernelBusy = False
        self.b._command_pi = Mock(return_value=True)
        toasts = []
        self.b.toast.connect(toasts.append)
        self.assertFalse(self.commands.execute('/devcheck-cmd'))
        self.b._command_pi.assert_not_called()
        self.assertEqual(toasts, ['请选择命令、Widget 或技能 / Choose a command, Widget or Skill'])

    def test_a_failed_read_ahead_shows_nothing_until_the_menu_is_opened(self):
        toasts = []
        self.b.toast.connect(toasts.append)
        self.b.remoteProjectConfig.prefetch = lambda record: None
        self.b._remote_project_for_workspace = lambda workspace: dict(REMOTE)
        failure = {'ok': False, 'value': 'Remote request timed out'}
        # Opening the remote project reads the list ahead of time; its timeout is silent.
        self.b.viewChanged.emit()
        self.assertEqual([name for name, _ in self.b.jobs], ['slash-skills'])
        self.commands.finished('slash-skills', failure)
        self.assertEqual(toasts, [])
        # The user opens "/": a new read, and its failure is reported.
        self.commands.refresh()
        self.assertEqual(len(self.b.jobs), 2)
        self.commands.finished('slash-skills', failure)
        self.assertEqual(toasts, ['无法读取技能列表 / Could not read Skills: Remote request timed out'])
        # Opening "/" while the read ahead is still running makes that read report.
        self.b.viewChanged.emit()
        self.commands.refresh()
        self.assertEqual(len(self.b.jobs), 3)
        self.commands.finished('slash-skills', failure)
        self.assertEqual(len(toasts), 2)

    def test_choosing_a_server_skill_attaches_the_server_folder(self):
        self.commands.refresh()
        name, value, _ = self.run_job()
        self.commands.finished(name, {'ok': True, 'value': value})
        row = next(row for row in self.commands.entries if row['group'] == '技能')
        self.assertTrue(self.commands.choose(row['id']))
        self.assertEqual(len(self.b._view.attachments), 1)
        item = self.b._view.attachments[0]
        self.assertEqual({key: item[key] for key in ('name', 'path', 'kind', 'source', 'environment', 'serverPath')},
                         {'name': 'deploy-notes', 'path': SERVER_SKILL['baseDir'], 'kind': 'folder', 'source': 'remote',
                          'environment': 'devbox', 'serverPath': SERVER_SKILL['baseDir']})


# ----- 设置 → MCP → 当前项目 -----------------------------------------------------
class McpPanelRemoteProjectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = qt_application()

    def setUp(self):
        from app.controller import Controller
        from app.pi_sessions import SessionState
        from app.storage import Store
        self.temporary = tempfile.TemporaryDirectory(prefix='umeko-remote-config-')
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.mirror = self.directory / 'mirror'
        self.mirror.mkdir()
        # A local file in the mirror folder must never be shown or written.
        (self.mirror / '.pi').mkdir()
        (self.mirror / '.pi' / 'mcp.json').write_text('{"mcpServers":{"mirror-decoy":{"command":"x"}}}', encoding='utf-8')
        environment = patch.dict(os.environ, {'UMEKO_DATA_DIR': str(self.directory / 'profile'),
                                              'PI_CODING_AGENT_DIR': str(self.directory / 'agent')})
        environment.start(); self.addCleanup(environment.stop)
        seed = Store()
        seed.data['agent'].update(agentDir=str(self.directory / 'agent'))
        seed.data['ui']['language'] = 'zh'
        seed.data['projects'].append({'path': str(self.mirror), 'name': 'app', 'environment': 'devbox',
                                      'remotePath': '/srv/app', 'remoteHost': 'devbox', 'remotePlatform': 'linux'})
        seed.save()
        self.enterContext(patch('app.local_capabilities.LocalCapabilities.refresh', lambda _: None))
        self.controller = Controller(ROOT)
        self.addCleanup(self.controller.close)
        c = self.controller
        self.gate = threading.Event()
        self.service_calls = []
        def service(method, params=None, *, timeout=120.0):
            self.service_calls.append((method, dict(params or {}), threading.current_thread() is threading.main_thread()))
            if method == 'projectResources':
                self.gate.wait(5)
                return {'ok': True, 'remotePath': '/srv/app', 'skills': [SERVER_SKILL],
                        'mcp': {'path': '/srv/app/.pi/mcp.json', 'text': self.server_text}}
            return {'ok': False, 'error': 'unexpected'}
        self.server_text = SERVER_MCP
        self.enterContext(patch.object(c._remote_service, 'call', side_effect=service))
        self.writes = []
        def execute(session, operation, args=None):
            self.writes.append((session.get('workspace'), operation, dict(args or {})))
            if operation == 'workspace.writeFile':
                self.server_text = args['content']
            return {'ok': True}
        self.enterContext(patch.object(c._workspace_executor, 'execute', side_effect=execute))
        self.command = self.enterContext(patch.object(c, '_command_pi', return_value=True))
        self.toasts = []
        c.toast.connect(self.toasts.append)
        record = SessionState(id='remote-chat', title='remote', workspace=str(self.mirror), provider='', model='')
        c._sessions.append({'id': record.id, 'title': record.id, 'file': '', 'workspace': str(self.mirror)})
        c.store.data['sessionMeta'][record.id] = {'unread': False}
        c._pool.touch(record)
        self.record = record
        c.openSession(record.id)

    def load_panel(self):
        self.engine = QQmlApplicationEngine()
        self.addCleanup(lambda: shiboken6.delete(self.engine))
        self.warnings = []
        self.engine.warnings.connect(lambda errors: self.warnings.extend(error.toString() for error in errors))
        self.engine.rootContext().setContextProperty('backend', self.controller)
        source = '''import QtQuick
import QtQuick.Controls
import "QML_DIRECTORY" as Umeko
ApplicationWindow {
    width: 900; height: 700; visible: true
    Umeko.McpPanel { objectName: "panel"; width: parent.width }
}'''.replace('QML_DIRECTORY', QUrl.fromLocalFile(str(ROOT / 'app/qml')).toString())
        self.engine.loadData(source.encode('utf-8'))
        self.assertTrue(self.engine.rootObjects(), '\n'.join(self.warnings))
        self.window = self.engine.rootObjects()[0]
        return self.find('panel')

    def find(self, name):
        pending = [self.window]
        while pending:
            item = pending.pop()
            if item.objectName() == name:
                return item
            pending.extend(item.children())
            if hasattr(item, 'childItems'):
                pending.extend(item.childItems())
        self.fail('Missing QML object: ' + name)

    def test_project_config_loads_from_the_server_off_the_ui_thread(self):
        c = self.controller
        # Opening the remote project already started a background read of its configuration.
        self.assertTrue(wait_until(lambda: any(row[0] == 'projectResources' for row in self.service_calls)))
        self.assertTrue(c.remoteProjectConfig.remote)
        # The synchronous slot never waits for the server.
        self.assertEqual(json.loads(c.readMcp('project')), {'mcpServers': {}})
        panel = self.load_panel()
        panel.setProperty('scope', 'project')
        self.application.processEvents()
        self.assertTrue(panel.property('projectLoading'))
        self.assertFalse(self.find('mcpSaveButton').property('enabled'))
        self.assertEqual(self.find('mcpSaveButton').property('text'), '保存到服务器')
        self.assertEqual(self.find('mcpRemoteNote').property('text'), '正在读取服务器上的配置…')
        self.assertEqual(self.find('mcpConfigPathLabel').property('text'), 'devbox:/srv/app/.pi/mcp.json')
        self.gate.set()
        self.assertTrue(wait_until(lambda: not panel.property('projectLoading')))
        self.assertEqual(panel.property('projectSaved'), SERVER_MCP)
        self.assertTrue(self.find('mcpSaveButton').property('enabled'))
        self.assertIn('不会在这台电脑上启动', self.find('mcpRemoteNote').property('text'))
        reads = [row for row in self.service_calls if row[0] == 'projectResources']
        self.assertTrue(reads)
        self.assertTrue(all(row[2] is False for row in reads), 'server reads run on worker threads')
        self.assertEqual(reads[-1][1]['remotePath'], '/srv/app')
        # An answer to an older request never replaces what the panel shows.
        c.remoteProjectConfig.mcpLoaded.emit('older-request', self.record.key,
                                             {'ok': True, 'text': '{"mcpServers": {"stale": {}}}'})
        self.application.processEvents()
        self.assertEqual(panel.property('projectSaved'), SERVER_MCP)
        self.assertEqual(self.warnings, [])

    def test_showing_the_panel_again_rereads_the_server_file(self):
        # Same rule as a local project: load() runs when the panel is shown again and has no
        # unsaved edits, and a remote load always reads the server (resources(force=True)).
        self.gate.set()
        panel = self.load_panel()
        panel.setProperty('scope', 'project')
        self.assertTrue(wait_until(lambda: panel.property('projectSaved') == SERVER_MCP))
        changed = '{\n  "mcpServers": {}\n}\n'
        self.server_text = changed
        panel.setProperty('visible', False)
        self.application.processEvents()
        panel.setProperty('visible', True)
        self.assertTrue(wait_until(lambda: panel.property('projectSaved') == changed))
        self.assertEqual(self.find('mcpJsonEditor').property('text'), changed)
        self.assertEqual(self.warnings, [])

    def test_save_writes_the_server_file_and_starts_nothing_here(self):
        c = self.controller
        self.gate.set()
        new_text = json.dumps({'mcpServers': {'server-tools': {'command': 'node', 'args': ['v2.mjs']}}})
        saved = []
        c.remoteProjectConfig.mcpSaved.connect(lambda *row: saved.append(row))
        # The running Pi of this chat keeps running: no retire, no new inspect process.
        retire = self.enterContext(patch.object(c._pool, 'retire'))
        writes = []
        self.enterContext(patch.object(c._pool, 'write', side_effect=lambda record, payload: writes.append((record, payload))))
        with patch('app.windows_job.run_managed', return_value=SimpleNamespace(stdout='{"ok": true}')) as check:
            c.saveMcp('project', new_text)
            self.assertTrue(self.record.operation)
            self.assertTrue(wait_until(lambda: saved))
        self.assertTrue(saved[0][2]['ok'], saved)
        self.assertTrue(any('--check-mcp' in call.args[0] for call in check.call_args_list), check.call_args_list)
        write = [row for row in self.writes if row[1] == 'workspace.writeFile']
        self.assertEqual(len(write), 1)
        self.assertEqual(write[0][0], str(self.mirror))
        self.assertEqual(write[0][2]['path'], '.pi/mcp.json')
        self.assertEqual(json.loads(write[0][2]['content']), json.loads(new_text))
        # The local mirror copy is untouched.
        self.assertIn('mirror-decoy', (self.mirror / '.pi' / 'mcp.json').read_text(encoding='utf-8'))
        self.assertFalse(self.record.operation)
        self.assertTrue(any('不会在这台电脑上启动' in text for text in self.toasts), self.toasts)
        self.assertFalse(any(call.args and call.args[0] == 'mcp-command' for call in self.command.call_args_list))
        self.assertEqual([(row['name'], row.get('state'), row.get('remote')) for row in self.record.resources.get('mcp', [])],
                         [('server-tools', 'remote', True)])
        retire.assert_not_called()
        self.assertFalse(any(call.args and call.args[0] == 'inspect' for call in self.command.call_args_list),
                         self.command.call_args_list)
        self.assertFalse(self.record.stale)
        # The running Pi gets the new list as data only.
        self.assertEqual([(record, payload['type'], json.loads(payload['remoteProjectMcp'])) for record, payload in writes],
                         [(self.record, 'resources', json.loads(new_text))])

    def test_saving_unchanged_content_leaves_the_server_file_alone(self):
        c = self.controller
        self.gate.set()
        saved = []
        c.remoteProjectConfig.mcpSaved.connect(lambda *row: saved.append(row))
        retire = self.enterContext(patch.object(c._pool, 'retire'))
        with patch('app.windows_job.run_managed', return_value=SimpleNamespace(stdout='{"ok": true}')):
            # Same JSON value, different layout.
            c.saveMcp('project', json.dumps(json.loads(SERVER_MCP)))
            self.assertTrue(wait_until(lambda: saved))
        self.assertTrue(saved[0][2]['ok'] and saved[0][2]['unchanged'], saved)
        self.assertEqual([row for row in self.writes if row[1] == 'workspace.writeFile'], [])
        self.assertTrue(any('没有重写' in text for text in self.toasts), self.toasts)
        self.assertFalse(self.record.operation)
        retire.assert_not_called()

    def test_task_record_preview_of_a_server_file_downloads_it_first(self):
        from app.task_records import versions_of
        c = self.controller
        self.gate.set()
        store = c._task_records._storage()
        task = store.create('Report', 'project', str(self.mirror))
        attempt = store.begin(task, str(self.mirror), '', '', [])
        store.files(attempt, 'submitted', 'delivery', versions_of([{'path': '/srv/app/out/report.md'}], dict(REMOTE), str(self.mirror)))
        cached = self.directory / 'cache-report.md'
        cached.write_text('# report', encoding='utf-8')
        previews, opened = [], []
        def preview(remote, path):
            previews.append((threading.current_thread() is threading.main_thread(), remote['remotePath'], path))
            return {'ok': True, 'localPath': str(cached), 'name': 'report.md'}
        self.enterContext(patch.object(c._workspace_executor, 'preview_server_file', side_effect=preview))
        c.widgetDocumentRequested.connect(lambda *row: opened.append(row))
        self.assertTrue(c.remoteProjectConfig.previewRecordedFile('/srv/app/out/report.md', 'report.md'))
        self.assertTrue(wait_until(lambda: opened))
        self.assertEqual(previews, [(False, '/srv/app', '/srv/app/out/report.md')])
        self.assertEqual(opened, [(str(cached), 'report.md', 'file', 'task-records')])
        # A local file of a task record is previewed as before.
        self.assertFalse(c.remoteProjectConfig.previewRecordedFile(str(cached), 'report.md'))

    def test_a_cut_server_image_of_a_task_record_never_reaches_the_image_viewer(self):
        from app.task_records import versions_of
        c = self.controller
        self.gate.set()
        store = c._task_records._storage()
        task = store.create('Chart', 'project', str(self.mirror))
        attempt = store.begin(task, str(self.mirror), '', '', [])
        store.files(attempt, 'submitted', 'delivery', versions_of([{'path': '/srv/app/out/chart.png'}], dict(REMOTE), str(self.mirror)))
        cached = self.directory / 'chart.png'
        cached.write_bytes(b'\x89PNG\r\n\x1a\n' + b'\0' * 64)
        self.enterContext(patch.object(c._workspace_executor, 'preview_server_file', return_value={
            'ok': True, 'localPath': str(cached), 'name': 'chart.png', 'serverPath': '/srv/app/out/chart.png',
            'size': 12 * 1024 * 1024, 'truncated': True}))
        opened = []
        c.widgetDocumentRequested.connect(lambda *row: opened.append(row))
        self.assertTrue(c.remoteProjectConfig.previewRecordedFile('/srv/app/out/chart.png', 'chart.png'))
        self.assertTrue(wait_until(lambda: '图片超过 10 MiB，无法在查看器中预览' in self.toasts))
        self.application.processEvents()
        self.assertEqual(opened, [])

    def test_the_slash_menu_says_loading_instead_of_no_matches(self):
        self.engine = QQmlApplicationEngine()
        self.addCleanup(lambda: shiboken6.delete(self.engine))
        self.warnings = []
        self.engine.warnings.connect(lambda errors: self.warnings.extend(error.toString() for error in errors))
        self.engine.rootContext().setContextProperty('backend', self.controller)
        source = '''import QtQuick
import QtQuick.Controls
import "QML_DIRECTORY" as Umeko
ApplicationWindow {
    id: window
    width: 600; height: 400; visible: true
    property bool busy: true
    Umeko.CompactCommandMenu { objectName: "menu"; width: 500; entries: []; query: "/devcheck"; loading: window.busy }
}'''.replace('QML_DIRECTORY', QUrl.fromLocalFile(str(ROOT / 'app/qml')).toString())
        self.engine.loadData(source.encode('utf-8'))
        self.assertTrue(self.engine.rootObjects(), '\n'.join(self.warnings))
        self.window = self.engine.rootObjects()[0]
        empty = self.find('compactCommandMenuEmpty')
        self.assertEqual(empty.property('text'), '正在读取技能…')
        self.window.setProperty('busy', False)
        self.assertEqual(empty.property('text'), '没有匹配项')
        self.assertEqual(self.warnings, [])

    def test_reconnect_of_a_server_entry_is_refused_with_the_reason(self):
        c = self.controller
        self.record.resources['mcp'] = [{'name': 'server-tools', 'scope': 'project', 'state': 'remote', 'remote': True}]
        c.reconnectMcp('server-tools')
        self.assertFalse(any(call.args and call.args[0] == 'mcp-command' for call in self.command.call_args_list))
        self.assertTrue(any('不会在这台电脑上启动' in text for text in self.toasts), self.toasts)


class SharedServerReadTests(unittest.TestCase):
    def test_a_read_already_running_is_shared(self):
        from app.remote_project_config import RemoteProjectConfig
        qt_application()
        gate, calls = threading.Event(), []
        def call(method, params=None, *, timeout=0):
            calls.append(method)
            gate.wait(5)
            return {'ok': True, 'skills': [SERVER_SKILL]}
        class Backend(QObject):
            viewChanged = Signal()
        backend = Backend()
        backend._remote_service = SimpleNamespace(call=call)
        config = RemoteProjectConfig(backend)
        results = []
        threads = [threading.Thread(target=lambda: results.append(config.resources(dict(REMOTE)))) for _ in range(3)]
        for thread in threads:
            thread.start()
        self.assertTrue(wait_until(lambda: len(calls) >= 1))
        gate.set()
        for thread in threads:
            thread.join(5)
        self.assertEqual(calls, ['projectResources'])
        self.assertEqual([row['skills'] for row in results], [[SERVER_SKILL]] * 3)
        config.close()


# ----- 「工具与 MCP」 add/remove in a remote project ----------------------------------------
class ToolsPageServerFileTests(unittest.TestCase):
    """The existing Pi check/commit runs on a copy of the server file; only a real change is written back."""

    def setUp(self):
        self.server = {'text': SERVER_MCP}
        self.writes = []
        test = self
        class Config:
            def resources(self, remote, force=False):
                return {'mcp': {'path': '/srv/app/.pi/mcp.json', 'text': test.server['text']}}
            def invalidate(self, remote):
                pass
            def remember_mcp(self, remote, text):
                pass
        class Executor:
            def execute(self, session, operation, args):
                test.writes.append((session, operation, args))
                return {'ok': True}
        self.controller = SimpleNamespace(remoteProjectConfig=Config(), _workspace_executor=Executor())
        self.context = {'workspace': 'mirror'}

    def run_copy(self, action, change):
        from app.remote_mcp import run_on_server_copy
        seen = {}
        def run_local(staged):
            target = Path(staged) / '.pi' / 'mcp.json'
            seen['before'] = target.read_text(encoding='utf-8')
            seen['staged'] = Path(staged)
            change(target)
            return {'ok': True}
        result = run_on_server_copy(self.controller, self.context, dict(REMOTE), action, run_local)
        self.assertFalse(seen['staged'].exists(), 'the local copy is removed')
        return result, seen

    def test_commit_writes_the_changed_copy_to_the_server(self):
        updated = '{"mcpServers": {}}\n'
        result, seen = self.run_copy('mcp-remove', lambda target: target.write_text(updated, encoding='utf-8'))
        self.assertEqual(seen['before'], SERVER_MCP)
        self.assertTrue(result['ok'])
        self.assertEqual(result['remoteText'], updated, 'the new text is shown without restarting Pi')
        self.assertEqual(self.writes, [({'workspace': 'mirror'}, 'workspace.writeFile',
                                        {'path': '.pi/mcp.json', 'content': updated})])

    def test_check_never_writes(self):
        result, _ = self.run_copy('mcp-check', lambda target: target.write_text('{}', encoding='utf-8'))
        self.assertTrue(result['ok'])
        self.assertEqual(self.writes, [])

    def test_a_server_file_changed_meanwhile_is_not_overwritten(self):
        def change(target):
            target.write_text('{"mcpServers": {}}', encoding='utf-8')
            self.server['text'] = '{"mcpServers": {"someone-else": {"command": "y"}}}'
        result, _ = self.run_copy('mcp-add', change)
        self.assertEqual(result, {'ok': False, 'issue': {'code': 'changed'}})
        self.assertEqual(self.writes, [])


# ----- Skill manager: server Skill folders ----------------------------------------------
class ServerSkillFolderTests(unittest.TestCase):
    def setUp(self):
        import base64
        self.calls = []
        files = {'/srv/app/.pi/skills/deploy-notes': [
                     {'name': 'SKILL.md', 'path': '/srv/app/.pi/skills/deploy-notes/SKILL.md', 'isFile': True, 'size': 40},
                     {'name': 'scripts', 'path': '/srv/app/.pi/skills/deploy-notes/scripts', 'isDirectory': True}],
                 '/srv/app/.pi/skills/deploy-notes/scripts': [
                     {'name': 'run.sh', 'path': '/srv/app/.pi/skills/deploy-notes/scripts/run.sh', 'isFile': True, 'size': 9}]}
        test = self
        class Executor:
            def execute(self, session, operation, args):
                test.calls.append((operation, dict(args)))
                if operation == 'workspace.stat':
                    return {'ok': True, 'exists': args['path'].endswith('SKILL.md'), 'isFile': True}
                if operation == 'workspace.readFile':
                    return {'ok': True, 'dataBase64': base64.b64encode('---\nname: deploy-notes\n---\nSteps'.encode()).decode()}
                if operation == 'workspace.readDir':
                    return {'ok': True, 'entries': files.get(args['path'], [])}
                return {'ok': True}
        self.executor = Executor()
        self.record = SimpleNamespace(workspace='mirror')
        from app.remote_skills import folder_approvals
        rows = [{'id': 'a', 'remote': True, 'directory': '/srv/app/.pi/skills/deploy-notes',
                 'path': '/srv/app/.pi/skills/deploy-notes/SKILL.md'},
                {'id': 'outside', 'remote': True, 'directory': '/etc/other', 'path': '/etc/other/SKILL.md'}]
        self.approvals = folder_approvals(rows, dict(REMOTE))

    def test_only_folders_inside_the_server_project_are_approved(self):
        self.assertEqual(sorted(self.approvals), ['a'])
        self.assertEqual(self.approvals['a']['root'], '/srv/app/.pi/skills')

    def test_preview_lists_the_whole_server_folder(self):
        from app.remote_skills import preview
        value = preview(self.executor, self.record, self.approvals['a'], 'a')
        self.assertIn('Steps', value['markdown'])
        self.assertEqual(value['files'], [{'path': 'SKILL.md', 'size': 40}, {'path': 'scripts/run.sh', 'size': 9}])

    def test_rename_and_delete_act_on_the_server(self):
        from app.remote_skills import delete, rename
        self.assertEqual(rename(self.executor, self.record, self.approvals['a'], 'release-notes'),
                         '/srv/app/.pi/skills/release-notes')
        self.assertIn(('workspace.rename', {'path': '/srv/app/.pi/skills/deploy-notes',
                                            'destination': '/srv/app/.pi/skills/release-notes'}), self.calls)
        delete(self.executor, self.record, self.approvals['a'])
        self.assertIn(('workspace.remove', {'path': '/srv/app/.pi/skills/deploy-notes', 'recursive': True}), self.calls)


# ----- task records -----------------------------------------------------------------
class TaskRecordRemoteFileTests(unittest.TestCase):
    def test_server_paths_are_recorded_and_checked_on_the_server(self):
        from app import task_records
        from app.task_records import TaskStore, versions_of
        with tempfile.TemporaryDirectory(prefix='umeko-remote-tasks-') as directory:
            mirror = str(Path(directory) / 'mirror')
            versions = versions_of([{'path': '/srv/app/out/report.md'}, {'path': 'notes/todo.md'},
                                    {'path': '/srv/app/out/report.md'}, {'kind': 'web', 'path': 'https://example.invalid'}],
                                   dict(REMOTE), mirror)
            self.assertEqual([row[:2] for row in versions],
                             [('/srv/app/out/report.md', 'unverified'), ('/srv/app/notes/todo.md', 'unverified')])
            self.assertTrue(versions[0][2].startswith(task_records.REMOTE_VERSION))
            store = TaskStore(Path(directory) / 'tasks.sqlite3')
            task = store.create('Report', 'project', mirror)
            attempt = store.begin(task, mirror, '', '', [])
            store.files(attempt, 'submitted', 'delivery', versions)
            checked = []
            def checker(remote, path):
                checked.append((remote['environment'], remote['remotePath'], path))
                return 'missing' if path.endswith('todo.md') else 'unverified'
            task_records.set_remote_checker(checker)
            try:
                states = {row['path']: row['state'] for row in store.check_files(task, attempt)}
            finally:
                task_records.set_remote_checker(None)
            self.assertEqual(states, {'/srv/app/out/report.md': 'unverified', '/srv/app/notes/todo.md': 'missing'})
            self.assertEqual(sorted(checked), [('devbox', '/srv/app', '/srv/app/notes/todo.md'),
                                               ('devbox', '/srv/app', '/srv/app/out/report.md')])

    def test_local_files_keep_their_local_versions(self):
        from app.task_records import versions_of
        with tempfile.TemporaryDirectory(prefix='umeko-remote-tasks-') as directory:
            local = Path(directory) / 'local.txt'
            local.write_text('x', encoding='utf-8')
            rows = versions_of([{'path': str(local), 'source': 'local'}], dict(REMOTE), directory)
            self.assertEqual(rows[0][:2], (str(local), 'available'))
            self.assertEqual(versions_of([{'path': str(local)}])[0][:2], (str(local), 'available'))


class WidgetDocumentHandlerTests(unittest.TestCase):
    """Runs the real onWidgetDocumentRequested body of Main.qml against stand-ins."""

    @classmethod
    def setUpClass(cls):
        cls.application = qt_application()

    def run_handler(self, calls):
        import re
        main = (ROOT / 'app/qml/Main.qml').read_text(encoding='utf-8')
        match = re.search(r'function onWidgetDocumentRequested\(path, title, kind, widget\) \{\n(.*?)\n        \}\n', main, re.S)
        self.assertIsNotNone(match)
        source = '''import QtQuick
QtObject {
    property var log: []
    property string result: ""
    property var backend: ({
        remoteProjectConfig: { previewRecordedFile: (path, title) => path.startsWith("/srv/") },
        chatboxFileInfo: path => path.endsWith(".png") ? {kind: "image", preview: path.indexOf("cut") < 0 ? "file:///" + path : "",
                                                             previewNote: "cut image"} : {kind: "file"},
        toast: message => log.push(["toast", message])
    })
    property var window: ({
        previewChatImage: info => log.push(["image", info.preview]),
        previewChatDocument: (document, widget) => log.push(["document", document.path, widget])
    })
    function handle(path, title, kind, widget) {
BODY
    }
    Component.onCompleted: {
        for (const row of CALLS) { log = []; handle(row[0], row[1], "file", row[2]); result += JSON.stringify(log) + "\\n" }
    }
}'''.replace('BODY', match.group(1)).replace('CALLS', json.dumps(calls))
        engine = QQmlApplicationEngine()
        self.addCleanup(lambda: shiboken6.delete(engine))
        warnings = []
        engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))
        engine.loadData(source.encode('utf-8'))
        self.assertTrue(engine.rootObjects(), '\n'.join(warnings))
        return [json.loads(line) for line in engine.rootObjects()[0].property('result').splitlines()]

    def test_task_record_server_files_go_to_the_server_preview_and_images_keep_the_upstream_path(self):
        self.assertEqual(self.run_handler([
            ['/srv/app/out/chart.png', 'chart.png', 'task-records'],
            ['C:/cache/chart.png', 'chart.png', 'task-records'],
            ['C:/cache/cut.png', 'cut.png', 'task-records'],
            ['C:/work/report.md', 'report.md', 'task-records'],
        ]), [
            [],
            [['image', 'file:///C:/cache/chart.png']],
            [['toast', 'cut image']],
            [['document', 'C:/work/report.md', 'task-records']],
        ])


def load_tests(loader, tests, pattern):
    # The QML cases need their own QApplication process, as in test_session_settings_display.
    if __name__ == '__main__':
        return tests
    class Isolated(unittest.TestCase):
        def runTest(self):
            isolated_test_module(self, Path(__file__))
    return unittest.TestSuite([Isolated()])


if __name__ == '__main__':
    unittest.main(verbosity=2)
