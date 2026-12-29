from unittest import TestCase

from app.pi_capabilities import ARCHIVE_TOOLS, catalog


class ArchiveSources(TestCase):
    def test_native_archive_sources(self):
        for name in ARCHIVE_TOOLS:
            for source in ('<inline:umeko-session-archive>', 'native', 'builtin:' + name, 'Pi'):
                with self.subTest(name=name, source=source):
                    rows = catalog({'toolCatalog': [{'name': name, 'source': source}]})
                    owner = next(row['owner'] for row in rows if row['name'] == name)
                    self.assertEqual(owner, 'Pi' if source == 'Pi' else 'native')
