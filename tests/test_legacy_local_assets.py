import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from textwrap import dedent
from threading import Event, Lock
from time import monotonic, sleep
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QObject, Signal

from app.legacy_local_assets import scan_generation_assets
from app.local_capabilities import LocalCapabilities, library_root, request_assets
from app.local_library_migration import move_library
from app.local_generation_assets import ASR, IMAGE, TTS
from app.local_provider_deployment import DEFAULT_VOICE, LocalProviderDeployment, PROVIDERS
from app.windows_job import run_managed


class LegacyLocalAssetsTests(unittest.TestCase):
    def test_irodori_source_size_takes_precedence(self):
        from app.legacy_local_assets import _irodori

        with TemporaryDirectory() as directory:
            state = Path(directory)
            path = state / 'Irodori-TTS-v5-Small-ZH' / 'model.safetensors'
            path.parent.mkdir()
            rows = {'irodori-zh': {'source': {'bytes': 3}, 'downloadBytes': 1}}
            sources = {}
            path.write_bytes(b'x')
            _irodori(sources, state, rows)
            self.assertEqual(sources, {})
            path.write_bytes(b'abc')
            _irodori(sources, state, rows)
            self.assertEqual(sources['irodori-zh']['archive'], str(path))

    def remote_manager(self, directory, enabled=True):
        self.app = QCoreApplication.instance() or QCoreApplication([])

        class Host(QObject):
            jobDone = Signal(str, object)
            _closing = False

        host = Host()
        self.addCleanup(setattr, host, '_closing', True)
        host.store = SimpleNamespace(directory=Path(directory),
                                     data={'desktop': {'remoteWorkspaceEnabled': enabled}, 'providers': []})
        host.toast = Mock()
        host._models_busy = lambda provider_id=None: False
        manager = LocalCapabilities(host)
        manager._deployment = Mock()
        manager._deployment.startup_source.return_value = None
        manager._catalog_snapshot = lambda root: None
        manager._request = Mock(return_value={})
        manager.prepare = Mock(return_value={})
        host._job = lambda name, run: manager._complete(name, {'ok': True, 'value': run()})
        manager._rows = {
            'remote-engine-' + platform: {'capability': 'remote-engine', 'state': state, 'removable': True}
            for platform, state in [('linux-x64', 'missing'), ('linux-arm64', 'installed'),
                                    ('windows-x64', 'incomplete'), ('windows-arm64', 'unsupported')]
        }
        return manager

    def test_remote_startup_respects_toggle_queue_and_failed_downloads(self):
        with TemporaryDirectory() as directory:
            manager = self.remote_manager(directory, enabled=False)
            manager.remote_workspace_changed(True)  # A CLI host never starts background preparation.
            manager.start_automatic_assets()
            manager._advance_startup_assets()
            manager.prepare.assert_not_called()
            manager.remote_workspace_changed(True)
            manager._download_queue['other'] = 'download'
            manager._advance_startup_assets()
            manager.prepare.assert_not_called()
            manager._download_queue.clear()
            manager.prepare.side_effect = [OSError('offline'), {}]
            manager._advance_startup_assets()
            self.assertEqual(manager.downloads['failed'], {'remote-engine-linux-x64': 'offline'})
            manager.b.toast.emit.assert_not_called()
            manager._advance_startup_assets()
            manager._advance_startup_assets()
            self.assertEqual([call.args[0] for call in manager.prepare.call_args_list],
                             ['remote-engine-linux-x64', 'remote-engine-windows-x64'])
            manager._deployment.begin.assert_not_called()

    def test_remote_startup_stops_scheduling_when_disabled_during_transfer(self):
        with TemporaryDirectory() as directory:
            manager = self.remote_manager(directory)
            manager.start_automatic_assets()
            manager.prepare.side_effect = lambda *args, **kwargs: manager.remote_workspace_changed(False)
            manager._advance_startup_assets()
            manager._advance_startup_assets()
            manager.prepare.assert_called_once()
            self.assertFalse(manager.busy)

    def test_remote_removal_survives_restart_until_manual_reinstall(self):
        with TemporaryDirectory() as directory:
            key = 'remote-engine-linux-x64'
            manager = self.remote_manager(directory)
            manager._rows[key]['state'] = 'installed'
            manager.enqueue('remove', key)
            manager._request.assert_called_once_with(manager._root, 'remove', id=key)
            reopened = self.remote_manager(directory)
            reopened.start_automatic_assets()
            reopened._advance_startup_assets()
            self.assertEqual(reopened.prepare.call_args.args[0], 'remote-engine-windows-x64')
            reopened._rows[key]['state'] = 'installed'
            reopened.enqueue('download', key)
            self.assertNotIn(key, self.remote_manager(directory)._disabled_startup)

    def test_removals_are_queued_behind_active_download_and_respect_manual_uninstall(self):
        app = QCoreApplication.instance() or QCoreApplication([])

        class Host(QObject):
            jobDone = Signal(str, object)
            _closing = False

            def _job(self, name, run):
                self.jobDone.emit(name, {'ok': True, 'value': run()})

        with TemporaryDirectory() as directory:
            host = Host()
            host.store = SimpleNamespace(directory=Path(directory), data={'providers': []})
            host._models_busy = lambda provider_id=None: False
            manager = LocalCapabilities(host)
            try:
                manager._deployment = Mock()
                manager._deployment.uninstall.return_value = {'capability': 'speech-input'}
                manager._catalog_snapshot = lambda root: None
                manager._pending = ('local-capabilities:download', 'speech-output', 'download')
                manager._download_active = 'speech-output'
                manager.perform('uninstallProvider', 'speech-input')
                self.assertEqual(manager.downloads['removing'], ['speech-input'])
                manager._deployment.uninstall.assert_not_called()
                manager._finish_operation(manager._pending[0], {'ok': True, 'value': {}})
                manager._start_next_download()
                app.processEvents()
                manager._deployment.uninstall.assert_called_once_with('speech-input', owner=None)
                self.assertFalse(manager.busy)
                reopened = LocalCapabilities(host)
                reopened._catalog_snapshot = lambda root: None
                reopened.start_automatic_assets()
                self.assertEqual(reopened._startup_speech, [])
                reopened._set_startup_asset('speech-input', True)
                self.assertFalse(LocalCapabilities(host)._disabled_startup)
            finally:
                host._closing = True

    def test_move_waits_for_download_and_idle_then_updates_catalog_and_reclaims_space(self):
        app = QCoreApplication.instance() or QCoreApplication([])

        class Host(QObject):
            jobDone = Signal(str, object)
            _closing = False

            def _job(self, name, run):
                self.jobDone.emit(name, {'ok': True, 'value': run()})

        with TemporaryDirectory() as directory:
            host = Host()
            profile = Path(directory).resolve()
            host.store = SimpleNamespace(directory=profile, data={'providers': []})
            manager = LocalCapabilities(host)
            source = manager.default_root
            destination = profile / '新位置'
            relative = Path('engines/asr-engine/0.1.0/windows-x64/asr.exe')
            partial = Path('weights/asr-weights/0.1.0/.download-all-abc.part')
            for filename in (relative, partial, Path('notes.txt'), Path('weights/unrelated/file')):
                (source / filename).parent.mkdir(parents=True, exist_ok=True)
                (source / filename).write_bytes(b'keep')
            linked = relative.with_name('linked')
            os.link(source / relative, source / linked)

            def request(root, operation):
                return {'root': str(root), 'platform': 'windows-x64', 'assets': [
                    {'id': 'asr-engine', 'kind': 'engines', 'state': 'installed',
                     'paths': {'engine': str(root / relative)}},
                    {'id': 'asr-weights', 'kind': 'weights', 'state': 'missing'}]}

            manager._request = request
            manager._speech_deployment_idle = Mock(return_value=False)
            manager._pending = ('local-capabilities:download', 'speech-input', 'download')
            manager._download_active = 'speech-input'
            manager.moveRoot(str(destination))
            self.assertEqual(manager.migration['state'], 'waiting')
            manager._finish_operation(manager._pending[0], {'ok': True, 'value': {}})
            manager._advance_migration()
            self.assertFalse(destination.exists())
            manager._speech_deployment_idle.return_value = True
            manager._advance_migration()
            manager._speech_deployment_idle.return_value = False
            app.processEvents()
            self.assertEqual(manager.migration['state'], 'waiting-cleanup')
            self.assertEqual(manager.paths('asr-engine')['engine'], str(destination / relative))
            self.assertEqual(library_root(profile), destination)
            self.assertTrue((source / relative).is_file())
            manager._speech_deployment_idle.return_value = True
            manager._advance_migration()
            app.processEvents()
            self.assertFalse(manager.busy)
            self.assertEqual(manager.migration['state'], 'done')
            self.assertEqual(manager.migration['fraction'], 1)
            self.assertTrue((destination / relative).samefile(destination / linked))
            self.assertEqual((destination / partial).read_bytes(), b'keep')
            self.assertFalse((source / partial).exists())
            self.assertFalse((source / relative).exists())
            self.assertTrue((source / 'notes.txt').exists())
            self.assertTrue((source / 'weights/unrelated/file').exists())
            host._closing = True

    def test_move_rejects_nested_conflicting_and_full_destinations_and_rolls_back(self):
        with TemporaryDirectory() as directory:
            base = Path(directory).resolve()
            source = base / 'source'
            target = base / 'target'
            relative = Path('weights/asr-weights/model.onnx')
            (source / relative).parent.mkdir(parents=True)
            (source / relative).write_bytes(b'original')
            catalog = {'platform': 'windows-x64', 'assets': [
                {'id': 'asr-weights', 'kind': 'weights', 'state': 'installed'}]}
            activate = Mock(side_effect=PermissionError('cannot save'))

            def move(folder):
                move_library(source, folder, catalog, Mock(return_value=catalog), activate, Mock())

            for folder in (source, base, source / 'child'):
                with self.assertRaises(ValueError):
                    move(folder)
            (target / relative).parent.mkdir(parents=True)
            (target / relative).write_bytes(b'existing')
            with self.assertRaises(ValueError):
                move(target)
            self.assertEqual((target / relative).read_bytes(), b'existing')
            empty = base / 'new'
            with patch('app.local_library_migration.shutil.disk_usage', return_value=SimpleNamespace(free=1)):
                with self.assertRaisesRegex(ValueError, '空间不足'):
                    move(empty)
            activate.assert_not_called()
            with self.assertRaisesRegex(PermissionError, 'cannot save'):
                move(empty)
            self.assertFalse((empty / relative).exists())
            self.assertEqual((source / relative).read_bytes(), b'original')
            self.assertFalse(list(empty.glob('.umeko-migration-*')))

    def test_both_speech_providers_prepare_during_work_and_activate_when_idle(self):
        app = QCoreApplication.instance() or QCoreApplication([])

        class Host(QObject):
            jobDone = Signal(str, object)
            _closing = False

            def _job(self, name, run):
                self.jobDone.emit(name, {'ok': True, 'value': run()})

        with TemporaryDirectory() as directory:
            host = Host()
            host.store = SimpleNamespace(directory=Path(directory), data={'desktop': {'remoteWorkspaceEnabled': False}})
            record = SimpleNamespace(busy=True)
            host._pool = SimpleNamespace(records={'chat': record}, protected=lambda record: record.busy)
            host.voiceInput = SimpleNamespace(active=False)
            host.providerPlugins = SimpleNamespace(busy=set(), leases={})
            manager = LocalCapabilities(host)
            manager._catalog_snapshot = lambda root: None
            deployment = manager._deployment = Mock()
            deployment.prepare.side_effect = lambda capability, *_args, **_options: {
                'deployment': {'capability': capability}
            }
            deployment.begin.side_effect = lambda details, **_options: details['capability']
            deployment.finish.return_value = {}
            try:
                manager.start_automatic_assets()
                manager._advance_startup_assets()
                app.processEvents()
                self.assertIn('speech-input', manager.downloads['waiting'])
                self.assertNotIn('speech-output', manager.downloads['waiting'])
                deployment.begin.assert_not_called()
                self.assertFalse(manager.busy)

                details = {'capability': 'speech-input'}
                record.busy = False
                manager._advance_startup_assets()
                deployment.begin.assert_called_with(details, automatic=True)
                record.busy = True
                manager._provider_finished('speech-input', {})
                manager._advance_startup_assets()
                self.assertIn('speech-input', manager.downloads['waiting'])
                self.assertFalse(manager.busy)
                record.busy = False
                manager._advance_startup_assets()
                deployment.finish.assert_called_with('speech-input', details, automatic=True)
                self.assertFalse(manager.downloads['waiting'])
                self.assertFalse(manager.downloads['failed'])
            finally:
                host._closing = True

    def test_catalog_and_download_complete_with_output_still_open_in_another_process(self):
        child = dedent("""
            from pathlib import Path
            import sys
            import time

            release = Path(sys.argv[1])
            deadline = time.monotonic() + 12
            while not release.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            release.with_suffix('.' + sys.argv[2]).touch()
        """)
        helper = dedent("""
            import json
            import subprocess
            import sys

            request = json.load(sys.stdin)
            subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2], request['operation']],
                             stdin=subprocess.DEVNULL, stdout=sys.stdout, stderr=sys.stderr)
            print(json.dumps({'ok': True, 'result': request['operation']}))
        """)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            release = root / 'release'
            closed = [release.with_suffix('.list'), release.with_suffix('.download')]
            command = [sys.executable, '-c', helper, child, str(release)]
            try:
                with patch('app.local_capabilities.run_managed',
                           side_effect=lambda _command, **kwargs: run_managed(command, **kwargs)):
                    self.assertEqual(request_assets(root, root, 'list', binary=Path(sys.executable), timeout=5), 'list')
                self.assertFalse(closed[0].exists())
                popen = subprocess.Popen
                with patch('app.local_capabilities.subprocess.Popen',
                           side_effect=lambda _command, **kwargs: popen(command, **kwargs)):
                    self.assertEqual(request_assets(root, root, 'download', binary=Path(sys.executable), timeout=5,
                                                    on_progress=Mock()), 'download')
                self.assertFalse(closed[1].exists())
            finally:
                release.touch()
                deadline = monotonic() + 3
                while not all(path.exists() for path in closed) and monotonic() < deadline:
                    sleep(0.02)
            self.assertTrue(all(path.exists() for path in closed))

    def test_late_catalog_result_does_not_start_a_scan_after_shutdown(self):
        with TemporaryDirectory() as directory:
            manager = self.remote_manager(directory)
            name = 'local-capabilities:closed'
            manager._pending = (name, '', 'refresh')
            manager.b._closing = True
            with patch.object(manager, '_apply_catalog') as apply, patch.object(manager, '_scan_legacy_assets') as scan:
                manager._complete(name, {'ok': True, 'value': {'snapshot': {'root': directory}}})
                apply.assert_not_called()
                scan.assert_not_called()

    def test_worker_delivery_stops_before_qt_destroys_download_owner(self):
        from concurrent.futures import ThreadPoolExecutor
        from PySide6.QtTest import QSignalSpy
        from shiboken6 import delete, isValid
        from app.storage import Store

        self.app = QCoreApplication.instance() or QCoreApplication([])

        class Host(QObject):
            jobDone = Signal(str, object)
            _closing = False

        with TemporaryDirectory() as directory, ThreadPoolExecutor(1) as worker:
            host = Host()
            host.store = Store(Path(directory))
            host._local_capabilities = manager = LocalCapabilities(host)
            progress = QSignalSpy(manager.downloadEvents)
            completed = QSignalSpy(host.jobDone)
            token = 'local-capabilities:closing'
            manager._pending = (token, 'speech-input', 'installProvider')
            manager._cancel_transfer = Event()
            change = {'asr-engine': {'state': 'downloading', 'bytes': 4096}}
            worker.submit(manager._report_download, token, change).result(timeout=3)
            self.assertEqual(progress.count(), 1)

            host._closing = True
            manager.close()
            self.assertTrue(manager._cancel_transfer.is_set())
            delete(host)
            self.assertFalse(isValid(manager))
            self.assertFalse(isValid(host))
            # Future.result propagates errors from the reader and completion threads.
            worker.submit(manager._report_download, token, change).result(timeout=3)
            worker.submit(manager.deliver_job_result, token, {'ok': False, 'value': 'cancelled'}).result(timeout=3)
            self.assertEqual(progress.count(), 1)
            self.assertEqual(completed.count(), 0)

    def test_blocked_legacy_scan_does_not_block_catalog_or_later_refresh(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        from app.controller import Controller

        class Host(QObject):
            jobStarted = Signal(str)
            jobDone = Signal(str, object)
            _job = Controller._job
            _closing = False

        def wait_for(condition):
            deadline = monotonic() + 3
            while not condition() and monotonic() < deadline:
                app.processEvents()
                sleep(0.01)
            self.assertTrue(condition())

        entered = Event()
        release = Event()
        calls = []

        def scan(profile, plugins, accounts, snapshot):
            calls.append(snapshot['root'])
            if len(calls) == 1:
                entered.set()
                release.wait(10)
            return {'tts-engine': {'engine': f'fixture-{len(calls)}'}}

        with TemporaryDirectory() as directory, patch('app.local_capabilities.scan_generation_assets', scan):
            startup_log = Path(directory) / 'startup.log'
            diagnostic = Path(directory) / 'capabilities.log'
            self.enterContext(patch.dict('os.environ', {
                'UMEKO_DIAGNOSTICS': str(startup_log),
                'UMEKO_LOCAL_CAPABILITIES_DIAGNOSTICS': str(diagnostic),
            }))
            host = Host()
            host.store = SimpleNamespace(directory=Path(directory),
                                         data={'providers': [], 'multimodal': {}})
            host.providerPlugins = object()
            host._local_capabilities = manager = LocalCapabilities(host)
            request = Mock(side_effect=lambda root, operation: {
                'root': str(root), 'platform': 'windows-x64', 'assets': [
                    {'id': 'tts-engine', 'kind': 'engines', 'capability': 'speech-output', 'state': 'missing'}
                ]})
            manager._request = request
            try:
                wait_for(entered.is_set)
                self.assertFalse(manager.busy)
                self.assertEqual(manager._platform, 'windows-x64')
                self.assertEqual(len(manager.rows), 1)
                self.assertNotIn('legacyPaths', manager.rows[0])

                manager.refresh()
                wait_for(lambda: not manager.busy)
                self.assertEqual(request.call_count, 2)
                self.assertEqual(len(calls), 1)
                release.set()
                wait_for(lambda: 'legacyPaths' in manager.rows[0])
                self.assertEqual(manager.rows[0]['legacyPaths'], {'engine': 'fixture-2'})

                request.side_effect = None
                request.return_value = {'root': manager.root, 'platform': 'windows-x64', 'assets': [{}]}
                manager.refresh()
                wait_for(lambda: not manager.busy)
                self.assertIn('KeyError', manager.error)
                self.assertEqual(manager.rows[0]['id'], 'tts-engine')
                log = diagnostic.read_text(encoding='utf-8')
                self.assertIn('completion_failed type=KeyError', log)
                self.assertLess(log.index('job_done_emitted'), log.index('completion_received'))
                self.assertFalse(startup_log.exists())
            finally:
                release.set()
                host._closing = True

    def test_tts_prepares_default_and_downloads_other_voices_on_request(self):
        root = Path('/library')
        default = {'id': DEFAULT_VOICE, 'paths': {'voice': 'voices/narrator_female.refpack'},
                   'names': ['女声旁白', 'Female narrator']}
        optional = {'id': 'tts-mambo', 'paths': {'voice': 'voices/mambo.refpack'},
                    'names': ['曼波', 'Mambo']}
        package = {'version': '1', 'paths': {'package': 'provider.zip'}}
        assets = SimpleNamespace(b=None, prepare=Mock(), _request=Mock())
        deployment = LocalProviderDeployment(assets)
        for voice_id, expected in (('', default), ('tts-mambo', optional)):
            with self.subTest(voice=voice_id):
                assets.prepare.reset_mock()
                prepared = {'speech-output': [default], 'tts-mambo': [optional], 'provider-tts': [package]}
                assets.prepare.side_effect = lambda selector, root, publish: {'assets': prepared[selector]}
                result = deployment.prepare('speech-output', root, weight_id=voice_id)
                self.assertEqual(result['deployment']['voice'], Path(expected['paths']['voice']).stem)
                assets._request.assert_called_with(root, 'tts-view', id=expected['id'])
                selectors = [call.args[0] for call in assets.prepare.call_args_list]
                self.assertEqual(selectors, ['speech-output', *([voice_id] if voice_id else []), 'provider-tts'])

    def test_irodori_installs_chinese_by_default_and_japanese_on_request(self):
        root = Path('/library')
        rows = [{'id': 'irodori-' + name, 'capability': 'speech-irodori', 'state': 'installed',
                 'kind': 'engines' if name == 'engine' else 'weights'}
                for name in ('engine', 'tokenizer', 'codec', 'zh', 'ja')]
        rows[0].update(version='0.1.0', paths={'package': 'provider.zip'})
        rows.insert(-1, dict(rows[-1], id='irodori-sakiko', state='missing'))
        rows[-1].update(state='missing', source={'url': 'https://huggingface.co/fixture'})
        def request(_root, operation, **kw):
            if operation == 'list':
                return {'assets': rows}
            self.assertEqual((operation, kw['id']), ('download', 'irodori-ja'))
            return dict(rows[-1], state='installed')

        manager = SimpleNamespace(b=SimpleNamespace(_closing=False), _lock=Lock(), _request=Mock(side_effect=request))
        manager.prepare = LocalCapabilities.prepare.__get__(manager)
        deployment = manager._deployment = LocalProviderDeployment(manager)
        result = deployment.prepare('speech-irodori', root)
        self.assertEqual(result['deployment']['packagePath'], 'provider.zip')
        manager._request.assert_called_once_with(root, 'list')
        with patch('app.local_capabilities.system_proxy', return_value=''):
            manager.prepare('irodori-ja', root, publish=False)
        self.assertEqual(manager._request.call_args.kwargs['id'], 'irodori-ja')

    def test_prepares_assets_with_updater_routes_and_keeps_configured_routes_explicit(self):
        root = Path('/fixture-library')
        rows = [
            {'id': name, 'capability': 'image-q8', 'state': 'missing',
             'source': {'url': f'https://github.com/example/example/releases/download/v1/{name}.zip'}}
            for name in ('engine', 'weights')
        ]
        automatic_proxy = 'http://proxy.example.invalid:8080'

        def request(_root, operation, **arguments):
            if operation == 'list':
                return {'assets': rows}
            return {'id': arguments['id'], 'state': 'installed', 'downloadRoute': 'direct'}

        manager = SimpleNamespace(b=SimpleNamespace(_closing=False), _lock=Lock(), _request=Mock(side_effect=request))
        with patch('app.local_capabilities.system_proxy', return_value=automatic_proxy) as resolve:
            LocalCapabilities.prepare(manager, 'image-q8', root, publish=False)
            self.assertEqual([call.args[0] for call in resolve.call_args_list], [row['source']['url'] for row in rows])
            self.assertEqual([call.kwargs for call in manager._request.call_args_list[1:]], [
                {'id': 'engine', 'systemProxy': automatic_proxy, 'preferDirect': False},
                {'id': 'weights', 'systemProxy': automatic_proxy, 'preferDirect': True},
            ])
            resolve.reset_mock()
            manager._request.reset_mock()
            configured = Mock(return_value={'ok': True, 'proxy': '', 'caFile': '/fixture-ca.pem'})
            LocalCapabilities.prepare(manager, 'image-q8', root, route=configured, publish=False)
            resolve.assert_not_called()
            configured.assert_called_once_with(rows[0]['source']['url'])
            self.assertEqual([call.kwargs for call in manager._request.call_args_list[1:]], [
                {'id': row['id'], 'proxy': '', 'caFile': '/fixture-ca.pem'} for row in rows
            ])

    def test_old_assets_are_discovered_without_changing_the_new_install_root(self):
        for platform in ('macos-arm64', 'windows-x64'):
            with self.subTest(platform=platform):
                self.check_legacy_assets(platform)

    def check_legacy_assets(self, platform):
        class Host(QObject):
            jobDone = Signal(str, 'QVariantMap')
            _closing = True

        windows = platform == 'windows-x64'
        target_platform = 'windows-x86_64' if windows else platform
        suffix = '.exe' if windows else ''
        runtimes = ['sherpa-onnx-c-api.dll', 'onnxruntime.dll', 'onnxruntime_providers_shared.dll'] if windows else []
        with TemporaryDirectory() as directory:
            profile = Path(directory) / 'profile'
            profile.mkdir()
            plugins = profile / 'provider-plugins'
            accounts = [{'id': plugin, 'pluginId': plugin, 'pluginVersion': '0.1.0', 'accountLabel': 'Local'}
                        for plugin in (ASR, IMAGE, TTS)]

            def write(path, data='x'):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(data, encoding='ascii')
                return str(path)

            def package(account):
                return plugins / 'packages' / account['pluginId']

            for account in accounts:
                package(account).mkdir(parents=True)
            state = plugins / 'state'
            custom = Path(directory) / '旧语音权重'
            speech_engine = write(custom / ('umeko-local' + suffix))
            for name in ('voices/base-v2proplus.gsvpack', 'base/bert-zh-int8.gsvpack', 'base/symbols_v2.json',
                         'langs/lang-zh.gsvpack', 'langs/lang-en.gsvpack', 'langs/lang-ja.gsvpack'):
                write(custom / name)
            voice = write(custom / 'voices/narrator_female.refpack')
            optional_voice = write(custom / 'voices/mambo.gsvpack')
            asr = profile / 'model-assets' / ASR
            revision = 'a' * 64
            write(asr / 'weights.txt', revision)
            asr_weights = asr / 'weights' / revision
            write(asr_weights / 'encoder.onnx')
            write(plugins / 'packages' / ASR / 'assets.json', json.dumps({
                'engineVersion': '0.1.0', 'weightsRelease': 'asr-weights-v0.1.0',
                'engines': {target_platform: {'executable': 'haidass-asr' + suffix, 'executableBytes': 1,
                                               'runtimes': runtimes, 'archive': 'asr.zip', 'archiveBytes': 1}},
                'weights': {'modelId': 'asr', 'files': {'encoder.onnx': {'bytes': 1}}},
            }))
            asr_engine = write(state / ASR / 'engine-0.1.0' / ('haidass-asr' + suffix))
            for runtime in runtimes:
                write(Path(asr_engine).parent / runtime)
            write(plugins / 'packages' / IMAGE / 'assets.json', json.dumps({
                'engines': {target_platform: {'name': 'haidass-infer' + suffix}},
                'weights': [{'model': 'haidass-q8.himg', 'modelBytes': 1,
                             'archive': 'haidass-q8.zip', 'archiveBytes': 1}],
            }))
            image_model = write(state / IMAGE / 'weights-v0.1.0-q8/haidass-q8.himg')
            image_engine = write(plugins / 'packages' / IMAGE / 'engines' / target_platform / ('haidass-infer' + suffix))
            expected = {
                'asr-engine': {'engine': asr_engine}, 'asr-weights': {'models': str(asr_weights)},
                'image-q8-engine': {'engine': image_engine}, 'image-q8-main': {'model': image_model},
                'tts-engine': {'engine': speech_engine}, 'tts-shared': {'models': str(custom)},
                'tts-narrator-female': {'voice': voice}, 'tts-mambo': {'voice': optional_voice},
            }
            host = Host()
            host.store = SimpleNamespace(directory=profile, data={'providers': accounts, 'multimodal': {
                spec.kind: {'providerId': spec.plugin, 'model': spec.model, 'toolEnabled': True,
                            'voiceInputEnabled': True} for spec in PROVIDERS.values() if spec.plugin in (TTS, ASR, IMAGE)}})
            host.providerPlugins = SimpleNamespace(_package_path=package, _state_path=lambda identifier: state / identifier,
                                                   _secrets=lambda identifier: {'local_tts_paths': {
                                                       'model_directory': '"' + str(custom) + '"',
                                                   }} if identifier == TTS else {},
                                                   bundled=SimpleNamespace(_load=lambda: None, catalog={}, index=None))
            manager = LocalCapabilities(host)
            target = Path(directory) / 'new-library'
            calls = []

            def request(root, operation, **arguments):
                calls.append((root, operation, arguments))
                return {'root': str(root), 'platform': platform, 'assets': [
                    {'id': name, 'capability': {'asr': 'speech-input', 'tts': 'speech-output',
                                               'image': 'image-q8'}[name.split('-')[0]],
                     'kind': 'engines' if name.endswith('-engine') else 'weights', 'state': 'missing',
                     'source': {'url': f'https://github.com/example/example/releases/download/v1/{name}.zip'}}
                    for name in expected]}

            manager._request = request
            snapshot = manager._catalog_snapshot(target)
            manager._apply_catalog(snapshot, target)
            host._closing = False
            manager._finish_legacy_scan(scan_generation_assets(profile, host.providerPlugins, accounts, snapshot))
            self.assertEqual({row['id']: row['legacyPaths'] for row in manager.rows}, expected)
            updated = {**snapshot, 'assets': [
                dict(row, version='0.5.0' if row['kind'] == 'engines' else '0.2.0')
                if row['capability'] == 'image-q8' else row for row in snapshot['assets']
            ]}
            self.assertEqual(scan_generation_assets(profile, host.providerPlugins, accounts, updated),
                             {identifier: paths for identifier, paths in expected.items()
                              if not identifier.startswith('image-q8-')})
            self.assertEqual({row['id']: row['state'] for row in manager.providerRows}, {
                'speech-irodori-service': 'missing', 'speech-irodori': 'unsupported', 'speech-input': 'legacy', 'speech-output': 'legacy', 'speech-qwen3': 'unsupported', 'image-q8': 'legacy', 'image-bf16': 'unsupported',
            })
            self.assertFalse(any(row['removable'] for row in manager.providerRows))
            providers = {row['id']: row for row in manager.providerRows}
            self.assertTrue(providers['speech-irodori']['recommended'])
            self.assertFalse(providers['speech-irodori-service']['recommended'])
            self.assertFalse(providers['speech-irodori-service']['available'])
            self.assertEqual(calls, [(target, 'list', {})])
            self.assertFalse(target.exists())
            with patch('app.local_capabilities.system_proxy', return_value=''):
                manager.prepare('tts-shared', target, publish=False)
            self.assertEqual(calls[-1], (target, 'download', {'id': 'tts-shared', 'systemProxy': '', 'preferDirect': False}))
            self.assertTrue(Path(voice).is_file())
            self.assertEqual(host.store.data['multimodal']['speech']['providerId'], TTS)
            if windows:
                (Path(asr_engine).parent / 'onnxruntime.dll').unlink()
                manager._finish_legacy_scan(scan_generation_assets(profile, host.providerPlugins, accounts, snapshot))
                rescanned = {row['id']: row for row in manager.rows}
                self.assertNotIn('legacyPaths', rescanned['asr-engine'])
                self.assertEqual(rescanned['asr-weights']['legacyPaths'], {'models': str(asr_weights)})
            host._closing = True

    def test_remove_legacy_asset_only_deletes_owned_files_and_tts_can_upgrade(self):
        from app.legacy_local_assets import TTS_SHARED_FILES, remove_legacy_asset

        with TemporaryDirectory() as directory:
            profile = Path(directory) / 'profile'
            legacy_dir = profile / 'provider-plugins' / 'state' / TTS / 'runtime-v0.1.0'
            for rel in TTS_SHARED_FILES:
                p = legacy_dir / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b'shared')
            engine = legacy_dir / 'umeko-local'
            engine.write_bytes(b'old-engine')
            voice = legacy_dir / 'voices' / 'narrator_female.refpack'
            voice.write_bytes(b'voice-data')

            removed_engine = remove_legacy_asset('tts-engine', {'engine': str(engine)}, profile=profile)
            self.assertEqual(removed_engine, 1)
            self.assertFalse(engine.exists())
            self.assertTrue(voice.is_file())

            removed_shared = remove_legacy_asset('tts-shared', {'models': str(legacy_dir)}, profile=profile)
            self.assertEqual(removed_shared, len(TTS_SHARED_FILES))
            for rel in TTS_SHARED_FILES:
                self.assertFalse((legacy_dir / rel).exists())
            # Sibling unmigrated voice must stay intact
            self.assertTrue(voice.is_file())

            removed_voice = remove_legacy_asset('tts-narrator-female', {'voice': str(voice)}, profile=profile)
            self.assertEqual(removed_voice, 1)
            self.assertFalse(voice.exists())

            # Legacy TTS 0.1.0 can upgrade when catalog has provider-tts 0.2.0
            self.assertTrue(LocalProviderDeployment.can_upgrade(
                'speech-output', {'pluginId': TTS, 'pluginVersion': '0.1.0'}, '0.2.0'))
            self.assertFalse(LocalProviderDeployment.can_upgrade(
                'speech-output', {'pluginId': TTS, 'pluginVersion': '0.2.0'}, '0.2.0'))

    @unittest.skipUnless(os.name == 'nt', 'Windows sharing semantics are required')
    def test_remove_legacy_asset_rolls_back_when_a_second_owned_file_is_locked(self):
        """A sharing violation must leave every owned file in its live location."""
        import ctypes
        from ctypes import wintypes
        from app.capability_errors import NativeCapabilityError
        from app.legacy_local_assets import ASR_WINDOWS_RUNTIMES, remove_legacy_asset

        with TemporaryDirectory() as directory:
            profile = Path(directory) / 'profile'
            folder = profile / 'provider-plugins' / 'state' / ASR / 'engine-v1'
            folder.mkdir(parents=True)
            engine = folder / 'sherpa-onnx-c-api.dll'
            engine.write_bytes(b'engine')
            locked = folder / ASR_WINDOWS_RUNTIMES[0]
            locked.write_bytes(b'locked')
            sibling = folder / 'unrelated.bin'
            sibling.write_bytes(b'keep')
            for name in ASR_WINDOWS_RUNTIMES[1:]:
                (folder / name).write_bytes(b'runtime')

            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                           wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                           wintypes.HANDLE)
            kernel.CreateFileW.restype = wintypes.HANDLE
            kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
            handle = kernel.CreateFileW(str(locked), 0xC0000000, 0, None, 3, 0x80, None)
            self.assertNotEqual(handle, wintypes.HANDLE(-1).value)
            try:
                with self.assertRaises(NativeCapabilityError) as raised:
                    remove_legacy_asset('asr-engine', {'engine': str(engine)}, profile=profile)
                self.assertEqual(raised.exception.code, 'in_use')
                self.assertTrue(engine.is_file())
                self.assertTrue(locked.is_file())
                self.assertEqual(sibling.read_bytes(), b'keep')
            finally:
                kernel.CloseHandle(handle)

    def test_legacy_acl_failure_and_failed_restore_preserve_staging(self):
        from app.legacy_local_assets import _stage_owned_files, NativeCapabilityError
        with TemporaryDirectory() as directory:
            first, second = (Path(directory) / name for name in ('one', 'two'))
            first.write_bytes(b'keep')
            second.write_bytes(b'locked')
            replace = os.replace
            def deny(source, dest):
                if source == second or dest == first:
                    raise PermissionError('ACL denied')
                replace(source, dest)
            with patch('app.legacy_local_assets.os.replace', side_effect=deny):
                with self.assertRaises(NativeCapabilityError) as error:
                    _stage_owned_files([second])
                self.assertEqual(error.exception.code, 'permission_denied')
                with self.assertRaises(NativeCapabilityError) as error:
                    _stage_owned_files([first, second])
                self.assertEqual(error.exception.code, 'rollback_failed')
            self.assertEqual(next(Path(directory).glob('.umeko-legacy-trash-*/0')).read_bytes(), b'keep')

    def test_remove_legacy_asset_reports_cleanup_pending_after_successful_stage(self):
        from app.legacy_local_assets import remove_legacy_asset

        with TemporaryDirectory() as directory:
            profile = Path(directory) / 'profile'
            voice = profile / 'legacy' / 'voice.refpack'
            voice.parent.mkdir(parents=True)
            voice.write_bytes(b'voice')
            with patch('app.legacy_local_assets.shutil.rmtree', side_effect=OSError('locked')):
                result = remove_legacy_asset('tts-narrator-female', {'voice': str(voice)}, profile=profile)
            self.assertTrue(result['cleanupPending'])
            self.assertFalse(voice.exists())
            import json
            from app import legacy_local_assets as legacy
            index = profile / 'legacy-trash-pending.json'
            stage, = map(Path, json.loads(index.read_text()))
            legacy._pending_cleanup.clear()
            keep = profile / 'keep'
            keep.mkdir()
            redirected = profile / '.umeko-legacy-trash-link'
            paths = [str(stage), str(keep), str(redirected)]
            index.write_text(json.dumps(paths))
            redirected.mkdir()
            original = legacy._redirected
            with patch.object(legacy, '_redirected', lambda p: p == redirected or original(p)):
                legacy.scan_generation_assets(profile, None, [], {'platform': 'windows-x64', 'assets': []})
            self.assertFalse(stage.exists())
            self.assertFalse(index.exists())
            self.assertTrue(keep.exists() and redirected.exists())

    def test_remote_engine_paths_reports_installed_platforms(self):
        class Host(QObject):
            jobDone = Signal(str, object)
            _closing = True

        with TemporaryDirectory() as directory:
            host = Host()
            host.store = SimpleNamespace(directory=Path(directory), data={'providers': []})
            manager = LocalCapabilities(host)
            manager._rows = {
                'remote-engine-linux-x64': {'id': 'remote-engine-linux-x64', 'state': 'installed',
                                            'paths': {'asset': '/lib/linux.tar.gz'}},
                'remote-engine-windows-x64': {'id': 'remote-engine-windows-x64', 'state': 'missing'},
            }
            self.assertEqual(manager.remote_engine_paths(), {'linux-x64': '/lib/linux.tar.gz'})
