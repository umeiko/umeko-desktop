"""Offline voice import, routing and playback. Opus packets are generated in Rust."""

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch
import wave
import zipfile

from tests import test_desktop_pet as desktop
from app.pet_packs import import_pack, MAX_BYTES
from app.pet_voice import decode_audio
from app.pet_voice_pack import VoicePack


class VoiceTests(unittest.TestCase):
    setUpClass = classmethod(desktop.PetTests.setUpClass.__func__)
    wait = desktop.PetTests.wait

    def setUp(self):
        desktop.PetTests.setUp(self)
        self.folder = self.path / 'fixture'
        self.folder.mkdir()
        self.meta = self.folder / 'pet.json'
        self.spec = {'format': 'umeko-pet-voice', 'version': 1, 'manifest': 'voice/manifest.json'}
        self.data = {'format': 'umeko-pet', 'version': 1, 'id': 'voice-test', 'name': 'Voice',
                     'states': {'idle': 'one.png'}, 'voice': self.spec}
        desktop.PetTests.image(self).rename(self.folder / 'one.png')
        self.manifest = self.folder / self.spec['manifest']
        self.manifest.parent.mkdir()
        self.items = []
        for n, category in enumerate(('greet_boot', 'greet_boot', 'state_done')):
            name = f'{n}.wav'
            with wave.open(str(self.manifest.parent / name), 'wb') as wav:
                wav.setparams((1, 2, 8000, 0, 'NONE', ''))
                wav.writeframes(b'\x00\x10' * 800)
            self.items.append(dict(id=str(n), category=category, cn=f'中文{n}', jp=f'日本語{n}', file=name,
                                   sample_rate=8000, duration_sec=.1, envelope=[dict(open=i/5, form=0) for i in range(6)]))
        self.write()

    def write(self):
        self.meta.write_text(json.dumps(self.data), encoding='utf8')
        self.manifest.write_text(json.dumps(dict(items=self.items)), encoding='utf8')

    def archive(self, count=6, extra=None):
        path = self.path / 'test.zip'
        with zipfile.ZipFile(path, 'w') as z:
            for f in self.folder.rglob('*'):
                if f.is_file():
                    z.write(f, f.relative_to(self.folder))
            for n in range(count - 6):
                z.writestr(f'extra{n}.json', '{}')
            if extra:
                z.writestr(extra, 'bad')
        return path

    def test_limits_and_data_only(self):
        for name in ('bad.js', 'bad.py', '../bad.json'):
            with self.assertRaises(ValueError):
                import_pack(self.archive(extra=name), self.pet.pack_directory)
        link = zipfile.ZipInfo('link.json')
        link.external_attr = stat.S_IFLNK << 16
        with self.assertRaises(ValueError):
            import_pack(self.archive(extra=link), self.pet.pack_directory)
        with self.assertRaises(ValueError):
            import_pack(self.archive(257), self.pet.pack_directory)
        archive = self.archive(256)
        import_pack(archive, self.pet.pack_directory)
        self.assertEqual(sum(p.is_file() for p in self.pet.pack_directory.rglob('*')), 6)
        self.data.pop('voice')
        self.write()
        with self.assertRaises(ValueError):
            import_pack(self.archive(97), self.path / 'plain')
        with archive.open('wb') as f:
            f.truncate(MAX_BYTES + 1)
        with self.assertRaises(ValueError):
            import_pack(archive, self.path / 'large')

    def test_external_studio_manifest_and_event_route(self):
        root = Path(os.environ.get(
            'SAKIKO_LIVE2D_ROOT',
            Path(__file__).resolve().parents[2] / 'sakiko-live2d'))
        manifest = root / 'bundled_assets' / 'voice_pack' / 'sakiko_studio' / 'manifest.json'
        if not manifest.is_file():
            self.skipTest('sakiko studio bundle is not available')
        pack = self.pet.register_external_voice_pack(root)
        self.assertEqual(len(pack.items), 88)
        from app.pet_voice import decoder_available, decode_audio
        self.assertTrue(decoder_available())
        for row in pack.items.values():
            self.assertTrue(decode_audio(row['path'].read_bytes()), row['id'])
        self.pet.start()
        self.pet._set_external_active(True)
        with patch.object(self.pet._voice, 'play_clip', return_value=[0]) as play:
            self.assertTrue(self.pet.play_event('tap'))
            self.assertEqual(play.call_args.args[0]['category'], 'poke_mild')
        self.pet.configure({'speechVoiceMode': 'off'})
        self.assertFalse(self.pet.play_event('tap'))

    def test_external_assistant_arbitration_and_clock(self):
        root = Path(__file__).resolve().parents[2] / 'sakiko-live2d'
        if not root.is_dir():
            self.skipTest('needs sibling Sakiko checkout')
        pet = self.pet
        pet.start()
        pet.register_external_voice_pack(root)
        pet._set_external_active(True)
        pet.configure({'speechSoundEnabled': True, 'speechEngine': 'bibibobo'})
        messages = []
        pet.externalCaptionSync.connect(messages.append)
        with patch.dict(os.environ, UMEKO_PET_TEST_MUTE='1'):
            self.assertTrue(pet.play_event('tap'))
            self.wait(lambda: bool(messages))
            self.assertEqual(messages[0]['source'], 'studio')
            self.assertIn(messages[0]['itemId'], pet.event_voice_pack().items)
            pet.setAssistantCaptionActive(True)
            reply = 'A free-form reply'
            with patch.object(pet.event_voice_pack(), 'select', side_effect=AssertionError):
                pet.speakReply(reply, pet.speechBoundaries(reply))
                start = messages[-1]
                self.assertEqual(start['source'], 'bibibobo')
                self.assertTrue(start['envelope'])
                self.assertEqual(start['text'], reply)
                pet.interact('tap')
                pet.interact('hover')
                pet.notifyDragReturn()
                self.assertIs(start, messages[-1])
                self.wait(lambda: messages[-1]['phase'] == 'sync')
                pet.configure({'speechSoundEnabled': False})
                self.assertEqual(messages[-1]['phase'], 'cancel')
                self.assertEqual(messages[-1]['utteranceId'], start['utteranceId'])
                pet._sync_external_presentation()
                self.assertEqual(messages[-1]['phase'], 'cancel')

    def test_undeclared_data_and_corrupt_voice(self):
        for extra in ('README.md', 'LICENSE.txt', '.DS_Store'):
            dest = self.path / (extra + '-dest')
            import_pack(self.archive(extra=extra), dest)
            self.assertFalse((dest / 'voice-test' / extra).exists())
        for i in range(257):
            (self.folder / str(i)).touch()
        import_pack(self.meta, self.pet.pack_directory)
        (self.pet.pack_directory / 'voice-test/voice/manifest.json').write_text('invalid')
        self.pet.load_packs()
        self.assertIn('voice-test', self.pet._packs)
        self.assertNotIn('voice-test', self.pet.list_pet_voice_packs())
        self.items[0]['file'] = 'invalid.ogg'
        (self.manifest.parent / 'invalid.ogg').write_bytes(b'OggSOpusHead')
        self.write()
        with self.assertRaises(ValueError):
            import_pack(self.meta, self.path / 'invalid')

    def test_ambient_events_preserve_reply(self):
        pet = self.pet
        pet.start()
        captions = []
        pet.reaction.connect(captions.append)
        with patch.object(pet, 'active_voice_pack') as pack, patch.object(pet._voice, 'play_clip') as play:
            pack.return_value.select.return_value = {'cn': '回应'}
            pet.play_event('hover')
            self.assertEqual(captions, ['回应'])
            pet.setAssistantCaptionActive(True)
            for name in ('hover', 'done', 'idle'):
                pet.play_event(name)
            play.assert_called_once()
            pet.play_event('boot', caption=True)
            self.assertEqual(captions[-2:], ['', '回应'])

    def test_event_caption_and_disabled_audio(self):
        self.items[0]['category'] = 'poke_mild'
        self.data['dialogue'] = {'tap': ['different']}
        self.write()
        import_pack(self.meta, self.pet.pack_directory)
        pet = self.pet
        pet.load_packs()
        pet.start()
        captions = []
        pet.reaction.connect(captions.append)
        with patch.object(pet._voice, 'play_clip') as play:
            pet.configure({'appearance': 'voice-test'})
            pet.interact('tap')
            self.assertEqual(captions[-1], play.call_args.args[0]['cn'])
            self.assertEqual(captions[-1], '中文0')
            pet._activity['state'] = 'done'
            pet.changed.emit()
            self.assertEqual(captions[-1], '中文2')
        with patch('app.pet_voice._library', return_value=None):
            self.assertEqual(pet.speakReply('中文2', [1, 2, 3]), [])

    def test_locked_animation_detaches_and_reimports(self):
        from PySide6.QtCore import QTimer
        import shutil

        pet = self.pet
        pet.start()
        import_pack(self.meta, pet.pack_directory)
        pet.load_packs()
        pet._voice._sink = Mock()
        pet._voice._format = (48000, 1, (0, 2))
        pet.configure({'appearance': 'voice-test'})
        self.wait(lambda: pet._voice._buffer is not None)
        folder = pet.pack_directory / 'voice-test'
        released = []
        rename = Path.rename

        def locked(path, target):
            if not released:
                QTimer.singleShot(0, lambda: released.append(True))
                raise PermissionError('animated image still open')
            return rename(path, target)

        with patch.object(Path, 'rename', locked), patch.object(shutil, 'rmtree', side_effect=PermissionError):
            pet.handle('removeAppearance', {'id': 'voice-test'})
            self.assertTrue(released)
            self.assertFalse(folder.exists())
            self.assertIsNone(pet._voice._buffer)
            self.assertTrue(list(pet.pack_directory.glob('.removing-*')))
        import_pack(self.meta, pet.pack_directory)
        self.wait(lambda: not list(pet.pack_directory.glob('.removing-*')))
        self.assertTrue((folder / 'pet.json').is_file())

    def test_v2(self):
        from PIL import Image
        Image.new('RGBA', (512, 512), 'red').save(self.folder / 'atlas.png')
        self.data.update(version=2, live={'rig': 'rig.json', 'atlas': 'atlas.png', 'hit': 'atlas.png'})
        rig = dict(format='umeko-live25d', version=1, canvas=[1024, 1024], atlas=[512, 512],
                   layers=[dict(id='face_base', rect=[100, 100, 200, 200], atlasRect=[0, 0, 200, 200],
                                uv=[0, 0, .39, .39], pivot=[200, 200], mode=2, anchorY=.5, mesh=[8, 8])])
        (self.folder / 'rig.json').write_text(json.dumps(rig))
        self.write()
        import_pack(self.archive(), self.pet.pack_directory)
        self.pet.load_packs()
        self.assertIn('voice-test', self.pet.list_pet_voice_packs())

    def test_bad_metadata(self):
        (self.manifest.parent / 'bad.ogg').write_bytes(b'OggS')
        for change in [dict(id='1'), dict(file='1.wav'), dict(file='../one.png'), dict(file='bad.ogg'),
                       dict(cn=' '), dict(duration_sec=.13, envelope=self.items[0]['envelope'] * 1 + self.items[0]['envelope'][:2]),
                       dict(sample_rate=44100), dict(duration_sec=float('nan')), dict(envelope=[]),
                       dict(envelope=[dict(open=True, form=0)]*6), dict(envelope=[dict(open=0, form=-2)]*6)]:
            with self.subTest(change=change), patch.dict(self.items[0], change):
                self.write()
                with self.assertRaises(ValueError):
                    VoicePack(self.folder, self.spec)

    def test_import_selection_preview_reply_and_removal(self):
        pet = self.pet
        pet.start()
        token = pet.handle('importAppearance', {'path': str(self.meta)})['importId']
        self.wait(lambda: not pet.importing)
        self.assertEqual(pet.state['lastImportId'], token)
        self.assertEqual(pet.config['appearance'], 'yanami')
        captions = []
        pet.reaction.connect(captions.append)
        with patch.object(pet._voice, 'play_clip') as play, patch.object(pet._voice, 'play') as beep:
            pet.speakReply('你好', [1])
            beep.assert_called_once()
            play.assert_not_called()
            pet.handle('selectAppearance', {'id': pet.state['lastImportedId']})
            first = play.call_args.args[0]
            self.assertEqual(first['category'], 'greet_boot')
            self.assertEqual(captions[-1], first['cn'])
            pet.handle('previewSpeech', {})
            self.assertNotEqual(play.call_args.args[0]['id'], first['id'])
            pet.assistantSpeech.connect(lambda text: pet.speakReply(text, [1]))
            pet.assistantSpeech.emit('工作完成了')
            item, text, _ = play.call_args.args
            self.assertEqual((item['id'], text), ('2', '工作完成了'))
            beep.assert_called_once()
            pet.configure({'speechVoiceMode': 'default_beep'})
            pet.speakReply('你好', [1])
            self.assertEqual(beep.call_count, 2)
            for patch_data in ({'speechVoiceMode': 'off'}, {'speechVoiceMode': 'follow_pack', 'speechSoundEnabled': False},
                               {'visible': False, 'speechSoundEnabled': True}):
                pet._voice._envelope = [1.]
                pet.configure(patch_data)
                self.assertFalse(pet._voice._envelope)
                pet.speakReply('你好', [1])
            self.assertEqual(beep.call_count, 2)
            self.assertEqual(play.call_count, 3)
            pet.configure({'visible': True})
            pet._voice._envelope = [1.]
            pet.handle('removeAppearance', {'id': 'voice-test'})
            self.assertFalse(pet._voice._envelope)
            self.assertEqual(pet.list_pet_voice_packs(), {})

    def test_events(self):
        pet = self.pet
        pet.start()
        events = []
        pet.play_event = events.append
        for kind in ('tap', 'hover', 'drag'):
            pet.interact(kind)
        pet._rare_idle = True
        pet.reaction.emit('private')
        pet.changed.emit()
        pet._rare_idle = False
        self.assertEqual(events, ['tap', 'hover', 'drag'])
        events.clear()
        pet.play_event = lambda name, **kwargs: events.append(name)
        for state in ('thinking', 'working', 'waiting', 'done', 'error', 'idle'):
            pet._activity['state'] = state
            pet.changed.emit()
        self.assertEqual(events, ['done', 'error'])
        events.clear()
        pet._activity['state'] = 'done'
        pet.changed.emit()
        events.clear()
        pet._activity['state'] = 'idle'
        pet.changed.emit()
        self.assertEqual(events, [])
        events.clear()
        record = Mock(busy=True, approval='private', network_retry=True)
        with patch.object(pet.b, '_pool', Mock(records={'a': record}), create=True):
            pet._activity.update(state='waiting', activeSubagents=1)
            pet.changed.emit()
            record.approval = None
            pet.voice_bridge.sync()
            record.network_retry = False
            pet.voice_bridge.sync()
        self.assertEqual(events, ['waiting_approval', 'waiting_network_retry'])
        events.clear()
        pet.reminderPresented.emit([{'title': 'private'}])
        pet.reminderPresented.emit([{'overdue': True}])
        with patch.object(pet.reminders, 'handle', return_value={'items': [{'id': 'a', 'completed': True}]}):
            pet.voice_bridge.reminders_changed()
            pet.voice_bridge.reminders_changed()
        pet.restoreRequested.emit()
        pet.voice_bridge.report_work()
        pet.voice_bridge.notify_file_drop()
        pet.voice_bridge.notify_drag_return()
        self.assertEqual(events, ['umeko_reminder', 'reminder_overdue', 'reminder_completed',
                                  'open_main_window', 'work_report', 'file_dropped', 'interact_drag_return'])

    def _voice_event_pack(self, item=None):
        pack = Mock()
        pack.select.return_value = item or {'cn': '测试语音', 'duration_sec': .1, 'envelope': []}
        return pack

    def test_auto_pacing_guards_reaction_and_records_only_started_clips(self):
        pet = self.pet
        pet.start()
        pack = self._voice_event_pack()
        captions = []
        pet.reaction.connect(captions.append)
        clock = [100.0]
        with patch.object(pet, 'active_voice_pack', return_value=pack), \
                patch.object(pet._voice, 'play_clip', return_value=[]), \
                patch('app.desktop_pet.time.monotonic', side_effect=lambda: clock[0]):
            self.assertTrue(pet.play_event('done', auto=True))
            self.assertEqual(captions, ['测试语音'])
            self.assertIsNone(pet._last_auto_speech_at)
            pet._voice.started.emit('测试语音', 100)
            clock[0] = 119.9
            self.assertFalse(pet.play_event('done', auto=True))
            self.assertEqual(captions, ['测试语音'])
            clock[0] = 120.0
            self.assertTrue(pet.play_event('done', auto=True))
            pet.setAssistantCaptionActive(True)
            clock[0] = 200.0
            self.assertFalse(pet.play_event('done', auto=True))
            pet.setAssistantCaptionActive(False)
            with patch.object(pet._voice, 'is_busy', return_value=True):
                self.assertFalse(pet.play_event('done', auto=True))

    def test_auto_pacing_does_not_charge_unavailable_or_unscheduled_clip(self):
        pet = self.pet
        pet.start()
        pack = self._voice_event_pack()
        captions = []
        pet.reaction.connect(captions.append)
        with patch.object(pet, 'active_voice_pack', return_value=pack), \
                patch('app.pet_voice.decoder_available', return_value=False), \
                patch('app.desktop_pet.time.monotonic', return_value=100.0):
            self.assertFalse(pet.play_event('done', auto=True))
            self.assertIsNone(pet._last_auto_speech_at)
            self.assertEqual(captions, [])
        pack.select.return_value = None
        with patch.object(pet, 'active_voice_pack', return_value=pack), \
                patch.object(pet._voice, 'play_clip', return_value=None), \
                patch('app.desktop_pet.time.monotonic', return_value=100.0):
            self.assertFalse(pet.play_event('done', auto=True))
            self.assertIsNone(pet._last_auto_speech_at)
            self.assertEqual(captions, [])

    def test_persistent_waiting_speech_retries_while_active_and_drops_when_cleared(self):
        pet = self.pet
        pet.start()
        pack = self._voice_event_pack()
        clock = [10.0]
        with patch.object(pet, 'active_voice_pack', return_value=pack), \
                patch.object(pet._voice, 'play_clip', return_value=[]), \
                patch('app.desktop_pet.time.monotonic', side_effect=lambda: clock[0]), \
                patch.object(pet.b, '_pool', Mock(records={'a': Mock(busy=True, approval='private', network_retry=False)}), create=True):
            pet._last_auto_speech_at = 0.0
            pet._activity['state'] = 'waiting'
            pet.voice_bridge.sync()
            self.assertEqual(pet.voice_bridge._pending_persistent, 'waiting_approval')
            clock[0] = 21.0
            pet.voice_bridge.sync()
            self.assertIsNone(pet.voice_bridge._pending_persistent)
            pet._voice.started.emit('测试语音', 100)
            pet.b._pool.records['a'].approval = None
            pet.voice_bridge.sync()
            self.assertEqual(pet._last_auto_speech_at, 21.0)

        pet = self.pet
        pet.start()
        pack = self._voice_event_pack()
        clock = [10.0]
        record = Mock(busy=True, approval='private', network_retry=False)
        with patch.object(pet, 'active_voice_pack', return_value=pack), \
                patch.object(pet._voice, 'play_clip', return_value=[]), \
                patch('app.desktop_pet.time.monotonic', side_effect=lambda: clock[0]), \
                patch.object(pet.b, '_pool', Mock(records={'a': record}), create=True):
            pet._last_auto_speech_at = 0.0
            pet._activity['state'] = 'waiting'
            pet.voice_bridge.sync()
            record.approval = None
            pet._activity['state'] = 'idle'
            clock[0] = 21.0
            pet.voice_bridge.sync()
            self.assertIsNone(pet.voice_bridge._pending_persistent)

    def test_decoded_clip_is_busy_until_gui_delivery(self):
        from concurrent.futures import Future

        voice = self.pet._voice
        voice._pending = Future()
        voice._pending.set_result(None)
        self.assertTrue(voice.is_busy())
        voice._pending = None
        self.assertFalse(voice.is_busy())

    def test_sink_state_change_clears_busy_for_idle_and_stopped(self):
        from PySide6.QtMultimedia import QAudio

        voice = self.pet._voice
        finished = []
        voice.finished.connect(lambda: finished.append(True))
        prev_sink, prev_buf = voice._sink, voice._buffer
        try:
            voice._sink = Mock()
            for terminal in (QAudio.State.IdleState, QAudio.State.StoppedState):
                voice._buffer = Mock(atEnd=Mock(return_value=True))
                voice._playing_active = True
                self.assertTrue(voice.is_busy())
                voice._sink.state.return_value = QAudio.State.ActiveState
                voice._on_sink_state_changed()
                self.assertTrue(voice.is_busy())
                voice._sink.state.return_value = terminal
                voice._on_sink_state_changed()
                self.assertFalse(voice.is_busy())
            self.assertEqual(len(finished), 2)
        finally:
            voice._sink = prev_sink
            voice._buffer = prev_buf
            voice._playing_active = False

    def test_open_registers_qaudio_state_for_state_changed_signal(self):
        import subprocess
        import sys

        script = (
            "from PySide6.QtCore import QCoreApplication, QTimer\n"
            "from app.pet_voice import PetVoice\n"
            "app = QCoreApplication([])\n"
            "v = PetVoice(None)\n"
            "v.set_volume(0.0)\n"
            "v._open()\n"
            "assert v._audio_state_enum is not None\n"
            "if v._sink is not None and v._format is not None:\n"
            "    rate, ch, (_, sample_bytes) = v._format\n"
            "    pcm = b'\\x00' * max(64, (rate * ch * sample_bytes) // 10)\n"
            "    done = []\n"
            "    v.finished.connect(lambda: (done.append(True), app.quit()))\n"
            "    assert v.play_pcm('t', pcm, 100, [])\n"
            "    QTimer.singleShot(2500, app.quit)\n"
            "    app.exec()\n"
            "    assert done and not v.is_busy(), f'done={done} busy={v.is_busy()} state={v._sink.state()}'\n"
            "print('OK')\n"
        )
        proc = subprocess.run(
            [sys.executable, '-c', script],
            cwd=str(Path(__file__).resolve().parents[1]),
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertNotIn('TypeError', proc.stderr)
        self.assertIn('OK', proc.stdout)

    def test_builtin_hover_keeps_active_motion(self):
        pet = self.pet
        pet.start()
        self.assertIsNone(pet.active_voice_pack())
        for state in ('thinking', 'working'):
            pet._last_interaction_kind = ''
            pet.motion.state = pet.motion.target = state
            pet.interact('hover')
            self.assertEqual(pet.motion.target, state)

    def install_catalog_zip(self, path, identifier, version):
        import hashlib
        import shutil

        pet = self.pet
        pet.assistant.close()
        pet.assistant = None
        pet.start()
        pet._voice._sink = Mock()
        pet._voice._format = (48000, 1, (0, 2))
        from PySide6.QtCore import QEventLoop, QTimer

        samples, events, starts, banner = [], [], [], []
        pet._voice.started.connect(lambda text, duration: starts.append(text))
        pet.skinCatalogChanged.connect(lambda: banner.append(pet.skinCatalogState['progressPercent']))
        pet.reaction.connect(events.append)
        pet._entries[identifier] = {
            'id': identifier, 'version': version, 'download': 'dist/pet.zip',
            'bytes': path.stat().st_size, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
        }
        queue = pet._queue_catalog_progress

        def observe(cancel, text, percent):
            samples.append((text, percent))
            queue(cancel, text, percent)

        def fetch(repo, relative, dest, *args, **kwargs):
            shutil.copyfile(path, dest)

        with patch.object(pet.catalog, '_fetch_from_repo', fetch), \
                patch.object(pet, '_queue_catalog_progress', observe), \
                patch.object(pet, 'play_event', wraps=pet.play_event) as play:
            loop = QEventLoop()
            timer = QTimer(loop)
            timer.setSingleShot(True)
            timer.timeout.connect(loop.quit)
            pet.skinCatalogChanged.connect(lambda: None if pet.importing else loop.quit())
            pet.installSkin('pet', identifier)
            timer.start(180000)
            loop.exec()
            self.assertFalse(pet.importing, 'catalog installation timed out')
            pet._future.result()
            self.wait(lambda: bool(starts))
            self.assertEqual(starts, list(filter(bool, events)))
            if samples:
                self.assertTrue(any(value >= 0 for value in banner), banner)
            self.assertEqual(pet.config['appearance'], identifier)
            self.assertIsNotNone(pet.active_voice_pack())
            play.assert_called_once_with('boot', caption=True)
            self.assertEqual(len(list(filter(bool, events))), 1)
            events.clear()
            pet.voice_bridge.previous = 'done'
            pet._activity['state'] = 'idle'
            pet.voice_bridge.sync()
            self.assertEqual(events, [])
            self.assertEqual(play.call_count, 1)
        return samples

    def test_voice_catalog_install_switches_and_greets(self):
        self.install_catalog_zip(self.archive(), self.data['id'], '1.0.0')

    @unittest.skipUnless(os.environ.get('UMEKO_SAKIKO_ZIP'), 'needs local Sakiko archive')
    def test_sakiko_catalog_opus_progress_and_greeting(self):
        from app.pet_voice import decoder_available

        self.assertTrue(decoder_available())
        path = Path(os.environ['UMEKO_SAKIKO_ZIP'])
        with zipfile.ZipFile(path) as archive:
            data = json.loads(archive.read('pet.json'))
        samples = self.install_catalog_zip(path, data['id'], data.get('packVersion', '1.0.0'))
        self.assertEqual(samples, [(f'正在校验语音 ({i} / 88)', i * 100 // 88) for i in range(1, 89)])

    def test_interaction_cooldowns_are_per_kind_and_hover_keeps_motion(self):
        pet = self.pet
        pet.start()
        clock = [0.0]
        pack = self._voice_event_pack()
        with patch.object(pet, 'active_voice_pack', return_value=pack), \
                patch.object(pet, 'play_event') as play, \
                patch('app.desktop_pet.time.monotonic', side_effect=lambda: clock[0]):
            pet.motion.target = 'working'
            pet.motion.state = 'working'
            pet.interact('hover')
            self.assertEqual(pet.motion.target, 'working')
            clock[0] = 10.0
            pet.interact('hover')
            clock[0] = 15.0
            pet.interact('hover')
            self.assertEqual([c.args[0] for c in play.call_args_list], ['hover', 'hover'])
            clock[0] = 0.0
            pet.interact('tap')
            clock[0] = 1.0
            pet.interact('tap')
            clock[0] = 1.5
            pet.interact('tap')
            self.assertEqual([c.args[0] for c in play.call_args_list].count('tap'), 2)
            before_drag = play.call_count
            pet.interact('drag')
            self.assertEqual(play.call_count, before_drag)
            pet.notifyDragReturn()
            clock[0] = 6.4
            pet.notifyDragReturn()
            clock[0] = 6.5
            pet.notifyDragReturn()
            self.assertEqual([c.args[0] for c in play.call_args_list].count('interact_drag_return'), 2)

    def test_pcm_envelope_and_late_completion(self):
        pack = VoicePack(self.folder, self.spec)
        for item in (pack.select(item_id='1'), pack.select('中文1'), pack.select('日本語1')):
            self.assertEqual(item['id'], '1')
        pcm = decode_audio(item['path'].read_bytes())
        self.assertEqual(len(pcm), 9600)
        self.assertTrue(any(pcm))
        voice = self.pet._voice
        voice._clock = Mock()
        voice._clock.elapsed.return_value = 25
        voice._envelope_hop_ms = 1000/60
        voice._envelope = [0, .2, .6]
        self.assertAlmostEqual(self.pet.speechAmplitude(), .4)
        generation = voice._generation
        voice.stop()
        voice._start_clip(generation, pcm)
        self.assertIsNone(voice._buffer)
        self.assertEqual(self.pet.speechAmplitude(), 0)

    def test_gui_selects_only_own_import_once(self):
        subprocess.run([sys.executable, '-c', GUI, str(self.meta)], cwd=Path(__file__).resolve().parents[1],
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                       env=dict(os.environ, QT_QPA_PLATFORM='offscreen'), check=True, timeout=30)


GUI = """
from pathlib import Path
from PySide6.QtCore import QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine
app = QGuiApplication([])
import sys
from unittest.mock import Mock
from tests.test_desktop_pet import PetTests
from PySide6.QtCore import QEventLoop, QTimer
PetTests.setUpClass()
case = PetTests()
case.setUp()
pet = case.pet
pet.configure({"soulEnabled": False})
voice = pet._voice
voice._sink = Mock()
voice._format = (48000, 1, (0, 2))
captions = []
pet.reaction.connect(captions.append)
engine = QQmlEngine()
engine.rootContext().setContextProperty('manager', case.manager)
component = QQmlComponent(engine)
component.setData(b'''
import QtQuick
Settings {
    sdk: QtObject {
        property bool active: true
        property real scale: 1
        property var colors: ({})
        signal response(string id, var value)
        function t(s) {return s}
        function call(method,args) {return manager.settingsCall("desktop-pet",method,JSON.stringify(args))}
    }
    Connections {
        target: manager
        function onResponse(id, value) {sdk.response(id,value)}
    }
    function runImport(path){return call("importAppearance",{path:path})}
}
''', QUrl.fromLocalFile(str(Path('umeko-plugins/desktop-pet/qml/Test.qml').resolve())))
root = component.create()
assert root is not None, component.errorString()
try:
    assert root.runImport(sys.argv[1])
    loop = QEventLoop()
    voice.started.connect(loop.quit)
    QTimer.singleShot(10000, loop.quit)
    loop.exec()
    assert voice._buffer is not None, (root.property('error'),pet.config['appearance'])
    assert pet.config['appearance'] == 'voice-test'
    assert captions[-1] == voice._text and captions[-1] in ('中文0','中文1')
    voice._sink.start.assert_called_once()
finally:
    case.doCleanups()
"""
