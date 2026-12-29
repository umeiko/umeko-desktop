"""Unit tests for PaneChatComposer using the gates supplied by its three hosts."""
import os
import subprocess
import sys
import unittest
from pathlib import Path


class ComposerTest(unittest.TestCase):
    def test_pane_actions(self):
        # Keep Qt Quick isolated from discovery workers that own a QCoreApplication.
        subprocess.run([sys.executable, str(Path(__file__).with_name("composer_running_ui_smoke.py")), "panes"],
                       env=dict(os.environ, QT_QPA_PLATFORM="offscreen"), check=True)
