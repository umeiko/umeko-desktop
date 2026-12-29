"""Stage 1 occupancy and capability-scoped local asset guards.

These tests intentionally exercise the public manager predicate instead of
duplicating QML-side policy.  The host is a small in-memory QObject fixture so
the cases stay independent of the native asset helper and provider network.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QObject, Signal

from app.local_capabilities import LocalCapabilities, NativeCapabilityError, request_assets
from app import webview
from app.local_generation_assets import ASR, IMAGE, IMAGE_BF16, TTS
from app.multimodal_settings import QWEN_TTS
from app.quotemem import QuoteMem
from app.quotemem_service import ENGINE, SERVICE, WEIGHTS


CAPABILITIES = (
    "data-qa", "quotemem", "quotemem-embedding", "speech-input",
    "speech-output", "speech-qwen3", "image-q8", "image-bf16",
    "remote-engine", "quick-ocr", "complex-ocr", "pdf-translate",
    "presentation-video", "html-preview", "html-slides",
)


class _Host(QObject):
    jobDone = Signal(str, object)
    _closing = False


def _row(identifier, capability, *, removable=True, state="installed", kind="engines"):
    return {
        "id": identifier,
        "capability": capability,
        "version": "1.0.0",
        "installedVersion": "1.0.0",
        "state": state,
        "removable": removable,
        "kind": kind,
        "paths": {"engine": f"/managed/{identifier}/engine"},
        "names": [identifier, identifier],
    }


class LocalCapabilityOccupancyTests(unittest.TestCase):
    def setUp(self):
        self.app = QCoreApplication.instance() or QCoreApplication([])
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.host = _Host()
        self.addCleanup(setattr, self.host, "_closing", True)

        multimodal = {
            "speech": {"providerId": "tts", "model": "local", "voice": "narrator_female"},
            "image": {"providerId": "q8", "model": "local"},
            "transcription": {"providerId": "asr", "model": "local"},
        }
        self.host.store = SimpleNamespace(directory=Path(self.temp.name),
                                          data={"desktop": {}, "providers": [],
                                                "multimodal": multimodal})
        self.host.voiceInput = SimpleNamespace(active=False, active_provider="")
        self.host._models_busy = Mock(return_value=False)
        self.host._pool = SimpleNamespace(records={}, protected=lambda _record: False,
                                          retiring=())
        self.host.database = SimpleNamespace(building=False)
        # Use the production occupancy method with a minimal lifecycle fixture.
        # No service process is started by this suite.
        self.quote_mem = QuoteMem.__new__(QuoteMem)
        self.quote_mem._thread = None
        self.quote_mem._uses_engine = True
        self.quote_mem._console_jobs = 0
        import threading
        self.quote_mem._console_lock = threading.Lock()
        self.host.quoteMem = self.quote_mem
        self.host.voiceCloning = SimpleNamespace(
            occupancy_reason=Mock(return_value=""),
            occupies=Mock(return_value=False),
        )
        self.host.cowork = SimpleNamespace(study=SimpleNamespace(
            occupancy_reason=Mock(return_value=""),
            occupies=Mock(return_value=False),
        ))
        plugins = Mock()
        plugins.local_activity.return_value = ""
        plugins._account_in_use.return_value = False
        self.host.providerPlugins = plugins
        self.host.store.data["providers"] = [
            {"id": "asr", "pluginId": ASR, "localCapability": "speech-input",
             "pluginVersion": "1.0.0", "accountLabel": "ASR"},
            {"id": "tts", "pluginId": TTS, "localCapability": "speech-output",
             "pluginVersion": "1.0.0", "accountLabel": "TTS"},
            {"id": "qwen", "pluginId": QWEN_TTS, "localCapability": "speech-qwen3",
             "pluginVersion": "1.0.0", "accountLabel": "Qwen"},
            {"id": "q8", "pluginId": IMAGE, "localCapability": "image-q8",
             "pluginVersion": "1.0.0", "accountLabel": "Q8"},
            {"id": "bf16", "pluginId": IMAGE_BF16, "localCapability": "image-bf16",
             "pluginVersion": "1.0.0", "accountLabel": "BF16"},
        ]
        self.host.store.data["multimodal"].update({
            "speech": {"providerId": "tts", "model": "local", "voice": "narrator_female"},
            "image": {"providerId": "q8", "model": "local"},
            "transcription": {"providerId": "asr", "model": "local"},
        })
        self.manager = LocalCapabilities(self.host)
        self.manager._rows = {
            "data-qa-engine": _row("data-qa-engine", "data-qa"),
            "data-qa-bge-base-zh": _row("data-qa-bge-base-zh", "data-qa", kind="weights"),
            SERVICE: _row(SERVICE, "quotemem"),
            ENGINE: _row(ENGINE, "quotemem-embedding"),
            WEIGHTS: _row(WEIGHTS, "quotemem-embedding", kind="weights"),
            "asr-engine": _row("asr-engine", "speech-input"),
            "tts-engine": _row("tts-engine", "speech-output"),
            "q8-engine": _row("q8-engine", "image-q8"),
            "bf16-engine": _row("bf16-engine", "image-bf16"),
        }
        self.manager._root = Path(self.temp.name) / "local-capabilities"

    def tearDown(self):
        self.host._closing = True

    def blocker(self, operation, identifier):
        result = self.manager.operation_blocker(operation, identifier)
        self.assertIsInstance(result, dict)
        for key in ("blocked", "reason", "message", "capability", "assetId", "canStop"):
            self.assertIn(key, result)
        return result

    def test_all_capabilities_have_a_structured_remove_decision(self):
        for capability in CAPABILITIES:
            with self.subTest(capability=capability):
                key = 'asset-' + capability
                self.manager._rows[key] = _row(key, capability, removable=capability != 'html-slides')
                result = self.blocker("remove", key)
                self.assertEqual(result["capability"], capability)
                self.assertEqual(result["blocked"], capability == 'html-slides')
                self.assertEqual(result["assetId"], key)

    def test_native_error_codes_and_user_feedback(self):
        for code, message in [('in_use', '文件正在被当前任务使用，结束后可删除。'),
                              ('permission_denied', 'ACL denied')]:
            response = dict(ok=False, code=code, error='ACL denied')
            with patch('app.local_capabilities._read_result', return_value=(response, 1)):
                with self.assertRaises(NativeCapabilityError) as caught:
                    request_assets(None, self.manager._root, 'remove', binary=Path(__file__))
            self.assertEqual((caught.exception.code, str(caught.exception)), (code, message))

    def test_pending_cleanup_keeps_removal_successful(self):
        m = self.manager
        self.host.toast = Mock()
        m._scan_legacy_assets = Mock()
        m._deployment.unregister_removed_voice = Mock()
        m._pending = ('local-capabilities:test', 'tts-engine', 'remove')
        row = _row('tts-engine', 'speech-output', state='missing', removable=False)
        snapshot = dict(root=m.root, platform='windows-x64', assets=[row])
        m._complete(m._pending[0], dict(ok=True, value=dict(
            snapshot=snapshot, removed='tts-engine', asset=dict(row, cleanupPending=True))))
        self.assertFalse(m.error)
        self.assertFalse(m.paths('tts-engine'))
        m._deployment.unregister_removed_voice.assert_called_once()
        self.host.toast.emit.assert_called_once_with('组件已移除，部分被占用的旧文件将在稍后自动清理。')

    def test_ocr_leases_are_counted_and_owner_scoped(self):
        m = self.manager
        m._rows['quick'] = _row('quick', 'quick-ocr')
        m._rows['models'] = dict(_row('models', 'quick-ocr'), paths={'models': '/models'})
        m._rows['complex'] = _row('complex', 'complex-ocr')
        events = []
        m.activityChanged.connect(lambda: events.append(True))
        a, b = [m.acquire_runtime_lease('quick-ocr', owner=k) for k in ('a', 'b')]
        self.assertEqual(a['paths'], dict(engine='/managed/quick/engine', models='/models'))
        self.assertFalse(m.release_runtime_lease(a['leaseId'], 'b'))
        self.assertTrue(m.release_runtime_lease(a['leaseId'], 'a'))
        self.assertFalse(m.release_runtime_lease(a['leaseId'], 'a'))
        self.assertEqual(len(events), 1)
        self.assertEqual(self.blocker('remove', 'models')['message'], '正在识别文档，完成后可删除。')
        self.assertFalse(self.blocker('remove', 'complex')['blocked'])
        with self.assertRaises(ValueError):
            m._start('quick', None, operation='remove')
        m.release_runtime_owner('b')
        self.assertEqual(len(events), 2)
        m.acquire_runtime_lease('complex-ocr', owner='c')
        self.assertFalse(self.blocker('remove', 'quick')['blocked'])
        self.assertEqual(self.blocker('remove', 'complex')['reason'], 'ocr_running')
        m.release_runtime_owner('c')
        self.assertFalse(m._leases)

    def test_runtime_rejects_busy_or_missing_paths(self):
        m = self.manager
        m._rows['quick'] = _row('quick', 'quick-ocr')
        for op in ('remove', 'update', 'moveRoot', 'migrate'):
            m._pending = ('token', 'quick', op)
            with self.assertRaises(ValueError):
                m.acquire_runtime_lease('quick-ocr')
        m._pending = None
        m._rows['quick']['state'] = 'missing'
        with self.assertRaises(ValueError):
            m.acquire_runtime_lease('quick-ocr')
        self.assertFalse(m._leases)

    def test_upload_blocks_only_local_architecture(self):
        m = self.manager
        x64, arm = 'remote-engine-linux-x64', 'remote-engine-linux-arm64'
        for key in (x64, arm):
            m._rows[key] = dict(_row(key, 'remote-engine'), paths={'asset': key})
        lease = m.acquire_runtime_lease('remote-engine', x64, 'session')
        self.assertEqual(lease['paths']['asset'], x64)
        self.assertFalse(self.blocker('remove', arm)['blocked'])
        self.assertEqual(self.blocker('remove', x64)['message'], '正在向远程主机上传引擎，完成后可删除。')
        self.assertTrue(m.release_runtime_lease(lease['leaseId'], 'session'))
        self.assertFalse(self.blocker('remove', x64)['blocked'])

    def test_control_contract_with_real_lease_manager(self):
        from app.umeko_control import UmekoControl
        host = self.host
        host.root = Path(__file__).resolve().parents[1]
        host.localCapabilities = self.manager
        host.jobStarted, host.piCommandStarted = Mock(), Mock()
        host._pool.event, host.piManagement, host.appAbout = Mock(), Mock(), Mock()
        caller = SimpleNamespace(key='pi-1', cowork=False, process=object())
        host._pool.records[caller.key] = caller
        control = UmekoControl(host)
        self.manager._rows['quick'] = _row('quick', 'quick-ocr')
        response = control.execute(dict(operation='localCapabilities.acquireRuntimeLease',
                                        arguments={'capability': 'quick-ocr'}), caller)
        self.assertTrue(response['ok'], response)
        self.assertEqual(response['paths'], self.manager.paths('quick'))
        self.assertTrue(self.blocker('remove', 'quick')['blocked'])
        reply = control.execute(dict(operation='localCapabilities.releaseRuntimeLease',
                                     arguments={'leaseId': response['leaseId']}), caller)
        self.assertTrue(reply['ok'], reply)
        self.assertFalse(self.blocker('remove', 'quick')['blocked'])
        caller.process = None
        self.assertFalse(control.execute(dict(operation='localCapabilities.acquireRuntimeLease',
                                              arguments={'capability': 'quick-ocr'}), caller)['ok'])

    def test_desktop_remote_service_exit_releases_upload(self):
        import io
        import json
        from app.remote_service import RemoteServiceClient
        self.host.localCapabilities = self.manager
        key = 'remote-engine-linux-arm64'
        self.manager._rows[key] = dict(_row(key, 'remote-engine'), paths={'asset': key})
        service = RemoteServiceClient(self.host)
        def events():
            for capability in ('quick-ocr', 'remote-engine'):
                yield json.dumps(dict(type='runtimeLease', id=1,
                                      operation='localCapabilities.acquireRuntimeLease',
                                      args=dict(capability=capability, assetId=key))).encode()
            self.assertTrue(self.blocker('remove', key)['blocked'])
        process = SimpleNamespace(stdout=events(), stdin=io.BytesIO())
        service._read_loop(process)
        replies = [json.loads(line)['result'] for line in process.stdin.getvalue().splitlines()]
        self.assertFalse(replies[0]['ok'])
        self.assertEqual(replies[1]['paths'], {'asset': key})
        self.assertFalse(self.blocker('remove', key)['blocked'])

    def test_pi_crash_and_retirement_release_current_process_only(self):
        from app.pi_sessions import PiSessionPool, SessionState
        self.host.localCapabilities = self.manager
        pool = PiSessionPool(self.host)
        record = SessionState(process=QObject())
        self.manager._rows['quick'] = _row('quick', 'quick-ocr')
        self.manager.acquire_runtime_lease('quick-ocr', owner=record.key)
        pool._finish_record(record, QObject())
        self.assertTrue(self.blocker('remove', 'quick')['blocked'])
        pool._finish_record(record, record.process)
        self.assertFalse(self.blocker('remove', 'quick')['blocked'])
        self.manager.acquire_runtime_lease('quick-ocr', owner=record.key)
        pool.retire(record)
        self.assertFalse(self.blocker('remove', 'quick')['blocked'])

    def test_absent_engine_permits_only_unmanaged_fallback(self):
        m = self.manager
        asset = 'remote-engine-linux-arm64'
        m._rows[asset] = _row(asset, 'remote-engine', state='missing')
        self.assertEqual(m.acquire_runtime_lease('remote-engine', asset), {'unmanaged': True})
        self.assertFalse(m._leases)

    def test_managed_webengine_is_advisory(self):
        import os
        import json
        root = Path(self.temp.name)
        (root / 'runtime').mkdir()
        (root / 'runtime/webview-component.json').write_text('{"id":"preview"}')
        component = root / 'managed'
        component.mkdir()
        (component / 'manifest.json').write_text(json.dumps({'id':'preview', 'qt':webview.qVersion()}))
        self.manager._rows['html-webview'] = _row('html-webview', 'html-preview')
        with (patch.object(webview, '_managed_loaded', False), patch.object(webview, '_configuration', {}),
              patch.object(webview, 'sys', platform='linux', frozen=False),
              patch.object(webview, 'QCoreApplication'), patch.dict(os.environ),
              patch.object(webview, 'managed_component', return_value=component)):
            webview.configure(root)
            self.assertFalse(webview.managed_webengine_loaded())
            for name in ('lib/libQt6WebEngineCore.so.6', 'libexec/QtWebEngineProcess',
                         'plugins/webview/libqtwebview_webengine.so'):
                file = component / name
                file.parent.mkdir(parents=True)
                file.touch()
            webview.configure(root)
            self.assertTrue(webview.managed_webengine_loaded())
            notice = self.blocker('remove', 'html-webview')
        self.assertFalse(notice['blocked'])
        self.assertEqual(notice['reason'], 'webview_loaded')
        self.assertEqual(notice['message'], '内嵌网页预览组件已在当前运行中加载，删除后需重启应用生效。')

    def test_activity_and_runtime_hooks(self):
        self.manager.runtime_occupancy['quick-ocr'] = lambda asset: 'ocr_running'
        self.manager.runtime_occupancy['remote-engine'] = lambda asset: 'remote_uploading'
        self.manager.runtime_occupancy['html-preview'] = lambda asset: 'webview_loaded'
        activity = self.manager.activity
        packages = activity['packageBlockers']
        self.assertTrue(packages['quick-ocr']['blocked'])
        self.assertFalse(packages['complex-ocr']['blocked'])
        self.assertFalse(packages['html-preview']['blocked'])
        self.assertEqual(packages['remote-engine']['reason'], 'remote_uploading')
        self.assertTrue(activity['operationBlockers']['setRoot']['blocked'])
        self.assertFalse(activity['assetBlockers']['data-qa-engine']['blocked'])

    def test_external_paths_and_partial_fallback(self):
        other = dict(id='other', pluginId=ASR, credentials={
            'engine_path': str(Path(self.temp.name) / 'external.exe'),
            'model_directory': str(Path(self.temp.name) / 'external-model')})
        self.host.store.data['providers'].append(other)
        self.host.providerPlugins.local_activity.side_effect = lambda key: 'running' if key == 'other' else ''
        self.assertFalse(self.blocker('remove', 'asr-engine')['blocked'])
        del other['credentials']['engine_path']
        self.assertEqual(self.blocker('remove', 'asr-engine')['reason'], 'voice_input_running')

    def test_cloud_voice_input_does_not_occupy_local_asr(self):
        voice = self.host.voiceInput
        voice.active = True
        voice.active_provider = "cloud-asr"
        self.assertFalse(self.blocker("remove", "asr-engine")["blocked"])
        voice.active_provider = "asr"
        self.assertEqual(self.blocker("remove", "asr-engine")["reason"], "voice_input_running")

    def test_target_account_states(self):
        for state, expected in [('running', 'image_running'), ('managing', 'provider_managing'),
                                ('stopping', 'provider_stopping'), ('loaded', '')]:
            with self.subTest(state=state):
                self.host.providerPlugins.local_activity.return_value = state
                decision = self.blocker('updatePackage', 'image-q8')
                self.assertEqual(decision['reason'], expected)
                self.assertEqual(decision['canStop'], state == 'running')

    def test_unrelated_chat_and_compaction_allow_database_asset_removal(self):
        self.host._models_busy.side_effect = lambda provider_id=None: provider_id is None
        self.assertFalse(self.blocker("remove", "data-qa-engine")["blocked"])
        # An unrelated protected chat may be compacting, but it has no
        # Database lease or grant and therefore does not occupy data-qa.
        compacting = SimpleNamespace(busy=False, async_compaction_running=True, data_requested=False,
                                     process=None, data_lease=None, data_grant=None,
                                     subagents_active=True, background_jobs_active=True)
        self.host._pool.records = {"chat": compacting}
        self.host._pool.protected = lambda record: record is compacting
        self.assertTrue(self.manager._tasks())
        self.assertFalse(self.blocker("remove", "data-qa-bge-base-zh")["blocked"])

    def test_database_building_and_protected_records_block_without_retirement(self):
        self.host.database.building = True
        result = self.blocker("remove", "data-qa-engine")
        self.assertTrue(result["blocked"])
        self.assertEqual(result["reason"], "data_building")
        self.assertEqual(self.blocker("remove", "data-qa-bge-base-zh")["reason"], "data_building")
        self.host.database.building = False
        self.host._pool.records = {"side": SimpleNamespace(data_lease=object(), data_grant=None,
                                                              data_requested=False, process=object(),
                                                              busy=False, subagents_active=False,
                                                              background_jobs_active=False)}
        self.host._pool.protected = lambda _record: True
        result = self.blocker("remove", "data-qa-engine")
        self.assertTrue(result["blocked"])
        self.assertEqual(result["reason"], "data_session")
        self.manager._data_retirement = Mock()
        self.manager.perform("remove", "data-qa-engine")
        self.manager._data_retirement.assert_not_called()

    def test_non_removable_database_asset_is_rejected_before_retire(self):
        self.manager._rows["data-qa-engine"]["removable"] = False
        self.manager._data_retirement = Mock()
        result = self.blocker("remove", "data-qa-engine")
        self.assertTrue(result["blocked"])
        self.manager.perform("remove", "data-qa-engine")
        self.manager._data_retirement.assert_not_called()

    def test_ocr_removal_does_not_block_database_build(self):
        self.manager._pending = ("local-capabilities:x", "quick-ocr", "remove")
        self.assertFalse(self.manager.blocks_capability("data-qa"))
        self.assertFalse(self.blocker("deploy", "data-qa")["blocked"])

    def test_remote_embedding_leaves_local_quotemem_embedding_removable(self):
        self.quote_mem._thread = SimpleNamespace(is_alive=lambda: True)
        self.quote_mem._uses_engine = False
        self.assertEqual(self.quote_mem.occupancy_reason(SERVICE), "memory_running")
        self.assertEqual(self.quote_mem.occupancy_reason(ENGINE), "")
        self.assertFalse(self.blocker("remove", ENGINE)["blocked"])

    def test_running_memory_allows_side_by_side_update_but_not_removal_or_migration(self):
        self.quote_mem._thread = SimpleNamespace(is_alive=lambda: True)
        self.assertFalse(self.blocker("update", SERVICE)["blocked"])
        self.assertFalse(self.blocker("updatePackage", "quotemem")["blocked"])
        self.assertEqual(self.blocker("remove", SERVICE)["reason"], "memory_running")
        self.assertEqual(self.blocker("moveRoot", "")["reason"], "memory_running")

    def test_console_cli_keeps_quotemem_service_locked_after_service_exit(self):
        self.quote_mem._console_jobs = 1
        self.quote_mem._thread = None
        self.assertEqual(self.quote_mem.occupancy_reason(SERVICE), "memory_console")
        result = self.blocker("remove", SERVICE)
        self.assertTrue(result["blocked"])
        self.assertEqual(result["reason"], "memory_console")

    def test_legacy_asr_and_tts_accounts_sharing_managed_paths_block_removal(self):
        self.host.store.data["providers"].extend([
            {"id": "legacy-asr", "pluginId": ASR, "localCapability": ""},
            {"id": "legacy-tts", "pluginId": TTS, "localCapability": ""},
        ])
        self.host.providerPlugins.local_activity.side_effect = lambda identifier: {
            "legacy-asr": "running", "legacy-tts": "running"}.get(identifier, "")
        for capability, identifier in (("speech-input", "asr-engine"),
                                       ("speech-output", "tts-engine")):
            with self.subTest(capability=capability):
                result = self.blocker("remove", identifier)
                self.assertTrue(result["blocked"])

    def test_migrate_blocks_running_legacy_and_closes_loaded_before_copy(self):
        self.host.store.data['providers'].append(dict(id='legacy', pluginId=TTS))
        source = Path(self.temp.name) / 'voice'
        source.touch()
        self.manager._rows['tts-engine'].update(state='missing', source={'bytes': 1},
                                               legacyPaths={'voice': str(source)})
        plugins = self.host.providerPlugins
        plugins.local_activity.side_effect = lambda key: 'running' if key == 'legacy' else ''
        with self.assertRaises(ValueError):
            self.manager.enqueue('migrate', 'tts-engine')
        plugins.local_activity.side_effect = lambda key: 'loaded' if key == 'legacy' else ''
        self.host._job = Mock()
        self.manager._catalog_snapshot = Mock(return_value={})
        def copy(*args, **kwargs):
            plugins.close_paused_clients.assert_called_once_with(paused)
            return {}
        self.manager._request = Mock(side_effect=copy)
        self.manager.enqueue('migrate', 'tts-engine')
        paused = plugins.pause_local.call_args.args[0]
        self.assertIn('legacy', paused)
        self.host._job.call_args.args[1]()
        self.manager._request.assert_called_once()

    def test_import_pauses_provider(self):
        source = Path(self.temp.name) / 'archive'
        source.touch()
        self.host._job = Mock()
        self.manager.enqueue('import', 'tts-engine', str(source))
        self.assertIn('tts', self.host.providerPlugins.pause_local.call_args.args[0])

    def test_clone_occupies_other_voice_via_account(self):
        key = 'tts-narrator-female'
        self.manager._rows[key] = _row(key, 'speech-output', kind='weights')
        self.host.voiceCloning.occupancy_reason.side_effect = lambda cap, asset: (
            'voice_cloning_running' if asset == 'tts' else '')
        self.host.providerPlugins._account_in_use.return_value = True
        result = self.blocker('remove', key)
        self.assertEqual(result['reason'], 'voice_cloning_running')
        self.assertIs(result['canStop'], False)
        self.assertEqual(result['message'], '正在克隆音色，完成后可操作。')

    def test_move_interrupts_shared_legacy_account(self):
        self.host.store.data['providers'].append(dict(id='legacy', pluginId=TTS))
        plugins = self.host.providerPlugins
        plugins.local_activity.side_effect = lambda key: {'legacy':'running', 'tts':'loaded'}.get(key, '')
        self.assertEqual(self.manager.activity['providers']['speech-output'], 'running')
        with patch.object(self.manager, '_advance_migration'):
            self.manager.moveRoot(str(Path(self.temp.name) / 'new'), True)
        self.assertIn('legacy', plugins.interrupt_local.call_args.args[0])

    def test_move_retries_racing_lease(self):
        self.manager._migration = dict(state='waiting', target=self.temp.name)
        self.manager._migration_timer = Mock()
        self.host.providerPlugins.busy = {}
        self.host.providerPlugins.leases = {}
        self.manager._start = Mock(side_effect=ValueError('lease'))
        self.manager._advance_migration()
        self.manager._migration_timer.start.assert_called_once_with(500)

    def test_loaded_provider_is_allowed_and_can_be_closed_before_delete(self):
        self.host.providerPlugins.local_activity.side_effect = lambda identifier: {
            "tts": "loaded"}.get(identifier, "")
        result = self.blocker("remove", "tts-engine")
        self.assertFalse(result["blocked"])
        self.manager._start = Mock(return_value=True)
        self.manager.perform("remove", "tts-engine")
        self.manager._start.assert_called_once()
        paused = self.manager._start.call_args.kwargs.get("pause", ())
        self.assertIn("tts", paused)

    def test_q8_activity_does_not_block_bf16_management(self):
        self.host.providerPlugins.local_activity.side_effect = lambda identifier: {
            "q8": "running"}.get(identifier, "")
        self.assertFalse(self.blocker("remove", "bf16-engine")["blocked"])

    def test_presentation_video_and_pdf_translate_occupancy_is_reported(self):
        from app.cowork_study import CoworkStudy
        study = SimpleNamespace(_pending={}, _document_turns={
            'a': {'rendering': True, 'video': True}, 'b': {'kind': 'translate'}})
        self.host.cowork.study.occupancy_reason = lambda cap: CoworkStudy.occupancy_reason(study, cap)
        for capability, reason in (("presentation-video", "video_rendering"),
                                   ("pdf-translate", "pdf_translating")):
            with self.subTest(capability=capability):
                self.manager._rows[capability] = _row(capability, capability)
                result = self.blocker("remove", capability)
                self.assertTrue(result["blocked"])
                self.assertEqual(result["reason"], reason)

    def test_html_slides_non_removable_and_unrelated_chat_provider_update(self):
        self.manager._rows["html-slides"] = _row("html-slides", "html-slides", removable=False)
        result = self.blocker("remove", "html-slides")
        self.assertTrue(result["blocked"])
        self.host._models_busy.return_value = True
        self.host._models_busy.side_effect = lambda provider_id=None: provider_id is None
        self.assertFalse(self.blocker("update", "speech-output")["blocked"])


if __name__ == "__main__":
    unittest.main()
