"""Zero-cost checks for the Phase 2 knowledge host boundary."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

from app.database_knowledge import KnowledgeOperations
from tests import test_database
from app.database import DatabaseManager


class KnowledgeColdReadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        home = Path(self.temp.name)
        self.obj = KnowledgeOperations()
        self.obj.daemon = NS(home=home, live=Mock(return_value=False))
        self.obj._knowledge_rows = {}
        self.obj._knowledge_pending = set()
        self.obj._scope_key = lambda scope, key: key
        self.obj.knowledgeChanged = Mock()
        self.obj.changed = Mock()
        self.home = home

    def tearDown(self):
        self.temp.cleanup()

    def _db(self):
        db = sqlite3.connect(self.home / "knowledge.sqlite3")
        db.executescript("""
            CREATE TABLE document_containers(id TEXT PRIMARY KEY, owner_kind TEXT, owner_id TEXT,
                revision INTEGER, state TEXT);
            CREATE TABLE document_records(id TEXT PRIMARY KEY, container_id TEXT, collection_id TEXT,
                logical_source_id TEXT, display_name TEXT, state TEXT, warnings_json TEXT,
                updated_at REAL);
            CREATE TABLE knowledge_items(id TEXT, kind TEXT, owner_kind TEXT, owner_id TEXT,
                logical_source_id TEXT, table_name TEXT, column_name TEXT, title TEXT, content TEXT,
                enabled INTEGER, triggers_json TEXT, updated_at REAL);
        """)
        db.execute("INSERT INTO document_containers VALUES ('c','global','global',1,'active')")
        db.execute("INSERT INTO document_records VALUES ('d-ready','c','col',NULL,'guide.md','ready','[]',2)")
        db.execute("INSERT INTO document_records VALUES ('d-bad','c','col',NULL,'bad.md','failed','[]',1)")
        db.execute("INSERT INTO knowledge_items VALUES ('r','rule','global','global',NULL,NULL,NULL,'title','text',1,'[]',1)")
        db.execute("INSERT INTO knowledge_items VALUES ('d','description','global','global','s1','main.t','', 'main.t','desc',1,NULL,1)")
        db.commit()
        db.close()

    def test_read_only_library_filters_state_and_ephemeral(self):
        self._db()
        (self.home / "ephemeral-docs.json").write_text(json.dumps([["global", "d-ready"]]), encoding="utf8")
        rows = self.obj._cold_knowledge("global", "global")
        self.assertEqual(rows["documents"], [])
        self.assertEqual(rows["rules"][0]["content"], "text")
        self.assertEqual(rows["descriptions"][0]["column_name"], "")

    def test_missing_store_is_quiet(self):
        rows = self.obj._cold_knowledge("global", "global")
        self.assertEqual(rows, {"documents": [], "rules": [], "descriptions": []})


class KnowledgePayloadTests(unittest.TestCase):
    def test_description_normalizes_schema_and_requires_source(self):
        item = KnowledgeOperations._normalized_description({
            "logical_source_id": "s1", "table_name": "main.orders", "column_name": None,
            "content": "订单",
        })
        self.assertEqual(item["table_name"], "orders")
        self.assertEqual(item["column_name"], "")
        with self.assertRaises(ValueError):
            KnowledgeOperations._normalized_description({"table_name": "orders", "column_name": "id"})

    def test_rule_normalizes_empty_source_to_null(self):
        self.assertIsNone(KnowledgeOperations()._normalized_rule({"title": "x", "logical_source_id": ""})["logical_source_id"])


class KnowledgePreviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        case = test_database.DatabaseManagerTests()
        self.addCleanup(case.doCleanups)
        self.b = case.make_backend(self.temp.name)
        self.manager = DatabaseManager(self.b)
        self.manager._engine_paths = Mock(return_value=("rubik.exe", "weights"))
        self.manager._knowledge_preflight = Mock()
        self.manager.daemon.ensure = Mock()
        self.manager.daemon.live = Mock(return_value=True)
        self.manager.daemon.health_info = {"bridge_version": "0.4.0", "capabilities": ["knowledge_preview_v1"]}
        self.manager._disk = {"bridge_version": "0.4.0", "capabilities": ["knowledge_preview_v1"]}
        self.manager._submit = lambda fn, done: done(fn(), None)
        self.addCleanup(self.manager.close)

    def tearDown(self):
        self.temp.cleanup()

    def test_standard_json_needs_model_conversion_uses_no_grant(self):
        self.manager.daemon.request = Mock(return_value={"status": "needs_model_conversion", "can_convert_with_model": True})
        path = Path(self.temp.name) / "rules.json"
        path.write_text("{}", encoding="utf8")
        self.manager.startKnowledgePreview("rules", "global", "global", str(path))
        call = self.manager.daemon.request.call_args
        self.assertEqual(call.kwargs["headers"], {})
        self.assertEqual(self.manager.knowledgePreview["status"], "needs_model_conversion")
        self.assertFalse(self.manager._preview_grants)

    def test_model_missing_does_not_post_unstructured_preview(self):
        self.manager.daemon.request = Mock()
        path = Path(self.temp.name) / "rules.docx"
        path.write_bytes(b"PK")
        self.manager.startKnowledgePreview("rules", "global", "global", str(path))
        self.manager.daemon.request.assert_not_called()
        self.assertEqual(self.manager.knowledgePreview["status"], "failed")

    def test_grant_revoked_after_ready_and_commit_id_is_stable(self):
        self.b._view.model, self.b._view.provider = "model", "provider"
        self.manager.daemon.request = Mock(side_effect=[{"status": "queued", "preview_id": "p1"},
                                                         {"status": "ready", "items": []}])
        path = Path(self.temp.name) / "rules.docx"
        path.write_bytes(b"PK")
        self.manager.startKnowledgePreview("rules", "global", "global", str(path), None, True)
        self.assertEqual(len(self.manager._preview_tokens), 1)
        token = next(iter(self.manager._preview_tokens))
        self.manager._poll_preview(token)
        self.assertFalse(self.manager._preview_grants)
        self.assertTrue(self.manager.knowledgePreview["commit_id"])
        self.assertEqual(self.manager.knowledgePreview["status"], "ready")

    def test_cancel_before_post_callback_invalidates_token_and_grant(self):
        self.b._view.model, self.b._view.provider = "model", "provider"
        callbacks = []
        self.manager._submit = lambda fn, done: callbacks.append((fn, done))
        path = Path(self.temp.name) / "rules.docx"
        path.write_bytes(b"PK")
        self.manager.startKnowledgePreview("rules", "global", "global", str(path), None, True)
        self.assertEqual(len(self.manager._preview_tokens), 1)
        self.manager.cancelKnowledgePreview("global", "global", "")
        self.assertFalse(self.manager._preview_tokens)
        self.assertFalse(self.manager._preview_grants)
        self.assertEqual(self.manager.knowledgePreview["status"], "cancelled")
        # A late POST completion is ignored after cancellation.
        self.assertEqual(len(callbacks), 1)
        callbacks[0][1]({"status": "ready"}, None)
        self.assertEqual(self.manager.knowledgePreview["status"], "cancelled")

    def test_safe_mode_blocks_preflight_and_admin_before_wake(self):
        self.b.store.data["agent"]["safeMode"] = True
        with self.assertRaisesRegex(ValueError, "安全模式"):
            KnowledgeOperations._knowledge_preflight(self.manager, "document-check", "book.docx")
        with self.assertRaisesRegex(ValueError, "安全模式"):
            self.manager._admin_work("global", "global", "POST", "/admin/scopes/global/rules", {})
        self.manager.daemon.ensure.assert_not_called()

    def test_fresh_session_admin_request_registers_temporary_scope(self):
        self.manager._disk = {"bridge_version": "0.4.0", "capabilities": ["knowledge_v1"]}
        self.manager.daemon.health_info = {"bridge_version": "0.4.0", "capabilities": ["knowledge_v1"]}
        self.manager.daemon.request = Mock(return_value={"ok": True})
        self.manager.daemon.register = Mock()
        self.manager.daemon.revoke = Mock()
        workdir = Path(self.temp.name) / "workspace"
        self.manager._admin_work("session", "a" * 16, "POST", "/admin/sessions/" + "a" * 16 + "/rules", {},
                                 workdir=workdir, workspace="b" * 16)
        grant = self.manager.daemon.register.call_args.args[1]
        self.assertEqual(grant[3], [{"id": "global", "kind": "global"}, {"id": "b" * 16, "kind": "project"}])
        self.manager.daemon.revoke.assert_called_once_with("a" * 16, grant[0])

    def test_live_business_error_does_not_set_start_error(self):
        self.manager._start_end = Mock()
        self.manager._knowledge_done("global", "global", None, RuntimeError("bad document"))
        self.manager._start_end.assert_called_once_with(None)
        self.manager._start_end.reset_mock()
        self.manager._preview_tokens["t"] = {"grant": None, "kind": "rules"}
        self.manager._preview_finish("t", error=RuntimeError("preview failed"))
        self.manager._start_end.assert_called_once_with(None)

    def test_preview_model_resolution_happens_before_grant(self):
        self.b._view.model, self.b._view.provider = "model", "provider"
        self.b.gateway.resolve.side_effect = KeyError("model")
        headers, grant = self.manager._preview_headers("global", "global")
        self.assertEqual(headers, {})
        self.assertIsNone(grant)
        self.assertFalse(self.manager._preview_grants)

    def test_commit_state_closes_only_after_success_and_keeps_open_on_error(self):
        self.manager._knowledge_previews["p1"] = {"kind": "rules"}
        callbacks = {}
        def submit(scope, key, method, path, body, timeout=30, headers=None, after=None, error_after=None):
            callbacks.update(after=after, error_after=error_after)
        self.manager._start_admin_async = submit
        self.manager.commitKnowledgePreview("global", "global", "p1", [{"title": "t"}], "commit-1")
        callbacks["after"]({})
        self.assertEqual(self.manager.knowledgePreview["status"], "committed")
        self.assertFalse(self.manager.knowledgePreview["visible"])
        self.manager._knowledge_preview = {"visible": True, "status": "ready"}
        self.manager.commitKnowledgePreview("global", "global", "p1", [{"title": "t"}], "commit-2")
        callbacks["error_after"](RuntimeError("conflict"))
        self.assertEqual(self.manager.knowledgePreview["status"], "error")
        self.assertTrue(self.manager.knowledgePreview["visible"])
        self.assertFalse(self.manager.knowledgePreview["submitting"])


if __name__ == "__main__":
    unittest.main()
