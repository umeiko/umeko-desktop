"""Desktop-only boundaries for the optional local computer-use adapter."""
import hashlib
import json
from pathlib import Path
import zipfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from scripts.cua_bundle import catalog_entry
from app.terminal_host import TerminalHost
from app.umeko_control import UmekoControl
from tests.test_database_attachments import _SendHarness


class ComputerUseTests(TestCase):
    def test_only_an_interactive_composer_send_marks_the_prompt(self):
        with TemporaryDirectory() as directory:
            for source in ('composer', 'workflow', 'terminal', 'resume'):
                with self.subTest(source=source):
                    host = _SendHarness(Path(directory))
                    kwargs = {
                        'composer': {},
                        'workflow': {'workflow_record': host._view},
                        'terminal': {'terminal_record': host._view},
                        'resume': {'_auto_resume': True},
                    }[source]
                    self.assertTrue(host._send('hello', **kwargs))
                    sent = host._command_pi.call_args.kwargs
                    self.assertEqual(sent.get('desktopComposer', False), source == 'composer')

    def test_attached_terminal_cannot_answer_desktop_consent(self):
        record = SimpleNamespace(id='chat', approval={'id': '123', 'desktopOnly': True})
        controller = SimpleNamespace(_session_files=SimpleNamespace(pending={}, deleted={}), _write_pi=Mock())
        host = SimpleNamespace(controller=controller, peers={'peer': record})
        with self.assertRaisesRegex(ValueError, 'desktop application'):
            TerminalHost._handle(host, 'peer', {'op': 'answer', 'approval': '123', 'value': True})
        controller._write_pi.assert_not_called()
        self.assertTrue(record.approval)

    def test_guide_is_readable_through_desktop_help(self):
        with TemporaryDirectory() as directory:
            host = SimpleNamespace(b=SimpleNamespace(
                store=SimpleNamespace(directory=Path(directory)),
                _release=Path(__file__).resolve().parents[1] / 'runtime'))
            guide = UmekoControl._execute(host, 'help', {'topic': 'computer-use'}, None, False)
            self.assertIn('cua.listApps()', guide['document'])
            self.assertIn('"reset":true', guide['document'])

    def test_windows_offline_package_pins_bytes_paths_and_helper(self):
        with TemporaryDirectory() as directory:
            archive = Path(directory) / 'umeko-cua-win-x64.zip'
            helper = b'fixture'
            manifest = dict(name='umeko-cua', protocol=1, platform='win32', arch='x64',
                            version='0.0.0-dev', entry='dist/cli.js', helper='bin/umeko-cua-windows.exe',
                            helperSha256=hashlib.sha256(helper).hexdigest())

            def pack(data):
                with zipfile.ZipFile(archive, 'w') as output:
                    output.writestr(archive.stem + '/capability.json', json.dumps(manifest))
                    output.writestr(archive.stem + '/' + manifest['entry'], 'test')
                    output.writestr(archive.stem + '/' + manifest['helper'], data)

            pack(helper)
            asset = catalog_entry(archive, archive)
            self.assertEqual(asset['id'], 'umeko-cua')
            variant = asset['variants']['windows-x64']
            self.assertEqual(variant['paths']['entry'], manifest['entry'])
            self.assertEqual(variant['sha256'], hashlib.sha256(archive.read_bytes()).hexdigest())
            self.assertEqual(variant['bytes'], archive.stat().st_size)
            pack(b'wrong')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                catalog_entry(archive, archive)
            manifest['protocol'] = 2
            pack(helper)
            with self.assertRaisesRegex(ValueError, 'Incompatible'):
                catalog_entry(archive, archive)
