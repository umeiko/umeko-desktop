"""Generation preferences migrate without credentials or extra provider models."""
import base64
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication
from app.controller import Controller
from app.multimodal_settings import (
    DEFAULTS, normalize, preserve_legacy_speech_voice, speech_voices, validate,
)
from app.storage import Store
from app.generation import generation_config
from app.transcription import recognize_request

APP = QCoreApplication.instance() or QCoreApplication([])
ROOT = Path(__file__).resolve().parents[1]


class MultimodalSettingsTests(unittest.TestCase):
    def test_old_profiles_load_defaults_and_partial_settings_merge(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            old = Store(path)
            old.data.pop('multimodal')
            old.save()
            loaded = Store(path)
            self.assertEqual(loaded.data['multimodal'], DEFAULTS)
            loaded.data['multimodal'] = {'image': {'providerId': 'account', 'model': 'manual-image'}}
            loaded.save()
            self.assertEqual(Store(path).data['multimodal']['image'],
                             {**DEFAULTS['image'], 'providerId': 'account', 'model': 'manual-image'})
            self.assertEqual(Store(path).data['multimodal']['speech'], DEFAULTS['speech'])

    def test_invalid_saved_values_use_defaults_but_invalid_edits_are_rejected(self):
        self.assertEqual(normalize(None), DEFAULTS)
        self.assertEqual(normalize({'image': {'count': True, 'format': 'exe'}, 'speech': {'speed': float('nan')}}), DEFAULTS)
        for value in ([], {'image': {'key': 'never-store'}}, {'unknown': {}}, {'speech': {'speed': 9}},
                      {'image': {'count': 11}}, {'image': {'providerId': 'bad\nvalue'}}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate(value)

    def test_legacy_manual_voice_stays_selectable_with_the_published_catalog(self):
        provider = {'api': 'plugin', 'id': 'local', 'generationCapabilities': ['speech'],
                    'speechVoices': {'umeko-local-tts': [{'id': 'narrator_female', 'name': 'Female narrator'}]}}
        settings = normalize({'speech': {'providerId': 'local', 'model': 'umeko-local-tts', 'voice': 'custom_voice'}})
        data = {'providers': [provider], 'multimodal': settings}
        preserve_legacy_speech_voice(data)
        preserve_legacy_speech_voice(data)
        self.assertEqual(speech_voices(provider)['umeko-local-tts'], [
            {'id': 'narrator_female', 'name': 'Female narrator'},
            {'id': 'custom_voice', 'name': 'custom_voice'},
        ])
        self.assertEqual(settings['speech']['voice'], 'custom_voice')

    def test_save_keeps_credentials_and_catalogue_and_survives_reload(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'UMEKO_DATA_DIR': directory}), \
                patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
            controller = Controller(ROOT)
            try:
                self.assertTrue(controller.saveCustomMultimodalProvider('image', json.dumps({
                    'name': 'Test image provider', 'baseUrl': 'https://provider.invalid/v1',
                    'model': 'test-image-model', 'key': 'fixture-key'})))
                self.assertTrue(controller.saveCustomMultimodalProvider('speech', json.dumps({
                    'name': 'Test speech provider', 'baseUrl': 'https://provider.invalid/v1',
                    'model': 'test-voice-model', 'key': 'fixture-speech-key'})))
                image_provider = copy.deepcopy(controller.store.data['providers'][0])
                speech_provider = copy.deepcopy(controller.store.data['providers'][1])
                selection = {**copy.deepcopy(DEFAULTS),
                             'image': {**DEFAULTS['image'], 'providerId': image_provider['id'], 'model': 'manual-image'},
                             'speech': {**DEFAULTS['speech'], 'providerId': speech_provider['id'],
                                        'model': 'test-voice-model', 'voice': 'test-voice'}}
                with patch.object(controller, '_restart_pi') as restart:
                    self.assertTrue(controller.saveMultimodalSettings(json.dumps(selection)))
                    restart.assert_called_once()
                self.assertEqual(controller.store.data['providers'][0], image_provider)
                self.assertEqual(Store(Path(directory)).data['multimodal'], selection)
                self.assertNotIn('fixture-key', controller.store.path.read_text(encoding='utf-8'))
                self.assertNotIn('fixture-speech-key', controller.store.path.read_text(encoding='utf-8'))
                self.assertNotIn('key', controller.config['providers'][0])
                self.assertEqual(generation_config(controller.store.data)['image'],
                                 {'provider': 'Test image provider', 'model': 'manual-image', 'maxCount': 10, 'formats': ['png', 'jpeg', 'webp']})
                before = copy.deepcopy(selection)
                with patch.object(controller.store, 'save', side_effect=OSError('fixture save failure')):
                    self.assertFalse(controller.saveMultimodalSettings(json.dumps({'image': {'model': 'another-image'}})))
                self.assertEqual(controller.store.data['multimodal'], before)
                # A task keeps its immutable provider/model selection while
                # the live preference can be edited for the next task.
                notices = []
                controller.toast.connect(notices.append)
                for phase, expected in [('running', 1), ('idle', 0)]:
                    controller._view.phase = phase
                    for kind, key, field in [('image', 'size', '1024x1024'), ('speech', 'speed', 1.25),
                                             ('speech', 'voice', 'new-voice')]:
                        notices.clear()
                        value = field if expected else before[kind][key]
                        self.assertTrue(controller.saveMultimodalSettings(json.dumps({kind: {key: value}})))
                        self.assertEqual(notices, ['配置已保存，运行中的任务结束后将使用新设置。'] * expected, key)
                old_context = controller.gateway.generation_contexts.create('another-chat-account', before)
                controller._view.phase = 'running'
                controller._view.provider = 'another-chat-account'
                self.assertFalse(controller._models_busy(image_provider['id']))
                self.assertTrue(controller._models_busy('another-chat-account'))
                self.assertTrue(controller.saveCustomMultimodalProvider('image', json.dumps({
                    'id': image_provider['id'], 'name': 'Changed during generation',
                    'baseUrl': image_provider['baseUrl'], 'model': 'test-image-model', 'key': ''})))
                self.assertTrue(controller.saveMultimodalSettings(json.dumps({'image': {'model': 'while-running'}})))
                self.assertEqual(controller.gateway.generation_contexts.resolve(old_context, 'image')['model'], 'manual-image')
                new_context = controller.gateway.generation_contexts.create('next-task', controller.store.data['multimodal'])
                self.assertEqual(controller.gateway.generation_contexts.resolve(new_context, 'image')['model'], 'while-running')
                controller.gateway.generation_contexts.release(old_context)
                controller.gateway.generation_contexts.release(new_context)
                self.assertEqual(controller._view.phase, 'running')
                controller._view.phase = 'idle'
                self.assertTrue(controller.saveMultimodalSettings(json.dumps({'image': {'providerId': ''}})))
                self.assertIsNone(generation_config(controller.store.data)['image'])
                self.assertEqual(controller.store.data['multimodal']['image']['model'], '')
                controller.store.data['providers'] = []
                self.assertIsNone(generation_config(controller.store.data)['speech'])
            finally:
                controller._view.phase = 'idle'
                controller.close()

    def test_transcription_and_correction_are_independent(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'UMEKO_DATA_DIR': directory}), \
                patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
            controller = Controller(ROOT)
            try:
                self.assertTrue(controller.saveProvider('', 'Chat LLM', 'anthropic',
                                                        'https://llm.invalid', 'fixture-key', 'chat-model'))
                llm = controller.transcriptionCorrectionModels[0]
                self.assertTrue(controller.saveCustomMultimodalProvider('transcription', json.dumps({
                    'name': 'ASR API', 'baseUrl': 'https://asr.invalid/v1', 'key': 'fixture-asr-key',
                    'model': 'asr-model'})))
                asr = controller.multimodalProviders[0]
                self.assertEqual(asr['models'], {'transcription': ['asr-model']})
                self.assertEqual(controller.transcriptionCorrectionModels, [llm])
                def save(**row):
                    return controller.saveMultimodalSettings(json.dumps({'transcription': row}))
                self.assertFalse(save(correctionProviderId=asr['id'], correctionModel='asr-model'))
                self.assertFalse(save(providerId=llm['providerId'], model=llm['model']))
                self.assertFalse(save(model='unknown-asr-model'))
                self.assertTrue(save(correctionProviderId=llm['providerId'], correctionModel=llm['model']))
                self.assertIsNone(generation_config(controller.store.data)['transcription'])
                self.assertTrue(save(toolEnabled=True))
                self.assertEqual(generation_config(controller.store.data)['transcription']['model'], 'asr-model')
                self.assertFalse(controller.multimodalPreferences['transcription']['voiceInputEnabled'])
                with patch('app.transcription._openai_transcription', return_value='转写原文') as transcribe, \
                        patch.object(controller.gateway, 'complete', side_effect=AssertionError('Audio tool requested correction')):
                    result = recognize_request(controller.gateway, {
                        'filename': 'audio.wav', 'audio': base64.b64encode(b'fixture').decode('ascii'),
                    })
                    self.assertEqual(result, {'text': '转写原文'})
                    transcribe.assert_called_once()
                self.assertTrue(save(toolEnabled=False, voiceInputEnabled=True))
                saved = Store(Path(directory)).data['multimodal']['transcription']
                self.assertEqual(saved, {'providerId': asr['id'], 'model': 'asr-model',
                                         'correctionProviderId': llm['providerId'], 'correctionModel': llm['model'],
                                         'toolEnabled': False, 'voiceInputEnabled': True, 'microphoneId': ''})
                self.assertIsNone(generation_config(controller.store.data)['transcription'])
                controller.removeProvider(llm['providerId'])
                self.assertEqual(controller.multimodalPreferences['transcription'],
                                 {**saved, 'correctionProviderId': '', 'correctionModel': ''})
            finally:
                controller.close()

    def test_unready_or_unsupported_selection_cannot_be_enabled(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'UMEKO_DATA_DIR': directory}), \
                patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
            controller = Controller(ROOT)
            try:
                self.assertFalse(controller.saveMultimodalSettings(json.dumps({'image': {'providerId': 'missing', 'model': 'image'}})))
                # Chat LLM OpenAI providers must not be accepted as multimodal generation providers.
                self.assertTrue(controller.saveProvider('', 'LLM provider', 'openai', 'https://provider.invalid/v1', 'fixture-key', 'chat-model'))
                llm_id = controller.store.data['providers'][0]['id']
                self.assertFalse(controller.saveMultimodalSettings(json.dumps({'image': {'providerId': llm_id, 'model': 'chat-model'}})))
                self.assertFalse(controller.saveMultimodalSettings(json.dumps({'speech': {'providerId': llm_id, 'model': 'chat-model', 'voice': 'alloy'}})))
                self.assertFalse(controller.saveMultimodalSettings(json.dumps({'video': {'providerId': llm_id, 'model': 'chat-model'}})))
                self.assertTrue(controller.saveCustomMultimodalProvider('speech', json.dumps({
                    'name': 'Speech provider', 'baseUrl': 'https://provider.invalid/v1',
                    'model': 'test-voice-model', 'key': 'fixture-key'})))
                speech_id = controller.multimodalProviders[0]['id']
                self.assertTrue(controller.saveMultimodalSettings(json.dumps({'speech': {'providerId': speech_id, 'model': 'test-voice-model'}})))
                self.assertIsNone(generation_config(controller.store.data)['speech'])
                self.assertFalse(controller.saveMultimodalSettings(json.dumps({'image': {'providerId': speech_id, 'model': 'test-voice-model'}})))
            finally:
                controller.close()

    def test_omni_modal_audio_video_decision_embedding_and_key_reuse(self):
        from app.generation import multimodal_tools_config
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'UMEKO_DATA_DIR': directory}), \
                patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
            controller = Controller(ROOT)
            try:
                self.assertTrue(controller.addCommonProvider('codex', 'fixture-oai-key', ''))
                self.assertTrue(controller.addCommonProvider('gemini', 'fixture-gem-key', ''))
                oai = next(p for p in controller.store.data['providers'] if p.get('presetId') == 'codex')
                gem = next(p for p in controller.store.data['providers'] if p.get('presetId') == 'gemini')
                self.assertEqual(oai['name'], 'OpenAI')
                # Reusing either account does not add image endpoints to the chat picker.
                mm_rows = {row['id']: row for row in controller.multimodalProviders}
                self.assertIn('image', mm_rows[oai['id']]['kinds'])
                self.assertIn('embedding', mm_rows[oai['id']]['kinds'])
                self.assertTrue(mm_rows[oai['id']]['reusedFromChat'])
                self.assertIn('decision', mm_rows[gem['id']]['kinds'])
                self.assertIn('embedding', mm_rows[gem['id']]['kinds'])
                self.assertTrue(mm_rows[gem['id']]['reusedFromChat'])
                self.assertEqual(mm_rows[gem['id']]['imagePresetId'], 'gemini-image')
                images = mm_rows[gem['id']]['models']['image']
                self.assertEqual(set(images), {'gemini-nano-banana-3', 'gemini-nano-banana-2.1',
                    'gemini-3.1-flash-image', 'gemini-3.1-flash-lite-image', 'gemini-3-pro-image', 'gemini-2.5-flash-image'})
                self.assertFalse(set(images).intersection(m['upstream'] for m in gem['models']))
                self.assertTrue(controller.saveMultimodalSettings(json.dumps({
                    'image': {'providerId': gem['id'], 'model': images[0], 'size': '8K'}})))
                self.assertFalse(controller.saveMultimodalSettings(json.dumps({'image': {'count': 2}})))
                self.assertTrue(controller.saveMultimodalSettings(json.dumps({'image': {'model': images[-1]}})))
                self.assertEqual(controller.store.data['multimodal']['image']['size'], '')

                # Select reused OpenAI for image + embedding, Gemini for decision, and omni models for audio/video.
                self.assertTrue(controller.saveMultimodalSettings(json.dumps({
                    'image': {'providerId': oai['id'], 'model': 'gpt-image-2.6-sunburst'},
                    'decision': {'providerId': gem['id'], 'model': 'gemini-decision-2', 'toolEnabled': True},
                    'embedding': {'providerId': oai['id'], 'model': 'text-embedding-3-large', 'dimensions': '1536'},
                    'audioUnderstanding': {'providerId': gem['id'], 'model': 'gemini-4-neon', 'toolEnabled': True},
                })))
                self.assertTrue(controller.saveAuxiliaryVision(json.dumps({
                    'videoProviderId': oai['id'], 'videoModel': 'gpt-6.3-astra', 'videoToolEnabled': True,
                })))

                gen_cfg = generation_config(controller.store.data)
                self.assertEqual(gen_cfg['image']['model'], 'gpt-image-2.6-sunburst')
                tools_cfg = multimodal_tools_config(controller.store.data)
                self.assertEqual(tools_cfg['video']['model'], 'gpt-6.3-astra')
                self.assertEqual(tools_cfg['audioUnderstanding']['model'], 'gemini-4-neon')
                self.assertEqual(tools_cfg['decision']['model'], 'gemini-decision-2')
                self.assertEqual(tools_cfg['embedding']['model'], 'text-embedding-3-large')
                self.assertEqual(tools_cfg['embedding']['dimensions'], '1536')

                # Embedding gateway exposes the reused OpenAI embedding model.
                emb_ids = [row['id'] for row in controller.gateway.embedding_models()]
                self.assertIn('text-embedding-3-large', emb_ids)
                # Chat gateway models expose omni input modalities.
                chat_by_id = {row['id']: row for row in controller.gateway.models()}
                self.assertEqual(set(chat_by_id['gpt-6.3-astra']['input']), {'text', 'image', 'audio', 'video'})
                self.assertEqual(set(chat_by_id['gemini-4-neon']['input']), {'text', 'image', 'audio', 'video'})
            finally:
                controller.close()
