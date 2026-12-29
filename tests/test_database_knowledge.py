"""Zero-cost checks for the Phase 2 knowledge host boundary."""
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from app.database_knowledge import KnowledgeOperations
from app.database_widget import _library
from tests import test_database
from app.database import DatabaseManager


class KnowledgeColdReadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        home = Path(self.temp.name)
        self.obj = KnowledgeOperations()
        self.obj.daemon = NS(home=home, live=Mock(return_value=False))
        self.obj._init_knowledge()
        self.obj._scope_key = lambda scope, key, create=False: key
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
        self.assertEqual(self.obj.documentsFor("global", "global"), [])
        self.assertEqual(self.obj.rulesFor("global", "global")[0]["content"], "text")
        self.assertEqual(self.obj.descriptionsFor("global", "global", "s1")[0]["column_name"], "")

    def test_list_defers_notes_and_caches_only_the_last_source(self):
        self._db()
        queries = []
        connect = sqlite3.connect

        def traced(database, **kwargs):
            self.assertTrue(database.endswith("?mode=ro"))
            db = connect(database, **kwargs)
            db.set_trace_callback(queries.append)
            return db

        with patch("app.database_knowledge.sqlite3.connect", traced):
            self.obj.documentsFor("global", "global")
            self.obj.rulesFor("global", "global")
            self.assertFalse(any("description" in q for q in queries))
            self.obj.descriptionsFor("global", "global", "s1").clear()
            self.assertEqual(self.obj.descriptionsFor("global", "global", "s1")[0]["id"], "d")
            self.assertEqual(self.obj.descriptionsFor("global", "global", "s2"), [])
            self.assertEqual(self.obj.descriptionsFor("global", "global", "s2"), [])
            self.obj.descriptionsFor("global", "global", "s1")
        reads = [q for q in queries if "description" in q]
        self.assertEqual(len(reads), 3)
        for query, source in zip(reads, ("s1", "s2", "s1")):
            self.assertIn(f"logical_source_id='{source}'", query)
        self.obj.knowledgeChanged.emit.assert_not_called()

    def test_quoted_names_owner_isolation_and_full_widget_lookup(self):
        self._db()
        source = "源' OR 1=1 --"
        table = """报价."明细" [一] O'Brien %_; -- 🧾"""
        with closing(sqlite3.connect(self.home / "knowledge.sqlite3")) as db:
            db.executemany("""INSERT INTO knowledge_items VALUES
                (?,'description',?,?,?,?,?,'标题','含税金额',0,NULL,2)""", [
                ("b", "global", "global", source, table, "单价[元]"),
                ("a", "global", "global", source, "select", None),
                ("c", "global", "global", None, table, "未绑定"),
                ("other", "project", "global", source, table, "单价[元]"),
                ("hidden", "project", "elsewhere", source, table, "单价[元]"),
            ])
            db.commit()
        rows = self.obj.descriptionsFor("global", "global", source)
        self.assertEqual([(r["table_name"], r["column_name"]) for r in rows],
                         [("select", ""), (table, "单价[元]")])
        self.assertIs(rows[0]["enabled"], False)
        project = self.obj.descriptionsFor("project", "global", source)
        self.assertEqual([r["id"] for r in project], ["other"])
        self.assertEqual(self.obj.descriptionsFor("session", "", source), [])
        self.obj.sourcesFor = Mock(return_value=[])
        self.obj.supportsDocuments = self.obj.supportsKnowledge = True
        self.obj._pending = set()
        args = {"kind": "description"}
        page = _library(self.obj, {"global": "global"}, args)
        self.assertEqual([r["id"] for r in page["items"]], ["a", "b", "c", "d"])
        item = _library(self.obj, {"global": "global"}, dict(args, id="b"))["items"][0]
        self.assertEqual((item["table_name"], item["content"]), (table, "含税金额"))
        self.assertEqual(self.obj.descriptionsFor("global", "global", source), rows)

    def test_edit_delete_refresh_and_restart_do_not_reuse_stale_notes(self):
        self._db()
        pair = ("global", "global")
        path = self.home / "knowledge.sqlite3"
        table = "客户'的 \"订单\""
        with closing(sqlite3.connect(path)) as db:
            db.execute("""INSERT INTO knowledge_items VALUES
                ('e','description','global','global','s2',?,'金额','标题','旧值',1,NULL,2)""", (table,))
            db.commit()
        self.assertEqual(self.obj.descriptionsFor(*pair, "s2")[0]["content"], "旧值")
        self.obj._start_end = Mock()

        def write(scope, key, method, route, body, *args, **kwargs):
            with closing(sqlite3.connect(path)) as db:
                if method == "PUT":
                    self.assertEqual(route, "/admin/scopes/global/descriptions")
                    db.execute("""UPDATE knowledge_items SET content=:content
                        WHERE logical_source_id=:logical_source_id AND table_name=:table_name
                        AND column_name=:column_name""", body["items"][0])
                else:
                    self.assertEqual((method, route), ("DELETE", "/admin/scopes/global/descriptions/e"))
                    db.execute("DELETE FROM knowledge_items WHERE id='e'")
                db.commit()
            self.obj._knowledge_done(scope, key, {}, None)

        self.obj._start_admin_async = write
        self.obj.putDescription(*pair, dict(logical_source_id="s2", table_name="main." + table,
                                            column_name="金额", content="新值"))
        self.assertEqual(self.obj.descriptionsFor(*pair, "s2")[0]["content"], "新值")
        self.obj.deleteDescription(*pair, "e")
        self.assertEqual(self.obj.descriptionsFor(*pair, "s2"), [])
        self.assertEqual([r["id"] for r in self.obj.descriptionsFor(*pair, "")], ["d"])
        self.obj.close_previews()
        with closing(sqlite3.connect(path)) as db:
            db.execute("DELETE FROM knowledge_items WHERE id='d'")
            db.commit()
        self.assertEqual(self.obj.descriptionsFor(*pair, ""), [])

    def test_same_source_follows_external_edits_and_file_replacement(self):
        self._db()
        path = self.home / "knowledge.sqlite3"
        args = ("global", "global", "s1")
        self.obj.descriptionsFor(*args)
        with closing(sqlite3.connect(path)) as writer:
            writer.execute("UPDATE knowledge_items SET content='edit' WHERE id='d'")
            writer.commit()
        self.assertEqual(self.obj.descriptionsFor(*args)[0]["content"], "edit")
        saved = path.rename(self.home / "saved.sqlite3")
        self.assertEqual(self.obj.descriptionsFor(*args), [])
        self._db()
        self.assertEqual(self.obj.descriptionsFor(*args)[0]["content"], "desc")
        saved.replace(path)
        self.assertEqual(self.obj.descriptionsFor(*args)[0]["content"], "edit")
        path.unlink()

    def test_full_selection_follows_external_wal_commits_and_checkpoint(self):
        self._db()
        path = self.home / "knowledge.sqlite3"
        args = ("global", "global", "")
        with closing(sqlite3.connect(path)) as writer:
            self.assertEqual(writer.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
            writer.execute("PRAGMA wal_autocheckpoint=0")
            writer.execute("UPDATE knowledge_items SET content='first' WHERE id='d'")
            writer.commit()
            self.assertEqual(self.obj.descriptionsFor(*args)[0]["content"], "first")
            writer.execute("DELETE FROM knowledge_items WHERE id='d'")
            writer.commit()
            self.assertEqual(self.obj.descriptionsFor(*args), [])
            self.assertEqual(writer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0], 0)
            writer.execute("INSERT INTO knowledge_items(id, kind, owner_kind, owner_id) "
                           "VALUES ('new', 'description', 'global', 'global')")
            writer.commit()
            self.assertEqual([r["id"] for r in self.obj.descriptionsFor(*args)], ["new"])
        path.unlink()

    def test_first_field_open_during_daemon_start_keeps_offline_notes(self):
        self._db()
        pair = ("global", "global")
        self.obj.documentsFor(*pair)
        self.obj.daemon.live.return_value = True
        self.obj.supportsKnowledge = True
        self.obj._submit = Mock()
        self.assertEqual([r["id"] for r in self.obj.descriptionsFor(*pair, "s1")], ["d"])
        self.obj._submit.assert_called_once()
        _, done = self.obj._submit.call_args.args
        done(dict(documents=[], rules=[], descriptions=[]), None)
        self.assertEqual(self.obj.descriptionsFor(*pair, "s1"), [])

    def test_failed_late_read_never_returns_partial_results_or_caches_failure(self):
        self._db()
        pair = ("global", "global")
        self.assertEqual(len(self.obj.descriptionsFor(*pair, "s1")), 1)
        path = self.home / "knowledge.sqlite3"
        original = path.rename(self.home / "saved.sqlite3")
        self.assertEqual(self.obj.descriptionsFor(*pair, ""), [])
        self.assertFalse(path.exists())
        path.write_bytes(b"invalid database")
        self.assertEqual(self.obj.descriptionsFor(*pair, ""), [])
        self.obj.close_previews()
        self.assertEqual(self.obj.documentsFor(*pair), [])
        self.assertEqual(self.obj.rulesFor(*pair), [])
        self.assertEqual(self.obj.descriptionsFor(*pair, "s1"), [])
        original.replace(path)
        self.assertEqual(len(self.obj.descriptionsFor(*pair, "")), 1)

    def test_cold_refresh_signals_only_when_selected_notes_change(self):
        self._db()
        pair = ("global", "global")
        self.obj.descriptionsFor(*pair, "s1")
        with closing(sqlite3.connect(self.home / "knowledge.sqlite3")) as db:
            db.execute("INSERT INTO knowledge_items(id, kind, owner_kind, owner_id) "
                       "VALUES ('other', 'description', 'project', 'other')")
            db.commit()
        self.obj._refresh_knowledge(*pair)
        self.obj.knowledgeChanged.emit.assert_not_called()
        with closing(sqlite3.connect(self.home / "knowledge.sqlite3")) as db:
            db.execute("UPDATE knowledge_items SET content='changed' WHERE id='d'")
            db.commit()
        self.obj._refresh_knowledge(*pair)
        self.obj.knowledgeChanged.emit.assert_called_once_with()
        self.assertEqual(self.obj.descriptionsFor(*pair, "s1")[0]["content"], "changed")

    def test_live_refresh_replaces_cold_selection_without_sqlite_access(self):
        self._db()
        pair = ("global", "global")
        self.obj.descriptionsFor(*pair, "s1")
        self.obj.daemon.live.return_value = True
        notes = [dict(id="new", logical_source_id="s1"), dict(id="second", logical_source_id="s2")]
        self.obj.daemon.request = Mock(side_effect=[{}, {"descriptions": notes}])
        self.obj.supportsKnowledge = True
        self.obj._submit = lambda fetch, done: done(fetch(), None)
        with patch("app.database_knowledge.sqlite3.connect", side_effect=AssertionError):
            self.assertEqual(self.obj.descriptionsFor(*pair, "s1"), notes[:1])
            self.assertEqual(self.obj.descriptionsFor(*pair, ""), notes)
        self.obj.daemon.live.return_value = False
        self.assertEqual([r["id"] for r in self.obj.descriptionsFor(*pair, "s1")], ["d"])

    def test_missing_store_is_quiet(self):
        rows = self.obj._cold_knowledge("global", "global")
        self.assertEqual(rows, {"documents": [], "rules": [], "descriptions": []})
        self.assertEqual(self.obj.descriptionsFor("global", "global", "s1"), [])
        self.assertFalse((self.home / "knowledge.sqlite3").exists())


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
