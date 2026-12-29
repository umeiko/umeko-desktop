"""Lifecycle, no-history activity observation, imports and Widget Agent RPC."""
import copy
import json
import os
import tempfile
import unittest
import zipfile
from unittest.mock import Mock, patch
from pathlib import Path
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QCoreApplication, QObject, Signal
from PySide6.QtGui import QImage, QColor

from app.desktop_pet import PetMotion
from app.desktop_plugins import DesktopPlugins
from app.pet_packs import import_pack, read_pack
from tests.test_desktop_plugins import Host


class MotionTests(unittest.TestCase):
    def test_latest_activity_wins_only_after_minimum_and_pause(self):
        now=[0.0]
        motion=PetMotion(lambda:now[0])
        for t,state in [(1,'thinking'),(2,'working'),(2.99,'waiting')]:
            now[0]=t;motion.request(state);self.assertFalse(motion.step())
        now[0]=3;self.assertTrue(motion.step());self.assertEqual(motion.state,'waiting')
        now[0]=4;motion.request('error');self.assertFalse(motion.step())
        now[0]=6;self.assertFalse(motion.step(paused=True))
        now[0]=7;self.assertTrue(motion.step());self.assertEqual(motion.state,'error')

    def test_click_queues_without_cutting_short_current_animation(self):
        now=[0.0];motion=PetMotion(lambda:now[0]);motion.interact('done',3)
        now[0]=2.9;self.assertFalse(motion.step())
        now[0]=3;self.assertTrue(motion.step());self.assertEqual(motion.state,'done')
        now[0]=5.99;self.assertFalse(motion.step())
        now[0]=6;self.assertTrue(motion.step());self.assertEqual(motion.state,'idle')


class PetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QCoreApplication.instance() or QCoreApplication([])
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name).resolve();self.host=Host(self.path)
        self.manager=DesktopPlugins(self.host);self.addCleanup(self.manager.close)
        self.pet=self.manager.pet
        self.manager.reminders.start()
    def wait(self,predicate):
        import time
        until=time.monotonic()+10
        while time.monotonic()<until:
            self.app.processEvents()
            if predicate():return
            time.sleep(.01)
        self.fail('Pet request timed out')
    def image(self,name='sample.png'):
        path=self.path/name;image=QImage(32,48,QImage.Format_ARGB32);image.fill(QColor('transparent'))
        image.setPixelColor(16,24,QColor('blue'));self.assertTrue(image.save(str(path)));return path
    def control(self):
        from app.umeko_control import UmekoControl
        control=UmekoControl.__new__(UmekoControl);QObject.__init__(control)
        control.b=self.host;control.jobs={}
        control.operations=json.loads((self.host.root/'runtime/umeko-operations.json').read_text(encoding='utf-8'))['operations']
        self.host.desktopPlugins=self.manager
        return control
    def rpc(self,control,method,args=None):
        value=control.execute({'operation':'widgets.call','arguments':{'id':'desktop-pet','method':method,'arguments':args or {}}})
        self.assertTrue(value['ok'],value)
        self.wait(lambda:self.manager.bridge.calls[value['requestId']]['status']!='running')
        return control.execute({'operation':'widgets.result','arguments':{'requestId':value['requestId']}})['result']
    def test_only_moving_d3d11_windows_skip_the_frame_wait(self):
        from PySide6.QtGui import QSurfaceFormat
        from PySide6.QtQuick import QQuickWindow, QSGRendererInterface
        api = QSGRendererInterface.GraphicsApi
        windows = (Mock(), Mock())
        for window in windows:
            surface = QSurfaceFormat()
            surface.setSwapInterval(1)
            surface.setAlphaBufferSize(8)
            window.requestedFormat.return_value = surface
        with patch.object(QQuickWindow, 'graphicsApi', return_value=api.Software):
            self.pet.prepareWindows(*windows)
        for window in windows:
            window.setFormat.assert_not_called()
        with patch.object(QQuickWindow, 'graphicsApi', return_value=api.Direct3D11):
            self.pet.prepareWindows(*windows)
        for window in windows:
            window.setFormat.assert_called_once()
            updated = window.setFormat.call_args.args[0]
            self.assertEqual(updated.swapInterval(), 0)
            self.assertEqual(updated.alphaBufferSize(), 8)

    def test_default_visible_and_pinned_no_process_and_application_lifetime(self):
        self.assertTrue(self.manager.enabled('desktop-pet'));self.assertTrue(self.pet.running);self.assertTrue(self.pet.visible)
        self.assertTrue(self.pet.config['alwaysOnTop'])
        worker=self.manager.workers['desktop-pet'];self.assertNotIn('process',worker)
        self.host._view.key='next';self.host._view.id='second';self.host.viewChanged.emit()
        self.assertIs(self.manager.workers['desktop-pet'],worker)
        self.manager.setEnabled('desktop-pet',False);self.assertFalse(self.pet.running);self.assertFalse(self.pet.visible);self.assertFalse(self.pet.timer.isActive())
        self.manager.setEnabled('desktop-pet',True);self.assertTrue(self.pet.visible)
        self.manager.close();self.assertFalse(self.pet.running)
    def test_removed_pet_completion_sound_settings_do_not_reset_pet_preferences(self):
        self.manager.settings.setdefault('config', {})['desktop-pet'] = {
            'speechSoundEnabled': True, 'speechPitch': 4, 'size': 224,
            'taskCompletionSoundEnabled': True, 'taskCompletionSoundPath': 'old.wav',
        }
        self.assertTrue(self.manager.save())
        self.manager.close()
        reopened = DesktopPlugins(self.host)
        self.addCleanup(reopened.close)
        self.assertTrue(reopened.pet.config['speechSoundEnabled'])
        self.assertEqual(reopened.pet.config['speechPitch'], 4)
        self.assertEqual(reopened.pet.config['size'], 224)
        self.assertNotIn('taskCompletionSoundEnabled', reopened.pet.config)
        self.assertNotIn('taskCompletionSoundPath', reopened.pet.config)

    def test_speech_settings_and_unicode_glyph_boundaries(self):
        self.assertTrue(self.pet.config['speechSoundEnabled'])
        self.assertEqual(self.pet.config['speechPitch'], 0)
        self.assertEqual(self.pet.config['speechIntervalMs'], 95)
        self.assertEqual(self.pet.config['speechVoice'], 'fish')
        self.assertEqual(self.pet.speechBoundaries('你好👩‍🚀é'), [1, 2, 7, 9])
        with self.assertRaises(ValueError):
            self.pet.configure({'speechPitch': 13})
        with self.assertRaises(ValueError):
            self.pet.configure({'speechIntervalMs': 49})
        with self.assertRaises(ValueError):
            self.pet.configure({'speechVoice': 'unknown'})
        for patch in ({'speechLanguage': 'cn'}, {'speechInstruct': '字'*201}, {'speechInstruct': 42}):
            with self.assertRaises(ValueError):
                self.pet.configure(patch)
        control = self.control()
        changes = {'speechSoundEnabled': True, 'speechPitch': -6, 'speechVoice': 'lumo', 'speechIntervalMs': 120,
                   'speechLanguage': 'chinese', 'speechInstruct': '语气轻快'}
        self.assertTrue(self.rpc(control, 'configure', changes)['ok'])
        state = self.rpc(control, 'status')['result']['config']
        self.assertEqual({name: state[name] for name in changes}, changes)

    def test_explicitly_muted_pet_stays_muted_after_reopening(self):
        self.pet.configure({'speechSoundEnabled': False, 'speechLanguage':'english', 'speechInstruct':' Calm '})
        self.manager.close()
        reopened = DesktopPlugins(self.host)
        self.addCleanup(reopened.close)
        self.assertFalse(reopened.pet.config['speechSoundEnabled'])
        self.assertEqual(reopened.pet.config['speechLanguage'], 'english')
        self.assertEqual(reopened.pet.config['speechInstruct'], 'Calm')
    def test_whale_builtin_has_live2d_rig_and_cannot_be_replaced(self):
        appearances = {row['id']: row for row in self.pet.appearances}
        self.assertTrue(appearances['yanami']['builtin'])
        self.assertTrue(appearances['whale-girl']['builtin'])
        self.assertTrue(appearances['whale-girl']['live'])
        pack = self.host.root/'umeko-plugins/desktop-pet/assets/whale-girl'
        checked = read_pack(pack, check=True)
        self.assertEqual(checked['version'], 2)
        self.assertGreaterEqual(checked['liveInfo']['layers'], 40)
        self.pet.configure({'appearance':'whale-girl'})
        self.assertEqual(self.pet.state['liveVersion'], 2)
        self.assertTrue(self.pet.state['liveAtlas'].endswith('/whale-girl/live/atlas.png'))
        self.assertTrue(self.pet.state['liveFaces'].endswith('/whale-girl/live/faces.png'))
        with self.assertRaises(ValueError):self.pet.handle('removeAppearance', {'id':'whale-girl'})
        forged = self.path/'forged';forged.mkdir()
        (forged/'pet.json').write_text(json.dumps({'format':'umeko-pet','version':1,'id':'whale-girl','name':'forged','states':{'idle':'one.png'}}))
        (forged/'one.png').write_bytes(self.image().read_bytes())
        self.pet.begin_import(str(forged/'pet.json'))
        self.wait(lambda:not self.pet.importing)
        self.assertIn('id', self.pet.last_error)
        self.assertEqual(self.pet._packs['whale-girl']['directory'], pack)
        self.manager.close();second=DesktopPlugins(self.host);self.addCleanup(second.close)
        self.assertEqual(second.pet.config['appearance'],'whale-girl')
    def test_removed_doubao_appearance_migrates_to_yanami_preserving_settings(self):
        self.assertNotIn('doubao', {row['id'] for row in self.pet.appearances})
        self.assertFalse(self.rpc(self.control(), 'selectAppearance', {'id': 'doubao'})['ok'])
        self.manager.close()
        self.manager.settings.setdefault('config', {})['desktop-pet'] = {
            **self.pet.config,
            'appearance': 'doubao',
            'size': 240,
            'soulEnabled': True,
        }
        self.manager.save()
        second = DesktopPlugins(self.host)
        self.addCleanup(second.close)
        self.assertEqual(second.pet.config['appearance'], 'yanami')
        self.assertEqual(second.pet.config['size'], 240)
        self.assertTrue(second.pet.config['soulEnabled'])

    def test_builtin_komari_has_live2d_rig_and_persists_selection(self):
        packs = {row['id']:row for row in self.pet.appearances}
        self.assertTrue(packs['yanami']['builtin'])
        self.assertTrue(packs['komari']['builtin'])
        self.assertTrue(packs['komari']['live'])
        pack = read_pack(self.host.root/'umeko-plugins/desktop-pet/assets/komari', check=True)
        self.assertEqual(pack['version'], 2)
        self.assertGreaterEqual(pack['liveInfo']['layers'], 40)
        control = self.control()
        self.assertTrue(self.rpc(control,'selectAppearance',{'id':'komari'})['ok'])
        self.assertEqual(self.pet.state['appearance'],'komari')
        self.assertEqual(self.pet.state['name'],'小鞠知花')
        self.assertEqual(self.pet.state['liveVersion'], 2)
        self.assertTrue(self.pet.state['liveAtlas'].endswith('/komari/live/atlas.png'))
        self.assertFalse(self.rpc(control,'removeAppearance',{'id':'komari'})['ok'])
        self.pet.configure({'visible':False, 'alwaysOnTop':False})
        self.manager.close()
        second = DesktopPlugins(self.host);self.addCleanup(second.close)
        self.assertEqual(second.pet.config['appearance'],'komari')
        self.assertFalse(second.pet.visible)
        self.assertFalse(second.pet.config['alwaysOnTop'])
    def test_tiara_has_live2d_rig_and_is_protected(self):
        packs={row['id']:row for row in self.pet.appearances}
        self.assertTrue(packs['tiara']['builtin'])
        self.assertTrue(packs['tiara']['live'])
        self.assertEqual(packs['tiara']['name'],'马剃天爱星')
        pack=read_pack(self.host.root/'umeko-plugins/desktop-pet/assets/tiara',check=True)
        self.assertEqual(pack['version'], 2)
        self.assertGreaterEqual(pack['liveInfo']['layers'], 40)
        control=self.control()
        self.assertTrue(self.rpc(control,'selectAppearance',{'id':'tiara'})['ok'])
        self.assertEqual(self.pet.state['appearance'],'tiara')
        self.assertEqual(self.pet.state['liveVersion'], 2)
        self.assertTrue(self.pet.state['liveAtlas'].endswith('/tiara/live/atlas.png'))
        self.assertTrue(self.pet.state['liveFaces'].endswith('/tiara/live/faces.png'))
        self.assertFalse(self.rpc(control,'removeAppearance',{'id':'tiara'})['ok'])
        second=DesktopPlugins(self.host);self.addCleanup(second.close)
        self.assertEqual(second.pet.config['appearance'],'tiara')

    def test_rare_idle_threshold_lifecycle_and_no_poll_rerolls(self):
        from unittest.mock import patch
        folder = self.path / 'rare-v1'
        folder.mkdir()
        (folder / 'idle.png').write_bytes(self.image().read_bytes())
        (folder / 'idle-rare.png').write_bytes(self.image().read_bytes())
        manifest = folder / 'pet.json'
        manifest.write_text(json.dumps({
            'format': 'umeko-pet', 'version': 1, 'id': 'rare-v1-pet', 'name': 'Rare V1',
            'states': {'idle': 'idle.png'},
            'rareIdle': {'image': 'idle-rare.png', 'line': '早一点喜欢上我会比较好哦？'},
        }, ensure_ascii=False), encoding='utf-8')
        self.pet.begin_import(str(manifest))
        self.wait(lambda: not self.pet.importing)
        self.pet.configure({'visible': True, 'appearance': 'rare-v1-pet'})
        spoken=[];self.pet.reaction.connect(spoken.append)
        with patch('app.desktop_pet.random.random', return_value=.004999) as draw:
            self.pet.idleCycle()
            self.assertTrue(self.pet.state['rareIdle'])
            self.assertTrue(self.pet.state['source'].endswith('/idle-rare.png'))
            self.assertEqual(spoken[-1], self.pet._packs['rare-v1-pet']['rareIdle']['line'])
            for _ in range(20): self.pet.sample()
            self.assertEqual(draw.call_count, 1, 'Observer polling must not reroll')
            self.pet.configure({'paused':True})
            self.pet.idleCycle();self.assertEqual(draw.call_count, 1)
            self.pet.configure({'paused':False})
        with patch('app.desktop_pet.random.random', return_value=.005):
            self.pet.idleCycle()
            self.assertFalse(self.pet.state['rareIdle'])
        with patch('app.desktop_pet.random.random', return_value=0) as draw:
            self.pet.idleCycle();self.assertTrue(self.pet.state['rareIdle'])
            self.host._view.busy=True;self.pet.sample()
            self.assertFalse(self.pet.state['rareIdle'])
            self.pet.idleCycle();self.assertEqual(draw.call_count, 1)
            self.pet.configure({'visible':False});self.pet.idleCycle()
            self.assertEqual(draw.call_count, 1)

    def test_all_builtin_pets_have_valid_live2d_bundles(self):
        root = Path(__file__).resolve().parents[1]
        for identifier in ('yanami', 'komari', 'tiara', 'whale-girl'):
            folder = root / 'umeko-plugins/desktop-pet/assets' / identifier
            pack = read_pack(folder, check=True)
            self.assertEqual(pack['version'], 2, identifier)
            self.assertIn('liveInfo', pack, identifier)
            self.assertGreaterEqual(pack['liveInfo']['layers'], 40, identifier)
            for key in ('rig', 'atlas', 'hit', 'faces'):
                self.assertTrue((folder / pack['live'][key]).is_file(), (identifier, key))

    def test_rare_asset_import_retains_only_declared_data_and_validates_paths(self):
        folder=self.path/'rare';folder.mkdir()
        (folder/'one.png').write_bytes(self.image().read_bytes())
        (folder/'rare.png').write_bytes(self.image().read_bytes())
        (folder/'drop.py').write_text('raise RuntimeError()')
        value={'format':'umeko-pet','version':1,'id':'rare-fixture','name':'Rare',
               'states':{'idle':'one.png'},'rareIdle':{'image':'rare.png','line':'Hello'}}
        manifest=folder/'pet.json'
        manifest.write_text(json.dumps(value))
        installed=import_pack(manifest,self.pet.pack_directory)
        self.assertIn('rare.png',installed['images'])
        self.assertTrue((self.pet.pack_directory/'rare-fixture/rare.png').is_file())
        self.assertFalse((self.pet.pack_directory/'rare-fixture/drop.py').exists())
        for invalid in ('../outside.png','/tmp/rare.png','https://example.com/rare.png'):
            value['rareIdle']['image']=invalid;manifest.write_text(json.dumps(value))
            with self.assertRaises(ValueError):read_pack(folder,check=True)
        value['rareIdle']={'image':'rare.png','line':'x'*121}
        manifest.write_text(json.dumps(value))
        with self.assertRaises(ValueError):read_pack(folder)

    def test_imported_pack_cannot_shadow_builtin_komari(self):
        folder = self.path/'shadow';folder.mkdir()
        (folder/'one.png').write_bytes(self.image().read_bytes())
        value = {'format':'umeko-pet','version':1,'id':'komari','name':'Shadow','states':{'idle':'one.png'}}
        (folder/'pet.json').write_text(json.dumps(value))
        with self.assertRaises(ValueError):import_pack(folder/'pet.json',self.pet.pack_directory)
        self.assertFalse((self.pet.pack_directory/'komari').exists())
        forged=self.pet.pack_directory/'komari';forged.mkdir(parents=True)
        (forged/'pet.json').write_text(json.dumps(value));(forged/'one.png').write_bytes(self.image().read_bytes())
        self.pet.load_packs()
        self.assertEqual(next(row['name'] for row in self.pet.appearances if row['id']=='komari'),'小鞠知花')
    def test_activity_observer_only_reads_compact_metadata_and_background_chats(self):
        class NoTranscript:
            def __len__(self):raise AssertionError('Pet read transcript length')
            def __getitem__(self,key):raise AssertionError('Pet read transcript')
        record=self.host._view;record.messages=NoTranscript();record.busy=True;record.pet_activity='working'
        record.subagents={'one':{'status':'running'},'two':{'status':'running'}}
        self.pet.sample();self.assertEqual(self.pet.state['activity'],{'state':'working','activeChats':1,'activeSubagents':2})
        other=copy.copy(record);other.key='other';other.approval={'question':'confirm'}
        self.host._pool.records[other.key]=other
        self.pet.sample();self.assertEqual(self.pet.state['activity']['state'],'waiting')
        other.busy=False;record.busy=False;record.subagents={};other.subagents={}
        self.pet.sample();self.assertEqual(self.pet.state['activity']['state'],'done')
        record.busy=True;self.pet.sample();record.failed=True;record.busy=False;self.pet.sample()
        self.assertEqual(self.pet.state['activity']['state'],'error')
    def test_whale_uses_only_user_dialogue_and_announces_actual_task_outcomes_once(self):
        self.pet.configure({'appearance':'whale-girl'})
        dialogue=self.pet._packs['whale-girl']['dialogue']
        self.assertEqual({line for lines in dialogue.values() for line in lines},
                         {'要米','米','饿，饿','米呢','好了米','有问题了','米？','没问题了米','米！'})
        spoken=[];self.pet.reaction.connect(spoken.append)
        for kind in ('tap','hover','drag'):
            self.pet.interact(kind)
            self.assertIn(spoken[-1],dialogue[kind])
            self.assertNotIn(spoken[-1],dialogue['done']+dialogue['error'])
        spoken.clear();self.pet.sample()
        self.assertEqual(spoken,[],'An interaction must not announce task completion')
        record=self.host._view
        record.busy=True;self.pet.sample()
        record.busy=False;self.pet.sample()
        self.assertEqual(len(spoken),1);self.assertIn(spoken[0],dialogue['done'])
        self.pet.sample();self.assertEqual(len(spoken),1,'Polling repeated the completion line')
        record.busy=True;self.pet.sample()
        record.busy=False;record.failed=True;self.pet.sample()
        self.assertEqual(spoken[-1],'有问题了')
        self.pet.sample();self.assertEqual(len(spoken),2,'Polling repeated the error line')
    def test_agent_import_select_config_and_result_use_existing_widget_channel(self):
        control=self.control();docs=control.execute({'operation':'widgets.docs','arguments':{'id':'desktop-pet'}})
        self.assertIn('importAppearance',docs['methods']);self.assertIn('umeko-pet',docs['document']['text'])
        self.pet.configure({'visible':False})
        imported=self.rpc(control,'importAppearance',{'path':str(self.image())})
        self.assertTrue(imported['ok'],imported);identifier=imported['result']['appearance']
        self.assertFalse(self.pet.visible);self.assertEqual(self.pet.config['appearance'],'yanami')
        self.assertTrue(self.rpc(control,'selectAppearance',{'id':identifier})['ok'])
        self.assertTrue(self.rpc(control,'configure',{'visible':True,'sampleIntervalMs':2000,'minimumStateMs':5000})['ok'])
        self.assertEqual(self.pet.timer.interval(),2000);self.assertTrue(self.pet.visible)
        saved=json.loads(self.manager.registry.read_text(encoding='utf-8'))['config']['desktop-pet'];self.assertEqual(saved['appearance'],identifier)
        self.assertFalse(self.rpc(control,'configure',{'minimumStateMs':500})['ok'])
        self.assertFalse(self.rpc(control,'show',{'unexpected':True})['ok'])
        self.assertTrue(self.rpc(control,'removeAppearance',{'id':identifier})['ok']);self.assertEqual(self.pet.config['appearance'],'yanami')
        self.assertFalse(self.rpc(control,'removeAppearance',{'id':'yanami'})['ok'])
        # Future.add_done_callback runs inline when work has already finished.
        # The response must still arrive after the RPC token is registered.
        from concurrent.futures import Future
        from unittest.mock import patch
        def completed(function,*args,**kwargs):
            future=Future();future.set_result(function(*args,**kwargs));return future
        with self.subTest(completion='before_callback_registration'), patch.object(self.pet._executor,'submit',side_effect=completed):
            immediate=self.rpc(control,'importAppearance',{'path':str(self.image('completed.png'))})
        self.assertTrue(immediate['ok'],immediate)
        self.assertTrue(self.rpc(control,'removeAppearance',{'id':immediate['result']['appearance']})['ok'])
    def test_image_revision_survives_state_changes_but_not_pack_replacement(self):
        self.assertEqual(self.pet.state['imageRevision'], '')
        folder = self.path / 'sprite'
        folder.mkdir()
        self.image('sprite/one.png')
        manifest = dict(format='umeko-pet', version=1, id='sprite', name='Sprite',
                        states={'idle': 'one.png', 'working': 'one.png'})
        (folder / 'pet.json').write_text(json.dumps(manifest), encoding='utf-8')
        import_pack(folder, self.pet.pack_directory)
        self.pet.load_packs()
        self.pet.configure({'appearance': 'sprite'})
        first = self.pet.state
        self.assertTrue(first['imageRevision'])
        self.pet.motion.state = 'working'
        self.pet.configure({'appearance': 'yanami'})
        self.pet.configure({'appearance': 'sprite'})
        self.assertEqual(self.pet.state['imageRevision'], first['imageRevision'])
        import_pack(folder, self.pet.pack_directory, overwrite=True)
        self.pet.load_packs()
        self.assertEqual(self.pet.state['source'], first['source'])
        self.assertNotEqual(self.pet.state['imageRevision'], first['imageRevision'])

    def test_import_pack_fallback_and_zip_path_rejection_leave_existing_art_intact(self):
        image=self.image();folder=self.path/'pack';folder.mkdir()
        value={'format':'umeko-pet','version':1,'id':'fixture','name':'Fixture','states':{'idle':'one.png'},'dialogue':{'tap':['Hello']}}
        (folder/'pet.json').write_text(json.dumps(value));(folder/'one.png').write_bytes(image.read_bytes())
        imported=import_pack(folder/'pet.json',self.pet.pack_directory)
        self.assertFalse(imported['images']['one.png']['animated']);self.pet.load_packs();self.pet.configure({'appearance':'fixture'})
        self.pet.motion.state='error';self.assertTrue(self.pet.state['source'].endswith('/one.png'))
        bad=self.path/'bad.zip'
        with zipfile.ZipFile(bad,'w') as archive:archive.writestr('../escape.png',image.read_bytes())
        with self.assertRaises(ValueError):import_pack(bad,self.pet.pack_directory)
        self.assertEqual(self.pet.config['appearance'],'fixture');self.assertFalse((self.path/'escape.png').exists())
        with self.assertRaises(ValueError):import_pack(folder/'pet.json',self.pet.pack_directory)
    def test_persisted_preferences_and_disabling_survive_new_manager(self):
        self.pet.configure({'visible':True,'paused':True,'size':224});self.manager.setEnabled('desktop-pet',False)
        self.manager.close();second=DesktopPlugins(self.host);self.addCleanup(second.close)
        self.assertFalse(second.pet.running);self.assertFalse(second.pet.visible);self.assertTrue(second.pet.config['visible'])
        second.setEnabled('desktop-pet',True);self.assertTrue(second.pet.visible);self.assertTrue(second.pet.config['paused'])
        self.assertEqual(second.pet.config['size'],224)

    def test_reminder_methods_use_real_widget_rpc_and_host_clock(self):
        from umeko_plugin_sdk.packages import validate
        # Exercise the existing package validator once: reminder methods stay
        # within its supported schema dialect rather than adding nullable types.
        manifest, defaults, schema = validate(self.host.root/'umeko-plugins/desktop-pet')
        self.assertEqual(manifest['id'], 'desktop-pet')
        self.assertTrue(defaults['reminderNotificationsEnabled'])
        self.assertTrue(defaults['visible'])
        self.assertTrue(defaults['alwaysOnTop'])
        now = datetime(2026, 11, 2, 8, tzinfo=timezone.utc)
        self.pet.reminders.clock = lambda: now
        control = self.control()
        docs = control.execute({'operation':'widgets.docs', 'arguments':{'id':'desktop-pet'}})
        for name in ('listItems', 'getItem', 'createItem', 'updateItem', 'completeItem', 'deleteItem'):
            self.assertIn(name, docs['methods'])
        self.assertIn('clearDueAt', docs['document']['text'])
        created = self.rpc(control, 'createItem', {'title':'RPC reminder', 'notes':'plain text',
                          'dueAt':(now + timedelta(minutes=5)).isoformat()})
        self.assertTrue(created['ok'], created)
        item = created['result']['item']
        listed = self.rpc(control, 'listItems')
        self.assertTrue(listed['ok'], listed)
        self.assertEqual(listed['result']['now'], '2026-11-02T08:00:00Z')
        self.assertEqual(listed['result']['items'][0]['id'], item['id'])
        fetched = self.rpc(control, 'getItem', {'id':item['id']})
        self.assertTrue(fetched['ok'], fetched)
        self.assertEqual(fetched['result']['item']['title'], 'RPC reminder')
        cleared = self.rpc(control, 'updateItem', {'id':item['id'], 'clearDueAt':True})
        self.assertTrue(cleared['ok'], cleared)
        self.assertIsNone(cleared['result']['item']['dueAt'])
        completed = self.rpc(control, 'completeItem', {'id':item['id']})
        self.assertTrue(completed['ok'], completed)
        self.assertTrue(completed['result']['item']['completed'])
        deleted = self.rpc(control, 'deleteItem', {'id':item['id']})
        self.assertTrue(deleted['ok'], deleted)
        self.assertEqual(deleted['result']['deletedId'], item['id'])
        self.assertIn('reminders', self.pet.status())
        self.assertEqual(self.pet.status()['reminders']['openCount'], 0)

    def test_reminder_notification_default_and_existing_config_survive_reload(self):
        self.assertTrue(self.pet.config['reminderNotificationsEnabled'])
        self.pet.configure({'visible':True, 'paused':True, 'size':224})
        self.assertTrue(self.pet.config['reminderNotificationsEnabled'])
        control = self.control()
        configured = self.rpc(control, 'configure', {'reminderNotificationsEnabled':False})
        self.assertTrue(configured['ok'], configured)
        self.assertFalse(self.pet.config['reminderNotificationsEnabled'])
        self.assertFalse(self.rpc(control, 'configure', {'reminderNotificationsEnabled':'false'})['ok'])
        # This is an old persisted config: no newly introduced preference key.
        self.manager.settings['config']['desktop-pet'].pop('reminderNotificationsEnabled')
        self.assertTrue(self.manager.save())
        self.manager.close()
        second = DesktopPlugins(self.host)
        self.addCleanup(second.close)
        self.assertTrue(second.pet.config['reminderNotificationsEnabled'])
        self.assertEqual(second.pet.config['size'], 224)
        self.assertTrue(second.pet.config['paused'])

    def test_reminder_card_merges_due_items_while_animation_is_paused(self):
        now = [datetime(2026, 11, 2, 8, tzinfo=timezone.utc)]
        self.pet.reminders.clock = lambda: now[0]
        self.pet.configure({'visible':True, 'paused':True})
        presented = []
        self.pet.reminderPresented.connect(lambda rows: presented.append(copy.deepcopy(rows)))
        first = self.pet.handle('createItem', {'title':'first',
                              'dueAt':(now[0] + timedelta(seconds=2)).isoformat()})['item']
        second = self.pet.handle('createItem', {'title':'second',
                               'dueAt':(now[0] + timedelta(seconds=4)).isoformat()})['item']
        self.assertEqual(self.pet.reminderCard, [])
        now[0] += timedelta(seconds=2)
        self.pet.reminders.check()
        self.assertEqual([row['id'] for row in self.pet.reminderCard], [first['id']])
        now[0] += timedelta(seconds=2)
        self.pet.reminders.check()
        self.assertEqual({row['id'] for row in self.pet.reminderCard}, {first['id'], second['id']})
        self.assertEqual(len(presented), 2)
        self.assertTrue(self.pet.config['paused'])
        self.assertEqual(len(self.pet.reminderItems), 2)
        self.pet.dismissReminders()
        self.assertEqual(self.pet.reminderCard, [])
        self.assertFalse(self.pet.handle('getItem', {'id':first['id']})['item']['completed'])

    def test_reminder_card_retains_unread_until_view_and_rejects_stale_completion(self):
        now=datetime(2026,11,2,8,tzinfo=timezone.utc)
        self.pet.reminders.clock=lambda:now
        self.pet.configure({'visible':True})
        item=self.pet.handle('createItem',{'title':'original','dueAt':now.isoformat()})['item']
        self.pet.handle('updateItem',{'id':item['id'],'title':'edited'})
        self.assertEqual(len(self.pet.reminderCard),1)
        self.pet.completeReminder(item['id'],item['revision'])
        self.assertFalse(self.pet.handle('getItem',{'id':item['id']})['item']['completed'])
        self.pet.configure({'visible':False});self.assertEqual(self.pet.reminderCard,[])
        self.pet.configure({'visible':True});self.assertEqual(len(self.pet.reminderCard),1)
        self.pet.openReminders(item['id'],False)
        self.assertEqual(self.pet.reminderCard,[])
        self.assertEqual(self.pet.reminders.unread_alerts(),[])

    def test_reminder_selection_and_current_card_close_on_visibility_or_preference(self):
        now = datetime(2026, 11, 2, 8, tzinfo=timezone.utc)
        self.pet.reminders.clock = lambda: now
        self.pet.configure({'visible':True})
        item = self.pet.handle('createItem', {'title':'show settings', 'dueAt':now.isoformat()})['item']
        self.pet.openReminders(item['id'], False)
        selected = self.pet.reminderSelection
        self.assertEqual(selected['id'], item['id'])
        self.assertFalse(selected['create'])
        self.assertEqual(self.pet.status()['reminderSelection'], selected)
        self.pet.openReminders('', True)
        self.assertTrue(self.pet.reminderSelection['create'])
        self.assertGreater(self.pet.reminderSelection['serial'], selected['serial'])
        self.pet.configure({'visible':False})
        self.assertEqual(self.pet.reminderCard, [])
        self.assertTrue(self.pet.reminders.running)
        self.pet.configure({'visible':True})
        self.assertEqual(self.pet.reminderCard, [])
        next_item = self.pet.handle('createItem', {'title':'disable bubble', 'dueAt':now.isoformat()})['item']
        self.assertEqual(self.pet.reminderCard[0]['id'], next_item['id'])
        self.pet.configure({'reminderNotificationsEnabled':False})
        self.assertEqual(self.pet.reminderCard, [])
        self.pet.configure({'reminderNotificationsEnabled':True})
        self.assertEqual(len(self.pet.reminderCard),1)
        self.pet.openReminders(next_item['id'],False)
        self.assertEqual(self.pet.reminderCard,[])

    def test_reminder_scheduler_outlives_the_pet_and_uses_one_presentation_route(self):
        now = [datetime(2026, 11, 2, 8, tzinfo=timezone.utc)]
        self.pet.reminders.clock = lambda: now[0]
        self.pet.configure({'visible':True})
        item = self.pet.handle('createItem', {'title':'while disabled',
                              'dueAt':(now[0] + timedelta(minutes=2)).isoformat()})['item']
        self.assertTrue(self.pet.reminders.running)
        self.assertIsNotNone(self.pet.reminders._handle)
        notifications = []
        self.manager.reminders.systemDue.connect(notifications.extend)
        self.manager.setEnabled('desktop-pet', False)
        self.assertTrue(self.manager.reminders.running)
        now[0] += timedelta(minutes=3)
        self.pet.reminders.check()
        self.assertEqual(self.pet.reminderCard, [])
        self.assertEqual([row['id'] for row in notifications], [item['id']])
        self.manager.setEnabled('desktop-pet', True)
        self.assertTrue(self.pet.reminders.running)
        self.assertEqual([row['id'] for row in self.pet.reminderCard], [item['id']])
        self.pet.handle('createItem', {'title': 'with pet', 'dueAt': now[0].isoformat()})
        self.assertEqual([row['id'] for row in notifications], [item['id']])
        self.manager.close()
        self.assertFalse(self.pet.reminders.running)
        self.assertTrue(self.pet.reminders.closed)
        self.assertEqual(self.pet.reminderCard, [])

    def _make_v2_live_layers(self, folder: Path):
        from PIL import Image, ImageDraw
        folder.mkdir(parents=True, exist_ok=True)
        for name, box, color in [
            ('hair_back',    (220, 180, 800, 760), (60, 90, 180, 255)),
            ('torso_blouse', (400, 720, 620, 880), (245, 246, 252, 255)),
            ('face_base',    (300, 240, 720, 680), (252, 224, 206, 255)),
            ('sclera_l',     (370, 450, 480, 560), (255, 255, 255, 255)),
            ('iris_l',       (395, 470, 460, 545), (45, 110, 215, 255)),
            ('lash_upper_l', (368, 446, 482, 495), (35, 32, 52, 255)),
            ('mouth_closed', (470, 595, 550, 625), (90, 55, 55, 255)),
            ('hair_bangs',   (280, 190, 740, 460), (68, 102, 196, 255)),
        ]:
            im = Image.new('RGBA', (1024, 1024), (0, 0, 0, 0))
            ImageDraw.Draw(im).ellipse(box, fill=color)
            im.save(folder / f'{name}.png')

    def test_v2_live2d_zip_import_strips_untrusted_shaders_auto_generates_hit_and_selects(self):
        import importlib.util
        import zipfile
        from app.pet_packs import import_pack

        repo_root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location(
            'pack_pet', repo_root / 'character_dev/skills/create-umeko-pet/scripts/pack_pet.py'
        )
        packer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(packer)

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            layers_dir = work / 'layers'
            pack_dir = work / 'pack'
            self._make_v2_live_layers(layers_dir)
            packer.build_live_pack(layers_dir, pack_dir, 'my-live-v2', '二号皮套', persona='开朗活泼')
            self.assertTrue((pack_dir / 'preview_light.png').is_file())
            self.assertTrue((pack_dir / 'preview_dark.png').is_file())

            # Remove hit.png from pet.json so import_pack must auto-generate it,
            # and inject untrusted shaders + python code into the ZIP to verify strict stripping.
            pet_meta = json.loads((pack_dir / 'pet.json').read_text(encoding='utf-8'))
            pet_meta['live'].pop('hit', None)
            (pack_dir / 'pet.json').write_text(json.dumps(pet_meta, ensure_ascii=False), encoding='utf-8')
            zip_path = work / 'my-live-v2.zip'
            with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
                zf.write(pack_dir / 'pet.json', 'pet.json')
                zf.write(pack_dir / 'live/rig.json', 'live/rig.json')
                zf.write(pack_dir / 'live/atlas.png', 'live/atlas.png')
                zf.writestr('live/shaders/warp.vert.qsb', b'UNTRUSTED_SHADER')
                zf.writestr('evil.py', 'raise RuntimeError("never run")')

            installed = import_pack(zip_path, self.pet.pack_directory)
            self.assertEqual(installed['version'], 2)
            self.assertEqual(installed['id'], 'my-live-v2')
            installed_dir = self.pet.pack_directory / 'my-live-v2'
            self.assertTrue((installed_dir / 'live/hit.png').is_file())
            self.assertFalse((installed_dir / 'evil.py').exists())
            self.assertFalse((installed_dir / 'live/shaders/warp.vert.qsb').exists())

            self.pet.load_packs()
            apps = {row['id']: row for row in self.pet.appearances}
            self.assertTrue(apps['my-live-v2']['live'])
            self.assertEqual(apps['my-live-v2']['version'], 2)
            self.assertTrue(apps['yanami']['live'])
            self.assertTrue(apps['komari']['live'])
            self.assertTrue(apps['tiara']['live'])
            self.assertTrue(apps['whale-girl']['live'])

            self.pet.handle('selectAppearance', {'id': 'my-live-v2'})
            st = self.pet.state
            self.assertEqual(st['liveVersion'], 2)
            self.assertTrue(st['spineDirectory'].endswith('/my-live-v2/live/'))
            self.assertTrue(st['shaderDirectory'].endswith('/yanami/live/shaders/'))
            self.assertTrue(st['liveAtlas'].endswith('/my-live-v2/live/atlas.png'))
            self.assertTrue(st['liveHit'].endswith('/my-live-v2/live/hit.png'))
            skel = json.loads(self.pet.petSkeleton())
            self.assertEqual(skel['format'], 'umeko-live25d')
            self.assertEqual(skel['canvas'], [1024, 1024])

            # 1.0 imported appearance remains 100% compatible
            v1_dir = work / 'v1-compat'
            v1_dir.mkdir()
            (v1_dir / 'one.png').write_bytes(self.image().read_bytes())
            (v1_dir / 'pet.json').write_text(json.dumps({
                'format': 'umeko-pet', 'version': 1, 'id': 'v1-compat', 'name': 'V1 Compat',
                'states': {'idle': 'one.png'},
            }), encoding='utf-8')
            import_pack(v1_dir / 'pet.json', self.pet.pack_directory)
            self.pet.load_packs()
            self.pet.handle('selectAppearance', {'id': 'v1-compat'})
            self.assertEqual(self.pet.state['liveVersion'], 1)
            self.assertEqual(self.pet.state['spineDirectory'], '')
            self.assertEqual(self.pet.petSkeleton(), '')

            # Switching back to built-in yanami restores its rig
            self.pet.handle('selectAppearance', {'id': 'yanami'})
            self.assertEqual(self.pet.state['liveVersion'], 2)
            self.assertEqual(json.loads(self.pet.petSkeleton())['canvas'], [1254, 1254])

    def test_v2_live2d_zip_validation_rejects_malformed_rigs(self):
        from PIL import Image
        from app.pet_packs import read_pack

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'live').mkdir()
            Image.new('RGBA', (512, 512), (255, 0, 0, 255)).save(root / 'live/atlas.png')
            base_pet = {
                'format': 'umeko-pet', 'version': 2, 'id': 'bad-live', 'name': 'Bad',
                'live': {'rig': 'live/rig.json', 'atlas': 'live/atlas.png'},
            }
            (root / 'pet.json').write_text(json.dumps(base_pet), encoding='utf-8')

            def make_rig(**overrides):
                rig = {
                    'format': 'umeko-live25d', 'version': 1,
                    'canvas': [1024, 1024], 'atlas': [512, 512],
                    'layers': [{
                        'id': 'face_base', 'rect': [100, 100, 200, 200],
                        'atlasRect': [0, 0, 200, 200], 'uv': [0, 0, 0.39, 0.39],
                        'pivot': [200, 200], 'mode': 2, 'anchorY': 0.5, 'mesh': [8, 8],
                    }],
                }
                rig.update(overrides)
                (root / 'live/rig.json').write_text(json.dumps(rig), encoding='utf-8')

            # Valid baseline passes
            make_rig()
            self.assertEqual(read_pack(root, check=True)['liveInfo']['layers'], 1)

            # Atlas size mismatch rejected
            make_rig(atlas=[1024, 1024])
            with self.assertRaises(ValueError):
                read_pack(root, check=True)

            # Oversized mesh rejected
            make_rig(layers=[{
                'id': 'face_base', 'rect': [100, 100, 200, 200],
                'atlasRect': [0, 0, 200, 200], 'uv': [0, 0, 0.39, 0.39],
                'pivot': [200, 200], 'mode': 2, 'anchorY': 0.5, 'mesh': [64, 64],
            }])
            with self.assertRaises(ValueError):
                read_pack(root, check=True)

            # iris_l without sclera_l rejected
            make_rig(layers=[{
                'id': 'iris_l', 'rect': [100, 100, 50, 50],
                'atlasRect': [0, 0, 50, 50], 'uv': [0, 0, 0.1, 0.1],
                'pivot': [125, 125], 'mode': 0, 'anchorY': 0.5, 'mesh': [8, 8],
            }])
            with self.assertRaises(ValueError):
                read_pack(root, check=True)

    def test_export_pet_skill_produces_valid_zip(self):
        import zipfile
        with tempfile.TemporaryDirectory() as tmp:
            out_zip = Path(tmp) / 'create-umeko-pet.zip'
            res = self.pet.handle('exportPetSkill', {'path': str(out_zip)})
            self.assertTrue(res['ok'])
            self.assertTrue(out_zip.is_file())
            with zipfile.ZipFile(out_zip) as zf:
                names = set(zf.namelist())
                self.assertIn('create-umeko-pet/SKILL.md', names)
                self.assertIn('create-umeko-pet/references/live2d-format.md', names)
                self.assertIn('create-umeko-pet/scripts/pack_pet.py', names)


if __name__=='__main__':unittest.main()
