"""Controller-level composer send and pending-identity regressions."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.chat_state import ScopeKey
from app.controller import Controller


ROOT = Path(__file__).resolve().parents[1]


class DraftRuntimeControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtCore import QCoreApplication
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def _controller(self, directory):
        return Controller(ROOT)

    def _workspace(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"UMEKO_DATA_DIR": directory}))
        self.enterContext(patch("app.provider_plugins.BundledProviders.sync", return_value=[]))
        self.directory = directory

        c = self._controller(self.directory)
        self.addCleanup(lambda: None if c._closing else c.close())
        self.assertTrue(c.openWorkspaceConversation(self.directory, "builtin", False))
        return c

    def test_locked_draft_is_not_an_empty_editor(self):
        c = self._workspace()
        record = c._view
        record.id = "locked"
        scope = ScopeKey.session(record)
        cache = c._draft_cache
        self.assertTrue(cache.update(scope, text="original", immediate=True))
        cache.repository.flush()
        cache.repository._drop_draft(scope.encode())
        record.draft_loaded = False
        failures = []
        cache.failed.connect(failures.append)
        with sqlite3.connect(cache.repository.path) as db:
            db.execute("BEGIN EXCLUSIVE")
            c._load_draft(record)
            loaded = record.draft_loaded
        db.close()
        c.setDraft("new")
        cache.flush()
        cache.repository.flush()
        self.assertEqual(cache.repository.get_draft(scope)["text"], "original")
        self.assertFalse(loaded)
        self.assertIn("read", failures)
        c._load_draft(record)
        self.assertTrue(record.draft_loaded)
        self.assertEqual(record.draft, "original")

    def test_archive_purges_only_owned_drafts(self):
        c = self._workspace()
        c._sessions.append(dict(id="archived", workspace=self.directory))
        cache = c._draft_cache
        for owner in ("archived", "other"):
            for kind, child in (("session", ""), ("side", ""), ("subagent", "agent")):
                self.assertTrue(cache.update(ScopeKey(kind, owner, child), text="draft", immediate=True))
        cache.repository.flush()
        c.archiveSession("archived", True)
        c.close()
        with sqlite3.connect(cache.repository.path) as db:
            counts = dict(db.execute("SELECT json_extract(scope_key, '$[1]'), count(*) "
                                     "FROM drafts GROUP BY 1"))
        db.close()
        self.assertEqual(counts.get("archived", 0), 0)
        self.assertEqual(counts["other"], 3)

    def _archive_fixture(self):
        c = self._workspace()
        record = c._view
        record.id = "owner"
        record.draft_scope = ScopeKey.session(record)
        c._sessions.append(dict(id=record.id, workspace=self.directory, title="Test", pinned=False, archived=False))
        item = self._file("中文 测试")
        side = c.sideChat._state(record)
        side.items.append({"id": "history", "state": "done", "question": "keep"})
        c.sideChat.setDraftSnapshot(dict(text="side draft", attachments=[item]))
        record.draft, record.attachments = "main", [item]
        c._draft_cache.update(record.draft_scope, text="main", attachments=[item])
        key = (record.key, "child")
        c.subagents._drafts[key] = "child"
        c.subagents._attachments[key] = [item]
        c._draft_cache.update(c._draft_scope(record, "subagent", "child"), text="child", attachments=[item])
        c._draft_cache.flush(wait=True)
        return c, record, side, key

    def test_side_attachment_refused_under_exclusive_lock(self):
        c = self._workspace()
        side, cache = c.sideChat, c._draft_cache
        side.open()
        side.setDraft("保留")
        cache.flush(wait=True)
        scope = side._scope(c._view)
        path = Path(self.directory) / "note.txt"
        path.write_text("note", encoding="utf-8")
        urls = json.dumps([path.as_uri()])
        db = sqlite3.connect(cache.repository.path)
        self.addCleanup(db.close)

        def saved():
            row = db.execute("SELECT payload_json FROM drafts WHERE scope_key=?",
                             (scope.encode(),)).fetchone()
            return json.loads(row[0])

        with db:
            db.execute("BEGIN EXCLUSIVE")
            self.assertFalse(side.addAttachments(urls))
            self.assertTrue(side.state["loadFailed"])
            self.assertEqual(side.state["attachments"], [])
            self.assertEqual(side.state["draft"], "保留")
        self.assertEqual(saved()["attachments"], [])
        side.closeView()
        side.open()
        self.assertFalse(side.state["loadFailed"])
        self.assertEqual(side.state["attachments"], [])
        self.assertTrue(side.addAttachments(urls))
        cache.flush(wait=True)
        payload = saved()
        self.assertEqual(payload["text"], "保留")
        self.assertEqual([item["path"] for item in payload["attachments"]], [str(path)])
        side.closeView()
        side.states.pop(c._view.key)
        side.open()
        self.assertFalse(side.state["loadFailed"])
        self.assertEqual([item["path"] for item in side.state["attachments"]], [str(path)])

    def test_side_rejected_snapshot_keeps_last_accepted_text(self):
        c = self._workspace()
        side = c.sideChat
        side.setDraft("保留")
        c._draft_cache.flush(wait=True)
        with patch.object(c._draft_cache, "update", return_value=0):
            side.setDraftSnapshot({"text": "新输入", "attachments": [self._file(1)]})
        self.assertTrue(side.state["loadFailed"])
        self.assertEqual((side.state["draft"], side.state["attachments"]), ("保留", []))
        side.open()
        self.assertFalse(side.state["loadFailed"])
        self.assertEqual(side.state["draft"], "保留")

    def test_archive_reopen_side(self):
        c, record, side, key = self._archive_fixture()
        c.archiveSession(record.id, True)
        c.archiveSession(record.id, False)
        c._activate(record)
        c.sideChat.open()
        self.assertTrue(c.sideChat.state["open"])
        reopened = c.sideChat._state(record)
        self.assertEqual((reopened.draft, reopened.attachments), ("", []))
        self.assertEqual(reopened.items, [{"id": "history", "state": "done", "question": "keep"}])

    def test_project_archive_clears_all_composers(self):
        c, record, side, key = self._archive_fixture()
        project = c._ensure_project(self.directory, reopen=True)
        c._sessions.append(dict(id="second", workspace=self.directory, title="Test", pinned=False, archived=False))
        c._draft_cache.update(ScopeKey("side", "second"), text="second")
        c._draft_cache.flush(wait=True)
        path = c._draft_cache.repository.path
        with sqlite3.connect(path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM drafts WHERE payload_json LIKE '%中文 测试%'").fetchone()[0], 3)
        db.close()
        c.archiveProject(project["id"], True)
        self.assertEqual((record.draft, record.attachments, side.draft, side.attachments), ("", [], "", []))
        self.assertNotIn(key, c.subagents._drafts)
        self.assertNotIn(key, c.subagents._attachments)
        c.close()
        with sqlite3.connect(path) as db:
            self.assertFalse(db.execute("SELECT * FROM drafts WHERE owner_id IN ('owner','second')").fetchall())
        db.close()

    def _file(self, number):
        path = Path(self.directory) / f"{number}.txt"
        path.write_text("note", encoding="utf8")
        return dict(id=str(number), path=str(path), kind="file", name=path.name, localFile=True)

    def _deferred(self):
        c = self._workspace()
        c._pending_kernel_candidate = object()
        c.setDraft("first")
        c._view.attachments = [self._file(0)]
        with patch.object(c, "_begin_startup_kernel_verification"):
            self.assertTrue(c.send("first"))
        return c

    def _fail(self, c):
        with patch.object(c, "_start_pi", side_effect=RuntimeError("startup failure")):
            c._resume_pi_start(*c._pending_pi_starts.pop())

    def test_invalid_identity_then_persisted_conflict(self):
        c = self._workspace()
        scope = ScopeKey("session", "taken")
        c._draft_cache.update(scope, text="A")
        c._draft_cache.flush(wait=True)
        record = c._view
        record.id = "pending-b"
        c.setDraft("B")
        for value in ("", None, " ", 42, "taken"):
            c._record_info(record, dict(id=value, file="", title="B"))
            self.assertEqual(record.id, "pending-b")
        record.id = ""
        c._record_info(record, dict(id="taken", file="", title="B"))
        self.assertEqual(record.id, "")
        c._save_draft(record)
        c._draft_cache.flush(wait=True)
        self.assertEqual(c._draft_cache.get(scope)["text"], "A")

    def test_background_queue_restored_on_restart(self):
        c = self._deferred()
        record = c._view
        c.setDraft("second")
        record.attachments = [self._file(1)]
        self.assertTrue(c.send("second"))
        c.newSession()
        c.setDraft("other")
        self._fail(c)
        self.assertEqual(c._view.draft, "other")
        scope = record.draft_scope
        self.assertEqual(c._draft_cache.repository.get_draft(scope)["text"], "first\n\nsecond")
        c.close()
        restarted = self._controller(self.directory)
        self.addCleanup(restarted.close)
        self.assertTrue(restarted.openDraft(self.directory, scope.child, scope.runtime))
        self.assertEqual(restarted._view.draft, "first\n\nsecond")
        self.assertEqual([a["id"] for a in restarted._view.attachments], ["0", "1"])

    def test_large_queued_messages_survive_start_failure_and_restart(self):
        c = self._deferred()
        for i, message in enumerate(("甲" * 90000, "乙" * 90000), 1):
            c.setDraft(message)
            c._view.attachments = [self._file(i)]
            self.assertTrue(c.send(message))
        c.newSession()
        self._fail(c)
        c.close()
        restarted = self._controller(self.directory)
        self.addCleanup(restarted.close)
        recovered = {}
        for row in restarted.workspaceDrafts(self.directory):
            self.assertTrue(restarted.openDraft(self.directory, row["id"], row["runtime"]))
            recovered[tuple(a["id"] for a in restarted._view.attachments)] = restarted._view.draft
        self.assertEqual(set(recovered), {("0", "1"), ("2",)})
        self.assertEqual(recovered["0", "1"], "first\n\n" + "甲" * 90000)
        self.assertEqual(recovered["2",], "乙" * 90000)

    def _recover_queue(self, message, existing, count):
        c = self._deferred()
        for i in range(existing):
            scope = ScopeKey.for_workspace(c, self.directory, str(i))
            c._draft_cache.update(scope, text=f"older {i}")
        c._draft_cache.flush(wait=True)
        c.setDraft(message)
        c._view.attachments = [self._file(i) for i in range(1, count + 1)]
        self.assertTrue(c.send(message))
        c.newSession()
        self._fail(c)
        c.close()
        restarted = self._controller(self.directory)
        self.addCleanup(restarted.close)
        recovered = {}
        older = set()
        for row in restarted.workspaceDrafts(self.directory):
            if row["title"].startswith("older "):
                older.add(row["title"])
                continue
            self.assertTrue(restarted.openDraft(self.directory, row["id"], row["runtime"]))
            ids = tuple(a["id"] for a in restarted._view.attachments)
            self.assertNotIn(ids, recovered)
            recovered[ids] = restarted._view.draft
        self.assertEqual(older, {f"older {i}" for i in range(existing)})
        self.assertEqual(recovered.pop(("0",)), "first")
        return recovered

    def test_recover_near_total_budget_across_processes(self):
        self._recover_budget(524288)

    def test_merged_save_exceeds_shared_budget(self):
        self._recover_budget(500000)

    def _recover_budget(self, length):
        c = self._deferred()
        for i in range(19):
            scope = ScopeKey.for_workspace(c, self.directory, str(i))
            c._draft_cache.update(scope, text='"' * 420000)
        c._draft_cache.flush(wait=True)
        message = '"' * length
        c.setDraft(message)
        c._view.attachments = [self._file(1)]
        self.assertTrue(c.send(message))
        c.newSession()
        self._fail(c)
        c.close()
        subprocess.run([
            sys.executable, "-c",
            "from tests.test_draft_runtime_pr2 import DraftRuntimeControllerTests as Case; "
            f"Case.setUpClass(); Case()._check_recovered_workspace({length})",
        ], cwd=ROOT, check=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def _check_recovered_workspace(self, length):
        directory = os.environ["UMEKO_DATA_DIR"]
        with patch("app.provider_plugins.BundledProviders.sync", return_value=[]):
            c = self._controller(directory)
        try:
            rows = c.workspaceDrafts(directory)
            self.assertEqual(len(rows), 21)
            for row in rows:
                self.assertTrue(c.openDraft(directory, row["id"], row["runtime"]))
                if row["id"].isdigit():
                    self.assertEqual(c._view.draft, '"' * 420000)
                else:
                    item, = c._view.attachments
                    self.assertEqual(c._view.draft, {"0": "first", "1": '"' * length}[item["id"]])
                    self.assertEqual(Path(item["path"]), Path(directory) / (item["id"] + ".txt"))
        finally:
            c.close()

    def test_recovery_edit_obeys_shared_budget(self):
        c = self._workspace()
        for i in range(19):
            c._draft_cache.update(ScopeKey.for_workspace(c, self.directory, str(i)), text='"' * 420000)
        scope = ScopeKey.for_workspace(c, self.directory, "recovery-original")
        c._draft_cache.update(scope, text="original", attachments=[self._file(0)])
        c._draft_cache.flush(wait=True)
        self.assertTrue(c.openDraft(self.directory, scope.child, "builtin"))
        notices = []
        c.toast.connect(notices.append)
        c.setDraft("\\" * 490000)
        c._draft_cache.flush(wait=True)
        self.assertTrue(notices)
        self.assertEqual(c._view.draft, "original")
        self.assertEqual(c._draft_cache.get(scope)["text"], "original")
        self.assertEqual(c._draft_cache.get(scope)["attachments"][0]["id"], "0")
        self.assertFalse(c._draft_cache.pending(scope))

    def test_recover_exact_text_budget(self):
        message = '"' * 524288
        self.assertEqual(self._recover_queue(message, 0, 1), {("1",): message})

    def test_recover_over_workspace_limit(self):
        ids = tuple(map(str, range(1, 21)))
        self.assertEqual(self._recover_queue("second", 19, 20), {ids: "second"})

    def test_recover_oversized_utf8_submission(self):
        message = "a" * 524287 + "甲"
        self.assertEqual(self._recover_queue(message, 0, 1), {("1",): message[:-1], (): "甲"})

    def test_main_send_checks_live_draft_after_wait(self):
        import json
        from PySide6.QtCore import QTimer, QUrl

        c = self._workspace()
        path = Path(self.directory) / "large.bin"
        with path.open("wb") as handle:
            handle.truncate(20 * 1024 * 1024)
        urls = json.dumps([QUrl.fromLocalFile(str(path)).toString()])
        with patch.object(c, "_send", return_value=True) as send:
            self.assertTrue(c.addAttachments(urls))
            identifier = c._view.attachments[0]["id"]
            QTimer.singleShot(0, lambda: c.removeAttachment(identifier))
            self.assertFalse(c._send_composer("keep"))
            send.assert_not_called()
            self.assertTrue(c.addAttachments(urls))
            QTimer.singleShot(0, lambda: c._draft_cache.update(c._draft_scope(c._view), text="edited"))
            self.assertFalse(c._send_composer("keep"))
            send.assert_not_called()
            c.removeAttachment(c._view.attachments[0]["id"])
            self.assertTrue(c.addAttachments(urls))
            self.assertTrue(c._send_composer("keep"))
            send.assert_called_once()

    def test_remove_large_batches_before_close(self):
        import json
        import threading
        import time
        from PySide6.QtCore import QUrl

        c = self._workspace()
        urls = []
        for i in range(20):
            path = Path(self.directory) / f"{i}.bin"
            with path.open("wb") as handle:
                handle.truncate(20 * 1024 * 1024)
            urls.append(QUrl.fromLocalFile(str(path)).toString())
        before = set(threading.enumerate())
        for _ in range(3):
            self.assertTrue(c.addAttachments(json.dumps(urls)))
            self.assertEqual(len(c._view.attachments), 20)
            for item in list(c._view.attachments):
                c.removeAttachment(item["id"])
            self.assertFalse(c._remote_attachment_service._local)
        start = time.perf_counter()
        c.close()
        elapsed = time.perf_counter() - start
        print(f"Attachment batch shutdown: {elapsed * 1000:.2f} ms")
        self.assertLess(elapsed, 1.0)
        self.assertFalse([t for t in set(threading.enumerate()) - before if t.name.startswith("attachment")])

    def test_restart_during_remote_upload(self):
        from app.remote_attachments import service
        from PySide6.QtCore import QUrl
        import json

        for finished, changed in ((False, True), (True, True), (True, False)):
            with self.subTest(finished=finished, changed=changed):
                c = self._workspace()
                path = Path(self.directory) / "file.bin"
                path.write_bytes(b"original")
                stamp = path.stat().st_mtime_ns
                remote = dict(environment="server", platform="linux", remotePath="/srv")
                from contextlib import nullcontext
                def interrupted(path, version, size, cancel_event):
                    cancel_event.wait(2)

                pending = nullcontext() if finished else patch("app.remote_attachments._fingerprint", interrupted)
                with pending, patch.object(c, "_remote_project_for_workspace", return_value=remote), patch.object(
                        service(c)._requests, "submit", return_value="pending"):
                    self.assertTrue(c.addAttachments(json.dumps([QUrl.fromLocalFile(str(path)).toString()])))
                    item, = c._view.attachments
                    if finished:
                        from PySide6.QtCore import QEventLoop, QTimer
                        loop = QEventLoop()
                        c.attachmentsChanged.connect(loop.quit)
                        QTimer.singleShot(2000, loop, loop.quit)
                        loop.exec()
                        self.assertTrue(item.get("sha256"))
                    self.assertTrue(item["uploading"])
                    saved, = c._draft_cache.get(c._draft_scope(c._view))["attachments"]
                    self.assertEqual(bool(saved.get("sha256")), finished)
                    c.close()
                if changed:
                    path.write_bytes(b"modified")
                    os.utime(path, ns=(stamp, stamp))
                reopened = self._controller(self.directory)
                self.addCleanup(lambda c=reopened: None if c._closing else c.close())
                self.assertTrue(reopened.openWorkspaceConversation(self.directory, "builtin", False))
                record = reopened._view
                restored, = record.attachments
                self.assertEqual(restored.get("sha256"), saved.get("sha256"))
                uploads = service(reopened)
                with patch.object(reopened, "_remote_project_for_workspace", return_value=remote), patch.object(
                        uploads._requests, "submit", return_value="retry") as submit, patch.object(
                        uploads, "_target", return_value="/srv/file"), patch.object(
                        uploads, "_service_call", return_value={"ok": True}) as transfer:
                    uploads.restore(record, lambda: record.attachments, lambda: None)
                    if finished:
                        kind, key, worker = submit.call_args.args
                        uploads._finished(kind, "retry", key, worker())
                    else:
                        submit.assert_not_called()
                    if changed:
                        transfer.assert_not_called()
                        self.assertTrue(restored["unavailable"])
                        self.assertIn("重新选择", restored["uploadError"])
                    else:
                        self.assertEqual(transfer.call_args.kwargs["verifiedData"], b"original")
                        self.assertEqual(restored["source"], "remote")
                reopened.close()

    def test_prune_missing_and_block_changed_on_restart(self):
        from app.draft_attachments import capture_attachment_metadata
        c = self._workspace()
        files = [capture_attachment_metadata(self._file(n)) for n in range(3)]
        c._view.attachments = files
        c.setDraft("keep")
        scope = c._draft_scope(c._view)
        c.close()
        Path(files[1]["path"]).unlink()
        Path(files[2]["path"]).write_text("changed", encoding="utf8")
        reopened = self._controller(self.directory)
        self.addCleanup(reopened.close)
        notices = []
        reopened.toast.connect(notices.append)
        self.assertTrue(reopened.openWorkspaceConversation(self.directory, "builtin", False))
        items = reopened._view.attachments
        self.assertEqual([item["id"] for item in items], ["0", "2"])
        self.assertFalse(items[0].get("unavailable"))
        self.assertTrue(items[1]["unavailable"])
        from PySide6.QtCore import QCoreApplication
        QCoreApplication.processEvents()
        self.assertTrue(any("1.txt" in text for text in notices), notices)
        self.assertFalse(reopened.send("keep"))
        reopened._draft_cache.repository.flush()
        saved = reopened._draft_cache.repository.get_draft(scope)
        self.assertEqual(saved["text"], "keep")
        self.assertEqual([item["id"] for item in saved["attachments"]], ["0", "2"])
        self.assertTrue(saved["attachments"][1]["unavailable"])

    def test_local_restore_compares_original_fingerprint_before_send(self):
        import json
        from PySide6.QtCore import QUrl
        from app.remote_attachments import service
        c = self._workspace()
        paths = [Path(self._file(n)["path"]) for n in range(2)]
        self.assertTrue(c.addAttachments(json.dumps([QUrl.fromLocalFile(str(p)).toString() for p in paths])))
        self.assertTrue(service(c).wait_for_local(c._view.attachments))
        original = c._view.attachments[1]["sha256"]
        c.setDraft("keep")
        c.close()
        stamp = paths[1].stat().st_mtime_ns
        paths[1].write_bytes(b"edit")
        os.utime(paths[1], ns=(stamp, stamp))
        reopened = self._controller(self.directory)
        self.addCleanup(reopened.close)
        self.assertTrue(reopened.openWorkspaceConversation(self.directory, "builtin", False))
        self.assertFalse(reopened.send("keep"))
        valid, changed = reopened._view.attachments
        self.assertFalse(valid.get("unavailable"))
        self.assertTrue(changed["unavailable"])
        self.assertEqual(changed["sha256"], original)

    def test_same_size_replacement_blocks_main_dispatch(self):
        from app.remote_attachments import service, FILE_CHANGED_TEXT
        c = self._workspace()
        record = c._view
        record.attachments = [self._file(0)]
        path = Path(record.attachments[0]["path"])
        stamp = path.stat().st_mtime_ns
        with patch.object(c, "_remote_project_for_workspace", return_value=dict(
                environment="server", platform="linux", remotePath="/srv")), patch.object(
                service(c)._requests, "submit", return_value="pending") as submit, patch.object(
                service(c), "_target", return_value="/srv/file"), patch.object(
                service(c), "_service_call", return_value={"ok": True}) as transfer, patch.object(
                c, "_command_pi") as dispatch:
            service(c).stage(record, lambda: record.attachments, lambda: None)
            kind, key, worker = submit.call_args.args
            path.write_bytes(b"edit")
            os.utime(path, ns=(stamp, stamp))
            service(c)._finished(kind, "pending", key, worker())
            transfer.assert_not_called()
            self.assertFalse(c.send("keep"))
            dispatch.assert_not_called()
            self.assertEqual(record.attachments[0]["uploadError"], FILE_CHANGED_TEXT)

    def test_changed_remote_retry_main(self):
        from app.draft_attachments import capture_attachment_metadata
        from app.remote_attachments import service
        c = self._workspace()
        item = dict(capture_attachment_metadata(self._file(0)), source="local",
                    retryable=True, uploadError="offline")
        notices = []
        c.toast.connect(notices.append)
        c._view.attachments = [item]
        Path(item["path"]).write_bytes(b"new contents")
        with patch.object(c, "_remote_project_for_workspace", return_value=dict(
                environment="server", platform="linux", remotePath="/srv")), patch.object(
                service(c)._requests, "submit") as upload:
            self.assertFalse(c.send("keep"))
            upload.assert_not_called()
        self.assertEqual(c._view.attachments[0]["uploadError"], "附件文件已发生变化，请重新选择后再发送。")
        self.assertEqual(notices[-1], c._view.attachments[0]["uploadError"])

    def test_unrelated_text_does_not_consume_draft(self):
        c = self._deferred()
        c.setDraft("unrelated")
        self.assertTrue(c.send("different"))
        self.assertEqual(c._view.draft, "unrelated")

    def test_failed_overflow_write_keeps_recovery_and_reports_failure(self):
        c = self._deferred()
        c.setDraft("next")
        c._view.attachments = [self._file(i) for i in range(1, 21)]
        notices = []
        c.toast.connect(notices.append)
        with patch.object(c._draft_cache.repository, "put_draft", return_value=False):
            self._fail(c)
        self.assertTrue(any("未能保存" in message for message in notices))
        self.assertFalse(any("已另存" in message for message in notices))
        self.assertIn("first", [row["title"] for row in c.workspaceDrafts(self.directory)])

    def test_remote_main_blocks_conflicting_source(self):
        c = self._workspace()
        c._view.attachments = [dict(self._file(0), source="remote", environment="server", platform="linux")]
        with patch.object(c, "_remote_project_for_workspace", return_value=dict(
                environment="server", platform="linux", remotePath="/srv")), patch.object(c, "_command_pi") as send:
            self.assertFalse(c.send("keep"))
            send.assert_not_called()

    def test_attachment_overflow_saved_separately(self):
        c = self._deferred()
        record = c._view
        c.setDraft("next")
        record.attachments = [self._file(i) for i in range(1, 21)]
        notices = []
        c.toast.connect(notices.append)
        self._fail(c)
        self.assertEqual(record.draft, "next")
        self.assertEqual([a["id"] for a in record.attachments], [str(i) for i in range(1, 21)])
        self.assertTrue(any("草稿" in notice for notice in notices))
        c.close()
        restarted = self._controller(self.directory)
        self.addCleanup(restarted.close)
        row, = [row for row in restarted.workspaceDrafts(self.directory) if row["title"] == "first"]
        self.assertTrue(restarted.openDraft(self.directory, row["id"], row["runtime"]))
        self.assertEqual([a["id"] for a in restarted._view.attachments], ["0"])

    def test_reopen_pending_owner_before_promotion(self):
        c = self._deferred()
        record = c._view
        c.setDraft("next")
        scope = record.draft_scope
        c.newSession()
        self.assertTrue(c.openDraft(self.directory, scope.child, scope.runtime))
        self.assertIs(c._view, record)
        c.setDraft("last edit")
        c._record_info(record, dict(id="saved", file="", title="first", workspace=self.directory))
        self.assertEqual(c._draft_cache.get(ScopeKey("session", "saved"))["text"], "last edit")
        self.assertFalse(c._draft_cache.get(scope)["text"])


    def test_conflicting_id_retains_pending_owner(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                "UMEKO_DATA_DIR": directory}), patch("app.provider_plugins.BundledProviders.sync", return_value=[]):
            c = self._controller(directory)
            try:
                a = c._view
                a.id = "taken"
                c.setDraft("existing-A")
                c.newSession()
                b = c._view
                c.setDraft("first")
                with patch.object(c, "_command_pi", return_value=True):
                    self.assertTrue(c._send("first"))
                pending = b.id
                c.setDraft("B-next")
                b.action = "prompt"
                c._record_info(b, {"id": "taken", "file": "", "title": "first", "workspace": ""})
                c.newSession()
                c._draft_cache.flush(wait=True)
                self.assertEqual(c._draft_cache.get(ScopeKey("session", "taken"))["text"], "existing-A")
                self.assertEqual(b.id, pending)
                self.assertEqual(c._draft_cache.get(b.draft_scope)["text"], "B-next")
                self.assertIn(pending, c.store.data["sessionMeta"])
            finally:
                c.close()

    def test_deferred_start_restores_submission(self):
        for newer in ("", "next"):
            with self.subTest(newer=newer), tempfile.TemporaryDirectory() as directory, patch.dict(
                    os.environ, {"UMEKO_DATA_DIR": directory}), patch(
                    "app.provider_plugins.BundledProviders.sync", return_value=[]):
                c = self._controller(directory)
                try:
                    path = Path(directory) / "note.txt"
                    path.write_text("note", encoding="utf8")
                    self.assertTrue(c.openWorkspaceConversation(directory, "builtin", False))
                    record = c._view
                    c.setDraft("keep")
                    record.attachments = [{"kind": "file", "id": "example", "path": str(path),
                                           "name": path.name, "localFile": True}]
                    c._pending_kernel_candidate = object()
                    with patch.object(c, "_begin_startup_kernel_verification"):
                        self.assertTrue(c.send("keep"))
                    self.assertFalse(record.draft)
                    self.assertFalse(record.attachments)
                    if newer:
                        c.setDraft(newer)
                    with patch.object(c, "_start_pi", side_effect=RuntimeError("startup failure")):
                        c._resume_pi_start(*c._pending_pi_starts.pop())
                    self.assertTrue(record.failed)
                    self.assertIn("keep", record.draft)
                    self.assertIn(newer, record.draft)
                    self.assertEqual([item["path"] for item in record.attachments], [str(path)])
                    self.assertTrue(c.workspaceDrafts(record.workspace))
                finally:
                    c.close()

    def test_dispatch_error_only_recovers_before_acknowledgement(self):
        for accepted in (False, True):
            with self.subTest(accepted=accepted), tempfile.TemporaryDirectory() as directory, patch.dict(
                    os.environ, {"UMEKO_DATA_DIR": directory}), patch(
                    "app.provider_plugins.BundledProviders.sync", return_value=[]):
                c = self._controller(directory)
                try:
                    record = c._view
                    original = record.workspace
                    c.setDraft("submitted")
                    with patch.object(c, "_command_pi", return_value=True):
                        self.assertTrue(c.send("submitted"))
                    c.setDraft("newer")
                    if accepted:
                        c._handle_pi_event(record, {"type": "user_start", "text": "submitted"})
                    c._handle_pi_event(record, {"type": "error", "message": "dispatch error"})
                    self.assertEqual(record.draft, "newer" if accepted else "newer\n\nsubmitted")
                    self.assertTrue(c.workspaceDrafts(original))
                finally:
                    c.close()

    def test_send_switch_ack_does_not_clear_other_session_draft(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                "UMEKO_DATA_DIR": directory, "UMEKO_PET_TEST_MUTE": "1"}):
            first_path = Path(directory) / "first"
            second_path = Path(directory) / "second"
            first_path.mkdir()
            second_path.mkdir()
            controller = self._controller(directory)
            try:
                with patch.object(controller, "_command_pi", return_value=True):
                    self.assertTrue(controller.openWorkspaceConversation(str(first_path), "builtin", False))
                    first = controller._view
                    controller.setDraft("message A")
                    first.attachments = [{"id": "a", "kind": "file", "path": "a.txt"}]
                    self.assertTrue(controller._send("message A"))

                    self.assertTrue(controller.openWorkspaceConversation(str(second_path), "builtin", False))
                    second = controller._view
                    controller.setDraft("message B")

                    first.action = "prompt"
                    controller._record_info(first, {
                        "id": "session-a", "file": "", "title": "message A",
                        "workspace": str(first_path),
                    })
                    self.assertIs(controller._view, second)
                    self.assertEqual(second.draft, "message B")
                    self.assertEqual(first.draft, "")
                    self.assertEqual(first.attachments, [])

                    controller.openSession("session-a")
                    self.assertIs(controller._view, first)
                    self.assertEqual(controller._view.draft, "")
            finally:
                controller.close()

    def test_pending_uuid_migrates_newer_draft_and_restart_restores_it(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                "UMEKO_DATA_DIR": directory, "UMEKO_PET_TEST_MUTE": "1"}):
            controller = self._controller(directory)
            try:
                with patch.object(controller, "_command_pi", return_value=True):
                    controller.setDraft("first turn")
                    record = controller._view
                    self.assertTrue(controller._send("first turn"))
                    self.assertTrue(record.id.startswith("pending-"))

                    controller.setDraft("next turn")
                    old_scope = record.draft_scope
                    record.action = "prompt"
                    controller._record_info(record, {
                        "id": "session-real", "file": "", "title": "first turn",
                        "workspace": "",
                    })
                    controller._draft_cache.flush()
                    state = controller._draft_cache.get(ScopeKey("session", "session-real"))
                    self.assertEqual(state["text"], "next turn")
                    self.assertFalse(controller._draft_cache.get(old_scope).get("text"))
            finally:
                controller.close()

            restarted = self._controller(directory)
            try:
                record = restarted._new_view()
                record.id = "session-real"
                restarted._load_draft(record)
                self.assertEqual(record.draft, "next turn")
            finally:
                restarted.close()

    def test_newer_same_text_is_not_lost_and_rejected_send_keeps_draft(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                "UMEKO_DATA_DIR": directory, "UMEKO_PET_TEST_MUTE": "1"}):
            controller = self._controller(directory)
            try:
                with patch.object(controller, "_command_pi", return_value=True):
                    controller.setDraft("repeat")
                    record = controller._view
                    self.assertTrue(controller._send("repeat"))
                    controller.setDraft("repeat")
                    record.action = "prompt"
                    controller._record_info(record, {
                        "id": "same-text-session", "file": "", "title": "repeat",
                        "workspace": "",
                    })
                    self.assertEqual(record.draft, "repeat")

                controller.setDraft("keep after failure")
                with patch.object(controller, "_command_pi", return_value=False):
                    self.assertFalse(controller._send("keep after failure"))
                self.assertEqual(record.draft, "keep after failure")
                controller._draft_cache.flush()
                state = controller._draft_cache.get(ScopeKey("session", "same-text-session"))
                self.assertEqual(state["text"], "keep after failure")
            finally:
                controller.close()


if __name__ == "__main__":
    unittest.main()
