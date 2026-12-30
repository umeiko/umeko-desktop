"""Real Windows filesystem regressions for runtime preparation."""
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.filesystem_paths import filesystem_path, ordinary_path
from app.pi_runtime import (
    PACKAGE, patch_bash_job, patch_command_sessions, patch_powershell_formatted_output,
    patch_powershell_output_encoding, patch_shell_environment, project_runtime, verify_runtime,
)


class RuntimeReaderTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows PowerShell")
    def test_powershell_reads_native_pipeline_with_explicit_gbk(self):
        root = Path(__file__).resolve().parents[1]
        tools = Path("node_modules") / PACKAGE / "dist/core/tools"
        with tempfile.TemporaryDirectory() as temporary:
            release = Path(temporary)
            (release / tools).mkdir(parents=True)
            for name in ("bash.js", "powershell.js"):
                shutil.copyfile(root / "runtime" / tools / name, release / tools / name)
            bridge = root / "runtime/bridge.mjs"
            patch_bash_job(release)
            patch_shell_environment(release, bridge)
            patch_command_sessions(release, bridge)
            patch_powershell_output_encoding(release)
            tool = release / tools / "powershell.js"
            schema = release / tools / "bash.js"
            updated_schema = schema.read_text(encoding="utf-8")
            unmarked = re.sub(r"/\* umeko-powershell-output-encoding [0-9a-f]{64} \*/", "", updated_schema)
            self.assertNotEqual(unmarked, updated_schema)
            schema.write_text(unmarked, encoding="utf-8")
            patch_powershell_output_encoding(release)
            self.assertEqual(schema.read_text(encoding="utf-8"), updated_schema)
            old_schema = re.sub(r"(umeko-powershell-output-encoding )[0-9a-f]{64} \*/\"[^\"]*\"",
                                lambda match: match[1] + "0" * 64 + ' */"旧说明"', updated_schema)
            self.assertNotEqual(old_schema, updated_schema)
            schema.write_text(old_schema, encoding="utf-8")
            patched = tool.read_text(encoding="utf-8")
            patch_powershell_output_encoding(release)
            self.assertEqual(tool.read_text(encoding="utf-8"), patched)
            self.assertEqual(schema.read_text(encoding="utf-8"), updated_schema)
            self.assertIn('options.outputEncoding === "gbk" ? GBK_OUTPUT_PREFIX : UTF8_OUTPUT_PREFIX', patched)
            old = re.sub(r"^// umeko-powershell-gbk [0-9a-f]{64}$",
                         "// umeko-powershell-gbk " + "0" * 64, patched, flags=re.M)
            old = old.replace("GetEncoding(936)", "GetEncoding(54936)")
            tool.write_text(old, encoding="utf-8")
            patch_powershell_output_encoding(release)
            self.assertEqual(tool.read_text(encoding="utf-8"), patched)
            leaf = "中文-𠀀-😀.txt"
            (release / leaf).touch()
            shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            writer = release / "native.py"
            writer.write_text("import sys\nsys.stdout.buffer.write(bytes.fromhex(sys.argv[1]))\n", encoding="ascii")
            binary = str(Path(sys.executable).resolve()).replace("'", "''")
            for prefix, code_page, data, encoding in (
                ("GBK_OUTPUT_PREFIX", "936", "d6d0cec4", "gbk"),
                ("UTF8_OUTPUT_PREFIX", "65001", "e4b8ade69687", "utf-8"),
            ):
                declaration = re.search(rf"^const {prefix} = (.+);$", patched, re.M)
                command = ast.literal_eval(declaration[1]) + (
                    f"[Console]::OutputEncoding.CodePage; & '{binary}' native.py {data} "
                    "| Select-String '中文' | ForEach-Object Line"
                )
                result = subprocess.run(
                    [str(shell), "-NoProfile", "-NonInteractive", "-Command", command],
                    cwd=release, stdin=subprocess.DEVNULL, capture_output=True, timeout=20,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.decode(encoding).splitlines(), [code_page, "中文"])
                filename = subprocess.run(
                    [str(shell), "-NoProfile", "-NonInteractive", "-Command",
                     ast.literal_eval(declaration[1]) + "Get-ChildItem -Name -Filter '*.txt'"],
                    cwd=release, stdin=subprocess.DEVNULL, capture_output=True, timeout=20,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                self.assertEqual(filename.returncode, 0, filename.stderr)
                self.assertEqual(filename.stdout.decode(encoding).strip(), leaf if encoding == "utf-8" else
                                 "中文-??-??.txt")

    @unittest.skipUnless(os.name == "nt", "Windows PowerShell 5.1")
    def test_windows_powershell_flushes_formatted_output(self):
        root = Path(__file__).resolve().parents[1]
        relative = Path("node_modules") / PACKAGE / "dist/core/tools/powershell.js"
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        with tempfile.TemporaryDirectory() as temporary:
            release = Path(temporary)
            tool = release / relative
            tool.parent.mkdir(parents=True)
            shutil.copyfile(root / "runtime" / relative, tool)
            patch_powershell_formatted_output(release)
            patched = tool.read_text(encoding="utf-8")
            patch_powershell_formatted_output(release)
            self.assertEqual(tool.read_text(encoding="utf-8"), patched)
            prefix = ast.literal_eval(re.search(r"^const UTF8_OUTPUT_PREFIX = (.+);$", patched, re.M)[1])
            suffix = ast.literal_eval(re.search(r"^const WINDOWS_POWERSHELL_EXIT_SUFFIX = (.+);$", patched, re.M)[1])
            old_patch = re.sub(r"^// umeko-powershell-exit [0-9a-f]{64}$",
                               "// umeko-powershell-exit " + "0" * 64, patched, flags=re.M)
            old_patch = re.sub(r"^const WINDOWS_POWERSHELL_EXIT_SUFFIX = .+;$",
                               "const WINDOWS_POWERSHELL_EXIT_SUFFIX = 'exit 0';", old_patch, flags=re.M)
            tool.write_text(old_patch, encoding="utf-8")
            patch_powershell_formatted_output(release)
            self.assertEqual(tool.read_text(encoding="utf-8"), patched)
            workspace = release / "中文 目录"
            workspace.mkdir()
            workspace = workspace.resolve()

            def run(command):
                return subprocess.run(
                    [str(shell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                     "-Command", prefix + command + suffix],
                    cwd=workspace, stdin=subprocess.DEVNULL, capture_output=True, timeout=20,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )

            location = run("Get-Location")
            self.assertEqual(location.returncode, 0, location.stderr)
            self.assertIn(str(workspace), location.stdout.decode("utf-8"))
            self.assertEqual(run("cmd.exe /d /c exit 9").returncode, 1)
            native_stderr = run("cmd.exe /d /c 'echo stderr 1>&2' 2>&1 | Select-Object -Last 1")
            self.assertEqual(native_stderr.returncode, 0, native_stderr.stderr)
            commands = run(
                "Get-Command Get-Location,MissingFixtureCommand -ErrorAction SilentlyContinue | Select-Object Name"
            )
            self.assertEqual(commands.returncode, 1)
            self.assertIn(b"Get-Location", commands.stdout)
            self.assertEqual(commands.stderr, b"")
            (workspace / "中文文件.txt").touch()
            paths = run(
                "Get-ChildItem -LiteralPath '中文文件.txt','不存在.txt' -ErrorAction Continue | Select-Object Name"
            )
            self.assertEqual(paths.returncode, 1)
            self.assertIn("中文文件.txt", paths.stdout.decode("utf-8"))
            self.assertIn("不存在.txt", paths.stderr.decode("utf-8"))

    @unittest.skipUnless(os.name == "nt", "Windows PowerShell")
    def test_cached_powershell_file_prefix_changes_when_source_changes(self):
        from app.pi_runtime import _bridge_source_entries, patch_powershell_text_files

        relative = Path("node_modules") / PACKAGE / "dist/core/tools/powershell.js"
        runtime = Path(__file__).resolve().parents[1] / "runtime"
        with tempfile.TemporaryDirectory() as temporary:
            release = Path(temporary)
            tool = release / relative
            tool.parent.mkdir(parents=True)
            shutil.copyfile(runtime / relative, tool)
            prefix = release / "powershell-text-files.ps1"
            prefix.write_text("Write-Output 'old-prefix'\n", encoding="utf-8")
            patch_powershell_text_files(release, release / "bridge.mjs")
            old = tool.read_text(encoding="utf-8")
            self.assertIn(prefix.name, [entry[0] for entry in _bridge_source_entries(release)])
            self.assertIn("old-prefix", old)
            prefix.write_text("Write-Output 'new-prefix'\n", encoding="utf-8")
            patch_powershell_text_files(release, release / "bridge.mjs")
            new = tool.read_text(encoding="utf-8")
            self.assertIn("new-prefix", new)
            self.assertNotIn("old-prefix", new)
            self.assertNotEqual(old, new)
            self.assertEqual(new.count("command = TEXT_FILE_PREFIX + command"), 1)
            patch_powershell_text_files(release, release / "bridge.mjs")
            self.assertEqual(tool.read_text(encoding="utf-8"), new)

    @unittest.skipUnless(os.name == "nt", "Windows PowerShell")
    def test_cached_powershell_script_transport_updates_old_hook(self):
        from app.pi_runtime import (
            patch_bash_job, patch_command_sessions, patch_powershell_output_encoding,
            patch_powershell_script_transport, patch_shell_environment,
        )

        runtime = Path(__file__).resolve().parents[1] / "runtime"
        tools = Path("node_modules") / PACKAGE / "dist/core/tools"
        with tempfile.TemporaryDirectory() as temporary:
            release = Path(temporary)
            (release / tools).mkdir(parents=True)
            for name in ("powershell.js", "bash.js"):
                shutil.copyfile(runtime / tools / name, release / tools / name)
            patch_bash_job(release)
            patch_shell_environment(release, runtime / "bridge.mjs")
            patch_command_sessions(release, runtime / "bridge.mjs")
            patch_powershell_output_encoding(release)
            patch_powershell_script_transport(release)
            expected = {}
            for name, blocks in (("powershell.js", 2), ("bash.js", 3)):
                tool = release / tools / name
                updated = tool.read_text(encoding="utf-8")
                expected[tool] = updated
                old, count = re.subn(
                    r"(/\* umeko-powershell-script-\d+ )[0-9a-f]{64}( \*/).*?(?=/\* umeko-powershell-script-\d+ end \*/)",
                    lambda match: match[1] + "0" * 64 + match[2] + "/* old cached adapter */",
                    updated, flags=re.S,
                )
                self.assertEqual(count, blocks, name)
                tool.write_text(old, encoding="utf-8")
            patch_powershell_script_transport(release)
            for tool, updated in expected.items():
                self.assertEqual(tool.read_text(encoding="utf-8"), updated)

    def test_prepared_runtime_is_not_rewritten_by_concurrent_test_lanes(self):
        with tempfile.TemporaryDirectory() as temporary:
            release=Path(temporary)/'release'
            retry=release/'node_modules/@earendil-works/pi-ai/dist/utils/retry.js'
            retry.parent.mkdir(parents=True)
            retry.write_text('const errorMessage = message.errorMessage;',encoding='utf-8')
            (release/'manifest.json').write_text(json.dumps({'package':PACKAGE,'projection':2}),encoding='utf-8')
            bridge=Path(__file__).resolve().parents[1]/'runtime/bridge.mjs'
            for relative in (
                'node_modules/@earendil-works/pi-coding-agent/dist/extensions/mcp/index.js',
                'node_modules/@earendil-works/pi-mcp/dist/output-limit.js',
                'node_modules/@gotgenes/pi-subagents/src/session/builtin-extensions.ts',
                'node_modules/@gotgenes/pi-subagents/src/config/agent-types.ts',
            ):
                adapter = release / relative
                adapter.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(bridge.parent / relative, adapter)
            success=subprocess.CompletedProcess([],0,'{"ok":true}','')
            with patch('app.pi_runtime.patch_subagent_admission'), patch('app.pi_runtime.node_executable',return_value='node'),patch('app.pi_runtime.node_environment',return_value={}),patch('app.windows_job.run_managed',return_value=success) as run:
                verify_runtime(release,bridge)
                for dependency in ('diff', 'iconv-lite', 'safer-buffer', 'jschardet'):
                    self.assertTrue((release / 'node_modules' / dependency / 'package.json').is_file(), dependency)
                before={str(p):p.stat().st_mtime_ns for p in release.rglob('*') if p.is_file()}
                with patch('app.pi_runtime.shutil.copy2',side_effect=AssertionError('Prepared adapters must remain immutable')):
                    verify_runtime(release,bridge)
                self.assertEqual(run.call_count,2)
                self.assertEqual(before,{str(p):p.stat().st_mtime_ns for p in release.rglob('*') if p.is_file()})

    def test_changed_adapter_is_only_published_after_the_copy_completes(self):
        from app.pi_runtime import copy_runtime_file
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);source=root/'source';target=root/'target'
            source.write_text('new helper',encoding='utf-8');target.write_text('old helper',encoding='utf-8')
            real_copy=shutil.copy2
            def copy(src,dst):
                self.assertEqual(target.read_text(encoding='utf-8'),'old helper')
                result=real_copy(src,dst)
                self.assertEqual(target.read_text(encoding='utf-8'),'old helper')
                return result
            with patch('app.pi_runtime.shutil.copy2',side_effect=copy):copy_runtime_file(source,target)
            self.assertEqual(target.read_text(encoding='utf-8'),'new helper')
            self.assertEqual(set(p.name for p in root.iterdir()),{'source','target'})


@unittest.skipUnless(os.name == "nt", "Windows extended-length paths")
class RuntimePathTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, filesystem_path(self.base))
        self.deep = self.base / ("segment_" * 14) / ("nested_" * 14) / ("level_" * 10)
        filesystem_path(self.deep).mkdir(parents=True)
        self.assertGreater(len(str(self.deep)), 260)

    def test_preparation_copies_deep_source_and_destination(self):
        source, target = self.deep / "source", self.deep / "release"
        modules = filesystem_path(source) / "node_modules"
        package = modules / PACKAGE
        package.mkdir(parents=True)
        (package / "package.json").write_text(json.dumps({"version":"1.5.2"}))
        ai = modules / "@earendil-works/pi-ai/dist"
        (ai / "providers").mkdir(parents=True)
        (ai / "providers/all.js").write_text("original catalog")
        (ai / "models.generated.js").write_text("original models")
        payload = package / "nested/dependency/resource.txt"
        payload.parent.mkdir(parents=True)
        payload.write_text("original dependency data")
        project_runtime(source, target)
        self.assertEqual((filesystem_path(target) / "node_modules" / PACKAGE / "nested/dependency/resource.txt").read_text(), "original dependency data")
        self.assertEqual(json.loads((filesystem_path(target) / "manifest.json").read_text())["version"], "1.5.2")

    def test_verification_keeps_node_argv_ordinary(self):
        release, source = self.deep / "release", self.deep / "bridge"
        release_io, source_io = filesystem_path(release), filesystem_path(source)
        retry = release_io / "node_modules/@earendil-works/pi-ai/dist/utils/retry.js"
        retry.parent.mkdir(parents=True)
        retry.write_text("const errorMessage = message.errorMessage;")
        (release_io / "manifest.json").write_text(json.dumps({"package":PACKAGE, "projection":2}))
        source_io.mkdir(parents=True)
        for name in ("compaction-policy.mjs", "context-recovery.mjs", "async-compaction.mjs", "context-tokens.mjs", "session-archive-files.mjs", "session-archive-index.mjs", "tool-spill.mjs", "tool-failures.mjs", "session-archive.mjs", "session-fork.mjs", "tool-visibility.mjs", "bridge.mjs", "package-install.mjs", "update-engine.mjs", "pet-catalog.mjs", "provider-policy.mjs", "resources.mjs", "chatbox.mjs", "network-retry.mjs", "pi-commands.mjs", "umeko-control.mjs", "umeko-documents.mjs", "widget-messages.mjs", "tool-permissions.mjs", "background-jobs.mjs", "process-guard.mjs", "subagents.mjs", "batch.mjs", "subagent-admission.mjs", "subagent-sdk.mjs", "subagent-settings.mjs", "subagent-defaults.mjs", "input-queue.mjs", "recent-images.mjs", "auxiliary-vision.mjs", "rpc-ui.mjs", "umeko-operations.json", "webview-component.mjs", "webview-component.json"):
            (source_io / name).write_text("fixture")
        (source_io / "computer-use.mjs").write_text("fixture")
        (source_io / "code-intel.mjs").write_text("code navigation")
        (source_io / "visible-text.mjs").write_text("visible text")
        (source_io / "user-hooks.mjs").write_text("hook adapter")
        (source_io / "browser-use.mjs").write_text("fixture")
        (source_io / "session-capabilities.mjs").write_text("fixture")
        (source_io / "desktop-output.mjs").write_text("spool helper")
        (source_io / "skills.mjs").write_text("fixture")
        (source_io / "database-mcp.mjs").write_text("fixture")
        (source_io / "skills/database").mkdir(parents=True)
        (source_io / "skills/database/SKILL.md").write_text("fixture")
        (source_io / "coordinator-skills.mjs").write_text("fixture")
        (source_io / "generation.mjs").write_text("fixture")
        for name in ("cowork-tools.mjs", "cowork-local.mjs", "quick-ocr.mjs", "cowork-subagents.mjs", "study-pdf.mjs", "pi-web-network.mjs"):
            (source_io / name).write_text("fixture")
        (source_io / "http-retry-boundary.mjs").write_text("fixture")
        (source_io / "side-chat.mjs").write_text("fixture")
        (source_io / "session-files.mjs").write_text("session metadata reader")
        (source_io / "system-prompt.mjs").write_text("fixture")
        (source_io / "update-cleanup.mjs").write_text("fixture")
        (source_io / "apply-patch.mjs").write_text("fixture")
        (source_io / "editable-text.mjs").write_text("fixture")
        (source_io / "edit-tool.mjs").write_text("fixture")
        (source_io / "powershell-script.mjs").write_text("fixture")
        (source_io / "markdown-preview.mjs").write_text("fixture")
        (source_io / "umeko-docs").mkdir()
        (source_io / "umeko-docs/guide.md").write_text("deep docs")
        (source_io / "umeko-docs/hooks.md").write_text("hook guide")
        (source_io / "umeko-docs/hooks.schema.json").write_text("{}")
        with patch("app.pi_runtime.patch_subagent_admission"), patch("app.pi_runtime.node_executable", return_value="node.exe"), patch("app.pi_runtime.node_environment", return_value={}), patch("app.windows_job.run_managed", return_value=subprocess.CompletedProcess([], 0, '{"ok":true}', '')) as run:
            verify_runtime(filesystem_path(release), source / "bridge.mjs")
        self.assertEqual(run.call_args.args[0][1], str(release / "bridge.mjs"))
        self.assertEqual((release_io / "umeko-docs/guide.md").read_text(), "deep docs")
        self.assertEqual((release_io / "visible-text.mjs").read_text(), "visible text")
        self.assertEqual((release_io / "user-hooks.mjs").read_text(), "hook adapter")
        self.assertEqual((release_io / "umeko-docs/hooks.md").read_text(), "hook guide")
        self.assertEqual((release_io / "umeko-docs/hooks.schema.json").read_text(), "{}")
        self.assertEqual((release_io / "async-compaction.mjs").read_text(), "fixture")
        self.assertEqual((release_io / "tool-visibility.mjs").read_text(), "fixture")
        self.assertEqual((release_io / "computer-use.mjs").read_text(), "fixture")
        self.assertEqual((release_io / "code-intel.mjs").read_text(), "code navigation")
        self.assertEqual((release_io / "subagent-defaults.mjs").read_text(), "fixture")
        self.assertEqual((release_io / "browser-use.mjs").read_text(), "fixture")
        self.assertEqual((release_io / "session-capabilities.mjs").read_text(), "fixture")
        self.assertEqual((release_io / "session-files.mjs").read_text(), "session metadata reader")
        self.assertEqual((release_io / "desktop-output.mjs").read_text(), "spool helper")
        self.assertEqual((release_io / "coordinator-skills.mjs").read_text(), "fixture")
        self.assertEqual((release_io / "markdown-preview.mjs").read_text(), "fixture")
        self.assertEqual((release_io / "generation.mjs").read_text(), "fixture")
        for name in ("cowork-tools.mjs", "cowork-local.mjs", "quick-ocr.mjs", "cowork-subagents.mjs", "study-pdf.mjs", "pi-web-network.mjs"):
            self.assertEqual((release_io / name).read_text(), "fixture")
        self.assertEqual((release_io / "system-prompt.mjs").read_text(), "fixture")
        self.assertEqual((release_io / "update-cleanup.mjs").read_text(), "fixture")
        self.assertEqual(ordinary_path(filesystem_path(release)), release)


if __name__ == "__main__":
    unittest.main()
