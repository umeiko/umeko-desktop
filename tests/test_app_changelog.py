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
    _allowed_roots,
    load_local_releases,
    read_version_and_changelog,
    version_key,
)
from app.im_widget_channel import ImWidgetChannel
from app.project_info import VERSION
from app.umeko_control import UmekoControl


def _write_release(root: Path, filename: str, content: str) -> Path:
    path = root / "docs" / "releases" / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")
    return path


def _total_notes_chars(payload: dict) -> int:
    requested_notes = (payload.get("requested") or {}).get("notes", "")
    current_notes = (payload.get("current") or {}).get("notes", "")
    release_notes = sum(len(item["notes"]) for item in payload.get("releases", []))
    return len(requested_notes) + len(current_notes) + release_notes


class AppChangelogUnitTests(unittest.TestCase):
    def test_semantic_version_and_prerelease_ordering_and_filtering(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in (
                "v0.8.0.md",
                "v0.9.2.md",
                "v0.9.9.md",
                "v0.9.10.md",
                "v0.9.15-beta.1.md",
                "v0.9.15-rc.1.md",
                "v0.9.15-rc.2.md",
                "v0.9.15-rc.10.md",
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
                [
                    "1.0.0",
                    "0.9.15",
                    "0.9.15-rc.10",
                    "0.9.15-rc.2",
                    "0.9.15-rc.1",
                    "0.9.15-beta.1",
                    "0.9.10",
                    "0.9.9",
                    "0.9.2",
                    "0.8.0",
                ],
            )
            self.assertGreater(version_key("0.9.15"), version_key("0.9.15-rc.10"))
            self.assertGreater(version_key("0.9.15-rc.10"), version_key("0.9.15-rc.2"))
            self.assertGreater(version_key("0.9.15-rc.2"), version_key("0.9.15-rc.1"))
            self.assertGreater(version_key("0.9.15-rc.1"), version_key("0.9.15-beta.1"))
            self.assertGreater(version_key("0.9.10"), version_key("0.9.9"))

            for query, expected_ver in (("v0.9.15-rc.10", "0.9.15-rc.10"), ("0.9.15-rc.2", "0.9.15-rc.2")):
                res = read_version_and_changelog(root, current_version="0.9.15", version=query, packaged=False)
                self.assertTrue(res["requested"]["found"])
                self.assertEqual(res["requested"]["version"], expected_ver)
                self.assertIn(f"Entry for v{expected_ver}.md", res["requested"]["notes"])

    def test_utf8_bom_release_notes_extract_h1_title_cleanly(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "docs" / "releases" / "v0.9.15.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"\xef\xbb\xbf# Umeko 0.9.15 BOM\n\n- Works cleanly with BOM\n")

            result = read_version_and_changelog(root, current_version="0.9.15", packaged=False)
            self.assertEqual(result["current"]["title"], "Umeko 0.9.15 BOM")
            self.assertNotIn("\ufeff", result["current"]["title"])
            self.assertNotIn("\ufeff", result["current"]["notes"])
            self.assertTrue(result["current"]["notes"].startswith("# Umeko 0.9.15 BOM"))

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

        expected_notes = (ROOT / "docs" / "releases" / f"v{VERSION}.md").read_text(encoding="utf-8-sig").strip()
        expected_heading = next(
            (line.lstrip("#").strip() for line in expected_notes.splitlines() if line.strip().startswith("#")),
            f"Umeko {VERSION}",
        )
        self.assertTrue(result["current"]["found"])
        self.assertEqual(result["current"]["version"], VERSION)
        self.assertEqual(result["current"]["title"], expected_heading)
        self.assertIn(VERSION, result["current"]["title"])
        self.assertEqual(result["current"]["notes"], expected_notes)
        self.assertFalse(result["current"]["truncated"])

        self.assertEqual(len(result["releases"]), 5)
        self.assertEqual([r["version"] for r in result["releases"]], versions[:5])
        self.assertEqual(result["releases"][0]["notes"], expected_notes)
        self.assertLessEqual(_total_notes_chars(result), 12000)

        prefixed = read_version_and_changelog(ROOT, current_version="v" + VERSION, packaged=False)
        self.assertEqual(prefixed["umekoVersion"], VERSION)
        self.assertTrue(prefixed["current"]["found"])
        self.assertEqual(prefixed["current"]["notes"], expected_notes)

        unreleased = read_version_and_changelog(ROOT, current_version="9.9.9", packaged=False)
        self.assertFalse(unreleased["current"]["found"])
        self.assertEqual(unreleased["current"]["version"], "9.9.9")
        self.assertEqual(unreleased["current"]["notes"], "")

    def test_specific_version_query_and_hostile_version_rejection(self):
        expected_notes = (ROOT / "docs" / "releases" / "v0.9.14.md").read_text(encoding="utf-8-sig").strip()
        for query in ("0.9.14", "v0.9.14", " V0.9.14 "):
            with self.subTest(query=query):
                result = read_version_and_changelog(ROOT, version=query, packaged=False)
                req = result["requested"]
                self.assertIsNotNone(req)
                self.assertTrue(req["found"])
                self.assertEqual(req["version"], "0.9.14")
                self.assertIn("0.9.14", req["title"])
                self.assertEqual(req["notes"], expected_notes)
                self.assertFalse(req["truncated"])

        for missing in ("99.99.99", "v99.99.99"):
            with self.subTest(missing=missing):
                result = read_version_and_changelog(ROOT, version=missing, packaged=False)
                req = result["requested"]
                self.assertIsNotNone(req)
                self.assertFalse(req["found"])
                self.assertEqual(req["version"], "99.99.99")
                self.assertIn("99.99.99", req["error"])
                self.assertEqual(req["notes"], "")

        hostile_inputs = (
            "../README.md",
            "../../etc/passwd",
            "C:\\Windows\\win.ini",
            "v0.9.15\x00",
            "v0.9.15\ninjected",
            "\x07",
            "not-a-version",
            "9" * 200,
        )
        for hostile in hostile_inputs:
            with self.subTest(hostile=hostile[:32]):
                result = read_version_and_changelog(ROOT, version=hostile, packaged=False)
                req = result["requested"]
                self.assertIsNotNone(req)
                self.assertFalse(req["found"])
                self.assertEqual(req["version"], "")
                self.assertEqual(req["notes"], "")
                self.assertTrue(req["error"])
                self.assertLessEqual(len(req["error"]), 100)
                for forbidden in ("..", "passwd", "win.ini", "\x00", "\n", "\x07", "9" * 30):
                    self.assertNotIn(forbidden, req["error"])
                    self.assertNotIn(forbidden, req["version"])

    def test_shared_max_chars_budget_limit_and_negative_bounds(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for minor in range(1, 26):
                body = f"# Umeko 0.{minor}.0\n\n" + "".join(
                    f"- 第 {i} 条更新说明：包含中文、emoji 🚀 与标点符号。\n" for i in range(40)
                )
                _write_release(root, f"v0.{minor}.0.md", body)

            # Negative/zero limit & maxChars clamp cleanly and obey total shared budget <= MIN_MAX_CHARS.
            for bad_limit, bad_max in ((0, 100), (-5, 0), (-1, -500)):
                with self.subTest(limit=bad_limit, max_chars=bad_max):
                    clamped = read_version_and_changelog(
                        root,
                        current_version="0.25.0",
                        version="v0.24.0",
                        limit=bad_limit,
                        max_chars=bad_max,
                        packaged=False,
                    )
                    self.assertEqual(len(clamped["releases"]), 1)
                    self.assertLessEqual(_total_notes_chars(clamped), MIN_MAX_CHARS)
                    self.assertTrue(clamped["requested"]["truncated"])
                    self.assertEqual(clamped["current"]["notes"], "")
                    self.assertTrue(clamped["current"]["truncated"])
                    self.assertEqual(clamped["releases"][0]["notes"], "")
                    self.assertTrue(clamped["releases"][0]["truncated"])
                    clamped["requested"]["notes"].encode("utf-8")

            # Priority order requested -> current -> releases under shared 1800-char budget:
            # requested (~1200 chars) fits, current truncates with remaining (~600 chars) and zeroes budget -> releases empty.
            partial = read_version_and_changelog(
                root,
                current_version="0.25.0",
                version="v0.24.0",
                limit=5,
                max_chars=1800,
                packaged=False,
            )
            self.assertLessEqual(_total_notes_chars(partial), 1800)
            self.assertFalse(partial["requested"]["truncated"])
            self.assertTrue(partial["current"]["truncated"])
            self.assertTrue(partial["current"]["notes"])
            self.assertTrue(all(item["notes"] == "" and item["truncated"] for item in partial["releases"]))
            for text in (partial["requested"]["notes"], partial["current"]["notes"]):
                text.encode("utf-8")

            # Without version query, current -> releases share budget and truncating inside releases zeroes remaining.
            no_query = read_version_and_changelog(
                root,
                current_version="0.25.0",
                limit=5,
                max_chars=2000,
                packaged=False,
            )
            self.assertLessEqual(_total_notes_chars(no_query), 2000)
            self.assertFalse(no_query["current"]["truncated"])
            self.assertTrue(no_query["releases"][0]["truncated"])
            self.assertTrue(all(item["notes"] == "" and item["truncated"] for item in no_query["releases"][1:]))

            clamped_high = read_version_and_changelog(
                root,
                current_version="0.25.0",
                limit=99,
                max_chars=999999,
                packaged=False,
            )
            self.assertEqual(len(clamped_high["releases"]), MAX_LIMIT)
            self.assertLessEqual(_total_notes_chars(clamped_high), MAX_MAX_CHARS)

            titles_only = read_version_and_changelog(
                root,
                current_version="0.25.0",
                version="0.24.0",
                limit=3,
                include_notes=False,
                packaged=False,
            )
            self.assertEqual(len(titles_only["availableVersions"]), 25)
            self.assertEqual(_total_notes_chars(titles_only), 0)
            self.assertEqual(titles_only["current"]["title"], "Umeko 0.25.0")
            self.assertFalse(titles_only["current"]["truncated"])
            self.assertEqual(titles_only["requested"]["title"], "Umeko 0.24.0")
            self.assertTrue(all(item["notes"] == "" and not item["truncated"] for item in titles_only["releases"]))

    def test_offline_build_metadata_allowlist_version_match_and_layouts(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            _write_release(root, f"v{VERSION}.md", f"# Umeko {VERSION}\n\n- Packaged note\n")
            dev_meta = {
                "version": VERSION,
                "system": "Windows",
                "architecture": "AMD64",
                "commit": "1234567890abcdef",
                "builtAt": "2026-12-25T00:00:00+00:00",
                "dirty": False,
                "channel": "dev",
                "apiKey": "must-not-leak",
                "secretField": "hidden",
                "node": {
                    "version": "24.19.0",
                    "name": "node-win-x64",
                    "sha256": "abc123",
                    "url": "https://nodejs.org/dist/v24.19.0/node.zip",
                    "token": "secret-node-token",
                },
            }
            (root / "build").mkdir(parents=True, exist_ok=True)
            (root / "build" / "build-info.json").write_text(json.dumps(dev_meta), encoding="utf-8")

            pkg_meta = {
                "version": VERSION,
                "commit": "fedcba0987654321",
                "builtAt": "2026-12-25T01:00:00+00:00",
                "edition": "python",
                "channel": "release",
                "unexpected": {"nested": "nope"},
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
            self.assertNotIn("apiKey", dev_result["build"])
            self.assertNotIn("secretField", dev_result["build"])
            self.assertEqual(
                dev_result["build"]["node"],
                {
                    "version": "24.19.0",
                    "name": "node-win-x64",
                    "sha256": "abc123",
                    "url": "https://nodejs.org/dist/v24.19.0/node.zip",
                },
            )

            self.assertTrue(pkg_result["packaged"])
            self.assertEqual(pkg_result["build"]["commit"], "fedcba0987654321")
            self.assertEqual(pkg_result["build"]["edition"], "python")
            self.assertNotIn("unexpected", pkg_result["build"])
            self.assertIn("Packaged note", pkg_result["current"]["notes"])
            self.assertTrue(auto_frozen_result["packaged"])
            self.assertEqual(auto_frozen_result["build"]["commit"], "fedcba0987654321")

            # Missing version, non-string version, mismatched version, or malformed JSON -> empty dict.
            for bad_meta in (
                json.dumps({"commit": "abc", "channel": "release"}),
                json.dumps({"version": 915, "commit": "abc"}),
                json.dumps({**pkg_meta, "version": "0.0.1"}),
                "{not-json",
            ):
                (root / "build-info.json").write_text(bad_meta, encoding="utf-8")
                self.assertEqual(read_version_and_changelog(root, packaged=True)["build"], {})

            for kwargs in (
                {"version": 123},
                {"limit": True},
                {"include_notes": 1},
                {"max_chars": "500"},
            ):
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                    read_version_and_changelog(root, **kwargs)

        with tempfile.TemporaryDirectory() as empty_temp:
            empty_result = read_version_and_changelog(Path(empty_temp), packaged=True)
            self.assertEqual(empty_result["availableVersions"], [])
            self.assertEqual(empty_result["releases"], [])
            self.assertEqual(empty_result["build"], {})
            self.assertFalse(empty_result["current"]["found"])

    def test_containment_blocks_resolved_escapes_and_allows_macos_bundle_roots(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            frameworks = base / "Umeko.app" / "Contents" / "Frameworks"
            resources = base / "Umeko.app" / "Contents" / "Resources"
            frameworks.mkdir(parents=True)
            resources.mkdir(parents=True)
            self.assertEqual(_allowed_roots(frameworks), [frameworks.resolve(), resources.resolve()])

            root = base / "app-root"
            _write_release(root, f"v{VERSION}.md", f"# Umeko {VERSION}\n\n- Legitimate note\n")
            _write_release(root, "v9.9.8.md", "# Escaped\n\n- Simulated symlink escape\n")
            (root / "build-info.json").write_text(json.dumps({"version": VERSION, "commit": "real1234"}), encoding="utf-8")
            outside_note = base / "outside-secret.md"
            outside_note.write_text("# Secret\n\n- Must not escape\n", encoding="utf-8")
            outside_build = base / "outside-build.json"
            outside_build.write_text(json.dumps({"version": VERSION, "commit": "escaped"}), encoding="utf-8")

            real_resolve = Path.resolve

            def fake_resolve(path_obj, strict=False):
                if path_obj.name == "v9.9.8.md":
                    return outside_note.resolve()
                if path_obj.name == "build-info.json" and path_obj.parent == root:
                    return outside_build.resolve()
                return real_resolve(path_obj, strict=strict)

            with patch.object(Path, "resolve", fake_resolve):
                mocked_result = read_version_and_changelog(root, packaged=True)
            self.assertEqual(mocked_result["availableVersions"], [VERSION])
            self.assertEqual(mocked_result["build"], {})

    def test_os_symlink_escape_is_blocked_and_macos_bundle_symlink_is_allowed(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            frameworks = base / "Umeko.app" / "Contents" / "Frameworks"
            resources = base / "Umeko.app" / "Contents" / "Resources"
            frameworks.mkdir(parents=True)
            resources.mkdir(parents=True)

            root = base / "app-root"
            _write_release(root, f"v{VERSION}.md", f"# Umeko {VERSION}\n\n- Legitimate note\n")
            outside_note = base / "outside-secret.md"
            outside_note.write_text("# Secret\n\n- Must not escape\n", encoding="utf-8")
            outside_build = base / "outside-build.json"
            outside_build.write_text(json.dumps({"version": VERSION, "commit": "escaped"}), encoding="utf-8")

            escape_note = root / "docs" / "releases" / "v9.9.9.md"
            escape_build = root / "build-info.json"
            try:
                escape_note.symlink_to(outside_note)
                escape_build.symlink_to(outside_build)
            except OSError:
                self.skipTest("Symlink creation unavailable")

            result = read_version_and_changelog(root, packaged=True)
            self.assertEqual(result["availableVersions"], [VERSION])
            self.assertNotIn("9.9.9", result["availableVersions"])
            self.assertEqual(result["build"], {})

            # Verify macOS Frameworks -> Resources symlink stays allowed.
            _write_release(resources, f"v{VERSION}.md", f"# Umeko {VERSION}\n\n- macOS bundle note\n")
            (resources / "build-info.json").write_text(
                json.dumps({"version": VERSION, "commit": "mac12345"}),
                encoding="utf-8",
            )
            (frameworks / "docs" / "releases").mkdir(parents=True)
            (frameworks / "docs" / "releases" / f"v{VERSION}.md").symlink_to(
                resources / "docs" / "releases" / f"v{VERSION}.md"
            )
            (frameworks / "build-info.json").symlink_to(resources / "build-info.json")
            mac_result = read_version_and_changelog(frameworks, packaged=True)
            self.assertEqual(mac_result["availableVersions"], [VERSION])
            self.assertIn("macOS bundle note", mac_result["current"]["notes"])
            self.assertEqual(mac_result["build"]["commit"], "mac12345")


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
            desktopPlugins=SimpleNamespace(
                global_agents=SimpleNamespace(im_channel=ImWidgetChannel(None)),
                pet=SimpleNamespace(assistant=SimpleNamespace(allows_timer=lambda *_: False)),
            ),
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

    def test_restricted_callers_cannot_invoke_system_changelog_directly_or_via_batch(self):
        direct_req = {"operation": "system.changelog", "arguments": {}}
        batch_req = {"operation": "batch", "arguments": {"operations": [direct_req]}}

        global_caller = SimpleNamespace(id="ga-1", global_agent="assistant", im_channel="")
        for req in (direct_req, batch_req):
            with self.subTest(caller="global_agent", operation=req["operation"]):
                result = self.control.execute(req, caller=global_caller)
                self.assertFalse(result["ok"], result)
                self.assertIn("super_agent", result["error"])

        im_caller = SimpleNamespace(id="im-1", global_agent="", im_channel="external")
        for req in (direct_req, batch_req):
            with self.subTest(caller="external_im", operation=req["operation"]):
                result = self.control.execute(req, caller=im_caller)
                self.assertFalse(result["ok"], result)
                self.assertIn("外部 IM", result["error"])


class ChangelogPackagingTests(unittest.TestCase):
    def test_all_platform_packaging_specs_and_ci_rules_include_docs_releases(self):
        win_spec = (ROOT / "scripts" / "umeko-windows.spec").read_text(encoding="utf-8")
        self.assertIn("('docs/releases', 'docs/releases')", win_spec)

        unix_build = (ROOT / "build.sh").read_text(encoding="utf-8")
        self.assertIn("--add-data 'docs/releases:docs/releases'", unix_build)

        ci_smoke = (ROOT / "scripts" / "ci-smoke.py").read_text(encoding="utf-8")
        self.assertIn("docs/releases", ci_smoke)
        self.assertIn("f'v{VERSION}.md'", ci_smoke)
        self.assertIn("if not release_notes:", ci_smoke)

        workflow = (ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
        self.assertEqual(workflow.count("'!docs/releases/**'"), 2)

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
                self.assertIn("共享", content, name)


if __name__ == "__main__":
    unittest.main()
