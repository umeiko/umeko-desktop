import json
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.umeko_control import UmekoControl


ROOT = Path(__file__).resolve().parents[1]


class LocalCapabilityControlTests(unittest.TestCase):
    def test_local_capability_operations_use_targeted_blockers(self):
        operations = json.loads(
            (ROOT / 'runtime' / 'umeko-operations.json').read_text(encoding='utf-8')
        )['operations']
        names = (
            'localCapabilities.installProvider',
            'localCapabilities.uninstallProvider',
            'localCapabilities.deploy',
        )
        self.assertNotEqual(operations['generation.configure'].get('idle'), 'models')
        self.assertEqual(operations['providers.save']['idle'], 'provider')
        self.assertEqual(operations['providers.remove']['idle'], 'provider')
        for name in names:
            with self.subTest(operation=name):
                self.assertNotEqual(operations[name].get('idle'), 'models')

    def test_dispatch_uses_real_local_capability_decision_and_message(self):
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock
        from PySide6.QtCore import QCoreApplication, QObject, Signal
        from app.local_capabilities import LocalCapabilities

        class Host(QObject):
            jobDone = Signal(str, object)
            _closing = True

        app = QCoreApplication.instance() or QCoreApplication([])
        with TemporaryDirectory() as folder:
            host = Host()
            host.store = SimpleNamespace(directory=Path(folder), data={'providers': []})
            host.voiceCloning = SimpleNamespace(
                occupancy_reason=lambda capability=None, asset_id=None: (
                    'voice_cloning_running' if capability == 'speech-output' and host._cloning else ''
                )
            )
            host._cloning = True
            host._models_busy = lambda provider_id=None: provider_id is None
            host.localCapabilities = manager = LocalCapabilities(host)
            manager._rows = {'tts-voice': dict(capability='speech-output', kind='weights', removable=True, version='1')}
            manager._start = Mock()
            control = UmekoControl.__new__(UmekoControl)
            control.b, control.jobs, control._dispatching = host, {}, None
            op = 'localCapabilities.uninstallProvider'
            spec = json.loads((ROOT / 'runtime/umeko-operations.json').read_text(encoding='utf-8'))['operations'][op]
            control.operations = {op: dict(spec, _local_action='uninstallProvider')}
            with self.assertRaisesRegex(ValueError, manager.operation_blocker('uninstallProvider', 'speech-output')['message']):
                control._execute(op, {'id': 'speech-output'}, None, True)
            manager._start.assert_not_called()
            host._cloning = False
            self.assertEqual(control._execute(op, {'id': 'speech-output'}, None, True)['status'], 'accepted')
            manager._start.assert_called_once()

    def test_blocked_and_allowed_cases_share_operation_blocker(self):
        calls = []
        manager = SimpleNamespace(
            operation_blocker=lambda operation, identifier=None: (
                calls.append((operation, identifier)) or {
                    'blocked': operation == 'installProvider',
                    'message': '供应商正在登录或刷新，请稍后操作。' if operation == 'installProvider' else '',
                }
            )
        )
        control = UmekoControl.__new__(UmekoControl)
        control.b = SimpleNamespace(
            localCapabilities=manager,
            _pool=SimpleNamespace(records={}),
            piManagement=SimpleNamespace(busy=False),
            kernelBusy=False,
            _view=None,
        )
        blocked = {'target': 'local-capabilities', '_local_action': 'installProvider'}
        allowed = {'target': 'local-capabilities', '_local_action': 'deploy'}
        self.assertTrue(control._blocked(blocked, {'id': 'speech-output'}, None))
        self.assertFalse(control._blocked(allowed, {'id': 'speech-output'}, None))
        self.assertEqual(calls, [('installProvider', 'speech-output'), ('deploy', 'speech-output')])


if __name__ == '__main__':
    unittest.main()
