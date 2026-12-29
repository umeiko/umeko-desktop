"""Exercise the Windows payload checks without installing or downloading anything."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import windows_msi as msi


class WindowsMsiTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.bundle = root / 'portable'
        self.installed = root / 'installed'
        self.marker = root / msi.MARKER
        self.marker.write_bytes(b'msi')
        for directory in (self.bundle, self.installed):
            (directory / 'nested').mkdir(parents=True)
            (directory / 'Umeko.exe').write_bytes(b'exe')
            (directory / 'nested' / 'asset').write_bytes(b'payload')
        (self.installed / msi.MARKER).write_bytes(self.marker.read_bytes())

    def verify(self):
        msi.verify_payload(self.bundle, self.installed, self.marker)

    def test_only_installer_marker_is_extra(self):
        self.verify()
        (self.installed / 'stray').touch()
        with self.assertRaisesRegex(ValueError, 'file list'):
            self.verify()

    def test_missing_marker_fails(self):
        (self.installed / msi.MARKER).unlink()
        with self.assertRaisesRegex(ValueError, 'file list'):
            self.verify()

    def test_changed_file_of_same_size_fails(self):
        (self.installed / 'nested' / 'asset').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'payload differs'):
            self.verify()

    def test_rejects_managed_source_before_preparing_wix(self):
        with patch.object(msi, 'prepare_wix') as prepare:
            with self.assertRaisesRegex(ValueError, 'portable'):
                msi.create_msi(self.installed, self.installed.parent / 'out.msi', '1.2.3')
            prepare.assert_not_called()
