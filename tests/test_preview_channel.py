"""Isolated Qt job integration and launcher contracts; no application services."""
from __future__ import annotations

from contextlib import contextmanager, redirect_stderr, redirect_stdout
from functools import partial
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import venv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

from PySide6.QtCore import QCoreApplication, QObject, Signal
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication
from app.data_location import IDENTITY_FILE, LOCATION_FILE, write_marker
from app.preview_channel import PreviewChannel
from app.preview_source import PreviewError, PreviewSource
from app import preview_launch

REAL_POPEN = subprocess.Popen


def qt_application():
    app = QCoreApplication.instance()
    if app is not None and not isinstance(app, QApplication):
        raise RuntimeError("Preview GUI tests require an isolated QApplication process")
    if app is None:
        app = QApplication([])
        # The Windows offscreen plugin can start without any registered fonts.
        # Reuse main.create_application's registration pattern without loading
        # its controller, tray, notification or storage services.
        if not QFontDatabase.families() and os.name == "nt":
            for font in ("msyh.ttc", "segoeui.ttf", "consola.ttf"):
                QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts" / font))
        if os.name == "nt":
            families = QFontDatabase.families()
            family = next((name for name in ("Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI") if name in families), None)
            if family:
                app.setFont(QFont(family, 10))
        else:
            app.setFont(QFontDatabase.systemFont(QFontDatabase.GeneralFont))
    return app


def isolated_test_module(case, filename):
    """Keep GUI cases away from legacy discovery's module-global QCoreApplication."""
    with tempfile.TemporaryDirectory(prefix="umeko-preview-isolated-") as directory:
        environment = dict(os.environ)
        environment.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                           QT_QUICK_CONTROLS_STYLE="Basic", UMEKO_DATA_DIR=directory)
        result = subprocess.run(
            [sys.executable, str(filename)], cwd=ROOT, env=environment,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", errors="replace", timeout=120,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        output = result.stdout + result.stderr
        case.assertEqual(result.returncode, 0, output)
        print(output.strip())


class JobController(QObject):
    """Production job signal contract, with work advanced explicitly by a test."""
    jobDone = Signal(str, object)

    def __init__(self, directory):
        super().__init__()
        self.store = SimpleNamespace(directory=Path(directory), data={"agent": {}}, save=Mock())
        self._closing = False
        self.jobs = []
        self.close = Mock()

    def _job(self, name, work):
        self.jobs.append((name, work))

    def finish(self):
        name, work = self.jobs.pop(0)
        value = work()
        self.jobDone.emit(name, {"ok": True, "value": value})
        return value


class PreviewChannelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_application()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="umeko-preview-job-")
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.environment = patch.dict(os.environ, {"UMEKO_DATA_DIR": str(self.directory)})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.state = {"channel": "release", "releaseExecutable": "retained-release"}
        self.state_patch = patch("app.preview_channel.channel_state", side_effect=lambda _: dict(self.state))
        self.state_patch.start()
        self.addCleanup(self.state_patch.stop)
        self.controller = JobController(self.directory)
        self.channel = PreviewChannel(self.controller)
        self.channel._environment = Mock(return_value={})
        self.manager = Mock()
        self.channel._manager = self.manager
        self.notifications = []
        self.channel.changed.connect(lambda: self.notifications.append(dict(self.channel.status)))

    def test_preflight_requires_confirmation_and_does_not_restart(self):
        self.manager.preflight.return_value = {"ready": True, "detail": "Git, Python, Node and disk ready"}
        with patch("app.preview_channel.start_channel") as start:
            self.channel.switchToPreview()
            self.assertEqual(self.controller.jobs, [])
            self.channel.preflight()
            self.assertTrue(self.channel.busy)
            self.assertEqual(len(self.controller.jobs), 1)
            self.channel.preflight()
            self.assertEqual(len(self.controller.jobs), 1)
            self.controller.finish()
            self.assertEqual(self.channel.status["state"], "prerequisites")
            self.assertTrue(self.channel.status["ready"])
            self.assertFalse(self.channel.busy)
            self.manager.switch_to_preview.assert_not_called()
            start.assert_not_called()
            self.channel.switchToPreview()
            self.state["channel"] = "preview"
            self.manager.switch_to_preview.return_value = {"state": "restart-required", "message": "预览版已准备完成。保存后可重启。"}
            self.controller.finish()
            self.manager.switch_to_preview.assert_called_once_with()
            self.assertEqual(self.channel.channel, "preview")
            self.assertEqual(self.channel.status["state"], "restart-required")
            start.assert_not_called()
            self.controller.close.assert_not_called()
        self.assertGreaterEqual(len(self.notifications), 4)

    def test_failed_preflight_and_job_failure_are_visible_and_retryable(self):
        self.channel._environment.side_effect = [{'npm_config_registry': 'first'}, {'npm_config_registry': 'second'}, {}]
        self.manager.preflight.return_value = {"ready": False, "detail": "Node.js is missing"}
        self.channel.preflight()
        self.controller.finish()
        self.assertEqual(self.manager.environment['npm_config_registry'], 'first')
        self.channel.switchToPreview()
        self.assertEqual(self.controller.jobs, [])
        self.assertIn("Node.js", self.channel.status["detail"])
        self.manager.preflight.side_effect = PreviewError("无法检查运行前提", "Git unavailable")
        self.channel.preflight()
        self.controller.finish()
        self.assertEqual(self.manager.environment['npm_config_registry'], 'second')
        self.assertEqual(self.channel.status, {"state": "error", "message": "无法检查运行前提", "detail": "Git unavailable"})
        self.assertFalse(self.channel.busy)
        self.assertEqual(self.channel.channel, "release")
        self.manager.preflight.side_effect = None
        self.manager.preflight.return_value = {"ready": True}
        self.channel.preflight()
        self.controller.finish()
        self.assertTrue(self.channel.status["ready"])

    def test_update_uses_reviewed_plan_and_pending_dependency_retry(self):
        self.state.update(channel="preview", dependencyPending=True)
        self.channel._state = dict(self.state)
        plan = {"state": "available", "base": "112233aabbcc", "target": "112233aabbcc", "dependencyPending": True,
                "dependencies": ["requirements.txt"], "summary": "Retry dependency installation"}
        self.manager.check_update.return_value = plan
        self.manager.apply_update.side_effect = PreviewError("依赖安装失败", "Please retry")
        with patch("app.preview_channel.start_channel") as start:
            self.channel.checkUpdates()
            self.controller.finish()
            self.manager.apply_update.assert_not_called()
            self.channel.applyUpdate()
            self.controller.finish()
            self.assertEqual(self.channel.status["state"], "error")
            self.assertEqual(self.channel.channel, "preview")
            self.channel.checkUpdates()
            self.controller.finish()
            self.assertTrue(self.channel.status["dependencyPending"])
            self.assertEqual(self.channel.status["state"], "available")
            self.manager.apply_update.side_effect = None
            self.manager.apply_update.return_value = {"state": "restart-required", "message": "更新完成。"}
            self.channel.applyUpdate()
            self.controller.finish()
            self.assertEqual(self.manager.apply_update.call_args.args, (plan,))
            self.assertEqual(self.channel.status["state"], "restart-required")
            start.assert_not_called()

    def test_release_checkout_removal_option_is_forwarded(self):
        for remove in (False, True):
            with self.subTest(remove=remove):
                self.manager.switch_to_release.return_value = {"state": "restart-required"}
                self.channel.switchToRelease(remove)
                self.assertFalse(self.channel.canSelectChannel)
                self.channel.switchToRelease(not remove)
                self.controller.finish()
                self.assertEqual(self.controller.jobs, [])
                self.assertEqual(self.manager.switch_to_release.call_args.kwargs, {"remove_checkout": remove})
        self.controller.store.save.assert_not_called()
        self.controller.close.assert_not_called()

    def test_restart_is_explicit_and_launch_failure_keeps_application_open(self):
        with patch("app.preview_channel.start_channel", side_effect=OSError("launch unavailable")) as start:
            self.channel.restart()
            start.assert_not_called()
            self.channel._status = {"state": "restart-required"}
            self.channel.restart()
            start.assert_called_once_with(self.directory, self.channel._state, restart_parent_pid=os.getpid())
            self.controller.store.save.assert_called_once_with()
            self.assertEqual(self.channel.status["state"], "error")
            self.assertIn("launch unavailable", self.channel.status["detail"])
            self.controller.close.assert_not_called()

    def test_confirmed_restart_saves_launches_and_closes_in_order(self):
        actions = Mock()
        self.controller.store.save = actions.save
        self.controller.close = actions.close
        application = Mock()
        application.quit = actions.quit
        self.channel._status = {"state": "restart-required"}
        with patch("app.preview_channel.start_channel", side_effect=actions.launch) as start, patch("app.preview_channel.QGuiApplication.instance", return_value=application):
            self.channel.restart()
        self.assertEqual([call[0] for call in actions.mock_calls], ["save", "launch", "close", "quit"])
        start.assert_called_once_with(self.directory, self.channel._state, restart_parent_pid=os.getpid())

    @unittest.skipUnless(os.name == "nt", "Windows variable names ignore case")
    def test_packaged_setup_environment_keeps_explorer_path(self):
        from PySide6.QtCore import QProcessEnvironment
        inherited = QProcessEnvironment()
        # Explorer and the Task Scheduler store the search path as "Path".
        inherited.insert("Path", r"C:\umeko-missing-a;C:\umeko-missing-b")
        inherited.insert("SystemRoot", r"C:\Windows")
        bundled = r"C:\Umeko\_internal\runtime\node\node.exe"
        with patch("app.preview_channel.update_environment", return_value=inherited), \
             patch("app.preview_channel.npm_environment", return_value={"npm_config_registry": "mirror"}), \
             patch("app.preview_channel.system_proxy", return_value=""), \
             patch("app.pi_runtime.node_executable", return_value=bundled), \
             patch.object(sys, "frozen", True, create=True):
            environment = PreviewChannel._environment(self.channel)
        paths = {key: value for key, value in environment.items() if key.lower() == "path"}
        self.assertEqual(paths, {"PATH": r"C:\Umeko\_internal\runtime\node" + os.pathsep + r"C:\umeko-missing-a;C:\umeko-missing-b"})
        self.assertEqual(environment["NPM_CONFIG_REGISTRY"], "mirror")
        source = PreviewSource(self.directory, None, environment)
        with tempfile.TemporaryDirectory(prefix="umeko-preview-path-") as folder:
            python = Path(folder) / "python.exe"
            python.touch()
            source.environment["PATH"] += os.pathsep + folder
            self.assertEqual(Path(source._which("python")), python)

    def test_unrelated_completion_and_closing_progress_are_ignored(self):
        self.controller.jobDone.emit("another-job", {"ok": True, "value": {"state": "unrelated"}})
        self.assertEqual(self.channel.status, {})
        self.channel.progress.emit({"state": "installing", "message": "Installing"})
        self.assertEqual(self.channel.status["state"], "installing")
        self.controller._closing = True
        self.channel.progress.emit({"state": "wrong"})
        self.assertEqual(self.channel.status["state"], "installing")


class PreviewLauncherTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="umeko-preview-launch-")
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name).resolve()
        self.environment = patch.dict(os.environ, {"UMEKO_DATA_DIR": self.temporary.name})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.source = self.directory / "preview/source"
        self.source.mkdir(parents=True)
        self.python = self.source / (".venv/Scripts/pythonw.exe" if os.name == "nt" else ".venv/bin/python")
        self.python.parent.mkdir(parents=True)
        self.python.touch()
        (self.source / "main.py").touch()
        (self.source / "dist").mkdir()
        (self.source / "dist/Umeko.exe").touch()
        self.release = self.directory / "release/Umeko.exe"
        self.release.parent.mkdir()
        self.release.touch()
        self.state = {"channel": "preview", "releaseExecutable": str(self.release)}

    def test_direct_venv_avoids_dist_and_release_selection(self):
        command, cwd = preview_launch.launch_command(self.directory, self.state)
        self.assertEqual(command, [str(self.python), str(self.source / "main.py")])
        self.assertEqual(cwd, self.source)
        self.state["channel"] = "release"
        self.assertEqual(preview_launch.launch_command(self.directory, self.state), ([str(self.release)], self.release.parent))

    def test_packaged_environment_is_cleaned_and_profile_is_preserved(self):
        polluted = {name: "bundled-path" for name in ("QT_PLUGIN_PATH", "QML2_IMPORT_PATH", "QML_IMPORT_PATH", "PYTHONHOME", "PYTHONPATH")}
        polluted.update(LD_LIBRARY_PATH="packaged", LD_LIBRARY_PATH_ORIG="system-libraries")
        # Probing a system Node via subprocess.run would also hit the mocked Popen.
        with patch.dict(os.environ, polluted), patch.object(sys, "frozen", True, create=True), \
                patch.object(preview_launch, "node_version", return_value=(24, 19, 0)), \
                patch("app.preview_launch.subprocess.Popen") as popen:
            preview_launch.start_channel(self.directory, self.state, ["--open", "conversation"])
        args, kwargs = popen.call_args
        self.assertEqual(args[0], [str(self.python), str(self.source / "main.py"), "--open", "conversation"])
        self.assertEqual(kwargs["env"]["UMEKO_DATA_DIR"], self.temporary.name)
        self.assertEqual(kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"], "1")
        self.assertEqual(kwargs["env"]["LD_LIBRARY_PATH"], "system-libraries")
        for name in polluted:
            if name != "LD_LIBRARY_PATH":
                self.assertNotIn(name, kwargs["env"])
        self.assertEqual(kwargs["stdout"], subprocess.DEVNULL)
        if os.name == "nt":
            self.assertEqual(kwargs["creationflags"], subprocess.CREATE_NO_WINDOW)

    def test_restart_passes_parent_pid_to_the_new_channel_only(self):
        with patch("app.preview_launch.subprocess.Popen") as popen:
            preview_launch.start_channel(self.directory, self.state, restart_parent_pid=12345)
            self.assertEqual(popen.call_args.kwargs["env"]["UMEKO_CHANNEL_RESTART_PID"], "12345")
            preview_launch.start_channel(self.directory, self.state)
            self.assertIsNone(popen.call_args.kwargs["env"].get("UMEKO_CHANNEL_RESTART_PID"))

    def test_channel_restart_waits_before_routing_the_new_process(self):
        actions = Mock()
        actions.profile.return_value = self.directory
        with patch.dict(os.environ, {"UMEKO_CHANNEL_RESTART_PID": "12345"}), \
             patch("app.preview_launch.wait_for_previous_process", side_effect=actions.wait), \
             patch("app.preview_launch.profile_directory", side_effect=actions.profile), \
             patch.object(sys, "argv", ["Umeko.exe"]):
            self.assertFalse(preview_launch.route_start(self.release.parent))
            self.assertIsNone(os.environ.get("UMEKO_CHANNEL_RESTART_PID"))
        self.assertEqual(actions.mock_calls, [unittest.mock.call.wait(12345), unittest.mock.call.profile()])

    @contextmanager
    def windows_wait(self, *, open_result=1, wait_result=0):
        kernel = Mock()
        kernel.OpenProcess.return_value = open_result
        kernel.WaitForSingleObject.return_value = wait_result
        windows = SimpleNamespace(name="nt", environ=os.environ, getpid=os.getpid)
        with patch.object(preview_launch, "os", windows), \
             patch("ctypes.WinDLL", return_value=kernel, create=True), \
             patch("ctypes.get_last_error", return_value=5, create=True):
            yield kernel

    def assert_restart_routes(self, parent="12345", *, diagnostics=""):
        (self.directory / "preview-channel.json").write_text(json.dumps(self.state), encoding="utf-8")
        with patch.dict(os.environ, {"UMEKO_CHANNEL_RESTART_PID": parent, "UMEKO_DIAGNOSTICS": str(diagnostics)}), \
             patch.object(sys, "frozen", True, create=True), \
             patch.object(sys, "argv", ["Umeko.exe", "--open", "conversation"]), \
             patch("app.preview_launch.start_channel") as start:
            self.assertTrue(preview_launch.route_start(self.release.parent))
            self.assertIsNone(os.environ.get("UMEKO_CHANNEL_RESTART_PID"))
            start.assert_called_once_with(self.directory, self.state, ["--open", "conversation"])

    def test_channel_restart_continues_after_windows_timeout(self):
        log = self.directory / "startup.log"
        log.write_text("existing entry\n", encoding="utf-8")
        stdout, stderr = io.StringIO(), io.StringIO()
        with self.windows_wait(wait_result=258) as kernel, redirect_stdout(stdout), redirect_stderr(stderr):
            self.assert_restart_routes(diagnostics=log)
        kernel.WaitForSingleObject.assert_called_once_with(1, 30000)
        kernel.CloseHandle.assert_called_once_with(1)
        lines = log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], "existing entry")
        self.assertIn("Channel restart wait failed", lines[1])
        self.assertEqual(stdout.getvalue(), "")
        self.assertEqual(stderr.getvalue(), "")

    def test_channel_restart_continues_after_windows_access_denied(self):
        with self.windows_wait(open_result=0) as kernel:
            self.assert_restart_routes()
        kernel.OpenProcess.assert_called_once_with(0x00100000, False, 12345)
        kernel.WaitForSingleObject.assert_not_called()

    def test_channel_restart_continues_after_posix_permission_error(self):
        kill = Mock(side_effect=PermissionError(1, "Operation not permitted"))
        posix = SimpleNamespace(name="posix", environ=os.environ, getpid=os.getpid, kill=kill)
        with patch.object(preview_launch, "os", posix):
            self.assert_restart_routes()
        kill.assert_called_once_with(12345, 0)

    def test_channel_restart_continues_after_posix_timeout(self):
        kill = Mock()
        posix = SimpleNamespace(name="posix", environ=os.environ, getpid=os.getpid, kill=kill)
        with patch.object(preview_launch, "os", posix), patch("app.preview_launch.time.monotonic", side_effect=(0, 30)):
            self.assert_restart_routes()
        kill.assert_called_once_with(12345, 0)

    def test_channel_restart_continues_for_non_numeric_pid(self):
        self.assert_restart_routes("broken\nvalue")

    def test_channel_restart_continues_for_pid_at_or_below_zero_or_own_pid(self):
        for pid in (0, -1, os.getpid()):
            with self.subTest(pid=pid):
                self.assert_restart_routes(str(pid))

    def test_cleanup_wait_remains_fail_closed(self):
        for fail in ({"open_result": 0}, {"wait_result": 258}):
            with self.subTest(fail=fail), self.windows_wait(**fail), self.assertRaises(OSError):
                preview_launch.wait_for_previous_process(12345)
        posix = SimpleNamespace(name="posix", getpid=os.getpid, kill=Mock())
        with patch.object(preview_launch, "os", posix), patch("app.preview_launch.time.monotonic", side_effect=(0, 30)), \
             self.assertRaises(OSError):
            preview_launch.wait_for_previous_process(12345)

    def test_channel_restart_continues_when_diagnostics_cannot_be_written(self):
        with self.windows_wait(wait_result=258):
            self.assert_restart_routes(diagnostics=self.directory)

    def test_channel_restart_continues_when_a_real_child_outlives_short_wait(self):
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        with REAL_POPEN([sys.executable, "-c", "import time; time.sleep(3)"], creationflags=flags) as child:
            try:
                short_wait = partial(preview_launch.wait_for_previous_process, timeout=0.02)
                with patch.object(preview_launch, "wait_for_previous_process", short_wait):
                    self.assert_restart_routes(str(child.pid))
                self.assertIsNone(child.poll())
            finally:
                if child.poll() is None:
                    child.terminate()
                child.wait(timeout=5)

    def test_packaged_release_starts_preview_with_its_bundled_node(self):
        node = self.directory / "release/_internal/runtime/node" / ("node.exe" if os.name == "nt" else "bin/node")
        inherited = os.pathsep.join(["system-tools", "more-tools"])
        with patch.dict(os.environ, {"PATH": inherited}), patch.object(sys, "frozen", True, create=True), \
             patch("app.pi_runtime.node_executable", return_value=str(node)), \
             patch("app.preview_launch.subprocess.Popen") as popen:
            preview_launch.start_channel(self.directory, self.state)
            self.assertEqual(popen.call_args.kwargs["env"]["PATH"], str(node.parent) + os.pathsep + inherited)
            self.state["channel"] = "release"
            preview_launch.start_channel(self.directory, self.state)
            self.assertEqual(popen.call_args.kwargs["env"]["PATH"], inherited)

    def fake_node(self, folder, version):
        """A `node` on PATH that reports `version`, as `node --version` does."""
        folder.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            (folder / "node.cmd").write_text("@echo v" + version + "\r\n", encoding="ascii")
        else:
            script = folder / "node"
            script.write_text("#!/bin/sh\necho v" + version + "\n", encoding="ascii")
            script.chmod(0o755)
        return str(folder)

    @staticmethod
    def probe_with_real_node(command, *args, **kwargs):
        """Patching Popen also catches the `node --version` probe; let that one run for real."""
        if list(command[1:]) == ["--version"]:
            return REAL_POPEN(command, *args, **kwargs)
        return Mock()

    def test_preview_keeps_a_suitable_system_node_and_otherwise_leads_with_the_bundled_one(self):
        bundled = str(self.directory / "release/_internal/runtime/node")
        old = self.fake_node(self.directory / "old-node", "22.18.9")
        new = self.fake_node(self.directory / "new-node", "22.23.4")
        tools = str(self.directory / "tools")
        cases = (
            ("no system Node", [tools], [bundled, tools]),
            ("system Node older than 22.19", [old, tools], [bundled, old, tools]),
            ("system Node 22.19 or newer", [new, tools], [new, tools, bundled]),
            ("bundled folder already present", [bundled, new], [new, bundled]),
            ("empty PATH", [], [bundled]),
        )
        for label, inherited, expected in cases:
            with self.subTest(label), patch.dict(os.environ, {"PATH": os.pathsep.join(inherited)}), \
                 patch.object(sys, "frozen", True, create=True), \
                 patch("app.pi_runtime.node_executable", return_value=str(Path(bundled) / "node.exe")), \
                 patch("app.preview_launch.subprocess.Popen", side_effect=self.probe_with_real_node) as popen:
                preview_launch.start_channel(self.directory, self.state)
                self.assertEqual(popen.call_args.kwargs["env"]["PATH"].split(os.pathsep) if inherited else
                                 [entry for entry in popen.call_args.kwargs["env"]["PATH"].split(os.pathsep) if entry],
                                 expected)

    def test_preview_restart_preserves_the_anchor_for_moved_data(self):
        identity = {"id": "1" * 32}
        write_marker(self.directory / IDENTITY_FILE, identity)
        (self.directory / "settings.json").write_text("{}", encoding="utf-8")
        with tempfile.TemporaryDirectory(prefix="umeko-preview-anchor-") as anchor:
            write_marker(Path(anchor) / LOCATION_FILE, {**identity, "directory": str(self.directory)})
            with patch.dict(os.environ, {"UMEKO_DATA_DIR": anchor}), patch("app.preview_launch.subprocess.Popen") as popen:
                self.assertEqual(preview_launch.profile_directory(), self.directory)
                preview_launch.start_channel(self.directory, self.state)
            self.assertEqual(popen.call_args.kwargs["env"]["UMEKO_DATA_DIR"], anchor)

    def test_route_bypasses_installer_and_plugin_worker(self):
        for argument in ("--install-update", "--umeko-plugin-worker"):
            with self.subTest(argument=argument), patch.object(sys, "argv", ["main.py", argument]), \
                 patch.dict(os.environ, {"UMEKO_CHANNEL_RESTART_PID": "12345"}), \
                 patch("app.preview_launch.start_channel") as start, \
                 patch("app.preview_launch.wait_for_previous_process") as wait:
                self.assertFalse(preview_launch.route_start(self.source))
                self.assertIsNone(os.environ.get("UMEKO_CHANNEL_RESTART_PID"))
                wait.assert_not_called()
                start.assert_not_called()

    def test_release_recovery_flag_selects_retained_release_without_changing_user_data(self):
        (self.directory / "preview-channel.json").write_text(json.dumps(self.state), encoding="utf-8")
        settings = self.directory / "settings.json"
        settings_text = '{"theme":"light","language":"en"}\n'
        settings.write_text(settings_text, encoding="utf-8")
        sessions = self.directory / "sessions"
        sessions.mkdir()
        session = sessions / "conversation.json"
        session_text = '{"messages":[{"role":"user","content":"Keep this conversation"}]}\n'
        session.write_text(session_text, encoding="utf-8")
        with patch.object(sys, "frozen", True, create=True), \
             patch.object(sys, "argv", ["Umeko.exe", "--release-channel", "--open", "conversation"]), \
             patch("app.preview_launch.start_channel") as start:
            self.assertFalse(preview_launch.route_start(self.release.parent))
            start.assert_not_called()
            self.assertEqual(sys.argv, ["Umeko.exe", "--open", "conversation"])
        state = json.loads((self.directory / "preview-channel.json").read_text(encoding="utf-8"))
        self.assertEqual(state["channel"], "release")
        self.assertEqual(state["releaseExecutable"], str(self.release))
        self.assertEqual(settings.read_text(encoding="utf-8"), settings_text)
        self.assertEqual(session.read_text(encoding="utf-8"), session_text)

    def test_release_entry_routes_preview_and_managed_source_routes_release(self):
        (self.directory / "preview-channel.json").write_text(json.dumps(self.state), encoding="utf-8")
        with patch.object(sys, "frozen", True, create=True), patch.object(sys, "argv", ["Umeko.exe", "--open", "conversation"]), patch("app.preview_launch.start_channel") as start:
            self.assertTrue(preview_launch.route_start(self.release.parent))
            start.assert_called_once_with(self.directory, self.state, ["--open", "conversation"])
        self.state["channel"] = "release"
        (self.directory / "preview-channel.json").write_text(json.dumps(self.state), encoding="utf-8")
        with patch.object(sys, "argv", ["main.py"]), patch("app.preview_launch.start_channel") as start:
            self.assertTrue(preview_launch.route_start(self.source))
            start.assert_called_once_with(self.directory, self.state, [])

    def test_failed_preview_route_keeps_retained_release_entry_available(self):
        (self.directory / "preview-channel.json").write_text(json.dumps(self.state), encoding="utf-8")
        self.python.unlink()
        with patch.object(sys, "frozen", True, create=True), patch.object(sys, "argv", ["Umeko.exe"]), patch("app.preview_launch.subprocess.Popen") as popen:
            self.assertFalse(preview_launch.route_start(self.release.parent))
            self.assertIn("UMEKO_PREVIEW_LAUNCH_ERROR", os.environ)
            popen.assert_not_called()
        self.assertTrue(self.release.is_file())

    def test_pending_dependencies_block_direct_source_launch(self):
        self.state["dependencyPending"] = True
        with self.assertRaisesRegex(OSError, "依赖"):
            preview_launch.launch_command(self.directory, self.state)


class PreviewSourceLaunchIntegrationTests(unittest.TestCase):
    def test_local_clone_update_and_actual_source_launch_then_release_selection(self):
        """One local upstream connects real checkout operations to real Python launches.

        The fixture replaces only prerequisite/setup hooks: it creates a pip-free
        venv, with no Qt/Pi dependencies. Production Git/channel/launcher code
        consumes each preceding stage's output throughout this scenario.
        """
        with tempfile.TemporaryDirectory(prefix="umeko-preview-local-flow-") as directory:
            root = Path(directory).resolve()
            upstream = root / "upstream.git"
            author = root / "author"
            profile = root / "profile"
            release = root / "retained-release.exe"
            release.write_text("retained release metadata only", encoding="utf-8")
            environment = dict(os.environ)
            environment.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                               GIT_TERMINAL_PROMPT="0", UMEKO_DATA_DIR=str(profile))

            def git(cwd, *arguments):
                result = subprocess.run(
                    ["git", "-C", str(cwd), *arguments], check=True,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    encoding="utf-8", env=environment, timeout=20,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
                return result.stdout.strip()

            def publish(version, title):
                program = (
                    "import json, os, sys\n"
                    "from pathlib import Path\n"
                    "profile = os.environ['UMEKO_DATA_DIR']\n"
                    "record = {'profile': profile, 'version': " + repr(version) + ", 'executable': sys.executable}\n"
                    "(Path(profile) / 'launch-record.json').write_text(json.dumps(record), encoding='utf-8')\n"
                )
                (author / "main.py").write_text(program, encoding="utf-8")
                git(author, "add", "main.py")
                git(author, "-c", "commit.gpgsign=false", "commit", "-m", title)
                git(author, "push", "origin", "main")

            class OfflineSource(PreviewSource):
                setups = 0

                def preflight(self):
                    return {"ready": True, "details": []}

                def _setup(self):
                    self.setups += 1
                    venv.EnvBuilder(with_pip=False).create(self.checkout / ".venv")
                    self._verify()

                def _verify(self):
                    if not self.python.is_file() or not (self.checkout / "main.py").is_file():
                        raise PreviewError("Offline source launch files missing")

            def launch_and_read(manager):
                process = preview_launch.start_channel(profile, manager.read_state())
                try:
                    self.assertEqual(process.wait(timeout=15), 0)
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.wait(timeout=5)
                record = json.loads((profile / "launch-record.json").read_text(encoding="utf-8"))
                self.assertEqual(record["profile"], str(profile))
                command, _ = preview_launch.launch_command(profile, manager.read_state())
                self.assertEqual(Path(record["executable"]).resolve(), Path(command[0]).resolve())
                return record

            author.mkdir()
            git(root, "init", "--bare", "--initial-branch=main", str(upstream))
            git(author, "init", "--initial-branch=main")
            git(author, "config", "user.name", "Local Preview Scenario")
            git(author, "config", "user.email", "preview@example.invalid")
            git(author, "remote", "add", "origin", str(upstream))
            publish("version-one", "Add source launch marker")

            with patch.dict(os.environ, environment):
                manager = OfflineSource(profile, release, environment=environment, upstream=str(upstream))
                switched = manager.switch_to_preview()
                self.assertEqual(switched["state"], "restart-required")
                self.assertEqual(manager.read_state()["channel"], "preview")
                self.assertEqual(launch_and_read(manager)["version"], "version-one")

                publish("version-two", "Improve source launch marker")
                plan = manager.check_update()
                self.assertEqual(plan["state"], "available")
                self.assertIn("Improve source launch marker", plan["summary"])
                self.assertEqual(plan["changed"], ["main.py"])
                self.assertEqual(plan["dependencies"], [])
                applied = manager.apply_update(plan)
                self.assertEqual(applied["state"], "restart-required")
                self.assertEqual(manager.setups, 1)
                self.assertEqual(launch_and_read(manager)["version"], "version-two")

                returned = manager.switch_to_release(remove_checkout=False)
                self.assertEqual(returned["state"], "restart-required")
                state = manager.read_state()
                self.assertEqual(state["channel"], "release")
                self.assertFalse(state["dependencyPending"])
                self.assertEqual(preview_launch.launch_command(profile, state), ([str(release)], release.parent))
                self.assertTrue(manager.checkout.is_dir())


if __name__ != "__main__":
    class IsolatedPreviewChannelTests(unittest.TestCase):
        def test_preview_channel_in_isolated_process(self):
            isolated_test_module(self, Path(__file__).resolve())


def load_tests(loader, tests, pattern):
    if __name__ == "__main__":
        return tests
    return unittest.TestSuite([IsolatedPreviewChannelTests("test_preview_channel_in_isolated_process")])


if __name__ == "__main__":
    unittest.main()
