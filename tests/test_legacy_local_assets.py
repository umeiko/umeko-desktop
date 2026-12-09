import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from PySide6.QtCore import QObject, Signal

from app.local_capabilities import LocalCapabilities
from app.local_generation_assets import ASR, IMAGE, TTS
from app.local_provider_deployment import DEFAULT_VOICE, LocalProviderDeployment, PROVIDERS


class LegacyLocalAssetsTests(unittest.TestCase):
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
                     'kind': 'engines' if name.endswith('-engine') else 'weights', 'state': 'missing'}
                    for name in expected]}

            manager._request = request
            snapshot = manager._catalog_snapshot(target)
            manager._rows = {row['id']: row for row in snapshot['assets']}
            self.assertEqual({row['id']: row['legacyPaths'] for row in snapshot['assets']}, expected)
            self.assertEqual({row['state'] for row in manager.providerRows}, {'legacy'})
            self.assertFalse(any(row['removable'] for row in manager.providerRows))
            self.assertEqual(calls, [(target, 'list', {})])
            self.assertFalse(target.exists())
            manager.prepare('tts-shared', target, publish=False)
            self.assertEqual(calls[-1], (target, 'download', {'id': 'tts-shared'}))
            self.assertTrue(Path(voice).is_file())
            self.assertEqual(host.store.data['multimodal']['speech']['providerId'], TTS)
            if windows:
                (Path(asr_engine).parent / 'onnxruntime.dll').unlink()
                rescanned = {row['id']: row for row in manager._catalog_snapshot(target)['assets']}
                self.assertNotIn('legacyPaths', rescanned['asr-engine'])
                self.assertEqual(rescanned['asr-weights']['legacyPaths'], {'models': str(asr_weights)})
