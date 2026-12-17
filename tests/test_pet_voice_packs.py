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
        self.assertEqual(events, ['tap', 'hover', 'drag', 'rareIdle'])
        events.clear()
        for state in ('thinking', 'working', 'waiting', 'done', 'error', 'idle'):
            pet._activity['state'] = state
            pet.changed.emit()
        self.assertEqual(events, ['thinking', 'working', 'waiting', 'done', 'error', 'idle'])
        events.clear()
        record = Mock(busy=True, approval='private', network_retry=True)
        with patch.object(pet.b, '_pool', Mock(records={'a': record}), create=True):
            pet._activity.update(state='waiting', activeSubagents=1)
            pet.changed.emit()
            record.approval = None
            pet.voice_bridge.sync()
            record.network_retry = False
            pet.voice_bridge.sync()
        self.assertEqual(events, ['waiting_approval', 'waiting_network_retry', 'subagent_working'])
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
