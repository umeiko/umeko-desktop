"""Selected models survive completion and session changes with an offline runtime."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tests.test_preview_channel import qt_application
from app.controller import Controller
from app.pi_sessions import SessionState
from app.storage import Store


class ModelSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = qt_application()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="umeko-model-selection-")
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        environment = patch.dict(os.environ, {
            "UMEKO_DATA_DIR": str(self.directory / "profile"),
            "PI_CODING_AGENT_DIR": str(self.directory / "agent"),
        })
        environment.start()
        self.addCleanup(environment.stop)
        for target, options in (
            ("app.provider_plugins.BundledProviders.sync", {"return_value": []}),
            ("app.controller.LocalServer", {}),
        ):
            replacement = patch(target, **options)
            replacement.start()
            self.addCleanup(replacement.stop)
        seed = Store()
        seed.data["agent"].update(agentDir=str(self.directory / "agent"))
        seed.data["providers"] = [{
            "id": "selection-fixture", "name": "Selection Fixture", "api": "openai",
            "baseUrl": "https://selection.invalid/v1", "key": "", "models": [
                {"alias": name, "upstream": name, "reasoningLevels": [],
                 "reasoningLevelsAuto": False, "reasoningFormat": "openai",
                 "reasoningFormatAuto": False}
                for name in ("choice-a", "choice-b", "choice-c")
            ],
        }]
        seed.data.update(selectedProvider="selection-fixture", selectedModel="choice-a")
        seed.save()
        self.controller = Controller(ROOT)
        self.addCleanup(self.controller.close)
        # Isolate the startup asset scan scheduled by QTimer from the offline job assertion.
        scan = patch.object(self.controller.localCapabilities, "_start", return_value=False)
        scan.start()
        self.addCleanup(scan.stop)
        self.requests = []
        self.writes = []
        for target, options in (
            ("_command_pi", {"side_effect": self.command}),
            ("_job", {"side_effect": AssertionError("Offline selection uses synchronous events")}),
        ):
            replacement = patch.object(self.controller, target, **options)
            replacement.start()
            self.addCleanup(replacement.stop)
        replacement = patch.object(self.controller._pool, "write",
                                   side_effect=lambda record, payload: self.writes.append((record, payload)))
        replacement.start()
        self.addCleanup(replacement.stop)

    def command(self, action, record=None, **values):
        """Capture the model at the real send path's runtime boundary."""
        record = record or self.controller._view
        self.requests.append((record.key, record.provider, record.model, action, values))
        record.action = action
        record.phase = "running"
        record.prompt_started = time.monotonic()
        record.cancelled = False
        return True

    def start(self):
        self.assertTrue(self.controller.send("Start the controlled turn"))
        record = self.controller._view
        self.assertTrue(record.busy)
        self.assertEqual(self.requests[-1][1:3], ("selection-fixture", "choice-a"))
        return record

    def select(self, name):
        self.controller.selectModel("selection-fixture", name)

    def assert_selected(self, name):
        self.assertEqual(self.controller.config["selectedProvider"], "selection-fixture")
        self.assertEqual(self.controller.config["selectedModel"], name)

    def complete(self, record):
        self.controller._handle_pi_event(record, {"type": "done"})
        self.assertFalse(record.busy)

    def assert_next_send(self, name):
        self.assertTrue(self.controller.send("Send immediately after completion"))
        self.assertEqual(self.requests[-1][1:3], ("selection-fixture", name))

    def test_pin_current_chat_model_is_distinct_from_following(self):
        c = self.controller
        self.assertFalse(c.compactionModel["alias"])
        self.assertTrue(c.setCompactionModel("selection-fixture", "choice-a"))
        self.select("choice-b")
        self.assertEqual(c.compactionModel["alias"], "choice-a")
        self.assertEqual(c.modelSelection["model"], "choice-b")
        self.assertFalse(c.setCompactionModel("other-provider", "choice-a"))
        self.assertEqual(c.compactionModel["alias"], "choice-a")
        self.assertTrue(c.setCompactionModel("", ""))
        self.assertFalse(c.compactionModel["alias"])
        self.assertEqual(c.modelSelection["model"], "choice-b")

    def test_failed_save_keeps_existing_session_pin_and_live_route(self):
        c = self.controller
        record = c._view
        record.id = "test-compaction-model"
        self.assertTrue(c.setCompactionModel("selection-fixture", "choice-c"))
        with patch.object(c.store, "save", side_effect=OSError("full")), patch.object(record, "process", object()):
            self.assertFalse(c.setCompactionModel("", ""))
        self.assertEqual(c.compactionModel["alias"], "choice-c")
        self.assertFalse(self.writes)

    def test_busy_selection_survives_stop_and_completion(self):
        record = self.start()
        self.select("choice-b")
        self.controller.stop()
        self.assertEqual(self.writes[-1], (record, {"type": "abort"}))
        self.assertEqual(self.requests[0][2], "choice-a")
        self.complete(record)
        self.assert_selected("choice-b")
        self.assert_next_send("choice-b")

    def test_selection_at_turn_end_reaches_immediate_next_send(self):
        record = self.start()
        self.select("choice-b")
        self.complete(record)
        self.assert_selected("choice-b")
        self.assert_next_send("choice-b")

    def test_latest_selection_and_return_to_running_model_take_effect(self):
        record = self.start()
        self.select("choice-b")
        self.assert_selected("choice-b")
        self.select("choice-c")
        self.assert_selected("choice-c")
        self.select("choice-a")
        self.complete(record)
        self.assert_selected("choice-a")
        self.assert_next_send("choice-a")

    def session_switch(self, return_before_done):
        first = self.start()
        self.select("choice-b")
        second = SessionState(id="second-fixture", title="Second fixture",
                              provider="selection-fixture", model="choice-c")
        self.controller._pool.touch(second)
        self.controller._activate(second)
        self.assert_selected("choice-c")
        if return_before_done:
            self.controller._activate(first)
            self.assert_selected("choice-b")
            self.controller._activate(second)
        self.complete(first)
        self.assertIs(self.controller._view, second)
        self.assert_selected("choice-c")
        self.controller._activate(first)
        self.assert_selected("choice-b")
        self.assert_next_send("choice-b")

    def test_switch_notifies_selection_only_and_saves_last_choice_once(self):
        """A switch must not re-read the whole configuration or write settings per click."""
        counts = {"changed": 0, "selection": 0, "saves": 0}
        self.controller.changed.connect(lambda: counts.__setitem__("changed", counts["changed"] + 1))
        selection_signal = getattr(self.controller, "modelSelectionChanged", None)
        if selection_signal is not None:
            selection_signal.connect(lambda: counts.__setitem__("selection", counts["selection"] + 1))
        save = self.controller.store.save

        def counted_save():
            counts["saves"] += 1
            save()
        replacement = patch.object(self.controller.store, "save", side_effect=counted_save)
        replacement.start()
        self.addCleanup(replacement.stop)
        self.controller._viewport_save.timeout.disconnect()
        self.controller._viewport_save.timeout.connect(self.controller.store.save)
        for name in ("choice-b", "choice-c", "choice-b"):
            self.select(name)
        self.assertEqual(counts, {"changed": 0, "selection": 3, "saves": 0})
        self.assert_selected("choice-b")
        deadline = time.monotonic() + 5
        while counts["saves"] == 0 and time.monotonic() < deadline:
            self.application.processEvents()
            time.sleep(0.02)
        self.assertEqual(counts["saves"], 1)
        saved = Store()
        self.assertEqual((saved.data["selectedProvider"], saved.data["selectedModel"]), ("selection-fixture", "choice-b"))

    def count_refreshes(self):
        """Count full refreshes, selection notifications and settings writes."""
        counts = {"changed": 0, "selection": 0, "saves": 0}
        self.controller.changed.connect(lambda: counts.__setitem__("changed", counts["changed"] + 1))
        self.controller.modelSelectionChanged.connect(
            lambda: counts.__setitem__("selection", counts["selection"] + 1))
        save = self.controller.store.save

        def counted_save():
            counts["saves"] += 1
            save()
        replacement = patch.object(self.controller.store, "save", side_effect=counted_save)
        replacement.start()
        self.addCleanup(replacement.stop)
        self.controller._viewport_save.timeout.disconnect()
        self.controller._viewport_save.timeout.connect(self.controller.store.save)
        return counts

    def test_switch_during_reply_commits_at_turn_end_without_full_refresh(self):
        """The turn end must not move the stall: no full refresh, no extra synchronous write."""
        # On Windows/macOS the first send also sets up a project. Measure model changes separately.
        self.assertTrue(self.controller.setWorkspace(self.directory.as_uri()))
        counts = self.count_refreshes()
        record = self.start()
        self.complete(record)
        baseline_saves = counts["saves"]
        self.assertEqual(counts["changed"], 0)
        record = self.start()
        self.select("choice-b")
        counts.update(changed=0, selection=0, saves=0)
        self.complete(record)
        self.assertEqual((record.provider, record.model), ("selection-fixture", "choice-b"))
        self.assertEqual(counts["changed"], 0)
        self.assertGreaterEqual(counts["selection"], 1)
        self.assertEqual(counts["saves"], baseline_saves)
        self.assertTrue(self.controller._viewport_save.isActive())
        deadline = time.monotonic() + 5
        while self.controller._viewport_save.isActive() and time.monotonic() < deadline:
            self.application.processEvents()
            time.sleep(0.02)
        saved = Store()
        self.assertEqual((saved.data["selectedProvider"], saved.data["selectedModel"]), ("selection-fixture", "choice-b"))
        self.assert_next_send("choice-b")

    def test_pending_reasoning_effort_commits_at_turn_end_without_full_refresh(self):
        """An effort chosen during a reply (terminal `/effort`) applies at the turn end like a model switch."""
        model = self.controller.store.data["providers"][0]["models"][0]
        model.update(reasoningLevels=["low", "high"], reasoningLevelsAuto=False)
        counts = self.count_refreshes()
        record = self.start()
        # A saved session id makes the turn end record the effort in sessionMeta.
        record.id = "effort-fixture"
        self.complete(record)
        baseline_saves = counts["saves"]
        efforts = []
        self.controller.reasoningChanged.connect(lambda: efforts.append(self.controller.reasoningEffort))
        record = self.start()
        self.assertEqual(record.id, "effort-fixture")
        record.pending_reasoning_effort = "high"
        counts.update(changed=0, selection=0, saves=0)
        self.complete(record)
        self.assertEqual((record.reasoning_effort, record.pending_reasoning_effort), ("high", None))
        self.assertIn("high", efforts)
        self.assertEqual(counts["changed"], 0)
        self.assertEqual(counts["saves"], baseline_saves)
        self.assertEqual(self.controller.store.data["sessionMeta"]["effort-fixture"]["reasoningEffort"], "high")
        self.assertTrue(self.controller._viewport_save.isActive())
        deadline = time.monotonic() + 5
        while self.controller._viewport_save.isActive() and time.monotonic() < deadline:
            self.application.processEvents()
            time.sleep(0.02)
        self.assertFalse(self.controller._viewport_save.isActive())
        saved = Store()
        self.assertEqual(saved.data["sessionMeta"]["effort-fixture"]["reasoningEffort"], "high")

    def test_provider_names_follow_provider_changes(self):
        """The selector's provider name refreshes when a provider is renamed (`changed` notifies it)."""
        self.assertEqual(self.controller.providerNames["selection-fixture"], "Selection Fixture")
        seen = []
        self.controller.changed.connect(lambda: seen.append(self.controller.providerNames.get("selection-fixture")))
        for target in ("_restart_pi",):
            replacement = patch.object(self.controller, target)
            replacement.start()
            self.addCleanup(replacement.stop)
        replacement = patch.object(self.controller._reasoning_discovery, "refresh")
        replacement.start()
        self.addCleanup(replacement.stop)
        rows = json.dumps([{"upstream": name, "alias": name} for name in ("choice-a", "choice-b", "choice-c")])
        self.assertTrue(self.controller.saveProvider("selection-fixture", "Renamed Fixture", "openai",
                                                     "https://selection.invalid/v1", "unit-test-key", rows))
        self.assertEqual(seen[-1:], ["Renamed Fixture"])
        self.assertEqual(self.controller.providerNames["selection-fixture"], "Renamed Fixture")

    def test_quit_right_after_switch_keeps_last_choice(self):
        """Quitting before the 800 ms write still stores the last selection."""
        self.select("choice-b")
        self.select("choice-c")
        self.assertTrue(self.controller._viewport_save.isActive())
        self.controller.close()
        saved = Store()
        self.assertEqual((saved.data["selectedProvider"], saved.data["selectedModel"]), ("selection-fixture", "choice-c"))

    def attached_terminal_host(self):
        from app.terminal_host import TerminalHost
        host = TerminalHost(self.controller)
        self.addCleanup(host.close)
        record = self.controller._view
        record.terminal_clients = 1
        self.addCleanup(setattr, record, "terminal_clients", 0)
        host.flush.stop()
        host.dirty.clear()
        return host, record

    def test_attached_terminal_sees_idle_switch_with_same_effort(self):
        host, record = self.attached_terminal_host()
        effort = record.reasoning_effort
        self.select("choice-b")
        self.assertEqual(record.reasoning_effort, effort)
        self.assertIn(record.key, host.dirty)
        self.assertEqual(host._state(record, include_messages=False)["model"], "choice-b")

    def test_attached_terminal_sees_switch_during_reply(self):
        record = self.start()
        host, attached = self.attached_terminal_host()
        self.assertIs(attached, record)
        self.select("choice-b")
        self.assertIn(record.key, host.dirty)
        self.assertEqual(host._state(record, include_messages=False)["pendingModel"], "choice-b")
        host.dirty.clear()
        self.complete(record)
        self.assertIn(record.key, host.dirty)
        self.assertEqual(host._state(record, include_messages=False)["model"], "choice-b")

    def test_background_done_preserves_both_session_selections(self):
        self.session_switch(return_before_done=False)

    def test_returning_before_done_preserves_selected_model(self):
        self.session_switch(return_before_done=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
