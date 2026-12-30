"""Offline npm fixtures for the in-app kernel update transaction."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.pi_runtime import PACKAGE, RELEASE_NAME, install_kernel_update

RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
TOOLS = f"{PACKAGE}/dist/core/tools"
OLD = 'const commandFromStdin = shellConfig.commandTransport === "stdin";'
NEW = 'const transport = shellConfig.commandTransport ?? "argv";'


class KernelUpdateTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.runtime = root / "runtime"
        self.runtime.mkdir()
        for source in RUNTIME.iterdir():
            if source.is_file() and source.suffix in (".mjs", ".json", ".ps1") and source.name != "package-lock.json":
                shutil.copyfile(source, self.runtime / source.name)
        for name in ("skills", "umeko-docs"):
            shutil.copytree(RUNTIME / name, self.runtime / name)
        self.factory = self.runtime / "releases" / RELEASE_NAME
        self.assets = ("bin/rg", "bin/fd", "bin/windows-sandbox/umeko-sandbox.exe", "remote-exec-assets/server")
        for name in self.assets:
            path = self.factory / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())
            path.chmod(0o755)
        self.kernels = root / "kernels"
        self.previous = self.kernels / "coding-1.5.2"
        self.previous.mkdir(parents=True)
        self.pointer = self.kernels / "active.json"
        self.pointer.write_text('{"version":"1.5.2"}')
        self.transport = NEW
        self.missing = None
        self.enterContext(patch("app.pi_runtime.npm_command", return_value=["npm"]))
        self.runner = self.enterContext(patch("app.windows_job.run_managed", side_effect=self.run_command))

    def run_command(self, args, **kwargs):
        if args[-1] == "--self-test":
            self.assertTrue(Path(args[-2]).is_file())
            self.assertNotIn("NODE_PATH", kwargs["env"])
            return subprocess.CompletedProcess(args, 0, '{"ok":true}', "")
        self.assertIn("--ignore-scripts", args)
        stage = Path(args[args.index("--prefix") + 1])
        manifest = json.loads((stage / "package.json").read_text())
        self.assertNotIn("devDependencies", manifest)
        deps = manifest["dependencies"]
        bundled = json.loads((RUNTIME / "package.json").read_text())["dependencies"]
        for name, version in bundled.items():
            if name != PACKAGE:
                self.assertEqual(deps[name], version)
        for peer in ("pi-agent-core", "pi-ai", "pi-tui"):
            self.assertEqual(deps["@earendil-works/" + peer], deps[PACKAGE])
        modules = stage / "node_modules"
        for name, version in deps.items():
            if name == self.missing:
                continue
            package = modules / name
            package.mkdir(parents=True)
            (package / "package.json").write_text(json.dumps({"version": version}))
        for relative in (
            f"{TOOLS}/bash.js", f"{TOOLS}/powershell.js", f"{PACKAGE}/dist/extensions/mcp/index.js",
            "@earendil-works/pi-mcp/dist/output-limit.js",
            "@earendil-works/pi-ai/dist/providers/all.js", "@earendil-works/pi-ai/dist/models.generated.js",
            "@earendil-works/pi-ai/dist/utils/retry.js", "@gotgenes/pi-subagents/src/lifecycle/subagent.ts",
            "@gotgenes/pi-subagents/src/session/builtin-extensions.ts",
            "@gotgenes/pi-subagents/src/config/agent-types.ts",
        ):
            path = modules / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(RUNTIME / "node_modules" / relative, path)
        bash = modules / TOOLS / "bash.js"
        text = bash.read_text(encoding="utf-8")
        if self.transport != OLD:
            text = text.replace(OLD, self.transport + '\n            const commandFromStdin = transport === "stdin";')
            text = text.replace("fullOutput.truncated && snapshot.fullOutputPath",
                                'fullOutput.truncated && snapshot.fullOutputFile?.kind === "saved"')
            text = text.replace("full_output_path: snapshot.fullOutputPath", "full_output_path: snapshot.fullOutputFile.path")
            bash.write_text(text, encoding="utf-8")
        return subprocess.CompletedProcess(args, 0)

    def update(self, version="1.8.0"):
        return install_kernel_update(self.runtime, self.kernels, version, {})

    def assert_unchanged(self):
        self.assertEqual(self.pointer.read_text(), '{"version":"1.5.2"}')
        self.assertEqual(set(self.kernels.iterdir()), {self.previous, self.pointer})
        self.assertFalse(list(self.previous.iterdir()))

    def test_both_layouts_keep_host_encoding_extensions_and_bundled_assets(self):
        for version, transport in (("1.5.2", OLD), ("1.8.0", NEW)):
            with self.subTest(version=version):
                self.transport = transport
                release = self.update(version)
                self.assertNotEqual(release, self.previous)
                self.assertEqual(json.loads(self.pointer.read_text()), {"version": version, "directory": release.name})
                for name in self.assets:
                    self.assertEqual((release / name).read_bytes(), name.encode())
                    self.assertEqual((release / name).stat().st_mode, (self.factory / name).stat().st_mode)
                modules = release / "node_modules"
                self.assertIn("Intl.Segmenter",
                              (modules / "@earendil-works/pi-mcp/dist/output-limit.js").read_text(encoding="utf-8"))
                bash = (modules / TOOLS / "bash.js").read_text(encoding="utf-8")
                self.assertLess(bash.index("umeko:bash-job"), bash.index("GBK output requires"))
                self.assertLess(bash.index("GBK output requires"), bash.index(self.transport))
                self.assertIn("outputPreview.fullOutputPath", bash)
                self.assertIn("umeko:desktop-subagent-admission",
                              (modules / "@gotgenes/pi-subagents/src/lifecycle/subagent.ts").read_text(encoding="utf-8"))
        self.assertEqual(self.runner.call_count, 4)
        self.assertFalse(list(self.kernels.glob("staging-*")))

    def test_unknown_and_ambiguous_transport_abort_before_activation(self):
        for transport in ("const transport = other();", NEW + OLD, NEW + NEW):
            self.transport = transport
            with self.assertRaisesRegex(RuntimeError, "Pi Bash"):
                self.update()
            self.assert_unchanged()

    def test_missing_lazy_dependency_is_fatal(self):
        self.missing = "@alexlikevibe/pi-bg"
        with self.assertRaisesRegex(RuntimeError, self.missing):
            self.update()
        self.assert_unchanged()

    def test_optional_remote_assets_absent_in_factory(self):
        shutil.rmtree(self.factory / "remote-exec-assets")
        release = self.update()
        self.assertTrue((release / "bin/rg").is_file())
        self.assertFalse((release / "remote-exec-assets").exists())

    def test_optional_platform_directories(self):
        shutil.rmtree(self.factory / "bin/windows-sandbox")
        release = self.update()
        self.assertTrue((release / "bin/rg").is_file())
        self.assertFalse((release / "bin/windows-sandbox").exists())
        shutil.rmtree(self.factory / "bin")
        release = self.update()
        self.assertFalse((release / "bin").exists())
        self.assertTrue((release / "remote-exec-assets/server").is_file())

    def test_locked_files_do_not_turn_a_committed_update_into_failure(self):
        def run_with_open_files(args, **kwargs):
            if args[-1] == "--self-test":
                self.enterContext((Path(args[-2]).parent / "manifest.json").open("rb"))
            else:
                stage = Path(args[args.index("--prefix") + 1])
                self.enterContext((stage.parent / "busy").open("wb"))
            return self.run_command(args, **kwargs)
        self.runner.side_effect = run_with_open_files
        release = self.update()
        self.assertEqual(json.loads(self.pointer.read_text())["directory"], release.name)
        self.assertTrue((release / "manifest.json").is_file())
        self.assertTrue(self.previous.is_dir())

    def test_open_pointer_is_replaced_atomically_or_kept_on_windows(self):
        with self.pointer.open() as old:
            if os.name == "nt":
                with self.assertRaises(PermissionError):
                    self.update()
                self.assert_unchanged()
            else:
                release = self.update()
                self.assertEqual(json.loads(self.pointer.read_text())["directory"], release.name)
            self.assertEqual(old.read(), '{"version":"1.5.2"}')

    def test_npm_timeout_and_bridge_rejection_leave_no_partial_release(self):
        self.runner.side_effect = subprocess.TimeoutExpired("npm", 180)
        with self.assertRaises(subprocess.TimeoutExpired):
            self.update()
        self.assert_unchanged()
        self.runner.side_effect = lambda args, **kw: (
            subprocess.CompletedProcess(args, 1, "", "incompatible") if args[-1] == "--self-test"
            else self.run_command(args, **kw))
        with self.assertRaisesRegex(RuntimeError, "incompatible"):
            self.update()
        self.assert_unchanged()

    def test_pointer_failure_removes_only_new_release(self):
        with patch.object(Path, "replace", side_effect=PermissionError), self.assertRaises(PermissionError):
            self.update()
        self.assert_unchanged()
