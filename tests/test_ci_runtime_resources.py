import ast
import re
import runpy
import shutil
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SMOKE = runpy.run_path(str(ROOT / 'scripts/ci-smoke.py'))
collect_resources = SMOKE['runtime_bridge_resources']
verify_resources = SMOKE['verify_runtime_bridge_resources']
RELEASE_NAME = SMOKE['RELEASE_NAME']
VERIFY_RUNTIME = """
def verify_runtime(release, bridge_source):
    patch_files(release, bridge_source)
    shutil.copytree(bridge_source.parent / "docs", release / "docs")
    for name in ("tuple.mjs",):
        copy_runtime_file(bridge_source.parent / name, release / name)
    for source in sorted(bridge_source.parent.glob("remote-*")):
        if source.suffix in (".mjs", ".json"):
            copy_runtime_file(source, release / source.name)
    for source in (bridge_source.parent / "node_modules",
                   bridge_source.parent / "releases" / RELEASE_NAME / "node_modules"):
        shutil.copytree(source / "example", release / "node_modules/example")

def patch_files(release, bridge_source):
    copy_runtime_file(bridge_source.parent / "encoding.ps1", release / "encoding.ps1")
    copy_runtime_file(bridge_source.parent / "copied.mjs", release / "copied.mjs")
"""
MANIFEST = f'releases/{RELEASE_NAME}/node_modules/example/package.json'


class RuntimeResourcesTest(unittest.TestCase):
    def test_builds_bundle_runtime_modules(self):
        required = {path.name for path in collect_resources(ROOT)
                    if path.parent == Path('.') and path.suffix == '.mjs'}
        self.assertIn('subagent-defaults.mjs', required)

        spec = (ROOT / 'scripts/umeko-windows.spec').read_text(encoding='utf-8')
        declarations = {
            node.targets[0].id: ast.literal_eval(node.value)
            for node in ast.parse(spec).body if isinstance(node, ast.Assign)
            and getattr(node.targets[0], 'id', None) in ('runtime_files', 'data_files')
        }
        windows = set(declarations['runtime_files'])
        for pattern, destination in declarations['data_files']:
            if destination == 'runtime':
                windows.update(path.name for path in ROOT.glob(pattern))
        self.assertFalse(required - windows, sorted(required - windows))

        # PowerShell invokes the spec before copying additional resources.
        ps = (ROOT / 'build.ps1').read_text(encoding='utf-8')
        self.assertRegex(ps, r'(?m)^\s*& .* -m PyInstaller .* scripts/umeko-windows\.spec$')
        self.assertIn("Copy-Item -LiteralPath 'runtime/subagent-defaults.mjs'", ps)

        shell = (ROOT / 'build.sh').read_text(encoding='utf-8')
        unix = set(re.findall(r"--add-data 'runtime/([^/']+\.mjs):runtime'", shell))
        if ".glob('remote-*.mjs')" in shell:
            unix.update(path.name for path in (ROOT / 'runtime').glob('remote-*.mjs'))
        self.assertFalse(required - unix, sorted(required - unix))

    def test_collects_actual_runtime_resources(self):
        expected = {
            'auxiliary-vision.mjs', 'command-output.mjs', 'generation.mjs',
            'context-tokens.mjs', 'session-archive-files.mjs', 'session-archive-index.mjs',
            'tool-spill.mjs', 'tool-failures.mjs', 'session-archive.mjs', 'session-fork.mjs',
            'http-retry-boundary.mjs', 'mcp-connection-pool.mjs', 'recent-images.mjs',
            'side-chat.mjs', 'system-prompt.mjs', 'windows-sandbox-mcp.mjs',
            'read-text.mjs', 'code-intel.mjs', 'subagent-sdk.mjs', 'batch.mjs', 'skills', 'shell-snapshot.mjs', 'session-scratch.mjs', 'command-process.mjs',
            'umeko-docs', 'umeko-operations.json', 'user-hooks.mjs', 'webview-component.json',
            'visible-text.mjs',
            'remote-exec-assets.json', 'package.json',
            *(f'releases/{RELEASE_NAME}/node_modules/{name}/package.json' for name in ('parse5', 'entities')),
            *(path.name for path in (ROOT / 'runtime').glob('remote-*.mjs')),
        }
        actual = {path.as_posix() for path in collect_resources(ROOT)}
        self.assertFalse(expected - actual, sorted(expected - actual))

    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.source = Path(directory) / 'source'
        self.runtime = self.source / 'runtime'
        self.verifier = self.source / 'app/pi_runtime.py'
        self.verifier.parent.mkdir(parents=True)
        self.verifier.write_text(VERIFY_RUNTIME, encoding='utf-8')
        for name, content in {
            'bridge.mjs': ('import "./modules/first.mjs";\n'
                           'new URL("./dependency.mjs", import.meta.url);'),
            'package.json': '{"dependencies":{}}',
            'modules/first.mjs': 'export * from "./second.mjs";',
            'modules/second.mjs': 'import("./first.mjs");',
            'copied.mjs': (
                'new URL("./modules/third.mjs", import.meta.url);\n'
                "new URL('./modules/fourth.mjs', import.meta.url);\n"
                'new URL("./not-packaged.mjs", entry);\n'
                'new URL("../outside.mjs", import.meta.url);'
            ),
            'modules/third.mjs': 'import "../dependency.mjs";',
            'modules/fourth.mjs': '',
            'dependency.mjs': '',
            'tuple.mjs': '',
            'remote-network.mjs': '',
            'remote-exec-assets.json': '{}',
            'remote-not-packaged.txt': 'ignored',
            'encoding.ps1': 'Write-Output 936',
            'docs/topic/page.md': 'Guide',
            MANIFEST: '{"name":"example"}',
        }.items():
            path = self.runtime / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding='utf-8')
        self.package = Path(directory) / 'package'
        shutil.copytree(self.runtime, self.package)
        self.bundle = Path('releases') / RELEASE_NAME / 'subagents-bundled.mjs'
        (self.package / self.bundle).write_text('export default {};', encoding='utf-8')

    def test_generated_bundle_is_optional_in_source_and_required_in_package(self):
        self.assertNotIn(self.bundle, collect_resources(self.source))
        verify_resources(self.package, self.source)
        shutil.copyfile(self.package / self.bundle, self.runtime / self.bundle)
        self.assertIn(self.bundle, collect_resources(self.source))
        (self.package / self.bundle).unlink()
        with self.assertRaisesRegex(RuntimeError, 'subagents-bundled'):
            verify_resources(self.package, self.source)

    def test_only_guarded_generated_url_is_optional(self):
        bridge = (ROOT / "runtime/bridge.mjs").read_text(encoding="utf-8")
        start = bridge.index("  const optionalSubagentBundle = ")
        guarded = bridge[start:bridge.index("    : nativeSubagents;", start) + len("    : nativeSubagents;")]
        fixture = self.runtime / "bridge.mjs"
        fixture.write_text(guarded, encoding="utf-8")
        self.assertNotIn(Path("subagents-bundled.mjs"), collect_resources(self.source))
        for code in (guarded.replace("existsSync", "always"),
                     guarded.replace("compatibleSubagents", "import"),
                     guarded.replace("nativeSubagents", "null"),
                     guarded + '\nnew URL("./subagents-bundled.mjs", import.meta.url);'):
            fixture.write_text(code, encoding="utf-8")
            with self.assertRaises(FileNotFoundError):
                collect_resources(self.source)

    def test_missing_import_is_still_an_error(self):
        (self.runtime / 'bridge.mjs').write_text('import "./subagents-bundled.mjs";', encoding='utf-8')
        with self.assertRaises(FileNotFoundError):
            collect_resources(self.source)

    def test_checks_transitive_modules_scripts_and_copied_directories(self):
        required = {path.as_posix() for path in collect_resources(self.source)}
        self.assertFalse({'remote-not-packaged.txt', 'not-packaged.mjs'} & required)
        self.assertIn('remote-exec-assets.json', required)
        verify_resources(self.package, self.source)
        missing = ('modules/second.mjs', 'modules/fourth.mjs', 'dependency.mjs',
                   'encoding.ps1', 'docs/topic/page.md', 'package.json', MANIFEST)
        for name in missing:
            (self.package / name).unlink()
        with self.assertRaises(RuntimeError) as error:
            verify_resources(self.package, self.source)
        for name in missing:
            self.assertIn(name, str(error.exception))

    def test_fails_if_any_copy_pattern_is_no_longer_recognized(self):
        for pattern, replacements in (
            ('direct path join', tuple(
                (f'bridge_source.parent / "{name}"', f'copy_source / "{name}"')
                for name in ('docs', 'encoding.ps1', 'copied.mjs')
            )),
            ('for tuple', (('in ("tuple.mjs",)', 'in module_names'),)),
            ('glob', (('glob("remote-*")', 'glob("unknown-*")'),)),
            ('fallback copytree', ((' / RELEASE_NAME / "node_modules"', ' / version / "node_modules"'),)),
        ):
            with self.subTest(pattern=pattern):
                verifier = VERIFY_RUNTIME
                for old, new in replacements:
                    verifier = verifier.replace(old, new)
                self.verifier.write_text(verifier, encoding='utf-8')
                with self.assertRaisesRegex(RuntimeError, pattern):
                    collect_resources(self.source)

    def test_fails_if_packaged_file_differs(self):
        for name in ('dependency.mjs', 'package.json'):
            with self.subTest(name=name):
                path = self.package / name
                path.write_text('changed', encoding='utf-8')
                with self.assertRaisesRegex(RuntimeError, 'differs from the source: ' + name):
                    verify_resources(self.package, self.source)
                shutil.copyfile(self.runtime / name, path)
