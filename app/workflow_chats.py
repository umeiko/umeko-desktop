"""Widget-owned workflow identities routed to normal, interactive desktop chats."""
from collections import OrderedDict
from pathlib import Path
import re
import tempfile
import threading

from PySide6.QtCore import QObject, Signal

OPERATIONS = frozenset(("workflows.start", "workflows.status", "workflows.open"))


def prepare_directory(roots, name):
    # A manifest supplies a single localized label, never an arbitrary path.
    if not isinstance(name, str) or not re.fullmatch(r"[\w][\w -]{0,63}", name) or name != name.strip():
        raise ValueError("Invalid workflow folder name")
    for root in roots:
        try:
            base = Path(root).resolve()
            folder = base / name
            if folder.resolve().parent != base or folder.resolve() != folder:
                continue
            folder.mkdir(parents=True, exist_ok=True)
            if folder.resolve() != folder:
                continue
            with tempfile.NamedTemporaryFile(dir=folder, prefix=".umeko-") as probe:
                probe.write(b"1")
            return str(folder)
        except (OSError, RuntimeError):
            continue
    raise ValueError("无法创建可写的工作目录 / No writable workflow folder")


class WorkflowChats(QObject):
    prepared = Signal(object, object, object, object)

    def __init__(self, host):
        super().__init__(host)
        self.host, self.b = host, host.b
        self.jobs = OrderedDict()
        self.preparing = set()
        self.active = {}
        self.prepared.connect(self._launch)
        self.b._pool.event.connect(self.observe)

    def _lookup(self, identity):
        b = self.b
        metadata = b.store.data["sessionMeta"]
        for row in b._sessions:
            meta = metadata.get(row["id"], {})
            if meta.get("widgetWorkflow") != identity:
                continue
            if row["id"] in b._session_files.pending:
                raise ValueError("会话正在删除，请稍后重试")
            if (meta.get("archived") or meta.get("pluginSession") or row.get("cowork")
                    or row["id"] in b._session_files.deleted):
                continue
            return row
        return None

    def request(self, req):
        operation, args, plugin = req["operation"], req["arguments"], req["widget"]
        if operation == "workflows.open":
            if not req["page"] or self.host.m._page != plugin or set(args) != {"key"}:
                raise ValueError("Open a workflow from its Widget page")
            row = self._lookup([plugin, args["key"]])
            if not row:
                raise ValueError("会话已被删除或归档，下次运行将新建会话")
            self.b.openSession(row["id"])
            self.host._reply(req, {"ok": True, "result": {"session": row["id"]}})
            return
        if req["page"]:
            raise ValueError("Workflow execution requires an application worker")
        token = args.get("run")
        if not isinstance(token, str) or not re.fullmatch("[0-9a-f]{32}", token):
            raise ValueError("Invalid workflow run")
        job = self.jobs.get((plugin, token))
        if operation == "workflows.status":
            if set(args) != {"run"} or not job:
                raise ValueError("运行记录已失效，请查看普通会话")
            self.host._reply(req, {"ok": True, "result": dict(job)})
            return
        if set(args) != {"run", "key", "title", "text"}:
            raise ValueError("Invalid workflow arguments")
        key, title, text = args["key"], args["title"], args["text"]
        if (not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", key)
                or not isinstance(text, str) or not text.strip() or len(text) > 8000
                or not isinstance(title, str) or not 0 < len(title.strip()) <= 80 or not title.isprintable()):
            raise ValueError("Invalid workflow key, title or input")
        if job:
            if job["key"] != key:
                raise ValueError("Run already bound")
            self.host._reply(req, {"ok": True, "result": dict(job)})
            return
        identity = [plugin, key]
        if (plugin, key) in self.preparing or len(self.preparing) >= 8:
            raise ValueError("已有任务正在启动，请稍后重试")
        row = self._lookup(identity)
        # Snapshot immutable values before the filesystem checks. The user may
        # delete or switch sessions while this work is off the GUI thread.
        previous = (row["id"], row.get("file"), row["workspace"]) if row else None
        entry = self.host.m.entries[plugin]
        label = entry.get("nameEn") if self.b.language == "en" else entry.get("name")
        roots = (self.b.store.default_workspace, self.b.store.directory / "projects",
                 Path.home() / "umeko_workspace")
        self.preparing.add((plugin, key))

        def work():
            try:
                reusable = bool(previous and previous[1] and Path(previous[1]).is_file())
                if reusable:
                    old = Path(previous[2])
                    folder = prepare_directory([old.parent], old.name)
                else:
                    folder = prepare_directory(roots, label or plugin)
                self.prepared.emit(req, (previous, reusable), folder, None)
            except (ValueError, OSError, RuntimeError) as exc:
                self.prepared.emit(req, None, None, str(exc))
        threading.Thread(target=work, daemon=True).start()

    def _launch(self, req, prepared, folder, error):
        b, args, plugin = self.b, req["arguments"], req["widget"]
        identity = [plugin, args["key"]]
        self.preparing.discard(tuple(identity))
        try:
            self.host._owner(req)
            if error:
                raise ValueError(error)
            previous, reusable = prepared
            current = self._lookup(identity)
            signature = (current["id"], current.get("file"), current["workspace"]) if current else None
            if previous != signature:
                raise ValueError("任务会话正在变更，请稍后重试")
            if current:
                live = b._pool.find(current["id"])
                if live and (live.busy or live.approval or live.async_compaction_running or live.key in self.active):
                    raise ValueError("此会话正在处理其他输入，本次未重复启动")
            row = current if reusable else None
            if row:
                record = live or b._saved_pi_record(row, read_transcript=False)
                if str(Path(record.workspace)) != folder or getattr(record, "terminal_owned", False) or record.global_agent:
                    raise ValueError("会话工作目录或归属已变化")
            else:
                record = b._new_view(folder)
                record.title = record.initial_title = args["title"].strip()
            if not record.model or b.kernelBusy or sum(r.busy and not r.global_agent for r in b._pool.records.values()) >= 8:
                raise ValueError("请选择可用模型并等待内核空闲")
            project = b._ensure_project(folder, reopen=True)
            if project:
                project.pop("archived", None)
            if not b._send(args["text"], workflow_record=record, use_composer=False):
                raise ValueError(b._last_send_error or "无法启动任务会话")
            if current and not reusable:
                b.store.data["sessionMeta"][current["id"]].pop("widgetWorkflow", None)
            b.store.data["sessionMeta"].setdefault(record.id, {})["widgetWorkflow"] = identity
            b._pool.touch(record, dirty=False)
            job = {"key": args["key"], "state": "running", "workspace": folder,
                   "session": record.id, "created": row is None}
            self.jobs[plugin, args["run"]] = self.active[record.key] = job
            while len(self.jobs) > 128:
                oldest = next((k for k, v in self.jobs.items() if v["state"] != "running"), None)
                if oldest is None:
                    break
                self.jobs.pop(oldest)
            b.store.save()
            b._refresh_sidebar()
            self.host._reply(req, {"ok": True, "result": dict(job)})
        except (ValueError, OSError, RuntimeError) as exc:
            self.host._reply(req, {"ok": False, "error": str(exc)})

    def observe(self, record, event):
        job = self.active.get(record.key)
        if not job:
            return
        job["session"] = record.id
        kind = event.get("type")
        if kind == "error" or kind == "message" and event.get("error"):
            job["error"] = str(event.get("message") or event.get("error") or "执行失败")[:300]
        if kind in ("done", "exit"):
            self.active.pop(record.key, None)
            job["state"] = ("cancelled" if record.cancelled else "failed"
                            if kind == "exit" or record.failed or job.get("error") else "completed")
