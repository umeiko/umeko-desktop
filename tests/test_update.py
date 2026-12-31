"""Real process failures and cancellation must leave the updater usable."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from PySide6.QtCore import QCoreApplication, QObject, QProcess
from PySide6.QtTest import QTest
from app.update import AppUpdater, UpdateInstaller, _installer_alive
from app.pi_runtime import node_executable

APP = QCoreApplication.instance() or QCoreApplication([])

class UpdateTests(unittest.TestCase):
    def test_macos_managed_snapshot_batches_all_workers(self):
        from app.update import _managed_processes
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        children = []
        for _ in range(3):
            child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], creationflags=flags)
            self.addCleanup(child.wait, 5)
            self.addCleanup(child.terminate)
            children.append(child)
        pids = [child.pid for child in children]
        with (patch('app.windows_job.managed_children', return_value=children),
              patch('app.update.subprocess.check_output', wraps=subprocess.check_output) as ps):
            if sys.platform != 'darwin':
                # Replay the macOS C-locale ps layout on hosts without BSD ps.
                ps.return_value = ''.join(f' {pid} Wed Dec  2 09:01:02 2026 /Applications/Umeko Test/python\n'
                                          for pid in pids)
            with patch.object(sys, 'platform', 'darwin'):
                rows = _managed_processes(None)
        ps.assert_called_once()
        self.assertEqual(ps.call_args.args[0], ['/bin/ps', '-ww', '-p', ','.join(map(str, pids)),
                                                '-o', 'pid=,lstart=,comm='])
        self.assertLessEqual(ps.call_args.kwargs['timeout'], 0.25)
        self.assertEqual([row['pid'] for row in rows], pids)
        self.assertTrue(all(len(row['start']) == 24 and row['image'] for row in rows))

    def test_snapshot_precedes_spawn_and_final_alive_check_immediately_precedes_commit(self):
        from app import update
        with tempfile.TemporaryDirectory() as temp:
            host, updater, _ = self.setup_updater(Path(temp))
            host.persist_shutdown_recovery = Mock()
            host.hideForUpdate = Mock()
            code = ('import sys,os,pathlib,json,time; '
                    'pathlib.Path(sys.argv[-1]+".ready").write_text(json.dumps(dict(pid=os.getpid()))); '
                    'time.sleep(30)')
            updater.job_file.write_text(json.dumps(dict(helperExe=sys._base_executable, helperArgs=['-c', code])))
            events = Mock()
            with (patch('app.update._managed_processes', wraps=update._managed_processes) as snapshot,
                  patch('app.update.subprocess.Popen', wraps=subprocess.Popen) as spawn,
                  patch('app.update._installer_alive', wraps=_installer_alive) as alive,
                  patch('app.update.save_job', wraps=update.save_job) as save,
                  patch('app.update.detach_subprocess'), patch('app.task_recovery.close_controller_with_reason'),
                  patch('app.update.QGuiApplication.instance')):
                for method, name in [(snapshot,'snapshot'), (spawn,'spawn'), (alive,'alive'), (save,'save')]:
                    events.attach_mock(method, name)
                self.assertTrue(updater.launch_installer())
                child = updater._installer
                try:
                    with (patch.object(child, 'wait', side_effect=AssertionError('blocking wait')),
                          patch('subprocess.check_output', side_effect=AssertionError('late subprocess'))):
                        self.wait(lambda: host.hideForUpdate.called)
                    names = [call[0] for call in events.mock_calls]
                    self.assertEqual(names[:2], ['snapshot', 'spawn'])
                    self.assertEqual(names[-2:], ['alive', 'save'])
                    snapshot.assert_called_once()
                    spawn.assert_called_once()
                    self.assertIn('managedProcesses', json.loads(Path(temp, 'job.json.commit').read_text()))
                finally:
                    child.terminate()
                    child.wait(timeout=5)

    def test_installer_logs_discovery_and_stderr(self):
        with tempfile.TemporaryDirectory() as temp:
            installer = UpdateInstaller(Path(temp), Path(temp, 'job.json'))
            with self.assertLogs(level='WARNING') as logs:
                installer.process.start(node_executable(), ['-e',
                    'console.error("procfs EACCES https://example.org/?token=private-value");'
                    'console.log(JSON.stringify({state:"cleaning",'
                    'discoveryIncomplete:true,inaccessibleCount:2}));process.exitCode=1'])
                self.assertTrue(installer.process.waitForFinished(5000))
            self.assertIn('procfs EACCES', ' '.join(logs.output))
            self.assertNotIn('private-value', ' '.join(logs.output))
            self.assertIn('discoveryIncomplete=True inaccessibleCount=2', ' '.join(logs.output))

    def test_msi_install_refuses_zip_even_if_previously_downloaded(self):
        with tempfile.TemporaryDirectory() as temp:
            host, updater, _ = self.setup_updater(Path(temp))
            with patch('app.update.is_msi_install', return_value=True), patch.object(updater, 'run') as run:
                updater.install({'version': 'v99.0.0'}, {'path': 'portable.zip'})
                run.assert_not_called()
                self.assertEqual(updater.state, 'error')

    @unittest.skipUnless(os.name == 'nt', 'Windows process helper entrypoint')
    def test_process_helper_entrypoint_does_not_start_qt(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(__file__).resolve().parents[1]
            result = subprocess.run([sys.executable, str(root/'main.py'), '--update-process-helper',
                                     str(os.getpid()), temp],
                                    input='{"command":"wait","timeout":0}\n', text=True,
                                    capture_output=True, timeout=10,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual([json.loads(line) for line in result.stdout.splitlines()],
                             [{'state':'ready'}, {'state':'timeout'}])

    def setup_updater(self, root):
        host = QObject(); host.root = root
        updater = AppUpdater(host)
        runtime = root / 'runtime'; runtime.mkdir()
        updater.job_file = root / 'job.json'; updater.job = {}
        updater.job_file.write_text('{}')
        return host, updater, runtime / 'update-engine.mjs'

    def wait(self, predicate):
        for _ in range(300):
            QTest.qWait(10)
            if predicate(): return
        self.fail('update process timed out')

    def test_preflight_loads_the_component_without_starting_desktop_or_handoff(self):
        with tempfile.TemporaryDirectory() as temp:
            job = Path(temp) / 'job.json'
            job.write_text('{"language":"en"}')
            root = Path(__file__).resolve().parents[1]
            program = """
import os, runpy, sys
import PySide6.QtGui as gui
from app.project_info import VERSION

class CheckedApp(gui.QGuiApplication):
    def setWindowIcon(self, icon):
        assert self.applicationVersion() == VERSION
        assert os.name != 'nt' or self.font().family() == 'Microsoft YaHei UI'
        super().setWindowIcon(icon)

gui.QGuiApplication = CheckedApp
sys.modules['app.controller'] = sys.modules['app.webview'] = None
runpy.run_path('main.py', run_name='__main__')
"""
            result = subprocess.run(
                [sys.executable, '-c', program, '--check-installer', str(job)],
                cwd=root, capture_output=True, timeout=30,
                env=dict(os.environ, QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software',
                         UMEKO_PET_TEST_MUTE='1'),
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(Path(str(job) + '.ready').exists())

    def test_failed_commit_and_installer_exit_keep_main_window_open(self):
        for failure in ('commit', 'exit'):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as temp:
                host, updater, _ = self.setup_updater(Path(temp))
                host.persist_shutdown_recovery = Mock()
                host.hideForUpdate = Mock()
                host.close = Mock()
                updater.timer = Mock()
                updater._installer = Mock(pid=42)
                updater._installer.poll.return_value = None
                updater._ready_since = time.monotonic() - 1
                updater.deadline = time.monotonic() + 10
                Path(str(updater.job_file) + '.ready').write_text('{"pid":42}')
                commit = Path(str(updater.job_file) + '.commit')
                if failure == 'commit':
                    commit.mkdir()
                with patch('app.update._installer_alive', side_effect=[True, False]):
                    updater.wait_ready()
                host.persist_shutdown_recovery.assert_called_once_with('update_restart')
                self.assertTrue(Path(str(updater.job_file) + '.cancel').exists())
                self.assertEqual(updater.state, 'error')
                host.hideForUpdate.assert_not_called()
                host.close.assert_not_called()

    def test_engine_failure_before_first_frame_never_acknowledges(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            job = root / 'job.json'
            job.write_text(json.dumps(dict(autoLaunch=False, profileDir=str(root))))
            (root / 'runtime').mkdir()
            (root / 'runtime/update-engine.mjs').write_text('process.exit(1)')
            for missing in (True, False):
                failed = Path(str(job) + ".failed")
                failed.unlink(missing_ok=True)
                installer = UpdateInstaller(root, job)
                if missing:
                    installer.windowRendered()
                program = str(root / 'missing') if missing else node_executable()
                with patch('app.update.node_executable', return_value=program):
                    installer.begin()
                self.wait(lambda: installer.status['state'] == 'error')
                installer.windowRendered()
                saved = json.loads(job.read_text())
                self.assertEqual(saved['installerPid'], os.getpid())
                self.assertEqual(saved['profileDir'], str(root))
                self.assertFalse(Path(str(job) + '.ready').exists())
                self.assertTrue(json.loads(failed.read_text())['message'])

    def test_failure_marker_wins_even_when_installer_is_still_alive(self):
        with tempfile.TemporaryDirectory() as temp:
            host, updater, _ = self.setup_updater(Path(temp))
            host.hideForUpdate = Mock()
            host.toast = Mock()
            updater._installer = Mock()
            updater._installer.poll.return_value = None
            updater.timer = Mock()
            updater.deadline = time.monotonic() + 30
            message = '另一个更新正在使用安装目录。'
            Path(str(updater.job_file)+'.failed').write_text(json.dumps(dict(message=message)))
            with patch('app.update.detach_subprocess'), patch('app.update.QGuiApplication.instance') as app:
                updater.wait_ready()
                app.return_value.quit.assert_not_called()
            host.toast.emit.assert_called_once_with(message)
            host.hideForUpdate.assert_not_called()
            self.assertFalse(Path(str(updater.job_file)+'.commit').exists())

    def test_disappearing_pet_does_not_interrupt_window_hiding(self):
        from app.controller import Controller
        pet, main, gone = Mock(), Mock(), Mock()
        gone.objectName.side_effect = RuntimeError()
        pet.objectName.return_value = 'desktopPet'
        pet.hide.side_effect = RuntimeError()
        main.objectName.return_value = 'mainWindow'
        with patch('app.controller.QGuiApplication.topLevelWindows', return_value=[gone, pet, main]):
            Controller.hideForUpdate(Mock())
        main.hide.assert_called_once()


    def test_child_exiting_after_ready_never_commits_shutdown(self):
        with tempfile.TemporaryDirectory() as temp:
            host, updater, _ = self.setup_updater(Path(temp))
            host.close = Mock()
            host.hideForUpdate = Mock()
            events = []
            updater.changed.connect(events.append)
            code = ("import os,sys,json,pathlib; "
                    "pathlib.Path(sys.argv[-1]+'.identity').write_text(json.dumps([os.getpid(),os.getppid()])); "
                    "pathlib.Path(sys.argv[-1]+'.ready').write_text(json.dumps(dict(pid=os.getpid())))")
            updater.job_file.write_text(json.dumps(dict(helperExe=sys.executable, helperArgs=['-c',code])))
            with patch('app.update.QGuiApplication.instance') as app:
                self.assertTrue(updater.launch_installer())
                child = updater._installer
                self.assertEqual(child.wait(timeout=10), 0)
                pid, parent = json.loads(Path(str(updater.job_file)+'.identity').read_text())
                if os.name == 'nt' and pid != child.pid:
                    self.assertEqual(parent, child.pid)
                else:
                    self.assertEqual(pid, child.pid)
                self.assertEqual(json.loads(Path(str(updater.job_file)+'.ready').read_text()), {'pid':pid})
                self.wait(lambda: updater.state == 'error')
                self.assertFalse(Path(str(updater.job_file)+'.commit').exists())
                self.assertFalse(events[-1]['busy'])
                self.assertFalse(updater.handoff_active())
                host.hideForUpdate.assert_not_called()
                host.close.assert_not_called()
                app.return_value.quit.assert_not_called()

    def test_live_installer_accepts_real_pid_and_rejects_foreign_pid(self):
        code = "import os,sys; print(os.getpid(), flush=True); sys.stdin.read()"
        with subprocess.Popen([sys.executable, '-c', code], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as proc:
            pid = int(proc.stdout.readline())
            self.assertTrue(_installer_alive(proc, pid))
            self.assertFalse(_installer_alive(proc, os.getpid()))
            proc.stdin.close()
            self.assertEqual(proc.wait(timeout=10), 0)
            self.assertFalse(_installer_alive(proc, pid))

    @unittest.skipUnless(os.name == 'nt', 'Windows launcher handoff')
    def test_live_launcher_cannot_commit_for_exited_installer(self):
        code = """
import subprocess, sys
child = subprocess.Popen([sys.executable, '-c', 'pass'], creationflags=subprocess.CREATE_NO_WINDOW)
child.wait(timeout=10)
print(child.pid, flush=True)
sys.stdin.read()
"""
        with subprocess.Popen([sys._base_executable, '-c', code], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True,
                              creationflags=subprocess.CREATE_NO_WINDOW) as launcher:
            pid = int(launcher.stdout.readline())
            self.assertIsNone(launcher.poll())
            self.assertFalse(_installer_alive(launcher, pid))

    def test_migration_cancel_releases_lock_while_parent_is_alive(self):
        from app.data_location import migration_lock_path
        from app.login_session import try_profile_lock
        from app.update import DataMigrationWorker
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, UMEKO_DATA_DIR=temp):
            anchor = Path(temp).resolve()
            job = anchor / 'job.json'
            with subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()'],
                                  stdin=subprocess.PIPE,
                                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as parent:
                worker = DataMigrationWorker(dict(anchor=str(anchor), parentPid=parent.pid), job, None)
                progress = []
                worker.progress.connect(progress.append)
                worker.start()
                try:
                    self.wait(lambda: progress)
                    self.assertEqual(progress[-1]['state'], 'waiting')
                    lock = migration_lock_path(anchor)
                    self.assertIsNone(try_profile_lock(lock))
                    started = time.monotonic()
                    Path(str(job) + '.cancel').touch()
                    self.assertTrue(worker.wait(500))
                    self.assertLess(time.monotonic() - started, .5)
                    self.assertIsNone(parent.poll())
                    self.assertEqual(worker.outcome, {'state': 'cancelled'})
                    released = try_profile_lock(lock)
                    self.assertIsNotNone(released)
                    released.unlock()
                finally:
                    parent.stdin.close()
                    worker.requestInterruption()
                    worker.wait()

    def test_posix_preflight_with_windows_target(self):
        import signal
        from types import SimpleNamespace
        from app.windows_job import DedicatedJob

        class Probe(QProcess):
            if not hasattr(QProcess, 'setUnixProcessParameters'):
                UnixProcessFlag = SimpleNamespace(CreateNewSession=object())

                def setUnixProcessParameters(self, flags):
                    self.flags = flags

            def start(self, program, args):
                self.args = args
                super().start(sys.executable, ['-c', 'import time; time.sleep(10)' if cancel else 'pass'])

        posix = SimpleNamespace(**vars(os))
        posix.name = 'posix'
        posix.killpg = Mock()
        with (patch.object(sys, 'platform', 'win32'), patch('app.windows_job.os', posix),
              patch('app.update.os', posix), patch('app.update.QProcess', Probe),
              patch.object(signal, 'SIGKILL', 9, create=True), tempfile.TemporaryDirectory() as temp):
            job = DedicatedJob()
            self.assertIsNone(job._handle)
            self.assertFalse(job.assign_pid(1))
            self.assertFalse(job.active())
            job.terminate()
            job.close()
            root = Path(temp)
            host, updater, _ = self.setup_updater(root)
            (root / 'installer-runtime').mkdir()
            with patch.object(updater, '_finish_staging') as finish:
                for cancel in (False, True):
                    posix.killpg.side_effect = PermissionError if cancel else ProcessLookupError
                    updater._preflight_installer()
                    probe = updater._probe
                    self.assertNotIn('--wait-for-job', probe.args)
                    if hasattr(probe, 'flags'):
                        self.assertIs(probe.flags, Probe.UnixProcessFlag.CreateNewSession)
                    self.assertTrue(probe.waitForStarted())
                    pid = probe.processId()
                    if cancel:
                        updater._cancel_probe()
                        posix.killpg.assert_any_call(pid, signal.SIGKILL)
                    self.wait(lambda: finish.called)
                    posix.killpg.assert_called_with(pid, 0)
                    finish.assert_called_once_with(not cancel, checked=True, tree_exited=not cancel)
                    finish.reset_mock()
                with patch.object(Probe, 'setUnixProcessParameters', None):
                    updater._preflight_installer()
                    finish.assert_called_once_with(False, checked=True)

    @unittest.skipUnless(os.name == 'nt', 'Windows preflight job')
    def test_preflight_job_errors_leave_unconfirmed_stage_intact(self):
        from app.windows_job import DedicatedJob

        class Probe(QProcess):
            def start(self, program, args):
                super().start(sys.executable, ['-c', 'import time; time.sleep(10)'])

        for failure in ('terminate', 'query', 'both'):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                host, updater, _ = self.setup_updater(root)
                (root / 'installer-runtime').mkdir()
                updater._silent = True
                results = []
                updater.stagingFinished.connect(results.append)
                tree = DedicatedJob()
                with (patch('app.update.DedicatedJob', return_value=tree),
                      patch('app.update.QProcess', Probe),
                      patch.object(tree, 'close', wraps=tree.close) as close,
                      patch.object(tree, 'terminate', side_effect=OSError) as terminate,
                      patch.object(tree, 'active', side_effect=OSError if failure != 'terminate' else None,
                                   return_value=True) as active):
                    updater._preflight_installer()
                    probe = updater._probe
                    self.assertTrue(probe.waitForStarted())
                    with patch.object(probe, 'kill', wraps=probe.kill) as kill:
                        if failure != 'query':
                            updater._cancel_probe()
                            terminate.assert_called_once()
                        else:
                            QProcess.kill(probe)
                        self.wait(lambda: results)
                        kill.assert_called()
                    active.assert_called_once()
                    close.assert_called()
                    self.assertEqual(results, [False])
                    self.assertIsNone(updater._probe)
                    self.assertFalse(updater._silent)
                    self.assertTrue(updater.job_file.exists())

    @unittest.skipUnless(os.name == 'nt', 'Windows preflight job')
    def test_preflight_drain_timeout_preserves_stage_and_resumes_install(self):
        from app.windows_job import DedicatedJob

        class Probe(QProcess):
            def start(self, program, args):
                super().start(sys.executable, ['-c', 'pass'])

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            host, updater, _ = self.setup_updater(root)
            (root / 'installer-runtime').mkdir()
            updater._silent = True
            results = []
            updater.stagingFinished.connect(results.append)
            release, download = {'version': 'v99.0.0'}, {'path': 'portable.zip'}
            with (patch('app.update.QProcess', Probe),
                  patch.object(DedicatedJob, 'active', return_value=True) as active,
                  patch.object(updater, '_discard') as discard,
                  patch.object(updater, '_prepare') as prepare):
                updater._preflight_installer()
                updater.install(release, download)
                prepare.assert_not_called()
                self.wait(lambda: results)
                self.assertEqual(results, [False])
                self.assertFalse(updater._silent)
                self.assertIsNone(updater._probe)
                discard.assert_not_called()
                self.assertTrue(updater.job_file.exists())
                prepare.assert_called_once_with(release, download, True, True)
                polls = active.call_count
                self.assertGreater(polls, 1)
                QTest.qWait(60)
                self.assertEqual(active.call_count, polls)

    def test_immediate_retry_waits_for_cancelled_installer_lock(self):
        self.exercise_staging('retry')

    def test_click_during_staging_joins_worker_and_reuses_runtime(self):
        self.exercise_staging('join')

    def test_warm_click_preserves_preflighted_helper(self):
        self.exercise_staging('warm')

    def test_damaged_stage_is_replaced_before_launch(self):
        for damage in ('missing', 'truncated', 'qml', 'manifest', 'archive', 'junction'):
            if damage == 'junction' and os.name != 'nt':
                continue
            with self.subTest(damage=damage):
                self.exercise_staging(damage)

    def test_cold_click_fails_fast_after_silent_lock_wait_and_failed_preflight(self):
        self.exercise_staging('contention')

    def test_failed_preflight_discards_copy_and_manual_retry_succeeds(self):
        self.exercise_staging('failed')

    def test_target_change_during_preflight_reclaims_obsolete_job(self):
        self.exercise_staging('invalidate')

    @unittest.skipUnless(os.name == 'nt', 'Windows junction alias')
    def test_staging_with_aliased_temp_path(self):
        import _winapi
        with tempfile.TemporaryDirectory() as temp:
            alias = Path(temp) / 'alias'
            target = Path(temp) / 'actual'
            target.mkdir()
            _winapi.CreateJunction(str(target), str(alias))
            with patch.object(tempfile, 'tempdir', str(alias)):
                self.exercise_staging('join')

    def exercise_staging(self, scenario):
        from types import SimpleNamespace
        import shutil
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            root = base / 'Umeko'
            root.mkdir()
            host, updater, script = self.setup_updater(root)
            host.store = SimpleNamespace(directory=base / 'profile', data={})
            host.language = 'zh'
            executable = root / 'Umeko.exe'
            executable.write_bytes(b'app')
            (root / 'build-info.json').write_text('{}')
            runtime = Path(__file__).resolve().parents[1] / 'runtime'
            for name in ('update-engine.mjs', 'update-cleanup.mjs'):
                shutil.copyfile(runtime / name, script.with_name(name))
            if os.name != 'nt':
                # Pre-staging is Windows-only. Mirror the Python platform mock in
                # the fixture's Node process so both sides use the Windows layout
                # and file filter, even on hosts that normally stage a .app.
                script.write_text("Object.defineProperty(process, 'platform', {value: 'win32'});\n"
                                  + script.read_text(encoding='utf-8'), encoding='utf-8')
            release = dict(version='v2')
            download = dict(path=str(base / 'update.zip'), sha256='a' * 64)
            Path(download['path']).write_bytes(b'package')
            for name in ('PySide6/Qt6Network.dll', 'base_library.zip', 'app/qml/Installer.qml'):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'original')
            original_python = sys.executable
            node_executable_path = node_executable()
            events = []
            updater.changed.connect(events.append)
            with (patch.object(sys, 'platform', 'win32'),
                  patch.object(sys, 'frozen', True, create=True),
                  patch.object(sys, 'executable', str(executable)),
                  patch('app.update.node_executable', return_value=node_executable_path),
                  patch('app.update.QStandardPaths.writableLocation', return_value=str(base / 'cache')),
                  patch.object(updater, 'launch_installer') as launch):
                lock = base / '.Umeko.update-lock'
                if scenario == 'retry':
                    from PySide6.QtCore import QTimer
                    updater.timer = QTimer(updater)
                    owner = """
import {acquireUpdateLock} from './update-cleanup.mjs';
const {held} = await acquireUpdateLock(process.argv[1], 'install');
if (!held) throw Error('lock unavailable');
console.log('locked');
for await (const _ of process.stdin) break;
await held.release();
"""
                    with subprocess.Popen([node_executable_path, '--input-type=module', '-e', owner, str(lock)],
                                          cwd=script.parent, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as child:
                        self.assertEqual(child.stdout.readline().strip(), b'locked')
                        updater._installer = child
                        updater._abort_handoff('cancelled')
                        updater.install(release, download)
                        updater.install(release, download)
                        self.assertEqual(events[-1]['state'], 'preparing')
                        self.assertTrue(events[-1]['busy'])
                        self.assertIsNone(updater.process)
                        self.assertTrue(lock.exists())
                        child.stdin.close()
                        self.wait(lambda: launch.called or updater.state == 'error')
                        self.assertEqual(child.poll(), 0)
                        self.assertNotEqual(updater.state, 'error', events)
                        launch.assert_called_once_with()
                    return
                if scenario == 'contention':
                    lock.mkdir()
                updater.prestage(release, download)
                if scenario == 'contention':
                    self.assertTrue(json.loads(updater.job_file.read_text())['silentPrestage'])
                    QTest.qWait(400)
                    self.assertIsNotNone(updater.process)
                    lock.rmdir()
                staged = updater.job_file
                self.assertEqual(events, [])
                host.language = 'en'
                results = []
                updater.stagingFinished.connect(results.append)
                if scenario != 'join':
                    class Probe(QProcess):
                        def start(self, program, args):
                            if scenario == 'invalidate':
                                updater.invalidate_staging()
                                Probe.started_obsolete = staged.exists()
                            failed = scenario in ('failed', 'contention')
                            super().start(original_python, ['-c', 'raise SystemExit(%d)' % failed])

                    with patch('app.update.QProcess', Probe):
                        self.wait(lambda: not updater._silent)
                    if scenario == 'invalidate':
                        self.assertTrue(Probe.started_obsolete)
                        self.wait(lambda: not staged.parent.exists())
                        self.assertFalse(results)
                        self.assertIsNone(updater._staged)
                        return
                    if scenario == 'contention':
                        self.assertEqual(results, [False])
                        lock.mkdir()
                        started = time.monotonic()
                        updater.install(release, download)
                        self.assertFalse(json.loads(updater.job_file.read_text())['silentPrestage'])
                        self.assertFalse((updater.job_file.parent / 'installer-runtime').exists())
                        self.wait(lambda: updater.process is None)
                        self.assertLess(time.monotonic() - started, 1)
                        self.assertIn('Another Umeko update', updater.last_error)
                        launch.assert_not_called()
                        return
                    self.assertEqual(results, [scenario != 'failed'])
                    if scenario == 'failed':
                        self.wait(lambda: not staged.parent.exists())
                    else:
                        helper = Path(json.loads(staged.read_text())['helperExe'])
                        sentinel = helper.parent / 'warm'
                        sentinel.touch()
                        if scenario == 'missing':
                            (helper.parent / 'PySide6/Qt6Network.dll').unlink()
                        elif scenario == 'truncated':
                            (helper.parent / 'base_library.zip').write_bytes(b'x')
                        elif scenario == 'qml':
                            (helper.parent / 'app/qml/Installer.qml').write_bytes(b'')
                        elif scenario == 'manifest':
                            staged.with_suffix('.json.prepared').write_text('{}')
                        elif scenario == 'archive':
                            Path(download['path']).write_bytes(b'changed package')
                        elif scenario == 'junction':
                            import _winapi
                            directory = helper.parent / 'PySide6'
                            directory.rename(base / 'outside')
                            _winapi.CreateJunction(str(base / 'outside'), str(directory))
                started = time.perf_counter()
                with patch.object(updater, 'run', wraps=updater.run) as run:
                    updater.install(release, download)
                    if scenario in ('join', 'warm'):
                        run.assert_not_called()
                    else:
                        run.assert_called_once_with('prepare')
                latency = time.perf_counter() - started
                self.assertTrue(events[-1]['busy'])
                self.wait(lambda: updater.process is None and (launch.called or updater.state == 'error'))
                self.assertNotEqual(updater.state, 'error', events)
                launch.assert_called_once_with()
                if scenario not in ('warm', 'join'):
                    self.wait(lambda: not staged.parent.exists())
                    self.assertNotEqual(updater.job_file, staged)
                    return
                if scenario == 'warm':
                    print(f'Warm click to launch request: {latency * 1000:.2f} ms')
                    self.assertTrue(sentinel.is_file())
                self.assertEqual(updater.job_file, staged)
                prepared = json.loads(staged.read_text())
                self.assertEqual(prepared['language'], 'en')
                self.assertEqual(Path(prepared['helperExe']).read_bytes(), b'app')

    def test_cancel_stops_the_worker_and_removes_partial_download(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); host, updater, script = self.setup_updater(root)
            script.write_text('setInterval(()=>{},1000)')
            updater.run('download')
            self.wait(lambda: updater.process.state() == QProcess.Running)
            updater.cancel()
            self.assertIsNone(updater.process)
            self.assertEqual(updater.state, 'available')
            self.assertFalse(updater.job_file.exists())
            self.assertFalse(root.exists())

    def test_failed_start_can_retry_and_preserves_verified_job(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); host, updater, script = self.setup_updater(root)
            with patch('app.update.node_executable', return_value=str(root/'missing-node')):
                updater.run('download')
                self.wait(lambda: updater.process is None)
            self.assertEqual(updater.state, 'error')
            event = dict(state='ready',message='verified',archive=str(root/'update.zip'),sha256='a'*64)
            script.write_text('process.stdout.write('+json.dumps(json.dumps(event)+'\n')+')')
            updater.run('download')
            self.wait(lambda: updater.process is None)
            self.assertEqual(updater.state, 'ready')
            self.assertEqual(json.loads(updater.job_file.read_text())['sha256'], 'a'*64)


class InstallerArchiveTests(unittest.TestCase):
    def completed_installer(self, root, filename='update.zip', **job_fields):
        archive = root / filename
        archive.write_bytes(b'verified package')
        installer = UpdateInstaller(root, root / 'job.json')
        installer.job = dict(archive=str(archive), executable=str(root / 'Umeko'), installDir=str(root), **job_fields)
        installer.remember_archive()
        installer._status = dict(state='complete')
        return installer, archive

    def test_launch_only_deletes_the_selected_package(self):
        for remove in (False, True):
            with self.subTest(remove=remove), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                installer, archive = self.completed_installer(root)
                unrelated = root / 'older.zip'
                unrelated.write_bytes(b'old package')
                self.assertTrue(installer.hasArchive)
                installer.setDeleteArchiveOnExit(remove)
                with patch('app.update.QProcess') as process, patch('app.update.QGuiApplication.instance') as app:
                    def start():
                        self.assertTrue(archive.is_file())
                        return True
                    process.return_value.startDetached.side_effect = start
                    installer.finish()
                    app.return_value.quit.assert_called_once()
                self.assertEqual(archive.exists(), not remove)
                self.assertEqual(unrelated.read_bytes(), b'old package')

    def test_reveal_opens_the_installed_zip_and_does_not_delete_it(self):
        with tempfile.TemporaryDirectory() as temp:
            installer, archive = self.completed_installer(Path(temp))
            with patch('app.update.reveal_file', return_value=True) as reveal:
                installer.revealArchive()
                reveal.assert_called_once_with(archive.resolve())
            self.assertTrue(archive.exists())

    def test_keeps_selected_package_if_launch_fails(self):
        with tempfile.TemporaryDirectory() as temp:
            installer, archive = self.completed_installer(Path(temp))
            installer.setDeleteArchiveOnExit(True)
            with patch('app.update.QProcess') as process, patch('app.update.QGuiApplication.instance') as app:
                process.return_value.startDetached.return_value = False
                installer.finish()
                app.return_value.quit.assert_not_called()
            self.assertTrue(archive.is_file())
            self.assertIn('launchError', installer.status)

    def test_replacement_at_same_path_is_not_deleted_or_revealed(self):
        with tempfile.TemporaryDirectory() as temp:
            installer, archive = self.completed_installer(Path(temp))
            archive.rename(archive.with_name('moved.zip'))
            archive.write_bytes(b'replacement')
            with patch('app.update.reveal_file') as reveal:
                installer.revealArchive()
                reveal.assert_not_called()
            installer.setDeleteArchiveOnExit(True)
            with patch('app.update.QProcess') as process, patch('app.update.QGuiApplication.instance') as app:
                process.return_value.startDetached.return_value = True
                installer.finish()
                app.return_value.quit.assert_not_called()
                self.assertTrue(installer.status['launched'])
                self.assertIn('archiveError', installer.status)
                installer.setDeleteArchiveOnExit(False)
                installer.finish()
                process.return_value.startDetached.assert_called_once()
                app.return_value.quit.assert_called_once()
            self.assertEqual(archive.read_bytes(), b'replacement')

    def test_quit_cleans_up_a_checked_package_exactly_once(self):
        with tempfile.TemporaryDirectory() as temp:
            installer, archive = self.completed_installer(Path(temp))
            installer.setDeleteArchiveOnExit(True)
            with patch.object(installer, 'remove_archive', wraps=installer.remove_archive) as remove:
                installer.cleanupOnQuit()
                installer.cleanupOnQuit()
                remove.assert_called_once()
            self.assertFalse(archive.exists())

    def test_quit_cleans_up_a_collision_renamed_tarball(self):
        with tempfile.TemporaryDirectory() as temp:
            installer, archive = self.completed_installer(
                Path(temp), 'update.tar-1.gz', archiveName='update.tar.gz')
            self.assertTrue(installer.hasArchive)
            installer.setDeleteArchiveOnExit(True)
            self.assertTrue(installer.prepareClose())
            self.assertFalse(archive.exists())

    def test_stop_blockers_sends_command_and_updates_status(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            installer = UpdateInstaller(root, root / 'job.json')
            installer.job = dict(language='zh')
            installer._status = dict(state='blocked', message='安装目录正被这些程序使用：node.exe。请关闭它们后重试。', canStopBlockers=True)
            with patch.object(installer.process, 'state', return_value=QProcess.Running), patch.object(installer.process, 'write', return_value=14) as write:
                installer.stopBlockers()
                write.assert_called_once_with(b'stop-blockers\n')
            self.assertEqual(installer.status['state'], 'stopping')

    def test_delete_archive_preference_is_persisted_and_restored(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            profile = root / 'profile'
            profile.mkdir()
            settings_path = profile / 'settings.json'
            settings_path.write_text(json.dumps({'theme': 'yanami', 'update': {'channel': 'release'}}), encoding='utf-8')
            job_file = root / 'job.json'
            job_file.write_text(json.dumps({'profileDir': str(profile), 'language': 'zh'}), encoding='utf-8')

            first = UpdateInstaller(root, job_file)
            first.job = json.loads(job_file.read_text(encoding='utf-8'))
            self.assertTrue(first._load_delete_archive_preference())
            first.setDeleteArchiveOnExit(False)
            self.assertFalse(first.deleteArchiveOnExit)
            saved = json.loads(settings_path.read_text(encoding='utf-8'))
            self.assertEqual(saved['theme'], 'yanami')
            self.assertEqual(saved['update']['channel'], 'release')
            self.assertFalse(saved['update']['deletePackageAfterInstall'])
            self.assertEqual(saved['update']['deletePackageDefaultVersion'], 1)
            # Reloading through Store preserves explicit installer opt-out without re-migrating.
            from app.storage import Store
            self.assertFalse(Store(profile).data['update']['deletePackageAfterInstall'])

            second = UpdateInstaller(root, job_file)
            second.job = json.loads(job_file.read_text(encoding='utf-8'))
            self.assertFalse(second._load_delete_archive_preference())

            second.setDeleteArchiveOnExit(True)
            self.assertTrue(second.deleteArchiveOnExit)
            self.assertTrue(json.loads(settings_path.read_text(encoding='utf-8'))['update']['deletePackageAfterInstall'])

    def test_auto_launch_relaunches_and_deletes_archive_or_falls_back_on_error(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            installer, archive = self.completed_installer(root, autoLaunch=True, autoLaunchDelayMs=10)
            installer._auto_launch = True
            installer.terminal_status = dict(state='complete')
            with patch('app.update.QProcess') as process, patch('app.update.QGuiApplication.instance') as app:
                process.NormalExit = QProcess.NormalExit
                process.return_value.startDetached.return_value = True
                installer.finished(0, QProcess.NormalExit)
                self.assertTrue(installer.autoLaunching)
                for _ in range(100):
                    QTest.qWait(10)
                    if process.return_value.startDetached.called:
                        break
                process.return_value.startDetached.assert_called_once()
                app.return_value.quit.assert_called_once()
            self.assertFalse(archive.exists())

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            installer, archive = self.completed_installer(root, autoLaunch=True, autoLaunchDelayMs=10)
            installer._auto_launch = True
            installer.terminal_status = dict(state='complete')
            with patch('app.update.QProcess') as process, patch('app.update.QGuiApplication.instance') as app:
                process.NormalExit = QProcess.NormalExit
                process.return_value.startDetached.return_value = False
                installer.finished(0, QProcess.NormalExit)
                for _ in range(100):
                    QTest.qWait(10)
                    if 'launchError' in installer.status:
                        break
                self.assertIn('launchError', installer.status)
                self.assertFalse(installer.autoLaunching)
                app.return_value.quit.assert_not_called()
                self.assertTrue(archive.is_file())
                # Manual fallback click still works
                process.return_value.startDetached.return_value = True
                installer.finish()
                app.return_value.quit.assert_called_once()
            self.assertFalse(archive.exists())

    def test_toggling_delete_checkbox_cancels_pending_auto_launch(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            installer, archive = self.completed_installer(root, autoLaunch=True, autoLaunchDelayMs=40)
            installer._auto_launch = True
            installer.terminal_status = dict(state='complete')
            with patch('app.update.QProcess') as process, patch('app.update.QGuiApplication.instance') as app:
                process.NormalExit = QProcess.NormalExit
                installer.finished(0, QProcess.NormalExit)
                self.assertTrue(installer.autoLaunching)
                installer.setDeleteArchiveOnExit(False)
                self.assertFalse(installer.autoLaunching)
                QTest.qWait(100)
                process.return_value.startDetached.assert_not_called()
                app.return_value.quit.assert_not_called()
            self.assertTrue(archive.is_file())


if __name__ == '__main__': unittest.main()
