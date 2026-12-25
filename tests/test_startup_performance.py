"""Unit tests for Issue #537 post-update and cold startup performance fixes."""
from __future__ import annotations

import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QStandardPaths
from PySide6.QtTest import QTest

from app import pi_runtime
from app.bundled_skills import install_bundled
from app.controller import Controller
from app.pi_runtime import PACKAGE, RELEASE_NAME, is_runtime_verified, verify_runtime
from app.startup_scheduler import StartupScheduler, record_startup_phase, set_process_start
from app.update import schedule_update_cleanup, start_update_cleanup, stop_update_cleanup

ROOT = Path(__file__).resolve().parents[1]
APP = QCoreApplication.instance() or QCoreApplication([])


def _wait_until(predicate, timeout_ms=5000, step_ms=15):
    deadline = time.monotonic() + timeout_ms / 1000.0
    while time.monotonic() < deadline:
        APP.processEvents()
        if predicate():
            return True
        QTest.qWait(step_ms)
    APP.processEvents()
    return bool(predicate())


class StartupSchedulerTests(unittest.TestCase):
    def test_phases_run_in_order_after_first_frame_and_on_demand_runs_once(self):
        events = []
        scheduler = StartupScheduler(
            phase1_delay_ms=30,
            phase2_delay_ms=80,
            phase3_delay_ms=140,
            fallback_delay_ms=5000,
        )
        try:
            scheduler.schedule(1, 'p1_task', lambda: events.append('p1'))
            scheduler.schedule(2, 'p2_on_demand', lambda: events.append('p2_on_demand'))
            scheduler.schedule(2, 'p2_normal', lambda: events.append('p2_normal'))
            scheduler.schedule(3, 'p3_cleanup', lambda: events.append('p3_cleanup'))

            QTest.qWait(60)
            self.assertEqual(events, [], 'No phase tasks should run before first frame')

            # User clicks Settings before first frame / Phase 2 -> immediate wake-up.
            self.assertTrue(scheduler.run_now('p2_on_demand'))
            self.assertFalse(scheduler.run_now('p2_on_demand'))
            self.assertEqual(events, ['p2_on_demand'])

            scheduler.notify_first_frame(source='test')
            self.assertTrue(scheduler.firstFrameReady)
            self.assertTrue(_wait_until(lambda: scheduler.phase3Ready, timeout_ms=2000))

            self.assertEqual(events, ['p2_on_demand', 'p1', 'p2_normal', 'p3_cleanup'])
            self.assertTrue(scheduler.phase1Ready)
            self.assertTrue(scheduler.phase2Ready)
            self.assertTrue(scheduler.phase3Ready)
        finally:
            scheduler.close()

    def test_close_cancels_all_pending_phases(self):
        fired = []
        scheduler = StartupScheduler(
            phase1_delay_ms=40,
            phase2_delay_ms=80,
            phase3_delay_ms=120,
            fallback_delay_ms=40,
        )
        scheduler.schedule(1, 'a', lambda: fired.append('a'))
        scheduler.schedule(2, 'b', lambda: fired.append('b'))
        scheduler.schedule(3, 'c', lambda: fired.append('c'))
        scheduler.arm_fallback()
        scheduler.close()
        QTest.qWait(200)
        self.assertEqual(fired, [])

    def test_structured_startup_diagnostics_emitted_only_when_enabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_file = Path(tmp) / 'diag.log'
            set_process_start()
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop('UMEKO_DIAGNOSTICS', None)
                self.assertIsNone(record_startup_phase('silent_phase', duration_ms=1.2))
                self.assertFalse(log_file.exists())

            with patch.dict(os.environ, {'UMEKO_DIAGNOSTICS': str(log_file)}):
                scheduler = StartupScheduler(phase1_delay_ms=10, phase2_delay_ms=20, phase3_delay_ms=30)
                try:
                    scheduler.schedule(1, 'sample', lambda: None)
                    scheduler.notify_first_frame(source='frame_swapped')
                    self.assertTrue(_wait_until(lambda: scheduler.phase3Ready, timeout_ms=1500))
                finally:
                    scheduler.close()
            text = log_file.read_text(encoding='utf-8')
            self.assertIn('STARTUP_PHASE name=first_frame_ready', text)
            self.assertIn('STARTUP_PHASE name=phase1_interactive', text)
            self.assertIn('STARTUP_PHASE name=phase2_warmups', text)
            self.assertIn('STARTUP_PHASE name=phase3_deferred_maintenance', text)
            self.assertIn('elapsed_ms=', text)
            self.assertIn('duration_ms=', text)


class AsyncKernelVerificationTests(unittest.TestCase):
    def _create_candidate_kernel(self, data_dir: Path, version: str = '9.9.9') -> Path:
        kernels = data_dir / 'kernels'
        candidate = kernels / f'coding-{version}'
        candidate.mkdir(parents=True, exist_ok=True)
        (candidate / 'manifest.json').write_text(
            json.dumps({'package': PACKAGE, 'version': version, 'projection': 2}),
            encoding='utf-8',
        )
        (candidate / 'bridge.mjs').write_text('// stub bridge\n', encoding='utf-8')
        (kernels / 'active.json').write_text(
            json.dumps({'version': version, 'directory': candidate.name}),
            encoding='utf-8',
        )
        return candidate

    def test_controller_init_does_not_block_on_verify_runtime_and_verifies_async(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / 'profile'
            candidate = self._create_candidate_kernel(data_dir)
            started = threading.Event()
            release_gate = threading.Event()
            threads_seen = []

            def slow_verify(rel, bridge_src, *, skip_if_verified=False):
                threads_seen.append(threading.current_thread().ident)
                started.set()
                release_gate.wait(5.0)

            with patch.dict(os.environ, {
                'UMEKO_DATA_DIR': str(data_dir),
                'UMEKO_STARTUP_PHASE1_DELAY_MS': '20',
                'UMEKO_STARTUP_FALLBACK_DELAY_MS': '20',
            }), patch('app.controller.verify_runtime', side_effect=slow_verify) as mock_verify:
                controller = Controller(ROOT)
                try:
                    # Must NOT have blocked Controller.__init__!
                    mock_verify.assert_not_called()
                    self.assertEqual(controller._pending_kernel_candidate, candidate)
                    self.assertEqual(controller._release, ROOT / 'runtime/releases' / RELEASE_NAME)

                    # Wait for Phase 1 to trigger background verification off the main thread.
                    self.assertTrue(_wait_until(started.is_set, timeout_ms=2000))
                    self.assertNotEqual(threads_seen[0], threading.main_thread().ident)

                    # Release verification and confirm candidate becomes active.
                    release_gate.set()
                    self.assertTrue(_wait_until(lambda: controller._pending_kernel_candidate is None, timeout_ms=2000))
                    self.assertEqual(controller._release, candidate)
                    self.assertEqual(controller.kernelStatus, '就绪')
                finally:
                    release_gate.set()
                    controller.close()

    def test_on_demand_start_pi_waits_for_async_verification_and_uses_verified_kernel(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / 'profile'
            candidate = self._create_candidate_kernel(data_dir)
            verify_started = threading.Event()
            verify_gate = threading.Event()

            def gated_verify(rel, bridge_src, *, skip_if_verified=False):
                verify_started.set()
                verify_gate.wait(5.0)

            with patch.dict(os.environ, {
                'UMEKO_DATA_DIR': str(data_dir),
                'UMEKO_STARTUP_PHASE1_DELAY_MS': '5000',
                'UMEKO_STARTUP_FALLBACK_DELAY_MS': '5000',
            }), patch('app.controller.verify_runtime', side_effect=gated_verify):
                controller = Controller(ROOT)
                try:
                    record = controller._view
                    with patch.object(controller._pool, 'start') as pool_start:
                        # Trigger _start_pi BEFORE Phase 1 fires!
                        controller._start_pi(record, {'type': 'prompt', 'text': 'hello'})
                        self.assertEqual(record.phase, 'loading')
                        pool_start.assert_not_called()
                        # On-demand call must wake verification immediately!
                        self.assertTrue(verify_started.wait(2.0))
                        # Background worker threads also wait safely on verification.
                        wait_done = threading.Event()
                        resolved_in_worker = []

                        def worker():
                            controller._wait_for_startup_kernel_verification()
                            resolved_in_worker.append(controller._release)
                            wait_done.set()

                        t = threading.Thread(target=worker, daemon=True)
                        t.start()
                        time.sleep(0.05)
                        self.assertFalse(wait_done.is_set(), 'worker must wait until verify finishes')

                        verify_gate.set()
                        self.assertTrue(wait_done.wait(2.0))
                        self.assertEqual(resolved_in_worker, [candidate])
                        self.assertTrue(_wait_until(lambda: pool_start.called, timeout_ms=2000))
                        launched_bridge = pool_start.call_args.args[2]
                        self.assertEqual(launched_bridge, candidate / 'bridge.mjs')
                finally:
                    verify_gate.set()
                    controller.close()

    def test_failed_async_verification_falls_back_to_bundled_kernel_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / 'profile'
            self._create_candidate_kernel(data_dir)
            with patch.dict(os.environ, {
                'UMEKO_DATA_DIR': str(data_dir),
                'UMEKO_STARTUP_PHASE1_DELAY_MS': '15',
                'UMEKO_STARTUP_FALLBACK_DELAY_MS': '15',
            }), patch('app.controller.verify_runtime', side_effect=RuntimeError('incompatible kernel')):
                controller = Controller(ROOT)
                try:
                    self.assertTrue(_wait_until(lambda: controller._pending_kernel_candidate is None, timeout_ms=2000))
                    self.assertEqual(controller._release, ROOT / 'runtime/releases' / RELEASE_NAME)
                    self.assertIn('内置内核', controller.kernelStatus)
                finally:
                    controller.close()

    def test_verification_stamp_fast_path_skips_reverify_until_bridge_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            runtime_dir = base / 'runtime'
            runtime_dir.mkdir()
            bridge = runtime_dir / 'bridge.mjs'
            bridge.write_text('export const v = 1;\n', encoding='utf-8')
            data_dir = base / 'profile'
            candidate = self._create_candidate_kernel(data_dir)

            self.assertFalse(is_runtime_verified(candidate, bridge))
            pi_runtime._write_verification_stamp(candidate, bridge)
            self.assertTrue(is_runtime_verified(candidate, bridge))

            # verify_runtime(skip_if_verified=True) must return without spawning node.
            with patch('app.windows_job.run_managed') as mock_run:
                verify_runtime(candidate, bridge, skip_if_verified=True)
                mock_run.assert_not_called()

            # On Controller startup with valid stamp, candidate is active immediately without verify_runtime.
            with patch.dict(os.environ, {
                'UMEKO_DATA_DIR': str(data_dir),
                'UMEKO_STARTUP_PHASE1_DELAY_MS': '5000',
                'UMEKO_STARTUP_FALLBACK_DELAY_MS': '5000',
            }), patch('app.controller.is_runtime_verified', return_value=True), \
                    patch('app.controller.verify_runtime') as mock_verify:
                controller = Controller(ROOT)
                try:
                    self.assertEqual(controller._release, candidate)
                    self.assertIsNone(controller._pending_kernel_candidate)
                    mock_verify.assert_not_called()
                finally:
                    controller.close()

            # Upgrading bridge.mjs invalidates the stamp immediately!
            bridge.write_text('export const v = 2; // upgraded\n', encoding='utf-8')
            self.assertFalse(is_runtime_verified(candidate, bridge))


class DeferredSubsystemsAndCleanupTests(unittest.TestCase):
    def test_subsystems_defer_during_controller_init_and_wake_on_demand(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / 'profile'
            (data_dir / 'windows-sandbox').mkdir(parents=True)
            calls = {'lc_refresh': 0, 'sandbox_launch': [], 'plugin_proc': 0, 'tw_warmup': 0}

            def fake_lc_refresh(self_lc):
                calls['lc_refresh'] += 1

            def fake_sandbox_launch(self_sb, op):
                calls['sandbox_launch'].append(op)

            def fake_plugin_proc(self_dp):
                calls['plugin_proc'] += 1
                raise RuntimeError('should not spawn during init')

            def fake_tw_warmup(self_sp):
                calls['tw_warmup'] += 1

            with patch.dict(os.environ, {
                'UMEKO_DATA_DIR': str(data_dir),
                'UMEKO_STARTUP_PHASE1_DELAY_MS': '5000',
                'UMEKO_STARTUP_PHASE2_DELAY_MS': '5000',
                'UMEKO_STARTUP_FALLBACK_DELAY_MS': '5000',
            }), patch('app.local_capabilities.LocalCapabilities.refresh', new=fake_lc_refresh), \
                    patch('app.windows_sandbox.WindowsSandbox._launch', new=fake_sandbox_launch), \
                    patch('app.desktop_plugins.DesktopPlugins.process', new=fake_plugin_proc), \
                    patch('app.session_preview.SessionPreview._warmup_transcript_worker', new=fake_tw_warmup):
                controller = Controller(ROOT)
                try:
                    # None of the heavy background subsystems should fire before first frame!
                    QTest.qWait(40)
                    self.assertEqual(calls['lc_refresh'], 0)
                    self.assertEqual(calls['sandbox_launch'], [])
                    self.assertEqual(calls['plugin_proc'], 0)
                    self.assertEqual(calls['tw_warmup'], 0)
                    # In-process services (desktop-pet, global-agents) still start immediately.
                    self.assertIn('desktop-pet', controller.desktopPlugins.workers)
                    self.assertIn('global-agents', controller.desktopPlugins.workers)
                    self.assertNotIn('scheduled-tasks', controller.desktopPlugins.workers)

                    # Opening Settings wakes LocalCapabilities immediately on demand!
                    controller.ensureSettingsDependenciesReady()
                    self.assertEqual(calls['lc_refresh'], 1)
                finally:
                    controller.close()

    def test_pi_management_early_scan_waits_for_async_verification_and_uses_verified_kernel(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / 'profile'
            kernels = data_dir / 'kernels'
            candidate = kernels / 'coding-9.9.9'
            candidate.mkdir(parents=True, exist_ok=True)
            (candidate / 'manifest.json').write_text(
                json.dumps({'package': PACKAGE, 'version': '9.9.9', 'projection': 2}),
                encoding='utf-8',
            )
            (candidate / 'bridge.mjs').write_text('// stub\n', encoding='utf-8')
            (kernels / 'active.json').write_text(
                json.dumps({'version': '9.9.9', 'directory': candidate.name}),
                encoding='utf-8',
            )
            verify_started = threading.Event()
            verify_gate = threading.Event()
            scanned_releases = []

            def gated_verify(rel, bridge_src, *, skip_if_verified=False):
                verify_started.set()
                verify_gate.wait(5.0)

            def fake_resource_command(release, cwd, agent_dir, agent, **action):
                scanned_releases.append(release)
                return [{'id': 'ext:demo', 'path': '/demo', 'name': 'Demo', 'enabled': True, 'source': 'local'}]

            with patch.dict(os.environ, {
                'UMEKO_DATA_DIR': str(data_dir),
                'UMEKO_STARTUP_PHASE1_DELAY_MS': '5000',
                'UMEKO_STARTUP_FALLBACK_DELAY_MS': '5000',
            }), patch('app.controller.verify_runtime', side_effect=gated_verify), \
                    patch('app.pi_management.resource_command', side_effect=fake_resource_command):
                controller = Controller(ROOT)
                try:
                    controller.piManagement.scan()
                    self.assertTrue(verify_started.wait(2.0))
                    verify_gate.set()
                    self.assertTrue(
                        _wait_until(lambda: bool(controller.piManagement.extensions), timeout_ms=3000),
                        'Early PiManagement.scan() must populate extensions once verification settles',
                    )
                    self.assertEqual(scanned_releases, [candidate])
                    self.assertTrue(controller.piManagement.extensionsCurrent)
                finally:
                    verify_gate.set()
                    controller.close()

    def test_run_managed_concurrent_with_qprocess_does_not_hang_on_pipe_inheritance(self):
        from PySide6.QtCore import QProcess
        from app.windows_job import run_managed

        sleeper = QProcess()
        sleeper.start(sys.executable, ['-c', 'import time; time.sleep(15)'])
        self.assertTrue(sleeper.waitForStarted(5000))
        try:
            errors = []

            def call_run_managed():
                try:
                    res = run_managed(
                        [sys.executable, '-c', 'import sys; data = sys.stdin.read(); sys.stdout.write(data.upper()); sys.stderr.write("ok")'],
                        input='hello\n',
                        capture_output=True,
                        text=True,
                        encoding='utf-8',
                        timeout=5,
                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                    )
                    if res.returncode != 0 or res.stdout != 'HELLO\n' or res.stderr != 'ok':
                        errors.append(f'unexpected result: {res}')
                except Exception as exc:
                    errors.append(repr(exc))

            # Interleave QProcess spawns with concurrent run_managed calls on worker threads.
            threads = [threading.Thread(target=call_run_managed) for _ in range(4)]
            for t in threads:
                t.start()
            extra = QProcess()
            extra.start(sys.executable, ['-c', 'import time; time.sleep(15)'])
            try:
                for t in threads:
                    t.join(timeout=8.0)
                    self.assertFalse(t.is_alive(), 'run_managed hung concurrently with QProcess.start()')
                self.assertEqual(errors, [])
            finally:
                extra.kill()
                extra.waitForFinished(3000)
        finally:
            sleeper.kill()
            sleeper.waitForFinished(3000)

    def test_main_create_application_emits_structured_startup_phase_diagnostics(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            profile = work / 'profile'
            diag = work / 'startup-diag.log'
            env = {
                **os.environ,
                'QT_QPA_PLATFORM': 'offscreen',
                'QT_QUICK_BACKEND': 'software',
                'UMEKO_PET_TEST_MUTE': '1',
                'UMEKO_DATA_DIR': str(profile),
                'UMEKO_DIAGNOSTICS': str(diag),
                'UMEKO_STARTUP_PHASE1_DELAY_MS': '20',
                'UMEKO_STARTUP_PHASE2_DELAY_MS': '50',
                'UMEKO_STARTUP_PHASE3_DELAY_MS': '90',
                'UMEKO_UPDATE_CLEANUP_DELAY_MS': '90',
                'UMEKO_STARTUP_FALLBACK_DELAY_MS': '30',
            }
            res = subprocess.run(
                [sys.executable, str(ROOT / 'main.py'), '--smoke'],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                encoding='utf-8',
                timeout=30,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            text = diag.read_text(encoding='utf-8')
            for phase in (
                'process_start',
                'qt_app_ready',
                'controller_init',
                'qml_loaded',
                'application_created',
                'qml_ready',
                'first_frame_ready',
                'phase1_interactive',
                'phase2_warmups',
                'phase3_deferred_maintenance',
            ):
                self.assertIn(f'STARTUP_PHASE name={phase}', text, f'Missing phase {phase} in:\n{text}')

    def test_bundled_skills_fast_path_skips_lock_when_already_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            source = base / 'bundled'
            source.mkdir()
            (source / 'sources.json').write_text(json.dumps([{'name': 'alpha', 'commit': 'abc123'}]), encoding='utf-8')
            (source / 'alpha').mkdir()
            (source / 'alpha' / 'SKILL.md').write_text('# alpha\n', encoding='utf-8')
            agent = base / 'agent'
            install_bundled(source, agent)
            self.assertTrue((agent / 'skills/alpha/SKILL.md').is_file())
            with patch('app.bundled_skills.QLockFile') as mock_lock:
                install_bundled(source, agent)
                mock_lock.assert_not_called()

    def test_deferred_low_priority_update_cleanup_removes_nested_readonly_backup_and_supports_cancel(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            install, profile, cache = base / 'Umeko', base / 'profile', base / 'cache'
            downloads = base / 'downloads' / 'Umeko'
            backup = base / 'Umeko.previous-12345678-1234-1234-1234-123456789abc'
            for directory in (install, profile, cache, downloads, backup):
                directory.mkdir(parents=True)
            metadata = dict(version='1.2.3', system=platform.system(), architecture=platform.machine())
            executable = Path('Contents/MacOS/Umeko') if sys.platform == 'darwin' else Path('Umeko.exe')
            for directory in (install, backup):
                (directory / 'build-info.json').write_text(json.dumps(metadata), encoding='utf-8')
                (directory / executable).parent.mkdir(parents=True, exist_ok=True)
                (directory / executable).write_text('program', encoding='utf-8')
            # Populate a nested backup with read-only files.
            for idx in range(12):
                sub = backup / '_internal' / f'pkg_{idx % 3}' / f'sub_{idx}'
                sub.mkdir(parents=True, exist_ok=True)
                for fidx in range(10):
                    item = sub / f'file_{fidx}.bin'
                    item.write_bytes(b'x' * 64)
                    if fidx % 3 == 0:
                        os.chmod(item, stat.S_IREAD)
            (profile / 'settings.json').write_text('{}', encoding='utf-8')
            runtime = install / 'runtime'
            runtime.mkdir()
            for name in ('update-engine.mjs', 'update-cleanup.mjs'):
                shutil.copyfile(ROOT / 'runtime' / name, runtime / name)

            locations = {
                QStandardPaths.CacheLocation: str(cache),
                QStandardPaths.DownloadLocation: str(base / 'downloads'),
            }
            priority_calls = []

            def record_priority(pid, priority_class=0):
                priority_calls.append((pid, priority_class))
                return True

            with patch('app.update.sys.frozen', True, create=True), \
                    patch('app.update.sys.executable', str(install / executable)), \
                    patch('app.update.QStandardPaths.writableLocation', side_effect=locations.__getitem__), \
                    patch('app.update.node_executable', return_value=shutil.which('node')), \
                    patch('app.windows_job.set_process_priority', side_effect=record_priority):
                # 1) Verify cancellation prevents deferred timer from firing.
                cancelled_timer = schedule_update_cleanup(install, profile, delay_ms=150)
                self.assertIsNotNone(cancelled_timer)
                stop_update_cleanup(APP)
                QTest.qWait(220)
                self.assertTrue(backup.exists(), 'Cancelled cleanup timer must not remove backup')

                # 2) Verify deferred launch removes the full nested read-only backup at low priority.
                diag = base / 'diag.log'
                with patch.dict(os.environ, {
                    'UMEKO_DIAGNOSTICS': str(diag),
                    'UMEKO_CLEANUP_BATCH_SIZE': '32',
                    'UMEKO_CLEANUP_YIELD_MS': '0',
                }):
                    timer = schedule_update_cleanup(install, profile, delay_ms=40)
                    self.assertIsNotNone(timer)
                    self.assertTrue(backup.exists(), 'Deferred cleanup must not delete synchronously')
                    self.assertTrue(
                        _wait_until(
                            lambda: not backup.exists() and not getattr(APP, '_update_cleanup_workers', []),
                            timeout_ms=10000,
                        ),
                        'Deferred update cleanup did not remove nested backup cleanly',
                    )
                self.assertTrue(priority_calls, 'Cleanup worker must lower its OS process priority')
                self.assertTrue((profile / 'settings.json').is_file())
                self.assertTrue((install / executable).is_file())
                self.assertFalse(list(cache.glob('cleanup-*.json')))
                diag_text = diag.read_text(encoding='utf-8')
                self.assertIn('STARTUP_PHASE name=update_cleanup_start', diag_text)
                self.assertIn('STARTUP_PHASE name=update_cleanup_done', diag_text)


if __name__ == '__main__':
    unittest.main()
