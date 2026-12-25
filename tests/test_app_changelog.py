"""Tests for offline app version, build metadata, and local release changelog queries."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ.setdefault("UMEKO_PET_TEST_MUTE", "1")

from PySide6.QtCore import QCoreApplication, QObject

from app.app_changelog import (
    MAX_LIMIT,
    MAX_MAX_CHARS,
    MIN_MAX_CHARS,
    load_local_releases,
    read_version_and_changelog,
    version_key,
)
from app.project_info import VERSION
from app.umeko_control import UmekoControl


def _write_release(root: Path, filename: str, content: str) -> Path:
    path = root / "docs" / "releases" / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")
    return path


class AppChangelogUnitTests(unittest.TestCase):
    def test_semantic_version_ordering_and_non_release_filtering(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in (
                "v0.8.0.md",
                "v0.9.2.md",
                "v0.9.9.md",
                "v0.9.10.md",
                "v0.9.15-rc.1.md",
                "v0.9.15.md",
                "v1.0.0.md",
                "README.md",
                "vbad.md",
                "v0.9.99.txt",
            ):
                _write_release(root, name, f"# Release {name}\n\n- Entry for {name}\n")
            (root / "docs" / "releases" / "v9.9.9.md").mkdir()

            entries = load_local_releases(root)
            self.assertEqual(
                [item.version for item in entries],
                ["1.0.0", "0.9.15", "0.9.15-rc.1", "0.9.10", "0.9.9", "0.9.2", "0.8.0"],
            )
            self.assertGreater(version_key("0.9.15"), version_key("0.9.10"))
            self.assertGreater(version_key("0.9.10"), version_key("0.9.9"))
            self.assertGreater(version_key("0.9.9"), version_key("0.9.2"))

    def test_default_query_matches_real_repository_version_and_notes(self):
        result = read_version_and_changelog(ROOT, kernel_version="1.5.2", packaged=False)
        self.assertEqual(result["umekoVersion"], VERSION)
        self.assertEqual(result["kernelVersion"], "1.5.2")
        self.assertEqual(result["platform"], sys.platform)
        self.assertFalse(result["packaged"])
        self.assertIsInstance(result["build"], dict)
        self.assertIsNone(result["requested"])

        versions = result["availableVersions"]
        self.assertGreater(len(versions), 10)
        self.assertEqual(versions[0], VERSION)
        self.assertLess(versions.index("0.9.15"), versions.index("0.9.14"))
        self.assertLess(versions.index("0.9.14"), versions.index("0.9.10"))
        self.assertLess(versions.index("0.9.10"), versions.index("0.9.9"))
        self.assertLess(versions.index("0.9.9"), versions.index("0.9.3"))

        expected_notes = (ROOT / "docs" / "releases" / f"v{VERSION}.md").read_text(encoding="utf-8").strip()
        self.assertTrue(result["current"]["found"])
        self.assertEqual(result["current"]["version"], VERSION)
        self.assertEqual(result["current"]["title"], f"Umeko {VERSION}")
        self.assertEqual(result["current"]["notes"], expected_notes)
        self.assertFalse(result["current"]["truncated"])

        self.assertEqual(len(result["releases"]), 5)
        self.assertEqual([r["version"] for r in result["releases"]], versions[:5])
        self.assertEqual(result["releases"][0]["notes"], expected_notes)

        prefixed = read_version_and_changelog(ROOT, current_version="v" + VERSION, packaged=False)
        self.assertEqual(prefixed["umekoVersion"], VERSION)
        self.assertTrue(prefixed["current"]["found"])
        self.assertEqual(prefixed["current"]["notes"], expected_notes)

        unreleased = read_version_and_changelog(ROOT, current_version="9.9.9", packaged=False)
        self.assertFalse(unreleased["current"]["found"])
        self.assertEqual(unreleased["current"]["version"], "9.9.9")
        self.assertEqual(unreleased["current"]["notes"], "")

    def test_specific_version_query_with_and_without_v_prefix_and_missing_version(self):
        expected_notes = (ROOT / "docs" / "releases" / "v0.9.14.md").read_text(encoding="utf-8").strip()
        for query in ("0.9.14", "v0.9.14", " V0.9.14 "):
            with self.subTest(query=query):
                result = read_version_and_changelog(ROOT, version=query, packaged=False)
                req = result["requested"]
                self.assertIsNotNone(req)
                self.assertTrue(req["found"])
                self.assertEqual(req["version"], "0.9.14")
                self.assertEqual(req["title"], "Umeko 0.9.14")
                self.assertEqual(req["notes"], expected_notes)
                self.assertFalse(req["truncated"])

        for missing in ("99.99.99", "v99.99.99", "not-a-version"):
            with self.subTest(missing=missing):
                result = read_version_and_changelog(ROOT, version=missing, packaged=False)
                req = result["requested"]
                self.assertIsNotNone(req)
                self.assertFalse(req["found"])
                self.assertTrue(req["error"])
                self.assertEqual(req["notes"], "")

    def test_limit_include_notes_and_max_chars_strictly_bound_utf8_output(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for minor in range(1, 26):
                body = f"# Umeko 0.{minor}.0\n\n" + "".join(
                    f"- 第 {i} 条更新说明：包含中文、emoji 🚀 与标点符号。\n" for i in range(40)
                )
                _write_release(root, f"v0.{minor}.0.md", body)

            clamped_low = read_version_and_changelog(root, current_version="0.25.0", limit=0, max_chars=100, packaged=False)
            self.assertEqual(len(clamped_low["releases"]), 1)
            self.assertTrue(clamped_low["current"]["truncated"])
            self.assertLessEqual(len(clamped_low["current"]["notes"]), MIN_MAX_CHARS)
            self.assertTrue(clamped_low["releases"][0]["truncated"])
            self.assertLessEqual(len(clamped_low["releases"][0]["notes"]), MIN_MAX_CHARS)
            clamped_low["current"]["notes"].encode("utf-8")

            bounded = read_version_and_changelog(
                root,
                current_version="0.25.0",
                version="v0.24.0",
                limit=5,
                max_chars=500,
                packaged=False,
            )
            self.assertEqual(len(bounded["releases"]), 5)
            total_release_chars = sum(len(item["notes"]) for item in bounded["releases"])
            self.assertLessEqual(total_release_chars, 500)
            self.assertTrue(any(item["truncated"] for item in bounded["releases"]))
            self.assertLessEqual(len(bounded["requested"]["notes"]), 500)
            self.assertTrue(bounded["requested"]["truncated"])
            for item in bounded["releases"]:
                item["notes"].encode("utf-8")

            clamped_high = read_version_and_changelog(
                root,
                current_version="0.25.0",
                limit=99,
                max_chars=999999,
                packaged=False,
            )
            self.assertEqual(len(clamped_high["releases"]), MAX_LIMIT)
            self.assertLessEqual(
                sum(len(item["notes"]) for item in clamped_high["releases"]),
                MAX_MAX_CHARS,
            )

            titles_only = read_version_and_changelog(
                root,
                current_version="0.25.0",
                version="0.24.0",
                limit=3,
                include_notes=False,
                packaged=False,
            )
            self.assertEqual(len(titles_only["availableVersions"]), 25)
            self.assertEqual(titles_only["current"]["notes"], "")
            self.assertEqual(titles_only["current"]["title"], "Umeko 0.25.0")
            self.assertFalse(titles_only["current"]["truncated"])
            self.assertEqual(titles_only["requested"]["notes"], "")
            self.assertEqual(titles_only["requested"]["title"], "Umeko 0.24.0")
            self.assertTrue(all(item["notes"] == "" and not item["truncated"] for item in titles_only["releases"]))

    def test_offline_zero_network_and_source_vs_packaged_layouts(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            _write_release(root, f"v{VERSION}.md", f"# Umeko {VERSION}\n\n- Packaged note\n")
            dev_meta = {
                "version": VERSION,
                "commit": "1234567890abcdef",
                "builtAt": "2026-12-25T00:00:00+00:00",
                "channel": "dev",
            }
            (root / "build").mkdir(parents=True, exist_ok=True)
            (root / "build" / "build-info.json").write_text(json.dumps(dev_meta), encoding="utf-8")

            pkg_meta = {
                "version": VERSION,
                "commit": "fedcba0987654321",
                "builtAt": "2026-12-25T01:00:00+00:00",
                "channel": "release",
            }
            (root / "build-info.json").write_text(json.dumps(pkg_meta), encoding="utf-8")

            with patch.object(urllib.request, "urlopen", side_effect=AssertionError("No network allowed")), \
                 patch.object(urllib.request, "build_opener", side_effect=AssertionError("No network allowed")), \
                 patch.object(socket, "create_connection", side_effect=AssertionError("No socket allowed")), \
                 patch.object(subprocess, "run", side_effect=AssertionError("No subprocess allowed")), \
                 patch.object(subprocess, "check_output", side_effect=AssertionError("No subprocess allowed")):
                dev_result = read_version_and_changelog(root, kernel_version="1.5.2", packaged=False)
                pkg_result = read_version_and_changelog(root, kernel_version="1.5.2", packaged=True)
                with patch.object(sys, "frozen", True, create=True):
                    auto_frozen_result = read_version_and_changelog(root, kernel_version="1.5.2")

            self.assertFalse(dev_result["packaged"])
            self.assertEqual(dev_result["build"]["commit"], "1234567890abcdef")
            self.assertEqual(dev_result["build"]["channel"], "dev")

            self.assertTrue(pkg_result["packaged"])
            self.assertEqual(pkg_result["build"]["commit"], "fedcba0987654321")
            self.assertEqual(pkg_result["build"]["channel"], "release")
            self.assertIn("Packaged note", pkg_result["current"]["notes"])
            self.assertTrue(auto_frozen_result["packaged"])
            self.assertEqual(auto_frozen_result["build"]["commit"], "fedcba0987654321")

            for kwargs in (
                {"version": 123},
                {"limit": True},
                {"include_notes": 1},
                {"max_chars": "500"},
            ):
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                    read_version_and_changelog(root, **kwargs)

            # Stale version or malformed build-info.json degrades cleanly to empty dict.
            (root / "build-info.json").write_text(json.dumps({**pkg_meta, "version": "0.0.1"}), encoding="utf-8")
            self.assertEqual(read_version_and_changelog(root, packaged=True)["build"], {})
            (root / "build-info.json").write_text("{not-json", encoding="utf-8")
            self.assertEqual(read_version_and_changelog(root, packaged=True)["build"], {})

        with tempfile.TemporaryDirectory() as empty_temp:
            empty_result = read_version_and_changelog(Path(empty_temp), packaged=True)
            self.assertEqual(empty_result["availableVersions"], [])
            self.assertEqual(empty_result["releases"], [])
            self.assertEqual(empty_result["build"], {})
            self.assertFalse(empty_result["current"]["found"])


class UmekoControlChangelogIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.control = UmekoControl.__new__(UmekoControl)
        QObject.__init__(self.control)
        raw_ops = json.loads((ROOT / "runtime" / "umeko-operations.json").read_text(encoding="utf-8"))["operations"]
        self.control.operations = {
            name: spec for name, spec in raw_ops.items() if "python" in spec.get("editions", ["python"])
        }
        self.control.jobs = {}
        self.control.b = SimpleNamespace(
            root=ROOT,
            kernelVersion="1.5.2",
            desktopPlugins=SimpleNamespace(global_agents=SimpleNamespace(im_channel=None)),
        )

    def test_operations_list_exposes_system_changelog_as_read_only(self):
        listed = self.control.execute({"operation": "operations.list", "arguments": {"prefix": "system."}})
        self.assertTrue(listed["ok"], listed)
        self.assertIn("system.changelog", listed["operations"])
        self.assertTrue(listed["operations"]["system.changelog"]["read"])
        self.assertIn("system.changelog", listed["reads"])

    def test_dispatch_system_changelog_succeeds_without_approval_and_validates_args(self):
        busy_caller = SimpleNamespace(id="chat-1", busy=True, global_agent="", im_channel="")
        res = self.control.execute({"operation": "system.changelog", "arguments": {}}, caller=busy_caller)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["operation"], "system.changelog")
        self.assertEqual(res["umekoVersion"], VERSION)
        self.assertEqual(res["kernelVersion"], "1.5.2")
        self.assertTrue(res["current"]["found"])
        self.assertEqual(len(res["releases"]), 5)

        specific = self.control.execute(
            {"operation": "system.changelog", "arguments": {"version": "v0.9.14", "limit": 2, "includeNotes": False}}
        )
        self.assertTrue(specific["ok"], specific)
        self.assertTrue(specific["requested"]["found"])
        self.assertEqual(specific["requested"]["version"], "0.9.14")
        self.assertEqual(specific["requested"]["notes"], "")
        self.assertEqual(len(specific["releases"]), 2)

        batched = self.control.execute(
            {"operation": "batch", "arguments": {"operations": [{"operation": "system.changelog", "arguments": {"limit": 1}}]}}
        )
        self.assertTrue(batched["ok"], batched)
        self.assertEqual(len(batched["results"][0]["releases"]), 1)

        for bad_args in (
            {"unknown": 1},
            {"version": 123},
            {"limit": "5"},
            {"limit": True},
            {"includeNotes": "true"},
            {"maxChars": 12.5},
        ):
            with self.subTest(bad_args=bad_args):
                failed = self.control.execute({"operation": "system.changelog", "arguments": bad_args})
                self.assertFalse(failed["ok"], failed)


class ChangelogPackagingTests(unittest.TestCase):
    def test_all_platform_packaging_specs_include_docs_releases(self):
        win_spec = (ROOT / "scripts" / "umeko-windows.spec").read_text(encoding="utf-8")
        self.assertIn("('docs/releases', 'docs/releases')", win_spec)

        unix_build = (ROOT / "build.sh").read_text(encoding="utf-8")
        self.assertIn("--add-data 'docs/releases:docs/releases'", unix_build)

        ci_smoke = (ROOT / "scripts" / "ci-smoke.py").read_text(encoding="utf-8")
        self.assertIn("docs/releases", ci_smoke)

    def test_bundled_docs_releases_contains_only_small_markdown_notes(self):
        releases_dir = ROOT / "docs" / "releases"
        self.assertTrue(releases_dir.is_dir())
        files = list(releases_dir.rglob("*"))
        self.assertGreater(len(files), 0)
        total_bytes = 0
        for item in files:
            self.assertTrue(item.is_file(), f"Unexpected non-file in docs/releases: {item}")
            self.assertEqual(item.suffix.lower(), ".md", f"Unexpected non-markdown file in docs/releases: {item}")
            total_bytes += item.stat().st_size
        self.assertLess(total_bytes, 2 * 1024 * 1024)
        self.assertTrue((releases_dir / f"v{VERSION}.md").is_file())

    def test_agent_docs_mention_system_changelog(self):
        for name in ("operations.md", "control.md"):
            content = (ROOT / "runtime" / "umeko-docs" / name).read_text(encoding="utf-8")
            self.assertIn("system.changelog", content, name)
            if name == "operations.md":
                self.assertIn("availableVersions", content, name)


if __name__ == "__main__":
    unittest.main()
