"""Host boundaries for visible, interactive workflow conversations."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from app.workflow_chats import WorkflowChats, prepare_directory
from app.widget_host import OPERATIONS


class WorkflowChatsTests(unittest.TestCase):
    def test_localized_folder_and_write_fallback(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            (base / "busy").write_text("file", encoding="utf-8")
            roots = [base / "busy", base / "projects"]
            for name in ("员工助手", "Employee Assistant"):
                folder = Path(prepare_directory(roots, name))
                self.assertEqual(folder, base / "projects" / name)
                self.assertTrue(folder.is_dir())
                self.assertEqual(list(folder.iterdir()), [])
                self.assertEqual(prepare_directory(roots, name), str(folder))
            with self.assertRaises(ValueError):
                prepare_directory([base/"busy"], "Projects")
            for name in ("../project", "/tmp", "A/B", "C:\\Users", ".", "..", " "):
                with self.assertRaises(ValueError):
                    prepare_directory(roots, name)

    def test_scoped_host_operations(self):
        for name in ("workflows.open","workflows.start","workflows.status"):
            self.assertEqual(OPERATIONS[name][0], "workflows.run")
        service = SimpleNamespace(jobs={("alpha", "a"*32): {"key":"job"}})
        with self.assertRaises(ValueError):
            WorkflowChats.request(service, {"widget":"beta", "page":False, "operation":"workflows.status",
                                            "arguments":{"run":"a"*32}})
        with self.assertRaises(ValueError):
            WorkflowChats.request(service, {"widget":"alpha", "page":False, "operation":"workflows.open",
                                            "arguments":{"key":"job"}})
        with self.assertRaises(ValueError):
            WorkflowChats.request(service, {"widget":"alpha", "page":False, "operation":"workflows.start",
                                            "arguments":{"run":"b"*32,"workspace":"any"}})

    def test_history_lookup_is_per_widget_and_workflow(self):
        binding = ["alpha", "first"]
        owner = {"widgetWorkflow":binding}
        b = SimpleNamespace(_sessions=[{"id":"1"}], store=SimpleNamespace(data={"sessionMeta":{"1":owner}}),
                            _session_files=SimpleNamespace(pending=set(),deleted=set()))
        service = SimpleNamespace(b=b)
        self.assertEqual(WorkflowChats._lookup(service,binding), {"id":"1"})
        self.assertIsNone(WorkflowChats._lookup(service, ["other","first"]))
        self.assertIsNone(WorkflowChats._lookup(service, ["alpha","another"]))
        owner["archived"] = True
        self.assertIsNone(WorkflowChats._lookup(service, binding))
        del owner["archived"]
        b._session_files.deleted.add("1")
        self.assertIsNone(WorkflowChats._lookup(service,binding))
