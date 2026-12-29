"""Check that new and existing Cowork roles route OCR through standalone releases."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication
from app.cowork_catalog import BUILTINS, LEGACY_QUICK_OCR_PROMPTS, QUICK_OCR_PROMPT
from app.controller import Controller
from app.storage import Store

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / 'cowork-skills'
DOWNLOAD_ROOT = 'https://github.com/Haidass/Haidass_rs/releases/download/ocr-v0.1.0/'


class QuickOcrTests(unittest.TestCase):
    def test_role_enables_both_ocr_skills(self):
        recipe = next(entry for entry in BUILTINS if entry['id'] == 'ocr')
        self.assertEqual(recipe['skills'], ['local-image-ocr', 'complex-document-ocr'])
        self.assertTrue(recipe['imagePathsOnly'])
        self.assertIn('ocr_image', recipe['tools'])
        quick = (SKILLS / 'local-image-ocr/SKILL.md').read_text(encoding='utf-8')
        complex_ocr = (SKILLS / 'complex-document-ocr/SKILL.md').read_text(encoding='utf-8')
        self.assertIn('localCapabilities.download', quick)
        self.assertIn('localCapabilities.download', complex_ocr)
        self.assertIn('complex-document-ocr/SKILL.md', quick)
        self.assertIn('--model-dir', quick)
        self.assertIn('--mmproj', complex_ocr)

    def test_upgrade_of_saved_ocr_roles_and_prompt_conflicts(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        custom = 'Use concise bullet points. For OCR, set up Python 3.12 with pip.'
        legacy = next(iter(LEGACY_QUICK_OCR_PROMPTS))
        cases = [
            ('types', legacy, False, QUICK_OCR_PROMPT, True),
            ('roles', legacy, False, QUICK_OCR_PROMPT, True),
            ('types', custom, False, custom, True),
            ('types', custom, True, custom, False),
        ]
        for registry_key, saved_prompt, migrated, expected_prompt, complex_enabled in cases:
            with self.subTest(registry_key=registry_key, migrated=migrated, custom=saved_prompt == custom), tempfile.TemporaryDirectory() as temp:
                profile = Path(temp).resolve()
                with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(profile), 'PI_OFFLINE': '1'}):
                    store = Store(profile)
                    store.data['agent']['agentDir'] = str(profile / 'agent')
                    store.save()
                    registry = profile / 'cowork' / 'roles.json'
                    registry.parent.mkdir()
                    role = {'id': 'ocr', 'name': 'Quick OCR', 'context': 'files', 'prompt': saved_prompt,
                            'tools': ['read', 'bash', 'powershell'], 'skills': ['local-image-ocr', 'bundled:skill-creator']}
                    registry.write_text(json.dumps({registry_key: [role], 'instances': [], 'publicCapabilities': True,
                                                     'nativeQuickOcr': migrated}), encoding='utf-8')
                    backend = Controller(ROOT)
                    try:
                        cowork, record = backend.cowork, backend._view
                        record.cowork = 'ocr-fixture'
                        cowork.profiles[record.cowork] = cowork._instance(
                            record.cowork, 'ocr', ('快速 OCR', 'Quick OCR'), str(profile))
                        loaded = cowork.categories['ocr']
                        self.assertIn('ocr_image', loaded['tools'])
                        self.assertEqual(loaded['prompt'], expected_prompt)
                        payload = cowork.runtime_config(record, backend.store.data['agent'])
                        instructions = payload['agent']['instructions']
                        self.assertIn('umeko_desktop', payload['cowork']['allowedTools'])
                        allowed = backend._umeko_control.allows_ocr_asset_request
                        self.assertTrue(allowed(record, {'operation': 'localCapabilities.download',
                                                         'arguments': {'id': 'quick-ocr'}}))
                        self.assertEqual(complex_enabled, allowed(record, {'operation': 'localCapabilities.download',
                                                                          'arguments': {'id': 'complex-ocr'}}))
                        self.assertFalse(allowed(record, {'operation': 'localCapabilities.download',
                                                          'arguments': {'id': 'speech-input'}}))
                        self.assertFalse(cowork.allows_desktop_control(record))
                        self.assertEqual(instructions.count(QUICK_OCR_PROMPT), 1)
                        self.assertLessEqual(instructions.find(expected_prompt), instructions.find(QUICK_OCR_PROMPT))
                        skills = {Path(path).parent.name for path in payload['cowork']['skillPaths']}
                        self.assertIn('local-image-ocr', skills)
                        self.assertEqual('complex-document-ocr' in skills, complex_enabled)
                        cowork._save()
                        self.assertTrue(json.loads(registry.read_text(encoding='utf-8'))['nativeQuickOcr'])
                    finally:
                        record.cowork = ''
                        backend.close()

    def test_ocr_catalog_pins_native_release(self):
        catalog = ROOT / 'native/local-capabilities/catalog.json'
        assets = json.loads(catalog.read_text(encoding='utf-8'))['assets']
        downloads = {source['url'].removeprefix(DOWNLOAD_ROOT)
                     for asset in assets if asset['capability'] in ('quick-ocr', 'complex-ocr')
                     for source in asset['variants'].values()}
        self.assertEqual(downloads, {
            'haidass-quick-ocr-macos-arm64.zip', 'haidass-quick-ocr-macos-x64.zip',
            'haidass-quick-ocr-linux-x64.zip', 'haidass-quick-ocr-windows-x64.zip',
            'quick-ocr-models.zip', 'haidass-ocr-macos-arm64.zip', 'haidass-ocr-windows-x64.zip',
            'xiaomi-ocr-0-q4_k_m.gguf', 'xiaomi-ocr-0-mmproj-fp16.gguf',
        })


if __name__ == '__main__':
    unittest.main()
