"""Run python -m tests.benchmark_subagent_ui from the repository root.

For a baseline, copy this file into the other checkout's tests directory.
Replay prebuilt Pi events in bursts on the Qt thread. Stall measures the
largest excess interval of a 1 ms heartbeat, including deferred work.
Timings are diagnostic only. No window or model API.
"""
import json
import os
from time import perf_counter_ns, thread_time_ns
from types import SimpleNamespace

from PySide6.QtCore import QCoreApplication, QEventLoop, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtQml import QQmlComponent, QQmlEngine

from app.controller_runtime import PiControllerMixin
from app.pi_sessions import PiSessionPool, SessionState
from app.subagents import Subagents


class CountingPool(PiSessionPool):
    trims = 0

    def trim(self):
        self.trims += 1
        super().trim()


class Replay(QObject, PiControllerMixin):
    changed = Signal()
    viewChanged = Signal()
    characterNames = tuple("1234")

    def __init__(self):
        super().__init__()
        self._closing = False
        self.store = SimpleNamespace(data={"sessionMeta": {}}, save=lambda: None)
        self._pool = CountingPool(self)
        for _ in range(127):
            self._pool.touch(SessionState())
        self._view = SessionState(id="parent")
        self._pool.touch(self._view, current=True)
        self._pool.trims = 0
        self._subagents = Subagents(self)
        self._pool.event.connect(self._handle_pi_event)


def replay():
    os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software", UMEKO_PET_TEST_MUTE="1")
    app = QCoreApplication([])
    host = Replay()
    record, hub, pool = host._view, host._subagents, host._pool
    children = [{"id": str(i), "status": "running", "avatarSlot": i % 4} for i in range(10)]
    tools = [dict(type="tool", id="subagent:" + row["id"], name="subagent",
                  state="running", subagent=row) for row in children]
    record.messages = [{"role": "assistant", "text": "", "tools": tools}]
    batches = []
    for batch in range(40):
        events = []
        for step in range(20):
            for tool in tools:
                activity = f"read {batch * 20 + step}"
                events.append(dict(tool, subagent=dict(tool["subagent"], activity=activity)))
                events.append({"type": "subagent_event", "id": "0", "event": {"type": "delta", "text": "."}})
        batches.append(events)

    engine = QQmlEngine()
    engine.rootContext().setContextProperty("roster", hub.activeModel)
    component = QQmlComponent(engine)
    component.setData(b"""
        import QtQml
        import QtQml.Models
        Instantiator {
            id: root
            property int updates: 0
            model: roster
            delegate: QtObject {
                required property QtObject agentEntry
                readonly property string activity: agentEntry.fields.activity || ""
                onActivityChanged: root.updates++
            }
        }
    """, QUrl())
    bindings = component.create()
    assert bindings, component.errorString()
    metrics = dict(changed=0, syncs=0, rows=0)
    roster = hub.activeModel.sourceModel()
    sync = roster.sync

    def count_sync(rows):
        metrics["syncs"] += 1
        sync(rows)

    roster.sync = count_sync
    hub.changed.connect(lambda: metrics.update(changed=metrics["changed"] + 1))
    roster.dataChanged.connect(lambda *_: metrics.update(rows=metrics["rows"] + 1))
    loop = QEventLoop()
    heartbeat = QTimer()
    heartbeat.setTimerType(Qt.PreciseTimer)
    gaps = []

    def tick():
        nonlocal last
        now = perf_counter_ns()
        gaps.append(now - last)
        last = now

    heartbeat.timeout.connect(tick)
    app.processEvents()
    heartbeat.start(1)
    last = perf_counter_ns()
    start = thread_time_ns()
    pool.event.emit(record, {"type": "subagents", "agents": children})
    assert hub.activeCount == bindings.property("count") == len(children)
    hub.owner, hub.selected_id = record, "0"
    for events in batches:
        for event in events:
            pool.event.emit(record, event)
        QTimer.singleShot(25, loop.quit)
        loop.exec()
    pool.event.emit(record, {"type": "subagents", "agents": [dict(row, status="completed") for row in children]})
    QTimer.singleShot(40, loop.quit)
    loop.exec()
    cpu = thread_time_ns() - start
    heartbeat.stop()
    assert hub.activeCount == 0 and bindings.property("count") == 0
    assert len(hub.agents) == len(children) and all(row["activity"] == "read 799" for row in hub.agents)
    assert len(hub.messages[-1]["text"]) == 8000
    metrics.update(trims=pool.trims, bindings=bindings.property("updates"),
                   stall_ms=round(max(gaps) / 1e6 - 1, 3), cpu_ms=round(cpu / 1e6, 3))
    print(json.dumps(metrics))
    hub.close()
    pool.close()


if __name__ == "__main__":
    replay()
