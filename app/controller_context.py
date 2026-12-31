"""Context discovery workers. Only the controller thread mutates saved mappings."""
import copy
import threading

from PySide6.QtCore import QObject, QTimer, Signal, Slot, Qt
from umeko_provider_sdk import request_scope
from umeko_provider_sdk.network import RequestCancellation

from .context_detection import BUDGETS, probe_input
from .controller_reasoning import ReasoningDiscovery
from .model_context import (context_caps, context_suggestion, forget_limits,
                            normalize_context, record_limits, runtime_caps)
from .model_groups import GROUP_PROVIDER, configured_members
from .provider_models import fetch_context_limits


class ContextDiscovery(QObject):
    changed = Signal()
    finished = Signal(object)
    refusal = Signal(object)

    def __init__(self, controller):
        super().__init__(controller)
        self.c = controller
        self.jobs = {}
        self.draining = set()
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(self._expired)
        self.status = {}
        self.closed = False
        self.finished.connect(self._finished, Qt.QueuedConnection)
        self.refusal.connect(self._observed, Qt.QueuedConnection)
        controller.gateway.context_observed = self.observe

    def _lookup(self, pid, upstream):
        provider = self.c.gateway.provider(pid)
        row = next((m for m in provider["models"] if m["upstream"] == upstream), None) if provider else None
        return provider, row

    @Slot(str, str, result="QVariantMap")
    def info(self, pid, upstream):
        provider, row = self._lookup(pid, upstream)
        if row is None:
            return {}
        key = pid, upstream
        detection = row.get("contextDetection", {})
        caps = context_caps(row)
        actual = detection.get("observed", {})
        suggested = context_suggestion(upstream)
        source = detection.get("source", "catalog" if caps else "estimate" if suggested["matched"] else "default")
        if actual and min(caps.values()) == min(actual.values()):
            source = "observed"
        status = self.status.get(key, "")
        job = self.jobs.get(key)
        if job:
            status = "running"
        reported = detection.get("reported") or {"window": row.get("providerContextWindow", 0)}
        return {**detection, "reported": reported, "actual": actual, "source": source,
                "status": status, "busy": bool(job), "limit": min(caps.values(), default=0),
                "automatic": min(caps.values(), default=suggested["tokens"]),
                "conflict": bool(detection.get("conflict") or
                                 (caps and detection.get("verified", 0) > min(caps.values())))}

    def catalog(self, provider, row, limits, success):
        key = provider["id"], row["upstream"]
        self.status[key] = "updated" if limits else "unknown" if success else "failed"

    def observe(self, provider, upstream, limits):
        if not self.closed:
            self.refusal.emit((provider, upstream, limits, self.c.store.data.get("requestHeaders")))

    @Slot(object)
    def _observed(self, payload):
        original, upstream, limits, headers = payload
        provider, row = self._lookup(original["id"], upstream)
        if (not self.closed and row and original is provider
                and headers == self.c.store.data.get("requestHeaders")):
            self._apply(provider, row, limits, "observed")

    @Slot(str, str)
    def refresh(self, pid, upstream):
        self._start(pid, upstream, 0)

    @Slot(str, str, int)
    def probe(self, pid, upstream, budget):
        if budget in BUDGETS:
            self._start(pid, upstream, budget)

    def _start(self, pid, upstream, budget):
        key = pid, upstream
        provider, row = self._lookup(*key)
        if self.closed or not row or key in self.jobs:
            return
        if self.jobs or len(self.draining) >= 2 or self.c._models_busy(pid):
            self.status[key] = "busy"
            self.changed.emit()
            return
        cancel = self.jobs[key] = RequestCancellation()
        snapshot = copy.deepcopy({**provider, "models": [row]})
        headers = copy.deepcopy(self.c.store.data.get("requestHeaders"))
        target = snapshot["models"][0]
        self.timeout.start(90000 if budget else 30000)
        self.changed.emit()

        def worker():
            # Interrupt SDK sockets on cancellation. Uncooperative old plugins
            # can finish later, but their late results are never applied.
            try:
                with request_scope(cancel):
                    if budget:
                        result = probe_input(self.c.gateway, snapshot, target, budget, cancel)
                    elif snapshot["api"] == "plugin":
                        result = self.c.gateway.plugins.context_limits(pid, upstream), "plugin"
                    else:
                        result = fetch_context_limits(snapshot, upstream, headers)
            except Exception:
                result = {}, "failed"
            if not self.closed:
                self.finished.emit((key, cancel, snapshot, headers, result))

        threading.Thread(target=worker, name="context-discovery", daemon=True).start()

    @Slot(object)
    def _finished(self, payload):
        key, cancel, snapshot, headers, (limits, source) = payload
        self.draining.discard(cancel)
        if self.closed or self.jobs.get(key) is not cancel:
            return
        del self.jobs[key]
        self.timeout.stop()
        provider, row = self._lookup(*key)
        if (row is None or ReasoningDiscovery.connection(provider) != ReasoningDiscovery.connection(snapshot)
                or headers != self.c.store.data.get("requestHeaders")):
            self.status.pop(key, None)
        elif limits:
            self._apply(provider, row, limits, source)
            return
        else:
            self.status[key] = source if source in ("uncertain", "uncounted", "failed") else "unknown"
        self.changed.emit()

    @Slot(str, str)
    def cancel(self, pid, upstream):
        self._stop((pid, upstream), "cancelled")

    def _expired(self):
        for key in tuple(self.jobs):
            self._stop(key, "timeout")

    def _stop(self, key, status):
        event = self.jobs.pop(key, None)
        if event:
            self.timeout.stop()
            self.draining.add(event)
            event.set()
            self.status[key] = status
            self.changed.emit()

    @Slot(str, str)
    def clear(self, pid, upstream):
        provider, row = self._lookup(pid, upstream)
        if row and (pid, upstream) not in self.jobs:
            self._apply(provider, row, {}, "clear")

    def _apply(self, provider, row, limits, source):
        key = provider["id"], row["upstream"]
        old = copy.deepcopy(row)
        before = normalize_context(row)
        if source == "clear":
            forget_limits(row)
        else:
            record_limits(row, limits, source)
        self.status[key] = source if source in ("verified", "observed", "clear") else "updated"
        try:
            if old != row:
                self.c.store.save()
        except (ValueError, RuntimeError, OSError):
            row.clear()
            row.update(old)
            self.status[key] = "saveFailed"
        else:
            if before["contextWindow"] != row["contextWindow"] or runtime_caps(before) != runtime_caps(row):
                self.invalidate(provider, [row])
        self.changed.emit()

    def invalidate(self, provider, rows):
        aliases = {m["alias"] for m in rows}
        data = self.c.store.data
        group = any(p and m and p["id"] == provider["id"] and m["alias"] in aliases
                    for _, p, m in configured_members(data))
        for record in tuple(self.c._pool.records.values()):
            pid = record.provider or data["selectedProvider"]
            if ((pid == provider["id"] and (record.model or data["selectedModel"]) in aliases)
                    or (group and pid == GROUP_PROVIDER)):
                if self.c._pool.protected(record):
                    record.stale = True
                else:
                    record.context_usage = {}
                    self.c._pool.retire(record)
        self.c.contextUsageChanged.emit()

    def close(self):
        self.closed = True
        self.timeout.stop()
        self.c.gateway.context_observed = None
        for cancel in self.jobs.values():
            cancel.set()
