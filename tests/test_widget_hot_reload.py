"""Comprehensive tests for Issue #535: built-in protection, live hot-reload,
custom UI freedom (QML multi-file & HTML web bridge), 1-click ZIP export,
custom Git widget market sources, and umeko_desktop Agent operations.
"""
from __future__ import annotations

import copy
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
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
from app.git_install import GitSource, _command as git_command, clone_git_source, parse_git_source
from app.widget_hot_reload import WidgetHotReloadWatcher, _directory_entries, classify_widget_changes, snapshot_widget_tree
from app.widget_market import (
    MarketCatalog,
    MarketError,
    OFFICIAL_SOURCE_ID,
    RELEASES,
    _resolve_and_validate_market_host,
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

    def test_widget_bytecode_never_follows_editable_sources(self):
        from umeko_plugin_sdk.packages import install, install_directory
        src = _make_custom_widget_dir(self.base / 'src')
        names = ('qml/Main.qmlc', 'qml/style.JSC', 'qml/script.mjsc')
        for name in names:
            (src / name).write_bytes(b'stale')
        archive = self.base / 'widget.zip'
        export_package(src, archive)
        with zipfile.ZipFile(archive, 'a') as stream:
            self.assertFalse(set(names).intersection(stream.namelist()))
            for name in names:
                stream.write(src / name, name)
        for result in (install(archive, self.base / 'zip-install'),
                       install_directory(src, self.base / 'dir-install')):
            root = Path(result['path'])
            self.assertTrue((root / 'qml/Main.qml').is_file())
            for name in names:
                self.assertFalse((root / name).exists())
        self.assertTrue(all((src / name).exists() for name in names))

    def test_export_package_excludes_junk_blocks_symlinks_and_roundtrips(self):
        src = _make_custom_widget_dir(self.base / 'src-widget', 'export-demo', '1.2.0')
        (src / '__pycache__').mkdir()
        (src / '__pycache__' / 'plugin.cpython-312.pyc').write_bytes(b'pyc')
        (src / 'scripts' / 'junk.pyc').write_bytes(b'pyc')
        (src / '.git').mkdir()
        (src / '.git' / 'config').write_text('[core]\n', encoding='utf-8')
        (src / '.DS_Store').write_bytes(b'ds')
        (src / '.env').write_text('SECRET=1\n', encoding='utf-8')
        (src / '.env.local').write_text('SECRET=2\n', encoding='utf-8')
        (src / 'scratch.swp').write_bytes(b'swap')
        (src / 'scratch.tmp').write_bytes(b'tmp')
        (src / 'venv').mkdir()
        (src / 'venv' / 'pyvenv.cfg').write_text('home = x\n', encoding='utf-8')

        out_zip = self.base / 'exports' / 'export-demo-1.2.0.zip'
        exported = export_package(src, out_zip)
        self.assertTrue(out_zip.is_file())
        self.assertEqual(exported['manifest']['id'], 'export-demo')
        with zipfile.ZipFile(out_zip) as archive:
            names = set(archive.namelist())
        self.assertIn('manifest.json', names)
        self.assertIn('scripts/plugin.py', names)
        self.assertIn('qml/Main.qml', names)
        self.assertFalse(any(
            '__pycache__' in n or n.endswith(('.pyc', '.swp', '.tmp'))
            or n.startswith(('.git', 'venv/')) or '.DS_Store' in n or n == '.env' or n.startswith('.env.')
            for n in names
        ))
        inspected = inspect_archive(out_zip)
        self.assertEqual(inspected['version'], '1.2.0')

        # overwrite=False refuses overwriting an existing ZIP; existing directories & UNC paths rejected.
        with self.assertRaises(PluginError):
            export_package(src, out_zip, overwrite=False)
        existing_dir = self.base / 'existing-dir.zip'
        existing_dir.mkdir()
        with self.assertRaises(PluginError):
            export_package(src, existing_dir)
        with self.assertRaises(PluginError):
            export_package(src, r'\\server\share\evil.zip')

        # Reject exporting inside the widget directory itself.
        with self.assertRaises(PluginError):
            export_package(src, src / 'nested.zip')

        # Reject symlink/junction ancestor on destination BEFORE mkdir.
        real_target_dir = self.base / 'real-dest-target'
        real_target_dir.mkdir()
        dest_link = self.base / 'dest-link'
        try:
            dest_link.symlink_to(real_target_dir, target_is_directory=True)
        except (OSError, NotImplementedError):
            if sys.platform != 'win32':
                raise
            import _winapi
            _winapi.CreateJunction(str(real_target_dir), str(dest_link))
        with self.assertRaisesRegex(PluginError, '符号链接|目录联接'):
            export_package(src, dest_link / 'new-subdir' / 'out.zip')
        self.assertFalse((real_target_dir / 'new-subdir').exists())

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

    def test_unpack_bounded_copy_stops_forged_zip_bomb_and_scaffold_sanitizes_html(self):
        import io
        from umeko_plugin_sdk import packages as pkg_mod
        src = _make_custom_widget_dir(self.base / 'bomb-src', 'bomb-demo', '1.0.0')
        (src / 'big.txt').write_bytes(b'x')
        bomb_zip = self.base / 'bomb.zip'
        export_package(src, bomb_zip)
        # Simulate a forged header / streaming descriptor where file_size header is 1 byte
        # while actual decompressed stream yields 64 KiB (> patched MAX_BYTES = 32 KiB).
        orig_open = zipfile.ZipFile.open

        def forged_open(self_zip, name, *args, **kwargs):
            fname = name.filename if isinstance(name, zipfile.ZipInfo) else str(name)
            if fname == 'big.txt':
                return io.BytesIO(b'A' * (64 * 1024))
            return orig_open(self_zip, name, *args, **kwargs)

        with patch.object(pkg_mod, 'MAX_BYTES', 32 * 1024), patch.object(zipfile.ZipFile, 'open', forged_open):
            with self.assertRaisesRegex(PluginError, '128 MiB'):
                inspect_archive(bomb_zip)

        # I3: idle polls must not reopen unchanged older files.
        old_time = time.time() - 60
        for p in src.rglob('*'):
            if p.is_file():
                os.utime(p, (old_time, old_time))
        first_snap = snapshot_widget_tree(src)
        with patch.object(Path, 'open', side_effect=AssertionError('should not re-read unchanged old files')):
            second_snap = snapshot_widget_tree(src, previous=first_snap)
        self.assertEqual(first_snap, second_snap)

        # M5: scaffold rejects whitespace-only name, UNC paths, and escapes HTML in web/index.html.
        with self.assertRaises(PluginError):
            scaffold_widget(self.base / 'ws-name', 'ws-demo', name='   ')
        with self.assertRaises(PluginError):
            scaffold_widget(r'\\server\share\widget', 'unc-demo')
        html_dir = self.base / 'xss-html'
        scaffold_widget(html_dir, 'xss-demo', name='<img src=x onerror=alert(1)>', ui='html')
        html_text = (html_dir / 'web/index.html').read_text(encoding='utf-8')
        self.assertNotIn('<img src=x', html_text)
        self.assertIn('&lt;img src=x onerror=alert(1)&gt;', html_text)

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


class WidgetScanTests(unittest.TestCase):
    def setUp(self):
        self.app = QCoreApplication.instance() or QCoreApplication([])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.watcher = WidgetHotReloadWatcher(poll_ms=35, debounce_ms=25)
        self.addCleanup(self.watcher.close)
        self.events = []
        self.watcher.reloadTriggered.connect(lambda *args: self.events.append(args))

    def test_live_add_edit_rename_delete_ignores_noise_across_digest_boundary(self):
        assets = self.root / 'assets'
        assets.mkdir()
        for index in range(260):
            path = assets / f'{index:03}.svg'
            path.write_bytes(b'<svg/>')
            os.utime(path, (1700000000, 1700000000))
        self.watcher.watch('demo', self.root, {})
        for name in ('node_modules', '__pycache__', '.git', 'Build', 'dist', 'out', '.cache'):
            folder = assets / name
            folder.mkdir()
            (folder / 'junk.py').write_bytes(b'ignored')
        (self.root / 'save.tmp').write_bytes(b'ignored')
        QTest.qWait(140)
        self.assertEqual(self.events, [])

        def expect(*paths):
            deadline = time.monotonic() + 2
            while not self.events and time.monotonic() < deadline:
                QTest.qWait(10)
            QTest.qWait(120)  # let subsequent polls and debounce timers run
            self.assertEqual(self.events, [('demo', 'ui', sorted(paths))])
            self.events.clear()

        page = self.root / 'main.qml'
        page.write_bytes(b'Item {}')
        (assets / '002.svg').write_bytes(b'<svg width="8"/>')
        (assets / '259.svg').unlink()
        expect('main.qml', 'assets/002.svg', 'assets/259.svg')
        page.write_bytes(b'Item { width: 2 }')
        expect('main.qml')
        page.rename(assets / 'card.qml')
        expect('main.qml', 'assets/card.qml')
        (assets / 'card.qml').unlink()
        expect('assets/card.qml')

    def test_recent_equal_size_saves_beyond_256_and_digest_expiry(self):
        for index in range(256):
            asset = self.root / f'{index}.svg'
            asset.touch()
            os.utime(asset, (1700000000, 1700000000))
        stamp = time.time_ns()
        paths = ['view.qml', 'app.js', 'worker.py', 'manifest.json']
        for rel in paths:
            path = self.root / rel
            path.write_bytes(b'v1')
            os.utime(path, ns=(stamp, stamp))
        with patch('app.widget_hot_reload.time.time_ns', return_value=stamp):
            self.watcher.watch('demo', self.root, {})
            self.watcher._poll.stop()
            for rel in paths:
                path = self.root / rel
                path.write_bytes(b'v2')
                os.utime(path, ns=(stamp, stamp))
                self.watcher.poll_now()
                QTest.qWait(80)
                kind = 'ui' if rel.endswith(('.qml', '.js')) else 'full'
                self.assertEqual(self.events, [('demo', kind, [rel])])
                self.events.clear()
        with patch('app.widget_hot_reload.time.time_ns', return_value=stamp + 3_000_000_000):
            self.watcher.poll_now()
        self.assertFalse(self.watcher._pending)

    def test_preserved_timestamp_saves_and_atomic_replace(self):
        old = self.root / 'main.qml'
        old.write_bytes(b'v1')
        os.utime(old, (1700000000, 1700000000))
        stamp = time.time_ns()
        for i in range(257):
            icon = self.root / f'{i:03}.svg'
            icon.write_bytes(b'v1')
            os.utime(icon, ns=(stamp, stamp))
        with patch('app.widget_hot_reload.time.time_ns', return_value=stamp):
            self.watcher.watch('demo', self.root, {})
            self.watcher._poll.stop()
            for path in (old, icon):
                before = path.stat().st_mtime_ns
                path.write_bytes(b'v2')
                os.utime(path, ns=(before, before))
            self.watcher.poll_now()
            QTest.qWait(80)
            replacement = self.root / 'save.tmp'
            replacement.write_bytes(b'v3')
            os.utime(replacement, (1700000000, 1700000000))
            replacement.replace(old)
            self.watcher.poll_now()
            QTest.qWait(80)
        self.assertEqual(self.events, [
            ('demo', 'ui', ['256.svg', 'main.qml']), ('demo', 'ui', ['main.qml']),
        ])

    @unittest.skipUnless(os.name == 'nt', 'Windows sharing violation')
    def test_locked_same_tick_save_reloads_after_unlock(self):
        import _winapi
        page = self.root / 'main.qml'
        page.write_bytes(b'v1')
        stamp = page.stat().st_mtime_ns
        self.watcher.watch('demo', self.root, {})
        self.watcher._poll.stop()
        page.write_bytes(b'v2')
        os.utime(page, ns=(stamp, stamp))
        handle = _winapi.CreateFile(str(page), _winapi.FILE_GENERIC_READ, 0, 0,
                                    _winapi.OPEN_EXISTING, 0, 0)
        try:
            self.watcher.poll_now()
            self.assertFalse(self.watcher._pending)
        finally:
            _winapi.CloseHandle(handle)
        self.watcher.poll_now()
        QTest.qWait(80)
        self.assertEqual(self.events, [('demo', 'ui', ['main.qml'])])

    def test_multiple_directory_batches_and_scandir_fallback(self):
        for i in range(600):
            path = self.root / f'目录-{i:04}-{"a" * 40}.svg'
            path.touch()
            os.utime(path, (1700000000, 1700000000))
        page = self.root / '界面-🌙.qml'
        page.write_bytes(b'v1')
        before = snapshot_widget_tree(self.root)
        self.assertEqual(len(before), 601)
        with patch('app.widget_hot_reload._windows_entries', create=True, side_effect=OSError):
            self.assertEqual(snapshot_widget_tree(self.root, before), before)
            page.write_bytes(b'new')
            current = snapshot_widget_tree(self.root, before)
        self.assertEqual(current[page.name][1], 3)

    def test_nested_directory_rename_loop_and_delete(self):
        self.watcher.watch('demo', self.root, {})
        self.watcher._poll.stop()
        folder = self.root / 'new'
        (folder / 'nested').mkdir(parents=True)
        (folder / 'nested/page.qml').touch()
        link = folder / 'loop'
        if os.name == 'nt':
            import _winapi
            _winapi.CreateJunction(str(self.root), str(link))
        else:
            link.symlink_to(self.root, target_is_directory=True)
        self.watcher.poll_now()
        QTest.qWait(80)
        renamed = folder.rename(self.root / 'renamed')
        self.watcher.poll_now()
        QTest.qWait(80)
        (renamed / 'nested/page.qml').unlink()
        self.watcher.poll_now()
        QTest.qWait(80)
        a, b = 'new/nested/page.qml', 'renamed/nested/page.qml'
        self.assertEqual(self.events, [
            ('demo', 'ui', [a]), ('demo', 'ui', sorted([a, b])), ('demo', 'ui', [b]),
        ])
        self.assertEqual(self.watcher._watched['demo']['snapshot'], {})

    def test_churn_during_debounce_discards_transient_paths(self):
        (self.root / 'removed.qml').touch()
        self.watcher.watch('demo', self.root, {})
        self.watcher._poll.stop()
        (self.root / 'removed.qml').unlink()
        for index in range(40):
            path = self.root / f'scratch{index}.py'
            path.touch()
            self.watcher.poll_now()
            path.unlink()
        self.watcher.poll_now()
        self.assertEqual(self.watcher._watched['demo']['snapshot'], {})
        QTest.qWait(80)
        self.assertEqual(self.events, [('demo', 'ui', ['removed.qml'])])

    def test_prunes_outputs_before_descent_but_watches_declared_page(self):
        for name in ('node_modules', 'build', 'dist'):
            folder = self.root / name
            folder.mkdir()
            (folder / 'index.html').touch()
        with patch('app.widget_hot_reload._directory_entries', wraps=_directory_entries) as scan:
            snapshot = snapshot_widget_tree(self.root, entry={'page': 'dist/index.html'})
        self.assertEqual([Path(call.args[0]) for call in scan.call_args_list],
                         [self.root, self.root / 'dist'])
        self.assertEqual(list(snapshot), ['dist/index.html'])

    def test_manifest_scope_change_keeps_concurrent_edits_without_reloading_twice(self):
        (self.root / 'dist').mkdir()
        page = self.root / 'dist/index.html'
        page.touch()
        self.watcher.watch('demo', self.root, {})
        self.watcher._poll.stop()
        (self.root / 'worker.py').touch()
        self.watcher.refresh_baseline('demo', self.root, {'page': 'dist/index.html'})
        self.watcher.poll_now()
        QTest.qWait(80)
        page.write_bytes(b'edit')
        self.watcher.poll_now()
        QTest.qWait(80)
        self.watcher.refresh_baseline('demo', self.root, {})
        self.watcher.poll_now()
        QTest.qWait(80)
        self.assertEqual(self.events, [
            ('demo', 'full', ['worker.py']), ('demo', 'ui', ['dist/index.html']),
        ])

    def test_recent_assets_keep_their_digest_policy_when_siblings_move(self):
        with patch('app.widget_hot_reload.RECENT_ASSET_LIMIT', 1):
            for name in ('b.svg', 'c.svg'):
                (self.root / name).write_bytes(b'icon')
            before = snapshot_widget_tree(self.root)
            self.assertTrue(before['b.svg'][2])
            self.assertFalse(before['c.svg'][2])
            (self.root / 'a.svg').touch()
            inserted = snapshot_widget_tree(self.root, before)
            self.assertEqual(inserted['b.svg'], before['b.svg'])
            (self.root / 'a.svg').unlink()
            (self.root / 'b.svg').unlink()
            removed = snapshot_widget_tree(self.root, inserted)
            self.assertEqual(removed, {'c.svg': before['c.svg']})

    def test_transient_failures_preserve_previous_files_without_masking_other_edits(self):
        scripts = self.root / 'scripts'
        scripts.mkdir()
        worker = scripts / 'worker.py'
        page = self.root / 'page.qml'
        worker.write_bytes(b'v1')
        page.write_bytes(b'v1')
        before = snapshot_widget_tree(self.root)
        worker.write_bytes(b'updated')
        (self.root / 'new.js').touch()

        def deny_scripts(path):
            if Path(path) == scripts:
                raise PermissionError
            return _directory_entries(path)

        with patch('app.widget_hot_reload._directory_entries', deny_scripts), patch.object(Path, 'open', side_effect=PermissionError):
            blocked = snapshot_widget_tree(self.root, before)
        self.assertEqual(blocked, before)
        with patch('app.widget_hot_reload._directory_entries', deny_scripts):
            partial = snapshot_widget_tree(self.root, blocked)
        self.assertEqual(partial['scripts/worker.py'], before['scripts/worker.py'])
        self.assertIn('new.js', partial)
        recovered = snapshot_widget_tree(self.root, partial)
        self.assertNotEqual(recovered['scripts/worker.py'], before['scripts/worker.py'])
        self.assertEqual(recovered['page.qml'], before['page.qml'])

    def test_atomic_replace_during_read_never_publishes_mixed_metadata(self):
        page = self.root / 'main.qml'
        page.write_bytes(b'v1')
        before = snapshot_widget_tree(self.root)
        replacement = self.root / 'save.tmp'
        replacement.write_bytes(b'new version')
        original_open = Path.open

        def replace_then_open(path, *args, **kwargs):
            replacement.replace(page)
            return original_open(path, *args, **kwargs)

        with patch.object(Path, 'open', replace_then_open):
            self.assertEqual(snapshot_widget_tree(self.root, before), before)
        after = snapshot_widget_tree(self.root, before)
        self.assertEqual(after['main.qml'][1], len(b'new version'))

    def test_directory_link_is_never_traversed(self):
        widget = self.root / 'widget'
        widget.mkdir()
        external = self.root / 'external'
        external.mkdir()
        (external / 'outside.py').touch()
        link = widget / 'assets'
        if os.name == 'nt':
            import _winapi
            _winapi.CreateJunction(str(external), str(link))
        else:
            link.symlink_to(external, target_is_directory=True)
        self.assertEqual(snapshot_widget_tree(widget), {})

    def test_release_watcher_between_event_loops(self):
        # Isolate native timer destruction: a regression can abort the process.
        script = '''
import sys
from pathlib import Path
from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer
from app.widget_hot_reload import WidgetHotReloadWatcher

app = QCoreApplication([])
root = Path(sys.argv[1])
events = []
for i in range(3):
    watcher = WidgetHotReloadWatcher(debounce_ms=20)
    watcher.watch('demo', root, {})
    watcher.reloadTriggered.connect(lambda *args: events.append(args))
    (root / f'{i}.qml').touch()
    watcher.poll_now()
    loop = QEventLoop()
    QTimer.singleShot(100, loop.quit)
    loop.exec()
    watcher.close()
    del watcher
assert len(events) == 3, events
'''
        result = subprocess.run(
            [sys.executable, '-X', 'faulthandler', '-c', script, str(self.root)],
            cwd=ROOT, capture_output=True, text=True, timeout=15,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        self.assertEqual(result.returncode, 0, result.stderr)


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

        # Custom widget cannot be exported to overwrite inside app root or store directory, or non-.zip path.
        self.import_custom('safe-export', '1.0.0')
        with self.assertRaises(ValueError):
            self.manager.export_package('safe-export', self.manager.root / 'packages' / 'overwrite.zip')
        with self.assertRaises(ValueError):
            self.manager.export_package('safe-export', self.host.store.directory / 'profile-out.zip')
        with self.assertRaises(ValueError):
            self.manager.export_package('safe-export', ROOT / 'umeko-plugins' / 'evil.zip')
        with self.assertRaises(ValueError):
            self.manager.export_package('safe-export', self.path / 'not-a-zip.txt')
        # Agent cannot scaffold into app root or store directory (prevents built-in injection).
        self.assertFalse(control.execute({'operation': 'widgets.scaffold', 'arguments': {'path': str(ROOT / 'umeko-plugins' / 'injected-widget'), 'id': 'injected-widget'}})['ok'])
        self.assertFalse(control.execute({'operation': 'widgets.scaffold', 'arguments': {'path': str(self.host.store.directory / 'injected-widget'), 'id': 'injected-widget'}})['ok'])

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
        self.manager._hot_watcher.set_timings(poll_ms=25, debounce_ms=60, circuit_max=20)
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
        self.host.themeStyle = {'base': 'dark', 'colors': {}}
        self.host.config = {'theme': 'dark', 'fontFamily': 'Segoe UI'}
        call_box = {}
        host_port = urllib.request.urlparse(web_url).netloc
        path_prefix = '/' + web_url.split('/', 3)[3].rsplit('/web/index.html', 1)[0]

        def do_bridge_requests():
            with urllib.request.urlopen(web_url, timeout=5) as resp:
                call_box['html_headers'] = dict(resp.headers.items())
            with urllib.request.urlopen(base_url + '/_umeko/sdk.js', timeout=5) as resp:
                call_box['sdk_headers'] = dict(resp.headers.items())
                call_box['sdk_body'] = resp.read().decode('utf-8')
            # Nested relative sdk.js path also works (I5).
            with urllib.request.urlopen(base_url + '/web/_umeko/sdk.js', timeout=5) as resp:
                call_box['nested_sdk_ok'] = resp.status == 200
            with urllib.request.urlopen(base_url + '/_umeko/state', timeout=5) as resp:
                call_box['state'] = json.loads(resp.read().decode('utf-8'))
            # HEAD /_umeko/state and /_umeko/events must return empty body (B5).
            head_conn = http.client.HTTPConnection(host_port, timeout=5)
            head_conn.request('HEAD', path_prefix + '/_umeko/state')
            head_resp = head_conn.getresponse()
            call_box['head_state'] = (head_resp.status, head_resp.read())
            head_conn.close()

            # POST without X-Umeko-Bridge header -> 403 (B5).
            for label, hdrs in (
                ('missing_bridge', {'Content-Type': 'application/json'}),
                ('bad_origin', {'Content-Type': 'application/json', 'X-Umeko-Bridge': '1', 'Origin': 'https://evil.example'}),
                ('cross_site', {'Content-Type': 'application/json', 'X-Umeko-Bridge': '1', 'Sec-Fetch-Site': 'cross-site'}),
                ('bad_ctype', {'Content-Type': 'text/plain', 'X-Umeko-Bridge': '1'}),
            ):
                bad_req = urllib.request.Request(
                    base_url + '/_umeko/call',
                    data=json.dumps({'method': 'ping', 'arguments': {}}).encode('utf-8'),
                    headers=hdrs,
                    method='POST',
                )
                try:
                    urllib.request.urlopen(bad_req, timeout=5)
                    call_box[label] = 200
                except urllib.error.HTTPError as err:
                    call_box[label] = err.code

            # Wrong Host header (DNS rebinding defense) -> 403 (B5).
            rebind_conn = http.client.HTTPConnection(host_port, timeout=5)
            rebind_conn.putrequest('GET', path_prefix + '/_umeko/sdk.js', skip_host=True)
            rebind_conn.putheader('Host', 'attacker.example:80')
            rebind_conn.endheaders()
            rebind_resp = rebind_conn.getresponse()
            call_box['rebind_status'] = rebind_resp.status
            rebind_resp.read()
            rebind_conn.close()

            # Valid POST with X-Umeko-Bridge: 1 succeeds.
            req = urllib.request.Request(
                base_url + '/_umeko/call',
                data=json.dumps({'method': 'ping', 'arguments': {'note': 'from-html'}}).encode('utf-8'),
                headers={'Content-Type': 'application/json', 'X-Umeko-Bridge': '1'},
                method='POST',
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                call_box['call'] = json.loads(resp.read().decode('utf-8'))

        thread = threading.Thread(target=do_bridge_requests, daemon=True)
        thread.start()
        self.wait(lambda: not thread.is_alive(), message='HTML bridge HTTP call timed out')
        self.assertTrue(call_box['state']['ok'])
        self.assertEqual(call_box['state']['id'], 'html-demo')
        # I5: Built-in dark theme colors and monoFont are populated.
        self.assertEqual(call_box['state']['colors']['bg'], '#191c1b')
        self.assertEqual(call_box['state']['colors']['ink'], '#e7eae5')
        self.assertTrue(call_box['state']['theme']['monoFont'])
        self.assertTrue(call_box['nested_sdk_ok'])
        self.assertEqual(call_box['sdk_headers'].get('Referrer-Policy'), 'no-referrer')
        self.assertIn('X-Umeko-Bridge', call_box['sdk_body'])
        self.assertEqual(call_box['html_headers'].get('X-Frame-Options'), 'SAMEORIGIN')
        self.assertIn("object-src 'none'", call_box['html_headers'].get('Content-Security-Policy', ''))
        self.assertEqual(call_box['head_state'], (200, b''))
        self.assertEqual(call_box['missing_bridge'], 403)
        self.assertEqual(call_box['bad_origin'], 403)
        self.assertEqual(call_box['cross_site'], 403)
        self.assertEqual(call_box['bad_ctype'], 403)
        self.assertEqual(call_box['rebind_status'], 403)
        self.assertTrue(call_box['call']['ok'])
        self.assertEqual(call_box['call']['result']['tag'], 'html-v1')
        self.assertEqual(call_box['call']['result']['note'], 'from-html')

        # Invalid token, colon, trailing dot, and path traversal are rejected.
        for bad_url in (
            web_url.split('/web/')[0].rsplit('/', 1)[0] + '/wrong-token/web/index.html',
            base_url + '/web/index.html:stream',
            base_url + '/web/index.html.',
        ):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(bad_url, timeout=5)
            self.assertEqual(ctx.exception.code, 404)

        # Switching page type away from html revokes the web server token (B5).
        pkg = self.manager.path('html-demo')
        (pkg / 'qml').mkdir(exist_ok=True)
        (pkg / 'qml/Main.qml').write_text('import QtQuick\nItem { required property var sdk }\n', encoding='utf-8')
        mpath = pkg / 'manifest.json'
        mdata = json.loads(mpath.read_text(encoding='utf-8'))
        mdata['page'] = 'qml/Main.qml'
        mpath.write_text(json.dumps(mdata), encoding='utf-8')
        reloaded = self.manager.reload_widget('html-demo', mode='full')
        self.assertTrue(reloaded['ok'], reloaded)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(web_url, timeout=5)
        self.assertEqual(ctx.exception.code, 404)

    def test_hot_reload_version_edit_page_removal_privilege_escalation_sandbox_and_circuit_breaker(self):
        self.import_custom('guard-demo', '1.0.0')
        self.manager.setSessionEnabled('guard-demo', True)
        self.assertTrue(self.manager.openPage('guard-demo'))
        self.wait(lambda: self.manager.workers.get('guard-demo', {}).get('ready'))
        pkg = self.manager.path('guard-demo')
        mpath = pkg / 'manifest.json'
        orig_manifest = json.loads(mpath.read_text(encoding='utf-8'))

        # B3a: In-place hot-reload MUST reject version changes so packages/<id>/<version> stays consistent.
        bumped = {**orig_manifest, 'version': '2.0.0'}
        mpath.write_text(json.dumps(bumped), encoding='utf-8')
        res = self.manager.reload_widget('guard-demo', mode='full')
        self.assertFalse(res['ok'])
        self.assertIn('版本号', res['error'])
        self.assertEqual(self.manager.entries['guard-demo']['version'], '1.0.0')
        mpath.write_text(json.dumps(orig_manifest), encoding='utf-8')
        self.assertTrue(self.manager.reload_widget('guard-demo', mode='full')['ok'])

        # B3b: Removing 'page' while open cleanly closes the page without KeyError: 'page'.
        no_page = {k: v for k, v in orig_manifest.items() if k != 'page'}
        mpath.write_text(json.dumps(no_page), encoding='utf-8')
        res = self.manager.reload_widget('guard-demo', mode='full')
        self.assertTrue(res['ok'], res)
        self.assertEqual(self.manager.page, {})
        mpath.write_text(json.dumps(orig_manifest), encoding='utf-8')
        self.assertTrue(self.manager.reload_widget('guard-demo', mode='full')['ok'])

        # B4a: Escalating lifecycle (session -> application) or permissions during hot-reload auto-disables!
        escalated_lc = {**orig_manifest, 'lifecycle': 'application'}
        mpath.write_text(json.dumps(escalated_lc), encoding='utf-8')
        res = self.manager.reload_widget('guard-demo', mode='full')
        self.assertTrue(res['ok'], res)
        self.assertFalse(self.manager.enabled('guard-demo'))
        self.assertNotIn('guard-demo', self.manager.workers)

        # Re-enable, restore session lifecycle, then escalate permissions -> auto-disables!
        mpath.write_text(json.dumps(orig_manifest), encoding='utf-8')
        self.manager.setEnabled('guard-demo', True)
        self.assertTrue(self.manager.reload_widget('guard-demo', mode='full')['ok'])
        escalated_perm = {**orig_manifest, 'permissions': ['workspace.read', 'workspace.write']}
        mpath.write_text(json.dumps(escalated_perm), encoding='utf-8')
        res = self.manager.reload_widget('guard-demo', mode='full')
        self.assertTrue(res['ok'], res)
        self.assertFalse(self.manager.enabled('guard-demo'))

        # B4b: ZIP update that escalates permissions auto-disables even if previously enabled!
        mpath.write_text(json.dumps(orig_manifest), encoding='utf-8')
        self.manager.reload_widget('guard-demo', mode='full')
        self.manager.setEnabled('guard-demo', True)
        self.assertTrue(self.manager.enabled('guard-demo'))
        up_src = _make_custom_widget_dir(self.path / 'up-esc', 'guard-demo', '1.1.0')
        up_m = json.loads((up_src / 'manifest.json').read_text(encoding='utf-8'))
        up_m['permissions'] = ['workspace.read', 'process.execute']
        (up_src / 'manifest.json').write_text(json.dumps(up_m), encoding='utf-8')
        up_zip = self.path / 'guard-demo-1.1.0.zip'
        export_package(up_src, up_zip)
        self.assertTrue(self.manager.importZip(QUrl.fromLocalFile(str(up_zip)).toString()))
        self.wait(lambda: not self.manager.busy)
        self.assertFalse(self.manager.enabled('guard-demo'))

        # B4c + B2c: Windows sandbox gates Agent widgets.import, widgets.hotReload(True), reload with process.execute, and restricts export/scaffold to workspace!
        control = self.desktop_control()
        self.host.windowsSandbox = SimpleNamespace(state={'enabled': True})
        self.assertFalse(control.execute({'operation': 'widgets.import', 'arguments': {'path': str(up_zip)}})['ok'])
        self.assertFalse(control.execute({'operation': 'widgets.hotReload', 'arguments': {'id': 'guard-demo', 'enabled': True}})['ok'])
        self.assertTrue(control.execute({'operation': 'widgets.hotReload', 'arguments': {'id': 'guard-demo', 'enabled': False}})['ok'])
        self.assertFalse(control.execute({'operation': 'widgets.reload', 'arguments': {'id': 'guard-demo'}})['ok'])
        # Export/scaffold outside workspace rejected under Windows sandbox; inside workspace allowed!
        self.assertFalse(control.execute({'operation': 'widgets.export', 'arguments': {'id': 'guard-demo', 'path': str(self.path / 'outside-sb.zip')}})['ok'])
        self.assertFalse(control.execute({'operation': 'widgets.scaffold', 'arguments': {'path': str(self.path / 'outside-scaf'), 'id': 'sb-outside'}})['ok'])
        ws = Path(self.host._view.workspace)
        ok_exp = control.execute({'operation': 'widgets.export', 'arguments': {'id': 'guard-demo', 'path': str(ws / 'in-ws.zip')}})
        self.assertTrue(ok_exp['ok'], ok_exp)
        # B2: overwrite=False prevents second Agent export to same path.
        dup_exp = control.execute({'operation': 'widgets.export', 'arguments': {'id': 'guard-demo', 'path': str(ws / 'in-ws.zip')}})
        self.assertFalse(dup_exp['ok'])
        ok_scaf = control.execute({'operation': 'widgets.scaffold', 'arguments': {'path': str(ws / 'in-ws-scaf'), 'id': 'sb-inside'}})
        self.assertTrue(ok_scaf['ok'], ok_scaf)
        self.host.windowsSandbox = None

        # I3: Per-widget circuit breaker pauses watcher after >5 reloads in 5 seconds.
        self.import_custom('loop-demo', '1.0.0')
        self.manager._hot_watcher.set_timings(poll_ms=20, debounce_ms=25, circuit_max=5)
        self.assertTrue(self.manager.setHotReload('loop-demo', True))
        loop_pkg = self.manager.path('loop-demo')
        for idx in range(7):
            (loop_pkg / 'qml/SubBadge.qml').write_text(f'import QtQuick\nText {{ text: "loop-{idx}" }}\n', encoding='utf-8')
            self.manager._hot_watcher.poll_now()
            deadline = time.monotonic() + 0.2
            while time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
            if not self.manager.hot_reload_enabled('loop-demo'):
                break
        self.assertFalse(self.manager.hot_reload_enabled('loop-demo'))
        self.assertNotIn('loop-demo', self.manager._hot_watcher.watched_ids)
        self.assertIn('5 秒', self.manager.reload_status('loop-demo')['uiError'])

        # M2: openPage clears stale uiError and bumps revision.
        self.manager.setSessionEnabled('guard-demo', False)
        self.manager.setSessionEnabled('loop-demo', True)
        rev_before = self.manager.reload_status('loop-demo')['uiRevision']
        self.assertTrue(self.manager.openPage('loop-demo'))
        self.assertEqual(self.manager.reload_status('loop-demo')['uiError'], '')
        self.assertGreater(self.manager.reload_status('loop-demo')['uiRevision'], rev_before)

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
            'https://08.0.0.1/team/widgets.git',
            'https://100.100.100.200/latest/meta-data',
            'https://[::ffff:127.0.0.1]/team/widgets.git',
            'https://[::ffff:169.254.169.254]/team/widgets.git',
            'https://[2002:7f00:0001::1]/team/widgets.git',
            'https://%6cocalhost/team/widgets.git',
            'https://%31%32%37.0.0.1/team/widgets.git',
            'https://%31%36%39.254.169.254/team/widgets.git',
            'ssh://%2doProxyCommand=id/team/widgets.git',
            'ssh://example.org%20-oProxyCommand=id/team/widgets.git',
            'git@[fe80::1]:team/widgets.git',
            'git@[ff02::1]:team/widgets.git',
            'git@[::1]:team/widgets.git',
            'https://user:secret@widgets.example.org/team/widgets.git',
            'https://token@widgets.example.org/team/widgets.git',
            'ssh://user:pass@widgets.example.org/team/widgets.git',
            'https://example.org/team/widgets.git#main:../escape',
            'git@host;rm:team/widgets.git',
            '-oProxyCommand=id',
        ]
        for url in bad_urls:
            with self.subTest(url=url):
                with self.assertRaises(MarketError):
                    normalize_market_source(url)
        # B1: Percent-encoded host bypasses are also blocked directly in app.git_install.parse_git_source.
        for bad_git in (
            'https://%6cocalhost/team/widgets.git',
            'https://%31%32%37.0.0.1/team/widgets.git',
            'ssh://%2doProxyCommand=id/team/widgets.git',
            'ssh://example.org%20-oProxyCommand=id/team/widgets.git',
        ):
            with self.subTest(git_url=bad_git):
                with self.assertRaises(ValueError):
                    parse_git_source(bad_git)
        # B1: Valid bracketed public IPv6 SCP URL parses cleanly.
        ipv6_valid = normalize_market_source('git@[2001:db8::1]:team/widgets.git', 'IPv6 Repo')
        self.assertEqual(ipv6_valid['name'], 'IPv6 Repo')
        # B1: DNS resolution validation blocks rebinding to loopback / link-local / CGNAT metadata.
        for resolved_ip in ('127.0.0.1', '169.254.169.254', '100.100.100.200', '::1', '::ffff:127.0.0.1'):
            with self.subTest(resolved_ip=resolved_ip):
                fake_resolver = lambda h, p, ip=resolved_ip: [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, 0))]
                with self.assertRaises(MarketError):
                    _resolve_and_validate_market_host('rebind.example.org', resolver=fake_resolver)
        # Public IP passes DNS resolution check.
        _resolve_and_validate_market_host(
            'widgets.example.org',
            resolver=lambda h, p: [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 0))],
        )
        # B1: Custom market clones disable HTTP redirects.
        self.assertIn('http.followRedirects=false', git_command('git', self.base, ['fetch'], follow_redirects='false'))
        valid = normalize_market_source('https://widgets.example.org/team/umeko-widgets.git#main', 'My Repo')
        self.assertEqual(valid['name'], 'My Repo')
        self.assertEqual(valid['transport'], 'git')
        self.assertTrue(valid['id'].startswith('repo-'))

    def test_subdir_without_ref_source_id_persists_and_ipc_omits_raw_url(self):
        bare_mono, _ = self._create_bare_widget_repo('mono-repo', [('sub-widget', '1.0.0', 'sub-v1')], multi=True)
        mono_url = 'https://widgets.example.org/team/mono-repo.git'
        fetcher = lambda url, headers=None, destination=None: {'status': 200, 'headers': {'etag': '"e"'}, 'body': '[]'}
        catalog = MarketCatalog(
            self.profile, root=ROOT, fetcher=fetcher,
            git_fetcher=self._local_git_fetcher({mono_url: bare_mono}),
        )
        # I7: Source with subdir and NO ref must keep identical source_id across restarts!
        src, rows = catalog.add_source(mono_url + '#:widgets/sub-widget', 'Sub Only')
        self.assertEqual(src['ref'], '')
        self.assertEqual(src['subdir'], 'widgets/sub-widget')
        self.assertEqual([r['id'] for r in rows], ['sub-widget'])
        # I1: Public sources() omits raw 'url' and exposes only 'displayUrl'.
        for item in catalog.sources():
            self.assertNotIn('url', item)
            self.assertIn('displayUrl', item)
        reloaded = MarketCatalog(
            self.profile, root=ROOT, fetcher=fetcher,
            git_fetcher=self._local_git_fetcher({mono_url: bare_mono}),
        )
        reloaded_ids = [s['id'] for s in reloaded.sources()]
        self.assertIn(src['id'], reloaded_ids)
        # B1: DNS rebinding check runs before real clone_git_source when resolver returns loopback.
        bad_catalog = MarketCatalog(
            self.profile, root=ROOT, fetcher=fetcher,
            resolver=lambda h, p: [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('169.254.169.254', 0))],
        )
        with self.assertRaises(MarketError):
            bad_catalog.add_source('https://rebind.example.org/team/widgets.git')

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

            # 3) Enable hot-reload & edit relative SubBadge.qml -> live QML reload without worker restart (using safe trimComponentCache)!
            assert mgr.setHotReload("ui-live-demo", True)
            pkg = mgr.path("ui-live-demo")
            (pkg / "qml/SubBadge.qml").write_text('import QtQuick\nText { property string label: "card-v2"; text: label }\n', encoding="utf-8")
            wait(lambda: (item := find("liveDemoPage")) is not None and item.property("renderedSummary") == "card-v2|js-v1|rev=1",
                 "UI-only hot reload did not re-render updated SubBadge.qml")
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
                 and "card-v2|js-v1|fixed-rev=" in str(item.property("renderedSummary")),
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
