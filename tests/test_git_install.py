"""Parser and disposable Git fetch coverage for app.git_install."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import git_install


class _EmptyPipe:
    raw = None
    def read1(self, _size):
        return b""
    def close(self):
        return None


class _RunningStreamingProcess:
    pid = 123
    returncode = None
    stdout = None
    stderr = _EmptyPipe()
    def poll(self):
        return self.returncode


def _git(*args, input=None):
    return subprocess.run(
        ["git", *args], input=input, check=True, stdout=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout.decode("utf8")


class GitGuardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix=".umeko-git-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_transport_policy(self):
        args = git_install._command("git", self.root, ["fetch"])
        for item in ("protocol.allow=never", "protocol.ssh.allow=always",
                     "protocol.https.allow=always", "protocol.file.allow=never",
                     "protocol.ext.allow=never", "core.askPass=", "core.pager=cat",
                     "diff.external=", "http.followRedirects=initial", "credential.helper="):
            with self.subTest(item=item):
                self.assertIn(item, args)

    def test_environment_case_isolation(self):
        ca = self.root / "ca.pem"
        ca.touch()
        with patch("app.update.update_environment") as update:
            update.return_value.toStringList.return_value = [
                "git_ssh_command=bad", "Git_Config_Count=50", "ssh_AskPass=bad",
                "SSH_AskPass_REQUIRE=force", "gcm_interactive=always",
                f"Ssl_Cert_File={ca}", f"Requests_Ca_Bundle={ca}", f"git_ssl_cainfo={ca}"]
            env = git_install._environment("ssh://host/a", self.root, self.root)
        self.assertEqual(len(env), len({key.upper() for key in env}))
        self.assertFalse({"GIT_SSH_COMMAND", "SSH_ASKPASS"} & {key.upper() for key in env})
        for key in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "GIT_SSL_CAINFO"):
            self.assertEqual(env[key], str(ca))
        self.assertEqual(env["SSH_ASKPASS_REQUIRE"], "never")

    def test_preflight_blocks_checkout_of_oversized_sibling(self):
        commands = []
        def run(git, hooks, args, *rest):
            commands.append(args)
            return "100644 blob abc 999\tsibling\tfile\0"
        with patch.object(git_install, "_run_git", run), patch.object(git_install, "MAX_WORKTREE_BYTES", 50):
            with self.assertRaises(git_install.GitInstallError):
                git_install.clone_git_source("ssh://host/a#main:small", parent=self.root)
        self.assertEqual(commands[-1], ["ls-tree", "-z", "-r", "-l", "--full-tree", "FETCH_HEAD"])

    def test_tree_modes_and_aggregate_limits(self):
        for record in ("160000 commit abc -\tsub\0", "120000 blob abc 2\tlink\0",
                       "100644 blob abc 6\ta\0" * 2, "100644 blob abc 1\ta\0" * 3):
            with self.subTest(record=record), patch.object(git_install, "MAX_WORKTREE_BYTES", 10), \
                    patch.object(git_install, "MAX_WORKTREE_FILES", 2), self.assertRaises(git_install.GitInstallError):
                git_install._check_index_for_symlinks(record)

    def run_fake(self, timeout):
        git_install._run_git("git", self.root, ["fetch"], {}, self.root, None, timeout, lambda _: None)

    def test_live_cap_kills_fetch(self):
        pack = self.root / "repo/.git/objects/pack/temp"
        pack.parent.mkdir(parents=True)
        pack.write_bytes(b"x" * 21)
        process = _RunningStreamingProcess()
        with patch.object(git_install, "MAX_WORKTREE_BYTES", 10), patch.object(subprocess, "Popen", return_value=process) as spawn, \
                patch.object(git_install, "_kill_process") as kill:
            with self.assertRaisesRegex(git_install.GitInstallError, "磁盘空间"):
                self.run_fake(time.monotonic() + 2)
            kill.assert_called_once_with(process)

    def test_job_and_kill_timeout(self):
        process = _RunningStreamingProcess()
        with patch.object(subprocess, "Popen", return_value=process) as spawn, patch.object(git_install, "_kill_process"), \
                patch.object(git_install, "assign_subprocess", create=True) as assign:
            with self.assertRaises(git_install.GitInstallTimeout):
                self.run_fake(0)
            assign.assert_called_once_with(process)
            self.assertEqual(spawn.call_args.kwargs["stdin"], subprocess.DEVNULL)

    def test_readonly_retries_original_operation(self):
        path = self.root / "pack"
        path.touch()
        calls = []
        def retry(name):
            calls.append(name)
            if len(calls) == 1:
                raise PermissionError()
        git_install._remove_readonly(retry, str(path), None)
        self.assertEqual(calls, [str(path)] * 2)

    def test_git_junction_rejected(self):
        with patch.object(Path, "is_junction", lambda p: p == self.root, create=True):
            with self.assertRaises(git_install.GitInstallError):
                git_install._check_tree(self.root)

    def test_windows_git_discovery_and_fallback(self):
        git = self.root / "cmd/git.exe"
        git.parent.mkdir()
        git.touch()
        with patch("app.git_for_windows.find_git_bash") as bash, \
                patch("app.desktop_preferences.startup_settings", return_value={"gitBashPath":"custom"}), \
                patch("app.data_location.resolve_data_location") as location, \
                patch("app.sandbox_git_bash.find_git_bash", return_value=self.root) as sandbox, \
                patch.object(git_install, "os", wraps=os) as platform:
            platform.name = "nt"
            location.return_value.directory = self.root
            for suffix in ("usr/bin/bash.exe", "bin/bash.exe"):
                bash.return_value = self.root / suffix
                self.assertEqual(Path(git_install.find_git()), git)
            sandbox.assert_not_called()
            bash.return_value = self.root / "other/path/usr/bin/bash.exe"
            self.assertEqual(Path(git_install.find_git()), git)
            sandbox.assert_called_once()

    def test_trim_and_tree_slash(self):
        self.assertEqual(git_install.parse_git_source("  https://host/a.git  ").url, "https://host/a.git")
        self.assertEqual(git_install.parse_git_source("https://host/o/r/tree/main/").ref, "main")

    def test_invalid_segments_hosts_users_and_refs(self):
        for value in ("https://host/a b", "git@-oProxyCommand=calc:a", "git@a@b:a",
                      "git@[bad:1]:a", "git@a;b:a", "ssh://-oProxyCommand=calc@host/a",
                      "https://%2Du@host/a", "ssh://a%20b@host/a",
                      "https://host/org%2F..%2Fevil/repo/tree/main/sub",
                      "https://host/org/a%2F..%2F..%2Frepo.git", "ssh://host/a%5Cb",
                      "https://host/a#+ref", "https://host/a#ref\\name"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                git_install.parse_git_source(value)

    def test_ipv6_credentials(self):
        self.assertEqual(git_install.sanitize_git_url("https://user:secret@[2001:db8::1]:8443/o/r.git"),
                         "https://***@[2001:db8::1]:8443/o/r.git")
        git_install.parse_git_source("git@[2001:db8::1]:o/r.git")

    def test_progress_allowlist_and_framing(self):
        accepted = git_install._parse_git_progress_frame(
            b"Receiving objects: 100% (2/2), 12.4 MiB | 1.8 MiB/s, done."
        )
        self.assertEqual(accepted[1], 100)
        self.assertIn("Receiving objects", accepted[0])
        for frame in (
            "remote: https://user:secret@example.invalid/repo",
            "Receiving objects: 101% (2/2), done.",
            "Receiving objects: 50% (1/2), https://user:secret@example.invalid",
            "Unknown phase: 100% (1/1), done.",
            "Receiving objects: 50% (1/2), \x1b[31munsafe\x1b[0m",
        ):
            with self.subTest(frame=frame):
                self.assertIsNone(git_install._parse_git_progress_frame(frame))

    def test_streaming_progress_reads_chunk_boundaries_and_discards_oversized(self):
        class Pipe:
            def __init__(self, chunks):
                self.chunks = iter(chunks)
            def read1(self, _size):
                return next(self.chunks, b"")
            def close(self):
                return None

        class Process:
            def __init__(self):
                self.stderr = Pipe([
                    b"Enumerating objects: 1",
                    b"00% (2/2), done.\r", b"\nremote: https://u:p@example.invalid\n",
                    b"x" * 2050 + b"\n",
                    b"Receiving objects: 50% (1/2), 1.2 MiB | 2.3 MiB/s, done.",
                ])
                self.stdout = None
                self.returncode = 0
                self.pid = 123
            def poll(self):
                return self.returncode

        process = Process()
        details = []
        with patch.object(subprocess, "Popen", return_value=process) as spawn:
            git_install._run_git(
                "git", self.root, ["fetch", "--", "https://example.invalid/repo", "HEAD"],
                {}, self.root, None, time.monotonic() + 5, lambda _stage: None,
                lambda stage, percent: details.append((stage, percent)),
            )
        command = spawn.call_args.args[0]
        self.assertIn("--progress", command)
        self.assertEqual(details[-1][1], 50)
        self.assertTrue(all("example.invalid" not in stage and "u:p" not in stage for stage, _ in details))

    @unittest.skipUnless(os.name == "nt", "Windows process-tree cancellation")
    def test_cancel_with_inherited_stderr(self):
        # Launch a real child inheriting stderr and keep both processes alive
        # until the progress callback requests cancellation.
        program = """
import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"],
                         stderr=sys.stderr, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
print("Receiving objects: 50% (1/2)", file=sys.stderr, flush=True)
child.wait()
"""
        cancel = threading.Event()
        start = time.monotonic()
        with patch.object(git_install, "_command", return_value=[sys.executable, "-c", program]), \
                patch.object(subprocess, "Popen", wraps=subprocess.Popen) as spawn:
            with self.assertRaises(git_install.GitInstallCancelled):
                git_install._run_git("git", self.root, ["fetch"], os.environ.copy(), self.root,
                                     cancel, start + 10, None, lambda *_: cancel.set())
        self.assertLess(time.monotonic() - start, 10)
        for call in spawn.call_args_list:
            self.assertEqual(call.kwargs["creationflags"], subprocess.CREATE_NO_WINDOW)

    def test_progress_is_not_added_to_non_streaming_commands(self):
        class Process:
            returncode = 0
            pid = 123
            stdout = None
            stderr = None
            def communicate(self, timeout=None):
                return b"abc\n", b""
            def poll(self):
                return self.returncode
        process = Process()
        with patch.object(subprocess, "Popen", return_value=process) as spawn:
            self.assertEqual(
                git_install._run_git("git", self.root, ["rev-parse", "HEAD"], {}, self.root,
                                     None, time.monotonic() + 5, lambda _stage: None), "abc"
            )
        self.assertNotIn("--progress", spawn.call_args.args[0])


class GitSourceParserTests(unittest.TestCase):
    def test_fragment_and_tree_forms(self):
        cases = {
            "https://host/org/repo.git#main:assets/pets":
                ("https://host/org/repo.git", "main", "assets/pets"),
            "https://host/org/repo/tree/release/assets":
                ("https://host/org/repo.git", "release", "assets"),
            "https://host/org/repo/-/tree/release/assets":
                ("https://host/org/repo.git", "release", "assets"),
            "ssh://git@host/org/repo.git#:plugins/demo":
                ("ssh://git@host/org/repo.git", "", "plugins/demo"),
            "git@host:org/repo.git#v1":
                ("git@host:org/repo.git", "v1", ""),
        }
        for value, expected in cases.items():
            with self.subTest(value=value):
                result = git_install.parse_git_source(value)
                self.assertEqual((result.url, result.ref, result.subdir), expected)

    def test_invalid_network_and_injection_forms(self):
        values = (
            "", "-https://host/repo.git", "http://host/repo.git",
            "file:///tmp/repo", "ext::sh -c evil", "fd::3",
            "C:\\repo", "https://host/repo.git#-main",
            "https://host/repo.git#main:../secret",
            "https://host/repo.git#main:a\\b",
            "https://host/repo.git#main:CON",
            "https://host/repo.git#main:a:.git",
            "https://host/repo.git#:",
            "https://host/repo.git#main%3Aevil",
            "git@host:../repo.git", "https://host/repo.git\n",
        )
        for value in values:
            with self.subTest(value=value), self.assertRaises(ValueError):
                git_install.parse_git_source(value)

    def test_credentials_are_redacted(self):
        source = git_install.parse_git_source("https://user:token@host/org/repo.git#main")
        self.assertEqual(source.sanitized_url, "https://***@host/org/repo.git")
        self.assertNotIn("token", source.sanitized_url)


class GitFetchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="umeko-git-test-")
        self.base = Path(self.temp.name)
        self.source = self.base / "source.git"
        self.work = self.base / "work"
        _git("init", "--bare", str(self.source))
        _git("init", str(self.work))
        for key, value in (("user.email", "tests@example.invalid"), ("user.name", "Umeko tests")):
            _git("-C", str(self.work), "config", key, value)
        (self.work / "nested").mkdir()
        (self.work / "nested" / "payload.txt").write_text("safe", encoding="utf-8")
        _git("-C", str(self.work), "add", ".")
        _git("-C", str(self.work), "commit", "-qm", "fixture")
        _git("-C", str(self.work), "branch", "-M", "main")
        _git("-C", str(self.work), "remote", "add", "origin", str(self.source))
        _git("-C", str(self.work), "push", "-q", "origin", "main")
        _git("-C", str(self.work), "tag", "v1.0.0")
        _git("-C", str(self.work), "push", "-q", "origin", "v1.0.0")
        self.commit = _git("-C", str(self.work), "rev-parse", "HEAD").strip()
        self.ssh_shim = self.base / "git-ssh-shim.py"
        self.ssh_shim.write_text(
            "import os, sys, time\n"
            "delay = os.environ.get('UMEKO_TEST_SSH_DELAY')\n"
            "pid_marker = os.environ.get('UMEKO_TEST_SSH_PID_MARKER')\n"
            "if pid_marker: open(pid_marker, 'w', encoding='ascii').write(str(os.getpid()))\n"
            "if delay: time.sleep(float(delay))\n"
            "path = os.environ['UMEKO_TEST_GIT_SOURCE']\n"
            "os.execvp('git', ['git', 'upload-pack', path])\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self.temp.cleanup()

    def _local_transport(self, delay="", pid_marker=None):
        real_environment = git_install._environment

        def test_environment(url, global_config, template_dir):
            environment = real_environment(url, global_config, template_dir)
            environment["GIT_SSH_COMMAND"] = f'"{Path(sys.executable).as_posix()}" "{self.ssh_shim.as_posix()}"'
            environment["GIT_SSH_VARIANT"] = "ssh"
            environment["UMEKO_TEST_GIT_SOURCE"] = str(self.source)
            if delay:
                environment["UMEKO_TEST_SSH_DELAY"] = str(delay)
            if pid_marker:
                environment["UMEKO_TEST_SSH_PID_MARKER"] = str(pid_marker)
            return environment

        return patch.object(git_install, "_environment", side_effect=test_environment)

    def test_coworker_in_tagged_subdirectory(self):
        from app.cowork_sharing import _from_git

        source = ROOT / "examples/coworkers/weekly.coworker.json"
        (self.work / "nested" / source.name).write_bytes(source.read_bytes())
        _git("-C", str(self.work), "add", "nested")
        _git("-C", str(self.work), "commit", "-qm", "community template")
        _git("-C", str(self.work), "tag", "weekly-v1")
        _git("-C", str(self.work), "push", "-q", "origin", "weekly-v1")
        commit = _git("-C", str(self.work), "rev-parse", "HEAD").strip()
        url = "ssh://git@umeko-test/source.git"
        with self._local_transport():
            package, origin = _from_git(url + "#weekly-v1:nested", threading.Event())
            self.assertEqual(package["role"]["name"], "周报助手")
            self.assertIn(commit[:12], origin)
            with self.assertRaisesRegex(ValueError, "No Coworker file"):
                _from_git(url + "#main:nested", threading.Event())

    def test_skin_fetch_reports_real_git_percentages(self):
        (self.work / "catalog.json").write_text("{}", encoding="utf-8")
        _git("-C", str(self.work), "add", "catalog.json")
        _git("-C", str(self.work), "commit", "-qm", "skin catalog")
        _git("clone", "--bare", str(self.work), str(self.base / "skins.git"))
        self.source = self.base / "skins.git"
        target = self.base / "catalog.json"
        samples = []
        source = git_install.GitSource("ssh://git@umeko-test/source.git", "main", "")
        with self._local_transport():
            _, fetched = git_install.fetch_skin_repo_files(
                source, {"catalog.json": (target, 1024)},
                progress_detail=lambda text, percent: samples.append((text, percent)),
            )
        self.assertIn("catalog.json", fetched)
        self.assertEqual(target.read_text(), "{}")
        self.assertTrue(any(0 <= percent <= 100 for _, percent in samples), samples)

    def _clone(self, ref, subdir="", cancel=None, parent=None, delay="", pid_marker=None, timeout=20):
        source = git_install.GitSource("ssh://git@umeko-test/source.git", ref, subdir)
        with self._local_transport(delay, pid_marker):
            return git_install.clone_git_source(source, timeout=timeout, cancel=cancel, parent=parent)

    def test_shallow_branch_tag_sha_and_subdirectory(self):
        _git("-C", str(self.source), "symbolic-ref", "HEAD", "refs/heads/main")
        for ref in ("", "main", "v1.0.0", self.commit):
            staging, target, resolved, _ = self._clone(ref, "nested")
            try:
                self.assertEqual(resolved, self.commit)
                self.assertEqual(Path(target).name, "nested")
                self.assertEqual(Path(target, "payload.txt").read_text(encoding="utf-8"), "safe")
                self.assertFalse((Path(staging) / "repo" / ".git").exists())
            finally:
                git_install.cleanup(staging)

    def test_cancel_cleans_staging(self):
        cancelled = threading.Event()
        cancelled.set()
        with self.assertRaises(git_install.GitInstallCancelled):
            self._clone("main", cancel=cancelled)

    def test_in_flight_cancel_kills_transport_and_cleans_staging(self):
        cancelled = threading.Event()
        parent = self.base / "staging"
        pid_marker = self.base / "transport.pid"
        result = []

        def run():
            try:
                self._clone("main", cancel=cancelled, parent=parent, delay=30, pid_marker=pid_marker)
            except BaseException as error:
                result.append(error)

        worker = threading.Thread(target=run)
        worker.start()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not pid_marker.exists():
            time.sleep(0.05)
        self.assertTrue(pid_marker.exists(), "测试 SSH transport 未启动")
        transport_pid = int(pid_marker.read_text(encoding="ascii"))
        cancelled.set()
        worker.join(10)
        self.assertFalse(worker.is_alive(), "取消后 Git worker 仍在运行")
        self.assertTrue(result and isinstance(result[0], git_install.GitInstallCancelled))
        self.assertFalse(list(parent.glob(".umeko-git-*")), "取消后临时目录未清理")
        if os.name == "nt":
            import ctypes
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.OpenProcess.restype = ctypes.c_void_p
            handle = kernel.OpenProcess(0x100000, False, transport_pid)
            if handle:
                try:
                    self.assertEqual(kernel.WaitForSingleObject(ctypes.c_void_p(handle), 1500), 0)
                finally:
                    kernel.CloseHandle(ctypes.c_void_p(handle))
            else:
                self.assertEqual(ctypes.get_last_error(), 87)
            return
        for _ in range(30):
            try:
                os.kill(transport_pid, 0)
            except OSError:
                break
            time.sleep(0.05)
        else:
            self.fail("取消后测试 SSH transport 仍在运行")

    def test_timeout_and_file_limit_clean_staging(self):
        parent = self.base / "staging"
        with self.assertRaises(git_install.GitInstallTimeout):
            self._clone("main", parent=parent, delay=20, timeout=1)
        with patch.object(git_install, "MAX_WORKTREE_FILES", 0):
            with self.assertRaisesRegex(git_install.GitInstallError, "2048"):
                self._clone("main", parent=parent)
        self.assertFalse(list(parent.iterdir()))

    def test_oversize_worktree_is_rejected_and_cleaned(self):
        parent = self.base / "staging"
        with patch.object(git_install, "MAX_WORKTREE_BYTES", 3):
            with self.assertRaisesRegex(git_install.GitInstallError, "128 MiB|超过"):
                self._clone("main", parent=parent)
        self.assertFalse(list(parent.glob(".umeko-git-*")))

    def test_symlink_index_is_rejected_before_checkout(self):
        link_blob = _git("-C", str(self.work), "hash-object", "-w", "--stdin", input=b"nested/payload.txt\n").strip()
        _git("-C", str(self.work), "update-index", "--add", "--cacheinfo",
                        f"120000,{link_blob},linked.txt")
        _git("-C", str(self.work), "commit", "-qm", "symlink")
        _git("-C", str(self.work), "push", "-q", "origin", "main")
        with self.assertRaisesRegex(git_install.GitInstallError, "符号链接"):
            self._clone("main")

    def test_post_checkout_hook_never_executes(self):
        marker = self.base / "hook-ran"
        marker_for_shell = marker.as_posix()
        if sys.platform == "win32" and len(marker_for_shell) >= 2 and marker_for_shell[1] == ":":
            marker_for_shell = "/" + marker_for_shell[0].lower() + marker_for_shell[2:]
        real_run = git_install._run_git

        def install_malicious_hook(git, hooks, args, environment, cwd, cancel, timeout, progress, progress_detail=None):
            output = real_run(git, hooks, args, environment, cwd, cancel, timeout, progress)
            if args and args[0] == "fetch":
                hook = Path(cwd) / ".git" / "hooks" / "post-checkout"
                hook.parent.mkdir(parents=True, exist_ok=True)
                hook.write_text(f"#!/bin/sh\nprintf x > '{marker_for_shell}'\n", encoding="utf-8", newline="\n")
                try:
                    hook.chmod(0o700)
                except OSError:
                    pass
            return output

        with patch.object(git_install, "_run_git", side_effect=install_malicious_hook):
            staging, *_ = self._clone("main")
        try:
            self.assertFalse(marker.exists(), "仓库中的 post-checkout hook 被执行")
        finally:
            git_install.cleanup(staging)

    def test_every_command_has_hardened_config(self):
        command = git_install._command("git", Path("hooks"), ["fetch", "--", "https://host/repo", "main"])
        joined = " ".join(command)
        for text in ("core.hooksPath=hooks", "core.fsmonitor=false", "core.symlinks=false",
                     "protocol.file.allow=never", "protocol.ext.allow=never",
                     "submodule.recurse=false", "filter.lfs.smudge=", "filter.lfs.process="):
            self.assertIn(text, joined)


if __name__ == "__main__":
    unittest.main()
