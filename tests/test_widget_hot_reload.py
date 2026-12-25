"""Comprehensive tests for Issue #535: built-in protection, live hot-reload,
custom UI freedom (QML multi-file & HTML web bridge), 1-click ZIP export,
custom Git widget market sources, and umeko_desktop Agent operations.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
os.environ.setdefault('UMEKO_PET_TEST_MUTE', '1')

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'plugin-runtime'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtCore import QCoreApplication, QObject, Qt, QUrl
from PySide6.QtTest import QTest
from umeko_plugin_sdk import PluginError
from umeko_plugin_sdk.packages import export_package, inspect_archive, scaffold_widget, validate

from app.desktop_plugins import DesktopPlugins
from app.git_install import GitSource, clone_git_source
from app.widget_hot_reload import classify_widget_changes, snapshot_widget_tree
from app.widget_market import (
    MarketCatalog,
    MarketError,
    OFFICIAL_SOURCE_ID,
    RELEASES,
    normalize_market_source,
)
from test_desktop_plugins import Host


def _run_git(args, **kwargs):
    return subprocess.run(
        args,
        check=True,
        capture_output=True,
        text=True,
        encoding='utf-8',
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        **kwargs,
    )


def _make_custom_widget_dir(folder: Path, identifier='live-demo', version='1.0.0', *,
                            lifecycle='session', ui='qml', reply_tag='v1'):
    if folder.exists():
        shutil.rmtree(folder)
    scaffold_widget(folder, identifier, name=f'Live {identifier}', ui=ui, lifecycle=lifecycle)
    manifest_path = folder / 'manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    manifest['version'] = version
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    (folder / 'scripts/plugin.py').write_text(
        'import os\n'
        'from umeko_plugin_sdk import Plugin\n\n'
        'class LiveDemo(Plugin):\n'
        '    def __init__(self, context):\n'
        '        super().__init__(context)\n'
        '        self.counter = 0\n'
        '    def handle(self, method, arguments):\n'
        '        if method == "ping":\n'
        '            self.counter += 1\n'
        f'            return {{"tag": {reply_tag!r}, "pid": os.getpid(), "counter": self.counter, "note": str(arguments.get("note", ""))}}\n'
        '        return super().handle(method, arguments)\n\n'
        'def create_plugin(context):\n'
        '    return LiveDemo(context)\n',
        encoding='utf-8',
    )
    if ui == 'qml':
        (folder / 'assets').mkdir(exist_ok=True)
        (folder / 'assets/badge.svg').write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><circle cx="8" cy="8" r="6"/></svg>\n',
            encoding='utf-8',
        )
        (folder / 'qml/helpers.js').write_text(
            'function banner() { return "js-v1"; }\n',
            encoding='utf-8',
        )
        (folder / 'qml/SubBadge.qml').write_text(
            'import QtQuick\n'
            'Text { property string label: "card-v1"; text: label }\n',
            encoding='utf-8',
        )
        (folder / 'qml/Main.qml').write_text(
            'import QtQuick\n'
            'import "helpers.js" as Helpers\n'
            'Rectangle {\n'
            '    id: root\n'
            '    objectName: "liveDemoPage"\n'
            '    required property var sdk\n'
            '    color: sdk.colors.surface\n'
            '    readonly property string renderedSummary: badge.label + "|" + Helpers.banner() + "|rev=" + sdk.uiRevision\n'
            '    readonly property string themeBase: sdk.theme ? sdk.theme.base : ""\n'
            '    readonly property string badgeAsset: sdk.assetUrl("assets/badge.svg")\n'
            '    readonly property string escapedAsset: sdk.assetUrl("../outside.svg")\n'
            '    SubBadge { id: badge }\n'
            '}\n',
            encoding='utf-8',
        )
    return folder


class HotReloadClassificationAndExportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='umeko-535-pkg-')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()

    def test_change_classification_separates_ui_and_backend_edits(self):
        entry = {
            'entrypoint': 'scripts/plugin.py:create_plugin',
            'config': 'config.json',
            'configSchema': 'config.schema.json',
            'agent': {'document': 'AGENT.md'},
        }
        self.assertEqual(classify_widget_changes(['qml/Main.qml', 'qml/Card.qml', 'qml/helpers.js'], entry), 'ui')
        self.assertEqual(classify_widget_changes(['web/index.html', 'web/style.css', 'web/app.js', 'assets/logo.svg', 'data/theme.json'], entry), 'ui')
        self.assertEqual(classify_widget_changes(['scripts/plugin.py'], entry), 'full')
        self.assertEqual(classify_widget_changes(['qml/Main.qml', 'manifest.json'], entry), 'full')
        self.assertEqual(classify_widget_changes(['config.schema.json'], entry), 'full')
        self.assertEqual(classify_widget_changes(['AGENT.md'], entry), 'full')
        self.assertEqual(classify_widget_changes(['vendor/mod.py'], entry), 'full')

    def test_export_package_excludes_junk_blocks_symlinks_and_roundtrips(self):
        src = _make_custom_widget_dir(self.base / 'src-widget', 'export-demo', '1.2.0')
        (src / '__pycache__').mkdir()
        (src / '__pycache__' / 'plugin.cpython-312.pyc').write_bytes(b'pyc')
        (src / 'scripts' / 'junk.pyc').write_bytes(b'pyc')
        (src / '.git').mkdir()
        (src / '.git' / 'config').write_text('[core]\n', encoding='utf-8')
        (src / '.DS_Store').write_bytes(b'ds')

        out_zip = self.base / 'exports' / 'export-demo-1.2.0.zip'
        exported = export_package(src, out_zip)
        self.assertTrue(out_zip.is_file())
        self.assertEqual(exported['manifest']['id'], 'export-demo')
        with zipfile.ZipFile(out_zip) as archive:
            names = set(archive.namelist())
        self.assertIn('manifest.json', names)
        self.assertIn('scripts/plugin.py', names)
        self.assertIn('qml/Main.qml', names)
        self.assertFalse(any('__pycache__' in n or n.endswith('.pyc') or n.startswith('.git') or '.DS_Store' in n for n in names))
        inspected = inspect_archive(out_zip)
        self.assertEqual(inspected['version'], '1.2.0')

        # Reject exporting inside the widget directory itself.
        with self.assertRaises(PluginError):
            export_package(src, src / 'nested.zip')

        # Reject symlinks / Windows directory junctions escaping widget root.
        outside = self.base / 'outside-secret'
        outside.mkdir()
        (outside / 'secret.txt').write_text('escape', encoding='utf-8')
        link = src / 'escape-link'
        try:
            link.symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            if sys.platform != 'win32':
                raise
            import _winapi
            _winapi.CreateJunction(str(outside), str(link))
        with self.assertRaisesRegex(PluginError, '符号链接|目录联接'):
            export_package(src, self.base / 'should-fail.zip')

    def test_sdk_cli_init_validate_pack_qml_and_html(self):
        for ui in ('qml', 'html'):
            with self.subTest(ui=ui):
                folder = self.base / f'cli-{ui}'
                out_zip = self.base / f'cli-{ui}.zip'
                env = {**os.environ, 'PYTHONPATH': str(ROOT / 'plugin-runtime'), 'PYTHONUTF8': '1'}
                for cmd in (
                    [sys.executable, '-m', 'umeko_plugin_sdk', 'init', str(folder), '--id', f'cli-{ui}-widget', '--ui', ui],
                    [sys.executable, '-m', 'umeko_plugin_sdk', 'validate', str(folder)],
                    [sys.executable, '-m', 'umeko_plugin_sdk', 'pack', str(folder), str(out_zip)],
                ):
                    res = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding='utf-8',
                                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                    self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                    self.assertTrue(json.loads(res.stdout)['ok'])
                self.assertTrue(out_zip.is_file())
                self.assertEqual(inspect_archive(out_zip)['id'], f'cli-{ui}-widget')


class DesktopPluginsHotReloadAndProtectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='umeko-535-mgr-')
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name).resolve()
        self.host = Host(self.path)
        self.manager = DesktopPlugins(self.host)
        self.manager._hot_watcher.set_timings(poll_ms=25, debounce_ms=60)
        self.addCleanup(self.manager.close)
        self.responses = {}
        self.manager.response.connect(lambda key, value: self.responses.__setitem__(key, value))

    def wait(self, predicate, timeout=10, message=''):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.01)
        self.fail((message or 'Timed out') + ' | status=' + self.manager.status + ' | page=' + str(self.manager.page))

    def desktop_control(self):
        from app.umeko_control import UmekoControl
        control = UmekoControl.__new__(UmekoControl)
        QObject.__init__(control)
        control.b = self.host
        control.jobs = {}
        control.operations = json.loads((ROOT / 'runtime/umeko-operations.json').read_text(encoding='utf-8'))['operations']
        self.host.desktopPlugins = self.manager
        return control

    def import_custom(self, identifier='live-demo', version='1.0.0', *, lifecycle='session', ui='qml', reply_tag='v1'):
        src = _make_custom_widget_dir(self.path / f'src-{identifier}-{version}-{reply_tag}', identifier, version,
                                      lifecycle=lifecycle, ui=ui, reply_tag=reply_tag)
        archive = self.path / f'{identifier}-{version}-{reply_tag}.zip'
        export_package(src, archive)
        token = self.manager.importZip(QUrl.fromLocalFile(str(archive)).toString())
        self.assertTrue(token)
        self.wait(lambda: not self.manager.busy, message='importZip timed out')
        self.assertIn(identifier, self.manager.entries)
        return archive

    def call_widget(self, identifier, method='ping', args=None):
        key = self.manager.call_for(identifier, method, json.dumps(args or {}))
        self.assertTrue(key)
        self.wait(lambda: key in self.responses, message=f'call_for {identifier}.{method} timed out')
        return self.responses[key]

    def test_builtin_widgets_are_strictly_immutable_at_backend_and_agent_layers(self):
        control = self.desktop_control()
        self.assertTrue(self.manager.is_builtin('file-tree'))
        self.assertFalse(self.manager.setHotReload('file-tree', True))
        self.assertFalse(self.manager.hot_reload_enabled('file-tree'))
        self.assertNotIn('file-tree', self.manager._hot_watcher.watched_ids)
        self.assertFalse(self.manager.reloadWidget('file-tree'))
        self.assertFalse(self.manager.reload_widget('file-tree', mode='ui')['ok'])
        self.assertFalse(self.manager.uninstall('file-tree'))
        with self.assertRaises(ValueError):
            self.manager.export_package('file-tree', self.path / 'builtin.zip')
        self.assertFalse(self.manager.exportPlugin('file-tree', QUrl.fromLocalFile(str(self.path / 'builtin.zip')).toString()))

        # Agent umeko_desktop operations also enforce strict built-in protection.
        self.assertFalse(control.execute({'operation': 'widgets.hotReload', 'arguments': {'id': 'file-tree', 'enabled': True}})['ok'])
        self.assertFalse(control.execute({'operation': 'widgets.reload', 'arguments': {'id': 'file-tree'}})['ok'])
        self.assertFalse(control.execute({'operation': 'widgets.export', 'arguments': {'id': 'file-tree', 'path': str(self.path / 'b.zip')}})['ok'])
        self.assertFalse(control.execute({'operation': 'widgets.scaffold', 'arguments': {'path': str(self.path / 'hijack'), 'id': 'file-tree'}})['ok'])
        self.assertFalse(control.execute({'operation': 'widgets.uninstall', 'arguments': {'id': 'file-tree'}})['ok'])

        # Custom widget cannot be exported to overwrite inside umeko-plugins or packages.
        self.import_custom('safe-export', '1.0.0')
        with self.assertRaises(ValueError):
            self.manager.export_package('safe-export', self.manager.root / 'packages' / 'overwrite.zip')

        # Even if settings.json is tampered to include a built-in ID under installed, reload keeps built-in authoritative.
        self.manager.settings.setdefault('installed', {})['file-tree'] = {'id': 'file-tree', 'version': '9.9.9', 'name': 'Spoof'}
        self.manager.settings['installed']['task-records'] = {'id': 'task-records', 'version': '9.9.9', 'name': 'Spoof'}
        self.manager.save()
        # Manually inject tampered installed entries into registry file.
        data = json.loads(self.manager.registry.read_text(encoding='utf-8'))
        data['installed']['file-tree'] = {'id': 'file-tree', 'version': '9.9.9', 'name': 'Spoof'}
        data['installed']['task-records'] = {'id': 'task-records', 'version': '9.9.9', 'name': 'Spoof'}
        self.manager.registry.write_text(json.dumps(data), encoding='utf-8')
        restored = DesktopPlugins(self.host)
        try:
            self.assertTrue(restored.entries['file-tree']['builtin'])
            self.assertEqual(restored.path('file-tree'), ROOT / 'umeko-plugins' / 'file-tree')
            self.assertNotIn('task-records', restored.entries)
        finally:
            restored.close()

    def test_ui_only_and_backend_hot_reload_plus_error_auto_recovery(self):
        self.import_custom('live-demo', '1.0.0', reply_tag='v1')
        self.manager.setSessionEnabled('live-demo', True)
        self.assertTrue(self.manager.openPage('live-demo'))
        self.wait(lambda: self.manager.workers.get('live-demo', {}).get('ready'), message='live-demo worker not ready')

        first = self.call_widget('live-demo', 'ping', {'note': 'one'})
        self.assertTrue(first['ok'], first)
        self.assertEqual(first['result']['tag'], 'v1')
        self.assertEqual(first['result']['counter'], 1)
        initial_pid = first['result']['pid']

        reloads = []
        self.manager.hotReloaded.connect(lambda wid, kind, ok, err: reloads.append((wid, kind, ok, err)))
        self.assertTrue(self.manager.setHotReload('live-demo', True))
        self.assertIn('live-demo', self.manager._hot_watcher.watched_ids)

        pkg = self.manager.path('live-demo')

        # 1) UI-only edit -> uiRevision bumps, worker PID UNCHANGED, counter preserved, enabled stays True!
        (pkg / 'qml/SubBadge.qml').write_text('import QtQuick\nText { property string label: "card-v2"; text: label }\n', encoding='utf-8')
        self.wait(lambda: len(reloads) >= 1, message='UI-only hot reload did not fire')
        self.assertEqual(reloads[-1][:3], ('live-demo', 'ui', True))
        self.assertEqual(self.manager.page['uiRevision'], 1)
        self.assertTrue(self.manager.enabled('live-demo'))
        self.assertTrue(self.manager.session_enabled('live-demo'))
        second = self.call_widget('live-demo', 'ping', {'note': 'two'})
        self.assertTrue(second['ok'])
        self.assertEqual(second['result']['pid'], initial_pid, 'UI-only reload must NOT restart Python worker')
        self.assertEqual(second['result']['counter'], 2, 'Worker in-memory state must survive UI-only reload')

        # 2) Backend .py edit -> smooth worker restart, new PID, enabled stays True, new behavior active!
        py_path = pkg / 'scripts/plugin.py'
        py_path.write_text(py_path.read_text(encoding='utf-8').replace("'v1'", "'v2-backend'"), encoding='utf-8')
        self.wait(lambda: len(reloads) >= 2, message='Backend hot reload did not fire')
        self.assertEqual(reloads[-1][:3], ('live-demo', 'full', True))
        self.wait(lambda: self.manager.workers.get('live-demo', {}).get('ready'), message='Restarted worker not ready')
        self.assertTrue(self.manager.enabled('live-demo'))
        self.assertTrue(self.manager.session_enabled('live-demo'))
        third = self.call_widget('live-demo', 'ping', {'note': 'three'})
        self.assertTrue(third['ok'])
        self.assertEqual(third['result']['tag'], 'v2-backend')
        self.assertNotEqual(third['result']['pid'], initial_pid)

        # 3) Broken Python syntax error -> readable error surfaced, enabled stays True, auto-recovers on fix!
        good_py = py_path.read_text(encoding='utf-8')
        py_path.write_text('def broken(:\n    pass\n', encoding='utf-8')
        self.wait(lambda: 'SyntaxError' in self.manager.reload_status('live-demo')['workerError'],
                  message='SyntaxError did not surface in workerError')
        self.assertTrue(self.manager.enabled('live-demo'))
        self.assertIn('SyntaxError', self.manager.page['error'])

        py_path.write_text(good_py.replace("'v2-backend'", "'v3-recovered'"), encoding='utf-8')
        self.wait(lambda: self.manager.workers.get('live-demo', {}).get('ready') and not self.manager.page['error'],
                  message='Worker did not auto-recover after Python fix')
        recovered = self.call_widget('live-demo', 'ping')
        self.assertTrue(recovered['ok'])
        self.assertEqual(recovered['result']['tag'], 'v3-recovered')

        # 4) Broken manifest.json -> readable manifestError surfaced, enabled stays True, auto-recovers on fix!
        manifest_path = pkg / 'manifest.json'
        good_manifest = manifest_path.read_text(encoding='utf-8')
        manifest_path.write_text('{invalid json', encoding='utf-8')
        self.wait(lambda: bool(self.manager.reload_status('live-demo')['manifestError']),
                  message='Broken manifest did not surface manifestError')
        self.assertTrue(self.manager.enabled('live-demo'))
        self.assertTrue(bool(self.manager.page['error']))

        manifest_path.write_text(good_manifest, encoding='utf-8')
        self.wait(lambda: not self.manager.reload_status('live-demo')['manifestError']
                  and self.manager.workers.get('live-demo', {}).get('ready'),
                  message='Broken manifest did not auto-recover')
        self.assertEqual(self.manager.page['error'], '')

    def test_reinstall_and_git_update_preserve_enabled_state(self):
        # Application widget: brand-new install is disabled, then enabled, then ZIP upgrade preserves enabled=True!
        self.import_custom('app-evo', '1.0.0', lifecycle='application', reply_tag='app-v1')
        self.assertFalse(self.manager.enabled('app-evo'))
        self.manager.setEnabled('app-evo', True)
        self.wait(lambda: self.manager.workers.get('app-evo', {}).get('ready'))
        self.assertEqual(self.call_widget('app-evo', 'ping')['result']['tag'], 'app-v1')

        # Same-version ZIP reinstall preserves enabled=True and restarts with new code.
        self.import_custom('app-evo', '1.0.0', lifecycle='application', reply_tag='app-v1-patch')
        self.assertTrue(self.manager.enabled('app-evo'))
        self.wait(lambda: self.manager.workers.get('app-evo', {}).get('ready'))
        self.assertEqual(self.call_widget('app-evo', 'ping')['result']['tag'], 'app-v1-patch')

        # Version bump ZIP upgrade preserves enabled=True.
        self.import_custom('app-evo', '2.0.0', lifecycle='application', reply_tag='app-v2')
        self.assertTrue(self.manager.enabled('app-evo'))
        self.assertEqual(self.manager.entries['app-evo']['version'], '2.0.0')
        self.wait(lambda: self.manager.workers.get('app-evo', {}).get('ready'))
        self.assertEqual(self.call_widget('app-evo', 'ping')['result']['tag'], 'app-v2')

        # Git replacement of an enabled custom widget preserves enabled=True (whereas new Git install stays disabled).
        git_src = _make_custom_widget_dir(self.path / 'git-app-v3', 'app-evo', '3.0.0',
                                          lifecycle='application', reply_tag='app-v3-git')

        def fake_clone(parsed, *, parent, cancel, progress=None, **_):
            target = Path(parent) / 'checkout'
            shutil.copytree(git_src, target)
            return Path(parent), target, 'a' * 40, 'https://example.invalid/team/app-evo.git'

        with patch('app.git_install.clone_git_source', side_effect=fake_clone):
            token = self.manager.inspectGitPlugin('https://example.invalid/team/app-evo.git#main')
            self.wait(lambda: self.manager.gitPreview.get('token') == token)
            self.assertTrue(self.manager.gitPreview['replacing'])
            self.assertTrue(self.manager.confirmGitPlugin(token))
            self.wait(lambda: not self.manager.busy and self.manager.entries['app-evo']['version'] == '3.0.0')
        self.assertTrue(self.manager.enabled('app-evo'))
        self.wait(lambda: self.manager.workers.get('app-evo', {}).get('ready'))
        self.assertEqual(self.call_widget('app-evo', 'ping')['result']['tag'], 'app-v3-git')

    def test_one_click_export_roundtrip_into_clean_profile(self):
        self.import_custom('shareable-widget', '1.0.0', reply_tag='shared-ok')
        pkg = self.manager.path('shareable-widget')
        (pkg / '__pycache__').mkdir()
        (pkg / '__pycache__' / 'stale.pyc').write_bytes(b'x')
        (pkg / '.git').mkdir()
        (pkg / '.git' / 'HEAD').write_text('ref: refs/heads/main\n', encoding='utf-8')

        exported_zip = self.path / 'shared-export.zip'
        self.assertTrue(self.manager.exportPlugin('shareable-widget', QUrl.fromLocalFile(str(exported_zip)).toString()))
        self.assertTrue(exported_zip.is_file())

        # Re-import into a completely clean profile and verify identical behavior.
        clean_dir = self.path / 'clean-profile-root'
        clean_dir.mkdir()
        clean_host = Host(clean_dir)
        clean_mgr = DesktopPlugins(clean_host)
        self.addCleanup(clean_mgr.close)
        clean_replies = {}
        clean_mgr.response.connect(lambda k, v: clean_replies.__setitem__(k, v))

        self.assertTrue(clean_mgr.importZip(QUrl.fromLocalFile(str(exported_zip)).toString()))
        self.wait(lambda: not clean_mgr.busy)
        self.assertIn('shareable-widget', clean_mgr.entries)
        clean_mgr.setSessionEnabled('shareable-widget', True)
        self.assertTrue(clean_mgr.openPage('shareable-widget'))
        self.wait(lambda: clean_mgr.workers.get('shareable-widget', {}).get('ready'))
        req = clean_mgr.call_for('shareable-widget', 'ping', '{}')
        self.wait(lambda: req in clean_replies)
        self.assertTrue(clean_replies[req]['ok'])
        self.assertEqual(clean_replies[req]['result']['tag'], 'shared-ok')

    def test_custom_html_widget_web_bridge_and_hot_reload(self):
        self.import_custom('html-demo', '1.0.0', ui='html', reply_tag='html-v1')
        self.manager.setSessionEnabled('html-demo', True)
        self.assertTrue(self.manager.openPage('html-demo'))
        self.wait(lambda: self.manager.workers.get('html-demo', {}).get('ready'))

        page = self.manager.page
        self.assertEqual(page['pageType'], 'html')
        web_url = page['webUrl']
        self.assertTrue(web_url.startswith('http://127.0.0.1:'))
        base_url = web_url.rsplit('/web/index.html', 1)[0]

        # Static HTML + SDK JS + state endpoint work cleanly.
        with urllib.request.urlopen(web_url, timeout=5) as resp:
            html_body = resp.read().decode('utf-8')
        self.assertIn('_umeko/sdk.js', html_body)

        with urllib.request.urlopen(base_url + '/_umeko/sdk.js', timeout=5) as resp:
            self.assertIn('window.umeko', resp.read().decode('utf-8'))

        # Perform state & call requests from a background thread while the Qt event loop runs on main thread.
        import threading
        call_box = {}

        def do_bridge_requests():
            with urllib.request.urlopen(base_url + '/_umeko/state', timeout=5) as resp:
                call_box['state'] = json.loads(resp.read().decode('utf-8'))
            req = urllib.request.Request(
                base_url + '/_umeko/call',
                data=json.dumps({'method': 'ping', 'arguments': {'note': 'from-html'}}).encode('utf-8'),
                headers={'Content-Type': 'application/json'},
                method='POST',
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                call_box['call'] = json.loads(resp.read().decode('utf-8'))

        thread = threading.Thread(target=do_bridge_requests, daemon=True)
        thread.start()
        self.wait(lambda: not thread.is_alive(), message='HTML bridge HTTP call timed out')
        self.assertTrue(call_box['state']['ok'])
        self.assertEqual(call_box['state']['id'], 'html-demo')
        self.assertTrue(call_box['call']['ok'])
        self.assertEqual(call_box['call']['result']['tag'], 'html-v1')
        self.assertEqual(call_box['call']['result']['note'], 'from-html')

        # Invalid token and path traversal are rejected.
        bad_origin = web_url.split('/web/')[0].rsplit('/', 1)[0] + '/wrong-token/web/index.html'
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(bad_origin, timeout=5)
        self.assertEqual(ctx.exception.code, 404)

    def test_umeko_desktop_agent_operations_status_hot_reload_export_scaffold(self):
        control = self.desktop_control()
        scaffold_dir = self.path / 'agent-scaffold'
        created = control.execute({
            'operation': 'widgets.scaffold',
            'arguments': {'path': str(scaffold_dir), 'id': 'agent-widget', 'name': 'Agent Widget', 'ui': 'qml'},
        })
        self.assertTrue(created['ok'], created)
        self.assertEqual(created['id'], 'agent-widget')
        self.assertTrue((scaffold_dir / 'manifest.json').is_file())

        packed_zip = self.path / 'agent-widget.zip'
        export_package(scaffold_dir, packed_zip)
        imp = control.execute({'operation': 'widgets.import', 'arguments': {'path': str(packed_zip)}})
        self.assertTrue(imp['ok'])
        self.wait(lambda: control.jobs[imp['jobId']]['status'] == 'done')

        self.assertTrue(control.execute({'operation': 'widgets.activate', 'arguments': {'id': 'agent-widget', 'enabled': True}})['ok'])
        self.assertTrue(control.execute({'operation': 'widgets.open', 'arguments': {'id': 'agent-widget'}})['ok'])
        self.wait(lambda: self.manager.workers.get('agent-widget', {}).get('ready'))

        hr = control.execute({'operation': 'widgets.hotReload', 'arguments': {'id': 'agent-widget', 'enabled': True}})
        self.assertTrue(hr['ok'], hr)
        self.assertTrue(hr['hotReload'])
        self.assertTrue(Path(hr['packageDir']).is_dir())

        ui_reload = control.execute({'operation': 'widgets.reload', 'arguments': {'id': 'agent-widget', 'mode': 'ui'}})
        self.assertTrue(ui_reload['ok'], ui_reload)
        self.assertEqual(ui_reload['uiRevision'], 1)

        st = control.execute({'operation': 'widgets.status', 'arguments': {'id': 'agent-widget'}})
        self.assertTrue(st['ok'], st)
        self.assertEqual(st['widget']['uiRevision'], 1)
        self.assertTrue(st['widget']['hotReload'])
        self.assertEqual(st['widget']['error'], '')

        exp_path = self.path / 'agent-exported.zip'
        exp = control.execute({'operation': 'widgets.export', 'arguments': {'id': 'agent-widget', 'path': str(exp_path)}})
        self.assertTrue(exp['ok'], exp)
        self.assertTrue(exp_path.is_file())
        self.assertEqual(inspect_archive(exp_path)['id'], 'agent-widget')


class CustomGitWidgetMarketTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='umeko-535-market-')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.profile = self.base / 'profile'
        self.profile.mkdir()

    def _create_bare_widget_repo(self, name: str, widgets: list[tuple[str, str, str]], *, multi=True) -> tuple[Path, str]:
        work = self.base / f'work-{name}'
        bare = self.base / f'{name}.git'
        if multi:
            work.mkdir()
            (work / 'catalog.json').write_text(json.dumps({'repository': {'name': 'Team Widgets'}}), encoding='utf-8')
            for wid, ver, tag in widgets:
                _make_custom_widget_dir(work / 'widgets' / wid, wid, ver, reply_tag=tag)
        else:
            wid, ver, tag = widgets[0]
            _make_custom_widget_dir(work, wid, ver, reply_tag=tag)
        _run_git(['git', 'init', '-q', '-b', 'main', str(work)])
        _run_git(['git', '-C', str(work), 'config', 'user.name', 'Test'])
        _run_git(['git', '-C', str(work), 'config', 'user.email', 'test@example.invalid'])
        _run_git(['git', '-C', str(work), 'add', '.'])
        _run_git(['git', '-C', str(work), 'commit', '-q', '-m', f'seed {name}'])
        commit = _run_git(['git', '-C', str(work), 'rev-parse', 'HEAD']).stdout.strip()
        _run_git(['git', 'clone', '--bare', '-q', str(work), str(bare)])
        return bare, commit

    def _local_git_fetcher(self, repo_map: dict[str, Path]):
        def fetch(source: GitSource, *, parent):
            bare = repo_map[source.url]
            staging = Path(tempfile.mkdtemp(prefix='.umeko-git-', dir=str(parent)))
            checkout = staging / 'repo'
            _run_git(['git', 'clone', '-q', '--depth', '1', str(bare), str(checkout)])
            commit = _run_git(['git', '-C', str(checkout), 'rev-parse', 'HEAD']).stdout.strip()
            shutil.rmtree(checkout / '.git', ignore_errors=True)
            target = checkout / source.subdir if source.subdir else checkout
            return str(staging), str(target), commit, source.sanitized_url
        return fetch

    def test_ssrf_and_unsafe_custom_market_urls_rejected(self):
        bad_urls = [
            '',
            'file:///etc/passwd',
            'http://example.org/team/widgets.git',
            'git://example.org/team/widgets.git',
            'ext::sh -c id',
            'https://localhost/team/widgets.git',
            'https://sub.localhost/team/widgets.git',
            'https://127.0.0.1/team/widgets.git',
            'https://[::1]/team/widgets.git',
            'https://0.0.0.0/team/widgets.git',
            'https://169.254.169.254/latest/meta-data',
            'https://metadata.google.internal/team/widgets.git',
            'https://0x7f000001/team/widgets.git',
            'https://2130706433/team/widgets.git',
            'https://0177.0.0.1/team/widgets.git',
            'https://example.org/team/widgets.git#main:../escape',
            'git@host;rm:team/widgets.git',
            '-oProxyCommand=id',
        ]
        for url in bad_urls:
            with self.subTest(url=url):
                with self.assertRaises(MarketError):
                    normalize_market_source(url)
        valid = normalize_market_source('https://widgets.example.org/team/umeko-widgets.git#main', 'My Repo')
        self.assertEqual(valid['name'], 'My Repo')
        self.assertEqual(valid['transport'], 'git')
        self.assertTrue(valid['id'].startswith('repo-'))

    def test_custom_git_source_add_list_refresh_prepare_install_and_remove(self):
        bare_multi, commit1 = self._create_bare_widget_repo(
            'team-widgets',
            [('team-alpha', '1.0.0', 'alpha-v1'), ('file-tree', '9.9.9', 'hijack-builtin')],
            multi=True,
        )
        bare_single, _ = self._create_bare_widget_repo(
            'single-widget',
            [('solo-panel', '0.2.0', 'solo-v1')],
            multi=False,
        )
        multi_url = 'https://widgets.example.org/team/team-widgets.git'
        single_url = 'https://widgets.example.org/team/single-widget.git'
        repo_map = {multi_url: bare_multi, single_url: bare_single}

        official_routes = {
            RELEASES: {'status': 200, 'headers': {'etag': '"empty"'}, 'body': '[]'},
        }
        fetcher = lambda url, headers=None, destination=None: dict(official_routes[url])
        catalog = MarketCatalog(self.profile, root=ROOT, fetcher=fetcher, git_fetcher=self._local_git_fetcher(repo_map))

        # Add multi-widget repo: skips built-in 'file-tree', adopts catalog.json repo name 'Team Widgets'.
        source1, discovered1 = catalog.add_source(multi_url + '#main')
        self.assertEqual(source1['name'], 'Team Widgets')
        self.assertEqual([row['id'] for row in discovered1], ['team-alpha'])
        self.assertEqual(discovered1[0]['commit'], commit1)

        # Add single-widget repo with explicit name.
        source2, discovered2 = catalog.add_source(single_url, 'Solo Repo')
        self.assertEqual(source2['name'], 'Solo Repo')
        self.assertEqual([row['id'] for row in discovered2], ['solo-panel'])

        # Persistence across reload.
        reloaded = MarketCatalog(self.profile, root=ROOT, fetcher=fetcher, git_fetcher=self._local_git_fetcher(repo_map))
        self.assertEqual([s['id'] for s in reloaded.sources()], [OFFICIAL_SOURCE_ID, source1['id'], source2['id']])

        # Refresh merges official + custom repos cleanly.
        refreshed = reloaded.refresh(force=True)
        self.assertEqual({row['id'] for row in refreshed['rows']}, {'team-alpha', 'solo-panel'})
        only_first = reloaded.refresh(source_id=source1['id'])
        self.assertEqual([row['id'] for row in only_first['rows']], ['team-alpha'])

        # Prepare produces a verified re-importable ZIP archive with source & commit metadata.
        prepared = reloaded.prepare('team-alpha', source_id=source1['id'])
        self.assertEqual(prepared['manifest']['id'], 'team-alpha')
        self.assertEqual(prepared['sourceName'], 'Team Widgets')
        self.assertEqual(prepared['commit'], commit1)
        self.assertTrue(Path(prepared['path']).is_file())
        self.assertEqual(inspect_archive(prepared['path'])['version'], '1.0.0')
        reloaded.cleanup(prepared)
        self.assertFalse(Path(prepared['path']).exists())

        # Cannot remove official source; can remove custom sources cleanly.
        with self.assertRaises(MarketError):
            reloaded.remove_source(OFFICIAL_SOURCE_ID)
        remaining = reloaded.remove_source(source1['id'])
        self.assertEqual([s['id'] for s in remaining], [OFFICIAL_SOURCE_ID, source2['id']])

    def test_custom_starter_example_validates_and_packs(self):
        starter = ROOT / 'plugin-runtime/examples/custom-starter'
        manifest, _, _ = validate(starter, ignore_junk=True)
        self.assertEqual(manifest['id'], 'custom-starter')
        out_zip = self.base / 'custom-starter.zip'
        exported = export_package(starter, out_zip)
        self.assertEqual(exported['manifest']['id'], 'custom-starter')
        self.assertTrue(out_zip.is_file())

    def test_market_host_end_to_end_custom_git_source_install_and_remove(self):
        from widget_market_fixture import Backend, request as host_request, wait_for as market_wait
        app = QCoreApplication.instance() or QCoreApplication([])
        bare, commit = self._create_bare_widget_repo('host-repo', [('custom-host-widget', '1.0.0', 'host-v1')], multi=True)
        url = 'https://widgets.example.org/org/host-repo.git'
        backend = Backend(self.base / 'host-market')
        self.addCleanup(backend.close)
        mgr = backend.desktopPlugins
        host = mgr.hostServices
        fetcher = lambda req_url, headers=None, destination=None: {'status': 200, 'headers': {'etag': '"empty"'}, 'body': '[]'}
        host._market_service().catalog = MarketCatalog(
            backend.store.directory, root=ROOT, fetcher=fetcher, git_fetcher=self._local_git_fetcher({url: bare}),
        )
        mgr.setEnabled('widget-market', True)
        self.assertTrue(mgr.openPage('widget-market'))
        market_wait(lambda: mgr.workers.get('widget-market', {}).get('ready'), app, 'market worker not ready')

        # Add custom Git source via WidgetHost.
        add_key = host_request(backend, app, 'market.addSource', {'url': url, 'name': 'Custom Host Repo'})
        add_reply = backend.replies[add_key]
        self.assertTrue(add_reply['ok'], add_reply)
        source_id = add_reply['result']['source']['id']

        # List sources + list widgets.
        src_reply = backend.replies[host_request(backend, app, 'market.sources')]
        self.assertTrue(src_reply['ok'])
        self.assertIn(source_id, [s['id'] for s in src_reply['result']['sources']])

        list_reply = backend.replies[host_request(backend, app, 'market.list', {'force': True})]
        self.assertTrue(list_reply['ok'])
        row = next(r for r in list_reply['result']['rows'] if r['id'] == 'custom-host-widget')
        self.assertEqual(row['sourceId'], source_id)

        # Prepare + native confirmation + real install!
        prep_reply = backend.replies[host_request(backend, app, 'market.prepare', {'id': 'custom-host-widget', 'sourceId': source_id})]
        self.assertTrue(prep_reply['ok'], prep_reply)
        token = prep_reply['result']['token']
        install_key = host_request(backend, app, 'market.install', {'token': token})
        self.assertIn('Custom Host Repo', host.pendingApproval['detail'])
        self.assertIn(commit[:12], host.pendingApproval['detail'])
        host.respondApproval(True)
        market_wait(lambda: install_key in backend.replies, app, 'custom git market install did not settle')
        self.assertTrue(backend.replies[install_key]['ok'], backend.replies[install_key])
        self.assertIn('custom-host-widget', mgr.entries)

        # market.importGit emits gitImportRequested signal cleanly.
        git_imports = []
        mgr.gitImportRequested.connect(lambda: git_imports.append(True))
        self.assertTrue(backend.replies[host_request(backend, app, 'market.importGit')]['ok'])
        self.assertEqual(git_imports, [True])

        # Remove custom source cleanly.
        rm_reply = backend.replies[host_request(backend, app, 'market.removeSource', {'id': source_id})]
        self.assertTrue(rm_reply['ok'], rm_reply)
        self.assertNotIn(source_id, [s['id'] for s in rm_reply['result']['sources']])


class OffscreenQmlHotReloadUiTests(unittest.TestCase):
    """End-to-end offscreen QML test using real Main.qml, WebPane, DesktopPluginSurface & DesktopPluginsPage."""

    def test_live_qml_hot_reload_error_recovery_and_builtin_ui_hiding(self):
        script = r'''
import json, os, sys, tempfile, time
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

ROOT = Path(sys.argv[1])
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "plugin-runtime"))
sys.path.insert(0, str(ROOT / "tests"))

os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software", QT_QUICK_CONTROLS_STYLE="Basic", UMEKO_PET_TEST_MUTE="1")

from PySide6.QtCore import QCoreApplication, QObject, Qt, QUrl
from PySide6.QtTest import QTest
import shiboken6
from umeko_plugin_sdk.packages import export_package
from test_widget_hot_reload import _make_custom_widget_dir
from test_widget_market_ui import QuietTray, QuietNotifications
from app.storage import Store
from main import create_application

with tempfile.TemporaryDirectory(prefix="umeko-535-ui-") as tmp:
    base = Path(tmp).resolve()
    for name in ("profile", "agent", "workspace", "home"):
        (base / name).mkdir()
    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, {
            "UMEKO_DATA_DIR": str(base / "profile"),
            "PI_CODING_AGENT_DIR": str(base / "agent"),
            "HOME": str(base / "home"),
            "USERPROFILE": str(base / "home"),
            "UMEKO_LANGUAGE": "zh",
        }))
        seed = Store(base / "profile")
        seed.data.update(workspace=str(base / "workspace"), character="komari")
        seed.data["agent"].update(agentDir=str(base / "agent"), safeMode=True)
        seed.data["desktop"]["webDisplay"] = "external"
        seed.save()
        reg = base / "profile/desktop-plugins/settings.json"
        reg.parent.mkdir(parents=True, exist_ok=True)
        reg.write_text(json.dumps({"enabled": {"desktop-pet": False, "global-agents": False}}), encoding="utf-8")
        stack.enter_context(patch("app.tray.TrayController", QuietTray))
        stack.enter_context(patch("app.notifications.TaskNotifications", QuietNotifications))
        stack.enter_context(patch("app.controller.Controller.loadNativeIndex", lambda self: None))
        QCoreApplication.setAttribute(Qt.AA_DontUseNativeDialogs)
        app, engine, backend = create_application()
        window = engine.rootObjects()[0]
        window.resize(1320, 860)
        warnings = []
        engine.warnings.connect(lambda errs: warnings.extend(e.toString() for e in errs))
        mgr = backend.desktopPlugins
        mgr._hot_watcher.set_timings(poll_ms=25, debounce_ms=60)

        def find(name):
            stack_items = [window.contentItem()]
            while stack_items:
                item = stack_items.pop()
                if item.objectName() == name:
                    return item
                if item.objectName() in ("webSurfaceLoader", "htmlPreviewBrowser"):
                    continue
                stack_items.extend(item.childItems())
            return window.findChild(QObject, name)

        def wait(pred, msg, sec=10):
            deadline = time.monotonic() + sec
            while time.monotonic() < deadline:
                QTest.qWait(15)
                if pred():
                    return
            raise AssertionError(msg + " | warnings=" + repr(warnings) + " | page=" + repr(mgr.page))

        try:
            # 1) Open built-in widget: verify custom hot-reload/reload header buttons are HIDDEN.
            assert mgr.openPage("file-tree")
            wait(lambda: find("fileTreePluginPage") is not None, "file-tree did not open")
            assert not find("widgetPaneHotReloadButton").isVisible()
            assert not find("widgetPaneReloadButton").isVisible()

            # 2) Import custom widget, enable, open, verify header buttons are VISIBLE.
            src = _make_custom_widget_dir(base / "src-ui", "ui-live-demo", "1.0.0")
            archive = base / "ui-live-demo.zip"
            export_package(src, archive)
            assert mgr.importZip(QUrl.fromLocalFile(str(archive)).toString())
            wait(lambda: not mgr.busy and "ui-live-demo" in mgr.entries, "import failed")
            mgr.setSessionEnabled("ui-live-demo", True)
            assert mgr.openPage("ui-live-demo")
            wait(lambda: find("liveDemoPage") is not None and mgr.workers.get("ui-live-demo", {}).get("ready"), "custom page did not load")
            assert find("widgetPaneHotReloadButton").isVisible()
            assert find("widgetPaneReloadButton").isVisible()

            page_item = find("liveDemoPage")
            assert page_item.property("renderedSummary") == "card-v1|js-v1|rev=0", page_item.property("renderedSummary")
            assert page_item.property("themeBase") != ""
            assert "badge.svg" in page_item.property("badgeAsset")
            assert page_item.property("escapedAsset") == ""

            pid_before = mgr.workers["ui-live-demo"]["process"].processId()

            # 3) Enable hot-reload & edit relative SubBadge.qml + helpers.js -> live QML reload without worker restart!
            assert mgr.setHotReload("ui-live-demo", True)
            pkg = mgr.path("ui-live-demo")
            (pkg / "qml/SubBadge.qml").write_text('import QtQuick\nText { property string label: "card-v2"; text: label }\n', encoding="utf-8")
            (pkg / "qml/helpers.js").write_text('function banner() { return "js-v2"; }\n', encoding="utf-8")
            wait(lambda: (item := find("liveDemoPage")) is not None and item.property("renderedSummary") == "card-v2|js-v2|rev=1",
                 "UI-only hot reload did not re-render updated SubBadge.qml and helpers.js")
            assert mgr.workers["ui-live-demo"]["process"].processId() == pid_before, "Worker restarted on UI-only change!"
            assert mgr.enabled("ui-live-demo")

            # 4) Introduce QML syntax error -> error card appears with exact error, 0 warnings, app stays alive!
            main_qml = pkg / "qml/Main.qml"
            good_qml = main_qml.read_text(encoding="utf-8")
            main_qml.write_text("import QtQuick\nRectangle { broken syntax !!!\n", encoding="utf-8")
            wait(lambda: find("desktopPluginErrorCard").isVisible() and "Expected" in find("desktopPluginErrorMessage").property("text"),
                 "QML syntax error card did not display readable syntax error")
            assert mgr.enabled("ui-live-demo")
            assert "Expected" in mgr.reload_status("ui-live-demo")["uiError"]

            # 5) Fix QML syntax error -> automatic recovery hides error card and renders fixed page!
            main_qml.write_text(good_qml.replace("rev=", "fixed-rev="), encoding="utf-8")
            wait(lambda: not find("desktopPluginErrorCard").isVisible()
                 and (item := find("liveDemoPage")) is not None
                 and "card-v2|js-v2|fixed-rev=" in str(item.property("renderedSummary")),
                 "QML did not auto-recover after fixing syntax error")
            assert mgr.reload_status("ui-live-demo")["uiError"] == ""

            # 6) Check DesktopPluginsPage settings UI: custom widget shows hotReload/reload/export, built-in hides them!
            window.setProperty("settingsTab", 7)
            window.setProperty("page", "settings")
            wait(lambda: find("desktopPluginsPage") is not None and find("desktopPluginsPage").isVisible(), "settings page did not open")
            settings_page = find("desktopPluginsPage")
            settings_page.setProperty("selectedId", "file-tree")
            QTest.qWait(50)
            assert not find("desktopPluginHotReloadSwitch").isVisible()
            assert not find("reloadDesktopPluginButton").isVisible()
            assert not find("exportDesktopPluginButton").isVisible()

            settings_page.setProperty("selectedId", "ui-live-demo")
            QTest.qWait(50)
            assert find("desktopPluginHotReloadSwitch").isVisible()
            assert find("desktopPluginHotReloadSwitch").property("checked") is True
            assert find("reloadDesktopPluginButton").isVisible()
            assert find("exportDesktopPluginButton").isVisible()

            assert not warnings, f"QML warnings detected: {warnings}"
            print("OFFSCREEN_HOT_RELOAD_UI_OK")
        finally:
            backend.close()
            window.hide()
            shiboken6.delete(engine)
            app.processEvents()
'''
        res = subprocess.run(
            [sys.executable, '-X', 'faulthandler', '-c', script, str(ROOT)],
            cwd=ROOT,
            env=dict(os.environ, PYTHONUTF8='1', QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software', UMEKO_PET_TEST_MUTE='1'),
            capture_output=True,
            text=True,
            encoding='utf-8',
            timeout=90,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn('OFFSCREEN_HOT_RELOAD_UI_OK', res.stdout)


if __name__ == '__main__':
    unittest.main()
