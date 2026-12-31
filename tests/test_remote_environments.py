import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from app.remote_environments import RemoteEnvironments, ssh_address_error


class RemoteEnvironmentSettingsTest(unittest.TestCase):
    def setUp(self):
        self.save = Mock()
        self.changed = Mock()
        self.store = SimpleNamespace(data={}, save=self.save)
        self.registry = RemoteEnvironments(self.store, self.changed)

    def test_manual_address_requires_a_login_and_ipv4_without_a_port(self):
        for address in ('root@10.0.0.1', '_dev.user-1@192.168.1.10', 'alice@127.0.0.1'):
            self.assertEqual(ssh_address_error(address), '', address)
        for address in ('', 'dev', '10.0.0.1', '@10.0.0.1', 'a@@10.0.0.1', 'a@',
                        '-dev@10.0.0.1', 'a b@10.0.0.1', 'a' * 65 + '@10.0.0.1', 'a@host', 'a@10.0.0.256',
                        'a@10.0.01.1', 'a@10.0.0', 'a@10.0.0.1:22', 'a@::1'):
            self.assertTrue(ssh_address_error(address), address)

    def test_local_grants_follow_only_the_selected_machine(self):
        self.registry.add('lab', 'dev:2222', 'linux')
        self.registry.add('other', 'dev', 'linux')
        self.assertNotIn('localAccess', self.registry.rows()[0])
        with TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                self.registry.set_local_access('lab', 'dev', 'directory', directory)
            with self.assertRaises(ValueError):
                self.registry.set_local_access('lab', 'dev:2222', 'directory', 'relative')
            self.registry.set_local_access('lab', 'dev:2222', 'directory', directory)
            self.registry.add('lab', 'dev:2222', 'linux', password='fixture')
            rows = RemoteEnvironments(self.store, self.changed).rows()
            self.assertEqual(rows[0]['localDirectory'], str(Path(directory).resolve()))
            self.assertNotIn('localAccess', rows[1])
        self.registry.set_local_access('lab', 'dev:2222', 'deny')
        self.assertNotIn('localDirectory', self.registry.rows()[0])
        self.assertEqual(self.registry.configured()[0]['localAccess'], 'deny')
        self.registry.set_local_access('lab', 'dev:2222', 'ask')
        self.assertNotIn('localAccess', self.registry.configured()[0])

    def test_registration_and_live_reconnect_state(self):
        environment = self.registry.add('build', 'ssh-build', 'linux')
        self.assertEqual(environment['state'], 'disconnected')
        self.assertEqual(self.registry.add('build', 'ssh-build', 'linux'), environment)
        self.save.assert_called_once()

        self.registry.observe('chat', {**environment, 'state': 'reconnecting'})
        self.assertEqual(self.registry.rows()[0]['state'], 'reconnecting')
        self.registry.observe('chat', {**environment, 'state': 'connected'})
        self.assertEqual(self.registry.rows()[0]['state'], 'connected')
        self.registry.disconnect('chat')
        self.assertEqual(self.registry.rows()[0]['state'], 'disconnected')

        self.registry.remove('build')
        self.registry.observe('chat', {**environment, 'state': 'connected'})
        self.assertEqual(self.registry.rows(), [])
        self.assertEqual(self.store.data['remoteEnvironments'], [])

    def test_ssh_ports_survive_reload_and_identify_separate_connections(self):
        hosts = ['user@server', 'user@server:22', 'user@server:2222', 'box:1', 'box:65535']
        for i, host in enumerate(hosts):
            self.registry.add(f'box-{i}', host, 'linux')
        for host in ('box:0', 'box:65536', 'box:', 'box:2:3', 'box:-1', 'box:2 -oTest'):
            with self.subTest(host=host), self.assertRaises(ValueError):
                self.registry.add('invalid', host, 'linux')
        self.store.data['remoteEnvironments'].append({'name': 'bad', 'host': 'box:99999', 'platform': 'linux'})
        loaded = RemoteEnvironments(self.store, self.changed)
        self.assertEqual([row['host'] for row in loaded.configured()], hosts)
        loaded.observe('chat', {**loaded.configured()[2], 'state': 'connected'})
        self.assertEqual([row['host'] for row in loaded.rows() if row['state'] == 'connected'], ['user@server:2222'])

    def test_download_progress_is_kept_while_connecting_only(self):
        environment = self.registry.add('build', 'ssh-build', 'linux')
        download = {'asset': 'codex-exec-server.tar.gz', 'cacheDir': 'C:/cache', 'received': 1024.0, 'total': 4096,
                    'url': 'ignored', 'extra': True}
        self.registry.observe('desktop', {**environment, 'state': 'connecting', 'download': download})
        self.assertEqual(self.registry.rows()[0]['download'],
                         {'asset': 'codex-exec-server.tar.gz', 'cacheDir': 'C:/cache', 'received': 1024, 'total': 4096})
        self.registry.observe('desktop', {**environment, 'state': 'connecting', 'download': {**download, 'discarded': True}})
        self.assertIs(self.registry.rows()[0]['download']['discarded'], True)
        self.registry.observe('desktop', {**environment, 'state': 'connecting', 'download': {**download, 'discarded': 'yes'}})
        self.assertNotIn('discarded', self.registry.rows()[0]['download'])
        self.registry.observe('desktop', {**environment, 'state': 'connecting', 'download': {'received': 5}})
        self.assertNotIn('download', self.registry.rows()[0])
        self.registry.observe('desktop', {**environment, 'state': 'error', 'message': 'boom', 'download': download})
        self.assertNotIn('download', self.registry.rows()[0])

    def test_rejects_options_and_conflicting_names(self):
        with self.assertRaises(ValueError):
            self.registry.add('build', '-oProxyCommand=example', 'linux')
        self.registry.add('build', 'build-a', 'linux')
        with self.assertRaises(ValueError):
            self.registry.add('build', 'build-b', 'windows')

    def test_accepts_user_at_host_and_persists_identity_file(self):
        row = self.registry.add('lan-box', 'umeko@192.168.10.46', 'linux', identity_file='/tmp/ssh-keys/id_ed25519')
        self.assertEqual(row['host'], 'umeko@192.168.10.46')
        self.assertEqual(row['identityFile'], '/tmp/ssh-keys/id_ed25519')
        self.assertEqual(self.registry.configured()[0]['identityFile'], '/tmp/ssh-keys/id_ed25519')
        updated = self.registry.add('lan-box', 'umeko@192.168.10.46', 'linux', identity_file='/tmp/ssh-keys/custom.pem')
        self.assertEqual(updated['identityFile'], '/tmp/ssh-keys/custom.pem')

    def test_password_only_is_transient_scoped_and_replaces_a_cached_identity(self):
        host = 'me@192.168.10.46:2222'
        self.registry.add('build', host, 'linux', identity_file='/old/key')
        row = self.registry.add('build', host, 'linux', password='test-secret')
        self.assertEqual(row['authMode'], 'password')
        self.assertNotIn('identityFile', row)
        self.assertFalse(row['passwordRequired'])
        self.assertNotIn('test-secret', repr((self.store.data, self.registry.configured(), self.registry.rows())))
        self.assertEqual(self.registry.ssh_password_reply(row)['password'], 'test-secret')
        self.assertFalse(self.registry.ssh_password_reply(dict(row, host=host[:-1] + '3'))['password'])
        restored = RemoteEnvironments(self.store, self.changed)
        self.assertTrue(restored.rows()[0]['passwordRequired'])
        self.assertFalse(restored.ssh_password_reply(row)['password'])
        self.registry.add('build', host, 'linux', password='new-secret')
        self.assertEqual(self.registry.ssh_password_reply(row)['password'], 'new-secret')
        self.registry.add('build', host, 'linux', identity_file='/new/key')
        self.assertFalse(self.registry.ssh_password_reply(row)['password'])
        self.registry.add('build', host, 'linux', password='new-secret')
        self.registry.remove('build')
        self.assertFalse(self.registry.ssh_password_reply(row)['password'])

    def test_ssh_diagnostics_follow_the_selected_connection_and_clear_on_recovery(self):
        environment = self.registry.add('build', 'ssh-build', 'linux')
        client = str(Path('ssh-client-for-test').absolute())
        diagnostic = 'posix_spawnp: No such file or directory'
        retry = {**environment, 'state': 'reconnecting', 'sshClient': client,
                 'message': 'OpenSSH failed: ' + diagnostic, 'sshError': diagnostic,
                 'attempt': 1, 'retryAfterMs': 60000, 'nextRetryAt': 1700000060000,
                 'outageStartedAt': 1700000000000, 'outageNoticeAt': 1700000600000}
        self.registry.observe('chat', retry)
        self.assertEqual(self.registry.rows()[0], {key: value for key, value in retry.items()})
        before = self.changed.call_count
        self.registry.observe('chat', {**retry, 'attempt': 2})
        self.assertEqual(self.registry.rows()[0]['attempt'], 2)
        self.assertEqual(self.changed.call_count, before + 1)

        connected = {**environment, 'state': 'connected', 'sshClient': client,
                     'recovered': True, 'resumed': False, 'outageStartedAt': 1700000000000}
        self.registry.observe('second-chat', connected)
        self.assertEqual(self.registry.rows()[0], connected)
        self.registry.disconnect('second-chat')
        self.assertEqual(self.registry.rows()[0]['message'], retry['message'])
        self.registry.observe('chat', connected)
        self.assertEqual(self.registry.rows()[0], connected)

    def test_machine_list_renders_client_retry_and_plain_text_error(self):
        qml = (Path(__file__).parents[1] / 'app/qml/RemoteMachineCard.qml').read_text(encoding='utf-8')
        self.assertIn('"remoteEnvironmentSshClient_" + modelData.name', qml)
        self.assertIn('modelData.sshClient || ""', qml)
        self.assertIn('new Date(modelData.nextRetryAt)', qml)
        self.assertIn('I18n.t("第 %1 次重试").arg(modelData.attempt)', qml)
        error_label = qml.split('objectName: "remoteEnvironmentError_"', 1)[1].split('font.pixelSize:', 1)[0]
        self.assertIn('visible: modelData.state === "error"', error_label)
        self.assertIn('modelData.message || modelData.sshError || ""', error_label)
        self.assertIn('textFormat: Text.PlainText', error_label)
