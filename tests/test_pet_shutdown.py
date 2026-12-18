import unittest
from app.pet_input import PetInputMask
from PySide6.QtCore import QUrl, QRectF


class PetShutdown(unittest.TestCase):
    def test_late_mask_calls_are_inert(self):
        mask = PetInputMask(None)
        calls = []
        mask.changed.connect(lambda: calls.append(True))
        mask.clear()
        mask.close()
        mask.clear()
        mask.close()
        rect = QRectF()
        with self.subTest('deferred update'):
            mask.update(None, QUrl.fromLocalFile('late.png'), rect, 0, rect, rect)
        with self.subTest('late shape'):
            self.assertIsNone(mask._shape('other.png'))
        self.assertEqual(calls, [True])

    def test_rejected_submission_can_be_retried(self):
        mask = PetInputMask(None)
        self.addCleanup(mask.close)
        mask._executor.shutdown()
        self.assertIsNone(mask._shape('late.png'))
        self.assertEqual(mask._path, '')
        self.assertIsNone(mask._pending)
