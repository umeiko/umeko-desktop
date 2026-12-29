"""Release publication and recovery with an isolated build directory."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from prepare_runtime import RELEASE_NAME, prepare_release
from app.pi_runtime import SUBAGENT_BUNDLE, current_subagent_bundle


class BundleBuildTests(unittest.TestCase):
    def setUp(self):
        self.source = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bridge = self.source / "bridge.mjs"
        self.bridge.write_text('const SUBAGENT_BUNDLE_COMPAT = "current";\n', encoding="utf-8")
        self.target = self.source / "releases" / RELEASE_NAME
        self.target.mkdir(parents=True)
        self.enterContext(patch("prepare_runtime.verify_runtime"))
        self.enterContext(patch("prepare_runtime.subprocess.run"))
        self.project = self.enterContext(patch("prepare_runtime.project_runtime", side_effect=self.build))

    def build(self, source, stage, *, typebox_bundle):
        self.assertNotEqual(stage, self.target)
        self.assertTrue(self.target.exists())
        stage.mkdir()
        (stage / SUBAGENT_BUNDLE).write_bytes(b'export const subagentCompat = "current";\n')

    def test_missing_and_stale_rebuilt_then_current_reused(self):
        for old in (None, b'export const subagentCompat = "old";\n', b"truncated"):
            with self.subTest(old=old):
                if old:
                    (self.target / SUBAGENT_BUNDLE).write_bytes(old)
                self.assertEqual(prepare_release(self.source), self.target)
                self.assertTrue(current_subagent_bundle(self.target, self.bridge))
        prepare_release(self.source)
        self.assertEqual(self.project.call_count, 3)

    @unittest.skipUnless(os.name == "nt", "Windows sharing violation")
    def test_locked_previous_is_removed_on_reuse_after_unlock(self):
        previous = self.target.with_name(self.target.name + ".previous")
        (self.target / "old.mjs").write_bytes(b"old")
        remove = shutil.rmtree

        def locked_cleanup(path, *args, **kwargs):
            if Path(path) == previous:
                with (previous / "old.mjs").open("rb"):
                    return remove(path, *args, **kwargs)
            return remove(path, *args, **kwargs)

        with patch("prepare_runtime.shutil.rmtree", side_effect=locked_cleanup):
            self.assertEqual(prepare_release(self.source), self.target)
            self.assertTrue(current_subagent_bundle(self.target, self.bridge))
            self.assertTrue((previous / "old.mjs").exists())
        self.assertEqual(prepare_release(self.source), self.target)
        self.assertFalse(previous.exists())
        self.project.assert_called_once()

    def test_esbuild_failure_discards_stage_and_retry_publishes(self):
        def fail(source, stage, *, typebox_bundle):
            stage.mkdir()
            (stage / SUBAGENT_BUNDLE).write_bytes(b"partial")
            raise subprocess.CalledProcessError(1, "esbuild")

        original = self.target / "manifest.json"
        original.write_bytes(b"original")
        self.project.side_effect = fail
        with self.assertRaises(subprocess.CalledProcessError):
            prepare_release(self.source)
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])
        self.assertEqual(original.read_bytes(), b"original")
        self.assertFalse((self.target / SUBAGENT_BUNDLE).exists())
        self.project.side_effect = self.build
        prepare_release(self.source)
        self.assertTrue(current_subagent_bundle(self.target, self.bridge))
        self.assertFalse(original.exists())
