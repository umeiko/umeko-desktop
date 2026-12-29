"""Management owns the pause through activation, commit and rollback."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, Signal

from app.local_capabilities import LocalCapabilities
from app.local_provider_deployment import PROVIDERS
from app.provider_plugins import ProviderPlugins, ProviderError
from tests.test_provider_card_actions import Host


class Backend(Host):
    jobDone = Signal(str, object)
    _closing = False


class Transactions(unittest.TestCase):
    def setUp(self):
        self.app = QCoreApplication.instance() or QCoreApplication([])
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.host = host = Backend(Path(temp.name))
        self.addCleanup(setattr, host, '_closing', True)
        host.providerPlugins = self.plugins = ProviderPlugins(host)
        self.addCleanup(self.plugins.close)
        self.account = host.store.data['providers'][0]
        self.account.update(localCapability='speech-output', pluginId=PROVIDERS['speech-output'].plugin)
        self.key = self.account['id']
        self.manager = m = LocalCapabilities(host)
        m._rows = {'tts-voice': dict(id='tts-voice', capability='speech-output', version='1',
                                     state='installed', removable=True, legacyPaths={'voice': 'old'})}
        m._catalog_snapshot = lambda root: None
        m._scan_legacy_assets = Mock()
        self.notices = []
        host.toast.connect(self.notices.append)
        host._job = lambda name, run: m._complete(name, {'ok': True, 'value': run()})

    def check_commit(self, *args, owner):
        self.plugins._idle(self.key, owner=owner)
        self.plugins.resume_local((self.key,), owner=object())
        self.plugins.resume_local((self.key,))
        self.assertTrue(self.plugins._account_in_use(self.key))
        def competing_call():
            with self.plugins._lease(self.key):
                self.fail('concurrent generation entered a paused account')
        with ThreadPoolExecutor(1) as executor:
            with self.assertRaisesRegex(ProviderError, '停用|释放'):
                executor.submit(competing_call).result(timeout=3)
        return {}

    def test_model_refresh_reuses_catalog_but_install_and_manual_refresh_rescan(self):
        manager = self.manager
        manager._catalog_snapshot = Mock(return_value=None)
        for _ in range(3):
            manager._refresh_after_provider(self.key, {'action': 'refresh'})
        manager._catalog_snapshot.assert_not_called()
        manager._refresh_after_provider(self.key, {'action': 'login'})
        manager.refresh()
        self.assertEqual(manager._catalog_snapshot.call_count, 2)
        manager._rows.clear()
        manager._refresh_after_provider(self.key, {'action': 'refresh'})
        self.assertEqual(manager._catalog_snapshot.call_count, 3)

    def test_reopening_after_external_deletion_rescans_but_model_refreshes_do_not(self):
        m = self.manager
        voice = self.host.store.directory / 'voice.bin'
        voice.parent.mkdir(parents=True, exist_ok=True)
        voice.touch()

        def catalog(root):
            state = 'installed' if voice.is_file() else 'missing'
            return dict(root=str(root), platform='test', assets=[dict(m._rows['tts-voice'], state=state)])

        m._catalog_snapshot = Mock(side_effect=catalog)
        voice.unlink()
        for _ in range(6):
            m._refresh_after_provider(self.key, {'action': 'refresh'})
        m._catalog_snapshot.assert_not_called()
        self.assertEqual(m._rows['tts-voice']['state'], 'installed')
        m.ensureRefreshed()
        self.assertEqual(m._rows['tts-voice']['state'], 'missing')
        m._catalog_snapshot.assert_called_once_with(m._root)

    def test_concurrent_refresh_and_mutations_request_one_followup_scan(self):
        jobs = []
        self.host._job = lambda name, run: jobs.append((name, run))
        m = self.manager
        m.refresh()
        m.ensureRefreshed()
        m.refresh()
        self.assertEqual(len(jobs), 1)
        for _ in range(3):
            m.refreshRequested.emit()
        name, run = jobs.pop()
        m._complete(name, {'ok': True, 'value': run()})
        m._start_next_download()
        self.assertEqual(len(jobs), 1)

    def test_owner_only_through_commit_and_rollback(self):
        m = self.manager
        for action, method, value in [
            ('remove', 'unregister_removed_voice', {'removed': 'tts-voice'}),
            ('uninstallProvider', 'uninstall', {'uninstall': 'speech-output'}),
            ('update', 'upgrade', {'updated': {'tts-voice': dict(version='1', providerId=self.key,
                                                                 capability='speech-output')},
                                   'pins': {'tts-voice': {}},
                                   'snapshot': dict(assets=list(m._rows.values()), root=m.root, platform='win')}),
        ]:
            for failure in (False, True):
                with self.subTest(action=action, failure=failure):
                    def commit(*args, **kwargs):
                        self.check_commit(*args, **kwargs)
                        if failure:
                            raise ValueError('rollback')
                        return {}
                    writes = []
                    def settings(*args, **kwargs):
                        writes.append(self.plugins._account_in_use(self.key))
                    with patch.object(m._deployment, method, side_effect=commit) as called, \
                            patch.object(m, '_write_settings', side_effect=settings):
                        m._start('speech-output', lambda *_: dict(value), operation=action, pause=(self.key,))
                    called.assert_called_once()
                    self.assertEqual(m.error, 'rollback' if failure else '')
                    self.assertFalse(self.plugins._account_in_use(self.key))
                    if action == 'update':
                        self.assertEqual(writes, [True, True] if failure else [True])

    def test_loaded_client_is_closed_before_asset_removal(self):
        client = self.plugins.clients[self.key] = Mock()
        def remove(root, operation, **kwargs):
            client.close.assert_called_once()
            self.assertEqual(self.plugins.local_activity(self.key), 'stopping')
            return {}
        self.manager._request = Mock(side_effect=remove)
        self.manager.enqueue('remove', 'tts-voice')
        self.manager._request.assert_called_once_with(self.manager._root, 'remove',
                                                      id='tts-voice', installedVersion='1')
        self.assertFalse(self.manager.error)
        self.assertEqual(self.plugins.local_activity(self.key), '')

    def test_waits_only_for_own_database_process(self):
        process = Mock()
        process.state.return_value = process.ProcessState.NotRunning
        record = SimpleNamespace(data_lease=True, process=process)
        unrelated = Mock()
        self.host._pool = SimpleNamespace(records={'db': record}, retiring=[unrelated],
                                          protected=lambda _: False, retire=lambda r: setattr(r, 'process', None))
        self.manager._data_retirement()()
        process.finished.connect.assert_called_once()
        unrelated.finished.connect.assert_not_called()

    def test_changed_queue_target_is_cancelled(self):
        m = self.manager
        row = m._rows['tts-voice']
        for action, key, change in [
            ('remove', 'tts-voice', lambda: row.update(version='2')),
            ('remove', 'tts-voice', lambda: row.update(directory='new')),
            ('removeLegacy', 'tts-voice', lambda: row['legacyPaths'].update(voice='new')),
            ('uninstallProvider', 'speech-output', lambda: self.account.update(pluginVersion='2')),
            ('uninstallProvider', 'speech-output', lambda: self.account.update(id='replacement')),
        ]:
            with self.subTest(action=action):
                m._pending = ('download', 'other', 'download')
                m._download_active = 'other'
                m.perform(action, key)
                change()
                m._pending = None
                m._download_active = ''
                with patch.object(m, 'enqueue') as enqueue:
                    m._start_next_download()
                    enqueue.assert_not_called()
                self.assertEqual(self.notices.pop(), '排队的删除目标版本或状态已变化，已取消旧删除请求。')

    def test_busy_on_dequeue(self):
        m = self.manager
        m._pending = ('download', 'other', 'download')
        m._download_active = 'other'
        m.perform('remove', 'tts-voice')
        self.plugins.busy.add(self.key)
        m._pending = None
        m._download_active = ''
        m._start_next_download()
        self.assertEqual(m.error, '供应商正在登录或刷新，请稍后操作。')
        self.plugins.busy.clear()
