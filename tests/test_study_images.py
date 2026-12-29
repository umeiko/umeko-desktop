"""Focused integration for the signed-in Study workspace image library."""

import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PIL import Image
from PySide6.QtCore import QObject, Property, Signal

from app.study_images import INBOX, StudyImages


ROOT = Path(__file__).resolve().parents[1]


class Backend(QObject):
    jobDone = Signal(str, object)

    def __init__(self):
        super().__init__()
        self._closing = False
        self.job_count = 0

    def _job(self, name, function):
        self.job_count += 1
        self.jobDone.emit(name, {'ok': True, 'value': function()})


class Study(QObject):
    changed = Signal()

    def __init__(self, workspace):
        super().__init__()
        self.b = Backend()
        self.workspace = workspace
        self.notifications = []

    @Property(str, notify=changed)
    def workspacePath(self):
        return str(self.workspace)

    def _notify(self, *messages):
        self.notifications.append(messages)

    def pdf_worker_command(self):
        return [sys.executable, str(ROOT / 'main.py'), '--umeko-study-pdf']


class StudyImageTest(unittest.TestCase):
    def test_pdf_figures_html_inbox_metadata_and_workspace_isolation(self):
        with TemporaryDirectory(prefix='umeko-image-test-') as directory:
            root = Path(directory).resolve()
            workspace = root / 'study'
            reference, output = workspace / 'reference', workspace / 'output'
            reference.mkdir(parents=True)
            output.mkdir()
            blue = reference / 'figure.png'
            Image.new('RGB', (140, 100), '#0967bb').save(blue)
            (output / 'duplicate.png').write_bytes(blue.read_bytes())
            paper = reference / 'captured.pdf'
            Image.new('RGB', (120, 90), '#f1cc20').save(paper, 'PDF', title='Embedded study image')
            escaped = root / 'outside.png'
            Image.new('RGB', (40, 50), '#f07715').save(escaped)
            (output / 'report.html').write_text(
                '<img src="../reference/figure.png" alt="Original illustration">'
                '<img src="../../outside.png" alt="Not in the workspace">'
                '<img src="https://example.invalid/nonlocal.png" alt="Do not fetch">',
                encoding='utf-8',
            )
            study = Study(workspace)
            library = StudyImages(study)
            library.refresh(workspace)
            assets = {row['caption']: row for row in library.images}
            assert len(assets) == 2, assets
            local = assets['Original illustration']
            self.assertEqual(Path(local['path']).read_bytes(), blue.read_bytes())
            self.assertEqual({'reference/figure.png', 'output/duplicate.png', 'output/report.html'},
                             set(local['sources']))
            figure = assets['Embedded study image · p. 1']
            self.assertEqual(figure['sources'], ['reference/captured.pdf · p. 1'])
            self.assertEqual((figure['width'], figure['height']), (120, 90))
            with Image.open(figure['path']) as extracted:
                self.assertEqual(extracted.size, (120, 90))
            self.assertTrue(library.labelImage(local['id'], 'Figure caption', 'Concept', 'Method， Diagram'))
            self.assertEqual(library.agent(workspace, {'action': 'search', 'query': 'diagram'})['images'][0]['tags'],
                             ['Method', 'Diagram'])
            self.assertTrue(library.removeImage(figure['id']))
            self.assertFalse(Path(figure['path']).exists())
            self.assertFalse(study.notifications)
            with self.assertRaises((OSError, ValueError)):
                library.agent(workspace, {'action': 'import', 'path': str(escaped)})

            inbox = workspace / INBOX
            inbox.mkdir()
            download = inbox / 'network.png'
            download.write_bytes(escaped.read_bytes())
            self.assertEqual(library.agent(workspace, {'action': 'import', 'path': str(download),
                                                       'source': 'https://example.invalid/figure.png',
                                                       'caption': 'Imported illustration'}), {'queued': True})
            self.assertFalse(download.exists())
            self.assertEqual(library.agent(workspace, {'action': 'search', 'query': 'imported'})['images'][0]['sources'],
                             ['https://example.invalid/figure.png'])

            study.workspace = root / 'another-study'
            study.workspace.mkdir()
            study.changed.emit()
            self.assertEqual(library.images, [])
            reopened_study = Study(workspace)
            reopened = StudyImages(reopened_study)
            reopened.refresh(workspace)
            self.assertEqual({row['caption'] for row in reopened.images},
                             {'Figure caption', 'Imported illustration'})


if __name__ == '__main__':
    unittest.main()
