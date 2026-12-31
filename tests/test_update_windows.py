"""Focused native Windows updater tests; all child processes are hidden."""

import ctypes
from ctypes import wintypes
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from app import update_windows


class ProcessLayoutTests(unittest.TestCase):
    def test_peb64_and_peb32_current_directory_layouts(self):
        for pointer_size, params_offset, cwd_offset, pointer_offset in (
            (8, 0x20, 0x38, 8), (4, 0x10, 0x24, 4),
        ):
            with self.subTest(pointer_size=pointer_size):
                path = "C:\\UmekoTests\\issue171\\目录\\"
                encoded = path.encode("utf-16-le")
                pointer_format = "<Q" if pointer_size == 8 else "<I"
                descriptor = bytearray(16 if pointer_size == 8 else 8)
                struct.pack_into("<HH", descriptor, 0, len(encoded), len(encoded) + 2)
                struct.pack_into(pointer_format, descriptor, pointer_offset, 0x3000)
                memory = {
                    (0x1000 + params_offset, pointer_size): struct.pack(pointer_format, 0x2000),
                    (0x2000 + cwd_offset, len(descriptor)): bytes(descriptor),
                    (0x3000, len(encoded)): encoded,
                }
                reader = Mock(side_effect=lambda address, size: memory[(address, size)])
                self.assertEqual(update_windows._read_current_directory(reader, 0x1000, pointer_size), path)
                self.assertEqual(reader.call_count, 3)

    def test_selects_wow64_or_native_peb(self):
        api = object.__new__(update_windows.WindowsAPI)
        api.pointer_size = 8
        api._read_memory = Mock()
        for wow64_peb, expected_peb, expected_size in ((0x2000, 0x2000, 4), (0, 0x1000, 8)):
            with self.subTest(wow64_peb=wow64_peb):
                api._query_peb = Mock(side_effect=lambda handle, wow64=False: wow64_peb if wow64 else 0x1000)
                with patch.object(update_windows, "_read_current_directory", return_value="C:\\test") as reader:
                    self.assertEqual(api._current_directory(123), "C:\\test")
                    self.assertEqual(reader.call_args.args[1:], (expected_peb, expected_size))
                api._query_peb.assert_any_call(123, wow64=True)
                if not wow64_peb:
                    api._query_peb.assert_any_call(123)

    def test_install_directory_boundaries_and_prefixes(self):
        root = "C:\\UmekoTests\\issue171\\install"
        for path in (root, root.upper() + "\\nested\\python.exe", "\\\\?\\" + root, "\\??\\" + root + "\\child"):
            self.assertTrue(update_windows._within_directory(path, root), path)
        self.assertFalse(update_windows._within_directory(root + "-other\\python.exe", root))
        self.assertFalse(update_windows._within_directory("", root))
        self.assertTrue(update_windows._within_directory("\\\\?\\UNC\\server\\share\\child", "\\\\server\\share"))

    def test_32bit_host_does_not_read_native64_process_with_truncated_pointers(self):
        api = object.__new__(update_windows.WindowsAPI)
        api.pointer_size = 4
        api.kernel32 = Mock()
        api.kernel32.GetCurrentProcess.return_value = 111

        def is_wow64(handle, result):
            ctypes.cast(result, ctypes.POINTER(wintypes.BOOL)).contents.value = handle == 111
            return True

        api.kernel32.IsWow64Process.side_effect = is_wow64
        api._query_peb = Mock()
        with self.assertRaisesRegex(OSError, "32-bit helper"):
            api._current_directory(222)
        api._query_peb.assert_not_called()

    def test_reused_parent_pid_cannot_claim_an_older_child(self):
        self.assertEqual(update_windows._descendants(
            {10}, {11: 10, 12: 10, 13: 11, 14: 12, 15: 10},
            {10: 20, 11: 19, 12: 20, 13: 21, 14: 22}, set(), {11, 12, 13, 14, 15}), {10, 12, 14})
        for root in ("", "C:\\", "relative", os.environ.get("SystemRoot", "C:\\Windows")):
            self.assertFalse(update_windows._safe_root(root))

    def test_exit_code_does_not_substitute_for_signaled_handle(self):
        api = object.__new__(update_windows.WindowsAPI)
        api.kernel32 = Mock()
        api.kernel32.WaitForSingleObject.return_value = update_windows.WAIT_TIMEOUT
        api.kernel32.GetExitCodeProcess.return_value = 0
        self.assertEqual(api.wait(123, 25), "timeout")
        api.kernel32.WaitForSingleObject.assert_called_once_with(123, 25)
        api.kernel32.GetExitCodeProcess.assert_not_called()

    def test_image_in_install_directory_blocks_with_external_cwd_and_deduplicates_names(self):
        api = object.__new__(update_windows.WindowsAPI)
        api.kernel32 = Mock()
        api.kernel32.OpenProcess.side_effect = lambda access, inherit, pid: pid
        api._processes = Mock(return_value=iter([
            (101, "Umeko.exe"), (102, "UMEKO.EXE"), (103, "neighbor.exe"),
        ]))
        images = {
            101: "C:\\UmekoTests\\issue171\\install\\Umeko.exe",
            102: "c:\\umekotests\\issue171\\INSTALL\\UMEKO.EXE",
            103: "C:\\UmekoTests\\issue171\\install-other\\neighbor.exe",
        }
        api._image_path = Mock(side_effect=images.__getitem__)
        api._current_directory = Mock(return_value="C:\\UmekoTests\\issue171\\outside")
        self.assertEqual(api.blockers("C:\\UmekoTests\\issue171\\install"), ["Umeko.exe"])
        # Matching executable paths suffice; only the nonmatching sibling needs cwd inspection.
        api._current_directory.assert_called_once_with(103)
        self.assertEqual(api.kernel32.CloseHandle.call_count, 3)

    @unittest.skipUnless(os.name == "nt", "Windows native error API")
    def test_missing_parent_is_finished_but_access_denial_fails_closed(self):
        api = object.__new__(update_windows.WindowsAPI)
        api.kernel32 = Mock()
        api.kernel32.OpenProcess.return_value = None
        with patch.object(ctypes, "get_last_error", return_value=87):
            self.assertIsNone(api.open_parent(123))
        with patch.object(ctypes, "get_last_error", return_value=5):
            with self.assertRaises(OSError):
                api.open_parent(123)

    def test_protocol_holds_original_handle_until_stdin_eof(self):
        api = Mock()
        api.open_parent.return_value = 123
        api.wait.return_value = "timeout"
        api.blockers.return_value = ["python.exe"]
        commands = '{"command":"wait","timeout":1}\n{"command":"blockers"}\n'
        output = io.StringIO()
        with patch.object(update_windows, "WindowsAPI", return_value=api), patch.object(sys, "stdin", io.StringIO(commands)), patch.object(sys, "stdout", output):
            self.assertEqual(update_windows.main(["321", "C:\\UmekoTests\\issue171\\install"]), 0)
        self.assertEqual([json.loads(line) for line in output.getvalue().splitlines()], [
            {"state": "ready"}, {"state": "timeout"}, {"state": "blockers", "names": ["python.exe"]},
        ])
        api.open_parent.assert_called_once_with(321)
        api.wait.assert_called_once_with(123, 1)
        api.close.assert_called_once_with(123)

    @unittest.skipUnless(os.name == "nt", "Windows native error API")
    def test_stop_blockers_elevates_on_access_denied_and_handles_uac_cancel(self):
        api = object.__new__(update_windows.WindowsAPI)
        api.kernel32 = Mock()
        api.shell32 = Mock()
        api._process_records = Mock(return_value=iter([(os.getpid(), 10, "python.exe"), (444, 1, "Umeko.exe")]))
        api._processes = Mock(return_value=iter([(444, "Umeko.exe")]))
        api._image_path = Mock(return_value="C:\\UmekoTests\\issue171\\install\\Umeko.exe")
        api._current_directory = Mock(return_value="C:\\outside")
        api.is_elevated = Mock(return_value=False)

        def open_process(access, inherit, pid):
            if access & update_windows.PROCESS_TERMINATE:
                return None
            return pid

        api.kernel32.OpenProcess.side_effect = open_process
        with patch.object(ctypes, "get_last_error", return_value=update_windows.ERROR_ACCESS_DENIED):
            # When UAC is cancelled, return cancelled=True cleanly without crashing.
            with patch.object(api, "_run_elevated_stop_blockers", return_value={"cancelled": True, "elevated": False}) as run_uac:
                cancelled = api.stop_blockers("C:\\UmekoTests\\issue171\\install", elevate=True)
                run_uac.assert_called_once()
            self.assertTrue(cancelled["cancelled"])
            self.assertFalse(cancelled["elevated"])
            self.assertTrue(cancelled["accessDenied"])
            self.assertEqual(cancelled["denied"], ["Umeko.exe"])

            # When UAC succeeds, return elevated=True and cleared remaining blockers.
            with patch.object(api, "_run_elevated_stop_blockers", return_value={
                "stopped": ["Umeko.exe"], "denied": [], "failed": [], "remaining": [],
                "accessDenied": False, "elevated": True, "cancelled": False,
            }) as run_uac:
                elevated = api.stop_blockers("C:\\UmekoTests\\issue171\\install", elevate=True)
                run_uac.assert_called_once()
            self.assertFalse(elevated["cancelled"])
            self.assertTrue(elevated["elevated"])
            self.assertEqual(elevated["stopped"], ["Umeko.exe"])
            self.assertEqual(elevated["remaining"], [])

    def test_protocol_stop_blockers_command_and_oneshot_mode_without_stdio(self):
        api = Mock()
        api.open_parent.return_value = 123
        api.stop_blockers.return_value = {
            "stopped": ["node.exe"], "denied": [], "failed": [], "remaining": [],
            "accessDenied": False, "elevated": False, "cancelled": False,
        }
        commands = '{"command":"stop_blockers","elevate":true}\n'
        output = io.StringIO()
        with patch.object(update_windows, "WindowsAPI", return_value=api), patch.object(sys, "stdin", io.StringIO(commands)), patch.object(sys, "stdout", output):
            self.assertEqual(update_windows.main(["321", "C:\\UmekoTests\\issue171\\install"]), 0)
        self.assertEqual([json.loads(line) for line in output.getvalue().splitlines()], [
            {"state": "ready"},
            {"state": "stopped", "stopped": ["node.exe"], "denied": [], "failed": [], "remaining": [],
             "accessDenied": False, "elevated": False, "cancelled": False},
        ])
        api.stop_blockers.assert_called_once_with("C:\\UmekoTests\\issue171\\install", elevate=True)

        # Windowed elevated --stop-blockers mode must work with None stdio and write JSON result.
        with tempfile.TemporaryDirectory() as tmp:
            result_file = os.path.join(tmp, "result.json")
            api.stop_blockers.reset_mock()
            with patch.object(update_windows, "WindowsAPI", return_value=api), patch.object(sys, "stdin", None), patch.object(sys, "stdout", None):
                self.assertEqual(update_windows.main(["--stop-blockers", "C:\\UmekoTests\\issue171\\install", result_file, "100,200"]), 0)
            api.stop_blockers.assert_called_once_with("C:\\UmekoTests\\issue171\\install", elevate=False, exclude_pids=[100, 200])
            self.assertEqual(json.loads(Path(result_file).read_text(encoding="utf-8"))["stopped"], ["node.exe"])


@unittest.skipUnless(os.name == "nt", "Windows native process API")
class NativeProcessTests(unittest.TestCase):
    def test_utf8_guard_protocol_on_cp936_pipes(self):
        image = r"C:\UmekoAccept_pr653\中文 验收 路径\Umeko\Umeko.exe"
        profile = r"C:\用户组\Umeko 数据"
        command = {
            "command": "stop-umeko", "profileDir": profile, "matchNames": False,
            "managedProcesses": [{"pid": 4294967295, "start": "1", "image": image}],
        }
        # Run the native guard against an empty install and an absent parent.
        # Report exactly what reached cleanup through the guard's output stream.
        script = """
import codecs, sys
from app import update_windows as guard
assert not sys.flags.utf8_mode and codecs.lookup(sys.stdin.encoding).name == 'gbk', sys.stdin.encoding
if sys.argv[1] == 'inherited':
    sys.stdin = sys.stdout = None
stop = guard.WindowsAPI.stop_umeko_processes
def observe(self, directory, **kwargs):
    stop(self, directory, **kwargs)
    observed.update(profile=kwargs['profile_dir'], processes=kwargs['managed_processes'])
observed = {}
guard.WindowsAPI.stop_umeko_processes = observe
emit = guard._emit
def report(value, output):
    if value.get('state') == 'cleaned':
        value.update(observed, encoding=output.encoding)
    emit(value, output)
guard._emit = report
sys.exit(guard.main(['4294967295', sys.argv[2]]))
"""
        with tempfile.TemporaryDirectory() as directory:
            for mode in ("stdio", "inherited"):
                with self.subTest(mode=mode):
                    result = subprocess.run(
                        [sys.executable, "-c", script, mode, directory],
                        cwd=Path(__file__).resolve().parents[1],
                        env=dict(os.environ, PYTHONUTF8="0", PYTHONIOENCODING="cp936:replace"),
                        input=(json.dumps(command, ensure_ascii=False) + "\n").encode("utf-8"),
                        capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=30,
                    )
                    replies = [json.loads(line) for line in result.stdout.decode("utf-8").splitlines()]
                    self.assertEqual(result.returncode, 0, (replies, result.stderr))
                    self.assertEqual(replies, [{"state": "ready"}, {
                        "state": "cleaned", "exited": True, "encoding": "utf-8",
                        "profile": profile, "processes": command["managedProcesses"],
                    }])

    def setUp(self):
        root = Path("C:/UmekoTests/issue171")
        root.mkdir(parents=True, exist_ok=True)
        self.workspace = tempfile.TemporaryDirectory(prefix="native-helper-", dir=root)
        self.addCleanup(self.workspace.cleanup)
        self.api = update_windows.WindowsAPI()

    def _child(self, cwd):
        executable = getattr(sys, "_base_executable", None) or sys.executable
        child = subprocess.Popen(
            [executable, "-c", "import time; print('ready', flush=True); time.sleep(120)"],
            cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.addCleanup(child.stdout.close)
        self.addCleanup(self._stop_child, child)
        self.assertEqual(child.stdout.readline().strip(), b"ready")
        return child

    @staticmethod
    def _stop_child(child):
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=10)

    def test_explicit_breakaway_survives_job_owner_exit_and_auto_cleanup(self):
        launcher = """
import ctypes, subprocess, sys, time
from app import windows_job
job = windows_job.create_kill_on_close_job(allow_breakaway=True)
windows_job.expect(windows_job.assign_job(job, ctypes.c_void_p(-1)))
def launch(flags):
    return subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],
                            creationflags=subprocess.CREATE_NO_WINDOW | flags,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
external = launch(subprocess.CREATE_BREAKAWAY_FROM_JOB)
managed = launch(0)
print(external.pid, managed.pid, flush=True)
time.sleep(60)
"""
        parent = subprocess.Popen([sys._base_executable, '-c', launcher],
                                  creationflags=subprocess.CREATE_NO_WINDOW, stdout=subprocess.PIPE)
        self.addCleanup(parent.stdout.close)
        self.addCleanup(self._stop_child, parent)
        external, managed = map(int, parent.stdout.readline().split())
        owner, survivor, worker = handles = [self.api.open_parent(pid) for pid in (parent.pid, external, managed)]
        for handle in handles:
            self.addCleanup(self.api.close, handle)
        self.addCleanup(self.api.kernel32.TerminateProcess, survivor, 1)
        self._stop_child(parent)
        self.assertEqual(self.api.wait(worker, 3000), "exited")
        self.assertEqual(self.api.wait(survivor, 0), "timeout")
        self.api.stop_umeko_processes(self.workspace.name, parent_pid=parent.pid,
                                      parent_handle=owner, match_names=False)
        self.assertEqual(self.api.wait(survivor, 0), "timeout")

    def test_auto_cleanup_owns_tree_and_managed_helpers_but_not_cwd(self):
        base = Path(self.workspace.name)
        install, profile = base / "app", base / "profile"
        runtime = install / "installer-runtime"
        node = shutil.which("node")
        self.assertIsNotNone(node)

        def launch(directory, script="setInterval(()=>{},1000)", name="worker.exe"):
            directory.mkdir(parents=True, exist_ok=True)
            exe = directory / name
            if not exe.exists():
                shutil.copyfile(node, exe)
            child = subprocess.Popen([exe, "-e", script, node], stdout=subprocess.PIPE,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
            self.addCleanup(child.stdout.close)
            self.addCleanup(self._stop_child, child)
            return child

        script = """
            const next = Number(process.argv[2] || 0);
            console.log(process.pid);
            if(next < 2) require('node:child_process').spawn(process.execPath,
                ['-e',process._eval,process.argv[1],String(next+1)],{stdio:'inherit',windowsHide:true});
            setTimeout(()=>process.exit(2),15000);
        """
        tree = launch(install, script)
        handles, tree_pids = [], set()
        for _ in range(3):
            pid = int(tree.stdout.readline())
            tree_pids.add(pid)
            handle = self.api.open_parent(pid)
            self.addCleanup(self.api.close, handle)
            self.addCleanup(self.api.wait, handle, 2000)
            self.addCleanup(self.api.kernel32.TerminateProcess, handle, 1)
            handles.append(handle)
        browser = base / "chrome.exe"
        host = base / "umeko-command-host.exe"
        bundled = install / "node.exe"
        editor = base / "java.exe"
        for exe in (browser, host, bundled, editor):
            shutil.copyfile(node, exe)
        # Use a launcher without a kill-on-close job so a surviving browser
        # remains independent when the updater terminates the launcher.
        service_script = install / "service worker.py"
        service_script.write_text("import time; time.sleep(15)", encoding="utf8")
        launcher = """
import subprocess, sys, time
for exe in sys.argv[2:]:
    subprocess.Popen([exe, '-e', "const child=require('node:child_process').spawn(process.argv[1],"+
        "[process.argv[2]],{windowsHide:true});console.log(process.pid,child.pid)",
        sys.executable, sys.argv[1]], stdout=sys.stdout, creationflags=subprocess.CREATE_NO_WINDOW)
time.sleep(20)
"""
        branches = subprocess.Popen([sys._base_executable, "-c", launcher, service_script, browser, host, bundled, editor],
                                    stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
        launcher_handle = self.api.open_parent(branches.pid)
        self.addCleanup(self.api.close, launcher_handle)
        self.addCleanup(branches.stdout.close)
        self.addCleanup(self._stop_child, branches)
        survivors = []
        for _ in range(4):
            pair = list(map(int, branches.stdout.readline().split()))
            self.assertEqual(len(pair), 2)
            tree_pids.update(pair)
            for pid in pair:
                handle = self.api.open_parent(pid)
                self.addCleanup(self.api.close, handle)
                self.addCleanup(self.api.wait, handle, 2000)
                self.addCleanup(self.api.kernel32.TerminateProcess, handle, 1)
                if pid == pair[0]:
                    is_external = Path(self.api._image_path(handle)) in (browser, editor)
                (survivors if is_external else handles).append(handle)
        self.assertEqual(len(survivors), 4)
        tree_pids.add(branches.pid)
        managed = launch(profile / "local-capabilities")
        excluded = launch(install)
        active = launch(runtime, name="Umeko.exe")
        other = launch(base / "other", name="uMeKo.exe")
        helper = launch(base / "other", name="umeko-cua.exe")
        installer = launch(install, """
            const child = require('node:child_process').spawn(process.execPath,
                ['-e','setTimeout(()=>{},15000)'], {windowsHide:true});
            console.log(child.pid);
        """)
        descendant = int(installer.stdout.readline())
        handle = self.api.open_parent(descendant)
        self.addCleanup(self.api.close, handle)
        self.addCleanup(self.api.wait, handle, 2000)
        self.addCleanup(self.api.kernel32.TerminateProcess, handle, 1)
        external = self._child(install)
        # Limit global executable-name matching to real processes started by this test.
        records = list(self.api._process_records())
        owned = tree_pids | {os.getpid(), os.getppid(), descendant, installer.pid, managed.pid,
                             external.pid, other.pid, helper.pid, active.pid, excluded.pid}
        with patch.object(self.api, "_process_records", return_value=[r for r in records if r[0] in owned]):
            protected = self.api.stop_umeko_processes(
                str(install), profile_dir=str(profile), parent_pid=branches.pid, parent_handle=launcher_handle,
                installer_pid=installer.pid, exclude_pids=[excluded.pid],
                managed_processes=[dict(pid=tree.pid, start=str(self.api._created(handles[0])),
                                        image=self.api._image_path(handles[0]))],
                exclude_dirs=[str(runtime)])
        self.assertEqual(self.api.wait(handle, 0), "timeout")
        self.assertEqual(self.api.wait(launcher_handle, 0), "exited")
        for survivor in survivors:
            self.assertIn(self.api.kernel32.GetProcessId(survivor), protected)
            self.assertEqual(self.api.wait(survivor, 0), "timeout")
        self.assertIsNotNone(other.wait(timeout=2))
        self.assertIsNotNone(helper.wait(timeout=2))
        for handle in handles:
            self.assertEqual(self.api.wait(handle, 1000), "exited")
        self.assertIsNotNone(managed.wait(timeout=2))
        for survivor in (excluded, active, external, installer):
            self.assertIsNone(survivor.poll())
        self.assertTrue({os.getpid(), os.getppid()} <= self.api._excluded_pids())

    def test_registered_service_does_not_own_external_interpreters(self):
        base = Path(self.workspace.name)
        install = base / "app"
        install.mkdir()
        # Exercise real image paths and command lines without starting any GUI.
        for name in ("python3.exe", "java.exe"):
            shutil.copyfile(sys._base_executable, base / name)
        server = """
import os, subprocess, time
for args in (['python3.exe', '-m', 'idlelib'], ['java.exe', '-jar', 'Editor.jar']):
    args[0] = os.path.abspath(args[0])
    child = subprocess.Popen(args, creationflags=subprocess.CREATE_NO_WINDOW | 0x4)  # CREATE_SUSPENDED
    print(child.pid, flush=True)
time.sleep(30)
"""
        service = subprocess.Popen([sys._base_executable, "-c", server], cwd=base,
                                   stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(service.stdout.close)
        self.addCleanup(self._stop_child, service)
        children = []
        for _ in range(2):
            handle = self.api.open_parent(int(service.stdout.readline()))
            self.addCleanup(self.api.close, handle)
            self.addCleanup(self.api.wait, handle, 2000)
            self.addCleanup(self.api.kernel32.TerminateProcess, handle, 1)
            children.append(handle)
        handle = self.api.open_parent(service.pid)
        self.addCleanup(self.api.close, handle)
        registered = dict(pid=service.pid, start=str(self.api._created(handle)), image=self.api._image_path(handle))
        self.api.stop_umeko_processes(str(install), match_names=False, managed_processes=[registered])
        self.assertEqual(self.api.wait(handle, 0), "exited")
        self.assertEqual([self.api.wait(h, 0) for h in children], ["timeout", "timeout"])

    def test_bundled_node_requires_ownership_and_external_script_remains_a_blocker(self):
        base = Path(self.workspace.name)
        install = base / "app"
        node = install / "runtime" / "node.exe"
        node.parent.mkdir(parents=True)
        shutil.copyfile(shutil.which("node"), node)

        def launch(script):
            script.write_text("console.log('ready');setInterval(()=>{},1000)", encoding="utf8")
            child = subprocess.Popen([node, script], cwd=base, stdout=subprocess.PIPE,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
            self.addCleanup(child.stdout.close)
            self.addCleanup(self._stop_child, child)
            self.assertEqual(child.stdout.readline().strip(), b"ready")
            return child

        user = launch(base / "my-script.js")
        worker = launch(node.parent / "bridge.mjs")
        protected = self.api.stop_umeko_processes(str(install), match_names=False)
        self.assertEqual(worker.wait(timeout=3), 1)
        self.assertIsNone(user.poll())
        self.assertIn((user.pid, "node.exe"), self.api.blocker_processes(str(install), protected))

    def test_external_lockers_remain_available_for_manual_stop(self):
        base = Path(self.workspace.name)
        install = base / "app"
        install.mkdir()
        lockers = []
        for name in ("code.exe", "explorer.exe"):
            exe = base / name
            shutil.copyfile(shutil.which("node"), exe)
            child = subprocess.Popen([exe, "-e", "console.log('ready');setInterval(()=>{},1000)"],
                                     cwd=install, stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
            self.addCleanup(child.stdout.close)
            self.addCleanup(self._stop_child, child)
            self.assertEqual(child.stdout.readline().strip(), b"ready")
            lockers.append((child, name))
        commands = [{"command": "stop-umeko", "matchNames": False}, {"command": "blockers"},
                    {"command": "stop_blockers", "elevate": False}]
        def requests():
            yield json.dumps(commands[0])
            for child, _ in lockers:
                self.assertIsNone(child.poll())
            self.assertCountEqual(self.api.blocker_processes(str(install)), [(c.pid, n) for c, n in lockers])
            yield from map(json.dumps, commands[1:])

        output = io.StringIO()
        with patch.object(sys, "stdin", requests()), patch.object(sys, "stdout", output):
            self.assertEqual(update_windows.main(["2147483647", str(install)]), 0)
        results = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertCountEqual(results[2]["names"], ["code.exe", "explorer.exe"])
        self.assertCountEqual(results[3]["stopped"], ["code.exe", "explorer.exe"])
        self.assertEqual(results[3]["remaining"], [])
        for child, _ in lockers:
            self.assertIsNotNone(child.wait(timeout=2))

    def test_junction_matches_real_image(self):
        base = Path(self.workspace.name)
        real, alias = base / "real", base / "alias"
        real.mkdir()
        subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", alias, real], check=True,
                       capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertTrue(update_windows._within_directory(str(real / "node.exe"), str(alias)))
        self.assertTrue(update_windows._within_directory(str(alias / "node.exe"), str(real)))

    def test_registered_worker_after_launcher_exit(self):
        from types import SimpleNamespace
        from app.update import _managed_processes
        root = Path(self.workspace.name) / "install"
        root.mkdir()
        server = """
import subprocess, sys, time
child = subprocess.Popen([sys.argv[1], '-e', 'setInterval(()=>{},30000)'],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         creationflags=subprocess.CREATE_NO_WINDOW)
print(child.pid, flush=True)
time.sleep(30)
"""
        launcher = """
import subprocess, sys
worker = subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]],
                          creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE)
print(worker.pid, int(worker.stdout.readline()), flush=True)
sys.stdin.readline()
"""
        child = subprocess.Popen([sys._base_executable, "-c", launcher, server, shutil.which("node")],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(self._stop_child, child)
        self.addCleanup(child.stdout.close)
        worker, tool = map(int, child.stdout.readline().split())
        handles = []
        for pid in (worker, tool):
            handle = self.api.open_parent(pid)
            handles.append(handle)
            self.addCleanup(self.api.close, handle)
            self.addCleanup(self.api.wait, handle, 2000)
            self.addCleanup(self.api.kernel32.TerminateProcess, handle, 1)
        record = SimpleNamespace(process=SimpleNamespace(processId=lambda: worker))
        controller = SimpleNamespace(_pool=SimpleNamespace(records={"session": record}))
        registered = next(row for row in _managed_processes(controller) if row["pid"] == worker)
        child.stdin.write(b"exit\n")
        child.stdin.close()
        self.assertEqual(child.wait(timeout=5), 0)
        args = dict(parent_pid=child.pid, match_names=False)
        for change in (dict(start="1"), dict(image="other.exe")):
            self.api.stop_umeko_processes(str(root), managed_processes=[{**registered, **change}], **args)
            self.assertEqual([self.api.wait(h, 0) for h in handles], ["timeout", "timeout"])
        registered_tool = dict(pid=tool, start=str(self.api._created(handles[1])),
                               image=self.api._image_path(handles[1]))
        self.api.stop_umeko_processes(str(root), managed_processes=[registered, registered_tool], **args)
        self.assertEqual([self.api.wait(h, 0) for h in handles], ["exited", "exited"])

    def test_launcher_installer_and_helper_chain(self):
        base = Path(self.workspace.name)
        node = shutil.which("node")
        install = base / "app"
        install.mkdir()
        # Use a real interpreter installed under the test application root.
        launcher = install / Path(sys._base_executable).name
        shutil.copyfile(sys._base_executable, launcher)
        dll = Path(sys.base_prefix) / f"python{sys.version_info.major}{sys.version_info.minor}.dll"
        shutil.copyfile(dll, install / dll.name)
        installer = install / "installer.exe"
        shutil.copyfile(node, installer)
        # The helper runs below the installer. A query-only pinned handle
        # reproduces the automatic pass lacking terminate access.
        helper = """
import json, os, sys
from app.update_windows import WindowsAPI, SYNCHRONIZE, PROCESS_QUERY_LIMITED_INFORMATION
api = WindowsAPI()
root, mode, old, installer = sys.argv[1:]
old, installer = int(old), int(installer)
handle = (api.open_parent(old) if mode == 'auto' else
          api.kernel32.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, old))
if mode == 'sync':
    import ctypes
    from unittest.mock import patch
    api.close(handle)
    native_open = api.kernel32.OpenProcess
    def limited(access, inherit, pid):
        if pid == old and access & PROCESS_QUERY_LIMITED_INFORMATION:
            ctypes.set_last_error(5)
            return None
        return native_open(access, inherit, pid)
    with patch.object(api.kernel32, 'OpenProcess', side_effect=limited):
        handle = api.open_parent(old)
try:
    args = dict(parent_pid=old, parent_handle=handle, installer_pid=installer)
    protected = api.stop_umeko_processes(root, match_names=False, **args)
    result = dict(before=api.wait(handle, 0), installer=installer, helper=os.getpid(),
                  protected=installer in protected and os.getpid() in protected)
    if mode == 'oneshot':
        from app.update_windows import main
        output = os.path.join(root, 'result.json')
        csv = ','.join(map(str, protected))
        main(['--stop-blockers', root, output, csv, str(installer), str(old), str(api._created(handle))])
        with open(output, encoding='utf-8') as stream:
            result['manual'] = json.load(stream)
    elif mode == 'sync':
        from app.update_windows import main
        def elevate(directory, excluded, *, launcher):
            assert old not in excluded and installer in excluded and os.getpid() in excluded
            assert launcher == (installer, old, 0)
            output = os.path.join(root, 'result.json')
            csv = ','.join(map(str, excluded))
            for start in (1, launcher[2]):
                assert main(['--stop-blockers', directory, output, csv, str(installer), str(old), str(start)]) == 0
                if start:
                    assert api.wait(handle, 0) == 'timeout'
            with open(output, encoding='utf-8') as stream:
                return json.load(stream)
        with patch.object(api, 'is_elevated', return_value=False), patch.object(
                api, '_run_elevated_stop_blockers', side_effect=elevate):
            result['manual'] = api.stop_blockers(root, exclude_pids=protected, **args)
    elif mode == 'manual':
        result['manual'] = api.stop_blockers(root, elevate=False, exclude_pids=protected, **args)
    result['after'] = api.wait(handle, 0)
    print(json.dumps(result), flush=True)
    sys.stdin.read()
finally:
    api.close(handle)
"""
        run_installer = """
            const [python,helper,root,mode,old] = process.argv.slice(1);
            require('node:child_process').spawn(python,['-c',helper,root,mode,old,String(process.pid)],
                {stdio:'inherit',windowsHide:true});
        """
        run_old = """
import os, subprocess, sys, time
base = os.getcwd()
os.chdir(sys.argv[-2])
subprocess.Popen([*sys.argv[1:], str(os.getpid())], cwd=base, stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr, creationflags=subprocess.CREATE_NO_WINDOW)
time.sleep(20)
"""
        for mode in ("auto", "manual", "oneshot", "sync"):
            child = subprocess.Popen([launcher, "-c", run_old, installer, "-e", run_installer,
                                      sys._base_executable, helper, install, mode],
                                     env={**os.environ, "PYTHONHOME": sys.base_prefix},
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
            self.addCleanup(self._stop_child, child)
            try:
                line = child.stdout.readline()
                self.assertTrue(line.startswith(b"{"), (mode, line, child.poll()))
                result = json.loads(line)
                self.assertTrue(result["protected"])
                self.assertEqual(result["before"], "exited" if mode == "auto" else "timeout")
                self.assertEqual(result["after"], "exited")
                if mode != "auto":
                    self.assertIn(Path(sys._base_executable).name, result["manual"]["stopped"])
                for key in ("installer", "helper"):
                    handle = self.api.open_parent(result[key])
                    self.addCleanup(self.api.close, handle)
                    self.addCleanup(self.api.wait, handle, 5000)
                    self.assertEqual(self.api.wait(handle, 0), "timeout")
            finally:
                child.stdin.close()
                child.stdout.close()

    def test_real_process_handle_waits_for_termination(self):
        child = self._child(self.workspace.name)
        handle = self.api.open_parent(child.pid)
        try:
            self.assertEqual(self.api.wait(handle, 25), "timeout")
            child.terminate()
            self.assertEqual(self.api.wait(handle, 10000), "exited")
        finally:
            self.api.close(handle)

    def test_real_cwd_occupies_install_directory_with_external_executable(self):
        # Python's executable lives outside the unique test install directory.
        self.assertFalse(update_windows._within_directory(sys.executable, self.workspace.name))
        child = self._child(self.workspace.name)
        # PEB parameters exist after interpreter startup; synchronize without input injection.
        query = self.api.kernel32.OpenProcess(update_windows.PROCESS_QUERY_LIMITED_INFORMATION | update_windows.PROCESS_VM_READ, False, child.pid)
        self.assertTrue(query)
        try:
            image = self.api._image_path(query)
            self.assertFalse(update_windows._within_directory(image, self.workspace.name))
            self.assertTrue(update_windows._within_directory(self.api._current_directory(query), self.workspace.name))
        finally:
            self.api.close(query)
        expected_name = Path(sys.executable).name.casefold()
        self.assertIn(expected_name, [name.casefold() for name in self.api.blockers(self.workspace.name)])
        child.terminate()
        child.wait(timeout=10)
        self.assertEqual(self.api.blockers(self.workspace.name), [])

    def test_real_stop_blockers_terminates_locking_child_without_uac_and_spares_sibling(self):
        sibling = tempfile.TemporaryDirectory(prefix="native-sibling-", dir=Path(self.workspace.name).parent)
        self.addCleanup(sibling.cleanup)
        holder = self._child(self.workspace.name)
        unrelated = self._child(sibling.name)
        expected_name = Path(sys.executable).name.casefold()
        self.assertIn(expected_name, [name.casefold() for name in self.api.blockers(self.workspace.name)])
        with patch.object(self.api, "_run_elevated_stop_blockers") as run_uac:
            result = self.api.stop_blockers(self.workspace.name, elevate=True)
            run_uac.assert_not_called()
        self.assertIn(expected_name, [name.casefold() for name in result["stopped"]])
        self.assertEqual(result["remaining"], [])
        self.assertFalse(result["cancelled"])
        self.assertIsNotNone(holder.wait(timeout=5))
        # Unrelated process outside install directory must remain untouched.
        self.assertIsNone(unrelated.poll())

    def test_real_wow64_current_directory_and_occupancy(self):
        executable = Path(os.environ.get("WINDIR", "C:/Windows")) / "SysWOW64" / "cmd.exe"
        if not executable.is_file():
            self.skipTest("SysWOW64/cmd.exe is unavailable; no real WOW64 evidence")
        if self.api.pointer_size != 8:
            self.skipTest("Real WOW64 PEB query requires a 64-bit host Python")
        child = subprocess.Popen(
            [str(executable), "/d", "/q"], cwd=self.workspace.name,
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.addCleanup(self._stop_child, child)
        self.addCleanup(child.stdin.close)
        handle = self.api.kernel32.OpenProcess(
            update_windows.PROCESS_QUERY_LIMITED_INFORMATION | update_windows.PROCESS_VM_READ,
            False, child.pid,
        )
        self.assertTrue(handle)
        try:
            # No stdin content is sent. An open pipe keeps hidden cmd waiting.
            self.assertIsNone(child.poll())
            self.assertNotEqual(self.api._query_peb(handle, wow64=True), 0,
                                "SysWOW64/cmd.exe did not expose a WOW64 PEB")
            self.assertTrue(update_windows._within_directory(
                self.api._current_directory(handle), self.workspace.name))
            self.assertIn("cmd.exe", [name.casefold() for name in self.api.blockers(self.workspace.name)])
        finally:
            self.api.close(handle)
            self._stop_child(child)
            child.stdin.close()

    def test_pythonw_with_none_stdio_uses_real_inherited_protocol_pipes(self):
        candidates = [Path(sys.executable).with_name("pythonw.exe")]
        base_executable = getattr(sys, "_base_executable", None)
        if base_executable:
            candidates.append(Path(base_executable).with_name("pythonw.exe"))
        executable = next((path for path in candidates if path.is_file()), None)
        if executable is None:
            self.skipTest("pythonw.exe is unavailable; no real windowed-runtime evidence")
        repository = str(Path(__file__).resolve().parents[1])
        script = (
            f"import sys; sys.path.insert(0, {repository!r}); "
            "from app import update_windows; "
            "sys.stdin = sys.stdout = sys.stderr = None; "
            f"raise SystemExit(update_windows.main([{str(os.getpid())!r}, {self.workspace.name!r}]))"
        )
        child = subprocess.Popen(
            [str(executable), "-c", script], cwd=self.workspace.name,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.addCleanup(self._stop_child, child)
        for stream in (child.stdin, child.stdout, child.stderr):
            self.addCleanup(stream.close)
        output, errors = child.communicate('{"command":"wait","timeout":0}\n', timeout=15)
        self.assertEqual(child.returncode, 0, errors)
        self.assertEqual([json.loads(line) for line in output.splitlines()], [
            {"state": "ready"}, {"state": "timeout"},
        ])


if __name__ == "__main__":
    unittest.main(verbosity=2)
