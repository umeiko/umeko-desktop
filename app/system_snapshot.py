"""把会话的 system.get 请求异步交给本机采集程序。"""

import json
import os
from pathlib import Path
import sys
import uuid

from PySide6.QtCore import QObject, QProcess, QTimer

from . import native_diagnostics
from .project_info import VERSION
from .windows_job import manage_qprocess

STATUS_KEYS = ("running", "queued", "completed", "error", "stopped")
QUERY_TYPE = "system_subagent_counts"
QUERY_TIMEOUT_MS = 2_000
COLLECTOR_TIMEOUT_MS = 30_000
SYSTEM_FIELDS = {
    "umekoVersion", "piVersion", "umekoUptimeMs", "osUptimeMs", "osVersion",
    "instances", "processes", "memory", "cpu",
}


def collector_executable():
    bundle = getattr(sys, "_MEIPASS", None)
    directory = Path(bundle) / "system-snapshot" if bundle else Path(__file__).resolve().parents[1] / "build/system-snapshot"
    return directory / ("umeko-system-snapshot.exe" if os.name == "nt" else "umeko-system-snapshot")


def process_pid(process):
    return int(process.processId()) if process else 0


def session_kind(record):
    if record.im_channel:
        return "imChannel"
    if record.global_agent:
        return "globalAgent"
    if record.cowork:
        return "cowork"
    if record.prewarming or record.speculative:
        return "prewarmed"
    if getattr(record, "terminal_owned", False):
        return "terminal"
    return "chat"


def session_metadata(backend, record, pid, global_config):
    counts = dict.fromkeys(STATUS_KEYS, 0)
    for agent in record.subagents.values():
        status = agent.get("status")
        if status == "aborted":
            status = "stopped"
        if status in counts:
            counts[status] += 1
    configs = []
    if not record.global_agent:
        configs.append(str(global_config))
        if record.workspace:
            configs.append(str(backend._mcp_path("project", record.workspace)))
    return {
        "pid": pid,
        "role": "globalAgent" if record.global_agent else "pi",
        "sessionId": record.id or None,
        "sessionKind": session_kind(record),
        "busy": bool(backend._pool.protected(record)),
        "subagentsByStatus": counts,
        "subagentsLoadedByStatus": None,
        "mcpConfigs": configs,
    }


def collect(executable, payload, parent, reply):
    process = manage_qprocess(QProcess(parent))
    process.setStandardErrorFile(QProcess.nullDevice())
    timer = QTimer(process)
    timer.setSingleShot(True)
    timed_out = False
    completed = False

    def write_request():
        process.write(payload)
        process.closeWriteChannel()

    def finish(code):
        nonlocal completed
        if completed:
            return
        completed = True
        timer.stop()
        result = {}
        error = ""
        raw = bytes(process.readAllStandardOutput())
        for line in raw.splitlines():
            try:
                section = json.loads(line)
                fields = set(section) if isinstance(section, dict) else set()
                if fields not in (SYSTEM_FIELDS, {"storage"}) or fields.intersection(result):
                    raise ValueError("采集程序返回了未知字段")
                result.update(section)
            except (UnicodeError, ValueError):
                error = "采集程序返回无效数据"
                break
        if timed_out:
            error = "采集超过 30 秒"
        elif code != 0:
            error = "采集程序运行失败"
        elif set(result) != SYSTEM_FIELDS | {"storage"}:
            error = error or "采集程序返回的数据不完整"
        if error:
            result.update(ok=False, error=error)
            native_diagnostics.record_fallback(
                "system-snapshot",
                stage="runtime",
                path=executable[0] if executable else "",
                reason=error,
                detail=f"exit_code={code}",
            )
        else:
            result["ok"] = True
            native_diagnostics.record_ok(
                "system-snapshot",
                path=executable[0] if executable else "",
                detail="Snapshot succeeded",
            )
        process.deleteLater()
        reply(result)

    def timeout():
        nonlocal timed_out
        timed_out = True
        process.kill()

    process.started.connect(write_request)
    process.finished.connect(lambda code, _status: finish(code))
    process.errorOccurred.connect(lambda error: finish(-1) if error == QProcess.FailedToStart else None)
    timer.timeout.connect(timeout)
    timer.start(COLLECTOR_TIMEOUT_MS)
    process.start(*executable)


class SnapshotRequest(QObject):
    def __init__(self, backend, caller, executable, reply, parent):
        super().__init__(parent)
        self.backend = backend
        self.caller = caller
        self.requester = caller.process
        self.reply = reply
        self.executable = executable
        self.pool = backend._pool
        self.pending = {}
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._launch)

    def start(self):
        backend = self.backend
        agent_dir = Path(backend.store.data["agent"].get("agentDir") or Path.home() / ".pi/agent").expanduser()
        rows = []
        for record in self.pool.records.values():
            pid = process_pid(record.process)
            if not pid:
                continue
            row = session_metadata(backend, record, pid, agent_dir / "mcp.json")
            rows.append(row)
            self.pending[uuid.uuid4().hex] = (record, record.process, row)
        for process in self.pool.retiring:
            if pid := process_pid(process):
                rows.append({"pid": pid, "role": "pi", "sessionId": None, "sessionKind": "retiring",
                             "busy": False, "subagentsByStatus": dict.fromkeys(STATUS_KEYS, 0),
                             "subagentsLoadedByStatus": None})
        if pid := process_pid(self.pool._command_host):
            rows.append({"pid": pid, "role": "commandHost"})
        for name, worker in backend.desktopPlugins.workers.items():
            if pid := process_pid(worker.get("process")):
                role = "scheduledTaskHost" if name == "scheduled-tasks" else "widgetHost"
                rows.append({"pid": pid, "role": role})

        self.payload = {
            "mainPid": os.getpid(),
            "dataDirectory": str(backend.store.directory),
            "agentDirectory": str(agent_dir),
            "umekoVersion": VERSION,
            "piVersion": backend.kernelVersion,
            "processes": rows,
        }
        self.pool.event.connect(self._event)
        self.timer.start(QUERY_TIMEOUT_MS)
        for identifier, (record, _, _) in list(self.pending.items()):
            self.pool.write(record, {"type": QUERY_TYPE, "id": identifier})
        if not self.pending and self.timer.isActive():
            self._launch()

    def _event(self, record, event):
        if event.get("type") != QUERY_TYPE:
            return
        identifier = event.get("id")
        pending = self.pending.get(identifier)
        if not pending or pending[0] is not record or pending[1] is not record.process:
            return
        _, _, row = self.pending.pop(identifier)
        counts = event.get("counts")
        if isinstance(counts, dict) and set(counts) == set(STATUS_KEYS) and all(
            type(value) is int and 0 <= value <= 2**32 - 1 for value in counts.values()
        ):
            row["subagentsLoadedByStatus"] = counts
        if not self.pending:
            self._launch()

    def _requester_alive(self):
        return self.caller.process is self.requester and self.requester.state() != QProcess.NotRunning

    def _launch(self):
        self.timer.stop()
        self.pool.event.disconnect(self._event)
        self.pending.clear()
        if self._requester_alive():
            collect(self.executable, json.dumps(self.payload).encode(), self, self._finished)
        else:
            self.deleteLater()

    def _finished(self, result):
        if self._requester_alive():
            self.reply(result)
        self.deleteLater()


def request_snapshot(backend, caller, reply, parent):
    executable = collector_executable()
    if not executable.is_file():
        native_diagnostics.record_fallback(
            "system-snapshot",
            stage="missing",
            path=executable,
            reason="Native executable not found",
            detail=f"Expected path: {executable}",
            increment_failures=False,
        )
        return {"ok": False, "error": "采集程序缺失"}
    SnapshotRequest(backend, caller, (str(executable), []), reply, parent).start()
    return None
