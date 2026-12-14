import json
from pathlib import Path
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
from app.local_capabilities import LocalCapabilities, request_assets
from app.local_generation_assets import ASR, IMAGE, TTS
from app.local_provider_deployment import DEFAULT_VOICE, LocalProviderDeployment, PROVIDERS
from app.windows_job import run_managed


class LegacyLocalAssetsTests(unittest.TestCase):
    def test_both_speech_providers_prepare_during_work_and_activate_when_idle(self):
        app = QCoreApplication.instance() or QCoreApplication([])

        class Host(QObject):
            jobDone = Signal(str, object)
            _closing = False

            def _job(self, name, run):
                self.jobDone.emit(name, {'ok': True, 'value': run()})

        with TemporaryDirectory() as directory:
            host = Host()
            host.store = SimpleNamespace(directory=Path(directory))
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
                manager.start_automatic_speech()
                for capability in ('speech-input', 'speech-output'):
                    manager._advance_startup_speech()
                    app.processEvents()
                    self.assertIn(capability, manager.downloads['waiting'])
                deployment.begin.assert_not_called()
                self.assertFalse(manager.busy)

                for capability in ('speech-input', 'speech-output'):
                    details = {'capability': capability}
                    record.busy = False
                    manager._advance_startup_speech()
                    deployment.begin.assert_called_with(details, automatic=True)
                    record.busy = True
                    manager._provider_finished(capability, {})
                    manager._advance_startup_speech()
                    self.assertIn(capability, manager.downloads['waiting'])
                    self.assertFalse(manager.busy)
                    record.busy = False
                    manager._advance_startup_speech()
                    deployment.finish.assert_called_with(capability, details, automatic=True)
                self.assertFalse(manager.downloads['waiting'])
                self.assertFalse(manager.downloads['failed'])
            finally:
                host._closing = True

    def test_catalog_completes_with_its_output_still_open_in_another_process(self):
        child = dedent("""
            from pathlib import Path
            import sys
            import time

            release = Path(sys.argv[1])
            deadline = time.monotonic() + 12
            while not release.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            release.with_suffix('.closed').touch()
        """)
        helper = dedent("""
            import json
            import subprocess
            import sys

            request = json.load(sys.stdin)
            subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]],
                             stdin=subprocess.DEVNULL, stdout=sys.stdout, stderr=sys.stderr)
            print(json.dumps({'ok': True, 'result': request['operation']}))
        """)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            release = root / 'release'
            closed = release.with_suffix('.closed')
            command = [sys.executable, '-c', helper, child, str(release)]
            try:
                with patch('app.local_capabilities.run_managed',
                           side_effect=lambda _command, **kwargs: run_managed(command, **kwargs)):
                    self.assertEqual(request_assets(root, root, 'list', binary=Path(sys.executable), timeout=5), 'list')
                self.assertFalse(closed.exists())
            finally:
                release.touch()
                deadline = monotonic() + 3
                while not closed.exists() and monotonic() < deadline:
                    sleep(0.02)
            self.assertTrue(closed.exists())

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
            manager = LocalCapabilities(host)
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

        manager = SimpleNamespace(_lock=Lock(), _request=Mock(side_effect=request))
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
                            'voiceInputEnabled': True} for spec in PROVIDERS.values()}})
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
                'speech-input': 'legacy', 'speech-output': 'legacy', 'image-q8': 'legacy', 'image-bf16': 'unsupported',
            })
            self.assertFalse(any(row['removable'] for row in manager.providerRows))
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
