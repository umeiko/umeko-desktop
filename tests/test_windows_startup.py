"""Early desktop feedback and profile-scoped wake-ups on Windows."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from app import windows_startup as startup


ROOT = Path(__file__).resolve().parents[1]


class StartupTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.real_claim = startup._claim
        self.claim = self.enterContext(patch.object(startup, '_claim', return_value=123))
        self.show = self.enterContext(patch.object(startup.WindowsStartup, 'show'))
        self.enterContext(patch.dict(os.environ, QT_QPA_PLATFORM='windows'))

    def test_first_run_and_slow_launch_use_elapsed_time(self):
        with patch.object(time, 'monotonic', return_value=5):
            startup.begin(ROOT, self.directory, [], 4.9)
            self.show.assert_called_once_with(ROOT / 'app/icons/app.ico', 0)
            (self.directory / 'settings.json').touch()
            startup.begin(ROOT, self.directory, [], 4.9)
            self.assertAlmostEqual(self.show.call_args.args[1], startup.SLOW_START_SECONDS - 0.1)
            startup.begin(ROOT, self.directory, [], 1)
            self.assertEqual(self.show.call_args.args[1], 0)

    def test_early_finish_cancels_pending_splash(self):
        gate = startup.WindowsStartup(123)
        gate.finished.set()
        with patch('app.windows_splash.display') as display:
            gate._display(ROOT / 'app/icons/app.ico', 0)
            display.assert_not_called()

    def test_silent_entries(self):
        for flag in ('--smoke', '--remote-environments-smoke', '--remote-workdir-smoke'):
            self.assertIsNone(startup.begin(ROOT, self.directory, [flag], 0))
        self.claim.assert_not_called()
        for flag in ('--login-startup', '--cli-host'):
            startup.begin(ROOT, self.directory, [flag], 0)
            self.claim.assert_called_with(self.directory, False)
        with patch.dict(os.environ, QT_QPA_PLATFORM='offscreen'):
            startup.begin(ROOT, self.directory, [], 0)
        self.show.assert_not_called()

    def test_second_click_exits_before_qt(self):
        self.claim.return_value = None
        with self.assertRaises(SystemExit) as caught:
            startup.begin(ROOT, self.directory, [], 0)
        self.assertEqual(caught.exception.code, 0)
        self.claim.assert_called_once_with(self.directory, True)
        self.show.assert_not_called()

    @unittest.skipUnless(sys.platform == 'win32', 'Win32 event')
    def test_real_entry_wakes_pending_primary_without_qt(self):
        import _winapi
        from app.data_location import resolve_data_location

        # Windows CI can spell TEMP with a short name (RUNNER~1). Model the
        # primary exactly like main.py, leaving the raw path for the children.
        profile = resolve_data_location(self.directory).directory
        handle = self.real_claim(profile, True)
        self.addCleanup(_winapi.CloseHandle, handle)
        other = self.real_claim(profile / 'other', True)
        self.assertIsNotNone(other)
        self.addCleanup(_winapi.CloseHandle, other)
        env = dict(os.environ, UMEKO_DATA_DIR=str(self.directory))
        for args in (['--cli-host'], [], []):
            subprocess.run([sys.executable, 'main.py', *args], cwd=ROOT,
                           env=env, timeout=20, check=True)
            if args:
                self.assertEqual(_winapi.WaitForSingleObject(handle, 0), _winapi.WAIT_TIMEOUT)
        self.assertEqual(_winapi.WaitForSingleObject(handle, 0), 0)
        self.assertEqual(_winapi.WaitForSingleObject(handle, 0), _winapi.WAIT_TIMEOUT)
        self.assertEqual(_winapi.WaitForSingleObject(other, 0), _winapi.WAIT_TIMEOUT)
