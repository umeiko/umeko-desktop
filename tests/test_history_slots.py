"""Exercise the delegate model without a window or a transcript."""
from pathlib import Path
import unittest

from PySide6.QtCore import QCoreApplication, QUrl
from PySide6.QtQml import QQmlComponent, QQmlEngine


class HistorySlotsTests(unittest.TestCase):
    def setUp(self):
        self.app = QCoreApplication.instance() or QCoreApplication([])
        self.engine = QQmlEngine()
        self.warnings = []
        self.engine.warnings.connect(self.warnings.extend)
        path = Path(__file__).resolve().parents[1] / 'app/qml/HistorySlots.qml'
        self.component = QQmlComponent(self.engine, QUrl.fromLocalFile(str(path)))
        self.model = self.component.createWithInitialProperties({'keys': ['a', 'b', 'c']})
        self.assertIsNotNone(self.model, self.component.errorString())
        self.assertEqual(self.model.rowCount(), 3)
        self.events = []
        self.model.rowsInserted.connect(lambda _, a, b: self.events.append(('add', a, b)))
        self.model.rowsRemoved.connect(lambda _, a, b: self.events.append(('remove', a, b)))
        self.model.modelReset.connect(lambda: self.events.append('reset'))

    def tearDown(self):
        self.assertFalse(self.warnings, self.warnings)

    def test_same_keys_append_trim_and_empty(self):
        self.model.setProperty('keys', ['a', 'b', 'c'])
        self.assertEqual(self.events, [])
        self.model.setProperty('keys', ['a', 'b', 'c', 'd'])
        self.model.setProperty('keys', ['a', 'b'])
        self.model.setProperty('keys', [])
        self.assertEqual(self.events, [('add', 3, 3), ('remove', 2, 3), ('remove', 0, 1)])
        self.assertEqual(self.model.rowCount(), 0)

    def test_same_length_replacement_keeps_both_neighbours(self):
        self.model.setProperty('keys', ['a', 'other', 'c'])
        self.assertEqual(self.events, [('remove', 1, 1), ('add', 1, 1)])
        roles = {bytes(name): role for role, name in self.model.roleNames().items()}
        self.assertEqual([(self.model.data(self.model.index(i), roles[b'slot']),
                           self.model.data(self.model.index(i), roles[b'slotKey']))
                          for i in range(3)], [(0, 'a'), (1, 'other'), (2, 'c')])
