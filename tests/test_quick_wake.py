import unittest

from app.desktop_preferences import normalize, validate_patch
from app.quick_wake import DoubleAlt


class QuickWakeTests(unittest.TestCase):
    def tap(self, gesture, time):
        self.assertFalse(gesture.alt(1, True, time))
        return gesture.alt(1, False, time + 60)

    def test_only_one_activation_in_a_triple_tap(self):
        gesture = DoubleAlt()
        self.assertFalse(self.tap(gesture, 100))
        self.assertTrue(self.tap(gesture, 280))
        self.assertFalse(self.tap(gesture, 400))

    def test_slow_taps_holds_and_repeats_do_not_activate(self):
        gesture = DoubleAlt()
        self.assertFalse(self.tap(gesture, 100))
        self.assertFalse(self.tap(gesture, 1000))
        self.assertFalse(gesture.alt(1, True, 1200))
        self.assertFalse(gesture.alt(1, True, 1500))
        self.assertFalse(gesture.alt(1, False, 1600))
        self.assertFalse(self.tap(gesture, 1700))

    def test_alt_chords_cancel_both_taps(self):
        gesture = DoubleAlt()
        self.assertFalse(self.tap(gesture, 100))
        self.assertFalse(gesture.alt(1, True, 200))
        gesture.interrupt()  # Alt+Tab or another key.
        self.assertFalse(gesture.alt(1, False, 250))
        self.assertFalse(self.tap(gesture, 320))
        self.assertFalse(gesture.alt(1, True, 450, modified=True))
        self.assertFalse(gesture.alt(1, False, 510))
        self.assertFalse(self.tap(gesture, 600))
        self.assertTrue(self.tap(gesture, 750))

    def test_overlapping_alt_keys_do_not_activate(self):
        gesture = DoubleAlt()
        self.assertFalse(gesture.alt(2, True, 100))
        self.assertFalse(self.tap(gesture, 200))
        self.assertFalse(self.tap(gesture, 300))
        self.assertFalse(gesture.alt(2, False, 400))

    def test_setting_defaults_on_and_can_be_disabled(self):
        self.assertTrue(normalize({})['quickWakeEnabled'])
        self.assertFalse(normalize(validate_patch({'quickWakeEnabled': False}))['quickWakeEnabled'])
        with self.assertRaises(ValueError):
            validate_patch({'quickWakeEnabled': 'false'})
