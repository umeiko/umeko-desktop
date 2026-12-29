"""Reading state is bounded independently of the settings and transcript stores."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from app.chat_state import ScopeKey, ViewportState
from app.chat_state_store import ChatStateRepository
from tests.test_preview_channel import qt_application


class ReadingStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_application()

    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.directory = Path(root.name)
        self.store = ChatStateRepository(self.directory)
        self.addCleanup(self.store.close)

    def test_owner_cleanup_preserves_other_namespaces(self):
        main = ScopeKey('session', 'a/b')
        child = ScopeKey('subagent', 'a/b', 'c')
        sibling = ScopeKey('subagent', 'a', 'b/c')
        agent = ScopeKey('global_agent', 'a/b')
        external = ScopeKey('session', 'a/b', runtime='external_pi')
        keys = [main, child, sibling, agent, external]
        self.assertEqual(len({key.encode() for key in keys}), 5)
        for i, key in enumerate(keys):
            self.store.put(key, ViewportState(False, row=i))
        self.store.submit()
        self.store.delete_owner(main.owner)
        self.store.close()
        fresh = ChatStateRepository(self.directory)
        self.addCleanup(fresh.close)
        for key in (main, child, external):
            self.assertIsNone(fresh.get(key))
        self.assertEqual(fresh.get(sibling).row, 2)
        self.assertEqual(fresh.get(agent).row, 3)
        self.assertFalse((self.directory / 'settings.json').exists())

    def test_limits_and_coalesced_exit_save(self):
        for i in range(2010):
            self.store.put(ScopeKey('session', str(i)), ViewportState(False, row=i))
        last = ScopeKey('session', '2009')
        self.store.put(last, ViewportState(False, row=44, live_revision=99))
        self.assertLessEqual(len(self.store.cache), 256)
        self.assertLessEqual(self.store.cache_bytes, 512 * 1024)
        self.store.close()
        db = sqlite3.connect(self.store.path)
        self.addCleanup(db.close)
        self.assertEqual(db.execute('SELECT count(*) FROM viewports').fetchone()[0], 2000)
        fresh = ChatStateRepository(self.directory)
        self.addCleanup(fresh.close)
        self.assertIsNone(fresh.get(ScopeKey('session', '0')))
        self.assertEqual((fresh.get(last).row, fresh.get(last).live_revision), (44, 0))
