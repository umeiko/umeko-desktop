"""Exercise the desktop controls against the real native hook validator."""
import json
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.umeko_control import UmekoControl
from app.user_hooks import UserHooks

ROOT = Path(__file__).resolve().parents[1]
HOOK = dict(id="format", event="PostToolUse", type="command", command="echo ok", path=r"\.py$")


class HookControlTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.profile = Path(temporary.name)
        self.workspace = self.profile / "project"
        self.workspace.mkdir()
        self.path = self.workspace / ".umeko/hooks.json"
        self.caller = SimpleNamespace(workspace=str(self.workspace), hooks_available=True,
                                      task_attempt=0, prepared_task="", global_agent="")
        self.backend = SimpleNamespace(root=ROOT, store=SimpleNamespace(directory=self.profile),
                                       _refresh_user_hooks=lambda: None, _hooks_workspace=lambda: self.workspace,
                                       _release=ROOT / "runtime")
        self.hooks = self.backend.user_hooks = UserHooks(self.backend)
        self.control = UmekoControl.__new__(UmekoControl)
        self.control.b = self.backend
        self.control.operations = json.loads((ROOT / "runtime/umeko-operations.json").read_text("utf-8"))["operations"]

    def call(self, name, ok=True, **args):
        result = self.control.execute({"operation": name, "arguments": args}, self.caller)
        self.assertEqual(result["ok"], ok, result)
        return result

    def add(self, hook=HOOK, source="workspace"):
        result = self.call("hooks.add", source=source, config=hook)
        self.assertEqual(result["status"], "pending_user_review")
        return next(row for row in self.call("hooks.list")["hooks"] if row["id"] == hook["id"] and row["source"] == source)

    def enable(self, row):
        self.assertEqual(self.hooks.manage("enable", row["source"], row["id"], row["digest"], self.workspace), "")

    def test_dry_run_validates_without_writing_or_running(self):
        self.assertIn("hooks.test", self.call("help", topic="hooks")["document"])
        self.assertTrue(self.call("hooks.test", source="workspace", config=HOOK)["dryRun"])
        for invalid in [{"event":"Unknown"}, {"shell":"cmd"}, {"timeout":0}, {"timeout":601}, {"tool":"["},
                        {"type":"http"}, {"scripts":["../file"]}, {"enabled":True}, {"command":" "}]:
            self.call("hooks.add", False, source="workspace", config={**HOOK, **invalid})
        self.assertFalse(self.path.exists())

    def test_model_never_grants_approval_and_cannot_overwrite_approved_hooks(self):
        row = self.add()
        self.assertFalse(row["enabled"])
        self.assertFalse(self.hooks.sources(self.workspace))
        target = {"source":"workspace", "id":HOOK["id"]}
        self.call("hooks.toggle", False, enabled=True, **target)
        self.call("hooks.add", False, source="workspace", config=HOOK)
        self.call("hooks.add", False, source="workspace", config=HOOK, approved=True)
        self.assertTrue(self.hooks.manage("enable", "workspace", HOOK["id"], "", self.workspace))
        self.enable(row)
        self.call("batch", False, operations=[{"operation":"hooks.toggle", "arguments":{**target, "enabled":False}}])
        self.call("hooks.update", False, config={**HOOK, "command":"echo changed"}, **target)
        self.call("hooks.remove", False, **target)
        self.call("hooks.toggle", enabled=False, **target)
        self.call("hooks.update", config={**HOOK, "command":"echo changed"}, **target)
        self.assertTrue(self.hooks.manage("enable", "workspace", HOOK["id"], row["digest"], self.workspace))
        self.assertFalse(self.call("hooks.list")["hooks"][0]["enabled"])
        self.call("hooks.remove", **target)
        self.assertEqual(json.loads(self.path.read_text("utf-8"))["hooks"], [])

    def test_persistence_and_emergency_disable_even_with_corrupt_configuration(self):
        self.enable(self.add(source="user"))
        self.enable(self.add())
        other = self.profile / "other"
        other.mkdir()
        reopened = UserHooks(self.backend)
        self.assertEqual(len(reopened.sources(self.workspace)), 2)
        self.assertFalse(reopened.sources(other))
        self.path.write_text("{", encoding="utf-8")
        self.call("hooks.add", False, source="workspace", config=HOOK)
        self.assertEqual(self.path.read_text("utf-8"), "{")
        self.assertEqual(reopened.manage("disableAll", "", workspace=self.workspace), "")
        self.assertEqual(UserHooks(self.backend).sources(self.workspace), [])

    def test_scope_and_approval_replay(self):
        self.call("hooks.add", False, source="user", config=HOOK, workspace=str(self.profile))
        self.caller.hooks_available = False
        self.call("hooks.list", False)
        self.caller.hooks_available = True
        self.caller.task_attempt = 1
        self.call("hooks.add", False, source="user", config=HOOK)
        self.caller.task_attempt = 0
        self.enable(self.add())
        self.add({**HOOK, "id":"another"})
        self.assertEqual(list(self.hooks.sources(self.workspace)[0]["approved"]), ["format"])
        self.path.write_text(json.dumps({"version":1,"hooks":[{**HOOK, "command":"echo replaced"}]}))
        self.assertFalse(self.call("hooks.list")["hooks"][0]["enabled"])

    def test_widget_can_only_read_own_redacted_runs(self):
        folder = self.profile / "widget/hooks"
        folder.mkdir(parents=True)
        (folder / "hooks.json").write_text(json.dumps({"version":1,"hooks":[HOOK]}))
        self.backend._desktop_plugins = SimpleNamespace(entries={"demo":{"version":"1"}}, path=lambda _: folder.parent)
        self.add()
        row = next(item for item in self.call("hooks.list")["hooks"] if item["source"] == "widget:demo@1")
        self.enable(row)
        self.hooks.record(self.workspace, [dict(row, status="ok", message="private output")])
        self.assertEqual(self.call("hooks.lastRuns")["hooks"][0]["lastRun"]["message"], "private output")
        self.assertEqual(self.hooks.widget_view("demo", "hooks.lastRuns"), {
            "hooks":[{"event":"PostToolUse","id":"format","enabled":True,"lastRun":{"status":"ok"}}]})
        self.assertEqual(self.hooks.widget_view("other", "hooks.list"), {"hooks":[]})
        self.backend._desktop_plugins.entries["demo"]["version"] = "2"
        self.assertFalse(self.hooks.sources(self.workspace))

    def test_help_schema_examples_and_settings_translations(self):
        docs = ROOT / "runtime/umeko-docs"
        schema = json.loads((docs / "hooks.schema.json").read_text("utf-8"))
        self.assertEqual(schema["properties"]["version"]["const"], 1)
        example = json.loads(next(line for line in (docs / "hooks.md").read_text("utf-8").splitlines()
                                  if line.startswith('{"operation"')))
        self.assertTrue(self.control.execute(example, self.caller)["ok"])
        qml = ROOT / "app/qml"
        english = (qml / "english.js").read_text("utf-8")
        page = (qml / "HookSettings.qml").read_text("utf-8")
        for label in re.findall(r'I18n\.t\("([^"]+)"\)', page):
            self.assertIn('"' + label + '"', english, label)
        for icon in re.findall(r'(?:glyph:|SettingsIcon\s*\{\s*name:)\s*"([^"]+)"', page):
            self.assertTrue((ROOT / "app/icons" / (icon + ".svg")).is_file(), icon)
