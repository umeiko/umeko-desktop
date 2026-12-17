"""Interactive pet imports and the static idle scheduler have no model dependency."""
import json
import random
import tempfile
import unittest
import wave
import zipfile
from pathlib import Path
from unittest.mock import patch

from PySide6.QtGui import QImage
from app.pet_atlas import PetAtlas
from app.pet_idle_cues import IdleCues
from app.pet_packs import _promote_interactive_pack, import_pack, read_pack


class IdleCueTests(unittest.TestCase):
    def test_timeout_wrong_token_and_explicit_accept(self):
        t = [0.]
        c = IdleCues(lambda:t[0], random.Random(1))
        rows = [{'id':'feed','kind':'invite','image':'feed.png','text':'饼干？',
                 'audio':'feed.wav','durationMs':4000}]
        self.assertFalse(c.step(rows, True))
        t[0] = c.next_at
        self.assertTrue(c.step(rows, True))
        token = c.cue['token']
        self.assertFalse(c.accept('unrelated'))
        self.assertTrue(c.accept(token))
        self.assertFalse(c.accept(token))
        self.assertEqual(c.action['image'],'feed.png')
        t[0] += 4
        self.assertTrue(c.step(rows, True))
        self.assertIsNone(c.action)

    def test_no_popup_when_busy_and_no_stale_accept(self):
        t=[180.]
        c=IdleCues(lambda:t[0])
        rows=[{'id':'x','kind':'line','text':'你好','audio':'hello.wav'}]
        c.next_at=1
        self.assertFalse(c.step(rows,False))
        t[0]=c.next_at
        self.assertTrue(c.step(rows,True))
        self.assertFalse(c.accept(c.cue['token']))
        self.assertTrue(c.step(rows,False))
        self.assertIsNone(c.cue)


class InteractivePackTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.data=self.root/'data'
        self.data.mkdir()
        self.spec={'format':'umeko-pet','version':2,'id':'test-robot','name':'机器人',
                   'states':{'idle':'idle.png'},'requiresFeatures':['interactive-idle-v1'],
                   'idleCues':[{'id':'hello','kind':'line','text':'你好','audio':'hello.wav'}],
                   'idleAtlas':{'eyes':'eyes.png','moods':'moods.png','tileWidth':32,'tileHeight':32}}
        for name,w,h in [('idle',32,32),('eyes',7*32,6*32),('moods',2*32,32)]:
            im=QImage(w,h,QImage.Format_ARGB32)
            im.fill(0xff336699)
            assert im.save(str(self.data/(name+'.png')))
        with wave.open(str(self.data/'hello.wav'),'wb') as f:
            f.setparams((1,2,24000,0,'NONE','not compressed'))
            f.writeframes(b'\x00\x00'*240)
    def manifest(self):
        (self.data/'pet.json').write_text(json.dumps(self.spec,ensure_ascii=False), encoding='utf-8')
    def test_real_zip_keeps_data_and_atlas_subrect(self):
        self.manifest()
        archive=self.root/'validated.zip'
        with zipfile.ZipFile(archive,'w') as z:
            for f in self.data.iterdir():
                z.write(f,f.name)
            z.writestr('extra.js','unreferenced and never retained')
        pack=import_pack(archive,self.root/'imports')
        dst=self.root/'imports'/pack['id']
        self.assertTrue((dst/'hello.wav').is_file())
        self.assertFalse((dst/'extra.js').exists())
        atlas=PetAtlas()
        atlas.replace({**pack,'directory':dst})
        self.assertEqual(atlas.frame('1/eyes/5/6').width(),32)
        self.assertTrue(atlas.frame('1/eyes/6/6').isNull())
        self.assertTrue(atlas.frame('1/eyes/../0').isNull())
        atlas.replace({**pack,'directory':dst})
        self.assertTrue(atlas.frame('1/eyes/5/6').isNull())
    def test_v1_ignores_extension_metadata_without_enabling_v2(self):
        self.spec['version'] = 1
        self.manifest()
        pack = read_pack(self.data, check=True)
        self.assertEqual(pack['states'], {'idle': 'idle.png'})
        self.assertFalse(pack.keys() & {'idleCues', 'dragAtlas', 'idleAtlas', 'requiresFeatures'})

    def test_bad_version_atlas_and_audio_rejected(self):
        self.spec['version'] = 3
        self.manifest()
        with self.assertRaises(ValueError):
            read_pack(self.data, check=True)
        self.spec['version'] = 2
        self.spec['idleAtlas']['tileWidth']=33
        self.manifest()
        with self.assertRaises(ValueError):read_pack(self.data,check=True)
        self.spec['idleAtlas']['tileWidth']=32
        (self.data/'hello.wav').write_bytes(b'not WAV')
        self.manifest()
        with self.assertRaises(ValueError):read_pack(self.data,check=True)


class PackPromotionTests(unittest.TestCase):
    def test_windows_file_hold_retries_without_touching_destination(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            stage, final = root / 'stage', root / 'final'
            stage.mkdir()
            (stage / 'test').write_bytes(b'validated pack data')
            deny = PermissionError('simulated Windows file hold')
            deny.winerror = 5
            real_rename = type(stage).rename

            def next_try(self, target):
                if rename.call_count == 1:
                    raise deny
                return real_rename(self, target)

            with patch.object(type(stage), 'rename', autospec=True, side_effect=next_try) as rename:
                with patch('app.pet_packs.time.sleep') as sleep:
                    _promote_interactive_pack(stage, final)
                sleep.assert_called_once_with(.04)
            self.assertEqual((final / 'test').read_bytes(), b'validated pack data')
            self.assertFalse(stage.exists())
            stage.mkdir()
            with patch.object(type(stage), 'rename', side_effect=deny):
                with patch('app.pet_packs.time.sleep') as sleep:
                    with self.assertRaises(PermissionError):
                        _promote_interactive_pack(stage, final)
                sleep.assert_not_called()
            self.assertEqual((final / 'test').read_bytes(), b'validated pack data')
            missing = root / 'never-published'
            with patch.object(type(stage), 'rename', side_effect=deny) as rename:
                with patch('app.pet_packs.time.sleep') as sleep:
                    with self.assertRaises(PermissionError):
                        _promote_interactive_pack(stage, missing)
            self.assertEqual(rename.call_count, 4)
            self.assertEqual(sleep.call_count, 3)
            self.assertTrue(stage.is_dir())
            self.assertFalse(missing.exists())
