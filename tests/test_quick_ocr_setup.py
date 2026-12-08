"""Check that Cowork routes OCR through the pinned standalone releases."""
from pathlib import Path
import re
import unittest

from app.cowork_catalog import BUILTINS

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / 'cowork-skills'
DOWNLOAD_ROOT = 'https://github.com/Haidass/Haidass_rs/releases/download/ocr-v0.1.0/'


class QuickOcrTests(unittest.TestCase):
    def test_role_enables_both_ocr_skills(self):
        recipe = next(entry for entry in BUILTINS if entry['id'] == 'ocr')
        self.assertEqual(recipe['skills'], ['local-image-ocr', 'complex-document-ocr'])
        self.assertTrue(recipe['imagePathsOnly'])
        quick = (SKILLS / 'local-image-ocr/SKILL.md').read_text(encoding='utf-8')
        complex_ocr = (SKILLS / 'complex-document-ocr/SKILL.md').read_text(encoding='utf-8')
        self.assertIn('references/haidass-release.md', quick)
        self.assertIn('references/haidass-release.md', complex_ocr)
        self.assertIn('complex-document-ocr/SKILL.md', quick)
        self.assertIn('--model-dir', quick)
        self.assertIn('--mmproj', complex_ocr)

    def test_download_guide_points_to_one_pinned_release(self):
        guide = (SKILLS / 'local-image-ocr/references/haidass-release.md').read_text(encoding='utf-8')
        downloads = re.findall(r'https://[^)]+/releases/download/[^)]+', guide)
        self.assertTrue(all(url.startswith(DOWNLOAD_ROOT) for url in downloads))
        self.assertEqual({url.removeprefix(DOWNLOAD_ROOT) for url in downloads}, {
            'haidass-quick-ocr-macos-arm64.zip',
            'haidass-quick-ocr-macos-x64.zip',
            'haidass-quick-ocr-linux-x64.zip',
            'haidass-quick-ocr-windows-x64.zip',
            'quick-ocr-models.zip',
            'haidass-ocr-macos-arm64.zip',
            'xiaomi-ocr-0-q4_k_m.gguf',
            'xiaomi-ocr-0-mmproj-fp16.gguf',
            'SHA256SUMS',
        })


if __name__ == '__main__':
    unittest.main()
