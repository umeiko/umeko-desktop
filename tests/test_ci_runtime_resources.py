import runpy
import shutil
import tempfile
import unittest
from pathlib import Path


SMOKE = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'scripts/ci-smoke.py'))
verify_resources = SMOKE['verify_runtime_bridge_resources']
RELEASE_NAME = SMOKE['RELEASE_NAME']


class RuntimeResourcesTest(unittest.TestCase):
    def test_checks_transitive_modules_scripts_and_copied_directories(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source'
            runtime = source / 'runtime'
            (source / 'app').mkdir(parents=True)
            (runtime / 'docs/topic').mkdir(parents=True)
            (runtime / 'modules').mkdir()
            (runtime / 'bridge.mjs').write_text('import "./modules/first.mjs";', encoding='utf-8')
            (runtime / 'modules/first.mjs').write_text('export * from "./second.mjs";', encoding='utf-8')
            (runtime / 'modules/second.mjs').write_text('import("./first.mjs");', encoding='utf-8')
            (runtime / 'encoding.ps1').write_text('Write-Output 936', encoding='utf-8')
            (runtime / 'docs/topic/page.md').write_text('Guide', encoding='utf-8')
            module_manifest = f'releases/{RELEASE_NAME}/node_modules/example/package.json'
            (runtime / module_manifest).parent.mkdir(parents=True)
            (runtime / module_manifest).write_text('{"name":"example"}', encoding='utf-8')
            (source / 'app/pi_runtime.py').write_text(
                'def verify_runtime(release, bridge_source):\n'
                '    patch_files(release, bridge_source)\n'
                '    shutil.copytree(bridge_source.parent / "docs", release / "docs")\n\n'
                '    for source in (bridge_source.parent / "node_modules",\n'
                '                   bridge_source.parent / "releases" / RELEASE_NAME / "node_modules"):\n'
                '        shutil.copytree(source / "example", release / "node_modules/example")\n'
                'def patch_files(release, bridge_source):\n'
                '    copy_runtime_file(bridge_source.parent / "encoding.ps1", release / "encoding.ps1")\n',
                encoding='utf-8',
            )

            package = Path(directory) / 'package'
            shutil.copytree(runtime, package)
            verify_resources(package, source)

            missing = ('modules/second.mjs', 'encoding.ps1', 'docs/topic/page.md', module_manifest)
            for name in missing:
                (package / name).unlink()
            with self.assertRaises(RuntimeError) as error:
                verify_resources(package, source)
            for name in missing:
                self.assertIn(name, str(error.exception))
