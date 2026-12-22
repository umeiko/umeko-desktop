"""Offline voice contract, privacy boundary and local engine routing."""
import json
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from PySide6.QtCore import QCoreApplication, QObject

from app.pet_speech_plugins import SpeechPlugins, audio_info
from app.voice_input import wav_bytes_from_pcm16


class VoiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.b = QObject()
        self.b.store = SimpleNamespace(directory=self.path, data={'providers': [], 'multimodal': {
            'speech': {'providerId': '', 'voice': ''}, 'transcription': {}}})
        self.b.providerPlugins = Mock()
        self.plugins = SpeechPlugins(self.path / 'plugins', self.b)

    def test_plugin_contract_persistence_removal_and_audio_validation(self):
        example = Path(__file__).parents[1] / 'examples/pet-voice'
        archive = self.path / 'voice.zip'
        with zipfile.ZipFile(archive, 'w') as z:
            for name in ('manifest.json', 'voice.py'):
                z.write(example / name, name)
        key = self.plugins.install(archive)
        self.assertEqual(key, 'soft-notes')
        with self.assertRaises(ValueError):
            self.plugins.install(archive)
        reopened = SpeechPlugins(self.path / 'plugins', self.b)
        wav, duration, envelope = reopened.gen_voice('你好', {'engine': key, 'intervalMs': 80}, threading.Event())
        self.assertEqual(duration, 160)
        self.assertTrue(wav.startswith(b'RIFF') and max(envelope) > 0)
        reopened.remove(key)
        self.assertEqual(set(reopened.names), {'bibibobo', 'umeko'})
        with self.assertRaises(ValueError):
            reopened.remove('bibibobo')
        with self.assertRaises(ValueError):
            audio_info(b'bad audio')

    def test_zip_cannot_write_arbitrary_paths_or_replace_builtin(self):
        for key, filename in [('ok', '../voice.py'), ('../bad', 'voice.py'), ('umeko', 'voice.py')]:
            archive = self.path / 'voice.zip'
            with zipfile.ZipFile(archive, 'w') as z:
                z.writestr('manifest.json', json.dumps(dict(apiVersion=1, name='test', id=key)))
                z.writestr(filename, 'raise Exception("must not be executed")')
            with self.assertRaises(ValueError):
                self.plugins.install(archive)
            self.assertFalse((self.path / 'voice.py').exists())

    def test_pet_supports_third_party_plugin_and_api_speech_providers(self):
        import base64
        from unittest.mock import patch
        # 1. Third-party speech provider plugin works via providerPlugins.generate
        self.b.store.data['providers'].append({
            'id': 'third-party-tts', 'api': 'plugin', 'pluginId': 'custom-cosyvoice',
            'generationCapabilities': ['speech'], 'generationModels': ['cosy-v2'],
        })
        self.b.store.data['multimodal']['speech'].update(
            providerId='third-party-tts', toolEnabled=True, model='cosy-v2', voice='bella', speed=1.0,
        )
        sample_wav = wav_bytes_from_pcm16(bytes(32000))
        self.b.providerPlugins.generate.return_value = [{'data': sample_wav}]
        wav, ms, _ = self.plugins.gen_voice('你好', {'engine': 'umeko'}, threading.Event())
        self.assertTrue(wav.startswith(b'RIFF') and ms == 1000)

        # 2. OpenAI-compatible / cloud speech API provider works via app.generation.generate (WAV and MP3 fallback)
        self.b.store.data['providers'].append({
            'id': 'cloud', 'api': 'speech', 'generationModels': ['tts-1'],
        })
        self.b.store.data['multimodal']['speech'].update(
            providerId='cloud', toolEnabled=True, model='tts-1', voice='alloy', format='mp3', speed=1.0,
        )
        self.b.gateway = SimpleNamespace(store=self.b.store)
        calls = []
        def fake_generate(gateway, body):
            calls.append(dict(body))
            if body.get('format') == 'wav':
                raise ValueError('unsupported format wav')
            return {'items': [{'data': base64.b64encode(b'ID3\x03\x00' + b'\x00' * 4096).decode('ascii'), 'extension': 'mp3'}]}
        with patch('app.generation.generate', side_effect=fake_generate):
            raw, ms2, env2 = self.plugins.gen_voice('cloud hello', {'engine': 'umeko'}, threading.Event())
        self.assertEqual([c['format'] for c in calls], ['wav', 'mp3'])
        self.assertTrue(raw.startswith(b'ID3') and ms2 >= 800 and env2 == [])

        # 3. Disabled speech tool still raises cleanly
        self.b.store.data['multimodal']['speech']['toolEnabled'] = False
        with self.assertRaises(ValueError):
            self.plugins.gen_voice('disabled', {'engine': 'umeko'}, threading.Event())

    def test_pet_uses_selected_local_voice_and_scoped_cancellation(self):
        from umeko_provider_sdk import current_request_cancelled
        token = threading.Event()
        self.b.store.data['providers'].append({'id':'test', 'localCapability':'speech-output', 'api':'plugin', 'pluginId':'umeko-tts-provider'})
        self.b.store.data['multimodal']['speech'].update(providerId='test', toolEnabled=True,
            model='local-tts', voice='aiden', speed=1.)
        def generate(identifier, kind, model, text, settings):
            self.assertIs(current_request_cancelled(), token)
            self.assertEqual((identifier, kind, model, text, settings['voice']),
                             ('test', 'speech', 'local-tts', 'hello', 'aiden'))
            return [{'data': wav_bytes_from_pcm16(bytes(32000))}]
        self.b.providerPlugins.generate.side_effect = generate
        _, ms, _ = self.plugins.gen_voice('hello', {'engine': 'umeko'}, token)
        self.assertEqual(ms, 1000)

    def test_speech_overrides_are_pet_and_qwen_only(self):
        from app.multimodal_settings import QWEN_TTS, QWEN_BASE
        provider = dict(id='local', api='plugin', pluginId=QWEN_TTS, generationCapabilities=['speech'])
        self.b.store.data['providers'].append(provider)
        speech = self.b.store.data['multimodal']['speech']
        speech.update(providerId='local', toolEnabled=True, model=QWEN_BASE, voice='yanami-anna')
        saved = dict(speech)
        self.b.providerPlugins.generate.return_value = [{'data':wav_bytes_from_pcm16(bytes(32000))}]
        def params(**options):
            self.plugins.gen_voice('你好', {'engine':'umeko', **options}, threading.Event())
            return self.b.providerPlugins.generate.call_args.args[-1]
        base = dict(voice='yanami-anna', speed=1., format='wav')
        self.assertEqual(params(), base)
        self.assertEqual(params(language='auto', instruct=''), dict(base, language='auto'))
        settings = dict(language='chinese', instruct='语气轻松')
        self.assertEqual(params(**settings), {**base, **settings})
        provider['pluginId'] = 'other'
        self.assertEqual(params(**settings), base)
        self.assertEqual(speech, saved)

    def test_playback_finished_uses_sink_state_without_signal_arguments(self):
        from app.pet_voice import PetVoice
        voice = PetVoice(self.b)
        self.addCleanup(voice.close)
        voice._sink = Mock()
        voice._buffer = Mock()
        voice._playing_active = True
        finished = Mock()
        voice.finished.connect(finished)
        voice._sink.state.return_value.name = 'IdleState'
        voice._buffer.atEnd.return_value = False
        voice._on_sink_state_changed()
        finished.assert_not_called()
        voice._buffer.atEnd.return_value = True
        voice._on_sink_state_changed()
        voice._on_sink_state_changed()
        finished.assert_called_once()

    def test_pcm_silence_trimming_and_envelope_reveal_sync(self):
        import math, struct
        from app.pet_voice import envelope_reveal_times, prepare_wav_for_sink

        rate = 24000
        def tone(ms, amp=12000):
            n = round(rate * ms / 1000)
            return struct.pack(f'<{n}h', *(int(amp * math.sin(2 * math.pi * 440 * i / rate)) for i in range(n)))
        def silence(ms):
            return bytes(round(rate * ms / 1000) * 2)

        # 400ms leading silence + 400ms clause1 + 350ms pause + 400ms clause2 + 450ms trailing silence (~2000ms total)
        raw_pcm = silence(400) + tone(400) + silence(350) + tone(400) + silence(450)
        wav = wav_bytes_from_pcm16(raw_pcm, rate)
        pcm, trimmed_ms, env = prepare_wav_for_sink(wav, (rate, 1, (0, 2)))
        self.assertTrue(pcm)
        # Leading/trailing silence should be trimmed cleanly (~1250-1380ms vs 2000ms raw).
        self.assertLess(trimmed_ms, 1500)
        self.assertGreater(trimmed_ms, 1050)
        text = '你好呀，晚上好！'
        boundaries = list(range(1, len(text) + 1))
        timeline = envelope_reveal_times(text, boundaries, trimmed_ms, env)
        self.assertEqual(len(timeline), len(boundaries))
        self.assertEqual(timeline, sorted(timeline))
        # First character reveals right as trimmed voice begins.
        self.assertLessEqual(timeline[0], 100)
        self.assertLessEqual(timeline[-1], trimmed_ms)
        # Mid-sentence silent gap around the comma stretches time between clause 1 and clause 2.
        gap_across_pause = timeline[4] - timeline[3]
        avg_intra_clause = (timeline[2] - timeline[0]) / 2
        self.assertGreater(gap_across_pause, avg_intra_clause)

    def test_async_tts_queue_prefetches_and_plays_all_bubbles_in_order(self):
        import math, struct, time
        from PySide6.QtCore import QEventLoop, QTimer
        from PySide6.QtTest import QTest
        from app.desktop_pet import DesktopPet

        rate = 24000
        n = round(rate * 0.4)
        voiced_pcm = struct.pack(f'<{n}h', *(int(12000 * math.sin(2 * math.pi * 440 * i / rate)) for i in range(n)))
        sample_wav = wav_bytes_from_pcm16(voiced_pcm, rate)

        manager = QObject()
        manager.b = self.b
        manager.root = self.path
        manager.registry = self.path / 'registry.json'
        manager.closed = False
        manager.settings = {}
        manager.save = Mock(return_value=True)
        manager.changed = Mock(emit=Mock())
        manager.entries = {'desktop-pet': {'agent': {'methods': {}}}}
        manager.reminders = SimpleNamespace(changed=Mock(connect=Mock()), due=Mock(connect=Mock()),
                                            handle=Mock(return_value={'items': []}),
                                            summary=Mock(return_value={}), time_info=Mock(return_value={}))
        self.b.root = Path(__file__).parents[1]
        self.b.toast = Mock(emit=Mock())
        self.b.store.data['desktop'] = {'soundVolume': 70}
        pet = DesktopPet(manager)
        self.addCleanup(pet.close)
        pet.running = True
        pet._config['visible'] = True
        pet._config['speechSoundEnabled'] = True
        pet._config['speechVoiceMode'] = 'default_beep'
        pet._config['speechEngine'] = 'umeko'
        first_started = threading.Event()
        overlap = []

        def device_format():
            overlap.append(first_started.wait(2.0))
            return rate, 1, (0, 2)

        pet._voice.target_format = device_format
        pet._voice.play_pcm = Mock(return_value=True)

        gate = threading.Event()
        synthesized = []
        prepared = []
        pet.assistantSpeechPrepared.connect(lambda t, b, tl, d, a: prepared.append((t, len(b), len(tl), d, a)))

        def fake_gen_voice(text, options, token):
            synthesized.append(text)
            if text == '第一句':
                first_started.set()
                gate.wait(2.0)
            return sample_wav, 400, [0.8] * 12

        pet._engines.gen_voice = fake_gen_voice

        # Rapidly enqueue 3 bubbles (simulating multi-bubble send_to_user calls).
        self.assertEqual(pet.enqueue_assistant_speech('第一句'), 'queued')
        self.assertEqual(overlap, [True])
        self.assertEqual(pet.enqueue_assistant_speech('第二句'), 'queued')
        self.assertEqual(pet.enqueue_assistant_speech('第三句'), 'queued')

        # While Bubble 1 is still synthesizing, NOTHING should pop prematurely.
        QTest.qWait(80)
        self.assertEqual(prepared, [])

        # Release Bubble 1 -> Bubble 1 starts immediately AND Bubble 2 & 3 pre-synthesize while Bubble 1 plays!
        prefetched = []

        def play_pcm(*args):
            active = pet._speech_synth_active
            prefetched.append(active and active['text'])
            return True

        pet._voice.play_pcm.side_effect = play_pcm
        gate.set()
        deadline = time.monotonic() + 3.0
        while len(synthesized) < 3 and time.monotonic() < deadline:
            QTest.qWait(20)
        self.assertEqual(synthesized, ['第一句', '第二句', '第三句'])
        self.assertEqual([row[0] for row in prepared], ['第一句'])
        self.assertEqual(prefetched, ['第二句'])
        self.assertTrue(prepared[0][4])
        self.assertEqual(prepared[0][1], prepared[0][2])  # timeline matches boundaries

        # Finish Bubble 1 audio -> advances cleanly to Bubble 2 (already prefetched!) then Bubble 3!
        pet._on_voice_finished()
        deadline = time.monotonic() + 2.0
        while len(prepared) < 2 and time.monotonic() < deadline:
            QTest.qWait(20)
        self.assertEqual([row[0] for row in prepared], ['第一句', '第二句'])

        pet._on_voice_finished()
        deadline = time.monotonic() + 2.0
        while len(prepared) < 3 and time.monotonic() < deadline:
            QTest.qWait(20)
        self.assertEqual([row[0] for row in prepared], ['第一句', '第二句', '第三句'])

        # Interruption clears pending queue cleanly.
        gate2 = threading.Event()
        pet._engines.gen_voice = lambda text, opts, tok: (gate2.wait(1.0), sample_wav, 400, [0.8] * 12)[1:]
        pet.enqueue_assistant_speech('被打断的句子')
        pet.stopSpeechSound()
        gate2.set()
        QTest.qWait(80)
        self.assertEqual(len(prepared), 3)

    def test_rust_native_and_python_fallback_parity_and_fault_resilience(self):
        import math, os, struct
        from unittest.mock import patch
        from app import native_diagnostics, pet_voice

        rate = 24000
        def tone(ms, amp=12000):
            n = round(rate * ms / 1000)
            return struct.pack(f'<{n}h', *(int(amp * math.sin(2 * math.pi * 440 * i / rate)) for i in range(n)))
        def silence(ms):
            return bytes(round(rate * ms / 1000) * 2)

        raw_pcm = silence(350) + tone(380) + silence(320) + tone(380) + silence(400)
        wav = wav_bytes_from_pcm16(raw_pcm, rate)
        fmt = (48000, 1, (0, 2))  # Also exercises 24kHz -> 48kHz resampling
        text = '你好呀，今天过得怎么样？'
        boundaries = list(range(1, len(text) + 1))

        self.addCleanup(pet_voice.reset_cache)
        pet_voice.reset_cache()

        # 1. Pure-Python reference output
        py_pcm, py_ms, py_env = pet_voice._prepare_wav_for_sink_python(wav, fmt)
        self.assertTrue(py_pcm and 950 < py_ms < 1450 and len(py_env) > 20)
        py_weights = [1.0, 1.0, 1.0, 0.55, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0.35]
        py_tl = pet_voice._envelope_reveal_times_python(py_weights, py_ms, py_env)
        self.assertEqual(len(py_tl), len(boundaries))

        # 2. If native library is built, verify Rust FFI path runs & matches Python fallback tightly.
        if pet_voice.available():
            native_res = pet_voice._prepare_wav_for_sink_native(wav, fmt)
            self.assertIsNotNone(native_res)
            rs_pcm, rs_ms, rs_env = native_res
            self.assertTrue(rs_pcm)
            self.assertLessEqual(abs(rs_ms - py_ms), 30)
            self.assertLessEqual(abs(len(rs_env) - len(py_env)), 2)
            rs_tl = pet_voice.envelope_reveal_times(text, boundaries, rs_ms, rs_env)
            self.assertEqual(len(rs_tl), len(boundaries))
            self.assertEqual(rs_tl, sorted(rs_tl))
            self.assertTrue(all(abs(a - b) <= 50 for a, b in zip(rs_tl, py_tl)), (rs_tl, py_tl))

            # 3. Fault injection A: Rust FFI returns False -> seamlessly falls back to Python
            fake_lib = SimpleNamespace(
                umeko_pet_speech_prepare_tts=Mock(return_value=False),
                umeko_pet_speech_free_prepared=Mock(),
                umeko_pet_speech_align_timeline=Mock(return_value=False),
            )
            with patch.object(pet_voice, '_library', return_value=fake_lib):
                fb_pcm, fb_ms, fb_env = pet_voice.prepare_wav_for_sink(wav, fmt)
                fb_tl = pet_voice.envelope_reveal_times(text, boundaries, fb_ms, fb_env)
            self.assertTrue(fb_pcm and fb_ms == py_ms and fb_tl == py_tl)

            # 4. Fault injection B: Rust FFI raises OSError -> trips runtime fallback & STILL succeeds via Python
            crash_lib = SimpleNamespace(
                umeko_pet_speech_prepare_tts=Mock(side_effect=OSError('simulated native crash')),
                umeko_pet_speech_free_prepared=Mock(),
                umeko_pet_speech_align_timeline=Mock(side_effect=OSError('simulated native crash')),
            )
            with patch.object(pet_voice, '_library', return_value=crash_lib):
                fb_pcm2, fb_ms2, fb_env2 = pet_voice.prepare_wav_for_sink(wav, fmt)
                fb_tl2 = pet_voice.envelope_reveal_times(text, boundaries, fb_ms2, fb_env2)
            self.assertTrue(fb_pcm2 and fb_ms2 == py_ms and fb_tl2 == py_tl)
            diag = next(row for row in native_diagnostics.snapshot() if row['id'] == 'pet-speech')
            self.assertEqual(diag['status'], 'fallback')
            self.assertEqual(diag['stage'], 'runtime')

        # 5. Disabled native library via env var -> pure Python fallback succeeds cleanly
        pet_voice.reset_cache()
        with patch.dict(os.environ, {'UMEKO_DISABLE_PET_SPEECH': '1'}):
            pet_voice.reset_cache()
            self.assertFalse(pet_voice.available())
            off_pcm, off_ms, off_env = pet_voice.prepare_wav_for_sink(wav, fmt)
            off_tl = pet_voice.envelope_reveal_times(text, boundaries, off_ms, off_env)
        self.assertTrue(off_pcm and off_ms == py_ms and off_tl == py_tl)
