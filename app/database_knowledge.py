"""Knowledge-library operations used by :mod:`app.database`.

The database widget keeps these operations in a small mixin so the old table
only manager remains easy to review.  All HTTP work is submitted to the
daemon's single worker.  In particular, cold library reads use SQLite's
read-only URI and never call ``ensure``.
"""
from __future__ import annotations

import json
import secrets
import sqlite3
import base64
from .model_groups import GROUP_MODEL
from contextlib import closing
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from PySide6.QtCore import QObject, Signal, Slot, Property, QTimer


DOCUMENT_SUFFIXES = {".docx", ".md", ".txt", ".pdf"}
RULE_SUFFIXES = {".json", ".docx", ".md", ".txt", ".pdf"}
DESCRIPTION_SUFFIXES = {".csv", ".docx", ".md", ".txt", ".pdf"}


class KnowledgeOperations(QObject):
    """Admin and cold-read methods mixed into ``DatabaseManager``."""

    knowledgeChanged = Signal()
    knowledgePreviewChanged = Signal()

    def _init_knowledge(self):
        self._knowledge_rows = {}
        self._knowledge_pending = set()
        self._knowledge_previews = {}
        self._knowledge_preview = {}
        self._preview_grants = {}
        self._preview_tokens = {}

    # ---- common scope and worker helpers ---------------------------------
    @staticmethod
    def _knowledge_group(scope):
        if scope == "session":
            return "sessions"
        if scope in ("project", "global"):
            return "scopes"
        raise ValueError("数据库服务请求失败")

    def _knowledge_key(self, scope, scope_id, create=False):
        return self._scope_key(scope, scope_id, create=create)

    def _knowledge_path(self, scope, key, resource):
        return f"/admin/{self._knowledge_group(scope)}/{key}/{resource}"

    @staticmethod
    def _local_path(value):
        value = str(value or "")
        if value.startswith("file:"):
            from PySide6.QtCore import QUrl
            return QUrl(value).toLocalFile()
        return value

    def _knowledge_workspace(self, record=None):
        """Snapshot workspace paths on the Qt thread before worker submission."""
        record = record or self._current()
        workdir = Path(getattr(record, "workspace", "") or self.b.store.default_workspace).resolve()
        return workdir, self.scope_id(workdir)

    def _knowledge_preflight(self, action, path, *, kind=None):
        if self.b.store.data.get("agent", {}).get("safeMode"):
            raise ValueError("安全模式下数据库暂停使用。关闭安全模式后即可继续。")
        self._engine_paths()
        paths = [self._local_path(path)]
        kwargs = dict(path=str(self.daemon.home), paths=paths)
        if kind:
            kwargs["kind"] = str(kind)
        # LocalCapabilities performs this check without starting the engine.
        self.manager._request(self.manager._root, action, **kwargs)

    def _admin_work(self, scope, key, method, path, body=None, timeout=30, headers=None,
                    workdir=None, workspace=None):
        if self.b.store.data.get("agent", {}).get("safeMode"):
            raise ValueError("安全模式下数据库暂停使用。关闭安全模式后即可继续。")
        # Owner-scoped admin endpoints authenticate with the daemon token.
        # A chat registration would overwrite an in-flight session's read scopes.
        self.daemon.ensure(*self._engine_paths())
        if self.engineVersionMismatch:
            raise ValueError("数据库引擎已更新，请等待当前查询结束后重启应用以启用新功能。")
        supported = (self.supportsDocuments if "/documents" in path else
                     self.supportsKnowledgePreview if "/knowledge/" in path else self.supportsKnowledge)
        if not supported:
            raise ValueError("当前本地数据引擎版本较旧，更新组件后可使用参考文档与业务规则功能。")
        temporary = False
        generation = None
        if scope == "session" and key not in self.daemon.active_tokens:
            # Callers snapshot the active record before submitting work.  The
            # fallback deliberately uses the stable store default and never
            # reads QObject/session state from this worker thread.
            if workdir is None:
                workdir = Path(self.b.store.default_workspace).resolve()
            if workspace is None:
                workspace = self.scope_id(workdir)
            generation = "admin-" + uuid4().hex
            token = secrets.token_urlsafe(32)
            exports = Path(workdir) / "exports" / key
            scopes = [dict(id="global", kind="global"), dict(id=workspace, kind="project")]
            self.daemon.register(key, (generation, token, exports, scopes))
            temporary = True
        try:
            return self.daemon.request(method, path, body, timeout=timeout, headers=headers)
        finally:
            if temporary:
                self.daemon.revoke(key, generation)

    def _knowledge_done(self, scope, key, result, error, after=None, error_after=None):
        self._start_end(error if not self.daemon.live() else None)
        if error:
            if error_after:
                error_after(error)
            self.b.toast.emit(str(error))
            return
        self._refresh_knowledge(scope, key)
        self.knowledgeChanged.emit()
        self.changed.emit()
        if after:
            after(result)

    _error_text = staticmethod(str)

    @staticmethod
    def _ephemeral_pairs(home):
        path = Path(home) / "ephemeral-docs.json"
        try:
            value = json.loads(path.read_text("utf8"))
        except (OSError, ValueError, TypeError):
            return set()
        values = value.get("items", value) if isinstance(value, dict) else value
        result = set()
        if isinstance(values, dict):
            values = [dict(v, session_key=k) if isinstance(v, dict) else v for k, v in values.items()]
        for item in values or []:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                result.add((str(item[0]), str(item[1])))
            elif isinstance(item, dict):
                key = item.get("session_key") or item.get("session") or item.get("key")
                did = item.get("doc_id") or item.get("document_id") or item.get("id")
                if key and did:
                    result.add((str(key), str(did)))
        return result

    @staticmethod
    def _decode_warnings(value):
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                return []
        return value if isinstance(value, list) else []

    def _open_knowledge(self):
        db_path = Path(self.daemon.home) / "knowledge.sqlite3"
        if not db_path.is_file():
            raise FileNotFoundError(db_path)
        uri = db_path.resolve().as_uri() + "?mode=ro"
        db = sqlite3.connect(uri, uri=True, timeout=0.3)
        db.row_factory = sqlite3.Row
        # Explicitly release the read handle so Windows can retire the WAL.
        return closing(db)

    def _cold_knowledge(self, scope, key):
        try:
            with self._open_knowledge() as db:
                owner = (scope, key)
                documents = []
                query = """SELECT d.*, c.owner_kind, c.owner_id, c.revision AS container_revision
                           FROM document_records d JOIN document_containers c ON c.id=d.container_id
                           WHERE d.state='ready' AND c.state='active' AND c.owner_kind=? AND c.owner_id=?
                           ORDER BY d.updated_at DESC, d.id"""
                ephemeral = self._ephemeral_pairs(self.daemon.home)
                for row in db.execute(query, owner):
                    item = dict(row)
                    item["document_id"] = item.get("id")
                    item["warnings"] = self._decode_warnings(item.pop("warnings_json", None))
                    if (key, item.get("id")) in ephemeral:
                        continue
                    documents.append(item)
                rules = []
                for row in db.execute("""SELECT * FROM knowledge_items
                                        WHERE kind='rule' AND owner_kind=? AND owner_id=?
                                        ORDER BY updated_at DESC,id""", owner):
                    item = dict(row)
                    item["enabled"] = bool(item.get("enabled"))
                    item["triggers"] = self._decode_warnings(item.pop("triggers_json", None))
                    rules.append(item)
                return dict(documents=documents, rules=rules)
        except (OSError, sqlite3.Error):
            return {"documents": [], "rules": [], "descriptions": []}

    def _description_stamp(self):
        path = Path(self.daemon.home) / "knowledge.sqlite3"
        try:
            info = path.stat()
            # An open WAL may reuse frames without growing, and Windows can
            # defer timestamp updates until the writer closes its handle.
            try:
                if path.with_name(path.name + "-wal").stat().st_size:
                    return None
            except FileNotFoundError:
                pass
            return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns
        except OSError:
            return None

    def _cold_descriptions(self, scope, key, source_id):
        query = """SELECT * FROM knowledge_items
                   WHERE kind='description' AND owner_kind=? AND owner_id=?"""
        params = (scope, key)
        if source_id:
            query += " AND logical_source_id=?"
            params += (source_id,)
        query += " ORDER BY updated_at DESC,id"
        try:
            with self._open_knowledge() as db:
                descriptions = []
                for row in db.execute(query, params):
                    item = dict(row)
                    item["column_name"] = item.get("column_name") or ""
                    item["enabled"] = bool(item.get("enabled", 1))
                    descriptions.append(item)
                return descriptions
        except (OSError, sqlite3.Error):
            return None

    def _load_cold_library(self, scope, key):
        pair = (scope, key)
        rows = self._cold_knowledge(scope, key)
        if "descriptions" in rows:
            # The empty fallback on read failure must not become a live snapshot.
            self._knowledge_rows.pop(pair, None)
        else:
            self._knowledge_rows[pair] = rows
        return rows

    def _refresh_knowledge(self, scope, key):
        if not key:
            return
        pair = (scope, key)
        if not getattr(self.daemon, "live", lambda: False)():
            previous = self._knowledge_rows.get(pair, {})
            rows = self._load_cold_library(scope, key)
            # Refresh the last selection too, even when only its notes changed.
            if "cold_selection" in previous and "descriptions" not in rows:
                source_id, _ = previous["cold_selection"]
                self._selected_descriptions(rows, scope, key, source_id)
            # Commits for another owner can change the stamp alone.
            if any(rows.get(k) != previous.get(k)
                   for k in ("documents", "rules", "descriptions", "cold_selection")):
                self.knowledgeChanged.emit()
            return
        if not (getattr(self, "supportsDocuments", False) or getattr(self, "supportsKnowledge", False)):
            return
        if pair in self._knowledge_pending:
            return
        self._knowledge_pending.add(pair)
        epoch = getattr(self, "_daemon_epoch", 0)
        group = self._knowledge_group(scope)

        def fetch():
            library = self.daemon.request("GET", f"/admin/{group}/{key}/library")
            descriptions = self.daemon.request("GET", f"/admin/{group}/{key}/descriptions")
            rows = dict(documents=library.get("documents") or [], rules=library.get("rules") or [],
                        descriptions=descriptions.get("descriptions") or [])
            active = self._ephemeral_pairs(self.daemon.home)
            rows["documents"] = [r for r in rows["documents"] if (key, r.get("id", r.get("document_id"))) not in active]
            return rows

        def done(rows, error):
            self._knowledge_pending.discard(pair)
            if epoch != getattr(self, "_daemon_epoch", 0) or error:
                return
            if rows != self._knowledge_rows.get(pair):
                previous = self._knowledge_rows.get(pair, {})
                _, selected = previous.get("cold_selection", (None, []))
                unmatched = {r.get("id") for r in previous.get("descriptions", selected) if r.get("unmatched_column")}
                if any(r.get("unmatched_column") and r.get("id") not in unmatched for r in rows["descriptions"]):
                    self.b.toast.emit("部分字段在当前数据表中未找到，已保留记录但暂不生效。")
                self._knowledge_rows[pair] = rows
                self.knowledgeChanged.emit()
                self.changed.emit()

        self._submit(fetch, done)

    def _knowledge_rows_for(self, scope, scope_id):
        key = self._knowledge_key(scope, scope_id)
        return self._knowledge_rows_for_key(scope, key)

    def _knowledge_rows_for_key(self, scope, key):
        if not key:
            return {"documents": [], "rules": [], "descriptions": []}
        pair = (scope, key)
        rows = self._knowledge_rows.get(pair)
        if self.daemon.live():
            if rows is None:
                self._refresh_knowledge(scope, key)
        elif rows is None or "descriptions" in rows:
            # Don't keep a daemon snapshot after it stops, or cache a failed read.
            # Do not notify QML from inside the binding that reads this property.
            return self._load_cold_library(scope, key)
        return self._knowledge_rows.get(pair, {"documents": [], "rules": [], "descriptions": []})

    @Slot(str, str, result="QVariantList")
    def documentsFor(self, scope, scope_id):
        return self._knowledge_rows_for(scope, scope_id).get("documents", [])

    @Slot(str, str, result="QVariantList")
    def rulesFor(self, scope, scope_id):
        return self._knowledge_rows_for(scope, scope_id).get("rules", [])

    @Slot(str, str, str, result="QVariantList")
    def descriptionsFor(self, scope, scope_id, source_id):
        key = self._knowledge_key(scope, scope_id)
        rows = self._knowledge_rows_for_key(scope, key)
        if "descriptions" not in rows and self.daemon.live():
            # The field dialog reads once on open. Keep the cold view usable
            # until the asynchronous daemon response replaces it.
            self._refresh_knowledge(scope, key)
            rows = self._knowledge_rows.get((scope, key), rows)
        if "descriptions" in rows:
            return [r for r in rows["descriptions"] if not source_id or r.get("logical_source_id") == source_id]
        return self._selected_descriptions(rows, scope, key, source_id)

    def _selected_descriptions(self, rows, scope, key, source_id):
        # Keep only the last cold selection with its owner. An empty source
        # requests the complete Widget view, including unbound descriptions.
        cached_source, notes = rows.get("cold_selection", (None, None))
        stamp = self._description_stamp()
        if (notes is not None and cached_source == source_id
                and stamp is not None and stamp == rows.get("cold_stamp")):
            return list(notes)
        notes = self._cold_descriptions(scope, key, source_id)
        if notes is None:
            rows.pop("cold_selection", None)
            rows.pop("cold_stamp", None)
            return []
        rows["cold_selection"] = (source_id, notes)
        rows["cold_stamp"] = stamp
        return list(notes)

    # ---- synchronous document admin operations ---------------------------
    def _start_admin_async(self, scope, key, method, path, body, timeout=30, headers=None,
                           after=None, error_after=None):
        workdir, workspace = self._knowledge_workspace()
        self._start_begin()
        def work():
            return self._admin_work(scope, key, method, path, body, timeout, headers,
                                    workdir=workdir, workspace=workspace)
        self._submit(work, lambda result, error: self._knowledge_done(scope, key, result, error, after, error_after))

    def write_material(self, scope, scope_id, kind, uid, payload, after=None, error_after=None):
        """Use the same owner, preflight and admin routes for QML and Widget tools."""
        try:
            if kind not in ("document", "description", "rule") or (payload is None and not uid):
                raise ValueError("数据库服务请求失败")
            method = "DELETE" if payload is None else "PUT" if uid else "POST"
            body = None
            if payload is not None:
                if kind == "document":
                    path = self._local_path(payload.get("path"))
                    self._knowledge_preflight("document-check", path)
                    body = {"path": path}
                    if not uid and payload.get("logical_source_id"):
                        body["logical_source_id"] = str(payload["logical_source_id"])
                elif kind == "rule":
                    body = self._normalized_rule(payload)
                else:
                    method = "PUT"
                    items = payload.get("items")
                    items = items if isinstance(items, list) else [payload]
                    body = {"items": [self._normalized_description(item) for item in items]}
                    uid = ""  # Descriptions are upserted by table and column.
            key = self._knowledge_key(scope, scope_id, create=True)
            route = self._knowledge_path(scope, key, kind + "s")
            if uid:
                route += "/" + quote(str(uid), safe="")
            timeout = 180 if body and kind == "document" else 30
            def remember_document(result):
                new_id = (result.get("id") if isinstance(result, dict) else None) or uid
                if uid and uid != new_id:
                    self.remember_source(scope, key, kind, uid)
                self.remember_source(scope, key, kind, new_id, (body or {}).get("path"))
                if after:
                    after(result)

            self._start_admin_async(scope, key, method, route, body, timeout,
                                    after=remember_document if kind == "document" else after, error_after=error_after)
        except (ValueError, OSError, RuntimeError) as exc:
            if error_after:
                error_after(exc)
            else:
                self.b.toast.emit(str(exc))

    @Slot(str, str, str)
    @Slot(str, str, str, str)
    def addDocument(self, path, scope, scope_id, logicalSourceId=None):
        self.write_material(scope, scope_id, "document", "", dict(path=path, logical_source_id=logicalSourceId))

    @Slot(str, str, str, str)
    def replaceDocument(self, doc_id, path, scope, scope_id):
        self.write_material(scope, scope_id, "document", doc_id, dict(path=path))

    @Slot(str, str, str)
    def deleteDocument(self, doc_id, scope, scope_id):
        self.write_material(scope, scope_id, "document", doc_id, None)

    @Slot(str, str, "QVariantMap")
    def createRule(self, scope, scope_id, payload):
        self.write_material(scope, scope_id, "rule", "", payload)

    @Slot(str, str, str, "QVariantMap")
    def updateRule(self, scope, scope_id, rule_id, payload):
        self.write_material(scope, scope_id, "rule", rule_id, payload)

    @Slot(str, str, str)
    def deleteRule(self, scope, scope_id, rule_id):
        self.write_material(scope, scope_id, "rule", rule_id, None)

    @staticmethod
    def _normalized_rule(payload):
        item = dict(payload or {})
        item["logical_source_id"] = item.get("logical_source_id") or None
        return item

    @staticmethod
    def _normalized_description(payload):
        item = dict(payload or {})
        source = str(item.get("logical_source_id") or "").strip()
        table = str(item.get("table_name") or "").strip()
        if table.startswith("main."):
            table = table[5:]
        if not source or not table or "column_name" not in item:
            raise ValueError("数据库服务请求失败")
        item["logical_source_id"] = source
        item["table_name"] = table
        item["column_name"] = str(item.get("column_name") or "")
        return item

    @Slot(str, str, "QVariantMap")
    def putDescription(self, scope, scope_id, payload):
        self.write_material(scope, scope_id, "description", "", payload)

    @Slot(str, str, str)
    def deleteDescription(self, scope, scope_id, item_id):
        self.write_material(scope, scope_id, "description", item_id, None)

    # ---- conversion preview and commit ----------------------------------
    def _preview_headers(self, scope, key):
        record = self._current()
        model, provider = getattr(record, "model", ""), getattr(record, "provider", "")
        if not model or (not provider and model != GROUP_MODEL):
            return {}, None
        if model != GROUP_MODEL:
            try:
                self.b.gateway.resolve(model, provider)
            except (KeyError, ValueError):
                return {}, None
        server = self.b.private_server
        grant = "preview-" + uuid4().hex
        token = server.data_grants.issue(grant, provider, model)
        self._preview_grants[grant] = (scope, key)
        values = {"URL": f"http://127.0.0.1:{server.port}/v1", "KEY": token, "MODEL": model}
        return {"X-Rubik-" + k: base64.b64encode(v.encode()).decode() for k, v in values.items()}, grant

    def _revoke_preview(self, grant):
        if self._preview_grants.pop(grant, None) is not None:
            try:
                self.b.private_server.data_grants.revoke(grant)
            except (AttributeError, RuntimeError):
                pass

    @Slot(str, str, str, str)
    @Slot(str, str, str, str, "QVariant")
    @Slot(str, str, str, str, "QVariant", bool)
    def startKnowledgePreview(self, kind, scope, scope_id, path, logicalSourceId=None, forceModelConversion=False):
        try:
            path = self._local_path(path)
            self._knowledge_preflight("rule-check", path, kind=kind)
            key = self._knowledge_key(scope, scope_id, create=True)
            workdir, workspace = self._knowledge_workspace()
            body = {"kind": str(kind), "path": path}
            if logicalSourceId:
                body["logical_source_id"] = str(logicalSourceId)
            if forceModelConversion:
                body["force_model_conversion"] = True
            token = uuid4().hex
            self._preview_tokens[token] = dict(scope=scope, key=key, kind=str(kind), grant=None,
                                               preview_id=None, cancelled=False, workdir=workdir,
                                               workspace=workspace)
            self._knowledge_preview = dict(visible=True, kind=str(kind), scope=str(scope), scope_id=key, logical_source_id=logicalSourceId,
                                           path=path, forceModelConversion=bool(forceModelConversion),
                                           status="starting", preview_token=token)
            self.knowledgePreviewChanged.emit()
            suffix = Path(path).suffix.lower()
            headers, grant = ({}, None)
            requires_model = forceModelConversion or suffix not in ({".json"} if kind == "rules" else {".csv"})
            if requires_model:
                headers, grant = self._preview_headers(scope, key)
                if grant is None:
                    self._preview_tokens.pop(token, None)
                    raise ValueError("数据库服务请求失败")
            self._preview_tokens[token]["grant"] = grant
            if hasattr(self, "_start_begin"):
                self._start_begin()
            def work():
                return self._admin_work(scope, key, "POST", self._knowledge_path(scope, key, "knowledge/convert-preview"), body, 180, headers,
                                        workdir=workdir, workspace=workspace)
            epoch = self._daemon_epoch
            def posted(result, error):
                if token in self._preview_tokens:
                    self._preview_post_done(token, result, error)
                elif epoch == self._daemon_epoch and result and result.get("preview_id"):
                    # Cancellation raced the POST. Delete the newly allocated preview.
                    route = self._knowledge_path(scope, key, "knowledge/previews/") + quote(result["preview_id"], safe="")
                    self._submit(lambda: self.daemon.request("DELETE", route, timeout=30), lambda *_: None)
            self._submit(work, posted)
        except (ValueError, OSError, RuntimeError) as exc:
            self._knowledge_preview = dict(self._knowledge_preview, visible=False, status="failed", error=str(exc))
            self.knowledgePreviewChanged.emit()
            self.b.toast.emit(str(exc))

    def _preview_finish(self, token, result=None, error=None, state=None):
        entry = self._preview_tokens.pop(token, None)
        if entry is None:
            return
        grant = entry.get("grant")
        if grant:
            self._revoke_preview(grant)
        if hasattr(self, "_start_end"):
            self._start_end(error if not self.daemon.live() else None)
        if error:
            message = self._error_text(error)
            self._knowledge_preview = dict(self._knowledge_preview, status="failed", error=message, visible=True)
            self.b.toast.emit(message)
            self.knowledgePreviewChanged.emit()
            self.changed.emit()
            return
        result = dict(result or {})
        preview_id = result.get("preview_id") or entry.get("preview_id")
        preview_key = preview_id or ("request_" + uuid4().hex)
        final_state = state or result.get("status") or result.get("state") or "ready"
        result.update(preview_id=preview_id, preview_key=preview_key, kind=entry["kind"], state=final_state)
        if final_state == "ready":
            result.setdefault("commit_id", str(uuid4()))
        if final_state == "failed":
            from .database import DatabaseRequestError
            self.b.toast.emit(str(DatabaseRequestError(422, result)))
        self._knowledge_previews = {preview_key: result}
        view = dict(self._knowledge_preview)
        view.update(result)
        view["visible"] = True
        view["status"] = final_state
        self._knowledge_preview = view
        self.knowledgePreviewChanged.emit()
        self.changed.emit()

    def _preview_post_done(self, token, result, error):
        entry = self._preview_tokens.get(token)
        if entry is None:
            return
        if error:
            self._preview_finish(token, error=error)
            return
        result = dict(result or {})
        preview_id = result.get("preview_id")
        state = result.get("status") or result.get("state") or "ready"
        if preview_id and state in ("queued", "running"):
            entry["preview_id"] = preview_id
            view = dict(self._knowledge_preview)
            view.update(result, preview_id=preview_id, status=state, state=state)
            self._knowledge_preview = view
            self.knowledgePreviewChanged.emit()
            QTimer.singleShot(0, lambda: self._poll_preview(token))
            return
        self._preview_finish(token, result=result, state=state)

    def _poll_preview(self, token):
        entry = self._preview_tokens.get(token)
        if entry is None or entry.get("cancelled") or not entry.get("preview_id"):
            return
        scope, key, preview_id = entry["scope"], entry["key"], entry["preview_id"]
        def work():
            return self._admin_work(scope, key, "GET", self._knowledge_path(scope, key, "knowledge/previews") + "/" + quote(str(preview_id), safe=""), None, 30,
                                    workdir=entry.get("workdir"), workspace=entry.get("workspace"))
        def done(result, error):
            if token not in self._preview_tokens:
                return
            if error:
                self._preview_finish(token, error=error)
                return
            result = dict(result or {})
            state = result.get("status") or result.get("state") or "ready"
            if state in ("queued", "running"):
                QTimer.singleShot(400, lambda: self._poll_preview(token))
            else:
                self._preview_finish(token, result=result, state=state)
        self._submit(work, done)

    @Property("QVariantMap", notify=knowledgePreviewChanged)
    def knowledgePreview(self):
        return dict(self._knowledge_preview)

    @Slot(str, str, str)
    def cancelKnowledgePreview(self, scope, scope_id, preview_id):
        key = self._knowledge_key(scope, scope_id, create=True)
        workdir, workspace = self._knowledge_workspace()
        target = str(preview_id or "")
        active = None
        for token, entry in tuple(self._preview_tokens.items()):
            if entry.get("preview_id") == target or (not target and entry.get("preview_id") is None):
                active = (token, entry)
                break
        if active:
            token, entry = active
            entry["cancelled"] = True
            self._preview_tokens.pop(token, None)
            if entry.get("grant"):
                self._revoke_preview(entry["grant"])
            if hasattr(self, "_start_end"):
                self._start_end()
        if target and not target.startswith("request_"):
            def work():
                return self._admin_work(scope, key, "DELETE", self._knowledge_path(scope, key, "knowledge/previews") + "/" + quote(target, safe=""), None, 30,
                                        workdir=workdir, workspace=workspace)
            def done(_result, error):
                if error:
                    self.b.toast.emit(self._error_text(error))
            self._submit(work, done)
        self._knowledge_preview = dict(self._knowledge_preview, visible=False, status="cancelled")
        self.knowledgePreviewChanged.emit()

    @Slot(str, str, str, "QVariantList", str)
    def commitKnowledgePreview(self, scope, scope_id, preview_id, items, commitId):
        try:
            state = self._knowledge_previews.get(preview_id, {})
            if state.get("kind") == "descriptions":
                for item in items or []:
                    if not isinstance(item, dict) or not item.get("logical_source_id"):
                        raise ValueError("数据库服务请求失败")
            key = self._knowledge_key(scope, scope_id, create=True)
            body = {"commit_id": str(commitId or self._knowledge_preview.get("commit_id") or uuid4()), "items": list(items or [])}
            def committed(_result):
                self._knowledge_preview = dict(self._knowledge_preview, status="committed",
                                               visible=False, submitting=False)
                self.knowledgePreviewChanged.emit()
            def failed(error):
                self._knowledge_preview = dict(self._knowledge_preview, status="error",
                                               error=self._error_text(error), visible=True,
                                               submitting=False)
                self.knowledgePreviewChanged.emit()
            self._knowledge_preview = dict(self._knowledge_preview, submitting=True)
            self.knowledgePreviewChanged.emit()
            self._start_admin_async(scope, key, "POST", self._knowledge_path(scope, key, "knowledge/previews") + "/" + quote(str(preview_id), safe="") + "/commit", body, 180,
                                    after=committed, error_after=failed)
        except (ValueError, OSError, RuntimeError) as exc:
            self.b.toast.emit(str(exc))

    def close_previews(self):
        for token in tuple(self._preview_tokens):
            self._preview_tokens.pop(token, None)
            self._start_end()
        self._knowledge_previews.clear()
        self._knowledge_preview = {}
        self.knowledgePreviewChanged.emit()
        for grant in tuple(self._preview_grants):
            self._revoke_preview(grant)
        self._knowledge_pending.clear()
        self._knowledge_rows.clear()

    # ---- proposal cards --------------------------------------------------
    def _proposal_trace(self, run_id):
        for row in self.traceRows(""):
            if row.get("run_id") == run_id:
                return row
        return {}

    @Slot(str, "QVariantMap", result=str)
    @Slot(str, "QVariantMap", "QVariantMap", result=str)
    def proposalSource(self, run_id, proposal, row=None):
        if proposal.get("logical_source_id"):
            return proposal["logical_source_id"]
        physical = proposal.get("source_id")
        if row is None:
            row = self._proposal_trace(run_id)
        matches = set()
        if physical:
            for frame in row.get("sql_frames") or []:
                if isinstance(frame, dict) and frame.get("engine_id") == physical:
                    matches.add(frame.get("logical_source_id") or frame.get("source_id"))
            for scope, sid in (("session", self.sessionId), ("project", self.workspaceScopeId), ("global", "global")):
                for source in self.sourcesFor(scope, sid):
                    if source.get("engine_id") == physical:
                        matches.add(source.get("source_id"))
        matches.discard(None)
        if not matches:
            matches.update(v for v in [row.get("source_id"), *(row.get("source_ids") or [])] if v)
        return next(iter(matches)) if len(matches) == 1 else ""

    @Slot(str, str, str, str, "QVariantMap")
    def acceptProposal(self, runId, kind, scope, scope_id, payload):
        item = dict(payload)
        record = self._current()
        def accepted(_):
            self._set_proposal_state(record, runId, kind, "accepted")
        if kind == "rule":
            item["content"] = item.get("content") or item.get("desc")
            if str(item.get("title") or "").strip() and item["content"]:
                self.write_material(scope, scope_id, "rule", "", item, after=accepted)
        elif kind == "description":
            item["content"] = item.get("content") or item.get("description")
            item["logical_source_id"] = self.proposalSource(runId, item)
            item["table_name"] = item.get("table_name") or item.get("table")
            item["column_name"] = "" if item.get("kind") == "table" else item.get("column_name") or item.get("column") or ""
            try:
                body = {"items": [self._normalized_description(item)]}
                key = self._knowledge_key(scope, scope_id, create=True)
                self._start_admin_async(scope, key, "PUT", self._knowledge_path(scope, key, "descriptions"),
                                        body, after=accepted)
            except ValueError as error:
                self.b.toast.emit(str(error))

    @Slot(str, str)
    def dismissProposal(self, runId, kind):
        self._set_proposal_state(self._current(), runId, kind, "dismissed")

    def _set_proposal_state(self, record, run_id, kind, state):
        if not record:
            return
        rows = self._traces(self._trace_path(record))
        if not any(row.get("run_id") == run_id for row in rows):
            rows = self._reconcile(rows, self._cold_history(record))
        for row in rows:
            if row.get("run_id") == run_id:
                row["proposal_state"] = {**(row.get("proposal_state") or {}), kind: state}
                self._merge(record, [row])
                break
