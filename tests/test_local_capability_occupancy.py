"""Stage 1 occupancy and capability-scoped local asset guards.

These tests intentionally exercise the public manager predicate instead of
duplicating QML-side policy.  The host is a small in-memory QObject fixture so
the cases stay independent of the native asset helper and provider network.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from PySide6.QtCore import QCoreApplication, QObject, Signal

from app.local_capabilities import LocalCapabilities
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
