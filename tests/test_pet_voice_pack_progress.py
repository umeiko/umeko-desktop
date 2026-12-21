"""Bounded Opus verification and cancellation coverage for appearance imports."""

import json
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtGui import QColor, QImage

from app.pet_packs import import_pack
from app.pet_voice_pack import VoicePack


class VoicePackProgressTests(unittest.TestCase):
    def make_pack(self, root: Path, identifier='progress-pet', clips=3):
        (root / 'voice').mkdir(parents=True)
        image = QImage(12, 12, QImage.Format_ARGB32)
        image.fill(QColor('transparent'))
        image.save(str(root / 'idle.png'))
        items = []
        for index in range(clips):
            name = f'{index}.ogg'
            (root / 'voice' / name).write_bytes(b'OggS' + b'\x00' * 8 + b'OpusHead')
            items.append({
                'id': str(index), 'category': 'greet_boot', 'cn': f'中文{index}',
                'jp': f'日本語{index}', 'file': name, 'sample_rate': 8000,
                'duration_sec': 0.1, 'envelope': [{'open': 0, 'form': 0}] * 6,
            })
        (root / 'voice' / 'manifest.json').write_text(json.dumps({'items': items}), encoding='utf-8')
        value = {
            'format': 'umeko-pet', 'version': 1, 'id': identifier,
            'name': 'Progress', 'states': {'idle': 'idle.png'},
            'voice': {'format': 'umeko-pet-voice', 'version': 1, 'manifest': 'voice/manifest.json'},
        }
        (root / 'pet.json').write_text(json.dumps(value), encoding='utf-8')
        return root

    def test_verify_reports_completed_clips_and_cancellation(self):
        with TemporaryDirectory() as temporary:
            folder = self.make_pack(Path(temporary), clips=4)
            pack = VoicePack(folder, json.loads((folder / 'pet.json').read_text())['voice'])
            updates = []
            cancelled = threading.Event()

            def report(text, percent):
                updates.append((text, percent))
                if len(updates) == 1:
                    cancelled.set()

            with patch('app.pet_voice.decoder_available', return_value=True), \
                    patch('app.pet_voice.decode_audio', return_value=[0]):
                with self.assertRaisesRegex(ValueError, '已取消'):
                    pack.verify_opus(progress=report, cancel=cancelled)
            self.assertEqual(updates[0][0], '正在校验语音 (1 / 4)')
            self.assertEqual(updates[0][1], 25)

    def test_cancelled_import_keeps_existing_pack(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = self.make_pack(root / 'source', identifier='replaceable', clips=4)
            destination = root / 'installed'
            old = self.make_pack(root / 'old', identifier='replaceable', clips=1)
            # The fixture only has Opus headers. Exercise the no-decoder path
            # for the old pack, then cancel while decoding its replacement.
            with patch('app.pet_voice.decoder_available', return_value=False):
                import_pack(old, destination, progress=lambda *_: self.fail('fake progress'))
            cancelled = threading.Event()

            def report(_text, _percent):
                cancelled.set()

            with patch('app.pet_voice.decoder_available', return_value=True), \
                    patch('app.pet_voice.decode_audio', side_effect=lambda _data: [0]):
                with self.assertRaisesRegex(ValueError, '已取消'):
                    import_pack(source, destination, overwrite=True, progress=report, cancel=cancelled)
            manifest = json.loads((destination / 'replaceable' / 'pet.json').read_text())
            self.assertEqual(manifest['id'], 'replaceable')
            self.assertEqual(len(list((destination / 'replaceable' / 'voice').glob('*.ogg'))), 1)


if __name__ == '__main__':
    unittest.main()
