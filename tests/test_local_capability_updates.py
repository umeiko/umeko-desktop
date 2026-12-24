"""Checking, staging, and activating compatible local capability updates."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import ANY, Mock, patch

from PySide6.QtCore import QCoreApplication, QObject, Signal

from app.local_capabilities import LocalCapabilities
from app.local_capability_updates import available, read_pins
from app.multimodal_settings import QWEN_TTS


KEY = 'qwen3-tts-engine'
GROUP = 'speech-qwen3'
PIN = dict(platform='macos-arm64', url='https://github.com/Haidass/Haidass_rs/releases/download/umeko-provider/q.zip',
           version='0.2.0', bytes=45000, sha256='a' * 64)


def asset(key=KEY, version='0.1.0', state='installed'):
    return dict(id=key, capability=GROUP, version=version, names=[key, key], state=state,
                kind='engines' if key == KEY else 'weights', source=dict(bytes=40000), paths={})


class Host(QObject):
    jobDone = Signal(str, object)
    _closing = False


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.app = QCoreApplication.instance() or QCoreApplication([])
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.account = dict(id='my-voice', pluginId=QWEN_TTS, pluginVersion='0.1.0', localCapability=GROUP,
                            accountLabel='offline', name='My speaker')
        self.host = host = Host()
        self.addCleanup(setattr, host, '_closing', True)
        cfg = dict(providerId='my-voice', model='old-model', toolEnabled=False, voice='clone_personal')
        host.store = SimpleNamespace(directory=self.root, data=dict(desktop={}, providers=[self.account],
            multimodal={kind: cfg.copy() for kind in ('speech', 'image', 'transcription')}))
        host.voiceInput = SimpleNamespace(active_provider='')
        host.providerPlugins = Mock()
        host.providerPlugins.local_activity.return_value = ''
        host.providerPlugins._account_in_use.return_value = False
        host.providerPlugins.bundled.catalog.get.return_value = None
        host.toast = Mock()
        self.manager = manager = LocalCapabilities(host)
        manager._scan_legacy_assets = Mock()
        manager._rows = {KEY: asset(), 'optional': asset('optional', state='missing')}
        manager._catalog_snapshot = lambda root: None
        host._job = lambda name, run: manager._complete(name, {'ok': True, 'value': run()})
        self.new = asset(version='0.2.0')
        self.new['paths'] = {'package': str(self.root / 'provider.zip')}
        manager.prepare = Mock(return_value={'assets': [self.new]})
        self.snapshot = [self.new]
        manager._request = Mock(side_effect=lambda root, op, **kw: {
            'check-updates': {'updates': {KEY: PIN, 'optional': PIN}},
            'verify': self.new,
            'list': {'root': str(root), 'platform': 'macos-arm64', 'assets': self.snapshot}
        }[op])

    def check(self):
        with patch('app.local_capabilities.system_proxy', return_value=''):
            self.manager.checkUpdates()
        self.assertTrue(self.manager.updatesChecked, self.manager.error)

    def test_check_has_no_side_effects_update_reuses_the_disabled_account_and_persists_only_installed_assets(self):
        m = self.manager
        self.check()
        self.assertEqual(set(m.availableUpdates[GROUP]), {KEY})
        self.assertEqual(m._rows[KEY]['version'], '0.1.0')
        self.assertFalse(m.config_file.exists())
        m.prepare.assert_not_called()
        self.host.providerPlugins._import_zip.side_effect = lambda *a, **kw: self.account.update(
            pluginVersion=kw['expected'][1]) or self.account['id']
        m.perform('update', GROUP)
        self.assertFalse(m.error)
        self.assertEqual(read_pins(m.config_file), {KEY: PIN})
        self.assertEqual(m.availableUpdates, {})
        self.assertEqual(m.prepare.call_count, 1)
        self.assertEqual(m.prepare.call_args.args[0], KEY)
        self.assertEqual([args.args[1] for args in m._request.call_args_list], ['check-updates', 'verify', 'list'])
        self.assertEqual(self.host.providerPlugins._import_zip.call_args.kwargs['upgrade_account'], 'my-voice')
        self.host.providerPlugins.login.assert_not_called()
        self.assertFalse(self.host.store.data['multimodal']['speech']['toolEnabled'])
        self.assertEqual(self.host.store.data['multimodal']['speech']['voice'], 'clone_personal')

    def test_component_update_leaves_other_pending_weights_and_account_in_place(self):
        m = self.manager
        weight = asset('qwen3-tts-base')
        m._rows[weight['id']] = weight
        self.snapshot.append(weight)
        self.check()
        m._online[weight['id']] = {**PIN, 'version': '0.3.0'}
        self.assertEqual(set(m.availableUpdates[GROUP]), {KEY, weight['id']})
        self.host.providerPlugins._import_zip.side_effect = lambda *a, **kw: self.account.update(
            pluginVersion=kw['expected'][1]) or self.account['id']
        m.perform('update', KEY)
        self.assertFalse(m.error, m.error)
        self.assertEqual(m.prepare.call_count, 1)
        self.assertEqual(m.prepare.call_args.args[0], KEY)
        self.assertEqual(m.prepare.call_args.kwargs['pins'], {KEY: PIN})
        self.assertEqual(read_pins(m.config_file), {KEY: PIN})
        self.assertEqual(set(m.availableUpdates[GROUP]), {weight['id']})
        self.assertEqual(self.account['pluginVersion'], '0.2.0')
        self.host.providerPlugins.pause_local.assert_called_once_with(('my-voice',), owner=ANY)
        m.perform('update', KEY)
        self.assertIn('已变化', m.error)
        self.assertEqual(m.prepare.call_count, 1)

    def test_bad_zip_and_interrupted_download_leave_active_config_unchanged(self):
        m = self.manager
        self.check()
        m.prepare.side_effect = ValueError('interrupted')
        m.perform('update', GROUP)
        self.assertIn('interrupted', m.error)
        self.host.providerPlugins._import_zip.assert_not_called()
        self.assertFalse(m.config_file.exists())
        m.prepare.side_effect = None
        self.host.providerPlugins._import_zip.return_value = ''
        self.host.providerPlugins.importError = {'message': 'bad ZIP'}
        m.perform('update', GROUP)
        self.assertIn('bad ZIP', m.error)
        self.assertEqual(read_pins(m.config_file), {})
        self.assertEqual(m._rows[KEY]['version'], '0.1.0')
        self.assertIn(GROUP, m.availableUpdates)
        self.assertEqual(self.host.providerPlugins.resume_local.call_count, 2)

    def test_installed_account_is_detected_offline_even_without_cached_zip(self):
        m = self.manager
        m._rows[KEY] = asset(version='0.2.0', state='missing')
        m._request.side_effect = ValueError('offline')
        with patch('app.local_capabilities.system_proxy', return_value=''):
            m.checkUpdates()
        self.assertFalse(m.updatesChecked)
        self.assertEqual(m.error, 'offline')
        self.assertEqual(m.availableUpdates[GROUP][KEY]['current'], '0.1.0')
        self.account['pluginVersion'] = '0.3.0'
        self.assertEqual(m.availableUpdates, {})

    def test_active_speech_is_never_interrupted(self):
        self.check()
        self.host.voiceInput.active_provider = self.account['id']
        for target in (GROUP, KEY):
            self.manager.perform('update', target)
            self.assertIn('正在使用', self.manager.error)
        self.manager.prepare.assert_not_called()
        self.host.providerPlugins.pause_local.assert_not_called()

    def previous_install(self):
        row = asset(version='0.2.0', state='missing')
        row.update(previousPaths={'0.1.0': {'package': str(self.root / 'old.zip')}},
                   previousInstalls={'0.1.0': dict(directory=str(self.root), state='installed', bytes=11000)})
        self.manager._rows[KEY] = row
        self.host.openChatboxPath = Mock()
        self.host._models_busy = lambda provider_id=None: False
        self.host.providerPlugins._account_in_use.return_value = False
        self.manager._request.side_effect = None
        self.manager._request.return_value = {}

    def test_available_update_preserves_actions_on_installed_version(self):
        self.previous_install()
        m = self.manager
        view = next(item for item in m.displayAssets if item['id'] == KEY)
        self.assertEqual((view['installedVersion'], view['installedBytes']), ('0.1.0', 11000))
        self.assertTrue(view['removable'] and view['canVerify'])
        self.assertEqual(m.availableUpdates[GROUP][KEY]['version'], '0.2.0')
        self.assertEqual(m._rows[KEY]['state'], 'missing')
        m.openAssetDirectory(KEY)
        self.host.openChatboxPath.assert_called_once_with(str(self.root.resolve()), False)
        for action in ('verify', 'remove'):
            m.perform(action, KEY)
            self.assertFalse(m.error, m.error)
            m._request.assert_called_with(m._root, action, id=KEY, installedVersion='0.1.0')

    def test_queued_removal_cannot_delete_a_newly_installed_update(self):
        self.previous_install()
        m = self.manager
        m._pending = ('token', GROUP, 'update')
        m._download_active = GROUP
        m.perform('remove', KEY)
        self.assertIn(KEY, m.downloads['removing'])
        m._pending = None
        m._download_active = ''
        m._rows[KEY] = {**self.new, 'directory': str(self.root / 'new'), 'removable': True}
        m._start_next_download()
        self.assertIn('已变化', m.error)
        m._request.assert_not_called()

    def test_previous_component_and_missing_optional_voice(self):
        weight = asset('qwen3-tts-base', version='0.2.0', state='missing')
        weight['previousPaths'] = {'0.1.0': {'talker': 'old.gguf'}}
        result = available({weight['id']: weight, 'optional':asset('optional', state='missing')}, [], {})
        self.assertEqual(set(result[GROUP]), {weight['id']})
