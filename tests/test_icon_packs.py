"""Exercise the packaged artwork, ZIP parser and persistence without a real profile."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

from PySide6.QtCore import QObject, QUrl
from PySide6.QtGui import QImage, QColor

from app.icon_packs import IconPacks, install_pack
from app.storage import Store


ROOT = Path(__file__).resolve().parents[1]
ICONS = ROOT / 'app/icons'


class Owner(QObject):
    def __init__(self, directory):
        super().__init__()
        self.store = Store(directory)
        self.root = ROOT
        self.language = 'zh'
        self.appearanceChanged = Mock()
        self._appearance_save = Mock()
        self.toast = Mock()


class IconPackTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.owner = Owner(self.root)
        self.packs = IconPacks(self.owner)
        self.archive = self.root / 'example.zip'

    def install(self, files):
        with ZipFile(self.archive, 'w') as z:
            for name, data in files.items():
                z.writestr(name, data)
        return install_pack(self.archive, self.root / 'icon-packs', ICONS)

    def test_full_color_and_aliases(self):
        full = self.packs.full
        for key in ('file-markdown', 'cowork-knowledge', 'tool-agent', 'sidebar-folder', 'widget-chat',
                    'study-word', 'extension-mcp', 'review', 'settings-network', 'remote-linux', 'remote-windows'):
            self.assertTrue(Path(QUrl(full[key]).toLocalFile()).is_file(), key)
        self.assertEqual(full['study-word'], full['file-word'])
        result = self.install({p.name: p.read_bytes() for p in (ICONS / 'full').glob('*.svg')})
        self.assertEqual(set(result[1]), set(full))

    def test_partial_pack_survives_source_deletion_and_failed_replacement(self):
        image = QImage(16, 16, QImage.Format_ARGB32)
        image.fill(QColor('#24b38c'))
        png = self.root / 'folder.png'
        self.assertTrue(image.save(str(png)))
        self.packs._apply(self.install({'icons/sidebar-folder.png': png.read_bytes()}))
        self.owner.store.save()
        self.archive.unlink()
        restored = Owner(self.root)
        packs = IconPacks(restored)
        self.assertEqual(restored.store.data['ui']['iconStyle'], 'custom')
        self.assertEqual(packs.name, 'example')
        self.assertEqual(list(packs.custom), ['sidebar-folder'])
        local = Path(QUrl(packs.custom['sidebar-folder']).toLocalFile())
        self.assertEqual(QImage(str(local)).pixelColor(4, 4).name(), '#24b38c')
        packs._apply(None)
        self.assertEqual(packs.custom, self.packs.custom)
        restored.toast.emit.assert_called_once()
        local.unlink()
        missing = Owner(self.root)
        IconPacks(missing)
        self.assertEqual(missing.store.data['ui']['iconStyle'], 'line')

    def test_reject_bad_packages_without_publishing_files(self):
        good = (ICONS / 'full/sidebar-folder.svg').read_bytes()
        for bad in ({'unknown.svg': good}, {'../sidebar-folder.svg': good}, {'sidebar-folder.png': b'broken'},
                    {'sidebar-folder.svg': good, 'icons/sidebar-folder.svg': good},
                    {'sidebar-folder.svg': b'<svg><image href="file:///image.png"/></svg>'},
                    {'sidebar-folder.svg': b'X' * (1024**2 + 1)}):
            with self.subTest(files=list(bad)), self.assertRaises(ValueError):
                self.install(bad)
            self.assertFalse(any((self.root / 'icon-packs').iterdir()))
        self.assertFalse((self.root / 'sidebar-folder.svg').exists())
        self.assertEqual(self.owner.store.data['ui']['iconStyle'], 'line')
