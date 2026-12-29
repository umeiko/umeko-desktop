"""PR package boundaries and the workflow's real parallel exit-status handling."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('ci_package_changes', ROOT/'scripts/ci-package-changes.py')
scope = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scope)


class PackageChangesTests(unittest.TestCase):
    def test_daily_builds_use_windows_and_full_releases_require_explicit_dispatch(self):
        for event,value in [('push',''),('pull_request','true'),('workflow_dispatch','false')]:
            with self.subTest(event=event,value=value):
                self.assertEqual([row['platform'] for row in scope.package_matrix(event,value)['include']], ['windows-x64'])
        patch = scope.package_matrix('workflow_dispatch', 'true', version='0.7.11')['include']
        self.assertEqual({row['platform'] for row in patch}, {'windows-x64', 'linux-x64', 'macos-arm64'})
        full = scope.package_matrix('workflow_dispatch', 'true', version='0.8.0')['include']
        self.assertEqual({row['platform'] for row in full},
                         {'windows-x64','linux-x64','macos-arm64','macos-x64'})

    def test_optional_apple_silicon_is_limited_to_manual_builds(self):
        def targets(event, all_platforms='false'):
            matrix = scope.package_matrix(event, all_platforms, version='0.9.12', macos_arm64=True)
            return {job['platform'] for job in matrix['include']}
        self.assertEqual(targets('workflow_dispatch'), {'windows-x64', 'macos-arm64'})
        self.assertEqual(targets('workflow_dispatch', 'true'), {'windows-x64', 'macos-arm64', 'linux-x64'})
        for event in ('push', 'pull_request'):
            self.assertEqual(targets(event), {'windows-x64'})

    def test_main_push_plans_windows_package_without_a_pr_diff_base(self):
        import sys
        with tempfile.TemporaryDirectory() as temporary:
            output=Path(temporary)/'outputs'
            env={**os.environ,'GITHUB_EVENT_NAME':'push','GITHUB_OUTPUT':str(output)}
            env.pop('PR_BASE',None)
            subprocess.run([sys.executable,str(ROOT/'scripts/ci-package-changes.py')],
                           env=env,check=True,capture_output=True,text=True)
            values=dict(line.split('=',1) for line in output.read_text().splitlines())
            self.assertEqual(values['packages'],'true')
            manifest=json.loads((ROOT/'scripts/node-distributions.json').read_text(encoding='utf-8'))
            self.assertEqual(values['node_version'],manifest['version'])
            self.assertEqual(json.loads(values['matrix'])['include'][0]['platform'],'windows-x64')

    def test_bundled_node_change_requests_native_packages_on_all_platforms(self):
        self.assertTrue(scope.needs_packages(['scripts/node-distributions.json']))
        platforms = scope.package_matrix('pull_request', '', node_changed=True)['include']
        self.assertEqual({row['platform'] for row in platforms},
                         {'windows-x64', 'linux-x64', 'macos-arm64', 'macos-x64'})

    def test_source_and_test_changes_keep_the_light_path(self):
        for path in ('app/controller.py','app/qml/Main.qml','app/qml/markdown.js','runtime/bridge.mjs',
                     'tests/test_links.py','tests/fixtures/requirements.txt','tests/fixtures/demo.spec',
                     'docs/ci.md','docs-site/index.md','.github/workflows/docs.yml'):
            with self.subTest(path=path):self.assertFalse(scope.needs_packages([path]))

    def test_build_dependencies_resources_and_unknown_inputs_request_packages(self):
        for path in ('build.ps1','build.sh','setup.sh','requirements.txt','requirements-dev.txt',
                     'runtime/package-lock.json','runtime/umeko-docs/help.md','runtime/webview-component.json',
                     'docs/releases/v0.9.15.md',
                     'app/icons/app.ico','app/qml/qmldir','app/qml/skill.svg','app/new-data.json',
                     'runtime/new-data.json','app/native-adapter.cpp','app/theme-prompt.txt','README.md',
                     'plugin-runtime/sdk.js','umeko-plugins/terminal/main.qml','licenses/MPL.txt',
                     'bundled-skills/demo/SKILL.md','.github/workflows/build.yml','unknown/file'):
            with self.subTest(path=path):self.assertTrue(scope.needs_packages([path]))
        self.assertFalse(scope.needs_packages([]))
        self.assertTrue(scope.needs_packages(['app/controller.py','app/qml/skill.svg']))

    def test_ui_shards_keep_timed_order_and_discover_new_scripts(self):
        bash = shutil.which('bash') if os.name != 'nt' else str(Path(shutil.which('git')).parents[1]/'bin/bash.exe')
        if not bash or not Path(bash).is_file():
            self.skipTest('Bash is unavailable')
        runner = ROOT/'scripts/ci-ui-smokes.bash'
        source = runner.read_text(encoding='utf-8')
        timed = source.split('smokes=(\n', 1)[1].split('\n)', 1)[0].split()
        excluded = source.split('excluded=(\n', 1)[1].split('\n)', 1)[0].split()
        self.assertEqual(len(timed), 110)
        self.assertEqual(len(set(timed)), len(timed))
        for name in timed:
            self.assertTrue((ROOT/name).is_file(), name)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'tests').mkdir()
            for script in (ROOT/'tests').glob('*_ui_smoke.py'):
                (root/'tests'/script.name).touch()
            future = 'tests/synthetic_future_ui_smoke.py'
            for added in ([], [future]):
                if added:
                    (root/future).touch()
                paths = {p.relative_to(root).as_posix() for p in (root/'tests').glob('*_ui_smoke.py')}
                expected = timed + sorted(paths - set(timed) - set(excluded))
                self.assertEqual(expected.count(future), len(added))
                for index in range(4):
                    result = subprocess.check_output(
                        [bash, str(runner), '--list', '--shard', f'{index+1}/4'],
                        cwd=root, text=True, timeout=10,
                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                    self.assertEqual(result.splitlines(), expected[index::4])

    def test_parallel_worker_status_and_isolation(self):
        bash = shutil.which('bash') if os.name != 'nt' else str(Path(shutil.which('git')).parents[1]/'bin/bash.exe') if shutil.which('git') else ''
        if not bash or not Path(bash).is_file():self.skipTest('Bash is unavailable')
        workflow=(ROOT/'.github/workflows/build.yml').read_text(encoding='utf-8')
        self.assertIn('needs: [changes, checks-runtime, checks-unit, checks-ui, windows-path-checks]', workflow)
        self.assertIn('bash scripts/ci-with-keyring.bash .venv/bin/python scripts/ci-unit-tests.py --jobs "$(nproc)"', workflow)
        self.assertIn('bash scripts/ci-ui-smokes.bash --shard "${{ matrix.shard }}/4" --jobs 2', workflow)
        keyring_helper=(ROOT/'scripts/ci-with-keyring.bash').read_text(encoding='utf-8')
        runner=(ROOT/'scripts/ci-ui-smokes.bash').read_text(encoding='utf-8')
        smoke_names=('fixture_first_ui_smoke.py','fixture_second_ui_smoke.py','fixture_third_ui_smoke.py')
        before,after=runner.split('smokes=(\n',1)
        _,after=after.split('\n)',1)
        runner=before+'smokes=(\n'+''.join('  tests/'+name+'\n' for name in smoke_names)+')'+after
        fixture='''
set -e
export RUNNER_TEMP="$(pwd -P)"
dbus-run-session() { if [[ "$1" == -- ]]; then shift; fi; export DBUS_SESSION_BUS_ADDRESS="fixture:${BASHPID:-$$}"; "$@"; }
gnome-keyring-daemon() { cat >/dev/null; printf 'GNOME_KEYRING_CONTROL=fixture-ctl\\n'; }
flock() { :; }
# Validate every recursive cleanup target against this disposable workspace.
rm() {
  target="$(realpath -- "${@: -1}")"
  case "$target" in "$RUNNER_TEMP"/umeko-ci.*|"$RUNNER_TEMP"/umeko-ui.*) command rm "$@";; *) return 77;; esac
}
unit_tests() { printf '%s\\n%s\\n%s\\n' "$XDG_DATA_HOME" "$DBUS_SESSION_BUS_ADDRESS" "$GNOME_KEYRING_CONTROL" > unit.env; return "$UNIT_STATUS"; }
export -f unit_tests dbus-run-session gnome-keyring-daemon flock rm
'''
        for unit,ui in ((0,0),(1,0),(0,1),(1,1)):
            with self.subTest(unit=unit,ui=ui), tempfile.TemporaryDirectory(prefix='umeko-ci-workers-') as temporary:
                root=Path(temporary).resolve()
                (root/'scripts').mkdir()
                (root/'scripts/ci-with-keyring.bash').write_text(keyring_helper,encoding='utf-8',newline='\n')
                (root/'scripts/ci-ui-smokes.bash').write_text(runner,encoding='utf-8',newline='\n')
                python=root/'.venv/bin/python';python.parent.mkdir(parents=True)
                python.write_text('#!/usr/bin/env bash\n'
                    '[[ "$1" == "-X" && "$2" == "faulthandler" ]] || exit 99\n'
                    'shift 2\n'
                    'printf "%s\\n" "$XDG_DATA_HOME" "$DBUS_SESSION_BUS_ADDRESS" "$PI_CODING_AGENT_DIR" '
                    '"$UMEKO_DATA_DIR" "$XDG_RUNTIME_DIR" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME" > "${1##*/}.env"\n'
                    'exit "$UI_STATUS"\n',encoding='utf-8',newline='\n')
                python.chmod(0o755)
                unit_res=subprocess.run([bash,'-c',fixture+'bash scripts/ci-with-keyring.bash bash -ec "unit_tests"'],cwd=root,
                    env=dict(os.environ,UNIT_STATUS=str(unit)),
                    capture_output=True,text=True,timeout=20,
                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                self.assertEqual(unit_res.returncode,unit,unit_res.stdout+unit_res.stderr)
                ui_statuses=[]
                for shard in (1,2,3):
                    res=subprocess.run([bash,'-c',fixture+f'bash scripts/ci-ui-smokes.bash --shard {shard}/3 --jobs 2'],cwd=root,
                        env=dict(os.environ,UI_STATUS=str(ui)),
                        capture_output=True,text=True,timeout=20,
                        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    ui_statuses.append(res.returncode)
                self.assertEqual(ui_statuses,[1 if ui else 0]*3)
                first=(root/'unit.env').read_text().splitlines()
                self.assertEqual(first[2],'fixture-ctl')
                workers=[(root/(name+'.env')).read_text().splitlines() for name in smoke_names]
                self.assertEqual(len({first[0],*(worker[0] for worker in workers)}),4)
                self.assertEqual(len({first[1],*(worker[1] for worker in workers)}),4)
                self.assertEqual(len({worker[2] for worker in workers}),3)
                for worker in workers:
                    profile=worker[0].rsplit('/',1)[0]
                    self.assertEqual(worker[2:],[profile+'/agent',profile+'/profile',profile+'/run',profile+'/config',profile+'/cache'])
                self.assertFalse(list(root.glob('umeko-ci.*')))
                self.assertFalse(list(root.glob('umeko-ui.*')))
                results=list((root/'build').glob('ui-smokes.*/*.result'))
                self.assertEqual(len(results),3)
                for path in results:
                    self.assertEqual(path.read_text().strip().split('\t')[2],str(ui))

    def test_windows_sandbox_cache_validates_fingerprint_and_digests(self):
        sandbox_spec = importlib.util.spec_from_file_location('build_windows_sandbox', ROOT/'scripts/build-windows-sandbox.py')
        sandbox_mod = importlib.util.module_from_spec(sandbox_spec)
        sandbox_spec.loader.exec_module(sandbox_mod)
        fingerprint = sandbox_mod.input_fingerprint(ROOT)
        self.assertEqual(len(fingerprint), 64)
        with tempfile.TemporaryDirectory() as temporary:
            temp = Path(temporary)
            built = temp / 'built'
            cache = temp / 'cache'
            restored = temp / 'restored'
            built.mkdir()
            for name in sandbox_mod.OUTPUT_FILES:
                (built / name).write_bytes(f'fixture-{name}'.encode('utf-8'))
            self.assertFalse(sandbox_mod.restore_cached(cache, restored, fingerprint))
            sandbox_mod.store_cached(cache, built, fingerprint)
            self.assertTrue(sandbox_mod.restore_cached(cache, restored, fingerprint))
            for name in sandbox_mod.OUTPUT_FILES:
                self.assertEqual((restored / name).read_bytes(), (built / name).read_bytes())
            # Reject mismatched fingerprint or corrupted cached file.
            self.assertFalse(sandbox_mod.restore_cached(cache, temp / 'wrong-fp', '0' * 64))
            (cache / sandbox_mod.OUTPUT_FILES[0]).write_bytes(b'corrupted')
            self.assertFalse(sandbox_mod.restore_cached(cache, temp / 'corrupted', fingerprint))
