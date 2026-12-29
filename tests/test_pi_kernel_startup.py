"""Prepared bridge startup with a real blank worker and an external TS extension."""
import json
import os
import shutil
import unittest
from pathlib import Path

from PySide6.QtCore import QProcess

import test_pi_standby as standby
from app.pi_management import prepare_factory
from app.pi_runtime import project_runtime, subagent_compat, verify_runtime
from app.pi_sessions import SessionState


class KernelStartupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        standby.StandbyTests.setUpClass()

    def setUp(self):
        self.worker = standby.StandbyTests()
        self.addCleanup(self.worker.doCleanups)
        self.worker.setUp()

    def test_retiring_unbound_draft_preserves_deadline_and_worker(self):
        worker = self.worker
        blank = worker.warm()
        self.assertTrue(blank.process.waitForStarted(5000))
        deadline = worker.pool._standby_timer.timerId()
        worker.pool.retire(worker.draft)
        current = SessionState(workspace=str(worker.root))
        worker.pool.touch(current, current=True)
        self.assertEqual(worker.pool._standby_timer.timerId(), deadline)
        worker.start(current)
        self.assertIs(current.process, blank.process)
        self.assertTrue(worker.ready(current)["standbyReused"])
        worker.pool.close()
        self.assertEqual(blank.process.state(), QProcess.NotRunning)
        self.assertFalse(blank.output.path.exists())

    def test_source_bridge_loads_subagents_without_bundle(self):
        worker = self.worker
        # Apply the required provider policy without the build toolchain.
        source = Path(__file__).resolve().parents[1] / "runtime"
        release = worker.root / "release"
        project_runtime(source, release)
        verify_runtime(release, source / "bridge.mjs")
        bridge = release / "bridge.mjs"
        self.assertFalse(bridge.with_name("subagents-bundled.mjs").exists())
        worker.start(worker.draft, bridge=bridge)
        worker.ready(worker.draft)
        self.assertTrue((worker.root / "agent/cache/umeko-subagents").is_dir())

    def test_factory_upgrade_invalidates_previously_verified_bundle(self):
        worker = self.worker
        root = Path(__file__).resolve().parents[1]
        restored = prepare_factory(root, worker.root, {"agentDir": str(worker.root / "agent")}, worker.root)
        release = Path(restored["release"])
        bundle = release / "subagents-bundled.mjs"
        self.assertTrue(bundle.is_file())
        upgraded = worker.root / "upgrade"
        shutil.copytree(root / "runtime", upgraded, ignore=shutil.ignore_patterns("node_modules", "releases"))
        bridge = upgraded / "bridge.mjs"
        version = subagent_compat(bridge)
        bridge.write_text(bridge.read_text(encoding="utf-8").replace(
            f'SUBAGENT_BUNDLE_COMPAT = "{version}"', 'SUBAGENT_BUNDLE_COMPAT = "next"'), encoding="utf-8")
        verify_runtime(release, bridge, skip_if_verified=True)
        self.assertFalse(bundle.exists())
        worker.start(worker.draft, bridge=release / "bridge.mjs")
        worker.ready(worker.draft)
        self.assertTrue((worker.root / "agent/cache/umeko-subagents").is_dir())

    @unittest.skipUnless(os.name == "nt", "Windows sharing violation")
    def test_locked_stale_bundle_allows_bridge_and_typescript_upgrade(self):
        worker = self.worker
        source = Path(__file__).resolve().parents[1] / "runtime"
        release = worker.root / "release"
        shutil.copytree(worker.bridge.parent, release)
        script = Path("node_modules/@gotgenes/pi-subagents/src/lifecycle/subagent.ts")
        shutil.copyfile(source / script, release / script)
        bridge = release / "bridge.mjs"
        bridge.write_text("// outdated", encoding="utf-8")
        bundle = release / "subagents-bundled.mjs"
        bundle.write_text('export const subagentCompat = "obsolete";\n', encoding="utf-8")
        with bundle.open("rb"):
            verify_runtime(release, source / "bridge.mjs", skip_if_verified=True)
            self.assertTrue(bundle.exists())
            self.assertEqual(bridge.read_bytes(), (source / "bridge.mjs").read_bytes())
            self.assertIn("umeko:desktop-subagent-admission", (release / script).read_text(encoding="utf-8"))
        worker.start(worker.draft, bridge=bridge)
        worker.ready(worker.draft)
        self.assertTrue((worker.root / "agent/cache/umeko-subagents").is_dir())

    def test_bridge_rejects_mismatched_bundle_before_module_execution(self):
        worker = self.worker
        release = worker.root / "release"
        shutil.copytree(worker.bridge.parent, release)
        marker = worker.root / "stale-executed"
        (release / "subagents-bundled.mjs").write_text(
            'import { writeFileSync } from "node:fs";\n'
            f'writeFileSync({json.dumps(str(marker))}, "executed");\n'
            'export const subagentCompat = "obsolete";\n', encoding="utf-8")
        worker.start(worker.draft, bridge=release / "bridge.mjs")
        worker.ready(worker.draft)
        self.assertFalse(marker.exists())
        self.assertTrue((worker.root / "agent/cache/umeko-subagents").is_dir())

    def test_prepared_subagents_and_typescript_extension_on_first_activation(self):
        worker = self.worker
        release = worker.bridge.parent
        self.assertTrue((release / "subagents-bundled.mjs").is_file())
        schema = release / "node_modules/@earendil-works/pi-schema/dist"
        self.assertTrue((schema / "index.d.ts").is_file())
        self.assertFalse((schema / "index.js.map").exists())
        marker = worker.root / "loaded.json"
        extension = worker.root / "fixture.ts"
        extension.write_text("""
            import { writeFileSync } from "node:fs";
            import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
            export default function register(pi: ExtensionAPI) {
              pi.registerCommand("fixture", {handler: async () => {}});
              pi.on("session_start", () => {
                const tools: string[] = pi.getAllTools().map(tool => tool.name);
                writeFileSync(%s, JSON.stringify([process.env.NODE_COMPILE_CACHE, tools]));
              });
            }
        """ % json.dumps(str(marker)), encoding="utf-8")
        blank = worker.warm()
        self.assertTrue(blank.process.waitForStarted(5000))
        js_marker = worker.root / "loaded-mjs"
        module = worker.root / "fixture.mjs"
        module.write_text(
            'import { writeFileSync } from "node:fs";\n'
            'export default function register(pi) { pi.on("session_start", () => '
            f'writeFileSync({json.dumps(str(js_marker))}, "loaded")); }}', encoding="utf-8")
        worker.start(worker.draft, agent={"extensionPaths": [str(extension), str(module)]})
        self.assertTrue(worker.ready(worker.draft)["standbyReused"])
        cache, tools = json.loads(marker.read_text(encoding="utf-8"))
        self.assertEqual(js_marker.read_text(), "loaded")
        self.assertIsNone(cache)
        self.assertIn("subagent", tools)
        self.assertFalse((worker.root / "agent/cache/umeko-subagents").exists())
